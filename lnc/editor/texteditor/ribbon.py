"""Cinta de herramientas y selector de capítulos."""

import threading
import time

import shiboken6
from PySide6.QtCore import QEvent, QPoint, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QFont, QIcon, QKeySequence, QPainter, QPainterPath, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QLayout,
    QMenu, QSizePolicy, QStackedWidget, QTabBar, QToolButton, QVBoxLayout, QWidget,
)

from lnc.motor import convert
from lnc.editor import editor, speech
from lnc.editor.speech import RATES
from lnc.ventana import palette
from lnc.qt import qtk
from lnc.qt import theme
from lnc.qt.qtk import attach as _attach, label as _label, row as _row

from .settings import CHAPTER_WIDTHS, GLYPH, SMALL_GLYPH, STYLES, WEB_TAGS
from .reviews import ECHO_KINDS, NAME_KINDS


# Rayas de los iconos de alineación: (inicio, largo) de cada una, en fracción del ancho
ALIGN_LINES = {theme.ICONS["left"]: [(0, 1), (0, 0.6), (0, 1), (0, 0.6)],
               theme.ICONS["center"]: [(0, 1), (0.2, 0.6), (0, 1), (0.2, 0.6)],
               theme.ICONS["right"]: [(0, 1), (0.4, 0.6), (0, 1), (0.4, 0.6)],
               theme.ICONS["justify"]: [(0, 1), (0, 1), (0, 1), (0, 1)]}


class _VoiceBox(QComboBox):
    voices_ready = Signal(object, object)

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.request = None
        self.setAccessibleName("Voz")
        self.addItem("Automática", "")
        self.setToolTip("Voz de «Leer»: «Automática» elige una del idioma del libro")
        self.setItemData(0, self.toolTip(), Qt.ItemDataRole.ToolTipRole)
        self.setMinimumWidth(self.sizeHint().width())
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.voices_ready.connect(self.add_voices)

    def showEvent(self, event):
        super().showEvent(event)
        if self.request is None:
            self.request = object()
            threading.Thread(target=self.load_voices, args=(self.request,), daemon=True).start()

    def reset(self):
        if self.request is None:
            return
        self.request = None
        while self.count() > 1:
            self.removeItem(self.count() - 1)
        self.setCurrentIndex(0)
        self.view().setMinimumWidth(0)

    def load_voices(self, request):
        voices = speech.installed_voices()
        if shiboken6.isValid(self):
            try:
                self.voices_ready.emit(request, voices)
            except RuntimeError:
                pass  # la ventana se cerró durante la consulta

    def add_voices(self, request, voices):
        if request is not self.request:  # la consulta puede terminar después de cerrar la sesión
            return
        popup = self.view().isVisible()
        if popup:
            self.hidePopup()
        for name, culture in voices:
            short = name.removeprefix("Microsoft ").removesuffix(" Desktop")
            label = f"{short} ({culture})" if culture else short
            self.addItem(label, name)
            self.setItemData(self.count() - 1, label, Qt.ItemDataRole.ToolTipRole)
        if voices:
            labels = (self.itemText(n) for n in range(self.count()))
            self.view().setMinimumWidth(max(self.fontMetrics().horizontalAdvance(label) for label in labels) + 24)
        self.setCurrentIndex(max(0, self.findData(self.settings.get("speech_voice", ""))))
        if popup:
            self.showPopup()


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


