"""Sesión de edición, borradores y guardado de capítulos."""

import contextlib
import difflib
import html
import json
import re
from datetime import datetime

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication, QFrame, QListWidgetItem

from lnc.motor import convert
from lnc.motor.convert.markup import _strip_section_line
from lnc.editor import editor
from lnc.util import sidefiles
from lnc.qt.qtk import messagebox
from lnc.qt.qtk import button as _button, label as _label, row as _row
from lnc.ventana.rows import OFF, ON, title_text as _title_text
from lnc.util.sidefiles import draft_path as _draft_path

from .history import (_history_lines, escaped_tags, history_add, history_entry, history_firsts, same_tags,
                      undo_versions)
from .settings import CHAPTER_WIDTHS, FRONT, LOG, TOC_PAGE


class ChapterSessionMixin:
    """Mantiene los capítulos editados y guarda sus cambios."""

    def resume_bar(self):
        """«Lo dejaste en «Capítulo 5» · Ir allí»: el editor no salta solo, quien lo abre desde un aviso o una fila
        quiere ir ahí."""
        bar = self.resume_frame = QFrame(objectName="ribbon")
        self.resume_label = _label("")
        self.resume_go = _button("Ir allí", self.resume, "accent")
        close = _button("✕", lambda: (bar.hide(), self.focus_page()))
        close.setToolTip("Cerrar")
        bar.setLayout(_row(self.resume_label, self.resume_go, 1, close, margins=(10, 6, 10, 6)))
        self.resume_at = None
        bar.hide()
        return bar

    def offer_resume(self):
        at, blocks = self.app.editor_at, len(self.app.book.blocks)
        if at is None or not 0 <= at < blocks:
            return
        section = next((s for s in self.sections if s[1] <= at < s[2]), None)
        if section is None or section[1:3] == self.current:
            return
        self.resume_at = at
        self.resume_label.setText(f"Lo dejaste en «{section[0]}»")
        self.resume_frame.show()

    def resume(self):
        section = next((s for s in self.sections if s[1] <= self.resume_at < s[2]), None)
        self.resume_frame.hide()
        if section:
            self.open_section(section[1], section[2], self.resume_at)

    def sync_undo(self):
        """Deshacer y Rehacer, según lo que se edita: el código, la hoja web (lo suyo o, sin nada, lo de la hoja de Qt,
        como web_undo) o la hoja."""
        if not hasattr(self, "undo_btn") or not shiboken6.isValid(self.undo_btn):  # aún sin cinta, o ya cerrado
            return
        doc = (self.code if self.code.isVisible() else self.sheet).document()
        web = getattr(self, "web_state", {}) if getattr(self, "web_on", False) else {}
        book = self.book_wide() and not self.code.isVisible() and hasattr(self, "book_undo")
        self.undo_btn.setEnabled(bool(web.get("canUndo")) or doc.isUndoAvailable()
                                 or book and self.book_pending(self.book_undo, False) is not None)
        self.redo_btn.setEnabled(bool(web.get("canRedo")) or doc.isRedoAvailable()
                                 or book and self.book_pending(self.book_redo, True) is not None)

    def outline(self):
        """Secciones del libro para el panel de navegación: [(título, inicio, fin, sangría)], una por capítulo.
        Lo de antes del primero es «Inicio del libro»."""
        blocks, found = self.app.book.blocks, [(TOC_PAGE, -1, -1, False)]
        heads = self.app.section_heads() + [len(blocks)]
        if heads[0] > 0:
            found.append((FRONT, 0, heads[0], False))
        for k, end in zip(heads, heads[1:]):
            title = self.app.tree.set(str(k), "title") if self.app.tree.exists(str(k)) else convert._plain(blocks[k])
            kind = self.app.tree.set(str(k), "inc") if self.app.tree.exists(str(k)) else ON
            found.append((title, k, end, kind != ON))
        return found

    def open_section(self, start, end, focus=None, quiet=False):
        """Muestra el capítulo start..end en la hoja (el ya editado si se visitó) y lo dice en la cinta. quiet: solo
        lo carga, de paso (Reemplazar todo recorre el libro): sin maquetarlo ni dibujar el original, las marcas o la
        cinta; el capítulo al que se vuelve lo hace todo."""
        changing = self.current is not None and (start, end) != self.current
        if self.web_on and changing:
            # Lo escrito y el cursor pasan a Qt antes de abrir el capítulo siguiente.
            def opened():
                self.web_done()
                self.open_section(start, end, focus, quiet)
                if not quiet and self.current == (start, end) and start >= 0 and self.web_tab():
                    self.load_web(active=True)

            self.sync_navigation_cursor(opened)
            return
        previous = self.navigation_location(self.code_target()) if changing else None
        if self.code.isVisible() and changing:
            # el código es del capítulo de ahora: lo escrito pasa a él y se vuelve a la hoja (si no, la tecla
            # siguiente lo volcaba sobre el otro); con un error se avisa y se sigue aquí para arreglarlo
            self.toggle_code()
            if self.code.isVisible():
                return
        self.track_section_navigation(previous, (start, end), quiet)
        if self.reading is not None:
            self.stop_reading()
        if getattr(self, "painter_mode", None) is not None and self.current and (start, end) != self.current:
            self.disarm_painter()
        self.leave_titles()
        if self.current in self.pages and (start, end) != self.current:
            # setDocument pone el cursor al principio: al volver (también tras «Reemplazar todo») se sigue donde se dejó
            self.pages[self.current]["at"] = self.sheet.textCursor().position()
        page = self.pages.get((start, end))
        self.sheet.quiet = quiet
        if page is None:
            lines, levels = self.section_lines(start, end)
            doc, look = self.sheet.set_content(lines, self.pictures(start, end), self.colors["muted"], levels)
            page = self.pages[(start, end)] = {"doc": doc, "look": look, "lines": lines, "levels": levels}
            if start >= 0:
                self.replay_history(doc, lines, look, levels)
            page["mark"] = (doc.availableUndoSteps(), doc.availableRedoSteps())  # sin tocar: keep_history lo salta
            # Tras el historial de otras veces: ese queda en su capítulo, por detrás de lo de hoy en los demás
            doc.undoCommandAdded.connect(lambda key=(start, end): self.note_step(key))
            if self.show_changes_action.isChecked():
                look.show_changes(*self.change_colors(), self.changes_in_view())
        else:
            self.sheet.use(page["doc"], page["look"])
            if page.pop("stale", False):  # «Mostrar cambios» cambió con otro capítulo a la vista
                page["look"].show_changes(page["look"].changes, None, self.changes_in_view())
        self.enter_titles(page)
        self.current = (start, end)
        self.epub_lines = None  # la pestaña EPUB es de otro capítulo hasta que se dibuje este
        if focus is not None:
            self.sheet.goto_source(focus)
        elif "at" in page and self.sheet.textCursor().position() == 0:
            cursor = self.sheet.textCursor()
            cursor.setPosition(min(page.pop("at"), self.sheet.document().characterCount() - 1))
            self.sheet.setTextCursor(cursor)
        if quiet:  # el cursor sí: al salir se guarda donde está, y sin esto el capítulo de vuelta lo perdía
            return
        row = next((n for n, s in enumerate(self.sections) if s[1:3] == (start, end)), None)
        title = self.sections[row][0] if row is not None else self.app.tree.set(self.item, "title")
        self.win.setWindowTitle(f"Texto · {title}")
        self.show_chapter(row)
        self.sync_undo()
        self.drawn = None
        self.update_tools()
        self.draw_source()
        self.refresh_marks()
        if getattr(self, "spell", None):
            self.request_suggestions()
        self.sheet.ensureCursorVisible()
        self.sheet.setFocus()
        if self.web is not None and not self.web_on:  # la hoja web enseña el capítulo nuevo
            self.later("webview", 0, self.refresh_web)

    @staticmethod
    def heading_texts(doc):
        """{bloque: título} de los títulos de la hoja doc (el primero, si uno está copiado), con sus etiquetas (<i>):
        con el texto solo, la cursiva de un título se perdía al aceptar."""
        out, block = {}, doc.firstBlock()
        while block.isValid():
            f = block.blockFormat()  # solo los títulos se vuelcan: volcar todos al abrir un capítulo largo tardaba
            if f.property(editor.HEADING) or re.match(r"<h\d", f.property(editor.OPENING) or "", re.I):
                k, lines = editor.source_of(block), editor.block_lines(block)
                if k is not None and len(lines) == 1 and editor.is_heading_line(lines[0]):
                    out.setdefault(k, convert.split_prefix(lines[0])[1].strip())
            block = block.next()
        return out

    def leave_titles(self):
        """Los títulos renombrados en la hoja que se deja: los demás capítulos y «Contenido» los toman al abrirse."""
        page = self.pages.get(self.current) if self.current else None
        if page and "titles" in page:
            for k, text in self.heading_texts(page["doc"]).items():
                if k in page["titles"] and text != page["titles"][k]:
                    self.renamed[k] = text

    def enter_titles(self, page):
        """La hoja que se abre toma los títulos renombrados en otra, como un paso de su deshacer: lo cargado no cambia
        (la clave de su historial) y al aceptar el título va como renombrado. No con su rehacer pendiente (se
        perdería) ni al deshacer de todo el libro."""
        doc = page["doc"]
        now = self.heading_texts(doc) if self.renamed and not self.stepping and not doc.isRedoAvailable() else {}
        stale = {k for k, text in now.items() if k in self.renamed and text != self.renamed[k]}
        if stale:  # la hoja ya es la de doc (open_section la puso): _set_block_text escribe en ella
            cursor, block = QTextCursor(doc), doc.firstBlock()
            cursor.beginEditBlock()
            while block.isValid():
                k = editor.source_of(block)
                lines = editor.block_lines(block) if k in stale else []
                if len(lines) == 1 and editor.is_heading_line(lines[0]):
                    stale.discard(k)  # solo el primero, como heading_texts
                    self.sheet._set_block_text(block, self.renamed[k])
                block = block.next()
            cursor.endEditBlock()
        page["titles"] = self.heading_texts(doc)

    def replay_history(self, doc, lines, look, levels=None):
        """El deshacer y el rehacer de otras veces en este capítulo, paso a paso, en el de su hoja: al reabrir el
        editor (o la aplicación) Ctrl+Z y Ctrl+Y siguen donde se dejaron, y «Mostrar cambios» compara con el
        principio. La hoja acaba como está el libro."""
        entry = history_entry(self.app.editor_history, "\n\n".join(line for _, line in lines))
        if entry is None:
            return
        versions, at, first = entry
        look.firsts, look.baseline = history_firsts(first, versions), _history_lines(first)
        doc.setUndoRedoEnabled(False)  # la más vieja es el principio: no se deshace más allá
        self.sheet.set_text(versions[0])
        doc.setUndoRedoEnabled(True)
        ahead = 0  # pasos tras el de ahora: se deshacen y quedan para rehacer
        for n, version in enumerate(versions[1:], 1):
            # la del libro, con los bloques de la carga: por versiones, un párrafo heredaba el de otro
            ahead += self.sheet.set_text(version, *((lines, levels) if n == at else ())) and n > at
        for _ in range(ahead):
            doc.undo()
        self.sheet.moveCursor(QTextCursor.MoveOperation.Start)

    def section_lines(self, start, end):
        """Líneas de la sección como se cargan en la hoja, [(bloque, línea)], y {bloque: tipo} de sus títulos. Un
        título se ve con el nombre de su fila: el que irá al EPUB (renombrado, mayúsculas corregidas). La sección
        -1..-1 es «Contenido»: los capítulos y subtítulos de la lista, un título por línea."""
        book, tree = self.app.book, self.app.tree
        if start < 0:
            heads = [i for i in tree.get_children() if book.blocks[int(i)].kind == "heading"
                     and tree.set(i, "inc") in (ON, OFF)]
            return [(int(i), self.head_line(int(i))) for i in heads], {int(i): tree.set(i, "inc") for i in heads}
        # Un título con su etiqueta (EPUB: <h1 class="lucida">) se ve como en el libro; los demás, con el nombre de la fila
        lines = [(k, self.head_line(k) if book.blocks[k].kind == "heading" and tree.exists(str(k))
                  and not book.blocks[k].opening else convert.section_text(book, k, k + 1)) for k in range(start, end)]
        levels = {k: tree.set(str(k), "inc") for k in range(start, end)
                  if book.blocks[k].kind == "heading" and tree.exists(str(k))}
        return lines, levels

    def head_line(self, k):
        """Línea de un título con fila: el nombre de la fila; con el formato de su bloque si dice lo mismo (cursiva
        puesta en el editor, que la fila no guarda)."""
        block, title = self.app.book.blocks[k], self.app.tree.set(str(k), "title")
        if "<" in block.html and not convert.NOTE.search(block.html) and _title_text(block.html) == title:
            return "# " + convert.line_unescape(block.html.replace(convert.SC_OPEN, "<sc>").replace(convert.SC_CLOSE, "</sc>"))
        return "# " + convert.LITERAL_LT.sub("&lt;", title)  # «<b>» escrito en el título es texto

    # Borrador: lo cambiado sin aceptar sobrevive a un cierre de la aplicación
    def write_draft(self, current=None):
        """Escribe el borrador con las secciones cambiadas; sin cambios lo borra. Un fallo no para el trabajo. Con la
        hoja web, el capítulo de ahora es lo escrito en ella (current)."""
        if not self.app.pdf or self.closed or not shiboken6.isValid(self.win):
            return
        if self.web_on and current is None:
            section, gen = self.current, self.web_gen

            def got(dumped):
                # Una respuesta tardía no puede convertirse en el borrador de otro capítulo.
                if not self.closed and self.current == self.web_section == section and self.web_gen == gen:
                    text = self.web_text(dumped)
                    self.write_draft(editor.dump(self.sheet.document()) if text is None else text)

            self.web.call("dump", done=got)
            return
        path = _draft_path(self.app.pdf)
        pages = []
        for (start, end), page in self.pages.items():
            # una vez: page_dirty la volcaba otra. También «Contenido» (los nombres) y el tipo de cada título: con el
            # texto solo, un renombrado allí o un Capítulo → Subtítulo no se recuperaban
            here = current is not None and (start, end) == self.current
            text = current if here else self.sheet.dumped(page["doc"])
            if self.page_dirty(page, text):
                pages.append({"start": start, "end": end, "lines": [line for _, line in page["lines"]], "text": text,
                              "levels": {str(k): v for k, v in self.levels_of(page["doc"]).items()}})
        # las cabeceras editadas en «Código HTML»
        shells = [[start, end, *shell] for (start, end), shell in self.shells.items()]
        try:
            if pages or shells:
                sidefiles.write_json(path, {"saved": datetime.now().isoformat(timespec="minutes"), "pages": pages,
                                   "shells": shells})
            else:
                path.unlink(missing_ok=True)
        except OSError as e:  # carpeta de solo lectura, OneDrive bloqueándolo
            self.tell(f"No se pudo guardar el borrador: {e.strerror or e}")

    @staticmethod
    def levels_of(doc):
        """{bloque: tipo} de los títulos de la hoja doc, como los da dump_levels."""
        out, block = {}, doc.firstBlock()
        while block.isValid():
            f, k = block.blockFormat(), editor.source_of(block)
            if f.property(editor.HEADING) and k is not None:
                out[k] = f.property(editor.LEVEL) or ON
            block = block.next()
        return out

    def drop_draft(self):
        if self.app.pdf:
            with contextlib.suppress(OSError):
                _draft_path(self.app.pdf).unlink(missing_ok=True)

    def recover_draft(self):
        """Si la aplicación se cerró con cambios sin aceptar, ofrece recuperarlos. Una sección vuelve solo si el
        libro la tiene igual que cuando se escribió el borrador: si no, el texto ya no encajaría en sus bloques."""
        if not self.app.pdf:
            return
        path = _draft_path(self.app.pdf)
        try:
            draft = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return  # sin borrador, o roto: nada que recuperar
        def listed(key):  # un borrador editado a mano o roto («pages»: 5) no cierra el editor
            found = draft.get(key) if isinstance(draft, dict) else None
            return found if isinstance(found, list) else []
        pages = [p for p in listed("pages") if isinstance(p, dict)]
        shells = [x for x in listed("shells") if isinstance(x, list) and len(x) == 5]
        try:
            when = datetime.fromisoformat(str(draft.get("saved"))).strftime("del %d/%m a las %H:%M")
        except (AttributeError, ValueError):
            when = "de una sesión anterior"
        if not (pages or shells) or not messagebox.askyesno(
                "Recuperar cambios", f"Hay cambios sin guardar {when}: la aplicación se cerró antes de aceptarlos."
                "\n\n¿Recuperarlos?", parent=self.win):
            self.drop_draft()
            return
        lost, blocks = 0, len(self.app.book.blocks)
        for p in pages:
            try:
                start, end, old = int(p["start"]), int(p["end"]), [str(x) for x in p["lines"]]
                text = escaped_tags(str(p["text"]))  # de antes de PR #58: «&» suelto en un atributo
            except (KeyError, TypeError, ValueError):
                lost += 1
                continue
            ok = 0 <= start < end <= blocks or start == end == -1  # -1: «Contenido»
            lines, levels = self.section_lines(start, end) if ok else ([], {})
            # same_tags: un borrador de antes de PR #58 traía los atributos sin escapar
            if not lines or [same_tags(line) for _, line in lines] != [same_tags(x) for x in old]:
                lost += 1
                continue
            saved = p.get("levels") if isinstance(p.get("levels"), dict) else {}
            wanted = {**levels, **{int(k): v for k, v in saved.items() if str(k).lstrip("-").isdigit() and v in (ON, OFF)}}
            doc, look = self.sheet.set_draft(lines, text, self.pictures(start, end), self.colors["muted"], wanted)
            self.pages[(start, end)] = {"doc": doc, "look": look, "lines": lines, "levels": levels}
            # como open_section: con «Deshacer de todo el libro» lo hecho aquí también cuenta
            doc.undoCommandAdded.connect(lambda key=(start, end): self.note_step(key))
        bounds = {tuple(s[1:3]) for s in self.sections}
        for start, end, name, head, foot in shells:
            if (start, end) in bounds and all(isinstance(x, str) for x in (name, head, foot)):
                self.shells[(start, end)] = (name, head, foot)
            else:
                lost += 1
        self.open_section(*self.current)
        if lost:
            what = "sección no se recuperó" if lost == 1 else "secciones no se recuperaron"
            messagebox.showinfo("Recuperar cambios", f"{lost} {what}: el libro cambió desde entonces.", parent=self.win)

    def show_chapter(self, row):
        """Indicador de la cinta: «☰ Capítulo 3 de 31 · Título ▾»."""
        chapters = sum(1 for s in self.sections if s[1] >= 0 and s[0] != FRONT)
        number = sum(1 for s in self.sections[:row + 1] if s[1] >= 0 and s[0] != FRONT) if row is not None else 0
        title = self.sections[row][0] if row is not None else self.app.tree.set(self.item, "title")
        special = row is not None and (title == FRONT or self.sections[row][1] < 0)  # «Inicio», «Contenido»
        where = title if special else f"Capítulo {number} de {chapters}"
        text = f"☰  {where}" if special else f"☰  {where} · {title}"
        # Ancho fijo con «…»: un título largo ensanchaba la cinta más que la pantalla (1366 px)
        # en pantalla completa va en la barra de abajo: más corto, para que quepa lo que dice la barra
        width = CHAPTER_WIDTHS[max(self.ribbon_level, 2) if getattr(self, "focused", False) else self.ribbon_level]
        # ▾ del QSS (botón «menu»): el texto deja sitio a sus márgenes (12 + 28 px)
        self.chapter_btn.setText(self.chapter_btn.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight,
                                                                           width - 44))
        self.chapter_btn.setToolTip(f"{where}: {title}. Clic para ir a otro capítulo")
        self.chapter_btn.setFixedWidth(width)
        self.update_review()  # la lista de capítulos («•» en los cambiados) se rehace al abrirla

    def step_section(self, delta, at_end=False):
        """Capítulo anterior o siguiente; at_end: con el cursor en su último párrafo (se llegó pasando páginas hacia
        atrás, y las vistas se quedan al final)."""
        row = next((n for n, s in enumerate(self.sections) if s[1:3] == self.current), None)
        if row is not None and 0 <= row + delta < len(self.sections):
            start, end = self.sections[row + delta][1:3]
            self.open_section(start, end, end - 1 if at_end and start >= 0 else None)

    def mark_changed(self):
        """Lista de capítulos: el de ahora elegido y «•» junto a los que tienen cambios sin guardar."""
        if not shiboken6.isValid(self.chapter_list):
            return
        self.chapter_list.clear()
        for n, (label, start, end, _) in enumerate(self.sections):
            page = self.pages.get((start, end))
            reviewed = self.app.tree.exists(str(start)) and self.app.tree.set(str(start), "ok")
            item = QListWidgetItem(("✓ " if reviewed else "") + label + ("  •" if page and self.page_dirty(page) else ""))
            item.setData(Qt.ItemDataRole.UserRole, n)
            item.setToolTip(label)
            self.chapter_list.addItem(item)
            if (start, end) == self.current:
                self.chapter_list.setCurrentItem(item)

    def page_dirty(self, page, text=None):
        """Detecta los cambios que leerá edit_section, incluidos los espacios de <pre>."""
        def lines(text):
            return [line for raw in text.splitlines() if (line := _strip_section_line(raw))]
        text = self.sheet.dumped(page["doc"]) if text is None else text
        return lines(text) != lines("\n\n".join(line for _, line in page["lines"])) or self.retyped(page)

    @staticmethod
    def retyped(page):
        """¿Algún título de la sección cambió de tipo (Capítulo ↔ Subtítulo)? Con el texto igual no contaba: Aceptar
        no lo guardaba."""
        block = page["doc"].firstBlock()
        while block.isValid():
            f = block.blockFormat()
            was = page["levels"].get(editor.source_of(block))
            if f.property(editor.HEADING) and was in (ON, OFF) and (f.property(editor.LEVEL) or ON) != was:
                return True
            block = block.next()
        return False

    def dirty(self):
        """¿Hay algo sin guardar? También lo escrito en la hoja web y aún no volcado (según su último sondeo)."""
        return ((self.web_on and self.web_dirty) or bool(self.shells) or (self.code.isVisible() and self.shell_changed())
                or self.code_pending() or any(self.page_dirty(page) for page in self.pages.values()))

    def changes(self):
        """Lo que cambió en las secciones visitadas, línea a línea frente a lo cargado: [[inicio, fin, texto]]
        de atrás adelante para edit_section, y {fila: título} de los títulos solo renombrados (conservan su
        tipo y su ✓)."""
        edits, titles, kinds, retype = [], {}, {}, {}
        self.toc_ignored = False  # líneas añadidas o quitadas en «Contenido»: no tocan el libro (save lo dice)
        for (start, _), page in self.pages.items():
            old = [line for _, line in page["lines"]]
            source = [k for k, _ in page["lines"]]  # bloque de cada línea cargada (en «Contenido», salteados)
            pairs = editor.dump_levels(page["doc"], self.sheet.all_lines(page["doc"]))  # [(línea, tipo o None)]
            new = [line for line, _ in pairs]
            seen = set()  # marcas ya puestas en esta sección: una copiada sale dos veces
            for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
                k = str(source[i1]) if i1 < len(source) else str(start + i1)
                if tag == "equal":  # un título igual puede haber cambiado de tipo (capítulo ↔ subtítulo)
                    for n in range(i2 - i1):
                        level, was = pairs[j1 + n][1], page["levels"].get(source[i1 + n])
                        if level in (ON, OFF) and was is not None and level != was:
                            retype[str(source[i1 + n])] = level
                    continue
                # en «Contenido», varios títulos seguidos renombrados son un tramo: antes se descartaban como quitados
                if (tag == "replace" and i2 - i1 == j2 - j1 and (start < 0 or i2 - i1 == 1)
                        and all(line.startswith("# ") for line in old[i1:i2] + new[j1:j2])
                        and all(self.app.tree.exists(str(source[i])) for i in range(i1, i2))):
                    for n in range(i2 - i1):
                        k = str(source[i1 + n])
                        titles[k] = new[j1 + n][2:].strip()
                        if pairs[j1 + n][1] in (ON, OFF):
                            retype[k] = pairs[j1 + n][1]
                elif start < 0:  # en «Contenido» solo se renombra: añadir o quitar líneas no toca el libro
                    self.toc_ignored = True
                    continue
                else:
                    # una ilustración movida (cortar y pegar) cae en otro tramo que el suyo, y una copiada sale dos
                    # veces: edit_section solo recupera una vez las de su tramo, y la otra se quedaba como un párrafo
                    # con el texto «[Ilustración N]»
                    moved = []
                    for line in new[j1:j2]:
                        _, img_tok, _ = convert.split_image_token(line)
                        m = img_tok or convert.TOKEN.fullmatch(line.strip())
                        key = m[0] if m else line.strip()
                        if m and (not start + i1 <= int(m[2]) < start + i2 or key in seen):
                            line = self.object_line(line)
                        seen.add(key)
                        moved.append(line)
                    edits.append([start + i1, start + i2, "\n\n".join(moved)])
                    kinds[start + i1] = [level for line, level in pairs[j1:j2] if editor.is_heading_line(line)]
        self.leave_titles()
        for k, title in self.renamed.items():  # en dos hojas con nombres distintos: el último escrito
            if str(k) in titles:
                titles[str(k)] = title
        edits.sort(reverse=True)
        return edits, titles, [kinds[e[0]] for e in edits], retype

    def changed_count(self):
        """Párrafos cambiados, nuevos o quitados en las secciones visitadas, frente a lo cargado."""
        count = 0
        for page in self.pages.values():
            old = [line for _, line in page["lines"]]
            new = [line for line in self.sheet.dumped(page["doc"]).split("\n\n") if line.strip()]
            count += sum(max(i2 - i1, j2 - j1) for op, i1, i2, j1, j2 in
                         difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes() if op != "equal")
        return count

    def save(self, then=None, stay=False):
        """Aplica solo lo que cambió: un párrafo rehecho pierde su página del PDF, y un título rehecho su tipo.
        then: lo que se hace tras guardar, con el editor cerrado o, con stay, aún abierto (la página nueva)."""
        if not stay and not self.confirm_close_css():
            return
        if getattr(self, "web_on", False):  # lo escrito en la hoja web, primero a la hoja
            self.flush_web(lambda: (self.web_done(), self.save(then, stay)))
            return
        if self.code.isVisible():  # el código, a la hoja como al volver a ella (lo recién escrito, lo deshecho)
            self.toggle_code()
            if self.code.isVisible():  # con un error: avisado, sigue abierto para arreglarlo
                return
        self.keep_history()
        self.dirty_toc = False
        if self.dirty():
            self.saved_paragraphs += self.changed_count()  # con stay se guarda más de una vez
            edits, titles, kinds, retype = self.changes()
            LOG.info("Editor: guarda %d cambios", len(edits))
            self.dirty_toc = self.toc_ignored
            self.app.apply_edits(edits, self.item, titles, follow=True, kinds=kinds, retype=retype,
                                 heads=[(start, shell) for (start, _), shell in self.shells.items()])
        if not stay:
            self.win.done(0)
        if self.dirty_toc:  # se veía como quitado o añadido y se descartaba sin decir nada; tras cerrar el editor: con
            # el aviso abierto en medio de Aceptar, sus temporizadores corrían con el libro ya cambiado
            messagebox.showinfo("Contenido", "En «Contenido» solo se renombran los capítulos: las líneas añadidas o "
                                "quitadas allí no cambian el libro. Para quitar un capítulo, cambia el tipo de su fila "
                                "en la lista.")
        if then:
            then()

    def merge_next(self):
        """Insertar → Capítulo → «Unir con el capítulo siguiente»: lo contrario de «Dividir el capítulo aquí», para un
        corte erróneo del PDF. Se guarda lo editado, el título del siguiente pasa a subtítulo (su fila en la lista, que
        con Ctrl+Z en la ventana principal vuelve a ser capítulo) y el editor sigue en el capítulo unido."""
        start, end = self.current or (-1, -1)
        blocks = self.app.book.blocks
        if start < 0 or end >= len(blocks):
            QApplication.beep()
            self.tell("No hay un capítulo siguiente con que unir este")
            return
        follows, heads = blocks[end], self.app.section_heads()

        def after_save():
            book = self.app.book
            k = next((i for i, b in enumerate(book.blocks) if b is follows), None)
            now = self.app.section_heads()
            # guardar rehace el bloque si su título se editó en la sesión: entonces, el mismo número de capítulo
            # shortcut: falla si se añadió y quitó un capítulo a la vez; seguir los índices de apply_edits si pasa
            if k is None and end in heads and len(now) == len(heads):
                k = now[heads.index(end)]
            if k is None or not self.app.tree.exists(str(k)):
                self.tell("No se pudo unir: el capítulo siguiente ya no está")
                return
            title = self.app.tree.set(str(k), "title")
            self.app.set_kind(str(k), OFF)
            self.app.update_reviewed()
            self.app.update_preview()
            # por su posición, no por identidad: guardar lo editado copia los bloques del capítulo (edit_section)
            self.reload_book(str(self.app.section_bounds(k)[0]))
            # corto: la barra de abajo lo cortaba; cómo separarlos, en la ayuda del menú
            self.tell(f"Unido: «{_title_text(title)}» queda como subtítulo")
        self.save(after_save, stay=True)

    def reload_book(self, item):
        """El libro cambió con el editor abierto (página nueva): las hojas cargadas son de los bloques de antes. Se
        rehacen los capítulos y se abre el de item, sin cerrar la ventana. Lo guardado ya está en el libro y su
        deshacer en la revisión (replay_history lo trae al volver a cada capítulo)."""
        self.drop_draft()  # el borrador es de los bloques de antes y ya está guardado
        self.pages, self.renamed, self.shells = {}, {}, {}
        self.book_undo, self.book_redo = [], []
        self.page_cache, self.file_starts = {}, None
        self.web_section, self.source_drawn, self.source_fast_key = None, None, None  # la web y el original, de nuevo
        self.load_issues()
        self.item, self.current = item, None
        self.sections = self.outline()
        self.navigation_before_quiet = None
        self.sync_navigation_history()
        self.open_section(*self.app.section_bounds(int(item)), int(item))

    def keep_history(self):
        """Al aceptar: el deshacer y el rehacer de cada capítulo tocado van a la revisión (replay_history)."""
        for (start, _), page in self.pages.items():
            doc = page["doc"]
            if start < 0 or page.get("mark") == (doc.availableUndoSteps(), doc.availableRedoSteps()):
                continue
            loaded = "\n\n".join(line for _, line in page["lines"])
            versions, at = undo_versions(doc, self.sheet.dumped)
            old = history_entry(self.app.editor_history, loaded)
            keep = self.kept_objects(versions[at])
            versions = [keep(v) for v in versions]
            history_add(self.app.editor_history, versions, at, keep(old[2] if old else versions[0]), loaded)

    def kept_objects(self, final):
        """Para el historial: las ilustraciones y separadores de cada versión que no casan con los de final (quitados
        o movidos al guardar) pasan a una línea que no depende de su número (object_line). Con su número, al reabrir
        y deshacer ese bloque ya no estaba o era otro: salían como el texto «[Ilustración N]»."""
        fixed = _history_lines(final)

        def keep(text):
            lines = _history_lines(text)
            for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, fixed, lines, autojunk=False).get_opcodes():
                if op != "equal":
                    lines[j1:j2] = [self.object_line(x) for x in lines[j1:j2]]
            return "\n\n".join(lines)
        return keep

    def object_line(self, line):
        """[Ilustración N] o [Separador N] como línea que no depende del número de su bloque: su imagen guardada
        ([Imagen nombre], [Separador nombre]) o el texto del separador. Las demás líneas, igual."""
        img_align, img_tok, _ = convert.split_image_token(line)
        m, blocks = img_tok or convert.TOKEN.fullmatch(line.strip()), self.app.book.blocks
        if not m or not 0 <= int(m[2]) < len(blocks):
            return line
        block = blocks[int(m[2])]
        if block.image:
            prefix = convert.IMAGE_ALIGNS.get(img_align, "") if block.kind != "break" else ""
            return f"{prefix}[{'Separador' if block.kind == 'break' else 'Imagen'} {self.sheet.store_picture(block.image)}]"
        text = html.unescape(convert.TAGS.sub("", block.html)).strip()
        return text if text and convert.SCENE_BREAK.fullmatch(text) else "* * *"

    def cancel(self, _=None, asked=False):
        if self.web_on and not asked:  # lo último escrito en la web cuenta: se pregunta a la hoja antes
            self.web.call("state", done=lambda st: (self.web_polled(st), self.cancel(asked=True)))
            return
        if not self.confirm_close_css():
            return
        if self.dirty() and not messagebox.askyesno(
                "Descartar cambios", "El texto tiene cambios sin guardar. ¿Descartarlos?", parent=self.win):
            return
        self.win.done(0)
