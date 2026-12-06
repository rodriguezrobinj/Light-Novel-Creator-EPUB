"""Búsqueda, reemplazo y consultas guardadas."""

import collections
import contextlib
import json

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFrame,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QVBoxLayout,
)

from lnc.editor.editor.sheet_editing import EditingMixin
from lnc.motor import convert
from lnc.qt import qtk
from lnc.qt import theme
from lnc.qt.qtk import Dialog, messagebox
from lnc.qt.qtk import button as _button, label as _label, row as _row

PREVIEW = True  # vista previa con casillas antes de reemplazar en el libro (las pruebas la quitan)


@contextlib.contextmanager
def _waiting():
    """Cursor de espera mientras se recorren los capítulos: la ventana no responde ese rato."""
    QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
    try:
        yield
    finally:
        QApplication.restoreOverrideCursor()


class SearchMixin:
    """Busca y reemplaza texto en el libro."""

    def find_bar(self):
        """Barra de buscar y reemplazar bajo la cinta (Ctrl+F, Ctrl+H): todos los capítulos, uno a uno."""
        bar = self.find_frame = QFrame(objectName="ribbon")
        self.find_entry, self.replace_entry = QLineEdit(), QLineEdit()
        self.find_entry.setPlaceholderText("Buscar en el libro")
        self.find_entry.setClearButtonEnabled(True)
        self.replace_entry.setPlaceholderText("Reemplazar por")
        self.replace_entry.setClearButtonEnabled(True)
        self.find_entry.returnPressed.connect(lambda: self.find(1))
        self.find_info = _label("", "muted")
        self.whole_box, self.case_box = QCheckBox("Palabra completa"), QCheckBox("Mayúsculas")
        self.case_box.setToolTip("Distinguir mayúsculas y minúsculas")
        self.regex_box = QPushButton("Regex", objectName="chip", checkable=True)
        self.regex_box.setToolTip(r"Expresión regular: \d+ cifras, (\w+) una palabra… En el reemplazo, \1 es lo "
                                  "del primer paréntesis")
        self.saved_menu = QMenu(bar)
        self.saved_menu.aboutToShow.connect(self.fill_saved_searches)
        self.saved_btn = qtk.menu_button("Guardadas", self.saved_menu)
        self.saved_btn.setToolTip("Búsquedas guardadas: cargar una, guardar esta o aplicar varias a la vez")
        self.fill_saved_searches()
        for widget in (self.find_entry, self.replace_entry, self.regex_box):  # la expresión se revisa al escribirla
            (widget.toggled if widget is self.regex_box else widget.textChanged).connect(lambda _: self.regex_error())
        close = _button("✕", lambda: (bar.hide(), self.focus_page()))
        close.setToolTip("Cerrar (Esc)")
        all_btn = self.find_all_btn = _button("Ver todos", self.show_all_matches)
        all_btn.setToolTip("Lista de todos los resultados del libro")
        bar.setLayout(_row(self.find_entry, qtk.ArrowButton(-1, lambda: self.find(-1), "Anterior"),
                           qtk.ArrowButton(1, lambda: self.find(1), "Siguiente"),
                           all_btn, self.whole_box, self.case_box, self.regex_box, self.saved_btn,
                           self.replace_entry, _button("Reemplazar", self.replace_one),
                           _button("Reemplazar todo", self.replace_everywhere), self.find_info, 1, close,
                           margins=(10, 6, 10, 6)))
        self.escape_closes(bar, self.find_entry, self.replace_entry)
        bar.hide()
        return bar

    def reset_find_bar(self):
        for entry in (self.find_entry, self.replace_entry):
            entry.clear()
        for box in (self.whole_box, self.case_box, self.regex_box):
            box.setChecked(False)
        self.find_entry.setPlaceholderText("Buscar en el libro")
        self.find_info.clear()
        self.find_all_btn.setEnabled(True)
        self.saved_btn.setEnabled(True)

    def bind_find_keys(self, code):
        """Ctrl+F y Ctrl+H en un editor de código (HTML o CSS): no pasa por Sheet.keyPressEvent, y uno de ventana
        chocaría con el de la hoja web (dos atajos iguales a la vez: Qt no dispara ninguno)."""
        for key, replace in (("Ctrl+F", False), ("Ctrl+H", True)):
            QShortcut(QKeySequence(key), code, lambda r=replace: self.show_find_bar(r),
                      context=Qt.ShortcutContext.WidgetShortcut)

    def code_target(self):
        """El editor de código donde está el usuario: el panel de CSS con el foco o la vista Código HTML; None si
        es la hoja (o la web)."""
        css = getattr(self, "_css_code", None)
        if self.css_panel_focused() and css is not None and shiboken6.isValid(css):
            return css
        return self.code if self.code.isVisible() else None

    def find_code(self):
        """El editor de código donde busca la barra (el que tenía el foco al abrirla, si sigue a la vista), o None:
        la hoja y los demás capítulos."""
        target = getattr(self, "find_in", None)
        if target is not None and shiboken6.isValid(target) and target.isVisible():
            return target
        if target is not None:  # se cerró (el panel de CSS): seguir en el libro cambiaría sin avisar qué se reemplaza
            self.find_in = None
            self.find_frame.hide()
            self.tell("Se cerró el código en el que buscabas: Ctrl+F para buscar de nuevo")
            QApplication.beep()
            return False
        return self.code if self.code.isVisible() else None

    def show_find_bar(self, replace):
        self.find_in = self.code_target()  # antes de hide_bars: el foco aún está en el código
        self.hide_bars()
        self.find_frame.show()
        cursor = (self.find_in or self.sheet).textCursor()
        chosen = self.web.page().selectedText() if self.web_on and not self.find_in else cursor.selectedText()
        in_code = self.find_in is not None
        self.find_entry.setPlaceholderText("Buscar en el CSS" if in_code and self.find_in is not self.code
                                           else "Buscar en el código" if in_code else "Buscar en el libro")
        for widget in (self.find_all_btn, self.saved_btn):  # recorren el libro, no el código
            widget.setEnabled(not in_code)
        if chosen and "\u2029" not in chosen and "\n" not in chosen:
            self.find_entry.setText(chosen)
        (self.replace_entry if replace and self.find_entry.text() else self.find_entry).setFocus()
        self.find_entry.selectAll()

    def find_term(self, term, delta=1, whole=False, case=False, regex=False):
        """Busca la siguiente (o anterior) aparición de term en el capítulo y, al acabarse, en los demás, sin tocar
        los campos de la barra Buscar."""
        if not term:
            return False
        pattern = self.compile_search(term, whole, case, regex)
        if self.web_on:
            self.web_find(delta, pattern=pattern)
            return True
        if self.sheet.find_next(term, delta < 0, whole, case, regex):
            self.sheet.ensureCursorVisible()
            return True
        order = [s[1:3] for s in self.sections if s[1] >= 0]
        here = order.index(self.current) if self.current in order else 0
        for step in range(1, len(order) + 1):
            start, end = order[(here + step * delta) % len(order)]
            if pattern.search(self.searchable(start, end)):
                self.open_section(start, end)
                self.sheet.moveCursor(QTextCursor.MoveOperation.Start if delta > 0 else QTextCursor.MoveOperation.End)
                if self.sheet.find_next(term, delta < 0, whole, case, regex):
                    self.sheet.ensureCursorVisible()
                    return True
        return False

    def find_all_in_book(self, term):
        """Abre la barra Buscar con term y muestra todas sus apariciones en el libro."""
        term = (term or "").strip()
        if not term:
            return
        self.hide_bars()
        self.find_frame.show()
        self.regex_box.setChecked(False)
        self.case_box.setChecked(False)
        self.whole_box.setChecked(bool(term[0].isalnum() and term[-1].isalnum()))
        self.find_entry.setText(term)
        self.show_all_matches()

    def find(self, delta):
        """Siguiente (o anterior) aparición en la hoja; al acabarse, sigue en los capítulos siguientes."""
        term = self.find_entry.text()
        if not term or self.regex_error():
            return False
        code = self.find_code()
        if code is False:
            return False
        if code is not None:
            return self.code_find(code, term, delta)
        if self.web_on:
            self.web_find(delta)
            return True
        if self.sheet.find_next(term, delta < 0, *self.find_options()):
            self.find_info.setText("")
            return True
        order = [s[1:3] for s in self.sections]
        here = order.index(self.current) if self.current in order else 0
        for step in range(1, len(order) + 1):
            start, end = order[(here + step * delta) % len(order)]
            if self.find_pattern().search(self.searchable(start, end)):
                self.open_section(start, end)
                self.sheet.moveCursor(QTextCursor.MoveOperation.Start if delta > 0 else QTextCursor.MoveOperation.End)
                if self.sheet.find_next(term, delta < 0, *self.find_options()):
                    self.find_info.setText("")
                    return True
        self.find_info.setText("Sin resultados")
        QApplication.beep()
        return False

    def code_find(self, code, term, delta):
        """Siguiente (o anterior) aparición en el editor de código; al acabarse, vuelve a empezar en él: el código
        es solo el de este capítulo (o la hoja de estilo)."""
        whole, case, regex = self.find_options()
        found = EditingMixin._find(code, term, code.textCursor(), delta < 0, whole, case, regex)
        if found.isNull():
            start = QTextCursor(code.document())
            start.movePosition(QTextCursor.MoveOperation.End if delta < 0 else QTextCursor.MoveOperation.Start)
            found = EditingMixin._find(code, term, start, delta < 0, whole, case, regex)
        if found.isNull():
            self.find_info.setText("Sin resultados")
            QApplication.beep()
            return False
        code.setTextCursor(found)
        code.ensureCursorVisible()
        self.find_info.setText("")
        return True

    def code_replace_all(self, code, term, new):
        """Reemplazar todo en el editor de código, sin vista previa (es un solo texto a la vista): un paso de
        deshacer."""
        hits = EditingMixin.matches(code, term, new, *self.find_options())
        edit = QTextCursor(code.document())
        edit.beginEditBlock()
        EditingMixin.apply_matches(code.document(), hits)
        edit.endEditBlock()
        self.find_info.setText(convert.counted(len(hits), "reemplazo"))

    def web_find(self, delta, fresh=False, count=None, pattern=None):
        """Buscar en la hoja web: la expresión de Python sobre el texto de cada párrafo (lo mismo que en la hoja) y
        el resultado elegido en Chromium. Sin más en el capítulo, sigue en los siguientes. fresh: desde el principio
        (o el final) del capítulo recién abierto; count: el resultado número count del capítulo («Todos»)."""
        pattern = pattern or self.find_pattern()

        def got(data):
            info = json.loads(data or "{}")
            texts, (i, s, e) = info.get("texts", []), info.get("at") or (-1, 0, 0)
            if fresh or count is not None:
                i, s, e = (-1, 0, 0) if delta > 0 else (len(texts), 0, 0)
            elif 0 <= i < len(texts):  # Chromium cuenta en UTF-16: un emoji vale dos
                s, e = qtk.from_u16(texts[i], s), qtk.from_u16(texts[i], e)
            hits = [(n, m.start(), m.end()) for n, t in enumerate(texts) for m in pattern.finditer(t) if m.end() > m.start()]
            if count is not None:
                hit = hits[count] if count < len(hits) else None
            elif delta > 0:
                hit = next((h for h in hits if (h[0], h[1]) >= (i, e)), None)
            else:
                hit = next((h for h in reversed(hits) if (h[0], h[2]) <= (i, s)), None)
            if hit:
                n, a, z = hit
                self.web.call("select", n, qtk.u16(texts[n], a), qtk.u16(texts[n], z))
                self.find_info.setText("")
                return
            if not fresh and count is None and self.web_other_chapter(delta, pattern):
                return
            self.find_info.setText("Sin resultados")
            QApplication.beep()
        self.web.call("texts", done=got)

    def web_other_chapter(self, delta, pattern):
        """Abre en la hoja web el siguiente capítulo (o anterior) con resultados y elige el primero (o el último)."""
        order = [s[1:3] for s in self.sections if s[1] >= 0]
        here = order.index(self.current) if self.current in order else 0
        for step in range(1, len(order) + 1):
            start, end = order[(here + step * delta) % len(order)]
            if (start, end) == self.current:  # vuelta entera: desde el principio del de ahora
                self.web_find(delta, fresh=True, pattern=pattern)
                return True
            if pattern.search(self.searchable(start, end)):
                self.web_then = lambda: self.web_find(delta, fresh=True, pattern=pattern)
                self.open_section(start, end)
                return True
        return False

    def replace_one(self):
        """Cambia la aparición elegida y busca la siguiente, como Word."""
        term = self.find_entry.text()
        if not term or self.regex_error():
            return
        code = self.find_code()
        if code is False:
            return
        if code is not None:  # lo elegido, si es un resultado, cambia; luego al siguiente
            cursor, (whole, case, regex) = code.textCursor(), self.find_options()
            # resultado de verdad: el que hallaría Buscar desde su inicio («Palabra completa»: no «foo» en «foobar»)
            start = QTextCursor(code.document())
            start.setPosition(cursor.selectionStart())
            hit = EditingMixin._find(code, term, start, False, whole, case, regex)
            if cursor.hasSelection() and (hit.selectionStart(), hit.selectionEnd()) == (cursor.selectionStart(),
                                                                                         cursor.selectionEnd()):
                text = EditingMixin._replacement(term, self.replace_entry.text(), cursor, case, regex)
                if text is not None:
                    cursor.insertText(text)
            self.find(1)
            return
        if self.web_on:
            self.web_replace()
            return
        if not self.sheet.replace_current(self.find_entry.text(), self.replace_entry.text(), *self.find_options()):
            self.find(1)
            return
        self.find(1)

    def web_replace(self):
        """Reemplazar en la hoja web: si lo elegido es un resultado, lo cambia (con \\1 de la expresión), y busca el
        siguiente."""
        pattern, new = self.find_pattern(), self.replace_entry.text()

        def got(data):
            info = json.loads(data or "{}")
            texts, (i, s, e) = info.get("texts", []), info.get("at") or (-1, 0, 0)
            if 0 <= i < len(texts):
                s, e = qtk.from_u16(texts[i], s), qtk.from_u16(texts[i], e)
            m = pattern.match(texts[i], s) if 0 <= i < len(texts) and e > s else None
            if m and m.end() == e:
                self.web.call("replaceSel", m.expand(new) if self.regex_box.isChecked() else new)
            self.web_find(1)
        self.web.call("texts", done=got)

    def replace_everywhere(self):
        """Cambia las apariciones de todos los capítulos que se dejen marcadas en la vista previa; cada capítulo, un
        paso de su deshacer."""
        term, new = self.find_entry.text(), self.replace_entry.text()
        if not term or self.regex_error():
            return
        if (code := self.find_code()) is False:
            return
        if code is not None:
            self.code_replace_all(code, term, new)
            return
        if self.web_on:  # en las hojas de Qt de cada capítulo, con lo escrito en la web, y luego otra vez la web
            self.flush_web(lambda: (self.web_done(), self.replace_everywhere(), self.load_web()))
            return
        entry = {"name": "", "find": term, "replace": new, "whole": self.whole_box.isChecked(),
                 "case": self.case_box.isChecked(), "regex": self.regex_box.isChecked()}
        plan = self.choose_matches("Reemplazar todo", [entry])
        if plan is False:
            return
        here, total, self.plan_kept = self.current, 0, 0
        with _waiting():  # cargar o cambiar cada capítulo tarda un par de segundos en un libro
            for _, start, end, _ in self.sections:
                # «Contenido» no: refleja los títulos, que ya cambian en sus capítulos (y lo desmarcado volvía por él)
                if start >= 0 and self.find_pattern().search(self.searchable(start, end)):
                    self.open_section(start, end, quiet=True)
                    total += self.sheet.replace_all(term, new, *self.find_options(), choose=self.planned(plan, start, 0))
            self.open_section(*here)
            self.find_info.setText(f"{convert.counted(total, 'reemplazo')}" + self.kept_note())
            self.mark_changed()

    def preview_matches(self, entries):
        """Lo que cambiarían entries (búsquedas en orden) en el libro, sin cambiar nada: ([(capítulo, inicio, n.º de
        búsqueda, hit de Sheet.matches)], {(inicio, n.º de búsqueda): hits}). Cada búsqueda mira una copia del
        capítulo con las anteriores ya hechas, como quedará al aplicarlas."""
        here, rows, plan = self.current, [], {}
        compiled = [self.compile_search(e["find"], e["whole"], e["case"], e["regex"]) for e in entries]
        for title, start, end, _ in self.sections:
            if start < 0 or not any(pat.search(self.searchable(start, end)) for pat in compiled):
                continue
            if (start, end) not in self.pages:  # cargado de paso: el reemplazo lo usa sin volver a cargarlo
                self.open_section(start, end, quiet=True)
            copy = self.pages[(start, end)]["doc"].clone()
            for i, e in enumerate(entries):
                hits = self.sheet.matches(e["find"], e["replace"], e["whole"], e["case"], e["regex"], doc=copy)
                plan[(start, i)] = (hits, set())
                rows += [(title, start, i, hit) for hit in hits]
                self.sheet.apply_matches(copy, hits)
        if here is not None and here != self.current:
            self.open_section(*here)
        return rows, plan

    def planned(self, plan, start, i):
        """choose de Sheet.replace_all para la búsqueda i en el capítulo start según la vista previa: lo marcado. Un
        párrafo que ya no está como en la vista previa (cambió porque se desmarcó algo de una búsqueda anterior) no
        se toca: no se cambia nada que no se haya visto; plan None (sin vista previa): todo."""
        if plan is None:
            return None
        shown, off = plan.get((start, i), ([], set()))
        before = collections.defaultdict(list)
        for hit in shown:
            before[hit[0]].append(hit[1:])

        def choose(hits):
            now, keep = collections.defaultdict(list), []
            for hit in hits:
                now[hit[0]].append(hit)
            for number, found in now.items():
                if [h[1:] for h in found] != before.get(number):
                    self.plan_kept += len(found)
                    continue
                keep += [h for h in found if (h[0], h[1]) not in off]
            return keep
        return choose

    def kept_note(self):
        """« · N sin cambiar» si la vista previa dejó párrafos que cambiaron por una búsqueda anterior desmarcada."""
        n = getattr(self, "plan_kept", 0)
        return f" · {n} sin cambiar: dependían de otra desmarcada" if n else ""

    def choose_matches(self, title, entries):
        """Vista previa antes de reemplazar en el libro: cada aparición con su capítulo y lo de alrededor, todas
        marcadas. Devuelve el plan para planned ({(capítulo, n.º de búsqueda): (hits, {(párrafo, n.º) desmarcados})}),
        None sin vista previa (se cambia todo) o False si se cancela."""
        if not PREVIEW:
            return None
        with _waiting():  # cargar o cambiar cada capítulo tarda un par de segundos en un libro
            rows, plan = self.preview_matches(entries)
        if not rows:
            return plan
        win = self.matches_window = Dialog(self.win)
        win.setWindowTitle(title)
        win.resize(theme.DIALOG["m"][0], 460)
        listing = QListWidget()
        listing.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        listing.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)  # con barra, Qt no recorta con «…»
        chapters = len({r[1] for r in rows})
        for chapter, start, i, (number, n, text, a, b, new) in rows:
            a, b = qtk.from_u16(text, a), qtk.from_u16(text, b)
            before = ("…" if a > 40 else "") + text[max(0, a - 40):a]
            after = text[b:b + 40] + ("…" if len(text) > b + 40 else "")
            name = f"{entries[i]['name']} · " if len(entries) > 1 else ""
            item = QListWidgetItem(f"{chapter} · {name}{before}[{text[a:b]} → {new}]{after}")
            item.setToolTip(text)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked)
            item.setData(Qt.ItemDataRole.UserRole, (start, i, number, n))
            listing.addItem(item)

        def count():
            n = sum(listing.item(r).checkState() == Qt.CheckState.Checked for r in range(listing.count()))
            ok.setText(f"Reemplazar ({n})")
            ok.setEnabled(n > 0)

        def mark_all(on):
            listing.blockSignals(True)  # una cuenta al final, no una por casilla (miles en un libro)
            for r in range(listing.count()):
                listing.item(r).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)
            listing.blockSignals(False)
            count()

        ok = _button("", win.accept, "primary")
        listing.itemChanged.connect(lambda _: count())
        count()
        win.parts = {"list": listing, "ok": ok}
        column = QVBoxLayout(win)
        m = theme.SPACE["pad"]
        column.setContentsMargins(m, m, m, m)
        column.setSpacing(theme.SPACE["gap"])
        column.addWidget(_label(f"{convert.counted(len(rows), 'aparición', 'apariciones')} en "
                                f"{convert.counted(chapters, 'capítulo')}. Desmarca las que no quieras cambiar.",
                                "muted"))
        column.addWidget(listing, 1)
        column.addLayout(_row(_button("Marcar todas", lambda: mark_all(True)),
                              _button("Ninguna", lambda: mark_all(False)), 1, ok, _button("Cancelar", win.reject)))
        if not win.exec():
            return False
        for r in range(listing.count()):
            if listing.item(r).checkState() != Qt.CheckState.Checked:
                start, i, number, n = listing.item(r).data(Qt.ItemDataRole.UserRole)
                plan[(start, i)][1].add((number, n))
        return plan

    # Buscar: opciones, búsquedas guardadas y todos los resultados
    def find_options(self):
        return self.whole_box.isChecked(), self.case_box.isChecked(), self.regex_box.isChecked()

    def find_pattern(self):
        """El término de la barra como expresión, con las opciones: para mirar capítulos sin abrirlos."""
        return self.compile_search(self.find_entry.text(), *self.find_options())

    def searchable(self, start, end):
        """El texto del capítulo como lo ve la búsqueda en la hoja: el de su hoja si está abierto y, si no, sus
        párrafos sin etiquetas (con section_text, «hola mundo» no se hallaba en «hola <i>mundo</i>» y saltaba el
        capítulo)."""
        if (start, end) in self.pages:
            return self.pages[(start, end)]["doc"].toPlainText()
        return "\n".join(convert._plain(b) for b in self.app.book.blocks[start:end] if b.kind in ("p", "heading"))

    def regex_error(self):
        """Con «.*», el error de la expresión escrita (y el campo en rojo), o "" si vale."""
        error, in_replace = self.check_search(self.find_entry.text(), self.replace_entry.text(), *self.find_options())
        field = self.replace_entry if in_replace else self.find_entry
        for entry in (self.find_entry, self.replace_entry):
            entry.setStyleSheet(f"color: {theme.level_colors(self.app.dark)['Grave']}" if error and entry is field else "")
        self.find_info.setText(error)
        if hasattr(self, "save_search_action") and shiboken6.isValid(self.save_search_action):
            self.save_search_action.setEnabled(bool(self.find_entry.text()) and not error)
        return error

    def saved_searches(self):
        """Lista saneada de búsquedas guardadas en los ajustes globales."""
        raw = self.app.settings.get("saved_searches")
        if not isinstance(raw, list):
            return []
        out = []
        for item in raw:
            if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"].strip() \
                    and isinstance(item.get("find"), str) and item["find"]:
                out.append({
                    "name": item["name"].strip(),
                    "find": item["find"],
                    "replace": item["replace"] if isinstance(item.get("replace"), str) else "",
                    "whole": bool(item.get("whole")),
                    "case": bool(item.get("case")),
                    "regex": bool(item.get("regex")),
                })
        return out

    def store_saved_searches(self, items):
        """Persiste las búsquedas guardadas en ajustes y actualiza el menú «Guardadas»."""
        self.app.settings["saved_searches"] = list(items)
        self.app.save_settings()
        self.fill_saved_searches()

    @staticmethod
    def _saved_summary(entry):
        """Resumen «buscar → reemplazar» y opciones activas de una búsqueda guardada."""
        opts = [label for key, label in (("whole", "Palabra completa"), ("case", "Mayúsculas"), ("regex", "Regex"))
                if entry[key]]
        tail = f"  ({', '.join(opts)})" if opts else ""
        return f"{entry['find']} → {entry['replace']}{tail}"

    def fill_saved_searches(self):
        """Rellena el menú «Guardadas»: lista de guardadas, guardar la actual y diálogo para aplicar o borrar."""
        menu = self.saved_menu
        menu.clear()
        items = self.saved_searches()
        if items:
            for entry in items:
                action = menu.addAction(entry["name"].replace("&", "&&"),
                                        lambda _=False, e=entry: self.load_saved_search(e))
                action.setToolTip(self._saved_summary(entry))
        else:
            menu.addAction("(ninguna)").setEnabled(False)
        menu.addSeparator()
        error = self.check_search(self.find_entry.text(), self.replace_entry.text(), *self.find_options())[0]
        self.save_search_action = menu.addAction("Guardar esta búsqueda…", self.save_current_search)
        self.save_search_action.setEnabled(bool(self.find_entry.text()) and not error)
        self.manage_searches_action = menu.addAction("Aplicar o borrar guardadas…", self.manage_saved_searches)
        self.manage_searches_action.setEnabled(bool(items))

    def save_current_search(self):
        """Guarda la búsqueda y opciones de la barra con un nombre (si ya existe, la reemplaza)."""
        term = self.find_entry.text()
        if not term or self.regex_error():
            return
        name = qtk.ask_line(self.win, "Guardar búsqueda", "Nombre para esta búsqueda:", term)
        if name is None or not name.strip():
            return
        name = name.strip()
        whole, case, regex = self.find_options()
        entry = {"name": name, "find": term, "replace": self.replace_entry.text(),
                 "whole": whole, "case": case, "regex": regex}
        items = self.saved_searches()
        idx = next((i for i, it in enumerate(items) if it["name"] == name), None)
        if idx is None:
            items.append(entry)
        else:
            items[idx] = entry
        self.store_saved_searches(items)
        self.tell(f"Búsqueda «{name}» guardada")

    def load_saved_search(self, entry):
        """Carga los cinco campos de una búsqueda guardada en la barra y busca la siguiente aparición."""
        self.find_frame.show()
        self.find_entry.setText(entry["find"])
        self.replace_entry.setText(entry["replace"])
        self.whole_box.setChecked(entry["whole"])
        self.case_box.setChecked(entry["case"])
        self.regex_box.setChecked(entry["regex"])
        self.find(1)

    def apply_saved_searches(self, entries):
        """Aplica varias búsquedas guardadas en orden a todo el libro: un solo paso de deshacer por capítulo (y de
        libro entero si está activo «Todo el libro»). Devuelve los cambios hechos por cada una."""
        entries = list(entries)
        if not entries:
            return []
        if self.web_on:  # en las hojas de Qt de cada capítulo, con lo escrito en la web, y luego otra vez la web
            self.flush_web(lambda: (self.web_done(), self.apply_saved_searches(entries), self.load_web()))
            return []
        if self.code.isVisible():
            self.toggle_code()
            if self.code.isVisible():
                return []
        compiled = []
        for entry in entries:
            err = self.check_search(entry["find"], entry["replace"], entry["whole"], entry["case"], entry["regex"])[0]
            if err:
                messagebox.showwarning("Búsquedas guardadas", f"«{entry['name']}»: {err}", parent=self.win)
                return []
            compiled.append((entry, self.compile_search(entry["find"], entry["whole"], entry["case"], entry["regex"])))
        plan = self.choose_matches("Búsquedas guardadas", entries)
        if plan is False:
            return []
        here, counts, batch, self.plan_kept = self.current, [0] * len(compiled), [], 0
        with _waiting():  # cargar o cambiar cada capítulo tarda un par de segundos en un libro
            for _, start, end, _ in self.sections:
                if start < 0:  # «Contenido» refleja títulos que ya están en sus capítulos
                    continue
                text = self.searchable(start, end)
                if not any(pat.search(text) for _, pat in compiled):
                    continue
                self.open_section(start, end, quiet=True)
                # Todas las búsquedas del capítulo dentro de un solo bloque de edición: Ctrl+Z las deshace de una vez
                edit = QTextCursor(self.sheet.document())
                self._batch_undo = batch
                edit.beginEditBlock()
                try:
                    for i, (entry, _) in enumerate(compiled):
                        counts[i] += self.sheet.replace_all(entry["find"], entry["replace"], entry["whole"],
                                                            entry["case"], entry["regex"],
                                                            choose=self.planned(plan, start, i))
                finally:
                    try:
                        edit.endEditBlock()
                    finally:
                        self._batch_undo = None
            if batch:
                self.book_undo.append(batch if len(batch) > 1 else batch[0])
                self.book_redo.clear()
            self.open_section(*here)
            self.mark_changed()
        self.sync_undo()
        total = sum(counts)
        details = " · ".join(f"{e['name']}: {n}" for e, n in zip(entries, counts))
        self.tell(f"Búsquedas aplicadas ({convert.counted(total, 'reemplazo')}): {details}{self.kept_note()}")
        return counts

    def manage_saved_searches(self):
        """Diálogo «Aplicar o borrar guardadas…»: casillas con nombre y «buscar → reemplazar» para aplicar en orden o
        borrar."""
        if getattr(self, "saved_window", None) is not None and shiboken6.isValid(self.saved_window):
            self.saved_window.close()
        win = Dialog(self.win)
        win.setWindowTitle("Búsquedas guardadas")
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        win.resize(theme.DIALOG["s"][0], 360)

        listing = QListWidget()
        listing.setTextElideMode(Qt.TextElideMode.ElideRight)
        listing.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

        def checked_rows():
            return [i for i in range(listing.count())
                    if listing.item(i).checkState() == Qt.CheckState.Checked]

        def sync_buttons():
            has = bool(checked_rows())
            apply_btn.setEnabled(has)
            delete_btn.setEnabled(has)

        def refill():
            listing.blockSignals(True)
            listing.clear()
            for entry in self.saved_searches():
                summary = self._saved_summary(entry)
                item = QListWidgetItem(f"{entry['name']}  ·  {summary}")
                item.setToolTip(summary)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Unchecked)
                item.setData(Qt.ItemDataRole.UserRole, entry)
                listing.addItem(item)
            listing.blockSignals(False)
            sync_buttons()

        def run_selected():
            rows = checked_rows()
            if not rows:
                return
            selected = [listing.item(i).data(Qt.ItemDataRole.UserRole) for i in rows]
            for entry in selected:
                err = self.check_search(entry["find"], entry["replace"], entry["whole"], entry["case"], entry["regex"])[0]
                if err:
                    messagebox.showwarning("Búsquedas guardadas", f"«{entry['name']}»: {err}", parent=win)
                    return
            win.close()
            self.apply_saved_searches(selected)

        def delete_selected():
            rows = set(checked_rows())
            if not rows:
                return
            items = self.saved_searches()
            remaining = [entry for i, entry in enumerate(items) if i not in rows]
            self.store_saved_searches(remaining)
            refill()
            self.tell(f"{convert.counted(len(rows), 'búsqueda borrada', 'búsquedas borradas')}")

        apply_btn = _button("Reemplazar en todo el libro", run_selected, "primary")
        delete_btn = _button("Borrar", delete_selected, "warn")
        close_btn = _button("Cerrar", win.close)
        listing.itemChanged.connect(lambda _: sync_buttons())

        column = QVBoxLayout(win)
        m = theme.SPACE["pad"]
        column.setContentsMargins(m, m, m, m)
        column.setSpacing(theme.SPACE["gap"])
        column.addWidget(_label("Marca las búsquedas que quieras aplicar en orden o borrar.", "muted"))
        column.addWidget(listing, 1)
        column.addLayout(_row(delete_btn, 1, apply_btn, close_btn))
        refill()
        win.parts = {"list": listing, "apply": apply_btn, "delete": delete_btn, "close": close_btn}
        self.saved_window = win
        win.show()
        return win

    def all_matches(self):
        """Cada resultado del libro: [(fila de sections, número de aparición en esa sección, texto)]."""
        if not self.find_entry.text() or self.regex_error():
            return []
        pattern, found = self.find_pattern(), []
        for n, (title, start, end, _) in enumerate(self.sections):
            text = self.searchable(start, end)
            for count, m in enumerate(pattern.finditer(text)):
                around = text[max(0, m.start() - 30):m.end() + 30].replace("\n", " ").replace(" ", " ")
                found.append((n, count, f"{title} · …{around.strip()}…"))
                if len(found) >= 500:  # de sobra: más no se leen
                    return found
        return found

    def show_all_matches(self, flushed=False):
        """«Todos»: lista bajo la barra con cada resultado; clic va a él. Con la hoja web, lo escrito en ella cuenta."""
        if self.web_on and not flushed:
            self.flush_web(lambda: self.show_all_matches(True))
            return
        found = self.all_matches()
        if not found:
            self.find_info.setText("Sin resultados")
            QApplication.beep()
            return
        if getattr(self, "matches_popup", None) is not None and shiboken6.isValid(self.matches_popup):
            self.matches_popup.deleteLater()  # la lista anterior (hasta 500 filas) no se queda viva
        pop = QFrame(self.win, Qt.WindowType.Popup)
        pop.setObjectName("card")
        column = QVBoxLayout(pop)
        column.setContentsMargins(8, 8, 8, 8)
        column.addWidget(_label(convert.counted(len(found), "resultado"), "muted"))
        results = QListWidget()
        results.setTextElideMode(Qt.TextElideMode.ElideRight)
        results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        for n, count, text in found:
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, (n, count))
            item.setToolTip(text)
            results.addItem(item)
        results.itemClicked.connect(lambda item: (pop.hide(), self.goto_match(*item.data(Qt.ItemDataRole.UserRole))))
        results.itemActivated.connect(lambda item: (pop.hide(), self.goto_match(*item.data(Qt.ItemDataRole.UserRole))))
        column.addWidget(results, 1)
        pop.resize(620, 360)
        corner = self.find_frame.mapToGlobal(self.find_frame.rect().bottomLeft())
        area = self.find_frame.screen().availableGeometry()
        pop.move(max(area.left(), corner.x() + 8), min(corner.y() + 2, area.bottom() - pop.height() - 8))
        pop.show()
        results.setFocus()
        self.matches_popup = pop

    def goto_match(self, row, count):
        """El resultado número count de la sección row: se abre y se elige como al buscar."""
        if self.web_on:
            bounds = self.sections[row][1:3]
            if bounds == self.current:
                self.web_find(1, count=count)
            else:
                self.web_then = lambda: self.web_find(1, count=count)
                self.open_section(*bounds)
            return
        self.open_section(*self.sections[row][1:3])
        self.sheet.moveCursor(QTextCursor.MoveOperation.Start)
        for _ in range(count + 1):
            if not self.sheet.find_next(self.find_entry.text(), False, *self.find_options()):
                break
        self.sheet.ensureCursorVisible()
