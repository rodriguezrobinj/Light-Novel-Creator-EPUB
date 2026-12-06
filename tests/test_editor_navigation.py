import sys
import zipfile
import pymupdf
from lnc.motor import convert

from tests.helpers import JPEG, add_page, editor_on, first_title, jpeg, make_novel, sigil_epub, time_ns, visible_window

TMP = None


def test_text_editor_opens_section_and_saves_only_changes():
    """El editor muestra la sección como section_text; aceptar sin cambios no toca el libro (los párrafos
    conservan su página), un cambio llega al libro, y cancelar con cambios pregunta antes de descartarlos."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    before = [(b.kind, b.html, b.page) for b in window.book.blocks]
    window.tree.selection_set("1")  # "Capitulo 1: Inicio": su sección son los bloques 2..5
    editor = window.edit_text()
    lines = editor.sheet.content().split(chr(10) * 2)
    shown = all(line in lines for line in convert.section_text(window.book, 2, 6).split(chr(10) * 2))
    source = editor.sheet.current_source()
    root.update()  # se maximiza ya mostrada (en Windows, maximizada al crearla quedaba pequeña)
    grabbed = editor.win.isModal() and editor.win.isMaximized()
    editor.sheet.moveCursor(QTextCursor.MoveOperation.End)
    editor.sheet.split_here()  # un párrafo vacío: no es un cambio (aceptar re-paginaría la sección)
    blank_only = not editor.dirty()
    editor.save()
    same = [(b.kind, b.html, b.page) for b in window.book.blocks] == before
    editor = window.edit_text()
    editor.sheet.goto_source(2)
    editor.sheet.textCursor().insertText("Hola ")
    original, answers = app.messagebox.askyesno, []
    try:
        app.messagebox.askyesno = lambda *args, **kwargs: answers.append(args) or False
        editor.cancel()
        kept = editor.win.isVisible()
        app.messagebox.askyesno = lambda *args, **kwargs: True
        editor.cancel()
        closed = not editor.win.isVisible()
    finally:
        app.messagebox.askyesno = original
    editor = window.edit_text()
    editor.sheet.goto_source(2)
    editor.sheet.textCursor().insertText("Hola ")
    editor.save()
    changed = window.book.blocks[2].html
    window.close()
    assert shown and source == 1 and same, (shown, source, same)
    assert grabbed and blank_only, (grabbed, blank_only)
    assert len(answers) == 1 and kept and closed, (answers, kept, closed)
    assert changed.startswith("Hola "), changed


def test_text_editor_navigates_chapters_and_saves_only_changes():
    """Como Word: la cinta dice en qué capítulo se está («Capítulo 2 de 2 · …») y su menú y Ctrl+AvPág llevan a los
    demás; hojear el PDF hasta otro capítulo lleva la hoja ahí. Lo editado en un capítulo sigue al volver y se
    marca con «•». Al aceptar se guarda solo lo cambiado: un título renombrado conserva su tipo y su ✓, todo se
    deshace con un Ctrl+Z. La página del PDF más pequeña que el panel queda en el medio."""
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    chapters = [i for i in window.tree.get_children() if window.tree.set(i, "inc") == app.ON]
    first, second = chapters[0], chapters[1]
    window.tree.set(first, "title", "Capítulo 1: El inicio")  # renombrado en la lista
    window.tree.set(second, "ok", "✓")
    before = {i: (window.tree.set(i, "inc"), window.tree.set(i, "ok")) for i in window.tree.get_children()}
    blocks_before = [(b.kind, b.html, b.page) for b in window.book.blocks]
    window.tree.selection_set(second)
    editor = window.edit_text()
    root.update()
    sheet = editor.sheet

    def lines():
        return sheet.content().split("\n\n")

    opened = (editor.current == window.section_bounds(int(second)) and lines()[0].startswith("# ")
              and sheet.current_source() == int(second))
    tooltip = editor.chapter_btn.toolTip()
    editor.zoom(-50)  # al 50 %: la página cabe y va en el medio del panel
    root.update()
    view, page = editor.scroll.viewport().geometry(), editor.canvas.geometry()
    centered = abs(page.center().y() - view.height() / 2) <= 2 and abs(page.center().x() - view.width() / 2) <= 2
    editor.mark_changed()
    labels = [editor.chapter_list.item(n).text() for n in range(editor.chapter_list.count())]
    editor.chapter_list.itemClicked.emit(editor.chapter_list.item(labels.index("Capítulo 1: El inicio")))
    shows_first = lines()[0] == "# Capítulo 1: El inicio" and editor.chapter_btn.toolTip().startswith("Capítulo 1 de 2")
    sheet.document().find("Capítulo 1: El inicio").insertText("Capítulo 1: El comienzo")
    editor.mark_changed()
    marked = any(editor.chapter_list.item(n).text().endswith("•") for n in range(editor.chapter_list.count()))
    editor.step_section(1)  # Ctrl+AvPág: el capítulo siguiente
    on_second = editor.current == window.section_bounds(int(second))
    sheet.goto_source(int(second) + 1)  # el primer párrafo del segundo capítulo
    sheet.textCursor().insertText("Nuevo. ")
    editor.open_section(*window.section_bounds(int(first)))
    kept = lines()[0] == "# Capítulo 1: El comienzo"  # lo editado sigue al volver
    # ▶ bajo la página del panel: salta al capítulo siguiente, no a la página siguiente
    next(b for b in editor.win.findChildren(app.QPushButton) if b.toolTip() == "Capítulo siguiente").click()
    synced = (editor.current == window.section_bounds(int(second))
              and editor.shown == ("page", window.book.blocks[int(second)].page))
    editor.save()
    rows = {i: (window.tree.set(i, "inc"), window.tree.set(i, "ok")) for i in window.tree.get_children()}
    title = window.tree.set(first, "title")
    paragraph = window.book.blocks[int(second) + 1].html
    edits = list(window.edits)
    window.undo()
    undone = ([(b.kind, b.html, b.page) for b in window.book.blocks] == blocks_before
              and window.tree.set(first, "title") == "Capítulo 1: El inicio")
    window.close()
    assert opened and tooltip.startswith("Capítulo 2 de 2: "), (opened, tooltip)  # el botón se acorta si no cabe
    assert centered, (view, page)
    assert shows_first and marked and on_second and kept and synced, (shows_first, marked, on_second, kept, synced)
    assert title == "Capítulo 1: El comienzo" and paragraph.startswith("Nuevo. "), (title, paragraph)
    assert rows == before, (rows, before)
    assert len(edits) == 1 and edits[0][1] - edits[0][0] == 1, edits  # solo el párrafo cambiado
    assert undone


def test_text_editor_contents_page_renames_titles():
    """En el editor, «Contenido» va primero en la lista de capítulos: su hoja tiene los capítulos y subtítulos de la
    lista, uno por línea. Cambiar uno lo renombra en la lista (y en su capítulo); una línea añadida ahí no toca el
    libro."""
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    first = next(i for i in window.tree.get_children() if window.tree.set(i, "inc") == app.ON)
    window.tree.selection_set(first)
    blocks_before = [(b.kind, b.html) for b in window.book.blocks]
    editor = window.edit_text()
    root.update()
    listed = editor.sections[0][0]
    editor.open_section(-1, -1)
    lines = editor.sheet.content().split(2 * chr(10))
    ribbon = editor.chapter_btn.toolTip()  # el texto del botón se recorta con «…»
    editor.sheet.document().find("Capitulo 1: Inicio").insertText("Capítulo 1: El inicio")
    cursor = editor.sheet.textCursor()
    cursor.movePosition(cursor.MoveOperation.End)
    cursor.insertText(chr(10) + "Una línea suelta")
    told, saved = [], app.messagebox.showinfo
    app.messagebox.showinfo = lambda title, message, **kw: told.append(message)
    try:
        editor.save()
    finally:
        app.messagebox.showinfo = saved
    title = window.tree.set(first, "title")
    blocks_after = [(b.kind, b.html) for b in window.book.blocks]
    window.close()
    assert listed == "Contenido" and "Contenido" in ribbon, (listed, ribbon)
    assert len(told) == 1 and "solo se renombran" in told[0], told  # la línea suelta no toca el libro: se dice
    assert lines[:2] == ["# Capitulo 1: Inicio", "# Capitulo 2: Final"], lines
    assert title == "Capítulo 1: El inicio", title
    assert blocks_after == blocks_before  # solo el nombre de la fila


def test_text_editor_steps_pdf_pages():
    """◀ ▶ bajo el PDF pasan de página (◀◀ ▶▶, de capítulo): la hoja va al primer párrafo de la página, cruzando
    al capítulo siguiente si hace falta, y el panel la dibuja. En la primera y la última página se apagan."""
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    first = next(i for i in window.tree.get_children() if window.tree.set(i, "inc") == app.ON)
    window.tree.selection_set(first)
    editor = window.edit_text()
    root.update()
    blocks, starts = window.book.blocks, editor.page_starts()
    pages = sorted(starts)
    editor.open_section(*next(s[1:3] for s in editor.sections if s[1] <= starts[pages[0]] < s[2]))
    editor.sheet.goto_source(starts[pages[0]])
    editor.draw_source()
    at_start = not editor.prev_page.isEnabled() and editor.next_page.isEnabled()
    seen, sections = [], set()
    for _ in pages[1:]:
        editor.next_page.click()
        k = editor.sheet.current_source()
        seen.append((blocks[k].page, editor.shown, k == starts[blocks[k].page]))
        sections.add(editor.current)
    at_end = editor.prev_page.isEnabled() and not editor.next_page.isEnabled()
    editor.prev_page.click()
    back = blocks[editor.sheet.current_source()].page
    window.close()
    assert len(pages) >= 3, pages
    assert seen == [(p, ("page", p), True) for p in pages[1:]], seen
    assert len(sections) >= 2, sections  # cruzó de capítulo
    assert at_start and at_end and back == pages[-2], (at_start, at_end, back)


def test_text_editor_pdf_click_syncs_and_copies():
    """Clic en un párrafo del PDF del panel: la hoja va a él (abriendo su capítulo) y queda recuadrado; Ctrl+C
    copia su texto tal como está en el PDF. Clic derecho: copiar el texto o la imagen bajo el puntero."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    first = next(i for i in window.tree.get_children() if window.tree.set(i, "inc") == app.ON)
    window.tree.selection_set(first)
    editor = window.edit_text()
    root.update()
    blocks = window.book.blocks
    said = next(k for k, b in enumerate(blocks) if convert._plain(b).startswith("Dijo"))
    in_first = editor.current[0] <= said < editor.current[1]
    editor.show_page(blocks[said].page - 1)  # página 4 a la vista, con la hoja aún en el capítulo 1
    root.update()
    zoom = editor.canvas.width() / window.pdf_doc[blocks[said].page - 1].rect.width
    QTest.mouseClick(editor.canvas, Qt.MouseButton.LeftButton, pos=QPoint(int(130 * zoom), int(214 * zoom)))
    root.update()
    synced = editor.sheet.current_source() == said and editor.current[0] <= said < editor.current[1]
    boxed = editor.box is not None and editor.box.contains(pymupdf.Point(130, 214))
    QTest.keyClick(editor.canvas, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    copied = QApplication.clipboard().text()
    menu = editor.source_menu(QPoint(int(130 * zoom), int(214 * zoom)))
    labels = [a.text() for a in menu.actions() if a.text()]
    # Párrafo partido entre las páginas 3 y 4: la 4 va debajo, recuadrada también, y se copia entero
    split = next(k for k, b in enumerate(blocks) if convert._plain(b).startswith("Parte de mi"))
    editor.go_block(split)
    root.update()
    below, marks = editor.below, len(editor.canvas.marks)
    QTest.keyClick(editor.canvas, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    whole = QApplication.clipboard().text()
    editor.go_block(said)
    editor.show_page(blocks[split].page)  # la página 4 sola: clic en el final del párrafo que viene de la 3
    QTest.mouseClick(editor.canvas, Qt.MouseButton.LeftButton, pos=QPoint(int(100 * zoom), int(96 * zoom)))
    root.update()
    tail_click = editor.sheet.current_source()
    editor.show_page(1)  # la ilustración a página completa
    menu = editor.source_menu(QPoint(20, 20))
    next(a for a in menu.actions() if a.text() == "Copiar imagen").trigger()
    image = QApplication.clipboard().image()
    QApplication.clipboard().clear()  # con la imagen dentro, el Qt de pruebas (offscreen) se cae al salir
    window.close()
    assert not in_first and synced and boxed, (in_first, synced, boxed)
    assert copied == "Dijo hola, y se fue.", copied
    assert "Copiar texto del párrafo\tCtrl+C" in labels and "Copiar texto de la página" in labels, labels
    assert below and below[0] == blocks[split].page and marks == 2, (below, marks)
    assert whole.startswith("Parte de mi") and whole.endswith("pagina siguiente sin problemas."), whole
    assert tail_click == split, (tail_click, split)
    assert not image.isNull(), image.size()


def test_text_editor_warns_title_is_an_image():
    """Un título que en el PDF es un dibujo (lo leyó el OCR, o lo puso el marcador del PDF sin estar en el texto)
    avisa con un botón junto a ◀ ▶ del panel al ponerse en él (no en pantalla completa); en un párrafo, el aviso se va. En la hoja, el título
    dibujado se ve como su dibujo, centrado. El zoom de la hoja no cambia de ancho entre «100 %» y «90 %». El indicador de página no cambia de ancho entre una ilustración y una página: los
    botones de los lados no se mueven. El panel del PDF deja el puntero normal: no es un enlace."""
    from time import time_ns

    from PySide6.QtCore import Qt

    doc = pymupdf.open()
    page = add_page(doc, 1, [(72, 200, "Un parrafo de prueba.", 11, "cour"), (72, 240, "Otro parrafo.", 11, "cour")])
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 200, 30), False)
    pix.clear_with(90)
    page.insert_image(pymupdf.Rect(72, 90, 400, 130), pixmap=pix, keep_proportion=False)
    path = TMP / f"titulo-imagen-{time_ns()}.pdf"
    doc.save(path)
    root, window = visible_window()
    window.pdf = path
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1", rect=(72, 90, 400, 130),
                                                                   image=pix.tobytes("png")),
                                                     convert.Block("p", 1, "Un parrafo de prueba."),
                                                     convert.Block("heading", 1, "El lado de la bruja"),
                                                     convert.Block("p", 1, "Otro parrafo."),
                                                     convert.Block("image", 1, image=pix.tobytes("jpeg"))], [0]))
    window.tree.selection_set(window.tree.get_children()[0])
    editor = window.edit_text()
    # de una pantalla de 1366 px: maximizado en la de offscreen (800 px), la fila de ◀ ▶ no cabía en el panel y los
    # botones se pisaban, así que cualquier cambio de ancho movía ▶
    root.update()  # tras abrirse maximizado
    editor.win.showNormal()
    editor.win.resize(1366, 760)
    root.update()
    shown = []
    for k in range(5):
        editor.sheet.goto_source(k)
        editor.draw_source()
        root.update()
        shown.append((editor.source_note.isVisibleTo(editor.win), editor.next_page.x()))
    # A 1093 px (1366 con el zoom de Windows al 125 %) el aviso ensanchaba el panel y la hoja se estrechaba y
    # recolocaba su texto al entrar o salir de un título dibujado: su hueco está siempre
    editor.win.resize(1093, 760)
    panel = []
    for k in (1, 0, 1):
        editor.sheet.goto_source(k)
        editor.draw_source()
        root.update()
        panel.append((editor.source_note.isVisibleTo(editor.win), editor.side.width(), editor.sheet.width()))
    editor.win.resize(1366, 760)
    root.update()
    text = editor.source_note.text()
    # El título dibujado se ve como su dibujo en la hoja y se guarda como su texto
    drawn = editor.sheet.document().firstBlock().text() == "￼" and editor.sheet.content().startswith("# Capítulo 1\n")
    hand = editor.canvas.cursor().shape() != Qt.CursorShape.ArrowCursor  # el panel no es un enlace
    centered = bool(editor.sheet.document().firstBlock().blockFormat().alignment() & Qt.AlignmentFlag.AlignHCenter)
    beside = editor.source_note.parentWidget() is editor.next_page.parentWidget()  # junto a ◀ ▶ del panel
    editor.toggle_focus()  # pantalla completa: sin el aviso
    root.update()
    focused = editor.source_note.isVisible()
    editor.toggle_focus()
    root.update()
    slider = editor.text_zoom.x()
    editor.text_zoom.setValue(90)  # «100 %» -> «90 %»: la barra no se mueve
    root.update()
    still = editor.text_zoom.x() == slider
    editor.cancel()
    window.images_dialog()  # el dibujo del título también está entre las ilustraciones
    listing = window.images_window.parts["list"]
    pictures = [listing.item(n).text().split(chr(10))[0] for n in range(listing.count())]
    window.close()
    assert pictures == ["Ilustración 1 · pág. 1 · título de «Capítulo 1»", "Ilustración 2 · pág. 1 · Capítulo 1"], pictures
    assert drawn and centered and not hand and beside and not focused and still, (
        drawn, centered, hand, beside, focused, still, editor.sheet.content()[:40])
    assert [on for on, _ in shown] == [True, False, True, False, False] and "imagen" in text, (shown, text)
    assert len({x for on, x in shown if not on}) == 1, shown  # la ilustración (k = 4) no mueve el botón
    assert [on for on, _, _ in panel] == [False, True, False] and len({(w, s) for _, w, s in panel}) == 1, panel


