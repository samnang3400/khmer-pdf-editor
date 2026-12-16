"""File → Save As Other and Reduce File Size: the dialogs, and running the
work (export.py) in the "work" helper process with a progress dialog, so a
big document doesn't freeze the window. The open document is never changed:
each of these saves a new file."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from PySide6.QtCore import QSettings, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QImage, QImageWriter
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QComboBox, QDialog, QDialogButtonBox,
                               QFileDialog, QFormLayout, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
                               QProgressDialog, QRadioButton, QVBoxLayout, QWidget)

from . import export as E
from . import helpers as HP
from . import pages as P

APP_NAME = "KhmerPDF Editor"
IN_FLIGHT = 3  # jobs sent to the helper ahead of the one being waited for


def size_text(n: int) -> str:
    return f"{n / 1048576:.1f} MB" if n >= 1048576 else f"{max(n / 1024, 0.1):.0f} KB" if n >= 1024 else f"{n} bytes"


def done(win, text: str, path: str, folder: bool = False):
    """Say it's saved, with a button to open the file (or its folder)."""
    win.statusBar().showMessage(text.split("\n")[0], 8000)
    box = QMessageBox(QMessageBox.Information, APP_NAME, text, QMessageBox.Close, win)
    opener = box.addButton("Open Folder" if folder else "Open", QMessageBox.AcceptRole)
    box.exec()
    if box.clickedButton() is opener:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent if folder else path)))


def _write(path: str, data: bytes):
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


def _stem(win) -> tuple[Path, str]:
    """(folder, name) to suggest for a new file made from the open document."""
    if win.path:
        return Path(win.path).parent, Path(win.path).stem
    return Path.home(), Path(win.untitled or "document").stem


def _ask_path(win, title: str, suggested: Path, filt: str, ext: str) -> str | None:
    path, _ = QFileDialog.getSaveFileName(win, title, str(suggested), filt)
    if not path:
        return None
    if not path.lower().endswith(ext):
        path += ext
    if win.path and os.path.abspath(path) == os.path.abspath(win.path):
        QMessageBox.information(win, APP_NAME, "That is the document you have open. Choose a new name, "
                                               "so the original stays as it is.")
        return None
    return path


def run_jobs(win, title: str, jobs: list[tuple[str, dict]], label, each, doc=None) -> bool:
    """Do export jobs on `doc` (the window's document if not given) one after the other: in the
    work helper, or here if it can't. `label(i)` says what job i is doing; `each(i, result)`
    takes each result as it comes. False if cancelled or something failed (already said)."""
    if doc is None:
        win._close_inline(save=True)
        doc = win.doc
    dlg = QProgressDialog(label(0), "Cancel", 0, len(jobs) if len(jobs) > 1 else 0, win)
    dlg.setWindowTitle(title)
    dlg.setWindowModality(Qt.WindowModal)
    dlg.setMinimumDuration(300)
    dlg.setAutoReset(False)
    dlg.setValue(0)
    h = HP.helper("work")
    sent: dict[int, int | None] = {}

    def send(i):
        if i < len(jobs) and i not in sent:
            name, kw = jobs[i]
            sent[i] = h.job(doc, name, **kw) if h.usable() else None

    try:
        for i, (name, kw) in enumerate(jobs):
            for k in range(i, i + IN_FLIGHT + 1):
                send(k)
            dlg.setLabelText(label(i))
            if len(jobs) > 1:
                dlg.setValue(i)
            QApplication.processEvents()
            if dlg.wasCanceled():
                return False
            msg, rid = None, sent.get(i)
            while rid is not None and h.ok:
                msg = h.wait(rid, 0.05)
                if msg is not None:
                    break
                QApplication.processEvents()
                if dlg.wasCanceled():
                    h.restart()  # stop the work it's doing
                    return False
            if msg is not None and "result" in msg:
                result = msg["result"]
            else:  # no helper, it stopped, or it couldn't: do it here
                try:
                    result = E.run(doc, name, kw)
                except Exception as exc:
                    QMessageBox.critical(win, APP_NAME, f"Could not finish:\n{exc}")
                    return False
            each(i, result)
        return True
    finally:
        dlg.close()


# ---- pictures ----------------------------------------------------------------
FORMATS = [("JPEG (.jpg): smaller files, good for photos", "jpg"),
           ("PNG (.png): sharp text and lines, bigger files", "png"),
           ("TIFF (.tif): for scanning and archive systems", "tiff")]
