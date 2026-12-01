"""Diálogo «Ilustraciones…» y datos de imagen: oculta miniaturas, vista previa, exportación y acciones por lote."""
from pathlib import Path

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtGui import QIcon, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QFrame, QLabel, QListWidget, QListWidgetItem, QMenu,
                               QSizePolicy, QVBoxLayout)
import shiboken6

from lnc.motor import convert
from lnc.qt import qtk
from lnc.qt import theme
from lnc.qt.qtk import filedialog, messagebox

IMAGE_TYPES = [("Imagen", "*.jpg *.jpeg *.png *.webp")]
THUMB_BOX = (72, 72)  # miniatura de la lista de ilustraciones: marco cuadrado, igual para verticales y apaisadas


def image_ext(data):
    return "png" if data[:4] == b"\x89PNG" else "jpg"


def image_size(data):
    """(ancho, alto) de una imagen, de su cabecera: descodificarla entera para eso era la mitad de lo que tardaba en
    abrirse «Ilustraciones…» (Eminence 7, 21 láminas: 0,29 s)."""
    from PySide6.QtCore import QBuffer, QByteArray
    from PySide6.QtGui import QImageReader
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    image = QImageReader(buffer).size()
    if not image.isValid():
        image = QImage.fromData(data).size()
    return image.width(), image.height()


def image_info(data):
    """«1200×1700 px · 340 KB · JPEG» de una imagen."""
    width, height = image_size(data)
    return f"{width}×{height} px · {max(1, round(len(data) / 1024))} KB · {image_ext(data).upper()}"


