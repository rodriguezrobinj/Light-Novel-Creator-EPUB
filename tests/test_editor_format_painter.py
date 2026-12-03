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
    serie; la revisión más reciente gana aunque tenga snippets: [] (borrado explícito), y una lista más reciente con
    solo entradas inválidas se descarta antes de elegir. Versiones los muestra como «Fragmentos»."""
    from lnc.ventana import versions

    folder = _series_folder()
    sample = [{"name": "Ficha", "lines": ["# Estado", "<marco>HP: 100"]}]
    # Tomo 1 (antiguo) tiene sample; otra revisión más reciente con solo entradas inválidas debe descartarse
    for n, (name, data) in enumerate((
            ("Mi Serie - Volumen 01 (LNC)", {"series": "Mi Serie", "snippets": sample}),
            ("Mi Serie - Volumen 01", {"series": "Mi Serie", "snippets": ["basura", {"name": "", "lines": []}]}))):
        path = folder / f"{name}.lnepub.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        os.utime(path, (1_700_000_000 + n, 1_700_000_000 + n))

    # Tomo 2 hereda sample ignorando la revisión más reciente con solo entradas inválidas
    got = []
    for opened_before in (False, True):
        root, window = visible_window()
        window.pdf = folder / "Mi Serie - Volumen 02.pdf"
        window.show_book(convert.analyze(window.pdf))
        got.append(list(window.snippets))
        if not opened_before:
            window.snippets = []  # guarda revisión del tomo 2 sin fragmentos
        window.close()

    # Una revisión más reciente con snippets: [] explícito (borrados por el usuario) gana a una antigua con datos
    deleted_folder = _series_folder()
    for n, (name, snippets) in enumerate((("Mi Serie - Volumen 01 (LNC)", sample),
                                          ("Mi Serie - Volumen 01", []))):
        path = deleted_folder / f"{name}.lnepub.json"
        path.write_text(json.dumps({"series": "Mi Serie", "snippets": snippets}), encoding="utf-8")
        os.utime(path, (1_700_000_100 + n, 1_700_000_100 + n))
    root, window = visible_window()
    window.pdf = deleted_folder / "Mi Serie - Volumen 02.pdf"
    window.show_book(convert.analyze(window.pdf))
    after_explicit_clear = list(window.snippets)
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
    assert after_explicit_clear == [], after_explicit_clear
    assert saved_state["snippets"] == own_snippets, saved_state["snippets"]
    assert reloaded == own_snippets, reloaded
    assert validated == [{"name": "Válido", "lines": ["Hola."]}], validated
    assert versions.FIELD_LABELS["snippets"] == "Fragmentos" and "Fragmentos:" in diff_text, diff_text


def test_snippets_strip_illustrations_and_warn():
    """Al guardar un fragmento se quitan las líneas y marcas de ilustración/separador del tomo y se avisa al usuario."""
    from lnc.qt import qtk
    from tests.helpers import jpeg

    B = convert.Block
    root, window, ed = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("image", 1, image=jpeg(20, 30)),
        B("p", 1, "Texto con [Separador 1] dentro."),
    ], [0])
    saved_ask = qtk.ask_line
    asked = []
    try:
        # 1. Solo la ilustración seleccionada: no pide nombre ni guarda, y avisa
        _select_block(ed.sheet, 1)
        qtk.ask_line = lambda *a, **kw: asked.append(a) or "No debería"
        ed.save_snippet_dialog()
        only_img_note = ed.note.text()
        only_img_snippets = list(window.snippets)

        # 2. Selección mixta (ilustración + párrafo con marca interna): guarda solo el texto limpio y avisa
        _select_blocks(ed.sheet, 1, 2)
        qtk.ask_line = lambda *a, **kw: "Limpio"
        ed.save_snippet_dialog()
        mixed_note = ed.note.text()
        mixed_snippets = list(window.snippets)
    finally:
        qtk.ask_line = saved_ask
        ed.win.done(0)
        window.close()

    assert not asked and not only_img_snippets, (asked, only_img_snippets)
    assert "Las ilustraciones no se guardan en los fragmentos" in only_img_note, only_img_note
    assert mixed_snippets == [{"name": "Limpio", "lines": ["Texto con  dentro."]}], mixed_snippets
    assert "Las ilustraciones no se guardan en los fragmentos" in mixed_note, mixed_note


def test_format_painter_preserves_target_id_and_never_copies_source_id():
    """paste_format nunca copia el id del opening de origen y conserva el id propio de cada párrafo destino."""
    B = convert.Block
    root, window, ed = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Origen.", opening='<p id="origen" class="nota">'),
        B("p", 1, "Destino con ancla.", opening='<p id="destino" class="vieja">'),
        B("p", 1, "Destino sin ancla."),
        B("p", 1, "Plano."),
        B("p", 1, "Ancla hacia plano.", opening='<p id="ancla" class="vieja">'),
    ], [0])
    try:
        _select_block(ed.sheet, 1)
        fmt = ed.sheet.copy_format()
        _select_block(ed.sheet, 2)
        ed.sheet.paste_format(fmt)
        _select_block(ed.sheet, 3)
        ed.sheet.paste_format(fmt)
        after_open = editor_dump(ed)

        # Pegar formato sin opening sobre un destino que tiene id propio: conserva su id sin la clase vieja
        _select_block(ed.sheet, 4)
        plain_fmt = ed.sheet.copy_format()
        _select_block(ed.sheet, 5)
        ed.sheet.paste_format(plain_fmt)
        after_plain = editor_dump(ed)
    finally:
        ed.win.done(0)
        window.close()

    assert 'id="origen"' not in fmt["opening"], fmt
    assert '<p class="nota" id="destino">Destino con ancla.' in after_open, after_open
    assert '<p class="nota">Destino sin ancla.' in after_open, after_open
    assert after_open.count('id="origen"') == 1, after_open
    assert '<p id="ancla">Ancla hacia plano.' in after_plain, after_plain


def test_format_painter_skips_scene_breaks_and_objects():
    """Una selección que cruza un separador escrito («* * *»), un [Separador N] o una ilustración no les aplica
    formato ni los vuelve título."""
    from tests.helpers import jpeg

    B = convert.Block
    root, window, ed = editor_on([
        B("heading", 1, "Título origen"),
        B("p", 1, "<i>Centrado.</i>", align="center"),
        B("p", 1, "Antes."),
        B("p", 1, "* * *"),
        B("break", 1, "* * *"),
        B("image", 1, image=jpeg(20, 30)),
        B("p", 1, "Después."),
    ], [0])
    try:
        # Copiar formato de título y pegar cruzando separador escrito, objeto separador e ilustración
        _select_block(ed.sheet, 0)
        head_fmt = ed.sheet.copy_format()
        _select_blocks(ed.sheet, 2, 6)
        ed.sheet.paste_format(head_fmt)
        after_head = editor_dump(ed)
        ed.sheet.undo()

        # Copiar cursiva centrada y pegar cruzando separador escrito, objeto separador e ilustración
        _select_block(ed.sheet, 1)
        ital_fmt = ed.sheet.copy_format()
        _select_blocks(ed.sheet, 2, 6)
        ed.sheet.paste_format(ital_fmt)
        after_ital = editor_dump(ed)
    finally:
        ed.win.done(0)
        window.close()

    assert "# Antes.\n\n* * *\n\n[Separador 4]\n\n[Ilustración 5]\n\n# Después." in after_head, after_head
    assert "<center><i>Antes.</i>\n\n* * *\n\n[Separador 4]\n\n[Ilustración 5]\n\n<center><i>Después.</i>" in after_ital, after_ital


def test_format_painter_preserves_ruby_markup():
    """Aplicar cursiva con la brocha sobre texto con furigana (<ruby>/<rt>/<rp>) conserva la estructura ruby."""
    B = convert.Block
    root, window, ed = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "<i>Cursiva.</i>"),
        B("p", 1, "<ruby>漢字<rp>(</rp><rt>かんじ</rt><rp>)</rp></ruby> y <ruby>base<rt>lectura</rt></ruby>."),
    ], [0])
    try:
        _select_block(ed.sheet, 1)
        fmt = ed.sheet.copy_format()
        _select_block(ed.sheet, 2)
        ed.sheet.paste_format(fmt)
        dumped = editor_dump(ed)
        ed.sheet.undo()
        undone = editor_dump(ed)
    finally:
        ed.win.done(0)
        window.close()

    assert "<ruby><i>漢字</i><rp>(</rp><rt>かんじ</rt><rp>)</rp></ruby>" in dumped, dumped
    assert "<ruby><i>base</i><rt>lectura</rt></ruby>" in dumped, dumped
    assert "<i>baselectura</i>" not in dumped, dumped
    assert "<ruby>漢字<rp>(</rp><rt>かんじ</rt><rp>)</rp></ruby> y <ruby>base<rt>lectura</rt></ruby>." in undone, undone


def test_insert_snippet_keeps_restore_and_avoids_relink_to_other_page():
    """Insertar un fragmento crea párrafos nuevos (sin SOURCE del vecino): el párrafo editado anterior conserva
    «Volver al original» y un fragmento idéntico a un párrafo borrado de otra página toma la página local, no aquella."""
    from lnc.editor import editor as ed_mod

    B = convert.Block
    root, window, ed = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Párrafo uno."),
        B("p", 2, "Párrafo dos."),
        B("p", 5, "Texto repetido."),
    ], [0])
    try:
        # Editar párrafo 1 (pág. 1) y borrar párrafo 3 (pág. 5)
        b1 = ed.sheet.document().findBlockByNumber(1)
        cur = ed.sheet.textCursor()
        cur.setPosition(b1.position() + b1.length() - 1)
        cur.insertText(" editado")

        b3 = ed.sheet.document().findBlockByNumber(3)
        cur = ed.sheet.textCursor()
        cur.setPosition(b3.previous().position() + b3.previous().length() - 1)
        cur.setPosition(b3.position() + b3.length() - 1, cur.MoveMode.KeepAnchor)
        cur.removeSelectedText()

        # Insertar un fragmento que contiene el mismo texto del párrafo borrado de pág. 5 tras el párrafo 1
        cur = ed.sheet.textCursor()
        cur.setPosition(b1.position() + 2)
        ed.sheet.setTextCursor(cur)
        ed.sheet.insert_snippet(["Texto repetido.", "Línea nueva."])

        can_restore_prev = ed.sheet.can_restore(ed.sheet.document().findBlockByNumber(1), ed.loaded())
        inserted_sources = (
            ed_mod.source_of(ed.sheet.document().findBlockByNumber(2)),
            ed_mod.source_of(ed.sheet.document().findBlockByNumber(3)),
        )
        ed.save()
        pages = [(b.html, b.page) for b in window.book.blocks]
    finally:
        import shiboken6
        if shiboken6.isValid(ed.win) and ed.win.isVisible():
            ed.win.done(0)
        window.close()

    assert can_restore_prev is True, can_restore_prev
    assert inserted_sources == (None, None), inserted_sources
    repeated = [page for html_text, page in pages if html_text == "Texto repetido."]
    assert repeated == [1], pages


def test_format_painter_web_mode_only_copies_without_arming():
    """Con la hoja web activa, pulsar «Copiar formato» (clic o doble clic) solo copia sin armar la brocha y avisa
    que se aplique con Ctrl+Mayús+V."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    B = convert.Block
    root, window, ed = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "<i>Texto.</i>")], [0])
    try:
        ed.win.show()
        root.update()
        _select_block(ed.sheet, 1)
        ed.web_on = True
        ed.on_sheet = lambda fn: fn()  # sin Chromium en offscreen: simula sincronización con la hoja web
        ed.focus_page = lambda: None

        QTest.mouseClick(ed.format_painter_btn, Qt.MouseButton.LeftButton)
        root.update()
        after_click = (ed.painter_mode, ed.format_painter_btn.isChecked(),
                       ed.painter_format["italic"], ed.note.text())

        QTest.mouseDClick(ed.format_painter_btn, Qt.MouseButton.LeftButton)
        root.update()
        after_dclick = (ed.painter_mode, ed.format_painter_btn.isChecked(), ed.note.text())
    finally:
        ed.web_on = False
        ed.win.done(0)
        window.close()

    want = "Formato copiado: elige el texto y pulsa Ctrl+Mayús+V"
    assert after_click == (None, False, True, want), after_click
    assert after_dclick == (None, False, want), after_dclick


