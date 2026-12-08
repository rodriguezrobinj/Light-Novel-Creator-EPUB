import sys
from pathlib import Path
from lnc.motor import convert

from tests import REPO_ROOT
from tests.helpers import editor_on, jpeg, make_novel, visible_window


def test_window_data_panel_leaves_room_for_the_list():
    """«Editar datos» ocupa el sitio de las vistas previas: la lista sigue entera, con su alto (encima de todo dejaba
    la lista en tres filas y las vistas ilegibles). «Ocultar datos» vuelve a las vistas. La lista no se ensancha:
    su divisor no se arrastra."""
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                                      convert.Block("p", 1, "Texto.")], [0]))
    root.geometry("900x600+0+0")
    root.update()
    tree_h = window.tree.height()
    window.toggle_data()
    root.update()
    shown = (window.data_panel.isVisible(), window.pages.isVisible(), window.strip.isVisible(),
             window.data_btn.text(), window.tree.height())
    window.toggle_data()
    root.update()
    back = (window.data_panel.isVisible(), window.pages.isVisible())
    split = window.left_pane.parentWidget()
    locked = all(not split.handle(n).isEnabled() for n in range(1, split.count()))
    window.close()
    assert shown == (True, False, False, "Ocultar datos", tree_h), (shown, tree_h)
    assert back == (False, True) and locked, (back, locked)


def test_window_focus_ring_only_from_the_keyboard():
    """El borde azul del foco en botones y casillas solo sale al llegar con Tab: al abrir una ventana o tras un clic,
    «Editar texto…» o «Vistas en oscuro» salían marcados en azul sin que nadie los eligiera con el teclado."""
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QCheckBox, QPushButton

    root, window = visible_window()
    win, column = window.dialog("Foco")
    first, check = QPushButton("Uno"), QCheckBox("Casilla")
    column.addWidget(first)
    column.addWidget(check)
    win.show()
    win.activateWindow()
    root.update()
    QTest.mouseClick(check, Qt.MouseButton.LeftButton)
    root.update()
    clicked = check.property("keyfocus")
    QApplication.sendEvent(check, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier))
    root.update()
    tabbed = (QApplication.focusWidget() is first, first.property("keyfocus"))
    win.close()
    window.close()
    assert not clicked and check.isChecked(), clicked
    assert tabbed == (True, True), tabbed


def test_editor_panel_arrows_leave_room_above_the_status_bar():
    """Las flechas «« ‹ Página n de m › »» y el zoom − + del panel del editor tocaban la barra de estado: el panel no
    tenía margen abajo. Ahora quedan 8 px entre ellos y la barra."""
    B = convert.Block
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Texto.")], [0]))
    window.tree.selection_set("0")
    window.pdf_doc = None
    editor = window.edit_text()
    root.update()
    win = editor.win
    arrow_bottom = editor.prev_page.mapTo(win, editor.prev_page.rect().bottomLeft()).y()
    bar_top = editor.status_bar.mapTo(win, editor.status_bar.rect().topLeft()).y()
    win.done(0)
    window.close()
    assert bar_top - arrow_bottom >= 8, (arrow_bottom, bar_top)


def test_alignment_icons_are_drawn_lines():
    """Los cuatro botones de alineación son rayas como en Word, del mismo trazo; los glifos «⇤ ≡ ⇥ ≣» no
    combinaban entre sí."""
    from lnc.ventana import app
    from lnc.editor import texteditor
    from lnc.qt import theme

    images = {k: texteditor._glyph_icon(theme.ICONS[k], "#000000", 16).pixmap(16, 16).toImage()
              for k in ("left", "center", "right", "justify")}
    def ink(image, x0, x1):
        return sum(image.pixelColor(x, y).alpha() > 0 for x in range(x0, x1) for y in range(16))
    left, right = images["left"], images["right"]
    assert all(ink(i, 0, 16) for i in images.values()), "icono vacío"
    assert ink(left, 2, 6) > ink(right, 2, 6) and ink(right, 10, 14) > ink(left, 10, 14)
    assert len({bytes(i.constBits()) for i in images.values()}) == 4


def test_editor_sheet_keeps_its_width_with_every_panel_open():
    """Navegación, archivos y el panel derecho abiertos en una ventana estrecha: la hoja no baja de 360 px ni se
    pliega con el divisor. En 120 px un párrafo largo se maquetaba letra a letra: 0,16 s por tecla (semilla 23)."""
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno " * 1500)], [0])
    editor.toggle_nav()
    editor.toggle_files()
    editor.win.resize(800, 700)
    editor.split.moveSplitter(0, 3)  # arrastrar el divisor de la hoja hasta el borde
    root.update()
    width = editor.split.widget(2).width()
    window.settings["editor_nav"] = window.settings["editor_files"] = False
    editor.win.done(0)
    window.close()
    assert width >= 360, width


def test_editor_focus_mode():
    """F11 deja solo la hoja: sin cinta ni panel del PDF. Se cambia de capítulo con dos flechas a los lados de la
    hoja (o Ctrl+AvPág), sin que la cinta vuelva a salir, y el capítulo y Revisado pasan a la barra de abajo.
    Esc vuelve a como estaba, con ellos en su sitio, sin preguntar si se descartan los cambios, y el editor sigue
    abierto con ellos."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from lnc.ventana import app

    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("heading", 2, "Capítulo 2"),
                                      B("p", 2, "Dos.")], [0, 2])
    editor.win.show()
    editor.sheet.textCursor().insertText("Cambio. ")
    asked = []
    saved = app.messagebox.askyesno
    app.messagebox.askyesno = lambda *a, **kw: asked.append(a) or False
    try:
        QTest.keyClick(editor.sheet, Qt.Key.Key_F11)
        root.update()
        focused = editor.ribbon_bar.isHidden() and editor.side.isHidden() and not editor.sheet.isHidden()
        nav = (editor.focus_prev.isVisible(), editor.focus_next.isVisible(), editor.chapter_btn.isVisible(),
               editor.review_btn.isVisible(), editor.status_row.indexOf(editor.chapter_btn) >= 0)
        QTest.mouseClick(editor.focus_next, Qt.MouseButton.LeftButton)
        root.update()
        moved, ribbon = editor.current, not editor.ribbon_bar.isHidden() or not editor.ribbon_pages.isHidden()
        QTest.keyClick(editor.sheet, Qt.Key.Key_PageUp, Qt.KeyboardModifier.ControlModifier)
        root.update()
        moved = moved, editor.current
        QTest.keyClick(editor.win, Qt.Key.Key_Escape)
        back = (not editor.ribbon_pages.isHidden() and not editor.side.isHidden() and editor.win.isVisible()
                and editor.tabs_row.indexOf(editor.chapter_btn) >= 0 and editor.focus_next.isHidden())
        kept = editor.dirty()
    finally:
        app.messagebox.askyesno = saved
        editor.win.done(0)
        window.close()
    assert focused and all(nav) and back and kept and not asked, (focused, nav, back, kept, asked)
    assert moved == ((2, 4), (0, 2)) and not ribbon, (moved, ribbon)


def test_editor_focus_mode_edges_drag_and_steady_bar():
    """Pantalla completa: las flechas van en los bordes, lejos de la hoja; arrastrar el borde de la hoja la ensancha
    sin llegar a las flechas, y no la deja más estrecha que la página. Fuera de pantalla completa, arrastrar no hace
    nada. En la barra de abajo, que salga o se vaya un aviso no mueve el capítulo."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno.")], [0])
    editor.win.resize(1300, 700)
    editor.win.show()
    editor.text_zoom.setValue(60)  # página estrecha: en la pantalla de las pruebas (800 px) hay sitio para ensanchar
    editor.fit_ribbon()  # la cinta se ajusta con un temporizador: con la suite en paralelo llegaba entre dos medidas
    for _ in range(5):
        root.update()
    desk, sheet = editor.desk, editor.sheet

    def drag(start, end):
        y = desk.height() // 2
        QTest.mousePress(desk, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(start, y))
        QTest.mouseMove(desk, QPoint(end, y))
        QTest.mouseRelease(desk, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, QPoint(end, y))
        root.update()
        return sheet.width()

    normal = sheet.width()
    unchanged = drag(sheet.geometry().right() + 4, sheet.geometry().right() + 200)
    QTest.keyClick(editor.sheet, Qt.Key.Key_F11)
    root.update()
    desk, sheet = editor.desk, editor.sheet
    sheet_box = sheet.geometry()
    edges = (editor.focus_prev.geometry().left() < 40, desk.width() - editor.focus_next.geometry().right() < 40,
             sheet_box.left() - editor.focus_prev.geometry().right() > 20, editor.focus_prev.objectName() == "edge")
    full = sheet.width()
    narrow = drag(sheet_box.right() + 4, sheet_box.right() - 150)
    widest = drag(sheet.geometry().right() + 4, desk.width() - 5)
    gap = editor.focus_next.geometry().left() - sheet.geometry().right()
    editor.note.setText("Tipografía corregida en 3 párrafos de este capítulo")
    root.update()
    before = editor.chapter_btn.mapTo(editor.win, QPoint(0, 0)).x()
    editor.note.setText("")
    root.update()
    after = editor.chapter_btn.mapTo(editor.win, QPoint(0, 0)).x()
    editor.win.done(0)
    window.close()
    assert all(edges), (edges, desk.size(), sheet_box, editor.focus_prev.geometry())
    assert unchanged == normal and narrow == full and widest > full + 100 and gap >= 30, (normal, unchanged, full,
                                                                                         narrow, widest, gap)
    assert before == after, (before, after)


