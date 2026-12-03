"""Pruebas de «Copiar formato» (brocha y atajos) y «Fragmentos» de la serie en el editor."""

import json
import os

from lnc.motor import convert
from tests.helpers import editor_dump, editor_on, make_novel, time_ns, visible_window

TMP = None


def _series_folder():
    folder = TMP / f"serie-frag-{time_ns()}"
    folder.mkdir()
    for n in (1, 2):
        make_novel().replace(folder / f"Mi Serie - Volumen 0{n}.pdf")
    return folder


def _select_block(sheet, number):
    from PySide6.QtGui import QTextCursor

    block = sheet.document().findBlockByNumber(number)
    cursor = sheet.textCursor()
    cursor.setPosition(block.position())
    cursor.setPosition(block.position() + block.length() - 1, QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(cursor)
    return block


def _select_blocks(sheet, first_num, last_num):
    from PySide6.QtGui import QTextCursor

    first = sheet.document().findBlockByNumber(first_num)
    last = sheet.document().findBlockByNumber(last_num)
    cursor = sheet.textCursor()
    cursor.setPosition(first.position())
    cursor.setPosition(last.position() + last.length() - 1, QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(cursor)


def test_format_painter_copy_paste_char_and_paragraph_single_undo():
    """Copiar formato de un párrafo en cursiva centrado (Ctrl+Mayús+C) y pegarlo sobre otro (Ctrl+Mayús+V) lo deja
    igual, un solo Ctrl+Z lo deshace entero, y sin selección solo aplica el formato de párrafo."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    B = convert.Block
    root, window, ed = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "<i>Hola mundo.</i>", align="center"),
        B("p", 1, "Otro texto."),
        B("p", 1, "Tercer párrafo."),
    ], [0])
    try:
        ed.win.show()
        root.update()
        # Cursor al principio del párrafo centrado en cursiva
        b1 = ed.sheet.document().findBlockByNumber(1)
        cur = ed.sheet.textCursor()
        cur.setPosition(b1.position())
        ed.sheet.setTextCursor(cur)

        QTest.keyClick(ed.sheet, Qt.Key.Key_C,
                       Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        copied_note = ed.note.text()

        # Con selección: copia formato de carácter y de párrafo
        _select_block(ed.sheet, 2)
        QTest.keyClick(ed.sheet, Qt.Key.Key_V,
                       Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        applied_note = ed.note.text()
        after_paste = editor_dump(ed)

        # Un solo deshacer revierte ambos (centrado y cursiva)
        ed.do("undo")
        after_undo = editor_dump(ed)

        # Sin selección: solo formato de párrafo (centrado, sin cursiva)
        b3 = ed.sheet.document().findBlockByNumber(3)
        cur = ed.sheet.textCursor()
        cur.setPosition(b3.position() + 2)
        ed.sheet.setTextCursor(cur)
        QTest.keyClick(ed.sheet, Qt.Key.Key_V,
                       Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
        para_only = editor_dump(ed)
    finally:
        ed.win.done(0)
        window.close()

    assert copied_note == "Formato copiado", copied_note
    assert applied_note == "Formato aplicado · Ctrl+Z para deshacer", applied_note
    assert "<center><i>Otro texto.</i>" in after_paste, after_paste
    assert "<center><i>Otro texto.</i>" not in after_undo and "Otro texto." in after_undo, after_undo
    assert "<center>Tercer párrafo." in para_only and "<i>Tercer" not in para_only, para_only


def test_format_painter_opening_frame_heading_and_inline_styles():
    """Copiar formato conserva etiqueta opening/sangría, recuadros, títulos y color/tamaño, todo en un deshacer."""
    from PySide6.QtGui import QColor

    B = convert.Block
    root, window, ed = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Con color.", opening='<p class="nota" style="text-indent: 0">'),
        B("p", 1, "En recuadro.", align="frame"),
        B("p", 1, "Destino uno."),
        B("p", 1, "Destino dos."),
        B("p", 1, "Destino tres."),
    ], [0])
    try:
        # 1. Opening + color + tamaño
        _select_block(ed.sheet, 1)
        ed.sheet.set_color(QColor("#c62828"))
        ed.sheet.grow_font(1)
        fmt_open = ed.sheet.copy_format()
        _select_block(ed.sheet, 3)
        ed.sheet.paste_format(fmt_open)
        dumped_open = editor_dump(ed)
        ed.sheet.undo()
        undone_open = editor_dump(ed)

        # 2. Recuadro
        _select_block(ed.sheet, 2)
        fmt_frame = ed.sheet.copy_format()
        _select_block(ed.sheet, 4)
        ed.sheet.paste_format(fmt_frame)
        dumped_frame = editor_dump(ed)
        ed.sheet.undo()
        undone_frame = editor_dump(ed)

        # 3. Título
        _select_block(ed.sheet, 0)
        fmt_head = ed.sheet.copy_format()
        _select_block(ed.sheet, 5)
        ed.sheet.paste_format(fmt_head)
        dumped_head = editor_dump(ed)
        ed.sheet.undo()
        undone_head = editor_dump(ed)
    finally:
        ed.win.done(0)
        window.close()

    assert '<p class="nota" style="text-indent: 0"><span style="color: #c62828; font-size: 1.2em">Destino uno.</span>' in dumped_open, dumped_open
    assert "\n\nDestino uno.\n\n" in undone_open, undone_open
    assert "<marco>Destino dos." in dumped_frame, dumped_frame
    assert "\n\nDestino dos.\n\n" in undone_frame, undone_frame
    assert "# Destino tres." in dumped_head, dumped_head
    assert undone_head.endswith("Destino tres."), undone_head


def test_format_painter_brush_once_and_locked_until_escape():
    """Clic en «Copiar formato» arma la brocha para una sola aplicación; doble clic la deja fija para varias hasta
    Esc (sin cerrar el editor)."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    B = convert.Block
    root, window, ed = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "<i>Origen.</i>", align="center"),
        B("p", 1, "Primero."),
        B("p", 1, "Segundo."),
        B("p", 1, "Tercero."),
    ], [0])
    try:
        ed.win.show()
        root.update()
        # Clic único en la brocha desde el párrafo 1
        _select_block(ed.sheet, 1)
        QTest.mouseClick(ed.format_painter_btn, Qt.MouseButton.LeftButton)
        root.update()
        armed_once = (ed.painter_mode, ed.format_painter_btn.isChecked(),
                      ed.sheet.viewport().cursor().shape())

        # Elegir párrafo 2 y soltar el ratón en la hoja: aplica y desarma la brocha
        _select_block(ed.sheet, 2)
        QTest.mouseRelease(ed.sheet.viewport(), Qt.MouseButton.LeftButton)
        root.update()
        after_once = (ed.painter_mode, ed.format_painter_btn.isChecked(),
                      ed.sheet.viewport().cursor().shape(), editor_dump(ed))

        # Doble clic en la brocha desde el párrafo 1: queda fija
        _select_block(ed.sheet, 1)
        QTest.mouseDClick(ed.format_painter_btn, Qt.MouseButton.LeftButton)
        root.update()
        armed_locked = (ed.painter_mode, ed.format_painter_btn.isChecked())

        # Aplica a párrafo 3 y sigue armada
        _select_block(ed.sheet, 3)
        QTest.mouseRelease(ed.sheet.viewport(), Qt.MouseButton.LeftButton)
        still_locked = ed.painter_mode

        # Aplica a párrafo 4 y sigue armada
        _select_block(ed.sheet, 4)
        QTest.mouseRelease(ed.sheet.viewport(), Qt.MouseButton.LeftButton)
        after_locked = (ed.painter_mode, editor_dump(ed))

        # Esc desarma la brocha sin cerrar el editor
        QTest.keyClick(ed.win, Qt.Key.Key_Escape)
        root.update()
        after_esc = (ed.painter_mode, ed.format_painter_btn.isChecked(), ed.win.isVisible())
    finally:
        ed.win.done(0)
        window.close()

    assert armed_once == ("once", True, Qt.CursorShape.PointingHandCursor), armed_once
    assert after_once[:3] == (None, False, Qt.CursorShape.IBeamCursor), after_once[:3]
    assert "<center><i>Primero.</i>" in after_once[3], after_once[3]
    assert armed_locked == ("locked", True), armed_locked
    assert still_locked == "locked", still_locked
    assert after_locked[0] == "locked", after_locked[0]
    assert "<center><i>Segundo.</i>" in after_locked[1], after_locked[1]
    assert "<center><i>Tercero.</i>" in after_locked[1], after_locked[1]
    assert after_esc == (None, False, True), after_esc


