# KhmerPDF Editor

A PDF editor for Windows and Linux, built for **Khmer (Unicode)** text. Most PDF editors break Khmer
when they write it. This one shapes Khmer correctly and keeps the text searchable and copyable.

## Why other editors fail on Khmer, and what this does instead

| Problem | Typical editors | KhmerPDF |
|---|---|---|
| **Shaping**: subscript consonants (`្ត`), pre-base vowels (`េ ែ ៃ`), the coeng sign | Place characters one by one: visible `្`, broken stacks | Shapes every line with **HarfBuzz** before writing |
| **Text layer**: shaped glyphs have no 1:1 Unicode value | Copy/search gives junk like `ĮĦអនÌរ` | Visible glyphs are drawn as **vector outlines** (not text). An **invisible Unicode layer** in a glyph-less font, the way OCR'd PDFs work, holds the real text |
| **Line wrapping**: Khmer has no spaces between words | Wraps only at spaces, or mid-character | Wraps between words found with a Khmer dictionary (ICU's, as browsers use), at spaces and zero-width spaces (ZWSP), with a syllable fallback |
| **Broken Khmer PDFs** (Word, older tools): text stored in visual order, lost subscripts, junk like `េសចក្តីបញចប់`, `ǒថប័ន` | Copy, search and editing give that junk | **Recovers the real text from the glyphs**: the PDF still holds the font's glyph IDs, so a HarfBuzz-built reverse dictionary for the same font (Khmer OS family bundled) turns them back into Unicode, checked against the embedded font's outlines first |
| **Editing existing Khmer** | Often impossible | Click a line or paragraph and **edit it in place** on the page, in the document's own font; the old text is removed and the new text drawn on the same baseline |
| **Legacy fonts** (Limon, ABC, Truth, Baidok, Khek, FK) | Show ASCII junk like `km<uCa` when copied | **Converts their text to Unicode** (`កម្ពុជា`) for editing, and can rewrite the whole document in a Unicode font |
| **Scanned pages** | Not editable; MuPDF's built-in OCR drops Khmer subscripts (`ក្តី` → `ក្ី`) | **OCR with the Tesseract program itself** (keeps `ក្តី` intact), added as an invisible text layer so scans become searchable and editable |

Copy, search and extraction are tested in the engines behind the viewers people actually use (`tests/`):
**MuPDF** (this app), **PDFium** (Chrome/Edge), **pdf.js** (Firefox) and **Poppler/xpdf**.
The pdf.js test runs when `PDFJS_DIR` points to a folder containing `node_modules/pdfjs-dist`.

Lines written by the app also store their own text, font, size and colour, so editing them is exact.

## Features

- Open, view, zoom, and page through PDFs (drag and drop works too), with a page-thumbnail sidebar,
  recent files and a light/dark interface that follows the system setting. Scrolling on past the end
  of a page turns to the next one
- **Several documents at once**, each in its own tab with its own undo history (Ctrl+Tab switches,
  Ctrl+W closes; you're asked to save changed ones). Opening a PDF from the file manager while the app is
  running adds it as a tab in the open window (which comes to the front) instead of starting another copy.
  The window opens maximized; **F11** (View → Full Screen) fills the whole screen
- **Edit Text**: click any line or paragraph and edit it right on the page (Enter = save, Shift+Enter =
  new line, Esc = cancel, clicking elsewhere saves). Text from broken Khmer PDFs is recovered first.
  An edited line keeps the original's width (justified paragraphs keep their right edge). Drag the
  editor's **Move** tab to put the text somewhere else. When the text grows (or you add lines), the
  paragraphs and pictures **below it move down to make room**, like in a word processor; tables and
  ruling lines stay put, and you're warned if there isn't room
- **Bold, italic, fonts and colours are kept**: a line or paragraph that mixes styles (a bold name after a
  plain label, a red date, a word in another font) is edited with those styles, shown in the edit box and
  saved back. **Ctrl+B** / **Ctrl+I** (or the **B** / **I** buttons) make the selected text bold or
  italic; the toolbar's font and colour apply to the selected text (all of it when nothing is selected).
  Bold uses the font's bold version when there is one (Battambang Bold, Kantumruy Bold...), otherwise a
  slightly thickened outline; Khmer fonts have no italic, so italic is a slanted copy. PDFs printed from
  web pages often draw bold text as shapes with invisible text on top: that text reads as bold, and the
  old shapes are removed when you edit it. Letters a font lacks (English in Siemreap or Moul) are drawn
  in Khmer OS instead of as empty boxes
- **English fonts**: the font list also has the common English fonts installed on the computer, after the
  Khmer ones: Arial, Times New Roman, Calibri, Cambria, Verdana, Tahoma, Georgia, Segoe UI, Courier New,
  Century Gothic, Garamond... on Windows, and their free look-alikes on Linux (Liberation Sans/Serif/Mono,
  Carlito, Caladea, Gelasio, DejaVu, Noto...). English text in a PDF is edited in its own font, or on Linux
  in the look-alike with the same letter widths (Arial → Liberation Sans, Calibri → Carlito, Times New Roman →
  Liberation Serif). Bold uses the font's bold file. Khmer typed in an English font is drawn in Khmer OS.
  **Any font installed on the computer** is found by the name the PDF uses for it (Montserrat-SemiBold,
  MyriadPro-It, Arial,Bold...), in the PDF's own weight and style, and added to the font list; fonts in
  collections (.ttc, like Windows' Cambria) too. The list of installed fonts is made in the background after
  start and kept between runs (only new or changed font files are read again). When the PDF's font isn't
  installed, English text is edited in the closest installed font of the same kind (serif like Times New Roman,
  sans serif like Arial, or monospaced like Courier New), and the status bar says which font to install.
  Khmer comes first: Khmer text is only edited in an installed font that has Khmer letters (else in a Khmer
  font, as always), and legacy Khmer fonts (Limon, ABC...) and symbol fonts (Wingdings, Symbol) are never used
  to edit in, even when installed
- **Paragraphs**: lines that flow on (same font and size, regular spacing, aligned edges) are edited
  as one paragraph and re-wrapped inside its width; justified paragraphs stay justified. Text added
  with the app keeps its exact paragraph. A line starting with a bullet or number (`-`, `•`, `1.`, `១.`,
  `ក.`, `(a)`) starts a new item, and an item's next lines keep their hanging indent
- **Select** (V): click text to select it, drag it to **move** it, drag a side handle to change its
  **width** (the text re-wraps), a corner to make it **bigger or smaller**, and press Delete to
  **delete** it. Double-click to edit
- **Pictures** (Select tool): move, resize (corners keep the shape, sides stretch), **Replace Image**
  (or double-click) and delete. A picture shared with other pages (a header logo) only changes on this page
- **Pages**: insert a blank page, insert the pages of another PDF (merge), extract pages to a new PDF
  (split), duplicate, delete, rotate and move pages; drag thumbnails to reorder them, Ctrl/Shift-click
  to work on several pages at once (Pages menu, or right-click the page list). **Split into Files** saves
  every N pages, or each range (`1-3, 4-8, 9-`), as its own PDF
- **Page Numbers** (Pages menu): ១ ២ ៣, 1 2 3, ទំព័រ ១ នៃ ១០, Page 1 of 10 or - 1 -, at the top or bottom
  (left, centre, right), from any first number, on all pages or a range (e.g. `2-` to leave out the cover).
  They're added as text, so they can be edited like other text; Ctrl+Z takes them all off
- **Watermark** (Pages menu): text (DRAFT, សម្ងាត់, COPY…) or a picture such as the school logo, across the
  page or straight, in grey, red, blue or black, as faint or strong as you like, on top of the page or
  behind its text
- **Protect with Password** (File menu, or the Save button's arrow): the PDF asks for the password whenever
  it's opened (AES-256, in any PDF reader), optionally without printing, copying or changes. The app opens
  protected PDFs (it asks for the password) and Save keeps them protected; **Remove Password** takes it off
- **Combine Files into PDF** (File menu): put several PDF files and pictures together into one new PDF;
  each picture becomes a page. Add files (or drop them on the list), drag them into order, and type which
  pages of a file to use (e.g. `1-3, 5`) or leave it at All. The open document goes in first, as it is
  now. The result opens in a new tab; save it to keep it
- **Pictures to PDF**: open a picture (File → Open, drag it onto the window) and it becomes a new PDF with
  the picture as the page. JPG, PNG, BMP, GIF, TIFF (every page of a multi-page scan), WebP and PNM; phone
  photos come out the right way up. Pictures go on A4 (fitted, centred, the page turned to suit the
  picture), Letter, or a page exactly the picture's size — chosen in the Combine window and remembered.
  JPG and PNG are stored as they are, with no loss of quality. iPhone HEIC photos aren't supported (share
  them as JPG). **Insert Pages from PDF or Picture** adds pictures or PDFs to the open document
- **Right-click → Combine into PDF** (and **Reduce file size** for PDFs: a small window saves
  `name (smaller).pdf` next to each) in the file manager: select PDF files and pictures, right-click, and the
  Combine window opens with them listed. Windows Explorer (Windows 11: under *Show more options*), Files
  (Nautilus, on Ubuntu and Zorin: restart it once with `nautilus -q` after installing), Nemo (Mint) and
  Dolphin (KDE). Installed by the setup, the MSI and the .deb (not the AppImage). Explorer starts one copy
  per file; the first gathers the others into one window, in name order
- **Picking files**: Open, Insert Pages, Combine's Add Files and Add font file all take several files at once
  (Ctrl+click or Shift+click). On Linux the desktop's own file picker is used (through the desktop portal)
- **Organize Pages** (Ctrl+Shift+O): every page as a large picture in a grid, like Acrobat's. Drag pages
  into a new order; select several to rotate, duplicate, extract or delete them (Delete key); insert a
  blank page or another PDF after the selection; the Size slider sets the picture size. Double-click a
  page (or press Esc / Done) to go back. Ctrl+Z undoes each change
- **Insert Picture** (Ctrl+Shift+I): pick a picture, click where it goes; then move and resize it like
  any picture
- **Fill in forms**: click a field to type (Khmer is shaped correctly in the saved PDF, which most
  PDF tools get wrong), tick checkboxes, pick from lists
- **Tick** (K): click a checkbox drawn on the page (a printed form's square, or a ☐) to put a check mark
  in it, sized to the box; click again to clear it. Clicking where there is no box puts a tick there
- **Highlight** (H) text, add comment **notes** (N); right-click anything on the page for what you
  can do with it (edit or remove notes and highlights, replace pictures, page tools…)
- **Sign**: draw your signature once (it's remembered) or use a picture of it, then click to place it;
  it's a picture you can move and resize. (Not a certificate-based digital signature)
- **Save As Picture or Text** (Ctrl+Shift+E; File menu, the Save button's arrow, or right-click the page list):
  save pages as **PNG, JPEG, WebP, TIFF or BMP** pictures at the sharpness you choose (72–1200 dpi; JPEG and WebP
  with a quality setting), as **SVG** drawings that stay sharp at any size, or save the text as a **.txt** file.
  All pages, this page, the selected pages or a range. Several pages give one file per page, numbered (`name-1.png`,
  `name-2.png`…). The text is Unicode Khmer even from broken Khmer PDFs and legacy fonts (the same recovered text
  the editor shows), with a heading for each page. Very large pages (posters) are saved at a lower dpi rather than
  running out of memory. The choices are remembered
- **Reduce File Size** (File menu, or the Save button's arrow): make a PDF smaller for email or uploading.
  **Smallest** (pictures at 96 dpi), **Balanced** (150 dpi, still fine to print), **High quality** (only pictures
  sharper than ~450 dpi change) or **No quality loss** (fonts cut down to the letters used, everything compressed,
  wasted space removed). Pictures can also be made grey. It shows the size before and after
  (`8.7 MB → 1.2 MB, 86% smaller`); then **Save as New File** (`name (smaller).pdf`) or **Use in This Document**
  (Undo brings back the original; Save to keep it). Text is never touched: it stays sharp, searchable and
  editable, and broken Khmer is still recovered afterwards. Big files are worked on in a helper process, so the
  window doesn't freeze, and Cancel stops it
- **Print** (Ctrl+P) with a live **preview** beside the settings: printer, copies, all pages, the current
  page, the selected pages or a range ("1-3, 5", Khmer digits too), paper size, orientation, fit to paper
  or actual size, black and white. The preview shows each page on the sheet as it will print (landscape
  pages are turned to fit the paper); **Properties…** opens the printer's own settings
  - **Layouts**: one page per sheet (fit, actual size, shrink only pages that are too big, or a scale like
    90%); **several pages per sheet** (2, 4, 6, 8, 9 or 16, across or down, with or without a border);
    **the same page repeated** 2–16 times on a sheet, with dashed cut lines (slips, name cards); **booklet**
    (fold the printed stack in half and staple in the middle: A4 sheets make an A5 booklet); **split large
    pages onto several sheets** (an A3 page on two A4 sheets at about 94%, with a 5 mm overlap and marks
    where to join). The paper is turned the way each layout prints biggest
  - **Both sides**: by the printer (flip on the long or short edge), or **by hand** — the fronts print,
    you put the stack back in the tray, then the backs print (optionally in reverse order)
  - **Odd or even pages only**, and **reverse order**
  - The settings are **remembered for each printer**
- **Legacy fonts → Unicode**: text in Limon (S1, R1, F1…), ABC-TEXT, Truth, Baidok, Khek and FK fonts is
  converted to Unicode Khmer when you edit it; **Convert to Unicode** rewrites all of it in a Unicode
  font, in place, so it can be searched and copied
- **Recognize Area (R)**: drag a box over just the words you need and only that part is read with OCR,
  then click the text to edit it (re-reading part of an OCR line reads the whole line again)
- **OCR keeps the look of English text**: each English line is compared with the English fonts installed on
  the PC (Calibri, Times New Roman, Arial... or their Linux look-alikes), so an edited line keeps its font,
  size and bold words instead of turning into the default Khmer font
- **Recognize Text (OCR)** for scanned pages and pages whose letters are drawn as shapes (this page or
  all pages): the recognised text becomes an
  invisible, searchable layer, and each line can be edited (the scanned text is painted out with the
  paper colour). Tesseract's usual Khmer mistakes are put right against the Khmer word list
  (ះ read as ៖, ៗ as ១, ត for គ, a dropped ុ/ួ...), and ornaments and specks read as letters are
  dropped. OCR text is outlined in orange as *please check*
- **Recovery of broken Khmer PDFs**: the PDF's font is identified by its glyph *shapes* (works for
  renamed fonts and renumbered subsets) against the bundled Khmer OS fonts and fonts installed on the PC;
  differences in glyph order between Word and HarfBuzz are tolerated. When no font matches, the text is
  rebuilt with Khmer spelling rules and marked as *please check* (orange border)
- **Add Text**: drag a box (or click) and type in place; font, size and colour from the toolbar
- **Word break** button inserts an invisible Khmer word break (ZWSP) where a line may wrap; usually not
  needed, since text wraps between dictionary words anyway
- **Find** Khmer or English across the document (Ctrl+F): a box over the page with “3 of 12”, Enter / Shift+Enter
  for the next / previous match, Esc to close
- Undo/redo, Save / Save As (saves atomically: never leaves a half-written file)
- **Updates**: at start (at most once a day) and with **Help > Check for Updates**, the app looks at this
  repository's latest release. If there is a newer version it shows what's new; **Update Now** downloads
  the file for how the app was installed (the Windows setup, the AppImage or the .deb), checks its SHA-256
  against GitHub's and the release's `SHA256SUMS-*.txt`, closes the app (asking about unsaved changes first),
  installs it and opens the new version. The Windows setup updates in the same mode it was installed in (an
  all-users install asks for admin once); the .deb asks for the password. The .tar.gz and source runs open
  the release page instead. Nothing is installed without a matching checksum. Turn the automatic check off
  in the Help menu
- Bundled fonts: the **Khmer OS** family (System, Battambang, Siemreap, Content, Muol…), Battambang
  and Moul, plus 36 more freely licensed Khmer fonts: Khmer Busra and Mondulkiri (with bold and italic),
  Ratanakiri, Oureang, Tlok, Timbre Kampuchea, Sithi Manuss, Khao I Dang, Khmer Pen Teu and Chantrea,
  Khmer M1/M2/S1–S4, Aphireak and others (licences in `khmerpdf/fonts/extra`). Khmer fonts installed on
  the computer (Khmer UI, DaunPenh, Khmer OS…) are detected automatically: in the system font folder by
  name, and every font in the user's own font folder whatever its name. Any .ttf can also be added

## Development

```bash
python -m venv .venv && .venv\Scripts\activate      # Windows
python3 -m venv .venv && source .venv/bin/activate  # Linux
pip install -r requirements-dev.txt
python run.py [file.pdf]
python -m pytest -q tests
```

OCR needs the Tesseract program (the Windows installer and the Linux AppImage bundle it). From source, install it
(`sudo apt install tesseract-ocr`, or the UB Mannheim build on Windows) or point
`KHMERPDF_TESSERACT` at `tesseract.exe`; the OCR tests are skipped without it. The Khmer and English
language data ship in `khmerpdf/tessdata`.

Code map:

- `khmerpdf/engine.py`: shaping, PDF writing (visible + invisible layers), reading/editing lines
- `khmerpdf/recover.py`: recovering real text from broken Khmer PDFs
- `khmerpdf/linebreak.py`: Khmer-aware wrapping (dictionary word breaks)
- `khmerpdf/pages.py`: page operations
- `khmerpdf/combine.py`: Combine Files into PDF (the window and joining the files)
- `khmerpdf/images.py`: pictures to PDF pages
- `khmerpdf/export.py`: Save As Picture or Text (pages to pictures, SVG, text)
- `khmerpdf/fontindex.py`: every installed font, found by the names PDFs use; the closest kind when one is missing
- `khmerpdf/compress.py`, `compress_window.py`: Reduce File Size (the work, in a helper process; the window)
- `khmerpdf/reduce_files.py`: right-click PDFs → Reduce file size (`--reduce`)
- `khmerpdf/protect.py`: Protect with Password / Remove Password
- `khmerpdf/stamps.py`, `pagetools.py`: Page Numbers, Watermark, Split into Files (the work; the dialogs)
- `khmerpdf/instance.py`: one window (files opened while the app runs become tabs there)
- `khmerpdf/imposition.py`: where pages go on the sheets (several per sheet, repeated, booklet, split)
- `khmerpdf/gather.py`: right-click → Combine into PDF (`--combine`; gathers Explorer's one copy per file)
- `installer/linux/filemanagers/`: the Combine into PDF item for Files (Nautilus), Nemo and Dolphin
- `khmerpdf/legacy.py`, `legacy_tables.py`: legacy fonts → Unicode (tables generated by
  `tools/make_legacy_tables.py`)
- `khmerpdf/forms.py`, `annots.py`: form filling; highlights, notes, signatures
- `khmerpdf/ocr.py`: Tesseract OCR (hOCR) for scanned pages; `khmerpdf/ocrfix.py`: corrects its Khmer
- `khmerpdf/app.py`, `khmerpdf/theme.py`: PySide6 GUI, colours and icons
- `tools/make_glyphless_font.py`: regenerates `fonts/glyphless/GlyphLess.ttf` (dev only)

## Building the Windows installer

**Automatic (recommended):** push to GitHub. `.github/workflows/build-windows.yml` installs Tesseract,
runs the tests, builds the app with PyInstaller (bundling `tesseract.exe` and its DLLs), smoke-tests it, and compiles `KhmerPDF-Setup-<version>.exe`
with Inno Setup. Download it from the run's *Artifacts*. Pushing a tag like `v0.1.0` also attaches
it to a GitHub Release.

**Manual (on a Windows PC):**

```bat
pip install -r requirements-dev.txt
:: optional, for OCR: copy tesseract.exe and its *.dll files from a Tesseract install
:: (e.g. C:\Program Files\Tesseract-OCR) into build-deps\tesseract\
pyinstaller --noconfirm khmerpdf.spec
"C:\Program Files (x86)\Inno Setup 6\ISCC.exe" /DAppVersion=0.1.0 installer\khmerpdf.iss
```

The installer installs per user (no admin needed), adds Start-menu and optional desktop shortcuts,
and optionally adds KhmerPDF to *Open with* for PDFs without changing the default PDF app.

## Deploying to many PCs (MSI)

Each Windows release also has `KhmerPDF-<version>-x64.msi`, for Group Policy, Intune, MeshCentral or any
tool that installs MSI files. It installs for all users into `C:\Program Files\KhmerPDF Editor`, adds the
Start-menu shortcut, a desktop shortcut and *Open with* for PDFs (it doesn't take over the default PDF app).

```
msiexec /i KhmerPDF-0.7.19-x64.msi /qn                     # silent install
msiexec /i KhmerPDF-0.7.19-x64.msi /qn DESKTOPSHORTCUT=0   # without the desktop shortcut
msiexec /i KhmerPDF-0.7.19-x64.msi /qn COMBINEMENU=0      # without right-click → Combine into PDF / Reduce file size
msiexec /x KhmerPDF-0.7.19-x64.msi /qn                     # remove
```

Deploying the next version's MSI upgrades it in place. A copy installed this way doesn't check for or
install updates itself (users usually can't install software): **Check for Updates** says a new version
is available and that IT updates the app. Don't mix it with the per-user setup `.exe` on the same PC.

Built by `.github/workflows/build-windows.yml` from `installer/msi/` (WiX 5):
`dotnet build installer\msi\KhmerPDF.wixproj -c Release -p:ProductVersion=0.7.19` after the PyInstaller build.

## Building for Linux

**Automatic (recommended):** push to GitHub. `.github/workflows/build-linux.yml` builds on Ubuntu 22.04
(so the result runs on Ubuntu 22.04+, Debian 12+, Fedora 36+, Mint 21+ and similar), bundles Tesseract,
runs the tests, smoke-tests the app and produces:

- `KhmerPDF-<version>-x86_64.AppImage`: one file. Make it executable and run it, nothing to install:
  `chmod +x KhmerPDF-*.AppImage && ./KhmerPDF-*.AppImage`
- `khmerpdf_<version>_amd64.deb`: for Ubuntu, Mint and Debian. Double-click to install, or
  `sudo apt install ./khmerpdf_*_amd64.deb`. Installs to `/opt/khmerpdf`, adds the app-menu entry,
  *Open With* for PDFs and the `khmerpdf` command; remove with `sudo apt remove khmerpdf`
- `KhmerPDF-<version>-linux-x86_64.tar.gz`: the same app as a folder; run `KhmerPDF/KhmerPDF`

Download them from the run's *Artifacts*; pushing a `v*` tag also attaches them to the GitHub Release.

**Manual (on a Linux PC):**

```bash
sudo apt install tesseract-ocr patchelf libxcb-cursor0
pip install -r requirements-dev.txt
installer/linux/bundle-tesseract.sh          # optional, for OCR: copies tesseract into build-deps/
pyinstaller --noconfirm khmerpdf.spec
installer/linux/build-appimage.sh 0.7.19      # needs appimagetool on PATH (or APPIMAGETOOL=...)
installer/linux/build-deb.sh 0.7.19
```

An AppImage only runs on systems with the same or newer glibc as the PC that built it, so build on
the oldest distro you want to support. The desktop libraries (X11/Wayland, fonts, D-Bus, printing)
come from the user's system; file dialogs use the desktop portal, so they look native on GNOME and KDE.
To add it to the app menu, use a tool such as Gear Lever or AppImageLauncher.

## Known limitations / roadmap

- **Next:** using OCR to check text rebuilt without its font
- **Later:** certificate-based digital signatures; creating form fields
- Rotated pages are supported for adding text, but less tested than upright pages
- Text that moves to make room is redrawn; if its font isn't available it is drawn in the toolbar's font
- Lines in tables and borderless tables are found from borders and aligned columns; unusual layouts
  may still join or split wrongly
- Paragraph detection is deliberately cautious: lines in tables or columns stay separate lines
- Moving or resizing text from another PDF redraws it; if its font isn't available it is drawn in
  the toolbar's font. First-line and hanging indents are kept when a paragraph re-wraps
- Styles are kept per character, but the size is one per line or paragraph. Each style piece is shaped on
  its own, so a style change in the middle of a Khmer syllable can't join up the way it would in one run
- OCR quality depends on the scan (300 dpi works best); the bundled "fast" models favour speed
- Exact recovery needs the same font the PDF used (bundled Khmer OS fonts, or one installed on the PC).
  Without it, the rule-based repair gets most syllables right but can't see letters hidden in ligatures
  (e.g. `ា` in Khmer OS's `កា` glyph). Spellings that look identical (`ក្ត`/`ក្ដ`) come back in their
  most common form
- Search highlights are spread evenly across a line, so they can be slightly offset within long lines
- Unsigned installer: Windows SmartScreen will warn until the app is code-signed

## Licensing note

KhmerPDF Editor is licensed under the **GNU AGPL-3.0** (see `LICENSE`), as PyMuPDF, which it is built
on, requires for distributed apps.
Bundled fonts: Battambang and Moul are SIL OFL 1.1 (`khmerpdf/fonts/OFL.txt`); the Khmer OS fonts are
LGPL-2.1 (`khmerpdf/fonts/khmeros/COPYRIGHT-KhmerOS.txt`).
The legacy font tables in `khmerpdf/legacy_tables.py` are derived from khmerconverter's `fontdata.xml`
(Khmer OS project, LGPL-2.1). Tesseract OCR and its language data (`khmerpdf/tessdata`) are
Apache-2.0. The Khmer word list (`khmerpdf/data`) is ICU's, under the Unicode License v3.
