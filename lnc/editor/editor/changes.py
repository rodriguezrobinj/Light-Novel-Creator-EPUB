"""Comparación y dibujo de los cambios del texto."""

import difflib

import shiboken6
from PySide6.QtCore import QPoint, QPointF, QRectF, QSizeF, Qt, QTimer
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontInfo,
    QFontMetrics,
    QImage,
    QPainter,
    QPalette,
    QPen,
    QTextBlockUserData,
    QTextCharFormat,
    QTextCursor,
    QTextFormat,
)
from PySide6.QtWidgets import QToolTip

from lnc.motor import convert

from .document import removed_text
from .formats import OBJECT, ORIGINAL, SOURCE, SPACE
from .html_code import CODE_OBJECT
from .objects import object_image
from .spelling import WORDS


def diff_ops(before, after):
    """(lo puesto [(inicio, largo)], lo quitado [(posición en after, texto)]) de after frente a before, pieza a pieza
    (WORDS). Lo que solo es espacio no cuenta."""
    x, y = WORDS.findall(before), WORDS.findall(after)
    starts = [0]
    for token in y:
        starts.append(starts[-1] + len(token))
    adds, gone = [], []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes():
        if op in ("replace", "insert") and "".join(y[j1:j2]).strip():
            adds.append((starts[j1], starts[j2] - starts[j1]))
        if op == "delete" and x[i1].isspace() and j1 < len(y) and y[j1] == x[i1]:
            j1 += 1  # « dos» quitado de «Uno dos tres»: su sitio es tras el espacio que queda, ante «tres»
        if op in ("replace", "delete") and (old := "".join(x[i1:i2]).strip()):
            gone.append((starts[j1], old))
    return adds, gone


def added_spans(before, after):
    """[(inicio, largo)] de lo puesto en after que no estaba en before."""
    return diff_ops(before, after)[0]


def removed_spans(before, after):
    """[(posición en after, texto)] de lo que estaba en before y ya no: va donde estaba."""
    return diff_ops(before, after)[1]


def group_changes(before, texts, index):
    """diff_ops del párrafo texts[index] de un grupo que viene de un mismo original before (Intro copia el origen del
    párrafo al nuevo de abajo): se compara el grupo entero, unido por saltos de línea. Así un párrafo nuevo tras otro
    sale como puesto, no como el de arriba cambiado. before None: el párrafo es nuevo, todo puesto."""
    if before is None:
        return [(0, len(texts[index]))], []
    start = sum(len(t) + 1 for t in texts[:index])
    end = start + len(texts[index])
    adds, gone = diff_ops(before, "\n".join(texts))
    return ([(max(a, start) - start, min(a + n, end) - max(a, start)) for a, n in adds if a < end and a + n > start],
            [(p - start, old) for p, old in gone if start <= p <= end])


class Changes(QTextBlockUserData):
    """«Mostrar cambios» de un párrafo: con qué texto se compara (en el código, su línea al abrirlo; None: nueva) y
    lo quitado que se pinta tachado en su hueco (mark_changes)."""

    def __init__(self, original=None):
        super().__init__()
        self.original, self.gone = original, []
        # quitados enteros en su propia línea, encima del párrafo (make_room), y con qué deleted_paragraphs
        # se pintó (Look.update_deleted)
        self.above, self.deleted = [], None
        self.whole = ("", "")  # en «Código HTML»: lo quitado entero (como código) delante y detrás de la línea
        self.below = ""  # quitados enteros tras el último párrafo: debajo de él, en el margen de la hoja
        self.pieces = ([], [])  # lo quitado entero de encima y de debajo como se pinta (removed_pieces)


GAP = 3  # píxeles a cada lado de lo quitado
DELETED_THUMB = 64  # alto como mucho de una ilustración quitada en «Mostrar cambios»

