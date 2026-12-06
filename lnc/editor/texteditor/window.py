"""Construcción y ciclo de vida de la ventana de edición."""

import contextlib
import os
import re
import tempfile
import time
from datetime import datetime

import shiboken6
from PySide6.QtCore import QEvent, Qt, QTimer
from PySide6.QtGui import QFont, QFontDatabase, QFontMetricsF, QKeyEvent, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QTabBar,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from lnc.editor import editor
from lnc.motor import convert, faithful
from lnc.qt import qtk
from lnc.util import sidefiles
from lnc.qt import theme
from lnc.qt.qtk import Dialog, StatusLabel, messagebox
from lnc.qt.qtk import button as _button, label as _label, row as _row
from lnc.ventana.pages import DEVICES
from lnc.ventana.report import issue_key as _issue_key
from lnc.util.sidefiles import images as _images

from .assistant import AssistantMixin
from .chapter_picker import ChapterPickerMixin
from .chapter_session import ChapterSessionMixin
from .code_view import CodeViewMixin
from .commands import CommandsMixin
from .css_panel import CssPanelMixin
from .epub_device import EPUB_DEVICES, EPUB_FREE, EpubDeviceMixin, _EpubStage
from .language_tools import LanguageToolsMixin
from .navigation_history import NavigationHistoryMixin
from .navigator import NavigatorMixin
from .picture_actions import PictureActionsMixin
from .reviews import ReviewsMixin, _log_work
from .ribbon import RibbonMixin
from .search import SearchMixin
from .settings import EDITOR_DEFAULTS, EDITOR_SIDES, LOG, REGEX_ERRORS, WEB_TAB
from .side_panel import SidePanelMixin, _zoom_bar
from .side_source import SideSourceMixin
from .source_text import SourceTextMixin, _SourceTextView
from .view_toggles import ViewTogglesMixin
from .web import WebMixin


NARROW_CHARS = 75  # «Ancho cómodo»: letras por línea que se leen sin cansar la vista
# Vista → «Letra»: clave -> [familia de la hoja, ¿registrada en Qt?] (Literata va en fonts/, la del EPUB)
SHEET_FONTS = {"sans": ["Segoe UI", True], "serif": ["Literata", False]}
DRAFT_MS = 5000  # el editor escribe su borrador este tiempo después del primer cambio sin guardar


