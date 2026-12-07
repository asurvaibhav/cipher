"""Allowlisted Windows app launching, window switching, and pre-registered script runner.

Hard rules:
- No unrestricted shell (cmd/powershell/bash/wscript/mshta are blocked).
- No arbitrary model-generated Python execution.
- "Run script" executes only pre-registered, allowlisted scripts with validated arguments and approval.
"""

from __future__ import annotations

from dataclasses import dataclass
import logging
from pathlib import Path
import subprocess
import sys
from typing import Any, Callable, Dict, Optional

from security.permissions import ActionCategory, ApprovalRequest, PermissionManager

logger = logging.getLogger("cipher.windows_apps")

# Shells and scripting engines blocked from generic app launching.
BLOCKED_SHELL_EXECUTABLES = frozenset(
    {
        "cmd",
        "cmd.exe",
        "powershell",
        "powershell.exe",
        "pwsh",
        "pwsh.exe",
        "wscript",
        "wscript.exe",
        "cscript",
        "cscript.exe",
        "mshta",
        "mshta.exe",
        "bash",
        "sh",
        "python",
        "python.exe",
        "python3",
    }
)

SAFE_WINDOWS_APP_MAP: dict[str, list[str]] = {
    "notepad": ["notepad.exe"],
    "calc": ["calc.exe"],
    "calculator": ["calc.exe"],
    "mspaint": ["mspaint.exe"],
    "explorer": ["explorer.exe"],
    "snippingtool": ["SnippingTool.exe"],
}


@dataclass
class RegisteredScript:
    name: str
    description: str
    arg_validator: Callable[[Dict[str, Any]], Dict[str, Any]]
    runner: Callable[[Dict[str, Any]], Dict[str, Any]]


class ScriptRegistry:
    """Registry of explicitly pre-registered safe scripts (never arbitrary code)."""

    def __init__(self) -> None:
        self._scripts: Dict[str, RegisteredScript] = {}

    def register(self, script: RegisteredScript) -> None:
        self._scripts[script.name] = script

    def list_names(self) -> list[str]:
        return sorted(self._scripts.keys())

    def get(self, name: str) -> Optional[RegisteredScript]:
        return self._scripts.get(name)


class WindowsAppController:
    """Controls allowlisted desktop app launching, window switching, and allowlisted scripts."""

    def __init__(
        self,
        permissions: PermissionManager,
        script_registry: Optional[ScriptRegistry] = None,
        process_launcher=None,
    ) -> None:
        self._permissions = permissions
        self._scripts = script_registry or ScriptRegistry()
        self._process_launcher = process_launcher or subprocess.Popen

    def launch_app(self, app_name: str) -> dict[str, Any]:
        cleaned = app_name.strip()
        if not cleaned:
            return {"ok": False, "verified": False, "error": "App name cannot be empty."}

        base = Path(cleaned).name.lower()
        stem = Path(cleaned).stem.lower()
        if base in BLOCKED_SHELL_EXECUTABLES or stem in BLOCKED_SHELL_EXECUTABLES:
            return {
                "ok": False,
                "verified": False,
                "error": f"Launching shell/interpreter '{cleaned}' is blocked by security policy.",
            }

        if not self._permissions.is_app_allowlisted(cleaned):
            return {
                "ok": False,
                "verified": False,
                "error": f"App '{cleaned}' is not in the trusted-app allowlist.",
            }

        decision = self._permissions.authorize(
            ApprovalRequest(
                action="launch_app",
                category=ActionCategory.EXECUTE,
                scope="desktop",
                summary=f"Launch allowlisted application '{cleaned}'",
                target=cleaned,
            )
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}

        cmd = SAFE_WINDOWS_APP_MAP.get(stem, [cleaned])
        try:
            proc = self._process_launcher(cmd, shell=False)
            pid = getattr(proc, "pid", None)
            poll_fn = getattr(proc, "poll", None)
            rc = poll_fn() if callable(poll_fn) else None
            if rc is not None and rc != 0:
                return {
                    "ok": False,
                    "verified": False,
                    "error": f"Application '{cleaned}' exited immediately with code {rc}.",
                }
            return {
                "ok": True,
                "verified": True,
                "data": {"app": cleaned, "pid": pid},
            }
        except Exception as exc:
            return {"ok": False, "verified": False, "error": f"Failed to launch '{cleaned}': {exc}"}

    def focus_window(self, title_substring: str) -> dict[str, Any]:
        needle = title_substring.strip()
        if not needle:
            return {"ok": False, "verified": False, "error": "Window title cannot be empty."}

        decision = self._permissions.authorize(
            ApprovalRequest(
                action="focus_window",
                category=ActionCategory.EXECUTE,
                scope="desktop",
                summary=f"Switch focus to window matching '{needle}'",
                target=needle,
            )
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}

        if sys.platform != "win32":
            return {
                "ok": False,
                "verified": False,
                "error": "Window switching via pywinauto/Win32 is only supported on Windows.",
            }

        try:  # pragma: no cover - Windows only
            from pywinauto import Desktop

            windows = Desktop(backend="uia").windows()
            for win in windows:
                title = (win.window_text() or "").strip()
                if needle.lower() in title.lower():
                    win.set_focus()
                    return {"ok": True, "verified": True, "data": {"focused_title": title}}
            return {
                "ok": False,
                "verified": False,
                "error": f"No visible window matching '{needle}' was found.",
            }
        except Exception as exc:
            return {"ok": False, "verified": False, "error": f"Window focus failed: {exc}"}

    def run_allowlisted_script(self, script_name: str, args: Dict[str, Any]) -> dict[str, Any]:
        script = self._scripts.get(script_name.strip())
        if script is None:
            return {
                "ok": False,
                "verified": False,
                "error": f"Script '{script_name}' is not in the pre-registered allowlist.",
            }

        try:
            validated_args = script.arg_validator(args)
        except Exception as exc:
            return {
                "ok": False,
                "verified": False,
                "error": f"Invalid arguments for script '{script.name}': {exc}",
            }

        decision = self._permissions.authorize(
            ApprovalRequest(
                action="run_script",
                category=ActionCategory.EXECUTE,
                scope="scripts",
                summary=f"Run pre-registered script '{script.name}': {script.description}",
                target=script.name,
                details={k: str(v) for k, v in validated_args.items()},
            ),
            require_approval=True,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}

        try:
            output = script.runner(validated_args)
            return {"ok": True, "verified": True, "data": output}
        except Exception as exc:
            return {"ok": False, "verified": False, "error": f"Script '{script.name}' failed: {exc}"}
