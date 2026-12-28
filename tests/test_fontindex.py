"""Installed fonts found by the names PDFs use, and the English stand-in when a font isn't installed."""
import os
import shutil

import pymupdf
import pytest

from khmerpdf import fontindex as FI
from khmerpdf.engine import FONT_DIR, KhmerFont

REGULAR = FONT_DIR / "Battambang-Regular.ttf"
BOLD = FONT_DIR / "Battambang-Bold.ttf"


def E(family, style, ps, full=None, path="x.ttf"):
    return FI.Entry(path, family, style, ps, full or (family if style == "Regular" else f"{family} {style}"))


@pytest.fixture
def ix():
    return FI.Index([
        E("Arial", "Regular", "ArialMT"), E("Arial", "Bold", "Arial-BoldMT"),
        E("Arial", "Italic", "Arial-ItalicMT"), E("Arial", "Bold Italic", "Arial-BoldItalicMT"),
        E("Times New Roman", "Regular", "TimesNewRomanPSMT"),
        E("Times New Roman", "Italic", "TimesNewRomanPS-ItalicMT"),
        E("Calibri", "Regular", "Calibri"), E("Calibri", "Light", "Calibri-Light"),
        E("Montserrat", "SemiBold", "Montserrat-SemiBold"), E("Montserrat", "Regular", "Montserrat-Regular"),
        E("Myriad Pro", "Italic", "MyriadPro-It"), E("Carlito", "Regular", "Carlito", "Carlito Regular"),
        E("Noto Sans", "Regular", "NotoSansCham", "Noto Sans Cham"),  # a font claiming a wider family
    ])


@pytest.mark.parametrize("pdf, full", [
    ("ABCDEF+Montserrat-SemiBold", "Montserrat SemiBold"),   # PostScript name, subset prefix
    ("MyriadPro-It", "Myriad Pro Italic"),
    ("TimesNewRomanPS-ItalicMT", "Times New Roman Italic"),
    ("Arial,Bold", "Arial Bold"),                            # 'Family,Style'
    ("Arial,BoldItalic", "Arial Bold Italic"),
    ("Arial", "Arial"),
    ("Calibri Light", "Calibri Light"),                      # a full name
    ("Calibri-Light", "Calibri Light"),
    ("Carlito-Regular", "Carlito Regular"),                  # '-Regular' the file doesn't have
    ("Montserrat", "Montserrat"),                            # a family: its regular font
    ("Montserrat-Thin", "Montserrat"),                       # a weight not installed: the family's nearest
])
def test_pdf_names_find_the_installed_font(ix, pdf, full):
    assert ix.find(pdf).full == full


def test_fonts_not_installed_are_not_found(ix):
    assert ix.find("Gotham-Book") is None and ix.find("") is None
    assert ix.find("NotoSans-Bold") is None                  # Noto Sans Cham isn't Noto Sans
    assert ix.find("NotoSansCham").full == "Noto Sans Cham"  # ...but is found by its own name


def test_family_styles(ix):
    assert set(ix.styles("Arial")) == {"Regular", "Bold", "Italic", "Bold Italic"}
    assert set(ix.styles("Calibri")) == {"Regular"}


def test_scan_reads_names_and_keeps_them_between_runs(tmp_path, monkeypatch):
    fonts, cache = tmp_path / "fonts", tmp_path / "cache.json"
    fonts.mkdir()
    shutil.copy(REGULAR, fonts)
    shutil.copy(BOLD, fonts)
    first = FI.scan([fonts], cache)
    assert {(e.family, e.style) for e in first} == {("Battambang", "Regular"), ("Battambang", "Bold")}
    assert cache.is_file()
    reads = []
    monkeypatch.setattr(FI, "read", lambda p: reads.append(p) or [])
    assert set(FI.scan([fonts], cache)) == set(first) and not reads   # nothing read again
    os.utime(fonts / BOLD.name, ns=(1, 1))                              # a changed file is read again
    (fonts / REGULAR.name).unlink()                                     # a removed one is dropped
    assert FI.scan([fonts], cache) == [] and [p.name for p in reads] == [BOLD.name]


