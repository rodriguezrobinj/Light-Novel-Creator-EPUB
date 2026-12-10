import xml.etree.ElementTree as ET
import zipfile
import pymupdf
from lnc.motor import convert

from tests.helpers import JPEG, editor_on, epub_file, make_novel, sigil_epub, time_ns, visible_window, visual_sheet

TMP = None


def test_sheet_keeps_text_typed_after_empty_anchor():
    from PySide6.QtTest import QTest

    line = 'A<a id="x"></a>B'
    sheet = visual_sheet([(0, line)])
    cursor = sheet.textCursor()
    cursor.setPosition(2)
    sheet.setTextCursor(cursor)
    QTest.keyClicks(sheet, "XYZ")
    assert sheet.content() == 'A<a id="x"></a>XYZB'
    sheet.undo()
    assert sheet.content() == line


def test_sheet_round_trip_keeps_overridden_markup():
    from PySide6.QtGui import QTextCursor

    lines = ['<b id="xref" style="font-weight: normal">hola</b>', '<sup>x<sub>2</sub></sup>',
             '<p class="nota">  espacios  ', '<ruby>x<rt>y</rt></ruby>', 'A\u2060B']
    sheet = visual_sheet(list(enumerate(lines)))
    assert sheet.content() == "\n\n".join(lines)
    cursor = sheet.textCursor()
    cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
    sheet.setTextCursor(cursor)
    sheet.toggle_bold()
    assert sheet.content().split("\n\n")[0] == '<b id="xref" style="font-weight: normal"><b>hola</b></b>'
    sheet.undo()
    assert sheet.content() == "\n\n".join(lines)


def test_sheet_edits_note_after_emoji():
    sheet = visual_sheet([(0, "😀 [Nota: hola] final")])
    start, end, original = sheet.note_at(8)
    assert (start, end, original) == (3, 15, "hola")
    sheet.set_note("nueva", (start, end))
    assert sheet.content() == "😀 [Nota: nueva] final"


def test_sheet_font_family_escapes_style_attributes():
    from PySide6.QtGui import QTextCursor

    sheet = visual_sheet([(0, "texto")])
    cursor = sheet.textCursor()
    cursor.select(QTextCursor.SelectionType.BlockUnderCursor)
    sheet.setTextCursor(cursor)
    sheet.set_family("Times New Roman")
    assert sheet.content() == '<span style="font-family: &quot;Times New Roman&quot;">texto</span>'
    assert convert._inline(sheet.content()) == sheet.content()
    sheet = visual_sheet([(0, '<p style="font-family: &quot;Times New Roman&quot;">texto')])
    sheet.toggle_justify()
    assert sheet.content() == '<p style="font-family: &quot;Times New Roman&quot;; text-align: justify">texto'


def test_sheet_edit_keeps_pre_spaces_and_break_attributes():
    from PySide6.QtGui import QTextCursor

    from lnc.editor import editor

    lines = ['<pre>  Hola  ', 'Hola<br id="marca"/>mundo']
    sheet = visual_sheet(list(enumerate(lines)))
    for n, offset in enumerate((5, 2)):
        block = sheet.document().findBlockByNumber(n)
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + offset)
        cursor.insertText("X")
    expected = ['<pre>  HolXa  ', 'HoXla<br id="marca"/>mundo']
    assert sheet.content().split("\n\n") == expected
    code = editor.to_code(sheet.content())
    assert code.splitlines()[0] == '<pre>  HolXa  </pre>'
    book = convert.Book("Libro", "", b"", [convert.Block("p", 1, "  Hola  ", tag="pre", opening="<pre>")], [])
    convert.edit_section(book, 0, 1, expected[0])
    assert book.blocks[0].html == "  HolXa  "


