"""Formato de letras y párrafos de la hoja."""

import re

from PySide6.QtGui import QColor, QFont, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextFormat
from PySide6.QtWidgets import QApplication

from lnc.motor import convert
from lnc.qt.qtk import u16

from .document import (
    _insert_marked,
    _is_text,
    align_format,
    block_look,
    frame_format,
    list_style,
    objects_of,
    shape_format,
    unframe_format,
)
from .formats import (
    BOOK_LOOK,
    BREAK_TAG,
    CENTERED,
    FRAMED,
    FRAME_KIND,
    HEADING,
    LEVEL,
    LINE_BREAK,
    LISTS,
    OPENING,
    RIGHTED,
    SIZES,
    SPACE,
    STACK,
    STACK_SEP,
    USER_STYLE,
    VOID,
    _name,
    _plain_format,
    _retag,
    _stack_of,
    _style,
    _wanted,
    _with_style,
    link_format,
    look_format,
    paragraph_look,
    visual,
)


class FormattingMixin:
    """Aplica formatos y estilos a la selección."""

    # Acciones de la cinta: cada una es un solo paso de deshacer
    def _selected_chars(self, cursor):
        """El formato de cada trozo con letras de la selección (sin espacios ni imágenes). Por fragmentos: letra a
        letra, quitar la negrita de un capítulo entero tardaba 0,2 s."""
        doc, start, end = self.document(), cursor.selectionStart(), cursor.selectionEnd()
        block = doc.findBlock(start)
        piece = QTextCursor(doc)
        while block.isValid() and block.position() < end:
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                it += 1
                a, b = max(start, fragment.position()), min(end, fragment.position() + fragment.length())
                f = fragment.charFormat()
                if a < b and not f.isImageFormat():
                    piece.setPosition(a)
                    piece.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
                    if piece.selectedText().strip(" ￼\u2060\u2028"):
                        yield f
            block = block.next()

    def _toggle(self, has, make):
        cursor = self.textCursor()
        if cursor.hasSelection():
            selected = list(self._selected_chars(cursor))
            if not selected:
                return
            on = not all(has(f) for f in selected)

            def change(f, _block):
                make(f, on)
                return f

            self._each_piece(change)
        else:  # sin selección, como Word: lo que se escriba a continuación
            f = QTextCharFormat()
            make(f, not has(self.currentCharFormat()))
            self.mergeCurrentCharFormat(f)

    def toggle_italic(self):
        self._toggle(lambda f: f.fontItalic(), lambda f, on: f.setFontItalic(on))

    def toggle_bold(self):
        self._toggle(lambda f: f.fontWeight() >= QFont.Weight.DemiBold,
                     lambda f, on: f.setFontWeight(QFont.Weight.Bold if on else QFont.Weight.Normal))

    def toggle_sup(self):
        """Superíndice (1.ᵉʳ, m²), como Ctrl+Mayús+= de Word."""
        sup, normal = QTextCharFormat.VerticalAlignment.AlignSuperScript, QTextCharFormat.VerticalAlignment.AlignNormal
        self._toggle(lambda f: f.verticalAlignment() == sup, lambda f, on: f.setVerticalAlignment(sup if on else normal))

    def toggle_small_caps(self):
        """Versalitas: rangos, nombres de habilidades y sonidos que el PDF pone en letra pequeña."""
        sc, mixed = QFont.Capitalization.SmallCaps, QFont.Capitalization.MixedCase
        self._toggle(lambda f: f.fontCapitalization() == sc, lambda f, on: f.setFontCapitalization(sc if on else mixed))

    def toggle_underline(self):
        self._toggle(lambda f: f.fontUnderline() and not f.isAnchor(), lambda f, on: f.setFontUnderline(on))

    def toggle_strike(self):
        self._toggle(lambda f: f.fontStrikeOut(), lambda f, on: f.setFontStrikeOut(on))

    def toggle_sub(self):
        """Subíndice (H₂O), como Ctrl+= de Word."""
        sub, normal = QTextCharFormat.VerticalAlignment.AlignSubScript, QTextCharFormat.VerticalAlignment.AlignNormal
        self._toggle(lambda f: f.verticalAlignment() == sub, lambda f, on: f.setVerticalAlignment(sub if on else normal))

    def is_sub(self):
        return self.currentCharFormat().verticalAlignment() == QTextCharFormat.VerticalAlignment.AlignSubScript

    def _each_piece(self, change):
        """change(formato) -> formato nuevo en cada trozo de la selección (o en lo que se escriba, sin selección).
        Un deshacer."""
        cursor = self.textCursor()
        if not cursor.hasSelection():
            self.setCurrentCharFormat(change(QTextCharFormat(self.currentCharFormat()), cursor.block()))
            return
        start, end = cursor.selectionStart(), cursor.selectionEnd()
        piece = QTextCursor(self.document())
        block = self.document().findBlock(start)
        changes = []
        while block.isValid() and block.position() < end:
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                it += 1
                a, b = max(start, fragment.position()), min(end, fragment.position() + fragment.length())
                if a < b and not fragment.charFormat().isImageFormat():
                    f = fragment.charFormat()
                    new_f = change(QTextCharFormat(f), block)
                    # solo los trozos donde el formato cambia realmente para no añadir pasos vacíos
                    if new_f != f:
                        changes.append((a, b, new_f))
            block = block.next()
        if not changes:
            return
        piece.beginEditBlock()
        for a, b, new_f in changes:
            piece.setPosition(a)
            piece.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
            piece.setCharFormat(new_f)
        piece.endEditBlock()

    def _user_style(self, f, key, value):
        """f con la declaración key: value (None la quita) en lo puesto con la cinta (USER_STYLE)."""
        decls = _style(f.property(USER_STYLE) or "")
        if value is None:
            decls.pop(key, None)
        else:
            decls[key] = value
        text = "; ".join(f"{k}: {v}" for k, v in decls.items())
        if text:
            f.setProperty(USER_STYLE, text)
        else:
            f.clearProperty(USER_STYLE)
        return f

    def grow_font(self, step):
        """Letra un paso más grande (1) o más pequeña (-1), como Ctrl+Mayús+> y < de Word: sale como font-size."""
        def change(f, _block):
            now = f.property(QTextFormat.Property.FontSizeAdjustment) or 0
            new = max(-2, min(4, int(now) + step))
            f.setProperty(QTextFormat.Property.FontSizeAdjustment, new)
            return self._user_style(f, "font-size", None if new == 0 else f"{SIZES[new + 2]:g}em")
        self._each_piece(change)

    def set_color(self, color):
        """Color del texto (QColor) o el de siempre (None): sale como color en un <span style>."""
        def change(f, _block):
            if color is None:
                f.clearForeground()
            else:
                f.setForeground(QColor(color))
            return self._user_style(f, "color", QColor(color).name() if color is not None else None)
        self._each_piece(change)

    def set_family(self, family):
        """Tipo de letra (nombre) o la del libro (None): sale como font-family en un <span style>."""
        def change(f, _block):
            if family:
                f.setFontFamilies([family])
            else:
                f.clearProperty(QTextFormat.Property.FontFamilies)
            return self._user_style(f, "font-family", f'"{family}"' if family else None)
        self._each_piece(change)

    def clear_format(self):
        """«Borrar formato» de Word: sin cursiva, negrita, subrayado, tamaño ni color; los enlaces y lo que no se
        dibuja (furigana, notas del libro) se quedan."""
        def change(f, block):
            keep = tuple(t for t in _stack_of(f) if _name(t) not in ("i", "em", "b", "strong", "u", "ins", "s", "del",
                                                                     "strike", "sup", "sub", "sc", "small", "big"))
            new = look_format(visual(keep, block_look(block)[0]))
            if f.isAnchor():
                link_format(f.anchorHref(), new)
            if keep:
                new.setProperty(STACK, STACK_SEP.join(keep))
            for prop in (VOID, BREAK_TAG):
                if f.property(prop):
                    new.setProperty(prop, f.property(prop))
            return new
        self._each_piece(change)

    def insert_line_break(self):
        """Salto de línea dentro del párrafo (Mayús+Intro): en el libro, <br/>."""
        cursor = self.textCursor()
        f = cursor.charFormat()
        f.clearProperty(BREAK_TAG)
        cursor.insertText(LINE_BREAK, f)

    def insert_ruby(self, base, reading):
        """Furigana: base con su lectura encima (<ruby>), en el cursor."""
        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.removeSelectedText()
        base, reading = (convert.LITERAL_LT.sub("&lt;", value) for value in (base, reading))
        _insert_marked(cursor, f"<ruby>{base}<rp>(</rp><rt>{reading}</rt><rp>)</rp></ruby>", self.color,
                       block_look(cursor.block())[0])
        cursor.endEditBlock()

    # Estilo de párrafo con su etiqueta: Título 3, Cita, justificado, sin sangría
    def paragraph_style(self):
        """«Normal», «Capítulo», «Subtítulo», «Título 3», «Título 4» o «Cita» del párrafo del cursor."""
        f = self.textCursor().blockFormat()
        tag = (convert.OPENING.match(f.property(OPENING) or "") or [None, ""])[1].lower()
        if tag == "blockquote":
            return "Cita"
        if tag in ("h3", "h4", "h5", "h6") and f.property(HEADING):
            return "Título 3" if tag == "h3" else "Título 4"
        level = self.heading_level()  # el tipo de su fila: también «Quitar», «Separador» o «Índice», que son títulos
        return "Subtítulo" if level == "Subtítulo" else "Capítulo" if level else "Normal"

    def set_paragraph_style(self, name):
        """Cambia el estilo del párrafo del cursor: Normal, Capítulo y Subtítulo como siempre (su fila); Título 3 y 4
        son subtítulos con <h3>/<h4>; Cita, un <blockquote>. Si el párrafo tiene su etiqueta (EPUB), cambia la etiqueta
        y se conservan sus atributos."""
        block = self.textCursor().block()
        f = block.blockFormat()
        if objects_of(block) or not block.text().strip():
            QApplication.beep()
            return
        opening = f.property(OPENING) or ""
        tag = (convert.OPENING.match(opening) or [None, ""])[1].lower()
        heading = tag in convert.HEADING_TAGS
        new_tag = {"Normal": "p", "Cita": "blockquote", "Título 3": "h3", "Título 4": "h4",
                   "Capítulo": tag if heading else "h1", "Subtítulo": tag if heading and tag != "h1" else "h2"}[name]
        level = {"Capítulo": "Capítulo", "Subtítulo": "Subtítulo", "Título 3": "Subtítulo", "Título 4": "Subtítulo"}.get(name)
        if opening or name in ("Título 3", "Título 4", "Cita"):
            new = _retag(opening or "<p>", new_tag)
            cur_level = f.property(LEVEL) if f.property(HEADING) else None
            # si ni la etiqueta ni el nivel cambian, no hay edición que registrar
            if new == opening and cur_level == level:
                return
            cursor = QTextCursor(block)
            cursor.beginEditBlock()
            self._restyle(block, opening, new)
            f = block.blockFormat()
            if level:
                f.setProperty(HEADING, True)
                f.setProperty(LEVEL, level)
            else:
                f.clearProperty(HEADING)
                f.clearProperty(LEVEL)
            f.setTopMargin(SPACE * 2 if level else 0)
            cursor.setBlockFormat(f)
            cursor.endEditBlock()
            self.look.rehighlightBlock(block)
        else:
            self.set_heading(level)

    def set_opening(self, opening):
        """Estilo del original (EPUB): la etiqueta de apertura opening («<p class="no-indent">», o "" para un párrafo
        normal) en los párrafos elegidos o el del cursor, en un deshacer. Títulos, ilustraciones y separadores no."""
        cursor = self.textCursor()
        first = self.document().findBlock(cursor.selectionStart())
        last = self.document().findBlock(cursor.selectionEnd())
        changes = []
        block = first
        while block.isValid():
            f = block.blockFormat()
            old = f.property(OPENING) or ""
            tag = (convert.OPENING.match(old) or [None, "p"])[1].lower()
            if not objects_of(block) and block.text().strip() and not f.property(HEADING) and tag == "p":
                if old != opening:
                    changes.append((block, old))
            if block == last:
                break
            block = block.next()
        if not changes:
            return
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        for block, old in changes:
            self._restyle(block, old, opening)
            self.look.rehighlightBlock(block)
        edit.endEditBlock()

    def _restyle(self, block, old, new):
        """Pone al párrafo la etiqueta de apertura new (antes old): su aspecto nuevo, también en sus letras, que
        conservan sus etiquetas (las que pedía lo puesto con la cinta pasan a ser suyas)."""
        old_para, new_para = paragraph_look(old)[0], paragraph_look(new)
        cursor = QTextCursor(self.document())
        it = block.begin()
        while not it.atEnd():
            fragment = it.fragment()
            it += 1
            f = fragment.charFormat()
            if f.isImageFormat():
                continue
            tags = _wanted(f, _stack_of(f), old_para)
            g = look_format(visual(tags, new_para[0]))
            if tags:
                g.setProperty(STACK, STACK_SEP.join(tags))
            for prop in (VOID, BREAK_TAG):
                if f.property(prop):
                    g.setProperty(prop, f.property(prop))
            cursor.setPosition(fragment.position())
            cursor.setPosition(fragment.position() + fragment.length(), QTextCursor.MoveMode.KeepAnchor)
            cursor.setCharFormat(g)
        f = block.blockFormat()
        f.setProperty(OPENING, new)
        f.setProperty(BOOK_LOOK, True)
        shape_format(f, new_para[1])
        f.setObjectIndex(-1)  # ni en una lista
        cursor.setPosition(block.position())
        cursor.setBlockFormat(f)

    def set_paragraph_css(self, key, value):
        """Una declaración de CSS en el style de los párrafos elegidos (text-align: justify, text-indent: 0); value
        None la quita. Un párrafo sin etiqueta propia (PDF) la recibe: <p style="…">."""
        blocks = self._selected_text_blocks() or ([self.textCursor().block()]
                                                  if self.textCursor().blockFormat().property(OPENING) else [])
        if not blocks:
            QApplication.beep()
            return
        changes = []
        for block in blocks:
            f = block.blockFormat()
            old = f.property(OPENING) or ""
            new = _with_style(old or "<p>", key, value)
            if old and new == old:
                continue
            changes.append((block, old, new))
        if not changes:
            return
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        for block, old, new in changes:
            f = block.blockFormat()
            if not old:  # un párrafo de un PDF: deja su centrado o su recuadro y pasa a llevar su etiqueta
                f.clearProperty(CENTERED)
                f.clearProperty(RIGHTED)
                edit.setPosition(block.position())
                edit.setBlockFormat(f)
            self._restyle(block, old, new)
        edit.endEditBlock()
        self.viewport().update()

    def paragraph_css(self, key):
        """Valor de key en el aspecto del párrafo del cursor (su CSS y su style), o ""."""
        return block_look(self.textCursor().block())[1].get({"text-align": "align", "text-indent": "indent"}[key], "")

    def toggle_justify(self):
        self.set_paragraph_css("text-align", None if self.paragraph_css("text-align") == "justify" else "justify")

    def toggle_indent(self):
        """Con sangría de primera línea o sin ella (text-indent). Sin nada dicho, el párrafo la lleva (el estilo de la
        app y casi todos los EPUB sangran): el primer clic la quita."""
        indent = self.paragraph_css("text-indent")
        flat = bool(indent) and re.fullmatch(r"0+(\.0+)?\s*(em|px|%)?", indent)
        self.set_paragraph_css("text-indent", "1.5em" if flat else "0")

    def is_sup(self):
        return self.currentCharFormat().verticalAlignment() == QTextCharFormat.VerticalAlignment.AlignSuperScript

    def is_small_caps(self):
        return self.currentCharFormat().fontCapitalization() == QFont.Capitalization.SmallCaps

    def heading_level(self):
        """Estilo del párrafo del cursor: None (normal), "Capítulo" o "Subtítulo" (o el tipo de su fila)."""
        f = self.textCursor().blockFormat()
        return (f.property(LEVEL) or "Capítulo") if f.property(HEADING) else None

    def set_heading(self, level):
        """Párrafo normal (None/False), capítulo ("Capítulo" o True) o subtítulo ("Subtítulo"); no en un
        párrafo vacío ni en una ilustración. Un título no va centrado."""
        level = "Capítulo" if level is True else level or None
        cursor = self.textCursor()
        block = cursor.block()
        if objects_of(block) or not block.text().strip():
            QApplication.beep()
            return
        if block.blockFormat().property(OPENING):  # con su etiqueta: <p class="x"> pasa a <h2 class="x"> y al revés,
            self.set_paragraph_style(level or "Normal")  # con sus atributos (quitarla perdía la clase del párrafo)
            return
        cur_f = block.blockFormat()
        cur_level = cur_f.property(LEVEL) if cur_f.property(HEADING) else None
        # si ya tiene ese nivel y no está en recuadro ni lista, no-op para no añadir paso de deshacer
        if level == cur_level and (not level or (not cur_f.property(FRAMED) and cur_f.objectIndex() == -1)):
            return
        cursor.beginEditBlock()
        f = block.blockFormat()
        if level:
            f.setProperty(HEADING, True)
            f.setProperty(LEVEL, level)
            if f.property(FRAMED):  # un título no va en recuadro
                unframe_format(f)
            f.setObjectIndex(-1)  # ni en una lista
            align_format(f)
        else:
            f.clearProperty(HEADING)
            f.clearProperty(LEVEL)
        f.setTopMargin(SPACE * 2 if level else 0)
        cursor.setBlockFormat(f)
        cursor.endEditBlock()
        self.look.rehighlightBlock(block)

    def _unopen(self, block):
        """Quita la etiqueta del libro del párrafo (<p class="x">) al ponerlo en una lista o un recuadro: al volcar
        ganaba ella y la lista o el recuadro se perdían al aceptar. En un EPUB de entrada el elemento conserva su clase
        (faithful usa la etiqueta del original); en la hoja se ve sin ella, y la de la cinta (sin sangría) no hace falta."""
        old = block.blockFormat().property(OPENING)
        if not old:
            return
        self._restyle(block, old, "")  # sus letras, sin el aspecto de su clase
        f = block.blockFormat()
        f.clearProperty(OPENING)
        f.clearProperty(BOOK_LOOK)
        QTextCursor(block).setBlockFormat(f)

    def toggle_heading(self):
        self.set_heading(None if self.heading_level() else "Capítulo")

    def _selected_text_blocks(self):
        """Párrafos de texto que no son título de la selección (o el del cursor), en orden."""
        cursor, doc = self.textCursor(), self.document()
        block, last = doc.findBlock(cursor.selectionStart()), doc.findBlock(cursor.selectionEnd())
        blocks = []
        while block.isValid():
            if _is_text(block):
                blocks.append(block)
            if block == last:
                break
            block = block.next()
        return blocks

    def set_align(self, how):
        """Alinea los párrafos elegidos: "center", "right" o None (izquierda); también dentro de un recuadro. Un
        elemento de lista que se centra o va a la derecha sale de ella (la lista va a la izquierda). Un deshacer."""
        blocks = self._selected_text_blocks()
        if not blocks:
            QApplication.beep()
            return
        changes = []
        for block in blocks:
            old = block.blockFormat().property(OPENING)
            if old:  # con su etiqueta (EPUB, o estilo de la cinta): en su style, que gana a sus clases
                new = _with_style(old, "text-align", how)
                if not how and paragraph_look(new)[1]["align"] not in ("", "left", "start"):
                    new = _with_style(old, "text-align", "left")
                if new != old:
                    changes.append((block, old, new, None))
                continue
            cur = block.blockFormat()
            cur_align = "center" if cur.property(CENTERED) else ("right" if cur.property(RIGHTED) else None)
            if cur_align == how and (not how or cur.objectIndex() == -1):
                continue
            f = align_format(QTextBlockFormat(cur), how)
            if how:
                f.setObjectIndex(-1)
            if f != cur:
                changes.append((block, None, None, f))
        if not changes:
            return
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        for block, old, new, f in changes:
            if old is not None:
                self._restyle(block, old, new)
            else:
                edit.setPosition(block.position())
                edit.setBlockFormat(f)
        edit.endEditBlock()

    def toggle_center(self):
        """Ctrl+E: centra el párrafo (carta, cartel) o lo devuelve a su sitio. Solo párrafos de texto."""
        self.set_align(None if self.is_centered() else "center")

    def toggle_right(self):
        """Ctrl+D, como Word en español: el párrafo a la derecha (firma, fecha de una carta) o a su sitio."""
        self.set_align(None if self.is_right() else "right")

    def list_style(self):
        """Estilo de la lista del párrafo del cursor ("disc", "decimal"…) o None."""
        return list_style(self.textCursor().block())

    def set_list(self, style):
        """Pone los párrafos elegidos en una lista de viñetas o numerada (style de convert.LIST_STYLES), como en
        Word, o los saca (None, o el estilo que ya tienen). Se unen a la lista vecina del mismo estilo: la
        numeración sigue. Un elemento de lista no va en recuadro ni alineado. Un solo deshacer.
        shortcut: dos listas del mismo estilo que quedan pegadas al borrar lo de en medio se numeran aparte en la
        hoja y seguidas en el EPUB; unirlas aquí si molesta."""
        blocks = self._selected_text_blocks()
        here = self.textCursor().block()
        if not blocks and not self.textCursor().hasSelection() and not here.text() and not here.blockFormat().property(
                HEADING):
            blocks = [here]  # como Word: la lista se empieza en el párrafo vacío y luego se escribe en ella
        if not blocks:
            QApplication.beep()
            return
        if style == list_style(blocks[0]):
            style = None
        # si se pide quitar la lista y ningún párrafo está en lista, no se crea paso de deshacer
        if not style and all(list_style(b) is None and b.blockFormat().objectIndex() == -1 for b in blocks):
            return
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        group = None
        for block in blocks:
            if style:
                self._unopen(block)
            f = block.blockFormat()
            f.setObjectIndex(-1)
            if style:
                align_format(f)
                if f.property(FRAMED):
                    unframe_format(f)
            edit.setPosition(block.position())
            edit.setBlockFormat(f)
            if style and group is None:
                near = [n for n in (block.previous(), blocks[-1].next()) if n.isValid() and list_style(n) == style]
                if near:
                    group = near[0].textList()
                    group.add(block)
                else:
                    group = edit.createList(LISTS[style])
            elif style:
                group.add(block)
        edit.endEditBlock()
        self.viewport().update()

    def is_centered(self):
        f = self.textCursor().blockFormat()
        return self.paragraph_css("text-align") == "center" if f.property(OPENING) else bool(f.property(CENTERED))

    def is_right(self):
        f = self.textCursor().blockFormat()
        return self.paragraph_css("text-align") == "right" if f.property(OPENING) else bool(f.property(RIGHTED))

    def toggle_frame(self):
        """Mete en un recuadro los párrafos de la selección (ventana de estado, cartel) o los saca. Solo texto."""
        self.set_frame(None if self.is_framed() else "")

    def set_frame(self, kind):
        """Los párrafos de la selección en un recuadro del tipo kind (convert.BOX_KINDS, "" el de siempre), o fuera
        de él con None. Solo texto; un deshacer."""
        cursor = self.textCursor()
        doc = self.document()
        first, last = doc.findBlock(cursor.selectionStart()), doc.findBlock(cursor.selectionEnd())
        blocks, block = [], first
        while block.isValid():
            if _is_text(block):
                blocks.append(block)
            if block == last:
                break
            block = block.next()
        if not blocks:
            QApplication.beep()
            return
        on = kind is not None
        # si se pide quitar recuadro y ninguno lo lleva, o ponerlo y ya lo llevan exactamente igual, no-op
        if not on and all(not b.blockFormat().property(FRAMED) for b in blocks):
            return
        if on and all(not b.blockFormat().property(OPENING) and not b.blockFormat().property(HEADING)
                     and b.blockFormat().objectIndex() == -1
                     and frame_format(QTextBlockFormat(b.blockFormat()),
                                      n == 0 and not b.previous().blockFormat().property(FRAMED),
                                      n == len(blocks) - 1 and not b.next().blockFormat().property(FRAMED),
                                      kind=kind) == b.blockFormat()
                     for n, b in enumerate(blocks)):
            return
        edit = QTextCursor(doc)
        edit.beginEditBlock()
        for n, block in enumerate(blocks):
            if on:
                self._unopen(block)
            f = block.blockFormat()
            if on:
                f.clearProperty(HEADING)
                f.clearProperty(LEVEL)
                f.setObjectIndex(-1)  # un elemento de lista sale de ella
                frame_format(f, n == 0 and not block.previous().blockFormat().property(FRAMED),
                             n == len(blocks) - 1 and not block.next().blockFormat().property(FRAMED), kind=kind)
            else:
                unframe_format(f)
            if f != block.blockFormat():
                edit.setPosition(block.position())
                edit.setBlockFormat(f)
        edit.endEditBlock()
        self.viewport().update()

    def is_framed(self):
        return bool(self.textCursor().blockFormat().property(FRAMED))

    def link_at(self):
        """Dirección del enlace donde está el cursor (o el principio de la selección), o ""."""
        cursor = QTextCursor(self.textCursor())
        cursor.setPosition(cursor.selectionStart() + (1 if cursor.hasSelection() else 0))
        f = cursor.charFormat()
        return f.anchorHref() if f.isAnchor() else ""

    def set_link(self, href):
        """Pone el enlace href en la selección (o en el enlace del cursor); con href vacío, lo quita."""
        cursor = self.textCursor()
        if not cursor.hasSelection():  # sobre un enlace sin seleccionar: todo el enlace
            here = self.link_at()
            if not here:
                QApplication.beep()
                return
            block, pos = cursor.block(), cursor.position()
            link = next((tag for tag in reversed(_stack_of(cursor.charFormat())) if _name(tag) == "a"), None)
            start = end = None
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                it += 1
                f = fragment.charFormat()
                tag = next((tag for tag in reversed(_stack_of(f)) if _name(tag) == "a"), None)
                at, stop = fragment.position(), fragment.position() + fragment.length()
                if f.anchorHref() == here and tag == link:
                    start = at if start is None else start
                    end = stop
                elif start is not None:
                    if start <= pos <= end:
                        break
                    start = end = None
            if start is None or not start <= pos <= end:
                return
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        if href:
            target_format = link_format(href)
            # si todos los caracteres de la selección ya tienen exactamente ese enlace, no-op
            start, end = cursor.selectionStart(), cursor.selectionEnd()
            all_same = True
            block = self.document().findBlock(start)
            while block.isValid() and block.position() < end:
                it = block.begin()
                while not it.atEnd():
                    fragment = it.fragment()
                    a, b = max(start, fragment.position()), min(end, fragment.position() + fragment.length())
                    if a < b:
                        cf = fragment.charFormat()
                        if not cf.isAnchor() or cf.anchorHref() != href:
                            all_same = False
                            break
                    it += 1
                if not all_same:
                    break
                block = block.next()
            if all_same and cursor.hasSelection():
                return
            cursor.beginEditBlock()
            cursor.mergeCharFormat(target_format)
            cursor.endEditBlock()
        else:  # mergeCharFormat no borra el color: quitado el enlace, el texto se quedaba azul
            start, end = cursor.selectionStart(), cursor.selectionEnd()
            piece = QTextCursor(self.document())
            block = self.document().findBlock(start)
            changes = []
            while block.isValid() and block.position() < end:
                it = block.begin()
                while not it.atEnd():
                    fragment = it.fragment()
                    a, b = max(start, fragment.position()), min(end, fragment.position() + fragment.length())
                    if a < b and fragment.charFormat().isAnchor():
                        changes.append((a, b, link_format("", fragment.charFormat())))
                    it += 1
                block = block.next()
            if not changes:
                return
            cursor.beginEditBlock()
            for a, b, new_fmt in changes:
                piece.setPosition(a)
                piece.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
                piece.setCharFormat(new_fmt)
            cursor.endEditBlock()

    def note_at(self, position):
        """(inicio, fin, texto) de la nota «[Nota: …]» que contiene position, o None."""
        block = self.document().findBlock(position)
        text, offset = block.text(), position - block.position()
        for m in convert.NOTE_MARK.finditer(text):
            start, end = u16(text, m.start()), u16(text, m.end())
            if start <= offset <= end:
                return block.position() + start, block.position() + end, m[1]
        return None

    def set_note(self, text, where=None):
        """Pone la nota text: en where (inicio, fin) de una que ya está, o en el cursor. Vacía, quita la de where."""
        cursor = self.textCursor()
        cursor.beginEditBlock()
        if where:
            cursor.setPosition(where[0])
            cursor.setPosition(where[1], QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
        else:
            cursor.clearSelection()
        text = " ".join(text.replace("[", "(").replace("]", ")").split())  # dentro, sin corchetes que la corten
        if text:
            cursor.insertText(f"[Nota: {text}]", _plain_format())
        cursor.endEditBlock()
        self.setTextCursor(cursor)

    def insert_note(self):
        """Nota del traductor en el cursor, con el cursor dentro para escribirla: «[Nota: |]»."""
        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.insertText("[Nota: ]", _plain_format())
        cursor.endEditBlock()
        cursor.movePosition(QTextCursor.MoveOperation.Left)
        self.setTextCursor(cursor)

    def change_case(self):
        """Mayús+F3, como Word: la selección pasa de minúsculas a Primera Mayúscula y a MAYÚSCULAS. Conserva
        la cursiva, la negrita y los enlaces de cada letra."""
        cursor = self.textCursor()
        if not cursor.hasSelection():
            cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        text = cursor.selectedText()
        if not text.strip():
            return
        if text == text.lower():
            starts = {m.start() for m in re.finditer(r"(?<![\w'’])\w", text)}
            mapped = (c.upper() if n in starts else c for n, c in enumerate(text))
        elif text == text.upper():
            mapped = (c.lower() for c in text)
        else:
            mapped = (c.upper() for c in text)
        start, end, doc = cursor.selectionStart(), cursor.selectionEnd(), self.document()
        at = start  # posición de Qt: un emoji ocupa dos
        cursor.beginEditBlock()
        try:
            for c, new in zip(text, mapped):
                size = 2 if ord(c) > 0xFFFF else 1
                # «ß» → «SS» o «ﬁ» → «FI» cambiarían el largo: esas letras se quedan como están
                if (new != c and len(new) == 1 and (ord(new) > 0xFFFF) == (size == 2)
                        and doc.characterAt(at) not in (" ", "￼")):
                    one = QTextCursor(doc)
                    one.setPosition(at)
                    one.setPosition(at + size, QTextCursor.MoveMode.KeepAnchor)
                    one.insertText(new, one.charFormat())
                at += size
        finally:
            cursor.endEditBlock()
        cursor.setPosition(start)
        cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cursor)

    # Copiar y pegar formato (brocha, Ctrl+Mayús+C / Ctrl+Mayús+V)
    def _cursor_char_format(self, cursor):
        """Formato de carácter en el cursor o al inicio de la selección; al principio de un párrafo con texto toma
        el primer fragmento y no el formato vacío del bloque."""
        doc = self.document()
        if cursor.hasSelection():
            start, end = cursor.selectionStart(), cursor.selectionEnd()
            block = doc.findBlock(start)
            while block.isValid() and block.position() < end:
                it = block.begin()
                while not it.atEnd():
                    fragment = it.fragment()
                    it += 1
                    a, b = max(start, fragment.position()), min(end, fragment.position() + fragment.length())
                    if a < b and not fragment.charFormat().isImageFormat():
                        return fragment.charFormat()
                block = block.next()
        f = self.currentCharFormat()
        block = cursor.block()
        if not cursor.hasSelection() and cursor.atBlockStart() and block.length() > 1 and f == block.charFormat():
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                it += 1
                if not fragment.charFormat().isImageFormat():
                    return fragment.charFormat()
        return f

    def copy_format(self):
        """Devuelve un dict con el formato de párrafo y el de carácter en el cursor."""
        cursor = self.textCursor()
        block = cursor.block()
        bf = block.blockFormat()
        cf = self._cursor_char_format(cursor)
        user_style = cf.property(USER_STYLE) or ""
        decls = _style(user_style)
        color = decls.get("color")
        if color is None and cf.hasProperty(QTextFormat.Property.ForegroundBrush) and not cf.isAnchor():
            brush = cf.foreground()
            if brush.color().alpha() > 0:
                color = brush.color().name()
        family = decls.get("font-family", "").strip().strip("\"'") or None
        if family is None:
            families = cf.fontFamilies()
            if families:
                family = families[0]
        # Enlaces y furigana no se copian como formato
        stack = tuple(t for t in _stack_of(cf) if _name(t) not in ("a", "ruby", "rt", "rp"))
        align = "center" if bf.property(CENTERED) else "right" if bf.property(RIGHTED) else None
        framed = bool(bf.property(FRAMED))
        return {
            "paragraph_style": self.paragraph_style(),
            "opening": bf.property(OPENING) or "",
            "heading": bool(bf.property(HEADING)),
            "level": self.heading_level(),
            "align": align,
            "paragraph_css": {
                "text-align": self.paragraph_css("text-align"),
                "text-indent": self.paragraph_css("text-indent"),
            },
            "framed": framed,
            "frame_kind": (bf.property(FRAME_KIND) or "") if framed else None,
            "list_style": list_style(block),
            "bold": cf.fontWeight() >= QFont.Weight.DemiBold,
            "italic": cf.fontItalic(),
            "underline": cf.fontUnderline() and not cf.isAnchor(),
            "strike": cf.fontStrikeOut(),
            "sup": cf.verticalAlignment() == QTextCharFormat.VerticalAlignment.AlignSuperScript,
            "sub": cf.verticalAlignment() == QTextCharFormat.VerticalAlignment.AlignSubScript,
            "small_caps": cf.fontCapitalization() == QFont.Capitalization.SmallCaps,
            "color": color,
            "family": family,
            "size": int(cf.property(QTextFormat.Property.FontSizeAdjustment) or 0),
            "user_style": user_style,
            "stack": stack,
        }

    def _build_pasted_char_format(self, target_fmt, block, fmt):
        """Aplica el formato de carácter de fmt sobre target_fmt, conservando enlaces y marcas invisibles."""
        para = block_look(block)[0]
        copied_stack = tuple(fmt.get("stack") or ())
        keep_a = tuple(t for t in _stack_of(target_fmt) if _name(t) == "a") if target_fmt.isAnchor() else ()
        stack = keep_a + copied_stack
        new = look_format(visual(stack, para))
        if target_fmt.isAnchor():
            link_format(target_fmt.anchorHref(), new)
        if stack:
            new.setProperty(STACK, STACK_SEP.join(stack))
        new.setFontWeight(QFont.Weight.Bold if fmt.get("bold") else QFont.Weight.Normal)
        new.setFontItalic(bool(fmt.get("italic")))
        new.setFontUnderline(bool(fmt.get("underline")) or target_fmt.isAnchor())
        new.setFontStrikeOut(bool(fmt.get("strike")))
        if fmt.get("sup"):
            new.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignSuperScript)
        elif fmt.get("sub"):
            new.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignSubScript)
        else:
            new.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignNormal)
        new.setFontCapitalization(QFont.Capitalization.SmallCaps if fmt.get("small_caps")
                                  else QFont.Capitalization.MixedCase)
        size = int(fmt.get("size") or 0)
        if size:
            new.setProperty(QTextFormat.Property.FontSizeAdjustment, size)
        else:
            new.clearProperty(QTextFormat.Property.FontSizeAdjustment)
        family = fmt.get("family")
        if family:
            new.setFontFamilies([family])
        else:
            new.clearProperty(QTextFormat.Property.FontFamilies)
        if not target_fmt.isAnchor():
            color = fmt.get("color")
            if color:
                new.setForeground(QColor(color))
            else:
                new.clearForeground()
        user_style = fmt.get("user_style") or ""
        if user_style:
            new.setProperty(USER_STYLE, user_style)
        else:
            new.clearProperty(USER_STYLE)
        for prop in (VOID, BREAK_TAG):
            if target_fmt.property(prop):
                new.setProperty(prop, target_fmt.property(prop))
        return new

    def paste_format(self, fmt):
        """Aplica fmt (de copy_format) en un solo paso de deshacer: con selección aplica carácter y párrafo a los
        párrafos tocados; sin selección, solo el de párrafo al párrafo del cursor."""
        if not isinstance(fmt, dict) or not fmt:
            return False
        cursor, doc = self.textCursor(), self.document()
        has_sel = cursor.hasSelection()
        start, end = cursor.selectionStart(), cursor.selectionEnd()
        first = doc.findBlock(start)
        last = doc.findBlock(end)
        # Si la selección termina justo al inicio del siguiente párrafo, ese párrafo no entra
        if has_sel and last != first and end == last.position():
            last = last.previous()
        blocks, block = [], first
        while block.isValid():
            if not objects_of(block) and block.text().strip():
                blocks.append(block)
            if block == last:
                break
            block = block.next()
        if not blocks and not has_sel:
            return False

        opening = fmt.get("opening") or ""
        heading = bool(fmt.get("heading"))
        level = fmt.get("level") if heading else None
        align = fmt.get("align")
        framed = bool(fmt.get("framed"))
        frame_kind = fmt.get("frame_kind") or ""
        lst = fmt.get("list_style")

        edit = QTextCursor(doc)
        edit.beginEditBlock()
        try:
            group = None
            for n, blk in enumerate(blocks):
                old_opening = blk.blockFormat().property(OPENING) or ""
                if opening:
                    f = blk.blockFormat()
                    f.clearProperty(CENTERED)
                    f.clearProperty(RIGHTED)
                    if f.property(FRAMED):
                        unframe_format(f)
                    edit.setPosition(blk.position())
                    edit.setBlockFormat(f)
                    self._restyle(blk, old_opening, opening)
                    f = blk.blockFormat()
                    if heading:
                        f.setProperty(HEADING, True)
                        f.setProperty(LEVEL, level or "Capítulo")
                        f.setTopMargin(SPACE * 2)
                    else:
                        f.clearProperty(HEADING)
                        f.clearProperty(LEVEL)
                        f.setTopMargin(0)
                    edit.setPosition(blk.position())
                    edit.setBlockFormat(f)
                else:
                    if old_opening:
                        self._unopen(blk)
                    f = blk.blockFormat()
                    f.setTextIndent(0)
                    f.setLeftMargin(0)
                    f.setRightMargin(0)
                    f.setTopMargin(0)
                    f.setBottomMargin(SPACE)
                    if heading:
                        f.setProperty(HEADING, True)
                        f.setProperty(LEVEL, level or "Capítulo")
                        if f.property(FRAMED):
                            unframe_format(f)
                        f.setObjectIndex(-1)
                        align_format(f)
                        f.setTopMargin(SPACE * 2)
                    else:
                        f.clearProperty(HEADING)
                        f.clearProperty(LEVEL)
                        if framed:
                            f.setObjectIndex(-1)
                            align_format(f, align)
                            frame_format(f, n == 0 and not blk.previous().blockFormat().property(FRAMED),
                                         n == len(blocks) - 1 and not blk.next().blockFormat().property(FRAMED),
                                         kind=frame_kind)
                        else:
                            unframe_format(f)
                            f.setObjectIndex(-1)
                            align_format(f, None if lst else align)
                    edit.setPosition(blk.position())
                    edit.setBlockFormat(f)
                    if not heading and not framed and lst and lst in LISTS:
                        if group is None:
                            near = [nb for nb in (blk.previous(), blocks[-1].next())
                                    if nb.isValid() and list_style(nb) == lst]
                            if near:
                                group = near[0].textList()
                                group.add(blk)
                            else:
                                group = edit.createList(LISTS[lst])
                        else:
                            group.add(blk)

            if has_sel:
                blk = doc.findBlock(start)
                piece = QTextCursor(doc)
                changes = []
                while blk.isValid() and blk.position() < end:
                    it = blk.begin()
                    while not it.atEnd():
                        fragment = it.fragment()
                        it += 1
                        a, b = max(start, fragment.position()), min(end, fragment.position() + fragment.length())
                        if a < b and not fragment.charFormat().isImageFormat():
                            old_cf = fragment.charFormat()
                            new_cf = self._build_pasted_char_format(old_cf, blk, fmt)
                            if new_cf != old_cf:
                                changes.append((a, b, new_cf))
                    blk = blk.next()
                for a, b, new_cf in changes:
                    piece.setPosition(a)
                    piece.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
                    piece.setCharFormat(new_cf)
        finally:
            edit.endEditBlock()
        for blk in blocks:
            self.look.rehighlightBlock(blk)
        self.viewport().update()
        return True
