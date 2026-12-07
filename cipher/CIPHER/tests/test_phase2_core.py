"""Phase 2 pure-Python tests: credentials, SQLite memory, tools, and Gemini agent."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from config import AIConfig  # noqa: E402
from core.agent import CipherAgent  # noqa: E402
from core.conversation import ConversationManager  # noqa: E402
from core.memory import MemoryManager  # noqa: E402
from core.providers.base import AIProvider, ProviderResponse, ProviderToolCall  # noqa: E402
from core.providers.gemini import GeminiProvider  # noqa: E402
from core.state import ChatRole  # noqa: E402
from core.tool_registry import ToolRegistry, register_phase2_memory_tools  # noqa: E402
from database.models import IntegrationStatusRecord, StoredMessage  # noqa: E402
from database.storage import SQLiteStorage  # noqa: E402
from security.credentials import CredentialStore  # noqa: E402


class _FakeKeyring:
    def __init__(self) -> None:
        self._store: dict[tuple[str, str], str] = {}

    def set_password(self, service: str, username: str, password: str) -> None:
        self._store[(service, username)] = password

    def get_password(self, service: str, username: str) -> str | None:
        return self._store.get((service, username))

    def delete_password(self, service: str, username: str) -> None:
        self._store.pop((service, username), None)


class _ProviderError(RuntimeError):
    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


class _FakeProvider(AIProvider):
    def __init__(self, handler) -> None:
        self.handler = handler
        self.calls: list[dict[str, Any]] = []

    def create_client(self, api_key: str, timeout_sec: int) -> Any:
        return {"api_key": api_key, "timeout_sec": timeout_sec}

    def generate_response(
        self,
        client: Any,
        model: str,
        messages: list[dict[str, Any]],
        system_instruction: str,
        temperature: float,
        tools: list[dict[str, Any]],
        cancel_event: threading.Event,
        on_token,
    ) -> ProviderResponse:
        kwargs = {
            "client": client,
            "model": model,
            "messages": messages,
            "system_instruction": system_instruction,
            "temperature": temperature,
            "tools": tools,
            "cancel_event": cancel_event,
            "on_token": on_token,
        }
        self.calls.append(kwargs)
        response = self.handler(kwargs, len(self.calls))
        if response.text:
            kwargs["on_token"](response.text)
        return response


class TestCredentialsAndMemory(unittest.TestCase):
    def test_keyring_primary_and_dotenv_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            env_file = Path(tmp) / ".env"
            env_file.write_text("GEMINI_API_KEY=env-gemini-key-for-test\n", encoding="utf-8")
            fake_kr = _FakeKeyring()

            store = CredentialStore(env_path=env_file, keyring_backend=fake_kr)
            status = store.get_gemini_key_status()
            self.assertTrue(status.configured)
            self.assertEqual(status.source, "env")

            store.set_gemini_api_key("keyring-gemini-key-for-test")
            status2 = store.get_gemini_key_status()
            self.assertEqual(status2.source, "keyring")
            self.assertEqual(store.get_gemini_api_key(), "keyring-gemini-key-for-test")

            store.delete_gemini_api_key()
            self.assertEqual(store.get_gemini_key_status().source, "env")

    def test_sqlite_memory_crud_secret_rejection_and_retention(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage = SQLiteStorage(Path(tmp) / "cipher.db")
            try:
                mem = MemoryManager(storage)
                conv = ConversationManager(storage)

                # Secret rejection in preferences & task context
                with self.assertRaises(ValueError):
                    mem.save_preference("api_key", "sk-proj-secret1234567890123456")
                with self.assertRaises(ValueError):
                    mem.set_task_context("token", "ghp_1234567890abcdef123456")

                pref = mem.save_preference("tone", "concise")
                self.assertEqual(pref.value, "concise")
                self.assertEqual(mem.get_preference("tone"), "concise")
                self.assertTrue(mem.delete_preference("tone"))
                self.assertIsNone(mem.get_preference("tone"))

                # Messages & single-record delete
                m1 = conv.append_message(ChatRole.USER, "Remember my favorite color is cyan")
                m2 = conv.append_message(ChatRole.ASSISTANT, "Noted.")
                matches = mem.search_messages("cyan")
                self.assertEqual(len(matches), 1)
                self.assertTrue(conv.delete_single_message(m2.message_id))
                self.assertEqual(len(storage.get_messages(conv.conversation_id)), 1)

                # Integration status metadata
                storage.set_integration_status(
                    IntegrationStatusRecord(
                        connector_name="github",
                        enabled=False,
                        connected=False,
                        status_message="Not connected",
                        last_verified_at="",
                    )
                )
                self.assertEqual(storage.get_integration_status("github").status_message, "Not connected")

                # Retention pruning removes old messages & tasks while keeping recent
                old_ts = (datetime.now(timezone.utc) - timedelta(days=120)).isoformat()
                storage.add_message(
                    StoredMessage(
                        message_id="old_msg",
                        conversation_id=conv.conversation_id,
                        role="user",
                        content="ancient message",
                        created_at=old_ts,
                    )
                )
                mem.record_task(
                    conversation_id=conv.conversation_id,
                    prompt_summary="old task",
                    status="completed",
                    steps_count=1,
                    tools_used=[],
                    result_summary="done",
                    created_at=old_ts,
                )
                stats = mem.prune_expired(retention_days=30)
                self.assertEqual(stats["messages_deleted"], 1)
                self.assertEqual(stats["tasks_deleted"], 1)
                self.assertEqual(len(storage.get_messages(conv.conversation_id)), 1)
                self.assertEqual(m1.content, "Remember my favorite color is cyan")
            finally:
                storage.close()


class TestToolRegistryAndAgent(unittest.TestCase):
    def _setup_env(self, tmp: str):
        storage = SQLiteStorage(Path(tmp) / "cipher.db")
        mem = MemoryManager(storage)
        conv = ConversationManager(storage)
        tools = ToolRegistry()
        register_phase2_memory_tools(tools, mem)
        fake_kr = _FakeKeyring()
        creds = CredentialStore(env_path=Path(tmp) / ".env", keyring_backend=fake_kr)
        return storage, mem, conv, tools, creds

    def test_tool_validation_rejects_bad_inputs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage, _mem, _conv, tools, _creds = self._setup_env(tmp)
            try:
                unknown = tools.execute("nonexistent", "{}")
                self.assertFalse(unknown.ok)

                bad_json = tools.execute("get_current_datetime", "{bad")
                self.assertFalse(bad_json.ok)

                missing_req = tools.execute("save_user_preference", '{"key": "city"}')
                self.assertFalse(missing_req.ok)

                extra_prop = tools.execute("get_current_datetime", '{"unexpected": 1}')
                self.assertFalse(extra_prop.ok)

                bad_type = tools.execute("search_memory", '{"query": "hi", "limit": "five"}')
                self.assertFalse(bad_type.ok)

                ok_time = tools.execute("get_current_datetime", "{}")
                self.assertTrue(ok_time.ok)
                self.assertTrue(ok_time.verified)
                self.assertIn("utc_iso", ok_time.data)

                ok_pref = tools.execute("save_user_preference", '{"key": "editor", "value": "vscode"}')
                self.assertTrue(ok_pref.ok)
                self.assertTrue(ok_pref.verified)
            finally:
                storage.close()

    def test_gemini_history_maps_assistant_role_to_model(self) -> None:
        class FakePart:
            @staticmethod
            def from_text(text: str):
                return ("text", text)

            @staticmethod
            def from_function_call(name: str, args: dict[str, Any]):
                return ("call", name, args)

            @staticmethod
            def from_function_response(name: str, response: dict[str, Any]):
                return ("response", name, response)

        class FakeTypes:
            Part = FakePart

            @staticmethod
            def Content(role: str, parts: list[Any]):
                return {"role": role, "parts": parts}

        with patch("core.providers.gemini.types", FakeTypes):
            contents = GeminiProvider._to_gemini_contents(
                [
                    {"role": "user", "content": "Hello"},
                    {"role": "assistant", "content": "Hi"},
                    {
                        "role": "model",
                        "tool_calls": [{"name": "lookup", "arguments": {"query": "x"}}],
                    },
                    {"role": "tool", "name": "lookup", "content": '{"ok": true}'},
                ]
            )

        self.assertEqual([item["role"] for item in contents], ["user", "model", "model", "tool"])
        self.assertEqual(contents[0]["parts"], [("text", "Hello")])
        self.assertEqual(contents[2]["parts"], [("call", "lookup", {"query": "x"})])
        self.assertEqual(
            contents[3]["parts"],
            [("response", "lookup", {"result": '{"ok": true}'})],
        )

    def test_agent_missing_api_key(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage, mem, conv, tools, creds = self._setup_env(tmp)
            try:
                agent = CipherAgent(AIConfig(), creds, conv, mem, tools)
                res = agent.run_turn("hello", threading.Event())
                self.assertFalse(res.ok)
                self.assertIn("not configured", res.error_message.lower())
            finally:
                storage.close()

    def test_agent_streaming_and_multi_step_tool_loop(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage, mem, conv, tools, creds = self._setup_env(tmp)
            creds.set_gemini_api_key("test-gemini-agent-key")
            try:
                def _handler(kwargs: dict[str, Any], call_num: int):
                    if call_num == 1:
                        return ProviderResponse(
                            tool_calls=[
                                ProviderToolCall(
                                    name="save_user_preference",
                                    arguments={"key": "city", "value": "Seattle"},
                                )
                            ]
                        )
                    self.assertEqual(kwargs["messages"][-2]["role"], "model")
                    tool_out = json.loads(kwargs["messages"][-1]["content"])
                    self.assertTrue(tool_out["ok"])
                    self.assertTrue(tool_out["verified"])
                    return ProviderResponse(text="Saved Seattle.")

                fake_provider = _FakeProvider(_handler)
                tokens: list[str] = []
                agent = CipherAgent(
                    AIConfig(),
                    creds,
                    conv,
                    mem,
                    tools,
                    provider=fake_provider,
                )
                res = agent.run_turn(
                    "Remember I live in Seattle",
                    threading.Event(),
                    on_token=tokens.append,
                )
                self.assertTrue(res.ok)
                self.assertEqual(res.response_text, "Saved Seattle.")
                self.assertEqual(tokens, ["Saved Seattle."])
                self.assertEqual(res.tools_used, ["save_user_preference"])
                self.assertEqual(mem.get_preference("city"), "Seattle")
                self.assertEqual(len(mem.list_recent_tasks()), 1)
                self.assertEqual(len(conv.load_ui_messages()), 2)
            finally:
                storage.close()

    def test_agent_network_retry_and_recovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage, mem, conv, tools, creds = self._setup_env(tmp)
            creds.set_gemini_api_key("test-gemini-retry-key")
            try:
                def _handler(_kwargs, call_num: int):
                    if call_num == 1:
                        raise _ProviderError("temporary service failure", 503)
                    return ProviderResponse(text="Recovered!")

                fake_provider = _FakeProvider(_handler)
                agent = CipherAgent(
                    AIConfig(),
                    creds,
                    conv,
                    mem,
                    tools,
                    provider=fake_provider,
                    max_retries=2,
                    retry_base_delay=0.01,
                )
                res = agent.run_turn("ping", threading.Event())
                self.assertTrue(res.ok)
                self.assertEqual(res.response_text, "Recovered!")
                self.assertEqual(len(fake_provider.calls), 2)
            finally:
                storage.close()

    def test_agent_model_not_found_and_capability_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage, mem, conv, tools, creds = self._setup_env(tmp)
            creds.set_gemini_api_key("test-gemini-model-key")
            try:
                def _not_found(_kwargs, _call_num: int):
                    raise _ProviderError("model not found", 404)

                provider_bad = _FakeProvider(_not_found)
                agent_bad = CipherAgent(
                    AIConfig(model="does-not-exist"),
                    creds,
                    conv,
                    mem,
                    tools,
                    provider=provider_bad,
                )
                res_bad = agent_bad.run_turn("hello", threading.Event())
                self.assertFalse(res_bad.ok)
                self.assertIn("does-not-exist", res_bad.error_message)

                # Retry same prompt after failure does not duplicate user row in SQLite
                agent_bad.run_turn("hello", threading.Event())
                stored = storage.get_messages(conv.conversation_id)
                self.assertEqual(len(stored), 1)

                fake_cap = _FakeProvider(
                    lambda _kwargs, _call_num: ProviderResponse(text="Adapted ok")
                )
                agent_cap = CipherAgent(
                    AIConfig(model="any-user-entered-model-id"),
                    creds,
                    conv,
                    mem,
                    tools,
                    provider=fake_cap,
                )
                res_cap = agent_cap.run_turn("hi again", threading.Event())
                self.assertTrue(res_cap.ok)
                self.assertEqual(res_cap.response_text, "Adapted ok")
                self.assertEqual(fake_cap.calls[0]["model"], "any-user-entered-model-id")
            finally:
                storage.close()

    def test_agent_cancellation_and_auth_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            storage, mem, conv, tools, creds = self._setup_env(tmp)
            creds.set_gemini_api_key("test-gemini-cancel-key")
            try:
                cancel_ev = threading.Event()
                def _cancel_response(kwargs: dict[str, Any], _call_num: int):
                    cancel_ev.set()
                    return ProviderResponse(text="Part1 ")

                fake_cancel = _FakeProvider(_cancel_response)
                agent = CipherAgent(
                    AIConfig(),
                    creds,
                    conv,
                    mem,
                    tools,
                    provider=fake_cancel,
                )
                res = agent.run_turn("stream something", cancel_ev)
                self.assertTrue(res.cancelled)
                self.assertEqual(len(fake_cancel.calls), 1)

                auth_provider = _FakeProvider(
                    lambda _kw, _n: (_ for _ in ()).throw(_ProviderError("unauthorized", 401))
                )
                agent_auth = CipherAgent(
                    AIConfig(),
                    creds,
                    conv,
                    mem,
                    tools,
                    provider=auth_provider,
                    max_retries=2,
                )
                res_auth = agent_auth.run_turn("auth test", threading.Event())
                self.assertFalse(res_auth.ok)
                self.assertEqual(len(auth_provider.calls), 1)
                self.assertIn("authentication failed", res_auth.error_message.lower())
            finally:
                storage.close()


if __name__ == "__main__":
    unittest.main()