def test_sheet_edits_whole_link_and_keeps_unique_id():
    from PySide6.QtGui import QTextCursor

    line = '<a id="marca" href="https://antes.test">uno <b>dos</b> tres</a>'
    sheet = visual_sheet([(0, line)])
    cursor = sheet.textCursor()
    cursor.setPosition(5)
    sheet.setTextCursor(cursor)
    sheet.set_link("https://despues.test")
    assert sheet.content() == line.replace("antes.test", "despues.test")
    sheet.undo()
    assert sheet.content() == line
    cursor.setPosition(4)
    cursor.setPosition(7, QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(cursor)
    sheet.set_link("https://despues.test")
    assert sheet.content().count('id="marca"') == 1
    assert sheet.content().count('href="https://antes.test"') == 2


def test_sheet_heading_format_uses_each_paragraph_base():
    from PySide6.QtGui import QTextCursor

    sheet = visual_sheet([(0, "<p>uno"), (1, "<h1>dos")])
    cursor = QTextCursor(sheet.document().lastBlock())
    cursor.setPosition(cursor.position() + 3, QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(cursor)
    sheet.toggle_bold()
    assert sheet.content() == '<p>uno\n\n<h1><span style="font-weight: normal">dos</span>'
    sheet.undo()
    cursor.select(QTextCursor.SelectionType.Document)
    sheet.setTextCursor(cursor)
    sheet.clear_format()
    assert sheet.content() == "<p>uno\n\n<h1>dos"


def test_sheet_regex_replace_after_emoji():
    sheet = visual_sheet([(0, "😀abc abc")])
    assert sheet.replace_all(r"(abc)", r"X\1", regex=True) == 2
    assert sheet.content() == "😀Xabc Xabc"


def test_sheet_regex_word_class_takes_accents():
    """\\w con tildes, como «Ver todos» (re de Python): «(\\w+)» partía «canción» en «canci» y «n», y «\\w+mente»
    cambiaba solo «pidamente» de «rápidamente»."""
    sheet = visual_sheet([(0, "La canción corrió rápidamente.")])
    assert sheet.replace_all(r"\w+mente", "X", regex=True) == 1
    assert sheet.content() == "La canción corrió X.", sheet.content()
    assert sheet.replace_all(r"(\w+)", "Y", whole=True, regex=True) == 4
    assert sheet.content() == "Y Y Y Y.", sheet.content()


def test_sheet_toggles_bold_on_selection_after_emoji():
    from PySide6.QtGui import QTextCursor

    sheet = visual_sheet([(0, "a😀z")])
    cursor = sheet.textCursor()
    cursor.setPosition(3)
    cursor.setPosition(4, QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(cursor)
    sheet.toggle_bold()
    assert sheet.content() == "a😀<b>z</b>"
    sheet.undo()
    assert sheet.content() == "a😀z"


def test_sheet_deleted_paragraphs_fast_with_repeated_lines():
    from time import perf_counter

    from lnc.editor.editor.document import deleted_paragraphs

    baseline = ["Repetido."] * 2000
    sheet = visual_sheet(list(enumerate(baseline)))
    cursor = sheet.textCursor()
    cursor.setPosition(1)
    cursor.insertText("x")
    start = perf_counter()
    assert deleted_paragraphs(sheet.document(), baseline) == {}
    elapsed = perf_counter() - start
    # antes del arreglo, 3,2 s; 1 s deja margen a una máquina cargada (OneDrive sincronizando) y lo sigue pillando
    assert elapsed < 1.0, elapsed


def test_sheet_italic_on_illustration_is_noop():
    from PySide6.QtGui import QTextCursor

    sheet = visual_sheet([(0, "[Ilustración 1]")])
    cursor = sheet.textCursor()
    cursor.select(QTextCursor.SelectionType.Document)
    sheet.setTextCursor(cursor)
    sheet.toggle_italic()
    assert not sheet.document().isUndoAvailable()
    assert sheet.content() == "[Ilustración 1]"


def test_editor_pictures_are_read_once_and_reduced():
    """Las láminas del capítulo se leían enteras cada vez que se abría el editor (registro.log: 1,6 s congelada con
    5 láminas a color) para verse de 160 px de alto. Se leen una vez, reducidas a 3 veces lo que se ve."""
    from lnc.ventana import app
    from lnc.editor import editor
    root, window = visible_window()
    try:
        big = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 1600, 2400), 0)
        big.clear_with(200)
        blocks = [convert.Block("heading", 1, "Capítulo 1"), convert.Block("image", 1, "", image=big.tobytes("png")),
                  convert.Block("p", 1, "Texto.")]
        window.pdf = make_novel()
        window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
        ed = app.TextEditor(window, "0", *window.section_bounds(0))
        read = []
        real = pymupdf.Pixmap
        pymupdf.Pixmap = lambda *a: read.append(1) or real(*a)
        try:
            pictures = ed.pictures(0, 3)
        finally:
            pymupdf.Pixmap = real
        ed.win.done(0)
    finally:
        window.close()
    assert read == [], read  # ya leída al abrir el editor
    assert pictures[1].height() == 3 * editor.THUMB and pictures[1].width() == 320, pictures[1].size()
    # Un JPEG, Qt lo descodifica ya reducido (2,4 veces más rápido); lo demás va por MuPDF
    import io
    from PIL import Image
    from lnc.qt import qtk
    data = io.BytesIO()
    Image.new("RGB", (1600, 2400), (120, 30, 200)).save(data, "JPEG")
    small = qtk.scaled_jpeg(data.getvalue(), 1260, 3 * editor.THUMB)
    assert small.height() == 3 * editor.THUMB and small.width() == 320, small.size()
    assert small.pixelColor(10, 10).blue() > 150  # sus colores, no un gris
    assert qtk.scaled_jpeg(big.tobytes("png"), 1260, 480) is None


def test_editor_opens_without_extra_work_and_without_holes():
    """Abrir el editor congelaba la ventana 1,4-1,9 s (registro.log). Sobraba: rehacer la ventana de Windows al poner
    el botón de maximizar con las vistas ya creadas, maquetar la hoja antes de mostrarla (se maqueta otra vez al
    tomar su ancho) y volcar todos los párrafos para saber que ninguno había cambiado. Sin huecos: cada párrafo
    con texto tiene sus líneas al mostrarse."""
    from PySide6.QtCore import Qt
    from lnc.ventana import app
    from lnc.editor import editor
    root, window = visible_window()
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [
        convert.Block("p", 1, f"Párrafo {n} con <i>cursiva</i> y algo más de texto para que ocupe.") for n in range(200)]
    window.pdf = make_novel()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    dumped, real = [0], editor.document._lines

    def count(block):
        dumped[0] += 1
        return real(block)
    editor.document._lines = count
    try:
        ed = app.TextEditor(window, "0", *window.section_bounds(0))
        root.update()
        dumped_at_open = dumped[0]
        changed = ed.sheet.changed_blocks()
        holes = []
        block = ed.sheet.document().firstBlock()
        while block.isValid():
            if block.length() > 1 and not block.layout().lineCount():
                holes.append(block.blockNumber())
            block = block.next()
        flags = ed.win.windowFlags()
    finally:
        editor.document._lines = real
        ed.win.done(0)
        window.close()
    assert changed == [] and dumped_at_open < 20, (len(changed), dumped_at_open)
    assert holes == [], holes
    assert flags & Qt.WindowType.WindowMaximizeButtonHint


def test_sheet_repaints_when_height_changes_and_underlines_by_word():
    """Strange Grief 1, prólogo de 432 párrafos: en la hoja salían huecos con el texto «debajo» (el clic lo
    encontraba), hasta mover el divisor. Al llegar las palabras del corrector, el subrayado letra a letra ensanchaba
    la palabra, un párrafo de arriba ganaba una línea, los de abajo se movían y lo visible no se volvía a pintar.
    Se subraya la palabra de una vez y, si el alto de la hoja cambia, se pinta entera."""
    from lnc.qt import qtk
    from PySide6.QtCore import QEvent, QObject
    from PySide6.QtGui import QTextCursor

    from lnc.editor import editor

    app = qtk.app()
    sheet = editor.Sheet()
    sheet.resize(500, 400)
    sheet.set_content([(k, f"Párrafo {k} con la palabra mitril dentro del texto.") for k in range(200)], {})
    sheet.show()
    app.processEvents()
    sheet.look.set_unknown({"mitril"})
    app.processEvents()
    formats = sheet.document().firstBlock().layout().formats()
    assert [f.length for f in formats] == [len("mitril")], [(f.start, f.length) for f in formats]

    class Paints(QObject):
        rects = []

        def eventFilter(self, obj, event):
            if event.type() == QEvent.Type.Paint:
                self.rects.append(event.rect())
            return False

    paints = Paints()
    sheet.viewport().installEventFilter(paints)
    cursor = QTextCursor(sheet.document())  # el alto cambia lejos de lo que se ve, al final de la hoja
    cursor.movePosition(QTextCursor.MoveOperation.End)
    cursor.insertBlock()
    cursor.insertText("Otro párrafo al final.")
    app.processEvents()
    assert any(r.height() >= sheet.viewport().height() for r in paints.rects), paints.rects
    # La hoja está maquetada entera desde que se carga (Qt lo hace a trozos y pintaba con ella a medias: tras saltar
    # a un párrafo lejano salían solo algunos párrafos), y al desplazarse se pinta entera, no solo la franja nueva
    last = sheet.document().lastBlock()
    assert sheet.document().documentLayout().blockBoundingRect(last).top() > 3000 and last.layout().lineCount() > 0
    del paints.rects[:]
    sheet.verticalScrollBar().setValue(sheet.verticalScrollBar().value() + 40)
    app.processEvents()
    sheet.close()
    assert any(r.height() >= sheet.viewport().height() for r in paints.rects), paints.rects


def test_editor_sheet_round_trip():
    """La hoja WYSIWYG vuelve a dar el texto de section_text tal cual: aceptar sin cambios no toca el libro."""
    from lnc.qt import qtk
    from PySide6.QtGui import QImage, QTextDocument

    from lnc.editor import editor

    qtk.app()
    lines = [(2, "Uno <i>dos</i> tres"), (3, "<b>uno <i>dos</i></b>"), (4, "# Capítulo <i>1</i>"),
             (5, "[Ilustración 5]"), (6, "* * *"), (7, "[Separador 7]"), (8, "A & B < C [Nota: aclaración]"),
             (9, "<i>a</i><b>b</b>"), (10, "<i><b>al revés</b></i>")]
    doc = QTextDocument()
    picture = QImage(40, 20, QImage.Format.Format_RGB32)
    editor.load(doc, lines, {5: picture, 7: "❖"})
    dumped = editor.dump(doc)
    sources = [editor.source_of(doc.findBlockByNumber(n)) for n in range(doc.blockCount())]
    assert dumped == "\n\n".join(line for _, line in lines), dumped
    assert sources == [2, 3, 4, 5, 6, 7, 8, 9, 10], sources


def test_editor_shows_epub_tags_as_they_look_and_keeps_them():
    """Un párrafo de un EPUB con nota enlazada (<a … epub:type>…</a>) y furigana, editado en la hoja: las etiquetas,
    en gris, vuelven al libro enteras y el párrafo sigue en su elemento; antes el </a> se perdía y edit_section
    quitaba todas las etiquetas del párrafo."""
    from lnc.qt import qtk
    from PySide6.QtGui import QTextCursor, QTextDocument

    from lnc.editor import editor

    qtk.app()
    book = convert.analyze(sigil_epub(TMP / "Sigil - Volumen 14.epub"))
    start, end = book.candidates[2], book.candidates[3]
    k = next(k for k in range(start, end) if "noteref" in book.blocks[k].html)
    src = book.blocks[k].src
    doc = QTextDocument()
    editor.load(doc, [(j, convert._line(book.blocks[j], j)) for j in range(start, end)], {})
    block = doc.findBlockByNumber(k - start)
    it, shown = block.begin(), {}
    while not it.atEnd():
        f = it.fragment().charFormat()
        shown[it.fragment().text()] = (f.isAnchor(), f.verticalAlignment() == f.VerticalAlignment.AlignSuperScript,
                                       f.fontItalic(), f.fontWeight() >= 600)
        it += 1
    cursor = QTextCursor(block)
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    cursor.insertText(" Fin.")
    convert.edit_section(book, start, end, editor.dump(doc))
    edited = book.blocks[k]
    assert edited.html == ('Las <i>leyendas</i> dicen<a href="notas.xhtml#nt1" id="rf1" epub:type="noteref"><sup>❮01❯'
                           '</sup></a> que el <b>cielo</b> es azul. Fin.'), edited.html
    assert edited.src == src and edited.tag == "p", (edited.src, src)
    # Se ve como en el libro, sin código: la llamada, enlace en superíndice; «leyendas» en cursiva; «cielo» en negrita
    assert not any("<" in text for text in shown), shown
    assert shown["❮01❯"][:2] == (True, True) and shown["leyendas"][2] and shown["cielo"][3], shown


def test_editor_long_separator_is_not_shrunk():
    """«◇◇◇…» de 42 rombos (Oukoku 4, pág. 107) se dibuja a la medida de la hoja: encogido como imagen, los
    trazos finos se perdían y el separador salía entrecortado."""
    from lnc.qt import qtk
    from PySide6.QtGui import QTextCursor

    from lnc.editor import editor

    qtk.app()
    sheet = editor.Sheet()
    sheet.set_content([(1, "Antes."), (2, "[Separador 2]"), (3, "Después.")], {2: "◇" * 42})
    cursor = QTextCursor(sheet.document().findBlockByNumber(1))
    cursor.movePosition(QTextCursor.MoveOperation.Right)
    shown = cursor.charFormat().toImageFormat()
    picture = sheet.document().resource(sheet.document().ResourceType.ImageResource, shown.name())
    size = (shown.width(), picture.width(), picture.height(), shown.height())
    assert size[0] == size[1] <= 420 and size[2] == size[3], size


def test_editor_pastes_html_with_italics():
    """Pegar de Word o de la web (HTML) conserva cursiva, negrita (también la de un estilo font-weight) y
    superíndice; colores y tamaños no. «[Ilustración 1]» de fuera entra como texto, no como ilustración."""
    from lnc.qt import qtk
    from PySide6.QtCore import QMimeData
    from PySide6.QtGui import QTextCursor

    from lnc.editor import editor

    qtk.app()
    sheet = editor.Sheet()
    sheet.set_content([(1, "Inicio.")], {})
    sheet.moveCursor(QTextCursor.MoveOperation.End)
    mime = QMimeData()
    mime.setHtml('<p>Hola <i>mundo</i></p><p style="color:red;font-size:20pt"><span style="font-weight:700">Fuerte'
                 '</span> 1<sup>o</sup></p><p>[Ilustración 1]</p>')
    sheet.insertFromMimeData(mime)
    assert sheet.content().split("\n\n") == ["Inicio.Hola <i>mundo</i>", "<b>Fuerte</b> 1<sup>o</sup>",
                                             "[Ilustración 1]"], sheet.content()
    assert not sheet.objects(), sheet.objects()


_TABLE_CLIP_HTML = (
    "<p>Antes <i>del cuadro</i></p>"
    "<table><tbody><tr><th>Nombre</th><th>Nivel</th></tr>"
    "<tr><td><p><b>Aria | maga</b></p><p><i>Secundaria</i><br>nivel</p></td><td>5</td></tr>"
    "<tr><td></td><td>7</td></tr>"
    '<tr><td colspan="2">Total</td></tr></tbody></table>'
    "<p>Después</p>"
)
_TABLE_CLIP_LINES = [
    "Antes <i>del cuadro</i>",
    "<tabla cabecera>Nombre | Nivel",
    "<tabla><b>Aria / maga</b><br/><i>Secundaria</i><br/>nivel | 5",
    "<tabla> | 7",
    "<tabla unir-2>Total",
    "Después",
]


def test_editor_converts_clipboard_tables_to_lines():
    from lnc.editor import editor

    assert editor.html_paste_lines(_TABLE_CLIP_HTML) == _TABLE_CLIP_LINES
    assert editor.html_paste_lines(
        '<table><tr><td rowspan="2">A</td><td>B</td></tr><tr><td>C</td></tr></table>'
    ) == ["<tabla alto-2>A | B", "<tabla>C"]
    assert editor.html_paste_lines(
        '<table><tr><td rowspan="2" colspan="2">A</td></tr><tr></tr></table>'
    ) == ["<tabla unir-2 alto-2>A", "<tabla>"]
    assert editor.html_paste_lines(
        '<table><tbody><tr><td rowspan="0">A</td><td>B</td></tr><tr><td>C</td></tr></tbody>'
        '<tbody><tr><td>D</td><td>E</td></tr></tbody></table>'
    ) == ["<tabla alto-2>A | B", "<tabla>C", "<tabla>D | E"]
    assert editor.html_paste_lines(
        '<table><thead><tr><td>Nombre</td><td align="right">Nivel</td></tr>'
        '<tr><td>Aria</td><td>5</td></tr></thead></table><table><tr><td>Otra tabla</td></tr></table>'
    ) == ["<tabla cabecera alinear-id>Nombre | Nivel", "<tabla>Aria | 5", "", "<tabla nueva>Otra tabla"]
    assert editor.tsv_paste_lines("Nombre\tNivel\nAria\t5") == ["<tabla>Nombre | Nivel", "<tabla>Aria | 5"]
    assert editor.tsv_paste_lines("<b>\tAria | maga\t") == ["<tabla>&lt;b&gt; | Aria / maga | "]
    for plain in ("Nombre\nNivel", "Nombre", "Nombre\tNivel\nAria"):
        assert not editor.tsv_paste_lines(plain), plain


def test_editor_pastes_html_table_with_one_undo():
    from PySide6.QtCore import QMimeData
    from PySide6.QtGui import QTextTable
    from lnc.editor import editor

    sheet = visual_sheet([(1, "Texto original")])
    sheet.selectAll()
    mime = QMimeData()
    mime.setHtml(_TABLE_CLIP_HTML)
    mime.setText("Texto\ttabulado")
    sheet.insertFromMimeData(mime)

    tables = [frame for frame in sheet.document().rootFrame().childFrames() if isinstance(frame, QTextTable)]
    assert len(tables) == 1
    table = tables[0]
    assert (table.rows(), table.columns(), table.cellAt(3, 0).columnSpan()) == (4, 2, 2)
    assert editor.dump(sheet.document()).split("\n\n") == _TABLE_CLIP_LINES

    sheet.undo()
    assert editor.dump(sheet.document()) == "Texto original"
    assert not sheet.document().rootFrame().childFrames()


def test_editor_pastes_tsv_and_keeps_text_inside_a_cell():
    from PySide6.QtCore import QMimeData
    from lnc.editor import editor

    sheet = visual_sheet([])
    mime = QMimeData()
    mime.setText("Nombre\tNivel\nAria\t5")
    sheet.insertFromMimeData(mime)
    first = sheet.document().findBlockByNumber(1)
    table = editor.table_of(first)
    assert (table.rows(), table.columns()) == (2, 2)
    assert sheet.dumped() == "<tabla>Nombre | Nivel\n\n<tabla>Aria | 5"

    sheet.setTextCursor(table.cellAt(1, 0).lastCursorPosition())
    mime.setHtml("<table><tr><td> nova</td><td>9</td></tr></table>")
    sheet.insertFromMimeData(mime)
    assert not table.childFrames()
    assert sheet.dumped() == "<tabla>Nombre | Nivel\n\n<tabla>Arianova / 9 | 5"
    sheet.undo()
    assert sheet.dumped() == "<tabla>Nombre | Nivel\n\n<tabla>Aria | 5"


def test_editor_sheet_actions_paste_and_undo():
    """Cursiva, negrita y título como en Word; Enter parte y el párrafo nuevo sigue apuntando a su bloque;
    unir deja un espacio; pegar de fuera trae solo texto; una ilustración no se duplica al pegarla."""
    from lnc.qt import qtk
    from PySide6.QtCore import QMimeData
    from PySide6.QtGui import QImage, QTextCursor

    from lnc.editor import editor

    qtk.app()
    sheet = editor.Sheet()
    sheet.set_content([(1, "Fin."), (2, "Dijo hola, y se fue."), (3, "[Ilustración 3]")],
                      {3: QImage(40, 20, QImage.Format.Format_RGB32)})

    def select(start, end):
        c = sheet.textCursor()
        c.setPosition(start)
        c.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        sheet.setTextCursor(c)

    def first():
        return sheet.content().split(chr(10) * 2)[0]

    seen = []
    select(0, 3)
    sheet.toggle_italic()
    seen.append(first())                                     # cursiva sobre "Fin"
    sheet.toggle_italic()
    seen.append(first())                                     # otra vez: la quita
    select(0, 3)
    sheet.toggle_bold()
    seen.append(first())
    sheet.undo()
    select(0, 0)
    sheet.toggle_heading()
    seen.append(first())                                     # título
    sheet.undo()
    select(0, 0)
    sheet.join_next()
    seen.append(first())                                     # unido con un espacio
    sheet.undo()
    seen.append(first())                                     # un Ctrl+Z deshace la unión entera
    select(9, 9)                                             # "Fin." / "Dijo| hola"
    sheet.split_here()
    seen.append(sheet.content().split(chr(10) * 2)[1:3])
    seen.append(sheet.current_source())                      # el trozo nuevo sigue siendo del bloque 2
    sheet.undo()
    mime = QMimeData()
    mime.setHtml("<p style='font-size:30pt'><b>Pegado</b> de fuera</p>")
    mime.setText("Pegado de fuera")
    sheet.moveCursor(QTextCursor.MoveOperation.End)
    sheet.split_here()
    sheet.insertFromMimeData(mime)
    seen.append(sheet.content().split(chr(10) * 2)[-1])      # con su negrita, sin el tamaño
    sheet.selectAll()
    copy = sheet.createMimeDataFromSelection()
    sheet.moveCursor(QTextCursor.MoveOperation.End)
    sheet.insertFromMimeData(copy)
    seen.append(sheet.content().count("[Ilustración 3]"))    # la copia de la ilustración no se pega
    select(0, 0)
    sheet.textCursor().insertText("X")
    sheet.selectAll()
    cut = sheet.createMimeDataFromSelection()
    sheet.textCursor().removeSelectedText()
    sheet.insertFromMimeData(cut)
    seen.append(sheet.content().count("[Ilustración 3]"))    # cortar y pegar la mueve
    assert seen == ["<i>Fin</i>.", "Fin.", "<b>Fin</b>.", "# Fin.", "Fin. Dijo hola, y se fue.", "Fin.",
                    ["Dijo", "hola, y se fue."], 2, "<b>Pegado</b> de fuera", 1, 1], seen


def test_editor_sheet_moves_whole_paragraphs_with_their_pages():
    """Cortar párrafos enteros (del principio del 2 al del 6) y pegarlos al principio de otro: cada uno queda en
    su párrafo, sin pegarse al de destino, y todos conservan su bloque (su página del PDF) y su línea original,
    también el de destino. Mover 300 de 800 no tarda: antes recorría la hoja entera por cada párrafo."""
    import time

    from lnc.qt import qtk
    from PySide6.QtGui import QTextCursor

    from lnc.editor import editor

    qtk.app()

    def move(count, first, last, to):
        sheet = editor.Sheet()
        sheet.set_content([(k, f"Párrafo {k}.") for k in range(count)], {})
        doc = sheet.document()
        c = sheet.textCursor()
        c.setPosition(doc.findBlockByNumber(first).position())
        c.setPosition(doc.findBlockByNumber(last).position(), QTextCursor.MoveMode.KeepAnchor)
        sheet.setTextCursor(c)
        cut = sheet.createMimeDataFromSelection()  # Ctrl+X sin el portapapeles del sistema
        sheet.textCursor().removeSelectedText()
        c.setPosition(doc.findBlockByNumber(to - (last - first)).position())
        sheet.setTextCursor(c)
        start = time.perf_counter()
        sheet.insertFromMimeData(cut)
        took = time.perf_counter() - start
        blocks = [doc.findBlockByNumber(n) for n in range(doc.blockCount())]
        return sheet, [(b.text(), editor.source_of(b)) for b in blocks], took

    sheet, small, _ = move(12, 2, 6, 10)
    texts, changed = [t for t, _ in small], len(sheet.changed_blocks())
    sheet.undo()
    undone = sheet.content()
    _, big, moved = move(800, 100, 400, 700)
    assert texts == [f"Párrafo {k}." for k in (0, 1, 6, 7, 8, 9, 2, 3, 4, 5, 10, 11)], texts
    assert all(t == f"Párrafo {k}." for t, k in small) and changed == 0, (small, changed)
    assert undone == "\n\n".join(f"Párrafo {k}." for k in (0, 1, 6, 7, 8, 9, 10, 11)), undone
    assert all(t == f"Párrafo {k}." for t, k in big), [x for x in big if x[0] != f"Párrafo {x[1]}."][:5]
    assert moved < 3, moved


def test_editor_sheet_superscript_small_caps_right():
    """Superíndice, versalitas y párrafo a la derecha se cargan y vuelven igual; los botones de la hoja los ponen
    en lo elegido; derecha y centrado se excluyen; Ctrl+D pone a la derecha y Ctrl+Mayús+= el superíndice."""
    from lnc.qt import qtk
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest

    from lnc.editor import editor

    qtk.app()
    sheet = editor.Sheet()
    lines = [(1, "El 1.<sup>er</sup> de <sc>Rango S</sc>."), (2, "<derecha>Firmado: Rudeus"), (3, "<center>Uno dos"),
             (4, "tres cuatro")]
    sheet.set_content(lines, {})
    same = sheet.content() == "\n\n".join(line for _, line in lines)

    def at(n, start=0, end=None):
        block = sheet.document().findBlockByNumber(n)
        c = sheet.textCursor()
        c.setPosition(block.position() + start)
        if end is not None:
            c.setPosition(block.position() + end, QTextCursor.MoveMode.KeepAnchor)
        sheet.setTextCursor(c)

    def line(n):
        return sheet.content().split("\n\n")[n]

    at(3, 0, 4)
    sheet.toggle_sup()
    at(3, 5, 11)
    sheet.toggle_small_caps()
    marked = line(3)
    at(2)
    sheet.toggle_right()
    right = line(2)
    at(1)
    sheet.toggle_right()  # quita la derecha
    left = line(1)
    at(3)
    QTest.keyClick(sheet, Qt.Key.Key_D, Qt.KeyboardModifier.ControlModifier)
    keyed = line(3)
    at(0, 0, 2)
    QTest.keyClick(sheet, Qt.Key.Key_Equal, Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier)
    assert same, sheet.content()
    assert marked == "<sup>tres</sup> <sc>cuatro</sc>", marked
    assert right == "<derecha>Uno dos" and left == "Firmado: Rudeus", (right, left)
    assert keyed.startswith("<derecha>"), keyed
    assert line(0).startswith("<sup>El</sup> 1.<sup>er</sup>"), line(0)


def test_editor_sheet_note_box_sets_edits_and_removes():
    """«Nota…» de la cinta: la nota se escribe en un cuadro y va a la hoja como «[Nota: …]» (corchetes de dentro,
    entre paréntesis: cortarían la nota); con el cursor en ella se encuentra, se edita y, vacía, se quita."""
    from lnc.qt import qtk
    from PySide6.QtGui import QTextCursor

    from lnc.editor import editor

    qtk.app()
    sheet = editor.Sheet()
    sheet.set_content([(1, "Dijo hola al llegar.")], {})
    cursor = sheet.textCursor()
    cursor.setPosition(9)
    sheet.setTextCursor(cursor)
    sheet.set_note("Saludo [informal]")
    added = sheet.content()
    note = sheet.note_at(12)
    sheet.set_note("Saludo de Kansai", note[:2])
    edited = sheet.content()
    sheet.set_note("", sheet.note_at(12)[:2])
    assert added == "Dijo hola[Nota: Saludo (informal)] al llegar.", added
    assert note[2] == "Saludo (informal)" and edited == "Dijo hola[Nota: Saludo de Kansai] al llegar.", edited
    assert sheet.content() == "Dijo hola al llegar." and sheet.note_at(3) is None, sheet.content()


def test_editor_sheet_original_class_on_paragraphs():
    """«Estilo del original» (EPUB): la clase de párrafo del libro va a los párrafos elegidos sin escribir código; los
    títulos no cambian, y «Párrafo normal» la quita (también en el EPUB, con <p> a secas)."""
    from lnc.qt import qtk
    from PySide6.QtGui import QTextCursor

    from lnc.editor import editor

    qtk.app()
    sheet = editor.Sheet()
    sheet.set_content([(1, "<h2>Parte uno"), (2, '<p class="no-indent">Uno.'), (3, "Dos.")], {})
    cursor = sheet.textCursor()
    cursor.setPosition(0)
    cursor.movePosition(QTextCursor.MoveOperation.End, QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(cursor)
    sheet.set_opening('<p class="space-1">')
    styled = sheet.content()
    sheet.set_opening("")
    plain = sheet.content()
    assert styled == '<h2>Parte uno\n\n<p class="space-1">Uno.\n\n<p class="space-1">Dos.', styled
    # el del libro, con <p> a secas: vacía, faithful dejaba la etiqueta del original con su clase
    assert plain == '<h2>Parte uno\n\n<p>Uno.\n\nDos.', plain


def test_editor_frame_kinds_reach_the_epub():
    """«Recuadro ▾»: cada recuadro con su tipo (carta, pantalla de juego…) sin escribir CSS. En la hoja va como
    «<marco carta>»; dos tipos seguidos son dos recuadros; en el EPUB, <div class="marco carta"> con su aspecto."""
    from lnc.qt import qtk
    from PySide6.QtGui import QTextCursor

    from lnc.editor import editor

    qtk.app()
    sheet = editor.Sheet()
    sheet.set_content([(1, "Querida Teto:"), (2, "Te escribo."), (3, "[Nivel 5]"), (4, "Fin.")], {})
    cursor = sheet.textCursor()
    cursor.setPosition(0)
    cursor.setPosition(sheet.document().findBlockByNumber(1).position() + 2, QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(cursor)
    sheet.set_frame("carta")
    sheet.setTextCursor(QTextCursor(sheet.document().findBlockByNumber(2)))
    sheet.set_frame("juego")
    lines = sheet.content().split("\n\n")
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [
        convert.Block("p", 1, convert.split_prefix(x)[1], align=editor.align_of(x)) for x in lines]
    book = convert.Book("Cartas", "", b"", blocks, [0])
    out = TMP / "Recuadros.epub"
    convert.write_epub(book, [(0, "Capítulo 1")], out, contents=False)
    chapter = next(epub_file(out, n) for n in zipfile.ZipFile(out).namelist() if "Cap" in epub_file(out, n)
                   and n.endswith(".xhtml") and "nav" not in n)
    css = "".join(epub_file(out, n) for n in zipfile.ZipFile(out).namelist() if n.endswith(".css"))
    assert lines == ["<marco carta>Querida Teto:", "<marco carta>Te escribo.", "<marco juego>[Nivel 5]", "Fin."], lines
    assert chapter.count('<div class="marco carta">') == 1 and chapter.count('<div class="marco juego">') == 1, chapter
    assert "div.marco.carta" in css and not convert.check_epub(out), convert.check_epub(out)


def test_editor_frame_works_on_empty_paragraph():
    """«Recuadro ▾» también crea (y quita) un recuadro en un párrafo vacío para poder empezar a escribir dentro,
    conservando la exclusión de títulos y separadores de escena."""
    from lnc.qt import qtk
    from PySide6.QtGui import QTextCursor

    from lnc.editor import editor

    qtk.app()
    sheet = editor.Sheet()
    sheet.set_content([(0, "# Capítulo 1"), (1, "Antes."), (2, "* * *"), (3, "Después.")], {})
    doc = sheet.document()
    c = sheet.textCursor()
    c.setPosition(doc.findBlockByNumber(1).position() + len("Antes."))
    sheet.setTextCursor(c)
    sheet.split_here()  # párrafo 2 vacío tras «Antes.»
    empty = doc.findBlockByNumber(2)
    assert empty.text() == "" and not sheet.is_framed()

    # Quitar recuadro cuando no hay ninguno es no-op
    sheet.set_frame(None)
    assert not sheet.is_framed()

    # Crear recuadro «Pantalla de juego» en el párrafo vacío, pintarlo (fondo oscuro + brillo azul) y escribir dentro
    sheet.set_frame("juego")
    assert sheet.is_framed() and empty.blockFormat().property(editor.FRAME_KIND) == "juego"
    sheet.resize(500, 400)
    image = sheet.viewport().grab().toImage()
    back = image.pixelColor(5, 5)
    dark_fill = sum(image.pixelColor(250, y).lightness() < 30 for y in range(image.height()))
    blue_glow = sum(image.pixelColor(250, y).blue() > image.pixelColor(250, y).red() + 20 for y in range(image.height()))
    assert dark_fill >= 10 and blue_glow >= 2, (dark_fill, blue_glow)

    # Cambiar de tipo y quitar recuadro aún en vacío
    sheet.set_frame("carta")
    assert empty.blockFormat().property(editor.FRAME_KIND) == "carta"
    sheet.set_frame(None)
    assert not sheet.is_framed()

    # Volver a poner «juego» en el vacío y escribir texto dentro
    sheet.set_frame("juego")
    sheet.textCursor().insertText("[Nivel 10]")
    assert "<marco juego>[Nivel 10]" in sheet.content(), sheet.content()

    # Títulos y separadores de escena siguen sin poder meterse en recuadro
    sheet.setTextCursor(QTextCursor(doc.findBlockByNumber(0)))
    sheet.set_frame("juego")
    assert not sheet.is_framed()
    sheet.setTextCursor(QTextCursor(doc.findBlockByNumber(3)))  # «* * *»
    sheet.set_frame("juego")
    assert not sheet.is_framed()


def test_editor_frame_kinds_match_epub_in_sheet_and_websheet():
    """Cada tipo de recuadro (juego, carta, nota, cita, sencillo y box_style «Pantalla de juego») se dibuja en la
    hoja y en la hoja web con el mismo estilo que en el EPUB, tanto en claro como en oscuro, y deshacer lo revierte."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCharFormat, QTextCursor, QTextFormat

    from lnc.editor import editor, websheet
    from lnc.qt import qtk

    qtk.app()

    def render(line, dark=False, box_style="Sencillo"):
        sheet = editor.Sheet()
        sheet.dark = dark
        sheet.box_style = box_style
        sheet.set_content([(1, line)], {})
        sheet.resize(500, 200)
        sheet.show()
        sheet.settle_shown()
        img = sheet.viewport().grab().toImage()
        block = sheet.document().firstBlock()
        fmts = [QTextCharFormat(r.format) for r in block.layout().formats()]
        align = block.blockFormat().alignment()
        content = sheet.content()
        sheet.close()
        return img, fmts, align, content

    # 1. Pantalla de juego: fondo negro + brillo azul + texto blanco en claro; también con box_style por defecto
    for line, style in (("<marco juego>Hola", "Sencillo"), ("<marco>Hola", "Pantalla de juego")):
        img, fmts, _, _ = render(line, dark=False, box_style=style)
        assert any(img.pixelColor(250, y).lightness() < 20 for y in range(img.height()))
        assert any(img.pixelColor(250, y).blue() > img.pixelColor(250, y).red() + 20 for y in range(img.height()))
        assert any(f.foreground().color().name() == "#ffffff" for f in fmts), fmts

    # 2. Carta: fondo crema (#fbf6e9), cursiva con serifa y color oscuro en claro
    img, fmts, _, _ = render("<marco carta>Querida amiga.", dark=False)
    assert any(img.pixelColor(250, y).name() == "#fbf6e9" for y in range(img.height()))
    assert any(f.fontItalic() and f.foreground().color().name() == "#3a3226" for f in fmts), fmts

    # 3. Nota del traductor: fondo gris (#f2f2f2), barra izquierda de 4 px y letra más pequeña
    img, fmts, _, _ = render("<marco nota>NT: aclaración.", dark=False)
    assert any(img.pixelColor(250, y).name() == "#f2f2f2" for y in range(img.height()))
    assert any(img.pixelColor(51, y).name() == "#8a8a8a" for y in range(img.height()))
    assert any(f.property(QTextFormat.Property.FontSizeAdjustment) == -1 for f in fmts), fmts

    # 4. Cita destacada: dos rayas horizontales (arriba y abajo), centrada (sin ensuciar dump), cursiva y mayor
    img, fmts, align, content = render("<marco cita>Una cita.", dark=False)
    back = img.pixelColor(5, 5)
    long = [y for y in range(img.height()) if sum(img.pixelColor(x, y) != back for x in range(60, 440, 4)) > 80]
    assert len(long) == 2, long
    assert align & Qt.AlignmentFlag.AlignHCenter and content == "<marco cita>Una cita.", (align, content)
    assert any(f.fontItalic() and f.property(QTextFormat.Property.FontSizeAdjustment) == 1 for f in fmts), fmts

    # 5. Deshacer set_frame limpia el formato visual de Look y la alineación centrada de cita
    sheet = editor.Sheet()
    sheet.dark = False
    sheet.set_content([(1, "Uno."), (2, "Dos.")], {})
    sheet.setTextCursor(QTextCursor(sheet.document().findBlockByNumber(0)))
    sheet.set_frame("juego")
    sheet.setTextCursor(QTextCursor(sheet.document().findBlockByNumber(1)))
    sheet.set_frame("cita")
    b1 = sheet.document().findBlockByNumber(1)
    assert b1.blockFormat().topMargin() == editor.FRAME_PAD  # tipo distinto al vecino: recuadro aparte
    assert b1.blockFormat().alignment() & Qt.AlignmentFlag.AlignHCenter
    sheet.undo()
    assert not (b1.blockFormat().alignment() & Qt.AlignmentFlag.AlignHCenter)
    assert not any(r.format.fontItalic() for r in b1.layout().formats())

    # 6. Hoja web: SHEET_CSS y GAME_BOX_CSS reproducen los estilos del EPUB y unen párrafos seguidos del mismo tipo
    for needle in ("box-shadow: 0 0 10px 1px #00219b", "text-shadow: -1px 0 10px #004fff",
                   "border: 1px solid #b9a77f", "border-left: 4px solid #8a8a8a",
                   "border-top: 1px solid #999999", "p.marco.juego + p.marco.juego",
                   "p.marco.carta:has(+ p.marco.carta)"):
        assert needle in websheet.SHEET_CSS, needle
    assert "box-shadow: 0 0 10px 1px #00219b" in websheet.GAME_BOX_CSS


def _cell_block(doc, text):
    """El párrafo de la hoja con ese texto."""
    block = doc.firstBlock()
    while block.isValid() and block.text() != text:
        block = block.next()
    assert block.isValid(), text
    return block


def test_editor_tables_are_real_qt_tables_with_equal_columns_and_wrapping():
    """Las filas de una tabla son una tabla de Qt de verdad: columnas iguales a lo ancho, y el texto largo baja de
    línea dentro de su celda (antes la fila era un párrafo y una celda larga invadía las demás). La línea de cada fila
    sale igual que entró, y la cabecera y los bordes quitados van en la tabla."""
    from PySide6.QtGui import QTextLength

    from lnc.editor import editor
    from lnc.editor.editor.table_doc import table_of

    long = "palabra " * 40
    lines = ["<tabla cabecera sin-verticales>Atributo | Valor", f"<tabla>Nombre | {long.strip()}",
             "<tabla>HP / MP | 100 / 50"]
    sheet = visual_sheet([(0, "Antes.")] + [(n + 1, line) for n, line in enumerate(lines)] + [(9, "Después.")])
    sheet.resize(700, 500)
    sheet.show()
    sheet.settle_shown()
    doc = sheet.document()
    table = table_of(_cell_block(doc, "Nombre"))
    assert table is not None and (table.rows(), table.columns()) == (3, 2)
    widths = table.format().columnWidthConstraints()
    assert [(w.type(), round(w.rawValue())) for w in widths] == [(QTextLength.Type.PercentageLength, 50)] * 2
    wrapped = _cell_block(doc, long.strip())
    assert wrapped.layout().lineCount() > 3, wrapped.layout().lineCount()  # en su columna: varias líneas
    left = table.cellAt(1, 0).firstCursorPosition().block()
    place = doc.documentLayout().blockBoundingRect  # en una celda, la posición del párrafo es la de la celda
    assert place(wrapped).x() > place(left).x() + 100, (place(wrapped), place(left))  # en la segunda columna
    assert place(wrapped).right() <= doc.textWidth(), (place(wrapped), doc.textWidth())
    content = sheet.content()
    sheet.close()
    assert content.split("\n\n") == ["Antes.", lines[0], "<tabla sin-verticales>Nombre | " + long.strip(),
                                     "<tabla sin-verticales>HP / MP | 100 / 50", "Después."], content
    assert editor.table_of(_cell_block(doc, "Antes.")) is None


def test_editor_table_header_starts_a_new_table():
    """Una cabecera separa dos tablas contiguas y las opciones de cada una siguen con ella."""
    from lnc.editor.editor.table_doc import table_of, table_options

    lines = ["<tabla compacta>A | B", "<tabla cabecera cebra>C | D", "<tabla cebra>E | F"]
    sheet = visual_sheet(list(enumerate(lines)))
    doc = sheet.document()
    first = table_of(_cell_block(doc, "A"))
    second = table_of(_cell_block(doc, "C"))
    assert first is not None and first.rows() == 1 and table_options(first) == (False, ["compacta"])
    assert second is table_of(_cell_block(doc, "E")) and second.rows() == 2
    assert table_options(second) == (True, ["cebra"])
    assert sheet.content().split("\n\n") == lines


def test_editor_ribbon_aligns_table_cells_not_the_row():
    """La cinta (Ctrl+E, Ctrl+D, justificar) en una tabla alinea la celda del cursor o las de la selección, no la
    fila ni la tabla: las demás celdas, los bordes y el resto de filas no cambian. Un deshacer."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor

    from lnc.editor.editor.formats import CENTERED

    sheet = visual_sheet([(0, "<tabla cabecera sin-verticales>Atributo | Valor"), (1, "<tabla sin-verticales>Nivel | 1"),
                          (2, "<tabla sin-verticales>HP | 10")])
    doc = sheet.document()
    one = _cell_block(doc, "1")
    sheet.setTextCursor(QTextCursor(one))
    before = sheet.content()
    sheet.toggle_center()
    lines = sheet.content().split("\n\n")
    assert lines == ["<tabla cabecera sin-verticales>Atributo | Valor", "<tabla alinear-ic sin-verticales>Nivel | 1",
                     "<tabla sin-verticales>HP | 10"], lines
    assert sheet.is_centered() and sheet.cell_align() == "c"
    assert one.blockFormat().alignment() & Qt.AlignmentFlag.AlignHCenter and not one.blockFormat().property(CENTERED)
    sheet.undo()
    assert sheet.content() == before
    sheet.toggle_justify()
    assert sheet.content().split("\n\n")[1] == "<tabla alinear-ij sin-verticales>Nivel | 1", sheet.content()
    assert sheet.is_justified() and not sheet.is_centered()
    # selección de «Valor» a «HP»: la segunda celda de la cabecera, las dos de «Nivel» y la primera de «HP»
    cursor = QTextCursor(_cell_block(doc, "Valor"))
    cursor.setPosition(_cell_block(doc, "HP").position() + 1, QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(cursor)
    sheet.toggle_right()
    assert sheet.content().split("\n\n") == [
        "<tabla cabecera alinear-id sin-verticales>Atributo | Valor", "<tabla derecha sin-verticales>Nivel | 1",
        "<tabla alinear-d sin-verticales>HP | 10"], sheet.content()
    sheet.set_align(None)
    assert sheet.content() == before, sheet.content()


def test_editor_enter_and_tab_in_a_table():
    """Intro en una tabla añade debajo una fila con las mismas celdas vacías (y la alineación de cada una) y el
    cursor en la primera; en la última fila vacía sale de la tabla, como en una lista. Tab va a la celda siguiente
    (en la última, una fila nueva) y Mayús+Tab a la anterior. Cada cosa, un deshacer."""
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QKeyEvent, QTextCursor

    from lnc.editor.editor.table_doc import table_of

    sheet = visual_sheet([(0, "Antes."), (1, "<tabla cabecera>Atributo | Valor"), (2, "<tabla alinear-ic>Nivel | 1"),
                          (3, "Después.")])
    doc = sheet.document()
    before = sheet.content()
    cursor = QTextCursor(_cell_block(doc, "Nivel"))
    cursor.setPosition(cursor.position() + 2)  # en medio de «Nivel»
    sheet.setTextCursor(cursor)
    sheet.split_here()
    assert sheet.content().split("\n\n") == ["Antes.", "<tabla cabecera>Atributo | Valor", "<tabla alinear-ic>Nivel | 1",
                                             "<tabla alinear-ic> | ", "Después."], sheet.content()
    table = table_of(sheet.textCursor().block())
    assert table.rows() == 3 and table.cellAt(sheet.textCursor()).row() == 2 and not sheet.textCursor().block().text()
    sheet.split_here()  # la fila nueva, vacía y la última: sale de la tabla
    assert sheet.content() == before, sheet.content()
    assert table_of(sheet.textCursor().block()) is None
    sheet.undo()
    sheet.undo()
    assert sheet.content() == before, sheet.content()
    # Tab: de «Atributo» a «Valor» (elegida), y de «1», la última, a una fila nueva
    sheet.setTextCursor(QTextCursor(_cell_block(doc, "Atributo")))
    tab = QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Tab, Qt.KeyboardModifier.NoModifier, "\t")
    sheet.keyPressEvent(tab)
    assert sheet.textCursor().selectedText() == "Valor"
    sheet.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_Backtab, Qt.KeyboardModifier.ShiftModifier, ""))
    assert sheet.textCursor().selectedText() == "Atributo"
    sheet.setTextCursor(QTextCursor(_cell_block(doc, "1")))
    sheet.keyPressEvent(tab)
    assert table_of(sheet.textCursor().block()).rows() == 3 and "\t" not in sheet.content()


def test_editor_table_rows_map_to_one_web_line():
    """La hoja web y el código cuentan líneas: una fila de tabla es una línea («Nivel | 1») aunque en la hoja cada
    celda sea su párrafo. Una posición de la línea va a su celda y la de una celda, a su sitio en la línea; el número
    de línea de cualquier celda es el de su fila."""
    from lnc.editor import editor

    sheet = visual_sheet([(0, "Antes."), (1, "<tabla>Nivel | 1"), (2, "<tabla>HP | ñandú"), (3, "Después.")])
    doc = sheet.document()
    hp, nandu = _cell_block(doc, "HP"), _cell_block(doc, "ñandú")
    assert editor.row_start(nandu) == hp and editor.row_start(_cell_block(doc, "Antes.")).text() == "Antes."
    text, segments = editor.row_text(nandu)
    assert text == "HP | ñandú", text
    assert editor.row_offset(segments, nandu, 2) == len("HP | ") + 2
    assert editor.row_position(text, segments, text.index("ndú")) == nandu.position() + 2
    assert editor.row_position(text, segments, 1) == hp.position() + 1
    lines = sheet.all_lines()
    assert [n for n, x in enumerate(lines) if x] == [0, hp.blockNumber() - 2, hp.blockNumber(), nandu.blockNumber() + 1]
    assert lines[hp.blockNumber()] == ["<tabla>HP | ñandú"] and lines[nandu.blockNumber()] == []


def test_editor_table_columns_widen_by_dragging_their_edge():
    """Como en Word: sobre el borde entre dos columnas el ratón pasa a la flecha de ensanchar, y arrastrándolo las
    dos se reparten su ancho. Se guarda en cada fila («anchos-…»), llega al EPUB con el ancho de cada celda, sobrevive
    a «Editar tabla» y a una fila nueva, y es un deshacer."""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent, QTextCursor
    from PySide6.QtWidgets import QApplication

    from lnc.editor.editor.table_doc import cell_box, table_of

    sheet = visual_sheet([(0, "Antes."), (1, "<tabla cabecera>Atributo | Valor"), (2, "<tabla>Nivel | 1"),
                          (3, "Después.")])
    sheet.resize(700, 500)
    sheet.show()
    sheet.settle_shown()
    doc = sheet.document()
    before = sheet.content()
    table = table_of(_cell_block(doc, "Nivel"))
    left, right = cell_box(table.cellAt(1, 0)), cell_box(table.cellAt(1, 1))
    edge = QPointF((left.right() + right.left()) / 2, left.center().y())
    view = sheet.viewport()

    def mouse(kind, point, button=Qt.MouseButton.LeftButton, buttons=Qt.MouseButton.LeftButton):
        QApplication.sendEvent(view, QMouseEvent(kind, point, view.mapToGlobal(point), button, buttons,
                                                 Qt.KeyboardModifier.NoModifier))

    nothing = Qt.MouseButton.NoButton
    mouse(QEvent.Type.MouseMove, QPointF(left.center().x(), edge.y()), nothing, nothing)
    over_text = view.cursor().shape()
    mouse(QEvent.Type.MouseMove, edge, nothing, nothing)
    over_edge = view.cursor().shape()
    span = right.right() - left.left()
    mouse(QEvent.Type.MouseButtonPress, edge)
    mouse(QEvent.Type.MouseMove, QPointF(left.left() + span * 0.7, edge.y()), nothing)
    mouse(QEvent.Type.MouseButtonRelease, QPointF(left.left() + span * 0.7, edge.y()), buttons=nothing)
    mouse(QEvent.Type.MouseMove, QPointF(left.left() + 5, edge.y()), nothing, nothing)
    over_text = (over_text, view.cursor().shape())  # al salir del borde, el de antes
    lines = sheet.content().split("\n\n")
    widths = [round(w.rawValue()) for w in table.format().columnWidthConstraints()]
    selected = sheet.textCursor().hasSelection()
    # una fila nueva y «Editar tabla» (sin cambiar columnas) la conservan
    sheet.setTextCursor(QTextCursor(_cell_block(doc, "1")))
    sheet.split_here()
    with_row = sheet.content().split("\n\n")[3]
    sheet.undo()
    found = sheet.table_at()
    sheet.set_table(found[2], head=found[3], replace=found[:2], options=found[4], aligns=found[5])
    edited = sheet.content().split("\n\n")[1:3]
    sheet.undo()
    sheet.undo()
    undone = sheet.content()
    sheet.close()
    assert over_text == (Qt.CursorShape.IBeamCursor,) * 2 and over_edge == Qt.CursorShape.SplitHCursor, (
        over_text, over_edge)
    assert lines[1:3] == ["<tabla cabecera anchos-70-30>Atributo | Valor", "<tabla anchos-70-30>Nivel | 1"], lines
    assert widths == [70, 30] and not selected, (widths, selected)
    assert with_row == "<tabla anchos-70-30> | ", with_row
    assert edited == lines[1:3], edited
    assert undone == before, undone
    epub = convert.table_parts([("Nivel | 1", False, ["anchos-70-30"])])[0]
    assert '<colgroup><col style="width: 70%"/><col style="width: 30%"/></colgroup>' in epub, epub
    assert "<td>Nivel</td><td>1</td>" in epub, epub
    assert convert.prefix_align("<tabla sin-verticales anchos-25-75>") == "table:sin-verticales anchos-25-75"
    assert convert.col_widths(["anchos-25-75"], 3) is None  # otro número de columnas: iguales


def test_editor_current_cell_band_marks_only_its_cell():
    """La banda del párrafo del cursor, en una tabla, marca solo su celda (antes no se veía: se pintaba arriba del
    todo, con la posición de dentro de la celda)."""
    from PySide6.QtGui import QTextCursor

    from lnc.editor.editor.table_doc import cell_box, table_of

    sheet = visual_sheet([(0, "Antes."), (1, "<tabla>Nivel | 1"), (2, "Después.")])
    sheet.resize(700, 500)
    sheet.show()
    sheet.settle_shown()
    doc = sheet.document()
    one = _cell_block(doc, "1")
    sheet.setTextCursor(QTextCursor(one))
    band = sheet.current_band()
    cell, other = cell_box(table_of(one).cellAt(0, 1)), cell_box(table_of(one).cellAt(0, 0))
    sheet.setTextCursor(QTextCursor(_cell_block(doc, "Antes.")))
    outside = sheet.current_band()
    sheet.close()
    assert band.contains(cell) and band.left() > other.right(), (band, cell, other)
    assert outside.width() > cell.width() * 1.8, outside


def test_editor_table_borders_and_alignment_in_the_sheet():
    """La hoja dibuja solo los bordes que la tabla no quitó, en cada celda (sin-verticales: ni la raya del medio),
    y cada celda con su alineación, como en el EPUB."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextFrameFormat

    from lnc.editor.editor.table_doc import table_of

    sheet = visual_sheet([(0, "Antes."), (1, "<tabla cabecera alinear-cd sin-verticales sin-arriba>A | B"),
                          (2, "<tabla derecha sin-verticales sin-arriba>C | D")])
    doc = sheet.document()
    table = table_of(_cell_block(doc, "A"))
    none = QTextFrameFormat.BorderStyle.BorderStyle_None
    a, b = table.cellAt(0, 0).format().toTableCellFormat(), table.cellAt(0, 1).format().toTableCellFormat()
    assert a.rightBorderStyle() == none and b.leftBorderStyle() == none  # entre columnas
    assert a.topBorderStyle() == none and a.leftBorderStyle() != none and a.bottomBorderStyle() != none
    assert _cell_block(doc, "A").blockFormat().alignment() & Qt.AlignmentFlag.AlignHCenter
    assert _cell_block(doc, "D").blockFormat().alignment() & Qt.AlignmentFlag.AlignRight
    assert table.format().border() == 0  # el borde de la tabla no deja quitar uno: van en las celdas


def test_table_merged_cells_and_vertical_alignment_reach_the_epub_and_the_web():
    """La unión y la alineación vertical llegan al XHTML como colspan y a la hoja web como flex-grow."""
    from lnc.editor.websheet import markup

    row = convert.table_parts([("A | B", False, ["unir-2-1", "vertical-m"])])[0]
    assert '<tr><td colspan="2" style="vertical-align: middle">A</td><td>B</td></tr>' in row, row
    whole = convert.table_parts([("Todo", False, ["unir-3", "anchos-20-30-50"])])[0]
    assert [c.get("style") for c in ET.fromstring(whole).findall("colgroup/col")] == [
        "width: 20%", "width: 30%", "width: 50%"]
    assert '<tr><td colspan="3">Todo</td></tr>' in whole, whole
    assert convert.cell_widths(["unir-1-2", "anchos-20-30-50"], 2) == [20, 80]
    assert convert.cell_widths([], 3) == [None] * 3  # sin unir: como dice el CSS (la salida de siempre)
    prefix = "<tabla cabecera alinear-c vertical-mb unir-2-1 sin-arriba anchos-50-50>"
    assert convert.align_prefix(convert.prefix_align(prefix)) == prefix
    assert convert.split_prefix(prefix + "A | B") == (prefix, "A | B")
    assert convert.valign_options("aaa") == [] and convert.spans_options([1, 1]) == []
    shown = markup._element("<tabla vertical-ab unir-1-2>A | B", {}, "hoja.xhtml")
    assert '<span class="lnc-cell" style="flex-grow: 33.33">A</span>' in shown, shown
    assert '<span class="lnc-cell" style="flex-grow: 66.67; align-content: end">B</span>' in shown, shown


def test_editor_table_cells_merge_split_and_align_vertically():
    """En la hoja: las celdas unidas son celdas de Qt unidas y vuelven a su línea; «Unir celdas» une las elegidas de
    cada fila (solo a lo ancho), «Separar celdas» las suelta, «Centrado en medio» centra en los dos sentidos con un
    solo deshacer, Tab salta la unida una vez y su borde derecho es el de la tabla."""
    from PySide6.QtGui import QTextCharFormat, QTextCursor, QTextFrameFormat

    from lnc.editor.editor.table_doc import cell_blocks, table_of

    lines = ["Antes.", "<tabla cabecera unir-3>Título", "<tabla vertical-m unir-2-1>Uno | Dos", "<tabla>A |  | C",
             "Después."]
    sheet = visual_sheet(list(enumerate(lines)))
    assert sheet.content().split("\n\n") == lines, sheet.content()
    doc = sheet.document()
    table = table_of(_cell_block(doc, "Título"))
    assert (table.rows(), table.columns()) == (3, 3)
    assert table.cellAt(0, 0).columnSpan() == 3 and table.cellAt(1, 0).columnSpan() == 2
    assert table.cellAt(1, 0).format().verticalAlignment() == QTextCharFormat.VerticalAlignment.AlignMiddle
    solid = QTextFrameFormat.BorderStyle.BorderStyle_Solid
    assert table.cellAt(0, 0).format().toTableCellFormat().rightBorderStyle() == solid  # la de la tabla
    # Tab: de la unida a la siguiente celda de verdad
    cursor = QTextCursor(_cell_block(doc, "Título"))
    sheet.setTextCursor(cursor)
    sheet.next_cell()
    assert table.cellAt(sheet.textCursor()) == table.cellAt(1, 0)
    sheet.next_cell()
    assert table.cellAt(sheet.textCursor()) == table.cellAt(1, 2)
    # unir «A» y la vacía: sin párrafo vacío de más; un Ctrl+Z la deshace
    cursor.setPosition(table.cellAt(2, 0).firstPosition())
    cursor.setPosition(table.cellAt(2, 1).lastPosition(), QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(cursor)
    assert sheet.merge_span()[1:] == (2, 1, 0, 2)
    assert sheet.merge_cells()
    assert sheet.content().split("\n\n")[3] == "<tabla unir-2-1>A | C", sheet.content()
    assert [b.text() for b in cell_blocks(table.cellAt(2, 0))] == ["A"]
    sheet.undo()
    assert sheet.content().split("\n\n") == lines, sheet.content()
    # una sola celda elegida: nada que unir
    sheet.setTextCursor(QTextCursor(_cell_block(doc, "Uno")))
    assert sheet.merge_span() is None and not sheet.merge_cells()
    # separar: el texto se queda en la primera
    assert sheet.split_cell()
    assert sheet.content().split("\n\n")[2] == "<tabla vertical-mm>Uno |  | Dos", sheet.content()
    sheet.undo()
    # centrado en medio: a lo ancho y a lo alto, un deshacer
    sheet.setTextCursor(QTextCursor(_cell_block(doc, "Dos")))
    assert sheet.center_cells()
    assert sheet.content().split("\n\n")[2] == "<tabla alinear-ic vertical-mm unir-2-1>Uno | Dos", sheet.content()
    sheet.undo()
    assert sheet.content().split("\n\n") == lines, sheet.content()
    # table_at y set_table con sus uniones: la tabla vuelve igual (en su sitio)
    found = sheet.table_at()
    assert found[2] == [["Título"], ["Uno", "Dos"], ["A", "", "C"]] and found[7] == [[3], [2, 1], [1, 1, 1]], found
    assert found[6] == ["a", "ma", "aaa"], found[6]
    found[7][2] = [1, 2]
    found[2][2] = ["A", "B y C"]
    sheet.set_table(found[2], head=found[3], replace=found[:2], options=found[4], aligns=found[5],
                    valigns=found[6], spans=found[7])
    assert sheet.content().split("\n\n") == lines[:3] + ["<tabla unir-1-2>A | B y C", "Después."], sheet.content()


def test_editor_table_dialog_merges_cells_and_aligns_them_vertically():
    """«Tabla…» une el rectángulo, lo muestra en la vista previa y lo conserva al aplicar y volver a abrir."""
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtGui import QTextCharFormat, QTextCursor, QTextFrameFormat
    from PySide6.QtWidgets import QTableWidgetSelectionRange

    root, window, ed = editor_on([convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, "Antes."),
                                  convert.Block("p", 1, "Nombre | Nivel | Clase",
                                                align="table-head:sin-abajo anchos-30-20-50 cebra"),
                                  convert.Block("p", 1, "Ana | 5 | Maga", align="table")], [0])
    try:
        ed.sheet.setTextCursor(QTextCursor(ed.sheet.document().findBlockByNumber(2)))

        def drive():
            dlg = ed.table_window
            grid = dlg.parts["table"]
            grid.setRangeSelected(QTableWidgetSelectionRange(0, 0, 1, 1), True)  # dos filas, dos columnas
            dlg.parts["join"]()
            merged = "Nombre<br/>Nivel<br/>Ana<br/>5"
            assert dlg.parts["spans"](0) == [2, 1] and dlg.parts["spans"](1) == [1]
            assert grid.rowSpan(0, 0) == 2 and dlg.parts["read"]() == [[merged, "Clase"], ["Maga"]]
            grid.clearSelection()
            grid.setCurrentCell(1, 2)
            dlg.parts["valign"](1)  # «En medio»
            dlg.parts["align"](2)  # «Derecha»
            assert dlg.parts["vletters"](1) == "m", dlg.parts["vletters"](1)
            dlg.parts["render"]()
            preview = dlg.parts["preview"].document()
            table = preview.find("Nombre").currentTable()
            assert table is not None and table.cellAt(0, 0).columnSpan() == table.cellAt(0, 0).rowSpan() == 2
            assert [w.rawValue() for w in table.format().columnWidthConstraints()] == [30, 20, 50]
            assert preview.find("Maga").blockFormat().alignment() & Qt.AlignmentFlag.AlignRight
            body_cell = table.cellAt(1, 2).format().toTableCellFormat()
            assert body_cell.verticalAlignment() == QTextCharFormat.VerticalAlignment.AlignMiddle
            assert body_cell.bottomBorderStyle() == QTextFrameFormat.BorderStyle.BorderStyle_None
            dlg.parts["ok"].click()

        QTimer.singleShot(0, drive)
        ed.table_dialog()
        lines = ed.sheet.content().split("\n\n")
        assert lines[2:] == ["<tabla cabecera unir-2-1 alto-2 sin-abajo anchos-30-20-50 cebra>"
                             "Nombre<br/>Nivel<br/>Ana<br/>5 | Clase",
                             "<tabla derecha vertical-m sin-abajo anchos-30-20-50 cebra>Maga"], lines

        cursor = QTextCursor(ed.sheet.document().findBlockByNumber(2))
        ed.sheet.setTextCursor(cursor)
        menu = ed.mark_menu(ed.sheet.cursorRect(cursor).center())
        top = {a.text(): a for a in menu.actions()}
        assert "Editar tabla…" in top and "Quitar tabla" in top and "Tabla" in top, list(top)
        actions = {a.text(): a for a in top["Tabla"].menu().actions()}
        assert actions["Separar celdas"].isEnabled() and not actions["Unir celdas"].isEnabled(), list(actions)
        assert [a.text() for a in actions["Alinear en la celda"].menu().actions() if a.text()][-1].startswith("Centrado")

        def reopen():
            dlg = ed.table_window
            grid = dlg.parts["table"]
            assert grid.rowSpan(0, 0) == grid.columnSpan(0, 0) == 2
            dlg.parts["unjoin"]()
            assert dlg.parts["spans"](0) == dlg.parts["spans"](1) == [1, 1, 1]
            assert dlg.parts["read"]()[1] == ["", "", "Maga"]
            dlg.parts["cancel"].click()

        QTimer.singleShot(0, reopen)
        ed.table_dialog()
    finally:
        ed.win.done(0)
        window.close()


def test_editor_table_rowspans_round_trip_merge_split_and_resize():
    from PySide6.QtGui import QTextCursor

    from lnc.editor import editor
    from lnc.editor.editor.table_doc import cell_blocks, row_line, row_sources, table_of

    lines = ["Antes.", "<tabla alto-2>A | B", "<tabla>C", "Después."]
    sheet = visual_sheet(list(enumerate(lines)))
    doc = sheet.document()
    table = table_of(_cell_block(doc, "A"))
    assert editor.dump(doc).split("\n\n") == lines
    assert [row_line(table, r) for r in range(2)] == lines[1:3]
    assert table.cellAt(1, 0).rowSpan() == 2 and table.cellAt(1, 1).firstCursorPosition().block().text() == "C"
    assert row_sources(table) == [1, 2]

    sheet.setTextCursor(QTextCursor(_cell_block(doc, "C")))
    assert sheet.insert_row(above=True)
    assert [row_line(table, r) for r in range(3)] == ["<tabla alto-3>A | B", "<tabla>", "<tabla>C"]
    assert sheet.delete_row()
    assert editor.dump(doc).split("\n\n") == lines
    sheet.setTextCursor(QTextCursor(_cell_block(doc, "A")))
    assert sheet.insert_column(left=True)
    assert [row_line(table, r) for r in range(2)] == ["<tabla alto-1-2> | A | B", "<tabla> | C"]
    assert sheet.delete_column()
    assert editor.dump(doc).split("\n\n") == lines

    base = ["Antes.", "<tabla>A | <b>B</b>", "<tabla>C | D", "Después."]
    assert sheet.set_text("\n\n".join(base), sources=list(enumerate(base)))
    table = table_of(_cell_block(doc, "A"))

    def select_rectangle():
        cursor = table.cellAt(0, 0).firstCursorPosition()
        cursor.setPosition(table.cellAt(1, 1).lastPosition(), QTextCursor.MoveMode.KeepAnchor)
        sheet.setTextCursor(cursor)

    select_rectangle()
    assert sheet.merge_span()[1:] == (0, 2, 0, 2)
    assert sheet.merge_cells()
    united = table.cellAt(0, 0)
    assert united.rowSpan() == united.columnSpan() == 2
    assert [block.text() for block in cell_blocks(united)] == ["A", "B", "C", "D"]
    merged = ["Antes.", "<tabla unir-2 alto-2>A<br/><b>B</b><br/>C<br/>D", "<tabla>", "Después."]
    assert editor.dump(doc).split("\n\n") == merged
    assert row_sources(table) == [1, 2]
    sheet.undo()
    assert editor.dump(doc).split("\n\n") == base

    select_rectangle()
    assert sheet.merge_cells() and sheet.split_cell()
    assert len({table.cellAt(r, c).firstPosition() for r in range(2) for c in range(2)}) == 4
    assert row_sources(table) == [1, 2]
    reloaded = visual_sheet(list(enumerate([*merged, "Cierre."])))
    assert editor.dump(reloaded.document()).split("\n\n") == [*merged, "Cierre."]
    changed = [*merged, "Último."]
    assert reloaded.set_text("\n\n".join(changed), sources=list(enumerate(changed, 10)))
    assert reloaded.content().split("\n\n") == changed
    assert row_sources(table_of(_cell_block(reloaded.document(), "A\u2028B\u2028C\u2028D"))) == [11, 12]


def test_editor_table_and_chapter_link_reach_the_epub():
    """«Tabla…»: una fila por línea («<tabla>Nivel | 5») que en el EPUB es una tabla de verdad, con su cabecera.
    «Enlace» a otro capítulo: se guarda por su título (lnc:cap:…) y en el EPUB lleva a su archivo, también en el
    escritor fiel de un EPUB de entrada."""
    from lnc.qt import qtk

    from lnc.editor import editor

    qtk.app()
    sheet = editor.Sheet()
    sheet.set_content([(1, "Estado:")], {})
    sheet.insert_table(2, 1)
    lines = sheet.content().split("\n\n")
    lines[2] = "<tabla>Nivel | 5"
    link = '<a href="lnc:cap:Cap%C3%ADtulo%202">el siguiente</a>'
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [
        convert.Block("p", 1, convert._inline(convert.split_prefix(x)[1]), align=editor.align_of(x)) for x in lines] + [
        convert.Block("p", 1, f"Ver {link}."), convert.Block("heading", 2, "Capítulo 2"), convert.Block("p", 2, "Dos.")]
    book = convert.Book("Tablas", "", b"", blocks, [0, 5])
    out = TMP / "Tablas.epub"
    convert.write_epub(book, [(0, "Capítulo 1"), (5, "Capítulo 2")], out, contents=False)
    names = zipfile.ZipFile(out).namelist()
    first = next(epub_file(out, n) for n in names if n.endswith("sec001.xhtml"))
    # escritor fiel: el enlace a otro capítulo, a su archivo del EPUB
    src = sigil_epub(TMP / "Sigil enlaces.epub")
    faithful_book = convert.analyze(src)
    k = next(n for n, b in enumerate(faithful_book.blocks) if b.html.startswith("Tercero"))
    faithful_book.blocks[k].html = '<a href="lnc:cap:Cap%C3%ADtulo%202%3A%20H%C3%A9roe">Tercero</a>.'
    faithful_out = TMP / "Sigil enlaces (LNC).epub"
    chapters = [(c, faithful_book.blocks[c].title) for c in faithful_book.candidates]
    convert.write_epub(faithful_book, chapters, faithful_out, style=convert.ORIGINAL, typography=False,
                       contents=False, separator="Imagen del original")
    chapter1 = epub_file(faithful_out, "OEBPS/Text/capitulo01.xhtml")
    assert lines[:2] == ["Estado:", "<tabla cabecera>Columna 1 | Columna 2"], lines
    assert first.count('<table class="tabla">') == 1, first
    assert "<thead><tr><th>Columna 1</th><th>Columna 2</th></tr></thead>" in first, first
    assert "<tr><td>Nivel</td><td>5</td></tr></tbody></table>" in first and 'href="sec002.xhtml"' in first, first
    assert not convert.check_epub(out), convert.check_epub(out)
    assert '<a href="capitulo02.xhtml">Tercero</a>' in chapter1, chapter1


def test_editor_sheet_links_center_levels_case_and_search():
    """Enlaces, párrafos centrados y tipo de título se ven en la hoja y vuelven al formato del texto; Mayús+F3
    cambia mayúsculas; buscar y reemplazar en la hoja, con un solo deshacer."""
    from lnc.qt import qtk
    from PySide6.QtGui import QTextCursor

    from lnc.editor import editor

    qtk.app()
    sheet = editor.Sheet()
    lines = [(1, "# Capítulo 1"), (2, "# El lado de Teto"), (3, 'Ver <a href="https://example.com/?a=1&b=2">la web</a>.'),
             (4, "<center>Querida Teto:"), (5, "hola mundo, Hola otra vez.")]
    sheet.set_content(lines, {}, levels={1: "Capítulo", 2: "Subtítulo"})
    same = sheet.content() == "\n\n".join(line for _, line in lines)

    def at(n, start=0, end=None):
        block = sheet.document().findBlockByNumber(n)
        c = sheet.textCursor()
        c.setPosition(block.position() + start)
        if end is not None:
            c.setPosition(block.position() + end, QTextCursor.MoveMode.KeepAnchor)
        sheet.setTextCursor(c)

    def line(n):
        return sheet.content().split("\n\n")[n]

    seen = []
    at(1)
    seen.append(sheet.heading_level())                       # Subtítulo
    sheet.set_heading("Capítulo")
    seen.append(sheet.heading_level())
    at(2, 5)
    seen.append(sheet.link_at())                             # dentro del enlace
    at(4, 0, 4)                                              # "hola"
    sheet.set_link("https://teto.example")
    seen.append(line(4))
    sheet.undo()
    at(3)
    sheet.toggle_center()
    seen.append(line(3))                                     # ya no centrado
    sheet.undo()
    at(4, 0, 10)                                             # "hola mundo"
    sheet.change_case()
    seen.append(line(4)[:10])                                # Hola Mundo
    sheet.change_case()
    seen.append(line(4)[:10])                                # HOLA MUNDO
    sheet.undo()
    sheet.undo()
    at(0)
    found = [sheet.find_next("hola"), sheet.textCursor().selectedText()]
    seen.append(found)
    seen.append(sheet.replace_all("hola", "adiós"))
    seen.append(line(4))
    sheet.undo()                                             # un solo paso
    seen.append(line(4))
    at(4)
    sheet.insert_note()
    sheet.textCursor().insertText("aclaración")
    seen.append(line(4)[:18])
    assert same, sheet.content()
    assert seen == ["Subtítulo", "Capítulo", "https://example.com/?a=1&b=2",
                    '<a href="https://teto.example">hola</a> mundo, Hola otra vez.', "Querida Teto:",
                    "Hola Mundo", "HOLA MUNDO", [True, "hola"], 2, "adiós mundo, adiós otra vez.",
                    "hola mundo, Hola otra vez.", "[Nota: aclaración]"], seen


def test_editor_sheet_change_case_with_emoji_and_long_letters():
    """Mayús+F3 con un emoji (dos posiciones en Qt) o con letras que al cambiar se alargan («ß» → «SS», «ﬁ» →
    «FI»): cambia lo demás sin descolocarse, deja esas como están y un Ctrl+Z lo deshace todo, sin llevarse
    lo que se escriba después."""
    from lnc.qt import qtk
    from PySide6.QtGui import QTextCursor

    from lnc.editor import editor

    qtk.app()
    sheet = editor.Sheet()
    sheet.set_content([(1, "😀 hola mundo"), (2, "straße ﬁn")], {})

    def run(n):
        block = sheet.document().findBlockByNumber(n)
        c = sheet.textCursor()
        c.setPosition(block.position())
        c.setPosition(block.position() + block.length() - 1, QTextCursor.MoveMode.KeepAnchor)
        sheet.setTextCursor(c)
        sheet.change_case()
        return sheet.document().findBlockByNumber(n).text()

    seen = [run(0), run(0), run(1)]
    sheet.undo()
    sheet.undo()
    sheet.undo()
    back = sheet.content()
    sheet.textCursor().insertText("Ya ")
    sheet.undo()
    after = sheet.content()
    assert seen == ["😀 Hola Mundo", "😀 HOLA MUNDO", "Straße ﬁn"], seen
    assert back == after == "😀 hola mundo\n\nstraße ﬁn", (back, after)


def test_editor_sheet_looks_and_spelling():
    """Los títulos se ven grandes y en negrita sin guardar negrita; las palabras desconocidas salen subrayadas."""
    from lnc.qt import qtk

    from lnc.editor import editor

    qtk.app()
    sheet = editor.Sheet()
    sheet.set_content([(1, "# Título"), (2, "Ella dijó que sí.")], {})
    sheet.look.set_unknown({"dijó"})
    qtk.pump()
    heading = sheet.document().findBlockByNumber(0).layout().formats()
    bold = any(f.format.fontWeight() >= 600 for f in heading)
    assert bold and sheet.content() == "# Título" + chr(10) * 2 + "Ella dijó que sí.", (bold, sheet.content())
    assert sheet.misspelled() == ["dijó"], sheet.misspelled()


def test_editor_sheet_marks_the_right_word_after_emoji():
    """Tras un emoji (dos posiciones en Qt, un carácter en Python) se subraya la palabra mal escrita, el trozo
    puesto con «Mostrar cambios» y el trozo de un aviso del informe, no lo de al lado."""
    import types

    from lnc.ventana import app
    from lnc.qt import qtk
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCharFormat, QTextCursor

    from lnc.editor import editor

    qtk.app()
    sheet = editor.Sheet()
    sheet.set_content([(1, "😀😀 hola palabrx"), (2, "😀 el gato")], {})
    sheet.look.set_unknown({"palabrx"})
    block = sheet.document().findBlockByNumber(1)
    c = QTextCursor(block)
    c.setPosition(block.position() + 6)  # tras «😀 el »
    c.setPosition(block.position() + 10, QTextCursor.MoveMode.KeepAnchor)
    c.insertText("perro")
    sheet.look.show_changes("#2e9d4a")
    qtk.pump()

    def spans(n, style):
        return sorted((r.start, r.start + r.length) for r in sheet.document().findBlockByNumber(n).layout().formats()
                      if r.format.underlineStyle() == style)

    spell = spans(0, QTextCharFormat.UnderlineStyle.SpellCheckUnderline)
    added = sorted((r.start, r.start + r.length) for r in sheet.document().findBlockByNumber(1).layout().formats()
                   if r.format.background().style() != Qt.BrushStyle.NoBrush)  # lo puesto, de fondo (GitHub)
    start, end = app.TextEditor.issue_range(sheet.document().findBlockByNumber(0), types.SimpleNamespace(span=(3, 7)))
    c.setPosition(sheet.document().findBlockByNumber(0).position() + start)
    c.setPosition(sheet.document().findBlockByNumber(0).position() + end, QTextCursor.MoveMode.KeepAnchor)
    assert spell == [(10, 17)] and added == [(6, 11)], (spell, added)
    assert c.selectedText() == "hola", c.selectedText()


def test_editor_sheet_colors_once_when_opening():
    """Abrir un capítulo colorea cada párrafo una vez, y la primera tecla solo el suyo: antes se coloreaba tres
    veces y la primera tecla congelaba la hoja más de un segundo en un capítulo largo."""
    from lnc.qt import qtk

    from lnc.editor import editor

    qtk.app()
    calls = []

    class Counted(editor.sheet.Look):
        def highlightBlock(self, text):
            calls.append(text)
            super().highlightBlock(text)

    real, editor.sheet.Look = editor.sheet.Look, Counted
    try:
        sheet = editor.Sheet()
        sheet.resize(600, 400)
        sheet.show()
        sheet.unknown = {"dijó"}
        sheet.set_content([(k, f"Ella dijó que sí, párrafo {k}.") for k in range(60)], {})
        qtk.pump()
        opened = len(calls)
        calls.clear()
        cursor = sheet.textCursor()
        cursor.insertText("x")
        qtk.pump()
        typed = len(calls)
        underlined = len(sheet.misspelled())
        sheet.close()
    finally:
        editor.sheet.Look = real
    assert opened == 60 and typed == 1, (opened, typed)
    assert underlined == 60, underlined


def sheet_with(lines):
    """Hoja suelta con lines de section_text; el párrafo n viene del bloque n."""
    from lnc.editor import editor
    from lnc.qt import qtk
    qtk.app()
    sheet = editor.Sheet()
    sheet.set_content(list(enumerate(lines)), {})
    return sheet


def test_sheet_regex_find_and_replace_with_groups():
    """Con expresión regular, buscar casa el patrón y reemplazar admite grupos; una expresión que casa vacío no
    se queda en un bucle."""
    from PySide6.QtGui import QTextCursor
    sheet = sheet_with(["Tenía 12 años y <i>3</i> gatos.", "Nada aquí."])
    found = sheet.find_next("[0-9]+", regex=True) and sheet.textCursor().selectedText()
    replaced = sheet.replace_current("([0-9]+)", r"«\1»", regex=True)
    count = sheet.replace_all("([0-9]+) gatos", r"\1 perros", regex=True)
    empty = sheet.replace_all("x*", "y", regex=True)
    text = sheet.toPlainText()
    plain = sheet.replace_all("[0-9]", "N")  # sin regex, los corchetes son texto
    # una que puede casar vacío halla lo que no lo es: «a*» en «Nada» no se quedaba en la vacía del principio
    sheet.moveCursor(QTextCursor.MoveOperation.Start)
    vowels = sheet.find_next("a*", regex=True) and sheet.textCursor().selectedText()
    assert vowels == "a", vowels
    assert found == "12" and replaced, (found, replaced)
    assert count == 1 and empty == 0 and plain == 0, (count, empty, plain)
    assert text.startswith("Tenía «12» años y 3 perros."), text


def test_sheet_symbols_and_typography():
    """Raya, puntos y comillas con Ctrl+Alt como Word; con texto elegido, las comillas lo envuelven. AltGr+2
    (Ctrl+Alt) sigue escribiendo «@». «Corregir tipografía» pone rayas y comillas conservando la cursiva, en
    un solo paso de deshacer."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeyEvent, QTextCursor
    from PySide6.QtCore import QEvent
    sheet = sheet_with(["Hola mundo", '-Ven aquí -dijo <i>"Tino"</i>.', "Nada que cambiar."])

    def key(k, text=""):
        mods = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
        sheet.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, k, mods, text))

    cursor = sheet.document().find("mundo")  # elegida
    sheet.setTextCursor(cursor)
    key(Qt.Key.Key_Q)
    sheet.moveCursor(QTextCursor.MoveOperation.EndOfBlock)
    key(Qt.Key.Key_Minus)
    key(Qt.Key.Key_Period)
    key(Qt.Key.Key_2, "@")  # AltGr+2 en un teclado español
    first = sheet.document().firstBlock().text()
    before = sheet.content()
    changed = sheet.fix_typography()
    fixed = sheet.content().split("\n\n")[1]
    sheet.undo()
    undone = sheet.content() == before
    assert first == "Hola «mundo»—…@", first
    assert changed == 1 and fixed == "—Ven aquí —dijo <i>«Tino»</i>.", (changed, fixed)
    assert undone, sheet.content()


