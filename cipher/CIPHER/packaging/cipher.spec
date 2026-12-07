# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for CIPHER — Personal AI Desktop Companion (Windows 10/11).

Build from CIPHER/ directory:
    pyinstaller --clean packaging/cipher.spec

Playwright Chromium handling:
  Option A (smaller installer, recommended): Build without bundling Chromium inside the exe,
    and run `playwright install chromium` on the target Windows machine (stored in
    `%LOCALAPPDATA%\\ms-playwright`). `computer/browser.py` auto-discovers it.
  Option B (self-contained folder): Set `CIPHER_BUNDLE_PLAYWRIGHT=1` before running PyInstaller
    after installing Chromium locally with `set PLAYWRIGHT_BROWSERS_PATH=0 && playwright install chromium`
    or copying `%LOCALAPPDATA%\\ms-playwright` into `dist\\CIPHER\\ms-playwright`.
"""

from __future__ import annotations

import os
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

block_cipher = None

# PyInstaller executes spec files from the working directory or spec parent.
SPEC_DIR = Path(SPECPATH).resolve()
PROJECT_DIR = SPEC_DIR.parent

datas = [
    (str(PROJECT_DIR / ".env.example"), "."),
    (str(PROJECT_DIR / "docs"), "docs"),
]

# Optional character PNG assets if present
assets_dir = PROJECT_DIR / "assets"
if assets_dir.exists():
    datas.append((str(assets_dir), "assets"))

# Optional self-contained Playwright Chromium browsers if CIPHER_BUNDLE_PLAYWRIGHT=1
if os.environ.get("CIPHER_BUNDLE_PLAYWRIGHT") == "1":
    local_browsers = Path(os.environ.get("LOCALAPPDATA", "")) / "ms-playwright"
    if local_browsers.exists():
        datas.append((str(local_browsers), "ms-playwright"))

hiddenimports = [
    "keyring.backends",
    "keyring.backends.Windows",
    "markdown",
    "sqlite3",
]
hiddenimports += collect_submodules("keyring.backends")
hiddenimports += collect_submodules("google.auth")
hiddenimports += collect_submodules("google_auth_oauthlib")
hiddenimports += collect_submodules("googleapiclient")

# Include optional runtime modules if installed in the build venv
for optional_pkg in ("playwright", "webrtcvad", "sounddevice", "pywinauto", "mss"):
    try:
        datas += collect_data_files(optional_pkg)
    except Exception:
        pass

a = Analysis(
    [str(PROJECT_DIR / "main.py")],
    pathex=[str(PROJECT_DIR)],
    binaries=[],
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=["tkinter", "matplotlib"],
    win_no_prefer_redirects=False,
    win_private_assemblies=False,
    cipher=block_cipher,
    noarchive=False,
)

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="CIPHER",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="CIPHER",
)
