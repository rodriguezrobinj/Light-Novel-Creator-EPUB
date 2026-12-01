import json
from lnc.motor import convert

from tests.helpers import editor_book, make_group_pdf, make_novel, time_ns, visible_window

TMP = None


def test_window_find_moves_previews_to_the_match():
    root, window = visible_window()
    window.pdf = make_group_pdf()
    window.show_book(convert.analyze(window.pdf))
    root.update()
    k = next(k for k, b in enumerate(window.book.blocks) if "final de la historia" in b.html)
    window.show_match(k, 3, "final de la historia")
    root.update()
    selected = window.tree.set(window.tree.selection()[0], "title")
    caption = window.pdf_caption.text()
    window.find()  # el cuadro de búsqueda se abre sin errores
    root.update()
    window.close()
    assert selected == "Capitulo 2: Final", selected
    assert "página 3" in caption, caption


def test_window_shortcuts_table():
    """«Atajos de teclado…» es una tabla por grupos (lista, editor, general), cada tecla en su recuadro, con los del
    editor (F9, Ctrl+Intro) que antes no salían."""
    from PySide6.QtWidgets import QLabel

    root, window = visible_window()
    window.show_shortcuts()
    win = window.shortcuts_window
    texts = [label.text() for label in win.findChildren(QLabel)]
    keys = [label.text() for label in win.findChildren(QLabel) if label.objectName() == "key"]
    window.close()
    assert {"Lista de capítulos", "Editor de texto", "General"} <= set(texts), texts
    assert "F9" in keys and "Intro" in keys and "Panel de navegación" in texts, keys


def test_window_shortcuts_keys_not_squashed():
    """«Atajos de teclado…»: cada tecla con su alto entero (en un layout anidado quedaban aplastadas, «RePág» sin la
    g) y sin un hueco vacío al bajar del todo; «,» y «.» más grandes que las letras, que apenas se veían."""
    from PySide6.QtWidgets import QLabel, QScrollArea

    root, window = visible_window()
    window.show_shortcuts()
    root.update()
    win = window.shortcuts_window
    keys = [label for label in win.findChildren(QLabel) if label.objectName() == "key"]
    squashed = [k.text() for k in keys if k.height() < k.minimumSizeHint().height()]
    inner = win.findChild(QScrollArea).widget()
    gap = inner.height() - max(k.mapTo(inner, k.rect().bottomLeft()).y() for k in keys)
    comma = next(k for k in keys if k.text() == ",")
    sizes = (comma.font().pointSizeF(), next(k for k in keys if k.text() == "Ctrl").font().pointSizeF())
    window.close()
    assert not squashed, squashed
    assert gap < 40, gap
    assert sizes[0] > sizes[1], sizes


def test_window_status_line_is_visible():
    """El estado bajo la lista («N capítulos detectados», «Guardado: …») ocupa el hueco libre de su fila:
    con un hueco elástico al lado se quedaba con 0 px y nunca se veía."""
    B = convert.Block
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Texto " * 60)], [0]))
    root.update()
    text, width = window.status.text(), window.status.width()
    window.close()
    assert text == "1 capítulo detectado" and width > 200, (text, width)


def test_window_replace_field_keeps_room_in_a_small_window():
    """En una ventana pequeña el campo «Reemplazar por» no se encoge hasta no dejar escribir."""
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Ella dijó que sí.")], []))
    root.geometry("900x600+0+0")
    window.find()
    root.update()
    width = window.replace_entry.width()
    window.close()
    assert width >= 150, width


def test_window_ignore_warning():
    """«Ignorar» quita el aviso del informe y del botón de la barra; en «Ignorados» se puede recuperar."""
    B = convert.Block
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Texto " * 60),
                                                     B("p", 2, "12")], [0]))
    before = window.quality_btn.text()
    window.quality()
    root.update()
    parts = root.dialogs()[-1].parts
    parts["ignore"].click()
    root.update()
    ignored = (window.quality_btn.text(), window.ignored, tuple(parts["rows"]()))
    parts["show"].set("Ignorados")
    parts["fill"]()
    listed = (tuple(parts["rows"]()), parts["ignore"].text())
    parts["ignore"].click()
    root.update()
    after = (window.quality_btn.text(), window.ignored)
    window.close()
    assert before == "▲ 1 por revisar" and ignored == ("✓ Sin avisos", [["number", "12"]], ()), (before, ignored)
    assert listed == (("0",), "No ignorar") and after == ("▲ 1 por revisar", []), (listed, after)


def test_window_find_and_replace():
    """La barra de búsqueda reemplaza en el resultado elegido o en todos, Ctrl+Z lo deshace, y «Guardar como
    regla» lo pasa a los reemplazos de la serie. Solo palabras completas, como las reglas: «Tino» por
    «Rhuda» en todos dejaba «desRhuda» en «destino» (Nageki 1)."""
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Ella dijó que sí."), B("p", 2, "Dijó que no."),
              B("p", 3, "Tino vio su destino.")]
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    window.find()
    window.find_entry.setText("dijó")
    window.search_book()
    window.replace_entry.setText("dijo")
    window.find_results.setCurrentRow(0)
    window.replace_found()
    one = [b.html for b in window.book.blocks]
    window.replace_found(every=True)
    every = [b.html for b in window.book.blocks]
    window.undo()
    undone = [b.html for b in window.book.blocks]
    window.save_rule()
    rules = window.replacements
    window.find_entry.setText("Tino")
    window.search_book()
    window.replace_entry.setText("Rhuda")
    window.replace_found(every=True)
    name = window.book.blocks[3].html
    window.close()
    assert one == ["Capítulo 1", "Ella dijo que sí.", "Dijó que no.", "Tino vio su destino."], one
    assert every == ["Capítulo 1", "Ella dijo que sí.", "Dijo que no.", "Tino vio su destino."], every
    assert undone == one and rules == [["dijó", "dijo"]], (undone, rules)
    assert name == "Rhuda vio su destino.", name


