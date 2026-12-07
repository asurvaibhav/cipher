"""Gmail connector with OAuth PKCE, read-only default scopes, and approval-gated writes."""

from __future__ import annotations

import base64
from email.message import EmailMessage
from typing import Any, Dict, Optional
from urllib.parse import quote, urlencode

from core.tool_registry import ToolDefinition, ToolExecutionResult, ToolRegistry
from database.storage import SQLiteStorage
from integrations.base import BaseConnector, ConnectorStatus
from integrations.google_auth import GoogleOAuthManager, google_api_json
from security.credentials import CredentialStore
from security.injection_guard import wrap_untrusted_content
from security.permissions import ActionCategory, ApprovalRequest, PermissionManager

GMAIL_READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"
GMAIL_COMPOSE_SCOPE = "https://www.googleapis.com/auth/gmail.compose"
GMAIL_SEND_SCOPE = "https://www.googleapis.com/auth/gmail.send"
GMAIL_MODIFY_SCOPE = "https://www.googleapis.com/auth/gmail.modify"


class GmailConnector(BaseConnector):
    name = "gmail"
    display_name = "Google Gmail"

    def __init__(
        self,
        credentials: CredentialStore,
        storage: SQLiteStorage,
        permissions: PermissionManager,
        oauth: GoogleOAuthManager,
        api_base: str = "https://gmail.googleapis.com/gmail/v1",
    ) -> None:
        self._oauth = oauth
        self._api_base = api_base.rstrip("/")
        super().__init__(credentials, storage, permissions)

    def active_scopes(self) -> list[str]:
        scopes = [GMAIL_READ_SCOPE]
        if self._write_enabled:
            scopes.extend([GMAIL_COMPOSE_SCOPE, GMAIL_SEND_SCOPE, GMAIL_MODIFY_SCOPE])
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
            profile = google_api_json("GET", f"{self._api_base}/users/me/profile", token)
            email = str(profile.get("emailAddress", "")).strip()
            if not email:
                return self._mark_error("Gmail profile response missing emailAddress.")
            return self._mark_verified(account_label=email, message=f"Connected ({email})")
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
            raise RuntimeError("Gmail connector is not connected.")
        if require_write and not self._write_enabled:
            raise RuntimeError("Gmail write scopes are disabled. Enable Write Access in Settings -> Connectors.")
        return self._oauth.get_valid_access_token(self.name)

    def search_messages(self, query: str = "", max_results: int = 10) -> Dict[str, Any]:
        decision = self._permissions.authorize(
            ApprovalRequest("gmail_search", ActionCategory.READ, "gmail", f"Search Gmail: '{query}'"),
            require_approval=False,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        try:
            token = self._require_ready(require_write=False)
            qs = urlencode({"q": query, "maxResults": max(1, min(25, int(max_results)))})
            listing = google_api_json("GET", f"{self._api_base}/users/me/messages?{qs}", token)
            items = listing.get("messages") or []
            summaries = []
            for item in items[:10]:
                mid = item.get("id", "")
                if not mid:
                    continue
                meta = google_api_json(
                    "GET",
                    f"{self._api_base}/users/me/messages/{quote(mid)}?format=metadata"
                    "&metadataHeaders=Subject&metadataHeaders=From&metadataHeaders=Date",
                    token,
                )
                headers = {h["name"].lower(): h["value"] for h in meta.get("payload", {}).get("headers", []) if "name" in h}
                wrapped_snippet = wrap_untrusted_content(
                    f"gmail:snippet:{mid}",
                    str(meta.get("snippet", "")),
                    max_chars=1000,
                )
                summaries.append(
                    {
                        "id": mid,
                        "subject": wrap_untrusted_content(f"gmail:subj:{mid}", headers.get("subject", ""), 300).wrapped_text,
                        "from": headers.get("from", ""),
                        "date": headers.get("date", ""),
                        "snippet": wrapped_snippet.wrapped_text,
                        "suspicious_flags": wrapped_snippet.flags,
                    }
                )
            return {"ok": True, "verified": True, "data": {"messages": summaries}}
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

    def read_message(self, message_id: str) -> Dict[str, Any]:
        decision = self._permissions.authorize(
            ApprovalRequest("gmail_read", ActionCategory.READ, "gmail", f"Read Gmail message {message_id}"),
            require_approval=False,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        try:
            token = self._require_ready(require_write=False)
            msg = google_api_json("GET", f"{self._api_base}/users/me/messages/{quote(message_id)}?format=full", token)
            payload = msg.get("payload", {})
            headers = {h["name"].lower(): h["value"] for h in payload.get("headers", []) if "name" in h}
            raw_body = _extract_gmail_body(payload) or str(msg.get("snippet", ""))
            wrapped_body = wrap_untrusted_content(f"gmail:{message_id}", raw_body)
            return {
                "ok": True,
                "verified": True,
                "data": {
                    "id": message_id,
                    "from": headers.get("from", ""),
                    "to": headers.get("to", ""),
                    "date": headers.get("date", ""),
                    "subject": headers.get("subject", ""),
                    "suspicious_flags": wrapped_body.flags,
                    "body": wrapped_body.wrapped_text,
                },
            }
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

    def flag_important(self, message_id: str) -> Dict[str, Any]:
        try:
            token = self._require_ready(require_write=True)
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

        decision = self._permissions.authorize(
            ApprovalRequest(
                action="gmail_flag_important",
                category=ActionCategory.WRITE,
                scope="gmail",
                summary=f"Flag Gmail message {message_id} as IMPORTANT",
                target=message_id,
            ),
            require_approval=True,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}

        try:
            res = google_api_json(
                "POST",
                f"{self._api_base}/users/me/messages/{quote(message_id)}/modify",
                token,
                body={"addLabelIds": ["IMPORTANT", "STARRED"]},
            )
            return {"ok": True, "verified": "id" in res, "data": res}
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

    def create_draft(self, to: str, subject: str, body: str) -> Dict[str, Any]:
        try:
            token = self._require_ready(require_write=True)
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

        decision = self._permissions.authorize(
            ApprovalRequest(
                action="gmail_create_draft",
                category=ActionCategory.WRITE,
                scope="gmail",
                summary=f"Create Gmail draft to '{to}' with subject '{subject}'",
                target=to,
            ),
            require_approval=True,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}

        try:
            raw_b64 = _encode_rfc2822(to=to, subject=subject, body=body)
            res = google_api_json(
                "POST",
                f"{self._api_base}/users/me/drafts",
                token,
                body={"message": {"raw": raw_b64}},
            )
            return {"ok": True, "verified": bool(res.get("id")), "data": {"draft_id": res.get("id")}}
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

    def send_email(self, to: str, subject: str, body: str) -> Dict[str, Any]:
        try:
            token = self._require_ready(require_write=True)
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

        decision = self._permissions.authorize(
            ApprovalRequest(
                action="send_email",
                category=ActionCategory.WRITE,
                scope="gmail",
                summary=f"Send email to '{to}' with subject '{subject}'",
                target=to,
                details={"body_preview": body[:160]},
                irreversible=True,
            ),
            require_approval=True,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}

        try:
            raw_b64 = _encode_rfc2822(to=to, subject=subject, body=body)
            res = google_api_json(
                "POST",
                f"{self._api_base}/users/me/messages/send",
                token,
                body={"raw": raw_b64},
            )
            return {"ok": True, "verified": bool(res.get("id")), "data": {"message_id": res.get("id")}}
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}


def _encode_rfc2822(to: str, subject: str, body: str) -> str:
    msg = EmailMessage()
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    return base64.urlsafe_b64encode(msg.as_bytes()).decode("ascii")


def _extract_gmail_body(payload: Dict[str, Any]) -> str:
    body_data = payload.get("body", {}).get("data")
    if body_data and payload.get("mimeType", "").startswith("text/plain"):
        return _b64_decode(body_data)
    for part in payload.get("parts") or []:
        text = _extract_gmail_body(part)
        if text:
            return text
    if body_data:
        return _b64_decode(body_data)
    return ""


def _b64_decode(data: str) -> str:
    padded = data + "=" * (-len(data) % 4)
    return base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8", errors="replace")


def register_gmail_tools(registry: ToolRegistry, gmail: GmailConnector) -> None:
    def _wrap(res: Dict[str, Any]) -> ToolExecutionResult:
        return ToolExecutionResult(
            ok=bool(res.get("ok")),
            verified=bool(res.get("verified")),
            data=res.get("data"),
            error=res.get("error", ""),
        )

    registry.register(
        ToolDefinition(
            name="gmail_search",
            description="Search Gmail messages (read-only; contents returned wrapped as untrusted data).",
            parameters={
                "type": "object",
                "properties": {"query": {"type": "string"}, "max_results": {"type": "integer"}},
                "required": ["query", "max_results"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(gmail.search_messages(args["query"], int(args["max_results"]))),
            category="READ",
            strict=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="gmail_read_message",
            description="Read a Gmail message by ID (wrapped as untrusted data).",
            parameters={
                "type": "object",
                "properties": {"message_id": {"type": "string"}},
                "required": ["message_id"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(gmail.read_message(args["message_id"])),
            category="READ",
            strict=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="gmail_flag_important",
            description="Flag an email as important in Gmail (requires write scope and approval).",
            parameters={
                "type": "object",
                "properties": {"message_id": {"type": "string"}},
                "required": ["message_id"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(gmail.flag_important(args["message_id"])),
            category="WRITE",
            strict=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="gmail_create_draft",
            description="Create a Gmail draft email (requires write scope and user approval).",
            parameters={
                "type": "object",
                "properties": {
                    "to": {"type": "string"},
                    "subject": {"type": "string"},
                    "body": {"type": "string"},
                },
                "required": ["to", "subject", "body"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(gmail.create_draft(args["to"], args["subject"], args["body"])),
            category="WRITE",
            strict=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="gmail_send_email",
            description="Send an email via Gmail (requires write scope and explicit irreversible confirmation).",
            parameters={
                "type": "object",
                "properties": {
                    "to": {"type": "string"},
                    "subject": {"type": "string"},
                    "body": {"type": "string"},
                },
                "required": ["to", "subject", "body"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(gmail.send_email(args["to"], args["subject"], args["body"])),
            category="WRITE",
            strict=True,
        )
    )
