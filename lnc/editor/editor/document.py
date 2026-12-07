"""Conversión entre el texto del libro y el documento Qt."""

import base64
import bisect
import binascii
import difflib
import re

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QImage,
    QPainter,
    QTextBlockFormat,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextFormat,
    QTextImageFormat,
    QTextLength,
)

from lnc.motor import convert
from lnc.qt.qtk import from_u16

from .formats import (
    BOOK_LOOK,
    BREAK_TAG,
    CANON,
    CENTERED,
    FONT_SIZE,
    FRAMED,
    FRAME_GAP,
    FRAME_KIND,
    FRAME_PAD,
    HEADING,
    ICON,
    LEVEL,
    LINE_BREAK,
    LISTS,
    OBJECT,
    OPENING,
    ORIGINAL,
    RIGHTED,
    SOURCE,
    SPACE,
    STACK,
    STACK_SEP,
    SUB,
    TABLE_PAD,
    TABLE_ROW,
    VOID,
    VOID_CHAR,
    _attr,
    _plain_format,
    _serialize,
    _stack_of,
    _style,
    _wanted,
    css_number,
    link_format,
    look_format,
    paragraph_look,
    parse_inline,
    visual,
)
from .objects import _insert_object, _insert_title
from .spelling import WORD


def is_heading_line(line):
    """¿Es un título? «# Nombre» o una línea con su etiqueta <h1>…<h6>."""
    m = convert.OPENING.match(line)
    return line.startswith("# ") or bool(m and m[1].lower() in convert.HEADING_TAGS)


def block_look(block):
    """paragraph_look del párrafo de la hoja (su etiqueta de apertura, si la tiene)."""
    return paragraph_look(block.blockFormat().property(OPENING) or "")


def char_format(italic=False, bold=False, href="", sup=False, sc=False):
    """Formato de carácter de un trozo de _runs."""
    f = link_format(href) if href else QTextCharFormat()
    f.setFontItalic(italic)
    f.setFontWeight(QFont.Weight.Bold if bold else QFont.Weight.Normal)
    f.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignSuperScript if sup
                           else QTextCharFormat.VerticalAlignment.AlignNormal)
    f.setFontCapitalization(QFont.Capitalization.SmallCaps if sc else QFont.Capitalization.MixedCase)
    return f


def _insert_marked(cursor, text, color="#888888", para=None):
    """Texto de una línea del editor como se ve en el libro (visual): cursiva, negrita, enlaces, furigana… y las
    etiquetas que no se ven guardadas en cada letra (STACK); los iconos (convert.ICON) como imagen de la altura de
    la letra, del color del texto como los separadores. para: aspecto del párrafo (paragraph_look)."""
    for kind, value, stack in parse_inline(text):
        f = look_format(visual(stack, para))
        if stack:
            f.setProperty(STACK, STACK_SEP.join(stack))
        if kind == "text":
            cursor.insertText(value, f)
            continue
        if kind == "br":
            f.setProperty(BREAK_TAG, value)
            cursor.insertText(LINE_BREAK, f)
            continue
        picture = _icon_image(value) if kind == "icon" else None
        if kind == "void" or picture is None:
            f.setProperty(VOID, value)
            cursor.insertText(VOID_CHAR, f)
            continue
        m = convert.ICON.fullmatch(value)
        marks = f
        tinted = QPainter(picture)
        tinted.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        tinted.fillRect(picture.rect(), QColor(color))
        tinted.end()
        name = f"icono:{hash(m[1])}"
        cursor.document().addResource(QTextDocument.ResourceType.ImageResource, QUrl(name), picture)
        f = QTextImageFormat()
        f.merge(marks)
        f.setName(name)
        height = QFontMetrics(cursor.document().defaultFont()).height() * 0.8
        f.setHeight(height)
        f.setWidth(picture.width() * height / max(picture.height(), 1))
        f.setVerticalAlignment(QTextCharFormat.VerticalAlignment.AlignMiddle)
        f.setProperty(ICON, value)
        cursor.insertImage(f)


def _icon_image(tag):
    """Un icono inválido del libro conserva su etiqueta, aunque la hoja no pueda dibujarlo."""
    try:
        picture = QImage.fromData(base64.b64decode(convert.ICON.fullmatch(tag)[1], validate=True))
    except binascii.Error:
        return None
    return None if picture.isNull() else picture


