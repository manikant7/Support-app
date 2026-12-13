"""Requests to ServiceNow: signing in, errors and pages."""

import base64
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import httpx

from supportapp_connectors import (
    AuthenticationFailed,
    RemoteRejected,
    RemoteUnavailable,
    raise_for_remote,
)
from supportapp_servicenow.config import ServiceNowConfig

type Row = dict[str, Any]

_MAX_PAGES = 100


@dataclass(frozen=True, slots=True)
class Page:
    rows: list[Row]
    more: bool
    hidden: bool
    """There are rows, but the account cannot see any of them."""


def _json(response: httpx.Response) -> Any:
    try:
        return response.json()
    except ValueError:
        return None


def _plain(row: Row) -> Row:
    """References are objects in some answers, even if only their value was asked for."""
    return {
        key: value.get("value") if isinstance(value, dict) else value for key, value in row.items()
    }


def _detail(response: httpx.Response) -> str:
    """What the body of an error says."""
    body = _json(response)
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        return ": ".join(str(error[key]) for key in ("message", "detail") if error.get(key))
    return ""


def _raise_for_status(response: httpx.Response) -> None:
    detail = _detail(response)
    refused_change = (
        response.status_code == 403
        and response.request.method != "GET"
        and "not authorized" not in detail.lower()
        and "api level" not in detail.lower()
    )
    if refused_change:
        # A business rule, a data policy or missing rights for this record. The credentials are
        # fine, and other changes may work.
        raise RemoteRejected(f"ServiceNow refused the change: {detail[:500] or 'no reason given'}")
    raise_for_remote(response, detail)


class Client:
    def __init__(self, config: ServiceNowConfig, http: httpx.AsyncClient) -> None:
        self._config = config
        self._http = http
        self._token = ""
        self._token_ends = 0.0

    async def _post_for_token(self) -> None:
        secret = self._config.client_secret
        request = self._http.build_request(
            "POST",
            f"{self._config.instance_url}/oauth_token.do",
            data={
                "grant_type": "client_credentials",
                "client_id": self._config.client_id or "",
                "client_secret": secret.get_secret_value() if secret else "",
            },
            headers={"accept": "application/json"},
        )
        response = await self._exchange(request, stream=False)
        body = _json(response)
        if response.status_code in (400, 401, 403):
            reason = body.get("error_description") if isinstance(body, dict) else None
            raise AuthenticationFailed(
                f"ServiceNow refused the OAuth client: {str(reason or response.status_code)[:200]}"
            )
        raise_for_remote(response)
        if not isinstance(body, dict) or not isinstance(body.get("access_token"), str):
            raise RemoteUnavailable("ServiceNow did not answer with a token")
        self._token = body["access_token"]
        try:
            lifetime = float(body.get("expires_in", 0))
        except TypeError, ValueError:
            lifetime = 0
        self._token_ends = time.monotonic() + lifetime - 30

    async def _exchange(self, request: httpx.Request, *, stream: bool) -> httpx.Response:
        try:
            return await self._http.send(request, stream=stream)
        except httpx.TransportError as error:
            reason = str(error) or type(error).__name__
            raise RemoteUnavailable(f"ServiceNow cannot be reached: {reason}") from error

    async def send(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str | int] | None = None,
        json: object = None,
        content: bytes | None = None,
        headers: Mapping[str, str] | None = None,
        stream: bool = False,
    ) -> httpx.Response:
        for attempt in (1, 2):
            new_token = False
            if self._config.password is not None:
                login = f"{self._config.username}:{self._config.password.get_secret_value()}"
                authorization = "Basic " + base64.b64encode(login.encode()).decode()
            else:
                if not self._token or time.monotonic() > self._token_ends:
                    await self._post_for_token()
                    new_token = True
                authorization = f"Bearer {self._token}"
            request = self._http.build_request(
                method,
                f"{self._config.instance_url}/api/now/{path}",
                params=params,
                json=json,
                content=content,
                headers={
                    "accept": "application/json",
                    **(headers or {}),
                    "authorization": authorization,
                },
            )
            response = await self._exchange(request, stream=stream)
            if response.status_code < 300:
                return response
            if stream:
                try:
                    await response.aread()
                except httpx.TransportError as error:
                    raise RemoteUnavailable("The answer of ServiceNow was cut off") from error
                finally:
                    await response.aclose()
            if response.status_code == 401 and self._token and not new_token and attempt == 1:
                # The token was revoked or ended early. Nothing has happened, so ask again.
                self._token = ""
                continue
            _raise_for_status(response)
        raise AssertionError("unreachable")

    async def result(self, method: str, path: str, **options: Any) -> tuple[Any, httpx.Response]:
        response = await self.send(method, path, **options)
        body = _json(response)
        if not isinstance(body, dict) or "result" not in body:
            # Developer instances that are asleep answer every request with a web page.
            raise RemoteUnavailable("ServiceNow did not answer with data. Is the instance awake?")
        if body.get("error"):
            # A query that was cancelled can still come with the rows that were found until then.
            raise RemoteUnavailable(f"ServiceNow could not finish: {_detail(response)[:500]}")
        return body["result"], response

    async def page(
        self, path: str, query: str, fields: str, *, limit: int, offset: int = 0
    ) -> Page:
        params: dict[str, str | int] = {
            "sysparm_query": query,
            "sysparm_limit": limit,
            "sysparm_offset": offset,
            "sysparm_exclude_reference_link": "true",
        }
        if fields:  # The attachment API always returns all.
            params["sysparm_fields"] = fields
        rows, response = await self.result("GET", path, params=params)
        if not isinstance(rows, list):
            raise RemoteUnavailable("ServiceNow did not answer with a list")
        total = response.headers.get("x-total-count", "")
        count = int(total) if total.isascii() and total.isdecimal() else 0
        # Rows that the account must not see are taken out of a page after it was cut, so that a
        # short or empty page does not mean that it is the last.
        more = (
            'rel="next"' in response.headers.get("link", "")
            or count > offset + limit
            or len(rows) >= limit
        )
        return Page([_plain(row) for row in rows], more, hidden=not rows and count > 0)

    async def all_rows(self, path: str, query: str, fields: str) -> list[Row]:
        """`query` must put the rows into an order that does not change."""
        rows: list[Row] = []
        for number in range(_MAX_PAGES):
            page = await self.page(path, query, fields, limit=1000, offset=number * 1000)
            rows += page.rows
            if not page.more:
                if not rows and page.hidden:
                    raise RemoteRejected(
                        f"The integration user is not allowed to read {path.removeprefix('table/')}"
                    )
                return rows
        raise RemoteRejected(f"{path} has too many rows")
