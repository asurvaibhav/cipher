"""Global emergency-stop hotkey controller using Win32 RegisterHotKey on Windows."""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
from typing import Callable, Optional, Tuple

logger = logging.getLogger("cipher.emergency_stop")

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

_SPECIAL_VK = {
    "SPACE": 0x20,
    "ESC": 0x1B,
    "ESCAPE": 0x1B,
    "PAUSE": 0x13,
    "END": 0x23,
    "HOME": 0x24,
    "DELETE": 0x2E,
    "F1": 0x70,
    "F2": 0x71,
    "F3": 0x72,
    "F4": 0x73,
    "F5": 0x74,
    "F6": 0x75,
    "F7": 0x76,
    "F8": 0x77,
    "F9": 0x78,
    "F10": 0x79,
    "F11": 0x7A,
    "F12": 0x7B,
}


def parse_hotkey(hotkey_str: str) -> Tuple[int, int]:
    """Parse a hotkey like 'Ctrl+Alt+Shift+X' into Win32 (modifiers, virtual_key)."""
    parts = [p.strip().upper() for p in hotkey_str.split("+") if p.strip()]
    if not parts:
        raise ValueError("Hotkey string cannot be empty.")

    modifiers = MOD_NOREPEAT
    vk: Optional[int] = None

    for part in parts:
        if part in ("CTRL", "CONTROL"):
            modifiers |= MOD_CONTROL
        elif part == "ALT":
            modifiers |= MOD_ALT
        elif part == "SHIFT":
            modifiers |= MOD_SHIFT
        elif part in ("WIN", "META", "SUPER"):
            modifiers |= MOD_WIN
        elif part in _SPECIAL_VK:
            vk = _SPECIAL_VK[part]
        elif len(part) == 1 and ("A" <= part <= "Z" or "0" <= part <= "9"):
            vk = ord(part)
        else:
            raise ValueError(f"Unsupported key token '{part}' in hotkey '{hotkey_str}'.")

    if vk is None:
        raise ValueError(f"No primary key found in hotkey '{hotkey_str}'.")
    if modifiers == MOD_NOREPEAT:
        raise ValueError("Global emergency-stop hotkey must include at least one modifier (Ctrl/Alt/Shift).")
    return modifiers, vk


class EmergencyStopController:
    """Registers a global OS-level emergency-stop hotkey (Win32 RegisterHotKey on Windows)."""

    HOTKEY_ID = 0xC1F3

    def __init__(self, hotkey_str: str, on_trigger: Callable[[], None]) -> None:
        self._hotkey_str = hotkey_str
        self._on_trigger = on_trigger
        self._thread: Optional[threading.Thread] = None
        self._win_thread_id: Optional[int] = None
        self._running = False
        self._registered = False
        self._ready_event = threading.Event()

    @property
    def is_registered(self) -> bool:
        return self._registered

    def start(self) -> bool:
        """Start listening for the global hotkey. Returns True if registered with Windows."""
        try:
            modifiers, vk = parse_hotkey(self._hotkey_str)
        except ValueError as exc:
            logger.warning("Invalid emergency-stop hotkey '%s': %s", self._hotkey_str, exc)
            return False

        if sys.platform != "win32":
            logger.info(
                "Win32 RegisterHotKey unavailable on %s; manual emergency stop remains active.",
                sys.platform,
            )
            return False

        if self._running:
            return self._registered

        self._running = True
        self._ready_event.clear()
        self._thread = threading.Thread(
            target=self._win32_message_loop,
            args=(modifiers, vk),
            name="cipher-emergency-hotkey",
            daemon=True,
        )
        self._thread.start()
        self._ready_event.wait(timeout=1.5)
        return self._registered

    def _win32_message_loop(self, modifiers: int, vk: int) -> None:  # pragma: no cover - Windows only
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        self._win_thread_id = kernel32.GetCurrentThreadId()

        if not user32.RegisterHotKey(None, self.HOTKEY_ID, modifiers, vk):
            logger.warning("RegisterHotKey failed for '%s'.", self._hotkey_str)
            self._registered = False
            self._running = False
            self._ready_event.set()
            return

        self._registered = True
        self._ready_event.set()

        msg = wintypes.MSG()
        try:
            while self._running and user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_HOTKEY and msg.wParam == self.HOTKEY_ID:
                    self.trigger_now()
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            user32.UnregisterHotKey(None, self.HOTKEY_ID)
            self._registered = False
            self._running = False

    def trigger_now(self) -> None:
        """Invoke the emergency-stop handler safely."""
        try:
            self._on_trigger()
        except Exception as exc:
            logger.exception("Emergency-stop callback failed: %s", exc)

    def update_hotkey(self, new_hotkey: str) -> bool:
        self.stop()
        self._hotkey_str = new_hotkey
        return self.start()

    def stop(self) -> None:
        self._running = False
        if sys.platform == "win32" and self._win_thread_id is not None:  # pragma: no cover - Windows only
            try:
                ctypes.windll.user32.PostThreadMessageW(self._win_thread_id, WM_QUIT, 0, 0)
            except Exception:
                pass
        if self._thread is not None and self._thread.is_alive():
            self._thread.join(timeout=1.5)
        self._thread = None
        self._win_thread_id = None
