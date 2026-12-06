"""Controles de edición de HTML y CSS."""

import re
import unicodedata

from PySide6.QtCore import QEvent, QPoint, QRect, QRectF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontInfo,
    QPainter,
    QPalette,
    QStandardItem,
    QStandardItemModel,
    QSyntaxHighlighter,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
)
from PySide6.QtWidgets import QApplication, QCompleter, QTextEdit, QToolTip, QWidget

from lnc.motor import convert
from lnc.qt.qtk import from_u16, u16

from .changes import (
    Changes,
    code_group,
    code_pieces,
    group_changes,
    mark_changes,
    paint_removed,
    removed_tip,
    text_beside,
    watch_groups,
)
from .css_code import CssLook, complete_css_at
from .html_code import INDENT, MARKUP_TOKEN, _tag_kind, clean, line_depths, pretty_line


MARKUP_END = {1: "-->", 2: "?>"}
TAG_MATCH_RADIUS = 10_000


def _after_markup(text, state):
    """Salta un comentario o instrucción que empezó en un bloque anterior."""
    if state not in MARKUP_END:
        return 0
    end = MARKUP_END[state]
    found = text.find(end)
    return found + len(end) if found >= 0 else -1


class CodeLook(QSyntaxHighlighter):
    """Colores de la vista de código, como un editor de código: < > y /, nombre de la etiqueta, atributos, sus
    valores, entidades (&amp;) y comentarios."""

    def __init__(self, document, colors):
        super().__init__(document)
        self.colors = colors  # theme.CODE: colores del tema
        self.changes, self.removed = None, None  # «Mostrar cambios», como en Look
        # ¿Alguna línea sabe su línea de antes (show_changes)? Sin ninguna, code_group subía hasta la primera línea
        # por cada una: al cargar un capítulo de 900 párrafos, millones de pasos
        self.originals = False
        self.images = None  # n -> imagen de la ilustración o separador n (la ventana: object_image de la hoja)
        watch_groups(self, code_group)

    def highlightBlock(self, text):
        self.paint_code(text)
        block = self.currentBlock()
        group, n = code_group(block) if self.originals else ([block], 0)
        head = group[0].userData()
        before = head.original if isinstance(head, Changes) else None
        texts = [b.text() if b != block else text for b in group]
        above, below = block.userData().whole if isinstance(block.userData(), Changes) else ("", "")
        # lo quitado tras el último párrafo, encima de la línea que lo sigue (</section>): debajo del párrafo tapaba
        # las líneas del pie, que no tienen hueco
        # sin contar las líneas vacías de en medio (un Intro al final): no tienen dónde enseñarlo
        prev = text_beside(block, -1)
        carried = prev.userData().whole[1] if prev.isValid() and isinstance(prev.userData(), Changes) else ""
        if carried:
            above = "  ".join(x for x in (carried, above) if x)
        if text_beside(block, 1).isValid():
            below = ""
        if self.changes and text.strip() and (texts != [before] or above or below):
            wide = any(ord(c) > 0xFFFF for c in text)
            mark_changes(self, text, group_changes(before, texts, n), lambda i: u16(text, i) if wide else i,
                         QColor(self.changes), above, below,
                         (code_pieces(above), code_pieces(below)))
        elif isinstance(block.userData(), Changes):
            block.userData().gone, block.userData().above, block.userData().below = [], [], ""
            block.userData().pieces = ([], [])

    def paint_code(self, text):
        # un formato por color y posiciones UTF-16 solo si hace falta: abrir el código de un capítulo largo pinta
        # miles de etiquetas
        at = (lambda i: u16(text, i)) if any(ord(c) > 0xFFFF for c in text) else (lambda i: i)
        formats = {}

        def paint(start, size, key):
            if key not in formats:
                formats[key] = QTextCharFormat()
                formats[key].setForeground(QColor(self.colors[key]))
            self.setFormat(at(start), at(start + size) - at(start), formats[key])
        for m in re.finditer(r"&#?\w+;", text):
            paint(m.start(), m.end() - m.start(), "entity")
        for m in re.finditer(r"(</?)([\w:-]*)([^<>]*?)(/?>)", text):
            paint(m.start(1), len(m[1]), "punct")
            paint(m.start(2), len(m[2]), "tag")
            paint(m.start(4), len(m[4]), "punct")
            for a in re.finditer(r'([\w:.-]+)(=)("[^"]*")', m[3]):
                paint(m.start(3) + a.start(1), len(a[1]), "attr")
                paint(m.start(3) + a.start(2), 1, "punct")
                paint(m.start(3) + a.start(3), len(a[3]), "value")
        previous = self.previousBlockState()
        start = _after_markup(text, previous)
        if previous == 1:
            paint(0, len(text) if start < 0 else start, "comment")
        if start < 0:
            self.setCurrentBlockState(previous)
            return
        state = 0
        for m in MARKUP_TOKEN.finditer(text, start):
            if m[0].startswith("<!--"):
                paint(m.start(), len(m[0]), "comment")
                if not m[0][4:].endswith("-->"):
                    state = 1
            elif m[0].startswith("<?") and not m[0][2:].endswith("?>"):
                state = 2
        self.setCurrentBlockState(state)


