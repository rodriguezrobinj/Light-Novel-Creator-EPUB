"""Tablas de la hoja: las filas del libro («<tabla …>A | B») son una tabla de Qt de verdad, así el texto largo baja
de línea dentro de su celda. El primer párrafo de la primera celda propia de cada fila (no la de una celda alta de
arriba) da la línea entera de la fila y las demás celdas no dan ninguna: para el resto del editor, una línea sigue
siendo un párrafo. Una fila tapada entera por celdas altas no tiene párrafo: su línea sale con la de la fila de
encima. La cabecera y los bordes son de la tabla (su formato, TABLE_ROW); la alineación y las celdas unidas (a lo
ancho y a lo alto), de cada fila."""

import re

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import (QBrush, QColor, QPalette, QPen, QTextBlockFormat, QTextCharFormat, QTextCursor,
                           QTextDocumentFragment, QTextFormat, QTextFrameFormat, QTextLength, QTextTableFormat)
from PySide6.QtWidgets import QApplication

from lnc.motor import convert

from .document import _insert_marked, _plain_lines, source_of
from .formats import CANON, ORIGINAL, SOURCE, SPACE, TABLE_PAD, TABLE_ROW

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
EDGE_GRIP = 4  # píxeles a cada lado del borde entre dos columnas que lo cogen para ensanchar
MIN_COLUMN_PX = 24  # una columna no se estrecha más que esto al arrastrar
COVERED_SOURCES = QTextFormat.Property.UserProperty.value + 21  # filas sin párrafo propio


def table_of(block):
    """La tabla de Qt del párrafo, o None si no está en una."""
    return QTextCursor(block).currentTable() if block.isValid() else None


def table_options(table):
    """(cabecera, [bordes quitados de convert.TABLE_BORDERS, «anchos-…» y estilo]) de la tabla."""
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
    """% de cada columna: los de sus «anchos-…» o, sin ellos, iguales."""
    cols = table.columns()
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


def cell_text(text):
    """Protege la barra literal para que al cargar no parta la celda."""
    return re.sub(r"\s*\|\s*", " / ", text)


def row_line(table, r, *, head=None):
    """Línea de section_text de la fila r: su prefijo (cabecera, alineación de cada celda, celdas unidas y bordes) y
    sus celdas."""
    editor_head, borders = table_options(table)
    if head is None:
        head = editor_head
    cells, codes, vcodes, spans, heights = [], "", "", [], []
    for cell in row_cells(table, r):
        text = "<br/>".join(t for t in (" ".join(_plain_lines(b, bare=True)) for b in cell_blocks(cell)) if t)
        cells.append(cell_text(text))
        codes += cell_letter(cell)
        vcodes += cell_vletter(cell)
        spans.append(cell.columnSpan())
        heights.append(cell.rowSpan())
    chosen = (borders + convert.align_options(codes) + convert.valign_options(vcodes)
              + convert.spans_options(spans) + convert.rowspans_options(heights))
    return convert.align_prefix(convert.table_align(head and r == 0, chosen)) + " | ".join(cells)


def block_rows(block):
    """Tabla y filas volcadas por el párrafo, incluidas las tapadas que siguen a la suya."""
    table = table_of(block)
    cell = table.cellAt(block.position())
    r = cell.row()
    if block.position() != cell.firstPosition() or row_first(table, r).block() != block:
        return table, range(0)
    end = r + 1
    while end < table.rows() and row_first(table, end) is None:
        end += 1
    return table, range(r, end)


def row_lines(block):
    table, rows = block_rows(block)
    return [row_line(table, r) for r in rows]


def row_start(block):
    """El párrafo que da la línea de block: el primero de la primera celda de su fila, o el mismo fuera de una tabla
    (la hoja web y el código cuentan líneas: en otra celda, el cursor iba a la línea de debajo)."""
    table = table_of(block)
    if table is None:
        return block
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


