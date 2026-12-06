"""Construcción y edición de la ventana «Traducir»."""
import collections
import re

import shiboken6
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (QButtonGroup, QComboBox, QFrame, QGridLayout, QLabel, QLineEdit,
                               QPlainTextEdit, QProgressBar, QPushButton, QSplitter, QVBoxLayout, QWidget)

from lnc.editor import editor
from lnc.motor import convert, translate
from lnc.qt import qtk, theme
from lnc.qt.qtk import messagebox
from lnc.util import sidefiles

from .jobs import bind_jobs
from .storage import path, read, remember_series, series_memory
from .views import DONE_STATES, LANG_ROLE, MARKUP, _Cards, bind_views, lang_code


def show(owner):
    """Traducción automática con revisión lado a lado, como Ebook Translator de Calibre: cada párrafo con su
    traducción, que se corrige a mano o se pide otra vez; «Aplicar al libro» los cambia de una vez. Lo traducido
    se guarda junto al PDF tras cada lote: se puede cerrar y seguir otro día sin pagar dos veces lo mismo."""
    if not (owner.book and owner.pdf):
        return None
    old = getattr(owner, "translate_window", None)
    # Oculta pero terminando su lote (se cerró a mitad): vuelve la misma, si es de este libro
    if (old and shiboken6.isValid(old) and old.parts["book"] is owner.book
            and (old.isVisible() or old.parts["work"]["thread"])):
        old.parts["work"]["closing"] = False
        old.show()
        old.raise_()
        old.activateWindow()
        return old
    pdf = owner.pdf  # la ventana guarda siempre en su libro, aunque mientras tanto se abra otro
    saved = read(pdf)
    done = saved["done"]
    series = owner.series_var.get()
    memory = series_memory(pdf, series)  # lo ya traducido en los otros tomos de la serie
    sources = {v["source"]: k for k, v in memory.items() if v.get("source")}  # original -> su clave
    if not isinstance(owner.settings.get("translate"), dict):
        owner.settings["translate"] = {}
    prefs = owner.settings["translate"]  # el mismo dict que edita Opciones → Traducción
    for name in ("models", "keys"):
        if not isinstance(prefs.get(name), dict):
            prefs[name] = {}
    win, column = owner.dialog("Traducir")
    owner.translate_window = win
    win.resize(1100, 760)
    src, dst, engine, scope = QComboBox(), QComboBox(), QComboBox(), QComboBox()
    for code, name in translate.LANGS.items():
        src.addItem(name, code)
        if code != "auto":
            dst.addItem(name, code)
    src.setCurrentIndex(max(0, src.findData(saved["src"] if done else prefs.get("src", "auto"))))
    dst.setCurrentIndex(max(0, dst.findData(saved["dst"] if done else prefs.get("dst", "es"))))
    engine.addItems(list(translate.ENGINES))
    engine.setCurrentIndex(max(0, engine.findText(str(prefs.get("engine", "")))))
    sections = owner.translation_sections()
    scope.addItem("Todo el libro", None)
    for n, (_, _, title) in enumerate(sections):
        scope.addItem(title, n)
    scope.setMinimumContentsLength(34)
    scope.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    model, base, api_key = QComboBox(), QLineEdit(), QLineEdit()
    # Se elige de los que da «Buscar modelos» u «Otro…» para escribirlo
    model.setMinimumContentsLength(22)
    model.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    model.setPlaceholderText("Elige uno")
    qtk.ask_other(model, lambda now: qtk.ask_line(win, "Modelo", "Nombre del modelo:", now))
    models_btn = qtk.button("Buscar modelos", lambda: find_models())
    api_key.setEchoMode(QLineEdit.EchoMode.Password)
    base.setPlaceholderText("http://localhost:11434/v1")
    base.setMinimumWidth(260)
    model_label, base_label, key_label = QLabel("Modelo:"), QLabel("URL:"), QLabel("Clave:")
    glossary_btn = qtk.button("Glosario y estilo…", lambda: edit_glossary())
    settings = QFrame()
    settings.setObjectName("card")
    inside = QVBoxLayout(settings)
    inside.setContentsMargins(12, 10, 12, 10)
    inside.setSpacing(8)
    # Motor, modelo y clave se eligen en Opciones → Traducción; aquí solo se ven en el resumen. Los controles
    # siguen, ocultos: de ellos leen traducir, revisar con la IA y el glosario
    summary = qtk.label("", "muted")
    engine_btn = qtk.button("Motor y claves…", lambda: owner.open_options("Traducción"))
    engine_box = QWidget()
    engine_box.setLayout(qtk.row(engine, model_label, model, models_btn, base_label, base, key_label, api_key))
    engine_box.hide()
    inside.addLayout(qtk.row(QLabel("De:"), src, QLabel("A:"), dst, summary, engine_btn, 1, QLabel("Alcance:"),
                          scope, glossary_btn))
    inside.addLayout(qtk.row(engine_box, 1))
    hint = qtk.label("", "muted")
    hint.setWordWrap(True)
    inside.addWidget(hint)
    column.addWidget(settings)
    # Filtros por estado con su cuenta y buscador: entre miles de párrafos se va directo a lo que falta
    chips, chip_group = {}, QButtonGroup(win)
    for key, label in (("all", "Todos"), ("Pendiente", "Pendientes"), ("Dudoso", "Dudosos"),
                       ("Con fallos", "Con fallos"), ("warn", "Con avisos"), ("De la serie", "De la serie"),
                       ("A mano", "A mano"), ("done", "Traducidos")):
        chip = QPushButton(label)
        chip.setObjectName("chip")
        chip.setCheckable(True)
        chip.clicked.connect(lambda _=False: (work.update(only=None), show_rows()))
        chip_group.addButton(chip)
        chips[key] = chip
    chips["all"].setChecked(True)
    search = QLineEdit()
    search.setPlaceholderText("Buscar en original y traducción")
    search.setClearButtonEnabled(True)
    search.setMinimumWidth(220)
    search.textChanged.connect(lambda _: show_rows())
    lang_filter = QComboBox()
    lang_filter.setMinimumContentsLength(20)
    lang_filter.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    lang_filter.setToolTip("Solo los párrafos traducidos de un idioma a otro: para encontrar los que se tradujeron "
                           "a un idioma por error y volver a traducirlos")
    lang_filter.activated.connect(lambda _: show_rows())
    inside.addLayout(qtk.row(search, 1, qtk.label("Idioma:"), lang_filter))
    column.addLayout(qtk.row(*chips.values(), 1))
    panes = QSplitter(Qt.Orientation.Vertical)
    column.addWidget(panes, 1)
    table = qtk.RowList(("orig", "trans", "state"), {"orig": "Original", "trans": "Traducción", "state": "Estado"},
                        {"state": 120}, stretch="orig")
    table.setHeaderHidden(True)
    table.setColumnHidden(1, True)  # la traducción va dentro de la tarjeta, bajo el original
    table.setItemDelegate(_Cards(table, lambda: (theme.colors(owner.dark), theme.state_colors(owner.dark))))
    table.setSelectionMode(table.SelectionMode.ExtendedSelection)  # varios con Ctrl o Mayús: «Retraducir selección»
    panes.addWidget(table)
    bottom = QWidget()
    lower = QGridLayout(bottom)
    lower.setContentsMargins(0, 8, 0, 0)
    lower.setHorizontalSpacing(10)
    for side in (0, 1):  # mitad y mitad: una corrección larga con sus botones no estrecha el original
        lower.setColumnStretch(side, 1)
        lower.setColumnMinimumWidth(side, 300)
    original_box, translation_box = QPlainTextEdit(), QPlainTextEdit()
    for pane in (original_box, translation_box):
        font = pane.font()
        font.setPointSizeF(10.5)
        pane.setFont(font)
    original_box.setReadOnly(True)
    original_box.setPlaceholderText("Elige un párrafo de la lista")
    translation_box.setPlaceholderText("La traducción: corrígela aquí, a mano")
    # Faltas subrayadas como en «Editar texto…», con destino español
    look = editor.Look(translation_box.document())
    look.set_tags(theme.editor_tags(owner.dark))
    translation_box.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
    translation_box.customContextMenuRequested.connect(lambda pos: spell_menu(pos))
    typing = QTimer(win)  # lo que se escribe se revisa al parar un momento
    typing.setSingleShot(True)
    typing.setInterval(800)
    typing.timeout.connect(lambda: send_words([translation_box.toPlainText()]))
    translation_box.textChanged.connect(typing.start)
    doubt = qtk.label("", "warn")
    doubt.setWordWrap(True)
    prev_btn = qtk.ArrowButton(-1, lambda: step(-1), "Párrafo anterior")
    next_btn = qtk.ArrowButton(1, lambda: step(1), "Párrafo siguiente")
    orig_lbl, trans_lbl = qtk.label("Original", "muted"), qtk.label("Traducción (se corrige aquí)", "muted")
    for lbl in (orig_lbl, trans_lbl):
        f = QFont(lbl.font())
        f.setWeight(QFont.Weight.DemiBold)
        lbl.setFont(f)
    lower.addWidget(orig_lbl, 0, 0)
    lower.addWidget(trans_lbl, 0, 1)
    lower.addWidget(original_box, 1, 0)
    # La corrección que propone la IA revisora, bajo la traducción: en su caja, una larga se lee entera
    fix_box = QPlainTextEdit()
    fix_box.setReadOnly(True)
    fix_box.setFont(translation_box.font())
    fix_box.setMaximumHeight(84)
    fix_box.setToolTip("Corrección que propone la IA: «Aceptar corrección» la pone como traducción")
    fix_box.hide()
    right = QVBoxLayout()
    right.setSpacing(6)
    right.addWidget(translation_box, 1)
    right.addWidget(fix_box)
    lower.addLayout(right, 1, 1)
    # Lo que propone la IA revisora para el párrafo elegido: se acepta o se da por bueno lo que hay
    accept_btn = qtk.button("Aceptar corrección", lambda: settle(True), "accent")
    discard_btn = qtk.button("Descartar", lambda: settle(False))
    discard_btn.setToolTip("La traducción se queda como está y cuenta como revisada")
    accept_all_btn = qtk.button("Aceptar todas", lambda: settle_all())
    accept_all_btn.setToolTip("Pone la corrección de la IA en todos los párrafos «Con fallos» de una vez")
    accept_btn.hide()
    discard_btn.hide()
    accept_all_btn.hide()
    lower.addLayout(qtk.row(prev_btn, next_btn, 1), 2, 0)
    fixes = qtk.row(doubt, accept_btn, accept_all_btn, discard_btn)
    fixes.setStretch(0, 1)
    lower.addLayout(fixes, 2, 1)
    win.recolor = lambda dark: (look.set_tags(theme.editor_tags(dark)), table.viewport().update())
    # Un párrafo pendiente que se parece a uno ya traducido en otro tomo de la serie
    similar_label, similar_btn = qtk.label("", "muted"), qtk.button("Usar esta", lambda: use_similar())
    similar_label.setWordWrap(True)
    similar_row = QWidget()
    similar_row.setLayout(qtk.row(similar_label, similar_btn))
    similar_row.layout().setStretch(0, 1)
    similar_row.hide()
    lower.addWidget(similar_row, 3, 0, 1, 2)
    panes.addWidget(bottom)
    panes.setSizes([470, 200])
    panes.setStretchFactor(0, 3)  # al encoger la ventana (zoom de Windows), la lista conserva más alto
    qtk.lock(panes)  # las listas tienen su tamaño
    progress = QProgressBar()
    progress.setTextVisible(False)
    progress.hide()
    column.addWidget(progress)
    status = qtk.StatusLabel()
    column.addWidget(status)
    run_btn = qtk.button("Traducir", lambda: run(), "primary")  # abajo a la derecha, junto a «Cerrar» (guía)
    again_btn = qtk.button("Retraducir selección", lambda: run(again=True))
    apply_btn = qtk.button("Aplicar al libro", lambda: apply())
    coherence_btn = qtk.button("Coherencia…", lambda: coherence())
    coherence_btn.setToolTip("Nombres y términos del original que la traducción escribe de varias formas")
    review_btn = qtk.button("Revisar con IA", lambda: review())
    review_btn.setToolTip("La IA compara cada traducción con su original y marca las que cambian el sentido, se "
                          "dejan algo o no suenan naturales, con una corrección. Revisa los párrafos elegidos "
                          "(dos o más) o, si no, todo lo traducido que aún no miró.")
    column.addLayout(qtk.row(again_btn, review_btn, coherence_btn, 1, apply_btn, run_btn,
                          qtk.button("Cerrar", lambda: close())))
    # only: claves que se dejan a la vista (las de «Coherencia…»), hasta que se pulsa un filtro
    work = {"thread": None, "stop": None, "queue": None, "shown": None, "again": set(), "engine": "", "count": 0,
            "total": 0, "closing": False, "langs": None, "only": None, "check": 0, "quality": {}}
    warnings = {}  # clave -> avisos de español de su traducción (informe de calidad y ortografía)
    # Proceso de ortografía (arranca con la primera traducción al español), lo que ya dijo y lo que se le pidió
    spell = {"proc": None, "unknown": set(), "checked": set(), "suggestions": {}}
    rows = {}  # fila (índice del bloque) -> (clave, prefijo, texto original)
    index = {}  # clave -> sus filas: un lote no recorre la lista entera (miles de párrafos)
    hints = {"google": "Gratis y sin cuenta, frase a frase: los diálogos salen más literales. Si Google corta por "
                       "exceso de peticiones, la traducción espera y lo vuelve a intentar.",
             "gcloud": "La API oficial de Google: no corta por exceso de peticiones y trae 500.000 caracteres "
                       "gratis al mes; pide una clave de Google Cloud con la facturación activada.",
             "deepl": "Más natural que Google, frase a frase. La clave gratuita (acaba en «:fx») trae 500.000 "
                      "caracteres al mes. No usa el glosario.",
             "openai": "La IA traduce varios capítulos a la vez viendo el capítulo entero, el glosario y la ficha de "
                       "personajes de «Glosario y estilo…», y repasa sola lo dudoso. Se paga por uso con tu clave.",
             "custom": "Modelo en tu equipo (Ollama, LM Studio): gratis y privado, lento sin una buena tarjeta "
                       "gráfica. Escribe la URL de su API y el nombre del modelo."}

    def remember():
        """Guarda en las preferencias lo escrito para el motor elegido; la clave, cifrada."""
        name = work["engine"]
        if name:
            prefs["models"][name] = model.currentText().strip()
            try:
                prefs["keys"][name] = translate.kept_key(prefs["keys"].get(name, ""), api_key.text().strip())
            except OSError:
                prefs["keys"].pop(name, None)  # sin cifrar no se guarda: se vuelve a pedir
            if translate.ENGINES[name].get("custom"):
                prefs["base"] = base.text().strip()
        prefs.update(engine=engine.currentText(), src=src.currentData(), dst=dst.currentData())
        owner.settings["translate"] = prefs
        owner.save_settings()

    def show_engine():
        name = work["engine"] = engine.currentText()
        info = translate.ENGINES[name]
        # la lista buscada era de otro motor
        qtk.fill_choices(model, [], prefs["models"].get(name) or info.get("model", ""))
        api_key.setText(translate.unprotect(prefs["keys"].get(name, "")))
        base.setText(prefs.get("base") or info.get("base", ""))
        api_key.setPlaceholderText("Opcional" if info.get("custom") else "Clave API")
        hint.setText(hints["custom" if info.get("custom") else "openai" if "model" in info else info["kind"]])
        missing = info.get("key") and not api_key.text().strip()
        summary.setText(f"Motor: {name}" + (f" · {model.currentText().strip()}" if "model" in info else "")
                        + (" · falta la clave" if missing else ""))

    def reload():
        """Tras «Opciones»: el motor y la clave de las preferencias, que acaban de cambiar."""
        if shiboken6.isValid(win):
            engine.setCurrentIndex(max(0, engine.findText(str(prefs.get("engine", "")))))
            show_engine()

    def applied():
        """Textos ya puestos en el libro: un párrafo así está «Aplicado», no pendiente."""
        return {" ".join(v["text"].split()) for v in done.values()}

    def reviewed(k):
        """Lo que dijo la IA revisora de la traducción de clave k tal como está ahora, o None: si la traducción
        cambió después, aquello ya no vale."""
        entry = done.get(k) or {}
        found = entry.get("review")
        return found if found and found.get("for") == translate.key(entry["text"]) else None

    def state_of(k, text, texts):
        if k in done:
            if done[k]["hand"]:
                return "A mano"
            found = reviewed(k)
            if found and found.get("problem"):
                return "Con fallos"
            if translate.doubts(text, done[k]["text"], done[k].get("dst", dst.currentData()), owner.tr_glossary):
                return "Dudoso"
            return "Revisado" if found else "De la serie" if done[k].get("memory") else "Traducido"
        return "Aplicado" if " ".join(text.split()) in texts else "Pendiente"

    def fill():
        keep()
        work["shown"] = None
        table.delete(*table.get_children())
        rows.clear()
        index.clear()
        texts, taken = applied(), 0
        for start, end, _ in sections if scope.currentData() is None else [sections[scope.currentData()]]:
            for k, prefix, text in translate.units(owner.book, start, end):
                code = translate.key(text)
                known = memory.get(code)
                # Ya traducido en otro tomo de la serie, a este idioma: no se paga otra vez
                if (known and code not in done and known["dst"] == dst.currentData()
                        and " ".join(text.split()) not in texts):
                    done[code] = {"text": known["text"], "hand": False, "src": known["src"], "dst": known["dst"],
                                  "memory": True, "source": text}
                    taken += 1
                rows[str(k)] = code, prefix, text
                index.setdefault(code, []).append(str(k))
                table.insert("", "end", iid=str(k), values=(("# " if prefix == "# " else "") + text,
                                                             done.get(code, {}).get("text", ""),
                                                             state_of(code, text, texts)))
                mark_langs(str(k))
        if taken:
            save()
        pick()
        count()
        check()
        if taken:
            status.setText(f"{convert.counted(taken, 'párrafo')} ya traducidos en otros tomos de la serie: están "
                           f"en el filtro «De la serie».")

    def langs(k):
        """(origen, destino) con que se tradujo el párrafo de clave k, o None si no tiene traducción."""
        entry = done.get(k)
        return (entry.get("src", "auto"), entry.get("dst", dst.currentData())) if entry else None

    def mark_langs(iid):
        """«EN → ES» bajo el estado; en color de aviso si el destino no es el elegido arriba."""
        pair = langs(rows[iid][0])
        item = table.rows[iid]
        item.setData(2, LANG_ROLE, (f"{lang_code(pair[0])} → {lang_code(pair[1])}", pair[1] != dst.currentData())
                     if pair else None)

    def count():
        todo = [rows[i][2] for i in table.get_children() if table.set(i, "state") == "Pendiente"]
        letters = f"{sum(map(len, todo)):,}".replace(",", ".")
        status.setText(f"{convert.counted(len(todo), 'párrafo pendiente', 'párrafos pendientes')} de {len(rows)} · "
                       f"{letters} caracteres por traducir")
        apply_btn.setEnabled(bool(done) and work["thread"] is None)
        states = collections.Counter(item.text(2) for item in table.rows.values())
        for key, chip in chips.items():
            label = re.sub(r" \(\d+\)$", "", chip.text())
            many = (len(rows) if key == "all" else sum(states[s] for s in DONE_STATES) if key == "done"
                    else sum(1 for i in rows if rows[i][0] in warnings) if key == "warn" else states[key])
            chip.setText(f"{label} ({many})")  # como los del informe: «Todos (12)»
        pairs = collections.Counter(langs(rows[i][0]) for i in rows if rows[i][0] in done)
        chosen = lang_filter.currentData()
        lang_filter.clear()
        lang_filter.addItem("Todos los idiomas", None)
        for (a, b), many in sorted(pairs.items(), key=lambda p: -p[1]):
            # «es>ja» y no la tupla: Qt la devuelve como lista y no se encontraría
            lang_filter.addItem(f"{translate.LANGS.get(a, a)} → {translate.LANGS.get(b, b)} ({many})", f"{a}>{b}")
        lang_filter.setCurrentIndex(max(0, lang_filter.findData(chosen)))
        show_rows()

    def show_rows():
        """Solo las filas del filtro elegido que tienen lo buscado, en el original o en la traducción."""
        want = next(key for key, chip in chips.items() if chip.isChecked())
        query, pair, only = search.text().strip().lower(), lang_filter.currentData(), work["only"]
        for iid, item in table.rows.items():
            state = item.text(2)
            shown = (want == "all" or state == want or (want == "done" and state in DONE_STATES)
                     or (want == "warn" and rows[iid][0] in warnings))
            shown = shown and (only is None or rows[iid][0] in only)
            shown = shown and (pair is None or ">".join(langs(rows[iid][0]) or ()) == pair)
            item.setHidden(not shown or bool(query and query not in item.text(0).lower()
                                              and query not in item.text(1).lower()))

    def step(delta):
        """«Anterior» y «Siguiente»: la fila de al lado que se ve, sin perder lo corregido."""
        current = table.currentItem()
        item = (table.itemBelow if delta > 0 else table.itemAbove)(current) if current else table.topLevelItem(0)
        while item is not None and item.isHidden():
            item = (table.itemBelow if delta > 0 else table.itemAbove)(item)
        if item is not None:
            table.selection_set(item.data(0, qtk.IID))
            table.see(item.data(0, qtk.IID))
            translation_box.setFocus()

    def refresh(keys):
        texts = applied()
        for k in keys:
            for iid in index.get(k, ()):
                table.set(iid, "trans", done.get(k, {}).get("text", ""))
                table.set(iid, "state", state_of(k, rows[iid][2], texts))
                mark_langs(iid)
                if iid == work["shown"]:
                    translation_box.setPlainText(done.get(k, {}).get("text", ""))
        count()

    def save():
        try:
            sidefiles.write_json(path(pdf), {"src": src.currentData(), "dst": dst.currentData(), "done": done})
            remember_series(pdf, series)
        except OSError as e:
            status.setText(f"No se pudo guardar la traducción: {e.strerror or e}")

    def keep():
        """Lo corregido a mano en el párrafo que se estaba viendo."""
        iid = work["shown"]
        if iid not in rows:
            return
        k = rows[iid][0]
        new = " ".join(translation_box.toPlainText().split())
        if new == " ".join(done.get(k, {}).get("text", "").split()):
            return
        if new:
            old = done.get(k, {})
            done[k] = {"text": new, "hand": True, "src": old.get("src", src.currentData()),
                       "dst": old.get("dst", dst.currentData()), "source": rows[iid][2]}
        else:
            done.pop(k, None)
        refresh({k})
        save()
        count()
        check()

    def faulty():
        """Claves de los párrafos con una corrección de la IA pendiente («Con fallos»)."""
        return [k for k in done if (reviewed(k) or {}).get("problem")]

    def settle_one(k, accept):
        entry, found = done[k], reviewed(k)
        if accept:
            entry["text"] = found["fix"]
            entry.pop("memory", None)  # ya no es la del otro tomo
        entry["review"] = {"for": translate.key(entry["text"]), "ok": True}

    def settle(accept):
        """Cierra la revisión de la IA del párrafo elegido: con accept, su corrección pasa a ser la traducción; si
        no, vale la que hay. De las dos formas queda «Revisado»."""
        iid = work["shown"]
        found = reviewed(rows[iid][0]) if iid in rows else None
        if not (found and found.get("problem")):
            return
        settle_one(rows[iid][0], accept)
        refresh({rows[iid][0]})
        save()
        notes()
        check()

    def settle_all():
        """Todas las correcciones de la IA de una vez: en un tomo entero son cientos (Making Magic: 9 de 117
        párrafos, 8 de ellas buenas), una a una no se acaba. Pregunta antes, con cuántas son."""
        keys = faulty()
        if not keys or not messagebox.askyesno(
                "Aceptar correcciones",
                f"¿Poner la corrección de la IA en {convert.counted(len(keys), 'párrafo')} «Con fallos»?\n\n"
                "La IA revisora también se equivoca a veces: si puedes, míralas antes con el filtro «Con fallos». "
                "Quedan como revisados; las que no te convenzan, corrígelas después a mano.",
                parent=win):
            return
        for k in keys:
            settle_one(k, True)
        refresh(set(keys))
        save()
        notes()
        check()

    def pick():
        keep()
        selected = table.selection()
        iid = work["shown"] = selected[0] if selected else None
        original_box.setPlainText(rows[iid][2] if iid else "")
        translation_box.setPlainText(done.get(rows[iid][0], {}).get("text", "") if iid else "")
        translation_box.setEnabled(iid is not None)
        typing.stop()  # el texto puesto ya está revisado: no es algo que se haya escrito
        found = notes()
        if found and found[0].startswith("Dudoso"):
            status.setText(found[0])
        near = (translate.similar(rows[iid][2], sources)
                if iid and sources and table.set(iid, "state") == "Pendiente" else None)
        work["similar"] = memory[sources[near[0]]]["text"] if near else None
        similar_row.setVisible(bool(near))
        if near:
            entry = memory[sources[near[0]]]
            where = f"el tomo {entry['volume']}" if entry["volume"] else "otro tomo"
            similar_label.setText(f"Parecido ({round(100 * near[1])} %) en {where} de la serie: "
                                  f"«{convert._cut(MARKUP.sub('', near[0]))}» → "
                                  f"«{convert._cut(MARKUP.sub('', entry['text']))}»")

    def use_similar():
        """La traducción del párrafo parecido de otro tomo, para corregir lo que cambia: queda «A mano»."""
        if work.get("similar") and work["shown"] in rows:
            translation_box.setPlainText(work["similar"])
            keep()
            similar_row.hide()
            translation_box.setFocus()

    def apply():
        keep()
        book_keys = {translate.key(t) for _, _, t in translate.units(owner.book, 0, len(owner.book.blocks))}
        other = collections.Counter(done[k]["dst"] for k in book_keys
                                    if k in done and done[k].get("dst", dst.currentData()) != dst.currentData())
        if other:
            where = ", ".join(f"{translate.LANGS.get(c, c)}: {n}" for c, n in other.most_common())
            if not messagebox.askyesno(
                    "Traducir", f"{convert.counted(sum(other.values()), 'párrafo está traducido', 'párrafos están traducidos')} "
                                f"a otro idioma que el elegido ({dst.currentText()}): {where}.\n\nPara "
                                f"encontrarlos, elige su idioma en el filtro de la lista, selecciónalos con Ctrl+A "
                                f"y pulsa «Retraducir selección».\n\n¿Aplicar igual?", parent=win):
                return
        changed = owner.apply_translation(done, dst.currentData())
        if changed is None:
            messagebox.showerror("Traducir", "No se pudo guardar la versión «Antes de traducir»: el libro queda "
                                             "como estaba.", parent=win)
            return
        fill()
        status.setText(f"{convert.counted(changed, 'párrafo cambiado', 'párrafos cambiados')} en el libro; el idioma "
                       f"pasa a {dst.currentText()}. Ctrl+Z en la lista lo deshace."
                       if changed else "Nada que cambiar: lo traducido ya está en el libro.")

    (send_words, stop_spell, add_word, spell_menu, check, notes, run, review, merge, merge_review,
     find_models) = bind_jobs(
        win, owner, pdf, work, done, rows, index, prefs, sections, spell, warnings,
        src, dst, engine, model, base, api_key, scope, table, look, translation_box,
        progress, status, doubt, fix_box, accept_btn, discard_btn, accept_all_btn,
        run_btn, again_btn, models_btn, glossary_btn, coherence_btn, review_btn,
        count, faulty, keep, refresh, remember, reviewed, save)
    coherence, edit_glossary = bind_views(
        win, owner, work, done, prefs, src, dst, engine, model, base, api_key,
        scope, chips, lang_filter, search, table, status, fill, keep, refresh, show_rows)

    def close():
        keep()
        remember()
        stop_spell()
        if work["thread"]:  # a mitad de lote: se oculta, lo termina, lo guarda y luego se cierra (poll)
            work["stop"].set()
            work["closing"] = True
            run_btn.setEnabled(False)
            run_btn.setText("Pausando…")
            status.setText("Terminando el lote en curso para guardarlo; luego se para.")
            win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, False)  # cerrar desde fuera solo la oculta
            win.hide()
            return
        win.on_reject = None
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        win.close()

    win.on_reject = close
    table.selected.connect(pick)
    engine.activated.connect(lambda _: (remember(), show_engine()))
    scope.activated.connect(lambda _: fill())
    dst.activated.connect(lambda _: fill())  # con lo de la serie que esté traducido a ese idioma
    show_engine()
    fill()
    win.parts = {"summary": summary, "engine_btn": engine_btn, "reload": reload,
                 "table": table, "run": run, "apply": apply, "translation": translation_box, "engine": engine,
                 "scope": scope, "dst": dst, "src": src, "key": api_key, "status": status, "work": work, "done": done,
                 "glossary": edit_glossary, "close": close, "merge": merge, "merge_review": merge_review, "pdf": pdf, "book": owner.book,
                 "model": model, "models": find_models, "chips": chips, "search": search, "step": step,
                 "doubt": doubt, "progress": progress, "langs": lang_filter, "coherence": coherence,
                 "warnings": warnings, "check": check, "look": look, "spell": spell, "add_word": add_word,
                 "similar": similar_label, "similar_row": similar_row, "use_similar": use_similar,
                 "review": review, "accept": lambda: settle(True), "discard": lambda: settle(False),
                 "accept_btn": accept_btn, "fix": fix_box, "accept_all": settle_all, "accept_all_btn": accept_all_btn}
    win.show()
    return win
