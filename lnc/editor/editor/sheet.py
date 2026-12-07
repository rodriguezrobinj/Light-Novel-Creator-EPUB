"""Hoja de edición Qt y resaltado del texto."""

import collections
import difflib
from pathlib import Path

import re

from PySide6.QtCore import QEvent, QMimeData, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetricsF,
    QImage,
    QPainter,
    QPalette,
    QPen,
    QTextCursor,
    QTextDocument,
    QTextOption,
    QKeySequence,
)
from PySide6.QtWidgets import QApplication, QTextEdit, QToolTip

from lnc.motor import convert
from lnc.qt import theme
from lnc.qt.qtk import u16

from .changes import (
    object_boxes,
    paint_removed,
    removed_tip,
    settle,
)
from .document import (
    DocumentMixin,
    _canonical,
    dump,
    insert_lines,
    load,
    objects_of,
)
from .formats import (
    CANON,
    FONT_SIZE,
    FRAMED,
    FRAME_KIND,
    FRAME_PAD,
    MIME,
    OPENING,
    ORIGINAL,
    TABLE_PAD,
    TABLE_ROW,
    VOID,
    VOID_CHAR,
    WHOLE,
)
from .objects import PictureMixin, _insert_object
from .sheet_editing import EditingMixin
from .sheet_formatting import FormattingMixin
from .sheet_lists import ListMixin
from .sheet_links import LinkMixin
from .sheet_look import Look, REPAINT_BATCH, table_columns
from .sheet_painter import PainterMixin


