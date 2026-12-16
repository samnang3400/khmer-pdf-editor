"""Pages → Page Numbers…, Watermark…, Split into Files…: the dialogs.
Page numbers and watermarks change the open document as one undo step;
splitting saves new files and leaves it as it is."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from PySide6.QtCore import QSettings, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton,
                               QRadioButton, QSlider, QSpinBox, QVBoxLayout, QWidget)
from PySide6.QtCore import Qt

from . import pages as P
from . import stamps as ST

APP_NAME = "KhmerPDF Editor"


def write_file(path: str, data: bytes):
    """Write the file whole or not at all (a half-written file is worse than none)."""
    fd, tmp = tempfile.mkstemp(suffix=Path(path).suffix, dir=str(Path(path).parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def doc_stem(win) -> tuple[Path, str]:
    """(folder, name) to suggest for new files made from the open document."""
    if win.path:
        return Path(win.path).parent, Path(win.path).stem
    return Path.home(), Path(win.untitled or "document").stem


def done(win, text: str, path: str, folder: bool = False):
    """Say it's saved, with a button to open the file (or its folder)."""
    win.statusBar().showMessage(text.split("\n")[0], 8000)
    box = QMessageBox(QMessageBox.Information, APP_NAME, text, QMessageBox.Close, win)
    opener = box.addButton("Open Folder" if folder else "Open", QMessageBox.AcceptRole)
    box.exec()
    if box.clickedButton() is opener:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent if folder else path)))


class PagesChoice(QWidget):
    """All pages / from page N on / pages: [1-3, 5]."""

    def __init__(self, count: int, parent=None):
        super().__init__(parent)
        self.count = count
        self.all_btn = QRadioButton(f"All pages ({count})")
        self.range_btn = QRadioButton("Pages:")
        self.range_box = QLineEdit(placeholderText="e.g. 2-10")
        self.range_box.textEdited.connect(lambda: self.range_btn.setChecked(True))
        g = QButtonGroup(self)
        g.addButton(self.all_btn)
        g.addButton(self.range_btn)
        self.all_btn.setChecked(True)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(self.all_btn)
        row = QHBoxLayout()
        row.addWidget(self.range_btn)
        row.addWidget(self.range_box)
        lay.addLayout(row)

    def pages(self) -> list[int]:
        if self.all_btn.isChecked():
            return list(range(self.count))
        return P.parse_ranges(self.range_box.text(), self.count)


def _buttons(dlg: QDialog, ok: str) -> QDialogButtonBox:
    b = QDialogButtonBox(QDialogButtonBox.Cancel)
    b.addButton(ok, QDialogButtonBox.AcceptRole)
    b.accepted.connect(dlg.accept)
    b.rejected.connect(dlg.reject)
    return b


class PageNumbersDialog(QDialog):
    STYLES = [("១ ២ ៣ (Khmer numerals)", "khmer"), ("1 2 3", "arabic"), ("ទំព័រ ១ នៃ ១០", "khmer_of"),
              ("Page 1 of 10", "page_of"), ("- 1 -", "dash")]
    PLACES = [("Bottom, centre", "bottom-center"), ("Bottom, right", "bottom-right"), ("Bottom, left", "bottom-left"),
              ("Top, centre", "top-center"), ("Top, right", "top-right"), ("Top, left", "top-left")]

    def __init__(self, parent, count: int):
        super().__init__(parent)
        self.setWindowTitle("Page Numbers")
        s = QSettings()
        self.style = QComboBox()
        for t, k in self.STYLES:
            self.style.addItem(t, k)
        self.style.setCurrentIndex(max(self.style.findData(s.value("numbers/style", "khmer")), 0))
        self.place = QComboBox()
        for t, k in self.PLACES:
            self.place.addItem(t, k)
        self.place.setCurrentIndex(max(self.place.findData(s.value("numbers/place", "bottom-center")), 0))
        self.start = QSpinBox(minimum=0, maximum=9999, value=1)
        self.size = QDoubleSpinBox(minimum=6, maximum=48, value=float(s.value("numbers/size", 11)), suffix=" pt")
        self.which = PagesChoice(count)
        form = QFormLayout(self)
        form.addRow("Style:", self.style)
        form.addRow("Where:", self.place)
        form.addRow("First number:", self.start)
        form.addRow("Size:", self.size)
        form.addRow("Pages:", self.which)
        note = QLabel("The numbers are added as text: you can edit or delete them like other text, "
                      "and Ctrl+Z takes them all off again.")
        note.setWordWrap(True)
        form.addRow(note)
        form.addRow(_buttons(self, "Add Numbers"))

    def accept(self):
        try:
            self.which.pages()
        except ValueError as exc:
            QMessageBox.information(self, APP_NAME, str(exc))
            return
        s = QSettings()
        s.setValue("numbers/style", self.style.currentData())
        s.setValue("numbers/place", self.place.currentData())
        s.setValue("numbers/size", self.size.value())
        super().accept()