def removed_pieces(lines, text=None):
    """Lo quitado entero por piezas: texto (text de la línea, removed_text si no se da, unido con « ¶ ») o, en vez
    de «[Ilustración]» o «[Separador]», (su número, ese texto). La imagen se busca al pintar (paint_pieces): leída
    al colorear y guardada en el párrafo, el proceso caía al azar (CI, 3221225477)."""
    text = text or removed_text
    out = []
    for line in lines:
        m = convert.TOKEN.fullmatch(line.strip()) or convert.PICTURE.fullmatch(line.strip())
        if m:
            out.append((m[2], text(line)))
        elif out and isinstance(out[-1], str):
            out[-1] += " ¶ " + text(line)
        else:
            out.append(text(line))
    return out


def code_pieces(code):
    """Como removed_pieces con lo quitado entero de «Código HTML» (code_wholes: código unido con «  »): cada <img>
    o <hr> de una ilustración o separador, (su número, su código)."""
    out, at = [], 0
    for m in CODE_OBJECT.finditer(code):
        if code[at:m.start()].strip():
            out.append(code[at:m.start()].strip())
        out.append((next(g for g in m.groups() if g), m[0]))
        at = m.end()
    if out and code[at:].strip():
        out.append(code[at:].strip())
    return out


def thumb_size(image, width=420, tall=DELETED_THUMB):
    """Tamaño de una ilustración quitada: tall de alto como mucho, width de ancho."""
    scale = min(1.0, max(tall, 8) / max(image.height(), 1), max(width, 8) / max(image.width(), 1))
    return QSizeF(image.width() * scale, image.height() * scale)