def test_snippets_save_insert_and_single_undo():
    """Guardar una selección de 2 párrafos (un título «# …» y un recuadro) como fragmento e insertarlo desde
    Insertar → Fragmentos da las mismas líneas en dump, en un solo paso de deshacer."""
    from lnc.qt import qtk

    B = convert.Block
    root, window, ed = editor_on([
        B("heading", 1, "Ficha"),
        B("p", 1, "<i>Nivel 1</i>", align="frame"),
        B("p", 1, "Final del capítulo."),
    ], [0])
    saved_ask = qtk.ask_line
    try:
        # Sin fragmentos: entrada informativa deshabilitada
        ed.snippets_menu.aboutToShow.emit()
        empty_actions = [(a.text(), a.isEnabled()) for a in ed.snippets_menu.actions() if not a.isSeparator()]

        # Guardar los dos primeros párrafos como fragmento
        _select_blocks(ed.sheet, 0, 1)
        qtk.ask_line = lambda *a, **kw: "Plantilla estado"
        ed.save_snippet_dialog()
        stored = list(window.snippets)

        # Rellenar el menú e insertar tras el último párrafo
        ed.snippets_menu.aboutToShow.emit()
        insert_action = next(a for a in ed.snippets_menu.actions() if a.text() == "Plantilla estado")
        b_last = ed.sheet.document().findBlockByNumber(2)
        cur = ed.sheet.textCursor()
        cur.setPosition(b_last.position() + 3)
        ed.sheet.setTextCursor(cur)
        insert_action.trigger()
        after_insert = editor_dump(ed)

        # Un solo deshacer quita los dos párrafos insertados
        ed.do("undo")
        after_undo = editor_dump(ed)
    finally:
        qtk.ask_line = saved_ask
        ed.win.done(0)
        window.close()

    assert ("Sin fragmentos: elige texto y guárdalo", False) in empty_actions, empty_actions
    assert stored == [{"name": "Plantilla estado", "lines": ["# Ficha", "<marco><i>Nivel 1</i>"]}], stored
    assert after_insert == "# Ficha\n\n<marco><i>Nivel 1</i>\n\nFinal del capítulo.\n\n# Ficha\n\n<marco><i>Nivel 1</i>", after_insert
    assert after_undo == "# Ficha\n\n<marco><i>Nivel 1</i>\n\nFinal del capítulo.", after_undo


