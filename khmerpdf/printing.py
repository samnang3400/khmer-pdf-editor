"""Printing with a preview: one dialog with the settings on the left and the
sheet of paper on the right, showing each page exactly as it will print
(fitted or at actual size, turned to the paper, in colour or grey)."""
from __future__ import annotations

import re

import pymupdf
from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPageLayout, QPageSize, QPainter, QPen, QTransform
from PySide6.QtPrintSupport import QPrintDialog, QPrinter, QPrinterInfo
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel,
                               QLineEdit, QMessageBox, QProgressDialog, QPushButton, QRadioButton, QSizePolicy,
                               QSpinBox, QVBoxLayout, QWidget)

_KHMER_DIGITS = str.maketrans("០១២៣៤៥៦៧៨៩", "0123456789")
PAPERS = [("A4", QPageSize.A4), ("A5", QPageSize.A5), ("A3", QPageSize.A3), ("Letter", QPageSize.Letter),
          ("Legal", QPageSize.Legal)]


def parse_pages(text: str, count: int) -> list[int] | None:
    """'1-3, 5, 8-' (Khmer digits too) -> 0-based page numbers in that order,
    each once. None when it isn't a valid list for a document of `count` pages."""
    text = text.translate(_KHMER_DIGITS).replace("–", "-").strip()
    if not text:
        return None
    out: list[int] = []
    for part in re.split(r"[,;\s]+", text):
        if not part:
            continue
        m = re.fullmatch(r"(\d*)-(\d*)|(\d+)", part)
        if not m:
            return None
        if m.group(3):
            a = b = int(m.group(3))
        else:
            a = int(m.group(1)) if m.group(1) else 1
            b = int(m.group(2)) if m.group(2) else count
        if not (1 <= a <= count and 1 <= b <= count):
            return None
        for n in (range(a, b + 1) if a <= b else range(a, b - 1, -1)):
            if n - 1 not in out:
                out.append(n - 1)
    return out or None


def page_image(doc: pymupdf.Document, n: int, dpi: float, gray: bool = False) -> QImage:
    pix = doc[n].get_pixmap(dpi=dpi, alpha=False, colorspace=pymupdf.csGRAY if gray else pymupdf.csRGB)
    fmt = QImage.Format_Grayscale8 if gray else QImage.Format_RGB888
    return QImage(pix.samples, pix.width, pix.height, pix.stride, fmt).copy()


def placement(page: pymupdf.Rect, area: QRectF, fit: bool, units_per_pt: float) -> tuple[QRectF, bool]:
    """Where a page lands in the printable `area`, and whether it is turned a
    quarter to match the paper (a landscape page on portrait paper). `fit`:
    scaled to fill the area; otherwise at its own size (units_per_pt), centred."""
    w, h = page.width, page.height
    turn = (w > h) != (area.width() > area.height())
    if turn:
        w, h = h, w
    if fit:
        k = min(area.width() / w, area.height() / h)
    else:
        k = units_per_pt
    w, h = w * k, h * k
    return QRectF(area.x() + (area.width() - w) / 2, area.y() + (area.height() - h) / 2, w, h), turn


def paint(printer: QPrinter, doc: pymupdf.Document, pages: list[int], fit: bool = True, gray: bool = False,
          parent: QWidget | None = None, progress: bool = True) -> bool:
    """Draw pages onto a printer: each rendered at the printer's resolution
    (at most 300 dpi) and placed as `placement` says."""
    painter = QPainter()
    if not painter.begin(printer):
        if parent is not None:
            QMessageBox.critical(parent, "Print", "Could not start printing.")
        return False
    dpi = min(printer.resolution(), 300)
    box = None
    if progress and parent is not None and len(pages) > 2:
        box = QProgressDialog("Printing…", "Cancel", 0, len(pages), parent)
        box.setWindowModality(Qt.WindowModal)
        box.setMinimumDuration(400)
    try:
        for i, n in enumerate(pages):
            if box:
                box.setValue(i)
                if box.wasCanceled():
                    break
            if i:
                printer.newPage()
            img = page_image(doc, n, dpi, gray)
            area = QRectF(painter.viewport())
            target, turn = placement(doc[n].rect, area, fit, printer.resolution() / 72)
            if turn:
                img = img.transformed(QTransform().rotate(90))
            painter.save()
            painter.resetTransform()
            painter.setViewport(painter.viewport())
            painter.setWindow(painter.viewport())
            painter.setClipRect(area)
            painter.drawImage(target, img)
            painter.restore()
    finally:
        painter.end()
        if box:
            box.close()
    return True


