"""Pages read in helper processes (khmerpdf/helpers.py, pagework.py), so heavy pages don't freeze the window."""
import os
import time

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtWidgets import QApplication  # noqa: E402

from khmerpdf import app as A  # noqa: E402
from khmerpdf import helpers as HP  # noqa: E402
from khmerpdf import pagework as PW  # noqa: E402
from khmerpdf.engine import insert_khmer_text  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtCore import QStandardPaths
    QStandardPaths.setTestModeEnabled(True)
    return QApplication.instance() or QApplication([])


def _doc(n=3):
    doc = pymupdf.open()
    for i in range(n):
        page = doc.new_page()
        insert_khmer_text(page, pymupdf.Rect(50, 50, 500, 100), f"ទំព័រ {i + 1}", wrap_text=False)
    return doc


def _until(cond, seconds=30):
    end = time.monotonic() + seconds
    while not cond() and time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.01)
    return cond()


def test_the_helper_reads_a_page_like_the_window_would(qapp):
    doc = _doc()
    h = HP.helper("page")
    assert h.usable()
    rid = h.request(doc, "page", 1, 1.5, analyse=True)
    msg = h.wait(rid, 30)
    assert msg["n"] == 1 and msg["key"] == HP.token(doc)
    w, hgt, _, data = msg["picture"]
    assert abs(w - doc[1].rect.width * 1.5) <= 1 and abs(hgt - doc[1].rect.height * 1.5) <= 1 and data
    lines, paras, pics, annots, fields = msg["analysis"]
    assert [ln.text for ln in lines] == [ln.text for ln in PW.analyse(doc[1])[0]] == ["ទំព័រ 2"]


def test_a_changed_document_is_sent_again(qapp):
    doc = _doc(1)
    h = HP.helper("page")
    h.wait(h.request(doc, "page", 0, 1, analyse=True), 30)
    HP.changed(doc)
    insert_khmer_text(doc[0], pymupdf.Rect(50, 300, 500, 350), "ថ្មី", wrap_text=False)
    msg = h.wait(h.request(doc, "page", 0, 1, analyse=True), 30)
    assert [ln.text for ln in msg["analysis"][0]] == ["ទំព័រ 1", "ថ្មី"]


def test_only_the_newest_page_is_read(qapp):
    doc = _doc(5)
    h = HP.helper("page")
    rids = [h.request(doc, "page", n, 1, analyse=True) for n in range(5)]
    last = h.wait(rids[-1], 30)
    assert last["n"] == 4
    others = [h.wait(r, 5) for r in rids[:-1]]
    assert any(m and m.get("skipped") for m in others)       # the window had moved on from them


def test_a_heavy_page_shows_first_and_is_read_after(qapp, monkeypatch, tmp_path):
    monkeypatch.setattr(A, "PAGE_WAIT", 0)                   # as if the page were too slow to wait for
    doc = _doc(2)
    fn = tmp_path / "doc.pdf"
    doc.save(fn)
    w = A.MainWindow()
    w.show()
    w.open_file(str(fn))
    assert w.canvas.loading and not w.canvas.lines             # the picture (or thumbnail) first
    assert _until(lambda: not w.canvas.loading)
    assert [ln.text for ln in w.canvas.lines] == ["ទំព័រ 1"]
    w.goto(1)                                                  # another page: read again
    assert _until(lambda: not w.canvas.loading and w.canvas.lines and w.canvas.lines[0].text == "ទំព័រ 2")
    w.goto(0)                                                  # read before: at once, from memory
    assert not w.canvas.loading and w.canvas.lines[0].text == "ទំព័រ 1"
    w.dirty = False
    w.close()


def test_thumbnails_are_drawn_by_the_helper(qapp, tmp_path):
    doc = pymupdf.open()
    for _ in range(3):
        page = doc.new_page()
        page.draw_rect(page.rect, color=None, fill=(1, 0, 0))
    fn = tmp_path / "red.pdf"
    doc.save(fn)
    w = A.MainWindow()
    w.show()
    w.open_file(str(fn))

    def red(n):
        img = w.thumbs.item(n).icon().pixmap(40, 56).toImage()
        c = img.pixelColor(img.width() // 2, img.height() // 2)
        return c.red() > 200 and c.green() < 80
    assert _until(lambda: all(red(n) for n in range(3)))
    w.dirty = False
    w.close()


def test_the_window_reads_pages_itself_without_helpers(qapp, monkeypatch, tmp_path):
    monkeypatch.setenv("KHMERPDF_NO_HELPERS", "1")
    dead = HP.Helper("page")                                   # a helper that couldn't start
    assert not dead.usable() and dead.request(_doc(), "page", 0, 1) is None
    monkeypatch.setitem(HP._helpers, "page", dead)
    monkeypatch.setitem(HP._helpers, "thumbs", HP.Helper("thumbs"))
    fn = tmp_path / "doc.pdf"
    _doc(2).save(fn)
    w = A.MainWindow()
    w.show()
    w.open_file(str(fn))
    assert not w.canvas.loading and w.canvas.lines[0].text == "ទំព័រ 1"
    w.dirty = False
    w.close()


def test_a_helper_that_stops_is_replaced(qapp, monkeypatch, tmp_path):
    monkeypatch.setattr(A, "PAGE_WAIT", 0)
    monkeypatch.setattr(HP, "RESTART_AFTER", 0.0)
    h = HP.helper("page")
    assert h.usable()
    fn = tmp_path / "doc.pdf"
    _doc(2).save(fn)
    w = A.MainWindow()
    w.show()
    h.proc.kill()                                              # it stops (crash, killed...)
    w.open_file(str(fn))
    assert _until(lambda: not w.canvas.loading)                # the window reads the page itself
    assert w.canvas.lines[0].text == "ទំព័រ 1"
    assert _until(lambda: h.usable(), 10)                      # and a new helper starts
    w.dirty = False
    w.close()
