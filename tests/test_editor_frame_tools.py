"""Pruebas de la interfaz de recuadros del editor: cinta contextual, diálogo «Recuadro…» y menú contextual."""

from lnc.motor import convert
from lnc.qt import theme
from tests.helpers import (add_page, editor_on, epub_file, js, time_ns, visible_window, visual_sheet, wait_for,
                           web_editor, with_chromium)

TMP = None


def _block_with(doc, needle):
    block = doc.firstBlock()
    while block.isValid() and needle not in block.text():
        block = block.next()
    assert block.isValid(), needle
    return block


def test_frame_ribbon_tab_actions_and_context_menu():
    """Pestaña contextual «Recuadro» oculta fuera / visible dentro / vuelve a «Inicio» al salir; acciones de tipo y
    borde aplican a todo el recuadro en un deshacer; menú contextual cambia tipo y sale del recuadro."""
    from PySide6.QtGui import QTextCursor
    from PySide6.QtWidgets import QApplication

    B = convert.Block
    root, window, ed = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Fuera del recuadro."),
        B("p", 1, "Línea uno.", align="frame:juego simple"),
        B("p", 1, "Línea dos.", align="frame-center:juego simple"),
        B("p", 1, "Después."),
    ], [0])
    try:
        tabs = ed.ribbon_tabs
        # Cursor fuera: pestaña oculta; «Recuadro» de «Inicio» es un botón sin menú (abre el editor) y sin marcar
        ed.sheet.setTextCursor(QTextCursor(_block_with(ed.sheet.document(), "Fuera")))
        root.update()
        assert tabs.tabText(ed.frame_tab) == "Recuadro"
        assert not tabs.isTabVisible(ed.frame_tab)
        assert ed.frame_btn.menu() is None and not ed.frame_btn.isChecked()

        # Cursor dentro del recuadro: pestaña visible, acciones marcadas y «Editar recuadro…»
        cur = QTextCursor(_block_with(ed.sheet.document(), "Línea uno"))
        ed.sheet.setTextCursor(cur)
        root.update()
        assert tabs.isTabVisible(ed.frame_tab)
        QApplication.processEvents()
        assert tabs.width() >= tabs.sizeHint().width(), (tabs.width(), tabs.sizeHint().width())
        assert ed.frame_btn.isChecked()
        assert ed.frame_kind_actions["juego"].isChecked()
        assert ed.frame_border_actions["simple"].isChecked()
        tabs.setCurrentIndex(ed.frame_tab)
        assert tabs.currentIndex() == ed.frame_tab

        # Al salir del recuadro estando en su pestaña, vuelve a «Inicio» y se oculta
        ed.sheet.setTextCursor(QTextCursor(_block_with(ed.sheet.document(), "Fuera")))
        root.update()
        assert not tabs.isTabVisible(ed.frame_tab)
        assert tabs.currentIndex() == 0

        # Volver dentro y cambiar tipo y borde desde la cinta: afecta a TODO el recuadro y se deshace en un paso
        ed.sheet.setTextCursor(QTextCursor(_block_with(ed.sheet.document(), "Línea uno")))
        root.update()
        ed.frame_kind_actions["nota"].trigger()
        root.update()
        lines = ed.sheet.content().split("\n\n")
        assert lines[2] == "<marco nota simple>Línea uno." and lines[3] == "<marco nota centro simple>Línea dos.", lines
        assert ed.frame_kind_actions["nota"].isChecked() and ed.frame_border_actions["simple"].isChecked()
        ed.sheet.undo()
        root.update()
        lines = ed.sheet.content().split("\n\n")
        assert lines[2] == "<marco juego simple>Línea uno." and lines[3] == "<marco juego centro simple>Línea dos.", lines

        ed.frame_border_actions["redondeado"].trigger()
        root.update()
        lines = ed.sheet.content().split("\n\n")
        assert lines[2] == "<marco juego redondeado>Línea uno." and lines[3] == "<marco juego centro redondeado>Línea dos.", lines
        assert ed.frame_border_actions["redondeado"].isChecked()
        ed.sheet.undo()
        root.update()
        lines = ed.sheet.content().split("\n\n")
        assert lines[2] == "<marco juego simple>Línea uno." and lines[3] == "<marco juego centro simple>Línea dos.", lines

        # Menú contextual: entradas, submenús exclusivos, «Tipo → Carta o mensaje» y «Salir del recuadro»
        cur = QTextCursor(_block_with(ed.sheet.document(), "Línea dos"))
        ed.sheet.setTextCursor(cur)
        root.update()
        menu = ed.mark_menu(ed.sheet.cursorRect(cur).center())
        top = {a.text(): a for a in menu.actions()}
        assert "Editar recuadro…" in top and "Quitar recuadro" in top and "Recuadro" in top, list(top)
        sub = {a.text(): a for a in top["Recuadro"].menu().actions() if a.text()}
        assert "Tipo" in sub and "Borde" in sub and "Salir del recuadro (párrafo debajo)" in sub, list(sub)
        kind_sub = {a.text(): a for a in sub["Tipo"].menu().actions()}
        assert list(kind_sub) == ["Normal", *convert.BOX_KINDS.values()], list(kind_sub)
        assert kind_sub["Pantalla de juego"].isChecked()
        border_sub = {a.text(): a for a in sub["Borde"].menu().actions()}
        assert list(border_sub) == ["De su tipo", *convert.FRAME_BORDERS.values()], list(border_sub)
        assert border_sub["Simple"].isChecked()

        kind_sub["Carta o mensaje"].trigger()
        root.update()
        lines = ed.sheet.content().split("\n\n")
        assert lines[2] == "<marco carta simple>Línea uno." and lines[3] == "<marco carta centro simple>Línea dos.", lines
        assert ed.frame_kind_actions["carta"].isChecked()

        # Salir del recuadro inserta un párrafo vacío normal debajo, mueve el cursor fuera y oculta la pestaña
        before_count = ed.sheet.document().blockCount()
        sub["Salir del recuadro (párrafo debajo)"].trigger()
        root.update()
        assert ed.sheet.document().blockCount() == before_count + 1
        assert not ed.sheet.is_framed()
        assert ed.sheet.textCursor().block().text() == ""
        assert not tabs.isTabVisible(ed.frame_tab)
        ed.sheet.undo()
        root.update()
        assert ed.sheet.document().blockCount() == before_count

        # Simulación con web_on: la pestaña contextual aparece cuando el cursor web está en un recuadro
        ed.web_on = True
        ed.web_state = {"frame": True, "home": 2}
        ed.update_frame_tab()
        assert tabs.isTabVisible(ed.frame_tab)
        assert ed.frame_kind_actions["carta"].isChecked() and ed.frame_border_actions["simple"].isChecked()
        ed.web_state = {"frame": False, "home": 1}
        ed.update_frame_tab()
        assert not tabs.isTabVisible(ed.frame_tab)
        ed.web_on = False
    finally:
        ed.win.done(0)
        window.close()


