"""«Recuadro…» del editor: tipo, borde, colores, alineación, texto con formato y vista previa en vivo."""

import shiboken6
from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QButtonGroup,
    QColorDialog,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QMenu,
    QSizePolicy,
    QToolButton,
    QWidgetAction,
    QPlainTextEdit,
    QPushButton,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from lnc.editor import editor
from lnc.motor import convert
from lnc.qt import theme
from lnc.qt.qtk import Dialog, after
from lnc.qt.qtk import button as _button, label as _label, row as _row

# Plantilla -> (tipo de convert.BOX_KINDS, [líneas de ejemplo en español])
TEMPLATES = {
    "Personalizado": None,
    "Pantalla de estado": ("juego", ["Nombre: Kaito", "Nivel: 12", "HP: 340/340",
                                     "Habilidad: <i>Espada de luz</i>"]),
    "Carta o mensaje": ("carta", ["Querido amigo:",
                                  "Te escribo desde la capital antes del amanecer.",
                                  "Atentamente, Elena"]),
    "Nota del traductor": ("nota", ["NT: Este término hace referencia a un juego de palabras en el original japonés."]),
    "Cita destacada": ("cita", ["«Quien domina su miedo domina su destino.»"]),
}
ALIGNS = (("Izquierda", ""), ("Centro", "center"), ("Derecha", "right"))
# Colores de partida de cada selector, tras los guardados: los de los tipos de recuadro y unos cuantos más
SWATCHES = ("#000000", "#ffffff", "#00219b", "#004fff", "#fbf6e9", "#b9a77f", "#3a3226", "#f2f2f2", "#8a8a8a",
            "#c00000", "#c55a11", "#2e7d32", "#1f5fbf", "#7030a0")
PALETTE_KEY = "frame_palette"  # colores elegidos, en la configuración de la app: los mismos en todos los libros
PALETTE_MAX = 16


def swatch(color, size=14):
    """Icono de una muestra de color (None: sin color propio, un cuadro vacío)."""
    pix = QPixmap(size, size)
    pix.fill(QColor(color) if color else QColor(0, 0, 0, 0))
    if not color:  # sin color: un aspa, como «Sin color» en Word
        painter = QPainter(pix)
        painter.setPen(QColor("#888888"))
        painter.drawRect(0, 0, size - 1, size - 1)
        painter.drawLine(0, size - 1, size - 1, 0)
        painter.end()
    return QIcon(pix)


def saved_palette(app):
    """Colores guardados («#rrggbb»), el último elegido primero."""
    saved = app.settings.get(PALETTE_KEY)
    return [c for c in saved if isinstance(c, str) and QColor(c).isValid()] if isinstance(saved, list) else []


def remember_color(app, color):
    """Pone color el primero de la paleta guardada y la guarda (sin repetir, como mucho PALETTE_MAX)."""
    color = QColor(color).name()
    app.settings[PALETTE_KEY] = [color] + [c for c in saved_palette(app) if c != color][:PALETTE_MAX - 1]
    app.save_settings()


