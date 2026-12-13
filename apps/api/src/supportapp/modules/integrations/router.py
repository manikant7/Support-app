import asyncio
from typing import Annotated
from uuid import UUID

import structlog
from fastapi import APIRouter, HTTPException, Query, Request, status

from supportapp.core.db import SessionDep, transaction
from supportapp.core.types import SearchText
from supportapp.modules.identity.access import Admin, Staff
from supportapp.modules.integrations import incoming, mapping, service
from supportapp.modules.integrations.connectors import open_connector
from supportapp.modules.integrations.models import LogLevel
from supportapp.modules.integrations.run import connection_failed, connection_worked
from supportapp.modules.integrations.schemas import (
    ConflictChoice,
    ConnectionCreate,
    ConnectionOut,
    ConnectionUpdate,
    ConnectorOut,
    IssuesOut,
    LogPage,
    MappingOut,
    MappingsIn,
    PersonOut,
    PersonUpdate,
    PreviewOut,
    ProjectLinkCreate,
    ProjectLinkOut,
    ProjectLinkUpdate,
    ScopeOut,
    ScopesOut,
    StartIn,
    TestResult,
    TicketConflictOut,
    TicketLinkOut,
)
from supportapp.modules.tickets.access import get_ticket
from supportapp_connectors import AuthenticationFailed, ConnectorError, RemoteTicket

log = structlog.stdlib.get_logger(__name__)

router = APIRouter(tags=["integrations"])

WEBHOOK_PATHS = r"/api/v1/integrations/connections/[^/]+/webhook"
"""Other systems write here. They are recognised by their signature."""
MAX_WEBHOOK_BYTES = 5 * 1024 * 1024
MAX_WEBHOOK_EVENTS = 1000
WAIT_SECONDS = 25
"""How long a person waits for the other system."""


def _explain(error: Exception) -> str:
    """Why a request that a person is waiting for has failed."""
    if isinstance(error, ConnectorError):
        return str(error) or type(error).__name__
    if isinstance(error, TimeoutError):
        return "there was no answer in time"
    log.error("connector_failed", exc_info=error)
    return f"unexpected error ({type(error).__name__}), see the log of the server"


# Connections


@router.get("/integrations/connectors")
async def list_connectors(_: Admin) -> list[ConnectorOut]:
    return service.list_connectors()


@router.get("/integrations/connections")
async def list_connections(_: Admin, session: SessionDep) -> list[ConnectionOut]:
    return await service.list_connections(session)


@router.post("/integrations/connections", status_code=status.HTTP_201_CREATED)
async def create_connection(body: ConnectionCreate, _: Admin, session: SessionDep) -> ConnectionOut:
    connection = await service.create_connection(session, body)
    return await service.show_connection(session, connection)


@router.get("/integrations/connections/{connection_id}")
async def get_connection(connection_id: UUID, _: Admin, session: SessionDep) -> ConnectionOut:
    connection = await service.get_connection(session, connection_id)
    return await service.show_connection(session, connection)


@router.patch("/integrations/connections/{connection_id}")
async def update_connection(
    connection_id: UUID, body: ConnectionUpdate, _: Admin, session: SessionDep
) -> ConnectionOut:
    connection = await service.get_connection(session, connection_id, lock=True)
    await service.update_connection(session, connection, body)
    return await service.show_connection(session, connection)


