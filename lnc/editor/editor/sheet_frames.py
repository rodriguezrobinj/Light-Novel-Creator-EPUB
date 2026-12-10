"""Edición de bloques de recuadro completos en la hoja Qt (FrameMixin)."""

from PySide6.QtGui import QTextBlockFormat, QTextCursor
from PySide6.QtWidgets import QApplication

from lnc.motor import convert

from .document import (
    _canonical,
    _plain_lines,
    frame_format,
    insert_lines,
    objects_of,
    original_of,
    source_of,
)
from .formats import (
    CANON,
    CENTERED,
    FRAMED,
    FRAME_BORDER,
    FRAME_KIND,
    FRAME_PAD,
    HEADING,
    ORIGINAL,
    RIGHTED,
    SPACE,
    _plain_format,
)
from .table_doc import row_sources, set_row_sources, shield_tags, table_margins, table_of


def _frame_key(block):
    """(tipo, borde) del recuadro de block, o None si no pertenece a uno."""
    if not block.isValid():
        return None
    bf = block.blockFormat()
    return (bf.property(FRAME_KIND) or "", bf.property(FRAME_BORDER) or "") if bf.property(FRAMED) else None


def _split_kv(line):
    """Parte line en (clave, valor) por el primer «: » o «:» final fuera de etiquetas; None si no encaja."""
    pos, split_at, skip = 0, None, 0
    for m in convert.TAGS.finditer(line):
        chunk = line[pos:m.start()]
        idx = chunk.find(": ")
        if idx >= 0:
            split_at, skip = pos + idx, 2
            break
        if chunk.endswith(":") and not convert.TAGS.sub("", line[m.end():]).strip():
            split_at, skip = m.start() - 1, 1
            break
        pos = m.end()
    if split_at is None:
        tail = line[pos:]
        idx = tail.find(": ")
        if idx >= 0:
            split_at, skip = pos + idx, 2
        elif tail.endswith(":"):
            split_at, skip = len(line) - 1, 1
    if split_at is None:
        return None
    key, val = line[:split_at].strip(), line[split_at + skip:].strip()
    opened = convert._unclosed(key)
    if opened:  # si «: » cayó dentro de una etiqueta abierta, se cierra en la clave y se reabre en el valor
        key = key + "".join(f"</{name}>" for name, _ in reversed(opened))
        val = "".join(whole for _, whole in opened) + val
    plain_key = convert.TAGS.sub("", key).strip()
    if not plain_key or len(plain_key) > 40:
        return None
    return key, val