def test_text_editor_chapter_list_is_a_small_popup():
    """Con muchos capítulos (Mitsuha 1: 34) la lista ocupaba toda la pantalla en columnas: es un desplegable
    pequeño con scroll bajo el botón, que se filtra escribiendo y se cierra al elegir."""
    import shiboken6

    from lnc.ventana import app
    from lnc.qt import qtk

    root, window = visible_window()
    blocks = []
    for n in range(40):
        blocks += [convert.Block("heading", n + 1, f"Capítulo {n}: Un título bastante largo para la lista número {n}"),
                   convert.Block("p", n + 1, "Texto.")]
    doc = pymupdf.open()
    for n in range(40):
        add_page(doc, n + 1, [(72, 100, f"Pagina {n}", 11, "helv")])
    window.pdf = TMP / f"cuarenta-{time_ns()}.pdf"
    doc.save(window.pdf)
    window.show_book(convert.Book("Libro", "", b"", blocks, list(range(0, 80, 2))))
    window.tree.selection_set("0")
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    root.update()
    pop, seen = editor.chapter_popup, {}

    def look():  # con el menú abierto: el clic de abajo espera a que se cierre
        seen["shown"], seen["size"] = pop.isVisible(), pop.size()
        seen["screen"], seen["box"] = pop.screen().availableGeometry(), pop.frameGeometry()
        editor.chapter_filter.setText("título bastante largo para la lista número 37")
        seen["visible"] = [editor.chapter_list.item(n).text() for n in range(editor.chapter_list.count())
                           if not editor.chapter_list.item(n).isHidden()]
        editor.chapter_filter.returnPressed.emit()

    qtk.after(100, look)
    qtk.after(3000, lambda: shiboken6.isValid(pop) and pop.hide())  # si look falla, el menú no se queda abierto
    editor.chapter_btn.showMenu()
    root.update()
    shown, size, screen, box, visible = (seen.get(k) for k in ("shown", "size", "screen", "box", "visible"))
    inside = bool(screen) and screen.contains(box)
    went = editor.current == window.section_bounds(74) and not pop.isVisible()
    editor.win.done(0)
    window.close()
    assert shown and size.width() <= 480 and size.height() <= 420 and inside, (shown, size, screen, box)
    assert len(visible) == 1 and visible[0].startswith("Capítulo 37"), visible
    assert went


