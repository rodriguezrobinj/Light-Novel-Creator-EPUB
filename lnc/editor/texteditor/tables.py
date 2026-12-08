"""«Tabla…» del editor: la cuadrícula para escribir y unir celdas, el formato (alineación del texto,
también en vertical, y bordes) y la vista previa de cómo sale en el EPUB."""

import html
import re

import shiboken6
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QAbstractTextDocumentLayout, QColor, QFont, QPalette, QTextDocument, QTextLength, QTextOption, QTextTable
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHeaderView,
    QPushButton,
    QSpinBox,
    QStyle,
    QStyledItemDelegate,
    QStyleOptionViewItem,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from lnc.motor import convert
from lnc.qt import theme
from lnc.qt.qtk import Dialog
from lnc.qt.qtk import button as _button, label as _label, row as _row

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
    """Pinta cada casilla con su cursiva y su negrita: antes se veían «<i>» y «<b>» en crudo. Al escribir en ella se
    sigue editando el código, como en «Código HTML»."""

    def paint(self, painter, option, index):
        text = index.data() or ""
        if "<" not in text and "&" not in text:
            return super().paint(painter, option, index)
        option = QStyleOptionViewItem(option)
        self.initStyleOption(option, index)
        option.text = ""
        style = option.widget.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, option, painter, option.widget)
        box = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, option, option.widget)
        margin = style.pixelMetric(QStyle.PixelMetric.PM_FocusFrameHMargin, None, option.widget) + 1  # el de Qt
        box.adjust(margin, 0, -margin, 0)
        doc = QTextDocument()
        doc.setDefaultFont(option.font)
        doc.setDocumentMargin(0)
        doc.setDefaultTextOption(QTextOption(option.displayAlignment & Qt.AlignmentFlag.AlignHorizontal_Mask))
        doc.setHtml(convert._inline(text))  # «<Habilidad>» o «HP < 50»: texto, no una etiqueta
        doc.setTextWidth(box.width())
        v = option.displayAlignment & Qt.AlignmentFlag.AlignVertical_Mask
        top = box.top() + {Qt.AlignmentFlag.AlignVCenter: (box.height() - doc.size().height()) / 2,
                           Qt.AlignmentFlag.AlignBottom: box.height() - doc.size().height()}.get(v, 0)
        context = QAbstractTextDocumentLayout.PaintContext()
        selected = option.state & QStyle.StateFlag.State_Selected
        role = QPalette.ColorRole.HighlightedText if selected else QPalette.ColorRole.Text
        context.palette.setColor(QPalette.ColorRole.Text, option.palette.color(role))
        painter.save()
        painter.translate(box.left(), max(top, box.top()))
        painter.setClipRect(0, 0, box.width(), box.height())
        doc.documentLayout().draw(painter, context)
        painter.restore()