def test_sheet_changes_and_restore():
    """Un párrafo editado cuenta como cambiado y vuelve a su línea original; uno partido o unido no se
    ofrece para volver (duplicaría o perdería texto): ahí está Deshacer."""
    from PySide6.QtGui import QTextCursor
    sheet = sheet_with(["Uno <i>dos</i>.", "Tres cuatro.", "Cinco seis.", "Siete."])
    loaded = [0, 1, 2, 3]
    doc = sheet.document()
    clean = sheet.changed_blocks()
    cursor = doc.find("dos")
    cursor.insertText("DOS")
    edited = [b.text() for b in sheet.changed_blocks()]
    first = doc.firstBlock()
    ok = sheet.can_restore(first, loaded)
    sheet.restore(first)
    restored = sheet.content().split("\n\n")[0]
    cursor = doc.find("cuatro")  # partir «Tres cuatro.»
    cursor.setPosition(cursor.selectionStart())
    sheet.setTextCursor(cursor)
    sheet.split_here()
    split = [sheet.can_restore(b, loaded) for b in sheet.block_of(1)]
    cursor = doc.find("Cinco")
    sheet.setTextCursor(cursor)
    sheet.join_next()  # «Cinco seis.» + «Siete.»
    joined = sheet.can_restore(sheet.block_of(2)[0], loaded)
    assert clean == [] and edited == ["Uno DOS."] and ok, (clean, edited, ok)
    assert restored == "Uno <i>dos</i>.", restored
    assert split == [False, False] and joined is False, (split, joined)


