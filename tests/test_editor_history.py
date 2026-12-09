import json
import sys
import zipfile
import pymupdf
from lnc.motor import convert

from tests.helpers import (
    add_page, editor_book, editor_on, epub_file, epub_text, make_novel, time_ns, visible_window, wait_for,
)

TMP = None


def _editor_snapshot(ed):
    """Estado de la sesión y de los controles después de mostrar la ventana."""
    from PySide6.QtWidgets import QAbstractButton, QAbstractSlider, QComboBox, QLineEdit, QTabBar, QWidget

    scalars = {name: value for name, value in vars(ed).items()
               if type(value) in (int, float, str, bool, type(None), tuple)
               # El reloj y la clave de la ventana reutilizable no son estado del capítulo.
               and name not in ("opened", "reuse_key")}
    anchors = {widget: name for name, widget in vars(ed).items() if isinstance(widget, QWidget)}
    widgets = {}
    for widget in ed.win.findChildren(QWidget):
        parent = widget
        while parent not in anchors:
            parent = parent.parentWidget()
        # Mover los botones de capítulo entre barras cambia su orden entre los hijos de Qt.
        key = anchors[parent], type(widget).__name__, widget.objectName()
        state = [widget.isVisible()]
        if isinstance(widget, QAbstractButton):
            state.append(widget.isChecked())
        if isinstance(widget, (QTabBar, QComboBox)):
            state.append(widget.currentIndex())
        if isinstance(widget, QAbstractSlider):
            state.append(widget.value())
        if isinstance(widget, QLineEdit):
            state.append(widget.text())
        widgets.setdefault(key, []).append(tuple(state))
    return scalars, widgets, ed.sheet.content()


def _assert_reopened_editor_parity(accept):
    from unittest.mock import patch
    from PySide6.QtGui import QTextCursor
    from lnc.editor import speech
    from lnc.editor.texteditor import TextEditor
    from lnc.qt.qtk import messagebox
    from lnc.util import sidefiles

    root, window = visible_window()
    editor_book(window)
    window.settings["speech_voice"] = "Microsoft Helena Desktop"
    window.tree.selection_set("0")
    ed = window.edit_text()
    try:
        root.update()
        win = ed.win
        tabs = ed.ribbon_tabs
        with patch.object(speech, "installed_voices", return_value=(("Microsoft Helena Desktop", "es-ES"),)):
            tabs.setCurrentIndex(next(n for n in range(tabs.count()) if tabs.tabText(n) == "Revisar"))
            assert wait_for(lambda: ed.voice_box.currentIndex() == 1, 3)
        ed.sheet.goto_source(1)
        ed.sheet.moveCursor(QTextCursor.MoveOperation.EndOfBlock)
        ed.sheet.insertPlainText(" Cambio de sesión.")
        ed.write_draft()
        draft = sidefiles.draft_path(window.pdf)
        assert draft.exists()
        ed.view_tabs.setCurrentIndex(1)
        assert ed.code.isVisible()
        ed.show_find_bar(True)
        ed.find_entry.setText("Uno")
        ed.replace_entry.setText("Dos")
        for box in (ed.whole_box, ed.case_box, ed.regex_box):
            box.setChecked(True)
        ed.step_section(1)
        assert ed.current == (3, 6)
        ed.set_side_zoom(175)
        ed.side_zoom.setValue(175)
        ed.scroll.verticalScrollBar().setValue(ed.scroll.verticalScrollBar().maximum())
        ed.text_zoom.setValue(130)
        ed.family_box.setCurrentIndex(0)
        ed.ribbon_tabs.setCurrentIndex(ed.ribbon_tabs.count() - 1)
        ed.pin_ribbon(False)
        ed.toggle_side()
        ed.arm_painter("locked")
        if accept:
            ed.save()
        else:
            ed.toggle_focus()
            assert ed.focused
            ask = messagebox.askyesno
            try:
                messagebox.askyesno = lambda *args, **kwargs: True
                ed.cancel()
            finally:
                messagebox.askyesno = ask
        assert ed.closed and not win.isVisible() and not draft.exists()
        assert ("Cambio de sesión." in window.book.blocks[1].html) == accept
        review = json.loads(sidefiles.path(window.pdf, ".lnepub.json").read_text(encoding="utf-8"))
        assert ("Cambio de sesión." in str(review["edits"])) == accept
        assert bool(window.editor_history) == accept

        window.tree.selection_set("6")
        reused = window.edit_text()
        assert reused is ed and reused.win is win
        layout_jobs = {"maximize", "center", "ribbon", "panel", "source"}
        assert wait_for(lambda: not layout_jobs.intersection(reused.pending), 3)
        reused_state = _editor_snapshot(reused)
        assert reused.tabs_row.indexOf(reused.chapter_btn) >= 0
        fresh = TextEditor(window, "6", *window.section_bounds(6))
        assert wait_for(lambda: not layout_jobs.intersection(fresh.pending), 3)
        fresh_state = _editor_snapshot(fresh)
        for name in sorted(reused_state[0].keys() | fresh_state[0].keys()):
            assert name in reused_state[0] and name in fresh_state[0], name
            assert reused_state[0][name] == fresh_state[0][name], (name, reused_state[0][name], fresh_state[0][name])
        for key in sorted(reused_state[1].keys() | fresh_state[1].keys()):
            assert key in reused_state[1] and key in fresh_state[1], key
            assert reused_state[1][key] == fresh_state[1][key], (key, reused_state[1][key], fresh_state[1][key])
        assert reused_state[2] == fresh_state[2]
        fresh.win.done(0)
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_editor_reuses_window_with_a_fresh_session_after_accepting():
    _assert_reopened_editor_parity(accept=True)


def test_editor_reuses_window_with_a_fresh_session_after_canceling():
    _assert_reopened_editor_parity(accept=False)


def test_editor_discards_spare_when_its_configuration_or_book_changes():
    import shiboken6
    from PySide6.QtCore import QCoreApplication, QEvent
    from lnc.editor.texteditor import TextEditor

    _, window = visible_window()
    editor_book(window)
    window.tree.selection_set("0")

    def closed_editor():
        ed = window.edit_text()
        assert ed.win.close()
        assert window.spare_editor is ed
        return ed

    def deleted(ed):
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not shiboken6.isValid(ed.win)

    try:
        direct = TextEditor(window, "0", *window.section_bounds(0))
        direct.win.done(0)
        assert window.spare_editor is None
        deleted(direct)

        original = closed_editor()
        window.apply_theme()
        assert window.spare_editor is original
        window.settings["editor_zoom"] = 150
        themed = closed_editor()
        assert themed is not original
        deleted(original)

        window.theme_var.set("Oscuro")
        window.apply_theme()
        assert window.spare_editor is None
        deleted(themed)
        previous_book = closed_editor()

        window.show_book(convert.Book("Otro libro", "", b"", [convert.Block("heading", 1, "Otro capítulo")], [0]))
        assert window.spare_editor is None
        deleted(previous_book)
        next_book = closed_editor()
        assert next_book is not previous_book
    finally:
        window.close()
    deleted(next_book)


def test_editor_discards_spare_when_saved_originals_appear():
    import shiboken6
    from PySide6.QtCore import QCoreApplication, QEvent
    from lnc.ventana.translation import storage

    _, window = visible_window()
    editor_book(window)
    pdf = window.pdf.with_name(f"originales-{time_ns()}.pdf")
    pdf.write_bytes(window.pdf.read_bytes())
    window.pdf = pdf
    try:
        first = window.edit_text()
        assert first.text_tab is None
        first.win.done(0)
        storage.path(pdf).write_text(json.dumps({"done": {"uno": {"source": "One.", "text": "Uno del 1."}}}),
                                     encoding="utf-8")
        reopened = window.edit_text()
        assert reopened is not first and reopened.text_tab is not None
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        assert not shiboken6.isValid(first.win)
    finally:
        window.close()


def test_editor_reused_web_panel_ignores_responses_from_the_closed_session():
    from unittest.mock import patch
    from PySide6.QtCore import Signal
    from PySide6.QtWidgets import QScrollBar, QWidget
    from lnc.editor import webview

    class WebPane(QWidget):
        """Controles y respuestas pendientes de Chromium, sin iniciar su proceso."""
        ready, failed, died, moved = Signal(), Signal(), Signal(), Signal()
        menu_at, paged = Signal(object), Signal(int)
        clicked, picked, lined = Signal(str), Signal(int), Signal(int)

        def __init__(self, parent=None):
            super().__init__(parent)
            self.bar = QScrollBar()
            self.closing, self.loaded, self.initial_dump = False, False, None
            self.waiting = {}

        def page(self):
            return self

        def recovering(self):
            return False

        def load_sheet(self, files, path, text):
            self.loaded = True

        def stop(self):
            pass

        def fit(self):
            pass

    with (patch.object(webview, "available", return_value=True),
          patch.object(webview, "WebSheet", WebPane), patch.object(webview, "EpubView", WebPane)):
        _, window = visible_window()
        try:
            editor_book(window)
            window.settings["editor_side"] = "Hoja web"
            window.tree.selection_set("0")
            ed = window.edit_text()
            assert ed.web.loaded
            old_view = ed.web
            ed.set_side_zoom(175)
            old_view.waiting[1] = lambda text: ed.take_web(text)
            ed.win.done(0)

            window.tree.selection_set("3")
            reopened = window.edit_text()
            assert reopened is ed and reopened.web is not old_view
            assert reopened.web.loaded and not reopened.web_on
            assert old_view.closing and not old_view.waiting
            assert reopened.side_zoom.value() == 100
            assert "Uno del 2." in reopened.web_lines and "Uno del 1." not in reopened.web_lines
        finally:
            window.close()


def _navigation_editor():
    blocks = [("heading", "Capítulo uno"), ("p", "Párrafo A1."), ("break", "* * *"),
              ("p", "Párrafo A2."), ("p", "Párrafo A3."), ("heading", "Capítulo dos"),
              ("p", "Párrafo B1."), ("p", "Palabra exclusiva."), ("heading", "Capítulo tres"), ("p", "Final.")]
    return editor_on([convert.Block(kind, 1, text) for kind, text in blocks], [0, 5, 8])