def paint_pieces(painter, x, bottom, pieces, font, width, color, ink, tall=DELETED_THUMB, image_of=None):
    """Lo quitado entero (removed_pieces) en fila desde x con su borde de abajo en bottom, de width y tall como
    mucho: el texto tachado sobre fondo color y las ilustraciones con su imagen (image_of(número), deleted_look);
    sin imagen, su texto. Devuelve [(QRectF, texto entero)] para el globo."""
    pieces = [p if isinstance(p, str) else (image, p[1]) if (image := image_of and image_of(p[0])) is not None
              else p[1] for p in pieces]
    strike = label_font(font)
    strike.setStrikeOut(True)
    small = QFontMetrics(strike)
    end, out = x + max(width, 60), []
    thumbs = [None if isinstance(p, str) else thumb_size(p[0], 420, tall) for p in pieces]
    for k, piece in enumerate(pieces):
        if end - x < 2 * GAP + 8:
            break
        if isinstance(piece, str):
            # el ancho de las ilustraciones que siguen, apartado: un párrafo largo no las deja fuera
            later = sum(size.width() + GAP for size in thumbs[k + 1:] if size is not None)
            room = min(end - x, max(end - x - later, 40))
            short = small.elidedText(piece, Qt.TextElideMode.ElideMiddle, int(room - 2 * GAP))
            box = QRectF(x, bottom - small.height(), small.horizontalAdvance(short) + 2 * GAP, small.height())
            painter.fillRect(box, QColor(color))
            painter.setFont(strike)
            painter.setPen(ink)
            painter.drawText(box.adjusted(GAP, 0, 0, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                             short)
            out.append((box, piece))
        else:
            size = thumb_size(piece[0], end - x, tall)
            box = QRectF(QPointF(x, bottom - size.height()), size)
            painter.drawImage(box, deleted_look(piece[0], size, color))
            out.append((box, piece[1]))
        x = box.right() + GAP
    return out


_LOOKS = {}  # (imagen, ancho, alto, color) -> deleted_look: se pinta en cada repintado de la hoja


def deleted_look(image, size, color):
    """La ilustración quitada como se enseña: de size, tapada del color de lo quitado, recuadrada y tachada."""
    key = (image.cacheKey(), round(size.width()), round(size.height()), QColor(color).name(QColor.NameFormat.HexArgb))
    if key not in _LOOKS:
        if len(_LOOKS) > 100:
            _LOOKS.clear()
        _LOOKS[key] = _deleted_look(image, size, color)
    return _LOOKS[key]


def _deleted_look(image, size, color):
    out = QImage(max(1, round(size.width())), max(1, round(size.height())), QImage.Format.Format_ARGB32_Premultiplied)
    out.fill(Qt.GlobalColor.transparent)
    painter = QPainter(out)
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    box = QRectF(out.rect())
    painter.drawImage(box, image)
    veil = QColor(color)
    veil.setAlpha(110)
    painter.fillRect(box, veil)
    edge = QColor(color).darker(130)
    edge.setAlpha(255)
    painter.setPen(QPen(edge, 2))
    painter.drawRect(box.adjusted(1, 1, -1, -1))
    painter.drawLine(box.bottomLeft(), box.topRight())  # tachada, como el texto quitado
    painter.end()
    return out


def object_boxes(block):
    """Recuadros (en coordenadas de la hoja) de las ilustraciones y separadores del párrafo."""
    out, layout = [], block.layout()
    origin = layout.position()
    it = block.begin()
    while not it.atEnd():
        fragment = it.fragment()
        f = fragment.charFormat()
        if f.isImageFormat() and f.property(OBJECT):
            image, pos = f.toImageFormat(), fragment.position() - block.position()
            line = layout.lineForTextPosition(pos)
            if line.isValid():
                out.append(QRectF(origin.x() + _x(line, pos), origin.y() + line.y() + line.ascent() - image.height(),
                                  image.width(), image.height()))
        it += 1
    return out


def row_height(pieces, font, tall=DELETED_THUMB):
    """Alto de la línea de lo quitado entero: el de su letra o, con una ilustración, tall (sin leer su imagen al
    colorear: ver removed_pieces)."""
    text = QFontMetrics(label_font(font)).height()
    return max(text, tall) if any(not isinstance(p, str) for p in pieces) else text


def mark_changes(look, text, changes, at, color, above="", below="", pieces=([], [])):
    """Desde highlightBlock de look: changes (group_changes) con lo puesto subrayado del color dado y, para cada trozo
    quitado, un hueco: espaciado tras la letra anterior (o tras la primera, que se pinta después de lo quitado: no
    hay letra antes). Uno largo se acorta con «…» (lo entero sale en un globo). paint_removed lo pinta. above: los
    párrafos, ilustraciones o separadores quitados enteros antes de este, en su propia línea encima (make_room);
    below: los de tras el último párrafo, debajo de él. pieces: los dos como se pintan (removed_pieces)."""
    block = look.currentBlock()
    data = block.userData() if isinstance(block.userData(), Changes) else Changes()
    data.gone, data.above, data.below, data.pieces = [], [], below, pieces
    adds, gone = changes
    if above and not make_room(look, block, text, at, above, {max(pos - 1, 0) for pos, _ in gone}, data):
        data.pieces = ([], pieces[1])  # sin hueco: va como texto dentro del párrafo
        gone = [(0, f"¶ {above} {gone[0][1]}")] + gone[1:] if gone and gone[0][0] == 0 else [(0, f"¶ {above}")] + gone
    for start, size in adds:  # fondo verde, como GitHub; por tramos del mismo formato: letra a letra tardaba segundos
        c, end = at(start), at(start + size)
        while c < end:
            base, stop = look.format(c), c + 1
            while stop < end and look.format(stop) == base:
                stop += 1
            f = QTextCharFormat(base)
            f.setBackground(color)
            look.setFormat(c, stop - c, f)
            c = stop
    room = max(40.0, (look.document().textWidth() or 600) * 0.45)  # lo más ancho de un hueco: media hoja
    for pos, old in gone if text else []:
        c = at(max(pos - 1, 0))
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + c + 1)  # su formato es el de la letra c
        f, shown = QTextCharFormat(look.format(c)), QTextCharFormat(cursor.charFormat())
        shown.merge(f)
        font = shown.font().resolve(look.document().defaultFont())
        metrics = QFontMetrics(font)
        short = metrics.elidedText(old, Qt.TextElideMode.ElideMiddle, int(room))
        width = metrics.horizontalAdvance(short) + 2 * GAP
        f.setFontLetterSpacingType(QFont.SpacingType.AbsoluteSpacing)
        f.setFontLetterSpacing(width)
        ink = f.foreground().color() if f.hasProperty(QTextFormat.Property.ForegroundBrush) else None
        if not pos:  # la primera letra va tras lo quitado: la de su sitio, invisible
            f.setForeground(QColor(0, 0, 0, 0))
        look.setFormat(c, 1, f)
        data.gone.append((c, text[max(pos - 1, 0)], short, old, width, font, not pos, ink))
    look.setCurrentBlockUserData(data)


