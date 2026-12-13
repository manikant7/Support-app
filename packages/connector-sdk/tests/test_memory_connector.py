from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr

from supportapp_connectors import AuthenticationFailed, RemoteRejected
from supportapp_connectors.memory import MemoryConfig, MemoryConnector
from supportapp_connectors.testing import ConnectorContract, FakeRemote, MemoryFakeRemote


class TestMemoryConnector(ConnectorContract):
    @pytest.fixture
    def remote(self) -> FakeRemote:
        return MemoryFakeRemote()


class TestMinimalMemoryConnector(ConnectorContract):
    @pytest.fixture
    def remote(self) -> FakeRemote:
        return MemoryFakeRemote(minimal=True)


class TestInFile(ConnectorContract):
    @pytest.fixture
    def remote(self, tmp_path: Path) -> FakeRemote:
        return MemoryFakeRemote(tmp_path / "remote.json")

    @pytest.mark.skip("needs too long with a file")
    async def test_changes_are_found_page_by_page(self) -> None:  # type: ignore[override]
        pass


async def test_demo_connections_to_one_site_share_its_tickets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(MemoryConnector, "folder", tmp_path)
    http = httpx.AsyncClient()
    first, second = (MemoryConnector(MemoryConfig(site="a"), http) for _ in range(2))
    created = await first.create_ticket("desk", {"summary": "New"}, "support-app-1")
    assert (await second.fetch_ticket(created.id)).fields["summary"] == "New"
    assert (await MemoryConnector(MemoryConfig(site="b"), http).fetch_ticket("t-1")).id == "t-1"


async def test_it_must_be_turned_on() -> None:
    with pytest.raises(RemoteRejected):
        MemoryConnector(MemoryConfig(), httpx.AsyncClient())


async def test_a_wrong_token(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(MemoryConnector, "folder", tmp_path)
    connector = MemoryConnector(MemoryConfig(token=SecretStr("wrong")), httpx.AsyncClient())
    with pytest.raises(AuthenticationFailed):
        await connector.test_connection()
