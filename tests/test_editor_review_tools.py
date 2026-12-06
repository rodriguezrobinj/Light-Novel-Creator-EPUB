"""Pruebas de las herramientas de revisión y vista del editor: monoespaciado, resaltado, espaciado, «Párrafo normal»,
marcas de formato, espacio duro, comentarios, ortografía y gramática por capítulo, velocidad de voz, panel lateral y
«Unir con el capítulo siguiente»."""

from lnc.motor import convert
from tests.helpers import editor_book, editor_dump, editor_on, visible_window, visual_sheet

TMP = None


def _select(sheet, start, end):
    """Elige de la posición start a end de la hoja."""
    from PySide6.QtGui import QTextCursor

    cursor = sheet.textCursor()
    cursor.setPosition(start)
    cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(cursor)


def _select_word(sheet, word):
    text = sheet.document().toPlainText()
    at = text.index(word)
    _select(sheet, at, at + len(word))


def test_editor_mono_and_highlight_reach_the_book():
    """«Mono» pone <code> (y lo quita), «Resaltado» un background-color y «Sin resaltado» lo quita, también el <mark>
    del libro; «Borrar formato» quita los dos. Lo que no se toca vuelve tal cual."""
    sheet = visual_sheet([(1, "Nivel subido y <mark>aviso</mark> del sistema."), (2, "Sin <code>tocar</code>.")])
    untouched = sheet.content().split("\n\n")[1]
    _select_word(sheet, "subido")
    sheet.toggle_mono()
    mono = sheet.content().split("\n\n")[0]
    marked_mono = sheet.is_mono()
    sheet.toggle_mono()
    plain = sheet.content().split("\n\n")[0]
    _select_word(sheet, "Nivel")
    sheet.set_highlight("#c8f7c5")
    lit = sheet.content().split("\n\n")[0]
    color = sheet.highlight()
    sheet.set_highlight(None)
    unlit = sheet.content().split("\n\n")[0]
    _select_word(sheet, "aviso")
    sheet.set_highlight(None)
    no_mark = sheet.content().split("\n\n")[0]
    _select_word(sheet, "sistema")
    sheet.toggle_mono()
    sheet.set_highlight("#fff59d")
    _select_word(sheet, "sistema")
    sheet.clear_format()
    cleared = sheet.content().split("\n\n")[0]
    assert untouched == "Sin <code>tocar</code>.", untouched
    assert mono == "Nivel <code>subido</code> y <mark>aviso</mark> del sistema." and marked_mono, mono
    assert plain == "Nivel subido y <mark>aviso</mark> del sistema.", plain
    assert lit == '<span style="background-color: #c8f7c5">Nivel</span> subido y <mark>aviso</mark> del sistema.', lit
    assert color == "#c8f7c5", color
    assert unlit == plain, unlit
    assert no_mark == "Nivel subido y aviso del sistema.", no_mark
    assert cleared == no_mark, cleared


def test_editor_highlight_edges():
    """Un enlace resaltado sigue azul; «Sin resaltado» sobre un fondo puesto por el libro lo anula al guardar; el
    fondo de párrafo del CSS de un EPUB no pinta cada letra de la hoja."""
    from lnc.editor import editor

    sheet = visual_sheet([(1, 'Ver <a href="c2.xhtml">capítulo</a> y <span style="background-color: #ffff00">esto</span>.')])
    _select_word(sheet, "capítulo")
    sheet.set_highlight("#fff59d")
    link = sheet.textCursor().charFormat().foreground().color().name()
    _select_word(sheet, "esto")
    sheet.set_highlight(None)
    out = sheet.content()
    para, _ = editor.paragraph_look('<p style="background-color: #ffffff">')
    assert link == editor.formats.LINK_COLOR, link
    assert 'background-color: transparent' in out, out
    assert "background" not in para, para


