from fastapi import APIRouter, HTTPException, status

from supportapp.modules.identity.access import Admin
from supportapp.modules.system import service
from supportapp.modules.system.schemas import SystemStatus

probes = APIRouter(include_in_schema=False)
router = APIRouter(prefix="/system", tags=["system"])


@probes.get("/healthz")
async def healthz() -> dict[str, str]:
    """Liveness: the process responds. Checks no dependencies, so a database outage does
    not restart every replica."""
    return {"status": "ok"}


@probes.get("/readyz")
async def readyz() -> dict[str, str]:
    """Readiness: this replica can serve requests."""
    if not await service.is_healthy("database", service.check_database):
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "database unavailable")
    return {"status": "ok"}


@router.get("/status")
async def get_system_status(_: Admin) -> SystemStatus:
    return await service.get_status()