def test_a_collection_is_read_font_by_font(tmp_path):
    from fontTools.ttLib import TTCollection, TTFont
    ttc = tmp_path / "pair.ttc"
    coll = TTCollection()
    coll.fonts = [TTFont(str(REGULAR)), TTFont(str(BOLD))]
    coll.save(str(ttc))
    entries = FI.read(ttc)
    assert [(e.path, e.style) for e in entries] == [(f"{ttc}#0", "Regular"), (f"{ttc}#1", "Bold")]
    assert FI.font_file(entries[1].path) == (str(ttc), 1)
    regular, bold = KhmerFont(entries[0].path), KhmerFont(entries[1].path)
    assert bold.width("Hello", 12) > regular.width("Hello", 12)        # really the bold one
    assert regular.digest != bold.digest                                # their glyphs don't share names


@pytest.mark.parametrize("name, kind", [
    ("TimesNewRomanPSMT", "serif"), ("ABCDEF+MinionPro-Regular", "serif"), ("Georgia,Bold", "serif"),
    ("CourierNewPSMT", "mono"), ("Consolas", "mono"), ("ArialMT", "sans"), ("Montserrat-Bold", "sans"),
    ("Century Gothic", "sans"), ("Franklin Gothic Book", "sans"), ("Century Schoolbook", "serif"),
    ("NotoSerif-Bold", "serif"), ("NotoSans-Bold", "sans"), ("XYZ123", None),
])
def test_kind_by_name(name, kind):
    assert FI.kind_by_name(name) == kind


@pytest.mark.parametrize("flags, kind", [(2, "serif"), (1, "mono"), (32, "sans"), (34, "serif")])
def test_kind_from_the_pdfs_font_flags(flags, kind):
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_font(fontname="F1", fontfile=str(REGULAR))
    page.insert_text((72, 72), "Hello", fontname="F1")
    xref, basefont = next((f[0], f[3]) for f in page.get_fonts(full=True))
    assert FI.kind_by_name(basefont) is None                           # the name gives nothing away
    desc = FI._flags(doc, xref)
    assert desc is not None
    t, v = doc.xref_get_key(xref, "FontDescriptor")
    if t != "xref":                                                     # a Type0 font: its descendant's
        _, kids = doc.xref_get_key(xref, "DescendantFonts")
        import re
        t, v = doc.xref_get_key(int(re.search(r"(\d+) 0 R", kids).group(1)), "FontDescriptor")
    doc.xref_set_key(int(v.split()[0]), "Flags", str(flags))
    assert FI.kind(basefont, doc, page) == kind


# ---- in the window ----------------------------------------------------------------------
def _renamed(src, dst, family, style):
    """A copy of a font under another name, as if it were some other installed font."""
    from fontTools.ttLib import TTFont
    f = TTFont(str(src))
    names = {1: family, 2: style, 4: f"{family} {style}", 6: f"{family}-{style}".replace(" ", ""),
             16: family, 17: style}
    f["name"].names = [n for n in f["name"].names if n.nameID not in names]
    for nid, text in names.items():
        f["name"].setName(text, nid, 3, 1, 0x409)
    f.save(str(dst))
    return dst


def _window(tmp_path, fontfile, text="Hello there"):
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    pytest.importorskip("PySide6.QtTest")
    from PySide6.QtWidgets import QApplication
    from khmerpdf import app as A
    QApplication.instance() or QApplication([])
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_font(fontname="F1", fontfile=str(fontfile))
    page.insert_text((60, 300), text, fontname="F1", fontsize=14)
    fn = tmp_path / "doc.pdf"
    doc.save(fn)
    w = A.MainWindow()
    w.resize(1000, 800)
    w.show()
    w.open_file(str(fn))
    return w