def test_window_quality_opens_before_moving_previews():
    """Abrir el informe no mueve la ventana principal: llevarla al primer aviso rehacía el EPUB de la vista previa y
    congelaba la ventana 0,7 s con un libro real (recorrido de Nageki 1). Las vistas van al aviso que elige el usuario."""
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Todo en orden por aquí."), B("heading", 2, "Capítulo 2"),
              B("p", 2, "Ella abrió la puerta y dijo que"), B("p", 3, "nadie vendría.")]
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0, 2]))
    window.tree.selection_set("2")
    window.quality()  # su primer aviso: «Capítulo muy corto» del capítulo 1
    at_open = window.tree.selection()
    root.update()
    later = window.tree.selection()
    table = window.quality_window.parts["table"]
    first = window.quality_window.parts["rows"]()[0]
    table.selection_set(table.get_children()[0])  # el usuario pasa por la cabecera del grupo y elige el aviso
    table.selection_set(first)
    root.update()
    chosen = window.tree.selection()
    window.close()
    assert at_open == ("2",) and later == ("2",), (at_open, later)
    assert chosen == ("0",), chosen


def test_window_replace_in_book_without_titles():
    """Un libro sin títulos ni ilustraciones deja la lista vacía: reemplazar y deshacer funcionan igual."""
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Ella dijó que sí.")], []))
    window.find()
    window.find_entry.setText("dijó")
    window.search_book()
    window.replace_entry.setText("dijo")
    window.replace_found(every=True)
    fixed = window.book.blocks[0].html
    window.undo()
    undone = window.book.blocks[0].html
    window.close()
    assert (fixed, undone) == ("Ella dijo que sí.", "Ella dijó que sí."), (fixed, undone)


def test_window_titles_tools_and_profiles():
    from lnc.ventana import app

    root, window = visible_window()
    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capitulo Uno: El Inicio"),
                                           convert.Block("p", 1, "Texto del inicio."),
                                           convert.Block("heading", 1, "Parte 1"), convert.Block("p", 1, "Más."),
                                           convert.Block("heading", 2, "Parte 2"), convert.Block("p", 2, "Y más.")], [0])
    window.show_book(book)
    window.fix_numbers()
    numbered = window.tree.set("0", "title")
    window.parts_as_breaks()
    kinds = [window.tree.set(i, "inc") for i in ("2", "4")]
    window.undo()
    undone = [window.tree.set(i, "inc") for i in ("2", "4")]
    window.profile_var.set("E-reader de tinta")
    window.apply_profile()
    profile = (window.gray_var.get(), window.shrink_size_var.get(), window.write_options()["shrink"])
    window.profile_var.set("Lector antiguo (EPUB 2)")
    window.apply_profile()
    epub2 = window.write_options()["epub2"]
    minutes = window.tree.set("0", "min")
    window.close()
    assert numbered == "Capítulo 1: El Inicio", numbered
    assert kinds == [app.SEP, app.SEP] and undone == [app.OFF, app.OFF], (kinds, undone)
    assert profile == (True, 1400, 1400) and epub2, (profile, epub2)
    assert minutes == "1 min", minutes


def test_window_status_line_elides_and_gets_report_memos():
    """Una línea de estado larga acaba en «…» con el texto entero al pasar el ratón. Al abrir, la ventana
    recibe del proceso de trabajo lo que el informe recuerda de cada párrafo: si no, la primera edición la
    paraba 2–3 s recalculándolo entero."""
    from lnc.ventana import app
    root, window = visible_window()
    window.pdf = make_group_pdf()
    result = app._analyze(window.pdf)  # como en el proceso de trabajo
    memos = {name: dict(cache) for name, cache in result[3].items()}
    for f in convert.REPORT_MEMOS:
        f.cache.clear()  # la ventana empieza sin nada, como otro proceso
    window.show_book(*result[:3], memos)
    long_text = "Estado " + "muy largo " * 80 + "FINAL"
    window.status.setText(long_text)
    root.update()
    shown = window.status.fontMetrics().elidedText(long_text, app.Qt.TextElideMode.ElideRight, window.status.width())
    tip, text = window.status.toolTip(), window.status.text()
    paragraphs = {convert._plain(b).strip() for b in window.book.blocks if b.kind == "p"}
    seeded = paragraphs <= set(convert._facts.cache)
    window.close()
    assert shown.endswith("\u2026") and tip == long_text and text == long_text, (tip[-10:], text[-10:])
    assert seeded and memos["_facts"], (len(paragraphs), len(memos["_facts"]))


def test_window_find_counts_past_500_and_cuts_between_words():
    """Con más de 500 párrafos que lo tienen, la cuenta es la de verdad (no «500 resultados (se muestran los 500
    primeros)») y cada fragmento empieza y acaba en palabra entera, no «…r de los cazadores»."""
    B = convert.Block
    text = "Los cazadores de tesoros se reunieron en la plaza mayor antes del alba y Tino los miraba con calma total."
    blocks = [B("heading", 1, "Capítulo 1")] + [B("p", 1, text) for _ in range(620)]
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    window.find()
    window.find_entry.setText("Tino")
    window.search_book()
    count, rows, first = window.find_count.text(), window.find_results.count(), window.find_results.item(0).text()
    window.close()
    assert count == "620 párrafos · se ven los 500 primeros" and rows == 500, (count, rows)
    snippet = first.split(" · ", 1)[1]
    words = text.split()
    assert snippet.startswith("…") and snippet.strip("…").split()[0] in words, snippet
    assert snippet.rstrip("…").split()[-1] in words, snippet


