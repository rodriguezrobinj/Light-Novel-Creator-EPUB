"""Agrupa las herramientas de ortografía y gramática."""

import contextlib
import difflib
import html
import queue
import re
import shutil
from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)
from lnc.editor import editor
from lnc.motor import convert, grammar, translate
from lnc.qt import qtk, theme
from lnc.qt.qtk import button as _button, label as _label, lock as _lock, messagebox, row as _row
from lnc.util import sidefiles
from .review import _grammar_path


def _diff_spans(before, after):
    """Tramos que cambian entre la vista previa de antes y la de después: ([(i, j) en before], [(i, j) en after])."""
    ops = difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
    return ([(i1, i2) for op, i1, i2, _, _ in ops if op in ("replace", "delete")],
            [(j1, j2) for op, _, _, j1, j2 in ops if op in ("replace", "insert")])


class GrammarMixin:
    """Revisa el texto y muestra propuestas de corrección."""

    def spell_candidates(self):
        """Las palabras del libro que revisa la ortografía del editor. Una vez por libro: sacarlas en cada apertura
        del editor tardaba 0,16 s (Strange Grief 1, 8033 palabras). Se rehacen si cambia el texto o el diccionario
        propio."""
        blocks = [b for b in self.book.blocks if b.kind in ("p", "heading")]
        key = (id(self.book), len(blocks), sum(len(b.html) for b in blocks), tuple(sorted(self.words)))
        if getattr(self, "spell_memo", (None,))[0] != key:
            skip = convert.spell_skip(self.words)
            text = " ".join(convert._plain(b) for b in blocks)
            # cada palabra distinta una vez: con las 78.000 del libro, la primera apertura del editor tardaba 0,2 s
            self.spell_memo = (key, {w for w in set(convert.spell_words(text)) if convert.spell_candidate(w, skip)})
        return self.spell_memo[1]

    def spelling(self):
        """Revisa la ortografía en el proceso de trabajo: cargar el diccionario tarda unos segundos."""
        if not self.book:
            return
        if not self.spanish():
            messagebox.showinfo("Ortografía", f"La ortografía solo revisa libros en español, y este está en "
                                              f"{translate.LANGS.get(self.lang_var.get().strip(), self.lang_var.get().strip()).lower()} "
                                              f"(Herramientas › Opciones › Idioma del libro).")
            return
        texts = [convert._plain(b) for b in self.book.blocks if b.kind == "p"]
        if self.run(convert.unknown_words, (texts, self.words, bool(self.settings.get("spell_caps"))),
                    self.spelling_dialog, report=True, busy="Revisando la ortografía…"):
            self.status.setText("Revisando la ortografía…")
        else:  # el menú no se desactiva como los botones
            self.status.setText("Espera a que termine el trabajo en curso")

    def spelling_dialog(self, found):
        """Palabras que no están en el diccionario (convert.unknown_words): cada aparición con su página y su frase
        entera, la palabra resaltada; las sugerencias como botones, el cambio visto antes de hacerlo, y cambiarla
        en esa aparición o en todo el libro, ignorarla en esta sesión o añadirla al diccionario de la serie. El
        editor de texto las subraya."""
        self.unknown = {w for w, _, _ in found}
        self.status.setText(f"Ortografía: {convert.counted(len(found), 'palabra que no está', 'palabras que no están')} "
                            "en el diccionario")
        self.close_tools(["spelling_window"])  # la búsqueda nueva sustituye a la anterior
        win, column = self.dialog("Ortografía")
        win.resize(*theme.DIALOG["l"])
        column.addWidget(_label("Palabras que no están en el diccionario, las más repetidas primero. "
                                + ("También las que empiezan en mayúscula (Opciones → Ortografía)."
                                   if self.settings.get("spell_caps") else
                                   "Las que empiezan en mayúscula no se revisan: suelen ser nombres."), "muted"))
        panes = QSplitter(Qt.Orientation.Horizontal)
        column.addWidget(panes, 1)
        left = QWidget()
        left_col = QVBoxLayout(left)
        left_col.setContentsMargins(0, 0, 0, 0)
        search = QLineEdit(placeholderText="Buscar palabra")
        search.setClearButtonEnabled(True)
        search.textChanged.connect(lambda: fill())
        table = qtk.RowList(("word", "count"), {"word": "Palabra", "count": "Veces"}, {"count": 60}, stretch="word")
        progress = _label("", "muted")
        left_col.addWidget(search)
        left_col.addWidget(table, 1)
        left_col.addWidget(progress)
        panes.addWidget(left)
        right = QWidget()
        side = QVBoxLayout(right)
        side.setContentsMargins(theme.SPACE["section"], 0, 0, 0)
        side.addWidget(_label("Dónde sale · clic: verla en las vistas previas", "muted"))
        places = QListWidget()
        places.setWordWrap(True)
        places.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        places.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side.addWidget(places, 1)
        side.addWidget(_label("Cambiar por", "muted"))
        chips_row = QHBoxLayout()
        chips_row.setSpacing(theme.SPACE["gap"])
        side.addLayout(chips_row)
        fix = QLineEdit(placeholderText="Otra palabra: escríbela aquí")
        side.addWidget(fix)
        preview = QLabel()
        preview.setWordWrap(True)
        preview.setTextFormat(Qt.TextFormat.RichText)
        side.addWidget(preview)
        one_btn = _button("Cambiar esta", lambda: change(only=True))
        one_btn.setToolTip("Solo en el párrafo elegido en «Dónde sale»")
        # Sin botón principal: la sugerencia sale de palabras parecidas del libro y a veces es otra palabra
        # («genocida» -> «reconocida»); cambiar todas no debe ser lo que hace Intro ni un clic sin mirar
        change_btn = _button("Cambiar todas", lambda: change())
        ignore_btn = _button("Ignorar", lambda: ignore())
        ignore_btn.setToolTip("No la vuelve a enseñar mientras la aplicación siga abierta; no se añade al diccionario")
        add_btn = _button("Añadir al diccionario", lambda: add())
        side.addLayout(_row(one_btn, change_btn, 1, ignore_btn, add_btn))
        panes.addWidget(right)
        panes.setSizes([300, 680])
        _lock(panes)  # las listas tienen su tamaño
        column.addLayout(_row(1, _button("Cerrar", win.close)))
        state = {"found": list(found), "places": [], "total": len(found), "shown": []}

        def fit_places():
            """Recalcula el alto de cada frase al ancho real de la lista: sin esto la última línea se cortaba."""
            width = max(200, places.viewport().width() - 20)
            for n in range(places.count()):
                item = places.item(n)
                label = places.itemWidget(item)
                if label is not None:
                    label.setFixedWidth(width)
                    h = label.heightForWidth(width)  # sizeHint es el de otro ancho: la primera fila salía el doble de alta
                    item.setSizeHint(QSize(0, (h if h > 0 else label.sizeHint().height()) + 8))

        qtk.watch(places.viewport(), lambda e: e.type() == QEvent.Type.Resize and fit_places() and False)

        def fill(select=0):
            table.delete(*table.get_children())
            wanted = search.text().strip().lower()
            state["shown"] = [n for n, (word, _, _) in enumerate(state["found"]) if wanted in word.lower()]
            for n in state["shown"]:
                word, count, _ = state["found"][n]
                table.insert("", "end", iid=str(n), values=(word, count))
            win.setWindowTitle(f"Ortografía · {convert.counted(len(state['found']), 'palabra')}")
            done_count = state["total"] - len(state["found"])
            progress.setText(f"Revisadas {done_count} de {state['total']}")
            if state["shown"]:
                item = str(state["shown"][min(select, len(state["shown"]) - 1)])
                table.selection_set(item)
                table.see(item)
            else:
                pick()

        def chosen():
            selected = table.selection()
            return state["found"][int(selected[0])] if selected else None

        def sentence(plain, start, end):
            """La frase de la palabra: del punto de antes al de después (como mucho 120 letras a cada lado)."""
            a = max((m.end() for m in re.finditer(r"[.!?…]\s+", plain[:start])), default=0)
            stop = re.search(r"[.!?…](?=\s|$)", plain[end:])
            b = end + stop.end() if stop else len(plain)
            cut_a, cut_b = start - 120 > a, end + 120 < b  # «…» solo si se corta a media frase: no «palabras....»
            a, b = max(a, start - 120), min(b, end + 120)
            return ("…" if cut_a else "") + plain[a:b] + ("…" if cut_b else ""), start - a + (1 if cut_a else 0)

        def place_html(page, text, at, word):
            colors, mark = theme.colors(self.dark), theme.diff_tags(self.dark)["old"]
            # Fondo card con borde edge: la insignia sigue viéndose encima de la fila seleccionada
            chip = (f'<span style="background-color: {colors["card"]}; color: {colors["muted"]}; '
                    f'border: 1px solid {colors["edge"]};">&nbsp;pág. {page}&nbsp;</span>&nbsp; ')
            return (chip + html.escape(text[:at]) + f'<span style="background-color: {mark["background"]}; color: '
                    f'{mark["foreground"]}; font-weight: 600;">{html.escape(text[at:at + len(word)])}</span>'
                    + html.escape(text[at + len(word):]))

        def pick():
            entry = chosen()
            places.clear()
            while chips_row.count():
                old = chips_row.takeAt(0).widget()
                if old:
                    old.hide()  # hasta borrarse seguía a la vista, debajo de las nuevas
                    old.deleteLater()
            fix.clear()
            state["places"] = []
            for btn in (one_btn, change_btn, ignore_btn, add_btn):
                btn.setEnabled(bool(entry))
            preview.clear()
            if not entry:
                return
            word, _, suggestions = entry
            for suggestion in (suggestions or [])[:6]:
                chip = QPushButton(suggestion, objectName="chip", checkable=True)
                chip.clicked.connect(lambda _=False, s=suggestion: fix.setText(s))
                chips_row.addWidget(chip)
            chips_row.addStretch(1)
            pattern = re.compile(rf"(?<!\w){re.escape(word)}(?!\w)", re.I)
            for k, block in enumerate(self.book.blocks):
                plain = convert._plain(block) if block.kind == "p" else ""
                m = pattern.search(plain)
                if m and len(state["places"]) < 200:
                    text, at = sentence(plain, m.start(), m.end())
                    state["places"].append((k, block.page, word, text, at))
                    item = QListWidgetItem()
                    label = QLabel(place_html(block.page, text, at, m[0]))
                    label.setWordWrap(True)
                    label.setTextFormat(Qt.TextFormat.RichText)
                    label.setContentsMargins(6, 4, 6, 4)
                    label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)  # el clic, a la fila
                    places.addItem(item)
                    places.setItemWidget(item, label)
            fit_places()
            if places.count():
                places.setCurrentRow(0)
            show_preview()

        def show_preview():
            row = places.currentRow()
            new = fix.text().strip()
            for n in range(chips_row.count()):
                chip = chips_row.itemAt(n).widget()
                if chip:
                    chip.setChecked(chip.text() == new)
            word = chosen()[0] if chosen() else ""
            for btn in (one_btn, change_btn):  # nada elegido aún: un clic no cambia el libro por una sugerencia dudosa
                btn.setEnabled(bool(new) and new != word)
            if not 0 <= row < len(state["places"]) or not new:
                preview.setText("Elige una sugerencia o escribe la palabra correcta para ver el cambio."
                                if 0 <= row < len(state["places"]) else "")
                return
            _, page, word, text, at = state["places"][row]
            found = text[at:at + len(word)]
            new = new[:1].upper() + new[1:] if found[:1].isupper() else new  # como replace_text
            tags = theme.diff_tags(self.dark)
            old_look, new_look = tags["old"], tags["new"]
            # la palabra entera tachada y la nueva al lado: letra a letra, «elf» -> «elfo» solo marcaba la «o»
            preview.setText(f"Así quedaría en la pág. {page}: " + html.escape(text[:at])
                            + f'<span style="color: {old_look["foreground"]}; background-color: '
                              f'{old_look["background"]}; text-decoration: line-through;">{html.escape(found)}</span>'
                            + " → " + f'<span style="color: {new_look["foreground"]}; background-color: '
                              f'{new_look["background"]};">{html.escape(new)}</span>' + html.escape(text[at + len(word):]))

        def recolor(_dark):
            for n, (_, page, word, text, at) in enumerate(state["places"]):
                label = places.itemWidget(places.item(n))
                if label is not None:
                    label.setText(place_html(page, text, at, word))
            fit_places()
            show_preview()

        win.recolor = recolor

        def done(word, message):
            self.unknown.discard(word)
            n = int(table.selection()[0])
            del state["found"][n]
            position = state["shown"].index(n) if n in state["shown"] else 0
            fill(position)
            self.status.setText(message)

        def change(only=False):
            word, new = chosen()[0], fix.text().strip()
            if not new or new == word:
                return
            edits = convert.replace_text(self.book, word, new, word=True)
            row = places.currentRow()
            if only:  # solo el párrafo elegido
                k = state["places"][row][0] if 0 <= row < len(state["places"]) else None
                edits = [e for e in edits if e[0] == k]
            if edits:
                self.apply_fixes(edits, "")
            if only and len(state["places"]) > 1:
                self.status.setText(f"«{word}» cambiada por «{new}» en ese párrafo · Ctrl+Z para deshacer")
                pick()  # quedan otras apariciones: la palabra sigue en la lista
                places.setCurrentRow(min(row, places.count() - 1))
                return
            done(word, f"«{word}» cambiada por «{new}» en {convert.counted(len(edits), 'párrafo')} · Ctrl+Z para deshacer")

        def ignore():
            word = chosen()[0]
            done(word, f"«{word}» ignorada mientras la aplicación siga abierta")

        def add():
            word = chosen()[0]
            self.words.append(word)
            done(word, f"«{word}» añadida al diccionario de la serie")

        table.selected.connect(pick)
        places.currentRowChanged.connect(lambda row: (0 <= row < len(state["places"])
                                                      and self.show_match(*state["places"][row][:3]), show_preview()))
        fix.textChanged.connect(lambda _: show_preview())
        fill()
        self.show_late(win, "Ortografía")
        win.parts = {"table": table, "places": places, "fix": fix, "change": change_btn, "add": add_btn,
                     "one": one_btn, "ignore": ignore_btn, "search": search, "progress": progress, "preview": preview,
                     "chips": chips_row}
        self.spelling_window = win

    def spell_process(self):
        """El proceso de ortografía del editor, el mismo de una apertura a otra: arrancarlo y cargar Hunspell
        tardaba 4,4 s cada vez que se abría el editor. Lo que quede por leer era del editor anterior."""
        server = self.spell_server
        if server and server[2].is_alive():
            with contextlib.suppress(queue.Empty, OSError, ValueError, EOFError):
                while True:
                    server[1].get_nowait()
            return server
        self.spell_server = editor.start_spell_process()
        return self.spell_server

    def spanish(self):
        """El libro está en español: las erratas, los calcos, los ecos y la ortografía solo saben de español."""
        return (self.lang_var.get().strip() or "es").lower().startswith("es")

    def lang_changed(self):
        """Otro idioma cambia los avisos del informe; se espera a que se acabe de escribir en el campo."""
        if self.book:
            if self.lang_timer:
                qtk.cancel(self.lang_timer)
            self.lang_timer = qtk.after(600, lambda: self.book and self.update_quality())

    def grammar_issues(self):
        """Avisos de LanguageTool de los párrafos ya revisados con «Revisar gramática» (su caché junto al libro).
        Recordados por la caché y los bloques: el informe se pide a menudo."""
        if not self.book or not self.pdf:
            return []
        path, lang = _grammar_path(self.pdf), self.lang_var.get().strip() or "es"
        try:
            stamp = path.stat().st_mtime_ns
        except OSError:
            return []
        memo, issues = self.grammar_memo
        if memo and memo[:3] == (str(path), stamp, lang) and memo[3] is self.book.blocks:
            return issues
        issues = grammar.issues(self.book.blocks, grammar.load(path, lang))
        self.grammar_memo = ((str(path), stamp, lang, self.book.blocks), issues)
        return issues

    def grammar_engine(self):
        """(motor, dirección, usuario, clave) de Opciones → Ortografía → Revisión de gramática."""
        data = self.settings.get("grammar") if isinstance(self.settings.get("grammar"), dict) else {}
        engine = data.get("engine") if data.get("engine") in grammar.ENGINES else "local"
        base = {"public": grammar.PUBLIC_URL, "premium": grammar.PREMIUM_URL}.get(engine, str(data.get("url") or ""))
        premium = engine == "premium"
        return (engine, base.strip(), str(data.get("user") or "").strip() if premium else "",
                translate.unprotect(str(data.get("key") or "")) if premium else "")

    def check_grammar(self, parent=None, then=None, bounds=None):
        """«Revisar gramática»: LanguageTool revisa los párrafos sin revisión (nuevos o editados) en el proceso de
        trabajo y sus avisos entran en el informe. El motor local se descarga una vez si el usuario quiere y su
        servidor arranca una vez por sesión. then: al acabar bien (el informe abierto se rellena). bounds: (inicio,
        fin) de los bloques de un capítulo (el editor revisa solo el suyo); si ya está revisado, then sin avisar."""
        if not self.book:
            return
        engine, base, user, key = self.grammar_engine()
        path, lang = _grammar_path(self.pdf), self.lang_var.get().strip() or "es"
        # Lo que sigue en inglés (ya es «Texto sin traducir») revisado como español solo da avisos sin sentido
        english = not lang.lower().startswith("en")
        start, end = bounds or (0, len(self.book.blocks))
        texts = [t for t in (convert._plain(b).strip() for b in self.book.blocks[max(0, start):end] if b.kind == "p")
                 if not (english and convert._facts(t)[3])]
        found = grammar.load(path, lang)
        if not any(t and grammar.key(t) not in found for t in texts):
            if bounds and then:
                then()
                return
            messagebox.showinfo("Gramática", "Ya está revisado: no hay párrafos nuevos ni cambiados desde la última "
                                "revisión.", parent=parent)
            return
        if engine == "custom" and not base:
            messagebox.showinfo("Gramática", "Falta la dirección del servidor propio: escríbela en Opciones → "
                                "Ortografía.", parent=parent)
            return
        if engine == "premium" and not (user and key):
            messagebox.showinfo("Gramática", "Faltan el usuario y la clave de LanguageTool Premium: escríbelos en "
                                "Opciones → Ortografía.", parent=parent)
            return
        wait, log = 0, ""
        if engine == "local":
            java = shutil.which("java")
            if not java:
                messagebox.showinfo("Gramática", "Revisar la gramática en este equipo necesita Java, que no está "
                                    "instalado.\n\nInstálalo gratis desde java.com y vuelve a pulsar «Revisar "
                                    "gramática», o elige languagetool.org en Opciones → Ortografía.", parent=parent)
                return
            home = sidefiles.SETTINGS.parent
            if not grammar.installed(home):
                if messagebox.askyesno("Gramática", "Para revisar la gramática en este equipo hay que descargar "
                                       f"LanguageTool una vez (unos {grammar.LT_SIZE}, de languagetool.org). "
                                       "¿Descargarlo ahora?", parent=parent):
                    self.run(grammar.download, (str(home),), lambda _: self.check_grammar(parent, then, bounds), report=True,
                             busy="Descargando LanguageTool…")
                return
            if not self.lt_server or self.lt_server[0].poll() is not None:
                try:
                    self.lt_server = grammar.start(home, java)
                except OSError as e:
                    messagebox.showerror("Gramática", f"No se pudo arrancar LanguageTool.\n{e}", parent=parent)
                    return
            _, base, log = self.lt_server
            wait = 90  # al arrancar tarda unos segundos; si ya responde, no espera

        def done(result):
            count, matches = result
            self.update_quality()
            self.status.setText(f"Gramática: {count} párrafos revisados, {matches} avisos")
            if then:
                then()

        self.run(grammar.review, (str(path), base, texts, lang, user, key, grammar.LIMITS[engine], wait, log), done,
                 report=True, busy="Revisando gramática…")
