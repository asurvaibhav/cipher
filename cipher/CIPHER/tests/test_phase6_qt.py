"""Phase 6 Qt UI tests for Windows startup setting and final Settings integration."""

from __future__ import annotations

from pathlib import Path

import pytest

PySide6 = pytest.importorskip("PySide6")
pytestqt = pytest.importorskip("pytestqt")

from app.settings import CipherSettingsDialog  # noqa: E402
from config import AppConfig  # noqa: E402

pytestmark = pytest.mark.qt_ui


def test_settings_windows_startup_checkbox_roundtrip(qtbot, tmp_path: Path) -> None:
    cfg = AppConfig()
    dlg = CipherSettingsDialog(cfg, logs_dir=tmp_path)
    qtbot.addWidget(dlg)

    assert "Phase 6" not in dlg._startup_check.text()

    saved: list[AppConfig] = []
    dlg.settings_saved.connect(saved.append)

    dlg._startup_check.setChecked(True)
    dlg._minimized_check.setChecked(True)
    dlg._on_save_clicked()

    assert len(saved) == 1
    assert saved[0].general.launch_on_startup is True
    assert saved[0].general.start_minimized_to_tray is True
