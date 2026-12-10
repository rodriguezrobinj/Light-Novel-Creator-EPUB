"""Tablas de la hoja: las filas del libro («<tabla …>A | B») son una tabla de Qt de verdad, así el texto largo baja
de línea dentro de su celda. El primer párrafo de la primera celda propia de cada fila (no la de una celda alta de
arriba) da la línea entera de la fila y las demás celdas no dan ninguna: para el resto del editor, una línea sigue
siendo un párrafo. Una fila tapada entera por celdas altas no tiene párrafo: su línea sale con la de la fila de
encima. La cabecera y los bordes son de la tabla (su formato, TABLE_ROW); la alineación y las celdas unidas (a lo
ancho y a lo alto), de cada fila."""

import re

from PySide6.QtCore import Qt
from PySide6.QtGui import (QBrush, QColor, QTextBlockFormat, QTextCharFormat, QTextCursor,
                           QTextDocumentFragment, QTextFormat, QTextFrameFormat, QTextLength, QTextTableFormat)

from lnc.motor import convert

from .document import _insert_marked, _plain_lines, source_of
from .formats import (CANON, CELL_BG, CELL_BORDER, FRAMED, FRAME_PAD, ORIGINAL, SOURCE, SPACE, TABLE_PAD, TABLE_ROW)

BORDER = QColor("#888888")
HEAD_TINT = QColor(128, 128, 128, 40)  # la cabecera, como el gris de table.tabla th, en los dos temas
ZEBRA_TINT = QColor(128, 128, 128, 18)  # filas pares de cuerpo en «cebra», igual en claro y oscuro
GAME_BG = QColor("#000000")
GAME_HEAD = QColor("#001248")
GAME_BORDER = QColor("#00219b")
GAME_INK = QColor("#ffffff")
ALIGN_FLAGS = {"i": Qt.AlignmentFlag.AlignLeft, "c": Qt.AlignmentFlag.AlignHCenter,
               "d": Qt.AlignmentFlag.AlignRight, "j": Qt.AlignmentFlag.AlignJustify}
_V = QTextCharFormat.VerticalAlignment
VALIGN_FLAGS = {"a": _V.AlignTop, "m": _V.AlignMiddle, "b": _V.AlignBottom}  # letra de convert.CELL_VALIGNS
_SIDES = ("Top", "Bottom", "Left", "Right")
_SIDE_PAIRS = (("top", "Top"), ("bottom", "Bottom"), ("left", "Left"), ("right", "Right"))
_QT_BSTYLE = {
    "none": QTextFrameFormat.BorderStyle.BorderStyle_None,
    "solid": QTextFrameFormat.BorderStyle.BorderStyle_Solid,
    "double": QTextFrameFormat.BorderStyle.BorderStyle_Double,
    "dotted": QTextFrameFormat.BorderStyle.BorderStyle_Dotted,
    "dashed": QTextFrameFormat.BorderStyle.BorderStyle_Dashed,
}
EDGE_GRIP = 4  # píxeles a cada lado del borde entre dos columnas que lo cogen para ensanchar
MIN_COLUMN_PX = 24  # una columna no se estrecha más que esto al arrastrar
COVERED_SOURCES = QTextFormat.Property.UserProperty.value + 21  # filas sin párrafo propio


def table_of(block):
    """La tabla de Qt del párrafo, o None si no está en una."""
    return QTextCursor(block).currentTable() if block.isValid() else None


def table_options(table):
    """(cabecera, [bordes quitados de convert.TABLE_BORDERS, «anchos-…», estilo y colores]) de la tabla."""
    from .raw_table import is_raw_table, raw_table_info
    if is_raw_table(table):
        info = raw_table_info(table)
        return info[1], convert.table_kept(info[2])
    head, options = convert.table_options(table.format().property(TABLE_ROW) or "table")
    return head, convert.table_kept(options)


def table_style(table):
    """Estilo de la tabla (clave de convert.TABLE_STYLES), o "" si es el normal."""
    return next((o for o in table_options(table)[1] if o in convert.TABLE_STYLES), "")


