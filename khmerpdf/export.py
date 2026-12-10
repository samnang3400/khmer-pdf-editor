"""Save As Picture or Text: pages as pictures (PNG, JPEG, WebP, TIFF, BMP),
as SVG drawings, or the document's text as a Unicode .txt file.

Pictures are the page drawn at the dpi asked for (notes, highlights and form
fields included) and carry that dpi, so they print at the page's real size.
SVG keeps the page as shapes: sharp at any size. Text comes from the same
reading as the editor, so text recovered from broken Khmer PDFs and from
legacy fonts comes out as real Unicode Khmer, one paragraph per block.

One page gives the file named; several pages give name-1.png, name-2.png...
(or one .txt with every page). Files are written next to their final name and
then moved there, so a failed save never leaves half a file."""
from __future__ import annotations

import math
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pymupdf
from PySide6.QtCore import QSettings, Qt
from PySide6.QtGui import QImage, QImageWriter
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QHBoxLayout,
                               QLabel, QLineEdit, QRadioButton, QSlider, QSpinBox, QVBoxLayout, QWidget)

from .engine import paragraphs, text_lines
from .printing import parse_pages
from .recover import page_rules


@dataclass(frozen=True)
class Format:
    key: str        # also the file extension
    name: str       # shown in the list
    qt: str = ""    # Qt's writer for pictures; "" = not a picture
    lossy: bool = False


FORMATS = [
    Format("png", "PNG picture", "png"),
    Format("jpg", "JPEG picture (smaller files, for photos)", "jpeg", lossy=True),
    Format("webp", "WebP picture", "webp", lossy=True),
    Format("tiff", "TIFF picture", "tiff"),
    Format("bmp", "BMP picture", "bmp"),
    Format("svg", "SVG drawing (sharp at any size)"),
    Format("txt", "Text (Unicode Khmer, for copying into other programs)"),
]
BY_KEY = {f.key: f for f in FORMATS}
DPIS = (72, 96, 150, 200, 300, 600)
MAX_PIXELS = 100_000_000   # ~300 MB of picture: bigger pages are drawn at a lower dpi
MAX_SIDE = 65_000          # JPEG and WebP can't go wider or taller than this


def available() -> list[Format]:
    """The formats this computer's Qt can write (pictures need its image plugins)."""
    can = {bytes(f).decode().lower() for f in QImageWriter.supportedImageFormats()}
    return [f for f in FORMATS if not f.qt or f.qt in can]


def pixel_size(page: pymupdf.Page, dpi: float) -> tuple[int, int]:
    r = page.rect
    return max(1, round(r.width * dpi / 72)), max(1, round(r.height * dpi / 72))


def fitting_dpi(page: pymupdf.Page, dpi: float) -> float:
    """`dpi`, or less if the page would be too big a picture at it (a poster at 600 dpi)."""
    w, h = pixel_size(page, dpi)
    scale = min(1.0, math.sqrt(MAX_PIXELS / (w * h)), MAX_SIDE / max(w, h))
    return dpi * scale if scale < 1 else dpi


def render(page: pymupdf.Page, dpi: float) -> QImage:
    """The page as a picture at `dpi` (with notes, highlights and filled-in fields)."""
    pix = page.get_pixmap(dpi=round(dpi), alpha=False, annots=True)
    img = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format_RGB888).copy()
    dpm = round(dpi / 0.0254)
    img.setDotsPerMeterX(dpm)
    img.setDotsPerMeterY(dpm)
    return img


def page_text(page: pymupdf.Page) -> str:
    """The page's text as the editor reads it (recovered, legacy fonts converted),
    paragraphs separated by a blank line."""
    rules = page_rules(page)
    paras = paragraphs(text_lines(page, rules), rules=rules)
    return "\n\n".join(p.text.strip() for p in paras if p.text.strip())