DPIS = [("Screen (96 dpi)", 96), ("Standard (150 dpi)", 150), ("Print (300 dpi)", 300), ("High (600 dpi)", 600)]


class PicturesDialog(QDialog):
    def __init__(self, parent, count: int, selected: list[int], these: bool = False):
        super().__init__(parent)
        self.setWindowTitle("Save as Pictures")
        self.count = count
        s = QSettings()
        self.fmt = QComboBox()
        for text, key in FORMATS:
            self.fmt.addItem(text, key)
        self.fmt.setCurrentIndex(max(self.fmt.findData(s.value("export/format", "jpg")), 0))
        self.dpi = QComboBox()
        for text, key in DPIS:
            self.dpi.addItem(text, key)
        self.dpi.setCurrentIndex(max(self.dpi.findData(int(s.value("export/dpi", 150))), 0))
        self.all_btn = QRadioButton(f"All pages ({count})")
        sel = P.describe(selected)
        self.sel_btn = QRadioButton(f"{'This page' if len(selected) == 1 else 'Selected pages'} ({sel})")
        self.range_btn = QRadioButton("Pages:")
        self.range_box = QLineEdit(placeholderText="e.g. 1-3, 5")
        self.range_box.textEdited.connect(lambda: self.range_btn.setChecked(True))
        group = QButtonGroup(self)
        for b in (self.all_btn, self.sel_btn, self.range_btn):
            group.addButton(b)
        (self.sel_btn if these and count > 1 else self.all_btn).setChecked(True)
        self._selected = selected
        pages = QWidget()
        pl = QVBoxLayout(pages)
        pl.setContentsMargins(0, 0, 0, 0)
        pl.addWidget(self.all_btn)
        pl.addWidget(self.sel_btn)
        row = QHBoxLayout()
        row.addWidget(self.range_btn)
        row.addWidget(self.range_box)
        pl.addLayout(row)
        form = QFormLayout()
        form.addRow("Format:", self.fmt)
        form.addRow("Quality:", self.dpi)
        form.addRow("Pages:", pages)
        note = QLabel("Each page is saved as its own picture file.")
        note.setWordWrap(True)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addLayout(form)
        lay.addWidget(note)
        lay.addWidget(buttons)

    def pages(self) -> list[int]:
        """The pages chosen (raises ValueError for a range that isn't one)."""
        if self.all_btn.isChecked():
            return list(range(self.count))
        if self.sel_btn.isChecked():
            return list(self._selected)
        return P.parse_ranges(self.range_box.text(), self.count)

    def accept(self):
        try:
            self.pages()
        except ValueError as exc:
            QMessageBox.information(self, APP_NAME, str(exc))
            return
        s = QSettings()
        s.setValue("export/format", self.fmt.currentData())
        s.setValue("export/dpi", self.dpi.currentData())
        super().accept()


def picture_names(base: str, pages: list[int], count: int) -> list[str]:
    """One file per page: 'name.jpg' for a single page, else 'name-01.jpg', 'name-02.jpg'... (page numbers)."""
    if len(pages) == 1:
        return [base]
    p = Path(base)
    width = max(len(str(count)), 2)
    return [str(p.with_name(f"{p.stem}-{n + 1:0{width}d}{p.suffix}")) for n in pages]