def test_dropdowns_join_their_button():
    """Las listas y menús de un botón ▾ se ven como una pieza con su campo: sin borde de acento, sin la línea de en
    medio (el campo abierto pierde su borde de ese lado y la lista el suyo); si la lista se abre encima, la unión
    va arriba."""
    from lnc.ventana import app
    from lnc.editor import texteditor
    from lnc.qt import qtk
    from lnc.qt import theme
    from PySide6.QtWidgets import QComboBox, QMenu
    q = qtk.app()
    theme.apply(q, "Claro")
    sheet = q.styleSheet()
    menu = QMenu()
    menu.addAction("Una opción bastante más larga que el botón")
    button = qtk.menu_button("Herramientas", menu)
    button.resize(110, 30)
    menu.popup(button.mapToGlobal(button.rect().bottomLeft()))
    q.processEvents()
    seam = menu.findChild(theme.QWidget, "seam").geometry()
    menu.close()
    q.processEvents()
    button.move(200, 0)  # menú corrido 50 px a la izquierda (no cabe a la derecha): borde a los dos lados del botón
    menu.popup(button.mapToGlobal(button.rect().bottomLeft()) - texteditor.QPoint(50, 0))
    q.processEvents()
    shifted = [(s.x(), s.width()) for s in (w.geometry() for w in menu.findChildren(theme.QWidget, "seam"))]
    menu.close()
    combo = QComboBox()
    combo.addItems([str(n) for n in range(40)])  # más alta que lo que queda debajo: se abre encima
    combo.resize(160, 28)
    combo.move(0, combo.screen().availableGeometry().bottom() - 40)
    combo.show()
    combo.showPopup()
    q.processEvents()
    up = combo.property("up")
    combo.hidePopup()
    combo.close()
    assert menu.objectName() == "drop" and "QMenu#drop {{ border-top: 0; }}".replace("{{", "{").replace("}}", "}") in sheet
    assert "border-bottom-color" in sheet.split("QComboBox:on {")[1].split("}")[0] and 'QComboBox[up="true"]:on' in sheet, sheet
    assert theme.colors(False)["acc"] not in sheet.split("QComboBox QAbstractItemView")[1].split("}")[0]
    assert up is True, up
    assert button.text() == "Herramientas" and button.objectName() == "menu", button.text()  # flecha de las listas
    assert seam.left() == 109 and seam.right() == menu.width() - 1 and seam.height() == 1, (seam, menu.width())
    assert shifted == [(159, menu.width() - 159), (0, 50)], (shifted, menu.width())


