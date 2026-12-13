import pytest

from supportapp_connectors.testing import ConnectorContract, FakeRemote
from supportapp_jira.testing import CLOUD_ID, FakeJira


class TestServiceProject(ConnectorContract):
    @pytest.fixture
    def remote(self) -> FakeRemote:
        return FakeJira("service_desk")


class TestSoftwareProject(ConnectorContract):
    @pytest.fixture
    def remote(self) -> FakeRemote:
        return FakeJira("software")


class TestTokenWithScopes(ConnectorContract):
    @pytest.fixture
    def remote(self) -> FakeRemote:
        remote = FakeJira(cloud_id=CLOUD_ID)
        remote.scoped_token = True
        return remote