def test_window_find_bar_and_result_dialog():
    """Ctrl+F abre la barra sobre la lista; elegir un resultado lleva la vista previa a su página. Al generar,
    un solo diálogo con los avisos, el tamaño y los botones."""
    from PySide6.QtWidgets import QPlainTextEdit, QPushButton, QToolButton

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    window.find()
    shown = window.find_bar.isVisible()
    window.find_entry.setText("hola")
    window.search_book()
    found = (window.find_count.text(), window.find_results.count())
    window.find_results.setCurrentRow(0)
    page = window.pdf_page
    window.close_find()
    hidden = not window.find_bar.isVisible() and not window.find_results.isVisible()
    out = TMP / "resultado.epub"
    out.write_bytes(b"x" * 2_000_000)
    window.result_dialog(str(out), ["sec1.xhtml: algo raro"])
    dialog = window.result_window
    texts = [w.toPlainText() for w in dialog.findChildren(QPlainTextEdit)]
    buttons = [b.text() for b in dialog.findChildren(QPushButton)]
    more = next((b for b in dialog.findChildren(QToolButton) if b.text() == "Más"), None)
    more_actions = [a.text() for a in more.menu().actions()] if more and more.menu() else []
    title = dialog.windowTitle()
    window.close()
    assert shown and found[1] >= 1 and found[0].startswith(f"{found[1]} párrafo"), found
    assert page == window.book.blocks[window.matches[0][0]].page - 1 and hidden, page
    assert title == "EPUB guardado con avisos" and texts == ["sec1.xhtml: algo raro"], (title, texts)
    assert "Abrir carpeta" in buttons and "Validar con EPUBCheck" in more_actions and buttons[-2:] == ["Abrir EPUB", "Cerrar"], (
        buttons, more_actions)


def test_window_terminology_is_consistent():
    """Títulos de ventana sin cifras duplicadas y etiquetas coherentes en el panel de datos sin recortar a 1366×700."""
    from lnc.ventana import app
    from PySide6.QtWidgets import QLabel

    pdf = TMP / "Terminologia - Volumen 1.pdf"
    make_novel().replace(pdf)
    root, window = visible_window()
    window.pdf = pdf
    window.show_book(convert.Book("Libro", "", b"", [
        convert.Block("heading", 1, "Capítulo 1"),
        convert.Block("p", 1, "Texto del libro.")
    ], [0]))

    # 1. Título del informe de calidad
    window.quality()
    root.update()
    quality_title = window.quality_window.windowTitle()
    window.quality_window.close()

    # 2. Título de Versiones
    window.versions()
    root.update()
    versions_title = window.versions_window.windowTitle()
    window.versions_window.close()

    # 3. Etiquetas del panel de datos y comprobación de recorte a 1366x700
    window.root.resize(1366, 700)
    window.toggle_data()
    root.update()

    labels = {lbl.text(): lbl for lbl in window.data_panel.findChildren(QLabel) if lbl.text()}
    window.close()

    assert quality_title == "Informe de calidad", quality_title
    assert versions_title == "Versiones", versions_title
    assert "Ilustrador/a:" in labels, list(labels.keys())
    assert "Volumen:" in labels, list(labels.keys())
    assert "Grupo de traducción:" in labels, list(labels.keys())
    assert "Corrector/a:" in labels, list(labels.keys())
    assert "Editor/a:" in labels, list(labels.keys())

    # Comprobación de que ninguna etiqueta relevante del panel está recortada
    for text in ("Ilustrador/a:", "Volumen:", "Grupo de traducción:", "Corrector/a:", "Editor/a:"):
        lbl = labels[text]
        req_w = lbl.fontMetrics().horizontalAdvance(text)
        act_w = lbl.width()
        assert act_w >= req_w, f"La etiqueta {text!r} se recorta: ancho {act_w} < requerido {req_w}"


def test_find_results_highlight_term_and_keep_text():
    """Menor 1: los resultados de búsqueda resaltan el término con el delegado en los dos temas sin perder el texto ni
    el recorte con «…» a la derecha."""
    from lnc.ventana import app
    from lnc.qt import theme
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QFontMetrics, QImage, QPainter
    from PySide6.QtWidgets import QStyleOptionViewItem

    B = convert.Block
    text = "Los cazadores de tesoros se reunieron en la plaza mayor y Tino los miraba con calma."
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, text)]
    root, window = visible_window()
    try:
        window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
        window.find()
        window.find_entry.setText("tino")
        window.search_book()
        delegate = window.find_results.itemDelegate()
        row_text = window.find_results.item(0).text()
        runs = delegate.runs(row_text)
        assert isinstance(delegate, app._FindHits)
        assert "".join(piece for piece, _ in runs) == row_text, runs
        assert any(hit and piece.lower() == "tino" for piece, hit in runs), runs
        fm = QFontMetrics(window.find_results.font())
        clipped = delegate.fit_runs(runs, fm, fm, 90)
        assert "".join(p for p, _ in clipped).endswith("…"), clipped
        for choice, dark in (("Claro", False), ("Oscuro", True)):
            window.theme_var.set(choice)
            window.apply_theme()
            img = QImage(900, 26, QImage.Format.Format_ARGB32)
            img.fill(theme.colors(dark)["base"])
            opt = QStyleOptionViewItem()
            opt.rect = QRect(0, 0, 900, 26)
            opt.font = window.find_results.font()
            opt.widget = window.find_results
            painter = QPainter(img)
            delegate.paint(painter, opt, window.find_results.model().index(0, 0))
            painter.end()
            want = theme.colors(dark)["sel"].lower()
            found_sel = any(img.pixelColor(x, y).name().lower() == want
                            for y in range(2, img.height() - 2, 2) for x in range(img.width()))
            assert found_sel, (choice, want)
    finally:
        window.close()


