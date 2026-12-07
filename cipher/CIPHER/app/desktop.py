"""Floating, frameless, always-on-top draggable desktop host widget for CIPHER."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QAction, QGuiApplication, QMouseEvent
from PySide6.QtWidgets import QApplication, QMenu, QVBoxLayout, QWidget

from app.character import CipherCharacterWidget
from config import CharacterConfig, clamp_position_to_screens
from core.state import CompanionState


class CipherDesktopWidget(QWidget):
    """Top-level translucent floating robot window."""

    chat_requested = Signal()
    settings_requested = Signal()
    pause_toggled = Signal(bool)
    exit_requested = Signal()
    position_changed = Signal(int, int)

    def __init__(self, char_config: CharacterConfig, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._config = char_config
        self._automation_paused = False
        self._drag_origin_global: Optional[QPoint] = None
        self._window_origin: Optional[QPoint] = None
        self._dragging = False

        self.setWindowTitle("CIPHER")
        self.setWindowFlags(
            Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.Tool
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setFixedSize(char_config.size, char_config.size)
        self.setWindowOpacity(max(0.3, min(1.0, char_config.opacity)))
        self.setCursor(Qt.PointingHandCursor)
        self.setToolTip("CIPHER — Click to chat, right-click for options")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.character = CipherCharacterWidget(self)
        self.character.configure_animation(
            animations_enabled=char_config.animations_enabled,
            idle_float_enabled=char_config.idle_float_enabled,
            low_cpu_mode=char_config.low_cpu_mode,
        )
        layout.addWidget(self.character)

        self._build_context_menu()
        self.restore_or_default_position()

        app = QGuiApplication.instance()
        if app is not None:
            app.screenAdded.connect(lambda _s: self.ensure_on_screen())
            app.screenRemoved.connect(lambda _s: self.ensure_on_screen())

    def _build_context_menu(self) -> None:
        self._menu = QMenu(self)
        self._act_chat = QAction("Chat", self)
        self._act_chat.triggered.connect(self.chat_requested.emit)

        self._act_settings = QAction("Settings", self)
        self._act_settings.triggered.connect(self.settings_requested.emit)

        self._act_pause = QAction("Pause automation", self)
        self._act_pause.setCheckable(True)
        self._act_pause.toggled.connect(self._on_pause_toggled)

        self._act_exit = QAction("Exit", self)
        self._act_exit.triggered.connect(self.exit_requested.emit)

        self._menu.addAction(self._act_chat)
        self._menu.addAction(self._act_settings)
        self._menu.addAction(self._act_pause)
        self._menu.addSeparator()
        self._menu.addAction(self._act_exit)

    def _on_pause_toggled(self, checked: bool) -> None:
        self._automation_paused = checked
        self.character.set_automation_paused(checked)
        self.pause_toggled.emit(checked)

    def set_automation_paused(self, paused: bool) -> None:
        self._automation_paused = paused
        self.character.set_automation_paused(paused)
        self._act_pause.blockSignals(True)
        self._act_pause.setChecked(paused)
        self._act_pause.blockSignals(False)

    def set_state(self, state: CompanionState) -> None:
        self.character.set_state(state)

    def apply_character_config(self, char_config: CharacterConfig) -> None:
        self._config = char_config
        self.setFixedSize(char_config.size, char_config.size)
        self.setWindowOpacity(max(0.3, min(1.0, char_config.opacity)))
        self.character.configure_animation(
            animations_enabled=char_config.animations_enabled,
            idle_float_enabled=char_config.idle_float_enabled,
            low_cpu_mode=char_config.low_cpu_mode,
        )
        self.ensure_on_screen()

    def _screen_rects(self) -> list[tuple[int, int, int, int]]:
        screens = QGuiApplication.screens()
        rects = []
        for s in screens:
            g = s.availableGeometry()
            rects.append((g.x(), g.y(), g.width(), g.height()))
        return rects

    def restore_or_default_position(self) -> None:
        if self._config.pos_x is not None and self._config.pos_y is not None:
            x, y = clamp_position_to_screens(
                self._config.pos_x,
                self._config.pos_y,
                self.width(),
                self.height(),
                self._screen_rects(),
            )
            self.move(x, y)
            return
        self.reset_position()

    def reset_position(self) -> None:
        primary = QGuiApplication.primaryScreen()
        if primary is None:
            self.move(60, 60)
            return
        geom = primary.availableGeometry()
        x = geom.right() - self.width() - 36
        y = geom.bottom() - self.height() - 48
        cx, cy = clamp_position_to_screens(x, y, self.width(), self.height(), self._screen_rects())
        self.move(cx, cy)
        self.position_changed.emit(cx, cy)

    def ensure_on_screen(self) -> None:
        pos = self.pos()
        cx, cy = clamp_position_to_screens(
            pos.x(),
            pos.y(),
            self.width(),
            self.height(),
            self._screen_rects(),
        )
        if cx != pos.x() or cy != pos.y():
            self.move(cx, cy)
            self.position_changed.emit(cx, cy)

    def mousePressEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton:
            self._drag_origin_global = event.globalPosition().toPoint()
            self._window_origin = self.pos()
            self._dragging = False
            event.accept()
            return
        if event.button() == Qt.RightButton:
            self._menu.exec(event.globalPosition().toPoint())
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if (
            self._drag_origin_global is not None
            and self._window_origin is not None
            and (event.buttons() & Qt.LeftButton)
        ):
            delta = event.globalPosition().toPoint() - self._drag_origin_global
            threshold = max(5, QApplication.startDragDistance())
            if not self._dragging and delta.manhattanLength() >= threshold:
                self._dragging = True
                self.setCursor(Qt.ClosedHandCursor)
            if self._dragging:
                target = self._window_origin + delta
                cx, cy = clamp_position_to_screens(
                    target.x(),
                    target.y(),
                    self.width(),
                    self.height(),
                    self._screen_rects(),
                )
                self.move(cx, cy)
            event.accept()
            return
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:  # noqa: N802
        if event.button() == Qt.LeftButton and self._drag_origin_global is not None:
            was_dragging = self._dragging
            self._drag_origin_global = None
            self._window_origin = None
            self._dragging = False
            self.setCursor(Qt.PointingHandCursor)
            if was_dragging:
                pos = self.pos()
                self.position_changed.emit(pos.x(), pos.y())
            else:
                self.chat_requested.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)