def style_table(table):
    """Aspecto de la tabla como en el EPUB (table.tabla de BASE_CSS): a lo ancho, columnas iguales, el gris de la
    cabecera, el estilo (compacta, cebra, juego) y solo los bordes que no quitó (sus opciones). El borde va en cada
    celda: con el de la tabla, Qt no deja quitar uno."""
    head, borders = table_options(table)
    style = next((o for o in borders if o in convert.TABLE_STYLES), "")
    compact, zebra, game = style == "compacta", style == "cebra", style == "juego"
    rows, cols = table.rows(), table.columns()
    fmt = table.format()
    fmt.setBorder(0)
    fmt.setBorderCollapse(True)
    fmt.setCellSpacing(0)
    fmt.setCellPadding(TABLE_PAD / 4 if compact else TABLE_PAD / 2)
    fmt.setMargin(0)
    fmt.setTopMargin(SPACE / 2)  # pegada al párrafo de arriba parecía parte de él
    fmt.setBottomMargin(SPACE)
    fmt.setWidth(QTextLength(QTextLength.Type.PercentageLength, 100))
    fmt.setColumnWidthConstraints([QTextLength(QTextLength.Type.PercentageLength, w) for w in column_widths(table)])
    table.setFormat(fmt)
    border_brush = QBrush(GAME_BORDER if game else BORDER)
    for r in range(rows):
        body_number = r if head else r + 1
        striped = zebra and body_number > 0 and body_number % 2 == 0
        for c in range(cols):
            cell = table.cellAt(r, c)
            if cell.row() != r or cell.column() != c:  # celda unida (pegada de fuera): la cuenta su primera
                continue
            gone = {"Top": ("sin-arriba" if r == 0 else "sin-horizontales") in borders,
                    "Bottom": ("sin-abajo" if r + cell.rowSpan() == rows else "sin-horizontales") in borders,
                    "Left": ("sin-izquierda" if c == 0 else "sin-verticales") in borders,
                    "Right": ("sin-derecha" if c + cell.columnSpan() == cols else "sin-verticales") in borders}
            cf = cell.format().toTableCellFormat()
            for side in _SIDES:
                getattr(cf, f"set{side}Border")(0 if gone[side] else 1)
                getattr(cf, f"set{side}BorderStyle")(QTextFrameFormat.BorderStyle.BorderStyle_None if gone[side]
                                                     else QTextFrameFormat.BorderStyle.BorderStyle_Solid)
                getattr(cf, f"set{side}BorderBrush")(border_brush)
            if game:
                cf.setBackground(QBrush(GAME_HEAD if head and r == 0 else GAME_BG))
                cf.setForeground(QBrush(GAME_INK))
            else:
                cf.clearForeground()
                if head and r == 0:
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
    for n, c, span, height in placed:
        if span > 1 or height > 1:
            table.mergeCells(r, c, height, span)
        text, code, vcode = (cells[n], codes[n], vcodes[n]) if n is not None else ("", "i", "a")
        _fill_cell(table.cellAt(r, c), text, code, color, vcode)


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