def test_window_chapter_list_tooltip_shows_full_title_or_shortcuts():
    """V4: al pedir ayuda emergente sobre una celda recortada en la lista de capítulos muestra el título entero;
    sobre una que cabe conserva la ayuda habitual de atajos (SHORTCUTS)."""
    from lnc.ventana import app
    from PySide6.QtCore import QEvent, QPoint
    from PySide6.QtGui import QHelpEvent
    from PySide6.QtWidgets import QApplication, QToolTip

    B = convert.Block
    long_title = "Capítulo 1: Hacer Frente Al Servicio Comunitario De La Capital Imperial"
    short_title = "Prólogo"
    blocks = [B("heading", 1, long_title), B("p", 1, "Texto."), B("heading", 2, short_title), B("p", 2, "Más.")]
    root, window = visible_window()
    try:
        window.show_book(convert.Book("Libro", "", b"", blocks, [0, 2]))
        window.root.resize(1100, 700)
        root.update()
        col_x = window.tree.columnViewportPosition(1) + 12
        tips = []
        for iid in ("0", "2"):
            QToolTip.hideText()
            pos = QPoint(col_x, window.tree.visualItemRect(window.tree.rows[iid]).center().y())
            ev = QHelpEvent(QEvent.Type.ToolTip, pos, window.tree.viewport().mapToGlobal(pos))
            QApplication.sendEvent(window.tree.viewport(), ev)
            tips.append(QToolTip.text())
    finally:
        window.close()
    assert tips[0] == long_title, tips[0]
    assert tips[1] == app.SHORTCUTS, tips[1]


def test_window_goto_chapter_filters_jumps_and_lists_shortcut():
    """A4(a): Ctrl+G «Ir al capítulo…» filtra los títulos de la lista, selecciona con Intro o doble clic, está en
    Herramientas (solo con libro) y sale en «Atajos de teclado» y en SHORTCUTS."""
    from lnc.ventana import app
    import shiboken6
    from lnc.qt import theme
    from PySide6.QtWidgets import QLabel

    B = convert.Block
    blocks = [B("heading", 1, "Prólogo"), B("p", 1, "Uno."),
              B("heading", 2, "Capítulo 1: El bosque"), B("p", 2, "Dos."),
              B("heading", 3, "Capítulo 2: El dragón dorado"), B("p", 3, "Tres.")]
    root, window = visible_window()
    try:
        goto_action = next((a for a in window.book_actions if "Ir al capítulo" in a.text()), None)
        hidden_before = goto_action is not None and not goto_action.isVisible()
        window.show_book(convert.Book("Libro", "", b"", blocks, [0, 2, 4]))
        root.update()
        shown_with_book = goto_action is not None and goto_action.isVisible()
        window.tree.selection_set("0")
        window.goto_chapter()
        root.update()
        win = window.goto_window
        size = (win.width(), win.height())
        parts = win.parts
        parts["entry"].setText("dragon")  # sin tilde encuentra «dragón»
        root.update()
        filtered_count = parts["list"].count()
        parts["entry"].returnPressed.emit()
        root.update()
        after_enter = (window.tree.selection(), shiboken6.isValid(win) and win.isVisible())
        # Doble clic sobre otra fila
        window.goto_chapter()
        root.update()
        win2 = window.goto_window
        win2.parts["entry"].setText("bosque")
        root.update()
        win2.parts["list"].itemDoubleClicked.emit(win2.parts["list"].item(0))
        root.update()
        after_dbl = (window.tree.selection(), shiboken6.isValid(win2) and win2.isVisible())
        window.show_shortcuts()
        root.update()
        sc_texts = [lbl.text() for lbl in window.shortcuts_window.findChildren(QLabel)]
        window.shortcuts_window.close()
    finally:
        window.close()
    assert hidden_before and shown_with_book and "\tCtrl+G" in goto_action.text(), (hidden_before, shown_with_book)
    assert size == theme.DIALOG["s"], (size, theme.DIALOG["s"])
    assert filtered_count == 1 and after_enter == (("4",), False), (filtered_count, after_enter)
    assert after_dbl == (("2",), False), after_dbl
    assert "Ctrl+G" in app.SHORTCUTS and "Ir al capítulo" in sc_texts, (app.SHORTCUTS, sc_texts)