def test_window_combo_click_leaves_no_focus_ring():
    """Abrir y cerrar con el ratón una lista desplegable (Perfil) no le deja el borde azul del foco: solo se ve al
    llegar con Tab."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QComboBox
    root, window = visible_window()
    root.update()
    combo = next(c for c in window.options_row.findChildren(QComboBox) if not c.isEditable())
    QTest.mouseClick(combo, Qt.MouseButton.LeftButton)
    root.update()
    opened = combo.view().isVisible()
    combo.hidePopup()
    root.update()
    focused = combo.hasFocus()
    window.close()
    assert opened and not focused, (opened, focused)


def test_window_chapter_menu_closes_on_its_button():
    """El capítulo del editor es un botón ▾ como los demás: su lista se cierra al volver a pulsarlo (antes se
    cerraba y se volvía a abrir) y no lleva ◀ ▶ al lado, que ya están bajo la página del PDF."""
    from time import monotonic
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QFrame
    from lnc.qt import qtk
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("heading", 2, "Capítulo 2"),
                                      B("p", 2, "Dos.")], [0, 2])
    editor.win.show()
    root.update()
    button, pop, seen = editor.chapter_btn, editor.chapter_popup, []
    def click():
        QTest.mouseClick(editor.win.windowHandle(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         button.mapTo(editor.win, button.rect().center()))

    def again():
        seen.append(pop.isVisible())
        click()  # con el menú abierto, el clic en su botón lo cierra
        qtk.after(150, lambda: (seen.append(pop.isVisible()), pop.hide()))

    qtk.after(150, again)
    click()  # en un menú, este clic espera aquí a que se cierre
    deadline = monotonic() + 5
    while len(seen) < 2 and monotonic() < deadline:
        root.update()
    arrows = [n for n in ("prev_chapter", "next_chapter") if hasattr(editor, n)]
    style = button.objectName(), button.text().endswith("▾")
    editor.toggle_focus()  # en la barra de abajo: la lista se abre encima, unida al botón por arriba
    root.update()
    up = []
    qtk.after(100, lambda: (up.append((pop.property("up"), button.property("up"),
                                       pop.geometry().bottom() < button.mapToGlobal(button.rect().topLeft()).y() + 2,
                                       pop.findChild(QFrame, "seam").geometry().top() == pop.height() - 1)),
                            pop.hide()))
    button.showMenu()
    root.update()
    editor.win.done(0)
    window.close()
    assert seen == [True, False], seen
    assert up == [(True, True, True, True)], up
    assert not arrows and style == ("menu", False), (arrows, style)


def test_window_editor_focus_mode_buttons_and_scrollbar():
    """En pantalla completa, Aceptar y Cancelar vuelven al editor sin cerrarlo, y la barra de scroll de la hoja
    lleva la flecha del ratón, no la de ensanchar la hoja."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from lnc.ventana import app
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno.")], [0])
    editor.win.resize(1300, 700)
    editor.win.show()
    editor.sheet.textCursor().insertText("Cambio. ")
    asked = []
    saved = app.messagebox.askyesno
    app.messagebox.askyesno = lambda *a, **kw: asked.append(a) or False
    try:
        results = []
        for name in ("Aceptar", "Cancelar"):
            editor.toggle_focus()
            root.update()
            sheet = editor.sheet.geometry()
            QTest.mouseMove(editor.desk, QPoint(sheet.right() + 4, editor.desk.height() // 2))  # borde: ensanchar
            root.update()
            bar = editor.sheet.verticalScrollBar().cursor().shape()
            next(b for b in editor.win.findChildren(app.QPushButton) if b.text() == name).click()
            root.update()
            results.append((name, editor.win.isVisible(), editor.focused, bar))
        kept = editor.dirty()
    finally:
        app.messagebox.askyesno = saved
        editor.win.done(0)
        window.close()
    arrow = Qt.CursorShape.ArrowCursor
    assert results == [("Aceptar", True, False, arrow), ("Cancelar", True, False, arrow)], results
    assert kept and not asked, (kept, asked)


def test_text_editor_escape_closes_bars_not_the_editor():
    """Esc en el campo de buscar, reemplazar, enlace o dividir cierra su barra: llegaba al diálogo, que lo
    tomaba como cancelar el editor y preguntaba «¿Descartar cambios?»."""
    from lnc.ventana import app
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Texto del capítulo.")], [0])
    editor.win.show()
    editor.sheet.textCursor().insertText("Cambio ")  # con cambios, cancelar pregunta
    asked, original = [], app.messagebox.askyesno
    app.messagebox.askyesno = lambda *args, **kwargs: asked.append(args) or False
    closed = []
    try:
        for show, bar, entry in ((lambda: editor.show_find_bar(False), editor.find_frame, editor.find_entry),
                                 (lambda: editor.show_find_bar(True), editor.find_frame, editor.replace_entry),
                                 (editor.show_link_bar, editor.link_frame, editor.link_entry),
                                 (editor.show_split_bar, editor.split_frame, editor.split_entry)):
            show()
            if entry is editor.find_entry:  # tras la lista de «Todos» la ventana no está activa: el atajo no saltaba
                entry.setText("Texto")
                editor.show_all_matches()
                editor.matches_popup.hide()
            entry.setFocus()
            root.update()
            QTest.keyClick(entry, Qt.Key.Key_Escape)
            closed.append(not bar.isVisible())
        open_editor = editor.win.isVisible()
    finally:
        app.messagebox.askyesno = original
    editor.win.done(0)
    window.close()
    assert closed == [True] * 4 and not asked and open_editor, (closed, asked, open_editor)


def test_text_editor_ribbon_fits_the_screen():
    """Con las herramientas nuevas la cinta pedía ~1800 px: en 1366 (y 1093 con el zoom al 125 %) los botones
    se montaban. Las pestañas la dejan en menos de 1366 px con todos los nombres; con el zoom de Windows al
    125 %, cada nivel de fit_ribbon la estrecha (iconos, botón de capítulo más corto) y se elige el
    primero que cabe; el texto queda en la ayuda. (Sin pantalla las letras miden más que en Windows: el
    ancho real se mira con /verificar-ventana.)"""
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1: Un título largo para la cinta"),
                                      B("p", 1, "Texto.")], [0])
    from lnc.ventana import app
    from lnc.editor import texteditor
    widths = []
    for level in range(len(texteditor.CHAPTER_WIDTHS)):
        editor.ribbon_level = level
        editor.compact_to(level)
        editor.show_chapter(0)
        editor.refresh_marks()  # «Avisos (1) ▾» o «▲ 1 ▾» según el nivel
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest.value)
        widths.append(editor.ribbon_bar.sizeHint().width())
    editor.fitted = None  # si ya se ajustó al abrir (según lo rápido que vaya), no mediría y dejaría el último nivel
    editor.fit_ribbon()
    room = min(editor.win.width(), editor.win.screen().availableGeometry().width())
    level, undo, tip = editor.ribbon_level, editor.undo_btn.toolButtonStyle(), editor.undo_btn.toolTip()
    editor.win.done(0)
    window.close()
    # sin ◀ ▶ junto al capítulo, en los últimos niveles lo más ancho ya es la cinta, no la fila de las pestañas. Con
    # la Segoe UI de verdad (Qt la encuentra sin pantalla tras registrar la fuente de un EPUB) los últimos niveles
    # miden igual: solo se pide que ninguno ensanche y que el último estreche
    assert widths == sorted(widths, reverse=True) and widths[0] > widths[-1], widths
    assert widths[0] <= 1366, widths  # repartida en pestañas cabe con el nombre de cada botón
    assert level == next((n for n, w in enumerate(widths) if w <= room), len(widths) - 1), (level, widths, room)
    from PySide6.QtCore import Qt
    assert level == 0 or undo == Qt.ToolButtonStyle.ToolButtonIconOnly, (level, undo)  # solo el glifo ↶
    assert "Deshacer" in tip, tip


