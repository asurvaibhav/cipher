"""CIPHER — Personal AI Desktop Companion entry point."""

from __future__ import annotations

import logging
import signal
import sys
import threading
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QApplication, QMessageBox, QSystemTrayIcon

from app.chat import CipherChatWindow
from app.desktop import CipherDesktopWidget
from app.settings import CipherSettingsDialog
from app.single_instance import SingleInstanceController
from app.startup import WindowsStartupManager
from app.theme import GLOBAL_STYLESHEET
from app.tray import CipherTrayIcon
from computer.browser import BrowserController, register_browser_tools
from computer.computer_use import ComputerUseRunner, register_computer_use_tools
from computer.desktop_control import register_desktop_tools
from computer.keyboard import KeyboardController
from computer.mouse import MouseController
from computer.screenshots import ScreenshotController
from computer.windows_apps import ScriptRegistry, WindowsAppController
from config import AppConfig, ConfigManager
from core.agent import CipherAgent
from core.conversation import ConversationManager
from core.lifecycle import LifecycleManager
from core.memory import MemoryManager
from core.orchestrator import AgentWorkerBridge
from core.state import CompanionState
from core.tool_registry import ToolRegistry, register_phase2_memory_tools, register_phase5_memory_tools
from database.storage import SQLiteStorage
from integrations.base import ConnectorRegistry
from integrations.drive import GoogleDriveConnector, register_drive_tools
from integrations.extensibility import ExtensibleConnectorManager
from integrations.github import GitHubConnector, register_github_tools
from integrations.gmail import GmailConnector, register_gmail_tools
from integrations.google_auth import GoogleOAuthManager
from integrations.google_calendar import GoogleCalendarConnector, register_calendar_tools
from security.approval import ApprovalPromptBridge
from security.audit import AuditLogger
from security.credentials import CredentialStore
from security.emergency_stop import EmergencyStopController
from security.logging_filter import configure_logging
from security.permissions import PermissionManager
from voice.manager import VoiceController
from voice.stt_tts import OpenAISpeechClient


class _UiDispatch(QObject):
    """Thread-safe signal helper for cross-thread UI notifications."""

    emergency_stopped = Signal()
    capture_indicator = Signal(bool)
    connectors_updated = Signal()
    voice_state = Signal(object)
    voice_transcript = Signal(str)
    voice_error = Signal(str)


