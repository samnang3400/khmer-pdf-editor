"""Saving the document in other forms: pages as pictures, its text, a smaller
PDF (compressed), a PDF with a password.

No Qt here: the slow parts run in a helper process (pagework.serve "job"),
one page at a time, so the window stays free and can show progress. TIFF
pictures are made by the window from the PNG (Qt writes TIFF; MuPDF doesn't).
"""
from __future__ import annotations

import secrets

import pymupdf

# How much smaller: pictures above `threshold` dpi are scaled down to `dpi` and saved as JPEG at `quality`.
# "print" keeps lossless pictures (logos, screenshots, line art) as they are, so they stay sharp.
LEVELS = {
    "smallest": {"dpi": 96, "threshold": 120, "quality": 50, "lossless": True},
    "small": {"dpi": 150, "threshold": 190, "quality": 70, "lossless": True},
    "print": {"dpi": 300, "threshold": 380, "quality": 85, "lossless": False},
}
PICTURE_FORMATS = ("jpg", "png", "tiff")
MAX_PIXELS = 80_000_000  # a big drawing at 600 dpi would need gigabytes: draw it at a lower dpi instead


def _plain(doc: pymupdf.Document) -> bytes:
    """The document as the app saves it."""
    return doc.tobytes(garbage=3, deflate=True)


def compress(doc: pymupdf.Document, level: str = "small") -> dict:
    """A smaller copy of the document: {"data": the new PDF, "before": its size saved as usual}.
    Pictures are scaled down and recompressed; unused objects removed, the rest packed tighter.
    Text, drawings and fonts stay as they are (the text stays editable and searchable)."""
    opts = LEVELS[level]
    before = _plain(doc)
    copy = pymupdf.open(stream=before, filetype="pdf")
    try:
        copy.rewrite_images(dpi_threshold=opts["threshold"], dpi_target=opts["dpi"], quality=opts["quality"],
                            lossless=opts["lossless"], bitonal=False)
    except Exception:
        pass  # a picture MuPDF can't rewrite: still remove unused data below
    data = copy.tobytes(garbage=4, deflate=True, deflate_images=True, deflate_fonts=True, use_objstms=1)
    if len(data) >= len(before):  # nothing to gain from the pictures: at least don't make it bigger
        data = before
    return {"data": data, "before": len(before)}


def page_picture(doc: pymupdf.Document, n: int, fmt: str = "jpg", dpi: int = 150, quality: int = 90) -> dict:
    """Page n as a picture file: {"data": bytes, "dpi": the dpi used}. fmt "tiff" gives PNG
    (the window turns it into TIFF). A page too big for `dpi` is drawn at the dpi that fits."""
    page = doc[n]
    w, h = page.rect.width / 72, page.rect.height / 72  # inches
    if w * h * dpi * dpi > MAX_PIXELS:
        dpi = max(int((MAX_PIXELS / (w * h)) ** 0.5), 36)
    pix = page.get_pixmap(dpi=dpi, alpha=False)
    pix.set_dpi(dpi, dpi)  # (so it prints at the page's size)
    if fmt == "jpg":
        return {"data": pix.tobytes("jpg", jpg_quality=quality), "dpi": dpi}
    return {"data": pix.tobytes("png"), "dpi": dpi}


def page_text(doc: pymupdf.Document, n: int) -> str:
    """Page n's text as the editor reads it: paragraphs, with broken Khmer (old fonts,
    Limon...) recovered where the editor can, so it comes out as Unicode."""
    from .engine import paragraphs, text_lines
    from .recover import page_rules
    page = doc[n]
    rules = page_rules(page)
    lines = text_lines(page, rules)
    return "\n\n".join(p.text.strip() for p in paragraphs(lines, rules=rules) if p.text.strip())


FULL = (pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_COPY | pymupdf.PDF_PERM_MODIFY | pymupdf.PDF_PERM_ANNOTATE)


def permissions(allow_print: bool = True, allow_copy: bool = True, allow_changes: bool = True) -> int:
    perms = pymupdf.PDF_PERM_ACCESSIBILITY
    if allow_print:
        perms |= pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_PRINT_HQ
    if allow_copy:
        perms |= pymupdf.PDF_PERM_COPY
    if allow_changes:
        perms |= (pymupdf.PDF_PERM_MODIFY | pymupdf.PDF_PERM_ANNOTATE | pymupdf.PDF_PERM_FORM
                  | pymupdf.PDF_PERM_ASSEMBLE)
    return perms


def locked(password: str, perms: int) -> dict:
    """Save options that lock the PDF with `password` (AES-256): it's asked for when opening.
    With something not allowed in `perms`, the PDF also carries those limits (PDF readers follow
    them); the owner password that would lift them is random, so nobody can."""
    full = perms & FULL == FULL
    return {"garbage": 3, "deflate": True, "encryption": pymupdf.PDF_ENCRYPT_AES_256, "user_pw": password,
            "owner_pw": password if full else secrets.token_urlsafe(24), "permissions": -1 if full else perms}


def protect(doc: pymupdf.Document, password: str, allow_print: bool = True, allow_copy: bool = True,
            allow_changes: bool = True) -> bytes:
    """The document locked with a password (see `locked`)."""
    return doc.tobytes(**locked(password, permissions(allow_print, allow_copy, allow_changes)))


JOBS = {"compress": compress, "page_picture": page_picture, "page_text": page_text}


def run(doc: pymupdf.Document, name: str, kw: dict):
    """A job by name (what the helper process is asked for)."""
    return JOBS[name](doc, **kw)
