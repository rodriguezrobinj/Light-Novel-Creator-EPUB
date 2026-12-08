"""«Tabla…» del editor: la cuadrícula para escribir las celdas, unirlas a lo ancho, el formato (alineación del texto,
también en vertical, y bordes) y la vista previa de cómo sale en el EPUB."""

import html
import re

import shiboken6
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QTextLength, QTextTable
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QHeaderView,
    QPushButton,
    QSpinBox,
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

    def starts(r):
        """Columnas donde empieza cada celda de la fila r: una unida tapa las de su derecha."""
        out, c = [], 0
        while c < grid.columnCount():
            out.append(c)
            c += max(1, grid.columnSpan(r, c))
        return out

    def row_spans(r):
        """Columnas que ocupa cada celda de la fila r."""
        return [max(1, grid.columnSpan(r, c)) for c in starts(r)]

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
        """Une las celdas elegidas de cada fila en una, con sus textos uno tras otro. Solo a lo ancho: en el EPUB
        cada fila es su propia tabla."""
        for box in grid.selectedRanges():
            for r in range(box.topRow(), box.bottomRow() + 1):
                begun = starts(r)
                first = max(c for c in begun if c <= box.leftColumn())  # una unida que asoma entra entera
                last = max(c for c in begun if c <= box.rightColumn())
                end = last + max(1, grid.columnSpan(r, last))
                if end - first < 2:
                    continue
                cells = [c for c in begun if first <= c < end]
                text = " ".join(t for c in cells if (t := grid.item(r, c).text().strip()))
                for c in cells[1:]:
                    grid.item(r, c).setText("")
                    grid.setSpan(r, c, 1, 1)
                grid.item(r, first).setText(text)
                grid.setSpan(r, first, 1, end - first)
        redraw.start()

    def split_chosen():
        """Separa las celdas unidas elegidas en sus columnas (el texto queda en la primera)."""
        for item in chosen_items():
            if item is not None and grid.columnSpan(item.row(), item.column()) > 1:
                grid.setSpan(item.row(), item.column(), 1, 1)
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

    def load_grid(data, has_head, spans=None):
        """Las filas (una casilla por celda) y, con spans, cuántas columnas ocupa cada celda."""
        spans = [(list(s) + [1] * len(row))[:len(row)] for row, s in zip(data, spans or [[]] * len(data))]
        cols = max(1, max((sum(s) for s in spans), default=2))
        grid.clearSpans()
        grid.setRowCount(len(data))
        grid.setColumnCount(cols)
        for r, row_vals in enumerate(data):
            at = [sum(spans[r][:n]) for n in range(len(spans[r]))]
            for c in range(cols):
                n = at.index(c) if c in at else None
                grid.setItem(r, c, QTableWidgetItem(row_vals[n] if n is not None else ""))
            set_row_spans(r, spans[r])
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
        for r in range(grid.rowCount()):  # una unida no pasa de la última columna
            set_row_spans(r, row_spans(r))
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
        moved = row_spans(r), row_spans(target)
        for row in (r, target):
            for c in starts(row):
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
    load_grid(init_rows, init_head, init_spans)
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
                          (merge_btn, "Unir a lo ancho las celdas elegidas de cada fila"),
                          (split_btn, "Separar la celda unida elegida en sus columnas")):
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
                 + convert.spans_options(row_spans(r))) for r, row in enumerate(data)]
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

            return re.sub(r'<(t[dh])( colspan="\d+")?(?: style="([^"]*)")?>', cell, row)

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
            ed.on_sheet(lambda: ed.sheet.set_table(data, head=has_head, replace=found[:2] if found else None,
                                                   options=chosen, aligns=codes, valigns=vcodes, spans=spans))
