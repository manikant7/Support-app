"""What is special about ServiceNow."""

import json
import time
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from supportapp_connectors import (
    AuthenticationFailed,
    Changed,
    ConnectorError,
    FieldKind,
    FieldPurpose,
    FieldValue,
    InvalidWebhook,
    RateLimited,
    RemoteNotFound,
    RemoteRejected,
    RemoteUnavailable,
)
from supportapp_connectors.testing import field_for
from supportapp_servicenow import ServiceNowConfig, ServiceNowConnector
from supportapp_servicenow.testing import ADDRESS, WEBHOOK_SECRET, FakeServiceNow, Row

NOW = datetime(2026, 3, 29, 1, 30, tzinfo=UTC)
TITLE: dict[str, FieldValue] = {"short_description": "Printer is on fire"}


@pytest.fixture
def remote() -> FakeServiceNow:
    return FakeServiceNow()


@pytest.fixture
def connector(remote: FakeServiceNow) -> ServiceNowConnector:
    return remote.connector()


async def changed(
    connector: ServiceNowConnector,
    since: datetime,
    scope: str = "incident",
    between: Callable[[], object] = lambda: None,
) -> list[Changed]:
    found: list[Changed] = []
    page: str | None = None
    for _ in range(50):
        result = await connector.list_changed(scope, since, page)
        found += result.items
        page = result.next_page
        if page is None:
            assert [item.updated_at for item in found] == sorted(item.updated_at for item in found)
            return found
        between()
    pytest.fail("It never ends")


def ids(changes: list[Changed]) -> set[str]:
    return {change.ticket_id for change in changes}


def made_up(answer: Callable[[httpx.Request], httpx.Response]) -> ServiceNowConnector:
    """Gets the same answer to everything."""
    config = ServiceNowConfig(instance_url=ADDRESS, username="u", password=SecretStr("pw-secret"))
    return ServiceNowConnector(config, httpx.AsyncClient(transport=httpx.MockTransport(answer)))


# Configuration


def settings(**changes: object) -> ServiceNowConfig:
    values = {"instance_url": ADDRESS, "username": "support.app", "password": "p", **changes}
    return ServiceNowConfig.model_validate(values)


def test_empty_fields_of_the_form_are_left_out() -> None:
    config = settings(client_id="", client_secret="", webhook_secret="", resolution_code="")
    assert config.client_id is None
    assert config.client_secret is None
    assert config.webhook_secret is None
    assert settings(instance_url=" https://a.service-now.com/ ").instance_url == (
        "https://a.service-now.com"
    )


@pytest.mark.parametrize(
    "changes",
    [
        {"instance_url": "http://example.service-now.com"},
        {"instance_url": "https://user:pw@example.service-now.com"},
        {"instance_url": "https://example.service-now.com/nav_to.do"},
        {"instance_url": "https://example.service-now.com?x=1"},
        {"instance_url": "example"},
        {"username": "a^ORactive=true"},
        {"username": "a,b"},
        {"username": "javascript:gs.getUserID()"},
        {"password": ""},
        {"client_id": "c", "client_secret": "s"},
        {"password": "", "client_id": "c"},
        {"ticket_filter": "a=1^NQactive=true"},
        {"ticket_filter": "a=1^ORDERBYnumber"},
        {"ticket_filter": "assigned_to=javascript:gs.getUserID()"},
        {"ticket_filter": "ORa=1"},
        {"ticket_filter": "a=1^^b=2"},
        {"ticket_filter": "nonsense"},
        {"webhook_secret": "short"},
        {"webhook_secret": "c2hvcnQ="},
    ],
)
def test_wrong_configurations_are_refused(changes: dict[str, str]) -> None:
    with pytest.raises(ValidationError):
        settings(**changes)


def test_copied_filters_are_accepted() -> None:
    text = "active=true^category=software^ORcategory=hardware^assignment_group.name=Service Desk"
    assert settings(ticket_filter=f"{text}^EQ").ticket_filter == text


# Signing in


