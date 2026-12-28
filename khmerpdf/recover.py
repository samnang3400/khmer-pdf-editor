"""Recover the real Unicode text of Khmer PDFs whose text layer is broken.

PDFs made from Word (and many other tools) with Khmer fonts usually store
Khmer in *visual* order, lose COENG subscripts, and map ligature glyphs to
junk (``េសចក្តីបញចប់``, ``ǒថប័ន``). The glyph IDs in the PDF are still the
font's original glyph IDs, though. So if we have the same font (the Khmer OS
family is bundled), we can build a reverse dictionary with HarfBuzz:

    shape every Khmer syllable pattern  ->  {visual glyph sequence: Unicode}

and decode each line's glyph stream by longest match. Before trusting a
reference font, its outlines are compared with the PDF's embedded subset.
"""
from __future__ import annotations

import itertools
from bisect import bisect_left, bisect_right
import re
from dataclasses import dataclass, field
from functools import cached_property, lru_cache
from pathlib import Path

import pymupdf
import uharfbuzz as hb

from .legacy import legacy_family, to_unicode
from .styles import is_bold_name, is_italic_name

FONT_DIR = Path(__file__).parent / "fonts"

CONS = [chr(c) for c in range(0x1780, 0x17A3)]
INDEP = [chr(c) for c in range(0x17A5, 0x17B4)]
VOWELS = [""] + [chr(c) for c in range(0x17B6, 0x17C6)]
SIGNS = [chr(c) for c in (0x17C6, 0x17C7, 0x17C8, 0x17C9, 0x17CA, 0x17CB, 0x17CC,
                          0x17CD, 0x17CE, 0x17CF, 0x17D0, 0x17D1, 0x17DD)]
SHIFTERS = ["៉", "៊"]           # MUUSIKATOAN, TRIISAP
COMMON_FINAL = ["ំ", "ះ", "់"]  # NIKAHIT, REAHMUK, BANTOC
SUBS = ["្" + c for c in CONS]
SECOND_SUBS = ["្រ", "្វ", "្យ"]  # ្រ ្វ ្យ
SUB_SIGNS = ["័", "៍", "៌", "៏", "ៈ"]  # signs that also follow a subscript (សង្ស័យ, ការណ៍, ស្រៈ ...)
OTHER = ([chr(c) for c in range(0x17D4, 0x17DB)] + [chr(c) for c in range(0x17E0, 0x17EA)]
         + [" ", "​"])
KHMER_MARK = re.compile(r"[ា-៓៝]")


def _norm(name: str) -> str:
    """'LDIPBJ+KhmerOSbattambang', 'Khmer OS Battambang Regular' -> 'khmerosbattambang'."""
    from .engine import norm_font_name
    return norm_font_name(name)


# --------------------------------------------------------------------------
# Reverse dictionary per reference font
# --------------------------------------------------------------------------
CACHE_VERSION = 11  # 11: syllables without empty glyphs (0.7.4); 9: 0.5.4 packaged without fontTools built morx-shaped tables  # bump when _build changes in a way the tables below don't show


def _cache_dir() -> Path:
    """Where built reverse dictionaries are kept between runs."""
    import os
    if os.environ.get("KHMERPDF_CACHE"):
        return Path(os.environ["KHMERPDF_CACHE"])
    if os.name == "nt":
        return Path(os.environ.get("LOCALAPPDATA", Path.home())) / "KhmerPDF" / "cache"
    return Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache")) / "khmerpdf"


def _without_morx(data: bytes) -> bytes:
    """A font with both OpenType (GSUB) and Apple (morx) tables, as the
    Khmer OS 6.00 / Google Fonts builds are: HarfBuzz prefers morx, which
    fuses pre-base vowels and ្រ into the consonant; Word shapes with GSUB,
    which keeps them apart. Shape as Word does."""
    face = hb.Face(data)
    if not {"GSUB", "morx"} <= set(face.table_tags):
        return data
    return _drop_tables(data, AAT_TABLES)


AAT_TABLES = (b"morx", b"mort", b"feat", b"prop")


def _drop_tables(data: bytes, drop: tuple[bytes, ...]) -> bytes:
    """The font file without the given tables: a plain sfnt rewrite, so it
    needs no font library (the packaged app has none). Returns `data`
    itself if there is nothing to drop or it can't be read."""
    import struct
    try:
        version, num = struct.unpack(">4sH", data[:6])
        recs = [struct.unpack(">4sIII", data[12 + 16 * i: 28 + 16 * i]) for i in range(num)]
    except struct.error:
        return data
    keep = [r for r in recs if r[0] not in drop]
    if len(keep) == len(recs):
        return data
    n = len(keep)
    pow2 = 1 << (n.bit_length() - 1)
    head = struct.pack(">4sHHHH", version, n, pow2 * 16, pow2.bit_length() - 1, n * 16 - pow2 * 16)
    offset = 12 + 16 * n
    dirs, bodies = [], []
    for tag, check, off, length in keep:
        body = data[off: off + length]
        dirs.append(struct.pack(">4sIII", tag, check, offset, length))
        body += b"\0" * (-len(body) % 4)
        bodies.append(body)
        offset += len(body)
    return head + b"".join(dirs) + b"".join(bodies)


