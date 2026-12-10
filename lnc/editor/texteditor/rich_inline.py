"""Editor de texto enriquecido para marcado en línea (celdas de tabla y contenido de recuadros).

Usa el mismo motor de carga y volcado que la hoja principal (editor.document._insert_marked y _plain_lines), de modo
que nunca enseña código HTML al editar y conserva negrita, cursiva, colores, saltos <br/>, enlaces y etiquetas del
libro sin pérdida.
"""

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor, QFont, QKeySequence, QTextCharFormat, QTextCursor, QTextDocument, QTextFormat
from PySide6.QtWidgets import QTextEdit

from lnc.editor import editor


def _rel_luminance(color):
    """Luminancia relativa WCAG (0..1) de un QColor."""
    def channel(v):
        s = v / 255.0
        return s / 12.92 if s <= 0.03928 else ((s + 0.055) / 1.055) ** 2.4
    return 0.2126 * channel(color.red()) + 0.7152 * channel(color.green()) + 0.0722 * channel(color.blue())


def _contrast_ratio(c1, c2):
    l1, l2 = _rel_luminance(c1), _rel_luminance(c2)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def readable_ink(fg, bg, minimum=3.2):
    """Devuelve un QColor legible sobre bg conservando el matiz de fg cuando el contraste es demasiado bajo.
    Solo cambia el pintado en pantalla; las etiquetas guardadas en STACK (color real del libro) no se tocan."""
    if not fg.isValid() or fg.alpha() == 0 or not bg.isValid() or bg.alpha() == 0:
        return fg
    if _contrast_ratio(fg, bg) >= minimum:
        return fg
    target = QColor("#f2f2f2") if _rel_luminance(bg) < 0.25 else QColor("#1a1a1a")
    # Búsqueda binaria de la mezcla mínima hacia blanco/negro que alcanza el contraste mínimo
    lo, hi = 0.0, 1.0
    best = target
    for _ in range(10):
        mid = (lo + hi) / 2.0
        cand = QColor(
            round(fg.red() + (target.red() - fg.red()) * mid),
            round(fg.green() + (target.green() - fg.green()) * mid),
            round(fg.blue() + (target.blue() - fg.blue()) * mid),
            fg.alpha(),
        )
        if _contrast_ratio(cand, bg) >= minimum:
            best = cand
            hi = mid
        else:
            lo = mid
    return best


def adjust_doc_contrast(doc, bg):
    """Ajusta solo el color de pintado de los fragmentos ilegibles sobre bg (p. ej. tinta oscura en tema oscuro).
    Como _wanted lee STACK y USER_STYLE, al volcar se conserva el color original del HTML."""
    if not bg or not QColor(bg).isValid():
        return
    bg_c = QColor(bg)
    cur = QTextCursor(doc)
    block = doc.firstBlock()
    while block.isValid():
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            it += 1
            cf = frag.charFormat()
            if cf.isImageFormat():
                continue
            # Si el propio fragmento tiene color de fondo (resaltado), contrasta contra su propio fondo
            if cf.background().style() != Qt.BrushStyle.NoBrush and cf.background().color().alpha() > 0:
                continue
            if cf.foreground().style() != Qt.BrushStyle.NoBrush:
                fg = cf.foreground().color()
                if fg.alpha() > 0:
                    adj = readable_ink(fg, bg_c)
                    if adj != fg:
                        new_cf = QTextCharFormat(cf)
                        new_cf.setForeground(adj)
                        cur.setPosition(frag.position())
                        cur.setPosition(frag.position() + frag.length(), QTextCursor.MoveMode.KeepAnchor)
                        cur.setCharFormat(new_cf)
        block = block.next()


def load_markup_doc(doc, lines, icon_color="#888888", bg_color=None):
    """Carga una lista de líneas con marcado en línea en doc usando _insert_marked."""
    doc.clear()
    cur = QTextCursor(doc)
    cur.beginEditBlock()
    items = list(lines or ())
    for i, line in enumerate(items):
        if i:
            cur.insertBlock()
        if line:
            editor.document._insert_marked(cur, str(line), color=icon_color)
    if bg_color:
        adjust_doc_contrast(doc, bg_color)
    cur.endEditBlock()
    doc.clearUndoRedoStacks()


