import re
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Message, Receive, Scope, Send

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def is_cross_site(headers: Headers) -> bool:
    """Whether a browser sent this request from another site.

    Programs other than browsers send neither header. They hold no cookies that a malicious
    page could abuse, so they are allowed.
    """
    if fetch_site := headers.get("sec-fetch-site"):
        return fetch_site not in ("same-origin", "none")
    if origin := headers.get("origin"):
        return urlsplit(origin).netloc != headers.get("host")
    return False


class RequestProtection:
    """Block cross-site writes, and keep API responses out of caches. Other systems may write to
    paths that match `signed_paths`, which must check a signature instead of the cookie."""

    def __init__(self, app: ASGIApp, signed_paths: str = r"(?!)") -> None:
        self.app = app
        self.signed_paths = re.compile(signed_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        if (
            scope["method"] not in SAFE_METHODS
            and not self.signed_paths.fullmatch(scope["path"])
            and is_cross_site(Headers(scope=scope))
        ):
            response = JSONResponse({"detail": "cross-site request blocked"}, status_code=403)
            await response(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                MutableHeaders(scope=message).setdefault("cache-control", "no-store")
            await send(message)

        await self.app(scope, receive, send_with_headers)