class FrameMixin:
    """Lee, inserta, sustituye y abandona recuadros completos en la hoja Qt."""

    def refit_frames(self, blocks, join=False):
        """Márgenes de borde (arriba el del primero, abajo el del último) de los párrafos en recuadro de blocks y de
        sus vecinos, según con quién comparten recuadro ahora. Lo que cambia uno (Intro, quitar o poner un recuadro,
        un título, una lista) cambia el principio o el final del de al lado: sin esto el borde se pegaba al párrafo
        siguiente o quedaba un hueco dentro. join=True lo suma al último paso de deshacer (tras una tecla)."""
        near, tables, seen_tables = {}, [], set()
        for b in blocks:
            for nb in (b.previous(), b, b.next()):
                if nb.isValid():
                    near[nb.blockNumber()] = nb
                    tbl = table_of(nb)
                    if tbl is not None and tbl.firstPosition() not in seen_tables:
                        seen_tables.add(tbl.firstPosition())
                        tables.append(tbl)
        changes = []
        for b in near.values():
            key = _frame_key(b)
            if key is None:
                continue
            f = frame_format(QTextBlockFormat(b.blockFormat()), _frame_key(b.previous()) != key,
                             _frame_key(b.next()) != key, sub=b.blockFormat().leftMargin() > FRAME_PAD)
            if f != b.blockFormat():
                changes.append((b, f))
        table_changes = []
        for tbl in tables:
            top_m, bottom_m = table_margins(tbl)
            tf = tbl.format()
            if tf.topMargin() != top_m or tf.bottomMargin() != bottom_m:
                tf.setTopMargin(top_m)
                tf.setBottomMargin(bottom_m)
                table_changes.append((tbl, tf))
        if not changes and not table_changes:
            return
        cursor = QTextCursor(self.document())
        if join:
            cursor.joinPreviousEditBlock()
        else:
            cursor.beginEditBlock()
        for b, f in changes:
            cursor.setPosition(b.position())
            cursor.setBlockFormat(f)
        for tbl, tf in table_changes:
            tbl.setFormat(tf)
        cursor.endEditBlock()
        for b, _ in changes:
            self.look.rehighlightBlock(b)
        self.viewport().update()

    def selected_paragraphs(self):
        """(primero, último, líneas, lados) de los párrafos normales que toca la selección, para meterlos en un
        recuadro con el diálogo; None sin selección o si toca un recuadro, una tabla, un título o una ilustración."""
        cursor = self.textCursor()
        if not cursor.hasSelection():
            return None
        doc = self.document()
        first, last = doc.findBlock(cursor.selectionStart()), doc.findBlock(cursor.selectionEnd())
        if last != first and cursor.selectionEnd() == last.position():
            last = last.previous()  # selección hasta el principio del de debajo: ese no va
        blocks, block = [], first
        while block.isValid():
            bf = block.blockFormat()
            if (bf.property(FRAMED) or bf.property(HEADING) or table_of(block) is not None
                    or objects_of(block) or block.textList() is not None):
                return None
            blocks.append(block)
            if block == last:
                break
            block = block.next()
        kept = [b for b in blocks if b.text().strip()]
        if not kept:
            return None
        while not blocks[0].text().strip():  # los vacíos de los extremos se quedan fuera
            blocks.pop(0)
        while not blocks[-1].text().strip():
            blocks.pop()
        lines = [" ".join(_plain_lines(b, bare=True)) for b in kept]
        sides = ["center" if b.blockFormat().property(CENTERED) else "right" if b.blockFormat().property(RIGHTED)
                 else "" for b in kept]
        return blocks[0], blocks[-1], lines, sides

    def frame_at(self, block=None):
        """(primer_bloque, último_bloque, líneas, kind, border, sides) del recuadro de block o el cursor; None si no."""
        here = block if block is not None else self.textCursor().block()
        key = _frame_key(here)
        if key is None:
            return None
        start = here
        while _frame_key(start.previous()) == key:
            start = start.previous()
        blocks = [start]
        while _frame_key(blocks[-1].next()) == key:
            blocks.append(blocks[-1].next())
        lines, sides = [], []
        for b in blocks:
            bf = b.blockFormat()
            lines.append(" ".join(_plain_lines(b, bare=True)))
            sides.append("center" if bf.property(CENTERED) else "right" if bf.property(RIGHTED) else "")
        return blocks[0], blocks[-1], lines, key[0], key[1], sides

    def set_frame_box(self, lines, kind="", border="", sides=None, replace=None, sources=None):
        """Inserta un recuadro tras el párrafo del cursor o sustituye los párrafos replace=(primero, último),
        conservando los orígenes por posición. Todo en un solo paso de deshacer."""
        kind = kind if kind in convert.BOX_KINDS else ""
        border = convert.frame_style(border or "")  # borde y colores
        raw_lines = list(lines or ())
        if sides is None:
            side_list = [""] * len(raw_lines)
        elif isinstance(sides, str):
            fixed = sides if sides in ("center", "right") else ""
            side_list = [fixed] * len(raw_lines)
        else:
            side_list = [s if s in ("center", "right") else "" for s in sides]
        clean = [(str(text).strip(), side_list[i] if i < len(side_list) else "")
                 for i, text in enumerate(raw_lines) if str(text).strip()]
        if not clean:
            QApplication.beep()
            return
        prefixed = [convert.align_prefix(convert.frame_align(side, kind, border)) + text for text, side in clean]
        doc = self.document()
        cursor = QTextCursor(doc)
        cursor.beginEditBlock()
        try:
            old_originals = []
            if replace is not None:
                first, last = replace
                old_blocks, cur_b = [], first
                while cur_b.isValid():
                    old_blocks.append(cur_b)
                    if cur_b == last:
                        break
                    cur_b = cur_b.next()
                old_sources = [source_of(b) for b in old_blocks]
                old_originals = [original_of(b) for b in old_blocks]
                fallback = next((k for k in reversed(old_sources) if k is not None), self.current_source(first))
                pairs = [(old_sources[i] if i < len(old_sources) else fallback, line) for i, line in enumerate(prefixed)]
                cursor.setPosition(first.position())
                cursor.setPosition(last.position() + last.length() - 1, QTextCursor.MoveMode.KeepAnchor)
                cursor.removeSelectedText()
                if cursor.block().textList() is not None:
                    cursor.block().textList().remove(cursor.block())
                cursor.setBlockFormat(QTextBlockFormat())
                start_num = cursor.block().blockNumber()
            else:
                cur = self.textCursor()
                block = cur.block()
                table = table_of(block)
                if table is not None:
                    cursor.setPosition(table.lastPosition() + 1)
                    block = cursor.block()
                else:
                    cursor.setPosition(block.position())
                k = self.current_source(block)
                pairs = [(sources[i] if sources and i < len(sources) else k, line) for i, line in enumerate(prefixed)]
                if block.text().strip() or table is not None:
                    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
                    f = QTextBlockFormat()
                    f.setBottomMargin(SPACE)
                    f.setObjectIndex(-1)
                    cursor.insertBlock(f, _plain_format())
                start_num = cursor.block().blockNumber()
            insert_lines(cursor, pairs, self.pictures, color=self.color)
            end_num = cursor.block().blockNumber()
            inserted = [doc.findBlockByNumber(n) for n in range(start_num, end_num + 1)]
            # Reponer ORIGINAL y CANON por posición para que lo no cambiado siga volcando su línea original
            for i, b in enumerate(inserted):
                if i < len(old_originals) and old_originals[i] is not None:
                    f = b.blockFormat()
                    f.setProperty(ORIGINAL, old_originals[i])
                    f.setProperty(CANON, _canonical(old_originals[i]))
                    cursor.setPosition(b.position())
                    cursor.setBlockFormat(f)
            # Ajustar márgenes de los extremos y vecinos si pasan a compartir o separar recuadro
            self.refit_frames(inserted)
        finally:
            cursor.endEditBlock()
        place = QTextCursor(inserted[0])
        self.setTextCursor(place)
        self.viewport().update()

    def set_frame_kind(self, kind):
        """Cambia el tipo de todo el recuadro del cursor conservando su borde, en un solo paso de deshacer."""
        found = self.frame_at()
        if not found:
            self.set_frame(kind)
            return
        if found[3] == (kind or ""):
            return
        cur = QTextCursor(self.textCursor())
        first, last = found[:2]
        sel = QTextCursor(self.document())
        sel.setPosition(first.position())
        sel.setPosition(last.position() + last.length() - 1, QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(sel)
        self.set_frame(kind)
        self.setTextCursor(cur)

    def unframe_box(self, replace=None):
        """Saca del recuadro todos los párrafos del recuadro actual (o replace) conservando el texto; un deshacer."""
        if replace is not None:
            first, last = replace
        else:
            found = self.frame_at()
            if not found:
                QApplication.beep()
                return
            first, last = found[:2]
        sel = QTextCursor(self.document())
        sel.setPosition(first.position())
        sel.setPosition(last.position() + last.length() - 1, QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(sel)
        self.set_frame(None)
        self.setTextCursor(QTextCursor(first))

    def exit_frame(self):
        """Inserta un párrafo normal vacío debajo del recuadro del cursor y sitúa el cursor allí; un deshacer."""
        found = self.frame_at()
        if not found:
            QApplication.beep()
            return
        cursor = QTextCursor(found[1])
        cursor.beginEditBlock()
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        f = QTextBlockFormat()
        f.setBottomMargin(SPACE)
        f.setObjectIndex(-1)
        cursor.insertBlock(f, _plain_format())
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self.look.rehighlightBlock(cursor.block())
        self.viewport().update()

    def frame_to_table(self):
        """Convierte el recuadro del cursor en una tabla (por «|», clave-valor o 1 columna) en un solo deshacer."""
        found = self.frame_at()
        if not found:
            QApplication.beep()
            return
        first, last, raw_lines, kind, _, _ = found
        lines = [shield_tags(text.strip()) for text in raw_lines if text.strip()]  # un «|» de un href no parte
        if not lines:
            QApplication.beep()
            return
        n = len(lines)
        piped = ["|" in convert.TAGS.sub("", text) for text in lines]
        kvs = [_split_kv(text) for text in lines]
        if 3 * sum(piped) >= 2 * n:
            split_rows = [convert.table_cells(text) if has else None for text, has in zip(lines, piped)]
            cols = max(len(r) for r in split_rows if r is not None)
            rows_data = [r + [""] * (cols - len(r)) if r is not None else [text]
                         for text, r in zip(lines, split_rows)]
            spans = [[1] * cols if r is not None else [cols] for r in split_rows]
        elif 3 * sum(kv is not None for kv in kvs) >= 2 * n:
            rows_data = [[kv[0], kv[1]] if kv is not None else [text] for text, kv in zip(lines, kvs)]
            spans = [[1, 1] if kv is not None else [2] for kv in kvs]
        else:
            rows_data = [[text] for text in lines]
            spans = [[1] for _ in lines]
        options = ["juego"] if kind == "juego" else []
        old_blocks, cur_b = [], first
        while cur_b.isValid():
            old_blocks.append(cur_b)
            if cur_b == last:
                break
            cur_b = cur_b.next()
        # Conservar el origen de cada párrafo en su fila para no perder la página del PDF ni disparar relink al deshacer
        old_sources = [source_of(b) for b in old_blocks if " ".join(_plain_lines(b, bare=True)).strip()]
        prev = first.previous()
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        try:
            if prev.isValid() and table_of(prev) is None:
                edit.setPosition(prev.position() + prev.length() - 1)
                edit.setPosition(last.position() + last.length() - 1, QTextCursor.MoveMode.KeepAnchor)
                edit.removeSelectedText()
            else:
                edit.setPosition(first.position())
                edit.setPosition(last.position() + last.length() - 1, QTextCursor.MoveMode.KeepAnchor)
                edit.removeSelectedText()
                edit.setBlockFormat(QTextBlockFormat())
            self.setTextCursor(edit)
            self.set_table(rows_data, head=False, options=options, spans=spans)
        finally:
            edit.endEditBlock()
        # Con el bloque abierto Qt aún no ve la tabla nueva: los orígenes van después, en el mismo paso de deshacer.
        # Sin ellos las filas heredaban el del párrafo de arriba y, al deshacer, relink rehacía orígenes y vaciaba el rehacer
        table = table_of(self.textCursor().block())
        if table is not None and old_sources:
            fallback = next((k for k in reversed(old_sources) if k is not None), None)
            edit.joinPreviousEditBlock()
            set_row_sources(table, [old_sources[i] if i < len(old_sources) else fallback for i in range(len(rows_data))])
            edit.endEditBlock()
        self.viewport().update()

    def table_to_frame(self):
        """Convierte la tabla del cursor en un recuadro («: » con 2 columnas, « | » con más) en un solo deshacer."""
        tbl = self.table_at()
        if not tbl:
            QApplication.beep()
            return
        first, _, rows_data, _, options, _, _, _, _ = tbl
        table = table_of(first)
        cols = table.columns() if table is not None else 1
        src_rows = row_sources(table) if table is not None else []
        lines, line_sources = [], []
        for idx, row in enumerate(rows_data):
            cells = [cell.strip() for cell in row if cell.strip()]
            if not cells:
                continue
            if len(cells) == 1 or cols == 1:
                lines.append(cells[0])
            elif cols == 2:
                lines.append(": ".join(cells))
            else:
                lines.append(" | ".join(cells))
            line_sources.append(src_rows[idx] if idx < len(src_rows) else None)
        if not lines:
            QApplication.beep()
            return
        kind = "juego" if "juego" in options else ""
        doc = self.document()
        after = QTextCursor(doc)
        after.setPosition(table.lastPosition() + 1)
        had_after = bool(after.block().text())
        edit = QTextCursor(doc)
        edit.beginEditBlock()
        try:
            self.delete_table()
            if had_after:
                # delete_table deja el cursor en el párrafo de detrás: volver al de delante para insertar en su sitio
                cur = self.textCursor()
                before = cur.block().previous()
                if before.isValid():
                    self.setTextCursor(QTextCursor(before))
            self.set_frame_box(lines, kind=kind, sources=line_sources)
        finally:
            edit.endEditBlock()
        self.viewport().update()