def file_names(path: str, pages: list[int], count: int) -> list[str]:
    """Where each page goes: `path` for one page, else path-1.png, path-2.png...
    numbered with the page numbers, padded to the document's page count."""
    if len(pages) == 1:
        return [path]
    p = Path(path)
    width = len(str(count))
    return [str(p.with_name(f"{p.stem}-{n + 1:0{width}d}{p.suffix}")) for n in pages]


def _atomic(path: str, write) -> None:
    """write(tmp_path) and move it into place only when it worked."""
    fd, tmp = tempfile.mkstemp(suffix=Path(path).suffix, dir=str(Path(path).parent))
    os.close(fd)
    try:
        write(tmp)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def save_picture(img: QImage, path: str, fmt: Format, quality: int) -> None:
    def write(tmp):
        w = QImageWriter(tmp, fmt.qt.encode())
        if fmt.lossy:
            w.setQuality(quality)
        if fmt.key == "tiff":
            w.setCompression(1)  # LZW: no loss, much smaller
        if not w.write(img):
            raise OSError(w.errorString())
    _atomic(path, write)


def save_page(page: pymupdf.Page, path: str, fmt: Format, dpi: float = 150, quality: int = 90) -> float:
    """One page as a picture or SVG file. Returns the dpi used (lower than asked for a huge page)."""
    if fmt.key == "svg":
        svg = page.get_svg_image(text_as_path=True)
        _atomic(path, lambda tmp: Path(tmp).write_text(svg, encoding="utf-8"))
        return dpi
    used = fitting_dpi(page, dpi)
    save_picture(render(page, used), path, fmt, quality)
    return used


def save_text(doc: pymupdf.Document, pages: list[int], path: str) -> None:
    """The text of `pages` as one UTF-8 file (with a BOM, so Notepad and Word know it's Unicode)."""
    parts = []
    for n in pages:
        text = page_text(doc[n])
        parts.append(f"===== Page {n + 1} =====\n\n{text}" if len(pages) > 1 else text)
    out = "\n\n\n".join(parts).rstrip() + "\n"
    _atomic(path, lambda tmp: Path(tmp).write_text(out, encoding="utf-8-sig", newline="\r\n" if os.name == "nt" else "\n"))