def test_sheet_changed_paragraphs_follow_format_and_undo_quickly():
    """Los párrafos cambiados se recuerdan entre pausas al escribir, pero una cursiva puesta o quitada, un
    deshacer o un rehacer se notan igual; mirar 800 párrafos otra vez no cuesta casi nada."""
    import time

    from PySide6.QtGui import QTextCursor
    sheet = sheet_with([f"Párrafo {k} con texto." for k in range(800)])
    doc = sheet.document()
    first = sheet.changed_blocks()
    start = time.perf_counter()
    again = sheet.changed_blocks()
    took = time.perf_counter() - start
    cursor = doc.find("texto")
    sheet.setTextCursor(cursor)
    sheet.toggle_italic()
    italic = [b.text() for b in sheet.changed_blocks()]
    sheet.undo()
    undone = sheet.changed_blocks()
    sheet.redo()
    redone = [b.text() for b in sheet.changed_blocks()]
    QTextCursor(doc.findBlockByNumber(5)).insertBlock()  # un párrafo nuevo y vacío no cuenta
    QTextCursor(doc.findBlockByNumber(5)).insertText("Nuevo.")
    added = [b.text() for b in sheet.changed_blocks()]
    assert first == again == [] and undone == [], (first, again, undone)
    assert italic == redone == ["Párrafo 0 con texto."], (italic, redone)
    assert added == ["Párrafo 0 con texto.", "Nuevo."], added
    assert took < 0.05, took