def test_editor_navigation_history_restores_the_cursor_and_clears_forward():
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest

    root, window, ed = _navigation_editor()
    try:
        root.update()
        assert not ed.back_btn.isEnabled() and not ed.forward_btn.isEnabled()
        ed.sheet.goto_source(4)
        ed.sheet.moveCursor(QTextCursor.MoveOperation.Right)
        original_position = ed.sheet.textCursor().position()
        assert ed.sheet.paragraphs()[1] == 3
        ed.mark_changed()
        ed.pick_chapter(ed.chapter_list.item(2))
        assert ed.current == (5, 8) and ed.back_btn.isEnabled()
        ed.sheet.goto_source(6)
        second_position = ed.sheet.textCursor().position()
        QTest.keyClick(ed.sheet, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
        assert ed.current == (0, 5) and ed.sheet.textCursor().position() == original_position
        assert not ed.back_btn.isEnabled() and ed.forward_btn.isEnabled()
        QTest.keyClick(ed.sheet, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
        assert ed.current == (5, 8) and ed.sheet.textCursor().position() == second_position
        ed.toggle_focus()
        root.update()
        assert ed.status_row.indexOf(ed.forward_btn) + 1 == ed.status_row.indexOf(ed.chapter_btn)
        assert ed.back_btn.isVisible() and ed.forward_btn.isVisible()
        ed.back_btn.click()
        assert ed.current == (0, 5) and ed.forward_btn.isEnabled()
        assert ed.find_term("exclusiva") and ed.current == (5, 8)
        assert not ed.forward_btn.isEnabled()
        ed.toggle_focus()
        root.update()
        assert ed.tabs_row.indexOf(ed.forward_btn) + 1 == ed.tabs_row.indexOf(ed.chapter_btn)
        ed.open_section(8, 10)
        ed.sections = [section for section in ed.sections if section[1] != 5]
        ed.back_btn.click()
        assert ed.current == (0, 5) and ed.sheet.textCursor().position() == original_position
        assert not ed.back_btn.isEnabled()
    finally:
        ed.win.done(0)
        window.close()


def test_editor_navigation_history_ignores_replace_all():
    root, window, ed = _navigation_editor()
    try:
        ed.sheet.goto_source(4)
        ed.open_section(5, 8)
        ed.find_entry.setText("Párrafo A")
        ed.replace_entry.setText("Texto A")
        ed.replace_everywhere()
        assert ed.current == (5, 8) and ed.find_info.text() == "3 reemplazos"
        ed.step_navigation(-1)
        assert ed.sheet.textCursor().block().text() == "Texto A3."
        ed.find_entry.setText("Párrafo B")
        ed.replace_entry.setText("Texto")
        ed.replace_everywhere()
        assert ed.current == (0, 5) and ed.find_info.text() == "1 reemplazo"
        assert not ed.back_btn.isEnabled() and ed.forward_btn.isEnabled()
        ed.forward_btn.click()
        assert ed.current == (5, 8) and "Texto1." in ed.sheet.toPlainText()
    finally:
        ed.win.done(0)
        window.close()


def test_editor_goto_paragraph_uses_the_status_numbering():
    from unittest.mock import patch
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from lnc.qt import qtk

    root, window, ed = _navigation_editor()
    try:
        root.update()
        answers = iter(("2", "2:1", "3.1", "1:99"))
        with patch.object(qtk, "ask_line", side_effect=lambda *_: next(answers)):
            QTest.keyClick(ed.sheet, Qt.Key.Key_G, Qt.KeyboardModifier.ControlModifier)
            assert ed.sheet.textCursor().block().text() == "Párrafo A2."
            assert "párrafo 2 de 3" in ed.status.text()
            ed.goto_position()
            assert ed.current == (5, 8) and ed.sheet.textCursor().block().text() == "Párrafo B1."
            ed.goto_position()
            assert ed.current == (8, 10) and ed.sheet.textCursor().block().text() == "Final."
            ed.goto_position()
            assert ed.current == (8, 10) and ed.note.text() == "Párrafo fuera de rango"
        ed.step_navigation(-1)
        assert ed.current == (5, 8) and ed.sheet.textCursor().block().text() == "Párrafo B1."
        ed.step_navigation(-1)
        assert ed.current == (0, 5) and ed.sheet.textCursor().block().text() == "Párrafo A2."
        ed.step_navigation(-1)
        assert ed.sheet.textCursor().position() == 0 and not ed.back_btn.isEnabled()
    finally:
        ed.win.done(0)
        window.close()


def test_editor_goto_code_line_and_status_follow_html_and_css():
    from unittest.mock import patch
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    from lnc.qt import qtk
    from lnc.ventana import app
    from tests.helpers import sigil_epub

    root, window = visible_window()
    try:
        window.pdf = sigil_epub(TMP / "Líneas de código.epub")
        window.show_book(convert.analyze(window.pdf))
        start = window.book.candidates[2]
        ed = app.TextEditor(window, str(start), *window.section_bounds(start))
        root.update()
        ed.toggle_code()
        ed.code.goto_line(1)
        ed.code.moveCursor(QTextCursor.MoveOperation.Right)
        assert ed.status.text() == "Línea 1, columna 2"
        with patch.object(qtk, "ask_line", return_value="3"):
            QTest.keyClick(ed.code, Qt.Key.Key_G, Qt.KeyboardModifier.ControlModifier)
        assert ed.code.textCursor().blockNumber() == 2 and ed.status.text() == "Línea 3, columna 1"
        QTest.keyClick(ed.code, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
        assert ed.status.text() == "Línea 1, columna 2"
        QTest.keyClick(ed.code, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
        assert ed.status.text() == "Línea 3, columna 1"
        with patch.object(qtk, "ask_line", return_value="999"):
            ed.goto_position()
        assert ed.status.text() == "Línea 3, columna 1" and ed.note.text() == "Línea fuera de rango"
        assert ed.open_css_panel("OEBPS/Styles/style.css")
        root.update()
        css = ed._css_code
        css.setFocus()
        assert ed.css_panel_focused()
        css.goto_line(1)
        with patch.object(qtk, "ask_line", return_value="2"):
            QTest.keyClick(css, Qt.Key.Key_G, Qt.KeyboardModifier.ControlModifier)
        assert css.textCursor().blockNumber() == 1 and ed.status.text() == "Línea 2, columna 1"
        ed.code.setFocus()
        assert ed.status.text() == "Línea 3, columna 1"
        ed.toggle_code()
        assert "párrafo" in ed.status.text()
        ed.toggle_focus()
        ed.back_btn.click()
        assert not ed.focused and ed.css_panel_focused()
        assert ed.status.text() == "Línea 1, columna 1"
    finally:
        if window.text_editor is not None:
            window.text_editor.win.done(0)
        window.close()


def test_editor_undo_of_the_whole_book():
    """Opciones → Editor → «Deshacer y rehacer»: «Todo el libro» deshace el último cambio en el capítulo que sea y lo
    abre (Ctrl+Z también); Rehacer vuelve por el mismo camino. «Por capítulo» (como antes) solo deshace el suyo."""
    from lnc.ventana import app
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    root, window = visible_window()
    editor_book(window)

    def write(ed, text):
        ed.sheet.moveCursor(QTextCursor.MoveOperation.End)
        ed.sheet.insertPlainText(text)
        root.update()

    def other(ed, k):  # al capítulo que empieza en el bloque k
        ed.open_section(*window.section_bounds(k))
        root.update()
    window.settings["editor_undo"] = "Por capítulo"
    ed = app.TextEditor(window, "0", *window.section_bounds(0))
    write(ed, " uno")
    other(ed, 3)
    by_chapter = ed.undo_btn.isEnabled()
    ed.win.done(0)
    window.settings["editor_undo"] = "Todo el libro"
    ed = app.TextEditor(window, "0", *window.section_bounds(0))
    try:
        write(ed, " uno")
        other(ed, 3)
        write(ed, " dos")
        other(ed, 6)
        ready = ed.undo_btn.isEnabled()
        QTest.keyClick(ed.sheet, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)  # deshace « dos», en el 2
        root.update()
        first = ed.current, "dos" in ed.sheet.toPlainText()
        ed.do("undo")  # deshace « uno», en el 1
        root.update()
        second = ed.current, "uno" in ed.sheet.toPlainText(), ed.undo_btn.isEnabled(), ed.redo_btn.isEnabled()
        ed.do("redo")
        ed.do("redo")
        root.update()
        again = ed.current, "dos" in ed.sheet.toPlainText(), ed.redo_btn.isEnabled()
    finally:
        ed.win.done(0)
        window.close()
    assert not by_chapter
    assert ready
    assert first == ((3, 6), False), first
    assert second == ((0, 3), False, False, True), second
    assert again == ((3, 6), True, False), again


def test_window_reviewer_comments():
    """Un comentario puesto con clic derecho en el editor: fondo amarillo, aviso «Comentario del revisor» en el
    informe, guardado en la revisión y no en el EPUB; sobrevive a reabrir y a editar un poco el párrafo; «Quitar
    comentario» lo borra."""
    from lnc.ventana import app
    from lnc.editor import texteditor

    original = texteditor.reviews._ask_note
    texteditor.reviews._ask_note = lambda parent, note: "Revisar con el traductor: ¿«Tino» o «Tiño»?"
    try:
        root, window = visible_window()
        window.pdf = make_novel()
        window.show_book(convert.analyze(window.pdf))
        window.tree.selection_set([i for i in window.tree.get_children() if window.tree.set(i, "inc") == app.ON][0])
        editor = window.edit_text()
        root.update()
        sheet = editor.sheet
        block = sheet.document().firstBlock().next()
        k = app.editor.source_of(block)
        menu = editor.mark_menu(sheet.cursorRect(texteditor.QTextCursor(block)).center())
        [add] = [a for a in menu.actions() if a.text() == "Comentario…"]
        title = editor.mark_menu(sheet.cursorRect(texteditor.QTextCursor(sheet.document().firstBlock())).center())
        on_title = [a.text() for a in title.actions() if "omentario" in a.text()]  # Re Zero: «Parte 1» fallaba
        add.trigger()
        marked = [s for s in sheet.extraSelections() if s.format.background().color().name() ==
                  app.theme.mark_colors(False)["comment"]]
        editor.save()
        report = [i for i in window.quality_report() if i.kind == "comment"]
        state = window.review_state()
        epub = TMP / "comentario.epub"
        chapters, removed, breaks = app._plan(window.book, window.rows())
        convert.write_epub(window.book, chapters, epub, removed=removed)
        in_epub = "traductor" in epub_text(epub)
        window.save_review()
        # El párrafo cambia un poco (otra edición): el comentario sigue con él
        b = window.book.blocks[k]
        window.book.blocks[k] = convert.Block(b.kind, b.page, b.html.replace("relleno", "Relleno", 1))
        kept = [i.block for i in window.comment_issues()]
        window.show_book(convert.analyze(window.pdf))  # reabrir: la revisión guardada trae el comentario
        reopened = [i.block for i in window.comment_issues()]
        window.remove_comment(window.comment_issues()[0])
        left = window.comments
        window.close()
    finally:
        texteditor.reviews._ask_note = original
    assert marked, "sin fondo amarillo en el párrafo comentado"
    assert on_title == [], on_title
    assert [(i.block, i.level, i.problem) for i in report] == [
        (k, "Revisar", "Revisar con el traductor: ¿«Tino» o «Tiño»?")], report
    assert state["comments"][0]["note"].startswith("Revisar con el traductor") and not in_epub, state["comments"]
    assert kept == [k] and reopened == [k], (kept, reopened, k)
    assert left == [], left


def test_window_editor_hidden_chapter_title():
    """Insertar → «Título oculto»: un capítulo nuevo antes del párrafo del cursor, en la lista y en el índice del
    EPUB, pero sin verse en su página. El párrafo de abajo queda como estaba (sin cambios) y Ctrl+Z lo quita."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos.")], [0])
    sheet = editor.sheet
    before = sheet.content()
    sheet.setTextCursor(QTextCursor(sheet.document().findBlockByNumber(2)))
    sheet.insert_hidden_title("Contenido")
    changed = [b.text() for b in sheet.changed_blocks()]
    sheet.undo()
    undone = sheet.content()
    sheet.redo()
    editor.save()
    root.update()
    rows = [(window.tree.set(i, "title"), window.tree.set(i, "inc")) for i in window.tree.get_children()]
    epub = TMP / "titulo-oculto.epub"
    chapters, removed, _ = app._plan(window.book, window.rows())
    convert.write_epub(window.book, chapters, epub, removed=removed)
    window.close()
    names = zipfile.ZipFile(epub).namelist()
    second = next(epub_file(epub, n) for n in names if n.endswith("sec002.xhtml"))
    nav = next(epub_file(epub, n) for n in names if n.endswith("nav.xhtml"))
    assert changed == ["Contenido"] and undone == before, (changed, undone)
    assert ("Contenido", app.ON) in rows, rows
    assert '<h1 id="titulo" class="oculto" style="display: none">Contenido</h1>' in second, second
    assert "Dos." in second and "Contenido" in nav, nav
    assert not convert.check_epub(epub), convert.check_epub(epub)


def test_window_editor_undo_survives_accept():
    """Lo aceptado en el editor se deshace al reabrirlo: la hoja abre como el libro (sin cambios), Ctrl+Z vuelve a lo
    de antes de aceptar, Ctrl+Y lo rehace, y aceptar lo deshecho deja el libro como estaba (y al reabrir, por
    rehacer)."""
    from lnc.ventana import app
    from PySide6.QtCore import QUrl
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos.")], [0])
    cursor = QTextCursor(editor.sheet.document().findBlockByNumber(1))
    cursor.insertText("Primero: ")
    editor.save()
    root.update()
    edited = [b.html for b in window.book.blocks]
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    clean = not editor.dirty() and editor.undo_btn.isEnabled()
    editor.sheet.undo()
    undone = editor.sheet.document().findBlockByNumber(1).text()
    editor.sheet.redo()
    redone = editor.sheet.document().findBlockByNumber(1).text()
    editor.sheet.undo()
    editor.save()
    root.update()
    back = [b.html for b in window.book.blocks]
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    editor.sheet.redo()  # lo deshecho la otra vez sigue por rehacer: vuelve «Primero:»
    again = editor.sheet.document().findBlockByNumber(1).text()
    # «Ver todos los cambios»: lo aceptado y lo de ahora, frente al principio; «Ir» lleva la hoja al párrafo
    cursor = QTextCursor(editor.sheet.document().findBlockByNumber(2))
    cursor.insertText("Y ")
    editor.show_all_changes()
    view = editor.changes_window.findChild(app.QTextBrowser)
    listed = view.toPlainText()
    editor.sheet.moveCursor(QTextCursor.MoveOperation.Start)
    view.anchorClicked.emit(QUrl(f"{editor.current[0]}-{editor.current[1]}-2"))
    went = editor.sheet.textCursor().block().text()
    editor.changes_window.close()
    editor.win.done(0)
    window.close()
    assert "2 cambios" in listed and "Primero:" in listed and "Y" in listed and "−" in listed, listed
    assert went == "Y Dos.", went
    assert edited[1] == "Primero: Uno.", edited
    assert clean and undone == "Uno." and redone == "Primero: Uno.", (clean, undone, redone)
    assert back[1] == "Uno." and again == "Primero: Uno.", (back, again)


def test_window_editor_reopens_an_accepted_table_whole():
    """Aceptar una tabla nueva (con anchos de columna) y reabrir el editor: rehacer su deshacer (replay_history)
    cambiaba los párrafos desde dentro de una celda y la tabla salía rota, todo metido en una celda (sin anchos,
    IndexError). Ahora sale igual, y Ctrl+Z la quita y Ctrl+Y la devuelve."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 1, "Dos.")], [0])
    editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().findBlockByNumber(1)))
    editor.sheet.set_table([["Atributo", "Valor"], ["Nivel", "1"]], head=True, options=["anchos-30-70"])
    accepted = editor.sheet.content()
    editor.save()
    root.update()
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    reopened = editor.sheet.content()
    editor.sheet.undo()
    undone = editor.sheet.content()
    editor.sheet.redo()
    redone = editor.sheet.content()
    editor.win.done(0)
    window.close()
    assert "<tabla cabecera anchos-30-70>Atributo | Valor" in accepted, accepted
    assert reopened == accepted, reopened
    assert "tabla" not in undone and redone == accepted, (undone, redone)


def test_window_all_changes_shows_a_new_table_as_a_table():
    """«Ver todos los cambios» con una tabla puesta: sus filas salían en un renglón, «Columna 1 | Columna 2
    <tabla>Celda 1 | …». Ahora van en una tabla, cada celda en su casilla, y una celda cambiada se tinta sola."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos.")], [0])
    editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().findBlockByNumber(1)))
    editor.sheet.set_table([["Columna 1", "Columna 2"], ["Celda 1", "Celda 2"], ["ABC", "CDF"]], head=True)
    editor.show_all_changes()
    view = editor.changes_window.findChild(app.QTextBrowser)
    shown, page = view.toPlainText(), view.toHtml()
    editor.changes_window.close()
    editor.win.done(0)
    window.close()
    assert "<tabla" not in shown and "|" not in shown, shown
    assert "Celda 1\nCelda 2" in shown or "Celda 1\tCelda 2" in shown, repr(shown)
    assert page.count("<table") >= 2, page  # la de los cambios y, dentro, la de la tabla puesta
    from lnc.editor.texteditor import reviews
    from lnc.ventana import versions
    before, after = "<tabla>Nivel | 1\nDos.", "<tabla>Nivel | 2\nDos."
    pieces = versions.word_diff(reviews._shown(before), reviews._shown(after))
    tint = {"old": "#f00", "new": "#0f0"}
    new = reviews._change_html(pieces, after, "old", tint)
    assert new == ('<table width="100%" cellspacing="0" cellpadding="3" border="1" style="border-collapse: collapse; '
                   'border-color: #888888"><tr><td>Nivel</td><td><span style="background-color:#0f0">2</span></td>'
                   '</tr></table><div>Dos.</div>'), new


def test_window_editor_title_format_reaches_the_epub():
    """Cursiva o versalitas puestas en el título de un capítulo en el editor llegan al <h1> del EPUB, siguen al
    reabrir el editor y vuelven con la revisión. La fila y el índice, sin formato. Antes se perdían al aceptar: la
    fila solo guarda texto."""
    from lnc.ventana import app
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCharFormat, QTextCursor
    B = convert.Block
    book = [B("heading", 1, "Capítulo 1: El viaje"), B("p", 1, "Uno."), B("heading", 2, "Capítulo 2: La vuelta"),
            B("p", 2, "Dos.")]
    root, window, editor = editor_on([convert.replace(b) for b in book], [0, 2])
    doc = editor.sheet.document()
    c = QTextCursor(doc.findBlockByNumber(0))
    c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    c.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor, 5)
    italic = QTextCharFormat()
    italic.setFontItalic(True)
    c.mergeCharFormat(italic)
    root.update()
    editor.save()
    root.update()
    saved, row, edits = window.book.blocks[0].html, window.tree.set("0", "title"), [list(e) for e in window.edits]
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    again = ed.dump(editor.sheet.document()).split("\n\n")[0]
    editor.win.done(0)
    window.close()
    replayed = convert.Book("Libro", "", b"", [convert.replace(b) for b in book], [0, 2])
    app._replay(replayed, {"edits": edits})
    out = TMP / "titulo con formato.epub"
    convert.write_epub(replayed, [(0, "Capítulo 1: El viaje"), (2, "Capítulo 2: La vuelta")], out)
    first = epub_file(out, "OEBPS/sec001.xhtml")
    nav = epub_file(out, "OEBPS/nav.xhtml")
    assert saved == "Capítulo 1: El <i>viaje</i>" and row == "Capítulo 1: El viaje", (saved, row)
    assert again == "# Capítulo 1: El <i>viaje</i>", again
    assert ["title", 0, "Capítulo 1: El <i>viaje</i>"] in edits, edits
    assert replayed.blocks[0].html == saved, replayed.blocks[0]
    assert "<i>viaje</i>" in first and "<i>" not in nav, (first, nav)
    assert not convert.check_epub(out), convert.check_epub(out)


def test_window_editor_undo_after_reopen_goes_to_the_change():
    """Tras aceptar y reabrir el editor, Ctrl+Z deshace el último cambio con el cursor en su párrafo, y en pocos
    pasos. Antes el historial repuesto rehacía la hoja entera en un paso: el cursor saltaba al final del capítulo
    (en el .exe, la página 111 por un cambio de la 13); con un cambio lejos del cursor, no se veía nada."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1")] + [B("p", 1, f"Párrafo {n}.") for n in range(60)]
    root, window, editor = editor_on(blocks, [0])
    doc = editor.sheet.document()
    QTextCursor(doc.findBlockByNumber(3)).insertText("hola ")
    root.update()
    QTextCursor(doc.findBlockByNumber(5)).insertText("adiós ")
    root.update()
    editor.save()
    root.update()
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    root.update()
    doc = editor.sheet.document()
    steps = doc.availableUndoSteps()
    at = []
    for _ in range(2):
        editor.sheet.undo()
        root.update()
        cursor = editor.sheet.textCursor()
        at.append((cursor.blockNumber(), cursor.block().text()))
    editor.win.done(0)
    window.close()
    assert steps < 20, steps
    assert [n for n, _ in at] == [5, 3], at
    assert at[0][1] == "Párrafo 4." and at[1][1] == "Párrafo 2.", at