def test_text_editor_styles_links_and_find_reach_the_book():
    """La cinta del editor: un párrafo nuevo con estilo Subtítulo llega a la lista como subtítulo, un capítulo
    pasado a Subtítulo cambia su fila; un enlace puesto con la barra llega al libro (una dirección sin http
    no); buscar salta de capítulo y «Reemplazar todo» cambia todos los capítulos."""
    from lnc.ventana import app
    from lnc.editor import texteditor

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    chapters = [i for i in window.tree.get_children() if window.tree.set(i, "inc") == app.ON]
    first, second = chapters[0], chapters[1]
    window.tree.selection_set(first)
    editor = window.edit_text()
    root.update()
    sheet = editor.sheet
    sheet.goto_source(int(first) + 1)
    sheet.split_here()
    cursor = sheet.textCursor()
    cursor.movePosition(cursor.MoveOperation.PreviousBlock)  # el párrafo nuevo, vacío, queda encima
    sheet.setTextCursor(cursor)
    sheet.textCursor().insertText("Lado de Teto")
    editor.style.activated.emit(texteditor.STYLES.index("Subtítulo"))
    cursor = sheet.document().find("Primera")  # una palabra del primer párrafo
    sheet.setTextCursor(cursor)
    word = cursor.selectedText()
    editor.show_link_bar()
    editor.link_entry.setText("example.com")
    editor.apply_link()
    refused = editor.link_frame.isVisible() and "http" in editor.link_info.text()
    editor.link_entry.setText("https://example.com")
    editor.apply_link()
    editor.find_entry.setText("parrafo")
    jumped = editor.find(1) and editor.find(1)
    editor.find_entry.setText("Final")
    editor.find(1)
    other_chapter = editor.current == window.section_bounds(int(second))
    editor.find_entry.setText("linea")
    editor.replace_entry.setText("fila")
    editor.replace_everywhere()
    replaced = editor.find_info.text()
    editor.open_section(*window.section_bounds(int(second)))
    sheet.goto_source(int(second))
    editor.style.activated.emit(texteditor.STYLES.index("Subtítulo"))
    editor.save()
    kinds = {window.tree.set(i, "title"): window.tree.set(i, "inc") for i in window.tree.get_children()}
    text = " ".join(b.html for b in window.book.blocks)
    window.close()
    assert refused, editor.link_info.text()
    assert kinds.get("Lado de Teto") == app.OFF and kinds["Capitulo 2: Final"] == app.OFF, kinds
    assert f'<a href="https://example.com">{word}</a>' in text, text[:300]
    assert jumped and other_chapter, (jumped, other_chapter)
    assert replaced.endswith("reemplazos") and "linea" not in text.lower() and "fila" in text, (replaced, text[:200])


def test_text_editor_links_take_the_theme_blue():
    """Los enlaces de la hoja salen en el azul del tema: con el oscuro, el claro fijo apenas se leía (3:1)."""
    from lnc.editor import editor as ed
    from lnc.qt import theme

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, 'Ver <a href="https://example.com">la web</a>.')]
    root, window, editor = editor_on(blocks, [0], dark=True)
    block = editor.sheet.document().findBlockByNumber(1)
    it, colors = block.begin(), []
    while not it.atEnd():
        f = it.fragment().charFormat()
        if f.isAnchor():
            colors.append(f.foreground().color().name())
        it += 1
    editor.win.done(0)
    window.close()
    ed.formats.LINK_COLOR = theme.colors(False)["acc"]  # las hojas sueltas de otras pruebas, como antes
    assert colors == [theme.colors(True)["acc"]], colors


def test_window_editor_regex_box_marks_bad_expressions():
    """La casilla «.*» de la barra de búsqueda: una expresión mal escrita pone el aviso y no busca ni reemplaza;
    bien escrita, «Reemplazar todo» usa los grupos en todo el libro."""
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    window.tree.selection_set([i for i in window.tree.get_children() if window.tree.set(i, "inc") == app.ON][0])
    editor = window.edit_text()
    root.update()
    editor.show_find_bar(True)
    editor.regex_box.setChecked(True)
    editor.find_entry.setText("(linea")
    bad = editor.find_info.text(), editor.find(1)
    editor.replace_everywhere()
    editor.find_entry.setText(r"(l)inea")
    ok = editor.find_info.text()
    editor.replace_entry.setText(r"\1ínea")
    editor.replace_everywhere()
    editor.save()
    text = " ".join(b.html for b in window.book.blocks)
    window.close()
    assert bad[0] == "Expresión no válida: falta cerrar un paréntesis (carácter 1)" and bad[1] is False, bad
    assert ok == "", ok
    assert "linea" not in text and "línea" in text, text[:300]


def test_window_editor_reads_aloud_paragraph_by_paragraph():
    """«Leer» lee desde el párrafo del cursor, uno a uno, saltando ilustraciones, con el fondo del que se lee; un
    clic en la hoja, Esc o cambiar de capítulo la paran; sin voz en español, un aviso lo explica."""
    from lnc.ventana import app
    from lnc.editor import texteditor
    from lnc.editor import speech
    from PySide6.QtCore import QObject, Signal

    class FakeSpeaker(QObject):
        done, failed = Signal(), Signal(str)
        said, stops = [], []

        def say(self, text):
            self.said.append(text)

        def stop(self):
            self.stops.append(1)

    original, info = texteditor.language_tools.Speaker, app.messagebox.showinfo
    told = []
    texteditor.language_tools.Speaker = FakeSpeaker
    app.messagebox.showinfo = lambda title, message, **_: told.append(message)
    try:
        root, window = visible_window()
        window.pdf = make_novel()
        window.show_book(convert.analyze(window.pdf))
        window.tree.selection_set([i for i in window.tree.get_children() if window.tree.set(i, "inc") == app.ON][0])
        editor = window.edit_text()
        root.update()
        sheet = editor.sheet
        first = sheet.document().firstBlock().next()  # tras el título
        sheet.setTextCursor(texteditor.QTextCursor(first))
        editor.read_btn.click()
        speaker = editor.speaker
        speaker.done.emit()
        two = list(speaker.said)
        marked = any(s.cursor.block() == editor.reading for s in sheet.extraSelections())
        checked = editor.read_btn.isChecked()
        sheet.setTextCursor(texteditor.QTextCursor(sheet.document().firstBlock()))  # como un clic en otro sitio
        clicked = editor.reading, editor.read_btn.isChecked()
        editor.read_btn.click()
        editor.win.reject()  # Esc: calla la voz y no cierra el editor
        escaped = editor.reading, editor.win.isVisible()
        editor.read_btn.click()
        speaker.failed.emit(speech.NO_VOICE)
        failed = editor.reading
        window.close()
    finally:
        texteditor.language_tools.Speaker, app.messagebox.showinfo = original, info
    texts = [first.text(), first.next().next().text()]  # en medio, una ilustración: se salta
    assert first.next().text() == "￼" and two == texts, (two, texts)
    assert told == [speech.NO_VOICE], told
    assert marked and checked, (marked, checked)
    assert clicked == (None, False), clicked
    assert escaped == (None, True), escaped
    assert failed is None


