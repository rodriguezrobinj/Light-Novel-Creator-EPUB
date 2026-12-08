"""Tablas de la hoja: las filas del libro («<tabla …>A | B») son una tabla de Qt de verdad, así el texto largo baja
de línea dentro de su celda. El primer párrafo de la primera celda de cada fila da la línea entera de la fila y las
demás celdas no dan ninguna (como un párrafo vacío): para el resto del editor, una línea sigue siendo un párrafo.
La cabecera y los bordes son de la tabla (su formato, TABLE_ROW); la alineación y las celdas unidas, de cada fila
(unidas solo a lo ancho: en el EPUB cada fila es su propia tabla)."""

import re

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import (QBrush, QColor, QPalette, QPen, QTextBlockFormat, QTextCharFormat, QTextCursor,
                           QTextFormat, QTextFrameFormat, QTextLength, QTextTableFormat)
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
    """Las celdas de la fila r, una vez cada una: la unida a lo ancho sale en su primera columna."""
    return [cell for c in range(table.columns()) if (cell := table.cellAt(r, c)).column() == c]


def cell_text(text):
    """Protege la barra literal para que al cargar no parta la celda."""
    return re.sub(r"\s*\|\s*", " / ", text)


def row_line(table, r, *, head=None):
    """Línea de section_text de la fila r: su prefijo (cabecera, alineación de cada celda, celdas unidas y bordes) y
    sus celdas."""
    editor_head, borders = table_options(table)
    if head is None:
        head = editor_head
    cells, codes, vcodes, spans = [], "", "", []
    for cell in row_cells(table, r):
        text = "<br/>".join(t for t in (" ".join(_plain_lines(b, bare=True)) for b in cell_blocks(cell)) if t)
        cells.append(cell_text(text))
        codes += cell_letter(cell)
        vcodes += cell_vletter(cell)
        spans.append(cell.columnSpan())
    chosen = (borders + convert.align_options(codes) + convert.valign_options(vcodes)
              + convert.spans_options(spans))
    return convert.align_prefix(convert.table_align(head and r == 0, chosen)) + " | ".join(cells)


def row_lines(block):
    """Líneas de un párrafo de una tabla: la fila entera en el primero de su primera celda; ninguna en los demás."""
    table = table_of(block)
    cell = table.cellAt(block.position())
    if cell.column() or block.position() != cell.firstPosition():
        return []
    return [row_line(table, cell.row())]


def row_start(block):
    """El párrafo que da la línea de block: el primero de la primera celda de su fila, o el mismo fuera de una tabla
    (la hoja web y el código cuentan líneas: en otra celda, el cursor iba a la línea de debajo)."""
    table = table_of(block)
    if table is None:
        return block
    return table.cellAt(table.cellAt(block.position()).row(), 0).firstCursorPosition().block()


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
                    "Bottom": ("sin-abajo" if r == rows - 1 else "sin-horizontales") in borders,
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
    """[(cabecera, [bordes], letras de alineación, [celdas], letras verticales, [columnas de cada celda])] de líneas
    de tabla."""
    out = []
    for line in lines:
        prefix, body = convert.split_prefix(line)
        head, options = convert.table_options(convert.prefix_align(prefix) or "table")
        cells = convert.table_cells(body)
        n = len(cells)
        out.append((head, convert.table_kept(options), convert.cell_aligns(options, n), cells,
                    convert.cell_valigns(options, n), convert.cell_spans(options, n)))
    return out


def _columns(parsed):
    """Columnas de la tabla: las de su fila más ancha (contando las unidas)."""
    return max(sum(spans) for *_, spans in parsed)


