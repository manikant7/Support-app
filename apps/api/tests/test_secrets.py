import pytest
from fastapi import HTTPException
from pydantic import SecretStr, ValidationError

from supportapp.core.config import Settings, get_settings
from supportapp.core.secrets import SecretUnreadableError, decrypt, encrypt

OLD, NEW = "o" * 32, "n" * 32


def use(monkeypatch: pytest.MonkeyPatch, keys: str) -> None:
    monkeypatch.setattr(get_settings(), "secret_key", SecretStr(keys))


def test_keys_can_be_replaced(monkeypatch: pytest.MonkeyPatch) -> None:
    use(monkeypatch, OLD)
    token = encrypt("pässword")
    assert "ssword" not in token
    use(monkeypatch, f"{NEW}, {OLD}")
    assert decrypt(token) == "pässword"
    newer = encrypt("x")
    use(monkeypatch, NEW)
    assert decrypt(newer) == "x"
    with pytest.raises(SecretUnreadableError):
        decrypt(token)


def test_without_a_key_nothing_is_stored(monkeypatch: pytest.MonkeyPatch) -> None:
    use(monkeypatch, "")
    with pytest.raises(HTTPException, match="SUPPORTAPP_SECRET_KEY"):
        encrypt("x")
    with pytest.raises(SecretUnreadableError):
        decrypt("x")


def test_keys_must_be_long() -> None:
    settings = {"database_url": "postgresql://x", "storage_url": "memory:///"}
    with pytest.raises(ValidationError, match="32 characters"):
        Settings(secret_key=SecretStr(f"{NEW},short"), **settings)  # type: ignore[arg-type]
