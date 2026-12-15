"""An imitation of ServiceNow for tests, held in memory.

It has those parts of the Table, Attachment and OAuth interfaces that the connector uses, with the
habits that matter: unknown fields are ignored in queries and changes, times have no fractions of
seconds, rows that the account may not see leave gaps in pages, invalid choices are stored, long
texts are cut off, and business rules refuse changes with 403. It stops the test if the connector
uses a query that it does not know.
"""

import base64
import json
import re
import secrets
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

import httpx
from markdown_it import MarkdownIt

from supportapp_connectors import FieldValue
from supportapp_connectors.testing import Failure, FakeRemote, SignedRequest
from supportapp_servicenow.config import ServiceNowConfig
from supportapp_servicenow.connector import ServiceNowConnector, sign

type Row = dict[str, str]

HOST = "example.service-now.com"
ADDRESS = f"https://{HOST}"
WEBHOOK_SECRET = base64.b64encode(b"0123456789abcdef0123456789abcdef").decode()
_PASSWORD = "integration-password"  # noqa: S105
_CLIENT_SECRET = "oauth-client-secret"  # noqa: S105
_FORMAT = "%Y-%m-%d %H:%M:%S"
_TASKS = {  # Table, parent and label
    "task": ("", "Task"),
    "incident": ("task", "Incident"),
    "problem": ("task", "Problem"),
    "change_request": ("task", "Change Request"),
    "sc_request": ("task", "Request"),
    "sc_req_item": ("task", "Requested Item"),
    "sc_task": ("task", "Catalog Task"),
    "u_security_incident": ("incident", "Security Incident"),
}
_PREFIXES = {"incident": "INC", "problem": "PRB", "change_request": "CHG"}
_PRIORITIES = {  # By impact and urgency, as in a new instance
    **{("1", "1"): "1", ("1", "2"): "2", ("2", "1"): "2", ("2", "2"): "3"},
    **{("1", "3"): "3", ("3", "1"): "3", ("2", "3"): "4", ("3", "2"): "4", ("3", "3"): "5"},
}


@dataclass
class FakeColumn:
    table: str
    element: str
    label: str
    type: str = "string"
    length: int = 40
    reference: str = ""
    choices: dict[str, str] = field(default_factory=dict)
    inactive: dict[str, str] = field(default_factory=dict)
    read_only: bool = False
    mandatory: bool = False
    default: str = ""

    def entry(self) -> Row:
        return {
            "name": self.table,
            "element": self.element,
            "column_label": self.label,
            "internal_type": self.type,
            "reference": self.reference,
            "max_length": str(self.length),
            "mandatory": str(self.mandatory).lower(),
            "read_only": str(self.read_only).lower(),
            "virtual": "false",
            "choice": "1" if self.choices else "0",
            "default_value": self.default,
            "active": "true",
        }