def test_window_remove_row_status_shows_title_and_undo_hint():
    """A4(b): quitar una fila con Q (o clic hasta «Quitar») muestra en la barra de estado el título quitado y cómo
    deshacer con Ctrl+Z."""
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1: El comienzo"), B("p", 1, "Texto."),
              B("heading", 2, "Capítulo 2: El regreso"), B("p", 2, "Más.")]
    root, window = visible_window()
    try:
        window.show_book(convert.Book("Libro", "", b"", blocks, [0, 2]))
        root.update()
        window.tree.selection_set("0")
        window.tree.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Q, Qt.KeyboardModifier.NoModifier, "q"))
        root.update()
        kind_q, status_q = window.tree.set("0", "inc"), window.status.text()
        window.undo()
        restored = window.tree.set("0", "inc")
        # También al pasar a «Quitar» haciendo clic en la columna Tipo
        window.tree.selection_set("2")
        x, y, w, h = window.tree.bbox("2", "inc")
        ev = type("E", (), {"x": x + w // 2, "y": y + h // 2})()
        for _ in range(4):
            window.on_click(ev)
            if window.tree.set("2", "inc") == "Quitar":
                break
        status_click = window.status.text()
    finally:
        window.close()
    assert kind_q == "Quitar" and restored == "Capítulo", (kind_q, restored)
    assert status_q == "Quitado: «Capítulo 1: El comienzo» · Ctrl+Z para deshacer", status_q
    assert status_click == "Quitado: «Capítulo 2: El regreso» · Ctrl+Z para deshacer", status_click


def test_window_tools_menu_omits_duplicate_find_entry():
    """Menor 2: «Buscar en el libro» no se repite en el menú Herramientas; se quedan el botón Buscar y Ctrl+F."""
    B = convert.Block
    root, window = visible_window()
    try:
        window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Texto.")], [0]))
        root.update()
        menu_texts = [a.text() for a in window.tools_btn.menu().actions() if a.text()]
        find_btn_visible = window.find_btn.isVisible() and window.find_btn.text() == "Buscar"
        window.find()
        root.update()
        bar_visible = window.find_bar.isVisible()
    finally:
        window.close()
    assert not any("Buscar en el libro" in t for t in menu_texts), menu_texts
    assert find_btn_visible and bar_visible, (find_btn_visible, bar_visible)


def test_window_replacements_and_glossary_moved_to_tools_menu():
    """I6b: «Reemplazos…» y «Glosario…» salen del panel «Editar datos» y pasan a Herramientas justo tras «Ortografía…»,
    ocultos sin libro y visibles con libro, abriendo sus diálogos."""
    from PySide6.QtWidgets import QPushButton

    root, window = visible_window()
    try:
        menu_actions = [a for a in window.tools_btn.menu().actions() if a.text()]
        menu_texts = [a.text() for a in menu_actions]
        by_text = {a.text(): a for a in menu_actions}
        repl_act, gloss_act = by_text.get("Reemplazos…"), by_text.get("Glosario…")
        in_book_actions = repl_act in window.book_actions and gloss_act in window.book_actions
        hidden_without_book = (repl_act is not None and not repl_act.isVisible()
                               and gloss_act is not None and not gloss_act.isVisible())
        window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                                          convert.Block("p", 1, "Texto.")], [0]))
        window.toggle_data()
        root.update()
        panel_buttons = [b.text() for b in window.data_panel.findChildren(QPushButton)]
        visible_with_book = repl_act.isVisible() and gloss_act.isVisible()
        repl_act.trigger()
        gloss_act.trigger()
        root.update()
        repl_open = (window.replacements_window[0].isVisible(), window.replacements_window[0].windowTitle())
        gloss_open = (window.glossary_window[0].isVisible(), window.glossary_window[0].windowTitle())
        window.replacements_window[0].close()
        window.glossary_window[0].close()
    finally:
        window.close()
    spell_idx = menu_texts.index("Ortografía…")
    assert menu_texts[spell_idx + 1:spell_idx + 3] == ["Reemplazos…", "Glosario…"], menu_texts
    assert in_book_actions and hidden_without_book and visible_with_book, (
        in_book_actions, hidden_without_book, visible_with_book)
    assert "Reemplazos…" not in panel_buttons and "Glosario…" not in panel_buttons, panel_buttons
    assert "Portada…" in panel_buttons and "Más datos…" in panel_buttons, panel_buttons
    assert repl_open == (True, "Reemplazos") and gloss_open == (True, "Glosario"), (repl_open, gloss_open)


def test_palette_finds_spelling_without_accent_and_route():
    """Paleta de comandos: con un libro abierto descubre «Ortografía» en Herramientas, la búsqueda «ortografia»
    (sin tilde) la coloca primera, sin duplicados ni botones ✕, y figura en Herramientas y en SHORTCUT_GROUPS."""
    from lnc.ventana import app
    from lnc.ventana import palette

    root, window = visible_window()
    try:
        window.pdf = make_novel()
        window.show_book(convert.analyze(window.pdf))
        root.update()
        cmds = palette.commands(window)
        paths = [c.path for c in cmds]
        spelling = next((c for c in cmds if c.name == "Ortografía"), None)
        hits = palette.filter_commands(cmds, "ortografia")
        menu_texts = [a.text() for a in window.tools_btn.menu().actions() if a.text()]
        general = dict(app.SHORTCUT_GROUPS)["General"]
        dlg = window.open_palette()
        root.update()
        size = (dlg.width(), dlg.height())
        # También se pinta en tema oscuro sin fallos
        window.theme_var.set("Oscuro")
        window.apply_theme()
        root.update()
        dlg.close()
    finally:
        window.close()
    assert len(paths) == len(set(paths)), "hay rutas duplicadas en la paleta"
    assert not any(c.name == "✕" or not c.name for c in cmds), cmds
    assert spelling is not None and spelling.enabled and spelling.path == "Herramientas › Ortografía", spelling
    assert hits and hits[0].path == "Herramientas › Ortografía", hits[:3]
    assert "Paleta de comandos…\tCtrl+Mayús+P" in menu_texts, menu_texts
    assert ("Ctrl+Mayús+P", "Paleta de comandos") in general, general
    assert size[0] <= 1366 and size[1] <= 768, size


