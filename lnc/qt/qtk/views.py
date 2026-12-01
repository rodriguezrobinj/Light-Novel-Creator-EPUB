"""Listas, vistas previas y miniaturas de páginas."""
import pymupdf
from PySide6.QtCore import (
    QEasingCurve, QEvent, QItemSelectionModel, QPoint, QPointF, QRectF, QSize, QTimer, Qt,
    QVariantAnimation, Signal,
)
from PySide6.QtGui import (
    QColor, QFontMetrics, QImage, QLinearGradient, QPainter, QPainterPath, QPalette, QPen, QPixmap, QPolygonF,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QHBoxLayout, QHeaderView, QLabel, QLayout, QPushButton, QScrollArea,
    QSizePolicy, QStyle, QStyleOptionViewItem, QStyledItemDelegate, QToolTip, QTreeWidget, QTreeWidgetItem, QWidget,
)

IID = Qt.ItemDataRole.UserRole       # fila -> su iid (el índice del bloque, como texto)
TAGS = Qt.ItemDataRole.UserRole + 1  # fila -> sus tags de aspecto


class _Branches(QStyledItemDelegate):
    """Celda con un margen a la izquierda donde se dibuja la flecha que une la fila con su capítulo:
    línea vertical que baja del capítulo y ▸ hacia cada fila suya, como las ramas de un árbol."""
    PAD = 18

    def paint(self, painter, option, index):
        tree = self.parent()
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        style = opt.widget.style()
        style.drawPrimitive(QStyle.PrimitiveElement.PE_PanelItemViewItem, opt, painter, opt.widget)
        opt.rect = option.rect.adjusted(self.PAD, 0, 0, 0)
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        shape = tree.branches.get(tree.itemFromIndex(index).data(0, IID))
        if not shape:
            return
        r = option.rect
        x, y = r.left() + 8, r.center().y()
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = opt.palette.color(QPalette.ColorRole.Text)
        color.setAlpha(150)
        painter.setPen(QPen(color, 1.2))
        if shape == "root":  # el origen: un punto en el capítulo y la línea que baja
            painter.setBrush(color)
            painter.drawEllipse(QPointF(x, y), 2.5, 2.5)
            painter.drawLine(x, y, x, r.bottom() + 1)
        else:
            painter.drawLine(x, r.top(), x, r.bottom() + 1 if shape == "mid" else y)
            painter.drawLine(x, y, x + 6, y)
            painter.setBrush(color)
            painter.drawPolygon(QPolygonF([QPointF(x + 6, y - 3.5), QPointF(x + 11, y), QPointF(x + 6, y + 3.5)]))
        painter.restore()


