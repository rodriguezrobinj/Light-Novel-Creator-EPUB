"""Reúne la ventana principal, su arranque y la composición de sus herramientas."""

import logging
import multiprocessing
import os
import pymupdf
import shiboken6
import sys
import tempfile
import time
import traceback
import webbrowser
import zipfile
from PySide6.QtCore import QEvent, QRectF, QSize, QTimer, Qt
from PySide6.QtGui import QFont, QIcon, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMainWindow,
    QMenu,
    QProgressBar,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QTabBar,
    QVBoxLayout,
    QWidget,
)
from lnc.motor import convert
from lnc.qt import qtk, theme
from lnc.qt.qtk import (
    Dialog,
    StatusLabel,
    ask_line as _ask_line,
    button as _button,
    label as _label,
    lock as _lock,
    menu_button as _menu_button,
    messagebox,
    row as _row,
)
from lnc.util import registro, sidefiles, updater
from lnc.util.sidefiles import APP_NAME
from lnc.ventana import options
from lnc.ventana.pages import DEVICES
from pathlib import Path
from .chapters import ChapterMixin
from .constants import FONT_CHOICES, ICON, KEYS, KIND_COLOR, KIND_TAG, LOG, MORE_FIELDS, PROFILES, THUMB_HEIGHT
from .conversion import WATCH_MS
from .delivery import DeliveryMixin
from .editing import EditingMixin
from .epubcheck import EpubCheckMixin
from .files import FilesMixin
from .grammar_tools import GrammarMixin
from .help import DONATE, HelpMixin, SHORTCUTS
from .images import ImageMixin
from .metadata import MetadataMixin, _combo, _fold_icon
from .paths import _dropped_pdf, _sweep_temp
from .preview import PreviewMixin
from .quality import QualityMixin
from .review import ReviewMixin
from .search import SearchMixin, _FindHits
from .settings import SettingsMixin
from .workers import WorkerMixin


