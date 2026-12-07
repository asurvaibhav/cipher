"""Google OAuth 2.0 Desktop flow (loopback redirect + PKCE) and keyring token storage.

Important Google Cloud Notes:
- Apps in Google OAuth "Testing" publishing status issue refresh tokens that expire after 7 days.
- Gmail scopes (`gmail.readonly`, `gmail.send`, `gmail.compose`) are sensitive/restricted scopes
  requiring explicit Google Cloud test user registration while in Testing mode.
"""

from __future__ import annotations

import base64
from dataclasses import dataclass
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import logging
import secrets
import threading
import time
from typing import Any, Callable, Dict, Optional
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlencode, urlparse
from urllib.request import Request, urlopen
import webbrowser

from security.credentials import CredentialStore
from security.logging_filter import redact_secrets

logger = logging.getLogger("cipher.google_auth")

GOOGLE_AUTH_ENDPOINT = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_ENDPOINT = "https://oauth2.googleapis.com/token"
GOOGLE_REVOKE_ENDPOINT = "https://oauth2.googleapis.com/revoke"
GOOGLE_TOKEN_KEYRING_PREFIX = "google_oauth_token:"
GOOGLE_CLIENT_ID_ACCOUNT = "google_oauth_client_id"
GOOGLE_CLIENT_SECRET_ACCOUNT = "google_oauth_client_secret"


@dataclass
class GoogleTokenBundle:
    access_token: str
    refresh_token: str = ""
    expires_at: float = 0.0
    scope: str = ""
    token_type: str = "Bearer"

    def is_expired(self, skew_sec: float = 60.0) -> bool:
        if self.expires_at <= 0:
            return False
        return time.time() >= (self.expires_at - skew_sec)

    def to_json(self) -> str:
        return json.dumps(
            {
                "access_token": self.access_token,
                "refresh_token": self.refresh_token,
                "expires_at": self.expires_at,
                "scope": self.scope,
                "token_type": self.token_type,
            }
        )

    @classmethod
    def from_json(cls, raw: str) -> "GoogleTokenBundle":
        data = json.loads(raw)
        return cls(
            access_token=str(data.get("access_token", "")),
            refresh_token=str(data.get("refresh_token", "")),
            expires_at=float(data.get("expires_at", 0.0)),
            scope=str(data.get("scope", "")),
            token_type=str(data.get("token_type", "Bearer")),
        )


def generate_pkce_pair() -> tuple[str, str]:
    """Generate RFC 7636 PKCE (code_verifier, S256 code_challenge)."""
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode("ascii")
    digest = hashlib.sha256(verifier.encode("ascii")).digest()
    challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode("ascii")
    return verifier, challenge