def test_editor_css_color_reads_chromium_rgb():
    """Chromium escribe los colores como rgb(): QColor no los lee y el texto salía negro (ilegible en oscuro)."""
    from lnc.qt import qtk
    from lnc.editor import editor

    qtk.app()
    red = editor.look_format(editor.visual(('<span style="color: rgb(255, 0, 0)">',))).foreground().color().name()
    back = editor.look_format(editor.visual(('<span style="background-color: rgba(0, 0, 255, 1)">',)))
    assert red == "#ff0000", red
    assert back.background().color().name() == "#0000ff", back.background().color().name()
    assert editor.formats.css_color("rgb(1, 2, 3)").name() == "#010203"


def test_editor_spacing_and_plain_paragraph():
    """«Espaciado» pone margin-top/bottom en el style (y la hoja deja el hueco); «Normal» vuelve a la línea de antes.
    «Párrafo normal» quita a la vez recuadro, alineación, espaciado y formato de letra."""
    from PySide6.QtGui import QTextCursor

    sheet = visual_sheet([(1, "Querida Lorna:"), (2, "Te escribo desde el norte.")])
    first = sheet.document().firstBlock()
    sheet.setTextCursor(QTextCursor(first))
    before_margin = first.blockFormat().topMargin()
    sheet.set_spacing(True, False)
    above = sheet.content().split("\n\n")[0]
    margin = sheet.document().firstBlock().blockFormat().topMargin()
    state = sheet.spacing()
    sheet.set_spacing(True, True)
    both = sheet.content().split("\n\n")[0]
    sheet.set_spacing(False, False)
    back = sheet.content()
    second = sheet.document().firstBlock().next()
    _select(sheet, second.position(), second.position() + second.length() - 1)
    sheet.toggle_bold()
    sheet.set_frame("")
    sheet.set_align("center")
    sheet.set_spacing(False, True)
    messy = sheet.content().split("\n\n")[1]
    sheet.setTextCursor(QTextCursor(sheet.document().firstBlock().next()))
    sheet.reset_paragraph()
    reset = sheet.content()
    sheet.undo()
    undone = sheet.content().split("\n\n")[1]
    assert above == '<p style="margin-top: 1.5em">Querida Lorna:', above
    assert margin > before_margin + 15 and state == (True, False), (margin, before_margin, state)
    assert both == '<p style="margin-top: 1.5em; margin-bottom: 1.5em">Querida Lorna:', both
    assert back == "Querida Lorna:\n\nTe escribo desde el norte.", back
    assert "<b>" in messy and messy != "Te escribo desde el norte.", messy
    assert reset == back, reset
    assert undone == messy, undone  # un solo paso de deshacer


def test_editor_plain_paragraph_skips_subtitle_between():
    """«Párrafo normal» con una selección que cruza un subtítulo: limpia los párrafos y deja el subtítulo con su
    cursiva (antes se borraba el formato de corrido, título incluido)."""
    sheet = visual_sheet([(1, "<b>Uno</b>."), (2, "# <i>Interludio</i>"), (3, "<b>Dos</b>.")])
    _select(sheet, 0, len(sheet.document().toPlainText()))
    sheet.reset_paragraph()
    lines = sheet.content().split("\n\n")
    assert lines == ["Uno.", "# <i>Interludio</i>", "Dos."], lines


def test_editor_plain_paragraph_in_epub_keeps_id():
    """En un EPUB, «Párrafo normal» deja <p> con el id del párrafo (los enlaces llegan a él), sin su clase; el id de
    una nota de dentro del párrafo no sube al <p>."""
    from PySide6.QtGui import QTextCursor

    sheet = visual_sheet([(1, '<p class="carta" id="p7">Uno<a id="rf1" href="n.xhtml#n1">1</a>.'),
                          (2, '<p class="carta">Dos <a id="rf2" href="n.xhtml#n2">2</a>.')])
    sheet.setTextCursor(QTextCursor(sheet.document().firstBlock()))
    sheet.reset_paragraph()
    sheet.setTextCursor(QTextCursor(sheet.document().firstBlock().next()))
    sheet.reset_paragraph()
    first, second = sheet.content().split("\n\n")
    assert first == '<p id="p7">Uno<a id="rf1" href="n.xhtml#n1">1</a>.', first
    assert second == '<p>Dos <a id="rf2" href="n.xhtml#n2">2</a>.', second


