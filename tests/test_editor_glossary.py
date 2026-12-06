from lnc.motor import convert

from tests.helpers import editor_on

TMP = None


def _glossary_items(tree):
    """Devuelve {grupo: [(etiqueta, cuenta, oculto, tooltip)]} del árbol de glosario."""
    out = {}
    for n in range(tree.topLevelItemCount()):
        group = tree.topLevelItem(n)
        rows = []
        for m in range(group.childCount()):
            child = group.child(m)
            rows.append((child.text(0), child.text(1), child.isHidden(), child.toolTip(0)))
        out[group.text(0)] = rows
    return out


def test_editor_glossary_tab_filter_and_counts():
    """F9 muestra pestañas «Capítulo» y «Glosario» (se recuerda la pestaña); «Glosario» lista Nombres, Traducciones
    y Personajes con sus cuentas por palabra completa en todo el libro y filtra sin tildes ni mayúsculas sin
    recalcular cuentas en cada tecla."""
    from lnc.ventana import app

    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1: Llegada de Éclair"),
        B("p", 1, "Éclair miró a Subaru y a Subaru-kun en la plaza. Subaruno no cuenta."),
        B("p", 1, "La Espada Santa brillaba junto a Emilia."),
        B("heading", 2, "Capítulo 2: Regreso"),
        B("p", 2, "Emilia llamó a Éclair y habló de la espada santa otra vez."),
    ]
    root, window, ed = editor_on(blocks, [0, 3])
    try:
        window.glossary = ["Éclair", "Subaru"]
        window.tr_glossary = [["Holy Sword", "Espada Santa"]]
        window.tr_notes = "Mantener tono formal.\nEmilia: semielfa de pelo plateado\nRem: doncella de cabello azul"

        ed.toggle_nav()
        tabs = [ed.nav_tabs.tabText(i) for i in range(ed.nav_tabs.count())]
        chapter_visible = not ed.nav.isHidden() and ed.glossary_panel.isHidden()

        # Espía el recuento para comprobar que no corre al escribir en el buscador
        count_calls = []
        real_count = ed.count_glossary_terms
        ed.count_glossary_terms = lambda terms: count_calls.append(len(terms)) or real_count(terms)
        try:
            ed.nav_tabs.setCurrentIndex(1)
            initial = _glossary_items(ed.glossary_tree)
            after_open = len(count_calls)

            # Filtro sin tildes ni mayúsculas: «eclair» encuentra «Éclair»
            ed.glossary_filter.setText("eclair")
            filtered_accent = _glossary_items(ed.glossary_tree)

            # Filtro por original de traducción («holy») o nota de personaje («plateado»)
            ed.glossary_filter.setText("HOLY")
            filtered_tr = _glossary_items(ed.glossary_tree)

            ed.glossary_filter.setText("plateado")
            filtered_char = _glossary_items(ed.glossary_tree)

            ed.glossary_filter.setText("")
            after_filter = len(count_calls)
        finally:
            ed.count_glossary_terms = real_count

        remembered_tab = window.settings.get("editor_nav_tab")
        ed.win.done(0)

        # Reabrir recuerda que estaba en «Glosario»
        again = app.TextEditor(window, "0", *window.section_bounds(0))
        reopened_tab = again.nav_tabs.currentIndex()
        reopened_vis = again.nav.isHidden() and not again.glossary_panel.isHidden()
        again.nav_tabs.setCurrentIndex(0)
        again.toggle_nav()
        again.win.done(0)
    finally:
        window.close()

    assert tabs == ["Capítulo", "Glosario", "Notas"] and chapter_visible, (tabs, chapter_visible)
    assert after_open == 1 and after_filter == 1, (after_open, after_filter)
    # Éclair: 3 (título cap 1, texto cap 1, texto cap 2); Subaru: 2 (Subaru y Subaru-kun; Subaruno no)
    assert initial["Nombres (2)"] == [
        ("Éclair", "3", False, "Éclair"),
        ("Subaru", "2", False, "Subaru"),
    ], initial
    assert initial["Traducciones (1)"] == [
        ("Holy Sword → Espada Santa", "2", False, "Holy Sword → Espada Santa"),
    ], initial
    assert initial["Personajes (2)"] == [
        ("Emilia", "2", False, "Emilia: semielfa de pelo plateado"),
        ("Rem", "0", False, "Rem: doncella de cabello azul"),
    ], initial
    assert [r[0] for r in filtered_accent["Nombres (1)"] if not r[2]] == ["Éclair"], filtered_accent
    assert [r[0] for r in filtered_tr["Traducciones (1)"] if not r[2]] == ["Holy Sword → Espada Santa"], filtered_tr
    assert [r[0] for r in filtered_char["Personajes (1)"] if not r[2]] == ["Emilia"], filtered_char
    assert remembered_tab == 1 and reopened_tab == 1 and reopened_vis, (remembered_tab, reopened_tab, reopened_vis)


