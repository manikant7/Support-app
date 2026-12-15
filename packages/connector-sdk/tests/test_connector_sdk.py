from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest

from supportapp_connectors import (
    AuthenticationFailed,
    ConnectorError,
    RateLimited,
    RemoteNotFound,
    RemoteRejected,
    RemoteUnavailable,
    raise_for_remote,
)


def answer(status: int, headers: dict[str, str] | None = None) -> httpx.Response:
    request = httpx.Request("GET", "https://remote.example/a?token=secret")
    return httpx.Response(status, headers=headers, request=request)


@pytest.mark.parametrize(
    ("status", "expected"),
    [
        (302, RemoteRejected),
        (400, RemoteRejected),
        (401, AuthenticationFailed),
        (403, AuthenticationFailed),
        (404, RemoteNotFound),
        (408, RemoteUnavailable),
        (429, RateLimited),
        (503, RemoteUnavailable),
    ],
)
def test_every_status_has_a_meaning(status: int, expected: type[ConnectorError]) -> None:
    with pytest.raises(expected) as error:
        raise_for_remote(answer(status), "because")
    assert "because" in str(error.value)
    assert "secret" not in str(error.value)


def test_success_raises_nothing() -> None:
    raise_for_remote(answer(204))


def test_how_long_to_wait() -> None:
    soon = format_datetime(datetime.now(UTC) + timedelta(seconds=100), usegmt=True)
    for value, low, high in [("7", 7, 7), (soon, 90, 100), ("nonsense", 60, 60), ("", 60, 60)]:
        with pytest.raises(RateLimited) as error:
            raise_for_remote(answer(429, {"retry-after": value}))
        assert low <= error.value.retry_after <= high
