"""Administration commands. Run with `python -m supportapp.cli`."""

import argparse
import asyncio
import sys

from pydantic import TypeAdapter, ValidationError
from sqlalchemy import select

import supportapp.models
import supportapp.subscribers  # noqa: F401
from supportapp.core.db import get_engine, transaction
from supportapp.demo import load_demo_data
from supportapp.modules.identity import auth
from supportapp.modules.identity.models import Role, User
from supportapp.modules.identity.schemas import Email


async def create_admin(email: str, name: str) -> str:
    """Create an administrator, or restore one who is locked out."""
    email = TypeAdapter[str](Email).validate_python(email)
    async with transaction() as session:
        user = await session.scalar(select(User).where(User.email == email))
        if user is None:
            user = User(email=email, name=name, role=Role.ADMIN)
            session.add(user)
        user.role = Role.ADMIN
        user.is_active = True
        user.customer_org = None
        await session.flush()
        url, _ = await auth.create_password_link(session, user)
    return f"{email} is an administrator. Choose a password within 3 days:\n{url}"


async def demo(password: str) -> str:
    async with transaction() as session:
        if await load_demo_data(session, password):
            return "Demo data added. Sign in as admin@example.com or agent@example.com."
    return "There are users already. Nothing was changed."


async def _run(arguments: argparse.Namespace) -> str:
    try:
        if arguments.command == "create-admin":
            return await create_admin(arguments.email, arguments.name)
        return await demo(arguments.password)
    finally:
        await get_engine().dispose()


def main() -> None:
    parser = argparse.ArgumentParser(prog="supportapp.cli", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("create-admin", help=create_admin.__doc__)
    admin.add_argument("email")
    admin.add_argument("--name", default="Administrator")
    demo_parser = commands.add_parser("demo", help="fill an empty database with example data")
    demo_parser.add_argument("--password", required=True, help="for every demo account")
    try:
        message = asyncio.run(_run(parser.parse_args()))
    except ValidationError as error:
        sys.exit(f"Invalid email address: {error.errors()[0]['msg']}")
    sys.stdout.write(message + "\n")


if __name__ == "__main__":
    main()
