"""Save As Other (pictures, text, password) and Reduce File Size: export.py and saveas.py."""
import os
import random

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtGui import QImage  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from khmerpdf import app as A  # noqa: E402
from khmerpdf import export as E  # noqa: E402
from khmerpdf import helpers as HP  # noqa: E402
from khmerpdf import saveas as SA  # noqa: E402
from khmerpdf.engine import insert_khmer_text  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtCore import QStandardPaths
    QStandardPaths.setTestModeEnabled(True)
    return QApplication.instance() or QApplication([])


def _photo_doc(pages=2):
    """Pages with Khmer text and a big detailed picture shown small (about 500 dpi), like a phone photo."""
    rnd = random.Random(3)
    doc = pymupdf.open()
    for i in range(pages):
        page = doc.new_page()
        insert_khmer_text(page, pymupdf.Rect(50, 50, 500, 100), f"ទំព័រ {i + 1}", wrap_text=False)
        w = h = 1400
        pix = pymupdf.Pixmap(pymupdf.csRGB, w, h, rnd.randbytes(w * h * 3), False)
        page.insert_image(pymupdf.Rect(100, 150, 300, 350), stream=pix.tobytes("png"))
    return doc


def test_compress_makes_pictures_lighter_and_keeps_the_text():
    doc = _photo_doc()
    r = E.compress(doc, "small")
    assert len(r["data"]) < r["before"] / 3
    small = pymupdf.open(stream=r["data"], filetype="pdf")
    assert small.page_count == 2 and "ទំព័រ 2" in small[1].get_text()
    info = small[0].get_image_info()[0]
    assert info["width"] <= 700                                   # 1400 px in 200 pt: halved (about 175 dpi)
    smallest = E.compress(doc, "smallest")["data"]
    assert len(smallest) < len(r["data"])


def test_compress_never_makes_a_file_bigger():
    doc = pymupdf.open()
    insert_khmer_text(doc.new_page(), pymupdf.Rect(50, 50, 500, 100), "សួស្តី", wrap_text=False)
    r = E.compress(doc, "print")
    assert len(r["data"]) <= r["before"]


def test_pages_as_pictures():
    doc = _photo_doc(1)
    jpg = E.page_picture(doc, 0, "jpg", 96)
    png = E.page_picture(doc, 0, "png", 150)
    assert jpg["data"][:3] == b"\xff\xd8\xff" and png["data"][:4] == b"\x89PNG"
    img = QImage.fromData(png["data"])
    assert abs(img.width() - 595 * 150 / 72) <= 1
    big = pymupdf.open()
    big.new_page(width=3370, height=2384)                         # A0 drawing: 600 dpi would be 1.4 billion pixels
    r = E.page_picture(big, 0, "png", 600)
    assert r["dpi"] < 600 and QImage.fromData(r["data"]).width() * QImage.fromData(r["data"]).height() <= E.MAX_PIXELS


def test_text_comes_out_as_khmer_unicode():
    doc = _photo_doc(2)
    assert E.page_text(doc, 1) == "ទំព័រ 2"


def test_password_is_asked_for_and_limits_kept():
    doc = _photo_doc(1)
    locked = pymupdf.open(stream=E.protect(doc, "ពាក្យ123", allow_print=False), filetype="pdf")
    assert locked.needs_pass and not locked.authenticate("wrong") and locked.authenticate("ពាក្យ123")
    assert not locked.permissions & pymupdf.PDF_PERM_PRINT and locked.permissions & pymupdf.PDF_PERM_COPY
    assert "ទំព័រ 1" in locked[0].get_text()
    free = pymupdf.open(stream=E.protect(doc, "abc"), filetype="pdf")
    assert free.needs_pass and free.authenticate("abc")


def test_the_work_helper_does_jobs():
    doc = _photo_doc(2)
    h = HP.helper("work")
    rid = h.job(doc, "page_text", n=1)
    assert rid is not None
    msg = h.wait(rid, 60)
    assert msg["result"] == "ទំព័រ 2"
    h.restart()                                                   # (cancel) a fresh helper works again
    msg = h.wait(h.job(doc, "page_picture", n=0, fmt="jpg", dpi=72), 60)
    assert msg["result"]["data"][:3] == b"\xff\xd8\xff"


def test_picture_file_names():
    assert SA.picture_names("/x/doc.jpg", [3], 10) == ["/x/doc.jpg"]
    assert SA.picture_names("/x/doc.jpg", [0, 9], 10) == ["/x/doc-01.jpg", "/x/doc-10.jpg"]
    assert SA.picture_names("/x/d.png", [0], 1) == ["/x/d.png"]
    assert SA.picture_names("/x/d.tif", [0, 1], 120)[1] == "/x/d-002.tif"


# ---- in the window ---------------------------------------------------------------
@pytest.fixture
def win(qapp, tmp_path, monkeypatch):
    fn = tmp_path / "photos.pdf"
    _photo_doc(3).save(fn)
    w = A.MainWindow()
    w.show()
    w.open_file(str(fn))
    said = []
    monkeypatch.setattr(SA, "done", lambda win, text, path, folder=False: said.append((text, path)))
    w.said = said
    yield w
    w.dirty = False
    w.close()


