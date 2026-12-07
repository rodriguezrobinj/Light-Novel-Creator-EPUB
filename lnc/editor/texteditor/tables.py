"""«Tabla…» del editor: la cuadrícula para escribir las celdas, el formato (alineación del texto y bordes) y la vista
previa de cómo sale en el EPUB."""

import html
import re

import shiboken6
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont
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
ALIGNS = {"Izquierda": "", "Centro": "centro", "Derecha": "derecha", "Justificado": "justificado"}
QT_ALIGN = {"": Qt.AlignmentFlag.AlignLeft, "centro": Qt.AlignmentFlag.AlignHCenter,
            "derecha": Qt.AlignmentFlag.AlignRight, "justificado": Qt.AlignmentFlag.AlignLeft}
BORDER_PRESETS = {"Todos": (), "Ninguno": tuple(convert.TABLE_BORDERS),
                  "Solo fuera": ("sin-horizontales", "sin-verticales"),
                  "Solo entre filas": ("sin-arriba", "sin-abajo", "sin-izquierda", "sin-derecha", "sin-verticales")}


def show(ed, found=None):
    """Crea una tabla tras el párrafo del cursor o, con found (Sheet.table_at), cambia o quita esa. Un deshacer."""
    win = Dialog(ed.win)
    win.setWindowTitle("Editar tabla" if found else "Tabla")
    win.resize(*theme.DIALOG["l"])
    colors = theme.colors(ed.app.dark)
    init_rows = found[2] if found else [["Columna 1", "Columna 2"], ["Celda 1", "Celda 2"], ["Celda 1", "Celda 2"]]
    init_head = found[3] if found else True
    init_options = found[4] if found else []
    columns, rows = QSpinBox(), QSpinBox()
    columns.setRange(1, 8)
    rows.setRange(1, 40)
    head = QCheckBox("Primera fila de cabecera")
    head.setChecked(init_head)
    template = QComboBox()
    template.addItems(list(TEMPLATES))
    grid = QTableWidget(len(init_rows), max(1, len(init_rows[0])))
    grid.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    grid.setAlternatingRowColors(True)
    grid.setStyleSheet(f"QTableWidget {{ gridline-color: {colors['line']}; }}")  # el tema las esconde

    # Formato: alineación del texto (botones, uno a la vez) y cada borde que se ve (casillas)
    aligns = QButtonGroup(win)
    for n, name in enumerate(ALIGNS):
        aligns.addButton(QPushButton(name, objectName="chip", checkable=True), n)  # el elegido, marcado con el acento
    borders = {option: QCheckBox(label) for option, label in convert.TABLE_BORDERS.items()}
    for option, box in borders.items():
        box.setToolTip(f"Borde: {box.text().lower()}")

    def options():
        chosen = [list(ALIGNS.values())[aligns.checkedId()]] if aligns.checkedId() > 0 else []
        return chosen + [option for option, box in borders.items() if not box.isChecked()]

    def set_options(chosen):
        word = next((o for o in chosen if o in convert.TABLE_ALIGNS), "")
        aligns.button(list(ALIGNS.values()).index(word)).setChecked(True)
        for option, box in borders.items():
            box.setChecked(option not in chosen)

    def style_cells():
        """Cabecera en negrita y tintada, y el texto alineado como saldrá."""
        bold = QFont(grid.font())
        bold.setBold(True)
        normal = QFont(grid.font())
        tint, clear = QColor(colors["sel"]), QColor(Qt.GlobalColor.transparent)
        word = next((o for o in options() if o in convert.TABLE_ALIGNS), "")
        for r in range(grid.rowCount()):
            for c in range(grid.columnCount()):
                item = grid.item(r, c)
                if item is None:
                    item = QTableWidgetItem("")
                    grid.setItem(r, c, item)
                wanted = QT_ALIGN[word] | Qt.AlignmentFlag.AlignVCenter
                if item.textAlignment() != wanted:  # cambia el modelo: solo si hace falta
                    item.setTextAlignment(wanted)
                if r == 0:
                    item.setFont(bold if head.isChecked() else normal)
                    item.setBackground(tint if head.isChecked() else clear)

    def sync_counts():
        for box, value in ((rows, grid.rowCount()), (columns, grid.columnCount())):
            box.blockSignals(True)
            box.setValue(value)
            box.blockSignals(False)

    def load_grid(data, has_head):
        cols = max(1, max((len(r) for r in data), default=2))
        grid.setRowCount(len(data))
        grid.setColumnCount(cols)
        for r, row_vals in enumerate(data):
            for c in range(cols):
                grid.setItem(r, c, QTableWidgetItem(row_vals[c] if c < len(row_vals) else ""))
        sync_counts()
        head.setChecked(has_head)
        style_cells()

    def read_grid():
        return [[(grid.item(r, c).text() if grid.item(r, c) else "") for c in range(grid.columnCount())]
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
        for c in range(grid.columnCount()):
            a = grid.item(r, c).text() if grid.item(r, c) else ""
            b = grid.item(target, c).text() if grid.item(target, c) else ""
            grid.setItem(r, c, QTableWidgetItem(b))
            grid.setItem(target, c, QTableWidgetItem(a))
        style_cells()
        grid.setCurrentCell(target, max(0, grid.currentColumn()))

    def apply_template(name):
        chosen = TEMPLATES.get(name)
        if chosen:
            set_options(chosen[2])
            load_grid(chosen[1], chosen[0])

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

    set_options(init_options)
    columns.valueChanged.connect(lambda _: resize_grid())
    rows.valueChanged.connect(lambda _: resize_grid())
    head.toggled.connect(lambda _: style_cells())
    aligns.idToggled.connect(lambda _, on: on and style_cells())
    template.currentTextChanged.connect(apply_template)
    load_grid(init_rows, init_head)

    add_r_btn, del_r_btn = _button("+", add_row), _button("−", del_row)
    add_c_btn, del_c_btn = _button("+", add_col), _button("−", del_col)
    up_btn, down_btn = _button("↑", lambda: move_row(-1)), _button("↓", lambda: move_row(1))
    bold_btn, italic_btn = _button("N", lambda: wrap_cells("b")), _button("C", lambda: wrap_cells("i"))
    bold_btn.setStyleSheet("font-weight: bold")
    italic_btn.setStyleSheet("font-style: italic")
    for btn, tip_text in ((add_r_btn, "Añadir una fila bajo la elegida"), (del_r_btn, "Quitar la fila elegida"),
                          (up_btn, "Subir la fila elegida"), (down_btn, "Bajar la fila elegida"),
                          (add_c_btn, "Añadir una columna tras la elegida"),
                          (del_c_btn, "Quitar la columna elegida"),
                          (bold_btn, "Negrita en las celdas elegidas (otra vez la quita)"),
                          (italic_btn, "Cursiva en las celdas elegidas (otra vez la quita)")):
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

    # Vista previa: las filas como las escribe el EPUB (table_row) con sus bordes, entre los párrafos de alrededor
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
        width = 100 // max(1, grid.columnCount())

        def cell(m):
            # Qt no lee table.tabla (BASE_CSS) ni «border-top: 0»: el borde entero y cada lado quitado con «none»
            style = re.sub(r"border-(\w+): 0", r"border-\1-style: none", m[2] or "")
            shade = ' bgcolor="#eeeeee"' if m[1] == "th" else ""
            return f'<{m[1]} width="{width}%"{shade} style="border: 1px solid #888888; {style}">'
        # Las filas del EPUB (una tabla cada una) en una sola: Qt deja hueco entre tablas seguidas
        cells = "".join(re.sub(r'<(t[dh])(?: style="([^"]*)")?>', cell, re.search(r"<tr>.*</tr>", convert.table_row(
            " | ".join(re.sub(r"\s*\|\s*", " / ", c.replace("\n", " ").strip()) for c in row),
            has_head and n == 0, chosen, n == 0, n == len(data) - 1))[0]) for n, row in enumerate(data))
        body = f'<table width="100%" cellspacing="0" cellpadding="4" style="border-collapse: collapse">{cells}</table>'
        bar = preview.verticalScrollBar().value()
        preview.setHtml(f"<p>{context['before']}</p>" * bool(context["before"]) + body
                        + f"<p>{context['after']}</p>" * bool(context["after"]))
        preview.verticalScrollBar().setValue(bar)

    redraw = QTimer(win, singleShot=True, interval=0)  # muchos cambios seguidos, un solo repintado
    redraw.timeout.connect(render)
    model = grid.model()
    for signal in (model.dataChanged, model.rowsInserted, model.rowsRemoved, model.columnsInserted,
                   model.columnsRemoved, model.modelReset, head.toggled, aligns.idToggled,
                   *(box.toggled for box in borders.values())):
        # al cerrar, la cuadrícula se vacía cuando el temporizador ya no existe
        signal.connect(lambda *_: shiboken6.isValid(redraw) and redraw.start())

    controls = QWidget()
    left = QVBoxLayout(controls)
    left.setContentsMargins(0, 0, 0, 0)
    left.addLayout(_row(_label("Filas", "muted"), add_r_btn, del_r_btn, up_btn, down_btn, sep(),
                        _label("Columnas", "muted"), add_c_btn, del_c_btn, sep(), bold_btn, italic_btn, 1))
    left.addWidget(grid, 1)
    tip = _label("Doble clic o Tab para escribir en las celdas. Admite <i>cursiva</i> y <b>negrita</b>.", "muted")
    tip.setTextFormat(Qt.TextFormat.PlainText)
    tip.setWordWrap(True)
    left.addWidget(tip)

    shown = QWidget()
    right = QVBoxLayout(shown)
    right.setContentsMargins(0, 0, 0, 0)
    right.addWidget(_label("Texto de las celdas", "section"))
    right.addLayout(_row(*aligns.buttons(), 1, spacing=4))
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
    column.addLayout(_row(_label("Plantilla:"), template, sep(), _label("Columnas:"), columns,
                          _label("Filas:"), rows, sep(), head, 1))
    column.addWidget(split, 1)
    if found:
        drop_btn = _button("Quitar tabla", remove_table, "warn")
        column.addLayout(_row(drop_btn, 1, ok, cancel))
    else:
        drop_btn = None
        column.addLayout(_row(1, ok, cancel))
    win.parts = {"table": grid, "columns": columns, "rows": rows, "head": head, "template": template,
                 "add_row": add_row, "del_row": del_row, "add_col": add_col, "del_col": del_col,
                 "move_up": lambda: move_row(-1), "move_down": lambda: move_row(1), "read": read_grid,
                 "bold": lambda: wrap_cells("b"), "italic": lambda: wrap_cells("i"), "preview": preview,
                 "render": render, "aligns": aligns, "borders": borders, "preset": preset, "options": options,
                 "ok": ok, "cancel": cancel, "remove": drop_btn}
    render()
    ed.table_window = win
    if win.exec():
        if removed["yes"] and found:
            ed.on_sheet(lambda: ed.sheet.delete_table(found[:2]))
        else:
            data, has_head, chosen = read_grid(), head.isChecked(), options()
            ed.on_sheet(lambda: ed.sheet.set_table(data, head=has_head, replace=found[:2] if found else None,
                                                   options=chosen))
