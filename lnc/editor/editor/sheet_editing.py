"""Edición y búsqueda en el texto de la hoja."""

import difflib
import re

from PySide6.QtCore import QRegularExpression, Qt
from PySide6.QtGui import QTextBlockFormat, QTextCursor, QTextDocument
from PySide6.QtWidgets import QApplication

from lnc.motor import convert
from lnc.qt.qtk import u16

from .document import (
    _is_text,
    _strip,
    align_format,
    align_of,
    block_lines,
    compared,
    frame_format,
    insert_lines,
    is_heading_line,
    list_style,
    objects_of,
    original_of,
    shape_format,
    side_of,
    source_of,
    unframe_format,
    validate_line,
)
from .table_doc import block_rows, row_sources, set_row_sources, table_of
from .formats import (
    BOOK_LOOK,
    CANON,
    FRAMED,
    FRAME_BORDER,
    FRAME_KIND,
    HEADING,
    LEVEL,
    LISTS,
    OPENING,
    ORIGINAL,
    SOURCE,
    SPACE,
    _plain_format,
    paragraph_look,
)


class EditingMixin:
    """Edita bloques y busca o reemplaza texto."""

    def goto_source(self, k):
        """Cursor al principio del párrafo que viene del bloque k (si está)."""
        block = self.document().firstBlock()
        while block.isValid():
            if source_of(block) == k:
                cursor = self.textCursor()
                cursor.setPosition(block.position())
                self.setTextCursor(cursor)
                return True
            block = block.next()
        return False

    def current_sources(self):
        """Bloques del libro que hay en el párrafo del cursor: el suyo y los siguientes que se le unieron (ya sin
        párrafo propio y con su texto dentro de este). Uno borrado no cuenta. Vacía si no tiene origen."""
        k, block = self.current_source(), self.textCursor().block()
        lines = dict(self.origins.get(self.document(), ()))
        order = [j for j, _ in self.origins.get(self.document(), ())]
        if k is None or source_of(block) != k or k not in order:
            return [k] if k is not None else []
        present, other = set(), self.document().firstBlock()
        while other.isValid():
            present.add(source_of(other))
            other = other.next()
        here, found = block.text(), [k]
        for j in order[order.index(k) + 1:]:
            if j in present:
                break
            start = _strip(convert.TAGS.sub("", lines[j])).strip()[:25]
            if start and start in here:
                found.append(j)
        return found

    def current_source(self, block=None):
        """Bloque del libro del párrafo del cursor (o de block) o, en uno nuevo sin origen, el del anterior que lo
        tenga."""
        block = self.textCursor().block() if block is None else block
        while block.isValid():
            k = source_of(block)
            if k is not None:
                return k
            block = block.previous()
        return None

    def objects(self):
        found, block = set(), self.document().firstBlock()
        while block.isValid():
            found.update(objects_of(block))
            block = block.next()
        return found

    def paragraphs(self):
        """(párrafos de texto, número del párrafo del cursor o None, palabras): para la barra de estado."""
        count, current, words, here = 0, None, 0, self.textCursor().block()
        block = self.document().firstBlock()
        while block.isValid():
            if _is_text(block):
                count += 1
                words += convert.word_count(block.text())
                if block == here:
                    current = count
            block = block.next()
        return count, current, words

    def misspelled(self):
        found, block = [], self.document().firstBlock()
        while block.isValid() and self.look.unknown:
            found += [m.group(0) for m in self.look.matches(block.text())]
            block = block.next()
        return found

    def _step(self, run):
        """Deshacer o rehacer, y el cursor a lo que cambió si quedó fuera: Qt no lo mueve con un paso de set_text
        (el historial de otras veces, la vista de código), y el primer Ctrl+Z tras reabrir el editor cambiaba
        un párrafo sin que se viera."""
        spans, doc = [], self.document()

        def seen(pos, removed, added):
            spans.append((pos, max(pos, pos + added - 1)))  # sin el salto de párrafo del final
        doc.contentsChange.connect(seen)
        try:
            run()
        finally:
            doc.contentsChange.disconnect(seen)
        for a, b in spans:
            block = doc.findBlock(a)
            while block.isValid() and block.position() <= b:
                self.look.rehighlightBlock(block)
                block = block.next()
        at = self.textCursor().position()
        if spans and not any(a <= at <= b for a, b in spans):
            cursor = self.textCursor()
            cursor.setPosition(min(max(b for _, b in spans), doc.characterCount() - 1))
            self.setTextCursor(cursor)
            self.ensureCursorVisible()

    def _relevel(self, levels):
        """El tipo de cada título según levels {bloque: tipo}, en el último paso del deshacer: con el texto igual,
        set_text no rehacía nada y un título que una versión de antes no tenía se quedaba sin su tipo (al aceptar
        pasaba de Subtítulo a Capítulo)."""
        cursor, block = None, self.document().firstBlock()
        while block.isValid():
            f = block.blockFormat()
            want = levels.get(source_of(block))
            if f.property(HEADING) and want and f.property(LEVEL) != want:
                if cursor is None:
                    cursor = QTextCursor(self.document())
                    cursor.joinPreviousEditBlock()
                f.setProperty(LEVEL, want)
                cursor.setPosition(block.position())
                cursor.setBlockFormat(f)
            block = block.next()
        if cursor is not None:
            cursor.endEditBlock()

    def set_text(self, text, sources=None, levels=None):
        """Pone text (como dump) en la hoja, en un solo deshacer: lo que vuelve de la vista de código. Un párrafo
        igual que uno de antes sigue siendo de su bloque (su página) y, si es el cargado, recuerda su línea.
        sources: [(bloque, línea)] de text y levels sus títulos, como al cargar: la hoja entera queda de esos bloques
        (replay_history acaba en el texto del libro; versión a versión, un párrafo heredaba el bloque de otro y el
        panel enseñaba otro párrafo). False: la hoja ya tenía ese texto."""
        doc = self.document()
        lines = [line for line in text.split("\n\n") if line.strip()]
        old = self.all_lines()
        if lines == [line for group in old for line in group]:
            if levels:  # solo al reabrir (replay_history): recorrer la hoja en cada tecla del código tardaba
                self._relevel(levels)
            return False
        if sources is not None and [line.strip() for _, line in sources if line.strip()] != [x.strip() for x in lines]:
            sources = None  # no es ese texto
        src = [x for x in sources if x[1].strip()] if sources is not None else None
        # Solo los párrafos entre el primero y el último que cambian: rehacer la hoja entera tardaba medio
        # segundo en un capítulo largo, y la hoja web y el código la ponen al día en cada tecla. Con sources, los
        # de fuera solo cambian de bloque si no es el suyo: rehecha entera, el primer Ctrl+Z tras reabrir el editor
        # llevaba el cursor al final del capítulo
        n, a, i = len(old), 0, 0
        while a < n and lines[i:i + len(old[a])] == old[a]:
            i += len(old[a])
            a += 1
        b, j = n, len(lines)
        while b > a and j - len(old[b - 1]) >= i and lines[j - len(old[b - 1]):j] == old[b - 1]:
            j -= len(old[b - 1])
            b -= 1

        def tied(k):  # en una lista o un recuadro: depende de sus vecinos, se rehacen con él
            block = doc.findBlockByNumber(k)
            return block.textList() is not None or bool(block.blockFormat().property(FRAMED))
        # una tabla en el tramo o junto a él: se rehace entera con el párrafo de delante y el de detrás (rehecho
        # dentro de una celda, las filas nuevas se metían en ella). Antes, la hoja entera: lento en capítulos largos
        def wider():  # (primer, último + 1) bloque de la primera tabla que se sale del tramo; None si ninguna
            for k in range(max(a - 1, 0), min(b + 1, n)):
                table = table_of(doc.findBlockByNumber(k))
                if table is not None:
                    lo = max(doc.findBlock(table.firstPosition()).blockNumber() - 1, 0)
                    hi = min(doc.findBlock(table.lastPosition()).blockNumber() + 2, n)
                    if lo < a or hi > b:
                        return lo, hi
            return None
        bounds = (a, b)
        while bounds:  # listas y tablas a la vez: al crecer por una tabla, una lista vecina entraba a medias
            while a > bounds[0]:
                a -= 1
                i -= len(old[a])
            while b < bounds[1]:
                j += len(old[b])
                b += 1
            while b < n and (a == b or i == j or tied(b)):
                j += len(old[b])
                b += 1
            while a > 0 and (a == b or i == j or tied(a - 1)):
                a -= 1
                i -= len(old[a])
            bounds = wider()
        before, kept, last, block = [], {}, None, doc.findBlockByNumber(a)  # kept: tipo de los títulos de ahora
        for k in range(a - 1, -1, -1):  # el bloque del libro del párrafo de antes: lo heredan los nuevos
            last = source_of(doc.findBlockByNumber(k))
            if last is not None:
                break
        first = block.position()
        table_sources = {}
        for _ in range(b - a):
            current = [line for line in block_lines(block) if line.strip()]
            table = table_of(block)
            from .raw_table import is_raw_table
            if table is not None and current and not is_raw_table(table):
                _, rows = block_rows(block)
                if table not in table_sources:
                    table_sources[table] = row_sources(table)
                before.extend((table_sources[table][r], line) for r, line in zip(rows, current))
            else:
                before.extend((source_of(block), line) for line in current)
            if block.blockFormat().property(LEVEL):
                kept[source_of(block)] = block.blockFormat().property(LEVEL)
            end, block = block.position() + block.length() - 1, block.next()
        total, lines = len(lines), lines[i:j]
        pairs = []
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, [line for _, line in before], lines,
                                                          autojunk=False).get_opcodes():
            for m in range(j2 - j1):  # n no: es el número de grupos, lo usan los de fuera del tramo
                same = op == "equal" or (op == "replace" and i2 - i1 == j2 - j1)
                k = before[i1 + m][0] if same else last
                pairs.append((k, lines[j1 + m]))
                last = k if k is not None else last
        if src is not None:
            pairs = [(k, line) for (k, _), line in zip(src[i:j], lines)]
        # los de la carga (levels) mandan: un título quitado en una versión de antes volvía sin su tipo
        levels = {**kept, **(levels or {})} if src is not None else kept
        # y las de lo aceptado otras veces (replay_history): al deshacer hasta ellas se comparan con el principio
        loaded = {line for _, line in self.origins.get(doc, [])} | set(self.look.firsts)
        existing = {line for group in old for line in group} | loaded
        for _, line in pairs:
            if line not in existing:
                validate_line(line)
        cursor = QTextCursor(doc)
        cursor.beginEditBlock()
        try:
            if b > a:
                cursor.setPosition(first)
                cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
                cursor.removeSelectedText()
                if cursor.block().textList() is not None:  # quedó con el formato del último quitado (una lista):
                    cursor.block().textList().remove(cursor.block())  # una tabla delante la dejaba como punto
                    cursor.setBlockFormat(QTextBlockFormat())
            insert_lines(cursor, pairs, self.pictures, remember=True, color=self.color, levels=levels)
            last_inserted = cursor.block().blockNumber()
            block = doc.findBlockByNumber(a)
            while pairs and block.isValid() and block.blockNumber() <= last_inserted:
                f = block.blockFormat()
                if f.property(ORIGINAL) is not None and f.property(ORIGINAL) not in loaded:
                    f.clearProperty(ORIGINAL)
                    f.clearProperty(CANON)
                    cursor.setPosition(block.position())
                    cursor.setBlockFormat(f)
                block = block.next()
            if src is not None:  # los de fuera del tramo, del bloque de sources
                outside, at = [], 0
                for g in range(a):
                    end = at + len(old[g])
                    outside.append((doc.findBlockByNumber(g), src[at:end]))
                    at = end
                block, at = doc.lastBlock(), total
                for g in range(n - 1, b - 1, -1):
                    start = at - len(old[g])
                    outside.append((block, src[start:at]))
                    at = start
                    block = block.previous()
                outside_tables = {}
                for block, group in outside:
                    if not group:
                        continue
                    if table_of(block) is not None:
                        table, rows = block_rows(block)
                        if table not in outside_tables:
                            outside_tables[table] = row_sources(table)
                        for r, (k, _) in zip(rows, group):
                            outside_tables[table][r] = k
                        continue
                    k = group[0][0]
                    f = block.blockFormat()
                    if f.property(SOURCE) != k:
                        f.clearProperty(SOURCE) if k is None else f.setProperty(SOURCE, k)
                        cursor.setPosition(block.position())
                        cursor.setBlockFormat(f)
                for table, row_keys in outside_tables.items():
                    set_row_sources(table, row_keys)
        finally:
            cursor.endEditBlock()
        return True

    @staticmethod
    def _flags(backward=False, whole=False, case=False):
        flags = QTextDocument.FindFlag(0)
        for on, flag in ((backward, QTextDocument.FindFlag.FindBackward),
                         (whole, QTextDocument.FindFlag.FindWholeWords),
                         (case, QTextDocument.FindFlag.FindCaseSensitively)):
            if on:
                flags |= flag
        return flags

    def _find(self, term, cursor, backward=False, whole=False, case=False, regex=False):
        """document().find de term desde cursor. Con regex, term es una expresión regular (sintaxis de Python, que
        QRegularExpression entiende igual en lo común); una coincidencia vacía («a*») cuenta como no encontrada:
        reemplazarla no avanzaría."""
        doc = cursor.document() or self.document()  # el de cursor: también una copia (vista previa de Reemplazar)
        if not regex:
            return doc.find(term, cursor, EditingMixin._flags(backward, whole, case))  # también para el código
        # \w y \b con tildes, como re de Python («Ver todos», la hoja web): sin esto «canción» eran dos palabras
        unicode = QRegularExpression.PatternOption.UseUnicodePropertiesOption
        expr = QRegularExpression(rf"(?<!\w)(?:{term})(?!\w)" if whole else term,
                                  unicode if case else unicode | QRegularExpression.PatternOption.CaseInsensitiveOption)
        found = doc.find(expr, cursor, EditingMixin._flags(backward))
        while not found.isNull() and not found.hasSelection():  # vacía: la siguiente («a*» en «baaa» halla «aaa»)
            step = QTextCursor(found)
            if not step.movePosition(QTextCursor.MoveOperation.Left if backward else QTextCursor.MoveOperation.Right):
                return QTextCursor()
            found = doc.find(expr, step, EditingMixin._flags(backward))
        return QTextCursor() if found.isNull() else found

    @staticmethod
    def _replacement(term, new, cursor, case=False, regex=False):
        """Lo que va en lugar de lo elegido en cursor, o None si no es una aparición de term. Con regex, new admite
        \\1 o \\g<nombre> de los grupos, y la expresión se mira en su párrafo: suelto, «foo(?=bar)» no casaba con
        «foo» y Reemplazar no hacía nada aunque Buscar lo hallara."""
        selected = cursor.selectedText()
        if regex:
            block = cursor.document().findBlock(cursor.selectionStart())
            text, start = block.text(), cursor.selectionStart() - block.position()
            end = cursor.selectionEnd() - block.position()
            if block.length() != len(text) + 1:
                utf16 = text.encode("utf-16-le")
                start = len(utf16[:2 * start].decode("utf-16-le"))
                end = start + len(selected)
            pattern = re.compile(term, 0 if case else re.I)
            m = pattern.match(text, start)
            if not (m and m.end() == end):  # «a|ab» en «ab»: match se queda en «a»
                m = pattern.fullmatch(text, start, end)
            return m.expand(new) if m else None
        return new if (selected == term if case else selected.lower() == term.lower()) else None

    def find_next(self, term, backward=False, whole=False, case=False, regex=False):
        """Selecciona la siguiente aparición de term desde el cursor (whole: palabra completa; case: distingue
        mayúsculas; regex: expresión regular); False si no hay más en esta hoja."""
        found = self._find(term, self.textCursor(), backward, whole, case, regex)
        if found.isNull():
            return False
        self.setTextCursor(found)
        return True

    def replace_current(self, term, new, whole=False, case=False, regex=False):
        """Si la selección es term, la cambia por new (con su formato). True si cambió algo."""
        cursor = self.textCursor()
        text = self._replacement(term, new, cursor, case, regex) if cursor.hasSelection() else None
        if text is None:
            return False
        cursor.beginEditBlock()
        cursor.insertText(text, cursor.charFormat())
        cursor.endEditBlock()
        return True

    def matches(self, term, new, whole=False, case=False, regex=False, doc=None):
        """Las apariciones de term en la hoja (o en doc, una copia), sin cambiar nada: [(n.º de párrafo, n.º de la
        aparición en él, texto del párrafo, inicio, fin, reemplazo)], en posiciones de Qt dentro del párrafo. Con re
        de Python párrafo a párrafo, como «Ver todos» y la hoja web: document().find una a una tardaba 0,4 s en 600."""
        doc = doc or self.document()
        raw = term if regex else re.escape(term)
        pattern = re.compile(rf"(?<!\w)(?:{raw})(?!\w)" if whole else raw, 0 if case else re.I)
        hits, block = [], doc.firstBlock()
        while block.isValid():
            text, n = block.text(), 0
            for m in pattern.finditer(text):
                if m.end() > m.start():  # una vacía («a*») no se reemplaza: no avanzaría
                    hits.append((block.blockNumber(), n, text, u16(text, m.start()), u16(text, m.end()),
                                 m.expand(new) if regex else new))
                    n += 1
            block = block.next()
        return hits

    @staticmethod
    def apply_matches(doc, hits):
        """Cambia hits (de matches) en doc, de la última a la primera: un cambio no mueve las que van antes."""
        for number, _, _, start, end, text in sorted(hits, key=lambda h: (h[0], h[3]), reverse=True):
            at = doc.findBlockByNumber(number).position()
            cursor = QTextCursor(doc)
            cursor.setPosition(at + start)
            cursor.setPosition(at + end, QTextCursor.MoveMode.KeepAnchor)
            cursor.insertText(text, cursor.charFormat())

    def replace_all(self, term, new, whole=False, case=False, regex=False, choose=None):
        """Cambia las apariciones de term en la hoja, en un solo paso de deshacer. Devuelve cuántas. Se hallan todas
        antes de cambiar ninguna: «(?<!X)foo» en «foofoo» cambia las dos, como las muestra Buscar. choose(hits) ->
        las que se cambian (la vista previa de Reemplazar todo); sin él, todas."""
        hits = self.matches(term, new, whole, case, regex)
        hits = choose(hits) if choose else hits
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        self.apply_matches(self.document(), hits)
        edit.endEditBlock()
        return len(hits)

    def join_next(self):
        """Une el párrafo del cursor con el siguiente, con un espacio entre los dos: arregla un párrafo partido
        por un salto de página. No une títulos ni ilustraciones."""
        cursor = self.textCursor()
        block = cursor.block()
        following = block.next()
        if not following.isValid() or not _is_text(block) or not _is_text(following):
            QApplication.beep()
            return
        doc = self.document()
        cursor.beginEditBlock()
        cursor.setPosition(block.position() + block.length() - 1)
        cursor.deleteChar()  # el salto entre los dos: el siguiente pasa a este párrafo
        while doc.characterAt(cursor.position() - 1) == " ":
            cursor.deletePreviousChar()
        while doc.characterAt(cursor.position()) == " ":
            cursor.deleteChar()
        cursor.insertText(" ", _plain_format())
        cursor.endEditBlock()
        self.setTextCursor(cursor)

    def split_here(self):
        """Enter: parte el párrafo; el nuevo hereda su origen (el PDF sigue mostrando su página)."""
        cursor = self.textCursor()
        if table_of(cursor.block()) is not None and not cursor.hasSelection():
            self.new_table_row()
            return
        cursor.beginEditBlock()
        if cursor.block().textList() is not None and not cursor.block().text().strip():
            f = cursor.blockFormat()  # Intro en un elemento vacío sale de la lista, como en Word
            f.setObjectIndex(-1)
            cursor.setBlockFormat(f)
        else:
            cursor.insertBlock()
        cursor.endEditBlock()
        self.setTextCursor(cursor)

    def insert_break(self):
        """Separador de escena escrito, como párrafo propio tras el del cursor."""
        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        insert_lines(cursor, [(source_of(cursor.block()), "* * *")], self.pictures, color=self.color)
        cursor.endEditBlock()
        self.setTextCursor(cursor)

    def selected_lines(self):
        """Líneas de section_text de los párrafos elegidos (con sus etiquetas); vacía si no hay selección."""
        cursor = self.textCursor()
        if not cursor.hasSelection():
            return []
        doc = self.document()
        start, end = cursor.selectionStart(), cursor.selectionEnd()
        first, last = doc.findBlock(start), doc.findBlock(end)
        if last != first and end == last.position():
            last = last.previous()
        lines, block = [], first
        while block.isValid():
            lines.extend(line for line in block_lines(block) if line.strip())
            if block == last:
                break
            block = block.next()
        return lines

    def insert_snippet(self, lines):
        """Inserta las líneas de section_text de un fragmento tras el párrafo del cursor como párrafos nuevos (sin
        copiar SOURCE del vecino para conservar «Volver al original» y evitar reasignaciones de página), en un solo
        paso de deshacer. True si insertó algo."""
        clean = [line for line in (lines or ()) if isinstance(line, str) and line.strip()]
        if not clean:
            return False
        cursor = self.textCursor()
        cursor.beginEditBlock()
        try:
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            f = QTextBlockFormat()
            f.setBottomMargin(SPACE)
            f.setObjectIndex(-1)  # fuera de una lista anterior
            cursor.insertBlock(f, _plain_format())
            first_block = cursor.block()
            insert_lines(cursor, [(None, line) for line in clean], self.pictures, color=self.color)
            last_block = cursor.block()
        finally:
            cursor.endEditBlock()
        self.setTextCursor(cursor)
        blk = first_block
        while blk.isValid():
            self.look.rehighlightBlock(blk)
            if blk == last_block:
                break
            blk = blk.next()
        return True

    def insert_hidden_title(self, text):
        """Título de capítulo que no se ve en el EPUB (sí en el índice), antes del párrafo del cursor: un capítulo de
        solo una ilustración («Contenido») con su nombre. Un deshacer."""
        block = self.textCursor().block()
        cursor = QTextCursor(block)
        cursor.beginEditBlock()
        # el párrafo de ahora pasa entero (con su formato, su línea original) al de abajo; el de arriba es el título
        cursor.insertBlock(block.blockFormat(), cursor.charFormat())
        cursor.movePosition(QTextCursor.MoveOperation.PreviousBlock)
        insert_lines(cursor, [(None, convert.HIDDEN_TITLE + text)], self.pictures, color=self.color)
        f = cursor.blockFormat()
        f.setProperty(LEVEL, "Capítulo")
        cursor.setBlockFormat(f)
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self.look.rehighlightBlock(cursor.block())

    def insert_picture(self, data):
        """Imagen nueva (JPEG) como párrafo propio tras el del cursor. Se guarda en IMAGES con el nombre de su
        contenido y va como [Imagen nombre]: al aceptar, edit_section la vuelve ilustración del libro."""
        name = self.store_picture(data)
        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        insert_lines(cursor, [(self.current_source(cursor.block()), f"[Imagen {name}]")], self.pictures,
                     color=self.color)
        cursor.endEditBlock()
        self.setTextCursor(cursor)

    # Símbolos y tipografía
    def insert_symbol(self, text):
        """Inserta text en el cursor (en lugar de lo elegido), con el formato de ahí: un paso de deshacer."""
        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.insertText(text)
        cursor.endEditBlock()
        self.setTextCursor(cursor)

    def wrap(self, opening, closing):
        """Envuelve lo elegido en opening…closing («», ¿?, ¡!); sin selección, pone los dos con el cursor en
        medio para escribir dentro."""
        cursor = self.textCursor()
        start, end = cursor.selectionStart(), cursor.selectionEnd()
        cursor.beginEditBlock()
        cursor.setPosition(end)
        cursor.insertText(closing)
        cursor.setPosition(start)
        cursor.insertText(opening)
        cursor.endEditBlock()
        cursor.setPosition(start + len(opening))
        if end > start:
            cursor.setPosition(end + len(opening), QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cursor)

    # Cambios frente a lo cargado
    def changed_blocks(self):
        """Párrafos con texto distinto del cargado, o nuevos (sin línea original). Cada párrafo recuerda la
        respuesta hasta que se toca: compararlos todos en cada pausa al escribir tardaba medio segundo."""
        known = self.known.get(self.document(), {})
        found, block = [], self.document().firstBlock()
        while block.isValid():
            seen = known.get(block.fragmentIndex())
            if seen is None or seen[0] != block.revision():
                lines = [line for line in block_lines(block) if line.strip()]
                original = compared(block, self.look.firsts)
                seen = known[block.fragmentIndex()] = (block.revision(),
                                                       bool(lines and (original is None or lines != [original])))
            if seen[1]:
                found.append(block)
            block = block.next()
        return found

    def can_restore(self, block, loaded):
        """¿Se puede devolver el párrafo a su línea original? No si se partió (otro párrafo tiene su origen) o
        se le unió el siguiente (el origen que lo seguía ya no está). loaded: orígenes cargados, en orden."""
        f = block.blockFormat()
        k = f.property(SOURCE)
        if f.property(ORIGINAL) is None or k is None or objects_of(block) or block not in self.changed_blocks():
            return False
        sources, other = [], self.document().firstBlock()
        while other.isValid():
            sources.append(source_of(other))
            other = other.next()
        if sources.count(k) != 1:
            return False
        later = loaded[loaded.index(k) + 1:] if k in loaded else []
        return not later or later[0] in sources

    def restore(self, block):
        """Devuelve el párrafo a su línea original (título, centrado y texto): un paso de deshacer."""
        original = original_of(block)
        heading, align = is_heading_line(original), align_of(original)
        framed = align.startswith("frame")
        opened = convert.OPENING.match(original)
        cursor = QTextCursor(self.document())
        cursor.setPosition(block.position())
        cursor.beginEditBlock()
        f = block.blockFormat()
        if heading:
            f.setProperty(HEADING, True)
        else:
            f.clearProperty(HEADING)
            f.clearProperty(LEVEL)
        align_format(f, side_of(align))
        if opened:  # su etiqueta de entonces (estilo, alineación y sangría del libro)
            f.setProperty(OPENING, opened[0])
            f.setProperty(BOOK_LOOK, True)
            shape_format(f, paragraph_look(opened[0])[1])
        else:
            f.clearProperty(OPENING)
            f.clearProperty(BOOK_LOOK)
        if framed:
            kind, border = convert.box_kind(align), convert.box_border(align)

            def same_frame(other):
                bf = other.blockFormat()
                return bool(other.isValid() and bf.property(FRAMED)
                            and (bf.property(FRAME_KIND) or "", bf.property(FRAME_BORDER) or "") == (kind, border))

            frame_format(f, not same_frame(block.previous()), not same_frame(block.next()),
                         kind=kind, border=border)
        elif f.property(FRAMED):
            unframe_format(f)
        f.setObjectIndex(-1)
        cursor.setBlockFormat(f)
        self.refit_frames([block])
        if align.startswith("list-"):  # vuelve a su lista: la del vecino del mismo estilo o una nueva
            near = [n for n in (block.previous(), block.next()) if n.isValid() and list_style(n) == align[5:]]
            if near:
                near[0].textList().add(block)
            else:
                cursor.createList(LISTS[align[5:]])
        self._set_block_text(block, _strip(original))
        cursor.endEditBlock()
        self.look.rehighlightBlock(block)

    def block_of(self, k):
        """Párrafos (en orden) cuyo origen es el bloque k del libro."""
        found, block = [], self.document().firstBlock()
        while block.isValid():
            if source_of(block) == k:
                found.append(block)
            block = block.next()
        return found

    def replace_sources(self, start, end, text):
        """Cambia los párrafos de los bloques start..end-1 por text (líneas de section_text separadas por línea
        en blanco; vacío los quita): el arreglo de un aviso del informe. Un paso de deshacer. False si alguno
        de esos bloques no está en la hoja."""
        first = self.block_of(start)
        last = next((self.block_of(k) for k in range(end - 1, start - 1, -1) if self.block_of(k)), [])
        if not first or not last:
            return False
        first, last = first[0], last[-1]
        cursor = QTextCursor(self.document())
        cursor.beginEditBlock()
        lines = [line for line in text.split("\n\n") if line.strip()]
        if lines:
            cursor.setPosition(first.position())
            cursor.setPosition(last.position() + last.length() - 1, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
            insert_lines(cursor, [(start, line) for line in lines], self.pictures, color=self.color)
        else:  # quitar: también el salto de párrafo, para no dejar uno vacío
            following = last.next()
            if following.isValid():
                cursor.setPosition(first.position())
                cursor.setPosition(following.position(), QTextCursor.MoveMode.KeepAnchor)
            else:
                previous = first.previous()
                cursor.setPosition(previous.position() + previous.length() - 1 if previous.isValid()
                                   else first.position())
                cursor.setPosition(last.position() + last.length() - 1, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        return True

    def split_chapter(self, title):
        """Capítulo nuevo desde el cursor: parte el párrafo ahí (si está en medio) y pone antes del resto un
        título de tipo Capítulo. Un paso de deshacer. False en un título o una ilustración."""
        cursor = self.textCursor()
        block = cursor.block()
        if not title.strip() or block.blockFormat().property(HEADING) or objects_of(block):
            QApplication.beep()
            return False
        k = source_of(block)
        cursor.beginEditBlock()
        at_end = cursor.position() == block.position() + block.length() - 1 and block.text().strip()
        if at_end:  # tras el párrafo: el título va después
            cursor.insertBlock()
        else:
            cursor.insertBlock()  # el resto pasa a un párrafo nuevo; el título ocupa el sitio del corte
            cursor.movePosition(QTextCursor.MoveOperation.PreviousBlock)
            if cursor.block().text().strip():  # el cursor estaba en medio: hace falta un párrafo para el título
                cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
                cursor.insertBlock()
        f = QTextBlockFormat()
        f.setBottomMargin(SPACE)
        f.setTopMargin(SPACE * 2)
        if k is not None:
            f.setProperty(SOURCE, k)
        f.setProperty(HEADING, True)
        f.setProperty(LEVEL, "Capítulo")
        cursor.setBlockFormat(f)
        cursor.insertText(title.strip(), _plain_format())
        cursor.endEditBlock()
        self.setTextCursor(cursor)
        self.look.rehighlightBlock(cursor.block())
        return True

    def keep_objects_apart(self):
        """Una selección que acaba justo antes de una ilustración o un separador (o empieza justo tras él) se queda
        en el texto: al borrarla, cortarla o escribir encima se iba también el salto de párrafo y el texto se unía al
        párrafo del objeto (salía centrado con la imagen)."""
        cursor = self.textCursor()
        if not cursor.hasSelection():
            return
        doc = self.document()
        start, end = cursor.selectionStart(), cursor.selectionEnd()
        first, last = doc.findBlock(start), doc.findBlock(end)

        def lone(b):  # solo el objeto, sin texto
            return b.isValid() and bool(objects_of(b)) and not b.text().replace("￼", "").strip()
        if first != last and end == last.position() and lone(last) and not lone(last.previous()):
            end -= 1  # sin el salto de párrafo de antes del objeto
        if first != last and start == first.position() + first.length() - 1 and lone(first) and not lone(first.next()):
            start += 1  # ni el de después
        if (start, end) == (cursor.selectionStart(), cursor.selectionEnd()):
            return
        start, end = min(start, end), max(start, end)  # solo el salto elegido: queda vacía
        forward = cursor.anchor() <= cursor.position()
        cursor.setPosition(start if forward else end)
        cursor.setPosition(end if forward else start, QTextCursor.MoveMode.KeepAnchor)
        self.setTextCursor(cursor)

    def drop_object(self, block, back=True):
        """Quita la ilustración o el separador del párrafo block (solo él, sin unir los de alrededor), un deshacer; el
        cursor queda donde estaba la tecla: al principio del de después (Retroceso) o al final del de antes (Supr).
        También desde la hoja web, que unía los párrafos."""
        if not block.isValid() or not objects_of(block) or block.text().replace("￼", "").strip():
            return
        before, after = block.previous(), block.next()
        gone = QTextCursor(block)
        gone.beginEditBlock()
        if after.isValid():  # el objeto y el salto de párrafo que lo separa del de después
            gone.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
        elif before.isValid():  # el último: con el salto de antes
            gone.setPosition(before.position() + before.length() - 1)
            gone.setPosition(block.position() + block.length() - 1, QTextCursor.MoveMode.KeepAnchor)
        gone.removeSelectedText()
        gone.endEditBlock()
        if back or not before.isValid():
            gone.setPosition(gone.block().position())
        else:
            gone.setPosition(before.position() + before.length() - 1)
        self.setTextCursor(gone)

    def object_key(self, key):
        """Retroceso al principio de un párrafo tras una ilustración o un separador (o Supr al final de uno antes de
        él): quita el objeto entero, un deshacer. Desde el objeto hacia el texto, solo mueve el cursor. Antes el
        párrafo se unía al objeto: el texto salía centrado con la imagen y «Mostrar cambios» lo tachaba como quitado.
        True si lo hizo."""
        cursor = self.textCursor()
        if cursor.hasSelection():
            return False
        block, back = cursor.block(), key == Qt.Key.Key_Backspace
        edge = cursor.atBlockStart() if back else cursor.atBlockEnd()
        other = block.previous() if back else block.next()
        if not edge or not other.isValid():
            return False

        def lone(b):  # solo el objeto, sin texto
            return bool(objects_of(b)) and not b.text().replace("\ufffc", "").strip()
        if lone(other) and not objects_of(block):
            self.drop_object(other, back)
            return True
        if lone(block) and not objects_of(other):  # del objeto al texto de al lado: se va allí, sin unirlos
            cursor.setPosition(other.position() + (other.length() - 1 if back else 0))
            self.setTextCursor(cursor)
            return True
        return False
