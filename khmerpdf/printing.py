"""Printing with a preview: one dialog with the settings on the left and the
sheet of paper on the right, showing each sheet exactly as it will print.

Layouts (see imposition.py): one page per sheet (fit, actual size, shrink
large pages, or a custom scale), several pages per sheet, the same page
repeated to cut apart, booklets, and large pages split over several sheets.
Both sides: by the printer, or by hand (fronts, flip the stack, backs).
The settings are remembered for each printer."""
from __future__ import annotations

import re

import pymupdf
from PySide6.QtCore import QLineF, QRectF, QSettings, QSize, Qt
from PySide6.QtGui import QColor, QImage, QPageLayout, QPageSize, QPainter, QPen, QTransform
from PySide6.QtPrintSupport import QPrintDialog, QPrinter, QPrinterInfo
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFormLayout,
                               QFrame, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QProgressDialog, QPushButton,
                               QRadioButton, QScrollArea, QSizePolicy, QSpinBox, QVBoxLayout, QWidget)

from . import imposition as IM
from .imposition import Settings, Side

LAYOUTS = [("single", "One page per sheet"), ("nup", "Several pages per sheet"),
           ("repeat", "Same page repeated (to cut apart)"), ("booklet", "Booklet (fold and staple)"),
           ("poster", "Split large pages onto several sheets")]
DUPLEX = [("none", "One side only"), ("long", "Both sides — flip on long edge"),
          ("short", "Both sides — flip on short edge"), ("manual", "Both sides — by hand (flip the stack)")]
_QT_DUPLEX = {"none": QPrinter.DuplexMode.DuplexNone, "long": QPrinter.DuplexMode.DuplexLongSide,
              "short": QPrinter.DuplexMode.DuplexShortSide}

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


def piece_image(doc: pymupdf.Document, piece: IM.Piece, px_per_pt: float, gray: bool = False) -> QImage:
    """The picture of one piece, with about `px_per_pt` pixels per point of the paper."""
    page = doc[piece.page]
    clip = pymupdf.Rect(piece.clip) if piece.clip else page.rect
    w, h = piece.rect[2], piece.rect[3]
    zoom = max(w, h) * px_per_pt / max(clip.width, clip.height)
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip if piece.clip else None, alpha=False,
                          colorspace=pymupdf.csGRAY if gray else pymupdf.csRGB)
    img = QImage(pix.samples, pix.width, pix.height, pix.stride,
                 QImage.Format_Grayscale8 if gray else QImage.Format_RGB888).copy()
    return img.transformed(QTransform().rotate(90)) if piece.turn else img


def draw_side(painter: QPainter, side: Side, doc: pymupdf.Document, area: QRectF, k: float, gray: bool,
              max_dpi: float = 300, image=None):
    """Draw a side into `area` (the printable area, in the painter's units; k units per point)."""
    px_per_pt = k * min(1.0, max_dpi / (k * 72))
    painter.save()
    painter.setClipRect(area)
    for pc in side.pieces:
        if pc.page is None:
            continue
        x, y, w, h = pc.rect
        target = QRectF(area.x() + x * k, area.y() + y * k, w * k, h * k)
        img = image(pc) if image else piece_image(doc, pc, px_per_pt, gray)
        painter.drawImage(target, img)
        if pc.border:
            painter.setPen(QPen(QColor(120, 120, 120), max(0.5 * k, 1)))
            painter.drawRect(target)

    def line(seg):
        x0, y0, x1, y1 = seg
        return QLineF(area.x() + x0 * k, area.y() + y0 * k, area.x() + x1 * k, area.y() + y1 * k)
    if side.cuts:
        pen = QPen(QColor(150, 150, 150), max(0.5 * k, 1))
        pen.setStyle(Qt.DashLine)
        painter.setPen(pen)
        for seg in side.cuts:
            painter.drawLine(line(seg))
    if side.joins:
        painter.setPen(QPen(QColor(0, 0, 0), max(0.6 * k, 1)))
        for seg in side.joins:
            painter.drawLine(line(seg))
    painter.restore()


