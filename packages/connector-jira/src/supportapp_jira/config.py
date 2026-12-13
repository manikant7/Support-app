import re
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator

from supportapp_connectors import ConnectorConfig


class JiraConfig(ConnectorConfig):
    site_url: str = Field(
        title="Address of the site",
        description="Such as https://example.atlassian.net",
        max_length=300,
    )
    email: str = Field(
        title="Email address of the account",
        description="The account that reads and writes in Jira. Use one that nobody else uses.",
        min_length=3,
        max_length=254,
    )
    api_token: SecretStr = Field(
        title="API token",
        description="Created for that account. It expires after a year at the latest.",
        min_length=1,
    )
    cloud_id: str = Field(
        default="",
        title="Cloud ID",
        description="Only for API tokens with scopes and for service accounts. To find it, open "
        "the address of your site followed by /_edge/tenant_info.",
    )
    webhook_secret: SecretStr = Field(
        default=SecretStr(""),
        title="Secret of the webhook",
        description="The same as in Jira. Without it, webhooks are refused, and changes are only "
        "found by asking regularly.",
    )
    ticket_type: str = Field(
        default="",
        title="Type of new work items",
        description="Such as Task. Used if the type is not mapped. If it is empty, the first type "
        "that Jira offers is used.",
    )
    share_comments: bool = Field(
        default=False,
        title="Show comments from projects without customers",
        description="Only Jira Service Management knows internal comments. If this is on, "
        "customers here can read every comment from other projects that is not restricted to a "
        "role or group. If it is off, only staff can.",
    )
    internal_role: str = Field(
        default="",
        title="Role that may read internal notes",
        description="For projects outside Jira Service Management. Internal notes are sent there "
        "restricted to this project role, such as Administrators. If it is empty, they are not "
        "sent there.",
    )

    @field_validator("site_url")
    @classmethod
    def _only_the_site(cls, value: str) -> str:
        """People copy the address of any page."""
        value = value.strip()
        parts = urlsplit(value if "://" in value else f"https://{value}")
        if parts.scheme != "https" or not parts.hostname or "@" in parts.netloc:
            raise ValueError("Enter an address that starts with https://")
        return f"https://{parts.netloc.lower()}"

    @field_validator("email", "ticket_type", "internal_role")
    @classmethod
    def _without_spaces(cls, value: str) -> str:
        return value.strip()

    @field_validator("cloud_id")
    @classmethod
    def _only_an_id(cls, value: str) -> str:
        value = value.strip()
        if value and not re.fullmatch(r"[0-9A-Za-z-]{8,64}", value):
            raise ValueError("A cloud ID has only letters, digits and hyphens")
        return value