def show(ed, found=None):
    """Crea una tabla tras el párrafo del cursor o, con found (Sheet.table_at), cambia o quita esa. Un deshacer."""
    win = Dialog(ed.win)
    win.setWindowTitle("Editar tabla" if found else "Tabla")
    win.resize(*theme.DIALOG["l"])
    colors = theme.colors(ed.app.dark)
    init_rows = found[2] if found else [["Columna 1", "Columna 2"], ["Celda 1", "Celda 2"], ["Celda 1", "Celda 2"]]
    init_head = found[3] if found else True
    init_options = found[4] if found else []
    init_aligns = found[5] if found else []
    init_valigns = found[6] if found else []
    init_spans = found[7] if found else None
    init_heights = found[8] if found else None
    columns, rows = QSpinBox(), QSpinBox()
    columns.setRange(1, 8)
    rows.setRange(1, 40)
    head = QCheckBox("Primera fila de cabecera")
    head.setChecked(init_head)
    template = QComboBox()
    template.addItems(list(TEMPLATES))
    style_box = QComboBox()
    style_box.addItem("Normal", "")
    for code, label in convert.TABLE_STYLES.items():
        style_box.addItem(label, code)
    style_box.setToolTip("Aspecto de la tabla en el EPUB y en la hoja")
    grid = QTableWidget(len(init_rows), 1)
    grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    grid.setAlternatingRowColors(True)
    grid.setItemDelegate(RichCell(grid))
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

    def options():
        """Conserva el estilo y los anchos que siguen encajando al editar los bordes."""
        kept = [o for o in widths if convert.col_widths([o], grid.columnCount())]
        if table_style:
            kept.append(table_style)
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
            texts = []
            for r, c, h, w in cells:
                if top <= r < top + height and left <= c < left + width:
                    item = grid.item(r, c)
                    if text := item.text().strip():
                        texts.append(text)
                    item.setText("")
                    if h > 1 or w > 1:
                        grid.setSpan(r, c, 1, 1)
            grid.item(top, left).setText(("<br/>" if height > 1 else " ").join(texts))
            grid.setSpan(top, left, height, width)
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
        """Cabecera en negrita y tintada."""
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
                    item.setBackground(tint if head.isChecked() else clear)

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
        """Negrita o cursiva en las celdas elegidas; si ya la tienen entera, se la quita."""
        opening, closing = f"<{tag}>", f"</{tag}>"
        for item in grid.selectedItems() or [grid.currentItem()]:
            if item is None:
                continue
            text = item.text()
            wrapped = text.startswith(opening) and text.endswith(closing)
            item.setText(text[len(opening):-len(closing)] if wrapped else opening + text + closing)
        style_cells()

    def preset(name):
        for option, box in borders.items():
            box.setChecked(option not in BORDER_PRESETS[name])

    def style_changed(n):
        nonlocal table_style
        table_style = style_box.itemData(n) or ""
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
    set_options(init_options)
    for r, (codes, vcodes) in enumerate(zip(init_aligns, init_valigns or [""] * len(init_aligns))):
        for c, code, vcode in zip(starts(r), codes, vcodes.ljust(len(codes), "a")):
            align_items(code, [grid.item(r, c)], vcode)
    grid.setCurrentCell(0, 0)
    show_align()

    add_r_btn, del_r_btn = _button("+", add_row), _button("−", del_row)
    add_c_btn, del_c_btn = _button("+", add_col), _button("−", del_col)
    up_btn, down_btn = _button("↑", lambda: move_row(-1)), _button("↓", lambda: move_row(1))
    bold_btn, italic_btn = _button("N", lambda: wrap_cells("b")), _button("C", lambda: wrap_cells("i"))
    merge_btn, split_btn = _button("Unir", merge_chosen), _button("Separar", split_chosen)
    bold_btn.setStyleSheet("font-weight: bold")
    italic_btn.setStyleSheet("font-style: italic")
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
    cancel = _button("Cancelar", win.reject)
    removed = {"yes": False}

    def remove_table():
        removed["yes"] = True
        win.accept()

    def sep():
        line = QFrame(objectName="sep")
        line.setFixedWidth(1)
        return line

    # La vista previa sitúa la tabla entre los párrafos de alrededor.
    cursor_block = ed.sheet.textCursor().block()
    before, after = (found[0].previous(), found[1].next()) if found else (cursor_block, cursor_block.next())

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
    context = {"before": around(before), "after": around(after)}

    def render():
        data, has_head, chosen = read_grid(), head.isChecked(), options()
        rows = [(" | ".join(re.sub(r"\s*\|\s*", " / ", c.replace("\n", " ").strip()) for c in row),
                 has_head and r == 0, chosen + convert.align_options(letters(r)) + convert.valign_options(vletters(r))
                 + convert.spans_options(row_spans(r)) + convert.rowspans_options(row_heights(r)))
                for r, row in enumerate(data)]
        cols = grid.columnCount()
        column_widths = convert.col_widths(chosen, cols) or [100 / cols] * cols
        game = table_style == "juego"
        border = "#00219b" if game else "#888888"
        font = "color: #ffffff; " if game else "font-size: 85%; " if table_style == "compacta" else ""

        def qt_row(part):
            row = re.search(r"<tr\b[^>]*>.*?</tr>", part, re.S)[0]
            striped = row.startswith('<tr class="par">')

            def cell(m):
                # Qt necesita «none» para suprimir un lado del borde.
                style = re.sub(r"border-(\w+): 0", r"border-\1-style: none", m[3] or "")
                if game:
                    shade = "#001248" if m[1] == "th" else "#000000"
                else:
                    shade = "#ebebeb" if m[1] == "th" else "#f6f6f6" if striped else ""
                shade = f' bgcolor="{shade}"' if shade else ""
                return f'<{m[1]}{m[2] or ""}{shade} style="border: 1px solid {border}; {font}{style}">'

            return re.sub(r'<(t[dh])((?: (?:colspan|rowspan)="\d+")*)(?: style="([^"]*)")?>', cell, row)

        cells = "".join(qt_row(part) for part in convert.table_parts(rows))
        padding = 2 if table_style == "compacta" else 4
        body = (f'<table width="100%" cellspacing="0" cellpadding="{padding}" style="border-collapse: collapse">'
                f'{cells}</table>')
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

    redraw.timeout.connect(render)
    model = grid.model()
    for signal in (model.dataChanged, model.rowsInserted, model.rowsRemoved, model.columnsInserted,
                   model.columnsRemoved, model.modelReset, head.toggled,
                   *(box.toggled for box in borders.values())):
        # al cerrar, la cuadrícula se vacía cuando el temporizador ya no existe
        signal.connect(lambda *_: shiboken6.isValid(redraw) and redraw.start())

    controls = QWidget()
    left = QVBoxLayout(controls)
    left.setContentsMargins(0, 0, 0, 0)
    left.addLayout(_row(_label("Filas", "muted"), add_r_btn, del_r_btn, up_btn, down_btn, sep(),
                        _label("Columnas", "muted"), add_c_btn, del_c_btn, sep(), _label("Celdas", "muted"),
                        merge_btn, split_btn, sep(), bold_btn, italic_btn, 1))
    left.addWidget(grid, 1)
    tip = _label("Doble clic o Tab para escribir en las celdas. Admite <i>cursiva</i> y <b>negrita</b>.", "muted")
    tip.setTextFormat(Qt.TextFormat.PlainText)
    tip.setWordWrap(True)
    left.addWidget(tip)

    shown = QWidget()
    right = QVBoxLayout(shown)
    right.setContentsMargins(0, 0, 0, 0)
    right.addLayout(_row(_label("Alinear las celdas elegidas", "section"), _label("(Ctrl+A: todas)", "muted"), 1))
    right.addLayout(_row(*aligns.buttons(), 1, spacing=4))
    right.addLayout(_row(_label("En vertical", "muted"), *valigns.buttons(), 1, spacing=4))
    right.addWidget(_label("Bordes", "section"))
    right.addLayout(_row(*presets, 1, spacing=4))
    sides = QGridLayout()
    sides.setHorizontalSpacing(14)
    for n, box in enumerate(borders.values()):
        sides.addWidget(box, n // 3, n % 3)
    sides.setColumnStretch(3, 1)
    right.addLayout(sides)
    right.addSpacing(4)
    right.addWidget(_label("Vista previa en el EPUB", "section"))
    right.addWidget(preview, 1)
    hint = _label("En gris, los párrafos de alrededor. El tamaño de letra lo pone el lector.", "muted")
    hint.setWordWrap(True)
    right.addWidget(hint)
    split = QSplitter(Qt.Orientation.Horizontal)
    split.addWidget(controls)
    split.addWidget(shown)
    split.setStretchFactor(0, 1)
    split.setStretchFactor(1, 1)
    split.setChildrenCollapsible(False)

    column = QVBoxLayout(win)
    column.setSpacing(10)
    column.addLayout(_row(_label("Plantilla:"), template, sep(), _label("Estilo:"), style_box, sep(),
                          _label("Columnas:"), columns, _label("Filas:"), rows, sep(), head, 1))
    column.addWidget(split, 1)
    if found:
        drop_btn = _button("Quitar tabla", remove_table, "warn")
        column.addLayout(_row(drop_btn, 1, ok, cancel))
    else:
        drop_btn = None
        column.addLayout(_row(1, ok, cancel))
    win.parts = {"table": grid, "columns": columns, "rows": rows, "head": head, "template": template,
                 "style": style_box,
                 "add_row": add_row, "del_row": del_row, "add_col": add_col, "del_col": del_col,
                 "move_up": lambda: move_row(-1), "move_down": lambda: move_row(1), "read": read_grid,
                 "bold": lambda: wrap_cells("b"), "italic": lambda: wrap_cells("i"), "preview": preview,
                 "render": render, "aligns": aligns, "borders": borders, "preset": preset, "options": options,
                 "letters": letters, "align": align_chosen, "valigns": valigns, "vletters": vletters,
                 "valign": valign_chosen, "join": merge_chosen, "unjoin": split_chosen, "spans": row_spans,
                 "ok": ok, "cancel": cancel, "remove": drop_btn}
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
            ed.on_sheet(lambda: ed.sheet.set_table(data, head=has_head, replace=found[:2] if found else None,
                                                   options=chosen, aligns=codes, valigns=vcodes, spans=spans,
                                                   heights=heights))