def test_window_editor_panel_draws_a_very_tall_page():
    """Una página muy alta y estrecha (o el panel muy ancho) con el zoom al máximo: MuPDF no hacía la imagen
    («Overly large image») y salía «Algo falló». Se dibuja más pequeña."""
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno.")], [0])
    tall = pymupdf.open()
    tall.new_page(width=20, height=30000)
    window.pdf_doc = tall
    editor.pdf_zoom = 3.0
    try:
        editor.show_page(0)
        drawn = editor.page_zoom
    finally:
        editor.win.done(0)
        window.close()
    assert 0 < drawn <= (sys.modules["lnc.editor.texteditor"].PAGE_PIXELS / (20 * 30000)) ** 0.5, drawn  # sin tope, ~60


def test_editor_navigation_panel():
    """F9 abre el panel de navegación con los títulos, avisos, comentarios y cambios del capítulo y su cuenta; un
    clic lleva al párrafo. Se recuerda abierto para la próxima vez."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from lnc.ventana import app

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno dos."), B("heading", 1, "Parte dos"), B("p", 1, "Tres."),
              B("p", 1, "Cuatro.")]
    root, window, editor = editor_on(blocks, [0])
    editor.issues = {3: [convert.Issue("x", 3, 1, "Menor", "Aviso de prueba", "", "")],
                     4: [convert.Issue("comment", 4, 1, "Revisar", "Comentario del revisor", "Mirar esto", "")]}
    c = editor.sheet.textCursor()
    c.setPosition(editor.sheet.document().findBlockByNumber(1).position())
    c.insertText("Cambiado. ")
    editor.refresh_marks()
    hidden = editor.nav.isHidden()
    QTest.keyClick(editor.sheet, Qt.Key.Key_F9)
    groups = [editor.nav.topLevelItem(n) for n in range(editor.nav.topLevelItemCount())]
    names = [g.text(0) for g in groups]
    notes = [groups[2].child(0).text(0)] if groups[2].childCount() else []
    target = groups[1].child(0)
    editor.nav_go(target)
    went = editor.sheet.textCursor().block().blockNumber()
    remembered = window.settings.get("editor_nav")
    editor.win.done(0)
    again = app.TextEditor(window, "0", *window.section_bounds(0))
    shown_again = not again.nav.isHidden()
    QTest.keyClick(again.sheet, Qt.Key.Key_F9)
    again.win.done(0)
    window.close()
    assert hidden, "el panel empieza oculto"
    assert names == ["Títulos (2)", "Avisos (1)", "Comentarios (1)", "Cambios (1)"], names
    assert notes == ["Mirar esto"] and went == 3, (notes, went)
    assert remembered is True and shown_again and window.settings["editor_nav"] is False


def test_epub_file_groups_like_calibre():
    """Archivos de un EPUB en los grupos del explorador de Calibre: el texto en orden de lectura (lo que no está en el
    spine, al final), lo demás por nombre, y «mimetype» fuera. write_epub dice dónde empieza cada sección."""
    from lnc.motor import faithful

    with zipfile.ZipFile(sigil_epub(TMP / "Sigil archivos.epub")) as z:
        groups = faithful.file_groups(z)
    B = convert.Block
    pdf = convert.Book("Libro", "", JPEG, [B("p", 1, "Antes."), B("heading", 1, "Cap 1"), B("p", 1, "Uno."),
                                           B("heading", 2, "Cap 2"), B("p", 2, "Dos.")], [1, 3])
    firsts = convert.write_epub(pdf, [(1, "Cap 1"), (3, "Cap 2")], TMP / "secciones.epub")
    texts = [f"OEBPS/Text/{n}.xhtml" for n in ("cubierta", "titulo", "capitulo01", "capitulo02", "notas", "nav")]
    assert groups == [("Texto", texts), ("Estilos", ["OEBPS/Styles/style.css"]),
                      ("Imágenes", ["OEBPS/Images/cover.jpg", "OEBPS/Images/lamina 1.jpg", "OEBPS/Images/lamina.jpg"]),
                      ("Tipos de letra", ["OEBPS/Fonts/Lucida.ttf"]),
                      ("Miscelánea", ["META-INF/container.xml", "OEBPS/content.opf"])], groups
    assert firsts == {"sec001.xhtml": 0, "sec002.xhtml": 1, "sec003.xhtml": 3}, firsts


def test_editor_file_explorer():
    """Vista → «Archivos» abre el explorador de archivos, como el de Calibre: con un EPUB, sus archivos en grupos; un
    clic en el de un capítulo lo abre en la hoja y uno en la hoja de estilo la muestra de solo lectura. Con un PDF,
    los del EPUB que se generará (sec00N.xhtml, cada uno su capítulo). Se recuerda abierto."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from lnc.ventana import app

    src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
    root, window = visible_window()
    window.pdf = src
    window.show_book(convert.analyze(src))
    k = window.book.candidates[2]
    window.tree.selection_set(str(k))
    ed = app.TextEditor(window, str(k), *window.section_bounds(k))
    hidden = ed.files.isHidden()
    ed.toggle_files()
    groups = {ed.files.topLevelItem(n).text(0): ed.files.topLevelItem(n) for n in range(ed.files.topLevelItemCount())}
    texts = [groups["Texto"].child(n).text(0) for n in range(groups["Texto"].childCount())]
    css_size = groups["Estilos"].child(0).text(1)
    second = next(groups["Texto"].child(n) for n in range(groups["Texto"].childCount())
                  if groups["Texto"].child(n).text(0) == "capitulo02.xhtml")
    ed.files_go(second)
    opened = ed.current
    expected = window.section_bounds(window.book.candidates[3])
    where = ed.files.visualItemRect(groups["Estilos"].child(0)).center()
    QTest.mouseClick(ed.files.viewport(), Qt.MouseButton.LeftButton, pos=where)  # doble clic como el ratón
    QTest.mouseDClick(ed.files.viewport(), Qt.MouseButton.LeftButton, pos=where)
    panel = ed.css_panel
    shown = panel.parts["code"]
    css, is_css_edit, read_only = shown.toPlainText(), isinstance(shown, app.editor.CssEdit), shown.isReadOnly()
    css_docked = not panel.isHidden() and ed.file_view is None
    panel.parts["cancel"].click()
    remembered = window.settings.get("editor_files")
    ed.win.done(0)
    window.close()
    root2, window2, pdf_ed = editor_on([convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, "Uno."),
                                        convert.Block("heading", 2, "Capítulo 2"), convert.Block("p", 2, "Dos.")], [0, 2])
    pdf_ed.toggle_files()
    group = pdf_ed.files.topLevelItem(0)
    names = [group.child(n).text(0) for n in range(group.childCount())]
    pdf_ed.files_go(next(group.child(n) for n in range(group.childCount()) if group.child(n).text(0) == "sec002.xhtml"))
    pdf_opened = pdf_ed.current
    pdf_ed.win.done(0)
    again = app.TextEditor(window2, "0", *window2.section_bounds(0))
    shown_again = not again.files.isHidden()
    again.toggle_files()
    again.win.done(0)
    window2.close()
    assert hidden, "el explorador empieza oculto"
    assert list(groups) == ["Texto", "Estilos", "Imágenes", "Tipos de letra", "Miscelánea"], list(groups)
    assert texts[:3] == ["cubierta.xhtml", "titulo.xhtml", "capitulo01.xhtml"], texts
    assert opened == expected, (opened, expected)
    assert ".lucida" in css and is_css_edit and not read_only and css_docked, (css, is_css_edit, read_only, css_docked)
    assert css_size.endswith(" B") and css_size[0].isdigit(), css_size  # el peso de cada archivo, a su lado
    assert remembered is True and shown_again and window2.settings["editor_files"] is False
    assert group.text(0) == "Texto" and "sec001.xhtml" in names and "cover.xhtml" in names, names
    assert pdf_opened == (2, 4), pdf_opened


