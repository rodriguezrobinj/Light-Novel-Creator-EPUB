import re
import sys
import zipfile
from lnc.motor import convert

from tests.helpers import (
    JPEG,
    code_block,
    editor_on,
    epub_file,
    faithful_chapters,
    make_novel,
    sigil_epub,
    visible_window,
    visual_sheet,
    wait_for,
)

TMP = None


def test_editor_code_validates_sheet_values_before_replacing_text():
    from lnc.editor import editor

    original = "primero\n\noriginal\n\núltimo"
    sheet = visual_sheet(list(enumerate(original.split("\n\n"))))
    for invalid, message in [
        ('<p style="text-indent: 1..2em">editado', "Valor CSS numérico no válido"),
        ('<p><span style="font-size: 1..2em">editado</span>', "Valor CSS numérico no válido"),
        ('<p><img class="icono" src="data:image/png;base64,A" alt=""/>', "El icono en línea"),
    ]:
        code = ["<p>primero</p>", invalid + "</p>", "<p>último</p>"]
        errors = editor.validate_html(code)
        assert len(errors) == 1 and errors[0][0] == 2 and message in errors[0][1], errors
        for apply in (lambda: editor.from_code("\n".join(code)),
                      lambda: sheet.set_text(f"primero\n\n{invalid}\n\núltimo")):
            try:
                apply()
            except ValueError as error:
                assert message in str(error), error
            else:
                assert False, invalid
        assert sheet.content() == original and not sheet.document().isUndoAvailable()
    assert sheet.set_text("primero\n\neditado\n\núltimo")
    sheet.undo()
    assert sheet.content() == original


def test_editor_code_preserves_attribute_entities_and_literal_tags():
    from lnc.editor import editor

    code = ('<p><span title="La &quot;A&quot; &lt; B">literal &#60;b&gt;</span> '
            '<a href="https://ejemplo.test/?a=1&amp;b=2">enlace</a></p>')
    line = editor.from_code(code)
    sheet = visual_sheet([(0, "original")])
    assert sheet.set_text(line)
    assert sheet.toPlainText() == "literal <b> enlace"
    assert editor.to_code(sheet.content()) == code.replace("&#60;", "&lt;")
    assert sheet.content() == line


def test_editor_code_keeps_originals_with_identical_html():
    from lnc.editor import editor

    lines = ["<center>Igual", '<p class="center">Igual', "Otro"]
    sheet = visual_sheet(list(enumerate(lines)))
    code = editor.to_code(sheet.content()).replace("Otro", "Cambio")
    assert code.splitlines()[0] == code.splitlines()[1]
    assert sheet.set_text(editor.from_code(code, lines))
    assert sheet.content().split("\n\n") == [*lines[:2], "Cambio"]
    changed_first = code.replace("Igual", "Distinto", 1)
    assert editor.from_code(changed_first, lines).split("\n\n")[1] == lines[1]


def test_editor_code_view_paints_each_line_once():
    """Hoja → «Código HTML» congelaba la ventana 8 s con un capítulo de 900 párrafos: cargar el código lo coloreaba,
    darle aire entre párrafos lo volvía a colorear y «Mostrar cambios» otra vez, y cada línea subía hasta la primera
    buscando su línea de antes. Ahora cada línea se colorea una vez al abrirlo."""
    from lnc.ventana import app
    from lnc.editor import editor
    root, window = visible_window()
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [
        convert.Block("p", 1, f"Párrafo {n} con <i>cursiva</i> y <b>negrita</b>.") for n in range(300)]
    window.pdf = make_novel()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    ed = app.TextEditor(window, "0", *window.section_bounds(0))
    painted, original = [0], editor.code_widgets.CodeLook.highlightBlock

    def count(self, text):
        painted[0] += 1
        return original(self, text)
    editor.code_widgets.CodeLook.highlightBlock = count
    try:
        ed.show_view(1)
        root.update()
        lines = ed.code.blockCount()
    finally:
        editor.code_widgets.CodeLook.highlightBlock = original
        ed.win.done(0)
        window.close()
    assert lines >= 301 and painted[0] <= lines + 5, (painted[0], lines)


def test_editor_undo_buttons_work_in_code_view():
    """«Código HTML» apagaba la pestaña Inicio entera: Deshacer y Rehacer se quedaban grises aunque el código tenía
    qué deshacer. Ahora siguen al código y lo deshacen; de vuelta en la hoja, siguen a la hoja."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    root, window = visible_window()
    window.pdf = make_novel()
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, f"Párrafo {n}.") for n in range(5)]
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    ed = app.TextEditor(window, "0", *window.section_bounds(0))
    try:
        ed.show_view(1)
        root.update()
        cursor = ed.code.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.movePosition(QTextCursor.MoveOperation.Left, n=4)  # antes de «</p>»
        ed.code.setTextCursor(cursor)
        ed.code.insertPlainText(" más")
        root.update()
        typed = ed.undo_btn.isEnabled(), ed.redo_btn.isEnabled(), ed.bold_btn.isEnabled()
        ed.do("undo")
        root.update()
        undone = ed.undo_btn.isEnabled(), ed.redo_btn.isEnabled(), "más" in ed.code.toPlainText()
        ed.show_view(0)
        root.update()
        sheet = (ed.undo_btn.isEnabled(), ed.redo_btn.isEnabled(), ed.bold_btn.isEnabled()) == (
            ed.sheet.document().isUndoAvailable(), ed.sheet.document().isRedoAvailable(), True)
    finally:
        ed.win.done(0)
        window.close()
    assert typed == (True, False, False), typed  # la negrita no vale en el código
    assert undone == (False, True, False), undone
    assert sheet


def code_editor_on(chapters=2):
    """Editor en «Código HTML» del capítulo 1 de un libro de chapters capítulos (Uno 0.…, Dos 0.…)."""
    from lnc.ventana import app
    names = ["Uno", "Dos", "Tres"][:chapters]
    blocks, heads = [], []
    for n, name in enumerate(names):
        heads.append(len(blocks))
        blocks += [convert.Block("heading", n + 1, f"Capítulo {n + 1}")] + [
            convert.Block("p", n + 1, f"{name} {k}.") for k in range(3)]
    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.Book("Libro", "", b"", blocks, heads))
    ed = app.TextEditor(window, "0", *window.section_bounds(0))
    ed.show_view(1)
    root.update()
    return root, window, ed


def type_in_code(ed, text):
    """Escribe text en el código antes del último «</p>», con el foco en él (como el usuario)."""
    from PySide6.QtGui import QTextDocument
    doc = ed.code.document()
    cursor = doc.find("</p>", doc.characterCount(), QTextDocument.FindFlag.FindBackward)
    cursor.setPosition(cursor.selectionStart())
    ed.code.setTextCursor(cursor)
    ed.code.setFocus()
    ed.code.insertPlainText(text)


def test_window_editor_code_view_stays_with_its_chapter():
    """Con «Código HTML» abierto, cambiar de capítulo dejaba el código del de antes: la tecla siguiente lo volcaba
    sobre el capítulo nuevo. Ahora lo escrito pasa a su capítulo y se vuelve a la hoja del otro."""
    root, window, ed = code_editor_on()
    try:
        type_in_code(ed, " X")
        ed.open_section(*window.section_bounds(4))
        root.update()
        code_open = ed.code.isVisible()
        second = ed.sheet.dumped()
        ed.save()
        text = [b.html for b in window.book.blocks]
    finally:
        window.close()
    assert not code_open
    assert "Uno" not in second and "Dos 2." in second, second
    assert "Uno 2. X" in text and "Dos 2." in text, text


def test_window_editor_accept_takes_what_the_code_view_has():
    """Aceptar en «Código HTML» guardaba solo la cabecera: lo escrito hacía menos de 30 ms se perdía, una etiqueta
    sin cerrar se descartaba sin aviso (y cerrar no preguntaba) y lo deshecho con el botón de la cinta seguía en la
    hoja. Ahora Aceptar vuelca el código como al volver a la hoja, y uno roto se avisa sin cerrar."""
    from lnc.ventana import app
    warned = []
    original = app.messagebox.showwarning
    app.messagebox.showwarning = lambda title, message, **kw: warned.append(message)
    try:
        root, window, ed = code_editor_on()
        try:
            type_in_code(ed, " PRONTO")
            ed.save()  # sin dejar correr el temporizador del código
            quick = [b.html for b in window.book.blocks]
        finally:
            window.close()
        root, window, ed = code_editor_on()
        try:
            type_in_code(ed, " ROTO <i>sin cerrar")
            root.update()
            broken_dirty = ed.dirty()
            ed.save()
            root.update()
            broken = (ed.closed, list(warned), [b.html for b in window.book.blocks])
        finally:
            ed.closed or ed.win.done(0)
            window.close()
        root, window, ed = code_editor_on()
        try:
            type_in_code(ed, " MAS")
            wait_for(lambda: "MAS" in ed.sheet.dumped(), 2)
            ed.undo_btn.setFocus()
            ed.do("undo")
            ed.save()
            undone = [b.html for b in window.book.blocks]
        finally:
            window.close()
    finally:
        app.messagebox.showwarning = original
    assert "Uno 2. PRONTO" in quick, quick
    assert broken_dirty
    assert not broken[0] and broken[1] and not any("ROTO" in h for h in broken[2]), broken
    assert not any("MAS" in h for h in undone), undone


def test_window_editor_ribbon_style_beats_the_book_tag():
    """Un párrafo con su etiqueta del libro (EPUB, o PDF tras quitarle la sangría): Título, lista o recuadro de la
    cinta se veían en la hoja, pero al volcar ganaba <p class="x"> y se perdían al aceptar."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, f"Uno {n}.") for n in range(4)]
    for b in blocks[1:]:
        b.opening = '<p class="x">'
    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    ed = app.TextEditor(window, "0", *window.section_bounds(0))
    try:
        sheet, found = ed.sheet, {}
        for n, (name, action) in enumerate((("título", lambda: sheet.set_heading("Subtítulo")),
                                            ("lista", lambda: sheet.set_list("disc")),
                                            ("recuadro", lambda: sheet.set_frame(""))), 2):
            sheet.setTextCursor(QTextCursor(sheet.document().findBlockByNumber(n)))
            action()
            found[name] = sheet.dumped().split("\n\n")[n]
        sheet.undo()
        undone = sheet.dumped().split("\n\n")[4]
    finally:
        ed.win.done(0)
        window.close()
    assert found["título"] == '<h2 class="x">Uno 1.', found  # con su clase
    assert found["lista"].startswith("<lista disc>"), found
    assert found["recuadro"].startswith(convert.FRAME), found
    assert undone == '<p class="x">Uno 3.', undone  # un solo deshacer


