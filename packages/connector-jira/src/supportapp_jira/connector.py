import hashlib
import hmac
import json
import re
from collections.abc import AsyncIterator, Iterable, Mapping
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any, ClassVar
from urllib.parse import quote

import httpx

from supportapp_connectors import (
    Account,
    AuthenticationFailed,
    Capabilities,
    Changed,
    ChangePage,
    Connector,
    ConnectorError,
    FieldKind,
    FieldPurpose,
    FieldValue,
    InvalidWebhook,
    RemoteAttachment,
    RemoteComment,
    RemoteField,
    RemoteNotFound,
    RemotePerson,
    RemoteRejected,
    RemoteTicket,
    RemoteUnavailable,
    Scope,
    WebhookEvent,
    raise_for_remote,
)
from supportapp_jira.config import JiraConfig
from supportapp_jira.fields import (
    Field,
    Schema,
    merge_fields,
    person,
    read_value,
    unique_choices,
    write_value,
)
from supportapp_jira.to_adf import to_adf
from supportapp_jira.to_markdown import to_markdown

_PAGE = 100
_MAX_REDIRECTS = 3
# Changes appear in Jira's search after seconds or, rarely, minutes. Looking back this much further
# also finds those that appear later than something newer.
_SEARCH_DELAY = timedelta(minutes=5)
_COMMENT_PROPERTY = "support-app"
_SERVICE_PROPERTY = "sd.public.comment"


