"""CIPHER Settings window with AI engine, voice, and memory settings."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any, Dict, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.character import render_cipher_icon
from app.theme import PALETTE
from config import AppConfig, DEFAULT_GEMINI_MODEL
from integrations.base import ConnectorState, ConnectorStatus
from security.credentials import CredentialStatus
from voice.stt_tts import SUPPORTED_TTS_VOICES


class CipherSettingsDialog(QDialog):
    """Compact tabbed Settings window for CIPHER."""

    settings_saved = Signal(object)
    reset_position_requested = Signal()
    api_key_submitted = Signal(str)
    api_key_cleared = Signal()
    clear_memory_requested = Signal()
    prune_memory_requested = Signal()
    reset_emergency_stop_requested = Signal()
    refresh_audit_requested = Signal()
    clear_audit_requested = Signal()

    google_client_id_submitted = Signal(str)
    github_token_submitted = Signal(str)
    connector_connect_requested = Signal(str, bool)
    connector_disconnect_requested = Signal(str)
    connector_revoke_requested = Signal(str)
    connector_write_toggled = Signal(str, bool)

    def __init__(
        self,
        config: AppConfig,
        logs_dir: Path,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._config = deepcopy(config)
        self._logs_dir = logs_dir
        self._connector_widgets: Dict[str, Dict[str, Any]] = {}

        self.setWindowTitle("CIPHER — Settings")
        self.setWindowIcon(render_cipher_icon(64))
        self.setAttribute(Qt.WA_QuitOnClose, False)
        self.resize(650, 590)

        self._build_ui()
        self.load_config(self._config)

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(14, 14, 14, 14)
        root.setSpacing(10)

        self._tabs = QTabWidget()
        root.addWidget(self._tabs, 1)

        self._tabs.addTab(self._build_general_tab(), "General")
        self._tabs.addTab(self._build_ai_tab(), "AI Engine")
        self._tabs.addTab(self._build_connectors_tab(), "Connectors")
        self._tabs.addTab(self._build_security_tab(), "Security")
        self._tabs.addTab(self._build_memory_voice_tab(), "Memory & Voice")
        self._tabs.addTab(self._build_activity_log_tab(), "Activity Log")

        footer = QHBoxLayout()
        footer.addStretch(1)

        cancel_btn = QPushButton("Cancel")
        cancel_btn.clicked.connect(self.hide)
        footer.addWidget(cancel_btn)

        save_btn = QPushButton("Save Settings")
        save_btn.setObjectName("PrimaryButton")
        save_btn.clicked.connect(self._on_save_clicked)
        footer.addWidget(save_btn)

        root.addLayout(footer)

    def _build_general_tab(self) -> QWidget:
        tab = QWidget()
        layout = QFormLayout(tab)
        layout.setSpacing(10)

        self._size_spin = QSpinBox()
        self._size_spin.setRange(84, 220)
        self._size_spin.setSuffix(" px")
        layout.addRow("Robot Size:", self._size_spin)

        self._opacity_spin = QSpinBox()
        self._opacity_spin.setRange(40, 100)
        self._opacity_spin.setSuffix(" %")
        layout.addRow("Opacity:", self._opacity_spin)

        self._anim_check = QCheckBox("Enable smooth state animations")
        layout.addRow("", self._anim_check)

        self._float_check = QCheckBox("Gentle idle floating motion")
        layout.addRow("", self._float_check)

        self._low_cpu_check = QCheckBox("Low-CPU animation mode")
        layout.addRow("", self._low_cpu_check)

        self._startup_check = QCheckBox("Launch CIPHER on Windows startup")
        self._startup_check.setToolTip(
            "Registers CIPHER in per-user Windows Run registry (HKCU\\...\\Run); no admin rights required."
        )
        layout.addRow("", self._startup_check)

        self._minimized_check = QCheckBox("Start minimized to system tray")
        layout.addRow("", self._minimized_check)

        reset_pos_btn = QPushButton("Reset Robot Position")
        reset_pos_btn.clicked.connect(self.reset_position_requested.emit)
        layout.addRow("Position:", reset_pos_btn)

        return tab

    def _build_ai_tab(self) -> QWidget:
        tab = QWidget()
        layout = QFormLayout(tab)
        layout.setSpacing(10)

        key_row = QHBoxLayout()
        self._api_key_input = QLineEdit()
        self._api_key_input.setEchoMode(QLineEdit.Password)
        self._api_key_input.setPlaceholderText("Enter Gemini API key to store in OS keyring")
        key_row.addWidget(self._api_key_input, 1)

        clear_key_btn = QPushButton("Clear Key")
        clear_key_btn.setObjectName("DangerButton")
        clear_key_btn.clicked.connect(self.api_key_cleared.emit)
        key_row.addWidget(clear_key_btn)
        layout.addRow("Gemini API Key:", key_row)

        self._key_status_lbl = QLabel("Not configured")
        self._key_status_lbl.setStyleSheet(f"color: {PALETTE['text_secondary']}; font-size: 12px;")
        layout.addRow("Key Status:", self._key_status_lbl)

        key_note = QLabel(
            "Primary storage uses Windows Credential Manager (keyring), with .env fallback. "
            "API keys are never saved to config.json, SQLite, or logs."
        )
        key_note.setWordWrap(True)
        key_note.setStyleSheet(f"color: {PALETTE['text_muted']}; font-size: 11px;")
        layout.addRow("", key_note)

        self._model_input = QLineEdit()
        self._model_input.setPlaceholderText(DEFAULT_GEMINI_MODEL)
        layout.addRow("Model ID:", self._model_input)

        model_note = QLabel(
            f"Default: {DEFAULT_GEMINI_MODEL}. You can enter any Gemini model ID."
        )
        model_note.setWordWrap(True)
        model_note.setStyleSheet(f"color: {PALETTE['text_muted']}; font-size: 11px;")
        layout.addRow("", model_note)

        self._max_steps_spin = QSpinBox()
        self._max_steps_spin.setRange(1, 40)
        layout.addRow("Max Tool Steps:", self._max_steps_spin)

        self._timeout_spin = QSpinBox()
        self._timeout_spin.setRange(10, 300)
        self._timeout_spin.setSuffix(" s")
        layout.addRow("Request Timeout:", self._timeout_spin)

        return tab

    def _build_connectors_tab(self) -> QWidget:
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)

        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setSpacing(8)

        creds_card = QFrame()
        creds_card.setObjectName("Card")
        creds_form = QFormLayout(creds_card)
        creds_form.setContentsMargins(10, 8, 10, 8)
        creds_form.setSpacing(6)

        g_row = QHBoxLayout()
        self._google_client_id_input = QLineEdit()
        self._google_client_id_input.setPlaceholderText("Google Desktop OAuth Client ID (or CIPHER_GOOGLE_CLIENT_ID)")
        g_row.addWidget(self._google_client_id_input, 1)
        g_save_btn = QPushButton("Save ID")
        g_save_btn.clicked.connect(
            lambda: self._google_client_id_input.text().strip()
            and self.google_client_id_submitted.emit(self._google_client_id_input.text().strip())
        )
        g_row.addWidget(g_save_btn)
        creds_form.addRow("Google Client ID:", g_row)

        gh_row = QHBoxLayout()
        self._github_token_input = QLineEdit()
        self._github_token_input.setEchoMode(QLineEdit.Password)
        self._github_token_input.setPlaceholderText("GitHub Fine-Grained PAT (or use Device Flow)")
        gh_row.addWidget(self._github_token_input, 1)
        gh_save_btn = QPushButton("Save Token")
        gh_save_btn.clicked.connect(self._on_save_github_token)
        gh_row.addWidget(gh_save_btn)
        creds_form.addRow("GitHub PAT:", gh_row)

        google_note = QLabel(
            "Google OAuth Note: Apps in Google 'Testing' mode issue 7-day refresh tokens, "
            "and Gmail scopes are sensitive/restricted (add your account as a Test User in Google Cloud)."
        )
        google_note.setWordWrap(True)
        google_note.setStyleSheet(f"color: {PALETTE['text_muted']}; font-size: 11px;")
        creds_form.addRow("", google_note)
        layout.addWidget(creds_card)

        self._connectors_list_layout = QVBoxLayout()
        self._connectors_list_layout.setSpacing(6)
        layout.addLayout(self._connectors_list_layout)

        self.set_connector_statuses(
            [
                ConnectorStatus("gmail", "Google Gmail"),
                ConnectorStatus("google_calendar", "Google Calendar"),
                ConnectorStatus("drive", "Google Drive"),
                ConnectorStatus("github", "GitHub"),
                ConnectorStatus("notion", "Notion", state=ConnectorState.NOT_IMPLEMENTED, message="Not implemented"),
                ConnectorStatus("spotify", "Spotify", state=ConnectorState.NOT_IMPLEMENTED, message="Not implemented"),
                ConnectorStatus("outlook", "Outlook", state=ConnectorState.NOT_IMPLEMENTED, message="Not implemented"),
                ConnectorStatus("teams", "Microsoft Teams", state=ConnectorState.NOT_IMPLEMENTED, message="Not implemented"),
                ConnectorStatus("whatsapp", "WhatsApp", state=ConnectorState.NOT_IMPLEMENTED, message="Not implemented"),
            ]
        )

        layout.addStretch(1)
        scroll.setWidget(container)
        return scroll

    def _on_save_github_token(self) -> None:
        tok = self._github_token_input.text().strip()
        if tok:
            self.github_token_submitted.emit(tok)
            self._github_token_input.clear()

    def set_connector_statuses(self, statuses: list[ConnectorStatus]) -> None:
        while self._connectors_list_layout.count():
            item = self._connectors_list_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        self._connector_widgets.clear()

        for st in statuses:
            row = QFrame()
            row.setStyleSheet(
                f"QFrame {{ background-color: {PALETTE['bg_surface']}; "
                f"border: 1px solid {PALETTE['border']}; border-radius: 8px; }}"
            )
            rl = QHBoxLayout(row)
            rl.setContentsMargins(10, 7, 10, 7)
            rl.setSpacing(8)

            name_lbl = QLabel(st.display_name)
            name_lbl.setStyleSheet("border: none; font-weight: 700; min-width: 120px;")
            rl.addWidget(name_lbl)

            status_lbl = QLabel(st.message)
            status_lbl.setWordWrap(True)
            if st.state == ConnectorState.CONNECTED:
                color = PALETTE["success"]
            elif st.state == ConnectorState.ERROR:
                color = PALETTE["error_text"]
            elif st.state == ConnectorState.NOT_IMPLEMENTED:
                color = PALETTE["text_muted"]
            else:
                color = PALETTE["text_secondary"]
            status_lbl.setStyleSheet(f"border: none; color: {color}; font-size: 12px;")
            rl.addWidget(status_lbl, 1)

            if st.state == ConnectorState.NOT_IMPLEMENTED:
                self._connectors_list_layout.addWidget(row)
                continue

            write_chk = QCheckBox("Write")
            write_chk.setChecked(st.write_enabled)
            write_chk.setToolTip("Start read-only; enable only when write actions are needed.")
            write_chk.toggled.connect(lambda checked, n=st.name: self.connector_write_toggled.emit(n, checked))
            rl.addWidget(write_chk)

            connect_btn = QPushButton("Re-verify" if st.connected else "Connect")
            connect_btn.setObjectName("PrimaryButton")
            connect_btn.clicked.connect(
                lambda _c=False, n=st.name, chk=write_chk: self.connector_connect_requested.emit(n, chk.isChecked())
            )
            rl.addWidget(connect_btn)

            disconnect_btn = QPushButton("Disconnect")
            disconnect_btn.setEnabled(st.connected)
            disconnect_btn.clicked.connect(lambda _c=False, n=st.name: self.connector_disconnect_requested.emit(n))
            rl.addWidget(disconnect_btn)

            revoke_btn = QPushButton("Revoke")
            revoke_btn.setObjectName("DangerButton")
            revoke_btn.clicked.connect(lambda _c=False, n=st.name: self.connector_revoke_requested.emit(n))
            rl.addWidget(revoke_btn)

            self._connector_widgets[st.name] = {
                "status_lbl": status_lbl,
                "write_chk": write_chk,
                "connect_btn": connect_btn,
                "disconnect_btn": disconnect_btn,
            }
            self._connectors_list_layout.addWidget(row)

    def _build_security_tab(self) -> QWidget:
        tab = QWidget()
        layout = QFormLayout(tab)
        layout.setSpacing(8)

        self._pause_auto_check = QCheckBox("Pause all computer & connector automation")
        layout.addRow("", self._pause_auto_check)

        hotkey_row = QHBoxLayout()
        self._hotkey_input = QLineEdit()
        self._hotkey_input.setPlaceholderText("Ctrl+Alt+Shift+X")
        hotkey_row.addWidget(self._hotkey_input, 1)

        reset_estop_btn = QPushButton("Reset Emergency Stop")
        reset_estop_btn.clicked.connect(self.reset_emergency_stop_requested.emit)
        hotkey_row.addWidget(reset_estop_btn)
        layout.addRow("Emergency-Stop Hotkey:", hotkey_row)

        self._estop_status_lbl = QLabel("Armed")
        self._estop_status_lbl.setStyleSheet(f"color: {PALETTE['success']}; font-size: 12px;")
        layout.addRow("Safety Status:", self._estop_status_lbl)

        self._screenshot_consent_check = QCheckBox("Allow sending screenshots to OpenAI (one-time privacy consent)")
        layout.addRow("", self._screenshot_consent_check)

        self._allowlisted_apps_edit = QPlainTextEdit()
        self._allowlisted_apps_edit.setFixedHeight(68)
        self._allowlisted_apps_edit.setPlaceholderText("One trusted app name per line (e.g. notepad, calc)")
        layout.addRow("Allowlisted Apps:", self._allowlisted_apps_edit)

        self._excluded_windows_edit = QPlainTextEdit()
        self._excluded_windows_edit.setFixedHeight(68)
        self._excluded_windows_edit.setPlaceholderText("One excluded window title per line (e.g. 1Password)")
        layout.addRow("Excluded Windows:", self._excluded_windows_edit)

        return tab

    def _build_memory_voice_tab(self) -> QWidget:
        tab = QWidget()
        layout = QFormLayout(tab)
        layout.setSpacing(8)

        self._store_conv_check = QCheckBox("Persist conversations & tasks in local SQLite")
        layout.addRow("", self._store_conv_check)

        self._retention_spin = QSpinBox()
        self._retention_spin.setRange(1, 3650)
        self._retention_spin.setSuffix(" days")
        layout.addRow("History Retention:", self._retention_spin)

        self._memory_stats_lbl = QLabel("Conversations: 0 | Messages: 0 | Preferences: 0 | Tasks: 0")
        self._memory_stats_lbl.setStyleSheet(f"color: {PALETTE['text_secondary']}; font-size: 12px;")
        layout.addRow("Memory Stats:", self._memory_stats_lbl)

        mem_btns = QHBoxLayout()
        prune_btn = QPushButton("Prune Expired Now")
        prune_btn.clicked.connect(self.prune_memory_requested.emit)
        mem_btns.addWidget(prune_btn)

        clear_mem_btn = QPushButton("Clear All Memory")
        clear_mem_btn.setObjectName("DangerButton")
        clear_mem_btn.clicked.connect(self.clear_memory_requested.emit)
        mem_btns.addWidget(clear_mem_btn)
        layout.addRow("Memory Actions:", mem_btns)

        self._voice_check = QCheckBox("Enable optional Push-to-Talk Voice (no continuous recording)")
        layout.addRow("", self._voice_check)

        self._voice_disclosure_check = QCheckBox(
            "I acknowledge microphone audio & TTS text are sent to OpenAI when Voice is active"
        )
        layout.addRow("", self._voice_disclosure_check)

        self._tts_voice_combo = QComboBox()
        self._tts_voice_combo.addItems(list(SUPPORTED_TTS_VOICES))
        layout.addRow("TTS Voice:", self._tts_voice_combo)

        self._ptt_input = QLineEdit()
        layout.addRow("Push-to-Talk Hotkey:", self._ptt_input)

        self._audio_status_lbl = QLabel("Checking audio device...")
        self._audio_status_lbl.setStyleSheet(f"color: {PALETTE['text_secondary']}; font-size: 12px;")
        layout.addRow("Audio Status:", self._audio_status_lbl)

        self._log_level_combo = QComboBox()
        self._log_level_combo.addItems(["DEBUG", "INFO", "WARNING", "ERROR"])
        layout.addRow("Log Level:", self._log_level_combo)

        logs_lbl = QLabel(str(self._logs_dir))
        logs_lbl.setWordWrap(True)
        logs_lbl.setStyleSheet(f"color: {PALETTE['text_secondary']}; font-size: 11px;")
        layout.addRow("Logs Directory:", logs_lbl)

        return tab

    def _build_activity_log_tab(self) -> QWidget:
        tab = QWidget()
        layout = QVBoxLayout(tab)
        layout.setSpacing(8)

        btn_row = QHBoxLayout()
        info = QLabel("Recent security permissions & automation audit trail:")
        info.setStyleSheet(f"color: {PALETTE['text_secondary']}; font-size: 12px;")
        btn_row.addWidget(info, 1)

        refresh_btn = QPushButton("Refresh")
        refresh_btn.clicked.connect(self.refresh_audit_requested.emit)
        btn_row.addWidget(refresh_btn)

        clear_btn = QPushButton("Clear Log")
        clear_btn.setObjectName("DangerButton")
        clear_btn.clicked.connect(self.clear_audit_requested.emit)
        btn_row.addWidget(clear_btn)
        layout.addLayout(btn_row)

        self._audit_view = QPlainTextEdit()
        self._audit_view.setReadOnly(True)
        self._audit_view.setPlaceholderText("No audit entries recorded yet.")
        layout.addWidget(self._audit_view, 1)

        return tab

    def set_key_status(self, status: CredentialStatus) -> None:
        if not status.configured:
            self._key_status_lbl.setText("Not configured")
            self._key_status_lbl.setStyleSheet(f"color: {PALETTE['warning']}; font-size: 12px;")
        else:
            src_label = "Windows Credential Manager (keyring)" if status.source == "keyring" else ".env / environment"
            self._key_status_lbl.setText(f"Configured via {src_label} ({status.masked_preview})")
            self._key_status_lbl.setStyleSheet(f"color: {PALETTE['success']}; font-size: 12px;")

    def set_memory_stats(self, stats: dict[str, int]) -> None:
        self._memory_stats_lbl.setText(
            f"Conversations: {stats.get('conversations', 0)} | "
            f"Messages: {stats.get('messages', 0)} | "
            f"Preferences: {stats.get('preferences', 0)} | "
            f"Tasks: {stats.get('tasks', 0)}"
        )

    def set_audio_available(self, available: bool) -> None:
        if available:
            self._audio_status_lbl.setText("Audio hardware & libraries ready")
            self._audio_status_lbl.setStyleSheet(f"color: {PALETTE['success']}; font-size: 12px;")
        else:
            self._audio_status_lbl.setText("Audio unavailable (text chat works normally)")
            self._audio_status_lbl.setStyleSheet(f"color: {PALETTE['warning']}; font-size: 12px;")

    def set_emergency_stop_active(self, active: bool) -> None:
        if active:
            self._estop_status_lbl.setText("EMERGENCY STOP ACTIVE (automation blocked)")
            self._estop_status_lbl.setStyleSheet(f"color: {PALETTE['error_text']}; font-weight: 700; font-size: 12px;")
        else:
            self._estop_status_lbl.setText("Armed")
            self._estop_status_lbl.setStyleSheet(f"color: {PALETTE['success']}; font-size: 12px;")

    def set_audit_entries(self, entries: list[Dict[str, Any]]) -> None:
        if not entries:
            self._audit_view.setPlainText("")
            return
        lines = []
        for e in entries:
            ts = e.get("timestamp", "")[:19].replace("T", " ")
            decision = e.get("decision", "")
            action = e.get("action", "")
            scope = e.get("scope", "")
            detail = e.get("detail", "")
            target = e.get("target", "")
            target_part = f" -> {target}" if target else ""
            lines.append(f"[{ts}] [{decision}] {scope}:{action}{target_part} | {detail}")
        self._audit_view.setPlainText("\n".join(lines))

    def load_config(self, config: AppConfig) -> None:
        self._config = deepcopy(config)
        self._size_spin.setValue(config.character.size)
        self._opacity_spin.setValue(int(round(config.character.opacity * 100)))
        self._anim_check.setChecked(config.character.animations_enabled)
        self._float_check.setChecked(config.character.idle_float_enabled)
        self._low_cpu_check.setChecked(config.character.low_cpu_mode)
        self._startup_check.setChecked(config.general.launch_on_startup)
        self._minimized_check.setChecked(config.general.start_minimized_to_tray)

        self._model_input.setText(config.ai.model)
        self._max_steps_spin.setValue(config.ai.max_tool_steps)
        self._timeout_spin.setValue(config.ai.request_timeout_sec)

        self._pause_auto_check.setChecked(config.security.automation_paused)
        self._hotkey_input.setText(config.security.emergency_stop_hotkey)
        self._screenshot_consent_check.setChecked(config.security.screenshot_privacy_notice_accepted)
        self._allowlisted_apps_edit.setPlainText("\n".join(config.security.allowlisted_apps))
        self._excluded_windows_edit.setPlainText("\n".join(config.security.excluded_windows))

        self._store_conv_check.setChecked(config.memory.store_conversations)
        self._retention_spin.setValue(config.memory.retention_days)
        self._voice_check.setChecked(config.voice.enabled)
        self._voice_disclosure_check.setChecked(config.voice.openai_audio_disclosed)
        v_idx = self._tts_voice_combo.findText(config.voice.tts_voice)
        if v_idx >= 0:
            self._tts_voice_combo.setCurrentIndex(v_idx)
        self._ptt_input.setText(config.voice.push_to_talk_hotkey)

        idx = self._log_level_combo.findText(config.general.log_level.upper())
        if idx >= 0:
            self._log_level_combo.setCurrentIndex(idx)

    def _on_save_clicked(self) -> None:
        updated = deepcopy(self._config)
        updated.character.size = self._size_spin.value()
        updated.character.opacity = self._opacity_spin.value() / 100.0
        updated.character.animations_enabled = self._anim_check.isChecked()
        updated.character.idle_float_enabled = self._float_check.isChecked()
        updated.character.low_cpu_mode = self._low_cpu_check.isChecked()

        updated.general.launch_on_startup = self._startup_check.isChecked()
        updated.general.start_minimized_to_tray = self._minimized_check.isChecked()
        updated.general.log_level = self._log_level_combo.currentText()

        model_text = self._model_input.text().strip()
        updated.ai.model = model_text or DEFAULT_GEMINI_MODEL
        updated.ai.max_tool_steps = self._max_steps_spin.value()
        updated.ai.request_timeout_sec = self._timeout_spin.value()

        updated.security.automation_paused = self._pause_auto_check.isChecked()
        hotkey = self._hotkey_input.text().strip()
        if hotkey:
            updated.security.emergency_stop_hotkey = hotkey
        updated.security.screenshot_privacy_notice_accepted = self._screenshot_consent_check.isChecked()
        updated.security.allowlisted_apps = [
            line.strip()
            for line in self._allowlisted_apps_edit.toPlainText().splitlines()
            if line.strip()
        ]
        updated.security.excluded_windows = [
            line.strip()
            for line in self._excluded_windows_edit.toPlainText().splitlines()
            if line.strip()
        ]

        updated.memory.store_conversations = self._store_conv_check.isChecked()
        updated.memory.retention_days = self._retention_spin.value()
        updated.voice.enabled = self._voice_check.isChecked()
        updated.voice.openai_audio_disclosed = self._voice_disclosure_check.isChecked()
        updated.voice.tts_voice = self._tts_voice_combo.currentText()
        ptt = self._ptt_input.text().strip()
        if ptt:
            updated.voice.push_to_talk_hotkey = ptt

        raw_key = self._api_key_input.text().strip()
        if raw_key:
            self.api_key_submitted.emit(raw_key)
            self._api_key_input.clear()

        self._config = updated
        self.settings_saved.emit(updated)
        self.hide()
