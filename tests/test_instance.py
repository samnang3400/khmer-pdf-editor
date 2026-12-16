"""One window: a file opened while the app runs becomes a tab in the running window."""
import os
import subprocess
import sys
import uuid
from pathlib import Path

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtNetwork")
from PySide6.QtCore import QEventLoop, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from khmerpdf import instance as IN  # noqa: E402

ROOT = str(Path(__file__).resolve().parents[1])
SEND = ("import sys; from khmerpdf import instance as IN; "
        "sys.exit(0 if IN.hand_over(sys.argv[2:], sys.argv[1], 8000) else 1)")


@pytest.fixture(scope="module")
def qapp():
    from PySide6.QtCore import QStandardPaths
    QStandardPaths.setTestModeEnabled(True)
    return QApplication.instance() or QApplication([])


def test_one_running_copy_at_a_time():
    name = f"khmerpdf-test-{uuid.uuid4().hex[:8]}"
    first = IN.lock(name)
    assert first is not None and IN.lock(name) is None
    first.unlock()
    again = IN.lock(name)
    assert again is not None
    again.unlock()


def _hand_over(name, *args):
    """Another copy of the app (its own process, as from the file manager) hands over files."""
    env = dict(os.environ, PYTHONPATH=ROOT)
    return subprocess.Popen([sys.executable, "-c", SEND, name, *args], env=env, cwd=args[0] if args else None)


def test_files_are_handed_to_the_running_copy(qapp, tmp_path):
    name = f"khmerpdf-test-{uuid.uuid4().hex[:8]}"
    (tmp_path / "a.pdf").write_bytes(b"x")
    got = []
    listener = IN.Listener(name)
    loop = QEventLoop()
    listener.opened.connect(lambda files: (got.append(files), loop.quit() if len(got) == 2 else None))
    p1 = _hand_over(name, str(tmp_path), "a.pdf")                 # (a relative path: made absolute)
    p2 = _hand_over(name)                                         # no file: just come to the front
    guard = QTimer(singleShot=True)                               # (stopped below: it mustn't outlive the loop)
    guard.timeout.connect(loop.quit)
    guard.start(20000)
    loop.exec()
    guard.stop()
    listener.close()
    assert p1.wait(20) == 0 and p2.wait(20) == 0
    assert sorted(got, key=len) == [[], [str(tmp_path), str(tmp_path / "a.pdf")]]


def test_nobody_running(qapp):
    assert not IN.hand_over(["x.pdf"], f"khmerpdf-test-{uuid.uuid4().hex[:8]}", 300)


def test_the_window_opens_handed_files_as_tabs(qapp, tmp_path):
    from khmerpdf import app as A
    paths = []
    for n in ("one", "two"):
        d = pymupdf.open()
        d.new_page()
        d.save(tmp_path / f"{n}.pdf")
        paths.append(str(tmp_path / f"{n}.pdf"))
    w = A.MainWindow()
    w.show()
    w.bring_files(paths + [str(tmp_path)])                        # (a folder is ignored)
    assert w.tab_bar.count() == 2 and w.path == paths[1]
    w.bring_files([paths[0]])                                     # already open: its tab is shown
    assert w.tab_bar.count() == 2 and w.path == paths[0]
    w.close()


def test_full_screen_and_back(qapp):
    from khmerpdf import app as A
    w = A.MainWindow()
    w.showMaximized()
    w.toggle_full_screen()
    assert w.isFullScreen()
    w.toggle_full_screen()
    assert not w.isFullScreen()
    w.close()