def test_frame_dialog_create_edit_remove_templates_and_italic():
    """El diálogo «Recuadro…» inserta desde plantilla, edita tipo/borde/alineación/texto con <i>, quita el recuadro
    y cada operación entra en un solo deshacer/rehacer; la vista previa cambia con el tema claro/oscuro."""
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    root, window, ed = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Antes del recuadro."),
        B("p", 1, "Después del recuadro."),
    ], [0])
    try:
        # 1. Crear un recuadro nuevo desde plantilla («Pantalla de estado») y verificar <i> y deshacer/rehacer
        ed.sheet.setTextCursor(QTextCursor(_block_with(ed.sheet.document(), "Antes")))
        root.update()

        def drive_insert():
            dlg = ed.frame_window
            assert dlg.windowTitle() == "Recuadro"
            assert dlg.parts["remove"] is None
            assert dlg.parts["ok"].text() == "Insertar"
            # Tema claro en la vista previa
            assert dlg.parts["preview"].dark is False
            assert theme.colors(False)["sheet"] in dlg.parts["preview"].styleSheet()
            # Elegir plantilla rellena el tipo y el ejemplo; cambiar plantilla actualiza el ejemplo
            dlg.parts["template"].setCurrentText("Pantalla de estado")
            assert dlg.parts["kind"].currentData() == "juego"
            assert "Nombre: Kaito" in dlg.parts["text"].toPlainText()
            assert "Espada de luz" in dlg.parts["text"].toPlainText()
            assert "<i>" not in dlg.parts["text"].toPlainText()
            assert "Habilidad: <i>Espada de luz</i>" in dlg.parts["read"]()
            dlg.parts["template"].setCurrentText("Carta o mensaje")
            assert dlg.parts["kind"].currentData() == "carta"
            assert "Querido amigo:" in dlg.parts["text"].toPlainText()
            dlg.parts["template"].setCurrentText("Pantalla de estado")
            dlg.parts["border"].setCurrentText("Redondeado")
            # Botón de negrita da formato visual (sin enseñar <b>) y otra vez lo quita en la primera línea
            cur = dlg.parts["text"].textCursor()
            cur.setPosition(0)
            dlg.parts["text"].setTextCursor(cur)
            dlg.parts["bold"]()
            assert "<b>" not in dlg.parts["text"].toPlainText()
            assert dlg.parts["read"]()[0] == "<b>Nombre: Kaito</b>"
            dlg.parts["bold"]()
            assert dlg.parts["read"]()[0] == "Nombre: Kaito"
            dlg.parts["render"]()
            dlg.parts["ok"].click()

        QTimer.singleShot(0, drive_insert)
        ed.frame_dialog()
        lines = ed.sheet.content().split("\n\n")
        assert lines[1] == "Antes del recuadro."
        assert lines[2] == "<marco juego redondeado>Nombre: Kaito", lines
        assert lines[5] == "<marco juego redondeado>Habilidad: <i>Espada de luz</i>", lines
        assert lines[6] == "Después del recuadro.", lines

        # Un solo undo quita el recuadro recién insertado y redo lo devuelve entero
        ed.sheet.undo()
        assert ed.sheet.content().split("\n\n") == ["# Capítulo 1", "Antes del recuadro.", "Después del recuadro."]
        ed.sheet.redo()
        assert "<marco juego redondeado>Habilidad: <i>Espada de luz</i>" in ed.sheet.content()

        # 2. Editar el recuadro existente: cambia tipo, borde, alineación y texto conservando <i>
        ed.sheet.setTextCursor(QTextCursor(_block_with(ed.sheet.document(), "Nivel: 12")))
        root.update()

        def drive_edit():
            dlg = ed.frame_window
            assert dlg.windowTitle() == "Editar recuadro"
            assert dlg.parts["remove"] is not None
            assert dlg.parts["ok"].text() == "Aplicar"
            assert dlg.parts["kind"].currentData() == "juego"
            assert dlg.parts["border"].currentData() == "redondeado"
            assert "Espada de luz" in dlg.parts["text"].toPlainText()
            assert "<i>" not in dlg.parts["text"].toPlainText()
            assert "Habilidad: <i>Espada de luz</i>" in dlg.parts["read"]()
            dlg.parts["kind"].setCurrentText("Carta o mensaje")
            dlg.parts["border"].setCurrentText("Simple")
            dlg.parts["aligns"].button(1).click()  # Centro
            dlg.parts["text"].set_markup_lines(["Hola <i>mundo</i>", "Segunda línea"])
            dlg.parts["ok"].click()

        QTimer.singleShot(0, drive_edit)
        ed.frame_dialog()
        lines = ed.sheet.content().split("\n\n")
        assert lines[2] == "<marco carta centro simple>Hola <i>mundo</i>", lines
        assert lines[3] == "<marco carta centro simple>Segunda línea", lines
        ed.sheet.undo()
        assert "<marco juego redondeado>Habilidad: <i>Espada de luz</i>" in ed.sheet.content()
        ed.sheet.redo()
        assert lines == ed.sheet.content().split("\n\n")

        # 3. Quitar recuadro desde el diálogo: conserva el texto, un solo undo/redo
        ed.sheet.setTextCursor(QTextCursor(_block_with(ed.sheet.document(), "Segunda línea")))
        root.update()

        def drive_remove():
            dlg = ed.frame_window
            dlg.parts["remove"].click()

        QTimer.singleShot(0, drive_remove)
        ed.frame_dialog()
        lines = ed.sheet.content().split("\n\n")
        assert "<marco" not in ed.sheet.content()
        assert lines[2] == "<center>Hola <i>mundo</i>" and lines[3] == "<center>Segunda línea", lines
        ed.sheet.undo()
        assert "<marco carta centro simple>Hola <i>mundo</i>" in ed.sheet.content()
        ed.sheet.redo()
        assert "<marco" not in ed.sheet.content()
    finally:
        ed.win.done(0)
        window.close()


