"""Reading a page: its picture, and what the editor needs to know about it
(text lines, paragraphs, pictures, notes, form fields).

On heavy pages (engineering drawings with hundreds of thousands of lines,
print artwork) this takes seconds, so the app does it in helper processes
(see helpers.py) and the window stays free. This module has no Qt: the
helpers only load PyMuPDF and the text engine. The same functions run in
the window when the helpers can't."""
from __future__ import annotations

import pymupdf

from . import annots as AN
from . import forms as F
from .engine import paragraphs, pictures, text_lines
from .recover import page_rules


def picture(page: pymupdf.Page, zoom: float) -> tuple[int, int, int, bytes]:
    """The page drawn at `zoom` pixels per point: (width, height, stride, RGB bytes)."""
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False)
    return pix.width, pix.height, pix.stride, bytes(pix.samples)


def analyse(page: pymupdf.Page) -> tuple:
    """(lines, paragraphs, pictures, notes, form fields) of the page."""
    rules = page_rules(page)  # table borders keep cells apart
    lines = text_lines(page, rules)
    return lines, paragraphs(lines, rules=rules), pictures(page, lines), AN.annotations(page), F.fields(page)


def serve(conn) -> None:
    """A helper process: keeps a copy of the open document and answers
    ("doc", key, bytes)                  - the document as it is now
    ("page", rid, key, n, zoom, analyse) - page n's picture (and its analysis)
    ("thumb", rid, key, n, zoom)         - page n's picture, small
    ("job", rid, key, name, kwargs)      - export.run(doc, name, kwargs): saving as pictures, text...
    ("quit",)
    with {"rid", "key", "n", "zoom", "picture", "analysis"}, {"rid", "key", "result"} or {"rid", "error"}.
    Only the newest "page" request is answered: the window has moved on from older
    ones. Thumbnails are answered in order."""
    doc, key = None, None
    waiting: list = []
    while True:
        try:
            if not waiting:
                waiting.append(conn.recv())
            while conn.poll():
                waiting.append(conn.recv())
        except (EOFError, OSError):
            return
        if any(m[0] == "quit" for m in waiting):
            return
        docs = [m for m in waiting if m[0] == "doc"]
        if docs:
            _, key, data = docs[-1]
            try:
                doc = pymupdf.open(stream=data, filetype="pdf")
            except Exception:
                doc = None
        waiting = [m for m in waiting if m[0] != "doc"]
        pages = [m for m in waiting if m[0] == "page"]
        if pages:
            msg = pages[-1]
            for old in pages[:-1]:
                _send(conn, {"rid": old[1], "skipped": True})
            waiting = [m for m in waiting if m[0] != "page"]
        elif waiting:
            msg = waiting.pop(0)
        else:
            continue
        _send(conn, _answer(doc, key, msg))


def _answer(doc, key, msg) -> dict:
    kind, rid, want, n, zoom = msg[:5]
    if doc is None or want != key:
        return {"rid": rid, "error": "not the current document"}
    if kind == "job":
        from . import export
        try:
            return {"rid": rid, "key": key, "result": export.run(doc, n, zoom)}
        except Exception as exc:
            return {"rid": rid, "error": f"{type(exc).__name__}: {exc}"}
    try:
        page = doc[n]
        out = {"rid": rid, "key": key, "n": n, "zoom": zoom, "picture": picture(page, zoom)}
        if kind == "page" and msg[5]:
            out["analysis"] = analyse(page)
        return out
    except Exception as exc:  # the window falls back to reading the page itself
        return {"rid": rid, "error": f"{type(exc).__name__}: {exc}"}


def _send(conn, reply: dict) -> None:
    try:
        conn.send(reply)
    except Exception as exc:  # e.g. something in the analysis that can't be sent: say so instead
        try:
            conn.send({"rid": reply.get("rid"), "error": f"{type(exc).__name__}: {exc}"})
        except Exception:
            pass
