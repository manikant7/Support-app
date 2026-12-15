import asyncio
import base64
import hashlib
import hmac
import json
import re
import time
from collections.abc import AsyncIterator, Iterable, Mapping, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import ClassVar, Literal
from urllib.parse import quote

import httpx

from supportapp_connectors import (
    Account,
    AuthenticationFailed,
    Capabilities,
    Changed,
    ChangePage,
    Connector,
    FieldKind,
    FieldValue,
    InvalidWebhook,
    RateLimited,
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
)
from supportapp_servicenow.client import Client, Page, Row
from supportapp_servicenow.config import ServiceNowConfig, filter_fields
from supportapp_servicenow.schema import Schema, is_table_name, read_schema
from supportapp_servicenow.values import (
    decode,
    encode,
    format_time,
    from_journal,
    is_sys_id,
    parse_time,
    to_journal,
)

_PAGE_SIZE = 100
_UTC_NAMES = frozenset({"GMT", "UTC", "Etc/GMT", "Etc/UTC"})
_RESOLUTION_CODES = ("close_code", "resolution_code")
_RESOLUTION_NOTES = "close_notes"
_WEBHOOK_MAX_AGE = 300

_WEBHOOK_HELP = f"""\
Optional. A business rule tells support-app about changes within seconds. Without it, they are found
by asking regularly.

1. Enter 32 random bytes in Base64 as the webhook secret, such as the output of
   `openssl rand -base64 32`.
2. In ServiceNow, add two system properties of type string: `support_app.webhook_url` with the
   address of this webhook, and `support_app.webhook_secret` with the same secret. Mark the second
   as private, and allow only administrators to read it.
3. Under **System Definition > Business Rules**, add a rule for each linked table. Choose
   **Advanced**, When: **async**, Insert and Update, and paste the script below.
4. Add a second rule for the table with the same script, When: **after** and Delete.
5. For new files, add one for the table `sys_attachment` with the same script, When: **async** and
   Insert, with a condition such as `current.table_name == "incident"`.

If the connection is limited to some tickets, give the rules the same filter conditions.

```js
{Path(__file__).with_name("business_rule.js").read_text(encoding="utf-8").strip()}
```
"""


@dataclass(frozen=True, slots=True)
class _Position:
    """How far `list_changed` got in one table: behind the row with this time and ID."""

    time: str
    row_id: str = ""
    hidden: int = 0
    """Rows after it that the account cannot see."""


@dataclass(frozen=True, slots=True)
class _Found:
    time: str
    row_id: str
    ticket_id: str


def _raw(row: Row, name: str) -> str:
    """The stored value, where ServiceNow was asked for it together with the one to display."""
    value = row.get(name)
    if isinstance(value, dict):
        value = value.get("value")
    return "" if value is None else str(value)


def _shown(row: Row, name: str) -> str:
    value = row.get(name)
    return str(value.get("display_value") or "") if isinstance(value, dict) else ""


def _ticket_filter(text: str) -> str:
    return f"^{text}" if text else ""