# Autocompletado de «Código HTML», como las extensiones de HTML de VS Code: etiquetas tras «<», la que cierra tras
# «</», atributos dentro de una etiqueta y sus valores (las clases del CSS del libro en class="…"), entidades y
# símbolos tras «&», abreviaturas tipo Emmet con Tab («p.nota») y la etiqueta de cierre al escribir el «>» de una que
# abre. Las etiquetas, con su descripción de MDN (developer.mozilla.org/es/docs/Web/HTML/Reference/Elements); solo las
# que la vista de código acepta: cada línea es un párrafo (BLOCK_TAGS) y dentro van las que el libro conserva
# (convert.RAW_TAG): otra saldría escrita como texto en el EPUB
BLOCK_TAGS = {
    "p": "Párrafo", "h1": "Título de capítulo (nivel 1, el más importante)", "h2": "Subtítulo (nivel 2)",
    "h3": "Encabezado de nivel 3", "h4": "Encabezado de nivel 4", "h5": "Encabezado de nivel 5",
    "h6": "Encabezado de nivel 6", "blockquote": "Cita en bloque, apartada del texto",
    "div": "Contenedor genérico, sin efecto hasta darle una clase", "pre": "Texto preformateado, tal como se escribe",
    "li": "Elemento de una lista", "dt": "Término de una lista de descripciones",
    "dd": "Descripción del término anterior", "hr": "Separador de escena (cambio de tema entre párrafos)"}
INLINE_TAGS = {
    "i": "Cursiva: términos, pensamientos, palabras extranjeras", "b": "Negrita: llama la atención",
    "em": "Énfasis (cursiva)", "strong": "Importante o urgente (negrita)", "span": "Contenedor en línea (con clase)",
    "a": "Enlace a otra página, nota o dirección web", "br": "Salto de línea dentro del párrafo",
    "wbr": "Posible corte de línea en una palabra larga", "ruby": "Furigana: anotación sobre el texto base",
    "rt": "Lectura del furigana (dentro de ruby)", "rp": "Paréntesis del furigana para lectores sin ruby",
    "sup": "Superíndice (volado): 1.ᵉʳ, m²", "sub": "Subíndice: H₂O", "small": "Letra pequeña: texto secundario",
    "s": "Tachado: ya no es cierto o relevante", "u": "Subrayado: anotación no textual",
    "mark": "Resaltado, como con marcador", "q": "Cita corta en línea", "cite": "Título de una obra",
    "abbr": "Abreviatura o sigla (su forma completa en title)", "code": "Fragmento de código",
    "kbd": "Tecla o texto que se escribe", "samp": "Salida de un programa", "var": "Nombre de variable",
    "dfn": "Término que se define aquí", "del": "Texto suprimido", "ins": "Texto añadido",
    "bdi": "Aísla texto en otra dirección (árabe, hebreo)", "bdo": "Fuerza la dirección del texto (dir)",
    "time": "Fecha u hora (datetime legible por máquina)", "data": "Dato con su valor legible por máquina (value)",
    "img": "Imagen en línea (icono)"}
HTML_TAGS = tuple(BLOCK_TAGS) + tuple(INLINE_TAGS)
HTML_VOID = convert.VOID_ELEMENTS  # los de MDN: sin cierre
# Atributos de cada elemento (MDN); "" son los globales que sirven en un libro
HTML_ATTRS = {"": ("class", "id", "style", "lang", "xml:lang", "title", "dir", "translate", "hidden", "epub:type"),
              "a": ("href", "hreflang", "rel", "target"), "img": ("src", "alt", "width", "height"),
              "q": ("cite",), "blockquote": ("cite",), "del": ("cite", "datetime"), "ins": ("cite", "datetime"),
              "time": ("datetime",), "data": ("value",), "bdo": ("dir",)}
# Valores que MDN da para cada atributo (y el vocabulario de EPUB para epub:type)
ATTR_VALUES = {"dir": ("ltr", "rtl", "auto"), "translate": ("yes", "no"), "target": ("_blank", "_self"),
               "lang": ("es", "en", "ja", "zh", "ko", "fr", "pt", "it", "de"),
               "xml:lang": ("es", "en", "ja", "zh", "ko", "fr", "pt", "it", "de"),
               "epub:type": ("noteref", "footnote", "endnote", "pagebreak", "bridgehead", "title", "subtitle")}
