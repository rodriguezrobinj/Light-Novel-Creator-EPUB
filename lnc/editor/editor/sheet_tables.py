"""Edición de las tablas de la hoja (TableMixin): ponerlas, quitarlas, filas, columnas, celdas unidas, alineación,
anchos arrastrando el borde y el teclado. Cómo se leen y se escriben en el documento de Qt, en table_doc."""

from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QPalette, QPen, QTextBlockFormat, QTextCursor
from PySide6.QtWidgets import QApplication

from lnc.motor import convert

from .document import source_of
from .formats import TABLE_ROW
from .table_doc import (ALIGN_FLAGS, EDGE_GRIP, MIN_COLUMN_PX, _fill_row, _insert_aligned_row, _merge_row,
                        _merge_rows, _plain_block, _with_widths, build_table, cell_bg, cell_blocks, cell_border,
                        cell_box, cell_letter, cell_text, cell_vletter, column_widths, parse_rows, row_cells,
                        row_first, row_line, row_sources, set_cell_bg, set_cell_border, set_row_sources, set_valign,
                        style_table, table_blocks, table_cell_bgs, table_cell_borders, table_of, table_options)


class TableMixin:
    """Tablas de la hoja: leerlas, ponerlas, quitarlas, alinear sus celdas y moverse por ellas."""

    def _replace_raw_table(self, table, new_line, focus=(0, 0)):
        """Sustituye una RAW_TABLE en su sitio en un solo deshacer y recoloca el cursor en focus=(fila, col)."""
        from .raw_table import build_raw_table
        if not new_line:
            self.delete_table((table_blocks(table)[0], table_blocks(table)[-1]))
            return None
        doc = self.document()
        first_blk = table.cellAt(0, 0).firstCursorPosition().block()
        src = source_of(first_blk)
        cur = QTextCursor(doc)
        cur.setPosition(table.firstPosition() - 1)
        before = cur.block()
        cur.setPosition(table.lastPosition() + 1)
        after = cur.block()
        kept_before, kept_after, had_after = before.blockFormat(), after.blockFormat(), bool(after.text())
        join = before.position() + before.length() - 1
        cur.beginEditBlock()
        cur.setPosition(table.firstPosition() - 1)
        cur.setPosition(table.lastPosition() + 1, QTextCursor.MoveMode.KeepAnchor)
        cur.removeSelectedText()
        if had_after:
            cur.setPosition(join)
            cur.insertBlock()
            QTextCursor(cur.block()).setBlockFormat(kept_after)
            QTextCursor(cur.block().previous()).setBlockFormat(kept_before)
            cur.setPosition(cur.block().position())
            new_table = build_raw_table(cur, src, new_line, self.color)
            QTextCursor(cur.block()).setBlockFormat(kept_after)
            rm = QTextCursor(doc.findBlock(join))
            rm.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            rm.deleteChar()
        else:
            cur.setPosition(before.position() + before.length() - 1)
            new_table = build_raw_table(cur, src, new_line, self.color)
        if new_table is not None:
            r = max(0, min(focus[0], new_table.rows() - 1))
            c = max(0, min(focus[1], new_table.columns() - 1))
            cur.setPosition(new_table.cellAt(r, c).firstPosition())
        cur.endEditBlock()
        self.setTextCursor(cur)
        if new_table is not None:
            self._table_touched(new_table)
        return new_table

    def table_at(self, block=None):
        """Si block (o el cursor) está en una tabla (nativa o Word HTML), (primer párrafo, último párrafo, [[celdas]],
        cabecera, [opciones], [alineaciones], [verticales], [[colspans]], [[rowspans]]); si no, None."""
        here = block if block is not None else self.textCursor().block()
        table = table_of(here)
        if table is None:
            return None
        from .raw_table import is_raw_table, raw_table_info
        blocks = table_blocks(table)
        if is_raw_table(table):
            rows, head, options, aligns, valigns, spans, heights, _ = raw_table_info(table)
            return blocks[0], blocks[-1], rows, head, options, aligns, valigns, spans, heights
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
        return blocks[0], blocks[-1], rows, head, borders, aligns, valigns, spans, heights

    def set_table(self, rows_data, head=True, replace=None, options=(), aligns=None, valigns=None, spans=None,
                  heights=None, cell_bgs=None, cell_borders=None):
        """Pone una tabla ([[celda, …], …]) tras el párrafo del cursor o, con replace=(primer párrafo, último) de
        una, en su lugar; rows_data vacío la quita. options: bordes, anchos, estilo, colores y posición; aligns,
        valigns: las letras de cada fila; spans/heights: uniones; cell_bgs: color de fondo de cada celda;
        cell_borders: bordes propios por lado de cada celda. Un deshacer."""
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
                      + convert.rowspans_options(heights[idx] if heights else [])
                      + convert.cell_bgs_options(cell_bgs[idx] if cell_bgs and idx < len(cell_bgs) else [])
                      + convert.cell_borders_options(
                          cell_borders[idx] if cell_borders and idx < len(cell_borders) else []))
            cells = [cell_text(str(c).replace("\n", " ").strip()) for c in row]
            lines.append(convert.align_prefix(convert.table_align(head and idx == 0, chosen)) + " | ".join(cells))
        cursor = self.textCursor()
        old = table_of(replace[0]) if replace else None
        from .raw_table import is_raw_table, mutate_from_dialog, raw_table_line
        if is_raw_table(old):
            new_line = mutate_from_dialog(
                raw_table_line(old), rows_data, head, borders, aligns, valigns, spans, heights, cell_bgs, cell_borders
            )
            self._replace_raw_table(old, new_line, (0, 0))
            return
        cursor.beginEditBlock()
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

    def set_cell_bg(self, color):
        """Pone o quita (None/'') el color de fondo propio de las celdas seleccionadas o de la celda del cursor."""
        cells = self._chosen_cells()
        if not cells:
            return
        table = table_of(cells[0].firstCursorPosition().block())
        if table is None:
            return
        from .raw_table import is_raw_table, mutate_cells_style, raw_table_line
        if is_raw_table(table):
            coords = [(c.row(), c.column()) for c in cells]
            new_line = mutate_cells_style(raw_table_line(table), coords, bg=color)
            self._replace_raw_table(table, new_line, coords[0])
            return
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        for cell in cells:
            set_cell_bg(cell, color)
        style_table(table)
        cursor.endEditBlock()
        self._table_touched(table)

    def set_table_border_style(self, bstyle):
        """Cambia el estilo de borde de la tabla actual ('' sólido o clave de convert.TABLE_BORDER_STYLES)."""
        table = table_of(self.textCursor().block())
        if table is None:
            return
        from .raw_table import is_raw_table, mutate_borders, raw_table_line
        if is_raw_table(table):
            cell = table.cellAt(self.textCursor())
            new_line = mutate_borders(raw_table_line(table), bstyle=bstyle)
            self._replace_raw_table(table, new_line, (cell.row(), cell.column()))
            return
        head, options = table_options(table)
        kept = [o for o in options if o not in convert.TABLE_BORDER_STYLES]
        if bstyle in convert.TABLE_BORDER_STYLES:
            kept.append(bstyle)
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        table.setFormat(self._options_format(table, head, kept))
        style_table(table)
        cursor.endEditBlock()
        self._table_touched(table)

    def set_table_colors(self, colors):
        """Actualiza los colores (fondo, borde, texto, brillo) de la tabla actual."""
        table = table_of(self.textCursor().block())
        if table is None:
            return
        from .raw_table import is_raw_table, mutate_table_style, raw_table_line
        if is_raw_table(table):
            cell = table.cellAt(self.textCursor())
            new_line = mutate_table_style(raw_table_line(table), colors=colors)
            self._replace_raw_table(table, new_line, (cell.row(), cell.column()))
            return
        head, options = table_options(table)
        kept = [o for o in options if not convert.FRAME_COLOR.fullmatch(o) and o != convert.NO_GLOW]
        for name in convert.FRAME_COLORS:
            val = colors.get(name)
            if name == "brillo" and val == "none":
                kept.append(convert.NO_GLOW)
            elif val:
                clean = val.lstrip("#").lower()
                if len(clean) == 6:
                    kept.append(f"{name}-{clean}")
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        table.setFormat(self._options_format(table, head, kept))
        style_table(table)
        cursor.endEditBlock()
        self._table_touched(table)

    def set_table_layout(self, width=None, pos=None):
        """Cambia el ancho (20..100) y/o la posición ('', 'pos-centro', 'pos-derecha') de la tabla actual."""
        table = table_of(self.textCursor().block())
        if table is None:
            return
        from .raw_table import is_raw_table, mutate_table_style, raw_table_line
        if is_raw_table(table):
            cell = table.cellAt(self.textCursor())
            new_line = mutate_table_style(raw_table_line(table), width=width, pos=pos)
            self._replace_raw_table(table, new_line, (cell.row(), cell.column()))
            return
        head, options = table_options(table)
        kept = list(options)
        if width is not None:
            kept = [o for o in kept if not convert.TABLE_WIDTH.fullmatch(o)]
            if 20 <= int(width) < 100:
                kept.append(f"ancho-{int(width)}")
        if pos is not None:
            kept = [o for o in kept if o not in convert.TABLE_POS]
            if pos in convert.TABLE_POS:
                kept.append(pos)
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        table.setFormat(self._options_format(table, head, kept))
        style_table(table)
        cursor.endEditBlock()
        self._table_touched(table)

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

    def table_key(self, key):
        """Supr y Retroceso con una tabla, como con un párrafo: elegida entera, la quitan (Qt solo vaciaba sus
        celdas); al principio del párrafo de detrás (Retroceso) o al final del de delante (Supr), la eligen entera
        y la segunda pulsación la quita. True si lo hizo."""
        cursor = self.textCursor()
        table = table_of(cursor.block())
        if cursor.hasSelection():
            if table is None or table_of(self.document().findBlock(cursor.anchor())) != table:
                return False
            r, rows, c, cols = cursor.selectedTableCells()
            whole = (r, c, rows, cols) == (0, 0, table.rows(), table.columns()) or (
                cursor.selectionStart() <= table.firstPosition() and cursor.selectionEnd() >= table.lastPosition())
            if whole:
                self.delete_table()
            return whole
        back = key == Qt.Key.Key_Backspace
        other = cursor.block().previous() if back else cursor.block().next()
        if table is not None or not (cursor.atBlockStart() if back else cursor.atBlockEnd()) or table_of(other) is None:
            return False
        table = table_of(other)
        cursor.setPosition(table.firstPosition())
        cursor.setPosition(table.lastPosition(), QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cursor)
        return True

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
        cells = self._chosen_cells()
        if not cells:
            return False
        table = table_of(cells[0].firstCursorPosition().block())
        from .raw_table import is_raw_table, mutate_cells_style, raw_table_line
        if is_raw_table(table):
            coords = [(c.row(), c.column()) for c in cells]
            new_line = mutate_cells_style(raw_table_line(table), coords, align="c", valign="m")
            self._replace_raw_table(table, new_line, coords[0])
            return True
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
        table = table_of(cells[0].firstCursorPosition().block())
        from .raw_table import is_raw_table, mutate_cells_style, raw_table_line
        if is_raw_table(table):
            coords = [(c.row(), c.column()) for c in cells]
            new_line = mutate_cells_style(raw_table_line(table), coords, valign=code)
            self._replace_raw_table(table, new_line, coords[0])
            return True
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        for cell in cells:
            set_valign(cell, code)
        edit.endEditBlock()
        self._table_touched(table)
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
        at = row if above else row + cell.rowSpan()  # debajo de una celda alta, no dentro
        from .raw_table import is_raw_table, mutate_insert_row, raw_table_line
        if is_raw_table(table):
            new_line = mutate_insert_row(raw_table_line(table), at, row)
            self._replace_raw_table(table, new_line, (at, col))
            return True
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
        from .raw_table import is_raw_table, mutate_delete_row, raw_table_line
        if is_raw_table(table):
            new_line = mutate_delete_row(raw_table_line(table), row)
            self._replace_raw_table(table, new_line, (min(row, table.rows() - 2), col))
            return True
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
        from .raw_table import is_raw_table, mutate_insert_col, raw_table_line
        if is_raw_table(table):
            new_line = mutate_insert_col(raw_table_line(table), at, neighbour)
            self._replace_raw_table(table, new_line, (row, at))
            return True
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
        from .raw_table import is_raw_table, mutate_delete_col, raw_table_line
        if is_raw_table(table):
            new_line = mutate_delete_col(raw_table_line(table), col)
            self._replace_raw_table(table, new_line, (row, min(col, old_cols - 2)))
            return True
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
        from .raw_table import is_raw_table, mutate_toggle_head, raw_table_line
        if is_raw_table(table):
            cell = table.cellAt(self.textCursor())
            self._replace_raw_table(table, mutate_toggle_head(raw_table_line(table)), (cell.row(), cell.column()))
            return True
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
        from .raw_table import is_raw_table, mutate_borders, raw_table_line
        if is_raw_table(table):
            cell = table.cellAt(self.textCursor())
            new_line = mutate_borders(raw_table_line(table), hidden=list(convert.BORDER_PRESETS[name]))
            self._replace_raw_table(table, new_line, (cell.row(), cell.column()))
            return True
        head, options = table_options(table)
        kept = [o for o in options if o not in convert.TABLE_BORDERS]
        new_options = kept + list(convert.BORDER_PRESETS[name])
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        table.setFormat(self._options_format(table, head, new_options))
        for r in range(table.rows()):
            for cell in row_cells(table, r):
                if cell_border(cell):
                    set_cell_border(cell, {})
        style_table(table)
        edit.endEditBlock()
        self._table_touched(table)
        return True

    def set_cell_borders(self, edge, spec=None):
        """Aplica spec ({style, width, color}) o restablece (edge='reset') los bordes individuales de edge
        ('top'|'bottom'|'left'|'right'|'outer'|'inner_h'|'inner_v'|'all'|'reset') en las celdas elegidas. Un deshacer."""
        cells = self._chosen_cells()
        if not cells:
            return False
        table = table_of(cells[0].firstCursorPosition().block())
        if table is None:
            return False
        coords = [(c.row(), c.column()) for c in cells]
        from .raw_table import is_raw_table, mutate_cells_borders, raw_table_line
        if is_raw_table(table):
            new_line = mutate_cells_borders(raw_table_line(table), coords, edge, spec)
            self._replace_raw_table(table, new_line, coords[0])
            return True
        rects, bmap = [], {}
        for r in range(table.rows()):
            for cell in row_cells(table, r):
                rc = (r, cell.column())
                rects.append((r, cell.column(), cell.rowSpan(), cell.columnSpan()))
                bmap[rc] = cell_border(cell)
        convert.apply_selection_borders(rects, bmap, set(coords), edge, spec)
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        for r in range(table.rows()):
            for cell in row_cells(table, r):
                set_cell_border(cell, bmap.get((r, cell.column()), {}))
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
        from .raw_table import is_raw_table, mutate_table_style, raw_table_line
        if is_raw_table(table):
            cell = table.cellAt(self.textCursor())
            new_line = mutate_table_style(raw_table_line(table), preset_style=style)
            self._replace_raw_table(table, new_line, (cell.row(), cell.column()))
            return True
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
        from .raw_table import is_raw_table, mutate_merge, raw_table_line
        if is_raw_table(table):
            new_line = mutate_merge(raw_table_line(table), r0, rows, c0, cols)
            self._replace_raw_table(table, new_line, (r0, c0))
            return True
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
        from .raw_table import is_raw_table, mutate_split, raw_table_line
        if is_raw_table(table):
            new_line = mutate_split(raw_table_line(table), cell.row(), cell.column())
            self._replace_raw_table(table, new_line, (cell.row(), cell.column()))
            return True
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
        table = table_of(cells[0].firstCursorPosition().block())
        from .raw_table import is_raw_table, mutate_cells_style, raw_table_line
        if is_raw_table(table):
            coords = [(c.row(), c.column()) for c in cells]
            new_line = mutate_cells_style(raw_table_line(table), coords, align=code)
            self._replace_raw_table(table, new_line, coords[0])
            return True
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
        here = table.cellAt(cursor)
        row = here.row()
        empty = not any(b.text().strip() for cell in row_cells(table, row) for b in cell_blocks(cell))
        from .raw_table import is_raw_table, mutate_delete_row, mutate_insert_row, raw_table_line
        if is_raw_table(table):
            if empty and row == table.rows() - 1 and row > 0:
                new_line = mutate_delete_row(raw_table_line(table), row)
                new_table = self._replace_raw_table(table, new_line, (row - 1, 0))
                if new_table is not None:
                    cur = QTextCursor(self.document())
                    cur.setPosition(new_table.lastPosition() + 1)
                    self.setTextCursor(cur)
                return
            at = table.rows() if after_last else row + here.rowSpan()
            new_line = mutate_insert_row(raw_table_line(table), at, max(0, at - 1))
            self._replace_raw_table(table, new_line, (at, 0))
            return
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
            at = table.rows() if after_last else row + here.rowSpan()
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
        from .raw_table import is_raw_table, mutate_table_style, raw_table_line
        if is_raw_table(table):
            cell = table.cellAt(self.textCursor())
            focus = (cell.row(), cell.column()) if cell.isValid() else (0, 0)
            new_line = mutate_table_style(raw_table_line(table), col_widths=widths)
            self._replace_raw_table(table, new_line, focus)
            return True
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
            from .raw_table import is_raw_table, mutate_insert_row, raw_table_line
            if is_raw_table(table):
                new_line = mutate_insert_row(raw_table_line(table), table.rows(), table.rows() - 1)
                self._replace_raw_table(table, new_line, (table.rows(), 0))
                return
            self.new_table_row(after_last=True)
            return
        target = cells[at]
        cursor.setPosition(target.firstPosition())
        cursor.setPosition(target.lastPosition(), QTextCursor.MoveMode.KeepAnchor)  # como Word: su texto, elegido
        self.setTextCursor(cursor)
