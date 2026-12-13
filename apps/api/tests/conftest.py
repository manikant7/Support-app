"""Tests run against a real PostgreSQL server, in a database recreated for each run."""

import os
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack
from dataclasses import dataclass
from pathlib import Path

import psycopg
import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from psycopg import sql
from sqlalchemy import make_url, text

TEST_DATABASE = "supportapp_test"

# Set before anything imports supportapp, so no test can touch the development database.
_server_url = make_url(os.environ["SUPPORTAPP_DATABASE_URL"]).set(drivername="postgresql")
os.environ["SUPPORTAPP_DATABASE_URL"] = _server_url.set(database=TEST_DATABASE).render_as_string(
    hide_password=False
)
os.environ["SUPPORTAPP_STORAGE_URL"] = "memory:///"


# These read the settings when they are imported.
from supportapp.core.db import Base, transaction  # noqa: E402
from supportapp.main import app  # noqa: E402
from supportapp.modules.identity import auth  # noqa: E402
from supportapp.modules.identity.access import session_cookie_name  # noqa: E402
from supportapp.modules.identity.models import CustomerOrg, Role, User  # noqa: E402
from supportapp.modules.projects.models import Project  # noqa: E402


@dataclass
class World:
    ids: dict[str, str]
    clients: dict[str, AsyncClient]

    def __getitem__(self, name: str) -> AsyncClient:
        return self.clients[name]

    async def ticket(self, by: str = "customer", **fields: object) -> str:
        """Create a ticket and return its key."""
        body = {"project": "SUP", "title": "Broken", **fields}
        response = await self[by].post("/api/v1/tickets", json=body)
        assert response.status_code == 201, response.text
        key: str = response.json()["key"]
        return key


def new_client() -> AsyncClient:
    return AsyncClient(transport=ASGITransport(app), base_url="http://test")


@pytest.fixture(scope="session")
def alembic_config() -> Config:
    return Config(Path(__file__).parent.parent / "alembic.ini")


@pytest.fixture(scope="session", autouse=True)
def _database(alembic_config: Config) -> None:
    name = sql.Identifier(TEST_DATABASE)
    with psycopg.connect(_server_url.render_as_string(False), autocommit=True) as connection:
        connection.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(name))
        connection.execute(sql.SQL("CREATE DATABASE {}").format(name))
    command.upgrade(alembic_config, "head")


@pytest.fixture(autouse=True)
async def _clean_tables(_database: None) -> None:
    tables = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    async with transaction() as session:
        await session.execute(text(f"TRUNCATE {tables}, procrastinate_jobs CASCADE"))


@pytest.fixture
async def client() -> AsyncGenerator[AsyncClient]:
    """Not signed in."""
    async with new_client() as client:
        yield client


@pytest.fixture
async def world() -> AsyncGenerator[World]:
    """Users of every kind, each with a signed-in client, and two projects."""
    async with transaction() as session:
        acme, other = CustomerOrg(name="Acme"), CustomerOrg(name="Other")
        users = {
            "admin": User(role=Role.ADMIN),
            "manager": User(role=Role.MANAGER),
            "agent": User(role=Role.AGENT),
            "agent2": User(role=Role.AGENT),
            "customer": User(role=Role.CUSTOMER, customer_org=acme),
            "colleague": User(role=Role.CUSTOMER, customer_org=acme),
            "outsider": User(role=Role.CUSTOMER, customer_org=other),
            "loner": User(role=Role.CUSTOMER),
        }
        for name, user in users.items():
            user.name = name
            user.email = f"{name}@example.com"
        session.add_all(users.values())
        session.add(Project(key="SUP", name="Support", customer_visible=True))
        session.add(Project(key="OPS", name="Operations"))
        await session.flush()
        tokens = {name: auth.start_session(session, user.id) for name, user in users.items()}
        ids = {name: str(user.id) for name, user in users.items()}

    async with AsyncExitStack() as stack:
        clients = {}
        for name, token in tokens.items():
            clients[name] = await stack.enter_async_context(new_client())
            clients[name].cookies.set(session_cookie_name(), token)
        yield World(ids=ids, clients=clients)