def test_window_editor_saves_a_title_that_only_changes_its_type():
    """Pasar un título de Capítulo a Subtítulo con la cinta, sin tocar nada más, no contaba como cambio: Aceptar
    no hacía nada, Cancelar no preguntaba y la fila seguía como Capítulo."""
    from lnc.ventana import app
    from lnc.editor import texteditor
    from PySide6.QtGui import QTextCursor
    blocks = [convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, "Uno."),
              convert.Block("heading", 1, "Parte dos"), convert.Block("p", 1, "Dos.")]
    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0, 2]))
    ed = app.TextEditor(window, "2", *window.section_bounds(2))
    try:
        ed.sheet.setTextCursor(QTextCursor(ed.sheet.document().firstBlock()))
        ed.style.activated.emit(texteditor.STYLES.index("Subtítulo"))
        dirty = ed.dirty()
        ed.save()
        kind = window.tree.set("2", "inc")
    finally:
        window.close()
    assert dirty and kind == app.OFF, (dirty, kind)


def test_window_editor_selection_up_to_a_picture_keeps_them_apart():
    """Hoja de Qt: elegir desde un párrafo hasta justo antes de una ilustración (o desde justo tras ella) y escribir,
    borrar o cortar se llevaba el salto de párrafo: el texto quedaba en el párrafo de la imagen, centrado con ella."""
    from lnc.ventana import app
    from lnc.editor import editor
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    blocks = [convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, "Antes de la imagen."),
              convert.Block("image", 1, image=JPEG, keep=True), convert.Block("p", 1, "Después de la imagen.")]
    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    mixed = {}
    try:
        for name, before, keys in (("escribir", True, "Z"), ("retroceso", True, Qt.Key.Key_Backspace),
                                   ("cortar", True, "cut"), ("escribir tras ella", False, "Z")):
            ed = app.TextEditor(window, "0", *window.section_bounds(0))
            sheet, doc = ed.sheet, ed.sheet.document()
            text, picture = doc.findBlockByNumber(1 if before else 3), doc.findBlockByNumber(2)
            cursor = QTextCursor(doc)
            if before:  # de «Antes |de la imagen.» hasta el principio de la imagen
                cursor.setPosition(text.position() + 6)
                cursor.setPosition(picture.position(), QTextCursor.MoveMode.KeepAnchor)
            else:  # del final de la imagen hasta «Después |de…»
                cursor.setPosition(picture.position() + picture.length() - 1)
                cursor.setPosition(text.position() + 8, QTextCursor.MoveMode.KeepAnchor)
            sheet.setTextCursor(cursor)
            sheet.setFocus()
            if keys == "cut":
                sheet.cut()
            elif isinstance(keys, str):
                QTest.keyClicks(sheet, keys)
            else:
                QTest.keyClick(sheet, keys)
            block, found = doc.firstBlock(), []
            while block.isValid():
                if editor.objects_of(block) and block.text().replace("￼", "").strip():
                    found.append(block.text())
                block = block.next()
            mixed[name] = (found, len(editor.dump(doc).split("\n\n")))
            ed.win.done(0)
    finally:
        window.close()
    assert all(not found and count == 4 for found, count in mixed.values()), mixed


def test_window_editor_reopens_a_retyped_subtitle_as_subtitle():
    """Quitar un subtítulo y volver a escribirlo, aceptar y reabrir el editor: el historial volvía a poner el título
    sin su tipo (Sheet.set_text pisaba los levels de la carga) y al aceptar otra cosa pasaba a Capítulo."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    blocks = [convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, "Uno."),
              convert.Block("heading", 1, "Parte dos"), convert.Block("p", 1, "Dos.")]
    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0, 2]))
    window.tree.set("2", "inc", app.OFF)
    try:
        ed = app.TextEditor(window, "2", *window.section_bounds(2))
        sheet = ed.sheet
        cursor = QTextCursor(sheet.document())
        cursor.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()  # sin el título
        cursor.insertText("Parte dos")
        cursor.insertBlock()
        sheet.setTextCursor(QTextCursor(sheet.document().firstBlock()))
        sheet.set_heading("Subtítulo")  # vuelto a escribir, igual que estaba
        ed.save()
        root.update()
        again = app.TextEditor(window, "2", *window.section_bounds(2))
        level, dirty = again.sheet.heading_level(), again.dirty()
        again.win.done(0)
    finally:
        window.close()
    assert (level, dirty) == ("Subtítulo", False), (level, dirty)


def test_editor_fast_page_turns_skip_one_chapter_at_a_time():
    """Pestaña EPUB del editor: ‹ › al final de un capítulo pasan al siguiente, pero la barra sigue siendo la del
    capítulo de antes (al final) hasta que Chromium carga el nuevo: pulsando rápido, cada clic saltaba otro capítulo.
    Hasta que la vista del nuevo carga, los clics de más no hacen nada."""
    from lnc.ventana import app
    from PySide6.QtWidgets import QScrollBar
    root, window = visible_window()
    window.pdf = make_novel()
    blocks = [convert.Block("heading", 1, f"Capítulo {n}") if k == 0 else convert.Block("p", 1, f"Texto {n}.")
              for n in range(1, 5) for k in range(2)]
    window.show_book(convert.Book("Libro", "", b"", blocks, [0, 2, 4, 6]))
    ed = app.TextEditor(window, "0", *window.section_bounds(0))

    class View:  # la pestaña EPUB, sin Chromium: su barra y cuántas páginas cargó
        bar, loads, steps = QScrollBar(), 0, []

        def step(self, delta):
            self.steps.append(delta)
    view = View()
    view.bar.setRange(0, 100)
    view.bar.setValue(100)  # al final del capítulo 1
    ed.side_web, ed.web_shown = view, lambda: True
    try:
        for _ in range(3):  # clics rápidos: el capítulo 2 aún no ha cargado
            ed.step_page(1)
        fast = ed.current
        view.loads += 1  # cargó el capítulo 2, desde arriba
        view.bar.setValue(0)
        ed.step_page(1)
        moved = view.steps
    finally:
        ed.win.done(0)
        window.close()
    assert fast == (2, 4), fast
    assert moved == [1], moved


def test_window_editor_tags_typed_as_text_stay_text():
    """«<b>hola</b>», «<i>», «<center>» o un «# » al principio, escritos como texto, siguen siendo texto (el «# » no
    hace un capítulo nuevo): en el libro, al reabrir, en
    «Código HTML» y en un párrafo del libro que ya los traía como texto. Antes la línea del editor los tomaba por
    etiquetas: salía negrita o se perdían. «<Habilidad>» y «&lt;» de texto, igual que antes."""
    from lnc.ventana import app
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno &lt;b&gt;x&lt;/b&gt; y &amp;lt; z."),
                                      B("p", 1, "Dos."), B("p", 1, "Tres.")], [0])
    doc = editor.sheet.document()
    shown = doc.findBlockByNumber(1).text()
    QTextCursor(doc.findBlockByNumber(3)).insertText("# ")
    c = QTextCursor(doc.findBlockByNumber(2))
    c.movePosition(QTextCursor.MoveOperation.StartOfBlock)
    c.insertText("<center><b>hola</b> <i> <Habilidad> a<b ")
    root.update()
    dumped = ed.dump(doc)
    back = ed.from_code(ed.to_code(dumped))
    editor.save()
    root.update()
    saved = [b.html for b in window.book.blocks[1:]]
    aligns = [b.align for b in window.book.blocks[1:]]
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    again = [editor.sheet.document().findBlockByNumber(n).text() for n in (1, 2, 3)]
    kinds = [b.kind for b in window.book.blocks]
    editor.win.done(0)
    window.close()
    assert shown == "Uno <b>x</b> y &lt; z.", shown
    assert back == dumped, (back, dumped)
    assert saved == ["Uno &lt;b&gt;x&lt;/b&gt; y &amp;lt; z.",
                     "&lt;center&gt;&lt;b&gt;hola&lt;/b&gt; &lt;i&gt; &lt;Habilidad&gt; a&lt;b Dos.", "# Tres."], saved
    assert aligns == ["", "", ""] and kinds == ["heading", "p", "p", "p"], (aligns, kinds)
    assert again == ["Uno <b>x</b> y &lt; z.", "<center><b>hola</b> <i> <Habilidad> a<b Dos.", "# Tres."], again


def test_window_code_view_with_changes_shown_no_error():
    """Abrir «Código HTML» con «Mostrar cambios» encendido no da error (registro.log: «'NoneType' object has no
    attribute 'findBlock'»): mientras se carga el código, sus colores no tienen documento."""
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos.")], [0])
    errors = []
    hook, sys.excepthook = sys.excepthook, lambda kind, error, tb: errors.append(repr(error))
    try:
        editor.show_changes_action.setChecked(True)
        root.update()
        editor.toggle_code()
        root.update()
    finally:
        sys.excepthook = hook
    editor.win.done(0)
    window.close()
    assert not errors, errors


def test_window_editor_code_undo_survives_a_sheet_change():
    """Con «Código HTML» a la vista y su cabecera rota a medio escribir, un cambio de la hoja por otro lado (una
    imagen, la hoja web) rehacía el código con setPlainText: se perdía su deshacer, y ni deshaciendo todo se podía
    volver a la hoja («Arréglalo para volver a la hoja»). Ahora es un paso más: Ctrl+Z arregla la cabecera."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    src = sigil_epub(TMP / "Sigil - Volumen 14 cabecera rota.epub")
    root, window = visible_window()
    warned = []
    original = app.messagebox.showwarning, app.messagebox.showerror
    app.messagebox.showwarning = app.messagebox.showerror = lambda title, message, **kw: warned.append(message)
    try:
        window.pdf = src
        window.show_book(convert.analyze(src))
        k = window.book.candidates[2]
        window.tree.selection_set(str(k))
        ed = app.TextEditor(window, str(k), *window.section_bounds(k))
        ed.toggle_code()
        cursor = QTextCursor(ed.code.document().findBlockByNumber(1))
        cursor.insertText("<roto ")  # la cabecera, a medio escribir
        root.update()
        cursor = QTextCursor(ed.sheet.document().lastBlock())  # la hoja cambia por otro lado
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        cursor.insertText(" añadido")
        wait_for(lambda: "añadido" in ed.code.code(), 3)
        refreshed = "añadido" in ed.code.code()
        n = 0
        while ed.code.document().isUndoAvailable() and n < 50:
            ed.code.undo()
            n += 1
        root.update()
        header_fixed = "<roto" not in ed.code.code()
        ed.toggle_code()
        left = not ed.code.isVisible()
        ed.win.done(0)
    finally:
        app.messagebox.showwarning, app.messagebox.showerror = original
        window.close()
    # Falló una vez con la suite en paralelo y no se reprodujo (30 de 30 bajo carga): todo en el mensaje, para saber cuál
    assert refreshed and header_fixed and left, (refreshed, header_fixed, left, n, warned)