def validate_line(line):
    """Comprueba lo que la hoja interpreta antes de reemplazar texto."""
    prefix, body = convert.split_prefix(line)
    items = parse_inline(body)
    stack_tags = {tag for _, _, stack in items for tag in stack}
    for tag in (prefix, *sorted(stack_tags)):
        style = _style(_attr(tag, "style"))
        for key, units in (("font-size", "(em|rem|%)"), ("text-indent", "(em|px|%)?")):
            value = style.get(key, "").lower().removesuffix("!important").strip()
            css_number(value, units, strict=True)
    for kind, value, _ in items:
        if kind == "icon" and _icon_image(value) is None:
            raise ValueError("El icono en línea no contiene una imagen válida.")


def _strip(line):
    """La línea sin su prefijo de section_text: "# ", "<center>", "<marco>" o "<derecha>"."""
    return convert.split_prefix(line)[1]


def align_format(f, how=None):
    """Párrafo centrado ("center"), a la derecha ("right") o a la izquierda (None): se excluyen entre sí."""
    for prop, name in ((CENTERED, "center"), (RIGHTED, "right")):
        if how == name:
            f.setProperty(prop, True)
        else:
            f.clearProperty(prop)
    default = (Qt.AlignmentFlag.AlignHCenter
               if f.property(FRAMED) and f.property(FRAME_KIND) == "cita" else Qt.AlignmentFlag.AlignLeft)
    f.setAlignment({"center": Qt.AlignmentFlag.AlignHCenter, "right": Qt.AlignmentFlag.AlignRight}.get(how, default))
    return f


def align_of(line):
    """Alineación de una línea de section_text, como Block.align: "", "center", "frame-right", "list-decimal"…"""
    return convert.prefix_align(convert.split_prefix(line)[0])


def side_of(align):
    """"center", "right" o None (izquierda) de una alineación, también dentro de un recuadro ("frame-center")."""
    return next((side for side in ("center", "right") if align.endswith(side)), None)


def list_style(block):
    """Estilo (nombre de CSS) de la lista del párrafo, o None si no está en una."""
    group = block.textList()
    if group is None:
        return None
    style = group.format().style()
    return next((name for name, qt in LISTS.items() if qt == style), "disc")  # pegada de fuera, con otro estilo


def frame_format(f, first=False, last=False, sub=False, kind=None):
    """Formato de un párrafo en recuadro: cerca unos de otros y con sitio para el borde. Conserva su alineación.
    kind: tipo del recuadro (convert.BOX_KINDS, "" el de siempre); None lo deja como estaba."""
    f.setProperty(FRAMED, True)
    if kind is not None:
        f.setProperty(FRAME_KIND, kind)
    actual = f.property(FRAME_KIND) or ""
    if actual == "cita" and not f.property(RIGHTED):
        f.setAlignment(Qt.AlignmentFlag.AlignHCenter)
    elif not f.property(CENTERED) and not f.property(RIGHTED):
        f.setAlignment(Qt.AlignmentFlag.AlignLeft)
    f.setLeftMargin(FRAME_PAD + (SUB if sub else 0))
    f.setRightMargin(FRAME_PAD)
    f.setTopMargin(FRAME_PAD if first else FRAME_GAP)
    f.setBottomMargin(FRAME_PAD + SPACE if last else 0)
    return f


def table_format(f, row, last=False):
    """Fila de tabla (row: su alineación, convert.table_align): sitio para los bordes de sus celdas, que pinta
    Sheet.paint_tables; Look la pone en columnas iguales. last: la última, con el espacio de párrafo debajo."""
    row_format(f, row)
    f.setLeftMargin(TABLE_PAD)
    f.setRightMargin(TABLE_PAD)
    f.setTopMargin(TABLE_PAD / 2)
    f.setBottomMargin(TABLE_PAD / 2 + (SPACE if last else 0))
    return f


def row_format(f, row):
    """La alineación (convert.table_align) de una fila de tabla en su formato. Con alguna celda centrada o a la
    derecha, la fila va a la derecha y Look la ensancha hasta el borde (sheet_look._aligned_cells)."""
    f.setProperty(TABLE_ROW, row)
    aligned = bool(set(convert.cell_aligns(convert.table_options(row)[1], 64)) & {"c", "d"})
    f.setAlignment(Qt.AlignmentFlag.AlignRight if aligned else Qt.AlignmentFlag.AlignLeft)
    return f


def cell_at(text, offset):
    """Número de la celda de una fila de tabla (texto del párrafo) en la posición offset (UTF-16) de su párrafo."""
    at = from_u16(text, offset)
    return sum(1 for m in convert.TABLE_CELL.finditer(text) if m.start() + m.group().index("|") < at)


