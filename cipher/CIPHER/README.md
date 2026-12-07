# CIPHER — Personal AI Desktop Companion

**CIPHER** is a native Windows 10/11 animated AI desktop companion built with **Python (3.11–3.13)** and **PySide6**.  
It lives as a small futuristic white/cyan desktop robot (`QPainter`), provides a native dark-navy chat window powered by **Google Gemini**, executes permission-gated Windows & isolated Playwright browser actions, connects to Google Workspace & GitHub via real user-authorized OAuth, and supports optional Push-to-Talk voice.

---

## 1. Windows 10/11 Installation (From Source)

Prerequisites: **Windows 10 or Windows 11**, **Python 3.11–3.13**.

```powershell
cd CIPHER
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
playwright install chromium
python main.py
```

Optional CLI flag to start directly in the system tray:

```powershell
python main.py --minimized
```

---

## 2. Configuration & Secret Setup

### Gemini API Key (Required for AI Chat)
1. Left-click CIPHER (or right-click tray/robot -> **Settings**).
2. Go to **AI Engine** and paste your Gemini API key, then click **Save Settings**.
   - **Primary storage:** Windows Credential Manager (`keyring`).
   - **Fallback:** Copy `.env.example` to `.env` inside `CIPHER/` and set `GEMINI_API_KEY=...` (`.env` is gitignored).
3. **Model ID:** Defaults to `gemini-2.5-flash`. You can type any Gemini model ID.

The existing optional voice and OpenAI computer-use integrations still use OpenAI separately; set `OPENAI_API_KEY` in `.env` if you use those features. CIPHER chat uses Gemini.

---

## 3. Connector Setup (Optional External Services)

All connectors start **disconnected** and **read-only** by default. Status becomes **Connected** only after a verified authenticated API call succeeds.

### A. Google (Gmail, Google Calendar, Google Drive)
CIPHER uses **OAuth 2.0 Desktop Loopback Redirect + PKCE (`S256`)** without bundling any shared client secret.

