"""In-process Qt worker thread orchestrator connecting Chat UI to CipherAgent."""

from __future__ import annotations

import threading

from PySide6.QtCore import QObject, QThread, Signal, Slot

from config import AIConfig
from core.agent import CipherAgent
from core.conversation import ConversationManager
from core.state import ChatMessage, CompanionState


class _AgentWorker(QObject):
    state_changed = Signal(object)  # CompanionState
    status_updated = Signal(str)
    stream_started = Signal()
    token_received = Signal(str)
    stream_finished = Signal()
    error_occurred = Signal(str, str)  # error_message, failed_prompt

    def __init__(self, agent: CipherAgent) -> None:
        super().__init__()
        self._agent = agent
        self._cancel_event = threading.Event()

    def request_cancel(self) -> None:
        self._cancel_event.set()

    @Slot(str)
    def handle_prompt(self, prompt: str) -> None:
        self._cancel_event.clear()
        result = self._agent.run_turn(
            user_prompt=prompt,
            cancel_event=self._cancel_event,
            on_state=self.state_changed.emit,
            on_status=self.status_updated.emit,
            on_stream_start=self.stream_started.emit,
            on_token=self.token_received.emit,
        )
        if not result.ok and not result.cancelled:
            self.error_occurred.emit(result.error_message, prompt)
        self.stream_finished.emit()


class AgentWorkerBridge(QObject):
    """Owns the background QThread for non-blocking AI agent execution."""

    _submit_to_worker = Signal(str)

    state_changed = Signal(object)
    status_updated = Signal(str)
    stream_started = Signal()
    token_received = Signal(str)
    stream_finished = Signal()
    error_occurred = Signal(str, str)

    def __init__(
        self,
        agent: CipherAgent,
        conversation: ConversationManager,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._agent = agent
        self._conversation = conversation
        self._thread = QThread(self)
        self._worker = _AgentWorker(agent)
        self._worker.moveToThread(self._thread)

        self._submit_to_worker.connect(self._worker.handle_prompt)
        self._worker.state_changed.connect(self.state_changed)
        self._worker.status_updated.connect(self.status_updated)
        self._worker.stream_started.connect(self.stream_started)
        self._worker.token_received.connect(self.token_received)
        self._worker.stream_finished.connect(self.stream_finished)
        self._worker.error_occurred.connect(self.error_occurred)

        self._thread.start()

    def submit_prompt(self, prompt: str) -> None:
        self._submit_to_worker.emit(prompt)

    def cancel(self) -> None:
        self._worker.request_cancel()

    @property
    def cancel_event(self) -> threading.Event:
        return self._worker._cancel_event

    def update_ai_config(self, ai_config: AIConfig) -> None:
        self._agent.update_config(ai_config)

    def load_initial_messages(self, limit: int = 100) -> list[ChatMessage]:
        return self._conversation.load_ui_messages(limit=limit)

    def clear_conversation(self) -> None:
        self._conversation.clear_active_conversation()

    def stop(self) -> None:
        self._worker.request_cancel()
        if self._thread.isRunning():
            self._thread.quit()
            self._thread.wait(3000)