class Window(QMainWindow):
    """Ventana principal: pasa a App el cierre (puede cancelarlo) y el PDF que se suelta encima."""
    on_close = on_drop = None

    def __init__(self):
        qtk.app()  # sin QApplication, Qt aborta el proceso al crear la ventana, sin decir nada
        super().__init__()
        self.setAcceptDrops(True)
        self.caption = None

    def showEvent(self, event):
        qtk.use_caption(self)  # barra de título del tema (la de Windows 10 era negra)
        super().showEvent(event)

    def nativeEvent(self, kind, message):
        handled, result = qtk.caption_event(self, kind, message)
        return (handled, result) if handled else super().nativeEvent(kind, message)

    def closeEvent(self, event):
        if self.on_close:  # App.close decide. Su root.close() de dentro no cierra (Qt no cierra dos veces a la
            event.setAccepted(bool(self.on_close()))  # vez): la X de la barra pedía un segundo clic

    def dragEnterEvent(self, event):
        if _dropped_pdf(event.mimeData()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        path = _dropped_pdf(event.mimeData())
        if path and self.on_drop:
            event.acceptProposedAction()
            self.on_drop(path)


def _skeleton_rows(tree):
    """Barras de la lista mientras se analiza: tipo, título de largo variado, lectura y página."""
    def bars(width, height):
        step, header = tree.fontMetrics().height() + 8, tree.header()
        rects = []
        for row in range(height // step):
            y = row * step + step / 2 - 5
            for n in range(4):
                x, w = header.sectionPosition(n), header.sectionSize(n)
                if n == 1:  # el título, alineado a la izquierda y de largo distinto en cada fila
                    rects.append(QRectF(x + 8, y, (w - 16) * (0.4 + 0.12 * (row * 3 % 5)), 10))
                else:
                    rects.append(QRectF(x + w * 0.25, y, w * 0.5, 10))
        return rects
    return bars


def _skeleton_page(view):
    """Barras de una hoja de vista previa mientras se analiza: un título y párrafos de líneas."""
    def bars(width, height):
        w, h = view.size_
        left = (width - w) / 2  # la hoja va centrada arriba (Preview)
        rects, y, n = [QRectF(left + w * 0.25, h * 0.08, w * 0.5, 12)], h * 0.08 + 34, 0
        while w and y + 8 < h * 0.94:
            n += 1
            rects.append(QRectF(left + w * 0.1, y, w * 0.8 * (0.55 if n % 6 == 0 else 1), 7))
            y += 22 if n % 6 == 0 else 14
        return rects
    return bars


def _skeleton_strip(width, height):
    """Miniaturas de la tira mientras se analiza, donde irán las de verdad (Strip: márgenes 4, separación 6)."""
    thumb = int(THUMB_HEIGHT * 0.71)
    return [QRectF(4 + n * (thumb + 6), 4, thumb, THUMB_HEIGHT) for n in range(width // (thumb + 6) + 1)]


class App(
    ReviewMixin, PreviewMixin, ChapterMixin, FilesMixin, WorkerMixin, QualityMixin,
    GrammarMixin, ImageMixin, MetadataMixin, EditingMixin, SearchMixin, DeliveryMixin,
    EpubCheckMixin, SettingsMixin, HelpMixin,
):
    def __init__(self, root):
        self.root, self.book, self.pdf = root, None, None
        self.events = multiprocessing.Queue()  # el proceso de trabajo envía aquí progreso y resultado
        self.done = None                       # qué hacer con el resultado del trabajo en curso
        self.latest = None                     # último progreso (hecho, total) pendiente de pintar
        self.partial = None                    # archivos a medio escribir del trabajo en curso (ver run)
        self.args_file = ""                    # datos del trabajo en curso, para el proceso (ver run)
        self.reports = {}                      # informes de calidad ya calculados (ver quality_report)
        self.editor_save = None                # guarda y cierra el cuadro de edición abierto
        self.view = None                       # última posición del scroll de la lista
        self.pdf_doc = None                    # PDF abierto para la vista previa
        self.preview_path = os.path.join(tempfile.gettempdir(), f"lnepub-vista-{os.getpid()}.epub")
        _sweep_temp()
        # Lo que se escribió en preview_path y ese EPUB ya maquetado ((ancho, alto), documento, páginas): un
        # cambio pedía la vista previa hasta 4 veces y maquetarla cada vez paraba la ventana medio segundo
        self.preview_key, self.preview_doc = None, None
        self.preview_faithful = False  # la vista previa del EPUB es una copia fiel (book.origin): sin portada de la app
        self.pdf_page = 0                      # página del PDF que muestra la vista previa (desde 0)
        self.highlight = None                  # (página, rectángulo) del título seleccionado
        self.epub_page, self.epub_pages = 0, 0  # página mostrada y total de la sección en el EPUB
        self.epub_cut = False                  # la sección seleccionada está en "Quitar"
        self.epub_message = ""                 # aviso de la vista previa del EPUB si la sección no va
        self.thumbs = {}                       # miniaturas dibujadas: página -> tamaño
        self.thumb_job = 0                     # tanda de miniaturas en curso (para cancelarla)
        self.wide = set()                      # filas de ilustraciones dobles (apaisadas)
        self.history = []                      # para deshacer: [(fila, tipo, título) de antes] o copia antes de editar texto
        self.busy = ""                         # qué dice la barra de estado mientras avanza el trabajo
        self.edits, self.analyzed = [], 0      # textos editados [(inicio, fin, texto)] y bloques del análisis
        self.find_target = None                # (página, texto) que la vista previa debe mostrar tras buscar
        self.next_page = 0                     # página de la sección del EPUB al seleccionarla (◀ desde la siguiente: la última)
        self.settings = {}                     # preferencias guardadas (SETTINGS)
        self.last_problems = None              # avisos del último EPUB generado (para el panel de serie)
        self.drag_source = None                # fila que se arrastra para moverla
        self.text_editor = None                # editor de texto abierto (TextEditor), si lo hay
        self.spare_editor = None               # ventana de edición oculta, lista para otro capítulo
        self.result_window = None              # diálogo del último EPUB generado
        self.matches = []                      # resultados de la búsqueda: (bloque, página, texto)
        self.dark = False                      # tema oscuro activo
        self.proc = None
        self.standby = None                    # proceso de trabajo ya arrancado para el siguiente (warm_worker)
        self.book_lock = self.lock_key = None  # candado del libro abierto (ver lock_book)
        self.closed = False                    # ventana cerrada: lo diferido (miniaturas, repintar) ya no se hace
        self._description = ""                 # sinopsis (propiedad description)
        self.replacements = []                 # [[buscar, reemplazo]]; se editan en su propio cuadro
        self.words = []                        # diccionario de la serie: palabras que la ortografía da por buenas
        self.glossary = []                     # glosario de la serie: los nombres como deben ir
        self.tr_glossary = []                  # glosario de traducción de la serie: [[original, traducción]]
        self.snippets = []                     # fragmentos reutilizables de la serie: [{"name": str, "lines": [str]}]
        self.tr_notes = ""                     # personajes y estilo para la IA que traduce, de la serie
        self.comments = []                     # comentarios del revisor: {"text", "page", "note"}; no van al EPUB
        self.editor_at = None                  # bloque del cursor al cerrar el editor: «Lo dejaste en…»
        # _history_key de un capítulo aceptado en el editor -> [el de antes, para su deshacer; el del principio, para
        # «Ver todos los cambios»], como _history_delta. Va en la revisión: sigue al cerrar la aplicación
        self.editor_history = {}
        self.work = {}                         # trabajo en el editor por día: {"AAAA-MM-DD": {"minutes", …}}
        self.alts = {}                         # descripciones de ilustraciones: {convert.image_key: texto}
        # Proceso de las miniaturas de recientes y archivos ya probados (self.thumbs es la tira de páginas)
        self.recent_thumbs, self.thumbs_tried = None, set()
        self.ignored = []                      # avisos del informe que no se muestran (_issue_key)
        self.unknown = set()                   # palabras desconocidas de la última revisión ortográfica
        self.spell_server = None               # proceso de ortografía del editor (spell_process)
        self.lt_server = None                  # LanguageTool local: (proceso, dirección, registro), uno por sesión
        self.grammar_memo = (None, [])         # (lo que mira grammar_issues, sus avisos)
        # ("page", n), ("file", ruta), ("image", k), ("text", "") o None: la que eligió el análisis
        self.cover_choice = None
        self.device_var, self.dark_var = qtk.Var('E-reader 6"'), qtk.Var(False)
        self.theme_var = qtk.Var("Sistema")
        self.title_var, self.author_var, self.series_var, self.volume_var = (qtk.Var() for _ in range(4))
        self.publisher_var, self.translator_var = qtk.Var(), qtk.Var()
        # Datos de la página de créditos y del catálogo: en el panel «Editar datos»
        self.illustrator_var, self.proofreader_var, self.editor_var = qtk.Var(), qtk.Var(), qtk.Var()
        self.original_title_var, self.subjects_var, self.date_var = qtk.Var(), qtk.Var(), qtk.Var()
        for name, _ in MORE_FIELDS:  # «Más datos…»
            setattr(self, f"{name}_var", qtk.Var())
        self.title_image_var = qtk.Var("")  # image_key de la ilustración de la página de título ("" sin ilustración)
        self.synopsis_var, self.endnotes_var = qtk.Var(True), qtk.Var(False)  # página «Sinopsis»; notas al final
        self.note_style_var = qtk.Var("1")  # cómo se ve la llamada de nota (convert.NOTE_STYLES)
        self.heading_font_var = qtk.Var("La del texto")  # convert.HEADING_FONT_CHOICES o «Archivo propio»
        self.heading_font_file_var = qtk.Var("")  # ruta de la fuente propia de títulos
        self.box_style_var = qtk.Var("Sencillo")  # aspecto de los recuadros (convert.BOX_STYLES)
        self.logo_var = qtk.Var("")  # imagen del logo del grupo, en su propia página
        self.lang_var = qtk.Var("es")
        self.autocase_var = qtk.Var(False)
        self.profile_var = qtk.Var("Personalizado")  # fija gris, tamaño de imagen, EPUB 2 y KEPUB
        self.separator_var = qtk.Var("Según el estilo")  # cómo se ven los separadores de escena
        self.separator_icon_var = qtk.Var("")  # SVG del «Icono propio» (convert.trace_svg de la imagen elegida)
        self.separator_before = "Según el estilo"  # al cancelar «Icono propio» sin icono, se vuelve a este
        self.style_var = qtk.Var("Clásico")  # aspecto del EPUB: letra, párrafos e inicio de capítulo
        self.font_var = qtk.Var("Del lector")  # tipografía incrustada (convert.FONTS) o nombre de la propia
        self.font_file_var = qtk.Var("")  # ruta de la fuente propia
        self.typography_var = qtk.Var(True)  # comillas «», puntos suspensivos, raya, espacios
        self.gray_var = qtk.Var(False)  # para e-readers de tinta: pesa menos y se ve igual
        self.shrink_var = qtk.Var(True)  # las imágenes son casi todo el peso del EPUB
        self.shrink_size_var = qtk.Var(convert.SHRINK)  # lado mayor de las imágenes reducidas
        self.trim_var, self.credits_var, self.reading_var = qtk.Var(False), qtk.Var(False), qtk.Var(False)
        self.horizontal_var = qtk.Var(True)  # un EPUB japonés en vertical sale de izquierda a derecha
        self.epub2_var, self.kepub_var = qtk.Var(False), qtk.Var(False)
        self.contents_var = qtk.Var(True)  # página «Contenido» tras la portada, con capítulos y subtítulos
        self.contents_var.listeners.append(lambda: self.book is not None and self.contents_row())  # su fila
        self.echoes_var = qtk.Var(False)  # ecos en el informe: muchos avisos de estilo, solo si se piden
        self.hyphenate_var = qtk.Var(False)  # guiones blandos: el Kindle apenas parte palabras en español
        self.whole_words_var = qtk.Var(False)  # PDF maquetado sin palabras partidas al final de línea
        self.pdf_size_var = qtk.Var("A5")  # tamaño de PDF que sale primero en «PDF ▾»

        root.setWindowTitle(APP_NAME)
        root.on_close, root.on_drop = self.close, self.open_path
        if ICON.exists():
            root.setWindowIcon(QIcon(str(ICON)))
        # A la medida de la pantalla libre: en 1366×768 con la barra de tareas, «Generar EPUB» debe verse
        area = root.screen().availableGeometry()
        # (setGeometry no cuenta la barra de título: unos 32 px encima y 8 de borde debajo)
        width, height = min(1300, area.width() - 20), min(760, area.height() - 48)
        root.setGeometry(area.x() + 10, area.y() + 34, width, height)  # el tamaño al restaurarla
        root.setWindowState(Qt.WindowState.WindowMaximized)  # se abre ocupando la pantalla
        sys.excepthook = self.on_error  # un fallo en un botón o atajo se apunta y se avisa

        central = QWidget()
        root.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Barra superior
        top = QFrame(objectName="topBar")
        self.open_btn = _button("Abrir libro…", self.open_pdf)
        self.open_btn.setToolTip("Abrir un PDF, EPUB o Word (.docx) (Ctrl+O)")
        self.batch_btn = _button("Convertir carpeta…", self.convert_folder)
        self.recent_menu = QMenu(root)
        tools = QMenu(root)
        # Las que trabajan sobre el libro abierto: ocultas sin libro (update_chrome), no un aviso al pulsarlas
        self.book_actions = [tools.addAction(text, action) for text, action in (
            ("Ir al capítulo…\tCtrl+G", self.goto_chapter), ("Informe de calidad…", self.quality),
            ("Ortografía…", self.spelling),
            ("Reemplazos…", self.edit_replacements), ("Glosario…", self.edit_glossary),
            ("Página de personajes…", self.character_page), ("Ilustraciones…", self.images_dialog),
            ("Traducir…", self.translate_book),
            ("Versiones…", self.versions))]
        self.book_actions.append(tools.addSeparator())
        tools.addAction("Panel de serie…", self.series_panel)
        tools.addAction("Volumen recopilatorio…", self.omnibus)
        tools.addAction("Vigilar una carpeta…", self.watch_folder)
        tools.addSeparator()
        tools.addAction("Paleta de comandos…\tCtrl+Mayús+P", self.open_palette)
        self.options_action = tools.addAction("Opciones…\tCtrl+,", lambda: self.open_options())
        tools.addAction("Atajos de teclado…\tF1", self.show_shortcuts)
        tools.addAction("Registro de la aplicación", self.open_log)
        tools.addAction("Buscar actualizaciones…", self.check_updates)
        tools.addSeparator()
        support = tools.addMenu("Apoyar el proyecto")
        for text, url in DONATE:
            support.addAction(text, lambda url=url: webbrowser.open(url))
        self.recent_btn = _menu_button("Recientes", self.recent_menu)
        self.tools_btn = _menu_button("Herramientas", tools)
        self.find_btn = _button("Buscar", self.find)
        self.find_btn.setToolTip("Buscar y reemplazar en el libro (Ctrl+F)")
        top.setLayout(_row(self.open_btn, self.batch_btn, self.recent_btn, self.tools_btn,
                           1, self.find_btn, margins=(10, 8, 10, 8)))  # «Opciones…», solo en Herramientas
        outer.addWidget(top)
        QShortcut(QKeySequence("Ctrl+O"), root, self.open_pdf)
        QShortcut(QKeySequence("Ctrl+F"), root, self.find)
        QShortcut(QKeySequence("Ctrl+G"), root, self.goto_chapter)
        QShortcut(QKeySequence("Ctrl+Shift+P"), root, self.open_palette)
        QShortcut(QKeySequence("Ctrl+,"), root, lambda: self.open_options())
        QShortcut(QKeySequence("F1"), root, self.show_shortcuts)
        # En toda la ventana: tras «Editar texto…» o «Todos» el foco se queda en el botón, no en la lista.
        # Un campo de texto con el foco se queda Ctrl+Z para deshacer lo escrito en él.
        QShortcut(QKeySequence("Ctrl+Z"), root, self.undo)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        self.stack.addWidget(self.empty_page())
        page = QWidget()
        self.stack.addWidget(page)
        body = QVBoxLayout(page)
        body.setContentsMargins(10, 8, 10, 8)  # abajo también: la lista y la tira de páginas tocaban el borde
        body.setSpacing(8)

        # Tarjeta del libro: lo esencial a la vista; «Editar datos» despliega el resto
        card = QFrame(objectName="card")
        self.cover_thumb = QLabel()
        self.cover_thumb.setFixedSize(40, 56)
        # Recortados con «…»: un título de 2000 letras ensanchaba la ventana a 16 000 px
        self.book_title, self.book_line = StatusLabel(objectName="title"), StatusLabel(objectName="muted")
        for label in (self.book_title, self.book_line):
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.data_btn = _button("Editar datos", self.toggle_data)
        # La flecha a la derecha, la misma de «Recientes» y «Herramientas» (el «▾» de texto no se parecía)
        self.data_btn.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.data_btn.setIconSize(QSize(20, 12))  # la flecha mide 12: lo de más es el hueco con el texto (_fold_icon)
        self.data_btn.setStyleSheet("padding-right: 6px;")  # a 9 px del borde, como la de «menu» en el QSS
        text = QVBoxLayout()
        text.setSpacing(2)
        text.addWidget(self.book_title)
        text.addWidget(self.book_line)
        row = _row(self.cover_thumb, text, self.data_btn, margins=(10, 8, 10, 8), spacing=10)
        row.setStretchFactor(text, 1)  # el sitio para el título: con un hueco elástico, el recortado quedaba en 0 px
        card.setLayout(row)
        body.addWidget(card)
        # Con barra de desplazamiento si no cabe: la tarjeta entera subía el alto mínimo de la ventana por encima de la
        # pantalla, y la ventana crecía por debajo de la barra de tareas
        self.data_panel = QScrollArea(objectName="dataScroll")
        self.data_panel.setWidget(self.book_data())
        self.data_panel.setWidgetResizable(True)
        self.data_panel.setFrameShape(QFrame.Shape.NoFrame)
        self.data_panel.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.data_panel.hide()  # va en el sitio de las vistas previas (toggle_data): encima, tapaba la lista
        for var in (self.title_var, self.author_var, self.publisher_var, self.lang_var, self.series_var,
                    self.volume_var):
            var.listeners.append(self.update_header)
        self.lang_timer = None
        self.lang_var.listeners.append(self.lang_changed)
        self.autosave_timer = None
        for var in self.fields().values():  # los datos del libro y sus opciones van en la revisión
            var.listeners.append(self.autosave)

        # Lista a la izquierda, vistas previas a la derecha, con divisor
        split = QSplitter(Qt.Orientation.Horizontal)
        body.addWidget(split, 1)
        left = QWidget()
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        self.find_entry = QLineEdit(placeholderText="Buscar en el libro (Intro)")
        self.find_entry.setClearButtonEnabled(True)
        self.find_count = _label("", "muted")
        self.find_bar = QFrame(objectName="card")
        self.replace_entry = QLineEdit(placeholderText="Reemplazar por")
        self.replace_entry.setClearButtonEnabled(True)
        self.replace_entry.setMinimumWidth(150)  # en ventana pequeña los botones lo dejaban sin sitio para escribir
        # «Cerrar» con palabra: un ✕ al lado del ✕ que vacía el campo no decía cuál cierra la barra
        find_close = _button("Cerrar", self.close_find)
        find_close.setToolTip("Cerrar la búsqueda (Esc)")
        bar = QVBoxLayout(self.find_bar)
        bar.setContentsMargins(6, 4, 6, 4)
        bar.setSpacing(4)
        bar.addLayout(_row(self.find_entry, self.find_count, find_close))
        bar.addLayout(_row(self.replace_entry, _button("Reemplazar", self.replace_found),
                           _button("Reemplazar todo", lambda: self.replace_found(every=True)),
                           _button("Guardar como regla", self.save_rule)))
        self.find_results = QListWidget()
        self.find_results.setMaximumHeight(160)
        self.find_results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.find_results.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.find_hits = _FindHits(self.find_results, lambda: theme.colors(self.dark))
        self.find_results.setItemDelegate(self.find_hits)
        self.find_bar.hide()
        self.find_results.hide()
        column.addWidget(self.find_bar)
        column.addWidget(self.find_results)
        self.tree = qtk.RowList(("inc", "title", "min", "page", "ok"),
                                {"inc": "Tipo", "title": "Título", "min": "Lectura", "page": "Página", "ok": "✓"},
                                {"inc": 112, "min": 64, "page": 60, "ok": 64})  # con el margen de las flechas
        self.tree.setToolTip(SHORTCUTS)
        column.addWidget(self.tree, 1)
        split.addWidget(left)
        self.views = qtk.Box()
        split.addWidget(self.views)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        split.setSizes([470, 700])
        _lock(split)  # la lista tiene su ancho: no se arrastra el divisor
        self.left_pane = left
        qtk.watch(left, lambda e: e.type() == QEvent.Type.Resize and self.fit_tree_columns() and False)
        views = QVBoxLayout(self.views)
        views.setContentsMargins(6, 0, 0, 0)
        views.setSpacing(6)
        self.tabs = QTabBar()
        self.tabs.setUsesScrollButtons(False)
        self.tabs.setExpanding(False)
        for name in ("PDF", "EPUB", "Ambos"):
            self.tabs.addTab(name)
        self.tabs.setCurrentIndex(2)
        self.tabs.currentChanged.connect(lambda _: self.show_panes())
        # otro tamaño de página: el EPUB de la vista previa se rehace con sus ilustraciones a la medida
        device = _combo(self.device_var, list(DEVICES), 10, changed=self.update_preview)
        # «Vistas en oscuro», no «Modo oscuro»: el tema oscuro de la ventana es otra cosa (Opciones → Apariencia)
        dark = qtk.Var.check(self.dark_var, QCheckBox("Vistas en oscuro"))
        dark.setToolTip("Las vistas previas del PDF y del EPUB con fondo oscuro, como el modo noche de los lectores")
        dark.toggled.connect(lambda _: self.book and (self.draw_pdf(), self.draw_epub()))  # las dos vistas
        self.dark_var.listeners.append(self.sync_dark_views)  # el panel «Original» del editor sigue este ajuste
        self.views_head = QWidget()  # se oculta con «Editar datos», que ocupa el sitio de las vistas
        self.views_head.setLayout(_row(self.tabs, 1, device, dark, _button("Editar texto…", self.edit_text),
                                       margins=(0, 0, 0, 0)))
        views.addWidget(self.views_head)
        self.pages = qtk.Box()
        panes = QHBoxLayout(self.pages)
        panes.setContentsMargins(0, 0, 0, 0)
        panes.setSpacing(theme.SPACE["pad"])
        self.pdf_pane, self.pdf_caption, self.pdf_view = self.preview_pane("PDF", self.pdf_step)
        self.epub_pane, self.epub_caption, self.epub_view = self.preview_pane("EPUB", self.epub_step)
        from lnc.editor import webview  # aquí y no arriba: los procesos de trabajo no cargan Chromium
        if webview.available():
            # Oculta y vacía: con ella, la ventana nace preparada para Chromium y Chromium ya está en marcha. Sin
            # ella, abrir «Editar texto…» la volvía a crear y parecía que se cerraba y se abría otra aplicación
            self.chromium = webview.EpubView()
            self.chromium.hide()
            self.epub_pane.layout().addWidget(self.chromium)
        panes.addWidget(self.pdf_pane, 1)
        panes.addWidget(self.epub_pane, 1)
        views.addWidget(self.pages, 1)
        self.strip = qtk.Strip(THUMB_HEIGHT)
        self.strip.clicked.connect(self.jump)
        views.addWidget(self.strip)
        views.addWidget(self.data_panel, 1)
        # Mientras se analiza, lista, hojas y tira muestran su esqueleto: se ve que algo está cargando
        self.loading = False
        self.shimmers = (qtk.Shimmer(self.tree.viewport(), _skeleton_rows(self.tree)),
                         qtk.Shimmer(self.pdf_view, _skeleton_page(self.pdf_view)),
                         qtk.Shimmer(self.epub_view, _skeleton_page(self.epub_view)),
                         qtk.Shimmer(self.strip.viewport(), _skeleton_strip))

        # Barra inferior: opciones del EPUB, estado, avisos y la acción principal
        bottom = QFrame(objectName="bottomBar")
        rows = QVBoxLayout(bottom)
        rows.setContentsMargins(10, 6, 10, 6)
        rows.setSpacing(4)
        self.quality_btn = _button("Calidad…", self.quality)
        self.quality_btn.setEnabled(False)
        self.gen_btn = _button("Generar EPUB…", self.generate, "primary")
        self.pdf_menu = QMenu(root)
        self.pdf_menu.aboutToShow.connect(self.fill_pdf_menu)  # el tamaño preferido puede cambiar en Opciones
        self.fill_pdf_menu()
        self.pdf_btn = _menu_button("PDF", self.pdf_menu)
        self.pdf_btn.setToolTip("El libro maquetado en PDF, con las mismas opciones que el EPUB")
        self.gen_btn.setEnabled(False)
        self.pdf_btn.setEnabled(False)
        self.options_row = QWidget()  # perfil, aspecto y «Generar»: solo con un libro abierto (update_chrome)
        rows.addWidget(self.options_row)
        # Aquí lo que se cambia mirando la vista previa: el lector de destino y el aspecto. El resto, en
        # Herramientas → Opciones
        self.font_last = "Del lector"  # a la que se vuelve si «Otra…» no elige archivo
        self.font_box = _combo(self.font_var, FONT_CHOICES, 8, changed=self.font_changed)
        # «Original» solo con un EPUB de entrada (show_book la pone o la quita): su CSS, sin tocar
        self.style_box = _combo(self.style_var, list(convert.STYLES), 10, changed=self.update_preview)
        self.style_box.setToolTip("«Original»: el aspecto del EPUB abierto, con su CSS y sus fuentes")
        # «Otro…»: el texto que se escriba es el separador, tal cual
        self.separator_box = _combo(self.separator_var, convert.SEPARATOR_CHOICES, 12, changed=self.separator_changed,
                                    other=lambda now: _ask_line(root, "Separador", "Separador de escena (se pone tal "
                                                                "cual entre las escenas):", now))
        self.separator_box.setToolTip("Elige uno, u «Otro…» para escribir el tuyo. «Icono propio»: una imagen tuya "
                                      "(PNG o JPG) hecha icono del color del texto")
        index = qtk.Var.check(self.contents_var, QCheckBox("Índice"))
        index.setToolTip("Página «Contenido» tras la portada, con los capítulos y sus subtítulos")
        self.options_row.setLayout(_row(_label("Perfil:"), _combo(self.profile_var, list(PROFILES), 15,
                                                                 changed=self.apply_profile),
                            _label("Estilo:"), self.style_box,
                            _label("Separador:"), self.separator_box,
                            _label("Letra:"), self.font_box, index, 1, self.pdf_btn, self.gen_btn))
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(160)
        self.status = StatusLabel(objectName="muted")
        # Un estado largo se recorta en vez de ensanchar la ventana más allá de la pantalla
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.cancel_btn = _button("Cancelar", self.cancel_work)  # solo con un trabajo en curso (update_chrome)
        self.cancel_btn.setToolTip("Detiene el trabajo en curso; lo que estaba a medio escribir se borra")
        status_row = _row(self.progress, self.cancel_btn, self.status, self.quality_btn)
        status_row.setStretchFactor(self.status, 1)  # con un hueco elástico al lado, Ignored se quedaba en 0 px
        rows.addLayout(status_row)
        outer.addWidget(bottom)
        self.bottom = bottom

        self.tree.pressed.connect(self.on_click)
        self.tree.double_clicked.connect(self.on_double_click)
        self.tree.released.connect(self.on_drop)
        self.tree.selected.connect(self.update_preview)
        self.tree.verticalScrollBar().valueChanged.connect(lambda _: self.on_scroll())
        for key, kind in KEYS.items():
            self.tree.bind_key(getattr(Qt.Key, f"Key_{key.upper()}"), lambda kind=kind: self.shortcut(kind))
        self.tree.bind_key(Qt.Key.Key_F2, lambda: self.tree.selection() and self.edit_title(self.tree.selection()[0]))
        self.tree.bind_key(Qt.Key.Key_Up, lambda: self.move_selected(-1), Qt.KeyboardModifier.AltModifier)
        self.tree.bind_key(Qt.Key.Key_Down, lambda: self.move_selected(1), Qt.KeyboardModifier.AltModifier)
        self.tree.bind_key(Qt.Key.Key_E, self.edit_text)
        self.tree.bind_key(Qt.Key.Key_R, self.toggle_reviewed)
        self.find_entry.returnPressed.connect(self.search_book)
        self.find_results.currentRowChanged.connect(self.pick_found)
        QShortcut(QKeySequence("Escape"), self.find_bar, self.close_find,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        base = self.tree.font()
        self.fonts = {name: QFont(base) for name in KIND_COLOR}
        self.fonts["dropped"].setItalic(True)
        self.fonts["chapter"].setBold(True)
        self.fonts["subtitle"].setItalic(True)
        self.fonts["cut"].setStrikeOut(True)
        self.fonts["separator"].setItalic(True)
        # Marcos de tamaño fijo: solo cambian si cambia el sitio de las vistas previas, no con cada página
        self.idle_text, self.views_size = "Abre un PDF para ver la vista previa", None
        self.pages.resized.connect(self.on_resize)
        # Valores de fábrica: lo que no esté en «Libros nuevos» (o esté mal escrito) sale de aquí
        self.factory = {key: var.get() for key, var in self.fields().items() if key in options.BOOK_KEYS}
        self.load_settings()
        self.update_chrome()
        self.apply_theme()
        # La señal es de la QApplication y sobrevive a la ventana: cerrada, ya no repinta widgets borrados
        theme.follow(qtk.app(), lambda: self.closed or self.apply_theme())
        self.poller = QTimer()
        self.poller.timeout.connect(self.poll)
        self.poller.start(100)
        qtk.after(2000, self.warm_worker)  # tras abrirse la ventana: arrancarlo no le quita el sitio
        # Carpeta vigilada de la sesión anterior: lo llegado con la ventana cerrada también se convierte
        self.watch, self.watch_sizes, self.watch_skip = "", {}, set()
        watch = self.settings.get("watch")
        if isinstance(watch, str) and watch and Path(watch).is_dir():  # Path("") sería la carpeta actual
            self.watch = watch
        self.watcher = QTimer()
        self.watcher.timeout.connect(self.poll_watch)
        self.watcher.start(WATCH_MS)

    def empty_page(self):
        """Sin PDF abierto: dónde soltarlo, el botón para abrirlo y los recientes con su estado."""
        page = QWidget()
        drop = QFrame(objectName="drop")
        inner = QVBoxLayout(drop)
        inner.setSpacing(theme.SPACE["pad"])
        inner.addStretch(1)
        icon = _label(theme.ICONS["doc"])
        icon.setStyleSheet("font-size: 40pt;")
        link_btn = _button("¿Muchos tomos? Convertir una carpeta entera", self.convert_folder, "link")
        link_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_btn = _button("Abrir libro…", self.open_pdf, "primary")
        open_btn.setToolTip("Abrir un PDF, EPUB o Word (.docx) (Ctrl+O)")
        # Separador con líneas finas a ambos lados de «o» para que no parezca una letra suelta
        or_row = QWidget()
        or_row.setFixedWidth(max(open_btn.sizeHint().width() * 2, 240))
        or_lines = []
        for _ in range(2):
            line = QFrame(objectName="sep")
            line.setFrameShape(QFrame.Shape.HLine)
            line.setFrameShadow(QFrame.Shadow.Plain)
            line.setFixedHeight(1)
            or_lines.append(line)
        or_layout = _row(or_lines[0], _label("o", "muted"), or_lines[1], spacing=theme.SPACE["pad"])
        or_layout.setStretch(0, 1)
        or_layout.setStretch(2, 1)
        or_row.setLayout(or_layout)
        inner.addWidget(icon, 0, Qt.AlignmentFlag.AlignHCenter)
        inner.addSpacing(theme.SPACE["tight"])
        inner.addWidget(_label("Suelta aquí un PDF, EPUB o Word de novela ligera", "big"), 0, Qt.AlignmentFlag.AlignHCenter)
        inner.addWidget(or_row, 0, Qt.AlignmentFlag.AlignHCenter)
        inner.addWidget(open_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        inner.addSpacing(theme.SPACE["pad"])
        inner.addWidget(link_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        inner.addStretch(1)
        recent = QFrame(objectName="card")
        column = QVBoxLayout(recent)
        column.setContentsMargins(theme.SPACE["section"], theme.SPACE["section"],
                                  theme.SPACE["section"], theme.SPACE["section"])
        column.setSpacing(theme.SPACE["pad"])
        column.addWidget(_label("Recientes", "title"))
        self.recent_list = QListWidget()
        self.recent_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)  # tarjetas altas
        self.recent_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.recent_list.itemClicked.connect(lambda item: item.data(Qt.ItemDataRole.UserRole)
                                             and self.open_path(item.data(Qt.ItemDataRole.UserRole)))
        self.recent_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.recent_list.customContextMenuRequested.connect(self.recent_context)
        column.addWidget(self.recent_list, 1)
        # Sin recientes, un aviso en el medio del panel: una línea gris arriba de la lista vacía apenas se veía
        self.recent_empty = QWidget()
        hint = _label("Los PDF y EPUB que abras saldrán aquí con su portada, para volver a ellos con un clic.", "muted")
        hint.setWordWrap(True)
        hint.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        empty_column = QVBoxLayout(self.recent_empty)
        empty_column.addStretch(1)
        empty_column.addWidget(_label("Aún no hay libros recientes", "title"), 0, Qt.AlignmentFlag.AlignHCenter)
        empty_column.addWidget(hint)
        empty_column.addStretch(1)
        column.addWidget(self.recent_empty, 1)
        page.setLayout(_row(drop, recent, margins=(16, 16, 16, 16), spacing=16))
        page.layout().setStretch(0, 3)
        page.layout().setStretch(1, 2)
        return page

    def apply_theme(self):
        """Pone el tema elegido y vuelve a pintar lo que tiene colores propios (lista, vistas previas y diálogos)."""
        self.dark = theme.apply(qtk.app(), self.theme_var.get(), self.settings.get("accent", "Azul"),
                                theme.UI_SIZES.get(self.settings.get("ui_font"), 9))
        if self.spare_editor is not None and not self.spare_editor.can_reuse():
            self.discard_spare_editor()
        colors = theme.kind_colors(self.dark)
        for tag in KIND_TAG.values():
            self.tree.tag_configure(tag, font=self.fonts[tag], foreground=colors[tag])
        self.update_quality()
        self.redraw()
        self.find_results.viewport().update()
        if self.text_editor:
            self.text_editor.recolor(self.dark)
        for name in ("quality_window", "spelling_window", "translate_window", "versions_window"):
            win = getattr(self, name, None)
            if win and shiboken6.isValid(win) and hasattr(win, "recolor"):
                win.recolor(self.dark)
        pal = getattr(self.root, "_palette_window", None)
        if pal and shiboken6.isValid(pal) and hasattr(pal, "recolor"):
            pal.recolor(self.dark)
        if self.book is None:  # las tarjetas de recientes llevan colores del tema
            self.fill_recent()
        self.data_btn.setIcon(_fold_icon(self.dark, not self.data_panel.isHidden()))
        # QToolButton#menu en Fusion es ~1-3 px distinto a QPushButton: igualarlo al alto de los botones vecinos
        bar_h = max(self.open_btn.sizeHint().height(), self.batch_btn.sizeHint().height())
        if bar_h > 0:
            for btn in (self.recent_btn, self.tools_btn, self.titles_btn):
                btn.setFixedHeight(bar_h)
        gen_h = self.gen_btn.sizeHint().height()
        if gen_h > 0:
            self.pdf_btn.setFixedHeight(gen_h)

    def sync_dark_views(self):
        """Sincroniza el panel «Original» del editor abierto con la casilla «Vistas en oscuro» de la ventana."""
        if self.text_editor:
            self.text_editor.sync_side_dark(self.dark_var.get())

    def show_panes(self):
        mode = self.tabs.currentIndex()  # 0 PDF, 1 EPUB, 2 los dos
        self.pdf_pane.setVisible(mode != 1)
        self.epub_pane.setVisible(mode != 0)
        self.views_size = None
        self.redraw()

    def update_chrome(self):
        """Sin libro abierto, solo lo que sirve para empezar: Herramientas, Opciones y la pantalla de inicio (Abrir y
        Convertir ya están en el centro). Las opciones del EPUB, Generar, Calidad, Buscar y Recientes llegan con el
        libro; la barra de progreso y Cancelar solo salen mientras hay un trabajo en curso."""
        has, busy = self.book is not None, self.done is not None
        self.root.setProperty("has_book", has)
        for widget in (self.open_btn, self.batch_btn, self.options_row, self.quality_btn, self.recent_btn, self.find_btn):
            widget.setVisible(has)
        # «Opciones…» siempre en el mismo sitio, con libro o sin él: desaparecía al abrir uno y en su sitio salía «Buscar»
        self.bottom.setVisible(has or busy)
        self.progress.setVisible(busy)
        self.cancel_btn.setVisible(busy)
        loading = not has and busy and self.stack.currentIndex() == 1  # analizando un libro
        if loading != self.loading:
            self.loading = loading
            self.idle_text = "" if loading else "Abre un PDF para ver la vista previa"  # sin aviso bajo las barras
            self.redraw()
            colors = theme.colors(self.dark)
            for shimmer in self.shimmers:
                shimmer.start(colors["line"], colors["shine"]) if loading else shimmer.stop()
        for action in self.book_actions:  # ocultas: en gris, en el tema oscuro parecían activas
            action.setVisible(has)

    def on_error(self, kind, value, tb):
        """Fallo dentro de la ventana (un botón, un atajo): se apunta en errores.log y se avisa, en vez
        de perderse en una consola que el .exe no tiene."""
        path = sidefiles.log_error("".join(traceback.format_exception(kind, value, tb)), tb)
        messagebox.showerror("Algo falló", f"{value or kind.__name__}\n\nEl detalle queda en:\n{path}")

    def close(self):
        """Al cerrar a mitad de un trabajo, detiene el proceso y borra el EPUB a medio escribir.
        False si se canceló (editor de texto con cambios)."""
        editor = self.text_editor
        if editor:
            editor.sync_web()
        if editor and editor.dirty() and not messagebox.askyesno(
                "Cerrar", "El texto que estás editando tiene cambios sin guardar. ¿Cerrar y descartarlos?",
                parent=editor.win):
            editor.win.raise_()
            return False
        if self.translations_running() and not messagebox.askyesno(
                "Cerrar", "Hay una traducción en curso: si sales ahora se pierde el lote que se está traduciendo (hasta "
                          "30 párrafos; lo anterior ya está guardado). ¿Salir igual?"):
            return False
        if not self.save_review() and not messagebox.askyesno(
                "Cerrar", f"{self.status.text()}.\n\n¿Cerrar igual? Se pierde lo revisado desde la última vez que se "
                          "guardó."):
            return False
        if editor:
            editor.reuse_key = None
            editor.win.done(0)
            self.save_review()  # con dónde quedó el editor (editor_at)
        self.discard_spare_editor()
        self.poller.stop()
        self.watcher.stop()
        if self.lang_timer:  # el informe se recalcularía sobre la ventana ya cerrada
            qtk.cancel(self.lang_timer)
        if self.autosave_timer:  # ya se guardó arriba
            qtk.cancel(self.autosave_timer)
        self.save_settings()
        if self.done:
            self.stop_work()
        if self.standby and self.standby[0].is_alive():
            self.standby[0].terminate()
        if self.lt_server and self.lt_server[0].poll() is None:  # Java con ~1 GB: no se queda tras la ventana
            self.lt_server[0].terminate()
        self.thumb_job += 1  # cancela las miniaturas pendientes
        if self.pdf_doc:
            self.pdf_doc.close()
            self.pdf_doc = None
        if self.preview_doc:
            self.preview_doc[1].close()
        Path(self.preview_path).unlink(missing_ok=True)
        self.lock_book(None)
        self.root.on_close, self.closed = None, True
        freezes = getattr(_log_start, "freezes", None)
        LOG.info("Se cierra la ventana · memoria máx. %s MB · %s congelaciones (la peor, %.1f s)",
                 registro.peak_memory_mb(), freezes.count if freezes else 0, freezes.worst if freezes else 0)
        self.root.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)  # libera la ventana y sus diálogos
        self.root.close()
        return True

    def close_tools(self, names):
        """Cierra las ventanas de herramientas abiertas (atributos names; algunas guardan (ventana, …))."""
        for win in (getattr(self, name, None) for name in names):
            win = win[0] if isinstance(win, tuple) else win
            if win and shiboken6.isValid(win):
                win.close()

    def raise_tool(self, name):
        """True si la herramienta name ya está abierta: se trae al frente. Un doble clic abría dos y al abrir otro
        libro solo se cerraba la última; la otra cambiaba el libro nuevo con datos del anterior."""
        win = getattr(self, name, None)
        win = win[0] if isinstance(win, tuple) else win
        if win and shiboken6.isValid(win) and win.isVisible():
            win.raise_()
            win.activateWindow()
            return True
        return False

    def dialog(self, title, modal=False, parent=None):
        """Ventana secundaria con su columna; sin modal, la principal sigue usable (como Toplevel). parent: otra
        ventana encima de la que debe salir (el editor, que es modal)."""
        win = Dialog(parent or self.root)
        win.setWindowTitle(title)
        win.setModal(modal)
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        column = QVBoxLayout(win)
        m = theme.SPACE["section"]
        column.setContentsMargins(m, m, m, m)
        column.setSpacing(theme.SPACE["pad"])
        return win, column

    def show_late(self, win, name):
        """Muestra win, el resultado de un trabajo que tardó, sin quitar el foco a la herramienta que se abrió
        mientras tanto: Ortografía salía encima de «Página de personajes» y se llevaba lo que se escribía."""
        busy = QApplication.activeWindow()
        win.show()
        if busy is not None and busy is not self.root and busy is not win and busy.isVisible():
            busy.raise_()
            busy.activateWindow()
            self.status.setText(f"{name} lista: está detrás de «{busy.windowTitle()}»")


def _log_start():
    """Primera línea de cada sesión en el registro: versiones y si hay Chromium, lo que explica muchos fallos. Los
    avisos de Qt y de Chromium, que en el .exe no tenían dónde salir, también van al registro."""
    import platform

    import PySide6
    from PySide6.QtCore import QtMsgType, qInstallMessageHandler

    from lnc.editor import webview
    levels = {QtMsgType.QtDebugMsg: logging.DEBUG, QtMsgType.QtInfoMsg: logging.INFO,
              QtMsgType.QtWarningMsg: logging.WARNING, QtMsgType.QtCriticalMsg: logging.ERROR,
              QtMsgType.QtFatalMsg: logging.CRITICAL}
    qt_log = logging.getLogger("qt")
    qInstallMessageHandler(lambda kind, context, text: qt_log.log(levels.get(kind, logging.INFO), "%s", text))
    freezes, beat = registro.Freezes(), QTimer()  # la ventana que no responde: cuánto y dónde (registro.Freezes)
    beat.timeout.connect(freezes.beat)
    beat.start(100)
    _log_start.keep, _log_start.freezes = beat, freezes  # vivos mientras dure la app
    qtk.log_actions()  # clics, atajos y ventanas: lo que pasó antes de un fallo
    chromium = "sí" if webview.available() else f"no ({webview.ERROR or 'apagado'})"
    screen = qtk.app().primaryScreen()
    LOG.info("=== %s v%s · %s · Python %s · Qt %s · PyMuPDF %s · %s · Chromium: %s · pantalla %s a %d %% · %s",
             APP_NAME, updater.APP_VERSION, "exe" if getattr(sys, "frozen", False) else "fuente",
             platform.python_version(),
             PySide6.__version__, pymupdf.VersionBind, platform.platform(), chromium,
             f"{screen.size().width()}×{screen.size().height()}" if screen else "?",
             round(100 * screen.devicePixelRatio()) if screen else 100,
             f"argumentos {sys.argv[1:]}" if sys.argv[1:] else "sin argumentos")
    LOG.debug("Preferencias en %s%s", sidefiles.SETTINGS.parent, " (portable)" if sidefiles.SETTINGS.parent.name == "datos" else "")


def _check_chromium(report):
    """Carga una página de prueba en la vista web y escribe en report «ok N» (sus páginas) o el error. 0 si funcionó.
    Sin esto, un .exe sin alguna DLL de Chromium caía en silencio a la vista de MuPDF."""
    import io

    from lnc.editor import webview
    if not webview.available():
        Path(report).write_text(f"sin Chromium: {webview.ERROR}", encoding="utf-8")
        return 1
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr("p.xhtml", '<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml"><head>'
                   '<title>p</title></head><body><p>Prueba de Chromium.</p></body></html>')
    view = webview.EpubView()
    view.resize(300, 400)
    result = []
    view.paged.connect(result.append)
    view.show_file(data.getvalue(), "p.xhtml", (300, 400))
    qtk.after(30000, lambda: result.append(-1))
    with registro.waiting():  # la espera es a propósito: no es una congelación (salía en el registro con 9 s)
        while not result:
            qtk.app().processEvents()
            time.sleep(0.02)
    Path(report).write_text(f"ok {result[0]}" if result[0] > 0 else "Chromium no cargó la página", encoding="utf-8")
    return 0 if result[0] > 0 else 1


def main():
    """Arranca la ventana; lo llama main.py, en la raíz."""
    multiprocessing.freeze_support()  # en el .exe, el proceso de trabajo vuelve a lanzar el ejecutable
    sys.excepthook = lambda kind, value, tb: sidefiles.log_error("".join(traceback.format_exception(kind, value, tb)), tb)
    registro.setup(sidefiles.SETTINGS.parent)
    qtk.app()
    _log_start()
    if sys.argv[1:2] == ["--comprobar-chromium"]:  # /build-exe: que el .exe trae Chromium entero y dibuja una página
        sys.exit(_check_chromium(sys.argv[2] if len(sys.argv) > 2 else "chromium.txt"))
    root = Window()
    window = App(root)
    root.show()
    if len(sys.argv) > 1:  # PDF arrastrado sobre el .exe o "Abrir con…"
        qtk.after(200, window.open_path, sys.argv[1])
    elif window.settings.get("reopen_last"):  # Opciones → Inicio
        last = next((p for p in window.settings.get("recent", []) if isinstance(p, str) and Path(p).is_file()), None)
        if last:
            qtk.after(200, window.open_path, last)
    qtk.after(4000, window.maybe_check_updates)  # una vez al día en el .exe; nunca frena el arranque
    sys.exit(qtk.app().exec())
