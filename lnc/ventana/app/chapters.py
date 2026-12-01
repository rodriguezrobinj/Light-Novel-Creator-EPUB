"""Mantiene la lista de capítulos y sus operaciones de edición."""

from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QLineEdit, QListWidget, QListWidgetItem
from lnc.motor import convert
from lnc.qt import qtk, theme
from lnc.qt.qtk import button as _button, row as _row
from lnc.ventana.rows import CUT, DROPPED, IMG, OFF, ON, SEP, title_text as _title_text
from .constants import CONTENTS, COVER, IMAGE_NEXT, KIND_TAG, NEXT, WIDE_NEXT


def _block_title(block):
    """El nombre de la fila de un título: el del índice del EPUB de entrada o su texto, sin etiquetas."""
    return block.title or _title_text(block.html)


class ChapterMixin:
    """Gestiona las filas, tipos, títulos y posiciones de los capítulos."""

    def fit_tree_columns(self):
        """En ventanas estrechas oculta «Lectura» para que los títulos de capítulos sigan leyéndose."""
        narrow = self.left_pane.width() > 0 and self.left_pane.width() < 420
        if self.tree.isColumnHidden(2) != narrow:
            self.tree.setColumnHidden(2, narrow)

    def row_state(self, item):
        return item, self.tree.set(item, "inc"), self.tree.set(item, "title")

    def set_kind(self, item, kind):
        self.remember([self.row_state(item)])
        self.tree.set(item, "inc", kind)
        self.tree.item(item, tags=(KIND_TAG[kind],))

    def link_rows(self):
        """Columna Tipo: una flecha baja de cada capítulo a las filas que van dentro de él en el EPUB
        (subtítulos, ilustraciones, separadores), hasta el siguiente capítulo."""
        shapes, group = {}, []
        for i in self.tree.get_children() + ("",):  # "": cierra el último grupo
            if not i or self.tree.set(i, "inc") == ON:
                if len(group) > 1:
                    shapes.update(dict.fromkeys(group[1:], "mid"))
                    shapes[group[0]], shapes[group[-1]] = "root", "last"
                group = [i]
            elif group:
                group.append(i)
        self.tree.link(shapes, "inc")

    def cycle(self, item):
        """Orden de tipos de una fila al hacer clic: título, ilustración o ilustración doble."""
        if self.is_break(item):
            return {}
        if not self.is_image(item):
            return NEXT
        return WIDE_NEXT if item in self.wide else IMAGE_NEXT

    def fill_tree(self, rows):
        """Llena la lista con los títulos e ilustraciones del libro, en su orden. rows: {fila: (tipo,
        título)} de las que ya tienen tipo; las demás salen como las dejó el análisis: los capítulos
        detectados como capítulo, los demás títulos ("El lado de…") como subtítulo, y las ilustraciones
        descartadas por el análisis (fondos de título, imágenes dentro del texto) como "Descartada"."""
        self.tree.delete(*self.tree.get_children())
        self.tree.pin(COVER, ("Portada", "Portada", "", self.cover_cell(), ""), ("image",))
        self.contents_row()
        blocks = self.book.blocks
        chapters = set(self.book.candidates)
        self.wide = {str(i) for i, b in enumerate(blocks) if b.kind == "image" and b.image and convert.is_wide(b.image)}
        heads = [i for i, b in enumerate(blocks) if b.kind == "heading"]
        on = {k for k in heads if rows.get(str(k), [ON if k in chapters else OFF])[0] == ON}
        # Un capítulo se lee con sus subtítulos: sus minutos llegan hasta el siguiente capítulo
        minutes = {k: convert.reading_minutes(blocks[k + 1:next((j for j in heads if j > k and (j in on or k not in on)),
                                                                len(blocks))]) for k in heads}
        for i, block in enumerate(blocks):
            if block.kind == "heading":
                # el nombre del índice del EPUB de entrada; si no, el texto del título
                mark, title = (ON if i in chapters else OFF), _block_title(block)
            elif block.kind == "image":
                double = " doble" if str(i) in self.wide else ""
                mark, title = (IMG if block.keep else DROPPED), f"Ilustración{double} · página {block.page}"
            elif block.kind == "break" and not convert.is_rule(block):  # separador de escena: su símbolo
                symbol = convert._plain(block).strip() or ("Adorno" if block.image else "Separador")
                mark, title = SEP, f"{symbol} · página {block.page}"
            else:
                continue
            mark, title, *done = rows.get(str(i), (mark, title))
            if block.kind == "heading":  # revisiones de antes guardaron «<b>…» como título
                title = _title_text(title)
            reading = f"{minutes[i]} min" if minutes.get(i) else ""
            self.tree.insert("", "end", iid=str(i), values=(mark, title, reading, block.page, done[0] if done else ""),
                             tags=(KIND_TAG[mark],))
        self.update_reviewed()
        self.update_quality()

    def is_image(self, item):
        return self.book is not None and self.book.blocks[int(item)].kind == "image"

    def is_title(self, item):
        return self.book is not None and self.book.blocks[int(item)].kind == "heading"

    def is_break(self, item):
        """Fila de un separador de escena del texto: solo se ve; se cambia con «Editar texto…»."""
        return self.book is not None and self.book.blocks[int(item)].kind == "break"

    def on_click(self, event):
        item = self.tree.identify_row(event.y)
        column = self.tree.identify_column(event.x)
        if column == "#1" and self.tree.identify_row(event.y, pinned=True) == CONTENTS:  # como la casilla «Índice»
            self.contents_var.set(not self.contents_var.get())
        if item and column == "#1" and self.tree.set(item, "inc") in self.cycle(item):
            kind = self.cycle(item)[self.tree.set(item, "inc")]
            self.set_kind(item, kind)
            self.update_reviewed()
            self.update_preview()
            if kind == CUT:
                self.status.setText(f"Quitado: «{self.tree.set(item, 'title')}» · Ctrl+Z para deshacer")
        self.drag_source = item if item and column == "#2" else None  # on_drop decide si se movió
        self.tree.drag_iid = self.drag_source if self.drag_source and not self.is_break(item) else None  # su guía

    def on_double_click(self, event):
        item = self.tree.identify_row(event.y)
        column = self.tree.identify_column(event.x)
        if item and column == "#1":  # Tk manda el segundo clic rápido aquí, no a on_click
            self.on_click(event)
        if item and column == "#2":
            self.edit_title(item)
        if self.tree.identify_row(event.y, pinned=True) == COVER:  # cambiarla, como «Portada…» de «Editar datos»
            self.choose_cover()

    def shortcut(self, kind):
        """Atajo (KEYS) sobre la fila seleccionada; se ignora si ese tipo no vale para la fila (C en una
        ilustración, D en una que no es doble)."""
        selected = self.tree.selection()
        if not selected:
            return
        item = selected[0]
        if kind in self.cycle(item) and kind != self.tree.set(item, "inc"):
            self.set_kind(item, kind)
            self.update_reviewed()
            self.update_preview()
            if kind == CUT:
                self.status.setText(f"Quitado: «{self.tree.set(item, 'title')}» · Ctrl+Z para deshacer")

    def goto_chapter(self):
        """Ctrl+G: salta a una fila de la lista filtrando por su título (los atajos de una letra impiden escribir en
        la lista directamente)."""
        if not self.book:
            return
        self.close_tools(["goto_window"])
        win, column = self.dialog("Ir al capítulo")
        win.resize(*theme.DIALOG["s"])
        entry = QLineEdit(placeholderText="Filtrar capítulos por título…")
        entry.setClearButtonEnabled(True)
        listing = QListWidget()
        listing.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        listing.setTextElideMode(Qt.TextElideMode.ElideRight)
        rows = [(iid, self.tree.set(iid, "title")) for iid in self.tree.get_children()]
        folded = [(iid, title, convert._fold(title)) for iid, title in rows]

        def accept():
            current = listing.currentItem()
            if current is None:
                return
            iid = current.data(Qt.ItemDataRole.UserRole)
            win.close()
            if self.tree.exists(iid):
                self.tree.selection_set(iid)
                self.tree.see(iid)
                self.tree.setFocus()

        go_btn = _button("Ir", accept, "primary")

        def refill(query=""):
            needle = convert._fold(query.strip())
            listing.clear()
            for iid, title, key in folded:
                if not needle or needle in key:
                    item = QListWidgetItem(title)
                    item.setData(Qt.ItemDataRole.UserRole, iid)
                    listing.addItem(item)
            if listing.count():
                listing.setCurrentRow(0)
            go_btn.setEnabled(listing.count() > 0)

        def move_in_list(event):
            if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up) and listing.count():
                step = 1 if event.key() == Qt.Key.Key_Down else -1
                listing.setCurrentRow(max(0, min(listing.count() - 1, listing.currentRow() + step)))
                return True
            return False

        qtk.watch(entry, move_in_list)
        entry.textChanged.connect(refill)
        entry.returnPressed.connect(accept)
        listing.itemDoubleClicked.connect(lambda _: accept())
        QShortcut(QKeySequence(Qt.Key.Key_Return), listing, accept, context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence(Qt.Key.Key_Enter), listing, accept, context=Qt.ShortcutContext.WidgetShortcut)
        column.addWidget(entry)
        column.addWidget(listing, 1)
        column.addLayout(_row(1, go_btn, _button("Cancelar", win.close)))
        refill()
        win.parts = {"entry": entry, "list": listing, "go": accept, "go_btn": go_btn}
        self.goto_window = win
        win.show()
        entry.setFocus()

    def edit_title(self, item):
        if self.is_image(item) or self.is_break(item):  # el nombre de una ilustración o un separador no se edita
            return
        self.tree.see(item)
        x, y, w, h = self.tree.bbox(item, "title")
        entry = QLineEdit(self.tree.set(item, "title"), self.tree.viewport())
        entry.setGeometry(x, y, w, max(h, entry.sizeHint().height()))
        entry.selectAll()
        entry.show()
        entry.setFocus()
        state = {"open": True}

        def save():
            if not state["open"]:  # ya cerrado por otro camino (scroll, Intro, Esc)
                return
            text = entry.text().strip()
            if text and text != self.tree.set(item, "title"):
                self.remember([self.row_state(item)])
                self.tree.set(item, "title", text)
            close()
            self.update_preview()

        def close():
            state["open"] = False
            entry.deleteLater()
            self.editor_save = None
            self.tree.setFocus()

        self.editor_save = save
        entry.editingFinished.connect(save)  # Intro o perder el foco
        QShortcut(QKeySequence("Escape"), entry, close, context=Qt.ShortcutContext.WidgetShortcut)
        self.title_entry = entry

    def on_scroll(self):
        # El cuadro de edición está colocado sobre una fila: si la lista se desplaza, se guarda y se cierra.
        if self.editor_save:
            self.editor_save()

    def first_row(self):
        """Fila con la que empieza la vista previa: el primer capítulo, o la primera fila si no hay ninguno."""
        items = self.tree.get_children()
        return next((i for i in items if self.is_title(i) and self.tree.set(i, "inc") == ON), items[0] if items else None)

    def section_heads(self):
        """Títulos que abren sección en el editor: los capítulos. Subtítulos, separadores («ªª») y lo quitado
        quedan dentro del capítulo donde están; lo de antes del primero es el inicio del libro."""
        return [k for k, b in enumerate(self.book.blocks) if b.kind == "heading"
                and self.tree.exists(str(k)) and self.tree.set(str(k), "inc") == ON]

    def section_bounds(self, k):
        """Bloques de la sección del bloque k: de su título (o del principio del libro) al siguiente."""
        heads = self.section_heads()
        start = max((j for j in heads if j <= k), default=0)
        end = min((j for j in heads if j > start), default=len(self.book.blocks))
        return start, end

    def retitle(self, change, done):
        """Cambia el título de las filas de título según change(título) -> título nuevo; un solo Ctrl+Z
        lo deshace todo."""
        if not self.book:
            return
        changed = []
        for item in self.tree.get_children():
            if self.is_title(item):
                title = change(self.tree.set(item, "title"))
                if title != self.tree.set(item, "title"):
                    changed.append(self.row_state(item))
                    self.tree.set(item, "title", title)
        if changed:
            self.remember(changed)
            self.update_preview()
        self.status.setText(f"{done} en {convert.counted(len(changed), 'título')}")

    def fix_case(self):
        """Pone los títulos con las mayúsculas del español (convert.spanish_case)."""
        if self.book:
            words = convert.body_words(self.book)
            self.retitle(lambda t: convert.spanish_case(t, words), "Mayúsculas corregidas")

    def fix_numbers(self):
        """"Capítulo Uno" / "Capítulo IV" / "Capitulo 3" -> "Capítulo 1" / "Capítulo 4" / "Capítulo 3"."""
        self.retitle(convert.numbered, "Numeración unificada")

    def parts_as_breaks(self):
        """Los apartados sin nombre ("Parte 1", "Parte 2"… de Re Zero) pasan a separador de escena."""
        if not self.book:
            return
        changed = []
        for item in self.tree.get_children():
            if (self.is_title(item) and self.tree.set(item, "inc") != SEP
                    and convert.is_subpart(self.tree.set(item, "title"))):
                changed.append(self.row_state(item))
                self.tree.set(item, "inc", SEP)
                self.tree.item(item, tags=(KIND_TAG[SEP],))
        if changed:
            self.remember(changed)
            self.update_reviewed()
            self.update_preview()
        self.status.setText(f"{convert.counted(len(changed), 'apartado')} como separador")

    def section_of(self, item):
        """Tramo de bloques de una fila: un capítulo hasta el siguiente capítulo (con sus subtítulos);
        otro título, hasta el siguiente título; una ilustración, solo ella."""
        start = int(item)
        blocks = self.book.blocks
        if blocks[start].kind == "image":
            return start, start + 1
        chapter = self.tree.set(item, "inc") == ON
        end = next((j for j in range(start + 1, len(blocks)) if blocks[j].kind == "heading"
                    and (not chapter or self.tree.exists(str(j)) and self.tree.set(str(j), "inc") == ON)), len(blocks))
        return start, end

    def move_row(self, item, dest):
        """Mueve la sección de una fila para que empiece en el bloque dest (len(blocks): al final).
        Se apunta en la revisión como ["move", …] y se deshace con Ctrl+Z."""
        start, end = self.section_of(item)
        if start <= dest <= end:  # ya está ahí
            return
        rows = self.rows()
        self.remember({"blocks": self.book.blocks, "candidates": self.book.candidates, "rows": rows,
                             "edits": len(self.edits), "item": item})
        mapping = convert.move_section(self.book, start, end, dest)
        self.edits.append(["move", start, end, dest])
        self.fill_tree({str(mapping[int(k)]): v for k, v in rows.items()})
        moved = str(mapping[start])
        self.tree.selection_set(moved)
        self.tree.see(moved)
        self.update_preview()

    def move_selected(self, delta):
        """Alt+↑ / Alt+↓: la sección seleccionada pasa antes de la fila anterior o después de la siguiente."""
        selected = self.tree.selection()
        if not self.book or not selected:
            return
        item = selected[0]
        if self.is_break(item):
            return
        items = [i for i in self.tree.get_children() if not self.is_break(i)]
        start, end = self.section_of(item)
        if delta < 0:
            before = [i for i in items if int(i) < start]
            if before:
                self.move_row(item, int(before[-1]))
        else:
            after = [i for i in items if int(i) >= end]
            if after:
                self.move_row(item, self.section_of(after[0])[1])

    def on_drop(self, event):
        """Arrastrar una fila por el título y soltarla sobre otra: su sección pasa delante de esa fila."""
        target = self.tree.identify_row(event.y)
        source = getattr(self, "drag_source", None)
        self.drag_source = None
        if source and target and target != source and self.tree.exists(source) and not self.is_break(source):
            self.move_row(source, int(target))
