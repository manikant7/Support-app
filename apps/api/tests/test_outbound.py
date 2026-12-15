import asyncio
import socket

import httpx
import pytest

from supportapp.core.config import get_settings
from supportapp.core.outbound import BlockedAddressError, is_allowed, outbound_client


@pytest.mark.parametrize(
    "address",
    [
        "169.254.169.254",
        "::ffff:169.254.169.254",
        "64:ff9b::a9fe:a9fe",
        "2002:a9fe:a9fe::",
        "fe80::1%eth0",
        "fd00:ec2::254",
        "100.100.100.200",
        "0.0.0.0",  # noqa: S104
        "224.0.0.1",
    ],
)
def test_the_metadata_service_is_never_contacted(address: str) -> None:
    assert not is_allowed(address)


def test_private_networks_are_a_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    assert is_allowed("10.1.2.3")
    assert is_allowed("8.8.8.8")
    monkeypatch.setattr(get_settings(), "allow_private_addresses", False)
    for address in ("10.1.2.3", "127.0.0.1", "::1", "fd12::1", "::ffff:10.1.2.3"):
        assert not is_allowed(address)
    assert is_allowed("8.8.8.8")


async def test_requests_go_to_the_address_that_was_checked(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[str] = []

    async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        seen.append((await reader.readuntil(b"\r\n\r\n")).decode())
        writer.write(b"HTTP/1.1 302 Found\r\nLocation: http://169.254.169.254/\r\n")
        writer.write(b"Content-Length: 0\r\nConnection: close\r\n\r\n")
        await writer.drain()
        writer.close()

    answers = ["127.0.0.1"]

    async def lookup(*_: object, **__: object) -> list[tuple[object, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0)) for ip in answers]

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    loop = asyncio.get_running_loop()
    async with server, outbound_client() as client:
        with monkeypatch.context() as patch:
            patch.setattr(loop, "getaddrinfo", lookup)
            response = await client.get(f"http://hooks.example:{port}/a")
            assert response.status_code == 302, "redirects are not followed"
            assert response.url == f"http://hooks.example:{port}/a"

            answers[:] = ["127.0.0.1", "169.254.169.254"]
            with pytest.raises(BlockedAddressError):
                await client.get(f"http://hooks.example:{port}/b")
    assert len(seen) == 1
    assert f"host: hooks.example:{port}" in seen[0].lower()


async def test_unknown_hosts_are_connection_errors() -> None:
    async with outbound_client() as client:
        with pytest.raises(httpx.ConnectError):
            await client.get("http://does-not-exist.invalid/")
