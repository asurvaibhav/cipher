"""Shared pytest fixtures for CIPHER test suite."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# Force offscreen Qt platform in headless test runners before PySide6 loads
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line("markers", "windows_only: test requires Windows APIs")
    config.addinivalue_line("markers", "qt_ui: test requires PySide6 and pytest-qt")


def pytest_runtest_setup(item: pytest.Item) -> None:
    if "windows_only" in item.keywords and sys.platform != "win32":
        pytest.skip("Windows-only test skipped on non-Windows platform")