class Sheet(DocumentMixin, PictureMixin, FormattingMixin, ListMixin, LinkMixin, PainterMixin, EditingMixin, QTextEdit):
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
        self.box_style = "Sencillo"  # aspecto del recuadro por defecto (convert.BOX_STYLES)
        self.dark = None  # None: se deduce del fondo del tema; TextEditor lo fija al abrir o cambiar tema
        self.set_zoom(100)

    def is_dark(self):
        return (self.palette().color(self.backgroundRole()).lightness() < 128
                if self.dark is None else bool(self.dark))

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
        look.dark = self.is_dark()
        look.box_style = self.box_style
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
        doc = self.document()
        dx, dy = self.horizontalScrollBar().value(), self.verticalScrollBar().value()
        under = QPainter(self.viewport())
        self.paint_frames(under, doc, dx, dy, event.rect(), under=True)
        under.end()
        if self.look.changes and self.bars:  # «Mostrar cambios»: el párrafo cambiado, de fondo verde claro (GitHub)
            under = QPainter(self.viewport())
            tint = QColor(self.look.changes)
            tint.setAlpha(tint.alpha() // 3)
            width = doc.textWidth() if doc.textWidth() > 0 else self.viewport().width()
            for block in self.bars:
                if block.isValid() and block.document() is doc:
                    text = block.layout().boundingRect().translated(block.layout().position())
                    band = QRectF(doc.documentMargin() - 10 - dx, text.top() - 2 - dy,
                                  width - 2 * doc.documentMargin() + 20, text.height() + 4)
                    if band.intersects(QRectF(event.rect())):
                        under.fillRect(band, tint)
            under.end()
        if self.mark_current:  # debajo del texto: antes de que QTextEdit lo pinte
            block = self.textCursor().block()
            text = block.layout().boundingRect().translated(block.layout().position())  # el texto, sin márgenes
            margin = doc.documentMargin()
            width = doc.textWidth() if doc.textWidth() > 0 else self.viewport().width()
            band = QRectF(margin - 10 - dx, text.top() - 3 - dy, width - 2 * margin + 20, text.height() + 6)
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
        layout = doc.documentLayout()
        self.paint_frames(painter, doc, dx, dy, event.rect(), under=False)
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

    def paint_frames(self, painter, doc, dx, dy, area, under=False):
        """Cada grupo de párrafos seguidos en recuadro, con el aspecto de su tipo en el EPUB (juego, carta, nota,
        cita o sencillo). under=True pinta fondos y brillo antes del texto; under=False, los bordes encima."""
        width = doc.textWidth() if doc.textWidth() > 0 else self.viewport().width()
        margin, gap, palette = doc.documentMargin(), FRAME_PAD / 2, theme.frame_colors(self.is_dark())

        def draw(top, bottom, kind):
            actual = kind or ("juego" if self.box_style == "Pantalla de juego" else "")
            style = palette.get(actual, palette[""])
            rect = QRectF(margin + 2 - dx, top - dy, width - 2 * margin - 4, bottom - top)
            painter.save()
            if under:
                if actual == "juego":
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                    painter.setPen(Qt.PenStyle.NoPen)
                    for spread, alpha in ((9, 14), (7, 22), (5, 34), (3, 52), (2, 72), (1, 105)):
                        glow = QColor(style["glow"])
                        glow.setAlpha(alpha)
                        painter.setBrush(glow)
                        painter.drawRoundedRect(rect.adjusted(-spread, -spread, spread, spread),
                                                5 + spread * 0.5, 5 + spread * 0.5)
                    painter.setBrush(QColor(style["bg"]))
                    painter.drawRoundedRect(rect, 5, 5)
                elif actual == "carta" and "bg" in style:
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                    painter.setPen(Qt.PenStyle.NoPen)
                    painter.setBrush(QColor(style["bg"]))
                    painter.drawRoundedRect(rect, 3, 3)
                elif actual == "nota" and "bg" in style:
                    painter.fillRect(rect, QColor(style["bg"]))
            else:
                if actual == "carta":
                    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
                    painter.setPen(QColor(style["border"]))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    painter.drawRoundedRect(rect, 3, 3)
                elif actual == "nota":
                    painter.fillRect(QRectF(rect.left(), rect.top(), 4, rect.height()), QColor(style["border"]))
                elif actual == "cita":
                    painter.setPen(QColor(style["border"]))
                    painter.drawLine(QPointF(rect.left(), rect.top()), QPointF(rect.right(), rect.top()))
                    painter.drawLine(QPointF(rect.left(), rect.bottom()), QPointF(rect.right(), rect.bottom()))
                elif actual == "":
                    painter.setPen(QColor(style["border"]))
                    painter.setBrush(Qt.BrushStyle.NoBrush)
                    for inset in (0, 3):
                        painter.drawRect(rect.adjusted(inset, inset, -inset, -inset))
            painter.restore()

        block, top, bottom, kind = doc.firstBlock(), None, None, None
        while block.isValid():
            text = block.layout()
            y = text.position().y()
            framed = block.blockFormat().property(FRAMED)
            if top is not None and (not framed or (block.blockFormat().property(FRAME_KIND) or "") != kind):
                draw(top, bottom, kind)  # acaba el recuadro: el párrafo ya no va en uno, o va en uno de otro tipo
                top = None
            if framed:
                if top is None:
                    top, kind = y - gap, block.blockFormat().property(FRAME_KIND) or ""
                bottom = y + text.boundingRect().height() + gap
            if y - dy > area.bottom():  # lo de más abajo no se ve: el recuadro abierto sigue fuera de la vista
                break
            block = block.next()
        if top is not None:
            draw(top, bottom if not block.isValid() else max(bottom, area.bottom() + dy + 10), kind)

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
                # los bordes que la tabla no quitó (convert.TABLE_BORDERS), como convert.table_row en el EPUB
                gone = convert.table_options(f.property(TABLE_ROW))[1]
                bottom = text.position().y() + text.boundingRect().height() + TABLE_PAD / 2 - dy  # sin el espacio de la última
                first = not block.previous().blockFormat().property(TABLE_ROW)
                if ("sin-arriba" if first else "sin-horizontales") not in gone:
                    painter.drawLine(QPointF(left, top), QPointF(right, top))
                if not block.next().blockFormat().property(TABLE_ROW) and "sin-abajo" not in gone:
                    painter.drawLine(QPointF(left, bottom), QPointF(right, bottom))
                xs = [(x, top, bottom) for x, side in ((left, "sin-izquierda"), (right, "sin-derecha"))
                      if side not in gone]
                # la mitad de la raya por su ancho de letra: con la tabla centrada, Look ensancha a veces la « | »
                font = QFont(self.document().defaultFont())
                font.setBold(f.property(TABLE_ROW).startswith("table-head"))  # la cabecera, en negrita (Look)
                half = QFontMetricsF(font).horizontalAdvance("|") / 2
                for m in convert.TABLE_CELL.finditer(block.text()) if "sin-verticales" not in gone else ():
                    bar = u16(block.text(), m.start() + m.group().index("|"))
                    line = text.lineForTextPosition(bar)
                    if line.isValid():
                        right_x = line.cursorToX(bar + 1)[0]
                        x = text.position().x() - dx + min(line.cursorToX(bar)[0] + half,
                                                           (line.cursorToX(bar)[0] + right_x) / 2)
                        # fila partida en líneas (celda larga): la raya, solo en la línea de su « | »; de arriba
                        # abajo cruzaba el texto de las otras
                        y = text.position().y() + line.y() - dy
                        xs.append((x, top, bottom) if text.lineCount() == 1 else (x, y, y + line.height()))
                for x, y0, y1 in xs:
                    painter.drawLine(QPointF(x, y0), QPointF(x, y1))
            block = block.next()

    quiet = False  # la próxima carga (set_content o use) es de paso, por Reemplazar todo: sin maquetarla

    def set_zoom(self, percent):
        # En la hoja de estilo: la QSS de la ventana (9 pt para todo) pisaría un setFont o la fuente del documento
        self.setStyleSheet(f"QTextEdit#sheet {{ font-size: {FONT_SIZE * percent / 100:.1f}pt; }}")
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
        elif ctrl and alt and key == Qt.Key.Key_V and not (typed and typed.isprintable()):
            self.paste_plain()  # Ctrl+Mayús+V ya es pegar formato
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
        elif ((not mods and self.joins_blocks(key)) or (event.matches(QKeySequence.StandardKey.Cut)
                                                         and self.joins_blocks())):
            with self.lists_joined():  # solo entonces: los Retroceso sueltos siguen juntándose en un deshacer
                super().keyPressEvent(event)
        else:
            super().keyPressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.released.emit()

    def cut(self):
        self.keep_objects_apart()
        with self.lists_joined():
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
        self.join_lists(self.document(), cursor.position())  # lo pegado encima pudo dejar dos listas pegadas
        cursor.endEditBlock()
        self.setTextCursor(cursor)

    def paste_plain(self):
        """Pegar sin formato (Ctrl+Alt+V): solo el texto del portapapeles, sin cursiva, colores ni enlaces de
        Word o la web; cada línea, un párrafo."""
        text = QApplication.clipboard().text()
        if not text.strip():
            QApplication.beep()
            return
        mime = QMimeData()
        mime.setText(text)
        self.insertFromMimeData(mime)