def page_numbers(win):
    if not win.doc:
        return
    dlg = PageNumbersDialog(win, win.doc.page_count)
    if dlg.exec() != QDialog.Accepted:
        return
    pages = dlg.which.pages()
    win._page_op(lambda d: ST.add_page_numbers(d, pages, dlg.style.currentData(), dlg.place.currentData(),
                                               dlg.start.value(), dlg.size.value()),
                 f"Numbered {len(pages)} page(s)")


class WatermarkDialog(QDialog):
    COLORS = [("Grey", (0.55, 0.55, 0.55)), ("Red", (0.85, 0.1, 0.1)), ("Blue", (0.1, 0.3, 0.8)),
              ("Black", (0, 0, 0))]

    def __init__(self, parent, count: int):
        super().__init__(parent)
        self.setWindowTitle("Watermark")
        s = QSettings()
        self.text_btn = QRadioButton("Text:")
        self.text_box = QLineEdit(s.value("watermark/text", "សម្ងាត់"))
        self.text_box.textEdited.connect(lambda: self.text_btn.setChecked(True))
        self.pic_btn = QRadioButton("Picture (a logo):")
        self.pic_path = QLineEdit(placeholderText="Choose a picture…", readOnly=True)
        browse = QPushButton("Choose…")
        browse.clicked.connect(self._browse)
        g = QButtonGroup(self)
        g.addButton(self.text_btn)
        g.addButton(self.pic_btn)
        self.text_btn.setChecked(True)
        prow = QHBoxLayout()
        prow.addWidget(self.pic_path)
        prow.addWidget(browse)
        self.size = QSpinBox(minimum=10, maximum=300, value=int(s.value("watermark/size", 72)), suffix=" pt")
        self.color = QComboBox()
        for t, c in self.COLORS:
            self.color.addItem(t, c)
        self.color.setCurrentIndex(int(s.value("watermark/color", 0)))
        self.opacity = QSlider(Qt.Horizontal, minimum=5, maximum=100, value=int(s.value("watermark/opacity", 25)))
        self.angle = QComboBox()
        self.angle.addItem("Across the page (diagonal)", 45)
        self.angle.addItem("Straight", 0)
        self.angle.setCurrentIndex(int(s.value("watermark/angle", 0)))
        self.behind = QCheckBox("Behind the page's text and pictures")
        self.which = PagesChoice(count)
        form = QFormLayout(self)
        form.addRow(self.text_btn, self.text_box)
        form.addRow(self.pic_btn, prow)
        form.addRow("Text size:", self.size)
        form.addRow("Colour:", self.color)
        form.addRow("Strength:", self.opacity)
        form.addRow("Direction:", self.angle)
        form.addRow("", self.behind)
        form.addRow("Pages:", self.which)
        note = QLabel("Ctrl+Z takes the watermark off again (until you save).")
        note.setWordWrap(True)
        form.addRow(note)
        form.addRow(_buttons(self, "Add Watermark"))

    def _browse(self):
        path, _ = QFileDialog.getOpenFileName(self, "Choose a picture", "", "Pictures (*.png *.jpg *.jpeg *.bmp *.gif)")
        if path:
            self.pic_path.setText(path)
            self.pic_btn.setChecked(True)

    def accept(self):
        if self.text_btn.isChecked() and not self.text_box.text().strip():
            QMessageBox.information(self, APP_NAME, "Type the watermark's text.")
            return
        if self.pic_btn.isChecked() and not os.path.isfile(self.pic_path.text()):
            QMessageBox.information(self, APP_NAME, "Choose the picture.")
            return
        try:
            self.which.pages()
        except ValueError as exc:
            QMessageBox.information(self, APP_NAME, str(exc))
            return
        s = QSettings()
        if self.text_btn.isChecked():
            s.setValue("watermark/text", self.text_box.text())
        s.setValue("watermark/size", self.size.value())
        s.setValue("watermark/color", self.color.currentIndex())
        s.setValue("watermark/opacity", self.opacity.value())
        s.setValue("watermark/angle", self.angle.currentIndex())
        super().accept()

    def source(self):
        opacity = self.opacity.value() / 100
        if self.pic_btn.isChecked():
            return ST.watermark_source(image=Path(self.pic_path.text()).read_bytes(), opacity=opacity)
        return ST.watermark_source(self.text_box.text().strip(), size=self.size.value(),
                                   color=self.color.currentData(), opacity=opacity)


