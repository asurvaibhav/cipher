"""Phase 5 Qt UI tests for optional PTT voice controls, listening banner, and Memory & Voice settings."""

from __future__ import annotations

from pathlib import Path

import pytest

PySide6 = pytest.importorskip("PySide6")
pytestqt = pytest.importorskip("pytestqt")

from app.chat import CipherChatWindow  # noqa: E402
from app.settings import CipherSettingsDialog  # noqa: E402
from config import AppConfig, ChatConfig  # noqa: E402
from core.state import CompanionState  # noqa: E402

pytestmark = pytest.mark.qt_ui


def test_chat_voice_controls_and_listening_banner(qtbot) -> None:
    win = CipherChatWindow(ChatConfig())
    qtbot.addWidget(win)
    win.show()

    # Disabled by default
    win.set_voice_controls(enabled=False, audio_available=True)
    assert not win._ptt_btn.isEnabled()

    # Enabled but no audio hardware -> still disabled cleanly
    win.set_voice_controls(enabled=True, audio_available=False)
    assert not win._ptt_btn.isEnabled()

    # Both enabled and audio available -> Talk button active & emits signals
    win.set_voice_controls(enabled=True, audio_available=True)
    assert win._ptt_btn.isEnabled()

    win.set_companion_state(CompanionState.LISTENING)
    assert win._listening_banner.isVisible()
    assert win._status_badge.text() == "Listening"

    win.set_companion_state(CompanionState.IDLE)
    assert not win._listening_banner.isVisible()


def test_settings_voice_disclosure_tts_voice_and_memory_stats(qtbot, tmp_path: Path) -> None:
    cfg = AppConfig()
    dlg = CipherSettingsDialog(cfg, logs_dir=tmp_path)
    qtbot.addWidget(dlg)

    dlg.set_memory_stats({"conversations": 3, "messages": 14, "preferences": 2, "tasks": 5})
    assert "Messages: 14" in dlg._memory_stats_lbl.text()

    dlg.set_audio_available(False)
    assert "Audio unavailable" in dlg._audio_status_lbl.text()

    saved: list[AppConfig] = []
    dlg.settings_saved.connect(saved.append)

    dlg._voice_check.setChecked(True)
    dlg._voice_disclosure_check.setChecked(True)
    dlg._tts_voice_combo.setCurrentText("coral")
    dlg._on_save_clicked()

    assert len(saved) == 1
    assert saved[0].voice.enabled is True
    assert saved[0].voice.openai_audio_disclosed is True
    assert saved[0].voice.tts_voice == "coral"
