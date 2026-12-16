"""Page numbers, watermark, split into files, and right-click → Reduce file size."""
import os
import random

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from khmerpdf import app as A  # noqa: E402
from khmerpdf import pagetools as PT  # noqa: E402
from khmerpdf import reduce_files as RF  # noqa: E402
from khmerpdf import stamps as ST  # noqa: E402
from khmerpdf.engine import insert_khmer_text  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtCore import QStandardPaths
    QStandardPaths.setTestModeEnabled(True)
    return QApplication.instance() or QApplication([])


def _doc(n=4):
    doc = pymupdf.open()
    for i in range(n):
        insert_khmer_text(doc.new_page(), pymupdf.Rect(50, 50, 500, 100), f"ទំព័រ {i + 1}", wrap_text=False)
    return doc


def test_number_styles():
    assert ST.khmer_number(2026) == "២០២៦"
    assert ST.number_text("khmer", 3, 10) == "៣"
    assert ST.number_text("khmer_of", 3, 10) == "ទំព័រ ៣ នៃ ១០"
    assert ST.number_text("page_of", 3, 10) == "Page 3 of 10"


def test_page_numbers_are_text_where_asked():
    from khmerpdf.engine import text_lines
    doc = _doc(4)
    ST.add_page_numbers(doc, [1, 2, 3], "khmer_of", "bottom-right", start=1)   # the cover left out
    assert [ln.text for ln in text_lines(doc[0])] == ["ទំព័រ 1"]
    lines = {ln.text: ln for ln in text_lines(doc[2])}
    num = lines["ទំព័រ ២ នៃ ៣"]
    assert num.rect.y0 > doc[2].rect.height * 0.9 and num.rect.x1 > doc[2].rect.width * 0.8


def test_page_numbers_on_a_turned_page_stand_upright():
    doc = _doc(1)
    doc[0].set_rotation(90)
    ST.add_page_numbers(doc, [0], "arabic", "bottom-center", start=7)
    shown = doc[0].rect                                                       # landscape as shown
    words = [w for w in doc[0].get_text("words") if w[4] == "7"]
    assert words
    r = pymupdf.Rect(words[0][:4]) * doc[0].rotation_matrix               # where it is as shown
    assert r.y0 > shown.height * 0.85 and abs((r.x0 + r.x1) / 2 - shown.width / 2) < 40


def _red_share(page) -> float:
    pix = page.get_pixmap(dpi=30)
    s = pix.samples
    px = [(s[i], s[i + 1], s[i + 2]) for i in range(0, len(s), 3)]
    return sum(1 for r, g, b in px if r > 200 and g < 190 and b < 190) / len(px)


def test_watermark_is_drawn_see_through_on_each_page():
    doc = _doc(3)
    src = ST.watermark_source("សម្ងាត់ DRAFT", size=80, color=(0.9, 0.1, 0.1), opacity=0.4)
    ST.add_watermark(doc, [0, 2], src, angle=45)
    assert _red_share(doc[0]) > 0.01 and _red_share(doc[2]) > 0.01 and _red_share(doc[1]) == 0
    pix = doc[0].get_pixmap(dpi=30)
    reds = [pix.samples[i] - pix.samples[i + 1] for i in range(0, len(pix.samples), 3)]
    assert max(reds) < 200                                                    # pale: see-through, not solid


def test_watermark_picture():
    pix = pymupdf.Pixmap(pymupdf.csRGB, 200, 100, bytes([230, 20, 20]) * 20000, False)
    src = ST.watermark_source(image=pix.tobytes("png"), opacity=0.8)
    doc = _doc(1)
    ST.add_watermark(doc, [0], src, angle=0, fill=0.5)
    assert _red_share(doc[0]) > 0.02


def test_split_groups():
    assert PT.split_groups("every", 5, every=2) == [[0, 1], [2, 3], [4]]
    assert PT.split_groups("ranges", 10, ranges="1-3, 4-8; 9-") == [[0, 1, 2], [3, 4, 5, 6, 7], [8, 9]]
    with pytest.raises(ValueError):
        PT.split_groups("ranges", 3, ranges="2-9")


# ---- in the window ---------------------------------------------------------------
@pytest.fixture
def win(qapp, tmp_path):
    fn = tmp_path / "doc.pdf"
    _doc(4).save(fn)
    w = A.MainWindow()
    w.show()
    w.open_file(str(fn))
    yield w
    w.dirty = False
    w.close()


def test_page_numbers_then_undo(win, monkeypatch):
    def run(dlg):
        dlg.style.setCurrentIndex(dlg.style.findData("arabic"))
        dlg.start.setValue(7)
        dlg.which.range_btn.setChecked(True)
        dlg.which.range_box.setText("2-")
        return QDialog.Accepted
    monkeypatch.setattr(PT.PageNumbersDialog, "exec", run)
    PT.page_numbers(win)
    assert win.dirty and "7" in win.doc[1].get_text().split() and "9" in win.doc[3].get_text().split()
    assert not {"6", "7"} & set(win.doc[0].get_text().split())
    win.undo()
    assert "7" not in win.doc[1].get_text().split()


def test_watermark_from_the_window(win, monkeypatch):
    def run(dlg):
        dlg.text_box.setText("COPY")
        dlg.color.setCurrentIndex(1)
        dlg.opacity.setValue(60)
        return QDialog.Accepted
    monkeypatch.setattr(PT.WatermarkDialog, "exec", run)
    PT.watermark(win)
    assert all(_red_share(win.doc[i]) > 0.005 for i in range(4))


def test_split_into_files(win, tmp_path, monkeypatch):
    out = tmp_path / "parts"
    out.mkdir()
    def run(dlg):
        dlg.every.setValue(3)
        return QDialog.Accepted
    monkeypatch.setattr(PT.SplitDialog, "exec", run)
    monkeypatch.setattr(PT.QFileDialog, "getExistingDirectory", lambda *a, **k: str(out))
    said = []
    monkeypatch.setattr(PT, "done", lambda win, text, path, folder=False: said.append(text))
    PT.split(win)
    assert sorted(os.listdir(out)) == ["doc (pages 1-3).pdf", "doc (pages 4).pdf"]
    assert pymupdf.open(stream=(out / "doc (pages 1-3).pdf").read_bytes(), filetype="pdf").page_count == 3 and said


def test_reduce_files_from_the_file_manager(qapp, tmp_path):
    rnd = random.Random(1)
    paths = []
    for name in ("big", "plain"):
        doc = _doc(1)
        if name == "big":
            pix = pymupdf.Pixmap(pymupdf.csRGB, 1200, 1200, rnd.randbytes(1200 * 1200 * 3), False)
            doc[0].insert_image(pymupdf.Rect(100, 150, 300, 350), stream=pix.tobytes("png"))
        doc.save(tmp_path / f"{name}.pdf", garbage=4, deflate=True, use_objstms=1)
        paths.append(str(tmp_path / f"{name}.pdf"))
    dlg = RF.ReduceFilesDialog(paths)
    dlg.run()
    assert (tmp_path / "big (smaller).pdf").exists() and not (tmp_path / "plain (smaller).pdf").exists()
    assert os.path.getsize(tmp_path / "big (smaller).pdf") < os.path.getsize(tmp_path / "big.pdf") / 3
    assert "% smaller" in dlg.rows[0].text() and "already" in dlg.rows[1].text()


def test_menus_offer_page_tools(win):
    texts = [a.text() for a in win.pages_menu.actions()]
    assert {"Page Numbers…", "Watermark…", "Split into Files…"} <= set(texts)
    assert win.numbers_act.isEnabled()
