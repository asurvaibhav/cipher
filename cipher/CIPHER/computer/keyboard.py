"""Permission-gated keyboard automation using PyAutoGUI with fail-safe enforced."""

from __future__ import annotations

import re

from computer.mouse import InputActionResult
from security.permissions import ActionCategory, ApprovalRequest, PermissionManager

try:
    import pyautogui as _pyautogui

    _pyautogui.FAILSAFE = True
except Exception:  # pragma: no cover
    _pyautogui = None  # type: ignore[assignment]

_VALID_HOTKEY_TOKEN = re.compile(r"^[A-Za-z0-9_]{1,20}$")


class KeyboardController:
    """Executes text typing and hotkeys only after PermissionManager approval."""

    MAX_TEXT_LENGTH = 500

    def __init__(self, permissions: PermissionManager, backend=None) -> None:
        self._permissions = permissions
        self._backend = backend if backend is not None else _pyautogui
        if self._backend is not None and hasattr(self._backend, "FAILSAFE"):
            self._backend.FAILSAFE = True

    def type_text(self, text: str, press_enter: bool = False) -> InputActionResult:
        if not text:
            return InputActionResult(ok=False, verified=False, error="Text to type cannot be empty.")
        if len(text) > self.MAX_TEXT_LENGTH:
            return InputActionResult(
                ok=False,
                verified=False,
                error=f"Text length exceeds safety limit ({self.MAX_TEXT_LENGTH} chars).",
            )

        decision = self._permissions.authorize(
            ApprovalRequest(
                action="desktop_type",
                category=ActionCategory.EXECUTE,
                scope="desktop",
                summary=f"Type {len(text)} character(s) into the active desktop window",
                details={"preview": text[:60] + ("..." if len(text) > 60 else ""), "press_enter": str(press_enter)},
            )
        )
        if not decision.allowed:
            return InputActionResult(ok=False, verified=False, error=decision.reason)

        if self._backend is None:
            return InputActionResult(ok=False, verified=False, error="PyAutoGUI backend is unavailable.")

        self._backend.FAILSAFE = True
        self._backend.write(text, interval=0.01)
        if press_enter:
            self._backend.press("enter")
        return InputActionResult(ok=True, verified=True, detail=f"Typed {len(text)} characters.")

    def hotkey(self, keys: list[str]) -> InputActionResult:
        if not keys or len(keys) > 4:
            return InputActionResult(ok=False, verified=False, error="Hotkey must contain 1 to 4 keys.")
        cleaned = [k.strip().lower() for k in keys]
        if any(not _VALID_HOTKEY_TOKEN.match(k) for k in cleaned):
            return InputActionResult(ok=False, verified=False, error="Invalid hotkey key name.")

        decision = self._permissions.authorize(
            ApprovalRequest(
                action="desktop_hotkey",
                category=ActionCategory.EXECUTE,
                scope="desktop",
                summary=f"Send keyboard shortcut: {'+'.join(cleaned)}",
                target="+".join(cleaned),
            )
        )
        if not decision.allowed:
            return InputActionResult(ok=False, verified=False, error=decision.reason)

        if self._backend is None:
            return InputActionResult(ok=False, verified=False, error="PyAutoGUI backend is unavailable.")

        self._backend.FAILSAFE = True
        self._backend.hotkey(*cleaned)
        return InputActionResult(ok=True, verified=True, detail=f"Sent hotkey {'+'.join(cleaned)}.")
