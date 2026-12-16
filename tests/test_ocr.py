"""OCR of scanned pages (runs only when Tesseract is installed)."""
import pymupdf
import pytest

from khmerpdf import ocr
from khmerpdf.engine import add_ocr_layer, delete_line, replace_text, text_lines
from tests.test_recover import LINES, _broken_pdf

pytestmark = pytest.mark.skipif(not ocr.available(), reason="Tesseract not installed (set KHMERPDF_TESSERACT)")


def _scan():
    """The test page as a 200 dpi picture, like a scanner makes."""
    src = _broken_pdf()[0]
    doc = pymupdf.open()
    page = doc.new_page(width=src.rect.width, height=src.rect.height)
    page.insert_image(page.rect, pixmap=src.get_pixmap(dpi=200))
    return pymupdf.open(stream=doc.tobytes())


def _similar(a: str, b: str) -> float:
    import difflib
    return difflib.SequenceMatcher(None, a, b).ratio()


def test_scan_is_detected_and_recognised():
    page = _scan()[0]
    assert ocr.is_scanned(page) and not ocr.is_scanned(_broken_pdf()[0])
    lines = ocr.recognize(page)
    assert len(lines) == 3
    for got, want in zip(lines, LINES):
        assert _similar(got.text, want) > 0.9                      # keeps the subscripts
    assert abs(lines[0].baseline - 72.7) < 1.5                     # where the text really sits


def test_ocr_layer_makes_the_scan_searchable_and_editable():
    doc = _scan()
    page = doc[0]
    assert add_ocr_layer(page, ocr.recognize(page)) == 3
    lines = text_lines(page)
    assert len(lines) == 3 and all(ln.ocr and ln.needs_check for ln in lines)
    assert "ស្រាវជ្រាវ" in page.get_text()
    # running OCR again replaces the layer instead of doubling it
    assert add_ocr_layer(page, ocr.recognize(page)) == 3 and len(text_lines(page)) == 3
    # editing a line paints the scanned text out and writes the new text
    replace_text(page, lines[1], "សួស្តី")
    after = text_lines(pymupdf.open(stream=doc.tobytes())[0])
    assert "សួស្តី" in [ln.text for ln in after]


def test_deleting_ocr_text_blanks_the_scan_there():
    page = _scan()[0]
    add_ocr_layer(page, ocr.recognize(page))
    line = text_lines(page)[0]
    delete_line(page, line)
    pix = page.get_pixmap(clip=line.rect, dpi=72, colorspace=pymupdf.csGRAY)
    assert min(pix.samples) > 200                                   # only paper left


def test_pictures_stay_pictures():
    """OCR adds no text over photos or logos, nor on pages whose text is fine."""
    from tests.test_recover import KHMER_OS
    pic = pymupdf.open()
    pp = pic.new_page(width=200, height=120)
    pp.draw_rect(pp.rect, fill=(0.75, 0.85, 0.95))
    css = "@font-face{font-family:K;src:url(KhmerOSbattambang.ttf);} body{font-family:K;font-size:24px}"
    pp.insert_htmlbox(pymupdf.Rect(20, 30, 190, 100), "សាលារៀន", css=css, archive=pymupdf.Archive(str(KHMER_OS)))
    png = pp.get_pixmap(dpi=150).tobytes("png")

    page = _broken_pdf()[0]                                   # good (recovered) text + a picture with text
    page.insert_image(pymupdf.Rect(300, 300, 500, 420), stream=png)
    assert add_ocr_layer(page, ocr.recognize(page)) == 0

    scan = _scan()[0]                                         # a scan with a photo pasted on it
    scan.insert_image(pymupdf.Rect(300, 300, 500, 420), stream=png)
    assert add_ocr_layer(scan, ocr.recognize(scan)) == 3
    assert not any(ln.rect.intersects(pymupdf.Rect(300, 300, 500, 420)) for ln in text_lines(scan))


def _outlined(page: pymupdf.Page) -> pymupdf.Document:
    """The page with its text turned into shapes, as "Microsoft Print to PDF" often prints it."""
    svg = page.get_svg_image(text_as_path=True).encode()
    return pymupdf.open(stream=pymupdf.open(stream=svg, filetype="svg").convert_to_pdf())


def test_text_drawn_as_shapes_is_recognised():
    """No scan and no text at all - just letters drawn as outlines: OCR gives them text."""
    doc = _outlined(_broken_pdf()[0])
    page = doc[0]
    assert not page.get_text().strip() and not page.get_images()
    assert add_ocr_layer(page, ocr.recognize(page)) == 3
    assert "ស្រាវជ្រាវ" in page.get_text()


def test_bullets_read_as_letters_become_bullets():
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=200)
    page.draw_circle((42, 56), 3, fill=(0, 0, 0))
    page.insert_text((60, 60), "Provision of the physical facilities", fontsize=12)
    page.draw_circle((42, 86), 3, fill=(0, 0, 0))
    page.insert_text((60, 90), "Administrative support for clients", fontsize=12)
    page = _outlined(page)[0]
    add_ocr_layer(page, ocr.recognize(page))
    lines = sorted(text_lines(page), key=lambda ln: ln.rect.y0)
    assert [ln.text.split("\t")[0] for ln in lines] == ["•", "•"]
    assert lines[0].text.startswith("•\tProvision") and 12 < lines[0].tab < 24


def test_ocr_of_a_box_reads_only_the_box():
    from khmerpdf.engine import ocr_area
    page = _scan()[0]
    first, second, third = ocr.recognize(page)
    box = second.rect + (-4, -2, 4, 2)
    lines = ocr.recognize(page, box)
    assert len(lines) == 1 and _similar(lines[0].text, LINES[1]) > 0.9
    assert abs(lines[0].baseline - second.baseline) < 1.5           # in page coordinates
    assert add_ocr_layer(page, lines, box) == 1
    assert [ln.text for ln in text_lines(page)] == [lines[0].text]
    # a box over a few words of the line: the whole line is read again, the others stay as they were
    add_ocr_layer(page, ocr.recognize(page, first.rect + (-4, -2, 4, 2)), first.rect + (-4, -2, 4, 2))
    part = pymupdf.Rect(second.rect.x0, second.rect.y0, second.rect.x0 + 40, second.rect.y1)
    area = ocr_area(page, part)
    assert area.contains(second.rect)
    assert add_ocr_layer(page, ocr.recognize(page, area), area) == 1
    got = sorted(text_lines(page), key=lambda ln: ln.rect.y0)
    assert len(got) == 2 and _similar(got[1].text, LINES[1]) > 0.9 and _similar(got[0].text, LINES[0]) > 0.9