def _whole_widths(widths):
    """Redondea una lista de % a enteros positivos que suman 100."""
    whole = [max(1, round(w)) for w in widths]
    diff = 100 - sum(whole)
    if diff > 0:
        whole[whole.index(max(whole))] += diff
    elif diff < 0:
        for _ in range(-diff):
            idx = max(range(len(whole)), key=lambda i: whole[i])
            if whole[idx] > 1:
                whole[idx] -= 1
    return whole


def _with_widths(options, widths):
    """Sustituye «anchos-…» en options por widths (enteros que suman 100), o la quita si es None."""
    kept = [o for o in options if not convert.COL_WIDTHS.fullmatch(o)]
    return kept + ([convert.widths_option(_whole_widths(widths))] if widths else [])


def column_widths(table):
    """% de cada columna: los de sus «anchos-…» (o <colgroup> en RAW_TABLE) o, sin ellos, iguales."""
    from .raw_table import is_raw_table, parse_raw_table, raw_table_line
    cols = table.columns()
    if is_raw_table(table):
        cw = parse_raw_table(raw_table_line(table))["col_widths"]
        return cw if len(cw) == cols and sum(cw) > 0 else [100 / cols] * cols
    return convert.col_widths(table_options(table)[1], cols) or [100 / cols] * cols


def cell_box(cell):
    """Rectángulo (del documento) del texto de la celda: el de sus párrafos juntos. En una celda, la posición del
    párrafo (block.layout) es la de dentro de ella; la del documento la da su maquetación."""
    layout, box = cell.firstCursorPosition().document().documentLayout(), None
    for b in cell_blocks(cell):
        rect = layout.blockBoundingRect(b)
        box = rect if box is None else box.united(rect)
    return box


def cell_blocks(cell):
    """Los párrafos de una celda (casi siempre uno; más si se pegaron varios)."""
    block, out = cell.firstCursorPosition().block(), []
    while block.isValid() and block.position() <= cell.lastPosition():
        out.append(block)
        block = block.next()
    return out


def cell_letter(cell):
    """Letra de alineación (convert.CELL_ALIGNS) de la celda: la de su primer párrafo."""
    flags = cell.firstCursorPosition().block().blockFormat().alignment()
    return next((code for code, flag in ALIGN_FLAGS.items() if code != "i" and flags & flag == flag), "i")


def cell_vletter(cell):
    """Letra de alineación vertical (convert.CELL_VALIGNS) de la celda."""
    v = cell.format().verticalAlignment()
    return next((code for code, flag in VALIGN_FLAGS.items() if flag == v), "a")


def row_cells(table, r):
    """Las celdas que empiezan en r, una vez cada una."""
    return [cell for c in range(table.columns()) if (cell := table.cellAt(r, c)).row() == r and cell.column() == c]


def row_first(table, r):
    """Primer cursor propio de la fila, si tiene alguno."""
    for c in range(table.columns()):
        cell = table.cellAt(r, c)
        if cell.row() == r:
            return cell.firstCursorPosition()
    return None


def row_sources(table):
    """Bloque del libro (SOURCE) de cada fila; el de una fila tapada entera vive en el formato de la tabla."""
    covered = table.format().property(COVERED_SOURCES) or {}
    return [source_of(first.block()) if (first := row_first(table, r)) is not None else covered.get(str(r))
            for r in range(table.rows())]


def set_row_sources(table, sources):
    """Guarda los orígenes tapados en el formato de Qt para que sigan el deshacer."""
    covered = {}
    for r, source in enumerate(sources):
        first = row_first(table, r)
        if first is None:
            if source is not None:
                covered[str(r)] = source
            continue
        if source_of(first.block()) != source:
            fmt = first.blockFormat()
            fmt.clearProperty(SOURCE) if source is None else fmt.setProperty(SOURCE, source)
            first.setBlockFormat(fmt)
    fmt = table.format()
    if covered != (fmt.property(COVERED_SOURCES) or {}):
        fmt.setProperty(COVERED_SOURCES, covered)
        table.setFormat(fmt)


_TAG = re.compile(r"<[^<>]*>")