def test_snippets_manage_dialog_rename_reorder_delete():
    """«Administrar fragmentos…» permite subir, bajar, renombrar y borrar fragmentos y actualiza el menú."""
    from lnc.qt import qtk

    B = convert.Block
    root, window, ed = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Texto.")], [0])
    try:
        window.snippets = [
            {"name": "Primero", "lines": ["Línea uno."]},
            {"name": "Segundo", "lines": ["Línea dos."]},
        ]
        seen = {}

        def drive():
            win = ed.snippets_window
            parts = win.parts
            parts["list"].setCurrentRow(1)
            parts["move"](-1)  # Segundo sube a 0
            seen["up"] = [s["name"] for s in window.snippets]
            parts["move"](1)   # vuelve a 1
            seen["down"] = [s["name"] for s in window.snippets]
            parts["list"].setCurrentRow(0)
            parts["rename_fn"]("Cabecera")
            seen["renamed"] = [s["name"] for s in window.snippets]
            parts["list"].setCurrentRow(1)
            parts["delete_fn"]()
            seen["deleted"] = [s["name"] for s in window.snippets]
            win.accept()

        qtk.after(0, drive)
        ed.manage_snippets_dialog()
        ed.snippets_menu.aboutToShow.emit()
        menu_names = [a.text() for a in ed.snippets_menu.actions() if not a.isSeparator()]
    finally:
        ed.win.done(0)
        window.close()

    assert seen["up"] == ["Segundo", "Primero"], seen
    assert seen["down"] == ["Primero", "Segundo"], seen
    assert seen["renamed"] == ["Cabecera", "Segundo"], seen
    assert seen["deleted"] == ["Cabecera"], seen
    assert "Cabecera" in menu_names and "Segundo" not in menu_names, menu_names


