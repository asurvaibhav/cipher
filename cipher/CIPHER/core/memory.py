"""High-level memory manager wrapping SQLiteStorage with secret-safety checks and relevance retrieval."""

from __future__ import annotations

import json
import re
from typing import Any, Optional
import uuid

from database.models import PreferenceRecord, StoredMessage, TaskRecord
from database.storage import SQLiteStorage, utc_now_iso
from security.credentials import looks_like_secret
from security.logging_filter import redact_secrets

_STOP_WORDS = frozenset(
    {"the", "and", "for", "with", "that", "this", "what", "when", "where", "how", "are", "you", "can", "from"}
)
_WORD_RE = re.compile(r"[A-Za-z0-9_]{3,}")


class MemoryManager:
    """Manages CIPHER persistent preferences, task history, relevance recall, and retention."""

    def __init__(self, storage: SQLiteStorage) -> None:
        self.storage = storage

    def save_preference(self, key: str, value: str) -> PreferenceRecord:
        cleaned_key = key.strip()
        cleaned_val = value.strip()
        if not cleaned_key:
            raise ValueError("Preference key cannot be empty.")
        if len(cleaned_key) > 80 or len(cleaned_val) > 1000:
            raise ValueError("Preference key/value exceeds maximum allowed length.")
        if looks_like_secret(cleaned_val) or looks_like_secret(cleaned_key):
            raise ValueError("Refusing to store secret-like values in memory preferences.")
        return self.storage.set_preference(cleaned_key, cleaned_val)

    def get_preference(self, key: str) -> Optional[str]:
        rec = self.storage.get_preference(key.strip())
        return rec.value if rec else None

    def list_preferences(self) -> list[PreferenceRecord]:
        return self.storage.list_preferences()

    def delete_preference(self, key: str) -> bool:
        return self.storage.delete_preference(key.strip())

    def record_task(
        self,
        conversation_id: str,
        prompt_summary: str,
        status: str,
        steps_count: int,
        tools_used: list[str],
        result_summary: str,
        created_at: Optional[str] = None,
    ) -> TaskRecord:
        now = utc_now_iso()
        record = TaskRecord(
            task_id=uuid.uuid4().hex,
            conversation_id=conversation_id,
            prompt_summary=redact_secrets(prompt_summary)[:400],
            status=status,
            steps_count=steps_count,
            tools_used_json=json.dumps(tools_used),
            result_summary=redact_secrets(result_summary)[:600],
            created_at=created_at or now,
            completed_at=now,
        )
        self.storage.add_task(record)
        return record

    def list_recent_tasks(self, limit: int = 20) -> list[TaskRecord]:
        return self.storage.list_tasks(limit=limit)

    def delete_task(self, task_id: str) -> bool:
        return self.storage.delete_task(task_id)

    def search_messages(self, query: str, limit: int = 15) -> list[StoredMessage]:
        if not query.strip():
            return []
        return self.storage.search_messages(query=query, limit=limit)

    def get_relevant_context(self, query: str, max_items: int = 5) -> dict[str, Any]:
        """Rank relevant preferences and historical messages by keyword overlap."""
        tokens = {t.lower() for t in _WORD_RE.findall(query or "") if t.lower() not in _STOP_WORDS}
        prefs = [
            {"key": p.key, "value": p.value}
            for p in self.storage.list_preferences()
            if not tokens or any(tok in p.key.lower() or tok in p.value.lower() for tok in tokens)
        ]

        scored_msgs: list[tuple[int, StoredMessage]] = []
        if tokens:
            for msg in self.storage.list_recent_messages_all(limit=250):
                low = msg.content.lower()
                score = sum(1 for tok in tokens if tok in low)
                if score > 0:
                    scored_msgs.append((score, msg))
            scored_msgs.sort(key=lambda pair: (pair[0], pair[1].created_at), reverse=True)

        top_messages = [
            {"role": m.role, "content": m.content[:350], "created_at": m.created_at}
            for _score, m in scored_msgs[:max(1, max_items)]
        ]
        return {"preferences": prefs[:max_items], "relevant_messages": top_messages}

    def get_stats(self) -> dict[str, int]:
        return self.storage.get_memory_stats()

    def export_safe_snapshot(self) -> dict[str, Any]:
        return {
            "stats": self.get_stats(),
            "preferences": [
                {"key": p.key, "value": redact_secrets(p.value), "updated_at": p.updated_at}
                for p in self.list_preferences()
            ],
            "recent_tasks": [
                {
                    "task_id": t.task_id,
                    "prompt_summary": redact_secrets(t.prompt_summary),
                    "status": t.status,
                    "steps_count": t.steps_count,
                    "result_summary": redact_secrets(t.result_summary),
                    "completed_at": t.completed_at,
                }
                for t in self.list_recent_tasks(limit=25)
            ],
        }

    def set_task_context(self, key: str, value: str) -> None:
        if looks_like_secret(value):
            raise ValueError("Refusing to store secret-like data in task_context.")
        self.storage.set_task_context(key.strip(), value)

    def get_task_context(self, key: str) -> Optional[str]:
        rec = self.storage.get_task_context(key.strip())
        return rec.context_value if rec else None

    def prune_expired(self, retention_days: int) -> dict[str, int]:
        return self.storage.prune_expired(retention_days)

    def clear_all_history(self) -> None:
        self.storage.clear_all_history()
