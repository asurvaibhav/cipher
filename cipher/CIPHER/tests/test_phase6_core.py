"""Phase 6 pure-Python tests: Windows startup helper, DB/config hardening, Playwright discovery, and packaging deliverables."""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.startup import RUN_KEY_PATH, WindowsStartupManager  # noqa: E402
from computer.browser import BrowserController, configure_playwright_env  # noqa: E402
from config import AppConfig, ConfigManager  # noqa: E402
from database.storage import SQLiteStorage  # noqa: E402
from security.audit import AuditLogger  # noqa: E402
from security.permissions import PermissionManager  # noqa: E402


class _FakeRegKey:
    def __init__(self, store: dict[tuple[str, str], str], path: str) -> None:
        self._store = store
        self._path = path

    def __enter__(self) -> "_FakeRegKey":
        return self

    def __exit__(self, _exc_type, _exc, _tb) -> None:
        return None


class _FakeWinReg:
    HKEY_CURRENT_USER = "HKCU"
    KEY_READ = 1
    KEY_SET_VALUE = 2
    REG_SZ = 1

    def __init__(self) -> None:
        self.values: dict[tuple[str, str], str] = {}

    def OpenKey(self, root, path: str, _res: int, _access: int) -> _FakeRegKey:  # noqa: N802
        if root != self.HKEY_CURRENT_USER:
            raise OSError("Unsupported root")
        return _FakeRegKey(self.values, path)

    def CreateKeyEx(self, root, path: str, _res: int, _access: int) -> _FakeRegKey:  # noqa: N802
        return _FakeRegKey(self.values, path)

    def QueryValueEx(self, key: _FakeRegKey, name: str):  # noqa: N802
        k = (key._path, name)
        if k not in self.values:
            raise FileNotFoundError(name)
        return self.values[k], self.REG_SZ

    def SetValueEx(self, key: _FakeRegKey, name: str, _res: int, _rtype: int, value: str) -> None:  # noqa: N802
        self.values[(key._path, name)] = value

    def DeleteValue(self, key: _FakeRegKey, name: str) -> None:  # noqa: N802
        k = (key._path, name)
        if k not in self.values:
            raise FileNotFoundError(name)
        del self.values[k]