def test_editor_format_painter_copies_mono_and_highlight():
    """La brocha lleva el monoespaciado y el resaltado puestos con la cinta (aún no están en las etiquetas)."""
    sheet = visual_sheet([(1, "Origen y destino.")])
    _select_word(sheet, "Origen")
    sheet.toggle_mono()
    sheet.set_highlight("#b3e5fc")
    _select(sheet, 1, 1)
    fmt = sheet.copy_format()
    _select_word(sheet, "destino")
    sheet.paste_format(fmt)
    out = sheet.content()
    assert out.count("<code>") == 2 and out.count("background-color: #b3e5fc") == 2, out


def test_editor_hard_space_survives_sheet_and_web():
    """El espacio duro (Insertar → Símbolos, Ctrl+Mayús+Espacio) llega al libro; de la hoja web solo vuelven a ser
    espacios los que Chromium pone para ver dos espacios seguidos o junto a una etiqueta."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeyEvent, QTextCursor

    from lnc.editor import websheet

    sheet = visual_sheet([(1, "Capítulo 1")])
    cursor = sheet.textCursor()
    cursor.setPosition(len("Capítulo"))
    cursor.setPosition(len("Capítulo") + 1, QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(cursor)
    sheet.insert_symbol("\u00a0")
    typed = sheet.content()
    cursor = sheet.textCursor()
    cursor.setPosition(3)  # «Cap|ítulo»: al principio o al final del párrafo se quita, como todo espacio
    sheet.setTextCursor(cursor)
    sheet.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Space,
                                  Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier, " "))
    keyed = sheet.content()
    assert typed == "Capítulo\u00a01", ascii(typed)
    assert keyed == "Cap\u00a0ítulo\u00a01", ascii(keyed)
    assert websheet.clean("100&nbsp;% y N.º&nbsp;3") == "100\u00a0% y N.º\u00a03"
    assert websheet.clean("a&nbsp; b &nbsp;c&nbsp;") == "a  b  c "
    assert websheet.clean("<i>a</i>&nbsp;b") == "<i>a</i> b"


def test_editor_formatting_marks():
    """Vista → «Marcas»: espacios, saltos y fin de párrafo a la vista en la hoja (y en los capítulos que se abran
    después), con ⚓ en las anclas; se recuerda al volver a abrir el editor."""
    from PySide6.QtGui import QTextOption

    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, 'Uno <a id="x"></a>dos.'),
                                      B("heading", 2, "Capítulo 2"), B("p", 2, "Tres.")], [0, 2])
    flags = QTextOption.Flag.ShowTabsAndSpaces | QTextOption.Flag.ShowLineAndParagraphSeparators

    def shown():
        return bool(editor.sheet.document().defaultTextOption().flags() & flags)

    off = shown()
    editor.marks_btn.click()
    on = shown()
    editor.sheet.grab()  # pinta las anclas
    editor.step_section(1)
    other = shown()
    saved = window.settings.get("editor_marks")
    editor.win.done(0)
    again = window.edit_text()
    reopened = again.marks_btn.isChecked() and bool(again.sheet.document().defaultTextOption().flags() & flags)
    again.marks_btn.click()
    after = bool(again.sheet.document().defaultTextOption().flags() & flags)
    again.win.done(0)
    window.close()
    assert (off, on, other, saved, reopened, after) == (False, True, True, True, True, False), \
        (off, on, other, saved, reopened, after)


def test_editor_comments_menu():
    """Revisar → «Comentario ▾»: añadir el del párrafo del cursor, ir al siguiente (F8 solo por comentarios) y quitar
    los del capítulo tras preguntar; en un párrafo nuevo no se pregunta para nada. El menú dice cuántos hay."""
    from PySide6.QtGui import QTextCursor

    from lnc.editor import texteditor

    asked = []
    original = texteditor.reviews._ask_note, texteditor.reviews.messagebox.askyesno
    texteditor.reviews._ask_note = lambda parent, note: asked.append(note) or "Revisar el nombre"
    texteditor.reviews.messagebox.askyesno = lambda *a, **k: True
    try:
        B = convert.Block
        root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 1, "Dos."),
                                          B("p", 1, "Tres.")], [0])
        sheet = editor.sheet
        for n in (1, 3):
            sheet.setTextCursor(QTextCursor(sheet.document().findBlockByNumber(n)))
            editor.comment_here()
        counted = editor.comments_menu.actions()[0].text(), editor.comments_btn.text()
        sheet.setTextCursor(QTextCursor(sheet.document().firstBlock()))
        editor.next_comment()
        first = sheet.textCursor().block().blockNumber(), editor.issue_frame.isVisibleTo(editor.win)
        editor.next_comment()
        second = sheet.textCursor().block().blockNumber()
        block = sheet.document().lastBlock()
        cursor = QTextCursor(block)
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        cursor.insertBlock()
        cursor.insertText("Nuevo.")
        sheet.setTextCursor(cursor)
        before = len(asked)
        editor.comment_here()
        new_asked = len(asked) - before
        edited = QTextCursor(sheet.document().findBlockByNumber(2))
        edited.insertText("Editado: ")  # un comentario en un párrafo ya cambiado se ve y cuenta
        sheet.setTextCursor(edited)
        editor.comment_here()
        on_edited = editor.comments_btn.text()
        editor.clear_comments()
        left = window.comments, editor.comments_btn.text()
        editor.win.done(0)
        window.close()
    finally:
        texteditor.reviews._ask_note, texteditor.reviews.messagebox.askyesno = original
    assert counted == ("2 comentarios en este capítulo", "Comentario (2)"), counted
    assert first == (1, True) and second == 3, (first, second)
    assert new_asked == 0, asked
    assert on_edited == "Comentario (3)", on_edited
    assert left == ([], "Comentario"), left


def test_editor_next_misspelling():
    """Revisar → «Ortografía» (Alt+F7): elige la siguiente palabra subrayada desde el cursor, abre sus sugerencias y
    al final del capítulo vuelve al principio; las ignoradas no cuentan."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeyEvent, QTextCursor

    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "El cabayo corre."),
                                      B("p", 1, "Otro cabayo y un perrro.")], [0])
    sheet = editor.sheet
    editor.unknown = {"cabayo", "perrro"}
    editor.update_unknown()
    sheet.setTextCursor(QTextCursor(sheet.document().firstBlock()))
    found = []
    for _ in range(4):
        editor.next_misspelling()
        cursor = sheet.textCursor()
        found.append((cursor.block().blockNumber(), cursor.selectedText()))
        editor.context.close()
    editor.ignore_word("cabayo")
    sheet.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_F7, Qt.KeyboardModifier.AltModifier))
    by_key = sheet.textCursor().selectedText()
    editor.context.close()
    editor.ignore_word("perrro")
    editor.next_misspelling()
    told = editor.note.text()
    editor.win.done(0)
    window.close()
    assert found == [(1, "cabayo"), (2, "cabayo"), (2, "perrro"), (1, "cabayo")], found
    assert by_key == "perrro", by_key
    assert "Sin faltas" in told, told