def unframe_format(f):
    """Saca el párrafo del recuadro: sus márgenes de párrafo normal."""
    f.clearProperty(FRAMED)
    f.clearProperty(FRAME_KIND)
    if not f.property(CENTERED) and not f.property(RIGHTED):
        f.setAlignment(Qt.AlignmentFlag.AlignLeft)
    f.setLeftMargin(0)
    f.setRightMargin(0)
    f.setTopMargin(0)
    f.setBottomMargin(SPACE)
    return f


def _frame_runs(lines):
    """{posición en lines: (primera de su recuadro, última, sangrada)} de las líneas con <marco>."""
    out, run = {}, []
    for i, (_, line) in enumerate(lines + [(None, "")]):
        align = align_of(line)
        # seguidas y del mismo tipo: un recuadro; otro tipo empieza otro
        if align.startswith("frame") and (not run or convert.box_kind(align) == convert.box_kind(align_of(lines[run[0]][1]))):
            run.append(i)
            continue
        bulleted = any(_strip(lines[j][1]).lstrip()[:1] in convert.BULLETS for j in run)
        for j in run:
            out[j] = (j == run[0], j == run[-1],
                      bulleted and _strip(lines[j][1]).lstrip()[:1] not in convert.BULLETS)
        run = []
    return out


def insert_lines(cursor, lines, pictures, remember=False, raw=False, color="#888888", levels=None, objects=True):
    """Pone lines ([(bloque, línea de section_text)]) en el cursor. La primera línea de texto va dentro del
    párrafo del cursor (pegar una palabra no parte el párrafo); el resto, en párrafos nuevos. remember: carga
    del editor, cada párrafo recuerda su línea. raw: texto de fuera, sin leer marcas. levels: {bloque: tipo
    de su fila} de los títulos. objects=False: "[Ilustración N]" queda como texto (pegado de fuera)."""
    frames = {} if raw else _frame_runs(list(lines))
    before = None  # estilo de lista de la línea anterior: las seguidas del mismo estilo son una sola lista
    for i, (k, line) in enumerate(lines):
        bare = line.strip()
        token = None if raw or not objects else convert.TOKEN.fullmatch(bare) or convert.PICTURE.fullmatch(bare)
        opened = None if raw else convert.OPENING.match(line)  # <p class="no-indent">, <h3>: su etiqueta
        heading = not raw and (line.startswith("# ") or bool(opened and opened[1].lower() in convert.HEADING_TAGS))
        para, shape = paragraph_look(opened[0]) if opened else ({}, {})
        align = "" if raw else align_of(line)
        centered, right = side_of(align) == "center", side_of(align) == "right"
        listed = align[5:] if align.startswith("list-") else None
        framed = i in frames
        scene = not raw and not token and bool(bare) and bool(convert.SCENE_BREAK.fullmatch(bare))
        ruler = not raw and bool(convert.RULE_LINE.fullmatch(bare))  # <hr>: se ve como una raya
        drawn = pictures.get(f"título {k}") if heading and k is not None else None
        table = align if align.startswith("table") else None
        special = bool(token or heading or scene or centered or framed or right or listed or opened or table or ruler)
        if i or (special and cursor.block().length() > 1):
            cursor.insertBlock(QTextBlockFormat(), _plain_format())
        if i or special or remember:
            f = QTextBlockFormat()
            f.setBottomMargin(SPACE)
            if k is not None:
                f.setProperty(SOURCE, k)
            if token or scene or centered:
                f.setAlignment(Qt.AlignmentFlag.AlignHCenter)
            if centered or right:
                align_format(f, "center" if centered else "right")
            if framed:
                frame_format(f, *frames[i], kind=convert.box_kind(align))
            if table:
                table_format(f, table, i + 1 == len(lines) or not align_of(lines[i + 1][1]).startswith("table"))
            if ruler:  # la raya que Qt dibuja para el <hr> de HTML, a lo ancho de la hoja
                f.setProperty(QTextFormat.Property.BlockTrailingHorizontalRulerWidth,
                              QTextLength(QTextLength.Type.PercentageLength, 100))
            if heading:
                f.setProperty(HEADING, True)
                if drawn is not None:  # el dibujo del título va centrado, como en el libro
                    f.setAlignment(Qt.AlignmentFlag.AlignHCenter)
                f.setTopMargin(SPACE * 2)
                if levels and levels.get(k):
                    f.setProperty(LEVEL, levels[k])
            if opened:
                f.setProperty(OPENING, opened[0])
                f.setProperty(BOOK_LOOK, True)
                shape_format(f, shape)
            cursor.setBlockFormat(f)
        if listed:
            group = cursor.block().previous().textList() if listed == before else None
            if group is not None:
                group.add(cursor.block())
            else:
                cursor.createList(LISTS[listed])
        before = listed
        if token:
            n = token.group(2)
            _insert_object(cursor, token.group(1), int(n) if n.isdigit() else n, pictures, color)
        elif drawn is not None:  # título dibujado (Witch 1): se ve el dibujo y vuelve a section_text como su texto
            _insert_title(cursor, drawn, _strip(line), k)
        elif raw:
            cursor.insertText(line, _plain_format())
        else:
            _insert_marked(cursor, line if raw else _strip(line), color, para)
        if remember:
            f = cursor.blockFormat()
            f.setProperty(ORIGINAL, line)
            f.setProperty(CANON, _canonical(line))
            cursor.setBlockFormat(f)