def save_pictures(win, these: bool = False):
    """Pages as pictures: all of them, or (`these`: from the page's right-click menu) the selected ones."""
    if not win.doc:
        return
    dlg = PicturesDialog(win, win.doc.page_count, win._selected_pages(), these)
    if dlg.exec() != QDialog.Accepted:
        return
    fmt, dpi, pages = dlg.fmt.currentData(), dlg.dpi.currentData(), dlg.pages()
    ext = {"jpg": ".jpg", "png": ".png", "tiff": ".tif"}[fmt]
    folder, stem = _stem(win)
    if len(pages) == 1 and win.doc.page_count > 1:
        stem += f" (page {pages[0] + 1})"
    filt = {"jpg": "JPEG pictures (*.jpg *.jpeg)", "png": "PNG pictures (*.png)", "tiff": "TIFF pictures (*.tif *.tiff)"}
    base = _ask_path(win, "Save as Pictures", folder / f"{stem}{ext}", filt[fmt], ext if fmt != "tiff" else "")
    if not base:
        return
    if fmt == "tiff" and not base.lower().endswith((".tif", ".tiff")):
        base += ".tif"
    names = picture_names(base, pages, win.doc.page_count)
    there = [n for n in names if os.path.exists(n)]
    if len(names) > 1 and there and QMessageBox.question(
            win, APP_NAME, f"{len(there)} of these pictures already exist in that folder "
                           f"({Path(there[0]).name}…). Replace them?") != QMessageBox.Yes:
        return
    written: list[str] = []
    smaller: list[int] = []

    def each(i, result):
        data = result["data"]
        if result["dpi"] < dpi:
            smaller.append(pages[i])
        if fmt == "tiff":
            img = QImage.fromData(data, "PNG")
            fd, tmp = tempfile.mkstemp(suffix=".tif", dir=str(Path(names[i]).parent))
            os.close(fd)
            w = QImageWriter(tmp, b"tiff")
            w.setCompression(1)  # LZW
            if not w.write(img):
                os.unlink(tmp)
                raise OSError(w.errorString())
            os.replace(tmp, names[i])
        else:
            _write(names[i], data)
        written.append(names[i])

    jobs = [("page_picture", {"n": n, "fmt": fmt, "dpi": dpi}) for n in pages]
    try:
        ok = run_jobs(win, "Save as Pictures", jobs, lambda i: f"Saving page {pages[i] + 1} ({i + 1} of {len(pages)})…",
                      each)
    except Exception as exc:
        QMessageBox.critical(win, APP_NAME, f"Could not save:\n{exc}")
        return
    if not written:
        return
    text = (f"Saved {Path(written[0]).name}" if len(written) == 1
            else f"Saved {len(written)} pictures: {Path(written[0]).name} … {Path(written[-1]).name}")
    if not ok:
        text += f"\n\nStopped after {len(written)} of {len(pages)} pages."
    if smaller:
        text += (f"\n\nPage {P.describe(smaller)} is too big for {dpi} dpi (a large drawing): "
                 "saved at a lower resolution.")
    done(win, text, written[0], folder=len(written) > 1)


# ---- text ------------------------------------------------------------------------
def save_text(win):
    if not win.doc:
        return
    folder, stem = _stem(win)
    path = _ask_path(win, "Save as Text", folder / f"{stem}.txt", "Text files (*.txt)", ".txt")
    if not path:
        return
    n = win.doc.page_count
    texts: list[str] = [""] * n
    ok = run_jobs(win, "Save as Text", [("page_text", {"n": i}) for i in range(n)],
                  lambda i: f"Reading page {i + 1} of {n}…", lambda i, t: texts.__setitem__(i, t))
    if not ok:
        return
    if not any(t.strip() for t in texts):
        QMessageBox.information(win, APP_NAME, "This document has no text to save: its pages are pictures "
                                               "(a scan). Run Tools → OCR first, then save it as text.")
        return
    body = "\n\n\n".join(t for t in texts).strip() + "\n"
    try:
        _write(path, body.encode("utf-8-sig"))  # (the mark tells Windows apps it's UTF-8: Khmer shows right)
    except Exception as exc:
        QMessageBox.critical(win, APP_NAME, f"Could not save:\n{exc}")
        return
    empty = [i for i, t in enumerate(texts) if not t.strip()]
    text = f"Saved {Path(path).name}"
    if empty:
        text += f"\n\nPage {P.describe(empty)} has no text (pictures or a scan: Tools → OCR reads them)."
    done(win, text, path)


# ---- smaller PDF ---------------------------------------------------------------------
LEVEL_TEXT = [("smallest", "Smallest: for phones, Telegram and the screen",
               "Pictures made lighter (96 dpi). Photos lose some detail when zoomed in."),
              ("small", "Small: for email and sharing (recommended)",
               "Pictures at 150 dpi: look fine on screen and when printed at normal size."),
              ("print", "Good for printing",
               "Only very large pictures made lighter (300 dpi); logos and screenshots kept as they are.")]


