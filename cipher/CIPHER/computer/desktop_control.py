"""Unified facade registering permission-gated desktop control tools into ToolRegistry."""

from __future__ import annotations

from typing import Any, Dict

from computer.keyboard import KeyboardController
from computer.mouse import MouseController
from computer.screenshots import ScreenshotController
from computer.windows_apps import WindowsAppController
from core.tool_registry import ToolDefinition, ToolExecutionResult, ToolRegistry


def register_desktop_tools(
    registry: ToolRegistry,
    screenshots: ScreenshotController,
    mouse: MouseController,
    keyboard: KeyboardController,
    apps: WindowsAppController,
) -> None:
    """Register verified Phase 3 local desktop control tools."""

    def _capture_screenshot(args: Dict[str, Any]) -> ToolExecutionResult:
        cap = screenshots.capture(monitor_index=int(args["monitor_index"]), for_ai_upload=True)
        if not cap.ok:
            return ToolExecutionResult(ok=False, verified=False, error=cap.error)
        return ToolExecutionResult(
            ok=True,
            verified=True,
            data={"width": cap.width, "height": cap.height, "image_captured": True},
        )

    def _launch_app(args: Dict[str, Any]) -> ToolExecutionResult:
        res = apps.launch_app(args["app_name"])
        return ToolExecutionResult(
            ok=bool(res.get("ok")),
            verified=bool(res.get("verified")),
            data=res.get("data"),
            error=res.get("error", ""),
        )

    def _focus_window(args: Dict[str, Any]) -> ToolExecutionResult:
        res = apps.focus_window(args["title_substring"])
        return ToolExecutionResult(
            ok=bool(res.get("ok")),
            verified=bool(res.get("verified")),
            data=res.get("data"),
            error=res.get("error", ""),
        )

    def _mouse_click(args: Dict[str, Any]) -> ToolExecutionResult:
        res = mouse.click(
            x=int(args["x"]),
            y=int(args["y"]),
            button=str(args["button"]),
            clicks=int(args["clicks"]),
        )
        return ToolExecutionResult(ok=res.ok, verified=res.verified, data=res.detail, error=res.error)

    def _mouse_scroll(args: Dict[str, Any]) -> ToolExecutionResult:
        res = mouse.scroll(clicks=int(args["clicks"]))
        return ToolExecutionResult(ok=res.ok, verified=res.verified, data=res.detail, error=res.error)

    def _type_text(args: Dict[str, Any]) -> ToolExecutionResult:
        res = keyboard.type_text(text=str(args["text"]), press_enter=bool(args["press_enter"]))
        return ToolExecutionResult(ok=res.ok, verified=res.verified, data=res.detail, error=res.error)

    def _hotkey(args: Dict[str, Any]) -> ToolExecutionResult:
        res = keyboard.hotkey(keys=list(args["keys"]))
        return ToolExecutionResult(ok=res.ok, verified=res.verified, data=res.detail, error=res.error)

    def _run_script(args: Dict[str, Any]) -> ToolExecutionResult:
        res = apps.run_allowlisted_script(
            script_name=str(args["script_name"]),
            args=dict(args["arguments"]),
        )
        return ToolExecutionResult(
            ok=bool(res.get("ok")),
            verified=bool(res.get("verified")),
            data=res.get("data"),
            error=res.get("error", ""),
        )

    registry.register(
        ToolDefinition(
            name="capture_screenshot",
            description="Capture a screenshot of the desktop (blocked if an excluded password/banking window is visible).",
            parameters={
                "type": "object",
                "properties": {"monitor_index": {"type": "integer"}},
                "required": ["monitor_index"],
                "additionalProperties": False,
            },
            handler=_capture_screenshot,
            category="READ",
            strict=True,
        )
    )

    registry.register(
        ToolDefinition(
            name="launch_allowlisted_app",
            description="Launch an application from the user's trusted-app allowlist (requires user approval).",
            parameters={
                "type": "object",
                "properties": {"app_name": {"type": "string"}},
                "required": ["app_name"],
                "additionalProperties": False,
            },
            handler=_launch_app,
            category="EXECUTE",
            strict=True,
        )
    )

    registry.register(
        ToolDefinition(
            name="focus_window",
            description="Switch focus to a visible Windows application window matching title_substring.",
            parameters={
                "type": "object",
                "properties": {"title_substring": {"type": "string"}},
                "required": ["title_substring"],
                "additionalProperties": False,
            },
            handler=_focus_window,
            category="EXECUTE",
            strict=True,
        )
    )

    registry.register(
        ToolDefinition(
            name="desktop_click",
            description="Click at screen coordinates (x, y) after explicit user approval.",
            parameters={
                "type": "object",
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                    "button": {"type": "string"},
                    "clicks": {"type": "integer"},
                },
                "required": ["x", "y", "button", "clicks"],
                "additionalProperties": False,
            },
            handler=_mouse_click,
            category="EXECUTE",
            strict=True,
        )
    )

    registry.register(
        ToolDefinition(
            name="desktop_scroll",
            description="Scroll the active desktop window vertically after explicit user approval.",
            parameters={
                "type": "object",
                "properties": {"clicks": {"type": "integer"}},
                "required": ["clicks"],
                "additionalProperties": False,
            },
            handler=_mouse_scroll,
            category="EXECUTE",
            strict=True,
        )
    )

    registry.register(
        ToolDefinition(
            name="desktop_type_text",
            description="Type text into the currently focused desktop window after explicit user approval.",
            parameters={
                "type": "object",
                "properties": {
                    "text": {"type": "string"},
                    "press_enter": {"type": "boolean"},
                },
                "required": ["text", "press_enter"],
                "additionalProperties": False,
            },
            handler=_type_text,
            category="EXECUTE",
            strict=True,
        )
    )

    registry.register(
        ToolDefinition(
            name="desktop_hotkey",
            description="Send a keyboard shortcut (e.g. ['ctrl', 's']) after explicit user approval.",
            parameters={
                "type": "object",
                "properties": {"keys": {"type": "array"}},
                "required": ["keys"],
                "additionalProperties": False,
            },
            handler=_hotkey,
            category="EXECUTE",
            strict=True,
        )
    )

    registry.register(
        ToolDefinition(
            name="run_allowlisted_script",
            description="Run a pre-registered, user-allowlisted script with validated arguments and explicit approval.",
            parameters={
                "type": "object",
                "properties": {
                    "script_name": {"type": "string"},
                    "arguments": {"type": "object"},
                },
                "required": ["script_name", "arguments"],
                "additionalProperties": False,
            },
            handler=_run_script,
            category="EXECUTE",
            strict=False,
        )
    )
