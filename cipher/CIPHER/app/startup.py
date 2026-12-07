"""Windows startup integration via HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Run."""

from __future__ import annotations

import logging
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("cipher.startup")

RUN_KEY_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"
APP_RUN_VALUE_NAME = "CIPHER"

try:
    import winreg as _stdlib_winreg  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - non-Windows platforms
    _stdlib_winreg = None


@dataclass
class StartupResult:
    ok: bool
    enabled: bool
    command: str = ""
    message: str = ""


class WindowsStartupManager:
    """Safely manages per-user Windows login auto-start without requiring Admin rights."""

    def __init__(
        self,
        app_name: str = APP_RUN_VALUE_NAME,
        entry_script: Optional[Path] = None,
        winreg_module: Any = None,
        platform_name: Optional[str] = None,
        frozen: Optional[bool] = None,
        executable: Optional[str] = None,
    ) -> None:
        self.app_name = app_name
        self.entry_script = entry_script or (Path(__file__).resolve().parent.parent / "main.py")
        self._winreg = winreg_module if winreg_module is not None else _stdlib_winreg
        self._platform = platform_name or sys.platform
        self._frozen = getattr(sys, "frozen", False) if frozen is None else frozen
        self._executable = executable or sys.executable

    @property
    def is_supported(self) -> bool:
        return self._platform == "win32" and self._winreg is not None

    def build_launch_command(self, start_minimized: bool = False) -> str:
        """Build quoted Windows Run command for frozen .exe or pythonw.exe/python.exe."""
        extra_arg = " --minimized" if start_minimized else ""
        if self._frozen:
            return f'"{self._executable}"{extra_arg}'

        exe_path = Path(self._executable)
        if exe_path.name.lower() == "python.exe":
            pythonw = exe_path.with_name("pythonw.exe")
            if pythonw.exists():
                exe_path = pythonw
        return f'"{exe_path}" "{self.entry_script}"{extra_arg}'

    def is_enabled(self) -> bool:
        if not self.is_supported:
            return False
        wr = self._winreg
        try:
            with wr.OpenKey(wr.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, wr.KEY_READ) as key:
                val, _regtype = wr.QueryValueEx(key, self.app_name)
                return bool(str(val).strip())
        except FileNotFoundError:
            return False
        except OSError as exc:
            logger.warning("Failed checking Windows startup registry entry: %s", exc)
            return False

    def set_enabled(self, enabled: bool, start_minimized: bool = False) -> StartupResult:
        if not self.is_supported:
            return StartupResult(
                ok=False,
                enabled=False,
                message="Windows startup registration is only available on Windows.",
            )

        wr = self._winreg
        if enabled:
            cmd = self.build_launch_command(start_minimized=start_minimized)
            try:
                with wr.CreateKeyEx(wr.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, wr.KEY_SET_VALUE) as key:
                    wr.SetValueEx(key, self.app_name, 0, wr.REG_SZ, cmd)
                return StartupResult(
                    ok=True,
                    enabled=True,
                    command=cmd,
                    message="CIPHER registered to launch on Windows startup.",
                )
            except OSError as exc:
                logger.warning("Could not write Windows startup entry: %s", exc)
                return StartupResult(ok=False, enabled=False, message=f"Registry write failed: {exc}")

        try:
            with wr.OpenKey(wr.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, wr.KEY_SET_VALUE) as key:
                try:
                    wr.DeleteValue(key, self.app_name)
                except FileNotFoundError:
                    pass
            return StartupResult(
                ok=True,
                enabled=False,
                message="CIPHER removed from Windows startup.",
            )
        except FileNotFoundError:
            return StartupResult(ok=True, enabled=False, message="CIPHER startup entry already absent.")
        except OSError as exc:
            logger.warning("Could not remove Windows startup entry: %s", exc)
            return StartupResult(ok=False, enabled=self.is_enabled(), message=f"Registry delete failed: {exc}")

    def sync(self, enabled: bool, start_minimized: bool = False) -> StartupResult:
        """Synchronize Windows Run registry entry with the saved user preference."""
        if not self.is_supported:
            return StartupResult(
                ok=True,
                enabled=False,
                message="Non-Windows host; startup registry untouched.",
            )
        return self.set_enabled(enabled=enabled, start_minimized=start_minimized)
