"""CIPHER configuration management and path resolution.

Non-secret user preferences are persisted in JSON inside the user data directory.
Secrets (API keys, OAuth tokens) are never stored in config.json.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Iterable, Tuple

APP_NAME = "CIPHER"
APP_VERSION = "0.1.0"
DEFAULT_GEMINI_MODEL = "gemini-2.5-flash"

Rect = Tuple[int, int, int, int]  # (x, y, width, height)


def get_project_root() -> Path:
    """Return the root directory of the CIPHER codebase (handles PyInstaller frozen builds)."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(getattr(sys, "_MEIPASS"))
    return Path(__file__).resolve().parent


def get_default_data_dir() -> Path:
    """Return the OS-appropriate per-user application data directory for CIPHER."""
    if sys.platform == "win32":
        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            return Path(local_app_data) / APP_NAME
        return Path.home() / "AppData" / "Local" / APP_NAME

    xdg_data_home = os.environ.get("XDG_DATA_HOME")
    if xdg_data_home:
        return Path(xdg_data_home) / APP_NAME
    return Path.home() / ".local" / "share" / APP_NAME


@dataclass
class CharacterConfig:
    pos_x: int | None = None
    pos_y: int | None = None
    size: int = 128
    animations_enabled: bool = True
    idle_float_enabled: bool = True
    low_cpu_mode: bool = False
    opacity: float = 1.0


@dataclass
class ChatConfig:
    expanded: bool = False
    compact_width: int = 410
    compact_height: int = 560
    expanded_width: int = 740
    expanded_height: int = 760
    markdown_enabled: bool = True


@dataclass
class AIConfig:
    model: str = DEFAULT_GEMINI_MODEL
    temperature: float = 0.4
    max_tool_steps: int = 12
    request_timeout_sec: int = 60


@dataclass
class SecurityConfig:
    automation_paused: bool = False
    emergency_stop_hotkey: str = "Ctrl+Alt+Shift+X"
    screenshot_privacy_notice_accepted: bool = False
    excluded_windows: list[str] = field(
        default_factory=lambda: ["1Password", "Bitwarden", "KeePass", "Windows Security"]
    )
    allowlisted_apps: list[str] = field(default_factory=lambda: ["notepad", "calc"])


@dataclass
class MemoryConfig:
    retention_days: int = 90
    store_conversations: bool = True


@dataclass
class VoiceConfig:
    enabled: bool = False
    push_to_talk_hotkey: str = "Ctrl+Shift+Space"
    tts_voice: str = "alloy"
    openai_audio_disclosed: bool = False


@dataclass
class GeneralConfig:
    launch_on_startup: bool = False
    start_minimized_to_tray: bool = False
    log_level: str = "INFO"


@dataclass
class AppConfig:
    general: GeneralConfig = field(default_factory=GeneralConfig)
    character: CharacterConfig = field(default_factory=CharacterConfig)
    chat: ChatConfig = field(default_factory=ChatConfig)
    ai: AIConfig = field(default_factory=AIConfig)
    security: SecurityConfig = field(default_factory=SecurityConfig)
    memory: MemoryConfig = field(default_factory=MemoryConfig)
    voice: VoiceConfig = field(default_factory=VoiceConfig)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, raw: dict) -> "AppConfig":
        if not isinstance(raw, dict):
            return cls()

        def _merge(dc_cls, section_name: str):
            section = raw.get(section_name, {})
            if not isinstance(section, dict):
                return dc_cls()
            defaults = dc_cls()
            valid_fields = {f.name for f in defaults.__dataclass_fields__.values()}
            filtered = {k: v for k, v in section.items() if k in valid_fields}
            try:
                return dc_cls(**filtered)
            except TypeError:
                return cls._safe_merge_fields(dc_cls, defaults, filtered)

        cfg = cls(
            general=_merge(GeneralConfig, "general"),
            character=_merge(CharacterConfig, "character"),
            chat=_merge(ChatConfig, "chat"),
            ai=_merge(AIConfig, "ai"),
            security=_merge(SecurityConfig, "security"),
            memory=_merge(MemoryConfig, "memory"),
            voice=_merge(VoiceConfig, "voice"),
        )
        cfg.normalize()
        return cfg

    @staticmethod
    def _safe_merge_fields(dc_cls, defaults, filtered: dict):
        return dc_cls(**{f: filtered.get(f, getattr(defaults, f)) for f in defaults.__dataclass_fields__})

    def normalize(self) -> None:
        """Clamp numeric/list settings to safe operational ranges."""
        self.character.size = max(84, min(220, int(self.character.size)))
        self.character.opacity = max(0.4, min(1.0, float(self.character.opacity)))
        self.chat.compact_width = max(320, min(900, int(self.chat.compact_width)))
        self.chat.compact_height = max(380, min(1000, int(self.chat.compact_height)))
        self.chat.expanded_width = max(480, min(1400, int(self.chat.expanded_width)))
        self.chat.expanded_height = max(480, min(1200, int(self.chat.expanded_height)))
        self.ai.temperature = max(0.0, min(2.0, float(self.ai.temperature)))
        self.ai.max_tool_steps = max(1, min(40, int(self.ai.max_tool_steps)))
        self.ai.request_timeout_sec = max(10, min(300, int(self.ai.request_timeout_sec)))
        if not (self.ai.model or "").strip():
            self.ai.model = DEFAULT_GEMINI_MODEL
        self.memory.retention_days = max(1, min(3650, int(self.memory.retention_days)))
        if not isinstance(self.security.allowlisted_apps, list):
            self.security.allowlisted_apps = ["notepad", "calc"]
        if not isinstance(self.security.excluded_windows, list):
            self.security.excluded_windows = ["1Password", "Bitwarden", "KeePass", "Windows Security"]


