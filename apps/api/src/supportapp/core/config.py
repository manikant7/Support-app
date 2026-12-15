from functools import lru_cache
from typing import Literal
from urllib.parse import urlsplit

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_DRIVER_SCHEME = "postgresql+psycopg://"
_PLAIN_SCHEMES = ("postgresql://", "postgres://")


class Settings(BaseSettings):
    """All configuration comes from SUPPORTAPP_* environment variables."""

    model_config = SettingsConfigDict(env_prefix="SUPPORTAPP_")

    database_url: str
    """Accepts postgresql:// or postgres://. Special characters in the password must be
    percent-encoded."""

    storage_url: str
    """s3://bucket, gs://bucket or az://container. Credentials and endpoint use the
    cloud's own variables (AWS_*, GOOGLE_*, AZURE_*) or workload identity."""

    public_url: str = "http://localhost:8080"
    """The address people open in their browser. Used in links and for sign-in."""

    max_attachment_mb: int = 25
    """The web server's own limit (nginx: 50 MB) must be higher."""

    oidc_issuer: str = ""
    """Enables single sign-on. Must match the provider's issuer exactly."""
    oidc_client_id: str = ""
    oidc_client_secret: str = ""
    oidc_name: str = "single sign-on"
    """Shown on the sign-in button."""
    oidc_default_role: Literal["none", "customer", "agent"] = "none"
    """Role for people who sign in without an account. "none" refuses them."""
    oidc_trust_email: bool = False
    """Accept email addresses the provider does not mark as verified. Only safe when
    every account in the directory is managed by your organisation."""

    secret_key: SecretStr = SecretStr("")
    """Encrypts stored credentials for mail servers and other systems. At least 32 characters. To
    replace it, put the new key before the old one, separated by a comma."""
    allow_private_addresses: bool = True
    """Whether webhooks and connectors may contact private networks. Link-local addresses, such as a
    cloud's metadata service, are never contacted."""

    demo_connector: str = ""
    """A folder, which API and workers must share. If set, people can connect to a pretended remote
    system whose tickets are kept there. Only for demonstrations and browser tests."""

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["json", "console"] = "json"
    db_pool_size: int = 5
    worker_concurrency: int = 10

    @field_validator("database_url")
    @classmethod
    def _use_psycopg_driver(cls, value: str) -> str:
        for scheme in _PLAIN_SCHEMES:
            if value.startswith(scheme):
                return _DRIVER_SCHEME + value.removeprefix(scheme)
        if not value.startswith(_DRIVER_SCHEME):
            raise ValueError("must be a PostgreSQL URL")
        return value

    @field_validator("secret_key")
    @classmethod
    def _long_keys(cls, value: SecretStr) -> SecretStr:
        keys = value.get_secret_value()
        if keys and any(len(key.strip()) < 32 for key in keys.split(",")):
            raise ValueError("must have at least 32 characters")
        return value

    @field_validator("public_url")
    @classmethod
    def _plain_origin(cls, value: str) -> str:
        parts = urlsplit(value)
        if parts.scheme not in ("http", "https") or not parts.netloc or parts.path.strip("/"):
            raise ValueError("must look like https://support.example.com, without a path")
        return f"{parts.scheme}://{parts.netloc}"

    @property
    def secure_cookies(self) -> bool:
        return self.public_url.startswith("https://")

    @property
    def libpq_url(self) -> str:
        """The URL without SQLAlchemy's driver suffix, for direct psycopg connections."""
        return "postgresql://" + self.database_url.removeprefix(_DRIVER_SCHEME)


@lru_cache
def get_settings() -> Settings:
    return Settings()