def _framed_thumb(data):
    """La imagen reducida y centrada en un marco transparente de THUMB_BOX: todas las filas, iguales."""
    # Ya reducida al descodificar (qtk.scaled_jpeg): entera, la otra mitad de lo que tardaba «Ilustraciones…»
    image = (qtk.scaled_jpeg(data, *THUMB_BOX) or QImage.fromData(data)).scaled(
        *THUMB_BOX, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation)
    framed = QPixmap(*THUMB_BOX)
    framed.fill(Qt.GlobalColor.transparent)
    painter = QPainter(framed)
    painter.drawImage((THUMB_BOX[0] - image.width()) // 2, (THUMB_BOX[1] - image.height()) // 2, image)
    painter.end()
    return framed


def show(owner):
    """Herramientas → «Ilustraciones…»: todas las del libro con su miniatura, para exportarlas (una o todas),
    cambiarlas (una, o las de una carpeta con los nombres de la exportación) viendo antes y después y describirlas
    (el texto que lee un lector de pantalla)."""
    if not owner.book or owner.raise_tool("images_window"):
        return
    order = owner.image_blocks()
    if not order:
        messagebox.showinfo("Ilustraciones", "Este libro no tiene ilustraciones.")
        return
    win, column = owner.dialog("Ilustraciones")
    win.resize(*theme.DIALOG["l"])
    listing = QListWidget()
    # Por píxeles: por filas, al final quedaba el trozo de una fila vacío abajo y arriba no
    listing.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    listing.setIconSize(QSize(*THUMB_BOX))
    listing.setMinimumWidth(400)
    # Filas iguales: el icono de una ilustración apaisada era más bajo y la fila se encogía; un título largo
    # abría una barra horizontal. Se recorta con «…» y se lee entero al pasar el ratón.
    listing.setUniformItemSizes(True)
    listing.setTextElideMode(Qt.TextElideMode.ElideRight)
    listing.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    listing.setSpacing(2)
    preview_card = QFrame(objectName="card")
    preview_box = QVBoxLayout(preview_card)
    preview_box.setContentsMargins(theme.SPACE["pad"], theme.SPACE["pad"], theme.SPACE["pad"], theme.SPACE["pad"])
    preview = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
    preview.setMinimumSize(320, 340)
    preview.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
    preview_box.addWidget(preview, 1)
    info = qtk.label("", "muted")
    info.setWordWrap(True)
    described = qtk.label("")  # su descripción, a la vista: antes había que ir a otra herramienta para verla
    described.setWordWrap(True)
    described.setTextFormat(Qt.TextFormat.PlainText)
    right = QVBoxLayout()
    right.addWidget(preview_card, 1)
    right.addWidget(info)
    right.addWidget(described)
    body = qtk.row(listing, right, spacing=theme.SPACE["section"])
    body.setStretch(1, 1)
    column.addLayout(body, 1)
    note = qtk.label("", "muted")
    shown_pixmap = [None]

    def draw_preview():
        pixmap = shown_pixmap[0]
        if pixmap is None or pixmap.isNull():
            return
        w, h = max(120, preview.width()), max(120, preview.height())
        preview.setPixmap(pixmap.scaled(w, h, Qt.AspectRatioMode.KeepAspectRatio,
                                        Qt.TransformationMode.SmoothTransformation))

    qtk.watch(preview, lambda e: e.type() == QEvent.Type.Resize and draw_preview() and False)

    def fill(row=0):
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            listing.clear()
            for n, k in enumerate(order, 1):
                text = f"{owner.image_title(n, k)}\n{image_info(owner.book.blocks[k].image)}"
                item = QListWidgetItem(QIcon(_framed_thumb(owner.book.blocks[k].image)), text)
                item.setToolTip(text)
                item.setSizeHint(QSize(0, THUMB_BOX[1] + 8))
                item.setData(Qt.ItemDataRole.UserRole, k)
                listing.addItem(item)
            listing.setCurrentRow(min(row, listing.count() - 1))
        finally:
            QApplication.restoreOverrideCursor()

    def show_item(row):
        if row < 0:
            return
        k = order[row]
        pixmap = QPixmap()
        pixmap.loadFromData(owner.book.blocks[k].image)
        shown_pixmap[0] = pixmap
        draw_preview()
        info.setText(f"{owner.image_title(row + 1, k)}\n{image_info(owner.book.blocks[k].image)} · "
                     f"se exporta como {owner.image_name(row + 1, k)}")
        alt = owner.alts.get(convert.image_key(owner.book.blocks[k].image), "")
        described.setText(f"Descripción: {alt}" if alt else "Sin descripción: el lector de pantalla dirá "
                                                           + owner.default_alt(k))

    def folder_of_book():
        return str(owner.pdf.parent) if owner.pdf else owner.settings.get("folder")

    def export_all():
        folder = filedialog.askdirectory(initialdir=folder_of_book(), title="Carpeta para las ilustraciones",
                                         parent=win)
        if folder:
            n = owner.export_images(order, folder)
            note.setText(f"{convert.counted(n, 'ilustración', 'ilustraciones')} exportadas en {folder}")

    def export_one():
        row = listing.currentRow()
        name = owner.image_name(row + 1, order[row])
        chosen = filedialog.asksaveasfilename(initialfile=name, initialdir=folder_of_book(), filetypes=IMAGE_TYPES,
                                              parent=win)
        path = chosen if Path(chosen).suffix else chosen + Path(name).suffix
        if chosen and qtk.confirm_name(chosen, path, win):
            Path(path).write_bytes(owner.book.blocks[order[row]].image)
            note.setText(f"Exportada en {path}")

    def replace_one():
        row = listing.currentRow()
        if owner.replace_image(order[row], win):
            fill(row)
            note.setText("Ilustración cambiada · Ctrl+Z en la ventana principal para deshacer")

    def improve(ks):
        small = owner.small_images(ks)
        if not small:
            note.setText(f"{'Ya tiene' if len(ks) == 1 else 'Todas tienen'} buen tamaño para el perfil "
                         f"({owner.upscale_target()} px de lado mayor): no hace falta mejorar")
            return
        row = listing.currentRow()

        def finished(count):
            if shiboken6.isValid(win):
                fill(row)
                note.setText(f"{convert.counted(count, 'ilustración mejorada', 'ilustraciones mejoradas')}"
                             + (" · Ctrl+Z en la ventana principal para deshacer" if count else ""))

        owner.improve_images(small, win, finished)

    def describe_one():
        row = listing.currentRow()
        if owner.describe(order[row], win) is not None:
            show_item(row)

    def replace_folder():
        folder = filedialog.askdirectory(initialdir=folder_of_book(), title="Carpeta con las ilustraciones nuevas",
                                         parent=win)
        if not folder:
            return
        result = owner.replace_from_folder(folder, win)
        if result is None:
            note.setText("Cancelado: no se cambió ninguna ilustración")
        elif not result[2]:
            note.setText("En esa carpeta no hay ilustraciones cambiadas con los nombres de la exportación "
                         "(ilustracion-01-pag-005.jpg…)")
        else:
            fill(listing.currentRow())
            note.setText(f"{convert.counted(result[0], 'ilustración reemplazada', 'ilustraciones reemplazadas')}"
                         + (f" · {result[1]} saltadas" if result[1] else "")
                         + (" · Ctrl+Z en la ventana principal para deshacer" if result[0] else ""))

    listing.currentRowChanged.connect(show_item)
    column.addWidget(note)
    export_menu = QMenu(win)
    export_menu.addAction("Exportar esta…", export_one)
    export_menu.addAction("Exportar todas…", export_all)
    replace_menu = QMenu(win)
    replace_menu.addAction("Cambiar esta…", replace_one)
    replace_menu.addAction("Cambiar desde carpeta…", replace_folder)
    improve_menu = QMenu(win)
    improve_menu.addAction("Esta ilustración", lambda: improve([order[listing.currentRow()]]))
    improve_menu.addAction("Las pequeñas…", lambda: improve(order))
    export_btn = qtk.menu_button("Exportar", export_menu)
    replace_btn = qtk.menu_button("Cambiar", replace_menu)
    improve_btn = qtk.menu_button("Mejorar", improve_menu)
    improve_btn.setToolTip("Agrandar y quitar los artefactos del JPEG con IA (Real-ESRGAN), hasta el tamaño de "
                           "las imágenes del perfil")
    close_btn = qtk.button("Cerrar", win.close)  # secundario: hay acciones propias en el diálogo
    column.addLayout(qtk.row(export_btn, replace_btn, improve_btn, qtk.button("Describir…", describe_one), 1, close_btn))
    fill()
    win.show()
    win.parts = {"list": listing, "note": note, "preview": preview, "described": described,
                 "describe": describe_one, "export_all": export_all, "export_one": export_one,
                 "replace_one": replace_one, "replace_folder": replace_folder,
                 "improve_btn": improve_btn, "improve_menu": improve_menu}
    owner.images_window = win
