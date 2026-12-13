"""Finds the installed connectors and opens them with a connection's configuration."""

import json
from collections.abc import AsyncGenerator, Mapping
from contextlib import asynccontextmanager
from functools import lru_cache
from importlib.metadata import entry_points
from pathlib import Path
from typing import Any

import httpx
import structlog
from pydantic import SecretStr

from supportapp.core.config import get_settings
from supportapp.core.outbound import outbound_client
from supportapp.core.secrets import SecretUnreadableError, decrypt, encrypt
from supportapp.modules.integrations.models import Connection
from supportapp_connectors import AuthenticationFailed, Connector, ConnectorConfig
from supportapp_connectors.memory import MemoryConnector

log = structlog.stdlib.get_logger(__name__)

GROUP = "supportapp.connectors"

type AnyConnector = Connector[Any]


@lru_cache
def available() -> dict[str, type[AnyConnector]]:
    """By name of the entry point. One that cannot be loaded must not stop the others."""
    found: dict[str, type[AnyConnector]] = {}
    for entry in entry_points(group=GROUP):
        try:
            connector = entry.load()
            if not issubclass(connector, Connector):
                raise TypeError(f"{connector} is not a connector")
        except Exception:
            log.exception("connector_cannot_be_loaded", connector=entry.name)
            continue
        found[entry.name] = connector
    if folder := get_settings().demo_connector:
        MemoryConnector.folder = Path(folder)
        found["demo"] = MemoryConnector
    return found


def build(kind: str, config: ConnectorConfig, http: httpx.AsyncClient) -> AnyConnector:
    return available()[kind](config, http)


def pack_config(config: ConnectorConfig) -> str:
    """Encrypted."""
    values = {
        name: value.get_secret_value() if isinstance(value, SecretStr) else value
        for name, value in config
    }
    return encrypt(json.dumps(values, default=str))


def unpack_config(connection: Connection) -> dict[str, Any]:
    """Includes secrets in plain text."""
    values: dict[str, Any] = json.loads(decrypt(connection.config))
    return values


def secret_fields(kind: type[AnyConnector]) -> set[str]:
    schema = kind.config_model.model_json_schema()
    properties: Mapping[str, Any] = schema.get("properties", {})

    def is_secret(field: Mapping[str, Any]) -> bool:
        if field.get("format") == "password" or field.get("writeOnly"):
            return True
        return any(is_secret(option) for option in field.get("anyOf", []))

    return {name for name, field in properties.items() if is_secret(field)}


@asynccontextmanager
async def open_connector(connection: Connection) -> AsyncGenerator[AnyConnector]:
    kind = available().get(connection.kind)
    if kind is None:
        raise AuthenticationFailed("this connector is not installed")
    try:
        config = kind.config_model.model_validate(unpack_config(connection))
    except SecretUnreadableError as error:
        raise AuthenticationFailed(f"the stored credentials cannot be read: {error}") from error
    except ValueError as error:  # After an update of the connector. Must not show the values.
        raise AuthenticationFailed("the stored settings no longer fit, enter them again") from error
    async with outbound_client() as http:
        yield build(connection.kind, config, http)
