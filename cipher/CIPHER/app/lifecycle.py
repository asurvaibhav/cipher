"""Qt worker thread bridge for Phase 1 UI <-> backend communication."""

from __future__ import annotations

import threading
import time

from PySide6.QtCore import QObject, QThread, Signal, Slot

from core.lifecycle import LifecycleManager
from core.state import CompanionState

__all__ = ["LifecycleManager", "Phase1ChatBridge"]


class _Phase1Worker(QObject):
    """In-process worker thread handler for Phase 1 chat UI verification before the AI engine."""

    state_changed = Signal(object)  # CompanionState
    stream_started = Signal()
    token_received = Signal(str)
    stream_finished = Signal()
    error_occurred = Signal(str, str)  # error_message, failed_prompt

    def __init__(self) -> None:
        super().__init__()
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    @Slot(str, str)
    def handle_prompt(self, prompt: str, model_name: str) -> None:
        self._cancel_event.clear()
        self.state_changed.emit(CompanionState.THINKING)

        for _ in range(8):
            if self._cancel_event.is_set():
                self.state_changed.emit(CompanionState.IDLE)
                self.stream_finished.emit()
                return
            time.sleep(0.04)

        if prompt.strip().lower() == "/test-error":
            self.state_changed.emit(CompanionState.ERROR)
            self.error_occurred.emit(
                "Simulated Phase 1 error triggered via /test-error. Click Retry to test recovery.",
                prompt,
            )
            self.stream_finished.emit()
            return

        response_text = (
            f"**CIPHER Phase 1 Desktop Shell** is active (configured model: `{model_name}`).\n\n"
            "Your message was received asynchronously on the background worker thread:\n"
            f"> {prompt}\n\n"
            "- Gemini chat & tool execution will be connected in **Phase 2**.\n"
            "- Tip: Try `/test-error` to verify the error banner and **Retry** flow."
        )

        self.state_changed.emit(CompanionState.SPEAKING)
        self.stream_started.emit()

        words = response_text.split(" ")
        for idx, word in enumerate(words):
            if self._cancel_event.is_set():
                self.token_received.emit("\n\n*[Generation stopped by user]*")
                break
            chunk = word if idx == 0 else " " + word
            self.token_received.emit(chunk)
            time.sleep(0.015)

        self.stream_finished.emit()
        self.state_changed.emit(
            CompanionState.HAPPY if not self._cancel_event.is_set() else CompanionState.IDLE
        )


class Phase1ChatBridge(QObject):
    """Owns the background QThread for in-process UI <-> backend communication."""

    _submit_to_worker = Signal(str, str)

    state_changed = Signal(object)
    stream_started = Signal()
    token_received = Signal(str)
    stream_finished = Signal()
    error_occurred = Signal(str, str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._thread = QThread(self)
        self._worker = _Phase1Worker()
        self._worker.moveToThread(self._thread)

        self._submit_to_worker.connect(self._worker.handle_prompt)
        self._worker.state_changed.connect(self.state_changed)
        self._worker.stream_started.connect(self.stream_started)
        self._worker.token_received.connect(self.token_received)
        self._worker.stream_finished.connect(self.stream_finished)
        self._worker.error_occurred.connect(self.error_occurred)

        self._thread.start()

    def submit_prompt(self, prompt: str, model_name: str) -> None:
        self._submit_to_worker.emit(prompt, model_name)

    def cancel(self) -> None:
        self._worker.request_cancel()

    def stop(self) -> None:
        self._worker.request_cancel()
        if self._thread.isRunning():
            self._thread.quit()
            self._thread.wait(2000)
