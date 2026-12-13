"""Example data for trying the application and for browser tests."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.modules.identity import auth
from supportapp.modules.identity import service as identity
from supportapp.modules.identity.models import Role, User
from supportapp.modules.identity.schemas import TeamUpdate, UserCreate
from supportapp.modules.projects.schemas import ProjectCreate
from supportapp.modules.projects.service import create_project
from supportapp.modules.tickets.access import get_ticket
from supportapp.modules.tickets.models import Priority, Status, TicketType, Visibility
from supportapp.modules.tickets.schemas import CommentCreate, TicketCreate, TicketUpdate
from supportapp.modules.tickets.service import add_comment, create_ticket, update_ticket

STAFF = [
    ("admin", "Asha Rao", Role.ADMIN),
    ("manager", "Tomás Vega", Role.MANAGER),
    ("agent", "Mina Park", Role.AGENT),
    ("agent2", "Jonas Weber", Role.AGENT),
]
CUSTOMERS = [
    ("lena", "Lena Fischer", "Northwind Foods"),
    ("omar", "Omar Haddad", "Brightline Rail"),
]

# title, description, type, priority, status, requester, assignee
TICKETS = [
    (
        "Checkout returns error 502 at busy times",
        "Since this morning about one payment in ten fails.\n\n"
        "1. Add any item to the basket\n2. Choose **Pay now**\n3. `502 Bad Gateway`",
        TicketType.INCIDENT, Priority.URGENT, Status.OPEN, "lena", "agent",
    ),
    (
        "Export of monthly invoices is missing March",
        "The CSV file goes straight from February to April.",
        TicketType.INCIDENT, Priority.HIGH, Status.NEW, "omar", None,
    ),
    (
        "Add two colleagues to our account",
        "Please give both of them read access.",
        TicketType.REQUEST, Priority.NORMAL, Status.WAITING, "lena", "agent2",
    ),
    (
        "Password reset email arrives after an hour",
        "Happens for company addresses. Private addresses are fine.",
        TicketType.INCIDENT, Priority.NORMAL, Status.OPEN, "omar", "agent",
    ),
    (
        "Dark mode for the reports page",
        "It is very bright in the control room at night.",
        TicketType.REQUEST, Priority.LOW, Status.NEW, "omar", None,
    ),
    (
        "Train arrivals show the wrong time zone",
        "Times are one hour early since the clocks changed.",
        TicketType.INCIDENT, Priority.HIGH, Status.RESOLVED, "omar", "agent2",
    ),
]  # fmt: skip


async def load_demo_data(session: AsyncSession, password: str) -> bool:
    """Does nothing and returns False if there are any users already."""
    if await session.scalar(select(User.id).limit(1)):
        return False

    password_hash = await auth.hash_password(password)
    people: dict[str, User] = {}
    for login, name, role in STAFF:
        people[login] = await identity.create_user(
            session, UserCreate(email=f"{login}@example.com", name=name, role=role)
        )
    for login, name, org_name in CUSTOMERS:
        org = await identity.create_org(session, org_name)
        people[login] = await identity.create_user(
            session,
            UserCreate(
                email=f"{login}@example.com",
                name=name,
                role=Role.CUSTOMER,
                customer_org_id=org.id,
            ),
        )
    for person in people.values():
        person.password_hash = password_hash

    team = await identity.create_team(session, "Application support")
    await identity.update_team(
        session, team.id, TeamUpdate(member_ids=[people["agent"].id, people["agent2"].id])
    )
    await create_project(
        session, ProjectCreate(key="SUP", name="Customer support", customer_visible=True)
    )
    await create_project(session, ProjectCreate(key="OPS", name="Internal operations"))

    agent = people["agent"]
    for title, description, kind, priority, status, requester, assignee in TICKETS:
        ticket = await create_ticket(
            session,
            agent,
            TicketCreate(
                project="SUP",
                title=title,
                description=description,
                type=kind,
                priority=priority,
                requester_id=people[requester].id,
                assignee_id=people[assignee].id if assignee else None,
                team_id=team.id,
            ),
        )
        await update_ticket(
            session, people[assignee or "agent"], ticket, TicketUpdate(version=1, status=status)
        )

    ticket = await get_ticket(session, agent, "SUP-1")
    for author, visibility, body in [
        ("agent", Visibility.PUBLIC, "Thanks for the clear steps. We can reproduce it."),
        ("agent2", Visibility.INTERNAL, "Looks like the payment pool is too small again."),
        ("lena", Visibility.PUBLIC, "Good to hear. It is worst around noon."),
    ]:
        await add_comment(
            session, people[author], ticket, CommentCreate(body=body, visibility=visibility)
        )
    return True
