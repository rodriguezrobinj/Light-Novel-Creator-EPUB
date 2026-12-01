"""Tarjetas de traducción y diálogos de coherencia y glosario."""
import concurrent.futures
import queue
import re
import threading
import time

import shiboken6
from PySide6.QtCore import QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QTextLayout
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QComboBox, QHBoxLayout, QHeaderView, QLabel,
                               QLineEdit, QPlainTextEdit, QStyle, QStyleOptionViewItem, QStyledItemDelegate,
                               QTabWidget, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

from lnc.motor import convert, translate
from lnc.qt import qtk, theme
from lnc.qt.qtk import messagebox


MARKUP = re.compile(r"</?(?:i|b|sup|sc)>")  # cursiva y negrita de section_text: en la lista no se leen las etiquetas
LANG_ROLE = Qt.ItemDataRole.UserRole + 7  # («EN → ES», otro destino que el elegido) de una fila de «Traducir»
WARN_ROLE = Qt.ItemDataRole.UserRole + 8  # avisos de español de la traducción de una fila de «Traducir»
DONE_STATES = ("Traducido", "Revisado", "Aplicado")  # estados de «Traducir» que junta el filtro «Traducidos»


def lang_code(code):
    """«EN», «ES»…; «auto» queda como «Auto»: no se sabe qué idioma detectó el motor."""
    return "Auto" if code == "auto" else code.upper()


def _two_lines(text, font, width):
    """Las dos primeras líneas de text a ese ancho; la segunda acaba en «…» si queda más."""
    layout = QTextLayout(text, font)
    layout.beginLayout()
    line = layout.createLine()
    if not line.isValid():
        layout.endLayout()
        return ["", ""]
    line.setLineWidth(width)
    end = line.textStart() + line.textLength()
    layout.endLayout()
    return [text[:end].rstrip(), QFontMetrics(font).elidedText(text[end:].strip(), Qt.TextElideMode.ElideRight, width)]


