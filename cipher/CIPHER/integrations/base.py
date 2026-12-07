"""Base connector architecture, status tracking, and registry for CIPHER integrations."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Dict, Optional

from database.models import IntegrationStatusRecord
from database.storage import SQLiteStorage
from security.credentials import CredentialStore
from security.permissions import PermissionManager


class ConnectorState(str, Enum):
    DISCONNECTED = "disconnected"
    CONNECTING = "connecting"
    CONNECTED = "connected"
    ERROR = "error"
    NOT_IMPLEMENTED = "not_implemented"


@dataclass
class ConnectorStatus:
    name: str
    display_name: str
    enabled: bool = False
    state: ConnectorState = ConnectorState.DISCONNECTED
    connected: bool = False
    write_enabled: bool = False
    account_label: str = ""
    scopes: list[str] = field(default_factory=list)
    message: str = "Not connected"
    last_verified_at: str = ""


class BaseConnector(ABC):
    """Abstract base class for all CIPHER external service connectors.

    Status becomes `connected=True` ONLY after a verified authenticated API call succeeds.
    """

    name: str = ""
    display_name: str = ""

    def __init__(
        self,
        credentials: CredentialStore,
        storage: SQLiteStorage,
        permissions: PermissionManager,
    ) -> None:
        self._credentials = credentials
        self._storage = storage
        self._permissions = permissions
        self._enabled = False
        self._write_enabled = False
        self._connected = False
        self._state = ConnectorState.DISCONNECTED
        self._account_label = ""
        self._message = "Not connected"
        self._last_verified_at = ""
        self._load_persisted_metadata()

    def _load_persisted_metadata(self) -> None:
        rec = self._storage.get_integration_status(self.name)
        if rec is None:
            return
        self._enabled = rec.enabled
        # Never assume connected on startup without a verified API call; require verification or keep false until verified.
        self._connected = False
        self._state = ConnectorState.DISCONNECTED
        self._message = rec.status_message or ("Enabled (verification required)" if rec.enabled else "Not connected")
        self._last_verified_at = rec.last_verified_at

    def _persist_status(self) -> None:
        self._storage.set_integration_status(
            IntegrationStatusRecord(
                connector_name=self.name,
                enabled=self._enabled,
                connected=self._connected,
                status_message=self._message,
                last_verified_at=self._last_verified_at,
            )
        )

    def _mark_verified(self, account_label: str = "", message: str = "Connected") -> ConnectorStatus:
        self._connected = True
        self._state = ConnectorState.CONNECTED
        self._account_label = account_label
        self._message = message
        self._last_verified_at = datetime.now(timezone.utc).isoformat()
        self._permissions.set_connector_scopes(self.name, set(self.active_scopes()))
        self._persist_status()
        return self.get_status()

    def _mark_error(self, error_message: str) -> ConnectorStatus:
        self._connected = False
        self._state = ConnectorState.ERROR
        self._message = error_message
        self._permissions.set_connector_scopes(self.name, set())
        self._persist_status()
        return self.get_status()

    def _mark_disconnected(self, message: str = "Disconnected") -> ConnectorStatus:
        self._connected = False
        self._state = ConnectorState.DISCONNECTED
        self._account_label = ""
        self._message = message
        self._permissions.set_connector_scopes(self.name, set())
        self._persist_status()
        return self.get_status()

    @property
    def is_enabled(self) -> bool:
        return self._enabled

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def write_enabled(self) -> bool:
        return self._write_enabled

    def set_enabled(self, enabled: bool) -> None:
        self._enabled = enabled
        if not enabled and self._connected:
            self.disconnect()
        else:
            self._persist_status()

    def set_write_enabled(self, write_enabled: bool) -> None:
        self._write_enabled = write_enabled
        self._permissions.set_connector_scopes(self.name, set(self.active_scopes()) if self._connected else set())

    def get_status(self) -> ConnectorStatus:
        return ConnectorStatus(
            name=self.name,
            display_name=self.display_name,
            enabled=self._enabled,
            state=self._state,
            connected=self._connected,
            write_enabled=self._write_enabled,
            account_label=self._account_label,
            scopes=self.active_scopes(),
            message=self._message,
            last_verified_at=self._last_verified_at,
        )

    @abstractmethod
    def active_scopes(self) -> list[str]:
        """Return currently configured OAuth/API scopes for this connector."""

    @abstractmethod
    def connect(self) -> ConnectorStatus:
        """Authenticate (if needed) and verify connection via an authenticated API call."""

    @abstractmethod
    def verify_connection(self) -> ConnectorStatus:
        """Perform a real authenticated API call to confirm token validity."""

    @abstractmethod
    def disconnect(self) -> ConnectorStatus:
        """Disconnect locally without necessarily revoking upstream grant."""

    @abstractmethod
    def revoke(self) -> ConnectorStatus:
        """Revoke upstream OAuth/token grant where supported and purge stored credentials."""


class ConnectorRegistry:
    """Tracks implemented connectors and unimplemented future connector descriptors."""

    FUTURE_CONNECTORS = (
        ("notion", "Notion"),
        ("spotify", "Spotify"),
        ("outlook", "Outlook"),
        ("teams", "Microsoft Teams"),
        ("whatsapp", "WhatsApp"),
    )

    def __init__(self) -> None:
        self._connectors: Dict[str, BaseConnector] = {}

    def register(self, connector: BaseConnector) -> None:
        self._connectors[connector.name] = connector

    def get(self, name: str) -> Optional[BaseConnector]:
        return self._connectors.get(name)

    def list_implemented(self) -> list[BaseConnector]:
        return list(self._connectors.values())

    def list_all_statuses(self) -> list[ConnectorStatus]:
        statuses = [c.get_status() for c in self._connectors.values()]
        for key, label in self.FUTURE_CONNECTORS:
            statuses.append(
                ConnectorStatus(
                    name=key,
                    display_name=label,
                    enabled=False,
                    state=ConnectorState.NOT_IMPLEMENTED,
                    connected=False,
                    message="Not implemented",
                )
            )
        return statuses
