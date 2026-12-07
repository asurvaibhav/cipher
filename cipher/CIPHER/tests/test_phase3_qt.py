"""Phase 3 Qt UI tests: ApprovalDialog, ApprovalPromptBridge, and Settings Activity Log."""

from __future__ import annotations

from pathlib import Path
import threading

import pytest

PySide6 = pytest.importorskip("PySide6")
pytestqt = pytest.importorskip("pytestqt")

from app.settings import CipherSettingsDialog  # noqa: E402
from config import AppConfig  # noqa: E402
from security.approval import ApprovalDialog, ApprovalPromptBridge  # noqa: E402
from security.audit import AuditLogger  # noqa: E402
from security.permissions import ActionCategory, ApprovalRequest  # noqa: E402

pytestmark = pytest.mark.qt_ui


def test_approval_dialog_accept_and_reject(qtbot) -> None:
    req = ApprovalRequest(
        action="delete_file",
        category=ActionCategory.WRITE,
        scope="filesystem",
        summary="Delete temporary file",
        target="C:/Users/demo/temp.txt",
        irreversible=True,
    )
    dlg = ApprovalDialog(req)
    qtbot.addWidget(dlg)

    dlg.accept()
    assert dlg.result() == PySide6.QtWidgets.QDialog.Accepted

    dlg2 = ApprovalDialog(req)
    qtbot.addWidget(dlg2)
    dlg2.reject()
    assert dlg2.result() == PySide6.QtWidgets.QDialog.Rejected


def test_settings_activity_log_and_emergency_stop_status(qtbot, tmp_path: Path) -> None:
    audit = AuditLogger(tmp_path / "audit.jsonl")
    audit.record("launch_app", "EXECUTE", "desktop", "APPROVED", "Launch notepad", "notepad")

    dlg = CipherSettingsDialog(AppConfig(), logs_dir=tmp_path)
    qtbot.addWidget(dlg)

    dlg.set_emergency_stop_active(True)
    assert "EMERGENCY STOP" in dlg._estop_status_lbl.text()

    dlg.set_audit_entries(audit.read_recent(10))
    assert "launch_app" in dlg._audit_view.toPlainText()
    assert "APPROVED" in dlg._audit_view.toPlainText()


def test_approval_prompt_bridge_marshals_to_ui_thread(qtbot, monkeypatch) -> None:
    bridge = ApprovalPromptBridge()

    monkeypatch.setattr(ApprovalDialog, "exec", lambda _self: PySide6.QtWidgets.QDialog.Accepted)

    result_box: list[bool] = []
    done = threading.Event()

    def _worker() -> None:
        approved = bridge.request_approval(
            ApprovalRequest("send_email", ActionCategory.WRITE, "gmail", "Send test email")
        )
        result_box.append(approved)
        done.set()

    t = threading.Thread(target=_worker, daemon=True)
    t.start()
    qtbot.waitUntil(done.is_set, timeout=3000)
    t.join(timeout=1.0)
    assert result_box == [True]
