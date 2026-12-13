"""What can go wrong. The sync engine reacts to these and treats any other exception as a bug."""

from datetime import UTC, datetime
from email.utils import parsedate_to_datetime

import httpx


class ConnectorError(Exception):
    """The message is shown to administrators, so it must not contain secrets."""


class AuthenticationFailed(ConnectorError):  # noqa: N818
    """The credentials are wrong or have expired. The connection is paused until someone acts."""


class RateLimited(ConnectorError):  # noqa: N818
    """Try again after `retry_after` seconds."""

    def __init__(self, message: str, retry_after: float = 60) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class RemoteUnavailable(ConnectorError):  # noqa: N818
    """A network failure, timeout or error in the remote system. Trying again may help. It is not
    known whether a change was made."""


class RemoteNotFound(ConnectorError):  # noqa: N818
    """It does not exist, or the account cannot see it."""


class RemoteRejected(ConnectorError):  # noqa: N818
    """The remote system refuses this change, and will again."""


class InvalidWebhook(ConnectorError):  # noqa: N818
    """The request does not come from the remote system."""


def _retry_after(response: httpx.Response) -> float:
    value = response.headers.get("retry-after", "")
    if value.isdigit():
        return float(value)
    try:
        wait = (parsedate_to_datetime(value) - datetime.now(UTC)).total_seconds()
    except TypeError, ValueError:
        return 60
    return max(wait, 1)


def raise_for_remote(response: httpx.Response, detail: str = "") -> None:
    """Turn an error status into the right exception. `detail` is what the body says."""
    code = response.status_code
    if code < 300:
        return
    message = f"{response.request.method} {response.request.url.path} answered {code}"
    if detail:
        message += f": {detail[:500]}"
    if code in (401, 403):
        raise AuthenticationFailed(message)
    if code in (404, 410):
        raise RemoteNotFound(message)
    if code == 429:
        raise RateLimited(message, _retry_after(response))
    if code == 503 and "retry-after" in response.headers:
        raise RateLimited(message, _retry_after(response))
    if code >= 500 or code in (408, 425):
        raise RemoteUnavailable(message)
    # Redirects too: the client does not follow them, because they could lead anywhere.
    raise RemoteRejected(message)
