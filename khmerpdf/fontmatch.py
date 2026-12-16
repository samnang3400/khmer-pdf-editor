"""Which English font a picture of text is in (for OCR'd lines).

OCR gives the words, not the font. To keep the look when an OCR'd line is
edited, each English line is drawn in the English fonts installed on this
computer, sized to the width the line spans, and compared with the page's own
picture of it: the font whose letters cover the same ink wins. The family is
picked once per page (from its longest lines); each line then only picks
regular or bold.

Pictures are compared as bit masks held in Python ints (one byte per pixel,
0 or 1), so AND/OR/shift and int.bit_count do the work without numpy.
"""
from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache

import pymupdf

ZOOM = 4.0          # pixels per point the lines are compared at (a regular stroke is ~4 px)
SAMPLE_LINES = 4    # English lines with the most letters: the page's family is picked from them
MIN_SCORE = 0.55    # below this no font looks like the text: keep the default
KEEP_SCORE = 0.8    # the family found on the page before is kept when it looks this right here
SPREAD_WEIGHT = 6.0 # the right font gives every word the same size: uneven sizes count against a font
_INK = bytes(1 if b < 140 else 0 for b in range(256))


@dataclass
class Match:
    path: str       # the regular font file (its family is the line's font)
    bold: bool      # most of the line is bold
    size: float
    score: float
    bold_words: list = None  # [(word, bold)] when the line mixes bold and regular words ("Name: Sok")
    bold_path: str = ""      # the family's bold file, if it has one

    def runs(self, text: str) -> list:
        """The line's styles (bold words) as runs over `text`."""
        from .styles import Style, merge
        if not self.bold_words:
            return [(text, Style(bold=self.bold))]
        out, pos = [], 0
        for word, bold in self.bold_words:
            at = text.find(word, pos)
            if at < 0:
                continue
            gap = text[pos:at]  # spaces (or a bullet) go with the word before, or the first word
            out.append((gap, out[-1][1] if out else Style(bold=bold)))
            out.append((word, Style(bold=bold)))
            pos = at + len(word)
        out.append((text[pos:], out[-1][1] if out else Style(bold=self.bold)))
        return merge(out)


def is_latin(text: str) -> bool:
    """English (Latin) text, with enough letters to judge its font."""
    if any("ក" <= c <= "៿" for c in text):
        return False
    return sum(c.isascii() and c.isalpha() for c in text) >= 3


@lru_cache(maxsize=64)
def _font(path: str) -> pymupdf.Font:
    return pymupdf.Font(fontfile=path)


def _mask(pix: pymupdf.Pixmap, w: int, h: int) -> int:
    """Ink (dark pixels) of a w x h picture (cut or padded with paper to that size)."""
    s, st = pix.samples, pix.stride
    rows = b"".join(s[r * st:r * st + min(w, pix.width)].ljust(w, b"\xff") if r < pix.height else b"\xff" * w
                    for r in range(h))
    return int.from_bytes(rows.translate(_INK), "big")


def _window(rects: list, clip: pymupdf.Rect, w: int, h: int) -> int:
    """Mask of the words' boxes (leaves out table borders and other lines)."""
    buf = bytearray(w * h)
    for r in rects:
        x0, x1 = max(0, int((r.x0 - clip.x0) * ZOOM)), min(w, int((r.x1 - clip.x0) * ZOOM) + 1)
        y0, y1 = max(0, int((r.y0 - clip.y0) * ZOOM)), min(h, int((r.y1 - clip.y0) * ZOOM) + 1)
        for y in range(y0, y1):
            buf[y * w + x0:y * w + x1] = b"\x01" * (x1 - x0)
    return int.from_bytes(bytes(buf), "big")


LONG_RUN = 14  # pixels: ink runs this long are rules, borders or crossbars, not a stem's width


def _thickness(m: int) -> float:
    """Mean length of the ink runs along the rows: the letters' stem width.
    Long runs (a table border through the word, a T's bar) are left out, on
    the page and on the drawn text alike."""
    long = m
    for k in range(1, LONG_RUN):
        long &= m >> (8 * k)  # ink with LONG_RUN-1 more ink pixels to its left
    spread = long
    for k in range(1, LONG_RUN):
        spread |= long << (8 * k)
    m &= ~spread
    starts = m & ~(m >> 8)  # (a pixel's left neighbour is the next byte up)
    return m.bit_count() / max(1, starts.bit_count())


