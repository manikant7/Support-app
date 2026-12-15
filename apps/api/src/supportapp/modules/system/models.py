from datetime import datetime

from sqlalchemy import DateTime
from sqlalchemy.orm import Mapped, mapped_column

from supportapp.core.db import Base


class JobHeartbeat(Base):
    """When a scheduled job last completed. One row per job name."""

    __tablename__ = "job_heartbeat"

    name: Mapped[str] = mapped_column(primary_key=True)
    completed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
