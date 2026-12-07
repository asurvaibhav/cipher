"""System tray integration for CIPHER."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Signal
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QMenu, QSystemTrayIcon, QWidget

from app.character import render_cipher_icon
from core.state import CompanionState


class CipherTrayIcon(QSystemTrayIcon):
    """Background tray controller with Show, Chat, Settings, Pause, and Exit actions."""

    show_robot_requested = Signal()
    chat_requested = Signal()
    settings_requested = Signal()
    pause_toggled = Signal(bool)
    exit_requested = Signal()

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(render_cipher_icon(64, CompanionState.IDLE), parent)
        self.setToolTip("CIPHER — Personal AI Desktop Companion")

        self._menu = QMenu()
        self._act_show = QAction("Show Robot", self._menu)
        self._act_show.triggered.connect(self.show_robot_requested.emit)

        self._act_chat = QAction("Open Chat", self._menu)
        self._act_chat.triggered.connect(self.chat_requested.emit)

        self._act_settings = QAction("Settings", self._menu)
        self._act_settings.triggered.connect(self.settings_requested.emit)

        self._act_pause = QAction("Pause automation", self._menu)
        self._act_pause.setCheckable(True)
        self._act_pause.toggled.connect(self.pause_toggled.emit)

        self._act_exit = QAction("Exit", self._menu)
        self._act_exit.triggered.connect(self.exit_requested.emit)

        self._menu.addAction(self._act_show)
        self._menu.addAction(self._act_chat)
        self._menu.addAction(self._act_settings)
        self._menu.addAction(self._act_pause)
        self._menu.addSeparator()
        self._menu.addAction(self._act_exit)

        self.setContextMenu(self._menu)
        self.activated.connect(self._on_activated)

    def _on_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.chat_requested.emit()

    def set_automation_paused(self, paused: bool) -> None:
        self._act_pause.blockSignals(True)
        self._act_pause.setChecked(paused)
        self._act_pause.blockSignals(False)
        suffix = " (Paused)" if paused else ""
        self.setToolTip(f"CIPHER — Personal AI Desktop Companion{suffix}")

    def set_robot_visible(self, visible: bool) -> None:
        self._act_show.setText("Hide Robot" if visible else "Show Robot")

    def cleanup(self) -> None:
        self.hide()
