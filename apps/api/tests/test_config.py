import pytest
from pydantic import ValidationError

from supportapp.core.config import Settings


@pytest.mark.parametrize("scheme", ["postgresql", "postgres", "postgresql+psycopg"])
def test_database_url_schemes_are_normalised(scheme: str) -> None:
    settings = Settings(database_url=f"{scheme}://u:p%40ss@db/app", storage_url="memory:///")

    assert settings.database_url == "postgresql+psycopg://u:p%40ss@db/app"
    assert settings.libpq_url == "postgresql://u:p%40ss@db/app"


def test_other_databases_are_rejected() -> None:
    with pytest.raises(ValidationError, match="must be a PostgreSQL URL"):
        Settings(database_url="mysql://u:p@db/app", storage_url="memory:///")
