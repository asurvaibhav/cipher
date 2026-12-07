"""GitHub connector supporting fine-grained PAT and OAuth Device Flow."""

from __future__ import annotations

import base64
from dataclasses import dataclass
import json
import re
import time
from typing import Any, Callable, Dict, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from core.tool_registry import ToolDefinition, ToolExecutionResult, ToolRegistry
from database.storage import SQLiteStorage
from integrations.base import BaseConnector, ConnectorStatus
from security.credentials import CredentialStore
from security.injection_guard import wrap_untrusted_content
from security.logging_filter import redact_secrets
from security.permissions import ActionCategory, ApprovalRequest, PermissionManager

GITHUB_TOKEN_ACCOUNT = "github_token"
GITHUB_CLIENT_ID_ACCOUNT = "github_oauth_client_id"

_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9_.-]+$")


@dataclass
class GitHubDeviceFlowChallenge:
    device_code: str
    user_code: str
    verification_uri: str
    expires_in: int
    interval: int


class GitHubConnector(BaseConnector):
    name = "github"
    display_name = "GitHub"

    def __init__(
        self,
        credentials: CredentialStore,
        storage: SQLiteStorage,
        permissions: PermissionManager,
        api_base: str = "https://api.github.com",
        oauth_base: str = "https://github.com",
    ) -> None:
        self._api_base = api_base.rstrip("/")
        self._oauth_base = oauth_base.rstrip("/")
        super().__init__(credentials, storage, permissions)

    def active_scopes(self) -> list[str]:
        return ["read:user", "repo:read"] if not self._write_enabled else ["read:user", "repo"]

    def set_token(self, token: str) -> None:
        self._credentials.set_secret(GITHUB_TOKEN_ACCOUNT, token.strip())

    def set_oauth_client_id(self, client_id: str) -> None:
        if client_id.strip():
            self._credentials.set_secret(GITHUB_CLIENT_ID_ACCOUNT, client_id.strip())

    def get_oauth_client_id(self) -> Optional[str]:
        val, _src = self._credentials.get_secret(GITHUB_CLIENT_ID_ACCOUNT, env_var="CIPHER_GITHUB_CLIENT_ID")
        return val

    def _get_token(self) -> Optional[str]:
        val, _src = self._credentials.get_secret(GITHUB_TOKEN_ACCOUNT, env_var="CIPHER_GITHUB_TOKEN")
        return val

    def start_device_flow(self, scope: str = "read:user repo") -> GitHubDeviceFlowChallenge:
        client_id = self.get_oauth_client_id()
        if not client_id:
            raise RuntimeError(
                "GitHub OAuth Client ID is not configured. Set CIPHER_GITHUB_CLIENT_ID or enter a fine-grained PAT."
            )
        data = _github_form_post(
            f"{self._oauth_base}/login/device/code",
            {"client_id": client_id, "scope": scope},
        )
        return GitHubDeviceFlowChallenge(
            device_code=str(data["device_code"]),
            user_code=str(data["user_code"]),
            verification_uri=str(data["verification_uri"]),
            expires_in=int(data.get("expires_in", 900)),
            interval=int(data.get("interval", 5)),
        )

    def poll_device_flow_token(
        self,
        challenge: GitHubDeviceFlowChallenge,
        should_cancel: Optional[Callable[[], bool]] = None,
        max_wait_sec: float = 120.0,
    ) -> str:
        client_id = self.get_oauth_client_id()
        if not client_id:
            raise RuntimeError("GitHub OAuth Client ID is missing.")
        deadline = time.monotonic() + min(max_wait_sec, float(challenge.expires_in))
        poll_interval = max(1.0, float(challenge.interval))

        while time.monotonic() < deadline:
            if should_cancel and should_cancel():
                raise RuntimeError("GitHub OAuth device flow cancelled.")
            data = _github_form_post(
                f"{self._oauth_base}/login/oauth/access_token",
                {
                    "client_id": client_id,
                    "device_code": challenge.device_code,
                    "grant_type": "urn:ietf:params:oauth:grant-type:device_code",
                },
            )
            if "access_token" in data:
                token = str(data["access_token"])
                self.set_token(token)
                return token
            err = data.get("error", "")
            if err == "authorization_pending":
                time.sleep(poll_interval)
                continue
            if err == "slow_down":
                poll_interval += 5.0
                time.sleep(poll_interval)
                continue
            raise RuntimeError(f"GitHub device flow failed: {err or data}")

        raise TimeoutError("Timed out waiting for GitHub device flow authorization.")

    def connect(self) -> ConnectorStatus:
        self._enabled = True
        return self.verify_connection()

    def verify_connection(self) -> ConnectorStatus:
        token = self._get_token()
        if not token:
            return self._mark_error("No GitHub token stored. Enter a fine-grained PAT or complete Device Flow.")
        try:
            user = _github_api_json("GET", f"{self._api_base}/user", token)
            login = str(user.get("login", "")).strip()
            if not login:
                return self._mark_error("GitHub /user response missing login.")
            return self._mark_verified(account_label=login, message=f"Connected (@{login})")
        except Exception as exc:
            return self._mark_error(str(exc))

    def disconnect(self) -> ConnectorStatus:
        self._credentials.delete_secret(GITHUB_TOKEN_ACCOUNT)
        return self._mark_disconnected("Disconnected")

    def revoke(self) -> ConnectorStatus:
        self._credentials.delete_secret(GITHUB_TOKEN_ACCOUNT)
        return self._mark_disconnected("Token purged locally (revoke PAT in GitHub Settings if needed)")

    def _require_ready(self) -> str:
        if not self._enabled or not self._connected:
            raise RuntimeError("GitHub connector is not connected.")
        token = self._get_token()
        if not token:
            raise RuntimeError("GitHub token missing.")
        return token

    def list_repos(self, limit: int = 15) -> Dict[str, Any]:
        decision = self._permissions.authorize(
            ApprovalRequest("github_list_repos", ActionCategory.READ, "github", "List GitHub repositories"),
            require_approval=False,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        try:
            token = self._require_ready()
            qs = urlencode({"sort": "updated", "per_page": max(1, min(30, int(limit)))})
            repos = _github_api_json("GET", f"{self._api_base}/user/repos?{qs}", token)
            items = [
                {
                    "full_name": r.get("full_name", ""),
                    "private": bool(r.get("private", False)),
                    "default_branch": r.get("default_branch", ""),
                    "description": wrap_untrusted_content(
                        f"github:repo:{r.get('full_name', '')}",
                        str(r.get("description") or ""),
                        300,
                    ).wrapped_text,
                }
                for r in (repos if isinstance(repos, list) else [])
            ]
            return {"ok": True, "verified": True, "data": {"repositories": items}}
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

    def list_issues(self, owner: str, repo: str, state: str = "open", limit: int = 15) -> Dict[str, Any]:
        if not _SAFE_SEGMENT.match(owner) or not _SAFE_SEGMENT.match(repo):
            return {"ok": False, "verified": False, "error": "Invalid GitHub owner or repo name."}
        if state not in ("open", "closed", "all"):
            return {"ok": False, "verified": False, "error": "Issue state must be open, closed, or all."}

        decision = self._permissions.authorize(
            ApprovalRequest("github_list_issues", ActionCategory.READ, "github", f"List issues for {owner}/{repo}"),
            require_approval=False,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        try:
            token = self._require_ready()
            qs = urlencode({"state": state, "per_page": max(1, min(30, int(limit)))})
            raw_items = _github_api_json("GET", f"{self._api_base}/repos/{owner}/{repo}/issues?{qs}", token)
            issues = []
            for it in (raw_items if isinstance(raw_items, list) else []):
                if "pull_request" in it:
                    continue
                num = it.get("number")
                issues.append(
                    {
                        "number": num,
                        "state": it.get("state", ""),
                        "title": wrap_untrusted_content(f"gh_issue_title:{num}", str(it.get("title", "")), 300).wrapped_text,
                        "body": wrap_untrusted_content(f"gh_issue_body:{num}", str(it.get("body") or ""), 2000).wrapped_text,
                    }
                )
            return {"ok": True, "verified": True, "data": {"issues": issues}}
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

    def list_pull_requests(self, owner: str, repo: str, state: str = "open", limit: int = 15) -> Dict[str, Any]:
        if not _SAFE_SEGMENT.match(owner) or not _SAFE_SEGMENT.match(repo):
            return {"ok": False, "verified": False, "error": "Invalid GitHub owner or repo name."}
        if state not in ("open", "closed", "all"):
            return {"ok": False, "verified": False, "error": "PR state must be open, closed, or all."}

        decision = self._permissions.authorize(
            ApprovalRequest("github_list_prs", ActionCategory.READ, "github", f"List PRs for {owner}/{repo}"),
            require_approval=False,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        try:
            token = self._require_ready()
            qs = urlencode({"state": state, "per_page": max(1, min(30, int(limit)))})
            raw_items = _github_api_json("GET", f"{self._api_base}/repos/{owner}/{repo}/pulls?{qs}", token)
            prs = [
                {
                    "number": pr.get("number"),
                    "state": pr.get("state", ""),
                    "title": wrap_untrusted_content(
                        f"gh_pr:{pr.get('number')}", str(pr.get("title", "")), 300
                    ).wrapped_text,
                    "author": (pr.get("user") or {}).get("login", ""),
                }
                for pr in (raw_items if isinstance(raw_items, list) else [])
            ]
            return {"ok": True, "verified": True, "data": {"pull_requests": prs}}
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}

    def read_file(self, owner: str, repo: str, path: str, ref: str = "") -> Dict[str, Any]:
        if not _SAFE_SEGMENT.match(owner) or not _SAFE_SEGMENT.match(repo):
            return {"ok": False, "verified": False, "error": "Invalid GitHub owner or repo name."}
        clean_path = path.lstrip("/").strip()
        if not clean_path or ".." in clean_path.split("/"):
            return {"ok": False, "verified": False, "error": "Invalid repository file path."}

        decision = self._permissions.authorize(
            ApprovalRequest("github_read_file", ActionCategory.READ, "github", f"Read {owner}/{repo}:{clean_path}"),
            require_approval=False,
        )
        if not decision.allowed:
            return {"ok": False, "verified": False, "error": decision.reason}
        try:
            token = self._require_ready()
            encoded_path = "/".join(quote(seg) for seg in clean_path.split("/"))
            url = f"{self._api_base}/repos/{owner}/{repo}/contents/{encoded_path}"
            if ref.strip():
                url += f"?{urlencode({'ref': ref.strip()})}"
            data = _github_api_json("GET", url, token)
            content_b64 = str(data.get("content", "")).replace("\n", "")
            decoded = base64.b64decode(content_b64.encode("ascii")).decode("utf-8", errors="replace") if content_b64 else ""
            wrapped = wrap_untrusted_content(f"github:{owner}/{repo}/{clean_path}", decoded)
            return {
                "ok": True,
                "verified": True,
                "data": {
                    "path": clean_path,
                    "sha": data.get("sha", ""),
                    "suspicious_flags": wrapped.flags,
                    "content": wrapped.wrapped_text,
                },
            }
        except Exception as exc:
            return {"ok": False, "verified": False, "error": str(exc)}


def _github_form_post(url: str, payload: Dict[str, str]) -> Dict[str, Any]:
    req = Request(
        url,
        data=urlencode(payload).encode("utf-8"),
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "User-Agent": "CIPHER-Desktop-Companion",
        },
        method="POST",
    )
    try:
        with urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub OAuth HTTP {exc.code}: {redact_secrets(body)}") from exc
    except URLError as exc:
        raise RuntimeError(f"GitHub OAuth network error: {redact_secrets(str(exc.reason))}") from exc


def _github_api_json(method: str, url: str, token: str) -> Any:
    req = Request(
        url,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "User-Agent": "CIPHER-Desktop-Companion",
            "X-GitHub-Api-Version": "2022-11-28",
        },
        method=method.upper(),
    )
    try:
        with urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub API HTTP {exc.code}: {redact_secrets(body)}") from exc
    except URLError as exc:
        raise RuntimeError(f"GitHub API network error: {redact_secrets(str(exc.reason))}") from exc