class _Cards(QStyledItemDelegate):
    """Fila de «Traducir» como tarjeta: el original arriba y su traducción debajo, dos líneas cada uno, sin las
    etiquetas <i> y <b>; en la columna del estado, un punto de su color. Con columnas de una línea, un párrafo
    largo y su traducción se leían como un solo bloque."""
    PAD = 5  # con 7 cada párrafo pedía 85 px y solo cabían dos filas y media

    def __init__(self, tree, colors):
        super().__init__(tree)
        self.colors = colors  # () -> (colores del tema, de los estados): cambian al cambiar de tema

    def sizeHint(self, option, index):
        return QSize(super().sizeHint(option, index).width(),
                     4 * QFontMetrics(option.font).lineSpacing() + 3 * self.PAD)

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        opt.widget.style().drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        tones, states = self.colors()
        item = self.parent().itemFromIndex(index)
        step = QFontMetrics(opt.font).lineSpacing()
        box = option.rect.adjusted(self.PAD + 4, self.PAD, -self.PAD, -self.PAD)
        painter.save()
        painter.setPen(QColor(tones["line"]))
        painter.drawLine(option.rect.bottomLeft(), option.rect.bottomRight())
        if index.column() == 0:
            original, translation = item.text(0), item.text(1)
            head = QFont(opt.font)
            head.setBold(original.startswith("# "))
            original = MARKUP.sub("", convert.split_prefix(original)[1])
            hint = QFont(opt.font)
            hint.setItalic(True)
            blocks = [(original, head, tones["muted"]),
                      (MARKUP.sub("", translation), head, tones["ink"]) if translation
                      else ("Sin traducir", hint, tones["hint"])]
            parts = [(font, color, [p for p in _two_lines(text, font, box.width()) if p]) for text, font, color in blocks]
            # Los dos juntos y en el centro de la fila: un original de una línea no deja hueco antes de su traducción
            y = option.rect.top() + (option.rect.height() - step * sum(len(p) for *_, p in parts) - self.PAD // 2) // 2
            for font, color, lines in parts:
                painter.setFont(font)
                painter.setPen(QColor(color))
                for part in lines:
                    painter.drawText(QRect(box.left(), y, box.width(), step),
                                     Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, part)
                    y += step
                y += self.PAD // 2
        else:
            state = item.text(index.column())
            color = QColor(states.get(state, tones["muted"]))
            painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            painter.setBrush(color)
            painter.setPen(Qt.PenStyle.NoPen)
            pair, warned = index.data(LANG_ROLE), index.data(WARN_ROLE)
            middle = option.rect.center().y() - (bool(pair) + bool(warned)) * step // 2  # con sus líneas debajo
            painter.drawEllipse(QRectF(box.left(), middle - 4, 8, 8))
            painter.setPen(color)
            painter.drawText(QRect(box.left() + 14, middle - step // 2, box.width() - 14, step),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, state)
            below = middle + step // 2
            if pair:  # «EN → JA» en color de aviso si no es el destino elegido: traducido a otro idioma por error
                text, wrong = pair
                font = QFont(opt.font)
                font.setBold(wrong)
                painter.setFont(font)
                painter.setPen(QColor(tones["warn"] if wrong else tones["muted"]))
                painter.drawText(QRect(box.left() + 14, below, box.width() - 14, step),
                                 Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, text)
                below += step
            if warned:  # erratas y avisos de calidad de la traducción
                painter.setFont(opt.font)
                painter.setPen(QColor(tones["warn"]))
                painter.drawText(QRect(box.left() + 14, below, box.width() - 14, step),
                                 Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                                 "▲ " + convert.counted(warned, "aviso"))
        painter.restore()



def _propose_glossary(found, samples, name, args, known, known_names):
    got_terms, got_people = {}, {}
    try:
        with concurrent.futures.ThreadPoolExecutor(len(samples)) as pool:
            jobs = [pool.submit(translate.propose, name, sample, *args, known=known) for sample in samples]
            for n, job in enumerate(concurrent.futures.as_completed(jobs), 1):
                got = job.result()
                for a, b in got[0]:
                    got_terms.setdefault(a, b)
                for line in got[1]:  # el mismo personaje en dos trozos: la primera nota, o la más larga
                    who = line.split(":")[0]  # de un conocido (cada trozo amplía lo suyo)
                    if who not in got_people or (who in known_names and len(line) > len(got_people[who])):
                        got_people[who] = line
                found.put(("progress", n))
        found.put(([[a, b] for a, b in got_terms.items()], list(got_people.values())))
    except Exception as e:  # TranslateError ya viene en español
        found.put(str(e) or type(e).__name__)


def bind_views(win, owner, work, done, prefs, src, dst, engine, model, base, api_key,
               scope, chips, lang_filter, search, table, status, fill, keep, refresh, show_rows):
    """Enlaza los diálogos secundarios con esta ventana."""
    def coherence():
        """Términos del original que la traducción escribe de varias formas: se elige una, entra en el glosario de
        la serie y la lista deja a la vista los párrafos con las otras, para retraducirlos o corregirlos. No se
        cambia el texto solo: el género y el número romperían la frase."""
        keep()
        pairs = list({code: (code, text, done[code]["text"])
                      for _, _, text in translate.units(owner.book, 0, len(owner.book.blocks))
                      if (code := translate.key(text)) in done}.values())
        found = translate.inconsistent(pairs, owner.tr_glossary)
        if not found:
            messagebox.showinfo("Coherencia", "No se ve ningún término traducido de varias formas."
                                if pairs else "Aún no hay nada traducido que comparar.", parent=win)
            return
        box, inner = owner.dialog("Coherencia de términos", modal=True)
        box.resize(780, 520)
        note = qtk.label("Estos nombres y términos del original están traducidos de más de una forma. Elige uno, "
                      "la forma que debe quedar y «Usar esta forma»: entra en el glosario y la lista te deja "
                      "los párrafos con las otras formas para retraducirlos o corregirlos.", "muted")
        note.setWordWrap(True)
        inner.addWidget(note)
        terms = qtk.RowList(("term", "forms"), {"term": "Término del original", "forms": "Cómo está traducido"},
                            {"term": 220}, stretch="forms")
        for n, (term, forms) in enumerate(found):
            terms.insert("", "end", iid=str(n), values=(term, " · ".join(f"«{f}» {len(keys)}" for f, keys in forms)))
        inner.addWidget(terms, 1)
        choice = QComboBox()
        choice.setMinimumContentsLength(30)

        def show_forms():
            choice.clear()
            for iid in terms.selection()[:1]:
                choice.addItems([form for form, _ in found[int(iid)][1]])

        def use():
            if not terms.selection() or choice.currentIndex() < 0:
                return
            term, forms = found[int(terms.selection()[0])]
            owner.tr_glossary = [pair for pair in owner.tr_glossary if pair[0] != term] + [[term, choice.currentText()]]
            owner.save_review()  # el glosario va con la serie: que no dependa de otro guardado
            others = {k for n, (_, keys) in enumerate(forms) if n != choice.currentIndex() for k in keys}
            box.close()
            if scope.currentData() is not None:  # los párrafos pueden estar en cualquier capítulo
                scope.setCurrentIndex(0)
                fill()
            else:
                refresh(set(done))  # el término nuevo deja en «Dudoso» los que no lo siguen
            work["only"] = others
            chips["all"].setChecked(True)
            search.clear()
            lang_filter.setCurrentIndex(0)
            show_rows()
            table.clearSelection()
            shown = [iid for iid, item in table.rows.items() if not item.isHidden()]
            for iid in shown:
                table.rows[iid].setSelected(True)
            if shown:
                table.see(shown[0])
            status.setText(f"{convert.counted(len(shown), 'párrafo', 'párrafos')} con otra forma de «{term}»: pulsa "
                           f"«Retraducir selección» o corrígelos a mano. Un filtro vuelve a mostrar todos.")

        terms.selected.connect(show_forms)
        terms.selection_set("0")
        show_forms()
        inner.addLayout(qtk.row(QLabel("Forma que debe quedar:"), choice, 1,
                             qtk.button("Usar esta forma", use, "primary"), qtk.button("Cerrar", box.close)))
        box.show()
        win.coherence_box = {"box": box, "table": terms, "forms": choice, "use": use}

    def edit_glossary():
        """Lo que guía a la IA, en pestañas: glosario (tabla con las veces que sale cada término), personajes (una
        fila por personaje) y estilo. Glosario y personajes son de la serie; el estilo, de las preferencias. En
        dos cajas de texto, con muchos términos y notas largas, todo se leía como un solo párrafo."""
        box, inner = owner.dialog("Glosario y estilo de traducción", modal=True)
        box.resize(820, 600)
        whole = "\n".join(t for _, _, t in translate.units(owner.book, 0, len(owner.book.blocks)))
        tabs = QTabWidget()
        inner.addWidget(tabs, 1)

        def table(headings):
            grid = QTableWidget(0, len(headings))
            grid.setHorizontalHeaderLabels(headings)
            grid.verticalHeader().hide()
            grid.setAlternatingRowColors(True)
            grid.setShowGrid(False)
            grid.setWordWrap(True)
            grid.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            grid.horizontalHeader().setDefaultAlignment(Qt.AlignmentFlag.AlignLeft)
            return grid

        def page(*parts):
            widget = QWidget()
            lay = QVBoxLayout(widget)
            lay.setContentsMargins(0, 10, 0, 0)
            lay.setSpacing(8)
            for part in parts:
                if isinstance(part, QHBoxLayout):
                    lay.addLayout(part)
                else:
                    lay.addWidget(part, 1 if isinstance(part, (QTableWidget, QPlainTextEdit)) else 0)
            return widget

        def explain(text):
            label = qtk.label(text, "muted")
            label.setWordWrap(True)
            return label

        # Glosario
        terms = table(["Original", "Traducción", "En el tomo"])
        head = terms.horizontalHeader()
        head.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        head.setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        head.setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)

        def add_term(a="", b=""):
            n = terms.rowCount()
            terms.insertRow(n)
            times = whole.count(a) if a else 0
            cells = [QTableWidgetItem(a), QTableWidgetItem(b),
                     QTableWidgetItem(convert.counted(times, "vez", "veces") if a else "")]
            cells[2].setFlags(cells[2].flags() & ~Qt.ItemFlag.ItemIsEditable)  # se cuenta, no se escribe
            cells[2].setForeground(QColor(theme.colors(owner.dark)["muted"]))
            for c, cell in enumerate(cells):
                terms.setItem(n, c, cell)
            return n

        term_search = QLineEdit()
        term_search.setPlaceholderText("Buscar término")
        term_search.setClearButtonEnabled(True)

        def find_terms():
            query = term_search.text().strip().lower()
            for n in range(terms.rowCount()):
                terms.setRowHidden(n, bool(query) and not any(
                    query in (terms.item(n, c).text() if terms.item(n, c) else "").lower() for c in (0, 1)))

        term_search.textChanged.connect(lambda _: find_terms())

        def new_row(grid, add):
            term_search.clear()
            n = add()
            grid.setCurrentCell(n, 0)
            grid.scrollToItem(grid.item(n, 0))
            grid.editItem(grid.item(n, 0))

        def remove(grid):
            for n in sorted({i.row() for i in grid.selectedIndexes()}, reverse=True):
                grid.removeRow(n)
            titles()

        tabs.addTab(page(explain("Cada término se traduce siempre así («Witch Cult» → «Culto de la Bruja»). Lo usa "
                                 "la IA; Google y DeepL no. Pasa a los demás tomos de la serie. Doble clic en una "
                                 "celda para cambiarla."),
                         qtk.row(term_search, 1, qtk.button("Añadir término", lambda: new_row(terms, add_term)),
                              qtk.button("Quitar", lambda: remove(terms))), terms), "")

        # Personajes
        people = table(["Personaje", "Cómo es, cómo habla y a quién trata de tú o de usted"])
        people.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.Interactive)
        people.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        people.setColumnWidth(0, 190)

        def add_person(name="", about=""):
            n = people.rowCount()
            people.insertRow(n)
            first = QTableWidgetItem(name)
            bold = first.font()
            bold.setBold(True)
            first.setFont(bold)
            people.setItem(n, 0, first)
            people.setItem(n, 1, QTableWidgetItem(about))
            people.resizeRowToContents(n)
            return n

        people.itemChanged.connect(lambda item: people.resizeRowToContents(item.row()))
        tabs.addTab(page(explain("Una fila por personaje: así la IA no equivoca el género ni el trato. Pasa a los "
                                 "demás tomos de la serie."),
                         qtk.row(1, qtk.button("Añadir personaje", lambda: new_row(people, add_person)),
                              qtk.button("Quitar", lambda: remove(people))), people), "")

        # Estilo
        variant, honorifics = QComboBox(), QCheckBox("Mantener honoríficos (-san, -kun…)")
        chapter = QCheckBox("La IA ve el capítulo entero")
        for code, label in translate.VARIANTS.items():
            variant.addItem(label, code)
        variant.setCurrentIndex(max(0, variant.findData(prefs.get("variant", ""))))
        honorifics.setChecked(bool(prefs.get("honorifics", True)))
        chapter.setChecked(bool(prefs.get("chapter", True)))
        general = QPlainTextEdit()
        general.setPlaceholderText("Indicaciones para todo el libro, una por línea (p. ej. «Los monstruos hablan "
                                   "en tercera persona»)")
        tabs.addTab(page(qtk.row(QLabel("Español de:"), variant, 1),
                         explain("Solo cuando el destino es español: España usa «vosotros» y su vocabulario; "
                                 "Latinoamérica, «ustedes» y palabras que se entienden en todos los países."),
                         honorifics,
                         explain("Marcado, «Subaru-kun» se queda igual. Sin marcar, la IA lo cambia por la forma "
                                 "de tratarse del español (el tono, «señorita», «maestro»…)."),
                         chapter,
                         explain("Con el capítulo original delante, la IA sabe quién habla y qué viene después. "
                                 "Gasta más texto de entrada, que las API cobran rebajado al repetirse; los "
                                 "modelos en tu equipo no lo reciben."),
                         qtk.label("INDICACIONES GENERALES", "muted"), general), "Estilo")

        # tr_notes guarda personajes («Nombre: nota») e indicaciones generales, una por línea
        for line in owner.tr_notes.splitlines():
            found = re.match(r"\s*([^:]{1,40}?)\s*:\s*(\S.*)", line)
            if found and len(found[1].split()) <= 4:
                add_person(found[1], found[2].strip())
            elif line.strip():
                general.appendPlainText(line.strip())
        for a, b in owner.tr_glossary:
            add_term(a, b)

        def cells(grid):
            return [[(grid.item(n, c).text() if grid.item(n, c) else "").strip() for c in (0, 1)]
                    for n in range(grid.rowCount())]

        def pairs():
            out = {}
            for a, b in cells(terms):
                if a and b:
                    out.setdefault(a, b)
            return [[a, b] for a, b in out.items()]

        def notes():
            lines = [line.strip() for line in general.toPlainText().splitlines() if line.strip()]
            return "\n".join(lines + [f"{a}: {b}" for a, b in cells(people) if a and b])

        def titles():
            tabs.setTabText(0, f"Glosario ({terms.rowCount()})")
            tabs.setTabText(1, f"Personajes ({people.rowCount()})")

        terms.model().rowsInserted.connect(lambda *_: titles())
        people.model().rowsInserted.connect(lambda *_: titles())
        titles()
        note = qtk.label("", "muted")
        note.setWordWrap(True)
        inner.addWidget(note)

        def add_names():
            """Los nombres propios de este tomo que salen 5 veces o más, iguales en los dos lados para corregir."""
            have = {a for a, _ in cells(terms)}
            names = sorted(((n, f) for f, n in convert.proper_names(owner.book).items() if n >= 5 and f not in have),
                           reverse=True)
            if not names:
                messagebox.showinfo("Glosario de traducción", "No hay nombres nuevos que salgan 5 veces o más en "
                                                              "este tomo.", parent=box)
                return
            for _, f in names:
                add_term(f, f)
            tabs.setCurrentIndex(0)
            note.setText(f"{convert.counted(len(names), 'nombre añadido', 'nombres añadidos')} al glosario, igual "
                         f"en los dos lados: cambia la traducción de los que no se queden así.")

        def suggest():
            """La IA lee el libro y propone términos y personajes; nada se guarda sin «Aceptar»."""
            name, info = engine.currentText(), translate.ENGINES[engine.currentText()]
            if info["kind"] not in translate.AI:
                messagebox.showinfo("Glosario y estilo", "Esto lo propone una IA: elige una en «Motor» (OpenAI, "
                                                         "DeepSeek, Claude, Gemini…).", parent=box)
                return
            if info.get("key") and not api_key.text().strip():
                messagebox.showerror("Glosario y estilo", f"Falta la clave de {name}.", parent=box)
                return
            # Cuatro trozos repartidos por el libro (el principio solo trae créditos y pocos personajes), pedidos a
            # la vez: tarda lo que uno y la ventana puede decir cuántos van
            step = max(1, (len(whole) - 7500) // 3)
            samples = [whole[n * step:n * step + 7500] for n in range(4)] if len(whole) > 30000 else [whole]
            names = [f for f, _ in sorted(convert.proper_names(owner.book).items(), key=lambda p: -p[1])[:60]]
            args = (src.currentData(), dst.currentData(), api_key.text().strip(), model.currentText().strip(),
                    base.text().strip() if info.get("custom") else "", names, whole)
            found, started = queue.Queue(), time.time()
            # Las notas de los tomos anteriores: la IA amplía la de un personaje si este tomo cuenta algo nuevo
            known = [f"{a}: {b}" for a, b in cells(people) if a and b]
            known_names = {line.split(":")[0] for line in known}

            suggest_btn.setEnabled(False)
            suggest_btn.setText(f"Leyendo el libro… 0 de {len(samples)}")
            threading.Thread(target=_propose_glossary, args=(found, samples, name, args, known, known_names),
                             daemon=True).start()

            def wait():
                if not shiboken6.isValid(box):
                    return
                try:
                    result = found.get_nowait()
                    while result[0] == "progress":
                        suggest_btn.setText(f"Leyendo el libro… {result[1]} de {len(samples)}")
                        result = found.get_nowait()
                except queue.Empty:
                    note.setText(f"La IA lee {convert.counted(len(samples), 'trozo', 'trozos')} del libro a la "
                                 f"vez; suele tardar un minuto. Van {int(time.time() - started)} s.")
                    qtk.after(200, wait)
                    return
                suggest_btn.setText("Proponer con la IA")
                suggest_btn.setEnabled(True)
                if isinstance(result, str):
                    note.setText("")
                    messagebox.showerror("Glosario y estilo", result, parent=box)
                    return
                have, known = {a for a, _ in cells(terms)}, {a for a, _ in cells(people)}
                new_terms = [(a, b) for a, b in result[0] if a not in have]
                new_people = [line.partition(":")[::2] for line in result[1] if line.split(":")[0] not in known]
                for a, b in new_terms:
                    add_term(a, b)
                # La nota ampliada de un conocido, en su fila: en cursiva y con la anterior en el tooltip
                rows_now, grown = {a: (n, b) for n, (a, b) in enumerate(cells(people))}, 0
                for line in result[1]:
                    who, _, about = (part.strip() for part in line.partition(":"))
                    if who in rows_now and about and about != rows_now[who][1] and people.item(rows_now[who][0], 1):
                        item = people.item(rows_now[who][0], 1)
                        item.setText(about)
                        font = item.font()
                        font.setItalic(True)
                        item.setFont(font)
                        item.setToolTip(f"Antes: {rows_now[who][1]}")
                        grown += 1
                for a, b in new_people:
                    add_person(a.strip(), b.strip())
                found_text = [convert.counted(len(new_terms), 'término nuevo', 'términos nuevos'),
                              convert.counted(len(new_people), 'personaje nuevo', 'personajes nuevos')]
                if grown:
                    found_text.append(convert.counted(grown, "nota ampliada", "notas ampliadas")
                                      + " (en cursiva; la anterior, al pasar el ratón)")
                note.setText(f"La IA propone {', '.join(found_text[:-1])} y {found_text[-1]}: revísalos antes de "
                             f"aceptar.")

            qtk.after(200, wait)

        def accept():
            owner.tr_glossary, owner.tr_notes = pairs(), notes()
            prefs.update(variant=variant.currentData(), honorifics=honorifics.isChecked(),
                         chapter=chapter.isChecked())
            owner.settings["translate"] = prefs
            owner.save_settings()
            owner.save_review()  # glosario y personajes van con la serie: que no dependan de otro guardado
            refresh(set(done))  # un término nuevo del glosario puede dejar traducciones en «Dudoso»
            box.close()

        suggest_btn = qtk.button("Proponer con la IA", suggest)
        inner.addLayout(qtk.row(qtk.button("Añadir nombres de este tomo", add_names), suggest_btn, 1,
                             qtk.button("Aceptar", accept, "primary"), qtk.button("Cancelar", box.close)))
        box.show()
        win.glossary_box = {"box": box, "terms": terms, "people": people, "general": general, "tabs": tabs,
                            "variant": variant, "honorifics": honorifics, "chapter": chapter, "suggest": suggest,
                            "accept": accept, "note": note, "add_term": add_term, "add_person": add_person,
                            "add_names": add_names, "pairs": pairs, "notes": notes}

    return coherence, edit_glossary
