"""Conecta la ventana con la edición y la traducción del texto."""

import shiboken6
from PySide6.QtWidgets import QLabel, QPlainTextEdit
from lnc.editor.texteditor import EXACT, TextEditor
from lnc.motor import convert, translate
from lnc.qt.qtk import Dialog, button as _button, messagebox, row as _row
from lnc.util.sidefiles import images as _images
from lnc.ventana import translation
from .chapters import _block_title
from .constants import NEXT


def _parse_replacements(text):
    """Una regla por línea, "buscar -> reemplazo"; las líneas sin flecha no cuentan."""
    rules = []
    for line in text.splitlines():
        if "->" in line:
            find, new = (s.strip() for s in line.split("->", 1))
            if find:
                rules.append([find, new])
    return rules


class EditingMixin:
    """Aplica ediciones, reglas, glosarios y traducciones al libro."""

    def edit_replacements(self):
        if self.raise_tool("replacements_window"):
            return
        win, column = self.dialog("Reemplazos")
        column.addWidget(QLabel("Una regla por línea:  buscar -> reemplazo\nCambia palabras completas en textos y "
                                "títulos. Con «re:» delante, expresión regular (re:Onii-?chan -> Onii-chan; \\1 en el "
                                "reemplazo).\nPasan a los demás tomos de la serie."))
        text = QPlainTextEdit("\n".join(f"{find} -> {new}" for find, new in self.replacements))
        text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        text.setMinimumSize(560, 260)
        column.addWidget(text, 1)
        text.setFocus()

        def bad_rules(rules):
            return [f"{find}: {n}" for find, n in convert.count_matches(self.book or convert.Book("", "", b"", [], []), rules)
                    if isinstance(n, str)]

        def save():
            rules = _parse_replacements(text.toPlainText())
            bad = bad_rules(rules)
            if bad:
                messagebox.showerror("Reemplazos", "Corrige estas reglas:\n" + "\n".join(bad), parent=win)
                return
            self.replacements = rules
            win.close()
            self.update_preview()

        def count():
            """Cuántas veces aplica cada regla en el libro, antes de aceptar."""
            rules = _parse_replacements(text.toPlainText())
            if not self.book or not rules:
                return
            lines = [f"{find}: {n if isinstance(n, str) else convert.counted(n, 'vez', 'veces')}"
                     for find, n in convert.count_matches(self.book, rules)]
            messagebox.showinfo("Coincidencias", "\n".join(lines), parent=win)

        def variants():
            """Propone una regla por cada nombre escrito de varias formas: las otras -> la más usada."""
            groups = convert.name_variants(self.book) if self.book else []
            have = {find for find, _ in _parse_replacements(text.toPlainText())}
            rules = [f"{other} -> {group[0]}" for group in groups for other in group[1:] if other not in have]
            if not rules:
                messagebox.showinfo("Variantes de nombres", "No se encontraron nombres escritos de varias formas.",
                                    parent=win)
                return
            lead = "\n" if text.toPlainText().strip() else ""
            text.setPlainText(text.toPlainText() + f"{lead}# Variantes encontradas: borra las que no sean errores\n"
                              + "\n".join(rules))

        column.addLayout(_row(_button("Buscar variantes de nombres", variants), _button("Contar coincidencias", count),
                              1, _button("Aceptar", save, "primary"), _button("Cancelar", win.close)))
        win.show()
        self.replacements_window = win, text, save

    def edit_glossary(self, parent=None):
        """Glosario de la serie: los nombres y términos como deben ir. El informe avisa de las formas parecidas.
        parent: el editor, que es modal: colgando de él queda encima y se puede usar."""
        old = getattr(self, "glossary_window", None)
        if parent is not None and old and shiboken6.isValid(old[0]) and old[0].isVisible() \
                and old[0].parentWidget() is not parent:
            old[0].setParent(parent, old[0].windowFlags())  # abierto desde la ventana: el editor modal lo bloqueaba
            old[0].show()
        if self.raise_tool("glossary_window"):
            return
        win, column = self.dialog("Glosario", parent=parent)
        column.addWidget(QLabel("Un nombre o término por línea, como debe ir escrito («Emilia», «Reinhard»). El informe "
                                "de calidad avisa\nde las formas parecidas («Emilía», «Reinhart»). Lo que va tras # "
                                "no cuenta. Pasa a los demás tomos de la serie."))
        text = QPlainTextEdit("\n".join(self.glossary))
        text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        text.setMinimumSize(560, 260)
        column.addWidget(text, 1)
        text.setFocus()

        def terms():
            return list(dict.fromkeys(t for t in (line.split("#")[0].strip() for line in text.toPlainText().splitlines())
                                      if t))

        def add_names():
            """Añade los nombres propios de este tomo que salen 5 veces o más y aún no están."""
            have = set(terms())
            names = sorted(((n, f) for f, n in (convert.proper_names(self.book) if self.book else {}).items()
                            if n >= 5 and f not in have), reverse=True)
            if not names:
                messagebox.showinfo("Glosario", "No hay nombres nuevos que salgan 5 veces o más en este tomo.", parent=win)
                return
            lead = "\n" if text.toPlainText().strip() else ""
            text.setPlainText(text.toPlainText() + lead + "\n".join(f"{f}  # {convert.counted(n, 'vez', 'veces')}"
                                                                    for n, f in names))

        def save():
            self.glossary = terms()
            win.close()
            self.update_quality()

        column.addLayout(_row(_button("Añadir nombres de este tomo", add_names), 1,
                              _button("Aceptar", save, "primary"), _button("Cancelar", win.close)))
        win.show()
        self.glossary_window = win, text, save

    def edit_text(self):
        """Abre el editor en la sección de la fila seleccionada (la de su título, si es una ilustración o un
        separador), con el cursor en esa fila."""
        if not self.book:
            return None
        item = (self.tree.selection() or (self.first_row(),))[0]
        if not item:
            return None
        bounds = self.section_bounds(int(item))
        spare = self.spare_editor
        if spare is not None and spare.can_reuse():
            self.spare_editor = None
            spare.begin(item, *bounds)
            editor = spare
        else:
            self.discard_spare_editor()
            editor = TextEditor(self, item, *bounds)
        editor.remember_reuse_key()
        return editor

    def discard_spare_editor(self):
        spare, self.spare_editor = self.spare_editor, None
        if spare is not None and shiboken6.isValid(spare.win):
            spare.win.deleteLater()

    def apply_edit(self, edit, item):
        self.apply_edits([edit], item)

    def apply_edits(self, edits, item, titles=None, follow=False, kinds=None, retype=None, heads=()):
        """Aplica textos editados: cambia los bloques, renumera la lista conservando los tipos elegidos
        y los apunta para la revisión. Guarda una copia de antes para deshacerlos de una vez con Ctrl+Z.
        Varios cambios van de atrás adelante: así los índices de los siguientes siguen valiendo.
        titles: {fila: título nuevo} de títulos renombrados en el editor (conservan su tipo). follow: item es
        la fila de antes de los cambios y se vuelve a elegir donde quede. kinds: por cada edición, el tipo
        (Capítulo/Subtítulo) de sus títulos, en orden. retype: {fila: tipo} de títulos que solo cambian de tipo.
        heads: [(bloque, (archivo, antes, después))] cabeceras editadas en «Código HTML»; van antes que los textos,
        con los índices de antes, y edit_section las deja con su capítulo."""
        rows = self.rows()
        self.remember({"blocks": self.book.blocks, "candidates": self.book.candidates, "rows": rows,
                             "edits": len(self.edits), "item": item})  # edit_section crea listas nuevas
        rows = {k: [v[0], titles[k], *v[2:]] if titles and k in titles else v for k, v in rows.items()}
        rows = {k: [retype[k], *v[1:]] if retype and k in retype else v for k, v in rows.items()}
        for k, shell in heads:
            convert.set_shell(self.book, k, shell)
            self.edits.append(["head", k, *shell])
        # el formato de un título renombrado (cursiva, versalitas) va a su bloque: la fila es solo texto. Con los
        # índices de antes, como las cabeceras
        for k, title in (titles or {}).items():
            block = self.book.blocks[int(k)] if int(k) < len(self.book.blocks) else None
            if (block is not None and block.kind == "heading" and not block.opening
                    and convert._inline(title) != block.html and ("<" in title or "<" in block.html)):
                convert.set_title_html(self.book, int(k), title)
                self.edits.append(["title", int(k), title])
        for n, edit in enumerate(edits):
            # de ahora: un párrafo que deja de estar centrado no vuelve a estarlo (EXACT, en la revisión también)
            mapping = convert.edit_section(self.book, *edit[:3], _images(), exact=True)
            self.edits.append([*edit[:3], EXACT])
            rows = {str(mapping[int(k)]): v for k, v in rows.items() if int(k) in mapping}
            if kinds and kinds[n]:  # títulos escritos en el editor: con el tipo elegido en la cinta
                count = sum(1 for line in edit[2].splitlines() if line.strip())
                heads = [j for j in range(edit[0], edit[0] + count) if self.book.blocks[j].kind == "heading"]
                for j, kind in zip(heads, kinds[n]):
                    if kind in NEXT:  # el editor da Capítulo o Subtítulo; la traducción, el que tenía la fila
                        rows[str(j)] = [kind, _block_title(self.book.blocks[j]), ""]
            if follow and item is not None:
                item = str(mapping[int(item)]) if int(item) in mapping else None
        self.fill_tree(rows)
        if item is not None:  # None: libro sin títulos ni ilustraciones, la lista está vacía
            self.tree.selection_set(item)
            self.tree.see(item)
        self.update_preview()

    def apply_fixes(self, edits, message):
        """Arreglos de un bloque cada uno, de una vez (Ctrl+Z los deshace juntos), con la sección del primero
        seleccionada."""
        edits = sorted(edits, key=lambda e: -e[0])
        item = next((str(j) for j in range(edits[-1][0], -1, -1)
                     if self.tree.exists(str(j)) and self.is_title(str(j))), None)
        self.apply_edits(edits, item or next(iter(self.tree.get_children()), None))
        self.status.setText(message)

    def save_rule(self):
        """Lo buscado y su reemplazo como regla de «Reemplazos»: vale para todos los tomos de la serie."""
        rule = [self.find_entry.text().strip(), self.replace_entry.text().strip()]
        if rule[0] and rule not in self.replacements:
            self.replacements.append(rule)
            self.status.setText(f"Regla «{rule[0]} -> {rule[1]}» guardada en Reemplazos: vale para toda la serie")
            self.update_preview()

    def translation_sections(self):
        """[(inicio, fin, nombre)] de lo que se puede traducir por partes: lo de antes del primer capítulo y cada
        capítulo con sus subtítulos, como las secciones del editor."""
        heads = self.section_heads()
        starts = sorted({0, *heads})
        return [(a, b, self.tree.set(str(a), "title") if a in heads else "Inicio del libro")
                for a, b in zip(starts, starts[1:] + [len(self.book.blocks)])]

    def apply_translation(self, done, dst):
        """Cambia cada párrafo del libro que tiene traducción en done ({clave: {"text"}}) de una vez (un Ctrl+Z lo
        deshace), tras guardar lo de antes como versión «Antes de traducir». Los títulos conservan su tipo y el
        idioma del libro pasa a dst. Devuelve los párrafos cambiados, o None si no se pudo guardar la versión."""
        texts = {k: v["text"] for k, v in done.items()}
        edits, kinds, changed = [], [], 0
        for start, end, _ in reversed(self.translation_sections()):  # de atrás adelante, como apply_edits pide
            old, new = convert.section_text(self.book, start, end), translate.translated_section(self.book, start, end, texts)
            if new != old:
                changed += sum(a != b for a, b in zip(old.split("\n\n"), new.split("\n\n")))
                edits.append([start, end, new])
                # edit_section rehace los bloques de la sección: sus títulos recuperan aquí el tipo de su fila
                kinds.append([self.tree.set(str(j), "inc") for j in range(start, end)
                              if self.book.blocks[j].kind == "heading" and self.tree.exists(str(j))])
        if not edits:
            return 0
        if not self.add_version("Antes de traducir", auto=True):
            return None
        selected = self.tree.selection()
        self.apply_edits(edits, selected[0] if selected else next(iter(self.tree.get_children()), None), kinds=kinds)
        self.lang_var.set(dst)
        self.save_review()
        return changed

    def translate_book(self):
        """Traducción automática con revisión lado a lado, como Ebook Translator de Calibre: cada párrafo con su
        traducción, que se corrige a mano o se pide otra vez; «Aplicar al libro» los cambia de una vez. Lo traducido
        se guarda junto al PDF tras cada lote: se puede cerrar y seguir otro día sin pagar dos veces lo mismo."""
        return translation.show(self)

    def translations_running(self):
        """Ventanas «Traducir» con un lote en camino, visibles u ocultas terminándolo."""
        return [w for w in self.root.findChildren(Dialog) if shiboken6.isValid(w) and "merge" in getattr(w, "parts", {})
                and w.parts["work"]["thread"]]