def dump_markup_lines(doc, *, keep_empty=False):
    """Vuelca cada párrafo de doc a marcado en línea conservando etiquetas (<b>, <i>, <span style>, <br/>…)."""
    out = []
    block = doc.firstBlock()
    while block.isValid():
        parts = editor.document._plain_lines(block, bare=True)
        line = " ".join(parts).strip()
        if line or keep_empty:
            out.append(line)
        block = block.next()
    return out


def dump_markup_cell(doc):
    """Vuelca doc como una sola celda de tabla (varios párrafos se unen con <br/>)."""
    return "<br/>".join(dump_markup_lines(doc, keep_empty=False))


def _selected_char_formats(doc, start, end):
    """Formatos de los fragmentos con texto visible dentro de [start, end)."""
    block = doc.findBlock(start)
    piece = QTextCursor(doc)
    while block.isValid() and block.position() < end:
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            it += 1
            a, b = max(start, frag.position()), min(end, frag.position() + frag.length())
            cf = frag.charFormat()
            if a < b and not cf.isImageFormat():
                piece.setPosition(a)
                piece.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
                if piece.selectedText().strip(" \ufffc\u2060\u2028"):
                    yield cf
        block = block.next()


def _toggle_doc_range(doc, start, end, has, make):
    """Activa o quita un formato de carácter (negrita/cursiva) en [start, end) en un paso de deshacer."""
    selected = list(_selected_char_formats(doc, start, end))
    if not selected:
        return False
    on = not all(has(cf) for cf in selected)
    changes = []
    block = doc.findBlock(start)
    while block.isValid() and block.position() < end:
        it = block.begin()
        while not it.atEnd():
            frag = it.fragment()
            it += 1
            a, b = max(start, frag.position()), min(end, frag.position() + frag.length())
            if a < b and not frag.charFormat().isImageFormat():
                cf = QTextCharFormat(frag.charFormat())
                make(cf, on)
                if cf != frag.charFormat():
                    changes.append((a, b, cf))
        block = block.next()
    if not changes:
        return False
    piece = QTextCursor(doc)
    piece.beginEditBlock()
    for a, b, cf in changes:
        piece.setPosition(a)
        piece.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
        piece.setCharFormat(cf)
    piece.endEditBlock()
    return True


def toggle_markup(text, tag):
    """Pone o quita negrita ('b') o cursiva ('i') a toda una celda de marcado en línea sin romper <span> ni <br/>."""
    if not text:
        return text
    doc = QTextDocument()
    load_markup_doc(doc, [text])
    end = doc.characterCount() - 1
    if end <= 0:
        return text
    if tag == "b":
        has = lambda f: f.fontWeight() >= QFont.Weight.DemiBold
        make = lambda f, on: f.setFontWeight(QFont.Weight.Bold if on else QFont.Weight.Normal)
    elif tag == "i":
        has = lambda f: f.fontItalic()
        make = lambda f, on: f.setFontItalic(on)
    else:
        return text
    _toggle_doc_range(doc, 0, end, has, make)
    return dump_markup_cell(doc)


