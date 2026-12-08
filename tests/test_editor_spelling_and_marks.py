import html
import os
import re
import sys
from pathlib import Path
import pymupdf
from lnc.motor import convert

from tests import REPO_ROOT
from tests.helpers import add_page, code_block, editor_on, make_novel, time_ns, visible_window

TMP = None


def test_window_spell_words_of_the_book_once():
    """Cada apertura del editor sacaba las palabras de todo el libro para la ortografía (0,16 s en Strange Grief 1).
    Se sacan una vez por libro y se rehacen si cambia el texto o el diccionario propio."""
    root, window = visible_window()
    try:
        window.pdf = make_novel()
        window.show_book(convert.analyze(window.pdf))
        calls, real = [], convert.spell_words
        convert.spell_words = lambda text: calls.append(1) or real(text)
        try:
            first = window.spell_candidates()
            again = window.spell_candidates()
            once = len(calls)
            block = next(b for b in window.book.blocks if b.kind == "p")
            block.html += " palabrejo"
            edited = window.spell_candidates()
            window.words = ["palabrejo"]
            own = window.spell_candidates()
        finally:
            convert.spell_words = real
    finally:
        window.close()
    assert once == 1 and again is first, once
    assert "palabrejo" in edited and "palabrejo" not in own and len(calls) == 3, (len(calls), edited - first)


def test_window_editor_shows_deleted_paragraph():
    """«Mostrar cambios» marca un párrafo quitado entero: tachado en su propia línea encima del que lo seguía (no
    dentro de él, como si fuera suyo), también tras aceptar y reabrir el editor. Antes no quedaba rastro."""
    from lnc.ventana import app
    from lnc.editor import editor as ed
    from PySide6.QtGui import QFontMetrics, QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Maestro uno."),
                                      B("p", 1, "No, no es dos."), B("p", 1, "Un tres.")], [0])
    editor.show_changes_action.setChecked(True)
    root.update()

    def gone(n):
        root.update()
        editor.sheet.look.rehighlight()
        data = editor.sheet.document().findBlockByNumber(n).userData()
        return ["¶ " + a[3] for a in data.above] + [g[3] for g in data.gone] if isinstance(data, ed.Changes) else []
    cursor = QTextCursor(editor.sheet.document().findBlockByNumber(2))
    cursor.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
    cursor.removeSelectedText()
    root.update()
    marked = gone(2)
    editor.sheet.viewport().grab()  # pinta: ahí se mide el tachado
    block = editor.sheet.document().findBlockByNumber(2)
    line = block.layout().lineAt(0)
    box = editor.sheet.removed_boxes[0][0].translated(0, editor.sheet.verticalScrollBar().value())
    text_top = block.layout().position().y() + line.y() + line.ascent() - QFontMetrics(editor.sheet.font()).ascent()
    own_line = box.bottom() <= text_top + 1
    editor.save()
    root.update()
    editor = app.TextEditor(window, "0", *window.section_bounds(0))
    root.update()
    reopened = gone(2)
    editor.sheet.undo()
    back = gone(3)
    editor.win.done(0)
    window.close()
    assert marked == ["¶ No, no es dos."], marked
    assert own_line, (box, text_top)
    assert reopened == ["¶ No, no es dos."], reopened
    assert back == [], back  # vuelto con Ctrl+Z: ya no está quitado


def test_window_editor_shows_deleted_pictures_and_joined_paragraphs():
    """«Mostrar cambios» marca también una ilustración o un separador quitados («¶ [Ilustración]»). Dos párrafos
    unidos (Retroceso al principio del segundo) no salen como el segundo quitado y su texto puesto: solo la unión
    («¶»), sin nada en verde."""
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCursor
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
    pix.clear_with(90)
    png = pix.tobytes("png")
    B = convert.Block

    def marks(blocks, action):
        root, window, editor = editor_on(blocks, [0])
        editor.show_changes_action.setChecked(True)
        root.update()
        doc = editor.sheet.document()
        action(doc)
        root.update()
        root.update()
        editor.sheet.look.rehighlight()
        out, block = [], doc.firstBlock()
        while block.isValid():
            data = block.userData()
            green = any(r.format.background().style() != Qt.BrushStyle.NoBrush for r in block.layout().formats())
            out.append((block.text(), ["¶ " + a[3] for a in data.above] + [g[3] for g in data.gone]
                        if isinstance(data, ed.Changes) else [], green))
            block = block.next()
        editor.win.done(0)
        window.close()
        return out

    def remove(n):
        def run(doc):
            cursor = QTextCursor(doc.findBlockByNumber(n))
            cursor.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
        return run
    from PySide6.QtCore import Qt
    book = [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("image", 1, image=png), B("p", 1, "Dos."),
            B("break", 1, "", image=png), B("p", 1, "Tres."), B("break", 1, "", image=png), B("p", 1, "Cuatro.")]
    picture = marks(book, remove(2))  # el otro separador sigue: con los dos «[Separador]», no se veía
    separator = marks(book, remove(4))
    text = [B("heading", 1, "Capítulo 1"), B("p", 1, "Maestro uno."), B("p", 1, "No, no es dos."), B("p", 1, "Tres.")]
    joined = marks(text, lambda doc: QTextCursor(doc.findBlockByNumber(2)).deletePreviousChar())
    assert picture[2][:2] == ("Dos.", ["¶ [Ilustración]"]), picture
    assert separator[4][:2] == ("Tres.", ["¶ [Separador]"]), separator
    assert joined[1] == ("Maestro uno.No, no es dos.", ["¶"], False), joined
    assert joined[2] == ("Tres.", [], False), joined


def test_window_editor_paints_deleted_pictures_as_images():
    """«Mostrar cambios» pinta la ilustración o el separador quitados con su imagen (marcada en rojo) encima del
    párrafo que los seguía, no el texto «[Ilustración]»: el hueco tiene su alto."""
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCursor
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 120, 90), False)
    pix.clear_with(90)
    B = convert.Block
    out = {}
    for n, kind in ((2, "imagen"), (4, "separador")):
        root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."),
                                          B("image", 1, image=pix.tobytes("png")), B("p", 1, "Dos."),
                                          B("break", 1, "", image=pix.tobytes("png")), B("p", 1, "Tres.")], [0])
        editor.show_changes_action.setChecked(True)
        root.update()
        doc = editor.sheet.document()
        cursor = QTextCursor(doc.findBlockByNumber(n))
        cursor.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
        cursor.removeSelectedText()
        root.update()
        root.update()
        editor.sheet.look.rehighlight()
        editor.sheet.viewport().grab()  # pinta: ahí se miden los recuadros
        block = doc.findBlockByNumber(n)
        pieces = block.userData().pieces[0] if isinstance(block.userData(), ed.Changes) else []
        boxes = [box for box, _ in editor.sheet.removed_boxes]
        out[kind] = (block.text(), [type(p).__name__ for p in pieces], [round(b.height()) for b in boxes])
        editor.win.done(0)
        window.close()
    assert out["imagen"][:2] == ("Dos.", ["tuple"]), out
    assert out["imagen"][2][0] >= 50, out  # la imagen, no una línea de texto
    assert out["separador"][:2] == ("Tres.", ["tuple"]), out


