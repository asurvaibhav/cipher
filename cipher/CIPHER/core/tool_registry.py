"""Validated tool registry and Phase 2 built-in memory/time tools."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

from core.memory import MemoryManager
from security.logging_filter import redact_secrets

logger = logging.getLogger("cipher.tools")


@dataclass
class ToolExecutionResult:
    ok: bool
    verified: bool
    data: Any = None
    error: str = ""

    def to_model_output(self) -> str:
        payload = {
            "ok": self.ok,
            "verified": self.verified,
            "data": self.data,
            "error": redact_secrets(self.error) if self.error else "",
        }
        return redact_secrets(json.dumps(payload, ensure_ascii=False, default=str))


@dataclass
class ToolDefinition:
    name: str
    description: str
    parameters: Dict[str, Any]
    handler: Callable[[Dict[str, Any]], ToolExecutionResult]
    category: str = "READ"  # READ, WRITE, EXECUTE
    strict: bool = True

    def to_provider_tool(self) -> Dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


class ToolRegistry:
    """Registers tools, validates JSON arguments against schemas, and runs handlers."""

    def __init__(self) -> None:
        self._tools: Dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition) -> None:
        if not tool.name or not tool.name.strip():
            raise ValueError("Tool name cannot be empty.")
        self._tools[tool.name] = tool

    def get(self, name: str) -> Optional[ToolDefinition]:
        return self._tools.get(name)

    def list_tools(self) -> list[ToolDefinition]:
        return list(self._tools.values())

    def to_provider_tools(self) -> list[Dict[str, Any]]:
        return [tool.to_provider_tool() for tool in self._tools.values()]

    def validate_arguments(self, tool: ToolDefinition, raw_arguments: str | Dict[str, Any]) -> Dict[str, Any]:
        if isinstance(raw_arguments, str):
            raw_str = raw_arguments.strip() or "{}"
            try:
                parsed = json.loads(raw_str)
            except json.JSONDecodeError as exc:
                raise ValueError(f"Invalid JSON arguments for '{tool.name}': {exc}") from exc
        elif isinstance(raw_arguments, dict):
            parsed = raw_arguments
        else:
            raise ValueError(f"Arguments for '{tool.name}' must be a JSON object.")

        if not isinstance(parsed, dict):
            raise ValueError(f"Arguments for '{tool.name}' must decode to a JSON object.")

        schema = tool.parameters or {}
        props = schema.get("properties", {})
        required = schema.get("required", [])
        additional_allowed = schema.get("additionalProperties", True)

        for req_key in required:
            if req_key not in parsed:
                raise ValueError(f"Missing required argument '{req_key}' for '{tool.name}'.")

        if additional_allowed is False:
            extra_keys = [k for k in parsed.keys() if k not in props]
            if extra_keys:
                raise ValueError(f"Unexpected argument(s) {extra_keys} for '{tool.name}'.")

        for key, value in parsed.items():
            if key not in props:
                continue
            expected_type = props[key].get("type")
            if expected_type and not _matches_json_type(value, expected_type):
                raise ValueError(
                    f"Argument '{key}' for '{tool.name}' expected type '{expected_type}'."
                )

        return parsed

    def execute(self, name: str, raw_arguments: str | Dict[str, Any]) -> ToolExecutionResult:
        tool = self._tools.get(name)
        if tool is None:
            return ToolExecutionResult(
                ok=False,
                verified=False,
                error=f"Unknown tool '{name}'.",
            )
        try:
            validated_args = self.validate_arguments(tool, raw_arguments)
        except ValueError as exc:
            return ToolExecutionResult(ok=False, verified=False, error=str(exc))

        try:
            result = tool.handler(validated_args)
            if not isinstance(result, ToolExecutionResult):
                return ToolExecutionResult(
                    ok=False,
                    verified=False,
                    error=f"Tool '{name}' returned an invalid result object.",
                )
            return result
        except Exception as exc:
            logger.exception("Tool '%s' execution failed", name)
            return ToolExecutionResult(
                ok=False,
                verified=False,
                error=f"Tool '{name}' execution failed: {redact_secrets(str(exc))}",
            )


def _matches_json_type(value: Any, expected_type: str) -> bool:
    if expected_type == "string":
        return isinstance(value, str)
    if expected_type == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected_type == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected_type == "boolean":
        return isinstance(value, bool)
    if expected_type == "array":
        return isinstance(value, list)
    if expected_type == "object":
        return isinstance(value, dict)
    return True


def register_phase2_memory_tools(registry: ToolRegistry, memory: MemoryManager) -> None:
    """Register verified local time and SQLite memory tools."""

    def _get_current_datetime(_args: Dict[str, Any]) -> ToolExecutionResult:
        now_local = datetime.now().astimezone()
        now_utc = datetime.now(timezone.utc)
        return ToolExecutionResult(
            ok=True,
            verified=True,
            data={
                "local_iso": now_local.isoformat(),
                "utc_iso": now_utc.isoformat(),
                "weekday": now_local.strftime("%A"),
                "timezone": str(now_local.tzinfo),
            },
        )

    def _save_preference(args: Dict[str, Any]) -> ToolExecutionResult:
        key = args["key"]
        value = args["value"]
        saved = memory.save_preference(key, value)
        verified_back = memory.get_preference(saved.key)
        if verified_back != saved.value:
            return ToolExecutionResult(
                ok=False,
                verified=False,
                error="Preference write could not be verified on read-back.",
            )
        return ToolExecutionResult(
            ok=True,
            verified=True,
            data={"key": saved.key, "value": saved.value, "updated_at": saved.updated_at},
        )

    def _get_preferences(_args: Dict[str, Any]) -> ToolExecutionResult:
        prefs = [
            {"key": p.key, "value": p.value, "updated_at": p.updated_at}
            for p in memory.list_preferences()
        ]
        return ToolExecutionResult(ok=True, verified=True, data={"preferences": prefs})

    def _search_memory(args: Dict[str, Any]) -> ToolExecutionResult:
        query = args["query"]
        limit = max(1, min(20, int(args["limit"])))
        matches = memory.search_messages(query=query, limit=limit)
        return ToolExecutionResult(
            ok=True,
            verified=True,
            data={
                "query": query,
                "matches": [
                    {
                        "role": m.role,
                        "content": m.content,
                        "created_at": m.created_at,
                    }
                    for m in matches
                ],
            },
        )

    def _list_recent_tasks(args: Dict[str, Any]) -> ToolExecutionResult:
        limit = max(1, min(25, int(args["limit"])))
        tasks = memory.list_recent_tasks(limit=limit)
        return ToolExecutionResult(
            ok=True,
            verified=True,
            data={
                "tasks": [
                    {
                        "prompt_summary": t.prompt_summary,
                        "status": t.status,
                        "steps_count": t.steps_count,
                        "result_summary": t.result_summary,
                        "completed_at": t.completed_at,
                    }
                    for t in tasks
                ]
            },
        )

    registry.register(
        ToolDefinition(
            name="get_current_datetime",
            description="Get the verified current local and UTC date, time, weekday, and timezone.",
            parameters={
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
            handler=_get_current_datetime,
            category="READ",
            strict=True,
        )
    )

    registry.register(
        ToolDefinition(
            name="save_user_preference",
            description="Save a non-secret user preference in CIPHER's local SQLite memory.",
            parameters={
                "type": "object",
                "properties": {
                    "key": {"type": "string", "description": "Short preference key name."},
                    "value": {"type": "string", "description": "Preference value (never secrets/tokens)."},
                },
                "required": ["key", "value"],
                "additionalProperties": False,
            },
            handler=_save_preference,
            category="WRITE",
            strict=True,
        )
    )

    registry.register(
        ToolDefinition(
            name="get_user_preferences",
            description="Retrieve all saved non-secret user preferences from local memory.",
            parameters={
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
            handler=_get_preferences,
            category="READ",
            strict=True,
        )
    )

    registry.register(
        ToolDefinition(
            name="search_memory",
            description="Search past conversation messages stored in local SQLite memory.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Text to search for."},
                    "limit": {"type": "integer", "description": "Max matches (1-20)."},
                },
                "required": ["query", "limit"],
                "additionalProperties": False,
            },
            handler=_search_memory,
            category="READ",
            strict=True,
        )
    )

    registry.register(
        ToolDefinition(
            name="list_recent_tasks",
            description="List recent task execution summaries from CIPHER's SQLite task history.",
            parameters={
                "type": "object",
                "properties": {
                    "limit": {"type": "integer", "description": "Max tasks to return (1-25)."},
                },
                "required": ["limit"],
                "additionalProperties": False,
            },
            handler=_list_recent_tasks,
            category="READ",
            strict=True,
        )
    )


def register_phase5_memory_tools(registry: ToolRegistry, memory: MemoryManager) -> None:
    """Register Phase 5 relevance-ranked memory recall tool."""

    def _recall_relevant_context(args: Dict[str, Any]) -> ToolExecutionResult:
        query = args["query"]
        max_items = max(1, min(15, int(args["max_items"])))
        ctx = memory.get_relevant_context(query=query, max_items=max_items)
        return ToolExecutionResult(ok=True, verified=True, data=ctx)

    registry.register(
        ToolDefinition(
            name="recall_relevant_context",
            description="Retrieve preferences and past messages ranked by relevance to a topic or query.",
            parameters={
                "type": "object",
                "properties": {
                    "query": {"type": "string", "description": "Topic or query keywords to match."},
                    "max_items": {"type": "integer", "description": "Maximum items per category (1-15)."},
                },
                "required": ["query", "max_items"],
                "additionalProperties": False,
            },
            handler=_recall_relevant_context,
            category="READ",
            strict=True,
        )
    )