def make_room(look, block, text, at, above, taken, data):
    """Hueco de una línea encima del párrafo para lo quitado entero (above): una letra de la primera línea, mejor un
    espacio (no se ve), con la fuente más grande sube la línea; su espaciado le devuelve su ancho. Delante del
    párrafo parecía quitado de él. taken: letras con hueco de lo quitado dentro del párrafo. False si no hay letra."""
    space = next((i for i, ch in enumerate(text[:200]) if ch == " " and i not in taken), None)
    c = space if space is not None else 0 if 0 not in taken else None
    if c is None:
        return False
    cursor = QTextCursor(block)
    cursor.setPosition(block.position() + at(c) + 1)  # su formato es el de la letra c
    f, shown = QTextCharFormat(look.format(at(c))), QTextCharFormat(cursor.charFormat())
    shown.merge(f)
    font = shown.font().resolve(look.document().defaultFont())
    metrics = QFontMetrics(font)
    big = QFont(font)
    # la letra grande también baja: cuanto menos crece, menos se separa la línea de debajo. La etiqueta entra en
    # parte en el espacio entre párrafos (SPACE); una ilustración quitada, con su alto
    room = max(row_height(data.pieces[0], font) + 3 - SPACE, GAP)
    tall = _no_descent(round(metrics.ascent() + room)) if space is not None else None  # una letra: sin su dibujo
    if tall is not None:  # sube la línea sin bajarla: con una ilustración quitada, la 2.ª línea se separaba
        big = tall
    else:
        grow = (metrics.ascent() + room) / max(metrics.ascent(), 1)
        if font.pointSizeF() > 0:
            big.setPointSizeF(font.pointSizeF() * grow)
        else:
            big.setPixelSize(round(font.pixelSize() * grow))
    f.setFont(big)
    f.setFontLetterSpacingType(QFont.SpacingType.AbsoluteSpacing)
    f.setFontLetterSpacing(metrics.horizontalAdvance(text[c]) - QFontMetrics(big).horizontalAdvance(text[c]))
    ink = f.foreground().color() if f.hasProperty(QTextFormat.Property.ForegroundBrush) else None
    if space is None:  # una letra: invisible en grande, paint_removed la pinta en su tamaño
        f.setForeground(QColor(0, 0, 0, 0))
    look.setFormat(at(c), 1, f)
    data.above.append((at(c), text[c], space is None, above, font, ink))
    return True


TALL_FAMILY = "Segoe MDL2 Assets"  # de Windows 10 y 11: su espacio tiene alto y no baja de la línea (sin descendente)


def _no_descent(ascent):
    """Letra de TALL_FAMILY con ese alto sobre la línea, o None si no está (otra que la sustituye sí baja)."""
    font = QFont(TALL_FAMILY)
    font.setPixelSize(max(ascent, 1))
    if QFontInfo(font).family() != TALL_FAMILY or QFontMetrics(font).descent() > 1:
        return None
    return font


def label_font(font):
    """Letra de lo quitado entero en su línea (make_room): algo menor que la del párrafo."""
    small = QFont(font)
    if font.pointSizeF() > 0:
        small.setPointSizeF(font.pointSizeF() * 0.85)
    else:
        small.setPixelSize(max(1, round(font.pixelSize() * 0.85)))
    return small


def _x(line, pos):
    x = line.cursorToX(pos)
    return x[0] if isinstance(x, tuple) else x


