import json
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from supportapp_connectors import (
    AuthenticationFailed,
    FieldKind,
    FieldPurpose,
    InvalidWebhook,
    RateLimited,
    RemoteNotFound,
    RemoteRejected,
    RemoteUnavailable,
)
from supportapp_jira import JiraConfig, JiraConnector
from supportapp_jira.testing import BOT, CLOUD_ID, MEDIA, SITE, FakeJira, Transition, User
from supportapp_jira.to_adf import to_adf


@pytest.fixture
def jira() -> FakeJira:
    return FakeJira()


@pytest.fixture
def software() -> FakeJira:
    return FakeJira("software")


def answering(handler: Callable[[httpx.Request], httpx.Response], **config: Any) -> JiraConnector:
    settings = {"site_url": SITE, "email": "bot@example.com", "api_token": "s3cret", **config}
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return JiraConnector(JiraConfig.model_validate(settings), client)


async def content_of(connector: JiraConnector, attachment_id: str) -> bytes:
    return b"".join([part async for part in connector.download_attachment("1", attachment_id)])


# Configuration and signing in


@pytest.mark.parametrize(
    ("entered", "site"),
    [
        ("https://Example.atlassian.net", SITE),
        ("example.atlassian.net/", SITE),
        (" https://example.atlassian.net/jira/software/projects/SUP?a=1 ", SITE),
        ("https://jira.example.com:8443", "https://jira.example.com:8443"),
    ],
)
def test_the_address_of_any_page_will_do(entered: str, site: str) -> None:
    values = {"site_url": entered, "email": "a@b", "api_token": "x"}
    assert JiraConfig.model_validate(values).site_url == site


@pytest.mark.parametrize(
    "values",
    [
        {"site_url": "http://example.atlassian.net"},
        {"site_url": ""},
        {"site_url": "https://user:password@example.com"},
        {"cloud_id": "../../other"},
        {"unknown": "x"},
    ],
)
def test_configuration_that_is_refused(values: dict[str, str]) -> None:
    good = {"site_url": SITE, "email": "a@b", "api_token": "s3cret"}
    with pytest.raises(ValidationError) as error:
        JiraConfig.model_validate({**good, **values})
    assert "s3cret" not in str(error.value)


async def test_a_token_with_scopes_is_only_sent_to_the_gateway(jira: FakeJira) -> None:
    jira.scoped_token = True
    with pytest.raises(AuthenticationFailed):
        await jira.connector().test_connection()
    jira.requests.clear()
    ticket_id = jira.create({"summary": "A"})
    ticket = await jira.connector(cloud_id=CLOUD_ID).fetch_ticket(ticket_id)
    assert {request.url.host for request in jira.requests} == {"api.atlassian.com"}
    assert ticket.url == f"{SITE}/browse/SUP-1"


async def test_wrong_login_and_wrong_address(jira: FakeJira) -> None:
    with pytest.raises(AuthenticationFailed) as error:
        await jira.connector(**{"api_token": "wr0ng"}).test_connection()
    assert "wr0ng" not in str(error.value)
    with pytest.raises(RemoteRejected, match="no Jira"):
        await jira.connector(cloud_id="00000000-0000").test_connection()
    with pytest.raises(AuthenticationFailed):
        await answering(lambda request: httpx.Response(403)).test_connection()
    with pytest.raises(RemoteUnavailable):
        await answering(lambda request: httpx.Response(200, text="<html>")).test_connection()


async def test_a_login_that_no_longer_works_does_not_look_like_missing_tickets(
    jira: FakeJira,
) -> None:
    ticket_id = jira.create({"summary": "A"})
    jira.ignores_bad_login = True
    expired = jira.connector(**{"api_token": "expired"})
    with pytest.raises(AuthenticationFailed):
        await expired.fetch_ticket(ticket_id)
    with pytest.raises(AuthenticationFailed):
        await expired.list_changed(jira.scope, datetime.now(UTC), None)