def test_snippets_saved_in_review_and_inherited_across_series():
    """Los fragmentos se guardan en la revisión, filtran entradas inválidas al leer y los heredan otros tomos de la
    serie (incluso los que ya tenían revisión sin fragmentos); Versiones los muestra como «Fragmentos»."""
    from lnc.ventana import versions

    folder = _series_folder()
    sample = [{"name": "Ficha", "lines": ["# Estado", "<marco>HP: 100</marco>"]}]
    for n, (name, snippets) in enumerate((("Mi Serie - Volumen 01 (LNC)", sample),
                                          ("Mi Serie - Volumen 01", []))):
        path = folder / f"{name}.lnepub.json"
        path.write_text(json.dumps({"series": "Mi Serie", "snippets": snippets}), encoding="utf-8")
        os.utime(path, (1_700_000_000 + n, 1_700_000_000 + n))

    # Tomo 2 hereda los fragmentos tanto nuevo como con revisión previa sin fragmentos
    got = []
    for opened_before in (False, True):
        root, window = visible_window()
        window.pdf = folder / "Mi Serie - Volumen 02.pdf"
        window.show_book(convert.analyze(window.pdf))
        got.append(list(window.snippets))
        if not opened_before:
            window.snippets = []  # guarda revisión del tomo 2 sin fragmentos
        window.close()

    # Guardar fragmentos propios en tomo 2, releerlos y validar limpieza de entradas rotas
    root, window = visible_window()
    window.pdf = folder / "Mi Serie - Volumen 02.pdf"
    window.show_book(convert.analyze(window.pdf))
    own_snippets = [{"name": "Nota", "lines": ["<center>Fin del tomo"]}]
    window.snippets = own_snippets
    saved_state = window.review_state()
    window.close()

    root, window = visible_window()
    window.pdf = folder / "Mi Serie - Volumen 02.pdf"
    window.show_book(convert.analyze(window.pdf))
    reloaded = list(window.snippets)
    window.apply_state({"snippets": [
        {"name": "Válido", "lines": ["Hola.", 123, ""]},
        {"name": "", "lines": ["Sin nombre."]},
        {"name": "Sin líneas", "lines": []},
        "no-es-dict",
    ]})
    validated = list(window.snippets)
    window.close()

    diff_text = "".join(t for t, _ in versions.compare({"snippets": []}, {"snippets": sample}, [], []))
    assert got == [sample, sample], got
    assert saved_state["snippets"] == own_snippets, saved_state["snippets"]
    assert reloaded == own_snippets, reloaded
    assert validated == [{"name": "Válido", "lines": ["Hola."]}], validated
    assert versions.FIELD_LABELS["snippets"] == "Fragmentos" and "Fragmentos:" in diff_text, diff_text