class GlyphDecoder:
    def __init__(self, path: str):
        self.path = path
        data = Path(path).read_bytes()
        plain = _without_morx(data)
        self.font = hb.Font(hb.Face(plain))
        # ... but tools that shape with HarfBuzz (MuPDF, LibreOffice) used its
        # morx: learn that drawing too
        self._also = [hb.Font(hb.Face(data))] if plain is not data else []
        self.seq: dict[tuple[int, ...], str] = {}
        self.single: dict[int, str] = {}
        # Building takes about a second per font; it is kept on disk, keyed by
        # the font file, the syllable tables and the HarfBuzz version.
        import hashlib
        tables = repr((CACHE_VERSION, hb.__version__, CONS, SHIFTERS, VOWELS, COMMON_FINAL, SUBS,
                       SECOND_SUBS, SIGNS, INDEP, OTHER)).encode()
        self._cache = _cache_dir() / f"decoder-{hashlib.sha1(data + tables).hexdigest()}.bin"
        if self._load():
            return
        self._build()
        self.maxlen = max(len(k) for k in self.seq)
        # Order-insensitive index: Word (Uniscribe) sometimes orders a
        # syllable's glyphs differently from HarfBuzz. Keyed by the sorted
        # glyphs; only keys that identify exactly one syllable are kept.
        bag: dict[tuple[int, ...], str | None] = {}
        for g, t in self.seq.items():
            if len(g) >= 2:
                k = tuple(sorted(g))
                bag[k] = t if k not in bag or bag[k] == t else None
        self.bag = {k: t for k, t in bag.items() if t is not None}
        # Pre-base glyphs (េ ែ ៃ and the pre-base ្រ) always START a syllable,
        # so an order-insensitive window may never end on one.
        self.prebase: set[int] = set()
        for c in CONS:
            base = self._shape(c)
            for x in ("\u17c1", "\u17c2", "\u17c3", "\u17d2\u179a"):
                g = self._shape(c + x)
                if len(g) >= 2 and g[0] not in base:
                    self.prebase.add(g[0])
        if self._aat_only:  # drawn first by Word, though morx fuses them (see _word_shapes)
            self.prebase |= {self.font.get_nominal_glyph(ord(v)) for v in "េែៃ"} - {None}
            if self._pre_ro is not None:
                self.prebase.add(self._pre_ro)
        if self._aat_only or self._also:
            # ... and never end one: morx shapes some rare spellings (រ្រ) with
            # ្រ's pre-base glyph last, which then swallows the next syllable's ្រ
            self.seq = {k: t for k, t in self.seq.items() if len(k) == 1 or k[-1] not in self.prebase}
            self.maxlen = max(len(k) for k in self.seq)
        # Base glyphs (a consonant / independent vowel, alone or ligated with
        # its vowel): a syllable has exactly one, so a window with two spans
        # two syllables.
        self.bases: set[int] = {g[0] for g, t in self.seq.items()
                                if len(g) == 1 and t and ("\u1780" <= t[0] <= "\u17b3")}
        self._save()

    _TABLES = ("seq", "single", "bag", "prebase", "bases", "maxlen")

    def _load(self) -> bool:
        """The tables from the disk cache. marshal reads them ~10x faster than
        JSON; a checksum guards against a damaged file (marshal isn't meant
        for data it didn't write itself)."""
        import hashlib
        import marshal
        try:
            raw = self._cache.read_bytes()
            digest, payload = raw[:32], raw[32:]
            if hashlib.sha256(payload).digest() != digest:
                return False
            d = marshal.loads(payload)
            for k in self._TABLES:
                setattr(self, k, d[k])
            return bool(self.seq)
        except (OSError, ValueError, EOFError, KeyError, TypeError):
            return False

    def _save(self) -> None:
        import hashlib
        import marshal
        import os
        try:
            payload = marshal.dumps({k: getattr(self, k) for k in self._TABLES})
            self._cache.parent.mkdir(parents=True, exist_ok=True)
            tmp = self._cache.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_bytes(hashlib.sha256(payload).digest() + payload)
            os.replace(tmp, self._cache)  # whole file or nothing, even with two windows open
        except (OSError, ValueError):
            pass  # no cache, just slower

    def _shape(self, text: str) -> tuple[int, ...]:
        buf = hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        hb.shape(self.font, buf, {})
        return tuple(i.codepoint for i in buf.glyph_infos)

    def _add(self, text: str) -> None:
        for g in (self._shape(text), *self._word_shapes(text),
                  *(self._shape_with(f, text) for f in self._also)):
            if 0 not in g and g not in self.seq:  # first (= canonical) spelling wins
                self.seq[g] = text
            # Some fonts add an empty glyph after a ligature (Battambang Bold:
            # ភៅ = េ + ភៅ-ligature + an empty 'uni1794.a2'); Word leaves it out
            inked = tuple(x for x in g if not self._empty(x))
            if inked and inked != g and 0 not in inked and inked not in self.seq:
                self.seq[inked] = text

    def _empty(self, g: int) -> bool:
        """A glyph with no outline (drawn as nothing)."""
        cache = self.__dict__.setdefault("_empty_cache", {})
        if g not in cache:
            cache[g] = not _outlines(self.font, g)
        return cache[g]

    # Fonts with only Apple (morx) shaping tables: Word embeds Khmer OS 6.00
    # that way, having dropped GSUB, but drew the text through the GSUB it
    # had. HarfBuzz's morx shaping fuses pre-base vowels and ្រ into the
    # consonant, which Word didn't: it drew the vowel's own glyph and ្រ's
    # pre-base glyph first, then the rest of the syllable as the font shapes
    # it. These shapes add that drawing to the table.
    @cached_property
    def _aat_only(self) -> bool:
        tags = set(self.font.face.table_tags)
        return "morx" in tags and "GSUB" not in tags

    @cached_property
    def _plain(self) -> hb.Font | None:
        """The same font without its morx: HarfBuzz's own Khmer shaper then
        reorders pre-base vowels and uses the plain cmap glyphs."""
        data = Path(self.path).read_bytes()
        plain = _drop_tables(data, AAT_TABLES)
        return hb.Font(hb.Face(plain)) if plain is not data else None

    def _shape_with(self, font: hb.Font, text: str) -> tuple[int, ...]:
        buf = hb.Buffer()
        buf.add_str(text)
        buf.guess_segment_properties()
        hb.shape(font, buf, {})
        return tuple(i.codepoint for i in buf.glyph_infos)

    @cached_property
    def _pre_ro(self) -> int | None:
        """The glyph morx draws for ្រ before the consonant: the inked glyph
        that C+្រ adds to C, for nearly every consonant."""
        from collections import Counter
        count: Counter = Counter()
        for c in CONS:
            alone = set(self._shape(c))
            count.update(set(g for g in self._shape(c + "្រ") if g not in alone and _outlines(self.font, g)))
        best = count.most_common(1)
        return best[0][0] if best and best[0][1] >= len(CONS) // 2 else None

    def _contours(self, g: int) -> list[tuple]:
        out, cur = [], []
        for op in _outlines(self.font, g):
            cur.append(op)
            if op[0] == "Z":
                out.append(tuple(cur))
                cur = []
        return out

    def _add_au_ligatures(self) -> None:
        """Word draws ៅ as េ + a glyph joining the consonant to ៅ's right-hand
        part, which morx never produces (it fuses the whole syllable). That
        glyph is the consonant+ា glyph with ា's contour swapped for another:
        same width, the consonant's contours otherwise. Look-alike consonants
        (ច ថ ធ ផ) can't be told apart that way; the font keeps these glyphs
        in consonant order, so the order settles them."""
        from collections import Counter
        used = {g for k in self.seq for g in k}
        pre_e = self.font.get_nominal_glyph(ord("េ"))
        if pre_e is None:
            return
        by_adv: dict[int, list[int]] = {}
        for g in range(self.font.face.glyph_count):
            if g not in used:
                by_adv.setdefault(self.font.get_glyph_h_advance(g), []).append(g)
        cands: dict[int, list[int]] = {}  # consonant index -> glyphs
        for i, c in enumerate(CONS):
            aa = self._shape(c + "ា")
            if len(aa) != 1:
                continue
            ca = self._contours(aa[0])
            for u in by_adv.get(self.font.get_glyph_h_advance(aa[0]), ()):
                cu = self._contours(u)
                if (len(cu) == len(ca) and sum(1 for x in cu if x not in ca) == 1
                        and sum(1 for x in ca if x not in cu) == 1):
                    cands.setdefault(i, []).append(u)
        offsets = Counter(us[0] - i for i, us in cands.items() if len(us) == 1)
        if not offsets:
            return
        offset, agree = offsets.most_common(1)[0]
        if agree < len(CONS) // 2:
            return  # not a block in consonant order: don't guess
        for i, us in cands.items():
            u = offset + i
            if u not in us:
                continue
            self.seq.setdefault((pre_e, u), CONS[i] + "ៅ")
            if self._pre_ro is not None:
                self.seq.setdefault((pre_e, self._pre_ro, u), CONS[i] + "្រៅ")

    def _word_shapes(self, text: str) -> list[tuple[int, ...]]:
        if not self._aat_only or self._plain is None or not text or not ("ក" <= text[0] <= "អ"):
            return []
        plain = self._shape_with(self._plain, text)
        prebase = {self.font.get_nominal_glyph(ord(v)) for v in "េែៃ"} - {None}
        pre = [g for g in plain[:1] if g in prebase]
        core = text
        right: tuple[int, ...] = ()
        for v in "េែៃោៅៀឿើ":
            if v in core:
                # Word ligates ោ's right-hand part like ា (កោ: the កា glyph)
                core = core.replace(v, "ា" if v == "ោ" else "")
                if v not in "េែៃោ":
                    # the vowel's right-hand part, as the plain shaper draws it
                    base = set(self._shape_with(self._plain, text[0]))
                    right = tuple(g for g in self._shape_with(self._plain, text[0] + v)
                                  if g not in base and g not in prebase)
                break
        if "្រ" in core and self._pre_ro is not None:
            pre.append(self._pre_ro)
            core = core.replace("្រ", "")
        if not pre:
            return []
        body = self._shape(core) if core else ()
        return [tuple(pre) + body + right, tuple(pre) + body[:1] + right + body[1:]]

    def _build(self) -> None:
        add = self._add
        # Canonical order first: register shifter before the vowel (វ៉ា, ស៊ី);
        # legacy spellings (វា៉, សុី) shape to the same glyphs and lose.
        for c in CONS:
            for sh in SHIFTERS:
                for v in VOWELS:
                    add(c + sh + v)
                    for f in COMMON_FINAL:
                        add(c + sh + v + f)
                for s1 in SUBS:  # e.g. ហ្ស៊ួ (subscript + register shifter + vowel)
                    for v in VOWELS:
                        add(c + s1 + sh + v)
        for c in CONS:
            for s1 in [""] + SUBS:
                for v in VOWELS:
                    add(c + s1 + v)
                if s1:
                    for s2 in SECOND_SUBS:
                        for v in VOWELS:
                            add(c + s1 + s2 + v)
                    for v in ("", "ា", "ុ", "ោ", "េ"):
                        for f in COMMON_FINAL:
                            add(c + s1 + v + f)
                    for sg in SUB_SIGNS:
                        add(c + s1 + sg)
            for v in VOWELS:
                for s in SIGNS:
                    add(c + v + s)
                add(c + "៌" + v)  # robat comes before the vowel: សួគ៌ា
        for c in INDEP + OTHER:
            add(c)
            for s in SIGNS:
                add(c + s)
        for c in INDEP:
            for s1 in SECOND_SUBS:  # ឱ្យ
                add(c + s1)
        if self._aat_only:
            self._add_au_ligatures()
        # Fallback for glyphs met outside a known syllable: what a single glyph
        # stands for when it follows a base consonant.
        for g, t in self.seq.items():
            if len(g) == 1:
                self.single.setdefault(g[0], t)
        base = self._shape("ក")[0]
        for x in [chr(c) for c in range(0x17B6, 0x17D2)] + SUBS + SIGNS:
            rest = [q for q in self._shape("ក" + x) if q != base]
            if len(rest) == 1:
                self.single.setdefault(rest[0], x)

    def decode(self, tokens: list[tuple[int, str]]) -> str:
        """tokens: (glyph id or -1 for 'not decodable', the PDF's own text)."""
        return self.decode_scored(tokens)[0]

    def decode_scored(self, tokens: list[tuple]) -> tuple[str, float]:
        """Decoded text + a miss score: 1 per glyph that matched no known
        syllable, 0.5 per syllable matched only with its glyphs reordered.
        A token's glyph may be an int or a tuple of candidate glyph IDs (when
        several glyphs of the font share one outline); the decoder picks the
        candidates that form a known syllable, in preference order."""
        out, i, misses = [], 0, 0.0
        cands = [t[0] if isinstance(t[0], tuple) else ((t[0],) if t[0] >= 0 else ()) for t in tokens]
        while i < len(tokens):
            if not cands[i]:
                out.append(tokens[i][1])
                i += 1
                continue
            # longest exact match vs longest order-insensitive match;
            # take the longer one (exact wins ties)
            exact = bag = (0, None)
            for n in range(min(self.maxlen, len(tokens) - i), 0, -1):
                t = self._lookup(cands[i:i + n], self.seq, ordered=True)
                if t is not None:
                    exact = (n, t)
                    break
            for n in range(min(self.maxlen, len(tokens) - i), max(exact[0], 1), -1):
                t = self._lookup(cands[i:i + n], self.bag, ordered=False)
                if t is not None:
                    bag = (n, t)
                    break
            n, t = bag if bag[0] > exact[0] else exact
            if t is not None:
                out.append(t)
                i += n
                if bag[0] > exact[0]:
                    misses += 0.5  # tolerated a glyph-order difference
            else:
                out.append(self.single.get(cands[i][0], tokens[i][1]))
                misses += 1
                i += 1
        return "".join(out), misses

    def _prebase_inside(self, combo: tuple[int, ...]) -> bool:
        """A pre-base glyph (េ ែ ៃ, pre-base ្រ) after another kind of glyph:
        it starts the next syllable, so the window spans two (ស្រៈ|ពេ)."""
        seen_other = False
        for w in combo:
            if w in self.prebase:
                if seen_other:
                    return True
            else:
                seen_other = True
        return False

    def _lookup(self, window: list[tuple[int, ...]], table: dict, ordered: bool) -> str | None:
        if any(not c for c in window):
            return None
        for combo in itertools.islice(itertools.product(*window), 32):
            if not ordered and (combo[-1] in self.prebase
                                or sum(1 for w in combo if w in self.bases) > 1
                                or self._prebase_inside(combo)):
                continue
            t = table.get(combo if ordered else tuple(sorted(combo)))
            if t is not None:
                return t
        return None


