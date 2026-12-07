"""Google Drive connector with read-only defaults and approval-gated folder/upload actions."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
import uuid

from core.tool_registry import ToolDefinition, ToolExecutionResult, ToolRegistry
from database.storage import SQLiteStorage
from integrations.base import BaseConnector, ConnectorStatus
from integrations.google_auth import GoogleOAuthManager, google_api_json
from security.credentials import CredentialStore
from security.injection_guard import wrap_untrusted_content
from security.logging_filter import redact_secrets
from security.permissions import ActionCategory, ApprovalRequest, PermissionManager

DRIVE_READ_SCOPE = "https://www.googleapis.com/auth/drive.readonly"
DRIVE_FILE_SCOPE = "https://www.googleapis.com/auth/drive.file"


class GoogleDriveConnector(BaseConnector):
    name = "drive"
    display_name = "Google Drive"

    def __init__(
        self,
        credentials: CredentialStore,
        storage: SQLiteStorage,
        permissions: PermissionManager,
        oauth: GoogleOAuthManager,
        api_base: str = "https://www.googleapis.com/drive/v3",
        upload_base: str = "https://www.googleapis.com/upload/drive/v3",
    ) -> None:
        self._oauth = oauth
        self._api_base = api_base.rstrip("/")
        self._upload_base = upload_base.rstrip("/")
        super().__init__(credentials, storage, permissions)

    def active_scopes(self) -> list[str]:
        scopes = [DRIVE_READ_SCOPE]
        if self._write_enabled:
            scopes.append(DRIVE_FILE_SCOPE)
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
            about = google_api_json("GET", f"{self._api_base}/about?fields=user", token)
            user = about.get("user") or {}
            email = str(user.get("emailAddress") or user.get("displayName") or "").strip()
            if not email:
                return self._mark_error("Google Drive response missing user identity.")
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
            raise RuntimeError("Google Drive connector is not connected.")
        if require_write and not self._write_enabled:
            raise RuntimeError("Google Drive write scope is disabled. Enable Write Access in Settings -> Connectors.")
        return self._oauth.get_valid_access_token(self.name)

    def search_files(self, query: str = "", max_results: int = 15) -> Dict[str, Any]:
        decision = self._permissions.authorize(
            ApprovalRequest("drive_search", ActionCategory.READ, "drive", f"Search Google Drive: '{query}'"),
            require_approval=False,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        try:
            token = self._require_ready(require_write=False)
            escaped_q = query.replace("'", "\\'")
            drive_q = f"trashed = false and name contains '{escaped_q}'" if query.strip() else "trashed = false"
            qs = urlencode(
                {
                    "q": drive_q,
                    "pageSize": max(1, min(50, int(max_results))),
                    "fields": "files(id,name,mimeType,modifiedTime,size)",
                }
            )
            res = google_api_json("GET", f"{self._api_base}/files?{qs}", token)
            files = res.get("files") or []
            return {"ok": True, "verified": True, "data": {"files": files}}
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

    def read_file(self, file_id: str) -> Dict[str, Any]:
        decision = self._permissions.authorize(
            ApprovalRequest("drive_read_file", ActionCategory.READ, "drive", f"Read Google Drive file '{file_id}'"),
            require_approval=False,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        try:
            token = self._require_ready(require_write=False)
            meta = google_api_json(
                "GET",
                f"{self._api_base}/files/{quote(file_id)}?fields=id,name,mimeType",
                token,
            )
            mime = str(meta.get("mimeType", ""))
            if mime.startswith("application/vnd.google-apps."):
                url = f"{self._api_base}/files/{quote(file_id)}/export?mimeType=text/plain"
            elif mime.startswith("text/") or mime in ("application/json", "application/xml"):
                url = f"{self._api_base}/files/{quote(file_id)}?alt=media"
            else:
                return {
                    "ok": False,
                    "verified": False,
                    "error": f"Unsupported Drive file mimeType '{mime}' for text extraction.",
                }
            req = Request(url, headers={"Authorization": f"Bearer {token}"}, method="GET")
            with urlopen(req, timeout=25) as resp:
                text = resp.read().decode("utf-8", errors="replace")
            wrapped = wrap_untrusted_content(f"google_drive:{file_id}", text)
            return {
                "ok": True,
                "verified": True,
                "data": {
                    "id": file_id,
                    "name": meta.get("name", ""),
                    "mimeType": mime,
                    "suspicious_flags": wrapped.flags,
                    "content": wrapped.wrapped_text,
                },
            }
        except HTTPError as exc:
            return {"ok": False, "verified": False, "error": f"Drive HTTP {exc.code}"}
        except URLError as exc:
            return {"ok": False, "verified": False, "error": f"Drive network error: {exc.reason}"}
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

    def create_folder(self, name: str, parent_id: str = "") -> Dict[str, Any]:
        try:
            token = self._require_ready(require_write=True)
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

        decision = self._permissions.authorize(
            ApprovalRequest(
                action="drive_create_folder",
                category=ActionCategory.WRITE,
                scope="drive",
                summary=f"Create Google Drive folder '{name}'",
                target=name,
            ),
            require_approval=True,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}

        try:
            body: Dict[str, Any] = {
                "name": name,
                "mimeType": "application/vnd.google-apps.folder",
            }
            if parent_id.strip():
                body["parents"] = [parent_id.strip()]
            res = google_api_json("POST", f"{self._api_base}/files", token, body=body)
            return {"ok": True, "verified": bool(res.get("id")), "data": res}
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

    def upload_file(self, local_path: str, name: str = "", parent_id: str = "") -> Dict[str, Any]:
        path_check = self._permissions.check_file_path(local_path, ActionCategory.READ)
        if not path_check.allowed:
            return {"ok": False, "verified": False, "error": path_check.reason}
        src = Path(local_path).expanduser().resolve()
        if not src.exists() or not src.is_file():
            return {"ok": False, "verified": False, "error": f"Local file not found: {src}"}

        try:
            token = self._require_ready(require_write=True)
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

        target_name = name.strip() or src.name
        decision = self._permissions.authorize(
            ApprovalRequest(
                action="upload_document",
                category=ActionCategory.WRITE,
                scope="drive",
                summary=f"Upload local file '{src.name}' to Google Drive as '{target_name}'",
                target=str(src),
            ),
            require_approval=True,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}

        try:
            boundary = f"cipher_boundary_{uuid.uuid4().hex}"
            meta: Dict[str, Any] = {"name": target_name}
            if parent_id.strip():
                meta["parents"] = [parent_id.strip()]
            file_bytes = src.read_bytes()
            body = (
                f"--{boundary}\r\n"
                "Content-Type: application/json; charset=UTF-8\r\n\r\n"
                f"{json.dumps(meta)}\r\n"
                f"--{boundary}\r\n"
                "Content-Type: application/octet-stream\r\n\r\n"
            ).encode("utf-8") + file_bytes + f"\r\n--{boundary}--\r\n".encode("utf-8")

            res = google_api_json(
                "POST",
                f"{self._upload_base}/files?uploadType=multipart",
                token,
                raw_bytes=body,
                content_type=f"multipart/related; boundary={boundary}",
            )
            return {"ok": True, "verified": bool(res.get("id")), "data": res}
        except Exception as exc:
            return {"ok": False, "verified": False, "error": redact_secrets(str(exc))}


def register_drive_tools(registry: ToolRegistry, drive: GoogleDriveConnector) -> None:
    def _wrap(res: Dict[str, Any]) -> ToolExecutionResult:
        return ToolExecutionResult(
            ok=bool(res.get("ok")),
            verified=bool(res.get("verified")),
            data=res.get("data"),
            error=res.get("error", ""),
        )

    registry.register(
        ToolDefinition(
            name="drive_search_files",
            description="Search files in Google Drive by name substring.",
            parameters={
                "type": "object",
                "properties": {"query": {"type": "string"}, "max_results": {"type": "integer"}},
                "required": ["query", "max_results"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(drive.search_files(args["query"], int(args["max_results"]))),
            category="READ",
            strict=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="drive_read_file",
            description="Read text content from a supported Google Drive file or Google Doc (wrapped as untrusted data).",
            parameters={
                "type": "object",
                "properties": {"file_id": {"type": "string"}},
                "required": ["file_id"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(drive.read_file(args["file_id"])),
            category="READ",
            strict=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="drive_create_folder",
            description="Create a folder in Google Drive (requires write scope and approval).",
            parameters={
                "type": "object",
                "properties": {"name": {"type": "string"}, "parent_id": {"type": "string"}},
                "required": ["name", "parent_id"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(drive.create_folder(args["name"], args["parent_id"])),
            category="WRITE",
            strict=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="drive_upload_file",
            description="Upload a non-restricted local file to Google Drive (requires write scope and explicit approval).",
            parameters={
                "type": "object",
                "properties": {
                    "local_path": {"type": "string"},
                    "name": {"type": "string"},
                    "parent_id": {"type": "string"},
                },
                "required": ["local_path", "name", "parent_id"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(drive.upload_file(args["local_path"], args["name"], args["parent_id"])),
            category="WRITE",
            strict=True,
        )
    )
