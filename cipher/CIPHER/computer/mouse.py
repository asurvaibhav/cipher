"""Permission-gated mouse automation using PyAutoGUI with fail-safe enforced."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from security.permissions import ActionCategory, ApprovalRequest, PermissionManager

try:
    import pyautogui as _pyautogui

    _pyautogui.FAILSAFE = True
    _pyautogui.PAUSE = 0.08
except Exception:  # pragma: no cover - optional or headless without DISPLAY
    _pyautogui = None  # type: ignore[assignment]


@dataclass
class InputActionResult:
    ok: bool
    verified: bool
    detail: str = ""
    error: str = ""


class MouseController:
    """Executes mouse click, move, and scroll only after PermissionManager approval."""

    def __init__(self, permissions: PermissionManager, backend=None) -> None:
        self._permissions = permissions
        self._backend = backend if backend is not None else _pyautogui
        if self._backend is not None and hasattr(self._backend, "FAILSAFE"):
            self._backend.FAILSAFE = True

    def _validate_coords(self, x: int, y: int) -> Optional[str]:
        if x < 0 or y < 0:
            return "Coordinates must be non-negative."
        if self._backend is not None and hasattr(self._backend, "size"):
            try:
                w, h = self._backend.size()
                if x >= w or y >= h:
                    return f"Coordinates ({x}, {y}) exceed screen bounds ({w}x{h})."
            except Exception:
                pass
        return None

    def click(self, x: int, y: int, button: str = "left", clicks: int = 1) -> InputActionResult:
        if button not in ("left", "right", "middle"):
            return InputActionResult(ok=False, verified=False, error=f"Invalid mouse button '{button}'.")
        if clicks not in (1, 2):
            return InputActionResult(ok=False, verified=False, error="Clicks must be 1 or 2.")

        coord_err = self._validate_coords(x, y)
        if coord_err:
            return InputActionResult(ok=False, verified=False, error=coord_err)

        decision = self._permissions.authorize(
            ApprovalRequest(
                action="desktop_click",
                category=ActionCategory.EXECUTE,
                scope="desktop",
                summary=f"Mouse {button} click (x{clicks}) at ({x}, {y})",
                target=f"({x}, {y})",
            )
        )
        if not decision.allowed:
            return InputActionResult(ok=False, verified=False, error=decision.reason)

        if self._backend is None:
            return InputActionResult(ok=False, verified=False, error="PyAutoGUI backend is unavailable.")

        self._backend.FAILSAFE = True
        self._backend.click(x=x, y=y, clicks=clicks, button=button)
        return InputActionResult(ok=True, verified=True, detail=f"Clicked {button} at ({x}, {y}).")

    def scroll(self, clicks: int, x: Optional[int] = None, y: Optional[int] = None) -> InputActionResult:
        if abs(clicks) > 2000:
            return InputActionResult(ok=False, verified=False, error="Scroll amount exceeds safety limit.")
        if x is not None and y is not None:
            coord_err = self._validate_coords(x, y)
            if coord_err:
                return InputActionResult(ok=False, verified=False, error=coord_err)

        decision = self._permissions.authorize(
            ApprovalRequest(
                action="desktop_scroll",
                category=ActionCategory.EXECUTE,
                scope="desktop",
                summary=f"Scroll desktop by {clicks} units",
                target=f"({x}, {y})" if x is not None and y is not None else "active window",
            )
        )
        if not decision.allowed:
            return InputActionResult(ok=False, verified=False, error=decision.reason)

        if self._backend is None:
            return InputActionResult(ok=False, verified=False, error="PyAutoGUI backend is unavailable.")

        self._backend.FAILSAFE = True
        if x is not None and y is not None:
            self._backend.scroll(clicks, x=x, y=y)
        else:
            self._backend.scroll(clicks)
        return InputActionResult(ok=True, verified=True, detail=f"Scrolled {clicks} units.")