def _fill_row(table, r, row, cols, color):
    """Une las celdas de la fila r según row (de parse_rows) y escribe cada una; las que faltan, vacías."""
    _, _, codes, cells, vcodes, spans = row
    spans = spans + [1] * (cols - sum(spans))
    c = 0
    for n, span in enumerate(spans):
        if span > 1:
            table.mergeCells(r, c, 1, span)
        _fill_cell(table.cellAt(r, c), cells[n] if n < len(cells) else "", codes[n] if n < len(codes) else "i",
                   color, vcodes[n] if n < len(vcodes) else "a")
        c += span


def build_table(cursor, rows, color="#888888", remember=False):
    """Tabla de Qt en el cursor con las filas ([(bloque, línea de tabla)]); la cabecera y los bordes, los de la
    primera. remember: carga del editor, cada fila recuerda su línea en su primer párrafo (block_lines). Devuelve la
    tabla; el cursor queda en el párrafo de detrás."""
    parsed = parse_rows([line for _, line in rows])
    head, borders = parsed[0][0], parsed[0][1]
    cols = _columns(parsed)
    table = cursor.insertTable(len(rows), cols, _table_format(head, borders))
    for r, ((k, line), row) in enumerate(zip(rows, parsed)):
        _fill_row(table, r, row, cols, color)
        first = table.cellAt(r, 0).firstCursorPosition()
        f = first.blockFormat()
        if k is not None:
            f.setProperty(SOURCE, k)
        if remember:
            f.setProperty(ORIGINAL, line)
            f.setProperty(CANON, canonical_row(line))
        first.setBlockFormat(f)
    style_table(table)
    cursor.setPosition(table.lastPosition() + 1)
    return table