@lru_cache(maxsize=None)
def decoder(path: str) -> GlyphDecoder:
    return GlyphDecoder(path)


@lru_cache(maxsize=1)
def reference_fonts() -> dict[str, str]:
    """normalised font name -> font file (bundled first, then installed)."""
    from .engine import bundled_fonts, system_khmer_fonts
    refs: dict[str, str] = {}
    for name, path in bundled_fonts().items():  # e.g. 'Khmer OS System' and 'KhmerOSsys'
        refs.setdefault(_norm(Path(path).stem), path)
        refs.setdefault(_norm(name), path)
    # Other versions of the same fonts, for reading PDFs only (not offered for
    # editing): Khmer OS 6.00 as Google Fonts ships it (Content, Siemreap,
    # Moul ...), the Kh-* 2008 builds, more Khmer OS families. A font's
    # version decides whether its glyphs match a PDF, not its name.
    for p in sorted((FONT_DIR / "reference").glob("*.ttf")):
        refs.setdefault(_norm(p.stem), str(p))
        refs.setdefault("ref:" + p.name, str(p))  # a name the bundled fonts already use
    for name, path in system_khmer_fonts().items():
        refs.setdefault(_norm(Path(path).stem), path)
        refs.setdefault(_norm(name), path)
    return refs


class _Pen:
    def __init__(self):
        self.ops = []

    def moveTo(self, p): self.ops.append(("M", p))
    def lineTo(self, p): self.ops.append(("L", p))
    def qCurveTo(self, *a): self.ops.append(("Q", a))
    def curveTo(self, *a): self.ops.append(("C", a))
    def closePath(self): self.ops.append(("Z",))
    def endPath(self): self.ops.append(("E",))


def _outlines(font: hb.Font, gid: int):
    pen = _Pen()
    font.draw_glyph_with_pen(gid, pen)
    return pen.ops


@lru_cache(maxsize=None)
def _ref_font(path: str) -> hb.Font:
    return hb.Font(hb.Face(Path(path).read_bytes()))


@lru_cache(maxsize=None)
def _shape_index(path: str) -> dict[tuple, tuple[int, ...]]:
    """Glyph outline -> every glyph ID with that outline (some glyphs share
    an outline, e.g. subscript ta/da in Khmer OS). Cheap: no dictionary."""
    font = _ref_font(path)
    index: dict[tuple, list[int]] = {}
    for gid in range(font.face.glyph_count):
        ops = tuple(_outlines(font, gid))
        if ops:
            index.setdefault(ops, []).append(gid)
    return {k: tuple(v) for k, v in index.items()}


# Among glyphs that look identical, prefer the more common character
PREFER = {"\u178f": 0, "\u178a": 1}  # ត before ដ (subscripts ្ត / ្ដ)


def _near(emb: hb.Font, ref: hb.Font, g: int, ops: tuple, ref_ops: tuple) -> bool:
    """Glyph g looks the same in both fonts, give or take the small redrawing
    between versions of a font (Khmer OS Muol 2007 vs today's): same advance,
    nearly the same size and number of drawing steps. Marks may sit a little
    to one side, so where a glyph starts doesn't count."""
    if not ref_ops or emb.get_glyph_h_advance(g) * ref.face.upem != ref.get_glyph_h_advance(g) * emb.face.upem:
        return False
    a, b = emb.get_glyph_extents(g), ref.get_glyph_extents(g)
    tol = 0.03 * emb.face.upem
    return (abs(a.width - b.width) <= tol and abs(a.height - b.height) <= tol
            and abs(len(ops) - len(ref_ops)) <= max(3, 0.15 * len(ref_ops)))


@lru_cache(maxsize=None)
def _variants(path: str) -> dict[int, tuple[int, ...]]:
    """Mark glyph -> the same mark drawn at other heights/offsets (no advance,
    same size and same number of drawing steps; only the position differs)."""
    font = _ref_font(path)
    groups: dict[tuple, list[int]] = {}
    for gid in range(font.face.glyph_count):
        if font.get_glyph_h_advance(gid):
            continue
        ops = _outlines(font, gid)
        if not ops:
            continue
        e = font.get_glyph_extents(gid)
        groups.setdefault((e.width, e.height, len(ops), tuple(o[0] for o in ops)), []).append(gid)
    return {g: tuple(x for x in grp if x != g) for grp in groups.values() if len(grp) > 1 for g in grp}


@lru_cache(maxsize=None)
def _mark_shapes(path: str) -> list[tuple[int, int, int, int, tuple]]:
    """(gid, y_bearing, width, height, drawing steps) of every mark glyph."""
    font = _ref_font(path)
    out = []
    for gid in range(font.face.glyph_count):
        if font.get_glyph_h_advance(gid):
            continue
        ops = _outlines(font, gid)
        if ops:
            e = font.get_glyph_extents(gid)
            out.append((gid, e.y_bearing, e.width, e.height, tuple(o[0] for o in ops)))
    return out


def _like_marks(path: str, emb: hb.Font, g: int, ops: tuple) -> tuple[int, ...]:
    """Reference marks drawn like the PDF's mark g (same steps, nearly the
    same size), closest first - for a mark whose glyph ID differs between
    font versions."""
    e = emb.get_glyph_extents(g)
    steps = tuple(o[0] for o in ops)
    tol = 0.03 * emb.face.upem
    hits = [(abs(w - e.width) + abs(h - e.height) + abs(y - e.y_bearing) / 10, gid)
            for gid, y, w, h, st in _mark_shapes(path)
            if st == steps and abs(w - e.width) <= tol and abs(h - e.height) <= tol]
    return tuple(gid for _, gid in sorted(hits)[:4])


SAME_FONT = 0.6  # this share of glyphs matching exactly by ID proves it is the same font


@lru_cache(maxsize=None)
def _widths(path: str) -> tuple[int, frozenset[int]]:
    font = _ref_font(path)
    return font.face.upem, frozenset(font.get_glyph_h_advance(g) for g in range(font.face.glyph_count))


def _widths_fit(emb: hb.Font, ref_path: str, gids: list[int]) -> bool:
    """Whether the reference font could be this embedded font: subsets keep
    each glyph's advance width, so (nearly) every drawn glyph's width must be
    one the reference font has. Fonts of another design fail at once."""
    upem, widths = _widths(ref_path)
    scale = upem / emb.face.upem
    drawn = [g for g in gids if g < emb.face.glyph_count and _outlines(emb, g)]
    if not drawn:
        return True
    fit = sum(1 for g in drawn if round(emb.get_glyph_h_advance(g) * scale) in widths)
    return fit >= 0.9 * len(drawn)


def _glyph_map(emb: hb.Font, ref_path: str, gids: list[int], known_drawn: int = 0,
               known_missing: int = 0, named: bool = False) -> tuple[dict[int, tuple[int, ...]], int, int] | None:
    """Map the embedded font's glyph IDs to the reference font's, by outline.
    Works for subsets that keep the original IDs and for renumbered subsets.
    Returns (mapping, drawn, missing), or None unless (nearly) every drawn
    glyph is found in the reference font. `known_*` count glyphs checked on
    earlier pages, so the bar applies to the whole font, not just new glyphs.
    Slightly redrawn glyphs (another version of the font) count when the
    glyph IDs prove it's the same font - or when the PDF names this font and
    nearly every glyph has its metrics (`named`)."""
    if not _widths_fit(emb, ref_path, gids):
        return None  # cheap: the outline index below takes ~0.1 s per font
    index = _shape_index(ref_path)
    ref_font = _ref_font(ref_path)
    mapping: dict[int, tuple[int, ...]] = {}
    near: dict[int, tuple[int, ...]] = {}  # same ID, slightly redrawn: kept if the IDs prove the font
    drawn = missing = same = 0
    # can't reach 95% any more, however the remaining glyphs turn out
    give_up = 0.05 * (known_drawn + len(gids)) - known_missing
    for g in gids:
        ops = tuple(_outlines(emb, g))
        if not ops:
            continue  # blank glyphs (space, ZWSP) prove nothing
        drawn += 1
        ref_ops = tuple(_outlines(ref_font, g)) if g < ref_font.face.glyph_count else ()
        # Same ID with the same outline wins: it tells look-alikes apart.
        if ref_ops == ops:
            mapping[g] = (g,)
            same += 1
            continue
        ref = index.get(ops)
        if ref is not None:
            mapping[g] = ref
        elif _near(emb, ref_font, g, ops, ref_ops):
            near[g] = (g,)
        elif emb.get_glyph_h_advance(g) == 0 and _like_marks(ref_path, emb, g, ops):
            near[g] = _like_marks(ref_path, emb, g, ops)  # a mark whose ID moved between versions
        else:
            missing += 1
            if missing > give_up:
                return None
    if near:
        if same >= SAME_FONT * drawn or named and same + len(near) >= 0.9 * drawn:
            mapping.update(near)
        else:
            missing += len(near)
    total = known_drawn + drawn
    if not total or known_missing + missing > 0.05 * total:
        return None
    return mapping, drawn, missing