class GoogleOAuthManager:
    """Executes Google Desktop OAuth 2.0 loopback + PKCE flow and stores tokens in keyring."""

    def __init__(
        self,
        credentials: CredentialStore,
        auth_endpoint: str = GOOGLE_AUTH_ENDPOINT,
        token_endpoint: str = GOOGLE_TOKEN_ENDPOINT,
        revoke_endpoint: str = GOOGLE_REVOKE_ENDPOINT,
        browser_opener: Optional[Callable[[str], bool]] = None,
    ) -> None:
        self._credentials = credentials
        self._auth_endpoint = auth_endpoint
        self._token_endpoint = token_endpoint
        self._revoke_endpoint = revoke_endpoint
        self._browser_opener = browser_opener or webbrowser.open

    def set_client_config(self, client_id: str, client_secret: str = "") -> None:
        if client_id.strip():
            self._credentials.set_secret(GOOGLE_CLIENT_ID_ACCOUNT, client_id.strip())
        if client_secret.strip():
            self._credentials.set_secret(GOOGLE_CLIENT_SECRET_ACCOUNT, client_secret.strip())

    def get_client_id(self) -> Optional[str]:
        val, _src = self._credentials.get_secret(
            GOOGLE_CLIENT_ID_ACCOUNT,
            env_var="CIPHER_GOOGLE_CLIENT_ID",
        )
        return val

    def get_client_secret(self) -> str:
        val, _src = self._credentials.get_secret(
            GOOGLE_CLIENT_SECRET_ACCOUNT,
            env_var="CIPHER_GOOGLE_CLIENT_SECRET",
        )
        return val or ""

    def load_tokens(self, account_key: str) -> Optional[GoogleTokenBundle]:
        raw, _src = self._credentials.get_secret(f"{GOOGLE_TOKEN_KEYRING_PREFIX}{account_key}")
        if not raw:
            return None
        try:
            return GoogleTokenBundle.from_json(raw)
        except Exception:
            return None

    def save_tokens(self, account_key: str, bundle: GoogleTokenBundle) -> None:
        self._credentials.set_secret(f"{GOOGLE_TOKEN_KEYRING_PREFIX}{account_key}", bundle.to_json())

    def delete_tokens(self, account_key: str) -> None:
        self._credentials.delete_secret(f"{GOOGLE_TOKEN_KEYRING_PREFIX}{account_key}")

    def run_pkce_flow(
        self,
        account_key: str,
        scopes: list[str],
        timeout_sec: float = 120.0,
    ) -> GoogleTokenBundle:
        """Start local 127.0.0.1 loopback server, launch browser consent, and exchange code with PKCE."""
        client_id = self.get_client_id()
        if not client_id:
            raise RuntimeError(
                "Google OAuth Client ID is not configured. Add it in Settings -> Connectors "
                "or set CIPHER_GOOGLE_CLIENT_ID in .env."
            )
        if not scopes:
            raise ValueError("At least one OAuth scope is required.")

        verifier, challenge = generate_pkce_pair()
        expected_state = secrets.token_urlsafe(24)

        result_box: Dict[str, Any] = {}
        done_event = threading.Event()

        class _CallbackHandler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args) -> None:  # noqa: A002
                return

            def do_GET(self) -> None:  # noqa: N802
                parsed = urlparse(self.path)
                if parsed.path != "/callback":
                    self.send_response(404)
                    self.end_headers()
                    return
                params = parse_qs(parsed.query)
                result_box["state"] = (params.get("state") or [""])[0]
                result_box["code"] = (params.get("code") or [""])[0]
                result_box["error"] = (params.get("error") or [""])[0]

                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                if result_box["error"]:
                    body = "<h2>CIPHER Authorization Cancelled</h2><p>You may close this tab.</p>"
                else:
                    body = "<h2>CIPHER Authorized</h2><p>You may close this browser tab and return to CIPHER.</p>"
                self.wfile.write(body.encode("utf-8"))
                done_event.set()

        server = HTTPServer(("127.0.0.1", 0), _CallbackHandler)
        port = server.server_address[1]
        redirect_uri = f"http://127.0.0.1:{port}/callback"

        serve_thread = threading.Thread(target=self._serve_once, args=(server, done_event), daemon=True)
        serve_thread.start()

        auth_params = {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(scopes),
            "state": expected_state,
            "code_challenge": challenge,
            "code_challenge_method": "S256",
            "access_type": "offline",
            "prompt": "consent",
        }
        auth_url = f"{self._auth_endpoint}?{urlencode(auth_params)}"

        try:
            self._browser_opener(auth_url)
            if not done_event.wait(timeout=timeout_sec):
                raise TimeoutError("Timed out waiting for Google OAuth browser consent.")
        finally:
            try:
                server.server_close()
            except Exception:
                pass

        if result_box.get("error"):
            raise RuntimeError(f"Google OAuth authorization denied: {result_box['error']}")
        if result_box.get("state") != expected_state:
            raise RuntimeError("Google OAuth state mismatch (possible CSRF); aborting.")
        code = result_box.get("code", "")
        if not code:
            raise RuntimeError("Google OAuth callback did not return an authorization code.")

        bundle = self._exchange_code(
            client_id=client_id,
            client_secret=self.get_client_secret(),
            code=code,
            redirect_uri=redirect_uri,
            code_verifier=verifier,
        )
        self.save_tokens(account_key, bundle)
        return bundle

    @staticmethod
    def _serve_once(server: HTTPServer, done_event: threading.Event) -> None:
        server.timeout = 0.5
        while not done_event.is_set():
            server.handle_request()

    def _exchange_code(
        self,
        client_id: str,
        client_secret: str,
        code: str,
        redirect_uri: str,
        code_verifier: str,
    ) -> GoogleTokenBundle:
        payload = {
            "client_id": client_id,
            "code": code,
            "code_verifier": code_verifier,
            "grant_type": "authorization_code",
            "redirect_uri": redirect_uri,
        }
        if client_secret:
            payload["client_secret"] = client_secret
        data = _http_form_post(self._token_endpoint, payload)
        expires_in = float(data.get("expires_in", 3600))
        return GoogleTokenBundle(
            access_token=str(data["access_token"]),
            refresh_token=str(data.get("refresh_token", "")),
            expires_at=time.time() + expires_in,
            scope=str(data.get("scope", "")),
            token_type=str(data.get("token_type", "Bearer")),
        )

    def refresh_access_token(self, account_key: str) -> GoogleTokenBundle:
        bundle = self.load_tokens(account_key)
        if bundle is None or not bundle.refresh_token:
            raise RuntimeError("No refresh token stored; reconnect Google account.")
        client_id = self.get_client_id()
        if not client_id:
            raise RuntimeError("Google OAuth Client ID is missing.")

        payload = {
            "client_id": client_id,
            "refresh_token": bundle.refresh_token,
            "grant_type": "refresh_token",
        }
        client_secret = self.get_client_secret()
        if client_secret:
            payload["client_secret"] = client_secret

        data = _http_form_post(self._token_endpoint, payload)
        expires_in = float(data.get("expires_in", 3600))
        updated = GoogleTokenBundle(
            access_token=str(data["access_token"]),
            refresh_token=str(data.get("refresh_token") or bundle.refresh_token),
            expires_at=time.time() + expires_in,
            scope=str(data.get("scope") or bundle.scope),
            token_type=str(data.get("token_type", "Bearer")),
        )
        self.save_tokens(account_key, updated)
        return updated

    def get_valid_access_token(self, account_key: str) -> str:
        bundle = self.load_tokens(account_key)
        if bundle is None or not bundle.access_token:
            raise RuntimeError(f"Google account '{account_key}' is not connected.")
        if bundle.is_expired():
            bundle = self.refresh_access_token(account_key)
        return bundle.access_token

    def revoke_tokens(self, account_key: str) -> bool:
        bundle = self.load_tokens(account_key)
        revoked_upstream = False
        if bundle is not None:
            token_to_revoke = bundle.refresh_token or bundle.access_token
            if token_to_revoke:
                try:
                    _http_form_post(self._revoke_endpoint, {"token": token_to_revoke}, expect_json=False)
                    revoked_upstream = True
                except Exception as exc:
                    logger.warning("Upstream Google token revocation warning: %s", redact_secrets(str(exc)))
        self.delete_tokens(account_key)
        return revoked_upstream


