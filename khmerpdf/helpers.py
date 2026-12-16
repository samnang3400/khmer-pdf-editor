"""The helper processes that read pages (see pagework.py) while the window
stays free: one for the page being shown, one for thumbnails, so a slow
thumbnail never holds up the page.

Each helper keeps a copy of the open document, sent again whenever it
changes: a document's `_kp_token` names its current state (see `token`,
`changed`). Answers arrive on a reader thread and are passed to the window
through the `replied` signal; `wait` lets the window take a quick answer at
once, so light pages show without a placeholder in between.

If a helper can't start or stops, `ok` is False and the window reads pages
itself, as before."""
from __future__ import annotations

import itertools
import multiprocessing
import os
import threading
import time

from PySide6.QtCore import QObject, Signal

from . import pagework

_tokens = itertools.count(1)
_rids = itertools.count(1)
RESTART_AFTER = 5.0  # seconds before starting a stopped helper again
_last_bytes: tuple = (None, b"")  # (token, the document's bytes): both helpers need the same copy


def token(doc) -> int:
    """The name of the document's current state (given on first use)."""
    t = getattr(doc, "_kp_token", None)
    if t is None:
        t = changed(doc)
    return t


def changed(doc) -> int:
    """The document is changing (or has changed): a new name for its state."""
    t = next(_tokens)
    try:
        doc._kp_token = t
    except AttributeError:
        pass
    return t


def _bytes(doc, t: int) -> bytes:
    """The document saved to memory, once per state (a big drawing takes a moment)."""
    global _last_bytes
    if _last_bytes[0] != t:
        _last_bytes = (t, doc.tobytes())
    return _last_bytes[1]


class Helper(QObject):
    replied = Signal(object)

    def __init__(self, name: str):
        super().__init__()
        self.name = name
        self.ok = False
        self.key = None
        self.proc = None
        self.conn = None
        self._replies: dict[int, dict] = {}
        self._cv = threading.Condition()
        self._stopped_at = 0.0
        if os.environ.get("KHMERPDF_NO_HELPERS") != "1":
            self._start()

    def _start(self):
        try:
            ctx = multiprocessing.get_context("spawn")
            parent, child = ctx.Pipe()
            proc = ctx.Process(target=pagework.serve, args=(child,), daemon=True, name=f"KhmerPDF {self.name}")
            proc.start()
            child.close()
        except Exception:
            self.ok = False
            self._stopped_at = time.monotonic()
            return
        self.proc, self.conn, self.key, self.ok = proc, parent, None, True
        threading.Thread(target=self._read, args=(parent,), daemon=True).start()

    def _read(self, conn):
        while True:
            try:
                msg = conn.recv()
            except (EOFError, OSError):
                break
            with self._cv:
                self._replies[msg.get("rid")] = msg
                while len(self._replies) > 64:  # answers nobody took (a window closed): don't keep them
                    self._replies.pop(next(iter(self._replies)))
                self._cv.notify_all()
            self.replied.emit(msg)
        with self._cv:
            current = conn is self.conn
            if current:
                self.ok = False
                self._stopped_at = time.monotonic()
            self._cv.notify_all()
        if current:
            self.replied.emit({"rid": None, "stopped": True})  # whatever was asked won't be answered

    def usable(self) -> bool:
        """Running (started again if it stopped a while ago)."""
        if not self.ok and self._stopped_at and time.monotonic() - self._stopped_at > RESTART_AFTER \
                and os.environ.get("KHMERPDF_NO_HELPERS") != "1":
            self._stopped_at = 0.0
            self._start()
        return self.ok

    def _send(self, msg) -> bool:
        try:
            self.conn.send(msg)
            return True
        except Exception:
            self.ok = False
            self._stopped_at = time.monotonic()
            return False

    def request(self, doc, kind: str, n: int, zoom: float, analyse: bool = False) -> int | None:
        """Ask for page n of doc (as it is now); the answer's rid, or None if the helper can't."""
        if not self.usable():
            return None
        t = token(doc)
        if self.key != t:
            if not self._send(("doc", t, _bytes(doc, t))):
                return None
            self.key = t
        rid = next(_rids)
        msg = ("page", rid, t, n, zoom, analyse) if kind == "page" else ("thumb", rid, t, n, zoom)
        return rid if self._send(msg) else None

    def job(self, doc, name: str, **kw) -> int | None:
        """Have export.<name>(doc, **kw) done (doc as it is now); the answer's rid, or None if the helper can't."""
        if not self.usable():
            return None
        t = token(doc)
        if self.key != t:
            if not self._send(("doc", t, _bytes(doc, t))):
                return None
            self.key = t
        rid = next(_rids)
        return rid if self._send(("job", rid, t, name, kw)) else None

    def restart(self):
        """Stop whatever it's doing (a job the user cancelled) and start afresh."""
        proc = self.proc
        self.ok = False
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
        if os.environ.get("KHMERPDF_NO_HELPERS") != "1":
            self._start()

    def wait(self, rid: int, timeout: float) -> dict | None:
        """The answer to rid if it comes within `timeout` seconds."""
        deadline = time.monotonic() + timeout
        with self._cv:
            while rid not in self._replies and self.ok:
                left = deadline - time.monotonic()
                if left <= 0:
                    return None
                self._cv.wait(left)
            return self._replies.pop(rid, None)

    def take(self, rid) -> dict | None:
        """The answer to rid, once: None if `wait` already took it."""
        with self._cv:
            return self._replies.pop(rid, None)

    def stop(self):
        if self.ok:
            self._send(("quit",))
        self.ok = False


_helpers: dict[str, Helper] = {}


def helper(name: str) -> Helper:
    """The app's helper called `name` ("page" or "thumbs"), started on first use."""
    if name not in _helpers:
        _helpers[name] = Helper(name)
    return _helpers[name]


def stop_all():
    for h in _helpers.values():
        h.stop()
