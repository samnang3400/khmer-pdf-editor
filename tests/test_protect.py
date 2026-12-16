"""Protect with Password / Remove Password, and opening protected PDFs."""
import os

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from khmerpdf import app as A  # noqa: E402
from khmerpdf import protect as PR  # noqa: E402
from khmerpdf.engine import insert_khmer_text  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtCore import QStandardPaths
    QStandardPaths.setTestModeEnabled(True)
    return QApplication.instance() or QApplication([])


def _doc(n=2):
    doc = pymupdf.open()
    for i in range(n):
        insert_khmer_text(doc.new_page(), pymupdf.Rect(50, 50, 500, 100), f"ទំព័រ {i + 1}", wrap_text=False)
    return doc


def test_password_is_asked_for_and_limits_kept():
    doc = _doc(1)
    locked = pymupdf.open(stream=PR.protect_bytes(doc, "ពាក្យ123", allow_print=False), filetype="pdf")
    assert locked.needs_pass and not locked.authenticate("wrong") and locked.authenticate("ពាក្យ123")
    assert not locked.permissions & pymupdf.PDF_PERM_PRINT and locked.permissions & pymupdf.PDF_PERM_COPY
    assert "ទំព័រ 1" in locked[0].get_text()
    free = pymupdf.open(stream=PR.protect_bytes(doc, "abc"), filetype="pdf")
    assert free.needs_pass and free.authenticate("abc")


def test_passwords_must_match(qapp, monkeypatch):
    told = []
    monkeypatch.setattr(PR.QMessageBox, "information", lambda *a, **k: told.append(a[2]))
    dlg = PR.PasswordDialog(None)
    dlg.pw.setText("a")
    dlg.pw2.setText("b")
    dlg.accept()
    assert dlg.result() != QDialog.Accepted and "different" in told[0]


@pytest.fixture
def win(qapp, tmp_path):
    fn = tmp_path / "doc.pdf"
    _doc(3).save(fn)
    w = A.MainWindow()
    w.show()
    w.open_file(str(fn))
    yield w
    w.dirty = False
    w.close()


def test_protect_open_and_keep_the_password(win, tmp_path, monkeypatch):
    def run(dlg):
        dlg.pw.setText("1234")
        dlg.pw2.setText("1234")
        dlg.copy_box.setChecked(False)
        return QDialog.Accepted
    monkeypatch.setattr(PR.PasswordDialog, "exec", run)
    monkeypatch.setattr(PR.QFileDialog, "getSaveFileName", lambda *a, **k: (str(tmp_path / "locked.pdf"), ""))
    monkeypatch.setattr(PR.QMessageBox, "information", lambda *a, **k: None)
    PR.protect(win)
    doc = pymupdf.open(stream=(tmp_path / "locked.pdf").read_bytes(), filetype="pdf")
    assert doc.needs_pass and doc.authenticate("1234") and not doc.permissions & pymupdf.PDF_PERM_COPY
    assert win.path.endswith("locked.pdf") and "(protected)" in win.windowTitle()
    assert win.unprotect_act.isEnabled()
    # opened again: the password is asked for (a wrong one first), and saving keeps it
    win.close_tab(win.tab_bar.currentIndex())
    answers = iter([("nope", True), ("1234", True)])
    monkeypatch.setattr(A.QInputDialog, "getText", lambda *a, **k: next(answers))
    win.open_file(str(tmp_path / "locked.pdf"))
    assert win.doc and win.protection[0] == "1234"
    win.dirty = True
    assert win.save()
    again = pymupdf.open(stream=(tmp_path / "locked.pdf").read_bytes(), filetype="pdf")
    assert again.needs_pass and again.authenticate("1234") and not again.permissions & pymupdf.PDF_PERM_COPY
    # Remove Password
    monkeypatch.setattr(PR.QMessageBox, "question", lambda *a, **k: PR.QMessageBox.Yes)
    PR.unprotect(win)
    assert not pymupdf.open(stream=(tmp_path / "locked.pdf").read_bytes(), filetype="pdf").needs_pass
    assert not win.unprotect_act.isEnabled() and "(protected)" not in win.windowTitle()


def test_a_protected_pdf_is_not_opened_without_its_password(qapp, tmp_path, monkeypatch):
    fn = tmp_path / "p.pdf"
    fn.write_bytes(PR.protect_bytes(_doc(1), "x"))
    monkeypatch.setattr(A.QInputDialog, "getText", lambda *a, **k: ("", False))   # Cancel
    w = A.MainWindow()
    w.open_file(str(fn))
    assert w.doc is None
    w.close()


def test_menus_offer_protection(win):
    texts = [a.text() for a in win.menuBar().actions()[0].menu().actions()]
    assert "Protect with Password…" in texts and "Remove Password…" in texts
    assert win.password_act.isEnabled() and not win.unprotect_act.isEnabled()