class MappedDecoder:
    """A reference-font decoder plus the PDF-glyph -> reference-glyph mapping
    for one embedded font. The mapping grows as more pages are read."""

    def __init__(self, path: str, emb: hb.Font, named: bool = False):
        self.path = path
        self.emb = emb
        self.named = named  # the PDF names this font (it may be another version of it)
        self.mapping: dict[int, tuple[int, ...]] = {}
        self.same_ids = True
        self.drawn = self.missing = 0
        self.seen: set[int] = set()

    def extend(self, gids: list[int]) -> bool:
        new = [g for g in gids if g not in self.seen]
        if not new:
            return True
        if not any(_outlines(self.emb, g) for g in new):
            m = {}
        else:
            res = _glyph_map(self.emb, self.path, new, self.drawn, self.missing, self.named)
            if res is None:
                return False
            m, drawn, missing = res
            self.drawn += drawn
            self.missing += missing
        self.seen.update(new)
        self.same_ids &= all(b == (a,) for a, b in m.items())
        m = {g: tuple(sorted(c, key=self._rank)) for g, c in m.items()}
        self.mapping.update(m)
        # blank glyphs (space / ZWSP) can't be matched by outline; when the PDF
        # kept the font's own glyph IDs, keep theirs too (drawn glyphs that
        # didn't match stay unmapped: their outline says they're different)
        ref = _ref_font(self.path)
        n = ref.face.glyph_count
        if self.same_ids:
            self.mapping.update({g: (g,) for g in new
                                 if g not in self.mapping and g < n and not _outlines(self.emb, g)})
        else:
            # another version of the font, with glyphs inserted or removed
            # (Google's Siemreap vs the one Chrome embedded): a blank glyph
            # (the invisible part of a mark pair) takes the shift its drawn
            # neighbours have, if the reference glyph there is blank too
            for g in new:
                if g in self.mapping or _outlines(self.emb, g):
                    continue
                d = self._shift_near(g)
                if d is not None and 0 <= g + d < n and not _outlines(ref, g + d) \
                        and ref.get_glyph_h_advance(g + d) * self.emb.face.upem \
                        == self.emb.get_glyph_h_advance(g) * ref.face.upem:
                    self.mapping[g] = (g + d,)
        return True

    def _shift_near(self, g: int, reach: int = 24) -> int | None:
        """The glyph-ID shift of the nearest uniquely matched glyphs below and
        above g, when they agree (or only one side is known)."""
        below = [(g - x, m[0] - x) for x, m in self.mapping.items() if len(m) == 1 and 0 < g - x <= reach]
        above = [(x - g, m[0] - x) for x, m in self.mapping.items() if len(m) == 1 and 0 < x - g <= reach]
        shifts = [min(side)[1] for side in (below, above) if side]
        return shifts[0] if shifts and all(s == shifts[0] for s in shifts) else None

    def _with_variants(self, cands: tuple[int, ...]) -> tuple[int, ...]:
        """Add, as last resorts, glyphs that are the same mark at another
        height or offset: fonts differ in which positional variant a shaper
        picks (Word 2007's Muol uses ើ's 'base' form where HarfBuzz uses '.h')."""
        out = list(cands)
        for r in cands:
            out += [v for v in _variants(self.path).get(r, ()) if v not in out]
        return tuple(out)

    @cached_property
    def dec(self) -> "GlyphDecoder":
        # built on first use: it takes about a second, and most candidate
        # fonts are rejected by their outlines before it is needed
        return decoder(self.path)

    def _rank(self, g: int) -> tuple:
        """Among look-alike glyphs, try the more common character first."""
        t = self.dec.single.get(g, "")
        return (PREFER.get(t[-1:], 1) if t else 2, g)

    def decode_scored(self, tokens: list[tuple[int, str]]) -> tuple[str, float]:
        text, misses = self.dec.decode_scored([(self.mapping.get(g, ()) if g >= 0 else (), t) for g, t in tokens])
        if misses:  # last resort: marks drawn at another height (font versions differ)
            alt = self.dec.decode_scored([(self._with_variants(self.mapping.get(g, ())) if g >= 0 else (), t)
                                          for g, t in tokens])
            if alt[1] < misses:
                return alt
        return text, misses


def _complete_font(buf: bytes) -> bool:
    """A whole font, not a subset: every Khmer consonant in its cmap, and the
    tables HarfBuzz needs to shape Khmer (OpenType GSUB, or the Apple morx
    that FontForge builds of Khmer OS 6.00 carry)."""
    try:
        face = hb.Face(buf)
        font = hb.Font(face)
    except Exception:
        return False
    if not {"GSUB", "morx"} & set(face.table_tags):
        return False
    return all(font.get_nominal_glyph(ord(c)) for c in CONS)


def embedded_references(doc: pymupdf.Document) -> dict[str, str]:
    """The PDF's own complete Khmer fonts, saved as reference font files
    (normalised name -> path). Word embeds some fonts whole: the exact
    version the document was made with, which is the best reference there
    is - Khmer OS 6.00 (2010) draws its glyphs differently from the 1.10
    bundled here, so nothing else matches it."""
    cached = getattr(doc, "_khmerpdf_embedded", None)
    if cached is not None:
        return cached
    import hashlib
    out: dict[str, str] = {}
    seen: set[int] = set()
    for page in doc:
        for xref, _ext, _ftype, basefont, *_ in page.get_fonts(full=True):
            if xref in seen:
                continue
            seen.add(xref)
            try:
                buf = doc.extract_font(xref)[3]
            except Exception:
                continue
            if not buf or not _complete_font(buf):
                continue
            path = _cache_dir() / f"embedded-{hashlib.sha1(buf).hexdigest()}.ttf"
            try:
                if not path.exists():
                    import os
                    path.parent.mkdir(parents=True, exist_ok=True)
                    tmp = path.with_suffix(f".{os.getpid()}.tmp")
                    tmp.write_bytes(buf)
                    os.replace(tmp, path)  # whole file or nothing: the page helpers read it too
            except OSError:
                continue
            out.setdefault(_norm(basefont), str(path))
    try:
        doc._khmerpdf_embedded = out
    except AttributeError:
        pass
    return out


def _identify(doc: pymupdf.Document, xref: int, preferred: str | None, gids: list[int]) -> MappedDecoder | None:
    """Find which reference font the PDF's embedded font is, by glyph
    outlines - not by name, which is often renamed. The bundled and installed
    fonts are tried first (their tables are cached between documents), then
    the PDF's own complete copy of a font with this name, then its others."""
    try:
        basefont, _ext, _type, buf = doc.extract_font(xref)[:4]
    except Exception:
        return None
    if not buf:
        return None
    emb = hb.Font(hb.Face(buf))
    own = embedded_references(doc)
    name = _norm(basefont or "")
    candidates = list(dict.fromkeys(([preferred] if preferred else []) + list(reference_fonts().values())
                                    + ([own[name]] if name in own else []) + list(own.values())))
    for path in candidates:
        md = MappedDecoder(path, emb, named=path == preferred)
        if md.extend(gids) and md.drawn:
            return md
    return None


def _to_unicode(doc: pymupdf.Document, xref: int) -> dict[int, str]:
    """A font's ToUnicode map: character code (a glyph ID, for Identity-H) -> text."""
    cache = doc.__dict__.setdefault("_khmerpdf_tounicode", {}) if hasattr(doc, "__dict__") else {}
    if xref in cache:
        return cache[xref]
    m: dict[int, str] = {}
    try:
        t, v = doc.xref_get_key(xref, "ToUnicode")
        if t == "xref":
            cmap = doc.xref_stream(int(v.split()[0])).decode("latin-1")

            def text(h: str) -> str:
                return bytes.fromhex(h).decode("utf-16-be", "replace")
            for blk in re.findall(r"beginbfchar(.*?)endbfchar", cmap, re.S):
                for a, b in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]*)>", blk):
                    m[int(a, 16)] = text(b)
            for blk in re.findall(r"beginbfrange(.*?)endbfrange", cmap, re.S):
                for a, b, rest in re.findall(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(\[[^\]]*\]|<[0-9A-Fa-f]*>)",
                                             blk):
                    lo, hi = int(a, 16), int(b, 16)
                    if rest.startswith("["):
                        for i, h in enumerate(re.findall(r"<([0-9A-Fa-f]*)>", rest)):
                            m[lo + i] = text(h)
                    elif hi - lo < 65536:
                        first = text(rest[1:-1])
                        for i in range(hi - lo + 1):
                            m[lo + i] = first[:-1] + chr(ord(first[-1]) + i) if first else ""
    except Exception:
        m = {}
    cache[xref] = m
    return m


class Decoders(dict):
    """The page's decoders by normalised font name; `split` holds the fonts a
    PDF embeds in several parts under one name. Chrome and Skia put a font's
    Khmer glyphs in one subset and its Latin letters and digits in another
    ('AAAAAA+Battambang-Bold', 'BAAAAA+Battambang-Bold'), each numbering its
    glyphs its own way, and the glyph trace names both alike: each glyph is
    read with the part it came from, which its text in that part's ToUnicode
    map says."""

    def __init__(self):
        super().__init__()
        self.split: dict[str, list[tuple[dict[int, str], int, "MappedDecoder | None"]]] = {}

    def for_char(self, key: str, gid: int, uni: str) -> "MappedDecoder | None":
        parts = self.split.get(key)
        if not parts:
            return self.get(key)
        return _part_of(parts, gid, uni)[2]


def _part_of(parts: list, gid: int, uni: str):
    """The part (ToUnicode map, glyph count, ...) a glyph comes from: the one that maps it to its text;
    when none or several do (Chrome writes U+FFFD for a Khmer cluster), the largest that has the glyph."""
    fits = [p for p in parts if uni and p[0].get(gid, "")[:1] == uni[:1]]
    if len(fits) == 1:
        return fits[0]
    pool = [p for p in (fits or parts) if gid < p[1]] or fits or parts
    return max(pool, key=lambda p: p[1])


