"""Conversation session manager backed by SQLiteStorage."""

from __future__ import annotations

from datetime import datetime
from typing import Optional
import uuid

from core.state import ChatMessage, ChatRole
from database.models import StoredMessage
from database.storage import SQLiteStorage
from security.logging_filter import redact_secrets


class ConversationManager:
    """Maintains active conversation history for AI provider input."""

    def __init__(
        self,
        storage: SQLiteStorage,
        persist_enabled: bool = True,
        max_context_messages: int = 24,
    ) -> None:
        self.storage = storage
        self.persist_enabled = persist_enabled
        self.max_context_messages = max_context_messages
        self.conversation_id = self._resolve_initial_conversation_id()

    def _resolve_initial_conversation_id(self) -> str:
        latest = self.storage.get_latest_conversation()
        if latest is not None:
            return latest.conversation_id
        new_id = uuid.uuid4().hex
        if self.persist_enabled:
            self.storage.ensure_conversation(new_id)
        return new_id

    def set_persist_enabled(self, enabled: bool) -> None:
        self.persist_enabled = enabled

    def load_ui_messages(self, limit: int = 100) -> list[ChatMessage]:
        rows = self.storage.get_messages(self.conversation_id, limit=limit)
        result: list[ChatMessage] = []
        for row in rows:
            try:
                ts = datetime.fromisoformat(row.created_at)
            except ValueError:
                ts = datetime.now().astimezone()
            role = ChatRole(row.role) if row.role in {r.value for r in ChatRole} else ChatRole.ASSISTANT
            result.append(
                ChatMessage(
                    role=role,
                    content=row.content,
                    message_id=row.message_id,
                    timestamp=ts,
                    is_error=row.is_error,
                )
            )
        return result

    def append_message(
        self,
        role: ChatRole,
        content: str,
        model: str = "",
        is_error: bool = False,
        message_id: Optional[str] = None,
    ) -> ChatMessage:
        safe_content = redact_secrets(content)
        if role == ChatRole.USER and self.persist_enabled:
            recent = self.storage.get_messages(self.conversation_id, limit=1)
            if recent and recent[-1].role == ChatRole.USER.value and recent[-1].content == safe_content:
                return ChatMessage(
                    role=role,
                    content=safe_content,
                    message_id=recent[-1].message_id,
                    is_error=is_error,
                )

        msg = ChatMessage(
            role=role,
            content=safe_content,
            message_id=message_id or uuid.uuid4().hex,
            is_error=is_error,
        )
        if self.persist_enabled:
            self.storage.add_message(
                StoredMessage(
                    message_id=msg.message_id,
                    conversation_id=self.conversation_id,
                    role=role.value,
                    content=safe_content,
                    created_at=msg.timestamp.isoformat(),
                    model=model,
                    is_error=is_error,
                )
            )
        return msg

    def build_model_input(self, current_user_prompt: str) -> list[dict[str, str]]:
        """Build bounded, provider-neutral chat history."""
        history = self.storage.get_messages(self.conversation_id, limit=self.max_context_messages)
        items: list[dict[str, str]] = []
        for row in history:
            if row.is_error:
                continue
            if row.role in (ChatRole.USER.value, ChatRole.ASSISTANT.value):
                items.append({"role": row.role, "content": row.content})
        # Ensure current prompt is at the tail if persistence is disabled or not yet saved
        if not items or items[-1]["role"] != "user" or items[-1]["content"] != current_user_prompt:
            items.append({"role": "user", "content": current_user_prompt})
        return items

    def delete_single_message(self, message_id: str) -> bool:
        return self.storage.delete_message(message_id)

    def clear_active_conversation(self) -> str:
        self.storage.delete_conversation(self.conversation_id)
        self.conversation_id = uuid.uuid4().hex
        if self.persist_enabled:
            self.storage.ensure_conversation(self.conversation_id)
        return self.conversation_id
