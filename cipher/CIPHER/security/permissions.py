"""Central permission manager for CIPHER actions, scopes, allowlists, and approvals."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
import os
from pathlib import Path
import threading
from typing import Callable, Dict, Optional

from security.audit import AuditLogger


class ActionCategory(str, Enum):
    READ = "READ"
    WRITE = "WRITE"
    EXECUTE = "EXECUTE"


@dataclass
class ApprovalRequest:
    action: str
    category: ActionCategory
    scope: str
    summary: str
    target: str = ""
    details: Dict[str, str] = field(default_factory=dict)
    irreversible: bool = False


@dataclass
class PermissionDecision:
    allowed: bool
    reason: str
    decision_code: str  # ALLOWED, DENIED, APPROVED, REJECTED, BLOCKED_PAUSED, BLOCKED_RESTRICTED, EMERGENCY_STOP


@dataclass
class PermissionHistoryEntry:
    timestamp: str
    action: str
    scope: str
    decision_code: str
    summary: str


ApprovalCallback = Callable[[ApprovalRequest], bool]

# Actions that ALWAYS require explicit user approval before execution.
ALWAYS_APPROVAL_ACTIONS = frozenset(
    {
        "send_email",
        "send_message",
        "delete_file",
        "modify_calendar_event",
        "delete_calendar_event",
        "upload_document",
        "run_script",
        "change_system_settings",
        "financial_action",
        "irreversible_action",
        "desktop_click",
        "desktop_type",
        "desktop_hotkey",
        "desktop_scroll",
        "launch_app",
        "focus_window",
        "browser_click",
        "browser_fill",
        "computer_use_step",
    }
)


class PermissionManager:
    """Enforces READ/WRITE/EXECUTE policies, allowlists, restricted paths, and approvals."""

    def __init__(
        self,
        audit: AuditLogger,
        allowlisted_apps: Optional[list[str]] = None,
        restricted_paths: Optional[list[Path]] = None,
        approval_callback: Optional[ApprovalCallback] = None,
        data_dir: Optional[Path] = None,
    ) -> None:
        self._audit = audit
        self._lock = threading.RLock()
        self._paused = False
        self._emergency_stopped = False
        self._approval_callback = approval_callback
        self._allowlisted_apps: set[str] = {
            a.strip().lower() for a in (allowlisted_apps or []) if a.strip()
        }
        self._connector_scopes: Dict[str, set[str]] = {}
        self._permission_history: list[PermissionHistoryEntry] = []
        self._data_dir = data_dir.resolve() if data_dir else None
        self._restricted_paths = self._build_restricted_paths(restricted_paths)

    def _build_restricted_paths(self, custom: Optional[list[Path]]) -> list[Path]:
        defaults: list[Path] = []
        if os.name == "nt":
            win_dir = Path(os.environ.get("WINDIR", r"C:\Windows"))
            prog_files = Path(os.environ.get("ProgramFiles", r"C:\Program Files"))
            prog_x86 = Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)"))
            defaults.extend([win_dir, prog_files, prog_x86])
        else:
            defaults.extend([Path("/etc"), Path("/usr"), Path("/bin"), Path("/sbin"), Path("/boot")])

        home = Path.home()
        defaults.extend(
            [
                home / ".ssh",
                home / ".aws",
                home / ".gnupg",
                home / "AppData" / "Local" / "Microsoft" / "Credentials",
                home / "AppData" / "Roaming" / "Microsoft" / "Protect",
            ]
        )
        if custom:
            defaults.extend(custom)
        return [p.resolve(strict=False) for p in defaults]

    def set_approval_callback(self, callback: Optional[ApprovalCallback]) -> None:
        with self._lock:
            self._approval_callback = callback

    def set_allowlisted_apps(self, apps: list[str]) -> None:
        with self._lock:
            self._allowlisted_apps = {a.strip().lower() for a in apps if a.strip()}

    def set_connector_scopes(self, connector: str, scopes: set[str]) -> None:
        with self._lock:
            self._connector_scopes[connector.lower()] = set(scopes)

    def has_connector_scope(self, connector: str, scope: str) -> bool:
        with self._lock:
            return scope in self._connector_scopes.get(connector.lower(), set())

    def set_paused(self, paused: bool) -> None:
        with self._lock:
            self._paused = paused

    def is_paused(self) -> bool:
        with self._lock:
            return self._paused

    def trigger_emergency_stop(self, reason: str = "Global emergency-stop hotkey triggered") -> None:
        with self._lock:
            self._emergency_stopped = True
            self._paused = True
        self._audit.record(
            action="emergency_stop",
            category=ActionCategory.EXECUTE.value,
            scope="system",
            decision="EMERGENCY_STOP",
            detail=reason,
        )

    def reset_emergency_stop(self) -> None:
        with self._lock:
            self._emergency_stopped = False

    def is_emergency_stopped(self) -> bool:
        with self._lock:
            return self._emergency_stopped

    def is_app_allowlisted(self, app_name: str) -> bool:
        normalized = app_name.strip().lower()
        if not normalized:
            return False
        base = Path(normalized).stem.lower()
        with self._lock:
            return normalized in self._allowlisted_apps or base in self._allowlisted_apps

    def check_file_path(self, raw_path: str, category: ActionCategory = ActionCategory.READ) -> PermissionDecision:
        """Verify a filesystem path is not inside restricted OS, credential, or CIPHER secret locations."""
        if not raw_path or not raw_path.strip():
            return PermissionDecision(False, "Empty file path rejected.", "BLOCKED_RESTRICTED")

        resolved = Path(raw_path).expanduser().resolve(strict=False)
        name_lower = resolved.name.lower()

        # Block sensitive filenames anywhere
        if name_lower == ".env" or name_lower.startswith(".env.") or name_lower in {
            "cipher.db",
            "cipher.db-wal",
            "cipher.db-shm",
            "ntuser.dat",
            "id_rsa",
            "id_ed25519",
        } or name_lower.endswith((".pem", ".key", ".pfx")):
            self._audit.record(
                action=f"file_{category.value.lower()}",
                category=category.value,
                scope="filesystem",
                decision="BLOCKED_RESTRICTED",
                detail="Blocked access to restricted secret/credential filename.",
                target=str(resolved),
            )
            return PermissionDecision(
                False,
                f"Access to restricted file '{resolved.name}' is blocked by security policy.",
                "BLOCKED_RESTRICTED",
            )

        # Block restricted directories using strict boundary check
        for restricted in self._restricted_paths:
            if resolved == restricted or resolved.is_relative_to(restricted):
                self._audit.record(
                    action=f"file_{category.value.lower()}",
                    category=category.value,
                    scope="filesystem",
                    decision="BLOCKED_RESTRICTED",
                    detail=f"Path falls within restricted directory: {restricted}",
                    target=str(resolved),
                )
                return PermissionDecision(
                    False,
                    f"Access to restricted path '{resolved}' is blocked.",
                    "BLOCKED_RESTRICTED",
                )

        if self._data_dir is not None and (resolved == self._data_dir or resolved.is_relative_to(self._data_dir)):
            if category != ActionCategory.READ or "browser_profile" in resolved.parts:
                return PermissionDecision(
                    False,
                    "Direct automation modification of CIPHER internal data directory is blocked.",
                    "BLOCKED_RESTRICTED",
                )

        return PermissionDecision(True, "File path allowed.", "ALLOWED")

    def authorize(
        self,
        request: ApprovalRequest,
        require_approval: bool = False,
    ) -> PermissionDecision:
        """Central gate for every computer control and external connector action."""
        with self._lock:
            if self._emergency_stopped:
                self._audit.record(
                    action=request.action,
                    category=request.category.value,
                    scope=request.scope,
                    decision="EMERGENCY_STOP",
                    detail="Blocked because emergency stop is active.",
                    target=request.target,
                )
                return PermissionDecision(
                    False,
                    "Blocked: emergency stop is active. Reset emergency stop to resume.",
                    "EMERGENCY_STOP",
                )

            if self._paused and (request.category != ActionCategory.READ or request.scope in {"desktop", "browser"}):
                self._audit.record(
                    action=request.action,
                    category=request.category.value,
                    scope=request.scope,
                    decision="BLOCKED_PAUSED",
                    detail="Blocked because automation is paused.",
                    target=request.target,
                )
                return PermissionDecision(
                    False,
                    "Blocked: automation is currently paused.",
                    "BLOCKED_PAUSED",
                )

            needs_approval = (
                require_approval
                or request.irreversible
                or request.action in ALWAYS_APPROVAL_ACTIONS
            )
            callback = self._approval_callback

        if not needs_approval:
            self._audit.record(
                action=request.action,
                category=request.category.value,
                scope=request.scope,
                decision="ALLOWED",
                detail=request.summary,
                target=request.target,
            )
            return PermissionDecision(True, "Allowed by policy.", "ALLOWED")

        if callback is None:
            self._audit.record(
                action=request.action,
                category=request.category.value,
                scope=request.scope,
                decision="DENIED",
                detail="No approval handler available for sensitive action.",
                target=request.target,
            )
            return PermissionDecision(
                False,
                f"Action '{request.action}' requires explicit user approval, but no approval prompt is available.",
                "DENIED",
            )

        approved = False
        try:
            approved = bool(callback(request))
        except Exception as exc:
            self._audit.record(
                action=request.action,
                category=request.category.value,
                scope=request.scope,
                decision="DENIED",
                detail=f"Approval prompt error: {exc}",
                target=request.target,
            )
            return PermissionDecision(False, f"Approval prompt failed: {exc}", "DENIED")

        # Re-check emergency stop after blocking on approval UI
        with self._lock:
            if self._emergency_stopped:
                return PermissionDecision(
                    False,
                    "Blocked: emergency stop triggered while awaiting approval.",
                    "EMERGENCY_STOP",
                )

        decision_code = "APPROVED" if approved else "REJECTED"
        self._audit.record(
            action=request.action,
            category=request.category.value,
            scope=request.scope,
            decision=decision_code,
            detail=request.summary,
            target=request.target,
        )
        with self._lock:
            self._permission_history.append(
                PermissionHistoryEntry(
                    timestamp=datetime.now(timezone.utc).isoformat(),
                    action=request.action,
                    scope=request.scope,
                    decision_code=decision_code,
                    summary=request.summary,
                )
            )
        if approved:
            return PermissionDecision(True, "Approved by user.", "APPROVED")
        return PermissionDecision(False, f"Action '{request.action}' was rejected by user.", "REJECTED")

    def get_permission_history(self) -> list[PermissionHistoryEntry]:
        with self._lock:
            return list(self._permission_history)