def test_editor_glossary_click_jumps_across_chapters():
    """Clic en una fila del glosario selecciona la siguiente aparición desde el cursor y salta al capítulo siguiente."""
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Reinhard entró primero. Luego Reinhard saludó."),
        B("heading", 2, "Capítulo 2"),
        B("p", 2, "Al día siguiente, Reinhard volvió a aparecer."),
    ]
    root, window, ed = editor_on(blocks, [0, 2])
    try:
        window.glossary = ["Reinhard"]
        ed.toggle_nav()
        ed.nav_tabs.setCurrentIndex(1)
        row = ed.glossary_tree.topLevelItem(0).child(0)
        ed.sheet.moveCursor(QTextCursor.MoveOperation.Start)

        ed.glossary_go(row)
        first = (ed.current, ed.sheet.textCursor().selectedText(), ed.sheet.textCursor().selectionStart())

        ed.glossary_go(row)
        second = (ed.current, ed.sheet.textCursor().selectedText(), ed.sheet.textCursor().selectionStart())

        ed.glossary_go(row)
        third = (ed.current, ed.sheet.textCursor().selectedText())

        # Sin apariciones en el libro: avisa sin fallar
        window.glossary = ["Reinhard", "Inexistente"]
        ed.refresh_glossary(recount=True)
        missing_row = ed.glossary_tree.topLevelItem(0).child(1)
        ed.glossary_go(missing_row)
        missing_note = ed.note.text()
        ed.win.done(0)
    finally:
        window.close()

    assert first[0] == (0, 2) and first[1] == "Reinhard", first
    assert second[0] == (0, 2) and second[1] == "Reinhard" and second[2] > first[2], (first, second)
    assert third == ((2, 4), "Reinhard"), third
    assert "Inexistente" in missing_note, missing_note


