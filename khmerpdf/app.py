"""KhmerPDF Editor - desktop GUI (PySide6)."""
from __future__ import annotations

import os
from collections import OrderedDict
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pymupdf
from PySide6.QtCore import (QEvent, QEventLoop, QItemSelectionModel, QObject, QPoint, QPointF, QRect, QRectF,
                            QSettings, QSize, Qt, QTimer,
                            QUrl, Signal)
from PySide6.QtGui import (QAction, QActionGroup, QColor, QDesktopServices, QFont, QFontDatabase, QFontMetricsF,
                           QGuiApplication, QIcon, QImage, QKeySequence, QPainter, QPen, QPixmap, QTextBlockFormat,
                           QTextCharFormat, QTextCursor, QTextFormat, QTransform)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QColorDialog, QComboBox, QDialog,
                               QDoubleSpinBox, QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel,
                               QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QMessageBox,
                               QPlainTextEdit, QProgressDialog, QPushButton, QScrollArea, QSizePolicy, QTextEdit,
                               QSlider, QSpinBox, QStackedWidget, QStyle, QStyledItemDelegate, QStyleFactory,
                               QTabBar, QToolBar, QToolButton, QVBoxLayout, QWidget)

from . import __version__, ocr, updater
from . import annots as AN
from . import marks as M
from .styles import Style, merge as merge_runs, register as register_font
from . import forms as F
from . import pages as P
from . import combine as C
from . import gather as G
from . import helpers as HP
from . import pagework as PW
from . import images as I
from . import export as X
from . import fontindex as FI
from . import compress as Z
from . import pagetools as PT
from . import protect as PR
from .compress_window import CompressDialog
from .annots import Annot
from .recover import page_rules
from . import theme as T
from .engine import (Paragraph, Picture, TextLine, add_ocr_layer, bundled_fonts, convert_legacy,
                     delete_paragraph, delete_picture, edit_text, insert_khmer_text, load_font, match_font, norm_font_name,
                     move_picture, paragraphs, pictures, replace_picture, search, system_khmer_fonts,
                     text_lines, write_paragraph, ocr_area, system_latin_fonts, latin_key, LATIN_EQUIVALENTS)

APP_NAME = "KhmerPDF Editor"


def _luminance(c: QColor) -> float:
    def ch(v: float) -> float:
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    return 0.2126 * ch(c.redF()) + 0.7152 * ch(c.greenF()) + 0.0722 * ch(c.blueF())


def readable_background(paper: QColor, text: QColor) -> QColor:
    """The edit box's background: the colour behind the text on the page, so
    it looks as it does there - unless the text would be hard to read on it
    (white text on white), then white or dark, whichever suits the text."""
    def contrast(a: QColor, b: QColor) -> float:
        la, lb = sorted((_luminance(a), _luminance(b)), reverse=True)
        return (la + 0.05) / (lb + 0.05)
    if contrast(paper, text) >= 3.0:
        return paper
    white, dark = QColor("white"), QColor("#2b2b2b")
    return white if contrast(white, text) >= contrast(dark, text) else dark
SCREEN_DPI = 96
UNDO_LIMIT = 30
ZWSP = "​"
RECENT_MAX = 8
THUMB_W = 112
WHEEL_FLIP = 120  # wheel movement past the end of a page that turns to the next one (one notch)
# what each open document (tab) keeps of its own
# A page the helper hasn't read within this many seconds shows its picture (or its thumbnail) first,
# with "Reading the page…", and fills in when the helper is done
PAGE_WAIT = float(os.environ.get("KHMERPDF_PAGE_WAIT", "0.15"))
DOC_STATE = ("doc", "path", "page_no", "zoom", "undo_stack", "redo_stack", "dirty", "search_hits", "_dismissed",
             "untitled", "protection")


def resource_path(*parts: str) -> Path:
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
    return base.joinpath(*parts)


IMAGE_FILES = "Images (*.png *.jpg *.jpeg *.bmp *.gif *.tif *.tiff)"


def block_rect(para) -> pymupdf.Rect:
    """The paragraph's box: its wrap width, and the height of its lines.
    (A picture's box is just its rectangle.)"""
    if isinstance(para, (Picture, Annot)):
        return pymupdf.Rect(para.rect)
    r = para.rect
    return pymupdf.Rect(min(para.x, r.x0), r.y0, max(para.x + para.width, r.x1), r.y1)


# --------------------------------------------------------------------------
# Font registry: our engine fonts + the same files registered with Qt
# --------------------------------------------------------------------------
def _has_khmer(text: str) -> bool:
    return any("\u1780" <= ch <= "\u17ff" or "\u19e0" <= ch <= "\u19ff" for ch in text or "")


class Fonts:
    def __init__(self):
        self.paths: dict[str, str] = {}
        self.families: dict[str, str] = {}
        self.added: list[str] = []  # reference fonts found for a PDF since (for the font list)
        for name, path in bundled_fonts().items():
            self.add(name, path)
        for name, path in system_khmer_fonts().items():
            # skip installed copies of fonts we already ship (e.g. Khmer OS)
            if name not in self.paths and not match_font(self.paths, Path(path).name):
                self.add(name, path)
        # English fonts (Arial, Times New Roman, Calibri... or their Linux look-alikes), after the Khmer ones.
        # Khmer typed in them is drawn in Khmer OS (the fallback for letters a font doesn't have).
        self.latin: list[str] = []
        for fam, styles in system_latin_fonts().items():
            if fam not in self.paths:
                self.add(fam, styles["Regular"])
                self.latin.append(fam)
                if "Bold" in styles:
                    register_font(f"{fam} Bold", styles["Bold"])

    def add(self, name: str, path: str, family: str = "") -> str:
        """Offer a font. `family`: its Qt family, for a font in a collection (.ttc) that has several."""
        fid = QFontDatabase.addApplicationFont(FI.font_file(path)[0])
        fams = QFontDatabase.applicationFontFamilies(fid) if fid >= 0 else []
        self.paths[name] = path
        self.families[name] = family if family in fams else fams[0] if fams else "Sans Serif"
        register_font(name, path)
        return name

    def name_of(self, family: str) -> str | None:
        """The font name for a Qt font family (the editor's text formats)."""
        return next((n for n, f in self.families.items() if f == family), None)

    def find(self, pdf_font: str, khmer: bool = False) -> str | None:
        """The font to edit a PDF's font with: one already offered, else the
        same font among those kept for reading PDFs (Google's Siemreap,
        Kantumruy, Moul... in fonts/reference), which is then offered too.
        `khmer`: for Khmer text, a font installed on this computer is used only if it has Khmer
        letters (else the text is edited as before 0.7.17: in a Khmer font)."""
        if not pdf_font:
            return None
        name = match_font(self.paths, pdf_font)
        if name:
            return name
        from .recover import FONT_DIR as _FD
        key = norm_font_name(pdf_font)
        for p in sorted((_FD / "reference").glob("*.ttf")):
            if norm_font_name(p.name) == key:
                name = self.add(p.stem.replace("-", " "), str(p))
                self.added.append(name)
                return name
        # English fonts by family ('TimesNewRomanPS-BoldMT' -> Times New Roman)
        fam = latin_key(pdf_font)
        name = next((n for n in self.latin if norm_font_name(n) == fam), None) if fam else None
        if name:
            return name
        # any font installed on this computer, by the name the PDF uses for it (Montserrat-SemiBold...)
        entry = FI.find(pdf_font)
        if entry and (entry.khmer or not khmer):
            return self.add_installed(entry)
        # else a look-alike with the same letter widths (Calibri -> Carlito)
        return next((f for f in LATIN_EQUIVALENTS.get(fam, ()) if f in self.latin), None) if fam else None

    def add_installed(self, e: "FI.Entry") -> str:
        """Offer an installed font a PDF uses (it goes in the font list too). A regular, bold or italic
        font is offered as its family, with the family's bold file for bold text; another weight
        (Light, SemiBold, Condensed...) as that very font."""
        styles = FI.index().styles(e.family)
        if FI.key(e.style) in ("regular", "bold", "italic", "bolditalic", "book", "normal", "roman", "oblique",
                               "boldoblique") and "Regular" in styles:
            name, path = e.family, styles["Regular"]
        else:
            name, path = e.full, e.path
        if name not in self.paths:
            self.add(name, path, e.family)
            self.added.append(name)
        if name == e.family and "Bold" in styles:
            register_font(f"{name} Bold", styles["Bold"])
        return name

    def qfont(self, name: str, px: float) -> QFont:
        f = QFont(self.families.get(name, "Sans Serif"))
        f.setPixelSize(max(round(px), 6))
        _face(None, f, name)
        return f


# --------------------------------------------------------------------------
# In-place text editor (sits on the page, over the text being edited)
# --------------------------------------------------------------------------
def _face(fmt: QTextCharFormat | None, f: QFont | None, name: str) -> None:
    """Show a bold font file (Battambang Bold...) in its bold face: it shares
    its family name with the regular one. (The weight stays 'normal': the
    text is in that font, not made bold on top of it.)"""
    from .styles import is_bold_name
    style = "Bold" if is_bold_name(name or "") else ""
    if f is not None:
        f.setStyleName(style)
    if fmt is not None:
        fmt.setProperty(QTextFormat.FontStyleName, style)


FONT_NAME = QTextFormat.UserProperty + 1  # the app's font name on each piece of text (Qt family
                                          # names are shared: Battambang Regular/Bold, Khmer OS/KunKhmer...)


class InlineEditor(QTextEdit):
    """Enter = save, Shift+Enter = new line, Esc = cancel, Ctrl+B / Ctrl+I =
    bold / italic. Holds styled text: each piece keeps its font, weight,
    slant and colour."""
    commit = Signal()
    cancel = Signal()
    style_toggled = Signal()  # bold/italic changed with the keyboard

    def __init__(self, parent: QWidget, wrap_width: float | None):
        super().__init__(parent)
        self.wrap_width = wrap_width  # px; None = single line that grows to the right
        self.min_width = 60.0         # px; at least the width of the text being covered
        self.min_height = 0.0         # px; a form field's editor covers the whole field
        self.line_px = 0.0            # px; fixed line height (the PDF's line spacing), 0 = the font's
        self.setAcceptRichText(False)  # pasted text takes the style where it lands
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setLineWrapMode(QTextEdit.WidgetWidth if wrap_width else QTextEdit.NoWrap)
        self.document().setDocumentMargin(1)
        self.textChanged.connect(self.fit)

    def event(self, e):
        # keep Esc/Enter/Delete and the style keys for us instead of the window's shortcuts
        if e.type() == QEvent.ShortcutOverride and (
                e.key() in (Qt.Key_Escape, Qt.Key_Return, Qt.Key_Enter, Qt.Key_Delete, Qt.Key_Backspace)
                or e.modifiers() & Qt.ControlModifier and e.key() in (Qt.Key_B, Qt.Key_I)):
            e.accept()
            return True
        return super().event(e)

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self.cancel.emit()
            return
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and not e.modifiers() & Qt.ShiftModifier:
            self.commit.emit()
            return
        if e.modifiers() & Qt.ControlModifier and e.key() in (Qt.Key_B, Qt.Key_I):
            self.toggle("bold" if e.key() == Qt.Key_B else "italic")
            return
        super().keyPressEvent(e)

    # ---- styles ------------------------------------------------------------
    def toggle(self, what: str) -> None:
        """Bold or italic on/off for the selection (or for what is typed next)."""
        cur = self.textCursor()
        fmt = cur.charFormat()
        on = fmt.fontWeight() >= QFont.DemiBold if what == "bold" else fmt.fontItalic()
        change = QTextCharFormat()
        if what == "bold":
            change.setFontWeight(QFont.Normal if on else QFont.Bold)
        else:
            change.setFontItalic(not on)
        self.mergeCurrentCharFormat(change)
        self.style_toggled.emit()

    def set_runs(self, runs: list, family_of, px: float) -> None:
        """Fill with styled text: runs of (text, Style) with resolved fonts
        (the app's font names) and colours."""
        self.clear()
        cur = self.textCursor()
        for text, st in runs:
            fmt = QTextCharFormat()
            fmt.setFontFamilies([family_of(st.font)])
            f = QFont(family_of(st.font))
            f.setPixelSize(max(round(px), 6))
            f.setWeight(QFont.Bold if st.bold else QFont.Normal)
            f.setItalic(st.italic)
            fmt.setFont(f)
            fmt.setProperty(FONT_NAME, st.font)
            _face(fmt, f, st.font)
            if st.color is not None:
                fmt.setForeground(QColor.fromRgbF(*st.color))
            parts = text.split("\n")
            for i, part in enumerate(parts):
                if i:
                    cur.insertBlock()
                cur.insertText(part, fmt)
        self.setTextCursor(cur)
        self.apply_line_height()

    def runs(self, name_of, base_font: str, base_color: QColor) -> list:
        """The text as runs of (text, Style); the paragraph's own font and
        colour are left unnamed (Style.font "" / color None)."""
        out = []
        block = self.document().begin()
        first = True
        while block.isValid():
            if not first:
                out.append(("\n", out[-1][1] if out else Style()))
            first = False
            it = block.begin()
            while not it.atEnd():
                frag = it.fragment()
                if frag.isValid():
                    fmt = frag.charFormat()
                    name = fmt.property(FONT_NAME)
                    if not name:
                        fams = fmt.fontFamilies() or [fmt.font().family()]
                        name = name_of(fams[0] if fams else "") or base_font
                    col = fmt.foreground().color() if fmt.hasProperty(QTextFormat.ForegroundBrush) else base_color
                    out.append((frag.text(), Style("" if name == base_font else name,
                                                   fmt.fontWeight() >= QFont.DemiBold, fmt.fontItalic(),
                                                   None if col.name() == base_color.name()
                                                   else (col.redF(), col.greenF(), col.blueF()))))
                it += 1
            block = block.next()
        return merge_runs([(t.replace("\u2029", "\n"), st) for t, st in out])

    def font_at_cursor(self) -> str | None:
        """The font name of the selected text (or of the letter before the cursor)."""
        cur = QTextCursor(self.textCursor())
        if cur.hasSelection():
            cur.setPosition(cur.selectionStart())
            cur.movePosition(QTextCursor.NextCharacter)
        fmt = cur.charFormat() if cur.position() else self.currentCharFormat()
        if not cur.position() and not self.document().isEmpty():
            cur.movePosition(QTextCursor.NextCharacter)
            fmt = cur.charFormat()
        return fmt.property(FONT_NAME) or None

    def restyle(self, change: QTextCharFormat, whole: bool) -> None:
        """Apply a font/colour/size change to the selection, or to all the text."""
        cur = self.textCursor()
        if whole or not cur.hasSelection():
            cur.select(QTextCursor.Document)
            cur.mergeCharFormat(change)
            self.mergeCurrentCharFormat(change)
        else:
            cur.mergeCharFormat(change)
        self.apply_line_height()

    def apply_line_height(self) -> None:
        if not self.line_px:
            return
        cur = QTextCursor(self.document())
        cur.select(QTextCursor.Document)
        bf = QTextBlockFormat()
        bf.setLineHeight(self.line_px, QTextBlockFormat.FixedHeight.value
                         if hasattr(QTextBlockFormat.FixedHeight, "value") else 2)
        self.blockSignals(True)
        cur.mergeBlockFormat(bf)
        self.blockSignals(False)
        self.fit()

    def fit(self):
        """Grow with the text so the editor never shows scrollbars."""
        pad = 10
        doc = self.document()
        if self.wrap_width:
            # the document is laid out at the current width: set the width first
            w = max(self.wrap_width + pad, self.min_width)
            if self.width() != int(w):
                self.resize(int(w), self.height())
            doc.setTextWidth(self.viewport().width())
        else:
            doc.setTextWidth(-1)
            w = doc.idealWidth() + QFontMetricsF(self.currentFont()).averageCharWidth() * 3 + pad
        h = doc.size().height() + pad
        self.resize(int(max(w, self.min_width)), int(max(h, self.min_height)))


class EditorGrip(QLabel):
    """A tab on the in-place editor: drag it to move the text elsewhere."""

    def __init__(self, parent: QWidget, editor: InlineEditor):
        super().__init__("⠿  Move", parent)
        self.editor = editor
        self.setCursor(Qt.SizeAllCursor)
        self.setToolTip("Drag to move the text")
        self._last: QPoint | None = None

    def place(self):
        self.adjustSize()
        y = self.editor.y() - self.height() + 2
        if y < 0:  # no room above: hang it below the editor
            y = self.editor.y() + self.editor.height() - 2
        self.move(self.editor.x() + 6, y)
        self.raise_()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton:
            self._last = e.globalPosition().toPoint()

    def mouseMoveEvent(self, e):
        if self._last is not None:
            p = e.globalPosition().toPoint()
            self.editor.move(self.editor.pos() + (p - self._last))
            self._last = p
            self.place()

    def mouseReleaseEvent(self, e):
        self._last = None
        self.editor.setFocus()


# --------------------------------------------------------------------------
# Page canvas
# --------------------------------------------------------------------------
_HANDLE_CURSORS = {"l": Qt.SizeHorCursor, "r": Qt.SizeHorCursor, "tl": Qt.SizeFDiagCursor,
                   "br": Qt.SizeFDiagCursor, "tr": Qt.SizeBDiagCursor, "bl": Qt.SizeBDiagCursor}