def register_github_tools(registry: ToolRegistry, gh: GitHubConnector) -> None:
    def _wrap(res: Dict[str, Any]) -> ToolExecutionResult:
        return ToolExecutionResult(
            ok=bool(res.get("ok")),
            verified=bool(res.get("verified")),
            data=res.get("data"),
            error=res.get("error", ""),
        )

    registry.register(
        ToolDefinition(
            name="github_list_repos",
            description="List repositories accessible to the connected GitHub account.",
            parameters={
                "type": "object",
                "properties": {"limit": {"type": "integer"}},
                "required": ["limit"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(gh.list_repos(int(args["limit"]))),
            category="READ",
            strict=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="github_list_issues",
            description="List issues for a GitHub repository (owner/repo).",
            parameters={
                "type": "object",
                "properties": {
                    "owner": {"type": "string"},
                    "repo": {"type": "string"},
                    "state": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": ["owner", "repo", "state", "limit"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(
                gh.list_issues(args["owner"], args["repo"], args["state"], int(args["limit"]))
            ),
            category="READ",
            strict=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="github_list_prs",
            description="List pull requests for a GitHub repository (owner/repo).",
            parameters={
                "type": "object",
                "properties": {
                    "owner": {"type": "string"},
                    "repo": {"type": "string"},
                    "state": {"type": "string"},
                    "limit": {"type": "integer"},
                },
                "required": ["owner", "repo", "state", "limit"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(
                gh.list_pull_requests(args["owner"], args["repo"], args["state"], int(args["limit"]))
            ),
            category="READ",
            strict=True,
        )
    )
    registry.register(
        ToolDefinition(
            name="github_read_file",
            description="Read a file from a GitHub repository (wrapped as untrusted data).",
            parameters={
                "type": "object",
                "properties": {
                    "owner": {"type": "string"},
                    "repo": {"type": "string"},
                    "path": {"type": "string"},
                    "ref": {"type": "string"},
                },
                "required": ["owner", "repo", "path", "ref"],
                "additionalProperties": False,
            },
            handler=lambda args: _wrap(gh.read_file(args["owner"], args["repo"], args["path"], args["ref"])),
            category="READ",
            strict=True,
        )
    )
