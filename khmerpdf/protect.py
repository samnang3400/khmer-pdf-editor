"""Protect with Password / Remove Password.

A protected PDF asks for its password whenever it's opened, in any PDF reader
(AES-256). The window keeps the password of each protected document it has
open (asked for when opening), so Save keeps it protected."""
from __future__ import annotations

import secrets
from pathlib import Path

import pymupdf
from PySide6.QtWidgets import (QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFormLayout, QLabel, QLineEdit,
                               QMessageBox, QVBoxLayout)

APP_NAME = "KhmerPDF Editor"
FULL = pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_COPY | pymupdf.PDF_PERM_MODIFY | pymupdf.PDF_PERM_ANNOTATE


def permissions(allow_print: bool = True, allow_copy: bool = True, allow_changes: bool = True) -> int:
    perms = pymupdf.PDF_PERM_ACCESSIBILITY
    if allow_print:
        perms |= pymupdf.PDF_PERM_PRINT | pymupdf.PDF_PERM_PRINT_HQ
    if allow_copy:
        perms |= pymupdf.PDF_PERM_COPY
    if allow_changes:
        perms |= (pymupdf.PDF_PERM_MODIFY | pymupdf.PDF_PERM_ANNOTATE | pymupdf.PDF_PERM_FORM
                  | pymupdf.PDF_PERM_ASSEMBLE)
    return perms


def locked(password: str, perms: int) -> dict:
    """Save options that lock the PDF with `password`. With something not allowed in `perms`,
    the PDF also carries those limits (PDF readers follow them); the owner password that
    would lift them is random, so nobody can."""
    full = perms & FULL == FULL
    return {"garbage": 3, "deflate": True, "encryption": pymupdf.PDF_ENCRYPT_AES_256, "user_pw": password,
            "owner_pw": password if full else secrets.token_urlsafe(24), "permissions": -1 if full else perms}


def protect_bytes(doc: pymupdf.Document, password: str, allow_print: bool = True, allow_copy: bool = True,
                  allow_changes: bool = True) -> bytes:
    """The document locked with a password."""
    return doc.tobytes(**locked(password, permissions(allow_print, allow_copy, allow_changes)))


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

    def protection(self) -> tuple[str, int]:
        return self.pw.text(), permissions(self.print_box.isChecked(), self.copy_box.isChecked(),
                                           self.change_box.isChecked())


def protect(win):
    """Lock the open document with a password: saved (here or under a new name) so it asks for it
    when opened. The tab keeps the password, so saving again keeps it locked."""
    if not win.doc:
        return
    dlg = PasswordDialog(win)
    if dlg.exec() != QDialog.Accepted:
        return
    start = win.path or str(Path.home() / Path(win.untitled or "document.pdf").name)
    path, _ = QFileDialog.getSaveFileName(win, "Save Protected PDF", start, "PDF files (*.pdf)")
    if not path:
        return
    if not path.lower().endswith(".pdf"):
        path += ".pdf"
    before = win.protection
    win.protection = dlg.protection()
    if not win._write(path):
        win.protection = before
        return
    win._update_title()
    QMessageBox.information(win, APP_NAME, f"Saved {Path(path).name}: it now asks for the password when opened.")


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