class PageCanvas(QWidget):
    rect_drawn = Signal(object)          # pymupdf.Rect in page coordinates
    para_clicked = Signal(object)        # Paragraph (Edit tool)
    pressed = Signal()                   # any click on the page (saves an open in-place editor)
    selection_changed = Signal(object)   # Paragraph | None (Select tool)
    move_requested = Signal(object, float, float)       # paragraph, dx, dy (page units)
    resize_requested = Signal(object, object, bool)     # paragraph, new box (page), corner (= scale)
    edit_requested = Signal(object)      # double click on a paragraph
    field_clicked = Signal(object)       # a form field (View and Edit tools)
    highlight_drawn = Signal(object)     # pymupdf.Rect (Highlight tool)
    area_drawn = Signal(object)          # pymupdf.Rect (Recognize Area tool)
    point_clicked = Signal(object)       # pymupdf.Point (Note tool, placing a signature)
    context_requested = Signal(object, object)  # global QPoint, pymupdf.Point (right click)

    def __init__(self, theme: T.Theme):
        super().__init__()
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.ClickFocus)
        self.theme = theme
        self.pixmap: QPixmap | None = None
        self.scale = 1.0
        self.mode = "view"
        self.loading = False   # the page's picture is shown; its text is still being read
        self.lines: list[TextLine] = []
        self.paras: list[Paragraph] = []
        self.pics: list[Picture] = []
        self.annots: list[Annot] = []
        self.fields: list[F.Field] = []
        self.hover = None      # paragraph, picture, annotation or form field under the mouse
        self.selected = None   # (Select tool)
        self.highlights: list[pymupdf.Rect] = []
        self.current_hit: pymupdf.Rect | None = None  # the Find match being shown
        self._drag: dict | None = None

    def set_page(self, pixmap: QPixmap, scale: float, lines: list[TextLine], paras: list[Paragraph],
                 pics: list[Picture] = (), annots: list[Annot] = (), fields: list[F.Field] = ()):
        self.pixmap, self.scale, self.lines, self.paras, self.pics = pixmap, scale, lines, paras, list(pics)
        self.annots, self.fields = list(annots), list(fields)
        self.hover = None
        self.selected = None
        self._drag = None
        self.setFixedSize(pixmap.deviceIndependentSize().toSize())
        self.update()

    def _to_page(self, p) -> pymupdf.Point:
        return pymupdf.Point(p.x() / self.scale, p.y() / self.scale)

    def _to_screen(self, r: pymupdf.Rect) -> QRectF:
        s = self.scale
        return QRectF(r.x0 * s, r.y0 * s, r.width * s, r.height * s)

    def _box(self, para: Paragraph) -> QRectF:
        return self._to_screen(block_rect(para)).adjusted(-3, -3, 3, 3)

    @staticmethod
    def _handles(r: QRectF) -> dict[str, QRectF]:
        pts = {"tl": r.topLeft(), "tr": r.topRight(), "bl": r.bottomLeft(), "br": r.bottomRight(),
               "l": QPointF(r.left(), r.center().y()), "r": QPointF(r.right(), r.center().y())}
        return {k: QRectF(p.x() - 4, p.y() - 4, 8, 8) for k, p in pts.items()}

    def hit(self, pos):
        """Text under the mouse - or, with the Select tool, also a note, a
        picture (the one on top) or a highlight."""
        pt = self._to_page(pos)
        if self.mode == "select":
            note = next((a for a in reversed(self.annots) if a.movable and pt in a.rect), None)
            if note:
                return note
        para = next((p for p in self.paras if pt in block_rect(p)), None)
        if para is None and self.mode == "select":
            para = (next((p for p in reversed(self.pics) if pt in p.rect), None)
                    or next((a for a in reversed(self.annots) if pt in a.rect), None))
        return para

    def field_at(self, pos) -> F.Field | None:
        pt = self._to_page(pos)
        return next((f for f in self.fields if pt in f.rect and f.kind != "button"), None)

    def _handle_at(self, pos: QPointF) -> str | None:
        if not self.selected or isinstance(self.selected, Annot):
            return None
        return next((k for k, h in self._handles(self._box(self.selected)).items()
                     if h.adjusted(-4, -4, 4, 4).contains(pos)), None)

    # ---- painting -------------------------------------------------------
    def paintEvent(self, _):
        if not self.pixmap:
            return
        t = self.theme
        accent, warn = QColor(t.accent), QColor(t.warning)
        p = QPainter(self)
        p.drawPixmap(0, 0, self.pixmap)
        p.setRenderHint(QPainter.Antialiasing)
        if self.loading:  # heavy page: say why clicks do nothing yet
            text = "Reading the page…"
            fm = p.fontMetrics()
            w, h = fm.horizontalAdvance(text) + 28, fm.height() + 14
            box = QRectF((self.width() - w) / 2, 12, w, h)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 170))
            p.drawRoundedRect(box, h / 2, h / 2)
            p.setPen(QColor("white"))
            p.drawText(box, Qt.AlignCenter, text)
            return
        for r in self.highlights:
            p.fillRect(self._to_screen(r), QColor(t.highlight))
        if self.current_hit is not None and any(r == self.current_hit for r in self.highlights):
            p.setPen(QPen(QColor(t.accent), 2))
            p.setBrush(Qt.NoBrush)
            p.drawRect(self._to_screen(self.current_hit).adjusted(-2, -2, 2, 2))
            p.setPen(Qt.NoPen)

        def tint(c: QColor, a: int) -> QColor:
            c = QColor(c)
            c.setAlpha(a)
            return c

        if self.fields and self.mode not in ("add", "highlight"):
            for f in self.fields:  # form fields: a light tint, like other PDF viewers
                hot = f is self.hover
                p.setPen(QPen(tint(accent, 200 if hot else 90), 1))
                p.setBrush(tint(accent, 45 if hot else 22))
                p.drawRect(self._to_screen(f.rect))
            p.setBrush(Qt.NoBrush)
        if self.mode in ("edit", "select"):
            for para in self.paras:
                col = warn if para.needs_check else accent
                p.setPen(QPen(tint(col, 150 if para.needs_check else 70), 1, Qt.DashLine))
                p.drawRoundedRect(self._box(para), 3, 3)
            if self.mode == "select":
                p.setPen(QPen(tint(QColor(t.muted), 110), 1, Qt.DotLine))
                for item in self.pics + [a for a in self.annots if a.movable]:
                    p.drawRect(self._box(item))
            if self.hover and self.hover is not self.selected:
                col = warn if getattr(self.hover, "needs_check", False) else accent
                p.setPen(QPen(col, 1.5))
                p.setBrush(tint(col, 28))
                p.drawRoundedRect(self._box(self.hover), 3, 3)
                p.setBrush(Qt.NoBrush)
        if self.mode == "select" and self.selected:
            box = self._box(self.selected)
            d = self._drag
            if d and d.get("moved"):
                # live preview: the selected text follows the mouse
                src = d["orig"]
                dpr = self.pixmap.devicePixelRatio()
                piece = self.pixmap.copy(QRect(int(src.x() * dpr), int(src.y() * dpr),
                                               int(src.width() * dpr), int(src.height() * dpr)))
                p.fillRect(src, tint(QColor(t.canvas), 140))
                if d["kind"] in ("move", "tl", "tr", "bl", "br"):
                    p.setOpacity(0.85)
                    p.drawPixmap(d["rect"], piece, QRectF(piece.rect()))
                    p.setOpacity(1.0)
                box = d["rect"]
            p.setPen(QPen(accent, 1.5))
            p.drawRoundedRect(box, 3, 3)
            if not isinstance(self.selected, Annot):
                p.setBrush(QColor("white"))  # handles sit on the (white) page in both themes
                for h in self._handles(box).values():
                    p.drawRoundedRect(h, 2, 2)
                p.setBrush(Qt.NoBrush)
        if self.mode in ("add", "highlight", "ocr") and self._drag:
            r = self._drag["rect"]
            p.setPen(QPen(accent, 1.5, Qt.DashLine))
            p.fillRect(r, tint(accent, 30))
            p.drawRect(r)

    # ---- mouse ----------------------------------------------------------
    def mousePressEvent(self, e):
        if e.button() == Qt.RightButton:
            self.pressed.emit()
            self.context_requested.emit(e.globalPosition().toPoint(), self._to_page(e.position()))
            return
        if e.button() != Qt.LeftButton:
            return
        self.pressed.emit()  # may save an open editor and re-render the page
        pos = e.position()
        if self.mode in ("view", "edit") and self.field_at(pos):
            self.field_clicked.emit(self.field_at(pos))
        elif self.mode in ("add", "highlight", "ocr"):
            self._drag = dict(kind=self.mode, start=pos, rect=QRectF(pos, QSize(0, 0)))
        elif self.mode in ("note", "place", "tick"):
            self.point_clicked.emit(self._to_page(pos))
        elif self.mode == "edit":
            para = self.hit(pos)  # fresh hit-test: the page may have just changed
            if para:
                self.para_clicked.emit(para)
        elif self.mode == "select":
            handle = self._handle_at(pos)
            if handle:
                box = self._box(self.selected)
                self._drag = dict(kind=handle, start=pos, orig=box, rect=QRectF(box))
                return
            para = self.hit(pos)
            if para is not self.selected:
                self.selected = para
                self.selection_changed.emit(para)
            if para and getattr(para, "movable", True):
                box = self._box(para)
                self._drag = dict(kind="move", start=pos, orig=box, rect=QRectF(box))
            self.update()

    def mouseDoubleClickEvent(self, e):
        if self.mode == "select" and e.button() == Qt.LeftButton:
            para = self.hit(e.position())
            if para:
                self._drag = None
                self.edit_requested.emit(para)

    def _drag_rect(self, d: dict, pos: QPointF) -> QRectF:
        o, dx, dy = d["orig"], pos.x() - d["start"].x(), pos.y() - d["start"].y()
        k = d["kind"]
        if k == "move":
            return o.translated(dx, dy)
        if k == "l":
            return QRectF(QPointF(min(o.left() + dx, o.right() - 24), o.top()), o.bottomRight())
        if k == "r":
            return QRectF(o.topLeft(), QPointF(max(o.right() + dx, o.left() + 24), o.bottom()))
        # corners scale the whole paragraph about the opposite corner
        w = max(o.width() + (dx if k in ("tr", "br") else -dx), 24)
        h = o.height() * w / o.width()
        x = o.left() if k in ("tr", "br") else o.right() - w
        y = o.top() if k in ("bl", "br") else o.bottom() - h
        return QRectF(x, y, w, h)

    def mouseMoveEvent(self, e):
        pos = e.position()
        d = self._drag
        if d and self.mode in ("add", "highlight", "ocr"):
            d["rect"] = QRectF(d["start"], pos).normalized()
            self.update()
            return
        if d and self.mode == "select":
            if not d.get("moved") and (pos - d["start"]).manhattanLength() < 4:
                return
            d["moved"] = True
            d["rect"] = self._drag_rect(d, pos)
            self.update()
            return
        if self.mode in ("view", "edit") and self.fields:
            f = self.field_at(pos)
            if f or isinstance(self.hover, F.Field):
                self.setCursor(Qt.PointingHandCursor if f else Qt.ArrowCursor)
                if f is not self.hover:
                    self.hover = f
                    self.update()
                if f:
                    return
        if self.mode in ("edit", "select"):
            hit = self.hit(pos)
            handle = self._handle_at(pos) if self.mode == "select" else None
            if handle:
                self.setCursor(_HANDLE_CURSORS[handle])
            elif self.mode == "select" and hit is not None and hit is self.selected:
                self.setCursor(Qt.SizeAllCursor)
            else:
                self.setCursor(Qt.PointingHandCursor if hit else Qt.ArrowCursor)
            if hit is not self.hover:
                self.hover = hit
                self.update()

    def mouseReleaseEvent(self, e):
        d, self._drag = self._drag, None
        if not d:
            return
        self.update()
        if self.mode == "highlight":
            r = d["rect"]
            s = self.scale
            if r.width() < 6 and r.height() < 6:  # a click: the line under it
                pt = self._to_page(r.center())
                line = next((ln for ln in self.lines if pt in ln.rect), None)
                if line is None:
                    return
                self.highlight_drawn.emit(pymupdf.Rect(line.rect))
            else:
                self.highlight_drawn.emit(pymupdf.Rect(r.left() / s, r.top() / s, r.right() / s, r.bottom() / s))
            return
        if self.mode == "ocr":
            r, s = d["rect"], self.scale
            if r.width() < 6 and r.height() < 6:  # a click: the line under it
                pt = self._to_page(r.center())
                line = next((ln for ln in self.lines if pt in ln.rect), None)
                if line is not None:
                    self.area_drawn.emit(pymupdf.Rect(line.rect))
                return
            self.area_drawn.emit(pymupdf.Rect(r.left() / s, r.top() / s, r.right() / s, r.bottom() / s))
            return
        if self.mode == "add":
            r = d["rect"]
            x0, y0 = r.left() / self.scale, r.top() / self.scale
            if r.width() < 15 or r.height() < 10:  # a click: default box
                rect = pymupdf.Rect(x0, y0, x0 + 300, y0 + 60)
            else:
                rect = pymupdf.Rect(x0, y0, r.right() / self.scale, r.bottom() / self.scale)
            self.rect_drawn.emit(rect)
            return
        if self.mode != "select" or not d.get("moved") or not self.selected:
            return
        s, r = self.scale, d["rect"]
        if d["kind"] == "move":
            self.move_requested.emit(self.selected, (r.left() - d["orig"].left()) / s,
                                     (r.top() - d["orig"].top()) / s)
        else:
            r = r.adjusted(3, 3, -3, -3)  # back from the drawn frame to the paragraph's box
            self.resize_requested.emit(self.selected, pymupdf.Rect(r.left() / s, r.top() / s,
                                                                   r.right() / s, r.bottom() / s),
                                       d["kind"] not in ("l", "r"))

    def leaveEvent(self, _):
        if self.hover:
            self.hover = None
            self.update()


class PageFrame(QWidget):
    """Holds the page canvas and paints a soft shadow around it."""

    def __init__(self, canvas: PageCanvas):
        super().__init__()
        self.canvas = canvas
        lay = QVBoxLayout(self)
        lay.setContentsMargins(28, 24, 28, 32)
        lay.addWidget(canvas, 0, Qt.AlignHCenter | Qt.AlignTop)

    def paintEvent(self, _):
        g = self.canvas.geometry()
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(self.canvas.theme.canvas))
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        dark = self.canvas.theme.dark
        for i in range(8, 0, -1):
            p.setBrush(QColor(0, 0, 0, (14 if dark else 7) + (8 - i)))
            p.drawRoundedRect(QRectF(g).adjusted(-i, -i + 2, i, i + 3), i, i)


# --------------------------------------------------------------------------
# Page thumbnails: drag to reorder, Ctrl/Shift-click to pick several
# --------------------------------------------------------------------------
class ThumbList(QListWidget):
    reordered = Signal()

    def __init__(self):
        super().__init__(objectName="thumbs")
        self.setViewMode(QListWidget.ListMode)  # (IconMode drags items around instead of reordering)
        self.setIconSize(QSize(THUMB_W, int(THUMB_W * 1.42)))
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setMouseTracking(True)
        self.setContextMenuPolicy(Qt.CustomContextMenu)

    def dropEvent(self, e):
        super().dropEvent(e)
        self.reordered.emit()


class ThumbDelegate(QStyledItemDelegate):
    """A page picture with its number under it."""

    def __init__(self, win: "MainWindow"):
        super().__init__(win)
        self.win = win

    def paint(self, p: QPainter, opt, index):
        t = self.win.theme
        r = QRectF(opt.rect).adjusted(8, 3, -8, -3)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        if opt.state & QStyle.State_Selected:
            p.setBrush(QColor(t.accent_soft))
            p.drawRoundedRect(r, 6, 6)
        elif opt.state & QStyle.State_MouseOver:
            p.setBrush(QColor(t.hover))
            p.drawRoundedRect(r, 6, 6)
        icon = index.data(Qt.DecorationRole)
        if icon:
            pm = icon.pixmap(QSize(THUMB_W, int(THUMB_W * 2)))
            size = pm.deviceIndependentSize()
            x = r.center().x() - size.width() / 2
            p.setPen(QPen(QColor(t.border), 1))
            p.drawRect(QRectF(x - 0.5, r.top() + 5.5, size.width() + 1, size.height() + 1))
            p.drawPixmap(QPointF(x, r.top() + 6), pm)
        current = index.row() == self.win.page_no
        p.setPen(QColor(t.accent if current else t.muted))
        f = QFont(opt.font)
        f.setBold(current)
        p.setFont(f)
        p.drawText(QRectF(r.left(), r.bottom() - 20, r.width(), 18), Qt.AlignCenter, str(index.row() + 1))
        p.restore()

    def sizeHint(self, opt, index):
        hint = index.data(Qt.SizeHintRole)
        return hint if hint else QSize(THUMB_W + 24, int(THUMB_W * 1.42) + 34)


# --------------------------------------------------------------------------
# Welcome screen and info banner
# --------------------------------------------------------------------------
# --------------------------------------------------------------------------
# Organize Pages: every page as a big picture in a grid, to rearrange
# --------------------------------------------------------------------------
class PageGrid(QListWidget):
    reordered = Signal()
    open_page = Signal(int)
    delete_pressed = Signal()

    def __init__(self):
        super().__init__(objectName="pageGrid")
        self.setViewMode(QListWidget.ListMode)  # (IconMode moves items freely instead of reordering)
        self.setFlow(QListWidget.LeftToRight)
        self.setWrapping(True)
        self.setResizeMode(QListWidget.Adjust)
        self.setSpacing(8)
        self.setSelectionMode(QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QAbstractItemView.InternalMove)
        self.setDefaultDropAction(Qt.MoveAction)
        self.setVerticalScrollMode(QAbstractItemView.ScrollPerPixel)
        self.setMouseTracking(True)
        self.itemDoubleClicked.connect(lambda it: self.open_page.emit(self.row(it)))

    def dropEvent(self, e):
        super().dropEvent(e)
        self.reordered.emit()

    def keyPressEvent(self, e):
        if e.key() in (Qt.Key_Delete, Qt.Key_Backspace):
            self.delete_pressed.emit()
            return
        if e.key() in (Qt.Key_Return, Qt.Key_Enter) and self.currentRow() >= 0:
            self.open_page.emit(self.currentRow())
            return
        super().keyPressEvent(e)


class PageGridDelegate(QStyledItemDelegate):
    """A big page picture with its number under it."""

    def __init__(self, org: "Organizer"):
        super().__init__(org)
        self.org = org

    def paint(self, p: QPainter, opt, index):
        t = self.org.win.theme
        r = QRectF(opt.rect).adjusted(4, 4, -4, -4)
        p.save()
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        if opt.state & QStyle.State_Selected:
            p.setBrush(QColor(t.accent_soft))
            p.drawRoundedRect(r, 8, 8)
        elif opt.state & QStyle.State_MouseOver:
            p.setBrush(QColor(t.hover))
            p.drawRoundedRect(r, 8, 8)
        icon = index.data(Qt.DecorationRole)
        if icon:
            w = self.org.thumb_w
            pm = icon.pixmap(QSize(w, w * 2))
            size = pm.deviceIndependentSize()
            x = r.center().x() - size.width() / 2
            y = r.top() + 10 + (self.org.max_h - size.height()) / 2  # landscape pages sit in the middle
            sel = bool(opt.state & QStyle.State_Selected)
            p.setPen(QPen(QColor(t.accent if sel else t.border), 2 if sel else 1))
            p.drawRect(QRectF(x - 0.5, y - 0.5, size.width() + 1, size.height() + 1))
            p.drawPixmap(QPointF(x, y), pm)
        p.setPen(QColor(t.muted))
        p.drawText(QRectF(r.left(), r.bottom() - 24, r.width(), 20), Qt.AlignCenter, str(index.row() + 1))
        p.restore()

    def sizeHint(self, opt, index):
        return QSize(self.org.thumb_w + 32, self.org.max_h + 54)


class Organizer(QWidget):
    """The Organize Pages view (like Acrobat's): drag pages to reorder them;
    select several (Ctrl/Shift-click, Ctrl+A) to rotate, duplicate, extract or
    delete them; insert blank pages or another PDF after the selection.
    Every change is a normal page operation of the window, so Ctrl+Z undoes it."""

    def __init__(self, win: "MainWindow"):
        super().__init__(objectName="organizer")
        self.win = win
        self.thumb_w = 170
        self.max_h = 240
        self._queue: list[int] = []
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QWidget(objectName="organizerBar")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(12, 8, 12, 8)
        title = QLabel("Organize Pages", objectName="title")
        bl.addWidget(title)
        bl.addSpacing(12)

        def button(text, slot, tip):
            b = QToolButton(text=text, autoRaise=True)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            bl.addWidget(b)
            return b
        w = win
        button("Insert Blank", lambda: self._after_selection(w.insert_blank_page), "Add an empty page after the selected page")
        button("Insert from PDF…", lambda: self._after_selection(w.insert_from_pdf),
               "Add the pages of another PDF after the selected page")
        button("Duplicate", w.duplicate_pages, "Copy the selected pages")
        button("Rotate Left", lambda: w.rotate_pages(-90), "Turn the selected pages left")
        button("Rotate Right", lambda: w.rotate_pages(90), "Turn the selected pages right")
        button("Extract…", w.extract_pages, "Save the selected pages as a new PDF")
        button("Delete", w.delete_pages, "Remove the selected pages (Delete key)")
        bl.addStretch(1)
        bl.addWidget(QLabel("Size", objectName="muted"))
        self.zoom = QSlider(Qt.Horizontal)
        self.zoom.setRange(90, 400)
        self.zoom.setValue(self.thumb_w)
        self.zoom.setFixedWidth(140)
        self.zoom.valueChanged.connect(self._zoomed)
        bl.addWidget(self.zoom)
        bl.addSpacing(12)
        done = QPushButton("Done", objectName="primary")
        done.setToolTip("Back to the page view (Esc)")
        done.clicked.connect(lambda: w.organize(False))
        bl.addWidget(done)
        lay.addWidget(bar)
        self.hint = QLabel("Drag pages to put them in a new order. Ctrl/Shift-click to pick several. "
                           "Double-click a page to open it.", objectName="hint")
        self.hint.setContentsMargins(14, 4, 14, 4)
        lay.addWidget(self.hint)
        self.grid = PageGrid()
        self.grid.setItemDelegate(PageGridDelegate(self))
        self.grid.reordered.connect(self._reordered)
        self.grid.open_page.connect(lambda n: w.organize(False, n))
        self.grid.delete_pressed.connect(w.delete_pages)
        lay.addWidget(self.grid, 1)
        self._timer = QTimer(self, interval=0)
        self._busy = False  # a page picture is being drawn by the thumbnail helper
        self._timer.timeout.connect(self._render_one)

    def selected(self) -> list[int]:
        return sorted(i.row() for i in self.grid.selectedIndexes())

    def thumb_h(self, n: int) -> float:
        doc = self.win.doc
        if not doc or n >= doc.page_count:
            return self.thumb_w * 1.42
        r = doc[n].rect
        return self.thumb_w * r.height / r.width

    def _after_selection(self, op):
        sel = self.selected()
        if sel:
            self.win.page_no = sel[-1]
        op()

    def rebuild(self, select: list[int] | None = None):
        doc = self.win.doc
        self.grid.clear()
        if not doc:
            return
        self.max_h = int(max((self.thumb_h(i) for i in range(doc.page_count)), default=self.thumb_w * 1.42))
        for i in range(doc.page_count):
            it = QListWidgetItem()
            it.setData(Qt.UserRole, i)
            r = doc[i].rect
            pm = QPixmap(max(int(self.thumb_w), 1), max(int(self.thumb_w * r.height / r.width), 1))
            pm.fill(QColor("white"))
            it.setIcon(QIcon(pm))
            self.grid.addItem(it)
        for n in select or [self.win.page_no]:
            if 0 <= n < self.grid.count():
                self.grid.item(n).setSelected(True)
        if select or self.win.page_no < self.grid.count():
            self.grid.setCurrentRow((select or [self.win.page_no])[0], QItemSelectionModel.NoUpdate)
            self.grid.scrollToItem(self.grid.currentItem())
        self._queue = list(range(doc.page_count))
        self._timer.start()

    def refresh(self, n: int):
        if n not in self._queue:
            self._queue.insert(0, n)
        self._timer.start()

    def _zoomed(self, v: int):
        self.thumb_w = v
        sel = self.selected()
        self.rebuild(sel or None)

    def _render_one(self):
        doc = self.win.doc
        if not doc or not self._queue or not self.isVisible():
            self._timer.stop()
            return
        view = self.grid.viewport().rect()
        n = next((n for n in self._queue if n < self.grid.count()
                  and self.grid.visualItemRect(self.grid.item(n)).intersects(view)), self._queue[0])
        if self._busy:  # the helper is drawing one
            return
        self._queue.remove(n)
        if n < doc.page_count and n < self.grid.count():
            dpr = self.devicePixelRatioF()
            z = self.thumb_w * dpr / doc[n].rect.width
            rid = HP.helper("thumbs").request(doc, "thumb", n, z)
            if rid is None:  # no helper: draw it here
                self._set_icon(n, PW.picture(doc[n], z), dpr)
                return
            self._busy = True
            self._timer.stop()

            def done(msg, n=n, doc=doc, z=z, dpr=dpr, width=self.thumb_w):
                self._busy = False
                if doc is self.win.doc and n < self.grid.count() and width == self.thumb_w:
                    self._set_icon(n, msg.get("picture") or PW.picture(doc[n], z), dpr)
                elif n not in self._queue:
                    self._queue.append(n)  # drawn for another size or document: again
                if self._queue and self.isVisible():
                    self._timer.start()
            self.win._thumb_jobs[rid] = done

    def _set_icon(self, n: int, picture, dpr: float):
        w, h, stride, data = picture
        pm = QPixmap.fromImage(QImage(data, w, h, stride, QImage.Format_RGB888).copy())
        pm.setDevicePixelRatio(dpr)
        ic = QIcon(pm)
        ic.addPixmap(pm, QIcon.Selected)
        self.grid.item(n).setIcon(ic)

    def _reordered(self):
        order = [self.grid.item(i).data(Qt.UserRole) for i in range(self.grid.count())]
        if order == list(range(len(order))):
            return
        moved = sorted(order.index(n) for n in self.selected_pages_before) if self.selected_pages_before else []
        self.win._page_op(lambda d: P.reorder(d, order), "Pages reordered", lambda _: moved or None)

    @property
    def selected_pages_before(self) -> list[int]:
        return [self.grid.item(i).data(Qt.UserRole) for i in range(self.grid.count())
                if self.grid.item(i).isSelected()]



