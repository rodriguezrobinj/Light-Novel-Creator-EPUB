"""«Editar texto…»: la ventana del editor como Word (TextEditor) alrededor de la hoja (editor.Sheet), con la
cinta, el panel del original, el EPUB y la hoja web, el deshacer guardado por capítulo y el borrador. No importa
app: lo que necesita del libro y de la ventana lo pide a App (self.app)."""
import collections
import contextlib
import copy
import difflib
import hashlib
import html
import io
import json
import logging
import os
import queue
import re
import tempfile
import time
import traceback
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

import pymupdf
import shiboken6
from PySide6.QtCore import (QEvent, QEventLoop, QMimeData, QPoint, QRectF, QSize, Qt, QTimer)
from PySide6.QtGui import (QAction, QColor, QFont, QFontDatabase, QIcon, QImage, QKeyEvent, QKeySequence, QPainter,
                           QPainterPath, QPalette, QPixmap, QShortcut, QTextCharFormat, QTextCursor)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QInputDialog,
                               QTreeWidget, QTreeWidgetItem, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QHeaderView, QTableWidget, QTableWidgetItem, QPushButton, QScrollArea, QSizePolicy,
                               QSlider, QSpinBox, QSplitter, QStackedWidget, QTabBar, QLayout, QTextBrowser, QTextEdit,
                               QToolButton, QVBoxLayout, QWidget, QWidgetAction)

from lnc.motor import convert
from lnc.editor import editor
from lnc.motor import faithful
from lnc.ventana import illustrations
from lnc.ventana import palette
from lnc.qt import qtk
from lnc.util import sidefiles
from lnc.qt import theme
from lnc.ventana import versions
from lnc.qt.qtk import Dialog, StatusLabel, filedialog, messagebox
from lnc.qt.qtk import attach as _attach, button as _button, label as _label, row as _row
from lnc.ventana.pages import DEVICES, cjk_box as _cjk_box, epub_block_page as _epub_block_page, page_pixmap as _page_pixmap
from lnc.ventana.pages import source_plain as _source_plain
from lnc.ventana.report import issue_key as _issue_key
from lnc.ventana.rows import OFF, ON, plan as _plan, title_text as _title_text
from lnc.util.sidefiles import draft_path as _draft_path, file_size as _file_size, images as _images
from lnc.editor.speech import Speaker
from lnc.qt.theme import MARK_COLORS

LOG = logging.getLogger("app")  # registro.log, como la ventana: «Editor: …» (registro.py)
WEB_POLL_MS = 100  # cada cuánto se mira la hoja web mientras se escribe en ella: lo escrito va a las otras vistas

# Estilo de párrafo de la cinta -> etiqueta en la hoja web
WEB_TAGS = {"Normal": "p", "Capítulo": "h1", "Subtítulo": "h2", "Título 3": "h3", "Título 4": "h4", "Cita": "blockquote"}
# Estilos de párrafo en la cinta del editor de texto (editor.Sheet.set_paragraph_style)
STYLES = ["Normal", "Capítulo", "Subtítulo", "Título 3", "Título 4", "Cita"]

FRONT = "Inicio del libro"                           # lo que va antes del primer capítulo, en el editor
TOC_PAGE = "Contenido"  # en el editor, la página de títulos: cambiar uno renombra su capítulo (sección -1..-1)
CHAPTER_WIDTHS = (300, 180, 170, 140)  # botón de capítulo del editor en cada nivel de la cinta (fit_ribbon)
GLYPH = 24                                           # px del glifo de un botón grande de la cinta, como en Word
SMALL_GLYPH = 16                                     # px del glifo de un botón pequeño de la cinta

# Opciones → Editor: cómo es el editor de cada uno. Los que ya existían (editor_nav, editor_dark) se recuerdan también
# al cambiarlos desde el propio editor
UNDO_SCOPES = ("Por capítulo", "Todo el libro")
EDITOR_SIDES = ("La última usada", "Original", "EPUB", "Hoja web")
EDITOR_DEFAULTS = {"editor_undo": UNDO_SCOPES[0], "editor_side": EDITOR_SIDES[0], "editor_zoom": 100,
                   "editor_changes": False, "editor_nav": False, "editor_dark": False, "editor_spell": True,
                   "editor_resume": True}


PAGE_GAP = 8              # píxeles entre la página y la siguiente en el panel del editor

SUGGEST_AHEAD = 40        # sugerencias de ortografía pedidas por adelantado en cada capítulo

# Los errores de re vienen en inglés: los más comunes, dichos para el usuario
REGEX_ERRORS = (("missing )", "falta cerrar un paréntesis"), ("unbalanced parenthesis", "sobra un «)»"),
                ("unterminated character set", "falta cerrar un «[»"), ("nothing to repeat", "«*», «+» o «?» sin nada "
                 "delante"), ("multiple repeat", "dos repeticiones seguidas"), ("bad escape", "barra invertida no "
                 "válida"), ("bad character range", "rango de letras al revés"), ("unknown extension", "«(?» no válido"),
                ("invalid group reference", "ese grupo «\\N» no existe en la expresión"),
                ("unknown group name", "ese grupo «\\g<…>» no existe en la expresión"),
                ("missing group name", "falta el nombre del grupo en «\\g<…>»"))


def _ask_note(parent, note):
    """Texto del comentario del revisor (note: el de ahora), o None si se cancela."""
    text, ok = QInputDialog.getMultiLineText(parent, "Comentario del revisor",
                                             "Nota sobre este párrafo, para ti o para el traductor (no sale en el "
                                             "EPUB). Vacía, quita el comentario:", note)
    return text if ok else None


WORK_KEYS = ("minutes", "paragraphs", "reviewed")


def _log_work(work, day, **amounts):
    """Suma minutos, párrafos cambiados o capítulos revisados al día day ("AAAA-MM-DD") de work."""
    entry = work.setdefault(day, {})
    for key, n in amounts.items():
        entry[key] = round(entry.get(key, 0) + n, 1)


def _work_summary(work, today):
    """[(rótulo, minutos, párrafos, revisados)] de hoy, de los últimos 7 días y del total del libro."""
    from datetime import date, timedelta
    week = {(date.fromisoformat(today) - timedelta(days=n)).isoformat() for n in range(7)}
    out = []
    for label, days in (("Hoy", {today}), ("Últimos 7 días", week), ("Total del libro", None)):
        picked = [w for day, w in work.items() if days is None or day in days]
        out.append((label, *(sum(w.get(key, 0) for w in picked) for key in WORK_KEYS)))
    return out


def _duration(minutes):
    """«45 min», «1 h 05 min»."""
    minutes = round(minutes)
    return f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 60 else f"{minutes} min"


def websheet_text_file(blocks):
    from lnc.editor import websheet  # aquí: websheet trae editor y Qt
    return websheet.text_file(blocks)


DRAFT_MS = 5000  # el editor escribe su borrador este tiempo después del primer cambio sin guardar

# Rayas de los iconos de alineación: (inicio, largo) de cada una, en fracción del ancho
ALIGN_LINES = {theme.ICONS["left"]: [(0, 1), (0, 0.6), (0, 1), (0, 0.6)],
               theme.ICONS["center"]: [(0, 1), (0.2, 0.6), (0, 1), (0.2, 0.6)],
               theme.ICONS["right"]: [(0, 1), (0.4, 0.6), (0, 1), (0.4, 0.6)],
               theme.ICONS["justify"]: [(0, 1), (0, 1), (0, 1), (0, 1)]}


def _glyph_icon(glyph, color, size=GLYPH):
    """Glifo de theme.ICONS dibujado como icono monocromo de size px, con el color del texto del tema. Se escala
    a la caja: a tamaño de letra, «±» salía diminuto y «▲» enorme al lado."""
    ratio = QApplication.primaryScreen().devicePixelRatio()
    pixmap = QPixmap(round(size * ratio), round(size * ratio))
    pixmap.setDevicePixelRatio(ratio)
    pixmap.fill(Qt.GlobalColor.transparent)
    lines = ALIGN_LINES.get(glyph)
    if lines:  # alineación: cuatro rayas como en Word; los glifos «⇤ ≡ ⇥ ≣» no se parecían entre sí
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        thick, left, width = max(1.5, size / 9), size * 0.12, size * 0.76
        for n, (start, length) in enumerate(lines):
            top = size * 0.2 + n * (size * 0.6 - thick) / 3
            painter.fillRect(QRectF(left + start * width, top, length * width, thick), QColor(color))
        painter.end()
        return QIcon(pixmap)
    path = QPainterPath()
    path.addText(0, 0, QFont("Segoe UI", 40), glyph)
    box = path.boundingRect()
    if box.isEmpty():  # sin fuentes (pruebas sin pantalla): icono vacío
        return QIcon(pixmap)
    scale = min(size * 0.85 / box.width(), size * 0.8 / box.height())
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.translate(size / 2, size / 2)
    painter.scale(scale, scale)
    painter.translate(-box.center())
    painter.fillPath(path, QColor(color))
    painter.end()
    return QIcon(pixmap)


WEB_TAB = 2  # «Hoja web» en el panel derecho del editor, tras «Original» y «EPUB»


PAGE_PIXELS = 40_000_000  # lo más grande que dibuja el panel del editor: ~160 MB en RGBA
EXACT = "exacto"  # cuarto valor de una edición de la revisión: escrita con «<center>» (convert.edit_section exact)
HISTORY_STEPS = 100  # pasos de deshacer (y de rehacer) del editor que se guardan por capítulo
# shortcut: se guardan los últimos 400 capítulos editados del libro; si alguien necesita más, subirlo
HISTORY_KEPT = 400


def _history_lines(text):
    return [line.strip() for line in text.split("\n\n") if line.strip()]


def _history_key(text):
    """Clave del texto de un capítulo en editor_history: sin el número de sus marcas («[Separador 7]»), que cambia
    al añadir o quitar párrafos en otro capítulo, y corta, para guardarla en la revisión. Un «* * *» escrito y una
    [Imagen x.jpg] nueva son, al aceptar, un separador y una ilustración del libro (convert.edit_section): la hoja
    los vuelve a abrir como [Separador N] e [Ilustración N], y su deshacer no se encontraba."""
    def same(line):
        if m := convert.PICTURE.fullmatch(line):
            return "[Separador]" if m[1] == "Separador" else "[Ilustración]"
        return "[Separador]" if convert.SCENE_BREAK.fullmatch(line) else convert.TOKEN.sub(r"[\1]", line)
    plain = "\n\n".join(same(line) for line in _history_lines(text))
    return hashlib.sha1(plain.encode("utf-8")).hexdigest()[:20]


def _history_delta(after, before):
    """before escrito frente a after: [i, j] es after[i:j] tal cual y un texto es una línea suya. Así la revisión
    guarda solo lo cambiado, y lo igual toma las marcas de ahora."""
    a, b = _history_lines(after), _history_lines(before)
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        out += [[i1, i2]] if op == "equal" else b[j1:j2]
    return out


def _history_apply(delta, text):
    lines = _history_lines(text)
    return "\n\n".join(x for part in delta for x in (lines[part[0]:part[1]] if isinstance(part, list) else [part]))


def history_entry(history, text):
    """(versiones del deshacer del capítulo que ahora es text, de la más vieja a la más nueva; posición de text en
    ellas; el texto del principio), o None si no hay. Lo de después de text es lo que se puede rehacer."""
    entry = history.get(_history_key(text))
    try:
        if isinstance(entry, dict):
            versions, at = [_history_apply(d, text) for d in entry["v"]], int(entry["at"])
            return (versions, at, _history_apply(entry["first"], text)) if 0 <= at < len(versions) else None
        if isinstance(entry, list):  # revisión de antes: [el de antes de aceptar, el del principio], uno por aceptar
            first, versions = _history_apply(entry[1], text), [text]
            while isinstance(entry, list) and len(versions) < HISTORY_STEPS:
                older = _history_apply(entry[0], versions[0])
                if older in versions:
                    break
                versions.insert(0, older)
                entry = history.get(_history_key(older))
            return versions, len(versions) - 1, first
    except (TypeError, IndexError, KeyError, ValueError):  # revisión editada a mano
        pass
    return None


def history_add(history, versions, at, first, loaded=None):
    """Al aceptar en el editor: el deshacer del capítulo (versions, de la más vieja a la más nueva), el capítulo como
    queda (versions[at]) y como estaba al principio. loaded: como estaba al abrir, cuya entrada ya no vale."""
    text = versions[at]
    key = _history_key(text)
    if loaded is not None:
        history.pop(_history_key(loaded), None)
    history.pop(key, None)  # al final: es lo más nuevo
    if len(versions) > 1 or _history_lines(first) != _history_lines(text):
        history[key] = {"v": [_history_delta(text, v) for v in versions], "at": at,
                        "first": _history_delta(text, first)}
    for old in list(history)[:-HISTORY_KEPT]:
        del history[old]


def history_firsts(first, versions):
    """{línea de cada versión: su línea en first, None si es un párrafo nuevo desde entonces}, para «Mostrar
    cambios» frente al principio (editor.compared). Los párrafos que cambian a la vez se emparejan en orden."""
    old, out = _history_lines(first), {}
    for version in versions:
        new = _history_lines(version)
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
            for n in range(j2 - j1):
                out.setdefault(new[j1 + n], old[i1 + n] if op != "insert" and n < i2 - i1 else None)
    return out


def undo_versions(doc, dumped, limit=HISTORY_STEPS):
    """([texto de cada paso del deshacer de doc, del más viejo al más nuevo], posición del de ahora): se deshace y
    rehace entero para leerlos y doc queda como estaba. Los pasos que no cambian el texto no cuentan."""
    versions, back = [dumped(doc)], 0
    while back < limit and doc.isUndoAvailable():
        doc.undo()
        back += 1
        versions.insert(0, dumped(doc))
    for _ in range(back):
        doc.redo()
    at, ahead = len(versions) - 1, 0
    while ahead < limit and doc.isRedoAvailable():
        doc.redo()
        ahead += 1
        versions.append(dumped(doc))
    for _ in range(ahead):
        doc.undo()
    out, now = [], at
    for n, version in enumerate(versions):
        if not out or _history_lines(out[-1]) != _history_lines(version):
            out.append(version)
        if n == now:  # contado con su índice de antes de quitar los iguales: restando a la vez, se salía de la lista
            at = len(out) - 1
    return out, at


def _zoom_bar(target, low, high, step, value, on_change, width=140, min_width=None):
    """Control común de zoom «− [deslizador] + N %» para la hoja y el panel derecho del editor."""
    box = QWidget()
    slider = QSlider(Qt.Orientation.Horizontal)
    slider.setMinimumWidth(width if min_width is None else min_width)
    slider.setMaximumWidth(width)
    slider.setRange(low, high)
    slider.setSingleStep(step)
    slider.setPageStep(step)
    slider.setValue(value)
    slider.setToolTip(f"Zoom {target}")
    out_btn = _button("−", lambda: slider.setValue(slider.value() - step))
    in_btn = _button("+", lambda: slider.setValue(slider.value() + step))
    out_btn.setToolTip(f"Reducir zoom {target}")
    in_btn.setToolTip(f"Aumentar zoom {target}")
    label = _label(f"{slider.value()} %", "muted")
    # Del ancho de «300 %»: al pasar de 100 % a 90 % la barra no cambia de ancho ni mueve los botones
    label.setMinimumWidth(label.fontMetrics().horizontalAdvance("300 %") + 4)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    slider.valueChanged.connect(on_change)
    box.setLayout(_row(out_btn, slider, in_btn, label, spacing=theme.SPACE["gap"]))
    box.out_btn, box.slider, box.in_btn, box.label = out_btn, slider, in_btn, label
    return box