def load(document, lines, pictures, color="#888888", levels=None):
    """Llena la hoja con las líneas de section_text de cada bloque ([(k, línea)]); pictures: {N: QImage o
    texto del separador}; levels: {k: tipo de fila} de los títulos. Deshacer empieza vacío."""
    document.clear()
    cursor = QTextCursor(document)
    cursor.beginEditBlock()  # un solo aviso de cambio: Qt rehacía la maquetación en cada párrafo (−30 % al abrir)
    insert_lines(cursor, lines, pictures, remember=True, color=color, levels=levels)
    cursor.endEditBlock()
    document.clearUndoRedoStacks()


def shape_format(f, shape):
    """Formato de párrafo de un aspecto de paragraph_look: alineación, sangría de primera línea y cita."""
    align = {"center": Qt.AlignmentFlag.AlignHCenter, "right": Qt.AlignmentFlag.AlignRight,
             "justify": Qt.AlignmentFlag.AlignJustify}.get(shape.get("align"), Qt.AlignmentFlag.AlignLeft)
    f.setAlignment(align)
    indent, unit = css_number(shape.get("indent", "") or "", "(em|px|%)?")
    f.setTextIndent(indent * {"em": FONT_SIZE * 1.33, "%": 4.2}.get(unit, 1))
    f.setLeftMargin(36 if shape.get("quote") else 0)
    f.setRightMargin(36 if shape.get("quote") else 0)
    if not f.property(FRAMED) and not f.property(TABLE_ROW):  # el recuadro y la tabla llevan sus propios márgenes
        f.setTopMargin(_css_px(shape.get("above")) or (SPACE * 2 if f.property(HEADING) else 0))
        f.setBottomMargin(SPACE + _css_px(shape.get("below")))
    return f


def _css_px(value):
    """Píxeles de la hoja de un margen de CSS (1.5em, 12px); lo demás (%, auto), 0. Con tope: un 10em no deja la
    hoja vacía."""
    number, unit = css_number((value or "").strip(), "(em|rem|px)?")
    return min(120, round(number * (1 if unit == "px" else FONT_SIZE * 1.33)))


def _canonical(line):
    """Lo que _lines daría de la línea recién cargada, sin recorrer el documento (cargar el libro entero)."""
    bare = line.strip()
    if convert.TOKEN.fullmatch(bare):
        return bare
    head, body = convert.split_prefix(line)
    text = _serialize(parse_inline(body))
    if not head.startswith(("<pre>", "<pre ")):
        text = text.strip()
    text = convert.HASH + text[1:] if not head and text.startswith("# ") else text  # como _lines
    return head + text if text else ""


def _lines(block):
    """Líneas de section_text de un párrafo de la hoja: su texto con sus etiquetas (las que tenía y las que pide
    lo puesto con la cinta), y cada objeto en su línea."""
    f = block.blockFormat()
    heading = bool(f.property(HEADING))
    side = "center" if f.property(CENTERED) else "right" if f.property(RIGHTED) else ""
    kind = f.property(FRAME_KIND) or ""
    align = f.property(TABLE_ROW) or (f"frame-{side}".rstrip("-") + (f":{kind}" if kind else "") if f.property(FRAMED)
             else f"list-{list_style(block)}" if block.textList() else side)
    opening = f.property(OPENING)
    prefix = opening if opening else "# " if heading else convert.align_prefix(align)
    para = paragraph_look(opening)[0] if opening else {}
    out, seq = [], []

    def flush():
        text = _serialize(seq)
        if not prefix.startswith(("<pre>", "<pre ")):
            text = text.strip()
        seq.clear()
        if text:  # un párrafo que empieza por «# » escrito no es un título
            out.append(prefix + (convert.HASH + text[1:] if not prefix and text.startswith("# ") else text))

    it = block.begin()
    while not it.atEnd():
        fragment = it.fragment()
        f = fragment.charFormat()
        it += 1
        name = f.property(OBJECT) if f.isImageFormat() else None
        if name:
            flush()
            out.append(f"[{name}]")
            continue
        tags = _wanted(f, _stack_of(f), para)
        icon = f.property(ICON) if f.isImageFormat() else None
        if icon:
            seq.append(("icon", icon, tags))
            continue
        if f.isImageFormat():
            continue
        text = fragment.text()
        void = f.property(VOID)
        markers = LINE_BREAK + (VOID_CHAR if void else "")
        pieces = re.split(f"([{markers}])", text) if void or LINE_BREAK in text else (text,)
        for piece in pieces:
            if piece == LINE_BREAK:
                seq.append(("br", f.property(BREAK_TAG) or "<br/>", tags))
            elif void and piece == VOID_CHAR:
                seq.append(("void", void, tags))
            elif piece:
                seq.append(("text", piece, tags))
    flush()
    return out


