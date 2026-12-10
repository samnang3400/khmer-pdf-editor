"""Reduce File Size: make a PDF smaller.

Every level does the lossless part: fonts cut down to the letters used, every
stream compressed, unused objects dropped, objects packed into object streams.
The levels below "no quality loss" also redraw pictures that are sharper than
needed at a lower dpi and store them as JPEG (and can make them grey).

Text is never touched: it stays sharp, searchable and editable, and broken
Khmer is still recovered afterwards (the font outlines it is matched against
are kept for every glyph that is used).

The work runs in a helper process (`Job`), like the page helpers, so a big
document doesn't freeze the window; it runs in the window when the helper
can't start. No Qt here: the helper only loads PyMuPDF."""
from __future__ import annotations

import multiprocessing
from dataclasses import dataclass

import pymupdf


@dataclass(frozen=True)
class Level:
    key: str
    name: str
    about: str
    dpi: int = 0          # pictures sharper than ~1.5 x this are redrawn at it (0 = pictures untouched)
    quality: int = 0      # JPEG quality for redrawn pictures
    bitonal: bool = False  # black-and-white scans too (they get blurry below ~200 dpi)


LEVELS = [
    Level("small", "Smallest", "For email and reading on screen. Pictures at 96 dpi.", 96, 60, bitonal=True),
    Level("medium", "Balanced (recommended)", "Pictures at 150 dpi: still fine to print.", 150, 75),
    Level("high", "High quality", "For printing. Only very sharp pictures change (to 300 dpi).", 300, 85),
    Level("lossless", "No quality loss", "Nothing looks different; only wasted space is removed."),
]
BY_KEY = {lv.key: lv for lv in LEVELS}


def has_pictures(doc: pymupdf.Document) -> bool:
    return any(doc[n].get_images() for n in range(doc.page_count))


def compress(data: bytes, level: str = "medium", gray: bool = False) -> bytes:
    """The PDF in `data`, smaller."""
    lv = BY_KEY[level]
    doc = pymupdf.open(stream=data, filetype="pdf")
    if lv.dpi:
        doc.rewrite_images(dpi_threshold=lv.dpi * 3 // 2, dpi_target=lv.dpi, quality=lv.quality,
                           bitonal=lv.bitonal, set_to_gray=gray)
    try:
        doc.subset_fonts()
    except Exception:  # a font MuPDF can't cut down stays whole: the rest still shrinks
        pass
    return doc.tobytes(garbage=4, deflate=True, deflate_images=True, deflate_fonts=True, use_objstms=1)


def _child(conn, data: bytes, level: str, gray: bool) -> None:
    try:
        conn.send(("ok", compress(data, level, gray)))
    except Exception as exc:
        conn.send(("error", f"{type(exc).__name__}: {exc}"))
    conn.close()


class Job:
    """compress() in a helper process. poll() gives None while it works, then
    ("ok", bytes) or ("error", message). cancel() stops it."""

    def __init__(self, data: bytes, level: str, gray: bool, use_process: bool = True):
        self.proc = self.conn = None
        self._result = None
        if use_process:
            try:
                ctx = multiprocessing.get_context("spawn")
                self.conn, child = ctx.Pipe(duplex=False)
                self.proc = ctx.Process(target=_child, args=(child, data, level, gray), daemon=True,
                                        name="KhmerPDF compress")
                self.proc.start()
                child.close()
                return
            except Exception:
                self.proc = self.conn = None
        try:  # no helper: do it here (the window waits)
            self._result = ("ok", compress(data, level, gray))
        except Exception as exc:
            self._result = ("error", f"{type(exc).__name__}: {exc}")

    def poll(self):
        if self._result is None and self.conn is not None:
            alive = self.proc.is_alive()
            try:
                if self.conn.poll():
                    self._result = self.conn.recv()
                elif not alive:
                    self._result = ("error", "the helper stopped (not enough memory?)")
            except (EOFError, OSError):
                self._result = ("error", "the helper stopped (not enough memory?)")
            if self._result is not None:
                self.proc.join(1)
        return self._result

    def cancel(self):
        if self.proc is not None and self.proc.is_alive():
            self.proc.terminate()
            self.proc.join(1)
        self._result = self._result or ("cancelled", "")


def human(n: int) -> str:
    """1234567 -> '1.2 MB'."""
    for unit in ("bytes", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n} {unit}" if unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1024
