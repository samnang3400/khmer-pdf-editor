"""Reduce File Size: smaller files, text unharmed, and the window's flow."""
import os
import time

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QSettings  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from khmerpdf import app as A  # noqa: E402
from khmerpdf import compress as Z  # noqa: E402
from khmerpdf.compress_window import CompressDialog  # noqa: E402
from khmerpdf.engine import default_font, insert_khmer_text, text_lines  # noqa: E402
from tests.test_recover import LINES, _broken_pdf  # noqa: E402

OWN = "សួស្តីពិភពលោក ការសាកល្បង"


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


def _photo(w=2400, h=1600) -> bytes:
    """A colourful, detailed picture (compresses like a photo, not like a flat colour)."""
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), False)
    buf = bytearray(pix.samples_mv)
    state = 12345
    for i in range(0, len(buf), 3):
        state = (state * 1103515245 + 12345) & 0x7FFFFFFF
        px = i // 3
        buf[i], buf[i + 1], buf[i + 2] = (px % w) * 255 // w, (px // w) * 255 // h, state >> 23
    return pymupdf.Pixmap(pymupdf.csRGB, w, h, bytes(buf), False).tobytes("png")


@pytest.fixture(scope="module")
def sample() -> bytes:
    """Broken Khmer on page 1; a big photo and a line written by this app on page 2."""
    doc = _broken_pdf()
    page = doc.new_page()
    page.insert_image(pymupdf.Rect(50, 50, 545, 380), stream=_photo())   # ~350 dpi
    insert_khmer_text(page, pymupdf.Rect(50, 400, 545, 500), OWN, default_font(), 14)
    return doc.tobytes(garbage=3, deflate=True)


def _texts(data):
    doc = pymupdf.open(stream=data, filetype="pdf")
    return [ln.text for ln in text_lines(doc[0])], [ln.text for ln in text_lines(doc[1])]


def test_each_level_is_smaller_and_the_text_survives(sample):
    sizes = {}
    for lv in Z.LEVELS:
        out = Z.compress(sample, lv.key)
        sizes[lv.key] = len(out)
        assert _texts(out) == (LINES, [OWN])          # broken Khmer still recovered; own text intact
    assert sizes["small"] < sizes["medium"] < sizes["lossless"] < len(sample)
    assert sizes["small"] < len(sample) / 3


def test_lossless_keeps_the_picture_exactly(sample):
    def pixels(data):
        doc = pymupdf.open(stream=data, filetype="pdf")
        return pymupdf.Pixmap(doc, doc[1].get_images()[0][0]).samples
    assert pixels(Z.compress(sample, "lossless")) == pixels(sample)


def test_medium_lowers_the_picture_dpi(sample):
    doc = pymupdf.open(stream=Z.compress(sample, "medium"), filetype="pdf")
    info = doc[1].get_image_info()[0]
    dpi = info["width"] * 72 / (info["bbox"][2] - info["bbox"][0])
    assert 140 <= dpi <= 200                           # MuPDF halves (350 -> 175 dpi): close to 150


def test_grey_pictures(sample):
    doc = pymupdf.open(stream=Z.compress(sample, "medium", gray=True), filetype="pdf")
    pix = pymupdf.Pixmap(doc, doc[1].get_images()[0][0])
    assert pix.n == 1                                  # one channel: grey


def test_job_runs_in_a_helper_process(sample):
    job = Z.Job(sample, "small", False)
    assert job.proc is not None
    deadline = time.monotonic() + 60
    while (got := job.poll()) is None and time.monotonic() < deadline:
        time.sleep(0.05)
    assert got[0] == "ok" and len(got[1]) < len(sample) / 3
    assert not job.proc.is_alive()


def test_job_can_be_cancelled(sample):
    job = Z.Job(sample, "small", False)
    job.cancel()
    assert job.poll()[0] in ("cancelled", "ok") and not job.proc.is_alive()


