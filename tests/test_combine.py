"""Combine PDFs: the files, their order, the pages used and the new tab."""
import os

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl  # noqa: E402
from PySide6.QtGui import QDropEvent  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from khmerpdf import combine as C  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtCore import QStandardPaths
    QStandardPaths.setTestModeEnabled(True)
    return QApplication.instance() or QApplication([])


def _pdf(tmp_path, name, n):
    doc = pymupdf.open()
    for i in range(n):
        doc.new_page().insert_text((72, 72), f"{name}-{i + 1}")
    path = tmp_path / f"{name}.pdf"
    doc.save(path)
    return str(path)


def _labels(doc):
    return [p.get_text().strip() for p in doc]


def test_pages_wanted():
    assert C.pages_wanted("All", 3) == C.pages_wanted("", 3) == [0, 1, 2]
    assert C.pages_wanted("3, 1-2", 3) == [2, 0, 1]
    assert C.pages_wanted("២", 3) == [1]                       # Khmer digits
    with pytest.raises(ValueError, match="b.pdf"):
        C.pages_wanted("5", 3, "b.pdf")


def test_combine_whole_files_and_some_pages(tmp_path):
    a, b = C.open_pdf(_pdf(tmp_path, "a", 2)), C.open_pdf(_pdf(tmp_path, "b", 3))
    out = C.combine([(a, [0, 1]), (b, [2, 0])])
    assert _labels(out) == ["a-1", "a-2", "b-3", "b-1"]


def test_open_pdf_reasons(tmp_path):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"not a pdf")
    with pytest.raises(ValueError, match="bad.pdf could not be opened"):
        C.open_pdf(str(bad))
    locked = pymupdf.open()
    locked.new_page()
    locked.save(tmp_path / "locked.pdf", encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="x", owner_pw="y")
    with pytest.raises(ValueError, match="password"):
        C.open_pdf(str(tmp_path / "locked.pdf"))


def test_dialog_order_remove_and_pages(qapp, tmp_path, monkeypatch):
    dlg = C.CombineDialog()
    assert not dlg.combine_btn.isEnabled()
    dlg.add_files([_pdf(tmp_path, "a", 2), _pdf(tmp_path, "b", 3), _pdf(tmp_path, "c", 1)])
    assert [it.text(C.FILE) for it in dlg.items()] == ["a.pdf", "b.pdf", "c.pdf"]
    assert dlg.summary.text().startswith("3 file(s), 6 page(s)")
    dlg.items()[2].setSelected(True)
    dlg.move(-1)                                               # c before b
    dlg.move(-1)                                               # c first
    assert [it.text(C.FILE) for it in dlg.items()] == ["c.pdf", "a.pdf", "b.pdf"]
    assert not dlg.up_btn.isEnabled()
    dlg.list.clearSelection()
    dlg.items()[1].setSelected(True)
    dlg.remove_selected()                                      # drop a
    dlg.items()[1].setText(C.USE, "9")                         # b has 3 pages
    assert not dlg.combine_btn.isEnabled() and "red" in dlg.summary.text()
    dlg.items()[1].setText(C.USE, "3, 1")
    assert dlg.combine_btn.isEnabled() and dlg.summary.text() == "2 file(s), 3 page(s)"
    dlg.accept()
    assert dlg.result is not None and _labels(dlg.result) == ["c-1", "b-3", "b-1"]
    assert dlg.first_path().endswith("c.pdf")


def test_bad_files_are_reported_and_skipped(qapp, tmp_path, monkeypatch):
    bad = tmp_path / "bad.pdf"
    bad.write_bytes(b"nope")
    shown = []
    monkeypatch.setattr(C.QMessageBox, "warning", lambda *a: shown.append(a[2]))
    dlg = C.CombineDialog()
    dlg.add_files([str(bad), _pdf(tmp_path, "a", 1)])
    assert [it.text(C.FILE) for it in dlg.items()] == ["a.pdf"] and "bad.pdf" in shown[0]


def test_drop_files_on_the_list(qapp, tmp_path):
    dlg = C.CombineDialog()
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(_pdf(tmp_path, "a", 1)), QUrl.fromLocalFile(str(tmp_path / "x.txt"))])
    ev = QDropEvent(QPointF(5, 5), Qt.CopyAction, mime, Qt.LeftButton, Qt.NoModifier)
    dlg.list.dropEvent(ev)
    assert [it.text(C.FILE) for it in dlg.items()] == ["a.pdf"]


def test_combine_opens_a_new_unsaved_tab(qapp, tmp_path, monkeypatch):
    from khmerpdf import app as A
    w = A.MainWindow()
    w.show()
    first = _pdf(tmp_path, "first", 2)
    w.open_file(first)
    w.doc[0].insert_text((72, 200), "unsaved edit")             # the open document goes in as it is now
    other = _pdf(tmp_path, "other", 1)

    def run(dlg):
        assert [it.text(C.FILE) for it in dlg.items()] == ["first.pdf"]
        dlg.add_files([other])
        dlg.accept()
        return QDialog.Accepted
    monkeypatch.setattr(C.CombineDialog, "exec", run)
    w.combine_pdfs()
    assert w.tab_bar.count() == 2 and w.path is None and w.dirty
    assert w.tab_bar.tabText(w.tab_bar.currentIndex()) == "• Combined.pdf"
    assert w.doc.page_count == 3 and "unsaved edit" in w.doc[0].get_text()
    out = tmp_path / "Combined.pdf"
    seen = {}
    monkeypatch.setattr(A.QFileDialog, "getSaveFileName", lambda _w, _t, start, _f: (seen.update(start=start), (str(out), ""))[1])
    assert w.save()
    assert seen["start"] == str(out)                           # suggested next to the first file
    assert _labels(pymupdf.open(out))[2] == "other-1" and not w.dirty
    assert w.tab_bar.tabText(w.tab_bar.currentIndex()) == "Combined.pdf"
    for _ in range(w.tab_bar.count()):
        w.dirty = False
        w.close_tab(0)
    w.close()