def block_lines(block):
    """Como _lines, pero un párrafo que vuelve a estar como al cargar da su línea original (mismo texto
    para edit_section: conserva su página y su recuadro)."""
    lines = _lines(block)
    f = block.blockFormat()
    original = original_of(block)
    if original is not None and "\n\n".join(lines) == (f.property(CANON) or ""):
        return [original]
    return lines


def dump(document):
    """El texto de la hoja en el formato de section_text."""
    out, block = [], document.firstBlock()
    while block.isValid():
        out += [line for line in block_lines(block) if line.strip()]
        block = block.next()
    return "\n\n".join(out)


def dump_levels(document, known=None):
    """Las líneas de dump con el tipo de cada título ("Capítulo", "Subtítulo"…; None en lo demás). known: las líneas
    de cada párrafo, si ya se tienen (Sheet.all_lines)."""
    out, block, n = [], document.firstBlock(), 0
    while block.isValid():
        f = block.blockFormat()
        level = (f.property(LEVEL) or "Capítulo") if f.property(HEADING) else None
        lines = known[n] if known is not None else [line for line in block_lines(block) if line.strip()]
        out += [(line, level if is_heading_line(line) else None) for line in lines]
        block, n = block.next(), n + 1
    return out


def objects_of(block):
    """Marcas de los objetos del párrafo ("Ilustración 3")."""
    found, it = [], block.begin()
    while not it.atEnd():
        f = it.fragment().charFormat()
        if f.isImageFormat() and f.property(OBJECT):
            found.append(f.property(OBJECT))
        it += 1
    return found


def original_of(block):
    """Línea con que se cargó el párrafo, o None si es nuevo. PySide da [] por una propiedad "" (párrafo vacío)."""
    value = block.blockFormat().property(ORIGINAL)
    return "" if value == [] else value


def compared(block, firsts=None):
    """Línea con que «Mostrar cambios» compara el párrafo: la del principio si se aceptaron cambios otras veces
    (firsts: {línea: la del principio, None si el párrafo es nuevo desde entonces}), si no la cargada."""
    original = original_of(block)
    if original is not None and (convert.TOKEN.fullmatch(original.strip()) or convert.PICTURE.fullmatch(original.strip())) \
            and not objects_of(block):
        return None  # era una ilustración o un separador y ya no la tiene: lo escrito en su sitio es nuevo
    return firsts.get(original, original) if firsts and original is not None else original


def _same(line):
    """Línea comparable: sin el número de las marcas («[Separador 7]»), que cambia con otros capítulos."""
    return convert.TOKEN.sub(r"[\1]", line.strip())


def removed_text(line):
    """Cómo se enseña tachado lo quitado entero: el texto, o «[Ilustración]» y «[Separador]» sin su número."""
    if m := convert.PICTURE.fullmatch(line.strip()):
        return "[Separador]" if m[1] == "Separador" else "[Ilustración]"
    return _same(line) if convert.TOKEN.fullmatch(line.strip()) else plain_line(line)


