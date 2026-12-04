"""Combine files into a PDF, and pictures to PDF: the files, their order, the pages used and the new tab."""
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


# ---- pictures --------------------------------------------------------------
from khmerpdf import images as I  # noqa: E402


def _picture(tmp_path, name, w=300, h=200, turn=None):
    """Left half red, right half blue; `turn` writes an EXIF orientation (JPEG)."""
    from PySide6.QtGui import QColor, QImage, QImageIOHandler, QImageWriter, QPainter
    img = QImage(w, h, QImage.Format_RGB32)
    img.fill(QColor("blue"))
    p = QPainter(img)
    p.fillRect(0, 0, w // 2, h, QColor("red"))
    p.end()
    path = str(tmp_path / name)
    wr = QImageWriter(path)
    if turn:
        wr.setTransformation(getattr(QImageIOHandler.Transformation, turn))
    assert wr.write(img), wr.errorString()
    return path


def _two_page_tiff(path):
    """An uncompressed 2-page RGB TIFF (Qt can read but not write several pages)."""
    import struct
    pages = [(40, 20, b"\xff\x00\x00"), (20, 40, b"\x00\x00\xff")]  # red landscape, blue portrait
    out, offset = bytearray(b"II*\x00\x00\x00\x00\x00"), 8
    ifd_at = []
    for w, h, rgb in pages:
        data = rgb * (w * h)
        data_at = len(out)
        out += data
        bps_at = len(out)
        out += struct.pack("<3H", 8, 8, 8)
        ifd_at.append(len(out))
        tags = [(256, 3, 1, w), (257, 3, 1, h), (258, 3, 3, bps_at), (259, 3, 1, 1), (262, 3, 1, 2),
                (273, 4, 1, data_at), (277, 3, 1, 3), (278, 3, 1, h), (279, 4, 1, len(data))]
        out += struct.pack("<H", len(tags))
        for t in tags:
            out += struct.pack("<HHII", *t)
        out += b"\x00\x00\x00\x00"  # next IFD, filled below
    struct.pack_into("<I", out, 4, ifd_at[0])
    struct.pack_into("<I", out, ifd_at[0] + 2 + 9 * 12, ifd_at[1])
    open(path, "wb").write(out)
    return str(path)


def _colour(page, fx, fy):
    pix = page.get_pixmap(dpi=36)
    return pix.pixel(int(fx * pix.width), int(fy * pix.height))


def _red(c):
    return c[0] > 200 and c[2] < 60


def test_picture_on_a4_turned_to_suit_it(qapp, tmp_path):
    doc = I.to_pdf([_picture(tmp_path, "wide.png")])           # landscape picture: landscape A4
    page = doc[0]
    assert round(page.rect.width) == 842 and round(page.rect.height) == 595
    assert _red(_colour(page, .2, .5)) and not _red(_colour(page, .8, .5))
    tall = I.to_pdf([_picture(tmp_path, "tall.png", 200, 300)], "Letter")[0]
    assert (tall.rect.width, tall.rect.height) == (612, 792)


def test_picture_size_page(qapp, tmp_path):
    page = I.to_pdf([_picture(tmp_path, "p.png")], "Picture size")[0]
    assert abs(page.rect.width - 300 * 72 / 96) < 1 and abs(page.rect.height - 200 * 72 / 96) < 1


def test_phone_photo_comes_out_the_right_way_up(qapp, tmp_path):
    path = _picture(tmp_path, "photo.jpg", turn="TransformationRotate90")   # taken holding the phone upright
    fr = I.frames(path)[0]
    assert (fr.width, fr.height) == (200, 300) and fr.data == open(path, "rb").read()   # stored as it is
    page = I.to_pdf([path])[0]
    assert page.rect.height > page.rect.width                  # portrait A4
    assert _red(_colour(page, .5, .3)) and not _red(_colour(page, .5, .7))   # turned clockwise: red on top


def test_every_page_of_a_tiff_and_webp(qapp, tmp_path):
    doc = I.to_pdf([_two_page_tiff(tmp_path / "scan.tif"), _picture(tmp_path, "w.webp")])
    assert doc.page_count == 3
    assert doc[0].rect.width > doc[0].rect.height and _red(_colour(doc[0], .5, .5))
    assert doc[1].rect.height > doc[1].rect.width and not _red(_colour(doc[1], .5, .5))


def test_unreadable_pictures(qapp, tmp_path):
    heic = tmp_path / "IMG_0001.heic"
    heic.write_bytes(b"\x00\x00\x00\x18ftypheic" + b"\x00" * 50)
    with pytest.raises(ValueError, match="HEIC.*JPEG"):
        I.frames(str(heic))
    bad = tmp_path / "bad.png"
    bad.write_bytes(b"not a picture")
    with pytest.raises(ValueError, match="bad.png"):
        I.frames(str(bad))


def test_combine_pictures_and_pdfs(qapp, tmp_path):
    dlg = C.CombineDialog()
    assert not dlg.page_box.isVisibleTo(dlg)                   # no pictures yet: no page size choice
    dlg.add_files([_pdf(tmp_path, "a", 1), _two_page_tiff(tmp_path / "scan.tif"), _picture(tmp_path, "p.jpg")])
    assert [it.text(C.COUNT) for it in dlg.items()] == ["1", "2", "1"]
    assert dlg.page_box.isVisibleTo(dlg)
    dlg.items()[1].setText(C.USE, "2")                         # only the scan's second page
    dlg.page_box.setCurrentText("Letter")
    dlg.accept()
    out = dlg.result
    assert out.page_count == 3 and _labels(out)[0] == "a-1"
    assert (out[1].rect.width, out[1].rect.height) == (612, 792) and not _red(_colour(out[1], .5, .5))
    assert C.picture_page() == "Letter"                        # remembered for next time
    C.set_picture_page("A4")


def test_open_and_insert_a_picture(qapp, tmp_path, monkeypatch):
    from khmerpdf import app as A
    w = A.MainWindow()
    w.show()
    pic = _picture(tmp_path, "receipt.jpg")
    w.open_file(pic)
    assert w.path is None and w.dirty and w.doc.page_count == 1
    assert w.tab_bar.tabText(w.tab_bar.currentIndex()) == "• receipt.pdf"
    assert w.untitled == str(tmp_path / "receipt.pdf")         # Save suggests it next to the picture
    monkeypatch.setattr(A.QFileDialog, "getOpenFileNames", lambda *a, **k: ([_picture(tmp_path, "more.png")], ""))
    w.insert_from_pdf()
    assert w.doc.page_count == 2
    for _ in range(w.tab_bar.count()):
        w.dirty = False
        w.close_tab(0)
    w.close()