def test_editor_file_explorer_opens_one_window():
    """Varios dobles clics en un archivo del explorador (imagen, estilo, texto o miscelánea) dejan una sola ventana:
    el mismo archivo trae al frente la que ya está, otro la sustituye."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from lnc.ventana import app

    src = sigil_epub(TMP / "Sigil - Volumen 14 una ventana.epub")
    root, window = visible_window()
    window.pdf = src
    window.show_book(convert.analyze(src))
    k = window.book.candidates[2]
    window.tree.selection_set(str(k))
    ed = app.TextEditor(window, str(k), *window.section_bounds(k))
    ed.toggle_files()
    groups = {ed.files.topLevelItem(n).text(0): ed.files.topLevelItem(n) for n in range(ed.files.topLevelItemCount())}

    def viewers():
        return [w for w in ed.win.findChildren(app.Dialog) if w.isVisible()]

    def double_click(item, times):
        where = ed.files.visualItemRect(item).center()
        for _ in range(times):
            QTest.mouseClick(ed.files.viewport(), Qt.MouseButton.LeftButton, pos=where)
            QTest.mouseDClick(ed.files.viewport(), Qt.MouseButton.LeftButton, pos=where)
            root.update()

    double_click(groups["Estilos"].child(0), 3)
    css_dialogs, css_visible = len(viewers()), not ed.css_panel.isHidden()
    double_click(groups["Imágenes"].child(0), 3)
    same = len(viewers())
    double_click(groups["Miscelánea"].child(0), 2)
    other = len(viewers())
    title = ed.file_view.windowTitle()
    ed.file_view.close()
    root.update()
    double_click(groups["Imágenes"].child(0), 1)  # cerrada la de antes, abre otra
    reopened = len(viewers())
    ed.file_view.close()
    ed.css_panel.parts["cancel"].click()
    ed.win.done(0)
    window.close()
    assert css_dialogs == 0 and css_visible, (css_dialogs, css_visible)
    assert same == 1, same
    assert other == 1 and title == groups["Miscelánea"].child(0).text(0), (other, title)
    assert reopened == 1, reopened


def test_editor_work_log():
    """«Cifras» cuenta el trabajo: aceptar suma los párrafos cambiados y el tiempo de hoy, marcar revisado suma un
    capítulo (desmarcar no resta), y el resumen da hoy, los últimos 7 días y el total."""
    from datetime import date, timedelta
    from lnc.ventana import app
    from lnc.editor import texteditor

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 1, "Dos."), B("heading", 2, "Capítulo 2"),
              B("p", 2, "Tres.")]
    root, window, editor = editor_on(blocks, [0, 3])
    today = date.today().isoformat()
    window.work = {"2000-01-01": {"minutes": 30, "paragraphs": 5, "reviewed": 1}}
    c = editor.sheet.textCursor()
    c.setPosition(editor.sheet.document().findBlockByNumber(1).position())
    c.insertText("Cambiado. ")
    editor.opened -= 120  # dos minutos abierto
    yes_no = app.messagebox.askyesno
    app.messagebox.askyesno = lambda *_, **__: True  # «¿Diste por terminado…?»
    try:
        editor.toggle_reviewed()
    finally:
        app.messagebox.askyesno = yes_no
    editor.open_section(*window.section_bounds(0))
    editor.toggle_reviewed()  # desmarcar
    editor.show_stats()
    stats = [w.text() for w in editor.stats_window.findChildren(app.QLabel)]
    editor.stats_window.close()
    editor.save()
    day = window.work[today]
    saved = window.review_state()["work"][today]
    old = (date.today() - timedelta(days=3)).isoformat()
    summary = texteditor._work_summary({today: {"minutes": 10, "paragraphs": 2}, old: {"minutes": 50, "reviewed": 1},
                                 "2000-01-01": {"minutes": 5}}, today)
    window.close()
    assert day["paragraphs"] == 1 and day["reviewed"] == 1 and 2 <= day["minutes"] < 3, day
    assert saved == day, saved
    assert "Tu trabajo" in stats and "Párrafos cambiados" in stats and "2 min" in stats, stats
    assert summary == [("Hoy", 10, 2, 0), ("Últimos 7 días", 60, 2, 1), ("Total del libro", 65, 2, 1)], summary
    assert texteditor._duration(65) == "1 h 05 min" and texteditor._duration(45) == "45 min"


def test_text_editor_review_split_find_and_stats():
    """Ctrl+Intro marca el capítulo como revisado y abre el siguiente sin revisar; «Dividir» parte el
    capítulo y al aceptar la lista tiene la fila nueva; buscar con palabra completa y mayúsculas, y «Todos»
    lista cada resultado; las cifras cuentan palabras y diálogo."""
    from lnc.ventana import app
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "—Él dijo algo. Aquél no."),
                                      B("p", 1, "Narración de él y del Él grande."),
                                      B("heading", 2, "Capítulo 2"), B("p", 2, "Más texto aquí.")], [0, 3])
    asked, answer = [], [False]
    yes_no = app.messagebox.askyesno
    app.messagebox.askyesno = lambda title, message, **_: asked.append(message) or answer[0]
    try:
        editor.toggle_reviewed()  # se pregunta antes: «No» lo deja sin marcar
        refused = window.tree.set("0", "ok") == "" and editor.current == window.section_bounds(0)
        refused = refused and not editor.review_btn.isChecked()
        answer[0] = True
        editor.toggle_reviewed()
        reviewed = window.tree.set("0", "ok") == "✓" and editor.current == window.section_bounds(3)
        editor.open_section(*window.section_bounds(0))
        editor.toggle_reviewed()  # desmarcar no pregunta
        editor.toggle_reviewed()
    finally:
        app.messagebox.askyesno = yes_no
    assert refused and len(asked) == 3 and "Capítulo 1" in asked[0], asked
    label = editor.review_btn.toolTip()
    editor.open_section(*window.section_bounds(0))
    editor.find_entry.setText("él")
    loose = len(editor.all_matches())
    editor.whole_box.setChecked(True)
    whole = len(editor.all_matches())
    editor.case_box.setChecked(True)
    exact = [text for _, _, text in editor.all_matches()]
    editor.show_all_matches()
    listed = editor.matches_popup.isVisible()
    editor.matches_popup.hide()
    editor.show_stats()
    grid = [w.text() for w in editor.stats_window.findChildren(app.QLabel)]
    editor.stats_window.close()
    cursor = editor.sheet.document().find("Narración")
    cursor.setPosition(cursor.selectionStart())
    editor.sheet.setTextCursor(cursor)
    editor.show_split_bar()
    editor.split_entry.setText("Capítulo 1.5: Interludio")
    editor.apply_split()
    editor.save()
    rows = [(window.tree.set(i, "title"), window.tree.set(i, "inc")) for i in window.tree.get_children()]
    window.close()
    assert reviewed and label.startswith("Capítulos revisados: 1 de 2."), (reviewed, label)
    assert loose == 4 and whole == 3 and len(exact) == 1 and "de él y" in exact[0], (loose, whole, exact)
    assert listed and grid[3:6] == ["Palabras", "12", "15"] and "42 %" in grid, grid  # 5 de 12 en diálogo
    assert ("Capítulo 1.5: Interludio", app.ON) in rows, rows


def test_text_editor_menus_do_not_pile_up():
    """Cada clic derecho y cada «Todos» abren su menú o su lista; el anterior, ya cerrado, se borra: antes
    quedaban todos vivos mientras el editor estuviera abierto (500 filas por «Todos»)."""
    import shiboken6
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication

    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Él dijo algo, y él calló.")], [0])
    pos = editor.sheet.cursorRect(editor.sheet.document().find("dijo")).center()
    editor.context_menu(pos)
    first = editor.context
    first.close()
    editor.context_menu(pos)
    second = editor.context
    second.close()
    editor.find_entry.setText("él")
    editor.show_all_matches()
    old = editor.matches_popup
    old.hide()
    editor.show_all_matches()
    new = editor.matches_popup
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete.value)
    alive = [shiboken6.isValid(w) for w in (first, second, old, new)]
    new.hide()
    editor.win.done(0)
    window.close()
    assert alive == [False, True, False, True], alive


def test_text_editor_ribbon_follows_the_cursor():
    """Como en Word: la cinta marca N y K donde el texto lo es, el estilo dice Título en un título, y sus
    botones cambian la hoja. Cerrar la ventana principal con cambios sin guardar en el editor pregunta."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    editor = app.TextEditor(window, "1", 0, len(window.book.blocks))  # todo el libro: ilustración incluida
    sheet = editor.sheet
    content = sheet.content()
    found = {"ilustración": "[Ilustración 0]" in content, "cursiva": "<i>que era tarde.</i>" in content}

    def go(needle):
        cursor = sheet.document().find(needle)
        sheet.setTextCursor(cursor)
        editor.update_tools()

    go("que era")
    found["K marcada"] = editor.italic_btn.isChecked() and not editor.bold_btn.isChecked()
    go("Capitulo 1")
    found["estilo Capítulo"] = editor.style.currentText() == "Capítulo"
    go("Ella penso")
    editor.bold_btn.click()
    found["N pone negrita"] = "<b>Ella penso</b>" in sheet.content()
    cursor = sheet.textCursor()
    cursor.clearSelection()
    sheet.setTextCursor(cursor)
    editor.style.activated.emit(1)
    found["estilo pone título"] = any(line.startswith("# ") and "penso" in line for line in sheet.content().split("\n\n"))
    original, asked, errors = (app.messagebox.askyesno, app.messagebox.showerror), [], []
    try:  # cerrar la ventana principal con cambios sin guardar en el editor: pregunta antes
        app.messagebox.showerror = lambda title, message, **kwargs: errors.append(message)
        app.messagebox.askyesno = lambda *args, **kwargs: asked.append(args) or False
        window.close()
        kept = bool(root.winfo_exists())
        app.messagebox.askyesno = lambda *args, **kwargs: asked.append(args) or True
        window.close()  # con el editor abierto: sus after y señales pendientes no deben dar errores
        root.update()
    finally:
        app.messagebox.askyesno, app.messagebox.showerror = original
    found["pregunta al cerrar"] = len(asked) == 2 and kept
    found["sin errores al cerrar"] = not errors
    assert all(found.values()), (found, errors)