def _grow(m: int, w: int) -> int:
    """The mask one pixel bigger all round (letters a pixel off still match)."""
    return m | m << 8 | m >> 8 | m << (8 * w) | m >> (8 * w)


def _score(a: int, b: int, w: int) -> float:
    """How alike two masks are: of each one's ink, how much lies on (or a
    pixel from) the other's; both must be high (F-measure)."""
    na, nb = a.bit_count(), b.bit_count()
    if not na or not nb:
        return 0.0
    recall = (a & _grow(b, w)).bit_count() / na
    precision = (b & _grow(a, w)).bit_count() / nb
    return 2 * recall * precision / (recall + precision) if recall + precision else 0.0


@lru_cache(maxsize=64)
def _hb(path: str):
    import uharfbuzz as hb
    face = hb.Face(hb.Blob.from_file_path(path))
    return hb.Font(face), face.upem


def _ink(f: pymupdf.Font, path: str, word: str) -> tuple[float, float]:
    """(left bearing, ink width) of a word at size 1."""
    font, upem = _hb(path)
    first, last = (font.get_nominal_glyph(ord(word[0])), font.get_nominal_glyph(ord(word[-1])))
    if first is None or last is None:
        raise ValueError("not in the font")
    e0, e1 = font.get_glyph_extents(first), font.get_glyph_extents(last)
    lsb = e0.x_bearing / upem
    rsb = (font.get_glyph_h_advance(last) - e1.x_bearing - e1.width) / upem
    return lsb, f.text_length(word, 1) - lsb - rsb


class _Line:
    """One OCR'd line: its picture from the page and where its words are."""

    def __init__(self, page: pymupdf.Page, o, drawing=None):
        self.baseline = o.baseline
        self.words = [(t, r) for t, r in (getattr(o, "words", None) or []) if t.strip()]
        if not self.words:
            self.words = [(o.text.strip().split("\t")[-1], pymupdf.Rect(o.rect))]
        self.letters = sum(c.isalpha() for t, _ in self.words for c in t)
        x0 = min(r.x0 for _, r in self.words)
        self.clip = pymupdf.Rect(x0 - 3, o.rect.y0 - 3, o.rect.x1 + 3, o.rect.y1 + 3) & page.rect
        pix = (drawing or page).get_pixmap(matrix=pymupdf.Matrix(ZOOM, ZOOM), clip=self.clip,
                                           colorspace=pymupdf.csGRAY, alpha=False)
        self.w, self.h = pix.width, pix.height
        self.window = _window([r for _, r in self.words], self.clip, self.w, self.h)
        ink = _mask(pix, self.w, self.h) & self.window
        if ink.bit_count() > 0.5 * self.window.bit_count():
            ink = self.window & ~ink  # light text on a dark band
        self.mask = ink
        self.word_windows = [_window([r], self.clip, self.w, self.h) for _, r in self.words]

    @property
    def thickness(self) -> float:
        if not hasattr(self, "_thick"):
            self._thick = _thickness(self.mask)
        return self._thick

    @property
    def word_thickness(self) -> list[float]:
        if not hasattr(self, "_word_thick"):
            self._word_thick = [_thickness(self.mask & win) for win in self.word_windows]
        return self._word_thick

    def score(self, path: str, thickness: bool = False) -> tuple[float, float, float, list]:
        """(how alike, font size) for this line's words drawn in this font,
        each where the page has it, all at one size, and its stroke thickness
        (the line's, and each word's: with `thickness`, else 0 and []).
        How alike = the ink in common, less how unevenly sized the words come
        out in this font."""
        f = _font(path)
        sizes, placed = [], []
        for t, r in self.words:
            try:
                lsb, ink = _ink(f, path, t)
            except Exception:
                continue
            if ink > 0:
                placed.append((t, r, lsb))
                if len(t) >= 3:
                    sizes.append(r.width / ink)
        if not sizes:
            sizes = [r.width / ink for t, r, lsb in placed for ink in [_ink(f, path, t)[1]]]
        if not sizes:
            return 0.0, 0.0, 0.0, []
        size = sorted(sizes)[len(sizes) // 2]
        mean = sum(sizes) / len(sizes)
        spread = (sum((x - mean) ** 2 for x in sizes) / len(sizes)) ** 0.5 / mean
        if not 3 <= size <= 200:
            return 0.0, size, 0.0, []
        doc = pymupdf.open()
        page = doc.new_page(width=self.clip.width, height=self.clip.height)
        tw = pymupdf.TextWriter(page.rect)
        for t, r, lsb in placed:
            tw.append((r.x0 - lsb * size - self.clip.x0, self.baseline - self.clip.y0), t, font=f, fontsize=size)
        tw.write_text(page)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(ZOOM, ZOOM), colorspace=pymupdf.csGRAY, alpha=False)
        drawn = _mask(pix, self.w, self.h) & self.window
        sc = _score(self.mask, drawn, self.w) - SPREAD_WEIGHT * spread
        if not thickness:
            return sc, size, 0.0, []
        return sc, size, _thickness(drawn), [_thickness(drawn & win) for win in self.word_windows]


