"""Qt explicit user-approval dialog, privacy notice dialog, and cross-thread prompt bridge."""

from __future__ import annotations

import threading
from typing import Callable, Optional

from PySide6.QtCore import QObject, Qt, Signal, Slot
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from app.character import render_cipher_icon
from app.theme import PALETTE
from security.permissions import ApprovalRequest


class ApprovalDialog(QDialog):
    """Explicit confirmation dialog shown before sensitive or irreversible actions."""

    def __init__(self, request: ApprovalRequest, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("CIPHER — Action Approval Required")
        self.setWindowIcon(render_cipher_icon(64))
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.setModal(True)
        self.resize(460, 270)

        root = QVBoxLayout(self)
        root.setContentsMargins(16, 16, 16, 16)
        root.setSpacing(10)

        badge_text = "IRREVERSIBLE ACTION — EXPLICIT APPROVAL" if request.irreversible else "PERMISSION REQUEST"
        badge_color = PALETTE["error_text"] if request.irreversible else PALETTE["cyan"]
        badge = QLabel(badge_text)
        badge.setStyleSheet(f"color: {badge_color}; font-weight: 800; font-size: 12px;")
        root.addWidget(badge)

        card = QFrame()
        card.setObjectName("Card")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(12, 10, 12, 10)
        card_layout.setSpacing(6)

        meta = QLabel(f"Action: {request.action}   |   Category: {request.category.value}   |   Scope: {request.scope}")
        meta.setStyleSheet(f"color: {PALETTE['text_secondary']}; font-size: 11px;")
        card_layout.addWidget(meta)

        summary = QLabel(request.summary)
        summary.setWordWrap(True)
        summary.setStyleSheet("font-size: 13px; font-weight: 600;")
        card_layout.addWidget(summary)

        if request.target:
            target_lbl = QLabel(f"Target: {request.target}")
            target_lbl.setWordWrap(True)
            target_lbl.setStyleSheet(f"color: {PALETTE['cyan']}; font-size: 12px;")
            card_layout.addWidget(target_lbl)

        if request.details:
            detail_lines = "\n".join(f"{k}: {v}" for k, v in request.details.items())
            details_lbl = QLabel(detail_lines)
            details_lbl.setWordWrap(True)
            details_lbl.setStyleSheet(f"color: {PALETTE['text_secondary']}; font-size: 11px;")
            card_layout.addWidget(details_lbl)

        root.addWidget(card, 1)

        btn_row = QHBoxLayout()
        btn_row.addStretch(1)

        deny_btn = QPushButton("Deny")
        deny_btn.setObjectName("DangerButton")
        deny_btn.clicked.connect(self.reject)
        btn_row.addWidget(deny_btn)

        approve_btn = QPushButton("Approve")
        approve_btn.setObjectName("PrimaryButton")
        approve_btn.clicked.connect(self.accept)
        btn_row.addWidget(approve_btn)

        root.addLayout(btn_row)


class ApprovalPromptBridge(QObject):
    """Marshals approval & one-time screenshot privacy dialogs from worker threads onto the Qt UI thread."""

    _prompt_requested = Signal(object, object, object)
    _privacy_requested = Signal(object, object)

    def __init__(
        self,
        parent_widget: Optional[QWidget] = None,
        on_privacy_accepted: Optional[Callable[[], None]] = None,
    ) -> None:
        super().__init__(parent_widget)
        self._parent_widget = parent_widget
        self._on_privacy_accepted = on_privacy_accepted
        self._prompt_requested.connect(self._show_dialog_on_ui_thread, Qt.QueuedConnection)
        self._privacy_requested.connect(self._show_privacy_on_ui_thread, Qt.QueuedConnection)

    def request_approval(self, request: ApprovalRequest) -> bool:
        done = threading.Event()
        result_holder: list[bool] = [False]
        self._prompt_requested.emit(request, done, result_holder)
        done.wait(timeout=120.0)
        return result_holder[0]

    def request_screenshot_privacy_consent(self) -> bool:
        done = threading.Event()
        result_holder: list[bool] = [False]
        self._privacy_requested.emit(done, result_holder)
        done.wait(timeout=120.0)
        return result_holder[0]

    @Slot(object, object, object)
    def _show_dialog_on_ui_thread(
        self,
        request: ApprovalRequest,
        done_event: threading.Event,
        result_holder: list[bool],
    ) -> None:
        try:
            dlg = ApprovalDialog(request, parent=self._parent_widget)
            result_holder[0] = dlg.exec() == QDialog.Accepted
        finally:
            done_event.set()

    @Slot(object, object)
    def _show_privacy_on_ui_thread(
        self,
        done_event: threading.Event,
        result_holder: list[bool],
    ) -> None:
        try:
            box = QMessageBox(self._parent_widget)
            box.setWindowTitle("CIPHER — Screenshot Privacy Notice")
            box.setIcon(QMessageBox.Information)
            box.setText(
                "When you ask CIPHER to inspect the screen, screenshots are sent to OpenAI "
                "using your API key.\n\n"
                "Excluded windows (such as password managers listed in Settings -> Security) "
                "are automatically blocked from capture, and a capture indicator is shown."
            )
            box.setStandardButtons(QMessageBox.Ok | QMessageBox.Cancel)
            accepted = box.exec() == QMessageBox.Ok
            result_holder[0] = accepted
            if accepted and self._on_privacy_accepted is not None:
                self._on_privacy_accepted()
        finally:
            done_event.set()
