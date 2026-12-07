"""Tablas de la hoja: las filas del libro («<tabla …>A | B») son una tabla de Qt de verdad, así el texto largo baja
de línea dentro de su celda. El primer párrafo de la primera celda de cada fila da la línea entera de la fila y las
demás celdas no dan ninguna (como un párrafo vacío): para el resto del editor, una línea sigue siendo un párrafo.
La cabecera y los bordes son de la tabla (su formato, TABLE_ROW); la alineación, la de cada celda."""

import re

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import (QBrush, QColor, QPalette, QPen, QTextBlockFormat, QTextCursor, QTextFrameFormat,
                           QTextLength, QTextTableFormat)
from PySide6.QtWidgets import QApplication

from lnc.motor import convert

from .document import _insert_marked, _plain_lines, source_of
from .formats import CANON, ORIGINAL, SOURCE, SPACE, TABLE_PAD, TABLE_ROW

BORDER = QColor("#888888")
HEAD_TINT = QColor(128, 128, 128, 40)  # la cabecera, como el gris de table.tabla th, en los dos temas
ALIGN_FLAGS = {"i": Qt.AlignmentFlag.AlignLeft, "c": Qt.AlignmentFlag.AlignHCenter,
               "d": Qt.AlignmentFlag.AlignRight, "j": Qt.AlignmentFlag.AlignJustify}
_SIDES = ("Top", "Bottom", "Left", "Right")
EDGE_GRIP = 4  # píxeles a cada lado del borde entre dos columnas que lo cogen para ensanchar
MIN_COLUMN_PX = 24  # una columna no se estrecha más que esto al arrastrar


def table_of(block):
    """La tabla de Qt del párrafo, o None si no está en una."""
    return QTextCursor(block).currentTable() if block.isValid() else None


def table_options(table):
    """(cabecera, [bordes quitados de convert.TABLE_BORDERS y sus «anchos-…»]) de la tabla."""
    head, options = convert.table_options(table.format().property(TABLE_ROW) or "table")
    return head, convert.table_kept(options)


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


def row_line(table, r):
    """Línea de section_text de la fila r: su prefijo (cabecera, alineación de cada celda y bordes) y sus celdas."""
    head, borders = table_options(table)
    cells, codes = [], ""
    for c in range(table.columns()):
        cell = table.cellAt(r, c)
        text = "<br/>".join(t for t in (" ".join(_plain_lines(b, bare=True)) for b in cell_blocks(cell)) if t)
        cells.append(re.sub(r"\s*\|\s*", " / ", text))  # una « | » escrita partiría la celda al volver a cargar
        codes += cell_letter(cell)
    align = convert.table_align(head and r == 0, borders + convert.align_options(codes))
    return convert.align_prefix(align) + " | ".join(cells)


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
    for c in range(table.columns()):
        if c:
            text += " | "
        for b in cell_blocks(table.cellAt(r, c)):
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
    return [b for r in range(table.rows()) for c in range(table.columns()) for b in cell_blocks(table.cellAt(r, c))]


def style_table(table):
    """Aspecto de la tabla como en el EPUB (table.tabla de BASE_CSS): a lo ancho, columnas iguales, el gris de la
    cabecera y solo los bordes que no quitó (sus opciones). El borde va en cada celda: con el de la tabla, Qt no
    deja quitar uno."""
    head, borders = table_options(table)
    rows, cols = table.rows(), table.columns()
    fmt = table.format()
    fmt.setBorder(0)
    fmt.setBorderCollapse(True)
    fmt.setCellSpacing(0)
    fmt.setCellPadding(TABLE_PAD / 2)
    fmt.setMargin(0)
    fmt.setTopMargin(SPACE / 2)  # pegada al párrafo de arriba parecía parte de él
    fmt.setBottomMargin(SPACE)
    fmt.setWidth(QTextLength(QTextLength.Type.PercentageLength, 100))
    fmt.setColumnWidthConstraints([QTextLength(QTextLength.Type.PercentageLength, w) for w in column_widths(table)])
    table.setFormat(fmt)
    for r in range(rows):
        for c in range(cols):
            cell = table.cellAt(r, c)
            if cell.row() != r or cell.column() != c:  # celda unida (pegada de fuera): la cuenta su primera
                continue
            gone = {"Top": ("sin-arriba" if r == 0 else "sin-horizontales") in borders,
                    "Bottom": ("sin-abajo" if r == rows - 1 else "sin-horizontales") in borders,
                    "Left": ("sin-izquierda" if c == 0 else "sin-verticales") in borders,
                    "Right": ("sin-derecha" if c == cols - 1 else "sin-verticales") in borders}
            cf = cell.format().toTableCellFormat()
            for side in _SIDES:
                getattr(cf, f"set{side}Border")(0 if gone[side] else 1)
                getattr(cf, f"set{side}BorderStyle")(QTextFrameFormat.BorderStyle.BorderStyle_None if gone[side]
                                                     else QTextFrameFormat.BorderStyle.BorderStyle_Solid)
                getattr(cf, f"set{side}BorderBrush")(QBrush(BORDER))
            cf.setBackground(QBrush(HEAD_TINT) if head and r == 0 else QBrush())
            cell.setFormat(cf)


def _table_format(head, borders):
    fmt = QTextTableFormat()
    fmt.setProperty(TABLE_ROW, convert.table_align(head, borders))
    return fmt


def _fill_cell(cell, text, code, color):
    """Escribe text (HTML de la celda) en una celda vacía, con su alineación."""
    cursor = cell.firstCursorPosition()
    f = QTextBlockFormat(cursor.blockFormat())
    f.setAlignment(ALIGN_FLAGS.get(code, Qt.AlignmentFlag.AlignLeft))
    cursor.setBlockFormat(f)
    _insert_marked(cursor, text, color)