class TextEditor(
    RibbonMixin,
    ChapterPickerMixin,
    ViewTogglesMixin,
    SearchMixin,
    CommandsMixin,
    PictureActionsMixin,
    ReviewsMixin,
    AssistantMixin,
    NavigatorMixin,
    NavigationHistoryMixin,
    CssPanelMixin,
    LanguageToolsMixin,
    WebMixin,
    CodeViewMixin,
    EpubDeviceMixin,
    SourceTextMixin,
    SidePanelMixin,
    SideSourceMixin,
    ChapterSessionMixin,
):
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
        # Esc desarma primero la brocha; la X de la ventana (win.closing) siempre cierra el editor
        # En modo concentración, Esc vuelve a la vista normal antes que nada
        win.on_reject = lambda: (
            self.disarm_painter() if self.painter_mode is not None and not win.closing
            else self.stop_reading() if self.reading is not None
            else self.toggle_focus() if self.focused
            else self.cancel()
        )
        self.focused, self.before_focus = False, []
        QShortcut(QKeySequence("F11"), win, self.toggle_focus)  # también con el foco fuera de la hoja
        QShortcut(QKeySequence("Ctrl+Shift+P"), win, self.open_palette)
        self.reading, self.speaker = None, None  # párrafo que se lee en voz alta (QTextBlock) y la voz (Speaker)
        self.assistant_window = None  # cuadro del asistente IA, si está abierto
        self.painter_format, self.painter_mode = None, None  # formato copiado y modo de brocha ('once' | 'locked')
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
        self.load_issues()
        self.shown_issue, self.issue_kinds = None, None  # issue_kinds: los tipos que recorre F8 (None: todos)
        # Ortografía en vivo: palabras ya enviadas al proceso, las que no están, ignoradas y sugerencias
        self.unknown, self.checked, self.ignored_words, self.suggestions = set(app.unknown), set(), set(), {}
        self.sections = self.outline()
        self.current = None
        self.init_navigation_history()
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
        self.bind_find_keys(self.code)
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
        self.web_base, self.web_section, self.web_rev, self.web_gen = None, None, None, 0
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
            self.web.failed.connect(self.web_failed)
            self.web.menu_at.connect(self.web_menu)
            self.web.died.connect(self.web_died)
            for key, action in (("F7", lambda: self.next_change()), ("F8", lambda: self.next_issue()),
                                ("Alt+F7", lambda: self.next_misspelling()),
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
                                ("Ctrl+Shift+Space", lambda: self.do("insert_symbol", "\u00a0")),
                                ("Ctrl+Alt+Q", lambda: self.do("wrap", "«", "»")),
                                ("Ctrl+Alt+D", lambda: self.do("wrap", "—", "—")),
                                ("Ctrl+Shift+=", lambda: self.do("toggle_sup")),
                                ("Ctrl+=", lambda: self.do("toggle_sub")),
                                ("Ctrl+Shift+>", lambda: self.do("grow_font", 1)),
                                ("Ctrl+Shift+<", lambda: self.do("grow_font", -1)),
                                ("Ctrl+Shift+C", lambda: self.copy_format_action()),
                                ("Ctrl+Shift+V", lambda: self.paste_format_action())):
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
        # oculto guarda su hueco: al aparecer ensanchaba el panel y la hoja se estrechaba y recolocaba su texto
        policy = self.source_note.sizePolicy()
        policy.setRetainSizeWhenHidden(True)
        self.source_note.setSizePolicy(policy)
        self.source_note.hide()
        self.page_label = _label("", "muted")
        self.page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        # Del ancho del texto más largo: al pasar de una ilustración a una página, los botones no se movían de sitio
        self.page_label.setMinimumWidth(max(self.page_label.fontMetrics().horizontalAdvance(text) for text in
                                            ("Página 8888 de 8888", "Ilustración · pág. 8888",
                                             "Párrafo 8888 de 8888")) + 8)
        side = self.side = QWidget()
        side_column = QVBoxLayout(side)
        side_column.setContentsMargins(8, 8, 8, 8)  # con 0 abajo, « ‹ Página n de m › » y − + tocaban la barra de estado
        # «Original»: la página de la que sale el párrafo; «EPUB»: el capítulo como saldrá, con lo que se va escribiendo
        self.side_tabs = QTabBar()
        self.side_tabs.addTab("Original")
        self.side_web = None
        self.epub_box = self.epub_stage = self.web_box = None
        self.device_box = self.device_combo = self.overflow_btn = None
        self.epub_device, self.epub_overflows = None, 0
        from lnc.editor import webview
        if webview.available():
            self.side_tabs.addTab("EPUB")
            self.epub_stage = _EpubStage(self.fit_epub_box, lambda: self.app.dark)
            self.epub_stage.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
            self.side_web = webview.EpubView(self.epub_stage)
        self.side_tabs.setDrawBase(False)
        self.side_tabs.currentChanged.connect(self.show_side)
        self.web_path = os.path.join(tempfile.gettempdir(), f"lnepub-vista-editor-{os.getpid()}.epub")
        side_column.addWidget(self.side_tabs, 0, Qt.AlignmentFlag.AlignLeft)
        side_column.addWidget(self.scroll, 1)
        if self.side_web is not None:
            self.epub_box = QWidget()
            row = QHBoxLayout(self.epub_box)
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(0)
            row.addWidget(self.epub_stage, 1)  # centrada a proporción del lector elegido, o entera en «Libre»
            row.addWidget(self.side_web.bar)
            self.epub_box.hide()
            side_column.addWidget(self.epub_box, 1)
            self.side_web.moved.connect(lambda: self.web_shown() and self.show_web_page(self.side_web))
            self.side_web.page().clicked.connect(self.epub_clicked)
            self.side_web.page().picked.connect(self.epub_picked)
            self.side_web.page().lined.connect(self.epub_line)
            # al borrarse la página Chromium aún contesta (como en WebSheet._ready): cerrado, nada que marcar
            self.side_web.paged.connect(
                lambda _: self.closed or (self.mark_epub(), self.tag_epub(), self.check_epub_overflows()))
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
        self.epub_zoom, self.web_zoom, self.source_zoom = 100, 100, 100  # zoom del panel, cada pestaña el suyo
        # Pestaña «Texto original» al final (sin alterar los índices existentes): solo si hay originales guardados
        self.source_mtime, self.source_done, self.source_by_tr, self.source_by_loose = None, {}, {}, {}
        self.source_drawn, self.source_fast_key, self.source_blocks = None, None, []
        self.source_marked, self.source_mark_key = None, None
        self.text_tab, self.source_text_view = None, None
        if self.load_source_texts():
            self.text_tab = self.side_tabs.addTab("Texto original")
            self.source_text_view = _SourceTextView(self.pick_source_text, self.source_text_menu, self.zoom)
            self.source_text_view.hide()
            side_column.addWidget(self.source_text_view, 1)
        # Fuera, de capítulo en capítulo (hojear página a página era lento para cruzar el libro); dentro, de página
        # ◀◀ y no los de saltar pista: Windows los dibuja como emoji azules
        prev_btn = qtk.ArrowButton(-1, lambda: self.step_section(-1), "Capítulo anterior", double=True)
        next_btn = qtk.ArrowButton(1, lambda: self.step_section(1), "Capítulo siguiente", double=True)
        self.prev_page = qtk.ArrowButton(-1, lambda: self.step_page(-1), "Página anterior")
        self.next_page = qtk.ArrowButton(1, lambda: self.step_page(1), "Página siguiente")
        self.side_zoom_bar = _zoom_bar("del panel", 50, 300, 25, round(self.pdf_zoom * 100), self.set_side_zoom,
                                       width=100, min_width=56)
        self.side_zoom, self.zoom_label = self.side_zoom_bar.slider, self.side_zoom_bar.label
        controls = [prev_btn, self.prev_page, self.page_label, self.next_page, next_btn, self.source_note]
        if self.side_web is not None:
            saved_dev = app.settings.get("editor_device")
            valid_devs = set(DEVICES) | {EPUB_FREE}
            self.epub_device = saved_dev if saved_dev in valid_devs else app.device_var.get()
            if self.epub_device not in valid_devs:
                self.epub_device = 'E-reader 6"'
            self.device_combo = QComboBox()
            for label_text, key in EPUB_DEVICES:
                self.device_combo.addItem(label_text, key)
            self.device_combo.setCurrentIndex(max(0, self.device_combo.findData(self.epub_device)))
            self.device_combo.setToolTip("Tamaño de lector simulado en la vista previa del EPUB")
            self.device_combo.currentIndexChanged.connect(self.epub_device_changed)
            self.device_box = QWidget()
            self.device_box.setLayout(_row(_label("Lector:", "muted"), self.device_combo, spacing=theme.SPACE["tight"]))
            self.device_box.hide()
            self.overflow_btn = _button("", self.goto_epub_overflow, "warn")
            self.overflow_btn.setFlat(True)
            self.overflow_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.overflow_btn.setToolTip("Ir al primer elemento que se sale del ancho del lector")
            self.overflow_btn.hide()
            side_column.addWidget(self.overflow_btn, 0, Qt.AlignmentFlag.AlignLeft)
            controls.append(self.device_box)
        side_column.addLayout(_row(*controls, 1, self.side_zoom_bar))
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
        self.split.addWidget(self.css_panel_widget())
        self.split.addWidget(side)
        self.split.setStretchFactor(2, 1)
        self.split.setStretchFactor(3, 0)
        self.split.setStretchFactor(4, 1)
        # Con navegación, archivos y panel derecho la hoja quedaba en 120 px: un párrafo largo partido letra a letra
        # tardaba 0,16 s por tecla al maquetarse (caos del editor, semilla 23)
        left.setMinimumWidth(360)
        self.split.setCollapsible(2, False)
        self.split.splitterMoved.connect(lambda *_: (self.later("panel", 80, self.redraw),
                                                     self.later("csswidth", 200, self.save_css_width)))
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
        self.set_sheet_font(self.app.settings.get("editor_font", "sans"), save=False)  # pone también el zoom
        # «Todo el libro» (Opciones → Editor): [(inicio, fin)] del capítulo de cada paso de deshacer y de rehacer, en
        # orden; cada capítulo sigue con su deshacer de Qt (book_step)
        self.book_undo, self.book_redo, self._batch_undo = [], [], None
        if self.option("editor_changes"):
            self.show_changes_action.setChecked(True)
        self.open_section(start, end, int(item))
        if not self.nav_box.isHidden() and self.nav_tabs.currentIndex() == 1:
            self.refresh_glossary()
        self.recover_draft()
        if self.option("editor_resume"):
            self.offer_resume()
        # Pestaña del panel: la elegida en Opciones o la última usada (la hoja web se recuerda); se escribe en la hoja
        # hasta que se pulsa en la web
        side = self.option("editor_side")
        if side == "EPUB" and self.side_web is not None:
            self.side_tabs.setCurrentIndex(1)
        elif side == "Texto original" and self.text_tab is not None:
            self.side_tabs.setCurrentIndex(self.text_tab)
        elif self.web is not None and (side == "Hoja web" or side == EDITOR_SIDES[0]
                                       and app.settings.get("editor_web", False)):
            self.side_tabs.setCurrentIndex(WEB_TAB)
        elif self.text_tab is not None and side == EDITOR_SIDES[0] and app.settings.get("editor_source_text", False):
            self.side_tabs.setCurrentIndex(self.text_tab)
        self.forwarding, self.side_keys = False, qtk._Filter(self.win, self.side_key)
        QApplication.instance().installEventFilter(self.side_keys)
        QApplication.instance().focusChanged.connect(self.navigation_focus_changed)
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
        sheet.textChanged.connect(lambda: self.text_tab_shown() and self.later("sourcetext", 200, self.draw_source_text))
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
        self.code.cursorPositionChanged.connect(self.update_code_position)
        sheet.textChanged.connect(lambda: self.later("extra", 250, self.refresh_marks))
        sheet.textChanged.connect(lambda: self.later("spell", 1000, self.check_new_words))
        # La pestaña EPUB: lo escrito, al momento en su párrafo (patch_epub); rehecha entera, al parar de escribir
        sheet.textChanged.connect(lambda: self.web_shown() and not self.web_on and self.later("epublive", 30, self.patch_epub))
        sheet.textChanged.connect(lambda: self.web_shown() and self.later("web", 1200, self.draw_web))
        sheet.command.connect(self.on_command)
        sheet.released.connect(self.on_sheet_release)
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
        self.sync_assistant_menu()
        # el original del panel, tras pintarse la ventana: dibujar su página alargaba lo que la ventana no responde
        qtk.after(0, lambda: not self.closed and shiboken6.isValid(self.win) and self.draw_source())
        sheet.setFocus()

    def focus_page(self):
        """El foco a la hoja a la vista: con la hoja web, a ella (en la de Qt, oculta, se escribía a ciegas)."""
        (self.web if self.web_on else self.sheet).setFocus()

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

    def on_command(self, name):
        """Atajos de la hoja que abren una barra: Ctrl+Alt+K enlace, Ctrl+F buscar, Ctrl+H reemplazar."""
        actions = {"undo": lambda: self.do("undo"), "redo": lambda: self.do("redo"),
                   "copy_format": self.copy_format_action, "paste_format": self.paste_format_action,
                   "link": self.show_link_bar, "reviewed": self.toggle_reviewed, "next_change": self.next_change,
                   "next_issue": self.next_issue, "nav": self.toggle_nav, "focus": self.toggle_focus,
                   "next_misspelling": self.next_misspelling,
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
        self.issue_kinds = None  # sin la barra del aviso, F8 vuelve a todos (show_issue lo repone)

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

    def maximize(self):
        """A pantalla completa y la barra divisoria en el medio (con el tamaño ya maximizado)."""
        if shiboken6.isValid(self.win) and self.win.isVisible():
            self.win.showMaximized()
            qtk.after(0, self.center)

    def center(self):
        """Barra divisoria al medio y el párrafo del cursor a la vista."""
        if shiboken6.isValid(self.split):
            css_w = self.css_panel_width() if hasattr(self, "css_panel") and not self.css_panel.isHidden() else 0
            self.split.setSizes([240, 240, 10 ** 4, css_w, 10 ** 4])  # navegación, archivos, hoja, CSS y panel lateral
            self.sheet.ensureCursorVisible()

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
        command = (mods & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier)
                   or Qt.Key.Key_F1 <= key <= Qt.Key.Key_F35)
        if (not command or event.matches(QKeySequence.StandardKey.Copy)
                or event.matches(QKeySequence.StandardKey.SelectAll)):
            return False
        target = self.code if self.code.isVisible() else self.sheet
        forwarded = QKeyEvent(QEvent.Type.KeyPress, key, mods, event.text())
        self.forwarding = True  # la tecla reenviada pasa otra vez por este filtro
        try:
            QApplication.sendEvent(target, forwarded)
        finally:
            self.forwarding = False
        # lo que la hoja no usa (Mayús+F10, AltGr) sigue al panel: antes se perdía
        return forwarded.isAccepted()

    def on_focus(self, old, new):
        """El cursor pasa de una hoja a otra: a la web, se escribe en ella; a la hoja, lo escrito en la web pasa a la
        hoja antes (y el cursor se queda donde se pulsó)."""
        if self.closed or new is None or not shiboken6.isValid(self.web) or not shiboken6.isValid(self.sheet):
            return
        if new is self.web or self.web.isAncestorOf(new):
            if self.painter_mode is not None:
                self.disarm_painter()
            self.activate_web()
        elif self.web_on and any(new is w or w.isAncestorOf(new) for w in (self.sheet, self.code)):
            if self.leaving is not None:  # ya se está volcando al salir: no lanzar un segundo flush_web
                return
            pos = self.sheet.textCursor().position()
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

    def web_typed(self, text):
        """Se escribió en la hoja web: a la hoja de Qt al momento (el código y el original lo siguen sin salir de la
        web), palabras que revisar, el borrador y la pestaña «EPUB»."""
        if not text or not self.web_on:
            return
        if not self.web_busy and self.web.loaded and self.web_base is not None:  # recargando, el volcado sería viejo
            gen, section = self.web_gen, self.current
            # descarta respuestas tardías si cambió la carga o el capítulo antes de llegar
            self.web.call("dump", done=lambda d: (self.web_on and not self.web_busy and gen == self.web_gen
                                                  and section == self.current and self.web_section == self.current
                                                  and self.take_web(d)))
        self.send_words(text)
        if "draft" not in self.pending:
            self.later("draft", DRAFT_MS, self.write_draft)
        if self.web_shown():
            self.later("web", 1200, self.draw_web)
        self.later("nav", 600, self.refill_nav)

    def option(self, key):
        """Opciones → Editor: lo elegido, o lo de siempre."""
        return self.app.settings.get(key, EDITOR_DEFAULTS[key])

    def page_width(self, percent=None):
        """Ancho máximo de la hoja: crece con la letra, como la página en Word. Con «Ancho cómodo», unas 75 letras
        por línea (lo que se lee sin cansar la vista) con la letra y el zoom de ahora."""
        if self.app.settings.get("editor_narrow"):
            room = 2 * self.sheet.document().documentMargin() + self.sheet.verticalScrollBar().sizeHint().width() + 8
            return int(QFontMetricsF(self.sheet.font()).averageCharWidth() * NARROW_CHARS + room)
        return int(820 * (percent or self.text_zoom.value()) / 100)

    def set_text_zoom(self, percent):
        self.sheet.set_zoom(percent)
        # más ancha solo en pantalla completa, y no con «Ancho cómodo»: es el ancho que se quiere
        share = self.page_share if self.focused and not self.app.settings.get("editor_narrow") else 1.0
        self.sheet.setMaximumWidth(int(self.page_width(percent) * share))
        font = QFont(self.code.font())
        font.setPointSizeF(max(6.0, 9 * percent / 100))  # el código, a la par, conservando monoespaciada
        self.code.setFont(font)
        self.text_zoom_label.setText(f"{percent} %")
        self.zoom_reset_btn.setText(f"{percent} %")

    def toggle_narrow(self):
        """Vista → «Ancho cómodo»: la columna de unas 75 letras, centrada; se recuerda."""
        self.app.settings["editor_narrow"] = self.narrow_btn.isChecked()
        self.app.save_settings()
        self.set_text_zoom(self.text_zoom.value())

    def set_sheet_font(self, key, save=True):
        """Vista → «Letra»: la de la hoja de Qt, sin o con serifa (Literata, la del EPUB); se recuerda. Solo se ve
        así: no cambia el libro. Un EPUB que trae su letra en el CSS se sigue viendo con la suya."""
        if key == "serif" and not SHEET_FONTS["serif"][1]:
            for name in ("literata-400-normal", "literata-400-italic", "literata-700-normal", "literata-700-italic"):
                QFontDatabase.addApplicationFont(str(convert.FONT_DIR / f"{name}.ttf"))
            SHEET_FONTS["serif"][1] = True
        self.sheet.family = SHEET_FONTS.get(key, SHEET_FONTS["sans"])[0]
        if save:
            self.app.settings["editor_font"] = key if key in SHEET_FONTS else "sans"
            self.app.save_settings()
        self.set_text_zoom(self.text_zoom.value())

    def on_desk_event(self, event):
        """En pantalla completa, arrastrar el borde de la hoja la ensancha (o la vuelve a estrechar), igual a los
        dos lados (va centrada): desde el ancho de la página hasta poco antes de las flechas de los lados."""
        kind = event.type()
        # con «Ancho cómodo», el ancho es el elegido: arrastrar el borde lo deshacía con la opción marcada
        if not self.focused or self.app.settings.get("editor_narrow") or kind not in (
                QEvent.Type.MouseMove, QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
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
        self._stop_css_timers()
        self.revert_css_provisional()
        self.close_assistant()
        self.closed = True
        QApplication.instance().removeEventFilter(self.side_keys)
        QApplication.instance().focusChanged.disconnect(self.navigation_focus_changed)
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

    def update_status(self):
        """«Página 34 del PDF · párrafo 12 de 80 · 3.412 palabras»."""
        page = self.app.book.blocks[self.source_block()].page
        starts = self.page_starts()
        if self.text_tab_shown():
            row = next((n for n, s in enumerate(self.sections) if s[1:3] == self.current), None)
            here = self.sheet.textCursor().block().blockNumber()
            self.prev_page.setEnabled(any(n < here for n in self.source_blocks) or (row is not None and row > 0))
            self.next_page.setEnabled(any(n > here for n in self.source_blocks)
                                      or (row is not None and row + 1 < len(self.sections)))
        else:
            self.prev_page.setEnabled(any(p < page for p in starts))
            self.next_page.setEnabled(any(p > page for p in starts))
        if self.update_code_position():
            return
        count, current, words = self.sheet.paragraphs()
        where = f"párrafo {current} de {count}" if current else f"{count} párrafo{'' if count == 1 else 's'}"
        source = "del original" if self.app.book.origin else "del PDF"
        if self.app.book.origin:  # la página en la que está, no la primera de su archivo
            page = self.source_page(self.source_block()) + 1
        self.status.setText(f"Página {page} {source} · {where} · "
                            f"{words:,} palabra{'' if words == 1 else 's'}".replace(",", "."))

    def load_issues(self):
        """Avisos del informe por bloque: la hoja los marca en los párrafos sin cambiar."""
        self.issues = {}
        for issue in self.app.quality_report():
            if issue.block is not None and _issue_key(issue) not in self.app.ignored:
                self.issues.setdefault(issue.block, []).append(issue)

    def new_page(self):
        """Insertar → «Página nueva…» (créditos, nota del traductor): se guarda lo editado, se crea la página tras
        este capítulo, antes del primero o al final, y el editor pasa a ella sin cerrarse."""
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
                self.reload_book(str(k))
            self.save(after_save, stay=True)
        self.app.add_page(parent=self.win, choices=["Tras este capítulo", "Antes del primer capítulo",
                                                     "Al final del libro"] if start >= 0 else None, done=create)