class PaperView(QWidget):
    """The sheet of paper with one page placed on it as it will print."""

    def __init__(self, dialog: "PrintDialog"):
        super().__init__(dialog)
        self.dlg = dialog
        self.setMinimumSize(QSize(360, 440))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._cache: dict[tuple, QImage] = {}

    def _image(self, n: int, gray: bool) -> QImage:
        key = (n, gray)
        if key not in self._cache:
            if len(self._cache) > 12:
                self._cache.clear()
            self._cache[key] = page_image(self.dlg.doc, n, 110, gray)
        return self._cache[key]

    def paintEvent(self, _e):
        p = QPainter(self)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.fillRect(self.rect(), self.palette().window().color().darker(108))
        printer = self.dlg.printer
        paper = printer.paperRect(QPrinter.Unit.Point)
        printable = printer.pageRect(QPrinter.Unit.Point)
        if paper.width() <= 0 or paper.height() <= 0:
            return
        margin = 16
        k = min((self.width() - 2 * margin) / paper.width(), (self.height() - 2 * margin) / paper.height())
        sheet = QRectF((self.width() - paper.width() * k) / 2, (self.height() - paper.height() * k) / 2,
                       paper.width() * k, paper.height() * k)
        p.fillRect(sheet.translated(3, 3), QColor(0, 0, 0, 60))  # a little shadow
        p.fillRect(sheet, QColor("white"))
        area = QRectF(sheet.x() + (printable.x() - paper.x()) * k, sheet.y() + (printable.y() - paper.y()) * k,
                      printable.width() * k, printable.height() * k)
        pen = QPen(QColor(150, 150, 150))
        pen.setStyle(Qt.DotLine)
        p.setPen(pen)
        p.drawRect(area)  # the printable area (inside the printer's margins)
        pages = self.dlg.pages()
        if not pages:
            return
        n = pages[min(self.dlg.preview_index, len(pages) - 1)]
        img = self._image(n, self.dlg.gray.isChecked())
        target, turn = placement(self.dlg.doc[n].rect, area, self.dlg.fit.isChecked(), k)
        if turn:
            img = img.transformed(QTransform().rotate(90))
        p.setClipRect(area)
        p.drawImage(target, img)
        p.end()