def test_window_editor_undo_survives_restart():
    """Lo aceptado en el editor se deshace también tras cerrar la aplicación: el historial va en la revisión. Un
    <hr> escrito vuelve como «<hr/>» (antes «[Separador N]», y el historial ya no casaba con el capítulo)."""
    from lnc.ventana import app
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos.")], [0])
    cursor = QTextCursor(editor.sheet.document().findBlockByNumber(1))
    cursor.insertText("Primero: ")
    editor.sheet.set_text(ed.dump(editor.sheet.document()) + "\n\n<hr/>")
    editor.save()
    root.update()
    saved = json.loads(json.dumps(window.review_state()))  # como en el .lnepub.json
    window.editor_history = {}  # aplicación cerrada: el libro, como recién leído
    window.book.blocks, window.book.candidates = list(window.pristine[0]), list(window.pristine[1])
    window.load_review(saved)
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    shown = ed.dump(editor.sheet.document())
    editor.sheet.undo()
    undone = ed.dump(editor.sheet.document())
    editor.sheet.undo()
    undone_both = ed.dump(editor.sheet.document())
    editor.win.done(0)
    window.close()
    assert shown == "# Capítulo 1\n\nPrimero: Uno.\n\nDos.\n\n<hr/>", shown
    assert undone == "# Capítulo 1\n\nPrimero: Uno.\n\nDos.", undone  # cambio a cambio
    assert undone_both == "# Capítulo 1\n\nUno.\n\nDos.", undone_both
    assert len(json.dumps(saved["editor_history"])) < 300, saved["editor_history"]  # solo lo cambiado


