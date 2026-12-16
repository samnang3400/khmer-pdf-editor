"""Finding the English font of OCR'd text, so edits keep the look."""
import pymupdf
import pytest

from khmerpdf import fontmatch as FM
from khmerpdf import ocr
from khmerpdf.engine import add_ocr_layer, text_lines

SERIF = ("Times New Roman", "Liberation Serif", "DejaVu Serif", "Noto Serif", "FreeSerif")
SANS = ("Calibri", "Carlito", "Arial", "Liberation Sans", "DejaVu Sans", "Noto Sans")
LINES = [("The quick brown fox jumps over the lazy dog near the river", False),
         ("Assessment services and fees", True),
         ("Several professionals can strengthen the evaluation", False)]


def _two_families():
    have = FM.candidates()
    serif = next((f for f in SERIF if "Bold" in have.get(f, {})), None)
    sans = next((f for f in SANS if "Bold" in have.get(f, {})), None)
    if not (serif and sans):
        pytest.skip("needs a serif and a sans English font with bold")
    return {serif: have[serif], sans: have[sans]}, serif, sans


def _outlined_page(styles: dict[str, str], size=12, lines=LINES, mixed=False):
    """Lines in a font, drawn as shapes; and OCR-like lines (words and where they are)."""
    doc = pymupdf.open()
    page = doc.new_page(width=500, height=200)
    y = 40
    for text, bold in lines:
        if mixed:  # "Name:" bold, the rest regular
            head, rest = text.split(" ", 1)
            page.insert_text((30, y), head, fontsize=size, fontfile=styles["Bold"], fontname="B")
            x = 30 + pymupdf.Font(fontfile=styles["Bold"]).text_length(head + " ", size)
            page.insert_text((x, y), rest, fontsize=size, fontfile=styles["Regular"], fontname="R")
        else:
            page.insert_text((30, y), text, fontsize=size, fontfile=styles["Bold" if bold else "Regular"],
                             fontname="B" if bold else "R")
        y += 30
    words = page.get_text("words")
    ocr_lines = []
    for k, (text, _) in enumerate(lines):
        base = 40 + 30 * k
        ws = [(w[4], pymupdf.Rect(w[:4])) for w in words if abs(w[3] - base) < 8]
        rect = pymupdf.Rect(ws[0][1]).include_rect(ws[-1][1])
        ocr_lines.append(ocr.OcrLine(rect, base, " ".join(t for t, _ in ws), size * 0.5, 90, words=ws))
    svg = page.get_svg_image(text_as_path=True).encode()
    shapes = pymupdf.open(stream=pymupdf.open(stream=svg, filetype="svg").convert_to_pdf())
    _ink_boxes(shapes[0], ocr_lines)
    return shapes, ocr_lines


def _ink_boxes(page, ocr_lines):
    """Word boxes cut down to the ink, like Tesseract's."""
    pix = page.get_pixmap(dpi=288, colorspace=pymupdf.csGRAY)
    k = 72 / 288
    for o in ocr_lines:
        out = []
        for t, r in o.words:
            xs, ys = [], []
            for y in range(int(r.y0 / k), int(r.y1 / k)):
                for x in range(int(r.x0 / k), int(r.x1 / k)):
                    if pix.pixel(x, y)[0] < 140:
                        xs.append(x)
                        ys.append(y)
            out.append((t, pymupdf.Rect(min(xs) * k, min(ys) * k, (max(xs) + 1) * k, (max(ys) + 1) * k)))
        o.words = out
        o.rect = pymupdf.Rect(out[0][1]).include_rect(out[-1][1])


@pytest.mark.parametrize("which", ["serif", "sans"])
def test_font_size_and_bold_are_found(which):
    fonts, serif, sans = _two_families()
    family = serif if which == "serif" else sans
    doc, lines = _outlined_page(fonts[family])
    matches = FM.match_lines(doc[0], lines, fonts)
    assert sorted(matches) == [0, 1, 2]
    for k, (_, bold) in enumerate(LINES):
        m = matches[k]
        assert m.path == fonts[family]["Regular"]
        assert m.bold == bold and m.bold_words is None
        assert abs(m.size - 12) <= 0.5


def test_bold_words_in_a_regular_line():
    fonts, serif, sans = _two_families()
    lines = [("Name: Sok Dara from the Education Office", False), ("Date: 5 June 2026 and the time", False)]
    doc, ocr_lines = _outlined_page(fonts[sans], lines=lines, mixed=True)
    m = FM.match_lines(doc[0], ocr_lines, fonts)[0]
    assert m.bold_words and m.bold_words[0] == ("Name:", True) and not m.bold_words[1][1]
    runs = m.runs(ocr_lines[0].text)
    assert runs[0][0] == "Name: " and runs[0][1].bold and not runs[1][1].bold


def test_khmer_lines_are_left_alone():
    assert not FM.is_latin("សាលារៀន school") and not FM.is_latin("12 / 5") and FM.is_latin("Purpose")


def test_ocr_layer_writes_english_lines_in_their_font():
    fonts, serif, sans = _two_families()
    doc, lines = _outlined_page(fonts[serif])
    page = doc[0]
    import khmerpdf.fontmatch as fm
    real = fm.candidates
    fm.candidates = lambda: fonts
    try:
        assert add_ocr_layer(page, lines) == 3
    finally:
        fm.candidates = real
    got = sorted(text_lines(page), key=lambda ln: ln.rect.y0)
    from khmerpdf.engine import norm_font_name
    import pathlib
    want = norm_font_name(pathlib.Path(fonts[serif]["Regular"]).stem)
    assert all(norm_font_name(ln.font) == want for ln in got)
    assert all(abs(ln.size - 12) <= 0.5 for ln in got)
    assert [any(st.bold for _, st in (ln.runs or [])) for ln in got] == [b for _, b in LINES]
