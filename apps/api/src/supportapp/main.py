import asyncio
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from importlib.metadata import version

from fastapi import APIRouter, FastAPI

import supportapp.models
import supportapp.subscribers  # noqa: F401
from supportapp.core.config import get_settings
from supportapp.core.db import get_engine
from supportapp.core.events import bus
from supportapp.core.http import RequestProtection
from supportapp.core.logging import configure_logging
from supportapp.modules.automation import router as automation
from supportapp.modules.catalog import router as catalog
from supportapp.modules.email import router as email
from supportapp.modules.identity import auth_router
from supportapp.modules.identity import router as identity
from supportapp.modules.integrations import router as integrations
from supportapp.modules.kb import router as kb
from supportapp.modules.notifications import router as notifications
from supportapp.modules.projects import router as projects
from supportapp.modules.replies import router as replies
from supportapp.modules.sla import router as sla
from supportapp.modules.system import router as system
from supportapp.modules.tickets import router as tickets
from supportapp.modules.webhooks import router as webhooks


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
    configure_logging(get_settings())
    listener = asyncio.create_task(bus.run())
    yield
    listener.cancel()
    with suppress(asyncio.CancelledError):
        await listener
    await get_engine().dispose()


def create_app() -> FastAPI:
    app = FastAPI(
        title="support-app API",
        version=version("supportapp"),
        lifespan=lifespan,
        docs_url="/api/docs",
        redoc_url=None,
        openapi_url="/api/openapi.json",
        # Function names become method names in the generated TypeScript client.
        generate_unique_id_function=lambda route: route.name,
    )
    api = APIRouter(prefix="/api/v1")
    for module in (
        auth_router,
        identity,
        projects,
        sla,
        tickets,
        catalog,
        kb,
        system,
        automation,
        email,
        notifications,
        replies,
        webhooks,
        integrations,
    ):
        api.include_router(module.router)
    app.include_router(api)
    app.include_router(system.probes)
    app.add_middleware(RequestProtection, signed_paths=integrations.WEBHOOK_PATHS)
    return app


app = create_app()