def page_decoders(page: pymupdf.Page) -> Decoders:
    """Decoders for this page's embedded fonts, keyed by normalised font name."""
    doc = page.parent
    cache = getattr(doc, "_khmerpdf_decoders", None)
    if cache is None:
        cache = {}
        try:
            doc._khmerpdf_decoders = cache
        except AttributeError:
            pass
    refs = reference_fonts()
    gids_by_key: dict[str, set[int]] = {}
    chars_by_key: dict[str, set[tuple[int, str]]] = {}  # (glyph, text): which part of a split font it is in
    for sp in page.get_texttrace():
        # (Chrome and Skia write one span per cluster: a ligature such as ណា
        # may be a span of its own whose only character is U+FFFD)
        if any(0x1780 <= c[0] <= 0x17FF for c in sp["chars"]) or any(
                0x0180 <= c[0] <= 0x024F or 0xE000 <= c[0] <= 0xF8FF or c[0] == 0xFFFD for c in sp["chars"]):
            gids_by_key.setdefault(_norm(sp["font"]), set()).update(c[1] for c in sp["chars"] if c[1] > 0)
            chars_by_key.setdefault(_norm(sp["font"]), set()).update(
                (c[1], chr(c[0]) if c[0] > 0 else "") for c in sp["chars"] if c[1] > 0)
    out = Decoders()
    fonts = page.get_fonts(full=True)
    page_keys = {_norm(f[3]) for f in fonts}
    by_name: dict[str, list[int]] = {}
    for xref, _ext, _ftype, basefont, *_ in fonts:
        by_name.setdefault(_norm(basefont), []).append(xref)
    parts: dict[int, tuple] = {}  # xref -> (ToUnicode map, glyph count), for split fonts
    for name, xrefs in by_name.items():
        if len(xrefs) > 1:
            for x in xrefs:
                try:
                    count = hb.Face(doc.extract_font(x)[3]).glyph_count
                except Exception:
                    count = 0
                parts[x] = (_to_unicode(doc, x), count)
    for xref, _ext, _ftype, basefont, *_ in fonts:
        bkey = _norm(basefont)
        name_ref = refs.get(bkey)
        # the glyph trace may name the font differently ('KhmerOSsys' vs
        # 'Khmer OS System'); link them through the reference file
        # (MuPDF also truncates long names: 'Khmer OS Siemreap Regula') - but
        # 'khmeros' is no truncation of 'khmerosbattambang' when both are fonts
        keys = {k for k in gids_by_key
                if k == bkey or (name_ref and refs.get(k) == name_ref)
                or (min(len(k), len(bkey)) >= 6 and (k.startswith(bkey) or bkey.startswith(k))
                    and k not in page_keys and refs.get(k, name_ref) == name_ref)}
        if not keys:
            continue
        gids = sorted(set().union(*(gids_by_key[k] for k in keys)))
        split = [x for x in by_name[bkey] if x in parts]
        if xref in parts:  # only the glyphs of this part of the font
            mine = [(parts[x][0], parts[x][1], x) for x in split]
            gids = sorted({g for g, u in set().union(*(chars_by_key.get(k, set()) for k in keys))
                           if _part_of(mine, g, u)[2] == xref})
            if not gids:
                continue
        try:
            if xref not in cache:
                cache[xref] = _identify(doc, xref, name_ref, gids)
            elif cache[xref] and not cache[xref].extend(gids):
                cache[xref] = None  # this page shows it isn't the same font after all
        except Exception:
            cache[xref] = None  # a font HarfBuzz can't read: show the PDF's own text
        if cache[xref]:
            for k in keys | {bkey}:
                if xref in parts:
                    out.split.setdefault(k, [])
                    out.split[k] = [p for p in out.split[k] if p[3] != xref] + [
                        (parts[xref][0], parts[xref][1], cache[xref], xref)]
                    # the plain lookup: the part with the most glyphs (a split font's Khmer)
                    best = max(out.split[k], key=lambda p: p[1])
                    out[k] = best[2]
                else:
                    out[k] = cache[xref]
    # a part that wasn't identified has no decoder: its glyphs keep the PDF's own text
    for k, ps in out.split.items():
        known = {p[3] for p in ps}
        name = next((n for n, xs in by_name.items() if known & set(xs)), None)
        out.split[k] = ps + [(parts[x][0], parts[x][1], None, x) for x in by_name.get(name, ()) if x not in known]
    return out


# --------------------------------------------------------------------------
# Building lines from the glyph stream
# --------------------------------------------------------------------------
@dataclass
class FoundLine:
    rect: pymupdf.Rect
    baseline: float
    size: float
    font: str
    color: tuple[float, float, float]
    original: str   # what the PDF's own ToUnicode says
    text: str       # recovered text (== original when nothing to recover)
    recovered: bool  # rebuilt exactly from the glyphs with a matching font
    approx: bool = False  # best-effort repair (no matching font): please check
    legacy: bool = False  # converted from a Limon (pre-Unicode) font
    trailing_space: bool = False  # the PDF's text ended with a space
    tab: float = 0.0  # a list item's text after its number: where it starts, from rect.x0 (0 = no tab)
    runs: list = field(default_factory=list)    # styled runs of `text` (empty = one style)
    shapes: list = field(default_factory=list)  # rects of letters drawn as shapes


def _decode_tokens(tokens: list[tuple[int, str, "MappedDecoder | None"]]) -> tuple[str, float]:
    """Decode run by run, so a line mixing fonts (e.g. a bold Muol word in
    Battambang text, or Latin in another font) uses the right decoder.
    Returns the text and the number of glyphs that matched no syllable."""
    out, run, cur, misses = [], [], None, 0
    for g, t, d in tokens + [(-1, "", "END")]:
        if d is not cur and run:
            if cur:
                txt, m = cur.decode_scored([(rg, rt) for rg, rt, _ in run])
                out.append(txt)
                misses += m
            else:
                out.append("".join(rt for _, rt, _ in run))
            run = []
        cur = d
        run.append((g, t, d))
    return "".join(out).replace("\xa0", " ").strip(), misses


def _subscript_da_as_in(text: str, original: str) -> str:
    """្ដ and ្ត are the same glyph in most fonts, so the decoder reads ្ត. Where the
    PDF's own text (of the page) spells a cluster with ្ដ (ម្ដង, អណ្ដើក) and never
    with ្ត, it is ្ដ."""
    if "\u17d2\u178f" not in text:
        return text
    for base in {m for m in re.findall(r"([\u1780-\u17b3])\u17d2\u178f", text)}:
        if base + "\u17d2\u178a" in original and base + "\u17d2\u178f" not in original:
            text = text.replace(base + "\u17d2\u178f", base + "\u17d2\u178a")
    return text


def _visual_order(glyphs: list) -> list:
    """Turn a logically ordered glyph stream into visual order: a glyph drawn to
    the LEFT of the current syllable's first glyph is a pre-base form (េ, ្រ)
    and moves in front of it; zero-width marks stay with their syllable.
    A stream that is already visual comes back unchanged."""
    clusters: list[list] = []
    for g in glyphs:
        mark = _is_mark(ord(g[4][0]) if g[4] else 0, g[2], g[5])
        if clusters and mark and g[2][2] - g[2][0] < 0.05 * g[5]:
            # A vowel sign or subscript (drawn with no width of its own)
            # belongs to the letter it is anchored at
            # the end of. Usually that's the syllable just drawn, but Word draws
            # a word's letters first and its marks afterwards, or a subscript
            # after the next letter - so go by position, not by order.
            letters = [c for c in clusters if not _blank(c[0]) and min(q[2][0] for q in c) < g[0] + 0.01]
            home = min(reversed(letters), key=lambda c: abs(max(q[2][2] for q in c) - g[0]),
                       default=clusters[-1])
            if _subscript(g):  # subscripts come right after their letter, before its vowels
                at = next((i for i, q in enumerate(home) if i and q[2][2] - q[2][0] < 0.05 * q[5]
                           and not _subscript(q)), len(home))
                home.insert(at, g)
            else:
                home.append(g)
        elif (clusters and not _blank(clusters[-1][0]) and not _blank(g)
              and clusters[-1][0][0] - 1.5 * g[5] < g[0] < clusters[-1][0][0] - 0.01):
            clusters[-1].insert(0, g)  # drawn just left of the syllable: pre-base (េ, ្រ)
        elif clusters and mark and not _blank(clusters[-1][0]):
            clusters[-1].append(g)
        else:
            clusters.append([g])
    # a letter drawn out of turn (Word sometimes draws a line's first letter
    # last) goes back to its place; everything else keeps its order
    placed: list[list] = []
    for c in clusters:
        x = min(q[0] for q in c)
        if placed and x < min(q[0] for q in placed[-1]) - 1.5 * c[0][5]:
            at = next((i for i, d in enumerate(placed) if min(q[0] for q in d) > x), len(placed))
            placed.insert(at, c)
        else:
            placed.append(c)
    return [g for c in placed for g in c]


@lru_cache(maxsize=4096)
def _inked(emb: hb.Font, gid: int) -> bool:
    return bool(_outlines(emb, gid))


def _blank(g) -> bool:
    """A space or word break: it starts no syllable and takes no marks."""
    return not g[4].strip(" \u200b\xa0")


def _subscript(g) -> bool:
    """A subscript consonant glyph (or the COENG sign), drawn with no width."""
    t = g[4][:1]
    return t == "\u17d2" or ("\u1780" <= t <= "\u17a2" and g[2][2] - g[2][0] < 0.05 * g[5])


SPLIT_GAP_EM = 3.0  # a horizontal jump bigger than this starts a new line segment
RULE_MAX = 3.0      # a filled rectangle thinner than this (pt) is a ruling line


@dataclass
class Rules:
    """Ruling lines on a page (table borders, underlines, separators)."""
    h: list[tuple[float, float, float]]   # horizontal: (x0, x1, y)
    v: list[tuple[float, float, float]]   # vertical: (y0, y1, x)

    # Kept sorted by position, so a question only looks at the rules near the
    # place asked about (a CAD drawing has a hundred thousand of them).
    def __post_init__(self):
        self.h = sorted(self.h, key=lambda r: r[2])
        self.v = sorted(self.v, key=lambda r: r[2])

    def __getstate__(self):  # (sent between processes: the positions are rebuilt there)
        return {"h": self.h, "v": self.v}

    @cached_property
    def _hy(self) -> list[float]:
        return [r[2] for r in self.h]

    @cached_property
    def _vx(self) -> list[float]:
        return [r[2] for r in self.v]

    def vertical_between(self, x0: float, x1: float, y: float) -> bool:
        """A vertical rule crossing height y somewhere between x0 and x1."""
        i, j = bisect_left(self._vx, x0 - 0.5), bisect_right(self._vx, x1 + 0.5)
        return any(a - 1 <= y <= b + 1 for a, b, _x in self.v[i:j])

    def horizontal_between(self, y0: float, y1: float, x0: float, x1: float) -> bool:
        """A horizontal rule between heights y0 and y1, overlapping x0..x1."""
        i, j = bisect_right(self._hy, y0), bisect_left(self._hy, y1)
        return any(a < x1 and b > x0 for a, b, _y in self.h[i:j])