def test_window_editor_keeps_angle_bracket_text():
    """«<Habilidad adquirida>» (ventanas de estado) es texto: se guardaba bien, pero al reabrir el editor la hoja lo
    tomaba por una etiqueta y no lo enseñaba (quedaba «Uno. »); editado otra vez, se perdía."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos.")], [0])
    cursor = QTextCursor(editor.sheet.document().findBlockByNumber(1))
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    cursor.insertText(" <Habilidad adquirida> <HP 100/100>")
    root.update()
    editor.save()
    root.update()
    saved = window.book.blocks[1].html
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    shown = editor.sheet.document().findBlockByNumber(1).text()
    cursor = QTextCursor(editor.sheet.document().findBlockByNumber(1))
    cursor.insertText("¡")  # editado otra vez: el párrafo se vuelve a escribir desde la hoja
    root.update()
    editor.save()
    root.update()
    again = window.book.blocks[1].html
    window.close()
    assert saved == "Uno. &lt;Habilidad adquirida&gt; &lt;HP 100/100&gt;", saved
    assert shown == "Uno. <Habilidad adquirida> <HP 100/100>", shown
    assert again == "¡Uno. &lt;Habilidad adquirida&gt; &lt;HP 100/100&gt;", again


def fragments(sheet, n):
    """[(texto, formato)] de los trozos del párrafo n de la hoja."""
    it, out = sheet.document().findBlockByNumber(n).begin(), []
    while not it.atEnd():
        out.append((it.fragment().text(), it.fragment().charFormat()))
        it += 1
    return out


def select(sheet, n, word):
    """Selecciona word en el párrafo n de la hoja, como con el ratón."""
    from PySide6.QtGui import QTextCursor
    block = sheet.document().findBlockByNumber(n)
    at = block.position() + block.text().index(word)
    cursor = QTextCursor(sheet.document())
    cursor.setPosition(at)
    cursor.setPosition(at + len(word), QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(cursor)


def test_editor_shows_html_visually_and_gives_it_back_unchanged():
    """La hoja muestra el HTML del libro como se verá, sin código: furigana pequeño y arriba (sin los paréntesis),
    subrayado, tachado, subíndice, tamaño, salto de línea, la clase del CSS del EPUB (su fuente incrustada) y el
    título con su etiqueta y su clase. Sin tocar nada vuelve cada línea igual, con sus etiquetas y atributos."""
    from lnc.motor import faithful
    from PySide6.QtGui import QTextFormat

    from lnc.editor import editor
    css = faithful.BookStyle(sigil_epub(TMP / "Sigil - Volumen 14.epub"))
    lines = [(0, '<h1 title="Capítulo 1: El Templo" class="lucida" id="encabezado"><i>Capítulo 1</i><br/> '
                 '<span class="small"><i>El Templo</i></span>'),
             (1, '<p class="no-indent"><b>Autor:</b> <ruby>橘 公司<rp>(</rp><rt>Koushi Tachibana</rt><rp>)</rp></ruby>'),
             (2, 'Uno <u>dos</u> <s>tres</s> H<sub>2</sub>O <span style="font-size: 1.2em">grande</span>'
                 '<a id="marca"></a> fin.')]
    sheet = visual_sheet(lines, css)
    try:
        dumped = editor.dump(sheet.document())
        title, author, rest = (fragments(sheet, n) for n in range(3))
        title_text = sheet.document().findBlockByNumber(0).text()
        families = dict(editor.FAMILIES)  # use_css(None) lo vacía: es solo del libro abierto
    finally:
        editor.use_css(None)
    assert dumped == "\n\n".join(line for _, line in lines), dumped
    assert "<" not in "".join(t for t, _ in title + author + rest), "se ve código en la hoja"
    assert editor.LINE_BREAK in title_text and title[0][1].fontFamilies() == [families["Lucida"]], title
    look = {text: f for text, f in author}
    assert look["Koushi Tachibana"].verticalAlignment() == look["Koushi Tachibana"].VerticalAlignment.AlignSuperScript
    assert look["("].foreground().color().alpha() == 0 and look["Autor:"].fontWeight() >= 600, "rp no se oculta"
    look = {text.strip(): f for text, f in rest}
    assert look["dos"].fontUnderline() and look["tres"].fontStrikeOut()
    assert look["2"].verticalAlignment() == look["2"].VerticalAlignment.AlignSubScript
    assert look["grande"].property(QTextFormat.Property.FontSizeAdjustment) == 1, "1.2em: un paso más grande"


def test_editor_ribbon_writes_clean_html():
    """Cada botón nuevo de la cinta escribe su HTML: subrayado <u>, tachado <s>, subíndice <sub>, tamaño, color y
    letra en un <span style>, «Borrar formato» los quita (el enlace se queda), Mayús+Intro un <br/>, furigana un
    <ruby>. En un párrafo de PDF, «Título 3», «Cita», justificado y sin sangría le dan su etiqueta; en uno del EPUB,
    la cambian conservando su clase. Todo vuelve con un Ctrl+Z."""
    from PySide6.QtGui import QColor

    from lnc.editor import editor
    sheet = visual_sheet([(0, "Uno dos tres cuatro."), (1, 'Ver <a href="https://ejemplo.com">la web</a> hoy.'),
                        (2, "Párrafo del PDF."), (3, '<p class="no-indent">Párrafo del EPUB.')])
    before = editor.dump(sheet.document())
    select(sheet, 0, "dos")
    sheet.toggle_underline()
    select(sheet, 0, "tres")
    sheet.toggle_strike()
    sheet.grow_font(1)
    sheet.set_color(QColor("#c00000"))
    sheet.set_family("Literata")
    select(sheet, 0, "cuatro")
    sheet.toggle_sub()
    first = editor.dump(sheet.document()).split("\n\n")[0]
    select(sheet, 1, "Ver la web hoy")
    sheet.toggle_bold()
    sheet.clear_format()
    link = editor.dump(sheet.document()).split("\n\n")[1]
    sheet.setTextCursor(sheet.cursorForPosition(sheet.cursorRect().center()))
    select(sheet, 2, "Párrafo")
    sheet.set_paragraph_style("Título 3")
    title = editor.dump(sheet.document()).split("\n\n")[2]
    sheet.set_paragraph_style("Cita")
    quote = editor.dump(sheet.document()).split("\n\n")[2]
    sheet.set_paragraph_style("Normal")
    sheet.toggle_justify()
    sheet.toggle_indent()
    justified = editor.dump(sheet.document()).split("\n\n")[2]
    select(sheet, 3, "Párrafo")
    sheet.toggle_justify()
    epub = editor.dump(sheet.document()).split("\n\n")[3]
    select(sheet, 3, "EPUB")
    sheet.insert_ruby("EPUB", "i-pab")
    cursor = sheet.textCursor()
    cursor.movePosition(cursor.MoveOperation.EndOfBlock)
    sheet.setTextCursor(cursor)
    sheet.insert_line_break()
    sheet.textCursor().insertText("Otra línea")
    ruby = editor.dump(sheet.document()).split("\n\n")[3]
    while sheet.document().isUndoAvailable():
        sheet.undo()
    undone = editor.dump(sheet.document())
    assert first == ('Uno <u>dos</u> <s><span style="font-size: 1.2em; color: #c00000; font-family: &quot;Literata&quot;">'
                     'tres</span></s> <sub>cuatro</sub>.') or first.startswith("Uno <u>dos</u> <s><span style="), first
    assert "font-size: 1.2em" in first and "color: #c00000" in first and "<sub>cuatro</sub>" in first, first
    assert link == 'Ver <a href="https://ejemplo.com">la web</a> hoy.', link
    assert title == "<h3>Párrafo del PDF.", title
    assert quote == "<blockquote>Párrafo del PDF.", quote
    assert justified == '<p style="text-align: justify; text-indent: 0">Párrafo del PDF.', justified
    assert epub == '<p class="no-indent" style="text-align: justify">Párrafo del EPUB.', epub
    assert ruby.endswith('<ruby>EPUB<rp>(</rp><rt>i-pab</rt><rp>)</rp></ruby>.<br/>Otra línea'), ruby
    assert undone == before, undone


def test_editor_code_view_round_trip_and_errors():
    """Vista de código: cada párrafo como su elemento (las alineaciones de la app con sus clases, las ilustraciones
    como <img>, los separadores como <hr>; el comentario de antes también se lee) y de vuelta igual; una etiqueta sin cerrar se avisa. Volver a la hoja con un cambio lo pone
    en ese párrafo, que sigue siendo del mismo bloque; los demás no cambian."""
    from lnc.editor import editor
    text = "\n\n".join(['<h1 class="lucida">Capítulo <i>1</i>', "# Título de PDF", "<center>Carta",
                        "<lista decimal>Uno", "[Ilustración 7]", '<p class="no-indent">A & B <ruby>橘<rt>x</rt></ruby>',
                        "Texto con [Nota: aclaración] y <sc>Rango</sc>.", "[Separador 9]",
                        "[Imagen 0123456789abcdef.jpg]"])
    code = editor.to_code(text)
    back = editor.from_code(code)
    old_style = editor.from_code("<!-- [Ilustración 7] -->\n<!-- [Separador 9] -->")
    # un <p class="center"> de un EPUB (Block.opening) sigue siéndolo al tocar otra línea del código; era «<center>»
    epub = ['<p class="center">Carta', "Otra."]
    touched = editor.from_code(editor.to_code("\n\n".join(epub)).replace("Otra.", "Otra más."), epub)
    edited = editor.from_code(editor.to_code("\n\n".join(epub)).replace("Carta", "Carta nueva"), epub)  # él mismo
    errors = []
    for bad in ("<p>Mal <i>cerrado</p>", '<p class="x">Sin cierre'):
        try:
            editor.from_code(bad)
        except ValueError as e:
            errors.append(str(e))
    sheet = visual_sheet([(10, "Primero."), (11, "Segundo."), (12, "Tercero.")])
    sheet.set_text(editor.from_code(editor.to_code(editor.dump(sheet.document())).replace("Segundo", "Segundo editado")))
    sources = [editor.source_of(sheet.document().findBlockByNumber(n)) for n in range(3)]
    assert '<img src="ilustracion-7.jpg" alt=""/>' in code and '<p class="center">Carta</p>' in code, code
    assert '<hr class="separador" id="separador-9"/>' in code and "<!--" not in code, code
    assert old_style == "[Ilustración 7]\n\n[Separador 9]", old_style
    assert touched == '<p class="center">Carta\n\nOtra más.', touched
    assert edited == '<p class="center">Carta nueva\n\nOtra.', edited
    assert '<li class="lista-decimal">Uno</li>' in code and '<span class="nota">aclaración</span>' in code, code
    assert 'A &amp; B <ruby>' in code and "<h1>Título de PDF</h1>" in code, code
    assert back == text, back
    assert len(errors) == 2 and errors[0].startswith("Línea 1") and "no se cierra" in errors[1], errors
    assert editor.dump(sheet.document()) == "Primero.\n\nSegundo editado.\n\nTercero.", editor.dump(sheet.document())
    assert sources == [10, 11, 12], sources


def test_editor_styles_reach_the_epub():
    """Lo puesto en el editor sale en el libro: en un EPUB, el párrafo que pasa a «Título 3» con su clase se
    reescribe en su sitio (<h3 class>…</h3>) y el resto sigue igual; en un libro de PDF, el justificado y el
    subtítulo <h3> salen con su etiqueta."""
    src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
    book = convert.analyze(src)
    start, end = book.candidates[2], book.candidates[3]
    lines = convert.section_text(book, start, end).split("\n\n")
    at = next(n for n, line in enumerate(lines) if line.startswith('<p class="no-indent">'))
    lines[at] = lines[at].replace('<p class="no-indent">', '<h3 class="no-indent">')
    convert.edit_section(book, start, end, "\n\n".join(lines))
    out = TMP / "Sigil con título 3.epub"
    convert.write_epub(book, faithful_chapters(book), out, style=convert.ORIGINAL, typography=False, contents=False,
                       separator="Imagen del original")
    chapter = epub_file(out, "OEBPS/Text/capitulo01.xhtml")
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(out) as b:
        changed = [n for n in a.namelist() if n in b.namelist() and a.read(n) != b.read(n)]
    B = convert.Block
    pdf = convert.Book("Libro", "", JPEG, [B("heading", 1, "Cap 1"), B("p", 1, "Uno.")], [0])
    convert.edit_section(pdf, 1, 2, '<p style="text-align: justify">Uno.\n\n<h3>Parte\n\nDos.')
    plain = TMP / "pdf-estilos.epub"
    convert.write_epub(pdf, [(0, "Cap 1")], plain)
    text = epub_file(plain, "OEBPS/sec001.xhtml")
    assert '<h3 class="no-indent">Las <i>leyendas</i>' in chapter and "</h3>" in chapter, chapter
    assert changed == ["OEBPS/Text/capitulo01.xhtml"], changed
    assert '<p style="text-align: justify">' in text and re.search(r'<h3 id="t\d+">Parte</h3>', text), text
    assert not convert.check_epub(out) and not convert.check_epub(plain)


def test_window_editor_code_view_reaches_the_book():
    """En el editor de un EPUB: Vista → «Código HTML» muestra el capítulo como su HTML (con la clase de cada
    párrafo); un cambio en el código vuelve a la hoja al pulsar otra vez y, al aceptar, llega al libro. Un código
    roto se avisa y no se sale de la vista."""
    from lnc.ventana import app

    src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
    root, window = visible_window()
    warned = []
    original = app.messagebox.showwarning
    app.messagebox.showwarning = lambda title, message, **kw: warned.append(message)
    try:
        window.pdf = src
        window.show_book(convert.analyze(src))
        k = window.book.candidates[2]
        window.tree.selection_set(str(k))
        editor_window = app.TextEditor(window, str(k), *window.section_bounds(k))
        editor_window.toggle_code()
        code = editor_window.code.code()
        # aire entre párrafos (una línea del código cada uno), sin paso de deshacer
        doc = editor_window.code.document()
        spaced = all(doc.findBlockByNumber(n).blockFormat().bottomMargin() > 0 for n in range(doc.blockCount()))
        spaced = spaced and not doc.isUndoAvailable()
        editor_window.code.setPlainText(code.replace("<p>Tercero.</p>", "<p>Tercero <i>cambiado</i>.</p>"))
        editor_window.toggle_code()
        sheet_after = editor_window.sheet.isVisible() or not editor_window.code.isVisible()
        editor_window.toggle_code()
        editor_window.code.setPlainText(editor_window.code.code().replace("</section>", "<p>Roto <b>sin cerrar</p>\n"
                                                                          "</section>"))
        editor_window.toggle_code()
        still_code = editor_window.view_tabs.currentIndex() == 1 and editor_window.code.isVisibleTo(editor_window.win)
        editor_window.code.setPlainText(editor_window.code.code().replace("<p>Roto <b>sin cerrar</p>\n", ""))
        editor_window.toggle_code()
        editor_window.save()
        html_now = [b.html for b in window.book.blocks]
    finally:
        app.messagebox.showwarning = original
        window.close()
    assert '<p class="no-indent">Las <i>leyendas</i>' in code and "<h2 id=\"p1\">Parte uno</h2>" in code, code
    assert spaced, "los párrafos del código, pegados"
    assert sheet_after and still_code and warned and "no se cierra" in warned[0], (sheet_after, still_code, warned)
    assert "Tercero <i>cambiado</i>." in html_now, [h for h in html_now if "Tercero" in h]


def test_code_view_layout_keeps_the_code():
    """«Código HTML» como un editor de código: una etiqueta que solo lleva etiquetas se parte en sub-líneas
    sangradas (los espacios entre ellas se quedan) y clean() da la línea de antes; un párrafo con texto va entero.
    La página se parte en cabecera, texto y pie, y una cabecera rota o con texto dentro de <body> se avisa."""
    from lnc.editor import editor

    lines = ['<h1><i>Capítulo 1</i> <br/><span class="small"><i>El Templo</i></span></h1>',
             '<p>Las <em>leyendas</em> dicen.</p>', '<head><meta charset="utf-8"/><title>T</title></head>',
             '<li><a href="x.xhtml">Uno</a></li>', 'texto <b>suelto</b>', '<p>a < b</p>']
    pretty = [editor.pretty_line(line) for line in lines]
    shell = ("",) + convert.page_shell("Capítulo 1", "es", True)
    page = editor.page_code(shell, "<h1>Capítulo 1</h1>\n<p>Uno.</p>").split("\n")
    h, f = editor.split_page(page)
    epub_head = ['<html xmlns="http://www.w3.org/1999/xhtml">', "<head><title>T</title></head>",
                 '<body class="x">', '<div class="main">', '<a id="p5"></a>', "<p>Uno.</p>", "</div>", "</body>",
                 "</html>"]
    assert [editor.clean(p) for p in pretty] == lines, pretty
    assert pretty[0].count(editor.SUB_LINE) == 6 and "</i> " + editor.SUB_LINE in pretty[0], pretty[0]
    assert pretty[1] == lines[1] and pretty[4] == lines[4], pretty
    assert editor.line_depths(page) == [0, 0, 0, 1, 1, 2, 3, 3, 2, 1, 0], editor.line_depths(page)
    assert (h, f) == (6, 8) and page[h] == "<h1>Capítulo 1</h1>", (h, f, page)
    assert editor.split_page(epub_head) == (5, 6), "un ancla vacía es de la cabecera, no un párrafo"
    assert editor.check_shell(page[:h], page[f:], f + 1) == ""
    assert editor.check_shell([line.replace("</head>", "") for line in page[:h]], page[f:], f + 1).startswith("Línea")
    assert "no lleva texto" in editor.check_shell(page[:h] + ["<p>x</p><div>"], ["</div>"] + page[f:], f + 1)
    assert "<title>" in editor.check_shell([line.replace("<title>Capítulo 1</title>", "") for line in page[:h]],
                                           page[f:], f + 1)
    assert "solo van <head>" in editor.check_shell([line.replace("<body", '<meta name="x" content="y"/><body')
                                                     for line in page[:h]], page[f:], f + 1)


def test_editor_code_view_whole_page_with_editable_head():
    """«Código HTML» enseña la página entera del capítulo (<?xml>, <head>, <body>…) con letra monoespaciada y el
    texto sangrado. La cabecera se puede editar: llega al EPUB (PDF y EPUB de entrada, el resto del original igual),
    se apunta en la revisión y vuelve al rehacer el libro; una cabecera rota se avisa y no se sale del código."""
    from lnc.ventana import app

    warned = []
    original = app.messagebox.showwarning
    app.messagebox.showwarning = lambda title, message, **kw: warned.append(message)
    try:
        B = convert.Block
        root, window, ed = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno <i>dos</i>."),
                                      B("heading", 2, "Capítulo 2"), B("p", 2, "Tres.")], [0, 2])
        ed.toggle_code()
        shown = ed.code.code().split("\n")
        first = ed.code.document().findBlockByNumber(6)
        from lnc.editor import editor
        level = ed.code.fontMetrics().horizontalAdvance(editor.INDENT)  # de la letra que haya: 3 niveles
        indented = first.text() == "<h1>Capítulo 1</h1>" and level > 0 and first.blockFormat().leftMargin() == 3 * level
        family = ed.code.font().family()
        ed.code.setPlainText(ed.code.code().replace('<meta charset="utf-8"/>', '<meta charset="utf-8"/><meta '
                                                    'name="lnc" content="sí"/>'))
        ed.toggle_code()
        left = not ed.code.isVisible()
        ed.save()
        shell = window.book.blocks[0].shell
        head_edit = [e for e in window.edits if e[0] == "head"]
        out = TMP / "cabecera.epub"
        convert.write_epub(window.book, [(0, "Capítulo 1"), (2, "Capítulo 2")], out)
        page = epub_file(out, "OEBPS/sec001.xhtml")
        other = epub_file(out, "OEBPS/sec002.xhtml")
        again = convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno <i>dos</i>."),
                                                B("heading", 2, "Capítulo 2"), B("p", 2, "Tres.")], [0, 2])
        app._replay(again, {"edits": window.edits})
        bad = app.TextEditor(window, "0", *window.section_bounds(0))
        bad.toggle_code()
        bad.code.setPlainText(bad.code.code().replace("</head>", ""))
        bad.toggle_code()
        stays = bad.code.isVisible()
        bad.win.done(0)
        window.close()

        src = sigil_epub(TMP / "Sigil cabecera.epub")
        root2, window2 = visible_window()
        window2.pdf = src
        window2.show_book(convert.analyze(src))
        k = window2.book.candidates[2]
        window2.tree.selection_set(str(k))
        sigil = app.TextEditor(window2, str(k), *window2.section_bounds(k))
        sigil.toggle_code()
        sigil_first = sigil.code.code().split("\n")[0]
        sigil.toggle_code()
        untouched = not sigil.dirty()
        sigil.toggle_code()
        sigil.code.setPlainText(sigil.code.code().replace("</head>", '<meta name="lnc" content="sí"/></head>'))
        sigil.save()
        out2 = TMP / "Sigil cabecera (LNC).epub"
        convert.write_epub(window2.book, faithful_chapters(window2.book), out2, style=convert.ORIGINAL,
                           typography=False, contents=False, separator="Imagen del original")
        with zipfile.ZipFile(src) as a, zipfile.ZipFile(out2) as b:
            changed = [n for n in a.namelist() if n in b.namelist() and a.read(n) != b.read(n)]
        chapter = epub_file(out2, "OEBPS/Text/capitulo01.xhtml")
        window2.close()
    finally:
        app.messagebox.showwarning = original
    assert shown[0].startswith("<?xml") and "<head>" in "".join(shown) and shown[-1] == "</html>", shown
    assert indented and family in ("Cascadia Mono", "Consolas"), (indented, family)
    assert left and shell and '<meta name="lnc" content="sí"/>' in shell[1], shell
    assert len(head_edit) == 1 and head_edit[0][1] == 0, head_edit
    assert '<meta name="lnc" content="sí"/>' in page and "<h1" in page and "Uno <i>dos</i>." in page, page
    assert 'name="lnc"' not in other and not convert.check_epub(out)
    assert again.blocks[0].shell == shell
    assert stays and warned and "Línea" in warned[0], warned
    assert sigil_first.startswith("<?xml") and untouched
    assert changed == ["OEBPS/Text/capitulo01.xhtml"], changed
    assert '<meta name="lnc" content="sí"/>' in chapter and "Las <em>leyendas</em>" in chapter, chapter
    assert not convert.check_epub(out2)


def test_code_completion_suggestions():
    """Autocompletado de «Código HTML», como VS Code: etiquetas tras «<» con su descripción de MDN (al principio de
    la línea, los párrafos; dentro, las en línea que el libro conserva; en <ruby>, rt y rp primero; buscando también
    por la descripción: «<cursi» da i), escritas enteras con el cursor dentro; la que cierra tras «</»; atributos de
    cada elemento y sus valores (dir, lang, clases del CSS en class="…"); entidades y símbolos tras «&»; abreviaturas
    tipo Emmet y la etiqueta de cierre tras el «>» de una que abre."""
    from lnc.editor import editor as ed
    assert ed.complete_at("<sp") == (2, [("<span>", "span></span>", 7, "Contenedor en línea (con clase)")])
    start = [f[0] for f in ed.complete_at("<")[1]]
    inside = [f[0] for f in ed.complete_at("<p>Hola <")[1]]
    assert start[:2] == ["<p>", "<h1>"] and "<hr>" in start and "<i>" in start, start
    assert "<p>" not in inside and "<hr>" not in inside and "<table>" not in inside and inside[:2] == ["<i>", "<b>"]
    assert [f[0] for f in ed.complete_at("<p><ruby>漢<")[1]][:2] == ["<rt>", "<rp>"]
    assert [f[0] for f in ed.complete_at("<p>Hola <cursi")[1]] == ["<i>", "<em>"]
    assert ed.complete_at("<p>Un <b")[1][0][:3] == ("<b>", "b></b>", 4)
    assert ed.complete_at("<p>Un <br")[1][0][:3] == ("<br>", "br/>", 0)  # vacía (MDN): sin cierre
    assert ed.complete_at("<p>Hola <i>x</") == (0, [("</i>", "i>", 0, "")])
    assert ed.complete_at('<p class="a" cl')[1] == [] and ed.complete_at("<p cl") == (2, [("class", 'class=""', 1, "")])
    assert [f[0] for f in ed.complete_at('<p dir="')[1]] == ["ltr", "rtl", "auto"]
    assert [f[0] for f in ed.complete_at("<a h")[1]][:2] == ["href", "hreflang"]  # los suyos antes que los globales
    cut, found = ed.complete_at('<p class="x no', ["nota", "no-indent", "x", "otra"])
    assert cut == 2 and [f[0] for f in found] == ["nota", "no-indent"], (cut, found)
    cut, found = ed.complete_at("Hola &am")
    assert cut == 3 and ("& ampersand", "&amp;", 0, "") in found, found
    assert ("— raya", "—", 0, "") in ed.complete_at("Ella &")[1]
    assert ed.complete_at("Texto sin nada") == (0, []) and ed.complete_at('<a href="x') == (0, [])
    assert ed.expand_abbreviation("p.nota") == (6, '<p class="nota"></p>', 4)
    assert ed.expand_abbreviation("Hola br") == (2, "<br/>", 0)
    assert ed.expand_abbreviation('<p>Hola span.sc#n1') == (10, '<span id="n1" class="sc"></span>', 7)
    assert ed.expand_abbreviation("<p cla") is None and ed.expand_abbreviation("Holax") is None
    assert ed.closing_tag('<p class="x">') == "</p>" and ed.closing_tag("<br>") == ""
    assert ed.closing_tag("<img src='a'/>") == "" and ed.closing_tag("texto>") == ""


def code_body(ed):
    """Las líneas del texto en «Código HTML», sin cabecera ni pie."""
    lines, h, f = ed.code_parts()
    return lines[h:f]


def test_editor_code_view_autocompletes():
    """En «Código HTML»: «<i» y Intro eligen la etiqueta, «>» pone su cierre detrás del cursor y «b.sc» + Tab sale
    como <b class="sc"></b>, con el cursor dentro. Lo escrito vuelve a la hoja como cursiva y negrita."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "El gato duerme.")], [0])
    editor.toggle_code()
    code = editor.code
    block = code_block(editor, 1)
    cursor = QTextCursor(block)
    cursor.setPosition(block.position() + block.text().index("</p>"))
    code.setTextCursor(cursor)
    code.setFocus()
    QTest.keyClicks(code, " <i")
    root.update()
    popup = code.completer.popup().isVisible()
    first = code.completer.model().item(0).text() if code.completer.model().rowCount() else ""
    QTest.keyClick(code.completer.popup(), Qt.Key.Key_Return)  # <i></i>, con el cursor dentro
    root.update()
    QTest.keyClicks(code, "ya")
    end = QTextCursor(code.textCursor())
    end.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    end.setPosition(end.position() - len("</p>"))
    code.setTextCursor(end)
    QTest.keyClicks(code, " b.sc")
    QTest.keyClick(code, Qt.Key.Key_Tab)
    QTest.keyClicks(code, "fin")
    line = code_block(editor, 1).text()
    editor.toggle_code()
    shown = editor.sheet.document().findBlockByNumber(1).text()
    editor.win.done(0)
    window.close()
    assert popup and first.startswith("<i>   Cursiva"), (popup, first)
    assert line == '<p>El gato duerme. <i>ya</i> <b class="sc">fin</b></p>', line
    assert shown.startswith("El gato duerme. ya fin"), shown