class RichInlineEdit(QTextEdit):
    """Campo de texto enriquecido sin código HTML visible, para celdas de tabla o contenido de recuadros.

    - single_cell=True (celdas de tabla): Intro confirma, Mayús+Intro inserta salto de línea (<br/>), Tab/Mayús+Tab
      confirma y pasa a la celda siguiente/anterior, Esc cancela.
    - single_cell=False (recuadro): Intro crea un párrafo nuevo, Mayús+Intro inserta <br/> dentro del mismo párrafo.
    - Ctrl+B / Ctrl+I alternan negrita y cursiva directamente sobre el texto enriquecido.
    """

    commit_requested = Signal(str)  # "", "next", "prev", "cancel"

    def __init__(self, parent=None, *, single_cell=False, icon_color="#888888", bg_color=None):
        super().__init__(parent)
        self.single_cell = single_cell
        self._icon_color = icon_color
        self._bg_color = bg_color
        self.setAcceptRichText(False)  # al pegar de fuera entra texto limpio, sin estilos basura de Word/web
        self.setTabChangesFocus(False)
        if single_cell:
            self.setFrameShape(QTextEdit.Shape.NoFrame)
            self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
            self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self.document().setDocumentMargin(0)

    def set_bg_color(self, bg_color):
        self._bg_color = bg_color

    def set_markup_lines(self, lines):
        """Carga párrafos con marcado en línea (uno por bloque)."""
        load_markup_doc(self.document(), lines, icon_color=self._icon_color, bg_color=self._bg_color)

    def set_markup(self, text):
        """Carga una celda de marcado en línea (una sola entrada con posibles <br/>)."""
        load_markup_doc(self.document(), [text or ""], icon_color=self._icon_color, bg_color=self._bg_color)

    def markup_lines(self, *, keep_empty=False):
        """Lista de párrafos en marcado en línea."""
        return dump_markup_lines(self.document(), keep_empty=keep_empty)

    def markup(self):
        """Marcado en línea de la celda completa."""
        return dump_markup_cell(self.document())

    def insert_line_break(self):
        """Inserta un salto de línea dentro del párrafo (<br/>)."""
        cur = self.textCursor()
        cf = QTextCharFormat(cur.charFormat())
        cf.clearProperty(editor.formats.BREAK_TAG)
        cur.insertText(editor.formats.LINE_BREAK, cf)
        self.setTextCursor(cur)

    def _toggle_format(self, has, make, *, line_fallback=False):
        cur = self.textCursor()
        if cur.hasSelection():
            _toggle_doc_range(self.document(), cur.selectionStart(), cur.selectionEnd(), has, make)
            return
        if line_fallback:
            block = cur.block()
            if block.text().strip(" \ufffc\u2060\u2028"):
                start = block.position()
                end = start + block.length() - 1
                _toggle_doc_range(self.document(), start, end, has, make)
                return
        cf = QTextCharFormat()
        make(cf, not has(self.currentCharFormat()))
        self.mergeCurrentCharFormat(cf)

    def toggle_bold(self, *, line_fallback=False):
        self._toggle_format(
            lambda f: f.fontWeight() >= QFont.Weight.DemiBold,
            lambda f, on: f.setFontWeight(QFont.Weight.Bold if on else QFont.Weight.Normal),
            line_fallback=line_fallback,
        )

    def toggle_italic(self, *, line_fallback=False):
        self._toggle_format(
            lambda f: f.fontItalic(),
            lambda f, on: f.setFontItalic(on),
            line_fallback=line_fallback,
        )

    def insertFromMimeData(self, source):
        """Pega texto plano (convirtiendo saltos de línea a <br/> en modo celda única)."""
        if not source.hasText():
            return
        text = source.text().replace("\r\n", "\n").replace("\r", "\n")
        if self.single_cell:
            text = text.replace("\n", editor.formats.LINE_BREAK)
        cur = self.textCursor()
        cf = QTextCharFormat(cur.charFormat())
        cf.clearProperty(editor.formats.BREAK_TAG)
        cf.clearProperty(editor.formats.VOID)
        cur.insertText(text, cf)
        self.setTextCursor(cur)

    def keyPressEvent(self, event):
        key = event.key()
        mods = event.modifiers()
        if event.matches(QKeySequence.StandardKey.Bold):
            self.toggle_bold()
            return
        if event.matches(QKeySequence.StandardKey.Italic):
            self.toggle_italic()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if mods & (Qt.KeyboardModifier.ShiftModifier | Qt.KeyboardModifier.AltModifier):
                self.insert_line_break()
                return
            if self.single_cell:
                self.commit_requested.emit("")
                return
        if self.single_cell:
            if key == Qt.Key.Key_Escape:
                self.commit_requested.emit("cancel")
                return
            if key == Qt.Key.Key_Tab:
                self.commit_requested.emit("prev" if (mods & Qt.KeyboardModifier.ShiftModifier) else "next")
                return
            if key == Qt.Key.Key_Backtab:
                self.commit_requested.emit("prev")
                return
        super().keyPressEvent(event)
