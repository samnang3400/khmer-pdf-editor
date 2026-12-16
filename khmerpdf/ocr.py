"""Optical character recognition (Tesseract) for scanned pages and for text
whose font we can't decode.

We run the Tesseract program and read its hOCR output. (MuPDF has Tesseract
built in, but it keeps only the first character of each recognised symbol,
which drops every Khmer subscript: ក្តី comes back as ក្ី.)

Where Tesseract is looked for, first found wins:
  1. $KHMERPDF_TESSERACT
  2. tesseract/ next to the app (bundled by the Windows installer)
  3. `tesseract` on PATH, then the usual Windows install folders
Language data: $KHMERPDF_TESSDATA, else khmerpdf/tessdata (khm + eng, shipped).
"""
from __future__ import annotations

import html
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from dataclasses import replace as dataclass_replace
from pathlib import Path

import pymupdf

TESSDATA = Path(__file__).parent / "tessdata"
OCR_DPI = 300
LANGS = "khm+eng"


def _app_dir() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))


def find_tesseract() -> str | None:
    env = os.environ.get("KHMERPDF_TESSERACT")
    if env and Path(env).is_file():
        return env
    exe = "tesseract.exe" if os.name == "nt" else "tesseract"
    bundled = _app_dir() / "tesseract" / exe
    if bundled.is_file():
        return str(bundled)
    found = shutil.which("tesseract")
    if found:
        return found
    if os.name == "nt":
        for base in (os.environ.get("ProgramFiles", r"C:\Program Files"),
                     os.environ.get("LOCALAPPDATA", "")):
            p = Path(base) / "Tesseract-OCR" / exe
            if p.is_file():
                return str(p)
    return None


def tessdata_dir() -> Path:
    return Path(os.environ.get("KHMERPDF_TESSDATA", TESSDATA))


def available() -> bool:
    return find_tesseract() is not None and (tessdata_dir() / "khm.traineddata").is_file()


@dataclass
class OcrLine:
    rect: pymupdf.Rect     # page coordinates (as displayed)
    baseline: float
    text: str
    height: float          # Tesseract's line height (x_size), in points
    confidence: float      # 0..100, mean of the words
    tab: float = 0.0       # a list item's text starts this far right of rect.x0 ('•' tab 'text')
    words: list = field(default_factory=list)  # (text, Rect) of each word, page coordinates


def _bbox(title: str) -> tuple[float, ...]:
    m = re.search(r"bbox (\d+) (\d+) (\d+) (\d+)", title)
    return tuple(float(v) for v in m.groups()) if m else (0, 0, 0, 0)


# What Tesseract makes of a round or square bullet: "e", "G", "©", "@"... A
# first "word" of one such character with a wide gap after it is a bullet.
BULLET_LOOKALIKES = set("eoOGQ0©®@«»*°¢€•●○■□▪◦·")
BULLET_GAP = 0.5  # (of the line's x-height) the gap a bullet leaves before its text


def _bullet(words: list[tuple[str, tuple[float, ...]]], xsize: float) -> bool:
    if len(words) < 2:
        return False
    (t0, b0), (t1, b1) = words[0], words[1]
    return (len(t0) == 1 and t0 in BULLET_LOOKALIKES and b0[2] - b0[0] <= 1.2 * xsize
            and b1[0] - b0[2] >= BULLET_GAP * xsize and not t1[:1].islower())


def parse_hocr(hocr: str, scale: float, origin: tuple[float, float] = (0, 0)) -> list[OcrLine]:
    """hOCR -> lines in page coordinates. `scale` = points per image pixel."""
    lines: list[OcrLine] = []
    ox, oy = origin
    parts = re.split(r"<span class='ocr_line'", hocr)[1:]
    for part in parts:
        title = re.match(r"[^>]*title=\"([^\"]*)\"", part)
        if not title:
            continue
        t = title.group(1)
        x0, y0, x1, y1 = _bbox(t)
        m = re.search(r"baseline (-?[\d.]+) (-?[\d.]+)", t)
        base = y1 + (float(m.group(2)) if m else 0)
        m = re.search(r"x_size ([\d.]+)", t)
        xsize = float(m.group(1)) if m else y1 - y0
        words = re.findall(r"<span class='ocrx_word'[^>]*title='([^']*)'[^>]*>(.*?)</span>", part, re.S)
        words = [(wt, html.unescape(re.sub(r"<[^>]+>", "", wtext)).strip()) for wt, wtext in words]
        words = [(wt, w) for wt, w in words if w]
        bullet = _bullet([(w, _bbox(wt)) for wt, w in words], xsize)
        tab = (_bbox(words[1][0])[0] - x0) * scale if bullet else 0.0
        out, confs, prev_x1, boxes = "", [], None, []
        for k, (wt, wtext) in enumerate(words):
            wx0, wy0, wx1, wy1 = _bbox(wt)
            if bullet and k == 0:
                out, prev_x1 = "•\t", None  # like a numbered item: bullet, tab, text
                continue
            boxes.append((wtext, pymupdf.Rect(ox + wx0 * scale, oy + wy0 * scale, ox + wx1 * scale, oy + wy1 * scale)))
            if prev_x1 is not None:
                # a real gap is a space; Tesseract also splits words at tight joins
                out += " " if wx0 - prev_x1 > 0.2 * xsize else ""
            out += wtext
            prev_x1 = wx1
            c = re.search(r"x_wconf (\d+)", wt)
            confs.append(float(c.group(1)) if c else 0.0)
        if not out.strip():
            continue
        lines.append(OcrLine(rect=pymupdf.Rect(ox + x0 * scale, oy + y0 * scale, ox + x1 * scale, oy + y1 * scale),
                             baseline=oy + base * scale, text=out, height=xsize * scale,
                             confidence=sum(confs) / len(confs) if confs else 0.0, tab=tab,
                             words=boxes))
    return lines


