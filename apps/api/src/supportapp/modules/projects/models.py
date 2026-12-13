from uuid import UUID, uuid7

from sqlalchemy import String, Text
from sqlalchemy.orm import Mapped, mapped_column

from supportapp.core.db import Base


class Project(Base):
    __tablename__ = "project"

    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid7)
    key: Mapped[str] = mapped_column(String(10), unique=True)
    """The prefix of its ticket keys, such as OPS in OPS-12. Never changes."""
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    customer_visible: Mapped[bool] = mapped_column(default=False)
    """Whether customers can see this project and their own tickets in it."""
    is_archived: Mapped[bool] = mapped_column(default=False)
    last_ticket_number: Mapped[int] = mapped_column(default=0)