def test_editor_grammar_of_the_chapter():
    """Revisar → «Gramática ▾ → Revisar este capítulo»: pide la revisión solo de los bloques del capítulo y F8 pasa
    por sus avisos (y solo por esos) con la barra de siempre, eligiendo la palabra y no el párrafo."""
    from lnc.motor import grammar

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Habían muchos soldados."), B("p", 1, "Bien escrito."),
              B("heading", 2, "Capítulo 2"), B("p", 2, "Otro texto.")]
    root, window, editor = editor_on(blocks, [0, 3])
    asked = []
    found = {grammar.key("Habían muchos soldados."): [[0, 6, "Concordancia.", ["Había"], "HABER", "GRAMMAR"]]}

    def fake(parent=None, then=None, bounds=None):
        asked.append(bounds)
        window.grammar_issues = lambda: grammar.issues(window.book.blocks, found)
        then()
    window.check_grammar = fake
    editor.check_chapter_grammar()
    shown = editor.issue_frame.isVisibleTo(editor.win), editor.sheet.textCursor().selectedText()
    kinds = editor.issue_kinds
    told = editor.note.text()
    editor.next_issue()  # el único: F8 vuelve a él (como Word, da la vuelta), sin pararse en otros avisos
    again = editor.sheet.textCursor().selectedText(), editor.issue_kinds
    editor.win.done(0)
    window.close()
    assert asked == [(0, 3)], asked
    assert shown == (True, "Habían"), shown  # la palabra, no el párrafo entero
    assert kinds == {"grammar", "grammar-style"} and "1 aviso" in told, (kinds, told)
    assert again == ("Habían", kinds), again


