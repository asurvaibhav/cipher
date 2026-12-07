"""Privacy-aware screenshot controller using mss and Pillow."""

from __future__ import annotations

import base64
import ctypes
from dataclasses import dataclass
import io
import sys
from typing import Callable, Optional

from security.permissions import ActionCategory, ApprovalRequest, PermissionManager

try:
    import mss
except ImportError:  # pragma: no cover
    mss = None  # type: ignore[assignment]

try:
    from PIL import Image
except ImportError:  # pragma: no cover
    Image = None  # type: ignore[assignment]


@dataclass
class ScreenshotCapture:
    ok: bool
    width: int = 0
    height: int = 0
    png_base64: str = ""
    error: str = ""


def list_visible_window_titles_win32() -> list[str]:  # pragma: no cover - Windows only
    if sys.platform != "win32":
        return []
    titles: list[str] = []
    user32 = ctypes.windll.user32
    WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

    def _cb(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                if buf.value.strip():
                    titles.append(buf.value.strip())
        return True

    user32.EnumWindows(WNDENUMPROC(_cb), 0)
    return titles


class ScreenshotController:
    """Captures desktop screenshots with excluded-window blocking, privacy consent, and live indicator."""

    def __init__(
        self,
        permissions: PermissionManager,
        excluded_windows: Optional[list[str]] = None,
        privacy_accepted: bool = False,
        on_privacy_consent_needed: Optional[Callable[[], bool]] = None,
        on_capture_indicator: Optional[Callable[[bool], None]] = None,
        window_title_provider: Optional[Callable[[], list[str]]] = None,
    ) -> None:
        self._permissions = permissions
        self._excluded_windows = [w.strip().lower() for w in (excluded_windows or []) if w.strip()]
        self._privacy_accepted = privacy_accepted
        self._on_privacy_consent_needed = on_privacy_consent_needed
        self._on_capture_indicator = on_capture_indicator
        self._window_title_provider = window_title_provider or list_visible_window_titles_win32

    def update_excluded_windows(self, excluded_windows: list[str]) -> None:
        self._excluded_windows = [w.strip().lower() for w in excluded_windows if w.strip()]

    def set_privacy_accepted(self, accepted: bool) -> None:
        self._privacy_accepted = accepted

    def check_excluded_windows(self) -> Optional[str]:
        """Return matching excluded window title if one is visible, else None."""
        if not self._excluded_windows:
            return None
        try:
            titles = self._window_title_provider()
        except Exception:
            titles = []
        for title in titles:
            low = title.lower()
            for pattern in self._excluded_windows:
                if pattern in low:
                    return title
        return None

    def ensure_privacy_consent(self) -> bool:
        if self._privacy_accepted:
            return True
        if self._on_privacy_consent_needed is not None:
            accepted = bool(self._on_privacy_consent_needed())
            if accepted:
                self._privacy_accepted = True
            return accepted
        return False

    def capture(self, monitor_index: int = 1, for_ai_upload: bool = True) -> ScreenshotCapture:
        if self._permissions.is_emergency_stopped():
            return ScreenshotCapture(ok=False, error="Blocked: emergency stop is active.")
        if self._permissions.is_paused():
            return ScreenshotCapture(ok=False, error="Blocked: automation is paused.")

        decision = self._permissions.authorize(
            ApprovalRequest(
                action="capture_screenshot",
                category=ActionCategory.READ,
                scope="desktop",
                summary=f"Capture screenshot (monitor {monitor_index})",
            ),
            require_approval=False,
        )
        if not decision.allowed:
            return ScreenshotCapture(ok=False, error=decision.reason)

        if for_ai_upload and not self.ensure_privacy_consent():
            return ScreenshotCapture(
                ok=False,
                error="Screenshot capture cancelled: one-time OpenAI screenshot privacy notice was not accepted.",
            )

        excluded_hit = self.check_excluded_windows()
        if excluded_hit is not None:
            return ScreenshotCapture(
                ok=False,
                error=f"Screenshot blocked because excluded sensitive window '{excluded_hit}' is visible.",
            )

        if mss is None or Image is None:
            return ScreenshotCapture(
                ok=False,
                error="Screenshot dependencies ('mss' and 'Pillow') are not installed.",
            )

        if self._on_capture_indicator:
            self._on_capture_indicator(True)
        try:
            with mss.mss() as sct:
                monitors = sct.monitors
                idx = monitor_index if 0 <= monitor_index < len(monitors) else 1
                raw = sct.grab(monitors[idx])
                img = Image.frombytes("RGB", raw.size, raw.rgb)
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                encoded = base64.b64encode(buf.getvalue()).decode("ascii")
                return ScreenshotCapture(
                    ok=True,
                    width=img.width,
                    height=img.height,
                    png_base64=encoded,
                )
        except Exception as exc:
            return ScreenshotCapture(ok=False, error=f"Screenshot capture failed: {exc}")
        finally:
            if self._on_capture_indicator:
                self._on_capture_indicator(False)