def shield_tags(text):
    """La barra dentro de una etiqueta (un href) como &#124;, que el lector lee igual: si no, partía la celda."""
    return _TAG.sub(lambda m: m[0].replace("|", "&#124;"), text)


def cell_text(text):
    """Protege la barra literal para que al cargar no parta la celda: en el texto, « / »; en una etiqueta, &#124;."""
    out, at = [], 0
    for m in _TAG.finditer(text):
        out += [re.sub(r"\s*\|\s*", " / ", text[at:m.start()]), m[0].replace("|", "&#124;")]
        at = m.end()
    return "".join(out) + re.sub(r"\s*\|\s*", " / ", text[at:])


def follows_table(table):
    """¿La tabla va justo tras otra? Qt deja entre las dos un párrafo vacío que no se vuelca: sin la marca «nueva»
    en su primera fila, al recargar eran una sola tabla."""
    from .raw_table import is_raw_table
    block = table.document().findBlock(table.firstPosition() - 1)  # el párrafo que Qt deja delante
    while block.isValid() and table_of(block) is None and not block.text().strip():
        block = block.previous()
    other = table_of(block) if block.isValid() else None
    return other is not None and other != table and not is_raw_table(other)


def cell_bg(cell):
    """Color de fondo propio de la celda ('#rrggbb') o '' si usa el de la tabla."""
    return cell.format().property(CELL_BG) or ""


def set_cell_bg(cell, color):
    """Fija o borra el color de fondo propio de una celda de tabla nativa."""
    f = cell.format().toTableCellFormat()
    clean = (color or "").strip().lower()
    if clean and QColor(clean).isValid():
        f.setProperty(CELL_BG, QColor(clean).name())
    else:
        f.clearProperty(CELL_BG)
    cell.setFormat(f)


def table_cell_bgs(table):
    """[[color de cada celda]] de todas las filas de la tabla (nativa o HTML preservada)."""
    from .raw_table import is_raw_table, raw_table_info
    if is_raw_table(table):
        return raw_table_info(table)[-1]
    return [[cell_bg(cell) for cell in row_cells(table, r)] for r in range(table.rows())]


def cell_border(cell):
    """Bordes propios de una celda de tabla nativa ({lado: {style, width, color}} o {})."""
    return convert.parse_cell_border_token(cell.format().property(CELL_BORDER) or "")


def set_cell_border(cell, spec):
    """Fija o borra los bordes propios por lado de una celda de tabla nativa."""
    f = cell.format().toTableCellFormat()
    token = convert.encode_cell_border(spec)
    if token != "_":
        f.setProperty(CELL_BORDER, token)
    else:
        f.clearProperty(CELL_BORDER)
    cell.setFormat(f)


def table_cell_borders(table):
    """[[{lado: {style, width, color}} de cada celda]] de todas las filas (nativa o HTML preservada)."""
    from .raw_table import is_raw_table, raw_table_cell_borders
    if is_raw_table(table):
        return raw_table_cell_borders(table)
    return [[cell_border(cell) for cell in row_cells(table, r)] for r in range(table.rows())]


def row_line(table, r, *, head=None):
    """Línea de section_text de la fila r: su prefijo (cabecera, alineación de cada celda, celdas unidas, colores,
    bordes por celda y bordes de tabla) y sus celdas."""
    editor_head, borders = table_options(table)
    if head is None:
        head = editor_head
    cells, codes, vcodes, spans, heights, bgs, cborders = [], "", "", [], [], [], []
    for cell in row_cells(table, r):
        text = "<br/>".join(t for t in (" ".join(_plain_lines(b, bare=True)) for b in cell_blocks(cell)) if t)
        cells.append(cell_text(text))
        codes += cell_letter(cell)
        vcodes += cell_vletter(cell)
        spans.append(cell.columnSpan())
        heights.append(cell.rowSpan())
        bgs.append(cell_bg(cell))
        cborders.append(cell_border(cell))
    fresh = [convert.TABLE_NEW] if r == 0 and not head and follows_table(table) else []
    chosen = (fresh + borders + convert.align_options(codes) + convert.valign_options(vcodes)
              + convert.spans_options(spans) + convert.rowspans_options(heights)
              + convert.cell_bgs_options(bgs) + convert.cell_borders_options(cborders))
    return convert.align_prefix(convert.table_align(head and r == 0, chosen)) + " | ".join(cells)


