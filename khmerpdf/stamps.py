"""Page numbers and watermarks (no Qt).

Page numbers are written as the app's own text lines (shaped Khmer, editable
and searchable afterwards). A watermark is made once on a small page of its
own (the text, or a picture), made see-through there, and then drawn on each
page at any angle with show_pdf_page."""
from __future__ import annotations

import math

import pymupdf

from .engine import _new_obj, _set_resource, default_font, insert_khmer_text, load_font

KHMER_DIGITS = "០១២៣៤៥៦៧៨៩"
NUMBER_STYLES = {
    "khmer": "{k}",                         # ១
    "arabic": "{n}",                        # 1
    "khmer_of": "ទំព័រ {k} នៃ {kt}",         # ទំព័រ ១ នៃ ១០
    "page_of": "Page {n} of {t}",           # Page 1 of 10
    "dash": "- {n} -",                      # - 1 -
}
POSITIONS = ("bottom-center", "bottom-right", "bottom-left", "top-center", "top-right", "top-left")


def khmer_number(n: int) -> str:
    return "".join(KHMER_DIGITS[int(d)] for d in str(n))


def number_text(style: str, n: int, total: int) -> str:
    return NUMBER_STYLES[style].format(n=n, t=total, k=khmer_number(n), kt=khmer_number(total))


def add_page_numbers(doc: pymupdf.Document, pages: list[int], style: str = "khmer", position: str = "bottom-center",
                     start: int = 1, size: float = 11, margin: float = 28, font_path: str | None = None) -> None:
    """Number `pages` (0-based, in order) from `start`; "of N" counts the pages numbered."""
    font = load_font(font_path) if font_path else default_font()
    total = start + len(pages) - 1
    vert, horiz = position.split("-")
    for i, pno in enumerate(pages):
        page = doc[pno]
        r = page.rect  # as shown (a turned page: its turned shape)
        text = number_text(style, start + i, total)
        h = font.line_height(size) * 1.4
        y0 = r.y1 - margin - h if vert == "bottom" else r.y0 + margin - h * 0.3
        box = pymupdf.Rect(r.x0 + margin, y0, r.x1 - margin, y0 + h)
        if not page.rotation:
            insert_khmer_text(page, box, text, font=font, size=size, align=horiz, wrap_text=False)
            continue
        # a turned page: written text would lie sideways, so place it upright like a watermark
        src = watermark_source(text, size=size, color=(0, 0, 0), opacity=1.0, font_path=font_path)
        w, hh = src[0].rect.width, src[0].rect.height
        x0 = {"left": box.x0, "right": box.x1 - w, "center": (box.x0 + box.x1 - w) / 2}[horiz]
        y0 = (box.y0 + box.y1 - hh) / 2
        place = pymupdf.Rect(x0, y0, x0 + w, y0 + hh) * page.derotation_matrix
        page.show_pdf_page(place, src, 0, rotate=page.rotation)


# ---- watermark --------------------------------------------------------------------
def _see_through(src: pymupdf.Document, opacity: float) -> None:
    """Make everything on src's only page `opacity` see-through."""
    if opacity >= 1:
        return
    page = src[0]
    page.clean_contents()  # one content stream (first: cleaning drops resources not used yet)
    gs = _new_obj(src, f"<< /Type /ExtGState /ca {opacity:.2f} /CA {opacity:.2f} >>")
    _set_resource(page, src, "ExtGState", "KPWM", gs)
    xref = page.get_contents()[0]
    src.update_stream(xref, b"q /KPWM gs\n" + src.xref_stream(xref) + b"\nQ")


def watermark_source(text: str | None = None, image: bytes | None = None, size: float = 60,
                     color: tuple[float, float, float] = (0.6, 0.6, 0.6), opacity: float = 0.3,
                     font_path: str | None = None) -> pymupdf.Document:
    """The watermark on a page of its own, cut to its size."""
    src = pymupdf.open()
    if image is not None:
        pix = pymupdf.Pixmap(image)
        page = src.new_page(width=pix.width, height=pix.height)
        page.insert_image(page.rect, stream=image)
    else:
        font = load_font(font_path) if font_path else default_font()
        wide = pymupdf.Rect(0, 0, size * max(len(text), 1) * 1.2 + 40, font.line_height(size) * 2 + 20)
        scratch = pymupdf.open().new_page(width=wide.width, height=wide.height)  # measure it first
        covered = insert_khmer_text(scratch, wide, text, font=font, size=size, color=color, wrap_text=False)
        pad = size * 0.15
        page = src.new_page(width=covered.width + 2 * pad, height=covered.height + 2 * pad)
        at = wide + (pad - covered.x0, pad - covered.y0, pad - covered.x0, pad - covered.y0)
        insert_khmer_text(page, at, text, font=font, size=size, color=color, wrap_text=False)
    _see_through(src, opacity)
    return src


def add_watermark(doc: pymupdf.Document, pages: list[int], src: pymupdf.Document, angle: float = 45,
                  scale: float = 1.0, behind: bool = False, fill: float = 0.8) -> None:
    """Draw the watermark (watermark_source) in the middle of each page, turned `angle` degrees
    (counter-clockwise), `scale` times its size but never wider or taller than `fill` of the page."""
    w, h = src[0].rect.width * scale, src[0].rect.height * scale
    a = math.radians(angle)
    bw, bh = abs(w * math.cos(a)) + abs(h * math.sin(a)), abs(w * math.sin(a)) + abs(h * math.cos(a))
    for pno in pages:
        page = doc[pno]
        r = page.rect  # as shown
        k = min(1.0, fill * r.width / bw, fill * r.height / bh)
        c = (r.tl + r.br) / 2
        box = pymupdf.Rect(c.x - bw * k / 2, c.y - bh * k / 2, c.x + bw * k / 2, c.y + bh * k / 2)
        turn = angle
        if page.rotation:  # page coordinates are the unturned page's: turn the box (and the watermark) back
            box = box * page.derotation_matrix
            turn = angle + page.rotation
        page.show_pdf_page(box, src, 0, rotate=turn, overlay=not behind, keep_proportion=True)