def _save_to(monkeypatch, path):
    monkeypatch.setattr(A.QFileDialog, "getSaveFileName", lambda *a, **k: (str(path), ""))


def test_save_all_pages_as_tiff(win, tmp_path, monkeypatch):
    def run(dlg):
        dlg.fmt.setCurrentIndex(dlg.fmt.findData("tiff"))
        dlg.dpi.setCurrentIndex(dlg.dpi.findData(96))
        return QDialog.Accepted
    monkeypatch.setattr(SA.PicturesDialog, "exec", run)
    _save_to(monkeypatch, tmp_path / "out" / "pics")
    (tmp_path / "out").mkdir()
    SA.save_pictures(win)
    files = sorted(os.listdir(tmp_path / "out"))
    assert files == ["pics-01.tif", "pics-02.tif", "pics-03.tif"]
    img = QImage(str(tmp_path / "out" / "pics-02.tif"))
    assert abs(img.width() - 595 * 96 / 72) <= 1
    assert "3 pictures" in win.said[0][0]


def test_save_this_page_as_picture(win, tmp_path, monkeypatch):
    win.goto(1)
    monkeypatch.setattr(SA.PicturesDialog, "exec", lambda dlg: QDialog.Accepted)
    _save_to(monkeypatch, tmp_path / "one.jpg")
    SA.save_pictures(win, these=True)                             # right-click on a page
    assert os.listdir(tmp_path).count("one.jpg") == 1
    assert QImage(str(tmp_path / "one.jpg")).width() > 100


def test_save_as_text(win, tmp_path, monkeypatch):
    _save_to(monkeypatch, tmp_path / "words")
    SA.save_text(win)
    text = (tmp_path / "words.txt").read_text(encoding="utf-8-sig")
    assert text.split() == ["ទំព័រ", "1", "ទំព័រ", "2", "ទំព័រ", "3"]


def test_reduce_file_size(win, tmp_path, monkeypatch):
    monkeypatch.setattr(SA.ReduceDialog, "exec", lambda dlg: QDialog.Accepted)
    _save_to(monkeypatch, tmp_path / "smaller.pdf")
    SA.reduce_size(win)
    before = os.path.getsize(win.path)
    after = os.path.getsize(tmp_path / "smaller.pdf")
    assert after < before / 3 and "% smaller" in win.said[0][0]
    assert pymupdf.open(tmp_path / "smaller.pdf").page_count == 3
    assert not win.dirty and win.path.endswith("photos.pdf")      # the open document isn't changed


def test_the_open_file_is_never_overwritten(win, monkeypatch):
    monkeypatch.setattr(SA.ReduceDialog, "exec", lambda dlg: QDialog.Accepted)
    _save_to(monkeypatch, win.path)
    told = []
    monkeypatch.setattr(SA.QMessageBox, "information", lambda *a, **k: told.append(a[2]))
    size = os.path.getsize(win.path)
    SA.reduce_size(win)
    assert told and "Choose a new name" in told[0] and os.path.getsize(win.path) == size


def test_protect_open_and_keep_the_password(win, tmp_path, monkeypatch):
    def run(dlg):
        dlg.pw.setText("1234")
        dlg.pw2.setText("1234")
        dlg.copy_box.setChecked(False)
        return QDialog.Accepted
    monkeypatch.setattr(SA.PasswordDialog, "exec", run)
    _save_to(monkeypatch, tmp_path / "locked.pdf")
    SA.protect(win)
    doc = pymupdf.open(tmp_path / "locked.pdf")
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
    again = pymupdf.open(tmp_path / "locked.pdf")
    assert again.needs_pass and again.authenticate("1234") and not again.permissions & pymupdf.PDF_PERM_COPY
    # Remove Password
    monkeypatch.setattr(SA.QMessageBox, "question", lambda *a, **k: SA.QMessageBox.Yes)
    SA.unprotect(win)
    assert not pymupdf.open(tmp_path / "locked.pdf").needs_pass
    assert not win.unprotect_act.isEnabled() and "(protected)" not in win.windowTitle()


def test_a_protected_pdf_is_not_opened_without_its_password(qapp, tmp_path, monkeypatch):
    fn = tmp_path / "p.pdf"
    fn.write_bytes(E.protect(_photo_doc(1), "x"))
    monkeypatch.setattr(A.QInputDialog, "getText", lambda *a, **k: ("", False))   # Cancel
    w = A.MainWindow()
    w.open_file(str(fn))
    assert w.doc is None
    w.close()


def test_passwords_must_match(qapp, monkeypatch):
    told = []
    monkeypatch.setattr(SA.QMessageBox, "information", lambda *a, **k: told.append(a[2]))
    dlg = SA.PasswordDialog(None)
    dlg.pw.setText("a")
    dlg.pw2.setText("b")
    dlg.accept()
    assert dlg.result() != QDialog.Accepted and "different" in told[0]


def test_menus_offer_them(win):
    texts = [a.text() for a in win.other_menu.actions()]
    assert "Pictures (JPEG, PNG, TIFF)…" in texts and win.password_act.isEnabled()
    assert win.reduce_act.isEnabled() and win.other_menu.isEnabled()
    assert any(a and a.text() == "Save Page as Picture…" for a in win.page_acts)
