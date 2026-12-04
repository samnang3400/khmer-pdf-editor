"""The print dialog: page ranges, settings and its preview."""
import os

import pymupdf
import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6.QtPrintSupport")
from PySide6.QtCore import QRectF  # noqa: E402
from PySide6.QtPrintSupport import QPrinter  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from khmerpdf import printing as PR  # noqa: E402


@pytest.fixture(scope="module")
def qapp():
    return QApplication.instance() or QApplication([])


def _doc():
    doc = pymupdf.open()
    for i in range(5):
        page = doc.new_page(width=842, height=595) if i == 2 else doc.new_page()  # page 3 is landscape
        page.draw_rect(page.rect + (40, 40, -40, -40), color=(1, 0, 0), fill=(1, 0, 0))  # red
    return doc


def _pdf_printer(tmp_path):
    pr = QPrinter(QPrinter.PrinterMode.HighResolution)
    pr.setOutputFormat(QPrinter.OutputFormat.PdfFormat)
    pr.setOutputFileName(str(tmp_path / "out.pdf"))
    pr.setResolution(72)
    return pr


@pytest.mark.parametrize("text,pages", [("1-3, 5", [0, 1, 2, 4]), ("២-៣", [1, 2]), ("4-", [3, 4]), ("-2", [0, 1]),
                                        ("3,1,3", [2, 0]), ("0", None), ("6", None), ("a", None), ("", None)])
def test_page_ranges(text, pages):
    assert PR.parse_pages(text, 5) == pages


def test_landscape_page_is_turned_to_fit_portrait_paper():
    area = QRectF(0, 0, 500, 800)
    r, turn = PR.placement(pymupdf.Rect(0, 0, 842, 595), area, True, 1)
    assert turn and abs(r.width() - 500) < 0.5 and r.height() < 800
    r, turn = PR.placement(pymupdf.Rect(0, 0, 595, 842), area, False, 0.5)  # actual size, half scale
    assert not turn and abs(r.width() - 297.5) < 0.5


def test_dialog_prints_the_chosen_pages_copies_and_grey(qapp, tmp_path):
    doc = _doc()
    dlg = PR.PrintDialog(doc, current=3, selected=[1, 3], printer=_pdf_printer(tmp_path))
    assert dlg.pages() == [0, 1, 2, 3, 4]
    assert dlg.sel_btn.isVisibleTo(dlg)                    # several pages selected: offered
    dlg.cur_btn.setChecked(True)
    assert dlg.pages() == [3]
    dlg.range_edit.setText("2-3")                          # typing a range picks "Pages:"
    assert dlg.range_btn.isChecked() and dlg.pages() == [1, 2]
    dlg.range_edit.setText("9")
    assert not dlg.print_btn.isEnabled() and dlg.range_note.text()
    dlg.range_edit.setText("2-3")
    dlg.copies.setValue(2)
    dlg.gray.setChecked(True)
    assert "4 sheets" in dlg.summary.text()
    assert dlg.print_now() == 2
    out = pymupdf.open(tmp_path / "out.pdf")
    assert out.page_count == 4                              # 2 pages × 2 copies (a PDF can't copy itself)
    pix = out[0].get_pixmap(dpi=30)
    r, g, b = pix.pixel(pix.width // 2, pix.height // 2)
    assert abs(r - g) < 8 and r < 200                       # red printed as grey


def test_actual_size_keeps_the_page_size(qapp, tmp_path):
    doc = pymupdf.open()
    doc.new_page(width=200, height=200).draw_rect(pymupdf.Rect(0, 0, 200, 200), color=None, fill=(0, 0, 0))
    dlg = PR.PrintDialog(doc, 0, [], printer=_pdf_printer(tmp_path))
    dlg.actual.setChecked(True)
    assert dlg.print_now() == 1
    page = pymupdf.open(tmp_path / "out.pdf")[0]
    (img,) = page.get_image_info()
    w = img["bbox"][2] - img["bbox"][0]
    assert abs(w - 200) < 3                                 # 200 pt wide on the paper, not stretched


def test_preview_draws_the_page_on_the_paper(qapp, tmp_path):
    doc = _doc()
    dlg = PR.PrintDialog(doc, 0, [], printer=_pdf_printer(tmp_path))
    dlg.show()
    img = dlg.view.grab().toImage()
    c = img.pixelColor(img.width() // 2, img.height() // 2)
    assert c.red() > 200 and c.green() < 80                 # the red page, in colour
    dlg.gray.setChecked(True)
    img = dlg.view.grab().toImage()
    c = img.pixelColor(img.width() // 2, img.height() // 2)
    assert abs(c.red() - c.green()) < 10                    # ...and in grey
    assert dlg.where.text().startswith("Page 1") and not dlg.prev_btn.isEnabled()
    dlg.next_btn.click()
    dlg.next_btn.click()
    assert dlg.where.text().startswith("Page 3")            # the landscape page, turned on the paper
    dlg.close()
