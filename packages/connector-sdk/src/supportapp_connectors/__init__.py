"""The interface between support-app and the systems it exchanges tickets with.

A connector only translates. It holds no state, stores nothing and decides nothing about
merging, retries or permissions: the sync engine does. To add one, subclass `Connector` in a
package of your own and register it:

    [project.entry-points."supportapp.connectors"]
    my-system = "my_package:MyConnector"

`supportapp_connectors.testing` has tests that every connector must pass.
"""

from supportapp_connectors.base import (
    Capabilities,
    Changed,
    ChangePage,
    Connector,
    ConnectorConfig,
    WebhookEvent,
)
from supportapp_connectors.errors import (
    AuthenticationFailed,
    ConnectorError,
    InvalidWebhook,
    RateLimited,
    RemoteNotFound,
    RemoteRejected,
    RemoteUnavailable,
    raise_for_remote,
)
from supportapp_connectors.model import (
    Account,
    Choice,
    FieldKind,
    FieldPurpose,
    FieldValue,
    RemoteAttachment,
    RemoteComment,
    RemoteField,
    RemotePerson,
    RemoteTicket,
    Scope,
)

__all__ = [
    "Account",
    "AuthenticationFailed",
    "Capabilities",
    "ChangePage",
    "Changed",
    "Choice",
    "Connector",
    "ConnectorConfig",
    "ConnectorError",
    "FieldKind",
    "FieldPurpose",
    "FieldValue",
    "InvalidWebhook",
    "RateLimited",
    "RemoteAttachment",
    "RemoteComment",
    "RemoteField",
    "RemoteNotFound",
    "RemotePerson",
    "RemoteRejected",
    "RemoteTicket",
    "RemoteUnavailable",
    "Scope",
    "WebhookEvent",
    "raise_for_remote",
]