ENTITIES = (("&amp;", "& ampersand"), ("&lt;", "< menor que"), ("&gt;", "> mayor que"), ("&nbsp;", "espacio duro"),
            ("&quot;", "\" comillas"), ("&#160;", "espacio duro (número)"),
            ("—", "— raya"), ("–", "– semirraya"), ("…", "… puntos suspensivos"), ("«", "« comilla latina"),
            ("»", "» comilla latina"), ("“", "“ comilla inglesa"), ("”", "” comilla inglesa"),
            ("‘", "‘ comilla simple"), ("’", "’ apóstrofo"), ("¡", "¡ apertura de exclamación"),
            ("¿", "¿ apertura de interrogación"), ("·", "· punto medio"), ("※", "※ separador japonés"),
            ("♡", "♡ corazón"), ("☆", "☆ estrella"), ("♪", "♪ nota musical"))


def open_tags(text):
    """Etiquetas abiertas sin cerrar en text, de fuera adentro."""
    stack = []
    for close, name, end in re.findall(r"<(/?)([A-Za-z][\w:-]*)[^<>]*?(/?)>", text):
        if end or name.lower() in HTML_VOID:
            continue
        if not close:
            stack.append(name)
        elif name in stack:
            del stack[len(stack) - 1 - stack[::-1].index(name):]
    return stack


def _tag_items(typed, before):
    """Etiquetas para «<typed» con before delante en la línea: al principio, los párrafos (BLOCK_TAGS) y luego las en
    línea (la línea será un párrafo con ella); dentro, solo las en línea; en un <ruby>, rt y rp primero. Las que empiezan por lo escrito y luego las que lo tienen en el nombre o
    en la descripción («<cursiva» da i). Cada una se escribe entera, con el cursor dentro (o tras la vacía)."""
    stack = open_tags(before)
    tags = BLOCK_TAGS | INLINE_TAGS if not stack and not before.strip() else INLINE_TAGS
    order = list(tags)
    if stack and stack[-1].lower() == "ruby":
        order = ["rt", "rp"] + [t for t in order if t not in ("rt", "rp")]
    typed = typed.lower()
    first = [t for t in order if t.startswith(typed)]
    more = [t for t in order if t not in first and len(typed) >= 2 and (typed in t or typed in fold(tags[t]))]

    def item(t):
        if t in HTML_VOID:
            return f"<{t}>", f"{t}/>", 0, tags[t]
        return f"<{t}>", f"{t}></{t}>", len(t) + 3, tags[t]
    return [item(t) for t in first + more]


def fold(text):
    """Sin tildes ni mayúsculas: «cursíva» encuentra «Cursiva»."""
    return "".join(c for c in unicodedata.normalize("NFD", text.lower()) if unicodedata.category(c) != "Mn")


def complete_at(before, classes=()):
    """Sugerencias para lo escrito antes del cursor en su línea: (cuántas letras de atrás sustituyen, [(lo que se
    ve, lo que se escribe, cuántos caracteres atrás queda el cursor, descripción)]). Sin contexto, (0, [])."""
    if m := re.search(r"&([\w#]*)$", before):  # entidades y símbolos
        typed = m[1].lower()
        found = [(label, text, 0, "") for text, label in ENTITIES
                 if not typed or text.lstrip("&").lower().startswith(typed) or typed in label.lower()]
        return len(m[0]), found
    if m := re.search(r"</([\w:-]*)$", before):  # la etiqueta que cierra: la abierta más de dentro
        stack = open_tags(before[:m.start()])
        return len(m[1]), [(f"</{n}>", f"{n}>", 0, "") for n in reversed(stack) if n.startswith(m[1])][:1]
    if m := re.search(r"<([\w:-]*)$", before):  # etiquetas
        return len(m[1]), _tag_items(m[1], before[:m.start()])
    tag = re.search(r"<([A-Za-z][\w:-]*)\b([^<>]*)$", before)
    if not tag:
        return 0, []
    inside = tag[2]
    if m := re.search(r'\b([\w:-]+)="([^"]*)$', inside):  # el valor de un atributo
        if m[1] == "class":  # las clases del CSS del libro
            word = re.search(r"[\w-]*$", m[2])[0]
            used = set(m[2].split())
            return len(word), [(c, c, 0, "") for c in classes if c.startswith(word) and c not in used]
        values = [(v, v, 0, "") for v in ATTR_VALUES.get(m[1], ()) if v.startswith(m[2]) and v != m[2]]
        return (len(m[2]), values) if values else (0, [])  # href, src…: lo que se escriba
    if m := re.search(r"\s([\w:-]*)$", inside):  # atributos que la etiqueta aún no tiene
        have = set(re.findall(r'([\w:-]+)=', inside))
        names = HTML_ATTRS.get(tag[1].lower(), ()) + HTML_ATTRS[""]  # los suyos primero
        return len(m[1]), [(a, "hidden" if a == "hidden" else f'{a}=""', 0 if a == "hidden" else 1, "")
                           for a in names if a.startswith(m[1]) and a not in have]
    return 0, []