def test_text_editor_find_box_skips_repeated_lines():
    """Una línea corta repetida en la página no se recuadra: no se sabe cuál es."""
    from lnc.ventana import app

    with pymupdf.open() as doc:
        page = doc.new_page()
        for y in (100, 200):
            page.insert_text((72, y), "Si.")
        page.insert_text((72, 300), "Una sola vez")
        boxes = [app.TextEditor.find_box(page, convert.Block("p", 1, t)) for t in ("Si.", "Una sola vez")]
    assert boxes[0] is None and boxes[1] is not None, boxes


def test_text_editor_find_box_covers_the_whole_paragraph():
    """Párrafo de tres líneas con la primera sangrada y la última corta (Date A Live 14, cap. 5): el recuadro llega
    hasta el final de la línea más larga, la de en medio. Antes solo unía las primeras y las últimas palabras."""
    from lnc.ventana import app

    with pymupdf.open() as doc:
        page = doc.new_page()
        rows = [(100, 100, "Tohka, cuya apariencia fue espectacularmente mejorada"),
                (72, 115, "por la magia de los fosforos, amplio sus brillantes ojos mientras miraba al interior"),
                (72, 130, "mientras inspeccionaban la galeria que capto su atencion.")]
        for x, y, text in rows:
            page.insert_text((x, y), text, fontsize=10)
        widest = max(page.search_for(rows[1][2])[0].x1, 0)
        box = app.TextEditor.find_box(page, convert.Block("p", 1, " ".join(t for *_, t in rows)))
    assert box is not None and box.x1 >= widest - 0.5 and box.x0 <= 72.5, (box, widest)


def test_text_editor_shows_source_page_and_illustration():
    """El panel sigue al cursor: la página del PDF del párrafo (recuadrado), también en un párrafo nuevo
    escrito debajo; sobre una ilustración, la ilustración. Es grande (al menos el 40 % del ancho), el zoom la
    agranda. Sección vacía y libro sin PDF: sin errores."""
    from lnc.ventana import app
    from lnc.editor import editor as sheet_module

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    editor = app.TextEditor(window, "1", 0, len(window.book.blocks))
    editor.win.showNormal()
    editor.win.resize(1300, 760)
    root.update()
    editor.split.setSizes([650, 650])
    root.update()
    sheet = editor.sheet

    def at(needle):
        if needle.startswith("["):  # una ilustración: el párrafo de su objeto
            block = sheet.document().firstBlock()
            while sheet_module.objects_of(block) != [needle[1:-1]]:
                block = block.next()
            cursor = sheet.textCursor()
            cursor.setPosition(block.position())
        else:
            cursor = sheet.document().find(needle)
        sheet.setTextCursor(cursor)
        editor.draw_source()
        return editor.shown

    seen = [at("Fin."), editor.box is not None, at("[Ilustración 0]")]
    seen.append(at("Ella penso"))
    wide = editor.canvas.width() / editor.win.width()
    narrow = editor.canvas.width()
    editor.zoom(50)
    bigger = editor.canvas.width() > narrow
    cursor = sheet.document().find("Fin.")
    cursor.movePosition(cursor.MoveOperation.EndOfBlock)
    sheet.setTextCursor(cursor)
    sheet.split_here()
    sheet.textCursor().insertText("Parrafo nuevo")
    seen.append(at("Parrafo nuevo"))
    editor.update_status()
    status = editor.status.text()
    empty = app.TextEditor(window, "6", 7, 7)  # título sin texto debajo: muestra la página del título
    empty.draw_source()
    seen.append(empty.shown)
    doc, window.pdf_doc = window.pdf_doc, None  # revisión de un PDF que ya no está
    editor.drawn = None
    at("Fin.")
    seen.append(editor.shown)
    window.pdf_doc = doc
    editor.win.done(0)
    empty.win.done(0)
    window.close()
    assert seen == [("page", 4), True, ("image", 0), ("page", 3), ("page", 4), ("page", 4), None], seen
    assert status.startswith("Página 4 del PDF · párrafo "), status
    assert wide >= 0.4 and bigger, (wide, bigger)


def test_text_editor_next_chapter_has_no_empty_paragraphs():
    """Nageki 1: al pasar a un capítulo largo aún no abierto (◀ ▶, lista de capítulos), casi todos sus párrafos
    quedaban sin maquetar (319 de 361): un hueco en la hoja, con el texto «debajo», hasta ensancharla o F11."""
    import random

    B, rnd = convert.Block, random.Random(5)
    words = "la casa del bosque tenía una puerta roja y nadie sabía quién vivía allí desde hacía años".split()
    long = [B("p", 2, " ".join(rnd.choice(words) for _ in range(rnd.randint(3, 120)))) for _ in range(400)]
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Corto."), B("heading", 2, "Capítulo 2"),
                                      *long], [0, 2])
    for _ in range(50):  # con el editor ya asentado (corrector, marcas): recién abierto no pasaba
        root.update()
    editor.step_section(1)
    root.update()
    empty, block = 0, editor.sheet.document().firstBlock()
    while block.isValid():
        empty += block.layout().lineCount() == 0
        block = block.next()
    count = editor.sheet.document().blockCount()
    editor.win.done(0)
    window.close()
    assert count == 401 and empty == 0, (count, empty)


def test_editor_file_explorer_image_actions():
    """Una ilustración del explorador de archivos se describe desde su visor (la descripción va a la revisión y se
    ve allí); la portada no es una ilustración del libro y no lleva esas acciones."""
    from lnc.ventana import app

    pic = jpeg(300, 400)
    B = convert.Block
    original = app.images._ask_line
    app.images._ask_line = lambda parent, title, label, text: "Una espada en la nieve"
    try:
        root, window, ed = editor_on([B("heading", 1, "Capítulo 1"), B("image", 1, image=pic), B("p", 1, "Uno.")], [0])
        ed.toggle_files()
        tree = ed.files
        items = {tree.topLevelItem(g).child(c).text(0): tree.topLevelItem(g).child(c)
                 for g in range(tree.topLevelItemCount()) for c in range(tree.topLevelItem(g).childCount())}
        picture = next(name for name in items if name.startswith("b0"))
        ed.files_go(items[picture])
        viewer = ed.file_view
        viewer.parts["describe"]()
        shown = viewer.parts["described"].text()
        viewer.close()
        ed.files_go(items["cover.jpg"])
        cover_parts = getattr(ed.file_view, "parts", None)
        ed.file_view.close()
        alts = dict(window.alts)
        ed.win.done(0)
        window.close()
    finally:
        app.images._ask_line = original
    assert ed.image_block(f"OEBPS/img/{picture}") == 1, picture
    assert shown == "Descripción: Una espada en la nieve", shown
    assert alts == {convert.image_key(pic): "Una espada en la nieve"} and cover_parts is None, (alts, cover_parts)


