"""Where pages go on the sheets of paper: one page per sheet, several pages
per sheet, the same page repeated (to cut apart), booklets, and large pages
split over several sheets (A3 onto two A4).

Pure geometry, in points, inside the printer's printable area (W × H): the
print dialog draws the result on the preview and on the printer. A *side* is
one face of a sheet; printing on both sides pairs them up (front, back)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

MM = 72 / 25.4
COUNTS = (2, 4, 6, 8, 9, 16)
GAP = 8.0  # points between pages on a sheet


@dataclass
class Piece:
    """A page, or part of one (`clip`, in page points), drawn into `rect` (x, y, w, h)
    on the side, turned a quarter clockwise when `turn`. page None: nothing (a blank)."""
    page: int | None
    rect: tuple[float, float, float, float]
    turn: bool = False
    clip: tuple[float, float, float, float] | None = None
    border: bool = False


@dataclass
class Side:
    pieces: list[Piece] = field(default_factory=list)
    cuts: list[tuple[float, float, float, float]] = field(default_factory=list)   # dashed lines to cut along
    joins: list[tuple[float, float, float, float]] = field(default_factory=list)  # short marks to line up sheets

    def pages(self) -> list[int]:
        return [p.page for p in self.pieces if p.page is not None]


@dataclass
class Settings:
    layout: str = "single"       # single | nup | repeat | booklet | poster
    count: int = 2               # pages (or copies) per sheet; sheets per page for poster
    order: str = "across"        # across | down (several pages per sheet)
    border: bool = False         # a thin frame round each page (several per sheet)
    cut_lines: bool = True       # dashed lines between the copies (repeat)
    size: str = "fit"            # fit | actual | shrink | custom (one page per sheet)
    scale: int = 100             # percent, for size "custom"
    overlap_mm: float = 5.0      # poster: printed on both neighbouring sheets
    which: str = "all"           # all | odd | even
    reverse: bool = False


def choose_pages(pages: list[int], which: str = "all", reverse: bool = False) -> list[int]:
    """Odd or even pages only (1st, 3rd... of the document's numbering), and/or backwards."""
    if which == "odd":
        pages = [p for p in pages if p % 2 == 0]
    elif which == "even":
        pages = [p for p in pages if p % 2 == 1]
    return list(reversed(pages)) if reverse else list(pages)


def _fit(pw: float, ph: float, x: float, y: float, w: float, h: float, turn_ok: bool = True,
         k: float | None = None) -> tuple[tuple[float, float, float, float], bool]:
    """A page of pw × ph centred in the box, turned when it fits bigger that way.
    With `k` it is that scale (no fitting)."""
    turn = turn_ok and (pw > ph) != (w > h) and pw != ph
    if turn:
        pw, ph = ph, pw
    if k is None:
        k = min(w / pw, h / ph)
    return (x + (w - pw * k) / 2, y + (h - ph * k) / 2, pw * k, ph * k), turn


def grid(n: int, W: float, H: float, pw: float, ph: float) -> tuple[int, int, bool]:
    """(columns, rows, turned) for n pages of pw × ph on a W × H side: the
    arrangement where the pages come out biggest."""
    best = None
    for c in range(1, n + 1):
        if n % c:
            continue
        r = n // c
        cw, ch = (W - GAP * (c - 1)) / c, (H - GAP * (r - 1)) / r
        for turn in (False, True):
            a, b = (ph, pw) if turn else (pw, ph)
            k = min(cw / a, ch / b)
            if best is None or k > best[0] + 1e-6:
                best = (k, c, r, turn)
    return best[1], best[2], best[3]


def best_landscape(n: int, W: float, H: float, pw: float, ph: float) -> bool:
    """For n pages per sheet: whether a landscape sheet shows them bigger (W × H as portrait)."""
    def score(w, h):  # bigger first; as big either way: the pages upright
        c, r, turn = grid(n, w, h, pw, ph)
        a, b = (ph, pw) if turn else (pw, ph)
        return round(min((w - GAP * (c - 1)) / c / a, (h - GAP * (r - 1)) / r / b), 4), not turn
    portrait = (min(W, H), max(W, H))
    return score(portrait[1], portrait[0]) > score(*portrait)


def _cells(c: int, r: int, W: float, H: float, order: str) -> list[tuple[float, float, float, float]]:
    cw, ch = (W - GAP * (c - 1)) / c, (H - GAP * (r - 1)) / r
    cells = []
    for i in range(c * r):
        col, row = (i % c, i // c) if order == "across" else (i // r, i % r)
        cells.append((col * (cw + GAP), row * (ch + GAP), cw, ch))
    return cells


def _cut_lines(c: int, r: int, W: float, H: float) -> list[tuple[float, float, float, float]]:
    cw, ch = (W - GAP * (c - 1)) / c, (H - GAP * (r - 1)) / r
    lines = [(i * (cw + GAP) - GAP / 2, 0, i * (cw + GAP) - GAP / 2, H) for i in range(1, c)]
    lines += [(0, j * (ch + GAP) - GAP / 2, W, j * (ch + GAP) - GAP / 2) for j in range(1, r)]
    return lines


def sides(sizes: dict[int, tuple[float, float]], pages: list[int], s: Settings, W: float, H: float) -> list[Side]:
    """The sides to print, in order. `sizes`: page -> (width, height) in points."""
    pages = choose_pages(pages, s.which, s.reverse) if s.layout != "booklet" else list(pages)
    if not pages:
        return []
    if s.layout == "nup":
        return _nup(sizes, pages, s, W, H)
    if s.layout == "repeat":
        return _repeat(sizes, pages, s, W, H)
    if s.layout == "booklet":
        return _booklet(sizes, pages, W, H)
    if s.layout == "poster":
        return [side for p in pages for side in poster(sizes[p], p, s.count, s.overlap_mm * MM, W, H)]
    return [_single(sizes[p], p, s, W, H) for p in pages]


def _single(size, page: int, s: Settings, W: float, H: float) -> Side:
    pw, ph = size
    k = None
    if s.size == "actual":
        k = 1.0
    elif s.size == "custom":
        k = s.scale / 100
    elif s.size == "shrink":
        turn = (pw > ph) != (W > H)
        a, b = (ph, pw) if turn else (pw, ph)
        k = min(1.0, W / a, H / b)
    rect, turn = _fit(pw, ph, 0, 0, W, H, k=k)
    return Side([Piece(page, rect, turn)])


def _nup(sizes, pages, s: Settings, W, H) -> list[Side]:
    pw, ph = sizes[pages[0]]
    c, r, _ = grid(s.count, W, H, pw, ph)
    cells = _cells(c, r, W, H, s.order)
    out = []
    for i in range(0, len(pages), s.count):
        side = Side()
        for cell, p in zip(cells, pages[i:i + s.count]):
            rect, t = _fit(*sizes[p], *cell)  # turned when the cell suits it (as grid() planned)
            side.pieces.append(Piece(p, rect, t, border=s.border))
        out.append(side)
    return out


def _repeat(sizes, pages, s: Settings, W, H) -> list[Side]:
    out = []
    for p in pages:
        pw, ph = sizes[p]
        c, r, _ = grid(s.count, W, H, pw, ph)
        side = Side(cuts=_cut_lines(c, r, W, H) if s.cut_lines else [])
        for cell in _cells(c, r, W, H, "across"):
            rect, t = _fit(pw, ph, *cell)
            side.pieces.append(Piece(p, rect, t))
        out.append(side)
    return out


def booklet_order(n: int) -> list[tuple[int | None, int | None]]:
    """Booklet sides for n pages (0-based, None = blank), as (left, right) halves:
    front of sheet 1, back of sheet 1, front of sheet 2... Fold the printed
    stack in half and staple in the middle: the pages read in order."""
    total = math.ceil(max(n, 1) / 4) * 4
    def pg(i):
        return i if i < n else None
    out = []
    for s in range(total // 4):
        out.append((pg(total - 1 - 2 * s), pg(2 * s)))           # front: last ... first
        out.append((pg(2 * s + 1), pg(total - 2 - 2 * s)))       # back
    return out


def _booklet(sizes, pages, W, H) -> list[Side]:
    """Two pages side by side on a landscape side (W > H)."""
    half = (W - GAP) / 2
    out = []
    for left, right in booklet_order(len(pages)):
        side = Side()
        for i, idx in enumerate((left, right)):
            if idx is None:
                continue
            p = pages[idx]
            rect, t = _fit(*sizes[p], i * (half + GAP), 0, half, H)
            side.pieces.append(Piece(p, rect, t))
        out.append(side)
    return out


def poster_grid(count: int, pw: float, ph: float, overlap: float, W: float, H: float) -> tuple[int, int, float]:
    """(columns, rows, scale) to spread a pw × ph page over `count` sheets of W × H,
    neighbouring sheets sharing `overlap` points: the arrangement printing it biggest."""
    best = None
    for c in range(1, count + 1):
        if count % c:
            continue
        r = count // c
        k = min((c * W - (c - 1) * overlap) / pw, (r * H - (r - 1) * overlap) / ph)
        if best is None or k > best[2] + 1e-6:
            best = (c, r, k)
    return best


def poster_landscape(count: int, pw: float, ph: float, overlap: float, W: float, H: float) -> bool:
    """Whether landscape sheets print the page bigger (W × H as portrait)."""
    a, b = min(W, H), max(W, H)
    return poster_grid(count, pw, ph, overlap, b, a)[2] > poster_grid(count, pw, ph, overlap, a, b)[2] + 1e-6


def poster(size, page: int, count: int, overlap: float, W: float, H: float) -> list[Side]:
    """A page spread over `count` sheets (A3 on two A4: each half at nearly its own size).
    Each sheet shows its part of the page; the strip `overlap` wide along a shared
    edge prints on both sheets, with marks where the next sheet's edge goes."""
    pw, ph = size
    c, r, k = poster_grid(count, pw, ph, overlap, W, H)
    total_w, total_h = c * W - (c - 1) * overlap, r * H - (r - 1) * overlap
    ox, oy = (total_w - pw * k) / 2, (total_h - ph * k) / 2   # the page centred on the whole poster
    out = []
    for row in range(r):
        for col in range(c):
            x0, y0 = col * (W - overlap), row * (H - overlap)    # this sheet, in poster points
            ix0, iy0 = max(x0, ox), max(y0, oy)
            ix1, iy1 = min(x0 + W, ox + pw * k), min(y0 + H, oy + ph * k)
            side = Side()
            if ix1 > ix0 and iy1 > iy0:
                clip = ((ix0 - ox) / k, (iy0 - oy) / k, (ix1 - ox) / k, (iy1 - oy) / k)
                side.pieces.append(Piece(page, (ix0 - x0, iy0 - y0, ix1 - ix0, iy1 - iy0), clip=clip))
            m = min(18.0, W / 10)
            if col < c - 1:   # the next sheet's left edge goes here
                side.joins += [(W - overlap, 0, W - overlap, m), (W - overlap, H - m, W - overlap, H)]
            if row < r - 1:
                side.joins += [(0, H - overlap, m, H - overlap), (W - m, H - overlap, W, H - overlap)]
            out.append(side)
    return out
