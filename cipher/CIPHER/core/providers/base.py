"""Provider-neutral interface used by CIPHER's conversational agent."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import threading
from typing import Any, Callable, Mapping, Sequence


@dataclass
class ProviderToolCall:
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)


@dataclass
class ProviderResponse:
    text: str = ""
    tool_calls: list[ProviderToolCall] = field(default_factory=list)


class AIProvider(ABC):
    """Common client and generation contract for chat providers."""

    @abstractmethod
    def create_client(self, api_key: str, timeout_sec: int) -> Any:
        """Create a provider client without exposing credentials."""

    @abstractmethod
    def generate_response(
        self,
        client: Any,
        model: str,
        messages: Sequence[Mapping[str, Any]],
        system_instruction: str,
        temperature: float,
        tools: Sequence[Mapping[str, Any]],
        cancel_event: threading.Event,
        on_token: Callable[[str], None],
    ) -> ProviderResponse:
        """Generate one response, reporting text deltas and any tool calls."""
