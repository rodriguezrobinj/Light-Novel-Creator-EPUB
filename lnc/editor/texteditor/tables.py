"""«Tabla…» del editor: la cuadrícula para escribir y unir celdas, el formato (alineación del texto,
también en vertical, y bordes) y la vista previa de cómo sale en el EPUB."""

import html
import math
import re

import shiboken6
from PySide6.QtCore import QEvent, QObject, QRect, QSize, Qt, QTimer
from PySide6.QtGui import QAbstractTextDocumentLayout, QBrush, QColor, QFont, QPalette, QTextBlockFormat, QTextCursor, QTextDocument, QTextLength, QTextOption, QTextTable
from PySide6.QtWidgets import (
    QAbstractItemDelegate,
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QCheckBox,
    QColorDialog,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QMenu,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QSplitter,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QToolButton,
    QVBoxLayout,
    QWidget,
    QWidgetAction,
)

from lnc.editor import editor
from lnc.motor import convert
from lnc.qt import theme
from lnc.qt.qtk import Dialog, after
from lnc.qt.qtk import button as _button, label as _label, row as _row
from . import frames, rich_inline, table_borders

# plantilla -> (cabecera, filas, opciones de convert.TABLE_OPTIONS)
TEMPLATES = {
    "Personalizada": None,
    "Pantalla de estado": (True, [["Atributo", "Valor"], ["Nombre", ""], ["Nivel", "1"], ["HP / MP", "100 / 50"]],
                           ["sin-verticales"]),
    "Ficha de personaje": (True, [["Campo", "Detalle"], ["Nombre", ""], ["Título / Clase", ""], ["Habilidades", ""]],
                           []),
    "Habilidades": (True, [["Habilidad", "Nivel", "Efecto"], ["", "1", ""], ["", "1", ""]], []),
    "Lista sin bordes": (False, [["Objeto", "Cantidad"], ["Poción", "3"], ["Espada corta", "1"]],
                         list(convert.TABLE_BORDERS)),
}
ALIGNS = {"Izquierda": "i", "Centro": "c", "Derecha": "d", "Justificado": "j"}  # botón -> convert.CELL_ALIGNS
# la alineación de cada celda se guarda en la de su casilla de la cuadrícula
QT_ALIGN = {"i": Qt.AlignmentFlag.AlignLeft, "c": Qt.AlignmentFlag.AlignHCenter, "d": Qt.AlignmentFlag.AlignRight,
            "j": Qt.AlignmentFlag.AlignJustify}
VALIGNS = {"Arriba": "a", "En medio": "m", "Abajo": "b"}  # botón -> convert.CELL_VALIGNS
QT_VALIGN = {"a": Qt.AlignmentFlag.AlignTop, "m": Qt.AlignmentFlag.AlignVCenter, "b": Qt.AlignmentFlag.AlignBottom}
BORDER_PRESETS = convert.BORDER_PRESETS


