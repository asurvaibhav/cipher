"""Append-only structured audit logger for CIPHER actions and permission decisions."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
import json
import threading
from pathlib import Path
from typing import Any, Dict, Optional

from security.logging_filter import redact_secrets


@dataclass
class AuditEntry:
    timestamp: str
    action: str
    category: str
    scope: str
    decision: str  # ALLOWED, DENIED, APPROVED, REJECTED, BLOCKED_PAUSED, BLOCKED_RESTRICTED, EMERGENCY_STOP
    detail: str
    target: str = ""

    def to_json_line(self) -> str:
        payload = asdict(self)
        payload["detail"] = redact_secrets(payload["detail"])
        payload["target"] = redact_secrets(payload["target"])
        return json.dumps(payload, ensure_ascii=False)


class AuditLogger:
    """Thread-safe JSONL audit logger with query support for the Settings viewer."""

    def __init__(self, log_path: Path) -> None:
        self.log_path = Path(log_path)
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def record(
        self,
        action: str,
        category: str,
        scope: str,
        decision: str,
        detail: str = "",
        target: str = "",
    ) -> AuditEntry:
        entry = AuditEntry(
            timestamp=datetime.now(timezone.utc).isoformat(),
            action=action,
            category=category,
            scope=scope,
            decision=decision,
            detail=redact_secrets(detail)[:500],
            target=redact_secrets(target)[:300],
        )
        line = entry.to_json_line()
        with self._lock:
            with open(self.log_path, "a", encoding="utf-8") as fp:
                fp.write(line + "\n")
        return entry

    def read_recent(self, limit: int = 100) -> list[Dict[str, Any]]:
        with self._lock:
            if not self.log_path.exists():
                return []
            try:
                lines = self.log_path.read_text(encoding="utf-8").splitlines()
            except OSError:
                return []

        results: list[Dict[str, Any]] = []
        for raw in reversed(lines[-max(1, limit):]):
            raw = raw.strip()
            if not raw:
                continue
            try:
                results.append(json.loads(raw))
            except json.JSONDecodeError:
                continue
        return results

    def clear(self) -> None:
        with self._lock:
            if self.log_path.exists():
                self.log_path.write_text("", encoding="utf-8")
