"""Copiar y pegar formato (brocha, Ctrl+Mayús+C / Ctrl+Mayús+V) en la hoja Qt."""

import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextCursor, QTextFormat

from lnc.motor import convert

from .document import (
    align_format,
    block_look,
    frame_format,
    list_style,
    objects_of,
    unframe_format,
)
from .formats import (
    BREAK_TAG,
    CENTERED,
    FRAMED,
    FRAME_BORDER,
    FRAME_KIND,
    HEADING,
    HIGHLIGHT_INK,
    LEVEL,
    LISTS,
    MARKED,
    MONO,
    OPENING,
    RIGHTED,
    SPACE,
    STACK,
    STACK_SEP,
    USER_STYLE,
    VOID,
    _name,
    _stack_of,
    _style,
    _with_style,
    link_format,
    look_format,
    visual,
)

_ID_ATTR = re.compile(r"""\s+id\s*=\s*(?:"[^"]*"|'[^']*')""", re.I)


def _strip_id(opening):
    """Quita el atributo id de una etiqueta de apertura para no duplicar anclas al copiar formato."""
    return _ID_ATTR.sub("", opening) if opening else ""


def _extract_id(opening):
    """Atributo id completo (con espacio inicial) de una etiqueta de apertura, o '' si no tiene."""
    m = _ID_ATTR.search(opening or "")
    return m[0] if m else ""


def _with_target_id(opening, old_opening):
    """Devuelve opening sin el id de origen y conservando el id propio de old_opening."""
    clean = _strip_id(opening)
    target_id = _extract_id(old_opening)
    if not target_id or not clean:
        return clean
    return clean[:-1] + target_id + ">" if clean.endswith(">") else clean


def _is_paintable(block):
    """True si el bloque admite copiar/pegar formato (texto o título; nunca vacío, objeto ni separador)."""
    bare = block.text().strip()
    return (bool(bare) and not objects_of(block)
            and not convert.SCENE_BREAK.fullmatch(bare) and not convert.RULE_LINE.fullmatch(bare))