def parse_rows(lines):
    """[(cabecera, [bordes], letras de alineación, [celdas])] de líneas de tabla."""
    out = []
    for line in lines:
        prefix, body = convert.split_prefix(line)
        head, options = convert.table_options(convert.prefix_align(prefix) or "table")
        cells = convert.table_cells(body)
        out.append((head, convert.table_kept(options), convert.cell_aligns(options, len(cells)), cells))
    return out


def build_table(cursor, rows, color="#888888", remember=False):
    """Tabla de Qt en el cursor con las filas ([(bloque, línea de tabla)]); la cabecera y los bordes, los de la
    primera. remember: carga del editor, cada fila recuerda su línea en su primer párrafo (block_lines). Devuelve la
    tabla; el cursor queda en el párrafo de detrás."""
    parsed = parse_rows([line for _, line in rows])
    head, borders = parsed[0][0], parsed[0][1]
    cols = max(len(cells) for *_, cells in parsed)
    table = cursor.insertTable(len(rows), cols, _table_format(head, borders))
    for r, ((k, line), (_, _, codes, cells)) in enumerate(zip(rows, parsed)):
        for c in range(cols):
            _fill_cell(table.cellAt(r, c), cells[c] if c < len(cells) else "", codes[c] if c < len(codes) else "i",
                       color)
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
        quitados], [letras de alineación de cada fila]); si no, None."""
        here = block if block is not None else self.textCursor().block()
        table = table_of(here)
        if table is None:
            return None
        rows, aligns = [], []
        for r in range(table.rows()):
            prefix, body = convert.split_prefix(row_line(table, r))
            rows.append([cell.strip() for cell in convert.TABLE_CELL.split(body)])
            aligns.append("".join(cell_letter(table.cellAt(r, c)) for c in range(table.columns())))
        width = max(len(r) for r in rows)
        rows = [r + [""] * (width - len(r)) for r in rows]
        head, borders = table_options(table)
        blocks = table_blocks(table)
        return blocks[0], blocks[-1], rows, head, borders, aligns

    def set_table(self, rows_data, head=True, replace=None, options=(), aligns=None):
        """Pone una tabla ([[celda, …], …]) tras el párrafo del cursor o, con replace=(primer párrafo, último) de
        una, en su lugar; rows_data vacío la quita. options: bordes quitados (convert.TABLE_BORDERS), anchos y, si
        viene, la alineación de toda la tabla; aligns: las letras de cada fila. Un deshacer."""
        if not rows_data:
            if replace:
                self.delete_table(replace)
            return
        borders = convert.table_kept(options)
        lines = []
        for idx, row in enumerate(rows_data):
            codes = aligns[idx] if aligns else convert.cell_aligns(options, len(row))
            chosen = borders + convert.align_options(codes)
            cells = [re.sub(r"\s*\|\s*", " / ", str(c).replace("\n", " ").strip()) for c in row]
            lines.append(convert.align_prefix(convert.table_align(head and idx == 0, chosen)) + " | ".join(cells))
        cursor = self.textCursor()
        cursor.beginEditBlock()
        old = table_of(replace[0]) if replace else None
        if old is not None:
            # en su sitio: se vacía y se rellena (quitarla y ponerla movía los párrafos de alrededor)
            parsed = parse_rows(lines)
            cols = max(len(cells) for *_, cells in parsed)
            if old.rows() > len(lines):
                old.removeRows(len(lines), old.rows() - len(lines))
            elif old.rows() < len(lines):
                old.appendRows(len(lines) - old.rows())
            if old.columns() > cols:
                old.removeColumns(cols, old.columns() - cols)
            elif old.columns() < cols:
                old.appendColumns(cols - old.columns())
            old.setFormat(self._options_format(old, head, borders))
            for r, (_, _, codes, cells) in enumerate(parsed):
                for c in range(cols):
                    cell = old.cellAt(r, c)
                    clear = cell.firstCursorPosition()
                    clear.setPosition(cell.lastPosition(), QTextCursor.MoveMode.KeepAnchor)
                    clear.removeSelectedText()
                    _fill_cell(cell, cells[c] if c < len(cells) else "", codes[c] if c < len(codes) else "i",
                               self.color)
            style_table(old)
            cursor.setPosition(old.cellAt(0, 0).firstPosition())
        else:
            self._insert_table(cursor, lines)
        cursor.endEditBlock()
        self.setTextCursor(cursor)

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

    def align_cells(self, code):
        """Alinea con code (convert.CELL_ALIGNS) las celdas de la selección (o la del cursor): solo esas, sin tocar
        las demás, los bordes ni la tabla. Un deshacer. True si había alguna."""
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
            codes = [cell_letter(table.cellAt(row, c)) for c in range(table.columns())]
            source = source_of(table.cellAt(row, 0).firstCursorPosition().block())
            table.insertRows(row + 1, 1)
            for c, code in enumerate(codes):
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
            edge = (cell_box(table.cellAt(row, c)).right() + cell_box(table.cellAt(row, c + 1)).left()) / 2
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
        """x (documento) del principio de la columna c y del final de la c+1, en la primera fila."""
        return cell_box(table.cellAt(0, c)).left(), cell_box(table.cellAt(0, c + 1)).right()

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
        at = cell.row() * table.columns() + cell.column() + (-1 if back else 1)
        if at < 0:
            QApplication.beep()
            return
        if at >= table.rows() * table.columns():
            self.new_table_row()
            return
        target = table.cellAt(at // table.columns(), at % table.columns())
        cursor.setPosition(target.firstPosition())
        cursor.setPosition(target.lastPosition(), QTextCursor.MoveMode.KeepAnchor)  # como Word: su texto, elegido
        self.setTextCursor(cursor)
