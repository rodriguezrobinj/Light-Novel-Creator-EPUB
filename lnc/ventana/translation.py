"""Ventana «Traducir» y traducciones guardadas junto al libro: oculta el archivo .lnepub.traduccion.json,
la memoria de la serie, el hilo de lotes y el diálogo de revisión lado a lado."""
import collections
import concurrent.futures
import json
import queue
import re
import threading
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QTextCursor, QTextLayout
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QPlainTextEdit, QProgressBar,
                               QPushButton, QSplitter, QStyle, QStyleOptionViewItem, QStyledItemDelegate, QTabWidget,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)
import shiboken6

from lnc.motor import convert
from lnc.editor import editor
from lnc.qt import qtk
from lnc.util import sidefiles
from lnc.qt import theme
from lnc.motor import translate
from lnc.qt.qtk import messagebox


def path(pdf):
    return sidefiles.path(pdf, ".lnepub.traduccion.json")


def read(pdf):
    """Traducciones guardadas de este libro: {"src", "dst", "done": {clave del original: {"text", "hand", "src",
    "dst"}}}. Cada párrafo lleva sus idiomas: se puede haber traducido parte a otro por error. Los guardados antes
    sin ellos toman los del archivo. Además, si los tiene: "source" (el original, para la memoria de la serie),
    "memory" (la traducción viene de otro tomo) y "review" (lo que dijo la IA revisora: {"for": clave de la
    traducción que miró, y "ok" o "problem" y "fix"})."""
    return _read_file(path(pdf))


def _read_file(file_path):
    empty = {"src": "auto", "dst": "es", "done": {}}
    try:
        data = json.loads(Path(file_path).read_text(encoding="utf-8"))
        src, dst = str(data.get("src") or "auto"), str(data.get("dst") or "es")
        done = {}
        for k, v in data["done"].items():
            if isinstance(v, dict) and str(v.get("text") or "").strip():  # el .json se puede editar a mano
                entry = done[str(k)] = {"text": str(v["text"]), "hand": bool(v.get("hand")),
                                        "src": str(v.get("src") or src), "dst": str(v.get("dst") or dst)}
                if v.get("source"):
                    entry["source"] = str(v["source"])
                if v.get("memory"):
                    entry["memory"] = True
                check = v.get("review")
                if isinstance(check, dict) and check.get("for"):
                    entry["review"] = {"for": str(check["for"])} | (
                        {"problem": str(check.get("problem") or ""), "fix": str(check["fix"])}
                        if str(check.get("fix") or "").strip() else {"ok": True})
        return {"src": src, "dst": dst, "done": done}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return empty


def _memory_path():
    return sidefiles.SETTINGS.with_suffix(".memoria.json")  # junto a las preferencias: vale para cualquier carpeta


def memory_index():
    """{serie en minúsculas: [archivos de traducción de sus tomos]}."""
    try:
        store = json.loads(_memory_path().read_text(encoding="utf-8"))
        return store if isinstance(store, dict) else {}
    except (OSError, ValueError):
        return {}


def remember_series(pdf, series):
    """Apunta dónde está la traducción de este tomo con el nombre de su serie: los demás tomos reutilizan lo ya
    traducido aunque estén en otra carpeta. No copia nada: cada tomo sigue con su archivo."""
    series, file_path = series.strip().lower(), str(path(pdf).resolve())
    store = memory_index()
    paths = store.get(series) if isinstance(store.get(series), list) else []
    if not series or file_path in paths:
        return
    store[series] = paths + [file_path]
    try:
        _memory_path().parent.mkdir(parents=True, exist_ok=True)
        sidefiles.write_json(_memory_path(), store)
    except OSError:
        pass  # sin esto solo se reutiliza lo de la misma carpeta