def _columns() -> list[FakeColumn]:
    level = {"1": "1 - High", "2": "2 - Medium", "3": "3 - Low"}
    priorities = ("1 - Critical", "2 - High", "3 - Moderate", "4 - Low", "5 - Planning")
    person: dict[str, Any] = {"type": "reference", "length": 32, "reference": "sys_user"}
    when: dict[str, Any] = {"type": "glide_date_time"}
    task_states = ("Open", "Work in Progress", "Closed Complete", "Closed Incomplete")
    incident_states = {"1": "New", "2": "In Progress", "3": "On Hold"}
    incident_states |= {"6": "Resolved", "7": "Closed", "8": "Canceled"}
    codes = ("Solution provided", "No resolution provided", "Duplicate")
    categories = {"inquiry": "Inquiry / Help", "software": "Software", "hardware": "Hardware"}
    column = FakeColumn
    return [
        column("task", "sys_id", "Sys ID", "GUID", 32),
        column("task", "sys_class_name", "Task type", "sys_class_name", 80),
        column("task", "sys_created_on", "Created", **when),
        column("task", "sys_created_by", "Created by"),
        column("task", "sys_updated_on", "Updated", **when),
        column("task", "sys_updated_by", "Updated by"),
        column("task", "sys_mod_count", "Updates", "integer"),
        column("task", "number", "Number"),
        column("task", "short_description", "Short description", length=160),
        column("task", "description", "Description", length=4000),
        column("task", "correlation_id", "Correlation ID", length=100),
        column("task", "correlation_display", "Correlation display", length=100),
        column("task", "active", "Active", "boolean", default="true"),
        column("task", "comments", "Additional comments", "journal_input", 4000),
        column("task", "work_notes", "Work notes", "journal_input", 4000),
        column("task", "assigned_to", "Assigned to", **person),
        column("task", "assignment_group", "Assignment group", "reference", 32, "sys_user_group"),
        column("task", "opened_by", "Opened by", **person),
        column("task", "opened_at", "Opened", **when),
        column("task", "closed_at", "Closed", **when),
        column("task", "due_date", "Due date", "due_date"),
        column("task", "close_notes", "Close notes", length=4000),
        column("task", "impact", "Impact", "integer", choices=level, default="3"),
        column("task", "urgency", "Urgency", "integer", choices=level, default="3"),
        column(
            "task",
            "priority",
            "Priority",
            "integer",
            choices={str(number): name for number, name in enumerate(priorities, start=1)},
            default="4",
        ),
        column(
            "task",
            "state",
            "State",
            "integer",
            choices={str(number): name for number, name in enumerate(task_states, start=1)},
            inactive={"-5": "Pending"},
            default="1",
        ),
        column(
            "incident",
            "state",
            "State",
            "integer",
            choices=incident_states,
            inactive={"4": "Awaiting Evidence"},
            default="1",
        ),
        column("incident", "incident_state", "State", "integer", choices=incident_states),
        column("incident", "caller_id", "Caller", mandatory=True, **person),
        column("incident", "category", "Category", choices=categories),
        column("incident", "close_code", "Resolution code", choices={code: code for code in codes}),
        column("incident", "reopen_count", "Reopen count", "integer"),
        column("incident", "u_impact_text", "Business impact", "html", 8000),
        column("incident", "u_go_live", "Go-live", "glide_date"),
        column("incident", "u_users", "Affected users", "integer"),
        column("incident", "u_cost", "Cost", "decimal", 15),
        column("incident", "u_vip", "VIP", "boolean"),
        column("incident", "u_external", "External reference", read_only=True),
        column("incident", "location", "Location", "reference", 32, "cmn_location"),
        column("sc_req_item", "requested_for", "Requested for", **person),
    ]


class _ErrorAnswer(Exception):  # noqa: N818
    def __init__(self, status: int, message: str, detail: str = "") -> None:
        self.response = httpx.Response(
            status,
            json={"error": {"message": message, "detail": detail or None}, "status": "failure"},
        )


def needs_resolution(old: Row, new: Row) -> str | None:
    """As the data policy of a new instance."""
    if new["sys_class_name"] != "incident" or new["state"] not in ("6", "7"):
        return None
    labels = {"close_code": "Resolution code", "close_notes": "Resolution notes"}
    missing = ", ".join(label for name, label in labels.items() if not new[name])
    if not missing:
        return None
    return f"Data Policy Exception: The following fields are mandatory: {missing}"