def test_frame_dialog_dark_preview_and_mixed_alignment():
    """Con tema oscuro la vista previa usa fondo oscuro; un recuadro con alineaciones mezcladas abre sin chip marcado
    y conserva la alineación de cada párrafo mientras el usuario no elija una."""
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    root, window, ed = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Izquierda.", align="frame:nota"),
        B("p", 1, "Derecha.", align="frame-right:nota"),
    ], [0], dark=True)
    try:
        ed.sheet.setTextCursor(QTextCursor(_block_with(ed.sheet.document(), "Izquierda")))
        root.update()

        def drive_mixed():
            dlg = ed.frame_window
            assert dlg.parts["preview"].dark is True
            assert theme.colors(True)["sheet"] in dlg.parts["preview"].styleSheet()
            assert dlg.parts["aligns"].checkedId() == -1  # alineaciones mezcladas: ninguno marcado
            dlg.parts["border"].setCurrentText("Sin borde")
            dlg.parts["ok"].click()

        QTimer.singleShot(0, drive_mixed)
        ed.frame_dialog()
        lines = ed.sheet.content().split("\n\n")
        assert lines[1] == "<marco nota sin-borde>Izquierda.", lines
        assert lines[2] == "<marco nota derecha sin-borde>Derecha.", lines
    finally:
        ed.win.done(0)
        window.close()