def test_code_view_void_elements_and_rule():
    """«Código HTML»: los elementos vacíos de MDN (br, hr, img, wbr…) no se cierran, con barra o sin ella; «<hr>» solo
    en su línea sigue siendo la raya de HTML (con su barra y sus atributos), no «* * *». Una etiqueta a medio escribir
    («<hr» sin «>», o el «<» con que empieza) no se pasa a la hoja como texto (salía «<hr» en la pestaña EPUB): avisa."""
    from lnc.editor import editor as ed
    text = ed.from_code('<p>uno</p>\n<hr>\n<hr class="x" >\n<p>a<br>b<wbr>c</p>\n<p>dos</p>')
    assert text.split("\n\n") == ["uno", "<hr/>", '<hr class="x"/>', "a<br>b<wbr>c", "dos"], text
    assert ed.to_code(text).split("\n")[1:3] == ["<hr/>", '<hr class="x"/>']
    for half in ("<p>uno</p>\n<hr", "<p>uno</p>\n<", "<p>uno</p>\n</", "<p>uno <i</p>", '<p>uno <b class="x"</p>'):
        try:
            ed.from_code(half)
            raise AssertionError(half)
        except ValueError as e:
            assert "le falta el «>»" in str(e), e
    assert ed.from_code("<p>3 < 4</p>") == "3 < 4"
    assert convert._balanced("a<hr>b<br>c<img src='x'>") and not convert._balanced("<i>a")
    assert convert._inline("Pulsa <kbd>Ctrl</kbd>") == "Pulsa <kbd>Ctrl</kbd>"  # en línea de MDN: se conserva