def test_sheet_replace_sources_and_split_chapter():
    """El arreglo de «Párrafo partido» une dos párrafos con una ilustración en medio y la ilustración sigue;
    un arreglo vacío quita el párrafo. «Dividir capítulo» pone un título de capítulo en el cursor."""
    from lnc.editor import editor
    sheet = sheet_with(["Empieza la frase", "[Ilustración 1]", "y sigue aquí.", "Línea suelta 12", "Final."])
    sheet.replace_sources(0, 3, "Empieza la frase y sigue aquí.\n\n[Ilustración 1]")
    joined = sheet.content().split("\n\n")
    sheet.replace_sources(3, 4, "")
    dropped = sheet.content().split("\n\n")
    cursor = sheet.document().find("sigue")
    cursor.setPosition(cursor.selectionStart())
    sheet.setTextCursor(cursor)
    sheet.split_chapter("Capítulo 2: Otro día")
    levels = editor.dump_levels(sheet.document())
    refused = not sheet.split_chapter("Otro")  # el cursor está en el título
    assert joined == ["Empieza la frase y sigue aquí.", "[Ilustración 1]", "Línea suelta 12", "Final."], joined
    assert dropped == ["Empieza la frase y sigue aquí.", "[Ilustración 1]", "Final."], dropped
    assert levels[:3] == [("Empieza la frase y", None), ("# Capítulo 2: Otro día", "Capítulo"),
                          ("sigue aquí.", None)], levels
    assert refused


def test_changes_shown_split_words_from_their_punctuation():
    """«Mostrar cambios»: escribir tras una palabra con punto marca solo lo escrito; con «atención.» de una pieza
    salía «atención.» tachado y «atención aaa.» puesto."""
    from lnc.editor import editor as ed
    adds, gone = ed.diff_ops("me llamó la atención.", "me llamó la atención aaa.")
    after = "me llamó la atención aaa."
    assert [after[a:a + n] for a, n in adds] == [" aaa"] and not gone, (adds, gone)
    assert ed.diff_ops("cerca del mío.", "cerca del .")[1] == [(10, "mío")]


def test_subtitles_have_their_own_color_in_the_editor():
    """En la hoja del editor el subtítulo tiene otro color que el capítulo, en los dos temas: en oscuro, con el mismo
    azul, solo los distinguía el tamaño."""
    from lnc.editor import editor as ed
    from lnc.qt import qtk
    from lnc.qt import theme
    qtk.app()
    colors = []
    for dark in (False, True):
        sheet = ed.Sheet()
        sheet.tags = theme.editor_tags(dark)
        sheet.set_content([(0, "# Capítulo"), (1, "# Subtítulo")], {}, levels={0: "Capítulo", 1: "Subtítulo"})
        sheet.look.rehighlight()
        block = sheet.document().firstBlock()
        found = []
        while block.isValid():
            ranges = block.layout().formats()  # la lista viva: su formato muere con ella
            found.append(ranges[0].format.foreground().color().name())
            block = block.next()
        colors.append(found)
    assert all(chapter != subtitle for chapter, subtitle in colors), colors
    assert colors[0][0] == theme.editor_tags(False)["heading"]["foreground"], colors


def test_editor_file_explorer_lists_separators():
    """Vista → «Archivos» tiene el grupo «Separadores» con los adornos de escena del libro, aunque vayan dibujados
    dentro del texto (Separador: «Icono del original»); doble clic los muestra."""
    from lnc.ventana import app
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 10), False)
    pix.clear_with(90)
    ornament = pix.tobytes("png")
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."),
                                      B("break", 1, "", image=ornament), B("p", 1, "Dos.")], [0])
    editor.toggle_files()
    groups = {editor.files.topLevelItem(n).text(0): editor.files.topLevelItem(n)
              for n in range(editor.files.topLevelItemCount())}
    seps = groups.get("Separadores")
    names = [seps.child(n).text(0) for n in range(seps.childCount())] if seps else []
    if seps:
        editor.files_go(seps.child(0))
    viewer = editor.file_view
    picture = viewer.findChild(app.QLabel).pixmap().width() if viewer else 0
    if viewer:
        viewer.close()
    editor.toggle_files()
    editor.win.done(0)
    window.close()
    assert "Separadores" in groups, list(groups)
    assert names == ["separador-1.png"], names
    assert picture == 40, picture


def test_paragraph_style_of_titles_whose_row_is_not_chapter_or_subtitle():
    """Un título cuya fila es «Quitar», «Separador» o «Índice» (la «Sinopsis» de un EPUB) sale en la cinta como
    título: con su tipo de fila, «Página siguiente» daba «Algo falló» (list.index: x not in list)."""
    from PySide6.QtGui import QTextCursor

    from lnc.ventana import app
    from lnc.editor import texteditor
    from lnc.editor import editor
    from lnc.qt import qtk
    qtk.app()
    sheet = editor.Sheet()
    sheet.set_content([(0, "# Sinopsis"), (1, "# Contenido"), (2, "# Parte"), (3, "# Prólogo"), (4, "Texto.")], {},
                      levels={0: app.CUT, 1: app.INDEX, 2: app.SEP, 3: app.OFF})
    styles = []
    block = sheet.document().firstBlock()
    while block.isValid():
        sheet.setTextCursor(QTextCursor(block))
        styles.append(sheet.paragraph_style())
        block = block.next()
    assert styles == ["Capítulo", "Capítulo", "Capítulo", "Subtítulo", "Normal"], styles
    assert all(s in texteditor.STYLES for s in styles)


def test_editor_set_text_redoes_only_what_changed():
    """set_text (código HTML, hoja web) rehace solo los párrafos que cambian: los demás quedan como estaban (antes
    rehacía la hoja entera, medio segundo en cada tecla). Una lista sigue siendo una sola al cambiar un punto."""
    from lnc.editor import editor
    sheet = visual_sheet([(1, "Uno."), (2, "<lista decimal>Primero"), (3, "<lista decimal>Segundo"), (4, "Fin.")])
    doc = sheet.document()
    first = doc.firstBlock().revision()
    text = editor.dump(doc)
    same = sheet.set_text(text)
    sheet.set_text(text.replace("Segundo", "Segundo bis"))
    lists = {doc.findBlockByNumber(n).textList() is not None for n in (1, 2)}
    one = doc.findBlockByNumber(1).textList() == doc.findBlockByNumber(2).textList()
    kept = doc.firstBlock().revision() == first
    sheet.set_text(editor.dump(doc).replace("\n\nFin.", ""))  # borrar el último
    gone = editor.dump(doc)
    sheet.set_text(gone + "\n\nNuevo.")  # uno nuevo al final
    assert same is False and lists == {True} and one and kept, (same, lists, one, kept)
    assert "Segundo bis" in gone and "Fin." not in gone, gone
    assert editor.dump(doc).endswith("Segundo bis\n\nNuevo."), editor.dump(doc)
    assert [editor.source_of(doc.findBlockByNumber(n)) for n in range(4)] == [1, 2, 3, 3]


def test_editor_set_text_with_a_table_redoes_only_that_table():
    """Un cambio en una celda (hoja web, código) rehace la tabla con sus párrafos vecinos, no el capítulo entero
    (lento en capítulos largos); la tabla sigue siendo una sola."""
    from lnc.editor import editor
    sheet = visual_sheet([(1, "Uno."), (2, "Dos."), (3, "<tabla cabecera>A | B"), (4, "<tabla>1 | 2"), (5, "Tres."),
                          (6, "Cuatro.")])
    doc = sheet.document()
    first, last = doc.firstBlock().revision(), doc.lastBlock().revision()
    text = editor.dump(doc)
    assert sheet.set_text(text.replace("1 | 2", "1 | 22"))
    tables = {t.firstPosition() for b in range(doc.blockCount()) if (t := editor.table_of(doc.findBlockByNumber(b)))}
    assert doc.firstBlock().revision() == first and doc.lastBlock().revision() == last
    assert editor.dump(doc) == text.replace("1 | 2", "1 | 22") and len(tables) == 1, editor.dump(doc)
    sheet.set_text(editor.dump(doc).replace("Tres.", "Tres bis."))  # el párrafo de detrás de la tabla
    assert "1 | 22\n\nTres bis.\n\nCuatro." in editor.dump(doc), editor.dump(doc)
    # una lista pegada a la tabla sigue siendo una sola al cambiar una celda (crecía por la tabla y la partía)
    listed = visual_sheet([(1, "<tabla>A | B"), (2, "<lista decimal>Uno"), (3, "<lista decimal>Dos"), (4, "Fin.")])
    ldoc = listed.document()
    listed.set_text(editor.dump(ldoc).replace("A | B", "A | C"))
    items = [b for n in range(ldoc.blockCount()) if (b := ldoc.findBlockByNumber(n)).textList() is not None]
    assert len(items) == 2 and items[0].textList() == items[1].textList(), editor.dump(ldoc)
    # en el EPUB, un hueco entre filas (una ilustración quitada) separa las tablas
    rows = [(1, convert.Block("p", 1, "A | B", align="table")), (3, convert.Block("p", 1, "C | D", align="table"))]
    assert [len(group) for table, group in convert.group_table_blocks(rows) if table] == [1, 1]


def test_editor_inserts_new_pictures():
    """«Imagen» de la cinta (Insertar) y Ctrl+V de una imagen copiada o de archivos de imagen del Explorador ponen
    una imagen tras el párrafo; un Ctrl+Z la quita. Al aceptar es una ilustración nueva del libro, con su fila en la
    lista, y la revisión la recupera al reabrir el PDF (_replay); texto pegado sigue siendo texto."""
    from lnc.ventana import app
    from PySide6.QtCore import QMimeData, QUrl
    from PySide6.QtGui import QImage, QTextCursor

    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 1, "Dos.")], [0])
    sheet = editor.sheet
    png = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 30, 20), False)
    png.clear_with(90)
    picture = TMP / f"dibujo-{time_ns()}.png"
    picture.write_bytes(png.tobytes("png"))
    sheet.goto_source(1)
    saved = app.filedialog.askopenfilename
    try:
        app.filedialog.askopenfilename = lambda **kwargs: str(picture)
        next(a for a in editor.picture_btn.menu().actions() if a.text() == "Desde un archivo…").trigger()
    finally:
        app.filedialog.askopenfilename = saved
    from_file = sheet.content().split("\n\n")
    sheet.moveCursor(QTextCursor.MoveOperation.End)
    copied = QMimeData()
    copied.setImageData(QImage(12, 8, QImage.Format.Format_RGB32))
    sheet.insertFromMimeData(copied)
    pasted = sheet.content().split("\n\n")
    sheet.undo()
    undone = sheet.content().split("\n\n")
    files = QMimeData()
    files.setUrls([QUrl.fromLocalFile(str(picture)), QUrl.fromLocalFile(str(picture))])
    sheet.insertFromMimeData(files)
    two = sheet.content().split("\n\n")
    sheet.undo()
    text = QMimeData()
    text.setText("Tres.")
    text.setImageData(QImage(12, 8, QImage.Format.Format_RGB32))  # Word también pone una imagen de lo copiado
    sheet.insertFromMimeData(text)
    words = sheet.content().split("\n\n")
    editor.save()
    kinds = [(b.kind, b.keep, bool(b.image)) for b in window.book.blocks]
    rows = [window.tree.set(i, "inc") for i in window.tree.get_children()]
    edits = list(window.edits)
    window.close()
    name = from_file[2][len("[Imagen "):-1]
    assert from_file == ["# Capítulo 1", "Uno.", f"[Imagen {name}]", "Dos."], from_file
    assert (app._images() / name).read_bytes()[:3] == b"\xff\xd8\xff", name  # guardada en JPEG
    assert len(pasted) == 5 and pasted[-1].startswith("[Imagen ") and undone == from_file, (pasted, undone)
    assert two[-2:] == [f"[Imagen {name}]"] * 2 and len(two) == 6, two
    assert words[-1] == "Dos.Tres.", words
    assert kinds == [("heading", True, False), ("p", True, False), ("image", True, True), ("p", True, False)], kinds
    assert rows == [app.ON, app.IMG], rows
    book = convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 1, "Dos.")], [0])
    app._replay(book, {"edits": edits})
    assert [b.kind for b in book.blocks] == ["heading", "p", "image", "p"] and book.blocks[2].image, edits