def expand_abbreviation(before):
    """Abreviatura tipo Emmet al final de before («p.nota», «span.sc#x», «i»): (cuántos caracteres sustituye, lo
    que se escribe, cuántos atrás queda el cursor), o None si lo de antes no es una."""
    m = re.search(r"(?:^|(?<=[\s>]))([a-z][a-z0-9]*)((?:[.#][\w-]+)*)$", before)
    if not m or m[1] not in HTML_TAGS or "<" in before[m.start():] or open_tag_here(before):
        return None
    classes = re.findall(r"\.([\w-]+)", m[2])
    ids = re.findall(r"#([\w-]+)", m[2])
    attrs = (f' id="{ids[-1]}"' if ids else "") + (f' class="{" ".join(classes)}"' if classes else "")
    if m[1] in HTML_VOID:
        return len(m[0]), f"<{m[1]}{attrs}/>", 0
    return len(m[0]), f"<{m[1]}{attrs}></{m[1]}>", len(m[1]) + 3


def open_tag_here(before):
    """¿El cursor está dentro de una etiqueta («<p clas|»)?"""
    return bool(re.search(r"<[^<>]*$", before))


def closing_tag(before):
    """La etiqueta que cierra la que acaba de abrirse con el «>» final de before («<i>» → «</i>»), o ""."""
    m = re.search(r"<([A-Za-z][\w:-]*)\b[^<>]*>$", before)
    if not m or before.endswith("/>") or m[1].lower() in HTML_VOID:
        return ""
    return f"</{m[1]}>"


class _Gutter(QWidget):
    """Columna de los números de línea de CodeEdit."""

    def __init__(self, code):
        super().__init__(code)
        self.code = code

    def paintEvent(self, event):
        self.code.paint_gutter(event)