class PainterMixin:
    """Copia el formato de párrafo y carácter del cursor y lo pega en un solo paso de deshacer."""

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
        """Devuelve un dict con el formato de párrafo y el de carácter en el cursor (sin id de ancla)."""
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
            "opening": _strip_id(bf.property(OPENING) or ""),
            "heading": bool(bf.property(HEADING)),
            "level": self.heading_level(),
            "align": align,
            "paragraph_css": {
                "text-align": self.paragraph_css("text-align"),
                "text-indent": self.paragraph_css("text-indent"),
            },
            "framed": framed,
            "frame_kind": (bf.property(FRAME_KIND) or "") if framed else None,
            "frame_border": (bf.property(FRAME_BORDER) or "") if framed else None,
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
            "mono": bool(cf.property(MONO)),
            "marked": bool(cf.property(MARKED)),
            "background": cf.background().color().name(QColor.NameFormat.HexArgb)
            if cf.background().style() != Qt.BrushStyle.NoBrush else None,
            "stack": stack,
        }

    def _build_pasted_char_format(self, target_fmt, block, fmt):
        """Aplica el formato de carácter de fmt sobre target_fmt, conservando enlaces, furigana y marcas invisibles."""
        para = block_look(block)[0]
        target_stack = _stack_of(target_fmt)
        target_names = {_name(t) for t in target_stack}
        keep_a = tuple(t for t in target_stack if _name(t) == "a") if target_fmt.isAnchor() else ()

        # En la lectura (<rt>) o paréntesis (<rp>) de un furigana, conservar su estructura y aspecto propios
        if "rt" in target_names or "rp" in target_names:
            keep_ruby = tuple(t for t in target_stack if _name(t) in ("ruby", "rt", "rp"))
            stack = keep_a + keep_ruby
            new = look_format(visual(stack, para))
            if target_fmt.isAnchor():
                link_format(target_fmt.anchorHref(), new)
            if stack:
                new.setProperty(STACK, STACK_SEP.join(stack))
            for prop in (VOID, BREAK_TAG):
                if target_fmt.property(prop):
                    new.setProperty(prop, target_fmt.property(prop))
            return new

        keep_ruby = tuple(t for t in target_stack if _name(t) == "ruby")
        copied_stack = tuple(fmt.get("stack") or ())
        stack = keep_a + keep_ruby + copied_stack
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
        # monoespaciado y resaltado puestos con la cinta: aún no están en la pila de etiquetas
        for prop, on in ((MONO, fmt.get("mono")), (MARKED, fmt.get("marked"))):
            if on:
                new.setProperty(prop, True)
            else:
                new.clearProperty(prop)
        if fmt.get("mono") and not family:
            new.setFontFamilies(["Consolas"])
        if fmt.get("background"):
            new.setBackground(QColor(fmt["background"]))
            if not fmt.get("color") and not target_fmt.isAnchor():
                new.setForeground(QColor(HIGHLIGHT_INK))
        else:
            new.clearBackground()
        for prop in (VOID, BREAK_TAG):
            if target_fmt.property(prop):
                new.setProperty(prop, target_fmt.property(prop))
        return new

    def paste_format(self, fmt):
        """Aplica fmt (de copy_format) en un solo paso de deshacer: con selección aplica carácter y párrafo a los
        párrafos tocados; sin selección, solo el de párrafo al párrafo del cursor. Salta separadores e ilustraciones."""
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
            if _is_paintable(block):
                blocks.append(block)
            if block == last:
                break
            block = block.next()
        if not blocks:
            return False

        opening = _strip_id(fmt.get("opening") or "")
        heading = bool(fmt.get("heading"))
        level = fmt.get("level") if heading else None
        align = fmt.get("align")
        framed = bool(fmt.get("framed"))
        frame_kind = fmt.get("frame_kind") or ""
        frame_border = fmt.get("frame_border") or ""
        lst = fmt.get("list_style")

        edit = QTextCursor(doc)
        edit.beginEditBlock()
        try:
            group = None
            for n, blk in enumerate(blocks):
                old_opening = blk.blockFormat().property(OPENING) or ""
                target_id = _extract_id(old_opening)
                eff_opening = _with_target_id(opening, old_opening) if opening else ""
                if not eff_opening and target_id and not framed and not lst:
                    # Conservar el ancla id propia del destino aunque el origen no lleve etiqueta de apertura
                    if heading:
                        tag = "h1" if (level or "Capítulo") == "Capítulo" else "h2"
                        eff_opening = f"<{tag}{target_id}>"
                    else:
                        eff_opening = _with_style(f"<p{target_id}>", "text-align", align)
                if eff_opening:
                    f = blk.blockFormat()
                    f.clearProperty(CENTERED)
                    f.clearProperty(RIGHTED)
                    if f.property(FRAMED):
                        unframe_format(f)
                    edit.setPosition(blk.position())
                    edit.setBlockFormat(f)
                    self._restyle(blk, old_opening, eff_opening)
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

                            def same_frame(other):
                                bf = other.blockFormat()
                                return bool(other.isValid() and bf.property(FRAMED)
                                            and (bf.property(FRAME_KIND) or "",
                                                 bf.property(FRAME_BORDER) or "") == (frame_kind, frame_border))

                            frame_format(f, n == 0 and not same_frame(blk.previous()),
                                         n == len(blocks) - 1 and not same_frame(blk.next()),
                                         kind=frame_kind, border=frame_border)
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
                    if not _is_paintable(blk):
                        blk = blk.next()
                        continue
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
            self.refit_frames(blocks)
        finally:
            edit.endEditBlock()
        for blk in blocks:
            self.look.rehighlightBlock(blk)
        self.viewport().update()
        return True
