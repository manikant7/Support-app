from datetime import date
from itertools import pairwise
from typing import Annotated, Self
from uuid import UUID
from zoneinfo import available_timezones

from pydantic import AfterValidator, BaseModel, Field, StringConstraints, model_validator

from supportapp.core.types import Name
from supportapp.modules.identity.schemas import FromModel, Ref
from supportapp.modules.projects.models import Priority


def _known_timezone(value: str) -> str:
    if value not in available_timezones():
        raise ValueError("must be an IANA time zone, such as Europe/Berlin")
    return value


TimeOfDay = Annotated[str, StringConstraints(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")]
Minutes = Annotated[int, Field(ge=1, le=366 * 24 * 60)]


class WorkPeriod(BaseModel):
    weekday: Annotated[int, Field(ge=0, le=6)]
    """0 is Monday."""
    start: TimeOfDay
    end: TimeOfDay
    """00:00 is midnight at the end of the day."""

    @model_validator(mode="after")
    def _check(self) -> Self:
        if self.end != "00:00" and self.end <= self.start:
            raise ValueError("a period must end after it starts")
        return self


class CalendarIn(BaseModel):
    name: Name
    timezone: Annotated[str, AfterValidator(_known_timezone)]
    periods: Annotated[list[WorkPeriod], Field(min_length=1, max_length=70)]
    holidays: Annotated[list[date], Field(max_length=500)] = []

    @model_validator(mode="after")
    def _check(self) -> Self:
        ordered = sorted(self.periods, key=lambda period: (period.weekday, period.start))
        for first, second in pairwise(ordered):
            if first.weekday == second.weekday and (
                first.end == "00:00" or second.start < first.end
            ):
                raise ValueError("working periods must not overlap")
        return self


class CalendarOut(FromModel):
    id: UUID
    name: str
    timezone: str
    periods: list[WorkPeriod]
    holidays: list[date]


class Targets(BaseModel):
    """Minutes of working time. Null means that there is no target."""

    first_response: Minutes | None = None
    resolution: Minutes | None = None


class SlaPolicyIn(BaseModel):
    customer_org_id: UUID | None = None
    """Null applies to everyone without a policy of their own."""
    calendar_id: UUID
    targets: dict[Priority, Targets]


class SlaPoliciesIn(BaseModel):
    """Replaces all service levels of a project. Tickets that exist already keep the ones they
    have until their priority changes."""

    policies: Annotated[list[SlaPolicyIn], Field(max_length=200)]

    @model_validator(mode="after")
    def _check(self) -> Self:
        if len({policy.customer_org_id for policy in self.policies}) != len(self.policies):
            raise ValueError("each customer can only have one policy in a project")
        return self


class SlaPolicyOut(FromModel):
    customer_org: Ref | None
    calendar: Ref
    targets: dict[Priority, Targets]
