"""Right-click → Combine into PDF: the file manager starts the app with
`--combine` and the selected files, and the app opens the Combine window with
them listed.

Linux file managers pass all the files at once. Windows Explorer starts one
copy of the app per selected file, so the first copy (the one that gets the
lock) collects the others' files for a moment and shows one window; the
other copies hand their file over and quit."""
from __future__ import annotations

import getpass
import re
import tempfile
import time
from pathlib import Path

from PySide6.QtCore import QLockFile, QObject, QTimer, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

FLAG = "--combine"


def _name() -> str:
    user = re.sub(r"[^A-Za-z0-9_.-]", "_", getpass.getuser() or "user")
    return f"khmerpdf-combine-{user}"


NAME = _name()


def parse_args(args: list[str]) -> tuple[bool, list[str]]:
    """(whether to combine, the files given). Anything that isn't a file is ignored."""
    combine = FLAG in args
    files = [a for a in args if a != FLAG and not a.startswith("--") and Path(a).is_file()]
    return combine, files


def natural(path: str):
    """Sort key: 'page 2' before 'page 10', ignoring case."""
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", Path(path).name)]


def lock(name: str = NAME) -> QLockFile | None:
    """The collector's lock, or None when another copy already collects."""
    lk = QLockFile(str(Path(tempfile.gettempdir()) / f"{name}.lock"))
    lk.setStaleLockTime(20000)
    return lk if lk.tryLock(0) else None


def send(paths: list[str], name: str = NAME, wait_ms: int = 6000) -> bool:
    """Hand files to the copy that collects. False if none answers in time."""
    sock = QLocalSocket()
    for _ in range(max(wait_ms // 150, 1)):
        sock.connectToServer(name)
        if sock.waitForConnected(150):
            sock.write(("\n".join(paths) + "\n").encode("utf-8"))
            ok = sock.waitForBytesWritten(2000)
            sock.disconnectFromServer()
            if sock.state() != QLocalSocket.UnconnectedState:
                sock.waitForDisconnected(1000)
            return ok
        sock.abort()
        time.sleep(0.15)  # the collecting copy may still be starting
    return False


class Collector(QObject):
    """Collects files sent by other copies until none came for `quiet_ms`
    (or `longest_ms` passed), then emits them all in `done`."""

    done = Signal(list)

    def __init__(self, first: list[str], lock_file: QLockFile | None, name: str = NAME,
                 quiet_ms: int = 2000, longest_ms: int = 10000):
        super().__init__()
        self.batches = [list(first)]
        self.lock_file = lock_file
        self.server = QLocalServer(self)
        self.server.setSocketOptions(QLocalServer.UserAccessOption)
        QLocalServer.removeServer(name)  # a stale socket file left by a crash (Unix)
        self.server.listen(name)
        self.server.newConnection.connect(self._connection)
        self.quiet = QTimer(self, singleShot=True, interval=quiet_ms)
        self.quiet.timeout.connect(self.finish)
        self.quiet.start()
        QTimer.singleShot(longest_ms, self.finish)
        self.finished = False

    def _connection(self):
        while self.server.hasPendingConnections():
            sock = self.server.nextPendingConnection()
            buf = bytearray()
            sock.readyRead.connect(lambda s=sock, b=buf: b.extend(bytes(s.readAll().data())))

            def closed(s=sock, b=buf):
                b.extend(bytes(s.readAll().data()))
                paths = [p for p in b.decode("utf-8", "replace").splitlines() if p.strip()]
                if paths and not self.finished:
                    self.batches.append(paths)
                    self.quiet.start()  # wait a little more for the next one
                s.deleteLater()
            sock.disconnected.connect(closed)

    def files(self) -> list[str]:
        """One batch (a file manager that passes them all): its order. Single files
        from several copies (Windows Explorer, which doesn't say the order): by name."""
        out: list[str] = []
        for b in self.batches:
            out += [p for p in b if p not in out]
        if len(self.batches) > 1 and all(len(b) == 1 for b in self.batches):
            out.sort(key=natural)
        return out

    def finish(self):
        if self.finished:
            return
        self.finished = True
        self.quiet.stop()
        self.server.close()
        if self.lock_file:
            self.lock_file.unlock()
        self.done.emit(self.files())