_OWN_STREAM = re.compile(rb"^\s*q /KL\d+ Do Q\s*$")  # a line this app wrote (engine._write_line)


def page_rules(page: pymupdf.Page) -> Rules:
    """Table borders and other ruling lines: stroked straight lines, thin
    filled rectangles, and the edges of stroked rectangles. (Glyph outlines,
    including the ones this app draws, are filled curves and don't count.)
    Cached per page: they only change when the PDF's own content does, not
    when this app adds or edits text."""
    doc = page.parent
    cache = getattr(doc, "_khmerpdf_rules", None)
    if cache is None:
        cache = {}
        try:
            doc._khmerpdf_rules = cache
        except AttributeError:
            pass
    key = tuple(x for x in page.get_contents() if not _OWN_STREAM.match(doc.xref_stream(x) or b""))
    hit = cache.get(page.xref)
    if hit and hit[0] == key:
        return hit[1]
    rules = _find_rules(page)
    cache[page.xref] = (key, rules)
    return rules


HEAVY_PAGE = 400_000  # bytes of drawing (compressed, as stored; ~10x that unpacked): a CAD plan or map


def _drawing_size(page: pymupdf.Page) -> int:
    """How much drawing the page has: its content streams and forms, as stored."""
    doc = page.parent
    xrefs = list(page.get_contents()) + [x[0] for x in page.get_xobjects()]
    total = 0
    for x in xrefs:
        try:
            total += len(doc.xref_stream_raw(x) or b"")
        except Exception:
            pass
    return total


def _rules_from_outlines(page: pymupdf.Page) -> Rules:
    """Rules of a very heavy page (a CAD plan: hundreds of thousands of lines)
    from the outlines MuPDF reports while reading the text - several times
    faster than going through every path. A shape counts by its box: a thin
    one is a rule, a stroked rectangle gives its four sides. (A polyline drawn
    as one shape is missed, which only matters for tables drawn that way.)"""
    h: list = []
    v: list = []
    tp = page.get_textpage(flags=pymupdf.TEXT_COLLECT_VECTORS)
    for b in tp.extractDICT()["blocks"]:
        if b.get("type") != 3:
            continue
        x0, y0, x1, y1 = b["bbox"]
        w, ht = x1 - x0, y1 - y0
        stroked = b.get("stroked")
        thin = RULE_MAX + (3.0 if stroked else 0.0)  # (a stroked shape's box includes the line's width)
        if ht <= thin and w > 2 and ht < w:
            h.append((x0, x1, (y0 + y1) / 2))
        elif w <= thin and ht > 2 and w < ht:
            v.append((y0, y1, (x0 + x1) / 2))
        elif stroked and b.get("isrect"):
            h += [(x0, x1, y0), (x0, x1, y1)]
            v += [(y0, y1, x0), (y0, y1, x1)]
    return Rules(h, v)


def _find_rules(page: pymupdf.Page) -> Rules:
    if _drawing_size(page) > HEAVY_PAGE:
        try:
            return _rules_from_outlines(page)
        except Exception:
            pass
    h: list = []
    v: list = []

    def edge(x0, y0, x1, y1):
        if abs(y1 - y0) < 0.5 and abs(x1 - x0) > 2:
            h.append((min(x0, x1), max(x0, x1), (y0 + y1) / 2))
        elif abs(x1 - x0) < 0.5 and abs(y1 - y0) > 2:
            v.append((min(y0, y1), max(y0, y1), (x0 + x1) / 2))

    def box(it, stroked):
        r = pymupdf.Rect(it[1]) if it[0] == "re" else pymupdf.Quad(it[1]).rect
        if r.height <= RULE_MAX < r.width:
            edge(r.x0, (r.y0 + r.y1) / 2, r.x1, (r.y0 + r.y1) / 2)
        elif r.width <= RULE_MAX < r.height:
            edge((r.x0 + r.x1) / 2, r.y0, (r.x0 + r.x1) / 2, r.y1)
        elif stroked:
            edge(r.x0, r.y0, r.x1, r.y0)
            edge(r.x0, r.y1, r.x1, r.y1)
            edge(r.x0, r.y0, r.x0, r.y1)
            edge(r.x1, r.y0, r.x1, r.y1)

    try:
        paths = page.get_cdrawings()  # the fast variant: plain tuples
    except Exception:
        return Rules(h, v)
    happend, vappend = h.append, v.append
    for path in paths:
        if "s" in (path.get("type") or ""):
            # (inlined: a CAD drawing has hundreds of thousands of these segments)
            for it in path["items"]:
                kind = it[0]
                if kind == "l":
                    (x0, y0), (x1, y1) = it[1], it[2]
                    dx, dy = x1 - x0, y1 - y0
                    if -0.5 < dy < 0.5:
                        if dx > 2:
                            happend((x0, x1, (y0 + y1) / 2))
                        elif dx < -2:
                            happend((x1, x0, (y0 + y1) / 2))
                    elif -0.5 < dx < 0.5:
                        if dy > 2:
                            vappend((y0, y1, (x0 + x1) / 2))
                        elif dy < -2:
                            vappend((y1, y0, (x0 + x1) / 2))
                elif kind == "re" or kind == "qu":
                    box(it, True)
        else:  # filled only: thin rectangles are rules, nothing else is
            for it in path["items"]:
                if it[0] == "re" or it[0] == "qu":
                    box(it, False)
    return Rules(h, v)


ZWSP_GAP_EM = 0.15  # a "space" that leaves less of a gap than this is an invisible word break


def _invisible_spaces(gl: list) -> list:
    """Word (and Khmer OS's own documents) separate Khmer words with ZERO WIDTH
    SPACE; Distiller writes it as the font's space glyph and pulls the next
    letters back over it, and the text layer says " ". Judge by the page:
    a space that leaves no visible gap becomes U+200B again."""
    # (a mark drawn with no width belongs to the letter before it: Chrome puts ី and subscripts
    # at the letter's end, where a following space starts, which isn't the next word)
    boxes = sorted((g[2][0], g[2][2]) for g in gl if g[4].strip() and g[2][2] - g[2][0] > 0.01 * g[5])
    if not boxes:
        return gl
    out, spaces = [], []
    for g in gl:
        if g[4] == " ":
            x, eps = g[0], 0.05 * g[5]
            left = max((b for a, b in boxes if b <= x + eps), default=None)   # where the text before ends
            right = min((a for a, b in boxes if a >= x - eps), default=None)  # where the text after starts
            gap = right - left if left is not None and right is not None else ZWSP_GAP_EM * g[5]
            # Distiller also writes "space, then word break" at one spot: one space is enough
            if gap < ZWSP_GAP_EM * g[5] or any(abs(x - s) < eps for s in spaces):
                g = g[:3] + (-1, "\u200b") + g[5:]  # not decodable: keep the word break as it is
            else:
                spaces.append(x)
        out.append(g)
    return out


COLUMN_GAP_EM = 1.0  # gaps at least this wide may be a table's column gutter
COLUMN_ROWS = 3      # ...when this many nearby lines have one in the same place


def _gaps(seg: dict) -> list[tuple[float, float]]:
    """Wide horizontal gaps inside a line segment, left to right."""
    gl = sorted(seg["glyphs"], key=lambda g: g[2][0])
    out, right = [], gl[0][2][2]
    for g in gl[1:]:
        if g[2][0] - right > COLUMN_GAP_EM * g[5]:
            out.append((right, g[2][0]))
        right = max(right, g[2][2])
    return out


def _split_columns(segments: list[dict]) -> list[dict]:
    """Split segments at the column gutters of a table without borders: wide
    gaps in the same place on several nearby lines, with the text after them
    starting (or the text before them ending) at the same x. The wide spaces
    of justified text never line up like that."""
    gaps = [_gaps(s) for s in segments]
    if sum(map(len, gaps)) < COLUMN_ROWS:
        return segments
    out = []
    for i, s in enumerate(segments):
        size = max(g[5] for g in s["glyphs"])
        cuts = []
        for a, b in gaps[i]:
            starts, ends = [b], [a]
            for j, t in enumerate(segments):
                if j != i and abs(t["baseline"] - s["baseline"]) <= 8 * size:
                    for c, d in gaps[j]:
                        if c < b and d > a:
                            starts.append(d)
                            ends.append(c)
            if len(starts) >= COLUMN_ROWS and (max(starts) - min(starts) <= 2 or max(ends) - min(ends) <= 2):
                cuts.append((a + b) / 2)
        cuts = _keep_list_markers(s, sorted(cuts))
        if not cuts:
            out.append(s)
            continue
        edges = [-1e9] + cuts + [1e9]
        for lo, hi in zip(edges, edges[1:]):
            gl = [g for g in s["glyphs"] if lo <= (g[2][0] + g[2][2]) / 2 < hi]  # keeps the drawing order
            if gl:
                piece = {"baseline": s["baseline"], "glyphs": gl,
                         "x0": min(g[2][0] for g in gl), "x1": max(g[2][2] for g in gl)}
                if "tab_x" in s and lo <= s["tab_x"] < hi:
                    piece["tab_x"] = s["tab_x"]
                out.append(piece)
    return out


_LIST_MARKER = re.compile(r"^\s*(?:[0-9០-៩]{1,3}|[a-zA-Zក-អ])[.)]\s*$|^\s*\(?[0-9០-៩a-zA-Z]{1,3}\)\s*$"
                          r"|^\s*[-•▪◦●○■□➢►✓–]\s*$")