class TextEditor:
    """Editor del texto como Word, capítulo a capítulo: la cinta dice en qué capítulo se está y lleva a los
    demás (menú y ◀ ▶); la hoja (editor.Sheet) muestra cursiva, negrita, títulos, enlaces, ilustraciones y
    separadores como quedan; a la derecha la página del PDF del párrafo del cursor, grande, con zoom y
    sincronizada con la hoja. Cada capítulo visitado guarda su texto y su deshacer; al aceptar,
    App.apply_edits guarda lo cambiado de todos con convert.edit_section."""

    def __init__(self, app, item, start, end):
        self.app, self.item = app, item
        LOG.info("Editor: abre la fila %s (bloques %s-%s)", item, start, end)
        self.win = win = Dialog(app.root)
        # Word se abre a pantalla completa. Al crearla: cambiarlo con las vistas de Chromium ya puestas rehacía la
        # ventana de Windows entera (0,19 s de los ~1,5 que tardaba en abrirse)
        win.setWindowFlag(Qt.WindowType.WindowMaximizeButtonHint)
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        # Esc y la X de la ventana preguntan antes de descartar cambios; leyendo en voz alta, Esc solo calla la voz
        # En modo concentración, Esc vuelve a la vista normal antes que nada
        win.on_reject = lambda: (self.stop_reading() if self.reading is not None else self.toggle_focus()
                                 if self.focused else self.cancel())
        self.focused, self.before_focus = False, []
        QShortcut(QKeySequence("F11"), win, self.toggle_focus)  # también con el foco fuera de la hoja
        QShortcut(QKeySequence("Ctrl+Shift+P"), win, self.open_palette)
        self.reading, self.speaker = None, None  # párrafo que se lee en voz alta (QTextBlock) y la voz (Speaker)
        self.colors = theme.colors(app.dark)
        editor.objects.IMAGES = _images()
        editor.formats.LINK_COLOR = self.colors["acc"]  # el azul fijo apenas se leía sobre la hoja oscura (3:1)
        # Un EPUB se ve con su CSS y sus fuentes (las clases de sus párrafos); un PDF, con la hoja de siempre
        origin = app.book.origin
        stamp = (os.path.getmtime(origin), os.path.getsize(origin)) if origin and os.path.exists(origin) else None
        editor.use_css(faithful.book_style(origin, stamp) if stamp else None)
        self.sheet = sheet = editor.Sheet()
        sheet.route_undo = True  # Ctrl+Z y Ctrl+Y por do(): con «Todo el libro», también lo de otros capítulos
        sheet.tags, sheet.unknown = theme.editor_tags(app.dark), set(app.unknown)  # y la última ortografía
        sheet.mark_current = True
        # Una ilustración o un separador dibujado pegados desde otro capítulo llegan con su imagen (Sheet.adopt)
        sheet.foreign = lambda k: (
            (app.book.blocks[k].kind, app.book.blocks[k].image) if self.current and 0 <= k < len(app.book.blocks)
            and not self.current[0] <= k < self.current[1] and app.book.blocks[k].image else None)
        self.pages = {}  # (inicio, fin) -> {"doc", "look", "lines"} de cada sección visitada
        self.renamed = {}  # {bloque: título} renombrado en una hoja: las demás lo toman al abrirse (enter_titles)
        self.stepping = False  # deshacer de todo el libro abriendo otro capítulo: no se le añade nada
        # Avisos del informe por bloque, tomados al abrir: la hoja los marca en los párrafos sin cambiar
        self.issues = {}
        for issue in app.quality_report():
            if issue.block is not None and _issue_key(issue) not in app.ignored:
                self.issues.setdefault(issue.block, []).append(issue)
        self.shown_issue = None
        # Ortografía en vivo: palabras ya enviadas al proceso, las que no están, ignoradas y sugerencias
        self.unknown, self.checked, self.ignored_words, self.suggestions = set(app.unknown), set(), set(), {}
        self.sections = self.outline()
        self.current = None
        column = QVBoxLayout(win)
        column.setContentsMargins(0, 0, 0, 8)
        column.setSpacing(0)
        column.addWidget(self.ribbon())
        column.addWidget(self.find_bar())
        column.addWidget(self.link_bar())
        column.addWidget(self.split_bar())
        column.addWidget(self.issue_bar())
        column.addWidget(self.resume_bar())
        # Hoja centrada sobre el escritorio gris, como la vista de impresión de Word
        desk = QFrame(objectName="desk")
        desk_row = QHBoxLayout(desk)
        desk_row.setContentsMargins(16, 16, 16, 16)  # también abajo: sin él la hoja tocaba el borde
        # En modo concentración, de capítulo en capítulo con dos flechas grandes a los lados, como un lector
        # en los bordes de la pantalla y discretas (gris del texto desactivado, sin marco): no distraen de la hoja
        self.focus_prev = qtk.ArrowButton(-1, lambda: self.step_section(-1), "Capítulo anterior (Ctrl+RePág)",
                                          size=12, subtle=True)
        self.focus_next = qtk.ArrowButton(1, lambda: self.step_section(1), "Capítulo siguiente (Ctrl+AvPág)",
                                          size=12, subtle=True)
        for button in (self.focus_prev, self.focus_next):
            button.setObjectName("edge")
            button.setFixedSize(40, 120)
            button.hide()
        desk_row.addWidget(self.focus_prev, 0, Qt.AlignmentFlag.AlignVCenter)
        desk_row.addStretch(1)
        desk_row.addWidget(sheet, 20)
        # Vista «Código HTML» (Vista → Código): el mismo capítulo como su HTML, en lugar de la hoja
        self.code = editor.CodeEdit(theme.code_colors(app.dark))  # con números de línea y colores de código
        # lo quitado entero en el código: las ilustraciones con su imagen, la de la hoja. Con la hoja, no con self: el
        # editor y su código se tenían el uno al otro (un ciclo que solo libera el recolector, a destiempo)
        self.code.look.images = lambda n, sheet=self.sheet: editor.object_image(sheet.document(), n)
        # su línea es un párrafo: la hoja (oculta) va a él, y con ella el original, el EPUB y la hoja web
        self.code.cursorPositionChanged.connect(lambda: self.code.isVisible()
                                                and self.later("code", 150, self.code_moved))
        self.code.textChanged.connect(lambda: self.code.isVisible() and self.code.hasFocus()
                                      and self.later("codelive", 30, self.apply_code_live))
        self.code.textChanged.connect(lambda: self.code.isVisible()
                                      and self.later("codeval", 180, self.validate_code))
        self.applying_code = False  # la hoja cambia por el código: el código no se vuelve a escribir
        self.shells = {}  # (inicio, fin) -> cabecera editada en «Código HTML» sin guardar aún
        self.code_shell, self.code_frame = None, ([], [])  # la cabecera que enseña el código y sus líneas
        self.code.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.code.hide()
        desk_row.addWidget(self.code, 20)
        # Pestaña «Hoja web» del panel derecho: el capítulo en Chromium, editable, con el aspecto del libro. web_on: el
        # cursor está en ella (la cinta y lo escrito van a ella); si no, enseña lo de la hoja de la izquierda
        self.web, self.web_on, self.web_state = None, False, {}
        self.leaving = None  # [acciones de la cinta] pulsadas tras un clic en la hoja, antes de que llegue lo de la web
        # ¿cambios sin volcar en la hoja web?, qué hacer al cargarla, y el párrafo de su cursor (su sitio en la de Qt)
        self.web_dirty, self.web_then, self.web_home = False, None, None
        self.web_busy, self.web_queue = False, []  # on_sheet en curso y lo pulsado mientras tanto
        # Lo que la web volcó al cargar (sin tocar), su capítulo y la versión de la hoja que enseña
        self.web_base, self.web_section, self.web_rev = None, None, None
        self.web_lines, self.web_objects, self.web_page = None, {}, ""  # lo que enseña la hoja web (sync_web_live)
        self.epub_lines, self.epub_drawn = None, None  # la pestaña EPUB: lo que tiene puesto; lo que se dibujó
        self.epub_stale = False  # algo que patch_epub no pudo poner: draw_web lo rehará
        from lnc.editor import webview
        if webview.available():
            self.web = webview.WebSheet()
            # Vista → Vistas en oscuro, el ajuste de la ventana o el tema oscuro: la hoja web es una hoja
            self.web.dark = bool(app.dark_var.get() or app.settings.get("editor_dark", False)) or app.dark
            self.web.hide()
            self.web_poll = QTimer(win)  # la cinta sigue al cursor de la hoja web (negrita, estilo, alineación)
            self.web_poll.timeout.connect(self.poll_web)
            self.web_issues = {}  # id -> Issue de los avisos pintados en la hoja web
            self.web.ready.connect(self.web_ready)
            self.web.menu_at.connect(self.web_menu)
            self.web.died.connect(self.web_died)
            for key, action in (("F7", lambda: self.next_change()), ("F8", lambda: self.next_issue()),
                                ("Ctrl+Shift+P", lambda: self.open_palette()),
                                ("Ctrl+F", lambda: self.show_find_bar(False)),
                                ("Ctrl+H", lambda: self.show_find_bar(True)), ("F9", lambda: self.toggle_nav()),
                                # Chromium se quedaba con Esc: el editor no se cerraba (en la hoja pregunta y cierra)
                                ("Escape", lambda: self.win.reject()),
                                # los de la hoja (Sheet.keyPressEvent) que Chromium no tiene
                                ("Ctrl+T", lambda: self.do("toggle_heading")), ("Ctrl+J", lambda: self.do("join_next")),
                                ("Ctrl+D", lambda: self.do("toggle_right")),
                                ("Ctrl+E", lambda: self.do("toggle_center")),
                                ("Shift+F3", lambda: self.do("change_case")),
                                ("Ctrl+Alt+K", lambda: self.show_link_bar()),
                                ("Ctrl+Return", lambda: self.toggle_reviewed()),
                                ("Ctrl+Alt+-", lambda: self.do("insert_symbol", "—")),
                                ("Ctrl+Alt+.", lambda: self.do("insert_symbol", "…")),
                                ("Ctrl+Alt+Q", lambda: self.do("wrap", "«", "»")),
                                ("Ctrl+Shift+=", lambda: self.do("toggle_sup")),
                                ("Ctrl+=", lambda: self.do("toggle_sub")),
                                ("Ctrl+Shift+>", lambda: self.do("grow_font", 1)),
                                ("Ctrl+Shift+<", lambda: self.do("grow_font", -1))):
                QShortcut(QKeySequence(key), self.web, action, context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        desk_row.addStretch(1)
        desk_row.addWidget(self.focus_next, 0, Qt.AlignmentFlag.AlignVCenter)
        # El borde de la hoja se arrastra para estrecharla o ensancharla, hasta el ancho de la página (set_text_zoom)
        self.page_share, self.dragging = 1.0, None  # parte del ancho máximo que ocupa la hoja
        self.desk = desk
        desk.setMouseTracking(True)
        # La barra de scroll de la hoja heredaba del escritorio la flecha de ensanchar al pasar del borde a ella
        sheet.verticalScrollBar().setCursor(Qt.CursorShape.ArrowCursor)
        qtk.watch(desk, self.on_desk_event)
        # Página del PDF a la derecha: se ajusta al ancho del panel y se amplía con el zoom
        self.canvas = qtk.Preview()
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.canvas)
        self.scroll.setAlignment(Qt.AlignmentFlag.AlignCenter)  # más pequeña que el panel: en el medio
        # Solo lectura: un clic lleva la hoja al párrafo; Ctrl+C y el clic derecho copian su texto o una imagen
        self.canvas.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        qtk.watch(self.canvas, self.on_canvas_event)
        # Título que en el PDF es un dibujo: un botón junto a ◀ ▶ del panel, que no tapa la página (ni sale en
        # pantalla completa, sin panel); al pulsarlo, lo explica
        self.source_note = _button("Título en imagen", lambda: self.note.setText(
            "El EPUB usa este dibujo con el texto del título"),
            "warn")
        self.source_note.setToolTip("En el PDF este título es una imagen: compruébalo con el original")
        self.source_note.hide()
        self.page_label = _label("", "muted")
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Del ancho del texto más largo: al pasar de una ilustración a una página, los botones no se movían de sitio
        self.page_label.setMinimumWidth(max(self.page_label.fontMetrics().horizontalAdvance(text) for text in
                                            ("Página 8888 de 8888", "Ilustración · pág. 8888")) + 8)
        side = self.side = QWidget()
        side_column = QVBoxLayout(side)
        side_column.setContentsMargins(8, 8, 8, 8)  # con 0 abajo, « ‹ Página n de m › » y − + tocaban la barra de estado
        # «Original»: la página de la que sale el párrafo; «EPUB»: el capítulo como saldrá, con lo que se va escribiendo
        self.side_tabs = QTabBar()
        self.side_tabs.addTab("Original")
        self.side_web = None
        from lnc.editor import webview
        if webview.available():
            self.side_tabs.addTab("EPUB")
            self.side_web = webview.EpubView()
        self.side_tabs.setDrawBase(False)
        self.side_tabs.currentChanged.connect(self.show_side)
        self.web_path = os.path.join(tempfile.gettempdir(), f"lnepub-vista-editor-{os.getpid()}.epub")
        side_column.addWidget(self.side_tabs, 0, Qt.AlignmentFlag.AlignLeft)
        side_column.addWidget(self.scroll, 1)
        self.epub_box = self.web_box = None
        if self.side_web is not None:
            self.epub_box = QWidget()
            row = QHBoxLayout(self.epub_box)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(0)
            row.addWidget(self.side_web, 1)  # del ancho del panel, como la hoja web
            row.addWidget(self.side_web.bar)
            self.epub_box.hide()
            side_column.addWidget(self.epub_box, 1)
            self.side_web.moved.connect(lambda: self.web_shown() and self.show_web_page(self.side_web))
            self.side_web.page().clicked.connect(self.epub_clicked)
            self.side_web.page().picked.connect(self.epub_picked)
            self.side_web.page().lined.connect(self.epub_line)
            # al borrarse la página Chromium aún contesta (como en WebSheet._ready): cerrado, nada que marcar
            self.side_web.paged.connect(lambda _: self.closed or (self.mark_epub(), self.tag_epub()))
        if self.web is not None:
            self.side_tabs.addTab("Hoja web")
            self.web_box = QWidget()
            row = QHBoxLayout(self.web_box)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(0)
            row.addWidget(self.web, 1)
            row.addWidget(self.web.bar)
            self.web.show()
            self.web_box.hide()
            side_column.addWidget(self.web_box, 1)
            self.web.moved.connect(lambda: self.web_tab() and self.show_web_page(self.web))
        self.shown, self.box, self.page, self.pdf_zoom = None, None, 0, 1.0
        self.epub_zoom, self.web_zoom = 100, 100  # zoom del panel, cada pestaña el suyo
        # Fuera, de capítulo en capítulo (hojear página a página era lento para cruzar el libro); dentro, de página
        # ◀◀ y no los de saltar pista: Windows los dibuja como emoji azules
        prev_btn = qtk.ArrowButton(-1, lambda: self.step_section(-1), "Capítulo anterior", double=True)
        next_btn = qtk.ArrowButton(1, lambda: self.step_section(1), "Capítulo siguiente", double=True)
        self.prev_page = qtk.ArrowButton(-1, lambda: self.step_page(-1), "Página anterior")
        self.next_page = qtk.ArrowButton(1, lambda: self.step_page(1), "Página siguiente")
        self.side_zoom_bar = _zoom_bar("del panel", 50, 300, 25, round(self.pdf_zoom * 100), self.set_side_zoom,
                                       width=100, min_width=56)
        self.side_zoom, self.zoom_label = self.side_zoom_bar.slider, self.side_zoom_bar.label
        side_column.addLayout(_row(prev_btn, self.prev_page, self.page_label, self.next_page, next_btn,
                                   self.source_note, 1, self.side_zoom_bar))
        # Sobre la hoja, como «Original | EPUB» del panel: una sola vista a la vez, la hoja o su código HTML
        self.view_tabs = QTabBar()
        self.view_tabs.addTab("Hoja")
        self.view_tabs.addTab("Código HTML")
        self.view_tabs.setDrawBase(False)
        self.view_tabs.currentChanged.connect(self.show_view)
        left = QWidget()
        left_column = QVBoxLayout(left)
        left_column.setContentsMargins(0, 8, 0, 0)
        left_column.setSpacing(0)
        left_column.addWidget(self.view_tabs, 0, Qt.AlignmentFlag.AlignLeft)
        left_column.addWidget(desk, 1)
        # Barra de validación en vivo y formateo bajo «Código HTML» (oculta cuando se ve la hoja)
        self.code_bar = QFrame(objectName="bar")
        self.code_errors = []
        self.code_status = _button(f"{theme.ICONS['ok']} XHTML válido", self.goto_code_error, "ok")
        self.code_status.setFlat(True)
        self.code_status.setToolTip("Estado del código HTML (pulsa para ir al primer error)")
        self.code_format_btn = _button("Formatear", self.format_code)
        self.code_format_btn.setToolTip("Normaliza comillas y sangría del HTML sin cambiar el texto")
        self.code_bar.setLayout(_row(self.code_status, 1, self.code_format_btn,
                                     margins=(theme.SPACE["pad"], theme.SPACE["tight"],
                                              theme.SPACE["pad"], theme.SPACE["tight"])))
        self.code_bar.hide()
        left_column.addWidget(self.code_bar)
        self.split = QSplitter()
        self.split.addWidget(self.nav_panel())
        self.split.addWidget(self.files_panel())
        self.split.addWidget(left)
        self.split.addWidget(side)
        self.split.setStretchFactor(2, 1)
        self.split.setStretchFactor(3, 1)
        # Con navegación, archivos y panel derecho la hoja quedaba en 120 px: un párrafo largo partido letra a letra
        # tardaba 0,16 s por tecla al maquetarse (caos del editor, semilla 23)
        left.setMinimumWidth(360)
        self.split.setCollapsible(2, False)
        self.split.splitterMoved.connect(lambda *_: self.later("panel", 80, self.redraw))
        column.addWidget(self.split, 1)
        # Barra de estado como Word: dónde estás y el zoom del texto
        # Recortadas y con el sitio que sobra: un aviso que aparece o se va no mueve lo de la derecha
        self.status = StatusLabel(objectName="muted")
        self.note = StatusLabel(objectName="muted")  # resultado de la última herramienta («Tipografía corregida…»)
        for label in (self.status, self.note):
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.text_zoom_bar = _zoom_bar("de la hoja", 50, 200, 10, self.option("editor_zoom"), self.set_text_zoom)
        self.text_zoom, self.text_zoom_label = self.text_zoom_bar.slider, self.text_zoom_bar.label
        status_bar = self.status_bar = QFrame(objectName="bottomBar")
        status_row = self.status_row = _row(self.status, self.note, _label("Hoja:", "muted"),
                          self.text_zoom_bar,
                          # En pantalla completa, Aceptar y Cancelar vuelven al editor: no lo cierran
                          _button("Aceptar", lambda: self.toggle_focus() if self.focused else self.save(), "primary"),
                          _button("Cancelar", lambda: self.toggle_focus() if self.focused else self.cancel()),
                          margins=(12, 6, 12, 6))
        # lo más largo que suele decir: con un EPUB, «del original» no cabía en 260 px
        self.status.setMinimumWidth(self.status.fontMetrics().horizontalAdvance(
            "Página 13 del original · 573 párrafos · 9.551 palabras") + 8)
        status_row.setStretchFactor(self.status, 1)
        status_row.setStretchFactor(self.note, 1)
        status_bar.setLayout(status_row)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(status_bar)
        self.more, self.below = None, None  # trozo del párrafo en la página siguiente y dónde va esa página
        self.drawn = None  # source_key() del dibujo actual del panel
        self.page_cache, self.file_starts = {}, None  # source_page: página de cada bloque de un EPUB
        self.pending, self.closed = {}, False  # trabajo diferido: nombre -> temporizador
        self.set_text_zoom(self.text_zoom.value())
        # «Todo el libro» (Opciones → Editor): [(inicio, fin)] del capítulo de cada paso de deshacer y de rehacer, en
        # orden; cada capítulo sigue con su deshacer de Qt (book_step)
        self.book_undo, self.book_redo, self._batch_undo = [], [], None
        if self.option("editor_changes"):
            self.show_changes_action.setChecked(True)
        self.open_section(start, end, int(item))
        self.recover_draft()
        if self.option("editor_resume"):
            self.offer_resume()
        # Pestaña del panel: la elegida en Opciones o la última usada (la hoja web se recuerda); se escribe en la hoja
        # hasta que se pulsa en la web
        side = self.option("editor_side")
        if side == "EPUB" and self.side_web is not None:
            self.side_tabs.setCurrentIndex(1)
        elif self.web is not None and (side == "Hoja web" or side == EDITOR_SIDES[0]
                                       and app.settings.get("editor_web", False)):
            self.side_tabs.setCurrentIndex(WEB_TAB)
        self.forwarding, self.side_keys = False, qtk._Filter(self.win, self.side_key)
        QApplication.instance().installEventFilter(self.side_keys)
        if self.web is not None:
            QApplication.instance().focusChanged.connect(self.on_focus)
            sheet.textChanged.connect(lambda: not self.web_on and self.web_tab()
                                      and self.later("webview", 40, self.sync_web_live))
        self.opened, self.saved_paragraphs = time.monotonic(), 0  # para «Tu trabajo» de «Cifras»
        sheet.textChanged.connect(lambda: self.later("status", 300, self.update_status))
        # Sin reiniciar la cuenta en cada aviso (la ortografía repinta y avisa sin parar): como mucho 5 s de trabajo perdido
        sheet.textChanged.connect(lambda: "draft" in self.pending or self.later("draft", DRAFT_MS, self.write_draft))
        sheet.cursorPositionChanged.connect(lambda: self.later("source", 150, self.draw_source))
        sheet.cursorPositionChanged.connect(lambda: self.later("follow", 200, self.follow_cursor))
        sheet.textChanged.connect(lambda: self.code.isVisible() and not self.applying_code
                                  and self.later("coderefresh", 100, self.refresh_code))
        sheet.cursorPositionChanged.connect(self.update_tools)
        # Un clic o una tecla en la hoja mientras se lee: la voz se calla, como al pulsar Parar
        sheet.cursorPositionChanged.connect(lambda: self.reading is not None and not self.web_on
                                            and self.sheet.textCursor().position() != self.reading.position()
                                            and self.stop_reading())
        sheet.currentCharFormatChanged.connect(lambda _: self.update_tools())
        sheet.undoAvailable.connect(lambda _: self.sync_undo())
        sheet.redoAvailable.connect(lambda _: self.sync_undo())
        self.code.undoAvailable.connect(lambda _: self.sync_undo())
        self.code.redoAvailable.connect(lambda _: self.sync_undo())
        sheet.textChanged.connect(lambda: self.later("extra", 250, self.refresh_marks))
        sheet.textChanged.connect(lambda: self.later("spell", 1000, self.check_new_words))
        # La pestaña EPUB: lo escrito, al momento en su párrafo (patch_epub); rehecha entera, al parar de escribir
        sheet.textChanged.connect(lambda: self.web_shown() and not self.web_on and self.later("epublive", 30, self.patch_epub))
        sheet.textChanged.connect(lambda: self.web_shown() and self.later("web", 1200, self.draw_web))
        sheet.command.connect(self.on_command)
        sheet.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        sheet.customContextMenuRequested.connect(self.context_menu)
        # el diccionario es de español; en Opciones → Editor se puede no subrayar
        self.spell = app.spell_process() if app.spanish() and self.option("editor_spell") else None
        if self.spell:  # todo el libro de una vez; luego, lo que se escriba
            self.send_words(words=app.spell_candidates())
            qtk.after(300, self.poll_spelling)
        qtk.watch(self.scroll.viewport(), self.on_panel_event)
        qtk.watch(win, lambda event: event.type() == QEvent.Type.Resize and self.later("ribbon", 60, self.fit_ribbon)
                     and False)
        win.finished.connect(lambda _: self.on_destroy())
        app.text_editor = self
        win.setModal(True)  # con la lista activa se podía abrir otro PDF u otro editor y aceptar sobre otros bloques
        self.fit_ribbon()  # antes de mostrarla: con la cinta ancha, maximizada quedaba más ancha que la pantalla
        # Maximizada al crearla, Windows la dejaba del tamaño de su contenido: se maximiza ya mostrada, y hasta
        # entonces ocupa la pantalla (a su tamaño se veía una ventana pequeña un instante, como si se abriera otra).
        # Transparente no: Chromium no volvía a dibujarla
        win.setGeometry(win.screen().availableGeometry())
        win.show()
        qtk.after(0, self.maximize)
        self.update_tools()
        self.draw_source()
        sheet.setFocus()

    def ribbon(self):
        """Cinta como la de Word: pestañas Inicio, Insertar, Revisar y Vista con sus grupos separados por una
        línea, botones grandes para lo principal y, a la derecha de las pestañas, siempre a la vista, en qué
        capítulo se está y a cuál ir. Repartida en pestañas cabe en 1366 px con el nombre de cada botón."""
        bar = self.ribbon_bar = QFrame(objectName="ribbon")
        column = QVBoxLayout(bar)
        column.setContentsMargins(10, 2, 10, 4)
        column.setSpacing(2)
        tabs, pages = self.ribbon_tabs, self.ribbon_pages = QTabBar(), QStackedWidget()
        tabs.setDrawBase(False)
        tabs.setFocusPolicy(Qt.FocusPolicy.NoFocus)  # la hoja se queda con el foco al cambiar de pestaña
        tabs.currentChanged.connect(pages.setCurrentIndex)
        # Como Word: doble clic en una pestaña oculta la cinta (o la fija otra vez); oculta, un clic la muestra
        # encima de la hoja hasta un clic fuera o hasta usar uno de sus botones
        self.ribbon_pinned, self.pinned_at = True, 0.0
        self.ribbon_float = QFrame(self.win, objectName="ribbon")
        float_column = QVBoxLayout(self.ribbon_float)
        float_column.setContentsMargins(10, 2, 10, 4)
        self.ribbon_float.hide()
        tabs.tabBarDoubleClicked.connect(lambda _: self.pin_ribbon(not self.ribbon_pinned))
        tabs.tabBarClicked.connect(lambda _: self.ribbon_pinned or qtk.after(0, self.float_ribbon))
        # Solo mientras flota (float_ribbon): puesto siempre, miraba cada evento de la app, también los miles de
        # crear el editor
        self.ribbon_watch = qtk._Filter(self.win, self.outside_ribbon)
        # Botones que se quedan en su icono si la cinta no cabe (compact_to): (botón, texto, texto corto o None
        # si se queda en su glifo, nivel)
        self.compact, self.ribbon_level, self.ribbon_rows = [], 0, []
        self.glyphs = []  # (botón, glifo, tamaño): se vuelven a pintar al cambiar de tema (recolor)
        ink = self.colors["ink"]

        def big(button, icon):
            """Botón grande de Word: glifo arriba y nombre debajo."""
            self.glyphs.append((button, theme.ICONS[icon], GLYPH))
            button.setIcon(_glyph_icon(theme.ICONS[icon], self.glyph_color(theme.ICONS[icon])))
            button.setIconSize(QSize(GLYPH, GLYPH))
            button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextUnderIcon)

        def tool(text, tip, action, checkable=False, font=None, short=None, level=1, icon=None, glyph=None):
            """Botón de la cinta: icon (clave de theme.ICONS) lo hace grande; glyph pone el glifo pequeño al lado
            del texto, dibujado como icono: como letra, «≡» o «⇥» apenas se veían."""
            button = QToolButton(objectName="tool")
            button.setText(text)
            button.setToolTip(tip)
            if short or (glyph and text):
                self.compact.append((button, text, short, level))
            if icon:
                big(button, icon)
            if glyph:
                self.glyphs.append((button, theme.ICONS[glyph], SMALL_GLYPH))
                button.setIcon(_glyph_icon(theme.ICONS[glyph], self.glyph_color(theme.ICONS[glyph]), SMALL_GLYPH))
                button.setIconSize(QSize(SMALL_GLYPH, SMALL_GLYPH))
                button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon if text
                                          else Qt.ToolButtonStyle.ToolButtonIconOnly)
            button.setCheckable(checkable)
            if font:
                button.setFont(font)
            button.clicked.connect(lambda: (self.drop_ribbon(), action(), self.focus_page(), self.update_tools()))
            return button

        def menu_tool(text, tip, items, icon=None):
            """Botón con menú («Símbolos»): items [(texto, acción)] y None para una línea separadora.
            Lleva el chevron vectorial del tema en lugar del triángulo «▾» de texto."""
            button = QToolButton(objectName="tool")
            button.setText(text.removesuffix(" ▾"))
            button.setToolTip(tip)
            button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            button.setProperty("drop", "big" if icon else "inline")
            if icon:
                big(button, icon)
            menu = QMenu(button)
            for item in items:
                if item is None:
                    menu.addSeparator()
                else:
                    menu.addAction(item[0], lambda fn=item[1]: (self.drop_ribbon(), fn(), self.focus_page(),
                                                                self.update_tools()))
            button.setMenu(menu)
            _attach(button, menu)
            return button, menu

        def page(name):
            widget = QWidget()
            row = QHBoxLayout(widget)
            row.setContentsMargins(0, 2, 0, 0)
            row.setSpacing(10)
            self.ribbon_rows.append(row)
            pages.addWidget(widget)
            tabs.addTab(name)

        def group(caption, *rows):
            """Grupo de la pestaña: botones pequeños en dos filas, como Office, o una fila de botones grandes;
            el nombre abajo y una línea que lo separa del anterior."""
            row = self.ribbon_rows[-1]
            if row.count():
                line = QFrame(objectName="sep")
                line.setFixedWidth(1)
                row.addWidget(line)
            box = QVBoxLayout()
            box.setSpacing(2)
            box.addStretch(1)
            for widgets in rows:  # centradas en el grupo, como en Word: alineadas a la izquierda parecía desordenado
                line_box = QHBoxLayout()
                line_box.setContentsMargins(0, 0, 0, 0)
                line_box.setSpacing(2)
                line_box.addStretch(1)
                has_big = any(isinstance(w, QToolButton) and w.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextUnderIcon
                              for w in widgets)
                for w in widgets:
                    if isinstance(w, QWidget):
                        line_box.addWidget(w, 0, Qt.AlignmentFlag.AlignTop if has_big else Qt.AlignmentFlag(0))
                    else:
                        line_box.addLayout(w)
                line_box.addStretch(1)
                box.addLayout(line_box)
            box.addStretch(1)
            label = _label(caption, "muted")
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            box.addWidget(label)
            row.addLayout(box)
            return label

        sheet = self.sheet
        bold_font, italic_font = QFont("Segoe UI", 11, QFont.Weight.Bold), QFont("Segoe UI", 11)
        italic_font.setItalic(True)
        underline_font, strike_font = QFont("Segoe UI", 11), QFont("Segoe UI", 10)
        underline_font.setUnderline(True)
        strike_font.setStrikeOut(True)

        page("Inicio")
        self.undo_btn = tool("Deshacer", "Deshacer (Ctrl+Z)", lambda: self.do("undo"), glyph="undo")
        self.redo_btn = tool("Rehacer", "Rehacer (Ctrl+Y)", lambda: self.do("redo"), glyph="redo")
        self.undo_btn.setEnabled(False)
        self.redo_btn.setEnabled(False)
        for button in (self.undo_btn, self.redo_btn):
            button.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Fixed)
        undo_col = QVBoxLayout()
        undo_col.setContentsMargins(0, 0, 0, 0)
        undo_col.setSpacing(2)
        undo_col.addStretch(1)
        undo_col.addWidget(self.undo_btn)
        undo_col.addWidget(self.redo_btn)
        undo_col.addStretch(1)
        self.find_btn = tool("Buscar", "Buscar y reemplazar en todos los capítulos (Ctrl+F, Ctrl+H)",
                             lambda: self.show_find_bar(False), icon="search")
        # Un único grupo «Edición» reúne Deshacer/Rehacer y Buscar sin repetir el nombre del botón Deshacer
        self.edit_group = group("Edición", [undo_col, self.find_btn])
        self.bold_btn = tool("N", "Negrita (Ctrl+N)", lambda: self.do("toggle_bold"), True, bold_font)
        self.italic_btn = tool("K", "Cursiva (Ctrl+K)", lambda: self.do("toggle_italic"), True, italic_font)
        self.case_btn = tool("Aa Mayúsculas", "Mayúsculas y minúsculas (Mayús+F3)", lambda: self.do("change_case"), short="Aa",
                             level=2)
        self.sup_btn = tool("x²", "Superíndice: 1.ᵉʳ, m² (Ctrl+Mayús+=)", lambda: self.do("toggle_sup"), True)
        self.caps_btn = tool("Vᴇʀs", "Versalitas: rangos, habilidades, sonidos en letra pequeña", lambda: self.do("toggle_small_caps"),
                             True)
        self.underline_btn = tool("S", "Subrayado (Ctrl+S)", lambda: self.do("toggle_underline"), True, underline_font)
        self.strike_btn = tool("abc", "Tachado", lambda: self.do("toggle_strike"), True, strike_font)
        self.sub_btn = tool("x₂", "Subíndice: H₂O (Ctrl+=)", lambda: self.do("toggle_sub"), True)
        # Misma rejilla para las dos filas de «Fuente»: la fila 2 arranca bajo «N» y con el mismo hueco entre botones
        font_grid = QGridLayout()
        font_grid.setContentsMargins(0, 0, 0, 0)
        font_grid.setHorizontalSpacing(2)
        font_grid.setVerticalSpacing(2)
        for col, button in enumerate((self.bold_btn, self.italic_btn, self.underline_btn,
                                      self.strike_btn, self.sup_btn, self.sub_btn)):
            font_grid.addWidget(button, 0, col)
        font_grid.addLayout(_row(self.case_btn, self.caps_btn, 1, spacing=2), 1, 0, 1, 6)
        group("Fuente", [font_grid])
        # Letra, tamaño y color: como en Word, sobre lo elegido; salen en el libro como <span style>. En su pestaña:
        # en Inicio no cabían en 1366 px con el nombre de cada botón
        self.family_box = QComboBox()
        self.family_box.setToolTip("Tipo de letra de lo elegido (las del libro primero)")
        self.family_box.setMinimumContentsLength(12)
        self.family_box.setPlaceholderText("Letra")
        self.family_box.addItems(["(La del libro)"] + sorted(editor.FAMILIES.values()) + list(convert.FONTS))
        self.family_box.setCurrentIndex(-1)
        self.family_box.activated.connect(lambda n: (self.do("set_family", None if n == 0 else self.family_box.itemText(n)),
                                                     sheet.setFocus(), self.update_tools()))
        grow = tool("A⁺", "Agrandar la letra (Ctrl+Mayús+>)", lambda: self.do("grow_font", 1))
        shrink = tool("A⁻", "Reducir la letra (Ctrl+Mayús+<)", lambda: self.do("grow_font", -1))
        self.color_btn, _ = menu_tool("Color ▾", "Color del texto elegido",
                                      [(name, lambda c=color: self.do("set_color", c)) for name, color in theme.TEXT_COLORS])
        letter = [self.family_box], [grow, shrink, self.color_btn]
        self.style = QComboBox()
        self.style.addItems(STYLES)
        self.style.setToolTip("Estilo del párrafo: capítulo, subtítulo, título 3 y 4 o cita (Ctrl+T: capítulo o normal)")
        self.style.setMinimumWidth(92)
        self.style.activated.connect(lambda n: (self.do("set_paragraph_style", STYLES[n]), sheet.setFocus(),
                                                self.update_tools()))
        # Las tres alineaciones, también dentro de un recuadro; sin texto: son tres y la cinta no da para más
        self.left_btn = tool("", "Alinear el párrafo a la izquierda", lambda: self.do("set_align", None), True,
                             glyph="left")
        self.center_btn = tool("", "Centrar el párrafo: cartas, carteles (Ctrl+E)", lambda: self.do("toggle_center"), True,
                               glyph="center")
        self.frame_btn, _ = menu_tool("Recuadro ▾", "Meter los párrafos elegidos en un recuadro (ventana de estado, "
                                      "carta, nota del traductor, cita) o sacarlos de él",
                                      [("Recuadro", lambda: self.on_sheet(lambda: self.sheet.set_frame("")))]
                                      + [(name, lambda k=kind: self.on_sheet(lambda: self.sheet.set_frame(k)))
                                         for kind, name in convert.BOX_KINDS.items()]
                                      + [None, ("Quitar recuadro", lambda: self.on_sheet(lambda: self.sheet.set_frame(None)))])
        self.frame_btn.setCheckable(True)
        self.right_btn = tool("", "Alinear el párrafo a la derecha: firmas y fechas de cartas (Ctrl+D)",
                              lambda: self.do("toggle_right"), True, glyph="right")
        self.list_btn, _ = menu_tool("Lista ▾", "Lista de viñetas o numerada con los párrafos elegidos, como en Word. "
                                     "Intro en un elemento vacío sale de la lista", [
            ("●  Viñetas", lambda: self.do("set_list", "disc")), ("○  Viñetas huecas", lambda: self.do("set_list", "circle")),
            ("■  Viñetas cuadradas", lambda: self.do("set_list", "square")), None,
            ("1.  Numerada", lambda: self.do("set_list", "decimal")),
            ("a.  Letras minúsculas", lambda: self.do("set_list", "lower-alpha")),
            ("A.  Letras mayúsculas", lambda: self.do("set_list", "upper-alpha")),
            ("i.  Romanos en minúsculas", lambda: self.do("set_list", "lower-roman")),
            ("I.  Romanos", lambda: self.do("set_list", "upper-roman")), None,
            ("Quitar la lista", lambda: self.do("set_list", None))])
        self.justify_btn = tool("", "Justificar el párrafo: el texto llega a los dos márgenes", lambda: self.do("toggle_justify"),
                                True, glyph="justify")
        indent = tool("Sangría", "Con o sin sangría en la primera línea del párrafo", lambda: self.do("toggle_indent"),
                      icon="indent")
        group("Párrafo", [self.style, self.left_btn, self.center_btn, self.right_btn, self.justify_btn],
              [self.frame_btn, self.list_btn,
               tool("Unir", "Une el párrafo con el siguiente: arregla uno partido por un salto de página (Ctrl+J)",
                    lambda: self.do("join_next"), level=2, glyph="join")])

        page("Formato")
        group("Letra", *letter)
        group("Limpiar", [tool("Borrar\nformato", "Quita cursiva, negrita, subrayado, tamaño y color de lo elegido; los "
                               "enlaces y el furigana se quedan", lambda: self.do("clear_format"), icon="clear")])
        group("Sangría y saltos", [indent, tool("Salto de\nlínea", "Nueva línea dentro del mismo párrafo, como en una carta o "
                                       "un poema (Mayús+Intro)", lambda: self.do("insert_line_break"), icon="newline")])
        group("Japonés", [tool("Furigana", "Lectura pequeña encima de un nombre o una palabra japonesa (<ruby>): "
                                           "elige el texto y escribe su lectura", self.add_ruby, icon="ruby")])
        openings = self.book_openings()
        if openings:  # EPUB de entrada: sus clases de párrafo, para no escribir <p class="…"> en el código
            classes, _ = menu_tool("Estilo del\noriginal ▾", "Clases de párrafo que usa el libro (sin sangría, "
                                   "centrado, espacio arriba…): al párrafo del cursor o a los elegidos",
                                   [("Párrafo normal (sin clase)", lambda: self.on_sheet(lambda: self.sheet.set_opening("")))]
                                   + [None] + [(label, lambda o=opening: self.on_sheet(lambda: self.sheet.set_opening(o)))
                                               for label, opening in openings], icon="style")
            group("Original", [classes])

        page("Insertar")
        self.symbols_btn, _ = menu_tool("Símbolos", "Raya, comillas, signos de apertura y tipografía española", [
            ("— Raya\tCtrl+Alt+-", lambda: self.do("insert_symbol", "—")),
            ("… Puntos suspensivos\tCtrl+Alt+.", lambda: self.do("insert_symbol", "…")),
            ("« » Comillas\tCtrl+Alt+Q", lambda: self.do("wrap", "«", "»")),
            ("¿ ? Pregunta", lambda: self.do("wrap", "¿", "?")), ("¡ ! Exclamación", lambda: self.do("wrap", "¡", "!")), None,
            ("Corregir tipografía del capítulo", lambda: self.on_sheet(self.fix_typography))], icon="symbols")
        self.break_btn, _ = menu_tool("Separador", "Separador de escena tras el párrafo, o los del libro hechos "
                                      "icono (una silueta del color del texto)", [
            ("Separador de escena", lambda: self.do("insert_break")), None,
            ("Separadores del libro como icono", self.icon_separators),
            ("Icono propio desde una imagen…", self.own_icon_separator)], icon="scene")
        # «Enlace» con el texto: en «Estructura» (con los capítulos) no se buscaba ahí
        group("Texto y símbolos", [self.symbols_btn, self.break_btn,
                                   tool("Nota…", "Nota al pie: se escribe en un cuadro; en el EPUB sale al tocar su llamada. Con "
                                        "el cursor en una nota, la edita", self.note_dialog, icon="note"),
                                   tool("Enlace", "Enlace en el texto elegido: a una página web o a otro capítulo del libro "
                                        "(Ctrl+Alt+K)", self.show_link_bar, icon="link")])
        # Un botón con menú: dos botones grandes ensanchaban «Insertar» más que la pantalla de 1366 px
        self.picture_btn, _ = menu_tool("Imagen", "Imagen tras el párrafo del cursor; también se pega una copiada "
                                        "(Ctrl+V)", [
            ("Desde un archivo…", lambda: self.on_sheet(self.insert_image)),
            ("Página del original que se ve a la derecha", lambda: self.on_sheet(self.page_as_image))], icon="image")
        group("Ilustraciones y tabla", [self.picture_btn,
                                        tool("Tabla…", "Editor visual de tablas (pantallas de estado, fichas, listas de objetos): "
                                             "crea una tabla nueva o edita la del cursor", self.table_dialog, icon="table")])
        # un botón con menú: dos grandes ensanchaban «Insertar» más que la pantalla
        chapter_tools, _ = menu_tool("Capítulo", "Una página nueva, dividir el capítulo en el cursor, o un "
                                     "capítulo nuevo con el título oculto (en el índice, no en la página)", [
            ("Página nueva…   (créditos, nota del traductor: un capítulo propio)", self.new_page),
            ("Dividir el capítulo aquí", self.show_split_bar),
            ("Título oculto…   (capítulo de solo una ilustración: «Contenido», un mapa)", self.hidden_title_dialog)],
            icon="split")
        group("Estructura", [chapter_tools])

        page("Revisar")
        self.changes_btn, self.changes_menu = menu_tool("Cambios", "Párrafos que editaste en este capítulo", [
            ("Cambio siguiente\tF7", self.next_change),
            ("Ver todos los cambios…", self.show_all_changes),
            ("Volver al original", lambda: self.on_sheet(self.restore_current))],
            icon="changes")
        self.issues_btn, self.issues_menu = menu_tool("Avisos", "Avisos del informe de calidad en este capítulo", [
            ("Aviso siguiente\tF8", self.next_issue)], icon="warn")
        for menu in (self.changes_menu, self.issues_menu):  # primera línea: el recuento, que no se pulsa
            info = QAction("", menu)
            info.setEnabled(False)
            menu.insertAction(menu.actions()[0], info)
            menu.insertSeparator(menu.actions()[1])
        self.changes_menu.addSeparator()
        self.show_changes_action = self.changes_menu.addAction("Mostrar cambios")
        self.show_changes_action.setCheckable(True)
        self.show_changes_action.toggled.connect(self.set_show_changes)
        group("Revisión", [self.changes_btn, self.issues_btn])
        group("Estadísticas", [tool("Estadísticas…", "Palabras, párrafos, minutos de lectura y diálogo del capítulo y "
                                  "del libro", lambda: self.flush_web(self.show_stats) if self.web_on else self.show_stats(),
                                  icon="stats")])
        self.read_btn = tool("Leer", "Leer en voz alta desde el párrafo del cursor, para corregir de oído "
                             "(Esc, un clic o el mismo botón para parar)", self.toggle_reading, True, icon="read")
        group("Voz", [self.read_btn])

        page("Vista")
        self.nav_btn = tool("Navegación", "Panel con los títulos, avisos, comentarios y cambios del capítulo (F9)",
                            self.toggle_nav, True, icon="nav")
        self.files_btn = tool("Archivos", "Explorador de archivos del EPUB, como el de Calibre: texto, estilos, imágenes, "
                              "tipos de letra y lo demás", self.toggle_files, True, icon="files")
        # Casillas apiladas en dos filas, como «Mostrar» en Word; van a la par con los menús y se recuerdan
        self.show_changes_box = QCheckBox("Mostrar cambios")
        self.show_changes_box.setToolTip("Marca en la hoja los párrafos que editaste")
        self.show_changes_box.toggled.connect(self.show_changes_action.setChecked)
        self.show_changes_action.toggled.connect(self.show_changes_box.setChecked)
        # Original, EPUB y hoja web con fondo oscuro y letra clara (las ilustraciones, tal cual): sigue «Vistas en oscuro»
        self.side_dark = bool(self.app.dark_var.get() or self.app.settings.get("editor_dark", False))
        self.dark_box = QCheckBox("Vistas en oscuro")
        self.dark_box.setToolTip("Original, EPUB y hoja web con fondo oscuro y letra clara, como el modo noche de los "
                                 "lectores; las ilustraciones no cambian. Con el tema oscuro, la hoja web ya lo está")
        self.dark_box.setChecked(self.side_dark)
        self.dark_box.toggled.connect(self.set_side_dark)
        checks = QVBoxLayout()
        checks.setContentsMargins(theme.SPACE["gap"], 0, 0, 0)
        checks.setSpacing(theme.SPACE["gap"])
        checks.addStretch(1)
        checks.addWidget(self.show_changes_box)
        checks.addWidget(self.dark_box)
        checks.addStretch(1)
        group("Mostrar", [self.nav_btn, self.files_btn, checks])
        for row in self.ribbon_rows:
            row.addStretch(1)

        # A la derecha de las pestañas, como «Compartir» en Word: dónde estás y a dónde ir, en cualquier pestaña.
        # Sin ◀ ▶: ya están bajo la página del PDF (◀◀ ▶▶) y con Ctrl+RePág y Ctrl+AvPág
        QShortcut(QKeySequence("Ctrl+PgUp"), self.win, lambda: self.step_section(-1))
        QShortcut(QKeySequence("Ctrl+PgDown"), self.win, lambda: self.step_section(1))
        self.chapter_btn = QToolButton(objectName="menu")  # ▾ como los demás botones con menú
        self.chapter_btn.setToolTip("Ir a otro capítulo")
        self.review_btn = tool("✓", "Marca el capítulo como revisado y pasa al siguiente sin revisar (Ctrl+Intro)",
                               self.toggle_reviewed, True)
        self.tabs_row = _row(tabs, 1, self.chapter_btn, self.review_btn, spacing=6)
        column.addLayout(self.tabs_row)
        column.addWidget(pages)
        self.chapters_popup()
        return bar

    def recolor(self, dark):
        """Tema cambiado con el editor abierto: iconos de la cinta, colores de la hoja, código y panel de archivos."""
        self.colors = theme.colors(dark)
        editor.formats.LINK_COLOR = self.colors["acc"]
        self.sheet.tags = theme.editor_tags(dark)
        seen = set()
        for page in self.pages.values():
            seen.add(id(page["look"]))
            page["look"].set_tags(self.sheet.tags)
        if id(self.sheet.look) not in seen:
            self.sheet.look.set_tags(self.sheet.tags)
        self.sheet.viewport().update()
        self.code.set_colors(theme.code_colors(dark))
        if self.show_changes_action.isChecked():  # lo puesto y lo quitado, con los colores del tema
            self.set_show_changes(True)
        for n in range(self.files.topLevelItemCount()):
            group_item = self.files.topLevelItem(n)
            for m in range(group_item.childCount()):
                group_item.child(m).setForeground(1, QColor(self.colors["muted"]))
        if self.shown_issue is not None:
            self.issue_title.setStyleSheet(f"color: {theme.level_colors(dark)[self.shown_issue.level]};")
        for button, glyph, size in self.glyphs:
            if shiboken6.isValid(button):
                button.setIcon(_glyph_icon(glyph, self.glyph_color(glyph), size))
        if self.web is not None and self.web.dark != (self.side_dark or dark):
            self.web.set_dark(self.side_dark or dark)  # la hoja web sigue al tema, como la hoja de la izquierda
        pal = getattr(self.win, "_palette_window", None)
        if pal and shiboken6.isValid(pal) and hasattr(pal, "recolor"):
            pal.recolor(dark)

    def glyph_color(self, glyph):
        """Color del glifo de un botón de la cinta: ▲ en el rojo de aviso, como en el resto de la app; lo demás, tinta."""
        return self.colors["warn"] if glyph == theme.ICONS["warn"] else self.colors["ink"]

    def pin_ribbon(self, on):
        """Fija la cinta (on) o la deja en solo la fila de pestañas."""
        self.ribbon_pinned, self.pinned_at = on, time.monotonic()
        self.drop_ribbon()

    def float_ribbon(self):
        """Con la cinta oculta, un clic en una pestaña la muestra encima de la hoja, sin moverla."""
        if self.ribbon_pinned or not shiboken6.isValid(self.ribbon_bar):
            return
        if time.monotonic() - self.pinned_at < QApplication.doubleClickInterval() / 1000:
            return  # el clic del propio doble clic que acaba de ocultarla
        frame, pages = self.ribbon_float, self.ribbon_pages
        frame.layout().addWidget(pages)  # pasa de la cinta al recuadro flotante
        pages.show()
        top = self.ribbon_bar.mapTo(self.win, QPoint(0, self.ribbon_bar.height()))
        frame.setGeometry(top.x(), top.y(), self.ribbon_bar.width(), frame.sizeHint().height())
        frame.show()
        frame.raise_()
        QApplication.instance().installEventFilter(self.ribbon_watch)

    def drop_ribbon(self):
        """La cinta vuelve a su sitio: visible si está fijada, oculta si no."""
        if not shiboken6.isValid(self.ribbon_float):
            return
        self.ribbon_float.hide()
        QApplication.instance().removeEventFilter(self.ribbon_watch)
        self.ribbon_bar.layout().addWidget(self.ribbon_pages)
        self.ribbon_pages.setVisible(self.ribbon_pinned and not self.focused)  # pantalla completa: sin cinta

    def outside_ribbon(self, event):
        """Un clic fuera de la cinta flotante (y de sus pestañas) la oculta; los menús de sus botones son otra
        ventana y no cuentan."""
        if (event.type() != QEvent.Type.MouseButtonPress or not shiboken6.isValid(self.ribbon_float)
                or not self.ribbon_float.isVisible()):
            return False
        widget = QApplication.widgetAt(event.globalPosition().toPoint())
        if widget is None or widget.window() is not self.win:
            return False
        if not (self.ribbon_float.isAncestorOf(widget) or widget is self.ribbon_float
                or self.ribbon_tabs.isAncestorOf(widget) or widget is self.ribbon_tabs):
            self.drop_ribbon()
        return False

    def fit_ribbon(self):
        """Si la cinta no cabe (1366 px, o 1093 con el zoom de Windows al 125 %), quedan solo con su icono
        primero deshacer, insertar y buscar, luego párrafo y revisar, y al final el botón de capítulo se
        estrecha y los grupos se juntan; el texto sigue en la ayuda."""
        if not shiboken6.isValid(self.ribbon_bar):
            return
        screen = self.win.screen().availableGeometry().width()
        room = min(self.win.width(), screen) if self.win.isVisible() else screen  # se abre maximizado
        if getattr(self, "fitted", None) == room:  # al maximizarla ya mostrada, el mismo ancho: medir no cambia nada
            return
        column = self.win.layout()
        # Al medir un nivel ancho, Qt agrandaba la ventana a su mínimo y luego no la estrechaba: sin restricción
        column.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        try:
            for level in range(len(CHAPTER_WIDTHS)):
                self.ribbon_level = level
                for row in self.ribbon_rows:  # grupos más juntos si no cabe
                    row.setSpacing({0: 10, 1: 6, 2: 6}.get(level, 4))
                self.compact_to(level)
                self.show_chapter(next((n for n, s in enumerate(self.sections) if s[1:3] == self.current), None))
                self.show_counts()
                # Los botones piden su tamaño nuevo más tarde (LayoutRequest): sin esto se medía el de antes
                QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest.value)
                # la cinta oculta no está dentro de ribbon_bar: se mide aparte
                if max(self.ribbon_bar.sizeHint().width(), self.ribbon_pages.sizeHint().width() + 20) <= room:
                    break
            self.fitted = room
        finally:
            column.setSizeConstraint(QLayout.SizeConstraint.SetDefaultConstraint)

    def compact_to(self, level):
        """Botones de la cinta en su forma corta desde su nivel: el texto corto, o solo el glifo."""
        for button, text, short, needs in self.compact:
            if short:
                button.setText(short if level >= needs else text)
            else:
                button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonIconOnly if level >= needs
                                          else Qt.ToolButtonStyle.ToolButtonTextBesideIcon)

    def chapters_popup(self):
        """Lista de capítulos bajo el botón: pequeña, con scroll y un filtro. Un menú de una acción por capítulo
        (Mitsuha 1: 34) se repartía en columnas por toda la pantalla: es un menú con la lista dentro, del botón
        como los demás ▾. Como ventana suelta, el clic en el botón para cerrarla la volvía a abrir."""
        pop = self.chapter_popup = QMenu(self.win)
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(6, 6, 6, 6)
        self.chapter_filter = QLineEdit()
        self.chapter_filter.setPlaceholderText("Buscar capítulo")
        self.chapter_filter.textChanged.connect(self.filter_chapters)
        self.chapter_filter.returnPressed.connect(self.pick_first_chapter)
        self.chapter_list = QListWidget()
        self.chapter_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.chapter_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chapter_list.itemClicked.connect(self.pick_chapter)
        self.chapter_list.itemActivated.connect(self.pick_chapter)
        column.addWidget(self.chapter_filter)
        column.addWidget(self.chapter_list, 1)
        box.setFixedSize(460, 380)
        action = QWidgetAction(pop)
        action.setDefaultWidget(box)
        pop.addAction(action)
        pop.aboutToShow.connect(self.show_chapters)
        self.chapter_btn.setMenu(pop)
        self.chapter_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        _attach(self.chapter_btn, pop)  # bajo el botón, o encima en la barra de abajo (pantalla completa)

    def show_chapters(self):
        """Al abrirse la lista: sin filtro, con «•» en los cambiados y el capítulo de ahora a la vista."""
        self.mark_changed()
        self.chapter_filter.clear()

        def ready():  # ya visible: antes no se desplaza ni toma el foco
            current = self.chapter_list.currentItem()
            if current:
                self.chapter_list.scrollToItem(current, QListWidget.ScrollHint.PositionAtCenter)
            self.chapter_filter.setFocus()

        qtk.after(0, lambda: shiboken6.isValid(self.chapter_list) and ready())

    def filter_chapters(self, text):
        for n in range(self.chapter_list.count()):
            item = self.chapter_list.item(n)
            item.setHidden(bool(text) and text.lower() not in item.text().lower())

    def pick_first_chapter(self):
        item = next((self.chapter_list.item(n) for n in range(self.chapter_list.count())
                     if not self.chapter_list.item(n).isHidden()), None)
        if item:
            self.pick_chapter(item)

    def pick_chapter(self, item):
        self.chapter_popup.hide()
        self.open_section(*self.sections[item.data(Qt.ItemDataRole.UserRole)][1:3])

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
        all_btn = _button("Ver todos", self.show_all_matches)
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

    def link_bar(self):
        """Barra para poner o quitar un enlace web en el texto elegido (Ctrl+Alt+K)."""
        bar = self.link_frame = QFrame(objectName="ribbon")
        self.link_entry = QLineEdit()
        self.link_entry.setPlaceholderText("Dirección del enlace: https://…")
        self.link_entry.setClearButtonEnabled(True)
        self.link_entry.returnPressed.connect(self.apply_link)
        self.link_info = _label("", "muted")
        # o a otro capítulo del libro: se guarda por su título y el EPUB lleva a su archivo
        self.link_chapter = QComboBox()
        self.link_chapter.setPlaceholderText("o a un capítulo…")
        self.link_chapter.setMinimumContentsLength(18)
        self.link_chapter.activated.connect(lambda n: self.apply_link(
            "lnc:cap:" + urllib.parse.quote(self.link_chapter.itemText(n))))
        close = _button("✕", lambda: (bar.hide(), self.focus_page()))
        close.setToolTip("Cerrar (Esc)")
        bar.setLayout(_row(_label("Enlace:"), self.link_entry, self.link_chapter,
                           _button("Aplicar", self.apply_link, "accent"),
                           _button("Quitar enlace", lambda: self.apply_link("")), self.link_info, 1,
                           close, margins=(10, 6, 10, 6)))
        self.escape_closes(bar, self.link_entry)
        bar.hide()
        return bar

    def focus_page(self):
        """El foco a la hoja a la vista: con la hoja web, a ella (en la de Qt, oculta, se escribía a ciegas)."""
        (self.web if self.web_on else self.sheet).setFocus()

    def icon_separators(self):
        """Los separadores dibujados del libro, como icono (convert.trace_svg): la opción «Icono del original» de la
        ventana. La pestaña EPUB lo enseña ya."""
        self.app.separator_var.set("Icono del original")
        self.app.separator_changed()
        self.draw_web()
        self.tell("Separadores dibujados como icono del color del texto (Separador: «Icono del original»)")

    def own_icon_separator(self):
        """Una imagen propia (PNG o JPG) hecha icono, para todos los separadores: la opción «Icono propio»."""
        self.app.separator_var.set("Icono propio")
        self.app.separator_changed(self.win)
        self.draw_web()
        if self.app.separator_var.get() == "Icono propio":
            self.tell("Separadores con tu icono (Separador: «Icono propio»)")

    def tell(self, text):
        """Nota de la última herramienta en la barra de estado; se borra sola: tras deshacer ya no sería cierta."""
        self.note.setText(text)
        self.later("note", 6000, lambda: shiboken6.isValid(self.note) and self.note.setText(""))

    def escape_closes(self, bar, *entries):
        """Esc en el campo de una barra la cierra. Un atajo no bastaba: con la ventana sin activar (tras la
        lista de «Todos») Esc llegaba al diálogo, que lo tomaba como cancelar el editor."""
        def handler(event):
            if event.type() == QEvent.Type.KeyPress and event.key() == Qt.Key.Key_Escape:
                bar.hide()
                self.focus_page()
                return True
            return False

        for entry in entries:
            qtk.watch(entry, handler)

    def open_palette(self):
        """Paleta de comandos del editor (Ctrl+Mayús+P): cinta y botones de la ventana."""
        extra = (palette.Command("Modo concentración", "Vista › Modo concentración", "F11",
                                 True, "", self.toggle_focus),)
        return palette.show(self, extra=extra)

    def on_command(self, name):
        """Atajos de la hoja que abren una barra: Ctrl+Alt+K enlace, Ctrl+F buscar, Ctrl+H reemplazar."""
        actions = {"undo": lambda: self.do("undo"), "redo": lambda: self.do("redo"),
                   "link": self.show_link_bar, "reviewed": self.toggle_reviewed, "next_change": self.next_change,
                   "next_issue": self.next_issue, "nav": self.toggle_nav, "focus": self.toggle_focus,
                   # Ctrl+Mayús+F12 con un hueco a la vista: guarda pantalla, memoria y maquetación para hallar la causa
                   "diagnose": lambda: messagebox.showinfo("Diagnóstico de la hoja", "Guardado en:\n" + str(
                       self.sheet.diagnose(sidefiles.data_dir() / "diagnostico" / time.strftime("%Y%m%d-%H%M%S"))))}
        if name in actions:
            actions[name]()
        else:
            self.show_find_bar(name == "replace")

    def hide_bars(self):
        for bar in (self.find_frame, self.link_frame, self.split_frame, self.issue_frame, self.resume_frame):
            bar.hide()

    def toggle_focus(self):
        """F11: modo concentración, solo la hoja a pantalla completa, sin cinta, barras ni paneles. Se cambia de
        capítulo con dos flechas a los lados de la hoja, y el capítulo y Revisado pasan a la barra de abajo (sin
        ellos no había cómo cambiar de capítulo). F11 o Esc vuelven como estaba."""
        if not self.focused and self.code.isVisible():  # pantalla completa: solo la hoja, sin el código
            self.toggle_code()
            if self.code.isVisible():  # el código tiene un error: se arregla antes
                return
        if not self.focused and self.web_on:  # la hoja web se oculta: lo escrito en ella, a la hoja
            self.flush_web(lambda: (self.web_done(), self.sheet.setFocus()))
        self.focused = not self.focused
        self.drop_ribbon()
        for button in (self.focus_prev, self.focus_next):
            button.setVisible(self.focused)
        self.set_text_zoom(self.text_zoom.value())  # el ancho elegido en pantalla completa, solo en ella
        if not self.focused:
            self.desk.unsetCursor()
        if self.focused:  # tras los avisos, que tienen su sitio fijo: no se mueven al cambiar el texto
            self.status_row.insertWidget(2, self.chapter_btn)
            self.status_row.insertWidget(3, self.review_btn)
        else:  # a su sitio en la fila de las pestañas: tras las pestañas y el espacio
            self.tabs_row.insertWidget(2, self.chapter_btn)
            self.tabs_row.insertWidget(3, self.review_btn)
        if self.focused:
            self.before_focus = [w for w in (self.ribbon_bar, self.side, self.nav, self.files, self.view_tabs,
                                             self.find_frame,
                                             self.link_frame, self.split_frame, self.issue_frame, self.resume_frame)
                                 if not w.isHidden()]
            for widget in self.before_focus:
                widget.hide()
            self.win.showFullScreen()
            self.tell("Modo concentración: F11 o Esc para salir")
        else:
            for widget in self.before_focus:
                widget.show()
            # De pantalla completa a maximizada de golpe, Windows la dejaba más ancha que la pantalla
            self.win.showNormal()
            qtk.after(0, lambda: shiboken6.isValid(self.win) and self.win.showMaximized())
            self.note.setText("")
        self.focus_page()

    # Mostrar cambios, como el control de cambios de Word con todas las marcas: lo puesto subrayado y lo quitado
    # tachado en su sitio, en la hoja, el código y la hoja web (la pestaña EPUB es como saldrá el libro: sin marcas)
    def change_colors(self):
        """(fondo de lo puesto, fondo de lo quitado) del tema, como GitHub."""
        colors = theme.mark_colors(self.app.dark)
        return colors["added"], colors["removed"]

    def set_show_changes(self, on):
        """Solo se repintan los párrafos cambiados de la hoja a la vista (los de la pantalla primero, por tandas); los
        otros capítulos, al volver a ellos, y el código, al abrirlo. Repintarlo todo congelaba la ventana segundos.
        Se recuerda (Opciones → Editor → «Mostrar cambios al abrir»): al reabrir el editor seguía apagado."""
        if self.app.settings.get("editor_changes", False) != bool(on):
            self.app.settings["editor_changes"] = bool(on)
            self.app.save_settings()
        color, removed = self.change_colors()
        for key, page in self.pages.items():
            if key == self.current:
                page["look"].show_changes(color if on else None, removed, self.changes_in_view())
            else:
                page["look"].changes, page["look"].removed, page["stale"] = color if on else None, removed, True
        if self.code.isVisible():
            self.code.show_changes(color if on else None, removed)
            self.refresh_code_wholes(len(self.code_frame[0]))  # lo quitado entero, también si se enciende ahora
        else:
            self.code.look.changes, self.code.look.removed = color if on else None, removed
        if self.web is not None and self.web.loaded:
            self.web_marks()

    def changes_in_view(self):
        """Párrafos cambiados de la hoja, primero los de la pantalla y los que siguen."""
        top = self.sheet.cursorForPosition(QPoint(0, 0)).blockNumber()
        return sorted(self.sheet.changed_blocks(), key=lambda b: (b.blockNumber() < top, b.blockNumber()))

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

    def show_link_bar(self, synced=False):
        if self.web_on and not synced:  # la selección de la web, a la hoja de Qt: el enlace se pone allí
            self.web_to_sheet(lambda: self.show_link_bar(True))
            return
        self.link_selection = QTextCursor(self.sheet.textCursor())  # el foco se va a la barra
        if not self.link_selection.hasSelection() and not self.sheet.link_at():
            self.link_info.setText("Elige primero el texto del enlace")
        else:
            self.link_info.setText("")
        self.link_entry.setText(self.sheet.link_at() or "https://")
        self.link_chapter.clear()
        self.link_chapter.addItems([title for title, start, _, _ in self.sections if start >= 0])
        self.link_chapter.setCurrentIndex(-1)
        self.hide_bars()
        self.link_frame.show()
        self.link_entry.setFocus()
        self.link_entry.selectAll()

    def apply_link(self, href=None):
        """Pone (o quita, con "") el enlace en lo elegido al abrir la barra. Solo direcciones web."""
        href = self.link_entry.text().strip() if href is None else href
        if href and not href.startswith("lnc:cap:") and not re.fullmatch(r"https?://[^\s\"<>]+\.[^\s\"<>]+", href):
            self.link_info.setText("La dirección debe empezar por http:// o https://")
            return
        self.sheet.setTextCursor(self.link_selection)
        self.sheet.set_link(href)
        self.link_frame.hide()
        self.back_to_page()

    def back_to_page(self):
        """Tras una barra que cambió la hoja de Qt: con la hoja web, se vuelve a cargar con el resultado."""
        if self.web_on:
            self.sheet_to_web()
        else:
            self.sheet.setFocus()

    def show_find_bar(self, replace):
        self.hide_bars()
        self.find_frame.show()
        cursor = self.sheet.textCursor()
        chosen = self.web.page().selectedText() if self.web_on else cursor.selectedText()
        if chosen and "\u2029" not in chosen and "\n" not in chosen:
            self.find_entry.setText(chosen)
        (self.replace_entry if replace and self.find_entry.text() else self.find_entry).setFocus()
        self.find_entry.selectAll()

    def find(self, delta):
        """Siguiente (o anterior) aparición en la hoja; al acabarse, sigue en los capítulos siguientes."""
        term = self.find_entry.text()
        if not term or self.regex_error():
            return False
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

    def web_find(self, delta, fresh=False, count=None):
        """Buscar en la hoja web: la expresión de Python sobre el texto de cada párrafo (lo mismo que en la hoja) y
        el resultado elegido en Chromium. Sin más en el capítulo, sigue en los siguientes. fresh: desde el principio
        (o el final) del capítulo recién abierto; count: el resultado número count del capítulo («Todos»)."""
        pattern = self.find_pattern()

        def got(data):
            info = json.loads(data or "{}")
            texts, (i, s, e) = info.get("texts", []), info.get("at") or (-1, 0, 0)
            if fresh or count is not None:
                i, s, e = (-1, 0, 0) if delta > 0 else (len(texts), 0, 0)
            hits = [(n, m.start(), m.end()) for n, t in enumerate(texts) for m in pattern.finditer(t) if m.end() > m.start()]
            if count is not None:
                hit = hits[count] if count < len(hits) else None
            elif delta > 0:
                hit = next((h for h in hits if (h[0], h[1]) >= (i, e)), None)
            else:
                hit = next((h for h in reversed(hits) if (h[0], h[2]) <= (i, s)), None)
            if hit:
                self.web.call("select", *hit)
                self.find_info.setText("")
                return
            if not fresh and count is None and self.web_other_chapter(delta, pattern):
                return
            self.find_info.setText("Sin resultados")
            QApplication.beep()
        self.web.call("texts", done=got)

    def web_other_chapter(self, delta, pattern):
        """Abre en la hoja web el siguiente capítulo (o anterior) con resultados y elige el primero (o el último)."""
        order = [s[1:3] for s in self.sections]
        here = order.index(self.current) if self.current in order else 0
        for step in range(1, len(order) + 1):
            start, end = order[(here + step * delta) % len(order)]
            if (start, end) == self.current:  # vuelta entera: desde el principio del de ahora
                self.web_find(delta, fresh=True)
                return True
            if pattern.search(self.searchable(start, end)):
                self.web_then = lambda: self.web_find(delta, fresh=True)
                self.open_section(start, end)
                return True
        return False

    def replace_one(self):
        """Cambia la aparición elegida y busca la siguiente, como Word."""
        if self.regex_error():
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
            m = pattern.match(texts[i], s) if 0 <= i < len(texts) and e > s else None
            if m and m.end() == e:
                self.web.call("replaceSel", m.expand(new) if self.regex_box.isChecked() else new)
            self.web_find(1)
        self.web.call("texts", done=got)

    def replace_everywhere(self):
        """Cambia todas las apariciones en todos los capítulos; cada capítulo, un paso de su deshacer."""
        term, new = self.find_entry.text(), self.replace_entry.text()
        if not term or self.regex_error():
            return
        if self.web_on:  # en las hojas de Qt de cada capítulo, con lo escrito en la web, y luego otra vez la web
            self.flush_web(lambda: (self.web_done(), self.replace_everywhere(), self.load_web()))
            return
        here, total = self.current, 0
        for _, start, end, _ in self.sections:
            if self.find_pattern().search(self.searchable(start, end)):
                self.open_section(start, end)
                total += self.sheet.replace_all(term, new, *self.find_options())
        self.open_section(*here)
        self.find_info.setText(f"{convert.counted(total, 'reemplazo')}")
        self.mark_changed()

    # Barras de dividir capítulo y de aviso
    def split_bar(self):
        """Barra para partir el capítulo en el cursor: pide el título del capítulo nuevo."""
        bar = self.split_frame = QFrame(objectName="ribbon")
        self.split_entry = QLineEdit()
        self.split_entry.setPlaceholderText("Título del capítulo nuevo")
        self.split_entry.returnPressed.connect(self.apply_split)
        self.split_info = _label("", "muted")
        close = _button("✕", lambda: (bar.hide(), self.focus_page()))
        close.setToolTip("Cerrar (Esc)")
        bar.setLayout(_row(_label("Capítulo nuevo desde el cursor:"), self.split_entry,
                           _button("Dividir", self.apply_split, "accent"), self.split_info, 1,
                           close, margins=(10, 6, 10, 6)))
        self.escape_closes(bar, self.split_entry)
        bar.hide()
        return bar

    def show_split_bar(self, synced=False):
        if self.web_on and not synced:
            self.web_to_sheet(lambda: self.show_split_bar(True))
            return
        self.split_cursor = QTextCursor(self.sheet.textCursor())  # el foco se va a la barra
        self.split_info.setText("")
        self.split_entry.clear()
        self.hide_bars()
        self.split_frame.show()
        self.split_entry.setFocus()

    def apply_split(self):
        self.sheet.setTextCursor(self.split_cursor)
        if not self.split_entry.text().strip():
            self.split_info.setText("Escribe el título del capítulo nuevo")
            return
        if not self.sheet.split_chapter(self.split_entry.text()):
            self.split_info.setText("Pon el cursor en un párrafo de texto, no en un título ni una ilustración")
            return
        self.split_frame.hide()
        self.tell("Capítulo nuevo: al aceptar sale en la lista · Ctrl+Z para deshacer")
        self.back_to_page()

    def issue_bar(self):
        """Barra del aviso elegido (F8): qué pasa, qué hacer y, si se puede, arreglarlo en la hoja."""
        bar = self.issue_frame = QFrame(objectName="ribbon")
        self.issue_title = _label("", "title")
        self.issue_text = QLabel()
        self.issue_text.setWordWrap(True)
        self.issue_fix = _button("Arreglar", self.fix_issue, "accent")
        close = _button("✕", lambda: (bar.hide(), self.focus_page()))
        close.setToolTip("Cerrar")
        column = QVBoxLayout(bar)
        column.setContentsMargins(10, 6, 10, 6)
        column.addLayout(_row(self.issue_title, 1, self.issue_fix, _button("Siguiente (F8)", self.next_issue), close))
        column.addWidget(self.issue_text)
        bar.hide()
        return bar

    # Marcas de la hoja: cambios y avisos
    def loaded(self):
        """Bloques del libro cargados en la hoja de ahora, en orden."""
        return [k for k, _ in self.pages[self.current]["lines"]] if self.current in self.pages else []

    def block_issues(self, block):
        """Avisos del párrafo si sigue como al abrir el editor (si se cambió, ya no valen)."""
        k = block.blockFormat().property(editor.SOURCE)
        if k is None or k not in self.issues or editor.objects_of(block):
            return []
        original = editor.original_of(block)
        page = self.pages.get(self.current, {})
        # la línea de un paso de deshacer de otra vez (replay_history) no es la del libro: sus avisos no valen
        loaded = page.setdefault("loaded", {line for _, line in page.get("lines", ())}) if page else ()
        return list(self.issues[k]) if original in loaded and editor.block_lines(block) == [original] else []

    def block_issue(self, block):
        issues = self.block_issues(block)
        return issues[0] if issues else None

    @staticmethod
    def issue_range(block, issue):
        """(inicio, fin) del problema dentro del párrafo de la hoja, en posiciones de Qt (un emoji ocupa dos); sin
        posición, todo el párrafo."""
        text = block.text()
        size = len(text)
        start, end = issue.span or (0, size)
        start, end = min(start, size), min(end, size)
        start, end = (start, end) if end > start else (0, size)
        return qtk.u16(text, start), qtk.u16(text, end)

    def refresh_marks(self):
        """Marcas de la hoja, como Word: ondulado bajo el trozo exacto de cada aviso, del color de su gravedad, y
        barrita en el margen de los párrafos cambiados. Solo se pintan: no se guardan ni entran en deshacer."""
        if not shiboken6.isValid(self.sheet) or self.current not in self.pages:
            return
        colors = theme.mark_colors(self.app.dark)
        selections, changed, issues = [], self.sheet.changed_blocks(), 0
        nav = {"Títulos": [], "Avisos": [], "Comentarios": [], "Cambios": [(b, b.text()) for b in changed]}
        block = self.sheet.document().firstBlock()
        while block.isValid():
            if block.blockFormat().property(editor.HEADING):
                nav["Títulos"].append((block, block.text()))
            for issue in self.block_issues(block):
                if issue.kind == "comment":
                    nav["Comentarios"].append((block, issue.problem))
                else:
                    nav["Avisos"].append((block, f"{issue.title}: {block.text()}"))
                start, end = self.issue_range(block, issue)
                selection = QTextEdit.ExtraSelection()
                if issue.kind == "comment":  # como una nota adhesiva: fondo amarillo, no ondulado de error
                    selection.format.setBackground(QColor(colors["comment"]))  # la nota, en el clic derecho
                else:
                    selection.format.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)
                    selection.format.setUnderlineColor(QColor(colors[issue.level]))
                cursor = QTextCursor(block)
                cursor.setPosition(block.position() + start)
                cursor.setPosition(block.position() + end, QTextCursor.MoveMode.KeepAnchor)
                selection.cursor = cursor
                selections.append(selection)
                issues += 1
            if not isinstance(self.reading, int) and block == self.reading:  # el párrafo que se lee en voz alta, de fondo: sin elegirlo, que teclear no lo borre
                selection = QTextEdit.ExtraSelection()
                selection.format.setBackground(QColor(colors["reading"]))
                selection.cursor = QTextCursor(block)
                selection.cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                selections.insert(0, selection)
            block = block.next()
        self.sheet.setExtraSelections(selections)
        self.sheet.set_bars(changed, colors["changed"])
        self.counts = len(changed), issues
        self.show_counts()
        self.nav_entries = nav
        self.refill_nav()

    def refill_nav(self):
        """El panel de navegación, si está a la vista: con la hoja web, de lo que hay en ella (web_nav)."""
        if self.nav.isHidden():
            return
        if self.web_on:
            self.web_nav()
        else:
            self.fill_nav()

    def web_nav(self):
        """El panel de navegación de la hoja web, con lo escrito en ella: títulos, avisos, comentarios y cambios;
        cada entrada lleva ("web", número del párrafo)."""
        def got(data):
            if not self.web_on or not data:
                return
            d = json.loads(data)
            entries = {"Títulos": [], "Avisos": [], "Comentarios": [], "Cambios": []}
            entries["Títulos"] = [(("web", i), text) for i, text in d.get("titles", [])]
            entries["Cambios"] = [(("web", i), text) for i, text in d.get("changed", [])]
            for i, text, ident in d.get("issues", []):
                issue = self.web_issues.get(ident)
                if issue is not None:
                    entries["Comentarios" if issue.kind == "comment" else "Avisos"].append((("web", i), text))
            self.nav_entries = entries
            self.fill_nav()
        self.web.call("outline", done=got)

    # Panel de navegación, como el de Word: lo que hay en el capítulo, a un clic
    def nav_panel(self):
        self.nav = QTreeWidget()
        self.nav.setHeaderHidden(True)
        self.nav.setMinimumWidth(200)
        self.nav.itemClicked.connect(self.nav_go)
        self.nav_entries = {}
        self.nav.setVisible(bool(self.app.settings.get("editor_nav")))
        self.nav_btn.setChecked(not self.nav.isHidden())
        return self.nav

    def toggle_nav(self):
        """F9: muestra u oculta el panel; se recuerda para la próxima vez."""
        self.nav.setVisible(self.nav.isHidden())
        self.nav_btn.setChecked(not self.nav.isHidden())
        self.app.settings["editor_nav"] = not self.nav.isHidden()
        self.app.save_settings()
        self.refill_nav()

    def fill_nav(self):
        """Cuatro grupos con su cuenta; cada entrada, el párrafo recortado. Los vacíos salen sin desplegar."""
        self.nav.clear()
        bold = QFont(self.nav.font())
        bold.setWeight(QFont.Weight.DemiBold)
        for name, entries in self.nav_entries.items():
            group = QTreeWidgetItem(self.nav, [f"{name} ({len(entries)})"])
            group.setFont(0, bold)
            for block, text in entries:
                text = " ".join(text.replace("￼", "").split())
                item = QTreeWidgetItem(group, [text[:60] + ("…" if len(text) > 60 else "")])
                item.setToolTip(0, text)
                item.setData(0, Qt.ItemDataRole.UserRole, block if isinstance(block, tuple) else block.blockNumber())
            group.setExpanded(bool(entries))

    def nav_go(self, item):
        number = item.data(0, Qt.ItemDataRole.UserRole)
        if number is None:
            item.setExpanded(not item.isExpanded())
            return
        if isinstance(number, tuple):  # ("web", párrafo) de web_nav
            if self.web_on:
                self.web.call("select", number[1], 0)
                self.web.setFocus()
            return
        block = self.sheet.document().findBlockByNumber(number)
        if block.isValid():
            self.goto_block(block)
            (self.web if self.web_on else self.sheet).setFocus()

    # Explorador de archivos, como el de Calibre «Modificar libro»: los archivos del EPUB por grupos
    def files_panel(self):
        self.files = QTreeWidget()
        self.files.setHeaderHidden(True)
        self.files.setColumnCount(2)  # nombre y peso
        self.files.header().setStretchLastSection(False)
        self.files.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.files.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.files.setMinimumWidth(240)
        self.files.itemClicked.connect(lambda item: self.files_go(item, False))
        self.files.itemActivated.connect(lambda item: self.files_go(item))  # doble clic o Intro (sin la columna)
        self.files_path = os.path.join(tempfile.gettempdir(), f"lnepub-vista-archivos-{os.getpid()}.epub")
        self.file_sections, self.file_view, self.files_written = {}, None, False
        self.separator_images = {}  # separator_group
        self.files.setVisible(bool(self.app.settings.get("editor_files")))
        self.files_btn.setChecked(not self.files.isHidden())
        if not self.files.isHidden():
            self.fill_files()
        return self.files

    def toggle_files(self):
        """Muestra u oculta el explorador; se recuerda para la próxima vez."""
        self.files.setVisible(self.files.isHidden())
        self.files_btn.setChecked(not self.files.isHidden())
        self.app.settings["editor_files"] = not self.files.isHidden()
        self.app.save_settings()
        if not self.files.isHidden():
            self.fill_files()

    def write_files(self, path):
        """El EPUB de un PDF como se generará con las opciones de ahora, sin reducir imágenes, con el cursor de
        espera. Devuelve lo de write_epub."""
        book = self.app.book
        chapters, removed, breaks = _plan(book, self.app.rows())
        options = self.app.write_options(breaks)
        options.update(shrink=False, trim=False, gray=False, kepub=False, preview=True)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            return convert.write_epub(book, chapters, path, removed=removed, **options)
        finally:
            QApplication.restoreOverrideCursor()

    def fill_files(self):
        """Los archivos del EPUB original o, con un PDF, los del que se generará con las opciones de ahora (escrito
        aparte, sin reducir imágenes: los nombres son los mismos). Ese se escribe una vez por editor: tarda un segundo
        en un libro grande, con el cursor de espera."""
        book = self.app.book
        self.files.clear()
        try:
            if book.origin:
                path = book.origin
                self.file_sections = {}
                for k, b in enumerate(book.blocks):
                    if b.src:
                        self.file_sections.setdefault(b.src[0], k)
            else:
                path = self.files_path
                if not self.files_written:
                    firsts = self.write_files(path)
                    self.file_sections = {f"OEBPS/{name}": k for name, k in firsts.items()}
                    self.files_written = True
            with zipfile.ZipFile(path) as z:
                groups = faithful.file_groups(z)
                sizes = {info.filename: info.file_size for info in z.infolist()}
                groups = self.separator_group(z, groups, sizes)
        except Exception:
            sidefiles.log_error(traceback.format_exc())
            QTreeWidgetItem(self.files, ["No se pudo leer el EPUB"])
            return
        bold = QFont(self.files.font())
        bold.setBold(True)
        for name, paths in groups:
            group = QTreeWidgetItem(self.files, [name])
            group.setFont(0, bold)
            for path in paths:
                item = QTreeWidgetItem(group, [path.rsplit("/", 1)[-1], _file_size(sizes.get(path, 0))])
                item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                item.setForeground(1, QColor(self.colors["muted"]))  # gris: el nombre es lo primero
                item.setToolTip(0, "Adorno del original, dibujado dentro del texto (Separador: «Icono del original»)"
                                if path in self.separator_images else path)
                item.setData(0, Qt.ItemDataRole.UserRole, path)
            group.setExpanded(True)

    def separator_group(self, z, groups, sizes):
        """groups con «Separadores» tras «Imágenes»: las imágenes del EPUB que son separadores de escena y, si el
        separador va dibujado dentro del texto (Separador: «Icono del original»), su adorno del original, con una
        nombre «separador-N.png» que no es del zip (separator_images: show_file lo muestra desde el libro)."""
        adornos = {}  # clave de la imagen -> datos, en orden de aparición
        self.separator_images = {}  # nombre -> datos de los adornos que no son archivo del EPUB
        for b in self.app.book.blocks:
            if b.kind == "break" and b.image:
                adornos.setdefault(convert.image_key(b.image), b.image)
        if not adornos:
            return groups
        found, out = [], []
        for name, paths in groups:
            if name == "Imágenes":
                found = [p for p in paths if convert.image_key(z.read(p)) in adornos]
                paths = [p for p in paths if p not in found]
            out.append((name, paths))
        shown = {convert.image_key(z.read(p)) for p in found}
        for data in (data for key, data in adornos.items() if key not in shown):
            path = f"separador-{len(self.separator_images) + 1}.{'png' if data[:4] == b'\x89PNG' else 'jpg'}"
            self.separator_images[path] = data
            found.append(path)
            sizes[path] = len(data)
        at = next((n + 1 for n, (name, _) in enumerate(out) if name == "Imágenes"), len(out))
        out.insert(at, ("Separadores", found))
        return [(name, paths) for name, paths in out if paths]

    def image_actions(self, win, column, path, k, data):
        """Bajo una ilustración del explorador: su descripción y «Describir…», «Cambiar…» y «Exportar…», como en
        Herramientas → «Ilustraciones…»."""
        described = _label("")
        described.setWordWrap(True)
        described.setTextFormat(Qt.TextFormat.PlainText)

        def show_alt():
            alt = self.app.alts.get(convert.image_key(self.app.book.blocks[k].image), "")
            described.setText(f"Descripción: {alt}" if alt else "Sin descripción: el lector de pantalla dirá "
                                                               + self.app.default_alt(k))

        def describe():
            if self.app.describe(k, win) is not None:
                show_alt()

        def change():
            if self.change_picture(k, win):
                self.files_written = False  # el EPUB del explorador lleva aún la de antes
                self.fill_files()
                win.close()
                self.show_file(path)

        def export():
            name = path.rsplit("/", 1)[-1]
            chosen = filedialog.asksaveasfilename(initialfile=name, filetypes=illustrations.IMAGE_TYPES, parent=win)
            target = chosen if Path(chosen).suffix else chosen + Path(name).suffix
            if chosen and qtk.confirm_name(chosen, target, win):
                Path(target).write_bytes(data)
                described.setText(f"Exportada en {target}")

        show_alt()
        column.addWidget(described)
        column.addLayout(_row(_button("Describir…", describe), _button("Cambiar…", change),
                              _button("Exportar…", export), 1))
        win.parts = {"described": described, "describe": describe, "change": change, "export": export}

    def files_go(self, item, opening=True):
        """Un clic en el archivo de un capítulo lo abre en la hoja; doble clic (opening) en otro, lo muestra."""
        path = item.data(0, Qt.ItemDataRole.UserRole)
        if path is None:
            if not opening:
                item.setExpanded(not item.isExpanded())
            return
        k = self.file_sections.get(path)
        section = next((s for s in self.sections if s[1] <= k < s[2]), None) if k is not None else None
        if section is not None:
            if section[1:3] != self.current:
                self.open_section(*section[1:3])
        elif opening:
            self.show_file(path)

    def image_block(self, path):
        """Bloque del libro de una imagen del EPUB: con un PDF por su nombre (img/b00012.jpg es el bloque 12), con
        un EPUB por el archivo del que se leyó (Block.ref). None si no es una ilustración del libro (portada,
        iconos)."""
        blocks = self.app.book.blocks
        if self.app.book.origin:
            return next((k for k, b in enumerate(blocks) if b.kind == "image" and b.ref == path), None)
        m = re.search(r"/img/b(\d{5})(?:_\d+)?\.\w+$", path)
        k = int(m[1]) if m else None
        return k if k is not None and k < len(blocks) and blocks[k].kind == "image" else None

    def show_file(self, path):
        """Un archivo del EPUB de solo lectura: el código con colores, la imagen con sus medidas o una muestra de la
        letra. Una ilustración del libro, además, se cambia, se describe o se exporta desde aquí. Una sola ventana:
        el mismo archivo trae al frente la abierta, otro la sustituye (varios dobles clics abrían varias)."""
        old = self.file_view
        if old is not None and shiboken6.isValid(old) and old.isVisible():
            if old.property("path") == path:
                old.raise_()
                old.activateWindow()
                return
            old.close()
        k = self.image_block(path)
        try:
            if path in self.separator_images:
                data = self.separator_images[path]
            else:
                with zipfile.ZipFile(self.app.book.origin or self.files_path) as z:
                    data = z.read(path)
            if k is not None and self.app.book.blocks[k].image:
                data = self.app.book.blocks[k].image  # la de ahora: cambiada, el EPUB de entrada aún tiene la vieja
        except Exception:
            sidefiles.log_error(traceback.format_exc())
            messagebox.showwarning("Explorador de archivos", f"No se pudo leer {path}.", parent=self.win)
            return
        win = Dialog(self.win)
        win.setWindowTitle(path.rsplit("/", 1)[-1])
        win.setProperty("path", path)
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        column = QVBoxLayout(win)
        size = _file_size(len(data))
        low = path.lower()
        picture = QPixmap()
        has_actions = False
        if low.endswith(faithful.FILE_GROUPS[2][1]) and not low.endswith(".svg") and picture.loadFromData(data):
            label = QLabel()
            label.setPixmap(picture.scaled(800, 480, Qt.AspectRatioMode.KeepAspectRatio,  # con sus botones cabe en 768
                                           Qt.TransformationMode.SmoothTransformation)
                            if picture.width() > 800 or picture.height() > 480 else picture)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column.addWidget(label, 1)
            column.addWidget(_label(f"{picture.width()} × {picture.height()} px · {size}", "muted"))
            if k is not None:
                self.image_actions(win, column, path, k, data)
                has_actions = True
        elif low.endswith(faithful.FILE_GROUPS[3][1]):
            font_id = QFontDatabase.addApplicationFontFromData(data)
            families = QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
            if font_id >= 0:  # solo mientras se ve: no se queda en las letras de la app
                win.destroyed.connect(lambda: QFontDatabase.removeApplicationFont(font_id))
            sample = QLabel("El veloz murciélago hindú comía feliz cardillo y kiwi.\n"
                            "¿ABCDEFGHIJKLMNÑOPQRSTUVWXYZ? ¡0123456789! «áéíóú»")
            if families:
                sample.setFont(QFont(families[0], 20))
            column.addWidget(sample, 1)
            column.addWidget(_label(f"{families[0] if families else 'Letra que no se puede mostrar'} · {size}",
                                    "muted"))
        elif low.endswith(".css"):
            overrides, whole = self.app.book.css_overrides, data.decode("utf-8", "replace")
            # Un PDF: la app rehace su hoja con Estilo, Letra y Perfil; lo propio va detrás (write_epub) y gana
            # sobre ella sin congelarla. Un EPUB de entrada: su hoja es suya, se sustituye entera
            layered = not self.app.book.origin
            code = editor.CssEdit(theme.code_colors(self.app.dark))
            reference = None
            if layered:
                original_css, current_css = "", overrides.get(path, "")  # «Restablecer»: sin CSS propio
                reference = editor.CssEdit(theme.code_colors(self.app.dark))
                reference.setPlainText(whole[:len(whole) - len(current_css)] if current_css
                                       and whole.endswith(current_css) else whole)
                reference.setReadOnly(True)
                halves = QSplitter(Qt.Orientation.Vertical)
                for caption, widget in (("CSS de la app: cambia con Estilo, Letra y Perfil (solo lectura)", reference),
                                        ("Tu CSS: va detrás del de la app y gana sobre él", code)):
                    half = QWidget()
                    half_column = QVBoxLayout(half)
                    half_column.setContentsMargins(0, 0, 0, 0)
                    half_column.addWidget(_label(caption, "muted"))
                    half_column.addWidget(widget, 1)
                    halves.addWidget(half)
                column.addWidget(halves, 1)
            else:
                original_css = whole
                current_css = overrides.get(path, original_css)
                column.addWidget(code, 1)
            code.setPlainText(current_css)
            css_errors = []
            status_btn = _button(f"{theme.ICONS['ok']} CSS válido",
                                 lambda: css_errors and code.goto_line(css_errors[0][0]), "ok")
            status_btn.setFlat(True)

            def check_css():
                css_errors[:] = editor.validate_css(code.toPlainText())
                code.set_errors(css_errors)
                if css_errors:
                    n = len(css_errors)
                    first = css_errors[0][1]
                    label = first if n == 1 else f"{convert.counted(n, 'aviso')} — {first}"
                    status_btn.setText(f"{theme.ICONS['warn']} {label}")
                    status_btn.setObjectName("warn")
                else:
                    status_btn.setText(f"{theme.ICONS['ok']} CSS válido")
                    status_btn.setObjectName("ok")
                status_btn.style().unpolish(status_btn)
                status_btn.style().polish(status_btn)

            def do_format():
                formatted = editor.format_css(code.toPlainText())
                if formatted != code.toPlainText():
                    cursor = code.textCursor()
                    cursor.select(QTextCursor.SelectionType.Document)
                    cursor.insertText(formatted)
                check_css()

            def do_reset():
                if code.toPlainText() != original_css:
                    cursor = code.textCursor()
                    cursor.select(QTextCursor.SelectionType.Document)
                    cursor.insertText(original_css)
                check_css()

            def do_save():
                text = code.toPlainText()
                errs = editor.validate_css(text)
                if errs:
                    msg = "\n".join(m for _, m in errs[:5])
                    if not messagebox.askyesno("CSS con avisos", f"Se encontraron avisos en {path}:\n\n{msg}\n\n"
                                               "¿Guardar este CSS de todos modos?", parent=win):
                        code.goto_line(errs[0][0])
                        return
                if text == original_css:
                    overrides.pop(path, None)
                else:
                    overrides[path] = text
                self.files_written = False
                self.code.classes = self.book_classes()
                self.app.save_review()
                if self.web_shown():
                    self.draw_web()
                self.app.update_preview()
                win.close()

            val_timer = QTimer(win)
            val_timer.setSingleShot(True)
            val_timer.timeout.connect(check_css)
            code.textChanged.connect(lambda: val_timer.start(180))
            fmt_btn = _button("Formatear", do_format)
            reset_btn = _button("Restablecer", do_reset)
            reset_btn.setToolTip("Vacía tu CSS: queda solo el de la app" if layered else "Vuelve al CSS original del libro")
            save_btn = _button("Guardar", do_save, "primary")
            cancel_btn = _button("Cancelar", win.close)
            column.addLayout(_row(status_btn, 1, fmt_btn, reset_btn))
            column.addWidget(_label(f"{path} · {size}", "muted"))
            column.addLayout(_row(1, save_btn, cancel_btn))
            check_css()
            win.resize(900, 650)
            win.parts = {"code": code, "status": status_btn, "format": fmt_btn, "reset": reset_btn,
                         "save": save_btn, "cancel": cancel_btn, "check": check_css, "reference": reference}
            win.show()
            self.file_view = win
            return
        else:
            text = data.decode("utf-8", "replace")
            code = editor.CodeEdit(theme.code_colors(self.app.dark))
            code.setPlainText(text)
            code.setReadOnly(True)
            column.addWidget(code, 1)
            if low.endswith((".xhtml", ".html", ".xml", ".opf", ".ncx", ".svg")):
                xml_errors = editor.validate_xml(text)
                code.set_errors(xml_errors)
                if xml_errors:
                    status_btn = _button(f"{theme.ICONS['warn']} {xml_errors[0][1]}",
                                         lambda: code.goto_line(xml_errors[0][0]), "warn")
                else:
                    status_btn = _button(f"{theme.ICONS['ok']} XML válido", lambda: None, "ok")
                status_btn.setFlat(True)
                column.addLayout(_row(status_btn, 1))
                win.parts = {"code": code, "status": status_btn}
            column.addWidget(_label(f"{path} · {size} · solo lectura", "muted"))
            win.resize(900, 650)
        column.addLayout(_row(1, _button("Cerrar", win.close, None if has_actions else "primary")))
        win.show()
        self.file_view = win

    def show_counts(self):
        """Recuentos de Cambios y Avisos en la cinta y en la primera línea de su menú."""
        changed, issues = getattr(self, "counts", (0, 0))
        self.changes_menu.actions()[0].setText(convert.counted(changed, "párrafo cambiado", "párrafos cambiados"))
        self.issues_menu.actions()[0].setText(convert.counted(issues, "aviso", "avisos") + " en este capítulo")
        self.changes_btn.setText(f"Cambios ({changed})" if changed else "Cambios")
        self.issues_btn.setText(f"Avisos ({issues})" if issues else "Avisos")

    def goto_block(self, block):
        cursor = self.sheet.textCursor()
        cursor.setPosition(block.position())
        self.sheet.setTextCursor(cursor)
        self.sheet.ensureCursorVisible()
        if self.web_on:
            self.web.call("goHome", self.web_index(block))

    def next_change(self):
        """F7: el siguiente párrafo cambiado del capítulo (vuelve al principio al acabar)."""
        if self.web_on:
            self.web.call("next", "change", done=lambda found: found or self.tell("Sin más cambios en este capítulo"))
            return
        changed = self.sheet.changed_blocks()
        if not changed:
            self.tell("Sin cambios en este capítulo")
            return
        here = self.sheet.textCursor().block().blockNumber()
        self.goto_block(next((b for b in changed if b.blockNumber() > here), changed[0]))

    def restore_current(self):
        block = self.sheet.textCursor().block()
        if not self.sheet.can_restore(block, self.loaded()):
            self.tell("Este párrafo no tiene cambios, o se partió o unió: usa Deshacer (Ctrl+Z)")
            QApplication.beep()
            return
        self.sheet.restore(block)
        self.tell("Párrafo devuelto a su texto original · Ctrl+Z para deshacer")

    def next_issue(self):
        """F8: el siguiente aviso desde el cursor, también en los capítulos siguientes, con su barra. En la hoja web,
        el siguiente pintado; al acabar el capítulo, sigue en la hoja con el de los siguientes."""
        if self.web_on:
            self.web.call("next", "issue", done=lambda found: found or self.flush_web(
                lambda: (self.web_done(), self.next_issue())))
            return
        here = self.sheet.textCursor().block()
        block = here.next()
        while block.isValid():
            if self.block_issue(block):
                return self.show_issue(block)
            block = block.next()
        order = [s[1:3] for s in self.sections]
        row = order.index(self.current) if self.current in order else 0
        for step in range(1, len(order) + 1):
            start, end = order[(row + step) % len(order)]
            if not any(start <= k < end for k in self.issues):
                continue
            self.open_section(start, end)
            block = self.sheet.document().firstBlock()
            while block.isValid():
                if self.block_issue(block):
                    return self.show_issue(block)
                block = block.next()
        self.issue_frame.hide()
        self.tell("No quedan avisos sin arreglar")

    def goto_issue(self, issue):
        """Va al aviso del informe de calidad: su capítulo, su párrafo y su trozo. Si el párrafo ya se cambió en el
        editor, el aviso ya no vale: solo se va al párrafo."""
        k = issue.block
        bounds = next((s[1:3] for s in self.sections if s[1] <= k < s[2]), None)
        if bounds and bounds != self.current:
            self.open_section(*bounds)
        block = self.sheet.document().firstBlock()
        while block.isValid() and editor.source_of(block) != k:
            block = block.next()
        if not block.isValid():
            return False
        same = next((i for i in self.block_issues(block) if (i.kind, i.span, i.text) == (issue.kind, issue.span, issue.text)),
                    None)
        if same:
            self.show_issue(block, same)
        else:
            self.goto_block(block)
            self.tell("Este párrafo cambió desde el informe: revísalo a mano")
        return True

    def show_issue(self, block, issue=None):
        """El aviso del párrafo (o issue) con su barra y el trozo exacto elegido, como un resultado de Buscar."""
        issue = self.shown_issue = issue or self.block_issue(block)
        start, end = self.issue_range(block, issue)
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + end)
        cursor.setPosition(block.position() + start, QTextCursor.MoveMode.KeepAnchor)  # el cursor, al principio
        self.sheet.setTextCursor(cursor)
        self.sheet.ensureCursorVisible()
        self.hide_bars()
        self.issue_title.setText(f"● {issue.level} · {issue.title}")
        # los de texto, no los del subrayado: el naranja de «Revisar» se leía a 3:1
        self.issue_title.setStyleSheet(f"color: {theme.level_colors(self.app.dark)[issue.level]};")
        self.issue_text.setText(f"{issue.problem}\nSolución: {issue.solution}")
        self.issue_fix.setEnabled(issue.edit is not None)
        self.issue_frame.show()
        self.sheet.setFocus()

    def fix_issue(self, issue=None, go_next=True):
        """«Arreglar»: el cambio del aviso, en la hoja (un paso de deshacer); desde la barra, luego el siguiente."""
        issue = issue or self.shown_issue
        if not issue or not issue.edit or not self.sheet.replace_sources(*issue.edit):
            QApplication.beep()
            return
        self.refresh_marks()
        self.tell("Aviso arreglado · Ctrl+Z para deshacer")
        if go_next:
            self.next_issue()

    @staticmethod
    def fix_preview(issue):
        """El texto con el arreglo, alrededor de lo que cambia: «…estoy seguro de que se…»."""
        after = re.sub(r"\s+", " ", convert.TAGS.sub("", issue.edit[2]))
        start = issue.span[0] if issue.span else 0
        left = max(0, after.rfind(" ", 0, max(start - 12, 0)) + 1)
        right = after.find(" ", min(start + 36, len(after)))
        right = len(after) if right < 0 else right
        return ("…" if left else "") + after[left:right].strip() + ("…" if right < len(after) else "")

    def ignore_issue(self, issue):
        """«Ignorar este aviso»: como en el informe de calidad, se recuerda en la revisión. Un comentario se quita."""
        key = _issue_key(issue)
        if issue.kind == "comment":
            self.app.remove_comment(issue)
        elif key not in self.app.ignored:
            self.app.ignored.append(key)
            self.app.update_quality()
        self.drop_issues(issue.block, lambda i: i is issue)
        if self.shown_issue is issue:
            self.issue_frame.hide()
        self.refresh_marks()
        self.tell("Comentario quitado" if issue.kind == "comment" else "Aviso ignorado: no vuelve a salir en este libro")

    def drop_issues(self, k, which):
        """Quita de los avisos del párrafo k los que cumplen which."""
        left = [i for i in self.issues.get(k, []) if not which(i)]
        if left:
            self.issues[k] = left
        else:
            self.issues.pop(k, None)

    def edit_comment(self, block):
        """Clic derecho → «Comentario…»: pone, cambia o (vacío) quita el comentario del párrafo."""
        k = editor.source_of(block)
        old = next((i for i in self.issues.get(k, []) if i.kind == "comment"), None)
        note = _ask_note(self.win, old.problem if old else "")
        if note is None or k is None:
            return
        self.app.set_comment(k, note)
        self.drop_issues(k, lambda i: i.kind == "comment")
        for issue in self.app.comment_issues():
            if issue.block == k:
                self.issues.setdefault(k, []).append(issue)
        self.refresh_marks()
        self.tell("Comentario guardado" if note.strip() else "Comentario quitado")

    # Símbolos, revisado, cifras
    def fix_typography(self):
        n = self.sheet.fix_typography()
        self.tell(f"Tipografía corregida en {convert.counted(n, 'párrafo')} · Ctrl+Z para deshacer" if n
                          else "La tipografía ya estaba bien")

    def update_review(self):
        """Botón ✓ de la cinta: marcado si el capítulo de ahora está revisado, con la cuenta («✓ 3/25»)."""
        if not shiboken6.isValid(self.review_btn):
            return
        done, total = self.app.update_reviewed()
        item = str(self.current[0]) if self.current else ""
        self.review_btn.setText("✓" if self.ribbon_level >= 3 else f"✓ Revisado · {done}/{total}")
        self.review_btn.setToolTip(f"Capítulos revisados: {done} de {total}. Marca este como revisado y pasa al "
                                   "siguiente sin revisar (Ctrl+Intro)")
        self.review_btn.setChecked(bool(item and self.app.tree.exists(item) and self.app.tree.set(item, "ok")))

    def toggle_reviewed(self):
        """Ctrl+Intro: marca el capítulo como revisado (la ✓ de la lista, al momento) y abre el siguiente sin
        revisar; si ya lo estaba, lo desmarca."""
        tree, item = self.app.tree, str(self.current[0])
        if not tree.exists(item) or tree.set(item, "inc") != ON:
            self.tell("Solo los capítulos se marcan como revisados")
            QApplication.beep()
            self.update_review()
            return
        mark = "" if tree.set(item, "ok") else "✓"
        # marcar es dar el capítulo por terminado: un clic o un Ctrl+Intro sin querer no lo hace
        if mark and not messagebox.askyesno(
                "Marcar como revisado", f"¿Diste por terminado «{tree.set(item, 'title')}»?\n\nSe marcará como "
                "revisado (✓ en la lista) y se abrirá el siguiente capítulo sin revisar.", parent=self.win):
            self.update_review()
            return
        tree.set(item, "ok", mark)
        done, total = self.app.update_reviewed()
        row = next((n for n, s in enumerate(self.sections) if s[1:3] == self.current), 0)
        following = next((s for s in self.sections[row + 1:] if tree.exists(str(s[1]))
                          and tree.set(str(s[1]), "inc") == ON and not tree.set(str(s[1]), "ok")), None)
        if mark:  # desmarcar no resta: el trabajo de revisarlo ya se hizo
            _log_work(self.app.work, datetime.now().date().isoformat(), reviewed=1)
        if mark and following:
            self.open_section(*following[1:3])
        self.update_review()
        self.tell(f"Capítulos revisados: {done} de {total}" if mark else "Capítulo sin marcar como revisado")

    def show_stats(self):
        """Cifras del capítulo, de la selección y del libro: palabras, párrafos, minutos y diálogo."""
        def texts(doc):
            found, block = [], doc.firstBlock()
            while block.isValid():
                if editor._is_text(block):
                    found.append(block.text())
                block = block.next()
            return found

        book = []
        for _, start, end, _ in self.sections:
            if (start, end) in self.pages:
                book += texts(self.pages[(start, end)]["doc"])
            else:
                book += [convert._plain(b) for b in self.app.book.blocks[start:end] if b.kind == "p"]
        here, whole = convert.text_stats(texts(self.sheet.document())), convert.text_stats(book)
        selected = self.sheet.textCursor().selectedText().replace(" ", " ")
        number = lambda n: f"{n:,}".replace(",", ".")
        win = Dialog(self.win)
        win.setWindowTitle("Estadísticas")
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        column = QVBoxLayout(win)
        grid = QGridLayout()
        rows = [("", "Este capítulo", "Libro"),
                ("Palabras", number(here["words"]), number(whole["words"])),
                ("Párrafos", number(here["paragraphs"]), number(whole["paragraphs"])),
                ("Minutos de lectura", number(here["minutes"]), number(whole["minutes"])),
                ("Diálogo", f"{here['dialog']} %", f"{whole['dialog']} %"),
                ("Narración", f"{100 - here['dialog']} %" if here["words"] else "0 %",
                 f"{100 - whole['dialog']} %" if whole["words"] else "0 %")]
        for r, row in enumerate(rows):
            for c, text in enumerate(row):
                label = _label(text, "muted" if r == 0 or c == 0 else None)
                if c:
                    label.setAlignment(Qt.AlignmentFlag.AlignRight)
                grid.addWidget(label, r, c)
        grid.setHorizontalSpacing(24)
        column.addLayout(grid)
        # Tu trabajo: lo guardado de días anteriores y esta sesión, aunque aún no se haya aceptado
        work = copy.deepcopy(self.app.work)
        _log_work(work, datetime.now().date().isoformat(), paragraphs=self.changed_count(),
                  minutes=(time.monotonic() - self.opened) / 60)
        mine = QGridLayout()
        for c, text in enumerate(("Tu trabajo", "Tiempo", "Párrafos cambiados", "Capítulos revisados")):
            mine.addWidget(_label(text, "muted"), 0, c)
        for r, (label, minutes, paragraphs, reviewed) in enumerate(_work_summary(
                work, datetime.now().date().isoformat()), 1):
            for c, text in enumerate((label, _duration(minutes), number(round(paragraphs)), number(round(reviewed)))):
                cell = _label(text, "muted" if c == 0 else None)
                if c:
                    cell.setAlignment(Qt.AlignmentFlag.AlignRight)
                mine.addWidget(cell, r, c)
        mine.setHorizontalSpacing(24)
        column.addSpacing(12)
        column.addLayout(mine)
        chapters = sum(1 for s in self.sections if s[0] != FRONT)
        extra = f"{convert.counted(chapters, 'capítulo')} en el libro"
        if selected.strip():
            extra += f" · selección: {convert.counted(convert.word_count(selected), 'palabra')}"
        column.addWidget(_label(extra, "muted"))
        column.addLayout(_row(1, _button("Cerrar", win.close, "primary")))
        win.show()
        self.stats_window = win

    def all_changes(self):
        """[(título, inicio, fin, [(antes, después, línea de la hoja)])] de cada capítulo cambiado: lo escrito sin
        aceptar y lo aceptado antes en esta sesión (editor_history), frente a como estaba al principio."""
        history, found = self.app.editor_history, []
        for title, start, end, _ in self.sections:
            page = self.pages.get((start, end))
            if start < 0 or (page is None and not history):
                continue
            loaded = [line for _, line in (page["lines"] if page else self.section_lines(start, end)[0])]
            now = [line for line in self.sheet.dumped(page["doc"]).split("\n\n") if line.strip()] if page else loaded
            here = "\n\n".join(loaded)
            entry = history_entry(history, here)
            old = [line for line in (entry[2] if entry else here).split("\n\n") if line.strip()]
            diffs = []
            for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, now, autojunk=False).get_opcodes():
                if op == "replace" and i2 - i1 == j2 - j1:  # párrafos seguidos cambiados: uno a uno
                    diffs += [(old[i1 + n], now[j1 + n], j1 + n) for n in range(i2 - i1)]
                elif op != "equal":
                    diffs.append(("\n".join(old[i1:i2]), "\n".join(now[j1:j2]), j1))
            if diffs:
                found.append((title, start, end, diffs))
        return found

    def show_all_changes(self, flushed=False):
        """Revisar → Cambios → «Ver todos los cambios»: cada párrafo cambiado del libro, antes y ahora lado a lado
        como GitHub, por capítulos; su número lleva la hoja a él. La ventana se queda abierta mientras se revisa."""
        if self.web_on and not flushed:
            self.flush_web(lambda: self.show_all_changes(True))
            return
        found = self.all_changes()
        if not found:
            self.tell("Sin cambios en el libro desde que se abrió")
            return
        colors = theme.mark_colors(self.app.dark)
        base = QApplication.palette().color(QPalette.ColorRole.Base)

        def solid(key):  # el rich text de Qt no mezcla la transparencia: el color ya mezclado con el fondo
            c = QColor(colors[key])
            k = c.alphaF()
            return QColor(*(round(getattr(c, n)() * k + getattr(base, n)() * (1 - k))
                            for n in ("red", "green", "blue"))).name()
        tint = {"old": solid("removed"), "new": solid("added")}

        def side(text, tag, line):
            return (f'<td width="4%" align="right" bgcolor="{line}">{tag}</td>'
                    f'<td width="46%" bgcolor="{line}">{text}</td>')
        parts, count = [], 0
        for title, start, end, diffs in found:
            parts.append(f"<h3>{html.escape(title)} <span style='font-weight:normal'>· "
                         f"{convert.counted(len(diffs), 'cambio')}</span></h3>"
                         '<table width="100%" cellspacing="0" cellpadding="4">')
            for before, after, line in diffs:
                count += 1
                pieces = versions.word_diff(editor.plain_line(before), editor.plain_line(after))
                old = "".join(f'<span style="background-color:{tint[tag]}">{html.escape(t)}</span>' if tag
                              else html.escape(t) for t, tag in pieces if tag != "new")
                new = "".join(f'<span style="background-color:{tint[tag]}">{html.escape(t)}</span>' if tag
                              else html.escape(t) for t, tag in pieces if tag != "old")
                go = f'<a href="{start}-{end}-{line}">{line + 1}</a>'  # el n.º del párrafo, como GitHub: lleva a él
                parts.append("<tr>" + (side(old, "−", solid("removed_line")) if before else side("", "", base.name()))
                             + (side(new, go, solid("added_line")) if after else side("", go, base.name())) + "</tr>"
                             '<tr><td colspan="4" style="font-size:2px">&nbsp;</td></tr>')
            parts.append("</table>")
        if getattr(self, "changes_window", None) is not None and shiboken6.isValid(self.changes_window):
            self.changes_window.close()
        win = Dialog(self.win)
        win.setWindowTitle("Todos los cambios")
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        column = QVBoxLayout(win)
        column.addWidget(_label(f"{convert.counted(count, 'cambio')} en {convert.counted(len(found), 'capítulo')}: "
                                "antes a la izquierda y ahora a la derecha, como GitHub (lo quitado en rojo y lo "
                                "puesto en verde), también lo aceptado antes; el número lleva al párrafo", "muted"))
        view = QTextBrowser()
        view.setOpenLinks(False)
        view.setHtml("".join(parts))
        view.anchorClicked.connect(lambda url: self.goto_change(*map(int, url.toString().split("-"))))
        column.addWidget(view, 1)
        column.addLayout(_row(1, _button("Cerrar", win.close, "primary")))
        win.resize(900, 560)
        win.show()
        self.changes_window = win

    def goto_change(self, start, end, line):
        """«Ir» de «Todos los cambios»: el capítulo y el párrafo n.º line de su hoja."""
        if self.web_on:
            self.flush_web(lambda: (self.web_done(), self.goto_change(start, end, line)))
            return
        if (start, end) != self.current:
            self.open_section(start, end)
        self.sheet.setTextCursor(QTextCursor(self.web_block(line)))
        self.sheet.ensureCursorVisible()
        self.win.activateWindow()
        self.sheet.setFocus()

    # Buscar: opciones, búsquedas guardadas y todos los resultados
    def find_options(self):
        return self.whole_box.isChecked(), self.case_box.isChecked(), self.regex_box.isChecked()

    @staticmethod
    def compile_search(term, whole, case, regex):
        """Expresión regular compilada para una búsqueda (de la barra o guardada). Lanza re.error si no vale."""
        raw = term if regex else re.escape(term)
        return re.compile(rf"(?<!\w)(?:{raw})(?!\w)" if whole else raw, 0 if case else re.I)

    @staticmethod
    def check_search(term, replace, whole, case, regex):
        """(error, en_reemplazo) de una búsqueda con regex, o ("", False) si vale."""
        if not regex or not term:
            return "", False
        try:
            pattern = TextEditor.compile_search(term, whole, case, regex)
        except re.error as e:
            why = next((text for start, text in REGEX_ERRORS if e.msg.startswith(start)), "revísala")
            return f"Expresión no válida: {why} (carácter {(e.pos or 0) + 1})", False
        try:  # «\2» sin segundo grupo: al reemplazar, m.expand reventaba en «Algo falló»
            pattern.sub(replace, "")
        except re.error as e:
            why = next((text for start, text in REGEX_ERRORS if e.msg.startswith(start)), "revísalo")
            return f"Reemplazo no válido: {why} (carácter {(e.pos or 0) + 1})", True
        except IndexError:  # «\g<nombre>» sin ese grupo: re no lo da como re.error
            return "Reemplazo no válido: ese grupo «\\g<…>» no existe en la expresión", True
        return "", False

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
        here, counts, batch = self.current, [0] * len(compiled), []
        for _, start, end, _ in self.sections:
            if start < 0:  # «Contenido» refleja títulos que ya están en sus capítulos
                continue
            text = self.searchable(start, end)
            if not any(pat.search(text) for _, pat in compiled):
                continue
            self.open_section(start, end)
            # Todas las búsquedas del capítulo dentro de un solo bloque de edición: Ctrl+Z las deshace de una vez
            edit = QTextCursor(self.sheet.document())
            self._batch_undo = batch
            edit.beginEditBlock()
            try:
                for i, (entry, _) in enumerate(compiled):
                    counts[i] += self.sheet.replace_all(entry["find"], entry["replace"],
                                                        entry["whole"], entry["case"], entry["regex"])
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
        self.tell(f"Búsquedas aplicadas ({convert.counted(total, 'reemplazo')}): {details}")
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

    # Ortografía en vivo
    def send_words(self, text="", words=None):
        """Manda al proceso de ortografía las palabras de text (o words, ya elegidas) que aún no revisó."""
        if words is None:
            skip = convert.spell_skip(self.app.words)
            words = {w for w in convert.spell_words(text) if convert.spell_candidate(w, skip)}
        new = words - self.checked
        if new and self.spell:
            self.checked |= new
            try:
                self.spell[0].put(("check", sorted(new)))
            except (OSError, ValueError):
                self.spell = None

    def check_new_words(self):
        if self.spell and shiboken6.isValid(self.sheet):
            self.send_words(self.sheet.document().toPlainText())

    def poll_spelling(self):
        """Respuestas del proceso de ortografía: palabras que no están (se subrayan y se piden sus
        sugerencias, primero las del capítulo de ahora) y sugerencias. Si el proceso muere, se deja estar."""
        if not self.spell or not shiboken6.isValid(self.sheet):
            return
        requests, replies, proc = self.spell
        new = set()
        while True:
            try:
                reply = replies.get_nowait()
            except queue.Empty:
                break
            except (OSError, ValueError, EOFError):
                self.spell = None
                return
            if reply[0] == "unknown":
                new |= set(reply[1]) - self.unknown
            elif reply[0] == "suggestions":
                self.suggestions[reply[1]] = reply[2]
                self.show_late_suggestions(reply[1])
        if new:
            self.unknown |= new
            self.request_suggestions()
            self.update_unknown(new)
        if proc.is_alive():
            qtk.after(300, self.poll_spelling)
        else:
            self.spell = None

    def request_suggestions(self, first=None):
        """Pide las sugerencias de las palabras subrayadas del capítulo de ahora (las de todo el libro serían
        cientos, ~1 s cada una); first, la del clic derecho, antes que ninguna."""
        if not self.spell or not shiboken6.isValid(self.sheet):
            return
        pending = self.unknown - self.ignored_words - set(self.suggestions)
        # En orden de lectura y pocas: con un libro sin traducir son miles, y una expresión regular por palabra
        # congelaba la ventana 10 s (Eminence 7). Las demás se piden con el clic derecho («first»)
        here = convert.spell_words(self.sheet.document().toPlainText())
        ahead = list(dict.fromkeys(w for w in here if w in pending))[:SUGGEST_AHEAD]
        try:
            if first:
                self.suggestions.setdefault(first, None)
                self.spell[0].put(("first", first))
            for word in ahead:
                self.suggestions[word] = None  # None: pedida, aún sin respuesta
                self.spell[0].put(("suggest", word))
        except (OSError, ValueError):
            self.spell = None

    def show_late_suggestions(self, word):
        """Si el menú del clic derecho espera las sugerencias de word, las pone en él sin cerrarlo."""
        menu, wait = getattr(self, "context", None), getattr(self, "context_wait", None)
        if (not wait or getattr(self, "context_word", None) != word or not shiboken6.isValid(menu)
                or not menu.isVisible()):
            return
        for suggestion in self.suggestions[word] or ():
            action = QAction(suggestion, menu)
            action.triggered.connect(lambda _=False, s=suggestion: self.web.call("replaceWord", s)
                                     if self.context_cursor is None else self.replace_word(self.context_cursor, s))
            font = action.font()
            font.setBold(True)
            action.setFont(font)
            menu.insertAction(wait, action)
        if self.suggestions[word]:
            menu.removeAction(wait)
        else:
            wait.setText("Sin sugerencias")
        self.context_wait = None

    def update_unknown(self, changed=None):
        """Subraya en todas las hojas visitadas las palabras que no están, menos las ignoradas; changed: las
        que cambiaron (solo se repintan sus párrafos)."""
        shown = self.unknown - self.ignored_words
        self.sheet.unknown = shown  # las hojas que se carguen después
        for page in self.pages.values():
            page["look"].set_unknown(shown, changed)
        if getattr(self, "web_on", False):
            self.web.call("setSpell", json.dumps(sorted(w.lower() for w in shown)))

    def ignore_word(self, word):
        self.ignored_words.add(word)
        self.update_unknown({word})

    def add_word(self, word):
        """Al diccionario de la serie (el de «Ortografía…»): no se vuelve a marcar en ningún tomo."""
        if word not in self.app.words:
            self.app.words.append(word)
        self.ignore_word(word)
        self.tell(f"«{word}» añadida al diccionario de la serie")

    def context_menu(self, pos):
        """Clic derecho en la hoja, en español: sugerencias de la falta o el aviso subrayado ahí, volver al
        original y editar. Solo con el derecho: con el izquierdo el menú no dejaba poner el cursor ni elegir
        texto."""
        sheet = self.sheet
        here = sheet.cursorForPosition(pos)
        current = sheet.textCursor()
        if not (current.hasSelection() and current.selectionStart() <= here.position() <= current.selectionEnd()):
            sheet.setTextCursor(here)  # como Word: el clic fuera de la selección pone ahí el cursor
        if getattr(self, "context", None) is not None and shiboken6.isValid(self.context):
            self.context.deleteLater()  # el del clic anterior, ya cerrado: si no, quedaba uno vivo por clic
        self.context = self.mark_menu(pos)
        self.context.popup(sheet.viewport().mapToGlobal(pos))

    def mark_menu(self, pos):
        """Menú de lo que hay en pos: sugerencias de la palabra subrayada (o ignorarla, añadirla al diccionario),
        cada aviso subrayado ahí con su explicación, arreglo e ignorar, volver al original y deshacer, cortar,
        copiar, pegar."""
        sheet, doc = self.sheet, self.sheet.document()
        here = sheet.cursorForPosition(pos)
        word_cursor = QTextCursor(here)
        word_cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        word = word_cursor.selectedText()
        menu = QMenu(sheet)
        self.context_word, self.context_cursor, self.context_wait = word, word_cursor, None
        if word and word in self.unknown - self.ignored_words:
            suggestions = self.suggestions.get(word)
            if suggestions is None:
                self.request_suggestions(first=word)
            for suggestion in suggestions or ():
                action = menu.addAction(suggestion, lambda s=suggestion: self.replace_word(word_cursor, s))
                font = action.font()
                font.setBold(True)
                action.setFont(font)
            if not suggestions:
                wait = menu.addAction("Buscando sugerencias…" if suggestions is None else "Sin sugerencias")
                wait.setEnabled(False)
                self.context_wait = wait if suggestions is None else None
            menu.addAction("Ignorar", lambda: self.ignore_word(word))
            menu.addAction("Añadir al diccionario de la serie", lambda: self.add_word(word))
            menu.addSeparator()
        note = sheet.note_at(here.position())
        if note:  # una nota: editarla o quitarla sin tocar «[Nota: …]» a mano
            menu.addAction("Editar nota…", lambda: self.note_dialog(note))
            menu.addAction("Quitar nota", lambda: self.on_sheet(lambda: self.sheet.set_note("", note[:2])))
            menu.addSeparator()
        tbl = sheet.table_at(here.block())
        if tbl:  # tabla de la hoja: editarla visualmente o quitarla entera
            menu.addAction("Editar tabla…", lambda t=tbl: self.table_dialog(t))
            menu.addAction("Quitar tabla", lambda r=tbl[:2]: self.on_sheet(lambda: self.sheet.delete_table(r)))
            menu.addSeparator()
        block = here.block()
        for name in editor.objects_of(block):
            if name.startswith("Ilustración "):
                k = int(name.split()[1])
                menu.addAction("Cambiar ilustración…", lambda k=k: self.change_picture(k)).setToolTip(
                    "Para moverla, córtala (Ctrl+X) y pégala donde vaya")
                menu.addSeparator()
        offset = here.position() - block.position()
        colors = theme.level_colors(self.app.dark)  # de texto: el naranja del subrayado se leía a 3:1
        for issue in self.block_issues(block):
            start, end = self.issue_range(block, issue)
            if not start <= offset <= end:  # como Word: lo subrayado donde se pulsa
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
                               lambda i=issue: self.fix_issue(i, go_next=False))
            menu.addAction("Quitar comentario" if issue.kind == "comment" else "Ignorar este aviso",
                           lambda i=issue: self.ignore_issue(i))
            menu.addAction("Aviso siguiente\tF8", self.next_issue)
            menu.addSeparator()
        k = editor.source_of(block)  # solo párrafos de texto del libro: un subtítulo («Parte 1») no lleva comentario
        if k is not None and editor._is_text(block) and self.app.book.blocks[k].kind == "p":
            has = any(i.kind == "comment" for i in self.block_issues(block))
            menu.addAction("Cambiar comentario…" if has else "Comentario…", lambda: self.edit_comment(block))
        if not note and not editor.objects_of(block):  # nota nueva donde se hizo clic, escrita en un cuadro
            menu.addAction("Insertar nota aquí…", lambda: (sheet.textCursor().hasSelection() or sheet.setTextCursor(here),
                                                         self.note_dialog()))
        if sheet.can_restore(block, self.loaded()):
            menu.addAction("Volver al original", lambda: (sheet.setTextCursor(QTextCursor(block)), self.restore_current()))
        # Sinónimos de una palabra bien escrita, tras los avisos: como en Word, lo que hay que arreglar va primero
        if word and word.isalpha() and word not in self.unknown - self.ignored_words and self.app.spanish():
            found = editor.synonyms(word)
            if found:
                sub = menu.addMenu("Sinónimos")
                for synonym in found:
                    shown = editor.match_case(word, synonym)
                    sub.addAction(shown, lambda s=shown: self.replace_word(word_cursor, s))
        if menu.actions() and not menu.actions()[-1].isSeparator():
            menu.addSeparator()
        selection = sheet.textCursor().hasSelection()
        for item in (("Deshacer", sheet.undo, doc.isUndoAvailable()), ("Rehacer", sheet.redo, doc.isRedoAvailable()),
                     None, ("Cortar", sheet.cut, selection), ("Copiar", sheet.copy, selection),
                     ("Pegar", sheet.paste, sheet.canPaste()), None, ("Seleccionar todo", sheet.selectAll, True)):
            if item is None:
                menu.addSeparator()
            else:
                menu.addAction(item[0], item[1]).setEnabled(item[2])
        return menu

    def insert_image(self):
        """Imagen de un archivo tras el párrafo del cursor: al aceptar, una ilustración nueva del libro."""
        path = filedialog.askopenfilename(filetypes=illustrations.IMAGE_TYPES, parent=self.win)
        if not path:
            return
        try:
            self.sheet.insert_picture(convert.load_cover(path))
        except ValueError as e:
            messagebox.showerror("Error", str(e), parent=self.win)

    def page_as_image(self):
        """La página del original que muestra el panel, como imagen tras el párrafo del cursor: créditos, saludos
        del grupo o carteles que como texto se pierden. El texto de esa página se queda: se borra a mano si sobra."""
        doc = self.app.pdf_doc
        if not doc or not 0 <= self.page < doc.page_count:
            messagebox.showinfo("Página como imagen", "No hay ninguna página del original a la vista.", parent=self.win)
            return
        page = doc[self.page]
        zoom = min(4.0, 1600 / max(page.rect.width, page.rect.height))  # lado mayor ~1600 px, como «Reducir imágenes»
        data = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("jpg", jpg_quality=88)
        self.sheet.insert_picture(data)
        self.tell(f"Página {self.page + 1} del original insertada como imagen")

    def change_picture(self, k, parent=None):
        """Cambia la ilustración del bloque k por un archivo (App.replace_image) y la hoja la muestra ya. True si
        cambió."""
        if not self.app.replace_image(k, parent=parent or self.win):
            return False
        pictures = self.pictures(k, k + 1)
        if k in pictures:
            self.sheet.refresh_picture(k, pictures[k])
        self.drawn = None
        self.draw_source()
        return True

    def replace_word(self, cursor, new):
        cursor.beginEditBlock()
        cursor.insertText(new, cursor.charFormat())
        cursor.endEditBlock()

    def maximize(self):
        """A pantalla completa y la barra divisoria en el medio (con el tamaño ya maximizado)."""
        if shiboken6.isValid(self.win) and self.win.isVisible():
            self.win.showMaximized()
            qtk.after(0, self.center)

    def center(self):
        """Barra divisoria al medio y el párrafo del cursor a la vista."""
        if shiboken6.isValid(self.split):
            self.split.setSizes([240, 240, 10 ** 4, 10 ** 4])  # navegación y archivos (si se ven), hoja y PDF a medias
            self.sheet.ensureCursorVisible()

    def do(self, name, *args):
        """Una acción de la cinta en la hoja a la vista: la de Qt o la web (WEB_ACTIONS); lo que la web aún no hace
        se dice en la barra de abajo."""
        if self.leaving is not None:
            # recién pulsada la hoja, aún llega lo de la web: a Chromium, un Ctrl+Z no llegaba a la hoja o volvía tarde
            # y deshacía fuera de orden
            self.leaving.append((name, args))
            return None
        if self.code.isVisible() and name in ("undo", "redo") and not self.web_on:  # el deshacer del código
            done = getattr(self.code, name)()
            # con el foco en el botón, textChanged no lo pasaba a la hoja: lo deshecho seguía en ella
            self.later("codelive", 30, self.apply_code_live)
            return done
        if name in ("undo", "redo") and not self.web_on and self.book_wide():
            return self.book_step(name == "redo")
        if not self.web_on:
            return getattr(self.sheet, name)(*args)
        call = self.web.call
        actions = {
            "toggle_bold": lambda: call("cmd", "bold"), "toggle_italic": lambda: call("cmd", "italic"),
            "toggle_underline": lambda: call("cmd", "underline"), "toggle_strike": lambda: call("cmd", "strikeThrough"),
            "toggle_sup": lambda: call("cmd", "superscript"), "toggle_sub": lambda: call("cmd", "subscript"),
            "clear_format": lambda: call("cmd", "removeFormat"), "insert_line_break": lambda: call("cmd", "insertLineBreak"),
            "undo": lambda: self.web_undo(False), "redo": lambda: self.web_undo(True),
            "insert_symbol": lambda text: call("cmd", "insertText", text),
            "wrap": lambda a, b: self.web.page().runJavaScript(
                f"document.execCommand('insertText', false, {json.dumps(a)} + window.getSelection().toString() + "
                f"{json.dumps(b)})"),
            "insert_note": lambda: call("cmd", "insertText", "[Nota: ]"),
            "set_color": lambda color: call("css", "foreColor", QColor(color).name() if color is not None else "inherit"),
            "set_family": lambda family: call("css", "fontName", family or "inherit"),
            "grow_font": lambda step: call("size", "1.2" if step > 0 else "0.83"),
        }
        # Lo demás en la hoja de Qt: versalitas, recuadro, lista, unir, separador, mayúsculas, y estilo, alineación y
        # sangría del párrafo (en Chromium cambian su atributo a mano, fuera de su deshacer: Ctrl+Z no los quitaba)
        if name not in actions:
            self.on_sheet(lambda: getattr(self.sheet, name)(*args))
            return None
        actions[name](*args)
        self.web.setFocus()
        return None

    def web_undo(self, redo):
        """Deshacer (o rehacer) en la hoja web; sin nada que deshacer en Chromium, lo hecho por la hoja de Qt (lo que
        pasó por on_sheet, o lo escrito antes de cambiar de capítulo) se deshace allí."""
        def done(ok):
            doc = self.sheet.document()
            if not ok and self.book_wide():  # lo de otro capítulo: se pasa a él y se sigue en la hoja
                self.flush_web(lambda: (self.web_done(), self.book_step(redo)))
            elif not ok and (doc.isRedoAvailable() if redo else doc.isUndoAvailable()):
                self.on_sheet(self.sheet.redo if redo else self.sheet.undo)
        self.web.call("undo", redo, done=done)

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
            if any((convert.TOKEN.fullmatch(line.strip()) or convert.PICTURE.fullmatch(line.strip()))
                   and line.strip() not in self.web_objects for line in fresh):
                self.load_web(active=False)  # una ilustración que la página no tiene
                return
            ops.append([i1, i2, [websheet._element(line, self.web_objects, self.web_page) for line in fresh]])
        self.web_lines, self.web_rev = new, self.doc_rev()

        def done(ok):
            if not ok:
                self.load_web(active=False)
                return
            if any(i2 - i1 != len(htmls) for i1, i2, htmls in ops):  # párrafos de más o de menos: avisos en su sitio
                self.web_marks()
            elif self.show_changes_action.isChecked():
                self.web.call("setChanges", *self.web_changes())
            self.web.call("here", self.web_index(self.sheet.textCursor().block()), False, self.here_color())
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

    def side_key(self, event):
        """Con el foco en el panel de la derecha («Original», «EPUB»: un clic en la página), los atajos de la hoja
        (Ctrl+Z, Ctrl+Y, Ctrl+N, F7…) iban a él y no hacían nada: van a la hoja o al código a la vista. Copiar y
        seleccionar todo se quedan en el panel; la hoja web escribe por sí misma."""
        if event.type() != QEvent.Type.KeyPress or self.closed or self.forwarding or not shiboken6.isValid(self.side):
            return False
        focus = QApplication.focusWidget()
        if focus is None or not (focus is self.side or self.side.isAncestorOf(focus)):
            return False
        if self.web is not None and (focus is self.web or self.web.isAncestorOf(focus)):
            return False
        mods, key = event.modifiers(), event.key()
        command = mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)             or Qt.Key.Key_F1 <= key <= Qt.Key.Key_F35
        if not command or event.matches(QKeySequence.StandardKey.Copy)                 or event.matches(QKeySequence.StandardKey.SelectAll):
            return False
        target = self.code if self.code.isVisible() else self.sheet
        self.forwarding = True  # la tecla reenviada pasa otra vez por este filtro
        try:
            QApplication.sendEvent(target, QKeyEvent(QEvent.Type.KeyPress, key, mods, event.text()))
        finally:
            self.forwarding = False
        return True

    def on_focus(self, old, new):
        """El cursor pasa de una hoja a otra: a la web, se escribe en ella; a la hoja, lo escrito en la web pasa a la
        hoja antes (y el cursor se queda donde se pulsó)."""
        if self.closed or new is None or not shiboken6.isValid(self.web) or not shiboken6.isValid(self.sheet):
            return
        if new is self.web or self.web.isAncestorOf(new):
            self.activate_web()
        elif self.web_on and any(new is w or w.isAncestorOf(new) for w in (self.sheet, self.code)):
            pos = self.sheet.textCursor().position()
            if self.leaving is None:
                self.leaving = []

            def back():
                self.web_done()
                cursor = self.sheet.textCursor()
                cursor.setPosition(min(pos, self.sheet.document().characterCount() - 1))
                self.sheet.setTextCursor(cursor)
                waiting, self.leaving = self.leaving or [], None
                for name, args in waiting:  # en la hoja, donde ya está el cursor, y en su orden
                    self.do(name, *args)
                now = QApplication.focusWidget()
                if now is not None and (now is self.web or self.web.isAncestorOf(now)):  # volvió a la web mientras
                    self.activate_web()
            self.flush_web(back)

    def load_web(self, active=True):
        """Pone en la hoja web el capítulo de la hoja (con lo que lleve escrito). active: se escribe en ella."""
        from lnc.editor import websheet
        if self.web.recovering():  # recién muerto Chromium: cargar ya cerraba la aplicación
            self.later("webload", 1000, lambda: self.load_web(active))
            return
        start, end = self.current
        lines = [line for line in editor.dump(self.sheet.document()).split("\n\n") if line.strip()]
        pictures = {}
        for line in lines:  # imágenes puestas en esta sesión: su archivo en la carpeta del programa
            m = convert.PICTURE.fullmatch(line.strip())
            if m and editor.objects.IMAGES and (Path(editor.objects.IMAGES) / m[2]).is_file():
                pictures[line.strip()] = (Path(editor.objects.IMAGES) / m[2]).read_bytes()
        files, objects, path, head, body = websheet.sources(self.app.book, start, end, lines, pictures,
                                                            self.app.horizontal_var.get())
        if "webview" in self.pending:  # una carga para ver, pendiente: esta la sustituye
            qtk.cancel(self.pending.pop("webview"))
        text = websheet.page(lines, objects, head, body, path)
        if self.app.book.vertical and self.app.horizontal_var.get():  # como saldrá: de izquierda a derecha
            text = text.replace("</head>", f"<style>{faithful.HORIZONTAL_CSS}</style></head>", 1)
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
        self.web.call("dump", done=lambda d: setattr(self, "web_base", self.web_text(d)))  # sin tocar: la base
        self.web.call("here", self.web_index(self.sheet.textCursor().block()), not self.web_on, self.here_color())
        if self.web_on and self.leaving is None:  # tras un clic en la hoja de Qt, el cursor se queda allí
            self.web.setFocus()
        self.web_marks()
        self.web.call("goHome", self.web_index(self.sheet.textCursor().block()))
        if not self.web_on:  # lo escrito en la hoja mientras cargaba
            self.later("webview", 0, self.sync_web_live)
        then, self.web_then = self.web_then, None
        if then:  # el de sheet_to_web acaba con web_settled, ya con la selección puesta
            then()
        else:
            self.web_settled()

    def web_settled(self):
        """La hoja web volvió de on_sheet con su selección: lo pulsado mientras tanto, ahora."""
        self.web_busy = False
        if self.web_queue:
            self.on_sheet(self.web_queue.pop(0))

    def web_index(self, block):
        """Número del párrafo de la hoja web (hijo de la hoja, como los carga load_web) del bloque de la hoja."""
        if block.document() is not self.sheet.document():
            return 0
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
        if self.web_state.get("wants") == "paste":  # varios párrafos o una ilustración: los pega la hoja de Qt
            self.web.call("takePasted", done=self.web_paste)
        wants = str(self.web_state.get("wants") or "").split()
        if len(wants) == 3 and wants[0] == "objeto" and wants[2].isdigit():  # Retroceso o Supr junto a un objeto
            n, back = int(wants[2]), wants[1] == "atrás"
            self.on_sheet(lambda: self.sheet.drop_object(self.web_block(n), back))
        if isinstance(self.reading, int) and self.web_state.get("i", -1) != self.reading:
            self.stop_reading()  # un clic o una tecla en otro párrafo: la voz se calla, como en la hoja
        home = self.web_state.get("home", -1)
        if home >= 0 and home != self.web_home:  # la hoja de Qt (oculta) al mismo párrafo: el panel dibuja su página
            self.web_home = home
            block = self.web_block(home)
            if block.isValid() and block != self.sheet.textCursor().block():
                self.sheet.setTextCursor(QTextCursor(block))

    def web_paste(self, data):
        """Lo pegado en la hoja web con varios párrafos o ilustraciones ([{html} o {token}]): Chromium lo dejaba
        suelto fuera de los párrafos, o lo quitaba, y se perdía al volcar. Se pega en la hoja de Qt como allí (una
        ilustración que ya está no se repite) y la web vuelve con el resultado."""
        try:
            items = json.loads(data or "[]")
        except ValueError:
            return
        lines = []
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict):
                continue
            if item.get("token"):
                lines.append(str(item["token"]))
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

    def web_typed(self, text):
        """Se escribió en la hoja web: a la hoja de Qt al momento (el código y el original lo siguen sin salir de la
        web), palabras que revisar, el borrador y la pestaña «EPUB»."""
        if not text or not self.web_on:
            return
        if not self.web_busy and self.web.loaded and self.web_base is not None:  # recargando, el volcado sería viejo
            # si al volver ya se salió de la web, su volcado ya pasó y este marcaría la web como al día sin estarlo
            self.web.call("dump", done=lambda d: self.web_on and not self.web_busy and self.take_web(d))
        self.send_words(text)
        if "draft" not in self.pending:
            self.later("draft", DRAFT_MS, self.write_draft)
        if self.web_shown():
            self.later("web", 1200, self.draw_web)
        self.later("nav", 600, self.refill_nav)

    def web_text(self, dumped):
        """lnc.dump() como texto de la hoja (websheet.lines_of), o None si no se pudo."""
        from lnc.editor import websheet
        if not dumped:
            return None
        try:
            return websheet.lines_of(dumped, [x for lines in self.sheet.all_lines() for x in lines])
        except ValueError as e:  # no debería pasar: Chromium siempre cierra sus etiquetas
            sidefiles.log_error(f"Hoja web: {e}")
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
                             n + len(lines) - 1, " ¶ ".join(map(editor.removed_text, below))])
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
                if block.blockNumber() in changed and not (convert.TOKEN.fullmatch(line.strip())
                                                           or convert.PICTURE.fullmatch(line.strip())):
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
                if not (convert.TOKEN.fullmatch(line.strip()) or convert.PICTURE.fullmatch(line.strip())):
                    text = block.text()
                    for issue in self.block_issues(block):
                        start, end = issue.span or (0, len(text))
                        start, end = min(start, len(text)), min(end, len(text))
                        start, end = (start, end) if end > start else (0, len(text))
                        piece = text[start:end].replace(editor.VOID_CHAR, "").replace(editor.LINE_BREAK, "")
                        self.web_issues[len(self.web_issues)] = issue
                        issues.append({"id": len(self.web_issues) - 1, "i": n, "text": piece, "at": start,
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
            info = json.loads(data or "{}")
            word = info.get("word", "")
            menu = QMenu(self.web)
            self.context, self.context_word, self.context_cursor, self.context_wait = menu, word, None, None
            if word and word in self.unknown - self.ignored_words:
                suggestions = self.suggestions.get(word)
                if suggestions is None:
                    self.request_suggestions(first=word)
                for suggestion in suggestions or ():
                    action = menu.addAction(suggestion, lambda s=suggestion: self.web.call("replaceWord", s))
                    font = action.font()
                    font.setBold(True)
                    action.setFont(font)
                if not suggestions:
                    wait = menu.addAction("Buscando sugerencias…" if suggestions is None else "Sin sugerencias")
                    wait.setEnabled(False)
                    self.context_wait = wait if suggestions is None else None
                menu.addAction("Ignorar", lambda: self.ignore_word(word))
                menu.addAction("Añadir al diccionario de la serie", lambda: self.add_word(word))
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
            self.web_menu_more(menu, info, word)
            page = self.web.page()
            for item in (("Deshacer", QWebEnginePage.WebAction.Undo), ("Rehacer", QWebEnginePage.WebAction.Redo),
                         None, ("Cortar", QWebEnginePage.WebAction.Cut), ("Copiar", QWebEnginePage.WebAction.Copy),
                         ("Pegar", QWebEnginePage.WebAction.Paste), None,
                         ("Seleccionar todo", QWebEnginePage.WebAction.SelectAll)):
                if item is None:
                    menu.addSeparator()
                else:
                    menu.addAction(item[0], lambda a=item[1]: page.triggerAction(a))
            menu.popup(self.web.mapToGlobal(pos))
        self.web.call("at", pos.x(), pos.y(), done=show)

    def web_menu_more(self, menu, info, word):
        """Lo demás del clic derecho de la hoja (mark_menu) en la hoja web: cambiar la ilustración, comentario del
        párrafo, volver al original y sinónimos. Lo que cambia el texto pasa por la hoja de Qt (on_sheet), con el
        cursor donde se pulsó (lnc.at lo puso)."""
        token = convert.TOKEN.fullmatch(info.get("token", ""))
        if token and token[1] == "Ilustración":
            k = int(token[2])
            menu.addAction("Cambiar ilustración…", lambda: self.on_sheet(lambda: self.change_picture(k))).setToolTip(
                "Para moverla, córtala (Ctrl+X) y pégala donde vaya")
            menu.addSeparator()
        if info.get("home") is None:
            return
        block = self.web_block(info["home"])
        k = editor.source_of(block)
        if k is not None and editor._is_text(block) and self.app.book.blocks[k].kind == "p":
            has = any(i.kind == "comment" for i in self.block_issues(block))
            menu.addAction("Cambiar comentario…" if has else "Comentario…",
                           lambda: (self.edit_comment(block), self.web_marks()))
        if info.get("edited") or self.sheet.can_restore(block, self.loaded()):
            menu.addAction("Volver al original", lambda: self.on_sheet(self.restore_current))
        if word and word.isalpha() and word not in self.unknown - self.ignored_words and self.app.spanish():
            found = editor.synonyms(word)
            if found:
                sub = menu.addMenu("Sinónimos")
                for synonym in found:
                    shown = editor.match_case(word, synonym)
                    sub.addAction(shown, lambda s=shown: self.web.call("replaceWord", s))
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

            def at(n, pos):  # posición en la hoja de Qt de pos del párrafo n de la web
                block = self.web_block(n)
                table = websheet.positions(texts[n] if n < len(texts) else "", block.text())
                return block.position() + table[min(pos, len(table) - 1)]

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
            ends.append((self.web_index(block), block.text(), pos - block.position()))

        def place():
            def got(data):
                texts = json.loads(data or "{}").get("texts", [])
                spots = []
                for n, qt, pos in ends:
                    if n >= len(texts):
                        self.web_settled()
                        return
                    spots.append((n, websheet.web_position(websheet.positions(texts[n], qt), pos)))
                (i, a), (j, z) = spots
                self.web.call("select", i, a, z, j, done=lambda _: self.web_settled())
            self.web.call("texts", done=got)
        self.web_then = place
        # con el clic ya en la hoja (o saliendo de la web), se recarga sin darle el cursor
        self.load_web(active=self.web_on and self.leaving is None)

    def flush_web(self, then):
        """Lo escrito en la hoja web pasa a la hoja de Qt (si cambió) y luego then()."""
        self.web.call("dump", done=lambda dumped: (self.take_web(dumped), then()))

    def take_web(self, dumped):
        """lnc.dump() de la hoja web, a la hoja de Qt si se escribió en la web desde que cargó."""
        text = self.web_text(dumped)
        changed = self.web_base is None or text != self.web_base
        if text is not None and changed and self.sheet.set_text(text):
            self.web.call("rehome")  # la hoja de Qt ya tiene los párrafos de ahora
            self.web_home = None
        if text is not None:
            self.web_base, self.web_rev = text, self.doc_rev()  # las dos hojas, iguales
            self.web_lines = [line for lines in self.sheet.all_lines() for line in lines]

    def web_done(self):
        """La hoja web deja de ser donde se escribe; sigue a la vista si su pestaña lo está."""
        self.web_on, self.web_dirty, self.web_busy, self.web_queue = False, False, False, []
        self.web_poll.stop()
        self.fit_ribbon_to_view()
        self.update_tools()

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

    def fit_ribbon_to_view(self):
        """La cinta, solo con lo que vale: con el código a la vista, Vista y Deshacer (el deshacer del código: con la
        pestaña entera apagada se quedaba gris aunque hubiera qué deshacer); si se escribe en la hoja web, toda."""
        on = not self.code.isVisible() or self.web_on
        keep = (self.undo_btn, self.redo_btn, self.edit_group)
        for n in range(self.ribbon_pages.count() - 1):
            page = self.ribbon_pages.widget(n)
            page.setEnabled(True)
            for child in page.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly):
                if child not in keep:
                    child.setEnabled(on)
        self.sync_undo()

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

    def option(self, key):
        """Opciones → Editor: lo elegido, o lo de siempre."""
        return self.app.settings.get(key, EDITOR_DEFAULTS[key])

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

    def table_dialog(self, existing=None):
        """Editor visual de tablas: crea una tabla nueva o edita la tabla donde está el cursor, con cuadrícula
        interactiva, plantillas de novela ligera, cabecera y orden de filas."""
        found = existing or (None if self.web_on else self.sheet.table_at())
        win = Dialog(self.win)
        win.setWindowTitle("Editar tabla" if found else "Tabla")
        win.resize(*theme.DIALOG["m"])
        TEMPLATES = {
            "Personalizada": None,
            "Pantalla de estado": (True, [["Atributo", "Valor"], ["Nombre", ""], ["Nivel", "1"], ["HP / MP", "100 / 50"]]),
            "Ficha de personaje": (True, [["Campo", "Detalle"], ["Nombre", ""], ["Título / Clase", ""], ["Habilidades", ""]]),
            "Habilidades": (True, [["Habilidad", "Nivel", "Efecto"], ["", "1", ""], ["", "1", ""]]),
        }
        init_rows = found[2] if found else [["Columna 1", "Columna 2"], ["Celda 1", "Celda 2"], ["Celda 1", "Celda 2"]]
        init_head = found[3] if found else True
        columns, rows = QSpinBox(), QSpinBox()
        columns.setRange(1, 8)
        rows.setRange(1, 40)
        head = QCheckBox("Primera fila de cabecera")
        head.setChecked(init_head)
        template = QComboBox()
        template.addItems(list(TEMPLATES))
        grid = QTableWidget(len(init_rows), max(1, len(init_rows[0])))
        grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        grid.setAlternatingRowColors(True)

        def style_header():
            bold = QFont(grid.font())
            bold.setBold(True)
            normal = QFont(grid.font())
            tint = QColor(theme.colors(self.app.dark)["sel"])
            clear = QColor(Qt.GlobalColor.transparent)
            for c in range(grid.columnCount()):
                item = grid.item(0, c)
                if item is None:
                    item = QTableWidgetItem("")
                    grid.setItem(0, c, item)
                item.setFont(bold if head.isChecked() else normal)
                item.setBackground(tint if head.isChecked() else clear)

        def load_grid(data, has_head):
            grid.blockSignals(True)
            cols = max(1, max((len(r) for r in data), default=2))
            grid.setRowCount(len(data))
            grid.setColumnCount(cols)
            for r, row_vals in enumerate(data):
                for c in range(cols):
                    grid.setItem(r, c, QTableWidgetItem(row_vals[c] if c < len(row_vals) else ""))
            grid.blockSignals(False)
            columns.blockSignals(True)
            rows.blockSignals(True)
            columns.setValue(cols)
            rows.setValue(len(data))
            columns.blockSignals(False)
            rows.blockSignals(False)
            head.setChecked(has_head)
            style_header()

        def read_grid():
            return [[(grid.item(r, c).text() if grid.item(r, c) else "") for c in range(grid.columnCount())]
                    for r in range(grid.rowCount())]

        def resize_grid():
            r_target, c_target = rows.value(), columns.value()
            old_r, old_c = grid.rowCount(), grid.columnCount()
            grid.setRowCount(r_target)
            grid.setColumnCount(c_target)
            for r in range(r_target):
                for c in range(c_target):
                    if grid.item(r, c) is None:
                        grid.setItem(r, c, QTableWidgetItem(
                            f"Columna {c + 1}" if r == 0 and head.isChecked() and c >= old_c else ""))
            if old_r == 0 or r_target > 0:
                style_header()

        def add_row():
            if grid.rowCount() >= 40:
                return
            at = grid.currentRow() + 1 if grid.currentRow() >= 0 else grid.rowCount()
            grid.insertRow(at)
            for c in range(grid.columnCount()):
                grid.setItem(at, c, QTableWidgetItem(""))
            rows.blockSignals(True)
            rows.setValue(grid.rowCount())
            rows.blockSignals(False)
            style_header()
            grid.setCurrentCell(at, max(0, grid.currentColumn()))

        def del_row():
            if grid.rowCount() <= 1:
                return
            at = grid.currentRow() if grid.currentRow() >= 0 else grid.rowCount() - 1
            grid.removeRow(at)
            rows.blockSignals(True)
            rows.setValue(grid.rowCount())
            rows.blockSignals(False)
            style_header()

        def add_col():
            if grid.columnCount() >= 8:
                return
            at = grid.currentColumn() + 1 if grid.currentColumn() >= 0 else grid.columnCount()
            grid.insertColumn(at)
            for r in range(grid.rowCount()):
                grid.setItem(r, at, QTableWidgetItem(f"Columna {at + 1}" if r == 0 and head.isChecked() else ""))
            columns.blockSignals(True)
            columns.setValue(grid.columnCount())
            columns.blockSignals(False)
            style_header()

        def del_col():
            if grid.columnCount() <= 1:
                return
            at = grid.currentColumn() if grid.currentColumn() >= 0 else grid.columnCount() - 1
            grid.removeColumn(at)
            columns.blockSignals(True)
            columns.setValue(grid.columnCount())
            columns.blockSignals(False)
            style_header()

        def move_row(delta):
            r = grid.currentRow()
            target = r + delta
            if r < 0 or not 0 <= target < grid.rowCount():
                return
            for c in range(grid.columnCount()):
                a = grid.item(r, c).text() if grid.item(r, c) else ""
                b = grid.item(target, c).text() if grid.item(target, c) else ""
                grid.setItem(r, c, QTableWidgetItem(b))
                grid.setItem(target, c, QTableWidgetItem(a))
            style_header()
            grid.setCurrentCell(target, max(0, grid.currentColumn()))

        def apply_template(name):
            chosen = TEMPLATES.get(name)
            if chosen:
                load_grid(chosen[1], chosen[0])

        columns.valueChanged.connect(lambda _: resize_grid())
        rows.valueChanged.connect(lambda _: resize_grid())
        head.toggled.connect(lambda _: style_header())
        template.currentTextChanged.connect(apply_template)
        load_grid(init_rows, init_head)

        add_r_btn, del_r_btn = _button("+ Fila", add_row), _button("− Fila", del_row)
        add_c_btn, del_c_btn = _button("+ Columna", add_col), _button("− Columna", del_col)
        up_btn, down_btn = _button("↑", lambda: move_row(-1)), _button("↓", lambda: move_row(1))
        up_btn.setToolTip("Subir la fila seleccionada")
        down_btn.setToolTip("Bajar la fila seleccionada")
        ok = _button("Aplicar" if found else "Insertar", win.accept, "primary")
        cancel = _button("Cancelar", win.reject)
        removed = {"yes": False}

        def remove_table():
            removed["yes"] = True
            win.accept()

        column = QVBoxLayout(win)
        column.addLayout(_row(_label("Columnas:"), columns, _label("Filas:"), rows, head, 1,
                              _label("Plantilla:"), template))
        column.addLayout(_row(add_r_btn, del_r_btn, add_c_btn, del_c_btn, up_btn, down_btn, 1))
        column.addWidget(grid, 1)
        tip = _label("Haz doble clic o pulsa Tab para moverte por las celdas. Admite <i>cursiva</i> y "
                     "<b>negrita</b>.", "muted")
        tip.setTextFormat(Qt.TextFormat.PlainText)
        column.addWidget(tip)
        if found:
            drop_btn = _button("Quitar tabla", remove_table, "warn")
            column.addLayout(_row(drop_btn, 1, ok, cancel))
        else:
            drop_btn = None
            column.addLayout(_row(1, ok, cancel))
        win.parts = {"table": grid, "columns": columns, "rows": rows, "head": head, "template": template,
                     "add_row": add_row, "del_row": del_row, "add_col": add_col, "del_col": del_col,
                     "move_up": lambda: move_row(-1), "move_down": lambda: move_row(1), "read": read_grid,
                     "ok": ok, "cancel": cancel, "remove": drop_btn}
        self.table_window = win
        if win.exec():
            if removed["yes"] and found:
                self.on_sheet(lambda: self.sheet.delete_table(found[:2]))
            else:
                data, has_head = read_grid(), head.isChecked()
                self.on_sheet(lambda: self.sheet.set_table(data, head=has_head, replace=found[:2] if found else None))

    def note_dialog(self, note=None):
        """Nota al pie en un cuadro: nueva en el cursor o, con el cursor en una (o note), la de ahí. En la hoja va como
        «[Nota: …]»; en el EPUB, nota emergente."""
        def run():
            here = note or self.sheet.note_at(self.sheet.textCursor().position())
            text, ok = QInputDialog.getMultiLineText(
                self.win, "Nota al pie", "Texto de la nota (en el EPUB sale al tocar su llamada; vacío la quita):",
                here[2] if here else "")
            if ok and (text.strip() or here):
                self.sheet.set_note(text, here[:2] if here else None)
        self.on_sheet(run)

    def hidden_title_dialog(self):
        """«Título oculto…»: el nombre del capítulo nuevo (el del de ahora, para empezar) y va antes del cursor."""
        def run():
            if not self.current or self.current[0] < 0:  # «Contenido», la lista de capítulos: solo se renombra
                self.tell("El título oculto va en un capítulo del libro, no en «Contenido»")
                return
            row = next((s for s in self.sections if s[1:3] == self.current), None)
            name, ok = QInputDialog.getText(self.win, "Título oculto", "Nombre del capítulo en el índice (no se ve "
                                            "en la página):", text=row[0] if row and row[1] >= 0 else "")
            if ok and name.strip():
                self.sheet.insert_hidden_title(" ".join(name.split()))
        self.on_sheet(run)

    def add_ruby(self):
        """Furigana: la lectura encima del texto elegido (o de lo que se escriba), en la hoja a la vista."""
        if self.web_on:
            base = self.web.page().selectedText().strip()  # lo elegido en la hoja web
        else:
            cursor = self.sheet.textCursor()
            base = cursor.selectedText().strip() if cursor.hasSelection() else ""
        if not base:
            base, ok = QInputDialog.getText(self.win, "Furigana", "Texto (el nombre o la palabra):")
            if not ok or not base.strip():
                return
        reading, ok = QInputDialog.getText(self.win, "Furigana", f"Lectura de «{base}» (sale pequeña encima):")
        if ok and reading.strip() and self.web_on:
            self.web.call("ruby", html.escape(base.strip(), quote=False), html.escape(reading.strip(), quote=False))
        elif ok and reading.strip():
            self.sheet.insert_ruby(base.strip(), reading.strip())

    def update_tools(self):
        """La cinta sigue al cursor, como en Word: N y K marcadas si lo están, y el estilo del párrafo."""
        if not shiboken6.isValid(self.sheet) or not shiboken6.isValid(self.style):
            return
        if getattr(self, "web_on", False):
            st = self.web_state
            for button, key in ((self.bold_btn, "bold"), (self.italic_btn, "italic"), (self.underline_btn, "underline"),
                                (self.strike_btn, "strike"), (self.sup_btn, "sup"), (self.sub_btn, "sub"),
                                (self.caps_btn, "sc"), (self.frame_btn, "frame")):
                button.setChecked(bool(st.get(key)))
            tag = st.get("tag", "p")
            self.style.setCurrentText(next((name for name, t in WEB_TAGS.items() if t == tag), "Normal"))
            align = st.get("align", "")
            self.left_btn.setChecked(align in ("left", "", "start"))
            self.center_btn.setChecked(align == "center")
            self.right_btn.setChecked(align == "right")
            self.justify_btn.setChecked(align == "justify")
            return
        f = self.sheet.currentCharFormat()
        self.bold_btn.setChecked(f.fontWeight() >= QFont.Weight.DemiBold)
        self.italic_btn.setChecked(f.fontItalic())
        self.style.setCurrentIndex(STYLES.index(self.sheet.paragraph_style()))
        self.underline_btn.setChecked(f.fontUnderline() and not f.isAnchor())
        self.strike_btn.setChecked(f.fontStrikeOut())
        self.sub_btn.setChecked(self.sheet.is_sub())
        self.justify_btn.setChecked(self.sheet.paragraph_css("text-align") == "justify")
        self.sup_btn.setChecked(self.sheet.is_sup())
        self.caps_btn.setChecked(self.sheet.is_small_caps())
        self.left_btn.setChecked(not self.sheet.is_centered() and not self.sheet.is_right())
        self.center_btn.setChecked(self.sheet.is_centered())
        self.right_btn.setChecked(self.sheet.is_right())
        self.frame_btn.setChecked(self.sheet.is_framed())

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

    def open_section(self, start, end, focus=None):
        """Muestra el capítulo start..end en la hoja (el ya editado si se visitó) y lo dice en la cinta."""
        if self.code.isVisible() and self.current and (start, end) != self.current:
            # el código es del capítulo de ahora: lo escrito pasa a él y se vuelve a la hoja (si no, la tecla
            # siguiente lo volcaba sobre el otro); con un error se avisa y se sigue aquí para arreglarlo
            self.toggle_code()
            if self.code.isVisible():
                return
        if getattr(self, "web_on", False) and self.current and (start, end) != self.current:
            # con la hoja web: lo escrito pasa a su capítulo, se abre el otro y se sigue escribiendo en la web;
            # «Contenido» (la lista de capítulos) solo en la hoja
            self.flush_web(lambda: (self.web_done(), self.open_section(start, end, focus),
                                    start >= 0 and self.web_tab() and self.load_web(active=True)))
            return
        if self.reading is not None:
            self.stop_reading()
        self.leave_titles()
        page = self.pages.get((start, end))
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
            self.web.call("dump", done=lambda d: self.write_draft(self.web_text(d) or editor.dump(self.sheet.document())))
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
        pages = [p for p in draft.get("pages", []) if isinstance(p, dict)] if isinstance(draft, dict) else []
        shells = [x for x in draft.get("shells", []) if isinstance(x, list) and len(x) == 5]             if isinstance(draft, dict) else []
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
                start, end, text, old = int(p["start"]), int(p["end"]), str(p["text"]), [str(x) for x in p["lines"]]
            except (KeyError, TypeError, ValueError):
                lost += 1
                continue
            ok = 0 <= start < end <= blocks or start == end == -1  # -1: «Contenido»
            lines, levels = self.section_lines(start, end) if ok else ([], {})
            if not lines or [line for _, line in lines] != old:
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
        width = CHAPTER_WIDTHS[self.ribbon_level]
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

    def page_starts(self):
        """{página del PDF: primer bloque que empieza en ella}, solo de lo que sale en los capítulos."""
        starts = {}
        for _, start, end, _ in self.sections:
            for k in range(start, end):
                starts.setdefault(self.app.book.blocks[k].page, k)
        return starts

    def web_shown(self):
        return self.side_web is not None and self.side_tabs.currentIndex() == 1

    def show_side(self, index):
        """Pestaña del panel: «Original» (la página de origen), «EPUB» (el capítulo como saldrá) u «Hoja web» (el
        capítulo con el aspecto del libro, editable)."""
        web, sheet_web = index == 1 and self.side_web is not None, index == WEB_TAB and self.web is not None
        if self.web is not None:
            if self.web_on and not sheet_web:  # lo escrito en la web pasa a la hoja antes de dejar de verla
                self.flush_web(self.web_done)
            self.web_box.setVisible(sheet_web)
            self.app.settings["editor_web"] = sheet_web  # la próxima vez, el editor abre con la misma pestaña
            self.app.save_settings()
        self.scroll.setVisible(not web and not sheet_web)
        if self.side_web is not None:
            self.epub_box.setVisible(web)
        zoom = self.web_zoom if sheet_web else self.epub_zoom if web else round(self.pdf_zoom * 100)
        self.side_zoom.blockSignals(True)
        self.side_zoom.setValue(zoom)
        self.side_zoom.blockSignals(False)
        self.zoom_label.setText(f"{zoom} %")
        if sheet_web:
            self.page_label.setText("")
            self.refresh_web()
        elif web:
            self.draw_web()
        else:
            self.drawn = None  # el cursor pudo moverse con otra pestaña a la vista: su página de ahora
            self.draw_source()
            self.update_status()

    def draw_web(self, text=None):
        """El capítulo de la hoja escrito como irá al EPUB (con lo cambiado y sin guardar) y dibujado por Chromium en
        el tamaño del dispositivo de la ventana, en la página del párrafo del cursor. Con la hoja web, lo escrito en
        ella (text)."""
        if self.closed or not self.web_shown() or not self.current or self.current[0] < 0:
            return
        if self.web_on and text is None:
            self.web.call("dump", done=lambda d: self.draw_web(self.web_text(d) or editor.dump(self.sheet.document())))
            return
        from lnc.editor import webview
        book, (start, end) = self.app.book, self.current
        self.epub_drawn, self.epub_stale = self.sheet.all_lines(), False  # lo escrito después lo pone patch_epub
        text = "\n\n".join(line for lines in self.epub_drawn for line in lines) if text is None else text
        draft = copy.copy(book)  # el libro con este capítulo como está en la hoja; el de la ventana no se toca
        draft.blocks, draft.candidates = list(book.blocks), list(book.candidates)
        try:
            convert.edit_section(draft, start, end, text, editor.objects.IMAGES, exact=True)
            stop = end + len(draft.blocks) - len(book.blocks)
            # Con un EPUB, también el archivo de sus notas (notas.xhtml): sin él, la vista previa quitaba el enlace de
            # cada llamada y la nota emergente no salía
            here = book.blocks[start].src[0] if book.origin and book.blocks[start].src else ""
            wanted = {faithful._resolve(here, m[1]) for m in re.finditer(r'href="([^"#:]+)#', text)} - {here}
            notes = [b for b in book.blocks if here and b.src and b.src[0] in wanted]
            part = convert.Book(book.title, "", book.cover, draft.blocks[start:stop] + notes, [], origin=book.origin,
                                vertical=book.vertical)
            first = part.blocks[0] if part.blocks else None
            chapters = [(0, self.app.tree.set(str(start), "title") if self.app.tree.exists(str(start))
                         else convert._plain(first))] if first is not None and first.kind == "heading" else []
            options = self.app.write_options([])
            options.update(shrink=False, trim=False, epub2=False, credits=False, contents=False, synopsis=False,
                           logo="", kepub=False, preview=True, stamp=True)
            convert.write_epub(part, chapters, self.web_path, **options)
            data = Path(self.web_path).read_bytes()
            path, override = webview.section_path(data), None
            # Un capítulo de varios archivos (portadilla de página fija y texto, como en los EPUB de Kadokawa): todos
            # en una página, sobre el de texto, que trae su hoja de estilo
            mine = {b.src[0] for b in part.blocks[:stop - start] if b.src}
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                _, _, items, order, _ = faithful.package(z)
                spine = [items[i][0] for i in order if "html" in items[i][1] and items[i][0] in mine]
                base = websheet_text_file(part.blocks[:stop - start])
                if len(spine) > 1 and base in spine:
                    files = {name: z.read(name) for name in spine}
                    path, override = base, {base: webview.merge_files(files, spine, base)}
        except Exception:
            sidefiles.log_error(traceback.format_exc())
            self.page_label.setText("Sin vista del EPUB")
            return
        width, height = DEVICES[self.app.device_var.get()]
        self.side_web.show_file(data, path, (round(width * 16 / 11), round(height * 16 / 11)), self.side_dark,
                                override=override)

    def mark_epub(self):
        """Pestaña EPUB: el párrafo del cursor recuadrado como en el panel del original, y a la vista. Se busca por sus
        letras (un párrafo repetido, por su orden); una ilustración, por su número en el capítulo."""
        if not self.web_shown():
            return
        block = self.sheet.textCursor().block()
        starts = self.line_starts()
        start, count = starts[block.blockNumber()] if block.blockNumber() < len(starts) else (0, 0)
        line = start if count else -1  # con un PDF, la vista va sellada por líneas (convert._stamp): sin adivinar
        before = [b for b in self.blocks() if b.blockNumber() < block.blockNumber()]
        if self.drawn_object(block):  # ilustración o separador dibujado: el n.º tal de las imágenes
            self.side_web.mark("", MARK_COLORS["current"], image=sum(1 for b in before if self.drawn_object(b)),
                               line=line)
            return
        if not block.text().strip():  # una línea vacía: nada que recuadrar
            self.side_web.mark(None, MARK_COLORS["current"], line=line)
            return
        words, nth = self.epub_key(block, before)
        self.side_web.mark(words, MARK_COLORS["current"], nth, line=line)

    def line_starts(self):
        """[(primera línea, cuántas)] de cada párrafo de la hoja en el capítulo que escribe draw_web: edit_section
        hace un bloque de cada línea con texto, y convert._stamp sella su elemento con ese n.º. Con los mismos
        párrafos que cuando se dibujó, los de entonces: la vista es esa hasta que se rehaga."""
        lines = self.sheet.all_lines()
        drawn = self.epub_drawn if self.epub_drawn is not None and len(self.epub_drawn) == len(lines) else lines
        starts, j = [], 0
        for chunk in drawn:
            count = sum(1 for line in chunk for part in line.splitlines() if part.strip())
            starts.append((j, count))
            j += count
        return starts

    def epub_line(self, j):
        """Clic en la línea j de la pestaña EPUB sellada (convert._stamp): la hoja va a su párrafo."""
        if self.web_on:  # lo escrito en la web, antes a la hoja
            self.flush_web(lambda: (self.web_done(), self.epub_line(j)))
            return
        n = next((n for n, (start, count) in enumerate(self.line_starts()) if start <= j < start + count), None)
        block = self.sheet.document().findBlockByNumber(n) if n is not None else None
        if self.current and self.current[0] >= 0 and block is not None and block.isValid():
            self.sheet.setTextCursor(QTextCursor(block))
            self.sheet.ensureCursorVisible()

    @staticmethod
    def epub_letters(block):
        """Solo las letras del párrafo: comillas, rayas, notas «01» y <br/> cambian en el EPUB."""
        return "".join(c for c in editor.NOTE.sub("", block.text()).lower() if c.isalpha())

    def epub_key(self, block, before):
        """(letras, n.º) con que la pestaña EPUB encuentra el párrafo block (webview.FIND_JS): un trozo de sus letras
        y cuántos de los de antes (before) también lo tienen."""
        letters = self.epub_letters
        # un separador escrito («※ ・ ※») no tiene letras: se cuenta entre los párrafos sin ellas
        text = "" if editor.objects_of(block) else letters(block)
        words = text if len(text) <= 40 else text[len(text) // 4:][:30]  # un trozo del medio
        ghost = self.ghost_title()
        nth = sum(1 for b in before if b.text().strip() and not self.drawn_object(b) and b != ghost
                  and (words in letters(b) if words else not letters(b)))
        return words, nth

    def ghost_title(self):
        """Primer párrafo de la hoja si es el título sintético de un EPUB de entrada (el nombre de la sección, que no
        se escribe): la pestaña EPUB no lo tiene y contarlo llevaba «「ま──」» a la siguiente «ま» del capítulo."""
        start = self.current[0] if self.current else -1
        title = self.app.book.blocks[start] if start >= 0 else None
        if title is None or title.kind != "heading" or not title.src or title.src[1] >= 0:
            return None
        first = self.sheet.document().firstBlock()
        return first if self.epub_letters(first) == "".join(c for c in convert._plain(title).lower() if c.isalpha()) \
            else None

    def tag_epub(self):
        """Tras dibujar la pestaña EPUB: cada párrafo suyo con su n.º en la hoja (webview.TAG_JS), y cómo era cada
        párrafo entonces: lo que se escriba luego va al suyo al momento (patch_epub)."""
        blocks = list(self.blocks())
        # como epub_key, con las letras de cada párrafo una sola vez: párrafo a párrafo tardaba segundos
        ghost = self.ghost_title()
        shown = [bool(b.text().strip()) and not self.drawn_object(b) and b != ghost for b in blocks]
        letters = [self.epub_letters(b) if on else "" for b, on in zip(blocks, shown)]
        starts = self.line_starts()
        items = []
        for n, block in enumerate(blocks):
            if not shown[n]:
                continue
            text = "" if editor.objects_of(block) else letters[n]
            words = text if len(text) <= 40 else text[len(text) // 4:][:30]
            nth = sum(1 for k in range(n) if shown[k] and (words in letters[k] if words else not letters[k]))
            items.append([n, words, nth, starts[n][0] if n < len(starts) and starts[n][1] else -1])
        self.side_web.tag(items)
        self.epub_lines = self.epub_drawn or self.sheet.all_lines()
        self.patch_epub()  # lo escrito mientras se dibujaba

    def patch_epub(self):
        """Lo escrito, en su párrafo de la pestaña EPUB al momento (sin rehacer el capítulo, que tarda): cada párrafo
        de la hoja que cambió desde que se dibujó, como irá (reemplazos y tipografía). Con párrafos de más o de menos
        espera a draw_web."""
        if not self.web_shown() or self.epub_lines is None:
            return
        lines = self.sheet.all_lines()
        if len(lines) != len(self.epub_lines):
            self.epub_stale = True
            return
        typography, rules = self.app.typography_var.get(), convert._rules(self.app.replacements)
        whole, patched = True, False  # todo puesto tal cual irá: no hace falta rehacer el capítulo al parar
        for k, (old, new) in enumerate(zip(self.epub_lines, lines)):
            if old is new or old == new:
                continue
            patched = True
            if len(new) != 1 or convert.TOKEN.fullmatch(new[0].strip()) or convert.PICTURE.fullmatch(new[0].strip()):
                whole = False
                continue
            whole = (whole and "[Nota:" not in new[0]
                     and convert.split_prefix(new[0])[0] == convert.split_prefix((old or [""])[0])[0])
            html = convert._replace(convert._inline(convert.split_prefix(new[0])[1]), rules) if rules else                 convert._inline(convert.split_prefix(new[0])[1])
            self.side_web.patch(k, convert._typography(html) if typography else html,
                                lambda: self.later("web", 300, self.draw_web))  # sin su párrafo: se rehace
        self.epub_lines = lines
        self.epub_stale = self.epub_stale or not whole  # hasta que draw_web lo rehaga
        if patched and not self.epub_stale and "web" in self.pending:  # el capítulo rehecho saldría igual: se ahorra (bloqueaba la ventana)
            qtk.cancel(self.pending.pop("web"))

    def drawn_object(self, block):
        """¿El párrafo de la hoja es una ilustración o un separador dibujado (una imagen en el EPUB)?"""
        for name in editor.objects_of(block):
            kind, _, n = name.partition(" ")
            if kind in ("Ilustración", "Imagen") or (kind == "Separador" and not n.isdigit()) or (
                    kind == "Separador" and n.isdigit() and int(n) < len(self.app.book.blocks)
                    and self.app.book.blocks[int(n)].image):
                return True
        return False

    def epub_picked(self, n):
        """Clic en la imagen n.º n de la pestaña EPUB: la hoja va a la ilustración (o separador dibujado) n.º n."""
        if self.web_on:
            self.flush_web(lambda: (self.web_done(), self.epub_picked(n)))
            return
        found = [b for b in self.blocks() if self.drawn_object(b)]
        if self.current and self.current[0] >= 0 and found:
            self.sheet.setTextCursor(QTextCursor(found[min(n, len(found) - 1)]))
            self.sheet.ensureCursorVisible()

    def epub_clicked(self, text):
        """Clic en un párrafo de la pestaña EPUB: la hoja va al párrafo con ese texto (el más cercano al cursor, si
        se repite), y con ella el original, la hoja web y el código. La limpieza tipográfica cambia comillas y rayas:
        se compara sin ellas."""
        def bare(s):
            return re.sub(r"[\W_]+", " ", s).strip().lower()
        def symbols(b):  # un separador escrito, por sus símbolos: «※ ・ ※» no tiene letras
            names = editor.objects_of(b)
            k = int(names[0].split()[-1]) if names and names[0].startswith("Separador ") else -1
            return "".join(convert._plain(self.app.book.blocks[k]).split()) if 0 <= k < len(self.app.book.blocks) \
                else ""
        want, signs = bare(text)[:60], "".join(text.split())
        if not (want or signs) or not self.current or self.current[0] < 0:
            return
        if self.web_on:  # lo escrito en la web, antes a la hoja
            self.flush_web(lambda: (self.web_done(), self.epub_clicked(text)))
            return
        here = self.sheet.textCursor().blockNumber()
        found = [b for b in self.blocks() if want and bare(b.text())[:60] == want]
        if not found and not want:
            found = [b for b in self.blocks() if symbols(b) == signs or "".join(b.text().split()) == signs]
        if not found:
            found = [b for b in self.blocks() if len(want) > 12 and want[:30] in bare(b.text())]
        if found:
            block = min(found, key=lambda b: abs(b.blockNumber() - here))
            self.sheet.setTextCursor(QTextCursor(block))
            self.sheet.ensureCursorVisible()

    def blocks(self):
        b = self.sheet.document().firstBlock()
        while b.isValid():
            yield b
            b = b.next()

    def follow_cursor(self):
        """El párrafo del cursor de la hoja (o del código), en las otras vistas: recuadrado en el EPUB y con la banda
        de la hoja en la hoja web (cuando no se escribe en ella: entonces la pone su propio cursor)."""
        if self.closed:
            return
        self.mark_epub()
        lines, h, f = self.code_parts() if self.code.isVisible() else ([], 0, 0)
        if self.code.isVisible() and "\n".join(lines[h:f]) == self.code_text:  # sin editar: las líneas casan
            block = self.code.document().findBlockByNumber(h + self.web_index(self.sheet.textCursor().block()))
            if block.isValid() and block != self.code.textCursor().block():
                self.code.setTextCursor(QTextCursor(block))
                self.code.centerCursor()
        if self.web_tab() and not self.web_on and self.web.loaded:
            self.web.call("here", self.web_index(self.sheet.textCursor().block()), True, self.here_color())

    def here_color(self):
        """La banda del párrafo del cursor de la hoja (Sheet.paintEvent), en CSS."""
        c = QApplication.palette().color(QPalette.ColorRole.Highlight)
        return f"rgba({c.red()},{c.green()},{c.blue()},0.1)"

    def step_page(self, delta):
        """◀ ▶ bajo el PDF: la hoja va al primer párrafo de la página anterior o siguiente (abriendo su capítulo si
        es otro) y el panel la dibuja. Las páginas sin nada del libro se saltan: no hay qué mostrar en la hoja.
        En la pestaña «EPUB», las páginas del capítulo como saldrá."""
        if self.web_shown() or self.web_tab():  # una pantalla más abajo o más arriba, como la barra
            view = self.side_web if self.web_shown() else self.web
            # Recién pasado de capítulo, la barra sigue siendo la del anterior (al final) hasta que Chromium carga el
            # nuevo: con clics rápidos cada uno saltaba otro capítulo. Hasta que llegue (3 s como mucho), se ignoran
            waiting = getattr(self, "turning", None)
            if waiting and waiting[0] is view and waiting[1] == view.loads and time.monotonic() - waiting[2] < 3:
                return
            bar = view.bar
            if bar.value() >= bar.maximum() if delta > 0 else bar.value() <= 0:  # al final: el capítulo de al lado
                before = self.current
                self.step_section(delta, at_end=delta < 0)
                if self.current != before:
                    self.turning = (view, view.loads, time.monotonic())
            else:
                view.step(delta)
            return
        if self.app.book.origin and self.app.pdf_doc is not None:
            # Un EPUB: sus bloques solo saben la primera página de su archivo, y con ella ◀ ▶ saltaban de capítulo
            order = [k for _, start, end, _ in self.sections for k in range(start, end)]
            k = self.source_block()
            here, i = self.source_page(k), order.index(k) if k in order else 0
            ahead = order[i + 1:] if delta > 0 else order[i - 1::-1] if i else []
            target = next((j for j in ahead if (self.source_page(j) > here if delta > 0
                                                else self.source_page(j) < here)), None)
            if target is not None and delta < 0:  # al primer párrafo de esa página
                n = order.index(target)
                while n and self.source_page(order[n - 1]) == self.source_page(target):
                    n -= 1
                target = order[n]
            if target is not None:
                self.go_block(target)
            return
        here, starts = self.app.book.blocks[self.source_block()].page, self.page_starts()
        pages = [p for p in starts if (p > here if delta > 0 else p < here)]
        if pages:
            self.go_block(starts[min(pages) if delta > 0 else max(pages)])

    def go_block(self, k):
        """La hoja al párrafo del bloque k, abriendo su capítulo si es otro, y el panel lo dibuja."""
        bounds = next(s[1:3] for s in self.sections if s[1] <= k < s[2])
        if bounds != self.current and self.web_on:  # la hoja web se vuelve a cargar en ese párrafo (web_ready)
            self.open_section(*bounds, k)
            return
        if bounds != self.current:
            self.open_section(*bounds)
        self.sheet.goto_source(k)
        self.sheet.ensureCursorVisible()
        self.draw_source()  # sin esperar a la pausa del cursor: el clic se ve al momento
        if self.web_on:
            self.web.call("goHome", self.web_index(self.sheet.textCursor().block()))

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

    def pictures(self, start, end):
        """Miniaturas de las ilustraciones y adornos de la sección, y el texto de los separadores escritos."""
        found = {}
        # Ya leídas y reducidas, de una vez a otra del editor (registro.log: abrir un capítulo con láminas a color
        # congelaba la ventana 1,6 s leyéndolas enteras cada vez, para verlas de 160 px de alto)
        memo = self.app.__dict__.setdefault("picture_memo", {})
        for k in range(start, end):
            block = self.app.book.blocks[k]
            if block.kind in ("image", "break") and block.image:
                ink = self.colors["ink"] if block.kind == "break" else None
                key = (hash(block.image), len(block.image), ink)
                if key not in memo:
                    image = qtk.scaled_jpeg(block.image, 1260, 3 * editor.THUMB) if ink is None else None
                    try:
                        # el adorno transparente, del color del texto: un símbolo más, no una foto con fondo blanco
                        image = image or qtk.qimage(pymupdf.Pixmap(block.image), ink)
                    except Exception:
                        continue  # imagen que MuPDF no lee: queda su marca
                    if image.height() > 3 * editor.THUMB or image.width() > 1260:  # 3 veces lo que se ve: nítida
                        image = image.scaled(1260, 3 * editor.THUMB, Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation)
                    if len(memo) > 300:
                        memo.clear()
                    memo[key] = image
                found[k] = memo[key]
            elif block.kind == "break":
                found[k] = convert._plain(block).strip() or "❖"  # «<b>※ ・ ※</b>» de un EPUB: sin etiquetas
            elif block.kind == "heading" and block.image:  # título dibujado: con el texto de ahora (traducido)
                found[f"título {k}"] = QImage.fromData(convert.title_picture(block.image, convert._plain(block)))
        return found

    def page_width(self, percent=None):
        """Ancho máximo de la hoja: crece con la letra, como la página en Word."""
        return int(820 * (percent or self.text_zoom.value()) / 100)

    def set_text_zoom(self, percent):
        self.sheet.set_zoom(percent)
        share = self.page_share if self.focused else 1.0  # más ancha solo en pantalla completa
        self.sheet.setMaximumWidth(int(self.page_width(percent) * share))
        font = QFont(self.code.font())
        font.setPointSizeF(max(6.0, 9 * percent / 100))  # el código, a la par, conservando monoespaciada
        self.code.setFont(font)
        self.text_zoom_label.setText(f"{percent} %")

    def on_desk_event(self, event):
        """En pantalla completa, arrastrar el borde de la hoja la ensancha (o la vuelve a estrechar), igual a los
        dos lados (va centrada): desde el ancho de la página hasta poco antes de las flechas de los lados."""
        kind = event.type()
        if not self.focused or kind not in (QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress,
                                            QEvent.Type.MouseButtonRelease):
            return False
        x = event.position().x()
        sheet = self.sheet.geometry()
        near = abs(x - sheet.left()) <= 10 or abs(x - sheet.right()) <= 10
        if kind == QEvent.Type.MouseButtonPress and near:
            self.dragging = True
            return True
        if kind == QEvent.Type.MouseButtonRelease:
            self.dragging = None
            return False
        if self.dragging:
            width = 2 * abs(x - self.desk.width() / 2)
            room = self.desk.width() - 2 * (self.focus_prev.width() + 40)  # la hoja no llega a las flechas
            self.page_share = max(1.0, min(width, room) / self.page_width())
            self.sheet.setMaximumWidth(int(self.page_width() * self.page_share))
            return True
        self.desk.setCursor(Qt.CursorShape.SizeHorCursor if near else Qt.CursorShape.ArrowCursor)
        return False

    def later(self, name, ms, fn):
        """Ejecuta fn tras ms milisegundos sin otro aviso del mismo nombre: no repinta en cada tecla."""
        if self.closed:  # al cerrarse, el panel aún avisa de su tamaño: repintaba sobre la ventana ya cerrada
            return
        if name in self.pending:
            qtk.cancel(self.pending[name])
        self.pending[name] = qtk.after(ms, lambda: (self.pending.pop(name, None), fn()))

    def on_destroy(self):
        LOG.info("Editor: se cierra")
        if self.app.text_editor is self:
            self.app.text_editor = None
        if shiboken6.isValid(self.sheet):  # al destruirse, la hoja aún avisaría de cambios del cursor
            self.sheet.blockSignals(True)
        for job in self.pending.values():
            qtk.cancel(job)
        self.pending.clear()
        self.closed = True
        QApplication.instance().removeEventFilter(self.side_keys)
        if self.web is not None and shiboken6.isValid(self.web):  # lo que Chromium conteste ya no tiene a quién
            self.web.closing = True
            self.web_poll.stop()
        if self.web is not None:
            try:
                QApplication.instance().focusChanged.disconnect(self.on_focus)
            except (RuntimeError, TypeError):
                pass
        self.drop_draft()  # se aceptó o se descartó: el borrador ya no hace falta
        # shortcut: tras aceptar, un párrafo añadido antes desplaza el bloque; se queda cerca, que basta para volver
        _log_work(self.app.work, datetime.now().date().isoformat(), paragraphs=self.saved_paragraphs,
                  minutes=(time.monotonic() - self.opened) / 60)
        if shiboken6.isValid(self.sheet) and self.sheet.current_source() is not None:
            self.app.editor_at = self.sheet.current_source()
        self.app.save_review()
        if self.spell:  # sigue vivo para la próxima vez (App.spell_process); lo aprendido ya está en App.words
            with contextlib.suppress(OSError, ValueError):
                self.spell[0].put(("reset",))
            self.spell = None
        if self.speaker:
            self.speaker.stop()

    # Leer en voz alta
    def toggle_reading(self):
        if self.reading is not None:
            self.stop_reading()
            return
        if self.speaker is None:
            self.speaker = Speaker()
            self.speaker.done.connect(self.read_next)
            self.speaker.failed.connect(self.reading_failed)
        if self.web_on:
            self.web_read(-1)
        else:
            self.read_block(self.sheet.textCursor().block())

    def read_next(self):
        """Acabó un párrafo: el siguiente, en la hoja o en la hoja web (donde self.reading es su número)."""
        if isinstance(self.reading, int):
            self.web_read(self.reading + 1)
        elif self.reading is not None:
            self.read_block(self.reading.next())

    def web_read(self, i):
        """Lee el párrafo i de la hoja web (-1: el del cursor), o el siguiente con texto, de fondo y con el cursor
        al principio; al acabar el capítulo, para."""
        def got(data):
            info = json.loads(data) if data else None
            if not info or not self.web_on:
                self.stop_reading()
                return
            self.reading = info["i"]
            self.read_btn.setChecked(True)
            self.speaker.say(info["text"])
        self.web.call("readAt", i, theme.mark_colors(self.app.dark)["reading"], done=got)

    def read_block(self, block):
        """Lee el párrafo block (o el siguiente con texto) con el cursor al principio y su fondo marcado; al acabar
        el capítulo, para."""
        while block.isValid() and not block.text().replace("\ufffc", "").strip():  # ilustraciones, separadores
            block = block.next()
        if not block.isValid():
            self.stop_reading()
            return
        self.reading = block
        self.sheet.setTextCursor(QTextCursor(block))
        self.sheet.ensureCursorVisible()
        self.read_btn.setChecked(True)
        self.refresh_marks()
        self.speaker.say(block.text().replace("\ufffc", " "))

    def stop_reading(self):
        self.reading = None
        if self.speaker:
            self.speaker.stop()
        if self.web_on:
            self.web.call("stopReading")
        if shiboken6.isValid(self.read_btn):
            self.read_btn.setChecked(False)
            self.refresh_marks()

    def reading_failed(self, message):
        self.stop_reading()
        messagebox.showinfo("Leer en voz alta", message, parent=self.win)

    def on_panel_event(self, event):
        """Ctrl+rueda amplía la página; al cambiar el tamaño del panel se vuelve a ajustar."""
        if event.type() == QEvent.Type.Wheel and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(25 if event.angleDelta().y() > 0 else -25)
            return True
        if event.type() == QEvent.Type.Resize:
            self.later("panel", 80, self.redraw)
        return False

    def set_side_zoom(self, percent):
        """Aplica el porcentaje del deslizador del panel a la pestaña activa (original, EPUB u hoja web)."""
        self.zoom_label.setText(f"{percent} %")
        if self.web_tab():
            self.web_zoom = percent
            self.web.scale = percent / 100
            self.web.fit()
            return
        if self.web_shown():
            self.epub_zoom = percent
            self.side_web.scale = percent / 100
            self.side_web.fit()
            return
        self.pdf_zoom = percent / 100
        self.redraw()

    def zoom(self, delta):
        """−, + y Ctrl+rueda del panel: el zoom de la pestaña a la vista (original, EPUB u hoja web)."""
        now = self.web_zoom if self.web_tab() else self.epub_zoom if self.web_shown() else round(self.pdf_zoom * 100)
        target = min(300, max(50, now + delta))
        if self.side_zoom.value() != target:
            self.side_zoom.setValue(target)
        else:
            self.set_side_zoom(target)

    def sync_side_dark(self, on):
        """Aplica el ajuste «Vistas en oscuro» de la ventana principal al panel sin sobreescribir editor_dark."""
        self.dark_box.blockSignals(True)
        self.dark_box.setChecked(on)
        self.dark_box.blockSignals(False)
        self.set_side_dark(on, save=False)

    def set_side_dark(self, on, save=True):
        """Modo oscuro de las vistas del panel: se vuelven a dibujar el original y el EPUB, y la hoja web lo pone."""
        self.side_dark = on
        if save:
            self.app.settings["editor_dark"] = on
            self.app.save_settings()
        self.drawn = None
        self.redraw()
        if self.web_shown():
            self.draw_web()
        if self.web is not None:
            self.web.set_dark(on or self.app.dark)  # con el tema oscuro, la hoja web nunca en blanco
            if self.web.loaded:
                self.web_marks()  # lo quitado con ilustraciones es una imagen: con la letra del modo nuevo

    def show_web_page(self, view):
        """«Página n de m» de la pestaña EPUB u hoja web: lo que cabe en la vista es una página."""
        self.page_label.setText(f"Página {view.page_ + 1} de {view.pages}")

    def redraw(self):
        """Vuelve a dibujar lo que muestra el panel con su tamaño y zoom de ahora."""
        if self.shown and self.shown[0] == "image":
            self.drawn = None
            self.draw_source()
        elif self.shown:
            self.show_page(self.page)

    def panel_width(self):
        return max(200, self.scroll.viewport().width() - 4)

    def source_block(self):
        """Bloque del libro del párrafo del cursor (o de su ilustración); sin ninguno, el título de la sección."""
        k, blocks = self.sheet.current_source(), self.app.book.blocks
        # la fila del editor, dentro del libro: tras Aceptar con todo quitado, el libro puede tener menos bloques
        return k if k is not None and k < len(blocks) else min(int(self.item), len(blocks) - 1)

    def source_key(self):
        """(bloque del cursor, bloques unidos a su párrafo en la misma página, PDF): lo que dibuja el panel. Los
        párrafos unidos en la hoja se recuadran todos, no solo el primero. Al final, el texto del párrafo si no es
        el de su bloque (uno que ya no está en el libro y volvió con Ctrl+Z: draw_source lo busca en la página)."""
        k, blocks = self.source_block(), self.app.book.blocks
        joined = [j for j in self.sheet.current_sources()[1:] if j < len(blocks) and blocks[j].page == blocks[k].page]
        lines = editor.block_lines(self.sheet.textCursor().block())
        text = editor.plain_line(lines[0]) if lines else ""
        stray = text if text.split() and text.split() != convert._plain(blocks[k]).split() else None
        return k, joined, id(self.app.pdf_doc), stray

    def draw_source(self):
        """Panel: la ilustración del bloque del cursor, o su página del PDF con el párrafo recuadrado."""
        if self.scroll.isHidden():  # con la pestaña EPUB u hoja web: su «Página n de m» no es la del PDF
            self.drawn = None
            self.update_status()
            return
        key = self.source_key()
        k, joined = key[:2]
        blocks = self.app.book.blocks
        block = blocks[k]
        if key == self.drawn:  # mismo párrafo: la página ya está dibujada
            self.update_status()
            return
        self.drawn = key
        self.source_note.setVisible(self.pictured(block))
        if block.kind == "image" and block.image:
            pix = pymupdf.Pixmap(block.image)
            scale = min(self.panel_width() * self.pdf_zoom / pix.width, 1.5)
            if scale != 1:
                pix = pymupdf.Pixmap(pix, max(1, round(pix.width * scale)), max(1, round(pix.height * scale)), None)
            self.shown, self.box, self.more, self.page = ("image", k), None, None, block.page - 1
            self.put(pix)
            self.page_label.setText(f"Ilustración · pág. {block.page}")
        elif self.app.pdf_doc is None:
            self.shown, self.box, self.more = None, None, None
            size = (self.panel_width(), int(self.panel_width() * 1.4))
            self.canvas.setFixedSize(*size)
            self.canvas.show_blank(size, "Sin el PDF original no se puede mostrar la página",
                                   theme.colors(self.app.dark))
            self.page_label.setText("")
        else:
            index = self.source_page(k)
            page = self.app.pdf_doc[index]
            boxes = [pymupdf.Rect(b.rect) if b.rect else self.find_box(page, b)
                     for b in [block] + [blocks[j] for j in joined]]
            boxes = [box for box in boxes if box]
            self.box = boxes[0] if boxes else None
            for box in boxes[1:]:
                self.box |= box
            # El párrafo que sigue en la página siguiente (Backstabbed 1, pág. 96): esa página va debajo y su
            # trozo también se recuadra. En un EPUB las páginas son de MuPDF, no del libro: no se busca
            more = None if self.app.book.origin else self.continuation(([block] + [blocks[j] for j in joined])[-1])
            self.more = (block.page, more) if more else None
            stray = key[3] and self.find_box(page, convert.Block("p", block.page, html.escape(key[3], quote=False)))
            if stray:  # el párrafo tal como está en la hoja: el de su bloque recuadraba otro
                self.box, self.more = stray, None
            self.show_page(index)
        self.update_status()

    def source_page(self, k):
        """Página (desde 0) del original en la que está el bloque k. En un PDF, la suya. Un bloque de un EPUB solo
        sabe la primera página de su archivo (faithful._first_pages): su texto se busca en las de ese archivo."""
        block, doc = self.app.book.blocks[k], self.app.pdf_doc
        start = block.page - 1
        if not self.app.book.origin or doc is None:
            return start
        if block.kind not in ("p", "heading"):  # ilustración o separador: la página del párrafo que le sigue
            if k not in self.page_cache:
                self.page_cache[k] = _epub_block_page(self.app.book, doc, k)
            return self.page_cache[k]
        if k not in self.page_cache:
            if self.file_starts is None:  # primera página de cada archivo, en orden
                self.file_starts = sorted({b.page for b in self.app.book.blocks})
            after = next((p - 1 for p in self.file_starts if p > block.page), doc.page_count)
            # desde la del párrafo anterior del mismo archivo: van en orden
            near = self.page_cache.get(k - 1, start) if k and self.app.book.blocks[k - 1].page == block.page else start
            self.page_cache[k] = next((i for i in range(near, min(after, doc.page_count))
                                       if self.find_box(doc[i], block)), start)
        return self.page_cache[k]

    def continuation(self, block):
        """Recuadro de lo que el párrafo block sigue en la página siguiente, o None si acaba en la suya."""
        doc, words = self.app.pdf_doc, convert._plain(block).split()
        if block.kind != "p" or len(words) < 6 or block.page >= doc.page_count:
            return None
        # Seis palabras del final; si lo que sigue es más corto, tres (las seis cruzan de página y no se hallan)
        hits = next((hits for tail in (" ".join(words[-6:]), " ".join(words[-3:]))
                     if (hits := doc[block.page].search_for(tail)) and not doc[block.page - 1].search_for(tail)), None)
        if not hits:
            return None
        end = max(r.y1 for r in hits if r.y0 < hits[0].y1 + 2 * hits[0].height)  # el final puede ir en dos líneas
        known, box = {w.lower() for w in words}, None
        lines = [line for b in doc[block.page].get_text("dict")["blocks"] if b["type"] == 0 for line in b["lines"]]
        for line in sorted(lines, key=lambda line: line["bbox"][1]):
            rect = pymupdf.Rect(line["bbox"])
            if rect.y0 > end:
                break
            # Desde la primera línea con las palabras del párrafo: la cabecera de la página no
            text = "".join(span["text"] for span in line["spans"]).lower().split()
            if box is None and not (text and sum(w in known for w in text) >= 0.8 * len(text)):
                continue
            box = rect if box is None else box | rect
        return box

    def pictured(self, block):
        """¿En el PDF el título es una imagen? Su recuadro no tiene texto (lo leyó el OCR) o, sin recuadro (lo
        puso el marcador del PDF, Witch 1), su texto no está en la página y la página lleva imágenes."""
        if self.app.pdf_doc is None or block.kind != "heading":
            return False
        page = self.app.pdf_doc[block.page - 1]
        if block.rect:
            return not page.get_text("text", clip=pymupdf.Rect(block.rect)).strip()
        words = convert._plain(block).split()[:4]
        return bool(words and page.get_images() and not page.search_for(" ".join(words)))

    def show_page(self, index):
        """Dibuja la página index (desde 0) del PDF al ancho del panel por el zoom, con self.box recuadrado; si el
        párrafo sigue en la siguiente (self.more), esa va debajo con su trozo recuadrado."""
        page = self.app.pdf_doc[index]
        self.page, self.shown = index, ("page", index + 1)
        zoom = self.panel_width() / page.rect.width * self.pdf_zoom
        # MuPDF no hace imágenes enormes («Overly large image»): una página muy alta y estrecha, o el panel muy
        # ancho con el zoom al máximo, daba «Algo falló»; se dibuja a lo más PAGE_PIXELS
        zoom = self.page_zoom = min(zoom, (PAGE_PIXELS / max(1.0, page.rect.width * page.rect.height)) ** 0.5)
        matrix = pymupdf.Matrix(zoom, zoom)

        def mark(box, top=0):
            box = box * zoom
            return QRectF(box.x0 - 3, top + box.y0 - 3, box.width + 6, box.height + 6), MARK_COLORS["current"]

        marks = [mark(self.box)] if self.box else []
        image = qtk.qimage(_page_pixmap(page, matrix, self.side_dark))
        self.below = None  # (página de debajo, dónde empieza en píxeles)
        if self.more and self.more[0] == index + 1:
            second = qtk.qimage(_page_pixmap(self.app.pdf_doc[index + 1], matrix, self.side_dark))
            top = image.height() + PAGE_GAP
            both = QImage(max(image.width(), second.width()), top + second.height(), QImage.Format.Format_ARGB32)
            both.fill(Qt.GlobalColor.transparent)
            painter = QPainter(both)
            painter.drawImage(0, 0, image)
            painter.drawImage(0, top, second)
            painter.end()
            image, self.below = both, (index + 1, top)
            marks.append(mark(self.more[1], top))
        self.canvas.setFixedSize(image.width(), image.height())
        self.canvas.show_image((image.width(), image.height()), image, marks)
        if self.box:  # el párrafo a la vista aunque la página no quepa
            self.scroll.ensureVisible(int(self.box.x0 * zoom), int((self.box.y0 + self.box.y1) / 2 * zoom), 40,
                                      self.scroll.viewport().height() // 3)
        if not self.scroll.isHidden():  # con la pestaña EPUB u hoja web a la vista, la etiqueta es la suya
            self.page_label.setText(f"Página {index + 1} de {self.app.pdf_doc.page_count}")

    def put(self, pix, marks=()):
        """Dibuja el pixmap en el panel, a su tamaño (con scroll si no cabe)."""
        image, self.below = qtk.qimage(pix), None
        self.canvas.setFixedSize(image.width(), image.height())
        self.canvas.show_image((image.width(), image.height()), image, marks)

    def on_canvas_event(self, event):
        """Clic en la página del panel: la hoja va a ese párrafo; Ctrl+C copia el recuadrado; clic derecho, el menú."""
        kind = event.type()
        if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            self.pick_source(event.position().toPoint())
        elif kind == QEvent.Type.ContextMenu:
            self.pick_source(event.pos())
            self.source_menu(event.pos()).popup(event.globalPos())
            return True
        elif kind == QEvent.Type.KeyPress and event.matches(QKeySequence.StandardKey.Copy):
            if self.shown and self.shown[0] == "image":
                self.copy_image(pymupdf.Pixmap(self.app.book.blocks[self.shown[1]].image))
            elif self.box:
                self.copy_text(self.source_text())
            return True
        return False

    def source_point(self, pos):
        """(página desde 0, punto en ella) bajo pos del panel; None si el panel no muestra una página."""
        if not self.shown or self.shown[0] != "page":
            return None
        index, y = self.page, pos.y()
        if self.below and y >= self.below[1]:
            index, y = self.below[0], y - self.below[1]
        return index, pymupdf.Point(pos.x() / self.page_zoom, y / self.page_zoom)

    def pick_source(self, pos):
        """La hoja al párrafo o título del libro bajo pos, si lo hay en la página mostrada; también el que viene de
        la página anterior y sigue arriba de esta."""
        spot = self.source_point(pos)
        if spot is None:
            return
        index, point = spot
        page, blocks = self.app.pdf_doc[index], self.app.book.blocks
        if self.app.book.origin:  # un EPUB: el párrafo cuyo texto lleva la línea pulsada
            every = page.get_text("words")  # (x0, y0, x1, y1, palabra, bloque, línea, n)
            hit = min(every, key=lambda w: abs((w[1] + w[3]) / 2 - point.y), default=None)
            line = [w for w in every if hit and w[5:7] == hit[5:7]]  # la línea más cercana al clic, entera
            words = " ".join(w[4] for w in sorted(line, key=lambda w: w[0])[:5])
            if words:
                found = [k for _, start, end, _ in self.sections for k in range(start, end)
                         if blocks[k].kind in ("p", "heading") and blocks[k].page <= index + 1
                         and words in " ".join(convert._plain(blocks[k]).split())]
                # del archivo de esa página (el de primera página más alta); si la línea se repite («—Sí.»), el que
                # en esta página se recuadra donde se pulsó
                found = [k for k in found if blocks[k].page == max(blocks[j].page for j in found)]
                k = next((k for k in found if (box := self.find_box(page, blocks[k]))
                          and (box + (-4, -4, 4, 4)).contains(point)), found[0] if found else None)
                if k is not None:
                    self.page_cache[k] = index
                    self.go_block(k)
            return
        last = None  # último párrafo de la página anterior: puede seguir en esta
        for _, start, end, _ in self.sections:
            for k in range(start, end):
                block = blocks[k]
                if block.page == index and block.kind == "p":
                    last = k
                if block.page == index + 1 and block.kind in ("p", "heading"):
                    box = pymupdf.Rect(block.rect) if block.rect else self.find_box(page, block)
                    if box and (box + (-4, -4, 4, 4)).contains(point):
                        self.go_block(k)
                        return
        if last is not None:
            box = self.continuation(blocks[last])
            if box and (box + (-4, -4, 4, 4)).contains(point):
                self.go_block(last)

    def box_text(self, index, box):
        """Texto del PDF en la franja de box de la página index (a lo ancho de la página: la primera línea del
        párrafo puede ser más corta que las demás), en una línea y sin los guiones de partición."""
        page = self.app.pdf_doc[index]
        clip = pymupdf.Rect(0, box.y0 - 1, page.rect.width, box.y1 + 1)
        return " ".join(page.get_text("text", clip=clip, flags=pymupdf.TEXTFLAGS_TEXT | pymupdf.TEXT_DEHYPHENATE).split())

    def source_text(self):
        """Texto del párrafo recuadrado, con lo que sigue en la página siguiente."""
        parts = [(self.page, self.box)] if self.box else []
        if self.below and self.more:
            parts.append(self.more)
        return " ".join(self.box_text(index, box) for index, box in parts)

    def source_menu(self, pos):
        """Menú del clic derecho en el panel: copiar, nunca cambiar, el texto o la imagen del original."""
        menu = QMenu(self.canvas)
        if self.shown and self.shown[0] == "image":
            menu.addAction("Copiar imagen", lambda: self.copy_image(
                pymupdf.Pixmap(self.app.book.blocks[self.shown[1]].image)))
            return menu
        spot = self.source_point(pos)
        if spot is None:
            return menu
        index, point = spot
        page = self.app.pdf_doc[index]
        text = self.source_text()
        copy = menu.addAction("Copiar texto del párrafo\tCtrl+C", lambda: self.copy_text(text))
        copy.setEnabled(bool(text))
        menu.addAction("Copiar texto de la página", lambda: self.copy_text(page.get_text("text").strip()))
        # La imagen bajo el puntero; en un título hecho imagen, su recuadro
        spot = next((pymupdf.Rect(info["bbox"]) for info in page.get_image_info()
                     if pymupdf.Rect(info["bbox"]).contains(point)), None)
        if spot is None and self.box and not text and index == self.page:
            spot = self.box
        menu.addSeparator()
        if spot is not None:
            spot = spot & page.rect  # nuevo Rect: &= cambiaría self.box
            menu.addAction("Copiar imagen", lambda: self.copy_image(page.get_pixmap(matrix=pymupdf.Matrix(3, 3),
                                                                                     clip=spot)))
        menu.addAction("Copiar la página como imagen",
                       lambda: self.copy_image(page.get_pixmap(matrix=pymupdf.Matrix(2, 2))))
        return menu

    def copy_text(self, text):
        QApplication.clipboard().setText(text)
        self.note.setText("Texto del original copiado")

    def copy_image(self, pix):
        QApplication.clipboard().setImage(qtk.qimage(pix))
        self.note.setText("Imagen del original copiada")

    @staticmethod
    def find_box(page, block):
        """Recuadro del párrafo en su página, de sus 6 primeras palabras a sus 6 últimas. None si el texto no
        aparece tal cual (palabra partida con guion en el PDF, párrafo ya editado)."""
        text = _source_plain(block)
        words = (text if page.parent.is_pdf else text.translate(convert.PREVIEW_TABLE)).split()  # EPUB: «・» es «·»
        if convert.CJK.search(text):  # japonés: sin espacios, el párrafo entero era una «palabra» que cruza líneas
            return _cjk_box(page.parent, page.number, "".join(words))
        hits = []
        for r in page.search_for(" ".join(words[:6])) if words else []:
            # letra a letra cuando cambia la fuente («※ · ※»: de reserva cada uno): los trozos seguidos, uno
            if hits and abs(r.x0 - hits[-1].x1) < 1 and r.y0 < hits[-1].y1 and r.y1 > hits[-1].y0:
                hits[-1] |= r
            else:
                hits.append(r)
        if not hits or (len(hits) > 1 and len(words) <= 6):  # línea corta repetida ("—Sí."): no se sabe cuál
            return None
        box = hits[0]
        tail = [r for r in page.search_for(" ".join(words[-6:])) if r.y0 >= box.y0]
        for n, r in enumerate(tail):  # unas palabras que cruzan de línea dan una pieza por línea
            if n and r.y0 > box.y1 + r.height:  # otra aparición más abajo
                break
            box |= r
        # Todo el ancho de sus líneas: la primera (sangrada) y la última pueden ser más cortas que las de en medio
        top, bottom = box.y0, box.y1
        for x0, y0, x1, y1, *_ in page.get_text("words"):
            middle = (y0 + y1) / 2
            if top <= middle <= bottom:
                box |= pymupdf.Rect(x0, y0, x1, y1)
        return box

    def update_status(self):
        """«Página 34 del PDF · párrafo 12 de 80 · 3.412 palabras»."""
        count, current, words = self.sheet.paragraphs()
        where = f"párrafo {current} de {count}" if current else f"{count} párrafo{'' if count == 1 else 's'}"
        page = self.app.book.blocks[self.source_block()].page
        starts = self.page_starts()
        self.prev_page.setEnabled(any(p < page for p in starts))
        self.next_page.setEnabled(any(p > page for p in starts))
        source = "del original" if self.app.book.origin else "del PDF"
        if self.app.book.origin:  # la página en la que está, no la primera de su archivo
            page = self.source_page(self.source_block()) + 1
        self.status.setText(f"Página {page} {source} · {where} · "
                            f"{words:,} palabra{'' if words == 1 else 's'}".replace(",", "."))

    def page_dirty(self, page, text=None):
        """¿Cambió algo que edit_section lea en esa sección? Líneas en blanco y espacios sobrantes no cuentan.
        text: su dump, si ya se tiene."""
        def lines(text):
            return [line.strip() for line in text.splitlines() if line.strip()]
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

    def sync_web(self):
        """Pregunta a la hoja web si tiene cambios ahora mismo (como mucho 1 s): cerrar la ventana no espera al
        sondeo, y lo escrito en el último medio segundo no contaba."""
        if not self.web_on:
            return
        loop = QEventLoop()
        self.web.call("state", done=lambda st: (self.web_polled(st), loop.quit()))
        QTimer.singleShot(1000, loop.quit)
        loop.exec()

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
                        m = convert.TOKEN.fullmatch(line.strip())
                        if m and (not start + i1 <= int(m[2]) < start + i2 or line.strip() in seen):
                            line = self.object_line(line)
                        seen.add(line.strip())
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

    def save(self, then=None):
        """Aplica solo lo que cambió: un párrafo rehecho pierde su página del PDF, y un título rehecho su tipo.
        then: lo que se hace con el editor ya cerrado (la página nueva)."""
        if getattr(self, "web_on", False):  # lo escrito en la hoja web, primero a la hoja
            self.flush_web(lambda: (self.web_done(), self.save(then)))
            return
        if self.code.isVisible():  # el código, a la hoja como al volver a ella (lo recién escrito, lo deshecho)
            self.toggle_code()
            if self.code.isVisible():  # con un error: avisado, sigue abierto para arreglarlo
                return
        self.keep_history()
        self.dirty_toc = False
        if self.dirty():
            self.saved_paragraphs = self.changed_count()
            edits, titles, kinds, retype = self.changes()
            LOG.info("Editor: guarda %d cambios", len(edits))
            self.dirty_toc = self.toc_ignored
            self.app.apply_edits(edits, self.item, titles, follow=True, kinds=kinds, retype=retype,
                                 heads=[(start, shell) for (start, _), shell in self.shells.items()])
        self.win.done(0)
        if self.dirty_toc:  # se veía como quitado o añadido y se descartaba sin decir nada; tras cerrar el editor: con
            # el aviso abierto en medio de Aceptar, sus temporizadores corrían con el libro ya cambiado
            messagebox.showinfo("Contenido", "En «Contenido» solo se renombran los capítulos: las líneas añadidas o "
                                "quitadas allí no cambian el libro. Para quitar un capítulo, cambia el tipo de su fila "
                                "en la lista.")
        if then:
            then()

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
        m, blocks = convert.TOKEN.fullmatch(line.strip()), self.app.book.blocks
        if not m or not 0 <= int(m[2]) < len(blocks):
            return line
        block = blocks[int(m[2])]
        if block.image:
            return f"[{'Separador' if block.kind == 'break' else 'Imagen'} {self.sheet.store_picture(block.image)}]"
        text = html.unescape(convert.TAGS.sub("", block.html)).strip()
        return text if text and convert.SCENE_BREAK.fullmatch(text) else "* * *"

    def new_page(self):
        """Insertar → «Página nueva…» (créditos, nota del traductor): se guarda lo editado, se crea la página tras
        este capítulo, antes del primero o al final, y el editor se abre en ella."""
        blocks, (start, end) = self.app.book.blocks, self.current
        follows = blocks[end] if start >= 0 and end < len(blocks) else None  # el bloque que va tras este capítulo

        def create(name, lines, where):
            def after_save():
                app, book = self.app, self.app.book
                if where == "Tras este capítulo":
                    # el mismo bloque (guardar no toca lo que sigue al capítulo), o el final del libro
                    at = next((i for i, b in enumerate(book.blocks) if b is follows), len(book.blocks)) \
                        if follows is not None else len(book.blocks)
                else:
                    at = None if where.startswith("Antes") else len(book.blocks)
                k = app.insert_page(name, lines, at=at)
                app.tree.selection_set(str(k))
                TextEditor(app, str(k), *app.section_bounds(k))
            self.save(after_save)
        self.app.add_page(parent=self.win, choices=["Tras este capítulo", "Antes del primer capítulo",
                                                     "Al final del libro"] if start >= 0 else None, done=create)

    def cancel(self, _=None, asked=False):
        if self.web_on and not asked:  # lo último escrito en la web cuenta: se pregunta a la hoja antes
            self.web.call("state", done=lambda st: (self.web_polled(st), self.cancel(asked=True)))
            return
        if self.dirty() and not messagebox.askyesno(
                "Descartar cambios", "El texto tiene cambios sin guardar. ¿Descartarlos?", parent=self.win):
            return
        self.win.done(0)
