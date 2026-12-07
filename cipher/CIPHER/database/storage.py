"""Thread-safe parameterized SQLite persistence for CIPHER memory and history.

Tokens, passwords, and API keys are never stored in SQLite.
"""

from __future__ import annotations

import logging
import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

from database.models import (
    IntegrationStatusRecord,
    PreferenceRecord,
    StoredConversation,
    StoredMessage,
    TaskContextRecord,
    TaskRecord,
)

logger = logging.getLogger("cipher.storage")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class SQLiteStorage:
    """Parameterized SQLite storage layer with clean connection lifecycle and corruption recovery."""

    SCHEMA_VERSION = 1

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.recovered_from_corruption = False
        self._conn = self._open_and_initialize()

    def _open_and_initialize(self) -> sqlite3.Connection:
        try:
            return self._connect_and_verify()
        except sqlite3.DatabaseError as exc:
            logger.error("SQLite database integrity/init error (%s); backing up corrupt DB and recreating.", exc)
            self._quarantine_corrupt_files()
            self.recovered_from_corruption = True
            return self._connect_and_verify()

    def _connect_and_verify(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            with self._lock:
                conn.execute("PRAGMA foreign_keys = ON;")
                try:
                    conn.execute("PRAGMA journal_mode = WAL;")
                except sqlite3.OperationalError:
                    conn.execute("PRAGMA journal_mode = DELETE;")
                integrity = conn.execute("PRAGMA quick_check;").fetchone()
                if not integrity or str(integrity[0]).lower() != "ok":
                    raise sqlite3.DatabaseError(f"SQLite quick_check failed: {integrity}")
                self._conn = conn
                self._init_schema()
            return conn
        except Exception:
            try:
                conn.close()
            except sqlite3.Error:
                pass
            raise

    def _quarantine_corrupt_files(self) -> None:
        suffix = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
        for path in (
            self.db_path,
            Path(f"{self.db_path}-wal"),
            Path(f"{self.db_path}-shm"),
        ):
            if path.exists():
                backup = path.with_name(f"{path.name}.corrupt.{suffix}.{os.getpid()}")
                try:
                    path.replace(backup)
                except OSError:
                    try:
                        path.unlink()
                    except OSError:
                        pass

    def _init_schema(self) -> None:
        self._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS schema_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS conversations (
                conversation_id TEXT PRIMARY KEY,
                title TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS messages (
                message_id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                model TEXT NOT NULL DEFAULT '',
                is_error INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY (conversation_id)
                    REFERENCES conversations(conversation_id)
                    ON DELETE CASCADE
            );

            CREATE INDEX IF NOT EXISTS idx_messages_conv_time
                ON messages(conversation_id, created_at);

            CREATE TABLE IF NOT EXISTS preferences (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS task_history (
                task_id TEXT PRIMARY KEY,
                conversation_id TEXT NOT NULL,
                prompt_summary TEXT NOT NULL,
                status TEXT NOT NULL,
                steps_count INTEGER NOT NULL DEFAULT 0,
                tools_used_json TEXT NOT NULL DEFAULT '[]',
                result_summary TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                completed_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_task_history_created
                ON task_history(created_at DESC);

            CREATE TABLE IF NOT EXISTS integration_status (
                connector_name TEXT PRIMARY KEY,
                enabled INTEGER NOT NULL DEFAULT 0,
                connected INTEGER NOT NULL DEFAULT 0,
                status_message TEXT NOT NULL DEFAULT '',
                last_verified_at TEXT NOT NULL DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS task_context (
                context_key TEXT PRIMARY KEY,
                context_value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        self._conn.execute(
            "INSERT OR REPLACE INTO schema_meta(key, value) VALUES (?, ?)",
            ("schema_version", str(self.SCHEMA_VERSION)),
        )
        self._conn.commit()

    # ------------------------------------------------------------------
    # Conversations & Messages
    # ------------------------------------------------------------------
    def ensure_conversation(self, conversation_id: str, title: str = "CIPHER Session") -> StoredConversation:
        now = utc_now_iso()
        with self._lock:
            row = self._conn.execute(
                "SELECT conversation_id, title, created_at, updated_at FROM conversations WHERE conversation_id = ?",
                (conversation_id,),
            ).fetchone()
            if row is not None:
                return StoredConversation(
                    conversation_id=row["conversation_id"],
                    title=row["title"],
                    created_at=row["created_at"],
                    updated_at=row["updated_at"],
                )
            self._conn.execute(
                "INSERT INTO conversations(conversation_id, title, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (conversation_id, title, now, now),
            )
            self._conn.commit()
            return StoredConversation(conversation_id, title, now, now)

    def get_latest_conversation(self) -> Optional[StoredConversation]:
        with self._lock:
            row = self._conn.execute(
                "SELECT conversation_id, title, created_at, updated_at "
                "FROM conversations ORDER BY updated_at DESC LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            return StoredConversation(
                conversation_id=row["conversation_id"],
                title=row["title"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
            )

    def add_message(self, msg: StoredMessage) -> None:
        with self._lock:
            self.ensure_conversation(msg.conversation_id)
            self._conn.execute(
                """
                INSERT OR REPLACE INTO messages(
                    message_id, conversation_id, role, content, created_at, model, is_error
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    msg.message_id,
                    msg.conversation_id,
                    msg.role,
                    msg.content,
                    msg.created_at,
                    msg.model,
                    1 if msg.is_error else 0,
                ),
            )
            self._conn.execute(
                "UPDATE conversations SET updated_at = CASE WHEN updated_at < ? THEN ? ELSE updated_at END WHERE conversation_id = ?",
                (msg.created_at, msg.created_at, msg.conversation_id),
            )
            self._conn.commit()

    def get_messages(self, conversation_id: str, limit: int = 100) -> list[StoredMessage]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT message_id, conversation_id, role, content, created_at, model, is_error
                FROM (
                    SELECT message_id, conversation_id, role, content, created_at, model, is_error
                    FROM messages
                    WHERE conversation_id = ?
                    ORDER BY created_at DESC
                    LIMIT ?
                )
                ORDER BY created_at ASC
                """,
                (conversation_id, max(1, limit)),
            ).fetchall()
            return [
                StoredMessage(
                    message_id=r["message_id"],
                    conversation_id=r["conversation_id"],
                    role=r["role"],
                    content=r["content"],
                    created_at=r["created_at"],
                    model=r["model"],
                    is_error=bool(r["is_error"]),
                )
                for r in rows
            ]

    def search_messages(self, query: str, limit: int = 20) -> list[StoredMessage]:
        pattern = f"%{query.strip()}%"
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT message_id, conversation_id, role, content, created_at, model, is_error
                FROM messages
                WHERE content LIKE ?
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (pattern, max(1, limit)),
            ).fetchall()
            return [
                StoredMessage(
                    message_id=r["message_id"],
                    conversation_id=r["conversation_id"],
                    role=r["role"],
                    content=r["content"],
                    created_at=r["created_at"],
                    model=r["model"],
                    is_error=bool(r["is_error"]),
                )
                for r in rows
            ]

    def delete_message(self, message_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM messages WHERE message_id = ?", (message_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def delete_conversation(self, conversation_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM conversations WHERE conversation_id = ?",
                (conversation_id,),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def clear_conversations(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM messages")
            self._conn.execute("DELETE FROM conversations")
            self._conn.commit()

    # ------------------------------------------------------------------
    # Preferences
    # ------------------------------------------------------------------
    def set_preference(self, key: str, value: str) -> PreferenceRecord:
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO preferences(key, value, updated_at) VALUES (?, ?, ?)",
                (key, value, now),
            )
            self._conn.commit()
            return PreferenceRecord(key=key, value=value, updated_at=now)

    def get_preference(self, key: str) -> Optional[PreferenceRecord]:
        with self._lock:
            row = self._conn.execute(
                "SELECT key, value, updated_at FROM preferences WHERE key = ?",
                (key,),
            ).fetchone()
            if row is None:
                return None
            return PreferenceRecord(key=row["key"], value=row["value"], updated_at=row["updated_at"])

    def list_preferences(self) -> list[PreferenceRecord]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT key, value, updated_at FROM preferences ORDER BY key ASC"
            ).fetchall()
            return [
                PreferenceRecord(key=r["key"], value=r["value"], updated_at=r["updated_at"])
                for r in rows
            ]

    def delete_preference(self, key: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM preferences WHERE key = ?", (key,))
            self._conn.commit()
            return cur.rowcount > 0

    # ------------------------------------------------------------------
    # Task History
    # ------------------------------------------------------------------
    def add_task(self, task: TaskRecord) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO task_history(
                    task_id, conversation_id, prompt_summary, status,
                    steps_count, tools_used_json, result_summary, created_at, completed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    task.task_id,
                    task.conversation_id,
                    task.prompt_summary,
                    task.status,
                    task.steps_count,
                    task.tools_used_json,
                    task.result_summary,
                    task.created_at,
                    task.completed_at,
                ),
            )
            self._conn.commit()

    def list_tasks(self, limit: int = 25) -> list[TaskRecord]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT task_id, conversation_id, prompt_summary, status,
                       steps_count, tools_used_json, result_summary, created_at, completed_at
                FROM task_history
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (max(1, limit),),
            ).fetchall()
            return [
                TaskRecord(
                    task_id=r["task_id"],
                    conversation_id=r["conversation_id"],
                    prompt_summary=r["prompt_summary"],
                    status=r["status"],
                    steps_count=int(r["steps_count"]),
                    tools_used_json=r["tools_used_json"],
                    result_summary=r["result_summary"],
                    created_at=r["created_at"],
                    completed_at=r["completed_at"],
                )
                for r in rows
            ]

    def delete_task(self, task_id: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM task_history WHERE task_id = ?", (task_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def clear_tasks(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM task_history")
            self._conn.commit()

    # ------------------------------------------------------------------
    # Integration Status (non-secret metadata only)
    # ------------------------------------------------------------------
    def set_integration_status(self, record: IntegrationStatusRecord) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT OR REPLACE INTO integration_status(
                    connector_name, enabled, connected, status_message, last_verified_at
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    record.connector_name,
                    1 if record.enabled else 0,
                    1 if record.connected else 0,
                    record.status_message,
                    record.last_verified_at,
                ),
            )
            self._conn.commit()

    def get_integration_status(self, connector_name: str) -> Optional[IntegrationStatusRecord]:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT connector_name, enabled, connected, status_message, last_verified_at
                FROM integration_status WHERE connector_name = ?
                """,
                (connector_name,),
            ).fetchone()
            if row is None:
                return None
            return IntegrationStatusRecord(
                connector_name=row["connector_name"],
                enabled=bool(row["enabled"]),
                connected=bool(row["connected"]),
                status_message=row["status_message"],
                last_verified_at=row["last_verified_at"],
            )

    def list_integration_statuses(self) -> list[IntegrationStatusRecord]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT connector_name, enabled, connected, status_message, last_verified_at
                FROM integration_status ORDER BY connector_name ASC
                """
            ).fetchall()
            return [
                IntegrationStatusRecord(
                    connector_name=r["connector_name"],
                    enabled=bool(r["enabled"]),
                    connected=bool(r["connected"]),
                    status_message=r["status_message"],
                    last_verified_at=r["last_verified_at"],
                )
                for r in rows
            ]

    # ------------------------------------------------------------------
    # Task Context
    # ------------------------------------------------------------------
    def set_task_context(self, key: str, value: str) -> None:
        now = utc_now_iso()
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO task_context(context_key, context_value, updated_at) VALUES (?, ?, ?)",
                (key, value, now),
            )
            self._conn.commit()

    def get_task_context(self, key: str) -> Optional[TaskContextRecord]:
        with self._lock:
            row = self._conn.execute(
                "SELECT context_key, context_value, updated_at FROM task_context WHERE context_key = ?",
                (key,),
            ).fetchone()
            if row is None:
                return None
            return TaskContextRecord(
                context_key=row["context_key"],
                context_value=row["context_value"],
                updated_at=row["updated_at"],
            )

    def delete_task_context(self, key: str) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM task_context WHERE context_key = ?", (key,))
            self._conn.commit()
            return cur.rowcount > 0

    def list_recent_messages_all(self, limit: int = 200) -> list[StoredMessage]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT message_id, conversation_id, role, content, created_at, model, is_error
                FROM messages
                WHERE is_error = 0
                ORDER BY created_at DESC
                LIMIT ?
                """,
                (max(1, limit),),
            ).fetchall()
            return [
                StoredMessage(
                    message_id=r["message_id"],
                    conversation_id=r["conversation_id"],
                    role=r["role"],
                    content=r["content"],
                    created_at=r["created_at"],
                    model=r["model"],
                    is_error=bool(r["is_error"]),
                )
                for r in rows
            ]

    def get_memory_stats(self) -> dict[str, int]:
        with self._lock:
            conv_cnt = self._conn.execute("SELECT COUNT(*) FROM conversations").fetchone()[0]
            msg_cnt = self._conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0]
            pref_cnt = self._conn.execute("SELECT COUNT(*) FROM preferences").fetchone()[0]
            task_cnt = self._conn.execute("SELECT COUNT(*) FROM task_history").fetchone()[0]
            return {
                "conversations": int(conv_cnt),
                "messages": int(msg_cnt),
                "preferences": int(pref_cnt),
                "tasks": int(task_cnt),
            }

    # ------------------------------------------------------------------
    # Retention & Lifecycle
    # ------------------------------------------------------------------
    def prune_expired(self, retention_days: int) -> dict[str, int]:
        """Delete messages, empty/old conversations, and tasks older than `retention_days`."""
        days = max(1, int(retention_days))
        cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        with self._lock:
            msg_cur = self._conn.execute("DELETE FROM messages WHERE created_at < ?", (cutoff,))
            conv_cur = self._conn.execute(
                """
                DELETE FROM conversations
                WHERE updated_at < ?
                  AND NOT EXISTS (
                      SELECT 1 FROM messages m WHERE m.conversation_id = conversations.conversation_id
                  )
                """,
                (cutoff,),
            )
            task_cur = self._conn.execute("DELETE FROM task_history WHERE created_at < ?", (cutoff,))
            self._conn.commit()
            return {
                "messages_deleted": msg_cur.rowcount,
                "conversations_deleted": conv_cur.rowcount,
                "tasks_deleted": task_cur.rowcount,
            }

    def clear_all_history(self) -> None:
        with self._lock:
            self._conn.execute("DELETE FROM messages")
            self._conn.execute("DELETE FROM conversations")
            self._conn.execute("DELETE FROM task_history")
            self._conn.execute("DELETE FROM task_context")
            self._conn.commit()

    def flush(self) -> None:
        with self._lock:
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.commit()
                self._conn.execute("PRAGMA wal_checkpoint(TRUNCATE);")
            except sqlite3.Error:
                pass
            finally:
                self._conn.close()