def deleted_paragraphs(doc, baseline, firsts=None):
    """{n.º de párrafo: ([quitados delante], [quitados detrás], [unidos a él])} frente a baseline: los párrafos,
    ilustraciones y separadores quitados enteros, que «Mostrar cambios» no marcaba (no queda texto en que
    marcarlos). Van en el párrafo de texto que seguía (o tras el último). Uno unido al de antes (Retroceso al
    principio o Supr al final) no se quitó: su texto sigue al final de ese, y se marca solo la unión. Se alinea en
    orden: todos los separadores son «[Separador]», y uno quitado no se veía si quedaba otro."""
    blocks, keys, markable = [], [], []
    block = doc.firstBlock()
    while block.isValid():
        line = compared(block, firsts)
        parts = [x for x in _lines(block) if x.strip()] if objects_of(block) else []
        if len(parts) > 1:  # objeto y texto en un párrafo (pegados): cada línea con la suya, como los guarda dump
            for part in parts[:-1]:
                keys.append(_same(part))
                blocks.append(block)
            line = parts[-1]
        # uno nuevo no casa con nada; uno vaciado tampoco (recuerda su original, pero no se guarda: está quitado)
        empty = not block.text().strip() and bool(line and line.strip())
        keys.append(_same(line) if line is not None and not empty else ("nuevo", len(blocks)))
        if block.text().strip():  # también una ilustración: lo quitado justo antes va con ella, no con el texto de tras ella
            markable.append(block.blockNumber())
        blocks.append(block)
        block = block.next()
    out = {}

    def put(n, slot, lines):
        out.setdefault(n, ([], [], []))[slot].extend(lines)
    before_keys = [_same(line) for line in baseline]
    first, end_before, end_after = 0, len(before_keys), len(keys)
    while first < min(end_before, end_after) and before_keys[first] == keys[first]:
        first += 1
    while end_before > first and end_after > first and before_keys[end_before - 1] == keys[end_after - 1]:
        end_before -= 1
        end_after -= 1
    ops = difflib.SequenceMatcher(None, before_keys[first:end_before], keys[first:end_after],
                                  autojunk=False).get_opcodes()
    for op, i1, i2, j1, j2 in ops:
        i1, i2, j1 = i1 + first, i2 + first, j1 + first
        pending = [line for line in baseline[i1:i2] if line.strip()] if op in ("delete", "replace") else []
        before = blocks[j1 - 1] if j1 else None
        if before is not None and pending and before.blockNumber() in markable:
            rest, joined = before.text().rstrip(), []
            while pending and not convert.TOKEN.fullmatch(pending[-1].strip()):
                text = plain_line(pending[-1]).strip()
                if not text or not rest.endswith(text) or len(rest) == len(text):
                    break
                joined.insert(0, pending.pop())
                rest = rest[:-len(text)].rstrip()
            if joined:
                put(before.blockNumber(), 2, joined)
        if pending and markable:
            n = bisect.bisect_left(markable, blocks[j1].blockNumber()) if j1 < len(blocks) else len(markable)
            if n < len(markable):
                put(markable[n], 0, pending)
            else:
                put(markable[-1], 1, pending)
        elif pending and blocks:  # el capítulo entero quitado: debajo del párrafo vacío que queda
            put(blocks[0].blockNumber(), 1, pending)
    return out


def source_of(block):
    """Bloque del libro del que viene el párrafo: el de su objeto, o el que recuerda su formato."""
    objects = [name for name in objects_of(block) if name.split()[1].isdigit()]  # una imagen nueva no es del libro
    if objects:
        return int(objects[0].split()[1])
    value = block.blockFormat().property(SOURCE)
    return int(value) if value is not None else None


def _is_text(block):
    """Párrafo de texto normal (ni título, ni objeto, ni separador escrito, ni vacío)."""
    bare = block.text().strip()
    return (bool(bare) and not block.blockFormat().property(HEADING) and not objects_of(block)
            and not convert.SCENE_BREAK.fullmatch(bare))


def _matches(text, words):
    """Las palabras de text que están en words (en minúscula), sin distinguir mayúsculas: «Fin» si está «fin»."""
    return (m for m in WORD.finditer(text) if m[0].lower() in words) if words else iter(())


def format_spans(before, after):
    """[(inicio, largo)] de las letras de after con otro formato (cursiva, negrita, enlace…) que en before, si las dos
    líneas dicen lo mismo. Sin esto, poner una palabra en cursiva solo encendía la barra del margen."""
    def stacks(line):
        out = []
        for kind, value, stack in parse_inline(_strip(line)):
            out += [stack] * (len(value) if kind == "text" else 1)
        return out
    a, b = stacks(before), stacks(after)
    if len(a) != len(b):
        return []
    spans, start = [], None
    for i, (x, y) in enumerate(zip(a + [None], b + [None])):
        if x != y and start is None:
            start = i
        elif x == y and start is not None:
            spans.append((start, i - start))
            start = None
    return spans


def plain_line(line):
    """Texto de una línea de section_text como se ve en la hoja: sin su prefijo ni sus marcas de formato."""
    # el icono es un objeto: un carácter; una etiqueta vacía, el invisible que la lleva
    shown = {"text": None, "br": LINE_BREAK, "void": VOID_CHAR, "icon": "￼"}
    return "".join(shown[kind] or value for kind, value, _ in parse_inline(_strip(line)))


