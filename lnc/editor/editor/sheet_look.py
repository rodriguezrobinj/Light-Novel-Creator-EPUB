"""Resaltado y medidas de tablas de la hoja."""

from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QSyntaxHighlighter, QTextCharFormat, QTextFormat

from lnc.motor import convert
from lnc.qt import theme
from lnc.qt.qtk import u16

from .changes import Changes, group_changes, mark_changes, original_group, removed_pieces, settle, watch_groups
from .document import _matches, block_lines, compared, deleted_paragraphs, format_spans, objects_of, plain_line, removed_text
from .formats import BOOK_LOOK, FRAMED, FRAME_KIND, HEADING, LEVEL, MONO, NOTE, SIZES, TABLE_PAD, TABLE_ROW

REPAINT_BATCH = 40  # párrafos subrayados por tanda (Look._repaint)


class Look(QSyntaxHighlighter):
    """Aspecto que no se guarda: títulos grandes, notas en gris, separadores escritos y palabras desconocidas
    subrayadas. Solo pinta: no cambia el texto ni entra en deshacer."""

    def __init__(self, document):
        super().__init__(document)
        self.unknown = set()
        self.jobs = {"spell": 0, "changes": 0}  # tanda de repintado en curso de cada cosa (_repaint)
        self.tags = {}
        self.dark = False  # tema oscuro de la hoja: colores de los recuadros como en el EPUB oscuro
        self.box_style = "Sencillo"  # aspecto del recuadro por defecto (convert.BOX_STYLES)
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
        elif block.blockFormat().property(FRAMED):
            kind = block.blockFormat().property(FRAME_KIND) or (
                "juego" if self.box_style == "Pantalla de juego" else "")
            style = theme.frame_colors(self.dark).get(kind, {})
            f = QTextCharFormat()
            if "ink" in style:
                f.setForeground(QColor(style["ink"]))
            if kind == "carta":
                f.setFontFamilies(["Georgia", "Times New Roman", "serif"])
                f.setFontItalic(True)
            elif kind == "nota":
                f.setProperty(QTextFormat.Property.FontSizeAdjustment, -1)
            elif kind == "cita":
                f.setFontFamilies(["Georgia", "Times New Roman", "serif"])
                f.setFontItalic(True)
                f.setProperty(QTextFormat.Property.FontSizeAdjustment, 1)
            if not f.isEmpty():
                # Conserva el color explícito (enlace, color elegido) y la letra monoespaciada (<code>)
                it = block.begin()
                while not it.atEnd():
                    frag = it.fragment()
                    it += 1
                    cf = frag.charFormat()
                    if cf.isImageFormat():
                        continue
                    piece = QTextCharFormat(f)
                    if cf.foreground().style() != Qt.BrushStyle.NoBrush:
                        piece.clearForeground()
                    if cf.property(MONO) or cf.fontFamilies():
                        piece.clearProperty(QTextFormat.Property.FontFamilies)
                    if not piece.isEmpty():
                        self.setFormat(frag.position() - block.position(), frag.length(), piece)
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
            table_columns(self, text, at, *convert.table_options(block.blockFormat().property(TABLE_ROW)))


def table_columns(look, text, at, head, options=()):
    """Fila de tabla en columnas iguales, como en el EPUB: lo de antes de cada « | » se ensancha hasta que la raya
    cae en el borde de su columna, y la raya se esconde (su borde lo dibuja Sheet.paint_tables). La cabecera, en
    negrita. Con el texto centrado o a la derecha (options), también lo de delante de cada celda. Solo se pinta: el
    texto sigue con sus « | »."""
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
    codes = convert.cell_aligns(options, len(bars) + 1)
    if set(codes) & {"c", "d"}:  # alguna celda centrada o a la derecha
        _aligned_cells(look, text, at, row, advance, codes)
        return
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


def _aligned_cells(look, text, at, row, advance, codes):
    """Celdas centradas o a la derecha (codes: la letra de cada una, convert.CELL_ALIGNS). El hueco de delante de una celda va en la última
    letra de la « | » anterior; la primera celda no tiene letra delante: la fila va a la derecha (table_format) y su
    última letra se ensancha hasta el borde, así empieza donde toca."""
    seps = list(convert.TABLE_CELL.finditer(text))
    columns, inner = len(seps) + 1, row - 2 * TABLE_PAD  # ancho de la línea, sin el hueco de los bordes de fuera
    edges = [k * row / columns - TABLE_PAD for k in range(columns + 1)]  # rayas, en coordenadas del texto
    starts = [0] + [m.end() for m in seps]
    ends = [m.start() for m in seps] + [len(text)]
    wanted = []  # dónde empieza cada celda: entre su raya izquierda y la derecha, con TABLE_PAD a cada lado
    for k in range(columns):
        low, high = (edges[k] + TABLE_PAD if k else 0.0), (edges[k + 1] - TABLE_PAD if k < columns - 1 else inner)
        width = advance(ends[k]) - advance(starts[k])
        room = high - low - width
        wanted.append(low + max(0.0, {"c": room / 2, "d": room}.get(codes[k], 0.0)))
    shift, pushed, spacing = wanted[0], 0.0, {}  # la línea empieza en shift: todo, relativo a eso

    def push(index, target):
        nonlocal pushed
        extra = target - shift - advance(index + 1) - pushed  # lo que falta tras la letra index
        if index >= 0 and extra > 0:  # más ancha que su sitio: va donde caiga
            spacing[index] = spacing.get(index, 0.0) + extra
            pushed += extra
    for k, m in enumerate(seps):
        bar = m.start() + m.group().index("|")
        push(bar - 1, edges[k + 1] - (advance(bar + 1) - advance(bar)) / 2)  # raya en su borde
        push(m.end() - 1, wanted[k + 1])  # y la celda siguiente donde empieza
    push(len(text) - 1, inner)  # hasta el borde: alineada a la derecha, la línea empieza en shift
    for index, extra in spacing.items():
        f = QTextCharFormat(look.format(at(index)))
        f.setFontLetterSpacingType(QFont.SpacingType.AbsoluteSpacing)
        f.setFontLetterSpacing(extra)
        look.setFormat(at(index), at(index + 1) - at(index), f)
    for m in seps:
        bar = m.start() + m.group().index("|")
        f = QTextCharFormat(look.format(at(bar)))
        f.setForeground(Qt.GlobalColor.transparent)
        look.setFormat(at(bar), 1, f)