@router.delete("/integrations/connections/{connection_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_connection(connection_id: UUID, _: Admin, session: SessionDep) -> None:
    connection = await service.get_connection(session, connection_id, lock=True)
    await service.delete_connection(session, connection)


@router.post("/integrations/connections/{connection_id}/test")
async def test_connection(connection_id: UUID, _: Admin, session: SessionDep) -> TestResult:
    connection = await service.get_connection(session, connection_id)
    await session.commit()  # Nothing may be held during requests to other systems.
    try:
        async with asyncio.timeout(WAIT_SECONDS), open_connector(connection) as connector:
            account = await connector.test_connection()
    except Exception as error:
        if isinstance(error, ConnectorError) and not isinstance(error, AuthenticationFailed):
            async with transaction() as after:
                await connection_failed(after, connection_id, error)
        return TestResult(ok=False, message=_explain(error))
    async with transaction() as after:
        await connection_worked(after, connection_id)
    return TestResult(ok=True, message=account.name)


@router.get("/integrations/connections/{connection_id}/scopes")
async def list_remote_scopes(connection_id: UUID, _: Admin, session: SessionDep) -> ScopesOut:
    """The parts of the other system that can be linked to a project."""
    connection = await service.get_connection(session, connection_id)
    await session.commit()
    try:
        async with asyncio.timeout(WAIT_SECONDS), open_connector(connection) as connector:
            scopes = await connector.list_scopes()
    except Exception as error:
        return ScopesOut(items=[], problem=_explain(error))
    return ScopesOut(
        items=[ScopeOut(id=scope.id, name=scope.name) for scope in scopes], problem=None
    )


@router.post(
    "/integrations/connections/{connection_id}/retry", status_code=status.HTTP_204_NO_CONTENT
)
async def retry_all(connection_id: UUID, _: Admin, session: SessionDep) -> None:
    """Try everything again that has failed."""
    await service.retry_all(session, await service.get_connection(session, connection_id))


@router.post(
    "/integrations/connections/{connection_id}/webhook", status_code=status.HTTP_202_ACCEPTED
)
async def receive_webhook(connection_id: str, request: Request) -> None:
    """Called by the other system. Only says whether the signature is right."""
    unknown = HTTPException(status.HTTP_404_NOT_FOUND, "no such webhook")
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_WEBHOOK_BYTES:
            raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "too large")
    try:
        identifier = UUID(connection_id)
    except ValueError:
        raise unknown from None
    headers = {name.lower(): value for name, value in request.headers.items()}
    events = await incoming.read_webhook(identifier, headers, bytes(body))
    if events is None:
        raise unknown
    async with transaction() as session:
        await incoming.accept_webhook(session, identifier, events[:MAX_WEBHOOK_EVENTS])


# Project links


@router.post("/integrations/connections/{connection_id}/links", status_code=status.HTTP_201_CREATED)
async def create_project_link(
    connection_id: UUID, body: ProjectLinkCreate, user: Admin, session: SessionDep
) -> ProjectLinkOut:
    """A draft. Nothing is copied until it is started."""
    connection = await service.get_connection(session, connection_id)
    link = await service.create_link(session, user, connection, body)
    return await service.show_link(session, link)


@router.get("/integrations/links/{link_id}")
async def get_project_link(link_id: UUID, _: Admin, session: SessionDep) -> ProjectLinkOut:
    return await service.show_link(session, await service.get_link(session, link_id))


@router.patch("/integrations/links/{link_id}")
async def update_project_link(
    link_id: UUID, body: ProjectLinkUpdate, _: Admin, session: SessionDep
) -> ProjectLinkOut:
    link = await service.get_link(session, link_id, lock=True)
    await service.update_link(session, link, body)
    return await service.show_link(session, link)