class DocumentMixin:
    """Mantiene las líneas, los orígenes y las tablas del documento."""

    def dumped(self, document=None):
        """Como dump, con las líneas recordadas por all_lines: aceptar volcaba cada capítulo visitado cuatro veces
        (1,6 s con uno de 900 párrafos)."""
        return "\n\n".join(line for lines in self.all_lines(document) for line in lines)

    def forget(self, document, pos, added):
        """Los párrafos tocados (texto, formato o deshacer) se vuelven a comparar en changed_blocks. Lo que repinta el
        aspecto (subrayar la ortografía) avisa igual y no toca nada: se recuerda."""
        if getattr(self.look, "painting", False) and self.look.document() is document:
            return
        known, block, last = self.known[document], document.findBlock(pos), document.findBlock(pos + added)
        lines = self.lines_known.setdefault(document, {})
        while block.isValid():
            known.pop(block.fragmentIndex(), None)
            lines.pop(block.fragmentIndex(), None)
            if block == last:
                break
            block = block.next()

    def all_lines(self, document=None):
        """[[líneas de dump] de cada párrafo] de la hoja (o de document, otro capítulo ya cargado), en orden. Cada
        párrafo se recuerda hasta que se toca (forget): volcar la hoja entera en cada tecla tardaba 50 ms en un
        capítulo largo."""
        doc = document or self.document()
        known, out, block = self.lines_known.setdefault(doc, {}), [], doc.firstBlock()
        while block.isValid():
            seen = known.get(block.fragmentIndex())
            if seen is None or seen[0] != block.revision():
                seen = known[block.fragmentIndex()] = (block.revision(),
                                                       [line for line in block_lines(block) if line.strip()])
            out.append(seen[1])
            block = block.next()
        return out

    def relink(self, document, loaded, pos, added):
        """Al partir un párrafo, el nuevo copia el formato del de arriba y con él su origen. Si el trozo nuevo
        vuelve a ser un párrafo cargado cuyo bloque ya no tiene párrafo (se unió y se vuelve a separar),
        recupera ese bloque: el PDF lo recuadra a él y se guarda tal cual. En el mismo paso de deshacer."""
        if getattr(self, "relinking", False):
            return
        block, last = document.findBlock(pos), document.findBlock(pos + added)
        before = source_of(block.previous()) if block.previous().isValid() else None
        used = None  # orígenes en la hoja: se miran una vez por cambio, no por párrafo (pegar 300 tardaba 86 s)
        while block.isValid():
            k = source_of(block)
            # el del de arriba de antes de recuperar el suyo: si no, solo se recuperaba un párrafo de cada dos
            if before is not None and k == before and not objects_of(block):
                if used is None:
                    used, other = set(), document.firstBlock()
                    while other.isValid():
                        used.add(source_of(other))
                        other = other.next()
                text = "\n\n".join(_lines(block))
                match = next(((j, line) for j, line in loaded.get(text, ()) if j not in used), None)
                if match:
                    used.add(match[0])
                    f = block.blockFormat()
                    f.setProperty(SOURCE, match[0])
                    f.setProperty(ORIGINAL, match[1])
                    f.setProperty(CANON, text)
                    cursor = QTextCursor(block)
                    self.relinking = True
                    try:
                        cursor.joinPreviousEditBlock()
                        cursor.setBlockFormat(f)
                        cursor.endEditBlock()
                    finally:
                        self.relinking = False
            before = k
            if block == last:
                break
            block = block.next()

    def insert_table(self, columns, rows, head=True):
        """Tabla tras el párrafo del cursor: una línea por fila y « | » entre las celdas, para escribir encima; con
        head, la primera es la cabecera. Un deshacer."""
        data = ([tuple(f"Columna {n + 1}" for n in range(columns))] if head else []) + [
            tuple(f"Celda {n + 1}" for n in range(columns)) for _ in range(rows)]
        self.set_table(data, head=head)

    def table_at(self, block=None):
        """Si block (o el cursor) está en una tabla de la hoja, devuelve (primer_bloque, último_bloque, [[celdas]],
        tiene_cabecera, [bordes quitados de convert.TABLE_BORDERS], [letras de alineación de cada fila]); si no,
        None."""
        here = block if block is not None else self.textCursor().block()
        if not here.isValid() or not here.blockFormat().property(TABLE_ROW):
            return None
        start = end = here
        while start.previous().isValid() and start.previous().blockFormat().property(TABLE_ROW):
            start = start.previous()
        while end.next().isValid() and end.next().blockFormat().property(TABLE_ROW):
            end = end.next()
        has_head, options = convert.table_options(start.blockFormat().property(TABLE_ROW))
        rows_data, row_options, cur = [], [], start
        while cur.isValid():
            row_options.append(convert.table_options(cur.blockFormat().property(TABLE_ROW))[1])
            raw = _lines(cur)
            body = convert.split_prefix(raw[0])[1] if raw else cur.text()
            cells = [c.strip() for c in convert.TABLE_CELL.split(body)]
            rows_data.append(cells)
            if cur == end:
                break
            cur = cur.next()
        width = max((len(r) for r in rows_data), default=1)
        rows_data = [r + [""] * (width - len(r)) for r in rows_data]
        aligns = [convert.cell_aligns(chosen, width) for chosen in row_options]
        return start, end, rows_data, has_head, [o for o in options if o in convert.TABLE_BORDERS], aligns

    def set_table(self, rows_data, head=True, replace=None, options=(), aligns=None):
        """Inserta o sustituye una tabla ([[celda, …], …]) en un solo paso de deshacer. Si replace=(inicio, fin)
        está dado, sustituye esas filas contiguas; si rows_data está vacío, borra la tabla. options: las de
        convert.TABLE_OPTIONS (alineación del texto y bordes quitados), en todas sus filas; aligns: las letras de
        alineación de cada fila (convert.CELL_ALIGNS), que cambian la de options."""
        if not rows_data:
            if replace:
                self.delete_table(replace)
            return
        lines = []
        for idx, row in enumerate(rows_data):
            chosen = convert.with_cell_aligns(options, aligns[idx]) if aligns else options
            prefix = convert.align_prefix(convert.table_align(head and idx == 0, chosen))
            cells = [re.sub(r"\s*\|\s*", " / ", str(c).replace("\n", " ").strip()) for c in row]
            lines.append((None, prefix + " | ".join(cells)))
        cursor = self.textCursor()
        cursor.beginEditBlock()
        if replace:
            start, end = replace
            cursor.setPosition(start.position())
            cursor.setPosition(end.position() + end.length() - 1, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
            first_block = cursor.block()
            first_fmt = QTextBlockFormat()
            table_format(first_fmt, convert.table_align(head, options))
            cursor.setBlockFormat(first_fmt)
            insert_lines(cursor, lines, self.pictures)
            # si el primer bloque quedó vacío por el salto inicial de insert_lines, se limpia
            if first_block.isValid() and not first_block.text().strip() and first_block.next().isValid():
                clean_cur = QTextCursor(first_block)
                clean_cur.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
                clean_cur.removeSelectedText()
        else:
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            insert_lines(cursor, lines, self.pictures)
        cursor.endEditBlock()
        self.setTextCursor(cursor)

    def delete_table(self, replace=None):
        """Borra la tabla del cursor (o de replace=(inicio, fin)) en un solo paso de deshacer."""
        found = replace or (self.table_at()[:2] if self.table_at() else None)
        if not found:
            return
        start, end = found
        cursor = self.textCursor()
        cursor.beginEditBlock()
        if end.next().isValid():
            cursor.setPosition(start.position())
            cursor.setPosition(end.next().position(), QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
        elif start.previous().isValid():
            prev = start.previous()
            cursor.setPosition(prev.position() + prev.length() - 1)
            cursor.setPosition(end.position() + end.length() - 1, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
        else:
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.removeSelectedText()
            cursor.setBlockFormat(QTextBlockFormat())
        cursor.endEditBlock()
        self.setTextCursor(cursor)

    def fix_typography(self):
        """La limpieza tipográfica del EPUB (convert._typography) escrita en la hoja: rayas de diálogo,
        comillas «», puntos suspensivos. Conserva cursiva, notas y enlaces. Devuelve cuántos párrafos cambió."""
        doc, changed = self.document(), 0
        edit = QTextCursor(doc)
        edit.beginEditBlock()
        block = doc.firstBlock()
        while block.isValid():
            lines = [] if objects_of(block) or not block.text().strip() else _lines(block)
            if len(lines) == 1:
                heading = bool(block.blockFormat().property(HEADING))
                body = _strip(lines[0])
                typed = convert._typography(convert._inline(body), dashes=not heading)
                new = convert.line_unescape(convert.NOTE.sub(r"[Nota: \1]", typed))
                if new != body:
                    self._set_block_text(block, new)
                    changed += 1
            block = block.next()
        edit.endEditBlock()
        return changed

    def _set_block_text(self, block, line):
        """Cambia el texto del párrafo por line (con <i>/<b>/<a href>), sin tocar su formato de párrafo."""
        cursor = QTextCursor(self.document())
        cursor.setPosition(block.position())
        cursor.setPosition(block.position() + block.length() - 1, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        _insert_marked(cursor, line, self.color, block_look(block)[0])  # los iconos, del color de los de la hoja