def watermark(win):
    if not win.doc:
        return
    dlg = WatermarkDialog(win, win.doc.page_count)
    if dlg.exec() != QDialog.Accepted:
        return
    pages = dlg.which.pages()
    picture = dlg.pic_btn.isChecked()
    # a picture keeps its size up to half the page; text keeps its size up to 90% of the page
    win._page_op(lambda d: ST.add_watermark(d, pages, dlg.source(), angle=dlg.angle.currentData(),
                                            behind=dlg.behind.isChecked(), fill=0.5 if picture else 0.9),
                 f"Watermark added to {len(pages)} page(s)")


# ---- split ---------------------------------------------------------------------------
def split_groups(how: str, count: int, every: int = 1, ranges: str = "") -> list[list[int]]:
    """The pages of each new file: every N pages, or each range ('1-3, 4-8, 9-')."""
    if how == "every":
        return [list(range(i, min(i + every, count))) for i in range(0, count, every)]
    groups = []
    for part in [p for p in ranges.replace(";", ",").split(",") if p.strip()]:
        groups.append(P.parse_ranges(part, count))
    if not groups:
        raise ValueError("No pages given")
    return groups


class SplitDialog(QDialog):
    def __init__(self, parent, count: int):
        super().__init__(parent)
        self.setWindowTitle("Split into Files")
        self.count = count
        self.every_btn = QRadioButton("Every")
        self.every = QSpinBox(minimum=1, maximum=max(count, 1), value=1, suffix=" page(s)")
        self.every.valueChanged.connect(lambda: self.every_btn.setChecked(True))
        self.ranges_btn = QRadioButton("By ranges:")
        self.ranges = QLineEdit(placeholderText="e.g. 1-3, 4-8, 9-   (one file each)")
        self.ranges.textEdited.connect(lambda: self.ranges_btn.setChecked(True))
        g = QButtonGroup(self)
        g.addButton(self.every_btn)
        g.addButton(self.ranges_btn)
        self.every_btn.setChecked(True)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"Save this document's {count} pages as several PDF files:"))
        r1 = QHBoxLayout()
        r1.addWidget(self.every_btn)
        r1.addWidget(self.every)
        r1.addStretch()
        lay.addLayout(r1)
        r2 = QHBoxLayout()
        r2.addWidget(self.ranges_btn)
        r2.addWidget(self.ranges)
        lay.addLayout(r2)
        note = QLabel("The files are saved next to each other, named after the pages they hold. "
                      "This document isn't changed.")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addWidget(_buttons(self, "Split"))

    def groups(self) -> list[list[int]]:
        if self.every_btn.isChecked():
            return split_groups("every", self.count, every=self.every.value())
        return split_groups("ranges", self.count, ranges=self.ranges.text())

    def accept(self):
        try:
            g = self.groups()
        except ValueError as exc:
            QMessageBox.information(self, APP_NAME, str(exc))
            return
        if len(g) < 2:
            QMessageBox.information(self, APP_NAME, "That makes only one file: use Pages → Extract Pages… for that.")
            return
        super().accept()


def split(win):
    if not win.doc:
        return
    if win.doc.page_count < 2:
        QMessageBox.information(win, APP_NAME, "This document has only one page.")
        return
    dlg = SplitDialog(win, win.doc.page_count)
    if dlg.exec() != QDialog.Accepted:
        return
    groups = dlg.groups()
    folder, stem = doc_stem(win)
    where = QFileDialog.getExistingDirectory(win, "Save the files in", str(folder))
    if not where:
        return
    names = [str(Path(where) / f"{stem} (pages {P.describe(g)}).pdf") for g in groups]
    there = [n for n in names if os.path.exists(n)]
    if there and QMessageBox.question(win, APP_NAME, f"{len(there)} of these files already exist there "
                                                     f"({Path(there[0]).name}…). Replace them?") != QMessageBox.Yes:
        return
    win._close_inline(save=True)
    try:
        for g, n in zip(groups, names):
            write_file(n, P.extract(win.doc, g).tobytes(garbage=3, deflate=True))
    except Exception as exc:
        QMessageBox.critical(win, APP_NAME, f"Could not save:\n{exc}")
        return
    done(win, f"Saved {len(names)} files: {Path(names[0]).name} … {Path(names[-1]).name}", names[0], folder=True)