def test_window_editor_deleted_pictures_fit_their_place():
    """La ilustración quitada se ve entera en su sitio: tras un párrafo largo quitado con ella (el texto se acorta,
    no la deja fuera); al final del capítulo, dentro de la hoja; junto a un separador, en su alto; y en «Código
    HTML», la del final encima de la línea que sigue, no sobre el pie."""
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCursor
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 120, 90), False)
    pix.clear_with(90)
    png = pix.tobytes("png")
    B = convert.Block
    long = " ".join(f"palabra{n}" for n in range(80))

    def run(blocks, first, last, code=False):
        root, window, editor = editor_on(blocks, [0])
        editor.win.resize(1000, 800)
        editor.show_changes_action.setChecked(True)
        root.update()
        doc = editor.sheet.document()
        c = QTextCursor(doc.findBlockByNumber(first))
        c.setPosition(doc.findBlockByNumber(last).position() + doc.findBlockByNumber(last).length() - 1,
                      QTextCursor.MoveMode.KeepAnchor)
        if last + 1 < doc.blockCount():
            c.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
        else:
            c.setPosition(doc.findBlockByNumber(first - 1).position() + doc.findBlockByNumber(first - 1).length() - 1)
            c.setPosition(doc.findBlockByNumber(last).position() + doc.findBlockByNumber(last).length() - 1,
                          QTextCursor.MoveMode.KeepAnchor)
        c.removeSelectedText()
        for _ in range(2):
            root.update()
        editor.sheet.look.rehighlight()
        editor.sheet.verticalScrollBar().setValue(editor.sheet.verticalScrollBar().maximum())
        editor.sheet.viewport().grab()
        dy = editor.sheet.verticalScrollBar().value()
        out = {"boxes": [(b.translated(0, dy), old) for b, old in editor.sheet.removed_boxes],
               "height": editor.sheet.document().documentLayout().documentSize().height()}
        if code:
            editor.toggle_code()
            root.update()
            cdoc = editor.code.document()

            def marked():
                return [(cdoc.findBlockByNumber(i).text().strip(), [type(p).__name__ for p in d.pieces[0]], d.below)
                        for i in range(cdoc.blockCount())
                        if isinstance(d := cdoc.findBlockByNumber(i).userData(), ed.Changes) and (d.above or d.below)]
            out["code"] = marked()
            # una línea vacía entre el último párrafo y el pie (Intro al final): lo quitado sigue a la vista
            last_p = next(cdoc.findBlockByNumber(i) for i in reversed(range(cdoc.blockCount()))
                          if cdoc.findBlockByNumber(i).text().strip().startswith("<p>"))
            c = QTextCursor(last_p)
            c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            c.insertBlock()
            editor.code.look.rehighlight()
            out["blank"] = marked()
        editor.win.done(0)
        window.close()
        return out
    head = [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno.")]
    together = run(head + [B("p", 1, long), B("image", 1, image=png), B("p", 1, "Dos.")], 2, 3)
    end = run(head + [B("p", 1, "Dos."), B("image", 1, image=png)], 3, 3, code=True)
    beside = run(head + [B("image", 1, image=png), B("break", 1, "* * *"), B("p", 1, "Dos.")], 2, 2)
    img = ed.QImage(40, 30, ed.QImage.Format.Format_ARGB32)
    size = ed.thumb_size(img)
    cached = ed.deleted_look(img, size, "#66f85149") is ed.deleted_look(img, size, "#66f85149")
    pictures = [box for box, old in together["boxes"] if old == "[Ilustración]"]
    assert pictures and pictures[0].height() >= 50, together  # el párrafo largo no la dejó fuera
    assert any(old != "[Ilustración]" and "…" in old or old == long for _, old in together["boxes"]), together
    last = [box for box, old in end["boxes"] if old == "[Ilustración]"]
    assert last and last[0].bottom() <= end["height"], end  # dentro de la hoja, no cortada
    assert end["code"] and end["code"][-1][1] == ["tuple"] and end["code"][-1][0].startswith("</"), end["code"]
    assert all(below == "" for _, _, below in end["code"]), end["code"]  # ninguna sobre las líneas del pie
    assert end["blank"] == end["code"], end["blank"]
    sep = [box for box, old in beside["boxes"] if old == "[Ilustración]"]
    assert sep and sep[0].height() <= 30, beside  # al lado del separador (28 px): en su alto, no encima de otros
    assert cached


def test_window_editor_marks_added_pictures_and_deleted_ones_in_code():
    """«Mostrar cambios»: la ilustración puesta sale recuadrada de verde en la hoja; la quitada, en «Código HTML»,
    con su imagen (no su <img> tachado); y si la hoja no la llegó a cargar (un borrador sin ella), con la imagen
    del libro."""
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCursor
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 120, 90), False)
    pix.clear_with(90)
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."),
                                      B("image", 1, image=pix.tobytes("png")), B("p", 1, "Dos."), B("p", 1, "Tres.")],
                                     [0])
    editor.show_changes_action.setChecked(True)
    root.update()
    sheet = editor.sheet
    doc = sheet.document()
    c = QTextCursor(doc.findBlockByNumber(2))
    c.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
    c.removeSelectedText()
    sheet.setTextCursor(QTextCursor(doc.lastBlock()))
    sheet.insert_picture(pix.tobytes("jpg"))
    for _ in range(3):
        root.update()
    sheet.look.rehighlight()
    editor.refresh_marks()  # las barritas de los cambiados: con su temporizador llegan después
    added = next(b for b in sheet.bars if ed.objects_of(b))
    box = ed.object_boxes(added)[0].translated(0, -sheet.verticalScrollBar().value())
    shot = sheet.viewport().grab().toImage()
    edge = shot.pixelColor(round(box.center().x()), round(box.top()) - 2)
    green = sheet.bar_color
    editor.toggle_code()
    root.update()
    code = editor.code.document()
    pieces = [code.findBlockByNumber(i).userData().pieces[0] for i in range(code.blockCount())
              if isinstance(code.findBlockByNumber(i).userData(), ed.Changes)
              and code.findBlockByNumber(i).userData().pieces[0]]
    # sin el recurso (no se cargó): la de sheet.pictures, que queda como recurso
    fallback = ed.object_image(doc, "Sin cargar") is None and ed.object_image(doc, 2) is not None
    sheet.pictures[77] = sheet.pictures[2]
    loaded = ed.object_image(doc, 77)
    editor.win.done(0)
    window.close()
    assert abs(edge.green() - green.green()) < 40 and edge.red() < 120, (edge.name(), green.name())
    assert pieces and type(pieces[0][0]).__name__ == "tuple" and "<img" in pieces[0][0][1], pieces
    assert fallback and loaded is not None and loaded.width() > 0, (fallback, loaded)


