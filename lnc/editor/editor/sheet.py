"""Hoja de edición Qt y resaltado del texto."""

import collections
import difflib
from pathlib import Path

import re

from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPalette,
    QPen,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
    QTextDocument,
    QTextFormat,
    QTextOption,
    QKeySequence,
)
from PySide6.QtWidgets import QApplication, QTextEdit, QToolTip

from lnc.motor import convert
from lnc.qt.qtk import u16

from .changes import (
    Changes,
    group_changes,
    mark_changes,
    object_boxes,
    original_group,
    paint_removed,
    removed_pieces,
    removed_tip,
    settle,
    watch_groups,
)
from .document import (
    DocumentMixin,
    _canonical,
    _matches,
    block_lines,
    compared,
    deleted_paragraphs,
    dump,
    format_spans,
    insert_lines,
    load,
    objects_of,
    plain_line,
    removed_text,
)
from .formats import (
    BOOK_LOOK,
    CANON,
    FONT_SIZE,
    FRAMED,
    FRAME_KIND,
    FRAME_PAD,
    HEADING,
    LEVEL,
    MIME,
    NOTE,
    OPENING,
    ORIGINAL,
    SIZES,
    TABLE_PAD,
    TABLE_ROW,
    VOID,
    VOID_CHAR,
    WHOLE,
)
from .objects import PictureMixin, _insert_object
from .sheet_editing import EditingMixin
from .sheet_formatting import FormattingMixin
from .sheet_painter import PainterMixin


REPAINT_BATCH = 40  # párrafos subrayados por tanda (Look._repaint)