def _http_form_post(url: str, form_data: Dict[str, str], expect_json: bool = True) -> Dict[str, Any]:
    encoded = urlencode(form_data).encode("utf-8")
    req = Request(
        url,
        data=encoded,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urlopen(req, timeout=20) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if not expect_json:
                return {"status": resp.status}
            return json.loads(raw)
    except HTTPError as exc:
        body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"OAuth HTTP {exc.code}: {redact_secrets(body)}") from exc
    except URLError as exc:
        raise RuntimeError(f"OAuth network failure: {redact_secrets(str(exc.reason))}") from exc


def google_api_json(
    method: str,
    url: str,
    access_token: str,
    body: Optional[Dict[str, Any]] = None,
    raw_bytes: Optional[bytes] = None,
    content_type: str = "application/json",
) -> Dict[str, Any]:
    """Execute an authenticated Google REST API call returning JSON (or {} on 204)."""
    data: Optional[bytes] = None
    headers = {"Authorization": f"Bearer {access_token}"}
    if raw_bytes is not None:
        data = raw_bytes
        headers["Content-Type"] = content_type
    elif body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urlopen(req, timeout=25) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            if not raw.strip():
                return {"status": resp.status}
            return json.loads(raw)
    except HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Google API HTTP {exc.code}: {redact_secrets(err_body)}") from exc
    except URLError as exc:
        raise RuntimeError(f"Google API network error: {redact_secrets(str(exc.reason))}") from exc
