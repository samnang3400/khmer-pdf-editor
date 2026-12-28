"""Every font installed on this computer, found by the names PDFs use.

A PDF names a font by its PostScript name ('MyriadPro-It', 'Montserrat-SemiBold',
'TimesNewRomanPS-BoldMT'), sometimes as 'Family,Style' ('Arial,Bold'), with a
'ABCDEF+' prefix when only some letters are embedded. Font files carry the
same names, so an installed font is found by them, in the PDF's own weight and
style, whatever the font is: not just a list of common fonts.

Reading the names of every font takes ~0.3 ms a file (a Windows PC with Office
has ~1000), so the list is kept in the cache folder and only new or changed
files are read again. Font collections (.ttc: Cambria, Sitka...) are listed
font by font as 'file.ttc#N'.

When the PDF's font isn't installed, `kind` says whether it is a serif, sans
serif or monospaced font (from its name, else the PDF's own font flags), so
English text can be edited in the closest installed font rather than a Khmer
one.

Only ordinary text fonts are offered: not legacy Khmer fonts (Limon, ABC...: Khmer
shapes in place of Latin letters), nor symbol fonts (Wingdings, Symbol: pictures
or Greek in place of letters), which PDFs name too (a list's bullet, a legacy
document) and which would turn the text into the wrong letters. No Qt here."""
from __future__ import annotations

import json
import os
import re
import tempfile
import threading
from dataclasses import asdict, dataclass
from pathlib import Path

import uharfbuzz as hb

SUFFIXES = (".ttf", ".otf", ".ttc", ".otc")
CACHE_VERSION = 2  # 2: Entry.text


@dataclass(frozen=True)
class Entry:
    path: str     # the font file ('file.ttc#N' for a font in a collection)
    family: str   # 'Montserrat'
    style: str    # 'SemiBold Italic'
    ps: str       # PostScript name: 'Montserrat-SemiBoldItalic'
    full: str     # 'Montserrat SemiBold Italic'
    text: bool = True  # has real letters (A-Z, a-z by Unicode): not a symbol font such as Wingdings
    khmer: bool = False  # has Khmer letters


# symbol fonts by family, besides those found by their letters (cmap)
_SYMBOL_FAMILIES = {"symbol", "wingdings", "wingdings2", "wingdings3", "webdings", "zapfdingbats", "dingbats",
                    "itczapfdingbats", "marlett", "mtextra", "bookshelfsymbol7", "msreferencespecialty",
                    "standardsymbolsps", "opensymbol"}


def usable(e: Entry) -> bool:
    """A font to edit text in: an ordinary text font, not a symbol font or a legacy Khmer font."""
    from .legacy import legacy_family
    if not e.text or key(e.family) in _SYMBOL_FAMILIES or key(e.ps) in _SYMBOL_FAMILIES:
        return False
    return not any(legacy_family(n) for n in (e.family, e.ps, e.full) if n)


