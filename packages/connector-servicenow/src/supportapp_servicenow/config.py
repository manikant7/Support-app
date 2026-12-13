"""What an administrator enters to connect ServiceNow."""

import base64
import binascii
import re
from typing import Self

import httpx
from pydantic import Field, SecretStr, field_validator, model_validator

from supportapp_connectors import ConnectorConfig

_CONDITION = re.compile(
    r"(?:OR)?(?P<field>[a-z][a-z0-9_]*)(?:\.[a-z0-9_]+)*"
    r"(?:ISEMPTY|ISNOTEMPTY|"
    r"(?:!=|>=|<=|=|>|<|NOT LIKE|LIKE|STARTSWITH|ENDSWITH|NOT IN|IN)[^\x00-\x1f]+)"
)


def filter_fields(query: str) -> list[str]:
    """The fields that a filter refers to. Raises ValueError if it contains more than conditions."""
    if not query:
        return []
    fields = []
    for number, part in enumerate(query.split("^")):
        condition = _CONDITION.fullmatch(part)
        if condition is None or (number == 0 and part.startswith("OR")):
            raise ValueError(f'"{part}" is not a condition that can be used here')
        fields.append(condition["field"])
    return fields


class ServiceNowConfig(ConnectorConfig):
    instance_url: str = Field(
        title="Address of the instance",
        description="For example https://example.service-now.com",
    )
    username: str = Field(
        title="User ID of the integration user",
        description="The account in ServiceNow that this connection works as. With OAuth, the one "
        'in the field "OAuth Application User". Its time zone must be GMT.',
        max_length=100,
        # It becomes part of queries, where these characters have a meaning.
        pattern=r"^[^\^,=<>!:\s][^\^,:\x00-\x1f]*$",
    )
    client_id: str | None = Field(
        None,
        title="OAuth client ID",
        description="From the application registry. Recommended. Leave empty to use a password.",
    )
    client_secret: SecretStr | None = Field(
        None,
        title="OAuth client secret",
        description="From the same entry of the application registry.",
    )
    password: SecretStr | None = Field(
        None,
        title="Password",
        description="Only without OAuth, such as for a developer instance.",
    )
    ticket_filter: str = Field(
        "",
        title="Only these tickets",
        description="Optional encoded query, such as assignment_group.name=Service Desk, for all "
        'linked tables. Use "Copy query" in a list in ServiceNow. Scripts are not allowed.',
        max_length=1000,
    )
    resolution_code: str | None = Field(
        None,
        title="Resolution code",
        description="Used if ServiceNow demands one to resolve or close a ticket. The value of the "
        "choice, not its label.",
        max_length=100,
    )
    resolution_notes: str | None = Field(
        None,
        title="Resolution notes",
        description="Used if ServiceNow demands them to resolve or close a ticket.",
        max_length=1000,
    )
    language: str = Field(
        "en",
        title="Language of choices",
        description="A language code for which the instance has labels, such as en or de.",
        pattern=r"^[A-Za-z]{2,3}([_-][A-Za-z]{2,4})?$",
    )
    webhook_secret: SecretStr | None = Field(
        None,
        title="Webhook secret",
        description="Only for the optional business rule, and the same there: at least 32 random "
        'bytes in Base64, such as the output of "openssl rand -base64 32".',
    )

    @field_validator(
        "client_id",
        "client_secret",
        "password",
        "resolution_code",
        "resolution_notes",
        "webhook_secret",
        mode="before",
    )
    @classmethod
    def _empty_is_none(cls, value: object) -> object:
        return None if value == "" else value

    @field_validator("instance_url")
    @classmethod
    def _only_the_address(cls, value: str) -> str:
        try:
            url = httpx.URL(value.strip())
        except httpx.InvalidURL as error:
            raise ValueError("This is not an address") from error
        if url.scheme != "https" or not url.host:
            raise ValueError("The address must start with https://")
        if url.userinfo or url.query or url.fragment or url.path != "/":
            raise ValueError("Enter only the address of the instance, without a path")
        return f"https://{url.netloc.decode()}"

    @field_validator("ticket_filter")
    @classmethod
    def _only_conditions(cls, value: str) -> str:
        value = value.strip().removesuffix("^EQ")
        if "javascript:" in value.lower():
            raise ValueError("Scripts are not allowed")
        filter_fields(value)
        return value

    @field_validator("webhook_secret")
    @classmethod
    def _long_enough(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            try:
                key = base64.b64decode(value.get_secret_value(), validate=True)
            except (binascii.Error, ValueError) as error:
                raise ValueError("The webhook secret must be Base64") from error
            if len(key) < 32:
                raise ValueError("The webhook secret must have at least 32 bytes")
        return value

    @model_validator(mode="after")
    def _one_way_to_sign_in(self) -> Self:
        if bool(self.client_id) != (self.client_secret is not None):
            raise ValueError("OAuth needs both the client ID and the client secret")
        if bool(self.client_id) == (self.password is not None):
            raise ValueError("Enter either the OAuth client or a password")
        return self