def block_rows(block):
    """Tabla y filas volcadas por el párrafo, incluidas las tapadas que siguen a la suya."""
    from .raw_table import is_raw_table
    table = table_of(block)
    if is_raw_table(table):
        first = table.cellAt(0, 0).firstCursorPosition().block()
        return table, range(1) if block == first else range(0)
    cell = table.cellAt(block.position())
    r = cell.row()
    if block.position() != cell.firstPosition() or row_first(table, r).block() != block:
        return table, range(0)
    end = r + 1
    while end < table.rows() and row_first(table, end) is None:
        end += 1
    return table, range(r, end)


def row_lines(block):
    from .raw_table import is_raw_table, raw_table_line
    table, rows = block_rows(block)
    if is_raw_table(table):
        return [raw_table_line(table)] if rows else []
    return [row_line(table, r) for r in rows]


def row_start(block):
    """El párrafo que da la línea de block: el primero de la primera celda de su fila, o el mismo fuera de una tabla
    (la hoja web y el código cuentan líneas: en otra celda, el cursor iba a la línea de debajo)."""
    from .raw_table import is_raw_table
    table = table_of(block)
    if table is None:
        return block
    if is_raw_table(table):
        return table.cellAt(0, 0).firstCursorPosition().block()
    return row_first(table, table.cellAt(block.position()).row()).block()