def test_window_editor_drawn_separator_moved_to_another_chapter():
    """Un separador dibujado cortado en un capítulo y pegado en otro sigue siendo un separador con su imagen al
    aceptar: se quedaba como un párrafo con el texto «[Separador N]»."""
    from lnc.editor import editor as ed
    from PySide6.QtGui import QTextCursor
    from PySide6.QtWidgets import QApplication
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
    pix.clear_with(90)
    png = pix.tobytes("png")
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("break", 1, "", image=png),
                                      B("p", 1, "Dos."), B("heading", 1, "Capítulo 2"), B("p", 1, "Tres.")], [0, 4])
    sheet, doc = editor.sheet, editor.sheet.document()
    c = QTextCursor(doc.findBlockByNumber(2))
    c.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(c)
    sheet.cut()
    editor.open_section(4, 6)
    root.update()
    doc = editor.sheet.document()
    c = QTextCursor(doc.lastBlock())
    c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    c.insertBlock()
    editor.sheet.setTextCursor(c)
    editor.sheet.paste()
    root.update()
    shown = [o for i in range(doc.blockCount()) for o in ed.objects_of(doc.findBlockByNumber(i))]
    editor.save()
    root.update()
    kinds = [(b.kind, b.image == png) for b in window.book.blocks]
    window.close()
    QApplication.clipboard().clear()  # con la imagen dentro, el Qt de pruebas (offscreen) se cae al salir
    assert shown and shown[0].startswith("Separador "), shown
    assert kinds == [("heading", False), ("p", False), ("p", False), ("heading", False), ("p", False),
                     ("break", True)], kinds


def test_window_editor_contents_lines_removed_are_explained():
    """En «Contenido» (la lista de capítulos del editor) quitar una línea sale como cambio, pero no quita el capítulo:
    al aceptar se dice. Antes se descartaba sin decir nada."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("heading", 1, "Capítulo 2"),
                                      B("p", 1, "Dos.")], [0, 2])
    told, original = [], app.messagebox.showinfo
    app.messagebox.showinfo = lambda title, message, **_: told.append(message)
    try:
        editor.open_section(-1, -1)
        root.update()
        doc = editor.sheet.document()
        c = QTextCursor(doc.findBlockByNumber(1))
        c.movePosition(QTextCursor.MoveOperation.StartOfBlock)
        c.movePosition(QTextCursor.MoveOperation.PreviousBlock, QTextCursor.MoveMode.KeepAnchor)
        c.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        c.removeSelectedText()
        root.update()
        editor.save()
        root.update()
        heads = [b.kind for b in window.book.blocks]
    finally:
        app.messagebox.showinfo = original
        window.close()
    assert heads == ["heading", "p", "heading", "p"], heads
    assert told and "solo se renombran" in told[0], told


def test_editor_changes_of_a_new_paragraph_and_of_japanese():
    """«Mostrar cambios»: un párrafo nuevo tras otro (Intro al final y escribir) sale entero como puesto y el de
    arriba sin marcas, aunque Intro le copie su origen; partir una frase no marca nada; en japonés (sin espacios) se
    compara letra a letra, no el párrafo entero; en el código, una línea nueva tras otra, igual."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCharFormat, QTextCursor
    from lnc.editor import editor as ed
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "序章"), B("p", 1, "「悪いね」"), B("p", 1, "Uno dos tres."),
                                      B("p", 1, "青年は軽くそう言った。")], [0])
    sheet = editor.sheet
    doc = sheet.document()
    c = QTextCursor(doc.findBlockByNumber(1))
    c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    c.insertBlock()
    c.insertText("kmkvmkf")
    c = QTextCursor(doc.findBlockByNumber(3))
    c.setPosition(doc.findBlockByNumber(3).position() + len("Uno dos "))
    c.insertBlock()
    c = QTextCursor(doc.findBlockByNumber(5))
    c.setPosition(doc.findBlockByNumber(5).position() + 3)
    c.setPosition(doc.findBlockByNumber(5).position() + 5, QTextCursor.MoveMode.KeepAnchor)
    c.insertText("優しく")
    editor.show_changes_action.setChecked(True)
    root.update()

    def marks(n):
        block = doc.findBlockByNumber(n)
        under = sorted({c for r in block.layout().formats() if r.format.background().style()
                        != Qt.BrushStyle.NoBrush for c in range(r.start, r.start + r.length)})
        gone = [g[3] for g in block.userData().gone] if isinstance(block.userData(), ed.Changes) else []
        return under, gone
    above, new = marks(1), marks(2)
    split = marks(3), marks(4)
    japanese = marks(5)
    editor.toggle_code()  # en el código: Intro al final de la línea 2 y una línea nueva
    code = editor.code
    line = code_block(editor, 2)
    c = QTextCursor(line)
    c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    code.setTextCursor(c)
    c.insertBlock()
    c.insertText("<p>Nueva</p>")
    root.update()
    code_above = code_block(editor, 2)
    code_gone = code_above.userData().gone if isinstance(code_above.userData(), ed.Changes) else []
    editor.win.done(0)
    window.close()
    assert ed.diff_ops("「悪いね」", "「悪いよ」") == ([(3, 1)], [(3, "ね")])
    assert above == ([], []) and new == (list(range(7)), []), (above, new)
    assert split == (([], []), ([], [])), split
    assert japanese == ([3, 4], ["軽"]), japanese  # «く» sigue
    assert not code_gone, code_gone


def test_editor_long_removal_is_shortened_inside_the_page():
    """Lo quitado largo se acorta con «…» (el hueco no pasa de media hoja) y se pinta dentro de la hoja, también al
    final de una línea; al pasar el ratón sale entero."""
    from PySide6.QtGui import QTextCursor
    from lnc.editor import editor as ed
    B = convert.Block
    words = " ".join(f"palabra{n}" for n in range(60))
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, f"Inicio {words} final.")], [0])
    sheet = editor.sheet
    editor.win.resize(1200, 800)
    root.update()
    block = sheet.document().findBlockByNumber(1)
    c = QTextCursor(block)
    c.setPosition(block.position() + len("Inicio "))
    c.setPosition(block.position() + len("Inicio ") + len(words) + 1, QTextCursor.MoveMode.KeepAnchor)
    c.removeSelectedText()
    editor.show_changes_action.setChecked(True)
    root.update()
    sheet.viewport().grab()  # pinta: ahí se miden los huecos
    gone = block.userData().gone
    boxes = list(getattr(sheet, "removed_boxes", []))
    width = sheet.viewport().width()
    editor.win.done(0)
    window.close()
    assert len(gone) == 1 and "…" in gone[0][2] and gone[0][3] == words, gone
    assert len(boxes) == 1 and 0 <= boxes[0][0].left() and boxes[0][0].right() <= width, (boxes, width)
    assert boxes[0][1] == words


