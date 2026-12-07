"""CIPHER native PySide6 Chat Window (dark navy/cyan theme, streaming, markdown, and optional PTT voice)."""

from __future__ import annotations

import html
import re
from typing import Optional

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QGuiApplication, QKeyEvent
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from app.character import render_cipher_icon
from app.theme import PALETTE
from config import ChatConfig, clamp_position_to_screens
from core.state import ChatMessage, ChatRole, CompanionState

try:
    import markdown as _md_lib
except ImportError:  # pragma: no cover
    _md_lib = None


def render_safe_markdown(text: str, enabled: bool = True) -> str:
    """Convert markdown text to safe HTML for QTextBrowser without allowing raw HTML tags."""
    escaped = html.escape(text or "")
    if not enabled:
        return f"<p style='white-space: pre-wrap; margin: 0;'>{escaped}</p>"

    if _md_lib is not None:
        body = _md_lib.markdown(
            escaped,
            extensions=["fenced_code", "tables", "nl2br", "sane_lists"],
        )
    else:
        body = _basic_markdown_to_html(escaped)

    return (
        "<style>"
        f"body {{ color: {PALETTE['text_primary']}; font-size: 13px; line-height: 1.45; }}"
        "p { margin: 0 0 6px 0; }"
        "p:last-child { margin-bottom: 0; }"
        f"code {{ background-color: #071224; color: {PALETTE['cyan']}; padding: 1px 4px; "
        "border-radius: 4px; font-family: Consolas, 'Cascadia Code', monospace; }}"
        f"pre {{ background-color: #061020; border: 1px solid {PALETTE['border']}; "
        "padding: 8px; border-radius: 6px; font-family: Consolas, 'Cascadia Code', monospace; "
        "white-space: pre-wrap; }}"
        f"a {{ color: {PALETTE['cyan']}; }}"
        "ul, ol { margin: 4px 0 6px 18px; }"
        "</style>"
        f"{body}"
    )


