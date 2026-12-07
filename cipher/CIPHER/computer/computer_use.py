"""Local bridge for OpenAI Responses API `computer_use_preview` loop.

Only runs when the selected model/account supports `computer_use_preview`; otherwise
disables cleanly with an explicit message.
"""

from __future__ import annotations

from dataclasses import dataclass
import threading
import time
from typing import Any, Callable, Optional

from computer.keyboard import KeyboardController
from computer.mouse import MouseController
from computer.screenshots import ScreenshotController
from security.permissions import ActionCategory, ApprovalRequest, PermissionManager

SUPPORTED_COMPUTER_USE_MODELS = ("computer-use-preview",)


def model_supports_computer_use(model_id: str) -> bool:
    low = (model_id or "").strip().lower()
    return any(low.startswith(prefix) for prefix in SUPPORTED_COMPUTER_USE_MODELS)


@dataclass
class ComputerUseResult:
    ok: bool
    summary: str = ""
    steps_executed: int = 0
    error: str = ""


class ComputerUseRunner:
    """Executes capture -> model -> validate -> approve -> execute -> screenshot loop."""

    def __init__(
        self,
        permissions: PermissionManager,
        screenshots: ScreenshotController,
        mouse: MouseController,
        keyboard: KeyboardController,
        max_steps: int = 10,
        max_seconds: float = 90.0,
    ) -> None:
        self._permissions = permissions
        self._screenshots = screenshots
        self._mouse = mouse
        self._keyboard = keyboard
        self._max_steps = max_steps
        self._max_seconds = max_seconds

    def run_task(
        self,
        client: Any,
        model_id: str,
        goal: str,
        cancel_event: threading.Event,
        on_status: Optional[Callable[[str], None]] = None,
    ) -> ComputerUseResult:
        if not model_supports_computer_use(model_id):
            return ComputerUseResult(
                ok=False,
                error=(
                    f"Computer-use loop disabled: model '{model_id}' does not advertise support for "
                    "OpenAI's 'computer_use_preview' tool. Select 'computer-use-preview' to enable it."
                ),
            )

        start_time = time.monotonic()
        initial_cap = self._screenshots.capture(for_ai_upload=True)
        if not initial_cap.ok:
            return ComputerUseResult(ok=False, error=initial_cap.error)

        tools = [
            {
                "type": "computer_use_preview",
                "display_width": initial_cap.width,
                "display_height": initial_cap.height,
                "environment": "windows",
            }
        ]
        current_input: Any = [
            {
                "role": "user",
                "content": [
                    {"type": "input_text", "text": goal},
                    {
                        "type": "input_image",
                        "image_url": f"data:image/png;base64,{initial_cap.png_base64}",
                    },
                ],
            }
        ]
        prev_response_id: Optional[str] = None
        steps = 0

        while steps < self._max_steps:
            if cancel_event.is_set() or self._permissions.is_emergency_stopped() or self._permissions.is_paused():
                return ComputerUseResult(
                    ok=False,
                    steps_executed=steps,
                    error="Computer-use loop stopped by user or pause/emergency-stop.",
                )
            if (time.monotonic() - start_time) > self._max_seconds:
                return ComputerUseResult(
                    ok=False,
                    steps_executed=steps,
                    error=f"Computer-use loop timed out after {self._max_seconds:.0f}s.",
                )

            try:
                kwargs: dict[str, Any] = {
                    "model": model_id,
                    "tools": tools,
                    "input": current_input,
                }
                if prev_response_id:
                    kwargs["previous_response_id"] = prev_response_id
                resp = client.responses.create(**kwargs)
            except Exception as exc:
                msg = str(exc)
                if "computer_use_preview" in msg.lower() or "unsupported" in msg.lower():
                    return ComputerUseResult(
                        ok=False,
                        steps_executed=steps,
                        error=f"OpenAI rejected computer_use_preview for '{model_id}': {msg}",
                    )
                return ComputerUseResult(ok=False, steps_executed=steps, error=f"Computer-use API error: {msg}")

            prev_response_id = getattr(resp, "id", None)
            output_items = getattr(resp, "output", None) or []
            computer_calls = [it for it in output_items if getattr(it, "type", "") == "computer_call"]

            if not computer_calls:
                text = getattr(resp, "output_text", "") or "Computer-use task finished."
                return ComputerUseResult(ok=True, summary=text, steps_executed=steps)

            call = computer_calls[0]
            call_id = getattr(call, "call_id", "")
            action_obj = getattr(call, "action", None) or (getattr(call, "actions", None) or [None])[0]
            if action_obj is None:
                return ComputerUseResult(
                    ok=False,
                    steps_executed=steps,
                    error="Model returned empty computer_call action.",
                )

            steps += 1
            if on_status:
                on_status(f"Computer-use step {steps}/{self._max_steps}...")

            ok, err = self._execute_single_action(action_obj)
            if not ok:
                return ComputerUseResult(ok=False, steps_executed=steps, error=err)

            next_cap = self._screenshots.capture(for_ai_upload=True)
            if not next_cap.ok:
                return ComputerUseResult(ok=False, steps_executed=steps, error=next_cap.error)

            current_input = [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "computer_call_output",
                            "call_id": call_id,
                            "output": {
                                "type": "input_image",
                                "image_url": f"data:image/png;base64,{next_cap.png_base64}",
                            },
                        }
                    ],
                }
            ]

        return ComputerUseResult(
            ok=False,
            steps_executed=steps,
            error=f"Computer-use loop reached max step limit ({self._max_steps}).",
        )

    def _execute_single_action(self, action_obj: Any) -> tuple[bool, str]:
        act_type = (getattr(action_obj, "type", None) or (action_obj.get("type") if isinstance(action_obj, dict) else "") or "").lower()

        def _get(field: str, default=None):
            if isinstance(action_obj, dict):
                return action_obj.get(field, default)
            return getattr(action_obj, field, default)

        # Require approval before local execution
        decision = self._permissions.authorize(
            ApprovalRequest(
                action="computer_use_step",
                category=ActionCategory.EXECUTE,
                scope="desktop",
                summary=f"Execute computer-use action '{act_type}'",
                target=str(action_obj)[:160],
            ),
            require_approval=True,
        )
        if not decision.allowed:
            return False, decision.reason

        if act_type in ("click", "double_click"):
            x = int(_get("x", 0))
            y = int(_get("y", 0))
            button = str(_get("button", "left"))
            res = self._mouse.click(x=x, y=y, button=button, clicks=2 if act_type == "double_click" else 1)
            return res.ok, res.error
        if act_type == "scroll":
            scroll_y = int(_get("scroll_y", 0))
            x = _get("x", None)
            y = _get("y", None)
            res = self._mouse.scroll(clicks=-scroll_y, x=x, y=y)
            return res.ok, res.error
        if act_type == "type":
            text = str(_get("text", ""))
            res = self._keyboard.type_text(text=text)
            return res.ok, res.error
        if act_type == "keypress":
            keys = list(_get("keys", []) or [])
            res = self._keyboard.hotkey(keys=keys)
            return res.ok, res.error
        if act_type in ("wait", "screenshot"):
            return True, ""

        return False, f"Unsupported or blocked computer-use action '{act_type}'."