def test_palette_disables_book_commands_without_book():
    """Sin libro abierto, «Ortografía» aparece deshabilitado con «Abre un libro primero» y pulsar Intro no lo
    ejecuta."""
    from lnc.ventana import palette

    root, window = visible_window()
    called = []
    window.spelling = lambda: called.append(True)
    try:
        cmds = palette.commands(window)
        spelling = next((c for c in cmds if c.name == "Ortografía"), None)
        dlg = window.open_palette()
        opening = dlg.parts["list"].item(0).data(palette.COMMAND_ROLE)  # sin buscar: primero lo que se puede hacer
        dlg.parts["entry"].setText("ortografia")
        root.update()
        first = dlg.parts["list"].item(0).data(palette.COMMAND_ROLE)
        dlg.parts["entry"].returnPressed.emit()
        root.update()
        still_open = dlg.isVisible()
        dlg.close()
    finally:
        window.close()
    assert spelling is not None and not spelling.enabled and spelling.reason == "Abre un libro primero", spelling
    assert first is not None and first.name == "Ortografía" and not first.enabled, first
    assert not called and still_open, (called, still_open)
    assert opening is not None and opening.enabled, opening


def test_palette_runs_options_dialog():
    """Ejecutar «Opciones» desde la paleta cierra la paleta y abre el diálogo de Opciones."""
    import shiboken6

    root, window = visible_window()
    try:
        dlg = window.open_palette()
        dlg.parts["entry"].setText("opciones")
        root.update()
        dlg.parts["entry"].returnPressed.emit()
        root.update()
        palette_closed = not (shiboken6.isValid(dlg) and dlg.isVisible())
        opts = getattr(window, "options_window", None)
        opts_win = getattr(opts, "win", None)
        opts_open = opts_win is not None and shiboken6.isValid(opts_win) and opts_win.isVisible()
        if opts_open:
            opts_win.close()
    finally:
        window.close()
    assert palette_closed and opts_open, (palette_closed, opts_open)


def test_palette_double_click_on_command_with_modal_dialog():
    """Doble clic en «Vigilar una carpeta» abre el diálogo nativo «Elegir carpeta». Su bucle borra la paleta
    (cerrada con WA_DeleteOnClose) y, al cancelar, la lista volvía a un objeto borrado: la app se cerraba sola."""
    import shiboken6
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from lnc.ventana import palette

    root, window = visible_window()
    ran = []

    def modal_dialog():  # lo que hace el diálogo nativo de carpetas: su bucle atiende los borrados pendientes
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
        ran.append(True)
        return ""  # cancelar

    window.watch = ""
    window.ask_folder = modal_dialog  # el menú llama a watch_folder, y este a ask_folder al momento
    try:
        dlg = window.open_palette()
        dlg.parts["entry"].setText("vigilar una carpeta")
        root.update()
        listing = dlg.parts["list"]
        first = listing.item(0).data(palette.COMMAND_ROLE)
        rect = listing.visualItemRect(listing.item(0))
        QTest.mouseClick(listing.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())  # como el ratón: clic
        QTest.mouseDClick(listing.viewport(), Qt.MouseButton.LeftButton, pos=rect.center())  # y doble clic
        for _ in range(5):
            root.update()
        closed = not shiboken6.isValid(dlg) or not dlg.isVisible()
    finally:
        window.close()
    assert first.name == "Vigilar una carpeta", first
    assert ran == [True] and closed, (ran, closed)


def test_palette_in_text_editor_italicizes_selection():
    """En el editor, Ctrl+Mayús+P abre la paleta (con comandos de todas las pestañas de la cinta), encuentra
    «Cursiva» y ejecutarla con texto seleccionado lo pone en cursiva."""
    from lnc.editor import editor as ed_mod
    from lnc.ventana import palette
    from PySide6.QtGui import QKeySequence, QShortcut, QTextCursor

    root, window = visible_window()
    try:
        window.pdf = make_novel()
        window.show_book(convert.analyze(window.pdf))
        window.tree.selection_set("1")
        ed = window.edit_text()
        root.update()
        cmds = palette.commands(ed)
        paths = {c.path for c in cmds}
        italic_cmd = next((c for c in cmds if c.name == "Cursiva"), None)
        # Selecciona una palabra en la hoja Qt con el foco en ella y dispara Ctrl+Mayús+P
        ed.sheet.goto_source(2)
        cursor = ed.sheet.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        cursor.movePosition(QTextCursor.MoveOperation.EndOfWord, QTextCursor.MoveMode.KeepAnchor)
        selected_word = cursor.selectedText()
        ed.sheet.setTextCursor(cursor)
        ed.sheet.setFocus()
        sc = next((s for s in ed.win.findChildren(QShortcut)
                   if s.key() == QKeySequence("Ctrl+Shift+P")), None)
        assert sc is not None, "falta el atajo Ctrl+Mayús+P en el editor"
        sc.activated.emit()
        root.update()
        dlg = getattr(ed.win, "_palette_window", None)
        assert dlg is not None and dlg.isVisible(), "la paleta no se abrió desde el editor"
        dlg.parts["entry"].setText("cursiva")
        root.update()
        dlg.parts["entry"].returnPressed.emit()
        root.update()
        dumped = ed_mod.dump(ed.sheet.document())
        ed.save()
    finally:
        window.close()
    assert italic_cmd is not None and italic_cmd.path == "Inicio › Cursiva" and italic_cmd.shortcut == "Ctrl+K", italic_cmd
    # Pestañas no visibles de la cinta también están presentes
    assert "Insertar › Tabla" in paths and "Revisar › Estadísticas" in paths and "Vista › Navegación" in paths, paths
    assert selected_word and f"<i>{selected_word}</i>" in dumped, (selected_word, dumped)


