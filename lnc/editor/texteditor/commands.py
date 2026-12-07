"""Acciones y diálogos de edición del texto."""

import html
import json
import re
import urllib.parse
import urllib.request

import pymupdf
import shiboken6
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QFrame,
    QInputDialog,
    QLineEdit,
    QListWidget,
    QHeaderView,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QTextEdit,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from lnc.motor import convert
from lnc.ventana import illustrations
from lnc.qt import qtk, theme
from lnc.qt.qtk import Dialog, filedialog, messagebox
from lnc.qt.qtk import button as _button, label as _label, row as _row


class CommandsMixin:
    """Aplica acciones de edición y abre sus diálogos."""

    def link_bar(self):
        """Barra para poner o quitar un enlace web en el texto elegido (Ctrl+Alt+K)."""
        bar = self.link_frame = QFrame(objectName="ribbon")
        self.link_entry = QLineEdit()
        self.link_entry.setPlaceholderText("Dirección del enlace: https://…")
        self.link_entry.setClearButtonEnabled(True)
        self.link_entry.returnPressed.connect(self.apply_link)
        self.link_info = _label("", "muted")
        # o a otro capítulo del libro: se guarda por su título y el EPUB lleva a su archivo
        self.link_chapter = QComboBox()
        self.link_chapter.setPlaceholderText("o a un capítulo…")
        self.link_chapter.setMinimumContentsLength(18)
        self.link_chapter.activated.connect(lambda n: self.apply_link(
            "lnc:cap:" + urllib.parse.quote(self.link_chapter.itemText(n))))
        close = _button("✕", lambda: (bar.hide(), self.focus_page()))
        close.setToolTip("Cerrar (Esc)")
        bar.setLayout(_row(_label("Enlace:"), self.link_entry, self.link_chapter,
                           _button("Aplicar", self.apply_link, "accent"),
                           _button("Quitar enlace", lambda: self.apply_link("")), self.link_info, 1,
                           close, margins=(10, 6, 10, 6)))
        self.escape_closes(bar, self.link_entry)
        bar.hide()
        return bar

    def show_link_bar(self, synced=False):
        if self.web_on and not synced:  # la selección de la web, a la hoja de Qt: el enlace se pone allí
            self.web_to_sheet(lambda: self.show_link_bar(True))
            return
        self.link_selection = QTextCursor(self.sheet.textCursor())  # el foco se va a la barra
        if not self.link_selection.hasSelection() and not self.sheet.link_at():
            self.link_info.setText("Elige primero el texto del enlace")
        else:
            self.link_info.setText("")
        self.link_entry.setText(self.sheet.link_at() or "https://")
        self.link_chapter.clear()
        self.link_chapter.addItems([title for title, start, _, _ in self.sections if start >= 0])
        self.link_chapter.setCurrentIndex(-1)
        self.hide_bars()
        self.link_frame.show()
        self.link_entry.setFocus()
        self.link_entry.selectAll()

    def apply_link(self, href=None):
        """Pone (o quita, con "") el enlace en lo elegido al abrir la barra. Solo direcciones web."""
        href = self.link_entry.text().strip() if href is None else href
        if href and not href.startswith("lnc:cap:") and not re.fullmatch(r"https?://[^\s\"<>]+\.[^\s\"<>]+", href):
            self.link_info.setText("La dirección debe empezar por http:// o https://")
            return
        self.sheet.setTextCursor(self.link_selection)
        self.sheet.set_link(href)
        self.link_frame.hide()
        self.back_to_page()

    def back_to_page(self):
        """Tras una barra que cambió la hoja de Qt: con la hoja web, se vuelve a cargar con el resultado."""
        if self.web_on:
            self.sheet_to_web()
        else:
            self.sheet.setFocus()

    # Barras de dividir capítulo y de aviso
    def split_bar(self):
        """Barra para partir el capítulo en el cursor: pide el título del capítulo nuevo."""
        bar = self.split_frame = QFrame(objectName="ribbon")
        self.split_entry = QLineEdit()
        self.split_entry.setPlaceholderText("Título del capítulo nuevo")
        self.split_entry.returnPressed.connect(self.apply_split)
        self.split_info = _label("", "muted")
        close = _button("✕", lambda: (bar.hide(), self.focus_page()))
        close.setToolTip("Cerrar (Esc)")
        bar.setLayout(_row(_label("Capítulo nuevo desde el cursor:"), self.split_entry,
                           _button("Dividir", self.apply_split, "accent"), self.split_info, 1,
                           close, margins=(10, 6, 10, 6)))
        self.escape_closes(bar, self.split_entry)
        bar.hide()
        return bar

    def show_split_bar(self, synced=False):
        if self.web_on and not synced:
            self.web_to_sheet(lambda: self.show_split_bar(True))
            return
        self.split_cursor = QTextCursor(self.sheet.textCursor())  # el foco se va a la barra
        self.split_info.setText("")
        self.split_entry.clear()
        self.hide_bars()
        self.split_frame.show()
        self.split_entry.setFocus()

    def apply_split(self):
        self.sheet.setTextCursor(self.split_cursor)
        if not self.split_entry.text().strip():
            self.split_info.setText("Escribe el título del capítulo nuevo")
            return
        if not self.sheet.split_chapter(self.split_entry.text()):
            self.split_info.setText("Pon el cursor en un párrafo de texto, no en un título ni una ilustración")
            return
        self.split_frame.hide()
        self.tell("Capítulo nuevo: al aceptar sale en la lista · Ctrl+Z para deshacer")
        self.back_to_page()

    # Símbolos, revisado, cifras
    def fix_typography(self):
        n = self.sheet.fix_typography()
        self.tell(f"Tipografía corregida en {convert.counted(n, 'párrafo')} · Ctrl+Z para deshacer" if n
                          else "La tipografía ya estaba bien")

    def insert_image(self):
        """Imagen de un archivo tras el párrafo del cursor: al aceptar, una ilustración nueva del libro."""
        path = filedialog.askopenfilename(filetypes=illustrations.IMAGE_TYPES, parent=self.win)
        if not path:
            return
        try:
            self.sheet.insert_picture(convert.load_cover(path))
        except ValueError as e:
            messagebox.showerror("Error", str(e), parent=self.win)

    def page_as_image(self):
        """La página del original que muestra el panel, como imagen tras el párrafo del cursor: créditos, saludos
        del grupo o carteles que como texto se pierden. El texto de esa página se queda: se borra a mano si sobra."""
        doc = self.app.pdf_doc
        if not doc or not 0 <= self.page < doc.page_count:
            messagebox.showinfo("Página como imagen", "No hay ninguna página del original a la vista.", parent=self.win)
            return
        page = doc[self.page]
        zoom = min(4.0, 1600 / max(page.rect.width, page.rect.height))  # lado mayor ~1600 px, como «Reducir imágenes»
        data = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("jpg", jpg_quality=88)
        self.sheet.insert_picture(data)
        self.tell(f"Página {self.page + 1} del original insertada como imagen")

    def change_picture(self, k, parent=None):
        """Cambia la ilustración del bloque k por un archivo (App.replace_image) y la hoja la muestra ya. True si
        cambió."""
        if not self.app.replace_image(k, parent=parent or self.win):
            return False
        self.refresh_illustration(k)
        return True

    def paste_plain_web(self):
        """Solo se manda a Chromium el texto, aunque el portapapeles también tenga HTML."""
        text = QApplication.clipboard().text()
        if text.strip():
            self.web.call("cmd", "insertText", text)
        else:
            QApplication.beep()

    def do(self, name, *args):
        """Una acción de la cinta en la hoja a la vista: la de Qt o la web (WEB_ACTIONS); lo que la web aún no hace
        se dice en la barra de abajo."""
        if self.leaving is not None:
            # recién pulsada la hoja, aún llega lo de la web: a Chromium, un Ctrl+Z no llegaba a la hoja o volvía tarde
            # y deshacía fuera de orden
            self.leaving.append((name, args))
            return None
        if self.code.isVisible() and name == "paste_plain" and not self.web_on:  # en el código a la vista, no en
            self.code.insertPlainText(QApplication.clipboard().text())       # la hoja oculta
            return None
        if self.code.isVisible() and name in ("undo", "redo") and not self.web_on:  # el deshacer del código
            done = getattr(self.code, name)()
            # con el foco en el botón, textChanged no lo pasaba a la hoja: lo deshecho seguía en ella
            self.later("codelive", 30, self.apply_code_live)
            return done
        if name in ("undo", "redo") and not self.web_on and self.book_wide():
            return self.book_step(name == "redo")
        if not self.web_on:
            return getattr(self.sheet, name)(*args)
        call = self.web.call
        actions = {
            "toggle_bold": lambda: call("cmd", "bold"), "toggle_italic": lambda: call("cmd", "italic"),
            "toggle_underline": lambda: call("cmd", "underline"), "toggle_strike": lambda: call("cmd", "strikeThrough"),
            "toggle_sup": lambda: call("cmd", "superscript"), "toggle_sub": lambda: call("cmd", "subscript"),
            "clear_format": lambda: call("cmd", "removeFormat"), "insert_line_break": lambda: call("cmd", "insertLineBreak"),
            "undo": lambda: self.web_undo(False), "redo": lambda: self.web_undo(True),
            "paste_plain": self.paste_plain_web,
            "insert_symbol": lambda text: call("cmd", "insertText", text),
            "wrap": lambda a, b: call("wrap", a, b),
            "insert_note": lambda: call("cmd", "insertText", "[Nota: ]"),
            "set_color": lambda color: call("css", "foreColor", QColor(color).name() if color is not None else "inherit"),
            "set_family": lambda family: call("css", "fontName", family or "inherit"),
            "grow_font": lambda step: call("size", "1.2" if step > 0 else "0.83"),
        }
        # Alineación nativa en Chromium (entra en su deshacer); en listas (<li>) sigue por on_sheet porque Qt saca de la lista
        if self.web_state.get("tag") != "li":
            actions.update({
                "toggle_center": lambda: self.web_align("center", True),
                "toggle_right": lambda: self.web_align("right", True),
                "set_align": lambda how: self.web_align(how or "left", False),
                "toggle_justify": lambda: self.web_align("justify", True),
            })
        # Resaltado y monoespaciada nativos, como color y letra; quitarlos (también un <mark> del libro) va por on_sheet
        if name == "set_highlight" and args and args[0] is not None:
            actions["set_highlight"] = lambda color: call("css", "hiliteColor", QColor(color).name())
        if name == "toggle_mono" and not self.web_state.get("mono"):
            actions["toggle_mono"] = lambda: call("mono", done=lambda r: r == "sheet" and self.on_sheet(self.sheet.toggle_mono))
        # Lo demás en la hoja de Qt: versalitas, recuadro, lista, unir, separador, mayúsculas, estilo y sangría
        if name not in actions:
            self.on_sheet(lambda: getattr(self.sheet, name)(*args))
            return None
        if self.web_busy:  # un on_sheet previo está recargando la web: se encola para aplicarla con su selección
            self.web_queue.append((name, args))
            return None
        actions[name](*args)
        self.web.setFocus()
        return None

    def table_dialog(self, existing=None, synced=False):
        """Editor visual de tablas: crea una tabla nueva o edita la tabla donde está el cursor, con cuadrícula
        interactiva, plantillas de novela ligera, cabecera y orden de filas."""
        if self.web_on and not existing and not synced:  # el cursor de la web, a la hoja de Qt: así ve su tabla
            self.web_to_sheet(lambda: self.table_dialog(synced=True))
            return
        found = existing or self.sheet.table_at()
        win = Dialog(self.win)
        win.setWindowTitle("Editar tabla" if found else "Tabla")
        win.resize(*theme.DIALOG["l"])
        colors = theme.colors(self.app.dark)
        TEMPLATES = {
            "Personalizada": None,
            "Pantalla de estado": (True, [["Atributo", "Valor"], ["Nombre", ""], ["Nivel", "1"], ["HP / MP", "100 / 50"]]),
            "Ficha de personaje": (True, [["Campo", "Detalle"], ["Nombre", ""], ["Título / Clase", ""], ["Habilidades", ""]]),
            "Habilidades": (True, [["Habilidad", "Nivel", "Efecto"], ["", "1", ""], ["", "1", ""]]),
        }
        init_rows = found[2] if found else [["Columna 1", "Columna 2"], ["Celda 1", "Celda 2"], ["Celda 1", "Celda 2"]]
        init_head = found[3] if found else True
        columns, rows = QSpinBox(), QSpinBox()
        columns.setRange(1, 8)
        rows.setRange(1, 40)
        head = QCheckBox("Primera fila de cabecera")
        head.setChecked(init_head)
        template = QComboBox()
        template.addItems(list(TEMPLATES))
        grid = QTableWidget(len(init_rows), max(1, len(init_rows[0])))
        grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        grid.setAlternatingRowColors(True)
        grid.setStyleSheet(f"QTableWidget {{ gridline-color: {colors['line']}; }}")  # el tema las esconde

        def style_header():
            bold = QFont(grid.font())
            bold.setBold(True)
            normal = QFont(grid.font())
            tint = QColor(colors["sel"])
            clear = QColor(Qt.GlobalColor.transparent)
            for c in range(grid.columnCount()):
                item = grid.item(0, c)
                if item is None:
                    item = QTableWidgetItem("")
                    grid.setItem(0, c, item)
                item.setFont(bold if head.isChecked() else normal)
                item.setBackground(tint if head.isChecked() else clear)

        def load_grid(data, has_head):
            grid.blockSignals(True)
            cols = max(1, max((len(r) for r in data), default=2))
            grid.setRowCount(len(data))
            grid.setColumnCount(cols)
            for r, row_vals in enumerate(data):
                for c in range(cols):
                    grid.setItem(r, c, QTableWidgetItem(row_vals[c] if c < len(row_vals) else ""))
            grid.blockSignals(False)
            columns.blockSignals(True)
            rows.blockSignals(True)
            columns.setValue(cols)
            rows.setValue(len(data))
            columns.blockSignals(False)
            rows.blockSignals(False)
            head.setChecked(has_head)
            style_header()

        def read_grid():
            return [[(grid.item(r, c).text() if grid.item(r, c) else "") for c in range(grid.columnCount())]
                    for r in range(grid.rowCount())]

        def resize_grid():
            r_target, c_target = rows.value(), columns.value()
            old_r, old_c = grid.rowCount(), grid.columnCount()
            grid.setRowCount(r_target)
            grid.setColumnCount(c_target)
            for r in range(r_target):
                for c in range(c_target):
                    if grid.item(r, c) is None:
                        grid.setItem(r, c, QTableWidgetItem(
                            f"Columna {c + 1}" if r == 0 and head.isChecked() and c >= old_c else ""))
            if old_r == 0 or r_target > 0:
                style_header()

        def add_row():
            if grid.rowCount() >= 40:
                return
            at = grid.currentRow() + 1 if grid.currentRow() >= 0 else grid.rowCount()
            grid.insertRow(at)
            for c in range(grid.columnCount()):
                grid.setItem(at, c, QTableWidgetItem(""))
            rows.blockSignals(True)
            rows.setValue(grid.rowCount())
            rows.blockSignals(False)
            style_header()
            grid.setCurrentCell(at, max(0, grid.currentColumn()))

        def del_row():
            if grid.rowCount() <= 1:
                return
            at = grid.currentRow() if grid.currentRow() >= 0 else grid.rowCount() - 1
            grid.removeRow(at)
            rows.blockSignals(True)
            rows.setValue(grid.rowCount())
            rows.blockSignals(False)
            style_header()

        def add_col():
            if grid.columnCount() >= 8:
                return
            at = grid.currentColumn() + 1 if grid.currentColumn() >= 0 else grid.columnCount()
            grid.insertColumn(at)
            for r in range(grid.rowCount()):
                grid.setItem(r, at, QTableWidgetItem(f"Columna {at + 1}" if r == 0 and head.isChecked() else ""))
            columns.blockSignals(True)
            columns.setValue(grid.columnCount())
            columns.blockSignals(False)
            style_header()

        def del_col():
            if grid.columnCount() <= 1:
                return
            at = grid.currentColumn() if grid.currentColumn() >= 0 else grid.columnCount() - 1
            grid.removeColumn(at)
            columns.blockSignals(True)
            columns.setValue(grid.columnCount())
            columns.blockSignals(False)
            style_header()

        def move_row(delta):
            r = grid.currentRow()
            target = r + delta
            if r < 0 or not 0 <= target < grid.rowCount():
                return
            for c in range(grid.columnCount()):
                a = grid.item(r, c).text() if grid.item(r, c) else ""
                b = grid.item(target, c).text() if grid.item(target, c) else ""
                grid.setItem(r, c, QTableWidgetItem(b))
                grid.setItem(target, c, QTableWidgetItem(a))
            style_header()
            grid.setCurrentCell(target, max(0, grid.currentColumn()))

        def apply_template(name):
            chosen = TEMPLATES.get(name)
            if chosen:
                load_grid(chosen[1], chosen[0])

        def wrap_cells(tag):
            """Negrita o cursiva en las celdas elegidas; si ya la tienen entera, se la quita."""
            opening, closing = f"<{tag}>", f"</{tag}>"
            for item in grid.selectedItems() or [grid.currentItem()]:
                if item is None:
                    continue
                text = item.text()
                wrapped = text.startswith(opening) and text.endswith(closing)
                item.setText(text[len(opening):-len(closing)] if wrapped else opening + text + closing)
            style_header()

        columns.valueChanged.connect(lambda _: resize_grid())
        rows.valueChanged.connect(lambda _: resize_grid())
        head.toggled.connect(lambda _: style_header())
        template.currentTextChanged.connect(apply_template)
        load_grid(init_rows, init_head)

        add_r_btn, del_r_btn = _button("+", add_row), _button("−", del_row)
        add_c_btn, del_c_btn = _button("+", add_col), _button("−", del_col)
        up_btn, down_btn = _button("↑", lambda: move_row(-1)), _button("↓", lambda: move_row(1))
        bold_btn, italic_btn = _button("N", lambda: wrap_cells("b")), _button("C", lambda: wrap_cells("i"))
        bold_btn.setStyleSheet("font-weight: bold")
        italic_btn.setStyleSheet("font-style: italic")
        for btn, tip_text in ((add_r_btn, "Añadir una fila bajo la elegida"), (del_r_btn, "Quitar la fila elegida"),
                              (up_btn, "Subir la fila elegida"), (down_btn, "Bajar la fila elegida"),
                              (add_c_btn, "Añadir una columna tras la elegida"),
                              (del_c_btn, "Quitar la columna elegida"),
                              (bold_btn, "Negrita en las celdas elegidas (otra vez la quita)"),
                              (italic_btn, "Cursiva en las celdas elegidas (otra vez la quita)")):
            btn.setToolTip(tip_text)
        ok = _button("Aplicar" if found else "Insertar", win.accept, "primary")
        cancel = _button("Cancelar", win.reject)
        removed = {"yes": False}

        def remove_table():
            removed["yes"] = True
            win.accept()

        def sep():
            line = QFrame(objectName="sep")
            line.setFixedWidth(1)
            return line

        # Vista previa: las filas como las escribe el EPUB (table_row) con su CSS, entre los párrafos de alrededor
        cursor_block = self.sheet.textCursor().block()
        before, after = (found[0].previous(), found[1].next()) if found else (cursor_block, cursor_block.next())

        def around(block):
            text = block.text().replace("￼", "").strip() if block.isValid() else ""  # sin las ilustraciones
            return html.escape(text if len(text) <= 240 else text[:240].rstrip() + "…")

        preview = QTextBrowser()
        preview.setOpenLinks(False)
        # página clara, como un lector, también con el tema oscuro
        preview.setStyleSheet(f"QTextBrowser {{ background: #ffffff; color: #1a1a1a; border: 1px solid {colors['line']}; "
                              "border-radius: 8px; }")
        preview.document().setDocumentMargin(22)
        preview.document().setDefaultStyleSheet(
            "body { font-family: Georgia, serif; color: #1a1a1a; }"
            "p { text-indent: 1.5em; text-align: justify; margin: 0.6em 0; color: #9a9a9a; }"
            "td, th { text-align: left; vertical-align: top; }")
        context = {"before": around(before), "after": around(after)}

        def render():
            data, has_head = read_grid(), head.isChecked()
            width = 100 // max(1, grid.columnCount())
            # Las filas del EPUB (una tabla de ancho fijo cada una) en una sola tabla: Qt deja hueco entre tablas y no
            # lee las reglas de table.tabla (BASE_CSS), que van como atributos con sus mismos valores
            cells = "".join(re.search(r"<tr>.*</tr>", convert.table_row(
                " | ".join(re.sub(r"\s*\|\s*", " / ", c.replace("\n", " ").strip()) for c in row), has_head and n == 0
            ))[0] for n, row in enumerate(data))
            body = ('<table width="100%" border="1" cellspacing="0" cellpadding="4" style="border-collapse: collapse; '
                    f'border-color: #888888; border-style: solid;">{cells}</table>'
                    ).replace("<td>", f'<td width="{width}%">').replace("<th>", f'<th width="{width}%" bgcolor="#eeeeee">')
            bar = preview.verticalScrollBar().value()
            preview.setHtml(f"<p>{context['before']}</p>" * bool(context["before"]) + body
                            + f"<p>{context['after']}</p>" * bool(context["after"]))
            preview.verticalScrollBar().setValue(bar)

        redraw = QTimer(win, singleShot=True, interval=0)  # muchos cambios seguidos, un solo repintado
        redraw.timeout.connect(render)
        model = grid.model()
        for signal in (model.dataChanged, model.rowsInserted, model.rowsRemoved, model.columnsInserted,
                       model.columnsRemoved, model.modelReset, head.toggled):
            # al cerrar, la cuadrícula se vacía cuando el temporizador ya no existe
            signal.connect(lambda *_: shiboken6.isValid(redraw) and redraw.start())

        controls = QWidget()
        left = QVBoxLayout(controls)
        left.setContentsMargins(0, 0, 0, 0)
        left.addLayout(_row(_label("Filas", "muted"), add_r_btn, del_r_btn, up_btn, down_btn, sep(),
                            _label("Columnas", "muted"), add_c_btn, del_c_btn, sep(), bold_btn, italic_btn, 1))
        left.addWidget(grid, 1)
        tip = _label("Doble clic o Tab para escribir en las celdas. Admite <i>cursiva</i> y <b>negrita</b>.", "muted")
        tip.setTextFormat(Qt.TextFormat.PlainText)
        tip.setWordWrap(True)
        left.addWidget(tip)
        shown = QWidget()
        right = QVBoxLayout(shown)
        right.setContentsMargins(0, 0, 0, 0)
        right.addWidget(_label("Vista previa en el EPUB", "section"))
        right.addWidget(preview, 1)
        hint = _label("En gris, los párrafos de alrededor. El tamaño de letra lo pone el lector.", "muted")
        hint.setWordWrap(True)
        right.addWidget(hint)
        split = QSplitter(Qt.Orientation.Horizontal)
        split.addWidget(controls)
        split.addWidget(shown)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 3)
        split.setChildrenCollapsible(False)

        column = QVBoxLayout(win)
        column.setSpacing(10)
        column.addLayout(_row(_label("Plantilla:"), template, sep(), _label("Columnas:"), columns,
                              _label("Filas:"), rows, sep(), head, 1))
        column.addWidget(split, 1)
        if found:
            drop_btn = _button("Quitar tabla", remove_table, "warn")
            column.addLayout(_row(drop_btn, 1, ok, cancel))
        else:
            drop_btn = None
            column.addLayout(_row(1, ok, cancel))
        win.parts = {"table": grid, "columns": columns, "rows": rows, "head": head, "template": template,
                     "add_row": add_row, "del_row": del_row, "add_col": add_col, "del_col": del_col,
                     "move_up": lambda: move_row(-1), "move_down": lambda: move_row(1), "read": read_grid,
                     "bold": lambda: wrap_cells("b"), "italic": lambda: wrap_cells("i"), "preview": preview,
                     "render": render, "ok": ok, "cancel": cancel, "remove": drop_btn}
        render()
        self.table_window = win
        if win.exec():
            if removed["yes"] and found:
                self.on_sheet(lambda: self.sheet.delete_table(found[:2]))
            else:
                data, has_head = read_grid(), head.isChecked()
                self.on_sheet(lambda: self.sheet.set_table(data, head=has_head, replace=found[:2] if found else None))

    def note_dialog(self, note=None):
        """Nota al pie en un cuadro: nueva en el cursor o, con el cursor en una (o note), la de ahí. En la hoja va como
        «[Nota: …]»; en el EPUB, nota emergente."""
        def ask():
            here = note or self.sheet.note_at(self.sheet.textCursor().position())
            text, ok = QInputDialog.getMultiLineText(
                self.win, "Nota al pie", "Texto de la nota (en el EPUB sale al tocar su llamada; vacío la quita):",
                here[2] if here else "")
            if ok and (text.strip() or here):
                return lambda: self.sheet.set_note(text, here[:2] if here else None)
            return None
        self.ask_on_sheet(ask)

    def hidden_title_dialog(self):
        """«Título oculto…»: el nombre del capítulo nuevo (el del de ahora, para empezar) y va antes del cursor."""
        def run():
            if not self.current or self.current[0] < 0:  # «Contenido», la lista de capítulos: solo se renombra
                self.tell("El título oculto va en un capítulo del libro, no en «Contenido»")
                return
            row = next((s for s in self.sections if s[1:3] == self.current), None)
            name, ok = QInputDialog.getText(self.win, "Título oculto", "Nombre del capítulo en el índice (no se ve "
                                            "en la página):", text=row[0] if row and row[1] >= 0 else "")
            if ok and name.strip():
                self.sheet.insert_hidden_title(" ".join(name.split()))
        self.on_sheet(run)

    def add_ruby(self, position=None):
        """Furigana: la lectura encima del texto elegido (o de lo que se escriba). Con el cursor en uno (o en
        position), cambia su lectura o, vacía, lo quita y deja el texto base, como Nota… y Tabla…."""
        def ask():
            cursor = self.sheet.textCursor()
            at = cursor.selectionStart() if position is None else position
            here = self.sheet.ruby_at(at)
            if here and cursor.selectionEnd() > here[1] and position is None:  # elegido más que ese furigana
                here = None
            if here:
                reading, ok = QInputDialog.getText(
                    self.win, "Furigana", f"Lectura de «{here[2]}» (vacía quita el furigana y deja el texto):",
                    text=here[3])
                if ok and reading.strip() != here[3]:
                    return lambda: self.sheet.set_ruby(at, reading.strip())
                return None
            base = cursor.selectedText().strip() if cursor.hasSelection() else ""
            if not base:
                base, ok = QInputDialog.getText(self.win, "Furigana", "Texto (el nombre o la palabra):")
                if not ok or not base.strip():
                    return None
            reading, ok = QInputDialog.getText(self.win, "Furigana", f"Lectura de «{base}» (sale pequeña encima):")
            if ok and reading.strip():
                return lambda: self.sheet.insert_ruby(base.strip(), reading.strip())
            return None
        self.ask_on_sheet(ask)  # con la hoja web, sobre su selección llevada a la hoja de Qt

    # Copiar formato (brocha, Ctrl+Mayús+C / Ctrl+Mayús+V)
    def arm_painter(self, mode):
        """Activa la brocha de copiar formato: 'once' (una aplicación) o 'locked' (hasta Esc o nuevo clic)."""
        self.painter_mode = mode
        if hasattr(self, "format_painter_btn") and shiboken6.isValid(self.format_painter_btn):
            self.format_painter_btn.setChecked(True)
        if hasattr(self, "sheet") and shiboken6.isValid(self.sheet):
            self.sheet.viewport().setCursor(Qt.CursorShape.PointingHandCursor)

    def disarm_painter(self):
        """Desactiva la brocha de copiar formato y devuelve el cursor normal a la hoja."""
        self.painter_mode = None
        if hasattr(self, "format_painter_btn") and shiboken6.isValid(self.format_painter_btn):
            self.format_painter_btn.setChecked(False)
        if hasattr(self, "sheet") and shiboken6.isValid(self.sheet):
            self.sheet.viewport().setCursor(Qt.CursorShape.IBeamCursor)

    def copy_format_action(self, arm=None, web_hint=False):
        """Copia el formato del cursor (hoja Qt o web vía on_sheet) y opcionalmente arma la brocha."""
        def run():
            self.painter_format = self.sheet.copy_format()
            if arm and not self.web_on:
                self.arm_painter(arm)
            if web_hint:
                self.tell("Formato copiado: elige el texto y pulsa Ctrl+Mayús+V")
            else:
                self.tell("Formato copiado · Esc para desactivar" if arm == "locked" else "Formato copiado")
        self.on_sheet(run)

    def paste_format_action(self):
        """Aplica el formato copiado a la selección o al párrafo del cursor (hoja Qt o web vía on_sheet)."""
        if not self.painter_format:
            self.tell("Copia primero un formato (Ctrl+Mayús+C)")
            return

        def run():
            if self.sheet.paste_format(self.painter_format):
                self.tell("Formato aplicado · Ctrl+Z para deshacer")
                self.update_tools()
        self.on_sheet(run)

    def click_format_painter(self):
        """Clic en «Copiar formato»: en la hoja Qt copia y arma para una aplicación (o la desactiva); en la hoja web
        solo copia porque Chromium no notifica al soltar el ratón."""
        if self.web_on:
            self.disarm_painter()
            self.copy_format_action(arm=None, web_hint=True)
            return
        if self.painter_mode is not None:
            self.disarm_painter()
            self.tell("Copiar formato desactivado")
        else:
            self.copy_format_action(arm="once")

    def double_click_format_painter(self):
        """Doble clic en «Copiar formato»: deja la brocha fija hasta Esc o volver a pulsar (en la web solo copia)."""
        if self.web_on:
            self.disarm_painter()
            self.copy_format_action(arm=None, web_hint=True)
            return
        if self.painter_format is None or self.painter_mode != "once":
            self.copy_format_action(arm="locked")
        else:
            self.arm_painter("locked")
            self.tell("Formato copiado · Esc para desactivar")

    def on_sheet_release(self):
        """Al soltar el ratón en la hoja con la brocha armada, aplica el formato y desarma si era de un uso."""
        if self.painter_mode is None or self.web_on:
            return
        mode = self.painter_mode
        if self.painter_format and self.sheet.paste_format(self.painter_format):
            self.tell("Formato aplicado · Ctrl+Z para deshacer")
            self.update_tools()
        if mode == "once":
            self.disarm_painter()

    # Fragmentos reutilizables de la serie
    def fill_snippets_menu(self):
        """Rellena Insertar → Fragmentos con los guardados en la serie al abrirse el menú."""
        menu = self.snippets_menu
        menu.clear()
        snippets = getattr(self.app, "snippets", None) or []
        if snippets:
            for item in snippets:
                name = item["name"]
                lines = list(item["lines"])
                menu.addAction(name, lambda ls=lines, n=name: (
                    self.drop_ribbon(), self.insert_snippet_action(ls, n), self.focus_page(), self.update_tools()))
        else:
            empty = menu.addAction("Sin fragmentos: elige texto y guárdalo")
            empty.setEnabled(False)
        menu.addSeparator()
        menu.addAction("Guardar selección como fragmento…", lambda: (
            self.drop_ribbon(), self.save_snippet_dialog(), self.focus_page(), self.update_tools()))
        menu.addAction("Administrar fragmentos…", lambda: (
            self.drop_ribbon(), self.manage_snippets_dialog(), self.focus_page(), self.update_tools()))

    def insert_snippet_action(self, lines, name=""):
        """Inserta un fragmento tras el párrafo del cursor (en la hoja web, a través de on_sheet)."""
        def run():
            if self.sheet.insert_snippet(lines):
                self.tell(f"Fragmento «{name}» insertado · Ctrl+Z para deshacer" if name
                          else "Fragmento insertado · Ctrl+Z para deshacer")
                self.update_tools()
        self.on_sheet(run)

    @staticmethod
    def _clean_snippet_lines(raw_lines):
        """Quita marcas de ilustración/separador ([Ilustración N], [Separador N], [Imagen …]) que dependen del tomo."""
        clean, dropped = [], False
        for line in raw_lines:
            bare = line.strip()
            if convert.TOKEN.fullmatch(bare) or convert.PICTURE.fullmatch(bare):
                dropped = True
                continue
            stripped = convert.PICTURE.sub("", convert.TOKEN.sub("", line))
            if stripped != line:
                dropped = True
            prefix, body = convert.split_prefix(stripped)
            if not body.strip():
                continue
            clean.append(f"{prefix}{body.strip()}" if prefix else body.strip())
        return clean, dropped

    def save_snippet_dialog(self, synced=False):
        """Guarda los párrafos elegidos como un fragmento de la serie, excluyendo ilustraciones y objetos del tomo."""
        if self.web_on and not synced:
            self.web_to_sheet(lambda: self.save_snippet_dialog(True))
            return
        raw_lines = self.sheet.selected_lines()
        if not raw_lines:
            self.tell("Elige primero el texto que quieres guardar como fragmento")
            return
        lines, dropped = self._clean_snippet_lines(raw_lines)
        if not lines:
            self.tell("Las ilustraciones no se guardan en los fragmentos")
            return
        name = qtk.ask_line(self.win, "Guardar fragmento", "Nombre del fragmento:")
        if not name or not name.strip():
            return
        name = name.strip()
        snippets = self.app.snippets
        existing = next((s for s in snippets if s["name"] == name), None)
        if existing is not None:
            existing["lines"] = lines
        else:
            snippets.append({"name": name, "lines": lines})
        self.app.save_review()
        self.fill_snippets_menu()
        if dropped:
            self.tell(f"Fragmento «{name}» guardado · Las ilustraciones no se guardan en los fragmentos")
        else:
            self.tell(f"Fragmento «{name}» guardado en la serie")

    def manage_snippets_dialog(self):
        """Cuadro para renombrar, borrar y reordenar los fragmentos de la serie."""
        win = Dialog(self.win)
        win.setWindowTitle("Administrar fragmentos")
        win.resize(*theme.DIALOG["m"])
        listing = QListWidget()
        preview = QTextEdit()
        preview.setReadOnly(True)
        preview.setPlaceholderText("Vista previa del fragmento seleccionado")
        rename_btn = _button("Renombrar…", lambda: rename())
        delete_btn = _button("Borrar", lambda: delete(), "warn")
        up_btn = _button("Subir", lambda: move(-1))
        down_btn = _button("Bajar", lambda: move(1))
        close_btn = _button("Cerrar", win.accept, "primary")

        def sync_buttons():
            row = listing.currentRow()
            count = listing.count()
            has = 0 <= row < count
            rename_btn.setEnabled(has)
            delete_btn.setEnabled(has)
            up_btn.setEnabled(has and row > 0)
            down_btn.setEnabled(has and row < count - 1)
            preview.setPlainText("\n\n".join(self.app.snippets[row]["lines"]) if has else "")

        def fill(select=None):
            listing.clear()
            for item in self.app.snippets:
                listing.addItem(item["name"])
            if listing.count():
                idx = 0 if select is None else max(0, min(select, listing.count() - 1))
                listing.setCurrentRow(idx)
            sync_buttons()

        def persist(select=None):
            self.app.save_review()
            self.fill_snippets_menu()
            fill(select)

        def rename(new_name=None):
            row = listing.currentRow()
            if not 0 <= row < len(self.app.snippets):
                return
            if new_name is None:
                new_name = qtk.ask_line(win, "Renombrar fragmento", "Nuevo nombre:", self.app.snippets[row]["name"])
            if new_name and new_name.strip():
                self.app.snippets[row]["name"] = new_name.strip()
                persist(row)

        def delete():
            row = listing.currentRow()
            if not 0 <= row < len(self.app.snippets):
                return
            self.app.snippets.pop(row)
            persist(row)

        def move(delta):
            row = listing.currentRow()
            target = row + delta
            if not (0 <= row < len(self.app.snippets) and 0 <= target < len(self.app.snippets)):
                return
            self.app.snippets[row], self.app.snippets[target] = self.app.snippets[target], self.app.snippets[row]
            persist(target)

        listing.currentRowChanged.connect(lambda _: sync_buttons())
        column = QVBoxLayout(win)
        column.addWidget(_label("Fragmentos guardados en esta serie (disponibles en todos sus tomos):", "muted"))
        column.addWidget(listing, 2)
        column.addWidget(_label("Contenido (texto con etiquetas):", "muted"))
        column.addWidget(preview, 1)
        column.addLayout(_row(rename_btn, delete_btn, up_btn, down_btn, 1, close_btn))
        fill()
        win.parts = {"list": listing, "preview": preview, "rename": rename_btn, "delete": delete_btn,
                     "up": up_btn, "down": down_btn, "close": close_btn, "fill": fill,
                     "rename_fn": rename, "delete_fn": delete, "move": move}
        self.snippets_window = win
        win.exec()