_last_family: dict[int, str] = {}  # id(document) -> family found on its last page


def candidates() -> dict[str, dict[str, str]]:
    """Installed English families with their Regular (and Bold) files."""
    from .engine import system_latin_fonts
    return {f: {k: v for k, v in s.items() if k in ("Regular", "Bold")} for f, s in system_latin_fonts().items()}


def match_lines(page: pymupdf.Page, ocr_lines: list, fonts: dict[str, dict[str, str]] | None = None) -> dict[int, Match]:
    """index in ocr_lines -> the English font its picture looks like, for the
    English lines of the page (none when no installed font looks right)."""
    fonts = candidates() if fonts is None else fonts
    idx = [i for i, o in enumerate(ocr_lines) if is_latin(o.text)]
    if not idx or not fonts:
        return {}
    drawing = page.get_displaylist()  # the page is drawn once, each line cut from it
    lines = {i: _Line(page, ocr_lines[i], drawing) for i in idx}
    sample = sorted(idx, key=lambda i: -lines[i].letters)[:SAMPLE_LINES]

    def family_score(line: _Line, styles: dict[str, str]) -> float:
        return max(line.score(path)[0] for path in styles.values())

    # the family of the document's last page first: most documents keep one font (no need to try them all)
    key = id(page.parent)
    last = _last_family.get(key)
    if last in fonts and sum(family_score(lines[i], fonts[last]) for i in sample) >= KEEP_SCORE * len(sample):
        family = last
    else:
        family = max(fonts, key=lambda f: sum(family_score(lines[i], fonts[f]) for i in sample))
    _last_family[key] = family
    styles = fonts[family]
    out = {}
    for i in idx:
        line = lines[i]
        sc, size, thick, words = line.score(styles["Regular"], True)
        bold, bold_words = False, None
        if "Bold" in styles:  # bold or not: whichever stroke width is nearer the page's
            bsc, bsize, bthick, bwords = line.score(styles["Bold"], True)
            if abs(line.thickness - bthick) < abs(line.thickness - thick):
                sc, size, bold = bsc, bsize, True
            flags = _bold_words(line, words, bwords, bold)
            if len(set(flags)) > 1:
                bold_words = [(t, f) for (t, _), f in zip(line.words, flags)]
        if sc >= MIN_SCORE:
            out[i] = Match(styles["Regular"], bold, round(size * 2) / 2, sc, bold_words, styles.get("Bold", ""))
    return out


def _bold_words(line: _Line, regular: list, bold: list, line_bold: bool) -> list[bool]:
    """Each word bold or not, by its own stroke width. Words too short to
    judge (":", "of") go with the word before them (or the line)."""
    flags, prev = [], line_bold
    for (t, _), page, r, b in zip(line.words, line.word_thickness, regular, bold):
        if sum(c.isalpha() for c in t) >= 3 and r and b:
            prev = abs(page - b) < abs(page - r)
        flags.append(prev)
    return flags