def test_palette_recent_commands_come_first_on_empty_query():
    """Con búsqueda vacía salen primero los últimos comandos usados (hasta 8, guardados en palette_recent)."""
    from lnc.ventana import palette
    from lnc.util import sidefiles

    settings = TMP / f"palette-recent-{time_ns()}.json"
    root, window = visible_window(settings)
    try:
        # Ejecuta «Atajos de teclado» y luego «Opciones» desde la paleta
        for query in ("atajos de teclado", "opciones"):
            dlg = window.open_palette()
            dlg.parts["entry"].setText(query)
            root.update()
            dlg.parts["entry"].returnPressed.emit()
            root.update()
            for child in root.dialogs():
                child.close()
        saved = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8")).get(palette.RECENT_KEY)
        # Al volver a abrir con búsqueda vacía, los recientes salen arriba en orden de uso más reciente
        dlg = window.open_palette()
        root.update()
        top_two = [dlg.parts["list"].item(i).data(palette.COMMAND_ROLE).path for i in range(2)]
        dlg.close()
        # Tope de 8 recientes
        for i in range(12):
            palette.record_recent(f"Ruta › Comando {i}")
        capped = palette.load_recent()
    finally:
        window.close()
    assert saved == ["Herramientas › Opciones", "Herramientas › Atajos de teclado"], saved
    assert top_two == ["Herramientas › Opciones", "Herramientas › Atajos de teclado"], top_two
    assert len(capped) == 8 and capped[0] == "Ruta › Comando 11", capped


def test_saved_searches_save_reload_and_palette():
    """Búsquedas guardadas: sin ninguna muestra «(ninguna)» atenuado; guardar pide nombre proponiendo lo buscado,
    reemplaza si el nombre ya existe, persiste en settings['saved_searches'], recargar restaura los cinco campos y
    salta al resultado, y la paleta descubre «Guardar esta búsqueda»."""
    from lnc.ventana import app
    from lnc.ventana import palette
    from lnc.qt import qtk
    from lnc.util import sidefiles

    settings = TMP / f"saved-searches-{time_ns()}.json"
    real_ask = qtk.ask_line
    proposed = []
    root, window = visible_window(settings)
    try:
        editor_book(window, chapters=2)
        window.tree.selection_set("0")
        ed = app.TextEditor(window, "0", *window.section_bounds(0))
        try:
            ed.show_find_bar(True)
            root.update()
            empty_actions = [(a.text(), a.isEnabled()) for a in ed.saved_menu.actions() if not a.isSeparator()]
            # Regex inválida deshabilita «Guardar esta búsqueda…»
            ed.regex_box.setChecked(True)
            ed.find_entry.setText("(Uno")
            bad_enabled = ed.save_search_action.isEnabled()
            # Válida con las cinco opciones activas: habilita guardar y aparece en la paleta
            ed.find_entry.setText(r"(Uno)")
            ed.replace_entry.setText(r"[\1]")
            ed.whole_box.setChecked(True)
            ed.case_box.setChecked(True)
            root.update()
            good_enabled = ed.save_search_action.isEnabled()
            cmds = palette.commands(ed)
            hits = palette.filter_commands(cmds, "guardar esta busqueda")
            palette_cmd = hits[0] if hits else None

            def fake_ask(parent, title, label, text):
                proposed.append(text)
                return "Marcar uno"

            qtk.ask_line = fake_ask
            ed.save_current_search()
            # Guardar con el mismo nombre reemplaza sin duplicar
            ed.replace_entry.setText(r"«\1»")
            ed.save_current_search()
            ed.win.done(0)
        finally:
            qtk.ask_line = real_ask
        stored_disk = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8")).get("saved_searches")
        # Cerrar y reabrir el editor (y una ventana nueva leyendo el mismo archivo de ajustes)
        window.close()
        root, window = visible_window(settings)
        editor_book(window, chapters=2)
        window.tree.selection_set("0")
        ed2 = app.TextEditor(window, "0", *window.section_bounds(0))
        try:
            ed2.show_find_bar(True)
            ed2.find_entry.setText("otro")
            ed2.replace_entry.setText("nada")
            ed2.whole_box.setChecked(False)
            ed2.case_box.setChecked(False)
            ed2.regex_box.setChecked(False)
            ed2.fill_saved_searches()
            saved_act = next(a for a in ed2.saved_menu.actions() if a.text() == "Marcar uno")
            saved_act.trigger()
            root.update()
            restored = (ed2.find_entry.text(), ed2.replace_entry.text(), ed2.whole_box.isChecked(),
                        ed2.case_box.isChecked(), ed2.regex_box.isChecked())
            selected = ed2.sheet.textCursor().selectedText()
            ed2.win.done(0)
        finally:
            pass
    finally:
        qtk.ask_line = real_ask
        window.close()

    assert empty_actions[0] == ("(ninguna)", False), empty_actions
    assert ("Guardar esta búsqueda…", False) in empty_actions, empty_actions
    assert bad_enabled is False and good_enabled is True, (bad_enabled, good_enabled)
    assert palette_cmd is not None and palette_cmd.name == "Guardar esta búsqueda" and palette_cmd.enabled, palette_cmd
    assert palette_cmd.path == "Guardadas › Guardar esta búsqueda", palette_cmd
    assert proposed == [r"(Uno)", r"(Uno)"], proposed
    assert stored_disk == [{"name": "Marcar uno", "find": r"(Uno)", "replace": r"«\1»",
                            "whole": True, "case": True, "regex": True}], stored_disk
    assert restored == (r"(Uno)", r"«\1»", True, True, True), restored
    assert selected == "Uno", selected


