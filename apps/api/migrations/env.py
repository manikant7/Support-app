# Import every module's models so autogenerate can see them.
from alembic import context
from sqlalchemy import create_engine, pool, text

import supportapp.modules.identity.models
import supportapp.modules.projects.models
import supportapp.modules.system.models
import supportapp.modules.tickets.models  # noqa: F401
from supportapp.core.config import get_settings
from supportapp.core.db import Base

# Any constant works, as long as every release uses the same one.
MIGRATION_LOCK_ID = 7_283_645_110


def include_name(name: str | None, type_: str, _parents: object) -> bool:
    # Procrastinate's tables come from its own SQL, not from our models.
    return not (type_ == "table" and name is not None and name.startswith("procrastinate_"))


def run_migrations() -> None:
    engine = create_engine(get_settings().database_url, poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=Base.metadata,
            include_name=include_name,
            compare_server_default=True,
        )
        with context.begin_transaction():
            # Several replicas may start migrating at once; let one through at a time.
            connection.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": MIGRATION_LOCK_ID})
            context.run_migrations()


if context.is_offline_mode():
    raise SystemExit("Offline mode is not supported. Run against a database.")
run_migrations()
