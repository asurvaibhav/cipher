"""Single-instance locking for CIPHER (both OS file lock and Qt local IPC wake-up)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Callable, Optional

if os.name == "nt":
    import msvcrt
else:
    import fcntl


class FileInstanceLock:
    """Cross-platform exclusive advisory file lock for single-instance enforcement."""

    def __init__(self, lock_path: Path) -> None:
        self.lock_path = Path(lock_path)
        self._fp = None
        self._acquired = False

    @property
    def is_acquired(self) -> bool:
        return self._acquired

    def acquire(self) -> bool:
        if self._acquired:
            return True
        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        fp = open(self.lock_path, "a+", encoding="utf-8")
        try:
            if os.name == "nt":
                fp.seek(0)
                if fp.read(1) == "":
                    fp.write(" ")
                    fp.flush()
                fp.seek(0)
                msvcrt.locking(fp.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                fcntl.flock(fp.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            fp.seek(0)
            fp.truncate()
            fp.write(str(os.getpid()))
            fp.flush()
            self._fp = fp
            self._acquired = True
            return True
        except OSError:
            fp.close()
            self._fp = None
            self._acquired = False
            return False

    def release(self) -> None:
        if not self._acquired or self._fp is None:
            return
        try:
            if os.name == "nt":
                self._fp.seek(0)
                msvcrt.locking(self._fp.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(self._fp.fileno(), fcntl.LOCK_UN)
        except OSError:
            pass
        finally:
            try:
                self._fp.close()
            except OSError:
                pass
            self._fp = None
            self._acquired = False

    def __enter__(self) -> "FileInstanceLock":
        if not self.acquire():
            raise RuntimeError(f"Another CIPHER instance holds lock: {self.lock_path}")
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


class SingleInstanceController:
    """Combines FileInstanceLock with QLocalServer/QLocalSocket wake-up messaging."""

    def __init__(
        self,
        lock_path: Path,
        server_name: str = "cipher_desktop_companion_ipc",
    ) -> None:
        self._file_lock = FileInstanceLock(lock_path)
        self._server_name = server_name
        self._server = None
        self._on_activate: Optional[Callable[[], None]] = None

    def acquire_or_notify_existing(self, on_activate: Optional[Callable[[], None]] = None) -> bool:
        """Acquire primary lock. If already running, notify existing instance and return False."""
        self._on_activate = on_activate
        if not self._file_lock.acquire():
            self._notify_running_instance()
            return False

        self._start_ipc_server()
        return True

    def _notify_running_instance(self) -> None:
        try:
            from PySide6.QtNetwork import QLocalSocket

            socket = QLocalSocket()
            socket.connectToServer(self._server_name)
            if socket.waitForConnected(400):
                socket.write(b"SHOW\n")
                socket.flush()
                socket.waitForBytesWritten(300)
                socket.disconnectFromServer()
        except Exception:
            pass

    def _start_ipc_server(self) -> None:
        try:
            from PySide6.QtNetwork import QLocalServer

            QLocalServer.removeServer(self._server_name)
            server = QLocalServer()
            server.newConnection.connect(self._handle_new_connection)
            if server.listen(self._server_name):
                self._server = server
        except Exception:
            self._server = None

    def _handle_new_connection(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            conn = self._server.nextPendingConnection()
            if conn is None:
                continue
            conn.waitForReadyRead(200)
            payload = bytes(conn.readAll()).decode("utf-8", errors="ignore").strip()
            conn.close()
            conn.deleteLater()
            if payload == "SHOW" and self._on_activate is not None:
                self._on_activate()

    def release(self) -> None:
        if self._server is not None:
            try:
                self._server.close()
                self._server.deleteLater()
            except Exception:
                pass
            self._server = None
        self._file_lock.release()
