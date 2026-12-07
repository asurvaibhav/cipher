"""Phase 1 PySide6 UI tests (requires PySide6 + pytest-qt, runs with QT_QPA_PLATFORM=offscreen)."""

from __future__ import annotations

from pathlib import Path

import pytest

PySide6 = pytest.importorskip("PySide6")
pytestqt = pytest.importorskip("pytestqt")

from PySide6.QtCore import QPoint, Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from app.chat import CipherChatWindow, render_safe_markdown  # noqa: E402
from app.desktop import CipherDesktopWidget  # noqa: E402
from app.settings import CipherSettingsDialog  # noqa: E402
from app.tray import CipherTrayIcon  # noqa: E402
from config import AppConfig, CharacterConfig, ChatConfig  # noqa: E402
from core.state import ChatMessage, ChatRole, CompanionState  # noqa: E402

pytestmark = pytest.mark.qt_ui


def test_desktop_widget_flags_states_and_click(qtbot) -> None:
    widget = CipherDesktopWidget(CharacterConfig(size=128, animations_enabled=True))
    qtbot.addWidget(widget)
    widget.show()

    flags = widget.windowFlags()
    assert flags & Qt.FramelessWindowHint
    assert flags & Qt.WindowStaysOnTopHint
    assert widget.testAttribute(Qt.WA_TranslucentBackground)

    for state in CompanionState:
        widget.set_state(state)
        assert widget.character.state == state

    widget.set_automation_paused(True)
    with qtbot.waitSignal(widget.chat_requested, timeout=1000):
        qtbot.mouseClick(widget, Qt.LeftButton, pos=QPoint(64, 64))


def test_character_stops_timers_when_hidden(qtbot) -> None:
    widget = CipherDesktopWidget(CharacterConfig(animations_enabled=True, idle_float_enabled=True))
    qtbot.addWidget(widget)
    widget.show()
    assert widget.character._frame_timer.isActive()

    widget.hide()
    assert not widget.character._frame_timer.isActive()
    assert not widget.character._blink_schedule_timer.isActive()


def test_chat_window_send_stop_expand_copy_retry_and_hide(qtbot) -> None:
    chat = CipherChatWindow(ChatConfig())
    qtbot.addWidget(chat)
    chat.show()

    # Expand / compact toggle
    initial_w = chat.width()
    chat.toggle_expanded()
    assert chat.width() > initial_w
    chat.toggle_expanded()
    assert chat.width() == initial_w

    # Shift+Enter keeps newline instead of sending
    chat._input.setPlainText("Line 1")
    qtbot.keyClick(chat._input, Qt.Key_Return, modifier=Qt.ShiftModifier)
    assert "\n" in chat._input.toPlainText()
    assert chat.message_count() == 0

    # Enter sends message and clears composer
    chat._input.setPlainText("Hello CIPHER")
    with qtbot.waitSignal(chat.send_requested, timeout=1000) as sig:
        qtbot.keyClick(chat._input, Qt.Key_Return)
    assert sig.args == ["Hello CIPHER"]
    assert chat._input.toPlainText() == ""
    assert chat.message_count() == 1

    # Stop button cancels while busy
    with qtbot.waitSignal(chat.stop_requested, timeout=1000):
        chat._stop_btn.click()

    # Streaming response + Copy button
    chat.begin_assistant_stream()
    chat.append_assistant_token("Hello ")
    chat.append_assistant_token("**world**")
    chat.finish_assistant_stream()
    assert chat.message_count() == 2

    assistant_bubble = chat._bubbles[-1]
    assert assistant_bubble._copy_btn is not None
    assistant_bubble._copy_btn.click()
    assert QApplication.clipboard().text() == "Hello **world**"

    # Error banner + Retry
    chat.show_error("Network failed", failed_prompt="Hello CIPHER")
    assert chat._error_banner.isVisible()
    with qtbot.waitSignal(chat.retry_requested, timeout=1000) as retry_sig:
        chat._retry_btn.click()
    assert retry_sig.args == ["Hello CIPHER"]

    # Closing chat hides instead of destroying/quitting
    chat.close()
    assert not chat.isVisible()


def test_markdown_escapes_raw_html() -> None:
    rendered = render_safe_markdown("<script>alert(1)</script> **safe**")
    assert "<script>" not in rendered
    assert "&lt;script&gt;" in rendered
    assert "<strong>safe</strong>" in rendered


def test_settings_dialog_saves_non_secret_config_only(qtbot, tmp_path: Path) -> None:
    cfg = AppConfig()
    dialog = CipherSettingsDialog(cfg, logs_dir=tmp_path / "logs")
    qtbot.addWidget(dialog)

    dialog._model_input.setText("gemini-custom-model")
    dialog._api_key_input.setText("test-gemini-key-never-save")

    saved_configs: list[AppConfig] = []
    submitted_keys: list[str] = []
    dialog.settings_saved.connect(saved_configs.append)
    dialog.api_key_submitted.connect(submitted_keys.append)

    dialog._on_save_clicked()

    assert len(saved_configs) == 1
    assert saved_configs[0].ai.model == "gemini-custom-model"
    assert "test-gemini-key-never-save" not in str(saved_configs[0].to_dict())
    assert submitted_keys == ["test-gemini-key-never-save"]


def test_tray_icon_pause_sync(qtbot) -> None:
    tray = CipherTrayIcon()
    tray.set_automation_paused(True)
    assert tray._act_pause.isChecked()
    assert "Paused" in tray.toolTip()
    tray.cleanup()