@pytest.mark.parametrize(
    ("status", "headers", "body", "expected", "text"),
    [
        (
            400,
            {},
            {"errorMessages": [], "errors": {"summary": "Too long"}},
            RemoteRejected,
            "Too long",
        ),
        (401, {}, {"code": 401, "message": "scope does not match"}, AuthenticationFailed, "scope"),
        (403, {}, {"errorMessages": ["No permission"]}, RemoteRejected, "No permission"),
        (
            403,
            {"X-Seraph-LoginReason": "AUTHENTICATION_DENIED"},
            {},
            AuthenticationFailed,
            "CAPTCHA",
        ),
        (409, {}, {}, RemoteUnavailable, "same ticket"),
        (413, {}, {"errorMessages": ["limit breached"]}, RemoteRejected, "limit"),
        (429, {"Retry-After": "30"}, {"errorMessages": ["Slow down"]}, RateLimited, "Slow down"),
        (503, {"Retry-After": "9"}, {}, RateLimited, "503"),
        (503, {}, [], RemoteUnavailable, "503"),
        (302, {"Location": "https://elsewhere.example"}, {}, RemoteRejected, "302"),
    ],
)
async def test_errors(
    status: int, headers: dict[str, str], body: Any, expected: type[Exception], text: str
) -> None:
    connector = answering(lambda request: httpx.Response(status, headers=headers, json=body))
    with pytest.raises(expected, match=text) as error:
        await connector.update_ticket("1", {"summary": "x"})
    assert "s3cret" not in str(error.value)
    if isinstance(error.value, RateLimited):
        assert error.value.retry_after == int(headers["Retry-After"])


# Fields


async def test_fields_of_all_types_are_described_together(jira: FakeJira) -> None:
    fields = {field.id: field for field in await jira.connector().describe_fields(jira.scope)}
    expected = {
        "customfield_1": FieldKind.TEXT,
        "customfield_2": FieldKind.MARKDOWN,
        "customfield_3": FieldKind.NUMBER,
        "customfield_4": FieldKind.DATE,
        "customfield_5": FieldKind.DATETIME,
        "customfield_6": FieldKind.CHOICE,
        "customfield_7": FieldKind.CHOICE,  # Only bugs have it.
        "customfield_8": FieldKind.PERSON,
        "customfield_9": FieldKind.BOOLEAN,
        "customfield_10": FieldKind.TEXT,
        "customfield_11": FieldKind.NUMBER,
    }
    custom = {key: field.kind for key, field in fields.items() if key.startswith("custom")}
    assert custom == expected
    assert not {"labels", "project"} & fields.keys()
    assert fields["reporter"].purpose is FieldPurpose.REQUESTER
    assert fields["duedate"].kind is FieldKind.DATE
    kind = fields["issuetype"]
    assert kind.purpose is FieldPurpose.TYPE
    assert [choice.name for choice in kind.choices] == ["Epic", "Task", "Bug"]
    assert [choice.name for choice in fields["status"].choices] == ["To Do", "In Progress", "Done"]
    assert [key for key, field in fields.items() if field.required] == ["summary"]


async def test_a_required_field_is_required_for_the_usual_type(jira: FakeJira) -> None:
    jira.field_types["customfield_7"].required = True  # Bugs
    fields = await jira.connector().describe_fields(jira.scope)
    assert "customfield_7" not in [field.id for field in fields if field.required]
    fields = await jira.connector(ticket_type="bug").describe_fields(jira.scope)
    assert "customfield_7" in [field.id for field in fields if field.required]