def test_rule_written_in_code_stays_a_rule():
    """Un <hr> escrito en «Código HTML» es la raya de HTML: en la hoja se ve como una raya, al aceptar es un
    separador que en el EPUB sale como <hr/> (no «* * *»), en un libro de PDF y en uno de EPUB de entrada."""
    from lnc.editor import editor as ed
    from lnc.qt import qtk
    from PySide6.QtGui import QTextFormat
    qtk.app()
    sheet = ed.Sheet()
    sheet.set_content([(0, "Uno."), (None, "<hr/>"), (1, "Dos.")], {})
    ruled = sheet.document().findBlockByNumber(1).blockFormat().hasProperty(
        QTextFormat.Property.BlockTrailingHorizontalRulerWidth)
    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, "Uno."),
                                           convert.Block("p", 1, "Dos.")], [0])
    convert.edit_section(book, 1, 3, "Uno.\n\n<hr/>\n\nDos.")
    out = TMP / "raya.epub"
    convert.write_epub(book, [(0, "Capítulo 1")], out, separator="Icono del original", typography=False,
                       contents=False)
    with zipfile.ZipFile(out) as z:
        body = "".join(z.read(n).decode() for n in z.namelist() if n.endswith(".xhtml"))
    src = sigil_epub(TMP / "Sigil raya.epub")
    epub = convert.analyze(src)
    k = next(n for n, b in enumerate(epub.blocks) if b.kind == "p")
    convert.edit_section(epub, k, k + 1, convert.section_text(epub, k, k + 1) + "\n\n<hr/>")
    faithful_out = TMP / "Sigil raya (LNC).epub"
    convert.write_epub(epub, [(c, epub.blocks[c].title) for c in epub.candidates], faithful_out,
                       style=convert.ORIGINAL, separator="Icono del original", typography=False, contents=False)
    with zipfile.ZipFile(faithful_out) as z:
        faithful_body = "".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith("html"))
    assert ruled
    assert [(b.kind, b.tag) for b in book.blocks][2] == ("break", "hr")
    assert "<hr/>" in body and "* * *" not in body, body[-600:]
    assert faithful_body.count("<hr/>") >= 1, faithful_body[:400]
    # No es un separador: en el editor sigue siendo «<hr/>» (no «[Separador 2]»), el mismo bloque al volver a
    # aceptar, fuera de la lista de capítulos y sin cambiar con la opción de separador
    text = convert.section_text(book, 1, 4)
    rule = book.blocks[2]
    convert.edit_section(book, 1, 4, text + "\n\nTres.")
    assert text.split("\n\n")[1] == "<hr/>", text
    assert book.blocks[2] is rule
    assert convert._separator(rule, 2, "Clásico", "* * *", {}) == "<hr/>"


