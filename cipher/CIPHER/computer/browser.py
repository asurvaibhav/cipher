"""Dedicated-thread Playwright browser automation using an isolated Chromium profile."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import logging
import os
from pathlib import Path
import queue
import sys
import threading
from typing import Any, Callable, Dict, Optional
from urllib.parse import urlparse

from core.tool_registry import ToolDefinition, ToolExecutionResult, ToolRegistry
from security.injection_guard import wrap_untrusted_content
from security.permissions import ActionCategory, ApprovalRequest, PermissionManager

logger = logging.getLogger("cipher.browser")

try:
    from playwright.sync_api import sync_playwright
except ImportError:  # pragma: no cover
    sync_playwright = None  # type: ignore[assignment]


def configure_playwright_env() -> Optional[Path]:
    """Locate bundled or user-installed Playwright Chromium binaries for frozen/dev builds."""
    explicit = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "").strip()
    if explicit and explicit != "0":
        p = Path(explicit)
        if p.exists():
            return p

    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        meipass_browsers = Path(getattr(sys, "_MEIPASS")) / "ms-playwright"
        if meipass_browsers.exists():
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(meipass_browsers)
            return meipass_browsers
        exe_browsers = Path(sys.executable).resolve().parent / "ms-playwright"
        if exe_browsers.exists():
            os.environ["PLAYWRIGHT_BROWSERS_PATH"] = str(exe_browsers)
            return exe_browsers

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        win_cache = Path(local_app_data) / "ms-playwright"
        if win_cache.exists():
            return win_cache
    return None


def validate_browser_url(url: str) -> str:
    """Validate URL scheme and block dangerous/metadata targets."""
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("URL cannot be empty.")
    parsed = urlparse(cleaned)
    scheme = (parsed.scheme or "").lower()
    if scheme not in ("http", "https"):
        raise ValueError(f"Blocked unsupported URL scheme '{scheme or 'none'}'. Only http/https are allowed.")
    host = (parsed.hostname or "").lower()
    if not host:
        raise ValueError("URL must contain a valid hostname.")
    if host in ("169.254.169.254", "metadata.google.internal"):
        raise ValueError("Access to cloud metadata endpoints is blocked.")
    return cleaned


@dataclass
class _BrowserCommand:
    op: str
    args: Dict[str, Any]
    done: threading.Event
    result: Any = None
    error: Optional[str] = None


class BrowserController:
    """Runs Playwright on a single dedicated worker thread with a command queue."""

    def __init__(
        self,
        profile_dir: Path,
        permissions: PermissionManager,
        headless: bool = False,
        playwright_factory: Optional[Callable[[], Any]] = None,
    ) -> None:
        self.profile_dir = Path(profile_dir)
        self._permissions = permissions
        self._headless = headless
        self._playwright_factory = playwright_factory or sync_playwright

        self._queue: queue.Queue[Optional[_BrowserCommand]] = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._closed = False

    def _ensure_worker_started(self) -> None:
        with self._lock:
            if self._closed:
                raise RuntimeError("BrowserController has been closed.")
            if self._thread is not None and self._thread.is_alive():
                return
            self._thread = threading.Thread(
                target=self._worker_loop,
                name="cipher-playwright-worker",
                daemon=True,
            )
            self._thread.start()

    def _submit(self, op: str, args: Optional[Dict[str, Any]] = None, timeout: float = 35.0) -> Dict[str, Any]:
        if self._permissions.is_emergency_stopped():
            return {"ok": False, "verified": False, "error": "Blocked: emergency stop is active."}
        if self._permissions.is_paused():
            return {"ok": False, "verified": False, "error": "Blocked: automation is paused."}

        try:
            self._ensure_worker_started()
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

        cmd = _BrowserCommand(op=op, args=args or {}, done=threading.Event())
        self._queue.put(cmd)
        if not cmd.done.wait(timeout=timeout):
            return {"ok": False, "verified": False, "error": f"Browser operation '{op}' timed out."}
        if cmd.error:
            return {"ok": False, "verified": False, "error": cmd.error}
        return cmd.result

    def _worker_loop(self) -> None:
        pw_cm = None
        pw = None
        context = None
        active_index = 0

        def _ensure_context():
            nonlocal pw_cm, pw, context, active_index
            if context is not None:
                return context
            if self._playwright_factory is None:
                raise RuntimeError(
                    "Playwright is not installed. Run: pip install playwright && playwright install chromium"
                )
            configure_playwright_env()
            self.profile_dir.mkdir(parents=True, exist_ok=True)
            pw_cm = self._playwright_factory()
            pw = pw_cm.__enter__()
            try:
                context = pw.chromium.launch_persistent_context(
                    user_data_dir=str(self.profile_dir),
                    headless=self._headless,
                )
            except Exception as exc:
                msg = str(exc)
                if "executable doesn't exist" in msg.lower() or "playwright install" in msg.lower():
                    raise RuntimeError(
                        "Chromium browser binary for Playwright is missing. "
                        "Run 'playwright install chromium' (or place 'ms-playwright' beside CIPHER.exe)."
                    ) from exc
                raise
            active_index = 0
            return context

        def _get_active_page(ctx):
            nonlocal active_index
            pages = list(ctx.pages)
            if not pages:
                pages = [ctx.new_page()]
                active_index = 0
            if active_index >= len(pages):
                active_index = len(pages) - 1
            return pages[active_index]

        try:
            while True:
                cmd = self._queue.get()
                if cmd is None:
                    break
                try:
                    ctx = _ensure_context()
                    page = _get_active_page(ctx)

                    if cmd.op == "open_url":
                        url = cmd.args["url"]
                        page.goto(url, wait_until="domcontentloaded", timeout=20000)
                        cmd.result = {
                            "ok": True,
                            "verified": True,
                            "data": {"url": page.url, "title": page.title()},
                        }
                    elif cmd.op == "read_text":
                        raw_text = page.inner_text("body")
                        wrapped = wrap_untrusted_content(
                            source_label=f"browser:{page.url}",
                            content=raw_text,
                        )
                        cmd.result = {
                            "ok": True,
                            "verified": True,
                            "data": {
                                "url": page.url,
                                "title": page.title(),
                                "suspicious_flags": wrapped.flags,
                                "visible_text": wrapped.wrapped_text,
                            },
                        }
                    elif cmd.op == "click":
                        selector = cmd.args["selector"]
                        locator = page.locator(selector).first
                        locator.wait_for(state="visible", timeout=8000)
                        locator.click(timeout=8000)
                        cmd.result = {
                            "ok": True,
                            "verified": True,
                            "data": {"clicked_selector": selector, "url": page.url, "title": page.title()},
                        }
                    elif cmd.op == "fill":
                        selector = cmd.args["selector"]
                        value = cmd.args["value"]
                        locator = page.locator(selector).first
                        locator.wait_for(state="visible", timeout=8000)
                        locator.fill(value, timeout=8000)
                        actual = locator.input_value(timeout=3000)
                        cmd.result = {
                            "ok": True,
                            "verified": actual == value,
                            "data": {"selector": selector, "filled": True, "verified_match": actual == value},
                        }
                    elif cmd.op == "list_tabs":
                        pages = list(ctx.pages)
                        cmd.result = {
                            "ok": True,
                            "verified": True,
                            "data": {
                                "active_index": active_index,
                                "tabs": [
                                    {"index": idx, "url": p.url, "title": p.title()}
                                    for idx, p in enumerate(pages)
                                ],
                            },
                        }
                    elif cmd.op == "switch_tab":
                        idx = int(cmd.args["index"])
                        pages = list(ctx.pages)
                        if idx < 0 or idx >= len(pages):
                            cmd.error = f"Tab index {idx} out of range (0..{max(0, len(pages) - 1)})."
                        else:
                            active_index = idx
                            pages[idx].bring_to_front()
                            cmd.result = {
                                "ok": True,
                                "verified": True,
                                "data": {"active_index": idx, "url": pages[idx].url, "title": pages[idx].title()},
                            }
                    elif cmd.op == "screenshot":
                        png_bytes = page.screenshot(type="png")
                        cmd.result = {
                            "ok": True,
                            "verified": True,
                            "data": {
                                "url": page.url,
                                "png_base64": base64.b64encode(png_bytes).decode("ascii"),
                            },
                        }
                    else:
                        cmd.error = f"Unknown browser operation '{cmd.op}'."
                except Exception as exc:
                    cmd.error = f"Browser '{cmd.op}' failed: {exc}"
                finally:
                    cmd.done.set()
        finally:
            if context is not None:
                try:
                    context.close()
                except Exception:
                    pass
            if pw_cm is not None:
                try:
                    pw_cm.__exit__(None, None, None)
                except Exception:
                    pass

    # ------------------------------------------------------------------
    # Public Permission-Gated Operations
    # ------------------------------------------------------------------
    def open_url(self, url: str) -> Dict[str, Any]:
        try:
            valid_url = validate_browser_url(url)
        except ValueError as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

        decision = self._permissions.authorize(
            ApprovalRequest(
                action="browser_open_url",
                category=ActionCategory.READ,
                scope="browser",
                summary=f"Open URL in CIPHER dedicated browser: {valid_url}",
                target=valid_url,
            ),
            require_approval=False,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        return self._submit("open_url", {"url": valid_url})

    def read_visible_text(self) -> Dict[str, Any]:
        decision = self._permissions.authorize(
            ApprovalRequest(
                action="browser_read_text",
                category=ActionCategory.READ,
                scope="browser",
                summary="Read visible text from active CIPHER browser tab",
            ),
            require_approval=False,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        return self._submit("read_text")

    def click_selector(self, selector: str) -> Dict[str, Any]:
        if not selector.strip():
            return {"ok": False, "verified": False, "error": "CSS/Playwright selector cannot be empty."}
        decision = self._permissions.authorize(
            ApprovalRequest(
                action="browser_click",
                category=ActionCategory.EXECUTE,
                scope="browser",
                summary=f"Click DOM element '{selector}' in CIPHER browser",
                target=selector,
            )
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        return self._submit("click", {"selector": selector})

    def fill_selector(self, selector: str, value: str) -> Dict[str, Any]:
        if not selector.strip():
            return {"ok": False, "verified": False, "error": "Selector cannot be empty."}
        decision = self._permissions.authorize(
            ApprovalRequest(
                action="browser_fill",
                category=ActionCategory.WRITE,
                scope="browser",
                summary=f"Fill form field '{selector}' in CIPHER browser",
                target=selector,
                details={"length": str(len(value))},
            ),
            require_approval=True,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        return self._submit("fill", {"selector": selector, "value": value})

    def list_tabs(self) -> Dict[str, Any]:
        decision = self._permissions.authorize(
            ApprovalRequest(
                action="browser_list_tabs",
                category=ActionCategory.READ,
                scope="browser",
                summary="List open tabs in CIPHER browser",
            )
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        return self._submit("list_tabs")

    def switch_tab(self, index: int) -> Dict[str, Any]:
        decision = self._permissions.authorize(
            ApprovalRequest(
                action="browser_switch_tab",
                category=ActionCategory.READ,
                scope="browser",
                summary=f"Switch CIPHER browser tab to index {index}",
            )
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        return self._submit("switch_tab", {"index": index})

    def screenshot(self) -> Dict[str, Any]:
        decision = self._permissions.authorize(
            ApprovalRequest(
                action="browser_screenshot",
                category=ActionCategory.READ,
                scope="browser",
                summary="Capture screenshot of active CIPHER browser tab",
            )
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        return self._submit("screenshot")

    def close(self) -> None:
        with self._lock:
            self._closed = True
            thread = self._thread
        if thread is not None and thread.is_alive():
            self._queue.put(None)
            thread.join(timeout=4.0)
        with self._lock:
            self._thread = None


def register_browser_tools(registry: ToolRegistry, browser: BrowserController) -> None:
    """Register dedicated-profile Playwright browser tools into ToolRegistry."""

    def _wrap(res: Dict[str, Any]) -> ToolExecutionResult:
        return ToolExecutionResult(
            ok=bool(res.get("ok")),
            verified=bool(res.get("verified")),
            data=res.get("data"),
            error=res.get("error", ""),
        )

    registry.register(
        ToolDefinition(
            name="browser_open_url",
            description="Open an http/https URL in CIPHER's isolated Chromium browser profile.",
            parameters={
                "type": "object",
                "properties": {"url": {"type": "string"}},
                "required": ["url"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(browser.open_url(args["url"])),
            category="READ",
            strict=True,
        )
    )

    registry.register(
        ToolDefinition(
            name="browser_read_text",
            description="Read visible text from the active CIPHER browser page (returned wrapped as untrusted data).",
            parameters={
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
            handler=lambda _args: _wrap(browser.read_visible_text()),
            category="READ",
            strict=True,
        )
    )

    registry.register(
        ToolDefinition(
            name="browser_click",
            description="Click a DOM element by CSS/Playwright selector in CIPHER's browser (requires approval).",
            parameters={
                "type": "object",
                "properties": {"selector": {"type": "string"}},
                "required": ["selector"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(browser.click_selector(args["selector"])),
            category="EXECUTE",
            strict=True,
        )
    )

    registry.register(
        ToolDefinition(
            name="browser_fill",
            description="Fill a form input by selector in CIPHER's browser (requires approval).",
            parameters={
                "type": "object",
                "properties": {
                    "selector": {"type": "string"},
                    "value": {"type": "string"},
                },
                "required": ["selector", "value"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(browser.fill_selector(args["selector"], args["value"])),
            category="WRITE",
            strict=True,
        )
    )

    registry.register(
        ToolDefinition(
            name="browser_list_tabs",
            description="List open tabs in CIPHER's isolated browser.",
            parameters={
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
            handler=lambda _args: _wrap(browser.list_tabs()),
            category="READ",
            strict=True,
        )
    )

    registry.register(
        ToolDefinition(
            name="browser_switch_tab",
            description="Switch active tab in CIPHER's isolated browser by zero-based index.",
            parameters={
                "type": "object",
                "properties": {"index": {"type": "integer"}},
                "required": ["index"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(browser.switch_tab(int(args["index"]))),
            category="READ",
            strict=True,
        )
    )