def paint_sides(printer: QPrinter, doc: pymupdf.Document, sides: list[Side], gray: bool = False,
                parent: QWidget | None = None, progress: bool = True) -> bool:
    """Print these sides, one after the other, at the printer's resolution (at most 300 dpi)."""
    painter = QPainter()
    if not painter.begin(printer):
        if parent is not None:
            QMessageBox.critical(parent, "Print", "Could not start printing.")
        return False
    box = None
    if progress and parent is not None and len(sides) > 2:
        box = QProgressDialog("Printing…", "Cancel", 0, len(sides), parent)
        box.setWindowModality(Qt.WindowModal)
        box.setMinimumDuration(400)
    try:
        for i, side in enumerate(sides):
            if box:
                box.setValue(i)
                if box.wasCanceled():
                    break
            if i:
                printer.newPage()
            painter.resetTransform()
            draw_side(painter, side, doc, QRectF(painter.viewport()), printer.resolution() / 72, gray)
    finally:
        painter.end()
        if box:
            box.close()
    return True


class PaperView(QWidget):
    """The sheet of paper with what will print on it."""

    def __init__(self, dialog: "PrintDialog"):
        super().__init__(dialog)
        self.dlg = dialog
        self.setMinimumSize(QSize(360, 440))
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self._cache: dict[tuple, QImage] = {}

    def _image(self, pc: IM.Piece, px_per_pt: float, gray: bool) -> QImage:
        key = (pc.page, pc.clip, pc.turn, round(max(pc.rect[2], pc.rect[3]) * px_per_pt), gray)
        if key not in self._cache:
            if len(self._cache) > 40:
                self._cache.clear()
            self._cache[key] = piece_image(self.dlg.doc, pc, px_per_pt, gray)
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
        sides = self.dlg.sides()
        if sides:
            side = sides[min(self.dlg.preview_index, len(sides) - 1)]
            gray = self.dlg.gray.isChecked()
            ppt = k * self.devicePixelRatioF()
            draw_side(p, side, self.dlg.doc, area, k, gray, image=lambda pc: self._image(pc, ppt, gray))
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
        self._sides: list[Side] | None = None
        self._restoring = False
        n = doc.page_count

        # ---- settings ----
        form = QFormLayout()
        self.printer_box = QComboBox()
        to_file = bool(self.printer.outputFileName())  # printing into a PDF file (tests, "Save as PDF")
        names = [] if to_file else QPrinterInfo.availablePrinterNames()
        # with no default printer Qt starts in PDF mode: the printers are still there to pick
        default = QPrinterInfo.defaultPrinterName()
        last = QSettings("KhmerPDF", "KhmerPDF Editor").value("print/last_printer", "")
        self.printer_box.addItems(names)
        if not names:
            self.printer_box.addItem("PDF file" if to_file else "No printer found")
            self.printer_box.setEnabled(False)
        elif last in names:
            self.printer_box.setCurrentText(last)  # the one used last time
        elif default in names:
            self.printer_box.setCurrentText(default)
        if names:
            self.printer.setOutputFormat(QPrinter.NativeFormat)
            self.printer.setPrinterName(self.printer_box.currentText())
        more = QPushButton("Properties…")
        more.setToolTip("The printer's own settings: paper tray, stapling, quality…")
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
        wr = QHBoxLayout()
        self.which = QComboBox()
        self.which.addItems(["Every page", "Only odd pages (1, 3, 5…)", "Only even pages (2, 4, 6…)"])
        self.reverse = QCheckBox("Reverse order")
        wr.addWidget(self.which)
        wr.addWidget(self.reverse)
        wr.addStretch(1)
        pages_box.addLayout(wr)
        form.addRow("Pages:", pages_box)

        # layout, and its own options
        self.layout_box = QComboBox()
        for key, label in LAYOUTS:
            self.layout_box.addItem(label, key)
        form.addRow("Layout:", self.layout_box)
        opts = QHBoxLayout()
        self.count_label = QLabel("Per sheet:")
        self.count = QComboBox()
        self.order = QComboBox()
        self.order.addItem("Across, then down", "across")
        self.order.addItem("Down, then across", "down")
        self.border = QCheckBox("Border")
        self.cut_lines = QCheckBox("Cut lines")
        self.cut_lines.setChecked(True)
        self.overlap = QDoubleSpinBox()
        self.overlap.setRange(0, 30)
        self.overlap.setDecimals(0)
        self.overlap.setValue(5)
        self.overlap.setSuffix(" mm overlap")
        self.overlap.setToolTip("Printed on both neighbouring sheets, so nothing is lost at the printer's edge; "
                                "the black marks show where the next sheet's edge goes")
        for w in (self.count_label, self.count, self.order, self.border, self.cut_lines, self.overlap):
            opts.addWidget(w)
        opts.addStretch(1)
        self.opts_row = QWidget()
        self.opts_row.setLayout(opts)
        opts.setContentsMargins(0, 0, 0, 0)
        form.addRow("", self.opts_row)
        self.layout_note = QLabel()
        self.layout_note.setWordWrap(True)
        self.layout_note.setStyleSheet("color: palette(placeholder-text);")
        form.addRow("", self.layout_note)

        size_box = QVBoxLayout()
        self.size_group = QButtonGroup(self)
        self.fit = QRadioButton("Fit to paper")
        self.actual = QRadioButton("Actual size")
        self.shrink = QRadioButton("Shrink only pages that are too big")
        self.custom = QRadioButton("Scale:")
        self.scale = QSpinBox()
        self.scale.setRange(10, 400)
        self.scale.setValue(100)
        self.scale.setSuffix(" %")
        self.fit.setChecked(True)
        for b in (self.fit, self.actual, self.shrink, self.custom):
            self.size_group.addButton(b)
        size_box.addWidget(self.fit)
        size_box.addWidget(self.actual)
        size_box.addWidget(self.shrink)
        sc = QHBoxLayout()
        sc.addWidget(self.custom)
        sc.addWidget(self.scale)
        sc.addStretch(1)
        size_box.addLayout(sc)
        self.size_widget = QWidget()
        self.size_widget.setLayout(size_box)
        size_box.setContentsMargins(0, 0, 0, 0)
        form.addRow("Size:", self.size_widget)
        self.size_label = form.labelForField(self.size_widget)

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
        form.addRow("Paper:", self.paper)

        self.orient = QComboBox()
        self.orient.addItems(["Portrait", "Landscape"])
        self.orient.setCurrentIndex(1 if self.printer.pageLayout().orientation() == QPageLayout.Landscape else 0)
        self.orient.setToolTip("Pages that don't match are turned to fit the paper")
        form.addRow("Orientation:", self.orient)

        self.duplex = QComboBox()
        for key, label in DUPLEX:
            self.duplex.addItem(label, key)
        self.reverse_backs = QCheckBox("Print the backs in reverse order")
        self.reverse_backs.setToolTip("For printers that give the sheets back the other way round: try one "
                                      "two-page test first")
        dx = QVBoxLayout()
        dx.addWidget(self.duplex)
        dx.addWidget(self.reverse_backs)
        form.addRow("Sides:", dx)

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

        left_w = QWidget()
        left = QVBoxLayout(left_w)
        left.addLayout(form)
        left.addStretch(1)
        scroll = QScrollArea()
        scroll.setWidget(left_w)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(left_w.sizeHint().width() + 24)
        body = QHBoxLayout()
        body.addWidget(scroll, 0)
        body.addLayout(right, 1)
        outer = QVBoxLayout(self)
        outer.addLayout(body, 1)
        outer.addLayout(buttons)
        self.resize(1100, 720)

        self._fill_counts()
        self._restore()
        self.printer_box.currentTextChanged.connect(self._printer_changed)
        self.paper.currentTextChanged.connect(self._paper_changed)
        self.orient.currentIndexChanged.connect(self._orientation_changed)
        self.layout_box.currentIndexChanged.connect(self._layout_changed)
        self.count.currentIndexChanged.connect(self._count_changed)
        self.page_group.idToggled.connect(lambda *_: self._changed())
        self.range_edit.textChanged.connect(lambda: (self.range_btn.setChecked(True), self._changed()))
        for w in (self.gray, self.border, self.cut_lines, self.reverse, self.reverse_backs):
            w.toggled.connect(lambda *_: self._changed())
        self.size_group.buttonToggled.connect(lambda *_: self._changed())
        for w in (self.which, self.order, self.duplex):
            w.currentIndexChanged.connect(lambda *_: self._changed())
        for w in (self.scale, self.copies, self.overlap):
            w.valueChanged.connect(lambda *_: self._changed())
        self.scale.valueChanged.connect(lambda *_: self.custom.setChecked(True))
        self._show_options()
        self._changed()

    # ---- state ----
    def pages(self) -> list[int]:
        """The 0-based pages picked (before odd/even and reverse), in order ([] when the range is invalid)."""
        b = self.page_group.checkedButton()
        if b is self.cur_btn:
            return [self.current]
        if b is self.sel_btn:
            return list(self.selected)
        if b is self.range_btn:
            return parse_pages(self.range_edit.text(), self.doc.page_count) or []
        return list(range(self.doc.page_count))

    def settings(self) -> Settings:
        size = "fit"
        for key, b in (("actual", self.actual), ("shrink", self.shrink), ("custom", self.custom)):
            if b.isChecked():
                size = key
        return Settings(layout=self.layout_box.currentData(), count=int(self.count.currentData() or 2),
                        order=self.order.currentData(), border=self.border.isChecked(),
                        cut_lines=self.cut_lines.isChecked(), size=size, scale=self.scale.value(),
                        overlap_mm=self.overlap.value(), which=("all", "odd", "even")[self.which.currentIndex()],
                        reverse=self.reverse.isChecked())

    def printed_pages(self) -> list[int]:
        s = self.settings()
        return self.pages() if s.layout == "booklet" else IM.choose_pages(self.pages(), s.which, s.reverse)

    def sides(self) -> list[Side]:
        """What prints on each side of paper, in order (cached until a setting changes)."""
        if self._sides is None:
            area = self.printer.pageRect(QPrinter.Unit.Point)
            pages = self.pages()
            sizes = {p: (self.doc[p].rect.width, self.doc[p].rect.height) for p in pages}
            self._sides = IM.sides(sizes, pages, self.settings(), area.width(), area.height()) if pages else []
            if self.duplex_mode() != "none" and len(self._sides) % 2:
                self._sides.append(Side())  # the last sheet's back is blank
        return self._sides

    def duplex_mode(self) -> str:
        return self.duplex.currentData()

    def _changed(self):
        self._sides = None
        pages = self.pages()
        bad = self.range_btn.isChecked() and not pages
        self.range_note.setText("Use page numbers 1–%d, e.g. 1-3, 5" % self.doc.page_count
                                if bad and self.range_edit.text().strip() else "")
        self.range_note.setVisible(bool(self.range_note.text()))
        sides = self.sides()
        self.print_btn.setEnabled(bool(sides) and self.printer_box.currentText() != "No printer found")
        self.preview_index = min(self.preview_index, max(len(sides) - 1, 0))
        self._update_nav()
        two = self.duplex_mode() != "none"
        sheets = (len(sides) + 1) // 2 if two else len(sides)
        copies = self.copies.value()
        n = len(self.printed_pages())
        text = f"{n} page{'s' if n != 1 else ''} on {sheets} sheet{'s' if sheets != 1 else ''}"
        if copies > 1:
            text += f" × {copies} copies = {sheets * copies} sheets"
        self.summary.setText(text)
        self.reverse_backs.setVisible(self.duplex_mode() == "manual")
        self.view.update()

    def _update_nav(self):
        sides = self.sides()
        if sides:
            i = self.preview_index
            side = sides[i]
            if self.duplex_mode() != "none":
                where = f"Sheet {i // 2 + 1} of {(len(sides) + 1) // 2}, {'front' if i % 2 == 0 else 'back'}"
            else:
                where = f"Sheet {i + 1} of {len(sides)}"
            pages = sorted(set(side.pages()))
            what = ("page " + ", ".join(str(p + 1) for p in pages)) if pages else "blank"
            self.where.setText(f"{where}  ·  {what}")
        else:
            self.where.setText("Nothing to print")
        self.prev_btn.setEnabled(self.preview_index > 0)
        self.next_btn.setEnabled(self.preview_index < len(sides) - 1)

    def _step(self, d: int):
        self.preview_index = max(0, min(self.preview_index + d, len(self.sides()) - 1))
        self._update_nav()
        self.view.update()

    # ---- layout options ----
    def _fill_counts(self):
        lay = self.layout_box.currentData()
        keep = self.count.currentData()
        self.count.blockSignals(True)
        self.count.clear()
        if lay == "poster":
            for c in (2, 4, 6, 8, 9):
                self.count.addItem(f"{c} sheets", c)
        else:
            for c in IM.COUNTS:
                self.count.addItem(f"{c} {'copies' if lay == 'repeat' else 'pages'}", c)
        i = self.count.findData(keep)
        self.count.setCurrentIndex(max(i, 0))
        self.count.blockSignals(False)

    def _show_options(self):
        lay = self.layout_box.currentData()
        self.count_label.setText("Per page:" if lay == "poster" else "Per sheet:")
        for w in (self.count_label, self.count):
            w.setVisible(lay in ("nup", "repeat", "poster"))
        self.order.setVisible(lay == "nup")
        self.border.setVisible(lay == "nup")
        self.cut_lines.setVisible(lay == "repeat")
        self.overlap.setVisible(lay == "poster")
        self.opts_row.setVisible(lay in ("nup", "repeat", "poster"))
        single = lay == "single"
        self.size_widget.setVisible(single)
        if self.size_label:
            self.size_label.setVisible(single)
        booklet = lay == "booklet"
        self.which.setEnabled(not booklet)
        self.reverse.setEnabled(not booklet)
        self.orient.setEnabled(not booklet)
        self.layout_note.setText({
            "nup": "Different pages side by side on each sheet, to save paper.",
            "repeat": "Each page printed several times on its own sheet — cut along the dashed lines.",
            "booklet": "Print on both sides, fold the stack in half and staple in the middle: an A4 sheet "
                       "makes an A5 booklet, and the pages read in order.",
            "poster": "Each page spread over several sheets at near its own size (an A3 page on two A4 sheets). "
                      "Join them along the black marks.",
        }.get(lay, ""))
        self.layout_note.setVisible(bool(self.layout_note.text()))

    def _first_size(self) -> tuple[float, float]:
        pages = self.pages() or [self.current]
        r = self.doc[pages[0]].rect
        return r.width, r.height

    def _suit_orientation(self):
        """Turn the paper the way the chosen layout prints biggest."""
        lay = self.layout_box.currentData()
        paper = self.printer.pageLayout().pageSize().size(QPageSize.Unit.Point)
        W, H = min(paper.width(), paper.height()), max(paper.width(), paper.height())
        pw, ph = self._first_size()
        if lay == "booklet":
            land = True
        elif lay in ("nup", "repeat"):
            land = IM.best_landscape(self.settings().count, W, H, pw, ph)
        elif lay == "poster":
            land = IM.poster_landscape(self.settings().count, pw, ph, self.overlap.value() * IM.MM, W, H)
        else:
            land = pw > ph
        self.orient.setCurrentIndex(1 if land else 0)

    def _layout_changed(self):
        self._fill_counts()
        self._show_options()
        if not self._restoring:
            self._suit_orientation()
            if self.layout_box.currentData() == "booklet" and self.duplex_mode() == "none":
                self.duplex.setCurrentIndex(self.duplex.findData("short" if self._can_duplex() else "manual"))
        self._changed()

    def _count_changed(self):
        if not self._restoring:
            self._suit_orientation()
        self._changed()

    def _can_duplex(self) -> bool:
        info = QPrinterInfo(self.printer)
        if info.isNull():
            return True
        return any(m != QPrinter.DuplexMode.DuplexNone for m in info.supportedDuplexModes())

    # ---- printer and paper ----
    def _printer_changed(self, name: str):
        size, orient = self.printer.pageLayout().pageSize(), self.printer.pageLayout().orientation()
        self.printer.setPrinterName(name)
        self.printer.setPageSize(size)
        self.printer.setPageOrientation(orient)
        self._restore()
        self._changed()

    def _paper_changed(self, name: str):
        pid = dict(PAPERS).get(name)
        if pid is not None:
            self.printer.setPageSize(QPageSize(pid))
        self._changed()

    def _orientation_changed(self, i: int):
        self.printer.setPageOrientation(QPageLayout.Landscape if i else QPageLayout.Portrait)
        self._changed()

    def _properties(self):
        """The system print dialog, for the printer's own settings."""
        dlg = QPrintDialog(self.printer, self)
        dlg.setWindowTitle("Printer properties")
        dlg.setOption(QPrintDialog.PrintDialogOption.PrintPageRange, False)
        if dlg.exec() == QDialog.Accepted:
            self.copies.setValue(max(self.printer.copyCount(), 1))
            self.orient.setCurrentIndex(1 if self.printer.pageLayout().orientation() == QPageLayout.Landscape
                                        else 0)
            self._changed()

    # ---- remembered per printer ----
    def _key(self) -> str:
        return "print/" + (self.printer_box.currentText() or "default").replace("/", "_")

    def _store(self):
        st = QSettings("KhmerPDF", "KhmerPDF Editor")
        s = self.settings()
        st.beginGroup(self._key())
        for k, v in (("layout", s.layout), ("count", s.count), ("order", s.order), ("border", s.border),
                     ("cut_lines", s.cut_lines), ("size", s.size), ("scale", s.scale),
                     ("overlap", s.overlap_mm), ("duplex", self.duplex_mode()),
                     ("reverse_backs", self.reverse_backs.isChecked()), ("gray", self.gray.isChecked()),
                     ("paper", self.paper.currentText()), ("landscape", self.orient.currentIndex() == 1)):
            st.setValue(k, v)
        st.endGroup()

    def _restore(self):
        st = QSettings("KhmerPDF", "KhmerPDF Editor")
        st.beginGroup(self._key())
        if not st.contains("layout"):
            st.endGroup()
            return
        self._restoring = True
        try:
            def get(k, default, kind=str):
                return st.value(k, default, type=kind)
            self.layout_box.setCurrentIndex(max(self.layout_box.findData(get("layout", "single")), 0))
            self._fill_counts()
            self.count.setCurrentIndex(max(self.count.findData(get("count", 2, int)), 0))
            self.order.setCurrentIndex(max(self.order.findData(get("order", "across")), 0))
            self.border.setChecked(get("border", False, bool))
            self.cut_lines.setChecked(get("cut_lines", True, bool))
            {"actual": self.actual, "shrink": self.shrink, "custom": self.custom}.get(
                get("size", "fit"), self.fit).setChecked(True)
            self.scale.blockSignals(True)
            self.scale.setValue(get("scale", 100, int))
            self.scale.blockSignals(False)
            self.overlap.setValue(get("overlap", 5.0, float))
            self.duplex.setCurrentIndex(max(self.duplex.findData(get("duplex", "none")), 0))
            self.reverse_backs.setChecked(get("reverse_backs", False, bool))
            self.gray.setChecked(get("gray", False, bool))
            if self.paper.findText(get("paper", "")) >= 0:
                self.paper.setCurrentText(get("paper", ""))
                self._paper_changed(self.paper.currentText())
            self.orient.setCurrentIndex(1 if get("landscape", False, bool) else 0)
            self.printer.setPageOrientation(QPageLayout.Landscape if self.orient.currentIndex()
                                            else QPageLayout.Portrait)
        finally:
            self._restoring = False
            st.endGroup()
        self._show_options()

    # ---- printing ----
    def ask_flip(self, parent: QWidget | None, fronts: int) -> bool:
        """Manual both sides: between the fronts and the backs."""
        r = QMessageBox.question(
            parent or self, "Print the other side",
            f"The fronts are printing ({fronts} sheet{'s' if fronts != 1 else ''}).\n\n"
            "When they are done, take the printed stack and put it back in the paper tray to print on the "
            "other side (on most printers: printed side up, the top of the pages going in first). "
            "Then press OK to print the backs.",
            QMessageBox.Ok | QMessageBox.Cancel)
        return r == QMessageBox.Ok

    def print_now(self, parent: QWidget | None = None) -> int:
        """Print with the chosen settings; returns how many pages were printed."""
        sides = self.sides()
        if not sides:
            return 0
        self._store()
        if self.printer_box.isEnabled():
            QSettings("KhmerPDF", "KhmerPDF Editor").setValue("print/last_printer", self.printer_box.currentText())
        mode = self.duplex_mode()
        copies = self.copies.value()
        gray = self.gray.isChecked()
        self.printer.setDuplex(_QT_DUPLEX.get(mode, QPrinter.DuplexMode.DuplexNone))
        self.printer.setCopyCount(copies)
        self.printer.setCollateCopies(True)
        job = sides
        if copies > 1 and (mode == "manual" or self.printer.copyCount() != copies
                           or not self.printer.supportsMultipleCopies()):
            self.printer.setCopyCount(1)
            job = sides * copies  # the app sends each set (collated); each starts on a new sheet
        if mode == "manual":
            fronts, backs = job[0::2], job[1::2]
            if self.reverse_backs.isChecked():
                backs = backs[::-1]
            if not paint_sides(self.printer, self.doc, fronts, gray, parent):
                return 0
            if not self.ask_flip(parent, len(fronts)):
                return 0
            ok = paint_sides(self.printer, self.doc, backs, gray, parent)
        else:
            ok = paint_sides(self.printer, self.doc, job, gray, parent)
        return len(self.printed_pages()) if ok else 0
