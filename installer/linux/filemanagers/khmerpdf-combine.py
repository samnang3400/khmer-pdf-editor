"""Files (Nautilus) on Ubuntu, Zorin and other GNOME desktops: right-click PDF
files and pictures → Combine into PDF, which opens KhmerPDF Editor's Combine
window with them listed; PDFs → Reduce file size, which saves smaller copies. Needs python3-nautilus; installed by the .deb into
/usr/share/nautilus-python/extensions/ (restart Files once: nautilus -q)."""
import subprocess

import gi

try:
    gi.require_version("Nautilus", "4.0")
except ValueError:
    gi.require_version("Nautilus", "3.0")
from gi.repository import GObject, Nautilus  # noqa: E402

APP = "/usr/bin/khmerpdf"
TYPES = {"application/pdf", "image/jpeg", "image/png", "image/bmp", "image/gif", "image/tiff", "image/webp",
         "image/x-portable-anymap", "image/x-portable-bitmap", "image/x-portable-graymap", "image/x-portable-pixmap"}


def wanted(files) -> bool:
    """Only local PDFs and pictures (a folder or any other file in the selection: no item)."""
    return bool(files) and all(f.get_uri_scheme() == "file" and f.get_mime_type() in TYPES for f in files)


class KhmerPDFCombine(GObject.GObject, Nautilus.MenuProvider):
    def get_file_items(self, *args):  # Nautilus 4: (files); Nautilus 3: (window, files)
        files = args[-1]
        if not wanted(files):
            return []
        item = Nautilus.MenuItem(name="KhmerPDF::Combine", label="Combine into PDF",
                                 tip="Put these files together into one PDF with KhmerPDF Editor")
        item.connect("activate", self.combine, files)
        items = [item]
        if all(f.get_mime_type() == "application/pdf" for f in files):
            small = Nautilus.MenuItem(name="KhmerPDF::Reduce", label="Reduce file size",
                                      tip="Save smaller copies of these PDFs with KhmerPDF Editor")
            small.connect("activate", self.reduce, files)
            items.append(small)
        return items

    def reduce(self, _item, files):
        paths = [f.get_location().get_path() for f in files]
        subprocess.Popen([APP, "--reduce", *paths], start_new_session=True)

    def combine(self, _item, files):
        paths = [f.get_location().get_path() for f in files]
        subprocess.Popen([APP, "--combine", *paths], start_new_session=True)