def test_editor_code_view_new_line_keeps_the_cursor():
    """«Código HTML» en vivo: Intro al final de una línea deja el cursor en la línea nueva aunque el código pase a la
    hoja (antes saltaba a la de arriba, lo escrito iba allí y el retroceso pegaba esa línea a la anterior); escribir
    a mano el cierre que ya se puso solo deja uno."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 1, "Dos.")], [0])
    editor.toggle_code()
    code = editor.code
    cursor = QTextCursor(code_block(editor, 2))  # la última
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    code.setTextCursor(cursor)
    code.setFocus()
    QTest.keyClick(code, Qt.Key.Key_Return)
    editor.apply_code_live()  # lo que hace la espera de 30 ms
    editor.follow_cursor()
    at = code.textCursor().blockNumber() - editor.code_parts()[1], code.textCursor().positionInBlock()
    QTest.keyClicks(code, "<p>Nueva")
    QTest.keyClicks(code, "</p>")
    editor.apply_code_live()
    editor.follow_cursor()
    QTest.keyClick(code, Qt.Key.Key_Return)
    editor.apply_code_live()
    QTest.keyClick(code, Qt.Key.Key_Backspace)
    lines = code_body(editor)
    editor.toggle_code()
    sheet = [editor.sheet.document().findBlockByNumber(n).text() for n in range(4)]
    editor.win.done(0)
    window.close()
    assert at == (3, 0), at
    assert lines == ["<h1>Capítulo 1</h1>", "<p>Uno.</p>", "<p>Dos.</p>", "<p>Nueva</p>"], lines
    assert sheet == ["Capítulo 1", "Uno.", "Dos.", "Nueva"], sheet


def test_editor_code_view_keeps_a_half_written_tag_when_the_sheet_changes():
    """«Código HTML» con una etiqueta a medio escribir (aún no pasa a la hoja): si la hoja cambia por otro lado (la
    hoja web, deshacer de todo el libro), el código no se pisa. Antes refresh_code lo reescribía: se perdía lo
    escrito y el deshacer del código, y el usuario no podía volver a la hoja (caos del editor, semilla 4)."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 1, "Dos.")], [0])
    editor.toggle_code()
    code = editor.code
    cursor = QTextCursor(code_block(editor, 1))
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    code.setTextCursor(cursor)
    code.setFocus()
    QTest.keyClick(code, Qt.Key.Key_Backspace)  # «<p>Uno.</p» : sin cerrar, no pasa a la hoja
    editor.apply_code_live()
    typed = code_body(editor)
    cursor = QTextCursor(editor.sheet.document().lastBlock())  # la hoja cambia por otro lado
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    cursor.insertText(" Más.")
    editor.refresh_code()  # lo que hace la espera de 100 ms
    kept, undo = code_body(editor), code.document().isUndoAvailable()
    editor.win.done(0)
    window.close()
    assert typed[1] == "<p>Uno.</p", typed
    assert kept == typed and undo, (kept, undo)