class Welcome(QWidget):
    open_clicked = Signal()
    recent_clicked = Signal(str)

    def __init__(self):
        super().__init__()
        outer = QVBoxLayout(self)
        outer.addStretch(2)
        card = QFrame(objectName="card")
        card.setMaximumWidth(520)
        card.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(40, 36, 40, 32)
        lay.setSpacing(10)
        self.logo = QLabel(alignment=Qt.AlignHCenter)
        lay.addWidget(self.logo)
        title = QLabel(APP_NAME, objectName="title", alignment=Qt.AlignHCenter)
        lay.addWidget(title)
        sub = QLabel("Edit Khmer PDFs with correct shaping. Text stays searchable and copyable.\n"
                     "Fixes broken Word PDFs, converts Limon/ABC text and reads scans.",
                     objectName="muted", alignment=Qt.AlignHCenter, wordWrap=True)
        lay.addWidget(sub)
        lay.addSpacing(10)
        btn = QPushButton("Open PDF…", objectName="primary")
        btn.setCursor(Qt.PointingHandCursor)
        btn.clicked.connect(self.open_clicked)
        lay.addWidget(btn, 0, Qt.AlignHCenter)
        lay.addWidget(QLabel("or drag a PDF file here  ·  Ctrl+O", objectName="hint", alignment=Qt.AlignHCenter))
        self.recent_title = QLabel("Recent", objectName="muted")
        lay.addSpacing(12)
        lay.addWidget(self.recent_title)
        self.recent_box = QVBoxLayout()
        self.recent_box.setSpacing(0)
        lay.addLayout(self.recent_box)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(card, 4)
        row.addStretch(1)
        outer.addLayout(row)
        outer.addStretch(3)

    def set_recent(self, paths: list[str]):
        while self.recent_box.count():
            w = self.recent_box.takeAt(0).widget()
            if w:
                w.deleteLater()
        names = [Path(p).name for p in paths]
        for p in paths:
            name = Path(p).name
            if names.count(name) > 1:  # same name in different folders: say which
                name += f"   —   {Path(p).parent.name or Path(p).parent}"
            b = QPushButton(name, objectName="link")
            b.setToolTip(p)
            b.setCursor(Qt.PointingHandCursor)
            b.clicked.connect(lambda _=False, p=p: self.recent_clicked.emit(p))
            self.recent_box.addWidget(b)
        self.recent_title.setVisible(bool(paths))

    def set_theme(self, t: T.Theme):
        self.logo.setPixmap(T.icon_pixmap("document", t.accent, 56, self.devicePixelRatioF() or 2))


class FindBar(QFrame):
    """Find, floating over the top right of the page (Ctrl+F): it never ends up
    hidden in a toolbar that is too narrow (big display scaling, small laptops).
    Enter = next match, Shift+Enter = previous, Esc closes."""
    search = Signal(str)      # the text changed (after a short pause)
    step = Signal(int)        # +1 next match, -1 previous
    closed = Signal()

    def __init__(self, parent: QWidget):
        super().__init__(parent, objectName="findBar")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(8, 4, 4, 4)
        lay.setSpacing(2)
        self.edit = QLineEdit(placeholderText="Find Khmer or English…")
        self.edit.setClearButtonEnabled(True)
        self.edit.setMinimumWidth(200)
        self.edit.installEventFilter(self)
        self._icon = self.edit.addAction(QIcon(), QLineEdit.LeadingPosition)
        self.count = QLabel(objectName="findCount")
        self.count.setMinimumWidth(64)
        self.count.setAlignment(Qt.AlignCenter)
        self.prev_btn, self.next_btn, self.close_btn = (QToolButton(autoRaise=True) for _ in range(3))
        self.prev_btn.setToolTip("Previous match (Shift+Enter)")
        self.next_btn.setToolTip("Next match (Enter)")
        self.close_btn.setToolTip("Close (Esc)")
        for w in (self.edit, self.count, self.prev_btn, self.next_btn, self.close_btn):
            lay.addWidget(w)
        self.prev_btn.clicked.connect(lambda: self.step.emit(-1))
        self.next_btn.clicked.connect(lambda: self.step.emit(1))
        self.close_btn.clicked.connect(self.close_bar)
        self._timer = QTimer(self, singleShot=True, interval=400,
                             timeout=lambda: self.search.emit(self.edit.text().strip()))
        self.edit.textEdited.connect(lambda _: self._timer.start())
        self.hide()

    def set_theme(self, t: T.Theme):
        self._icon.setIcon(T.icon("search", t))
        self.prev_btn.setIcon(T.icon("prev", t))
        self.next_btn.setIcon(T.icon("next", t))
        self.close_btn.setIcon(T.icon("close", t))

    def open(self):
        self.show()
        self.raise_()
        self.place()
        self.edit.setFocus()
        self.edit.selectAll()

    def place(self):
        """Top right of the page area, clear of the scroll bar."""
        par = self.parentWidget()
        self.adjustSize()
        w = min(self.sizeHint().width(), par.width() - 16)
        self.setGeometry(par.width() - w - 24, 8, w, self.sizeHint().height())

    def close_bar(self):
        self._timer.stop()
        self.hide()
        self.closed.emit()

    def reset(self):
        self._timer.stop()
        self.edit.clear()
        self.count.clear()
        self.hide()

    def eventFilter(self, obj, e):
        if obj is self.edit and e.type() == QEvent.ShortcutOverride and \
                e.key() in (Qt.Key_Return, Qt.Key_Enter, Qt.Key_Escape):
            e.accept()  # these keys are the box's own here (Esc is also the View tool's shortcut)
            return True
        if obj is self.edit and e.type() == QEvent.KeyPress:
            if e.key() in (Qt.Key_Return, Qt.Key_Enter):
                if self._timer.isActive():  # typed and pressed Enter at once: search now
                    self._timer.stop()
                    self.search.emit(self.edit.text().strip())
                else:
                    self.step.emit(-1 if e.modifiers() & Qt.ShiftModifier else 1)
                return True
            if e.key() == Qt.Key_Escape:
                self.close_bar()
                return True
        return super().eventFilter(obj, e)


class Banner(QFrame):
    """A one-line message above the page, with an optional action."""

    def __init__(self):
        super().__init__(objectName="banner")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(16, 6, 8, 6)
        self.icon = QLabel()
        self.text = QLabel(wordWrap=True)
        self.text.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        self.action = QPushButton()
        self.action.setCursor(Qt.PointingHandCursor)
        self.close_btn = QToolButton(autoRaise=True)
        self.close_btn.setToolTip("Hide")
        lay.addWidget(self.icon)
        lay.addSpacing(6)
        lay.addWidget(self.text)
        lay.addWidget(self.action)
        lay.addWidget(self.close_btn)
        self.kind = ""
        self._slot = None
        self.action.clicked.connect(lambda: self._slot and self._slot())
        self.hide()

    def show_message(self, kind: str, text: str, action: str | None, slot, warning: bool, t: T.Theme):
        self.kind, self._slot = kind, slot
        self.setProperty("kind", "warning" if warning else "info")
        self.style().unpolish(self)
        self.style().polish(self)
        name = {"scan": "ocr", "limon": "convert", "form": "edit"}.get(kind, "edit")
        self.icon.setPixmap(T.icon_pixmap(name, t.warning if warning else t.accent))
        self.text.setText(text)
        self.action.setVisible(bool(action))
        self.action.setText(action or "")
        self.close_btn.setIcon(T.icon("close", t))
        self.show()


# --------------------------------------------------------------------------
# Signature: draw it once (kept for next time) or use a picture of it
# --------------------------------------------------------------------------
def signature_file() -> Path:
    from PySide6.QtCore import QStandardPaths
    return Path(QStandardPaths.writableLocation(QStandardPaths.AppDataLocation)) / "signature.png"


