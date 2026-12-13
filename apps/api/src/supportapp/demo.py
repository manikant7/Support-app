"""Example data for trying the application and for browser tests."""

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from supportapp.modules.automation.schemas import Action, ActionKind, RuleIn, Trigger, TriggerKind
from supportapp.modules.automation.service import create_rule
from supportapp.modules.catalog.models import CatalogItem
from supportapp.modules.catalog.schemas import CatalogItemIn
from supportapp.modules.catalog.service import save_item
from supportapp.modules.email.models import Tls
from supportapp.modules.email.schemas import MailboxIn
from supportapp.modules.email.service import save_mailbox
from supportapp.modules.identity import auth
from supportapp.modules.identity import service as identity
from supportapp.modules.identity.models import Role, User
from supportapp.modules.identity.schemas import TeamUpdate, UserCreate
from supportapp.modules.kb.models import Audience
from supportapp.modules.kb.schemas import ArticleIn
from supportapp.modules.kb.service import create_article
from supportapp.modules.projects.models import FieldType, Priority, StatusCategory
from supportapp.modules.projects.schemas import CustomFieldIn, ProjectAccess, ProjectCreate
from supportapp.modules.projects.service import create_project, set_access
from supportapp.modules.projects.workflow import list_statuses, list_types, replace_fields
from supportapp.modules.replies.models import CannedReply
from supportapp.modules.replies.schemas import CannedReplyIn
from supportapp.modules.replies.service import save_reply
from supportapp.modules.sla.schemas import CalendarIn, SlaPolicyIn, Targets, WorkPeriod
from supportapp.modules.sla.service import replace_policies, save_calendar
from supportapp.modules.tickets.access import get_ticket
from supportapp.modules.tickets.models import Visibility
from supportapp.modules.tickets.schemas import CommentCreate, TicketCreate, TicketUpdate
from supportapp.modules.tickets.service import add_comment, create_ticket, update_ticket

STAFF = [
    ("admin", "Asha Rao", Role.ADMIN),
    ("manager", "Tomás Vega", Role.MANAGER),
    ("agent", "Mina Park", Role.AGENT),
    ("agent2", "Jonas Weber", Role.AGENT),
    # Only works in OPS.
    ("ops", "Ines Duarte", Role.AGENT),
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
        "Incident", Priority.URGENT, StatusCategory.OPEN, "lena", "agent",
    ),
    (
        "Export of monthly invoices is missing March",
        "The CSV file goes straight from February to April.",
        "Incident", Priority.HIGH, StatusCategory.NEW, "omar", None,
    ),
    (
        "Add two colleagues to our account",
        "Please give both of them read access.",
        "Request", Priority.NORMAL, StatusCategory.WAITING, "lena", "agent2",
    ),
    (
        "Password reset email arrives after an hour",
        "Happens for company addresses. Private addresses are fine.",
        "Incident", Priority.NORMAL, StatusCategory.OPEN, "omar", "agent",
    ),
    (
        "Dark mode for the reports page",
        "It is very bright in the control room at night.",
        "Request", Priority.LOW, StatusCategory.NEW, "omar", None,
    ),
    (
        "Train arrivals show the wrong time zone",
        "Times are one hour early since the clocks changed.",
        "Incident", Priority.HIGH, StatusCategory.RESOLVED, "omar", "agent2",
    ),
]  # fmt: skip

# title, body, audience
ARTICLES = [
    (
        "Reset your web shop password",
        "1. Open the sign-in page and choose **Forgot password**.\n"
        "2. Enter the address you sign in with.\n"
        "3. Open the link in the email. It works for one hour.\n\n"
        "Nothing arrived? Check your spam folder first.",
        Audience.CUSTOMERS,
    ),
    (
        "Export invoices as a CSV file",
        "Open **Reports → Invoices**, choose the months you need and select **Export**.\n\n"
        "The file uses semicolons between the columns. In Excel, use **Data → From text**.",
        Audience.CUSTOMERS,
    ),
    (
        "Checkout errors: what to check first",
        "- Is the payment pool exhausted? See the **payments** dashboard.\n"
        "- Was there a release in the last hour?\n"
        "- Does the payment provider report problems?",
        Audience.STAFF,
    ),
]

