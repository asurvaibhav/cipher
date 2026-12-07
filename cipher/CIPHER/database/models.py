"""Data models for CIPHER's SQLite persistence layer."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class StoredConversation:
    conversation_id: str
    title: str
    created_at: str
    updated_at: str


@dataclass
class StoredMessage:
    message_id: str
    conversation_id: str
    role: str
    content: str
    created_at: str
    model: str = ""
    is_error: bool = False


@dataclass
class PreferenceRecord:
    key: str
    value: str
    updated_at: str


@dataclass
class TaskRecord:
    task_id: str
    conversation_id: str
    prompt_summary: str
    status: str  # "completed", "cancelled", "failed"
    steps_count: int
    tools_used_json: str
    result_summary: str
    created_at: str
    completed_at: str


@dataclass
class IntegrationStatusRecord:
    connector_name: str
    enabled: bool
    connected: bool
    status_message: str
    last_verified_at: str


@dataclass
class TaskContextRecord:
    context_key: str
    context_value: str
    updated_at: str