def test_window_editor_deleted_picture_back_by_undo():
    """Una ilustración quitada con Supr o Retroceso y vuelta con Ctrl+Z deja de salir tachada en el párrafo de al
    lado (los números de párrafo se corrían y se repintaba otro). Quitada, aceptada y vuelta con Ctrl+Z al reabrir
    el editor, es otra vez su imagen (antes, el texto «[Ilustración N]»: su bloque ya no estaba en el libro); el
    separador igual. «Código HTML» la enseña como <img>."""
    from lnc.ventana import app
    from lnc.editor import editor as ed
    from PySide6.QtCore import Qt, QUrl
    from PySide6.QtGui import QTextCursor, QTextDocument
    from PySide6.QtTest import QTest
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
    pix.clear_with(90)
    png = pix.tobytes("png")
    B = convert.Block
    book = [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("image", 1, image=png), B("p", 1, "Dos."),
            B("break", 1, "", image=png), B("p", 1, "Tres.")]

    def marks(doc):
        out, block = [], doc.firstBlock()
        while block.isValid():
            data = block.userData()
            if isinstance(data, ed.Changes) and (data.gone or data.above):
                out.append(block.text())
            block = block.next()
        return out
    stale = []
    for key, n in ((Qt.Key.Key_Delete, 1), (Qt.Key.Key_Backspace, 3)):  # Supr al final de «Uno.», Retroceso dos veces
        root, window, editor = editor_on(book, [0])
        editor.show_changes_action.setChecked(True)
        root.update()
        sheet, doc = editor.sheet, editor.sheet.document()
        cursor = QTextCursor(doc.findBlockByNumber(n))
        if n == 1:
            cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        sheet.setTextCursor(cursor)
        QTest.keyClick(sheet, key)
        if n == 3:
            QTest.keyClick(sheet, key)
        root.update()
        for _ in range(2):  # Retroceso dos veces: dos pasos
            QTest.keyClick(sheet, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
            root.update()
            root.update()
        stale.append((ed.dump(doc) == convert.section_text(window.book, 0, 6), marks(doc)))
        editor.win.done(0)
        window.close()
    reopened = {}
    for n in (2, 4):  # la ilustración, el separador
        root, window, editor = editor_on(book, [0])
        doc = editor.sheet.document()
        cursor = QTextCursor(doc.findBlockByNumber(n))
        cursor.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        editor.save()
        root.update()
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        editor.show_changes_action.setChecked(True)
        doc = editor.sheet.document()
        editor.sheet.undo()
        root.update()
        root.update()
        block = doc.findBlockByNumber(n)
        cursor = QTextCursor(block)
        cursor.movePosition(QTextCursor.MoveOperation.NextCharacter)
        name = cursor.charFormat().toImageFormat().name()
        image = doc.resource(QTextDocument.ResourceType.ImageResource, QUrl(name))
        shown = (ed.objects_of(block), image.width() if image is not None else 0, marks(doc), ed.to_code(ed.dump(doc)))
        editor.save()
        root.update()
        reopened[n] = (*shown, [b.kind for b in window.book.blocks])
        window.close()
    assert stale == [(True, []), (True, [])], stale
    objects, width, marked, code, kinds = reopened[2]
    assert objects and objects[0].startswith("Imagen") and width == 40 and marked == [], reopened[2]
    assert '<img src="' in code and "<!--" not in code, code
    assert kinds == ["heading", "p", "image", "p", "break", "p"], kinds
    objects, width, marked, code, kinds = reopened[4]  # el separador dibujado vuelve como separador
    assert objects and objects[0].startswith("Separador") and width == 40 and marked == [], reopened[4]
    assert '<img class="separador" src="' in code, code
    assert kinds == ["heading", "p", "image", "p", "break", "p"], kinds


def test_window_editor_moved_or_copied_picture_survives_accept():
    """Una ilustración movida dentro del capítulo (cortar y pegar) sigue siendo una ilustración al aceptar: se quedaba
    como un párrafo con el texto «[Ilustración N]» y la imagen se perdía. Al reabrir, deshacer el movimiento la
    devuelve a su sitio como imagen. Copiada y pegada donde ya está, no se repite."""
    from lnc.ventana import app
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCursor
    from PySide6.QtWidgets import QApplication
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
    pix.clear_with(90)
    png = pix.tobytes("png")
    B = convert.Block
    book = [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("image", 1, image=png), B("p", 1, "Dos."),
            B("p", 1, "Tres.")]
    out = {}
    for how in ("mover", "copiar"):
        root, window, editor = editor_on(book, [0])
        sheet, doc = editor.sheet, editor.sheet.document()
        c = QTextCursor(doc.findBlockByNumber(2))
        c.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
        sheet.setTextCursor(c)
        sheet.cut() if how == "mover" else sheet.copy()
        c = QTextCursor(doc.lastBlock())
        c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        c.insertBlock()
        sheet.setTextCursor(c)
        sheet.paste()
        root.update()
        editor.save()
        root.update()
        kinds = [(b.kind, b.image == png) for b in window.book.blocks]
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        for _ in range(3 if how == "mover" else 0):  # pegar, el Intro de antes y cortar
            editor.sheet.undo()
        root.update()
        doc = editor.sheet.document()
        out[how] = (kinds, [o for i in range(doc.blockCount()) for o in ed.objects_of(doc.findBlockByNumber(i))])
        editor.win.done(0)
        window.close()
    QApplication.clipboard().clear()  # con la imagen dentro, el Qt de pruebas (offscreen) se cae al salir
    assert out["mover"][0] == [("heading", False), ("p", False), ("p", False), ("p", False), ("image", True)], out
    assert out["mover"][1] and out["mover"][1][0].startswith("Imagen"), out
    # copiada y pegada donde ya está: no se repite (test_window_editor_copies_picture_for_other_programs)
    assert out["copiar"][0] == [("heading", False), ("p", False), ("image", True), ("p", False), ("p", False)], out


def test_window_editor_shows_format_changes():
    """«Mostrar cambios» marca una palabra puesta en cursiva (el texto sigue igual): antes solo se encendía la barra
    del margen y no se sabía qué había cambiado."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "El gato negro duerme.")], [0])
    editor.show_changes_action.setChecked(True)
    root.update()
    sheet = editor.sheet
    block = sheet.document().findBlockByNumber(1)
    c = QTextCursor(block)
    c.setPosition(block.position() + 3)
    c.setPosition(block.position() + 7, QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(c)
    sheet.toggle_italic()
    root.update()
    sheet.look.rehighlight()
    green = sorted({i for r in block.layout().formats() if r.format.background().style() != Qt.BrushStyle.NoBrush
                    for i in range(r.start, r.start + r.length)})
    editor.win.done(0)
    window.close()
    assert green == [3, 4, 5, 6], green


def test_window_editor_contents_rename_reaches_the_chapter_page():
    """Un título renombrado en «Contenido» sale así en la hoja de su capítulo (ya abierta o no), como un paso de
    deshacer de esa hoja; y uno renombrado en su capítulo sale así en «Contenido». Gana el último nombre escrito.
    Antes el capítulo seguía con el nombre viejo hasta aceptar. Lo cargado no cambia: el historial sigue al reabrir."""
    from lnc.ventana import app
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCharFormat, QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("heading", 1, "Capítulo 2"),
                                      B("p", 1, "Dos.")], [0, 2])

    def retitle(n, text):
        c = QTextCursor(editor.sheet.document().findBlockByNumber(n))
        c.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        c.insertText(text)
        root.update()

    def lines():
        return ed.dump(editor.sheet.document()).split("\n\n")

    retitle(0, "Capítulo 1: el viaje")  # en su capítulo
    editor.open_section(-1, -1)
    root.update()
    toc = lines()
    retitle(1, "Capítulo 2: la vuelta")  # en «Contenido»
    retitle(0, "Capítulo 1: la ida")
    editor.open_section(*window.section_bounds(2))
    root.update()
    second, second_undo = lines(), editor.sheet.document().isUndoAvailable()
    editor.sheet.undo()
    root.update()
    undone = lines()
    editor.sheet.redo()
    editor.open_section(*window.section_bounds(0))
    root.update()
    first = lines()
    c = QTextCursor(editor.sheet.document().findBlockByNumber(0))  # con cursiva: el título de la fila va sin ella
    c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    c.movePosition(QTextCursor.MoveOperation.Left, QTextCursor.MoveMode.KeepAnchor, 3)
    italic = QTextCharFormat()
    italic.setFontItalic(True)
    c.mergeCharFormat(italic)
    root.update()
    editor.save()
    root.update()
    titles = [window.tree.set("0", "title"), window.tree.set("2", "title")]
    editor = app.TextEditor(window, "2", *window.section_bounds(2))
    root.update()
    again, again_undo = ed.dump(editor.sheet.document()).split("\n\n"), editor.sheet.document().isUndoAvailable()
    editor.win.done(0)
    window.close()
    assert toc[0] == "# Capítulo 1: el viaje", toc
    assert second[0] == "# Capítulo 2: la vuelta" and second_undo, second
    assert undone[0] == "# Capítulo 2", undone
    assert first[0] == "# Capítulo 1: la ida", first
    assert titles == ["Capítulo 1: la ida", "Capítulo 2: la vuelta"], titles
    assert again[0] == "# Capítulo 2: la vuelta" and again_undo, again


def test_window_editor_backspace_and_delete_next_to_a_picture():
    """Retroceso al principio del párrafo de tras una ilustración la quita entera (Supr al final del de antes de un
    separador, igual), en un deshacer. Antes el párrafo se unía a ella: el texto salía centrado con la imagen y
    «Mostrar cambios» lo tachaba como quitado en el párrafo siguiente. Desde la ilustración hacia el texto, solo se
    mueve el cursor."""
    from lnc.editor import editor as ed
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
    pix.clear_with(90)
    png = pix.tobytes("png")
    B = convert.Block
    book = [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("image", 1, image=png), B("p", 1, "Dos."),
            B("break", 1, "", image=png), B("p", 1, "Tres.")]
    root, window, editor = editor_on(book, [0])
    editor.show_changes_action.setChecked(True)
    root.update()
    sheet, doc = editor.sheet, editor.sheet.document()
    loaded = ed.dump(doc)

    def key(n, k, end=False):
        c = QTextCursor(doc.findBlockByNumber(n))
        if end:
            c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        sheet.setTextCursor(c)
        QTest.keyClick(sheet, k)
        root.update()
    key(3, Qt.Key.Key_Backspace)  # tras la ilustración
    after_back = ed.dump(doc)
    root.update()
    sheet.look.rehighlight()
    marks = {}
    block = doc.firstBlock()
    while block.isValid():
        data = block.userData()
        if isinstance(data, ed.Changes) and (data.above or data.gone):
            marks[block.text()] = [a[3] for a in data.above] + [g[3] for g in data.gone]
        block = block.next()
    sheet.undo()
    root.update()
    undone = ed.dump(doc)
    key(3, Qt.Key.Key_Delete, end=True)  # antes del separador
    after_delete = ed.dump(doc)
    sheet.undo()
    key(2, Qt.Key.Key_Backspace)  # desde la ilustración: al final de «Uno.», sin cambiar nada
    moved = (ed.dump(doc), sheet.textCursor().block().text(), sheet.textCursor().atBlockEnd())
    # tras la imagen, Retroceso la borra y queda su párrafo vacío; lo escrito en él es nuevo, no la ilustración
    # cambiada (se tachaba el texto «[Ilustración 2]» y no se contaba como quitada)
    key(2, Qt.Key.Key_Backspace, end=True)
    QTest.keyClicks(sheet, "hola")
    root.update()
    root.update()
    sheet.look.rehighlight()
    data = doc.findBlockByNumber(2).userData()
    typed = ([a[3] for a in data.above], [g[3] for g in data.gone]) if isinstance(data, ed.Changes) else None
    editor.win.done(0)
    window.close()
    assert after_back == "# Capítulo 1\n\nUno.\n\nDos.\n\n[Separador 4]\n\nTres.", after_back
    assert marks == {"Dos.": ["[Ilustración]"]}, marks
    assert undone == loaded, undone
    assert after_delete == "# Capítulo 1\n\nUno.\n\n[Ilustración 2]\n\nDos.\n\nTres.", after_delete
    assert moved == (loaded, "Uno.", True), moved
    assert typed == (["[Ilustración]"], []), typed


def test_window_editor_whole_removals_in_every_view():
    """Lo quitado entero va con lo que lo seguía: delante de una ilustración, con ella (no con el texto de tras
    ella); tras el último párrafo, debajo de él; el capítulo entero quitado, debajo de lo que queda; un párrafo
    vaciado (queda su línea vacía), también. «Código HTML» y
    la hoja web lo enseñan también (antes solo la hoja)."""
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCursor
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
    pix.clear_with(90)
    B = convert.Block
    book = [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno dos."), B("p", 1, "Tres cuatro."),
            B("image", 1, image=pix.tobytes("png")), B("p", 1, "Cinco seis."), B("p", 1, "Siete.")]

    def marks(doc):
        out, block = {}, doc.firstBlock()
        while block.isValid():
            data = block.userData()
            if isinstance(data, ed.Changes) and (data.above or data.below):
                out[block.text().replace("￼", "OBJ")] = ([a[3] for a in data.above], data.below)
            block = block.next()
        return out

    def run(action, code=False, late=False):
        root, window, editor = editor_on(book, [0])
        editor.show_changes_action.setChecked(not late)
        root.update()
        doc = editor.sheet.document()
        action(doc)
        for _ in range(2):
            root.update()
        editor.sheet.look.rehighlight()
        out = [marks(doc), editor.web_changes()[2]]
        if code:
            editor.toggle_code()
            root.update()
            editor.show_changes_action.setChecked(True)  # con late, se enciende ya en el código
            root.update()
            out.append(marks(editor.code.document()))
            # vuelto a escribir en el código: deja de estar quitado también allí
            line = next(b for b in (editor.code.document().findBlockByNumber(i)
                                    for i in range(editor.code.document().blockCount())) if "<img" in b.text())
            QTextCursor(line).insertText("<p>Tres cuatro.</p>\n")
            editor.apply_code_live()
            root.update()
            out.append(marks(editor.code.document()))
        editor.win.done(0)
        window.close()
        return out

    def remove(n):
        def go(doc):
            c = QTextCursor(doc.findBlockByNumber(n))
            c.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
            c.removeSelectedText()
        return go

    def last(doc):
        c = QTextCursor(doc.lastBlock().previous())
        c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        c.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
        c.removeSelectedText()

    def everything(doc):
        c = QTextCursor(doc)
        c.select(QTextCursor.SelectionType.Document)
        c.removeSelectedText()
    def emptied(doc):  # su texto borrado, la línea vacía queda: está quitado (no se guarda), no sin cambios
        c = QTextCursor(doc.findBlockByNumber(4))
        c.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        c.removeSelectedText()
    sheet, web, code, retyped = run(remove(2), code=True)
    late = run(remove(2), code=True, late=True)[2]
    empty, _ = run(emptied)
    end, _ = run(last)
    gone, _ = run(everything)
    assert sheet == {"OBJ": (["Tres cuatro."], "")}, sheet
    assert web == [[2, "Tres cuatro.", 2, ""]], web
    assert code == {'<img src="ilustracion-3.jpg" alt=""/>': (["<p>Tres cuatro.</p>"], "")}, code
    assert retyped == {}, retyped
    assert late == code, late
    assert empty == {"Siete.": (["Cinco seis."], "")}, empty
    assert end == {"Cinco seis.": ([], "Siete.")}, end
    assert gone == {"": ([], "Capítulo 1 ¶ Uno dos. ¶ Tres cuatro. ¶ [Ilustración] ¶ Cinco seis. ¶ Siete.")}, gone


def test_window_editor_original_box_of_paragraph_back_by_undo():
    """Un párrafo quitado, aceptado y vuelto con Ctrl+Z al reabrir el editor ya no está en el libro: el panel
    «Original» lo busca en la página por su texto. Antes recuadraba el párrafo de antes."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    texts = ["Capitulo uno", "Maestro Light pasa algo pregunto Mei.", "No no es un problema serio pero me detuve.",
             "Un excedente de cartas Normales."]
    root, window = visible_window()
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100 + 30 * i, t, 11, "helv") for i, t in enumerate(texts)])
    window.pdf = TMP / f"original-{time_ns()}.pdf"
    doc.save(window.pdf)
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, texts[0])]
                                  + [convert.Block("p", 1, t) for t in texts[1:]], [0]))
    window.tree.selection_set("0")
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    cursor = QTextCursor(editor.sheet.document().findBlockByNumber(2))
    cursor.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
    cursor.removeSelectedText()
    editor.save()
    root.update()
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    editor.sheet.undo()
    editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().findBlockByNumber(2)))
    root.update()
    editor.drawn = None
    editor.draw_source()
    boxed = window.pdf_doc[0].get_text("text", clip=editor.box).split()[:3] if editor.box else None
    editor.win.done(0)
    window.close()
    assert boxed == ["No", "no", "es"], boxed