def _basic_markdown_to_html(escaped: str) -> str:
    def _code_block(match: re.Match[str]) -> str:
        inner = match.group(1).strip("\n")
        return f"<pre><code>{inner}</code></pre>"

    text = re.sub(r"```[a-zA-Z0-9_-]*\n([\s\S]*?)```", _code_block, escaped)
    text = re.sub(r"`([^`\n]+)`", r"<code>\1</code>", text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", text)
    paragraphs = [f"<p>{p.replace(chr(10), '<br>')}</p>" for p in text.split("\n\n") if p.strip()]
    return "".join(paragraphs) if paragraphs else f"<p>{text}</p>"


class _ComposerKeyFilter(QObject):
    """Submits on Enter, inserts newline on Shift+Enter."""

    submit_pressed = Signal()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802
        if event.type() == QEvent.KeyPress and isinstance(event, QKeyEvent):
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                if event.modifiers() & Qt.ShiftModifier:
                    return False
                self.submit_pressed.emit()
                return True
        return super().eventFilter(watched, event)


class _MessageBubble(QFrame):
    """Single chat message bubble with role badge, timestamp, markdown body, and copy action."""

    def __init__(self, message: ChatMessage, markdown_enabled: bool = True, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.message = message
        self._markdown_enabled = markdown_enabled

        is_user = message.role == ChatRole.USER
        bg = PALETTE["user_bubble"] if is_user else PALETTE["assistant_bubble"]
        if message.is_error:
            bg = PALETTE["error_bg"]
            border = PALETTE["error_border"]
        elif is_user:
            border = "#214A82"
        else:
            border = PALETTE["border"]

        self.setStyleSheet(
            f"_MessageBubble {{ background-color: {bg}; border: 1px solid {border}; border-radius: 10px; }}"
        )

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(4)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        role_text = "You" if is_user else ("CIPHER (Error)" if message.is_error else "CIPHER")
        role_color = PALETTE["text_secondary"] if is_user else (
            PALETTE["error_text"] if message.is_error else PALETTE["cyan"]
        )
        role_lbl = QLabel(role_text)
        role_lbl.setStyleSheet(f"color: {role_color}; font-weight: 700; font-size: 12px;")
        header.addWidget(role_lbl)

        time_lbl = QLabel(message.local_time_str())
        time_lbl.setStyleSheet(f"color: {PALETTE['text_muted']}; font-size: 11px;")
        header.addWidget(time_lbl)
        header.addStretch(1)

        self._copy_btn: Optional[QPushButton] = None
        if not is_user:
            self._copy_btn = QPushButton("Copy")
            self._copy_btn.setCursor(Qt.PointingHandCursor)
            self._copy_btn.setStyleSheet(
                f"QPushButton {{ padding: 2px 8px; font-size: 11px; border-radius: 5px; "
                f"background-color: {PALETTE['bg_surface']}; }}"
            )
            self._copy_btn.clicked.connect(self._copy_content)
            header.addWidget(self._copy_btn)

        outer.addLayout(header)

        self._body = QTextBrowser()
        self._body.setOpenExternalLinks(False)
        self._body.setFrameShape(QFrame.NoFrame)
        self._body.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._body.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self._body.setStyleSheet("background: transparent; border: none; padding: 0;")
        self._body.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Minimum)
        self._body.document().contentsChanged.connect(self._sync_height)
        outer.addWidget(self._body)

        self.set_content(message.content)

    def set_content(self, content: str) -> None:
        self.message.content = content
        self._body.setHtml(render_safe_markdown(content, enabled=self._markdown_enabled))
        self._sync_height()

    def _sync_height(self) -> None:
        doc = self._body.document()
        width = max(180, self._body.viewport().width() or 320)
        doc.setTextWidth(width)
        height = int(doc.size().height()) + 6
        self._body.setFixedHeight(max(24, height))

    def resizeEvent(self, event) -> None:  # noqa: N802
        super().resizeEvent(event)
        self._sync_height()

    def _copy_content(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self.message.content)
        if self._copy_btn is not None:
            self._copy_btn.setText("Copied")
            QTimer.singleShot(1400, lambda: self._copy_btn and self._copy_btn.setText("Copy"))


class CipherChatWindow(QWidget):
    """Compact & expandable native PySide6 chat interface for CIPHER."""

    send_requested = Signal(str)
    stop_requested = Signal()
    retry_requested = Signal(str)
    clear_requested = Signal()
    settings_requested = Signal()
    expanded_changed = Signal(bool)
    ptt_pressed = Signal()
    ptt_released = Signal()

    def __init__(self, chat_config: ChatConfig, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._config = chat_config
        self._expanded = chat_config.expanded
        self._is_busy = False
        self._last_failed_prompt: str = ""
        self._messages: list[ChatMessage] = []
        self._bubbles: list[_MessageBubble] = []
        self._streaming_bubble: Optional[_MessageBubble] = None
        self._thinking_step = 0
        self._status_base_text = "CIPHER is thinking"

        self.setWindowTitle("CIPHER — Chat")
        self.setWindowIcon(render_cipher_icon(64))
        self.setWindowFlags(Qt.Window | Qt.WindowStaysOnTopHint)
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.setStyleSheet(f"CipherChatWindow {{ background-color: {PALETTE['bg_deep']}; }}")

        self._thinking_timer = QTimer(self)
        self._thinking_timer.setInterval(380)
        self._thinking_timer.timeout.connect(self._tick_thinking_indicator)

        self._build_ui()
        self._apply_size_mode(self._expanded)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(12, 10, 12, 12)
        root.setSpacing(8)

        header = QFrame()
        header.setObjectName("Card")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(10, 8, 10, 8)
        header_layout.setSpacing(8)

        title = QLabel("CIPHER")
        title.setStyleSheet(f"color: {PALETTE['cyan']}; font-size: 15px; font-weight: 800; letter-spacing: 0.8px;")
        header_layout.addWidget(title)

        self._status_badge = QLabel("Idle")
        self._status_badge.setStyleSheet(
            f"color: {PALETTE['text_secondary']}; background-color: {PALETTE['bg_surface']}; "
            f"border: 1px solid {PALETTE['border']}; border-radius: 6px; padding: 2px 8px; font-size: 11px;"
        )
        header_layout.addWidget(self._status_badge)
        header_layout.addStretch(1)

        self._expand_btn = QPushButton("Expand" if not self._expanded else "Compact")
        self._expand_btn.setCursor(Qt.PointingHandCursor)
        self._expand_btn.clicked.connect(self.toggle_expanded)
        header_layout.addWidget(self._expand_btn)

        self._clear_btn = QPushButton("Clear")
        self._clear_btn.setCursor(Qt.PointingHandCursor)
        self._clear_btn.clicked.connect(self._on_clear_clicked)
        header_layout.addWidget(self._clear_btn)

        self._settings_btn = QPushButton("Settings")
        self._settings_btn.setCursor(Qt.PointingHandCursor)
        self._settings_btn.clicked.connect(self.settings_requested.emit)
        header_layout.addWidget(self._settings_btn)

        root.addWidget(header)

        self._scroll = QScrollArea()
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.NoFrame)
        self._scroll.setStyleSheet(
            f"QScrollArea {{ background-color: {PALETTE['bg_panel']}; "
            f"border: 1px solid {PALETTE['border']}; border-radius: 10px; }}"
        )

        self._messages_container = QWidget()
        self._messages_container.setStyleSheet("background: transparent;")
        self._messages_layout = QVBoxLayout(self._messages_container)
        self._messages_layout.setContentsMargins(10, 10, 10, 10)
        self._messages_layout.setSpacing(8)
        self._messages_layout.addStretch(1)

        self._scroll.setWidget(self._messages_container)
        root.addWidget(self._scroll, 1)

        self._listening_banner = QLabel("Listening (microphone active — release Talk to transcribe)...")
        self._listening_banner.setStyleSheet(
            f"color: {PALETTE['cyan']}; background-color: {PALETTE['bg_surface']}; "
            f"border: 1px solid {PALETTE['cyan_soft']}; border-radius: 6px; padding: 4px 8px; font-size: 12px;"
        )
        self._listening_banner.hide()
        root.addWidget(self._listening_banner)

        self._thinking_lbl = QLabel("CIPHER is thinking...")
        self._thinking_lbl.setStyleSheet(
            f"color: {PALETTE['cyan']}; font-size: 12px; padding: 2px 6px;"
        )
        self._thinking_lbl.hide()
        root.addWidget(self._thinking_lbl)

        self._error_banner = QFrame()
        self._error_banner.setStyleSheet(
            f"QFrame {{ background-color: {PALETTE['error_bg']}; "
            f"border: 1px solid {PALETTE['error_border']}; border-radius: 8px; }}"
        )
        err_layout = QHBoxLayout(self._error_banner)
        err_layout.setContentsMargins(10, 6, 10, 6)
        self._error_text = QLabel("")
        self._error_text.setWordWrap(True)
        self._error_text.setStyleSheet(f"color: {PALETTE['error_text']}; font-size: 12px;")
        err_layout.addWidget(self._error_text, 1)

        self._retry_btn = QPushButton("Retry")
        self._retry_btn.setObjectName("DangerButton")
        self._retry_btn.setCursor(Qt.PointingHandCursor)
        self._retry_btn.clicked.connect(self._on_retry_clicked)
        err_layout.addWidget(self._retry_btn)

        self._dismiss_err_btn = QPushButton("Dismiss")
        self._dismiss_err_btn.clicked.connect(self.hide_error)
        err_layout.addWidget(self._dismiss_err_btn)
        self._error_banner.hide()
        root.addWidget(self._error_banner)

        composer_card = QFrame()
        composer_card.setObjectName("Card")
        comp_layout = QHBoxLayout(composer_card)
        comp_layout.setContentsMargins(8, 8, 8, 8)
        comp_layout.setSpacing(8)

        self._input = QPlainTextEdit()
        self._input.setPlaceholderText("Message CIPHER... (Enter to send, Shift+Enter for newline)")
        self._input.setFixedHeight(64)
        self._key_filter = _ComposerKeyFilter(self._input)
        self._key_filter.submit_pressed.connect(self._on_send_clicked)
        self._input.installEventFilter(self._key_filter)
        comp_layout.addWidget(self._input, 1)

        btn_col = QVBoxLayout()
        btn_col.setSpacing(4)

        top_row = QHBoxLayout()
        top_row.setSpacing(4)

        self._send_btn = QPushButton("Send")
        self._send_btn.setObjectName("PrimaryButton")
        self._send_btn.setCursor(Qt.PointingHandCursor)
        self._send_btn.clicked.connect(self._on_send_clicked)
        top_row.addWidget(self._send_btn)

        self._ptt_btn = QPushButton("Talk")
        self._ptt_btn.setCursor(Qt.PointingHandCursor)
        self._ptt_btn.setToolTip("Enable Voice in Settings -> Memory & Voice to use push-to-talk")
        self._ptt_btn.setEnabled(False)
        self._ptt_btn.pressed.connect(self.ptt_pressed.emit)
        self._ptt_btn.released.connect(self.ptt_released.emit)
        top_row.addWidget(self._ptt_btn)
        btn_col.addLayout(top_row)

        self._stop_btn = QPushButton("Stop")
        self._stop_btn.setObjectName("DangerButton")
        self._stop_btn.setCursor(Qt.PointingHandCursor)
        self._stop_btn.setEnabled(False)
        self._stop_btn.clicked.connect(self._on_stop_clicked)
        btn_col.addWidget(self._stop_btn)

        comp_layout.addLayout(btn_col)
        root.addWidget(composer_card)

    def set_voice_controls(self, enabled: bool, audio_available: bool) -> None:
        ready = enabled and audio_available
        self._ptt_btn.setEnabled(ready)
        if not enabled:
            self._ptt_btn.setToolTip("Voice disabled (enable in Settings -> Memory & Voice)")
        elif not audio_available:
            self._ptt_btn.setToolTip("Audio input unavailable (text chat works normally)")
        else:
            self._ptt_btn.setToolTip("Hold to speak (push-to-talk)")

    def _apply_size_mode(self, expanded: bool) -> None:
        self._expanded = expanded
        if expanded:
            self.resize(self._config.expanded_width, self._config.expanded_height)
            self._expand_btn.setText("Compact")
        else:
            self.resize(self._config.compact_width, self._config.compact_height)
            self._expand_btn.setText("Expand")

    def toggle_expanded(self) -> None:
        self._apply_size_mode(not self._expanded)
        self.expanded_changed.emit(self._expanded)
        self._ensure_on_screen()

    def position_near_anchor(self, anchor_pos: QPoint, anchor_size: int) -> None:
        x = anchor_pos.x() - self.width() - 14
        if x < 12:
            x = anchor_pos.x() + anchor_size + 14
        y = anchor_pos.y() + anchor_size - self.height()
        screens = [
            (s.availableGeometry().x(), s.availableGeometry().y(), s.availableGeometry().width(), s.availableGeometry().height())
            for s in QGuiApplication.screens()
        ]
        cx, cy = clamp_position_to_screens(x, y, self.width(), self.height(), screens)
        self.move(cx, cy)

    def _ensure_on_screen(self) -> None:
        screens = [
            (s.availableGeometry().x(), s.availableGeometry().y(), s.availableGeometry().width(), s.availableGeometry().height())
            for s in QGuiApplication.screens()
        ]
        pos = self.pos()
        cx, cy = clamp_position_to_screens(pos.x(), pos.y(), self.width(), self.height(), screens)
        self.move(cx, cy)

    def set_companion_state(self, state: CompanionState) -> None:
        labels = {
            CompanionState.IDLE: "Idle",
            CompanionState.LISTENING: "Listening",
            CompanionState.THINKING: "Thinking",
            CompanionState.SPEAKING: "Speaking",
            CompanionState.HAPPY: "Ready",
            CompanionState.ERROR: "Error",
            CompanionState.SLEEPING: "Sleeping",
        }
        self._status_badge.setText(labels.get(state, state.value.title()))
        self._listening_banner.setVisible(state == CompanionState.LISTENING)

    def set_status_text(self, text: str) -> None:
        cleaned = text.strip().rstrip(".")
        self._status_base_text = cleaned or "CIPHER is thinking"
        if self._is_busy:
            self._thinking_lbl.setText(f"{self._status_base_text}...")

    def set_busy(self, busy: bool) -> None:
        self._is_busy = busy
        self._send_btn.setEnabled(not busy)
        self._stop_btn.setEnabled(busy)
        if busy:
            self._thinking_step = 0
            self._thinking_lbl.setText(f"{self._status_base_text}.")
            self._thinking_lbl.show()
            if not self._thinking_timer.isActive():
                self._thinking_timer.start()
        else:
            self._thinking_timer.stop()
            self._status_base_text = "CIPHER is thinking"
            self._thinking_lbl.hide()

    def _tick_thinking_indicator(self) -> None:
        self._thinking_step = (self._thinking_step + 1) % 3
        dots = "." * (self._thinking_step + 1)
        self._thinking_lbl.setText(f"{self._status_base_text}{dots}")

    def load_history(self, messages: list[ChatMessage]) -> None:
        self.clear_conversation()
        for msg in messages:
            self.add_message(msg)

    def add_message(self, message: ChatMessage) -> _MessageBubble:
        self._messages.append(message)
        bubble = _MessageBubble(message, markdown_enabled=self._config.markdown_enabled)
        self._bubbles.append(bubble)
        insert_idx = max(0, self._messages_layout.count() - 1)
        self._messages_layout.insertWidget(insert_idx, bubble)
        self._scroll_to_bottom()
        return bubble

    def submit_external_prompt(self, text: str) -> None:
        """Used by Voice push-to-talk transcripts to submit cleanly as a user message."""
        cleaned = text.strip()
        if not cleaned or self._is_busy:
            return
        self.hide_error()
        self.add_message(ChatMessage(role=ChatRole.USER, content=cleaned))
        self.set_busy(True)
        self.send_requested.emit(cleaned)

    def begin_assistant_stream(self) -> _MessageBubble:
        msg = ChatMessage(role=ChatRole.ASSISTANT, content="", is_streaming=True)
        self._streaming_bubble = self.add_message(msg)
        return self._streaming_bubble

    def append_assistant_token(self, token: str) -> None:
        if self._streaming_bubble is None:
            self.begin_assistant_stream()
        assert self._streaming_bubble is not None
        new_content = self._streaming_bubble.message.content + token
        self._streaming_bubble.set_content(new_content)
        self._scroll_to_bottom()

    def finish_assistant_stream(self) -> None:
        if self._streaming_bubble is not None:
            self._streaming_bubble.message.is_streaming = False
            self._streaming_bubble = None
        self.set_busy(False)

    def show_error(self, error_message: str, failed_prompt: str = "") -> None:
        self._last_failed_prompt = failed_prompt
        self._error_text.setText(error_message)
        self._retry_btn.setVisible(bool(failed_prompt))
        self._error_banner.show()

    def hide_error(self) -> None:
        self._error_banner.hide()
        self._error_text.setText("")

    def clear_conversation(self) -> None:
        self._messages.clear()
        for bubble in self._bubbles:
            self._messages_layout.removeWidget(bubble)
            bubble.deleteLater()
        self._bubbles.clear()
        self._streaming_bubble = None
        self.hide_error()

    def message_count(self) -> int:
        return len(self._messages)

    def _scroll_to_bottom(self) -> None:
        QTimer.singleShot(
            0,
            lambda: self._scroll.verticalScrollBar().setValue(
                self._scroll.verticalScrollBar().maximum()
            ),
        )

    def _on_send_clicked(self) -> None:
        if self._is_busy:
            return
        text = self._input.toPlainText().strip()
        if not text:
            return
        self.hide_error()
        self._input.clear()
        self.add_message(ChatMessage(role=ChatRole.USER, content=text))
        self.set_busy(True)
        self.send_requested.emit(text)

    def _on_stop_clicked(self) -> None:
        self.stop_requested.emit()

    def _on_retry_clicked(self) -> None:
        if self._last_failed_prompt and not self._is_busy:
            prompt = self._last_failed_prompt
            self.hide_error()
            self.set_busy(True)
            self.retry_requested.emit(prompt)

    def _on_clear_clicked(self) -> None:
        self.clear_conversation()
        self.clear_requested.emit()

    def closeEvent(self, event: QCloseEvent) -> None:  # noqa: N802
        event.ignore()
        self.hide()
