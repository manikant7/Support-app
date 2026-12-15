"""Arithmetic with working time.

Working hours are given in local time, and real time between them is counted. A night shift in
which the clocks go forward therefore has one hour less.
"""

from collections.abc import Generator
from datetime import UTC, date, datetime, time, timedelta
from functools import lru_cache
from zoneinfo import ZoneInfo

from supportapp.modules.sla.models import BusinessCalendar

MAX_DAYS = 3660
"""How far ahead to look. Only a calendar with next to no working time gets there."""


@lru_cache
def _zone(name: str) -> ZoneInfo:
    return ZoneInfo(name)


def _work_periods(
    calendar: BusinessCalendar, start: datetime
) -> Generator[tuple[datetime, datetime]]:
    """Working periods in UTC that end after `start`, in order."""
    zone = _zone(calendar.timezone)
    by_weekday: dict[int, list[tuple[time, time]]] = {}
    for period in sorted(calendar.periods, key=lambda period: str(period["start"])):
        by_weekday.setdefault(period["weekday"], []).append(
            (time.fromisoformat(period["start"]), time.fromisoformat(period["end"]))
        )
    holidays = {date.fromisoformat(day) for day in calendar.holidays}
    first = start.astimezone(zone).date()
    for day in (first + timedelta(days=offset) for offset in range(MAX_DAYS)):
        if day in holidays:
            continue
        for opens, closes in by_weekday.get(day.weekday(), []):
            end_day = day + timedelta(days=1) if closes == time(0) else day
            begin = datetime.combine(day, opens, zone).astimezone(UTC)
            end = datetime.combine(end_day, closes, zone).astimezone(UTC)
            if end > start and end > begin:
                yield begin, end


def working_seconds(calendar: BusinessCalendar, start: datetime, end: datetime) -> int:
    """How much working time there is between two moments."""
    total = timedelta()
    for begin, finish in _work_periods(calendar, start):
        if begin >= end:
            break
        total += min(finish, end) - max(begin, start)
    return round(total.total_seconds())


def add_working_seconds(calendar: BusinessCalendar, start: datetime, seconds: int) -> datetime:
    """When that much working time has passed. With none left to pass, or negative, `start`
    moves back by it, which is in the past and that is all that matters."""
    if seconds <= 0:
        return start + timedelta(seconds=seconds)
    left = timedelta(seconds=seconds)
    finish = start
    for begin, finish in _work_periods(calendar, start):
        begin = max(begin, start)
        if finish - begin >= left:
            return begin + left
        left -= finish - begin
    return finish