def test_saved_searches_apply_batch_undo_and_delete():
    """«Aplicar o borrar guardadas…»: aplica varias búsquedas en orden a todos los capítulos informando en la barra de
    estado sin mensaje modal; deshacer revierte (en un paso por capítulo y de golpe en «Todo el libro»); borrar quita
    de settings."""
    from lnc.ventana import app
    from lnc.util import sidefiles
    from PySide6.QtCore import Qt

    settings = TMP / f"saved-batch-{time_ns()}.json"
    root, window = visible_window(settings)
    try:
        editor_book(window, chapters=2)
        window.settings["saved_searches"] = [
            {"name": "Cambiar uno", "find": "Uno", "replace": "Primero", "whole": True, "case": True, "regex": False},
            {"name": "Cambiar dos", "find": r"Dos del (\d+)", "replace": r"Segundo #\1",
             "whole": False, "case": False, "regex": True},
        ]
        window.save_settings()
        window.tree.selection_set("0")
        ed = app.TextEditor(window, "0", *window.section_bounds(0))
        try:
            b1, b2 = window.section_bounds(0), window.section_bounds(3)
            dlg = ed.manage_saved_searches()
            root.update()
            listing = dlg.parts["list"]
            row_texts = [listing.item(i).text() for i in range(listing.count())]
            initially_disabled = not dlg.parts["apply"].isEnabled() and not dlg.parts["delete"].isEnabled()
            for i in range(listing.count()):
                listing.item(i).setCheckState(Qt.CheckState.Checked)
            root.update()
            dlg.parts["apply"].click()
            root.update()
            note = ed.note.text()
            ch1_after = ed.pages[b1]["doc"].toPlainText()
            ch2_after = ed.pages[b2]["doc"].toPlainText()

            # Deshacer por capítulo (modo por defecto): un solo Ctrl+Z por capítulo revierte ambos reemplazos
            ed.open_section(*b1)
            ed.do("undo")
            ch1_undone = ed.pages[b1]["doc"].toPlainText()
            ed.open_section(*b2)
            ed.do("undo")
            ch2_undone = ed.pages[b2]["doc"].toPlainText()

            # Modo «Todo el libro»: un solo deshacer revierte ambos capítulos de una vez
            window.settings["editor_undo"] = app.UNDO_SCOPES[1]
            ed.open_section(*b1)
            ed.apply_saved_searches(ed.saved_searches())
            both_again = ("Primero" in ed.pages[b1]["doc"].toPlainText()
                          and "Segundo #2" in ed.pages[b2]["doc"].toPlainText())
            ed.do("undo")
            whole_undone = ("Uno del 1." in ed.pages[b1]["doc"].toPlainText()
                            and "Dos del 2." in ed.pages[b2]["doc"].toPlainText())
            ed.do("redo")
            whole_redone = ("Primero del 1." in ed.pages[b1]["doc"].toPlainText()
                            and "Segundo #2." in ed.pages[b2]["doc"].toPlainText())

            # Borrar desde el diálogo (también en tema oscuro) quita de settings y actualiza el menú
            window.theme_var.set("Oscuro")
            window.apply_theme()
            dlg2 = ed.manage_saved_searches()
            root.update()
            dlg2.parts["list"].item(0).setCheckState(Qt.CheckState.Checked)
            dlg2.parts["delete"].click()
            root.update()
            after_first_del = [s["name"] for s in window.settings.get("saved_searches", [])]
            dlg2.parts["list"].item(0).setCheckState(Qt.CheckState.Checked)
            dlg2.parts["delete"].click()
            root.update()
            dlg2.close()
            ed.fill_saved_searches()
            disk_after_del = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8")).get("saved_searches")
            menu_empty = ed.saved_menu.actions()[0].text()
            ed.win.done(0)
        finally:
            window.theme_var.set("Claro")
            window.apply_theme()
    finally:
        window.close()

    assert len(row_texts) == 2 and "Uno → Primero" in row_texts[0] and r"Dos del (\d+) → Segundo #\1" in row_texts[1], row_texts
    assert initially_disabled, "los botones deben empezar deshabilitados sin casillas marcadas"
    assert "Cambiar uno: 2" in note and "Cambiar dos: 2" in note, note
    assert "Primero del 1." in ch1_after and "Segundo #1." in ch1_after, ch1_after
    assert "Primero del 2." in ch2_after and "Segundo #2." in ch2_after, ch2_after
    assert "Uno del 1." in ch1_undone and "Dos del 1." in ch1_undone, ch1_undone
    assert "Uno del 2." in ch2_undone and "Dos del 2." in ch2_undone, ch2_undone
    assert both_again and whole_undone and whole_redone, (both_again, whole_undone, whole_redone)
    assert after_first_del == ["Cambiar dos"], after_first_del
    assert disk_after_del == [] and menu_empty == "(ninguna)", (disk_after_del, menu_empty)