class Look(QSyntaxHighlighter):
    """Aspecto que no se guarda: títulos grandes, notas en gris, separadores escritos y palabras desconocidas
    subrayadas. Solo pinta: no cambia el texto ni entra en deshacer."""

    def __init__(self, document):
        super().__init__(document)
        self.unknown = set()
        self.jobs = {"spell": 0, "changes": 0}  # tanda de repintado en curso de cada cosa (_repaint)
        self.tags = {}
        self.changes = None  # color con que se subraya lo puesto en cada párrafo cambiado; None: no se marca
        self.removed = None  # color de lo quitado, tachado en su sitio (theme.mark_colors)
        self.painting = False  # repintando: el documento avisa de un cambio que no lo es (Sheet.forget)
        self.firsts = {}  # compared: lo aceptado otras veces se sigue viendo como cambio al reabrir
        # Párrafos quitados enteros (deleted_paragraphs): baseline, las líneas con que se compara (las cargadas o,
        # con historial, las del principio); deleted, lo que devuelve deleted_paragraphs
        self.baseline, self.deleted, self.deleted_due = [], {}, False
        document.contentsChange.connect(self.deleted_later)
        watch_groups(self, original_group)

    def rehighlight(self):
        self.painting = True
        try:
            super().rehighlight()
        finally:
            self.painting = False

    def rehighlightBlock(self, block):
        self.painting = True
        try:
            super().rehighlightBlock(block)
        finally:
            self.painting = False

    def show_changes(self, color, removed=None, blocks=None):
        """«Mostrar cambios», como GitHub: fondo del color dado (None lo quita) en lo que se puso frente al original,
        y lo que se quitó tachado sobre fondo removed, donde estaba. blocks: solo esos párrafos (los cambiados, los
        de la vista primero), por tandas; repintar la hoja entera congelaba la ventana segundos."""
        self.changes = color
        self.removed = removed or self.removed
        old, self.deleted = self.deleted, self.deleted_now()
        if blocks is None:
            self.rehighlight()
            return
        doc = self.document()  # y los párrafos con quitados delante, los de antes y los de ahora
        anchors = [doc.findBlockByNumber(n) for n in old.keys() | self.deleted.keys()]
        self.jobs["changes"] += 1
        self._repaint("changes", self.jobs["changes"], list(blocks) + [b for b in anchors if b.isValid()])

    def deleted_now(self):
        return deleted_paragraphs(self.document(), self.baseline, self.firsts) if self.changes else {}

    def deleted_later(self, *_):
        """Tras cada cambio, una vez: los párrafos quitados se vuelven a buscar al acabar el cambio."""
        if self.changes and not self.deleted_due:
            self.deleted_due = True
            QTimer.singleShot(0, self, self.update_deleted)

    def update_deleted(self):
        """Repinta los párrafos cuyos quitados de delante cambiaron (borrar uno solo repinta el de al lado). Se mira lo
        que cada uno tiene pintado (Changes.deleted), no su número: al volver una ilustración con Ctrl+Z los números
        se corren y el párrafo de al lado seguía con ella tachada."""
        self.deleted_due = False
        self.deleted = self.deleted_now()
        block = self.document().firstBlock()
        while block.isValid():
            data = block.userData()
            painted = data.deleted if isinstance(data, Changes) else None
            if painted != self.deleted.get(block.blockNumber()):
                self.rehighlightBlock(block)
            block = block.next()

    def set_tags(self, tags):
        """Colores de theme.editor_tags del tema actual."""
        self.tags = tags
        self.rehighlight()

    def set_unknown(self, words, changed=None):
        """Palabras que se subrayan. changed: solo se repintan los párrafos con esas (las nuevas o las que dejan
        de estarlo); repintar la hoja entera tardaba 1 s en un capítulo largo. Un conjunto, no una expresión con
        todas: con un libro sin traducir son miles y la ventana se congelaba (Eminence 7)."""
        self.unknown = {w.lower() for w in words}
        if changed is None:
            self.rehighlight()
            return
        changed, blocks = {w.lower() for w in changed}, []
        block = self.document().firstBlock()
        while changed and block.isValid():
            if any(True for _ in _matches(block.text(), changed)):
                blocks.append(block)
            block = block.next()
        self.jobs["spell"] += 1
        self._repaint("spell", self.jobs["spell"], blocks)

    def _repaint(self, kind, job, blocks):
        """Repinta de REPAINT_BATCH en REPAINT_BATCH párrafos y deja respirar a la ventana entre tandas: los ~600
        de un capítulo sin traducir, de golpe, la congelaban 1 s. Una llamada nueva de lo mismo (kind) cancela esta."""
        if job != self.jobs[kind]:
            return
        settle(self.document())  # maquetada entera antes de tocar unos párrafos (ver Sheet.changeEvent)
        for block in blocks[:REPAINT_BATCH]:
            if block.isValid():  # borrado mientras tanto: ya no hay nada que pintar
                self.rehighlightBlock(block)
        if blocks[REPAINT_BATCH:]:
            QTimer.singleShot(0, self, lambda: self._repaint(kind, job, blocks[REPAINT_BATCH:]))  # sin hoja, no corre

    def matches(self, text):
        """Las palabras subrayadas de text, como re.Match."""
        return _matches(text, self.unknown)

    def color(self, tag):
        return QColor(self.tags.get(tag, {}).get("foreground", "#888888"))

    def highlightBlock(self, text):
        block = self.currentBlock()
        # setFormat cuenta en UTF-16 y text en caracteres: tras un emoji (dos posiciones) se subrayaba otra cosa
        wide = len(text.encode("utf-16-le")) != 2 * len(text)  # letra a letra en Python era 0,05 s por capítulo

        def at(i):
            return u16(text, i) if wide else i
        if block.blockFormat().property(HEADING) and not block.blockFormat().property(BOOK_LOOK):  # el libro manda
            f = QTextCharFormat()
            f.setFontWeight(QFont.Weight.DemiBold)  # seminegrita y sin subrayado: azul + subrayado parece enlace
            f.setFontUnderline(False)
            # Capítulo grande; subtítulo un punto menor, como Título 1 y Título 2 en Word
            subtitle = block.blockFormat().property(LEVEL) not in (None, "Capítulo")
            f.setProperty(QTextFormat.Property.FontSizeAdjustment, 1 if subtitle else 2)
            f.setForeground(self.color("subheading" if subtitle else "heading"))  # el tamaño solo no los distinguía
            self.setFormat(0, at(len(text)), f)
        elif text.strip() and convert.SCENE_BREAK.fullmatch(text.strip()):
            f = QTextCharFormat()
            f.setForeground(self.color("scene"))
            self.setFormat(0, at(len(text)), f)
        for m in NOTE.finditer(text):
            f = QTextCharFormat()
            f.setForeground(self.color("mark"))
            self.setFormat(at(m.start()), at(m.end()) - at(m.start()), f)
        broken = self.color("broken")  # fuera del bucle: se pinta letra a letra
        for m in self.matches(text):
            # Encima de lo que ya tenga (título, nota), por tramos del mismo formato: letra a letra se perdía el
            # ajuste entre letras, la palabra se ensanchaba y el párrafo ganaba una línea al llegar el corrector
            c, end = at(m.start()), at(m.end())
            while c < end:
                base, stop = self.format(c), c + 1
                while stop < end and self.format(stop) == base:
                    stop += 1
                f = QTextCharFormat(base)
                f.setUnderlineStyle(QTextCharFormat.UnderlineStyle.SpellCheckUnderline)
                f.setUnderlineColor(broken)
                self.setFormat(c, stop - c, f)
                c = stop
        original = compared(block, self.firsts)
        changed = self.changes and text.strip() and not objects_of(block) and block_lines(block) != [original]
        # quitados enteros (deleted_paragraphs): tachados delante de este o, tras el último, detrás; los unidos a
        # este se comparan con él, y solo se marca la unión
        before, after, joined = (self.deleted.get(block.blockNumber(), ((), (), ())) if self.changes
                                 else ((), (), ()))
        def lost(lines):
            return " ¶ ".join(removed_text(line) for line in lines)
        pieces = (removed_pieces(before), removed_pieces(after))
        if (before or after) and (objects_of(block) or not text.strip()):  # una ilustración (o nada): a su lado
            data = block.userData() if isinstance(block.userData(), Changes) else Changes()
            data.gone, data.below, data.pieces = [], lost(after), pieces
            data.above = [(None, "", False, lost(before), self.document().defaultFont(), None)] if before else []
            self.setCurrentBlockUserData(data)
        elif (changed or before or after or joined) and not objects_of(block):
            group, n = original_group(block)
            base = None if original is None else "\n".join([plain_line(original)] + [plain_line(x) for x in joined])
            adds, gone = group_changes(base, [b.text() if b != block else text for b in group], n) if changed \
                else ([], [])
            if changed and not adds and not gone and len(group) == 1 and original is not None and not joined:
                adds = format_spans(original, block_lines(block)[0])  # mismo texto: lo que cambió de formato
            for line in joined:  # el salto de párrafo quitado, tachado donde empieza el unido
                at_join = text.rfind(plain_line(line).strip())
                if at_join > 0:
                    gone.append((at_join, "¶"))
            mark_changes(self, text, (adds, gone), at, QColor(self.changes), lost(before), lost(after), pieces)
        elif isinstance(block.userData(), Changes):
            block.userData().gone, block.userData().above, block.userData().below = [], [], ""
            block.userData().pieces = ([], [])
        if isinstance(block.userData(), Changes):
            block.userData().deleted = self.deleted.get(block.blockNumber()) if self.changes else None
        if block.blockFormat().property(TABLE_ROW):
            table_columns(self, text, at, block.blockFormat().property(TABLE_ROW) == "table-head")