def test_window_editor_copies_picture_for_other_programs():
    """Copiar una ilustración (o una imagen nueva) de la hoja deja la imagen en el portapapeles: pegada en Paint o
    en el historial de Windows salía vacía. Pegada en la hoja sigue siendo la misma ilustración, sin duplicarse."""
    from PySide6.QtGui import QTextCursor
    from PySide6.QtWidgets import QApplication

    B = convert.Block
    art = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 40), False)
    art.clear_with(120)
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("image", 1, image=art.tobytes("jpg")),
                                      B("p", 1, "Uno.")], [0])
    sheet = editor.sheet
    block = sheet.document().findBlockByNumber(1)
    c = QTextCursor(block)
    c.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(c)
    sheet.copy()
    root.update()
    formats = QApplication.clipboard().mimeData().formats()
    image = QApplication.clipboard().image()
    sheet.moveCursor(QTextCursor.MoveOperation.End)
    sheet.paste()
    content = sheet.content()
    editor.win.done(0)
    window.close()
    QApplication.clipboard().clear()  # con la imagen dentro, el Qt de pruebas (offscreen) se cae al salir
    assert (image.width(), image.height()) == (60, 40), (formats, image.size())
    assert content == "# Capítulo 1\n\n[Ilustración 1]\n\nUno.", content


def test_editor_changes_illustration():
    """Clic derecho en una ilustración: «Cambiar ilustración…» la cambia en el libro (App.replace_image) y la hoja
    muestra ya la nueva con su forma; el texto no cuenta como cambiado."""
    import dataclasses
    from PySide6.QtGui import QTextCursor

    B = convert.Block
    wide = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 400, 100), False)
    wide.clear_with(200)
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("image", 1, image=JPEG), B("p", 1, "Uno.")],
                                     [0])

    def fake(k, parent=None):
        window.book.blocks[k] = dataclasses.replace(window.book.blocks[k], image=wide.tobytes("png"))
        return parent is editor.win

    window.replace_image = fake

    def size():
        block = editor.sheet.document().findBlockByNumber(1)
        f = block.begin().fragment().charFormat().toImageFormat()
        return round(f.width() / f.height(), 1)

    before = size()
    pos = editor.sheet.cursorRect(QTextCursor(editor.sheet.document().findBlockByNumber(1))).center()
    actions = [a.text() for a in editor.mark_menu(pos).actions()]
    editor.change_picture(1)
    after = size()
    dirty = editor.dirty()
    editor.win.done(0)
    window.close()
    assert "Cambiar ilustración…" in actions, actions
    assert before != 4.0 and after == 4.0 and not dirty, (before, after, dirty)


def test_editor_illustration_moved_to_other_chapter_keeps_its_image():
    """Una ilustración cortada en un capítulo y pegada en otro se perdía al aceptar: edit_section solo recupera las
    de su capítulo y la dejaba como un párrafo «[Ilustración 1]». Ahora llega con su imagen, la del capítulo de
    origen se va, y suelta en medio de un párrafo va tras él, sin partirlo."""
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    art = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 30, 40), False)
    art.clear_with(90)
    picture = art.tobytes("jpg")
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("image", 1, image=picture), B("p", 1, "Uno."),
                                      B("heading", 2, "Capítulo 2"), B("p", 2, "Dos tres cuatro.")], [0, 3])
    sheet = editor.sheet
    doc = sheet.document()
    cursor = QTextCursor(doc.findBlockByNumber(1))
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(cursor)
    sheet.cut()
    editor.step_section(1)
    root.update()
    target = QTextCursor(sheet.document().findBlockByNumber(1))
    target.setPosition(target.position() + 4)  # en medio de «Dos tres cuatro.»
    sheet.setTextCursor(target)
    sheet.paste()
    shown = sheet.content().split("\n\n")
    editor.save()
    root.update()
    blocks = [(b.kind, b.html if b.kind != "image" else b.image == picture) for b in window.book.blocks]
    window.close()
    from PySide6.QtWidgets import QApplication
    QApplication.clipboard().clear()  # con la imagen dentro, el Qt de pruebas (offscreen) se cae al salir
    assert shown[1] == "Dos tres cuatro." and shown[2].startswith("[Imagen "), shown
    assert blocks == [("heading", "Capítulo 1"), ("p", "Uno."), ("heading", "Capítulo 2"), ("p", "Dos tres cuatro."),
                      ("image", True)], blocks


def test_editor_page_as_image():
    """«Imagen ▾ → Página del original…» (Insertar) pone la página del original que se ve a la derecha como imagen
    tras el párrafo del cursor: créditos o saludos del grupo que como texto se pierden. Al aceptar es una ilustración."""
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 2, "Dos.")], [0])
    from PySide6.QtGui import QTextCursor
    action = next(a for a in editor.picture_btn.menu().actions() if a.text().startswith("Página del original"))
    editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().findBlockByNumber(1)))  # en «Uno.»
    editor.page = 1
    action.trigger()
    root.update()
    lines = editor.sheet.content().split("\n\n")
    editor.save()
    root.update()
    kinds = [b.kind for b in window.book.blocks]
    image = window.book.blocks[2].image if kinds[2:3] == ["image"] else b""
    window.close()
    assert lines[1] == "Uno." and lines[2].startswith("[Imagen "), lines
    assert kinds == ["heading", "p", "image", "p"] and image[:3] == b"\xff\xd8\xff", kinds