class TestPhase6HardeningStartupPackaging(unittest.TestCase):
    def test_windows_startup_manager_registry_and_non_windows_fallback(self) -> None:
        # Non-Windows host degrades cleanly
        linux_mgr = WindowsStartupManager(platform_name="linux", winreg_module=None)
        self.assertFalse(linux_mgr.is_supported)
        self.assertFalse(linux_mgr.is_enabled())
        res_linux = linux_mgr.sync(enabled=True)
        self.assertTrue(res_linux.ok)
        self.assertFalse(res_linux.enabled)

        # Simulated Windows host with fake winreg (script mode vs frozen .exe mode)
        fake_reg = _FakeWinReg()
        win_script_mgr = WindowsStartupManager(
            winreg_module=fake_reg,
            platform_name="win32",
            frozen=False,
            executable=r"C:\Python312\python.exe",
            entry_script=Path(r"C:\CIPHER\main.py"),
        )
        self.assertTrue(win_script_mgr.is_supported)
        self.assertFalse(win_script_mgr.is_enabled())

        enable_res = win_script_mgr.set_enabled(True, start_minimized=True)
        self.assertTrue(enable_res.ok)
        self.assertTrue(enable_res.enabled)
        self.assertTrue(win_script_mgr.is_enabled())
        self.assertIn("--minimized", fake_reg.values[(RUN_KEY_PATH, "CIPHER")])

        disable_res = win_script_mgr.set_enabled(False)
        self.assertTrue(disable_res.ok)
        self.assertFalse(win_script_mgr.is_enabled())

        win_frozen_mgr = WindowsStartupManager(
            winreg_module=fake_reg,
            platform_name="win32",
            frozen=True,
            executable=r"C:\Program Files\CIPHER\CIPHER.exe",
        )
        cmd = win_frozen_mgr.build_launch_command(start_minimized=False)
        self.assertEqual(cmd, r'"C:\Program Files\CIPHER\CIPHER.exe"')

    def test_sqlite_corruption_recovery_and_config_normalization(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)

            # 1. Corrupt DB file should be quarantined and recreated cleanly
            db_path = tmp_path / "cipher.db"
            db_path.write_bytes(b"THIS IS NOT A VALID SQLITE DATABASE FILE!!!")
            storage = SQLiteStorage(db_path)
            try:
                self.assertTrue(storage.recovered_from_corruption)
                backups = list(tmp_path.glob("cipher.db.corrupt.*"))
                self.assertEqual(len(backups), 1)
                pref = storage.set_preference("theme", "navy_cyan")
                self.assertEqual(pref.value, "navy_cyan")
            finally:
                storage.close()

            # 2. Out-of-bounds config values get safely clamped
            cfg = AppConfig.from_dict(
                {
                    "character": {"size": 9999, "opacity": 0.05},
                    "ai": {"model": "   ", "max_tool_steps": 999, "request_timeout_sec": 1},
                    "memory": {"retention_days": -10},
                }
            )
            self.assertEqual(cfg.character.size, 220)
            self.assertEqual(cfg.character.opacity, 0.4)
            self.assertEqual(cfg.ai.model, "gemini-2.5-flash")
            self.assertEqual(cfg.ai.max_tool_steps, 40)
            self.assertEqual(cfg.ai.request_timeout_sec, 10)
            self.assertEqual(cfg.memory.retention_days, 1)

            # 3. Repeated corrupt config.json backup safety
            cm = ConfigManager(tmp_path)
            cm.config_path.write_text("{corrupt_1", encoding="utf-8")
            cm.load()
            cm.config_path.write_text("{corrupt_2", encoding="utf-8")
            loaded = cm.load()
            self.assertEqual(loaded.ai.model, "gemini-2.5-flash")

    def test_browser_missing_chromium_guidance_and_meipass_discovery(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            bundle_dir = tmp_path / "bundle"
            browsers_dir = bundle_dir / "ms-playwright"
            browsers_dir.mkdir(parents=True)

            orig_frozen = getattr(sys, "frozen", False)
            orig_meipass = getattr(sys, "_MEIPASS", None)
            import os

            orig_env = os.environ.pop("PLAYWRIGHT_BROWSERS_PATH", None)
            try:
                sys.frozen = True  # type: ignore[attr-defined]
                sys._MEIPASS = str(bundle_dir)  # type: ignore[attr-defined]
                found = configure_playwright_env()
                self.assertEqual(found, browsers_dir)
                self.assertEqual(os.environ.get("PLAYWRIGHT_BROWSERS_PATH"), str(browsers_dir))
            finally:
                sys.frozen = orig_frozen  # type: ignore[attr-defined]
                if orig_meipass is None:
                    if hasattr(sys, "_MEIPASS"):
                        delattr(sys, "_MEIPASS")
                else:
                    sys._MEIPASS = orig_meipass  # type: ignore[attr-defined]
                if orig_env is not None:
                    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = orig_env
                else:
                    os.environ.pop("PLAYWRIGHT_BROWSERS_PATH", None)

            # Missing Chromium executable error gets rewritten into clear user guidance
            audit = AuditLogger(tmp_path / "audit.jsonl")
            perms = PermissionManager(audit=audit, data_dir=tmp_path)

            class _BrokenChromium:
                def launch_persistent_context(self, **_kw):
                    raise RuntimeError("Executable doesn't exist at C:\\ms-playwright\\chromium.exe")

            class _BrokenPW:
                chromium = _BrokenChromium()

            class _BrokenCM:
                def __enter__(self):
                    return _BrokenPW()

                def __exit__(self, *_a):
                    return False

            bc = BrowserController(
                profile_dir=tmp_path / "browser_profile",
                permissions=perms,
                playwright_factory=lambda: _BrokenCM(),
            )
            try:
                res = bc.open_url("https://example.com")
                self.assertFalse(res["ok"])
                self.assertIn("playwright install chromium", res["error"].lower())
            finally:
                bc.close()

    def test_packaging_and_security_deliverables_present(self) -> None:
        spec_path = PROJECT_ROOT / "packaging" / "cipher.spec"
        ps1_path = PROJECT_ROOT / "packaging" / "build_windows.ps1"
        sec_doc = PROJECT_ROOT / "docs" / "SECURITY.md"
        readme = PROJECT_ROOT / "README.md"

        self.assertTrue(spec_path.is_file())
        self.assertTrue(ps1_path.is_file())
        self.assertTrue(sec_doc.is_file())
        self.assertTrue(readme.is_file())

        spec_text = spec_path.read_text(encoding="utf-8")
        self.assertIn("CIPHER", spec_text)
        self.assertIn("keyring.backends", spec_text)
        self.assertIn("ms-playwright", spec_text)

        readme_text = readme.read_text(encoding="utf-8")
        self.assertIn("Final Implementation & Verification Status", readme_text)
        self.assertIn("PyInstaller", readme_text)

    def test_computer_use_tool_registration_wiring(self) -> None:
        from computer.computer_use import ComputerUseRunner, register_computer_use_tools
        from computer.keyboard import KeyboardController
        from computer.mouse import MouseController
        from computer.screenshots import ScreenshotCapture, ScreenshotController
        from core.tool_registry import ToolRegistry
        from security.credentials import CredentialStore

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            audit = AuditLogger(tmp_path / "audit.jsonl")
            perms = PermissionManager(audit=audit, approval_callback=lambda _r: True, data_dir=tmp_path)
            env_path = tmp_path / ".env"
            env_path.write_text("OPENAI_API_KEY=sk-testcuwire1234567890\n", encoding="utf-8")
            creds = CredentialStore(env_path=env_path)

            class _FakeSS(ScreenshotController):
                def capture(self, monitor_index: int = 1, for_ai_upload: bool = True):
                    return ScreenshotCapture(ok=True, width=1280, height=720, png_base64="AAAA")

            runner = ComputerUseRunner(
                perms,
                _FakeSS(perms, privacy_accepted=True),
                MouseController(perms),
                KeyboardController(perms),
            )
            tools = ToolRegistry()
            selected_model = ["gpt-4.1-mini"]
            register_computer_use_tools(
                tools,
                runner,
                creds,
                model_id_getter=lambda: selected_model[0],
                client_factory=lambda _k: type(
                    "_C",
                    (),
                    {
                        "responses": type(
                            "_R",
                            (),
                            {
                                "create": staticmethod(
                                    lambda **_kw: type(
                                        "_Resp", (), {"id": "cu_ok", "output": [], "output_text": "Visual task done."}
                                    )()
                                )
                            },
                        )()
                    },
                )(),
            )

            res_disabled = tools.execute("run_computer_use_task", '{"goal": "Click Start"}')
            self.assertFalse(res_disabled.ok)
            self.assertIn("computer-use-preview", res_disabled.error)

            selected_model[0] = "computer-use-preview"
            res_ok = tools.execute("run_computer_use_task", '{"goal": "Verify desktop"}')
            self.assertTrue(res_ok.ok)
            self.assertEqual(res_ok.data["summary"], "Visual task done.")


if __name__ == "__main__":
    unittest.main()