def test_job_without_a_helper_runs_here(sample):
    job = Z.Job(sample, "lossless", False, use_process=False)
    assert job.proc is None and job.poll()[0] == "ok"


def test_human_sizes():
    assert Z.human(900) == "900 bytes"
    assert Z.human(1536) == "1.5 KB"
    assert Z.human(5 * 1024 * 1024) == "5.0 MB"


def _run(dlg, level, timeout=60):
    dlg.radios[level].setChecked(True)
    dlg.start()
    deadline = time.monotonic() + timeout
    while dlg.job is not None and time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.02)


def test_dialog_shows_the_saving_and_remembers_the_level(owner, sample, tmp_path):
    s = QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat, owner)
    dlg = CompressDialog(sample, len(sample), True, s, owner)
    assert dlg.level == "medium"                         # the recommended one by default
    _run(dlg, "small")
    assert "% smaller" in dlg.outcome.text() and dlg.use_btn.isVisibleTo(dlg)
    assert len(dlg.result) < len(sample) / 3
    dlg.radios["high"].setChecked(True)                  # a new choice: Reduce again
    assert dlg.reduce_btn.isVisibleTo(dlg) and not dlg.copy_btn.isVisibleTo(dlg)
    assert not dlg.gray.isEnabled() if dlg.level == "lossless" else dlg.gray.isEnabled()
    assert CompressDialog(sample, len(sample), True, s, owner).level == "small"


def test_dialog_says_when_it_cant_get_smaller(owner, tmp_path):
    tiny = Z.compress(_one_page(), "lossless")
    dlg = CompressDialog(tiny, len(tiny), False, QSettings(str(tmp_path / "s.ini"), QSettings.IniFormat, owner), owner)
    assert "no pictures" in dlg.note.text()
    _run(dlg, "lossless")
    assert "can't get smaller" in dlg.outcome.text() and not dlg.copy_btn.isVisibleTo(dlg)


def _one_page():
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 72), "hello")
    return doc.tobytes()


@pytest.fixture
def win(qapp, tmp_path, sample):
    fn = tmp_path / "big.pdf"
    fn.write_bytes(sample)
    w = A.MainWindow()
    w.show()
    w.open_file(str(fn))
    yield w
    w.dirty = False
    w.close()


def _choose(monkeypatch, action, level="small"):
    def exec_(dlg):
        _run(dlg, level)
        dlg.action = action if dlg.result else ""
        return 1
    monkeypatch.setattr(CompressDialog, "exec", exec_)


def test_window_saves_a_smaller_copy(win, tmp_path, monkeypatch, sample):
    _choose(monkeypatch, "copy")
    out = tmp_path / "small"
    seen = {}
    monkeypatch.setattr(A.QFileDialog, "getSaveFileName",
                        lambda parent, title, start, *a, **k: (seen.setdefault("start", start), (str(out), ""))[1])
    w = win
    assert "Reduce File Size…" in [a.text() for a in w.menuBar().actions()[0].menu().actions()]
    w.reduce_size()
    assert seen["start"].endswith("big (smaller).pdf")
    saved = tmp_path / "small.pdf"
    assert saved.stat().st_size < len(sample) / 3 and _texts(saved.read_bytes()) == (LINES, [OWN])
    assert not w.dirty and (tmp_path / "big.pdf").read_bytes() == sample   # the open file is untouched


def test_window_uses_it_in_the_document_and_undo_brings_it_back(win, monkeypatch, sample):
    _choose(monkeypatch, "use")
    w = win
    w.reduce_size()
    assert w.dirty and len(w.doc.tobytes(garbage=3, deflate=True)) < len(sample) / 3
    w.save()
    assert os.path.getsize(w.path) < len(sample) / 3                    # Save keeps it small
    w.undo()
    assert len(w.doc.tobytes(garbage=3, deflate=True)) > len(sample) * 0.9