class JiraConnector(Connector[JiraConfig]):
    name: ClassVar[str] = "Jira Cloud"
    config_model = JiraConfig
    capabilities: ClassVar[Capabilities] = Capabilities(
        webhooks=True, internal_comments=True, attachments=True, comment_markers=True
    )
    webhook_help: ClassVar[str] = """\
You need the permission *Administer Jira*.

1. In Jira, open **Settings > System > WebHooks** and choose **Create a WebHook**.
2. As the **URL**, enter the address shown here.
3. As the **Secret**, let Jira generate one or enter a long random text. Enter the same secret in
   this form. Jira does not show it again.
4. Enter `project in (ABC, DEF)` as the filter, with the keys of your projects.
5. Choose **created**, **updated** and **deleted**, both for issues and for comments.
6. Leave **Exclude body** off, and choose **Create**.
"""

    def __init__(self, config: JiraConfig, http: httpx.AsyncClient) -> None:
        super().__init__(config, http)
        self._base = (
            f"https://api.atlassian.com/ex/jira/{config.cloud_id}"
            if config.cloud_id
            else config.site_url
        )
        self._auth = httpx.BasicAuth(config.email, config.api_token.get_secret_value())
        # One connector exists only during one job, so these do not become outdated.
        self._account: Account | None = None
        self._schemas: dict[str, Schema] = {}

    async def _request(self, method: str, path: str, **arguments: Any) -> Any:
        try:
            response = await self.http.request(
                method, self._base + path, auth=self._auth, follow_redirects=False, **arguments
            )
        except httpx.HTTPError as error:
            raise RemoteUnavailable(
                f"Jira cannot be reached: {type(error).__name__} for {method} {path}"
            ) from error
        if response.status_code == 404 and path != _path("myself"):
            # With a login that no longer works, Jira can act as if nobody was signed in, and then
            # nothing exists.
            await self._sign_in()
        _raise_for_jira(response)
        if not response.content:
            return None
        try:
            return response.json()
        except (ValueError, RecursionError) as error:
            raise RemoteUnavailable(f"The answer to {method} {path} is not from Jira.") from error

    async def _get(self, path: str, **params: str | int) -> Any:
        return await self._request("GET", path, params=params)

    async def _get_all(self, path: str, key: str, **params: str | int) -> list[Any]:
        items: list[Any] = []
        while True:
            page = await self._get(path, startAt=len(items), maxResults=_PAGE, **params)
            items += page[key]
            if not page[key] or len(items) >= page.get("total", len(items) + 1):
                return items

    # The account, projects and fields

    async def _sign_in(self) -> Account:
        me = await self._get(_path("myself"))
        self._account = Account(id=me["accountId"], name=me.get("displayName") or me["accountId"])
        return self._account

    async def _me(self) -> Account:
        return self._account or await self._sign_in()

    async def test_connection(self) -> Account:
        try:
            return await self._sign_in()
        except RemoteNotFound as error:
            raise RemoteRejected("There is no Jira with this address or cloud ID.") from error
        except RemoteRejected as error:
            raise AuthenticationFailed(str(error)) from error

    async def list_scopes(self) -> list[Scope]:
        projects = await self._get_all(_path("project", "search"), "values", action="browse")
        return [Scope(id=str(p["id"]), name=f"{p['name']} ({p['key']})") for p in projects]

    async def describe_fields(self, scope: str) -> list[RemoteField]:
        return [field.remote for field in (await self._schema(scope)).fields.values()]

    async def _schema(self, scope: str) -> Schema:
        if scope not in self._schemas:
            self._schemas[scope] = await self._read_schema(scope)
        return self._schemas[scope]

    async def _read_schema(self, scope: str) -> Schema:
        path = _path("issue", "createmeta", scope, "issuetypes")
        # Subtasks need a parent, which tickets here do not have.
        types = [
            item for item in await self._get_all(path, "issueTypes") if not item.get("subtask")
        ]
        if not types:
            raise RemoteRejected(
                "The account in Jira is not allowed to create work items in this project."
            )
        default_type = self._default_type(types)
        by_type = {
            str(item["id"]): await self._get_all(f"{path}/{_quoted(item['id'])}", "fields")
            for item in types
        }
        statuses = [
            status
            for item in await self._get(_path("project", scope, "statuses"))
            if not item.get("subtask")
            for status in item["statuses"]
        ]
        standard = [
            RemoteField(
                id="issuetype",
                name="Type",
                kind=FieldKind.CHOICE,
                purpose=FieldPurpose.TYPE,
                choices=unique_choices(types),
            ),
            RemoteField(
                id="status",
                name="Status",
                kind=FieldKind.CHOICE,
                purpose=FieldPurpose.STATUS,
                choices=unique_choices(statuses),
            ),
        ]
        fields = merge_fields(by_type, default_type)
        fields += [Field(field, frozenset(by_type)) for field in standard]
        return Schema(
            fields={field.remote.id: field for field in fields},
            types=frozenset(by_type),
            default_type=default_type,
            types_with_labels=frozenset(
                type_id
                for type_id, metadata in by_type.items()
                if any(field["fieldId"] == "labels" for field in metadata)
            ),
        )

    def _default_type(self, types: list[Any]) -> str:
        wanted = self.config.ticket_type.casefold()
        if not wanted:
            # An epic has the level 1.
            usual = [item for item in types if item.get("hierarchyLevel", 0) == 0]
            return str((usual or types)[0]["id"])
        for item in types:
            if wanted in (str(item["id"]), item["name"].casefold()):
                return str(item["id"])
        names = ", ".join(item["name"] for item in types)
        raise RemoteRejected(
            f"This Jira project has no type {self.config.ticket_type}. It has: {names}"
        )

    # Finding tickets

    async def _search(
        self, jql: str, fields: str, limit: int = _PAGE, page: str | None = None
    ) -> Any:
        token = {"nextPageToken": page} if page else {}
        return await self._get(
            _path("search", "jql"), jql=jql, fields=fields, maxResults=limit, **token
        )

    async def list_changed(self, scope: str, since: datetime, page: str | None) -> ChangePage:
        # A number without quotes is milliseconds since 1970. Everything else depends on the time
        # zone in the account's profile, where some times do not exist and others exist twice.
        start = int((since - _SEARCH_DELAY).timestamp() * 1000)
        jql = f"project = {_number(scope)} AND updated >= {start} ORDER BY updated ASC"
        result = await self._search(jql, "updated", page=page)
        items = [
            Changed(str(issue["id"]), _time(issue["fields"]["updated"]))
            for issue in result["issues"]
        ]
        if not items and page is None:
            # With a login that no longer works, Jira can find nothing instead of failing.
            await self._me()
        # Jira sorts by what its search knows, which can be older than what it returns.
        items.sort(key=lambda item: item.updated_at)
        following = None if result.get("isLast") else result.get("nextPageToken")
        if following and following == page:
            raise RemoteUnavailable("Jira returned the same page of changes twice.")
        return ChangePage(items, following)

    async def find_by_marker(self, scope: str, marker: str) -> str | None:
        project = f"project = {_number(scope)}"
        result = await self._search(f"{project} AND labels = {json.dumps(marker)}", "labels")
        if found := _first_with(marker, result["issues"]):
            return found

        # A new ticket is missing in the search at first. But its key is one of the next numbers,
        # and tickets can be read by key at once.
        newest = await self._search(f"{project} ORDER BY key DESC", "labels", limit=1)
        if newest["issues"]:
            prefix, _, number = newest["issues"][0]["key"].rpartition("-")
        else:
            prefix, number = (await self._get(_path("project", scope)))["key"], "0"
        # From a little earlier, because the search need not learn about tickets in order.
        start = max(int(number) - 49, 1)
        for _ in range(10):
            result = await self._request(
                "POST",
                _path("issue", "bulkfetch"),
                json={
                    "issueIdsOrKeys": [f"{prefix}-{i}" for i in range(start, start + 100)],
                    "fields": ["labels"],
                },
            )
            if found := _first_with(marker, result["issues"]):
                return found
            highest = max((_key_number(issue) for issue in result["issues"]), default=0)
            if highest < start + 50:
                return None
            start += 100
        raise RemoteUnavailable("Too many new tickets are still missing in Jira's search.")

    async def find_person(self, email: str) -> RemotePerson | None:
        users = await self._get(_path("user", "search"), query=email, maxResults=_PAGE)
        people = [
            person(user)
            for user in users
            if user.get("active", True) and user.get("accountType") != "app"
        ]
        for found in people:
            if found.email and found.email.casefold() == email.casefold():
                return found
        # Many people hide their address, and Jira can still find them by it. It also looks at
        # names, so someone who calls themselves like an address must not be taken for its owner.
        if len(people) == 1 and people[0].email is None and "@" not in people[0].name:
            return people[0]
        return None

    # Tickets

    async def fetch_ticket(self, ticket_id: str) -> RemoteTicket:
        issue = await self._get(
            _path("issue", ticket_id), fields="*all,-comment,-attachment,-worklog,-issuelinks"
        )
        values = issue["fields"]
        scope = str(values["project"]["id"])
        fields = (await self._schema(scope)).fields
        people = [
            person(values[field_id])
            for field_id, field in fields.items()
            if field.remote.kind is FieldKind.PERSON and values.get(field_id)
        ]
        return RemoteTicket(
            id=str(issue["id"]),
            key=issue["key"],
            url=f"{self.config.site_url}/browse/{issue['key']}",
            scope=scope,
            created_at=_time(values["created"]),
            updated_at=_time(values["updated"]),
            fields={key: read_value(field, values.get(key)) for key, field in fields.items()},
            people={found.id: found for found in people},
        )

    async def create_ticket(
        self, scope: str, fields: Mapping[str, FieldValue], marker: str
    ) -> RemoteTicket:
        schema = await self._schema(scope)
        values = {key: value for key, value in fields.items() if value is not None}
        status = values.pop("status", None)
        ticket_type = str(values.setdefault("issuetype", schema.default_type))
        if ticket_type not in schema.types:
            raise RemoteRejected(f"This Jira project has no type with the ID {ticket_type}.")
        if ticket_type not in schema.types_with_labels:
            raise RemoteRejected(
                "Labels must be on the screen for creating work items of this type in Jira, so "
                "that support-app can recognise what it created."
            )
        # Some fields are only there when editing, for example because another type has them.
        later = {
            key: value
            for key, value in values.items()
            if key in schema.fields and ticket_type not in schema.fields[key].types
        }
        first = {key: value for key, value in values.items() if key not in later}
        body = {**_written(schema, first), "project": {"id": scope}, "labels": [marker]}
        created = await self._request("POST", _path("issue"), json={"fields": body})

        # It exists now, so failures no longer count. The engine sees what is different.
        ticket_id = str(created["id"])
        if later:
            with suppress(ConnectorError):
                await self._edit(ticket_id, schema, later)
        if status is not None:
            with suppress(ConnectorError):
                await self._set_status(ticket_id, str(status))
        return await self.fetch_ticket(ticket_id)

    async def update_ticket(self, ticket_id: str, fields: Mapping[str, FieldValue]) -> RemoteTicket:
        values = {key: value for key, value in fields.items() if key != "status"}
        if values:
            issue = await self._get(_path("issue", ticket_id), fields="project")
            schema = await self._schema(str(issue["fields"]["project"]["id"]))
            await self._edit(ticket_id, schema, values)
        if "status" in fields:
            if fields["status"] is None:
                raise RemoteRejected("A work item in Jira always has a status.")
            await self._set_status(ticket_id, str(fields["status"]))
        return await self.fetch_ticket(ticket_id)

    async def _edit(self, ticket_id: str, schema: Schema, values: Mapping[str, FieldValue]) -> None:
        await self._request(
            "PUT", _path("issue", ticket_id), json={"fields": _written(schema, values)}
        )

    async def _set_status(self, ticket_id: str, status: str) -> None:
        """Only in one step. Jira does not say which steps there are from other statuses, and each
        step can send emails and start automation."""
        issue = await self._get(_path("issue", ticket_id), fields="status")
        current = issue["fields"]["status"]
        if str(current["id"]) == status:
            return
        path = _path("issue", ticket_id, "transitions")
        offered = (await self._get(path, expand="transitions.fields"))["transitions"]
        problem = ""
        for transition in offered:
            if str(transition["to"]["id"]) != status or transition.get("isAvailable") is False:
                continue
            entries, missing = _screen_entries(transition.get("fields") or {})
            if missing:
                problem = f" {transition['name']} needs {', '.join(missing)}."
                continue
            body = {"transition": {"id": transition["id"]}}
            await self._request("POST", path, json={**body, "fields": entries} if entries else body)
            return
        names = ", ".join(str(transition["to"]["name"]) for transition in offered)
        raise RemoteRejected(
            f"Jira's workflow does not allow this change of status.{problem} After "
            f"{current['name']} it allows: {names or 'nothing'}"
        )

    # Comments

    async def _is_service_project(self, ticket_id: str) -> bool:
        issue = await self._get(_path("issue", ticket_id), fields="project")
        return bool(issue["fields"]["project"].get("projectTypeKey") == "service_desk")

    async def list_comments(self, ticket_id: str) -> list[RemoteComment]:
        is_service = await self._is_service_project(ticket_id)
        me = await self._me()
        comments = await self._get_all(
            _path("issue", ticket_id, "comment"), "comments", orderBy="created"
        )
        # In other projects, the properties only matter for comments from here.
        ids = [
            int(comment["id"])
            for comment in comments
            if is_service or person(comment.get("author")).id == me.id
        ]
        properties = await self._comment_properties(ids)
        return [
            self._comment(comment, properties.get(str(comment["id"]), {}), is_service, me)
            for comment in comments
        ]

    async def _comment_properties(self, ids: list[int]) -> dict[str, dict[str, Any]]:
        found = {}
        for start in range(0, len(ids), 1000):
            result = await self._request(
                "POST",
                _path("comment", "list"),
                params={"expand": "properties"},
                json={"ids": ids[start : start + 1000]},
            )
            for comment in result["values"]:
                found[str(comment["id"])] = {
                    item["key"]: item.get("value") for item in comment.get("properties") or []
                }
        return found

    def _comment(
        self, comment: Any, properties: Mapping[str, Any], is_service: bool, me: Account
    ) -> RemoteComment:
        author = person(comment.get("author"))
        is_own = author.id == me.id
        # Others could write this property too.
        ours = properties.get(_COMMENT_PROPERTY) if is_own else None
        ours = ours if isinstance(ours, dict) else {}
        if comment.get("visibility"):
            public = False  # Restricted to a role or group
        elif is_service:
            hidden = properties.get(_SERVICE_PROPERTY)
            hidden = hidden.get("internal") if isinstance(hidden, dict) else None
            public = comment.get("jsdPublic") is True and hidden not in (True, "true")
        else:
            public = ours.get("internal") is False or self.config.share_comments
        return RemoteComment(
            id=str(comment["id"]),
            body=to_markdown(comment.get("body")),
            internal=not public,
            author=author,
            created_at=_time(comment["created"]),
            is_own=is_own,
            marker=ours.get("marker") if isinstance(ours.get("marker"), str) else None,
        )

    async def add_comment(
        self, ticket_id: str, body: str, *, internal: bool, marker: str
    ) -> RemoteComment:
        is_service = await self._is_service_project(ticket_id)
        me = await self._me()
        properties: dict[str, Any] = {_COMMENT_PROPERTY: {"marker": marker, "internal": internal}}
        comment: dict[str, Any] = {"body": to_adf(body)}
        if not comment["body"]["content"]:
            raise RemoteRejected("Jira accepts no empty comments.")
        if is_service:
            properties[_SERVICE_PROPERTY] = {"internal": internal}
        elif internal:
            if not self.config.internal_role:
                raise RemoteRejected(
                    "This Jira project has no internal comments, and no role is set that may read "
                    "internal notes."
                )
            comment["visibility"] = {"type": "role", "value": self.config.internal_role}
        comment["properties"] = [{"key": key, "value": value} for key, value in properties.items()]
        path = _path("issue", ticket_id, "comment")
        created = await self._request("POST", path, json=comment)
        if internal:
            created = await self._check_hidden(path, created, is_service)
        return replace(self._comment(created, properties, is_service, me), internal=internal)

    async def _check_hidden(self, path: str, comment: Any, is_service: bool) -> Any:
        """The answer says whether Jira really hides it. If not, it is removed at once."""

        def is_hidden(comment: Any) -> bool:
            if is_service:
                return comment.get("jsdPublic") is False
            return bool(comment.get("visibility"))

        if is_hidden(comment):
            return comment
        path = f"{path}/{_quoted(comment['id'])}"
        try:
            comment = await self._get(path)
            if is_hidden(comment):
                return comment
            await self._request("DELETE", path)
        except ConnectorError as error:
            raise RemoteRejected(
                f"Jira may show an internal note to customers. Check it there: {path}"
            ) from error
        raise RemoteRejected("Jira did not hide an internal note, so it was removed there again.")

    # Files

    async def list_attachments(self, ticket_id: str) -> list[RemoteAttachment]:
        issue = await self._get(_path("issue", ticket_id), fields="attachment")
        me = await self._me()
        return [_attachment(item, me) for item in issue["fields"].get("attachment") or []]

    async def add_attachment(
        self, ticket_id: str, filename: str, content_type: str, content: bytes
    ) -> RemoteAttachment:
        me = await self._me()
        added = await self._request(
            "POST",
            _path("issue", ticket_id, "attachments"),
            files={"file": (filename, content, content_type)},
            headers={"X-Atlassian-Token": "no-check"},
        )
        return _attachment(added[0], me)

    async def download_attachment(self, ticket_id: str, attachment_id: str) -> AsyncIterator[bytes]:
        # Jira normally redirects to the storage behind it. This asks it not to.
        url = httpx.URL(
            f"{self._base}{_path('attachment', 'content', attachment_id)}?redirect=false"
        )
        jira = (url.host, url.port)
        try:
            for _ in range(_MAX_REDIRECTS + 1):
                async with self.http.stream(
                    "GET",
                    url,
                    # Only Jira may see the token. The storage needs no login.
                    auth=self._auth if (url.host, url.port) == jira else None,
                    follow_redirects=False,
                ) as response:
                    if 300 <= response.status_code < 400 and "location" in response.headers:
                        url = url.join(response.headers["location"])
                        if url.scheme != "https":
                            raise RemoteRejected("Jira keeps this file at an unsafe address.")
                        continue
                    if response.status_code >= 300:
                        await response.aread()
                        _raise_for_jira(response)
                    async for part in response.aiter_bytes():
                        yield part
                    return
        except httpx.InvalidURL as error:
            raise RemoteRejected("Jira keeps this file at an address that is not valid.") from error
        except httpx.HTTPError as error:
            raise RemoteUnavailable(
                f"The file cannot be downloaded from Jira: {type(error).__name__}"
            ) from error
        raise RemoteRejected("Jira redirects too often for this file.")

    # Webhooks

    def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> list[WebhookEvent]:
        secret = self.config.webhook_secret.get_secret_value()
        if not secret:
            raise InvalidWebhook("No secret is set for the webhook.")
        expected = "sha256=" + hmac.digest(secret.encode(), body, hashlib.sha256).hex()
        given = headers.get("x-hub-signature", "").encode("utf-8", "replace")
        if not hmac.compare_digest(given, expected.encode()):
            raise InvalidWebhook("The signature is missing or wrong.")
        try:
            event = json.loads(body)
        except (ValueError, RecursionError) as error:
            raise InvalidWebhook("The body is not JSON.") from error
        issue = event.get("issue") if isinstance(event, dict) else None
        if not isinstance(issue, dict) or not issue.get("id"):
            return []  # About something else, such as a project
        is_gone = event.get("webhookEvent") == "jira:issue_deleted"
        return [WebhookEvent("deleted" if is_gone else "changed", str(issue["id"]))]