class CodeEdit(QTextEdit):
    """Vista «Código HTML» como un editor de código: número de cada línea a la izquierda, la línea del cursor marcada,
    los colores de CodeLook, un poco de aire entre párrafos y la barra de desplazamiento siempre a la vista. Un
    QTextEdit y no un QPlainTextEdit: este no dibuja el margen de los párrafos."""

    comment_marks = ("<!--", "-->")
    match_tags = True

    def __init__(self, colors):
        super().__init__(objectName="code")
        self.setAcceptRichText(False)
        mono = QFont("Cascadia Mono", 9)
        mono.setStyleHint(QFont.StyleHint.Monospace)
        if not QFontInfo(mono).fixedPitch():
            mono = QFont("Consolas", 9)
            mono.setStyleHint(QFont.StyleHint.Monospace)
        self.setFont(mono)
        self.errors = {}  # bloque 0-based -> mensaje de error en vivo
        self.look = CodeLook(self.document(), colors)
        self.gutter = _Gutter(self)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.document().blockCountChanged.connect(lambda _: self.fit_gutter())
        self.verticalScrollBar().valueChanged.connect(lambda _: self.gutter.update())
        self.textChanged.connect(self.gutter.update)
        self.cursorPositionChanged.connect(self.mark_line)
        self.fit_gutter()
        self.mark_line()
        # autocompletado (complete_at): la lista sale bajo el cursor, ya filtrada aquí
        self.classes, self.items, self.cut = [], [], 0  # clases del CSS del libro; sugerencias de ahora
        self.completer = QCompleter(self)
        self.completer.setWidget(self)
        self.completer.setCompletionMode(QCompleter.CompletionMode.UnfilteredPopupCompletion)
        self.completer.setModel(QStandardItemModel(self.completer))
        self.completer.setMaxVisibleItems(12)
        self.completer.activated.connect(self.accept_completion)

    def before_cursor(self):
        cursor = self.textCursor()
        return cursor.block().text()[:cursor.positionInBlock()]

    def suggest(self, force=False):
        """Sugerencias de lo de antes del cursor; sin forzar (Ctrl+Espacio), solo con algo escrito, tras < & / \" o
        tras un espacio dentro de una etiqueta (sus atributos). Cada una con su descripción (MDN) al lado."""
        popup = self.completer.popup()
        before = self.before_cursor()
        self.cut, self.items = complete_at(before, self.classes)
        if not self.items or not (force or self.cut or before[-1:] in ('<', '&', '/', '"')
                                  or before.endswith(" ") and open_tag_here(before)):
            popup.hide()
            return
        model = self.completer.model()
        model.clear()
        self.shown = {}  # lo que se ve en la lista -> la sugerencia
        for item in self.items[:60]:
            label, hint = item[0], item[3] if len(item) > 3 else ""
            text = f"{label}   {hint}" if hint else label
            row = QStandardItem(text)
            row.setToolTip(hint)
            model.appendRow(row)
            self.shown[text] = item
        rect = self.cursorRect()
        rect.setWidth(popup.sizeHintForColumn(0) + popup.verticalScrollBar().sizeHint().width() + 24)
        self.completer.complete(rect)
        popup.setCurrentIndex(model.index(0, 0))

    def accept_completion(self, label):
        """La sugerencia elegida: sustituye lo escrito y deja el cursor donde toca (dentro de class="")."""
        item = getattr(self, "shown", {}).get(label) or next((i for i in self.items if i[0] == label), None)
        if item is None:
            return
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor, self.cut)
        cursor.insertText(item[1])
        cursor.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.MoveAnchor, item[2])
        self.setTextCursor(cursor)
        if item[1].endswith('=""'):  # tras un atributo, sus valores (las clases)
            QTimer.singleShot(0, self.suggest)

    def replace_before(self, cut, text, back):
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor, cut)
        cursor.insertText(text)
        cursor.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.MoveAnchor, back)
        self.setTextCursor(cursor)

    def comment_key(self, event, mods):
        ctrl, shift = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier
        key = event.key()
        if not ((key == Qt.Key.Key_Slash and mods in (ctrl, ctrl | shift))
                or (key == Qt.Key.Key_7 and mods == ctrl | shift)):
            return False
        if not self.isReadOnly():
            self.completer.popup().hide()
            self.toggle_comment()
        event.accept()
        return True

    def toggle_comment(self):
        """Envuelve las líneas tocadas en un solo comentario y conserva su sangría."""
        current, doc = self.textCursor(), self.document()
        first = doc.findBlock(current.selectionStart())
        last = doc.findBlock(current.selectionEnd() - 1) if current.hasSelection() else first
        previous = first.previous().userState()
        if previous >= 0 and previous & 1:
            return  # el comentario ya empezó en una línea anterior
        indent = re.match(r"[ \t]*", first.text())[0]
        tail = last.text()
        trailing = len(tail) - len(tail.rstrip(" \t"))
        start = first.position() + len(indent)
        end = max(start, last.position() + last.length() - 1 - trailing)
        cursor = QTextCursor(doc)
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        text = cursor.selectedText()
        opening, closing = self.comment_marks
        closing_at = text.find(closing, len(opening) if text.startswith(opening) else 0)
        uncomment = text.startswith(opening) and closing_at == len(text) - len(closing) and closing_at >= 0
        if not uncomment and (opening in text or closing in text):
            return  # las marcas de un comentario existente romperían el nuevo bloque
        cursor.beginEditBlock()
        if uncomment:
            left = len(opening) + text[len(opening):].startswith(" ")
            right = len(closing) + text[left:closing_at].endswith(" ")
            cursor.setPosition(end - right)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
            cursor.setPosition(start)
            cursor.setPosition(start + left, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
        else:
            cursor.setPosition(end)
            cursor.insertText(" " + closing)
            cursor.setPosition(start)
            cursor.insertText(opening + " ")
        cursor.endEditBlock()
        self.mark_line()

    def keyPressEvent(self, event):
        key, popup = event.key(), self.completer.popup()
        if popup.isVisible() and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab, Qt.Key.Key_Escape,
                                         Qt.Key.Key_Backtab):
            event.ignore()  # los recoge el QCompleter: elige (activated) o cierra
            return
        mods = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if self.comment_key(event, mods):
            return
        if key == Qt.Key.Key_Space and mods == Qt.KeyboardModifier.ControlModifier:
            self.suggest(force=True)
            return
        if key == Qt.Key.Key_Tab and not mods and (found := expand_abbreviation(self.before_cursor())):
            self.replace_before(*found)  # «p.nota» + Tab
            return
        super().keyPressEvent(event)
        after = self.textCursor().block().text()[self.textCursor().positionInBlock():]
        if event.text() == ">" and (closing := closing_tag(self.before_cursor())):
            if not after.startswith(closing):  # la que cierra, tras el cursor
                self.replace_before(0, closing, len(closing))
        elif event.text() == ">" and (typed := re.search(r"</[\w:-]+>$", self.before_cursor())) \
                and after.startswith(typed[0]):  # escrita a mano la que ya se puso sola: una, no dos
            cursor = self.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.Right, QTextCursor.MoveMode.KeepAnchor, len(typed[0]))
            cursor.removeSelectedText()
        if (event.text() and event.text().isprintable() and event.text() != ">") or key == Qt.Key.Key_Backspace:
            self.suggest()
        elif popup.isVisible() and (event.text() == ">" or key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Home,
                                                                    Qt.Key.Key_End)):  # tras «>», Intro es línea nueva
            popup.hide()

    def blockCount(self):
        return self.document().blockCount()

    def show_changes(self, color, removed, originals=None, wholes=None):
        """«Mostrar cambios» en el código: lo puesto subrayado (color) y lo quitado tachado (removed) frente a
        originals, la línea de antes de cada una (None: nueva); sin originals, las que ya tenía. wholes: (quitado
        delante, quitado detrás) de cada línea, los párrafos quitados enteros, como en la hoja."""
        if originals is not None:
            block = self.document().firstBlock()
            for n, line in enumerate(originals):
                if not block.isValid():
                    break
                whole = wholes[n] if wholes and n < len(wholes) else ("", "")
                data = Changes(line) if line is not None or any(whole) else None
                if data is not None:
                    data.whole = whole
                block.setUserData(data)
                block = block.next()
            self.look.originals = any(line is not None for line in originals)
        self.look.changes, self.look.removed = color, removed
        self.look.rehighlight()
        self.gutter.update()  # los números de las líneas cambiadas, de verde

    def event(self, event):
        if event.type() == QEvent.Type.ToolTip:
            block = self.cursorForPosition(self.viewport().mapFrom(self, event.pos())).block()
            if block.blockNumber() in self.errors:
                QToolTip.showText(event.globalPos(), self.errors[block.blockNumber()], self)
                return True
            if removed_tip(self, event):  # lo quitado, entero
                return True
        return super().event(event)

    def changed_lines(self):
        """[(bloque, rectángulo en la vista)] de las líneas a la vista distintas de su línea de antes, o nuevas."""
        out, dy = [], self.verticalScrollBar().value()
        block = self.cursorForPosition(QPoint(0, 0)).block()
        while block.isValid():
            box = self.document().documentLayout().blockBoundingRect(block).translated(0, -dy)
            if box.top() > self.viewport().height():
                break
            data = block.userData()
            if block.text().strip() and not (isinstance(data, Changes) and data.original == block.text()):
                out.append((block, box))
            block = block.next()
        return out

    def paintEvent(self, event):
        if self.look.changes:  # la línea cambiada, de fondo verde claro, como GitHub
            under = QPainter(self.viewport())
            tint = QColor(self.look.changes)
            tint.setAlpha(tint.alpha() // 3)
            for _, box in self.changed_lines():
                under.fillRect(QRectF(0, box.top(), self.viewport().width(), box.height()), tint)
            under.end()
        super().paintEvent(event)
        self.paint_guides()
        if self.look.changes and self.look.removed:
            painter = QPainter(self.viewport())
            paint_removed(self, painter, self.look.removed)
            painter.end()

    def paint_guides(self):
        """Una raya fina por nivel de sangría a la izquierda de cada línea, como las guías de VS Code: se ve qué
        etiqueta va dentro de cuál."""
        step = self.fontMetrics().horizontalAdvance(INDENT)
        if step <= 0:
            return
        painter = QPainter(self.viewport())
        painter.setPen(QColor(self.look.colors["guide"]))
        left = self.document().documentMargin() - self.horizontalScrollBar().value()
        dy, height = self.verticalScrollBar().value(), self.viewport().height()
        block = self.cursorForPosition(QPoint(0, 0)).block()
        layout = self.document().documentLayout()
        while block.isValid():
            box = layout.blockBoundingRect(block).translated(0, -dy)
            if box.top() > height:
                break
            for level in range(round(block.blockFormat().leftMargin() / step)):
                x = round(left + level * step + step / 4)
                painter.drawLine(x, round(box.top()), x, round(box.bottom()))
            block = block.next()
        painter.end()

    def setPlainText(self, text):
        # Sin colores mientras se carga y se espacia: cada paso volvía a colorear el documento entero (8 s al abrir
        # el código de un capítulo de 900 párrafos). Al volver a ponerlos, se colorea una vez
        self.errors = {}
        self.look.setDocument(None)
        super().setPlainText("\n".join(pretty_line(line) for line in text.split("\n")))
        self.space_paragraphs()
        self.look.originals = False  # líneas nuevas: aún sin su línea de antes
        self.look.setDocument(self.document())

    def space_paragraphs(self):
        """Medio renglón bajo cada párrafo (una línea del código): pegados costaban de leer. Es el aspecto, no un
        cambio: sin paso de deshacer, y por eso no se toca con algo que deshacer (el aire de antes se queda)."""
        doc = self.document()
        if doc.isUndoAvailable():
            return
        fmt = QTextBlockFormat()
        fmt.setBottomMargin(round(self.fontMetrics().height() * 0.5))
        cursor = QTextCursor(doc)
        cursor.select(QTextCursor.SelectionType.Document)
        self.blockSignals(True)  # el código no cambió: nada de aplicarlo en vivo
        doc.setUndoRedoEnabled(False)
        cursor.mergeBlockFormat(fmt)
        # sangría por nivel, como un editor de código: en el margen del párrafo, y así sus líneas partidas por el
        # ancho siguen bajo ella (con espacios volvían al borde)
        step = self.fontMetrics().horizontalAdvance(INDENT)
        block = doc.firstBlock()
        for depth in line_depths([clean(b) for b in self.code_lines()]):
            indent = QTextBlockFormat()
            indent.setLeftMargin(depth * step)
            QTextCursor(block).mergeBlockFormat(indent)
            block = block.next()
        doc.setUndoRedoEnabled(True)
        self.blockSignals(False)

    def code_lines(self):
        """Texto de cada línea, con sus sub-líneas (toPlainText las da como líneas aparte)."""
        out, block = [], self.document().firstBlock()
        while block.isValid():
            out.append(block.text())
            block = block.next()
        return out

    def code(self):
        """El código tal como se escribió: sin las sub-líneas de la presentación."""
        return "\n".join(clean(line) for line in self.code_lines())

    def centerCursor(self):
        self.ensureCursorVisible()
        bar = self.verticalScrollBar()
        bar.setValue(bar.value() + self.cursorRect().center().y() - self.viewport().height() // 2)

    def set_colors(self, colors):
        self.look.colors = colors
        self.look.rehighlight()
        self.mark_line()
        self.gutter.update()

    def gutter_width(self):
        return 16 + self.fontMetrics().horizontalAdvance("9") * max(3, len(str(self.blockCount())))

    def fit_gutter(self):
        self.setViewportMargins(self.gutter_width(), 0, 0, 0)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        area = self.contentsRect()
        self.gutter.setGeometry(QRect(area.left(), area.top(), self.gutter_width(), area.height()))

    def setFont(self, font):
        super().setFont(font)
        self.fit_gutter()
        self.space_paragraphs()  # el aire va con el tamaño de la letra

    def set_errors(self, errors):
        """Marca en vivo las líneas con error ([(línea 1-based, mensaje)]) con subrayado ondulado y marca en el margen."""
        mapping = {}
        for line, msg in errors:
            b = max(0, int(line) - 1)
            mapping[b] = f"{mapping[b]}\n{msg}" if b in mapping else msg
        if mapping == self.errors:
            return
        self.errors = mapping
        self.mark_line()
        self.gutter.update()

    def goto_line(self, line_num):
        """Lleva el cursor a la línea 1-based line_num y la centra en la vista."""
        block = self.document().findBlockByNumber(max(0, min(int(line_num) - 1, self.blockCount() - 1)))
        if block.isValid():
            self.setTextCursor(QTextCursor(block))
            self.centerCursor()
            self.setFocus()

    def tag_pair(self, position):
        """Busca ambas etiquetas en una ventana acotada y conserva las posiciones UTF-16 de Qt."""
        doc = self.document()
        limit = max(0, position - TAG_MATCH_RADIUS)
        block = doc.findBlock(limit)
        if block.position() < limit:
            block = block.next()  # desde un bloque entero sabemos si empieza dentro de un comentario
        if not block.isValid() or block.position() > position:
            return ()
        start = block.position()
        cursor = QTextCursor(block)
        cursor.setPosition(min(position + TAG_MATCH_RADIUS, doc.characterCount() - 1), QTextCursor.MoveMode.KeepAnchor)
        text = cursor.selectedText()
        offset = _after_markup(text, block.previous().userState())
        if offset < 0:
            return ()
        wide = any(ord(char) > 0xFFFF for char in text)
        at = (lambda i: start + u16(text, i)) if wide else (lambda i: start + i)
        here = from_u16(text, position - start) if wide else position - start
        opened = {}
        for m in MARKUP_TOKEN.finditer(text, offset):
            kind, name = _tag_kind(m[0])
            if kind == "open":
                opened.setdefault(name, []).append(m)
            elif kind == "close" and opened.get(name):
                first = opened[name].pop()
                if first.start() <= here < first.end() or m.start() <= here < m.end():
                    return tuple((at(tag.start()), at(tag.end())) for tag in (first, m))
        return ()

    def mark_line(self):
        selections = []
        line = QTextEdit.ExtraSelection()
        tint = QColor(QApplication.palette().color(QPalette.ColorRole.Highlight))
        tint.setAlpha(26)  # la banda del párrafo del cursor de la hoja (Sheet.paintEvent)
        line.format.setBackground(tint)
        line.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
        line.cursor = self.textCursor()
        line.cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)  # el párrafo entero, con sus líneas partidas
        line.cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        selections.append(line)
        if self.errors:
            err_color = QColor(self.look.colors.get("error", self.look.colors["attr"]))
            bg = QColor(err_color)
            bg.setAlpha(28)
            for num in self.errors:
                block = self.document().findBlockByNumber(num)
                if not block.isValid():
                    continue
                sel = QTextEdit.ExtraSelection()
                sel.format.setBackground(bg)
                sel.format.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)
                sel.format.setUnderlineColor(err_color)
                sel.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
                sel.cursor = QTextCursor(block)
                sel.cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
                sel.cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                selections.append(sel)
        if self.match_tags:
            tint.setAlpha(62)
            for start, end in self.tag_pair(self.textCursor().position()):
                sel = QTextEdit.ExtraSelection()
                sel.format.setBackground(tint)
                sel.cursor = QTextCursor(self.document())
                sel.cursor.setPosition(start)
                sel.cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
                selections.append(sel)
        self.setExtraSelections(selections)
        self.gutter.update()  # el número de la línea del cursor, resaltado

    def paint_gutter(self, event):
        painter = QPainter(self.gutter)
        painter.fillRect(event.rect(), QColor(self.look.colors["gutter"]))
        if self.look.changes:  # el número de la línea cambiada, sobre verde, como GitHub
            for _, box in self.changed_lines():
                painter.fillRect(QRectF(0, box.top(), self.gutter.width(), box.height()), QColor(self.look.changes))
        painter.setFont(self.font())
        block, here = self.cursorForPosition(QPoint(0, 0)).block(), self.textCursor().blockNumber()
        scroll, height = self.verticalScrollBar().value(), self.fontMetrics().height()
        err_color = QColor(self.look.colors.get("error", self.look.colors["attr"]))
        while block.isValid():
            top = round(block.layout().position().y()) - scroll
            if top > event.rect().bottom():
                break
            if block.isVisible():
                num = block.blockNumber()
                if num in self.errors:
                    painter.fillRect(QRect(0, top, 3, height), err_color)
                    painter.setPen(err_color)
                else:
                    painter.setPen(QColor(self.look.colors["number_on" if num == here else "number"]))
                painter.drawText(0, top, self.gutter.width() - 8, height, Qt.AlignmentFlag.AlignRight, str(num + 1))
            block = block.next()
        painter.end()


