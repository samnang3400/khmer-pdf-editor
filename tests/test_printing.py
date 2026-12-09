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
    from PySide6.QtCore import QStandardPaths
    QStandardPaths.setTestModeEnabled(True)  # remembered print settings don't touch the real ones
    return QApplication.instance() or QApplication([])


@pytest.fixture(autouse=True)
def fresh_print_settings():
    from PySide6.QtCore import QSettings, QStandardPaths
    QStandardPaths.setTestModeEnabled(True)
    QSettings("KhmerPDF", "KhmerPDF Editor").remove("print")
    yield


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
    assert dlg.where.text().startswith("Sheet 1 of 5") and not dlg.prev_btn.isEnabled()
    dlg.next_btn.click()
    dlg.next_btn.click()
    assert dlg.where.text().endswith("page 3")              # the landscape page, turned on the paper
    dlg.close()


# ---- layouts ------------------------------------------------------------------
from khmerpdf import imposition as IM  # noqa: E402

A4 = (595.28, 841.89)
A3L = (1190.55, 841.89)                                    # A3, landscape


def _sizes(n, size=A4):
    return {i: size for i in range(n)}


def test_odd_even_and_reverse():
    assert IM.choose_pages([0, 1, 2, 3, 4], "odd") == [0, 2, 4]          # pages 1, 3, 5
    assert IM.choose_pages([0, 1, 2, 3, 4], "even", reverse=True) == [3, 1]


def test_booklet_order():
    assert IM.booklet_order(8) == [(7, 0), (1, 6), (5, 2), (3, 4)]
    assert IM.booklet_order(5) == [(None, 0), (1, None), (None, 2), (3, 4)]   # padded to 8 with blanks


def test_several_pages_per_sheet_pick_the_paper_way():
    W, H = 567, 814                                         # A4 printable, portrait
    assert IM.best_landscape(2, W, H, *A4) and not IM.best_landscape(4, W, H, *A4)
    sides = IM.sides(_sizes(5), list(range(5)), IM.Settings(layout="nup", count=4), W, H)
    assert [s.pages() for s in sides] == [[0, 1, 2, 3], [4]]
    (a, b, c, d) = [p.rect for p in sides[0].pieces]
    assert a[1] == b[1] < c[1] and a[0] < b[0]              # across, then down
    down = IM.sides(_sizes(4), list(range(4)), IM.Settings(layout="nup", count=4, order="down"), W, H)[0]
    assert down.pieces[1].rect[0] == down.pieces[0].rect[0]  # page 2 under page 1


def test_same_page_repeated_with_cut_lines():
    (side,) = IM.sides(_sizes(1), [0], IM.Settings(layout="repeat", count=8), 567, 814)
    assert side.pages() == [0] * 8 and len(side.cuts) == 1 + 3      # 2 columns × 4 rows
    assert len({p.rect for p in side.pieces}) == 8
    assert not IM.sides(_sizes(1), [0], IM.Settings(layout="repeat", count=8, cut_lines=False), 567, 814)[0].cuts


def test_a3_splits_onto_two_a4_sheets():
    W, H = 567, 814                                         # A4 printable, portrait
    assert not IM.poster_landscape(2, *A3L, 5 * IM.MM, W, H)        # landscape A3: two portrait A4 side by side
    c, r, k = IM.poster_grid(2, *A3L, 5 * IM.MM, W, H)
    assert (c, r) == (2, 1) and 0.9 < k < 1                 # nearly its own size
    left, right = IM.poster(A3L, 0, 2, 5 * IM.MM, W, H)
    lc, rc = left.pieces[0].clip, right.pieces[0].clip
    assert lc[0] == 0 and abs(rc[2] - A3L[0]) < 0.01        # together they cover the whole page...
    assert rc[0] < lc[2]                                    # ...overlapping a little in the middle
    assert left.joins and not right.joins                   # marks where the right sheet's edge goes


def test_shrink_only_pages_that_are_too_big():
    small = IM.sides({0: (300, 300)}, [0], IM.Settings(size="shrink"), 567, 814)[0].pieces[0]
    big = IM.sides({0: A3L}, [0], IM.Settings(size="shrink"), 567, 814)[0].pieces[0]
    assert small.rect[2] == 300 and big.rect[2] <= 567 and big.turn
    half = IM.sides({0: A4}, [0], IM.Settings(size="custom", scale=50), 567, 814)[0].pieces[0]
    assert abs(half.rect[2] - A4[0] / 2) < 0.01


def _out(tmp_path, name="out.pdf"):
    return pymupdf.open(tmp_path / name)


def _dialog(tmp_path, doc, **kw):
    return PR.PrintDialog(doc, 0, [], printer=_pdf_printer(tmp_path), **kw)


def test_print_four_pages_per_sheet(qapp, tmp_path):
    dlg = _dialog(tmp_path, _doc())
    dlg.layout_box.setCurrentIndex(dlg.layout_box.findData("nup"))
    dlg.count.setCurrentIndex(dlg.count.findData(4))
    assert dlg.orient.currentText() == "Portrait"           # 4 pages fit best on portrait paper
    assert dlg.summary.text().startswith("5 pages on 2 sheets")
    assert dlg.print_now() == 5
    out = _out(tmp_path)
    assert out.page_count == 2 and len(out[0].get_image_info()) == 4


def test_print_the_same_page_eight_times(qapp, tmp_path):
    dlg = _dialog(tmp_path, _doc())
    dlg.cur_btn.setChecked(True)
    dlg.layout_box.setCurrentIndex(dlg.layout_box.findData("repeat"))
    dlg.count.setCurrentIndex(dlg.count.findData(8))
    dlg.print_now()
    out = _out(tmp_path)
    assert out.page_count == 1 and len(out[0].get_image_info()) == 8
    assert out[0].get_drawings()                            # the cut lines


