"""Secure credential storage for CIPHER.

Primary storage: Windows Credential Manager (or OS keyring) via `keyring`.
Fallback: `.env` file (gitignored) and process environment variables.
Credentials are never written to config.json, SQLite, or logs.
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from config import get_project_root

try:
    import keyring
    from keyring.errors import KeyringError
except ImportError:  # pragma: no cover - optional in minimal test environment
    keyring = None  # type: ignore[assignment]

    class KeyringError(Exception):  # type: ignore[no-redef]
        pass


try:
    from dotenv import dotenv_values
except ImportError:  # pragma: no cover
    dotenv_values = None  # type: ignore[assignment]

logger = logging.getLogger("cipher.credentials")

KEYRING_SERVICE = "CIPHER"
GEMINI_KEY_ACCOUNT = "gemini_api_key"
OPENAI_KEY_ACCOUNT = "openai_api_key"

_SECRET_VALUE_PATTERNS = (
    re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{16,}\b"),
    re.compile(r"\bAIza[0-9A-Za-z_-]{20,}\b"),
    re.compile(r"\bya29\.[0-9A-Za-z_-]{20,}\b"),
)


def looks_like_secret(value: str) -> bool:
    """Return True if text contains common API key or OAuth token signatures."""
    if not value:
        return False
    return any(p.search(value) for p in _SECRET_VALUE_PATTERNS)


@dataclass
class CredentialStatus:
    configured: bool
    source: str  # "keyring", "env", or "none"
    masked_preview: str = ""


class CredentialStore:
    """Manages secrets via OS keyring with optional .env/environment fallback."""

    def __init__(
        self,
        env_path: Optional[Path] = None,
        service_name: str = KEYRING_SERVICE,
        keyring_backend=None,
    ) -> None:
        self._service_name = service_name
        self._env_path = env_path if env_path is not None else (get_project_root() / ".env")
        self._keyring = keyring_backend if keyring_backend is not None else keyring

    @property
    def keyring_available(self) -> bool:
        return self._keyring is not None

    def set_secret(self, account: str, secret_value: str) -> bool:
        cleaned = secret_value.strip()
        if not cleaned:
            raise ValueError("Secret value cannot be empty.")
        if not self._keyring:
            raise RuntimeError(
                "Python 'keyring' package is unavailable. Store the API key in .env instead."
            )
        try:
            self._keyring.set_password(self._service_name, account, cleaned)
            return True
        except Exception as exc:
            logger.error("Failed to store secret '%s' in keyring: %s", account, exc)
            raise RuntimeError(f"Unable to store credential in OS keyring: {exc}") from exc

    def get_secret(self, account: str, env_var: Optional[str] = None) -> tuple[Optional[str], str]:
        """Return (secret_value, source) where source is 'keyring', 'env', or 'none'."""
        if self._keyring:
            try:
                val = self._keyring.get_password(self._service_name, account)
                if val and val.strip():
                    return val.strip(), "keyring"
            except Exception as exc:
                logger.warning("Keyring lookup failed for '%s': %s", account, exc)

        if env_var:
            env_val = os.environ.get(env_var, "").strip()
            if env_val:
                return env_val, "env"

            dotenv_map = self._read_dotenv()
            file_val = (dotenv_map.get(env_var) or "").strip()
            if file_val:
                return file_val, "env"

        return None, "none"

    def delete_secret(self, account: str) -> bool:
        if not self._keyring:
            return False
        try:
            self._keyring.delete_password(self._service_name, account)
            return True
        except Exception:
            return False

    def set_openai_api_key(self, api_key: str) -> bool:
        return self.set_secret(OPENAI_KEY_ACCOUNT, api_key)

    def set_gemini_api_key(self, api_key: str) -> bool:
        return self.set_secret(GEMINI_KEY_ACCOUNT, api_key)

    def get_gemini_api_key(self) -> Optional[str]:
        val, _src = self.get_secret(GEMINI_KEY_ACCOUNT, env_var="GEMINI_API_KEY")
        return val

    def delete_gemini_api_key(self) -> bool:
        return self.delete_secret(GEMINI_KEY_ACCOUNT)

    def get_gemini_key_status(self) -> CredentialStatus:
        val, src = self.get_secret(GEMINI_KEY_ACCOUNT, env_var="GEMINI_API_KEY")
        if not val:
            return CredentialStatus(configured=False, source="none", masked_preview="")
        if len(val) <= 10:
            masked = "*" * len(val)
        else:
            masked = f"{val[:5]}...{val[-4:]}"
        return CredentialStatus(configured=True, source=src, masked_preview=masked)

    def get_openai_api_key(self) -> Optional[str]:
        val, _src = self.get_secret(OPENAI_KEY_ACCOUNT, env_var="OPENAI_API_KEY")
        return val

    def delete_openai_api_key(self) -> bool:
        return self.delete_secret(OPENAI_KEY_ACCOUNT)

    def get_openai_key_status(self) -> CredentialStatus:
        val, src = self.get_secret(OPENAI_KEY_ACCOUNT, env_var="OPENAI_API_KEY")
        if not val:
            return CredentialStatus(configured=False, source="none", masked_preview="")
        if len(val) <= 10:
            masked = "*" * len(val)
        else:
            masked = f"{val[:5]}...{val[-4:]}"
        return CredentialStatus(configured=True, source=src, masked_preview=masked)

    def _read_dotenv(self) -> dict[str, str]:
        if not self._env_path.exists():
            return {}
        if dotenv_values is not None:
            raw = dotenv_values(self._env_path)
            return {k: str(v) for k, v in raw.items() if v is not None}

        # Lightweight pure-Python .env fallback
        parsed: dict[str, str] = {}
        try:
            for line in self._env_path.read_text(encoding="utf-8").splitlines():
                stripped = line.strip()
                if not stripped or stripped.startswith("#") or "=" not in stripped:
                    continue
                k, v = stripped.split("=", 1)
                parsed[k.strip()] = v.strip().strip('"').strip("'")
        except OSError:
            pass
        return parsed