def test_editor_speech_rate():
    """«Velocidad» de Voz: se recuerda, llega a la voz al empezar a leer y en cada párrafo (velocidad<tab>texto)."""
    import io

    from PySide6.QtCore import QObject, Signal

    from lnc.editor import speech, texteditor

    class FakeSpeaker(QObject):
        done, failed = Signal(), Signal(str)
        made = []

        def __init__(self):
            super().__init__()
            self.rate = None
            FakeSpeaker.made.append(self)

        def say(self, text):
            pass

        def stop(self):
            pass

    original = texteditor.language_tools.Speaker
    texteditor.language_tools.Speaker = FakeSpeaker
    try:
        B = convert.Block
        root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno.")], [0])
        editor.rate_box.setCurrentText("Rápida")
        editor.rate_box.activated.emit(editor.rate_box.currentIndex())
        editor.read_btn.click()
        first = FakeSpeaker.made[-1].rate
        editor.set_speech_rate("Lenta")
        changed = FakeSpeaker.made[-1].rate
        saved = window.settings.get("speech_rate")
        editor.stop_reading()
        editor.win.done(0)
        again = window.edit_text()
        box = again.rate_box.currentText()
        again.win.done(0)
        window.close()
    finally:
        texteditor.language_tools.Speaker = original

    class Pipe:
        def __init__(self):
            self.stdin = io.BytesIO()

    real = speech.Speaker()
    real.rate, real.proc = 6, Pipe()
    real.say("Hola\tmundo  ya")
    line = real.proc.stdin.getvalue().decode("utf-8")
    real.proc = None
    assert (first, changed, saved, box) == (3, -3, "Lenta", "Lenta"), (first, changed, saved, box)
    assert line == "6\tHola mundo ya\n", ascii(line)


def test_editor_voice_combo_remembers_the_selection():
    import threading
    from unittest.mock import patch
    from zipfile import ZipFile

    from lnc.editor import speech
    from tests.helpers import wait_for

    requested, ready = threading.Event(), threading.Event()
    callers = []

    def voices():
        callers.append(threading.get_ident())
        requested.set()
        ready.wait(5)
        return (("Microsoft Helena Desktop", "es-ES"), ("Microsoft Hazel Desktop", "en-GB"))

    def show_voices(ed):
        tabs = ed.ribbon_tabs
        tabs.setCurrentIndex(next(n for n in range(tabs.count()) if tabs.tabText(n) == "Revisar"))

    B = convert.Block
    with patch.object(speech, "installed_voices", voices):
        _, window, ed = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno.")], [0])
        try:
            assert not requested.is_set()
            show_voices(ed)
            assert wait_for(requested.is_set)
            assert len(callers) == 1 and callers[0] != threading.get_ident()
            box = ed.voice_box
            assert box.count() == 1 and box.currentText() == "Automática" and box.currentData() == ""
            ready.set()
            assert wait_for(lambda: box.count() == 3)
            assert [box.itemText(n) for n in range(box.count())] == ["Automática", "Helena (es-ES)", "Hazel (en-GB)"]
            box.setCurrentIndex(2)
            box.activated.emit(2)
            assert window.settings["speech_voice"] == "Microsoft Hazel Desktop"

            origin = TMP / "idioma-voz.epub"
            with ZipFile(origin, "w") as archive:
                archive.writestr("META-INF/container.xml", '<container><rootfile full-path="libro.opf"/></container>')
                archive.writestr("libro.opf", '<package xmlns:dc="http://purl.org/dc/elements/1.1/">'
                                 '<metadata><dc:language>en-GB</dc:language></metadata></package>')
            window.book.origin = str(origin)
            assert ed.reading_language() == "en-GB"
            window.book.origin = ""
            window.lang_var.set("ja")
            assert ed.reading_language() == "ja"
            ed.win.done(0)
            ed = window.edit_text()
            show_voices(ed)
            assert wait_for(lambda: ed.voice_box.currentData() == "Microsoft Hazel Desktop")
            ed.voice_box.setCurrentIndex(0)
            ed.voice_box.activated.emit(0)
            assert window.settings["speech_voice"] == ""
        finally:
            ready.set()
            ed.win.done(0)
            window.close()