def test_frame_to_table_and_table_to_frame_formats_and_undo():
    """frame_to_table detecta clave-valor (con unir-2), «|» (3 columnas y relleno) y prosa (1 columna), conservando
    estilo juego e <i>; table_to_frame une 2 columnas con «: » y 3+ con « | »; todo en un solo undo/redo."""
    from PySide6.QtGui import QTextCursor

    # 1. Recuadro clave-valor de tipo juego -> tabla 2 columnas estilo juego, línea sin clave unida, <i> conservada
    kv_lines = [
        (0, "Antes."),
        (1, "<marco juego>Nombre: Kaito"),
        (2, "<marco juego>Nivel: 12"),
        (3, "<marco juego>◆ Equipo"),
        (4, "<marco juego>Habilidad: <i>Espada</i>"),
        (5, "Después."),
    ]
    sheet = visual_sheet(kv_lines)
    sheet.setTextCursor(QTextCursor(_block_with(sheet.document(), "Nivel: 12")))
    sheet.frame_to_table()
    converted = sheet.content().split("\n\n")
    assert converted == [
        "Antes.",
        "<tabla juego>Nombre | Kaito",
        "<tabla juego>Nivel | 12",
        "<tabla unir-2 juego>◆ Equipo",
        "<tabla juego>Habilidad | <i>Espada</i>",
        "Después.",
    ], converted
    assert sheet.textCursor().block().text() == "Nombre"
    # Un solo undo devuelve el recuadro exacto y redo vuelve a la tabla
    sheet.undo()
    assert sheet.content().split("\n\n") == [t for _, t in kv_lines], sheet.content()
    sheet.redo()
    assert sheet.content().split("\n\n") == converted, sheet.content()

    # 2. Tabla 2 columnas estilo juego -> recuadro <marco juego> con «: » y un solo undo/redo
    sheet.setTextCursor(QTextCursor(_block_with(sheet.document(), "Nivel")))  # rehacer deja el cursor tras la tabla
    sheet.table_to_frame()
    back = sheet.content().split("\n\n")
    assert back == [
        "Antes.",
        "<marco juego>Nombre: Kaito",
        "<marco juego>Nivel: 12",
        "<marco juego>◆ Equipo",
        "<marco juego>Habilidad: <i>Espada</i>",
        "Después.",
    ], back
    assert sheet.textCursor().block().text() == "Nombre: Kaito"
    sheet.undo()
    assert sheet.content().split("\n\n") == converted, sheet.content()
    sheet.redo()
    assert sheet.content().split("\n\n") == back, sheet.content()

    # 3. Recuadro con « | » -> tabla de 3 columnas (fila sin «|» unida a 3 y fila corta rellena)
    pipe_sheet = visual_sheet([
        (0, "<marco>Objeto | Cant. | Efecto"),
        (1, "<marco>Poción | 3 | Cura"),
        (2, "<marco>Sin separador"),
        (3, "<marco>Espada | 1"),
    ])
    pipe_sheet.setTextCursor(QTextCursor(pipe_sheet.document().firstBlock()))
    pipe_sheet.frame_to_table()
    pipe_tbl = pipe_sheet.content().split("\n\n")
    assert pipe_tbl == [
        "<tabla>Objeto | Cant. | Efecto",
        "<tabla>Poción | 3 | Cura",
        "<tabla unir-3>Sin separador",
        "<tabla>Espada | 1 | ",
    ], pipe_tbl
    # Y tabla de 3 columnas -> recuadro unido con « | »
    pipe_sheet.table_to_frame()
    assert pipe_sheet.content().split("\n\n") == [
        "<marco>Objeto | Cant. | Efecto",
        "<marco>Poción | 3 | Cura",
        "<marco>Sin separador",
        "<marco>Espada | 1",
    ], pipe_sheet.content()

    # 4. Recuadro de prosa (con https: dentro de <a> que no cuenta como clave-valor) -> 1 columna
    prose_sheet = visual_sheet([
        (0, '<marco>Visita <a href="https://ejemplo.com">la web</a> pronto.'),
        (1, "<marco>Segundo párrafo de texto corrido."),
    ])
    prose_sheet.setTextCursor(QTextCursor(prose_sheet.document().firstBlock()))
    prose_sheet.frame_to_table()
    assert prose_sheet.content().split("\n\n") == [
        '<tabla>Visita <a href="https://ejemplo.com">la web</a> pronto.',
        "<tabla>Segundo párrafo de texto corrido.",
    ], prose_sheet.content()