def series_memory(pdf, series):
    """Lo ya traducido en los otros tomos de la serie: {clave del original: {"text", "hand", "src", "dst", "volume"
    y, si se guardó, "source"}}. Tomos apuntados por remember_series y los de la carpeta de este (uno movido
    pierde su ruta); cada uno, solo si su revisión dice que es de la serie. Entre dos tomos gana lo corregido a
    mano y luego el más reciente."""
    series = series.strip().lower()
    if not series:
        return {}
    store, own = memory_index(), path(pdf).resolve()
    listed = [Path(p) for p in store.get(series, []) if isinstance(p, str)] if isinstance(store.get(series), list) else []
    alive = [p for p in listed if p.is_file()]
    if len(alive) != len(listed):  # tomos borrados o movidos: fuera del índice
        store[series] = [str(p) for p in alive]
        try:
            sidefiles.write_json(_memory_path(), store)
        except OSError:
            pass
    found, seen = [], {own}
    for file_path in alive + sorted(own.parent.glob("*.lnepub.traduccion.json")):
        file_path = file_path.resolve()
        if file_path in seen:
            continue
        seen.add(file_path)
        try:
            review = file_path.with_name(file_path.name.removesuffix(".traduccion.json") + ".json")
            state = json.loads(review.read_text(encoding="utf-8"))
            if str(state.get("series", "")).strip().lower() == series:
                found.append((file_path.stat().st_mtime, str(state.get("volume", "")).strip(),
                              _read_file(file_path)["done"]))
        except (OSError, ValueError, AttributeError):
            continue
    memory = {}
    for _, volume, done in sorted(found, key=lambda f: f[0]):
        for k, entry in done.items():
            if k not in memory or entry["hand"] or not memory[k]["hand"]:
                memory[k] = entry | {"volume": volume}
    return memory


