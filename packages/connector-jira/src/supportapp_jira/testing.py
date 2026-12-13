"""An imitation of Jira Cloud's REST API, version 3.

It has only what the connector uses, and refuses what Jira refuses according to its documentation,
so that a wrong request fails a test."""

import base64
import hashlib
import hmac
import json
import re
from collections.abc import Callable, Mapping
from copy import deepcopy
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import EmailMessage
from email.parser import BytesParser
from email.policy import HTTP
from typing import Any, Literal
from urllib.parse import unquote
from zoneinfo import ZoneInfo

import httpx

from supportapp_connectors import FieldValue
from supportapp_connectors.testing import Failure, FakeRemote, SignedRequest
from supportapp_jira.config import JiraConfig
from supportapp_jira.connector import JiraConnector
from supportapp_jira.to_adf import to_adf

type Json = dict[str, Any]
type ProjectType = Literal["service_desk", "software"]

SITE = "https://example.atlassian.net"
MEDIA = "https://media.example.com"
CLOUD_ID = "35273b54-3f06-40d2-880f-dd28cf8daafa"
BOT = "bot-1"
_CUSTOM = "com.atlassian.jira.plugin.system.customfieldtypes:"


class Refused(Exception):  # noqa: N818
    def __init__(self, status: int, message: str = "", **errors: str) -> None:
        super().__init__(message or str(errors))
        self.status = status
        self.body = {"errorMessages": [message] if message else [], "errors": errors}


@dataclass
class User:
    id: str
    name: str
    email: str
    email_visible: bool = True
    type: str = "atlassian"
    active: bool = True


@dataclass
class Project:
    id: str
    key: str
    name: str
    type: ProjectType
    last_number: int = 0


@dataclass
class FieldType:
    id: str
    name: str
    schema: Json
    required: bool = False
    has_default: bool = False
    options: list[Json] | None = None
    types: tuple[str, ...] = ("10", "11")
    """Of the types of issue that show it when one is created. It can be edited in all."""


@dataclass
class Transition:
    id: str
    name: str
    to: str
    start: str | None = None
    """None for any status."""
    fields: dict[str, Json] = field(default_factory=dict)


@dataclass
class Issue:
    id: str
    number: int
    project: Project
    created: datetime
    updated: datetime
    fields: Json
    comments: list[Json] = field(default_factory=list)
    attachments: list[Json] = field(default_factory=list)
    old_keys: list[str] = field(default_factory=list)

    @property
    def key(self) -> str:
        return f"{self.project.key}-{self.number}"


@dataclass(frozen=True)
class Indexed:
    """What the search knows about an issue."""

    issue_id: str
    project_id: str
    number: int
    updated: datetime
    labels: tuple[str, ...]


STATUSES = {"1": "To Do", "3": "In Progress", "10001": "Done"}
TYPES: list[Json] = [
    {"id": "9", "name": "Epic", "subtask": False, "hierarchyLevel": 1},
    {"id": "10", "name": "Task", "subtask": False, "hierarchyLevel": 0},
    {"id": "11", "name": "Bug", "subtask": False, "hierarchyLevel": 0},
    {"id": "12", "name": "Subtask", "subtask": True, "hierarchyLevel": -1},
]


def _options(*names: str, start: int) -> list[Json]:
    return [{"id": str(start + i), "value": name} for i, name in enumerate(names)]


def _custom(kind: str, custom: str, number: int, items: str = "") -> Json:
    full = custom if ":" in custom else _CUSTOM + custom
    schema: Json = {"type": kind, "custom": full, "customId": number}
    return {**schema, "items": items} if items else schema


def _field_types() -> list[FieldType]:
    every = ("9", "10", "11")
    priorities = [{"id": str(i), "name": name} for i, name in enumerate(("High", "Low", "None"), 1)]
    system = {"type": "string"}
    return [
        FieldType(
            "summary", "Summary", {**system, "system": "summary"}, required=True, types=every
        ),
        FieldType("description", "Description", {**system, "system": "description"}, types=every),
        FieldType("environment", "Environment", {**system, "system": "environment"}, types=("11",)),
        FieldType(
            "priority", "Priority", {"type": "priority", "system": "priority"}, options=priorities
        ),
        FieldType("assignee", "Assignee", {"type": "user", "system": "assignee"}, types=every),
        FieldType("reporter", "Reporter", {"type": "user", "system": "reporter"}, required=True),
        FieldType("duedate", "Due date", {"type": "date", "system": "duedate"}),
        FieldType(
            "labels",
            "Labels",
            {"type": "array", "items": "string", "system": "labels"},
            types=every,
        ),
        FieldType(
            "issuetype",
            "Issue Type",
            {"type": "issuetype", "system": "issuetype"},
            required=True,
            options=TYPES,
            types=every,
        ),
        FieldType("project", "Project", {"type": "project"}, required=True, types=every),
        FieldType("customfield_1", "Customer number", _custom("string", "textfield", 1)),
        FieldType("customfield_2", "Steps", _custom("string", "textarea", 2)),
        FieldType("customfield_3", "Users affected", _custom("number", "float", 3)),
        FieldType("customfield_4", "Found on", _custom("date", "datepicker", 4)),
        FieldType("customfield_5", "Started at", _custom("datetime", "datetime", 5)),
        FieldType(
            "customfield_6",
            "Region",
            _custom("option", "select", 6),
            options=_options("North", "South", start=100),
        ),
        FieldType(
            "customfield_7",
            "Channel",
            _custom("option", "radiobuttons", 7),
            options=_options("Phone", "Chat", start=110),
            types=("11",),
        ),
        FieldType("customfield_8", "Account manager", _custom("user", "userpicker", 8)),
        FieldType(
            "customfield_9",
            "Security",
            _custom("array", "multicheckboxes", 9, "option"),
            options=_options("Affects security", start=120),
        ),
        FieldType("customfield_10", "Page", _custom("string", "url", 10)),
        FieldType(
            "customfield_11",
            "Story points",
            _custom("number", "com.pyxis.greenhopper.jira:jsw-story-points", 11),
        ),
        # These cannot be exchanged.
        FieldType(
            "customfield_20",
            "Several",
            _custom("array", "multicheckboxes", 20, "option"),
            options=_options("One", "Two", start=130),
        ),
        FieldType(
            "customfield_21",
            "Place",
            _custom("option-with-child", "cascadingselect", 21),
            options=_options("Here", "There", start=140),
        ),
        FieldType(
            "customfield_22",
            "Sprint",
            _custom("array", "com.pyxis.greenhopper.jira:gh-sprint", 22, "json"),
        ),
        FieldType(
            "customfield_23", "Rank", _custom("any", "com.pyxis.greenhopper.jira:gh-lexo-rank", 23)
        ),
    ]