@router.delete("/integrations/links/{link_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project_link(link_id: UUID, _: Admin, session: SessionDep) -> None:
    await service.delete_link(session, await service.get_link(session, link_id, lock=True))


@router.get("/integrations/links/{link_id}/mapping")
async def get_mapping(link_id: UUID, _: Admin, session: SessionDep) -> MappingOut:
    """Reads the fields from the other system each time, because people change them."""
    link = await service.get_link(session, link_id)
    await session.commit()
    problem = None
    fields = None
    try:
        async with asyncio.timeout(WAIT_SECONDS), open_connector(link.connection) as connector:
            fields = await connector.describe_fields(link.remote_scope)
    except Exception as error:
        problem = _explain(error)
    async with transaction() as after:
        link = await service.get_link(after, link_id, lock=True)
        if fields is not None:
            link.remote_fields = mapping.pack_fields(fields)
        return await mapping.show_mapping(after, link, problem)


@router.put("/integrations/links/{link_id}/mapping")
async def replace_mapping(
    link_id: UUID, body: MappingsIn, _: Admin, session: SessionDep
) -> MappingOut:
    link = await service.get_link(session, link_id, lock=True)
    await mapping.replace_mappings(session, link, body.mappings)
    return await mapping.show_mapping(session, link, None)


@router.post("/integrations/links/{link_id}/preview")
async def preview_project_link(link_id: UUID, _: Admin, session: SessionDep) -> PreviewOut:
    """What starting would do. Changes nothing on either side."""
    link = await service.get_link(session, link_id)
    await session.commit()
    result: tuple[int, bool, list[RemoteTicket]] = (0, False, [])
    problem = None

    async def read() -> tuple[int, bool, list[RemoteTicket]]:
        async with asyncio.timeout(WAIT_SECONDS), open_connector(link.connection) as connector:
            return await mapping.read_examples(connector, link.remote_scope)

    try:
        # Converting long texts can take seconds, in which nobody else would be served.
        result = await asyncio.to_thread(asyncio.run, read())
    except Exception as error:
        problem = _explain(error)
    async with transaction() as after:
        return await mapping.make_preview(after, link, *result, problem)


@router.post("/integrations/links/{link_id}/start")
async def start_project_link(
    link_id: UUID, body: StartIn, _: Admin, session: SessionDep
) -> ProjectLinkOut:
    link = await service.get_link(session, link_id, lock=True)
    await service.start_link(session, link, body.import_mode)
    return await service.show_link(session, link)


# What happens


@router.get("/integrations/log")
async def list_sync_log(
    _: Admin,
    session: SessionDep,
    connection_id: UUID | None = None,
    level: LogLevel | None = None,
    key: SearchText = "",
    cursor: UUID | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> LogPage:
    """Newest first. `key` is that of a ticket, on either side."""
    return await service.list_log(
        session, connection_id=connection_id, level=level, key=key, cursor=cursor, limit=limit
    )


@router.get("/integrations/issues")
async def list_sync_issues(
    _: Admin, session: SessionDep, connection_id: UUID | None = None
) -> IssuesOut:
    return await service.list_issues(session, connection_id)


@router.post(
    "/integrations/tickets/{external_link_id}/retry", status_code=status.HTTP_204_NO_CONTENT
)
async def retry_linked_ticket(external_link_id: UUID, _: Admin, session: SessionDep) -> None:
    await service.retry(session, await service.get_external_link(session, external_link_id))


@router.post(
    "/integrations/tickets/{external_link_id}/detach", status_code=status.HTTP_204_NO_CONTENT
)
async def detach_linked_ticket(external_link_id: UUID, _: Admin, session: SessionDep) -> None:
    """End the synchronisation of one ticket. Both tickets stay."""
    await service.detach(session, await service.get_external_link(session, external_link_id))


@router.get("/integrations/conflicts")
async def list_sync_conflicts(
    _: Admin, session: SessionDep, connection_id: UUID | None = None
) -> list[TicketConflictOut]:
    return await service.list_conflicts(session, connection_id)


@router.get("/integrations/connections/{connection_id}/people")
async def list_remote_people(
    connection_id: UUID, _: Admin, session: SessionDep, q: SearchText = ""
) -> list[PersonOut]:
    """Everyone that a synchronised ticket has mentioned."""
    connection = await service.get_connection(session, connection_id)
    return await service.list_people(session, connection, q)


@router.put("/integrations/people/{person_id}", status_code=status.HTTP_204_NO_CONTENT)
async def choose_user_for_person(
    person_id: UUID, body: PersonUpdate, _: Admin, session: SessionDep
) -> None:
    await service.choose_user(session, person_id, body.user_id)


# For all staff, about tickets that they can see


@router.get("/tickets/{key}/links")
async def list_ticket_links(key: str, user: Staff, session: SessionDep) -> list[TicketLinkOut]:
    return await service.list_ticket_links(session, await get_ticket(session, user, key))


@router.post("/tickets/{key}/links/{external_link_id}/sync", status_code=status.HTTP_204_NO_CONTENT)
async def sync_ticket_now(
    key: str, external_link_id: UUID, user: Staff, session: SessionDep
) -> None:
    ticket = await get_ticket(session, user, key)
    link = await service.get_external_link(session, external_link_id, ticket)
    await service.sync_now(session, link)


@router.post("/tickets/{key}/conflicts/{conflict_id}", status_code=status.HTTP_204_NO_CONTENT)
async def resolve_sync_conflict(
    key: str, conflict_id: UUID, body: ConflictChoice, user: Staff, session: SessionDep
) -> None:
    ticket = await get_ticket(session, user, key)
    await service.choose_side(session, ticket, conflict_id, body)