def test_text_editor_ribbon_hides_on_double_click_like_word():
    """Como Word: doble clic en una pestaña deja solo la fila de pestañas; un clic en una pestaña muestra la cinta
    encima de la hoja, y un clic en la hoja o usar uno de sus botones la oculta otra vez; otro doble clic la fija."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Texto.")], [0])
    editor.win.show()
    root.update()
    tabs, pages = editor.ribbon_tabs, editor.ribbon_pages
    sheet_top = editor.sheet.mapTo(editor.win, editor.sheet.rect().topLeft()).y()
    QTest.mouseDClick(tabs, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, tabs.tabRect(0).center())
    root.update()  # el doble clic también es un clic: no debe sacarla flotante enseguida
    hidden = not pages.isVisible(), editor.sheet.mapTo(editor.win, editor.sheet.rect().topLeft()).y() < sheet_top
    editor.pinned_at = 0.0  # como un clic un rato después
    tabs.tabBarClicked.emit(1)
    root.update()
    floating = editor.ribbon_float.isVisible() and pages.isVisible()
    QTest.mouseClick(editor.sheet.viewport(), Qt.MouseButton.LeftButton)  # un clic fuera
    root.update()
    closed = not editor.ribbon_float.isVisible() and not pages.isVisible()
    tabs.tabBarClicked.emit(0)
    root.update()
    editor.bold_btn.click()  # un botón de la cinta flotante: hace lo suyo y la cinta se va
    root.update()
    used = not editor.ribbon_float.isVisible()
    tabs.tabBarDoubleClicked.emit(0)
    root.update()
    pinned = pages.isVisible() and pages.parentWidget() is not editor.ribbon_float
    editor.win.done(0)
    window.close()
    assert all(hidden) and floating and closed, (hidden, floating, closed)
    assert used and pinned, (used, pinned)


def test_text_editor_ribbon_groups_centered():
    """Los botones de cada grupo de la cinta van centrados en él, como en Word, no pegados a la izquierda."""
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Texto.")], [0])
    editor.win.resize(1366, 700)
    editor.win.show()
    root.update()
    group = editor.redo_btn.parentWidget()
    undo, redo = editor.undo_btn.geometry(), editor.redo_btn.geometry()
    gaps = (abs(undo.center().x() - redo.center().x()), )
    editor.win.done(0)
    window.close()
    assert gaps[0] <= 2, (undo, redo, group)


def test_text_editor_unlink_restores_text_color():
    """Quitar un enlace deja el texto de su color: se quedaba azul hasta cerrar y abrir el editor."""
    from lnc.editor import editor as sheet_module
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "hola mundo")], [0])
    sheet = editor.sheet
    block = sheet.document().findBlockByNumber(1)
    cursor = QTextCursor(block)
    cursor.setPosition(block.position() + 4, QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(cursor)
    sheet.set_link("https://teto.example")
    linked = QTextCursor(block)
    linked.setPosition(block.position() + 2)
    blue = linked.charFormat().foreground().color().name()
    sheet.setTextCursor(cursor)
    sheet.set_link("")
    after = QTextCursor(block)
    after.setPosition(block.position() + 2)
    f = after.charFormat()
    content = sheet.content()
    editor.win.done(0)
    window.close()
    assert blue == sheet_module.QColor(sheet_module.formats.LINK_COLOR).name(), blue
    assert not f.isAnchor() and not f.fontUnderline() and not f.hasProperty(f.Property.ForegroundBrush), f
    assert "<a" not in content, content


def test_speaker_reads_every_paragraph_with_powershell():
    """La voz leía solo el primer párrafo: con la tubería de QProcess, PowerShell no veía las líneas siguientes.
    Con el PowerShell de verdad (sin hablar), cada párrafo devuelve su «ok»."""
    import os
    import time
    from lnc.ventana import app
    from lnc.editor import speech
    from lnc.qt import qtk
    if os.name != "nt":
        return
    original = speech.SPEECH_SCRIPT
    # Speaker ya pone InputEncoding y lee la línea de la voz antes: volver a ponerlo tiraba lo ya leído
    speech.SPEECH_SCRIPT = "while ($null -ne ($line = [Console]::In.ReadLine())) { [Console]::Out.WriteLine('ok') }"
    try:
        speaker, heard = speech.Speaker(), []
        speaker.done.connect(lambda: heard.append(1))
        for n in range(3):
            speaker.say(f"Párrafo {n}.")
            deadline = time.time() + 20
            while len(heard) <= n and time.time() < deadline:
                qtk.app().processEvents()
                time.sleep(0.02)
        speaker.stop()
    finally:
        speech.SPEECH_SCRIPT = original
    assert heard == [1, 1, 1], heard


def test_text_editor_ribbon_tabs_like_word():
    """La cinta va en pestañas como Word (Inicio, Formato, Insertar, Revisar, Vista): cada botón está en una sola, el
    capítulo y Revisado se ven en todas, y «Mostrar cambios» de Vista va a la par con el del menú Cambios."""
    from PySide6.QtWidgets import QAbstractButton
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Texto.")], [0])
    tabs, pages = editor.ribbon_tabs, editor.ribbon_pages
    names = [tabs.tabText(n) for n in range(tabs.count())]
    buttons = [pages.widget(n).findChildren(QAbstractButton) for n in range(pages.count())]
    owners = {b: [n for n, page in enumerate(buttons) if b in page] for page in buttons for b in page}
    where = {b.text().split("\n")[0]: names[n[0]] for b, n in owners.items()}
    visible = []
    for n in range(5):  # «Tabla» (la sexta) solo se ve con el cursor en una tabla
        tabs.setCurrentIndex(n)
        visible.append((pages.currentIndex(), editor.chapter_btn.isVisibleTo(editor.win),
                        editor.review_btn.isVisibleTo(editor.win)))
    editor.show_changes_box.setChecked(True)
    from_box = editor.show_changes_action.isChecked()
    editor.show_changes_action.setChecked(False)
    from_menu = editor.show_changes_box.isChecked()
    big = editor.read_btn.toolButtonStyle(), editor.read_btn.icon().isNull()
    tones = editor.glyph_color("▲"), editor.glyph_color("▷"), editor.colors["warn"], editor.colors["ink"]
    editor.win.done(0)
    window.close()
    assert names == ["Inicio", "Formato", "Insertar", "Revisar", "Vista", "Tabla", "Recuadro"], names
    assert not tabs.isTabVisible(5) and not tabs.isTabVisible(6)  # contextuales: solo con el cursor dentro
    assert tones[:2] == tones[2:], tones  # «Avisos» con su ▲ en rojo de aviso, como en el resto de la app
    assert all(len(n) == 1 for n in owners.values()), owners
    assert (where["N"], where["Color"], where["Símbolos"], where["Leer"], where["Navegación"]) == tuple(names[:5]), where
    assert where["S"] == where["x₂"] == "Inicio" and where["Furigana"] == "Formato" and where["Navegación"] == "Vista"
    assert visible == [(n, True, True) for n in range(5)], visible
    assert from_box and not from_menu, (from_box, from_menu)
    from PySide6.QtCore import Qt
    assert big == (Qt.ToolButtonStyle.ToolButtonTextUnderIcon, False), big


def test_text_editor_closed_schedules_nothing():
    """Al cerrar el editor, el panel del PDF aún avisaba de su nuevo tamaño y se repintaba sobre la ventana
    cerrada: «Algo falló · 'NoneType' object is not subscriptable» con el libro ya cerrado."""
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Texto.")], [0])
    editor.win.done(0)
    from PySide6.QtCore import QSize
    from PySide6.QtGui import QResizeEvent
    editor.on_panel_event(QResizeEvent(QSize(400, 300), QSize(300, 300)))
    pending = dict(editor.pending)
    window.close()
    assert not pending, pending


def test_theme_accents_are_readable():
    """Cada color de acento llega a 4,5:1 con su texto y sobre el fondo, en los dos temas (como los de siempre)."""
    from lnc.qt import theme

    def luminance(color):
        def channel(v):
            v /= 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
        return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)

    def ratio(a, b):
        high, low = sorted((luminance(a), luminance(b)), reverse=True)
        return (high + 0.05) / (low + 0.05)

    low = []
    for accent in theme.ACCENTS:
        for dark in (False, True):
            c = theme.colors(dark, accent)
            for fg, bg in (("acc_ink", "acc"), ("acc", "bg"), ("acc", "card"), ("ink", "sel")):
                if ratio(c[fg], c[bg]) < 4.5:
                    low.append((accent, dark, fg, bg, round(ratio(c[fg], c[bg]), 2)))
    assert not low, low


def test_qtk_rowlist_works_like_treeview():
    from lnc.qt import qtk

    qtk.app()
    tree = qtk.RowList(("inc", "title"), {"inc": "Tipo", "title": "Título"}, {"inc": 80, "title": 200})
    for k, title in ((0, "Uno"), (3, "Dos"), (5, "Tres")):
        tree.insert("", "end", iid=str(k), values=("Capítulo", title), tags=("chapter",))
    tree.set("3", "title", "Dos bis")
    tree.selection_set("5")
    seen = (tree.get_children(), tree.set("3", "title"), tree.selection(), tree.index("5"), tree.exists("4"),
            tree.item("3")["tags"])
    tree.delete("0")
    assert seen == (("0", "3", "5"), "Dos bis", ("5",), 2, False, ("chapter",)), seen
    assert tree.get_children() == ("3", "5")
    tree.delete(*tree.get_children())
    assert tree.get_children() == () and not tree.exists("3")


def test_qtk_rowlist_tooltip_shows_cut_text():
    """Con la ventana estrecha (zoom de Windows) los títulos largos salen cortados con «…»: al pasar el
    ratón, el tooltip los muestra enteros. Un título que cabe deja el tooltip de la lista (los atajos)."""
    from lnc.qt import qtk

    qtk.app()
    tree = qtk.RowList(("inc", "title"), {"inc": "Tipo", "title": "Título"}, {"inc": 80, "title": 200}, stretch=None)
    long_title = "Capítulo 1: Hacer frente al servicio comunitario de la capital"
    tree.insert("", "end", iid="0", values=("Capítulo", long_title))
    tree.insert("", "end", iid="1", values=("Capítulo", "Uno"))
    tree.resize(320, 200)
    tree.show()
    qtk.pump()
    from PySide6.QtCore import QPoint

    x = tree.columnViewportPosition(1) + 20  # dentro de la columna del título
    cut, fits = (tree.full_text_at(QPoint(x, tree.visualItemRect(tree.rows[i]).center().y())) for i in ("0", "1"))
    tree.close()
    assert (cut, fits) == (long_title, None), (cut, fits)


def test_qtk_textbox_understands_tk_indices():
    from lnc.qt import qtk

    qtk.app()
    text = qtk.TextBox()
    text.insert("end", "uno dos\n\ntres", ("src4",))
    text.mark_set("insert", "3.2")
    seen = [text.get("1.0", "end-1c"), text.index("insert"), text.get("insert linestart", "insert lineend"),
            text.get("1.4", "1.end"), text.index("end-1c"), "src4" in text.tag_names("3.1"),
            text.search("dos", "1.0"), text.get("1.0", "end"), text.index("insert linestart+2c")]
    with text.group():
        text.delete("1.0", "1.4")
        text.insert("1.0", "UNO ")
    text.edit_undo()
    seen.append(text.get("1.0", "1.end"))
    text.tag_add("sel", "1.0", "1.3")
    seen.append((text.index("sel.first"), text.index("sel.last"), text.tag_ranges("sel")))
    text.tag_add("italic", "1.4", "1.7")
    text.insert("1.0", "xx")  # los tags siguen al texto
    seen.append("italic" in text.tag_names("1.6") and "italic" not in text.tag_names("1.2"))
    text.tag_remove("italic", "1.0", "end")
    seen.append(text.tag_names("1.6"))
    assert seen == ["uno dos\n\ntres", "3.2", "tres", "dos", "3.4", True, "1.4", "uno dos\n\ntres\n", "3.2",
                    "uno dos", ("1.0", "1.3", ("1.0", "1.3")), True, ("src4",)], seen


def test_qtk_textbox_counts_an_emoji_as_one_character():
    """Como en Tk, un emoji es un carácter en los índices («1.0+1c», «1.2»), aunque Qt le dé dos posiciones: las
    vistas previas subrayan lo que toca."""
    from lnc.qt import qtk

    qtk.app()
    text = qtk.TextBox()
    text.insert("end", "😀ab\n😀😀c")
    text.tag_add("new", "1.0+1c", "1.0+2c")
    text.tag_add("sel", "2.2", "2.3")
    seen = [text.get("1.0+1c", "1.0+2c"), text.get("1.0"), text.index("1.end"), text.search("c", "1.0"),
            text.tag_ranges("new"), text.textCursor().selectedText(), text.index("sel.first"), text.get("2.1", "2.end")]
    text.delete("2.0")
    seen.append(text.get("2.0", "2.end"))
    assert seen == ["a", "😀", "1.3", "2.2", ("1.1", "1.2"), "c", "2.2", "😀c", "😀c"], seen


def test_qtk_textbox_closed_before_painting_its_tags():
    """Una vista previa que se cierra justo tras marcar sus tags (cambiar de aviso deprisa) no da error al
    pintarlos: el pintado pendiente se va con ella."""
    import shiboken6

    from lnc.qt import qtk

    qtk.app()
    errors, hook = [], sys.excepthook
    sys.excepthook = lambda *exc: errors.append(exc[1])
    try:
        text = qtk.TextBox()
        text.insert("end", "uno dos")
        text.tag_configure("new", foreground="red")
        text.tag_add("new", "1.0", "1.3")
        shiboken6.delete(text)
        qtk.pump()
    finally:
        sys.excepthook = hook
    assert errors == [], errors


def test_theme_controls_check_marks_and_attached_popups():
    """Tema claro: los bordes de botones y campos se distinguen del blanco (con el gris de las tarjetas se perdían).
    Una casilla marcada lleva su ✓ blanco sobre el acento (era un cuadro azul lleno). Las listas desplegables salen
    debajo de su campo y del mismo ancho, y el menú de un botón ▾ es al menos tan ancho como el botón: se ven como
    el control que se abre, no como otra ventana."""
    from lnc.ventana import app
    from lnc.qt import qtk
    from lnc.qt import theme
    from PySide6.QtWidgets import QCheckBox, QComboBox, QMenu

    def luminance(color):
        r, g, b = (int(color[i:i + 2], 16) / 255 for i in (1, 3, 5))
        f = lambda v: v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)

    light = theme.colors(False)
    edge = (luminance(light["card"]) + 0.05) / (luminance(light["edge"]) + 0.05)
    q = qtk.app()
    theme.apply(q, "Claro")
    box = QCheckBox("Índice")
    box.setChecked(True)
    box.resize(box.sizeHint())
    shot = box.grab().toImage()
    size = theme.FluentStyle.SIZE
    top = (shot.height() - size) // 2
    pixels = [shot.pixelColor(x, y).name() for x in range(size) for y in range(top, top + size)]
    combo = QComboBox()
    combo.addItems(["Uno", "Dos", "Tres"])
    combo.resize(160, 28)
    combo.show()
    combo.showPopup()
    q.processEvents()
    popup = combo.view().window().geometry()
    below = popup.top() >= combo.mapToGlobal(combo.rect().bottomLeft()).y() - 1, popup.width() >= combo.width()
    combo.hidePopup()
    combo.close()
    menu = QMenu()
    menu.addAction("Corto")
    button = qtk.menu_button("Herramientas largas", menu)
    button.resize(220, 30)
    menu.aboutToShow.emit()
    wide = menu.minimumWidth()
    assert edge >= 2.2, edge
    assert light["acc"] in pixels and light["acc_ink"] in pixels, set(pixels)
    assert all(below), (popup, combo.geometry())
    assert wide == 220, wide
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
    animated = [QApplication.isEffectEnabled(e) for e in (Qt.UIEffect.UI_AnimateCombo, Qt.UIEffect.UI_AnimateMenu)]
    assert not any(animated), animated  # se abren de golpe


def test_arrow_buttons_are_drawn_not_text():
    """Los ◀ ▶ de las vistas previas y del panel del editor se dibujan a trazos con el color del texto: como glifo de
    texto se veían pixelados. Doble (◀◀) para cambiar de capítulo."""
    from lnc.qt import qtk
    from lnc.qt import theme
    theme.apply(qtk.app(), "Claro")
    single, double = qtk.ArrowButton(1, lambda: None), qtk.ArrowButton(-1, lambda: None, double=True)
    inks = []
    for button in (single, double):
        button.resize(36, 28)
        shot = button.grab().toImage()
        row = [shot.pixelColor(x, 14).lightness() for x in range(36)]
        inks.append(sum(1 for v in row if v < 120))  # trazos oscuros en la línea del medio
    assert single.text() == "" and inks[0] >= 1 and inks[1] > inks[0], inks


def test_theme_text_is_readable():
    """Cada color de texto contra su fondo llega a 4,5:1 (WCAG AA) en los dos temas: el botón azul del
    tema oscuro (3,8:1), las filas «Quitar» y «Descartada», y los avisos «Revisar» y «Menor» no llegaban.
    El gris de lo desactivado (hint) queda fuera: WCAG no lo pide."""
    from lnc.qt import theme

    def luminance(color):
        def channel(v):
            v /= 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
        return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)

    def ratio(a, b):
        high, low = sorted((luminance(a), luminance(b)), reverse=True)
        return (high + 0.05) / (low + 0.05)

    low = []
    for dark in (False, True):
        c = theme.colors(dark)
        pairs = [(fg, c[fg], bg, c[bg]) for fg, bg in (("ink", "bg"), ("ink", "card"), ("muted", "bg"), ("muted", "card"),
                                                       ("acc_ink", "acc"), ("acc", "bg"), ("acc", "card"), ("acc", "drop"),
                                                       ("warn", "card"), ("ok", "card"))]
        pairs += [(f"fila {k}", v, "card", c["card"]) for k, v in theme.kind_colors(dark).items() if v]
        pairs += [(f"nivel {k}", v, "card", c["card"]) for k, v in theme.level_colors(dark).items()]
        for name, tags in (("editor", theme.editor_tags(dark)), ("informe", theme.diff_tags(dark))):
            pairs += [(f"{name} {k}", v["foreground"], "fondo", v.get("background", c["base"]))
                      for k, v in tags.items() if "foreground" in v]
        low += [f"{'oscuro' if dark else 'claro'}: {fg} sobre {bg} {ratio(a, b):.2f}"
                for fg, a, bg, b in pairs if ratio(a, b) < 4.5]
    assert not low, low


def test_theme_light_dark_and_bad_setting():
    """Claro y oscuro con Fusion en los dos Windows; un tema mal escrito en ajustes.json sigue al sistema."""
    from lnc.qt import qtk
    from lnc.qt import theme

    q = qtk.app()
    dark = theme.apply(q, "Oscuro")
    window_dark = q.palette().window().color().lightness()
    light = theme.apply(q, "Claro")
    window_light = q.palette().window().color().lightness()
    fallback = theme.apply(q, "Morado")
    assert dark and not light and window_dark < 80 and window_light > 200, (window_dark, window_light)
    system = q.styleHints().colorScheme() == theme.Qt.ColorScheme.Dark
    assert fallback == system and "border-radius" in q.styleSheet()
    assert theme.kind_colors(True)["subtitle"] != theme.kind_colors(False)["subtitle"]
    assert set(theme.editor_tags(True)) == set(theme.editor_tags(False))
    theme.apply(q, "Claro")


def test_window_guide_names_serious_warnings_and_colors_follow_theme():
    """La barra inferior dice qué falta antes de generar («1 aviso grave…», en singular), y los colores de
    la lista cambian con el tema: en oscuro, sin grises de fondo claro."""
    from types import SimpleNamespace

    from lnc.ventana import app
    from lnc.qt import theme

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Texto con letras rotas � aquí."), B("heading", 2, "Lado B"),
              B("p", 2, "Más texto.")]
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    guide = window.quality_btn.text()
    light = window.tree.rows["2"].foreground(0).color().name()
    window.theme_var.set("Oscuro")
    window.apply_theme()
    dark = window.tree.rows["2"].foreground(0).color().name()
    window.close()
    theme.apply(sys.modules["lnc.qt.qtk"].app(), "Claro")
    one = app._quality_summary([SimpleNamespace(level="Grave")])
    two = app._quality_summary([SimpleNamespace(level="Grave")] * 2 + [SimpleNamespace(level="Menor")])
    assert guide.startswith("▲ 1 aviso grave: revísalo antes de generar"), guide
    assert (light, dark) == (theme.kind_colors(False)["subtitle"], theme.kind_colors(True)["subtitle"]), (light, dark)
    assert one == "1 grave" and two == "2 graves · 1 menor", (one, two)


def test_qtk_dialog_filters():
    from lnc.qt import qtk

    assert qtk.filters([("PDF", "*.pdf"), ("Imagen", "*.jpg *.png")]) == "PDF (*.pdf);;Imagen (*.jpg *.png)"


def test_style_guide_tokens_icons_and_no_loose_colors():
    """docs/ui-style-guide.md: los tokens existen, ningún icono es un emoji (Windows 10 y 11 lo dibujan distinto y
    no sigue el tema) y los colores salen de theme.py. Se mira el código fuente: sin pantalla no hay fuentes."""
    import re
    from lnc.qt import theme

    assert set(theme.SPACE) == {"tight", "gap", "pad", "section"} and set(theme.FONT) == {"body", "title", "big"}
    assert set(theme.DIALOG) == {"s", "m", "l"} and all(w > 0 and h > 0 for w, h in theme.DIALOG.values())
    # Qt ignora U+FE0E: un glifo que Windows trata como emoji sale a color aunque se pida como texto.
    # Excepción: U+1F5CE (documento) sale monocromo, comprobado dibujándolo con la fuente de Windows
    emoji = re.compile("[🀀-🗍🗏-🫿⚠⏮⏭⚙⛓❗⚓]")
    assert not [k for k, v in theme.ICONS.items() if emoji.search(v)], theme.ICONS
    allowed = {"lnc/ventana/options.py": set(), "lnc/ventana/report.py": set()}
    root = REPO_ROOT
    qtk_dir = root / "lnc/qt/qtk"
    allowed.update({path.relative_to(root).as_posix(): {"#f08c00"} if path == qtk_dir / "views.py" else set()
                    for path in qtk_dir.rglob("*.py")})
    allowed.update({path.relative_to(root).as_posix(): {"#1f6fd1", "#7e57c2", "#f08c00"}
                    for path in (root / "lnc/ventana/app").rglob("*.py")})
    editor_colors = {"formats.py": {"#2a62c8", "#888888"}, "document.py": {"#888888"}, "objects.py": {"#888888"},
                     "sheet_look.py": {"#888888"},
                     # el gris de table.tabla del EPUB y los de table.tabla.juego: la tabla se ve como en el libro
                     "table_doc.py": {"#888888", "#000000", "#00219b", "#001248", "#ffffff"},
                     "sheet.py": {"#888888", "#2e9d4a"}}  # marcas que no cambian con el tema
    editor_dir = root / "lnc/editor/editor"
    allowed.update({path.relative_to(root).as_posix(): editor_colors.get(path.relative_to(editor_dir).as_posix(), set())
                    for path in sorted(editor_dir.rglob("*.py"))})
    for name, colors in allowed.items():
        text = (root / name).read_text(encoding="utf-8")
        assert not emoji.findall(text), (name, emoji.findall(text))
        loose = set(re.findall(r"#[0-9a-fA-F]{6}\b", text)) - colors
        assert not loose, (name, loose)
    guide = (root / "docs" / "ui-style-guide.md").read_text(encoding="utf-8")
    assert "«Cerrar» es `primary` solo si es la única acción del diálogo" in guide
    icon_sec = guide.split("## 7. Iconografía", 1)[1].split("\n\nReglas:", 1)[0]
    guide_icons = {}
    for line in icon_sec.splitlines():
        if line.startswith("|") and "---" not in line and "Clave" not in line:
            cells = [c.strip() for c in line.strip("|").split("|")]
            for idx in range(0, len(cells), 3):
                if idx + 1 < len(cells) and cells[idx]:
                    keys = [k.strip().strip("`") for k in cells[idx].split("/")]
                    vals = [v.strip().strip("`") for v in cells[idx + 1].split(" / ")]
                    guide_icons.update(zip(keys, vals))
    assert guide_icons == theme.ICONS, (set(guide_icons.items()) ^ set(theme.ICONS.items()))


def test_window_ux_ui_polish_and_live_theme_recolor():
    """Pulido UX/UI: «Celular» migra a «Móvil», «Restablecer» en Traducción restaura motor e idiomas conservando claves,
    cambiar de tema actualiza en vivo los diálogos abiertos y la hoja del editor, «Código HTML» usa fuente monoespaciada,
    y los buscadores distinguen «Reemplazar todo» de «Ver todos»."""
    from lnc.ventana import app
    from lnc.editor import editor as edmod
    from lnc.qt import theme
    from lnc.motor import translate
    from PySide6.QtGui import QFontInfo
    from PySide6.QtWidgets import QPushButton

    B = convert.Block
    root, window = visible_window()
    # 1. Migración silenciosa de «Celular» -> «Móvil» en ajustes y revisiones
    window.apply_state({"profile": "Celular"})
    migrated_profile = window.profile_var.get()

    # 2. Restablecer en Opciones -> Traducción conserva claves y vuelve a Google / auto -> es
    window.settings["translate"] = {"engine": "OpenAI (IA)", "src": "ja", "dst": "en",
                                    "keys": {"OpenAI (IA)": translate.protect("clave-secreta")}}
    dlg = window.open_options("Traducción")
    orig_yesno = app.qtk.messagebox.askyesno
    app.qtk.messagebox.askyesno = lambda *a, **kw: True
    try:
        dlg.reset_page()
    finally:
        app.qtk.messagebox.askyesno = orig_yesno
    reset_tr = dict(dlg.values["translate"])
    dlg.parts["cancel"]()

    # 3. Libro abierto: buscadores desambiguados, barra de progreso oculta, tema en vivo en Informe, Ortografía y Editor
    window.pdf = make_novel()
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Texto con palabrarara."), B("p", 1, "12")]
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    idle_progress = window.progress.isVisible()
    main_find_buttons = {b.text() for b in window.find_bar.findChildren(QPushButton)}

    window.quality()
    qwin = window.quality_window
    window.spelling_dialog([("palabrarara", 1, ["palabra"])])
    swin = window.spelling_window

    window.theme_var.set("Oscuro")
    window.apply_theme()
    dark_report = (qwin.parts["ring"].dark, qwin.parts["bars"].dark, qwin.parts["strip"].dark)
    qwin.close()
    swin.close()

    window.tree.selection_set("0")
    window.edit_text()
    ed = window.text_editor
    try:
        ed_find_buttons = {b.text() for b in ed.find_frame.findChildren(QPushButton)}
        ed.code.ensurePolished()
        code_font = ed.code.font()
        code_fixed = (QFontInfo(code_font).fixedPitch()
                      or code_font.family() in ("Cascadia Mono", "Consolas")
                      or code_font.styleHint() == app.QFont.StyleHint.Monospace)
        window.theme_var.set("Claro")
        window.apply_theme()
        light_tags = dict(ed.sheet.tags)
        window.theme_var.set("Oscuro")
        window.apply_theme()
        dark_tags = dict(ed.sheet.tags)
        dark_link = edmod.formats.LINK_COLOR
    finally:
        ed.win.done(0)
        window.theme_var.set("Claro")
        window.apply_theme()
    window.close()

    assert migrated_profile == "Móvil", migrated_profile
    assert reset_tr["engine"] == next(iter(translate.ENGINES)) and reset_tr["src"] == "auto" and reset_tr["dst"] == "es", reset_tr
    assert translate.unprotect(reset_tr["keys"]["OpenAI (IA)"]) == "clave-secreta", reset_tr
    assert not idle_progress, idle_progress
    assert "Reemplazar todo" in main_find_buttons and "Todos" not in main_find_buttons, main_find_buttons
    assert "Ver todos" in ed_find_buttons and "Todos" not in ed_find_buttons, ed_find_buttons
    assert dark_report == (True, True, True), dark_report
    assert code_fixed, "Código HTML debe usar fuente monoespaciada"
    assert light_tags == theme.editor_tags(False) and dark_tags == theme.editor_tags(True), (light_tags, dark_tags)
    assert dark_link == theme.colors(True)["acc"], dark_link


def test_window_glyph_buttons_have_accessible_names():
    """A1: todo botón visible sin letras (glifo o icono) recibe nombre accesible desde su ayuda emergente, sin el
    atajo entre paréntesis; uno sin ayuda queda tal cual."""
    from PySide6.QtWidgets import QAbstractButton, QPushButton

    B = convert.Block
    root, window = visible_window()
    window.pdf = make_novel()
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Texto de prueba."),
              B("heading", 2, "Capítulo 2"), B("p", 2, "Más texto.")]
    window.show_book(convert.Book("Libro", "", b"", blocks, [0, 2]))
    root.update()

    def missing_names(widget):
        missing = []
        for btn in widget.findChildren(QAbstractButton):
            if btn.isVisible() and not any(ch.isalpha() for ch in btn.text().replace("&", "")):
                if not btn.accessibleName().strip():
                    missing.append((type(btn).__name__, btn.text(), btn.toolTip()))
        return missing

    main_missing = missing_names(window.root)
    window.tree.selection_set("0")
    window.edit_text()
    ed = window.text_editor
    try:
        ed_missing = []
        for idx in range(ed.ribbon_tabs.count()):
            ed.ribbon_tabs.setCurrentIndex(idx)
            root.update()
            ed_missing.extend((idx, item) for item in missing_names(ed.win))
        center_acc = ed.center_btn.accessibleName()
        review_acc = ed.review_btn.accessibleName()
        # Botón sin ayuda emergente: no se le inventa un nombre
        bare = QPushButton("+", ed.win)
        bare.show()
        root.update()
        bare_acc = bare.accessibleName()
        bare.close()
    finally:
        ed.win.done(0)
    window.close()

    assert not main_missing, main_missing
    assert not ed_missing, ed_missing
    assert center_acc and "(Ctrl+E)" not in center_acc, center_acc
    assert review_acc and "(Ctrl+Intro)" not in review_acc, review_acc
    assert bare_acc == "", bare_acc


def test_window_shortcuts_arrows_avoid_emoji_presentation():
    """V1: en «Atajos de teclado», las flechas ↑ ↓ usan Segoe UI Symbol (monocromas en el color del texto), no el
    respaldo a emoji de Windows."""
    from lnc.qt import theme
    from PySide6.QtWidgets import QLabel

    root, window = visible_window()
    window.show_shortcuts()
    root.update()
    win = window.shortcuts_window
    arrows = [lbl for lbl in win.findChildren(QLabel)
              if lbl.objectName() == "key" and lbl.text() in ("↑", "↓")]
    for lbl in arrows:
        lbl.ensurePolished()
    info = [(lbl.text(), bool(lbl.property("sign")), lbl.font().family()) for lbl in arrows]
    window.close()

    assert 'QLabel#key[sign="true"]' in theme.QSS and "Segoe UI Symbol" in theme.QSS
    assert len(info) == 2 and {t for t, _, _ in info} == {"↑", "↓"}, info
    assert all(sign and fam == "Segoe UI Symbol" for _, sign, fam in info), info


def test_window_close_button_is_secondary_when_other_actions_exist():
    """Regla «Cerrar»: «Cerrar» es primary solo cuando es la única acción del diálogo («Atajos de teclado», visor de
    solo lectura); cuando hay acciones propias («Ilustraciones», ilustración en el explorador del editor) es secundario."""
    from lnc.ventana import app
    from PySide6.QtWidgets import QPushButton

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Texto."), B("image", 2, image=jpeg(300, 400))]
    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))

    window.images_dialog()
    root.update()
    img_close = next(b for b in window.images_window.findChildren(QPushButton) if b.text() == "Cerrar").objectName()
    window.images_window.close()

    window.show_shortcuts()
    root.update()
    sc_close = next(b for b in window.shortcuts_window.findChildren(QPushButton) if b.text() == "Cerrar").objectName()
    window.shortcuts_window.close()

    ed = app.TextEditor(window, "0", *window.section_bounds(0))
    try:
        ed.toggle_files()
        ed.show_file("OEBPS/img/b00002.jpg")
        root.update()
        file_img_close = next(b for b in ed.file_view.findChildren(QPushButton) if b.text() == "Cerrar").objectName()
        ed.show_file("OEBPS/content.opf")
        root.update()
        file_ro_close = next(b for b in ed.file_view.findChildren(QPushButton) if b.text() == "Cerrar").objectName()
        ed.file_view.close()
    finally:
        ed.win.done(0)
    window.close()

    assert img_close != "primary" and img_close == "", img_close
    assert sc_close == "primary", sc_close
    assert file_img_close == "" and file_ro_close == "primary", (file_img_close, file_ro_close)


def test_text_editor_home_ribbon_edition_group_and_font_grid():
    """V6: en «Inicio» desaparece el grupo «Deshacer», «Edición» (a la izquierda de «Fuente») reúne Deshacer, Rehacer y
    Buscar, y la fila 2 de «Fuente» arranca bajo el primer botón de la fila 1 con el mismo hueco entre botones."""
    from PySide6.QtCore import QEvent, QPoint, Qt
    from PySide6.QtWidgets import QApplication, QLabel, QLayout

    def collect_widgets(layout):
        found = []
        for idx in range(layout.count()):
            item = layout.itemAt(idx)
            if item.widget() is not None:
                found.append(item.widget())
            elif isinstance(item.layout(), QLayout):
                found.extend(collect_widgets(item.layout()))
        return found

    B = convert.Block
    root, window, ed = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Texto de prueba.")], [0])
    try:
        ed.win.resize(1366, 700)
        ed.win.show()
        root.update()
        ed.fit_ribbon()  # el ajuste que dejó pendiente el resize, ya hecho: luego no deshace el compact_to(2)
        home = ed.ribbon_pages.widget(0)
        home_row = home.layout()
        groups = {}
        group_order = []
        for idx in range(home_row.count()):
            sub = home_row.itemAt(idx).layout()
            if sub is not None:
                widgets = collect_widgets(sub)
                caption = widgets[-1].text() if widgets and isinstance(widgets[-1], QLabel) else ""
                group_order.append(caption)
                groups[caption] = widgets
        all_labels = [lbl.text() for lbl in ed.ribbon_bar.findChildren(QLabel)]
        edit_widgets = groups.get("Edición", [])
        # Posiciones en la rejilla de «Fuente» en cinta normal y en cinta estrecha (nivel >= 2)
        bold_x = ed.bold_btn.mapTo(home, QPoint(0, 0)).x()
        case_x = ed.case_btn.mapTo(home, QPoint(0, 0)).x()
        row1_gap = ed.italic_btn.geometry().left() - ed.bold_btn.geometry().right()
        row2_gap = ed.caps_btn.geometry().left() - ed.case_btn.geometry().right()
        undo_col_ok = (ed.undo_btn.geometry().top() < ed.redo_btn.geometry().top()
                       and ed.find_btn.geometry().left() > ed.undo_btn.geometry().right()
                       and ed.find_btn.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
        ed.compact_to(2)
        QApplication.sendPostedEvents(None, QEvent.Type.LayoutRequest.value)
        root.update()
        compact_text = ed.case_btn.text()
        compact_dx = abs(ed.case_btn.mapTo(home, QPoint(0, 0)).x() - ed.bold_btn.mapTo(home, QPoint(0, 0)).x())
        compact_gap = ed.caps_btn.geometry().left() - ed.case_btn.geometry().right()
        ed.find_btn.click()
        root.update()
        find_opened = ed.find_frame.isVisible()
        ed.find_frame.hide()
        ed.show_view(1)
        root.update()
        code_view_ok = ed.edit_group.isEnabled() and not ed.find_btn.isEnabled()
        ed.show_view(0)
        root.update()
        sheet_view_ok = ed.find_btn.isEnabled()
    finally:
        ed.win.done(0)
        window.close()
    assert "Deshacer" not in all_labels and "Deshacer" not in groups, (all_labels, group_order)
    assert group_order == ["Edición", "Fuente", "Párrafo"], group_order
    assert {ed.undo_btn, ed.redo_btn, ed.find_btn} <= set(edit_widgets), edit_widgets
    assert undo_col_ok, "Deshacer y Rehacer en columna con Buscar grande a su derecha"
    assert abs(case_x - bold_x) <= 2, (case_x, bold_x)
    assert abs(row2_gap - row1_gap) <= 1, (row1_gap, row2_gap)
    assert compact_text == "Aa" and compact_dx <= 2 and abs(compact_gap - row1_gap) <= 1, (
        compact_text, compact_dx, compact_gap, row1_gap)
    assert find_opened and code_view_ok and sheet_view_ok, (find_opened, code_view_ok, sheet_view_ok)


def test_text_editor_unified_zoom_controls_for_sheet_and_panel():
    """V7: la hoja y el panel derecho comparten el mismo control «− [QSlider] + N %», con sus ayudas, rangos, pasos y
    ajustes guardados, y mover cada deslizador cambia su zoom."""
    import re
    from lnc.ventana import app
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QLabel, QPushButton, QSlider

    root, window = visible_window()
    window.settings["editor_zoom"] = 120
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    ed = app.TextEditor(window, "1", 0, len(window.book.blocks))
    try:
        ed.win.showNormal()
        ed.win.resize(1300, 760)
        root.update()
        ed.split.setSizes([650, 650])
        root.update()
        ed.sheet.setTextCursor(ed.sheet.document().find("Ella penso"))
        ed.draw_source()

        def describe(bar):
            lay = bar.layout()
            items = [lay.itemAt(i).widget() for i in range(lay.count())]
            xs = [w.mapTo(ed.win, QPoint(0, 0)).x() for w in items]
            return items, xs

        sheet_items, sheet_xs = describe(ed.text_zoom_bar)
        side_items, side_xs = describe(ed.side_zoom_bar)
        init_labels = (ed.text_zoom_label.text(), ed.zoom_label.text())
        base_page_w, base_code_pt = ed.page_width(), ed.code.font().pointSizeF()
        base_canvas_w = ed.canvas.width()

        # Mover el deslizador de la hoja y pulsar − / + (paso 10, rango 50..200)
        ed.text_zoom.setValue(160)
        root.update()
        sheet_after_slider = (ed.text_zoom_label.text(), ed.page_width() > base_page_w,
                              ed.code.font().pointSizeF() > base_code_pt)
        sheet_items[0].click()  # −
        sheet_after_minus = ed.text_zoom.value(), ed.text_zoom_label.text()
        sheet_items[2].click()  # +
        sheet_after_plus = ed.text_zoom.value(), ed.text_zoom_label.text()

        # Mover el deslizador del panel y pulsar − / + / zoom() (paso 25, rango 50..300)
        ed.side_zoom.setValue(150)
        root.update()
        side_after_slider = (ed.zoom_label.text(), ed.pdf_zoom, ed.canvas.width() > base_canvas_w)
        side_items[0].click()  # −
        side_after_minus = ed.side_zoom.value(), ed.zoom_label.text(), ed.pdf_zoom
        side_items[2].click()  # +
        side_after_plus = ed.side_zoom.value(), ed.zoom_label.text(), ed.pdf_zoom
        ed.zoom(25)
        side_after_wheel = ed.side_zoom.value(), ed.zoom_label.text(), ed.pdf_zoom
        narrow_ok = 50 <= ed.side_zoom.minimumWidth() < ed.text_zoom.width()
    finally:
        ed.win.done(0)
        window.close()

    for items, xs, suffix in ((sheet_items, sheet_xs, "de la hoja"), (side_items, side_xs, "del panel")):
        assert len(items) == 4 and xs == sorted(xs) and len(set(xs)) == 4, (items, xs)
        assert isinstance(items[0], QPushButton) and items[0].text() == "−", items[0]
        assert isinstance(items[1], QSlider), items[1]
        assert isinstance(items[2], QPushButton) and items[2].text() == "+", items[2]
        assert isinstance(items[3], QLabel) and re.fullmatch(r"\d+ %", items[3].text()), items[3].text()
        assert items[0].toolTip() == f"Reducir zoom {suffix}", items[0].toolTip()
        assert items[2].toolTip() == f"Aumentar zoom {suffix}", items[2].toolTip()
    assert init_labels == ("120 %", "100 %"), init_labels
    assert sheet_after_slider == ("160 %", True, True), sheet_after_slider
    assert sheet_after_minus == (150, "150 %") and sheet_after_plus == (160, "160 %"), (
        sheet_after_minus, sheet_after_plus)
    assert side_after_slider == ("150 %", 1.5, True), side_after_slider
    assert side_after_minus == (125, "125 %", 1.25) and side_after_plus == (150, "150 %", 1.5), (
        side_after_minus, side_after_plus)
    assert side_after_wheel == (175, "175 %", 1.75) and narrow_ok, (side_after_wheel, narrow_ok)