def test_editor_new_page_after_this_chapter():
    """Insertar → «Página nueva…» en el editor: guarda lo escrito, pone la página tras el capítulo abierto (o al
    final) y el mismo editor, sin cerrarse, pasa a ella; Ctrl+Z en la ventana la quita."""
    from lnc.ventana import app

    B = convert.Block
    root, window, ed = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("heading", 2, "Capítulo 2"),
                                  B("p", 2, "Dos.")], [0, 2])
    c = ed.sheet.textCursor()
    c.setPosition(ed.sheet.document().findBlockByNumber(1).position())
    c.insertText("Editado. ")
    ed.new_page()
    dialog = window.page_window
    dialog.parts["title"].setText("Nota del traductor")
    dialog.parts["body"].setPlainText("Gracias por leer.")
    choices = dialog.parts["choices"]
    dialog.parts["save"]()
    root.update()
    titles = [window.tree.set(i, "title") for i in window.tree.get_children() if window.book.blocks[int(i)].kind ==
              "heading"]
    edited = window.book.blocks[1].html
    opened = window.text_editor
    same = opened is ed and not ed.closed and ed.win.isVisible()
    page = opened.win.windowTitle() if opened else ""
    sheet_text = ed.sheet.content()
    chapters = [s[0] for s in ed.sections if s[1] >= 0]
    ed.step_section(1)  # el capítulo de después, con sus bloques ya movidos
    following = ed.sheet.content()
    opened.win.done(0)
    window.undo()
    undone = [window.tree.set(i, "title") for i in window.tree.get_children()
              if window.book.blocks[int(i)].kind == "heading"]
    window.close()
    assert choices[0] == "Tras este capítulo", choices
    assert titles == ["Capítulo 1", "Nota del traductor", "Capítulo 2"], titles
    assert edited == "Editado. Uno." and "Nota del traductor" in page, (edited, page)
    assert same, "el editor se cerró y se abrió otro"
    assert "Gracias por leer." in sheet_text, sheet_text
    assert chapters == ["Capítulo 1", "Nota del traductor", "Capítulo 2"], chapters
    assert "Dos." in following and "Gracias" not in following, following
    assert undone == ["Capítulo 1", "Capítulo 2"], undone


def test_editor_page_buttons_below_the_page():
    """Los botones de hojear el PDF del editor van debajo de la página, no encima tapándola."""
    from lnc.qt import qtk

    root, window = visible_window()
    window.pdf = TMP / "Hojear - Volumen 1.pdf"
    make_novel().replace(window.pdf)
    window.show_book(convert.analyze(window.pdf))
    window.tree.selection_set(first_title(window))
    editor = window.edit_text()
    editor.win.resize(1250, 700)
    qtk.pump()
    page, label = editor.scroll.geometry(), editor.page_label.geometry()
    editor.win.done(0)
    window.close()
    assert label.top() > page.bottom(), (page, label)


def test_editor_marks_cursor_paragraph():
    """La hoja marca con un fondo tenue el párrafo del cursor, como el recuadro del original: se sabía dónde se
    estaba en el PDF pero no en la hoja. Sigue al cursor."""
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 1, "Dos."),
                                      B("p", 1, "Tres.")], [0])
    editor.win.show()
    sheet = editor.sheet
    doc = sheet.document()

    def tint(n):
        box = doc.documentLayout().blockBoundingRect(doc.findBlockByNumber(n))
        y = int(box.center().y()) - sheet.verticalScrollBar().value()
        return sheet.viewport().grab().toImage().pixelColor(int(doc.documentMargin()) - 5, y).name()

    sheet.setTextCursor(QTextCursor(doc.findBlockByNumber(1)))
    root.update()
    first = tint(1), tint(2)
    sheet.setTextCursor(QTextCursor(doc.findBlockByNumber(2)))
    root.update()
    second = tint(1), tint(2)
    editor.win.done(0)
    window.close()
    assert first[0] == second[1] and first[1] == second[0] and first[0] != first[1], (first, second)


def test_editor_original_panel_follows_dark_var():
    """V2: el panel «Original» del editor sigue App.dark_var; con dark_var activo el margen es oscuro (luminancia < 0,3)
    y con dark_var apagado queda claro aunque el tema de la ventana sea oscuro."""
    from lnc.ventana import app

    def margin_luminance(image):
        c = image.pixelColor(image.width() // 2, 8)
        return (0.2126 * c.red() + 0.7152 * c.green() + 0.0722 * c.blue()) / 255.0

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    window.theme_var.set("Oscuro")
    window.apply_theme()
    k = int(first_title(window))
    try:
        window.dark_var.set(False)
        ed = app.TextEditor(window, str(k), *window.section_bounds(k))
        try:
            root.update()
            lum_off = margin_luminance(ed.canvas.image)
            window.dark_var.set(True)
            root.update()
            lum_live = margin_luminance(ed.canvas.image)
        finally:
            ed.win.done(0)
        # También al abrir el editor con dark_var ya activo desde la ventana principal
        ed2 = app.TextEditor(window, str(k), *window.section_bounds(k))
        try:
            root.update()
            lum_on = margin_luminance(ed2.canvas.image)
        finally:
            ed2.win.done(0)
    finally:
        window.close()
    assert lum_off > 0.7, lum_off
    assert lum_live < 0.3 and lum_on < 0.3, (lum_live, lum_on)


def test_window_editor_bad_replacement_group_is_told_not_raised():
    """Con Regex, «\\2» o «\\g<x>» sin ese grupo: al reemplazar, m.expand reventaba en «Algo falló». Ahora la barra lo
    dice en rojo y Reemplazar no hace nada. Y Buscar halla «Las leyendas» en un capítulo sin abrir aunque lleve
    «<i>» en medio (miraba su texto con etiquetas y lo saltaba)."""
    from lnc.ventana import app
    src = sigil_epub(TMP / "Sigil - Volumen 14 reemplazo.epub")
    root, window = visible_window()
    try:
        window.pdf = src
        window.show_book(convert.analyze(src))
        ed = app.TextEditor(window, str(window.book.candidates[1]), *window.section_bounds(window.book.candidates[1]))
        ed.regex_box.setChecked(True)
        ed.find_entry.setText(r"(\w+)")
        said = []
        for bad in (r"\2", r"\g<x>"):
            ed.replace_entry.setText(bad)
            said.append(ed.regex_error())
            ed.replace_everywhere()
            ed.replace_one()
        ed.regex_box.setChecked(False)
        ed.replace_entry.setText("")
        before = ed.current
        ed.find_entry.setText("Las leyendas")
        found = ed.find(1)
        moved, picked = ed.current != before, ed.sheet.textCursor().selectedText()
        ed.win.done(0)
    finally:
        window.close()
    assert all(s.startswith("Reemplazo no válido") for s in said), said
    assert found and moved and picked == "Las leyendas", (found, moved, picked)


def test_editor_keeps_cursor_justify_and_panel_keys():
    """Volver a un capítulo (también tras «Reemplazar todo», que abre los demás) deja el cursor donde estaba, no en el
    párrafo 1. Un párrafo justificado no marca también «Izquierda». Una tecla que la hoja no usa (Mayús+F10) no se
    la traga el panel de la derecha."""
    from lnc.ventana import app
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent, QTextCursor

    root, window = visible_window()
    try:
        window.pdf = make_novel()
        window.show_book(convert.analyze(window.pdf))
        chapters = [i for i in window.tree.get_children() if window.tree.set(i, "inc") == app.ON]
        window.tree.selection_set(chapters[1])
        ed = window.edit_text()
        sheet = ed.sheet
        sheet.moveCursor(QTextCursor.MoveOperation.End)
        at = sheet.textCursor().position()
        ed.open_section(*window.section_bounds(int(chapters[0])))
        ed.open_section(*window.section_bounds(int(chapters[1])))
        back = sheet.textCursor().position()
        ed.find_entry.setText("Capitulo")
        ed.replace_entry.setText("Capitulo")  # igual: abre los capítulos con coincidencias y vuelve
        sheet.moveCursor(QTextCursor.MoveOperation.End)
        ed.replace_everywhere()
        after_replace = sheet.textCursor().position()
        sheet.goto_source(int(chapters[1]) + 1)
        sheet.toggle_justify()
        ed.update_tools()
        justified = ed.justify_btn.isChecked() and not ed.left_btn.isChecked()
        ed.side.setFocus()
        root.update()
        focus = app.QApplication.focusWidget()
        key = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_F10, Qt.KeyboardModifier.ShiftModifier)
        passed = (focus is ed.side or ed.side.isAncestorOf(focus)) and ed.side_key(key) is False
        ed.win.done(0)
    finally:
        window.close()
    assert back == at and after_replace == at, (at, back, after_replace)
    assert justified
    assert passed