def test_window_editor_keys_with_focus_on_the_original():
    """Tras un clic en el panel «Original» (el foco en él), Ctrl+Z, Ctrl+Y y los demás atajos de la hoja siguen
    yendo a la hoja: antes no hacían nada hasta volver a pulsar en la hoja."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno.")], [0])
    cursor = QTextCursor(editor.sheet.document().findBlockByNumber(1))
    cursor.insertText("Nuevo ")
    editor.win.activateWindow()
    editor.canvas.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
    editor.canvas.setFocus()
    root.update()
    focus = QApplication.focusWidget()
    QTest.keyClick(focus, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    undone = editor.sheet.document().findBlockByNumber(1).text()
    QTest.keyClick(focus, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    redone = editor.sheet.document().findBlockByNumber(1).text()
    editor.win.done(0)
    window.close()
    assert focus is not None and editor.side.isAncestorOf(focus), focus
    assert undone == "Uno." and redone == "Nuevo Uno.", (undone, redone)


def test_window_editor_undo_redo_each_step_after_restart():
    """Tras aceptar y cerrar la aplicación, el deshacer del editor va cambio a cambio (antes todo lo de una vez en un
    solo paso), el rehacer llega hasta el último, lo que quedó por rehacer se sigue pudiendo rehacer y «Mostrar
    cambios» marca lo cambiado otras veces frente al principio."""
    from lnc.ventana import app
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos."),
                                      B("p", 2, "Tres.")], [0])

    def type_at(n, text):
        cursor = QTextCursor(editor.sheet.document().findBlockByNumber(n))
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        cursor.insertText(text)
        root.update()

    def restart():  # aceptar, cerrar la aplicación (la revisión en disco) y volver a abrir el editor
        editor.save()
        root.update()
        saved = json.loads(json.dumps(window.review_state()))
        window.editor_history = {}
        window.book.blocks, window.book.candidates = list(window.pristine[0]), list(window.pristine[1])
        window.load_review(saved)
        return app.TextEditor(window, "0", *window.section_bounds(0))

    def walk(step, can):
        out = []
        while can():
            step()
            root.update()
            out.append(ed.dump(editor.sheet.document()).split("\n\n")[1:])
        return out
    type_at(1, " a")
    type_at(2, " b")
    type_at(3, " c")
    editor = restart()
    editor.show_changes_action.setChecked(True)
    root.update()
    marked = [b.text() for b in editor.sheet.changed_blocks()]
    doc = editor.sheet.document()
    undone = walk(editor.sheet.undo, doc.isUndoAvailable)
    redone = walk(editor.sheet.redo, doc.isRedoAvailable)
    editor.sheet.undo()  # se deja uno por rehacer
    editor = restart()
    doc = editor.sheet.document()
    shown = ed.dump(doc).split("\n\n")[1:]
    redo_after = walk(editor.sheet.redo, doc.isRedoAvailable)
    editor.win.done(0)
    window.close()
    assert marked == ["Uno. a", "Dos. b", "Tres. c"], marked
    assert undone == [["Uno. a", "Dos. b", "Tres."], ["Uno. a", "Dos.", "Tres."], ["Uno.", "Dos.", "Tres."]], undone
    assert redone == [["Uno. a", "Dos.", "Tres."], ["Uno. a", "Dos. b", "Tres."], ["Uno. a", "Dos. b", "Tres. c"]], \
        redone
    assert shown == ["Uno. a", "Dos. b", "Tres."], shown
    assert redo_after == [["Uno. a", "Dos. b", "Tres. c"]], redo_after


def test_window_editor_accept_with_steps_that_change_nothing():
    """Aceptar con pasos del deshacer que no cambian el texto (insertar una imagen deja varios) antes y después de uno
    que sí: daba «Algo falló» (IndexError en history_add, la posición de ahora salía de la lista) y no se cerraba."""
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextBlockFormat, QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos.")], [0])
    doc = editor.sheet.document()

    def nothing():  # un paso del deshacer que no cambia lo que se guarda: una propiedad que no se vuelca
        f = QTextBlockFormat()
        f.setProperty(QTextBlockFormat.Property.UserProperty + 90, doc.availableUndoSteps())
        QTextCursor(doc.findBlockByNumber(2)).mergeBlockFormat(f)
    nothing()
    nothing()
    cursor = QTextCursor(doc.findBlockByNumber(1))
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    cursor.insertText(" a")
    nothing()
    root.update()
    errors = []
    try:
        editor.save()
    except IndexError as e:
        errors.append(e)
    root.update()
    saved = window.book.blocks[1].html
    editor = window.text_editor or sys.modules["lnc.ventana.app"].TextEditor(window, "0", *window.section_bounds(0))
    editor.sheet.undo()
    root.update()
    undone = ed.dump(editor.sheet.document()).split("\n\n")[1:]
    editor.win.done(0)
    window.close()
    assert not errors, errors
    assert saved == "Uno. a", saved
    assert undone == ["Uno.", "Dos."], undone


def test_window_editor_noop_format_adds_no_undo():
    """Una orden de formato que no cambia nada (alinear a la izquierda lo que ya está a la izquierda, centrar dos
    veces, quitar recuadro/lista inexistente, etc.) no crea un paso de deshacer: un solo Ctrl+Z deshace el cambio real anterior."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Párrafo uno."), B("p", 2, "Párrafo dos.")], [0])
    doc = editor.sheet.document()
    block = doc.findBlockByNumber(1)

    # 1. Cambio real de texto
    cursor = QTextCursor(block)
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    cursor.insertText(" Editado.")
    root.update()
    assert block.text() == "Párrafo uno. Editado."

    # 2. Alinear a la izquierda un párrafo que ya está a la izquierda (no-op)
    editor.sheet.setTextCursor(QTextCursor(block))
    editor.do("set_align", None)
    root.update()

    # Un solo Ctrl+Z / undo debe deshacer el cambio real de texto
    editor.do("undo")
    root.update()
    assert block.text() == "Párrafo uno."

    # 3. Rehacer el cambio de texto para probar con formato centrado
    editor.do("redo")
    root.update()
    assert block.text() == "Párrafo uno. Editado."

    # 4. Centrar el párrafo (cambio real de formato: 1 paso de deshacer)
    editor.do("set_align", "center")
    root.update()
    assert editor.sheet.is_centered()

    # 5. Centrarlo otra vez (orden no-op: ya está centrado)
    editor.do("set_align", "center")
    root.update()
    assert editor.sheet.is_centered()

    # 6. Otras órdenes no-op sobre el mismo párrafo para verificar que tampoco añaden pasos
    editor.do("set_frame", None)  # ya está fuera de recuadro
    editor.do("set_list", None)   # ya está fuera de lista
    root.update()

    # Un solo deshacer revierte el centrado real (vuelve a la izquierda)
    editor.do("undo")
    root.update()
    assert not editor.sheet.is_centered()

    # El siguiente deshacer revierte el texto real
    editor.do("undo")
    root.update()
    assert block.text() == "Párrafo uno."

    # 7. Selección múltiple: alinear a la izquierda dos párrafos que ya están a la izquierda no añade pasos
    b2 = doc.findBlockByNumber(2)
    cur = QTextCursor(doc)
    cur.setPosition(block.position())
    cur.setPosition(b2.position() + b2.length() - 1, QTextCursor.MoveMode.KeepAnchor)
    editor.sheet.setTextCursor(cur)
    editor.do("set_align", None)
    root.update()
    # Rehacer debe seguir disponible para rehacer el texto real si no se introdujo ningún paso no-op
    assert editor.redo_btn.isEnabled()
    editor.do("redo")
    root.update()
    assert block.text() == "Párrafo uno. Editado."

    editor.win.done(0)
    window.close()


