"""List bullets: read like numbers (bullet, tab, text), drawn even in fonts
without them, and OCR's misreadings of them; pages sharing resources."""
import pymupdf
import pytest

from khmerpdf import engine, ocr
from khmerpdf.engine import add_ocr_layer, insert_khmer_text, text_lines


def _hocr(words):
    """One hOCR line from (text, x0, x1) words, 300 dpi pixels."""
    spans = "".join(f"<span class='ocrx_word' title='bbox {x0} 100 {x1} 140; x_wconf 90'>{t}</span> "
                    for t, x0, x1 in words)
    return (f"<span class='ocr_line' title=\"bbox {words[0][1]} 100 {words[-1][2]} 140; "
            f"baseline 0 -8; x_size 40\">{spans}</span>")


def test_ocr_bullet_misread_as_a_letter():
    ln, = ocr.parse_hocr(_hocr([("e", 100, 125), ("Provision", 200, 400), ("of", 420, 460)]), 72 / 300)
    assert ln.text == "•\tProvision of" and abs(ln.tab - 100 * 72 / 300) < 0.01
    ln, = ocr.parse_hocr(_hocr([("G", 100, 130), ("Administrative", 190, 500)]), 72 / 300)
    assert ln.text.startswith("•\tAdministrative")


@pytest.mark.parametrize("words", [
    [("e", 100, 125), ("Provision", 140, 400)],      # a normal space: a real letter
    [("e", 100, 125), ("mail", 200, 300)],           # lower case goes on the word
    [("A", 100, 125), ("Provision", 200, 400)],      # not a bullet look-alike
])
def test_ocr_letters_that_are_not_bullets(words):
    ln, = ocr.parse_hocr(_hocr(words), 72 / 300)
    assert "•" not in ln.text and ln.tab == 0


def test_ocr_on_a_page_without_scan_or_text():
    """Text drawn as shapes: OCR lines are added though there's no scan image."""
    doc = pymupdf.open()
    page = doc.new_page()
    page.draw_rect(pymupdf.Rect(50, 50, 300, 70), fill=(0, 0, 0))
    lines = [ocr.OcrLine(pymupdf.Rect(50, 50, 300, 70), 66, "•\tProvision of facilities", 14, 90, tab=20),
             ocr.OcrLine(pymupdf.Rect(400, 100, 412, 140), 138, "IIIIIIII", 10, 90)]  # sideways stripe
    assert add_ocr_layer(page, lines) == 1
    ln, = text_lines(page)
    assert ln.text == "•\tProvision of facilities" and ln.ocr and abs(ln.tab - 20) < 0.5


def test_bullet_with_its_text_tabbed_away():
    """'●' then the text 0.75 em further, as Word lines up a list: bullet, tab, text."""
    doc = pymupdf.open()
    page = doc.new_page()
    font = dict(fontsize=12, fontname="ko", fontfile=str(engine.FALLBACK_FONT))  # (has •)
    for y in (100, 130):
        page.insert_text((58, y), "•", **font)
        page.insert_text((76, y), "Submit my own original work", **font)
    page.insert_text((58, 160), "1. Not tabbed", **font)
    lines = sorted(text_lines(pymupdf.open(stream=doc.tobytes())[0]), key=lambda ln: ln.rect.y0)
    assert [ln.text for ln in lines] == ["•\tSubmit my own original work"] * 2 + ["1. Not tabbed"]
    assert abs(lines[0].tab - (76 - lines[0].rect.x0)) < 1


@pytest.mark.skipif(not engine._symbol_fonts(), reason="no English font installed")
def test_bullets_no_khmer_font_has_are_still_drawn():
    doc = pymupdf.open()
    page = doc.new_page()
    font = engine.default_font()
    assert not font.hb_font.get_nominal_glyph(0x25CF)          # Battambang has no ●
    insert_khmer_text(page, pymupdf.Rect(50, 50, 500, 100), "●\tការវាយតម្លៃ", font=font, size=20, tab=30)
    pix = page.get_pixmap(clip=pymupdf.Rect(45, 50, 70, 100), dpi=72, colorspace=pymupdf.csGRAY)
    assert min(pix.samples) < 100                                # the bullet is there
    assert page.get_text().startswith("●")


def test_pages_sharing_resources_keep_their_own_text():
    """PDF writers share one resource dictionary between pages: text added on
    one page must not show up on (or be taken from) the other."""
    doc = pymupdf.open()
    doc.new_page(), doc.new_page()
    res = doc.get_new_xref()
    doc.update_object(res, "<< >>")
    for page in doc:
        doc.xref_set_key(page.xref, "Resources", f"{res} 0 R")
    for n, text in enumerate(("ទំព័រមួយ", "ទំព័រពីរ")):
        insert_khmer_text(doc[n], pymupdf.Rect(50, 100, 400, 150), text, size=14)
    doc = pymupdf.open(stream=doc.tobytes())
    assert [[ln.text for ln in engine._own_lines(p)] for p in doc] == [["ទំព័រមួយ"], ["ទំព័រពីរ"]]
