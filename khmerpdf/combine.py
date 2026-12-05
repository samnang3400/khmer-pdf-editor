"""Combine files into a PDF: put several PDF files and pictures (or some of
their pages) together, in the order shown, into one new document. Each
picture becomes a page."""
from __future__ import annotations

from pathlib import Path

import pymupdf
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import (QAbstractItemView, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout,
                               QHeaderView, QLabel, QMessageBox, QPushButton, QTreeWidget, QTreeWidgetItem,
                               QVBoxLayout)

from . import images as I
from .printing import parse_pages

FILTER = f"PDF files and pictures (*.pdf {I.PATTERN});;PDF files (*.pdf);;Pictures ({I.PATTERN})"

ALL = "All"
FILE, COUNT, USE = range(3)


def open_pdf(path: str) -> pymupdf.Document:
    """Open a PDF into memory (no file lock on Windows). Raises ValueError with a readable reason."""
    try:
        doc = pymupdf.open(stream=Path(path).read_bytes(), filetype="pdf")
    except Exception as exc:
        raise ValueError(f"{Path(path).name} could not be opened: {exc}") from exc
    if doc.needs_pass:
        raise ValueError(f"{Path(path).name} is password-protected, which isn't supported yet.")
    if not doc.page_count:
        raise ValueError(f"{Path(path).name} has no pages.")
    return doc


def usable(path: str) -> bool:
    return path.lower().endswith(".pdf") or I.is_picture(path)


def picture_page() -> str:
    """The page size pictures go on (A4, Letter or Picture size), as last chosen."""
    page = QSettings("KhmerPDF", "KhmerPDF Editor").value("images/page", "A4")
    return page if page in I.PAGES else "A4"


def set_picture_page(page: str):
    QSettings("KhmerPDF", "KhmerPDF Editor").setValue("images/page", page)


def open_source(path: str, page: str | None = None) -> pymupdf.Document:
    """A PDF, or a picture made into a PDF (a page per picture, on `page`). Raises ValueError."""
    if I.is_picture(path):
        return I.to_pdf([path], page or picture_page())
    return open_pdf(path)


def pages_wanted(text: str, count: int, name: str = "") -> list[int]:
    """'All' or blank -> every page; '1-3, 5' -> those pages in that order. Raises ValueError."""
    text = text.strip()
    if not text or text.lower() == ALL.lower():
        return list(range(count))
    pages = parse_pages(text, count)
    if pages is None:
        raise ValueError(f"“{text}” isn't a list of pages of {name or 'the file'} (pages 1-{count}), "
                         "e.g. 1-3, 5")
    return pages


def combine(parts: list[tuple[pymupdf.Document, list[int]]]) -> pymupdf.Document:
    """A new document with these pages of each document, in this order."""
    out = pymupdf.open()
    for src, pages in parts:
        if pages == list(range(src.page_count)):
            out.insert_pdf(src)  # whole file: keeps its bookmarks and links
            continue
        for n in pages:  # page by page so the order given is kept
            out.insert_pdf(src, from_page=n, to_page=n)
    return out


class FileList(QTreeWidget):
    """The files to combine. Drag to reorder; drop PDF files here to add them."""

    def __init__(self, dialog: "CombineDialog"):
        super().__init__()
        self.dialog = dialog
        self.setHeaderLabels(["File", "Pages", "Use pages"])
        self.setRootIsDecorated(False)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setAcceptDrops(True)
        self.setEditTriggers(QAbstractItemView.DoubleClicked | QAbstractItemView.SelectedClicked
                             | QAbstractItemView.EditKeyPressed)
        h = self.header()
        h.setSectionResizeMode(FILE, QHeaderView.Stretch)
        h.setSectionResizeMode(COUNT, QHeaderView.ResizeToContents)
        h.resizeSection(USE, 130)
        h.setStretchLastSection(False)

    def editItem(self, item, column=0):  # only "Use pages" can be typed in
        super().editItem(item, USE)

    def _files(self, e) -> list[str]:
        return [u.toLocalFile() for u in e.mimeData().urls() if usable(u.toLocalFile())]

    def dragEnterEvent(self, e):
        if self._files(e):
            e.acceptProposedAction()
        else:
            super().dragEnterEvent(e)

    def dragMoveEvent(self, e):
        if self._files(e):
            e.acceptProposedAction()
        else:
            super().dragMoveEvent(e)

    def dropEvent(self, e):
        files = self._files(e)
        if files:
            e.acceptProposedAction()
            self.dialog.add_files(files)
        else:
            super().dropEvent(e)
            self.dialog.update_summary()


