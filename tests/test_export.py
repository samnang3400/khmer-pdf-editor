"""Save As Picture or Text: pictures, SVG and text, and the window's flow."""
import os
from pathlib import Path

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtGui import QImage, QImageReader  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from khmerpdf import app as A  # noqa: E402
from khmerpdf import export as X  # noqa: E402
from tests.test_recover import LINES, _broken_pdf  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtCore import QStandardPaths
    QStandardPaths.setTestModeEnabled(True)
    return QApplication.instance() or QApplication([])


@pytest.fixture
def owner(qapp):
    """Parent for the dialogs and settings a test makes, deleted at its end: left to
    Python's garbage collector, they'd be deleted after Qt has shut down (a crash at exit)."""
    import shiboken6
    from PySide6.QtWidgets import QWidget
    w = QWidget()
    yield w
    shiboken6.delete(w)


def _red_box_doc(pages=1):
    doc = pymupdf.open()
    for _ in range(pages):
        p = doc.new_page(width=200, height=100)
        p.draw_rect(pymupdf.Rect(0, 0, 100, 100), color=None, fill=(1, 0, 0))
    return doc


@pytest.mark.parametrize("key", ["png", "jpg", "webp", "tiff", "bmp"])
def test_page_as_picture_has_the_size_and_dpi_asked(qapp, tmp_path, key):
    out = tmp_path / f"p.{key}"
    X.save_page(_red_box_doc()[0], str(out), X.BY_KEY[key], dpi=144, quality=90)
    img = QImage(str(out))
    assert (img.width(), img.height()) == (400, 200)          # 200 x 100 pt at 2 px/pt
    r, g, b = img.pixelColor(50, 100).getRgb()[:3]
    assert r > 200 and g < 60 and b < 60                       # the red half
    assert img.pixelColor(350, 100).lightness() > 240          # the white half
    if key != "webp":                                          # Qt's WebP writer keeps no dpi
        assert round(img.dotsPerMeterX() * 0.0254) == 144
    assert not [f for f in os.listdir(tmp_path) if f != out.name]  # no temporary file left


def test_huge_page_is_drawn_at_a_lower_dpi(qapp):
    doc = pymupdf.open()
    page = doc.new_page(width=3370, height=4768)                # A0 poster
    d = X.fitting_dpi(page, 600)
    w, h = X.pixel_size(page, d)
    assert d < 600 and w * h <= X.MAX_PIXELS * 1.01
    assert X.fitting_dpi(doc.new_page(), 300) == 300            # A4 at 300 dpi is fine


def test_svg_is_vector_with_the_khmer_drawn(qapp, tmp_path):
    out = tmp_path / "p.svg"
    X.save_page(_broken_pdf()[0], str(out), X.BY_KEY["svg"])
    svg = out.read_text(encoding="utf-8")
    assert svg.startswith("<svg") or "<svg" in svg[:300]
    assert "<path" in svg and "<text" not in svg               # glyphs as shapes: right in every viewer


def test_text_is_the_recovered_unicode_khmer(qapp, tmp_path):
    out = tmp_path / "t.txt"
    X.save_text(_broken_pdf(), [0], str(out))
    raw = out.read_bytes()
    assert raw.startswith(b"\xef\xbb\xbf")                     # BOM: Notepad and Word see UTF-8
    text = raw.decode("utf-8-sig")
    for line in LINES:
        assert line in text.replace("\r\n", "\n").replace("\n", "")
    assert "Page" not in text                                   # one page: no headings


def test_text_of_several_pages_has_page_headings(qapp, tmp_path):
    doc = pymupdf.open()
    for t in ("first", "second"):
        doc.new_page().insert_text((72, 72), f"The {t} page")
    out = tmp_path / "t.txt"
    X.save_text(doc, [1, 0], str(out))
    text = out.read_text(encoding="utf-8-sig")
    assert text.index("Page 2") < text.index("second") < text.index("Page 1") < text.index("first")


def test_file_names_number_the_pages():
    base = str(Path("x", "a.png"))
    assert X.file_names(base, [3], 12) == [base]
    assert X.file_names(base, [0, 9], 12) == [str(Path("x", "a-01.png")), str(Path("x", "a-10.png"))]


def test_formats_offered_are_ones_qt_can_write(qapp):
    can = {bytes(f).decode() for f in QImageReader.supportedImageFormats()}
    keys = [f.key for f in X.available()]
    assert "png" in keys and "svg" in keys and "txt" in keys
    assert all(not f.qt or f.qt in can for f in X.available())