class CssEdit(CodeEdit):
    """Editor de hojas CSS con resaltado, números de línea, autocompletado de propiedades/valores y validación."""

    comment_marks = ("/*", "*/")
    match_tags = False

    def __init__(self, colors):
        super().__init__(colors)
        self.look.setDocument(None)
        self.look = CssLook(self.document(), colors)
        self.setFont(QFont("Consolas", 10))

    def setPlainText(self, text):
        self.look.setDocument(None)
        QTextEdit.setPlainText(self, text)
        self.look.setDocument(self.document())
        self.fit_gutter()
        self.mark_line()

    def space_paragraphs(self):
        pass  # en CSS cada línea va pegada, sin margen de párrafo HTML ni sangría por etiquetas

    def paint_guides(self):
        pass  # el CSS lleva su propia sangría con espacios

    def suggest(self, force=False):
        popup = self.completer.popup()
        before = self.before_cursor()
        self.cut, self.items = complete_css_at(before)
        if not self.items or not (force or self.cut or before.endswith(": ")):
            popup.hide()
            return
        model = self.completer.model()
        model.clear()
        self.shown = {}
        for item in self.items[:50]:
            label, hint = item[0], item[3] if len(item) > 3 else ""
            text = f"{label}   {hint}" if hint else label
            row = QStandardItem(text)
            row.setToolTip(hint)
            model.appendRow(row)
            self.shown[text] = item
        rect = self.cursorRect()
        rect.setWidth(popup.sizeHintForColumn(0) + popup.verticalScrollBar().sizeHint().width() + 24)
        self.completer.complete(rect)
        popup.setCurrentIndex(model.index(0, 0))

    def keyPressEvent(self, event):
        key, popup = event.key(), self.completer.popup()
        if popup.isVisible() and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Tab, Qt.Key.Key_Escape,
                                         Qt.Key.Key_Backtab):
            event.ignore()
            return
        mods = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        if self.comment_key(event, mods):
            return
        if key == Qt.Key.Key_Space and mods == Qt.KeyboardModifier.ControlModifier:
            self.suggest(force=True)
            return
        if key == Qt.Key.Key_Tab and not mods:
            self.insertPlainText("  ")
            return
        QTextEdit.keyPressEvent(self, event)
        if event.text() == "{":
            after = self.textCursor().block().text()[self.textCursor().positionInBlock():]
            if not after.startswith("}"):
                self.replace_before(0, "}", 1)
        if (event.text() and event.text().isprintable()) or key == Qt.Key.Key_Backspace:
            self.suggest()
        elif popup.isVisible() and key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Home, Qt.Key.Key_End):
            popup.hide()