def test_speaker_restarts_with_new_preferences_and_reports_missing_voices():
    import base64
    import io
    import json
    from unittest.mock import patch

    from lnc.editor import speech
    from lnc.qt import qtk

    qtk.app()
    processes = []

    class Pipe:
        def __init__(self, args, **kwargs):
            self.script = base64.b64decode(args[-1]).decode("utf-16-le")
            self.stdin, self.stdout = io.BytesIO(), ()
            self.killed = False
            processes.append(self)

        def kill(self):
            self.killed = True

        def wait(self, timeout):
            return 0

    preferred = "Voz de O’Connor 'ñ'\n$(ejemplo)"
    speaker = speech.Speaker(preferred, "en-GB")
    failures = []
    speaker.failed.connect(failures.append)
    with patch.object(speech.subprocess, "Popen", Pipe):
        speaker.say("Primero.")
        speaker.rate = 3
        speaker.say("Segundo.")
        speaker.voice = ""
        assert len(processes) == 1 and not processes[0].killed
        speaker.say("Tercero.")
        speaker.language = "ja"
        speaker.say("Cuarto.")
        speaker.language = "en"
        speaker.say("Quinto.")
        speaker._heard(processes[2], "novoice")  # una respuesta vieja llega después del cambio
        assert not failures
        speaker._heard(processes[3], "novoice")

    assert all(proc.killed for proc in processes)
    payloads = [proc.stdin.getvalue().decode("utf-8").splitlines() for proc in processes]
    assert [json.loads(lines[0]) for lines in payloads] == [[preferred, "en"], ["", "en"], ["", "ja"], ["", "en"]]
    assert [lines[1:] for lines in payloads] == [["0\tPrimero.", "3\tSegundo."], ["3\tTercero."], ["3\tCuarto."],
                                               ["3\tQuinto."]]
    assert preferred not in processes[0].script and "$preferences = ConvertFrom-Json" in processes[0].script
    assert len(failures) == 1 and "para el idioma del libro" in failures[0]
    assert "Configuración → Hora e idioma → Voz → Agregar voces" in failures[0]


def test_installed_speech_voices_are_cached_without_empty_entries():
    from subprocess import CompletedProcess
    from unittest.mock import patch

    from lnc.editor import speech

    output = b'[{"name":null,"culture":null},{"name":"Microsoft Helena Desktop","culture":"es-ES"}]'
    speech.installed_voices.cache_clear()
    try:
        with patch.object(speech.subprocess, "run", return_value=CompletedProcess([], 0, stdout=output)) as run:
            assert speech.installed_voices() == (("Microsoft Helena Desktop", "es-ES"),)
            assert speech.installed_voices() == (("Microsoft Helena Desktop", "es-ES"),)
            assert run.call_count == 1
        speech.installed_voices.cache_clear()
        with patch.object(speech.subprocess, "run", return_value=CompletedProcess([], 0, stdout=b"[]")):
            assert speech.installed_voices() == ()
    finally:
        speech.installed_voices.cache_clear()


