"""Presenta los problemas del libro y sus posibles arreglos."""

import bisect
import collections
import dataclasses
import difflib
import html
import re
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from lnc.editor.texteditor import TextEditor
from lnc.motor import convert, grammar
from lnc.qt import qtk, theme
from lnc.qt.qtk import button as _button, filedialog, label as _label, lock as _lock, messagebox, row as _row
from lnc.ventana import report
from lnc.ventana.report import issue_key as _issue_key
from lnc.ventana.rows import ON
from pathlib import Path
from .constants import LEVEL_NAMES, LEVEL_PLURAL
from .search import _plain_fast


def _quality_summary(report):
    """"2 graves · 5 por revisar" de un informe de calidad, o "" si no hay avisos."""
    counts = collections.Counter(i.level for i in report)
    return " · ".join(f"{counts[level]} {LEVEL_NAMES[level][counts[level] != 1]}" for level in convert.LEVELS
                      if counts[level])


def _comment_block(blocks, texts, comment):
    """Párrafo del libro de un comentario: el que empieza por su texto (mejor en su página) o, si se editó, el más
    parecido de su página. texts: [(índice, texto)] de los párrafos. None si ya no está."""
    start, page = comment["text"], comment.get("page")
    hits = [k for k, t in texts if t.startswith(start)]
    if hits:
        return min(hits, key=lambda k: blocks[k].page != page)
    near = [(difflib.SequenceMatcher(None, t[:len(start)], start).ratio(), k) for k, t in texts if blocks[k].page == page]
    ratio, k = max(near, default=(0, None))
    return k if ratio >= 0.6 else None


def _word_count_fast(text):
    """Palabras de text: sin caracteres CJK (ningún código >= U+2E80) evita la regex de convert.word_count."""
    if not text:
        return 0
    return len(text.split()) if max(text) < "\u2e80" else convert.word_count(text)


