from uuid import UUID

from fastapi import APIRouter, HTTPException, Request, status

from supportapp.core.db import SessionDep
from supportapp.modules.email import outbox, passwords, service
from supportapp.modules.email.models import OutgoingKind
from supportapp.modules.email.schemas import (
    EmailProblem,
    ForgotPassword,
    MailboxIn,
    MailboxOut,
    MailDirection,
    PasswordEmailOptions,
)
from supportapp.modules.identity.access import Admin
from supportapp.modules.identity.auth import TooManyAttemptsError
from supportapp.modules.identity.service import get_user

router = APIRouter(tags=["email"])

NO_MAILBOX = "no mail server is set up"


@router.get("/email/mailboxes")
async def list_mailboxes(_: Admin, session: SessionDep) -> list[MailboxOut]:
    return [service.show_mailbox(row) for row in await service.list_mailboxes(session)]


@router.post("/email/mailboxes", status_code=status.HTTP_201_CREATED)
async def create_mailbox(body: MailboxIn, user: Admin, session: SessionDep) -> MailboxOut:
    return service.show_mailbox(await service.save_mailbox(session, user, None, body))


@router.put("/email/mailboxes/{mailbox_id}")
async def update_mailbox(
    mailbox_id: UUID, body: MailboxIn, user: Admin, session: SessionDep
) -> MailboxOut:
    return service.show_mailbox(await service.save_mailbox(session, user, mailbox_id, body))


@router.delete("/email/mailboxes/{mailbox_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_mailbox(mailbox_id: UUID, _: Admin, session: SessionDep) -> None:
    await service.delete_mailbox(session, await service.get_mailbox(session, mailbox_id, lock=True))


@router.post("/email/mailboxes/{mailbox_id}/check")
async def check_mailbox(mailbox_id: UUID, _: Admin, session: SessionDep) -> MailboxOut:
    """Signs in to both servers, without sending anything. See the errors in the answer."""
    mailbox = await service.get_mailbox(session, mailbox_id)
    await service.check_mailbox(mailbox)
    return service.show_mailbox(mailbox)


@router.get("/email/problems")
async def list_email_problems(_: Admin, session: SessionDep) -> list[EmailProblem]:
    """The latest messages that could not be sent or received."""
    return await service.list_problems(session)


@router.post(
    "/email/problems/{direction}/{message_id}/retry", status_code=status.HTTP_204_NO_CONTENT
)
async def retry_email(
    direction: MailDirection, message_id: UUID, _: Admin, session: SessionDep
) -> None:
    await service.retry(session, direction, message_id)


@router.get("/auth/forgot-password", tags=["auth"])
async def get_password_email_options(session: SessionDep) -> PasswordEmailOptions:
    return PasswordEmailOptions(available=await passwords.is_available(session))


@router.post("/auth/forgot-password", tags=["auth"], status_code=status.HTTP_204_NO_CONTENT)
async def forgot_password(body: ForgotPassword, request: Request, session: SessionDep) -> None:
    """Emails a link for choosing a password, if there is such an account. The answer is always the
    same."""
    if not await passwords.is_available(session):
        raise HTTPException(status.HTTP_409_CONFLICT, NO_MAILBOX)
    ip_address = request.client.host if request.client else "unknown"
    try:
        await passwords.request_link(session, body.email, ip_address)
    except TooManyAttemptsError as error:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "too many attempts, try again later",
            headers={"Retry-After": str(int(passwords.WINDOW.total_seconds()))},
        ) from error


@router.post("/users/{user_id}/password-email", status_code=status.HTTP_204_NO_CONTENT)
async def email_password_link(user_id: UUID, _: Admin, session: SessionDep) -> None:
    """The same as a password link, but sent to the user."""
    user = await get_user(session, user_id)
    if not await outbox.queue(session, OutgoingKind.INVITATION, user):
        raise HTTPException(
            status.HTTP_409_CONFLICT, "no mail server is set up, or the user is deactivated"
        )
