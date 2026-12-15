from datetime import datetime
from typing import Literal

from pydantic import BaseModel

type ComponentState = Literal["ok", "unavailable"]


class SystemStatus(BaseModel):
    version: str
    database: ComponentState
    storage: ComponentState
    worker: ComponentState
    worker_last_seen: datetime | None