class QualityMixin:
    """Calcula y muestra el informe de calidad del libro."""

    @staticmethod
    def quality_kinds():
        """[(tipo, título, gravedad)] de cada aviso del informe, para Opciones → Informe de calidad. Los ecos tienen
        su casilla aparte."""
        return [k for k in convert.QUALITY_KINDS if k[0] != "echo"] + [
            ("comment", "Comentario del revisor", "Revisar"), ("toc", "Falta un capítulo del índice", "Revisar"),
            ("toc-extra", "Capítulo que no está en el índice", "Menor")] + grammar.KINDS

    @staticmethod
    def quality_levels():
        return {level: LEVEL_PLURAL[level] for level in convert.LEVELS}

    def issue_places(self, issues):
        """Dónde está cada aviso, en una pasada por el libro: [(corto, completo)], como «Capítulo 0 · párr. 4» y
        «Capítulo 0: El discípulo… › Lado de Teto · párrafo 4 de 38 · pág. 4». El número de párrafo es el de la
        barra de estado del editor: solo párrafos de texto."""
        blocks, heads = self.book.blocks, set(self.section_heads())
        where, totals, start, sub, n = [], {}, 0, None, 0
        for k, b in enumerate(blocks):
            if k in heads:
                start, sub, n = k, None, 0
            elif b.kind == "heading":
                sub = k
            elif b.kind == "p":
                plain = _plain_fast(b).strip()
                n += bool(plain) and (len(plain) > 24 or not convert.SCENE_BREAK.fullmatch(plain))
            where.append((start, sub, n))
            totals[start] = n
        title_col = self.tree.columns.index("title")
        titles = {}

        def title(j):
            if j not in titles:
                row = self.tree.rows.get(str(j))
                titles[j] = row.text(title_col) if row is not None else _plain_fast(blocks[j])
            return titles[j]

        places = []
        for issue in issues:
            if issue.block is None or issue.block >= len(blocks):
                places.append(("", f"Pág. {issue.page} del PDF: texto que no entró en el libro"))
                continue
            start, sub, n = where[issue.block]
            chapter = title(start) if start in heads else "Inicio del libro"
            short = chapter.split(":")[0].strip() if ":" in chapter else chapter
            if issue.block == start or blocks[issue.block].kind == "heading":
                spot = "el título"
            else:
                spot = f"párrafo {n} de {totals[start]}"
            places.append((f"{short} · " + (f"párr. {n}" if spot.startswith("párrafo") else "título"),
                           chapter + (f" › {title(sub)}" if sub is not None and sub != issue.block else "")
                           + f" · {spot} · pág. {issue.page}"))
        return places

    def edit_issue(self, issue):
        """Abre el editor en el aviso: su capítulo, su párrafo y el trozo exacto elegido, con su barra."""
        if not self.book:
            return None
        if issue.block is None or issue.block >= len(self.book.blocks):
            return self.edit_text()  # texto que no entró en el libro: la sección elegida en la lista
        editor = self.text_editor
        if editor is None or not shiboken6.isValid(editor.win):
            rows = self.tree.get_children()
            if not rows:  # libro sin títulos ni ilustraciones: el editor se abre siempre desde una fila
                messagebox.showinfo("Abrir en el editor", "El libro no tiene ninguna fila en la lista, y el editor se "
                                    "abre por capítulos: este libro aún no tiene ninguno.")
                return None
            start, end = self.section_bounds(issue.block)
            item = next((str(j) for j in range(issue.block, -1, -1) if self.tree.exists(str(j))), rows[0])
            editor = TextEditor(self, item, start, end)
        editor.win.raise_()
        editor.goto_issue(issue)
        return editor

    def quality_report(self):
        """convert.quality_report del libro, recordado por su contenido: tarda ~1 s en un libro largo, y
        deshacer, cambiar de tema o abrir el informe lo pedían otra vez con el mismo texto."""
        key = self.report_key()
        if key not in self.reports:
            if len(self.reports) >= 8:  # los últimos estados: basta para deshacer varias veces
                del self.reports[next(iter(self.reports))]
            self.reports[key] = convert.quality_report(self.book, self.echoes_var.get(), self.glossary,
                                                       self.lang_var.get().strip() or "es", key[-1])
        found = list(self.reports[key]) + self.toc_issues() + self.comment_issues() + self.grammar_issues()
        off, levels = set(self.settings.get("quality_off") or ()), self.settings.get("quality_levels") or {}
        # Opciones → Informe de calidad: los apagados no salen; los de otra gravedad cuentan como ella en la nota
        return [dataclasses.replace(i, level=levels[i.kind]) if levels.get(i.kind) in convert.LEVELS else i
                for i in found if i.kind not in off]

    def comment_issues(self):
        """Los comentarios del revisor como avisos «Revisar»: salen en F8, en el informe y al exportarlo. El de un
        párrafo que ya no está sale con su página."""
        if not self.comments:
            return []
        texts = [(k, convert._plain(b).strip()) for k, b in enumerate(self.book.blocks) if b.kind == "p"]
        by_block, issues = dict(texts), []
        for c in self.comments:
            k = _comment_block(self.book.blocks, texts, c)
            text = by_block[k] if k is not None else c["text"]
            issues.append(convert.Issue("comment", k, self.book.blocks[k].page if k is not None else c.get("page", 0),
                                        "Revisar", "Comentario del revisor", c["note"],
                                        "Cuando esté resuelto, quítalo con «Ignorar» (o en el editor, clic derecho → "
                                        "«Quitar comentario»).", convert._cut(text), text=text))
        return issues

    def set_comment(self, k, note):
        """Pone (o cambia, o con note vacía quita) el comentario del párrafo k del libro."""
        texts = [(j, convert._plain(b).strip()) for j, b in enumerate(self.book.blocks) if b.kind == "p"]
        self.comments = [c for c in self.comments if _comment_block(self.book.blocks, texts, c) != k]
        if note.strip():
            self.comments.append({"text": dict(texts)[k][:80], "page": self.book.blocks[k].page, "note": note.strip()})
        self.update_quality()

    def remove_comment(self, issue):
        texts = [(j, convert._plain(b).strip()) for j, b in enumerate(self.book.blocks) if b.kind == "p"]
        self.comments = [c for c in self.comments if not (c["note"] == issue.problem and
                                                          _comment_block(self.book.blocks, texts, c) == issue.block)]
        self.update_quality()

    def toc_issues(self):
        """Avisos del índice impreso del PDF frente a los capítulos de la lista: un título del índice sin
        capítulo (se quedó como subtítulo o no se detectó) y, si el índice es completo, un capítulo que no nombra."""
        toc = self.book.toc
        if not toc:
            return []
        where = next((page for page, _, why in self.book.skipped if why == convert.TOC_SKIPPED), 0)
        rows = [(i, self.tree.set(i, "inc"), convert._key(self.tree.set(i, "title"))) for i in self.tree.get_children()]
        chapters = [(i, key) for i, kind, key in rows if kind == ON]
        issues = []
        for title, page in toc:
            key = convert._key(title)
            if any(convert._toc_match(key, other) for _, other in chapters):
                continue
            row = next((i for i, kind, other in rows if convert._toc_match(key, other)), None)
            if row is not None:  # está en la lista, como subtítulo o quitado: casi seguro un error
                solution = "Si es un capítulo, márcalo como capítulo en la lista (tecla C)."
                block, page, level = int(row), self.book.blocks[int(row)].page, "Revisar"
            else:  # sin título en el texto: a menudo una página de ilustraciones o una nota
                solution = ("Busca el título en la vista previa del PDF; si es un capítulo, escríbelo con «Editar "
                            "texto…» y el estilo Capítulo (Ctrl+T). Si no lo es (ilustraciones, notas), ignora el aviso.")
                block, level = None, "Menor"
            issues.append(convert.Issue("toc", block, page or where, level, f"Falta un capítulo del índice: «{title}»",
                                        f"El índice del PDF (página {where}) lo nombra, pero en la lista no es un capítulo.",
                                        solution, text=title))
        if len(toc) >= 3:  # con dos o menos títulos, el índice no es la lista entera
            keys = [convert._key(title) for title, _ in toc]
            for i, key in chapters:
                if not any(convert._toc_match(key, other) for other in keys):
                    title = self.tree.set(i, "title")
                    issues.append(convert.Issue("toc-extra", int(i), self.book.blocks[int(i)].page, "Menor",
                                                f"Capítulo que no está en el índice: «{title}»",
                                                f"El índice del PDF (página {where}) no lo nombra.",
                                                "Si no es un capítulo (un apartado, una nota), cámbialo a Subtítulo "
                                                "(tecla S) o quítalo (tecla Q).", text=title))
        return issues

    def word_count(self):
        """Palabras de los párrafos del libro: la nota del informe se mide por cada 10 000."""
        return _word_count_fast("\n".join(_plain_fast(b) for b in self.book.blocks if b.kind == "p"))

    def export_report(self, report, score, parent):
        """«Exportar…» del informe de calidad: .html para leerlo sin la app o .csv para Excel."""
        name = f"{self.pdf.stem if self.pdf else self.book.title} - informe de calidad.html"
        chosen = filedialog.asksaveasfilename(initialfile=name, parent=parent,
                                              initialdir=str(self.pdf.parent) if self.pdf else None,
                                              filetypes=[("Página web", "*.html"), ("Tabla para Excel", "*.csv")],
                                              title="Exportar el informe de calidad")
        path = chosen if Path(chosen).suffix else chosen + ".html"
        if not chosen or not qtk.confirm_name(chosen, path, parent):
            return
        try:
            convert.export_report(report, path, self.title_var.get() or self.book.title, score)
        except OSError as e:
            messagebox.showerror("Exportar", f"No se pudo guardar el informe:\n{e.strerror or e}", parent=parent)
            return
        self.status.setText(f"Informe guardado: {Path(path).name}")

    def broken_links(self):
        """Los avisos «Enlace interno roto» sin ignorar, para la pestaña «Notas» del editor: los del informe si ya
        está hecho y, si no, solo esa comprobación (el informe entero de un ómnibus tardaba segundos)."""
        if not self.book or "broken-link" in (self.settings.get("quality_off") or ()):
            return []
        key = self.report_key()
        if key in self.reports:
            found = [i for i in self.reports[key] if i.kind == "broken-link"]
        else:
            found = convert.broken_links(self.book, key[-1])
            for issue in found:  # como en el informe: con él, goto_issue elige el enlace y no el párrafo entero
                issue.span = convert._issue_span(issue, self.book.blocks)
        level = (self.settings.get("quality_levels") or {}).get("broken-link")
        return [dataclasses.replace(i, level=level) if level in convert.LEVELS else i
                for i in found if _issue_key(i) not in self.ignored]

    def report_key(self):
        """Lo que mira convert.quality_report del libro: si no cambia, el informe tampoco."""
        b = self.book
        return (b.title, b.cover, tuple(b.candidates), tuple(tuple(s) for s in b.skipped),
                tuple((x.kind, x.page, x.html, x.image, x.keep, x.layout, x.align, x.opening) for x in b.blocks),
                self.echoes_var.get(), tuple(self.glossary), self.lang_var.get().strip(),
                # los títulos de la lista: a ellos llegan los enlaces «lnc:cap:» (renombrar uno los rompe)
                tuple(self.tree.set(str(k), "title") for k in self.section_heads()))

    def update_quality(self):
        """Botón de la barra inferior con los avisos del informe de calidad: dice qué falta antes de generar,
        en rojo si hay algo grave."""
        report = [i for i in self.quality_report() if _issue_key(i) not in self.ignored] if self.book else []
        graves = sum(i.level == "Grave" for i in report)
        rest = _quality_summary([i for i in report if i.level != "Grave"])
        if graves:
            text = ("▲ 1 aviso grave: revísalo antes de generar" if graves == 1
                    else f"▲ {graves} avisos graves: revísalos antes de generar") + (f" · {rest}" if rest else "")
        else:
            text = f"▲ {rest}" if rest else "✓ Sin avisos" if self.book else "Calidad"
        self.quality_btn.setText(text)
        self.quality_btn.setObjectName("warn" if graves else "" if report or not self.book else "ok")
        self.quality_btn.style().unpolish(self.quality_btn)
        self.quality_btn.style().polish(self.quality_btn)
        self.quality_btn.setEnabled(bool(self.book))

    def quality(self):
        """Informe de calidad (convert.quality_report). Arriba, de un vistazo: la nota en un anillo, cuántos hay de
        cada gravedad (un clic filtra), los tipos más frecuentes y un cuadro por capítulo (un clic filtra). Debajo,
        los avisos agrupados por tipo y, del elegido, el problema, la solución, el párrafo con lo señalado
        resaltado y el arreglo como un diff. «Arreglar todos» enseña antes la lista para marcar o desmarcar. Al
        elegir un aviso, las vistas previas de la ventana principal van a él."""
        if not self.book or self.raise_tool("quality_window"):
            return
        win, column = self.dialog("Informe de calidad")
        win.resize(1120, 660)  # cabe en 1366x728 con la barra de tareas
        levels = theme.level_colors(self.dark)
        state = {"report": [], "places": [], "all": [], "score": 100, "kind": "", "chapter": -1, "groups": {}}
        show = qtk.Var("Todos")
        # --- resumen
        ring = report.ScoreRing(self.dark)
        summary = _label("", "title")  # «Nota 64/100 · 8 por revisar · 290 menores», en una línea
        chips = {}
        chip_row = QHBoxLayout()
        chip_row.setSpacing(theme.SPACE["gap"])
        for name in ["Todos"] + [LEVEL_PLURAL[level].capitalize() for level in convert.LEVELS] + ["Ignorados"]:
            chip = QPushButton(name, objectName="chip", checkable=True)
            chip.clicked.connect(lambda _=False, n=name: (show.set(n), fill()))
            chips[name] = chip
            chip_row.addWidget(chip)
        chip_row.addStretch(1)
        filters = _label("", "muted")
        clear_filter = _button("Quitar filtro", lambda: (state.update(kind="", chapter=-1), fill()))
        options_btn = _button("Opciones del informe…", lambda: self.open_options(
            "Informe de calidad", on_close=lambda: shiboken6.isValid(win) and fill()))
        export_btn = _button("Exportar…", lambda: self.export_report(state["all"], state["score"], win))
        export_btn.setToolTip("Guardar el informe como página web (HTML) o tabla para Excel (CSV), para otra persona")
        grammar_btn = _button("Revisar gramática", lambda: self.check_grammar(
            win, then=lambda: shiboken6.isValid(win) and fill()))
        grammar_btn.setToolTip("LanguageTool busca tildes, concordancia y queísmo; solo revisa lo nuevo o editado. "
                               "Dónde corre, en Opciones → Ortografía")
        bars = report.KindBars(self.dark)
        bars.picked.connect(lambda kind: (state.update(kind=kind), fill()))
        strip = report.ChapterStrip(self.dark)
        strip.picked.connect(lambda n: (state.update(chapter=n), fill()))
        head = QVBoxLayout()
        head.setSpacing(theme.SPACE["gap"])
        head.addWidget(summary)
        head.addLayout(chip_row)
        head.addLayout(_row(filters, clear_filter, 1))
        kinds_box = QVBoxLayout()
        kinds_box.setSpacing(2)
        kinds_label = _label("Tipos más frecuentes · clic para ver solo ese", "muted")
        kinds_box.addWidget(kinds_label)
        kinds_box.addWidget(bars)
        kinds_box.addStretch(1)
        actions = QVBoxLayout()
        actions.addWidget(grammar_btn)
        actions.addWidget(options_btn)
        actions.addWidget(export_btn)
        actions.addStretch(1)
        # En tres filas: en una sola, las fichas, las barras y los botones no cabían en 1093 px (125 %)
        column.addLayout(_row(ring, head, 1, spacing=theme.SPACE["section"]))
        middle = _row(kinds_box, actions, spacing=theme.SPACE["section"])
        middle.setStretch(0, 1)
        column.addLayout(middle)
        strip_label = _label("Capítulos", "muted")  # corto: más largo, el informe no cabía en 1093 px (125 %)
        strip_label.setToolTip("Avisos de cada capítulo: cuanto más intenso el color, más avisos; un clic deja solo los suyos")
        column.addLayout(_row(strip_label, strip, spacing=theme.SPACE["pad"]))
        # --- lista y detalle; sin nada que enseñar, en su lugar un aviso en el medio (vacíos parecían rotos)
        body = QStackedWidget()
        column.addWidget(body, 1)
        panes = QSplitter(Qt.Orientation.Horizontal)
        body.addWidget(panes)
        empty = QWidget()
        empty_column = QVBoxLayout(empty)
        empty_column.addStretch(1)
        empty_icon = _label(theme.ICONS["ok"])
        empty_icon.setStyleSheet(f"font-size: 40pt; color: {theme.colors(self.dark)['ok']};")
        empty_title = _label("", "big")
        empty_hint = _label("", "muted")
        empty_hint.setWordWrap(True)
        empty_hint.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        for widget in (empty_icon, empty_title):
            empty_column.addWidget(widget, 0, Qt.AlignmentFlag.AlignHCenter)
        empty_column.addWidget(empty_hint)  # a lo ancho: centrada en el layout, la línea ajustada salía cortada
        empty_column.addStretch(1)
        body.addWidget(empty)
        # El aviso primero y sin columna de gravedad: la dice el color, y el grupo la nombra (antes cada fila
        # repetía «● Menor» y el grupo ponía «N avisos» bajo «Dónde»: parecía otra fila más)
        table = qtk.RowList(("title", "where", "page"), {"title": "Aviso", "where": "Dónde", "page": "Pág."},
                            {"where": 118, "page": 42})
        table.setMinimumWidth(300)  # con 380 el informe pedía 1164 px y no cabía en 1093 (125 %)
        for level, color in levels.items():
            table.tag_configure(level, foreground=color)
        bold = QFont(table.font())
        bold.setWeight(QFont.Weight.DemiBold)
        table.tag_configure("group", font=bold)
        table.double_clicked.connect(lambda _: open_issue())  # doble clic: al editor, en el trozo exacto
        table.bind_key(Qt.Key.Key_E, lambda: open_issue())  # la solución lo dice: «(tecla E)»
        panes.addWidget(table)
        right = QWidget()
        side = QVBoxLayout(right)
        side.setContentsMargins(theme.SPACE["section"], 0, 0, 0)
        # El detalle con su barra: entero pedía 752 px de alto y la ventana no cabía en 1366x728
        detail = QScrollArea()
        detail.setWidgetResizable(True)
        detail.setFrameShape(QFrame.Shape.NoFrame)
        detail.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        detail.setWidget(right)
        heading = _label("", "title")
        heading.setWordWrap(True)
        side.addWidget(heading)
        place = _label("", "muted")  # capítulo › subtítulo · párrafo N de M · página
        place.setWordWrap(True)
        side.addWidget(place)
        texts = {}
        for name, caption in (("problem", "Problema"), ("solution", "Solución")):
            side.addWidget(_label(caption, "section"))  # en seminegrita: en gris pesaban menos que el texto
            texts[name] = QLabel()
            texts[name].setWordWrap(True)
            texts[name].setTextFormat(Qt.TextFormat.PlainText)  # un «<i>» de un comentario no es HTML aquí
            side.addWidget(texts[name])
        previews = {}
        after_label = _label("Arreglo", "section")
        no_fix = _label("Sin arreglo automático: sigue la solución.", "muted")
        no_fix.setWordWrap(True)
        no_fix.setContentsMargins(theme.SPACE["section"], 0, 0, 0)
        no_fix.hide()
        for name, caption in (("before", "En el texto"), ("after", "Arreglo")):
            side.addWidget(after_label if name == "after" else _label(caption, "section"))
            box = QTextBrowser()
            box.setOpenLinks(False)
            box.setFixedHeight(80)
            side.addWidget(box)
            previews[name] = box
        legend = _label("¶ marca un salto de párrafo", "muted")
        side.addWidget(legend)
        fix_btn = _button("Arreglar", lambda: apply([chosen_issue()]), "primary")
        all_btn = _button("Arreglar todos", lambda: confirm_all(same_kind(chosen_kind())))
        all_btn.setToolTip("Arreglar todos los avisos automáticos de este tipo")
        ignore_btn = _button("Ignorar", lambda: ignore(chosen_issue()))
        edit_btn = _button("Abrir en el editor", lambda: open_issue())
        edit_btn.setToolTip("Abre el capítulo con el trozo del aviso elegido (también con doble clic en la lista o la tecla E)")
        side.addStretch(1)
        aside = QWidget()  # el detalle se desplaza; los botones, siempre a la vista debajo
        aside_column = QVBoxLayout(aside)
        aside_column.setContentsMargins(0, 0, 0, 0)
        aside_column.addWidget(detail, 1)
        aside_column.addWidget(no_fix)  # fuera del área con scroll: bajo su borde, el aviso no se veía
        actions_row = _row(fix_btn, all_btn, edit_btn, 1, ignore_btn)
        actions_row.setContentsMargins(theme.SPACE["section"], 0, 0, 0)
        aside_column.addLayout(actions_row)
        panes.addWidget(aside)
        panes.setSizes([620, 500])
        _lock(panes)  # las listas tienen su tamaño
        column.addSpacing(4)
        column.addLayout(_row(1, _button("Cerrar", win.close)))

        def chosen_issue():
            chosen = table.selection()
            return state["report"][int(chosen[0])] if chosen and not chosen[0].startswith("k:") else None

        def chosen_kind():
            chosen = table.selection()
            if not chosen:
                return ""
            return chosen[0][2:] if chosen[0].startswith("k:") else state["report"][int(chosen[0])].kind

        def open_issue():
            issue = chosen_issue()
            if issue:
                self.edit_issue(issue)

        def kind_title(issue):
            """El nombre del tipo, sin lo de cada aviso: «Párrafo muy largo (900 caracteres)» -> «Párrafo muy largo»."""
            return re.sub(r"\s*(\([^)]*\)|:\s*«.*)$", "", issue.title)

        def sections():
            """[(título, inicio, fin)] de los capítulos del libro, como el editor: lo de antes del primero, aparte."""
            heads = self.section_heads() + [len(self.book.blocks)]
            found = [("Inicio del libro", 0, heads[0])] if heads[0] > 0 else []
            return found + [(self.tree.set(str(k), "title"), k, end) for k, end in zip(heads, heads[1:])]

        def fill(select=None):
            state["fill_id"] = fill_id = state.get("fill_id", 0) + 1
            state["pending"] = {}
            everything = self.quality_report()
            ignored_set = {tuple(k) for k in self.ignored}
            ignored, reported = [], []
            for i in everything:
                (ignored if tuple(_issue_key(i)) in ignored_set else reported).append(i)
            parts = sections()
            # Conteo de palabras por capítulo en una sola pasada (también da el total para la nota)
            chapter_words = [_word_count_fast("\n".join(_plain_fast(b) for b in self.book.blocks[s:e] if b.kind == "p"))
                             for _, s, e in parts]
            total_words = sum(chapter_words) if parts else self.word_count()
            state["all"], state["score"] = reported, convert.quality_score(reported, total_words)
            ring.set_score(state["score"])
            # Sin «Nota 98/100»: el anillo de al lado ya dice «98 de 100» (salía dos veces)
            summary.setText((_quality_summary(reported) or "No se encontró nada sospechoso.")
                            + (f" · {convert.counted(len(ignored), 'ignorado')}" if ignored else ""))
            level_counts = collections.Counter(LEVEL_PLURAL[i.level].capitalize() for i in reported)
            for name, chip in chips.items():
                count = len(reported) if name == "Todos" else len(ignored) if name == "Ignorados" else level_counts[name]
                chip.setText(f"{name} ({count})")
                chip.setChecked(name == show.get())
            base = ignored if show.get() == "Ignorados" else [
                i for i in reported if show.get() == "Todos" or LEVEL_PLURAL[i.level].capitalize() == show.get()]
            # tipos y capítulos, de lo que deja la gravedad elegida: un clic en ellos filtra un poco más
            counts = collections.Counter(i.kind for i in base)
            first = {i.kind: i for i in reversed(base)}
            bars.set_rows([(kind, kind_title(first[kind]), n, first[kind].level) for kind, n in counts.most_common()],
                          state["kind"])
            starts = [s for _, s, _ in parts]
            per_chapter = [[] for _ in parts]
            if starts:
                for i in base:
                    if i.block is not None:
                        idx = bisect.bisect_right(starts, i.block) - 1
                        if 0 <= idx < len(parts) and i.block < parts[idx][2]:
                            per_chapter[idx].append(i)
            strip.set_cells([(title, len(found), n,
                              next((lv for lv in convert.LEVELS if any(i.level == lv for i in found)), ""),
                              {lv: sum(i.level == lv for i in found) for lv in convert.LEVELS
                               if any(i.level == lv for i in found)})
                             for (title, _, _), found, n in zip(parts, per_chapter, chapter_words)],
                            state["chapter"])
            ch_bounds = (parts[state["chapter"]][1], parts[state["chapter"]][2]) if 0 <= state["chapter"] < len(parts) else None
            shown = [i for i in base if (not state["kind"] or i.kind == state["kind"])
                     and (ch_bounds is None or (i.block is not None and ch_bounds[0] <= i.block < ch_bounds[1]))]
            notes = ([f"tipo «{kind_title(first[state['kind']])}»"] if state["kind"] in first else []) + (
                [f"«{parts[state['chapter']][0]}»"] if 0 <= state["chapter"] < len(parts) else [])
            filters.setText(("Solo " + " · ".join(notes)) if notes else "")
            clear_filter.setVisible(bool(notes))
            state["report"] = shown
            clean = not reported and show.get() != "Ignorados"
            for widget in (strip_label, strip):  # sin avisos, cuadros grises sobran
                widget.setVisible(not clean)
            kinds_label.setVisible(bool(base))
            bars.setVisible(bool(base))
            body.setCurrentWidget(panes if shown else empty)
            empty_icon.setVisible(clean)
            empty_title.setText("Todo en orden" if clean else "Ningún aviso con este filtro")
            empty_hint.setText(
                ("El informe no encontró nada sospechoso en el libro: ni restos del PDF, ni puntuación rara, ni "
                 "párrafos cortados." + (f" Hay {convert.counted(len(ignored), 'aviso ignorado', 'avisos ignorados')}"
                                         ": míralos en «Ignorados»." if ignored else ""))
                if clean else "Elige «Todos» o quita el filtro para ver los demás avisos.")
            ignore_btn.setText("No ignorar" if show.get() == "Ignorados" else "Ignorar")
            win.setWindowTitle("Informe de calidad")
            state["places"] = self.issue_places(shown)
            by_kind = collections.defaultdict(list)
            for k, found in enumerate(shown):
                by_kind[found.kind].append((k, found))
            order = sorted(by_kind.items(),
                           key=lambda kv: (convert.LEVELS.index(kv[1][0][1].level), -len(kv[1])))
            groups = state["groups"] = {}
            all_rows = [str(k) for _, items in order for k, _ in items]
            target_iid = (all_rows[min(select, len(all_rows) - 1)] if isinstance(select, int)
                          else all_rows[0]) if all_rows else None
            # Primer pintado rápido: se insertan las cabeceras y hasta 60 filas de golpe; el resto (grupos
            # numerosos o plegados) entra por tandas con qtk.after(0, …) para no bloquear la ventana
            sync_budget = 60
            pending = state["pending"]
            state["filling"] = True
            table.setUpdatesEnabled(False)
            try:
                table.delete(*table.get_children())
                for kind, items in order:
                    n = len(items)
                    issue = items[0][1]
                    gid = f"k:{kind}"
                    table.insert("", "end", iid=gid, values=(f"{kind_title(issue)} ({n})", "", ""),
                                 tags=(issue.level, "group"))
                    table.rows[gid].setFirstColumnSpanned(True)  # el grupo, de lado a lado: un encabezado, no una fila
                    table.rows[gid].setToolTip(0, f"{convert.counted(n, 'aviso')} · {LEVEL_NAMES[issue.level][n != 1]}")
                    groups[kind] = [str(k) for k, _ in items]
                    row_specs = [(str(k), (found.title, state["places"][k][0], found.page), (found.level,))
                                 for k, found in items]
                    expanded = n <= 25 or len(order) == 1
                    has_target = target_iid in groups[kind]
                    take = min(n, max(sync_budget, groups[kind].index(target_iid) + 1 if has_target else 0)) if (
                        expanded or has_target) else 0
                    if take:
                        table.insert_batch(gid, row_specs[:take])
                        sync_budget = max(0, sync_budget - take)
                    if take < n:
                        pending[gid] = row_specs[take:]
                    table.rows[gid].setExpanded(expanded)  # los muy numerosos, plegados
            finally:
                state["filling"] = False
                table.setUpdatesEnabled(True)
            # El aviso que se elige solo al abrir o filtrar no mueve la ventana principal: llevarla a su capítulo
            # rehacía el EPUB de la vista previa y congelaba 0,7 s. Las vistas siguen al aviso que elige el usuario
            state["quiet"] = select is None
            if target_iid:
                table.selection_set(target_iid)
                table.see(target_iid)
            else:
                pick()
            state["quiet"] = False
            if pending:
                def drain():
                    if fill_id != state.get("fill_id") or not shiboken6.isValid(win):
                        return
                    todo = state.get("pending")
                    if not todo:
                        return
                    left = 200
                    table.setUpdatesEnabled(False)
                    try:
                        for gid in list(todo):
                            if left <= 0:
                                break
                            chunk = todo[gid][:left]
                            del todo[gid][:left]
                            if not todo[gid]:
                                del todo[gid]
                            if table.exists(gid):
                                table.insert_batch(gid, chunk)
                            left -= len(chunk)
                    finally:
                        table.setUpdatesEnabled(True)
                    if todo:
                        qtk.after(0, drain)

                qtk.after(0, drain)

        def same_kind(kind):
            return [i for i in state["report"] if i.kind == kind and i.edit]

        def pick():
            issue, kind = chosen_issue(), chosen_kind()
            group = [state["report"][int(k)] for k in state["groups"].get(kind, [])] if kind and not issue else []
            shown = issue or (group[0] if group else None)
            heading.setText(issue.title if issue else (f"{group[0].title.split(' (')[0]} · "
                                                        f"{convert.counted(len(group), 'aviso')}" if group else ""))
            cur_levels = theme.level_colors(self.dark)
            heading.setStyleSheet(f"color: {cur_levels[shown.level]};" if shown else "")
            place.setText(state["places"][int(table.selection()[0])][1] if issue else
                          ("Elige uno en la lista para verlo en el texto" if group else ""))
            texts["problem"].setText(shown.problem if shown else "")
            texts["solution"].setText(shown.solution if shown else "")
            if issue:
                block = self.book.blocks[issue.block] if issue.block is not None and issue.block < len(
                    self.book.blocks) else None
                paragraph = convert.shown_text(block, issue.block) if block is not None else issue.before
                previews["before"].setHtml(report.marked_html(paragraph.strip(), issue.span and (
                    issue.span[0] - (len(paragraph) - len(paragraph.lstrip())),
                    issue.span[1] - (len(paragraph) - len(paragraph.lstrip()))), self.dark)
                    if paragraph.strip() else html.escape(f"(texto de la página {issue.page} del original: míralo "
                                                          "en la vista previa)"))
                has_fix = bool(issue.edit)
                after_label.setVisible(has_fix)
                previews["after"].setVisible(has_fix)
                no_fix.setVisible(not has_fix)
                if issue.edit and issue.after:
                    previews["after"].setHtml(report.diff_html(issue.before, issue.after, self.dark))
                elif issue.edit:  # el arreglo quita el párrafo entero
                    previews["after"].setHtml(report.diff_html(issue.before, "", self.dark) + " <i>(se quita)</i>")
                else:
                    previews["after"].setHtml(html.escape("Sin arreglo automático: sigue la solución."))
            else:
                after_label.setVisible(True)
                previews["after"].setVisible(True)
                no_fix.setVisible(False)
                for box in previews.values():
                    box.clear()
            legend.setVisible(bool(issue and "¶" in (issue.before + issue.after)))
            fixable = bool(issue and issue.edit)
            fix_btn.setEnabled(fixable)
            # Desactivado, «Arreglar» no se dibuja como un botón principal gris: pasa a secundario
            if fix_btn.objectName() != ("primary" if fixable else ""):
                fix_btn.setObjectName("primary" if fixable else "")
                fix_btn.style().unpolish(fix_btn)
                fix_btn.style().polish(fix_btn)
            lacks_fix = bool(shown and not shown.edit)  # los controles siguen a la vista: el tooltip dice por qué no
            no_fix_tip = "Este aviso no tiene arreglo automático: corrígelo con «Abrir en el editor»."
            fix_btn.setToolTip(no_fix_tip if issue and not fixable else "")
            ignore_btn.setEnabled(bool(issue))
            edit_btn.setEnabled(bool(issue))
            count = len(same_kind(kind)) if kind else 0
            all_btn.setText(f"Arreglar todos ({count})")
            all_btn.setEnabled(count > 1 or (count == 1 and not issue))
            all_btn.setToolTip(no_fix_tip if lacks_fix and not all_btn.isEnabled()
                               else "Arreglar todos los avisos automáticos de este tipo")
            if issue and not state.get("quiet"):  # vistas previas, después: dibujar el PDF y el EPUB congelaba 0,6 s
                state["move"] = token = state.get("move", 0) + 1
                qtk.after(0, lambda: token == state["move"] and shiboken6.isValid(win) and move_previews(issue))

        def move_previews(issue):
            """Lleva las vistas previas de la ventana principal al aviso: solo el último elegido, si se pasó deprisa."""
            term = " ".join(issue.text.split()[:6])
            if issue.block is None or not term:
                self.show_found(issue.page, term)
            else:
                self.show_match(issue.block, issue.page, term)

        def recolor(dark):
            ring.set_dark(dark)
            bars.set_dark(dark)
            strip.set_dark(dark)
            for level, color in theme.level_colors(dark).items():
                table.tag_configure(level, foreground=color)
            empty_icon.setStyleSheet(f"font-size: 40pt; color: {theme.colors(dark)['ok']};")
            pick()

        win.recolor = recolor

        def apply(issues):
            # De atrás adelante, y sin pisarse: un arreglo que toca lo que otro ya cambió se deja para luego
            edits, limit = [], len(self.book.blocks) + 1
            for issue in sorted(issues, key=lambda i: -i.edit[0]):
                if issue.edit[1] <= limit:
                    edits.append(issue.edit)
                    limit = issue.edit[0]
            self.apply_fixes(edits, f"{convert.counted(len(edits), 'aviso arreglado', 'avisos arreglados')} · Ctrl+Z para deshacer")
            fill(position())

        def position():
            chosen = table.selection()
            rows = [iid for kind in state["groups"] for iid in state["groups"][kind]]
            return rows.index(chosen[0]) if chosen and chosen[0] in rows else 0

        def confirm_all(issues):
            """Antes de «Arreglar todos»: cada cambio con su casilla; solo los marcados, en un único Ctrl+Z."""
            if not issues:
                return
            box, layout = self.dialog("Arreglar todos", parent=win)
            box.resize(760, 460)
            layout.addWidget(_label(f"{issues[0].title.split(' (')[0]}: desmarca los que no quieras cambiar", "title"))
            listing = QListWidget()
            for issue in issues:
                change = report.change_snippet(issue.before, issue.after) if issue.after else f"se quita: {issue.before}"
                item = QListWidgetItem(f"pág. {issue.page} · {change}")
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked)
                item.setToolTip(f"Ahora: {issue.before}\nCon el arreglo: {issue.after or '(se quita)'}")
                listing.addItem(item)
            layout.addWidget(listing, 1)

            def marked():
                return [issue for n, issue in enumerate(issues) if listing.item(n).checkState() == Qt.CheckState.Checked]

            def mark(on):
                for n in range(listing.count()):
                    listing.item(n).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

            def go():
                chosen = marked()
                box.close()
                if chosen:
                    apply(chosen)

            go_btn = _button(f"Arreglar {len(issues)}", go, "primary")
            listing.itemChanged.connect(lambda _: (go_btn.setText(f"Arreglar {len(marked())}"),
                                                   go_btn.setEnabled(bool(marked()))))
            layout.addLayout(_row(_button("Marcar todos", lambda: mark(True)),
                                  _button("Desmarcar todos", lambda: mark(False)), 1, go_btn,
                                  _button("Cancelar", box.close)))
            box.parts = {"list": listing, "go": go, "mark": mark}
            box.show()
            self.fix_all_window = box

        def ignore(issue):
            """Ignorar (o volver a mostrar) un aviso: se recuerda en la revisión. Un comentario del revisor se quita."""
            if issue is None:
                return
            key = _issue_key(issue)
            if issue.kind == "comment":
                self.remove_comment(issue)
            else:
                self.ignored = [k for k in self.ignored if k != key] if key in self.ignored else self.ignored + [key]
            self.update_quality()
            fill(position())

        def flush_group(item):
            if state.get("filling"):  # el primer pintado ya dejó las visibles; el resto entra por tandas
                return
            gid = item.data(0, qtk.IID)
            rest = state.get("pending", {}).get(gid)
            if rest and table.exists(gid):
                chunk = rest[:200]
                del rest[:200]
                if not rest:
                    state["pending"].pop(gid, None)
                table.insert_batch(gid, chunk)

        table.itemExpanded.connect(flush_group)
        table.selected.connect(pick)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            fill()
        finally:
            QApplication.restoreOverrideCursor()
        win.show()
        win.parts = {"table": table, "summary": summary, "heading": heading, "texts": texts, "previews": previews,
                     "fix": fix_btn, "all": all_btn, "ignore": ignore_btn, "show": show, "fill": fill,
                     "echoes": options_btn, "place": place, "edit": edit_btn, "no_fix": no_fix, "ring": ring, "chips": chips,
                     "bars": bars, "strip": strip, "filters": filters, "clear": clear_filter,
                     "empty": empty, "empty_title": empty_title,
                     "rows": lambda: [iid for kind in state["groups"] for iid in state["groups"][kind]],
                     "state": state}
        self.quality_window = win