def test_editor_sheet_frames_round_trip_and_toggle():
    """Los párrafos en recuadro se ven juntos y con borde en la hoja, vuelven igual al texto («<marco>») y el botón
    «Recuadro» los mete y los saca, con un solo deshacer."""
    from lnc.qt import qtk
    from PySide6.QtGui import QTextCursor

    from lnc.editor import editor

    qtk.app()
    sheet = editor.Sheet()
    lines = [(1, "Antes."), (2, "<marco>■ <b>Lorna</b>"), (3, "<marco><b>HP: 10/10</b>"), (4, "Después.")]
    sheet.set_content(lines, {})
    assert sheet.content() == "\n\n".join(line for _, line in lines), sheet.content()
    doc = sheet.document()
    second, third = doc.findBlockByNumber(1).blockFormat(), doc.findBlockByNumber(2).blockFormat()
    assert second.topMargin() > 0 and second.bottomMargin() == 0 and third.leftMargin() > second.leftMargin()
    sheet.resize(500, 400)
    image = sheet.viewport().grab().toImage()  # el doble borde: dos líneas largas arriba y dos abajo
    back = image.pixelColor(5, 5)
    long = [y for y in range(image.height()) if sum(image.pixelColor(x, y) != back for x in range(60, 440, 4)) > 80]
    assert len(long) == 4, long
    c = sheet.textCursor()
    c.setPosition(doc.findBlockByNumber(3).position())
    sheet.setTextCursor(c)
    assert not sheet.is_framed()
    sheet.toggle_frame()
    assert sheet.is_framed() and sheet.content().endswith("<marco>Después."), sheet.content()
    c.setPosition(doc.findBlockByNumber(1).position())
    c.setPosition(doc.findBlockByNumber(3).position() + 2, QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(c)
    sheet.toggle_frame()
    assert "<marco>" not in sheet.content(), sheet.content()
    sheet.undo()
    assert sheet.content().count("<marco>") == 3, sheet.content()


def test_editor_sheet_has_no_empty_paragraphs_after_style_change():
    """Nageki 1, epílogo: párrafos invisibles en la hoja (hueco con el texto «debajo») hasta ensancharla. Tras un
    cambio de estilo Qt maqueta a trozos; si entonces llega el subrayado del corrector, da la maquetación por
    acabada y deja párrafos sin líneas. Ningún párrafo con texto se queda sin maquetar."""
    import random

    from lnc.qt import qtk

    from lnc.editor import editor

    root = qtk.app()
    rnd = random.Random(3)
    words = "la casa del bosque tenía una puerta roja y nadie sabía quién vivía allí maná zzkx".split()
    sheet = editor.Sheet()
    sheet.resize(530, 420)
    sheet.show()
    sheet.set_content([(k, " ".join(rnd.choice(words) for _ in range(rnd.randint(3, 120)))) for k in range(432)], {})
    sheet.setStyleSheet(sheet.styleSheet() + " ")  # como un cambio de tema o de zoom de la ventana
    sheet.look.set_unknown({"maná", "zzkx"}, changed={"maná", "zzkx"})
    for _ in range(200):
        root.processEvents()
    empty, block = 0, sheet.document().firstBlock()
    while block.isValid():
        empty += block.layout().lineCount() == 0
        block = block.next()
    sheet.close()
    assert empty == 0, empty


def test_editor_sheet_joins_lists_left_together():
    """Borrar el párrafo entre dos listas numeradas del mismo estilo las une, como salen en el EPUB (1, 2, 3, 4 y
    no 1, 2 / 1, 2); Ctrl+Z devuelve el párrafo y las dos listas de una vez. De otro estilo, siguen aparte."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeyEvent, QTextCursor

    from lnc.editor import editor
    from lnc.qt import qtk

    qtk.app()
    sheet = editor.Sheet()
    lines = [(1, "<lista decimal>Uno"), (2, "<lista decimal>Dos"), (3, "En medio."), (4, "<lista decimal>Tres"),
             (5, "<lista decimal>Cuatro"), (6, "Fin."), (7, "<lista disc>Punto")]
    sheet.set_content(lines, {})
    doc = sheet.document()

    def numbers():
        """(lista, número) de cada párrafo en lista."""
        out, block = [], doc.firstBlock()
        while block.isValid():
            group = block.textList()
            out.append(group and (group.objectIndex(), group.itemNumber(block)))
            block = block.next()
        return out

    def delete_paragraph(n):
        c = QTextCursor(doc.findBlockByNumber(n))
        c.setPosition(doc.findBlockByNumber(n + 1).position(), QTextCursor.MoveMode.KeepAnchor)
        sheet.setTextCursor(c)
        sheet.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_Delete, Qt.KeyboardModifier.NoModifier))
        steps.append(len(added))

    steps, added = [], []
    doc.undoCommandAdded.connect(lambda: added.append(1))

    before = numbers()
    delete_paragraph(2)
    joined = numbers()
    delete_paragraph(4)  # «Fin.»: la de viñetas sigue aparte
    other = numbers()
    sheet.undo()
    sheet.undo()
    back = numbers()
    assert before[0][0] != before[3][0], before
    assert steps == [1, 2], steps  # la unión, en el mismo paso que el borrado
    assert [n for _, n in joined[:4]] == [0, 1, 2, 3] and len({g for g, _ in joined[:4]}) == 1, joined
    assert other[4][0] != other[0][0] and other[4][1] == 0, other
    assert back == before and sheet.content() == "\n\n".join(line for _, line in lines), (back, sheet.content())


def test_editor_sheet_pastes_plain_text():
    """Ctrl+Alt+V pega solo el texto: lo copiado de la web con cursiva, color y enlace llega sin nada de eso; Ctrl+V
    lo sigue pegando con su formato. Un solo Ctrl+Z lo quita."""
    from PySide6.QtCore import QMimeData, Qt
    from PySide6.QtGui import QKeyEvent, QTextCursor
    from PySide6.QtWidgets import QApplication

    from lnc.editor import editor
    from lnc.qt import qtk

    qtk.app()
    sheet = editor.Sheet()
    sheet.set_content([(1, "Antes: ")], {})
    sheet.moveCursor(QTextCursor.MoveOperation.End)
    mime = QMimeData()
    mime.setHtml('<i>hola</i> <span style="color:red">gran</span> <a href="https://x.es">mundo</a>')
    mime.setText("hola gran mundo")
    QApplication.clipboard().setMimeData(mime)
    sheet.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, Qt.Key.Key_V,
                                  Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier))
    plain = sheet.content()
    sheet.undo()
    undone = sheet.content()
    sheet.paste()
    formatted = sheet.content()
    assert plain == "Antes: hola gran mundo", plain
    assert undone == "Antes: ", undone
    assert "<i>hola</i>" in formatted, formatted


def test_editor_sheet_aligns_inside_frames_and_makes_lists():
    """En un recuadro el texto iba siempre a la izquierda y pegado; ahora se centra o va a la derecha («<marco
    centro>») y sus párrafos se separan un poco. Los párrafos elegidos se vuelven lista de viñetas o numerada
    («<lista decimal>»), como en Word: Intro en un elemento vacío sale de ella y todo se deshace de una vez."""
    from lnc.qt import qtk
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor

    from lnc.editor import editor

    qtk.app()
    sheet = editor.Sheet()
    lines = [(1, "Antes."), (2, "<marco>NOMBRE: Teto"), (3, "<marco derecha>CLASE: Espadachín"),
             (4, "<lista decimal>Uno"), (5, "<lista decimal>Dos"), (6, "<lista disc>Punto"), (7, "Después.")]
    sheet.set_content(lines, {})
    assert sheet.content() == "\n\n".join(line for _, line in lines), sheet.content()
    doc = sheet.document()

    def at(n, end=None):
        c = sheet.textCursor()
        c.setPosition(doc.findBlockByNumber(n).position())
        if end is not None:
            c.setPosition(doc.findBlockByNumber(end).position() + 1, QTextCursor.MoveMode.KeepAnchor)
        sheet.setTextCursor(c)

    def line(n):
        return sheet.content().split("\n\n")[n]

    third = doc.findBlockByNumber(2)
    assert third.blockFormat().topMargin() == editor.FRAME_GAP and third.blockFormat().alignment() & Qt.AlignmentFlag.AlignRight
    assert doc.findBlockByNumber(3).textList() == doc.findBlockByNumber(4).textList() != doc.findBlockByNumber(5).textList()
    at(1)
    sheet.toggle_center()
    assert line(1) == "<marco centro>NOMBRE: Teto" and sheet.is_framed() and sheet.is_centered(), line(1)
    sheet.set_align(None)
    assert line(1) == "<marco>NOMBRE: Teto", line(1)
    sheet.undo()
    sheet.undo()
    assert sheet.content() == "\n\n".join(line for _, line in lines), sheet.content()
    at(0, 1)  # dos párrafos, uno en recuadro: lista con letras; salen del recuadro
    sheet.set_list("lower-alpha")
    assert (line(0), line(1)) == ("<lista lower-alpha>Antes.", "<lista lower-alpha>NOMBRE: Teto"), sheet.content()
    sheet.undo()
    assert sheet.content() == "\n\n".join(line for _, line in lines), sheet.content()
    at(6)
    sheet.set_list("disc")  # se une a la lista de arriba, del mismo estilo
    assert line(6) == "<lista disc>Después." and doc.findBlockByNumber(6).textList() == doc.findBlockByNumber(5).textList()
    sheet.set_list("disc")  # el mismo estilo otra vez: la quita
    assert line(6) == "Después." and sheet.list_style() is None, line(6)
    c = sheet.textCursor()
    c.setPosition(doc.findBlockByNumber(4).position() + 3)  # final de «Dos»
    sheet.setTextCursor(c)
    sheet.split_here()  # elemento nuevo, vacío
    assert sheet.list_style() == "decimal"
    sheet.split_here()  # Intro en el vacío: fuera de la lista
    assert sheet.list_style() is None and sheet.content() == "\n\n".join(line for _, line in lines), sheet.content()
    sheet.moveCursor(QTextCursor.MoveOperation.End)
    sheet.split_here()
    sheet.set_list("decimal")  # como Word: la lista se empieza en el párrafo vacío y luego se escribe
    started = sheet.list_style()
    sheet.textCursor().insertText("Nuevo")
    assert started == "decimal" and sheet.content().endswith("Después.\n\n<lista decimal>Nuevo"), (started, sheet.content())


def test_editor_visual_table_create_edit_templates_and_delete():
    """Editor visual de tablas: crea una tabla con celdas vacías y formato, la detecta con table_at, permite editar
    filas/columnas/orden y plantillas en un solo deshacer, ofrece «Editar tabla…» en el clic derecho y llega al EPUB."""
    from PySide6.QtCore import QTimer, Qt
    from PySide6.QtGui import QTextCursor
    from lnc.ventana import app
    from lnc.editor import editor

    row_html = convert.table_parts([("Atributo |  | 10", False, [])])[0]
    assert "<tr><td>Atributo</td><td></td><td>10</td></tr>" in row_html, row_html

    root, window, ed = editor_on([convert.Block("heading", 1, "Capítulo 1"),
                                  convert.Block("p", 1, "Antes."),
                                  convert.Block("p", 1, "Después.")], [0])
    try:
        # Insertar desde el diálogo visual usando una plantilla + añadir fila + mover fila
        cur = ed.sheet.textCursor()
        cur.setPosition(ed.sheet.document().findBlockByNumber(1).position())
        ed.sheet.setTextCursor(cur)

        def drive_insert():
            dlg = ed.table_window
            dlg.parts["template"].setCurrentText("Pantalla de estado")
            dlg.parts["add_row"]()
            r = dlg.parts["table"].rowCount() - 1
            dlg.parts["table"].item(r, 0).setText("Rango")
            dlg.parts["table"].item(r, 1).setText("<i>S</i>")
            dlg.parts["table"].setCurrentCell(r, 0)
            dlg.parts["move_up"]()
            # N pone la negrita en la celda elegida y otra vez la quita
            dlg.parts["bold"]()
            assert dlg.parts["table"].item(r - 1, 0).text() == "<b>Rango</b>"
            dlg.parts["bold"]()
            assert dlg.parts["table"].item(r - 1, 0).text() == "Rango"
            # la vista previa: la tabla con su formato entre los párrafos de alrededor
            dlg.parts["render"]()
            shown = dlg.parts["preview"].toPlainText()
            assert "Antes." in shown and "Rango" in shown and "Después." in shown, shown
            assert "<i>" not in shown and "Atributo" in shown, shown
            dlg.parts["ok"].click()

        QTimer.singleShot(0, drive_insert)
        ed.table_dialog()
        lines = ed.sheet.content().split("\n\n")
        assert lines[1] == "Antes." and lines[-1] == "Después.", lines
        assert lines[2] == "<tabla cabecera sin-verticales>Atributo | Valor", lines  # la plantilla trae su formato
        assert any("<i>S</i>" in ln for ln in lines), lines

        # Cursor dentro de la tabla -> table_at la detecta y clic derecho ofrece «Editar tabla…» y «Quitar tabla»
        tbl_block = ed.sheet.document().findBlockByNumber(2)
        c = QTextCursor(tbl_block)
        ed.sheet.setTextCursor(c)
        found = ed.sheet.table_at()
        assert found is not None and found[3] is True and found[2][0] == ["Atributo", "Valor"], found
        menu = ed.mark_menu(ed.sheet.cursorRect(c).center())
        actions = [a.text() for a in menu.actions()]
        assert "Editar tabla…" in actions and "Quitar tabla" in actions, actions

        # Editar tabla existente (sin cabecera, añadir columna) y comprobar que un solo Ctrl+Z la revierte
        before_edit = ed.sheet.content()

        def drive_edit():
            dlg = ed.table_window
            assert dlg.windowTitle() == "Editar tabla"
            dlg.parts["head"].setChecked(False)
            dlg.parts["add_col"]()
            dlg.parts["table"].item(0, 2).setText("Notas")
            # formato: texto centrado y sin rayas entre columnas, en la cuadrícula y en la vista previa
            dlg.parts["table"].selectAll()  # Ctrl+A: «Centro» a todas las celdas
            dlg.parts["align"](1)
            dlg.parts["borders"]["sin-verticales"].setChecked(False)
            assert dlg.parts["options"]() == ["sin-verticales"], dlg.parts["options"]()
            assert dlg.parts["letters"](0) == "ccc", dlg.parts["letters"](0)
            assert dlg.parts["table"].item(0, 0).textAlignment() & Qt.AlignmentFlag.AlignHCenter
            dlg.parts["render"]()
            assert "Notas" in dlg.parts["preview"].toPlainText()
            dlg.parts["ok"].click()

        QTimer.singleShot(0, drive_edit)
        ed.table_dialog()
        edited_lines = ed.sheet.content().split("\n\n")
        assert edited_lines[2].startswith("<tabla centro sin-verticales>") and "Notas" in edited_lines[2], edited_lines
        assert all(line.startswith("<tabla centro sin-verticales>") for line in edited_lines[2:-1]), edited_lines
        found = ed.sheet.table_at(ed.sheet.document().findBlockByNumber(2))
        assert found[3:5] == (False, ["sin-verticales"]) and set(found[5]) == {"ccc"}, found[3:]

        # al volver a abrirla, el cuadro trae su formato
        def drive_reopen():
            dlg = ed.table_window
            assert dlg.parts["options"]() == ["sin-verticales"], dlg.parts["options"]()
            assert dlg.parts["letters"](1) == "ccc" and dlg.parts["aligns"].checkedId() == 1
            assert not dlg.parts["borders"]["sin-verticales"].isChecked()
            dlg.parts["cancel"].click()

        ed.sheet.setTextCursor(QTextCursor(ed.sheet.document().findBlockByNumber(2)))
        QTimer.singleShot(0, drive_reopen)
        ed.table_dialog()
        ed.sheet.undo()
        assert ed.sheet.content() == before_edit

        # Quitar tabla entera y comprobar que Antes. y Después. siguen intactos
        ed.sheet.delete_table()
        after_delete = ed.sheet.content().split("\n\n")
        assert after_delete == ["# Capítulo 1", "Antes.", "Después."], after_delete
    finally:
        ed.win.done(0)
        window.close()


def test_editor_heading_looks_like_title_not_link():
    """I5: el título del capítulo en la hoja va en la tinta del tema y seminegrita, sin subrayado ni azul de acento,
    conservando la onda de ortografía y sin alterar lo que devuelve dump()."""
    from lnc.ventana import app
    from lnc.editor import editor
    from lnc.qt import theme
    from PySide6.QtGui import QTextCharFormat

    B = convert.Block
    blocks = [B("heading", 1, "Parte Uno: Stifled Shadow"), B("p", 1, "Texto del capítulo.")]
    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    try:
        for choice, dark in (("Claro", False), ("Oscuro", True)):
            window.theme_var.set(choice)
            window.apply_theme()
            ed = app.TextEditor(window, "0", *window.section_bounds(0))
            try:
                ed.sheet.look.set_unknown({"Stifled"})
                root.update()
                block = ed.sheet.document().firstBlock()
                before_dump = editor.dump(ed.sheet.document())
                ranges = block.layout().formats()
                # Primer tramo («Parte Uno: »): sin subrayado, peso >= 600, color ink (no acento)
                title_fmt = next(r.format for r in ranges if r.start == 0)
                spell_fmt = next(r.format for r in ranges
                                 if r.start <= block.text().index("Stifled") < r.start + r.length)
                colors = theme.colors(dark)
                fg = title_fmt.foreground().color().name()
                assert not title_fmt.fontUnderline(), (choice, title_fmt.underlineStyle())
                assert title_fmt.fontWeight() >= 600, (choice, title_fmt.fontWeight())
                assert fg == colors["ink"] and fg != colors["acc"], (choice, fg, colors["ink"], colors["acc"])
                assert spell_fmt.underlineStyle() == QTextCharFormat.UnderlineStyle.SpellCheckUnderline, choice
                assert before_dump == "# Parte Uno: Stifled Shadow\n\nTexto del capítulo.", before_dump
            finally:
                ed.win.done(0)
    finally:
        window.close()


def test_table_cells_close_tags_in_each_cell():
    """Ctrl+B en una fila de tabla entera («<b>A | B</b>»): partida tal cual daba <td><b>A</td><td>B</b></td>, un
    XHTML roto que algunos lectores no abren. Cada celda cierra y reabre lo que cruza."""
    row = convert.table_parts([("<b>A | <i>B | C</i></b> | D", False, [])])[0]
    ET.fromstring(row)
    assert "<tr><td><b>A</b></td><td><b><i>B</i></b></td><td><b><i>C</i></b></td><td>D</td></tr>" in row, row
    header = convert.table_parts([("Nivel | 5", True, [])])[0]
    assert "<thead><tr><th>Nivel</th><th>5</th></tr></thead></table>" in header, header


def test_table_options_reach_the_line_the_code_view_and_the_epub():
    """«Tabla…» con formato: la alineación del texto y los bordes quitados van en el prefijo de cada fila
    («<tabla cabecera centro sin-verticales>»), vuelven igual de la hoja y de «Código HTML», y en el EPUB son el
    estilo de cada celda según su sitio (borde de fuera o de dentro)."""
    from lnc.qt import qtk

    from lnc.editor import editor

    align = convert.table_align(True, ["sin-verticales", "centro", "otra"])
    assert align == "table-head:centro sin-verticales", align
    assert convert.align_prefix(align) == "<tabla cabecera centro sin-verticales>"
    assert convert.prefix_align("<tabla cabecera centro sin-verticales>") == align
    assert convert.prefix_align("<tabla>") == "table" and convert.align_prefix("table") == "<tabla>"
    assert convert.split_prefix("<tabla derecha sin-abajo>A | B") == ("<tabla derecha sin-abajo>", "A | B")
    # fila del medio sin rayas entre filas ni columnas: solo los lados de fuera
    first, middle, last = convert.table_parts([
        ("Inicio | B", False, ["sin-horizontales", "sin-verticales", "sin-abajo"]),
        ("A | B", False, ["sin-arriba"]), ("Fin", False, ["justificado"]),
    ])
    assert middle == ('<tr><td style="border-top: 0; border-bottom: 0; border-right: 0">A</td>'
                      '<td style="border-top: 0; border-bottom: 0; border-left: 0">B</td></tr>'), middle
    assert '<td style="text-align: justify; border-top: 0; border-bottom: 0; border-right: 0">Fin</td>' in last, last
    assert "border-top: 0" not in first
    assert len(ET.fromstring(first + middle + last).findall("tbody/tr")) == 3
    # «Código HTML»: la clase con las opciones, y de vuelta la misma línea
    line = "<tabla cabecera centro sin-arriba>Nivel | 5"
    assert editor.to_code(line) == '<p class="tabla cabecera centro sin-arriba">Nivel | 5</p>'
    assert editor.from_code(editor.to_code(line)) == line
    # la hoja: set_table la pone en todas sus filas, table_at la lee y dump la devuelve
    qtk.app()
    sheet = editor.Sheet()
    sheet.set_content([(1, "Estado:")], {})
    sheet.set_table([["Nivel", "5"], ["HP", "10"]], head=True, options=["derecha", "sin-izquierda"])
    lines = sheet.content().split("\n\n")
    assert lines[1:] == ["<tabla cabecera derecha sin-izquierda>Nivel | 5", "<tabla derecha sin-izquierda>HP | 10"], lines
    assert sheet.table_at(sheet.document().findBlockByNumber(2))[3:6] == (True, ["sin-izquierda"], ["dd", "dd"])
    # cada celda con la suya: «alinear-icd», una letra por celda
    row = convert.table_parts([("A | B | C", False, ["alinear-icd"])])[0]
    assert ('<tr><td>A</td><td style="text-align: center">B</td><td style="text-align: right">C</td></tr>') in row, row
    assert convert.with_cell_aligns(["centro", "sin-abajo"], "cc") == ["sin-abajo", "centro"]
    assert convert.with_cell_aligns([], "ic") == ["alinear-ic"] and convert.with_cell_aligns([], "ii") == []
    # Las dos filas conservan su alineación y comparten los bordes de la tabla.
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [
        convert.Block("p", 1, convert._inline(convert.split_prefix(x)[1]), align=editor.align_of(x)) for x in lines]
    out = TMP / "Tabla con formato.epub"
    convert.write_epub(convert.Book("Tablas", "", b"", blocks, [0]), [(0, "Capítulo 1")], out, contents=False)
    page = next(epub_file(out, n) for n in zipfile.ZipFile(out).namelist() if n.endswith("sec001.xhtml"))
    assert '<th style="text-align: right; border-left: 0">Nivel</th>' in page, page
    assert '<td style="text-align: right">10</td>' in page, page
    assert not convert.check_epub(out), convert.check_epub(out)


def test_editor_regex_replace_sees_lookarounds():
    """Reemplazar con «foo(?=bar)» o «(?<=foo)ba»: Buscar los hallaba, pero la expresión se probaba con lo elegido
    suelto, sin lo de alrededor, y no cambiaba nada."""
    from PySide6.QtWidgets import QApplication
    from lnc.editor import editor
    QApplication.instance() or QApplication([])
    sheet = editor.Sheet()
    sheet.set_content([(1, "foobar foobaz")], {})
    assert sheet.replace_all(r"foo(?=bar)", "X", regex=True) == 1 and sheet.dumped() == "Xbar foobaz", sheet.dumped()
    sheet.set_content([(1, "foobar foobaz")], {})
    assert sheet.replace_all(r"(?<=foo)ba", "Y", regex=True) == 2 and sheet.dumped() == "fooYr fooYz", sheet.dumped()
    sheet.set_content([(1, "ab ab")], {})
    assert sheet.replace_all(r"(\w)(\w)", r"\2\1", regex=True) == 2 and sheet.dumped() == "ba ba", sheet.dumped()


def test_editor_ruby_at_cursor_edits_and_removes():
    """Furigana como Nota… y Tabla…: con el cursor en un <ruby> se encuentra (dos seguidos, cada uno el suyo), se
    cambia su lectura sin perder la cursiva de la base y, vacía, se quita dejando el texto base; desde el botón y
    desde el clic derecho, cada cambio en un paso de deshacer."""
    from PySide6.QtGui import QTextCursor
    from PySide6.QtWidgets import QInputDialog

    line = "Mira <ruby><i>漢字</i><rp>(</rp><rt>かんじ</rt><rp>)</rp></ruby><ruby>全<rt>すべ</rt></ruby>て y fin."
    root, window, ed = editor_on([convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, line)], [0])
    orig_get = QInputDialog.getText
    try:
        sheet = ed.sheet
        block = sheet.document().findBlockByNumber(1)
        kanji, zen = (block.position() + block.text().index(c) for c in "漢全")
        assert sheet.ruby_at(kanji)[2:] == ("漢字", "かんじ"), sheet.ruby_at(kanji)
        assert sheet.ruby_at(zen)[2:] == ("全", "すべ"), sheet.ruby_at(zen)
        assert sheet.ruby_at(block.position() + 1) is None

        def para():
            return sheet.dumped().split("\n\n")[1]

        # Botón «Furigana» con el cursor en uno: pide la lectura con la de ahora y la cambia
        asked = []
        QInputDialog.getText = lambda parent, title, label, text="": asked.append(text) or ("kanji", True)
        sheet.setTextCursor(QTextCursor(sheet.document().findBlock(kanji)))
        cursor = sheet.textCursor()
        cursor.setPosition(kanji + 1)
        sheet.setTextCursor(cursor)
        ed.add_ruby()
        assert asked == ["かんじ"], asked
        block = sheet.document().findBlockByNumber(1)
        zen = block.position() + block.text().index("全")
        # al rehacer las etiquetas, dos <ruby> seguidos salen como uno con dos pares base/lectura: se ve igual
        assert para() == ("Mira <ruby><i>漢字</i><rp>(</rp><rt>kanji</rt><rp>)</rp>全<rt>すべ</rt></ruby>"
                          "て y fin."), para()
        assert sheet.ruby_at(zen)[2:] == ("全", "すべ"), sheet.ruby_at(zen)

        # Clic derecho en el segundo: «Quitar furigana» deja solo «全»
        cursor = QTextCursor(sheet.document())
        cursor.setPosition(zen + 1)
        menu = ed.mark_menu(sheet.cursorRect(cursor).center())
        texts = [a.text() for a in menu.actions()]
        assert "Editar furigana…" in texts and "Quitar furigana" in texts, texts
        next(a for a in menu.actions() if a.text() == "Quitar furigana").trigger()
        root.update()
        assert para().endswith("</ruby>全て y fin."), para()

        # Lectura vacía en el cuadro: quita el primero y la cursiva se queda
        QInputDialog.getText = lambda *a, **k: ("", True)
        ed.add_ruby(kanji)
        assert para() == "Mira <i>漢字</i>全て y fin.", para()
        for _ in range(3):
            sheet.undo()
        assert para() == line, para()
        ed.win.done(0)
    finally:
        QInputDialog.getText = orig_get
        window.close()


def test_editor_ruby_keeps_neighbours_apart_and_adds_missing_reading():
    """Dos <ruby> seguidos con atributos distintos son dos: quitar uno no quita el otro. Uno sin <rt> recibe la
    lectura dentro de sí, sin perder su id ni la cursiva de la base."""
    from PySide6.QtWidgets import QApplication

    from lnc.editor import editor
    QApplication.instance() or QApplication([])
    sheet = editor.Sheet()
    sheet.set_content([(1, '<ruby id="a">甲</ruby><ruby id="b">乙<rt>おつ</rt></ruby>.')], {})
    assert sheet.ruby_at(0)[2:] == ("甲", ""), sheet.ruby_at(0)
    sheet.set_ruby(0, "")
    assert sheet.dumped() == '甲<ruby id="b">乙<rt>おつ</rt></ruby>.', sheet.dumped()
    sheet.set_content([(1, '<ruby id="r"><i>漢</i></ruby> fin')], {})
    sheet.set_ruby(0, "kan")
    assert sheet.dumped() == '<ruby id="r"><i>漢</i><rt>kan</rt></ruby> fin', sheet.dumped()
    assert sheet.ruby_at(0)[2:] == ("漢", "kan"), sheet.ruby_at(0)


def test_editor_table_direct_structural_ops_and_undo():
    """Insertar/eliminar filas y columnas directamente en la hoja conserva alineaciones, reajusta «anchos-…»
    sumando 100, quita la tabla al borrar la última fila/columna y se deshace cada cambio en un solo Ctrl+Z."""
    from PySide6.QtGui import QTextCursor

    from lnc.editor.editor.table_doc import table_of

    lines = ["Antes.", "<tabla cabecera alinear-ic anchos-40-60>A | B", "<tabla alinear-cd anchos-40-60>C | D", "Después."]
    sheet = visual_sheet(list(enumerate(lines)))
    doc = sheet.document()
    base = sheet.content()

    # insert_row(above=False) desde la fila 1 («C»): añade fila vacía con la alineación «cd» y anchos-40-60
    sheet.setTextCursor(QTextCursor(_cell_block(doc, "C")))
    assert sheet.insert_row(above=False)
    assert sheet.content().split("\n\n") == [
        "Antes.", "<tabla cabecera alinear-ic anchos-40-60>A | B", "<tabla alinear-cd anchos-40-60>C | D",
        "<tabla alinear-cd anchos-40-60> | ", "Después."], sheet.content()
    sheet.undo()
    assert sheet.content() == base, sheet.content()

    # insert_row(above=True) desde la fila 1 («C»)
    sheet.setTextCursor(QTextCursor(_cell_block(doc, "C")))
    assert sheet.insert_row(above=True)
    assert sheet.content().split("\n\n") == [
        "Antes.", "<tabla cabecera alinear-ic anchos-40-60>A | B", "<tabla alinear-cd anchos-40-60> | ",
        "<tabla alinear-cd anchos-40-60>C | D", "Después."], sheet.content()
    sheet.undo()
    assert sheet.content() == base, sheet.content()

    # insert_column(left=True) desde «A» (columna 0): parte 40 -> 20-20, copia alineación de columna 0 (i, c)
    sheet.setTextCursor(QTextCursor(_cell_block(doc, "A")))
    assert sheet.insert_column(left=True)
    added_col = sheet.content().split("\n\n")
    assert added_col == [
        "Antes.", "<tabla cabecera alinear-iic anchos-20-20-60> | A | B",
        "<tabla alinear-ccd anchos-20-20-60> | C | D", "Después."], added_col
    widths = convert.col_widths(convert.table_options(convert.prefix_align(convert.split_prefix(added_col[1])[0]))[1], 3)
    assert widths == [20, 20, 60] and sum(widths) == 100, widths
    sheet.undo()
    assert sheet.content() == base, sheet.content()

    # delete_row desde la fila 1 («C»)
    sheet.setTextCursor(QTextCursor(_cell_block(doc, "C")))
    assert sheet.delete_row()
    assert sheet.content().split("\n\n") == [
        "Antes.", "<tabla cabecera alinear-ic anchos-40-60>A | B", "Después."], sheet.content()
    sheet.undo()
    assert sheet.content() == base, sheet.content()

    # delete_column desde «B» (columna 1 de 40-60 -> queda 100) y en tabla de 3 columnas (20-20-60 -> 25-75)
    sheet.setTextCursor(QTextCursor(_cell_block(doc, "A")))
    assert sheet.insert_column(left=True)
    before_del_col = sheet.content()
    assert sheet.delete_column()  # el cursor está en la nueva columna 0 (20%): 20 y 60 -> 25 y 75
    after_del_col = sheet.content().split("\n\n")
    assert after_del_col == [
        "Antes.", "<tabla cabecera alinear-ic anchos-25-75>A | B",
        "<tabla alinear-cd anchos-25-75>C | D", "Después."], after_del_col
    sheet.undo()
    assert sheet.content() == before_del_col, sheet.content()
    sheet.undo()
    assert sheet.content() == base, sheet.content()

    # Borrar la última fila o la última columna quita la tabla entera (un deshacer)
    one_row = visual_sheet([(0, "Antes."), (1, "<tabla>Uno | Dos"), (2, "Después.")])
    one_row.setTextCursor(QTextCursor(_cell_block(one_row.document(), "Uno")))
    assert one_row.delete_row()
    assert one_row.content() == "Antes.\n\nDespués.", one_row.content()
    one_row.undo()
    assert one_row.content() == "Antes.\n\n<tabla>Uno | Dos\n\nDespués.", one_row.content()

    one_col = visual_sheet([(0, "Antes."), (1, "<tabla>Uno"), (2, "<tabla>Dos"), (3, "Después.")])
    one_col.setTextCursor(QTextCursor(_cell_block(one_col.document(), "Uno")))
    assert one_col.delete_column()
    assert one_col.content() == "Antes.\n\nDespués.", one_col.content()
    one_col.undo()
    assert table_of(_cell_block(one_col.document(), "Uno")) is not None


def test_editor_table_head_borders_and_style_round_trip():
    """toggle_head, quick_borders y set_table_style cambian los prefijos del volcado, deshacen en un paso y
    sobreviven a una recarga."""
    from PySide6.QtGui import QTextCursor

    lines = ["Antes.", "<tabla>A | B", "<tabla>C | D", "<tabla>E | F", "Después."]
    sheet = visual_sheet(list(enumerate(lines)))
    doc = sheet.document()
    base = sheet.content()
    sheet.setTextCursor(QTextCursor(_cell_block(doc, "A")))

    assert sheet.toggle_head()
    assert sheet.content().split("\n\n")[1:4] == ["<tabla cabecera>A | B", "<tabla>C | D", "<tabla>E | F"]
    assert sheet.quick_borders("Solo fuera")
    assert sheet.content().split("\n\n")[1:4] == [
        "<tabla cabecera sin-horizontales sin-verticales>A | B",
        "<tabla sin-horizontales sin-verticales>C | D",
        "<tabla sin-horizontales sin-verticales>E | F",
    ]
    assert sheet.set_table_style("cebra")
    styled = sheet.content().split("\n\n")
    assert styled[1:4] == [
        "<tabla cabecera sin-horizontales sin-verticales cebra>A | B",
        "<tabla sin-horizontales sin-verticales cebra>C | D",
        "<tabla sin-horizontales sin-verticales cebra>E | F",
    ], styled

    # Recarga idéntica
    reloaded = visual_sheet(list(enumerate(styled)))
    assert reloaded.content().split("\n\n") == styled, reloaded.content()

    # Tres Ctrl+Z devuelven el estado inicial paso a paso
    sheet.undo()
    assert "cebra" not in sheet.content()
    sheet.undo()
    assert "sin-horizontales" not in sheet.content()
    sheet.undo()
    assert sheet.content() == base, sheet.content()


def test_editor_table_styles_paint_in_qt_and_web_sheet():
    """style_table pinta compacta (menor relleno y letra), cebra (filas pares tintadas) y juego (fondo negro, texto
    blanco, bordes #00219b, cabecera #001248); SHEET_CSS tiene reglas para compacta y juego sin '<'."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCharFormat, QTextCursor, QTextFormat

    from lnc.editor import editor, websheet
    from lnc.editor.editor.formats import TABLE_PAD
    from lnc.editor.editor.table_doc import ZEBRA_TINT, table_of

    lines = ["Antes.", "<tabla cabecera>H1 | H2", "<tabla>R1 | 1", "<tabla>R2 | 2", "<tabla>R3 | 3"]
    sheet = visual_sheet(list(enumerate(lines)))
    doc = sheet.document()
    sheet.setTextCursor(QTextCursor(_cell_block(doc, "H1")))
    table = table_of(_cell_block(doc, "H1"))

    # Normal: relleno normal, filas de cuerpo sin fondo fijo
    assert table.format().cellPadding() == TABLE_PAD / 2
    assert table.cellAt(2, 0).format().background().style() == Qt.BrushStyle.NoBrush

    # Compacta: menor relleno y letra reducida en la celda y en el resaltado visual
    assert sheet.set_table_style("compacta")
    assert table.format().cellPadding() == TABLE_PAD / 4
    assert table.cellAt(1, 0).format().property(QTextFormat.Property.FontSizeAdjustment) == -1
    r1_fmts = [QTextCharFormat(r.format) for r in _cell_block(doc, "R1").layout().formats()]
    assert any(f.property(QTextFormat.Property.FontSizeAdjustment) == -1 for f in r1_fmts), r1_fmts

    # Cebra: fila 2 (2.ª fila de cuerpo) tintada con QColor(128, 128, 128, 18); filas 1 y 3 sin fondo
    assert sheet.set_table_style("cebra")
    assert table.format().cellPadding() == TABLE_PAD / 2
    assert table.cellAt(1, 0).format().background().style() == Qt.BrushStyle.NoBrush
    assert table.cellAt(2, 0).format().background().color() == ZEBRA_TINT
    assert table.cellAt(3, 0).format().background().style() == Qt.BrushStyle.NoBrush

    # Juego: cabecera #001248, cuerpo #000000, bordes #00219b, texto blanco sin ensuciar el volcado
    assert sheet.set_table_style("juego")
    head_cf = table.cellAt(0, 0).format().toTableCellFormat()
    body_cf = table.cellAt(1, 0).format().toTableCellFormat()
    assert head_cf.background().color().name() == "#001248"
    assert body_cf.background().color().name() == "#000000"
    assert body_cf.topBorderBrush().color().name() == "#00219b"
    assert body_cf.foreground().color().name() == "#ffffff"
    r1_fmts = [QTextCharFormat(r.format) for r in _cell_block(doc, "R1").layout().formats()]
    assert any(f.foreground().color().name() == "#ffffff" for f in r1_fmts), r1_fmts
    assert "<span" not in sheet.content() and "<tabla juego>R1 | 1" in sheet.content(), sheet.content()

    # Volver a normal limpia color, fondo y tamaño
    assert sheet.set_table_style("")
    assert table.cellAt(1, 0).format().background().style() == Qt.BrushStyle.NoBrush
    assert not table.cellAt(1, 0).format().hasProperty(QTextFormat.Property.ForegroundBrush)
    r1_fmts = [QTextCharFormat(r.format) for r in _cell_block(doc, "R1").layout().formats()]
    assert not any(f.foreground().color().name() == "#ffffff" for f in r1_fmts), r1_fmts

    # Hoja web: reglas CSS para compacta y juego, sin '<' en SHEET_CSS y XHTML válido
    assert "<" not in websheet.SHEET_CSS
    assert "p.tabla.compacta" in websheet.SHEET_CSS and "p.tabla.juego" in websheet.SHEET_CSS
    assert "#00219b" in websheet.SHEET_CSS and "#001248" in websheet.SHEET_CSS
    xhtml = websheet.page(["<tabla cabecera juego>H1 | H2", "<tabla compacta>R1 | 1"], {})
    ET.fromstring(xhtml)  # si hubiera '<' en SHEET_CSS o mal XHTML, fallaría al analizar


def test_editor_table_context_menu_ribbon_tab_and_dialog_style():
    """Clic derecho muestra «Editar tabla…», «Quitar tabla» y submenú «Tabla» (insertar fila, estilo…); la pestaña
    contextual «Tabla» de la cinta solo se ve con el cursor en una tabla y vuelve a «Inicio» al salir; el diálogo
    «Tabla…» trae el selector «Estilo» y lo aplica al volcado."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from PySide6.QtGui import QTextCursor

    root, window, ed = editor_on([
        convert.Block("heading", 1, "Capítulo 1"),
        convert.Block("p", 1, "Fuera."),
        convert.Block("p", 1, "Atributo | Valor", align="table-head"),
        convert.Block("p", 1, "Nivel | 1", align="table"),
    ], [0])
    try:
        tabs = ed.ribbon_tabs
        # Cursor fuera de la tabla: pestaña «Tabla» oculta
        ed.sheet.setTextCursor(QTextCursor(_cell_block(ed.sheet.document(), "Fuera.")))
        root.update()
        assert tabs.tabText(ed.table_tab) == "Tabla"
        assert not tabs.isTabVisible(ed.table_tab)

        # Cursor dentro de la tabla: pestaña «Tabla» visible y controles sincronizados
        cur = QTextCursor(_cell_block(ed.sheet.document(), "Nivel"))
        ed.sheet.setTextCursor(cur)
        root.update()
        assert tabs.isTabVisible(ed.table_tab)
        QApplication.processEvents()  # la fila de pestañas crece: se quedaba estrecha y desplazaba «Inicio»
        assert tabs.width() >= tabs.sizeHint().width(), (tabs.width(), tabs.sizeHint().width())
        assert ed.table_head_btn.isChecked()
        tabs.setCurrentIndex(ed.table_tab)
        assert tabs.currentIndex() == ed.table_tab

        # Al salir de la tabla estando en la pestaña «Tabla», vuelve a «Inicio» y se oculta
        ed.sheet.setTextCursor(QTextCursor(_cell_block(ed.sheet.document(), "Fuera.")))
        root.update()
        assert not tabs.isTabVisible(ed.table_tab)
        assert tabs.currentIndex() == 0

        # Volver a la tabla y comprobar el menú contextual «Tabla»
        cur = QTextCursor(_cell_block(ed.sheet.document(), "Nivel"))
        ed.sheet.setTextCursor(cur)
        root.update()
        menu = ed.mark_menu(ed.sheet.cursorRect(cur).center())
        top = {a.text(): a for a in menu.actions()}
        assert "Editar tabla…" in top and "Quitar tabla" in top and "Tabla" in top, list(top)
        sub = {a.text(): a for a in top["Tabla"].menu().actions() if a.text()}
        for expected in ("Insertar fila arriba", "Insertar fila abajo", "Eliminar fila",
                         "Insertar columna a la izquierda", "Insertar columna a la derecha", "Eliminar columna",
                         "Unir celdas", "Separar celdas", "Alinear en la celda",
                         "Primera fila de cabecera", "Bordes", "Estilo"):
            assert expected in sub, (expected, list(sub))
        assert sub["Primera fila de cabecera"].isCheckable() and sub["Primera fila de cabecera"].isChecked()
        borders_sub = [a.text() for a in sub["Bordes"].menu().actions()]
        assert borders_sub == list(convert.BORDER_PRESETS), borders_sub
        style_sub = {a.text(): a for a in sub["Estilo"].menu().actions()}
        assert list(style_sub) == ["Normal", *convert.TABLE_STYLES.values()], list(style_sub)
        assert style_sub["Normal"].isChecked()

        # Disparar «Insertar fila abajo» y «Estilo → Pantalla de juego» desde el menú contextual
        sub["Insertar fila abajo"].trigger()
        root.update()
        assert len(ed.sheet.content().split("\n\n")) == 5, ed.sheet.content()
        style_sub["Pantalla de juego"].trigger()
        root.update()
        lines = ed.sheet.content().split("\n\n")
        assert lines[2] == "<tabla cabecera juego>Atributo | Valor", lines
        assert lines[3] == "<tabla juego>Nivel | 1", lines
        assert lines[4] == "<tabla juego> | ", lines
        assert ed.table_style_actions["juego"].isChecked()

        # Diálogo «Tabla…»: muestra «Pantalla de juego» y cambiar a «Compacta» llega al prefijo del volcado
        def drive():
            dlg = ed.table_window
            style_box = dlg.parts["style"]
            assert style_box.currentText() == "Pantalla de juego", style_box.currentText()
            style_box.setCurrentText("Compacta")
            dlg.parts["ok"].click()

        QTimer.singleShot(0, drive)
        ed.table_dialog()
        lines = ed.sheet.content().split("\n\n")
        assert lines[2] == "<tabla cabecera compacta>Atributo | Valor", lines
        assert lines[3] == "<tabla compacta>Nivel | 1", lines
        assert ed.table_style_actions["compacta"].isChecked()
    finally:
        ed.win.done(0)
        window.close()


def test_table_dialog_cells_show_italic_and_bold_not_tags():
    """«Tabla…»: una casilla con «<b>Espada</b> <i>rara</i>» se pinta con su negrita y su cursiva, donde iría el
    texto sin etiquetas; antes se veían las etiquetas en crudo."""
    from lnc.qt import qtk
    from PySide6.QtWidgets import QTableWidget, QTableWidgetItem

    from lnc.editor.texteditor import tables

    qtk.app()

    def ink(text, rich):
        grid = QTableWidget(1, 1)
        grid.resize(400, 80)
        grid.setColumnWidth(0, 380)
        if rich:
            grid.setItemDelegate(tables.RichCell(grid))
        grid.setItem(0, 0, QTableWidgetItem(text))
        grid.show()
        qtk.pump()
        img = grid.viewport().grab().toImage()
        dark = [(x, y) for x in range(img.width()) for y in range(img.height()) if img.pixelColor(x, y).lightness() < 100]
        grid.close()
        return min(x for x, _ in dark), max(x for x, _ in dark), min(y for _, y in dark)

    rich, raw, plain = ink("<b>Espada</b> <i>rara</i>", True), ink("<b>Espada</b> <i>rara</i>", False), ink("Espada rara", False)
    assert rich[1] - rich[0] < (raw[1] - raw[0]) * 0.7, (rich, raw)
    assert rich[0] == plain[0] and abs(rich[2] - plain[2]) <= 1, (rich, plain)


def test_editor_keyboard_deletes_a_whole_table():
    """Supr y Retroceso quitan la tabla entera como un párrafo: elegida entera (todas sus celdas), Supr la quita;
    Retroceso al principio del párrafo de detrás (o Supr al final del de delante) primero la elige y la segunda
    pulsación la quita. Antes solo vaciaba las celdas y la tabla no se podía quitar sin la cinta. Un deshacer."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest

    from lnc.editor.editor.table_doc import table_of

    lines = ["Uno.", "<tabla cabecera>A | B", "<tabla>C | D", "Dos."]
    sheet = visual_sheet(list(enumerate(lines)))
    doc = sheet.document()

    def whole():
        table = table_of(_cell_block(doc, "A"))
        cursor = sheet.textCursor()
        cursor.setPosition(table.firstPosition())
        cursor.setPosition(table.lastPosition(), QTextCursor.MoveMode.KeepAnchor)
        sheet.setTextCursor(cursor)

    whole()
    QTest.keyClick(sheet, Qt.Key.Key_Delete)
    assert sheet.content() == "Uno.\n\nDos.", sheet.content()
    sheet.undo()
    assert sheet.content() == "\n\n".join(lines), sheet.content()

    cursor = QTextCursor(_cell_block(doc, "Dos."))
    sheet.setTextCursor(cursor)
    QTest.keyClick(sheet, Qt.Key.Key_Backspace)
    chosen = sheet.textCursor().selectedTableCells()
    assert sheet.content() == "\n\n".join(lines) and chosen == (0, 2, 0, 2), (sheet.content(), chosen)
    QTest.keyClick(sheet, Qt.Key.Key_Backspace)
    assert sheet.content() == "Uno.\n\nDos.", sheet.content()
    sheet.undo()

    cursor = QTextCursor(_cell_block(doc, "Uno."))
    cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    sheet.setTextCursor(cursor)
    QTest.keyClick(sheet, Qt.Key.Key_Delete)
    assert sheet.textCursor().selectedTableCells() == (0, 2, 0, 2)
    QTest.keyClick(sheet, Qt.Key.Key_Delete)
    assert sheet.content() == "Uno.\n\nDos.", sheet.content()
    sheet.undo()

    cursor = QTextCursor(_cell_block(doc, "A"))  # dos celdas de cuatro: solo se vacían, como antes
    cursor.setPosition(_cell_block(doc, "B").position() + 1, QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(cursor)
    QTest.keyClick(sheet, Qt.Key.Key_Delete)
    assert sheet.content() == "Uno.\n\n<tabla cabecera> | \n\n<tabla>C | D\n\nDos.", sheet.content()


def test_editor_row_below_a_tall_cell_goes_under_it():
    """«Fila abajo» e Intro en una celda unida a lo alto (2 filas): la fila nueva va debajo de la celda, no dentro
    de ella (la alargaba a 3 filas)."""
    from PySide6.QtGui import QTextCursor

    from lnc.editor.editor.table_doc import row_line, table_of

    lines = ["Antes.", "<tabla alto-2>A | B", "<tabla>C", "Después."]
    sheet = visual_sheet(list(enumerate(lines)))
    doc = sheet.document()
    table = table_of(_cell_block(doc, "A"))
    sheet.setTextCursor(QTextCursor(_cell_block(doc, "A")))
    assert sheet.insert_row(above=False)
    below = [row_line(table, r) for r in range(table.rows())]
    sheet.undo()
    sheet.setTextCursor(QTextCursor(_cell_block(doc, "A")))
    sheet.new_table_row()
    entered = [row_line(table, r) for r in range(table.rows())]
    assert below == ["<tabla alto-2>A | B", "<tabla>C", "<tabla> | "], below
    assert entered == below, entered


def test_table_dialog_cell_with_angle_text_is_painted():
    """«Tabla…»: una casilla con «<Habilidad>» o «HP < 50» se pinta con su texto; setHtml tomaba «<Habilidad>» por
    una etiqueta y la casilla salía vacía."""
    from lnc.qt import qtk
    from PySide6.QtWidgets import QTableWidget, QTableWidgetItem

    from lnc.editor.texteditor import tables

    qtk.app()
    grid = QTableWidget(1, 1)
    grid.resize(400, 80)
    grid.setColumnWidth(0, 380)
    grid.setItemDelegate(tables.RichCell(grid))
    grid.setItem(0, 0, QTableWidgetItem("<Habilidad>"))
    grid.show()
    qtk.pump()
    img = grid.viewport().grab().toImage()
    inked = sum(1 for x in range(img.width()) for y in range(img.height()) if img.pixelColor(x, y).lightness() < 100)
    grid.close()
    assert inked > 30, inked


def test_table_dialog_tall_cells_expand_and_inline_editor_hides_html():
    """«Editar tabla»: celdas con mucho texto crecen sin recortarse (incluso por encima de 260 px y con el padding del
    tema) y al editar una celda se abre un editor enriquecido que nunca enseña código HTML y conserva colores/formato."""
    from PySide6.QtCore import Qt, QTimer
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QStyleOptionViewItem

    from lnc.editor import editor
    from lnc.editor.texteditor import rich_inline, tables

    skills = (
        '<span style="color: #ffd700"><b>◆ Lectura Instantánea (Rango S)</b></span><br/>'
        '<span style="color: #c8d6e5">◆ Barrera de Tinta Astral (Nv. 8)</span><br/>'
        '<span style="color: #88ccff"><i>◆ Invocación de Códice Sellado</i></span>'
    )
    huge = "<br/>".join(f"Línea {i}: descripción extensa de habilidad para superar 260 píxeles sin cortes." for i in range(1, 18))
    B = convert.Block
    root, window, ed = editor_on([
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Atributo | Valor", align="table-head:juego"),
        B("p", 1, f"Habilidades activas | {skills}", align="table:juego"),
        B("p", 1, f"Historial largo | {huge}", align="table:juego"),
    ], [0], dark=True)
    try:
        tbl = editor.table_of(ed.sheet.document().findBlockByNumber(1))
        assert tbl is not None
        ed.sheet.setTextCursor(tbl.cellAt(0, 0).firstCursorPosition())
        seen = {}

        def drive():
            dlg = ed.table_window
            try:
                grid = dlg.parts["table"]
                dlg.parts["fit_rows"]()
                opt = QStyleOptionViewItem()
                opt.widget = grid
                opt.font = grid.font()
                delegate = grid.itemDelegate()
                # 1. Altura real: la fila de 3 líneas tiene espacio de sobra tras el padding del tema, y la larga supera 260 px
                h_inset, v_inset = delegate._text_insets(opt)
                idx_skills = grid.model().index(1, 1)
                col_w = grid.columnWidth(1)
                doc_skills = delegate._build_doc(skills, grid.font(), grid.item(1, 1).textAlignment(), col_w - h_inset)
                seen["skills_row_h"] = grid.rowHeight(1)
                seen["skills_needed"] = doc_skills.size().height() + v_inset
                assert grid.rowHeight(1) >= seen["skills_needed"], seen
                seen["huge_row_h"] = grid.rowHeight(2)
                assert grid.rowHeight(2) > 260, seen

                # 2. Al editar la celda de habilidades, aparece texto enriquecido (sin <span/<b>/<i>/<br/>)
                grid.setCurrentCell(1, 1)
                grid.editItem(grid.item(1, 1))
                cell_ed = delegate.active_editor()
                assert isinstance(cell_ed, rich_inline.RichInlineEdit), type(cell_ed)
                plain = cell_ed.toPlainText()
                seen["plain"] = plain
                for tag in ("<span", "<b>", "</b>", "<i>", "</i>", "<br"):
                    assert tag not in plain, plain
                assert "Lectura Instantánea (Rango S)" in plain and "Invocación de Códice Sellado" in plain, plain

                # 3. Editar dentro de la celda: Mayús+Intro añade salto y botón N da negrita sin mostrar <b>
                cur = cell_ed.textCursor()
                cur.movePosition(QTextCursor.MoveOperation.End)
                cell_ed.setTextCursor(cur)
                QTest.keyClick(cell_ed, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
                cur = cell_ed.textCursor()
                cur.insertText("Nueva línea")
                dlg.parts["bold"]()  # sobre el editor activo: no lo cierra ni mete «<b>» literal
                assert delegate.active_editor() is cell_ed
                assert "<b>" not in cell_ed.toPlainText()
                assert grid.rowHeight(1) >= seen["skills_row_h"]

                # Intro confirma el cambio y cierra el editor conservando colores y añadiendo <br/>
                QTest.keyClick(cell_ed, Qt.Key.Key_Return)
                seen["saved_cell"] = grid.item(1, 1).text()
                assert "color: #ffd700" in seen["saved_cell"] and "color: #88ccff" in seen["saved_cell"], seen["saved_cell"]
                assert "<br/>" in seen["saved_cell"] and "Nueva línea" in seen["saved_cell"], seen["saved_cell"]
                dlg.parts["ok"].click()
            except Exception as exc:
                seen["err"] = exc
                dlg.reject()

        QTimer.singleShot(80, drive)
        tables.show(ed, ed.sheet.table_at())
        assert "err" not in seen, seen.get("err")
        dumped = ed.sheet.content()
        assert "Nueva línea" in dumped and "color: #ffd700" in dumped, dumped
    finally:
        ed.win.done(0)
        window.close()