def test_print_a_booklet_on_both_sides(qapp, tmp_path):
    dlg = _dialog(tmp_path, _doc())
    dlg.layout_box.setCurrentIndex(dlg.layout_box.findData("booklet"))
    assert dlg.orient.currentText() == "Landscape" and dlg.duplex_mode() == "short"
    assert dlg.summary.text().startswith("5 pages on 2 sheets")      # 8 booklet pages: 2 sheets, 4 sides
    dlg.print_now()
    out = _out(tmp_path)
    assert out.page_count == 4 and out[0].rect.width > out[0].rect.height
    assert len(out[0].get_image_info()) == 1                # front of sheet 1: blank page 8 and page 1


def test_print_an_a3_page_on_two_a4_sheets(qapp, tmp_path):
    doc = pymupdf.open()
    page = doc.new_page(width=A3L[0], height=A3L[1])
    page.draw_rect(page.rect, color=None, fill=(0, 0, 1))
    dlg = _dialog(tmp_path, doc)
    dlg.layout_box.setCurrentIndex(dlg.layout_box.findData("poster"))
    assert dlg.orient.currentText() == "Portrait" and dlg.count.currentData() == 2
    dlg.print_now()
    out = _out(tmp_path)
    assert out.page_count == 2 and out[0].rect.height > out[0].rect.width
    w = out[0].get_image_info()[0]["bbox"]
    assert w[2] - w[0] > 500                                # each half nearly fills its A4 sheet


def test_both_sides_by_hand(qapp, tmp_path, monkeypatch):
    dlg = _dialog(tmp_path, _doc())
    dlg.duplex.setCurrentIndex(dlg.duplex.findData("manual"))
    assert dlg.summary.text().startswith("5 pages on 3 sheets") and dlg.reverse_backs.isVisibleTo(dlg)
    asked = []

    def flip(_parent, fronts):
        asked.append(fronts)
        dlg.printer.setOutputFileName(str(tmp_path / "backs.pdf"))
        return True
    monkeypatch.setattr(dlg, "ask_flip", flip)
    dlg.print_now()
    assert asked == [3]
    assert _out(tmp_path).page_count == 3                   # pages 1, 3, 5
    assert _out(tmp_path, "backs.pdf").page_count == 3      # pages 2, 4 and a blank back


def test_copies_on_both_sides_start_on_a_new_sheet(qapp, tmp_path):
    doc = _doc()
    dlg = _dialog(tmp_path, doc)
    dlg.range_edit.setText("1-3")
    dlg.duplex.setCurrentIndex(dlg.duplex.findData("long"))
    dlg.copies.setValue(2)
    dlg.print_now()
    assert _out(tmp_path).page_count == 8                   # (3 pages + a blank back) × 2


def test_odd_pages_backwards(qapp, tmp_path):
    dlg = _dialog(tmp_path, _doc())
    dlg.which.setCurrentIndex(1)
    dlg.reverse.setChecked(True)
    assert dlg.printed_pages() == [4, 2, 0]
    assert dlg.where.text().endswith("page 5")


def test_settings_are_remembered_for_the_printer(qapp, tmp_path):
    dlg = _dialog(tmp_path, _doc())
    dlg.layout_box.setCurrentIndex(dlg.layout_box.findData("nup"))
    dlg.count.setCurrentIndex(dlg.count.findData(2))
    dlg.gray.setChecked(True)
    dlg.print_now()
    again = _dialog(tmp_path, _doc())
    assert again.layout_box.currentData() == "nup" and again.count.currentData() == 2
    assert again.gray.isChecked() and again.orient.currentText() == "Landscape"


def test_printers_listed_without_a_default_printer(qapp, monkeypatch):
    """No default printer: Qt starts in PDF mode, but the printers must still be offered."""
    from PySide6.QtCore import QSettings
    monkeypatch.setattr(PR.QPrinterInfo, "availablePrinterNames", staticmethod(lambda: ["HP-LaserJet", "L3250"]))
    monkeypatch.setattr(PR.QPrinterInfo, "defaultPrinterName", staticmethod(lambda: ""))
    printer = QPrinter(QPrinter.PrinterMode.HighResolution)
    printer.setOutputFormat(QPrinter.OutputFormat.PdfFormat)        # what Qt does with no default printer
    dlg = PR.PrintDialog(_doc(), 0, [], printer=printer)
    assert [dlg.printer_box.itemText(i) for i in range(dlg.printer_box.count())] == ["HP-LaserJet", "L3250"]
    assert dlg.printer_box.isEnabled() and dlg.print_btn.isEnabled()
    # (Qt switches back to printing on the printer only where it has a print system: not on CI)
    QSettings("KhmerPDF", "KhmerPDF Editor").setValue("print/last_printer", "L3250")
    again = PR.PrintDialog(_doc(), 0, [], printer=QPrinter(QPrinter.PrinterMode.HighResolution))
    assert again.printer_box.currentText() == "L3250"                # the one used last time


def test_no_printers_at_all(qapp, monkeypatch):
    monkeypatch.setattr(PR.QPrinterInfo, "availablePrinterNames", staticmethod(lambda: []))
    dlg = PR.PrintDialog(_doc(), 0, [], printer=QPrinter(QPrinter.PrinterMode.HighResolution))
    assert dlg.printer_box.currentText() == "No printer found" and not dlg.print_btn.isEnabled()