def test_frame_table_conversion_ribbon_context_menu_and_epub():
    """Botones de cinta y menús contextuales convierten entre recuadro y tabla cambiando la pestaña contextual,
    y el libro aceptado se exporta en un EPUB válido (check_epub == [])."""
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    root, window, ed = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Antes."),
        B("p", 1, "Nombre: Kaito", align="frame:juego"),
        B("p", 1, "Nivel: 12", align="frame:juego"),
        B("p", 1, "Habilidad: <i>Espada</i>", align="frame:juego"),
        B("p", 1, "Después."),
    ], [0])
    try:
        tabs = ed.ribbon_tabs
        cur = QTextCursor(_block_with(ed.sheet.document(), "Nombre: Kaito"))
        ed.sheet.setTextCursor(cur)
        root.update()
        assert tabs.isTabVisible(ed.frame_tab) and not tabs.isTabVisible(ed.table_tab)

        # Menú contextual de recuadro incluye «Convertir a tabla»
        fmenu = ed.mark_menu(ed.sheet.cursorRect(cur).center())
        fsub = {a.text(): a for a in {a.text(): a for a in fmenu.actions()}["Recuadro"].menu().actions() if a.text()}
        assert "Convertir a tabla" in fsub, list(fsub)

        # Botón de cinta «Convertir a tabla»: convierte y cambia la pestaña contextual a «Tabla»
        ed.frame_to_table_btn.click()
        root.update()
        assert tabs.isTabVisible(ed.table_tab) and not tabs.isTabVisible(ed.frame_tab)
        assert "<tabla juego>Habilidad | <i>Espada</i>" in ed.sheet.content()

        # Menú contextual de tabla incluye «Convertir a recuadro» y convierte de vuelta cambiando la pestaña
        tcur = ed.sheet.textCursor()
        tmenu = ed.mark_menu(ed.sheet.cursorRect(tcur).center())
        tsub = {a.text(): a for a in {a.text(): a for a in tmenu.actions()}["Tabla"].menu().actions() if a.text()}
        assert "Convertir a recuadro" in tsub, list(tsub)
        tsub["Convertir a recuadro"].trigger()
        root.update()
        assert tabs.isTabVisible(ed.frame_tab) and not tabs.isTabVisible(ed.table_tab)
        assert "<marco juego>Habilidad: <i>Espada</i>" in ed.sheet.content()

        # Convertir de nuevo por menú contextual de recuadro, aceptar y generar EPUB válido
        cur2 = ed.sheet.textCursor()
        fmenu2 = ed.mark_menu(ed.sheet.cursorRect(cur2).center())
        fsub2 = {a.text(): a for a in {a.text(): a for a in fmenu2.actions()}["Recuadro"].menu().actions() if a.text()}
        fsub2["Convertir a tabla"].trigger()
        root.update()
        assert tabs.isTabVisible(ed.table_tab)
        ed.save()
        out = TMP / f"conv-marco-tabla-{time_ns()}.epub"
        convert.write_epub(window.book, [(0, "Capítulo 1")], out)
        sec = epub_file(out, "OEBPS/sec001.xhtml")
        assert '<table class="tabla juego">' in sec and "<td><i>Espada</i></td>" in sec, sec
        assert convert.check_epub(out) == []
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_frame_dialog_bold_lines_unchanged_apply_and_menu_on_clicked_frame():
    """N sobre dos líneas cierra la etiqueta en cada una; «Aplicar» sin cambios no añade un paso de deshacer; el menú
    contextual convierte el recuadro del clic aunque la selección acabe en otro."""
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    root, window, ed = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Querida Ana:", align="frame:carta"),
        B("p", 1, "NT: un juego de palabras.", align="frame:nota"),
    ], [0])
    try:
        doc = ed.sheet.document()
        ed.sheet.setTextCursor(QTextCursor(_block_with(doc, "Querida")))
        root.update()
        steps = doc.availableUndoSteps()

        def drive_same():
            dlg = ed.frame_window
            text = dlg.parts["text"]
            text.setPlainText("Uno\nDos")
            text.selectAll()
            dlg.parts["bold"]()
            assert text.toPlainText() == "Uno\nDos", text.toPlainText()
            assert dlg.parts["read"]() == ["<b>Uno</b>", "<b>Dos</b>"], dlg.parts["read"]()
            text.selectAll()
            dlg.parts["bold"]()
            assert dlg.parts["read"]() == ["Uno", "Dos"], dlg.parts["read"]()
            text.setPlainText("Querida Ana:")
            dlg.parts["ok"].click()

        QTimer.singleShot(0, drive_same)
        ed.frame_dialog()
        assert doc.availableUndoSteps() == steps

        # Selección de la carta a la nota, clic derecho en la carta: se convierte la carta
        cur = QTextCursor(_block_with(doc, "Querida"))
        here = QTextCursor(cur)
        cur.setPosition(_block_with(doc, "NT:").position() + 3, QTextCursor.MoveMode.KeepAnchor)
        ed.sheet.setTextCursor(cur)
        root.update()
        menu = ed.mark_menu(ed.sheet.cursorRect(here).center())
        sub = {a.text(): a for a in {a.text(): a for a in menu.actions()}["Recuadro"].menu().actions() if a.text()}
        sub["Convertir a tabla"].trigger()
        root.update()
        lines = ed.sheet.content().split("\n\n")
        assert lines[1].startswith("<tabla") and lines[2] == "<marco nota>NT: un juego de palabras.", lines
    finally:
        ed.win.done(0)
        window.close()