class PrintDialog(QDialog):
    """Print settings with a live preview of the paper (like Adobe Reader's)."""

    def __init__(self, doc: pymupdf.Document, current: int, selected: list[int], parent=None,
                 printer: QPrinter | None = None, doc_name: str = ""):
        super().__init__(parent)
        self.setWindowTitle("Print")
        self.doc, self.current, self.selected = doc, current, sorted(selected)
        self.printer = printer or QPrinter(QPrinter.PrinterMode.HighResolution)
        if doc_name:
            self.printer.setDocName(doc_name)
        self.preview_index = 0
        n = doc.page_count

        # ---- settings ----
        form = QFormLayout()
        self.printer_box = QComboBox()
        names = QPrinterInfo.availablePrinterNames() if self.printer.outputFormat() == QPrinter.NativeFormat else []
        default = QPrinterInfo.defaultPrinterName()
        self.printer_box.addItems(names)
        if not names:
            self.printer_box.addItem("No printer found" if self.printer.outputFormat() == QPrinter.NativeFormat
                                     else "PDF file")
            self.printer_box.setEnabled(False)
        elif default in names:
            self.printer_box.setCurrentText(default)
        if names:
            self.printer.setPrinterName(self.printer_box.currentText())
        self.printer_box.currentTextChanged.connect(self._printer_changed)
        more = QPushButton("Properties…")
        more.setToolTip("The printer's own settings: paper tray, two-sided printing…")
        more.clicked.connect(self._properties)
        more.setEnabled(bool(names))
        row = QHBoxLayout()
        row.addWidget(self.printer_box, 1)
        row.addWidget(more)
        form.addRow("Printer:", row)

        self.copies = QSpinBox()
        self.copies.setRange(1, 999)
        form.addRow("Copies:", self.copies)

        pages_box = QVBoxLayout()
        self.page_group = QButtonGroup(self)
        self.all_btn = QRadioButton(f"All ({n} page{'s' if n != 1 else ''})")
        self.cur_btn = QRadioButton(f"Current page ({current + 1})")
        self.sel_btn = QRadioButton(f"Selected pages ({len(self.selected)})")
        self.range_btn = QRadioButton("Pages:")
        self.range_edit = QLineEdit()
        self.range_edit.setPlaceholderText("e.g. 1-3, 5")
        for i, b in enumerate((self.all_btn, self.cur_btn, self.sel_btn, self.range_btn)):
            self.page_group.addButton(b, i)
        self.all_btn.setChecked(True)
        pages_box.addWidget(self.all_btn)
        pages_box.addWidget(self.cur_btn)
        if len(self.selected) > 1:
            pages_box.addWidget(self.sel_btn)
        else:
            self.sel_btn.hide()
        rr = QHBoxLayout()
        rr.addWidget(self.range_btn)
        rr.addWidget(self.range_edit, 1)
        pages_box.addLayout(rr)
        self.range_note = QLabel("")
        self.range_note.setStyleSheet("color: #c0392b;")
        pages_box.addWidget(self.range_note)
        form.addRow("Pages:", pages_box)

        self.paper = QComboBox()
        for name, _ in PAPERS:
            self.paper.addItem(name)
        cur = self.printer.pageLayout().pageSize().id()
        match = next((name for name, pid in PAPERS if pid == cur), None)
        if match is None:
            self.paper.insertItem(0, self.printer.pageLayout().pageSize().name())
            self.paper.setCurrentIndex(0)
        else:
            self.paper.setCurrentText(match)
        self.paper.currentTextChanged.connect(self._paper_changed)
        form.addRow("Paper:", self.paper)

        self.orient = QComboBox()
        self.orient.addItems(["Portrait", "Landscape"])
        self.orient.setCurrentIndex(1 if self.printer.pageLayout().orientation() == QPageLayout.Landscape else 0)
        self.orient.setToolTip("Pages that don't match are turned to fit the paper")
        self.orient.currentIndexChanged.connect(self._orientation_changed)
        form.addRow("Orientation:", self.orient)

        size_box = QVBoxLayout()
        self.fit = QRadioButton("Fit to paper")
        self.actual = QRadioButton("Actual size")
        self.fit.setChecked(True)
        size_group = QButtonGroup(self)
        size_group.addButton(self.fit)
        size_group.addButton(self.actual)
        size_box.addWidget(self.fit)
        size_box.addWidget(self.actual)
        form.addRow("Size:", size_box)

        self.gray = QCheckBox("Print in black and white")
        form.addRow("", self.gray)

        # ---- preview ----
        self.view = PaperView(self)
        self.prev_btn = QPushButton("◀")
        self.next_btn = QPushButton("▶")
        for b in (self.prev_btn, self.next_btn):
            b.setFixedWidth(40)
        self.prev_btn.clicked.connect(lambda: self._step(-1))
        self.next_btn.clicked.connect(lambda: self._step(1))
        self.where = QLabel()
        self.where.setAlignment(Qt.AlignCenter)
        nav = QHBoxLayout()
        nav.addStretch(1)
        nav.addWidget(self.prev_btn)
        nav.addWidget(self.where)
        nav.addWidget(self.next_btn)
        nav.addStretch(1)
        right = QVBoxLayout()
        right.addWidget(self.view, 1)
        right.addLayout(nav)

        # ---- buttons ----
        self.print_btn = QPushButton("Print")
        self.print_btn.setDefault(True)
        self.print_btn.clicked.connect(self.accept)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        buttons = QHBoxLayout()
        self.summary = QLabel()
        buttons.addWidget(self.summary, 1)
        buttons.addWidget(cancel)
        buttons.addWidget(self.print_btn)

        left = QVBoxLayout()
        left.addLayout(form)
        left.addStretch(1)
        body = QHBoxLayout()
        body.addLayout(left, 0)
        body.addLayout(right, 1)
        outer = QVBoxLayout(self)
        outer.addLayout(body, 1)
        outer.addLayout(buttons)
        self.resize(980, 680)

        self.page_group.idToggled.connect(lambda *_: self._changed())
        self.range_edit.textChanged.connect(lambda: (self.range_btn.setChecked(True), self._changed()))
        for w in (self.fit, self.gray):
            w.toggled.connect(lambda *_: self._changed())
        self.copies.valueChanged.connect(lambda *_: self._changed())
        self._changed()

    # ---- state ----
    def pages(self) -> list[int]:
        """The 0-based pages to print, in order ([] when the range is invalid)."""
        b = self.page_group.checkedButton()
        if b is self.cur_btn:
            return [self.current]
        if b is self.sel_btn:
            return list(self.selected)
        if b is self.range_btn:
            return parse_pages(self.range_edit.text(), self.doc.page_count) or []
        return list(range(self.doc.page_count))

    def _changed(self):
        pages = self.pages()
        bad = self.range_btn.isChecked() and not pages
        self.range_note.setText("Use page numbers 1–%d, e.g. 1-3, 5" % self.doc.page_count
                                if bad and self.range_edit.text().strip() else "")
        self.print_btn.setEnabled(bool(pages) and self.printer_box.currentText() != "No printer found")
        self.preview_index = min(self.preview_index, max(len(pages) - 1, 0))
        self._update_nav()
        sheets = len(pages) * self.copies.value()
        self.summary.setText(f"{len(pages)} page{'s' if len(pages) != 1 else ''}"
                             + (f" × {self.copies.value()} copies = {sheets} sheets" if self.copies.value() > 1
                                else ""))
        self.view.update()

    def _update_nav(self):
        pages = self.pages()
        if pages:
            self.where.setText(f"Page {pages[self.preview_index] + 1}  ·  {self.preview_index + 1} of {len(pages)}")
        else:
            self.where.setText("No pages")
        self.prev_btn.setEnabled(self.preview_index > 0)
        self.next_btn.setEnabled(self.preview_index < len(pages) - 1)

    def _step(self, d: int):
        self.preview_index = max(0, min(self.preview_index + d, len(self.pages()) - 1))
        self._update_nav()
        self.view.update()

    def _printer_changed(self, name: str):
        size, orient = self.printer.pageLayout().pageSize(), self.printer.pageLayout().orientation()
        self.printer.setPrinterName(name)
        self.printer.setPageSize(size)
        self.printer.setPageOrientation(orient)
        self.view.update()

    def _paper_changed(self, name: str):
        pid = dict(PAPERS).get(name)
        if pid is not None:
            self.printer.setPageSize(QPageSize(pid))
        self.view.update()

    def _orientation_changed(self, i: int):
        self.printer.setPageOrientation(QPageLayout.Landscape if i else QPageLayout.Portrait)
        self.view.update()

    def _properties(self):
        """The system print dialog, for the printer's own settings."""
        dlg = QPrintDialog(self.printer, self)
        dlg.setWindowTitle("Printer properties")
        dlg.setOption(QPrintDialog.PrintDialogOption.PrintPageRange, False)
        if dlg.exec() == QDialog.Accepted:
            self.copies.setValue(max(self.printer.copyCount(), 1))
            self.orient.setCurrentIndex(1 if self.printer.pageLayout().orientation() == QPageLayout.Landscape
                                        else 0)
            self.view.update()

    def print_now(self, parent: QWidget | None = None) -> int:
        """Print with the chosen settings; returns how many pages were sent."""
        pages = self.pages()
        if not pages:
            return 0
        copies = self.copies.value()
        self.printer.setCopyCount(copies)
        sent = pages
        if copies > 1 and (self.printer.copyCount() != copies or not self.printer.supportsMultipleCopies()):
            self.printer.setCopyCount(1)
            sent = pages * copies  # the printer can't make copies itself: send each set (collated)
        ok = paint(self.printer, self.doc, sent, fit=self.fit.isChecked(), gray=self.gray.isChecked(),
                   parent=parent)
        return len(pages) if ok else 0