class RibbonMixin:
    """Muestra la cinta y ajusta sus controles al espacio."""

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
        tabs.tabBarClicked.connect(lambda _: self.ribbon_pinned or self.later("float_ribbon", 0, self.float_ribbon))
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
        self.format_painter_btn = tool(
            "Copiar\nformato",
            "Copiar formato del cursor y aplicarlo a otro texto; doble clic lo deja fijo hasta Esc "
            "(Ctrl+Mayús+C, Ctrl+Mayús+V)",
            self.click_format_painter, True, icon="style")
        self._painter_dbl = False

        def painter_event(event):
            kind = event.type()
            if kind == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton:
                self._painter_dbl = True
                self.drop_ribbon()
                self.double_click_format_painter()
                self.focus_page()
                self.update_tools()
                return True
            if kind == QEvent.Type.MouseButtonRelease and self._painter_dbl:
                self._painter_dbl = False
                return True
            return False

        qtk.watch(self.format_painter_btn, painter_event)
        # con glifo: al estrecharse la cinta pierde el texto (con él, a 1200 px la cinta se compactaba un nivel más)
        paste_plain = tool("Sin formato", "Pegar sin formato: solo el texto, sin cursiva, colores ni enlaces "
                           "(Ctrl+Alt+V)", lambda: self.do("paste_plain"), glyph="clear", level=1)
        paste_plain.setAccessibleName("Pegar sin formato")
        self.edit_group = group("Edición", [undo_col, self.find_btn, self.format_painter_btn, paste_plain])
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
        mono_font = QFont("Consolas", 10)
        self.mono_btn = tool("Mono", "Letra monoespaciada (<code>): pantallas de estado, mensajes de chat, texto del "
                             "sistema", lambda: self.do("toggle_mono"), True, mono_font)
        self.highlight_btn, _ = menu_tool("Resaltado ▾", "Color de fondo del texto elegido, como un rotulador",
                                          [(name, lambda c=color: self.do("set_highlight", c))
                                           for name, color in theme.HIGHLIGHTS]
                                          + [None, ("Sin resaltado", lambda: self.do("set_highlight", None))])
        self.compact.append((self.highlight_btn, "Resaltado", "Fondo", 1))  # si la cinta no cabe
        letter = [self.family_box, self.mono_btn], [grow, shrink, self.color_btn, self.highlight_btn]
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
        # Solo abre el editor de recuadros: tipo, borde y quitarlo están allí y en la pestaña «Recuadro»
        self.frame_btn = tool("Recuadro", "Editor de recuadros: crea uno nuevo (ventana de estado, carta, nota del "
                              "traductor, cita), mete en uno los párrafos seleccionados o edita el del cursor",
                              self.frame_dialog, True, glyph="frame")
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
        group("Limpiar", [tool("Borrar\nformato", "Quita cursiva, negrita, subrayado, tamaño, color, resaltado y "
                               "monoespaciado de lo elegido; los enlaces y el furigana se quedan",
                               lambda: self.do("clear_format"), icon="clear", short="Borrar"),
                          tool("Párrafo\nnormal", "Restablece los párrafos elegidos a párrafo normal: sin recuadro, lista, "
                               "alineación, espaciado, clase del original ni formato de letra",
                               lambda: self.on_sheet(self.sheet.reset_paragraph), icon="reset", short="Normal")])
        spacing, _ = menu_tool("Espaciado", "Espacio arriba o abajo de los párrafos elegidos (dedicatorias, cartas, "
                               "cambios suaves de escena) sin meter párrafos vacíos", [
            ("Normal", lambda: self.on_sheet(lambda: self.sheet.set_spacing(False, False))),
            ("Espacio arriba", lambda: self.on_sheet(lambda: self.sheet.set_spacing(True, False))),
            ("Espacio abajo", lambda: self.on_sheet(lambda: self.sheet.set_spacing(False, True))),
            ("Espacio arriba y abajo", lambda: self.on_sheet(lambda: self.sheet.set_spacing(True, True)))],
            icon="spacing")
        group("Sangría y saltos", [indent, spacing, tool("Salto de\nlínea", "Nueva línea dentro del mismo párrafo, como "
                                                         "en una carta o un poema (Mayús+Intro)",
                                                         lambda: self.do("insert_line_break"), icon="newline",
                                                         short="Salto")])
        group("Japonés", [tool("Furigana", "Lectura pequeña encima de un nombre o una palabra japonesa (<ruby>): "
                                           "elige el texto y escribe su lectura. Con el cursor en uno, cambia su "
                                           "lectura o, vacía, lo quita", lambda: self.add_ruby(), icon="ruby")])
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
            ("— — Inciso de diálogo\tCtrl+Alt+D", lambda: self.do("wrap", "—", "—")),
            ("¿ ? Pregunta", lambda: self.do("wrap", "¿", "?")), ("¡ ! Exclamación", lambda: self.do("wrap", "¡", "!")),
            ("– Semirraya, para rangos (10–20)", lambda: self.do("insert_symbol", "–")),
            ("Espacio duro: no parte «Capítulo 1» ni «100 %»\tCtrl+Mayús+Espacio",
             lambda: self.do("insert_symbol", "\u00a0")), None,
            ("Corregir tipografía del capítulo", lambda: self.on_sheet(self.fix_typography))], icon="symbols")
        # Los de habilidades, rangos y ventanas de sistema; los corchetes rodean lo elegido, como las comillas
        light = self.symbols_btn.menu().addMenu("Símbolos de novela ligera")
        self.symbols_btn.menu().insertMenu(self.symbols_btn.menu().actions()[-2], light)
        for glyph in ("★", "☆", "♪", "♥", "♦", "♠", "♣", "※", "❖"):
            light.addAction(glyph, lambda g=glyph: (self.drop_ribbon(), self.do("insert_symbol", g), self.focus_page()))
        light.addSeparator()
        for opening, closing in (("【", "】"), ("『", "』"), ("「", "」")):
            light.addAction(f"{opening} {closing}", lambda a=opening, b=closing: (self.drop_ribbon(), self.do("wrap", a, b),
                                                                                  self.focus_page()))
        self.break_btn, _ = menu_tool("Separador", "Separador de escena tras el párrafo, o los del libro hechos "
                                      "icono (una silueta del color del texto)", [
            ("Separador de escena", lambda: self.do("insert_break")), None,
            ("Separadores del libro como icono", self.icon_separators),
            ("Icono propio desde una imagen…", self.own_icon_separator)], icon="scene")
        self.snippets_btn, self.snippets_menu = menu_tool(
            "Fragmentos", "Insertar fragmentos guardados de la serie o guardar la selección actual como fragmento",
            [], icon="files")
        self.snippets_menu.aboutToShow.connect(self.fill_snippets_menu)
        self.fill_snippets_menu()
        # «Enlace» con el texto: en «Estructura» (con los capítulos) no se buscaba ahí
        group("Texto y símbolos", [self.symbols_btn, self.break_btn, self.snippets_btn,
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
        chapter_tools, _ = menu_tool("Capítulo", "Una página nueva, dividir el capítulo en el cursor, unirlo con el "
                                     "siguiente (su título queda como subtítulo: en la lista vuelve a ser capítulo) o un "
                                     "capítulo nuevo con el título oculto (en el índice, no en la página)", [
            ("Página nueva…   (créditos, nota del traductor: un capítulo propio)", self.new_page),
            ("Dividir el capítulo aquí", self.show_split_bar),
            ("Unir con el capítulo siguiente   (su título queda como subtítulo)", self.merge_next),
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
            ("Aviso siguiente\tF8", self.next_any_issue),
            ("Diálogos sospechosos (F8 para el siguiente)", self.next_dialog),
            ("Glosario y nombres (F8 para el siguiente)", lambda: self.next_of(NAME_KINDS)),
            ("Ecos y repeticiones (F8 para el siguiente)", lambda: self.next_of(ECHO_KINDS))], icon="warn")
        for menu in (self.changes_menu, self.issues_menu):  # primera línea: el recuento, que no se pulsa
            info = QAction("", menu)
            info.setEnabled(False)
            menu.insertAction(menu.actions()[0], info)
            menu.insertSeparator(menu.actions()[1])
        self.changes_menu.addSeparator()
        self.show_changes_action = self.changes_menu.addAction("Mostrar cambios")
        self.show_changes_action.setCheckable(True)
        self.show_changes_action.toggled.connect(self.set_show_changes)
        self.comments_btn, self.comments_menu = menu_tool("Comentario", "Comentarios del revisor en los párrafos: se ven "
                                                          "de fondo amarillo, salen en el informe y al exportarlo", [
            ("Añadir o editar comentario…", self.comment_here),
            ("Comentario siguiente", self.next_comment), None,
            ("Quitar los comentarios de este capítulo…", self.clear_comments)], icon="comment")
        info = QAction("", self.comments_menu)
        info.setEnabled(False)
        self.comments_menu.insertAction(self.comments_menu.actions()[0], info)
        self.comments_menu.insertSeparator(self.comments_menu.actions()[1])
        group("Revisión", [self.changes_btn, self.issues_btn, self.comments_btn])
        self.grammar_btn, _ = menu_tool("Gramática", "LanguageTool revisa la gramática del capítulo abierto y F8 pasa "
                                        "por sus avisos (el motor se elige en Opciones → Ortografía)", [
            ("Revisar este capítulo", self.check_chapter_grammar),
            ("Aviso de gramática siguiente", self.next_grammar)])
        # pequeños y en dos filas: grandes, «Revisar» pasaba a ser la pestaña más ancha y la cinta no se estrechaba
        group("Corrección", [tool("Ortografía", "Siguiente palabra subrayada desde el cursor, con sus sugerencias "
                                  "(Alt+F7)", self.next_misspelling, glyph="spell", level=2)], [self.grammar_btn])
        self.assistant_btn = qtk.menu_button("IA", self.build_assistant_menu())
        self.assistant_btn.setToolTip("Asistente IA sobre la selección o el párrafo del cursor")
        group("Asistente", [self.assistant_btn])
        group("Estadísticas", [tool("Estadísticas…", "Palabras, párrafos, minutos de lectura y diálogo del capítulo y "
                                  "del libro", lambda: self.flush_web(self.show_stats) if self.web_on else self.show_stats(),
                                  icon="stats")])
        self.read_btn = tool("Leer", "Leer en voz alta desde el párrafo del cursor, para corregir de oído "
                             "(Esc, un clic o el mismo botón para parar)", self.toggle_reading, True, icon="read")
        self.rate_box = QComboBox()
        self.rate_box.addItems(list(RATES))
        self.rate_box.setToolTip("Velocidad de «Leer»: más lenta para corregir de oído, más rápida para repasar")
        saved = self.app.settings.get("speech_rate")
        self.rate_box.setCurrentText(saved if saved in RATES else "Normal")
        self.rate_box.activated.connect(lambda n: (self.set_speech_rate(self.rate_box.itemText(n)), sheet.setFocus()))
        self.voice_box = _VoiceBox(self.app.settings)
        self.voice_box.activated.connect(lambda n: (self.set_speech_voice(self.voice_box.itemData(n)), self.focus_page()))

        # en columna, sin rótulos al lado: con ellos la cinta no cabía en 800 px (el grupo ya se llama «Voz»)
        speech_controls = QVBoxLayout()
        speech_controls.setContentsMargins(0, 0, 0, 0)
        speech_controls.setSpacing(2)
        speech_controls.addStretch(1)
        speech_controls.addWidget(self.rate_box)
        speech_controls.addWidget(self.voice_box)
        speech_controls.addStretch(1)
        group("Voz", [self.read_btn, speech_controls])

        page("Vista")
        self.nav_btn = tool("Navegación", "Panel con la navegación del capítulo y el glosario de la serie (F9)",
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
        self.marks_btn = tool("Marcas", "Marcas de formato, como ¶ en Word: · espacios, ° espacios duros, ↵ saltos de "
                              "línea, ¶ fin de párrafo y # anclas", self.toggle_marks, True, icon="marks")
        group("Mostrar", [self.nav_btn, self.files_btn, self.marks_btn, checks])
        self.side_btn = tool("Panel\nlateral", "Muestra u oculta el panel de la derecha (original, EPUB, hoja web)",
                             self.toggle_side, True, icon="side")
        self.side_btn.setChecked(True)
        group("Ventana", [tool("Concentración", "Modo concentración: solo la hoja a pantalla completa (F11)",
                               self.toggle_focus, icon="focus"), self.side_btn])

        # Pestaña contextual: solo visible mientras el cursor esté dentro de una tabla (update_table_tab)
        self.table_tab = tabs.count()
        page("Tabla")
        group("Filas y columnas",
              [tool("Fila arriba", "Insertar una fila vacía encima de la del cursor",
                    lambda: self.on_sheet(lambda: self.sheet.insert_row(True)), glyph="menu_open", level=1),
               tool("Fila abajo", "Insertar una fila vacía debajo de la del cursor",
                    lambda: self.on_sheet(lambda: self.sheet.insert_row(False)), glyph="menu", level=1),
               tool("Eliminar fila", "Eliminar la fila del cursor (si es la última, quita la tabla)",
                    lambda: self.on_sheet(self.sheet.delete_row), glyph="minus", level=1)],
              [tool("Columna izq.", "Insertar una columna vacía a la izquierda de la del cursor",
                    lambda: self.on_sheet(lambda: self.sheet.insert_column(True)), glyph="prev", level=1),
               tool("Columna der.", "Insertar una columna vacía a la derecha de la del cursor",
                    lambda: self.on_sheet(lambda: self.sheet.insert_column(False)), glyph="next", level=1),
               tool("Eliminar col.", "Eliminar la columna del cursor (si es la última, quita la tabla)",
                    lambda: self.on_sheet(self.sheet.delete_column), glyph="minus", level=1)])
        self.table_merge_btn = tool("Unir celdas", "Unir las celdas elegidas en una: a lo ancho, a lo alto o un rectángulo",
                                    lambda: self.on_sheet(self.sheet.merge_cells), glyph="join", level=1)
        self.table_split_btn = tool("Separar celdas", "Separar la celda unida del cursor en sus celdas",
                                    lambda: self.on_sheet(self.sheet.split_cell), glyph="split", level=1)
        self.table_valign_btn, _ = menu_tool(
            "Alinear en la celda ▾", "Alineación vertical del texto dentro de la celda", [
                ("Arriba", lambda: self.on_sheet(lambda: self.sheet.valign_cells("a"))),
                ("En medio", lambda: self.on_sheet(lambda: self.sheet.valign_cells("m"))),
                ("Abajo", lambda: self.on_sheet(lambda: self.sheet.valign_cells("b"))),
                None,
                ("Centrado en medio (horizontal y vertical)", lambda: self.on_sheet(self.sheet.center_cells)),
            ])
        self.table_cell_bg_btn, self.table_cell_bg_menu = menu_tool(
            "Color celda ▾", "Color de fondo de las celdas seleccionadas", [])
        self.table_cell_bg_menu.addAction("Sin color", lambda: self.on_sheet(lambda: self.sheet.set_cell_bg(None)))
        self.table_cell_bg_menu.addSeparator()
        for label, hex_col in (("Azul noche", "#001248"), ("Pizarra", "#1a2433"), ("Crema", "#fbf6e9"),
                               ("Gris suave", "#ececec"), ("Verde suave", "#e8f5e9"), ("Rojo suave", "#fdecea")):
            self.table_cell_bg_menu.addAction(
                label, lambda c=hex_col: self.on_sheet(lambda: self.sheet.set_cell_bg(c)))
        group("Celdas", [self.table_merge_btn, self.table_split_btn], [self.table_valign_btn, self.table_cell_bg_btn])
        self.table_head_btn = tool("Cabecera", "Primera fila de cabecera (negrita y sombreada)",
                                   lambda: self.on_sheet(self.sheet.toggle_head), True, icon="files")
        self.table_borders_btn, borders_menu = menu_tool(
            "Bordes", "Bordes y estilo de borde de la tabla",
            [(name, lambda n=name: self.on_sheet(lambda: self.sheet.quick_borders(n)))
             for name in convert.BORDER_PRESETS],
            icon="frame")
        borders_menu.addSeparator()
        bstyle_menu = borders_menu.addMenu("Estilo de borde")
        for code, label in (("", "Sólido"), *convert.TABLE_BORDER_STYLES.items()):
            bstyle_menu.addAction(label, lambda b=code: self.on_sheet(lambda: self.sheet.set_table_border_style(b)))
        cell_b_menu = borders_menu.addMenu("Celdas elegidas")
        for label, edge, spec in (
            ("Sin borde arriba", "top", {"style": "none"}),
            ("Sin borde abajo", "bottom", {"style": "none"}),
            ("Sin borde izquierda", "left", {"style": "none"}),
            ("Sin borde derecha", "right", {"style": "none"}),
            ("Sin bordes (selección)", "all", {"style": "none"}),
        ):
            cell_b_menu.addAction(label, lambda e=edge, s=spec: self.on_sheet(lambda: self.sheet.set_cell_borders(e, s)))
        cell_b_menu.addSeparator()
        for label, edge, spec in (
            ("Borde arriba (sólido)", "top", {"style": "solid", "width": 1, "color": ""}),
            ("Borde abajo (sólido)", "bottom", {"style": "solid", "width": 1, "color": ""}),
            ("Borde abajo (doble)", "bottom", {"style": "double", "width": 3, "color": ""}),
            ("Borde exterior", "outer", {"style": "solid", "width": 1, "color": ""}),
            ("Todos los bordes", "all", {"style": "solid", "width": 1, "color": ""}),
        ):
            cell_b_menu.addAction(label, lambda e=edge, s=spec: self.on_sheet(lambda: self.sheet.set_cell_borders(e, s)))
        cell_b_menu.addSeparator()
        cell_b_menu.addAction("Restablecer bordes de la selección",
                              lambda: self.on_sheet(lambda: self.sheet.set_cell_borders("reset")))
        borders_menu.addSeparator()
        borders_menu.addAction("Bordes individuales…", lambda: self.table_dialog(borders_tab=True))
        self.table_style_btn, self.table_style_menu = menu_tool(
            "Estilo", "Aspecto visual, ancho y posición de la tabla en la hoja y en el EPUB", [], icon="style")
        style_group = QActionGroup(self.table_style_menu)
        style_group.setExclusive(True)
        self.table_style_actions = {}
        for code, label in (("", "Normal"), *convert.TABLE_STYLES.items()):
            action = self.table_style_menu.addAction(
                label, lambda s=code: (self.drop_ribbon(), self.on_sheet(lambda: self.sheet.set_table_style(s)),
                                       self.focus_page(), self.update_tools()))
            action.setCheckable(True)
            action.setChecked(code == "")
            style_group.addAction(action)
            self.table_style_actions[code] = action
        self.table_style_menu.addSeparator()
        layout_menu = self.table_style_menu.addMenu("Ancho y posición")
        for label, w, p in (("100 % (ancho completo)", 100, ""),
                            ("80 % centrada", 80, "pos-centro"),
                            ("60 % centrada", 60, "pos-centro"),
                            ("80 % a la derecha", 80, "pos-derecha")):
            layout_menu.addAction(label, lambda w=w, p=p: self.on_sheet(lambda: self.sheet.set_table_layout(w, p)))
        group("Formato", [self.table_head_btn, self.table_borders_btn, self.table_style_btn])
        # pequeños, en dos filas: con botones grandes era la pestaña más ancha y la cinta no cabía en 1366 px
        self.table_to_frame_btn = tool(
            "Convertir a recuadro", "Convertir esta tabla en un recuadro",
            lambda: self.on_sheet(lambda: (self.sheet.table_to_frame(), self.update_tools())), glyph="frame", level=1)
        group("Tabla", [tool("Editar tabla…", "Editor visual de la tabla actual", self.table_dialog, glyph="table",
                             level=1), self.table_to_frame_btn],
              [tool("Quitar tabla", "Quitar la tabla entera del texto",
                    lambda: self.on_sheet(self.sheet.delete_table), glyph="close", level=1)])
        tabs.setTabVisible(self.table_tab, False)

        # Pestaña contextual: solo visible mientras el cursor esté dentro de un recuadro (update_frame_tab)
        self.frame_tab = tabs.count()
        page("Recuadro")
        self.frame_kind_btn, self.frame_kind_menu = menu_tool(
            "Tipo", "Tipo de recuadro en el EPUB y en la hoja", [], icon="frame")
        kind_group = QActionGroup(self.frame_kind_menu)
        kind_group.setExclusive(True)
        self.frame_kind_actions = {}
        for code, label in (("", "Normal"), *convert.BOX_KINDS.items()):
            action = self.frame_kind_menu.addAction(
                label, lambda k=code: (self.drop_ribbon(), self.on_sheet(lambda: self.sheet.set_frame_kind(k)),
                                       self.focus_page(), self.update_tools()))
            action.setCheckable(True)
            action.setChecked(code == "")
            kind_group.addAction(action)
            self.frame_kind_actions[code] = action
        group("Tipo", [self.frame_kind_btn])
        self.frame_border_btn, self.frame_border_menu = menu_tool(
            "Borde", "Borde del recuadro en el EPUB y en la hoja", [], icon="style")
        border_group = QActionGroup(self.frame_border_menu)
        border_group.setExclusive(True)
        self.frame_border_actions = {}
        for code, label in (("", "De su tipo"), *convert.FRAME_BORDERS.items()):
            action = self.frame_border_menu.addAction(
                label, lambda b=code: (self.drop_ribbon(), self.on_sheet(lambda: self.sheet.set_frame_border(b)),
                                       self.focus_page(), self.update_tools()))
            action.setCheckable(True)
            action.setChecked(code == "")
            border_group.addAction(action)
            self.frame_border_actions[code] = action
        group("Borde", [self.frame_border_btn])
        self.frame_to_table_btn = tool(
            "Convertir a tabla", "Convertir este recuadro en una tabla",
            lambda: self.on_sheet(lambda: (self.sheet.frame_to_table(), self.update_tools())), glyph="table", level=1)
        group("Recuadro",
              [tool("Editar recuadro…", "Editor visual del recuadro actual", self.frame_dialog, glyph="frame", level=1),
               tool("Salir del recuadro", "Insertar un párrafo normal debajo del recuadro",
                    self.exit_frame, glyph="newline", level=1)],
              [self.frame_to_table_btn,
               tool("Quitar recuadro", "Sacar todos los párrafos de este recuadro",
                    lambda: self.on_sheet(self.sheet.unframe_box), glyph="close", level=1)])
        tabs.setTabVisible(self.frame_tab, False)

        for row in self.ribbon_rows:
            row.addStretch(1)

        # A la derecha de las pestañas, como «Compartir» en Word: dónde estás y a dónde ir, en cualquier pestaña.
        # Sin ◀ ▶: ya están bajo la página del PDF (◀◀ ▶▶) y con Ctrl+RePág y Ctrl+AvPág
        QShortcut(QKeySequence("Ctrl+PgUp"), self.win, lambda: self.step_section(-1))
        QShortcut(QKeySequence("Ctrl+PgDown"), self.win, lambda: self.step_section(1))
        self.chapter_btn = QToolButton(objectName="menu")  # ▾ como los demás botones con menú
        self.chapter_btn.setToolTip("Ir a otro capítulo")
        self.back_btn = self.history_button("←", "Atrás (Alt+←)", "Atrás", -1)
        self.forward_btn = self.history_button("→", "Adelante (Alt+→)", "Adelante", 1)
        self.review_btn = tool("✓", "Marca el capítulo como revisado y pasa al siguiente sin revisar (Ctrl+Intro)",
                               self.toggle_reviewed, True)
        # fijo: el tema solo nombra al mostrarse un botón sin letras, y este pasa de «✓ Revisado · 3/25» a «✓» al
        # compactarse la cinta (abierto ancho y luego estrechado, el lector leía «marca de verificación»)
        self.review_btn.setAccessibleName("Marca el capítulo como revisado y pasa al siguiente sin revisar")
        self.tabs_row = _row(tabs, 1, self.back_btn, self.forward_btn, self.chapter_btn, self.review_btn, spacing=6)
        column.addLayout(self.tabs_row)
        column.addWidget(pages)
        self.chapters_popup()
        if self.app.settings.get("editor_marks"):  # las marcas de formato, como se dejaron
            self.marks_btn.setChecked(True)
            sheet.show_marks(True)
        return bar

    def recolor(self, dark):
        """Tema cambiado con el editor abierto: iconos de la cinta, colores de la hoja, código y panel de archivos."""
        self.colors = theme.colors(dark)
        editor.formats.LINK_COLOR = self.colors["acc"]
        self.sheet.tags = theme.editor_tags(dark)
        self.sheet.dark = bool(dark)
        seen = set()
        for page in self.pages.values():
            seen.add(id(page["look"]))
            page["look"].dark = bool(dark)
            page["look"].set_tags(self.sheet.tags)
        if id(self.sheet.look) not in seen:
            self.sheet.look.dark = bool(dark)
            self.sheet.look.set_tags(self.sheet.tags)
        self.sheet.viewport().update()
        self.code.set_colors(theme.code_colors(dark))
        self.recolor_css_panel(dark)
        if self.show_changes_action.isChecked():  # lo puesto y lo quitado, con los colores del tema
            self.set_show_changes(True)
        for n in range(self.files.topLevelItemCount()):
            group_item = self.files.topLevelItem(n)
            for m in range(group_item.childCount()):
                group_item.child(m).setForeground(1, QColor(self.colors["muted"]))
        if hasattr(self, "glossary_tree") and shiboken6.isValid(self.glossary_tree):
            muted = QColor(self.colors["muted"])
            for n in range(self.glossary_tree.topLevelItemCount()):
                group_item = self.glossary_tree.topLevelItem(n)
                for m in range(group_item.childCount()):
                    group_item.child(m).setForeground(1, muted)
        self.refresh_marks()
        if self.shown_issue is not None:
            self.issue_title.setStyleSheet(f"color: {theme.level_colors(dark)[self.shown_issue.level]};")
        if self.text_tab_shown():
            self.draw_source_text()
        for button, glyph, size in self.glyphs:
            if shiboken6.isValid(button):
                button.setIcon(_glyph_icon(glyph, self.glyph_color(glyph), size))
        if self.web is not None and self.web.dark != (self.side_dark or dark):
            self.web.set_dark(self.side_dark or dark)  # la hoja web sigue al tema, como la hoja de la izquierda
        pal = getattr(self.win, "_palette_window", None)
        if pal and shiboken6.isValid(pal) and hasattr(pal, "recolor"):
            pal.recolor(dark)
        if getattr(self, "assistant_window", None) is not None and shiboken6.isValid(self.assistant_window):
            self.assistant_window.recolor()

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
                # Fila de pestañas y cinta por separado (+20 de márgenes): con la ventana aún oculta, Qt no rehacía
                # la medida de ribbon_bar, todos los niveles medían como el primero y, si este no cabía, quedaba el
                # último (solo iconos). La cinta oculta tampoco está dentro de ribbon_bar
                self.tabs_row.invalidate()
                if max(self.tabs_row.sizeHint().width(), self.ribbon_pages.sizeHint().width()) + 20 <= room:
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
        # Las pestañas ocultas guardaban el ancho de antes en sus filas de botones: se medía el de otro nivel
        for row in self.ribbon_rows:
            for layout in [row] + row.parentWidget().findChildren(QLayout):
                layout.invalidate()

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

    def open_palette(self):
        """Paleta de comandos del editor (Ctrl+Mayús+P): cinta y botones de la ventana."""
        extra = (palette.Command("Modo concentración", "Vista › Modo concentración", "F11",
                                 True, "", self.toggle_focus),)
        return palette.show(self, extra=extra)

    def update_tools(self):
        """La cinta sigue al cursor, como en Word: N y K marcadas si lo están, y el estilo del párrafo."""
        if not shiboken6.isValid(self.sheet) or not shiboken6.isValid(self.style):
            return
        self.update_table_tab()
        self.update_frame_tab()
        if getattr(self, "web_on", False):
            st = self.web_state
            for button, key in ((self.bold_btn, "bold"), (self.italic_btn, "italic"), (self.underline_btn, "underline"),
                                (self.strike_btn, "strike"), (self.sup_btn, "sup"), (self.sub_btn, "sub"),
                                (self.caps_btn, "sc"), (self.frame_btn, "frame"), (self.mono_btn, "mono")):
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
        justified = self.sheet.is_justified()
        self.justify_btn.setChecked(justified)
        self.sup_btn.setChecked(self.sheet.is_sup())
        self.caps_btn.setChecked(self.sheet.is_small_caps())
        self.mono_btn.setChecked(self.sheet.is_mono())
        # como en la hoja web: justificado no es también «Izquierda»
        self.left_btn.setChecked(not justified and not self.sheet.is_centered() and not self.sheet.is_right())
        self.center_btn.setChecked(self.sheet.is_centered())
        self.right_btn.setChecked(self.sheet.is_right())
        self.frame_btn.setChecked(self.sheet.is_framed())