class FakeJira(FakeRemote):
    """The others in it are Ann, who shows her email address, Bob, who hides it, and the customer
    Cleo."""

    known_email = "ann@example.com"

    def __init__(self, project_type: ProjectType = "service_desk", **config: Any) -> None:
        self.project = Project("10000", "SUP", "Support", project_type)
        self.other_project = Project("10001", "OPS", "Operations", "software")
        self.projects = [self.project, self.other_project]
        self.scope = self.project.id
        self.email, self.token = "bot@example.com", "api-token-secret"
        self.scoped_token = False
        self.webhook_secret = "webhook-secret"  # noqa: S105
        shared = {"share_comments": True, "internal_role": "Developers"}
        self.config = JiraConfig.model_validate(
            {
                "site_url": SITE,
                "email": self.email,
                "api_token": self.token,
                "webhook_secret": self.webhook_secret,
                **(shared if project_type == "software" else {}),
                **config,
            }
        )
        self.users = {
            user.id: user
            for user in (
                User(BOT, "Support bot", self.email),
                User("ann-1", "Ann Archer", self.known_email),
                User("bob-1", "Bob Baker", "bob@example.com", email_visible=False),
                User("cleo-1", "Cleo Customer", "cleo@customer.example", type="customer"),
            )
        }
        self.field_types = {item.id: item for item in _field_types()}
        self.transitions = [
            Transition("11", "Reopen", "1"),
            Transition("21", "Start", "3"),
            Transition("31", "Finish", "10001", fields={"resolution": _RESOLUTION}),
        ]
        self.roles = {"Administrators", "Developers"}
        self.time_zone = "Australia/Sydney"  # In the profile of the account
        self.issues: dict[str, Issue] = {}
        self.deleted: dict[str, Issue] = {}
        self.files: dict[str, bytes] = {}
        self.requests: list[httpx.Request] = []
        self.can_browse_users = True
        self.can_create = True
        self.can_delete_comments = True
        self.can_attach = True
        self.ignores_bad_login = False
        """Treat a wrong login like none, as Jira does in places."""
        self.publishes_notes = False
        """Show every comment to customers, whatever was asked."""
        self.redirects_downloads = False
        self.max_file = 10_000_000
        self._index: dict[str, Indexed] = {}
        self._positions: dict[str, tuple[str, Any]] = {}
        self._next_id = 10000
        self._failure: tuple[Failure, bool, bool] | None = None

    # What FakeRemote needs

    def connector(self, **config: Any) -> JiraConnector:
        settings = JiraConfig.model_validate({**self.config.model_dump(), **config})
        return JiraConnector(
            settings, httpx.AsyncClient(transport=httpx.MockTransport(self.handle))
        )

    def create(self, fields: dict[str, FieldValue]) -> str:
        values: Json = {"issuetype": {"id": "10"}, **self._from_outside(fields)}
        status = values.pop("status", None)
        issue = self._new_issue(self.project, values, "cleo-1")
        if status:
            issue.fields["status"] = status
        self._touch(issue)
        return issue.id

    def edit(self, ticket_id: str, fields: dict[str, FieldValue]) -> None:
        issue = self.issues[ticket_id]
        issue.fields.update(self._from_outside(fields))
        self._touch(issue)

    def comment(
        self, ticket_id: str, body: str, *, internal: bool, email: str | None = None
    ) -> str:
        issue = self.issues[ticket_id]
        author = "cleo-1" if email is None else self._user_with(email).id
        service = issue.project.type == "service_desk"
        return self.raw_comment(
            ticket_id,
            to_adf(body),
            author,
            properties={"sd.public.comment": {"internal": True}} if internal and service else {},
            visibility={"type": "role", "value": "Developers"}
            if internal and not service
            else None,
        )

    def raw_comment(
        self,
        ticket_id: str,
        body: Json,
        author: str,
        properties: Json | None = None,
        visibility: Json | None = None,
    ) -> str:
        _check_document(body)
        issue = self.issues[ticket_id]
        comment = {
            "id": self._id(),
            "author": author,
            "body": body,
            "created": _now(),
            "properties": properties or {},
            "visibility": visibility,
        }
        issue.comments.append(comment)
        self._touch(issue)
        return str(comment["id"])

    def attach(self, ticket_id: str, filename: str, content: bytes) -> str:
        return self._attach(self.issues[ticket_id], filename, "", content, "cleo-1")

    def delete(self, ticket_id: str) -> None:
        self.deleted[ticket_id] = self.issues.pop(ticket_id)
        self._update_index()

    def count(self) -> int:
        return len(self.issues)

    def webhook(
        self, ticket_id: str, kind: Literal["changed", "deleted"] = "changed"
    ) -> SignedRequest:
        name = "jira:issue_deleted" if kind == "deleted" else "jira:issue_updated"
        issue = self.issues.get(ticket_id) or self.deleted[ticket_id]
        return self.signed(
            {
                "timestamp": int(_now().timestamp() * 1000),
                "webhookEvent": name,
                "issue_event_type_name": "issue_generic",
                "user": self._show_user("ann-1"),
                "issue": self._show_issue(issue, ["*all"]),
            }
        )

    def signed(self, event: Json) -> SignedRequest:
        body = json.dumps(event).encode()
        signature = hmac.new(self.webhook_secret.encode(), body, hashlib.sha256).hexdigest()
        headers = {
            "content-type": "application/json; charset=UTF-8",
            "x-atlassian-webhook-identifier": self._id(),
            "x-hub-signature": f"sha256={signature}",
        }
        return SignedRequest(headers, body)

    def fail_next(
        self, failure: Failure, *, after_effect: bool = False, writes: bool = False
    ) -> None:
        self._failure = (failure, after_effect, writes)

    # What else happens in Jira

    def move(self, ticket_id: str, project: Project) -> None:
        issue = self.issues[ticket_id]
        issue.old_keys.append(issue.key)
        project.last_number += 1
        issue.project, issue.number = project, project.last_number
        self._touch(issue)

    # Data

    def _id(self) -> str:
        self._next_id += 1
        return str(self._next_id)

    def _user_with(self, email: str) -> User:
        for user in self.users.values():
            if user.email == email:
                return user
        user = User(f"user-{self._id()}", email.split("@")[0].title(), email)
        self.users[user.id] = user
        return user

    def _from_outside(self, fields: dict[str, FieldValue]) -> Json:
        """Values as in RemoteTicket.fields."""
        result: Json = {}
        for name, value in fields.items():
            kind = self.field_types[name].schema if name in self.field_types else {"type": name}
            if value is None:
                result[name] = None
            elif name in ("description", "environment") or "textarea" in kind.get("custom", ""):
                result[name] = to_adf(str(value))
            elif kind["type"] in ("option", "priority", "issuetype", "status"):
                result[name] = {"id": str(value)}
            elif kind["type"] == "user":
                result[name] = {"accountId": str(value)}
            elif kind["type"] == "array":
                result[name] = [{"id": self.field_types[name].options[0]["id"]}] if value else []  # type: ignore[index]
            else:
                result[name] = value
        return result

    def _new_issue(self, project: Project, values: Json, reporter: str) -> Issue:
        project.last_number += 1
        now = _now()
        defaults: Json = {
            "status": {"id": "1"},
            "priority": {"id": "2"},
            "reporter": {"accountId": reporter},
            "labels": [],
        }
        fields = {key: value for key, value in values.items() if key != "project"}
        issue = Issue(self._id(), project.last_number, project, now, now, {**defaults, **fields})
        self.issues[issue.id] = issue
        return issue

    def _touch(self, issue: Issue) -> None:
        issue.updated = _now()
        self._update_index()

    def _update_index(self) -> None:
        if self.delayed_search:
            return
        for issue_id in self.deleted:
            self._index.pop(issue_id, None)
        # Only what changed last, because tests create many.
        for issue in sorted(self.issues.values(), key=lambda item: item.updated)[-3:]:
            self._index_one(issue)

    def _index_one(self, issue: Issue) -> None:
        labels = tuple(issue.fields.get("labels") or [])
        self._index[issue.id] = Indexed(
            issue.id, issue.project.id, issue.number, issue.updated, labels
        )

    def _attach(
        self, issue: Issue, filename: str, content_type: str, content: bytes, author: str
    ) -> str:
        attachment_id = self._id()
        self.files[attachment_id] = content
        issue.attachments.append(
            {
                "id": attachment_id,
                "filename": filename,
                "mimeType": content_type or "application/octet-stream",
                "size": len(content),
                "author": author,
                "created": _now(),
            }
        )
        self._touch(issue)
        return attachment_id

    # What Jira's answers look like

    def _time(self, value: datetime) -> str:
        local = value.astimezone(ZoneInfo(self.time_zone))
        return local.strftime("%Y-%m-%dT%H:%M:%S.") + f"{local.microsecond // 1000:03}{local:%z}"

    def _show_user(self, user_id: str) -> Json:
        user = self.users[user_id]
        shown = {
            "self": f"{SITE}/rest/api/3/user?accountId={user.id}",
            "accountId": user.id,
            "accountType": user.type,
            "displayName": user.name,
            "active": user.active,
        }
        return {**shown, "emailAddress": user.email} if user.email_visible else shown

    def _show_comment(self, comment: Json, issue: Issue, properties: bool = False) -> Json:
        hidden = (comment["properties"].get("sd.public.comment") or {}).get("internal") is True
        service = issue.project.type == "service_desk"
        shown = {
            "id": comment["id"],
            "author": self._show_user(comment["author"]),
            "body": deepcopy(comment["body"]),
            "created": self._time(comment["created"]),
            # True everywhere else, although there are no customers.
            "jsdPublic": self.publishes_notes or not (service and hidden),
        }
        if comment["visibility"]:
            shown["visibility"] = comment["visibility"]
        if properties:
            shown["properties"] = [
                {"key": key, "value": value} for key, value in comment["properties"].items()
            ]
        return shown

    def _show_attachment(self, item: Json) -> Json:
        return {
            **item,
            "author": self._show_user(item["author"]),
            "created": self._time(item["created"]),
            "content": f"{SITE}/rest/api/3/attachment/content/{item['id']}",
        }

    def _show_project(self, project: Project) -> Json:
        return {
            "id": project.id,
            "key": project.key,
            "name": project.name,
            "projectTypeKey": project.type,
        }

    def _show_status(self, status_id: str) -> Json:
        return {"id": status_id, "name": STATUSES[status_id]}

    def _show_value(self, name: str, value: Any) -> Any:
        if isinstance(value, dict) and "accountId" in value:
            return self._show_user(value["accountId"])
        if name == "status":
            return self._show_status(value["id"])
        if name == "customfield_5" and value:
            return self._time(datetime.fromisoformat(value))
        options = self.field_types[name].options if name in self.field_types else None
        if options and isinstance(value, dict):
            return next(option for option in options if option["id"] == value["id"])
        return deepcopy(value)

    def _show_issue(self, issue: Issue, wanted: list[str]) -> Json:
        names = {name.removeprefix("-") for name in wanted if name.startswith("-")}
        every: Json = {
            name: None for name in self.field_types if name not in ("project", "customfield_20")
        }
        every |= {name: self._show_value(name, value) for name, value in issue.fields.items()}
        every |= {
            "project": self._show_project(issue.project),
            "created": self._time(issue.created),
            "updated": self._time(issue.updated),
            "comment": {
                "comments": [self._show_comment(comment, issue) for comment in issue.comments]
            },
            "attachment": [self._show_attachment(item) for item in issue.attachments],
            "worklog": {},
        }
        if "*all" not in wanted:
            every = {name: value for name, value in every.items() if name in wanted}
        shown = {name: value for name, value in every.items() if name not in names}
        return {"id": issue.id, "key": issue.key, "self": f"{SITE}/{issue.id}", "fields": shown}

    # HTTP

    def handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reads = request.method == "GET" or request.url.path.endswith(
            ("/bulkfetch", "/comment/list")
        )
        failure, after_effect = None, False
        if self._failure and not (self._failure[2] and reads):
            failure, after_effect, _ = self._failure
            self._failure = None
        if failure is None or after_effect:
            response = self._answer(request)
        if failure is None:
            return response
        if failure == "timeout":
            raise httpx.ReadTimeout("The fake does not answer", request=request)
        if failure == "server_error":
            return httpx.Response(500, text="<html>Oops</html>")
        if failure == "unauthorized":
            return httpx.Response(401, json={"code": 401, "message": "Unauthorized"})
        headers = {"Retry-After": "7", "RateLimit-Reason": "jira-burst-based"}
        return httpx.Response(
            429, headers=headers, json={"errorMessages": ["Rate limit exceeded."]}
        )

    def _answer(self, request: httpx.Request) -> httpx.Response:
        if str(request.url).startswith(MEDIA):
            return self._media(request)
        try:
            path = self._signed_in_path(request)
            for method, pattern, handler in _ROUTES:
                match = re.fullmatch(pattern, path)
                if match and method == request.method:
                    parts = [unquote(part) for part in match.groups()]
                    result = handler(self, request, *parts)
                    if isinstance(result, httpx.Response):
                        return result
                    return httpx.Response(200, json=result)
            raise AssertionError(f"The fake has no {request.method} {path}")
        except Refused as refused:
            return httpx.Response(refused.status, json=refused.body)

    def _signed_in_path(self, request: httpx.Request) -> str:
        path = request.url.raw_path.decode().split("?")[0]
        gateway = f"/ex/jira/{CLOUD_ID}"
        login = base64.b64encode(f"{self.email}:{self.token}".encode()).decode()
        valid = request.headers.get("authorization") == f"Basic {login}"
        if request.url.host == "api.atlassian.com":
            if not path.startswith(gateway):
                raise Refused(404, "No such site")
            path = path.removeprefix(gateway)
        elif f"https://{request.url.host}" != SITE:
            raise httpx.ConnectError("No such host", request=request)
        elif self.scoped_token:
            valid = False
        path = path.removeprefix("/rest/api/3/")
        if valid:
            return path
        if not self.ignores_bad_login or path == "myself":
            raise Refused(401, "Client must be authenticated to access this resource.")
        if path == "search/jql":
            return "nothing"
        raise Refused(404, "Issue does not exist or you do not have permission to see it.")

    def _media(self, request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers, "The token was sent to another host"
        content = self.files.get(request.url.path.removeprefix("/file/"))
        return httpx.Response(404) if content is None else httpx.Response(200, content=content)

    def _find(self, reference: str) -> Issue:
        """By ID, by key, or by a key from before it was moved."""
        for issue in self.issues.values():
            if reference in (issue.id, issue.key, *issue.old_keys):
                return issue
        raise Refused(404, "Issue does not exist or you do not have permission to see it.")

    def _myself(self, request: httpx.Request) -> Json:
        return {**self._show_user(BOT), "timeZone": self.time_zone}

    def _nothing(self, request: httpx.Request) -> Json:
        return {"issues": [], "isLast": True}

    def _list_projects(self, request: httpx.Request) -> Json:
        return _page(request, "values", [self._show_project(p) for p in self.projects], 100)

    def _project(self, reference: str) -> Project:
        for project in self.projects:
            if reference in (project.id, project.key):
                return project
        raise Refused(404, f"No project could be found with key '{reference}'.")

    def _get_project(self, request: httpx.Request, reference: str) -> Json:
        return self._show_project(self._project(reference))

    def _list_statuses(self, request: httpx.Request, reference: str) -> Any:
        self._project(reference)
        statuses = [self._show_status(status_id) for status_id in STATUSES]
        return [{**item, "statuses": statuses} for item in TYPES]

    def _list_types(self, request: httpx.Request, reference: str) -> Json:
        self._project(reference)
        return _page(request, "issueTypes", TYPES if self.can_create else [], 200)

    def _list_fields(self, request: httpx.Request, reference: str, type_id: str) -> Json:
        self._project(reference)
        fields = [
            {
                "fieldId": item.id,
                "key": item.id,
                "name": item.name,
                "schema": item.schema,
                "required": item.required,
                "hasDefaultValue": item.has_default,
                "operations": ["add", "set", "remove"] if item.id == "labels" else ["set"],
                **({"allowedValues": item.options} if item.options else {}),
            }
            for item in self.field_types.values()
            if type_id in item.types
        ]
        return _page(request, "fields", fields, 200)

    def _search(self, request: httpx.Request) -> Json:
        params = request.url.params
        limit = int(params.get("maxResults", 50))
        if not 1 <= limit <= 5000:
            raise Refused(400, "maxResults is not valid")
        # Fewer are returned if more than the ID is asked for.
        limit = min(limit, 100)
        matches, sort_key, descending = _parse_jql(params["jql"], self.project_ids())
        if not self.delayed_search:
            for issue in self.issues.values():
                self._index_one(issue)
        found = sorted(
            (
                item
                for item in self._index.values()
                if matches(item) and item.issue_id in self.issues
            ),
            key=sort_key,
            reverse=descending,
        )
        if token := params.get("nextPageToken"):
            if token not in self._positions or self._positions[token][0] != params["jql"]:
                raise Refused(400, "The nextPageToken is not valid for this query.")
            after = self._positions[token][1]
            found = [
                item
                for item in found
                if (sort_key(item) < after if descending else sort_key(item) > after)
            ]
        wanted = params.get("fields", "id").split(",")
        result: Json = {
            "issues": [
                self._show_issue(self.issues[item.issue_id], wanted) for item in found[:limit]
            ],
            "isLast": len(found) <= limit,
        }
        if len(found) > limit:
            token = f"token-{self._id()}"
            self._positions[token] = (params["jql"], sort_key(found[limit - 1]))
            result["nextPageToken"] = token
        return result

    def project_ids(self) -> set[str]:
        return {project.id for project in self.projects}

    def _bulk_fetch(self, request: httpx.Request) -> Json:
        body = json.loads(request.content)
        _only(body, "issueIdsOrKeys", "fields")
        references = body["issueIdsOrKeys"]
        if not 1 <= len(references) <= 100:
            raise Refused(400, "Too many issues requested")
        keys = {issue.key: issue for issue in self.issues.values()}
        keys |= {key: issue for issue in self.issues.values() for key in issue.old_keys}
        found = {keys[item].id: keys[item] for item in references if item in keys}
        issues = sorted(found.values(), key=lambda issue: int(issue.id))
        return {
            "issues": [self._show_issue(issue, body["fields"]) for issue in issues],
            "issueErrors": [],
        }

    def _find_users(self, request: httpx.Request) -> Any:
        query = request.url.params["query"].casefold()
        if not self.can_browse_users:
            return []
        return [
            self._show_user(user.id)
            for user in self.users.values()
            if user.active
            and any(word.startswith(query) for word in (user.email, user.name.casefold()))
        ]

    def _get_issue(self, request: httpx.Request, reference: str) -> Json:
        wanted = request.url.params.get("fields", "*all").split(",")
        return self._show_issue(self._find(reference), wanted)

    def _create_issue(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        _only(body, "fields")
        values = body["fields"]
        project = self._project((values.get("project") or {}).get("id", ""))
        if not self.can_create:
            raise Refused(400, project="You cannot create issues in this project.")
        type_id = (values.get("issuetype") or {}).get("id")
        if type_id not in [item["id"] for item in TYPES]:
            raise Refused(400, issuetype="Specify a valid issue type")
        if type_id == "12":
            raise Refused(400, parent="Parent is required")
        for name, item in self.field_types.items():
            if name in values and type_id not in item.types:
                raise Refused(
                    400,
                    **{
                        name: f"Field '{name}' cannot be set. It is not on the appropriate screen, "
                        "or unknown."
                    },
                )
            needed = item.required and not item.has_default and name != "reporter"
            if needed and type_id in item.types and not values.get(name):
                raise Refused(400, **{name: f"{item.name} is required."})
        self._check_values(values)
        issue = self._new_issue(project, values, BOT)
        self._touch(issue)
        return httpx.Response(201, json={"id": issue.id, "key": issue.key, "self": "https://..."})

    def _edit_issue(self, request: httpx.Request, reference: str) -> httpx.Response:
        issue = self._find(reference)
        body = json.loads(request.content)
        _only(body, "fields")
        self._check_values(body["fields"])
        issue.fields.update(body["fields"])
        self._touch(issue)
        return httpx.Response(204)

    def _check_values(self, values: Json) -> None:
        for name, value in values.items():
            if name not in self.field_types:
                raise Refused(
                    400,
                    **{name: f"Field '{name}' cannot be set. It is not on the appropriate screen."},
                )
            try:
                self._check_value(self.field_types[name], value)
            except (KeyError, TypeError, ValueError, AttributeError) as error:
                raise Refused(400, **{name: f"Operation value is not valid: {error!r}"}) from error

    def _check_value(self, item: FieldType, value: Any) -> None:
        kind = item.schema["type"]
        if item.id == "project":
            return
        if item.id == "summary" and not (isinstance(value, str) and value.strip()):
            raise Refused(400, summary="You must specify a summary of the issue.")
        if value is None:
            return
        custom = item.schema.get("custom", "")
        if item.id in ("description", "environment") or custom.endswith(":textarea"):
            if not isinstance(value, dict):
                raise Refused(400, **{item.id: "Operation value must be an Atlassian Document"})
            _check_document(value)
        elif item.id == "labels":
            if not all(isinstance(label, str) and not re.search(r"\s", label) for label in value):
                raise Refused(400, labels="The label can't contain spaces.")
        elif kind == "string":
            if not isinstance(value, str) or "\n" in value or len(value) > 255:
                raise ValueError("must be one line of less than 255 characters")
        elif kind == "number":
            if not isinstance(value, int | float):
                raise ValueError("must be a number")
        elif kind == "date":
            datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=UTC)
        elif kind == "datetime":
            datetime.strptime(value, "%Y-%m-%dT%H:%M:%S.%f%z")
        elif kind == "user":
            if value.keys() != {"accountId"} or value["accountId"] not in self.users:
                raise ValueError("User does not exist")
            if item.id == "assignee" and self.users[value["accountId"]].type != "atlassian":
                raise ValueError("User cannot be assigned issues.")
        else:
            for option in value if kind == "array" else [value]:
                if option["id"] not in [known["id"] for known in item.options or []]:
                    raise ValueError("Option id is not valid")

    def _list_transitions(self, request: httpx.Request, reference: str) -> Json:
        issue = self._find(reference)
        with_fields = request.url.params.get("expand") == "transitions.fields"
        return {
            "transitions": [
                {
                    "id": item.id,
                    "name": item.name,
                    "to": self._show_status(item.to),
                    "hasScreen": bool(item.fields),
                    "isAvailable": True,
                    **({"fields": item.fields} if with_fields else {}),
                }
                for item in self._offered(issue)
            ]
        }

    def _offered(self, issue: Issue) -> list[Transition]:
        status = issue.fields["status"]["id"]
        return [item for item in self.transitions if item.start in (None, status)]

    def _do_transition(self, request: httpx.Request, reference: str) -> httpx.Response:
        issue = self._find(reference)
        body = json.loads(request.content)
        _only(body, "transition", "fields")
        chosen = [item for item in self._offered(issue) if item.id == body["transition"]["id"]]
        if not chosen:
            raise Refused(400, "It seems that you have tried to perform a workflow operation that "
                               "is not valid for the current state of this issue.")  # fmt: skip
        entries = body.get("fields", {})
        for name, item in chosen[0].fields.items():
            if item["required"] and not item["hasDefaultValue"] and name not in entries:
                raise Refused(400, **{name: f"{item['name']} is required."})
        for name in entries:
            if name not in chosen[0].fields:
                raise Refused(400, **{name: f"Field '{name}' cannot be set."})
        issue.fields["status"] = {"id": chosen[0].to}
        issue.fields.update(entries)
        self._touch(issue)
        return httpx.Response(204)

    def _list_comments(self, request: httpx.Request, reference: str) -> Json:
        issue = self._find(reference)
        if request.url.params.get("orderBy", "created") not in ("created", "-created", "+created"):
            raise Refused(400, "orderBy is not valid")
        comments = sorted(issue.comments, key=lambda item: item["created"])
        return _page(request, "comments", [self._show_comment(c, issue) for c in comments], 100)

    def _comment_list(self, request: httpx.Request) -> Json:
        ids = json.loads(request.content)["ids"]
        if not 1 <= len(ids) <= 1000 or not all(isinstance(item, int) for item in ids):
            raise Refused(400, "Invalid list of IDs")
        with_properties = "properties" in request.url.params.get("expand", "")
        values = [
            self._show_comment(comment, issue, with_properties)
            for issue in self.issues.values()
            for comment in issue.comments
            if int(comment["id"]) in ids
        ]
        return {"values": values, "isLast": True, "total": len(values)}

    def _add_comment(self, request: httpx.Request, reference: str) -> httpx.Response:
        issue = self._find(reference)
        body = json.loads(request.content)
        _only(body, "body", "visibility", "properties")
        _check_document(body["body"])
        if not body["body"]["content"]:
            raise Refused(400, comment="Comment body can not be empty!")
        visibility = body.get("visibility")
        if visibility and (visibility["type"] != "role" or visibility["value"] not in self.roles):
            raise Refused(400, commentLevel="You are currently not a member of the project role.")
        properties = {item["key"]: item["value"] for item in body.get("properties", [])}
        self.raw_comment(issue.id, body["body"], BOT, properties, visibility)
        return httpx.Response(201, json=self._show_comment(issue.comments[-1], issue))

    def _one_comment(self, reference: str, comment_id: str) -> tuple[Issue, Json]:
        issue = self._find(reference)
        for comment in issue.comments:
            if comment["id"] == comment_id:
                return issue, comment
        raise Refused(404, "Can not find a comment for the id")

    def _get_comment(self, request: httpx.Request, reference: str, comment_id: str) -> Json:
        issue, comment = self._one_comment(reference, comment_id)
        return self._show_comment(comment, issue)

    def _delete_comment(
        self, request: httpx.Request, reference: str, comment_id: str
    ) -> httpx.Response:
        issue, comment = self._one_comment(reference, comment_id)
        if not self.can_delete_comments:
            raise Refused(400, "You do not have the permission to delete the comment")
        issue.comments.remove(comment)
        self._touch(issue)
        return httpx.Response(204)

    def _add_attachment(self, request: httpx.Request, reference: str) -> Any:
        issue = self._find(reference)
        if request.headers.get("x-atlassian-token") != "no-check":
            return httpx.Response(403, text="XSRF check failed")
        if not self.can_attach:
            raise Refused(403, "You do not have permission to create attachments for this issue.")
        head = f"Content-Type: {request.headers['content-type']}\r\n\r\n".encode()
        message = BytesParser(EmailMessage, policy=HTTP).parsebytes(head + request.content)
        added = []
        for part in message.iter_parts():
            assert isinstance(part, EmailMessage)
            if part.get_param("name", header="content-disposition") != "file":
                raise Refused(400, "The name of the parameter must be file")
            # As browsers send it: UTF-8 without any encoding.
            name = re.search(rb'filename="([^"]*)"', request.content)
            content = part.get_payload(decode=True)
            assert name and isinstance(content, bytes)
            if len(content) > self.max_file:
                raise Refused(413, "The file is larger than the maximum size.")
            filename = unquote(name[1].decode())
            self._attach(issue, filename, part.get_content_type(), content, BOT)
            added.append(self._show_attachment(issue.attachments[-1]))
        return added

    def _download(self, request: httpx.Request, attachment_id: str) -> httpx.Response:
        if attachment_id not in self.files:
            raise Refused(404, f"The attachment with id '{attachment_id}' does not exist")
        if request.url.params.get("redirect") == "false" and not self.redirects_downloads:
            return httpx.Response(200, content=self.files[attachment_id])
        return httpx.Response(303, headers={"Location": f"{MEDIA}/file/{attachment_id}?token=abc"})


_RESOLUTION: Json = {
    "required": True,
    "hasDefaultValue": False,
    "name": "Resolution",
    "schema": {"type": "resolution", "system": "resolution"},
    "allowedValues": [{"id": "10100", "name": "Won't do"}, {"id": "10000", "name": "Done"}],
}
_ROUTES: list[tuple[str, str, Callable[..., Any]]] = [
    ("GET", "myself", FakeJira._myself),
    ("GET", "nothing", FakeJira._nothing),
    ("GET", "project/search", FakeJira._list_projects),
    ("GET", "project/([^/]+)/statuses", FakeJira._list_statuses),
    ("GET", "project/([^/]+)", FakeJira._get_project),
    ("GET", "issue/createmeta/([^/]+)/issuetypes", FakeJira._list_types),
    ("GET", "issue/createmeta/([^/]+)/issuetypes/([^/]+)", FakeJira._list_fields),
    ("GET", "search/jql", FakeJira._search),
    ("POST", "issue/bulkfetch", FakeJira._bulk_fetch),
    ("GET", "user/search", FakeJira._find_users),
    ("POST", "issue", FakeJira._create_issue),
    ("GET", "issue/([^/]+)", FakeJira._get_issue),
    ("PUT", "issue/([^/]+)", FakeJira._edit_issue),
    ("GET", "issue/([^/]+)/transitions", FakeJira._list_transitions),
    ("POST", "issue/([^/]+)/transitions", FakeJira._do_transition),
    ("GET", "issue/([^/]+)/comment", FakeJira._list_comments),
    ("POST", "issue/([^/]+)/comment", FakeJira._add_comment),
    ("GET", "issue/([^/]+)/comment/([^/]+)", FakeJira._get_comment),
    ("DELETE", "issue/([^/]+)/comment/([^/]+)", FakeJira._delete_comment),
    ("POST", "comment/list", FakeJira._comment_list),
    ("POST", "issue/([^/]+)/attachments", FakeJira._add_attachment),
    ("GET", "attachment/content/([^/]+)", FakeJira._download),
]


def _now() -> datetime:
    now = datetime.now(UTC)
    return now.replace(microsecond=now.microsecond // 1000 * 1000)


def _page(request: httpx.Request, key: str, items: list[Any], most: int) -> Json:
    start = int(request.url.params.get("startAt", 0))
    size = int(request.url.params.get("maxResults", 50))
    if size > most:
        raise Refused(400, f"Parameter 'maxResults' must not exceed the limit '{most}'")
    return {
        key: items[start : start + size],
        "startAt": start,
        "maxResults": size,
        "total": len(items),
    }


def _only(body: Json, *allowed: str) -> None:
    for name in body:
        if name not in allowed:
            raise Refused(400, f'Unrecognized field "{name}"')


def _parse_jql(
    jql: str, projects: set[str]
) -> tuple[Callable[[Indexed], bool], Callable[[Indexed], Any], bool]:
    """Understands only what the connector sends."""
    match = re.fullmatch(
        r"project = (?P<project>\d+)"
        r"( AND updated >= (?P<updated>\d+))?"
        r'( AND labels = "(?P<label>[^"\\]+)")?'
        r"( ORDER BY (?P<order>updated|key) (?P<direction>ASC|DESC))?",
        jql,
    )
    if not match:
        raise Refused(400, f"Error in the JQL Query: {jql}")
    if match["project"] not in projects:
        raise Refused(
            400, f"The value '{match['project']}' does not exist for the field 'project'."
        )

    def matches(item: Indexed) -> bool:
        # The search may know times only to the minute.
        minute = item.updated.replace(second=0, microsecond=0).timestamp() * 1000
        return (
            item.project_id == match["project"]
            and (not match["updated"] or minute >= int(match["updated"]))
            and (not match["label"] or match["label"].casefold() in map(str.casefold, item.labels))
        )

    def sort_key(item: Indexed) -> Any:
        return item.number if match["order"] == "key" else (item.updated, int(item.issue_id))

    # Jira promises no order if none is asked for, so this is the less convenient one.
    return matches, sort_key, match["direction"] != "ASC"


# The Atlassian Document Format, as in the JSON schema that Atlassian publishes. Only what can be
# written in Markdown may come from the connector, so there is nothing else here.

_TEXT = ("text", "hardBreak")
_LIST_PARTS = ("paragraph", "bulletList", "orderedList", "taskList", "codeBlock")
_CELL = ("paragraph", "blockquote", "bulletList", "orderedList", "rule", "heading", "codeBlock")
_ALLOWED: Mapping[str, tuple[tuple[str, ...], bool]] = {
    # What it can contain, and whether it must contain something.
    "doc": ((*_LIST_PARTS, "heading", "blockquote", "rule", "table"), False),
    "paragraph": (_TEXT, False),
    "heading": (_TEXT, False),
    "codeBlock": (("text",), False),
    "blockquote": (("paragraph", "bulletList", "orderedList", "codeBlock"), True),
    "bulletList": (("listItem",), True),
    "orderedList": (("listItem",), True),
    "listItem": (_LIST_PARTS, True),
    "taskList": (("taskItem", "taskList"), True),
    "taskItem": (_TEXT, False),
    "table": (("tableRow",), True),
    "tableRow": (("tableCell", "tableHeader"), True),
    "tableCell": (_CELL, True),
    "tableHeader": (_CELL, True),
}
_ATTRIBUTES: Mapping[str, dict[str, type]] = {
    "heading": {"level": int},
    "codeBlock": {"language": str},
    "orderedList": {"order": int},
    "taskList": {"localId": str},
    "taskItem": {"localId": str, "state": str},
}
_REQUIRED = {"heading", "taskList", "taskItem"}
_MARKS = {"strong", "em", "strike", "code", "link"}


def _check_document(document: Json) -> None:
    if problem := document_problem(document):
        raise Refused(400, comment=f"INVALID_INPUT: {problem}")


def document_problem(document: Json) -> str | None:
    """Why Jira would refuse it."""
    if not isinstance(document, dict) or document.get("type") != "doc":
        return "not a document"
    if document.get("version") != 1 or document.keys() != {"type", "version", "content"}:
        return "wrong version or properties of doc"
    if len(json.dumps(document)) > 5_000_000:
        return "CONTENT_LIMIT_EXCEEDED"
    waiting = [document]
    while waiting:
        node = waiting.pop()
        kind = node["type"]
        children, needs_content = _ALLOWED[kind]
        attributes = node.get("attrs", {})
        known = _ATTRIBUTES.get(kind, {})
        if kind != "doc" and node.keys() - {"type", "content", "attrs"}:
            return f"unknown properties of {kind}"
        if any(type(value) is not known.get(name) for name, value in attributes.items()) or (
            kind in _REQUIRED and attributes.keys() != known.keys()
        ):
            return f"wrong attributes of {kind}"
        if kind == "heading" and not 1 <= attributes["level"] <= 6:
            return "no such level of heading"
        if needs_content and not node.get("content"):
            return f"empty {kind}"
        for child in node.get("content", []):
            if child.get("type") not in children:
                return f"{child.get('type')} in {kind}"
            if child["type"] == "text":
                if problem := _text_problem(child, kind):
                    return problem
            elif child["type"] in ("hardBreak", "rule"):
                if child.keys() != {"type"}:
                    return f"unknown properties of {child['type']}"
            else:
                waiting.append(child)
    return None


def _text_problem(node: Json, parent: str) -> str | None:
    if node.keys() - {"type", "text", "marks"}:
        return "unknown properties of text"
    if not isinstance(node["text"], str) or not node["text"]:
        return "empty text"
    marks = [mark["type"] for mark in node.get("marks", [])]
    if marks and parent == "codeBlock":
        return "marks in codeBlock"
    if len(set(marks)) < len(marks) or set(marks) - _MARKS:
        return f"wrong marks: {marks}"
    if "code" in marks and set(marks) - {"code", "link"}:
        return "code together with other marks"
    for mark in node.get("marks", []):
        if mark["type"] != "link":
            if mark.keys() != {"type"}:
                return "attributes of a mark"
        elif not re.match(r"(https?://|mailto:)\S+$", mark["attrs"]["href"]):
            return "unsafe link"
    return None
