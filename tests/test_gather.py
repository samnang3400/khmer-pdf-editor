"""Right-click → Combine into PDF: the arguments, and gathering the files that
Windows Explorer hands to one copy of the app per selected file."""
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtNetwork")
from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication, QDialog  # noqa: E402

from khmerpdf import gather as G  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtCore import QStandardPaths
    QStandardPaths.setTestModeEnabled(True)
    return QApplication.instance() or QApplication([])


def _files(tmp_path, *names):
    out = []
    for n in names:
        (tmp_path / n).write_bytes(b"x")
        out.append(str(tmp_path / n))
    return out


def test_parse_args(tmp_path):
    a, b = _files(tmp_path, "a.pdf", "b.jpg")
    assert G.parse_args(["--combine", a, b]) == (True, [a, b])
    assert G.parse_args([a, str(tmp_path / "missing.pdf"), "--other"]) == (False, [a])


def test_natural_order():
    names = ["scan 10.jpg", "Scan 2.jpg", "scan 1.jpg", "cover.pdf"]
    assert sorted(names, key=G.natural) == ["cover.pdf", "scan 1.jpg", "Scan 2.jpg", "scan 10.jpg"]


def test_one_collector_at_a_time():
    name = f"khmerpdf-test-{uuid.uuid4().hex[:8]}"
    first = G.lock(name)
    assert first is not None and G.lock(name) is None
    first.unlock()
    again = G.lock(name)
    assert again is not None
    again.unlock()


ROOT = str(Path(__file__).resolve().parents[1])
SEND = "import sys; from khmerpdf import gather as G; sys.exit(0 if G.send(sys.argv[2:], sys.argv[1], 5000) else 1)"


def _collect(first, sends, name, quiet_ms=3000):
    """A collector here; each send from its own process, as the app's other copies do (no Qt app there)."""
    got = []
    c = G.Collector(first, None, name=name, quiet_ms=quiet_ms, longest_ms=15000)
    loop = QEventLoop()
    c.done.connect(lambda files: (got.extend(files), loop.quit()))
    env = dict(os.environ, PYTHONPATH=ROOT)
    procs = [subprocess.Popen([sys.executable, "-c", SEND, name, *s], env=env) for s in sends]
    guard = QTimer(singleShot=True)                               # (stopped below: it mustn't outlive the loop)
    guard.timeout.connect(loop.quit)
    guard.start(20000)
    loop.exec()
    guard.stop()
    return got, [p.wait(20) == 0 for p in procs]


def test_explorer_copies_are_gathered_by_name(qapp, tmp_path):
    a, b, c = _files(tmp_path, "page 10.jpg", "page 9.jpg", "cover.pdf")
    got, sent = _collect([a], [[b], [c]], f"khmerpdf-test-{uuid.uuid4().hex[:8]}")
    assert sent == [True, True]
    assert got == [c, b, a]                                   # cover, page 9, page 10


def test_a_batch_keeps_its_order(qapp, tmp_path):
    a, b = _files(tmp_path, "z.pdf", "a.pdf")
    got, _ = _collect([a, b], [], f"khmerpdf-test-{uuid.uuid4().hex[:8]}", quiet_ms=100)
    assert got == [a, b]


def test_nobody_collecting(qapp):
    assert G.send(["x.pdf"], f"khmerpdf-test-{uuid.uuid4().hex[:8]}", wait_ms=300) is False


def test_the_window_opens_combine_with_the_files(qapp, tmp_path, monkeypatch):
    import pymupdf
    from khmerpdf import app as A
    from khmerpdf import combine as C
    paths = []
    for n in ("one", "two"):
        d = pymupdf.open()
        d.new_page()
        d.save(tmp_path / f"{n}.pdf")
        paths.append(str(tmp_path / f"{n}.pdf"))
    seen = []

    def run(dlg):
        seen.extend(it.text(C.FILE) for it in dlg.items())
        return QDialog.Rejected
    monkeypatch.setattr(C.CombineDialog, "exec", run)
    w = A.MainWindow()
    w.combine_pdfs(paths)
    assert seen == ["one.pdf", "two.pdf"]
    w.close()