def test_code_view_live_html_validation_and_format():
    """En «Código HTML»: la barra inferior valida en vivo cabecera y cuerpo, marca las líneas con error en el editor,
    salta al fallo al pulsar el aviso y «Formatear» normaliza comillas y sangría."""
    from PySide6.QtGui import QTextCursor
    from lnc.editor import editor

    # Validación pura de HTML y XML
    errs = editor.validate_html(["<p>Bien.</p>", "<p><i>Sin cerrar</p>", "<p>Otro <span"], 0, 3)
    assert len(errs) == 2 and [e[0] for e in errs] == [2, 3], errs
    assert editor.validate_xml("<root><a/></root>") == []
    xml_errs = editor.validate_xml("<root><a></root>")
    assert len(xml_errs) == 1 and xml_errs[0][0] == 1, xml_errs
    assert editor.format_html("  <p class='nota'>Hola</p>  ") == '<p class="nota">Hola</p>'

    root, window, ed = editor_on([convert.Block("heading", 1, "Capítulo 1"),
                                  convert.Block("p", 1, "Uno."),
                                  convert.Block("p", 1, "Dos.")], [0])
    try:
        ed.toggle_code()
        assert ed.code_bar.isVisible() and "XHTML válido" in ed.code_status.text(), ed.code_status.text()
        # Romper una línea en el cuerpo -> validate_code la marca y goto_code_error lleva el cursor allí
        lines, h, f = ed.code_parts()
        broken_block = ed.code.document().findBlockByNumber(h + 1)
        cur = QTextCursor(broken_block)
        cur.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        cur.insertText("<p><i>Roto</p>")
        ed.code.setTextCursor(QTextCursor(ed.code.document().firstBlock()))
        found = ed.validate_code()
        assert found and found[0][0] == h + 2, found
        assert (h + 1) in ed.code.errors and ed.code_status.objectName() == "warn"
        ed.goto_code_error()
        assert ed.code.textCursor().blockNumber() == h + 1

        # Arreglar con comillas simples y formatear -> vuelve a XHTML válido con comillas dobles
        cur = QTextCursor(ed.code.document().findBlockByNumber(h + 1))
        cur.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        cur.insertText("<p class='nota'><i>Bien</i></p>")
        ed.format_code()
        assert not ed.code_errors and not ed.code.errors and "XHTML válido" in ed.code_status.text()
        assert '<p class="nota"><i>Bien</i></p>' in ed.code.code()
    finally:
        ed.win.done(0)
        window.close()


def test_code_editors_toggle_comments_and_undo():
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    from lnc.editor import editor
    from lnc.qt import qtk, theme

    qtk.app()
    ctrl, shift = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier
    keypad = Qt.KeyboardModifier.KeypadModifier
    for widget, lines, (opening, closing) in (
        (editor.CodeEdit, ["<p>Uno.</p>", "<p>Dos.</p>", "<p>Tres.</p>"], ("<!--", "-->")),
        (editor.CssEdit, ["p {", "  color: red; }", "i { color: blue; }"], ("/*", "*/")),
    ):
        code = widget(theme.code_colors(False))
        source = "  " + "\n".join(lines)
        code.setPlainText(source)
        doc = code.document()
        QTest.keyClick(code, Qt.Key.Key_Slash, ctrl | keypad)
        one = f"  {opening} {lines[0]} {closing}\n" + "\n".join(lines[1:])
        assert code.toPlainText() == one
        code.undo()
        assert code.toPlainText() == source and not doc.isUndoAvailable()
        QTest.keyClick(code, Qt.Key.Key_Slash, ctrl | shift)
        QTest.keyClick(code, Qt.Key.Key_7, ctrl | shift)
        assert code.toPlainText() == source
        code.undo()
        assert code.toPlainText() == one
        code.undo()
        assert code.toPlainText() == source and not doc.isUndoAvailable()

        cursor = QTextCursor(doc.findBlockByNumber(2))
        cursor.setPosition(3, QTextCursor.MoveMode.KeepAnchor)
        code.setTextCursor(cursor)
        QTest.keyClick(code, Qt.Key.Key_Slash, ctrl)
        two = f"  {opening} {lines[0]}\n{lines[1]} {closing}\n{lines[2]}"
        assert code.toPlainText() == two
        QTest.keyClick(code, Qt.Key.Key_Slash, ctrl)
        assert code.toPlainText() == source
        code.undo()
        assert code.toPlainText() == two
        code.undo()
        assert code.toPlainText() == source and not doc.isUndoAvailable()

        code.setPlainText(f"  {opening} texto {closing}  ")
        QTest.keyClick(code, Qt.Key.Key_Slash, ctrl)
        assert code.toPlainText() == "  texto  "


def test_code_comments_leave_the_sheet_and_book():
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    from lnc.editor import editor

    B = convert.Block
    root, window, ed = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 1, "Dos."),
                                 B("p", 1, "Tres.")], [0])
    try:
        ed.toggle_code()
        root.update()
        assert ed.code.hasFocus()
        first, last = code_block(ed, 1), code_block(ed, 2)
        cursor = QTextCursor(first)
        cursor.setPosition(last.position() + last.length() - 1, QTextCursor.MoveMode.KeepAnchor)
        ed.code.setTextCursor(cursor)
        QTest.keyClick(ed.code, Qt.Key.Key_Slash, Qt.KeyboardModifier.ControlModifier)
        assert "<!-- <p>Uno.</p>\n<p>Dos.</p> -->" in ed.code.code()
        assert ed.validate_code() == []
        assert wait_for(lambda: "Uno." not in ed.sheet.content() and "Dos." not in ed.sheet.content())
        ed.toggle_code()
        assert ed.sheet.isVisible() and "Tres." in ed.sheet.content()
        ed.save()
        html = "\n".join(block.html for block in window.book.blocks)
        assert "Tres." in html and "Uno." not in html and "Dos." not in html and "<!--" not in html
        assert editor.from_code("<p>Antes <!-- <i>oculto</i> -->después</p>") == "Antes después"
        assert editor.validate_html(["<!-- <p>Uno.</p>", "<p>Dos.</p> -->", "<p><b>Roto</p>"])[0][0] == 3
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_code_highlights_matching_tags():
    from PySide6.QtGui import QTextCursor
    from lnc.editor import editor
    from lnc.qt import qtk, theme

    qtk.app()
    code = editor.CodeEdit(theme.code_colors(False))
    code.setPlainText('<div class="nota">\n<p>🌙 <span id="outer">A <span title=">">B</span> C</span>'
                      '<br><img src="x"/><x/></p>\n<!--\n<span>Oculto</span>\n-->\n'
                      '<?prueba <span>ignorado</span>?>\n</div>')

    def pair(line, needle):
        block = code.document().findBlockByNumber(line)
        text = block.text()
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + qtk.u16(text, text.index(needle) + 1))
        code.setTextCursor(cursor)
        return [(sel.cursor.blockNumber(), sel.cursor.selectedText()) for sel in code.extraSelections()[1:]]

    assert pair(1, '<span title') == [(1, '<span title=">">'), (1, '</span>')]
    assert pair(1, '</span> C') == [(1, '<span title=">">'), (1, '</span>')]
    assert pair(1, '<span id') == [(1, '<span id="outer">'), (1, '</span>')]
    assert pair(1, '</span><br>') == [(1, '<span id="outer">'), (1, '</span>')]
    assert pair(6, '</div>') == [(0, '<div class="nota">'), (6, '</div>')]
    for line, needle in ((1, '<br>'), (1, '<img '), (1, '<x/>'), (3, '<span>'), (5, '<span>')):
        assert pair(line, needle) == []
    code.setPlainText("<!--\n" + "a" * 22_000 + "\n<span>Oculto</span>\n-->\n<p>Visible.</p>")
    qtk.app().processEvents()
    assert pair(2, '<span>') == []
    assert pair(4, '<p>') == [(4, '<p>'), (4, '</p>')]