def row_text(block):
    """(texto, [(párrafo, dónde empieza en el texto, en UTF-16)]) de la línea de block como la escribe la hoja web:
    fuera de una tabla, su texto; en una, el de la fila entera con « | » entre las celdas."""
    table = table_of(block)
    if table is None:
        return block.text(), [(block, 0)]
    text, segments, r = "", [], table.cellAt(block.position()).row()
    for n, cell in enumerate(row_cells(table, r)):
        if n:
            text += " | "
        for b in cell_blocks(cell):
            segments.append((b, len(text.encode("utf-16-le")) // 2))
            text += b.text()
    return text, segments


def row_offset(segments, block, offset):
    """Posición (UTF-16) en el texto de row_text de la posición offset (UTF-16) del párrafo block."""
    return next((start + offset for b, start in segments if b == block), offset)


def row_position(text, segments, at):
    """Posición en el documento del carácter at (de Python) del texto de row_text."""
    at16 = len(text[:at].encode("utf-16-le")) // 2
    block, start = next(((b, s) for b, s in reversed(segments) if s <= at16), segments[0])
    return block.position() + min(at16 - start, block.length() - 1)


def table_blocks(table):
    """Todos los párrafos de la tabla, en orden."""
    return [b for r in range(table.rows()) for cell in row_cells(table, r) for b in cell_blocks(cell)]


def table_margins(table):
    """Márgenes superior e inferior de la tabla en la hoja: Qt ignora el margen de un párrafo en recuadro pegado a
    una tabla, así que si delante o detrás hay un recuadro la propia tabla deja el hueco del borde y la separación."""
    doc = table.document()
    before = doc.findBlock(table.firstPosition() - 1) if table.firstPosition() > 0 else None
    after = doc.findBlock(table.lastPosition() + 1)
    top = FRAME_PAD + SPACE if before is not None and before.isValid() and before.blockFormat().property(FRAMED) else SPACE / 2
    bottom = FRAME_PAD + SPACE if after.isValid() and after.blockFormat().property(FRAMED) else SPACE
    return top, bottom


def sync_table_margins(table):
    """Actualiza solo los márgenes de table respecto a recuadros vecinos (vale para tablas nativas y RAW_TABLE)."""
    if table is None:
        return False
    top, bottom = table_margins(table)
    fmt = table.format()
    if fmt.topMargin() == top and fmt.bottomMargin() == bottom:
        return False
    fmt.setTopMargin(top)
    fmt.setBottomMargin(bottom)
    table.setFormat(fmt)
    return True


def style_table(table):
    """Aspecto de la tabla como en el EPUB (table.tabla de BASE_CSS): ancho, posición, colores, estilo de borde,
    cabecera, estilo (compacta, cebra, juego), colores por celda y solo los bordes activos."""
    head, borders = table_options(table)
    style = next((o for o in borders if o in convert.TABLE_STYLES), "")
    compact, zebra, game = style == "compacta", style == "cebra", style == "juego"
    tcolors = convert.table_colors(borders)
    bstyle_key = convert.table_border_style(borders)
    qt_bstyle = {
        "borde-doble": QTextFrameFormat.BorderStyle.BorderStyle_Double,
        "borde-punteado": QTextFrameFormat.BorderStyle.BorderStyle_Dotted,
        "borde-discontinuo": QTextFrameFormat.BorderStyle.BorderStyle_Dashed,
    }.get(bstyle_key, QTextFrameFormat.BorderStyle.BorderStyle_Solid)
    bwidth = 3 if bstyle_key == "borde-doble" else 1
    w_pct = convert.table_width(borders)
    pos = convert.table_pos(borders)
    rows, cols = table.rows(), table.columns()
    fmt = table.format()
    fmt.setBorder(0)
    fmt.setBorderCollapse(True)
    fmt.setCellSpacing(0)
    fmt.setCellPadding(TABLE_PAD / 4 if compact else TABLE_PAD / 2)
    fmt.setMargin(0)
    top_m, bottom_m = table_margins(table)
    fmt.setTopMargin(top_m)  # pegada al párrafo o recuadro de arriba parecía parte de él
    fmt.setBottomMargin(bottom_m)
    fmt.setWidth(QTextLength(QTextLength.Type.PercentageLength, w_pct))
    if w_pct < 100 and pos == "pos-centro":
        fmt.setAlignment(Qt.AlignmentFlag.AlignHCenter)
    elif w_pct < 100 and pos == "pos-derecha":
        fmt.setAlignment(Qt.AlignmentFlag.AlignRight)
    else:
        fmt.setAlignment(Qt.AlignmentFlag.AlignLeft)
    fmt.setColumnWidthConstraints([QTextLength(QTextLength.Type.PercentageLength, w) for w in column_widths(table)])
    table.setFormat(fmt)
    border_col = QColor(tcolors["borde"]) if "borde" in tcolors else (GAME_BORDER if game else BORDER)
    border_brush = QBrush(border_col)
    custom_bg = QColor(tcolors["fondo"]) if "fondo" in tcolors else None
    custom_fg = QColor(tcolors["texto"]) if "texto" in tcolors else None
    for r in range(rows):
        body_number = r if head else r + 1
        striped = zebra and body_number > 0 and body_number % 2 == 0
        for c in range(cols):
            cell = table.cellAt(r, c)
            if cell.row() != r or cell.column() != c:  # celda unida (pegada de fuera): la cuenta su primera
                continue
            own_borders = cell_border(cell)
            cf = cell.format().toTableCellFormat()
            first_r, last_r = r == 0, r + cell.rowSpan() == rows
            first_c, last_c = c == 0, c + cell.columnSpan() == cols
            for css_side, qt_side in _SIDE_PAIRS:
                bw, bs, bc = convert.effective_cell_border(
                    borders, css_side, first_r, last_r, first_c, last_c, own_borders.get(css_side), tcolors, style
                )
                off = bw <= 0 or bs == "none"
                getattr(cf, f"set{qt_side}Border")(0 if off else bw)
                getattr(cf, f"set{qt_side}BorderStyle")(_QT_BSTYLE["none"] if off else _QT_BSTYLE.get(bs, qt_bstyle))
                getattr(cf, f"set{qt_side}BorderBrush")(QBrush(QColor(bc)) if bc else border_brush)
            own_bg = cell_bg(cell)
            if custom_fg is not None:
                cf.setForeground(QBrush(custom_fg))
            elif game:
                cf.setForeground(QBrush(GAME_INK))
            else:
                cf.clearForeground()
            if own_bg and QColor(own_bg).isValid():
                cf.setBackground(QBrush(QColor(own_bg)))
            elif custom_bg is not None:
                cf.setBackground(QBrush(custom_bg))
            elif game:
                cf.setBackground(QBrush(GAME_HEAD if head and r == 0 else GAME_BG))
            elif head and r == 0:
                cf.setBackground(QBrush(HEAD_TINT))
            elif striped:
                cf.setBackground(QBrush(ZEBRA_TINT))
            else:
                cf.setBackground(QBrush())
            if compact:
                cf.setProperty(QTextFormat.Property.FontSizeAdjustment, -1)
            else:
                cf.clearProperty(QTextFormat.Property.FontSizeAdjustment)
            cell.setFormat(cf)


def _table_format(head, borders):
    fmt = QTextTableFormat()
    fmt.setProperty(TABLE_ROW, convert.table_align(head, borders))
    return fmt


def _fill_cell(cell, text, code, color, vcode="a"):
    """Escribe text (HTML de la celda) en una celda vacía, con su alineación."""
    set_valign(cell, vcode)
    cursor = cell.firstCursorPosition()
    f = QTextBlockFormat(cursor.blockFormat())
    f.setAlignment(ALIGN_FLAGS.get(code, Qt.AlignmentFlag.AlignLeft))
    cursor.setBlockFormat(f)
    _insert_marked(cursor, text, color)


def set_valign(cell, vcode):
    """Alineación vertical de la celda (letra de convert.CELL_VALIGNS)."""
    f = cell.format()
    if f.verticalAlignment() != VALIGN_FLAGS[vcode]:
        f.setVerticalAlignment(VALIGN_FLAGS[vcode])
        cell.setFormat(f)


def parse_rows(lines):
    """Formato y celdas de cada línea, con sus posiciones en la tabla."""
    out = []
    for line in lines:
        prefix, body = convert.split_prefix(line)
        head, options = convert.table_options(convert.prefix_align(prefix) or "table")
        out.append((head, options, convert.table_row(body, options)))
    cols, grid, _ = convert.table_grid([row for _, _, row in out])
    return out, cols, grid


def _fill_row(table, r, row, placed, color):
    """Une las celdas de la fila r según row (de parse_rows) y escribe cada una; las que faltan, vacías."""
    _, options, (cells, _, _) = row
    codes, vcodes = convert.cell_aligns(options, len(cells)), convert.cell_valigns(options, len(cells))
    bgs = convert.cell_bgs(options, len(cells))
    cborders = convert.cell_borders(options, len(cells))
    for n, c, span, height in placed:
        if span > 1 or height > 1:
            table.mergeCells(r, c, height, span)
        text, code, vcode, bg, cb = (
            (cells[n], codes[n], vcodes[n], bgs[n], cborders[n]) if n is not None else ("", "i", "a", "", {})
        )
        cell = table.cellAt(r, c)
        set_cell_bg(cell, bg)
        set_cell_border(cell, cb)
        _fill_cell(cell, text, code, color, vcode)


def build_table(cursor, rows, color="#888888", remember=False):
    """Tabla de Qt en el cursor con las filas ([(bloque, línea de tabla)]); la cabecera y los bordes, los de la
    primera. remember: carga del editor, cada fila recuerda su línea en su primer párrafo (block_lines). Devuelve la
    tabla; el cursor queda en el párrafo de detrás."""
    parsed, cols, grid = parse_rows([line for _, line in rows])
    head, borders = parsed[0][0], parsed[0][1]
    table = cursor.insertTable(len(rows), cols, _table_format(head, convert.table_kept(borders)))
    for r, ((_, line), row, placed) in enumerate(zip(rows, parsed, grid)):
        _fill_row(table, r, row, placed, color)
        if remember and (first := row_first(table, r)) is not None:
            f = first.blockFormat()
            f.setProperty(ORIGINAL, line)
            f.setProperty(CANON, canonical_row(line))
            first.setBlockFormat(f)
    set_row_sources(table, [source for source, _ in rows])
    style_table(table)
    cursor.setPosition(table.lastPosition() + 1)
    return table


def canonical_row(line):
    """Lo que row_line daría de la línea recién cargada (como document._canonical)."""
    from .document import _serialize, parse_inline
    prefix, body = convert.split_prefix(line)
    cells = [_serialize(parse_inline(cell)).strip() for cell in convert.table_cells(body)]
    head, options = convert.table_options(convert.prefix_align(prefix) or "table")
    heights = convert.cell_rowspans(options, len(cells))
    options = [o for o in options if not convert.CELL_ROWSPANS.fullmatch(o)] + convert.rowspans_options(heights)
    return convert.align_prefix(convert.table_align(head, options)) + " | ".join(cells)


def _plain_block(cursor, block):
    """Pone en el cursor un párrafo vacío normal delante de block (que conserva su formato) y lo devuelve."""
    saved = block.blockFormat()
    cursor.setPosition(block.position())
    cursor.insertBlock()
    QTextCursor(cursor.block()).setBlockFormat(saved)  # el de block, ahora el de detrás
    fresh = QTextBlockFormat()
    fresh.setBottomMargin(SPACE)
    cursor.setPosition(cursor.block().previous().position())
    cursor.setBlockFormat(fresh)
    return cursor


def _insert_aligned_row(table, at, ref):
    """Copia la alineación solo a las celdas nuevas; un alto puede atravesar la fila insertada."""
    sources = row_sources(table)
    sources.insert(at, sources[ref])
    above = [table.cellAt(ref, c) for c in range(table.columns())]
    codes = [(cell_letter(cell), cell_vletter(cell)) for cell in above]
    table.insertRows(at, 1)
    for cell in row_cells(table, at):
        code, vcode = codes[cell.column()]
        set_valign(cell, vcode)
        f = QTextBlockFormat()
        f.setAlignment(ALIGN_FLAGS[code])
        cell.firstCursorPosition().setBlockFormat(f)
    set_row_sources(table, sources)


def _merge_row(table, r, start, width):
    """Conserva la unión de Qt dentro de una sola fila, sin párrafos vacíos de las celdas vacías."""
    for cell in row_cells(table, r):
        if start < cell.column() < start + width and not any(b.text().strip() for b in cell_blocks(cell)):
            clear = cell.firstCursorPosition()
            clear.setPosition(cell.lastPosition(), QTextCursor.MoveMode.KeepAnchor)
            clear.removeSelectedText()
    table.mergeCells(r, start, 1, width)
    merged = table.cellAt(r, start)
    for block in reversed(cell_blocks(merged)[1:]):
        if not block.text():
            gone = QTextCursor(block)
            gone.movePosition(QTextCursor.MoveOperation.PreviousCharacter, QTextCursor.MoveMode.KeepAnchor)
            gone.removeSelectedText()
    blocks = cell_blocks(merged)
    if len(blocks) > 1 and not blocks[0].text():
        QTextCursor(blocks[0]).deleteChar()


def _merge_rows(table, top, left, height, width):
    """Qt junta varios textos en una sola línea; guarda los fragmentos para conservar sus párrafos y formato."""
    first_format = table.cellAt(top, left).firstCursorPosition().blockFormat()
    paragraph = QTextBlockFormat(first_format)
    for key in (SOURCE, ORIGINAL, CANON):
        paragraph.clearProperty(key)
    fragments = []
    for r in range(top, top + height):
        for cell in row_cells(table, r):
            if left <= cell.column() < left + width:
                for block in cell_blocks(cell):
                    if block.text():
                        part = QTextCursor(block)
                        part.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                        fragments.append(QTextDocumentFragment(part))
    table.mergeCells(top, left, height, width)
    merged = table.cellAt(top, left)
    write = merged.firstCursorPosition()
    write.setPosition(merged.lastPosition(), QTextCursor.MoveMode.KeepAnchor)
    write.removeSelectedText()
    write.setBlockFormat(first_format)
    for i, fragment in enumerate(fragments):
        if i:
            write.insertBlock(paragraph)
        write.insertFragment(fragment)