class RowList(QTreeWidget):
    """ttk.Treeview de una sola altura: filas con iid, columnas con nombre y tags de aspecto."""
    selected = Signal()            # <<TreeviewSelect>>
    pressed = Signal(object)       # <Button-1>: evento con .x e .y del viewport
    double_clicked = Signal(object)
    released = Signal(object)

    class Event:
        def __init__(self, pos):
            self.x, self.y = pos.x(), pos.y()

    def __init__(self, columns, headings, widths, stretch="title"):
        super().__init__()
        self.columns = list(columns)
        self.rows = {}   # iid -> QTreeWidgetItem
        # Filas fijas arriba (la portada): se ven y se eligen, pero no están en get_children, selection ni
        # identify_row, así la lógica de la ventana, que va por bloques del libro, no las ve
        self.pinned = set()
        self.looks = {}  # tag -> (fuente, color)
        self.branches = {}  # iid -> forma de su flecha de pertenencia (link)
        self.setColumnCount(len(columns))
        self.setHeaderLabels([headings[c] for c in columns])
        self.setRootIsDecorated(False)
        self.setUniformRowHeights(True)
        self.setAllColumnsShowFocus(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        header = self.header()
        header.setStretchLastSection(False)
        header.setDefaultAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        header.setTextElideMode(Qt.TextElideMode.ElideRight)  # una sola línea: sin partir títulos al estrechar
        for n, col in enumerate(columns):
            header.setSectionResizeMode(n, QHeaderView.ResizeMode.Stretch if col == stretch
                                        else QHeaderView.ResizeMode.Interactive)
            self.setColumnWidth(n, widths.get(col, 80))
            self.headerItem().setTextAlignment(n, (Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
                                               if col == stretch else Qt.AlignmentFlag.AlignCenter)
        self.stretch = stretch
        self._center_cols = tuple(n for n, col in enumerate(columns) if col != stretch)
        self.keys = {}  # (tecla, modificadores) -> función, antes que la búsqueda por teclado de Qt
        self.itemSelectionChanged.connect(self.selected)
        # Arrastre de una fila (la ventana pone drag_iid al pulsar en su título): sin guía no se veía hacia
        # dónde iba. Una línea marca dónde caerá, delante de drop_iid, y se desliza de una fila a otra
        self.drag_iid = self.drop_iid = None
        self.press_at = self.drag_pos = None
        self.slide = QVariantAnimation(self, duration=120, easingCurve=QEasingCurve.Type.OutCubic)
        self.slide.valueChanged.connect(lambda _: self.viewport().update())

    def bind_key(self, key, fn, modifiers=Qt.KeyboardModifier.NoModifier):
        self.keys[(key, modifiers)] = fn

    def full_text_at(self, pos):
        """Texto de la celda en pos (del viewport) si no cabe y Qt lo corta con «…»; None si cabe."""
        index = self.indexAt(pos)
        item = self.itemFromIndex(index) if index.isValid() else None
        if item is None:
            return None
        col = index.column()
        text = item.text(col)
        if not text:
            return None
        font = item.data(col, Qt.ItemDataRole.FontRole) or self.font()
        pad = _Branches.PAD if isinstance(self.itemDelegateForColumn(col), _Branches) else 0
        room = self.visualRect(index).width() - pad - 8  # márgenes de la celda (y flecha si la hay)
        return text if QFontMetrics(font).horizontalAdvance(text) > room else None

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.ToolTip:  # con la ventana estrecha, el título cortado se lee entero
            text = self.full_text_at(event.pos())
            if text:
                QToolTip.showText(event.globalPos(), text, self.viewport(), self.visualRect(self.indexAt(event.pos())))
                return True
        return super().viewportEvent(event)

    def keyPressEvent(self, event):
        mods = event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier
        fn = self.keys.get((event.key(), mods))
        if fn is None and mods == Qt.KeyboardModifier.ShiftModifier:  # con Mayús o Bloq Mayús: la misma letra
            fn = self.keys.get((event.key(), Qt.KeyboardModifier.NoModifier))
        if fn:
            fn()
        else:
            super().keyPressEvent(event)

    def mousePressEvent(self, event):
        super().mousePressEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.press_at = event.position().toPoint()
            self.pressed.emit(self.Event(self.press_at))

    def mouseDoubleClickEvent(self, event):
        super().mouseDoubleClickEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.double_clicked.emit(self.Event(event.position().toPoint()))

    def mouseMoveEvent(self, event):
        pos = event.position().toPoint()
        if not (self.drag_iid in self.rows and event.buttons() & Qt.MouseButton.LeftButton):
            super().mouseMoveEvent(event)
            return
        if self.drop_iid is None and (pos - (self.press_at or pos)).manhattanLength() < QApplication.startDragDistance():
            return  # un clic que tiembla no es un arrastre
        self.viewport().setCursor(Qt.CursorShape.ClosedHandCursor)
        self.drag_pos = pos
        self.viewport().update()  # la tarjeta sigue al ratón aunque la raya no cambie de fila
        bar, row = self.verticalScrollBar(), self.visualItemRect(self.rows[self.drag_iid]).height() or 20
        if pos.y() < row:  # cerca del borde: la lista se desplaza para llegar a las filas que no se ven
            bar.setValue(bar.value() - 1)
        elif pos.y() > self.viewport().height() - row:
            bar.setValue(bar.value() + 1)
        target = self.identify_row(pos.y())
        self.drop_to(target if target != self.drag_iid else None)
        # sin super(): la selección no sigue al ratón mientras se arrastra

    def drop_to(self, iid):
        """La guía pasa a la fila iid (None: en su sitio, sin guía), deslizándose desde donde estaba."""
        if iid == self.drop_iid:
            return
        y = float(self.visualItemRect(self.rows[iid]).top()) if iid else None
        if iid and self.drop_iid is not None:
            self.slide.stop()
            self.slide.setStartValue(self.slide.currentValue() if self.slide.currentValue() is not None else y)
            self.slide.setEndValue(y)
            self.slide.start()
        else:
            self.slide.stop()
            self.slide.setStartValue(y)
            self.slide.setEndValue(y)
        self.drop_iid = iid
        self.viewport().update()

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton:
            self.released.emit(self.Event(event.position().toPoint()))
            self.drag_iid = self.drop_iid = self.press_at = self.drag_pos = None
            self.slide.stop()
            self.viewport().unsetCursor()
            self.viewport().update()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not (self.drop_iid in self.rows and self.drag_iid in self.rows):
            return
        # Como las listas de Windows 11: la fila se levanta (queda tenue en su sitio) y una tarjeta con su título
        # sigue al ratón; una raya fina del acento marca dónde caerá
        pal = QApplication.palette()
        accent, card = pal.color(QPalette.ColorRole.Link), pal.color(QPalette.ColorRole.AlternateBase)
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        source = self.visualItemRect(self.rows[self.drag_iid])
        veil = QColor(card)
        veil.setAlpha(170)
        painter.fillRect(source, veil)
        running = self.slide.state() == QVariantAnimation.State.Running
        y = self.slide.currentValue() if running else self.visualItemRect(self.rows[self.drop_iid]).top()
        width = self.viewport().width()
        painter.setPen(QPen(accent, 2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        painter.drawLine(QPointF(8, y), QPointF(width - 8, y))
        item = self.rows[self.drag_iid]
        title_col = self.columns.index(self.stretch)
        metrics = QFontMetrics(item.font(title_col))
        title = metrics.elidedText(item.text(title_col), Qt.TextElideMode.ElideRight, max(80, width // 2))
        pos = self.drag_pos or QPoint(0, int(y))
        box = QRectF(0, 0, metrics.horizontalAdvance(title) + 24, source.height() + 8)
        box.moveTo(min(pos.x() + 14, width - box.width() - 4), pos.y() + 10)  # al lado del puntero, sin taparlo
        shadow = QColor(0, 0, 0, 40)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(shadow)
        painter.drawRoundedRect(box.translated(0, 2), 6, 6)
        painter.setBrush(card)
        painter.setPen(QPen(pal.color(QPalette.ColorRole.Mid), 1))
        painter.drawRoundedRect(box, 6, 6)
        painter.setFont(item.font(title_col))
        painter.setPen(item.foreground(title_col).color() if item.foreground(title_col).style() != Qt.BrushStyle.NoBrush
                       else pal.color(QPalette.ColorRole.Text))
        painter.drawText(box, Qt.AlignmentFlag.AlignCenter, title)
        painter.end()

    def _make_item(self, iid, values, tags):
        """Crea un ítem con sus alineaciones y tags antes de meterlo al árbol (evita señales dataChanged al insertar)."""
        item = QTreeWidgetItem([str(v) for v in values])
        item.setData(0, IID, iid)
        for n in self._center_cols:
            item.setTextAlignment(n, Qt.AlignmentFlag.AlignCenter)
        if tags:
            self._look(item, tags, fresh=True)
        return item

    def insert(self, parent, index, iid, values=(), tags=()):
        """Fila nueva; con parent, hija de esa fila (como Treeview: el informe agrupa sus avisos por tipo)."""
        item = self._make_item(iid, values, tags)
        if parent:
            self.setRootIsDecorated(True)  # la flecha para plegar el grupo
            if index == "end":
                self.rows[parent].addChild(item)
            else:
                self.rows[parent].insertChild(index, item)
        elif index == "end":
            self.addTopLevelItem(item)
        else:
            self.insertTopLevelItem(index, item)
        self.rows[iid] = item
        return iid

    def insert_batch(self, parent, rows):
        """Inserta de golpe una tanda de filas [(iid, values, tags)] bajo parent: evita notificar a Qt fila a fila."""
        if not rows:
            return
        if parent:
            self.setRootIsDecorated(True)
        items = []
        for iid, values, tags in rows:
            item = self._make_item(iid, values, tags)
            self.rows[iid] = item
            items.append(item)
        if parent:
            self.rows[parent].addChildren(items)
        else:
            self.addTopLevelItems(items)

    def delete(self, *iids):
        # Qt avisa del cambio de selección a mitad del borrado, con la fila a medio quitar: se avisa al final
        before = self.selection()
        self.blockSignals(True)
        if len(iids) == len(self.rows) - len(self.pinned) or (iids and set(iids) == set(self.get_children())):
            self.rows.clear()  # vaciar la lista: de golpe, no fila a fila, y las fijas (y las hijas)
            self.pinned.clear()
            self.clear()
        else:
            for iid in iids:
                item = self.rows.pop(iid)
                for n in range(item.childCount()):  # sus hijas se van con ella
                    self.rows.pop(item.child(n).data(0, IID), None)
                if item.parent():
                    item.parent().removeChild(item)
                else:
                    self.takeTopLevelItem(self.indexOfTopLevelItem(item))
        self.blockSignals(False)
        if self.selection() != before:
            self.selected.emit()

    def get_children(self, parent=""):
        if parent:
            item = self.rows[parent]
            return tuple(item.child(n).data(0, IID) for n in range(item.childCount()))
        rows = (self.topLevelItem(n).data(0, IID) for n in range(self.topLevelItemCount()))
        return tuple(iid for iid in rows if iid not in self.pinned)

    def pin(self, iid, values=(), tags=(), index=0):
        """Fila fija al principio de la lista (ver pinned); index: su sitio entre las fijas."""
        self.insert("", index, iid, values, tags)
        self.pinned.add(iid)

    def current(self):
        """La fila elegida, también si es una fija; "" sin ninguna."""
        items = self.selectedItems()
        return items[0].data(0, IID) if items else ""

    def exists(self, iid):
        return iid in self.rows

    def set(self, iid, column, value=None):
        n = self.columns.index(column)
        if value is None:
            return self.rows[iid].text(n)
        self.rows[iid].setText(n, str(value))
        return None

    def link(self, shapes, column):
        """Flechas de pertenencia en una columna: {iid: "root" (de ella cuelgan las siguientes), "mid" o "last"
        (cuelga de la fila de arriba con "root")}. Sustituye las de antes."""
        if not isinstance(self.itemDelegateForColumn(self.columns.index(column)), _Branches):
            self.setItemDelegateForColumn(self.columns.index(column), _Branches(self))
        self.branches = shapes
        self.viewport().update()

    def item(self, iid, tags=None):
        if tags is not None:
            self._look(self.rows[iid], tags)
        return {"tags": self.rows[iid].data(0, TAGS) or ()}

    def tag_configure(self, tag, font=None, foreground=None):
        self.looks[tag] = (font, QColor(foreground) if foreground else None)
        for item in self.rows.values():
            if tag in (item.data(0, TAGS) or ()):
                self._look(item, item.data(0, TAGS))

    def _look(self, item, tags, fresh=False):
        tags = tuple(tags)
        old = () if fresh else (item.data(0, TAGS) or ())
        item.setData(0, TAGS, tags)
        if not any(t in self.looks for t in tags + tuple(old)):
            return  # sin aspecto antes ni ahora: poner letra y color a cada celda era la mitad de llenar «Traducir…»
        # Como Tk, las etiquetas se suman: la letra de una y el color de otra (el grupo del informe: negrita y color)
        looks = [self.looks[t] for t in tags if t in self.looks]
        font, color = next((f for f, _ in looks if f), None), next((c for _, c in looks if c), None)
        for n in range(len(self.columns)):
            if font is not None:
                item.setFont(n, font)
            elif not fresh:
                item.setFont(n, self.font())
            if color is not None or not fresh:
                item.setData(n, Qt.ItemDataRole.ForegroundRole, color)

    def selection(self):
        return tuple(item.data(0, IID) for item in self.selectedItems() if item.data(0, IID) not in self.pinned)

    def selection_set(self, iid):
        # Como Tk, sustituye la selección: con selección múltiple, Qt sumaría la fila si hay Ctrl pulsado
        flags = QItemSelectionModel.SelectionFlag
        if self.rows[iid].parent():
            self.rows[iid].parent().setExpanded(True)  # una hija elegida se ve
        self.setCurrentItem(self.rows[iid], 0, flags.ClearAndSelect | flags.Rows)

    def see(self, iid):
        self.scrollToItem(self.rows[iid])

    def index(self, iid):
        item = self.rows[iid]
        return item.parent().indexOfChild(item) if item.parent() else self.indexOfTopLevelItem(item)

    def bbox(self, iid, column):
        """(x, y, ancho, alto) de una celda en el viewport: para que las pruebas hagan clic en ella."""
        rect, n = self.visualItemRect(self.rows[iid]), self.columns.index(column)
        return self.columnViewportPosition(n), rect.y(), self.columnWidth(n), rect.height()

    def identify_row(self, y, pinned=False):
        item = self.itemAt(QPoint(4, y))
        iid = item.data(0, IID) if item else ""
        return iid if pinned or iid not in self.pinned else ""

    def identify_column(self, x):
        n = self.header().logicalIndexAt(x)
        return f"#{n + 1}" if n >= 0 else ""


def qimage(pix, ink=None):
    """Pixmap de PyMuPDF -> QImage (copia: la memoria del pixmap se libera con él). Lo transparente va sobre
    blanco, como en una página: quitando sin más el canal alfa salía negro (el separador dibujado de Eminence 7
    era un cuadro negro en el editor). Con ink, la forma se pinta de ese color sobre fondo transparente: un
    adorno se ve como un símbolo del texto, no como una foto con fondo blanco."""
    if ink and not pix.alpha:  # adorno opaco, oscuro sobre blanco (las calaveras de Megami): lo oscuro es la forma
        shape = pymupdf.Pixmap(pymupdf.csGRAY, pix) if pix.n != 1 else pymupdf.Pixmap(pix, 0)
        shape.invert_irect()
        pix = pymupdf.Pixmap(pymupdf.Pixmap(pymupdf.csRGB, pix) if pix.n != 3 else pix, shape)
    if pix.alpha:
        if pix.n != 4:  # gris o CMYK con alfa: a RGB con alfa
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        image = QImage(pix.samples, pix.width, pix.height, pix.stride, QImage.Format.Format_RGBA8888_Premultiplied)
        out = QImage(pix.width, pix.height, QImage.Format.Format_ARGB32_Premultiplied if ink
                     else QImage.Format.Format_RGB888)
        out.fill(QColor(0, 0, 0, 0) if ink else QColor("white"))
        painter = QPainter(out)
        painter.drawImage(0, 0, image)
        if ink:
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)  # la forma, del color ink
            painter.fillRect(out.rect(), QColor(ink))
        painter.end()
        return out
    if pix.n not in (1, 3):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    form = QImage.Format.Format_Grayscale8 if pix.n == 1 else QImage.Format.Format_RGB888
    return QImage(pix.samples, pix.width, pix.height, pix.stride, form).copy()


class ArrowButton(QPushButton):
    """Botón ◀ ▶ dibujado a trazos con el color del texto del tema: el glifo de texto se veía pixelado a 9 pt.
    direction: -1 a la izquierda, 1 a la derecha; double: dos flechas (de capítulo en capítulo)."""

    def __init__(self, direction, command, tip="", double=False, size=6, subtle=False):
        super().__init__()
        self.direction, self.double, self.arrow, self.subtle = direction, double, size, subtle
        self.setToolTip(tip)
        self.setFixedWidth(36)
        self.clicked.connect(lambda: command())

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        group = QPalette.ColorGroup.Active if self.isEnabled() else QPalette.ColorGroup.Disabled
        role = QPalette.ColorRole.PlaceholderText if self.subtle and not self.underMouse() else QPalette.ColorRole.ButtonText
        painter.setPen(QPen(self.palette().color(group, role), 1.6, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        d, half = self.direction, self.arrow / 2
        x, y = self.width() / 2, self.height() / 2
        for dx in ((-half * 0.8, half * 0.8) if self.double else (0,)):
            tip = x + dx + d * half / 2
            painter.drawPolyline([QPointF(tip - d * half, y - self.arrow * 0.75), QPointF(tip, y),
                                  QPointF(tip - d * half, y + self.arrow * 0.75)])
        painter.end()


class Shimmer(QWidget):
    """Esqueleto de carga encima de un widget: barras grises con un brillo que las recorre, para que se vea que
    algo llega. bars(ancho, alto) da los rectángulos que se pintan."""

    def __init__(self, target, bars):
        super().__init__(target)
        self.bars, self.phase, self.colors = bars, 0.0, (QColor(), QColor())
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.timer = QTimer(self, interval=40)
        self.timer.timeout.connect(self.tick)
        target.installEventFilter(self)
        self.hide()

    def eventFilter(self, obj, event):
        if event.type() == QEvent.Type.Resize:
            self.setGeometry(obj.rect())
        return False

    def start(self, base, shine):
        self.colors = QColor(base), QColor(shine)
        self.setGeometry(self.parentWidget().rect())
        self.raise_()
        self.show()
        self.timer.start()

    def stop(self):
        self.timer.stop()
        self.hide()

    def tick(self):
        self.phase = (self.phase + 0.025) % 1.6  # pasa y descansa un momento fuera de la vista
        self.update()

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        base, shine = self.colors
        x, band = (self.phase - 0.3) * self.width(), max(80, self.width() * 0.25)
        glow = QLinearGradient(x - band, 0, x + band, 0)  # fuera de la franja queda el gris de base
        glow.setColorAt(0, base)
        glow.setColorAt(0.5, shine)
        glow.setColorAt(1, base)
        path = QPainterPath()
        for rect in self.bars(self.width(), self.height()):
            path.addRoundedRect(rect, 4, 4)
        painter.fillPath(path, glow)
        painter.end()


class Preview(QLabel):
    """Hoja de tamaño fijo con una página centrada, o en blanco con un aviso tenue."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setAlignment(Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignTop)
        # La hoja no impone tamaño a la ventana: se dibuja a la medida del sitio que le dejan (App.box_size)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.image, self.message, self.sheet, self.marks = None, "", False, []
        self.size_ = (0, 0)

    def show_blank(self, size, text, colors):
        width, height = size
        pixmap = QPixmap(width, height)
        pixmap.fill(QColor(colors["sheet"]))
        painter = QPainter(pixmap)
        painter.setPen(QColor(colors["sheet_line"]))
        painter.drawRect(0, 0, width - 1, height - 1)
        painter.setPen(QColor(colors["hint"]))
        painter.drawText(pixmap.rect().adjusted(20, 0, -20, 0),
                         Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, text)
        painter.end()
        self.setPixmap(pixmap)
        self.size_ = size
        self.image, self.message, self.sheet, self.marks = None, text, True, []

    def show_image(self, size, image, marks=()):
        """image centrada; marks: [(QRectF en píxeles de la imagen, color)]. Devuelve el desplazamiento."""
        width, height = size
        pixmap = QPixmap(width, height)
        pixmap.fill(Qt.GlobalColor.transparent)
        x, y = (width - image.width()) // 2, (height - image.height()) // 2
        painter = QPainter(pixmap)
        painter.drawImage(x, y, image)
        for rect, color in marks:
            painter.setPen(QPen(QColor(color), 2))
            painter.drawRect(rect.translated(x, y))
        painter.end()
        self.setPixmap(pixmap)
        self.size_ = size
        self.image, self.message, self.sheet, self.marks = image, "", False, list(marks)
        return x, y


class Strip(QScrollArea):
    """Tira horizontal de miniaturas del PDF con un borde de color por página."""
    clicked = Signal(int)

    def __init__(self, height):
        super().__init__()
        self.height_ = height
        self.setWidgetResizable(True)
        self.setFixedHeight(height + 30)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget()
        self.row = QHBoxLayout(inner)
        self.row.setContentsMargins(4, 4, 4, 4)
        self.row.setSpacing(6)
        # Del tamaño justo de sus miniaturas: ajustado por la tira, cada tanda nueva apretaba la fila con el ancho
        # viejo y todas se movían y pisaban un momento (parpadeo de las portadas anchas al cargar)
        self.row.setSizeConstraint(QLayout.SizeConstraint.SetFixedSize)
        self.row.addStretch(1)
        self.setWidget(inner)
        self.labels, self.colors, self.tips, self.current, self.shown, self.blanks = {}, {}, {}, None, None, []

    def clear(self):
        for label in list(self.labels.values()) + self.blanks:
            label.hide()  # deleteLater espera al bucle de eventos: mientras, se veían las del libro anterior
            label.deleteLater()
        self.labels, self.colors, self.tips, self.current, self.shown, self.blanks = {}, {}, {}, None, None, []

    def placeholders(self, count, width, color):
        """Rectángulos tenues mientras no hay miniaturas: la tira no queda como un hueco."""
        if self.labels or self.blanks:
            return
        for _ in range(count):
            label = QLabel()
            label.setFixedSize(width, self.height_)
            label.setStyleSheet(f"background: {color}; border-radius: 3px;")
            self.row.insertWidget(self.row.count() - 1, label)
            self.blanks.append(label)

    def add(self, n, image, color, tip=""):
        for label in self.blanks:
            label.hide()  # ocultar ya: deleteLater los dejaba un fotograma junto a las miniaturas nuevas
            label.deleteLater()
        self.blanks = []
        label = QLabel()
        label.setPixmap(QPixmap.fromImage(image))
        label.setFixedSize(image.width() + 6, image.height() + 6)
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        label.mousePressEvent = lambda _, n=n: self.clicked.emit(n)
        label.setCursor(Qt.CursorShape.PointingHandCursor)
        self.row.insertWidget(self.row.count() - 1, label)
        self.labels[n], self.colors[n], self.tips[n] = label, color, tip
        self._border(n)

    def _border(self, n):
        current = n == self.current
        color = "#f08c00" if current else self.colors[n]
        self.labels[n].setStyleSheet(f"border: 3px solid {color or 'transparent'}; border-radius: 3px;")
        # El color no va solo: la ayuda siempre indica el número de página y si es la visible ahora
        base = self.tips.get(n) or f"Página {n + 1}"
        self.labels[n].setToolTip(f"{base} · Página que se ve ahora" if current else base)

    def mark(self, n):
        """Destaca la miniatura de la página que muestra la vista previa."""
        old, self.current = self.current, n
        if n == old and self.shown == n:  # ya marcada y visible: no volver a desplazar la tira en cada tanda
            return
        if old != n and old in self.labels:
            self._border(old)
        if n in self.labels:
            self._border(n)
            self.shown = n
            if self.widget() and self.widget().layout():
                self.widget().layout().activate()  # geometría al día antes de desplazar (sin salto a x=0)
            self.ensureWidgetVisible(self.labels[n])

    def outline(self, n):
        return self.colors.get(n, "")


def scaled_jpeg(data, width, height):
    """Una lámina JPEG ya reducida a caber en width×height, o None si no es JPEG o Qt no la lee. Qt la descodifica
    a 1/2, 1/4 u 1/8 de su tamaño: 2,4 veces más rápido que entera con MuPDF (las 15 de Strange Grief 1, 0,3 s)."""
    if data[:2] != b"\xff\xd8":
        return None
    from PySide6.QtCore import QBuffer, QByteArray
    from PySide6.QtGui import QImageReader
    buffer = QBuffer()
    buffer.setData(QByteArray(data))
    reader = QImageReader(buffer, b"jpeg")
    size = reader.size()
    if not size.isValid():
        return None
    if size.width() > width or size.height() > height:
        size.scale(QSize(width, height), Qt.AspectRatioMode.KeepAspectRatio)
        reader.setScaledSize(size)
    image = reader.read()
    return None if image.isNull() else image