def _keep_list_markers(seg: dict, cuts: list[float]) -> list[float]:
    """No cut right after a list item's number or bullet ('២.' tab 'text'):
    the number belongs to its text, though a tab lines it up like a column."""
    keep, lo, text_before = [], -1e9, False
    for c in cuts:
        piece = "".join(g[4] for g in sorted(seg["glyphs"], key=lambda g: g[2][0])
                        if lo <= (g[2][0] + g[2][2]) / 2 < c)
        if _LIST_MARKER.match(piece) and not text_before and "tab_x" not in seg:
            # the text after the tab starts here: kept when the line is rewritten
            seg["tab_x"] = min((g[2][0] for g in seg["glyphs"] if (g[2][0] + g[2][2]) / 2 >= c
                                and g[4].strip()), default=c)
            continue
        keep.append(c)
        lo = c
        text_before = text_before or bool(piece.strip())
    return keep


LIST_GAP_EM = 0.6  # a bullet or number this far from its text was lined up with a tab


def _list_tab(seg: dict) -> None:
    """A line starting with a bullet or number set apart from its text ('●'
    tab 'text', as Word writes lists): the text's start is kept as the tab,
    whether or not the gap is wide enough to look like a table column."""
    if "tab_x" in seg:
        return
    gl = [g for g in sorted(seg["glyphs"], key=lambda g: g[2][0]) if not _blank(g)]
    for i in range(1, min(len(gl), 5)):
        if gl[i][2][0] - max(g[2][2] for g in gl[:i]) > LIST_GAP_EM * gl[i][5]:
            if _LIST_MARKER.match("".join(g[4] for g in gl[:i])):
                seg["tab_x"] = gl[i][2][0]
            return


JOIN_GAP_EM = 8.0  # widest justified gap rejoined


def _rejoin_justified(segments: list[dict], rules: Rules) -> list[dict]:
    """A justified line can have a gap wide enough to split it (one long word
    pushed to the next line). Join the pieces again when a nearby line runs
    from the first piece's start past the gap to (at least) the last piece's
    end: one paragraph. Table cells never have such a neighbour."""
    out = list(segments)  # (keeps the order lines were found in)
    ordered = sorted(out, key=lambda s: (s["baseline"], s["x0"]))
    i = 0
    while i < len(ordered) - 1:
        a, b = ordered[i], ordered[i + 1]
        size = max(g[5] for g in a["glyphs"])
        if (abs(a["baseline"] - b["baseline"]) < 0.5 and a["x1"] < b["x0"] < a["x1"] + JOIN_GAP_EM * size
                and not (rules.v and rules.vertical_between(a["x1"], b["x0"], a["baseline"] - 0.3 * size))
                and any(t is not a and t is not b and 0 < abs(t["baseline"] - a["baseline"]) <= 3 * size
                        and abs(t["x0"] - a["x0"]) <= 2 and t["x1"] >= b["x1"] - 0.5 * size  # marks overhang
                        and not _gaps(t) for t in out)):
            joined = {"baseline": a["baseline"], "glyphs": a["glyphs"] + b["glyphs"],
                      "x0": a["x0"], "x1": b["x1"]}
            out[next(k for k, t in enumerate(out) if t is a)] = joined
            out.remove(b)
            ordered[i] = joined
            del ordered[i + 1]
        else:
            i += 1
    return out


def _is_mark(ucs: int, bbox, size: float) -> bool:
    return 0x17B6 <= ucs <= 0x17D3 or ucs == 0x17DD or (bbox[2] - bbox[0]) < 0.05 * size


def find_lines(page: pymupdf.Page, skip_fonts: tuple[str, ...] = (),
               rules: Rules | None = None) -> list[FoundLine]:
    """Group the page's glyphs into visual lines and recover their text.

    MuPDF's own line splitting can separate a Khmer consonant from its vowel
    mark in justified text (marks are drawn with their own offsets), so we
    group by baseline ourselves, keep the PDF's drawing order (= visual glyph
    order, which the decoder needs), and split only at large gaps - or where
    a vertical rule (a table border) runs between two glyphs.
    """
    rules = rules if rules is not None else page_rules(page)
    decs = page_decoders(page)
    split = getattr(decs, "split", {})  # fonts in several parts (see Decoders)
    glyphs = []  # (x, y, bbox, gid, text, size, font, color, decoder, (bold, italic, shape rect))
    seen: set[tuple] = set()  # Word draws bold text twice (fill, then outline) in the same place
    shapes = None
    for sp in page.get_texttrace():
        if sp["font"] in skip_fonts:
            continue
        hidden = sp.get("type") == 3 or sp.get("opacity", 1) == 0
        if hidden and shapes is None:
            shapes = _text_shapes(page)
        if sp.get("type") == 3 and not shapes:
            continue  # an OCR layer or other hidden text
        fkey = _norm(sp["font"])
        dec = decs.get(fkey)
        col = tuple(sp["color"])[:3] if len(sp["color"]) >= 3 else (sp["color"][0],) * 3
        bold = bool(sp.get("flags", 0) & 16) or is_bold_name(sp["font"])
        italic = bool(sp.get("flags", 0) & 2) or is_italic_name(sp["font"])
        span_shapes: list = [None] * len(sp["chars"])
        if hidden:
            # invisible text over vector shapes: a browser drew the letters as
            # shapes (its synthetic bold) and laid searchable text on top
            for i, c in enumerate(sp["chars"]):
                cx, cy = (c[3][0] + c[3][2]) / 2, (c[3][1] + c[3][3]) / 2
                span_shapes[i] = next((sh for sh in shapes or () if sh[0].x0 <= cx <= sh[0].x1
                                       and sh[0].y0 <= cy <= sh[0].y1 and sh[0].height <= 1.6 * sp["size"]), None)
            # a mark whose box lies off its letter's shape is still part of it
            found = [i for i, sh in enumerate(span_shapes) if sh is not None]
            if found:
                span_shapes = [sh if sh is not None else span_shapes[min(found, key=lambda j: abs(j - i))]
                               for i, sh in enumerate(span_shapes)]
        for c, shape in zip(sp["chars"], span_shapes):
            if hidden and shape is None and sp.get("type") == 3:
                continue
            style = (bold or shape is not None, italic, shape[0] if shape is not None else None)
            gcol = shape[1] if shape is not None else col
            uni = chr(c[0]) if c[0] > 0 else ""
            if fkey in split:
                dec = decs.for_char(fkey, c[1], uni)
            if uni == " " and dec is not None and c[1] >= 0 and _inked(dec.emb, c[1]):
                # Word maps some letters (ណ in Khmer OS) to " " in the text layer;
                # the outline says it is a letter, so let the decoder read it
                uni = "\ufffd"
            if c[1] < 0 and glyphs:  # continuation of the previous glyph's ToUnicode text
                g = glyphs[-1]
                glyphs[-1] = g[:4] + (g[4] + uni,) + g[5:]
                continue
            key = (c[1], c[0], round(c[2][0] * 4), round(c[2][1] * 4), sp["font"])
            if key in seen:
                continue
            seen.add(key)
            glyphs.append((c[2][0], c[2][1], c[3], c[1], uni, sp["size"], sp["font"], gcol, dec, style))
    if not glyphs:
        return []

    # 1. baselines from base glyphs (marks may sit at their own y offsets)
    ys = sorted(g[1] for g in glyphs if not _is_mark(ord(g[4][0]) if g[4] else 0, g[2], g[5]))
    rows: list[list[float]] = []
    for y in ys:
        if rows and y - rows[-1][-1] <= 1.5:
            rows[-1].append(y)
        else:
            rows.append([y])
    baselines = [max(set(r), key=r.count) for r in rows]

    # 2. assign glyphs to baselines in drawing order; split segments at big jumps
    segments: list[dict] = []
    open_seg: dict[int, dict] = {}
    for g in glyphs:
        x, y, bbox, gid, uni, size, font, col, dec, _style = g
        bi = min(range(len(baselines)), key=lambda i: abs(baselines[i] - y))
        if abs(baselines[bi] - y) > 1.2 * size:
            continue
        seg = open_seg.get(bi)
        if seg is not None and rules.v and (
                rules.vertical_between(seg["x1"], bbox[0], baselines[bi] - 0.3 * size)
                or rules.vertical_between(bbox[2], seg["x0"], baselines[bi] - 0.3 * size)):
            seg = None  # the next table cell
        if seg is None or not (seg["x0"] - SPLIT_GAP_EM * size <= x <= seg["x1"] + SPLIT_GAP_EM * size):
            seg = {"baseline": baselines[bi], "x0": x, "x1": x, "glyphs": []}
            segments.append(seg)
            open_seg[bi] = seg
        seg["glyphs"].append(g)
        seg["x0"] = min(seg["x0"], bbox[0])
        seg["x1"] = max(seg["x1"], bbox[2])

    segments = _rejoin_justified(_split_columns(segments), rules)
    for seg in segments:
        seg["glyphs"] = _invisible_spaces(seg["glyphs"])
        _list_tab(seg)

    # 3. decode each segment
    out: list[FoundLine] = []
    page_text = None
    for seg in segments:
        gl = seg["glyphs"]
        raw = "".join(g[4] for g in gl).replace("\xa0", " ")
        original = raw.strip()
        if not re.sub(r"[\s\u17b6-\u17d3\u17dd\u200b]", "", original):
            continue
        text = original
        legacy = any(legacy_family(g[6]) for g in gl)
        if legacy:
            # Limon, ABC...: convert the font's codes, run by run (Latin words may be in another font)
            runs = [(k, "".join(g[4] for g in grp)) for k, grp in itertools.groupby(gl, key=lambda g: legacy_family(g[6]))]
            text = "".join(to_unicode(t, k) if k else t for k, t in runs).replace("\xa0", " ").strip()
        elif any(g[8] for g in gl):
            # Word draws glyphs in visual order; other tools draw them in logical
            # order with explicit positions. Try the drawing order and the
            # left-to-right order; keep whichever matches more known syllables.
            # On a tie, left-to-right wins: it is the order the reference
            # dictionary is built in (drawn ហ េ ង also decodes, wrongly, as ហ + ងេ).
            candidates = []
            for order in (_visual_order(gl), gl):
                candidates.append(_decode_tokens([(g[3] if g[8] else -1, g[4], g[8]) for g in order]))
            text = min(candidates, key=lambda c: c[1])[0]
            if "\u17d2\u178f" in text:
                if page_text is None:  # the PDF's own text (a glyph trace has U+FFFD for clusters)
                    try:
                        page_text = page.get_text()
                    except Exception:
                        page_text = ""
                text = _subscript_da_as_in(text, page_text)
        approx = False
        if not legacy and text == original and looks_broken(original):
            repaired = repair_visual_order(_visual_order(gl))  # normalise logical-order streams first
            if repaired and repaired != original:
                text, approx = repaired, True
        rect = pymupdf.Rect(seg["x0"], min(g[2][1] for g in gl), seg["x1"], max(g[2][3] for g in gl))
        bases = [g for g in gl if not _is_mark(ord(g[4][0]) if g[4] else 0, g[2], g[5])] or gl
        # the line's font is its regular (unstyled) text's, when it has some
        plain_bases = [g for g in bases if not g[9][0] and not g[9][1]] or bases
        main = max(set((g[5], g[6], g[7]) for g in plain_bases),
                   key=lambda k: sum(1 for g in plain_bases if (g[5], g[6], g[7]) == k))
        runs = _line_runs(gl, text, main, legacy) if not approx else []
        recovered = text != original and not approx
        tab = 0.0
        if seg.get("tab_x") and seg["tab_x"] > rect.x0:
            tabbed = re.sub(r"^\s*([0-9០-៩]{1,3}[.)]|[a-zA-Zក-អ][.)]|\(?[0-9០-៩a-zA-Z]{1,3}\)|[-•▪◦●○■□➢►✓–])"
                            r"[\s\u200b]*", "\\1\t", text, count=1)
            if tabbed != text:
                from .styles import align_runs
                text, tab = tabbed, seg["tab_x"] - rect.x0
                runs = align_runs(runs, text) if runs else runs
        shape_rects = list({id(g[9][2]): g[9][2] for g in gl if g[9][2] is not None}.values())
        out.append(FoundLine(rect=rect, baseline=seg["baseline"], size=round(main[0] * 2) / 2,
                             font=main[1], color=main[2], original=original, text=text,
                             recovered=recovered, approx=approx,
                             legacy=legacy, trailing_space=raw != raw.rstrip(), tab=tab,
                             runs=runs, shapes=shape_rects))
    return out