class ExportDialog(QDialog):
    """Which format, which pages, how sharp. The choices are remembered."""

    def __init__(self, doc: pymupdf.Document, current: int, selected: list[int], settings: QSettings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Save As Picture or Text")
        self.doc, self.current, self.settings = doc, current, settings
        self.selected = selected if len(selected) > 1 else []
        n = doc.page_count

        self.format_box = QComboBox()
        self.formats = available()
        for f in self.formats:
            self.format_box.addItem(f.name, f.key)
        i = self.format_box.findData(settings.value("export/format", "png"))
        self.format_box.setCurrentIndex(max(i, 0))

        self.all_btn = QRadioButton(f"All ({n} page{'s' if n != 1 else ''})")
        self.cur_btn = QRadioButton(f"Current page ({current + 1})")
        self.sel_btn = QRadioButton(f"Selected pages ({len(self.selected)})")
        self.range_btn = QRadioButton("Pages:")
        self.range_edit = QLineEdit(placeholderText="e.g. 1-3, 5")
        group = QButtonGroup(self)
        for b in (self.all_btn, self.cur_btn, self.sel_btn, self.range_btn):
            group.addButton(b)
        self.sel_btn.setVisible(bool(self.selected))
        (self.sel_btn if self.selected else self.cur_btn if n > 1 else self.all_btn).setChecked(True)
        pages_box = QVBoxLayout()
        for b in (self.all_btn, self.cur_btn, self.sel_btn):
            pages_box.addWidget(b)
        rr = QHBoxLayout()
        rr.addWidget(self.range_btn)
        rr.addWidget(self.range_edit, 1)
        pages_box.addLayout(rr)

        self.dpi_box = QSpinBox(minimum=36, maximum=1200, singleStep=50, suffix=" dpi")
        self.dpi_box.setValue(settings.value("export/dpi", 150, type=int))
        self.dpi_presets = QComboBox()
        self.dpi_presets.addItem("Common…", 0)
        for d, what in zip(DPIS, ("screen", "screen", "good", "", "print", "high quality print")):
            self.dpi_presets.addItem(f"{d}" + (f" ({what})" if what else ""), d)
        self.dpi_presets.activated.connect(self._preset)
        dpi_row = QHBoxLayout()
        dpi_row.addWidget(self.dpi_box)
        dpi_row.addWidget(self.dpi_presets)
        dpi_row.addStretch(1)
        self.dpi_w = QWidget()
        self.dpi_w.setLayout(dpi_row)
        dpi_row.setContentsMargins(0, 0, 0, 0)

        self.quality = QSlider(minimum=10, maximum=100, orientation=Qt.Horizontal)
        self.quality.setValue(settings.value("export/quality", 90, type=int))
        self.quality_label = QLabel()
        q_row = QHBoxLayout()
        q_row.setContentsMargins(0, 0, 0, 0)
        q_row.addWidget(self.quality, 1)
        q_row.addWidget(self.quality_label)
        self.quality_w = QWidget()
        self.quality_w.setLayout(q_row)

        self.info = QLabel(wordWrap=True)
        self.info.setStyleSheet("color: palette(placeholder-text);")

        form = QFormLayout()
        form.addRow("Save as:", self.format_box)
        form.addRow("Pages:", pages_box)
        form.addRow("Sharpness:", self.dpi_w)
        form.addRow("Quality:", self.quality_w)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        self.buttons.accepted.connect(self._accept)
        self.buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(self.info)
        lay.addWidget(self.buttons)

        self.format_box.currentIndexChanged.connect(self._update)
        self.dpi_box.valueChanged.connect(self._update)
        self.quality.valueChanged.connect(self._update)
        group.buttonToggled.connect(self._update)
        self.range_edit.textEdited.connect(lambda: (self.range_btn.setChecked(True), self._update()))
        self._update()
        self.setMinimumWidth(460)

    @property
    def format(self) -> Format:
        return BY_KEY[self.format_box.currentData()]

    @property
    def dpi(self) -> int:
        return self.dpi_box.value()

    def pages(self) -> list[int]:
        """The pages chosen ([] when the range typed isn't valid)."""
        if self.all_btn.isChecked():
            return list(range(self.doc.page_count))
        if self.sel_btn.isChecked():
            return list(self.selected)
        if self.range_btn.isChecked():
            return parse_pages(self.range_edit.text(), self.doc.page_count) or []
        return [self.current]

    def _preset(self):
        d = self.dpi_presets.currentData()
        if d:
            self.dpi_box.setValue(d)
        self.dpi_presets.setCurrentIndex(0)

    def _update(self):
        f, pages = self.format, self.pages()
        self.dpi_w.setEnabled(bool(f.qt))
        self.quality_w.setEnabled(f.lossy)
        self.quality_label.setText(f"{self.quality.value()}%")
        self.buttons.button(QDialogButtonBox.Save).setEnabled(bool(pages))
        if not pages:
            self.info.setText(f"Type pages between 1 and {self.doc.page_count}, like 1-3, 5.")
            return
        if f.key == "txt":
            msg = "One text file with the text of " + ("the page." if len(pages) == 1 else
                                                     f"{len(pages)} pages, each under a “Page” heading.")
        else:
            msg = "One file." if len(pages) == 1 else f"{len(pages)} files, numbered by page (name-1, name-2…)."
            if f.qt:
                w, h = pixel_size(self.doc[pages[0]], fitting_dpi(self.doc[pages[0]], self.dpi))
                msg += f" Page {pages[0] + 1} will be {w} × {h} pixels."
        self.info.setText(msg)

    def _accept(self):
        if not self.pages():
            return
        self.settings.setValue("export/format", self.format.key)
        self.settings.setValue("export/dpi", self.dpi)
        self.settings.setValue("export/quality", self.quality.value())
        self.accept()