class ConfigManager:
    """Loads, validates, and atomically saves CIPHER's non-secret configuration."""

    def __init__(self, data_dir: Path | None = None) -> None:
        self.data_dir = Path(data_dir) if data_dir is not None else get_default_data_dir()
        self.config_path = self.data_dir / "config.json"
        self.logs_dir = self.data_dir / "logs"
        self.db_path = self.data_dir / "cipher.db"
        self.browser_profile_dir = self.data_dir / "browser_profile"

    def ensure_directories(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.logs_dir.mkdir(parents=True, exist_ok=True)

    def load(self) -> AppConfig:
        self.ensure_directories()
        if not self.config_path.exists():
            cfg = AppConfig()
            self.save(cfg)
            return cfg
        try:
            text = self.config_path.read_text(encoding="utf-8")
            parsed = json.loads(text)
            return AppConfig.from_dict(parsed)
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            # Preserve corrupt file for inspection and fall back to clean defaults.
            backup = self.config_path.with_suffix(".json.corrupt")
            try:
                if self.config_path.exists():
                    if backup.exists():
                        backup = self.config_path.with_name(f"config.json.corrupt.{os.getpid()}")
                    self.config_path.replace(backup)
            except OSError:
                pass
            cfg = AppConfig()
            self.save(cfg)
            return cfg

    def save(self, config: AppConfig) -> None:
        self.ensure_directories()
        config.normalize()
        tmp_path = self.config_path.with_suffix(".json.tmp")
        payload = json.dumps(config.to_dict(), indent=2, ensure_ascii=False)
        tmp_path.write_text(payload, encoding="utf-8")
        os.replace(tmp_path, self.config_path)


def clamp_position_to_screens(
    x: int,
    y: int,
    width: int,
    height: int,
    screen_rects: Iterable[Rect],
    margin: int = 8,
) -> Tuple[int, int]:
    """Clamp a top-left widget coordinate so it remains fully inside the nearest screen."""
    rects = list(screen_rects)
    if not rects:
        return max(0, x), max(0, y)

    cx = x + width / 2.0
    cy = y + height / 2.0

    def _dist_sq(r: Rect) -> float:
        rx, ry, rw, rh = r
        px = min(max(cx, rx), rx + rw)
        py = min(max(cy, ry), ry + rh)
        return (cx - px) ** 2 + (cy - py) ** 2

    target_x, target_y, target_w, target_h = min(rects, key=_dist_sq)

    min_x = target_x + margin
    min_y = target_y + margin
    max_x = max(min_x, target_x + target_w - width - margin)
    max_y = max(min_y, target_y + target_h - height - margin)

    clamped_x = min(max(x, min_x), max_x)
    clamped_y = min(max(y, min_y), max_y)
    return int(clamped_x), int(clamped_y)
