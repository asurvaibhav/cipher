"""Phase 2 Qt worker thread & settings integration tests (requires PySide6 + pytest-qt)."""

from __future__ import annotations

from pathlib import Path

import pytest

PySide6 = pytest.importorskip("PySide6")
pytestqt = pytest.importorskip("pytestqt")

from app.chat import CipherChatWindow  # noqa: E402
from app.settings import CipherSettingsDialog  # noqa: E402
from config import AIConfig, AppConfig, ChatConfig  # noqa: E402
from core.agent import CipherAgent  # noqa: E402
from core.conversation import ConversationManager  # noqa: E402
from core.memory import MemoryManager  # noqa: E402
from core.orchestrator import AgentWorkerBridge  # noqa: E402
from core.providers.base import AIProvider, ProviderResponse  # noqa: E402
from core.tool_registry import ToolRegistry, register_phase2_memory_tools  # noqa: E402
from database.storage import SQLiteStorage  # noqa: E402
from security.credentials import CredentialStatus, CredentialStore  # noqa: E402

pytestmark = pytest.mark.qt_ui


class _FakeKeyring:
    def __init__(self) -> None:
        self.data: dict[tuple[str, str], str] = {}

    def set_password(self, s: str, u: str, p: str) -> None:
        self.data[(s, u)] = p

    def get_password(self, s: str, u: str) -> str | None:
        return self.data.get((s, u))

    def delete_password(self, s: str, u: str) -> None:
        self.data.pop((s, u), None)


def test_agent_worker_bridge_streams_to_chat_window(qtbot, tmp_path: Path) -> None:
    storage = SQLiteStorage(tmp_path / "cipher.db")
    mem = MemoryManager(storage)
    conv = ConversationManager(storage)
    tools = ToolRegistry()
    register_phase2_memory_tools(tools, mem)
    creds = CredentialStore(env_path=tmp_path / ".env", keyring_backend=_FakeKeyring())
    creds.set_gemini_api_key("test-gemini-qt-key")

    class _FakeProvider(AIProvider):
        def create_client(self, api_key: str, timeout_sec: int):
            return object()

        def generate_response(
            self,
            client,
            model,
            messages,
            system_instruction,
            temperature,
            tools,
            cancel_event,
            on_token,
        ):
            return ProviderResponse(text="Hello from QThread!")

    agent = CipherAgent(
        AIConfig(),
        creds,
        conv,
        mem,
        tools,
        provider=_FakeProvider(),
    )
    bridge = AgentWorkerBridge(agent, conv)
    chat = CipherChatWindow(ChatConfig())
    qtbot.addWidget(chat)

    bridge.stream_started.connect(chat.begin_assistant_stream)
    bridge.token_received.connect(chat.append_assistant_token)
    bridge.stream_finished.connect(chat.finish_assistant_stream)

    with qtbot.waitSignal(bridge.stream_finished, timeout=3000):
        bridge.submit_prompt("Hi")

    assert chat.message_count() == 1
    assert chat._bubbles[-1].message.content == "Hello from QThread!"

    bridge.stop()
    storage.close()


def test_settings_key_status_and_memory_buttons(qtbot, tmp_path: Path) -> None:
    dlg = CipherSettingsDialog(AppConfig(), logs_dir=tmp_path / "logs")
    qtbot.addWidget(dlg)

    dlg.set_key_status(CredentialStatus(configured=True, source="keyring", masked_preview="sk-te...7890"))
    assert "keyring" in dlg._key_status_lbl.text()

    with qtbot.waitSignal(dlg.clear_memory_requested, timeout=1000):
        for btn in dlg.findChildren(type(dlg._tabs.widget(0))):
            pass
        # Trigger signal directly on the Clear All Memory button
        clear_btns = [b for b in dlg.findChildren(PySide6.QtWidgets.QPushButton) if b.text() == "Clear All Memory"]
        assert len(clear_btns) == 1
        clear_btns[0].click()