def paint_removed(edit, painter, color):
    """Lo quitado de cada párrafo a la vista (Changes.gone), tachado del color dado en el hueco que le abrió
    mark_changes. Se mide con el layout de su línea: al final de una línea el hueco sigue a su letra. Deja en
    edit.removed_boxes [(QRectF, texto entero)] para el globo. Lo quitado entero (Changes.above, below) va en su
    propia línea: encima del párrafo, a la izquierda de una ilustración o debajo del último."""
    doc_layout = edit.document().documentLayout()
    dx, dy = edit.horizontalScrollBar().value(), edit.verticalScrollBar().value()
    boxes = edit.removed_boxes = []
    bottom = edit.viewport().height()
    ink = edit.palette().color(QPalette.ColorRole.Text)

    def label(x, y, pieces, font, width, bottom_at=False, tall=DELETED_THUMB):
        """Lo quitado entero en x, y (y es su borde de abajo si bottom_at), de width y tall como mucho."""
        bottom = y if bottom_at else y + row_height(pieces, font, tall)
        boxes.extend(paint_pieces(painter, x, bottom, pieces, font, width, color, ink, tall, image_of))
    # las imágenes, de la hoja: la suya o, en «Código HTML», la de la hoja (CodeLook.images)
    image_of = getattr(edit.look, "images", None) or (lambda n: object_image(edit.document(), n))
    block = edit.cursorForPosition(QPoint(0, 0)).block()
    while block.isValid() and doc_layout.blockBoundingRect(block).top() - dy <= bottom:
        data = block.userData()
        if isinstance(data, Changes) and (data.above or data.below):
            layout = block.layout()
            origin = layout.position()
            last = layout.lineAt(layout.lineCount() - 1) if layout.lineCount() else None
            if data.below and last is not None:
                under = origin.y() + last.y() + last.height() + 3
                # en el margen de abajo de la hoja: la ilustración, de su alto como mucho (se cortaba por debajo)
                label(origin.x() + last.x() - dx + GAP, under - dy, data.pieces[1] or [data.below],
                      data.above[0][4] if data.above else edit.document().defaultFont(), last.width(),
                      tall=min(DELETED_THUMB, doc_layout.documentSize().height() - under - 2))
            for c, glyph, hidden, old, font, color_of in data.above:
                line = layout.lineForTextPosition(c or 0)
                if not line.isValid():
                    continue
                top = origin.y() + line.y() - dy
                left = origin.x() + line.x() - dx
                pieces = data.pieces[0] or [old]
                if c is None:  # una ilustración o un separador (o nada): a su izquierda, arriba, en su alto
                    label(left + GAP, top + 2, pieces, font, _x(line, 0) - line.x() - 2 * GAP,
                          tall=line.height() - 4)
                    continue
                room = line.ascent() - QFontMetrics(font).ascent()
                if room < GAP:
                    continue
                label(left + GAP, top + room - 1, pieces, font, line.width() - 2 * GAP, bottom_at=True)
                if hidden:  # la letra que abrió el hueco, en su tamaño y en su sitio
                    painter.setFont(font)
                    painter.setPen(color_of or ink)
                    painter.drawText(QPointF(origin.x() + _x(line, c) - dx, top + line.ascent()), glyph)
        if isinstance(data, Changes) and data.gone:
            layout = block.layout()
            origin = layout.position()
            for c, glyph, short, old, width, font, first, color_of in data.gone:
                line = layout.lineForTextPosition(c)
                if not line.isValid():
                    continue
                after = layout.lineForTextPosition(c + 1)
                end = (_x(line, c + 1) if after.isValid() and after.lineNumber() == line.lineNumber()
                       else _x(line, c) + QFontMetrics(font).horizontalAdvance(glyph) + width)
                x = origin.x() + (_x(line, c) if first else end - width) - dx
                y = origin.y() + line.y() - dy
                box = QRectF(x + GAP, y, width - 2 * GAP, line.height())
                strike = QFont(font)
                strike.setStrikeOut(True)
                painter.setFont(strike)
                painter.fillRect(box.adjusted(-2, 1, 2, -1), QColor(color))  # fondo rojo, como GitHub
                painter.setPen(ink)
                painter.drawText(box, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, short)
                boxes.append((box, old))
                if first:  # la primera letra, tras lo quitado, con su color (el de lo puesto si lo es)
                    painter.setFont(font)
                    painter.setPen(color_of or ink)
                    painter.drawText(QRectF(x + width, y, width + 80, line.height()),
                                     Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, glyph)
        block = block.next()