def register_computer_use_tools(
    registry: Any,
    runner: ComputerUseRunner,
    credentials: Any,
    model_id_getter: Callable[[], str],
    cancel_event_getter: Optional[Callable[[], threading.Event]] = None,
    client_factory: Optional[Callable[[str], Any]] = None,
) -> None:
    """Register the optional OpenAI computer_use_preview tool bridge into ToolRegistry."""
    from core.tool_registry import ToolDefinition, ToolExecutionResult

    def _run_computer_use_task(args: dict[str, Any]) -> ToolExecutionResult:
        goal = str(args.get("goal", "")).strip()
        if not goal:
            return ToolExecutionResult(ok=False, verified=False, error="Goal cannot be empty.")

        model_id = (model_id_getter() or "").strip()
        if not model_supports_computer_use(model_id):
            return ToolExecutionResult(
                ok=False,
                verified=False,
                error=(
                    f"Computer-use loop disabled: selected model '{model_id}' does not support "
                    "'computer_use_preview'. Switch to 'computer-use-preview' in Settings -> AI Engine."
                ),
            )

        api_key = credentials.get_openai_api_key()
        if not api_key:
            return ToolExecutionResult(ok=False, verified=False, error="OpenAI API key is not configured.")

        if client_factory is not None:
            client = client_factory(api_key)
        else:
            try:
                from openai import OpenAI
            except ImportError:
                return ToolExecutionResult(ok=False, verified=False, error="The 'openai' package is not installed.")
            client = OpenAI(api_key=api_key, timeout=60.0)

        cancel_ev = cancel_event_getter() if cancel_event_getter is not None else threading.Event()
        cu_res = runner.run_task(client=client, model_id=model_id, goal=goal, cancel_event=cancel_ev)
        if not cu_res.ok:
            return ToolExecutionResult(ok=False, verified=False, error=cu_res.error)
        return ToolExecutionResult(
            ok=True,
            verified=True,
            data={"summary": cu_res.summary, "steps_executed": cu_res.steps_executed},
        )

    registry.register(
        ToolDefinition(
            name="run_computer_use_task",
            description=(
                "Run an interactive visual desktop task using OpenAI's computer_use_preview loop "
                "(only active when the configured model supports computer_use_preview)."
            ),
            parameters={
                "type": "object",
                "properties": {"goal": {"type": "string", "description": "Visual GUI goal to accomplish."}},
                "required": ["goal"],
                "additionalProperties": False,
            },
            handler=_run_computer_use_task,
            category="EXECUTE",
            strict=True,
        )
    )