def table_columns(look, text, at, head):
    """Fila de tabla en columnas iguales, como en el EPUB: lo de antes de cada « | » se ensancha hasta que la raya
    cae en el borde de su columna, y la raya se esconde (su borde lo dibuja Sheet.paint_tables). La cabecera, en
    negrita. Solo se pinta: el texto sigue con sus « | »."""
    doc = look.document()
    if head:
        bold = QTextCharFormat()
        bold.setFontWeight(QFont.Weight.Bold)
        look.setFormat(0, at(len(text)), bold)
    row = doc.textWidth() - 2 * doc.documentMargin()  # la fila entera, con el hueco de sus bordes
    bars = [m.start() + m.group().index("|") for m in convert.TABLE_CELL.finditer(text)]
    if row <= 0 or not bars:
        return
    # Cada trozo con su letra: una celda en negrita o cursiva medida con la de la fila desviaba la raya unos píxeles
    runs, it = [], look.currentBlock().begin()
    while not it.atEnd():
        fragment = it.fragment()
        it += 1
        cf = fragment.charFormat()
        f = cf.font().resolve(doc.defaultFont())
        step = cf.intProperty(QTextFormat.Property.FontSizeAdjustment)  # «2em»: Qt lo agranda al maquetar
        if step and 0 <= step + 2 < len(SIZES):
            f.setPointSizeF(f.pointSizeF() * SIZES[step + 2])
        if head:
            f.setBold(True)
        runs.append((fragment.text(), QFontMetricsF(f)))

    def advance(n):  # ancho de las n primeras letras de la fila
        width = 0.0
        for chunk, metrics in runs:
            width += metrics.horizontalAdvance(chunk[:n])
            n -= len(chunk)
            if n <= 0:
                break
        return width
    pushed = 0.0
    for k, bar in enumerate(bars, 1):
        if bar == 0:  # primera celda vacía: no hay letra que ensanchar
            continue
        edge = k * row / (len(bars) + 1) - TABLE_PAD  # en coordenadas del texto de la fila
        extra = edge - advance(bar) - (advance(bar + 1) - advance(bar)) / 2 - pushed
        if extra > 0:  # celda más ancha que su columna: la raya va donde caiga
            f = QTextCharFormat(look.format(at(bar - 1)))
            f.setFontLetterSpacingType(QFont.SpacingType.AbsoluteSpacing)
            f.setFontLetterSpacing(extra)
            look.setFormat(at(bar - 1), at(bar) - at(bar - 1), f)
            pushed += extra
        f = QTextCharFormat(look.format(at(bar)))
        f.setForeground(Qt.GlobalColor.transparent)
        look.setFormat(at(bar), 1, f)


