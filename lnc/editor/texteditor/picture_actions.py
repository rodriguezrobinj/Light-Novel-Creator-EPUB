"""Acciones de las ilustraciones desde ambas hojas."""

import posixpath
from functools import partial
from pathlib import Path

from PySide6.QtCore import QBuffer, QIODevice
from PySide6.QtGui import QImage, QTransform
from PySide6.QtWidgets import QApplication

from lnc.motor import convert
from lnc.qt import qtk
from lnc.qt.qtk import filedialog
from lnc.ventana import illustrations


class PictureActionsMixin:
    def picture_menu(self, menu, k, on_web=False):
        """La hoja web sincroniza el capítulo antes de actuar sobre la ilustración."""
        for label, fn in (("Cambiar ilustración…", self.change_picture),
                          ("Texto alternativo…", self.describe_picture),
                          ("Girar 90°", partial(self.transform_picture, rotate=True)),
                          ("Recortar bordes blancos", partial(self.transform_picture, rotate=False)),
                          ("Exportar…", self.export_picture)):
            action = partial(fn, k)
            item = menu.addAction(label, partial(self.on_sheet, action) if on_web else action)
            if fn == self.change_picture:
                item.setToolTip("Para moverla, córtala (Ctrl+X) y pégala donde vaya")
        menu.addSeparator()

    def refresh_illustration(self, k):
        """La marca de la hoja conserva el número, así que hay que renovar la imagen en cada vista."""
        pictures = self.pictures(k, k + 1)
        if k in pictures:
            self.sheet.refresh_picture(k, pictures[k])
        self.drawn = None
        self.draw_source()
        if self.web is not None:
            self.web_rev = None
            if self.web_tab() and not self.web_on:
                self.refresh_web()
        self.files_written = False
        self.draw_web()

    def version_web_pictures(self, files, objects):
        """La URL cambia con la imagen para que Chromium descarte su copia anterior."""
        for mark, (path, data) in objects.items():
            if path and mark.startswith("[Ilustración "):
                stem, suffix = posixpath.splitext(path)
                version = f"{stem}-{convert.image_key(data)}{suffix}"
                files[version] = data
                objects[mark] = version, data

    def transform_picture(self, k, *, rotate):
        """Guarda el resultado con la revisión para deshacerlo desde la ventana principal."""
        from lnc.ventana.app.paths import _store_bytes

        original = self.app.book.blocks[k].image
        image = QImage.fromData(original)
        suffix = ".jpg"
        if rotate and image.hasAlphaChannel():  # _spread la pasa a JPEG: la transparencia salía negra o blanca
            data, suffix = self.rotated_png(image), ".png"
        elif rotate:
            data = convert._spread(original, "rotate")[0]
        else:
            data = convert._trim(original)
            suffix = "." + illustrations.image_ext(data)
        if not rotate and data == original:
            self.tell("No hay bordes blancos que recortar")
            QApplication.beep()
            return
        self.app.replace_images([(k, data, _store_bytes(data, suffix))])
        alt = self.app.alts.get(convert.image_key(original))
        if alt:
            self.app.alts.setdefault(convert.image_key(data), alt)  # conserva también el texto al deshacer
        self.refresh_illustration(k)
        done = "Ilustración girada" if rotate else "Ilustración recortada"
        self.tell(f"{done} · Ctrl+Z en la ventana principal para deshacer")

    @staticmethod
    def rotated_png(image):
        """image girada 90° a la derecha, en PNG con su transparencia."""
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        image.transformed(QTransform().rotate(90)).save(buffer, "PNG")
        return bytes(buffer.data())

    def describe_picture(self, k):
        if self.app.describe(k, self.win) is not None:
            self.files_written = False
            self.draw_web()

    def export_picture(self, k):
        data = self.app.book.blocks[k].image
        suffix = "." + illustrations.image_ext(data)
        chosen = filedialog.asksaveasfilename(initialfile=f"ilustracion-{k}{suffix}",
                                              filetypes=illustrations.IMAGE_TYPES, parent=self.win)
        if not chosen:
            return
        target = chosen if Path(chosen).suffix else chosen + suffix
        if qtk.confirm_name(chosen, target, self.win):
            Path(target).write_bytes(data)
            self.tell(f"Ilustración exportada en {target}")