class RichCell(QStyledItemDelegate):
    """Pinta cada casilla con su formato enriquecido, calcula su altura real sin recortar texto y abre un editor
    enriquecido (sin mostrar código HTML) al editar."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._active = None

    def active_editor(self):
        return self._active if self._active is not None and shiboken6.isValid(self._active) else None

    @staticmethod
    def _text_insets(option):
        """Relleno horizontal y vertical efectivo (QSS de QTableWidget::item + margen de foco) que aplica paint()."""
        widget = option.widget
        style = widget.style() if widget is not None else QApplication.style()
        probe = QStyleOptionViewItem(option)
        probe.text = ""
        probe.rect = QRect(0, 0, 400, 400)
        sub = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, probe, widget)
        margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, None, widget) + 1
        h_inset = max(0, 400 - sub.width()) + 2 * margin
        v_inset = max(0, 400 - sub.height()) + 6  # los +3/-3 de box.adjust en paint()
        return h_inset, v_inset

    @staticmethod
    def _cell_bg_and_ink(option, index, selected=False):
        """Color de fondo real de la casilla y tinta de contraste adecuada."""
        if selected:
            return (option.palette.color(QPalette.ColorRole.Highlight),
                    option.palette.color(QPalette.ColorRole.HighlightedText))
        bg = index.data(Qt.ItemDataRole.BackgroundRole)
        bg_c = bg.color() if isinstance(bg, QBrush) else (bg if isinstance(bg, QColor) else QColor())
        if bg_c.isValid() and bg_c.alpha() > 0:
            lum = 0.299 * bg_c.red() + 0.587 * bg_c.green() + 0.114 * bg_c.blue()
            return bg_c, QColor("#1a1a1a") if lum >= 150 else QColor("#ececec")
        alt = bool(option.features & QStyleOptionViewItem.ViewItemFeature.Alternate)
        role = QPalette.ColorRole.AlternateBase if alt else QPalette.ColorRole.Base
        return option.palette.color(role), option.palette.color(QPalette.ColorRole.Text)

    @staticmethod
    def _build_doc(text, font, alignment, width, bg_color=None):
        doc = QTextDocument()
        doc.setDefaultFont(font)
        doc.setDocumentMargin(0)
        text_opt = QTextOption(alignment & Qt.AlignmentFlag.AlignHorizontal_Mask)
        text_opt.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        doc.setDefaultTextOption(text_opt)
        rich_inline.load_markup_doc(doc, [text], bg_color=bg_color)
        doc.setTextWidth(max(40, width))
        return doc

    def sizeHint(self, option, index):
        text = index.data() or ""
        option = QStyleOptionViewItem(option)
        self.initStyleOption(option, index)
        widget = option.widget
        width = option.rect.width()
        if isinstance(widget, QTableWidget):
            r, c = index.row(), index.column()
            span = max(1, widget.columnSpan(r, c))
            width = sum(widget.columnWidth(cc) for cc in range(c, min(c + span, widget.columnCount())))
        if width <= 0:
            width = 160
        h_inset, v_inset = self._text_insets(option)
        doc = self._build_doc(text, option.font, option.displayAlignment, max(40, width - h_inset))
        return QSize(int(doc.idealWidth()) + h_inset + 2, max(28, math.ceil(doc.size().height()) + v_inset + 4))

    def paint(self, painter, option, index):
        text = index.data() or ""
        if not text:
            return super().paint(painter, option, index)
        option = QStyleOptionViewItem(option)
        self.initStyleOption(option, index)
        option.text = ""
        style = option.widget.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter, option.widget)
        box = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, option.widget)
        margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, None, option.widget) + 1  # el de Qt
        box.adjust(margin, 3, -margin, -3)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        bg_c, ink = self._cell_bg_and_ink(option, index, selected=selected)
        doc = self._build_doc(text, option.font, option.displayAlignment, box.width(), bg_color=bg_c)
        v = option.displayAlignment & Qt.AlignmentFlag.AlignVertical_Mask
        top = box.top() + {Qt.AlignmentFlag.AlignVCenter: (box.height() - doc.size().height()) / 2,
                           Qt.AlignmentFlag.AlignBottom: box.height() - doc.size().height()}.get(v, 0)
        context = QAbstractTextDocumentLayout.PaintContext()
        context.palette.setColor(QPalette.ColorRole.Text, ink)
        painter.save()
        painter.translate(box.left(), max(top, box.top()))
        painter.setClipRect(0, 0, box.width(), box.height())
        doc.documentLayout().draw(painter, context)
        painter.restore()

    def _finish_editor(self, ed, action):
        if not shiboken6.isValid(ed) or getattr(ed, "_finished", False):
            return
        ed._finished = True
        if action == "cancel":
            self.closeEditor.emit(ed, QAbstractItemDelegate.EndEditHint.RevertModelCache)
            return
        self.commitData.emit(ed)
        hint = {
            "next": QAbstractItemDelegate.EndEditHint.EditNextItem,
            "prev": QAbstractItemDelegate.EndEditHint.EditPreviousItem,
        }.get(action, QAbstractItemDelegate.EndEditHint.NoHint)
        self.closeEditor.emit(ed, hint)

    def createEditor(self, parent, option, index):
        option = QStyleOptionViewItem(option)
        self.initStyleOption(option, index)
        bg_c, ink = self._cell_bg_and_ink(option, index, selected=False)
        acc = option.palette.color(QPalette.ColorRole.Highlight).name()
        sel_ink = option.palette.color(QPalette.ColorRole.HighlightedText).name()
        ed = rich_inline.RichInlineEdit(parent, single_cell=True, bg_color=bg_c)
        ed.setFont(option.font)
        ed.setStyleSheet(
            f"QTextEdit {{ background: {bg_c.name()}; color: {ink.name()}; border: 1px solid {acc}; "
            f"padding: 3px 6px; selection-background-color: {acc}; selection-color: {sel_ink}; }}"
        )
        ed._cell_pos = (index.row(), index.column())
        ed._h_align = option.displayAlignment & Qt.AlignmentFlag.AlignHorizontal_Mask
        ed._v_inset = self._text_insets(option)[1]
        self._active = ed
        ed.destroyed.connect(lambda *_: setattr(self, "_active", None) if self._active is ed else None)
        ed.commit_requested.connect(lambda action, w=ed: self._finish_editor(w, action))

        def grow():
            table = self.parent()
            if not isinstance(table, QTableWidget) or not shiboken6.isValid(ed) or not shiboken6.isValid(table):
                return
            r, c = ed._cell_pos
            if r >= table.rowCount() or c >= table.columnCount():
                return
            ed.document().setTextWidth(max(40, ed.viewport().width()))
            needed = max(28, math.ceil(ed.document().size().height()) + ed._v_inset + 4)
            rs = max(1, table.rowSpan(r, c))
            cur_sum = sum(table.rowHeight(rr) for rr in range(r, min(r + rs, table.rowCount())))
            if needed > cur_sum:
                extra = math.ceil((needed - cur_sum) / rs)
                for rr in range(r, min(r + rs, table.rowCount())):
                    table.setRowHeight(rr, table.rowHeight(rr) + extra)
                rect = table.visualRect(table.model().index(r, c))
                if rect.isValid():
                    ed.setGeometry(rect)

        ed.document().contentsChanged.connect(grow)
        return ed

    def setEditorData(self, editor_widget, index):
        if not isinstance(editor_widget, rich_inline.RichInlineEdit):
            return super().setEditorData(editor_widget, index)
        text = index.data() or ""
        editor_widget.set_markup(text)
        h_align = getattr(editor_widget, "_h_align", Qt.AlignmentFlag.AlignLeft)
        bf = QTextBlockFormat()
        bf.setAlignment(h_align)
        cur = QTextCursor(editor_widget.document())
        cur.select(QTextCursor.SelectionType.Document)
        cur.mergeBlockFormat(bf)
        editor_widget.selectAll()

    def setModelData(self, editor_widget, model, index):
        if not isinstance(editor_widget, rich_inline.RichInlineEdit):
            return super().setModelData(editor_widget, model, index)
        model.setData(index, editor_widget.markup(), Qt.ItemDataRole.EditRole)

    def updateEditorGeometry(self, editor_widget, option, index):
        editor_widget.setGeometry(option.rect)

    def eventFilter(self, editor_widget, event):
        if isinstance(editor_widget, rich_inline.RichInlineEdit) and event.type() == QEvent.Type.KeyPress:
            return False  # RichInlineEdit gestiona Intro, Mayús+Intro, Tab, Esc y Ctrl+B/I directamente
        return super().eventFilter(editor_widget, event)


def show(ed, found=None, start_tab=0, start_border_scope=0):
    """Crea una tabla tras el párrafo del cursor o, con found (Sheet.table_at), cambia o quita esa. Un deshacer."""
    win = Dialog(ed.win)
    win.setWindowTitle("Editar tabla" if found else "Tabla")
    win.resize(1060, 680)
    colors = theme.colors(ed.app.dark)
    init_rows = found[2] if found else [["Columna 1", "Columna 2"], ["Celda 1", "Celda 2"], ["Celda 1", "Celda 2"]]
    init_head = found[3] if found else True
    init_options = found[4] if found else []
    init_aligns = found[5] if found else []
    init_valigns = found[6] if found else []
    init_spans = found[7] if found else None
    init_heights = found[8] if found else None
    init_table = editor.table_of(found[0]) if found else None
    init_bgs = editor.table_cell_bgs(init_table) if init_table is not None else []
    init_cell_borders = editor.table_cell_borders(init_table) if init_table is not None else []
    chosen_colors = convert.table_colors(init_options)  # {fondo/borde/texto/brillo: '#rrggbb'|'none'}
    columns, rows = QSpinBox(), QSpinBox()
    columns.setRange(1, 8)
    rows.setRange(1, 40)
    columns.setFixedWidth(74)
    rows.setFixedWidth(74)
    head = QCheckBox("Primera fila de cabecera")
    head.setChecked(init_head)
    template = QComboBox()
    template.addItems(list(TEMPLATES))
    template.setMinimumWidth(150)
    style_box = QComboBox()
    style_box.addItem("Normal", "")
    for code, label in convert.TABLE_STYLES.items():
        style_box.addItem(label, code)
    style_box.setMinimumWidth(145)
    style_box.setToolTip("Aspecto de la tabla en el EPUB y en la hoja")
    grid = QTableWidget(len(init_rows), 1)
    grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    grid.setWordWrap(True)
    grid.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
    grid.setAlternatingRowColors(True)
    delegate = RichCell(grid)
    grid.setItemDelegate(delegate)
    grid.setStyleSheet(f"QTableWidget {{ gridline-color: {colors['line']}; }}")  # el tema las esconde

    # Formato: alineación de las celdas elegidas (botones, uno a la vez) y cada borde que se ve (casillas)
    aligns = QButtonGroup(win)
    for n, name in enumerate(ALIGNS):
        aligns.addButton(QPushButton(name, objectName="chip", checkable=True), n)  # el elegido, marcado con el acento
    valigns = QButtonGroup(win)
    for n, name in enumerate(VALIGNS):
        valigns.addButton(QPushButton(name, objectName="chip", checkable=True), n)
    borders = {option: QCheckBox(label) for option, label in convert.TABLE_BORDERS.items()}
    for option, box in borders.items():
        box.setToolTip(f"Borde: {box.text().lower()}")

    widths = [o for o in init_options if convert.COL_WIDTHS.fullmatch(o)]  # los de arrastrar los bordes en la hoja
    table_style = ""

    border_style_box = QComboBox()
    border_style_box.addItem("Sólido", "")
    for code, label in convert.TABLE_BORDER_STYLES.items():
        border_style_box.addItem(label, code)
    border_style_box.setMinimumWidth(145)
    border_style_box.setCurrentIndex(max(0, border_style_box.findData(convert.table_border_style(init_options))))

    width_box = QComboBox()
    for pct in (100, 90, 80, 70, 60, 50):
        width_box.addItem(f"{pct} %", pct)
    init_w = convert.table_width(init_options)
    if width_box.findData(init_w) < 0:
        width_box.addItem(f"{init_w} %", init_w)
    width_box.setMinimumWidth(86)
    width_box.setCurrentIndex(max(0, width_box.findData(init_w)))

    pos_box = QComboBox()
    pos_box.addItem("Izquierda", "")
    for code, label in convert.TABLE_POS.items():
        pos_box.addItem(label, code)
    pos_box.setMinimumWidth(115)
    pos_box.setCurrentIndex(max(0, pos_box.findData(convert.table_pos(init_options))))

    def options():
        """Conserva estilo, anchos, bordes, estilo de borde, ancho/posición y colores."""
        kept = [o for o in widths if convert.col_widths([o], grid.columnCount())]
        if table_style:
            kept.append(table_style)
        if bstyle := border_style_box.currentData():
            kept.append(bstyle)
        if (w_val := width_box.currentData()) and int(w_val) < 100:
            kept.append(f"ancho-{int(w_val)}")
            if p_val := pos_box.currentData():
                kept.append(p_val)
        for name in convert.FRAME_COLORS:
            val = chosen_colors.get(name)
            if name == "brillo" and val == "none":
                kept.append(convert.NO_GLOW)
            elif val:
                kept.append(f"{name}-{val.lstrip('#').lower()}")
        return [option for option, box in borders.items() if not box.isChecked()] + kept

    def letter(item):
        flags = item.textAlignment() if item is not None else 0
        return next((code for code, qt in QT_ALIGN.items() if code != "i" and flags & qt == qt), "i")

    def vletter(item):
        flags = item.textAlignment() if item is not None else 0
        return next((code for code, qt in QT_VALIGN.items() if code != "a" and flags & qt == qt), "a")

    def rectangles():
        """Qt da el mismo tamaño en las posiciones tapadas; solo interesa el origen de cada rectángulo."""
        cells, covered = [], set()
        for r in range(grid.rowCount()):
            for c in range(grid.columnCount()):
                if (r, c) in covered:
                    continue
                height, width = grid.rowSpan(r, c), grid.columnSpan(r, c)
                cells.append((r, c, height, width))
                if height > 1 or width > 1:
                    covered.update((rr, cc) for rr in range(r, r + height) for cc in range(c, c + width))
        return cells

    def starts(r):
        return [c for rr, c, _, _ in rectangles() if rr == r]

    def row_spans(r):
        """Columnas que ocupa cada celda de la fila r."""
        return [max(1, grid.columnSpan(r, c)) for c in starts(r)]

    def row_heights(r):
        return [grid.rowSpan(r, c) for c in starts(r)]

    def letters(r):
        """Letras de alineación (convert.CELL_ALIGNS) de la fila r, una por celda."""
        return "".join(letter(grid.item(r, c)) for c in starts(r))

    def vletters(r):
        """Letras de alineación vertical (convert.CELL_VALIGNS) de la fila r, una por celda."""
        return "".join(vletter(grid.item(r, c)) for c in starts(r))

    def align_items(code, items, vcode=None):
        """Alineación code (y, si viene, la vertical vcode) en las casillas: la otra se queda."""
        for item in items:
            if item is not None:
                item.setTextAlignment(QT_ALIGN[code or letter(item)] | QT_VALIGN[vcode or vletter(item)])

    def chosen_items():
        return grid.selectedItems() or [grid.currentItem()]

    def align_chosen(n):
        """Botón de alineación: a las celdas elegidas (Ctrl+A, toda la tabla)."""
        align_items(list(ALIGNS.values())[n], chosen_items())

    def valign_chosen(n):
        align_items(None, chosen_items(), list(VALIGNS.values())[n])

    def show_align():
        aligns.button(list(ALIGNS.values()).index(letter(grid.currentItem()))).setChecked(True)
        valigns.button(list(VALIGNS.values()).index(vletter(grid.currentItem()))).setChecked(True)

    def merge_chosen():
        """Une el rectángulo elegido y separa los textos con saltos si abarca varias filas."""
        for box in grid.selectedRanges():
            cells = rectangles()
            bounds = convert.table_rectangle(box.topRow(), box.leftColumn(), box.rowCount(), box.columnCount(), cells)
            if bounds is None:
                continue
            top, left, height, width = bounds
            # Conservar los bordes propios de los lados exteriores del rectángulo unido
            merged_cb = {}
            tl_cb = (grid.item(top, left).data(table_borders.CELL_BORDER_ROLE) or {}) if grid.item(top, left) else {}
            bl_cb = (grid.item(top + height - 1, left).data(table_borders.CELL_BORDER_ROLE) or {}) if grid.item(top + height - 1, left) else {}
            tr_cb = (grid.item(top, left + width - 1).data(table_borders.CELL_BORDER_ROLE) or {}) if grid.item(top, left + width - 1) else {}
            for side, src in (("top", tl_cb), ("left", tl_cb), ("bottom", bl_cb), ("right", tr_cb)):
                if side in src:
                    merged_cb[side] = dict(src[side])
            texts = []
            for r, c, h, w in cells:
                if top <= r < top + height and left <= c < left + width:
                    item = grid.item(r, c)
                    if text := item.text().strip():
                        texts.append(text)
                    item.setText("")
                    item.setData(table_borders.CELL_BORDER_ROLE, None)
                    if h > 1 or w > 1:
                        grid.setSpan(r, c, 1, 1)
            grid.item(top, left).setText(("<br/>" if height > 1 else " ").join(texts))
            grid.item(top, left).setData(table_borders.CELL_BORDER_ROLE, merged_cb or None)
            grid.setSpan(top, left, height, width)
        refresh_border_panel()
        redraw.start()

    def split_chosen():
        """Separa las celdas unidas; el texto queda en la primera de cada unión."""
        picked = [(item.row(), item.column()) for item in chosen_items() if item is not None]
        for r, c, h, w in rectangles():
            if (h > 1 or w > 1) and any(r <= rr < r + h and c <= cc < c + w for rr, cc in picked):
                grid.setSpan(r, c, 1, 1)
        redraw.start()

    def set_row_spans(r, spans):
        """Une las celdas de la fila r como dice spans (la que no cabe, hasta la última columna)."""
        c = 0
        for span in spans:
            if c >= grid.columnCount():
                break
            span = min(span, grid.columnCount() - c)
            if span > 1 or grid.columnSpan(r, c) > 1:
                grid.setSpan(r, c, 1, span)
            c += span

    def set_options(chosen):
        """Bordes de chosen y, si trae la de toda la tabla (plantilla), su alineación en todas las celdas."""
        nonlocal table_style
        table_style = next((o for o in chosen if o in convert.TABLE_STYLES), "")
        style_box.blockSignals(True)
        style_box.setCurrentIndex(max(0, style_box.findData(table_style)))
        style_box.blockSignals(False)
        for option, box in borders.items():
            box.setChecked(option not in chosen)
        code = convert.cell_aligns(chosen, 1)
        align_items(code, [grid.item(r, c) for r in range(grid.rowCount()) for c in range(grid.columnCount())])

    def style_cells():
        """Cabecera en negrita y tintada; respeta el color de fondo propio de cada celda."""
        bold = QFont(grid.font())
        bold.setBold(True)
        normal = QFont(grid.font())
        tint, clear = QColor(colors["sel"]), QColor(Qt.GlobalColor.transparent)
        for r in range(grid.rowCount()):
            for c in range(grid.columnCount()):
                item = grid.item(r, c)
                if item is None:
                    item = QTableWidgetItem("")
                    grid.setItem(r, c, item)
                if r == 0:
                    item.setFont(bold if head.isChecked() else normal)
                own = item.data(Qt.ItemDataRole.UserRole) or ""
                if own and QColor(own).isValid():
                    bg_c = QColor(own)
                    item.setBackground(bg_c)
                    lum = 0.299 * bg_c.red() + 0.587 * bg_c.green() + 0.114 * bg_c.blue()
                    item.setForeground(QColor("#1a1a1a") if lum >= 150 else QColor("#ececec"))
                elif r == 0 and head.isChecked():
                    item.setBackground(tint)
                    item.setData(Qt.ItemDataRole.ForegroundRole, None)
                else:
                    item.setBackground(clear)
                    item.setData(Qt.ItemDataRole.ForegroundRole, None)

    def read_cell_bgs():
        """[[color '#rrggbb' o '' de cada celda]] en orden de filas."""
        return [[(grid.item(r, c).data(Qt.ItemDataRole.UserRole) or "") if grid.item(r, c) else ""
                 for c in starts(r)] for r in range(grid.rowCount())]

    def read_cell_borders():
        """[[{lado: {style, width, color}} de cada celda]] en orden de filas."""
        return [[dict(grid.item(r, c).data(table_borders.CELL_BORDER_ROLE) or {}) if grid.item(r, c) else {}
                 for c in starts(r)] for r in range(grid.rowCount())]

    def has_custom_borders():
        return any(cb for row in read_cell_borders() for cb in row)

    def clear_all_cell_borders():
        for r in range(grid.rowCount()):
            for c in range(grid.columnCount()):
                if (it := grid.item(r, c)) is not None:
                    it.setData(table_borders.CELL_BORDER_ROLE, None)
        refresh_border_panel()
        if shiboken6.isValid(redraw):
            redraw.start()

    def selected_origins():
        """Conjunto de (r, c) origen de las celdas seleccionadas (o la del cursor)."""
        rects = rectangles()
        occ = {(rr, cc): (r, c) for r, c, h, w in rects for rr in range(r, r + h) for cc in range(c, c + w)}
        picked = set()
        for box in grid.selectedRanges():
            for rr in range(box.topRow(), box.bottomRow() + 1):
                for cc in range(box.leftColumn(), box.rightColumn() + 1):
                    if (rr, cc) in occ:
                        picked.add(occ[rr, cc])
        if not picked and (cur := grid.currentItem()) is not None:
            if (cur.row(), cur.column()) in occ:
                picked.add(occ[cur.row(), cur.column()])
        return picked

    def set_chosen_cell_bg(color):
        """Aplica o quita (None/'') el color de fondo de las celdas seleccionadas en la cuadrícula."""
        clean = QColor(color).name() if color and QColor(color).isValid() else ""
        if clean:
            frames.remember_color(ed.app, clean)
        for item in chosen_items():
            if item is not None:
                item.setData(Qt.ItemDataRole.UserRole, clean)
        style_cells()
        if shiboken6.isValid(redraw):
            redraw.start()

    def sync_counts():
        for box, value in ((rows, grid.rowCount()), (columns, grid.columnCount())):
            box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(False)

    def load_grid(data, has_head, spans=None, heights=None):
        """Coloca las celdas propias de cada fila y aplica sus uniones."""
        empty = [[] for _ in data]
        cols, placed, _ = convert.table_grid(list(zip(data, spans or empty, heights or empty)))
        grid.clearSpans()
        grid.setRowCount(len(data))
        grid.setColumnCount(cols)
        for r, cells in enumerate(placed):
            values = {c: data[r][n] for n, c, _, _ in cells if n is not None}
            for c in range(cols):
                grid.setItem(r, c, QTableWidgetItem(values.get(c, "")))
            for _, c, w, h in cells:
                if w > 1 or h > 1:
                    grid.setSpan(r, c, h, w)
        sync_counts()
        head.setChecked(has_head)
        style_cells()

    def read_grid():
        """Las filas, una casilla por celda (la unida, una)."""
        return [[(grid.item(r, c).text() if grid.item(r, c) else "") for c in starts(r)]
                for r in range(grid.rowCount())]

    def resize_grid():
        old_c = grid.columnCount()
        grid.setRowCount(rows.value())
        grid.setColumnCount(columns.value())
        for r in range(grid.rowCount()):
            for c in range(grid.columnCount()):
                if grid.item(r, c) is None:
                    grid.setItem(r, c, QTableWidgetItem(
                        f"Columna {c + 1}" if r == 0 and head.isChecked() and c >= old_c else ""))
        style_cells()

    def add_row():
        if grid.rowCount() >= 40:
            return
        at = grid.currentRow() + 1 if grid.currentRow() >= 0 else grid.rowCount()
        grid.insertRow(at)
        for c in range(grid.columnCount()):
            grid.setItem(at, c, QTableWidgetItem(""))
        sync_counts()
        style_cells()
        grid.setCurrentCell(at, max(0, grid.currentColumn()))

    def del_row():
        if grid.rowCount() <= 1:
            return
        grid.removeRow(grid.currentRow() if grid.currentRow() >= 0 else grid.rowCount() - 1)
        sync_counts()
        style_cells()

    def add_col():
        if grid.columnCount() >= 8:
            return
        at = grid.currentColumn() + 1 if grid.currentColumn() >= 0 else grid.columnCount()
        grid.insertColumn(at)
        for r in range(grid.rowCount()):
            grid.setItem(r, at, QTableWidgetItem(f"Columna {at + 1}" if r == 0 and head.isChecked() else ""))
        sync_counts()
        style_cells()

    def del_col():
        if grid.columnCount() <= 1:
            return
        grid.removeColumn(grid.currentColumn() if grid.currentColumn() >= 0 else grid.columnCount() - 1)
        sync_counts()
        style_cells()

    def move_row(delta):
        r = grid.currentRow()
        target = r + delta
        if r < 0 or not 0 <= target < grid.rowCount():
            return
        if any(h > 1 and start <= max(r, target) and start + h > min(r, target) for start, _, h, _ in rectangles()):
            return  # intercambiar una fila partiría las celdas altas que la atraviesan
        moved = row_spans(r), row_spans(target)
        for row in (r, target):
            for c in starts(row):
                if grid.columnSpan(row, c) > 1:
                    grid.setSpan(row, c, 1, 1)
        for c in range(grid.columnCount()):  # las casillas enteras: con su alineación y sus uniones
            a, b = grid.takeItem(r, c), grid.takeItem(target, c)
            grid.setItem(r, c, b or QTableWidgetItem(""))
            grid.setItem(target, c, a or QTableWidgetItem(""))
        set_row_spans(r, moved[1])
        set_row_spans(target, moved[0])
        style_cells()
        grid.setCurrentCell(target, max(0, grid.currentColumn()))

    def apply_template(name):
        chosen = TEMPLATES.get(name)
        if chosen:
            load_grid(chosen[1], chosen[0])
            set_options(chosen[2])

    def wrap_cells(tag):
        """Negrita o cursiva en el editor activo (si se edita una celda) o en las celdas elegidas."""
        if (active := delegate.active_editor()) is not None:
            if tag == "b":
                active.toggle_bold(line_fallback=True)
            elif tag == "i":
                active.toggle_italic(line_fallback=True)
            return
        for item in grid.selectedItems() or [grid.currentItem()]:
            if item is None:
                continue
            item.setText(rich_inline.toggle_markup(item.text(), tag))
        style_cells()
        if shiboken6.isValid(redraw):
            redraw.start()

    def preset(name):
        for r in range(grid.rowCount()):
            for c in range(grid.columnCount()):
                if (it := grid.item(r, c)) is not None:
                    it.setData(table_borders.CELL_BORDER_ROLE, None)
        for option, box in borders.items():
            box.setChecked(option not in BORDER_PRESETS[name])
        refresh_border_panel()
        if shiboken6.isValid(redraw):
            redraw.start()

    def style_changed(n):
        nonlocal table_style
        table_style = style_box.itemData(n) or ""
        refresh_border_panel()
        if shiboken6.isValid(redraw):
            redraw.start()

    columns.valueChanged.connect(lambda _: resize_grid())
    rows.valueChanged.connect(lambda _: resize_grid())
    head.toggled.connect(lambda _: style_cells())
    aligns.idClicked.connect(align_chosen)
    valigns.idClicked.connect(valign_chosen)
    grid.currentCellChanged.connect(lambda *_: show_align())
    template.currentTextChanged.connect(apply_template)
    redraw = QTimer(win, singleShot=True, interval=0)  # muchos cambios seguidos, un solo repintado
    style_box.currentIndexChanged.connect(style_changed)
    load_grid(init_rows, init_head, init_spans, init_heights)
    for r, row_bgs in enumerate(init_bgs):
        for c, bg in zip(starts(r), row_bgs):
            if bg and (it := grid.item(r, c)) is not None:
                it.setData(Qt.ItemDataRole.UserRole, bg)
    for r, row_cbs in enumerate(init_cell_borders):
        for c, cb in zip(starts(r), row_cbs):
            if cb and (it := grid.item(r, c)) is not None:
                it.setData(table_borders.CELL_BORDER_ROLE, dict(cb))
    style_cells()
    set_options(init_options)
    for r, (codes, vcodes) in enumerate(zip(init_aligns, init_valigns or [""] * len(init_aligns))):
        for c, code, vcode in zip(starts(r), codes, vcodes.ljust(len(codes), "a")):
            align_items(code, [grid.item(r, c)], vcode)
    grid.setCurrentCell(0, 0)
    show_align()

    # Selectores de color de tabla (fondo, borde, letra, brillo) y de celda seleccionada
    color_buttons = {}

    def paint_color_btn(name):
        btn = color_buttons[name]
        val = chosen_colors.get(name)
        btn.setIcon(frames.swatch(None if val == "none" else val))
        shown_val = "ninguno" if val == "none" else val or "del estilo"
        btn.setToolTip(f"{convert.FRAME_COLORS[name]} de la tabla: {shown_val}")

    def pick_table_color(name, color):
        if color == "none":
            chosen_colors[name] = "none"
        elif color:
            chosen_colors[name] = QColor(color).name()
            frames.remember_color(ed.app, chosen_colors[name])
        else:
            chosen_colors.pop(name, None)
        paint_color_btn(name)
        refresh_border_panel()
        if shiboken6.isValid(redraw):
            redraw.start()

    def open_swatch_menu(on_pick, allow_none=False, title="Color", current=None):
        menu = QMenu(win)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.addAction(frames.swatch(None), "Sin color propio", lambda: on_pick(None))
        if allow_none:
            menu.addAction("Sin brillo", lambda: on_pick("none"))
        box = QWidget()
        g = QGridLayout(box)
        g.setContentsMargins(8, 4, 8, 4)
        g.setSpacing(3)
        saved = frames.saved_palette(ed.app)
        palette = saved + [c for c in frames.SWATCHES if c not in saved]
        for i, col in enumerate(palette):
            b = QToolButton(box)
            b.setIcon(frames.swatch(col, 18))
            b.setAutoRaise(True)
            b.setToolTip(col)
            b.clicked.connect(lambda _=False, c=col: (menu.close(), on_pick(c)))
            g.addWidget(b, i // 8, i % 8)
        holder = QWidgetAction(menu)
        holder.setDefaultWidget(box)
        menu.addAction(holder)
        menu.addSeparator()

        def more():
            if not shiboken6.isValid(win):
                return
            dlg = QColorDialog(QColor(current if current and current != "none" else "#ffffff"), win)
            dlg.setWindowTitle(title)
            if dlg.exec():
                on_pick(dlg.currentColor().name())

        menu.addAction("Más colores…", lambda: after(0, more))
        return menu

    for name, label in convert.FRAME_COLORS.items():
        btn = QToolButton(win)
        btn.setText(f" {label}")
        btn.setIconSize(QSize(14, 14))
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        btn.setMinimumHeight(30)
        btn.clicked.connect(lambda _=False, n=name, b=btn: open_swatch_menu(
            lambda c, n=n: pick_table_color(n, c), allow_none=(n == "brillo"),
            title=f"{convert.FRAME_COLORS[n]} de la tabla", current=chosen_colors.get(n)
        ).exec(b.mapToGlobal(b.rect().bottomLeft())))
        color_buttons[name] = btn
        paint_color_btn(name)

    cell_bg_btn = QToolButton(win)
    cell_bg_btn.setText(" Color de celda")
    cell_bg_btn.setIcon(frames.swatch(None))
    cell_bg_btn.setIconSize(QSize(14, 14))
    cell_bg_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    cell_bg_btn.setFixedHeight(28)
    cell_bg_btn.setToolTip("Color de fondo de las celdas seleccionadas")
    cell_bg_btn.clicked.connect(lambda: open_swatch_menu(
        set_chosen_cell_bg, title="Color de fondo de la celda",
        current=(grid.currentItem().data(Qt.ItemDataRole.UserRole) if grid.currentItem() else None)
    ).exec(cell_bg_btn.mapToGlobal(cell_bg_btn.rect().bottomLeft())))

    add_r_btn, del_r_btn = _button("+", add_row), _button("−", del_row)
    add_c_btn, del_c_btn = _button("+", add_col), _button("−", del_col)
    up_btn, down_btn = _button("↑", lambda: move_row(-1)), _button("↓", lambda: move_row(1))
    bold_btn, italic_btn = _button("N", lambda: wrap_cells("b")), _button("C", lambda: wrap_cells("i"))
    merge_btn, split_btn = _button("Unir", merge_chosen), _button("Separar", split_chosen)
    for icon_btn in (add_r_btn, del_r_btn, up_btn, down_btn, add_c_btn, del_c_btn, bold_btn, italic_btn):
        icon_btn.setFixedSize(28, 28)
        icon_btn.setStyleSheet("padding: 0;")
    bold_btn.setStyleSheet("font-weight: bold; padding: 0;")
    italic_btn.setStyleSheet("font-style: italic; padding: 0;")
    bold_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    italic_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    merge_btn.setFixedHeight(28)
    split_btn.setFixedHeight(28)
    for btn, tip_text in ((add_r_btn, "Añadir una fila bajo la elegida"), (del_r_btn, "Quitar la fila elegida"),
                          (up_btn, "Subir la fila elegida"), (down_btn, "Bajar la fila elegida"),
                          (add_c_btn, "Añadir una columna tras la elegida"),
                          (del_c_btn, "Quitar la columna elegida"),
                          (bold_btn, "Negrita en las celdas elegidas (otra vez la quita)"),
                          (italic_btn, "Cursiva en las celdas elegidas (otra vez la quita)"),
                          (merge_btn, "Unir las celdas elegidas en un rectángulo"),
                          (split_btn, "Separar las celdas unidas elegidas")):
        btn.setToolTip(tip_text)
    presets = [_button(name, lambda n=name: preset(n)) for name in BORDER_PRESETS]
    ok = _button("Aplicar" if found else "Insertar", win.accept, "primary")
    ok.setMinimumWidth(104)
    cancel = _button("Cancelar", win.reject)
    cancel.setMinimumWidth(90)
    removed = {"yes": False}

    def remove_table():
        removed["yes"] = True
        win.accept()

    def vsep():
        line = QFrame(objectName="sep")
        line.setFixedWidth(1)
        return line

    def hsep():
        line = QFrame(objectName="sep")
        line.setFixedHeight(1)
        return line

    # La vista previa sitúa la tabla entre los párrafos de alrededor.
    cursor_block = ed.sheet.textCursor().block()
    before, following = (found[0].previous(), found[1].next()) if found else (cursor_block, cursor_block.next())

    def around(block):
        text = block.text().replace(chr(0xFFFC), "").strip() if block.isValid() else ""  # sin las ilustraciones
        return html.escape(text if len(text) <= 240 else text[:240].rstrip() + "…")

    preview = QTextBrowser()
    preview.setOpenLinks(False)
    # página clara, como un lector, también con el tema oscuro
    preview.setStyleSheet(f"QTextBrowser {{ background: #ffffff; color: #1a1a1a; border: 1px solid {colors['line']}; "
                          "border-radius: 8px; }")
    preview.document().setDocumentMargin(22)
    preview.document().setDefaultStyleSheet(
        "body { font-family: Georgia, serif; color: #1a1a1a; }"
        "p { text-indent: 1.5em; text-align: justify; margin: 0.6em 0; color: #9a9a9a; }"
        "td, th { text-align: left; vertical-align: top; }")
    context = {"before": around(before), "after": around(following)}

    def render():
        data, has_head, chosen = read_grid(), head.isChecked(), options()
        bgs_rows = read_cell_bgs()
        cborders_rows = read_cell_borders()
        rows = [(" | ".join(re.sub(r"\s*\|\s*", " / ", c.replace("\n", " ").strip()) for c in row),
                 has_head and r == 0, chosen + convert.align_options(letters(r)) + convert.valign_options(vletters(r))
                 + convert.spans_options(row_spans(r)) + convert.rowspans_options(row_heights(r))
                 + convert.cell_bgs_options(bgs_rows[r]) + convert.cell_borders_options(cborders_rows[r]))
                for r, row in enumerate(data)]
        cols = grid.columnCount()
        column_widths = convert.col_widths(chosen, cols) or [100 / cols] * cols
        game = table_style == "juego"
        tcolors = convert.table_colors(chosen)
        border = tcolors.get("borde") or ("#00219b" if game else "#888888")
        bstyle_css = {"borde-doble": "double", "borde-punteado": "dotted",
                      "borde-discontinuo": "dashed"}.get(convert.table_border_style(chosen), "solid")
        bwidth = 3 if bstyle_css == "double" else 1
        ink = tcolors.get("texto") or ("#ffffff" if game else "")
        font = (f"color: {ink}; " if ink else "") + ("font-size: 85%; " if table_style == "compacta" else "")
        table_bg = tcolors.get("fondo", "")
        w_pct = convert.table_width(chosen)
        pos = convert.table_pos(chosen)
        align_attr = ' align="center"' if w_pct < 100 and pos == "pos-centro" else (
            ' align="right"' if w_pct < 100 and pos == "pos-derecha" else "")

        def qt_row(part):
            row = re.search(r"<tr\b[^>]*>.*?</tr>", part, re.S)[0]
            striped = row.startswith('<tr class="par">')

            def cell(m):
                # Qt necesita «none» para suprimir un lado del borde.
                style = re.sub(r"border-(\w+): 0", r"border-\1-style: none", m[3] or "")
                own_bg = re.search(r"background-color:\s*(#[0-9a-fA-F]{6})", style)
                if own_bg:
                    shade = own_bg[1]
                elif table_bg:
                    shade = table_bg
                elif game:
                    shade = "#001248" if m[1] == "th" else "#000000"
                else:
                    shade = "#ebebeb" if m[1] == "th" else "#f6f6f6" if striped else ""
                shade = f' bgcolor="{shade}"' if shade else ""
                return f'<{m[1]}{m[2] or ""}{shade} style="border: {bwidth}px {bstyle_css} {border}; {font}{style}">'

            return re.sub(r'<(t[dh])((?: (?:colspan|rowspan)="\d+")*)(?: style="([^"]*)")?>', cell, row)

        cells = "".join(qt_row(part) for part in convert.table_parts(rows))
        padding = 2 if table_style == "compacta" else 4
        body = (f'<table width="{w_pct}%"{align_attr} cellspacing="0" cellpadding="{padding}" '
                f'style="border-collapse: collapse">{cells}</table>')
        bar = preview.verticalScrollBar().value()
        preview.setHtml(f"<p>{context['before']}</p>" * bool(context["before"]) + body
                        + f"<p>{context['after']}</p>" * bool(context["after"]))
        # Qt reparte por igual el ancho de una celda unida al importar el HTML.
        table = next((frame for frame in preview.document().rootFrame().childFrames() if isinstance(frame, QTextTable)), None)
        if table is not None:
            fmt = table.format()
            fmt.setColumnWidthConstraints([QTextLength(QTextLength.Type.PercentageLength, width) for width in column_widths])
            table.setFormat(fmt)
        preview.verticalScrollBar().setValue(bar)

    def fit_rows():
        """Ajusta la altura de cada fila al texto real de sus celdas (incluidas varias líneas y celdas unidas)."""
        if not shiboken6.isValid(grid) or grid.rowCount() == 0:
            return
        n_rows = grid.rowCount()
        heights_px = [28] * n_rows
        spans_v = []
        opt = QStyleOptionViewItem()
        opt.widget = grid
        opt.font = grid.font()
        for r, c, rs, cs in rectangles():
            idx = grid.model().index(r, c)
            h = delegate.sizeHint(opt, idx).height()
            if rs == 1:
                heights_px[r] = max(heights_px[r], h)
            else:
                spans_v.append((r, rs, h))
        for r, rs, h in spans_v:
            cur_sum = sum(heights_px[r:r + rs])
            if h > cur_sum:
                extra = math.ceil((h - cur_sum) / rs)
                for rr in range(r, min(r + rs, n_rows)):
                    heights_px[rr] += extra
        for r, h in enumerate(heights_px):
            if grid.rowHeight(r) != h:
                grid.setRowHeight(r, h)

    class _GridResizeWatch(QObject):
        def eventFilter(self, obj, ev):
            if ev.type() in (QEvent.Type.Resize, QEvent.Type.Show) and shiboken6.isValid(redraw):
                redraw.start()
            return False

    grid_watch = _GridResizeWatch(grid)
    grid.viewport().installEventFilter(grid_watch)
    redraw.timeout.connect(lambda: (fit_rows(), render()))
    grid.horizontalHeader().sectionResized.connect(lambda *_: shiboken6.isValid(redraw) and redraw.start())
    model = grid.model()
    for signal in (model.dataChanged, model.rowsInserted, model.rowsRemoved, model.columnsInserted,
                   model.columnsRemoved, model.modelReset, head.toggled,
                   border_style_box.currentIndexChanged, width_box.currentIndexChanged, pos_box.currentIndexChanged,
                   *(box.toggled for box in borders.values())):
        # al cerrar, la cuadrícula se vacía cuando el temporizador ya no existe
        signal.connect(lambda *_: shiboken6.isValid(redraw) and redraw.start())

    # Barra superior en tarjeta: plantilla, estilo, tamaño y cabecera
    header = QFrame(objectName="card")
    header.setLayout(_row(
        _label("Plantilla", "muted"), template,
        _label("Estilo", "muted"), style_box, vsep(),
        _label("Columnas", "muted"), columns,
        _label("Filas", "muted"), rows, vsep(),
        head, 1,
        spacing=10, margins=(12, 10, 12, 10),
    ))

    # Columna izquierda en tarjeta: barra de estructura + barra de formato + cuadrícula
    controls = QFrame(objectName="card")
    left = QVBoxLayout(controls)
    left.setContentsMargins(12, 10, 12, 10)
    left.setSpacing(8)
    left.addLayout(_row(
        _label("Filas", "muted"), add_r_btn, del_r_btn, up_btn, down_btn, vsep(),
        _label("Columnas", "muted"), add_c_btn, del_c_btn, vsep(),
        _label("Celdas", "muted"), merge_btn, split_btn, 1,
        spacing=5,
    ))
    left.addLayout(_row(
        _label("Formato", "muted"), bold_btn, italic_btn, vsep(),
        cell_bg_btn, 1, _label("Ctrl+A: toda la tabla", "muted"),
        spacing=6,
    ))
    left.addWidget(grid, 1)
    tip = _label("Doble clic o Tab para editar las celdas. Mayús+Intro: salto de línea; Ctrl+B/Ctrl+I o N/C: formato.", "muted")
    tip.setTextFormat(Qt.TextFormat.PlainText)
    tip.setWordWrap(True)
    left.addWidget(tip)

    # Columna derecha: tarjeta de propiedades con 2 pestañas + tarjeta amplia de vista previa
    props_card = QFrame(objectName="card")
    props_col = QVBoxLayout(props_card)
    props_col.setContentsMargins(12, 8, 12, 10)
    props_col.setSpacing(6)
    props_tabs = QTabWidget()
    props_tabs.setDocumentMode(True)
    props_tabs.tabBar().setDrawBase(False)
    props_tabs.tabBar().setUsesScrollButtons(False)
    props_tabs.setStyleSheet(f"QTabWidget::pane {{ border: 0; border-top: 1px solid {colors['line']}; background: transparent; }}")

    design_tab = QWidget()
    design_grid = QGridLayout(design_tab)
    design_grid.setContentsMargins(0, 10, 0, 2)
    design_grid.setHorizontalSpacing(10)
    design_grid.setVerticalSpacing(8)
    design_grid.addWidget(_label("Horizontal", "muted"), 0, 0)
    design_grid.addLayout(_row(*aligns.buttons(), 1, spacing=5), 0, 1)
    design_grid.addWidget(_label("Vertical", "muted"), 1, 0)
    design_grid.addLayout(_row(*valigns.buttons(), 1, spacing=5), 1, 1)
    design_grid.addWidget(_label("Tamaño", "muted"), 2, 0)
    design_grid.addLayout(_row(_label("Ancho", "muted"), width_box, _label("Posición", "muted"), pos_box, 1, spacing=8), 2, 1)
    design_grid.addWidget(_label("Colores", "muted"), 3, 0)
    color_row = QHBoxLayout()
    color_row.setContentsMargins(0, 0, 0, 0)
    color_row.setSpacing(6)
    for btn in color_buttons.values():
        color_row.addWidget(btn, 1)
    design_grid.addLayout(color_row, 3, 1)
    design_grid.setColumnStretch(1, 1)

    # Controles de bordes individuales por celda (pestaña «Bordes» -> «Celdas elegidas»)
    border_scope = QButtonGroup(win)
    scope_table_btn = QPushButton("Toda la tabla", objectName="chip", checkable=True)
    scope_cells_btn = QPushButton("Celdas elegidas", objectName="chip", checkable=True)
    scope_table_btn.setToolTip("Cambia los bordes por defecto de toda la tabla")
    scope_cells_btn.setToolTip("Edita bordes concretos (arriba, abajo, izquierda, derecha, interior) solo en las celdas elegidas")
    border_scope.addButton(scope_table_btn, 0)
    border_scope.addButton(scope_cells_btn, 1)
    border_sel_label = _label("", "muted")
    clear_custom_btn = _button("Quitar bordes individuales", clear_all_cell_borders)
    clear_custom_btn.setToolTip("Borra los bordes puestos celda por celda y deja los de toda la tabla")

    cell_bstyle_box = QComboBox()
    for lbl, code in table_borders.CELL_BORDER_STYLES:
        cell_bstyle_box.addItem(lbl, code)
    cell_bstyle_box.setMinimumWidth(112)
    cell_bstyle_box.setToolTip("Tipo de trazo a aplicar al borde elegido")

    cell_bwidth_box = QComboBox()
    for w in (1, 2, 3):
        cell_bwidth_box.addItem(f"{w} px", w)
    cell_bwidth_box.setFixedWidth(68)
    cell_bwidth_box.setToolTip("Grosor del borde individual (el doble usa al menos 3 px)")

    cell_bcolor = {"val": ""}
    cell_bcolor_btn = QToolButton(win)
    cell_bcolor_btn.setText(" Color")
    cell_bcolor_btn.setIcon(frames.swatch(None))
    cell_bcolor_btn.setIconSize(QSize(14, 14))
    cell_bcolor_btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    cell_bcolor_btn.setFixedHeight(28)

    def paint_cell_bcolor():
        val = cell_bcolor["val"]
        cell_bcolor_btn.setIcon(frames.swatch(val or None))
        cell_bcolor_btn.setToolTip(f"Color del borde individual: {val or 'el de la tabla'}")

    def pick_cell_bcolor(color):
        clean = QColor(color).name() if color and QColor(color).isValid() else ""
        if clean:
            frames.remember_color(ed.app, clean)
        cell_bcolor["val"] = clean
        paint_cell_bcolor()

    cell_bcolor_btn.clicked.connect(lambda: open_swatch_menu(
        pick_cell_bcolor, title="Color del borde individual", current=cell_bcolor["val"] or None
    ).exec(cell_bcolor_btn.mapToGlobal(cell_bcolor_btn.rect().bottomLeft())))
    paint_cell_bcolor()

    def sync_cell_bwidth():
        st = cell_bstyle_box.currentData()
        cell_bwidth_box.setEnabled(st != "none")
        if st == "double" and cell_bwidth_box.currentData() < 3:
            cell_bwidth_box.setCurrentIndex(cell_bwidth_box.findData(3))

    cell_bstyle_box.currentIndexChanged.connect(lambda _: sync_cell_bwidth())

    border_diagram = table_borders.BorderPreviewWidget(colors, win)
    border_edge_btns = {}

    def cell_border_brush():
        st = cell_bstyle_box.currentData() or "solid"
        if st == "none":
            return {"style": "none", "width": 0, "color": ""}
        w = int(cell_bwidth_box.currentData() or 1)
        if st == "double" and w < 3:
            w = 3
        return {"style": st, "width": w, "color": cell_bcolor["val"]}

    def _current_bmap(rects):
        return {
            (r, c): dict(grid.item(r, c).data(table_borders.CELL_BORDER_ROLE) or {}) if grid.item(r, c) else {}
            for r, c, _, _ in rects
        }

    def refresh_border_panel():
        if not shiboken6.isValid(grid) or not shiboken6.isValid(border_diagram):
            return
        rects = rectangles()
        sel = selected_origins()
        chosen_opts = options()
        bmap = _current_bmap(rects)
        states, has_ih, has_iv = table_borders.summarize_selection_edges(
            rects, bmap, sel, chosen_opts, grid.rowCount(), grid.columnCount(), chosen_colors, table_style
        )
        border_diagram.set_state(states, has_ih, has_iv)
        if "inner_h" in border_edge_btns:
            border_edge_btns["inner_h"].setEnabled(has_ih)
        if "inner_v" in border_edge_btns:
            border_edge_btns["inner_v"].setEnabled(has_iv)
        custom = any(bmap.values())
        clear_custom_btn.setVisible(custom)
        if len(sel) == 1:
            r0, c0 = next(iter(sel))
            sel_txt = f"Celda {r0 + 1},{c0 + 1}"
        elif sel:
            sel_txt = f"{len(sel)} celdas"
        else:
            sel_txt = ""
        border_sel_label.setText(sel_txt if border_scope.checkedId() == 1 else ("Con bordes individuales" if custom else ""))

    def apply_cell_border(edge, spec=None, *, toggle=False):
        """Aplica spec (o el trazo/grosor/color elegido) al borde edge de las celdas seleccionadas."""
        rects = rectangles()
        sel = selected_origins()
        if not sel:
            return
        bmap = _current_bmap(rects)
        if edge == "reset":
            convert.apply_selection_borders(rects, bmap, sel, "reset")
        else:
            use_spec = dict(spec) if spec is not None else cell_border_brush()
            if toggle and use_spec.get("style") != "none":
                chosen_opts = options()
                states, _, _ = table_borders.summarize_selection_edges(
                    rects, bmap, sel, chosen_opts, grid.rowCount(), grid.columnCount(), chosen_colors, table_style
                )
                if table_borders.edge_matches_spec(states, edge, use_spec, chosen_opts, chosen_colors, table_style):
                    use_spec = {"style": "none", "width": 0, "color": ""}
            convert.apply_selection_borders(rects, bmap, sel, edge, use_spec)
        for (r, c), val in bmap.items():
            if (it := grid.item(r, c)) is not None:
                it.setData(table_borders.CELL_BORDER_ROLE, val or None)
        refresh_border_panel()
        if shiboken6.isValid(redraw):
            redraw.start()

    border_diagram.edge_clicked.connect(lambda edge: apply_cell_border(edge, toggle=True))
    for edge_key, edge_lbl, edge_tip in (
        ("top", "Arriba", "Aplicar o quitar el borde superior de la selección"),
        ("bottom", "Abajo", "Aplicar o quitar el borde inferior de la selección"),
        ("left", "Izquierda", "Aplicar o quitar el borde izquierdo de la selección"),
        ("right", "Derecha", "Aplicar o quitar el borde derecho de la selección"),
        ("outer", "Exterior", "Aplicar o quitar los cuatro bordes exteriores de la selección"),
        ("inner_h", "Filas int.", "Aplicar o quitar los bordes horizontales interiores de la selección"),
        ("inner_v", "Cols. int.", "Aplicar o quitar los bordes verticales interiores de la selección"),
        ("all", "Todos", "Aplicar o quitar todos los bordes de las celdas seleccionadas"),
    ):
        eb = _button(edge_lbl, lambda e=edge_key: apply_cell_border(e, toggle=True))
        eb.setFixedHeight(26)
        eb.setStyleSheet("padding: 0 6px;")
        eb.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        eb.setToolTip(edge_tip)
        border_edge_btns[edge_key] = eb
    reset_cell_borders_btn = _button("Restablecer", lambda: apply_cell_border("reset"))
    reset_cell_borders_btn.setFixedSize(border_diagram.width(), 24)
    reset_cell_borders_btn.setStyleSheet("padding: 0 4px;")
    reset_cell_borders_btn.setToolTip("Devuelve las celdas seleccionadas al borde por defecto de la tabla")

    borders_tab = QWidget()
    borders_col = QVBoxLayout(borders_tab)
    borders_col.setContentsMargins(0, 8, 0, 2)
    borders_col.setSpacing(8)
    borders_col.addLayout(_row(_label("Aplicar a", "muted"), scope_table_btn, scope_cells_btn, 1, border_sel_label, spacing=6))

    border_stack = QStackedWidget()

    global_borders_page = QWidget()
    borders_grid = QGridLayout(global_borders_page)
    borders_grid.setContentsMargins(0, 2, 0, 0)
    borders_grid.setHorizontalSpacing(10)
    borders_grid.setVerticalSpacing(8)
    borders_grid.addWidget(_label("Preajustes", "muted"), 0, 0)
    borders_grid.addLayout(_row(*presets, 1, spacing=5), 0, 1)
    borders_grid.addWidget(_label("Lados", "muted"), 1, 0, Qt.AlignmentFlag.AlignTop)
    sides = QGridLayout()
    sides.setContentsMargins(0, 0, 0, 0)
    sides.setHorizontalSpacing(16)
    sides.setVerticalSpacing(6)
    for n, box in enumerate(borders.values()):
        sides.addWidget(box, n // 3, n % 3)
    sides.setColumnStretch(3, 1)
    borders_grid.addLayout(sides, 1, 1)
    borders_grid.addWidget(_label("Trazo", "muted"), 2, 0)
    borders_grid.addLayout(_row(border_style_box, clear_custom_btn, 1, spacing=8), 2, 1)
    borders_grid.setColumnStretch(1, 1)

    cell_borders_page = QWidget()
    cell_b_row = QHBoxLayout(cell_borders_page)
    cell_b_row.setContentsMargins(0, 2, 0, 0)
    cell_b_row.setSpacing(10)
    diag_col = QVBoxLayout()
    diag_col.setContentsMargins(0, 0, 0, 0)
    diag_col.setSpacing(4)
    diag_col.addWidget(border_diagram, 0, Qt.AlignmentFlag.AlignTop)
    diag_col.addWidget(reset_cell_borders_btn, 0, Qt.AlignmentFlag.AlignTop)
    diag_col.addStretch(1)
    cell_b_row.addLayout(diag_col)

    cell_b_controls = QVBoxLayout()
    cell_b_controls.setContentsMargins(0, 0, 0, 0)
    cell_b_controls.setSpacing(6)
    cell_b_controls.addLayout(_row(_label("Trazo", "muted"), cell_bstyle_box, cell_bwidth_box, cell_bcolor_btn, 1, spacing=6))
    edges_grid = QGridLayout()
    edges_grid.setContentsMargins(0, 0, 0, 0)
    edges_grid.setHorizontalSpacing(4)
    edges_grid.setVerticalSpacing(4)
    for col_i, key in enumerate(("top", "bottom", "left", "right")):
        edges_grid.addWidget(border_edge_btns[key], 0, col_i)
    for col_i, key in enumerate(("outer", "inner_h", "inner_v", "all")):
        edges_grid.addWidget(border_edge_btns[key], 1, col_i)
    cell_b_controls.addLayout(edges_grid)
    cell_b_controls.addStretch(1)
    cell_b_row.addLayout(cell_b_controls, 1)

    border_stack.addWidget(global_borders_page)
    border_stack.addWidget(cell_borders_page)
    borders_col.addWidget(border_stack)

    def set_border_scope(idx):
        border_stack.setCurrentIndex(idx)
        (scope_cells_btn if idx == 1 else scope_table_btn).setChecked(True)
        refresh_border_panel()

    border_scope.idClicked.connect(set_border_scope)
    set_border_scope(1 if start_border_scope == 1 else 0)
    grid.itemSelectionChanged.connect(refresh_border_panel)
    grid.currentCellChanged.connect(lambda *_: refresh_border_panel())
    border_style_box.currentIndexChanged.connect(lambda *_: refresh_border_panel())
    for box in borders.values():
        box.toggled.connect(lambda *_: refresh_border_panel())

    props_tabs.addTab(design_tab, "Diseño y celdas")
    props_tabs.addTab(borders_tab, "Bordes")
    if start_tab in (0, 1):
        props_tabs.setCurrentIndex(start_tab)
    props_col.addWidget(props_tabs)

    preview_card = QFrame(objectName="card")
    preview_col = QVBoxLayout(preview_card)
    preview_col.setContentsMargins(12, 10, 12, 10)
    preview_col.setSpacing(8)
    preview_col.addLayout(_row(_label("Vista previa en el EPUB", "section"), 1, _label("En contexto", "muted")))
    preview.setMinimumHeight(210)
    preview_col.addWidget(preview, 1)
    hint = _label("En gris, los párrafos vecinos. El tamaño de letra lo pone el lector.", "muted")
    hint.setWordWrap(True)
    preview_col.addWidget(hint)

    shown = QWidget()
    right = QVBoxLayout(shown)
    right.setContentsMargins(0, 0, 0, 0)
    right.setSpacing(10)
    right.addWidget(props_card)
    right.addWidget(preview_card, 1)

    split = QSplitter(Qt.Orientation.Horizontal)
    split.addWidget(controls)
    split.addWidget(shown)
    split.setStretchFactor(0, 11)
    split.setStretchFactor(1, 10)
    split.setSizes([560, 480])
    split.setChildrenCollapsible(False)
    split.splitterMoved.connect(lambda *_: shiboken6.isValid(redraw) and redraw.start())

    column = QVBoxLayout(win)
    column.setContentsMargins(14, 12, 14, 12)
    column.setSpacing(10)
    column.addWidget(header)
    column.addWidget(split, 1)
    column.addWidget(hsep())
    if found:
        drop_btn = _button("Quitar tabla", remove_table, "warn")
        column.addLayout(_row(drop_btn, 1, cancel, ok, spacing=8))
    else:
        drop_btn = None
        column.addLayout(_row(1, cancel, ok, spacing=8))
    win.parts = {"table": grid, "columns": columns, "rows": rows, "head": head, "template": template,
                 "style": style_box, "border_style": border_style_box, "width": width_box, "pos": pos_box,
                 "colors": color_buttons, "pick_color": pick_table_color, "cell_bg": cell_bg_btn,
                 "set_cell_bg": set_chosen_cell_bg, "read_bgs": read_cell_bgs, "fit_rows": fit_rows,
                 "add_row": add_row, "del_row": del_row, "add_col": add_col, "del_col": del_col,
                 "move_up": lambda: move_row(-1), "move_down": lambda: move_row(1), "read": read_grid,
                 "bold": lambda: wrap_cells("b"), "italic": lambda: wrap_cells("i"), "preview": preview,
                 "render": render, "aligns": aligns, "borders": borders, "preset": preset, "options": options,
                 "letters": letters, "align": align_chosen, "valigns": valigns, "vletters": vletters,
                 "valign": valign_chosen, "join": merge_chosen, "unjoin": split_chosen, "spans": row_spans,
                 "props_tabs": props_tabs, "border_scope": border_scope, "set_border_scope": set_border_scope,
                 "cell_border_style": cell_bstyle_box, "cell_border_width": cell_bwidth_box,
                 "cell_border_color": cell_bcolor_btn, "pick_cell_border_color": pick_cell_bcolor,
                 "apply_cell_border": apply_cell_border, "clear_cell_borders": clear_all_cell_borders,
                 "read_cell_borders": read_cell_borders, "border_diagram": border_diagram,
                 "border_edge_btns": border_edge_btns, "reset_cell_borders": reset_cell_borders_btn,
                 "ok": ok, "cancel": cancel, "remove": drop_btn}
    refresh_border_panel()
    fit_rows()
    QTimer.singleShot(0, fit_rows)
    render()
    ed.table_window = win
    if win.exec():
        if removed["yes"] and found:
            ed.on_sheet(lambda: ed.sheet.delete_table(found[:2]))
        else:
            data, has_head, chosen = read_grid(), head.isChecked(), options()
            codes = [letters(r) for r in range(grid.rowCount())]
            vcodes, spans = [vletters(r) for r in range(grid.rowCount())], [row_spans(r) for r in range(grid.rowCount())]
            heights = [row_heights(r) for r in range(grid.rowCount())]
            cell_bgs = read_cell_bgs()
            cell_borders = read_cell_borders()
            ed.on_sheet(lambda: ed.sheet.set_table(data, head=has_head, replace=found[:2] if found else None,
                                                   options=chosen, aligns=codes, valigns=vcodes, spans=spans,
                                                   heights=heights, cell_bgs=cell_bgs, cell_borders=cell_borders))