1. Open [Google Cloud Console](https://console.cloud.google.com/) and create/select a project.
2. Enable **Gmail API**, **Google Calendar API**, and **Google Drive API**.
3. Configure the **OAuth consent screen**:
   - Choose **External** (or Internal for Workspace).
   - While in **Testing** mode, add your Google account under **Test users** (or Google will block consent with `Error 403: access_denied`).
   - **Important Google Limitations:**
     - Apps in **Testing** mode issue **refresh tokens that expire after 7 days** (re-authorize via **Connect / Re-verify** when expired).
     - Gmail (`gmail.readonly`, `gmail.send`) and full Drive scopes are **sensitive/restricted** if published publicly without Google app verification. Personal use with your own project + Test User works cleanly.
4. Create Credentials -> **OAuth client ID** -> Application type: **Desktop app**.
5. Copy the **Client ID**, paste it in **Settings -> Connectors -> Google Client ID**, and click **Save ID** (or set `CIPHER_GOOGLE_CLIENT_ID` in `.env`).
6. Click **Connect** beside **Google Gmail**, **Google Calendar**, or **Google Drive**. Check **Write** only when you intentionally want send/create/delete/upload capabilities.

### B. GitHub
1. Either paste a **GitHub Fine-Grained Personal Access Token (PAT)** into **Settings -> Connectors -> GitHub PAT** and click **Save Token**,  
   **OR** use OAuth Device Flow by setting `CIPHER_GITHUB_CLIENT_ID` in `.env` and connecting.
2. Start with read-only permissions (`repo` read, `issues` read). Write actions (`create_issue`) require enabling the **Write** checkbox and confirming the approval dialog.

### C. Unimplemented Connectors
`Notion`, `Spotify`, `Outlook`, `Microsoft Teams`, and `WhatsApp` remain transparently listed as **`Not implemented`** (`ExtensibleConnectorManager` provides the plugin descriptor pattern for adding official APIs later without modifying core code).

---

## 4. Optional Voice Mode (Push-to-Talk)
- Voice is **disabled by default** and never required to start or chat.
- There is **no background microphone recording**; audio captures only while holding the **Talk** button.
- To enable: **Settings -> Memory & Voice**, check **Enable optional Push-to-Talk Voice**, check the **OpenAI audio disclosure**, pick a TTS voice (`alloy`, `coral`, `verse`, etc.), and click **Save Settings**.
- If `sounddevice`, `numpy`, or a microphone is unavailable, CIPHER disables the **Talk** button cleanly and keeps text chat fully functional.

---

## 5. Security, Permissions & Data Location
- Full details: [`docs/SECURITY.md`](docs/SECURITY.md).
- Non-secret settings, SQLite database (`cipher.db`), logs (`audit.jsonl`, `cipher.log`), and isolated Chromium profile (`browser_profile/`) live under `%LOCALAPPDATA%\CIPHER\`.
- Emergency Stop global hotkey: **`Ctrl+Alt+Shift+X`** (configurable). Cancels active AI/tool tasks, stops speech, and pauses all automation.

---

## 6. Packaging Standalone Windows Executable (PyInstaller)

From `CIPHER\` in PowerShell on Windows 10/11:

```powershell
# Standard build (uses %LOCALAPPDATA%\ms-playwright Chromium installed via `playwright install chromium`)
.\packaging\build_windows.ps1

# Self-contained build (bundles Chromium inside dist\CIPHER\ms-playwright\)
.\packaging\build_windows.ps1 -BundleChromium
```

Or invoke PyInstaller directly:

```powershell
pyinstaller --clean packaging/cipher.spec
```

Output executable: `CIPHER\dist\CIPHER\CIPHER.exe`.  
When distributing without `-BundleChromium`, run `playwright install chromium` once on the target Windows machine before using browser automation.

---

## 7. Running Tests

```powershell
cd CIPHER
$env:QT_QPA_PLATFORM = "offscreen"
pytest -v
```

Pure-Python core suite (no Qt/GUI required):

```bash
python3 -m compileall -q CIPHER
python3 -m unittest discover -s CIPHER/tests -p "test_phase*_core.py" -v
```

---

## 8. Troubleshooting

| Issue | Resolution |
|---|---|
| Gemini key rejected / missing | Verify the key in **Settings -> AI Engine** (`keyring` or `.env`). Confirm no trailing whitespace. |
| Model not found | Change Model ID in **Settings -> AI Engine** and enter a Gemini model ID available to your API key. |
| Playwright says Chromium executable missing | Run `playwright install chromium` inside `.venv`, or bundle with `-BundleChromium`. |
| Google OAuth shows `access_denied` / expires weekly | Ensure your Google account is listed under **Test users** in Google Cloud Console; Testing-mode refresh tokens expire every 7 days. |
| Talk button stays disabled | Ensure both **Voice** and **OpenAI audio disclosure** are checked in **Settings -> Memory & Voice**, and verify microphone/PortAudio drivers. |
| Corrupt `config.json` or `cipher.db` | CIPHER automatically quarantines corrupt files (`*.corrupt.*`) and re-initializes clean defaults on startup. |

---

## 9. Final Implementation & Verification Status

| Area | Implemented | Verification Status (Linux CI Sandbox vs Windows) | Known Limitations |
|---|---|---|---|
| Desktop Robot, 7 Animations, Tray, Chat UI, Settings UI, Single Instance | Yes (`app/*`) | Pure-Python core tests (`test_phase1_core.py`) **executed-passed**; Qt UI tests (`test_phase1_qt_ui.py`) **written, not executed** (no PySide6 in Linux sandbox). | Real multi-monitor DPI & tray rendering requires Windows 10/11 execution. |
| Gemini API, Streaming, Tool Loop, Keyring, SQLite Memory | Yes (`core/*`, `database/*`, `security/credentials.py`) | Pure-Python unit tests with fake provider streams & keyring (`test_phase2_core.py`); Qt bridge tests (`test_phase2_qt.py`). | Live Gemini API calls require the user's real API key at runtime. |
| Permissions, Approval Dialogs, Audit Log, Win32 Hotkey Stop, Screenshots, Desktop/Apps, Playwright Browser, Computer-Use | Yes (`security/*`, `computer/*`) | Permission/audit/guard/browser-queue/computer-use tests (`test_phase3_core.py`) **executed-passed**; `test_phase3_qt.py` **written, not executed**. | Win32 `RegisterHotKey`, `pywinauto`, `mss`, `PyAutoGUI`, and Chromium require Windows desktop runtime. `computer_use_preview` depends on OpenAI account access. |
| Google OAuth (PKCE), Gmail, Calendar, Drive, GitHub | Yes (`integrations/*`) | Local HTTP OAuth/API server tests (`test_phase4_core.py`) **executed-passed**; `test_phase4_qt.py` **written, not executed**. | Real OAuth tokens require user's Google Client ID / GitHub credentials; Google Testing apps expire refresh tokens after 7 days. |
| Optional Push-to-Talk Voice (VAD, STT/TTS, Interruptible Playback), Relevance Memory, Connector Extensibility | Yes (`voice/*`, `core/memory.py`, `integrations/extensibility.py`) | Pure-Python tests (`test_phase5_core.py`) **executed-passed**; `test_phase5_qt.py` **written, not executed**. | Real mic/speaker I/O requires Windows PortAudio/`sounddevice` & microphone hardware; `webrtcvad-wheels` is Windows-only. |
| Hardening (DB/Config corruption recovery), Windows Startup (`winreg`), PyInstaller Packaging & Docs | Yes (`app/startup.py`, `packaging/*`, `docs/SECURITY.md`) | Pure-Python tests (`test_phase6_core.py`) **executed-passed**; `test_phase6_qt.py` **written, not executed**. | PyInstaller `.exe` build and live `HKCU\...\Run` registry login check must be run on Windows 10/11. |