class Sheet(DocumentMixin, PictureMixin, FormattingMixin, PainterMixin, EditingMixin, QTextEdit):
    """La hoja: un QTextEdit con atajos de Word en español, pegar solo texto de fuera y objetos únicos."""
    command = Signal(str)  # atajos que resuelve la ventana: "link" (Ctrl+Alt+K), "find" (Ctrl+F), "replace" (Ctrl+H)
    released = Signal()    # al soltar el botón izquierdo del ratón en la hoja (brocha de copiar formato)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("sheet")
        self.document().setDocumentMargin(48)
        self.look = Look(self.document())
        self.tags, self.unknown = {}, set()  # colores y palabras desconocidas de cada hoja nueva
        self.pictures, self.color = {}, "#888888"
        self.bars, self.bar_color = [], QColor("#2e9d4a")  # párrafos cambiados: barrita en el margen
        # Fondo tenue del párrafo del cursor: el original lo recuadra, y en la hoja no se veía dónde se estaba.
        # Del acento del tema, casi transparente: sigue al tema aunque cambie con el editor abierto
        self.mark_current = False  # TextEditor lo enciende
        self.foreign = None  # k -> bytes de la ilustración k si es de otro capítulo, o None (TextEditor), para adopt
        self.cursorPositionChanged.connect(lambda: self.mark_current and self.viewport().update())
        self.origins = {}  # documento -> [(bloque, línea)] tal como se cargó
        self.known = {}  # documento -> {párrafo: (revisión, ¿cambiado?)} de changed_blocks, hasta que cambie
        self.lines_known = {}  # documento -> {párrafo: (revisión, [líneas])} de all_lines, hasta que cambie
        self.paints = collections.deque(maxlen=60)  # últimos repintados (zona, desplazamiento), para diagnose
        self.marks = False  # Vista → «Marcas de formato» (¶): espacios, saltos y anclas a la vista
        self.set_zoom(100)

    def set_content(self, lines, pictures, color="#888888", levels=None):
        """Hoja nueva con lines; la de antes sigue viva (con su deshacer) para volver con use(). levels: {k:
        tipo de fila} de los títulos. Devuelve (documento, aspecto)."""
        quiet, self.quiet = self.quiet, False  # vale para esta carga: tras un error no se queda puesto
        self.pictures.update(pictures)
        self.color = color
        document = QTextDocument(self)
        document.setDocumentMargin(48)
        load(document, lines, self.pictures, color, levels)
        self.origins[document] = list(lines)
        loaded = {}  # cómo se volcaba cada párrafo al cargar -> [(bloque, línea)], para reconocerlo si vuelve
        for k, line in lines:
            if k is not None and not convert.TOKEN.fullmatch(line.strip()):
                loaded.setdefault(_canonical(line), []).append((k, line))
        document.contentsChange.connect(lambda pos, removed, added: self.relink(document, loaded, pos, added))
        self.known[document], self.lines_known[document] = {}, {}
        document.contentsChange.connect(lambda pos, removed, added: self.forget(document, pos, added))
        # Letra y hoja antes del aspecto: con él puesto, cambiarlas volvía a colorear todo (3 veces al abrir)
        self.setDocument(document)
        document.setDefaultFont(self.font())
        self.apply_marks(document)  # antes de maquetarla: si no, otra vez
        # Strange Grief 1 (432 párrafos): al llegar las palabras del corrector un párrafo de arriba cambiaba de alto,
        # los de abajo se movían y Qt no volvía a pintar lo visible: huecos con el texto «debajo» hasta mover el
        # divisor. Con cada cambio de alto se pinta la hoja entera
        document.documentLayout().documentSizeChanged.connect(lambda size: self.viewport().update())
        document.documentLayout().update.connect(lambda rect: self.viewport().update())
        look = self.look = Look(document)  # después de cargar: colorea una vez, no párrafo a párrafo
        look.baseline = [line for _, line in lines]
        look.tags = self.tags
        look.set_unknown(self.unknown)
        # Maqueta la hoja entera ya: Qt lo hace a trozos y pintaba con ella a medias. Sin mostrar todavía (el editor
        # que se abre), no: al mostrarse toma su ancho y resizeEvent la maqueta entera otra vez (dos veces, 0,1 s)
        if self.isVisible() and not quiet:
            settle(document)
        # Recién cargados, ningún párrafo ha cambiado: changed_blocks volcaba los 440 de un capítulo al abrirlo para
        # saberlo (0,1 s). Lo que se toque cambia de revisión (o lo olvida forget) y se compara entonces
        known, block = self.known[document], document.firstBlock()
        while block.isValid():
            if block.blockFormat().property(ORIGINAL) is not None:
                known[block.fragmentIndex()] = (block.revision(), False)
            block = block.next()
        self.moveCursor(QTextCursor.MoveOperation.Start)
        return document, look

    def refresh_picture(self, n, picture):
        """La ilustración del bloque n cambió: la nueva imagen, con su tamaño, en todas las hojas que la tienen."""
        self.pictures[n] = picture
        for document in list(self.origins):
            block = document.firstBlock()
            while block.isValid():
                if f"Ilustración {n}" in objects_of(block):
                    cursor = QTextCursor(block)
                    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                    cursor.beginEditBlock()
                    cursor.removeSelectedText()
                    _insert_object(cursor, "Ilustración", n, self.pictures, self.color)
                    cursor.endEditBlock()  # el texto no cambia (misma marca): no cuenta como cambio al aceptar
                block = block.next()
        self.viewport().update()

    def set_draft(self, lines, text, pictures, color="#888888", levels=None):
        """Como set_content, con text (un borrador de dump) sobre las líneas cargadas lines: un párrafo igual
        conserva su origen y su original; uno cambiado en su sitio recuerda el que reemplaza (F7 lo encuentra y
        «Volver al original» lo deshace); uno nuevo toma el origen de la línea vieja de su sitio o la anterior."""
        old = [line for _, line in lines]
        new = [line for line in text.split("\n\n") if line.strip()]
        pairs, originals = [], []
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
            for n in range(j2 - j1):
                if op == "equal" or (op == "replace" and i2 - i1 == j2 - j1):
                    pairs.append((lines[i1 + n][0], new[j1 + n]))
                    originals.append(old[i1 + n])
                    continue
                at = min(i1 + n, i2 - 1) if i2 > i1 else i1 - 1
                pairs.append((lines[at][0] if 0 <= at < len(lines) else None, new[j1 + n]))
                originals.append(None)
        document, look = self.set_content(pairs, pictures, color, levels)
        self.origins[document] = list(lines)
        look.baseline = [line for _, line in lines]
        block, n = document.firstBlock(), 0
        self.relinking = True  # solo se corrige lo que recuerda cada párrafo: no es una edición
        try:
            while block.isValid() and n < len(originals):
                f = block.blockFormat()
                if originals[n] is None:
                    f.clearProperty(ORIGINAL)
                    f.clearProperty(CANON)
                else:
                    f.setProperty(ORIGINAL, originals[n])
                    f.setProperty(CANON, _canonical(originals[n]))
                QTextCursor(block).setBlockFormat(f)
                block, n = block.next(), n + 1
        finally:
            self.relinking = False
        document.clearUndoRedoStacks()
        return document, look

    def use(self, document, look):
        """Muestra otra hoja ya cargada, con el tamaño de letra de ahora."""
        quiet, self.quiet = self.quiet, False
        self.setDocument(document)
        document.setDefaultFont(self.font())
        self.look = look
        self.apply_marks(document)
        if not quiet:  # de paso por Reemplazar todo, no: se maqueta al volver a verla
            settle(document)  # maquetada entera, como al cargarla

    def show_marks(self, on):
        """Marcas de formato, como ¶ de Word: · cada espacio, ° el espacio duro, ↵ el salto de línea, ¶ el final del
        párrafo y # las anclas (id) a las que llegan enlaces. Solo se ven en la hoja."""
        self.marks = bool(on)
        self.apply_marks(self.document())
        settle(self.document())
        self.viewport().update()

    def apply_marks(self, document):
        option = document.defaultTextOption()
        marks = QTextOption.Flag.ShowTabsAndSpaces | QTextOption.Flag.ShowLineAndParagraphSeparators
        flags = option.flags() | marks if self.marks else option.flags() & ~marks
        if flags != option.flags():
            option.setFlags(flags)
            document.setDefaultTextOption(option)

    def paint_anchors(self, painter, area):
        """# en el margen de cada párrafo con id y junto a cada ancla vacía (<a id="x"></a>) que se ve."""
        doc = self.document()
        ink = QColor(self.palette().color(QPalette.ColorRole.PlaceholderText))
        painter.setPen(ink)
        font = QFont(self.font())
        font.setPointSizeF(max(6.0, font.pointSizeF() * 0.7))
        painter.setFont(font)
        has_id = re.compile(r"\sid\s*=")
        x = doc.documentMargin() - 18 - self.horizontalScrollBar().value()
        block = self.cursorForPosition(QPoint(0, max(0, area.top()))).block()
        while block.isValid():
            top = self.cursorRect(QTextCursor(block))
            if top.top() > area.bottom():
                break
            if has_id.search(block.blockFormat().property(OPENING) or ""):
                painter.drawText(QPoint(round(x), top.bottom() - 2), "#")
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                it += 1
                void = fragment.charFormat().property(VOID)
                if not void or not has_id.search(void):
                    continue
                for n, ch in enumerate(fragment.text()):
                    if ch == VOID_CHAR:
                        at = QTextCursor(doc)
                        at.setPosition(fragment.position() + n)
                        box = self.cursorRect(at)
                        painter.drawText(QPoint(box.left() - 3, box.top() + 2), "#")
            block = block.next()

    def scrollContentsBy(self, dx, dy):
        """Al desplazarse Qt mueve lo ya pintado y solo dibuja la franja nueva: si la maquetación cambió entre
        tanto (salto a un párrafo lejano en un capítulo largo), quedaban restos y huecos. Se pinta todo."""
        super().scrollContentsBy(dx, dy)
        self.viewport().update()

    def changeEvent(self, event):
        """Un cambio de letra o de estilo (tema, pantalla completa, un menú que se repinta) hace que Qt maquete la
        hoja otra vez, a trozos. Si antes de acabar llega un cambio de unos párrafos (el subrayado del corrector),
        Qt da la maquetación por terminada y los que faltaban se quedan sin líneas: huecos con el texto «debajo»
        hasta cambiar el ancho de la hoja (Nageki 1, epílogo: 61 párrafos de 110). Se maqueta entera al momento."""
        super().changeEvent(event)
        self.settle_shown()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.settle_shown()  # otro ancho, otra maquetación: entera, no a trozos

    def showEvent(self, event):
        super().showEvent(event)
        self.settle_shown()

    def settle_shown(self):
        """settle, solo con la hoja a la vista: al crear el editor llegaban 34 cambios de estilo y de tamaño y cada uno
        maquetaba el capítulo entero (0,1 s de la apertura); al mostrarse se maqueta una vez con su ancho de verdad."""
        if self.isVisible():
            self.relay_tables()
            settle(self.document())
            self.viewport().update()

    def relay_tables(self):
        """Las columnas de las tablas (Look) dependen del ancho y de la letra de la hoja: si cambian, se recolocan."""
        doc = self.document()
        key = (doc.textWidth(), doc.defaultFont().toString())
        if key == getattr(self, "table_key", None):
            return
        self.table_key = key
        block = doc.firstBlock()
        while block.isValid():
            if block.blockFormat().property(TABLE_ROW):
                self.look.rehighlightBlock(block)
            block = block.next()

    def content(self):
        return dump(self.document())

    def set_bars(self, blocks, color):
        """Barrita en el margen izquierdo junto a cada párrafo de blocks, como el control de cambios de Word: no
        tapa el texto ni parece una selección."""
        self.bars, self.bar_color = list(blocks), QColor(color)
        self.viewport().update()

    def diagnose(self, folder):
        """Guarda en folder lo que hay en la pantalla, lo que la hoja pinta en memoria y su maquetación: los huecos
        de la hoja (párrafos que no se ven hasta cambiar su ancho) no se han podido reproducir fuera de la pantalla
        del usuario. Devuelve la carpeta."""
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        window, view, doc = self.window(), self.viewport(), self.document()
        window.screen().grabWindow(window.winId()).save(str(folder / "pantalla.png"))
        view.grab().save(str(folder / "memoria.png"))
        bar, layout = self.verticalScrollBar(), doc.documentLayout()
        out = [f"hoja {self.geometry().getRect()} vista {view.geometry().getRect()} visible {view.isVisible()} "
               f"repinta {view.updatesEnabled()} ventana {window.windowState()} escala {view.devicePixelRatioF()}",
               f"desplazamiento {bar.value()} de {bar.maximum()} · documento {doc.size().toTuple()} ancho "
               f"{doc.textWidth()} párrafos {doc.blockCount()}", "repintados (zona, desplazamiento):"]
        out += [f"  {rect} {scroll}" for rect, scroll in self.paints]
        out.append("párrafos (y, alto, líneas, y del texto, principio):")
        block = doc.firstBlock()
        while block.isValid():
            box = layout.blockBoundingRect(block)
            out.append(f"  {box.top():.0f} {box.height():.0f} {block.layout().lineCount()} "
                       f"{block.layout().position().y():.0f} {block.text()[:25]!r}")
            block = block.next()
        (folder / "hoja.txt").write_text("\n".join(out), encoding="utf-8")
        return folder

    def paintEvent(self, event):
        self.paints.append((event.rect().getRect(), self.verticalScrollBar().value()))
        if self.look.changes and self.bars:  # «Mostrar cambios»: el párrafo cambiado, de fondo verde claro (GitHub)
            under = QPainter(self.viewport())
            tint = QColor(self.look.changes)
            tint.setAlpha(tint.alpha() // 3)
            doc, dy = self.document(), self.verticalScrollBar().value()
            width = doc.textWidth() if doc.textWidth() > 0 else self.viewport().width()
            for block in self.bars:
                if block.isValid() and block.document() is doc:
                    text = block.layout().boundingRect().translated(block.layout().position())
                    band = QRectF(doc.documentMargin() - 10 - self.horizontalScrollBar().value(), text.top() - 2 - dy,
                                  width - 2 * doc.documentMargin() + 20, text.height() + 4)
                    if band.intersects(QRectF(event.rect())):
                        under.fillRect(band, tint)
            under.end()
        if self.mark_current:  # debajo del texto: antes de que QTextEdit lo pinte
            block, doc = self.textCursor().block(), self.document()
            text = block.layout().boundingRect().translated(block.layout().position())  # el texto, sin márgenes
            margin = doc.documentMargin()
            width = doc.textWidth() if doc.textWidth() > 0 else self.viewport().width()
            band = QRectF(margin - 10 - self.horizontalScrollBar().value(),
                          text.top() - 3 - self.verticalScrollBar().value(), width - 2 * margin + 20, text.height() + 6)
            under = QPainter(self.viewport())
            under.setRenderHint(QPainter.RenderHint.Antialiasing)
            under.setPen(Qt.PenStyle.NoPen)
            tint = QColor(QApplication.palette().color(QPalette.ColorRole.Highlight))
            tint.setAlpha(26)
            under.setBrush(tint)
            under.drawRoundedRect(band, 4, 4)
            under.end()
        super().paintEvent(event)
        painter = QPainter(self.viewport())
        layout, doc = self.document().documentLayout(), self.document()
        dx, dy = self.horizontalScrollBar().value(), self.verticalScrollBar().value()
        self.paint_frames(painter, layout, doc, dx, dy, event.rect())
        self.paint_tables(painter, doc, dx, dy, event.rect())
        if self.marks:
            self.paint_anchors(painter, event.rect())
        if self.look.changes and self.look.removed:
            paint_removed(self, painter, self.look.removed)
        if self.look.changes:  # la ilustración o el separador puestos: recuadrados de verde, como lo quitado de rojo
            painter.setPen(QPen(self.bar_color, 3))
            for block in self.bars:
                if block.isValid() and block.document() is doc and objects_of(block):
                    for box in object_boxes(block):
                        painter.drawRect(box.translated(-dx, -dy).adjusted(-2, -2, 2, 2))
        if not self.bars:
            painter.end()
            return
        x = doc.documentMargin() / 2 - 1.5 - dx
        for block in self.bars:
            if block.isValid() and block.document() is doc:
                box = layout.blockBoundingRect(block)
                top = box.top() + block.blockFormat().topMargin() - dy
                height = box.height() - block.blockFormat().topMargin() - block.blockFormat().bottomMargin()
                painter.fillRect(QRectF(x, top, 3, max(height, 4)), self.bar_color)
        painter.end()

    def paint_frames(self, painter, layout, doc, dx, dy, area):
        """Doble borde alrededor de cada grupo de párrafos seguidos en recuadro, como en el libro. Se mide por el
        texto de cada párrafo (su layout), no por blockBoundingRect, que no cuenta igual los márgenes."""
        pen = QColor(self.palette().color(self.foregroundRole()))
        pen.setAlpha(150)
        painter.setPen(pen)
        width = doc.textWidth() if doc.textWidth() > 0 else self.viewport().width()
        margin, gap = doc.documentMargin(), FRAME_PAD / 2

        def draw(top, bottom):
            for inset in (0, 3):
                painter.drawRect(QRectF(margin + 2 + inset - dx, top + inset - dy,
                                        width - 2 * margin - 4 - 2 * inset, bottom - top - 2 * inset))

        block, top, bottom, kind = doc.firstBlock(), None, None, None
        while block.isValid():
            text = block.layout()
            y = text.position().y()
            framed = block.blockFormat().property(FRAMED)
            if top is not None and (not framed or (block.blockFormat().property(FRAME_KIND) or "") != kind):
                draw(top, bottom)  # acaba el recuadro: el párrafo ya no va en uno, o va en uno de otro tipo
                top = None
            if framed:
                if top is None:
                    top, kind = y - gap, block.blockFormat().property(FRAME_KIND) or ""
                bottom = y + text.boundingRect().height() + gap
            if y - dy > area.bottom():  # lo de más abajo no se ve: el recuadro abierto sigue fuera de la vista
                break
            block = block.next()
        if top is not None:
            draw(top, bottom if not block.isValid() else max(bottom, area.bottom() + dy + 10))

    def paint_tables(self, painter, doc, dx, dy, area):
        """Bordes de las tablas, como en el EPUB: una caja por fila y una raya donde cada « | » (que Look esconde)."""
        pen = QColor(self.palette().color(self.foregroundRole()))
        pen.setAlpha(150)
        painter.setPen(pen)
        width = doc.textWidth() if doc.textWidth() > 0 else self.viewport().width()
        left, right = doc.documentMargin() - dx, width - doc.documentMargin() - dx
        block = doc.firstBlock()
        while block.isValid():
            f, text = block.blockFormat(), block.layout()
            top = text.position().y() - f.topMargin() - dy
            if top > area.bottom():
                break
            if f.property(TABLE_ROW):
                bottom = text.position().y() + text.boundingRect().height() + TABLE_PAD / 2 - dy  # sin el espacio de la última
                painter.drawLine(QPointF(left, top), QPointF(right, top))
                if not block.next().blockFormat().property(TABLE_ROW):
                    painter.drawLine(QPointF(left, bottom), QPointF(right, bottom))
                xs = [left, right]
                for m in convert.TABLE_CELL.finditer(block.text()):
                    bar = u16(block.text(), m.start() + m.group().index("|"))
                    line = text.lineForTextPosition(bar)
                    if line.isValid():
                        xs.append(text.position().x() - dx + (line.cursorToX(bar)[0] + line.cursorToX(bar + 1)[0]) / 2)
                for x in xs:
                    painter.drawLine(QPointF(x, top), QPointF(x, bottom))
            block = block.next()

    quiet = False  # la próxima carga (set_content o use) es de paso, por Reemplazar todo: sin maquetarla
    family = "Segoe UI"  # letra de la hoja (Vista → «Letra»): solo cómo se ve, el EPUB no cambia

    def set_zoom(self, percent):
        # En la hoja de estilo: la QSS de la ventana (9 pt para todo) pisaría un setFont o la fuente del documento
        self.setStyleSheet(f"QTextEdit#sheet {{ font-family: '{self.family}'; "
                           f"font-size: {FONT_SIZE * percent / 100:.1f}pt; }}")
        self.document().setDefaultFont(self.font())
        self.settle_shown()  # otra letra, otra maquetación: entera

    def undo(self):
        self._step(super().undo)

    def redo(self):
        self._step(super().redo)

    def event(self, event):
        """Al pasar el ratón por una nota, su texto entero (en la hoja puede ser largo); por lo quitado, lo quitado."""
        if event.type() == QEvent.Type.ToolTip and removed_tip(self, event):
            return True
        if event.type() == QEvent.Type.ToolTip:
            note = self.note_at(self.cursorForPosition(self.viewport().mapFromGlobal(event.globalPos())).position())
            if note:
                QToolTip.showText(event.globalPos(), f"Nota: {note[2]}", self)
                return True
        return super().event(event)

    def keyPressEvent(self, event):
        # Ctrl+Z y Ctrl+Y, a la ventana: con «Todo el libro» deshacen lo de otro capítulo (TextEditor.do)
        if getattr(self, "route_undo", False) and (event.matches(QKeySequence.StandardKey.Undo)
                                                    or event.matches(QKeySequence.StandardKey.Redo)):
            self.command.emit("redo" if event.matches(QKeySequence.StandardKey.Redo) else "undo")
            return
        mods = event.modifiers()
        ctrl, alt = mods & Qt.KeyboardModifier.ControlModifier, mods & Qt.KeyboardModifier.AltModifier
        key = event.key()
        actions = {Qt.Key.Key_K: self.toggle_italic, Qt.Key.Key_I: self.toggle_italic,
                   Qt.Key.Key_N: self.toggle_bold, Qt.Key.Key_B: self.toggle_bold,
                   Qt.Key.Key_T: self.toggle_heading, Qt.Key.Key_J: self.join_next, Qt.Key.Key_E: self.toggle_center,
                   Qt.Key.Key_D: self.toggle_right,
                   Qt.Key.Key_F: lambda: self.command.emit("find"), Qt.Key.Key_H: lambda: self.command.emit("replace")}
        typed = event.text()
        symbols = {Qt.Key.Key_Minus: lambda: self.insert_symbol("—"), Qt.Key.Key_Period: lambda: self.insert_symbol("…"),
                   Qt.Key.Key_Q: lambda: self.wrap("«", "»"), Qt.Key.Key_D: lambda: self.wrap("—", "—")}
        if (typed and typed.isprintable() and not ctrl) or key in (
                Qt.Key.Key_Backspace, Qt.Key.Key_Delete, Qt.Key.Key_Return, Qt.Key.Key_Enter) \
                or event.matches(QKeySequence.StandardKey.Cut) or event.matches(QKeySequence.StandardKey.Paste):
            self.keep_objects_apart()
        if not mods and key in (Qt.Key.Key_Backspace, Qt.Key.Key_Delete) and self.object_key(key):
            return
        if ctrl and alt and key == Qt.Key.Key_K:  # como Word en español: Ctrl+K ya es cursiva
            self.command.emit("link")
        elif ctrl and alt and key in symbols and not (typed and typed.isprintable()):
            symbols[key]()  # AltGr es Ctrl+Alt: si escribe un carácter (AltGr+2 = @), se deja escribir
        elif ctrl and key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.command.emit("reviewed")
        elif ctrl and not alt and mods & Qt.KeyboardModifier.ShiftModifier and key == Qt.Key.Key_Space:
            self.insert_symbol("\u00a0")  # espacio duro, como Ctrl+Mayús+Espacio en Word
        elif key == Qt.Key.Key_F7 and alt:  # como Word: Alt+F7, la siguiente falta de ortografía
            self.command.emit("next_misspelling")
        elif key == Qt.Key.Key_F7:
            self.command.emit("next_change")
        elif key == Qt.Key.Key_F8:
            self.command.emit("next_issue")
        elif key == Qt.Key.Key_F9:
            self.command.emit("nav")
        elif key == Qt.Key.Key_F11:
            self.command.emit("focus")
        elif key == Qt.Key.Key_F12 and ctrl and mods & Qt.KeyboardModifier.ShiftModifier:
            self.command.emit("diagnose")
        elif ctrl and not alt and key in (Qt.Key.Key_Equal, Qt.Key.Key_Plus) and mods & Qt.KeyboardModifier.ShiftModifier:
            self.toggle_sup()  # Ctrl+Mayús+= de Word; en el teclado español «=» es Mayús+0
        elif ctrl and not alt and key == Qt.Key.Key_Equal:
            self.toggle_sub()  # Ctrl+= de Word
        elif ctrl and not alt and key in (Qt.Key.Key_Greater, Qt.Key.Key_Less):
            self.grow_font(1 if key == Qt.Key.Key_Greater else -1)  # Ctrl+Mayús+> y < de Word
        elif ctrl and not alt and mods & Qt.KeyboardModifier.ShiftModifier and key == Qt.Key.Key_C:
            self.command.emit("copy_format")  # Ctrl+Mayús+C: copiar formato
        elif ctrl and not alt and mods & Qt.KeyboardModifier.ShiftModifier and key == Qt.Key.Key_V:
            self.command.emit("paste_format")  # Ctrl+Mayús+V: pegar formato
        elif ctrl and not alt and key == Qt.Key.Key_S:
            self.toggle_underline()  # Ctrl+S de Word en español
        elif ctrl and not alt and key in actions:
            actions[key]()
        elif key == Qt.Key.Key_F3 and mods & Qt.KeyboardModifier.ShiftModifier:
            self.change_case()
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and mods & Qt.KeyboardModifier.ShiftModifier:
            self.insert_line_break()  # Mayús+Intro: nueva línea en el mismo párrafo (<br/>)
        elif key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.split_here()
        else:
            super().keyPressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.released.emit()

    def cut(self):
        self.keep_objects_apart()
        super().cut()

    # Portapapeles
    def createMimeDataFromSelection(self):
        cursor = self.textCursor()
        copy = QTextDocument()
        QTextCursor(copy).insertFragment(cursor.selection())
        mime = QMimeData()
        mime.setText(cursor.selection().toPlainText().replace("￼", "").replace(" ", "\n"))
        mime.setData(MIME, dump(copy).encode("utf-8"))
        if cursor.selectedText().endswith("\u2029"):  # dump no guarda el último salto
            mime.setData(WHOLE, b"1")
        # La imagen, para pegarla fuera (Paint, historial de Windows): solo con el texto salía vacía. Dentro de la
        # hoja manda MIME, así que no se duplica
        block = copy.firstBlock()
        while block.isValid() and not mime.hasImage():
            for name in objects_of(block):
                n = name.split()[1]
                picture = self.pictures.get(int(n) if n.isdigit() else n)
                if isinstance(picture, QImage) and not picture.isNull():
                    mime.setImageData(picture)
                    break
            block = block.next()
        return mime

    def canInsertFromMimeData(self, source):
        return source.hasFormat(MIME) or source.hasHtml() or source.hasText() or source.hasImage() or source.hasUrls()

    def insertFromMimeData(self, source):
        """De la hoja: con su formato, sin repetir una ilustración que ya está. De Word, Google Docs o la web
        (HTML): con cursiva, negrita, superíndice, versalitas y enlaces, sin colores ni tamaños. Si no, solo el
        texto."""
        self.keep_objects_apart()
        raw, objects = False, True
        if source.hasFormat(MIME):
            present = self.objects()
            lines = [self.adopt(line) for line in bytes(source.data(MIME)).decode("utf-8").split("\n\n")
                     if not (convert.TOKEN.fullmatch(line) and line[1:-1] in present)]
        elif source.hasHtml():
            outside = QTextDocument()
            outside.setHtml(source.html())
            lines, objects = [line for line in dump(outside).split("\n\n") if line.strip()], False
        else:
            lines, raw = [line.strip() for line in source.text().splitlines() if line.strip()], True
        if not source.hasFormat(MIME) and (not lines or source.hasUrls()):
            pictures = self.pasted_pictures(source)
            if pictures:
                group = self.textCursor()
                group.beginEditBlock()  # varias imágenes: un solo Ctrl+Z
                for data in pictures:
                    self.insert_picture(data)
                group.endEditBlock()
                return
        if not lines:
            return
        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.removeSelectedText()
        whole = source.hasFormat(WHOLE)
        objects_only = all(convert.TOKEN.fullmatch(line) or convert.PICTURE.fullmatch(line) for line in lines)
        if objects_only and not cursor.atBlockStart():  # una ilustración soltada en medio de un párrafo: tras él
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            whole = False
        before = whole and cursor.atBlockStart() and cursor.block().previous().isValid()
        if before:  # párrafos enteros al principio de uno: tras el de arriba, y este queda como estaba
            cursor.movePosition(QTextCursor.MoveOperation.PreviousCharacter)
            lines = [""] + lines  # el primero, en un párrafo nuevo
        k = self.current_source(cursor.block())
        insert_lines(cursor, [(k, line) for line in lines], self.pictures, raw=raw, color=self.color,
                     objects=objects)
        if before:
            cursor.movePosition(QTextCursor.MoveOperation.NextBlock)
        elif whole:  # en medio de un párrafo: lo que sigue va en el suyo, no pegado al último
            cursor.insertBlock()
        cursor.endEditBlock()
        self.setTextCursor(cursor)
