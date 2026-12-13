from datetime import UTC, datetime


def now() -> datetime:
    """For waiting and leases. Tests replace it to let time pass."""
    return datetime.now(UTC)
