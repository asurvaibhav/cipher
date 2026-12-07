"""Pure-Python graceful shutdown coordinator."""

from __future__ import annotations

import logging
import threading
from typing import Callable, List, Tuple

logger = logging.getLogger("cipher.lifecycle")


class LifecycleManager:
    """Runs registered shutdown hooks once, idempotently, in registration order."""

    def __init__(self) -> None:
        self._hooks: List[Tuple[str, Callable[[], None]]] = []
        self._shutting_down = False
        self._lock = threading.Lock()

    @property
    def is_shutting_down(self) -> bool:
        return self._shutting_down

    def register(self, name: str, hook: Callable[[], None]) -> None:
        self._hooks.append((name, hook))

    def shutdown(self) -> list[str]:
        """Execute all cleanup hooks idempotently; returns list of executed hook names."""
        with self._lock:
            if self._shutting_down:
                return []
            self._shutting_down = True

        executed: list[str] = []
        for name, hook in self._hooks:
            try:
                hook()
                executed.append(name)
            except Exception as exc:
                logger.warning("Lifecycle hook '%s' failed during shutdown: %s", name, exc)
        return executed
