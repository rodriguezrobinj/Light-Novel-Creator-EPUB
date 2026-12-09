"""Edición y sincronización de la hoja web."""

import difflib
import html
import json
import re
from pathlib import Path

import shiboken6
from PySide6.QtCore import QEventLoop, QMimeData, QTimer
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication, QLabel, QMenu, QWidgetAction

from lnc.motor import convert
from lnc.editor import editor
from lnc.motor import faithful
from lnc.qt import qtk
from lnc.util import sidefiles
from lnc.qt import theme

from .settings import LOG, WEB_POLL_MS, WEB_TAB


def websheet_text_file(blocks):
    from lnc.editor import websheet  # aquí: websheet trae editor y Qt
    return websheet.text_file(blocks)


class WebMixin:
    """Mantiene sincronizadas la hoja web y la hoja Qt."""

    def web_undo(self, redo):
        """Deshacer (o rehacer) en la hoja web; sin nada que deshacer en Chromium, lo hecho por la hoja de Qt (lo que
        pasó por on_sheet, o lo escrito antes de cambiar de capítulo) se deshace allí."""
        gen, section = self.web_gen, self.current

        def done(ok):
            doc = self.sheet.document()
            if ok:
                # sincroniza al instante con la hoja de Qt (por ej. al deshacer alineación en Chromium)
                self.web.call("dump", done=lambda d: (self.web_on and not self.web_busy and gen == self.web_gen
                                                      and section == self.current and self.web_section == self.current
                                                      and self.take_web(d)))
                self.poll_web()
            elif not ok and self.book_wide():  # lo de otro capítulo: se pasa a él y se sigue en la hoja
                self.flush_web(lambda: (self.web_done(), self.book_step(redo)))
            elif not ok and (doc.isRedoAvailable() if redo else doc.isUndoAvailable()):
                self.on_sheet(self.sheet.redo if redo else self.sheet.undo)
        self.web.call("undo", redo, done=done)

    def web_align(self, how, toggle=False):
        """Alineación del párrafo nativa en Chromium (execCommand, dentro de su pila de deshacer)."""
        gen, section = self.web_gen, self.current

        def done(dumped):
            if (dumped and self.web_on and not self.web_busy and gen == self.web_gen
                    and section == self.current and self.web_section == self.current):
                self.take_web(dumped)
                self.poll_web()
        self.web.call("align", how, toggle, done=done)

    def reload_web_for_css(self):
        """Recarga la hoja web con el CSS actual del libro; si web_on está activo, vuelca antes de recargar."""
        if self.web is None or self.closed:
            return
        self.web_rev = None
        if hasattr(self.web, "profile_"):
            self.web.profile_.clearHttpCache()  # evita reutilizar la hoja .css anterior de la caché en memoria
        if not self.web_tab() or not self.current or self.current[0] < 0:
            return
        if self.web_on:
            in_css = self.css_panel_focused()

            def after_flush():
                if self.closed:
                    return
                if in_css:
                    self.web_done()
                if self.web_tab() and self.current and self.current[0] >= 0:
                    self.load_web(active=not in_css)
            self.flush_web(after_flush)
        else:
            self.load_web(active=False)

    def toggle_web(self):
        """La pestaña «Hoja web» del panel, o vuelta a «Original»."""
        if self.web is not None:
            self.side_tabs.setCurrentIndex(0 if self.web_tab() else WEB_TAB)

    def web_tab(self):
        # al cerrarse el editor aún llegan cambios de foco, con las pestañas ya borradas
        return self.web is not None and shiboken6.isValid(self.side_tabs) and self.side_tabs.currentIndex() == WEB_TAB

    def doc_rev(self):
        doc = self.sheet.document()
        return id(doc), doc.revision()

    def web_died(self):
        """El proceso de Chromium murió (memoria, GPU): se sigue en la hoja, que ya tiene lo escrito en la web hasta su
        último volcado, y la web se vuelve a cargar. Antes Aceptar y Cancelar esperaban su respuesta para siempre."""
        LOG.warning("Editor: la hoja web se cerró (Chromium); se sigue en la hoja")
        if self.web_on:
            self.web_done()
            self.sheet.setFocus()
        self.tell("Chromium se cerró: lo escrito en la hoja web sigue en la hoja")
        self.later("webview", 1000, self.refresh_web)  # cuando se pueda (WebSheet.recovering)

    def refresh_web(self):
        """La hoja web, sin el cursor en ella, enseña lo de la hoja: al cambiar de capítulo o tras escribir."""
        if self.closed or not self.web_tab() or self.web_on:
            return
        if self.current[0] < 0:
            self.web.show_note("«Contenido» es la lista de capítulos: se edita en la hoja de la izquierda.")
            return
        if self.web.recovering():  # recién muerto Chromium: cargar al momento cerraba la aplicación
            self.later("webview", 1000, self.refresh_web)
            return
        if self.web.loaded and self.web_section == self.current and self.web_rev == self.doc_rev():
            return
        self.load_web(active=False)

    def sync_web_live(self):
        """La hoja web, sin el cursor en ella, sigue a la hoja al momento: solo cambian los párrafos que cambiaron,
        sin recargar la página (recargar tardaba segundos y volvía arriba). Si algo no se puede (otro capítulo, una
        imagen nueva), se recarga."""
        if self.closed or self.web is None or self.web_on or not self.web_tab() or self.current[0] < 0:
            return
        if self.web_lines is None or self.web_section != self.current:
            self.refresh_web()
            return
        if not self.web.loaded:  # cargando: web_ready la pone al día (recargar en cada tecla no acababa nunca)
            return
        from lnc.editor import websheet
        new = [line for lines in self.sheet.all_lines() for line in lines]
        old = self.web_lines
        if new == old:
            return
        ops = []
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
            if op == "equal":
                continue
            fresh = new[j1:j2]
            if any((m := convert.object_match(line))
                   and line.strip() not in self.web_objects and m[0] not in self.web_objects for line in fresh):
                self.load_web(active=False)  # una ilustración que la página no tiene
                return
            ops.append([i1, i2, [websheet._element(line, self.web_objects, self.web_page) for line in fresh]])
        self.web_lines, self.web_rev = new, self.doc_rev()
        gen, section = getattr(self, "web_gen", 0), self.current

        def done(dumped):
            if (self.closed or self.web_section != section or self.current != section
                    or gen != getattr(self, "web_gen", 0) or self.web_lines is not new):
                return
            if dumped:
                # Compara dos volcados de Chromium, incluso si el foco ya entró en la hoja web.
                base = self.web_text(dumped, known=new)
                if base is not None:
                    self.web_base = base
            if self.web_on or not self.web_tab():
                return
            if not dumped:
                self.load_web(active=False)
                return
            if any(i2 - i1 != len(htmls) for i1, i2, htmls in ops):  # párrafos de más o de menos: avisos en su sitio
                self.web_marks()
            elif self.show_changes_action.isChecked():
                self.web.call("setChanges", *self.web_changes())
            self.web.call("here", self.web_index(self.sheet.textCursor().block()), False, self.here_color(),
                          self.here_cell())
        self.web.call("splice", ops[::-1], done=done)

    def activate_web(self):
        """El cursor entró en la hoja web: desde ahora la cinta y lo escrito van a ella. Si la hoja cambió desde que se
        cargó, antes se vuelve a cargar."""
        if self.web_on or not self.web_tab() or self.current[0] < 0:
            return
        if not self.web.loaded or self.web_section != self.current or self.web_rev != self.doc_rev():
            self.load_web(active=True)
            return
        self.web_on, self.web_home, self.web_dirty = True, None, False
        self.leaving = None  # lo de la última salida, ya hecho o perdido con la web
        if self.reading is not None:  # la voz iba por párrafos de la otra hoja
            self.stop_reading()
        self.web_poll.start(WEB_POLL_MS)
        self.web_marks()
        self.fit_ribbon_to_view()
        self.update_tools()

    def load_web(self, active=True):
        """Pone en la hoja web el capítulo de la hoja (con lo que lleve escrito). active: se escribe en ella."""
        from lnc.editor import websheet
        start, end = self.current
        if start < 0:
            return
        if self.web.recovering():  # recién muerto Chromium: cargar ya cerraba la aplicación
            self.later("webload", 1000, lambda: self.load_web(active))
            return
        lines = [line for line in editor.dump(self.sheet.document()).split("\n\n") if line.strip()]
        pictures = {}
        for line in lines:  # imágenes puestas en esta sesión: su archivo en la carpeta del programa
            _, _, img_pic = convert.split_image_token(line)
            m = img_pic or convert.PICTURE.fullmatch(line.strip())
            if m and editor.objects.IMAGES and (Path(editor.objects.IMAGES) / m[2]).is_file():
                data = (Path(editor.objects.IMAGES) / m[2]).read_bytes()
                pictures[line.strip()] = pictures[m[0]] = data
        files, objects, path, head, body = websheet.sources(self.app.book, start, end, lines, pictures,
                                                            self.app.horizontal_var.get())
        self.version_web_pictures(files, objects)
        if "webview" in self.pending:  # una carga para ver, pendiente: esta la sustituye
            qtk.cancel(self.pending.pop("webview"))
        css = faithful.HORIZONTAL_CSS if self.app.book.vertical and self.app.horizontal_var.get() else ""
        if self.app.box_style_var.get() == "Pantalla de juego":
            css += websheet.GAME_BOX_CSS
        text = websheet.page(lines, objects, head, body, path, css)
        self.note_scripts(files.get(path))  # el archivo original del capítulo: su head ya va sin <script>
        self.web_gen = getattr(self, "web_gen", 0) + 1
        self.web.load_sheet(files, path, text)
        self.web_lines, self.web_objects, self.web_page = lines, objects, path
        self.web_on, self.web_dirty, self.web_home = active, False, None
        self.web_base, self.web_section, self.web_rev = None, self.current, self.doc_rev()
        if active:
            self.web_poll.start(WEB_POLL_MS)
        else:
            self.web_poll.stop()

    def web_ready(self):
        """La hoja web cargó: sus marcas, el cursor en el párrafo del de la hoja y lo que esperaba (buscar)."""
        # volcado inicial devuelto síncronamente por SHEET_JS antes de cualquier tecla (evita carrera con web_base)
        self.web_base = self.web_text(self.web.initial_dump) if self.web.initial_dump else "\n\n".join(self.web_lines or [])
        self.web.call("here", self.web_index(self.sheet.textCursor().block()), not self.web_on, self.here_color(),
                      self.here_cell())
        if self.web_on and self.leaving is None:  # tras un clic en la hoja de Qt, el cursor se queda allí
            self.web.setFocus()
        self.web_marks()
        # goHome mueve el foco y el scroll en Chromium: solo cuando la hoja web está activa y sin otra selección pendiente
        if self.web_on and self.leaving is None and not self.web_then:
            self.web.call("goHome", self.web_index(self.sheet.textCursor().block()))
        if not self.web_on:  # lo escrito en la hoja mientras cargaba
            self.later("webview", 0, self.sync_web_live)
        then, self.web_then = self.web_then, None
        if then:  # el de sheet_to_web acaba con web_settled, ya con la selección puesta
            then()
        else:
            self.web_settled()

    def web_failed(self):
        """La carga de la hoja web falló: suelta la cola pendiente para que el editor no quede bloqueado."""
        self.web_then = None
        self.web_settled()

    def web_settled(self):
        """La hoja web volvió de on_sheet con su selección: lo pulsado mientras tanto, ahora."""
        self.web_busy = False
        if self.web_queue:
            queued = self.web_queue.pop(0)
            if isinstance(queued, tuple):
                self.do(queued[0], *queued[1])
            else:
                self.on_sheet(queued)

    def web_index(self, block):
        """Número del párrafo de la hoja web (hijo de la hoja, como los carga load_web) del bloque de la hoja."""
        if block.document() is not self.sheet.document():
            return 0
        block = editor.row_start(block)  # en una tabla, el de su fila: la línea la da su primera celda
        return sum(len(lines) for lines in self.sheet.all_lines()[:block.blockNumber()])

    def web_block(self, n):
        """El bloque de la hoja del párrafo n de la hoja web (al revés que web_index)."""
        doc = self.sheet.document()
        for k, lines in enumerate(self.sheet.all_lines()):
            n -= len(lines)
            if n < 0:
                return doc.findBlockByNumber(k)
        return doc.lastBlock()

    def poll_web(self):
        """Cada poco, con la hoja web a la vista: el estado de la cinta, las palabras nuevas que revisar, el borrador
        y el párrafo del cursor (el panel del original lo sigue)."""
        if not self.web_on:
            return
        self.web.call("state", done=self.web_polled)
        self.web.call("takeText", done=self.web_typed)

    def web_polled(self, st):
        if not self.web_on or not shiboken6.isValid(self.sheet):
            return
        self.web_state = json.loads(st) if st else {}
        self.web_dirty = bool(self.web_state.get("dirty"))
        self.update_tools()
        self.sync_undo()  # también Rehacer: antes solo Deshacer seguía a la web
        if self.web_state.get("wants") in ("undo", "redo"):  # Ctrl+Z o Ctrl+Y sin nada que hacer en Chromium
            self.web_undo(self.web_state["wants"] == "redo")
        if self.web_state.get("wants") == "paste":  # la hoja de Qt coloca tablas, varios párrafos e ilustraciones
            self.web.call("takePasted", done=self.web_paste)
        elif self.web_state.get("wants") == "paste_plain":
            self.do("paste_plain")
        wants = str(self.web_state.get("wants") or "").split()
        if len(wants) == 3 and wants[0] == "objeto" and wants[2].isdigit():  # Retroceso o Supr junto a un objeto
            n, back = int(wants[2]), wants[1] == "atrás"
            self.on_sheet(lambda: self.sheet.drop_object(self.web_block(n), back))
        if len(wants) == 3 and wants[0] == "anchos" and wants[1].isdigit():  # borde de columna arrastrado en la web
            try:
                widths = [float(w) for w in wants[2].split("-")]
            except ValueError:
                widths = []
            row = int(wants[1])
            self.on_sheet(lambda: self.sheet.set_widths(editor.table_of(self.web_block(row)), widths))
        if isinstance(self.reading, int) and self.web_state.get("i", -1) != self.reading:
            self.stop_reading()  # un clic o una tecla en otro párrafo: la voz se calla, como en la hoja
        home = self.web_state.get("home", -1)
        if home >= 0 and home != self.web_home:  # la hoja de Qt (oculta) al mismo párrafo: el panel dibuja su página
            self.web_home = home
            block = self.web_block(home)
            if block.isValid() and block != self.sheet.textCursor().block():
                self.sheet.setTextCursor(QTextCursor(block))

    def web_paste(self, data):
        """Pega en Qt los párrafos, ilustraciones y tablas que la hoja web no inserta por sí sola."""
        try:
            items = json.loads(data or "[]")
        except ValueError:
            return
        clip = items.get("clip") if isinstance(items, dict) else None
        if isinstance(clip, dict):
            mime = QMimeData()
            if clip.get("html"):
                mime.setHtml(clip["html"])
            if clip.get("text"):
                mime.setText(clip["text"])
            self.on_sheet(lambda: self.sheet.insertFromMimeData(mime))
            return
        lines = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            if item.get("token"):
                tok = str(item["token"]).strip()
                if convert.object_match(tok):
                    lines.append(tok)
                continue
            inner = str(item.get("html", ""))
            try:
                line = editor.from_code(f"<p>{inner}</p>").strip()
            except ValueError:  # una etiqueta de fuera partida entre párrafos: su texto solo
                line = html.unescape(re.sub(r"<[^>]*>", "", inner)).strip().replace("<", "&lt;")
            if line:
                lines.append(line)
        if not lines:
            return
        mime = QMimeData()
        mime.setData(editor.MIME, "\n\n".join(lines).encode("utf-8"))
        self.on_sheet(lambda: self.sheet.insertFromMimeData(mime))

    def web_text(self, dumped, known=None):
        """lnc.dump() como texto de la hoja (websheet.lines_of), o None si no se pudo."""
        from lnc.editor import websheet
        if not dumped:
            return None
        if known is None:
            known = [x for lines in self.sheet.all_lines() for x in lines]
        try:
            return websheet.lines_of(dumped, known)
        except ValueError as e:  # no debería pasar: Chromium siempre cierra sus etiquetas
            sidefiles.log_error(f"Hoja web: {e}")
            self.tell("No se pudo leer el cambio de la hoja web; revisa la hoja de la izquierda")
            return None

    def web_changes(self):
        """(n.º de los párrafos cambiados, HTML de antes de cada párrafo) de la hoja web, en su orden. Lo de antes, solo
        en el primero de los que vienen del mismo (Intro): la hoja web compara con él los que lo siguen; Chromium saca
        su texto como el de la hoja (notas, saltos)."""
        from lnc.editor import websheet
        removed = self.change_colors()[1]
        changed = {b.blockNumber() for b in self.sheet.changed_blocks()}
        marked, before, n, block = [], [], 0, self.sheet.document().firstBlock()
        deleted, gone, formats = self.sheet.look.deleted if self.sheet.look.changes else {}, [], []
        for lines in self.sheet.all_lines():
            original = editor.compared(block, self.sheet.look.firsts)
            head = original is not None and len(lines) == 1 and editor.original_group(block)[1] == 0
            above, below, joined = deleted.get(block.blockNumber(), ((), (), ()))
            if above or below:  # quitados enteros: encima o debajo de este, como en la hoja
                gone.append([n, " ¶ ".join(map(editor.removed_text, above)),
                             max(0, n + len(lines) - 1), " ¶ ".join(map(editor.removed_text, below))])
                # con ilustraciones o separadores: su imagen, en el CSS (attr() solo da texto)
                doc = self.sheet.document()
                pictures = [websheet.gone_css(editor.removed_pieces(side), removed, self.side_dark,
                                              lambda n: editor.object_image(doc, n)) for side in (above, below)]
                if any(pictures):
                    gone[-1] += pictures
            for line in lines:
                # uno unido (Retroceso o Supr) se compara con los dos de antes, como en la hoja: su texto no es nuevo
                before.append("".join(editor.to_code(x) for x in [original, *joined]) if head else None)
                if block.blockNumber() in changed:  # una ilustración puesta también: la hoja web la recuadra
                    marked.append(n)
                if block.blockNumber() in changed and not convert.object_match(line):
                    # mismo texto con otro formato (una palabra en cursiva): sus letras, como en la hoja; solo si
                    # la línea no lleva saltos ni etiquetas vacías, que en la web no son letras
                    if head and len(lines) == 1 and editor.plain_line(line) == block.text() == editor.plain_line(
                            original) and not set(block.text()) & {editor.VOID_CHAR, editor.LINE_BREAK, "\ufffc"}:
                        formats += [[n, a, size] for a, size in editor.format_spans(original, line)]
                n += 1
            block = block.next()
        return marked, before, gone, formats

    def web_marks(self):
        """Marcas de la hoja web, las mismas que las de la hoja: palabras que no están, avisos del informe (del color
        de su gravedad, en su trozo) y párrafos cambiados. Se pintan con resaltados de CSS: el HTML no cambia."""
        if self.web is None or not self.web.loaded:  # también cuando solo enseña la hoja: sus cambios a la vista
            return
        from lnc.editor import websheet
        colors = theme.mark_colors(self.app.dark)
        levels = list(convert.LEVELS)
        marked, before, gone, formats = self.web_changes()
        issues, self.web_issues, n = [], {}, 0
        block = self.sheet.document().firstBlock()
        for lines in self.sheet.all_lines():
            for line in lines:
                if not convert.object_match(line):
                    text = block.text()
                    for issue in self.block_issues(block):
                        start, end = issue.span or (0, len(text))
                        start, end = min(start, len(text)), min(end, len(text))
                        start, end = (start, end) if end > start else (0, len(text))
                        piece = text[start:end].replace(editor.VOID_CHAR, "").replace(editor.LINE_BREAK, "")
                        self.web_issues[len(self.web_issues)] = issue
                        issues.append({"id": len(self.web_issues) - 1, "i": n, "text": piece, "at": qtk.u16(text, start),
                                       "level": levels.index(issue.level) if issue.level in levels else 0})
                n += 1
            block = block.next()
        data = {"spell": sorted(w.lower() for w in self.unknown - self.ignored_words), "issues": issues,
                "changed": marked, "show": self.show_changes_action.isChecked(), "before": before, "gone": gone, "formats": formats,
                "del_css": websheet.DEL_CSS % ((theme.css_color(colors["removed"]),) * 2 + (colors["changed"],)),
                "colors": {"spell": self.sheet.tags.get("broken", {}).get("foreground", colors["Grave"]),
                           "change": theme.css_color(colors["added"])},
                "levels": [colors.get(level, colors["Grave"]) for level in levels]}
        self.web.call("setMarks", json.dumps(data))
        self.refill_nav()  # tras las marcas: el panel lista los avisos pintados

    def web_menu(self, pos):
        """Clic derecho en la hoja web, como en la hoja: sugerencias de la palabra que no está (ignorarla, añadirla al
        diccionario), cada aviso de ese punto con su explicación, arreglo e ignorar, y deshacer, cortar, copiar,
        pegar."""
        from PySide6.QtWebEngineCore import QWebEnginePage

        def show(data):
            if self.closed or not self.web_tab():
                return
            info = json.loads(data or "{}")
            word = info.get("word", "")
            menu = QMenu(self.web)
            self.context, self.context_word, self.context_cursor, self.context_wait = menu, word, None, None
            active_unknown = self.unknown - self.ignored_words
            unknown_low = {w.lower(): w for w in active_unknown}
            matched = word if word in active_unknown else unknown_low.get(word.lower())
            if matched:
                self.context_word = matched
                suggestions = self.suggestions.get(matched)
                if suggestions is None:
                    self.request_suggestions(first=matched)
                for suggestion in suggestions or ():
                    action = menu.addAction(suggestion, lambda s=suggestion: self.web.call("replaceWord", s))
                    font = action.font()
                    font.setBold(True)
                    action.setFont(font)
                if not suggestions:
                    wait = menu.addAction("Buscando sugerencias…" if suggestions is None else "Sin sugerencias")
                    wait.setEnabled(False)
                    self.context_wait = wait if suggestions is None else None
                menu.addAction("Ignorar", lambda w=matched: self.ignore_word(w))
                menu.addAction("Añadir al diccionario de la serie", lambda w=matched: self.add_word(w))
                menu.addSeparator()
            colors = theme.level_colors(self.app.dark)  # de texto: el naranja del subrayado se leía a 3:1
            for ident in info.get("issues", []):
                issue = self.web_issues.get(ident)
                if issue is None:
                    continue
                title = QLabel(f"● {issue.level} · {issue.title}")
                title.setStyleSheet(f"color: {colors[issue.level]}; font-weight: bold; padding: 6px 12px 2px 12px;")
                explain = QLabel(issue.problem)
                explain.setWordWrap(True)
                explain.setMaximumWidth(380)
                explain.setStyleSheet("padding: 0 12px 6px 12px;")
                for label in (title, explain):
                    action = QWidgetAction(menu)
                    action.setDefaultWidget(label)
                    menu.addAction(action)
                if issue.edit:
                    change = self.fix_preview(issue)
                    menu.addAction(f"Arreglar: «{change}»" if issue.edit[2] else "Arreglar: quitar este párrafo",
                                   lambda i=issue: self.on_sheet(lambda: self.fix_issue(i, go_next=False)))
                menu.addAction("Quitar comentario" if issue.kind == "comment" else "Ignorar este aviso",
                               lambda i=issue: (self.ignore_issue(i), self.web_marks()))
                menu.addAction("Aviso siguiente\tF8", self.next_issue)
                menu.addSeparator()
            page = self.web.page()
            self.web_menu_more(menu, info, word, page.selectedText())
            for item in (("Deshacer", QWebEnginePage.WebAction.Undo), ("Rehacer", QWebEnginePage.WebAction.Redo),
                         None, ("Cortar", QWebEnginePage.WebAction.Cut), ("Copiar", QWebEnginePage.WebAction.Copy),
                         ("Pegar", QWebEnginePage.WebAction.Paste), ("Pegar sin formato\tCtrl+Alt+V", None), None,
                         ("Seleccionar todo", QWebEnginePage.WebAction.SelectAll)):
                if item is None:
                    menu.addSeparator()
                elif item[1] is None:
                    menu.addAction(item[0], lambda: self.do("paste_plain")).setEnabled(
                        bool(QApplication.clipboard().text().strip()))
                else:
                    menu.addAction(item[0], lambda a=item[1]: page.triggerAction(a))
            menu.popup(self.web.mapToGlobal(pos))
        self.web.call("at", pos.x(), pos.y(), done=show)

    def web_menu_more(self, menu, info, word, selected=""):
        """Lo demás del clic derecho de la hoja (mark_menu) en la hoja web: cambiar la ilustración, comentario del
        párrafo, volver al original, sinónimos y glosario. Lo que cambia el texto pasa por la hoja de Qt (on_sheet),
        con el cursor donde se pulsó (lnc.at lo puso)."""
        token = convert.object_match(info.get("token", ""))
        if token and token[1] == "Ilustración":
            self.picture_menu(menu, int(token[2]), on_web=True)
        if info.get("home") is None:
            return
        block = self.web_block(info["home"])
        k = editor.source_of(block)
        if k is not None and editor._is_text(block) and self.app.book.blocks[k].kind == "p":
            has = any(i.kind == "comment" for i in self.block_issues(block))
            menu.addAction("Cambiar comentario…" if has else "Comentario…",
                           lambda: (self.edit_comment(block), self.web_marks()))
        if info.get("ruby"):  # el cursor ya está en él (lnc.at): como en la hoja de Qt
            menu.addAction("Editar furigana…", lambda: self.add_ruby())
            menu.addAction("Quitar furigana", lambda: self.on_sheet(
                lambda: self.sheet.set_ruby(self.sheet.textCursor().selectionStart(), "")))
        self.table_menu(menu, QTextCursor(block), selected)
        self.frame_menu(menu, QTextCursor(block), selected)
        if info.get("edited") or self.sheet.can_restore(block, self.loaded()):
            menu.addAction("Volver al original", lambda: self.on_sheet(self.restore_current))
        if word and word.isalpha() and word.lower() not in {w.lower() for w in self.unknown - self.ignored_words} and self.app.spanish():
            found = editor.synonyms(word)
            if found:
                sub = menu.addMenu(editor.synonyms_title(word))  # «Sinónimos de «correr»»: verbo conjugado
                for synonym in found:
                    shown = editor.match_case(word, synonym)
                    sub.addAction(shown, lambda s=shown: self.web.call("replaceWord", s))
        target = self._glossary_target(selected, word)
        if target:
            menu.addAction("Añadir al glosario de la serie", lambda t=target: self.add_to_glossary(t))
            menu.addAction("Ver todas las apariciones en el libro", lambda t=target: self.find_all_in_book(t))
        self.assistant_menu(menu, block, on_web=True)
        if menu.actions() and not menu.actions()[-1].isSeparator():
            menu.addSeparator()

    def on_sheet(self, fn):
        """fn() en la hoja de Qt: con la hoja web, sobre lo escrito en ella y con su selección, y vuelta a la web
        con el resultado y la selección. Así lo que Chromium no sabe hacer (versalitas, recuadro, unir…) también
        se hace desde la hoja web."""
        if not self.web_on:
            fn()
        elif self.web_busy:  # la anterior aún recarga la web: si no, esta volcaría la página vieja y la pisaría
            self.web_queue.append(fn)
        else:
            self.web_busy = True
            self.web_to_sheet(lambda: self.sheet_step(fn))

    def ask_on_sheet(self, ask):
        """on_sheet para un cuadro: ask() pregunta sobre la hoja de Qt (ya con lo de la web y su cursor) y devuelve el
        cambio (una función) o None. Solo un cambio recarga la web: cancelar la recargaba y perdía su rehacer."""
        def run():
            change = ask()
            if change:
                change()
        if not self.web_on:
            run()
        elif self.web_busy:
            self.web_queue.append(run)
        else:
            self.web_busy = True

            def then():
                try:
                    change = ask()
                except Exception:
                    self.web_settled()
                    raise
                if change:
                    self.sheet_step(change)
                else:
                    self.web_settled()
            self.web_to_sheet(then)

    def sheet_step(self, fn):
        try:
            fn()
        finally:  # aunque falle, la web vuelve y la cola sigue
            self.sheet_to_web()

    def web_to_sheet(self, then):
        """Lo escrito en la hoja web pasa a la de Qt, su selección también (websheet.positions), y luego then()."""
        from lnc.editor import websheet

        def got(data):
            info = json.loads(data or "{}")
            texts, (i, s, e), to = info.get("texts", []), info.get("at") or (-1, 0, 0), info.get("to")
            line_map = info.get("lines")  # índice efectivo en la hoja de Qt (salta párrafos vacíos)

            def at(n, pos):  # posición en la hoja de Qt de pos del párrafo n de la web
                qt_n = line_map[n] if line_map and 0 <= n < len(line_map) else n
                block, web = self.web_block(qt_n), texts[n] if n < len(texts) else ""
                text, segments = editor.row_text(block)  # una fila de tabla: sus celdas, cada una en su párrafo
                table = websheet.positions(web, text)
                return editor.row_position(text, segments, table[min(qtk.from_u16(web, pos), len(table) - 1)])

            def flushed():
                if 0 <= i < len(texts):
                    cursor = self.sheet.textCursor()
                    cursor.setPosition(at(i, s))
                    cursor.setPosition(at(*to) if to else at(i, e), QTextCursor.MoveMode.KeepAnchor)
                    self.sheet.setTextCursor(cursor)
                then()
            self.flush_web(flushed)
        self.web.call("texts", done=got)

    def sheet_to_web(self):
        """Vuelve a cargar la hoja web con la hoja de Qt, con su selección."""
        from lnc.editor import websheet
        cursor, doc = self.sheet.textCursor(), self.sheet.document()
        ends = []
        for pos in (cursor.selectionStart(), cursor.selectionEnd()):
            block = doc.findBlock(pos)
            text, segments = editor.row_text(block)
            ends.append((self.web_index(block), text, editor.row_offset(segments, block, pos - block.position())))

        def place():
            def got(data):
                texts = json.loads(data or "{}").get("texts", [])
                spots = []
                for n, qt, pos in ends:
                    if n >= len(texts):
                        self.web_settled()
                        return
                    at = websheet.web_position(websheet.positions(texts[n], qt), qtk.from_u16(qt, pos))
                    spots.append((n, qtk.u16(texts[n], at)))
                (i, a), (j, z) = spots
                self.web.call("select", i, a, z, j, done=lambda _: self.web_settled())
            self.web.call("texts", done=got)
        self.web_then = place
        # con el clic ya en la hoja (o saliendo de la web), se recarga sin darle el cursor
        self.load_web(active=self.web_on and self.leaving is None)

    def flush_web(self, then):
        """Lo escrito en la hoja web pasa a la hoja de Qt (si cambió) y luego then()."""
        # sin página cargada o de otro capítulo: no se vuelca (evita pisar el capítulo nuevo con el DOM viejo)
        if not self.web.loaded or self.web_section != self.current or self.web_base is None:
            then()
            return
        gen, section = getattr(self, "web_gen", 0), self.current

        def got(dumped):
            if (gen == getattr(self, "web_gen", 0) and section == self.current
                    and self.web_section == self.current):
                self.take_web(dumped)
            then()
        self.web.call("dump", done=got)

    def take_web(self, dumped):
        """lnc.dump() de la hoja web, a la hoja de Qt si se escribió en la web desde que cargó."""
        if self.web_section != self.current:
            return
        text = self.web_text(dumped)
        changed = self.web_base is None or text != self.web_base
        doc = self.sheet.document()
        prev = self.sheet.last_edit.get(doc) if text is not None and changed else None
        prev_lines = self.sheet.trail_lines(doc, *prev) if prev else ""  # el de la hoja de Qt, antes de lo de la web
        self.sheet.trail_hold = True  # llega de golpe: las vueltas, de la web (web_trail)
        try:
            put = text is not None and changed and self.sheet.set_text(text)
        finally:
            self.sheet.trail_hold = False
        if put:
            # antes de rehome: los n.º de lnc.takeEdits son los de la hoja de Qt de ahora
            self.web.call("takeEdits", done=lambda data: self.web_trail(doc, prev, prev_lines, data))
            self.web.call("rehome")  # la hoja de Qt ya tiene los párrafos de ahora
            self.web_home = None
        if text is not None:
            self.web_base, self.web_rev = text, self.doc_rev()  # las dos hojas, iguales
            self.web_lines = [line for lines in self.sheet.all_lines() for line in lines]

    def web_trail(self, doc, prev, prev_lines, data):
        """Las vueltas de párrafo escritas en la hoja web (lnc.takeEdits) al rastro de la hoja (Sheet.trail): lo de la
        web llega de golpe, varios párrafos a la vez, y el orden solo lo sabe Chromium. prev: (clave, bloque) del
        último tocado en la hoja de Qt y prev_lines cómo estaba antes de lo de la web."""
        if not shiboken6.isValid(self.sheet) or doc is not self.sheet.document():
            return
        try:
            edits = json.loads(data or "{}")
        except ValueError:
            return

        def key(n):
            return editor.trail_key(self.web_block(n))
        if prev and edits.get("first", -1) >= 0 and key(edits["first"]) != prev[0]:
            self.sheet.trail_note(doc, prev[0], prev_lines)
        for end in edits.get("ends", []):
            self.sheet.trail_note(doc, key(end["line"]), self.web_text(json.dumps([end["item"]])) or "")
        if edits.get("last", -1) >= 0:
            block = self.web_block(edits["last"])
            self.sheet.last_edit[doc] = (editor.trail_key(block), block)

    def web_done(self):
        """La hoja web deja de ser donde se escribe; sigue a la vista si su pestaña lo está."""
        self.web_gen = getattr(self, "web_gen", 0) + 1
        self.web_on, self.web_dirty, self.web_busy, self.web_queue = False, False, False, []
        self.web_poll.stop()
        self.fit_ribbon_to_view()
        self.update_tools()

    def web_shown(self):
        return self.side_web is not None and self.side_tabs.currentIndex() == 1

    def sync_web(self):
        """Pregunta a la hoja web si tiene cambios ahora mismo (como mucho 1 s): cerrar la ventana no espera al
        sondeo, y lo escrito en el último medio segundo no contaba."""
        if not self.web_on:
            return
        loop = QEventLoop()
        self.web.call("state", done=lambda st: (self.web_polled(st), loop.quit()))
        QTimer.singleShot(1000, loop.quit)
        loop.exec()