def test_dialog_pages_and_remembered_choices(owner, tmp_path):
    s = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat, owner)
    doc = _red_box_doc(5)
    dlg = X.ExportDialog(doc, 2, [0, 1, 3], s, owner)
    assert dlg.sel_btn.isChecked() and dlg.pages() == [0, 1, 3]
    dlg.cur_btn.setChecked(True)
    assert dlg.pages() == [2]
    dlg.range_edit.setText("៤-៥")                                # Khmer digits work, as in Print
    dlg.range_btn.setChecked(True)
    assert dlg.pages() == [3, 4]
    dlg.range_edit.setText("9")
    dlg._update()
    assert dlg.pages() == [] and not dlg.buttons.button(dlg.buttons.StandardButton.Save).isEnabled()
    dlg.all_btn.setChecked(True)
    dlg.format_box.setCurrentIndex(dlg.format_box.findData("jpg"))
    dlg.dpi_box.setValue(300)
    assert dlg.quality_w.isEnabled() and dlg.dpi_w.isEnabled()
    dlg._accept()
    again = X.ExportDialog(doc, 0, [0], s, owner)
    assert again.format.key == "jpg" and again.dpi == 300
    again.format_box.setCurrentIndex(again.format_box.findData("txt"))
    assert not again.dpi_w.isEnabled() and not again.quality_w.isEnabled()


def _window(tmp_path, pages):
    fn = tmp_path / "doc.pdf"
    _red_box_doc(pages).save(fn)
    w = A.MainWindow()
    w.show()
    w.open_file(str(fn))
    return w


def _choose(monkeypatch, key, pages, save_to):
    def exec_(dlg):
        dlg.format_box.setCurrentIndex(dlg.format_box.findData(key))
        dlg.range_edit.setText(pages)
        dlg.range_btn.setChecked(True)
        dlg.dpi_box.setValue(72)
        return QDialog.Accepted
    monkeypatch.setattr(X.ExportDialog, "exec", exec_)
    seen = {}

    def ask(parent, title, start, *a, **k):
        seen["start"] = start
        return str(save_to), ""
    monkeypatch.setattr(A.QFileDialog, "getSaveFileName", ask)
    return seen


def test_window_saves_several_pages_as_numbered_pictures(qapp, tmp_path, monkeypatch):
    w = _window(tmp_path, 3)
    try:
        assert "Save As Picture or Text…" in [a.text() for a in w.menuBar().actions()[0].menu().actions()]
        seen = _choose(monkeypatch, "png", "1, 3", tmp_path / "out")   # no extension typed
        w.save_as_picture()
        assert Path(seen["start"]).name == "doc.png"
        assert sorted(p.name for p in tmp_path.glob("out-*.png")) == ["out-1.png", "out-3.png"]
        assert QImage(str(tmp_path / "out-3.png")).width() == 200
        assert not w.dirty                                        # saving a copy doesn't change the PDF
    finally:
        w.close()


def test_window_saves_one_page_under_the_name_given(qapp, tmp_path, monkeypatch):
    w = _window(tmp_path, 3)
    try:
        seen = _choose(monkeypatch, "jpg", "2", tmp_path / "one.jpeg")
        w.save_as_picture()
        assert Path(seen["start"]).name == "doc (page 2).jpg"
        assert QImage(str(tmp_path / "one.jpeg")).width() == 200
        assert not list(tmp_path.glob("one.jpeg.jpg"))
    finally:
        w.close()


def test_window_asks_before_replacing_numbered_files(qapp, tmp_path, monkeypatch):
    w = _window(tmp_path, 2)
    try:
        (tmp_path / "out-1.png").write_bytes(b"old")
        _choose(monkeypatch, "png", "1-2", tmp_path / "out.png")
        monkeypatch.setattr(A.QMessageBox, "question", lambda *a, **k: A.QMessageBox.Cancel)
        w.save_as_picture()
        assert (tmp_path / "out-1.png").read_bytes() == b"old" and not (tmp_path / "out-2.png").exists()
        monkeypatch.setattr(A.QMessageBox, "question", lambda *a, **k: A.QMessageBox.Yes)
        w.save_as_picture()
        assert QImage(str(tmp_path / "out-1.png")).width() == 200 and (tmp_path / "out-2.png").exists()
    finally:
        w.close()