def _edit_first_line(w):
    w.set_mode("edit")
    w.edit_line(w.canvas.lines[0])


def test_a_font_installed_on_this_computer_is_used_and_offered(tmp_path, monkeypatch):
    fonts = tmp_path / "installed"
    fonts.mkdir()
    regular = _renamed(REGULAR, fonts / "Zentrum-Regular.ttf", "Zentrum", "Regular")
    bold = _renamed(BOLD, fonts / "Zentrum-Bold.ttf", "Zentrum", "Bold")
    monkeypatch.setattr(FI, "_index", FI.Index(FI.scan([fonts], tmp_path / "cache.json")))
    w = _window(tmp_path, bold)            # the PDF's text is in Zentrum-Bold
    try:
        assert w.canvas.lines[0].font.endswith("Zentrum-Bold")
        _edit_first_line(w)
        assert w.cur_font == "Zentrum"                                # the family, with its bold file for bold
        assert w.fonts.paths["Zentrum"] == str(regular)
        assert w.font_box.findText("Zentrum") >= 0                    # offered in the font list too
        from khmerpdf.styles import bold_path
        assert bold_path("Zentrum") == str(bold)
        # the line is all bold (only the PDF font's name says so): it stays bold, drawn with the bold file
        w.inline["editor"].setPlainText("Hello again")
        w._close_inline(save=True)
        page = w.doc.tobytes().decode("latin-1")
        assert KhmerFont(str(bold)).digest in page and KhmerFont(str(regular)).digest not in page
    finally:
        w.dirty = False
        w.close()


def test_english_text_in_a_missing_font_gets_the_closest_installed_kind(tmp_path, monkeypatch):
    serif = _renamed(REGULAR, tmp_path / "ObscureSerif-Regular.ttf", "Obscure Serif", "Regular")
    monkeypatch.setattr(FI, "_index", FI.Index([]))                   # not installed
    w = _window(tmp_path, serif)
    try:
        if not any(f in w.fonts.latin for f in FI.FALLBACKS["serif"]):  # a stand-in to pick, on any computer
            w.fonts.add("Liberation Serif", str(REGULAR))
            w.fonts.latin.append("Liberation Serif")
        want = next(f for f in FI.FALLBACKS["serif"] if f in w.fonts.latin)
        _edit_first_line(w)
        assert w.cur_font == want != w.default_font
        assert "isn't installed on this computer" in w.statusBar().currentMessage()
        assert "Install “ObscureSerif-Regular”" in w.statusBar().currentMessage()
        w._close_inline(save=False)
        assert w._stand_in("ObscureSerif-Regular", "សួស្តី") == w.default_font   # Khmer text: as before
    finally:
        w.dirty = False
        w.close()


# ---- Khmer first: legacy Khmer fonts and symbol fonts are never used to edit in --------------------------
def test_legacy_khmer_and_symbol_fonts_are_not_offered():
    ix = FI.Index([E("Limon S1", "Regular", "LimonS1"), E("ABC-TEXT-05", "Regular", "ABC-TEXT-05"),
                   E("Wingdings", "Regular", "Wingdings-Regular"), E("Symbol", "Regular", "SymbolMT"),
                   FI.Entry("p.ttf", "Pictures", "Regular", "Pictures", "Pictures", text=False),
                   E("Arial", "Regular", "ArialMT")])
    for pdf in ("ABCDEF+LimonS1", "Limon S1", "ABC-TEXT-05", "Wingdings", "Wingdings-Regular", "Symbol",
                "SymbolMT", "Pictures"):
        assert ix.find(pdf) is None, pdf
    assert ix.find("ArialMT").family == "Arial"


def _symbol_font(src, dst):
    """A font whose letters are at U+F041... (a Windows symbol font's cmap, as Wingdings and Symbol have)."""
    from fontTools.ttLib import TTFont
    from fontTools.ttLib.tables._c_m_a_p import cmap_format_4
    f = TTFont(str(src))
    best = f.getBestCmap()
    t = cmap_format_4(4)
    t.platformID, t.platEncID, t.language = 3, 0, 0
    t.cmap = {0xF000 + c: g for c, g in best.items() if 0x20 <= c <= 0xFF}
    f["cmap"].tables = [t]
    f.save(str(dst))
    return dst