def test_window_editor_undo_after_accepting_a_scene_break_or_picture():
    """Tras poner un separador de escena o una imagen nueva y aceptar, al reabrir el editor Ctrl+Z los quita: la hoja
    los enseña como [Separador N] e [Ilustración N], no como se escribieron («* * *», [Imagen x.jpg]), y el deshacer
    guardado no se encontraba (Deshacer apagado)."""
    from lnc.ventana import app
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 30), False)
    pix.clear_with(90)
    out = {}
    for kind in ("separador", "imagen"):
        root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos.")], [0])
        editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().findBlockByNumber(1)))
        editor.sheet.insert_break() if kind == "separador" else editor.sheet.insert_picture(pix.tobytes("jpg"))
        root.update()
        editor.save()
        root.update()
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        doc = editor.sheet.document()
        shown = convert.TOKEN.sub(r"[\1]", ed.dump(doc)).split("\n\n")[1:]
        can_undo = doc.isUndoAvailable()
        editor.sheet.undo()
        root.update()
        out[kind] = (shown, can_undo, ed.dump(doc).split("\n\n")[1:])
        editor.win.done(0)
        window.close()
    mark = {"separador": "[Separador]", "imagen": "[Ilustración]"}
    for kind, (shown, can_undo, undone) in out.items():
        assert shown == ["Uno.", mark[kind], "Dos."], (kind, shown)
        assert can_undo, kind
        assert undone == ["Uno.", "Dos."], (kind, undone)