def test_css_editor_highlight_validation_format_and_epub_override():
    """CSS en el explorador: CssEdit colorea, autocompleta, valida en vivo, formatea, guarda en book.css_overrides
    (persistido en revisión), actualiza el autocompletado de clases en Código HTML y llega al EPUB generado."""
    from lnc.ventana import app
    from lnc.editor import editor
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest

    # Validación, formateo y autocompletado CSS
    assert editor.validate_css("body {\n  margin: 0 4%;\n  line-height: 1.5;\n}\n") == []
    bad_css = "body {\n  margin 0\n  color: red;\n}\n}\n/* sin cerrar"
    css_errs = editor.validate_css(bad_css)
    err_lines = {line for line, _ in css_errs}
    assert {2, 5, 6}.issubset(err_lines), css_errs
    formatted = editor.format_css("p.nota{color:#333;margin:0 1em}")
    assert "p.nota {\n  color: #333;\n  margin: 0 1em;\n}" in formatted, formatted
    cut, items = editor.complete_css_at("  text-al")
    assert cut == 7 and any(i[0] == "text-align" for i in items), (cut, items)
    cut2, items2 = editor.complete_css_at("  text-align: ce")
    assert cut2 == 2 and any(i[0] == "center" for i in items2), (cut2, items2)

    # Edición de CSS en un EPUB fiel: persiste en revisión, añade clases al autocompletado y sale en el EPUB
    src = sigil_epub(TMP / "Sigil css edit.epub")
    root, window = visible_window()
    window.pdf = src
    window.show_book(convert.analyze(src))
    k = window.book.candidates[2]
    window.tree.selection_set(str(k))
    ed = app.TextEditor(window, str(k), *window.section_bounds(k))
    try:
        ed.toggle_files()
        ed.show_file("OEBPS/Styles/style.css")
        viewer = ed.css_panel
        assert isinstance(viewer.parts["code"], editor.CssEdit)
        assert "CSS válido" in viewer.parts["status"].text()
        code = viewer.parts["code"]
        source = code.toPlainText() + "\n.mi-clase-nueva {\n  color: red;\n}\n"
        code.setPlainText(source)
        assert wait_for(lambda: ed._css_applied == source)
        cursor = QTextCursor(code.document().lastBlock().previous().previous().previous())
        cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        code.setTextCursor(cursor)
        QTest.keyClick(code, Qt.Key.Key_Slash, Qt.KeyboardModifier.ControlModifier)
        commented = source.replace(".mi-clase-nueva {\n  color: red;\n}", "/* .mi-clase-nueva {\n  color: red;\n} */")
        path = "OEBPS/Styles/style.css"
        assert wait_for(lambda: window.book.css_overrides.get(path) == commented)
        assert not code.errors and "CSS válido" in viewer.parts["status"].text()
        code.undo()
        assert wait_for(lambda: window.book.css_overrides.get(path) == source)
        viewer.parts["check"]()
        assert "CSS válido" in viewer.parts["status"].text()
        viewer.parts["save"].click()
        assert "OEBPS/Styles/style.css" in window.book.css_overrides
        assert "mi-clase-nueva" in ed.code.classes

        # Revisión guarda y restaura css_overrides
        state = window.review_state()
        assert "OEBPS/Styles/style.css" in state["css_overrides"]
        window.book.css_overrides = {}
        window.load_review(state)
        assert "OEBPS/Styles/style.css" in window.book.css_overrides

        # Escritura del EPUB aplica el CSS editado
        out = TMP / "Sigil css edit out.epub"
        chapters = [(c, window.book.blocks[c].title) for c in window.book.candidates]
        convert.write_epub(window.book, chapters, out, style=convert.ORIGINAL, typography=False, contents=False)
        assert ".mi-clase-nueva" in epub_file(out, "OEBPS/Styles/style.css")
    finally:
        ed.win.done(0)
        window.close()


def test_css_editor_keeps_own_css_of_a_pdf_book_in_a_new_editor():
    """Libro de PDF: el «original» del CSS salía del EPUB de vista previa, que ya lleva el CSS propio. En otra
    apertura del editor, Guardar sin cambios lo tomaba por el original y lo quitaba, y «Restablecer» no volvía al
    de la app. El original es el que escribe la app, sin el CSS propio."""
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    k = window.book.candidates[0]
    window.tree.selection_set(str(k))
    found = []
    try:
        for edit in (True, False, "reset"):
            ed = app.TextEditor(window, str(k), *window.section_bounds(k))
            try:
                ed.toggle_files()
                ed.show_file("OEBPS/style.css")
                parts = ed.css_panel.parts
                if edit is True:
                    parts["code"].setPlainText(parts["code"].toPlainText() + "\n.mia { color: red; }\n")
                elif edit == "reset":
                    parts["reset"].click()
                parts["save"].click()
                root.update()
                found.append(".mia" in window.book.css_overrides.get("OEBPS/style.css", ""))
            finally:
                ed.win.done(0)
    finally:
        window.close()
    assert found == [True, True, False], found


def test_css_editor_own_css_of_a_pdf_book_goes_after_the_app_css():
    """Libro de PDF: el CSS propio sustituía style.css entero y Estilo o Letra dejaban de cambiar el EPUB. Ahora el
    editor muestra el de la app de solo lectura y edita solo lo propio, que va detrás: gana sobre el de la app y
    las opciones siguen cambiándolo."""
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    k = window.book.candidates[0]
    window.tree.selection_set(str(k))
    ed = app.TextEditor(window, str(k), *window.section_bounds(k))
    try:
        ed.toggle_files()
        ed.show_file("OEBPS/style.css")
        parts = ed.css_panel.parts
        start = parts["code"].toPlainText(), parts["reference"].isReadOnly(), parts["reference"].toPlainText()
        parts["code"].setPlainText("p { text-indent: 3em; }\n")
        parts["save"].click()
        root.update()
        ed.show_file("OEBPS/style.css")  # de nuevo: lo propio, sin repetir el de la app
        again = ed.css_panel.parts["code"].toPlainText(), ed.css_panel.parts["reference"].toPlainText()
    finally:
        ed.win.done(0)
    sheets = {}
    chapters = [(c, window.book.blocks[c].title) for c in window.book.candidates]
    for style in ("Clásico", "Novela ligera"):
        out = TMP / f"capa-{style}.epub"
        convert.write_epub(window.book, chapters, out, style=style)
        sheets[style] = epub_file(out, "OEBPS/style.css")
    window.close()
    assert start[0] == "" and start[1] and "body" in start[2], start[:2]
    assert again == ("p { text-indent: 3em; }\n", start[2]), again
    assert all(s.endswith("p { text-indent: 3em; }\n") for s in sheets.values()), sheets
    assert sheets["Clásico"] != sheets["Novela ligera"]  # el estilo sigue cambiando la hoja


def test_find_bar_searches_code_view_and_css_panel():
    """Ctrl+F con la vista Código HTML busca en el código (etiquetas, clases), no en la hoja oculta, y vuelve al
    principio al acabarse; con el foco en el panel de CSS, busca y reemplaza en la hoja de estilo."""
    from lnc.ventana import app
    src = sigil_epub(TMP / "Sigil buscar en el código.epub")
    root, window = visible_window()
    try:
        window.pdf = src
        window.show_book(convert.analyze(src))
        k = window.book.candidates[2]
        window.tree.selection_set(str(k))
        ed = app.TextEditor(window, str(k), *window.section_bounds(k))
        ed.toggle_code()
        root.update()
        ed.show_find_bar(False)
        in_code = (ed.find_entry.placeholderText(), ed.find_all_btn.isEnabled())
        ed.find_entry.setText("<p")
        hits, lines = [], []
        for _ in range(2):
            hits.append(ed.find(1) and ed.code.textCursor().selectedText())
            lines.append(ed.code.textCursor().blockNumber())
        while ed.find(1) and ed.code.textCursor().blockNumber() > lines[-1]:
            lines.append(ed.code.textCursor().blockNumber())
        wrapped = ed.code.textCursor().blockNumber() == lines[0]  # al acabarse, otra vez el primero
        sheet_untouched = not ed.sheet.textCursor().hasSelection()
        ed.toggle_code()
        root.update()
        ed.toggle_files()
        ed.show_file("OEBPS/Styles/style.css")
        root.update()
        css = ed.css_panel.parts["code"]
        ed.css_panel_focused = lambda: True  # fuera de pantalla el foco no siempre llega al panel
        ed.show_find_bar(True)
        ed.css_panel_focused = lambda: False  # el foco ya está en la barra
        in_css = ed.find_entry.placeholderText()
        ed.find_entry.setText("{")
        found_css = ed.find(1) and css.textCursor().selectedText()
        before = css.toPlainText()
        ed.replace_entry.setText("{=")
        ed.replace_everywhere()
        braces = before.count("{")
        replaced = (ed.find_info.text(), css.toPlainText().count("{="))
        css.undo()  # un solo paso
        undone = css.toPlainText() == before
        ed.win.done(0)
    finally:
        window.close()
    assert in_code == ("Buscar en el código", False), in_code
    assert hits == ["<p", "<p"] and len(lines) > 1 and wrapped and sheet_untouched, (hits, lines, wrapped)
    assert in_css == "Buscar en el CSS" and found_css == "{", (in_css, found_css)
    assert replaced[0].endswith(("reemplazo", "reemplazos")) and replaced[1] == braces and undone, (replaced, braces)


def test_code_view_unclosed_comment_is_an_error():
    """Un «<!--» sin su «-->» en «Código HTML» es un error con su línea: antes se colaba en la hoja como texto."""
    from lnc.editor import editor
    try:
        editor.from_code("<p>Uno.</p>\n<!-- borrador\n<p>Texto privado.</p>")
        raise AssertionError("debía fallar")
    except ValueError as e:
        assert "Línea 2" in str(e) and "-->" in str(e), str(e)
    assert editor.from_code("<p>Uno.</p>\n<!-- <p>Fuera.</p> -->\n<p>Dos.</p>") == "Uno.\n\nDos."


def test_book_fonts_belong_to_the_open_book():
    """Dos EPUB con el mismo nombre de familia en su CSS («body-font») y fuentes distintas: cada uno se ve con la
    suya. Antes el primero se quedaba el nombre para siempre y la cinta ofrecía fuentes de libros ya cerrados."""
    from types import SimpleNamespace

    import lnc
    from lnc.editor import editor
    from lnc.qt import qtk

    qtk.app()
    fonts = lnc.ROOT / "fonts"
    first = SimpleNamespace(fonts={"body-font": (fonts / "bitter-400-normal.ttf").read_bytes()})
    second = SimpleNamespace(fonts={"body-font": (fonts / "eaglelake.ttf").read_bytes()})
    try:
        editor.use_css(first)
        one = dict(editor.FAMILIES)
        editor.use_css(second)
        two = dict(editor.FAMILIES)
        editor.use_css(None)
        none = dict(editor.FAMILIES)
    finally:
        editor.use_css(None)
    assert one["body-font"] != two["body-font"] and "Eagle" in two["body-font"], (one, two)
    assert list(two) == ["body-font"] and none == {}, (two, none)
