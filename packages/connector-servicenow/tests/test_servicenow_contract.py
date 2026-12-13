"""The tests that every connector must pass, with both ways to sign in."""

import pytest

from supportapp_connectors.testing import ConnectorContract
from supportapp_servicenow.testing import FakeServiceNow


class TestServiceNow(ConnectorContract):
    @pytest.fixture(params=[False, True], ids=["password", "oauth"])
    def remote(self, request: pytest.FixtureRequest) -> FakeServiceNow:
        return FakeServiceNow(oauth=request.param)