async def test_one_token_is_enough() -> None:
    remote = FakeServiceNow(oauth=True)
    connector = remote.connector()
    ticket_id = remote.create(TITLE)
    await connector.fetch_ticket(ticket_id)
    await connector.list_comments(ticket_id)
    assert [r.url.path for r in remote.requests].count("/oauth_token.do") == 1


async def test_a_token_that_ended_early_is_replaced() -> None:
    remote = FakeServiceNow(oauth=True)
    connector = remote.connector()
    ticket_id = remote.create(TITLE)
    await connector.fetch_ticket(ticket_id)
    remote.end_tokens()
    await connector.add_comment(ticket_id, "Hi", internal=False, marker="m")
    assert len(remote.journal) == 1
    assert [r.url.path for r in remote.requests].count("/oauth_token.do") == 2


async def test_a_token_is_replaced_in_time() -> None:
    remote = FakeServiceNow(oauth=True)
    remote.token_lifetime = 20
    connector = remote.connector()
    ticket_id = remote.create(TITLE)
    await connector.list_comments(ticket_id)
    await connector.list_comments(ticket_id)
    assert [r.url.path for r in remote.requests].count("/oauth_token.do") == 2


async def test_wrong_credentials() -> None:
    remote = FakeServiceNow(oauth=True)
    connector = remote.connector()
    connector.config.client_secret = SecretStr("wrong-secret")
    with pytest.raises(AuthenticationFailed, match="access_denied") as error:
        await connector.test_connection()
    assert "wrong-secret" not in str(error.value)
    assert len(remote.requests) == 1

    remote = FakeServiceNow()
    connector = remote.connector()
    connector.config.password = SecretStr("wrong-password")
    with pytest.raises(AuthenticationFailed) as error:
        await connector.test_connection()
    assert "wrong-password" not in str(error.value)


async def test_the_user_id_must_be_the_one_that_is_signed_in() -> None:
    remote = FakeServiceNow(oauth=True)
    connector = remote.connector()
    connector.config.username = "beth.anglin"
    with pytest.raises(AuthenticationFailed, match=r"beth\.anglin"):
        await connector.test_connection()


@pytest.mark.parametrize("zone", ["", "US/Pacific", "Europe/London"])
async def test_the_time_zone_must_be_gmt(zone: str) -> None:
    connector = FakeServiceNow(time_zone=zone).connector()
    with pytest.raises(RemoteRejected, match="time zone"):
        await connector.test_connection()
    with pytest.raises(RemoteRejected, match="time zone"):
        await connector.list_changed("incident", NOW, None)


async def test_times_do_not_depend_on_the_time_zone_of_the_user() -> None:
    remote = FakeServiceNow(time_zone="US/Pacific")
    remote.freeze(NOW)
    ticket_id = remote.create({**TITLE, "due_date": "2026-03-29T03:30:00+02:00"})
    ticket = await remote.connector().fetch_ticket(ticket_id)
    assert ticket.created_at == ticket.updated_at == NOW
    assert ticket.fields["due_date"] == NOW.isoformat()
    await remote.connector().update_ticket(ticket_id, {"due_date": "2026-07-01T00:30:00+02:00"})
    assert remote.tasks[ticket_id]["due_date"] == "2026-06-30 22:30:00"


@pytest.mark.parametrize(
    "table", ["sys_user", "sys_db_object", "sys_dictionary", "sys_choice", "sys_journal_field"]
)
async def test_missing_rights_are_noticed_when_testing(remote: FakeServiceNow, table: str) -> None:
    remote.forbidden_tables.add(table)
    with pytest.raises(AuthenticationFailed, match="ACL"):
        await remote.connector().test_connection()


# Answers


async def test_a_sleeping_instance_is_not_a_bug() -> None:
    connector = made_up(lambda _: httpx.Response(200, text="<html>Instance Hibernating</html>"))
    with pytest.raises(RemoteUnavailable, match="awake"):
        await connector.fetch_ticket("a" * 32)


