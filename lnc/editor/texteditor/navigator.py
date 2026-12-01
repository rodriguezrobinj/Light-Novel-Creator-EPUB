"""Navegación por el capítulo y los archivos del libro."""

import json
import os
import re
import tempfile
import traceback
import zipfile
from pathlib import Path

import pymupdf
import shiboken6
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QTreeWidget,
    QTreeWidgetItem,
    QLabel,
    QHeaderView,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from lnc.motor import convert
from lnc.editor import editor
from lnc.motor import faithful
from lnc.ventana import illustrations
from lnc.qt import qtk
from lnc.util import sidefiles
from lnc.qt import theme
from lnc.qt.qtk import Dialog, filedialog, messagebox
from lnc.qt.qtk import button as _button, label as _label, row as _row
from lnc.ventana.rows import plan as _plan
from lnc.util.sidefiles import file_size as _file_size


class NavigatorMixin:
    """Abre bloques, capítulos y archivos desde el panel."""

    def web_nav(self):
        """El panel de navegación de la hoja web, con lo escrito en ella: títulos, avisos, comentarios y cambios;
        cada entrada lleva ("web", número del párrafo)."""
        def got(data):
            if not self.web_on or not data:
                return
            d = json.loads(data)
            entries = {"Títulos": [], "Avisos": [], "Comentarios": [], "Cambios": []}
            entries["Títulos"] = [(("web", i), text) for i, text in d.get("titles", [])]
            entries["Cambios"] = [(("web", i), text) for i, text in d.get("changed", [])]
            for i, text, ident in d.get("issues", []):
                issue = self.web_issues.get(ident)
                if issue is not None:
                    entries["Comentarios" if issue.kind == "comment" else "Avisos"].append((("web", i), text))
            self.nav_entries = entries
            self.fill_nav()
        self.web.call("outline", done=got)

    # Panel de navegación, como el de Word: lo que hay en el capítulo, a un clic
    def nav_panel(self):
        self.nav = QTreeWidget()
        self.nav.setHeaderHidden(True)
        self.nav.setMinimumWidth(200)
        self.nav.itemClicked.connect(self.nav_go)
        self.nav_entries = {}
        self.nav.setVisible(bool(self.app.settings.get("editor_nav")))
        self.nav_btn.setChecked(not self.nav.isHidden())
        return self.nav

    def toggle_nav(self):
        """F9: muestra u oculta el panel; se recuerda para la próxima vez."""
        self.nav.setVisible(self.nav.isHidden())
        self.nav_btn.setChecked(not self.nav.isHidden())
        self.app.settings["editor_nav"] = not self.nav.isHidden()
        self.app.save_settings()
        self.refill_nav()

    def fill_nav(self):
        """Cuatro grupos con su cuenta; cada entrada, el párrafo recortado. Los vacíos salen sin desplegar."""
        self.nav.clear()
        bold = QFont(self.nav.font())
        bold.setWeight(QFont.Weight.DemiBold)
        for name, entries in self.nav_entries.items():
            group = QTreeWidgetItem(self.nav, [f"{name} ({len(entries)})"])
            group.setFont(0, bold)
            for block, text in entries:
                text = " ".join(text.replace("￼", "").split())
                item = QTreeWidgetItem(group, [text[:60] + ("…" if len(text) > 60 else "")])
                item.setToolTip(0, text)
                item.setData(0, Qt.ItemDataRole.UserRole, block if isinstance(block, tuple) else block.blockNumber())
            group.setExpanded(bool(entries))

    def nav_go(self, item):
        number = item.data(0, Qt.ItemDataRole.UserRole)
        if number is None:
            item.setExpanded(not item.isExpanded())
            return
        if isinstance(number, tuple):  # ("web", párrafo) de web_nav
            if self.web_on:
                self.web.call("select", number[1], 0)
                self.web.setFocus()
            return
        block = self.sheet.document().findBlockByNumber(number)
        if block.isValid():
            self.goto_block(block)
            (self.web if self.web_on else self.sheet).setFocus()

    # Explorador de archivos, como el de Calibre «Modificar libro»: los archivos del EPUB por grupos
    def files_panel(self):
        self.files = QTreeWidget()
        self.files.setHeaderHidden(True)
        self.files.setColumnCount(2)  # nombre y peso
        self.files.header().setStretchLastSection(False)
        self.files.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.files.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.files.setMinimumWidth(240)
        self.files.itemClicked.connect(lambda item: self.files_go(item, False))
        self.files.itemActivated.connect(lambda item: self.files_go(item))  # doble clic o Intro (sin la columna)
        self.files_path = os.path.join(tempfile.gettempdir(), f"lnepub-vista-archivos-{os.getpid()}.epub")
        self.file_sections, self.file_view, self.files_written = {}, None, False
        self.separator_images = {}  # separator_group
        self.files.setVisible(bool(self.app.settings.get("editor_files")))
        self.files_btn.setChecked(not self.files.isHidden())
        if not self.files.isHidden():
            self.fill_files()
        return self.files

    def toggle_files(self):
        """Muestra u oculta el explorador; se recuerda para la próxima vez."""
        self.files.setVisible(self.files.isHidden())
        self.files_btn.setChecked(not self.files.isHidden())
        self.app.settings["editor_files"] = not self.files.isHidden()
        self.app.save_settings()
        if not self.files.isHidden():
            self.fill_files()

    def write_files(self, path):
        """El EPUB de un PDF como se generará con las opciones de ahora, sin reducir imágenes, con el cursor de
        espera. Devuelve lo de write_epub."""
        book = self.app.book
        chapters, removed, breaks = _plan(book, self.app.rows())
        options = self.app.write_options(breaks)
        options.update(shrink=False, trim=False, gray=False, kepub=False, preview=True)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            return convert.write_epub(book, chapters, path, removed=removed, **options)
        finally:
            QApplication.restoreOverrideCursor()

    def fill_files(self):
        """Los archivos del EPUB original o, con un PDF, los del que se generará con las opciones de ahora (escrito
        aparte, sin reducir imágenes: los nombres son los mismos). Ese se escribe una vez por editor: tarda un segundo
        en un libro grande, con el cursor de espera."""
        book = self.app.book
        self.files.clear()
        try:
            if book.origin:
                path = book.origin
                self.file_sections = {}
                for k, b in enumerate(book.blocks):
                    if b.src:
                        self.file_sections.setdefault(b.src[0], k)
            else:
                path = self.files_path
                if not self.files_written:
                    firsts = self.write_files(path)
                    self.file_sections = {f"OEBPS/{name}": k for name, k in firsts.items()}
                    self.files_written = True
            with zipfile.ZipFile(path) as z:
                groups = faithful.file_groups(z)
                sizes = {info.filename: info.file_size for info in z.infolist()}
                groups = self.separator_group(z, groups, sizes)
        except Exception:
            sidefiles.log_error(traceback.format_exc())
            QTreeWidgetItem(self.files, ["No se pudo leer el EPUB"])
            return
        bold = QFont(self.files.font())
        bold.setBold(True)
        for name, paths in groups:
            group = QTreeWidgetItem(self.files, [name])
            group.setFont(0, bold)
            for path in paths:
                item = QTreeWidgetItem(group, [path.rsplit("/", 1)[-1], _file_size(sizes.get(path, 0))])
                item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                item.setForeground(1, QColor(self.colors["muted"]))  # gris: el nombre es lo primero
                item.setToolTip(0, "Adorno del original, dibujado dentro del texto (Separador: «Icono del original»)"
                                if path in self.separator_images else path)
                item.setData(0, Qt.ItemDataRole.UserRole, path)
            group.setExpanded(True)

    def separator_group(self, z, groups, sizes):
        """groups con «Separadores» tras «Imágenes»: las imágenes del EPUB que son separadores de escena y, si el
        separador va dibujado dentro del texto (Separador: «Icono del original»), su adorno del original, con una
        nombre «separador-N.png» que no es del zip (separator_images: show_file lo muestra desde el libro)."""
        adornos = {}  # clave de la imagen -> datos, en orden de aparición
        self.separator_images = {}  # nombre -> datos de los adornos que no son archivo del EPUB
        for b in self.app.book.blocks:
            if b.kind == "break" and b.image:
                adornos.setdefault(convert.image_key(b.image), b.image)
        if not adornos:
            return groups
        found, out = [], []
        for name, paths in groups:
            if name == "Imágenes":
                found = [p for p in paths if convert.image_key(z.read(p)) in adornos]
                paths = [p for p in paths if p not in found]
            out.append((name, paths))
        shown = {convert.image_key(z.read(p)) for p in found}
        for data in (data for key, data in adornos.items() if key not in shown):
            path = f"separador-{len(self.separator_images) + 1}.{'png' if data[:4] == b'\x89PNG' else 'jpg'}"
            self.separator_images[path] = data
            found.append(path)
            sizes[path] = len(data)
        at = next((n + 1 for n, (name, _) in enumerate(out) if name == "Imágenes"), len(out))
        out.insert(at, ("Separadores", found))
        return [(name, paths) for name, paths in out if paths]

    def image_actions(self, win, column, path, k, data):
        """Bajo una ilustración del explorador: su descripción y «Describir…», «Cambiar…» y «Exportar…», como en
        Herramientas → «Ilustraciones…»."""
        described = _label("")
        described.setWordWrap(True)
        described.setTextFormat(Qt.TextFormat.PlainText)

        def show_alt():
            alt = self.app.alts.get(convert.image_key(self.app.book.blocks[k].image), "")
            described.setText(f"Descripción: {alt}" if alt else "Sin descripción: el lector de pantalla dirá "
                                                               + self.app.default_alt(k))

        def describe():
            if self.app.describe(k, win) is not None:
                show_alt()

        def change():
            if self.change_picture(k, win):
                self.files_written = False  # el EPUB del explorador lleva aún la de antes
                self.fill_files()
                win.close()
                self.show_file(path)

        def export():
            name = path.rsplit("/", 1)[-1]
            chosen = filedialog.asksaveasfilename(initialfile=name, filetypes=illustrations.IMAGE_TYPES, parent=win)
            target = chosen if Path(chosen).suffix else chosen + Path(name).suffix
            if chosen and qtk.confirm_name(chosen, target, win):
                Path(target).write_bytes(data)
                described.setText(f"Exportada en {target}")

        show_alt()
        column.addWidget(described)
        column.addLayout(_row(_button("Describir…", describe), _button("Cambiar…", change),
                              _button("Exportar…", export), 1))
        win.parts = {"described": described, "describe": describe, "change": change, "export": export}

    def files_go(self, item, opening=True):
        """Un clic en el archivo de un capítulo lo abre en la hoja; doble clic (opening) en otro, lo muestra."""
        path = item.data(0, Qt.ItemDataRole.UserRole)
        if path is None:
            if not opening:
                item.setExpanded(not item.isExpanded())
            return
        k = self.file_sections.get(path)
        section = next((s for s in self.sections if s[1] <= k < s[2]), None) if k is not None else None
        if section is not None:
            if section[1:3] != self.current:
                self.open_section(*section[1:3])
        elif opening:
            self.show_file(path)

    def image_block(self, path):
        """Bloque del libro de una imagen del EPUB: con un PDF por su nombre (img/b00012.jpg es el bloque 12), con
        un EPUB por el archivo del que se leyó (Block.ref). None si no es una ilustración del libro (portada,
        iconos)."""
        blocks = self.app.book.blocks
        if self.app.book.origin:
            return next((k for k, b in enumerate(blocks) if b.kind == "image" and b.ref == path), None)
        m = re.search(r"/img/b(\d{5})(?:_\d+)?\.\w+$", path)
        k = int(m[1]) if m else None
        return k if k is not None and k < len(blocks) and blocks[k].kind == "image" else None

    def show_file(self, path):
        """Un archivo del EPUB de solo lectura: el código con colores, la imagen con sus medidas o una muestra de la
        letra. Una ilustración del libro, además, se cambia, se describe o se exporta desde aquí. Una sola ventana:
        el mismo archivo trae al frente la abierta, otro la sustituye (varios dobles clics abrían varias)."""
        old = self.file_view
        if old is not None and shiboken6.isValid(old) and old.isVisible():
            if old.property("path") == path:
                old.raise_()
                old.activateWindow()
                return
            old.close()
        k = self.image_block(path)
        try:
            if path in self.separator_images:
                data = self.separator_images[path]
            else:
                with zipfile.ZipFile(self.app.book.origin or self.files_path) as z:
                    data = z.read(path)
            if k is not None and self.app.book.blocks[k].image:
                data = self.app.book.blocks[k].image  # la de ahora: cambiada, el EPUB de entrada aún tiene la vieja
        except Exception:
            sidefiles.log_error(traceback.format_exc())
            messagebox.showwarning("Explorador de archivos", f"No se pudo leer {path}.", parent=self.win)
            return
        win = Dialog(self.win)
        win.setWindowTitle(path.rsplit("/", 1)[-1])
        win.setProperty("path", path)
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        column = QVBoxLayout(win)
        size = _file_size(len(data))
        low = path.lower()
        picture = QPixmap()
        has_actions = False
        if low.endswith(faithful.FILE_GROUPS[2][1]) and not low.endswith(".svg") and picture.loadFromData(data):
            label = QLabel()
            label.setPixmap(picture.scaled(800, 480, Qt.AspectRatioMode.KeepAspectRatio,  # con sus botones cabe en 768
                                           Qt.TransformationMode.SmoothTransformation)
                            if picture.width() > 800 or picture.height() > 480 else picture)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column.addWidget(label, 1)
            column.addWidget(_label(f"{picture.width()} × {picture.height()} px · {size}", "muted"))
            if k is not None:
                self.image_actions(win, column, path, k, data)
                has_actions = True
        elif low.endswith(faithful.FILE_GROUPS[3][1]):
            font_id = QFontDatabase.addApplicationFontFromData(data)
            families = QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
            if font_id >= 0:  # solo mientras se ve: no se queda en las letras de la app
                win.destroyed.connect(lambda: QFontDatabase.removeApplicationFont(font_id))
            sample = QLabel("El veloz murciélago hindú comía feliz cardillo y kiwi.\n"
                            "¿ABCDEFGHIJKLMNÑOPQRSTUVWXYZ? ¡0123456789! «áéíóú»")
            if families:
                sample.setFont(QFont(families[0], 20))
            column.addWidget(sample, 1)
            column.addWidget(_label(f"{families[0] if families else 'Letra que no se puede mostrar'} · {size}",
                                    "muted"))
        elif low.endswith(".css"):
            overrides, whole = self.app.book.css_overrides, data.decode("utf-8", "replace")
            # Un PDF: la app rehace su hoja con Estilo, Letra y Perfil; lo propio va detrás (write_epub) y gana
            # sobre ella sin congelarla. Un EPUB de entrada: su hoja es suya, se sustituye entera
            layered = not self.app.book.origin
            code = editor.CssEdit(theme.code_colors(self.app.dark))
            reference = None
            if layered:
                original_css, current_css = "", overrides.get(path, "")  # «Restablecer»: sin CSS propio
                reference = editor.CssEdit(theme.code_colors(self.app.dark))
                reference.setPlainText(whole[:len(whole) - len(current_css)] if current_css
                                       and whole.endswith(current_css) else whole)
                reference.setReadOnly(True)
                halves = QSplitter(Qt.Orientation.Vertical)
                for caption, widget in (("CSS de la app: cambia con Estilo, Letra y Perfil (solo lectura)", reference),
                                        ("Tu CSS: va detrás del de la app y gana sobre él", code)):
                    half = QWidget()
                    half_column = QVBoxLayout(half)
                    half_column.setContentsMargins(0, 0, 0, 0)
                    half_column.addWidget(_label(caption, "muted"))
                    half_column.addWidget(widget, 1)
                    halves.addWidget(half)
                column.addWidget(halves, 1)
            else:
                original_css = whole
                current_css = overrides.get(path, original_css)
                column.addWidget(code, 1)
            code.setPlainText(current_css)
            css_errors = []
            status_btn = _button(f"{theme.ICONS['ok']} CSS válido",
                                 lambda: css_errors and code.goto_line(css_errors[0][0]), "ok")
            status_btn.setFlat(True)

            def check_css():
                css_errors[:] = editor.validate_css(code.toPlainText())
                code.set_errors(css_errors)
                if css_errors:
                    n = len(css_errors)
                    first = css_errors[0][1]
                    label = first if n == 1 else f"{convert.counted(n, 'aviso')} — {first}"
                    status_btn.setText(f"{theme.ICONS['warn']} {label}")
                    status_btn.setObjectName("warn")
                else:
                    status_btn.setText(f"{theme.ICONS['ok']} CSS válido")
                    status_btn.setObjectName("ok")
                status_btn.style().unpolish(status_btn)
                status_btn.style().polish(status_btn)

            def do_format():
                formatted = editor.format_css(code.toPlainText())
                if formatted != code.toPlainText():
                    cursor = code.textCursor()
                    cursor.select(QTextCursor.SelectionType.Document)
                    cursor.insertText(formatted)
                check_css()

            def do_reset():
                if code.toPlainText() != original_css:
                    cursor = code.textCursor()
                    cursor.select(QTextCursor.SelectionType.Document)
                    cursor.insertText(original_css)
                check_css()

            def do_save():
                text = code.toPlainText()
                errs = editor.validate_css(text)
                if errs:
                    msg = "\n".join(m for _, m in errs[:5])
                    if not messagebox.askyesno("CSS con avisos", f"Se encontraron avisos en {path}:\n\n{msg}\n\n"
                                               "¿Guardar este CSS de todos modos?", parent=win):
                        code.goto_line(errs[0][0])
                        return
                if text == original_css:
                    overrides.pop(path, None)
                else:
                    overrides[path] = text
                self.files_written = False
                self.code.classes = self.book_classes()
                self.app.save_review()
                if self.web_shown():
                    self.draw_web()
                self.app.update_preview()
                win.close()

            val_timer = QTimer(win)
            val_timer.setSingleShot(True)
            val_timer.timeout.connect(check_css)
            code.textChanged.connect(lambda: val_timer.start(180))
            fmt_btn = _button("Formatear", do_format)
            reset_btn = _button("Restablecer", do_reset)
            reset_btn.setToolTip("Vacía tu CSS: queda solo el de la app" if layered else "Vuelve al CSS original del libro")
            save_btn = _button("Guardar", do_save, "primary")
            cancel_btn = _button("Cancelar", win.close)
            column.addLayout(_row(status_btn, 1, fmt_btn, reset_btn))
            column.addWidget(_label(f"{path} · {size}", "muted"))
            column.addLayout(_row(1, save_btn, cancel_btn))
            check_css()
            win.resize(900, 650)
            win.parts = {"code": code, "status": status_btn, "format": fmt_btn, "reset": reset_btn,
                         "save": save_btn, "cancel": cancel_btn, "check": check_css, "reference": reference}
            win.show()
            self.file_view = win
            return
        else:
            text = data.decode("utf-8", "replace")
            code = editor.CodeEdit(theme.code_colors(self.app.dark))
            code.setPlainText(text)
            code.setReadOnly(True)
            column.addWidget(code, 1)
            if low.endswith((".xhtml", ".html", ".xml", ".opf", ".ncx", ".svg")):
                xml_errors = editor.validate_xml(text)
                code.set_errors(xml_errors)
                if xml_errors:
                    status_btn = _button(f"{theme.ICONS['warn']} {xml_errors[0][1]}",
                                         lambda: code.goto_line(xml_errors[0][0]), "warn")
                else:
                    status_btn = _button(f"{theme.ICONS['ok']} XML válido", lambda: None, "ok")
                status_btn.setFlat(True)
                column.addLayout(_row(status_btn, 1))
                win.parts = {"code": code, "status": status_btn}
            column.addWidget(_label(f"{path} · {size} · solo lectura", "muted"))
            win.resize(900, 650)
        column.addLayout(_row(1, _button("Cerrar", win.close, None if has_actions else "primary")))
        win.show()
        self.file_view = win

    def pictures(self, start, end):
        """Miniaturas de las ilustraciones y adornos de la sección, y el texto de los separadores escritos."""
        found = {}
        # Ya leídas y reducidas, de una vez a otra del editor (registro.log: abrir un capítulo con láminas a color
        # congelaba la ventana 1,6 s leyéndolas enteras cada vez, para verlas de 160 px de alto)
        memo = self.app.__dict__.setdefault("picture_memo", {})
        for k in range(start, end):
            block = self.app.book.blocks[k]
            if block.kind in ("image", "break") and block.image:
                ink = self.colors["ink"] if block.kind == "break" else None
                key = (hash(block.image), len(block.image), ink)
                if key not in memo:
                    image = qtk.scaled_jpeg(block.image, 1260, 3 * editor.THUMB) if ink is None else None
                    try:
                        # el adorno transparente, del color del texto: un símbolo más, no una foto con fondo blanco
                        image = image or qtk.qimage(pymupdf.Pixmap(block.image), ink)
                    except Exception:
                        continue  # imagen que MuPDF no lee: queda su marca
                    if image.height() > 3 * editor.THUMB or image.width() > 1260:  # 3 veces lo que se ve: nítida
                        image = image.scaled(1260, 3 * editor.THUMB, Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation)
                    if len(memo) > 300:
                        memo.clear()
                    memo[key] = image
                found[k] = memo[key]
            elif block.kind == "break":
                found[k] = convert._plain(block).strip() or "❖"  # «<b>※ ・ ※</b>» de un EPUB: sin etiquetas
            elif block.kind == "heading" and block.image:  # título dibujado: con el texto de ahora (traducido)
                found[f"título {k}"] = QImage.fromData(convert.title_picture(block.image, convert._plain(block)))
        return found