def _translate_thread(job, out, stop):
    """Traduce job["groups"] (uno por capítulo: {"items": [(clave, texto)], "context", "chapter"}) por lotes y pone
    en out ("done", {clave: traducción}) tras cada uno, ("error", mensaje) si falla y ("end",) al acabar. Van
    job["workers"] capítulos a la vez, cada uno con su contexto: el libro sale antes y el tono no se mezcla. Es un
    hilo, no un proceso: la red no retiene el GIL (PyMuPDF sí) y así pausar es solo marcar stop.
    Con job["mode"] == "review" no traduce: la IA revisa lo traducido. Los items son (clave, original, traducción) y
    pone ("reviewed", {clave: (traducción que miró, resultado de translate.review)})."""
    kind = translate.ENGINES[job["engine"]]["kind"]

    def check(group):
        items, style = group["items"], job["style"] | {"chapter": group["chapter"]}
        for batch in translate.batches([a + b for _, a, b in items], kind):  # cada párrafo va dos veces
            if stop.is_set():
                return
            part = [items[n] for n in batch]
            result = translate.review(job["engine"], [(a, b) for _, a, b in part], job["src"], job["dst"], job["key"],
                                      job["model"], job["base"], job["glossary"], style)
            out.put(("reviewed", {k: (b, found) for (k, _, b), found in zip(part, result)}))

    def chapter(group):
        if job.get("mode") == "review":
            return check(group)
        texts, context = [t for _, t in group["items"]], list(group["context"])
        style = job["style"] | {"chapter": group["chapter"]}
        for batch in translate.batches(texts, kind):
            if stop.is_set():
                return
            part = [texts[n] for n in batch]
            result = translate.translate(job["engine"], part, job["src"], job["dst"], job["key"], job["model"],
                                         job["base"], job["glossary"], context, style)
            context = (context + list(zip(part, result)))[-translate.CONTEXT:]
            out.put(("done", {group["items"][n][0]: t for n, t in zip(batch, result)}))

    try:
        with concurrent.futures.ThreadPoolExecutor(job["workers"]) as pool:
            try:
                for future in [pool.submit(chapter, group) for group in job["groups"]]:
                    future.result()
            except BaseException:
                stop.set()  # los demás capítulos acaban su lote, que se guarda, y paran
                raise
    except translate.TranslateError as e:
        out.put(("error", str(e)))
    except Exception as e:
        out.put(("error", f"Fallo inesperado al traducir: {e or type(e).__name__}"))
        out.put(("log", traceback.format_exc()))
    out.put(("end",))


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

    def spanish():
        return dst.currentData() == "es"  # la ortografía y los avisos de calidad solo saben de español

    def send_words(texts):
        """Manda al proceso de ortografía las palabras de texts que aún no revisó; lo arranca si hace falta."""
        if not spanish():
            return
        skip = convert.spell_skip(owner.words)
        new = {w for text in texts for w in convert.spell_words(MARKUP.sub(" ", text))
               if convert.spell_candidate(w, skip)} - spell["checked"]
        if not new:
            return
        if not spell["proc"]:
            spell["proc"] = editor.start_spell_process()
            if not spell["proc"]:
                return  # sin ortografía, lo demás sigue
            qtk.after(300, poll_spell)
        try:
            spell["proc"][0].put(("check", sorted(new)))
            spell["checked"] |= new
        except (OSError, ValueError):
            spell["proc"] = None

    def poll_spell():
        if not spell["proc"] or not shiboken6.isValid(win):
            return
        new = set()
        while True:
            try:
                reply = spell["proc"][1].get_nowait()
            except queue.Empty:
                break
            except (OSError, ValueError, EOFError):
                spell["proc"] = None
                return
            if reply[0] == "unknown":
                new |= set(reply[1]) - spell["unknown"]
            elif reply[0] == "suggestions":
                spell["suggestions"][reply[1]] = reply[2]
        if new:
            spell["unknown"] |= new
            warn()
        if spell["proc"][2].is_alive():
            qtk.after(300, poll_spell)
        else:
            spell["proc"] = None

    def stop_spell():
        if spell["proc"]:
            spell["proc"][2].terminate()  # nada que guardar: lo aprendido ya está en self.words
            spell["proc"] = None

    def misspelled():
        """Palabras que el diccionario no conoce y la serie no da por buenas."""
        return spell["unknown"] - convert.spell_skip(owner.words) if spanish() else set()

    def add_word(word):
        """Al diccionario de la serie (el de «Ortografía…»): no se vuelve a marcar en ningún tomo."""
        if word not in owner.words:
            owner.words.append(word)
            owner.save_review()
        warn()

    def spell_menu(pos):
        """Clic derecho en la traducción, en español: sugerencias de la falta de ahí y lo de siempre."""
        cursor = translation_box.cursorForPosition(pos)
        cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        word, menu = cursor.selectedText(), QMenu(translation_box)
        if word and word.lower() in look.unknown:
            suggestions = spell["suggestions"].get(word)
            if suggestions is None and spell["proc"]:
                try:
                    spell["proc"][0].put(("first", word))
                except (OSError, ValueError):
                    spell["proc"] = None
            for suggestion in suggestions or ():
                action = menu.addAction(suggestion, lambda s=suggestion: cursor.insertText(s))
                font = action.font()
                font.setBold(True)
                action.setFont(font)
            if not suggestions:  # llegan en un momento: al volver a pulsar ya están
                menu.addAction("Buscando sugerencias: vuelve a pulsar" if suggestions is None
                               else "Sin sugerencias").setEnabled(False)
            menu.addAction("Añadir al diccionario de la serie", lambda: add_word(word))
            menu.addSeparator()
        menu.addAction("Deshacer", translation_box.undo)
        menu.addSeparator()
        menu.addAction("Cortar", translation_box.cut)
        menu.addAction("Copiar", translation_box.copy)
        menu.addAction("Pegar", translation_box.paste)
        menu.addAction("Seleccionar todo", translation_box.selectAll)
        menu.exec(translation_box.mapToGlobal(pos))

    def warn(found=None):
        """Pone en cada fila sus avisos de español: los del informe de calidad (found, si llega uno nuevo) y las
        palabras que no están en el diccionario. La tarjeta dice cuántos; el detalle, al elegir la fila."""
        if found is not None:
            work["quality"] = found
        unknown = misspelled()
        look.set_unknown(unknown)
        warnings.clear()
        for k in {code for code, _, _ in rows.values() if code in done} if spanish() else ():
            lines = [f"{title}: {problem}" for title, problem in work["quality"].get(k, ())]
            lines += [f"No está en el diccionario: «{w}»" for w in dict.fromkeys(
                convert.spell_words(MARKUP.sub(" ", done[k]["text"]))) if w in unknown]
            if lines:
                warnings[k] = lines
        for iid, item in table.rows.items():
            item.setData(2, WARN_ROLE, len(warnings.get(rows[iid][0], ())) or None)
        count()
        notes()

    def check(later=True):
        """Revisa el español de las traducciones de la lista: ortografía (en su proceso) e informe de calidad (en
        un hilo: con un libro entero tarda un segundo y la ventana se quedaría parada). later=False, ya."""
        work["check"] += 1  # un informe pedido antes ya no vale
        if not spanish():
            warn({})
            return
        pairs = list({code: (code, done[code]["text"]) for code, _, _ in rows.values() if code in done}.values())
        send_words(text for _, text in pairs)
        if not later:
            warn(translate.quality(pairs, owner.glossary))
            return
        job, found, glossary = work["check"], queue.Queue(), list(owner.glossary)

        def report():
            try:
                found.put(translate.quality(pairs, glossary))
            except Exception:
                found.put({})
                sidefiles.log_error(traceback.format_exc())

        def wait():
            if not shiboken6.isValid(win) or job != work["check"]:
                return
            try:
                warn(found.get_nowait())
            except queue.Empty:
                qtk.after(200, wait)

        threading.Thread(target=report, daemon=True).start()
        qtk.after(200, wait)

    def notes():
        """Bajo la traducción elegida, por qué merece otro vistazo: lo dudoso y sus avisos de español."""
        iid = work["shown"]
        lines, state = [], table.set(iid, "state") if iid in rows else ""
        for widget in (accept_btn, discard_btn, fix_box):
            widget.setVisible(state == "Con fallos")
        accept_all_btn.setVisible(state == "Con fallos" and len(faulty()) > 1)
        if state == "Con fallos":
            found = reviewed(rows[iid][0])
            lines.append("Revisión de la IA: " + found["problem"] + " Su corrección está bajo la traducción.")
            fix_box.setPlainText(found["fix"])
        if state == "Dudoso":  # la IA ya lo repasó una vez y sigue así
            lines.append("Dudoso: " + "; ".join(translate.doubts(
                rows[iid][2], done[rows[iid][0]]["text"], dst.currentData(), owner.tr_glossary)) + ".")
        if iid in rows:
            lines += warnings.get(rows[iid][0], ())
        doubt.setText("\n".join("▲ " + line for line in lines))
        return lines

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

    def busy(on):
        run_btn.setText("Pausar" if on else "Traducir")
        run_btn.setEnabled(True)
        progress.setVisible(on)
        progress.setRange(0, max(1, work["total"]))
        progress.setValue(work["count"])
        for widget in (again_btn, src, dst, engine, scope, model, models_btn, base, api_key, glossary_btn,
                       coherence_btn, review_btn):
            widget.setEnabled(not on)
        count()
        if not on:
            check()  # la tanda acabó: sus avisos

    def run(again=False):
        if work["thread"]:  # «Pausar»: el lote en curso termina y se guarda
            work["stop"].set()
            run_btn.setEnabled(False)
            run_btn.setText("Pausando…")
            return
        keep()
        if src.currentData() == dst.currentData():
            messagebox.showinfo("Traducir", "El idioma de origen y el de destino son el mismo.", parent=win)
            return
        picked = {i for i in table.selection() if not table.rows[i].isHidden()}
        ids = [i for i in table.get_children() if (i in picked if again else table.set(i, "state") == "Pendiente")]
        if not ids:
            messagebox.showinfo("Traducir", "Elige en la lista los párrafos que quieres volver a traducir." if again
                                else "No queda nada pendiente de traducir aquí.", parent=win)
            return
        name = engine.currentText()
        info = translate.ENGINES[name]
        if info.get("key") and not api_key.text().strip():
            messagebox.showerror("Traducir", f"Falta la clave de {name}. Ponla en «Motor y claves…».", parent=win)
            owner.open_options("Traducción")
            return
        remember()
        order, wanted = table.get_children(), set(ids)
        place = {iid: n for n, iid in enumerate(order)}
        originals = {k: t for k, _, t in rows.values()}
        ai, cloud = info["kind"] in translate.AI, info["kind"] != "google" and not info.get("custom")
        style = {"variant": prefs.get("variant", ""), "honorifics": prefs.get("honorifics", True),
                 "notes": owner.tr_notes,
                 # Lo corregido a mano enseña a la IA el estilo que se quiere
                 "examples": [(originals[k], v["text"]) for k, v in done.items()
                              if v["hand"] and k in originals and 20 <= len(originals[k]) <= 400][-5:]}
        groups, seen = [], set()
        for start, end, _ in sections if scope.currentData() is None else [sections[scope.currentData()]]:
            members = [i for i in order if start <= int(i) < end]
            mine = [i for i in members if i in wanted]
            # «—¿Eh?» repetido, una vez en todo el libro
            items = list(dict.fromkeys((rows[i][0], rows[i][2]) for i in mine if rows[i][0] not in seen))
            if not items:
                continue
            seen.update(k for k, _ in items)
            before = [rows[i] for i in order[max(0, place[mine[0]] - 60):place[mine[0]]]]
            groups.append({"items": items,
                           "context": [(t, done[k]["text"]) for k, _, t in before if k in done][-translate.CONTEXT:],
                           # Un modelo local suele tener poca memoria de contexto: el capítulo no le cabe
                           "chapter": "\n".join(rows[i][2] for i in members)
                           if ai and cloud and prefs.get("chapter", True) else ""})
        job = {"engine": name, "src": src.currentData(), "dst": dst.currentData(), "key": api_key.text().strip(),
               "model": model.currentText().strip(), "base": base.text().strip() if info.get("custom") else "",
               "glossary": list(owner.tr_glossary), "groups": groups, "style": style,
               # Google gratis corta con peticiones seguidas y un modelo local va de una en una
               "workers": 3 if cloud else 1}
        keys = {k for group in groups for k, _ in group["items"]}
        work.update(stop=threading.Event(), queue=queue.Queue(), count=0, total=len(keys), mode="",
                    again=keys if again else set(), langs=(job["src"], job["dst"]))
        work["thread"] = threading.Thread(target=_translate_thread, args=(job, work["queue"], work["stop"]),
                                          daemon=True)
        work["thread"].start()
        busy(True)
        status.setText(f"Traduciendo con {name}… 0 de {len(keys)} párrafos")
        qtk.after(200, poll)

    def review():
        """La IA compara lo traducido con su original y marca lo que está mal, con una corrección que se acepta o
        se descarta. Revisa las filas elegidas (dos o más) o, si no, lo traducido de la lista que aún no miró;
        nunca lo corregido a mano, que ya lo vio una persona."""
        if work["thread"]:
            return
        keep()
        name = engine.currentText()
        info = translate.ENGINES[name]
        if info["kind"] not in translate.AI:
            messagebox.showinfo("Revisar con IA", "Solo una IA puede revisar la traducción: elige una en «Motor» "
                                                  "(OpenAI, DeepSeek, Gemini, Claude…).", parent=win)
            return
        if info.get("key") and not api_key.text().strip():
            messagebox.showerror("Revisar con IA", f"Falta la clave de {name}. Ponla en «Motor y claves…».", parent=win)
            owner.open_options("Traducción")
            return
        order = table.get_children()
        picked = {i for i in table.selection() if not table.rows[i].isHidden()}
        mine = lambda i: (rows[i][0] in done and not done[rows[i][0]]["hand"]
                          and done[rows[i][0]].get("dst", dst.currentData()) == dst.currentData())
        wanted = {i for i in order if mine(i) and (i in picked if len(picked) > 1 else not reviewed(rows[i][0]))}
        if not wanted:
            messagebox.showinfo("Revisar con IA", "Aquí no queda nada traducido sin revisar. Para revisar otra vez, "
                                                  "elige dos párrafos o más (lo corregido a mano no se revisa).",
                                parent=win)
            return
        remember()
        cloud, groups, seen = not info.get("custom"), [], set()
        for start, end, _ in sections if scope.currentData() is None else [sections[scope.currentData()]]:
            members = [i for i in order if start <= int(i) < end]
            items = list(dict.fromkeys((rows[i][0], rows[i][2], done[rows[i][0]]["text"]) for i in members
                                       if i in wanted and rows[i][0] not in seen))
            if items:
                seen.update(k for k, _, _ in items)
                groups.append({"items": items, "chapter": "\n".join(rows[i][2] for i in members)
                               if cloud and prefs.get("chapter", True) else ""})
        job = {"mode": "review", "engine": name, "src": src.currentData(), "dst": dst.currentData(),
               "key": api_key.text().strip(), "model": model.currentText().strip(),
               "base": base.text().strip() if info.get("custom") else "", "glossary": list(owner.tr_glossary),
               "groups": groups, "style": {"notes": owner.tr_notes}, "workers": 3 if cloud else 1}
        work.update(stop=threading.Event(), queue=queue.Queue(), count=0, total=len(seen), again=set(),
                    mode="review", langs=None)
        work["thread"] = threading.Thread(target=_translate_thread, args=(job, work["queue"], work["stop"]),
                                          daemon=True)
        work["thread"].start()
        busy(True)
        status.setText(f"Revisando con {name}… 0 de {len(seen)} párrafos")
        qtk.after(200, poll)

    def merge_review(found):
        """Pone cada revisión llegada si su traducción sigue siendo la que la IA miró: una corregida a mano o
        traducida otra vez mientras tanto se queda sin revisión."""
        for k, (text, result) in found.items():
            entry = done.get(k)
            if result is not False and entry and not entry["hand"] and entry["text"] == text:
                entry["review"] = {"for": translate.key(text)} | (result or {"ok": True})
        refresh(set(found))
        save()

    def poll():
        if not shiboken6.isValid(win):
            return
        events, arrived, checked = [], {}, {}
        while True:
            try:
                events.append(work["queue"].get_nowait())
            except queue.Empty:
                break
        for event in events:
            if event[0] == "done":
                arrived.update(event[1])
            elif event[0] == "reviewed":
                checked.update(event[1])
        if checked:
            merge_review(checked)
            work["count"] += len(checked)
            progress.setValue(work["count"])
            status.setText(f"Revisando… {work['count']} de {work['total']} párrafos "
                           f"({100 * work['count'] // max(1, work['total'])} %)")
        if arrived:  # todos los lotes llegados, de una vez: con Google llegan muchos y cada guardado escribe todo
            # Cerrada a mitad de lote y abierta otra vez sobre el mismo libro: lo que llega va a la nueva, que es
            # la que guarda (si guardaran las dos, una pisaría lo de la otra)
            twins = [w for w in owner.root.findChildren(qtk.Dialog) if w is not win and shiboken6.isValid(w)
                     and "merge" in getattr(w, "parts", {}) and w.parts["pdf"] == pdf and w.isVisible()]
            merge(arrived, work["again"], store=not twins, langs=work["langs"])
            for twin in twins:
                twin.parts["merge"](arrived, work["again"], langs=work["langs"])
            work["count"] += len(arrived)
            progress.setValue(work["count"])
            status.setText(f"Traduciendo… {work['count']} de {work['total']} párrafos "
                           f"({100 * work['count'] // max(1, work['total'])} %)")
        for event in events:
            if event[0] == "error" and not work["closing"]:  # cerrada: nadie lo leería
                messagebox.showerror("Traducir", event[1], parent=win)
            elif event[0] == "log":
                sidefiles.log_error(event[1])
            elif event[0] == "end":
                work["thread"] = None
                if work["closing"]:  # su lote ya está guardado: ahora sí se cierra
                    win.deleteLater()
                    return
                busy(False)
                if work["mode"] == "review":
                    bad = sum(1 for item in table.rows.values() if item.text(2) == "Con fallos")
                    status.setText(f"Revisión terminada: {convert.counted(bad, 'párrafo')} con fallos."
                                   + (" Están en el filtro «Con fallos», cada uno con su corrección." if bad else ""))
                return
        qtk.after(200, poll)

    def merge(arrived, again=(), store=True, langs=None):
        """Pone las traducciones llegadas, salvo las corregidas a mano mientras tanto (si no se pidieron otra vez)."""
        for k, text in arrived.items():
            if not (done.get(k, {}).get("hand") and k not in again):
                src_code, dst_code = langs or (src.currentData(), dst.currentData())
                done[k] = {"text": text, "hand": False, "src": src_code, "dst": dst_code}
                if k in index:  # el original, para la memoria de la serie
                    done[k]["source"] = rows[index[k][0]][2]
        refresh(set(arrived))
        if store:
            save()
        if work["thread"] is None:
            count()

    def find_models():
        """Pide a la API los modelos de hoy con esta clave, en un hilo: sin conexión tardaría en fallar."""
        name, info = engine.currentText(), translate.ENGINES[engine.currentText()]
        if info.get("key") and not api_key.text().strip():
            messagebox.showerror("Traducir", f"Falta la clave de {name}: sin ella la API no da la lista.", parent=win)
            return
        found, url = queue.Queue(), base.text().strip() if info.get("custom") else ""

        def ask():
            try:
                found.put(translate.models(name, api_key.text().strip(), url))
            except Exception as e:  # TranslateError ya viene en español
                found.put(str(e) or type(e).__name__)

        models_btn.setEnabled(False)
        models_btn.setText("Buscando…")
        threading.Thread(target=ask, daemon=True).start()

        def wait():
            if not shiboken6.isValid(win):
                return
            try:
                result = found.get_nowait()
            except queue.Empty:
                qtk.after(200, wait)
                return
            models_btn.setText("Buscar modelos")
            models_btn.setEnabled(work["thread"] is None)
            if isinstance(result, str) or not result or engine.currentText() != name:
                if engine.currentText() == name:
                    messagebox.showerror("Traducir", result or f"{name} no devolvió ningún modelo.", parent=win)
                return
            qtk.fill_choices(model, result, model.currentText().strip())
            status.setText(f"{name} ofrece {convert.counted(len(result), 'modelo')}: elige uno en «Modelo».")

        qtk.after(200, wait)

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

            def ask():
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

            suggest_btn.setEnabled(False)
            suggest_btn.setText(f"Leyendo el libro… 0 de {len(samples)}")
            threading.Thread(target=ask, daemon=True).start()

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
                 "glossary": edit_glossary, "close": close, "merge": merge, "pdf": pdf, "book": owner.book,
                 "model": model, "models": find_models, "chips": chips, "search": search, "step": step,
                 "doubt": doubt, "progress": progress, "langs": lang_filter, "coherence": coherence,
                 "warnings": warnings, "check": check, "look": look, "spell": spell, "add_word": add_word,
                 "similar": similar_label, "similar_row": similar_row, "use_similar": use_similar,
                 "review": review, "accept": lambda: settle(True), "discard": lambda: settle(False),
                 "accept_btn": accept_btn, "fix": fix_box, "accept_all": settle_all, "accept_all_btn": accept_all_btn}
    win.show()
    return win
