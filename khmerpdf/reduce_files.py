"""Right-click PDFs in the file manager → Reduce file size: a small window
(not the editor) that saves a smaller copy of each, "name (smaller).pdf",
next to it. The work is compress.py's, in its helper process."""
from __future__ import annotations

import os
import time
from pathlib import Path

import pymupdf
from PySide6.QtCore import QSettings, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QLabel,
                               QMessageBox, QRadioButton, QVBoxLayout)

from . import compress as Z
from .pagetools import write_file

APP_NAME = "KhmerPDF Editor"


class ReduceFilesDialog(QDialog):
    def __init__(self, paths: list[str], parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Reduce File Size — {APP_NAME}")
        self.setMinimumWidth(520)
        self.paths = paths
        self.settings = QSettings()
        self.use_process = os.environ.get("KHMERPDF_NO_HELPERS") != "1"
        lay = QVBoxLayout(self)
        self.rows: list[QLabel] = []
        for p in paths:
            row = QLabel(f"{Path(p).name}  —  {Z.human(os.path.getsize(p)) if os.path.exists(p) else '?'}")
            row.setToolTip(p)
            self.rows.append(row)
            lay.addWidget(row)
        self.group = QButtonGroup(self)
        self.radios: dict[str, QRadioButton] = {}
        for lv in Z.LEVELS:
            r = QRadioButton(lv.name)
            r.setToolTip(lv.about)
            self.group.addButton(r)
            self.radios[lv.key] = r
            lay.addWidget(r)
        self.radios.get(self.settings.value("compress/level", "medium"), self.radios["medium"]).setChecked(True)
        self.gray = QCheckBox("Make pictures grey (smaller still)")
        lay.addWidget(self.gray)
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
        self.job: Z.Job | None = None

    def level(self) -> str:
        return next(k for k, r in self.radios.items() if r.isChecked())

    def reject(self):
        if self.job is not None:
            self.job.cancel()  # Close while working: stop
        super().reject()

    def run(self):
        level = self.level()
        self.settings.setValue("compress/level", level)
        self.go.setEnabled(False)
        for w in [*self.radios.values(), self.gray]:
            w.setEnabled(False)
        gray = self.gray.isChecked() and level != "lossless"
        for p, row in zip(self.paths, self.rows):
            name = Path(p).name
            try:
                data = Path(p).read_bytes()
                if pymupdf.open(stream=data, filetype="pdf").needs_pass:
                    row.setText(f"{name}  —  protected with a password: open it in the editor to make it smaller")
                    continue
            except Exception:
                row.setText(f"{name}  —  can't be read as a PDF")
                continue
            row.setText(f"{name}  —  making it smaller…")
            self.job = Z.Job(data, level, gray, use_process=self.use_process)
            while (got := self.job.poll()) is None:  # (Close stops it: reject → cancel)
                QApplication.processEvents()
                time.sleep(0.03)
            self.job = None
            status, value = got
            if status == "cancelled":
                return
            if status != "ok":
                row.setText(f"{name}  —  could not make it smaller: {value}")
                continue
            before = len(data)
            if len(value) > before * 0.95:
                row.setText(f"{name}  —  already about as small as it can be ({Z.human(before)}): not saved")
                continue
            target = str(Path(p).with_name(f"{Path(p).stem} (smaller).pdf"))
            try:
                write_file(target, value)
            except Exception as exc:
                row.setText(f"{name}  —  could not save: {exc}")
                continue
            self.saved.append(target)
            pct = round(100 * (1 - len(value) / before))
            row.setText(f"{name}  —  {Z.human(before)} → {Z.human(len(value))} ({pct}% smaller)")
        if self.saved:
            opener = self.buttons.addButton("Open Folder", QDialogButtonBox.ActionRole)
            opener.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self.saved[0]).parent))))


def reduce_files(paths: list[str]) -> None:
    pdfs = [p for p in paths if p.lower().endswith(".pdf") and os.path.isfile(p)]
    if not pdfs:
        QMessageBox.information(None, APP_NAME, "Choose PDF files to make smaller.")
        return
    ReduceFilesDialog(pdfs).exec()