def test_editor_glossary_context_menu_and_find_all():
    """Clic derecho en hoja Qt (mark_menu) y web (web_menu_more): «Añadir al glosario de la serie» añade sin
    duplicar y actualiza calidad y panel; «Ver todas las apariciones en el libro» abre Buscar y lista resultados;
    selecciones multilínea o > 60 caracteres no ofrecen estas acciones."""
    from PySide6.QtGui import QTextCursor
    from PySide6.QtWidgets import QMenu

    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Reinhard van Astrea caminó junto a Emilia."),
        B("p", 1, "Una línea muy larga de más de sesenta caracteres para probar el límite superior del menú."),
        B("heading", 2, "Capítulo 2"),
        B("p", 2, "Otra vez Reinhard van Astrea apareció."),
    ]
    root, window, ed = editor_on(blocks, [0, 3])
    try:
        quality_calls = []
        real_update_quality = window.update_quality
        window.update_quality = lambda: quality_calls.append(1) or real_update_quality()
        try:
            sheet = ed.sheet
            # 1. Palabra bajo el cursor («Emilia», cursor en medio de la palabra)
            found_emilia = sheet.document().find("Emilia")
            cur = QTextCursor(found_emilia)
            cur.setPosition(found_emilia.selectionStart() + 2)
            pos = sheet.cursorRect(cur).center()
            sheet.setTextCursor(cur)
            menu = ed.mark_menu(pos)
            actions = {a.text(): a for a in menu.actions() if a.text()}
            assert "Añadir al glosario de la serie" in actions, list(actions)
            assert "Ver todas las apariciones en el libro" in actions, list(actions)
            actions["Añadir al glosario de la serie"].trigger()
            note_added = ed.note.text()

            # Segunda vez: no duplica
            menu2 = ed.mark_menu(pos)
            next(a for a in menu2.actions() if a.text() == "Añadir al glosario de la serie").trigger()

            # 2. Selección de varias palabras en una línea («Reinhard van Astrea»)
            sel = sheet.document().find("Reinhard van Astrea")
            sheet.setTextCursor(sel)
            mid = QTextCursor(sel)
            mid.setPosition((sel.selectionStart() + sel.selectionEnd()) // 2)
            sel_pos = sheet.cursorRect(mid).center()
            menu3 = ed.mark_menu(sel_pos)
            next(a for a in menu3.actions() if a.text() == "Añadir al glosario de la serie").trigger()
            next(a for a in menu3.actions() if a.text() == "Ver todas las apariciones en el libro").trigger()
            find_shown = ed.find_frame.isVisible() and ed.find_entry.text() == "Reinhard van Astrea"
            popup_shown = getattr(ed, "matches_popup", None) is not None and ed.matches_popup.isVisible()
            all_count = len(ed.all_matches())
            if popup_shown:
                ed.matches_popup.hide()

            # 3. Selección > 60 caracteres y multilínea: no aparecen las acciones
            long_block = sheet.document().findBlockByNumber(2)
            c_long = QTextCursor(long_block)
            c_long.select(QTextCursor.SelectionType.BlockUnderCursor)
            sheet.setTextCursor(c_long)
            mid_long = QTextCursor(long_block)
            mid_long.setPosition(long_block.position() + 10)
            menu_long = ed.mark_menu(sheet.cursorRect(mid_long).center())
            long_labels = [a.text() for a in menu_long.actions() if a.text()]

            c_multi = QTextCursor(sheet.document().findBlockByNumber(1))
            c_multi.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
            c_multi.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
            sheet.setTextCursor(c_multi)
            menu_multi = ed.mark_menu(sheet.cursorRect(mid).center())
            multi_labels = [a.text() for a in menu_multi.actions() if a.text()]

            # 4. Menú de hoja web (web_menu_more)
            wmenu = QMenu(ed.win)
            ed.web_menu_more(wmenu, {"home": 1}, "Beatrice", "")
            wlabels = [a.text() for a in wmenu.actions() if a.text()]
            next(a for a in wmenu.actions() if a.text() == "Añadir al glosario de la serie").trigger()

            # 5. Botón «Editar glosario…» abre el cuadro encima del editor y refresca el panel al guardar
            ed.glossary_edit_btn.click()
            dlg, txt, save_glos = window.glossary_window
            dlg_parent_ok = dlg.parentWidget() is ed.win and dlg.isVisible()
            txt.setPlainText(txt.toPlainText() + "\nPuck")
            save_glos()
            root.update()
            glos_names = [ed.glossary_tree.topLevelItem(0).child(i).text(0)
                          for i in range(ed.glossary_tree.topLevelItem(0).childCount())]
        finally:
            window.update_quality = real_update_quality

        ed.win.done(0)
    finally:
        window.close()

    assert window.glossary == ["Emilia", "Reinhard van Astrea", "Beatrice", "Puck"], window.glossary
    assert len(quality_calls) == 4, quality_calls  # 3 del menú + 1 de edit_glossary; el duplicado no cuenta
    assert "Emilia" in note_added and "glosario de la serie" in note_added, note_added
    assert find_shown and popup_shown and all_count == 2, (find_shown, popup_shown, all_count)
    assert "Añadir al glosario de la serie" not in long_labels, long_labels
    assert "Añadir al glosario de la serie" not in multi_labels, multi_labels
    assert "Añadir al glosario de la serie" in wlabels and "Ver todas las apariciones en el libro" in wlabels, wlabels
    assert dlg_parent_ok and "Puck" in glos_names, (dlg_parent_ok, glos_names)


def test_editor_glossary_highlight_keeps_issue_marks_and_remembers():
    """«Resaltar en la hoja» pinta los términos del glosario con el color del tema y se recuerda; desmarcarla quita
    sus ExtraSelections sin borrar las de avisos ni comentarios."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCharFormat
    from lnc.qt import theme
    from lnc.ventana import app

    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Emilia se dio cuenta que Subaru estaba allí con su Espada Santa."),
    ]
    root, window, ed = editor_on(blocks, [0])
    try:
        window.glossary = ["Subaru"]
        window.tr_glossary = [["Holy Sword", "Espada Santa"]]
        window.tr_notes = "Emilia: protagonista"
        ed.refresh_marks()

        base_issues = [s for s in ed.sheet.extraSelections()
                       if s.format.underlineStyle() == QTextCharFormat.UnderlineStyle.WaveUnderline]
        assert base_issues, "el párrafo debe tener un aviso ondulado («cuenta que»)"
        base_texts = [s.cursor.selectedText() for s in base_issues]

        # Activar resaltado del glosario
        ed.glossary_marks_box.setChecked(True)
        glos_color = theme.mark_colors(False)["glossary"]
        sels_on = ed.sheet.extraSelections()
        glos_sels = [s.cursor.selectedText() for s in sels_on
                     if s.format.background().style() != Qt.BrushStyle.NoBrush
                     and s.format.background().color().name() == glos_color]
        issues_while_on = [s.cursor.selectedText() for s in sels_on
                           if s.format.underlineStyle() == QTextCharFormat.UnderlineStyle.WaveUnderline]
        remembered = window.settings.get("editor_glossary_marks")

        # Reabrir recuerda la casilla marcada y pinta el glosario
        ed.win.done(0)
        again = app.TextEditor(window, "0", *window.section_bounds(0))
        reopened_checked = again.glossary_marks_box.isChecked()
        reopened_glos = [s.cursor.selectedText() for s in again.sheet.extraSelections()
                         if s.format.background().style() != Qt.BrushStyle.NoBrush
                         and s.format.background().color().name() == glos_color]

        # Desactivar quita las marcas del glosario y deja intactas las de avisos
        again.glossary_marks_box.setChecked(False)
        sels_off = again.sheet.extraSelections()
        glos_after = [s for s in sels_off
                      if s.format.background().style() != Qt.BrushStyle.NoBrush
                      and s.format.background().color().name() == glos_color]
        issues_after = [s.cursor.selectedText() for s in sels_off
                        if s.format.underlineStyle() == QTextCharFormat.UnderlineStyle.WaveUnderline]
        remembered_off = window.settings.get("editor_glossary_marks")
        again.win.done(0)
    finally:
        window.close()

    assert glos_sels == ["Emilia", "Subaru", "Espada Santa"], glos_sels
    assert issues_while_on == base_texts, (issues_while_on, base_texts)
    assert remembered is True and reopened_checked is True and reopened_glos == glos_sels, (
        remembered, reopened_checked, reopened_glos)
    assert not glos_after and issues_after == base_texts and remembered_off is False, (
        glos_after, issues_after, remembered_off)