def canonical_row(line):
    """Lo que row_line daría de la línea recién cargada (como document._canonical)."""
    from .document import _serialize, parse_inline
    prefix, body = convert.split_prefix(line)
    cells = [_serialize(parse_inline(cell)).strip() for cell in convert.table_cells(body)]
    head, options = convert.table_options(convert.prefix_align(prefix) or "table")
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
        rows, aligns, valigns, spans = [], [], [], []
        for r in range(table.rows()):
            prefix, body = convert.split_prefix(row_line(table, r))
            rows.append([cell.strip() for cell in convert.TABLE_CELL.split(body)])
            cells = row_cells(table, r)
            aligns.append("".join(map(cell_letter, cells)))
            valigns.append("".join(map(cell_vletter, cells)))
            spans.append([cell.columnSpan() for cell in cells])
        head, borders = table_options(table)
        blocks = table_blocks(table)
        return blocks[0], blocks[-1], rows, head, borders, aligns, valigns, spans

    def set_table(self, rows_data, head=True, replace=None, options=(), aligns=None, valigns=None, spans=None):
        """Pone una tabla ([[celda, …], …]) tras el párrafo del cursor o, con replace=(primer párrafo, último) de
        una, en su lugar; rows_data vacío la quita. options: bordes quitados (convert.TABLE_BORDERS), anchos y, si
        viene, la alineación de toda la tabla; aligns, valigns: las letras de cada fila; spans: las columnas de cada
        celda de cada fila. Un deshacer."""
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
                      + convert.spans_options(spans[idx] if spans else []))
            cells = [cell_text(str(c).replace("\n", " ").strip()) for c in row]
            lines.append(convert.align_prefix(convert.table_align(head and idx == 0, chosen)) + " | ".join(cells))
        cursor = self.textCursor()
        cursor.beginEditBlock()
        old = table_of(replace[0]) if replace else None
        if old is not None:
            # en su sitio: se vacía y se rellena (quitarla y ponerla movía los párrafos de alrededor)
            parsed = parse_rows(lines)
            cols = _columns(parsed)
            for r in range(old.rows()):  # las unidas, sueltas: se vuelven a unir como digan las filas
                for cell in row_cells(old, r):
                    if cell.columnSpan() > 1 and cell.row() == r:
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
            for r, row in enumerate(parsed):
                for c in range(cols):
                    cell = old.cellAt(r, c)
                    clear = cell.firstCursorPosition()
                    clear.setPosition(cell.lastPosition(), QTextCursor.MoveMode.KeepAnchor)
                    clear.removeSelectedText()
                _fill_row(old, r, row, cols, self.color)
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
        ref = [table.cellAt(row, c) for c in range(table.columns())]
        codes = [cell_letter(c) for c in ref]
        vcodes = [cell_vletter(c) for c in ref]
        source = source_of(table.cellAt(row, 0).firstCursorPosition().block())
        cursor.beginEditBlock()
        table.insertRows(at, 1)
        for c, (code, vcode) in enumerate(zip(codes, vcodes)):
            new_cell = table.cellAt(at, c)
            set_valign(new_cell, vcode)
            first = new_cell.firstCursorPosition()
            f = QTextBlockFormat()
            f.setAlignment(ALIGN_FLAGS[code])
            if c == 0 and source is not None:
                f.setProperty(SOURCE, source)
            first.setBlockFormat(f)
        style_table(table)
        cursor.setPosition(table.cellAt(at, col).firstPosition())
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
        cursor.beginEditBlock()
        table.removeRows(row, 1)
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
        sources = ([source_of(table.cellAt(r, 0).firstCursorPosition().block()) for r in range(table.rows())]
                   if at == 0 else None)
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
            if new_cell.column() != at:  # quedó dentro de una celda unida que cruza at
                continue
            set_valign(new_cell, vcode)
            first = new_cell.firstCursorPosition()
            f = QTextBlockFormat()
            f.setAlignment(ALIGN_FLAGS[code])
            if sources is not None and sources[r] is not None:
                f.setProperty(SOURCE, sources[r])
            first.setBlockFormat(f)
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
        sources = ([source_of(table.cellAt(r, 0).firstCursorPosition().block()) for r in range(table.rows())]
                   if col == 0 else None)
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
        if sources is not None:
            for r, source in enumerate(sources):
                if source is not None:
                    first = table.cellAt(r, 0).firstCursorPosition()
                    f = first.blockFormat()
                    f.setProperty(SOURCE, source)
                    first.setBlockFormat(f)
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
        """(tabla, fila primera, filas, columna primera, columnas) de las celdas elegidas si se pueden unir (dos o
        más columnas en cada fila); None si no."""
        cursor = self.textCursor()
        table = table_of(cursor.block())
        if table is None or not cursor.hasSelection():
            return None
        r, rows, c, cols = cursor.selectedTableCells()
        if r < 0:  # la selección en el texto, de una celda a otra de la misma tabla
            first, last = table.cellAt(cursor.selectionStart()), table.cellAt(cursor.selectionEnd())
            if not (first.isValid() and last.isValid()):
                return None
            r, rows = min(first.row(), last.row()), abs(first.row() - last.row()) + 1
            c = min(first.column(), last.column())
            cols = max(first.column() + first.columnSpan(), last.column() + last.columnSpan()) - c
        return (table, r, rows, c, cols) if cols > 1 else None

    def merge_cells(self):
        """Une las celdas elegidas de cada fila en una (como en Word, el texto de cada una en su párrafo). Solo a lo
        ancho: con varias filas elegidas, une las de cada fila. Un deshacer. True si unió."""
        span = self.merge_span()
        if span is None:
            return False
        table, r0, rows, c0, cols = span
        cursor = self.textCursor()
        cursor.beginEditBlock()
        for r in range(r0, r0 + rows):
            # una unida que asoma por un lado entra entera (Qt no une media celda)
            start = table.cellAt(r, c0).column()
            last = table.cellAt(r, c0 + cols - 1)
            end = last.column() + last.columnSpan()
            empties = [cell for cell in row_cells(table, r)
                       if start < cell.column() < end and not "".join(b.text() for b in cell_blocks(cell)).strip()]
            for cell in empties:  # una celda vacía no deja un párrafo vacío en la unida
                clear = cell.firstCursorPosition()
                clear.setPosition(cell.lastPosition(), QTextCursor.MoveMode.KeepAnchor)
                clear.removeSelectedText()
            table.mergeCells(r, start, 1, end - start)
            merged = table.cellAt(r, start)
            for b in reversed(cell_blocks(merged)[1:]):  # los párrafos vacíos que dejan las vacías
                if not b.text():
                    gone = QTextCursor(b)
                    gone.movePosition(QTextCursor.MoveOperation.PreviousCharacter, QTextCursor.MoveMode.KeepAnchor)
                    gone.removeSelectedText()
            blocks = cell_blocks(merged)
            if len(blocks) > 1 and not blocks[0].text():  # la primera vacía: su párrafo (con su línea) se queda
                QTextCursor(blocks[0]).deleteChar()
        style_table(table)
        cursor.setPosition(table.cellAt(r0, c0).firstPosition())
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self._table_touched(table)
        return True

    def split_cell(self):
        """Separa la celda unida del cursor en sus columnas (su texto queda en la primera). Un deshacer. True si
        estaba unida."""
        cursor = self.textCursor()
        table = table_of(cursor.block())
        cell = table.cellAt(cursor) if table is not None else None
        if cell is None or cell.columnSpan() < 2:
            return False
        cursor.beginEditBlock()
        table.splitCell(cell.row(), cell.column(), 1, 1)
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

    def new_table_row(self):
        """Intro en una tabla: una fila nueva debajo, con las celdas vacías y la alineación de cada una, y el cursor
        en la primera. En la última fila vacía, como en una lista de Word: la quita y deja un párrafo normal debajo
        de la tabla. Un deshacer."""
        cursor = self.textCursor()
        table = table_of(cursor.block())
        row = table.cellAt(cursor).row()
        empty = not any(b.text().strip() for c in range(table.columns()) for b in cell_blocks(table.cellAt(row, c)))
        cursor.beginEditBlock()
        if empty and row == table.rows() - 1 and row > 0:
            after = QTextCursor(self.document())
            after.setPosition(table.lastPosition() + 1)
            following = after.block()
            table.removeRows(row, 1)
            style_table(table)
            if following.text() or following.next().isValid():  # un párrafo con texto (o no el último): uno nuevo
                cursor = _plain_block(cursor, following)
            else:
                cursor.setPosition(following.position())
        else:
            # la fila nueva, sin unir: cada columna con la alineación de la celda que tenía encima
            above = [table.cellAt(row, c) for c in range(table.columns())]
            codes = [cell_letter(cell) for cell in above]
            source = source_of(table.cellAt(row, 0).firstCursorPosition().block())
            table.insertRows(row + 1, 1)
            for c, code in enumerate(codes):
                set_valign(table.cellAt(row + 1, c), cell_vletter(above[c]))
                first = table.cellAt(row + 1, c).firstCursorPosition()
                f = QTextBlockFormat()
                f.setAlignment(ALIGN_FLAGS[code])
                if c == 0 and source is not None:
                    f.setProperty(SOURCE, source)
                first.setBlockFormat(f)
            style_table(table)
            cursor.setPosition(table.cellAt(row + 1, 0).firstPosition())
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
        whole = [max(1, round(w)) for w in widths]
        whole[whole.index(max(whole))] += 100 - sum(whole)  # enteros que suman 100
        head, options = table_options(table)
        options = [o for o in options if not convert.COL_WIDTHS.fullmatch(o)] + [convert.widths_option(whole)]
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        table.setFormat(self._options_format(table, head, options))
        style_table(table)
        cursor.endEditBlock()
        self.forget(self.document(), table.firstPosition(), table.lastPosition() - table.firstPosition())
        self.viewport().update()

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
            self.new_table_row()
            return
        target = cells[at]
        cursor.setPosition(target.firstPosition())
        cursor.setPosition(target.lastPosition(), QTextCursor.MoveMode.KeepAnchor)  # como Word: su texto, elegido
        self.setTextCursor(cursor)