def test_editor_saves_pre_trailing_spaces_as_the_only_change():
    from PySide6.QtGui import QTextCursor
    from lnc.util import sidefiles

    blocks = [convert.Block("heading", 1, "Capítulo"),
              convert.Block("p", 1, "Línea", tag="pre", opening="<pre>")]
    _, window, ed = editor_on(blocks, [0])
    try:
        cursor = QTextCursor(ed.sheet.document().lastBlock())
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        cursor.insertText("  ")
        assert ed.dirty()
        ed.write_draft()
        assert "<pre>Línea  " in sidefiles.draft_path(window.pdf).read_text(encoding="utf-8")
        ed.save()
        assert window.book.blocks[1].html == "Línea  "
    finally:
        window.close()


def test_replace_everywhere_preview_skips_unchecked_matches():
    """«Reemplazar todo» y las búsquedas guardadas enseñan antes cada aparición del libro con su capítulo, todas
    marcadas: lo desmarcado se queda como estaba, Cancelar no cambia nada y cada capítulo sigue en un Ctrl+Z."""
    from PySide6.QtCore import Qt, QTimer
    from lnc.editor.texteditor import search
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "El gato y el gato."),
                                      B("heading", 2, "Capítulo 2"), B("p", 2, "Otro gato aquí.")], [0, 2])
    seen = []

    def drive(uncheck=(), cancel=False):
        def go():
            win = editor.matches_window
            items = [win.parts["list"].item(r) for r in range(win.parts["list"].count())]
            seen.append([i.text() for i in items])
            for r in uncheck:
                items[r].setCheckState(Qt.CheckState.Unchecked)
            seen.append(win.parts["ok"].text())
            win.reject() if cancel else win.parts["ok"].click()
        QTimer.singleShot(0, go)
    search.PREVIEW = True
    try:
        editor.find_entry.setText("gato")
        editor.replace_entry.setText("perro")
        drive(cancel=True)
        editor.replace_everywhere()
        cancelled = editor.find_info.text(), editor.sheet.content()
        drive(uncheck=[1])
        editor.replace_everywhere()
        first = editor.sheet.content()
        editor.open_section(*window.section_bounds(2))
        second = editor.sheet.content()
        drive(uncheck=[0])
        counts = editor.apply_saved_searches([{"name": "Perro", "find": "perro", "replace": "can", "whole": True,
                                               "case": False, "regex": False}])
        editor.open_section(*window.section_bounds(0))
        after_saved = editor.sheet.content()
    finally:
        search.PREVIEW = False
        editor.win.done(0)
        window.close()
    assert cancelled[1] == "# Capítulo 1\n\nEl gato y el gato.", cancelled
    assert len(seen[0]) == 3 and seen[0][0].startswith("Capítulo 1 · El [gato → perro] y el gato."), seen[0]
    assert seen[3] == "Reemplazar (2)", seen
    assert first == "# Capítulo 1\n\nEl perro y el gato.", first
    assert second == "# Capítulo 2\n\nOtro perro aquí.", second
    assert counts == [1] and after_saved == "# Capítulo 1\n\nEl perro y el gato.", (counts, after_saved)


def test_nav_notes_tab_lists_book_notes_and_broken_links():
    """F9 → «Notas»: todas las notas al pie del libro por capítulo (también lo escrito en una hoja abierta) y arriba
    los enlaces internos rotos; un clic elige la nota en su capítulo o va al aviso del enlace."""
    B = convert.Block
    root, window, editor = editor_on([
        B("heading", 1, "Capítulo 1"), B("p", 1, 'Uno<span class="nota">Del traductor.</span> y más.'),
        B("p", 1, 'Ver <a href="lnc:cap:Capítulo%209">el 9</a>.'),
        B("heading", 2, "Capítulo 2"), B("p", 2, 'Dos<span class="nota">Un <i>juego</i> de palabras.</span>.')],
        [0, 3])
    try:
        editor.toggle_nav()
        editor.nav_tabs.setCurrentIndex(2)
        shown = editor.notes_tree.isVisible() and editor.nav.isHidden()
        tree = editor.notes_tree
        tops = [tree.topLevelItem(i) for i in range(tree.topLevelItemCount())]
        listing = [(t.text(0), [t.child(j).text(0) for j in range(t.childCount())]) for t in tops]
        tree.itemClicked.emit(tops[2].child(0), 0)
        picked = editor.current == window.section_bounds(3), editor.sheet.textCursor().selectedText()
        # lo escrito en la hoja abierta cuenta al volver a la pestaña
        editor.sheet.textCursor().insertText("[Nota: Cambiada.]")
        editor.nav_tabs.setCurrentIndex(0)
        editor.nav_tabs.setCurrentIndex(2)
        again = [tree.topLevelItem(i).child(0).text(0) for i in range(tree.topLevelItemCount())]
        tree.itemClicked.emit(tree.topLevelItem(0).child(0), 0)
        link = editor.current == window.section_bounds(0) and editor.issue_frame.isVisible()
        window.reports.clear()  # sin el informe hecho: solo la comprobación de enlaces, con su trozo elegible
        direct = [(i.text, i.span is not None) for i in window.broken_links()]
    finally:
        editor.win.done(0)
        window.close()
    assert shown
    assert listing == [("Enlaces rotos (1)", ["lnc:cap:Capítulo 9"]), ("Capítulo 1 (1)", ["Del traductor."]),
                       ("Capítulo 2 (1)", ["Un juego de palabras."])], listing
    assert picked == (True, "[Nota: Un juego de palabras.]"), picked
    assert again[-1] == "Cambiada.", again
    assert link, "clic en el enlace roto"
    assert direct == [("lnc:cap:Capítulo 9", True)], direct


def test_replace_preview_regex_and_chained_saved_searches_keep_unchecked():
    """Codex: lo desmarcado en la vista previa cambiaba igual. Una expresión que deja de casar tras un cambio
    («(?<!X)foo» en «foofoo») movía las casillas; dos guardadas encadenadas (gato → perro, perro → lobo) se
    previsualizaban sobre el texto de antes. Ahora se hallan todas antes de cambiar, la segunda se mira con la
    primera hecha y un párrafo que cambió por algo desmarcado no se toca."""
    from PySide6.QtCore import Qt, QTimer
    from lnc.editor.texteditor import search
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "foofoo foo"),
                                      B("p", 1, "gato y perro")], [0])
    seen = []

    def drive(uncheck):
        def go():
            items = [editor.matches_window.parts["list"].item(r)
                     for r in range(editor.matches_window.parts["list"].count())]
            seen.append([i.text() for i in items])
            for r in uncheck:
                items[r].setCheckState(Qt.CheckState.Unchecked)
            editor.matches_window.parts["ok"].click()
        QTimer.singleShot(0, go)
    rules = [{"name": "Uno", "find": "gato", "replace": "perro", "whole": True, "case": False, "regex": False},
             {"name": "Dos", "find": "perro", "replace": "lobo", "whole": True, "case": False, "regex": False}]
    search.PREVIEW = True
    try:
        editor.find_entry.setText("(?<!X)foo")
        editor.replace_entry.setText("X")
        editor.regex_box.setChecked(True)
        drive([2])
        editor.replace_everywhere()
        regex = editor.sheet.content().split("\n\n")[1]
        editor.regex_box.setChecked(False)
        drive([2])  # Dos sobre «perro y perro»: se deja el perro de antes
        editor.apply_saved_searches(rules)
        chained = editor.sheet.content().split("\n\n")[2]
        editor.sheet.undo()
        told = []
        editor.tell = told.append
        drive([0])  # Uno desmarcado: el párrafo ya no es el de la vista previa de Dos y no se toca
        editor.apply_saved_searches(rules)
        upstream = editor.sheet.content().split("\n\n")[2]
    finally:
        search.PREVIEW = False
        editor.win.done(0)
        window.close()
    assert regex == "XX foo", regex
    assert len(seen[1]) == 3 and "Dos" in seen[1][2], seen[1]
    assert chained == "lobo y perro", chained
    assert upstream == "gato y perro" and "sin cambiar" in told[-1], (upstream, told)


def test_nav_notes_tab_goes_to_the_right_one_of_two_equal_notes():
    """Codex: con dos «[Nota: Igual.]» en un capítulo, la segunda fila de «Notas» elegía la primera."""
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, 'Uno<span class="nota">Igual.</span>.'),
                                      B("p", 1, 'Dos<span class="nota">Igual.</span>.')], [0])
    try:
        editor.toggle_nav()
        editor.nav_tabs.setCurrentIndex(2)
        top = editor.notes_tree.topLevelItem(0)
        editor.notes_tree.itemClicked.emit(top.child(1), 0)
        block = editor.sheet.textCursor().block().text()
    finally:
        editor.win.done(0)
        window.close()
    assert block == "Dos[Nota: Igual.].", block
