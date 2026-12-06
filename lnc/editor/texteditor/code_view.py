"""Vista de código HTML y edición de la página del EPUB."""

import collections
import re
import zipfile

from PySide6.QtGui import QTextCursor

from lnc.motor import convert
from lnc.editor import editor
from lnc.motor import faithful
from lnc.qt import theme
from lnc.qt.qtk import messagebox

from .settings import UNDO_SCOPES
from .web import websheet_text_file


class CodeViewMixin:
    """Edita el código y lo sincroniza con la hoja."""

    def book_classes(self):
        """Clases del CSS del libro (sus hojas de estilo, si es un EPUB, y las de la app), ordenadas."""
        css = convert.BASE_CSS + "".join(convert.STYLES.values())
        if self.app.book.origin:
            try:
                with zipfile.ZipFile(self.app.book.origin) as z:
                    css += "".join(z.read(n).decode("utf-8", "replace") for n in z.namelist()
                                   if n.lower().endswith(".css"))
            except (OSError, zipfile.BadZipFile):
                pass  # sin el EPUB de entrada: solo las de la app
        css += "".join((self.app.book.css_overrides or {}).values())
        selectors = re.sub(r"\{[^}]*\}", " ", re.sub(r"/\*.*?\*/", "", css, flags=re.S))  # sin valores: «.ttf»
        return sorted(set(re.findall(r"\.([A-Za-z_][\w-]*)", selectors)))

    def code_wholes(self):
        """(quitado delante, quitado detrás) de cada línea de «Código HTML», como código: los párrafos, ilustraciones
        y separadores quitados enteros que la hoja marca (Look.deleted). Sin ellos el código no los enseñaba."""
        out, deleted = [], self.sheet.look.deleted if self.sheet.look.changes else {}

        def code(lines):
            return "  ".join(editor.to_code(line) for line in lines)
        for block, lines in zip(self.blocks(), self.sheet.all_lines()):
            before, after, _ = deleted.get(block.blockNumber(), ((), (), ()))
            for i in range(len(lines)):
                out.append((code(before) if i == 0 else "", code(after) if i == len(lines) - 1 else ""))
        return out

    def code_originals(self):
        """Línea de código de antes de cada línea de la vista «Código HTML» (None: párrafo nuevo), en su orden."""
        out = []
        for block, lines in zip(self.blocks(), self.sheet.all_lines()):
            original = editor.original_of(block)
            if editor.original_group(block)[1]:  # partido con Intro: el código lo compara con el primero (code_group)
                original = None
            for line in lines:
                out.append(None if original is None else editor.to_code(original if len(lines) == 1 else line))
        return out

    def toggle_code(self):
        """Vista «Código HTML»: el capítulo de la hoja como su HTML, editable; al volver, lo cambiado pasa a la hoja
        (un deshacer). Una línea que no se entiende o deja una etiqueta sin cerrar se avisa y no se sale."""
        if not self.code.isVisible():
            line = self.web_index(self.sheet.textCursor().block())
            # all_lines: las líneas de cada párrafo ya calculadas (dump las volvía a sacar todas)
            body = editor.to_code("\n\n".join(x for lines in self.sheet.all_lines() for x in lines))
            self.code_shell = self.shell_of(*self.current)  # la página entera: su cabecera, el texto y su pie
            self.code.setPlainText(editor.page_code(self.code_shell, body))
            self.code_text = body
            self.code_frame = self.frame_of(self.code_shell)
            h = len(self.code_frame[0])
            if not self.code.classes:  # para el autocompletado de class="…"
                self.code.classes = self.book_classes()
            color, removed = self.change_colors()  # «Mostrar cambios» frente a cada línea de antes
            saved = self.frame_of(self.shell_of(*self.current, saved=True))
            self.code.show_changes(color if self.show_changes_action.isChecked() else None, removed,
                                   [editor.pretty_line(o) for o in saved[0]]
                                   + [o and editor.pretty_line(o) for o in self.code_originals()]
                                   + [editor.pretty_line(o) for o in saved[1]],
                                   [("", "")] * len(saved[0]) + self.code_wholes())
            self.sheet.hide()
            self.code.show()
            self.code_bar.show()
            self.validate_code()
            block = self.code.document().findBlockByNumber(h + line)
            if block.isValid():
                self.code.setTextCursor(QTextCursor(block))
                self.code.centerCursor()
            self.code.setFocus()
            self.sync_view()  # la cinta, solo Vista y Deshacer (fit_ribbon_to_view)
            return
        if not self.take_shell():
            return
        lines, h, f = self.code_parts()
        if "\n".join(lines[h:f]) != self.code_text:
            try:
                text = editor.from_code("\n".join(lines[h:f]), [x for xs in self.sheet.all_lines() for x in xs])
            except ValueError as e:
                self.validate_code()
                self.sync_view()
                messagebox.showwarning("Código HTML", f"{e}\n\nArréglalo para volver a la hoja.", parent=self.win)
                return
            if editor.to_code(text) != self.code_text:  # solo líneas vacías de más: la hoja ya es esa
                self.sheet.set_text(text)
        code = lines[h:self.code.textCursor().blockNumber()]
        self.sheet.setTextCursor(QTextCursor(self.web_block(sum(1 for raw in code if raw.strip()))))
        self.code.hide()
        self.code_bar.hide()
        self.sheet.show()
        self.sheet.ensureCursorVisible()
        self.sheet.setFocus()
        self.sync_view()
        self.update_tools()

    # La cabecera del capítulo en «Código HTML»: lo de antes y después del texto en su página del EPUB
    def shell_of(self, start, end, saved=False):
        """(archivo, antes, después) de la página del capítulo start..end: la editada en esta sesión (salvo con saved),
        la guardada en el libro o la de siempre (la del original, o la que escribe write_epub). None en «Contenido»
        o si el original no se puede leer: el código enseña solo el texto, como antes."""
        book = self.app.book
        if start < 0 or start >= len(book.blocks):
            return None
        if not saved and (start, end) in self.shells:
            return self.shells[(start, end)]
        if book.blocks[start].shell:
            return book.blocks[start].shell
        if book.origin:
            name = websheet_text_file(book.blocks[start:end])
            try:
                with zipfile.ZipFile(book.origin) as z:
                    return (name, *faithful.file_shell(z.read(name).decode("utf-8", "replace")))
            except (KeyError, OSError, zipfile.BadZipFile, TypeError):
                return None
        heads = self.app.section_heads()
        title = self.app.tree.set(str(start), "title") if start in heads and self.app.tree.exists(str(start)) \
            else "Inicio"
        return ("", *convert.page_shell(title, self.app.write_options().get("lang", "es"), start in heads))

    @staticmethod
    def frame_of(shell):
        """([líneas de la cabecera], [líneas del pie]) de shell, como las enseña el código."""
        if not shell:
            return [], []
        lines = editor.page_code(shell, "\ue000").split("\n")
        cut = lines.index("\ue000")
        return lines[:cut], lines[cut + 1:]

    def code_parts(self):
        """(líneas del código, h, f): cabecera lines[:h], texto lines[h:f], pie lines[f:] (editor.split_page)."""
        lines = self.code.code().split("\n")
        if not self.code_shell:
            return lines, 0, len(lines)
        head, foot = self.code_frame  # sin tocar (lo normal): donde estaban, aunque el texto esté a medio escribir
        if len(lines) >= len(head) + len(foot) and lines[:len(head)] == head and lines[len(lines) - len(foot):] == foot:
            return lines, len(head), len(lines) - len(foot)
        return (lines, *editor.split_page(lines))

    def shell_changed(self):
        lines, h, f = self.code_parts()
        return bool(self.code_shell) and (lines[:h], lines[f:]) != self.code_frame

    def take_shell(self):
        """La cabecera escrita en el código, para guardarla con el capítulo: si no vale (XML roto, sin <head> o
        <body>, texto en ella), se avisa y False: el código sigue a la vista para arreglarla."""
        if not self.shell_changed():
            return True
        lines, h, f = self.code_parts()
        error = editor.check_shell(lines[:h], lines[f:], f + 1) if h else \
            "Falta <body>: la cabecera tiene que acabar en él y en lo que envuelve el texto"
        if error:
            self.sync_view()
            messagebox.showwarning("Código HTML", f"{error}\n\nArréglalo para volver a la hoja.", parent=self.win)
            return False
        head, foot = lines[:h], lines[f:]
        if (head, foot) == self.frame_of(self.shell_of(*self.current, saved=True)):
            self.shells.pop(self.current, None)  # como estaba: nada que guardar
        else:
            self.shells[self.current] = (self.code_shell[0], "\n".join(head) + "\n", "\n" + "\n".join(foot) + "\n")
        self.code_shell, self.code_frame = self.shell_of(*self.current), (head, foot)
        return True

    def validate_code(self):
        """Valida en vivo la vista «Código HTML» (cabecera XHTML y cuerpo) y marca las líneas con error."""
        if not self.code.isVisible():
            return []
        lines, h, f = self.code_parts()
        errors = editor.validate_html(lines, h, f, shell=bool(self.code_shell),
                                      known=[x for xs in self.sheet.all_lines() for x in xs])
        self.code_errors = errors
        self.code.set_errors(errors)
        if errors:
            n = len(errors)
            first = errors[0][1]
            text = first if n == 1 else f"{convert.counted(n, 'error', 'errores')} — {first}"
            self.code_status.setText(f"{theme.ICONS['warn']} {text}")
            self.code_status.setObjectName("warn")
        else:
            self.code_status.setText(f"{theme.ICONS['ok']} XHTML válido")
            self.code_status.setObjectName("ok")
        self.code_status.style().unpolish(self.code_status)
        self.code_status.style().polish(self.code_status)
        return errors

    def goto_code_error(self):
        """Salta en «Código HTML» a la primera línea con error."""
        if self.code_errors:
            self.code.goto_line(self.code_errors[0][0])

    def format_code(self):
        """Normaliza comillas y sangría del código HTML sin cambiar el texto."""
        if not self.code.isVisible():
            return
        line = self.code.textCursor().blockNumber()
        formatted = editor.format_html(self.code.code())
        if formatted != self.code.code():
            cursor = self.code.textCursor()
            cursor.beginEditBlock()
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertText("\n".join(editor.pretty_line(ln) for ln in formatted.split("\n")))
            cursor.endEditBlock()
        self.code.goto_line(line + 1)
        self.validate_code()
        self.apply_code_live()

    def apply_code_live(self):
        """Lo escrito en el código, a la hoja si ya vale (a medio escribir una etiqueta, aún no): así la hoja web, el
        EPUB y el original lo enseñan sin salir del código. Cada vez es un deshacer de la hoja."""
        lines, h, f = self.code_parts()
        code = "\n".join(lines[h:f])
        if not self.code.isVisible() or code == self.code_text:
            return
        try:
            text = editor.from_code(code, [x for xs in self.sheet.all_lines() for x in xs])
        except ValueError:
            return
        # code_text es el código de la hoja, sin líneas vacías: con una (Intro sin escribir aún) las líneas ya no
        # casan con los párrafos y el cursor del código no sigue al de la hoja (saltaba a la línea de arriba)
        canonical = editor.to_code(text)
        line = sum(1 for raw in lines[h:self.code.textCursor().blockNumber()] if raw.strip())
        if canonical != self.code_text:
            self.code_text = canonical
            self.applying_code = True
            try:
                self.sheet.set_text(text)
            finally:
                self.applying_code = False
            self.refresh_code_wholes(h)
        self.sheet.setTextCursor(QTextCursor(self.web_block(line)))

    def refresh_code_wholes(self, h):
        """Lo quitado entero en «Código HTML», al día tras escribir en él: un párrafo vuelto a escribir dejaba de
        estar quitado y seguía tachado. h: primera línea del texto (tras la cabecera)."""
        if not self.code.look.changes:
            return
        self.sheet.look.update_deleted()  # al momento: su temporizador llega después
        wholes, block = iter(self.code_wholes()), self.code.document().findBlockByNumber(h)
        while block.isValid():
            if block.text().strip():
                whole = next(wholes, None)
                if whole is None:
                    break
                data = block.userData()
                if (data.whole if isinstance(data, editor.Changes) else ("", "")) != whole:
                    if not isinstance(data, editor.Changes):
                        data = editor.Changes(None)
                        block.setUserData(data)
                    data.whole = whole
                    self.code.look.rehighlightBlock(block)
                    after = editor.text_beside(block, 1)
                    if after.isValid():  # lo quitado detrás se enseña encima de la línea siguiente con texto
                        self.code.look.rehighlightBlock(after)
            block = block.next()

    def refresh_code(self):
        """La hoja cambió por otro lado (la hoja web) con el código a la vista: el código, al día, en su línea."""
        if not self.code.isVisible() or self.applying_code:
            return
        code = editor.to_code(editor.dump(self.sheet.document()))
        lines, h, f = self.code_parts()
        if code == "\n".join(lines[h:f]):
            return
        if self.code_pending():  # lo escrito aún no pasó a la hoja (una etiqueta a medias): pisarlo lo perdía, con
            return               # el deshacer del código, y no se podía volver a la hoja
        line = self.code.textCursor().blockNumber()
        # Solo el texto, como un paso más del deshacer: con setPlainText se perdía, y con la cabecera rota a medio
        # escribir ya no se podía deshacer ni volver a la hoja («Arréglalo para volver a la hoja»)
        doc = self.code.document()
        cursor = QTextCursor(doc)
        pretty = "\n".join(editor.pretty_line(x) for x in code.split("\n")) if code else ""
        if f > h:
            last = doc.findBlockByNumber(f - 1)
            cursor.setPosition(doc.findBlockByNumber(h).position())
            cursor.setPosition(last.position() + last.length() - 1, QTextCursor.MoveMode.KeepAnchor)
            if not pretty and last.next().isValid():  # sin texto: también su salto de línea
                cursor.setPosition(last.next().position(), QTextCursor.MoveMode.KeepAnchor)
        elif doc.findBlockByNumber(h).isValid():
            cursor.setPosition(doc.findBlockByNumber(h).position())
            pretty += "\n" if pretty else ""
        else:
            cursor.movePosition(QTextCursor.MoveOperation.End)
            pretty = ("\n" if pretty and doc.characterCount() > 1 else "") + pretty
        self.code.blockSignals(True)
        cursor.insertText(pretty)
        self.code.blockSignals(False)
        self.code_text = code
        block = self.code.document().findBlockByNumber(min(line, self.code.blockCount() - 1))
        self.code.setTextCursor(QTextCursor(block))
        self.code.mark_line()

    def code_pending(self):
        """¿Tiene el código algo que aún no pasó a la hoja (una etiqueta a medias, lo de hace menos de 30 ms)?"""
        if not self.code.isVisible():
            return False
        lines, h, f = self.code_parts()
        typed = "\n".join(lines[h:f])
        if typed == self.code_text:
            return False
        try:
            return editor.to_code(editor.from_code(typed)) != self.code_text
        except ValueError:
            return True

    def code_moved(self):
        """El cursor del código cambió de línea: la hoja (oculta) va a ese párrafo."""
        lines, h, f = self.code_parts()
        if self.code.isVisible() and "\n".join(lines[h:f]) == self.code_text:  # sin editar: las líneas casan
            n = self.code.textCursor().blockNumber() - h  # en la cabecera, el primer párrafo; en el pie, el último
            block = self.web_block(max(0, min(n, f - h - 1)))
            if block != self.sheet.textCursor().block():
                self.sheet.setTextCursor(QTextCursor(block))

    def show_view(self, index):
        """Pestañas sobre la hoja: la hoja o «Código HTML», una sola a la vista. El código sale de la hoja: lo escrito
        en la web pasa antes a ella; al volver, la web enseña lo cambiado."""
        if (index == 1) == self.code.isVisible():
            return
        if index == 1 and self.web_on:
            self.flush_web(lambda: (self.web_done(), self.toggle_code()))
            return
        self.toggle_code()

    def sync_view(self):
        """La pestaña elegida sobre la hoja, la de lo que se ve (sin volver a pedir el cambio)."""
        self.view_tabs.blockSignals(True)
        self.view_tabs.setCurrentIndex(1 if self.code.isVisible() else 0)
        self.view_tabs.blockSignals(False)
        if self.web is not None:
            self.later("webview", 0, self.refresh_web)
        self.fit_ribbon_to_view()
        self.update_status()

    def book_wide(self):
        """¿Deshacer y rehacer de todo el libro (Opciones → Editor), y no de cada capítulo?"""
        return self.option("editor_undo") == UNDO_SCOPES[1]

    def note_step(self, key):
        """Un paso nuevo en el deshacer del capítulo key: el último del libro. Lo rehecho de antes ya no se rehace,
        como en Word (Qt ya lo quitó de ese capítulo)."""
        if self._batch_undo is not None:
            if key not in self._batch_undo:
                self._batch_undo.append(key)
            return
        self.book_undo.append(key)
        self.book_redo.clear()
        self.sync_undo()

    def book_pending(self, steps, redo):
        """Posición en steps del último paso que aún se puede deshacer (o rehacer); None si no queda ninguno. Los
        que ya no están en su capítulo (deshechos con su propia orden) se saltan."""
        for n in range(len(steps) - 1, -1, -1):
            keys = steps[n] if isinstance(steps[n], list) else [steps[n]]
            if any((page := self.pages.get(k))
                   and (page["doc"].isRedoAvailable() if redo else page["doc"].isUndoAvailable())
                   for k in keys):
                return n
        return None

    def book_step(self, redo):
        """Deshacer (o rehacer) de todo el libro: el último cambio, en el capítulo que sea; si es otro, se abre. Sin
        nada apuntado, lo de este capítulo."""
        source, target = (self.book_redo, self.book_undo) if redo else (self.book_undo, self.book_redo)
        n = self.book_pending(source, redo)
        if n is None:
            (self.sheet.redo if redo else self.sheet.undo)()
            return
        entry = source[n]
        del source[n:]  # los de detrás ya no se podían deshacer
        keys = entry if isinstance(entry, list) else [entry]
        done, here = [], self.current
        self.stepping = True  # un título traído de otra hoja sería un paso nuevo y borraría el rehacer
        try:
            for key in (keys if redo else reversed(keys)):
                page = self.pages.get(key)
                if not (page and (page["doc"].isRedoAvailable() if redo else page["doc"].isUndoAvailable())):
                    continue
                if key != self.current:
                    self.open_section(*key)
                (self.sheet.redo if redo else self.sheet.undo)()
                done.append(key)
            if isinstance(entry, list) and here in self.pages and here != self.current:
                self.open_section(*here)
        finally:
            self.stepping = False
        if done:
            ordered = done if redo else list(reversed(done))
            target.append(ordered if isinstance(entry, list) else ordered[0])
        self.sync_undo()

    def book_openings(self):
        """[(clase, etiqueta)] de los párrafos <p class="…"> del EPUB de entrada, de más a menos usadas (15 como mucho)."""
        if not self.app.book or not self.app.book.origin:
            return []
        count = collections.Counter(b.opening for b in self.app.book.blocks if b.kind == "p" and b.opening
                                    and (convert.OPENING.match(b.opening) or [None, ""])[1].lower() == "p"
                                    and 'class="' in b.opening)
        return [(re.search(r'class="([^"]*)"', o)[1], o) for o, _ in count.most_common(15)]