def test_websheet_exit_frame_leaves_cursor_in_new_empty_paragraph():
    """«Salir del recuadro» con el cursor en la hoja web: el párrafo vacío sale en la web, justo bajo el recuadro y con
    el cursor dentro (pasado por la hoja de Qt, la web no pintaba el vacío y el cursor caía en el de debajo)."""
    import pymupdf

    B = convert.Block
    with with_chromium():
        root, window = visible_window()
        try:
            doc = pymupdf.open()
            add_page(doc, 1, [(72, 100, "Pagina", 11, "helv")])
            window.pdf = TMP / f"salir-web-{time_ns()}.pdf"
            doc.save(window.pdf)
            window.show_book(convert.Book("Libro", "", b"", [
                B("heading", 1, "Capítulo 1"), B("p", 1, "Nombre: Kaito", align="frame:juego"),
                B("p", 1, "Nivel: 12", align="frame-center:juego"), B("p", 1, "Después.")], [0]))
            ed = web_editor(window, 0)
            js(ed.web, "(function(){var p=document.querySelector('#lnc-sheet p.marco');var r=document.createRange();"
                       "r.selectNodeContents(p);r.collapse(true);var s=getSelection();s.removeAllRanges();"
                       "s.addRange(r);return 1})()")
            ed.exit_frame()
            where = "(function(){var n=getSelection().anchorNode;var b=(n.nodeType===1?n:n.parentNode).closest('p');" \
                    "return [b.className, b.textContent, b.previousElementSibling.textContent," \
                    "b.nextElementSibling.textContent].join('|')})()"
            wait_for(lambda: (js(ed.web, where) or "").startswith("|"), 5)
            found = js(ed.web, where)
            ed.win.done(0)
        finally:
            window.close()
    assert found == "||Nivel: 12|Después.", found