def _text_shapes(page: pymupdf.Page) -> list[tuple[pymupdf.Rect, tuple[float, float, float]]]:
    """Filled vector shapes that may be letters (not rectangles or lines):
    their area and fill colour."""
    out = []
    try:
        drawings = page.get_drawings()
    except Exception:
        return out
    for d in drawings:
        if d.get("type") not in ("f", "fs") or not d.get("fill"):
            continue
        r = d["rect"]
        if r.height > 60 or r.height < 0.3:
            continue  # (table cells are told apart by height, against the text's size)
        out.append((pymupdf.Rect(r), tuple(d["fill"])[:3]))
    return out


def _line_runs(gl: list, text: str, main: tuple, legacy: bool) -> list:
    """The line's text cut into styled runs - bold, italic, another font or
    colour - each decoded separately (styles change between clusters). Empty
    when the whole line is one style, or the pieces don't add up to `text`."""
    from .styles import Style, merge
    _b = is_bold_name
    if legacy:
        return []

    def own_key(g):
        bold, italic, _shape = g[9]
        fam = "" if _norm(g[6]) == _norm(main[1]) else g[6]
        col = None if sum(abs(a - b) for a, b in zip(g[7], main[2])) < 0.15 else tuple(round(v, 3) for v in g[7])
        return (fam, bold and not _b(main[1]), italic, col)
    keys, prev = [], None
    for g in gl:
        k = own_key(g)
        # a mark (់ ិ ...) or word break belongs to the letter before it
        # (not េ ែ ៃ: drawn before their consonant, they belong to the letter after)
        c0 = g[4][:1]
        if prev is not None and (not g[4].strip() and g[4] != " " or c0 == "\u17d2"
                                 or KHMER_MARK.match(c0 or "x") and not "\u17c1" <= c0 <= "\u17c3"):
            k = prev
        keys.append(k)
        prev = k
    groups = [(k, [g for _, g in grp]) for k, grp in itertools.groupby(zip(keys, gl), key=lambda kg: kg[0])]
    if len(groups) == 1:
        fam, bold, italic, col = groups[0][0]
        return [(text, Style("", bold, italic, col))] if bold or italic else []
    # a Latin word set in another font (Roboto for TOYOTA) is not a style:
    # only bold, italic and colour changes, and Khmer in another font, count
    def matters(k, grp):
        fam, bold, italic, col = k
        return bold or italic or col or (fam and any("\u1780" <= c <= "\u17ff" for g in grp for c in g[4]))
    if not any(matters(k, grp) for k, grp in groups):
        return []
    pieces = []
    for k, grp in groups:
        if any(g[8] for g in grp):
            cands = [_decode_tokens([(g[3] if g[8] else -1, g[4], g[8]) for g in order])
                     for order in (_visual_order(grp), grp)]
            t = min(cands, key=lambda c: c[1])[0]
        else:
            t = "".join(g[4] for g in grp).replace("\xa0", " ")
        fam, bold, italic, col = k if matters(k, grp) else ("", False, False, None)
        pieces.append((t, Style(fam, bold, italic, col)))
    # decoding pieces separately may trim their spaces: put them back
    joined = "".join(t for t, _ in pieces)
    if re.sub(r"\s", "", joined) != re.sub(r"\s", "", text):
        return []
    from .styles import align_runs
    return align_runs(merge(pieces), text)


# --------------------------------------------------------------------------
# Best-effort repair when no matching font is available
# --------------------------------------------------------------------------
_PREBASE_VOWELS = ("\u17c1", "\u17c2", "\u17c3")       # េ ែ ៃ
_SPLIT_VOWELS = {("\u17c1", "\u17b6"): "\u17c4",        # េ + ា = ោ
                 ("\u17c1", "\u17b8"): "\u17be",        # េ + ី = ើ
                 ("\u17c1", "\u17c5"): "\u17c5"}        # េ + ៅ-tail = ៅ


def _is_base(t: str) -> bool:
    return bool(t) and "\u1780" <= t[0] <= "\u17b3"


def repair_visual_order(glyphs: list) -> str:
    """Rebuild logical Khmer from a glyph run whose PDF text mapping is broken,
    using only the PDF's own mapping plus Khmer rules (no font needed):
      * a consonant glyph with (almost) no width is a subscript -> add COENG
      * pre-base vowels (េ ែ ៃ) and the pre-base ្រ move after their consonant
        (and its subscripts); េ + ា -> ោ, េ + ី -> ើ
      * junk characters (Latin Ext-B, private use, U+FFFD) are dropped
    Good for most syllables; ligature glyphs mapped to junk are lost."""
    toks: list[str] = []
    for g in glyphs:
        t = _JUNK.sub("", g[4])
        if not t:
            continue
        w = g[2][2] - g[2][0]
        em = w / g[5] if g[5] else 0
        if len(t) == 1 and "\u1780" <= t <= "\u17a2":
            if w < 0.05 * g[5] and toks:
                t = "\u17d2" + t                      # zero-width consonant = subscript
        elif t == "\u17d2" and em > 0.1:
            t = "\u17d2\u179a"                        # a COENG with width = the pre-base ្រ
        toks.append(t)
    out: list[str] = []
    i = 0
    while i < len(toks):
        pre_vowel, pre_ro = None, False
        while i < len(toks) and (toks[i] in _PREBASE_VOWELS or toks[i] == "\u17d2\u179a"):
            nxt = next((t for t in toks[i + 1:] if t not in _PREBASE_VOWELS and t != "\u17d2\u179a"), "")
            if not _is_base(nxt):
                break
            if toks[i] == "\u17d2\u179a":
                pre_ro = True
            else:
                pre_vowel = toks[i]
            i += 1
        if i >= len(toks):
            out += [pre_vowel or ""] + (["\u17d2\u179a"] if pre_ro else [])
            break
        if pre_vowel is None and not pre_ro:
            out.append(toks[i])
            i += 1
            continue
        out.append(toks[i])  # the base consonant
        i += 1
        while i < len(toks) and toks[i].startswith("\u17d2") and toks[i] != "\u17d2\u179a":
            out.append(toks[i])  # its subscripts
            i += 1
        if pre_ro:
            out.append("\u17d2\u179a")
        while i < len(toks) and toks[i] in ("\u17c9", "\u17ca"):
            out.append(toks[i])  # register shifter (៉ ៊) comes before the vowel
            i += 1
        if pre_vowel:
            if i < len(toks) and (pre_vowel, toks[i]) in _SPLIT_VOWELS:
                out.append(_SPLIT_VOWELS[(pre_vowel, toks[i])])
                i += 1
            else:
                out.append(pre_vowel)
    return "".join(out).replace("\xa0", " ").strip()


# --------------------------------------------------------------------------
# Detecting broken text when we cannot decode it
# --------------------------------------------------------------------------
_VISUAL_ORDER = re.compile(r"(?:^|[\s​])[េ-ៃ][ក-អ]")  # េក at word start
_DOUBLE_MARK = re.compile(r"([ិ-ៅំ-៑])\1")              # ិិ
_LONE_MARK = re.compile(r"(?:^|\s)[ា-៑]")                           # mark after a space
_JUNK = re.compile("[\u0180-\u024f\ue000-\uf8ff\ufffd]")  # Latin Ext-B (Word junk: ǒ ƞ ǎ), not é ñ ü


def looks_broken(text: str) -> bool:
    """Heuristic for Khmer text that was extracted in visual order or with
    unmapped glyphs (what most Word-made Khmer PDFs give)."""
    if not re.search(r"[ក-៿]", text):
        return bool(_JUNK.search(text)) and len(_JUNK.findall(text)) >= max(1, len(text.strip()) // 5)
    return bool(_VISUAL_ORDER.search(text) or _DOUBLE_MARK.search(text)
                or _LONE_MARK.search(text) or _JUNK.search(text))