async def test_many_types_and_fields_are_read_page_by_page(
    jira: FakeJira, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("supportapp_jira.connector._PAGE", 2)
    few = await jira.connector().describe_fields(jira.scope)
    monkeypatch.undo()
    assert few == await jira.connector().describe_fields(jira.scope)
    assert len(await jira.connector().list_scopes()) == 2


async def test_no_permission_to_create(jira: FakeJira) -> None:
    jira.can_create = False
    with pytest.raises(RemoteRejected, match="not allowed to create"):
        await jira.connector().describe_fields(jira.scope)


async def test_values_that_cannot_be_written(jira: FakeJira) -> None:
    ticket_id = jira.create({"summary": "A"})
    connector = jira.connector()
    for values in (
        {"customfield_3": "many"},
        {"customfield_4": "tomorrow"},
        {"customfield_99": "x"},
        {"assignee": "nobody"},
        {"assignee": "cleo-1"},
        {"priority": "77"},
        {"summary": None},
        {"summary": "x" * 256},
        {"status": None},
    ):
        with pytest.raises(RemoteRejected):
            await connector.update_ticket(ticket_id, values)
    assert (await connector.fetch_ticket(ticket_id)).fields["summary"] == "A"


async def test_special_values(jira: FakeJira) -> None:
    ticket_id = jira.create({"summary": "A"})
    ticket = await jira.connector().update_ticket(
        ticket_id,
        {
            "summary": "Two\nlines",
            "description": "  \n ",
            "customfield_3": 1.5,
            "customfield_5": "2027-03-28T02:30:00+02:00",
            "customfield_9": None,
        },
    )
    assert ticket.fields["summary"] == "Two lines"
    assert ticket.fields["description"] is None
    assert ticket.fields["customfield_3"] == 1.5
    assert ticket.fields["customfield_5"] == "2027-03-28T00:30:00+00:00"
    assert ticket.fields["customfield_9"] is False


# Creating


async def test_the_type_of_new_tickets(jira: FakeJira) -> None:
    connector = jira.connector()
    ticket = await connector.create_ticket(jira.scope, {"summary": "A"}, "m-1")
    assert ticket.fields["issuetype"] == "10"  # Not the epic, which comes first
    ticket = await connector.create_ticket(jira.scope, {"summary": "A", "issuetype": "9"}, "m-2")
    assert ticket.fields["issuetype"] == "9"
    configured = jira.connector(ticket_type=" Bug ")
    ticket = await configured.create_ticket(jira.scope, {"summary": "A"}, "m-3")
    assert ticket.fields["issuetype"] == "11"
    with pytest.raises(RemoteRejected, match="Epic, Task, Bug"):
        await jira.connector(ticket_type="Story").create_ticket(jira.scope, {"summary": "A"}, "m")
    for unusable in ("12", "77"):  # A subtask needs a parent.
        with pytest.raises(RemoteRejected):
            await connector.create_ticket(
                jira.scope, {"summary": "A", "issuetype": unusable}, "m-4"
            )


async def test_fields_that_the_type_has_only_later_are_set_afterwards(jira: FakeJira) -> None:
    values = {"summary": "A", "customfield_7": "111", "environment": "Linux", "duedate": None}
    ticket = await jira.connector().create_ticket(jira.scope, values, "m-1")
    assert (ticket.fields["customfield_7"], ticket.fields["environment"]) == ("111", "Linux")


async def test_the_ticket_is_returned_even_if_the_rest_fails(jira: FakeJira) -> None:
    jira.transitions = []
    values = {"summary": "A", "status": "3", "customfield_7": "nonsense"}
    ticket = await jira.connector().create_ticket(jira.scope, values, "m-1")
    assert jira.count() == 1
    assert (ticket.fields["status"], ticket.fields["customfield_7"]) == ("1", None)


async def test_nothing_is_created_without_a_place_for_the_marker(jira: FakeJira) -> None:
    jira.field_types["labels"].types = ("11",)
    connector = jira.connector()
    with pytest.raises(RemoteRejected, match="Labels"):
        await connector.create_ticket(jira.scope, {"summary": "A"}, "m-1")
    assert jira.count() == 0
    await connector.create_ticket(jira.scope, {"summary": "A", "issuetype": "11"}, "m-1")


# Finding what was created


async def test_a_ticket_that_the_search_does_not_know_yet_is_found(jira: FakeJira) -> None:
    for number in range(5):
        jira.create({"summary": str(number)})
    jira.delayed_search = True
    connector = jira.connector()
    for number in range(170):
        jira.create({"summary": f"More {number}"})
    jira.fail_next("timeout", after_effect=True, writes=True)
    with pytest.raises(RemoteUnavailable):
        await connector.create_ticket(jira.scope, {"summary": "A"}, "support-app-7")
    changed = await connector.list_changed(jira.scope, datetime.now(UTC), None)
    assert len(changed.items) == 5  # The search really does not know it.
    found = await connector.find_by_marker(jira.scope, "support-app-7")
    assert found == max(jira.issues, key=int)
    assert await connector.find_by_marker(jira.scope, "support-app-8") is None


async def test_the_first_ticket_of_a_project_is_found_too(jira: FakeJira) -> None:
    jira.delayed_search = True
    connector = jira.connector()
    assert await connector.find_by_marker(jira.scope, "m-1") is None
    ticket = await connector.create_ticket(jira.scope, {"summary": "A"}, "m-1")
    assert await connector.find_by_marker(jira.scope, "m-1") == ticket.id


async def test_a_clone_is_not_taken_for_the_original(jira: FakeJira) -> None:
    ticket = await jira.connector().create_ticket(jira.scope, {"summary": "A"}, "m-1")
    clone = jira.create({"summary": "CLONE - A"})
    jira.issues[clone].fields["labels"] = ["m-1"]
    for jira.delayed_search in (False, True):
        assert await jira.connector().find_by_marker(jira.scope, "m-1") == ticket.id


async def test_a_marker_in_other_capitals_is_another_one(jira: FakeJira) -> None:
    await jira.connector().create_ticket(jira.scope, {"summary": "A"}, "M-1")
    assert await jira.connector().find_by_marker(jira.scope, "m-1") is None


@pytest.mark.parametrize("scope", ["SUP", "10000 OR project = 10001", "", "\uff11"])
async def test_only_ids_get_into_queries(jira: FakeJira, scope: str) -> None:
    for attempt in (
        jira.connector().list_changed(scope, datetime.now(UTC), None),
        jira.connector().find_by_marker(scope, "m-1"),
    ):
        with pytest.raises(RemoteRejected):
            await attempt
    assert jira.requests == []


# Finding changes


@pytest.mark.parametrize("zone", ["UTC", "Australia/Sydney", "America/New_York", "Asia/Kolkata"])
@pytest.mark.parametrize(
    "moment",
    [
        datetime(2027, 3, 14, 7, 0, 30, tzinfo=UTC),  # 2:00 to 3:00 does not exist in New York.
        datetime(2027, 11, 7, 6, 30, tzinfo=UTC),  # 1:30 happens twice there.
        datetime(2027, 10, 2, 16, 10, 59, 999000, tzinfo=UTC),  # The same in Sydney
    ],
)
async def test_changes_are_found_whatever_the_time_zone_of_the_account(
    jira: FakeJira, zone: str, moment: datetime
) -> None:
    jira.time_zone = zone
    times = [moment - timedelta(hours=2), moment, moment + timedelta(minutes=45)]
    ids = []
    for changed in times:
        ids.append(jira.create({"summary": "A"}))
        jira.issues[ids[-1]].updated = changed
    page = await jira.connector().list_changed(jira.scope, moment, None)
    assert [(item.ticket_id, item.updated_at) for item in page.items] == [
        (ids[1], times[1]),
        (ids[2], times[2]),
    ]


async def test_what_the_search_learns_late_is_still_found(jira: FakeJira) -> None:
    """The engine continues where it stopped, at the newest change that it saw."""
    late, newest = jira.create({"summary": "Late"}), jira.create({"summary": "Newest"})
    now = datetime.now(UTC)
    jira.issues[late].updated = now - timedelta(minutes=3)
    jira.issues[newest].updated = now
    page = await jira.connector().list_changed(jira.scope, now, None)
    assert late in [item.ticket_id for item in page.items]


async def test_only_the_given_project_is_searched(jira: FakeJira) -> None:
    moved = jira.create({"summary": "A"})
    jira.move(moved, jira.other_project)
    since = datetime.now(UTC)
    assert (await jira.connector().list_changed(jira.scope, since, None)).items == []
    page = await jira.connector().list_changed(jira.other_project.id, since, None)
    assert [item.ticket_id for item in page.items] == [moved]


async def test_the_same_page_again_does_not_loop_forever() -> None:
    body = {"issues": [], "nextPageToken": "same"}
    connector = answering(lambda request: httpx.Response(200, json=body))
    with pytest.raises(RemoteUnavailable):
        await connector.list_changed("1", datetime.now(UTC), "same")


async def test_a_moved_ticket_keeps_its_id(jira: FakeJira) -> None:
    connector = jira.connector()
    before = await connector.create_ticket(jira.scope, {"summary": "A"}, "m-1")
    jira.move(before.id, jira.other_project)
    after = await connector.fetch_ticket(before.id)
    assert (after.id, after.key, after.scope) == (before.id, "OPS-1", jira.other_project.id)
    assert (await connector.update_ticket(before.id, {"summary": "B"})).fields["summary"] == "B"


# Status


async def test_only_direct_steps_are_taken(jira: FakeJira) -> None:
    jira.transitions = [Transition("1", "Start", "3", "1"), Transition("2", "End", "10001", "3")]
    connector = jira.connector()
    ticket_id = jira.create({"summary": "A"})
    with pytest.raises(RemoteRejected, match="After To Do it allows: In Progress"):
        await connector.update_ticket(ticket_id, {"status": "10001"})
    assert jira.issues[ticket_id].fields["status"] == {"id": "1"}
    await connector.update_ticket(ticket_id, {"status": "3"})
    ticket = await connector.update_ticket(ticket_id, {"status": "10001", "summary": "B"})
    assert (ticket.fields["status"], ticket.fields["summary"]) == ("10001", "B")
    with pytest.raises(RemoteRejected, match="allows: nothing"):
        await connector.update_ticket(ticket_id, {"status": "1"})


async def test_the_status_it_already_has_needs_no_step(jira: FakeJira) -> None:
    jira.transitions = []
    ticket_id = jira.create({"summary": "A"})
    ticket = await jira.connector().update_ticket(ticket_id, {"status": "1"})
    assert ticket.fields["status"] == "1"


async def test_screens_of_steps(jira: FakeJira) -> None:
    ticket_id = jira.create({"summary": "A"})
    connector = jira.connector()
    await connector.update_ticket(ticket_id, {"status": "10001"})
    assert jira.issues[ticket_id].fields["resolution"] == {"id": "10000"}  # Done

    reason = {"name": "Reason", "required": True, "hasDefaultValue": False}
    jira.transitions = [Transition("1", "Reopen", "1", fields={"customfield_1": reason})]
    with pytest.raises(RemoteRejected, match="Reopen needs Reason"):
        await connector.update_ticket(ticket_id, {"status": "1"})
    # Another step leads there without questions.
    jira.transitions.append(Transition("2", "Back", "1"))
    await connector.update_ticket(ticket_id, {"status": "1"})
    jira.transitions = [
        Transition("3", "Start", "3", fields={"customfield_1": {**reason, "hasDefaultValue": True}})
    ]
    await connector.update_ticket(ticket_id, {"status": "3"})


# Comments


async def test_an_internal_note_is_internal_in_jira_too(jira: FakeJira) -> None:
    ticket_id = jira.create({"summary": "A"})
    await jira.connector().add_comment(ticket_id, "Secret", internal=True, marker="m-1")
    [comment] = jira.issues[ticket_id].comments
    assert comment["properties"]["sd.public.comment"] == {"internal": True}


async def test_a_note_that_jira_would_publish_is_removed(jira: FakeJira) -> None:
    ticket_id = jira.create({"summary": "A"})
    jira.publishes_notes = True
    with pytest.raises(RemoteRejected, match="removed"):
        await jira.connector().add_comment(ticket_id, "Secret", internal=True, marker="m-1")
    assert jira.issues[ticket_id].comments == []

    jira.can_delete_comments = False
    with pytest.raises(RemoteRejected, match=r"Check it there: .*/comment/\d+"):
        await jira.connector().add_comment(ticket_id, "Secret", internal=True, marker="m-1")


async def test_doubts_about_a_comment_in_a_service_project_make_it_internal(
    jira: FakeJira,
) -> None:
    ticket_id = jira.create({"summary": "A"})
    body = to_adf("Hi")
    jira.raw_comment(ticket_id, body, "ann-1")
    jira.raw_comment(ticket_id, body, "ann-1", visibility={"type": "group", "value": "staff"})
    jira.raw_comment(ticket_id, body, "ann-1", properties={"sd.public.comment": {"internal": True}})
    connector = jira.connector()
    comments = await connector.list_comments(ticket_id)
    assert [comment.internal for comment in comments] == [False, True, True]

    # The two ways in which Jira says it do not agree.
    jira.publishes_notes = True
    comments = await connector.list_comments(ticket_id)
    assert [comment.internal for comment in comments] == [False, True, True]


async def test_comments_elsewhere_are_internal_unless_an_administrator_shares_them() -> None:
    jira = FakeJira("software", share_comments=False, internal_role="")
    ticket_id = jira.create({"summary": "A"})
    connector = jira.connector()
    jira.comment(ticket_id, "From a developer", internal=False)
    reply = await connector.add_comment(ticket_id, "From a customer", internal=False, marker="m-1")
    assert not reply.internal
    with pytest.raises(RemoteRejected, match="no role"):
        await connector.add_comment(ticket_id, "Secret", internal=True, marker="m-2")
    assert [c.internal for c in await connector.list_comments(ticket_id)] == [True, False]
    shared = await jira.connector(share_comments=True).list_comments(ticket_id)
    assert [comment.internal for comment in shared] == [False, False]
    assert len(jira.issues[ticket_id].comments) == 2


async def test_notes_elsewhere_are_restricted_to_a_role(software: FakeJira) -> None:
    ticket_id = software.create({"summary": "A"})
    await software.connector().add_comment(ticket_id, "Secret", internal=True, marker="m-1")
    assert software.issues[ticket_id].comments[0]["visibility"] == {
        "type": "role",
        "value": "Developers",
    }
    with pytest.raises(RemoteRejected):
        await software.connector(internal_role="Nobody").add_comment(
            ticket_id, "Secret", internal=True, marker="m-2"
        )
    assert len(software.issues[ticket_id].comments) == 1


async def test_the_marker_of_others_is_ignored(jira: FakeJira, software: FakeJira) -> None:
    ticket_id = software.create({"summary": "A"})
    forged = {"support-app": {"marker": "m-1", "internal": False}}
    software.raw_comment(ticket_id, to_adf("Hi"), "ann-1", properties=forged)
    other_id = jira.create({"summary": "A"})
    jira.raw_comment(other_id, to_adf("Hi"), "ann-1", properties=forged)
    [comment] = await jira.connector().list_comments(other_id)
    assert comment.marker is None
    software.raw_comment(ticket_id, to_adf("Hi"), BOT, properties={"support-app": "nonsense"})
    for comment in await software.connector(share_comments=False).list_comments(ticket_id):
        assert comment.marker is None
        assert comment.internal


async def test_many_comments(jira: FakeJira) -> None:
    ticket_id = jira.create({"summary": "A"})
    written = [jira.comment(ticket_id, f"No {i}", internal=False) for i in range(205)]
    comments = await jira.connector().list_comments(ticket_id)
    assert [comment.id for comment in comments] == written


async def test_empty_comments_are_not_sent(jira: FakeJira) -> None:
    ticket_id = jira.create({"summary": "A"})
    with pytest.raises(RemoteRejected):
        await jira.connector().add_comment(ticket_id, " \n", internal=False, marker="m-1")


# Files


@pytest.mark.parametrize("redirects", [False, True])
async def test_the_token_is_never_sent_to_the_storage(jira: FakeJira, redirects: bool) -> None:
    ticket_id = jira.create({"summary": "A"})
    attachment_id = jira.attach(ticket_id, "a.txt", b"hello")
    jira.redirects_downloads = redirects
    jira.requests.clear()
    assert await content_of(jira.connector(), attachment_id) == b"hello"
    hosts = [request.url.host for request in jira.requests]
    assert hosts == ["example.atlassian.net"] + (["media.example.com"] if redirects else [])
    assert "authorization" in jira.requests[0].headers
    if redirects:  # The fake checks this too.
        assert "authorization" not in jira.requests[1].headers


@pytest.mark.parametrize(
    ("location", "expected"),
    [
        (f"http://{MEDIA.removeprefix('https://')}/a", RemoteRejected),
        ("file:///etc/passwd", RemoteRejected),
        ("https://storage.example:port/", RemoteUnavailable),
        (f"{SITE}/again", RemoteRejected),  # Forever
    ],
)
async def test_bad_redirects(location: str, expected: type[Exception]) -> None:
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(303, headers={"Location": location})

    with pytest.raises(expected):
        await content_of(answering(handler), "1")
    assert len(seen) <= 4
    assert all(url.startswith(SITE) for url in seen)


async def test_downloads_that_fail(jira: FakeJira) -> None:
    with pytest.raises(RemoteNotFound):
        await content_of(jira.connector(), "404")

    async def broken() -> Any:
        yield b"half"
        raise httpx.ReadError("connection lost")

    connector = answering(lambda request: httpx.Response(200, content=broken()))
    parts = []
    with pytest.raises(RemoteUnavailable):
        async for part in connector.download_attachment("1", "1"):
            parts.append(part)
    assert parts == [b"half"]


async def test_uploads_that_are_refused(jira: FakeJira) -> None:
    ticket_id = jira.create({"summary": "A"})
    jira.max_file = 3
    with pytest.raises(RemoteRejected, match="maximum size"):
        await jira.connector().add_attachment(ticket_id, "a.txt", "text/plain", b"hello")
    jira.can_attach = False
    # The connection as a whole still works, so it must not be paused.
    with pytest.raises(RemoteRejected, match="not allowed"):
        await jira.connector().add_attachment(ticket_id, "a.txt", "text/plain", b"x")


async def test_files_are_internal_because_jira_does_not_say_otherwise(jira: FakeJira) -> None:
    ticket_id = jira.create({"summary": "A"})
    jira.attach(ticket_id, "a.txt", b"hello")
    await jira.connector().add_attachment(ticket_id, 'a"b\\c.txt', "text/plain", b"x")
    files = await jira.connector().list_attachments(ticket_id)
    assert [file.internal for file in files] == [True, True]


# People


async def test_people_who_hide_their_address(jira: FakeJira) -> None:
    connector = jira.connector()
    bob = await connector.find_person("bob@example.com")
    assert bob is not None
    assert (bob.id, bob.name, bob.email) == ("bob-1", "Bob Baker", None)
    assert (await connector.find_person("Ann@Example.com") or bob).id == "ann-1"

    # Someone whose address only starts like it, together with another
    jira.users["bob-2"] = User("bob-2", "Bob II", "bob@example.com.au", email_visible=False)
    assert await connector.find_person("bob@example.com") is None
    ann = User("ann-2", "Ann II", "ann@example.com.au", email_visible=False)
    jira.users["ann-2"] = ann
    assert (await connector.find_person("ann@example.com") or bob).id == "ann-1"


async def test_nobody_can_pretend_to_be_someone_else_by_name(jira: FakeJira) -> None:
    jira.users["eve-1"] = User("eve-1", "boss@example.com", "eve@evil.example", email_visible=False)
    assert await jira.connector().find_person("boss@example.com") is None


async def test_accounts_that_are_no_person(jira: FakeJira) -> None:
    jira.users["ann-1"].type = "app"
    assert await jira.connector().find_person("ann@example.com") is None


async def test_nobody_is_found_without_permission(jira: FakeJira) -> None:
    jira.can_browse_users = False
    assert await jira.connector().find_person("ann@example.com") is None


async def test_a_comment_whose_author_is_gone() -> None:
    comment = {"id": "5", "created": "2027-01-01T00:00:00.000+0000", "body": None}
    answers: dict[str, Any] = {
        "myself": {"accountId": "me"},
        "comment": {"comments": [comment], "total": 1},
        "list": {"values": []},
        "1": {"fields": {"project": {"projectTypeKey": "business"}}},
    }
    connector = answering(
        lambda request: httpx.Response(200, json=answers[request.url.path.rpartition("/")[2]])
    )
    [found] = await connector.list_comments("1")
    assert (found.author.name, found.is_own, found.internal, found.body) == (
        "Anonymous",
        False,
        True,
        "",
    )


# Webhooks


def test_the_signature_in_atlassians_documentation() -> None:
    """https://developer.atlassian.com/cloud/jira/platform/webhooks/#secure-admin-webhooks"""
    connector = answering(
        lambda request: httpx.Response(500), **{"webhook_secret": "It's a Secret to Everybody"}
    )
    signature = "sha256=a4771c39fbe90f317c7824e83ddef3caae9cb3d976c214ace1f2937e133263c9"
    # It is right, and so what is wrong is that the text is no JSON.
    with pytest.raises(InvalidWebhook, match="JSON"):
        connector.parse_webhook({"x-hub-signature": signature}, b"Hello World!")
    for wrong in (signature[:-1] + "8", signature.removeprefix("sha256="), "sha1=" + signature[7:]):
        with pytest.raises(InvalidWebhook, match="signature"):
            connector.parse_webhook({"x-hub-signature": wrong}, b"Hello World!")


def test_webhooks_about_other_things(jira: FakeJira) -> None:
    connector = jira.connector()
    issue = {"id": "10001", "key": "SUP-1"}
    for event, expected in [
        ({"webhookEvent": "jira:issue_created", "issue": issue}, [("changed", "10001")]),
        (
            {"webhookEvent": "comment_created", "issue": issue},
            [("changed", "10001")],
        ),
        (
            {"webhookEvent": "comment_deleted", "issue": issue},
            [("changed", "10001")],
        ),
        ({"webhookEvent": "jira:issue_deleted", "issue": {"id": 10001}}, [("deleted", "10001")]),
        ({"webhookEvent": "attachment_created", "attachment": {"id": 5}}, []),
        ({"webhookEvent": "project_deleted", "project": {"id": 5}}, []),
        ({"webhookEvent": "comment_created", "issue": None}, []),
        ([1, 2], []),
        (None, []),
    ]:
        request = jira.signed(event)  # type: ignore[arg-type]
        events = connector.parse_webhook(request.headers, request.body)
        assert [(found.kind, found.ticket_id) for found in events] == expected


def test_webhooks_without_a_secret_are_refused(jira: FakeJira) -> None:
    jira.webhook_secret = ""
    request = jira.signed({"webhookEvent": "jira:issue_deleted", "issue": {"id": "1"}})
    with pytest.raises(InvalidWebhook):
        jira.connector(webhook_secret="").parse_webhook(request.headers, request.body)


# The fake


async def test_the_fake_refuses_what_jira_refuses(jira: FakeJira) -> None:
    ticket_id = jira.create({"summary": "A"})
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(jira.handle),
        base_url=f"{SITE}/rest/api/3/",
        auth=(jira.email, jira.token),
    )

    async def status(method: str, path: str, **arguments: Any) -> int:
        return (await client.request(method, path, **arguments)).status_code

    comments = f"issue/{ticket_id}/comment"
    assert await status("POST", comments, json={"body": to_adf("ok")}) == 201
    empty_text = {"type": "paragraph", "content": [{"type": "text", "text": ""}]}
    for bad in (
        "text",
        {"type": "doc", "version": 1, "content": [empty_text]},
        {"type": "doc", "version": 1, "content": [{"type": "listItem", "content": []}]},
    ):
        assert await status("POST", comments, json={"body": bad}) == 400
    for jql in (
        'updated >= "2027-01-01 10:00"',
        "labels = x",
        "ORDER BY updated ASC",
        "project = 5",
    ):
        assert await status("GET", "search/jql", params={"jql": jql}) == 400
    assert await status("GET", "project/search?maxResults=101") == 400
    assert await status("GET", comments, auth=("a", "b")) == 401
    files = {"file": ("a.txt", b"x")}
    assert await status("POST", f"issue/{ticket_id}/attachments", files=files) == 403
    transition = {"transition": {"id": "77"}}
    assert await status("POST", f"issue/{ticket_id}/transitions", json=transition) == 400
    body = {"fields": {"project": {"id": "10000"}, "summary": "A", "issuetype": {"id": "10"}}}
    assert await status("POST", "issue", json=body) == 201
    del body["fields"]["issuetype"]
    assert await status("POST", "issue", json=body) == 400
    assert json.loads(jira.requests[-1].content) == body
    with pytest.raises(AssertionError, match="The fake has no"):
        await client.get("serverInfo")
