"""The Reduce File Size window: pick a level, see how much smaller the PDF
gets, then save it as a new file or use it in the open document."""
from __future__ import annotations

import os

from PySide6.QtCore import QSettings, QTimer
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QHBoxLayout, QLabel, QProgressBar, QPushButton,
                               QRadioButton, QVBoxLayout)

from . import compress as Z


class CompressDialog(QDialog):
    """After exec(): `action` is "copy" (save `result` as a new file), "use"
    (put it in the open document) or "" (nothing), and `result` the smaller PDF."""

    def __init__(self, data: bytes, size_now: int, pictures: bool, settings: QSettings, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Reduce File Size")
        self.data, self.size_now, self.settings = data, size_now, settings
        self.result: bytes = b""
        self.action = ""
        self.job: Z.Job | None = None
        self.use_process = os.environ.get("KHMERPDF_NO_HELPERS") != "1"

        lay = QVBoxLayout(self)
        lay.addWidget(QLabel(f"This PDF is <b>{Z.human(size_now)}</b>."))
        self.group = QButtonGroup(self)
        self.radios: dict[str, QRadioButton] = {}
        for lv in Z.LEVELS:
            r = QRadioButton(lv.name)
            r.setToolTip(lv.about)
            self.group.addButton(r)
            self.radios[lv.key] = r
            about = QLabel(lv.about, wordWrap=True)
            about.setStyleSheet("color: palette(placeholder-text); margin-left: 22px;")
            lay.addWidget(r)
            lay.addWidget(about)
        self.radios.get(settings.value("compress/level", "medium"), self.radios["medium"]).setChecked(True)
        self.gray = QCheckBox("Make pictures grey (smaller still; for documents without colour that matters)")
        self.gray.setChecked(settings.value("compress/gray", False, type=bool))
        lay.addWidget(self.gray)
        note = "Text stays sharp, searchable and editable at every level."
        if not pictures:
            note += " This PDF has no pictures, so every level gives the same result."
        self.note = QLabel(note, wordWrap=True)
        lay.addWidget(self.note)

        self.bar = QProgressBar()
        self.bar.setRange(0, 0)
        self.bar.hide()
        self.outcome = QLabel(wordWrap=True)
        self.outcome.hide()
        lay.addWidget(self.bar)
        lay.addWidget(self.outcome)

        self.reduce_btn = QPushButton("Reduce", objectName="primary", default=True)
        self.copy_btn = QPushButton("Save as New File…", objectName="primary")
        self.use_btn = QPushButton("Use in This Document")
        self.use_btn.setToolTip("Replace the open document with the smaller one (Undo brings it back); Save to keep it")
        self.cancel_btn = QPushButton("Cancel")
        row = QHBoxLayout()
        row.addStretch(1)
        for b in (self.reduce_btn, self.use_btn, self.copy_btn, self.cancel_btn):
            row.addWidget(b)
        lay.addLayout(row)
        self.copy_btn.hide()
        self.use_btn.hide()

        self.reduce_btn.clicked.connect(self.start)
        self.copy_btn.clicked.connect(lambda: self._finish("copy"))
        self.use_btn.clicked.connect(lambda: self._finish("use"))
        self.cancel_btn.clicked.connect(self.reject)
        self.group.buttonToggled.connect(self._changed)
        self.gray.toggled.connect(self._changed)
        self.timer = QTimer(self, interval=100)
        self.timer.timeout.connect(self._poll)
        self._changed()
        self.setMinimumWidth(480)

    @property
    def level(self) -> str:
        return next(k for k, r in self.radios.items() if r.isChecked())

    def _changed(self, *_):
        """A new choice: back to the Reduce button."""
        self.gray.setEnabled(self.level != "lossless")
        if self.job is None:
            self.outcome.hide()
            self.copy_btn.hide()
            self.use_btn.hide()
            self.reduce_btn.show()
            self.reduce_btn.setDefault(True)

    def start(self):
        self.settings.setValue("compress/level", self.level)
        self.settings.setValue("compress/gray", self.gray.isChecked())
        for w in (*self.radios.values(), self.gray, self.reduce_btn):
            w.setEnabled(False)
        self.outcome.hide()
        self.bar.show()
        self.job = Z.Job(self.data, self.level, self.gray.isChecked() and self.level != "lossless",
                         use_process=self.use_process)
        self.timer.start()
        self._poll()

    def _poll(self):
        got = self.job.poll() if self.job else None
        if got is None:
            return
        self.timer.stop()
        self.job = None
        self.bar.hide()
        for w in (*self.radios.values(), self.reduce_btn):
            w.setEnabled(True)
        self.gray.setEnabled(self.level != "lossless")
        kind, value = got
        self.outcome.show()
        if kind == "error":
            self.outcome.setText(f"Could not make it smaller: {value}")
            return
        if kind != "ok":
            return
        self.result = value
        saved = self.size_now - len(value)
        if saved < max(self.size_now * 0.01, 1024):
            self.outcome.setText(f"<b>{Z.human(len(value))}</b>: it can't get smaller at this level."
                                 + (" Try a lower one." if self.level != "small" else ""))
            return
        self.outcome.setText(f"<b>{Z.human(self.size_now)} → {Z.human(len(value))}</b> "
                             f"({round(saved * 100 / self.size_now)}% smaller)")
        self.reduce_btn.hide()
        self.copy_btn.show()
        self.use_btn.show()
        self.copy_btn.setDefault(True)

    def _finish(self, action: str):
        self.action = action
        self.accept()

    def reject(self):
        if self.job:
            self.timer.stop()
            self.job.cancel()
            self.job = None
        super().reject()