class ServiceNowConnector(Connector[ServiceNowConfig]):
    """A scope is a table that extends task, and holds the records of exactly that table.

    Values that become part of an encoded query are checked first, because these queries have no
    way to escape "^", "," or "javascript:".
    """

    name: ClassVar[str] = "ServiceNow"
    config_model: ClassVar[type[ServiceNowConfig]] = ServiceNowConfig
    capabilities: ClassVar[Capabilities] = Capabilities(
        webhooks=True, internal_comments=True, attachments=True
    )
    webhook_help: ClassVar[str] = _WEBHOOK_HELP

    journal_waits: ClassVar[Sequence[float]] = (0, 0.5, 1, 2)
    """Seconds to wait before looking for a new comment, each time."""

    def __init__(self, config: ServiceNowConfig, http: httpx.AsyncClient) -> None:
        super().__init__(config, http)
        self._client = Client(config, http)
        self._user: Account | None = None
        self._schemas: dict[str, Schema] = {}
        self._tables: dict[str, str] = {}
        self._people: dict[str, RemotePerson] = {}

    # The account, tables and fields

    async def _account(self) -> Account:
        """Checks two things that everything else relies on."""
        if self._user is None:
            username = self.config.username
            page = await self._client.page(
                "table/sys_user",
                f"user_name={username}^sys_id=javascript:gs.getUserID()",
                "sys_id,user_name,name,time_zone",
                limit=1,
            )
            row = page.rows[0] if page.rows else {}
            if str(row.get("user_name", "")).casefold() != username.casefold():
                raise AuthenticationFailed(
                    f'ServiceNow accepts the credentials, but they do not belong to "{username}", '
                    "or that user cannot read its own sys_user record"
                )
            if row.get("time_zone") not in _UTC_NAMES:
                # Times in queries may be taken as being in this zone.
                raise RemoteRejected(
                    f'Set the time zone of the user "{username}" to GMT. Otherwise changes could '
                    "be missed"
                )
            self._user = Account(row["sys_id"], row.get("name") or username)
        return self._user

    async def test_connection(self) -> Account:
        account = await self._account()
        await self._schema("task")
        await self._client.page(
            "table/sys_journal_field", "elementINcomments,work_notes", "sys_id", limit=1
        )
        return account

    async def list_scopes(self) -> list[Scope]:
        fields = "sys_id,name,label,ws_access"
        query = "name=task"
        seen: set[str] = set()
        scopes = []
        while True:
            rows = await self._client.all_rows(
                "table/sys_db_object", f"{query}^ORDERBYsys_id", fields
            )
            new = {row["sys_id"]: row for row in rows if row["sys_id"] not in seen}
            if not new:
                break
            seen |= new.keys()
            scopes += [
                Scope(row["name"], f"{row.get('label') or row['name']} ({row['name']})")
                for row in new.values()
                if row["name"] != "task" and row.get("ws_access") != "false"
            ]
            query = f"super_classIN{','.join(new)}"
        if not seen:
            raise RemoteRejected("The integration user is not allowed to read sys_db_object")
        return sorted(scopes, key=lambda scope: scope.name)

    async def _schema(self, table: str) -> Schema:
        if table not in self._schemas:
            self._schemas[table] = await read_schema(self._client, table, self.config.language)
        return self._schemas[table]

    async def describe_fields(self, scope: str) -> list[RemoteField]:
        return [column.field for column in (await self._schema(scope)).columns.values()]

    # Changes

    async def list_changed(self, scope: str, since: datetime, page: str | None) -> ChangePage:
        """New files do not count as a change to the ticket in ServiceNow, so this goes through
        tickets and files at the same time, and returns what comes first in either."""
        if not is_table_name(scope):
            raise RemoteNotFound("There is no such table")
        await self._account()
        conditions = _ticket_filter(self.config.ticket_filter)
        if conditions:
            # ServiceNow ignores conditions on fields that do not exist.
            known = (await self._schema(scope)).elements
            for name in filter_fields(self.config.ticket_filter):
                if name not in known:
                    raise RemoteRejected(f'The filter uses "{name}", which {scope} does not have')

        positions: dict[str, _Position]
        if page is None:
            start = _Position(format_time(since))
            positions = {"tickets": start, "files": start}
        else:
            positions = {key: _Position(*value) for key, value in json.loads(page).items()}

        found: dict[str, list[_Found]] = {}
        more: dict[str, bool] = {}
        for source, position in positions.items():
            result = (
                await self._changed_tickets(scope, conditions, position)
                if source == "tickets"
                else await self._new_files(scope, position)
            )
            more[source] = result.more
            time_field = "sys_updated_on" if source == "tickets" else "sys_created_on"
            id_field = "sys_id" if source == "tickets" else "table_sys_id"
            found[source] = [
                _Found(_raw(row, time_field), row["sys_id"], row[id_field]) for row in result.rows
            ]

        # Nothing is known about what follows a page, so stop where the shorter one ends.
        ends = [
            found[source][-1].time if found[source] else position.time
            for source, position in positions.items()
            if more[source]
        ]
        end = min(ends, default=None)
        items: list[_Found] = []
        remaining: dict[str, list[str | int]] = {}
        for source, position in positions.items():
            ready = [row for row in found[source] if end is None or row.time <= end]
            items += ready if source == "tickets" else await self._wanted(scope, conditions, ready)
            if not found[source] and more[source]:
                hidden = position.hidden + _PAGE_SIZE
                remaining[source] = [position.time, position.row_id, hidden]
            elif ready and (more[source] or len(ready) < len(found[source])):
                remaining[source] = [ready[-1].time, ready[-1].row_id, 0]
            elif found[source] and not ready:
                remaining[source] = [position.time, position.row_id, position.hidden]
        items.sort(key=lambda row: row.time)
        return ChangePage(
            [Changed(row.ticket_id, parse_time(row.time)) for row in items],
            json.dumps(remaining) if remaining else None,
        )

    async def _changed_tickets(self, scope: str, conditions: str, position: _Position) -> Page:
        return await self._after(
            f"table/{scope}",
            "sys_updated_on",
            f"^sys_class_name={scope}{conditions}",
            "sys_id,sys_updated_on",
            position,
        )

    async def _new_files(self, scope: str, position: _Position) -> Page:
        return await self._after(
            "attachment", "sys_created_on", f"^table_name={scope}", "", position
        )

    async def _after(
        self, path: str, time_field: str, conditions: str, fields: str, position: _Position
    ) -> Page:
        """Continues behind a row instead of at a number, because rows move while others edit."""
        start = f"{time_field}>={position.time}"
        if position.row_id:
            # "^OR" only belongs to the condition before it.
            start += f"^{time_field}>{position.time}^ORsys_id>{position.row_id}"
        return await self._client.page(
            path,
            f"{start}{conditions}^ORDERBY{time_field}^ORDERBYsys_id",
            fields,
            limit=_PAGE_SIZE,
            offset=position.hidden,
        )

    async def _wanted(self, scope: str, conditions: str, files: list[_Found]) -> list[_Found]:
        """Without the files of tickets that the filter leaves out."""
        if not files or not conditions:
            return files
        ids = ",".join(sorted({file.ticket_id for file in files if is_sys_id(file.ticket_id)}))
        page = await self._client.page(
            f"table/{scope}", f"sys_idIN{ids}{conditions}^ORDERBYsys_id", "sys_id", limit=_PAGE_SIZE
        )
        wanted = {row["sys_id"] for row in page.rows}
        return [file for file in files if file.ticket_id in wanted]

    # Tickets

    async def _base(self, ticket_id: str) -> Row:
        """What every task has. Also finds out the table, which the ID does not say."""
        if not is_sys_id(ticket_id):
            raise RemoteNotFound("This is not the ID of a ticket")
        row: Row
        row, _ = await self._client.result(
            "GET",
            f"table/task/{ticket_id}",
            params={
                "sysparm_fields": "sys_id,sys_class_name,sys_mod_count",
                "sysparm_exclude_reference_link": "true",
            },
        )
        table = str(row.get("sys_class_name") or "")
        if not is_table_name(table):
            raise RemoteUnavailable("ServiceNow did not say which table the ticket is in")
        self._tables[ticket_id] = table
        return row

    async def _table(self, ticket_id: str) -> str:
        if ticket_id not in self._tables:
            await self._base(ticket_id)
        return self._tables[ticket_id]

    async def fetch_ticket(self, ticket_id: str) -> RemoteTicket:
        table = await self._table(ticket_id)
        columns = (await self._schema(table)).columns
        people_fields = [name for name in columns if columns[name].field.kind is FieldKind.PERSON]
        names = ["sys_id", "number", "sys_created_on", "sys_updated_on", *columns]
        row, _ = await self._client.result(
            "GET",
            f"table/{table}/{ticket_id}",
            params={
                "sysparm_fields": ",".join([*names, *(f"{name}.email" for name in people_fields)]),
                "sysparm_display_value": "all",
                "sysparm_exclude_reference_link": "true",
            },
        )
        people = {}
        for name in people_fields:
            if person_id := _raw(row, name):
                email = _raw(row, f"{name}.email") or None
                people[person_id] = RemotePerson(person_id, _shown(row, name) or person_id, email)
        link = quote(f"{table}.do?sys_id={ticket_id}", safe="")
        return RemoteTicket(
            id=ticket_id,
            key=_raw(row, "number") or ticket_id,
            url=f"{self.config.instance_url}/nav_to.do?uri={link}",
            scope=table,
            created_at=parse_time(_raw(row, "sys_created_on")),
            updated_at=parse_time(_raw(row, "sys_updated_on")),
            fields={name: decode(column, _raw(row, name)) for name, column in columns.items()},
            people=people,
        )

    async def find_by_marker(self, scope: str, marker: str) -> str | None:
        if not is_table_name(scope) or not re.fullmatch(r"[A-Za-z0-9-]+", marker):
            return None
        page = await self._client.page(
            f"table/{scope}",
            f"correlation_id={marker}^sys_class_name={scope}^ORDERBYsys_created_on",
            "sys_id,correlation_id",
            limit=10,
        )
        # ServiceNow compares without regard to case, and ignores conditions it does not understand.
        return next((row["sys_id"] for row in page.rows if row["correlation_id"] == marker), None)

    def _body(self, schema: Schema, fields: Mapping[str, FieldValue]) -> dict[str, str]:
        body = {}
        for name, value in fields.items():
            column = schema.columns.get(name)
            # ServiceNow would ignore both without saying so.
            if column is None:
                raise RemoteRejected(f'There is no field "{name[:100]}"')
            if not column.field.writable:
                raise RemoteRejected(f"{column.field.name} is set by ServiceNow itself")
            body[name] = encode(column, value)
        return body

    async def create_ticket(
        self, scope: str, fields: Mapping[str, FieldValue], marker: str
    ) -> RemoteTicket:
        schema = await self._schema(scope)
        body = self._body(schema, fields)
        # Many tables only allow a new record to have the first state.
        status = body.pop("state", "")
        created, _ = await self._client.result(
            "POST",
            f"table/{scope}",
            params={"sysparm_fields": "sys_id,state", "sysparm_exclude_reference_link": "true"},
            json={**body, "correlation_id": marker, "correlation_display": "support-app"},
        )
        ticket_id = created["sys_id"]
        self._tables[ticket_id] = scope
        if status and status != created.get("state"):
            # If this fails, the caller sees that the status is another one.
            with suppress(RemoteRejected, RemoteUnavailable, RateLimited):
                await self._patch(ticket_id, schema, {"state": status})
        return await self.fetch_ticket(ticket_id)

    async def update_ticket(self, ticket_id: str, fields: Mapping[str, FieldValue]) -> RemoteTicket:
        schema = await self._schema(await self._table(ticket_id))
        if body := self._body(schema, fields):
            await self._patch(ticket_id, schema, body)
        return await self.fetch_ticket(ticket_id)

    async def _patch(self, ticket_id: str, schema: Schema, body: dict[str, str]) -> None:
        path = f"table/{self._tables[ticket_id]}/{ticket_id}"
        params = {"sysparm_fields": "sys_id", "sysparm_exclude_reference_link": "true"}
        try:
            await self._client.result("PATCH", path, params=params, json=body)
        except RemoteRejected:
            # Probably a resolution is missing. Which states need one is up to the instance, so
            # give it only when asked for. A refused change has had no effect.
            resolution = await self._resolution(path, schema, body) if "state" in body else {}
            if not resolution:
                raise
            await self._client.result("PATCH", path, params=params, json={**body, **resolution})

    async def _resolution(self, path: str, schema: Schema, body: dict[str, str]) -> dict[str, str]:
        wanted = {}
        if code := self.config.resolution_code:
            for name in _RESOLUTION_CODES:
                column = schema.columns.get(name)
                if column and code in [choice.id for choice in column.field.choices]:
                    wanted[name] = code
        if self.config.resolution_notes and _RESOLUTION_NOTES in schema.columns:
            column = schema.columns[_RESOLUTION_NOTES]
            wanted[_RESOLUTION_NOTES] = encode(column, self.config.resolution_notes)
        wanted = {name: value for name, value in wanted.items() if not body.get(name)}
        if not wanted:
            return {}
        params = {"sysparm_fields": ",".join(wanted)}
        row, _ = await self._client.result("GET", path, params=params)
        # What someone wrote stays, unless this change empties it.
        return {name: value for name, value in wanted.items() if name in body or not row.get(name)}

    # People

    async def find_person(self, email: str) -> RemotePerson | None:
        """None if several active users have this address, because any of them could be wrong."""
        if not re.fullmatch(r"[^\s\^,=<>!:@][^\s\^,:@]*@[^\s\^,:@]+", email):
            return None
        page = await self._client.page(
            "table/sys_user",
            f"email={email}^active=true^ORDERBYsys_id",
            "sys_id,name,user_name,email",
            limit=2,
        )
        rows = [row for row in page.rows if str(row.get("email")).casefold() == email.casefold()]
        return self._person(rows[0]) if len(rows) == 1 else None

    @staticmethod
    def _person(row: Row) -> RemotePerson:
        name = row.get("name") or row.get("user_name") or row["sys_id"]
        return RemotePerson(row["sys_id"], name, row.get("email") or None)

    async def _authors(self, logins: Iterable[str]) -> dict[str, RemotePerson]:
        """Journals and files only say the user ID of their author."""
        missing = {login for login in logins if login not in self._people}
        safe = sorted(login for login in missing if login and not re.search(r"[\^,:\s]", login))
        for start in range(0, len(safe), 50):
            page = await self._client.page(
                "table/sys_user",
                f"user_nameIN{','.join(safe[start : start + 50])}^ORDERBYsys_id",
                "sys_id,name,user_name,email",
                limit=100,
            )
            for row in page.rows:
                self._people[row["user_name"]] = self._person(row)
        for login in missing - self._people.keys():
            self._people[login] = RemotePerson(login or "unknown", login or "Unknown")
        return self._people

    def _is_own(self, login: str) -> bool:
        return login.casefold() == self.config.username.casefold()

    # Comments

    async def _journal(self, ticket_id: str, elements: str) -> list[Row]:
        if not is_sys_id(ticket_id):
            raise RemoteNotFound("This is not the ID of a ticket")
        rows = await self._client.all_rows(
            "table/sys_journal_field",
            f"element_id={ticket_id}^elementIN{elements}^ORDERBYsys_created_on^ORDERBYsys_id",
            "sys_id,element_id,element,value,sys_created_on,sys_created_by",
        )
        return [row for row in rows if row.get("element_id") == ticket_id]

    async def _comments(self, rows: list[Row]) -> list[RemoteComment]:
        authors = await self._authors(row["sys_created_by"] for row in rows)
        return [
            RemoteComment(
                id=row["sys_id"],
                body=from_journal(row["value"]),
                internal=row["element"] != "comments",
                author=authors[row["sys_created_by"]],
                created_at=parse_time(row["sys_created_on"]),
                is_own=self._is_own(row["sys_created_by"]),
            )
            for row in rows
        ]

    async def list_comments(self, ticket_id: str) -> list[RemoteComment]:
        return await self._comments(await self._journal(ticket_id, "comments,work_notes"))

    async def add_comment(
        self, ticket_id: str, body: str, *, internal: bool, marker: str
    ) -> RemoteComment:
        element: Literal["work_notes", "comments"] = "work_notes" if internal else "comments"
        text = to_journal(body)
        before = await self._base(ticket_id)
        known = {row["sys_id"] for row in await self._journal(ticket_id, element)}
        after, _ = await self._client.result(
            "PATCH",
            f"table/{self._tables[ticket_id]}/{ticket_id}",
            params={"sysparm_fields": "sys_mod_count"},
            json={element: text},
        )
        # The answer does not contain the new entry.
        for wait in self.journal_waits:
            await asyncio.sleep(wait)
            new = [
                row
                for row in await self._journal(ticket_id, element)
                if row["sys_id"] not in known and self._is_own(row["sys_created_by"])
            ]
            if new:
                same = [row for row in new if row["value"].strip() == text.strip()]
                return (await self._comments([(same or new)[-1]]))[0]
        if after.get("sys_mod_count") == before.get("sys_mod_count"):
            raise RemoteRejected(
                f"ServiceNow ignored the comment. May the integration user write to {element}?"
            )
        raise RemoteUnavailable("ServiceNow took the comment, but does not show it yet")

    # Files

    async def _file(self, row: Row) -> RemoteAttachment:
        login = row.get("sys_created_by") or ""
        size = str(row.get("size_bytes") or "")
        return RemoteAttachment(
            id=row["sys_id"],
            filename=row["file_name"],
            content_type=row.get("content_type") or "application/octet-stream",
            size=int(size) if size.isdecimal() else 0,
            author=(await self._authors([login]))[login],
            created_at=parse_time(row["sys_created_on"]),
            is_own=self._is_own(login),
        )

    async def list_attachments(self, ticket_id: str) -> list[RemoteAttachment]:
        if not is_sys_id(ticket_id):
            raise RemoteNotFound("This is not the ID of a ticket")
        rows = await self._client.all_rows(
            "attachment", f"table_sys_id={ticket_id}^ORDERBYsys_created_on^ORDERBYsys_id", ""
        )
        # Thumbnails and pictures in fields have a prefix before the name of the table.
        rows = [
            row
            for row in rows
            if row["table_sys_id"] == ticket_id and not row["table_name"].startswith("ZZ_YY")
        ]
        await self._authors({row.get("sys_created_by") or "" for row in rows})
        return [await self._file(row) for row in rows]

    async def add_attachment(
        self, ticket_id: str, filename: str, content_type: str, content: bytes
    ) -> RemoteAttachment:
        if not re.fullmatch(r"[\w.+-]+/[\w.+-]+(; ?[\w.+-]+=[\w.+-]+)*", content_type, re.ASCII):
            content_type = "application/octet-stream"
        row, _ = await self._client.result(
            "POST",
            "attachment/file",
            params={
                "table_name": await self._table(ticket_id),
                "table_sys_id": ticket_id,
                "file_name": filename,
            },
            content=content,
            headers={"content-type": content_type},
        )
        return await self._file(row)

    async def download_attachment(self, ticket_id: str, attachment_id: str) -> AsyncIterator[bytes]:
        if not is_sys_id(attachment_id):
            raise RemoteNotFound("This is not the ID of a file")
        response = await self._client.send(
            "GET", f"attachment/{attachment_id}/file", headers={"accept": "*/*"}, stream=True
        )
        try:
            async for chunk in response.aiter_bytes():
                yield chunk
        except httpx.TransportError as error:
            raise RemoteUnavailable("The download was interrupted") from error
        finally:
            await response.aclose()

    # Webhooks

    def parse_webhook(self, headers: Mapping[str, str], body: bytes) -> list[WebhookEvent]:
        """The signature covers the time, so that nobody can send an old request again later."""
        if self.config.webhook_secret is None:
            raise InvalidWebhook("This connection has no webhook secret")
        timestamp = headers.get("x-support-app-timestamp", "")
        expected = sign(self.config.webhook_secret.get_secret_value(), timestamp, body)
        signature = headers.get("x-support-app-signature", "")
        if not hmac.compare_digest(expected.encode(), signature.encode()):
            raise InvalidWebhook("The signature is wrong")
        if not re.fullmatch(r"[0-9]{1,12}", timestamp):
            raise InvalidWebhook("The time is missing")
        if abs(time.time() - int(timestamp)) > _WEBHOOK_MAX_AGE:
            raise InvalidWebhook("The request is too old, or the clocks differ")
        try:
            data = json.loads(body)
            kind, ticket_id = data["event"], data["sys_id"]
        except (ValueError, TypeError, KeyError) as error:
            raise InvalidWebhook("The content is not what the business rule sends") from error
        if kind not in ("changed", "deleted") or not isinstance(ticket_id, str):
            raise InvalidWebhook("The content is not what the business rule sends")
        if not is_sys_id(ticket_id):
            raise InvalidWebhook("The content is not what the business rule sends")
        return [WebhookEvent(kind, ticket_id)]


def sign(secret: str, timestamp: str, body: bytes) -> str:
    """The same as generateMac in business_rule.js."""
    message = timestamp.encode() + b"." + body
    digest = hmac.digest(base64.b64decode(secret), message, hashlib.sha256)
    return base64.b64encode(digest).decode()