def test_frame_dialog_wraps_selection_colors_and_global_palette():
    """Con párrafos normales seleccionados, «Recuadro…» los trae y «Aplicar» los mete en el recuadro (no inserta otro
    debajo); vacío no deja insertar; los colores elegidos van a la marca y a la paleta guardada de la app, que el
    siguiente diálogo ofrece primero."""
    import json

    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QTextCursor

    from lnc.editor.texteditor import frames
    from lnc.util import sidefiles

    B = convert.Block
    root, window, ed = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Antes."),
        B("p", 1, "Querido amigo:"),
        B("p", 1, "Atentamente, Elena", align="right"),
        B("p", 1, "Después."),
    ], [0])
    try:
        doc = ed.sheet.document()
        before = ed.sheet.content()
        cur = QTextCursor(_block_with(doc, "Querido"))
        cur.setPosition(_block_with(doc, "Después").position(), QTextCursor.MoveMode.KeepAnchor)  # hasta su inicio
        ed.sheet.setTextCursor(cur)
        root.update()

        def drive_wrap():
            dlg = ed.frame_window
            assert dlg.parts["ok"].text() == "Aplicar"
            assert dlg.parts["text"].toPlainText() == "Querido amigo:\nAtentamente, Elena"
            assert not any(b.isChecked() for b in dlg.parts["aligns"].buttons())  # alineaciones mezcladas
            dlg.parts["text"].setPlainText("  ")
            assert not dlg.parts["ok"].isEnabled()
            dlg.parts["text"].setPlainText("Querido amigo:\nAtentamente, Elena")
            assert dlg.parts["ok"].isEnabled()
            dlg.parts["kind"].setCurrentIndex(dlg.parts["kind"].findData("carta"))
            dlg.parts["pick"]("fondo", "#FFEEDD")
            dlg.parts["pick"]("texto", "#112233")
            dlg.parts["pick"]("texto", None)  # «Del tipo»: sin color propio
            dlg.parts["pick"]("borde", "#aa0000")
            dlg.parts["render"]()
            preview_lines = dlg.parts["preview"].content().split("\n\n")
            assert "<marco carta fondo-ffeedd borde-aa0000>Querido amigo:" in preview_lines, preview_lines
            dlg.parts["ok"].click()

        QTimer.singleShot(0, drive_wrap)
        ed.frame_dialog()
        lines = ed.sheet.content().split("\n\n")
        assert lines[1:5] == ["Antes.", "<marco carta fondo-ffeedd borde-aa0000>Querido amigo:",
                              "<marco carta derecha fondo-ffeedd borde-aa0000>Atentamente, Elena", "Después."], lines
        last = _block_with(doc, "Atentamente")
        assert last.blockFormat().bottomMargin() > last.next().blockFormat().topMargin()
        wrapped = ed.sheet.content()
        ed.sheet.undo()  # un solo paso
        assert ed.sheet.content() == before
        ed.sheet.redo()
        assert ed.sheet.content() == wrapped

        # Paleta de la app (sidefiles.SETTINGS): el último elegido primero, sin repetir
        assert ed.app.settings[frames.PALETTE_KEY] == ["#aa0000", "#112233", "#ffeedd"]
        assert json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8"))[frames.PALETTE_KEY][0] == "#aa0000"

        # El recuadro ya hecho: sus colores en los botones; la paleta guardada abre el menú de cada color
        ed.sheet.setTextCursor(QTextCursor(_block_with(doc, "Querido")))

        def drive_edit():
            dlg = ed.frame_window
            assert "#ffeedd" in dlg.parts["colors"]["fondo"].toolTip()
            menu = dlg.parts["color_menu"]("brillo")
            tips = [w.toolTip() for w in menu.findChildren(frames.QToolButton)]
            assert tips[:3] == ["#aa0000 (guardado)", "#112233 (guardado)", "#ffeedd (guardado)"], tips
            assert "Más colores…" in [a.text() for a in menu.actions()]
            menu.close()
            dlg.parts["cancel"].click()

        QTimer.singleShot(0, drive_edit)
        ed.frame_dialog()
        assert ed.sheet.content() == wrapped
    finally:
        ed.win.done(0)
        window.close()