def _quoted(part: object) -> str:
    return quote(str(part), safe="")


def _path(*parts: str) -> str:
    return "/rest/api/3/" + "/".join(map(_quoted, parts))


def _number(scope: str) -> str:
    """It becomes part of a query."""
    if not re.fullmatch("[0-9]+", scope):
        raise RemoteRejected("This is not the ID of a Jira project.")
    return scope


def _time(value: str | int) -> datetime:
    if isinstance(value, int):
        return datetime.fromtimestamp(value / 1000, UTC)
    return datetime.fromisoformat(value)


def _key_number(issue: Any) -> int:
    return int(issue["key"].rpartition("-")[2])


def _first_with(marker: str, issues: Iterable[Any]) -> str | None:
    """Cloning a ticket in Jira also copies its labels."""
    ids = [issue["id"] for issue in issues if marker in (issue["fields"].get("labels") or [])]
    return min(map(str, ids), key=int, default=None)


def _attachment(item: Any, me: Account) -> RemoteAttachment:
    """Always internal, because Jira does not say whether a file belongs to an internal comment."""
    author = person(item.get("author"))
    return RemoteAttachment(
        id=str(item["id"]),
        filename=item.get("filename") or "file",
        content_type=item.get("mimeType") or "application/octet-stream",
        size=item.get("size") or 0,
        author=author,
        created_at=_time(item["created"]),
        is_own=author.id == me.id,
    )