class TableMixin:
    """Tablas de la hoja: leerlas, ponerlas, quitarlas, alinear sus celdas y moverse por ellas."""

    def table_at(self, block=None):
        """Si block (o el cursor) está en una tabla, (primer párrafo, último párrafo, [[celdas]], cabecera, [bordes
        quitados], [letras de alineación de cada fila], [letras verticales de cada fila], [[columnas de cada celda]]);
        si no, None. Cada fila trae una celda por celda de verdad: la unida ocupa sus columnas."""
        here = block if block is not None else self.textCursor().block()
        table = table_of(here)
        if table is None:
            return None
        rows, aligns, valigns, spans, heights = [], [], [], [], []
        for r in range(table.rows()):
            _, body = convert.split_prefix(row_line(table, r))
            cells = row_cells(table, r)
            rows.append([cell.strip() for cell in convert.TABLE_CELL.split(body)] if cells else [])
            aligns.append("".join(map(cell_letter, cells)))
            valigns.append("".join(map(cell_vletter, cells)))
            spans.append([cell.columnSpan() for cell in cells])
            heights.append([cell.rowSpan() for cell in cells])
        head, borders = table_options(table)
        blocks = table_blocks(table)
        return blocks[0], blocks[-1], rows, head, borders, aligns, valigns, spans, heights

    def set_table(self, rows_data, head=True, replace=None, options=(), aligns=None, valigns=None, spans=None,
                  heights=None):
        """Pone una tabla ([[celda, …], …]) tras el párrafo del cursor o, con replace=(primer párrafo, último) de
        una, en su lugar; rows_data vacío la quita. options: bordes quitados (convert.TABLE_BORDERS), anchos y, si
        viene, la alineación de toda la tabla; aligns, valigns: las letras de cada fila; spans: las columnas de cada
        celda de cada fila y heights sus filas. Un deshacer."""
        if not rows_data:
            if replace:
                self.delete_table(replace)
            return
        borders = convert.table_kept(options)
        lines = []
        for idx, row in enumerate(rows_data):
            codes = aligns[idx] if aligns else convert.cell_aligns(options, len(row))
            chosen = (borders + convert.align_options(codes)
                      + convert.valign_options(valigns[idx] if valigns else "")
                      + convert.spans_options(spans[idx] if spans else [])
                      + convert.rowspans_options(heights[idx] if heights else []))
            cells = [cell_text(str(c).replace("\n", " ").strip()) for c in row]
            lines.append(convert.align_prefix(convert.table_align(head and idx == 0, chosen)) + " | ".join(cells))
        cursor = self.textCursor()
        cursor.beginEditBlock()
        old = table_of(replace[0]) if replace else None
        if old is not None:
            # en su sitio: se vacía y se rellena (quitarla y ponerla movía los párrafos de alrededor)
            parsed, cols, grid = parse_rows(lines)
            sources = (row_sources(old) + [None] * len(lines))[:len(lines)]
            for r in range(old.rows()):  # las unidas, sueltas: se vuelven a unir como digan las filas
                for cell in row_cells(old, r):
                    if cell.columnSpan() > 1 or cell.rowSpan() > 1:
                        old.splitCell(r, cell.column(), 1, 1)
            if old.rows() > len(lines):
                old.removeRows(len(lines), old.rows() - len(lines))
            elif old.rows() < len(lines):
                old.appendRows(len(lines) - old.rows())
            if old.columns() > cols:
                old.removeColumns(cols, old.columns() - cols)
            elif old.columns() < cols:
                old.appendColumns(cols - old.columns())
            old.setFormat(self._options_format(old, head, borders))
            for r in range(len(lines)):
                for c in range(cols):
                    cell = old.cellAt(r, c)
                    clear = cell.firstCursorPosition()
                    clear.setPosition(cell.lastPosition(), QTextCursor.MoveMode.KeepAnchor)
                    clear.removeSelectedText()
            for r, (row, placed) in enumerate(zip(parsed, grid)):
                _fill_row(old, r, row, placed, self.color)
            set_row_sources(old, sources)
            style_table(old)
            cursor.setPosition(old.cellAt(0, 0).firstPosition())
        else:
            self._insert_table(cursor, lines)
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        if old is not None:
            self._table_touched(old)

    @staticmethod
    def _options_format(table, head, borders):
        fmt = table.format()
        fmt.setProperty(TABLE_ROW, convert.table_align(head, borders))
        return fmt

    def _insert_table(self, cursor, lines):
        """Tabla nueva tras el párrafo del cursor (o tras la tabla del cursor), sin párrafos vacíos de más."""
        block = cursor.block()
        inside = table_of(block)
        if inside is not None:  # en una tabla: detrás de ella
            block = QTextCursor(self.document())
            block.setPosition(inside.lastPosition() + 1)
            block = block.block()
            following = block
        else:
            following = block.next()
        source = source_of(block)
        rows = [(source, line) for line in lines]
        if inside is None and following.isValid() and table_of(following) is None:
            # al principio del párrafo de detrás: Qt deja delante un párrafo vacío con su formato; el de detrás
            # recupera el suyo y el vacío se une al de arriba
            saved = following.blockFormat()
            cursor.setPosition(following.position())
            table = build_table(cursor, rows, self.color)
            QTextCursor(cursor.block()).setBlockFormat(saved)
            join = QTextCursor(block)
            join.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            join.deleteChar()
        elif inside is not None:
            cursor = _plain_block(cursor, following) if following.isValid() else cursor
            table = build_table(cursor, rows, self.color)
        else:
            cursor.setPosition(block.position() + block.length() - 1)
            table = build_table(cursor, rows, self.color)
        cursor.setPosition(table.cellAt(0, 0).firstPosition())
        return table

    def delete_table(self, replace=None):
        """Quita la tabla del cursor (o la de replace=(primer párrafo, último)) entera. Un deshacer."""
        table = table_of(replace[0] if replace else self.textCursor().block())
        if table is None:
            return
        cursor = QTextCursor(self.document())
        cursor.setPosition(table.firstPosition() - 1)
        before = cursor.block()  # Qt siempre deja un párrafo delante de una tabla
        cursor.setPosition(table.lastPosition() + 1)
        after = cursor.block()
        kept = (before.blockFormat(), after.blockFormat(), bool(after.text()))
        join = before.position() + before.length() - 1
        cursor.beginEditBlock()
        cursor.setPosition(table.firstPosition() - 1)
        cursor.setPosition(table.lastPosition() + 1, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        if kept[2]:  # Qt une el párrafo de delante con el de detrás: se vuelven a separar, cada uno con su formato
            cursor.setPosition(join)
            cursor.insertBlock()
            cursor.setBlockFormat(kept[1])
            QTextCursor(cursor.block().previous()).setBlockFormat(kept[0])
        cursor.endEditBlock()
        self.setTextCursor(cursor)

    def insert_table(self, columns, rows, head=True):
        """Tabla tras el párrafo del cursor para escribir encima; con head, la primera fila es la cabecera."""
        data = ([[f"Columna {n + 1}" for n in range(columns)]] if head else []) + [
            [f"Celda {n + 1}" for n in range(columns)] for _ in range(rows)]
        self.set_table(data, head=head)

    def cell_align(self):
        """Letra de alineación (convert.CELL_ALIGNS) de la celda del cursor; None fuera de una tabla."""
        table = table_of(self.textCursor().block())
        if table is None:
            return None
        return cell_letter(table.cellAt(self.textCursor()))

    def _chosen_cells(self):
        """Las celdas de la selección (o la del cursor), cada una una vez."""
        cursor, doc = self.textCursor(), self.document()
        block, last = doc.findBlock(cursor.selectionStart()), doc.findBlock(cursor.selectionEnd())
        cells = []
        while block.isValid():
            table = table_of(block)
            if table is not None:
                cell = table.cellAt(block.position())
                if not any(cell == other for other in cells):
                    cells.append(cell)
            if block == last:
                break
            block = block.next()
        return cells

    def center_cells(self):
        """«Centrado en medio»: las celdas elegidas centradas a lo ancho y a lo alto. Un deshacer."""
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        done = self.align_cells("c") and self.valign_cells("m")
        edit.endEditBlock()
        return done

    def valign_cells(self, code):
        """Alineación vertical code (convert.CELL_VALIGNS) en las celdas de la selección (o la del cursor). Un
        deshacer. True si había alguna."""
        cells = self._chosen_cells()
        if not cells:
            return False
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        for cell in cells:
            set_valign(cell, code)
        edit.endEditBlock()
        self._table_touched(table_of(cells[0].firstCursorPosition().block()))
        return True

    def _table_touched(self, table):
        """Tras cambiar el formato de sus celdas (que no avisa como un texto): sus filas se vuelven a comparar y
        se repinta su aspecto visual (cabecera, compacta, juego)."""
        self.forget(self.document(), table.firstPosition(), table.lastPosition() - table.firstPosition())
        if self.look is not None and self.look.document() is self.document():
            for block in table_blocks(table):
                self.look.rehighlightBlock(block)
        self.viewport().update()

    def insert_row(self, above=False):
        """Inserta una fila vacía encima (above=True) o debajo de la del cursor, copiando la alineación de la vecina.
        Un deshacer. True si actuó."""
        cursor = self.textCursor()
        table = table_of(cursor.block())
        if table is None:
            return False
        cell = table.cellAt(cursor)
        row, col = cell.row(), cell.column()
        at = row if above else row + 1
        cursor.beginEditBlock()
        _insert_aligned_row(table, at, row)
        style_table(table)
        target = table.cellAt(at, col)
        first = row_first(table, at)
        cursor.setPosition(first.position() if target.row() != at and first is not None else target.firstPosition())
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self._table_touched(table)
        return True

    def delete_row(self):
        """Elimina la fila del cursor; si es la última, quita la tabla entera. Un deshacer. True si actuó."""
        cursor = self.textCursor()
        table = table_of(cursor.block())
        if table is None:
            return False
        if table.rows() <= 1:
            self.delete_table()
            return True
        cell = table.cellAt(cursor)
        row, col = cell.row(), cell.column()
        sources = row_sources(table)
        del sources[row]
        cursor.beginEditBlock()
        table.removeRows(row, 1)
        set_row_sources(table, sources)
        style_table(table)
        cursor.setPosition(table.cellAt(min(row, table.rows() - 1), min(col, table.columns() - 1)).firstPosition())
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self._table_touched(table)
        return True

    def insert_column(self, left=False):
        """Inserta una columna vacía a la izquierda (left=True) o a la derecha de la del cursor, copiando la
        alineación de su vecina y partiendo su ancho si la tabla lleva «anchos-…». Un deshacer."""
        cursor = self.textCursor()
        table = table_of(cursor.block())
        if table is None:
            return False
        cell = table.cellAt(cursor)
        row, old_cols = cell.row(), table.columns()
        at = cell.column() if left else cell.column() + cell.columnSpan()
        neighbour = cell.column() if left else at - 1
        codes = [cell_letter(table.cellAt(r, neighbour)) for r in range(table.rows())]
        vcodes = [cell_vletter(table.cellAt(r, neighbour)) for r in range(table.rows())]
        sources = row_sources(table)
        head, options = table_options(table)
        widths = convert.col_widths(options, old_cols)
        if widths:
            half = widths[neighbour] / 2
            pair = [half, widths[neighbour] - half] if left else [widths[neighbour] - half, half]
            options = _with_widths(options, widths[:neighbour] + pair + widths[neighbour + 1:])
        cursor.beginEditBlock()
        table.insertColumns(at, 1)
        if widths:
            table.setFormat(self._options_format(table, head, options))
        for r, (code, vcode) in enumerate(zip(codes, vcodes)):
            new_cell = table.cellAt(r, at)
            if new_cell.column() != at or new_cell.row() != r:  # una celda unida ya ocupaba la posición
                continue
            set_valign(new_cell, vcode)
            first = new_cell.firstCursorPosition()
            f = QTextBlockFormat()
            f.setAlignment(ALIGN_FLAGS[code])
            first.setBlockFormat(f)
        set_row_sources(table, sources)
        style_table(table)
        cursor.setPosition(table.cellAt(row, at).firstPosition())
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self._table_touched(table)
        return True

    def delete_column(self):
        """Elimina la columna del cursor; si es la última, quita la tabla entera. Si hay «anchos-…», reparte su %
        proporcionalmente entre las demás. Un deshacer. True si actuó."""
        cursor = self.textCursor()
        table = table_of(cursor.block())
        if table is None:
            return False
        if table.columns() <= 1:
            self.delete_table()
            return True
        cell = table.cellAt(cursor)
        row, col, old_cols = cell.row(), cell.column(), table.columns()
        sources = row_sources(table)
        head, options = table_options(table)
        widths = convert.col_widths(options, old_cols)
        if widths:
            rest = widths[:col] + widths[col + 1:]
            total = sum(rest)
            options = _with_widths(options, [w * 100 / total for w in rest] if total else [100 / len(rest)] * len(rest))
        cursor.beginEditBlock()
        table.removeColumns(col, 1)
        if widths:
            table.setFormat(self._options_format(table, head, options))
        set_row_sources(table, sources)
        style_table(table)
        cursor.setPosition(table.cellAt(row, min(col, table.columns() - 1)).firstPosition())
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self._table_touched(table)
        return True

    def toggle_head(self):
        """Activa o desactiva la primera fila como cabecera de la tabla del cursor. Un deshacer."""
        table = table_of(self.textCursor().block())
        if table is None:
            return False
        head, options = table_options(table)
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        table.setFormat(self._options_format(table, not head, options))
        style_table(table)
        edit.endEditBlock()
        self._table_touched(table)
        return True

    def quick_borders(self, name):
        """Aplica un juego rápido de bordes (convert.BORDER_PRESETS) a la tabla del cursor. Un deshacer."""
        if name not in convert.BORDER_PRESETS:
            return False
        table = table_of(self.textCursor().block())
        if table is None:
            return False
        head, options = table_options(table)
        kept = [o for o in options if o not in convert.TABLE_BORDERS]
        new_options = kept + list(convert.BORDER_PRESETS[name])
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        table.setFormat(self._options_format(table, head, new_options))
        style_table(table)
        edit.endEditBlock()
        self._table_touched(table)
        return True

    def set_table_style(self, style=""):
        """Cambia el estilo visual de la tabla del cursor (clave de convert.TABLE_STYLES, o "" para normal).
        Un deshacer."""
        style = style or ""
        if style and style not in convert.TABLE_STYLES:
            return False
        table = table_of(self.textCursor().block())
        if table is None:
            return False
        head, options = table_options(table)
        kept = [o for o in options if o not in convert.TABLE_STYLES]
        new_options = kept + ([style] if style else [])
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        table.setFormat(self._options_format(table, head, new_options))
        style_table(table)
        edit.endEditBlock()
        self._table_touched(table)
        return True

    def merge_span(self):
        """(tabla, fila primera, filas, columna primera, columnas) si se eligieron dos o más celdas."""
        cursor = self.textCursor()
        table = table_of(cursor.block())
        if table is None or not cursor.hasSelection():
            return None
        r, rows, c, cols = cursor.selectedTableCells()
        if r < 0:  # la selección en el texto, de una celda a otra de la misma tabla
            first, last = table.cellAt(cursor.selectionStart()), table.cellAt(cursor.selectionEnd())
            if not (first.isValid() and last.isValid()):
                return None
            r = min(first.row(), last.row())
            rows = max(first.row() + first.rowSpan(), last.row() + last.rowSpan()) - r
            c = min(first.column(), last.column())
            cols = max(first.column() + first.columnSpan(), last.column() + last.columnSpan()) - c
        cells = [(rr, cell.column(), cell.rowSpan(), cell.columnSpan())
                 for rr in range(table.rows()) for cell in row_cells(table, rr)]
        bounds = convert.table_rectangle(r, c, rows, cols, cells)
        if bounds is not None:
            r, c, rows, cols = bounds
            return table, r, rows, c, cols

    def merge_cells(self):
        """Une el rectángulo elegido; si abarca varias filas, cada texto conserva sus párrafos. Un deshacer."""
        span = self.merge_span()
        if span is None:
            return False
        table, r0, rows, c0, cols = span
        cursor = self.textCursor()
        sources = row_sources(table)
        cursor.beginEditBlock()
        if rows == 1:
            _merge_row(table, r0, c0, cols)
        else:
            _merge_rows(table, r0, c0, rows, cols)
        set_row_sources(table, sources)
        style_table(table)
        cursor.setPosition(table.cellAt(r0, c0).firstPosition())
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self._table_touched(table)
        return True

    def split_cell(self):
        """Separa la celda en filas y columnas; su texto queda en la primera. Un deshacer."""
        cursor = self.textCursor()
        table = table_of(cursor.block())
        cell = table.cellAt(cursor) if table is not None else None
        if cell is None or (cell.columnSpan() == 1 and cell.rowSpan() == 1):
            return False
        sources = row_sources(table)
        cursor.beginEditBlock()
        table.splitCell(cell.row(), cell.column(), 1, 1)
        set_row_sources(table, sources)
        style_table(table)
        cursor.endEditBlock()
        self._table_touched(table)
        return True

    def align_cells(self, code):
        """Alinea con code (convert.CELL_ALIGNS) las celdas de la selección (o la del cursor): solo esas, sin tocar
        las demás, los bordes ni la tabla. Un deshacer. True si había alguna."""
        cells, doc = self._chosen_cells(), self.document()
        if not cells:
            return False
        edit = QTextCursor(doc)
        edit.beginEditBlock()
        for cell in cells:
            for b in cell_blocks(cell):
                f = b.blockFormat()
                if f.alignment() != ALIGN_FLAGS[code]:
                    f.setAlignment(ALIGN_FLAGS[code])
                    edit.setPosition(b.position())
                    edit.setBlockFormat(f)
        edit.endEditBlock()
        return True

    def new_table_row(self, after_last=False):
        """Intro en una tabla: una fila nueva debajo, con las celdas vacías y la alineación de cada una, y el cursor
        en la primera. En la última fila vacía, como en una lista de Word: la quita y deja un párrafo normal debajo
        de la tabla. Un deshacer."""
        cursor = self.textCursor()
        table = table_of(cursor.block())
        row = table.cellAt(cursor).row()
        empty = not any(b.text().strip() for cell in row_cells(table, row) for b in cell_blocks(cell))
        cursor.beginEditBlock()
        if empty and row == table.rows() - 1 and row > 0:
            after = QTextCursor(self.document())
            after.setPosition(table.lastPosition() + 1)
            following = after.block()
            sources = row_sources(table)
            table.removeRows(row, 1)
            set_row_sources(table, sources[:-1])
            style_table(table)
            if following.text() or following.next().isValid():  # un párrafo con texto (o no el último): uno nuevo
                cursor = _plain_block(cursor, following)
            else:
                cursor.setPosition(following.position())
        else:
            at = table.rows() if after_last else row + 1
            _insert_aligned_row(table, at, at - 1)
            style_table(table)
            first = row_first(table, at)
            if first is not None:
                cursor.setPosition(first.position())
        cursor.endEditBlock()
        self.setTextCursor(cursor)

    # Anchos de columna arrastrando el borde entre dos, como en Word: la raya guía sigue al ratón y al soltar se
    # guardan los % («anchos-…») en la tabla, un deshacer
    def column_edge(self, pos):
        """(tabla, columna c, x del borde en el documento) si pos (del visor) cae en el borde entre c y c+1."""
        cursor = self.cursorForPosition(pos)
        table = table_of(cursor.block())
        if table is None:
            return None
        x = pos.x() + self.horizontalScrollBar().value()
        y = pos.y() + self.verticalScrollBar().value()
        frame = self.document().documentLayout().frameBoundingRect(table)
        if not frame.top() <= y <= frame.bottom():
            return None
        row = table.cellAt(cursor).row()
        for c in range(table.columns() - 1):
            here = table.cellAt(row, c)
            if here.column() + here.columnSpan() != c + 1:  # dentro de una celda unida no hay borde
                continue
            edge = (cell_box(here).right() + cell_box(table.cellAt(row, c + 1)).left()) / 2
            if abs(x - edge) <= EDGE_GRIP:
                return table, c, edge
        return None

    def drag_column(self, x):
        """Mientras se arrastra: la raya guía en x (documento), sin pasar de las columnas de al lado."""
        table, c, _ = self.column_drag
        left, right = self._column_span(table, c)
        self.column_drag = (table, c, min(max(x, left + MIN_COLUMN_PX), right - MIN_COLUMN_PX))
        self.viewport().update()

    @staticmethod
    def _column_span(table, c):
        """x (documento) del principio de la columna c y del final de la c+1, en la primera fila que tenga ese
        borde (en otra, una celda unida los tapa)."""
        for r in range(table.rows()):
            left, right = table.cellAt(r, c), table.cellAt(r, c + 1)
            if left.column() == c and right.column() + right.columnSpan() == c + 2:
                return cell_box(left).left(), cell_box(right).right()
        frame = table.document().documentLayout().frameBoundingRect(table)  # ninguna: por los % de las columnas
        widths = column_widths(table)
        return (frame.left() + frame.width() * sum(widths[:c]) / 100,
                frame.left() + frame.width() * sum(widths[:c + 2]) / 100)

    def drop_column(self):
        """Al soltar: las columnas c y c+1 se reparten su ancho según dónde quedó el borde. Un deshacer."""
        table, c, x = self.column_drag
        self.column_drag = None
        left, right = self._column_span(table, c)
        widths = column_widths(table)
        pair = widths[c] + widths[c + 1]
        widths[c] = pair * (x - left) / max(right - left, 1)
        widths[c + 1] = pair - widths[c]
        self.set_widths(table, widths)

    def set_widths(self, table, widths):
        """La tabla con esos % de cada columna (también desde la hoja web, que arrastra el borde allí). Un deshacer.
        False si no son tantos como columnas."""
        if table is None or len(widths) != table.columns() or min(widths, default=0) <= 0:
            return False
        head, options = table_options(table)
        options = _with_widths(options, [100 * w / sum(widths) for w in widths])
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        table.setFormat(self._options_format(table, head, options))
        style_table(table)
        cursor.endEditBlock()
        self.forget(self.document(), table.firstPosition(), table.lastPosition() - table.firstPosition())
        self.viewport().update()
        return True

    def paint_column_drag(self, painter):
        """La raya guía del borde que se arrastra, a lo alto de la tabla."""
        if not self.column_drag:
            return
        table, _, x = self.column_drag
        frame = self.document().documentLayout().frameBoundingRect(table)
        dx, dy = self.horizontalScrollBar().value(), self.verticalScrollBar().value()
        painter.setPen(QPen(QApplication.palette().color(QPalette.ColorRole.Highlight), 1, Qt.PenStyle.DashLine))
        painter.drawLine(QPointF(x - dx, frame.top() - dy), QPointF(x - dx, frame.bottom() - dy))

    def mousePressEvent(self, event):
        edge = self.column_edge(event.position().toPoint()) if event.button() == Qt.MouseButton.LeftButton else None
        if edge:
            self.column_drag = edge
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.column_drag:
            self.drag_column(event.position().x() + self.horizontalScrollBar().value())
            return
        super().mouseMoveEvent(event)
        if not event.buttons():  # el cursor de ensanchar sobre el borde, como en Word; al salir, el de antes (brocha)
            on_edge = self.column_edge(event.position().toPoint()) is not None
            shape, split = self.viewport().cursor().shape(), Qt.CursorShape.SplitHCursor
            if on_edge and shape != split:
                self.column_hover = shape
                self.viewport().setCursor(split)
            elif not on_edge and shape == split:
                self.viewport().setCursor(self.column_hover or Qt.CursorShape.IBeamCursor)
                self.column_hover = None

    def mouseReleaseEvent(self, event):
        if self.column_drag and event.button() == Qt.MouseButton.LeftButton:
            self.drop_column()
            return
        super().mouseReleaseEvent(event)

    def next_cell(self, back=False):
        """Tab en una tabla: a la celda siguiente (Mayús+Tab, a la anterior); en la última, una fila nueva."""
        cursor = self.textCursor()
        table = table_of(cursor.block())
        cell = table.cellAt(cursor)
        cells = [c for r in range(table.rows()) for c in row_cells(table, r)]  # las unidas, una vez
        at = next(n for n, c in enumerate(cells) if c == cell) + (-1 if back else 1)
        if at < 0:
            QApplication.beep()
            return
        if at >= len(cells):
            self.new_table_row(after_last=True)
            return
        target = cells[at]
        cursor.setPosition(target.firstPosition())
        cursor.setPosition(target.lastPosition(), QTextCursor.MoveMode.KeepAnchor)  # como Word: su texto, elegido
        self.setTextCursor(cursor)
