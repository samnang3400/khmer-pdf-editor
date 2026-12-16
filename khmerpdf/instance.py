"""One window for all files: opening a PDF while the app is already running
(double-click in the file manager, Open with…) opens it as a new tab in the
running window, which comes to the front, instead of starting a second copy.

The first copy holds a lock and listens on a local socket; a later copy
hands over its files (absolute paths, one per line; none = just come to the
front) and quits. If the running copy doesn't answer, the new one simply
opens its own window, as before."""
from __future__ import annotations

import getpass
import os
import re
import sys
import tempfile
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, Signal
from PySide6.QtNetwork import QLocalServer

from . import gather as G


def _name() -> str:
    user = re.sub(r"[^A-Za-z0-9_.-]", "_", getpass.getuser() or "user")
    return f"khmerpdf-open-{user}"


NAME = _name()


def lock(name: str = NAME) -> QLockFile | None:
    """The running copy's lock (held while it runs), or None when another copy runs.
    A lock left by a copy that crashed is taken over (its process is gone)."""
    lk = QLockFile(str(Path(tempfile.gettempdir()) / f"{name}.lock"))
    lk.setStaleLockTime(0)  # stale only when its process is gone, however long it ran
    return lk if lk.tryLock(0) else None


def hand_over(files: list[str], name: str = NAME, wait_ms: int = 15000) -> bool:
    """Give the files to the running copy (it opens them as tabs). False if it didn't answer."""
    if sys.platform == "win32":  # let the running copy bring its window to the front
        try:
            import ctypes
            ctypes.windll.user32.AllowSetForegroundWindow(-1)  # ASFW_ANY
        except Exception:
            pass
    return G.send([os.path.abspath(f) for f in files] or [""], name, wait_ms)


class Listener(QObject):
    """In the running copy: emits `opened` with the files another copy handed over."""

    opened = Signal(list)

    def __init__(self, name: str = NAME, parent=None):
        super().__init__(parent)
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        QLocalServer.removeServer(name)  # a socket file left by a crash (Unix)
        self.server.listen(name)
        self.server.newConnection.connect(self._connection)
        self._socks: list = []

    def _connection(self):
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            buf = bytearray()
            self._socks.append(sock)
            sock.readyRead.connect(lambda s=sock, b=buf: b.extend(bytes(s.readAll().data())))

            def closed(s=sock, b=buf):
                if s not in self._socks:  # (being shut down)
                    return
                self._socks.remove(s)
                b.extend(bytes(s.readAll().data()))
                self.opened.emit([p for p in b.decode("utf-8", "replace").splitlines() if p.strip()])
                # (not deleteLater() here: deleting a socket from its own disconnected signal crashed
                # later on. The server owns it and deletes it with itself; one per file handed over.)
            sock.disconnected.connect(closed)

    def close(self):
        """Stop listening. Connections still open are dropped without a word: a socket that
        closes while Qt deletes it must not call back into Python (that crashes)."""
        socks, self._socks = self._socks, []
        for s in socks:
            try:
                s.disconnected.disconnect()
                s.readyRead.disconnect()
            except (RuntimeError, TypeError):
                pass
            s.abort()
        self.server.close()