def _written(schema: Schema, values: Mapping[str, FieldValue]) -> dict[str, Any]:
    if unknown := [key for key in values if key not in schema.fields]:
        raise RemoteRejected(f"This Jira project has no field {', '.join(unknown)}.")
    return {key: write_value(schema.fields[key], value) for key, value in values.items()}


def _screen_entries(fields: Mapping[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """What to enter on the screen of a transition, and what only a person can fill in."""
    entries: dict[str, Any] = {}
    missing = []
    for field_id, field in fields.items():
        if not field.get("required") or field.get("hasDefaultValue"):
            continue
        options = field.get("allowedValues") or []
        if field_id == "resolution" and options:
            usual = [item for item in options if str(item.get("name")).casefold() == "done"]
            entries["resolution"] = {"id": (usual or options)[0]["id"]}
        else:
            missing.append(str(field.get("name") or field_id))
    return entries, missing


def _detail(response: httpx.Response) -> str:
    """What Jira says about an error, or the gateway in front of it."""
    try:
        body = response.json()
    except ValueError, RecursionError:
        return ""
    if not isinstance(body, dict):
        return ""
    texts = [str(text) for text in body.get("errorMessages") or []]
    if isinstance(errors := body.get("errors"), dict):
        texts += [f"{field}: {text}" for field, text in errors.items()]
    return " ".join(texts) or str(body.get("message") or "")


def _raise_for_jira(response: httpx.Response) -> None:
    code = response.status_code
    if code < 300:
        return
    detail = _detail(response)
    if "AUTHENTICATION_DENIED" in response.headers.get("x-seraph-loginreason", ""):
        raise AuthenticationFailed("Jira wants a CAPTCHA. Sign in there with a browser once.")
    if code == 403:
        # About this project or action. The connection itself works.
        raise RemoteRejected(f"The account is not allowed to do this in Jira. {detail}".strip())
    if code == 409:
        raise RemoteUnavailable(f"Jira was changing the same ticket. {detail}".strip())
    raise_for_remote(response, detail)