def show(ed, found=None):
    """Crea un recuadro tras el párrafo del cursor o, con found (Sheet.frame_at), edita o quita ese. Un deshacer."""
    win = Dialog(ed.win)
    win.setWindowTitle("Editar recuadro" if found else "Recuadro")
    win.resize(980, 620)
    dark = bool(ed.app.dark)
    colors = theme.colors(dark)
    # sin recuadro en el cursor, los párrafos seleccionados: Aplicar los mete en uno (antes se insertaba otro debajo)
    wrap = None if found else ed.sheet.selected_paragraphs()
    init_lines = list(found[2]) if found else list(wrap[2]) if wrap else []
    init_kind = found[3] if found else ""
    init_style = found[4] if found else ""
    init_border = convert.style_border(init_style)
    init_sides = list(found[5]) if found else list(wrap[3]) if wrap else []
    chosen = convert.style_colors(init_style)  # {nombre de convert.FRAME_COLORS: "#rrggbb"}

    template = QComboBox()
    template.addItems(list(TEMPLATES))
    template.setMinimumWidth(155)
    kind_box = QComboBox()
    kind_box.addItem("Normal", "")
    for code, label in convert.BOX_KINDS.items():
        kind_box.addItem(label, code)
    kind_box.setToolTip("Tipo de recuadro en el EPUB y en la hoja")
    kind_box.setMinimumWidth(165)
    kind_box.setCurrentIndex(max(0, kind_box.findData(init_kind)))

    border_box = QComboBox()
    border_box.addItem("De su tipo", "")
    for code, label in convert.FRAME_BORDERS.items():
        border_box.addItem(label, code)
    border_box.setToolTip("Borde del recuadro («De su tipo» usa el borde propio de cada tipo)")
    border_box.setMinimumWidth(145)
    border_box.setCurrentIndex(max(0, border_box.findData(init_border)))

    # Alineación: si el recuadro tiene alineaciones mezcladas, ninguno marcado hasta que el usuario elija una
    aligns = QButtonGroup(win)
    for n, (name, _) in enumerate(ALIGNS):
        aligns.addButton(QPushButton(name, objectName="chip", checkable=True), n)
    state = {"side": "" if not init_sides else (init_sides[0] if len(set(init_sides)) == 1 else None)}
    if state["side"] is not None:
        idx = next(n for n, (_, code) in enumerate(ALIGNS) if code == state["side"])
        aligns.button(idx).setChecked(True)

    text_edit = QPlainTextEdit()
    text_edit.setPlaceholderText("Escribe aquí el texto del recuadro…")
    text_edit.setPlainText("\n".join(init_lines))

    sample_texts = {"\n".join(sample) for item in TEMPLATES.values() if item for sample in (item[1],)}

    def cur_kind():
        return kind_box.currentData() or ""

    def cur_border():
        """Estilo del recuadro: el borde elegido y los colores (convert.frame_style)."""
        return convert.with_colors(border_box.currentData() or "", chosen)

    def read_lines():
        return [line.strip() for line in text_edit.toPlainText().splitlines() if line.strip()]

    def read_sides():
        if state["side"] is not None:
            return state["side"]
        lines = text_edit.toPlainText().splitlines()
        return [init_sides[i] if i < len(init_sides) else "" for i, line in enumerate(lines) if line.strip()]

    def wrap_text(tag):
        """Negrita o cursiva en la selección (o en la línea del cursor); si ya la lleva, la quita."""
        opening, closing = f"<{tag}>", f"</{tag}>"
        cur = text_edit.textCursor()
        if not cur.hasSelection():
            cur.select(QTextCursor.SelectionType.LineUnderCursor)
        sel = cur.selectedText().replace("\u2029", "\n")
        if not sel:
            cur.insertText(opening + closing)
            cur.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.MoveAnchor, len(closing))
            text_edit.setTextCursor(cur)
            return
        # cada línea es un párrafo: la etiqueta abre y cierra en cada una (sobre dos, «Dos</b>» salía como texto)
        lines = sel.split("\n")
        wrapped = all(not line.strip() or (line.startswith(opening) and line.endswith(closing)
                                           and len(line) >= len(opening) + len(closing)) for line in lines)
        new_text = "\n".join(line if not line.strip() else line[len(opening):-len(closing)] if wrapped
                             else opening + line + closing for line in lines)
        start = cur.selectionStart()
        cur.insertText(new_text)
        cur.setPosition(start)
        cur.setPosition(start + len(new_text), QTextCursor.MoveMode.KeepAnchor)
        text_edit.setTextCursor(cur)

    def apply_template(name):
        chosen = TEMPLATES.get(name)
        if not chosen:
            return
        kind_code, sample = chosen
        kind_box.setCurrentIndex(max(0, kind_box.findData(kind_code)))
        current = text_edit.toPlainText().strip()
        if not current or current in sample_texts:
            text_edit.setPlainText("\n".join(sample))

    def align_clicked(n):
        state["side"] = ALIGNS[n][1]
        if shiboken6.isValid(redraw):
            redraw.start()

    # Vista previa en vivo: reutiliza editor.Sheet de solo lectura con los párrafos de alrededor en gris
    cursor_block = ed.sheet.textCursor().block()
    target = found or wrap
    before_blk, after_blk = ((target[0].previous(), target[1].next()) if target
                             else (cursor_block, cursor_block.next()))

    def around(block):
        text = block.text().replace(chr(0xFFFC), "").strip() if block.isValid() else ""
        text = text if len(text) <= 240 else text[:240].rstrip() + "…"
        return convert.LITERAL_LT.sub("&lt;", text)

    context = {"before": around(before_blk), "after": around(after_blk)}
    preview = editor.Sheet()
    preview.setReadOnly(True)
    preview.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    preview.dark = dark
    preview.box_style = ed.sheet.box_style
    preview.tags = theme.editor_tags(dark)
    page_bg, page_ink = colors["sheet"], colors["ink"]
    preview.setStyleSheet(
        f"QTextEdit#sheet {{ background: {page_bg}; color: {page_ink}; border: 1px solid {colors['line']}; "
        "border-radius: 8px; font-size: 11pt; }"
    )
    pal = preview.palette()
    pal.setColor(QPalette.ColorRole.Base, QColor(page_bg))
    pal.setColor(QPalette.ColorRole.Text, QColor(page_ink))
    preview.setPalette(pal)

    def render():
        if not shiboken6.isValid(preview):
            return
        lines = read_lines()
        sides = read_sides()
        kind, border = cur_kind(), cur_border()
        muted = colors["muted"]
        shown_lines = []
        if context["before"]:
            shown_lines.append((None, f'<span style="color: {muted}">{context["before"]}</span>'))
        if lines:
            for i, body in enumerate(lines):
                side = sides if isinstance(sides, str) else (sides[i] if i < len(sides) else "")
                prefix = convert.align_prefix(convert.frame_align(side, kind, border))
                shown_lines.append((None, prefix + body))
        else:
            prefix = convert.align_prefix(convert.frame_align(sides if isinstance(sides, str) else "", kind, border))
            shown_lines.append((None, prefix + f'<span style="color: {muted}">(Escribe el texto del recuadro)</span>'))
        if context["after"]:
            shown_lines.append((None, f'<span style="color: {muted}">{context["after"]}</span>'))
        bar = preview.verticalScrollBar().value()
        preview.set_content(shown_lines, {}, color=page_ink)
        preview.document().setDocumentMargin(22)
        preview.settle_shown()
        preview.verticalScrollBar().setValue(bar)

    redraw = QTimer(win, singleShot=True, interval=0)
    redraw.timeout.connect(render)
    template.currentTextChanged.connect(apply_template)
    kind_box.currentIndexChanged.connect(lambda _: shiboken6.isValid(redraw) and redraw.start())
    border_box.currentIndexChanged.connect(lambda _: shiboken6.isValid(redraw) and redraw.start())
    aligns.idClicked.connect(align_clicked)
    text_edit.textChanged.connect(lambda: shiboken6.isValid(redraw) and redraw.start())

    # Colores: cada botón abre la paleta guardada (la de todos los libros), los de partida y «Más colores…»
    color_buttons = {}

    def paint_button(name):
        btn = color_buttons[name]
        value = chosen.get(name)
        btn.setIcon(swatch(None if value == "none" else value))
        shown = "ninguno" if value == "none" else value or "el de su tipo"
        btn.setToolTip(f"{convert.FRAME_COLORS[name]}: {shown}")

    def pick(name, color):
        """Elige el color de name («fondo», «borde», «texto», «brillo»); None vuelve al del tipo y "none" (solo
        el brillo) lo quita, también el de las letras de la Pantalla de juego."""
        if color == "none":
            chosen[name] = "none"
        elif color:
            chosen[name] = QColor(color).name()
            remember_color(ed.app, chosen[name])
        else:
            chosen.pop(name, None)
        paint_button(name)
        if shiboken6.isValid(redraw):
            redraw.start()

    def more_colors(name):
        start = QColor(chosen.get(name) if chosen.get(name, "none") != "none" else "#ffffff")
        with_dialog = QColorDialog(start, win)
        with_dialog.setWindowTitle(f"{convert.FRAME_COLORS[name]} del recuadro")
        for i, color in enumerate(saved_palette(ed.app)[:16]):
            QColorDialog.setCustomColor(i, QColor(color))
        if with_dialog.exec():
            pick(name, with_dialog.currentColor().name())

    def color_menu(name):
        menu = QMenu(win)
        menu.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        menu.addAction(swatch(None), "Del tipo (sin color propio)", lambda: pick(name, None))
        if name == "brillo":  # el resplandor de la caja y, en la Pantalla de juego, el azul de las letras
            menu.addAction("Sin brillo", lambda: pick(name, "none"))
        grid_box = QWidget()
        grid = QGridLayout(grid_box)
        grid.setContentsMargins(8, 4, 8, 4)
        grid.setSpacing(3)
        saved = saved_palette(ed.app)
        shown = saved + [c for c in SWATCHES if c not in saved]
        for i, color in enumerate(shown):
            cell = QToolButton(grid_box)
            cell.setIcon(swatch(color, 18))
            cell.setAutoRaise(True)
            cell.setToolTip(color + (" (guardado)" if color in saved else ""))
            cell.clicked.connect(lambda _=False, c=color: (menu.close(), pick(name, c)))
            grid.addWidget(cell, i // 8, i % 8)
        holder = QWidgetAction(menu)
        holder.setDefaultWidget(grid_box)
        menu.addAction(holder)
        menu.addSeparator()
        # tras cerrarse el menú: un modal abierto desde su acción cerraba la app (qtk.after)
        menu.addAction("Más colores…", lambda: after(0, lambda: shiboken6.isValid(win) and more_colors(name)))
        if saved:
            menu.addAction("Vaciar la paleta guardada", lambda: (ed.app.settings.pop(PALETTE_KEY, None),
                                                                ed.app.save_settings()))
        return menu

    for name, label in convert.FRAME_COLORS.items():
        btn = QToolButton(win)
        btn.setText(f" {label}")
        btn.setIconSize(QSize(14, 14))
        btn.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        btn.setMinimumHeight(30)
        # el menú se hace al pulsar: la paleta guardada cambia con cada color elegido
        btn.clicked.connect(lambda _=False, n=name, b=btn: color_menu(n).exec(b.mapToGlobal(b.rect().bottomLeft())))
        color_buttons[name] = btn
        paint_button(name)

    bold_btn, italic_btn = _button("N", lambda: wrap_text("b")), _button("C", lambda: wrap_text("i"))
    bold_btn.setStyleSheet("font-weight: bold; padding: 0;")
    italic_btn.setStyleSheet("font-style: italic; padding: 0;")
    bold_btn.setFixedSize(28, 28)
    italic_btn.setFixedSize(28, 28)
    bold_btn.setToolTip("Negrita en la selección o línea actual (otra vez la quita)")
    italic_btn.setToolTip("Cursiva en la selección o línea actual (otra vez la quita)")

    ok = _button("Aplicar" if target else "Insertar", win.accept, "primary")
    ok.setMinimumWidth(104)
    if wrap:
        ok.setToolTip("Meter los párrafos seleccionados en el recuadro")
    cancel = _button("Cancelar", win.reject)
    cancel.setMinimumWidth(90)

    def can_apply():  # vacío no hay recuadro que poner: antes se cerraba sin hacer nada
        if shiboken6.isValid(ok):
            ok.setEnabled(bool(read_lines()))

    text_edit.textChanged.connect(can_apply)
    can_apply()
    removed = {"yes": False}

    def remove_frame():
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

    # Barra superior en tarjeta: plantilla, tipo y borde alineados
    header = QFrame(objectName="card")
    header.setLayout(_row(
        _label("Plantilla", "muted"), template, vsep(),
        _label("Tipo", "muted"), kind_box, vsep(),
        _label("Borde", "muted"), border_box, 1,
        spacing=10, margins=(12, 10, 12, 10),
    ))

    # Columna izquierda en tarjeta: contenido + formato
    controls = QFrame(objectName="card")
    left = QVBoxLayout(controls)
    left.setContentsMargins(12, 10, 12, 10)
    left.setSpacing(8)
    left.addLayout(_row(_label("Contenido", "section"), 1, bold_btn, italic_btn, spacing=6))
    left.addWidget(text_edit, 1)
    tip = _label("Cada línea es un párrafo. Admite <i>cursiva</i> y <b>negrita</b>.", "muted")
    tip.setTextFormat(Qt.TextFormat.PlainText)
    tip.setWordWrap(True)
    left.addWidget(tip)

    # Columna derecha: tarjeta de diseño/colores + tarjeta de vista previa
    design_card = QFrame(objectName="card")
    design_col = QVBoxLayout(design_card)
    design_col.setContentsMargins(12, 10, 12, 10)
    design_col.setSpacing(8)
    design_col.addWidget(_label("Diseño y colores", "section"))
    design_grid = QGridLayout()
    design_grid.setContentsMargins(0, 0, 0, 0)
    design_grid.setHorizontalSpacing(12)
    design_grid.setVerticalSpacing(8)
    design_grid.addWidget(_label("Alineación", "muted"), 0, 0)
    design_grid.addLayout(_row(*aligns.buttons(), 1, spacing=6), 0, 1)
    design_grid.addWidget(_label("Colores", "muted"), 1, 0)
    color_row = QHBoxLayout()
    color_row.setContentsMargins(0, 0, 0, 0)
    color_row.setSpacing(6)
    for btn in color_buttons.values():
        color_row.addWidget(btn, 1)
    design_grid.addLayout(color_row, 1, 1)
    design_grid.setColumnStretch(1, 1)
    design_col.addLayout(design_grid)

    preview_card = QFrame(objectName="card")
    preview_col = QVBoxLayout(preview_card)
    preview_col.setContentsMargins(12, 10, 12, 10)
    preview_col.setSpacing(8)
    preview_col.addLayout(_row(_label("Vista previa", "section"), 1, _label("En contexto", "muted")))
    preview.setMinimumHeight(220)
    preview_col.addWidget(preview, 1)
    hint = _label("Los párrafos vecinos se muestran en gris.", "muted")
    hint.setWordWrap(True)
    preview_col.addWidget(hint)

    shown = QWidget()
    right = QVBoxLayout(shown)
    right.setContentsMargins(0, 0, 0, 0)
    right.setSpacing(10)
    right.addWidget(design_card)
    right.addWidget(preview_card, 1)

    split = QSplitter(Qt.Orientation.Horizontal)
    split.addWidget(controls)
    split.addWidget(shown)
    split.setStretchFactor(0, 5)
    split.setStretchFactor(1, 6)
    split.setSizes([430, 520])
    split.setChildrenCollapsible(False)

    column = QVBoxLayout(win)
    column.setContentsMargins(14, 12, 14, 12)
    column.setSpacing(10)
    column.addWidget(header)
    column.addWidget(split, 1)
    column.addWidget(hsep())
    if found:
        drop_btn = _button("Quitar recuadro", remove_frame, "warn")
        column.addLayout(_row(drop_btn, 1, cancel, ok, spacing=8))
    else:
        drop_btn = None
        column.addLayout(_row(1, cancel, ok, spacing=8))

    win.parts = {
        "template": template, "kind": kind_box, "border": border_box, "aligns": aligns,
        "text": text_edit, "bold": lambda: wrap_text("b"), "italic": lambda: wrap_text("i"),
        "preview": preview, "render": render, "ok": ok, "cancel": cancel, "remove": drop_btn,
        "colors": color_buttons, "pick": pick, "color_menu": color_menu,
    }
    render()
    ed.frame_window = win
    if win.exec():
        if removed["yes"] and found:
            ed.on_sheet(lambda: ed.sheet.unframe_box(found[:2]))
        else:
            lines, kind, border, sides = read_lines(), cur_kind(), cur_border(), read_sides()
            same_sides = [sides] * len(lines) if isinstance(sides, str) else sides
            if found and (lines, kind, border, same_sides) == ([line.strip() for line in init_lines], init_kind,
                                                               init_style, init_sides):
                return  # sin cambios: sin un paso de deshacer que además tiraría el rehacer
            ed.on_sheet(lambda: ed.sheet.set_frame_box(lines, kind=kind, border=border, sides=sides,
                                                       replace=target[:2] if target else None))