class ReduceDialog(QDialog):
    def __init__(self, parent, size: int | None):
        super().__init__(parent)
        self.setWindowTitle("Reduce File Size")
        lay = QVBoxLayout(self)
        if size:
            lay.addWidget(QLabel(f"This file is <b>{size_text(size)}</b>."))
        self.group = QButtonGroup(self)
        last = QSettings().value("export/level", "small")
        for key, title, detail in LEVEL_TEXT:
            b = QRadioButton(title)
            b.setProperty("level", key)
            b.setChecked(key == last)
            self.group.addButton(b)
            lay.addWidget(b)
            d = QLabel(detail)
            d.setWordWrap(True)
            d.setContentsMargins(24, 0, 0, 6)
            d.setEnabled(False)  # (shown greyed: a description)
            lay.addWidget(d)
        if self.group.checkedButton() is None:
            self.group.buttons()[1].setChecked(True)
        note = QLabel("Text, drawings and fonts stay as they are, so the text can still be edited and searched. "
                      "The smaller copy is saved as a new file; this one isn't changed.")
        note.setWordWrap(True)
        lay.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Cancel)
        buttons.addButton("Make Smaller", QDialogButtonBox.AcceptRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def level(self) -> str:
        return self.group.checkedButton().property("level")


def reduce_size(win):
    if not win.doc:
        return
    on_disk = os.path.getsize(win.path) if win.path and not win.dirty and os.path.exists(win.path) else None
    dlg = ReduceDialog(win, on_disk)
    if dlg.exec() != QDialog.Accepted:
        return
    level = dlg.level()
    QSettings().setValue("export/level", level)
    out: dict = {}
    if not run_jobs(win, "Reduce File Size", [("compress", {"level": level})],
                    lambda i: "Making the file smaller…", lambda i, r: out.update(r)):
        return
    before, data = on_disk or out["before"], out["data"]
    if len(data) > before * 0.95:
        tip = "" if level == "smallest" else "\n\nYou can try Smallest, which makes pictures lighter still."
        QMessageBox.information(win, APP_NAME, f"This file is already about as small as it can be "
                                               f"({size_text(before)} → {size_text(len(data))}), so nothing was saved."
                                               f" Most of it is text and drawings, which can't be made smaller "
                                               f"without losing them.{tip}")
        return
    folder, stem = _stem(win)
    path = _ask_path(win, "Save Smaller PDF", folder / f"{stem} (smaller).pdf", "PDF files (*.pdf)", ".pdf")
    if not path:
        return
    try:
        _write(path, data)
    except Exception as exc:
        QMessageBox.critical(win, APP_NAME, f"Could not save:\n{exc}")
        return
    pct = round(100 * (1 - len(data) / before))
    done(win, f"Saved {Path(path).name}: {size_text(before)} → {size_text(len(data))} ({pct}% smaller)", path)


# ---- password --------------------------------------------------------------------------
class PasswordDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("Protect with Password")
        self.pw = QLineEdit(echoMode=QLineEdit.Password)
        self.pw2 = QLineEdit(echoMode=QLineEdit.Password)
        show = QCheckBox("Show password")
        show.toggled.connect(lambda on: [e.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password)
                                         for e in (self.pw, self.pw2)])
        self.print_box = QCheckBox("Allow printing", checked=True)
        self.copy_box = QCheckBox("Allow copying text", checked=True)
        self.change_box = QCheckBox("Allow changes (editing, notes, filling forms)", checked=True)
        form = QFormLayout()
        form.addRow("Password:", self.pw)
        form.addRow("Type it again:", self.pw2)
        form.addRow("", show)
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("The password is asked for whenever the PDF is opened."))
        lay.addLayout(form)
        lay.addWidget(QLabel("After opening it:"))
        for b in (self.print_box, self.copy_box, self.change_box):
            lay.addWidget(b)
        note = QLabel("Keep the password safe: without it the PDF can't be opened (by this app or any other). "
                      "Limits you untick are followed by PDF readers and can't be lifted later.")
        note.setWordWrap(True)
        lay.addWidget(note)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        lay.addWidget(buttons)

    def accept(self):
        if not self.pw.text():
            QMessageBox.information(self, APP_NAME, "Type a password.")
            return
        if self.pw.text() != self.pw2.text():
            QMessageBox.information(self, APP_NAME, "The two passwords are different: type them again.")
            self.pw2.clear()
            self.pw2.setFocus()
            return
        super().accept()


def protect(win):
    """Lock the document with a password: saved (here or under a new name) so it asks for it
    when opened. The tab keeps the password, so saving again keeps it locked."""
    if not win.doc:
        return
    dlg = PasswordDialog(win)
    if dlg.exec() != QDialog.Accepted:
        return
    start = win.path or str(_stem(win)[0] / f"{_stem(win)[1]}.pdf")
    path, _ = QFileDialog.getSaveFileName(win, "Save Protected PDF", start, "PDF files (*.pdf)")
    if not path:
        return
    if not path.lower().endswith(".pdf"):
        path += ".pdf"
    before = win.protection
    win.protection = (dlg.pw.text(), E.permissions(dlg.print_box.isChecked(), dlg.copy_box.isChecked(),
                                                   dlg.change_box.isChecked()))
    if not win._write(path):
        win.protection = before
        return
    done(win, f"Saved {Path(path).name}: it now asks for the password when opened.", path)


