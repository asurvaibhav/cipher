"""Connector extensibility helpers for dynamically registering official-API connectors."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, Optional

from core.tool_registry import ToolRegistry
from database.storage import SQLiteStorage
from integrations.base import BaseConnector, ConnectorRegistry, ConnectorState, ConnectorStatus
from security.credentials import CredentialStore
from security.permissions import PermissionManager


@dataclass
class ConnectorPluginContext:
    credentials: CredentialStore
    storage: SQLiteStorage
    permissions: PermissionManager
    tools: ToolRegistry


ConnectorFactory = Callable[[ConnectorPluginContext], BaseConnector]
ToolRegistrar = Callable[[ToolRegistry, BaseConnector], None]


@dataclass
class ConnectorDescriptor:
    name: str
    display_name: str
    auth_type: str  # e.g. "oauth2_pkce", "oauth2_device_or_pat"
    implemented: bool = False
    factory: Optional[ConnectorFactory] = None
    register_tools: Optional[ToolRegistrar] = None


class ExtensibleConnectorManager:
    """Allows registering future official-API connectors without modifying UI/orchestrator core."""

    def __init__(self, registry: ConnectorRegistry) -> None:
        self._registry = registry
        self._descriptors: Dict[str, ConnectorDescriptor] = {
            "notion": ConnectorDescriptor("notion", "Notion", "oauth2_pkce", implemented=False),
            "spotify": ConnectorDescriptor("spotify", "Spotify", "oauth2_pkce", implemented=False),
            "outlook": ConnectorDescriptor("outlook", "Outlook", "oauth2_pkce", implemented=False),
            "teams": ConnectorDescriptor("teams", "Microsoft Teams", "oauth2_pkce", implemented=False),
            "whatsapp": ConnectorDescriptor("whatsapp", "WhatsApp", "official_cloud_api", implemented=False),
        }

    def register_descriptor(
        self,
        descriptor: ConnectorDescriptor,
        context: Optional[ConnectorPluginContext] = None,
    ) -> Optional[BaseConnector]:
        self._descriptors[descriptor.name] = descriptor
        if descriptor.implemented and descriptor.factory is not None and context is not None:
            connector = descriptor.factory(context)
            self._registry.register(connector)
            if descriptor.register_tools is not None:
                descriptor.register_tools(context.tools, connector)
            return connector
        return None

    def list_descriptors(self) -> list[ConnectorDescriptor]:
        return list(self._descriptors.values())

    def list_statuses_with_extensions(self) -> list[ConnectorStatus]:
        statuses: list[ConnectorStatus] = []
        seen: set[str] = set()
        for conn in self._registry.list_implemented():
            statuses.append(conn.get_status())
            seen.add(conn.name)
        for name, desc in self._descriptors.items():
            if name in seen:
                continue
            statuses.append(
                ConnectorStatus(
                    name=desc.name,
                    display_name=desc.display_name,
                    enabled=False,
                    state=ConnectorState.NOT_IMPLEMENTED,
                    connected=False,
                    message="Not implemented",
                )
            )
        return statuses
