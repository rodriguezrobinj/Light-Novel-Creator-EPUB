"""Gestiona las ilustraciones y la portada del libro."""

import pymupdf
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon, QImage, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QLabel, QListWidget, QListWidgetItem, QVBoxLayout
from lnc.motor import convert, upscale
from lnc.qt import qtk
from lnc.qt.qtk import ask_line as _ask_line, button as _button, filedialog, label as _label, messagebox, row as _row
from lnc.util import sidefiles
from lnc.ventana import illustrations
from lnc.ventana.rows import DROPPED, IMG, ROTATED, SPLIT
from pathlib import Path
from .constants import COVER
from .conversion import _cover_image
from .paths import _store_bytes, _store_image
from .review import _swap_image


def _alive_or_none(widget):
    """widget si sigue vivo; None (la ventana principal) si ya se cerró: avisar sobre uno borrado lanzaba RuntimeError."""
    return widget if widget is not None and shiboken6.isValid(widget) else None


class ImageMixin:
    """Permite elegir, sustituir, describir y mejorar imágenes."""

    def update_cover(self):
        image = QImage.fromData(self.book.cover) if self.book and self.book.cover else QImage()
        if image.isNull():
            self.cover_thumb.clear()
            return
        self.cover_thumb.setPixmap(QPixmap.fromImage(image).scaled(40, 56, Qt.AspectRatioMode.KeepAspectRatio,
                                                                   Qt.TransformationMode.SmoothTransformation))

    def replace_image(self, k, parent=None):
        """Elige un archivo para la ilustración del bloque k y, tras ver el antes y el después, la cambia."""
        path = filedialog.askopenfilename(filetypes=illustrations.IMAGE_TYPES, parent=parent)
        if not path:
            return False
        try:
            data = convert.load_cover(path)
        except ValueError as e:
            messagebox.showerror("Error", str(e), parent=parent)
            return False
        if self.confirm_image(k, data, parent=parent) != "replace":
            return False
        self.replace_images([(k, data, _store_image(path))])
        self.status.setText(f"Ilustración cambiada por {Path(path).name} · Ctrl+Z para deshacer")
        return True

    def replace_images(self, changes):
        """Cambia ilustraciones [(bloque, imagen, archivo guardado)] en un solo paso de deshacer. Se apuntan en la
        revisión como ["image", bloque, archivo]."""
        rows = self.rows()
        item = self.tree.selection()[0] if self.tree.selection() else None
        self.remember({"blocks": self.book.blocks, "candidates": self.book.candidates, "rows": rows,
                             "edits": len(self.edits), "item": item})
        for k, data, path in changes:
            _swap_image(self.book, k, data)
            self.edits.append(["image", k, path])
            if rows[str(k)][0] in (SPLIT, ROTATED) and not convert.is_wide(data):  # si no, el EPUB la partiría
                rows[str(k)] = [IMG] + rows[str(k)][1:]
        self.fill_tree(rows)
        if item and self.tree.exists(item):
            self.tree.selection_set(item)
            self.tree.see(item)
        self.update_preview()

    def image_blocks(self):
        """Ilustraciones y títulos dibujados (Witch 1): en «Ilustraciones…», aunque los títulos no son filas de imagen."""
        return [k for k, b in enumerate(self.book.blocks) if b.kind in ("image", "heading") and b.image]

    def image_name(self, n, k):
        """Nombre del archivo exportado de la ilustración número n (desde 1): «Reemplazar desde carpeta» lo busca."""
        return f"ilustracion-{n:02d}-pag-{self.book.blocks[k].page:03d}.{illustrations.image_ext(self.book.blocks[k].image)}"

    def image_title(self, n, k):
        """«Ilustración 3 · pág. 12 · Capítulo 2: …», y «(descartada)» si no va al EPUB."""
        start = self.section_bounds(k)[0]
        chapter = (self.tree.set(str(start), "title") if start in self.section_heads() and self.tree.exists(str(start))
                   else "Inicio del libro")
        dropped = self.tree.exists(str(k)) and self.tree.set(str(k), "inc") == DROPPED
        if self.book.blocks[k].kind == "heading":
            return f"Ilustración {n} · pág. {self.book.blocks[k].page} · título de «{chapter}»"
        return f"Ilustración {n} · pág. {self.book.blocks[k].page} · {chapter}" + (" (descartada)" if dropped else "")

    def default_alt(self, k):
        """Lo que dirá el lector de pantalla de la ilustración k sin descripción (convert.write_epub), con comillas
        de segundo nivel: «Ilustración de «capítulo»» salía con el nombre del marcador y no con el del capítulo."""
        start = self.section_bounds(k)[0]
        if start in self.section_heads() and self.tree.exists(str(start)):
            return f"«Ilustración de “{self.tree.set(str(start), 'title')}”»"
        return "«Ilustración»"

    def confirm_image(self, k, new, batch=False, parent=None):
        """Antes y después de cambiar la ilustración del bloque k: "replace", "skip" (solo en lote) o None si se
        cancela. Nada cambia hasta pulsar Reemplazar. parent: la ventana desde la que se pide (el editor)."""
        n = self.image_blocks().index(k) + 1
        win, column = self.dialog("Reemplazar ilustración", modal=True, parent=parent)
        column.addWidget(_label(self.image_title(n, k), "title"))
        sides = []
        for caption, data in (("Antes", self.book.blocks[k].image), ("Después", new)):
            picture = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
            pixmap = QPixmap()
            pixmap.loadFromData(data)
            picture.setPixmap(pixmap.scaled(380, 470, Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))
            picture.setMinimumSize(380, 470)
            side = QVBoxLayout()
            side.addWidget(_label(caption, "title"), 0, Qt.AlignmentFlag.AlignHCenter)
            side.addWidget(picture, 1)
            side.addWidget(_label(illustrations.image_info(data), "muted"), 0, Qt.AlignmentFlag.AlignHCenter)
            sides.append(side)
        column.addLayout(_row(*sides, spacing=16))
        answer = {"value": None}

        def choose(value):
            answer["value"] = value
            win.accept()

        buttons = [1, _button("Reemplazar", lambda: choose("replace"), "primary")]
        if batch:
            buttons.append(_button("Saltar esta", lambda: choose("skip")))
        buttons.append(_button("Cancelar", win.reject))
        column.addLayout(_row(*buttons))
        self.image_compare = win
        win.exec()
        return answer["value"]

    def export_images(self, ks, folder):
        """Guarda las ilustraciones ks en folder tal como salieron del PDF (sin reducir). Devuelve cuántas."""
        order = self.image_blocks()
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        for k in ks:
            (folder / self.image_name(order.index(k) + 1, k)).write_bytes(self.book.blocks[k].image)
        return len(ks)

    def replace_from_folder(self, folder, parent=None):
        """Empareja los archivos de folder con las ilustraciones por el nombre de la exportación (con cualquier
        extensión de imagen) y, para cada uno que cambió, pregunta con el antes y el después. Lo aceptado se
        aplica de una vez. Devuelve (reemplazadas, saltadas) o None si se canceló."""
        files = {f.stem.lower(): f for f in Path(folder).iterdir()
                 if f.is_file() and f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")}
        changes, skipped, found = [], 0, 0
        for n, k in enumerate(self.image_blocks(), 1):
            match = files.get(Path(self.image_name(n, k)).stem)
            if match is None or match.read_bytes() == self.book.blocks[k].image:  # igual que la exportada: sin cambio
                continue
            found += 1
            try:
                data = convert.load_cover(match)
            except ValueError:
                continue
            answer = self.confirm_image(k, data, batch=True)
            if answer is None:
                return None
            if answer == "replace":
                changes.append((k, data, _store_image(match)))
            else:
                skipped += 1
        if changes:
            self.replace_images(changes)
        return len(changes), skipped, found

    def images_dialog(self):
        """Herramientas → «Ilustraciones…»: todas las del libro con su miniatura, para exportarlas (una o todas),
        cambiarlas (una, o las de una carpeta con los nombres de la exportación) viendo antes y después y describirlas
        (el texto que lee un lector de pantalla)."""
        illustrations.show(self)

    def upscale_target(self):
        """Lado mayor al que se mejoran las ilustraciones: el de «Tamaño de las imágenes» si se reducen; si no, el de
        una tablet. Más grande no se vería mejor en el lector y el EPUB pesaría más."""
        return int(self.shrink_size_var.get() or convert.SHRINK) if self.shrink_var.get() else upscale.DEFAULT_TARGET

    def small_images(self, ks):
        """Las ilustraciones de ks que no llegan al tamaño del perfil: las que Real-ESRGAN puede mejorar."""
        target = self.upscale_target()
        return [k for k in ks if upscale.scale_for(*illustrations.image_size(self.book.blocks[k].image), target)]

    def improve_images(self, ks, parent=None, then=None):
        """«Mejorar»: Real-ESRGAN agranda y limpia las ilustraciones ks en el proceso de trabajo; luego, cada una con
        su antes y después, y lo aceptado de una vez (un Ctrl+Z). Se descarga una vez si el usuario quiere.
        then(cambiadas): al acabar."""
        home = sidefiles.SETTINGS.parent
        parent = _alive_or_none(parent)  # tras la descarga, el diálogo pudo cerrarse
        if not upscale.installed(home):
            if messagebox.askyesno("Mejorar ilustraciones", "Para mejorar ilustraciones hay que descargar Real-ESRGAN "
                                   f"una vez (unos {upscale.ESR_SIZE}, de GitHub). Funciona con la tarjeta gráfica del "
                                   "equipo. ¿Descargarlo ahora?", parent=parent):
                self.run(upscale.download, (str(home),), lambda _: self.improve_images(ks, parent, then), report=True,
                         busy="Descargando Real-ESRGAN…")
            return
        images = {k: self.book.blocks[k].image for k in ks}

        def done(results):
            changes, owner = [], _alive_or_none(parent)  # «Ilustraciones» cerrado mientras trabajaba: RuntimeError
            for k, data in results:
                # Mientras trabajaba, el libro pudo cambiar: solo se ofrece si sigue la misma ilustración
                if k >= len(self.book.blocks) or self.book.blocks[k].image != images[k]:
                    continue
                answer = self.confirm_image(k, data, batch=len(results) > 1, parent=owner)
                if answer is None:
                    break
                if answer == "replace":
                    changes.append((k, data, _store_bytes(data, "." + illustrations.image_ext(data))))
            if changes:
                self.replace_images(changes)
                self.status.setText(f"{convert.counted(len(changes), 'ilustración mejorada', 'ilustraciones mejoradas')}"
                                    " · Ctrl+Z para deshacer")
            if then:
                then(len(changes))

        self.run(upscale.upscale_many, (str(home), list(images.items()), self.upscale_target()), done, report=True,
                 busy="Mejorando ilustraciones…")

    def describe(self, k, parent=None):
        """Pide la descripción de la ilustración del bloque k (por su imagen: sigue con ella aunque cambie de sitio).
        Devuelve el texto nuevo ("" sin descripción) o None si se canceló."""
        key = convert.image_key(self.book.blocks[k].image)
        text = _ask_line(parent or self.root, "Describir ilustración", "Qué se ve, en una frase: lo lee en voz alta el "
                         f"lector de pantalla de quien no la ve.\nVacío: {self.default_alt(k)}.",
                         self.alts.get(key, ""))
        if text is None:
            return None
        if text.strip():
            self.alts[key] = text.strip()
        else:
            self.alts.pop(key, None)
        self.status.setText("Descripción guardada" if text.strip() else "Sin descripción propia")
        return text.strip()

    def set_cover(self, choice):
        """Cambia la portada (ver _cover_image)."""
        kind, value = choice
        self.book.cover = _cover_image(self.pdf_doc, choice, self.book)
        self.cover_choice = [kind, value]
        self.autosave()
        labels = {"page": lambda: f"Portada: página {value + 1}", "image": lambda: f"Portada: ilustración de la "
                  f"página {self.book.blocks[int(value)].page}", "file": lambda: f"Portada: {Path(value).name}",
                  "text": lambda: "Portada: con título"}
        self.cover_label.setText(labels[kind]())
        if self.tree.exists(COVER):
            self.tree.set(COVER, "page", self.cover_cell())
        self.update_cover()
        self.update_preview()

    def cover_from_page(self):
        if self.book and self.pdf_doc:
            self.set_cover(("page", self.pdf_page))

    def cover_from_file(self):
        if not self.book:
            return
        path = filedialog.askopenfilename(filetypes=[("Imagen", "*.jpg *.jpeg *.png *.webp")])
        if path:
            try:
                self.set_cover(("file", path))
            except ValueError as e:
                messagebox.showerror("Error", str(e))

    def illustration_grid(self, chosen):
        """Miniaturas de las ilustraciones del libro; un clic llama a chosen(índice del bloque)."""
        grid = QListWidget()
        grid.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)  # sin hueco al final
        grid.setViewMode(QListWidget.ViewMode.IconMode)
        grid.setIconSize(QPixmap(130, 130).size())
        grid.setGridSize(QPixmap(150, 160).size())
        grid.setResizeMode(QListWidget.ResizeMode.Adjust)
        grid.setMovement(QListWidget.Movement.Static)
        grid.setMinimumSize(780, 440)
        images = [k for k, b in enumerate(self.book.blocks) if b.kind == "image" and b.image]
        for k in images:
            pix = convert._rgb(pymupdf.Pixmap(self.book.blocks[k].image), alpha=False)
            scale = 130 / max(pix.width, pix.height)
            pix = pymupdf.Pixmap(pix, max(1, int(pix.width * scale)), max(1, int(pix.height * scale)), None)
            item = QListWidgetItem(QIcon(QPixmap.fromImage(qtk.qimage(pix))), f"página {self.book.blocks[k].page}")
            item.setData(Qt.ItemDataRole.UserRole, k)
            grid.addItem(item)
        if not images:
            grid.addItem("Este libro no tiene ilustraciones")
        grid.itemClicked.connect(lambda item: item.data(Qt.ItemDataRole.UserRole) is not None
                                 and chosen(item.data(Qt.ItemDataRole.UserRole)))
        return grid

    def choose_cover(self):
        """Portada: miniaturas de las ilustraciones para elegir con un clic, o la página mostrada del PDF,
        o una imagen de un archivo."""
        if not self.book or self.raise_tool("cover_window"):
            return
        win, column = self.dialog("Elegir portada")
        grid = self.illustration_grid(lambda k: (self.set_cover(("image", k)), win.close()))
        column.addWidget(grid, 1)
        column.addLayout(_row(_button(f"Página mostrada del original ({self.pdf_page + 1})",
                                      lambda: (self.cover_from_page(), win.close())),
                              _button("Imagen de un archivo…", lambda: (win.close(), self.cover_from_file())),
                              _button("Portada con título", lambda: (self.set_cover(("text", "")), win.close())), 1,
                              _button("Cancelar", win.close)))
        win.show()
        self.cover_window = win, grid
