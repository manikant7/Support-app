"""Mentions of people in comments.

In the Markdown of a comment, a mention is a link to a person: `[@Mina Park](mention:ID)`. People
never see that while writing: the browser replaces names by such links when it sends a comment.
"""

import re
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import ARRAY, ColumnElement, Select, Uuid, cast, func, or_, select, text, union
from sqlalchemy.dialects.postgresql import TSQUERY
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.modules.identity.models import CURRENT_CUSTOMER, User
from supportapp.modules.tickets.access import readers, visible_entries
from supportapp.modules.tickets.activity import BY_PERSON, current_origin
from supportapp.modules.tickets.models import Comment, Ticket, Visibility
from supportapp.modules.tickets.schemas import Mentionable, MentionableOut

MAX_MENTIONS = 20
MAX_SUGGESTIONS = 8
# Of each kind of people, only so many are sorted. Whoever has more must type another letter.
MAX_CANDIDATES = 200
RECENT_COMMENTS = 50

# The name cannot contain brackets, so every search for its end stops at the next mention. Together
# with the possessive "*+", this takes time in proportion to the length of any text.
MENTION = re.compile(
    r"\[@([^\[\]\n]*+)\]"
    r"\(mention:([0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12})\)"
)
# The same characters as in the function `person_words` of the database.
_SEPARATORS = re.compile(r"[\s.\-_'(),/+\"&@]+")


def plain_mentions(body: str) -> str:
    """The same Markdown with "@Mina Park" for every mention, for readers elsewhere, who could not
    follow the link."""
    return MENTION.sub(r"@\1", body)


def mentioned_ids(body: str) -> set[UUID]:
    return {UUID(match[2]) for match in MENTION.finditer(body)}


def _as_link(user_id: UUID, name: str) -> str:
    label = re.sub(r"([\\`*_<>&~|])", r"\\\1", " ".join(name.split()))
    label = label.replace("[", "&#91;").replace("]", "&#93;")
    return f"[@{label}](mention:{user_id})"


def _is_among(people: list[UUID], others: Select[UUID]) -> ColumnElement[bool]:
    """Not two conditions joined by "or", because then PostgreSQL would read every user."""
    ids = func.unnest(cast(people, ARRAY(Uuid))).column_valued("person")
    return User.id.in_(union(select(ids), others))


def _allowed(actor: User, ticket: Ticket, visibility: Visibility) -> list[ColumnElement[bool]]:
    """Whom the actor can mention: anyone for whom one of these conditions holds. They must be able
    to read the comment. In addition, customers must know them already: from a public comment, as
    the requester, or because they belong to the same organisation."""
    groups = readers(ticket, visibility)
    if actor.role.is_staff:
        return groups
    authors = select(Comment.author_id).where(
        Comment.ticket_id == ticket.id, visible_entries(actor, Comment)
    )
    known = _is_among([ticket.requester_id], authors) & or_(*groups)
    if ticket.customer_org_id is None or ticket.customer_org_id != actor.customer_org_id:
        return [known]
    return [known, text(CURRENT_CUSTOMER) & (User.customer_org_id == actor.customer_org_id)]


async def check_mentions(
    session: AsyncSession, actor: User, ticket: Ticket, visibility: Visibility, body: str
) -> str:
    """The body as it is to be stored. A mention of someone who cannot be mentioned here, or does
    not exist, becomes plain text. That loses nothing the author wrote, and says the same in both
    cases. The others get the person's real name."""
    ids: list[UUID] = []
    for match in MENTION.finditer(body):
        if (user_id := UUID(match[2])) in ids:
            continue
        if len(ids) < MAX_MENTIONS:
            ids.append(user_id)
        elif actor.is_system or current_origin(session) != BY_PERSON:
            break  # Nobody could correct it, so the rest becomes plain text.
        else:
            raise HTTPException(
                status.HTTP_422_UNPROCESSABLE_CONTENT,
                f"a comment can mention at most {MAX_MENTIONS} people",
            )
    if not ids:
        return body

    rows = await session.execute(
        select(User.id, User.name).where(
            User.id.in_(ids), or_(*_allowed(actor, ticket, visibility))
        )
    )
    links = {user_id: _as_link(user_id, name) for user_id, name in rows}
    return MENTION.sub(lambda match: links.get(UUID(match[2]), f"@{match[1]}"), body)


def _begin_words(words: list[str], *, with_email: bool) -> ColumnElement[bool]:
    """Whether every one of these words begins a word of the name. Words of the email address are
    in the same index, but begin with an @."""
    terms = []
    for word in words:
        prefix = word.replace("\\", "\\\\")
        terms.append(f"('{prefix}':* | '@{prefix}':*)" if with_email else f"'{prefix}':*")
    return func.person_words(User.name, User.email).op("@@")(cast(" & ".join(terms), TSQUERY))


async def suggest(
    session: AsyncSession, actor: User, ticket: Ticket, visibility: Visibility, q: str
) -> MentionableOut:
    if not actor.role.is_staff:
        visibility = Visibility.PUBLIC
    groups = _allowed(actor, ticket, visibility)
    words = [word for word in _SEPARATORS.split(q.lower()) if word]
    if words:
        matches = _begin_words(words, with_email=actor.role.is_staff)
    else:
        recent = (
            select(Comment.author_id)
            .where(Comment.ticket_id == ticket.id, visible_entries(actor, Comment))
            .order_by(Comment.created_at.desc())
            .limit(RECENT_COMMENTS)
            .subquery()
        )
        people = [ticket.requester_id]
        if actor.role.is_staff and ticket.assignee_id:
            people.append(ticket.assignee_id)
        matches = _is_among(people, select(recent.c.author_id))

    # Plans depend on how common the letters are and how large the organisation is. A plan for any
    # values, which PostgreSQL would soon use instead, is ten times slower for some.
    await session.execute(select(func.set_config("plan_cache_mode", "force_custom_plan", True)))
    # One query for each group, because then each can use its index and stop early.
    found = union(
        *(
            select(User.id, User.name, User.email)
            .where(group, matches, User.id != actor.id)
            .limit(MAX_CANDIDATES)
            .subquery()
            .select()
            for group in groups
        )
    ).subquery()
    rows = (
        await session.execute(
            select(found).order_by(found.c.name, found.c.id).limit(MAX_SUGGESTIONS + 1)
        )
    ).all()
    return MentionableOut(
        people=[
            Mentionable(id=row.id, name=row.name, email=row.email if actor.role.is_staff else None)
            for row in rows[:MAX_SUGGESTIONS]
        ],
        is_complete=bool(words) and len(rows) <= MAX_SUGGESTIONS,
    )