def test_a_symbol_font_is_read_as_not_a_text_font(tmp_path):
    sym = _symbol_font(REGULAR, tmp_path / "Pictos.ttf")
    assert [e.text for e in FI.read(sym)] == [False]
    assert [e.text for e in FI.read(REGULAR)] == [True]
    assert FI.Index(FI.scan([tmp_path], tmp_path / "c.json")).find("Battambang") is None


def _latin_only(src, dst, family):
    """An English font: a copy of a font without its Khmer letters, under another name."""
    from fontTools import subset
    opts = subset.Options()
    opts.name_IDs = ["*"]
    sub = subset.Subsetter(opts)
    from fontTools.ttLib import TTFont
    f = TTFont(str(src))
    sub.populate(unicodes=range(0x20, 0x7F))
    sub.subset(f)
    f.save(str(dst))
    return _renamed(dst, dst, family, "Regular")


def test_text_in_an_installed_legacy_khmer_font_is_edited_in_a_khmer_font(tmp_path, monkeypatch):
    fonts = tmp_path / "installed"
    fonts.mkdir()
    limon = _renamed(REGULAR, fonts / "LimonS1.ttf", "Limon S1", "Regular")   # installed, as on many PCs
    monkeypatch.setattr(FI, "_index", FI.Index(FI.scan([fonts], tmp_path / "cache.json")))
    w = _window(tmp_path, limon, "sYsþI")
    try:
        _edit_first_line(w)
        assert w.cur_font == w.default_font and "Limon" not in w.cur_font
    finally:
        w.dirty = False
        w.close()


def test_khmer_text_is_never_edited_in_an_installed_font_without_khmer(tmp_path, monkeypatch):
    """The PDF's Khmer text is in 'Zentrum'; the Zentrum installed here is English only. The text is
    edited in a Khmer font (as before 0.7.17), not in that Zentrum with its Khmer in another font."""
    fonts = tmp_path / "installed"
    fonts.mkdir()
    _latin_only(REGULAR, fonts / "Zentrum-Regular.ttf", "Zentrum")
    monkeypatch.setattr(FI, "_index", FI.Index(FI.scan([fonts], tmp_path / "cache.json")))
    assert FI.find("Zentrum-Regular").khmer is False
    in_pdf = _renamed(REGULAR, tmp_path / "Zentrum-Khmer.ttf", "Zentrum", "Regular")
    w = _window(tmp_path, in_pdf, "សួស្តី ឆ្នាំថ្មី")
    try:
        line = w.canvas.lines[0]
        assert "Zentrum" in line.font
        _edit_first_line(w)
        assert w._draws_khmer(w.cur_font) and w.cur_font != "Zentrum"
        assert w._piece_font(line.font, "ខ្មែរ", w.cur_font) == w.cur_font
        w._close_inline(save=False)
        # English text in that font still gets the installed Zentrum
        assert w._base_font(line.font, "Hello") == "Zentrum"
    finally:
        w.dirty = False
        w.close()


def test_an_installed_khmer_font_is_used_for_khmer_text(tmp_path, monkeypatch):
    fonts = tmp_path / "installed"
    fonts.mkdir()
    khmer = _renamed(REGULAR, fonts / "Sopheap-Regular.ttf", "Sopheap", "Regular")
    monkeypatch.setattr(FI, "_index", FI.Index(FI.scan([fonts], tmp_path / "cache.json")))
    w = _window(tmp_path, khmer, "សួស្តី ឆ្នាំថ្មី")
    try:
        _edit_first_line(w)
        assert w.cur_font == "Sopheap"
    finally:
        w.dirty = False
        w.close()
