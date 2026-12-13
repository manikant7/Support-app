"""Translates between support-app and ServiceNow."""

from supportapp_servicenow.config import ServiceNowConfig
from supportapp_servicenow.connector import ServiceNowConnector

__all__ = ["ServiceNowConfig", "ServiceNowConnector"]
