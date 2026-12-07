"""Phase 4 Qt UI tests for Settings Connectors tab."""

from __future__ import annotations

from pathlib import Path

import pytest

PySide6 = pytest.importorskip("PySide6")
pytestqt = pytest.importorskip("pytestqt")

from app.settings import CipherSettingsDialog  # noqa: E402
from config import AppConfig  # noqa: E402
from integrations.base import ConnectorState, ConnectorStatus  # noqa: E402

pytestmark = pytest.mark.qt_ui


def test_settings_connectors_tab_real_vs_not_implemented(qtbot, tmp_path: Path) -> None:
    dlg = CipherSettingsDialog(AppConfig(), logs_dir=tmp_path)
    qtbot.addWidget(dlg)

    dlg.set_connector_statuses(
        [
            ConnectorStatus("gmail", "Google Gmail", enabled=True, state=ConnectorState.CONNECTED, connected=True, message="Connected (a@b.com)"),
            ConnectorStatus("github", "GitHub", state=ConnectorState.DISCONNECTED, message="Not connected"),
            ConnectorStatus("notion", "Notion", state=ConnectorState.NOT_IMPLEMENTED, message="Not implemented"),
        ]
    )

    assert "gmail" in dlg._connector_widgets
    assert "github" in dlg._connector_widgets
    assert "notion" not in dlg._connector_widgets
    assert dlg._connector_widgets["gmail"]["connect_btn"].text() == "Re-verify"
    assert dlg._connector_widgets["github"]["connect_btn"].text() == "Connect"