def test_frame_dialog_rich_editor_hides_html_preserves_colors_and_breaks():
    """«Editar recuadro» nunca enseña etiquetas HTML (<span, <i>, <b>, <br/>) en el cuadro de contenido, conserva
    colores/cursiva/negrita/saltos al editar y asegura contraste legible en tema oscuro."""
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QColor, QTextCursor

    from lnc.editor.texteditor import rich_inline

    B = convert.Block
    letter = (
        '<span style="color: #3a3226"><i>Estimado archivista:</i></span><br/>'
        '<span style="color: #3a3226"><i>Guarda el sello de plata.</i></span><br/>'
        '<span style="color: #5c4426"><i><b>— Elena de Valdoria</b></i></span>'
    )
    root, window, ed = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, letter, align="frame-right"),
    ], [0], dark=True)
    try:
        ed.sheet.setTextCursor(QTextCursor(_block_with(ed.sheet.document(), "Estimado")))
        root.update()
        seen = {}

        def drive():
            dlg = ed.frame_window
            try:
                te = dlg.parts["text"]
                plain = te.toPlainText()
                seen["plain"] = plain
                # Sin código HTML visible en el cuadro de edición
                for tag in ("<span", "<i>", "</i>", "<b>", "</b>", "<br"):
                    assert tag not in plain, plain
                assert "Estimado archivista:" in plain and "— Elena de Valdoria" in plain, plain
                # En tema oscuro, el texto oscuro (#3a3226) se aclara visualmente para leerse bien
                first_cf = te.document().firstBlock().begin().fragment().charFormat()
                bg_c = QColor(theme.colors(True)["base"])
                seen["contrast"] = rich_inline._contrast_ratio(first_cf.foreground().color(), bg_c)
                assert seen["contrast"] >= 3.0, seen["contrast"]
                # Editar texto dentro del bloque conserva color, cursiva, negrita y <br/>
                cur = te.textCursor()
                pos = plain.index("plata")
                cur.setPosition(pos)
                cur.setPosition(pos + len("plata"), QTextCursor.MoveMode.KeepAnchor)
                cur.insertText("oro")
                dlg.parts["ok"].click()
            except Exception as exc:
                seen["err"] = exc
                dlg.reject()

        QTimer.singleShot(0, drive)
        ed.frame_dialog()
        assert "err" not in seen, seen.get("err")
        out_line = ed.sheet.content().split("\n\n")[1]
        assert out_line.startswith("<marco derecha>"), out_line
        assert 'color: #3a3226' in out_line and 'color: #5c4426' in out_line, out_line
        assert "<i>Guarda el sello de oro.</i>" in out_line, out_line
        assert "<br/>" in out_line and "<b>— Elena de Valdoria</b>" in out_line, out_line
    finally:
        ed.win.done(0)
        window.close()