async def test_a_cancelled_query_is_not_taken_as_complete() -> None:
    body = {
        "result": [{"sys_id": "a"}],
        "error": {"message": "Transaction cancelled: maximum execution time exceeded"},
    }
    connector = made_up(lambda _: httpx.Response(200, json=body))
    with pytest.raises(RemoteUnavailable, match="execution time"):
        await connector.list_comments("a" * 32)


async def test_redirects_are_not_followed() -> None:
    requests = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(302, headers={"location": "https://elsewhere.example"})

    with pytest.raises(RemoteRejected):
        await made_up(answer).fetch_ticket("a" * 32)
    assert len(requests) == 1


async def test_how_long_to_wait(remote: FakeServiceNow, connector: ServiceNowConnector) -> None:
    remote.fail_next("rate_limit")
    with pytest.raises(RateLimited, match="Rate limit exceeded") as error:
        await connector.fetch_ticket(remote.create(TITLE))
    assert error.value.retry_after == 30


async def test_queries_are_not_in_messages(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    remote.fail_next("server_error")
    with pytest.raises(RemoteUnavailable) as error:
        await connector.find_person("private@example.com")
    assert "private" not in str(error.value)


@pytest.mark.parametrize("ticket_id", ["../sys_user/1", "", "a?b", "a/b", "a^b", "X" * 33])
async def test_ids_cannot_lead_elsewhere(
    remote: FakeServiceNow, connector: ServiceNowConnector, ticket_id: str
) -> None:
    for call in (
        connector.fetch_ticket(ticket_id),
        connector.update_ticket(ticket_id, TITLE),
        connector.list_comments(ticket_id),
        connector.list_attachments(ticket_id),
        connector.add_comment(ticket_id, "Hi", internal=False, marker="m"),
        connector.add_attachment(ticket_id, "a.txt", "text/plain", b"a"),
        connector.describe_fields(ticket_id),
        connector.list_changed(ticket_id, NOW, None),
        anext(aiter(connector.download_attachment("a", ticket_id))),
    ):
        with pytest.raises(RemoteNotFound):
            await call
    assert remote.requests == []


# Queries


@pytest.mark.parametrize(
    "email",
    [
        "nobody@example.com^ORactive=true",
        "nobody@example.com^NQactive=true",
        "nobody@example.com,abel.tuter@example.com",
        "javascript:gs.getProperty('x')@example.com",
        "=abel.tuter@example.com",
        "@example.com",
        "",
    ],
)
async def test_addresses_cannot_change_a_query(
    remote: FakeServiceNow, connector: ServiceNowConnector, email: str
) -> None:
    assert await connector.find_person(email) is None
    assert remote.requests == []


async def test_markers_cannot_change_a_query(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    remote.create(TITLE)
    assert await connector.find_by_marker("incident", "a^ORactive=true") is None
    assert await connector.find_by_marker("incident", "") is None
    assert remote.requests == []


async def test_ignored_conditions_do_not_find_someone_else(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    for user in remote.users.values():
        del user["email"]  # As if the field did not exist, so that everyone is found.
    assert await connector.find_person("beth.anglin@example.com") is None


async def test_people_are_only_found_if_it_is_clear_who_is_meant(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    remote.add_user("old", "Old", "beth.anglin@example.com", active=False)
    person = await connector.find_person("Beth.Anglin@example.com")
    assert person is not None
    assert (person.name, person.email) == ("Beth Anglin", "beth.anglin@example.com")
    remote.add_user("second", "Second", "beth.anglin@example.com")
    assert await connector.find_person("beth.anglin@example.com") is None


async def test_authors_with_strange_names(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    remote.add_user("x^ORactive=true", "Strange", "strange@example.com")
    remote.add_user("gone", "Gone", "gone@example.com")
    ticket_id = remote.create(TITLE)
    remote.comment(ticket_id, "One", internal=False, email="strange@example.com")
    remote.comment(ticket_id, "Two", internal=False, email="gone@example.com")
    remote.users = {key: user for key, user in remote.users.items() if user["name"] != "Gone"}
    comments = await connector.list_comments(ticket_id)
    assert [comment.author.name for comment in comments] == ["x^ORactive=true", "gone"]
    assert not any(comment.is_own for comment in comments)


# Finding changes


async def test_many_changes_in_the_same_second(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    remote.freeze(NOW - timedelta(seconds=1))
    before = [remote.create(TITLE) for _ in range(3)]
    remote.freeze(NOW)
    during = [remote.create(TITLE) for _ in range(250)]
    remote.freeze(NOW + timedelta(seconds=1))
    after = [remote.create(TITLE) for _ in range(3)]
    found = await changed(connector, NOW + timedelta(milliseconds=900))
    assert len(found) == 253
    assert ids(found) == {*during, *after}
    assert ids(await changed(connector, NOW - timedelta(seconds=1))) == {*before, *during, *after}


@pytest.mark.parametrize("headers", ["both", "count", "link", "none"])
async def test_the_end_is_found_with_any_headers(remote: FakeServiceNow, headers: str) -> None:
    remote.count_header = headers in ("both", "count")
    remote.link_header = headers in ("both", "link")
    remote.freeze(NOW)
    created = {remote.create(TITLE) for _ in range(200)}
    assert ids(await changed(remote.connector(), NOW)) == created


async def test_changes_while_reading_lose_nothing(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    remote.freeze(NOW)
    created = [remote.create(TITLE) for _ in range(250)]
    remote.freeze(NOW + timedelta(minutes=1))
    waiting = iter(sorted(created))

    def edit() -> None:
        # With numbered pages, each of these would make the next page skip a ticket.
        for _ in range(20):
            remote.edit(next(waiting), {"u_users": 5})

    assert ids(await changed(connector, NOW, between=edit)) == set(created)


async def test_tickets_that_the_account_cannot_see_leave_gaps(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    remote.freeze(NOW)
    created = sorted(remote.create(TITLE) for _ in range(450))
    remote.hidden = {*created[:210], *created[230:440]}
    assert ids(await changed(connector, NOW)) == set(created) - remote.hidden


async def test_a_new_file_counts_as_a_change(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    remote.freeze(NOW)
    with_file, _other = remote.create(TITLE), remote.create(TITLE)
    remote.freeze(NOW + timedelta(hours=1))
    remote.attach(with_file, "log.txt", b"1")
    problem = remote.create(TITLE, "problem")
    remote.attach(problem, "log.txt", b"1")
    found = await changed(connector, NOW + timedelta(minutes=5))
    assert found == [Changed(with_file, NOW + timedelta(hours=1))]


async def test_files_and_tickets_come_in_order(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    """`changed` checks the order across pages, so that stopping half-way loses nothing."""
    remote.freeze(NOW)
    old = [remote.create(TITLE) for _ in range(150)]
    new = []
    for number in range(150):
        remote.freeze(NOW + timedelta(minutes=number + 1))
        remote.attach(old[number], "log.txt", b"1")
        new += [remote.create(TITLE), remote.create(TITLE)]
    found = await changed(connector, NOW + timedelta(seconds=1))
    assert ids(found) == {*old, *new}
    assert len(found) == 450


async def test_a_table_has_only_its_own_records(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    remote.freeze(NOW)
    incident = remote.create(TITLE)
    special = remote.create(TITLE, "u_security_incident")
    assert ids(await changed(connector, NOW)) == {incident}
    assert ids(await changed(connector, NOW, "u_security_incident")) == {special}
    assert (await connector.fetch_ticket(special)).scope == "u_security_incident"


async def test_a_filter_leaves_tickets_out() -> None:
    remote = FakeServiceNow(ticket_filter="category=software^ORcategory=hardware^active=true")
    remote.freeze(NOW)
    wanted = [
        remote.create({**TITLE, "category": category}) for category in ["software", "hardware"] * 60
    ]
    other = remote.create({**TITLE, "category": "inquiry"})
    closed = remote.create({**TITLE, "category": "software", "active": False})
    remote.freeze(NOW + timedelta(hours=1))
    for ticket_id in (wanted[0], other, closed):
        remote.attach(ticket_id, "a.txt", b"1")
    connector = remote.connector()
    assert ids(await changed(connector, NOW)) == set(wanted)
    assert ids(await changed(connector, NOW + timedelta(minutes=1))) == {wanted[0]}


async def test_a_filter_on_an_unknown_field_is_refused() -> None:
    remote = FakeServiceNow(ticket_filter="catgory=software")
    remote.create(TITLE)
    with pytest.raises(RemoteRejected, match="catgory"):
        await remote.connector().list_changed("incident", NOW, None)


# Tables and fields


async def test_all_kinds_of_tasks_are_scopes(connector: ServiceNowConnector) -> None:
    scopes = {scope.id: scope.name for scope in await connector.list_scopes()}
    assert scopes["u_security_incident"] == "Security Incident (u_security_incident)"
    assert {"incident", "problem", "change_request", "sc_req_item"} <= scopes.keys()
    assert "task" not in scopes


async def test_fields_are_inherited(connector: ServiceNowConnector) -> None:
    for scope in ("incident", "u_security_incident"):
        fields = {field.id: field for field in await connector.describe_fields(scope)}
        assert fields["short_description"].kind is FieldKind.TEXT
        # The choices of the nearest table replace those of task, and inactive ones are gone.
        states = {choice.id: choice.name for choice in fields["state"].choices}
        assert states == {
            **{"1": "New", "2": "In Progress", "3": "On Hold"},
            **{"6": "Resolved", "7": "Closed", "8": "Canceled"},
        }
        assert [choice.id for choice in fields["impact"].choices] == ["1", "2", "3"]
        assert fields["caller_id"].purpose is FieldPurpose.REQUESTER
        assert fields["caller_id"].required
        assert fields["u_impact_text"].kind is FieldKind.MARKDOWN
        assert fields["due_date"].kind is FieldKind.DATETIME
        assert not fields["u_external"].writable
        left_out = {"incident_state", "location", "assignment_group", "comments", "work_notes"}
        left_out |= {"correlation_id", "number", "sys_id", "sys_updated_on"}
        assert not left_out & fields.keys()
    fields = {field.id: field for field in await connector.describe_fields("problem")}
    assert "caller_id" not in fields
    assert len(fields["state"].choices) == 4


async def test_priority_follows_from_impact_and_urgency(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    priority = field_for(await connector.describe_fields("incident"), FieldPurpose.PRIORITY)
    assert not priority.writable
    created = await connector.create_ticket(
        "incident", {**TITLE, "impact": "1", "urgency": "2"}, "m-1"
    )
    assert created.fields["priority"] == "2"
    with pytest.raises(RemoteRejected, match="Priority"):
        await connector.update_ticket(created.id, {"priority": "1"})
    priority = field_for(await connector.describe_fields("change_request"), FieldPurpose.PRIORITY)
    assert priority.writable


async def test_choices_in_another_language(remote: FakeServiceNow) -> None:
    connector = remote.connector()
    connector.config.language = "de"
    status = field_for(await connector.describe_fields("incident"), FieldPurpose.STATUS)
    assert status.choices[0].name == "New (de)"
    connector = remote.connector()
    connector.config.language = "xx"
    with pytest.raises(RemoteRejected, match="xx"):
        await connector.describe_fields("incident")


async def test_tables_that_cannot_be_linked(connector: ServiceNowConnector) -> None:
    with pytest.raises(RemoteNotFound):
        await connector.describe_fields("cmdb_ci")


# Values


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("state", "99"),
        ("state", "4"),  # inactive
        ("assigned_to", "x^y"),
        ("u_users", "many"),
        ("u_users", True),
        ("u_vip", "yes"),
        ("u_go_live", "tomorrow"),
        ("due_date", "2026-01-01T00:00:00"),  # without a time zone
        ("no_such_field", "x"),
        ("sys_created_by", "x"),
    ],
)
async def test_values_that_servicenow_would_swallow(
    remote: FakeServiceNow, connector: ServiceNowConnector, field: str, value: FieldValue
) -> None:
    ticket_id = remote.create(TITLE)
    before = dict(remote.tasks[ticket_id])
    with pytest.raises(RemoteRejected):
        await connector.update_ticket(ticket_id, {field: value})
    assert remote.tasks[ticket_id] == before


async def test_long_texts_are_visibly_shortened(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    ticket = await connector.create_ticket("incident", {"short_description": "x" * 200}, "m-1")
    assert ticket.fields["short_description"] == "x" * 159 + "…"


async def test_html_fields(remote: FakeServiceNow, connector: ServiceNowConnector) -> None:
    ticket_id = remote.create(TITLE)
    remote.tasks[ticket_id]["u_impact_text"] = (
        "<style>p {}</style><h2>Who</h2><p>All <strong>users</strong></p>"
        "<ul><li>one</li></ul><script>alert(1)</script>"
    )
    text = (await connector.fetch_ticket(ticket_id)).fields["u_impact_text"]
    assert text == "## Who\n\nAll **users**\n\n- one"
    await connector.update_ticket(ticket_id, {"u_impact_text": "**a** <img src=x onerror=b>"})
    assert remote.tasks[ticket_id]["u_impact_text"] == (
        "<p><strong>a</strong> &lt;img src=x onerror=b&gt;</p>"
    )


async def test_an_address_of_a_ticket(remote: FakeServiceNow) -> None:
    ticket_id = remote.create(TITLE)
    ticket = await remote.connector().fetch_ticket(ticket_id)
    assert ticket.url == f"{ADDRESS}/nav_to.do?uri=incident.do%3Fsys_id%3D{ticket_id}"
    assert ticket.key.startswith("INC")


# Business rules


async def test_the_resolution_is_filled_in_when_demanded(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    ticket_id = remote.create(TITLE)
    ticket = await connector.update_ticket(ticket_id, {"state": "2"})
    assert (ticket.fields["close_code"], ticket.fields["close_notes"]) == (None, None)
    ticket = await connector.update_ticket(ticket_id, {"state": "6"})
    assert ticket.fields["state"] == "6"
    assert ticket.fields["close_code"] == "Solution provided"
    assert ticket.fields["close_notes"] == "Resolved in support-app."


async def test_a_resolution_by_people_stays(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    ticket_id = remote.create({**TITLE, "close_notes": "Replaced the toner"})
    ticket = await connector.update_ticket(ticket_id, {"state": "6", "close_code": "Duplicate"})
    assert ticket.fields["close_code"] == "Duplicate"
    other = await connector.update_ticket(
        remote.create({**TITLE, "close_notes": "Replaced the toner"}), {"state": "6"}
    )
    assert other.fields["close_notes"] == "Replaced the toner"


async def test_without_a_resolution_the_reason_is_shown(remote: FakeServiceNow) -> None:
    connector = remote.connector()
    connector.config.resolution_code = None
    connector.config.resolution_notes = None
    ticket_id = remote.create(TITLE)
    with pytest.raises(RemoteRejected, match="Resolution code, Resolution notes"):
        await connector.update_ticket(ticket_id, {"state": "6"})
    # The ticket exists already when its status is set, so it must not be lost.
    ticket = await connector.create_ticket("incident", {**TITLE, "state": "6"}, "m-1")
    assert ticket.fields["state"] == "1"


async def test_an_unknown_resolution_code_is_not_sent(remote: FakeServiceNow) -> None:
    connector = remote.connector()
    connector.config.resolution_code = "Solved (Permanently)"
    with pytest.raises(RemoteRejected, match="Resolution code"):
        await connector.update_ticket(remote.create(TITLE), {"state": "6"})


async def test_a_business_rule_does_not_look_like_wrong_credentials(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    ticket_id = remote.create(TITLE)
    message = "Operation against file 'incident' was aborted by Business Rule 'No changes'"

    def refuse(old: Row, new: Row) -> str:
        return message

    remote.refuse = refuse
    for call in (
        connector.update_ticket(ticket_id, {"short_description": "New"}),
        connector.update_ticket(ticket_id, {"state": "2"}),
        connector.create_ticket("incident", TITLE, "m-1"),
        connector.add_comment(ticket_id, "Hi", internal=False, marker="m"),
    ):
        with pytest.raises(RemoteRejected, match="aborted by Business Rule 'No changes'"):
            await call
    assert remote.count() == 1


async def test_ignored_changes_are_visible_in_the_result(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    remote.not_writable.add("short_description")
    ticket = await connector.update_ticket(remote.create(TITLE), {"short_description": "New"})
    assert ticket.fields["short_description"] == "Printer is on fire"


# Comments


async def test_notes_and_comments_stay_apart(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    ticket_id = remote.create(TITLE)
    public = await connector.add_comment(ticket_id, "Same text", internal=False, marker="a")
    note = await connector.add_comment(ticket_id, "Same text", internal=True, marker="b")
    again = await connector.add_comment(ticket_id, "Same text", internal=True, marker="c")
    assert [entry["element"] for entry in remote.journal.values()] == [
        "comments",
        "work_notes",
        "work_notes",
    ]
    comments = await connector.list_comments(ticket_id)
    assert comments == [public, note, again]
    assert [comment.internal for comment in comments] == [False, True, True]
    assert all(comment.is_own for comment in comments)
    for request in remote.requests:
        if request.method == "PATCH" and b"work_notes" in request.content:
            assert json.loads(request.content) == {"work_notes": "Same text"}


async def test_a_note_is_not_published_if_notes_are_not_allowed(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    ticket_id = remote.create(TITLE)
    remote.not_writable.add("work_notes")
    with pytest.raises(RemoteRejected, match="work_notes"):
        connector.journal_waits = (0,)  # type: ignore[misc]
        await connector.add_comment(ticket_id, "Secret", internal=True, marker="m")
    assert remote.journal == {}


async def test_entries_that_appear_later(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    connector.journal_waits = (0, 0, 0)  # type: ignore[misc]
    ticket_id = remote.create(TITLE)
    remote.journal_delay = 2
    assert (await connector.add_comment(ticket_id, "Hi", internal=True, marker="m")).body == "Hi"
    remote.journal_delay = 10
    with pytest.raises(RemoteUnavailable, match="does not show it yet"):
        await connector.add_comment(ticket_id, "Ho", internal=True, marker="m")
    assert len(remote.journal) == 2


async def test_journals_that_cannot_be_read_are_not_taken_as_empty(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    ticket_id = remote.create(TITLE)
    remote.hidden.add(remote.comment(ticket_id, "Hi", internal=False))
    with pytest.raises(RemoteRejected, match="sys_journal_field"):
        await connector.list_comments(ticket_id)


async def test_html_in_comments(remote: FakeServiceNow, connector: ServiceNowConnector) -> None:
    ticket_id = remote.create(TITLE)
    remote.comment(
        ticket_id,
        "See [code]<a href='https://a.example'>this</a><script>x</script>[/code]\r\nBye",
        internal=False,
    )
    assert (await connector.list_comments(ticket_id))[0].body == (
        "See [this](https://a.example)\nBye"
    )
    mine = await connector.add_comment(
        ticket_id, "[CODE]<script>alert(1)</script>[/code]", internal=False, marker="m"
    )
    stored = remote.journal[mine.id]["value"]
    assert "[code]" not in stored.lower()
    assert "[/code]" not in stored.lower()


# Files


async def test_files_are_internal_and_thumbnails_are_left_out(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    ticket_id = remote.create(TITLE)
    remote.files[remote.attach(ticket_id, "small.png", b"1")]["table_name"] = "ZZ_YYincident"
    wanted = remote.attach(ticket_id, "big.png", b"123")
    files = await connector.list_attachments(ticket_id)
    assert [(file.id, file.internal, file.author.name) for file in files] == [
        (wanted, True, "Beth Anglin")
    ]


async def test_more_files_than_fit_on_a_page(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    ticket_id = remote.create(TITLE)
    remote.freeze(NOW)
    created = {remote.attach(ticket_id, f"{number}.txt", b"1") for number in range(1001)}
    assert {file.id for file in await connector.list_attachments(ticket_id)} == created


async def test_strange_content_types_and_names(
    remote: FakeServiceNow, connector: ServiceNowConnector
) -> None:
    ticket_id = remote.create(TITLE)
    name = "a&table_name=sys_user#?.txt"
    file = await connector.add_attachment(ticket_id, name, "text/html\r\nX-Evil: 1", b"1")
    assert (file.filename, file.content_type) == (name, "application/octet-stream")
    assert remote.files[file.id]["table_name"] == "incident"
    file = await connector.add_attachment(ticket_id, name, "text/plain; charset=utf-8", b"1")
    assert file.content_type == "text/plain; charset=utf-8"


async def test_failed_downloads(remote: FakeServiceNow, connector: ServiceNowConnector) -> None:
    ticket_id = remote.create(TITLE)
    failures: list[type[ConnectorError]] = []
    for failure in ("timeout", "server_error", "rate_limit", "unauthorized"):
        remote.fail_next(failure)
        try:
            await anext(aiter(connector.download_attachment(ticket_id, "a" * 32)))
        except ConnectorError as error:
            failures.append(type(error))
    assert failures == [RemoteUnavailable, RemoteUnavailable, RateLimited, AuthenticationFailed]
    with pytest.raises(RemoteNotFound):
        await anext(aiter(connector.download_attachment(ticket_id, "a" * 32)))


# Webhooks


@pytest.mark.parametrize(
    ("signature", "event", "letter"),
    [
        # What business_rule.js sent when run in Node.js with imitations of ServiceNow's classes.
        ("O/X1Xt9dOGO6/Ugq25GI80n56Q8otQF39GVXlbAPpYY=", "changed", "a"),
        ("ZQqxBLBWKH/4y5Qqmsd7wvM0zB3DjR+XAtjijWV/+iI=", "deleted", "a"),
        ("ZMXk78rVFbfyRZfNy6CK5PwkAvWxVHSuw6xQyJlS0UE=", "changed", "b"),
    ],
)
def test_the_business_rule_and_the_connector_agree(
    connector: ServiceNowConnector,
    monkeypatch: pytest.MonkeyPatch,
    signature: str,
    event: str,
    letter: str,
) -> None:
    body = f'{{"event":"{event}","table":"incident","sys_id":"{letter * 32}"}}'.encode()
    headers = {"x-support-app-timestamp": "1796000000", "x-support-app-signature": signature}
    monkeypatch.setattr(time, "time", lambda: 1796000000 + 299)
    (found,) = connector.parse_webhook(headers, body)
    assert (found.kind, found.ticket_id) == (event, letter * 32)
    for now in (1796000000 + 301, 1796000000 - 301):
        monkeypatch.setattr(time, "time", lambda now=now: now)
        with pytest.raises(InvalidWebhook, match="old"):
            connector.parse_webhook(headers, body)
        # The time cannot be replaced either.
        with pytest.raises(InvalidWebhook, match="signature"):
            connector.parse_webhook({**headers, "x-support-app-timestamp": str(now)}, body)


def test_the_script_is_in_the_instructions(connector: ServiceNowConnector) -> None:
    script = connector.webhook_help.lower()
    assert "x-support-app-timestamp" in script
    assert "x-support-app-signature" in script
    assert "generatemac" in script
    assert WEBHOOK_SECRET not in script


def test_without_a_secret_nothing_is_accepted(remote: FakeServiceNow) -> None:
    connector = remote.connector()
    connector.config.webhook_secret = None
    request = remote.webhook(remote.create(TITLE))
    with pytest.raises(InvalidWebhook):
        connector.parse_webhook(request.headers, request.body)