def key(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def font_dirs() -> list[Path]:
    """Where fonts are installed: for everyone and for this user."""
    if os.name == "nt":
        dirs = [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"]
        if os.environ.get("LOCALAPPDATA"):
            dirs.append(Path(os.environ["LOCALAPPDATA"]) / "Microsoft" / "Windows" / "Fonts")
        return dirs
    return [Path("/usr/share/fonts"), Path("/usr/local/share/fonts"), Path.home() / ".local/share/fonts",
            Path.home() / ".fonts"]


def font_file(path: str) -> tuple[str, int]:
    """'C:/Windows/Fonts/cambria.ttc#1' -> ('C:/Windows/Fonts/cambria.ttc', 1); other paths -> (path, 0)."""
    m = re.fullmatch(r"(.+\.(?:ttc|otc))#(\d+)", str(path), re.I)
    return (m.group(1), int(m.group(2))) if m else (str(path), 0)


def read(path: Path) -> list[Entry]:
    """The fonts in one file (several in a collection). [] for a file that isn't a usable font."""
    try:
        blob = hb.Blob.from_file_path(str(path))
        count = max(hb.Face(blob).count, 1)
    except Exception:
        return []
    collection = path.suffix.lower() in (".ttc", ".otc")
    out = []
    for i in range(count if collection else 1):
        try:
            face = hb.Face(blob, i)
            family = face.get_name(16) or face.get_name(1) or ""
            style = face.get_name(17) or face.get_name(2) or "Regular"
            ps = face.get_name(6) or ""
            full = face.get_name(4) or f"{family} {style}"
            chars = face.unicodes
            text = all(ord(c) in chars for c in "AZaz")  # a symbol font's are at U+F041... or are pictures
            khmer = 0x1780 in chars and 0x17D2 in chars
        except Exception:
            continue
        if family and face.glyph_count > 1:
            out.append(Entry(f"{path}#{i}" if collection else str(path), family.strip(), style.strip(),
                             ps.strip(), full.strip(), text, khmer))
    return out


def _cache_path() -> Path:
    from .recover import _cache_dir
    return _cache_dir() / "installed-fonts.json"


def scan(dirs: list[Path] | None = None, cache: Path | None = None) -> list[Entry]:
    """Every installed font. Files unchanged since the last scan (same size and
    time) aren't read again."""
    cache = cache or _cache_path()
    try:
        old = json.loads(cache.read_text(encoding="utf-8"))
        old = old["files"] if old.get("version") == CACHE_VERSION else {}
    except Exception:
        old = {}
    files: dict[str, list] = {}
    changed = False
    for d in dirs if dirs is not None else font_dirs():
        if not d.is_dir():
            continue
        for p in d.rglob("*"):
            if p.suffix.lower() not in SUFFIXES:
                continue
            try:
                st = p.stat()
            except OSError:
                continue
            stamp = [st.st_size, st.st_mtime_ns]
            was = old.get(str(p))
            if was and was[0] == stamp:
                files[str(p)] = was
            else:
                files[str(p)] = [stamp, [asdict(e) for e in read(p)]]
                changed = True
    if changed or set(files) != set(old):
        try:
            cache.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(suffix=".tmp", dir=str(cache.parent))
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump({"version": CACHE_VERSION, "files": files}, f)
            os.replace(tmp, cache)
        except OSError:
            pass  # no cache folder: scan again next time
    return [Entry(**e) for _, entries in files.values() for e in entries]


def _consistent(e: Entry) -> bool:
    """Its full name is its family and style ('Arial Bold'). Some fonts give a wider family than they
    are (Noto Sans Cham says it is 'Noto Sans'): they're found by their own names, not as that family."""
    full, style = key(e.full), key(e.style)
    for end in (style, "regular"):
        if end and full.endswith(end) and full != key(e.family):
            full = full[:-len(end)]
    return full == key(e.family)


class Index:
    """Installed fonts by PostScript name, full name and family."""

    def __init__(self, entries: list[Entry]):
        entries = [e for e in entries if usable(e)]
        self.entries = entries
        self.by_ps: dict[str, Entry] = {}
        self.by_full: dict[str, Entry] = {}
        self.by_family: dict[str, list[Entry]] = {}
        for e in entries:  # the first file wins (the system's copy before a user's duplicate)
            self.by_ps.setdefault(key(e.ps), e)
            self.by_full.setdefault(key(e.full), e)
            if _consistent(e):
                self.by_family.setdefault(key(e.family), []).append(e)

    def find(self, pdf_font: str) -> Entry | None:
        """The installed font a PDF's font name means, in its weight and style if installed."""
        from .legacy import legacy_family
        name = re.sub(r"^[A-Z]{6}\+", "", pdf_font or "").strip()
        if not name or legacy_family(name) or key(name) in _SYMBOL_FAMILIES:
            return None  # a legacy Khmer or symbol font: never edited in (see the top)
        k = key(name)
        bare = k[:-len("regular")] if k.endswith("regular") else k  # 'Foo-Regular' is often just 'Foo'
        for kk in (k, bare, bare + "regular"):
            if kk in self.by_ps:
                return self.by_ps[kk]
            if kk in self.by_full:
                return self.by_full[kk]
        # 'Arial,Bold', 'Arial-BoldMT', 'TimesNewRomanPS-ItalicMT', 'Calibri Light'
        m = re.match(r"([^-,]+)[-,](.*)", name)
        fam, style = (m.group(1), m.group(2)) if m else (name, "")
        style = re.sub(r"(?i)(ps)?mt$", "", style)
        for f in (fam, re.sub(r"(?i)(psmt|ps|mt)$", "", fam)):
            cands = self.by_family.get(key(f))
            if cands:
                return self._style(cands, style)
        # 'Calibri Light' as one name: the longest family name it starts with
        for fk in sorted(self.by_family, key=len, reverse=True):
            if len(fk) >= 4 and k.startswith(fk):
                return self._style(self.by_family[fk], k[len(fk):])
        return None

    @staticmethod
    def _style(cands: list[Entry], style: str) -> Entry:
        """The font among a family's whose style is the one asked for ('' = regular)."""
        want = key(style) or "regular"
        want = {"it": "italic", "boldit": "bolditalic", "obl": "italic", "oblique": "italic",
                "boldoblique": "bolditalic", "roman": "regular", "book": "regular", "normal": "regular"}.get(want, want)
        for e in cands:
            if key(e.style) == want:
                return e
        bold, italic = bool(re.search("bold|black|heavy", want)), bool(re.search("ital|obl", want))

        def score(e: Entry) -> tuple:
            s = key(e.style)
            return (bool(re.search("bold|black|heavy", s)) == bold, bool(re.search("ital|obl", s)) == italic,
                    s in ("regular", "book", "normal", "roman"))
        return max(cands, key=score)

    def styles(self, family: str) -> dict[str, str]:
        """A family's Regular, Bold, Italic and Bold Italic files (those installed)."""
        out: dict[str, str] = {}
        names = {"regular": "Regular", "book": "Regular", "normal": "Regular", "roman": "Regular", "bold": "Bold",
                 "italic": "Italic", "oblique": "Italic", "bolditalic": "Bold Italic", "boldoblique": "Bold Italic"}
        for e in self.by_family.get(key(family), []):
            s = names.get(key(e.style))
            if s:
                out.setdefault(s, e.path)
        return out


_index: Index | None = None
_lock = threading.Lock()


def index() -> Index:
    """The installed fonts (scanned once; the app starts this in the background after start-up)."""
    global _index
    with _lock:
        if _index is None:
            try:
                _index = Index(scan())
            except Exception:
                _index = Index([])
        return _index


def find(pdf_font: str) -> Entry | None:
    return index().find(pdf_font)


# ---- what kind of font a PDF's font is -------------------------------------
_SERIF = re.compile(r"(?i)serif(?!.*sans)|times|roman|garamond|georgia|cambria|palatino|antiqua|book|minion|"
                    r"baskerville|caslon|bodoni|didot|century|schoolbook|constantia|charter|merriweather|"
                    r"playfair|lora|crimson|gelasio|caladea|tinos|tiro|sitka|perpetua|rockwell|bookman|"
                    r"utopia|nimbusrom|charis|literata|cormorant|libre ?baskerville|pt ?serif|source ?serif")
_MONO = re.compile(r"(?i)mono|courier|consol|code|typewriter|cousine|inconsolata|menlo|monaco|lucida ?console|"
                   r"fixed|cour\b|andale")
_SANS = re.compile(r"(?i)sans|arial|helvet|calibri|verdana|tahoma|segoe|roboto|lato|montserrat|poppins|inter\b|"
                   r"gothic|futura|avenir|gill|myriad|frutiger|univers|trebuchet|candara|corbel|aptos|ubuntu|"
                   r"nunito|raleway|oswald|carlito|arimo|liberationsans|dejavusans|franklin|bahnschrift|grotesk")


def kind_by_name(pdf_font: str) -> str | None:
    """'serif', 'mono' or 'sans' when the name says so, else None."""
    name = re.sub(r"^[A-Z]{6}\+", "", pdf_font or "")
    if _MONO.search(name):
        return "mono"
    if _SANS.search(name):  # before serif: Century Gothic, Franklin Gothic Book are sans serif
        return "sans"
    if _SERIF.search(name):
        return "serif"
    return None


def kind(pdf_font: str, doc=None, page=None) -> str:
    """'serif', 'mono' or 'sans' for a PDF's font: from its name, else from the
    PDF's font flags (FixedPitch = 1, Serif = 2); sans serif when nothing says."""
    by_name = kind_by_name(pdf_font)
    if by_name or doc is None or page is None:
        return by_name or "sans"
    want = key(re.sub(r"^[A-Z]{6}\+", "", pdf_font or ""))
    try:
        for f in page.get_fonts(full=True):
            if key(re.sub(r"^[A-Z]{6}\+", "", f[3])) != want:
                continue
            flags = _flags(doc, f[0])
            if flags is not None:
                return "mono" if flags & 1 else "serif" if flags & 2 else "sans"
    except Exception:
        pass
    return "sans"


def _flags(doc, xref: int) -> int | None:
    """The /Flags of a font's descriptor (a Type0 font's is in its descendant font)."""
    for _ in range(3):
        t, v = doc.xref_get_key(xref, "FontDescriptor")
        if t == "xref":
            t, flags = doc.xref_get_key(int(v.split()[0]), "Flags")
            return int(flags) if t == "int" else None
        t, v = doc.xref_get_key(xref, "DescendantFonts")
        if t == "array":
            m = re.search(r"(\d+) 0 R", v)
            if not m:
                return None
            xref = int(m.group(1))
        elif t == "xref":  # an indirect array
            m = re.search(r"(\d+) 0 R", doc.xref_object(int(v.split()[0])))
            if not m:
                return None
            xref = int(m.group(1))
        else:
            return None
    return None


# The installed fonts to use for each kind when the PDF's font isn't installed, best first
FALLBACKS = {
    "serif": ("Times New Roman", "Liberation Serif", "Tinos", "Cambria", "Georgia", "DejaVu Serif", "Noto Serif",
              "FreeSerif"),
    "sans": ("Arial", "Liberation Sans", "Arimo", "Helvetica", "Calibri", "Segoe UI", "DejaVu Sans", "Noto Sans",
             "FreeSans"),
    "mono": ("Courier New", "Liberation Mono", "Cousine", "Consolas", "DejaVu Sans Mono", "FreeMono"),
}