class CipherApplication:
    """Coordinates UI, AI engine, SQLite memory, permissions, computer control, connectors, and optional voice."""

    def __init__(self, config_manager: ConfigManager, app: QApplication) -> None:
        self.app = app
        self.config_manager = config_manager
        self.config: AppConfig = config_manager.load()
        self.logger = configure_logging(config_manager.logs_dir, self.config.general.log_level)
        self.startup_manager = WindowsStartupManager()
        self.lifecycle = LifecycleManager()
        self.credentials = CredentialStore()
        self.storage = SQLiteStorage(config_manager.db_path)
        self.memory = MemoryManager(self.storage)
        self.memory.prune_expired(self.config.memory.retention_days)

        self.audit = AuditLogger(config_manager.logs_dir / "audit.jsonl")
        self.permissions = PermissionManager(
            audit=self.audit,
            allowlisted_apps=self.config.security.allowlisted_apps,
            data_dir=config_manager.data_dir,
        )

        self.desktop = CipherDesktopWidget(self.config.character)
        self.chat = CipherChatWindow(self.config.chat)
        self.settings = CipherSettingsDialog(self.config, config_manager.logs_dir)
        self.tray = CipherTrayIcon()

        self._ui_dispatch = _UiDispatch()
        self._ui_dispatch.emergency_stopped.connect(self._handle_emergency_stop_on_ui, Qt.QueuedConnection)
        self._ui_dispatch.capture_indicator.connect(self._handle_capture_indicator, Qt.QueuedConnection)
        self._ui_dispatch.connectors_updated.connect(self._refresh_connectors_ui, Qt.QueuedConnection)
        self._ui_dispatch.voice_state.connect(self._set_state, Qt.QueuedConnection)
        self._ui_dispatch.voice_transcript.connect(self._on_voice_transcript, Qt.QueuedConnection)
        self._ui_dispatch.voice_error.connect(lambda err: self.chat.show_error(err), Qt.QueuedConnection)

        self.approval_bridge = ApprovalPromptBridge(
            parent_widget=self.chat,
            on_privacy_accepted=self._on_privacy_consent_accepted,
        )
        self.permissions.set_approval_callback(self.approval_bridge.request_approval)

        # Computer & Browser automation controllers (Phase 3)
        self.screenshots = ScreenshotController(
            permissions=self.permissions,
            excluded_windows=self.config.security.excluded_windows,
            privacy_accepted=self.config.security.screenshot_privacy_notice_accepted,
            on_privacy_consent_needed=self.approval_bridge.request_screenshot_privacy_consent,
            on_capture_indicator=self._ui_dispatch.capture_indicator.emit,
        )
        self.mouse = MouseController(self.permissions)
        self.keyboard = KeyboardController(self.permissions)
        self.scripts = ScriptRegistry()
        self.windows_apps = WindowsAppController(self.permissions, script_registry=self.scripts)
        self.browser = BrowserController(
            profile_dir=config_manager.browser_profile_dir,
            permissions=self.permissions,
            headless=False,
        )
        self.computer_use = ComputerUseRunner(
            permissions=self.permissions,
            screenshots=self.screenshots,
            mouse=self.mouse,
            keyboard=self.keyboard,
        )

        self.emergency_stop = EmergencyStopController(
            hotkey_str=self.config.security.emergency_stop_hotkey,
            on_trigger=self._on_emergency_hotkey_triggered,
        )

        # External Service Connectors (Phase 4 & 5 extensibility)
        self.google_oauth = GoogleOAuthManager(self.credentials)
        self.connectors = ConnectorRegistry()
        self.extensible_connectors = ExtensibleConnectorManager(self.connectors)
        self.gmail = GmailConnector(self.credentials, self.storage, self.permissions, self.google_oauth)
        self.google_calendar = GoogleCalendarConnector(
            self.credentials, self.storage, self.permissions, self.google_oauth
        )
        self.drive = GoogleDriveConnector(self.credentials, self.storage, self.permissions, self.google_oauth)
        self.github = GitHubConnector(self.credentials, self.storage, self.permissions)
        for conn in (self.gmail, self.google_calendar, self.drive, self.github):
            self.connectors.register(conn)

        # Optional Voice Controller (Phase 5 — never required to start)
        self.speech_client = OpenAISpeechClient(self.credentials)
        self.voice = VoiceController(
            voice_config=self.config.voice,
            speech_client=self.speech_client,
            on_state=self._ui_dispatch.voice_state.emit,
            on_transcript=self._ui_dispatch.voice_transcript.emit,
            on_error=self._ui_dispatch.voice_error.emit,
        )
        self.chat.set_voice_controls(self.config.voice.enabled, self.voice.audio_available)

        self.conversation = ConversationManager(
            storage=self.storage,
            persist_enabled=self.config.memory.store_conversations,
        )
        self.tools = ToolRegistry()
        register_phase2_memory_tools(self.tools, self.memory)
        register_phase5_memory_tools(self.tools, self.memory)
        register_desktop_tools(self.tools, self.screenshots, self.mouse, self.keyboard, self.windows_apps)
        register_browser_tools(self.tools, self.browser)
        register_gmail_tools(self.tools, self.gmail)
        register_calendar_tools(self.tools, self.google_calendar)
        register_drive_tools(self.tools, self.drive)
        register_github_tools(self.tools, self.github)

        self.agent = CipherAgent(
            ai_config=self.config.ai,
            credentials=self.credentials,
            conversation=self.conversation,
            memory=self.memory,
            tools=self.tools,
        )
        self.bridge = AgentWorkerBridge(self.agent, self.conversation)
        register_computer_use_tools(
            self.tools,
            self.computer_use,
            self.credentials,
            model_id_getter=lambda: self.config.ai.model,
            cancel_event_getter=lambda: self.bridge.cancel_event,
        )
        self._last_assistant_reply = ""

        self._happy_reset_timer = QTimer()
        self._happy_reset_timer.setSingleShot(True)
        self._happy_reset_timer.setInterval(2200)
        self._happy_reset_timer.timeout.connect(lambda: self._set_state(CompanionState.IDLE))

        self._wire_signals()
        self._sync_paused_state(self.config.security.automation_paused, save=False)

        history = self.bridge.load_initial_messages(limit=100)
        if history:
            self.chat.load_history(history)

    def _wire_signals(self) -> None:
        self.desktop.chat_requested.connect(self.toggle_chat)
        self.desktop.settings_requested.connect(self.open_settings)
        self.desktop.pause_toggled.connect(lambda paused: self._sync_paused_state(paused, save=True))
        self.desktop.exit_requested.connect(self.quit)
        self.desktop.position_changed.connect(self._on_position_changed)

        self.chat.send_requested.connect(self._on_chat_send)
        self.chat.retry_requested.connect(self._on_chat_send)
        self.chat.stop_requested.connect(self._on_stop_clicked)
        self.chat.clear_requested.connect(self.bridge.clear_conversation)
        self.chat.settings_requested.connect(self.open_settings)
        self.chat.expanded_changed.connect(self._on_chat_expanded_changed)
        self.chat.ptt_pressed.connect(self.voice.begin_push_to_talk)
        self.chat.ptt_released.connect(self.voice.end_push_to_talk)

        self.bridge.state_changed.connect(self._on_worker_state_changed)
        self.bridge.status_updated.connect(self.chat.set_status_text)
        self.bridge.stream_started.connect(self._on_stream_started)
        self.bridge.token_received.connect(self._on_token_received)
        self.bridge.stream_finished.connect(self._on_stream_finished)
        self.bridge.error_occurred.connect(self.chat.show_error)

        self.settings.settings_saved.connect(self._on_settings_saved)
        self.settings.reset_position_requested.connect(self.desktop.reset_position)
        self.settings.api_key_submitted.connect(self._on_api_key_submitted)
        self.settings.api_key_cleared.connect(self._on_api_key_cleared)
        self.settings.clear_memory_requested.connect(self._on_clear_memory)
        self.settings.prune_memory_requested.connect(self._on_prune_memory)
        self.settings.reset_emergency_stop_requested.connect(self._on_reset_emergency_stop)
        self.settings.refresh_audit_requested.connect(self._refresh_audit_log_view)
        self.settings.clear_audit_requested.connect(self._clear_audit_log)

        self.settings.google_client_id_submitted.connect(self._on_google_client_id_submitted)
        self.settings.github_token_submitted.connect(self._on_github_token_submitted)
        self.settings.connector_connect_requested.connect(self._on_connector_connect)
        self.settings.connector_disconnect_requested.connect(self._on_connector_disconnect)
        self.settings.connector_revoke_requested.connect(self._on_connector_revoke)
        self.settings.connector_write_toggled.connect(self._on_connector_write_toggled)

        self.tray.show_robot_requested.connect(self.toggle_robot_visibility)
        self.tray.chat_requested.connect(self.open_chat)
        self.tray.settings_requested.connect(self.open_settings)
        self.tray.pause_toggled.connect(lambda paused: self._sync_paused_state(paused, save=True))
        self.tray.exit_requested.connect(self.quit)

        self.lifecycle.register("stop_emergency_hotkey", self.emergency_stop.stop)
        self.lifecycle.register("stop_voice", self.voice.shutdown)
        self.lifecycle.register("stop_workers", self.bridge.stop)
        self.lifecycle.register("close_browser", self.browser.close)
        self.lifecycle.register("save_config", lambda: self.config_manager.save(self.config))
        self.lifecycle.register("flush_db", self.storage.close)
        self.lifecycle.register("cleanup_tray", self.tray.cleanup)

        self.app.aboutToQuit.connect(self.lifecycle.shutdown)

    def start(self, force_minimized: bool = False) -> None:
        self.emergency_stop.start()
        if QSystemTrayIcon.isSystemTrayAvailable():
            self.tray.show()
        start_min = force_minimized or self.config.general.start_minimized_to_tray
        if not start_min:
            self.desktop.show()
            self.tray.set_robot_visible(True)
        else:
            self.tray.set_robot_visible(False)
        if self.config.general.launch_on_startup:
            self.startup_manager.sync(
                enabled=True,
                start_minimized=self.config.general.start_minimized_to_tray,
            )
        if self.storage.recovered_from_corruption:
            self.logger.warning("SQLite database corruption detected at startup; backed up old DB and recreated.")
        self.logger.info("CIPHER started (model=%s, audio=%s)", self.config.ai.model, self.voice.audio_available)

    def activate_from_second_instance(self) -> None:
        if not self.desktop.isVisible():
            self.desktop.show()
            self.tray.set_robot_visible(True)
        self.open_chat()

    def toggle_robot_visibility(self) -> None:
        visible = self.desktop.isVisible()
        self.desktop.setVisible(not visible)
        self.tray.set_robot_visible(not visible)

    def toggle_chat(self) -> None:
        if self.chat.isVisible():
            self.chat.hide()
        else:
            self.open_chat()

    def open_chat(self) -> None:
        if not self.chat.isVisible():
            self.chat.position_near_anchor(self.desktop.pos(), self.desktop.width())
        self.chat.show()
        self.chat.raise_()
        self.chat.activateWindow()

    def open_settings(self) -> None:
        self.settings.load_config(self.config)
        self.settings.set_key_status(self.credentials.get_gemini_key_status())
        self.settings.set_memory_stats(self.memory.get_stats())
        self.settings.set_audio_available(self.voice.audio_available)
        self.settings.set_emergency_stop_active(self.permissions.is_emergency_stopped())
        self._refresh_connectors_ui()
        self._refresh_audit_log_view()
        self.settings.show()
        self.settings.raise_()
        self.settings.activateWindow()

    @Slot()
    def _refresh_connectors_ui(self) -> None:
        self.settings.set_connector_statuses(self.extensible_connectors.list_statuses_with_extensions())

    def _on_google_client_id_submitted(self, client_id: str) -> None:
        try:
            self.google_oauth.set_client_config(client_id)
            self.logger.info("Stored Google OAuth Client ID.")
        except Exception as exc:
            QMessageBox.warning(self.settings, "CIPHER — Google OAuth", str(exc))

    def _on_github_token_submitted(self, token: str) -> None:
        try:
            self.github.set_token(token)
            self._on_connector_connect("github", self.github.write_enabled)
        except Exception as exc:
            QMessageBox.warning(self.settings, "CIPHER — GitHub", str(exc))

    def _on_connector_connect(self, connector_name: str, write_enabled: bool) -> None:
        conn = self.connectors.get(connector_name)
        if conn is None:
            return
        conn.set_write_enabled(write_enabled)

        def _worker() -> None:
            conn.connect()
            self._ui_dispatch.connectors_updated.emit()

        threading.Thread(target=_worker, name=f"cipher-connect-{connector_name}", daemon=True).start()

    def _on_connector_disconnect(self, connector_name: str) -> None:
        conn = self.connectors.get(connector_name)
        if conn is not None:
            conn.disconnect()
            self._refresh_connectors_ui()

    def _on_connector_revoke(self, connector_name: str) -> None:
        conn = self.connectors.get(connector_name)
        if conn is not None:
            conn.revoke()
            self._refresh_connectors_ui()

    def _on_connector_write_toggled(self, connector_name: str, write_enabled: bool) -> None:
        conn = self.connectors.get(connector_name)
        if conn is not None:
            conn.set_write_enabled(write_enabled)

    def _on_privacy_consent_accepted(self) -> None:
        self.config.security.screenshot_privacy_notice_accepted = True
        self.screenshots.set_privacy_accepted(True)
        self.config_manager.save(self.config)

    def _on_emergency_hotkey_triggered(self) -> None:
        self.permissions.trigger_emergency_stop()
        self.voice.interrupt_speech()
        self.bridge.cancel()
        self._ui_dispatch.emergency_stopped.emit()

    @Slot()
    def _handle_emergency_stop_on_ui(self) -> None:
        self._sync_paused_state(True, save=True)
        self._set_state(CompanionState.ERROR)
        self.settings.set_emergency_stop_active(True)
        self.chat.show_error("Emergency stop activated! All automation is paused and active tasks were cancelled.")

    @Slot(bool)
    def _handle_capture_indicator(self, capturing: bool) -> None:
        if capturing:
            self.chat.set_status_text("Capturing screen")
        else:
            self.chat.set_status_text("CIPHER is thinking")

    def _on_reset_emergency_stop(self) -> None:
        self.permissions.reset_emergency_stop()
        self.settings.set_emergency_stop_active(False)
        self._set_state(CompanionState.IDLE)

    def _refresh_audit_log_view(self) -> None:
        self.settings.set_audit_entries(self.audit.read_recent(120))

    def _clear_audit_log(self) -> None:
        self.audit.clear()
        self._refresh_audit_log_view()

    def _on_position_changed(self, x: int, y: int) -> None:
        self.config.character.pos_x = x
        self.config.character.pos_y = y
        self.config_manager.save(self.config)

    def _on_chat_expanded_changed(self, expanded: bool) -> None:
        self.config.chat.expanded = expanded
        self.config_manager.save(self.config)

    def _on_chat_send(self, prompt: str) -> None:
        self._happy_reset_timer.stop()
        self.voice.interrupt_speech()
        self.bridge.submit_prompt(prompt)

    def _on_stop_clicked(self) -> None:
        self.voice.interrupt_speech()
        self.bridge.cancel()

    @Slot(str)
    def _on_voice_transcript(self, transcript: str) -> None:
        self.open_chat()
        self.chat.submit_external_prompt(transcript)

    def _on_stream_started(self) -> None:
        self._last_assistant_reply = ""
        self.chat.begin_assistant_stream()

    def _on_token_received(self, token: str) -> None:
        self._last_assistant_reply += token
        self.chat.append_assistant_token(token)

    def _on_stream_finished(self) -> None:
        self.chat.finish_assistant_stream()
        if self._last_assistant_reply.strip():
            self.voice.speak_async(self._last_assistant_reply.strip())

    def _on_worker_state_changed(self, state: CompanionState) -> None:
        self._set_state(state)
        if state == CompanionState.HAPPY:
            self._happy_reset_timer.start()

    def _set_state(self, state: CompanionState) -> None:
        self.desktop.set_state(state)
        self.chat.set_companion_state(state)

    def _sync_paused_state(self, paused: bool, save: bool) -> None:
        self.config.security.automation_paused = paused
        self.permissions.set_paused(paused)
        self.desktop.set_automation_paused(paused)
        self.tray.set_automation_paused(paused)
        if save:
            self.config_manager.save(self.config)

    def _on_settings_saved(self, new_config: AppConfig) -> None:
        old_hotkey = self.config.security.emergency_stop_hotkey
        self.config = new_config
        self.desktop.apply_character_config(new_config.character)
        self.bridge.update_ai_config(new_config.ai)
        self.conversation.set_persist_enabled(new_config.memory.store_conversations)
        self.permissions.set_allowlisted_apps(new_config.security.allowlisted_apps)
        self.screenshots.update_excluded_windows(new_config.security.excluded_windows)
        self.screenshots.set_privacy_accepted(new_config.security.screenshot_privacy_notice_accepted)
        self.voice.update_config(new_config.voice)
        self.chat.set_voice_controls(new_config.voice.enabled, self.voice.audio_available)
        if new_config.security.emergency_stop_hotkey != old_hotkey:
            self.emergency_stop.update_hotkey(new_config.security.emergency_stop_hotkey)
        self._sync_paused_state(new_config.security.automation_paused, save=False)
        startup_res = self.startup_manager.sync(
            enabled=new_config.general.launch_on_startup,
            start_minimized=new_config.general.start_minimized_to_tray,
        )
        if not startup_res.ok:
            QMessageBox.warning(self.settings, "CIPHER — Windows Startup", startup_res.message)
        self.config_manager.save(self.config)
        self.logger.setLevel(getattr(logging, new_config.general.log_level.upper(), logging.INFO))

    def _on_api_key_submitted(self, raw_key: str) -> None:
        try:
            self.credentials.set_gemini_api_key(raw_key)
            self.settings.set_key_status(self.credentials.get_gemini_key_status())
            self.logger.info("Stored Gemini API key in OS keyring.")
        except Exception as exc:
            QMessageBox.warning(self.settings, "CIPHER — Credential Error", str(exc))

    def _on_api_key_cleared(self) -> None:
        self.credentials.delete_gemini_api_key()
        self.settings.set_key_status(self.credentials.get_gemini_key_status())
        self.logger.info("Cleared Gemini API key from OS keyring.")

    def _on_clear_memory(self) -> None:
        self.memory.clear_all_history()
        self.chat.clear_conversation()
        self.bridge.clear_conversation()
        self.settings.set_memory_stats(self.memory.get_stats())
        self.logger.info("Cleared SQLite conversation and task history.")

    def _on_prune_memory(self) -> None:
        stats = self.memory.prune_expired(self.config.memory.retention_days)
        self.settings.set_memory_stats(self.memory.get_stats())
        self.logger.info("Pruned expired memory records: %s", stats)

    def quit(self) -> None:
        self.lifecycle.shutdown()
        self.app.quit()


def main(data_dir: Path | None = None) -> int:
    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    config_manager = ConfigManager(data_dir=data_dir)
    config_manager.ensure_directories()

    app = QApplication(sys.argv)
    app.setApplicationName("CIPHER")
    app.setOrganizationName("CIPHER")
    app.setQuitOnLastWindowClosed(False)
    app.setStyleSheet(GLOBAL_STYLESHEET)

    instance_ctrl = SingleInstanceController(config_manager.data_dir / "cipher.lock")
    cipher_app_holder: list[CipherApplication] = []

    def _on_second_instance() -> None:
        if cipher_app_holder:
            cipher_app_holder[0].activate_from_second_instance()

    if not instance_ctrl.acquire_or_notify_existing(on_activate=_on_second_instance):
        return 0

    cipher_app = CipherApplication(config_manager=config_manager, app=app)
    cipher_app_holder.append(cipher_app)
    cipher_app.lifecycle.register("release_instance_lock", instance_ctrl.release)

    def _handle_sigint(*_args) -> None:
        cipher_app.quit()

    signal.signal(signal.SIGINT, _handle_sigint)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_sigint)

    force_minimized = "--minimized" in sys.argv[1:]
    cipher_app.start(force_minimized=force_minimized)
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