class FakeServiceNow(FakeRemote):
    scope = "incident"
    known_email = "abel.tuter@example.com"
    whole_seconds = True

    def __init__(
        self, *, oauth: bool = False, ticket_filter: str = "", time_zone: str = "GMT"
    ) -> None:
        self.oauth = oauth
        self.ticket_filter = ticket_filter
        self.requests: list[httpx.Request] = []
        self.hidden: set[str] = set()
        """IDs of rows, in any table, that the integration user cannot see."""
        self.forbidden_tables: set[str] = set()
        """Reading them is answered with 403."""
        self.not_writable: set[str] = set()
        """Fields that the integration user cannot change. Such changes are ignored."""
        self.refuse: Callable[[Row, Row], str | None] = needs_resolution
        """A business rule. Gets the record as it is and as it would be, and says what is wrong."""
        self.journal_delay = 0
        """How many queries do not find a new journal entry yet."""
        self.count_header = True
        self.link_header = True
        self.token_lifetime = 1800
        self._tokens: dict[str, float] = {}
        self._refuse_token = False
        self._failures: list[tuple[Failure, bool, bool]] = []
        self._frozen: datetime | None = None
        self._number = 10000
        self.columns = _columns()
        self.tasks: dict[str, Row] = {}
        self.journal: dict[str, Row] = {}
        self._journal_waits: dict[str, int] = {}
        self.files: dict[str, Row] = {}
        self._contents: dict[str, bytes] = {}
        self.users: dict[str, Row] = {}
        names = ("Support App", "Abel Tuter", "Beth Anglin")
        for name in names:
            login = name.lower().replace(" ", ".")
            self.add_user(login, name, f"{login}@example.com")
        self.me = next(iter(self.users.values()))
        self.me["time_zone"] = time_zone

    # What other people do

    def connector(self) -> ServiceNowConnector:
        credentials: dict[str, Any] = (
            {"client_id": "client", "client_secret": _CLIENT_SECRET}
            if self.oauth
            else {"password": _PASSWORD}
        )
        config = ServiceNowConfig(
            instance_url=ADDRESS,
            username=self.me["user_name"],
            ticket_filter=self.ticket_filter,
            resolution_code="Solution provided",
            resolution_notes="Resolved in support-app.",
            webhook_secret=WEBHOOK_SECRET,
            **credentials,
        )
        http = httpx.AsyncClient(transport=httpx.MockTransport(self._handle))
        return ServiceNowConnector(config, http)

    def add_user(self, login: str, name: str, email: str, *, active: bool = True) -> str:
        user_id = secrets.token_hex(16)
        self.users[user_id] = {
            "sys_id": user_id,
            "user_name": login,
            "name": name,
            "email": email,
            "active": str(active).lower(),
            "time_zone": "",
        }
        return user_id

    def freeze(self, now: datetime | None) -> None:
        """Let everything from now on happen in the same second. None lets time pass again."""
        self._frozen = now

    def create(self, fields: dict[str, FieldValue], table: str | None = None) -> str:
        row = self._insert(table or self.scope, self._by_people(fields), "beth.anglin")
        return row["sys_id"]

    def edit(self, ticket_id: str, fields: dict[str, FieldValue]) -> None:
        row = self.tasks[ticket_id]
        values = self._by_people(fields)
        for name in ("close_code", "close_notes"):
            if name not in fields and row.get(name):
                values.pop(name, None)  # What is there already satisfies the form.
        self._change(row, values, "beth.anglin")

    def comment(
        self, ticket_id: str, body: str, *, internal: bool, email: str | None = None
    ) -> str:
        login = "beth.anglin"
        if email is not None:
            login = next(u["user_name"] for u in self.users.values() if u["email"] == email)
        before = set(self.journal)
        element = "work_notes" if internal else "comments"
        self._change(self.tasks[ticket_id], {element: body}, login)
        return next(entry for entry in self.journal if entry not in before)

    def attach(self, ticket_id: str, filename: str, content: bytes) -> str:
        return self._store_file(
            self.tasks[ticket_id], filename, "application/octet-stream", content, "beth.anglin"
        )["sys_id"]

    def delete(self, ticket_id: str) -> None:
        del self.tasks[ticket_id]
        self.journal = {k: v for k, v in self.journal.items() if v["element_id"] != ticket_id}
        self.files = {k: v for k, v in self.files.items() if v["table_sys_id"] != ticket_id}

    def count(self) -> int:
        return len(self.tasks)

    def webhook(
        self, ticket_id: str, kind: Literal["changed", "deleted"] = "changed"
    ) -> SignedRequest:
        table = self.tasks[ticket_id]["sys_class_name"] if ticket_id in self.tasks else self.scope
        data = {"event": kind, "table": table, "sys_id": ticket_id}
        body = json.dumps(data, separators=(",", ":")).encode()  # as JSON.stringify writes it
        timestamp = str(int(time.time()))
        return SignedRequest(
            {
                "content-type": "application/json",
                "x-support-app-timestamp": timestamp,
                "x-support-app-signature": sign(WEBHOOK_SECRET, timestamp, body),
            },
            body,
        )

    def fail_next(
        self, failure: Failure, *, after_effect: bool = False, writes: bool = False
    ) -> None:
        self._failures.append((failure, after_effect, writes))

    def end_tokens(self) -> None:
        """Before their time."""
        self._tokens.clear()

    # The database

    def _now(self) -> datetime:
        return (self._frozen or datetime.now(UTC)).replace(microsecond=0)

    def _ancestry(self, table: str) -> list[str]:
        names = []
        while table:
            names.append(table)
            table = _TASKS[table][0]
        return names

    def _table_columns(self, table: str) -> dict[str, FakeColumn]:
        found: dict[str, FakeColumn] = {}
        for name in self._ancestry(table):
            for column in self.columns:
                if column.table == name:
                    found.setdefault(column.element, column)
        return found

    def _by_people(self, fields: dict[str, FieldValue]) -> Row:
        """Values from RemoteTicket.fields as they are stored, completed as a form demands."""
        types = {column.element: column.type for column in self.columns}
        values = {}
        for name, value in fields.items():
            if value is None:
                values[name] = ""
            elif isinstance(value, bool):
                values[name] = str(value).lower()
            elif types[name] in ("glide_date_time", "due_date"):
                time_ = datetime.fromisoformat(str(value)).astimezone(UTC)
                values[name] = time_.strftime(_FORMAT)
            elif types[name] == "html":
                values[name] = MarkdownIt().render(str(value))
            else:
                values[name] = str(value)
        if priority := values.pop("priority", None):
            # Nobody can choose it, but only what leads to it.
            values["impact"], values["urgency"] = next(
                key for key, result in _PRIORITIES.items() if result == priority
            )
        if values.get("state") in ("6", "7"):
            values = {"close_code": "Duplicate", "close_notes": "Done", **values}
        return values

    def _insert(self, table: str, values: Row, login: str) -> Row:
        now = self._now().strftime(_FORMAT)
        self._number += 1
        row = {name: column.default for name, column in self._table_columns(table).items()}
        row |= {
            "sys_id": secrets.token_hex(16),
            "sys_class_name": table,
            "number": f"{_PREFIXES.get(table, 'TASK')}{self._number:07}",
            "sys_created_on": now,
            "sys_created_by": login,
            "opened_at": now,
            "sys_mod_count": "-1",
        }
        self._change(row, values, login)
        return row

    def _change(self, row: Row, values: Row, login: str) -> None:
        columns = self._table_columns(row["sys_class_name"])
        new = dict(row)
        entries = {}
        for name, value in values.items():
            column = columns.get(name)
            if column is None or name.startswith("sys_"):
                continue
            if column.type == "journal_input":
                if value.strip():
                    entries[name] = value
            elif column.type == "integer" and not re.fullmatch(r"(-?\d+)?", value):
                continue
            else:
                new[name] = value[: column.length]
        if row["sys_class_name"] in ("incident", "problem"):
            new["priority"] = _PRIORITIES.get((new["impact"], new["urgency"]), new["priority"])
        if problem := self.refuse(row, new):
            raise _ErrorAnswer(403, "Operation Failed", problem)
        if new == row and not entries and row["sys_id"] in self.tasks:
            return  # Nothing is saved if nothing is different.
        now = self._now()
        # Two entries in the same second have no order. People are slower than tests.
        for entry in self.journal.values() if entries else ():
            if entry["element_id"] == row["sys_id"]:
                last = datetime.strptime(entry["sys_created_on"], _FORMAT).replace(tzinfo=UTC)
                now = max(now, last + timedelta(seconds=1))
        new["sys_updated_on"] = now.strftime(_FORMAT)
        new["sys_updated_by"] = login
        new["sys_mod_count"] = str(int(row["sys_mod_count"]) + 1)
        row.update(new)
        self.tasks[row["sys_id"]] = row
        for name, value in entries.items():
            entry_id = secrets.token_hex(16)
            self._journal_waits[entry_id] = self.journal_delay
            self.journal[entry_id] = {
                "sys_id": entry_id,
                "name": row["sys_class_name"],
                "element": name,
                "element_id": row["sys_id"],
                "value": value,
                "sys_created_on": now.strftime(_FORMAT),
                "sys_created_by": login,
            }

    def _store_file(
        self, task: Row, filename: str, content_type: str, content: bytes, login: str
    ) -> Row:
        """Does not count as a change to the task."""
        file_id = secrets.token_hex(16)
        self._contents[file_id] = content
        self.files[file_id] = {
            "sys_id": file_id,
            "file_name": filename,
            "content_type": content_type,
            "size_bytes": str(len(content)),
            "table_name": task["sys_class_name"],
            "table_sys_id": task["sys_id"],
            "sys_created_on": self._now().strftime(_FORMAT),
            "sys_created_by": login,
            "download_link": f"{ADDRESS}/api/now/attachment/{file_id}/file",
        }
        return self.files[file_id]

    def _rows(self, table: str) -> list[Row]:
        if table in self.forbidden_tables:
            raise _ErrorAnswer(403, "User Not Authorized", "Failed API level ACL Validation")
        if table in _TASKS:
            rows = self.tasks.values()
            return [row for row in rows if table in self._ancestry(row["sys_class_name"])]
        match table:
            case "sys_user":
                return list(self.users.values())
            case "sys_attachment":
                return list(self.files.values())
            case "sys_journal_field":
                visible = []
                for entry_id, row in self.journal.items():
                    if self._journal_waits[entry_id] > 0:
                        self._journal_waits[entry_id] -= 1
                    else:
                        visible.append(row)
                return visible
            case "sys_db_object":
                return [self._db_object(name) for name in _TASKS]
            case "sys_dictionary":
                rows_ = [column.entry() for column in self.columns]
                # There is also an entry for each table itself.
                for name in _TASKS:
                    rows_.append({"name": name, "element": "", "active": "true"})
                return [{"sys_id": f"d{number}", **row} for number, row in enumerate(rows_)]
            case "sys_choice":
                return list(self._choices())
        raise _ErrorAnswer(400, f"Invalid table {table}")

    def _db_object(self, name: str) -> Row:
        parent, label = _TASKS[name]
        row = {
            "sys_id": f"table-{name}",
            "name": name,
            "label": label,
            "ws_access": "true",
            "super_class": f"table-{parent}" if parent else "",
        }
        for depth, ancestor in enumerate(self._ancestry(name)[1:], start=1):
            row[".".join(["super_class"] * depth + ["name"])] = ancestor
        return row

    def _choices(self) -> Iterable[Row]:
        number = 0
        for column in self.columns:
            for language, suffix in (("en", ""), ("de", " (de)")):
                choices = [(value, label, "false") for value, label in column.choices.items()]
                choices += [(value, label, "true") for value, label in column.inactive.items()]
                for value, label, inactive in choices:
                    number += 1
                    yield {
                        "sys_id": f"c{number}",
                        "name": column.table,
                        "element": column.element,
                        "value": value,
                        "label": label + suffix,
                        "language": language,
                        "inactive": inactive,
                        "sequence": f"{number:05}",
                    }

    # Queries

    def _condition(self, text: str, known: set[str]) -> Callable[[Row], bool]:
        match = re.fullmatch(
            r"([a-z_.]+)(ISNOTEMPTY|ISEMPTY|IN|STARTSWITH|!=|>=|<=|=|>|<)(.*)", text, re.DOTALL
        )
        assert match, f"The fake does not know the condition {text!r}"
        name, operator, value = match.groups()
        if value.startswith("javascript:"):
            assert value == "javascript:gs.getUserID()", "No other script may run"
            value = self.me["sys_id"]
        if name not in known:
            return lambda row: True
        if name.endswith("_on"):
            # Some people found that it is taken to be in the time zone of the user.
            local = datetime.strptime(value, _FORMAT).replace(tzinfo=self._zone())
            value = local.astimezone(UTC).strftime(_FORMAT)
        value = value.lower()
        compare: dict[str, Callable[[str], bool]] = {
            "=": lambda actual: actual == value,
            "!=": lambda actual: actual != value,
            ">=": lambda actual: actual >= value,
            "<=": lambda actual: actual <= value,
            ">": lambda actual: actual > value,
            "<": lambda actual: actual < value,
            "IN": lambda actual: actual in value.split(","),
            "STARTSWITH": lambda actual: actual.startswith(value),
            "ISEMPTY": lambda actual: not actual,
            "ISNOTEMPTY": lambda actual: bool(actual),
        }
        return lambda row: compare[operator](row.get(name, "").lower())

    def _select(self, rows: list[Row], query: str) -> list[Row]:
        known = {name for row in rows for name in row}
        groups: list[list[Callable[[Row], bool]]] = []
        order: list[str] = []
        for part in query.split("^"):
            if part.startswith("ORDERBY"):
                order.append(part.removeprefix("ORDERBY"))
            elif part.startswith("OR"):
                # Belongs only to the condition before it.
                groups[-1].append(self._condition(part.removeprefix("OR"), known))
            else:
                groups.append([self._condition(part, known)])
        rows = [row for row in rows if all(any(test(row) for test in group) for group in groups)]
        if not order:
            secrets.SystemRandom().shuffle(rows)
        for name in reversed(order):
            rows.sort(key=lambda row: row.get(name, ""))
        return rows

    # Requests

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        assert request.url.host == HOST
        if request.url.path == "/oauth_token.do":
            return self._token(request)
        failure = None
        if self._failures and (request.method != "GET" or not self._failures[0][2]):
            failure, after_effect, _ = self._failures.pop(0)
            if after_effect:
                self._answer(request)
        match failure:
            case "timeout":
                raise httpx.ReadTimeout("timed out", request=request)
            case "server_error":
                return httpx.Response(500, text="<html>Something went wrong</html>")
            case "rate_limit":
                return httpx.Response(
                    429,
                    headers={"retry-after": "30", "x-ratelimit-limit": "100"},
                    json={"error": {"message": "Rate limit exceeded"}, "status": "failure"},
                )
            case "unauthorized":
                # Otherwise the connector would simply get another token.
                self._refuse_token = self.oauth
                return _ErrorAnswer(401, "User Not Authenticated").response
        return self._answer(request)

    def _answer(self, request: httpx.Request) -> httpx.Response:
        try:
            self._check_login(request)
            return self._route(request)
        except _ErrorAnswer as answer:
            return answer.response

    def _token(self, request: httpx.Request) -> httpx.Response:
        assert request.method == "POST"
        assert not request.url.query
        wanted = {
            "grant_type": "client_credentials",
            "client_id": "client",
            "client_secret": _CLIENT_SECRET,
        }
        if dict(httpx.QueryParams(request.content.decode())) != wanted or self._refuse_token:
            self._refuse_token = False
            return httpx.Response(
                401, json={"error": "server_error", "error_description": "access_denied"}
            )
        token = secrets.token_urlsafe(32)
        self._tokens[token] = time.monotonic() + self.token_lifetime
        return httpx.Response(
            200,
            json={
                "access_token": token,
                "scope": "useraccount",
                "token_type": "Bearer",
                "expires_in": self.token_lifetime,
            },
        )

    def _check_login(self, request: httpx.Request) -> None:
        kind, _, value = request.headers.get("authorization", "").partition(" ")
        if self.oauth:
            valid = kind == "Bearer" and self._tokens.get(value, 0) > time.monotonic()
        else:
            login = f"{self.me['user_name']}:{_PASSWORD}"
            valid = kind == "Basic" and base64.b64decode(value).decode() == login
        if not valid:
            raise _ErrorAnswer(401, "User Not Authenticated", "Required to provide Auth")

    def _route(self, request: httpx.Request) -> httpx.Response:
        match request.method, request.url.path.removeprefix("/api/now/").split("/"):
            case "GET", ["table", table]:
                return self._list(request, self._rows(table))
            case "GET", ["table", table, row_id]:
                return self._one(request, self._find(self._rows(table), row_id))
            case "POST", ["table", table] if table in _TASKS:
                row = self._insert(table, self._changes(request), self.me["user_name"])
                return self._one(request, row, 201)
            case "PATCH", ["table", table, row_id] if table in _TASKS:
                row = self._find(self._rows(table), row_id)
                self._change(row, self._changes(request), self.me["user_name"])
                return self._one(request, row)
            case "GET", ["attachment"]:
                return self._list(request, self._rows("sys_attachment"))
            case "POST", ["attachment", "file"]:
                values = request.url.params
                file = self._store_file(
                    self._find(self._rows(values["table_name"]), values["table_sys_id"]),
                    values["file_name"],
                    request.headers["content-type"],
                    request.content,
                    self.me["user_name"],
                )
                return httpx.Response(201, json={"result": file})
            case "GET", ["attachment", file_id, "file"]:
                file = self._find(self._rows("sys_attachment"), file_id)
                return httpx.Response(
                    200,
                    content=self._contents[file_id],
                    headers={"content-type": file["content_type"]},
                )
        raise AssertionError(f"The fake does not know {request.method} {request.url.path}")

    def _find(self, rows: list[Row], row_id: str) -> Row:
        for row in rows:
            if row["sys_id"] == row_id and row_id not in self.hidden:
                return row
        raise _ErrorAnswer(
            404, "No Record found", "Record doesn't exist or ACL restricts the record retrieval"
        )

    def _changes(self, request: httpx.Request) -> Row:
        values = json.loads(request.content)
        assert all(isinstance(value, str) for value in values.values())
        return {name: value for name, value in values.items() if name not in self.not_writable}

    def _list(self, request: httpx.Request, rows: list[Row]) -> httpx.Response:
        params = request.url.params
        rows = self._select(rows, params["sysparm_query"])
        limit, offset = int(params["sysparm_limit"]), int(params["sysparm_offset"])
        headers = {}
        if self.count_header:
            headers["x-total-count"] = str(len(rows))
        if self.link_header and offset + limit < len(rows):
            later = request.url.copy_merge_params({"sysparm_offset": str(offset + limit)})
            headers["link"] = f'<{later}>;rel="next"'
        # The page is cut first, and what the account may not see is taken out of it afterwards.
        page = [row for row in rows[offset : offset + limit] if row["sys_id"] not in self.hidden]
        return httpx.Response(
            200, headers=headers, json={"result": [self._show(request, row) for row in page]}
        )

    def _one(self, request: httpx.Request, row: Row, status: int = 200) -> httpx.Response:
        return httpx.Response(status, json={"result": self._show(request, row)})

    def _show(self, request: httpx.Request, row: Row) -> dict[str, Any]:
        params = request.url.params
        names = params["sysparm_fields"].split(",") if "sysparm_fields" in params else list(row)
        values = {}
        for name in names:
            start, _, rest = name.partition(".")
            if name in row:
                values[name] = row[name]
            elif rest:
                values[name] = self.users.get(row.get(start, ""), {}).get(rest, "")
        if params.get("sysparm_display_value") != "all":
            return values
        return {
            name: {"display_value": self._display(name, value), "value": value}
            for name, value in values.items()
        }

    def _zone(self) -> ZoneInfo:
        return ZoneInfo(self.me["time_zone"] or "GMT")

    def _display(self, name: str, value: str) -> str:
        if value in self.users:
            return self.users[value]["name"]
        if name.endswith(("_on", "_at")) and value:
            time_ = datetime.strptime(value, _FORMAT).replace(tzinfo=UTC)
            return time_.astimezone(self._zone()).strftime("%d/%m/%Y %H:%M:%S")
        for column in self.columns:
            if column.element == name and value in column.choices:
                return column.choices[value]
        return value
