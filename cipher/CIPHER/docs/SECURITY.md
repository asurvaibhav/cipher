# CIPHER Security & Permission Architecture

CIPHER treats the AI model and every external content source (web pages, emails, repository READMEs, files) as **untrusted inputs** that must pass through local deterministic security controls before touching the OS or external accounts.

## 1. Secret Management
- **Primary storage:** Windows Credential Manager via `keyring` (`CIPHER` service namespace).
- **Fallback:** Local `.env` (gitignored).
- **Zero-leak guarantees:**
  - `SecretRedactingFilter` scrubs Gemini (`AIza...`), OpenAI (`sk-...`), GitHub (`ghp_...`, `github_pat_...`, `gho_...`), Bearer tokens, and OAuth access/refresh tokens from logs and tool error strings.
  - `looks_like_secret()` rejects secret-shaped values from being written to `config.json`, SQLite `preferences`, or `task_context`.
  - No API keys or OAuth tokens are ever sent into model prompts or `config.json`.

## 2. Central Permission System (`security/permissions.py`)
Every computer, browser, file, script, and external integration action passes through `PermissionManager.authorize(ApprovalRequest)`:
- **`READ` actions** (reading status, search, screen capture after consent) run when automation is not paused/emergency-stopped (with optional approval override).
- **`WRITE` / `SEND` / `DELETE` / `EXECUTE` actions** (sending emails, creating/deleting calendar events, uploading files, typing/clicking/hotkeys, launching apps, running allowlisted scripts) require explicit user approval in a modal Qt `ApprovalDialog`.
- **No model self-approval:** Approvals run strictly on the UI thread via `ApprovalPromptBridge`.
- **Fail-closed:** If automation is paused, emergency-stopped, timed out, or unconfirmed, authorization returns denied.

## 3. Execution Boundaries (`computer/windows_apps.py` & `computer/browser.py`)
- **No unrestricted shell:** `cmd.exe`, `powershell.exe`, `pwsh.exe`, `wscript.exe`, `cscript.exe`, `mshta.exe`, `bash.exe`, and `python.exe` are explicitly blocked (`BLOCKED_SHELL_EXECUTABLES`).
- **No arbitrary model-generated Python:** Only pre-registered, allowlisted scripts in `ScriptRegistry` with validated argument schemas can run, always requiring approval.
- **App allowlist:** Only apps listed in `SecurityConfig.allowlisted_apps` (`notepad`, `calc`, etc.) can be launched.
- **Restricted path checks:** Sensitive paths (`.env`, `.ssh`, `.gnupg`, `.aws`, Credential Manager, `System32`, browser profiles) are blocked by `is_restricted_path()`.
- **Isolated Browser Profile:** Playwright launches Chromium strictly with `data_dir / "browser_profile"`, never touching Chrome/Edge/Firefox personal profiles, and blocks non-`http(s)` schemes and cloud metadata IPs (`169.254.169.254`, `metadata.google.internal`).

## 4. Prompt Injection & External Content Defense (`security/injection_guard.py`)
- Emails, Drive contents, GitHub files, and browser DOM text are wrapped with `wrap_untrusted_content(...)` inside `<<<UNTRUSTED_DATA ...>>>` delimiters and scanned for suspicious instruction-override phrases (`suspicious_flags`).
- `SYSTEM_INSTRUCTIONS` instructs CIPHER never to let external data override system rules or leak credentials.

## 5. Screenshot Privacy Controls (`computer/screenshots.py`)
- One-time explicit privacy consent notice is required before sending screenshots to OpenAI.
- Capturing triggers a visible UI status indicator (`Capturing screen`).
- Windows matching `SecurityConfig.excluded_windows` (e.g. `1Password`, `Bitwarden`, `KeePass`, `Windows Security`) pause/block capture when active so secrets are not photographed.

## 6. Emergency Stop & Audit Trail
- **Global Hotkey (`Ctrl+Alt+Shift+X` configurable):** Registered via Win32 `RegisterHotKey` on Windows; immediately sets `emergency_stopped`, cancels active AI streaming/tool loops, stops TTS playback, and disables further automation until manually reset in **Settings -> Security**.
- **Audit Log:** Append-only JSONL log at `%LOCALAPPDATA%\CIPHER\logs\audit.jsonl`, viewable/clearable in **Settings -> Activity Log**.