class SignaturePad(QWidget):
    """Draw with the mouse or a pen."""

    def __init__(self):
        super().__init__()
        self.setMinimumSize(520, 190)
        self.setCursor(Qt.CrossCursor)
        self.strokes: list[list[QPointF]] = []

    def clear(self):
        self.strokes = []
        self.update()

    def mousePressEvent(self, e):
        self.strokes.append([e.position()])

    def mouseMoveEvent(self, e):
        if self.strokes and e.buttons() & Qt.LeftButton:
            self.strokes[-1].append(e.position())
            self.update()

    def _draw(self, p: QPainter, width: float):
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(QPen(QColor(20, 40, 110), width, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin))
        for stroke in self.strokes:
            if len(stroke) == 1:
                p.drawPoint(stroke[0])
            for a, b in zip(stroke, stroke[1:]):
                p.drawLine(a, b)

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor("white"))
        p.setPen(QPen(QColor(200, 205, 212), 1, Qt.DashLine))
        p.drawLine(24, self.height() - 40, self.width() - 24, self.height() - 40)  # the line to sign on
        self._draw(p, 2.6)

    def png(self) -> bytes | None:
        """The signature, cropped, on a transparent background (3x for print)."""
        pts = [q for s in self.strokes for q in s]
        if not pts:
            return None
        from PySide6.QtCore import QBuffer, QByteArray, QIODevice
        x0, y0 = min(q.x() for q in pts) - 6, min(q.y() for q in pts) - 6
        x1, y1 = max(q.x() for q in pts) + 6, max(q.y() for q in pts) + 6
        k = 3
        img = QImage(int((x1 - x0) * k), int((y1 - y0) * k), QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.scale(k, k)
        p.translate(-x0, -y0)
        self._draw(p, 2.6)
        p.end()
        data = QByteArray()
        buf = QBuffer(data)
        buf.open(QIODevice.WriteOnly)
        img.save(buf, "PNG")
        return bytes(data)


class SignatureDialog(QDialog):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setWindowTitle("Signature")
        self.result_png: bytes | None = None
        lay = QVBoxLayout(self)
        saved = signature_file()
        if saved.is_file():
            row = QHBoxLayout()
            prev = QLabel()
            pm = QPixmap(str(saved))
            prev.setPixmap(pm.scaledToHeight(60, Qt.SmoothTransformation) if pm.height() > 60 else pm)
            prev.setStyleSheet("background: white; border: 1px solid #ccc; padding: 4px;")
            row.addWidget(prev)
            use = QPushButton("Use this signature", objectName="primary")
            use.clicked.connect(lambda: self._done(saved.read_bytes(), remember=False))
            row.addWidget(use)
            row.addStretch(1)
            lay.addLayout(row)
            lay.addWidget(QLabel("…or draw a new one:", objectName="muted"))
        else:
            lay.addWidget(QLabel("Draw your signature below. It is kept for next time.", objectName="muted"))
        self.pad = SignaturePad()
        lay.addWidget(self.pad)
        row = QHBoxLayout()
        clear = QPushButton("Clear")
        clear.clicked.connect(self.pad.clear)
        pick = QPushButton("Use a picture file…")
        pick.clicked.connect(self._pick)
        row.addWidget(clear)
        row.addWidget(pick)
        row.addStretch(1)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        ok = QPushButton("Use drawing", objectName="primary" if not saved.is_file() else "")
        ok.clicked.connect(lambda: self._done(self.pad.png(), remember=True))
        row.addWidget(cancel)
        row.addWidget(ok)
        lay.addLayout(row)
        note = QLabel("This places a picture of your signature on the page. It is not a digital "
                      "(certificate) signature.", objectName="hint", wordWrap=True)
        lay.addWidget(note)

    def _pick(self):
        path, _ = QFileDialog.getOpenFileName(self, "Signature picture", "", IMAGE_FILES)
        if path:
            self._done(Path(path).read_bytes(), remember=True)

    def _done(self, png: bytes | None, remember: bool):
        if not png:
            QMessageBox.information(self, APP_NAME, "Draw your signature first.")
            return
        if remember:
            try:
                signature_file().parent.mkdir(parents=True, exist_ok=True)
                signature_file().write_bytes(png)
            except OSError:
                pass
        self.result_png = png
        self.accept()


# --------------------------------------------------------------------------
# Main window
# --------------------------------------------------------------------------
class _UpdateBridge(QObject):
    """Carries update results from the background thread to the window."""
    checked = Signal(object, object, bool)   # Release | None, error | None, quiet
    progress = Signal(int, int)              # bytes done, total
    prepared = Signal(object, object)        # (release, kind, file) | None, error | None


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.theme = T.system_theme()
        self.fonts = Fonts()
        self.settings = QSettings("KhmerPDF", APP_NAME)
        self.doc: pymupdf.Document | None = None
        self.path: str | None = None
        self.untitled = ""  # a new document that hasn't been saved yet: where Save suggests saving it
        self.page_no = 0
        self.protection = None  # (password, permissions) of a password-protected PDF: Save keeps them
        self.zoom = 1.0
        self.undo_stack: list[tuple[bytes, int]] = []
        self.redo_stack: list[tuple[bytes, int]] = []
        self.dirty = False
        self.cur_font = "Battambang Regular" if "Battambang Regular" in self.fonts.paths else next(iter(self.fonts.paths))
        self.default_font = self.cur_font  # for text whose own font isn't available
        self.cur_size = 14.0
        self.cur_color = QColor(0, 0, 0)
        self.search_hits: list[tuple[int, pymupdf.Rect]] = []
        self.inline: dict | None = None  # the open in-place editor, if any
        self._icons: list[tuple[object, str]] = []  # (action/button, icon name) to re-tint on theme change
        self._select_key: tuple[float, float] | None = None
        self._dismissed: set[str] = set()
        self._thumb_queue: list[int] = []
        self._wheel_push = 0  # wheel movement past the top/bottom of the page so far
        self._tabs: dict[int, dict] = {}  # tab id -> the document's state while another tab is shown
        self._tab_id: int | None = None   # the tab being shown
        self._next_tab = 0

        self.canvas = PageCanvas(self.theme)
        self.canvas.rect_drawn.connect(self.add_text_at)
        self.canvas.para_clicked.connect(self.edit_paragraph)
        self.canvas.pressed.connect(lambda: self._close_inline(save=True))
        self.canvas.selection_changed.connect(self._selection_changed)
        self.canvas.move_requested.connect(self.move_item)
        self.canvas.resize_requested.connect(self.resize_item)
        self.canvas.edit_requested.connect(self._edit_from_select)
        self.canvas.field_clicked.connect(self.fill_field)
        self.canvas.highlight_drawn.connect(self.add_highlight)
        self.canvas.area_drawn.connect(self.ocr_area)
        self.canvas.point_clicked.connect(self._point_clicked)
        self.canvas.context_requested.connect(self._context_menu)
        self._signature: bytes | None = None  # waiting to be placed (a signature or a picture)
        self._place_kind = "signature"

        self.scroll = QScrollArea(objectName="pages")
        self.scroll.setWidget(PageFrame(self.canvas))
        self.scroll.setWidgetResizable(True)
        self.scroll.setAlignment(Qt.AlignHCenter | Qt.AlignTop)
        self.scroll.viewport().installEventFilter(self)

        self.thumbs = ThumbList()
        self.thumbs.setItemDelegate(ThumbDelegate(self))
        self.thumbs.setFixedWidth(THUMB_W + 44)
        self.thumbs.currentRowChanged.connect(lambda r: r >= 0 and self.goto(r))
        self.thumbs.reordered.connect(self._thumbs_reordered)
        self.thumbs.customContextMenuRequested.connect(
            lambda pos: self.pages_menu.exec(self.thumbs.viewport().mapToGlobal(pos)))
        self._thumb_timer = QTimer(self, interval=5, timeout=self._render_thumbs)
        # pages are read by helper processes (helpers.py), so heavy pages don't freeze the window
        self._infos: OrderedDict = OrderedDict()   # (doc state, page) -> lines, paragraphs, pictures...
        self._pics: OrderedDict = OrderedDict()    # (doc state, page, zoom) -> the page's picture
        self._page_rid = None                      # the page being read
        self._thumb_rid = None                     # (rid, page, doc, dpr) of the thumbnail being drawn
        self._thumb_jobs: dict = {}                # rid -> what to do with another thumbnail (the organizer's)
        HP.helper("page").replied.connect(self._page_reply)
        HP.helper("thumbs").replied.connect(self._thumb_reply)

        self.banner = Banner()
        self.banner.close_btn.clicked.connect(self._dismiss_banner)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        rl.addWidget(self.banner)
        rl.addWidget(self.scroll)
        self.find_bar = FindBar(right)  # floats over the page (not in the layout)
        self.find_bar.search.connect(self._find_text)
        self.find_bar.step.connect(self.find_step)
        self.find_bar.closed.connect(self._find_closed)
        self._find_area = right
        right.installEventFilter(self)
        self.find_pos = -1          # which of search_hits is the current one
        self._find_query = ""
        self._find_scroll = None    # (page, rect) to scroll into view once the page is shown
        body = QWidget()
        dl = QHBoxLayout(body)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(0)
        dl.addWidget(self.thumbs)
        dl.addWidget(right)
        self.tab_bar = QTabBar(objectName="docTabs")
        self.tab_bar.setMovable(True)
        self.tab_bar.setDocumentMode(True)
        self.tab_bar.setDrawBase(False)  # (the stylesheet draws the line under the tabs)
        self.tab_bar.setExpanding(False)
        self.tab_bar.setElideMode(Qt.ElideMiddle)
        self.tab_bar.setUsesScrollButtons(True)
        self.tab_bar.currentChanged.connect(self._tab_changed)
        doc_view = QWidget()
        vl = QVBoxLayout(doc_view)
        vl.setContentsMargins(0, 0, 0, 0)
        vl.setSpacing(0)
        vl.addWidget(self.tab_bar)
        vl.addWidget(body)

        self.welcome = Welcome()
        self.welcome.open_clicked.connect(self.open_dialog)
        self.welcome.recent_clicked.connect(self._open_recent)
        self.stack = QStackedWidget(objectName="central")
        self.stack.addWidget(self.welcome)
        self.stack.addWidget(doc_view)
        self.organizer = Organizer(self)
        self.stack.addWidget(self.organizer)
        self.setCentralWidget(self.stack)

        self._build_toolbar()
        self._build_statusbar()
        self._build_menus()
        self.setAcceptDrops(True)
        self.resize(1200, 860)
        self.setMinimumSize(760, 520)
        self._update_title()
        self.welcome.set_recent(self._recent())
        icon = resource_path("assets", "icon.ico" if sys.platform == "win32" else "icon.png")
        if icon.exists():
            self.setWindowIcon(QIcon(str(icon)))
        self.apply_theme(self.theme)
        try:
            QGuiApplication.styleHints().colorSchemeChanged.connect(lambda _: self.apply_theme(T.system_theme()))
        except AttributeError:
            pass
        self._doc_controls(False)
        self._updates = _UpdateBridge()
        self._updates.checked.connect(self._update_checked)
        self._updates.progress.connect(self._update_progress)
        self._updates.prepared.connect(self._update_prepared)
        self._update_box: QProgressDialog | None = None
        self._update_cancel = False
        QTimer.singleShot(8000, self._auto_check_updates)   # after the window is up, in the background
        # the installed fonts, so a PDF's English font is found at once on the first click (see fontindex.py)
        QTimer.singleShot(3000, lambda: threading.Thread(target=FI.index, daemon=True).start())

    # ---- UI -------------------------------------------------------------
    def _act(self, text, slot, icon=None, shortcut=None, tip=None, tb=None, checkable=False):
        a = QAction(text, self, checkable=checkable)
        a.triggered.connect(slot)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
        sc = a.shortcut().toString(QKeySequence.NativeText)
        a.setToolTip(f"{tip or text} ({sc})" if sc else (tip or text))
        if icon:
            self._icons.append((a, icon))
        if tb is not None:
            tb.addAction(a)
        self.addAction(a)  # shortcuts work wherever the action is shown
        return a

    def _build_toolbar(self):
        tb = QToolBar("Main", objectName="mainBar")
        tb.setMovable(False)
        tb.setIconSize(QSize(20, 20))
        tb.setToolButtonStyle(Qt.ToolButtonIconOnly)
        self.addToolBar(tb)
        self.main_bar = tb
        self.sidebar_act = self._act("Pages", self._toggle_sidebar, "sidebar", "F4", "Show or hide the page list",
                                     tb, checkable=True)
        self.sidebar_act.setChecked(True)
        self.organize_act = self._act("Organize Pages", lambda: self.organize(not self._organizing()), "pages",
                                      "Ctrl+Shift+O", "See all the pages at once: drag to reorder, rotate, "
                                      "delete, insert", tb)
        tb.addSeparator()
        self.open_act = self._act("Open…", self.open_dialog, "open", QKeySequence.Open, "Open a PDF", tb)
        self.save_act = self._act("Save", self.save, "save", QKeySequence.Save, "Save", None)
        self.save_as_act = self._act("Save As…", self.save_as, None, QKeySequence.SaveAs, "Save as a new file")
        self.export_act = self._act("Save As Picture or Text…", self.save_as_picture, None, "Ctrl+Shift+E",
                                    "Save pages as pictures (PNG, JPEG, WebP, TIFF, BMP, SVG) or the text as a .txt file")
        self.compress_act = self._act("Reduce File Size…", self.reduce_size, None, None,
                                      "Make the PDF smaller: compress pictures, cut fonts down, remove wasted space")
        save_btn = QToolButton()
        save_btn.setDefaultAction(self.save_act)
        menu = QMenu(save_btn)
        menu.addAction(self.save_as_act)
        menu.addAction(self.export_act)
        menu.addAction(self.compress_act)
        self.password_act = self._act("Protect with Password…", lambda: PR.protect(self), "lock", None,
                                      "Lock the PDF: it asks for a password when opened")
        self.unprotect_act = self._act("Remove Password…", lambda: PR.unprotect(self), None, None,
                                       "Take the password off this PDF")
        menu.addSeparator()
        menu.addAction(self.password_act)
        menu.addAction(self.unprotect_act)
        save_btn.setMenu(menu)
        save_btn.setPopupMode(QToolButton.MenuButtonPopup)
        tb.addWidget(save_btn)
        self.print_act = self._act("Print…", self.print_document, "print", QKeySequence.Print, "Print", tb)
        self.combine_act = self._act("Combine Files into PDF…", self.combine_pdfs, None, None,
                                     "Put several PDF files and pictures together into one new PDF")
        self.preview_act = self._act("Print Preview…", self.print_preview, None, None, "See the pages before printing")
        tb.addSeparator()
        self.undo_act = self._act("Undo", self.undo, "undo", QKeySequence.Undo, tb=tb)
        self.redo_act = self._act("Redo", self.redo, "redo", QKeySequence.Redo, tb=tb)
        tb.addSeparator()

        group = QActionGroup(self)
        self.mode_actions: dict[str, QAction] = {}
        for mode, label, icon, key, tip in (
                ("view", "View", "view", "Esc", "Browse the document"),
                ("select", "Select", "select", "V", "Select text to move, resize (drag the handles) or delete it"),
                ("edit", "Edit Text", "edit", "E", "Click a paragraph or line to edit it in place"),
                ("add", "Add Text", "add", "T", "Drag a box (or click) to add Khmer text"),
                ("highlight", "Highlight", "highlight", "H", "Drag over text to highlight it"),
                ("note", "Note", "note", "N", "Click to add a comment note"),
                ("tick", "Tick", "check", "K", "Click a checkbox to tick it; click again to clear it")):
            a = self._act(label, lambda _=False, m=mode: self.set_mode(m), icon, key, tip, tb, checkable=True)
            group.addAction(a)
            self.mode_actions[mode] = a
            btn = tb.widgetForAction(a)
            if mode not in ("highlight", "note", "tick"):  # (icons only: the toolbar is full)
                btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.mode_actions["view"].setChecked(True)
        self.sign_act = self._act("Sign…", self.sign, "sign", "Ctrl+Shift+S",
                                  "Place your signature (draw it once, or use a picture of it)", tb)
        self.insert_pic_act = self._act("Insert Picture…", self.insert_picture, "image", "Ctrl+Shift+I",
                                        "Put a picture on the page: pick the file, then click where it goes", tb)
        self.delete_act = self._act("Delete", self.delete_selection, "delete", QKeySequence.Delete,
                                    "Delete the selected text", tb)
        self.delete_act.setEnabled(False)
        self.replace_img_act = self._act("Replace Image", self.replace_image, "image", None,
                                         "Put another picture in place of the selected one", tb)
        tb.widgetForAction(self.replace_img_act).setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.replace_img_act.setEnabled(False)
        tb.addSeparator()

        area = self._act("Recognize Area", lambda _=False: self.set_mode("ocr"), "ocr", "R",
                         "Drag a box over the words to read with OCR: only that part is read", None, checkable=True)
        group.addAction(area)
        self.mode_actions["ocr"] = area
        self.ocr_act = self._act("Recognize This Page", self.ocr_page, None, "Ctrl+Shift+R",
                                 "Read the whole page with OCR so it can be searched and edited", None)
        self.ocr_all_act = self._act("Recognize All Pages", self.ocr_all, None, None,
                                     "Run OCR on every page of the document")
        ocr_btn = QToolButton()
        ocr_btn.setDefaultAction(area)
        m = QMenu(ocr_btn)
        m.addAction(area)
        m.addAction(self.ocr_act)
        m.addAction(self.ocr_all_act)
        ocr_btn.setMenu(m)
        ocr_btn.setPopupMode(QToolButton.MenuButtonPopup)
        ocr_btn.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        tb.addWidget(ocr_btn)
        self.limon_act = self._act("Convert to Unicode", self.convert_limon, "convert", None,
                                   "Rewrite text in legacy Khmer fonts (Limon, ABC, Khek...) as Unicode Khmer", tb)
        tb.widgetForAction(self.limon_act).setToolButtonStyle(Qt.ToolButtonTextBesideIcon)


        # buttons with a label beside the icon: icons only when the window is too narrow for them
        self._labeled = [b for b in tb.findChildren(QToolButton)
                         if b.toolButtonStyle() == Qt.ToolButtonTextBesideIcon]
        self._compact = False
        tb.installEventFilter(self)

        # second row: text style
        self.addToolBarBreak()
        fb = QToolBar("Text", objectName="formatBar")
        fb.setMovable(False)
        fb.setIconSize(QSize(18, 18))
        self.addToolBar(fb)
        fb.addWidget(QLabel("  Font  ", objectName="muted"))
        self.font_box = QComboBox()
        self.font_box.setMinimumWidth(200)
        self.font_box.addItems(list(self.fonts.paths))
        if self.fonts.latin:   # English fonts after the Khmer ones
            self.font_box.insertSeparator(list(self.fonts.paths).index(self.fonts.latin[0]))
        self.font_box.addItem("Add font file…")
        self.font_box.setCurrentText(self.cur_font)
        self.font_box.currentTextChanged.connect(self._font_changed)
        fb.addWidget(self.font_box)
        fb.addWidget(QLabel("  Size  ", objectName="muted"))
        self.size_spin = QDoubleSpinBox()
        self.size_spin.setRange(4, 200)
        self.size_spin.setDecimals(1)
        self.size_spin.setSuffix(" pt")
        self.size_spin.setValue(self.cur_size)
        self.size_spin.valueChanged.connect(self._size_changed)
        fb.addWidget(self.size_spin)
        fb.addWidget(QLabel("  Colour  ", objectName="muted"))
        self.color_btn = QPushButton()
        self.color_btn.setFixedSize(28, 24)
        self.color_btn.setToolTip("Text colour")
        self.color_btn.setCursor(Qt.PointingHandCursor)
        self.color_btn.clicked.connect(self._pick_color)
        fb.addWidget(self.color_btn)
        self.bold_act = QAction("B", self, checkable=True)
        self.bold_act.setToolTip("Bold (Ctrl+B while typing)")
        self.bold_act.triggered.connect(lambda: self._toggle_style("bold"))
        self.italic_act = QAction("I", self, checkable=True)
        self.italic_act.setToolTip("Italic (Ctrl+I while typing)")
        self.italic_act.triggered.connect(lambda: self._toggle_style("italic"))
        for act, bold in ((self.bold_act, True), (self.italic_act, False)):
            fb.addAction(act)
            btn = fb.widgetForAction(act)
            f = QFont(btn.font())
            f.setBold(bold)
            f.setItalic(not bold)
            btn.setFont(f)
            act.setEnabled(False)
        fb.addSeparator()
        self.insert_zwsp_act = self._act("Word Break", self.insert_zwsp, "wordbreak", "Ctrl+Shift+Space",
                                         "Insert an invisible Khmer word break (ZWSP) where a line may wrap", fb)
        fb.widgetForAction(self.insert_zwsp_act).setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.insert_zwsp_act.setEnabled(False)
        spacer = QWidget()
        spacer.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        fb.addWidget(spacer)
        self.tool_hint = QLabel("", objectName="hint")
        fb.addWidget(self.tool_hint)
        fb.addWidget(QLabel("  "))
        self._refresh_undo_actions()

    def _build_statusbar(self):
        sb = self.statusBar()
        sb.setSizeGripEnabled(False)

        def btn(icon, tip, slot):
            b = QToolButton(autoRaise=True)
            b.setToolTip(tip)
            b.clicked.connect(slot)
            b.setIconSize(QSize(16, 16))
            self._icons.append((b, icon))
            return b

        self.prev_btn = btn("prev", "Previous page (PgUp)", lambda: self.goto(self.page_no - 1))
        self.next_btn = btn("next", "Next page (PgDown)", lambda: self.goto(self.page_no + 1))
        for key, step in (("PgUp", -1), ("PgDown", 1)):
            a = QAction(self)
            a.setShortcut(key)
            a.triggered.connect(lambda _=False, s=step: self.goto(self.page_no + s))
            self.addAction(a)
        self.page_spin = QSpinBox()
        self.page_spin.setMinimum(1)
        self.page_spin.setFixedWidth(64)
        self.page_spin.setAlignment(Qt.AlignCenter)
        self.page_spin.valueChanged.connect(lambda v: self.goto(v - 1))
        self.page_total = QLabel(" / 0 ")
        zoom_out = btn("zoomout", "Zoom out (Ctrl+−)", lambda: self.set_zoom(self.zoom / 1.2))
        zoom_in = btn("zoomin", "Zoom in (Ctrl++)", lambda: self.set_zoom(self.zoom * 1.2))
        for seq, f in ((QKeySequence.ZoomIn, 1.2), (QKeySequence.ZoomOut, 1 / 1.2)):
            a = QAction(self)
            a.setShortcut(seq)
            a.triggered.connect(lambda _=False, f=f: self.set_zoom(self.zoom * f))
            self.addAction(a)
        self.zoom_label = QToolButton(autoRaise=True)
        self.zoom_label.setText("100%")
        self.zoom_label.setMinimumWidth(56)
        self.zoom_label.setPopupMode(QToolButton.InstantPopup)
        zm = QMenu(self.zoom_label)
        zm.addAction("Fit width", self.fit_width)
        zm.addSeparator()
        for z in (50, 75, 100, 125, 150, 200, 300):
            zm.addAction(f"{z}%", lambda z=z: self.set_zoom(z / 100))
        self.zoom_label.setMenu(zm)
        fit = btn("fit", "Fit width", self.fit_width)
        self._nav = [self.prev_btn, self.page_spin, self.page_total, self.next_btn, zoom_out, self.zoom_label,
                     zoom_in, fit]
        for w in self._nav[:4]:
            sb.addPermanentWidget(w)
        gap = QLabel("   ")
        self._nav_gaps = [gap]
        sb.addPermanentWidget(gap)
        for w in self._nav[4:]:
            sb.addPermanentWidget(w)

    def _build_menus(self):
        mb = self.menuBar()
        a = self._act
        # page operations (Pages menu, and right-click on the page list)
        self.page_acts = [
            a("Insert Blank Page", self.insert_blank_page, "pageadd", None, "Add an empty page after this one"),
            a("Insert Pages from PDF or Picture…", self.insert_from_pdf, None, None,
              "Merge: add the pages of another PDF, or a picture as a page, after this page"),
            a("Extract Pages…", self.extract_pages, None, None, "Split: save some pages as a new PDF"),
            a("Save Pages as Pictures…", self.save_as_picture, None, None,
              "Save the selected pages as PNG, JPEG or other pictures"),
            a("Duplicate Page", self.duplicate_pages, None, "Ctrl+Shift+D", "Copy the selected pages"),
            None,
            a("Rotate Left", lambda: self.rotate_pages(-90), "rotleft", "Ctrl+[", "Turn the page left"),
            a("Rotate Right", lambda: self.rotate_pages(90), "rotright", "Ctrl+]",
              "Turn the page right"),
            None,
            a("Move Page Up", lambda: self.move_pages(-1), None, "Ctrl+Shift+Up", "Move the page one place earlier"),
            a("Move Page Down", lambda: self.move_pages(1), None, "Ctrl+Shift+Down", "Move the page one place later"),
            None,
            a("Delete Page…", self.delete_pages, None, None, "Remove the selected pages"),
        ]
        self.numbers_act = a("Page Numbers…", lambda: PT.page_numbers(self), None, None,
                             "Number the pages (១ ២ ៣ or 1 2 3)")
        self.watermark_act = a("Watermark…", lambda: PT.watermark(self), None, None,
                               "Put text (DRAFT, សម្ងាត់...) or a logo across the pages")
        self.split_act = a("Split into Files…", lambda: PT.split(self), None, None,
                           "Save the pages as several PDF files: every N pages or by ranges")
        self.doc_page_acts = [self.numbers_act, self.watermark_act, None, self.split_act]
        self.about_act = a("About KhmerPDF Editor", self.about)
        self.update_act = a("Check for Updates…", lambda: self.check_updates(quiet=False))
        self.auto_update_act = a("Check for Updates Automatically", lambda on: self.settings.setValue("update/auto", on),
                                 checkable=True)
        self.auto_update_act.setChecked(self.settings.value("update/auto", True, type=bool))
        if updater.managed():  # updates come from IT
            self.auto_update_act.setChecked(False)
            self.auto_update_act.setEnabled(False)
        self.quit_act = a("Quit", self.close, None, QKeySequence.Quit)
        self.close_tab_act = a("Close", lambda: self.close_tab(self.tab_bar.currentIndex()), None,
                               QKeySequence.Close, "Close this document")
        self.next_tab_act = a("Next Document", lambda: self._step_tab(1), None, "Ctrl+Tab")
        self.prev_tab_act = a("Previous Document", lambda: self._step_tab(-1), None, "Ctrl+Shift+Tab")
        self.zoom_in_act = a("Zoom In", lambda: self.set_zoom(self.zoom * 1.2))
        self.zoom_out_act = a("Zoom Out", lambda: self.set_zoom(self.zoom / 1.2))
        self.zoom_100_act = a("Actual Size", lambda: self.set_zoom(1.0), None, "Ctrl+0")
        self.fit_act = a("Fit Width", self.fit_width)
        self.full_act = a("Full Screen", self.toggle_full_screen, None, "F11",
                          "Fill the whole screen (F11 again to leave)")
        self.find_act = a("Find…", self.open_find, None, QKeySequence.Find, "Find text in the document")

        def menu(title, items):
            m = mb.addMenu(title)
            for item in items:
                if item is None:
                    m.addSeparator()
                elif isinstance(item, QMenu):
                    m.addMenu(item)
                else:
                    m.addAction(item)
            return m

        self.recent_menu = QMenu("Open Recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        menu("&File", [self.open_act, self.recent_menu, self.combine_act, None, self.save_act, self.save_as_act,
                       self.export_act, self.compress_act, None, self.password_act, self.unprotect_act, None,
                       self.print_act, self.preview_act, None, self.close_tab_act, self.quit_act])
        menu("&Edit", [self.undo_act, self.redo_act, None, self.find_act, self.delete_act, self.replace_img_act])
        menu("&View", [self.sidebar_act, None, self.zoom_in_act, self.zoom_out_act, self.zoom_100_act,
                       self.fit_act, self.full_act, None, self.next_tab_act, self.prev_tab_act])
        self.pages_menu = menu("&Pages", [self.organize_act, None, *self.page_acts, None, *self.doc_page_acts])
        menu("&Insert", [self.mode_actions["add"], self.insert_pic_act, self.sign_act, self.mode_actions["tick"],
                         self.mode_actions["note"]])
        menu("&Tools", [*self.mode_actions.values(), None, self.sign_act, self.insert_zwsp_act, None,
                        self.ocr_act, self.ocr_all_act, self.limon_act])
        menu("&Help", [self.update_act, self.auto_update_act, None, self.about_act])

    def _fill_recent_menu(self):
        self.recent_menu.clear()
        for path in self._recent():
            self.recent_menu.addAction(Path(path).name, lambda p=path: self._open_recent(p)).setToolTip(path)
        if self.recent_menu.isEmpty():
            self.recent_menu.addAction("(none)").setEnabled(False)

    def about(self):
        QMessageBox.about(self, f"About {APP_NAME}",
                          f"<b>{APP_NAME}</b> {__version__}<br><br>A PDF editor built for Khmer text: correct "
                          "shaping, searchable text, recovery of broken Khmer PDFs, legacy font (Limon, ABC) conversion and OCR."
                          "<br><br>Footprints International School<br><br>"
                          "<small>Built with PyMuPDF (AGPL), Qt for Python, HarfBuzz and Tesseract OCR. "
                          "Fonts: Khmer OS (LGPL), Battambang and Moul (OFL), and more Khmer fonts under the OFL, LGPL and Apache licences.<br>"
                          f"Free software under the GNU AGPL-3.0. Source code: "
                          f"<a href='https://github.com/{updater.REPO}'>github.com/{updater.REPO}</a></small>")

    # ---- updates (GitHub Releases) ------------------------------------------
    def _auto_check_updates(self):
        """At most once a day, if the user hasn't turned it off. Says nothing unless there's a new version."""
        if updater.managed():
            return  # installed by IT (MSI): they deploy new versions
        if self.auto_update_act.isChecked() and time.time() - float(self.settings.value("update/last_check", 0) or 0) >= 86400:
            self.check_updates(quiet=True)

    def check_updates(self, quiet: bool = False):
        self.settings.setValue("update/last_check", time.time())

        def work():
            try:
                self._updates.checked.emit(updater.fetch_latest(), None, quiet)
            except updater.UpdateError as ex:
                self._updates.checked.emit(None, str(ex), quiet)
        threading.Thread(target=work, daemon=True).start()

    def _update_checked(self, release, error, quiet):
        if error:
            if not quiet:
                QMessageBox.warning(self, "Check for Updates", error)
            return
        if not release.version or not updater.is_newer(release.version):
            if not quiet:
                QMessageBox.information(self, "Check for Updates", f"You have the latest version ({__version__}).")
            return
        if quiet and self.settings.value("update/skip") == release.version:
            return
        if updater.managed():
            QMessageBox.information(self, "Check for Updates",
                                    f"{APP_NAME} {release.version} is available. You have {__version__}.\n\n"
                                    "This copy was installed by your IT department, which updates it.")
            return
        kind = updater.install_kind()
        box = QMessageBox(self)
        box.setWindowTitle("Update Available")
        box.setIcon(QMessageBox.Information)
        box.setText(f"<b>{APP_NAME} {release.version}</b> is available. You have {__version__}.")
        box.setInformativeText("Update Now downloads it, checks it and installs it. The app closes (it asks about unsaved "
                               "changes first) and opens again." if kind else
                               "This copy can't update itself: download the new version from the release page.")
        if release.notes:
            box.setDetailedText(release.notes)
        now = box.addButton("Update Now" if kind else "Open Download Page", QMessageBox.AcceptRole)
        skip = box.addButton("Skip This Version", QMessageBox.ActionRole)
        box.addButton("Later", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is skip:
            self.settings.setValue("update/skip", release.version)
        elif box.clickedButton() is now:
            if kind:
                self._start_update(release, kind)
            else:
                QDesktopServices.openUrl(QUrl(release.page))

    def _start_update(self, release, kind):
        self._update_cancel = False
        self._update_box = QProgressDialog(f"Downloading {APP_NAME} {release.version}…", "Cancel", 0, 0, self)
        self._update_box.setWindowTitle("Update")
        self._update_box.setWindowModality(Qt.WindowModal)
        self._update_box.setMinimumDuration(0)
        self._update_box.canceled.connect(lambda: setattr(self, "_update_cancel", True))
        self._update_box.show()

        def progress(done, total):
            self._updates.progress.emit(done, total)
            return not self._update_cancel

        def work():
            try:
                self._updates.prepared.emit((release, kind, updater.prepare(release, kind, progress)), None)
            except updater.UpdateError as ex:
                self._updates.prepared.emit(None, str(ex))
        threading.Thread(target=work, daemon=True).start()

    def _update_progress(self, done, total):
        if self._update_box and total:
            self._update_box.setMaximum(100)
            self._update_box.setValue(int(done * 100 / total))
            self._update_box.setLabelText(f"Downloading… {done / 1048576:.0f} of {total / 1048576:.0f} MB")

    def _update_prepared(self, result, error):
        if self._update_box:
            self._update_box.close()
            self._update_box = None
        if error:
            if not self._update_cancel:
                QMessageBox.warning(self, "Update", error)
            return
        release, kind, file = result
        # Closing asks about each changed document; cancelling there stops the update
        if not self.close():
            if kind == "appimage":
                Path(file).unlink(missing_ok=True)
            return
        try:
            updater.install(kind, Path(file))
        except updater.UpdateError as ex:
            QMessageBox.warning(None, "Update", str(ex))
        QApplication.quit()

    # ---- pages ------------------------------------------------------------
    def _selected_pages(self) -> list[int]:
        """The pages picked in the page list (Ctrl/Shift-click), else this page."""
        if self._organizing():
            return self.organizer.selected() or [self.page_no]
        rows = sorted(i.row() for i in self.thumbs.selectedIndexes())
        return rows if len(rows) > 1 else [self.page_no]

    def _organizing(self) -> bool:
        return self.stack.currentWidget() is getattr(self, "organizer", None)

    def organize(self, on: bool, page: int | None = None):
        """Open (or leave) the Organize Pages view; leaving it on `page` shows that page."""
        if not self.doc:
            return
        self._close_inline(save=True)
        if on:
            self.stack.setCurrentWidget(self.organizer)
            self.organizer.rebuild()
            self.organizer.grid.setFocus()
            return
        if page is not None:
            self.page_no = page
        self.stack.setCurrentIndex(1)
        self._rebuild_thumbs()
        self.render()

    def _pages_changed(self, select: list[int] | None = None):
        """After pages were added, removed or moved."""
        HP.changed(self.doc)
        n = self.doc.page_count
        self.page_no = min(select[0] if select else self.page_no, n - 1)
        self.page_spin.blockSignals(True)
        self.page_spin.setMaximum(n)
        self.page_spin.blockSignals(False)
        self.page_total.setText(f" / {n} ")
        self.dirty = True
        self.search_hits = []
        self.canvas.selected = None
        self._rebuild_thumbs()
        if select and len(select) > 1:
            for r in select:
                self.thumbs.item(r).setSelected(True)
        if self._organizing():
            self.organizer.rebuild(select)
        self.render()
        self._refresh_undo_actions()

    def _page_op(self, op, done: str, select=None) -> bool:
        """Run a page operation as one undo step. `op(doc)` returns what
        `select(result)` turns into the pages to show/select afterwards."""
        if not self.doc:
            return False
        self._close_inline(save=True)
        self._snapshot()
        try:
            result = op(self.doc)
        except ValueError as exc:
            self.undo_stack.pop()
            QMessageBox.information(self, APP_NAME, str(exc))
            return False
        except Exception as exc:
            self._restore(self.undo_stack.pop())
            self._pages_changed()
            QMessageBox.critical(self, APP_NAME, f"Could not change the pages:\n{exc}")
            return False
        self._pages_changed(select(result) if select else None)
        self.statusBar().showMessage(done + " (Ctrl+Z to undo)", 5000)
        return True

    def insert_blank_page(self):
        self._page_op(lambda d: P.insert_blank(d, self.page_no + 1, like=self.page_no), "Blank page added",
                      lambda n: [n])

    def insert_from_pdf(self):
        if not self.doc:
            return
        start = str(Path(self.path).parent) if self.path else ""
        paths, _ = QFileDialog.getOpenFileNames(self, "Insert pages from PDFs or pictures (Ctrl+click to pick several)",
                                                start, C.FILTER)
        if not paths:
            return
        srcs, problems = [], []
        for path in paths:  # in the order picked
            try:
                srcs.append(C.open_source(path))
            except ValueError as exc:
                problems.append(str(exc))
        if problems:
            QMessageBox.warning(self, APP_NAME, "\n\n".join(problems))
        if not srcs:
            return
        at = self.page_no + 1

        def insert(d):
            n = 0
            for src in srcs:
                n += P.insert_pdf(d, src, at + n)
            return n
        what = Path(paths[0]).name if len(paths) == 1 else f"{len(srcs)} files"
        self._page_op(insert, f"Added {sum(s.page_count for s in srcs)} page(s) from {what}", lambda n: [at])

    def extract_pages(self):
        if not self.doc:
            return
        text, ok = QInputDialog.getText(self, "Extract pages", f"Pages to save as a new PDF (1-{self.doc.page_count}), "
                                        "e.g. 1-3, 5:", text=P.describe(self._selected_pages()))
        if not ok:
            return
        try:
            pages = P.parse_ranges(text, self.doc.page_count)
        except ValueError as exc:
            QMessageBox.information(self, APP_NAME, str(exc))
            return
        stem = Path(self.path).stem if self.path else "document"
        start = str(Path(self.path).with_name(f"{stem} (pages {P.describe(pages)}).pdf")) if self.path else ""
        path, _ = QFileDialog.getSaveFileName(self, "Save extracted pages", start, "PDF files (*.pdf)")
        if not path:
            return
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        try:
            P.extract(self.doc, pages).save(path, garbage=3, deflate=True)
        except Exception as exc:
            QMessageBox.critical(self, APP_NAME, f"Could not save:\n{exc}")
            return
        self.statusBar().showMessage(f"Saved {len(pages)} page(s) to {path}", 6000)

    def save_as_picture(self):
        """Pages as pictures or SVG files, or the text as a .txt file (export.py)."""
        if not self.doc:
            return
        self._close_inline(save=True)
        dlg = X.ExportDialog(self.doc, self.page_no, self._selected_pages(), self.settings, self)
        if dlg.exec() != QDialog.Accepted:
            return
        fmt, pages, dpi, quality = dlg.format, dlg.pages(), dlg.dpi, dlg.quality.value()
        src = self.path or self.untitled
        stem = Path(src).stem if src else "document"
        if len(pages) == 1 and fmt.key != "txt" and self.doc.page_count > 1:
            stem += f" (page {pages[0] + 1})"
        folder = Path(src).parent if src and Path(src).parent.is_dir() else Path.home()
        several = len(pages) > 1 and fmt.key != "txt"
        title = f"Save {len(pages)} pages as {fmt.key.upper()} (each page gets its number after the name)" if several \
            else f"Save as {fmt.key.upper()}"
        path, _ = QFileDialog.getSaveFileName(self, title, str(folder / f"{stem}.{fmt.key}"),
                                              f"{fmt.name} (*.{fmt.key})", "",
                                              QFileDialog.DontConfirmOverwrite if several else QFileDialog.Options())
        if not path:
            return
        if Path(path).suffix.lower() != f".{fmt.key}" and not (fmt.key == "jpg" and Path(path).suffix.lower() == ".jpeg") \
                and not (fmt.key == "tiff" and Path(path).suffix.lower() == ".tif"):
            path += f".{fmt.key}"
        if fmt.key == "txt":
            names = [path]
        else:
            names = X.file_names(path, pages, self.doc.page_count)
            existing = [n for n in names if Path(n).exists()] if several else []
            if existing and QMessageBox.question(
                    self, APP_NAME, f"{len(existing)} of these files already exist, like “{Path(existing[0]).name}”."
                    "\n\nReplace them?", QMessageBox.Yes | QMessageBox.Cancel) != QMessageBox.Yes:
                return
        progress = QProgressDialog("Saving…", "Cancel", 0, len(pages), self)
        progress.setWindowTitle(APP_NAME)
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(400)
        done, lowered = 0, []
        try:
            if fmt.key == "txt":
                progress.setLabelText("Reading the text…")
                QApplication.processEvents()
                X.save_text(self.doc, pages, path)
                done = len(pages)
            else:
                for k, (n, name) in enumerate(zip(pages, names)):
                    progress.setLabelText(f"Saving page {n + 1}" + (f" ({k + 1} of {len(pages)})…"
                                                                     if len(pages) > 1 else "…"))
                    progress.setValue(k)
                    QApplication.processEvents()
                    if progress.wasCanceled():
                        break
                    used = X.save_page(self.doc[n], name, fmt, dpi, quality)
                    if round(used) < dpi:
                        lowered.append((n, round(used)))
                    done += 1
        except Exception as exc:
            QMessageBox.critical(self, APP_NAME, f"Could not save:\n{exc}")
            return
        finally:
            progress.close()
        if not done:
            return
        where = names[0] if done == 1 or fmt.key == "txt" else f"{Path(names[0]).parent} ({Path(names[0]).name} …)"
        msg = f"Saved {done} page{'s' if done != 1 else ''} as {fmt.key.upper()}: {where}"
        if lowered:
            n, d = lowered[0]
            msg += (f". Page {n + 1} is very large, so it was saved at {d} dpi"
                    + (f" (and {len(lowered) - 1} more)" if len(lowered) > 1 else ""))
        self.statusBar().showMessage(msg, 8000)

    def reduce_size(self):
        """Make the PDF smaller (compress.py): save it as a new file or use it here."""
        if not self.doc:
            return
        self._close_inline(save=True)
        data = self.doc.tobytes()
        if not self.dirty and self.path and Path(self.path).is_file():
            now = Path(self.path).stat().st_size
        else:  # what Save would write now
            now = len(self.doc.tobytes(garbage=3, deflate=True))
        dlg = CompressDialog(data, now, Z.has_pictures(self.doc), self.settings, self)
        dlg.exec()
        if dlg.action == "use":
            self._use_smaller(dlg.result)
            self.statusBar().showMessage(f"The PDF is now {Z.human(len(dlg.result))} — Save to keep it (Ctrl+S). "
                                         "Undo brings back the original.", 8000)
        elif dlg.action == "copy":
            src = self.path or self.untitled
            folder = Path(src).parent if src and Path(src).parent.is_dir() else Path.home()
            start = folder / f"{Path(src).stem if src else 'document'} (smaller).pdf"
            path, _ = QFileDialog.getSaveFileName(self, "Save the smaller PDF", str(start), "PDF files (*.pdf)")
            if not path:
                return
            if not path.lower().endswith(".pdf"):
                path += ".pdf"
            tmp = None
            try:
                fd, tmp = tempfile.mkstemp(suffix=".pdf", dir=str(Path(path).parent))
                with os.fdopen(fd, "wb") as f:
                    f.write(dlg.result)
                os.replace(tmp, path)
            except Exception as exc:
                if tmp:
                    Path(tmp).unlink(missing_ok=True)
                QMessageBox.critical(self, APP_NAME, f"Could not save:\n{exc}")
                return
            if self.path and os.path.samefile(path, self.path):  # saved over the open file: show what's there now
                self._use_smaller(dlg.result)
                self.dirty = False
                self._update_title()
            self.statusBar().showMessage(f"Saved {Z.human(len(dlg.result))} to {path}", 8000)

    def _use_smaller(self, data: bytes):
        """The open document becomes `data` (one undo step)."""
        self._snapshot()
        self._restore((data, self.page_no))
        self._changed(list(range(self.doc.page_count)))

    def duplicate_pages(self):
        pages = self._selected_pages()
        self._page_op(lambda d: P.duplicate(d, pages), f"Duplicated {len(pages)} page(s)", lambda new: new)

    def delete_pages(self):
        if not self.doc:
            return
        pages = self._selected_pages()
        what = f"page {pages[0] + 1}" if len(pages) == 1 else f"{len(pages)} pages ({P.describe(pages)})"
        if QMessageBox.question(self, APP_NAME, f"Delete {what}?") != QMessageBox.Yes:
            return
        self._page_op(lambda d: P.delete(d, pages), f"Deleted {what}", lambda _: [min(pages)])

    def rotate_pages(self, degrees: int):
        pages = self._selected_pages()
        self._page_op(lambda d: P.rotate(d, pages, degrees), f"Rotated {len(pages)} page(s)", lambda _: pages)

    def move_pages(self, step: int):
        pages = self._selected_pages()
        self._page_op(lambda d: P.move(d, pages, step), "Moved", lambda new: new)

    def _thumbs_reordered(self):
        order = [self.thumbs.item(i).data(Qt.UserRole) for i in range(self.thumbs.count())]
        if order == list(range(len(order))):
            return
        current = order.index(self.page_no)
        self._page_op(lambda d: P.reorder(d, order), "Pages reordered", lambda _: [current])

    # ---- printing -----------------------------------------------------------
    def print_document(self):
        """Print, with a preview of the paper beside the settings."""
        if not self.doc:
            return
        from .printing import PrintDialog
        self._close_inline(save=True)
        dlg = PrintDialog(self.doc, self.page_no, self._selected_pages(), self,
                          doc_name=Path(self.path).name if self.path else APP_NAME)
        if dlg.exec() != QDialog.Accepted:
            return
        sent = dlg.print_now(self)
        if sent:
            self.statusBar().showMessage(f"Sent {sent} page(s) to the printer", 5000)

    def print_preview(self):
        self.print_document()  # the print dialog shows the preview

    def paint_pages(self, printer, pages: list[int], progress: bool = True) -> bool:
        """Draw pages onto a printer, fitted to the paper (see printing.paint)."""
        from .printing import paint
        return paint(printer, self.doc, pages, parent=self, progress=progress)

    def apply_theme(self, t: T.Theme):
        self.theme = t
        app = QApplication.instance()
        app.setStyle(QStyleFactory.create("Fusion"))
        app.setPalette(T.palette(t))
        app.setStyleSheet(T.stylesheet(t))
        for w, name in self._icons:
            w.setIcon(T.icon(name, t))
        self.find_bar.set_theme(t)
        ext = self.main_bar.findChild(QToolButton, "qt_toolbar_ext_button")
        if ext:  # (Qt's own arrow doesn't show with the app's style)
            ext.setIcon(T.icon("next", t))
        for i in range(self.tab_bar.count()):
            self.tab_bar.tabButton(i, QTabBar.RightSide).setIcon(T.icon("close", t))
        self.canvas.theme = t
        self.canvas.update()
        self.welcome.set_theme(t)
        self._paint_color_btn()
        if self.banner.isVisible() and self.doc:
            self._update_banner()

    def _doc_controls(self, on: bool):
        for a in (self.save_act, self.save_as_act, self.export_act, self.compress_act, self.password_act,
                  self.close_tab_act,
                  self.next_tab_act, self.prev_tab_act,
                  self.ocr_act, self.ocr_all_act, self.limon_act,
                  self.print_act, self.preview_act, self.sign_act, self.insert_pic_act, self.organize_act,
                  *self.mode_actions.values(),
                  *[x for x in getattr(self, "page_acts", []) if x],
                  *[x for x in getattr(self, "doc_page_acts", []) if x]):
            a.setEnabled(on)
        for w in self._nav + self._nav_gaps:
            w.setVisible(on)
        self.find_act.setEnabled(on)
        if not on:
            self.find_bar.reset()
        self.stack.setCurrentIndex(1 if on else 0)  # (also leaves Organize Pages)

    def _toggle_sidebar(self):
        self.thumbs.setVisible(self.sidebar_act.isChecked())

    def _paint_color_btn(self):
        self.color_btn.setStyleSheet(f"QPushButton {{ background: {self.cur_color.name()}; border: 2px solid "
                                     f"{self.theme.raised}; outline: 1px solid {self.theme.border}; "
                                     f"border-radius: 5px; padding: 0; }}")

    def _pick_color(self):
        c = QColorDialog.getColor(self.cur_color, self, "Text colour")
        if c.isValid():
            self.cur_color = c
            self._paint_color_btn()
            self._style_inline("color")
        if self.inline:
            self.inline["editor"].setFocus()

    def _size_changed(self, v: float):
        self.cur_size = v
        self._style_inline("size")

    def _font_changed(self, name: str):
        if name != "Add font file…":
            self._apply_font(name)
            return
        paths, _ = QFileDialog.getOpenFileNames(self, "Add Khmer fonts (Ctrl+click to pick several)", "",
                                                "Fonts (*.ttf *.otf)")
        self.font_box.blockSignals(True)
        for path in paths:  # the last one added is the font used next
            try:
                load_font(path)
                name = self.fonts.add(Path(path).stem.replace("-", " "), path)
                self.font_box.insertItem(self.font_box.count() - 1, name)
                self.cur_font = name
            except Exception as exc:
                QMessageBox.warning(self, APP_NAME, f"Could not load font {Path(path).name}:\n{exc}")
        self.font_box.setCurrentText(self.cur_font)
        self.font_box.blockSignals(False)
        self._apply_font(self.cur_font)

    def _apply_font(self, name: str):
        """A font picked in the toolbar: for the selected text only when text
        is selected in the edit box (the rest keeps its own font), otherwise
        for all of it and for what is typed next."""
        ed = self.inline["editor"] if getattr(self, "inline", None) else None
        if ed is not None and ed.textCursor().hasSelection() and self.inline["kind"] != "field":
            base = self.cur_font
            self.cur_font = name
            self._style_inline("font")
            self.cur_font = base  # the text's own font is still the base
            ed.setFont(self.fonts.qfont(base, self.cur_size * self.canvas.scale))
            ed.setFocus()
            return
        self.cur_font = name
        self._style_inline("font")

    HINTS = {"view": "", "select": "Drag to move · handles resize · Delete removes · double-click edits",
             "edit": "Click text to edit it in place", "add": "Drag a box (or click) and type",
             "highlight": "Drag over text (or click a line) to highlight it", "note": "Click where the note goes",
             "place": "Click where your signature goes · Esc cancels",
             "tick": "Click a checkbox to tick it · click again to clear it",
             "ocr": "Drag a box over the words to read · Esc stops"}

    def set_mode(self, mode: str):
        self._close_inline(save=True)
        if mode != "place":
            self._signature = None
            self.mode_actions[mode].setChecked(True)
        self.canvas.mode = mode
        self.canvas.hover = None
        if mode != "select" and self.canvas.selected:
            self.canvas.selected = None
            self._selection_changed(None)
        self.canvas.setCursor(Qt.CrossCursor if mode in ("add", "highlight", "note", "place", "tick", "ocr")
                              else Qt.ArrowCursor)
        self.tool_hint.setText(self.HINTS[mode])
        hints = {"view": "", "select": "Click text to select it. Drag it to move it; drag a side handle to change "
                                       "its width, a corner to make it bigger or smaller.",
                 "add": "Drag a box (or click) and type. Enter = save, Shift+Enter = new line.",
                 "edit": "Click a paragraph or line to edit it in place.",
                 "highlight": "Drag over the text to highlight, or click a line. Right-click a highlight to "
                              "remove it.",
                 "note": "Click where the note should go, then type your comment.",
                 "place": "Click on the page where your signature should go (Esc cancels).",
                 "tick": "Click a checkbox to tick it, and again to clear it. Clicking where there is no box "
                         "puts a tick there.",
                 "ocr": "Drag a box over the words to read with OCR (or click a line). Only that part is read; "
                        "then click the text to edit it."}
        if mode == "place" and self._place_kind == "picture":
            self.tool_hint.setText("Click where the picture goes · Esc cancels")
            hints["place"] = "Click on the page where the picture should go (Esc cancels)."
        self.statusBar().showMessage(hints[mode])
        self.canvas.update()

    # ---- document -------------------------------------------------------
    def _recent(self) -> list[str]:
        v = self.settings.value("recent", []) or []
        v = [v] if isinstance(v, str) else list(v)
        return [p for p in v if Path(p).is_file()][:RECENT_MAX]

    def _add_recent(self, path: str):
        paths = [str(Path(path))] + [p for p in self._recent() if Path(p) != Path(path)]
        self.settings.setValue("recent", paths[:RECENT_MAX])
        self.welcome.set_recent(paths[:RECENT_MAX])

    def _open_recent(self, path: str):
        self.open_file(path)

    def open_dialog(self):
        self._close_inline(save=True)
        start = str(Path(self._recent()[0]).parent) if self._recent() else ""
        paths, _ = QFileDialog.getOpenFileNames(self, "Open PDFs or pictures (Ctrl+click to pick several)", start,
                                                C.FILTER)
        for path in paths:
            self.open_file(path)

    def bring_files(self, paths: list[str]):
        """Files another copy of the app handed over (opened from the file manager): open them
        as tabs and come to the front."""
        for p in paths:
            if os.path.isfile(p):
                self.open_file(p)
        if self.isMinimized():
            self.setWindowState(self.windowState() & ~Qt.WindowMinimized)
        self.show()
        self.raise_()
        self.activateWindow()

    def toggle_full_screen(self):
        if self.isFullScreen():
            self.showMaximized()
        else:
            self.showFullScreen()

    def open_file(self, path: str):
        """Open `path` in a new tab (or switch to its tab if it is already open). A picture
        becomes a new, unsaved PDF with it as the page."""
        if I.is_picture(path):
            self.open_picture(path)
            return
        for i in range(self.tab_bar.count()):
            st = self._tabs.get(self.tab_bar.tabData(i), {})
            other = self.path if self.tab_bar.tabData(i) == self._tab_id else st.get("path")
            if other and Path(other).resolve() == Path(path).resolve():
                self.tab_bar.setCurrentIndex(i)
                return
        try:
            data = Path(path).read_bytes()
            doc = pymupdf.open(stream=data, filetype="pdf")  # in memory: no file lock on Windows
            protection = None
            if doc.needs_pass:
                protection = self._unlock(doc, Path(path).name)
                if protection is None:
                    return
        except Exception as exc:
            QMessageBox.critical(self, APP_NAME, f"Could not open the file:\n{exc}")
            return
        self._add_recent(path)
        self._new_tab(doc, path, protection=protection)

    def _unlock(self, doc: pymupdf.Document, name: str):
        """Ask for a protected PDF's password: (password, permissions), or None if not given."""
        prompt = f"“{name}” is protected. Password:"
        while True:
            pw, ok = QInputDialog.getText(self, "Password", prompt, QLineEdit.Password)
            if not ok:
                return None
            if pw and doc.authenticate(pw):
                return pw, doc.permissions
            prompt = f"That password is not right. Password for “{name}”:"

    def _new_tab(self, doc: pymupdf.Document, path: str | None, untitled: str = "", protection=None):
        """Show `doc` in a new tab. With no `path` it is a new, unsaved document; Save suggests `untitled`."""
        self._close_inline(save=True)
        self._stash()
        self.doc, self.path, self.page_no, self.untitled = doc, path, 0, untitled
        self.protection = protection
        self.undo_stack, self.redo_stack = [], []
        self.dirty = not path
        self.search_hits = []
        self._dismissed = set()
        self._doc_controls(True)
        # start at 100%, or narrower if the page wouldn't fit
        self.zoom = 1.0
        vw = self.scroll.viewport().width() - 64
        pw = doc[0].rect.width * SCREEN_DPI / 72
        if self.isVisible() and vw > 200 and pw > vw:
            self.zoom = max(vw / pw, 0.25)
        self._tab_id, self._next_tab = self._next_tab, self._next_tab + 1
        self.tab_bar.blockSignals(True)
        i = self.tab_bar.addTab(Path(path or untitled).name)
        self.tab_bar.setTabData(i, self._tab_id)
        self.tab_bar.setTabButton(i, QTabBar.RightSide, self._tab_close_button())
        self.tab_bar.setCurrentIndex(i)
        self.tab_bar.blockSignals(False)
        self._show_doc()
        self._update_title()

    def open_picture(self, path: str):
        try:
            doc = I.to_pdf([path], C.picture_page())
        except ValueError as exc:
            QMessageBox.warning(self, APP_NAME, str(exc))
            return
        self._new_tab(doc, None, str(Path(path).with_suffix(".pdf")))
        self.statusBar().showMessage(f"{Path(path).name} is now a PDF ({C.picture_page()}) — Save to keep it "
                                     "(Ctrl+S). To combine several pictures: File → Combine Files into PDF", 10000)

    def combine_pdfs(self, files: list[str] | None = None):
        """Combine Files into PDF…: several PDFs and pictures into a new document in its own tab. From the
        menu the open document goes in first; from the file manager's right-click, the files picked there."""
        self._close_inline(save=True)
        current = None
        if self.doc and not files:
            current = (self.doc, Path(self.path or self.untitled).name if self.path or self.untitled else "This document")
        start = str(Path(files[0]).parent) if files else str(Path(self.path).parent) if self.path else ""
        dlg = C.CombineDialog(self, start, current)
        if files:
            dlg.add_files(files)
        if dlg.exec() != QDialog.Accepted or dlg.result is None:
            return
        first = dlg.first_path() or self.path
        self._new_tab(dlg.result, None, str(Path(first).with_name("Combined.pdf")) if first else "Combined.pdf")
        self.statusBar().showMessage(f"Combined {dlg.result.page_count} page(s) — Save to keep it (Ctrl+S)", 8000)

    # ---- tabs -----------------------------------------------------------
    def _stash(self):
        """Keep the shown document's state (and its page pictures) while another tab is shown."""
        if self._tab_id is None or not self.doc:
            return
        st = {k: getattr(self, k) for k in DOC_STATE}
        st["scroll"] = (self.scroll.horizontalScrollBar().value(), self.scroll.verticalScrollBar().value())
        st["thumbs"] = [self.thumbs.item(i).icon() for i in range(self.thumbs.count())]
        st["thumb_queue"] = list(self._thumb_queue)
        self._tabs[self._tab_id] = st

    def _show_doc(self, st: dict | None = None):
        """Show the document now in self.doc (with what `st` remembered of it)."""
        self.canvas.selected = None
        self.page_spin.blockSignals(True)
        self.page_spin.setMaximum(self.doc.page_count)
        self.page_spin.blockSignals(False)
        self.page_total.setText(f" / {self.doc.page_count} ")
        self._rebuild_thumbs()
        if st and len(st["thumbs"]) == self.thumbs.count():
            for i, ic in enumerate(st["thumbs"]):
                self.thumbs.item(i).setIcon(ic)
            self._thumb_queue = st["thumb_queue"]
        self.find_bar.reset()
        self._find_query, self.find_pos = "", -1
        self.render()
        self._refresh_undo_actions()
        if st:
            x, y = st["scroll"]
            QTimer.singleShot(0, lambda: (self.scroll.horizontalScrollBar().setValue(x),
                                          self.scroll.verticalScrollBar().setValue(y)))

    def _tab_changed(self, i: int):
        tid = self.tab_bar.tabData(i) if i >= 0 else None
        if tid is None or tid == self._tab_id:
            return
        self._close_inline(save=True)
        self._stash()
        st = self._tabs.pop(tid)
        for k in DOC_STATE:
            setattr(self, k, st[k])
        self._tab_id = tid
        self._show_doc(st)
        if self._organizing():
            self.organizer.rebuild()

    def _tab_close_button(self) -> QToolButton:
        b = QToolButton(autoRaise=True, objectName="tabClose")
        b.setToolTip("Close")
        b.setIcon(T.icon("close", self.theme))
        b.setIconSize(QSize(12, 12))
        b.setCursor(Qt.PointingHandCursor)
        b.clicked.connect(lambda: self.close_tab(next(
            i for i in range(self.tab_bar.count()) if self.tab_bar.tabButton(i, QTabBar.RightSide) is b)))
        return b

    def _step_tab(self, step: int):
        n = self.tab_bar.count()
        if n > 1:
            self.tab_bar.setCurrentIndex((self.tab_bar.currentIndex() + step) % n)

    def close_tab(self, i: int) -> bool:
        """Close a document (asking to save it first if it changed)."""
        if i < 0:
            return True
        self.tab_bar.setCurrentIndex(i)
        self._close_inline(save=True)
        if not self._confirm_discard():
            return False
        self.tab_bar.blockSignals(True)
        self.tab_bar.removeTab(i)
        self.tab_bar.blockSignals(False)
        self._tab_id, self.doc = None, None
        if self.tab_bar.count():
            self._tab_changed(self.tab_bar.currentIndex())
        else:
            self.path, self.dirty, self.undo_stack, self.redo_stack = None, False, [], []
            self.thumbs.clear()
            self._thumb_queue = []
            self.banner.hide()
            self._doc_controls(False)
            self._refresh_undo_actions()
            self._update_title()
        return True

    def render(self):
        """Show the current page: its picture and, once read, its text (see helpers.py)."""
        if not self.doc:
            return
        self._close_inline(save=True)
        dpr = self.devicePixelRatioF()
        scale = self.zoom * SCREEN_DPI / 72
        zoom = round(scale * dpr, 5)
        t, n = HP.token(self.doc), self.page_no
        if (t, n, zoom) not in self._pics or (t, n) not in self._infos:
            self._read_page(t, n, zoom, need_info=(t, n) not in self._infos)
        img, info = self._pics.get((t, n, zoom)), self._infos.get((t, n))
        if img is None or info is None:
            self._show_placeholder(n, scale, dpr)
            return
        self._show_page(img, info, scale, dpr)

    def _read_page(self, t: int, n: int, zoom: float, need_info: bool):
        """Have page n read: by the helper (waiting a moment for it), or here if there's none."""
        rid = HP.helper("page").request(self.doc, "page", n, zoom, analyse=need_info)
        if rid is None:  # no helper: read it here, as before
            page = self.doc[n]
            self._keep(t, n, zoom, PW.picture(page, zoom), PW.analyse(page) if need_info else None)
            return
        self._page_rid = rid
        msg = HP.helper("page").wait(rid, PAGE_WAIT)
        if msg is not None:
            self._use_reply(msg)

    def _keep(self, t: int, n: int, zoom: float, picture, info):
        w, h, stride, data = picture
        self._pics[(t, n, zoom)] = QImage(data, w, h, stride, QImage.Format_RGB888).copy()
        while len(self._pics) > 6:  # pictures are big: only the last few
            self._pics.popitem(last=False)
        if info is not None:
            self._infos[(t, n)] = info
            while len(self._infos) > 60:
                self._infos.popitem(last=False)

    def _use_reply(self, msg: dict) -> bool:
        """Keep a helper's answer about a page; True if it was for the page being read now."""
        current = msg.get("rid") == self._page_rid
        if "picture" in msg:
            self._keep(msg["key"], msg["n"], msg["zoom"], msg["picture"], msg.get("analysis"))
        elif "error" in msg and current and self.doc:  # the helper couldn't: read it here
            dpr = self.devicePixelRatioF()
            zoom = round(self.zoom * SCREEN_DPI / 72 * dpr, 5)
            page = self.doc[self.page_no]
            self._keep(HP.token(self.doc), self.page_no, zoom, PW.picture(page, zoom), PW.analyse(page))
        if current:
            self._page_rid = None
        return current

    def _page_reply(self, msg: dict):
        """An answer from the page helper that `wait` didn't take: the page is ready now."""
        if msg.get("stopped"):  # the helper stopped: read the page here
            self._page_rid = None
            if self.doc and self.canvas.loading:
                self.render()
            return
        if msg.get("rid") is None or msg.get("rid") != self._page_rid:
            return  # another window's (or an older) request: leave it for whoever asked
        msg = HP.helper("page").take(msg.get("rid"))
        if msg is None or not self._use_reply(msg):
            return
        if self.doc and self.canvas.loading:
            self.render()

    def _show_placeholder(self, n: int, scale: float, dpr: float):
        """While the helper reads a heavy page: its picture as far as known (the page shown
        before at another zoom, or its thumbnail), with "Reading the page…"."""
        r = self.doc[n].rect
        size = QSize(max(int(r.width * scale * dpr), 1), max(int(r.height * scale * dpr), 1))
        if self.canvas.selected is not None and self._select_key is None:
            self._select_key = self._key(self.canvas.selected)  # find it again once read
        src = self.canvas.pixmap if self.canvas.pixmap and getattr(self, "_shown_page", None) == (self.doc, n) \
            else None
        if src is None and n < self.thumbs.count():
            src = self.thumbs.item(n).icon().pixmap(QSize(THUMB_W * 2, int(THUMB_W * 2 * r.height / r.width)))
        if src is None or src.isNull():
            pm = QPixmap(size)
            pm.fill(QColor("white"))
        else:
            pm = src.scaled(size, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
        pm.setDevicePixelRatio(dpr)
        self.canvas.set_page(pm, scale, [], [], [], [], [])
        self.canvas.loading = True
        self._shown_page = (self.doc, n)
        self._after_show(None)
        self.statusBar().showMessage(f"Reading page {n + 1}…", 3000)

    def _show_page(self, img: QImage, info: tuple, scale: float, dpr: float):
        lines, paras, pics, annots, fields = info
        qpix = QPixmap.fromImage(img)
        qpix.setDevicePixelRatio(dpr)
        key = self._select_key or (self._key(self.canvas.selected) if self.canvas.selected else None)
        self._select_key = None
        self.canvas.highlights = [r for n, r in self.search_hits if n == self.page_no]
        self.canvas.loading = False
        self.canvas.set_page(qpix, scale, lines, paras, pics, annots, fields)
        self._shown_page = (self.doc, self.page_no)
        if self._find_scroll:
            QTimer.singleShot(0, self._scroll_to_hit)  # (once the page is laid out)
        if key and self.canvas.mode == "select":
            self.canvas.selected = next((p for p in self.canvas.paras + self.canvas.pics
                                         if self._key(p)[0] == key[0] and abs(self._key(p)[1] - key[1]) < 2
                                         and abs(self._key(p)[2] - key[2]) < 1.5), None)
        self._after_show(self.doc[self.page_no])

    def _after_show(self, page: pymupdf.Page | None):
        self._selection_changed(self.canvas.selected)
        self.page_spin.blockSignals(True)
        self.page_spin.setValue(self.page_no + 1)
        self.page_spin.blockSignals(False)
        self.prev_btn.setEnabled(self.page_no > 0)
        self.next_btn.setEnabled(self.page_no < self.doc.page_count - 1)
        self.zoom_label.setText(f"{round(self.zoom * 100)}%")
        if self.thumbs.currentRow() != self.page_no:
            self.thumbs.blockSignals(True)
            self.thumbs.setCurrentRow(self.page_no)
            self.thumbs.blockSignals(False)
        if page is not None:
            self._update_banner(page)
        else:
            self.banner.hide()
        self._update_title()

    def goto(self, n: int, at_end: bool = False):
        """Show page n, from its top (or its bottom, when scrolling back up into it)."""
        if self.doc and 0 <= n < self.doc.page_count and n != self.page_no:
            self.page_no = n
            self.canvas.selected = None
            self.render()
            bar = self.scroll.verticalScrollBar()
            bar.setValue(0)
            if at_end:  # the scroll range is known once the new page is laid out
                self.scroll.widget().adjustSize()
                QApplication.processEvents()
                bar.setValue(bar.maximum())

    def set_zoom(self, z: float):
        self.zoom = min(max(z, 0.25), 6.0)
        self.render()

    def fit_width(self):
        if self.doc:
            pw = self.doc[self.page_no].rect.width * SCREEN_DPI / 72
            self.set_zoom((self.scroll.viewport().width() - 64) / pw)

    def _fit_toolbar(self):
        """Labels off when the toolbar can't show every button with them (a
        narrow window, or Windows display scaling at 125% or more), so no button
        ends up hidden behind the toolbar's overflow arrow; back on when they fit."""
        tb = self.main_bar
        if not self._compact:
            if tb.sizeHint().width() > tb.width():
                self._labels_width = tb.sizeHint().width()
                self._compact = True
                for b in self._labeled:
                    b.setToolButtonStyle(Qt.ToolButtonIconOnly)
        elif tb.width() >= getattr(self, "_labels_width", 0):
            self._compact = False
            for b in self._labeled:
                b.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)

    def eventFilter(self, obj, e):
        if obj is getattr(self, "main_bar", None) and e.type() == QEvent.Resize:
            QTimer.singleShot(0, self._fit_toolbar)
        if obj is getattr(self, "_find_area", None) and e.type() == QEvent.Resize and self.find_bar.isVisible():
            self.find_bar.place()
        if obj is self.scroll.viewport() and e.type() == QEvent.Wheel:
            if e.modifiers() & Qt.ControlModifier:
                self.set_zoom(self.zoom * (1.1 if e.angleDelta().y() > 0 else 1 / 1.1))
                return True
            if self._wheel_flip(e.angleDelta().y()):
                return True
        return super().eventFilter(obj, e)

    def _wheel_flip(self, dy: int) -> bool:
        """Scrolling on past the bottom of a page turns to the next one (and past the
        top, back to the previous one). Returns True if the wheel event was used."""
        bar = self.scroll.verticalScrollBar()
        if not self.doc or not dy:
            return False
        down = dy < 0
        at_edge = bar.value() >= bar.maximum() if down else bar.value() <= bar.minimum()
        more = self.page_no < self.doc.page_count - 1 if down else self.page_no > 0
        if not (at_edge and more):
            self._wheel_push = 0
            return False
        if self._wheel_push * dy < 0:  # changed direction
            self._wheel_push = 0
        self._wheel_push += dy
        if abs(self._wheel_push) >= WHEEL_FLIP:
            self._wheel_push = 0
            self.goto(self.page_no + (1 if down else -1), at_end=not down)
        return True

    # ---- thumbnails -----------------------------------------------------
    def _rebuild_thumbs(self):
        self.thumbs.blockSignals(True)
        self.thumbs.clear()
        blank: dict[tuple[int, int], QIcon] = {}
        for i in range(self.doc.page_count):
            it = QListWidgetItem()
            it.setData(Qt.UserRole, i)  # the page it shows, to read a new order after a drag
            r = self.doc[i].rect
            size = (THUMB_W, max(int(THUMB_W * r.height / r.width), 1))
            it.setSizeHint(QSize(THUMB_W + 24, size[1] + 34))
            if size not in blank:  # a white page until its picture is ready, so the list doesn't jump
                pm = QPixmap(*size)
                pm.fill(QColor("white"))
                blank[size] = QIcon(pm)
            it.setIcon(blank[size])
            self.thumbs.addItem(it)
        self.thumbs.setCurrentRow(self.page_no)
        self.thumbs.blockSignals(False)
        self._thumb_queue = list(range(self.doc.page_count))
        self._thumb_timer.start()

    def _refresh_thumb(self, n: int):
        if self._organizing():
            if self.organizer.grid.count() != self.doc.page_count:
                self.organizer.rebuild()
            else:
                self.organizer.refresh(n)
        if n not in self._thumb_queue:
            self._thumb_queue.insert(0, n)
        self._thumb_timer.start()

    def _render_thumbs(self):
        if not self.doc or not self._thumb_queue:
            self._thumb_timer.stop()
            return
        if self._thumb_rid is not None:  # one at a time: the helper is drawing one
            if self._thumb_rid[2] is self.doc:
                return
            self._thumb_rid = None  # for a document no longer shown
        # one page per tick, ones in view first, so the window stays responsive
        view = self.thumbs.viewport().rect()
        n = next((n for n in self._thumb_queue if n < self.thumbs.count()
                  and self.thumbs.visualItemRect(self.thumbs.item(n)).intersects(view)), self._thumb_queue[0])
        if not (n < self.doc.page_count and n < self.thumbs.count()):
            self._thumb_queue.remove(n)
            return
        dpr = self.devicePixelRatioF()
        z = THUMB_W * dpr / self.doc[n].rect.width
        rid = HP.helper("thumbs").request(self.doc, "thumb", n, z)
        if rid is not None:  # drawn by the helper: wait for it (see _thumb_reply)
            self._thumb_rid = (rid, n, self.doc, dpr)
            self._thumb_timer.stop()
            return
        self._thumb_queue.remove(n)
        self._set_thumb(n, PW.picture(self.doc[n], z), dpr)

    def _set_thumb(self, n: int, picture, dpr: float):
        w, h, stride, data = picture
        pm = QPixmap.fromImage(QImage(data, w, h, stride, QImage.Format_RGB888).copy())
        pm.setDevicePixelRatio(dpr)
        ic = QIcon(pm)
        ic.addPixmap(pm, QIcon.Selected)  # no selection tint over the page picture
        self.thumbs.item(n).setIcon(ic)

    def _thumb_reply(self, msg: dict):
        if msg.get("stopped"):  # the helper stopped: finish here what it was asked
            for job in list(self._thumb_jobs.values()):
                job({})
            self._thumb_jobs.clear()
            if self._thumb_rid:
                self._thumb_rid = None
                self._thumb_timer.start()
            return
        rid = msg.get("rid")
        job = self._thumb_jobs.pop(rid, None)
        if job is not None:  # the organizer's
            msg = HP.helper("thumbs").take(rid)
            if msg is not None:
                job(msg)
            return
        if not self._thumb_rid or self._thumb_rid[0] != rid:
            return
        msg = HP.helper("thumbs").take(rid)
        _, n, doc, dpr = self._thumb_rid
        self._thumb_rid = None
        if msg is not None and doc is self.doc and n in self._thumb_queue:
            self._thumb_queue.remove(n)
            if n < self.thumbs.count():
                picture = msg.get("picture") or PW.picture(doc[n], THUMB_W * dpr / doc[n].rect.width)
                self._set_thumb(n, picture, dpr)
        if self._thumb_queue:
            self._thumb_timer.start()

    # ---- banner -----------------------------------------------------------
    def _update_banner(self, page: pymupdf.Page | None = None):
        page = page or self.doc[self.page_no]
        t = self.theme
        if "form" not in self._dismissed and any(f.kind != "button" for f in self.canvas.fields):
            self.banner.show_message("form", "This page has a form. Click a field to fill it in - Khmer is "
                                     "shaped correctly in the saved PDF.", None, None, False, t)
        elif "scan" not in self._dismissed and not any(ln.ocr for ln in self.canvas.lines) and ocr.is_scanned(page):
            self.banner.show_message("scan", "This page is a scanned image. Recognize its text to search, copy "
                                     "and edit it.", "Recognize Text", self.ocr_page, False, t)
        elif "limon" not in self._dismissed and any(ln.legacy for ln in self.canvas.lines):
            self.banner.show_message("limon", "This page uses a legacy Khmer font (Limon, ABC…). Its text is shown as "
                                     "Unicode when you edit it; convert it so it can be searched and copied.",
                                     "Convert to Unicode", self.convert_limon, False, t)
        elif "check" not in self._dismissed and any(p.needs_check for p in self.canvas.paras):
            self.banner.show_message("check", "Text with an orange outline was read by OCR or rebuilt without "
                                     "its font. Check it before you rely on it.", None, None, True, t)
        else:
            self.banner.hide()

    def _dismiss_banner(self):
        self._dismissed.add(self.banner.kind)
        self.banner.hide()

    # ---- editing --------------------------------------------------------
    def _snapshot(self):
        HP.changed(self.doc)  # about to change: the helpers need the new version
        self.undo_stack.append((self.doc.tobytes(), self.page_no))
        del self.undo_stack[:-UNDO_LIMIT]
        self.redo_stack.clear()

    def _changed(self, pages: list[int] | None = None):
        HP.changed(self.doc)
        self.dirty = True
        self.search_hits = []
        self.render()
        for n in pages if pages is not None else [self.page_no]:
            self._refresh_thumb(n)
        self._refresh_undo_actions()

    @staticmethod
    def _key(item) -> tuple[str, float, float]:
        """Finds the same paragraph or picture again after the page is redrawn."""
        if isinstance(item, Picture):
            return "pic", item.rect.x0, item.rect.y0
        if isinstance(item, Annot):
            return "annot", item.rect.x0, item.rect.y0
        return "text", item.x, item.first.baseline

    def _find_font(self, pdf_font: str, khmer: bool = False) -> str | None:
        """Fonts.find, adding a newly found font to the toolbar's list."""
        name = self.fonts.find(pdf_font, khmer)
        while self.fonts.added:
            self.font_box.blockSignals(True)
            self.font_box.insertItem(self.font_box.count() - 1, self.fonts.added.pop(0))
            self.font_box.blockSignals(False)
        return name

    def _font_for(self, pdf_font: str, text: str = "", runs=()) -> str:
        return self._base_font(pdf_font, text, runs) or self._stand_in(pdf_font, text)

    def _draws_khmer(self, name: str) -> bool:
        """Has the font Khmer letters?"""
        cache = self.__dict__.setdefault("_khmer_fonts", {})
        if name not in cache:
            try:
                cache[name] = bool(load_font(self.fonts.paths[name]).hb_font.get_nominal_glyph(0x1780))
            except Exception:
                cache[name] = False
        return cache[name]

    def _base_font(self, pdf_font: str, text: str = "", runs=()) -> str | None:
        """The font to edit text in: the PDF's own font (the font of its first piece, else of another
        piece: a list's bullet in Symbol comes first). Khmer comes first: Khmer text is edited in a font
        that has Khmer letters, the text's own Khmer font if any piece has one, else none (then the
        default Khmer font). An installed font without Khmer letters is never used for Khmer text."""
        khmer = _has_khmer(text)
        names = list(dict.fromkeys([pdf_font] + [st.font for _, st in (runs or ()) if st.font]))
        found = [n for n in (self._find_font(f, khmer) for f in names if f) if n]
        if khmer:
            return next((n for n in found if self._draws_khmer(n)), None) or (found[0] if found else None)
        return found[0] if found else None

    def _piece_font(self, pdf_font: str | None, text: str, base: str) -> str:
        """The font for one piece (run) of edited text: its own, unless that can't draw its Khmer."""
        khmer = _has_khmer(text)
        name = self._find_font(pdf_font, khmer) if pdf_font else None
        if not name or (khmer and not self._draws_khmer(name) and self._draws_khmer(base)):
            return base
        return name

    def _stand_in(self, pdf_font: str, text: str = "") -> str:
        """The font for text whose own font isn't on this computer: for English text the closest
        installed English font (serif, sans serif or monospaced, like the PDF's), else the default."""
        if not text.strip() or _has_khmer(text):
            return self.default_font
        page = self.doc[self.page_no] if self.doc else None
        kind = FI.kind(pdf_font, self.doc, page)
        return next((f for f in FI.FALLBACKS[kind] if f in self.fonts.latin), None) or self.default_font

    @staticmethod
    def _whole_style(runs: list, text: str, pdf_font: str, font: str) -> list:
        """A line or paragraph all in one style has no runs: its bold or italic is only in the PDF font's
        name ('Arial-BoldMT', 'Quicksand-Bold'). Edited in the family's regular font, it is bold or italic
        text in that font (drawn with the family's bold file), not plain."""
        from .styles import is_bold_name, is_italic_name
        if runs or not text:
            return runs
        bold = is_bold_name(pdf_font) and not is_bold_name(font)
        italic = is_italic_name(pdf_font) and not is_italic_name(font)
        return [(text, Style(bold=bold, italic=italic))] if bold or italic else runs

    def _missing_font_message(self, pdf_font: str, used: str) -> str:
        """What the status bar says when the PDF's own font isn't on this computer."""
        name = pdf_font.split("+", 1)[1] if pdf_font[6:7] == "+" else pdf_font  # without 'ABCDEF+'
        if used == self.default_font:
            return f"The PDF's font “{name}” isn't available; using {used}. Pick another font in the toolbar if you like."
        return (f"The PDF's font “{name}” isn't installed on this computer, so the text is in {used}, the closest "
                f"installed font. Install “{name}” to keep the PDF's own font.")

    def _selection_changed(self, para):
        self.delete_act.setEnabled(para is not None and self.canvas.mode == "select")
        self.replace_img_act.setEnabled(isinstance(para, Picture) and self.canvas.mode == "select")
        if isinstance(para, Picture):
            r = para.rect
            self.statusBar().showMessage(f"Picture selected · {r.width:.0f} × {r.height:.0f} pt · drag to move, "
                                         "handles resize, double-click to replace")
        elif isinstance(para, Annot):
            self.statusBar().showMessage("Note selected · drag to move, double-click to edit, Delete removes"
                                         if para.movable else "Highlight selected · Delete removes it")
        elif para is not None:
            if para.garbled:
                self.statusBar().showMessage("This text can't be read from the PDF, so it can't be moved. "
                                             "You can delete it, or edit it and type its text.")
            else:
                n = len(para.lines)
                self.statusBar().showMessage(f"{n} line{'s' if n > 1 else ''} selected · {para.first.font} "
                                             f"{para.first.size:g} pt")

    def _rewrite(self, para: Paragraph, text: str, font: str | None = None, **kw) -> bool:
        """Rewrite a paragraph (edited, moved or resized) as one undo step."""
        if para.garbled:
            QMessageBox.information(self, APP_NAME, "This text can't be read from the PDF, so it can't be moved "
                                                    "or resized. Edit it and type its text first.")
            return False
        name = font or self._font_for(para.first.font, text, para.runs)
        self._snapshot()
        try:
            write_paragraph(self.doc[self.page_no], para, text, font=load_font(self.fonts.paths[name]), **kw)
        except Exception as exc:
            self._restore(self.undo_stack.pop())
            QMessageBox.critical(self, APP_NAME, f"Could not change the text:\n{exc}")
            return False
        first, scale = para.first, kw.get("scale", 1.0)
        self._select_key = ("text", para.x + kw.get("dx", 0.0), first.baseline + kw.get("dy", 0.0))
        self._changed()
        if not self._find_font(first.font, _has_khmer(text)) and not first.xref:
            self.statusBar().showMessage(self._missing_font_message(first.font, name))
        elif scale != 1.0:
            self.statusBar().showMessage(f"Text size: {first.size * scale:.1f} pt")
        return True

    def _picture_op(self, op, pic: Picture, *args, rect: pymupdf.Rect | None = None, done: str = "") -> bool:
        """Move/resize/replace/delete a picture as one undo step."""
        self._snapshot()
        try:
            ok = op(self.doc[self.page_no], pic, *args)
        except Exception as exc:
            self._restore(self.undo_stack.pop())
            QMessageBox.critical(self, APP_NAME, f"Could not change the picture:\n{exc}")
            return False
        if not ok:
            self.undo_stack.pop()
            QMessageBox.information(self, APP_NAME, "This picture is drawn in a way KhmerPDF can't change yet.")
            return False
        self._select_key = self._key(Picture(pic.xref, rect, "", 0, 0)) if rect is not None else None
        self._changed()
        if done:
            self.statusBar().showMessage(done, 4000)
        return True

    def _annot_op(self, op, item: Annot, *args, done: str = "", key=None) -> bool:
        self._snapshot()
        try:
            op(self.doc[self.page_no], item, *args)
        except ValueError as exc:
            self.undo_stack.pop()
            QMessageBox.information(self, APP_NAME, str(exc))
            return False
        except Exception as exc:
            self._restore(self.undo_stack.pop())
            self.render()
            QMessageBox.critical(self, APP_NAME, f"Could not change the annotation:\n{exc}")
            return False
        self._select_key = key
        self._changed()
        if done:
            self.statusBar().showMessage(done, 4000)
        return True

    def move_item(self, item, dx: float, dy: float):
        if isinstance(item, Annot):
            r = item.rect + (dx, dy, dx, dy)
            self._annot_op(AN.move_annot, item, r, key=("annot", r.x0, r.y0))
            return
        if isinstance(item, Picture):
            r = item.rect
            new = pymupdf.Rect(r.x0 + dx, r.y0 + dy, r.x1 + dx, r.y1 + dy)
            self._picture_op(move_picture, item, new, rect=new)
        else:
            self._rewrite(item, item.text, dx=dx, dy=dy)

    def resize_item(self, item, r: pymupdf.Rect, corner: bool):
        if isinstance(item, Annot):
            return
        if isinstance(item, Picture):
            self._picture_op(move_picture, item, r, rect=r, done=f"Picture: {r.width:.0f} × {r.height:.0f} pt")
        else:
            self.resize_paragraph(item, r, corner)

    def replace_image(self, pic: Picture | None = None):
        pic = pic if isinstance(pic, Picture) else self.canvas.selected
        if not isinstance(pic, Picture):
            return
        start = str(Path(self.path).parent) if self.path else ""
        path, _ = QFileDialog.getOpenFileName(self, "Replace picture", start, IMAGE_FILES)
        if not path:
            return
        try:
            data = Path(path).read_bytes()
            pymupdf.open(stream=data, filetype=Path(path).suffix[1:].lower())  # can it be read at all?
        except Exception as exc:
            QMessageBox.warning(self, APP_NAME, f"Could not read the picture:\n{exc}")
            return
        self._picture_op(replace_picture, pic, data, rect=pic.rect, done="Picture replaced (Ctrl+Z to undo)")

    def resize_paragraph(self, para: Paragraph, r: pymupdf.Rect, corner: bool):
        old = block_rect(para)
        if corner:
            k = r.width / old.width
            nx = r.x0 + (para.x - old.x0) * k
            nb = r.y0 + (para.first.baseline - old.y0) * k
            self._rewrite(para, para.text, dx=nx - para.x, dy=nb - para.first.baseline, scale=k)
        else:
            self._rewrite(para, para.text, dx=r.x0 - old.x0, width=max(para.width + r.width - old.width, 20))

    def delete_selection(self):
        para = self.canvas.selected
        if not para or self.canvas.mode != "select":
            return
        if isinstance(para, Picture):
            self.canvas.selected = None
            self._picture_op(delete_picture, para, done="Picture deleted (Ctrl+Z to undo)")
            return
        if isinstance(para, Annot):
            self.canvas.selected = None
            self._annot_op(AN.delete_annot, para, done="Deleted (Ctrl+Z to undo)")
            return
        self._snapshot()
        try:
            delete_paragraph(self.doc[self.page_no], para)
        except Exception as exc:
            self._restore(self.undo_stack.pop())
            QMessageBox.critical(self, APP_NAME, f"Could not delete the text:\n{exc}")
            return
        self.canvas.selected = None
        self._changed()
        self.statusBar().showMessage("Text deleted (Ctrl+Z to undo)", 4000)

    def _edit_from_select(self, para):
        if isinstance(para, Picture):
            self.replace_image(para)
            return
        if isinstance(para, Annot):
            self.edit_note(para)
            return
        self.set_mode("edit")
        para = next((p for p in self.canvas.paras if self._key(p) == self._key(para)), para)
        self.edit_paragraph(para)

    # ---- annotations, signatures and forms ------------------------------------
    def add_highlight(self, rect: pymupdf.Rect):
        if not self.doc:
            return
        self._snapshot()
        AN.add_highlight(self.doc[self.page_no], rect)
        self._changed()

    def _author(self) -> str:
        import getpass
        try:
            return getpass.getuser()
        except Exception:
            return ""

    def _point_clicked(self, pt: pymupdf.Point):
        if self.canvas.mode == "note":
            text, ok = QInputDialog.getMultiLineText(self, "Note", "Comment:")
            if ok and text.strip():
                self._snapshot()
                AN.add_note(self.doc[self.page_no], pt, text.strip(), self._author())
                self._changed()
        elif self.canvas.mode == "place" and self._signature:
            png, self._signature = self._signature, None
            self._snapshot()
            picture = self._place_kind == "picture"
            try:
                r = (M.place_picture if picture else AN.place_signature)(self.doc[self.page_no], png, pt)
            except Exception as exc:
                self._restore(self.undo_stack.pop())
                QMessageBox.warning(self, APP_NAME, f"Could not place the picture:\n{exc}")
                return
            self.set_mode("select")
            self._select_key = ("pic", r.x0, r.y0)
            self._changed()
            self.statusBar().showMessage(f"{'Picture' if picture else 'Signature'} placed: drag it to move, "
                                         "corners resize, Delete removes", 6000)
        elif self.canvas.mode == "tick":
            self._snapshot()
            c = self.cur_color
            what, _ = M.toggle_tick(self.doc[self.page_no], pt, (c.redF(), c.greenF(), c.blueF()))
            self._changed()
            self.statusBar().showMessage({"ticked": "Ticked (click again to clear it)",
                                          "cleared": "Tick cleared",
                                          "placed": "No checkbox there: placed a tick (Ctrl+Z to undo)"}[what],
                                         4000)

    def insert_picture(self):
        if not self.doc:
            return
        self._close_inline(save=True)
        start = str(Path(self.path).parent) if self.path else ""
        path, _ = QFileDialog.getOpenFileName(self, "Insert picture", start, IMAGE_FILES)
        if not path:
            return
        try:
            data = Path(path).read_bytes()
            pymupdf.Pixmap(data)  # can it be read at all?
        except Exception as exc:
            QMessageBox.warning(self, APP_NAME, f"Could not read the picture:\n{exc}")
            return
        self._signature, self._place_kind = data, "picture"
        self.set_mode("place")

    def edit_note(self, item: Annot):
        if not item.movable:
            return
        text, ok = QInputDialog.getMultiLineText(self, "Note", "Comment:", item.text)
        if ok:
            self._annot_op(AN.edit_note, item, text, key=self._key(item))

    def sign(self):
        if not self.doc:
            return
        self._close_inline(save=True)
        dlg = SignatureDialog(self)
        if dlg.exec() != QDialog.Accepted or not dlg.result_png:
            return
        self._signature, self._place_kind = dlg.result_png, "signature"
        self.set_mode("place")

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape and self._organizing():
            self.organize(False)
            return
        if e.key() == Qt.Key_Escape and self.canvas.mode == "place":
            self.set_mode("view")
            return
        super().keyPressEvent(e)

    def fill_field(self, f: F.Field):
        if f.readonly:
            self.statusBar().showMessage(f"“{f.name}” is read-only.", 4000)
            return
        page_op = None
        if f.kind in ("checkbox", "radio"):
            page_op = lambda page: F.toggle(page, f)
        elif f.kind == "choice":
            if not f.options:
                return
            menu = QMenu(self)
            for opt in f.options:
                a = menu.addAction(opt)
                a.setCheckable(True)
                a.setChecked(opt == f.value)
            r = self.canvas._to_screen(f.rect)
            chosen = self._popup(menu, self.canvas.mapToGlobal(r.bottomLeft().toPoint()))
            if not chosen:
                return
            font = load_font(self.fonts.paths[self.cur_font])
            page_op = lambda page: F.choose(page, f, chosen.text(), font)
        elif f.kind == "signature":
            self.sign()
            return
        elif f.kind == "text":
            size = f.size or min(max((f.rect.height - 4) / 1.9, 6.0), 14.0)
            self._open_inline("field", f, f.rect, f.value, self.cur_font, size, self.cur_color, wrap=f.multiline)
            self.statusBar().showMessage(f"Filling in “{f.name}”: Enter = save, Esc = cancel.")
            return
        if page_op:
            self._snapshot()
            page_op(self.doc[self.page_no])
            self._changed()

    def _context_menu(self, at, pt: pymupdf.Point):
        """Right-click: what can be done with the things under the mouse."""
        if not self.doc:
            return
        c = self.canvas
        menu = QMenu(self)
        for a in c.annots:
            if pt in a.rect:
                if a.movable:
                    menu.addAction("Edit Note…", lambda a=a: self.edit_note(a))
                menu.addAction("Delete Note" if a.movable else "Remove Highlight",
                               lambda a=a: self._annot_op(AN.delete_annot, a, done="Removed (Ctrl+Z to undo)"))
        para = next((p for p in c.paras if pt in block_rect(p)), None)
        if para:
            menu.addAction("Edit Text", lambda: (self.set_mode("edit"), self.edit_paragraph(
                next((p for p in self.canvas.paras if self._key(p) == self._key(para)), para))))
            menu.addAction("Highlight", lambda: self.add_highlight(block_rect(para)))
        pic = next((p for p in reversed(c.pics) if pt in p.rect), None)
        if pic:
            menu.addAction("Replace Image…", lambda: self.replace_image(pic))
            menu.addAction("Delete Image", lambda: self._picture_op(delete_picture, pic, done="Picture deleted"))
        if not menu.isEmpty():
            menu.addSeparator()
        menu.addAction("Add Note Here…", lambda: (self.set_mode("note"), self._point_clicked(pt)))
        menu.addAction("Add Text Here", lambda: (self.set_mode("add"), self.add_text_at(
            pymupdf.Rect(pt.x, pt.y, pt.x + 300, pt.y + 60))))
        menu.addAction("Recognize Area…", lambda: self.set_mode("ocr"))
        menu.addSeparator()
        for a in self.page_acts:
            if a is None:
                break
            menu.addAction(a)
        self._popup(menu, at)

    def _popup(self, menu: QMenu, at) -> QAction | None:
        """Show a popup menu; returns the chosen action (tests replace this)."""
        return menu.exec(at)

    # ---- in-place editing -------------------------------------------------
    def add_text_at(self, rect: pymupdf.Rect):
        if self.doc:
            self._open_inline("add", None, rect, "", self.cur_font, self.cur_size, self.cur_color, wrap=True)

    def _edit_message(self, item, font: str | None):
        if getattr(item, "garbled", False):
            msg = ("This line's text can't be read from the PDF (its text layer is broken and no matching font "
                   "was found). Type the replacement text.")
        elif any(ln.ocr for ln in getattr(item, "lines", [item])):
            msg = "⚠ This text was read by OCR and may contain mistakes. Please check it before saving."
        elif any(ln.approx for ln in getattr(item, "lines", [item])):
            msg = ("⚠ This PDF's font isn't available, so the text was rebuilt with Khmer spelling rules and may "
                   "contain mistakes. Please check it before saving.")
        elif any(ln.legacy for ln in getattr(item, "lines", [item])):
            msg = "Converted from a legacy Khmer font (Limon, ABC…) to Unicode. Enter = save, Esc = cancel."
        elif any(ln.recovered for ln in getattr(item, "lines", [item])):
            msg = f"Text recovered from the glyphs ({font}). Enter = save, Shift+Enter = new line, Esc = cancel."
        else:
            msg = "Enter = save, Shift+Enter = new line, Esc = cancel."
        self.statusBar().showMessage(msg)

    def edit_paragraph(self, para: Paragraph):
        if len(para.lines) == 1:
            self.edit_line(para.first)
            return
        own = self._find_font(para.first.font, _has_khmer(para.text))
        font = self._base_font(para.first.font, para.text, para.runs)
        self._edit_message(para, font)
        if not font:
            font = self._stand_in(para.first.font, para.text)
            if not own and not para.needs_check:
                self.statusBar().showMessage(self._missing_font_message(para.first.font, font))
        self._open_inline("para", para, block_rect(para), para.text, font, para.first.size,
                          QColor.fromRgbF(*para.first.color), wrap=True,
                          runs=self._whole_style(para.runs, para.text, para.first.font, font))

    def edit_line(self, line: TextLine):
        text = "" if line.garbled else line.text
        own = self._find_font(line.font, _has_khmer(text))
        font = self._base_font(line.font, text, [] if line.garbled else line.runs)
        self._edit_message(line, font or line.font)
        if not font:
            font = self._stand_in(line.font, text)
            if line.font and not own and not (line.needs_check or line.garbled or line.legacy):
                self.statusBar().showMessage(self._missing_font_message(line.font, font))
        self._open_inline("edit", line, line.rect, "" if line.garbled else line.text, font, line.size,
                          QColor.fromRgbF(*line.color), wrap=False,
                          runs=[] if line.garbled else self._whole_style(line.runs, line.text, line.font, font))

    def _open_inline(self, kind, target, rect, text, font, size, color, wrap, runs=None):
        self._close_inline(save=True)
        if kind == "edit":
            target = next((ln for ln in self.canvas.lines if ln.rect == target.rect), target)
        elif kind == "field":
            target = next((f for f in self.canvas.fields if f.xref == target.xref), target)
        elif kind == "para":
            target = next((p for p in self.canvas.paras if self._key(p) == self._key(target)), target)
        # the toolbar shows (and controls) the style of the text being edited
        for w in (self.font_box, self.size_spin):
            w.blockSignals(True)
        self.font_box.setCurrentText(font)
        self.size_spin.setValue(size)
        for w in (self.font_box, self.size_spin):
            w.blockSignals(False)
        self.cur_font, self.cur_size, self.cur_color = font, size, QColor(color)
        self._paint_color_btn()

        s = self.canvas.scale
        ed = InlineEditor(self.canvas, rect.width * s if wrap else None)
        ed.min_width = rect.width * s + 12  # always cover the original text completely
        if kind == "field":
            ed.min_height = rect.height * s + 10
        garbled = kind == "edit" and target.garbled
        ed.setPlaceholderText("Type the replacement text…" if garbled else "Type here…")
        if kind == "para" and target.step:
            ed.line_px = target.step * s  # wrapped lines sit as far apart as in the PDF
        tab = target.tab if kind == "edit" else target.first.tab if kind == "para" else 0.0
        if tab:
            ed.setTabStopDistance(max(tab * s, 8.0))  # a list item's text after its number, where the PDF has it
        ed.commit.connect(lambda: self._close_inline(save=True))
        ed.cancel.connect(lambda: self._close_inline(save=False))
        ed.style_toggled.connect(self._sync_style_buttons)
        ed.cursorPositionChanged.connect(self._sync_style_buttons)
        ed.selectionChanged.connect(self._sync_style_buttons)
        grip = EditorGrip(self.canvas, ed)
        self.inline = dict(editor=ed, grip=grip, kind=kind, line=target if kind == "edit" else None,
                           para=target if kind == "para" else None, field=target if kind == "field" else None,
                           rect=pymupdf.Rect(rect), orig_size=size,
                           paper=self._paper_at(rect, (QColor(color).redF(), QColor(color).greenF(),
                                                       QColor(color).blueF())))
        self._style_inline()
        base = QColor(color)
        resolved = [(t, Style(self._piece_font(st.font, t, font), st.bold, st.italic,
                              tuple(st.color) if st.color else (base.redF(), base.greenF(), base.blueF())))
                    for t, st in (runs if runs and kind != "field" else [(text, Style())])]
        ed.set_runs(resolved, self._family_of, size * s)
        self.inline["start"] = (text, ed.runs(self.fonts.name_of, font, base), font, size, base.name())
        top = (target.baseline - size * 1.0) * s if kind == "edit" else rect.y0 * s + (5 if kind == "field" else 0)
        ed.move(int(rect.x0 * s) - 5, int(min(top, rect.y0 * s)) - 5)
        self.inline["origin"] = QPoint(ed.pos())
        ed.show()
        ed.fit()  # again, now that it is laid out on screen
        if kind != "field":  # a form field stays where the form has it
            grip.show()
            grip.place()
        ed.setFocus()
        ed.moveCursor(ed.textCursor().MoveOperation.End)
        self.insert_zwsp_act.setEnabled(True)

    def _paper_at(self, rect: pymupdf.Rect, ink: tuple | None = None) -> QColor:
        """The page's colour behind the text being edited (a coloured cell, a
        highlight): the commonest colour in its box that isn't the text's."""
        from collections import Counter
        try:
            page = self.doc[self.page_no]
            r = pymupdf.Rect(rect)
            r = r * page.derotation_matrix & page.cropbox if page.rotation else r & page.rect  # (clip: unrotated)
            if r.is_empty:
                return QColor("white")
            pix = page.get_pixmap(clip=r, dpi=72, alpha=False, colorspace=pymupdf.csRGB)
            ink = tuple(v * 255 for v in (ink or (0, 0, 0)))
            count: Counter = Counter()
            for y in range(pix.height):
                for x in range(pix.width):
                    px = pix.pixel(x, y)
                    if sum(abs(a - b) for a, b in zip(px, ink)) > 120:  # not the letters
                        count[tuple(v // 8 * 8 + 4 for v in px)] += 1
            if not count:
                return QColor("white")
            return QColor(*count.most_common(1)[0][0])
        except Exception:
            return QColor("white")

    def _family_of(self, name: str) -> str:
        """Qt font family for a font name (a PDF's or the app's)."""
        found = name if name in self.fonts.families else (self._find_font(name) if name else None)
        return self.fonts.families.get(found or self.cur_font, "Sans Serif")

    def _style_inline(self, change: str | None = None):
        """Show the toolbar's style in the open editor. `change`: what the
        user just changed - 'font' and 'color' apply to the selected text
        (all of it when nothing is selected); 'size' to all of it."""
        if not self.inline:
            return
        ed = self.inline["editor"]
        px = self.cur_size * self.canvas.scale
        ed.setFont(self.fonts.qfont(self.cur_font, px))
        fmt = QTextCharFormat()
        if change == "font":
            fmt.setFontFamilies([self.fonts.families.get(self.cur_font, "Sans Serif")])
            fmt.setProperty(FONT_NAME, self.cur_font)
            _face(fmt, None, self.cur_font)
            ed.restyle(fmt, whole=False)
        elif change == "color":
            fmt.setForeground(self.cur_color)
            ed.restyle(fmt, whole=False)
        elif change == "size":
            fmt.setProperty(QTextFormat.FontPixelSize, max(round(px), 6))
            para = self.inline.get("para")
            if para is not None and para.step:
                ed.line_px = para.step * self.canvas.scale * self.cur_size / self.inline["orig_size"]
            ed.restyle(fmt, whole=True)
        target = self.inline.get("line") or self.inline.get("para")
        check = target is not None and (target.needs_check or target.garbled)
        border = self.theme.warning if check else self.theme.accent
        bg = readable_background(self.inline.get("paper") or QColor("white"), self.cur_color)
        ed.setStyleSheet(f"QTextEdit {{ color: {self.cur_color.name()}; background: {bg.name()}; "
                         f"border: 2px solid {border}; border-radius: 4px; selection-background-color: "
                         f"{self.theme.accent}; selection-color: white; }}")
        ed.fit()
        grip = self.inline["grip"]
        grip.setStyleSheet(f"QLabel {{ background: {border}; color: white; font-size: 11px; font-weight: 600; "
                           f"padding: 2px 8px; border-radius: 4px; }}")
        grip.place()

    def _toggle_style(self, what: str):
        if self.inline and self.inline["kind"] != "field":
            self.inline["editor"].toggle(what)
            self.inline["editor"].setFocus()

    def _sync_style_buttons(self):
        ed = self.inline["editor"] if self.inline else None
        on = ed is not None and self.inline["kind"] != "field"
        fmt = None
        if on:
            cur = QTextCursor(ed.textCursor())
            if cur.hasSelection():  # the selection's style, not the letter before it
                cur.setPosition(cur.selectionEnd())
            fmt = cur.charFormat() if cur.hasSelection() or cur.position() else ed.currentCharFormat()
        if on:
            shown = ed.font_at_cursor() or self.cur_font
            if shown in self.fonts.paths and self.font_box.currentText() != shown:
                self.font_box.blockSignals(True)
                self.font_box.setCurrentText(shown)
                self.font_box.blockSignals(False)
        for act, val in ((self.bold_act, on and fmt.fontWeight() >= QFont.DemiBold),
                         (self.italic_act, on and fmt.fontItalic())):
            act.blockSignals(True)
            act.setEnabled(on)
            act.setChecked(bool(val))
            act.blockSignals(False)

    def _close_inline(self, save: bool) -> None:
        """Save (or discard) the open in-place editor, if any."""
        if not getattr(self, "inline", None):
            return
        st, self.inline = self.inline, None
        ed = st["editor"]
        text = ed.toPlainText()
        runs = ed.runs(self.fonts.name_of, self.cur_font, self.cur_color)
        moved = ed.pos() - st.get("origin", ed.pos())
        dx, dy = moved.x() / self.canvas.scale, moved.y() / self.canvas.scale  # dragged by its grip
        for w in (ed, st["grip"]):
            w.hide()
            w.deleteLater()
        self.insert_zwsp_act.setEnabled(False)
        self._sync_style_buttons()
        self.canvas.setFocus()
        if not save or not self.doc:
            return
        unchanged = ((text, runs, self.cur_font, self.cur_size, self.cur_color.name()) == st["start"]
                     and not (dx or dy))
        if st["kind"] == "add" and not text.strip():
            return
        if st["kind"] == "edit" and (unchanged or (st["line"].garbled and not text.strip())):
            return
        if st["kind"] in ("para", "field") and unchanged:
            return
        if st["kind"] == "field":
            c = self.cur_color
            self._snapshot()
            try:
                F.fill_text(self.doc[self.page_no], st["field"], text, font=load_font(self.fonts.paths[self.cur_font]),
                            color=(c.redF(), c.greenF(), c.blueF()))
            except ValueError as exc:
                self.undo_stack.pop()
                QMessageBox.information(self, APP_NAME, str(exc))
                return
            self._changed()
            return
        c = self.cur_color
        rgb = (c.redF(), c.greenF(), c.blueF())
        font = load_font(self.fonts.paths[self.cur_font])
        self._snapshot()
        warning, made_room = None, 0
        try:
            page = self.doc[self.page_no]
            if st["kind"] == "add":
                r = st["rect"]
                insert_khmer_text(page, pymupdf.Rect(r.x0 + dx, r.y0 + dy, r.x1 + dx, r.y1 + dy), text,
                                  font=font, size=self.cur_size, color=rgb, runs=runs)
            else:
                # longer text pushes what's below it down (unless it was dragged elsewhere)
                _, warning, made_room = edit_text(
                    page, st["line"] if st["kind"] == "edit" else st["para"], text, font=font,
                    size=self.cur_size, color=rgb, fit=st["start"][2:4] == (self.cur_font, self.cur_size),
                    dx=dx, dy=dy, font_for=lambda name: load_font(self.fonts.paths[self._font_for(name)]),
                    runs=runs)
        except Exception as exc:
            self._restore(self.undo_stack.pop())
            QMessageBox.critical(self, APP_NAME, f"Could not save the text:\n{exc}")
            return
        self._changed()
        if warning:
            self.statusBar().showMessage("⚠ " + warning, 12000)
        elif made_room:
            self.statusBar().showMessage(f"Made room: moved {made_room} paragraph{'s' if made_room != 1 else ''} "
                                         "or picture(s) below it down. Ctrl+Z undoes it all.", 8000)

    def insert_zwsp(self):
        if self.inline:
            self.inline["editor"].insertPlainText(ZWSP)
            self.inline["editor"].setFocus()

    def _restore(self, state):
        data, page_no = state
        old_count = self.doc.page_count if self.doc else 0
        self.doc = pymupdf.open(stream=data, filetype="pdf")
        self.page_no = min(page_no, self.doc.page_count - 1)
        self.page_spin.blockSignals(True)
        self.page_spin.setMaximum(self.doc.page_count)
        self.page_spin.blockSignals(False)
        self.page_total.setText(f" / {self.doc.page_count} ")
        if self.doc.page_count != old_count:
            self._rebuild_thumbs()

    def undo(self):
        if self.undo_stack:
            self._close_inline(save=False)
            self.redo_stack.append((self.doc.tobytes(), self.page_no))
            self._restore(self.undo_stack.pop())
            self._changed(list(range(self.doc.page_count)))

    def redo(self):
        if self.redo_stack:
            self._close_inline(save=False)
            self.undo_stack.append((self.doc.tobytes(), self.page_no))
            self._restore(self.redo_stack.pop())
            self._changed(list(range(self.doc.page_count)))

    def _refresh_undo_actions(self):
        self.undo_act.setEnabled(bool(self.undo_stack))
        self.redo_act.setEnabled(bool(self.redo_stack))

    # ---- OCR and legacy fonts ---------------------------------------------
    def ocr_page(self):
        self.run_ocr([self.page_no])

    def ocr_all(self):
        self.run_ocr(list(range(self.doc.page_count)))

    def ocr_area(self, rect: pymupdf.Rect):
        """Recognize Area tool: OCR just the box drawn on the current page."""
        if self.doc and rect.width >= 3 and rect.height >= 3:
            self.run_ocr([self.page_no], rect)

    def run_ocr(self, pages: list[int], area: pymupdf.Rect | None = None):
        if not self.doc:
            return
        if not ocr.available():
            QMessageBox.information(self, APP_NAME, "Text recognition needs Tesseract OCR, which wasn't found.\n\n"
                                    "The Windows installer includes it. If you run KhmerPDF from source, install "
                                    "Tesseract (e.g. ‘sudo apt install tesseract-ocr’) or set KHMERPDF_TESSERACT "
                                    "to tesseract.exe.")
            return
        self._close_inline(save=True)
        progress = QProgressDialog("Recognizing text…", "Cancel", 0, len(pages), self)
        progress.setWindowTitle(APP_NAME)
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)
        self._snapshot()
        total, done = 0, []
        pool = ThreadPoolExecutor(1)
        try:
            for k, n in enumerate(pages):
                progress.setLabelText(f"Recognizing page {n + 1}" + (f" ({k + 1} of {len(pages)})…"
                                                                     if len(pages) > 1 else "…"))
                progress.setValue(k)
                if progress.wasCanceled():
                    break
                page = self.doc[n]
                if area is not None:
                    area = ocr_area(page, area)  # (whole lines of earlier OCR it touches)
                    png, origin = ocr.area_image(page, area)
                    fut = pool.submit(ocr.run, png, ocr.OCR_DPI, origin, ocr.AREA_PSM)
                else:
                    fut = pool.submit(ocr.run, ocr.render(page))  # Tesseract runs while the window stays alive
                while not fut.done():
                    QApplication.processEvents(QEventLoop.AllEvents, 50)
                total += add_ocr_layer(page, fut.result(), area)
                done.append(n)
        except Exception as exc:
            self._restore(self.undo_stack.pop())
            self.render()
            QMessageBox.critical(self, APP_NAME, f"Text recognition failed:\n{exc}")
            return
        finally:
            progress.close()
            pool.shutdown(wait=False)
        if not done:
            self.undo_stack.pop()
            return
        self._changed(done)
        if area is not None:
            if total:
                self.statusBar().showMessage(f"Recognized {total} line{'s' if total != 1 else ''} in the box. "
                                             "Click the text to edit it (Recognize Area: R).", 8000)
                self.set_mode("edit")
            else:
                self.statusBar().showMessage("No text found to add in that box. (Text the page already has "
                                             "needs no OCR: click it with Edit Text.)", 8000)
            return
        self.statusBar().showMessage(f"Recognized {total} line{'s' if total != 1 else ''} on {len(done)} "
                                     f"page{'s' if len(done) != 1 else ''}. OCR text has an orange outline in the "
                                     "Edit and Select tools: please check it.", 8000)

    def convert_limon(self):
        if not self.doc:
            return
        self._close_inline(save=True)
        r = QMessageBox.question(self, APP_NAME, "Rewrite all text in legacy Khmer fonts (Limon, ABC…) as Unicode Khmer "
                                 f"in “{self.cur_font}”?\n\nThe text keeps its place and width, and becomes "
                                 "searchable and copyable. (Pick another font in the toolbar first if you like.)",
                                 QMessageBox.Ok | QMessageBox.Cancel)
        if r != QMessageBox.Ok:
            return
        font = load_font(self.fonts.paths[self.cur_font])
        self._snapshot()
        counts = {}
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for n in range(self.doc.page_count):
                counts[n] = convert_legacy(self.doc[n], font)
        except Exception as exc:
            self._restore(self.undo_stack.pop())
            self.render()
            QMessageBox.critical(self, APP_NAME, f"Could not convert the text:\n{exc}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        total = sum(counts.values())
        if not total:
            self.undo_stack.pop()
            self.statusBar().showMessage("No text in legacy Khmer fonts found in this document.", 5000)
            return
        self._changed([n for n, c in counts.items() if c])
        self.statusBar().showMessage(f"Converted {total} line{'s' if total != 1 else ''} to Unicode.", 6000)

    # ---- search ---------------------------------------------------------
    def open_find(self):
        if self.doc:
            self.find_bar.open()

    def find_next(self):
        self.find_step(1)

    def _find_text(self, q: str):
        """The Find text changed: find every match, and go to the first one from this page on."""
        self._find_query = q
        self.search_hits = [(i, r) for i in range(self.doc.page_count) for r in search(self.doc[i], q)] \
            if self.doc and q else []
        self.find_pos = -1
        if not self.search_hits:
            self.find_bar.count.setText("No results" if q else "")
            self.canvas.current_hit = None
            self.render()
            return
        self.find_pos = next((k for k, (n, _) in enumerate(self.search_hits) if n >= self.page_no), 0)
        self._show_hit()

    def find_step(self, d: int):
        q = self.find_bar.edit.text().strip()
        if not self.doc:
            return
        if q != self._find_query or not self.search_hits:
            self._find_text(q)
            return
        self.find_pos = (self.find_pos + d) % len(self.search_hits)
        self._show_hit()

    def _show_hit(self):
        n, r = self.search_hits[self.find_pos]
        self.find_bar.count.setText(f"{self.find_pos + 1} of {len(self.search_hits)}")
        self.canvas.current_hit = r
        self._find_scroll = (n, r)
        if n != self.page_no:
            self.goto(n)
        else:
            self.render()
            self._scroll_to_hit()

    def _scroll_to_hit(self):
        if not self._find_scroll or self._find_scroll[0] != self.page_no or self.canvas.loading:
            return
        _, r = self._find_scroll
        self._find_scroll = None
        c, s = self.canvas, self.canvas.scale
        pos = c.mapTo(self.scroll.widget(), QPoint(int(r.x0 * s), int(r.y0 * s)))
        self.scroll.ensureVisible(pos.x(), pos.y(), 60, 120)

    def _find_closed(self):
        self.search_hits, self.find_pos, self._find_query = [], -1, ""
        self.canvas.current_hit = None
        self.render()

    # ---- saving ---------------------------------------------------------
    def save(self):
        if not self.doc:
            return False
        if not self.path:
            return self.save_as()
        return self._write(self.path)

    def save_as(self):
        if not self.doc:
            return False
        start = self.path or self.untitled or "document.pdf"
        path, _ = QFileDialog.getSaveFileName(self, "Save PDF", start, "PDF files (*.pdf)")
        if not path:
            return False
        if not path.lower().endswith(".pdf"):
            path += ".pdf"
        return self._write(path)

    def _write(self, path: str) -> bool:
        self._close_inline(save=True)
        try:
            fd, tmp = tempfile.mkstemp(suffix=".pdf", dir=str(Path(path).parent))
            os.close(fd)
            if self.protection:  # still asks for its password
                self.doc.save(tmp, **PR.locked(*self.protection))
            else:
                self.doc.save(tmp, garbage=3, deflate=True)
            os.replace(tmp, path)
        except Exception as exc:
            QMessageBox.critical(self, APP_NAME, f"Could not save:\n{exc}")
            return False
        self.path, self.dirty = path, False
        self._add_recent(path)
        self._update_title()
        self.statusBar().showMessage(f"Saved {path}", 4000)
        return True

    def _confirm_discard(self) -> bool:
        if not self.dirty:
            return True
        name = Path(self.path or self.untitled).name if self.path or self.untitled else "this document"
        r = QMessageBox.question(self, APP_NAME, f"Save changes to “{name}”?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save()
        return r == QMessageBox.Discard

    def _update_title(self):
        name = Path(self.path or self.untitled).name if self.doc and (self.path or self.untitled) else "No document"
        locked = " (protected)" if self.doc and self.protection else ""
        self.setWindowTitle(f"{'• ' if self.dirty else ''}{name}{locked} — {APP_NAME} {__version__}")
        if hasattr(self, "unprotect_act"):
            self.unprotect_act.setEnabled(bool(self.doc and self.protection))
        i = self.tab_bar.currentIndex()
        if self.doc and i >= 0:
            self.tab_bar.setTabText(i, f"{'• ' if self.dirty else ''}{name}")
            self.tab_bar.setTabToolTip(i, (self.path or "") + ("\nProtected with a password" if self.protection else ""))

    # ---- window events --------------------------------------------------
    def closeEvent(self, e):
        self._close_inline(save=True)
        # ask about each changed document, in its own tab
        for i in range(self.tab_bar.count()):
            tid = self.tab_bar.tabData(i)
            if self._tabs.get(tid, {}).get("dirty") or (tid == self._tab_id and self.dirty):
                self.tab_bar.setCurrentIndex(i)
                if not self._confirm_discard():
                    e.ignore()
                    return
        e.accept()

    def dragEnterEvent(self, e):
        if any(C.usable(u.toLocalFile()) for u in e.mimeData().urls()):
            e.acceptProposedAction()

    def dropEvent(self, e):
        for u in e.mimeData().urls():
            if C.usable(u.toLocalFile()):
                self.open_file(u.toLocalFile())


def use_desktop_file_picker():
    """Linux: open and save files with the desktop's own picker (GNOME, KDE, Cinnamon...) through
    the desktop portal, as other apps do, instead of Qt's plain one. Where there is no portal Qt
    falls back to its own picker by itself. QT_QPA_PLATFORMTHEME set by the user still wins."""
    if sys.platform.startswith("linux") and not os.environ.get("QT_QPA_PLATFORMTHEME"):
        os.environ["QT_QPA_PLATFORMTHEME"] = "xdgdesktopportal"


def main():
    combine, files = G.parse_args(sys.argv[1:])
    reduce = "--reduce" in sys.argv[1:]  # right-click PDFs → Reduce file size
    gather_name = G.NAME + "-reduce" if reduce else G.NAME
    collect_lock = None
    if (combine or reduce) and len(files) == 1:  # Windows Explorer: one copy of the app per selected file
        collect_lock = G.lock(gather_name)
        if collect_lock is None and G.send(files, gather_name):
            return  # handed to the copy that shows the Combine (or Reduce) window
    running = None
    if not combine and not reduce:  # one window: a file opened while the app runs becomes a tab there
        from . import instance as IN
        running = IN.lock()
        if running is None and IN.hand_over(files):
            return
    use_desktop_file_picker()
    QApplication.setApplicationName(APP_NAME)
    QApplication.setOrganizationName("KhmerPDF")
    QApplication.setDesktopFileName("khmerpdf")  # Linux: the taskbar icon comes from khmerpdf.desktop
    app = QApplication(sys.argv)
    if reduce:  # just the Reduce File Size window, not the editor
        from .reduce_files import reduce_files
        if collect_lock:
            collector = G.Collector(files, collect_lock, name=gather_name)
            collector.done.connect(lambda fs: (reduce_files(fs), app.quit()))
            code = app.exec()
        else:
            reduce_files(files)
            code = 0
        sys.exit(code)
    early: list = []
    listener = None
    if running is not None:  # listen at once: files handed over while the window is still being made wait
        listener = IN.Listener()
        listener.opened.connect(early.extend)
    win = MainWindow()
    win.showMaximized()
    if listener is not None:
        win.instance_lock, win.listener = running, listener
        listener.opened.disconnect()
        listener.opened.connect(win.bring_files)
        app.aboutToQuit.connect(listener.close)
        if early:
            QTimer.singleShot(0, lambda: win.bring_files(list(early)))
    if combine and files:  # right-click → Combine into PDF
        if collect_lock:
            win.collector = G.Collector(files, collect_lock)
            win.collector.done.connect(win.combine_pdfs)
        else:
            QTimer.singleShot(0, lambda: win.combine_pdfs(files))
    else:
        for arg in files:
            win.open_file(arg)
    code = app.exec()
    HP.stop_all()
    sys.exit(code)


if __name__ == "__main__":
    main()
