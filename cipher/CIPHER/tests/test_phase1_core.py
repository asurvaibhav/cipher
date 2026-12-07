"""Phase 1 pure-Python tests (runnable with both pytest and unittest)."""

from __future__ import annotations

import logging
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from app.single_instance import FileInstanceLock  # noqa: E402
from config import (  # noqa: E402
    AppConfig,
    ConfigManager,
    DEFAULT_GEMINI_MODEL,
    clamp_position_to_screens,
)
from core.lifecycle import LifecycleManager  # noqa: E402
from core.state import ChatMessage, ChatRole, CompanionState  # noqa: E402
from security.logging_filter import SecretRedactingFilter, redact_secrets  # noqa: E402


class TestConfigAndGeometry(unittest.TestCase):
    def test_config_roundtrip_and_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mgr = ConfigManager(data_dir=Path(tmp))
            cfg = mgr.load()
            self.assertEqual(cfg.ai.model, DEFAULT_GEMINI_MODEL)
            self.assertFalse(cfg.security.automation_paused)

            cfg.character.pos_x = 420
            cfg.character.pos_y = 260
            cfg.ai.model = "gemini-custom-model"
            mgr.save(cfg)

            reloaded = mgr.load()
            self.assertEqual(reloaded.character.pos_x, 420)
            self.assertEqual(reloaded.character.pos_y, 260)
            self.assertEqual(reloaded.ai.model, "gemini-custom-model")

    def test_corrupt_config_recovers_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mgr = ConfigManager(data_dir=Path(tmp))
            mgr.ensure_directories()
            mgr.config_path.write_text("{not valid json", encoding="utf-8")

            recovered = mgr.load()
            self.assertIsInstance(recovered, AppConfig)
            self.assertTrue(mgr.config_path.with_suffix(".json.corrupt").exists())
            self.assertEqual(recovered.ai.model, DEFAULT_GEMINI_MODEL)

    def test_clamp_position_multi_monitor(self) -> None:
        screens = [(0, 0, 1920, 1080), (1920, 0, 1920, 1080)]
        # Off left/top edge -> clamped inside primary screen with margin
        x1, y1 = clamp_position_to_screens(-100, -50, 128, 128, screens, margin=8)
        self.assertEqual((x1, y1), (8, 8))

        # On second monitor far right edge -> clamped inside second monitor
        x2, y2 = clamp_position_to_screens(4000, 1200, 128, 128, screens, margin=8)
        self.assertEqual((x2, y2), (1920 + 1920 - 128 - 8, 1080 - 128 - 8))


class TestSecretRedaction(unittest.TestCase):
    def test_redact_secrets_patterns(self) -> None:
        raw = (
            "Using sk-proj-abc12345678901234567890 and ghp_1234567890abcdef123456 "
            "with key AIzaSyDUMMYGeminiKey0123456789abcdef and "
            "Authorization: Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
        )
        cleaned = redact_secrets(raw)
        self.assertNotIn("abc12345678901234567890", cleaned)
        self.assertNotIn("1234567890abcdef123456", cleaned)
        self.assertNotIn("AIzaSyDUMMYGeminiKey0123456789abcdef", cleaned)
        self.assertNotIn("eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9", cleaned)
        self.assertIn("[REDACTED]", cleaned)

    def test_logging_filter_scrubs_args(self) -> None:
        flt = SecretRedactingFilter()
        record = logging.LogRecord(
            name="cipher.test",
            level=logging.INFO,
            pathname=__file__,
            lineno=1,
            msg="key=%s",
            args=("sk-testsecretvalue1234567890",),
            exc_info=None,
        )
        self.assertTrue(flt.filter(record))
        formatted = record.getMessage()
        self.assertNotIn("testsecretvalue1234567890", formatted)
        self.assertIn("[REDACTED]", formatted)


class TestSingleInstanceAndLifecycle(unittest.TestCase):
    def test_file_instance_lock_exclusivity(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            lock_path = Path(tmp) / "cipher.lock"
            lock1 = FileInstanceLock(lock_path)
            lock2 = FileInstanceLock(lock_path)

            self.assertTrue(lock1.acquire())
            self.assertFalse(lock2.acquire())
            lock1.release()
            self.assertTrue(lock2.acquire())
            lock2.release()

    def test_lifecycle_idempotent_and_resilient(self) -> None:
        lm = LifecycleManager()
        order: list[str] = []

        lm.register("first", lambda: order.append("first"))

        def _failing() -> None:
            order.append("failing")
            raise RuntimeError("boom")

        lm.register("failing", _failing)
        lm.register("last", lambda: order.append("last"))

        executed = lm.shutdown()
        self.assertEqual(order, ["first", "failing", "last"])
        self.assertEqual(executed, ["first", "last"])
        self.assertTrue(lm.is_shutting_down)

        # Second call is a no-op
        self.assertEqual(lm.shutdown(), [])

    def test_companion_states_and_message_model(self) -> None:
        expected = {"idle", "listening", "thinking", "speaking", "happy", "error", "sleeping"}
        self.assertEqual({s.value for s in CompanionState}, expected)
        msg = ChatMessage(role=ChatRole.USER, content="Hello CIPHER")
        self.assertRegex(msg.local_time_str(), r"^\d{2}:\d{2}$")


if __name__ == "__main__":
    unittest.main()