def removed_tip(edit, event):
    """Globo con lo quitado entero al pasar el ratón por su tachado; True si lo enseñó."""
    point = QPointF(edit.viewport().mapFromGlobal(event.globalPos()))
    hit = next((old for box, old in getattr(edit, "removed_boxes", []) if box.contains(point)), None)
    if hit:
        QToolTip.showText(event.globalPos(), f"Quitado: {hit}", edit)
    return bool(hit)


def text_beside(block, step):
    """El párrafo con texto más cercano antes (step -1) o después (step 1) de block; uno no válido si no hay."""
    other = block.previous() if step < 0 else block.next()
    while other.isValid() and not other.text().strip():
        other = other.previous() if step < 0 else other.next()
    return other


def code_group(block):
    """Como original_group en «Código HTML»: la línea con su línea de antes (Changes.original) y las nuevas que la
    siguen (Intro no les pasa el dato): una línea partida o añadida se compara con todas."""
    def known(b):
        return isinstance(b.userData(), Changes) and b.userData().original is not None
    first = block
    while not known(first) and first.previous().isValid():
        first = first.previous()
    if not known(first):
        return [block], 0
    group, b = [first], first.next()
    while b.isValid() and not known(b):
        group.append(b)
        b = b.next()
    return group, block.blockNumber() - first.blockNumber()


def watch_groups(look, group_of):
    """Al tocar un párrafo de un grupo (original_group, code_group), los demás del grupo se repintan también: lo
    quitado y lo puesto se reparten entre todos."""
    def changed(pos, removed, added):
        if not shiboken6.isValid(look):  # el CodeLook que CssEdit cambia por CssLook sigue conectado al borrarse
            return
        doc = look.document()
        if not look.changes or doc is None:  # setPlainText suelta los colores mientras carga: nada que repintar
            return
        first, last = doc.findBlock(pos), doc.findBlock(pos + added)
        touched = set()
        block = first
        while block.isValid():
            touched.add(block.blockNumber())
            if block == last:
                break
            block = block.next()
        others = {b.blockNumber() for n in touched for b in group_of(doc.findBlockByNumber(n))[0]} - touched
        if others:
            QTimer.singleShot(0, look, lambda: [look.rehighlightBlock(doc.findBlockByNumber(n)) for n in sorted(others)
                                                if doc.findBlockByNumber(n).isValid()])
    look.document().contentsChange.connect(changed)


def original_group(block):
    """([párrafos], n.º de block en ellos) de los seguidos que vienen del mismo original que block (Intro copia su
    origen al párrafo nuevo de abajo)."""
    f = block.blockFormat()
    key = (f.property(ORIGINAL), f.property(SOURCE))
    if key[0] is None:
        return [block], 0

    def same(b):
        return b.isValid() and (b.blockFormat().property(ORIGINAL), b.blockFormat().property(SOURCE)) == key
    first = block
    while same(first.previous()):
        first = first.previous()
    group, b = [], first
    while same(b):
        group.append(b)
        b = b.next()
    return group, block.blockNumber() - first.blockNumber()


def settle(document):
    """Maqueta la hoja entera ya. Qt lo hace a trozos, y pageCount() (que debería acabarla) deja párrafos sin
    líneas si a mitad cambia el ancho (aparece la barra de desplazamiento) o llega otro cambio: huecos con el texto
    «debajo» hasta ensanchar la hoja (Nageki 1: 319 de 361 párrafos al pasar de capítulo). Si queda alguno, se
    maqueta todo de nuevo, que no va a trozos."""
    document.pageCount()
    block = document.firstBlock()
    while block.isValid():
        if block.length() > 1 and not block.layout().lineCount():
            document.markContentsDirty(0, document.characterCount())
            return
        block = block.next()