def test_editor_shows_changes():
    """«Mostrar cambios», como Word con todas las marcas: en el párrafo cambiado se subraya lo puesto («perro») y lo
    quitado («gato») sale tachado en su sitio, en un hueco abierto tras la letra anterior; igual en «Código HTML».
    Sin barra aparte. Apagarlo quita todo."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCharFormat, QTextCursor
    from lnc.editor import editor as ed

    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "El gato <i>negro</i> duerme."),
                                      B("p", 1, "Sin tocar.")], [0])
    sheet = editor.sheet
    block = sheet.document().findBlockByNumber(1)
    c = QTextCursor(block)
    c.setPosition(block.position() + 3)
    c.setPosition(block.position() + 7, QTextCursor.MoveMode.KeepAnchor)
    c.insertText("perro")
    sheet.setTextCursor(c)
    editor.show_changes_action.setChecked(True)

    def underlined(block, at):
        layout = block.layout()
        return any(r.start <= at < r.start + r.length
                   and r.format.background().style() != Qt.BrushStyle.NoBrush
                   for r in layout.formats())

    def gap(block, at):  # espaciado abierto tras la letra at
        return any(r.start <= at < r.start + r.length and r.format.fontLetterSpacing() > 0
                   for r in block.layout().formats())

    root.update()
    marked = underlined(block, 4) and not underlined(block, 0) and not underlined(block, 12)
    removed = [g[3] for g in block.userData().gone] if isinstance(block.userData(), ed.Changes) else []
    hole = gap(block, 2) and not gap(block, 8)
    clean = not isinstance(sheet.document().findBlockByNumber(2).userData(), ed.Changes) or \
        not sheet.document().findBlockByNumber(2).userData().gone
    bar = hasattr(editor, "diff_frame")
    editor.toggle_code()  # «Código HTML»: lo mismo frente a la línea de antes
    code = code_block(editor, 1)
    code_removed = [g[3] for g in code.userData().gone] if isinstance(code.userData(), ed.Changes) else []
    code_marked = underlined(code, code.text().index("perro"))
    editor.toggle_code()
    editor.show_changes_action.setChecked(False)
    gone = not underlined(block, 4) and not gap(block, 2)
    editor.win.done(0)
    window.close()
    assert ed.added_spans("El gato duerme.", "El perro duerme.") == [(3, 5)]
    assert ed.removed_spans("El gato duerme.", "El perro duerme.") == [(3, "gato")]
    assert ed.removed_spans("Uno dos tres.", "Uno tres.") == [(4, "dos")]
    assert marked and removed == ["gato"] and hole, (marked, removed, hole)
    assert clean and not bar, (clean, bar)
    assert code_removed == ["gato"] and code_marked, (code_removed, code_marked)
    assert gone


def test_editor_sheet_changes_in_a_loaded_empty_paragraph():
    """Un párrafo que se cargó vacío: con «Mostrar cambios», lo escrito en él se subraya como puesto (antes el
    coloreado fallaba: PySide devuelve [] por la línea original vacía), cuenta como cambio y vuelve a vacío."""
    from lnc.qt import qtk
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCharFormat, QTextCursor

    from lnc.editor import editor

    qtk.app()
    sheet = editor.Sheet()
    sheet.set_content([(1, "Uno."), (2, ""), (3, "Tres.")], {})
    sheet.look.show_changes("#2e9d4a")
    block = sheet.document().findBlockByNumber(1)
    QTextCursor(block).insertText("Nuevo")
    qtk.pump()
    block = sheet.document().findBlockByNumber(1)
    marked = any(r.format.background().style() != Qt.BrushStyle.NoBrush for r in block.layout().formats())
    changed = [b.text() for b in sheet.changed_blocks()]
    original = editor.original_of(block)
    sheet.restore(block)
    assert marked and changed == ["Nuevo"] and original == "", (marked, changed, original)
    assert sheet.content() == "Uno.\n\nTres.", sheet.content()


def test_editor_sheet_changes_inside_table_cells():
    """«Mostrar cambios» en una tabla: lo escrito en una celda se marca en esa celda, frente a su texto al cargar;
    las demás celdas quedan sin marcar. Antes nada de una tabla se marcaba (la línea es de la fila entera)."""
    from lnc.qt import qtk
    from PySide6.QtCore import Qt

    from lnc.editor import editor

    qtk.app()
    sheet = editor.Sheet()
    sheet.set_content([(1, "Antes."), (2, "<tabla>Nivel | 5"), (3, "<tabla>Fuerza | 8")], {})
    sheet.look.show_changes("#2e9d4a")
    table = editor.table_of(sheet.document().findBlockByNumber(1))
    cell = table.cellAt(1, 1)
    cursor = cell.lastCursorPosition()
    cursor.insertText(" alta")  # «8» -> «8 alta»
    qtk.pump()
    sheet.look.show_changes("#2e9d4a", blocks=sheet.changed_blocks())
    qtk.pump()

    def marked(c):
        block = c.firstCursorPosition().block()
        return sorted((r.start, r.start + r.length) for r in block.layout().formats()
                      if r.format.background().style() != Qt.BrushStyle.NoBrush)
    assert marked(table.cellAt(1, 1)) == [(1, 6)], marked(table.cellAt(1, 1))
    assert not marked(table.cellAt(1, 0)) and not marked(table.cellAt(0, 1))
    assert sheet.content().splitlines()[-1] == "<tabla>Fuerza | 8 alta", sheet.content()


def test_synonyms():
    """Sinónimos del tesauro: de la palabra, de su singular y de su masculino, devueltos a su forma («casas» →
    «hogares», «bonita» → «linda»); nada de una inventada. Se respetan
    las mayúsculas, y el menú del clic derecho los ofrece y reemplaza la palabra."""
    from PySide6.QtGui import QTextCursor
    from lnc.editor import editor as ed

    house, houses, pretty = ed.synonyms("casa"), ed.synonyms("casas"), ed.synonyms("bonita")
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Una Casa grande.")], [0])
    block = editor.sheet.document().findBlockByNumber(1)
    c = QTextCursor(block)
    c.setPosition(block.position() + 5)
    pos = editor.sheet.cursorRect(c).center()
    menu = editor.mark_menu(pos)
    sub = next(a.menu() for a in menu.actions() if a.text() == "Sinónimos")
    first = sub.actions()[0]
    first.trigger()
    text = editor.sheet.content().split("\n\n")[1]
    editor.win.done(0)
    window.close()
    assert "hogar" in house and "casa" not in house and len(house) <= 12, house
    assert "hogares" in houses and "edificaciones" in houses and "linda" in pretty, (houses, pretty)
    assert ed.synonyms("xyzwq") == []
    # Verbos conjugados: el tesauro solo trae infinitivos; salen los del infinitivo y el menú lo dice
    lemmas = {w: ed.verb_lemma(w) for w in ("corría", "susurraron", "mirando", "mirándola", "pidió", "busqué",
                                             "mirará", "durmieron", "leyendo", "empecé", "casas", "fue",
                                             "vivamos")}
    assert lemmas == {"corría": "correr", "susurraron": "susurrar", "mirando": "mirar", "mirándola": "mirar",
                      "pidió": "pedir", "busqué": "buscar", "mirará": "mirar", "durmieron": "dormir",
                      "leyendo": "leer", "empecé": "empezar", "casas": "casar", "fue": "",
                      "vivamos": ""}, lemmas  # Codex: «vivar» o «vivir», no se sabe cuál: ninguno
    # Irregulares frecuentes al narrar
    lemmas = {w: ed.verb_lemma(w) for w in ("dijo", "dijeron", "hizo", "tuvo", "puso", "supo", "vinieron",
                                             "pudo", "quiso", "vio", "dio", "cayó", "leyó", "oyó", "tendrá",
                                             "diría", "pondrán", "trajo")}
    assert lemmas == {"dijo": "decir", "dijeron": "decir", "hizo": "hacer", "tuvo": "tener", "puso": "poner",
                      "supo": "saber", "vinieron": "venir", "pudo": "poder", "quiso": "querer", "vio": "ver",
                      "dio": "dar", "cayó": "caer", "leyó": "leer", "oyó": "oír", "tendrá": "tener",
                      "diría": "decir", "pondrán": "poner",
                      "trajo": ""}, lemmas  # «traer» no está en el tesauro: nada que ofrecer
    assert ed.synonyms_title("fue") == "Sinónimos de «ser» o «ir»", ed.synonyms_title("fue")
    going = ed.synonyms("fue")
    assert "anatomía" not in going and "ente" not in going, going  # de «ser», solo acepciones de verbo
    assert set(going) & set(ed.synonyms("ser", 40)) and set(going) & set(ed.synonyms("ir", 40)), going
    assert ed.synonyms("dijo") and ed.synonyms_title("dijo") == "Sinónimos de «decir»"
    assert ed.synonyms("corría") and ed.synonyms_title("corría") == "Sinónimos de «correr»"
    assert ed.synonyms_title("casas") == "Sinónimos" and "hogares" in ed.synonyms("casas")  # el sustantivo primero
    assert ed.match_case("CASA", "hogar") == "HOGAR" and ed.match_case("Casa", "hogar") == "Hogar"
    assert first.text()[0].isupper() and text == f"Una {first.text()} grande.", (first.text(), text)


def test_text_editor_marks_issues_and_changes():
    """Los avisos del informe se marcan en su párrafo; F8 abre su barra y «Arreglar» une el párrafo partido en
    la hoja; lo cambiado se marca, «Volver al original» lo devuelve y Ctrl+Z deshace el arreglo."""
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Empieza la frase"),
                                      B("p", 1, "y sigue aquí."), B("p", 1, "Otro párrafo normal.")], [0])
    sheet = editor.sheet
    marks_issue = len(sheet.extraSelections())
    issues_label = editor.issues_menu.actions()[0].text()
    editor.next_issue()
    bar = editor.issue_frame.isVisible() and "Párrafo partido" in editor.issue_title.text()
    editor.fix_issue()
    fixed = sheet.content().split("\n\n")
    editor.refresh_marks()
    changes_label = editor.changes_menu.actions()[0].text()
    sheet.undo()
    undone = sheet.content().split("\n\n")
    cursor = sheet.document().find("normal")
    cursor.insertText("NORMAL")
    sheet.setTextCursor(cursor)
    editor.restore_current()
    restored = sheet.content().split("\n\n")[-1]
    editor.win.done(0)
    window.close()
    assert marks_issue == 2 and issues_label == "2 avisos en este capítulo", (marks_issue, issues_label)  # y «muy corto»
    assert bar, editor.issue_title.text()
    assert fixed[1] == "Empieza la frase y sigue aquí." and changes_label == "1 párrafo cambiado", (fixed, changes_label)
    assert undone[1:3] == ["Empieza la frase", "y sigue aquí."], undone
    assert restored == "Otro párrafo normal.", restored


def test_text_editor_underlines_issues_like_word():
    """Como Word: ondulado solo bajo el trozo del problema, del color de su gravedad (azul el Menor), sin fondo
    que parezca una selección; el clic derecho sobre él abre su menú con «Arreglar» e «Ignorar este aviso» (el
    izquierdo solo pone el cursor: un menú ahí no dejaba elegir texto); un párrafo cambiado lleva una barrita en
    el margen."""
    from lnc.ventana import app
    from lnc.qt import theme
    from PySide6.QtCore import QEvent, QPoint, Qt
    from PySide6.QtGui import QMouseEvent, QTextCharFormat
    from PySide6.QtWidgets import QApplication
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"),
                                      B("p", 1, "Se dio cuenta que era muy tarde para todo aquello."),
                                      B("p", 1, "Otro párrafo sin nada raro que avisar aquí.")], [0])
    editor.win.show()
    sheet = editor.sheet
    marks = [(s.cursor.selectedText(), s.format.underlineStyle(), s.format.underlineColor().name(),
              s.format.background().style()) for s in sheet.extraSelections()]
    cursor = sheet.document().find("cuenta")
    pos = sheet.cursorRect(cursor).center()
    for kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonRelease):
        QApplication.sendEvent(sheet.viewport(), QMouseEvent(kind, pos, sheet.viewport().mapToGlobal(pos),
                                                             Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton,
                                                             Qt.KeyboardModifier.NoModifier))
    for _ in range(5):
        root.update()
        QApplication.processEvents()
    left_menu = getattr(editor, "context", None)
    editor.context_menu(sheet.cursorRect(sheet.document().find("cuenta")).center())  # tras el clic, por si se desplazó
    menu = editor.context
    labels = [a.text() for a in menu.actions() if a.text()]
    ignore = next(a for a in menu.actions() if a.text() == "Ignorar este aviso")
    menu.close()
    ignore.trigger()
    left = [s.cursor.selectedText() for s in sheet.extraSelections()]
    ignored = list(window.ignored)
    sheet.document().find("Otro").insertText("Un")
    editor.refresh_marks()
    bars = [b.text() for b in sheet.bars]
    editor.win.done(0)
    window.close()
    blue = theme.mark_colors(False)["Menor"]
    assert ("cuenta que", QTextCharFormat.UnderlineStyle.WaveUnderline, blue, Qt.BrushStyle.NoBrush) in marks, marks
    assert left_menu is None, left_menu  # el clic izquierdo no abre menú
    assert labels[0].startswith("Arreglar: «") and "de que" in labels[0] and "Ignorar este aviso" in labels, labels
    assert "cuenta que" not in left and len(ignored) == 1, (left, ignored)
    assert bars == ["Un párrafo sin nada raro que avisar aquí."], bars


class FakeSpellProcess:
    alive = True

    def is_alive(self):
        return self.alive

    def terminate(self):
        self.alive = False


def test_text_editor_live_spelling():
    """Ortografía en vivo con un proceso falso: el editor manda las palabras del libro, subraya las que no
    están, pide sus sugerencias y el clic derecho las ofrece con «Ignorar» y «Añadir al diccionario de la
    serie». Si el proceso muere, el editor sigue."""
    import queue

    from lnc.ventana import app
    from lnc.editor import editor as editor_mod
    requests, replies, proc = queue.Queue(), queue.Queue(), FakeSpellProcess()
    B = convert.Block
    original = editor_mod.start_spell_process
    root, window = visible_window()
    editor_mod.start_spell_process = lambda: (requests, replies, proc)
    try:
        doc = pymupdf.open()
        add_page(doc, 1, [(72, 100, "Pagina", 11, "helv")])
        window.pdf = TMP / f"ortografia-{time_ns()}.pdf"
        doc.save(window.pdf)
        window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"),
                                                          B("p", 1, "La palabrq rara y Subaru.")], [0]))
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
    finally:
        editor_mod.start_spell_process = original
    sent = requests.get_nowait()
    replies.put(("unknown", ["palabrq"]))
    editor.poll_spelling()
    underlined = editor.sheet.misspelled()
    asked = requests.get_nowait()
    pos = editor.sheet.cursorRect(editor.sheet.document().find("palabrq")).center()
    editor.context_menu(pos)  # antes de que lleguen: «Buscando sugerencias…» y se pide la primera
    root.update()
    waiting = [a.text() for a in editor.context.actions()][:1]
    first = requests.get_nowait()
    replies.put(("suggestions", "palabrq", ["palabra", "palabras"]))
    editor.poll_spelling()  # llegan con el menú abierto: aparecen en él
    labels = [a.text() for a in editor.context.actions()]
    editor.context.close()
    editor.add_word("palabrq")
    after = editor.sheet.misspelled()
    proc.alive = False
    editor.poll_spelling()
    stopped = editor.spell is None
    words = list(window.words)
    editor.win.done(0)
    window.close()
    assert sent[0] == "check" and "palabrq" in sent[1] and "Subaru" not in sent[1], sent
    assert underlined == ["palabrq"] and asked == ("suggest", "palabrq"), (underlined, asked)
    assert waiting == ["Buscando sugerencias…"] and first == ("first", "palabrq"), (waiting, first)
    assert labels[:4] == ["palabra", "palabras", "Ignorar", "Añadir al diccionario de la serie"], labels
    assert "Deshacer" in labels and "Copiar" in labels, labels
    assert after == [] and words == ["palabrq"] and stopped, (after, words, stopped)


def test_qimage_puts_transparency_on_white():
    """El separador dibujado de Eminence 7 es un PNG con fondo transparente: en el editor salía un cuadro negro,
    porque lo transparente se quedaba en negro. Sobre blanco, como en una página; en gris, igual."""
    from lnc.qt import qtk

    qtk.app()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), True)
    pix.set_rect(pix.irect, (0, 0, 0, 0))  # todo transparente
    pix.set_rect(pymupdf.IRect(8, 0, 12, 20), (0, 0, 0, 255))  # una barra negra opaca
    gray = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 4, 4), True)
    gray.set_rect(gray.irect, (0, 0))
    shown = [(image.pixelColor(1, 1).name(), image.pixelColor(10, 10).name())
             for image in (qtk.qimage(pix), qtk.qimage(pymupdf.Pixmap(pix.tobytes("png"))))]
    assert shown == [("#ffffff", "#000000")] * 2, shown
    assert qtk.qimage(gray).pixelColor(1, 1).name() == "#ffffff"
    # En el editor, el adorno va del color del texto sobre la hoja: un símbolo más, no una foto con fondo blanco
    inked = qtk.qimage(pix, "#ececec")
    assert inked.pixelColor(1, 1).alpha() == 0 and inked.pixelColor(10, 10).name() == "#ececec", (
        inked.pixelColor(1, 1).getRgb(), inked.pixelColor(10, 10).name())
    # Adorno opaco, negro sobre blanco (las calaveras JPEG de Megami): lo oscuro es la forma, el blanco se va
    opaque = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), False)
    opaque.set_rect(opaque.irect, (255, 255, 255))
    opaque.set_rect(pymupdf.IRect(8, 0, 12, 20), (0, 0, 0))
    inked = qtk.qimage(pymupdf.Pixmap(opaque.tobytes("jpg")), "#ececec")
    assert inked.pixelColor(1, 1).alpha() < 10 and inked.pixelColor(10, 10).alpha() > 240, (
        inked.pixelColor(1, 1).getRgb(), inked.pixelColor(10, 10).getRgb())


def test_text_editor_many_unknown_words_do_not_freeze():
    """Eminence 7 sin traducir: con la ortografía en español, miles de palabras desconocidas. Al llegar la
    respuesta del proceso, la ventana se congelaba 10 s (una expresión regular por palabra para pedir sugerencias
    y otra gigante para subrayar). Ahora es rápido, subraya igual y pide pocas sugerencias por adelantado."""
    import queue
    from time import perf_counter

    from lnc.ventana import app
    from lnc.editor import texteditor
    from lnc.editor import editor as editor_mod
    requests, replies, proc = queue.Queue(), queue.Queue(), FakeSpellProcess()
    B = convert.Block
    words = [f"pal{chr(97 + n % 26)}{chr(97 + n // 26 % 26)}{chr(97 + n // 676)}x" for n in range(4000)]
    paragraphs = [B("p", 1, " ".join(words[n:n + 8]) + ". Fin del Párrafo.") for n in range(0, 4000, 8)]
    original = editor_mod.start_spell_process
    root, window = visible_window()
    editor_mod.start_spell_process = lambda: (requests, replies, proc)
    try:
        doc = pymupdf.open()
        add_page(doc, 1, [(72, 100, "Pagina", 11, "helv")])
        window.pdf = TMP / f"muchas-{time_ns()}.pdf"
        doc.save(window.pdf)
        window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1")] + paragraphs, [0]))
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
    finally:
        editor_mod.start_spell_process = original
    while not requests.empty():
        requests.get_nowait()
    replies.put(("unknown", words + ["fin", "otra"]))  # «Fin» con mayúscula también se subraya; «otra» no está
    start = perf_counter()
    editor.poll_spelling()
    took = perf_counter() - start
    asked = []
    while not requests.empty():
        asked.append(requests.get_nowait())
    underlined = editor.sheet.misspelled()
    editor.win.done(0)
    window.close()
    assert took < 2, took  # antes, ~10 s
    assert 0 < len(asked) <= texteditor.SUGGEST_AHEAD and all(a[1] in words + ["fin"] for a in asked), asked[:5]
    assert len(underlined) == 4000 + 500 and underlined.count("Fin") == 500, len(underlined)


def test_spell_server_answers_checks_before_suggestions():
    """El proceso de ortografía (aquí en un hilo con colas) dice qué palabras no están y sus sugerencias."""
    import queue
    import threading

    from lnc.ventana import app
    from lnc.editor import editor
    requests, replies = queue.Queue(), queue.Queue()
    worker = threading.Thread(target=editor._spell_server, args=(requests, replies), daemon=True)
    worker.start()
    requests.put(("check", ["casa", "tambien"]))
    unknown = replies.get(timeout=60)
    worker.join(0.1)
    requests.put(None)
    worker.join(10)
    # Sugerencias: «first» (el clic derecho) se adelanta a las pedidas antes
    requests.put(("suggest", "caballeroz"))
    requests.put(("first", "tambien"))
    requests.put(("suggest", "caballeroz"))  # repetida: una sola respuesta
    worker = threading.Thread(target=editor._spell_server, args=(requests, replies), daemon=True)
    worker.start()
    suggestions = [replies.get(timeout=60), replies.get(timeout=60)]
    requests.put(None)
    worker.join(10)
    assert unknown == ("unknown", ["tambien"]), unknown
    assert [s[1] for s in suggestions] == ["tambien", "caballeroz"] and suggestions[0][2][0] == "también", suggestions
    assert replies.empty()
    assert not worker.is_alive()


def test_spell_server_forgets_closed_editor_after_reset():
    """El proceso de ortografía sigue vivo entre aperturas del editor: tras ("reset",) olvida lo pedido por el editor
    cerrado y vuelve a dar las sugerencias de una palabra ya contestada (si no, el siguiente editor no las tendría)."""
    import queue
    import threading

    from lnc.ventana import app
    from lnc.editor import editor
    requests, replies = queue.Queue(), queue.Queue()
    requests.put(("suggest", "tambien"))
    worker = threading.Thread(target=editor._spell_server, args=(requests, replies), daemon=True)
    worker.start()
    first = replies.get(timeout=60)
    requests.put(("reset",))
    requests.put(("suggest", "tambien"))
    again = replies.get(timeout=60)
    requests.put(None)
    worker.join(10)
    assert first[:2] == again[:2] == ("suggestions", "tambien") and again[2], (first, again)
    assert not worker.is_alive()


def test_text_editor_reuses_spell_process_between_openings():
    """Abrir el editor dos veces arranca un solo proceso de ortografía (cargar Hunspell tarda ~4 s): al cerrar se le
    manda ("reset",) y la siguiente apertura tira lo que el anterior dejó por leer. Si muere, se arranca otro."""
    import queue

    from lnc.ventana import app
    from lnc.editor import editor as editor_mod
    requests, replies, proc = queue.Queue(), queue.Queue(), FakeSpellProcess()
    B = convert.Block
    original, started = editor_mod.start_spell_process, []
    root, window = visible_window()
    editor_mod.start_spell_process = lambda: started.append(1) or (requests, replies, proc)
    try:
        doc = pymupdf.open()
        add_page(doc, 1, [(72, 100, "Pagina", 11, "helv")])
        window.pdf = TMP / f"ortografia-dos-{time_ns()}.pdf"
        doc.save(window.pdf)
        window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"),
                                                          B("p", 1, "La palabrq rara.")], [0]))
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        editor.win.done(0)
        sent = []
        while not requests.empty():
            sent.append(requests.get_nowait())
        replies.put(("suggestions", "vieja", ["del editor de antes"]))
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        stale = editor.spell is not None and replies.empty()
        editor.win.done(0)
        proc.alive = False
        editor = app.TextEditor(window, "0", *window.section_bounds(0))
        editor.win.done(0)
    finally:
        editor_mod.start_spell_process = original
    window.close()
    assert sent[0][0] == "check" and sent[-1] == ("reset",), sent
    assert stale and len(started) == 2, (stale, started)


def test_app_ends_after_stopping_spell_server_with_words_pending():
    """Cerrar el editor detiene el proceso de ortografía con palabras aún por enviar: el programa debe terminar igual
    (se quedaba colgado al salir, esperando a mandar lo que ya nadie iba a leer)."""
    import subprocess

    code = ("import multiprocessing, sys\nsys.path.insert(0, %r)\nfrom lnc.editor import editor\n"
            "if __name__ == '__main__':\n"
            "    requests, replies, proc = editor.start_spell_process()\n"
            "    proc.terminate(); proc.join()\n"
            "    requests.put(('check', ['palabra'] * 400000))\n") % str(REPO_ROOT)
    script = TMP / "ortografia_al_salir.py"
    script.write_text(code, encoding="utf-8")
    run = subprocess.run([sys.executable, str(script)], capture_output=True, timeout=120,
                         env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
    assert run.returncode == 0, run.stderr.decode(errors="replace")[-500:]


def test_unknown_words():
    """Ortografía con el diccionario Hunspell: una errata se avisa con su sugerencia del propio libro; los
    nombres con mayúscula, honoríficos, onomatopeyas, palabras cortas y las del diccionario de la serie, no."""
    texts = ["Subaru dijo que la casa estaba lejos.", "Ella dijó que no. Dijo que sí, kun.",
             "¡Aaaah! La ciudd estaba en la ciudad. Fuuuh.", "El mob atacó otra vez al mob."]
    found = convert.unknown_words(texts, known=["Mob"])
    words = {w: (n, s) for w, n, s in found}
    assert set(words) == {"dijó", "ciudd"}, found
    assert words["dijó"][1][0] == "dijo" and "ciudad" in words["ciudd"][1], found


def test_window_spelling():
    """Ortografía: la revisión corre en el proceso de trabajo; «Cambiar todas» corrige el libro, «Añadir al
    diccionario» la guarda para la serie, y el editor subraya las que quedan. Ninguna sugerencia viene elegida:
    salen de palabras parecidas del libro («genocida» -> «reconocida») y un clic sin mirar no debe cambiar nada."""
    import time

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Ella dijó que la ciudd estaba lejos."),
              B("p", 1, "Él dijó que la ciudad era grande y el golem también.")]
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    window.spelling()
    deadline = time.time() + 120
    while window.done and time.time() < deadline:
        root.update()
        time.sleep(0.05)
    parts = root.dialogs()[-1].parts
    words = [parts["table"].set(i, "word") for i in parts["table"].get_children()]
    first = (parts["fix"].text(), parts["places"].count(), parts["change"].isEnabled(),
             parts["change"].objectName())
    parts["chips"].itemAt(0).widget().click()  # la sugerencia «dijo»
    parts["change"].click()  # «dijó», la más repetida
    root.update()
    fixed = [b.html for b in window.book.blocks]
    rest = [parts["table"].set(i, "word") for i in parts["table"].get_children()]
    parts["table"].selection_set(str(rest.index("golem")))
    parts["add"].click()
    root.update()
    window.tree.selection_set("0")
    window.pdf_doc = None  # libro sin PDF: el panel del editor queda en blanco
    editor = window.edit_text()
    root.update()
    marked = editor.sheet.misspelled()
    editor.win.done(0)
    state = (window.words, sorted(window.unknown))
    window.close()
    assert words[0] == "dijó" and set(words) == {"dijó", "ciudd", "golem"}, words
    assert first == ("", 2, False, ""), first
    assert fixed[1:] == ["Ella dijo que la ciudd estaba lejos.", "Él dijo que la ciudad era grande y el golem también."], fixed
    assert state == (["golem"], ["ciudd"]) and marked == ["ciudd"], (state, marked)


def test_window_spelling_result_does_not_steal_focus():
    """La ortografía tarda: si mientras tanto se abrió otra herramienta, su ventana sale detrás y el foco sigue
    donde se escribía; la línea de estado dice dónde quedó."""
    from PySide6.QtWidgets import QApplication

    B = convert.Block
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Ella dijó.")], [0]))
    other, _ = window.dialog("Otra herramienta")
    other.show()
    other.activateWindow()
    root.update()
    before = QApplication.activeWindow() is other
    window.spelling_dialog([("dijó", 1, ["dijo"])])
    root.update()
    after, status = QApplication.activeWindow(), window.status.text()
    shown = window.spelling_window.isVisible()
    window.close()
    assert before and shown and after is other, (before, shown, after)
    assert status == "Ortografía lista: está detrás de «Otra herramienta»", status


def test_window_spelling_change_one_ignore_and_search():
    """Ortografía: cada aparición con su frase y la palabra resaltada; la vista previa enseña el cambio; «Cambiar
    esta» solo toca el párrafo elegido (la palabra sigue en la lista con las demás), «Ignorar» la quita sin
    añadirla al diccionario, el buscador filtra y «Revisadas X de N» lleva la cuenta."""
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Llegó tarde. Ella dijó que no. Luego se fue."),
              B("p", 1, "Él dijó que sí."), B("p", 1, "La ciudd era grande.")]
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    window.spelling_dialog([("dijó", 2, ["dijo", "dijeron"]), ("ciudd", 1, ["ciudad"])])
    parts = window.spelling_window.parts
    places = parts["places"]
    first_place = places.itemWidget(places.item(0)).text()
    chips = [parts["chips"].itemAt(n).widget().text() for n in range(parts["chips"].count())
             if parts["chips"].itemAt(n).widget()]
    unchosen = (parts["preview"].text(), parts["one"].isEnabled())
    parts["chips"].itemAt(0).widget().click()  # «dijo»
    preview = parts["preview"].text()
    places.setCurrentRow(1)  # «Él dijó que sí.»
    parts["one"].click()
    root.update()
    after_one = ([b.html for b in window.book.blocks], places.count(),
                 [parts["table"].set(i, "word") for i in parts["table"].get_children()])
    parts["search"].setText("ciu")
    filtered = [parts["table"].set(i, "word") for i in parts["table"].get_children()]
    parts["ignore"].click()
    root.update()
    progress, words = parts["progress"].text(), list(window.words)
    window.close()
    plain_place = html.unescape(re.sub(r"<[^>]+>", "", first_place)).replace(" ", " ")
    assert "pág. 1" in plain_place and "Ella dijó que no." in plain_place and "Llegó" not in plain_place, plain_place
    assert "…" not in plain_place, plain_place  # frase entera: sin «…» pegado al punto («no.…»)
    assert "font-weight:600" in first_place.replace(" ", "") and chips == ["dijo", "dijeron"], (first_place, chips)
    assert "Así quedaría" in preview and "line-through" in preview, preview
    assert unchosen == ("Elige una sugerencia o escribe la palabra correcta para ver el cambio.", False), unchosen
    assert after_one[0][1:3] == ["Llegó tarde. Ella dijó que no. Luego se fue.", "Él dijo que sí."], after_one
    assert after_one[1:] == (1, ["dijó", "ciudd"]), after_one
    assert filtered == ["ciudd"] and progress == "Revisadas 1 de 2" and words == [], (filtered, progress, words)


def test_unknown_words_reports_progress():
    """convert.unknown_words informa progreso de 0 a 100 para que la barra avance durante «Ortografía…»."""
    seen = []
    found = convert.unknown_words(
        ["Ella dijó que la ciudd estaba lejos.", "Él caminaba por el bosque tranquilo."],
        progress=lambda done, total: seen.append((done, total)),
    )
    assert any(w == "dijó" for w, _, _ in found), found
    assert seen and seen[0][0] > 0 and seen[-1] == (100, 100), seen
    assert all(a <= b for a, b in zip([d for d, _ in seen], [d for d, _ in seen[1:]])), seen


def test_text_editor_themed_passes_names_and_echoes():
    """Avisos ▾ → «Glosario y nombres» y «Ecos y repeticiones»: F8 recorre solo los suyos, como «Diálogos
    sospechosos»; sin la opción de ecos, al acabar dice dónde se activa."""
    from PySide6.QtGui import QTextCursor
    from lnc.editor.texteditor.reviews import ECHO_KINDS, NAME_KINDS
    B, I = convert.Block, convert.Issue
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Falta el punto"),
                                      B("p", 1, "Subarú miró."), B("p", 1, "La casa y la casa."),
                                      B("p", 1, "Emilia-san llegó.")], [0])
    editor.issues = {1: [I("end", 1, 1, "Menor", "Falta el punto final", "", "")],
                     2: [I("name-variant", 2, 1, "Menor", "Nombre escrito de dos formas", "", "")],
                     3: [I("echo", 3, 1, "Menor", "Palabra repetida cerca", "", "")],
                     4: [I("honorific", 4, 1, "Menor", "Honorífico escrito de varias formas", "", "")]}
    sheet = editor.sheet
    sheet.moveCursor(QTextCursor.MoveOperation.Start)
    names = [editor.next_of(NAME_KINDS) or sheet.textCursor().block().text()]
    names.append(editor.next_issue() or sheet.textCursor().block().text())
    sheet.moveCursor(QTextCursor.MoveOperation.Start)
    told = []
    editor.tell = told.append
    echoes = [editor.next_of(ECHO_KINDS) or sheet.textCursor().block().text()]
    editor.issues = {}  # ya arreglados: F8 acaba la pasada
    editor.next_issue()
    actions = [a.text() for a in editor.issues_menu.actions()]
    editor.win.done(0)
    window.close()
    assert names == ["Subarú miró.", "Emilia-san llegó."], names
    assert echoes == ["La casa y la casa."], echoes
    assert told and told[-1].startswith("No quedan ecos ni repeticiones") and "Opciones" in told[-1], told
    assert any(t.startswith("Glosario y nombres") for t in actions) and any(t.startswith("Ecos") for t in actions)


def test_text_editor_dialog_review_and_aside_shortcut():
    """Revisar → «Diálogos sospechosos» salta los demás avisos y va al de diálogo, también en otro capítulo; F8
    sigue solo con diálogos hasta cerrar la barra. Ctrl+Alt+D pone «——» con el cursor en medio o envuelve lo
    elegido."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QKeyEvent, QTextCursor
    from PySide6.QtCore import QEvent
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Empieza la frase"),
                                      B("p", 1, "y sigue aquí."), B("p", 1, "—Vamos —Dijo Ana."),
                                      B("heading", 2, "Capítulo 2"), B("p", 2, "Texto normal del capítulo."),
                                      B("p", 2, "—¿Vienes? —Preguntó Subaru.")], [0, 4])
    sheet = editor.sheet
    sheet.moveCursor(QTextCursor.MoveOperation.Start)
    editor.next_dialog()
    first = editor.issue_title.text(), sheet.textCursor().block().text()
    editor.next_issue()  # F8: el de diálogo del capítulo 2, no el párrafo partido ni el corto
    second = editor.issue_title.text(), sheet.textCursor().block().text()
    kinds_on = editor.issue_kinds
    editor.next_issue()  # da la vuelta al libro: otra vez el del capítulo 1
    again = sheet.textCursor().block().text()
    editor.next_any_issue()  # «Aviso siguiente» del menú: todos los avisos
    kinds_off = editor.issue_kinds
    cursor = sheet.textCursor()
    cursor.movePosition(QTextCursor.MoveOperation.End)
    sheet.setTextCursor(cursor)
    ctrl_alt = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier
    sheet.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_D, ctrl_alt))
    sheet.insertPlainText("dijo")
    typed = sheet.textCursor().block().text()
    editor.win.done(0)
    window.close()
    assert "Mayúscula o minúscula tras el inciso" in first[0] and first[1] == "—Vamos —Dijo Ana.", first
    assert "Mayúscula o minúscula tras el inciso" in second[0] and second[1].startswith("—¿Vienes?"), second
    assert kinds_on and kinds_off is None and again == "—Vamos —Dijo Ana.", (kinds_on, kinds_off, again)
    assert typed.endswith("—dijo—"), typed