def unprotect(win):
    """Take the password off: anyone can open the PDF again."""
    if not win.doc or not win.protection:
        return
    name = Path(win.path or win.untitled or "this document").name
    if QMessageBox.question(win, APP_NAME, f"Remove the password from “{name}”? Anyone will be able to open it.") \
            != QMessageBox.Yes:
        return
    before = win.protection
    win.protection = None
    if win.path:
        if not win._write(win.path):
            win.protection = before
            return
        win.statusBar().showMessage(f"Password removed from {name}", 6000)
    else:
        win.dirty = True
    win._update_title()


# ---- right-click → Reduce file size (in the file manager) ---------------------------------
class ReduceFilesDialog(QDialog):
    """Make several PDFs smaller at once: each saved as 'name (smaller).pdf' next to it."""

    def __init__(self, paths: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Reduce File Size — {APP_NAME}")
        self.paths = paths
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        self.rows: list[QLabel] = []
        for p in paths:
            size = os.path.getsize(p) if os.path.exists(p) else 0
            row = QLabel(f"{Path(p).name}  —  {size_text(size)}")
            row.setToolTip(p)
            self.rows.append(row)
            lay.addWidget(row)
        self.group = QButtonGroup(self)
        last = QSettings().value("export/level", "small")
        for key, title, detail in LEVEL_TEXT:
            b = QRadioButton(title)
            b.setToolTip(detail)
            b.setProperty("level", key)
            b.setChecked(key == last)
            self.group.addButton(b)
            lay.addWidget(b)
        if self.group.checkedButton() is None:
            self.group.buttons()[1].setChecked(True)
        note = QLabel("Each smaller copy is saved next to its file as “name (smaller).pdf”; "
                      "the files themselves aren't changed.")
        note.setWordWrap(True)
        lay.addWidget(note)
        self.buttons = QDialogButtonBox(QDialogButtonBox.Close)
        self.go = self.buttons.addButton("Make Smaller", QDialogButtonBox.AcceptRole)
        self.go.clicked.connect(self.run)
        self.buttons.rejected.connect(self.reject)
        lay.addWidget(self.buttons)
        self.saved: list[str] = []

    def level(self) -> str:
        return self.group.checkedButton().property("level")

    def run(self):
        import pymupdf
        level = self.level()
        QSettings().setValue("export/level", level)
        self.go.setEnabled(False)
        for b in self.group.buttons():
            b.setEnabled(False)
        for p, row in zip(self.paths, self.rows):
            name = Path(p).name
            try:
                doc = pymupdf.open(stream=Path(p).read_bytes(), filetype="pdf")
            except Exception:
                row.setText(f"{name}  —  can't be read as a PDF")
                continue
            if doc.needs_pass:
                row.setText(f"{name}  —  protected with a password: open it in the editor to make it smaller")
                continue
            out: dict = {}
            if not run_jobs(self, "Reduce File Size", [("compress", {"level": level})],
                            lambda i: f"Making {name} smaller…", lambda i, r: out.update(r), doc=doc):
                row.setText(f"{name}  —  stopped")
                break
            before, data = os.path.getsize(p), out["data"]
            if len(data) > before * 0.95:
                row.setText(f"{name}  —  already about as small as it can be ({size_text(before)}): not saved")
                continue
            target = str(Path(p).with_name(f"{Path(p).stem} (smaller).pdf"))
            try:
                _write(target, data)
            except Exception as exc:
                row.setText(f"{name}  —  could not save: {exc}")
                continue
            self.saved.append(target)
            pct = round(100 * (1 - len(data) / before))
            row.setText(f"{name}  —  {size_text(before)} → {size_text(len(data))} ({pct}% smaller)")
        if self.saved:
            opener = self.buttons.addButton("Open Folder", QDialogButtonBox.ActionRole)
            opener.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self.saved[0]).parent))))


def reduce_files(paths: list[str]) -> None:
    pdfs = [p for p in paths if p.lower().endswith(".pdf")]
    if not pdfs:
        QMessageBox.information(None, APP_NAME, "Choose PDF files to make smaller.")
        return
    ReduceFilesDialog(pdfs).exec()
