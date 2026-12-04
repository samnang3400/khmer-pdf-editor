"""Pictures to PDF: each picture (each frame of a multi-page TIFF) becomes a
page, fitted and centred on the paper, turned the way the camera meant.

JPEG and PNG files go into the PDF as they are (no quality lost, no growth);
MuPDF applies a photo's EXIF orientation itself, as Qt does when reading it.
Other formats (BMP, GIF, TIFF, WebP, ...) are read by Qt and stored as PNG."""
from __future__ import annotations

from pathlib import Path

import pymupdf
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImage, QImageReader

EXTENSIONS = ("png", "jpg", "jpeg", "jfif", "bmp", "gif", "tif", "tiff", "webp", "pbm", "pgm", "ppm")
PATTERN = " ".join(f"*.{e}" for e in EXTENSIONS)
# page choices: name -> (width, height) in points, or None for the picture's own size
PAGES = {"A4": (595.276, 841.89), "Letter": (612.0, 792.0), "Picture size": None}

def is_picture(path: str) -> bool:
    return Path(path).suffix.lower().lstrip(".") in EXTENSIONS


class Frame:
    """One picture to put on a page: the bytes to embed and its size as
    shown (after any EXIF orientation) in pixels, and its dpi."""

    def __init__(self, data: bytes, width: int, height: int, dpi: float):
        self.data, self.width, self.height, self.dpi = data, width, height, dpi


def _encode(img: QImage, fmt: str) -> bytes:
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QIODevice.WriteOnly)
    img.save(buf, fmt, 92 if fmt == "JPEG" else -1)
    return bytes(ba.data())


def _dpi(img: QImage) -> float:
    d = img.dotsPerMeterX() * 0.0254
    return d if 30 <= d <= 2400 else 96.0


def frames(path: str) -> list[Frame]:
    """The pictures in a file. Raises ValueError with a readable reason."""
    name = Path(path).name
    reader = QImageReader(path)
    reader.setAutoTransform(True)  # the size as seen, which is how MuPDF shows the file too
    fmt = bytes(reader.format()).decode().lower()
    if not reader.canRead():
        raise ValueError(f"{name} isn't a picture this app can read"
                         + (" (HEIC photos: share or export them as JPEG first)."
                            if Path(path).suffix.lower() in (".heic", ".heif") else "."))
    out: list[Frame] = []
    for _ in range(max(reader.imageCount(), 1)):
        img = reader.read()
        if img.isNull():
            if out:
                break
            raise ValueError(f"{name} could not be read: {reader.errorString()}")
        single = fmt in ("jpeg", "png") and reader.imageCount() <= 1
        data = Path(path).read_bytes() if single else _encode(img, "PNG")
        out.append(Frame(data, img.width(), img.height(), _dpi(img)))
        if not reader.jumpToNextImage():
            break
    return out


def add_page(doc: pymupdf.Document, frame: Frame, page: str = "A4", at: int = -1) -> None:
    """A page with this picture: on the paper (turned to suit the picture,
    fitted and centred) or, for 'Picture size', exactly as big as the picture."""
    size = PAGES.get(page, PAGES["A4"])
    if size is None:
        w, h = frame.width * 72 / frame.dpi, frame.height * 72 / frame.dpi
        if max(w, h) > 14400:                                      # PDF's largest page: 200 inches
            k = 14400 / max(w, h)
            w, h = w * k, h * k
    else:
        w, h = size if frame.height >= frame.width else (size[1], size[0])
    p = doc.new_page(pno=at, width=w, height=h)
    k = min(w / frame.width, h / frame.height)
    iw, ih = frame.width * k, frame.height * k
    rect = pymupdf.Rect((w - iw) / 2, (h - ih) / 2, (w + iw) / 2, (h + ih) / 2)
    p.insert_image(rect, stream=frame.data, keep_proportion=False)


def to_pdf(paths: list[str], page: str = "A4") -> pymupdf.Document:
    """A new PDF with a page per picture. Raises ValueError naming a file that can't be read."""
    doc = pymupdf.open()
    for path in paths:
        for fr in frames(path):
            add_page(doc, fr, page)
    return doc