def test_editor_side_panel_and_focus_buttons():
    """Vista → «Panel lateral» oculta y muestra el panel de la derecha de un clic (también plegado con el divisor);
    «Concentración» entra en el modo concentración como F11."""
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno.")], [0])
    editor.win.resize(1200, 700)
    editor.side_btn.click()
    hidden = editor.side.isHidden(), editor.side_btn.isChecked()
    editor.side_btn.click()
    shown = editor.side.isHidden(), editor.side_btn.isChecked()
    sizes = editor.split.sizes()
    sizes[4] = 0
    editor.split.setSizes(sizes)
    editor.side_btn.click()
    unfolded = editor.split.sizes()[4] > 0, editor.side_btn.isChecked()
    [focus] = [b for b in editor.ribbon_pages.findChildren(type(editor.side_btn)) if b.text() == "Concentración"]
    focus.click()
    focused = editor.focused
    # en la barra de abajo, capítulo y Revisado cortos: el aviso «Modo concentración…» salía cortado
    from lnc.editor import texteditor
    short = editor.review_btn.text(), editor.chapter_btn.width()
    editor.toggle_focus()
    back = editor.review_btn.text()
    editor.win.done(0)
    window.close()
    assert hidden == (True, False) and shown == (False, True), (hidden, shown)
    assert unfolded == (True, True), unfolded
    assert focused, "Concentración no entró en el modo concentración"
    assert short[0] == "✓" and short[1] <= texteditor.CHAPTER_WIDTHS[2], ascii(short)  # corto: nivel 2 o más
    # 800 px de pantalla de pruebas: la cinta medida antes de mostrarse quedaba en el último nivel (solo «✓»)
    assert back.startswith("✓ Revisado") and editor.ribbon_level < 3, (ascii(back), editor.ribbon_level)


def test_editor_light_novel_symbols():
    """Insertar → Símbolos → «Símbolos de novela ligera»: ★ se inserta y 【 】 rodea lo elegido; también la semirraya."""
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Rango S y 10 20.")], [0])
    menu = editor.symbols_btn.menu()
    [light] = [a.menu() for a in menu.actions() if a.menu() and a.text() == "Símbolos de novela ligera"]
    [dash] = [a for a in menu.actions() if a.text().startswith("– Semirraya")]
    sheet = editor.sheet
    _select_word(sheet, "Rango S")
    [brackets] = [a for a in light.actions() if a.text() == "【 】"]
    brackets.trigger()
    text = sheet.document().toPlainText()
    at = text.index(" 20")
    _select(sheet, at, at + 1)
    dash.trigger()
    start = sheet.document().findBlockByNumber(1).position()
    _select(sheet, start, start)
    [star] = [a for a in light.actions() if a.text() == "★"]
    star.trigger()
    out = editor_dump(editor)
    editor.win.done(0)
    window.close()
    assert out.endswith("★【Rango S】 y 10–20."), out


def test_editor_merge_with_next_chapter():
    """Insertar → Capítulo → «Unir con el capítulo siguiente»: guarda lo editado, el título del siguiente queda como
    subtítulo (Ctrl+Z en la lista lo deshace) y el editor sigue en el capítulo unido; en el último no hace nada."""
    from PySide6.QtGui import QTextCursor

    from lnc.ventana import app

    root, window = visible_window()
    editor_book(window, 3)
    window.tree.selection_set("0")
    editor = window.edit_text()
    sheet = editor.sheet
    cursor = QTextCursor(sheet.document().findBlockByNumber(1))
    cursor.insertText("Editado. ")
    editor.merge_next()
    kind = window.tree.set("3", "inc")
    current = editor.current
    text = editor_dump(editor)
    sections = len(editor.sections)
    editor.open_section(*window.section_bounds(6))
    editor.merge_next()
    last = window.tree.set("6", "inc")
    editor.win.done(0)
    window.undo()
    undone = window.tree.set("3", "inc")
    window.close()
    assert kind == app.OFF and current == (0, 6), (kind, current)
    assert "Editado. Uno del 1." in text and "Capítulo 2" in text and "Dos del 2." in text, text
    assert sections == 3, sections  # «Contenido» y dos capítulos
    assert last == app.ON, last
    assert undone == app.ON, undone


