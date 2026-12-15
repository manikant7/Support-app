"""HTTP requests to addresses that administrators enter.

Such a request starts inside your network, so it must not reach what only this server can: above all
the metadata service of a cloud, which hands out credentials.
"""

import asyncio
import ipaddress
import socket
from urllib.request import (  # type: ignore[attr-defined]
    getproxies_environment,
    proxy_bypass_environment,
)

import httpx

from supportapp.core.config import get_settings

TIMEOUT = httpx.Timeout(30, connect=10)
_METADATA = {ipaddress.ip_address("fd00:ec2::254"), ipaddress.ip_address("100.100.100.200")}


class BlockedAddressError(httpx.ConnectError):
    """The address must not be contacted from here."""


def is_allowed(address: str) -> bool:
    ip = ipaddress.ip_address(address.split("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        # The same address in other clothes: ::ffff:a.b.c.d, 64:ff9b::a.b.c.d and 2002:a.b.c.d::
        hidden = ip.ipv4_mapped or ip.sixtofour
        if hidden is None and ip in ipaddress.ip_network("64:ff9b::/96"):
            hidden = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        if hidden is not None:
            ip = hidden
    if ip.is_link_local or ip.is_multicast or ip.is_unspecified or ip in _METADATA:
        return False
    return get_settings().allow_private_addresses or ip.is_global


class _CheckedTransport(httpx.AsyncBaseTransport):
    """Connects to exactly the address that was checked, so that a second DNS answer cannot lead
    elsewhere. Uses the proxy from the environment if there is one, which then decides itself what
    can be reached."""

    def __init__(self) -> None:
        # One for each host, because connections are reused by address, and several hosts with
        # different certificates can share one.
        self._transports: dict[tuple[str, str | None], httpx.AsyncHTTPTransport] = {}

    def _transport(self, host: str, proxy: str | None = None) -> httpx.AsyncHTTPTransport:
        if (host, proxy) not in self._transports:
            self._transports[host, proxy] = httpx.AsyncHTTPTransport(proxy=proxy)
        return self._transports[host, proxy]

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        url, host = request.url, request.url.host
        proxies = getproxies_environment()
        proxy = proxies.get(url.scheme) or proxies.get("all")
        if proxy and not proxy_bypass_environment(host, proxies):
            return await self._transport(host, proxy).handle_async_request(request)
        try:
            found = await asyncio.get_running_loop().getaddrinfo(
                host, url.port or url.scheme, type=socket.SOCK_STREAM
            )
        except OSError as error:
            raise httpx.ConnectError(f"{host} cannot be found", request=request) from error
        addresses = list(dict.fromkeys(str(info[4][0]) for info in found))
        if not addresses or not all(is_allowed(address) for address in addresses):
            raise BlockedAddressError(f"{host} is not an allowed address", request=request)

        # The Host header is already set. Certificates are still checked against the name.
        request.extensions = {**request.extensions, "sni_hostname": host}
        try:
            for address in addresses:
                request.url = url.copy_with(host=address)
                try:
                    return await self._transport(host).handle_async_request(request)
                except httpx.ConnectError, httpx.ConnectTimeout:
                    if address == addresses[-1]:
                        raise
        finally:
            request.url = url
        raise AssertionError("unreachable")

    async def aclose(self) -> None:
        for transport in self._transports.values():
            await transport.aclose()


def outbound_client() -> httpx.AsyncClient:
    """Follows no redirects."""
    return httpx.AsyncClient(timeout=TIMEOUT, transport=_CheckedTransport())