def recognize(page: pymupdf.Page, clip: pymupdf.Rect | None = None, dpi: int = OCR_DPI) -> list[OcrLine]:
    """OCR a page (or part of it). Raises RuntimeError if Tesseract is missing."""
    if clip is not None:
        png, origin = area_image(page, clip, dpi)
        return run(png, dpi, origin, AREA_PSM)
    return run(render(page, None, dpi), dpi)


def render(page: pymupdf.Page, clip: pymupdf.Rect | None = None, dpi: int = OCR_DPI) -> bytes:
    """The page image Tesseract reads (separate, so callers can run `run` in a thread)."""
    return page.get_pixmap(dpi=dpi, clip=clip, alpha=False, colorspace=pymupdf.csGRAY).tobytes("png")


AREA_PAD = 24   # white pixels around a box's picture: Tesseract misses text touching the edge
AREA_PSM = 6    # a box is read as one block of text (whole pages: automatic layout)


def area_image(page: pymupdf.Page, clip: pymupdf.Rect, dpi: int = OCR_DPI) -> tuple[bytes, tuple[float, float]]:
    """(png, origin) for OCR of a box drawn on the page (as displayed), with
    a white margin; `origin` is where the picture's corner is on the page."""
    clip = pymupdf.Rect(clip) & page.rect
    src = page.get_pixmap(dpi=dpi, clip=clip, alpha=False, colorspace=pymupdf.csGRAY)  # (clip: as displayed)
    pad = AREA_PAD
    out = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, src.width + 2 * pad, src.height + 2 * pad), False)
    out.clear_with(255)
    src.set_origin(pad, pad)
    out.copy(src, pymupdf.IRect(pad, pad, pad + src.width, pad + src.height))
    k = 72 / dpi
    return out.tobytes("png"), (clip.x0 - pad * k, clip.y0 - pad * k)


def run(png: bytes, dpi: int = OCR_DPI, origin=(0, 0), psm: int = 3) -> list[OcrLine]:
    exe = find_tesseract()
    if not exe:
        raise RuntimeError("Tesseract OCR was not found.")
    langs = LANGS if (tessdata_dir() / "eng.traineddata").is_file() else "khm"
    cmd = [exe, "stdin", "stdout", "-l", langs, "--tessdata-dir", str(tessdata_dir()), "--dpi", str(dpi),
           "--psm", str(psm), "-c", "tessedit_create_hocr=1", "-c", "tessedit_create_txt=0"]
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console flashing up on Windows
    res = subprocess.run(cmd, input=png, capture_output=True, timeout=300, creationflags=flags)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.decode("utf-8", "replace").strip() or "Tesseract failed")
    return clean(parse_hocr(res.stdout.decode("utf-8", "replace"), 72 / dpi, tuple(origin)))


JUNK_CONFIDENCE = 15  # below this a short line is noise (a border, an ornament, a speck)


def clean(lines: list[OcrLine]) -> list[OcrLine]:
    """Drop noise lines and put right Tesseract's usual Khmer mistakes."""
    from .ocrfix import correct

    def khmer(t):
        return any("\u1780" <= c <= "\u17ff" for c in t)
    khmer_page = sum(khmer(ln.text) for ln in lines) > len(lines) / 2
    out = []
    for ln in lines:
        visible = [c for c in ln.text if not c.isspace()]
        letters = sum(1 for c in visible if "\u1780" <= c <= "\u17b3" or c.isalpha() and c.isascii())
        if ln.confidence < JUNK_CONFIDENCE and letters < 6:
            continue  # (a real line read badly stays: it's marked "please check")
        if khmer_page and not khmer(ln.text) and len(visible) <= 3 and not any(c.isdigit() for c in visible):
            continue  # "A", "r=" on a Khmer page: an ornament read as letters
        if letters < 2 and ln.confidence < 60 and not all(c.isdigit() or c in ".-()" for c in visible):
            continue  # "ជ", ">ៗ2=0": a speck or a border, not a page number
        out.append(dataclass_replace(ln, text=correct(ln.text)))
    return out


SCAN_COVER = 0.8  # an image covering this much of the page is a scan; smaller ones are pictures


def page_images(page: pymupdf.Page) -> tuple[list[pymupdf.Rect], list[pymupdf.Rect]]:
    """(scans, pictures): where the page's images are. OCR reads scans and
    leaves pictures alone - text in a photo or logo is part of the picture."""
    area = abs(page.rect)
    scans, pictures = [], []
    page._image_info = None  # PyMuPDF caches this per page object, also across edits
    for img in page.get_image_info():
        r = pymupdf.Rect(img["bbox"]) & page.rect
        if r.is_empty:
            continue
        (scans if abs(r) >= SCAN_COVER * area else pictures).append(r)
    return scans, pictures


def is_scanned(page: pymupdf.Page) -> bool:
    """No real text, but an image covering (nearly) the whole page."""
    if page.get_text("text").strip():
        return False
    return bool(page_images(page)[0])


def looks_like_text(text: str) -> bool:
    """OCR of a photo or a drawing gives strings of symbols; real text is
    mostly letters and digits."""
    chars = [c for c in text if not c.isspace()]
    if len(chars) < 2:
        return False
    good = sum(1 for c in chars if c.isalnum() or "\u1780" <= c <= "\u17ff")
    return good >= 0.6 * len(chars)