class CombineDialog(QDialog):
    """Pick the files, their order and (optionally) which pages of each."""

    def __init__(self, parent=None, start_dir: str = "", current: tuple[pymupdf.Document, str] | None = None):
        super().__init__(parent)
        self.setWindowTitle("Combine Files into PDF")
        self.resize(640, 420)
        self.start_dir = start_dir
        self.docs: dict[int, pymupdf.Document | list[I.Frame]] = {}  # id(item) -> its document or pictures
        self.result: pymupdf.Document | None = None

        self.list = FileList(self)
        self.list.itemSelectionChanged.connect(self._enable)
        self.list.itemChanged.connect(lambda *_: self.update_summary())
        add = QPushButton("Add Files…")
        add.clicked.connect(self.add_dialog)
        self.remove_btn = QPushButton("Remove")
        self.remove_btn.clicked.connect(self.remove_selected)
        self.up_btn = QPushButton("Move Up")
        self.up_btn.clicked.connect(lambda: self.move(-1))
        self.down_btn = QPushButton("Move Down")
        self.down_btn.clicked.connect(lambda: self.move(1))
        side = QVBoxLayout()
        for b in (add, self.remove_btn, self.up_btn, self.down_btn):
            side.addWidget(b)
        side.addStretch()
        row = QHBoxLayout()
        row.addWidget(self.list, 1)
        row.addLayout(side)

        hint = QLabel("Files are combined from top to bottom; each picture becomes a page. Drag to change the order, "
                      "or drop PDF files and pictures here. "
                      "To use only some pages of a file, double-click its “Use pages” and type e.g. 1-3, 5.")
        hint.setWordWrap(True)
        self.summary = QLabel()
        self.page_box = QComboBox()
        self.page_box.addItems(list(I.PAGES))
        self.page_box.setCurrentText(picture_page())
        self.page_box.setToolTip("A4 or Letter: the picture is fitted and centred, the page turned to suit it. "
                                 "Picture size: the page is exactly as big as the picture.")
        self.page_row = QHBoxLayout()
        self.page_label = QLabel("Page size for pictures:")
        self.page_row.addWidget(self.page_label)
        self.page_row.addWidget(self.page_box)
        self.page_row.addStretch()
        self.buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.combine_btn = self.buttons.addButton("Combine", QDialogButtonBox.AcceptRole)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        lay = QVBoxLayout(self)
        lay.addWidget(hint)
        lay.addLayout(row, 1)
        lay.addLayout(self.page_row)
        lay.addWidget(self.summary)
        lay.addWidget(self.buttons)

        if current:
            self._add(current[0], current[1], path="")
        self.update_summary()

    # ---- the list ----------------------------------------------------------
    def items(self) -> list[QTreeWidgetItem]:
        return [self.list.topLevelItem(i) for i in range(self.list.topLevelItemCount())]

    def _add(self, doc: pymupdf.Document | list[I.Frame], name: str, path: str):
        it = QTreeWidgetItem([name, str(_count(doc)), ALL])
        it.setToolTip(FILE, path or name)
        it.setData(FILE, Qt.UserRole, path)
        it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsEditable | Qt.ItemIsDragEnabled)
        it.setTextAlignment(COUNT, Qt.AlignRight | Qt.AlignVCenter)
        self.docs[id(it)] = doc
        self.list.addTopLevelItem(it)

    def add_files(self, paths: list[str]):
        problems = []
        for path in paths:
            try:
                self._add(I.frames(path) if I.is_picture(path) else open_pdf(path), Path(path).name, path)
            except ValueError as exc:
                problems.append(str(exc))
            self.start_dir = str(Path(path).parent)
        if problems:
            QMessageBox.warning(self, "Combine Files into PDF", "\n\n".join(problems))
        self.update_summary()

    def add_dialog(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Add PDF files or pictures (Ctrl+click to pick several)",
                                                self.start_dir, FILTER)
        if paths:
            self.add_files(paths)

    def remove_selected(self):
        for it in self.list.selectedItems():
            self.docs.pop(id(it), None)
            self.list.takeTopLevelItem(self.list.indexOfTopLevelItem(it))
        self.update_summary()

    def move(self, step: int):
        rows = sorted(self.list.indexOfTopLevelItem(it) for it in self.list.selectedItems())
        n = self.list.topLevelItemCount()
        if not rows or (step < 0 and rows[0] == 0) or (step > 0 and rows[-1] == n - 1):
            return
        for r in (rows if step < 0 else reversed(rows)):
            it = self.list.takeTopLevelItem(r)
            self.list.insertTopLevelItem(r + step, it)
        self.list.clearSelection()
        for r in rows:
            self.list.topLevelItem(r + step).setSelected(True)
        self.update_summary()

    def _enable(self):
        rows = [self.list.indexOfTopLevelItem(it) for it in self.list.selectedItems()]
        n = self.list.topLevelItemCount()
        self.remove_btn.setEnabled(bool(rows))
        self.up_btn.setEnabled(bool(rows) and min(rows) > 0)
        self.down_btn.setEnabled(bool(rows) and max(rows) < n - 1)

    def update_summary(self):
        its = self.items()
        total, bad = 0, False
        for it in its:
            try:
                total += len(pages_wanted(it.text(USE), _count(self.docs[id(it)])))
            except ValueError:
                bad = True
        if not its:
            self.summary.setText("Add the PDF files and pictures to combine.")
        else:
            self.summary.setText(f"{len(its)} file(s), {total} page(s)"
                                 + (" — check the “Use pages” in red" if bad else ""))
        for it in its:
            try:
                pages_wanted(it.text(USE), _count(self.docs[id(it)]))
                it.setForeground(USE, self.list.palette().text())
            except ValueError:
                it.setForeground(USE, Qt.red)
        self.combine_btn.setEnabled(bool(its) and not bad and total > 0)
        pictures = any(isinstance(self.docs[id(it)], list) for it in its)
        self.page_label.setVisible(pictures)
        self.page_box.setVisible(pictures)
        self._enable()

    # ---- result ------------------------------------------------------------
    def parts(self) -> list[tuple[pymupdf.Document, list[int]]]:
        """Raises ValueError naming the file whose pages can't be read."""
        page = self.page_box.currentText()
        out = []
        for it in self.items():
            src = self.docs[id(it)]
            pages = pages_wanted(it.text(USE), _count(src), it.text(FILE))
            if isinstance(src, list):  # pictures: only the ones used, on the chosen paper
                doc = pymupdf.open()
                for n in pages:
                    I.add_page(doc, src[n], page)
                src, pages = doc, list(range(len(pages)))
            out.append((src, pages))
        return out

    def first_path(self) -> str:
        return next((it.data(FILE, Qt.UserRole) for it in self.items() if it.data(FILE, Qt.UserRole)), "")

    def accept(self):
        if any(isinstance(self.docs[id(it)], list) for it in self.items()):
            set_picture_page(self.page_box.currentText())
        try:
            self.result = combine(self.parts())
        except ValueError as exc:
            QMessageBox.information(self, "Combine Files into PDF", str(exc))
            return
        except Exception as exc:
            QMessageBox.critical(self, "Combine Files into PDF", f"Could not combine the files:\n{exc}")
            return
        super().accept()


def _count(src) -> int:
    return len(src) if isinstance(src, list) else src.page_count
