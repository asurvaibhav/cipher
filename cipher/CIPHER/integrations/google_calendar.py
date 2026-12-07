"""Google Calendar connector (named `google_calendar` to avoid Python stdlib collision)."""

from __future__ import annotations

from typing import Any, Dict, Optional
from urllib.parse import quote, urlencode

from core.tool_registry import ToolDefinition, ToolExecutionResult, ToolRegistry
from database.storage import SQLiteStorage
from integrations.base import BaseConnector, ConnectorStatus
from integrations.google_auth import GoogleOAuthManager, google_api_json
from security.credentials import CredentialStore
from security.injection_guard import wrap_untrusted_content
from security.permissions import ActionCategory, ApprovalRequest, PermissionManager

CALENDAR_READ_SCOPE = "https://www.googleapis.com/auth/calendar.readonly"
CALENDAR_WRITE_SCOPE = "https://www.googleapis.com/auth/calendar.events"


class GoogleCalendarConnector(BaseConnector):
    name = "google_calendar"
    display_name = "Google Calendar"

    def __init__(
        self,
        credentials: CredentialStore,
        storage: SQLiteStorage,
        permissions: PermissionManager,
        oauth: GoogleOAuthManager,
        api_base: str = "https://www.googleapis.com/calendar/v3",
    ) -> None:
        self._oauth = oauth
        self._api_base = api_base.rstrip("/")
        super().__init__(credentials, storage, permissions)

    def active_scopes(self) -> list[str]:
        scopes = [CALENDAR_READ_SCOPE]
        if self._write_enabled:
            scopes.append(CALENDAR_WRITE_SCOPE)
        return scopes

    def connect(self) -> ConnectorStatus:
        self._enabled = True
        try:
            self._oauth.run_pkce_flow(self.name, self.active_scopes())
            return self.verify_connection()
        except Exception as exc:
            return self._mark_error(str(exc))

    def verify_connection(self) -> ConnectorStatus:
        try:
            token = self._oauth.get_valid_access_token(self.name)
            cal_list = google_api_json("GET", f"{self._api_base}/users/me/calendarList?maxResults=1", token)
            items = cal_list.get("items")
            if items is None:
                return self._mark_error("Google Calendar API response missing calendar items.")
            primary_id = items[0].get("id", "primary") if items else "primary"
            return self._mark_verified(account_label=primary_id, message=f"Connected ({primary_id})")
        except Exception as exc:
            return self._mark_error(str(exc))

    def disconnect(self) -> ConnectorStatus:
        self._oauth.delete_tokens(self.name)
        return self._mark_disconnected("Disconnected")

    def revoke(self) -> ConnectorStatus:
        self._oauth.revoke_tokens(self.name)
        return self._mark_disconnected("OAuth access revoked")

    def _require_ready(self, require_write: bool = False) -> str:
        if not self._enabled or not self._connected:
            raise RuntimeError("Google Calendar connector is not connected.")
        if require_write and not self._write_enabled:
            raise RuntimeError("Google Calendar write scope is disabled. Enable Write Access in Settings -> Connectors.")
        return self._oauth.get_valid_access_token(self.name)

    def list_events(
        self,
        time_min: str = "",
        time_max: str = "",
        query: str = "",
        max_results: int = 15,
    ) -> Dict[str, Any]:
        decision = self._permissions.authorize(
            ApprovalRequest("calendar_list_events", ActionCategory.READ, "google_calendar", "List calendar events"),
            require_approval=False,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        try:
            token = self._require_ready(require_write=False)
            params: dict[str, Any] = {
                "singleEvents": "true",
                "orderBy": "startTime",
                "maxResults": max(1, min(50, int(max_results))),
            }
            if time_min.strip():
                params["timeMin"] = time_min.strip()
            if time_max.strip():
                params["timeMax"] = time_max.strip()
            if query.strip():
                params["q"] = query.strip()
            data = google_api_json(
                "GET",
                f"{self._api_base}/calendars/primary/events?{urlencode(params)}",
                token,
            )
            events = []
            for ev in data.get("items") or []:
                ev_id = ev.get("id", "")
                raw_desc = str(ev.get("description", ""))
                wrapped = wrap_untrusted_content(f"google_calendar:{ev_id}", raw_desc, max_chars=2000)
                events.append(
                    {
                        "id": ev_id,
                        "summary": wrap_untrusted_content(f"gcal_sum:{ev_id}", str(ev.get("summary", "")), 400).wrapped_text,
                        "start": ev.get("start", {}),
                        "end": ev.get("end", {}),
                        "location": ev.get("location", ""),
                        "description": wrapped.wrapped_text,
                    }
                )
            return {"ok": True, "verified": True, "data": {"events": events}}
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

    def create_event(
        self,
        summary: str,
        start_iso: str,
        end_iso: str,
        description: str = "",
    ) -> Dict[str, Any]:
        try:
            token = self._require_ready(require_write=True)
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

        decision = self._permissions.authorize(
            ApprovalRequest(
                action="modify_calendar_event",
                category=ActionCategory.WRITE,
                scope="google_calendar",
                summary=f"Create calendar event '{summary}' ({start_iso} -> {end_iso})",
                target=summary,
            ),
            require_approval=True,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        try:
            payload = {
                "summary": summary,
                "description": description,
                "start": {"dateTime": start_iso},
                "end": {"dateTime": end_iso},
            }
            res = google_api_json("POST", f"{self._api_base}/calendars/primary/events", token, body=payload)
            return {"ok": True, "verified": bool(res.get("id")), "data": {"event_id": res.get("id"), "htmlLink": res.get("htmlLink", "")}}
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

    def update_event(
        self,
        event_id: str,
        summary: Optional[str] = None,
        start_iso: Optional[str] = None,
        end_iso: Optional[str] = None,
    ) -> Dict[str, Any]:
        try:
            token = self._require_ready(require_write=True)
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

        decision = self._permissions.authorize(
            ApprovalRequest(
                action="modify_calendar_event",
                category=ActionCategory.WRITE,
                scope="google_calendar",
                summary=f"Modify calendar event '{event_id}'",
                target=event_id,
            ),
            require_approval=True,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        try:
            patch_body: dict[str, Any] = {}
            if summary:
                patch_body["summary"] = summary
            if start_iso:
                patch_body["start"] = {"dateTime": start_iso}
            if end_iso:
                patch_body["end"] = {"dateTime": end_iso}
            res = google_api_json(
                "PATCH",
                f"{self._api_base}/calendars/primary/events/{quote(event_id)}",
                token,
                body=patch_body,
            )
            return {"ok": True, "verified": bool(res.get("id")), "data": {"event_id": res.get("id")}}
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

    def delete_event(self, event_id: str) -> Dict[str, Any]:
        try:
            token = self._require_ready(require_write=True)
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

        decision = self._permissions.authorize(
            ApprovalRequest(
                action="delete_calendar_event",
                category=ActionCategory.WRITE,
                scope="google_calendar",
                summary=f"Permanently delete calendar event '{event_id}'",
                target=event_id,
                irreversible=True,
            ),
            require_approval=True,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        try:
            google_api_json("DELETE", f"{self._api_base}/calendars/primary/events/{quote(event_id)}", token)
            return {"ok": True, "verified": True, "data": {"deleted_event_id": event_id}}
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}


def register_calendar_tools(registry: ToolRegistry, cal: GoogleCalendarConnector) -> None:
    def _wrap(res: Dict[str, Any]) -> ToolExecutionResult:
        return ToolExecutionResult(
            ok=bool(res.get("ok")),
            verified=bool(res.get("verified")),
            data=res.get("data"),
            error=res.get("error", ""),
        )

    registry.register(
        ToolDefinition(
            name="calendar_list_events",
            description="Search/list Google Calendar events (RFC3339 ISO timestamps optional).",
            parameters={
                "type": "object",
                "properties": {
                    "time_min": {"type": "string"},
                    "time_max": {"type": "string"},
                    "query": {"type": "string"},
                    "max_results": {"type": "integer"},
                },
                "required": ["time_min", "time_max", "query", "max_results"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(
                cal.list_events(
                    time_min=args["time_min"],
                    time_max=args["time_max"],
                    query=args["query"],
                    max_results=int(args["max_results"]),
                )
            ),
            category="READ",
            strict=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="calendar_create_event",
            description="Create a Google Calendar event (requires write scope and approval).",
            parameters={
                "type": "object",
                "properties": {
                    "summary": {"type": "string"},
                    "start_iso": {"type": "string"},
                    "end_iso": {"type": "string"},
                    "description": {"type": "string"},
                },
                "required": ["summary", "start_iso", "end_iso", "description"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(
                cal.create_event(args["summary"], args["start_iso"], args["end_iso"], args["description"])
            ),
            category="WRITE",
            strict=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="calendar_delete_event",
            description="Delete a Google Calendar event (requires write scope and explicit confirmation).",
            parameters={
                "type": "object",
                "properties": {"event_id": {"type": "string"}},
                "required": ["event_id"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(cal.delete_event(args["event_id"])),
            category="WRITE",
            strict=True,
        )
    )