def test_window_editor_reopened_paragraphs_keep_their_blocks():
    """Al reabrir el editor con el deshacer de otra vez, la hoja se rehace versión a versión y un párrafo heredaba el
    bloque del libro de otro: el panel «Original» enseñaba la página de otro párrafo. Cada uno, el suyo."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos."),
                                      B("p", 3, "Tres.")], [0])
    doc = editor.sheet.document()
    cursor = QTextCursor(doc.findBlockByNumber(1))
    cursor.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
    cursor.removeSelectedText()  # «Uno.» fuera
    cursor = QTextCursor(doc.lastBlock())
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    cursor.insertBlock()
    cursor.insertText("Nuevo.")
    root.update()
    editor.save()
    root.update()
    blocks = [b.html for b in window.book.blocks]
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    doc = editor.sheet.document()
    sources, block = {}, doc.firstBlock()
    while block.isValid():
        sources[block.text()] = editor.sheet.current_source(block)
        block = block.next()
    undo = doc.isUndoAvailable()
    editor.win.done(0)
    window.close()
    assert undo
    assert {text: blocks[k] for text, k in sources.items() if k is not None} == {
        "Capítulo 1": "Capítulo 1", "Dos.": "Dos.", "Tres.": "Tres.", "Nuevo.": "Nuevo."}, (sources, blocks)


def test_editor_draft_recovers_after_crash():
    """El editor escribe un borrador con lo cambiado; si la aplicación se cerró sin aceptar, al abrirlo otra vez
    ofrece recuperarlo: vuelve el texto, el cambio se ve como cambio (F7) y el párrafo igual conserva su página.
    Con el libro cambiado desde entonces, esa sección no se recupera y se avisa. Aceptar borra el borrador, y sin
    cambios no se deja ninguno."""
    from lnc.ventana import app
    from lnc.util import sidefiles
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Primer párrafo."), B("p", 2, "Segundo párrafo.")]
    root, window, editor = editor_on(blocks, [0])
    path = sidefiles.draft_path(window.pdf)
    editor.write_draft()
    none_clean = not path.exists()
    c = editor.sheet.textCursor()
    c.setPosition(editor.sheet.document().findBlockByNumber(2).position())
    c.insertText("Nuevo. ")
    editor.write_draft()
    draft = path.read_text(encoding="utf-8")
    editor.win.done(0)  # cerrar sin aceptar: el borrador se va
    closed_drops = not path.exists()
    asked, infos = [], []
    saved = app.messagebox.askyesno, app.messagebox.showinfo
    app.messagebox.askyesno = lambda title, message, **kw: asked.append(message) or True
    app.messagebox.showinfo = lambda title, message, **kw: infos.append(message)
    try:
        path.write_text(draft, encoding="utf-8")  # como si la aplicación se hubiera cerrado de golpe
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        recovered = editor.sheet.content().split("\n\n")
        changed = [b.blockNumber() for b in editor.sheet.changed_blocks()]
        dirty = editor.dirty()
        editor.save()
        saved_text = [convert._plain(b) for b in window.book.blocks]
        kept_page = window.book.blocks[1].page
        accept_drops = not path.exists()
        path.write_text(draft.replace("Primer párrafo.", "Otro texto."), encoding="utf-8")
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        stale = editor.sheet.content()
        editor.win.done(0)
    finally:
        app.messagebox.askyesno, app.messagebox.showinfo = saved
        window.close()
    assert none_clean and closed_drops, (none_clean, closed_drops)
    assert len(asked) == 2 and "¿Recuperarlos?" in asked[0], asked
    assert recovered == ["# Capítulo 1", "Primer párrafo.", "Nuevo. Segundo párrafo."], recovered
    assert changed == [2] and dirty, (changed, dirty)
    assert saved_text == ["Capítulo 1", "Primer párrafo.", "Nuevo. Segundo párrafo."] and kept_page == 1, saved_text
    assert accept_drops
    assert "Otro texto." not in stale and infos and "el libro cambió" in infos[0], (stale, infos)


def test_editor_draft_keeps_types_contents_and_page_header():
    """El borrador solo guardaba el texto de los capítulos: un Capítulo → Subtítulo, un renombrado en «Contenido» y
    la cabecera editada en «Código HTML» se perdían si la aplicación se cerraba sin aceptar. Ahora vuelven, y con
    «Deshacer de todo el libro» lo recuperado se deshace como lo demás."""
    from lnc.ventana import app
    from lnc.util import sidefiles
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("heading", 2, "Parte dos"), B("p", 2, "Dos.")]
    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0, 2]))
    path = sidefiles.draft_path(window.pdf)
    asked = []
    saved = app.messagebox.askyesno
    app.messagebox.askyesno = lambda title, message, **kw: asked.append(message) or True
    try:
        editor = app.TextEditor(window, "2", *window.section_bounds(2))
        editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().firstBlock()))
        editor.sheet.set_heading("Subtítulo")  # solo el tipo
        editor.show_view(1)  # la cabecera de la página: otro <title>
        root.update()
        code = editor.code.toPlainText()
        cursor = editor.code.document().find("Parte dos</title>")
        cursor.insertText("Parte 2</title>")
        editor.show_view(0)
        root.update()
        editor.open_section(-1, -1)  # «Contenido»: renombrar el capítulo 1
        cursor = QTextCursor(editor.sheet.document().firstBlock())
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        cursor.insertText(" bis")
        editor.write_draft()
        written = path.exists()
        draft = path.read_text(encoding="utf-8") if written else ""
        editor.win.done(0)
        path.write_text(draft, encoding="utf-8")  # como si la aplicación se hubiera cerrado de golpe
        window.settings["editor_undo"] = app.UNDO_SCOPES[1]
        editor = app.TextEditor(window, "2", *window.section_bounds(2))
        level = editor.sheet.heading_level()
        shell = editor.shells.get(window.section_bounds(2))
        toc = editor.sheet.dumped(editor.pages[(-1, -1)]["doc"]) if (-1, -1) in editor.pages else ""
        editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().lastBlock()))
        editor.sheet.textCursor().insertText(" más")
        steps = list(editor.book_undo)
        editor.save()
        rows = {window.tree.set(i, "title"): window.tree.set(i, "inc") for i in window.tree.get_children()}
        head = window.book.blocks[2].shell
    finally:
        app.messagebox.askyesno = saved
        window.close()
    assert "<title>Parte dos</title>" in code, code[:300]
    assert written and asked, (written, asked)
    assert level == "Subtítulo" and shell and "Parte 2" in shell[1], (level, shell)
    assert "Capítulo 1 bis" in toc, toc
    assert steps[-1:] == [(2, 4)], steps  # lo escrito en lo recuperado, en «Deshacer de todo el libro»
    assert rows.get("Parte dos") == app.OFF and "Capítulo 1 bis" in rows, rows
    assert head and "Parte 2" in head[1], head


def test_editor_draft_written_while_spelling_repaints():
    """La ortografía repinta la hoja y avisa de cambios sin parar mientras revisa el libro: el borrador se escribe
    igual a los 5 s del primer cambio, no espera a que la hoja se quede quieta (con ella, nunca se escribía)."""
    from PySide6.QtTest import QTest
    from lnc.ventana import app
    from lnc.editor import texteditor
    from lnc.util import sidefiles

    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno.")], [0])
    draft_ms, texteditor.window.DRAFT_MS = texteditor.window.DRAFT_MS, 500  # con la espera real (5 s) la prueba tardaba 6 s
    try:
        QTest.keyClicks(editor.sheet, "hola ")
        for _ in range(15):  # 1,5 s de repintados, uno cada 100 ms: más que la espera del borrador
            editor.sheet.textChanged.emit()
            QTest.qWait(100)
    finally:
        texteditor.window.DRAFT_MS = draft_ms
    written = sidefiles.draft_path(window.pdf).exists()
    editor.win.done(0)
    window.close()
    assert written, "el borrador no se escribió mientras la hoja avisaba de cambios"


def test_editor_resume_bar_goes_where_you_left():
    """Al cerrar el editor se recuerda el párrafo del cursor, también en la revisión; abrirlo en otro capítulo
    ofrece «Lo dejaste en «Capítulo 2»» e «Ir allí» lleva a ese párrafo. En el mismo capítulo no sale la barra."""
    from PySide6.QtGui import QTextCursor
    from lnc.ventana import app

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("heading", 2, "Capítulo 2"), B("p", 2, "Dos."),
              B("p", 2, "Tres.")]
    root, window, editor = editor_on(blocks, [0, 2])
    editor.open_section(*window.section_bounds(2), 4)
    editor.win.done(0)
    remembered = window.editor_at
    saved = window.review_state()["editor_at"]
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    shown = not editor.resume_frame.isHidden() and "«Capítulo 2»" in editor.resume_label.text()
    editor.resume_go.click()
    went = editor.current == window.section_bounds(2) and editor.sheet.current_source() == 4
    hidden_after = editor.resume_frame.isHidden()
    editor.win.done(0)
    editor = app.TextEditor(window, "2", *window.section_bounds(2))
    same_chapter = editor.resume_frame.isHidden()
    editor.win.done(0)
    window.close()
    assert remembered == 4 and saved == 4, (remembered, saved)
    assert shown and went and hidden_after and same_chapter, (shown, went, hidden_after, same_chapter)


def test_window_editor_split_back_keeps_paragraph_source():
    """Unir dos párrafos (Retroceso) y volver a partirlos (Intro) donde estaban: el segundo recupera su origen, la
    vista del PDF lo recuadra a él y no al primero, y se guarda como estaba (sin cambios). Ctrl+Z deshace todo."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    from lnc.editor import editor as ed

    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Primer párrafo."),
                                      B("p", 2, "Segundo párrafo."), B("p", 3, "Tercero.")], [0])
    sheet = editor.sheet
    before = sheet.content()
    second = sheet.document().findBlockByNumber(2)
    cursor = QTextCursor(second)
    sheet.setTextCursor(cursor)
    QTest.keyClick(sheet, Qt.Key.Key_Backspace)  # une «Segundo» al primero
    root.update()
    joined = sheet.document().blockCount()
    QTest.keyClick(sheet, Qt.Key.Key_Return)  # lo vuelve a partir en el mismo sitio
    root.update()
    block = sheet.textCursor().block()
    source, shown = ed.source_of(block), editor.source_block()
    changed = [b.text() for b in sheet.changed_blocks()]
    after = sheet.content()
    for _ in range(2):
        QTest.keyClick(sheet, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    undone = sheet.content()
    editor.win.done(0)
    window.close()
    assert joined == 3 and block.text() == "Segundo párrafo.", (joined, block.text())
    assert source == 2 and shown == 2, (source, shown)
    assert changed == [] and after == before, (changed, after)
    assert undone == before, undone


def test_window_editor_joined_paragraphs_box_both():
    """Dos párrafos unidos en el editor: la vista del PDF recuadra los dos originales, no solo el primero. Un
    párrafo borrado no entra en el recuadro del anterior."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest

    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"),
                                      B("p", 1, "Primer párrafo.", rect=(72, 100, 300, 120)),
                                      B("p", 1, "Segundo párrafo.", rect=(80, 130, 320, 150)),
                                      B("p", 1, "Tercero.", rect=(72, 160, 200, 180)),
                                      B("p", 1, "Cuarto.", rect=(72, 190, 200, 210))], [0])
    sheet = editor.sheet
    sheet.setTextCursor(QTextCursor(sheet.document().findBlockByNumber(2)))
    QTest.keyClick(sheet, Qt.Key.Key_Backspace)  # «Segundo» se une a «Primer»
    root.update()
    editor.draw_source()
    joined = tuple(editor.box) if editor.box else None
    cursor = QTextCursor(sheet.document().findBlockByNumber(2))  # «Tercero»: se borra entero
    cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
    cursor.removeSelectedText()
    sheet.setTextCursor(QTextCursor(sheet.document().findBlockByNumber(1)))
    root.update()
    editor.draw_source()
    after_delete = tuple(editor.box) if editor.box else None
    editor.win.done(0)
    window.close()
    assert joined == (72, 100, 320, 150), joined
    assert after_delete == (72, 100, 320, 150), after_delete


def test_history_and_draft_from_before_escaped_attributes_still_match():
    """Hasta PR #58 section_text daba los atributos sin escapar («?a=1&b=2»); ahora «&amp;». El deshacer guardado
    entonces y un borrador de entonces siguen encajando con el capítulo de ahora."""
    from lnc.editor.texteditor import history
    old = 'Ver <a href="https://e.com/?a=1&b=2">web</a>.\n\nOtro párrafo.'
    new = 'Ver <a href="https://e.com/?a=1&amp;b=2">web</a>.\n\nOtro párrafo.'
    assert history._history_key(old) == history._history_key(new)
    assert history.same_tags('<span title="La &quot;A&quot;">x</span> &lt;b> y &amp;') == \
        '<span title="La "A"">x</span> &lt;b> y &amp;'  # el texto fuera de las etiquetas, igual
    stored = {}
    history.history_add(stored, [old, old + "\n\nNuevo."], 1, old)
    entry = history.history_entry(stored, new + "\n\nNuevo.")
    assert entry is not None and entry[1] == 1, entry


def test_editor_says_once_when_a_chapter_has_scripts():
    """La vista no ejecuta el JavaScript del libro: si el capítulo lo trae, la barra lo dice una vez por capítulo
    (el EPUB lo conserva); sin <script>, nada."""
    from types import SimpleNamespace
    from lnc.editor.texteditor.side_panel import SidePanelMixin
    said = []
    ed = SimpleNamespace(current=(3, 9), tell=said.append)
    SidePanelMixin.note_scripts(ed, b"<html><body><p>Hola</p></body></html>")
    SidePanelMixin.note_scripts(ed, b"<html><head><SCRIPT src='a.js'/></head></html>")
    SidePanelMixin.note_scripts(ed, b"<script>x()</script>")
    ed.current = (9, 12)
    SidePanelMixin.note_scripts(ed, b"<script>x()</script>")
    SidePanelMixin.note_scripts(ed, None)
    assert len(said) == 2 and "JavaScript" in said[0], said


def test_old_history_shows_untouched_link_as_unchanged():
    """El deshacer guardado antes de PR #58 trae los atributos sin escapar («?a=1&b=2»). Al reabrir, sus versiones
    pasan al formato de ahora («&amp;b=2»): «Mostrar cambios» ya no marca como cambiado el párrafo del enlace, que no
    se tocó, y sí el que cambió. Un borrador de entonces igual."""
    from lnc.ventana import app
    from lnc.editor.texteditor import history
    from lnc.editor import editor as ed
    B = convert.Block
    link = 'Ver <a href="https://e.com/?a=1&amp;b=2">web</a>.'
    # el libro de ahora: el enlace se quitó en una sesión de antes, que guardó su deshacer
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Ver web."), B("p", 1, "Uno.")], [0])
    try:
        editor.win.done(0)
        now = convert.section_text(window.book, 0, 3)
        old_first = now.replace("Ver web.", history.same_tags(link))  # como lo guardaba la versión de antes
        history.history_add(window.editor_history, [old_first, now], 1, old_first)
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        editor.sheet.undo()  # Ctrl+Z hasta el principio: la hoja vuelve a tener el enlace
        root.update()
        back = [x for x in ed.dump(editor.sheet.document()).split("\n\n") if x.strip()]
        baseline = editor.sheet.look.baseline
        editor.win.done(0)
    finally:
        window.close()
    assert link in back, back
    # «Mostrar cambios» compara con el principio: el enlace es igual, no un cambio
    assert [x for x in back if x not in baseline] == [], (back, baseline)
    assert history.escaped_tags('<a href="?a=1&b=2" title="x &amp; y">a & b</a>') == \
        '<a href="?a=1&amp;b=2" title="x &amp; y">a & b</a>'  # solo dentro de etiquetas, y sin escapar dos veces


def test_window_all_changes_shows_a_table_apart_from_the_paragraph_above():
    """«Ver todos los cambios» con un párrafo cambiado y una tabla nueva debajo: salía un solo cambio, el párrafo de
    antes frente a la tabla y el párrafo de ahora. Ahora son dos: el párrafo con su cambio y la tabla puesta sola."""
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "La historia comenzó."),
                                      B("p", 1, "Dos.")], [0])
    block = editor.sheet.document().findBlockByNumber(1)
    cursor = QTextCursor(block)
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    cursor.insertText(" kkk")
    editor.sheet.setTextCursor(QTextCursor(block))
    editor.sheet.set_table([["Columna 1", "Columna 2"], ["Celda 1", "Celda 2"]], head=True)
    found = editor.all_changes()
    editor.win.done(0)
    window.close()
    diffs = found[0][3]
    assert [(before, after.split("\n")[0]) for before, after, _ in diffs] == [
        ("La historia comenzó.", "La historia comenzó. kkk"), ("", "<tabla cabecera>Columna 1 | Columna 2")], diffs
    assert diffs[1][1].count("<tabla") == 2 and diffs[1][2] == diffs[0][2] + 1, diffs


def test_window_web_sheet_menu_offers_the_table_actions():
    """Clic derecho en una tabla de la hoja web: «Editar tabla…», «Quitar tabla» y el submenú «Tabla», como en la
    hoja de Qt; antes solo los tenía la cinta. «Quitar tabla» quita la del cursor (el de la web, que on_sheet trae)."""
    from PySide6.QtGui import QTextCursor
    from PySide6.QtWidgets import QMenu
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 1, "Dos.")], [0])
    editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().findBlockByNumber(1)))
    editor.sheet.set_table([["A", "B"], ["C", "D"]], head=False)
    menu = QMenu(editor.win)
    editor.web_menu_more(menu, {"home": 2}, "A", "")
    names = [a.text() for a in menu.actions()]
    sub = next((a.menu() for a in menu.actions() if a.text() == "Tabla"), None)
    inner = [a.text() for a in sub.actions()] if sub else []
    plain = QMenu(editor.win)
    editor.web_menu_more(plain, {"home": 1}, "Uno", "")
    outside = [a.text() for a in plain.actions()]
    next(a for a in menu.actions() if a.text() == "Quitar tabla").trigger()
    after = editor.sheet.content()
    editor.win.done(0)
    window.close()
    assert "Editar tabla…" in names and "Quitar tabla" in names and "Insertar fila abajo" in inner, (names, inner)
    assert "Quitar tabla" not in outside, outside
    assert "tabla" not in after and "Uno." in after and "Dos." in after, after


def test_reopened_editor_backspace_and_delete_still_work():
    """Reabierto (ventana reutilizada), Retroceso y Supr en la hoja funcionan: el reinicio de la sesión ponía
    sheet.table_key = None, que tapaba el método y cada tecla daba «'NoneType' object is not callable»."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest

    _, window = visible_window()
    editor_book(window)
    window.tree.selection_set("0")
    ed = window.edit_text()
    try:
        assert ed.win.close()
        again = window.edit_text()
        assert again is ed
        doc = ed.sheet.document()
        block = doc.findBlockByNumber(1)
        before = block.text()
        cursor = QTextCursor(block)
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        ed.sheet.setTextCursor(cursor)
        QTest.keyClick(ed.sheet, Qt.Key.Key_Backspace)
        assert doc.findBlockByNumber(1).text() == before[:-1]
        ed.sheet.setTextCursor(QTextCursor(doc.findBlockByNumber(1)))
        QTest.keyClick(ed.sheet, Qt.Key.Key_Delete)
        assert doc.findBlockByNumber(1).text() == before[1:-1]
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_window_all_changes_shows_format_returns_and_frames():
    """«Ver todos los cambios»: poner negrita o color no salía (el texto era igual); volver a un párrafo tras cambiar
    otro contaba un solo cambio; y un recuadro salía como texto suelto. Ahora el formato se ve y se nombra, cada
    vuelta a un párrafo es otro cambio y el recuadro sale en su caja con sus colores."""
    from lnc.ventana import app
    from lnc.qt import theme
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno dos tres."),
                                      B("p", 1, "Cuatro cinco."), B("p", 1, "Seis.")], [0])
    sheet = editor.sheet

    def pick(n, start, end):
        block = sheet.document().findBlockByNumber(n)
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + start)
        cursor.setPosition(block.position() + end, QTextCursor.MoveMode.KeepAnchor)
        sheet.setTextCursor(cursor)

    pick(1, 4, 7)
    sheet.toggle_bold()
    pick(2, 0, 0)
    sheet.textCursor().insertText("Hola ")
    pick(1, 0, 3)
    sheet.set_color("#c00000")
    pick(3, 0, 2)
    sheet.set_frame("carta")
    found = editor.all_changes()
    editor.show_all_changes()
    view = editor.changes_window.findChild(app.QTextBrowser)
    shown, page = view.toPlainText(), view.toHtml()
    editor.changes_window.close()
    editor.win.done(0)
    window.close()
    diffs = found[0][3]
    assert [(before, after) for before, after, _ in diffs] == [
        ("Uno dos tres.", "Uno <b>dos</b> tres."),
        ("Uno <b>dos</b> tres.", '<span style="color: #c00000">Uno</span> <b>dos</b> tres.'),
        ("Cuatro cinco.", "Hola Cuatro cinco."), ("Seis.", "<marco carta>Seis.")], diffs
    assert "4 cambios" in shown and "negrita" in shown and "color de letra" in shown, shown
    assert "<marco" not in shown and "<b>" not in shown, shown
    assert "font-weight:700" in page.replace(" ", "") and "#c00000" in page, page
    assert theme.frame_colors(False)["carta"]["bg"] in page, page  # la caja de la carta, con su fondo
    from lnc.editor.texteditor import reviews
    nota, cita, bare = (reviews._frame_table(p) for p in ("<marco nota>", "<marco cita>", "<marco carta sin-borde>"))
    assert "border-left: 4px" in nota and "border-top" not in nota, nota  # la raya de la izquierda, como en la hoja
    assert "border-top" in cita and "border-bottom" in cita and "border-left" not in cita, cita
    assert "border" not in bare.split("<td")[1], bare