def test_editor_merge_after_edit_stays_in_chapter():
    """«Unir con el capítulo siguiente» en un capítulo que no es el primero, justo tras cambiar su título y un párrafo:
    el editor sigue en el capítulo unido, no salta al primero del libro (guardar copia los bloques editados)."""
    from PySide6.QtGui import QTextCursor

    root, window = visible_window()
    editor_book(window, 3)
    window.tree.selection_set("3")
    editor = window.edit_text()
    cursor = QTextCursor(editor.sheet.document().firstBlock())
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    cursor.insertText(": la vuelta")
    QTextCursor(editor.sheet.document().findBlockByNumber(1)).insertText("Editado. ")
    editor.merge_next()
    current = editor.current
    text = editor_dump(editor)
    editor.win.done(0)
    window.close()
    assert current == (3, 9), current
    assert "Capítulo 2: la vuelta" in text and "Editado. Uno del 2." in text and "Capítulo 3" in text, text


def test_editor_merge_after_editing_next_chapter():
    """Se edita el título del capítulo siguiente, se vuelve al actual sin cerrar y se une: guardar rehace el bloque
    de ese título y aun así se une con él (antes: «el capítulo siguiente ya no está»)."""
    from PySide6.QtGui import QTextCursor

    from lnc.ventana import app

    root, window = visible_window()
    editor_book(window, 3)
    window.tree.selection_set("3")
    editor = window.edit_text()
    editor.open_section(*window.section_bounds(6))
    cursor = QTextCursor(editor.sheet.document().firstBlock())
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    cursor.insertText(": el final")
    QTextCursor(editor.sheet.document().findBlockByNumber(1)).insertText("Editado. ")
    editor.open_section(*window.section_bounds(3))
    editor.merge_next()
    kind = window.tree.set("6", "inc")
    current = editor.current
    text = editor_dump(editor)
    editor.win.done(0)
    window.close()
    assert kind == app.OFF and current == (3, 9), (kind, current)
    assert "Capítulo 3: el final" in text and "Editado. Uno del 3." in text, text


def test_editor_view_reading_group_zoom_width_and_font():
    """Vista → «Lectura»: − 100 % + mueven el zoom de la hoja (también la barra de abajo), «Ancho cómodo» deja una
    columna de unas 75 letras y «Serifa» pone Literata en la hoja; los dos se recuerdan al volver a abrir."""
    from PySide6.QtGui import QFontInfo
    from lnc.ventana import app
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Texto del capítulo.")], [0])
    try:
        wide = editor.sheet.maximumWidth()
        plus = next(b for b in editor.win.findChildren(type(editor.zoom_reset_btn)) if b.text() == "+")
        plus.click()
        zoomed = editor.text_zoom.value(), editor.zoom_reset_btn.text(), editor.text_zoom_label.text()
        editor.zoom_reset_btn.click()
        reset = editor.text_zoom.value()
        editor.narrow_btn.click()
        narrow = editor.sheet.maximumWidth()
        editor.serif_btn.click()
        family = QFontInfo(editor.sheet.font()).family()
        editor.win.done(0)
        again = app.TextEditor(window, "0", *window.section_bounds(0))
        kept = again.narrow_btn.isChecked(), again.serif_btn.isChecked(), QFontInfo(again.sheet.font()).family()
        again.win.done(0)
    finally:
        window.close()
    assert zoomed == (110, "110 %", "110 %") and reset == 100, (zoomed, reset)
    assert 350 < narrow < wide, (narrow, wide)
    assert family == "Literata", family
    assert kept == (True, True, "Literata"), kept