# title, body
REPLIES = [
    (
        "Ask for more details",
        "Hello {{requester.name}},\n\n"
        "thank you for your message. To find the cause, we need to know:\n\n"
        "- When did it happen?\n- What did you do just before?\n- What did you see?\n\n"
        "Kind regards\n{{me.name}}",
    ),
    (
        "Solved, please check",
        "Hello {{requester.name}},\n\n"
        "this should work again. Please try it, and answer here if it does not.\n\n"
        "Kind regards\n{{me.name}}",
    ),
]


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
    admin = people["admin"]
    support = await create_project(
        session, admin, ProjectCreate(key="SUP", name="Customer support", customer_visible=True)
    )
    await create_project(session, admin, ProjectCreate(key="OPS", name="Internal operations"))
    await set_access(session, people["ops"], ProjectAccess(all_projects=False, projects=["OPS"]))

    affected, system, _ = await replace_fields(
        session,
        support,
        [
            CustomFieldIn(
                name="People affected",
                type=FieldType.NUMBER,
                hint="A rough number is fine.",
                customer_visible=True,
            ),
            CustomFieldIn(
                name="System",
                type=FieldType.SELECT,
                options=["Web shop", "Reports", "Mobile app"],
                customer_visible=True,
            ),
            CustomFieldIn(name="Root cause", type=FieldType.TEXT),
        ],
    )
    calendar = await save_calendar(
        session,
        CalendarIn(
            name="Office hours",
            timezone="Europe/Berlin",
            periods=[WorkPeriod(weekday=day, start="08:00", end="18:00") for day in range(5)],
        ),
    )
    targets = {
        Priority.URGENT: Targets(first_response=30, resolution=4 * 60),
        Priority.HIGH: Targets(first_response=2 * 60, resolution=10 * 60),
        Priority.NORMAL: Targets(first_response=8 * 60, resolution=40 * 60),
    }
    await replace_policies(
        session, support, [SlaPolicyIn(calendar_id=calendar.id, targets=targets)]
    )

    types = {row.name: row.id for row in await list_types(session, support.id)}
    for item in [
        CatalogItemIn(
            name="Report a problem",
            category="Help",
            summary="Something does not work as it should",
            instructions="Please describe what you did and what happened.",
            field_ids=[system.id, affected.id],
            type_id=types["Incident"],
            priority=Priority.HIGH,
            team_id=team.id,
        ),
        CatalogItemIn(
            name="Add or remove a user",
            category="Accounts",
            summary="Give a colleague access, or take it away",
            instructions="Include their **name**, **email address** and what they should see.",
            type_id=types["Request"],
            team_id=team.id,
        ),
    ]:
        await save_item(session, CatalogItem(project_id=support.id), item)
    for title, body, audience in ARTICLES:
        await create_article(
            session, admin, ArticleIn(title=title, body=body, audience=audience, project=None)
        )
    statuses = {row.category: row.id for row in await list_statuses(session, support.id)}
    for title, body in REPLIES:
        reply = CannedReplyIn(title=title, body=body, is_personal=False)
        await save_reply(session, admin, CannedReply(), reply)
    await create_rule(
        session,
        support,
        RuleIn(
            name="Close what has been resolved for a week",
            is_enabled=True,
            triggers=[
                Trigger(
                    kind=TriggerKind.IN_CATEGORY, category=StatusCategory.RESOLVED, hours=7 * 24
                )
            ],
            actions=[Action(kind=ActionKind.STATUS, target=statuses[StatusCategory.CLOSED])],
        ),
    )

    agent = people["agent"]
    for title, description, kind, priority, status, requester, assignee in TICKETS:
        ticket = await create_ticket(
            session,
            agent,
            TicketCreate(
                project="SUP",
                title=title,
                description=description,
                type_id=types[kind],
                priority=priority,
                requester_id=people[requester].id,
                assignee_id=people[assignee].id if assignee else None,
                team_id=team.id,
            ),
        )
        await update_ticket(
            session,
            people[assignee or "agent"],
            ticket,
            TicketUpdate(version=1, status_id=statuses[status]),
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

    # Last, so that the tickets above are not emailed. Mailpit shows everything that is sent.
    await save_mailbox(
        session,
        admin,
        None,
        MailboxIn(
            address="support@example.com",
            name="Example support",
            smtp_host="mailpit",
            smtp_port=1025,
            smtp_tls=Tls.NONE,
        ),
    )
    return True