def test_format_painter_disarms_on_chapter_switch_and_x_always_closes():
    """Cambiar de capítulo desarma la brocha; pulsar la X cierra el editor aunque la brocha esté armada (mientras
    que Esc solo la desarma)."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    B = convert.Block
    root, window, ed = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "<i>Uno.</i>"),
        B("heading", 2, "Capítulo 2"),
        B("p", 2, "Dos."),
    ], [0, 2])
    try:
        ed.win.show()
        root.update()
        _select_block(ed.sheet, 1)
        QTest.mouseClick(ed.format_painter_btn, Qt.MouseButton.LeftButton)
        root.update()
        armed_ch1 = ed.painter_mode

        # Cambiar al capítulo 2 desarma la brocha
        ed.open_section(2, 4)
        root.update()
        after_switch = (ed.painter_mode, ed.format_painter_btn.isChecked())

        # Armar de nuevo en capítulo 2 y comprobar que cerrar con la X (win.close()) cierra el editor
        import shiboken6
        QTest.mouseClick(ed.format_painter_btn, Qt.MouseButton.LeftButton)
        root.update()
        armed_ch2 = ed.painter_mode
        ed.win.close()
        root.update()
        closed = ed.closed or not shiboken6.isValid(ed.win) or not ed.win.isVisible()
    finally:
        import shiboken6
        if shiboken6.isValid(ed.win) and ed.win.isVisible():
            ed.win.done(0)
        window.close()

    assert armed_ch1 == "once" and after_switch == (None, False), (armed_ch1, after_switch)
    assert armed_ch2 == "once" and closed, (armed_ch2, closed)
