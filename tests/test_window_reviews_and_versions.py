import os
import re
import pymupdf
from lnc.motor import convert

from tests.helpers import (
    JPEG,
    add_page,
    book_text,
    epub_text,
    first_title,
    make_covers,
    make_group_pdf,
    make_novel,
    sectioned_book,
    time_ns,
    versioned_window,
    visible_window,
)

TMP = None


def test_window_double_click_on_include_toggles_twice():
    """Cada clic rota Capítulo → Subtítulo → Separador → Quitar → Capítulo. Tk manda el segundo clic rápido
    a <Double-1>: también cuenta."""
    from types import SimpleNamespace

    from lnc.ventana import app

    root, window = visible_window()
    window.tree.insert("", "end", iid="0", values=(app.ON, "Uno", 1))
    root.update()
    x, y, w, h = window.tree.bbox("0", "inc")
    click = SimpleNamespace(x=x + w // 2, y=y + h // 2)
    states = []
    for handler in (window.on_click, window.on_double_click, window.on_click, window.on_click):
        handler(click)
        states.append(window.tree.set("0", "inc"))
    root.destroy()
    assert states == [app.OFF, app.SEP, app.CUT, app.ON], states


def test_window_title_editor_closes_on_scroll():
    """El cuadro de edición no sigue al scroll: al desplazarse se guarda y se cierra."""
    from types import SimpleNamespace

    from PySide6.QtWidgets import QLineEdit

    from lnc.ventana import app

    root, window = visible_window()
    for i in range(60):
        window.tree.insert("", "end", iid=str(i), values=(app.ON, f"Titulo {i}", i))
    root.update()
    x, y, w, h = window.tree.bbox("0", "title")
    window.on_double_click(SimpleNamespace(x=x + w // 2, y=y + h // 2))
    editor = window.tree.viewport().findChildren(QLineEdit)
    assert len(editor) == 1
    editor[0].setText("Nuevo titulo")
    bar = window.tree.verticalScrollBar()
    bar.setValue(bar.maximum())
    root.update()
    left = [c for c in window.tree.viewport().findChildren(QLineEdit) if c.isVisible()]
    title = window.tree.set("0", "title")
    root.destroy()
    assert not left and title == "Nuevo titulo", (left, title)


def test_window_keyboard_shortcuts_change_type():
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_covers()
    window.show_book(convert.analyze(window.pdf))
    title = first_title(window)
    image = next(i for i in window.tree.get_children() if window.is_image(i))
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest

    seen = []
    for item, key in ((title, "s"), (title, "Q"), (title, "i"), (title, "c"), (image, "q"), (image, "s"), (image, "i")):
        window.tree.selection_set(item)
        root.update()
        shift = Qt.KeyboardModifier.ShiftModifier if key.isupper() else Qt.KeyboardModifier.NoModifier
        QTest.keyClick(window.tree, getattr(Qt.Key, f"Key_{key.upper()}"), shift)  # Q: con Bloq Mayús
        root.update()
        seen.append(window.tree.set(item, "inc"))
    window.close()
    assert seen == [app.OFF, app.CUT, app.CUT, app.ON, app.CUT, app.CUT, app.IMG], seen


def test_window_review_is_restored_when_reopening_the_pdf():
    """La revisión se guarda al cerrar y vuelve al abrir el mismo PDF, aunque OneDrive le cambie la fecha al
    sincronizar; si el PDF cambia, no."""
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    item = first_title(window)
    window.set_kind(item, app.OFF)
    window.tree.set(item, "title", "Capítulo uno")
    window.publisher_var.set("Grupo X")
    window.style_var.set("Moderno")
    window.description = "Sinopsis."
    window.pdf_page = 2
    window.cover_from_page()
    window.close()
    os.utime(window.pdf, ns=(1_000_000_000, 1_000_000_000))  # OneDrive al sincronizar: otra fecha, mismo PDF

    root, window = visible_window()
    window.pdf = TMP / "novela.pdf"
    window.show_book(convert.analyze(window.pdf))
    restored = (window.tree.set(item, "inc"), window.tree.set(item, "title"), window.publisher_var.get(),
                window.style_var.get(), window.description, window.cover_choice, window.status.text())
    window.close()
    assert restored == (app.OFF, "Capítulo uno", "Grupo X", "Moderno", "Sinopsis.", ["page", 2],
                        "Revisión anterior recuperada"), restored

    root, window = visible_window()
    window.pdf = make_novel()  # PDF nuevo en la misma ruta y del mismo tamaño (otro /ID): la revisión ya no vale
    window.show_book(convert.analyze(window.pdf))
    fresh = (window.tree.set(item, "inc"), window.style_var.get(), window.cover_choice)
    window.close()
    assert fresh == (app.ON, "Clásico", None), fresh


def test_window_autosaves_the_review():
    """La revisión se guarda sola poco después de cada cambio (tipo de una fila, título, un dato del libro), una
    vez por tanda: una ventana cerrada de golpe ya no pierde lo revisado."""
    import json
    import time

    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    root.update()
    review = app._review_path(window.pdf)
    review.unlink(missing_ok=True)
    autosave_ms, app.review.AUTOSAVE_MS = app.review.AUTOSAVE_MS, 200  # la espera real (2 s) no cambia lo que se prueba
    saves, save = [], window.save_review
    window.save_review = lambda: saves.append(1) or save()
    item = first_title(window)
    window.set_kind(item, app.OFF)
    window.tree.set(item, "title", "Capítulo uno")
    window.publisher_var.set("Grupo Autoguardado")
    deadline = time.time() + 10
    while not saves and time.time() < deadline:
        root.update()
        time.sleep(0.05)
    app.review.AUTOSAVE_MS = autosave_ms
    state = json.loads(review.read_text(encoding="utf-8")) if review.is_file() else {}
    autosaved = len(saves)
    window.close()
    assert autosaved == 1, saves
    assert state.get("publisher") == "Grupo Autoguardado" and state["rows"][item][:2] == [app.OFF, "Capítulo uno"], state


def test_window_undo_restores_type_and_title():
    from lnc.ventana import app

    root, window = visible_window()
    window.show_book(sectioned_book())
    window.set_kind("0", app.CUT)
    window.set_kind("2", app.ON)
    window.history.append([window.row_state("2")])
    window.tree.set("2", "title", "Lado A editado")  # como hace el cuadro de edición
    from PySide6.QtGui import QKeySequence, QShortcut

    bound = [sc for sc in window.root.findChildren(QShortcut) if sc.key() == QKeySequence("Ctrl+Z")]  # en toda la ventana
    window.undo()
    after_title = (window.tree.set("2", "inc"), window.tree.set("2", "title"))
    window.undo()
    window.undo()
    window.undo()  # sin más cambios: no hace nada
    rows = [window.tree.set(i, "inc") for i in ("0", "2")]
    window.close()
    assert bound and after_title == (app.ON, "Lado A"), (bound, after_title)
    assert rows == [app.ON, app.OFF], rows


def test_review_from_before_dropped_illustration_titles_is_carried_over():
    """Witch 1: «Insert» (marcador de una página solo de ilustración) ya no es capítulo, y la revisión guardada
    tenía un bloque más. Se traslada: el texto editado, los títulos renombrados y la posición del editor siguen, y
    la fila del título quitado se va."""
    import json

    from lnc.ventana import app
    from lnc.util import sidefiles

    doc = pymupdf.open(make_novel())
    doc.set_toc([[1, "Insert", 2], [1, "Capitulo 1: Inicio", 3], [1, "Capitulo 2: Final", 4]])
    pdf = TMP / "revision-con-insert.pdf"
    doc.save(pdf)
    book = convert.analyze(pdf)
    (mark, title), = book.dropped_titles
    raw = list(book.blocks)
    raw.insert(mark, title)  # el análisis de antes, con «Insert»
    find = lambda text: next(k for k, b in enumerate(raw) if convert._plain(b).startswith(text))
    para, second = find("Ella penso"), find("Capitulo 2: Final")
    old = {"pdf": app._fingerprint(pdf), "blocks": len(raw), "edits": [[para, para + 1, "Ella penso que era pronto."]],
           "rows": {str(mark): [app.ON, "Insert"], str(second): [app.ON, "Capítulo 2: El final"]},
           "editor_at": para, "title": "Mi libro revisado"}
    sidefiles.write_json(app._review_path(pdf), old)
    root, window = visible_window()
    window.pdf = pdf
    window.show_book(convert.analyze(pdf))
    status = window.status.text()
    titles = [window.tree.set(i, "title") for i in window.tree.get_children() if window.is_title(i)]
    texts = [convert._plain(b) for b in window.book.blocks]
    at = window.editor_at
    window.close()
    saved = json.loads(app._review_path(pdf).read_text(encoding="utf-8"))
    assert convert._plain(title) == "Insert" and status.startswith("Revisión anterior recuperada"), status
    assert "Capítulo 2: El final" in titles and "Insert" not in titles, titles
    assert "Ella penso que era pronto." in texts and texts[at] == "Ella penso que era pronto.", (at, texts)
    assert saved["blocks"] == len(window.book.blocks), saved["blocks"]
    # Un cambio de texto antes de «Insert» lo movería: no se traslada (va a un .bak, como antes)
    assert app._migrate_dropped({**old, "edits": [[0, 1, "Otro"]]}, book) is None


def test_review_from_before_credit_pages_is_carried_over():
    """Las revisiones guardadas cuentan bloques: con la página del grupo en una ilustración, la de Easygoing 1
    (o Eminence 7, con su traducción) dejaba de coincidir y sus cambios iban a un .bak. Se trasladan: el texto
    editado, los títulos y la posición del editor siguen; un cambio en la página del grupo sí aparta la revisión."""
    import json

    from lnc.ventana import app
    from lnc.util import sidefiles

    doc = pymupdf.open()
    add_page(doc, 1, [(200, 100, "Creditos", 20, "helv"), (200, 140, "Visitanos en http://grupo.net/", 11, "helv")])
    add_page(doc, 2, [(72, 100, "Capitulo 1: Inicio", 20, "helv"), (72, 140, "La espada brillaba.", 11, "cour"),
                      (72, 168, "Otro parrafo del capitulo.", 11, "cour")])
    add_page(doc, 3, [(72, 100, "Capitulo 2: Final", 20, "helv"), (72, 140, "El final de la historia.", 11, "cour")])
    add_page(doc, 4, [(200, 100, "Gracias por Leer!", 20, "helv"), (200, 140, "patreon.com/Grupo", 14, "helv")])
    pdf = TMP / "revision-de-antes.pdf"
    doc.save(pdf)
    book = convert.analyze(pdf)
    assert [b.kind for b in book.blocks][0] == "image" and book.blocks[-1].kind == "image", book.blocks
    raw = convert.uncredited(book)[0]  # los bloques del análisis de antes: cada página del grupo, otra vez texto
    text = lambda html_: next(k for k, b in enumerate(raw) if b.html == html_)
    para, final, thanks = text("Otro parrafo del capitulo."), text("Capitulo 2: Final"), text("Gracias por Leer!")
    old = {"pdf": app._fingerprint(pdf), "blocks": len(raw), "edits": [[para, para + 1, "Otro parrafo, corregido."]],
           "rows": {str(final): [app.ON, "Capítulo 2: El final"], str(thanks): [app.CUT, "Gracias por Leer!"]},
           "editor_at": para, "title": "Mi libro revisado"}
    sidefiles.write_json(app._review_path(pdf), old)
    book, chapters, removed, state = app._prepare(pdf, {})
    texts = [convert._plain(b) for b in book.blocks]
    assert "Otro parrafo, corregido." in texts and "Otro parrafo del capitulo." not in texts, texts
    assert (book.blocks[state["editor_at"]].html, state["blocks"]) == ("Otro parrafo, corregido.", len(book.blocks))
    assert [t for _, t in chapters][-1] == "Capítulo 2: El final" and book.title == "Mi libro revisado", chapters
    assert book.blocks[-1].kind == "image" and book.blocks[-1].keep and not removed, removed
    # la ventana la guarda ya trasladada y deja la de antes en .bak
    root, window = visible_window()
    window.pdf = pdf
    window.show_book(convert.analyze(pdf))
    status = window.status.text()
    window.close()
    saved = json.loads(app._review_path(pdf).read_text(encoding="utf-8"))
    assert status.startswith("Revisión anterior recuperada"), status
    assert saved["blocks"] == len(book.blocks) and app._review_path(pdf).with_name(pdf.stem + ".lnepub.json.bak").exists()
    # Eminence 7 editó su página de créditos: eso no se traslada, y el libro la deja como texto, como antes, para
    # que la revisión entera siga valiendo
    touching = {**old, "edits": [[thanks, thanks + 1, "Gracias."]]}
    assert app._migrate_review(touching, convert.analyze(pdf)) is None
    sidefiles.write_json(app._review_path(pdf), touching)
    book, chapters, removed, state = app._prepare(pdf, {})
    texts = [convert._plain(b) for b in book.blocks]
    assert "Gracias." in texts and book.blocks[-1].kind != "image" and state["blocks"] == len(raw), texts[-4:]


def test_window_proposes_removing_group_sections():
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_group_pdf()
    window.show_book(convert.analyze(window.pdf))
    rows = {window.tree.set(i, "title"): window.tree.set(i, "inc") for i in window.tree.get_children()}
    status = window.status.text()
    window.close()
    assert rows == {"Capitulo 1: Inicio": app.ON, "Agradecimientos": app.CUT, "Capitulo 2: Final": app.ON}, rows
    assert "1 sección del grupo en Quitar" in status, status


def test_window_edited_text_survives_reopening_and_reaches_epub():
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_group_pdf()
    window.show_book(convert.analyze(window.pdf))
    chapter2 = next(i for i in window.tree.get_children() if window.tree.set(i, "title") == "Capitulo 2: Final")
    window.set_kind(chapter2, app.OFF)
    first = first_title(window)
    window.tree.selection_set(first)
    root.update()
    start = int(first) + 1
    end = next(k for k in range(start, len(window.book.blocks)) if window.book.blocks[k].kind == "heading")
    window.apply_edit([start, end, "La espada Excalibur brillaba mucho.\n# Interludio perdido\nOtro parrafo."], first)
    titles = [(window.tree.set(i, "title"), window.tree.set(i, "inc")) for i in window.tree.get_children()]
    window.close()
    assert titles == [("Capitulo 1: Inicio", app.ON), ("Interludio perdido", app.OFF), ("Agradecimientos", app.CUT),
                      ("Capitulo 2: Final", app.OFF)], titles

    root, window = visible_window()
    window.pdf = TMP / "grupo.pdf"
    window.show_book(convert.analyze(window.pdf))
    again = [(window.tree.set(i, "title"), window.tree.set(i, "inc")) for i in window.tree.get_children()]
    window.close()
    assert again == titles, again
    results = app._batch([str(window.pdf)], {"shrink": False})
    assert results == [("grupo.pdf", "", [])], results
    text = epub_text(TMP / "grupo.epub")
    assert "brillaba mucho." in text and "Interludio perdido" in text and "discord" not in text, text


def test_window_fix_case_and_undo_it_at_once():
    from lnc.ventana import app

    root, window = visible_window()
    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1: La Gran Aventura"),
                                           convert.Block("p", 1, "Una gran aventura empieza."),
                                           convert.Block("heading", 1, "Capítulo 2: El Final")], [0, 2])
    window.show_book(book)
    window.fix_case()
    fixed = [window.tree.set(i, "title") for i in window.tree.get_children()]
    window.undo()
    back = [window.tree.set(i, "title") for i in window.tree.get_children()]
    window.close()
    assert fixed == ["Capítulo 1: La gran aventura", "Capítulo 2: El final"], fixed
    assert back == ["Capítulo 1: La Gran Aventura", "Capítulo 2: El Final"], back


def test_window_undo_text_edit():
    from lnc.ventana import app

    root, window = visible_window()
    window.show_book(sectioned_book())
    window.set_kind("6", app.OFF)
    window.tree.selection_set("0")
    root.update()
    window.apply_edit([1, 2, "Uno cambiado.\n# Nuevo"], "0")
    edited = [window.tree.set(i, "title") for i in window.tree.get_children()]
    window.undo()  # el texto
    after_text = ([window.tree.set(i, "title") for i in window.tree.get_children()], window.edits,
                  window.book.blocks[1].html, window.tree.set("6", "inc"))
    window.undo()  # el tipo de Cap 2, de antes de editar
    kind = window.tree.set("6", "inc")
    window.close()
    assert edited == ["Cap 1", "Nuevo", "Lado A", "Lado B", "Cap 2"], edited
    assert after_text == (["Cap 1", "Lado A", "Lado B", "Cap 2"], [], "Uno.", app.OFF), after_text
    assert kind == app.ON, kind


def test_window_titles_without_format_tags():
    """Un título en negrita (subtítulo hecho en el editor) sale en la lista sin «<b>», también el guardado así en una
    revisión de antes, y no llega al índice del EPUB; un título «<Interludio>» se queda como está. Un título con un
    enlace o la llamada a una nota de un EPUB (un párrafo unido al título) sale sin «<a href=…>» ni «❮01❯»."""
    from lnc.ventana import app

    B = convert.Block
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", JPEG, [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."),
                                                      B("heading", 2, "<b>La Tienda</b> &amp; más"), B("p", 2, "Dos."),
                                                      B("heading", 3, "&lt;Interludio&gt;"), B("p", 3, "Tres.")],
                                  [0, 2, 4]))
    shown = [window.tree.set(i, "title") for i in ("0", "2", "4")]
    window.fill_tree({"2": [app.ON, "<b>Guardado</b>", ""]})
    saved = window.tree.set("2", "title")
    chapters, _, _ = app._plan(window.book, {"2": [app.ON, "<i>Otro</i>", ""]})
    window.close()
    linked = app._title_text('Templo<a href="notas.xhtml#nt1" id="rf1" epub:type="noteref"><sup>❮01❯</sup></a> y '
                             '<a href="https://ejemplo.com">web</a> <sc>Rey</sc>')
    assert linked == "Templo y web Rey", linked
    assert shown == ["Capítulo 1", "La Tienda & más", "<Interludio>"], shown
    assert saved == "Guardado" and chapters == [(2, "Otro")], (saved, chapters)


def test_window_undo_works_with_focus_on_a_button():
    """Ctrl+Z deshace con el foco en un botón («Editar texto…», «Todos»), no solo en la lista: el estado dice
    «Ctrl+Z para deshacer» tras editar o reemplazar, y el foco se queda en el botón pulsado."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QPushButton

    from lnc.ventana import app

    B = convert.Block
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."),
                                                     B("heading", 2, "Capítulo 2"), B("p", 2, "Dos.")], [0, 2]))
    item = window.tree.get_children()[1]
    window.tree.selection_set(item)
    window.tree.setFocus()
    QTest.keyClick(window.tree, Qt.Key.Key_S)  # capítulo -> subtítulo
    changed = window.tree.set(item, "inc")
    button = next(b for b in window.root.findChildren(QPushButton) if b.text() == "Editar texto…")
    window.root.activateWindow()
    button.setFocus()
    root.update()
    QTest.keyClick(button, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    root.update()
    undone = window.tree.set(item, "inc")
    window.close()
    assert (changed, undone) == (app.OFF, app.ON), (changed, undone)


def test_window_undo_added_page_whose_row_did_not_exist():
    """Ctrl+Z tras «Añadir página» al final, o en un libro sin títulos, quita la página: la fila que estaba
    elegida (la de la página nueva) no existía antes y deshacer no puede volver a elegirla."""
    root, window = visible_window()
    results = []
    for blocks, candidates in (([convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, "Texto.")], [0]),
                               ([convert.Block("p", 1, "Texto sin títulos.")], [])):
        window.show_book(convert.Book("Libro", "", b"", blocks, candidates))
        before = [(b.kind, b.html) for b in window.book.blocks]
        window.insert_page("Nota del traductor", ["Gracias por leer."], first=False)
        root.update()
        window.undo()
        root.update()
        results.append(([(b.kind, b.html) for b in window.book.blocks] == before, window.tree.get_children()))
    window.close()
    assert results == [(True, ("0",)), (True, ())], results


def test_window_lists_scene_breaks():
    """Los separadores de escena del texto salen en la lista («Separador», con su símbolo y página) para
    encontrarlos. No son títulos: las teclas de tipo, renombrar, las mayúsculas y el plan del EPUB no los
    tocan, y «Editar texto…» sobre uno abre la sección que lo contiene."""
    from lnc.ventana import app

    root, window = visible_window()
    blocks = [convert.Block("heading", 1, "CAPÍTULO 1"), convert.Block("p", 1, "Texto."),
              convert.Block("break", 2, "* * *"), convert.Block("p", 2, "Más texto."),
              convert.Block("break", 3, "", image=b"x"), convert.Block("heading", 4, "CAPÍTULO 2"),
              convert.Block("p", 4, "Fin.")]
    doc = pymupdf.open()
    for n in range(1, 5):
        add_page(doc, n, [(72, 100, f"Pagina {n}", 11, "helv")])
    window.pdf = TMP / f"separadores-{time_ns()}.pdf"
    doc.save(window.pdf)
    window.show_book(convert.Book("Libro", "", b"", blocks, [0, 5]))
    root.update()
    rows = [(i, window.tree.set(i, "inc"), window.tree.set(i, "title")) for i in window.tree.get_children()]
    status = window.status.text()
    window.tree.selection_set("2")
    root.update()
    window.shortcut(app.ON)
    window.edit_title("2")
    after_keys = window.tree.set("2", "inc"), window.tree.set("2", "title")
    window.fix_case()
    steps = []
    for start, delta in (("0", 1), ("2", 1), ("2", -1), ("5", -1)):  # ▶ y ◀ del EPUB se saltan los separadores
        window.tree.selection_set(start)
        root.update()
        window.epub_pages = 0
        window.epub_step(delta)
        steps.append(window.tree.selection()[0])
    window.tree.selection_set("2")
    chapters, removed, breaks = app._plan(window.book, window.rows())
    editor = window.edit_text()
    section = (editor.item, *editor.current) if editor else None
    if editor:
        editor.win.done(0)
    window.close()
    assert rows == [("0", "Capítulo", "CAPÍTULO 1"), ("2", "Separador", "* * * · página 2"),
                    ("4", "Separador", "Adorno · página 3"), ("5", "Capítulo", "CAPÍTULO 2")], rows
    assert "subtítulo" not in status and "2 separadores" in status, status
    assert after_keys == ("Separador", "* * * · página 2"), after_keys
    assert [k for k, _ in chapters] == [0, 5] and not removed and not breaks, (chapters, removed, breaks)
    assert section == ("2", 0, 5), section  # la sección del capítulo, abierta en el separador
    assert steps == ["5", "5", "0", "0"], steps


def test_plan_skips_rows_of_edits_not_replayed():
    """Si _replay se para a mitad (la ilustración cambiada ya no es una imagen), las filas de los bloques que añadía
    la edición siguiente no existen: la conversión de carpeta fallaba con IndexError en vez de convertir el tomo."""
    from lnc.ventana import app

    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Uno."),
                                           convert.Block("p", 1, "Dos.")], [0])
    state = {"edits": [["image", 1, "x.png"], [3, 3, "# Cap 2\n\nMás."]],
             "rows": {"0": [app.ON, "Cap 1"], "3": [app.ON, "Cap 2"]}}
    done = app._replay(book, state)
    chapters, removed, breaks = app._plan(book, state["rows"])
    assert done == [] and len(book.blocks) == 3, (done, book.blocks)
    assert chapters == [(0, "Cap 1")] and removed == breaks == [], (chapters, removed, breaks)


def test_reviews_of_others_do_not_open_network_paths():
    """Un .lnepub.json ajeno junto al PDF (heredado de otro tomo de la serie) puede traer rutas de red: con solo
    mirarlas, Windows se conecta y entrega el hash de la contraseña. La fuente propia solo vale local, absoluta y
    .ttf/.otf, y una ilustración cambiada solo desde la carpeta de ilustraciones del programa; ni se mira el disco."""
    import pathlib

    from lnc.ventana import app
    from lnc.util import sidefiles

    unc, looked = r"\\192.168.1.50\s\x.ttf", []
    assert app._font_file(r"C:\Fuentes\Mia.TTF") and app._font_file("C:/Fuentes/mia.otf")
    assert not [p for p in (unc, "//192.168.1.50/s/x.ttf", r"\\?\UNC\srv\s\x.ttf", "mia.ttf", r"C:\x\mia.exe", "")
                if app._font_file(p)]
    assert app._stored_image(sidefiles.SETTINGS.parent / "ilustraciones" / "a.png")
    assert not app._stored_image(sidefiles.SETTINGS.parent / "ilustraciones" / ".." / "a.png")
    assert not app._stored_image(r"\\192.168.1.50\s\x.png") and not app._stored_image(TMP / "a.png")
    is_file, read_bytes = pathlib.Path.is_file, pathlib.Path.read_bytes
    pathlib.Path.is_file = lambda self: looked.append(str(self)) or is_file(self)
    pathlib.Path.read_bytes = lambda self: looked.append(str(self)) or read_bytes(self)
    try:
        written = app._write_options({"font": "x.ttf", "font_file": unc})
        book = convert.Book("Libro", "", b"", [convert.Block("image", 1, image=JPEG)], [])
        done = app._replay(book, {"edits": [["image", 0, r"\\192.168.1.50\s\x.png"]]})
        root, window = visible_window()
        window.apply_state({"font": "x.ttf", "font_file": unc})
        kept = window.font_file_var.get(), window.font_var.get()
        window.close()
    finally:
        pathlib.Path.is_file, pathlib.Path.read_bytes = is_file, read_bytes
    assert written["font"] == "" and book.blocks[0].image == JPEG and done, (written["font"], done)
    assert kept == ("", "Del lector"), kept
    assert not [p for p in looked if "192.168" in p], looked


def test_window_move_section_persists_and_undoes():
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_group_pdf()
    window.show_book(convert.analyze(window.pdf))
    titles = lambda: [window.tree.set(i, "title") for i in window.tree.get_children()]
    before = titles()
    last = window.tree.get_children()[-1]  # Capitulo 2: Final
    window.tree.selection_set(last)
    root.update()
    window.move_selected(-1)
    moved = titles()
    window.close()
    root, window = visible_window()
    window.pdf = TMP / "grupo.pdf"
    window.show_book(convert.analyze(window.pdf))
    reopened = titles()
    window.undo()  # lo recuperado no se deshace
    still = titles()
    window.tree.selection_set(window.tree.get_children()[1])
    window.move_selected(1)
    window.undo()
    undone = titles()
    window.close()
    assert before == ["Capitulo 1: Inicio", "Agradecimientos", "Capitulo 2: Final"], before
    assert moved == ["Capitulo 1: Inicio", "Capitulo 2: Final", "Agradecimientos"], moved
    assert reopened == moved and still == moved and undone == moved, (reopened, still, undone)


def test_window_drag_row_shows_where_it_goes():
    """Arrastrar una fila por su título: no se veía hacia dónde iba. Ahora una línea del color de acento marca
    dónde caerá (delante de la fila bajo el ratón) y se desliza al cambiar de fila; la selección no salta con el
    ratón. Al soltar, la sección se mueve allí y la guía desaparece."""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QMouseEvent
    from PySide6.QtWidgets import QApplication

    root, window = visible_window()
    window.pdf = make_group_pdf()
    window.show_book(convert.analyze(window.pdf))
    root.update()
    tree = window.tree
    titles = lambda: [tree.set(i, "title") for i in tree.get_children()]
    first, last = tree.get_children()[1], tree.get_children()[-1]  # se suelta delante de la segunda fila
    tree.selection_set(last)

    def mouse(kind, iid, dy=0):
        x, y, w, h = tree.bbox(iid, "title")
        pos = QPointF(x + 12, y + h / 2 + dy)
        button = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseMove else Qt.MouseButton.LeftButton
        held = Qt.MouseButton.NoButton if kind == QEvent.Type.MouseButtonRelease else Qt.MouseButton.LeftButton
        QApplication.sendEvent(tree.viewport(), QMouseEvent(kind, pos, tree.viewport().mapToGlobal(pos), button, held,
                                                            Qt.KeyboardModifier.NoModifier))
        root.update()

    mouse(QEvent.Type.MouseButtonPress, last)
    mouse(QEvent.Type.MouseMove, last, -8)
    mouse(QEvent.Type.MouseMove, first)
    QApplication.processEvents()
    import time
    time.sleep(0.3)  # la línea termina de deslizarse
    QApplication.processEvents()
    target, selected = tree.drop_iid, tree.selection()
    top = tree.visualItemRect(tree.rows[first]).top()
    accent = QApplication.palette().color(QApplication.palette().ColorRole.Link)
    shot = tree.viewport().grab().toImage()
    line = min((shot.pixelColor(shot.width() * 3 // 4, y) for y in range(top - 2, top + 3)),
               key=lambda c: abs(c.red() - accent.red()) + abs(c.green() - accent.green()) + abs(c.blue() - accent.blue()))
    mouse(QEvent.Type.MouseButtonRelease, first)
    after, gone = titles(), tree.drop_iid is None and tree.drag_iid is None
    window.close()
    assert target == first and selected == (last,), (target, selected)
    assert abs(line.red() - accent.red()) < 40 and abs(line.blue() - accent.blue()) < 40, (line.name(), accent.name())
    assert after[1] == "Capitulo 2: Final" and gone, (after, gone)


def test_window_keeps_a_copy_of_a_review_that_no_longer_matches():
    """Si el análisis cambia (otra versión del programa), la revisión vieja no se pisa al cerrar: queda en .bak. Los
    datos del libro sí se conservan (Witch 1: el arreglo del análisis apartaba también título, glosario y portada)."""
    import json

    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    for old in TMP.glob(app._review_path(window.pdf).name + "*"):  # de otras pruebas con la misma novela
        old.unlink()
    window.show_book(convert.analyze(window.pdf))
    window.set_kind(first_title(window), app.OFF)
    window.title_var.set("Mi título")
    window.tr_glossary = [["Witch", "Bruja"]]
    window.save_review()
    window.close()
    review = app._review_path(window.pdf)
    state = json.loads(review.read_text(encoding="utf-8"))
    state["blocks"] += 1  # como si otra versión del análisis hubiera dado otros bloques
    review.write_text(json.dumps(state), encoding="utf-8")

    root, window = visible_window()
    window.pdf = TMP / "novela.pdf"
    window.show_book(convert.analyze(window.pdf))
    status = window.status.text()
    kept = window.title_var.get(), window.tr_glossary, window.tree.set(first_title(window), "inc")
    window.close()
    backup = review.with_name(review.name + ".bak")
    assert backup.is_file() and json.loads(backup.read_text(encoding="utf-8")) == state, "se perdió la revisión vieja"
    assert status.startswith("La revisión guardada no coincide") and backup.name in status, status  # delante: no se corta
    assert kept[:2] == ("Mi título", [["Witch", "Bruja"]]) and kept[2] != app.OFF, kept
    review.write_text(json.dumps(state), encoding="utf-8")  # otra revisión que no vale: la copia anterior no se pisa
    root, window = visible_window()
    window.pdf = TMP / "novela.pdf"
    window.show_book(convert.analyze(window.pdf))
    window.close()
    second = review.with_name(review.name + ".2.bak")
    assert json.loads(backup.read_text(encoding="utf-8")) == state and second.is_file(), "se pisó la copia anterior"


def test_window_warns_when_the_review_cannot_be_saved():
    """Si la revisión no se puede escribir (OneDrive la bloquea, carpeta de solo lectura), se avisa y no
    queda un temporal; la revisión anterior sigue entera. Cerrar o abrir otro libro preguntan antes de perderla, y
    un bloqueo breve (OneDrive sincronizando) se reintenta."""
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    review = app._review_path(window.pdf)
    review.unlink(missing_ok=True)
    review.mkdir()  # en su sitio, una carpeta: el reemplazo falla
    asked, original = [], app.messagebox.askyesno
    app.messagebox.askyesno = lambda title, message, **kwargs: asked.append((title, message)) or False
    try:
        saved = window.save_review()
        status = window.status.text()
        window.open_path(str(window.pdf))  # «No»: sigue con este libro, sin analizar otro
        opened = window.done is None and window.book is not None
        closed = window.close()  # «No»: la ventana sigue abierta
    finally:
        app.messagebox.askyesno = original
        review.rmdir()
    replace, tries = app.os.replace, []

    def busy(src, dst):  # OneDrive bloquea el archivo un momento
        tries.append(dst)
        if len(tries) < 3:
            raise PermissionError(13, "El proceso no tiene acceso al archivo")
        replace(src, dst)

    app.os.replace = busy
    try:
        retried = window.save_review()
    finally:
        app.os.replace = replace
    window.close()
    assert saved is False and "No se pudo guardar la revisión" in status, status
    assert not list(TMP.glob("*.json*.tmp")), "quedó un temporal"
    assert [t for t, _ in asked] == ["Abrir", "Cerrar"] and status in asked[1][1], asked
    assert opened and closed is False, (opened, closed)
    assert retried and len(tries) == 3 and review.is_file(), tries


def test_window_versions_compare_and_restore():
    """Como commits de git: se guarda el estado, se compara con lo de ahora (dato, fila y palabras del texto) y
    se restaura sin perder nada: lo de antes de restaurar queda como versión, y se puede volver a ello."""
    from lnc.ventana import app
    from lnc.ventana import versions

    root, window = versioned_window()
    item = first_title(window)
    original_cover = window.book.cover
    assert window.add_version("Primera")
    start, end = window.section_bounds(int(item))
    text = convert.section_text(window.book, start + 1, end)  # sin el título: solo cambia el párrafo
    assert "fin del primer parrafo" in text, text
    window.apply_edit((start + 1, end, text.replace("fin del primer parrafo", "final del primer parrafo")), item)
    window.tree.set(item, "title", "Capítulo uno")
    window.publisher_var.set("Grupo X")
    window.pdf_page = 2
    window.cover_from_page()
    first = versions.load(window.pdf)[0][0]
    segments = window.compare(first["state"], None)
    shown = "".join(t for t, _ in segments)
    assert "Grupo: (vacío) → «Grupo X»" in shown and "Capítulo uno" in shown and "Portada" in shown, shown
    assert ("fin", "old") in segments and ("final", "new") in segments, segments

    assert window.restore_version(0)
    back = (window.tree.set(item, "title"), window.publisher_var.get(), window.cover_choice, window.cover_label.text(),
            window.book.cover == original_cover, "final del primer" in book_text(window), window.history)
    names = [v["name"] for v in versions.load(window.pdf)[0]]
    assert back == ("Capitulo 1: Inicio", "", None, "Portada: la del PDF", True, False, []), back
    assert names == ["Primera", "Antes de restaurar otra versión"], names

    assert window.restore_version(1)  # la alternativa sigue ahí
    again = (window.tree.set(item, "title"), window.publisher_var.get(), window.cover_choice,
             "final del primer" in book_text(window))
    window.close()
    assert again == ("Capítulo uno", "Grupo X", ["page", 2], True), again
    reopened = app._read_review(window.pdf)
    assert reopened and reopened["publisher"] == "Grupo X", "la revisión no quedó con lo restaurado"


def test_window_version_after_each_new_epub():
    """Generar el EPUB deja una versión automática (la publicada); generar otra vez sin cambios no la repite. Cada
    una se añade al zip sin reescribir las anteriores."""
    from lnc.ventana import versions

    root, window = versioned_window()
    rewrite, versions.write = versions.write, None  # añadir una no debe rehacer el zip entero
    try:
        window.saved(str(TMP / "publicado.epub"), [])
        window.saved(str(TMP / "publicado.epub"), ["un aviso"])  # solo cambian los avisos: no es otra versión
        window.publisher_var.set("Grupo Y")
        window.saved(str(TMP / "publicado.epub"), [])
    finally:
        versions.write = rewrite
    saved = versions.load(window.pdf)[0]
    changes = versions.changes(saved[0]["state"], saved[1]["state"])
    window.close()
    assert [(v["name"], v["auto"]) for v in saved] == [("EPUB generado · publicado.epub", True)] * 2, saved
    assert changes == "1 dato", changes


def test_window_versions_empty_delete_looks_disabled():
    """Versiones sin ninguna: «Borrar» está desactivado y se ve gris como «Restaurar»; el rojo de #warn pesaba
    más que :disabled y parecía activo."""
    from PySide6.QtWidgets import QApplication

    from lnc.qt import theme

    root, window = versioned_window()
    window.versions()
    parts = window.versions_window.parts
    enabled = (parts["delete"].isEnabled(), parts["restore"].isEnabled())
    window.close()
    qss = QApplication.instance().styleSheet()
    rule = re.search(r"QPushButton#warn:disabled[^{]*\{([^}]*)\}", qss)
    assert enabled == (False, False), enabled
    assert rule and theme.colors(False)["hint"] in rule.group(1), rule
    assert qss.index("QPushButton#warn:disabled") > qss.index("QPushButton#warn {"), "la regla gris va detrás"


def test_window_versions_dialog_saves_renames_and_deletes():
    from lnc.ventana import app
    from lnc.qt import qtk
    from lnc.ventana import versions

    root, window = versioned_window()
    window.versions()
    win = window.versions_window
    parts = win.parts
    parts["name"].setText("Antes de corregir")
    parts["save"].click()
    window.publisher_var.set("Grupo Z")
    parts["name"].setText("Con grupo")
    parts["save"].click()
    rows = [parts["table"].set(i, "name") for i in parts["table"].get_children()]
    parts["table"].selection_set("0")
    compared = parts["box"].toPlainText()
    orig_ask = qtk.ask_line
    qtk.ask_line = lambda *a, **kw: "Sin grupo"
    try:
        parts["rename"].click()
    finally:
        qtk.ask_line = orig_ask
    original = app.messagebox.askyesno
    app.messagebox.askyesno = lambda *args, **kwargs: True
    try:
        parts["table"].selection_set("1")
        parts["delete"].click()
    finally:
        app.messagebox.askyesno = original
    names = [v["name"] for v in versions.load(window.pdf)[0]]
    title = win.windowTitle()
    window.close()
    assert rows == ["Con grupo", "Antes de corregir"], rows  # la más nueva arriba, como git log
    assert "«Grupo Z»" in compared, compared
    assert names == ["Sin grupo"] and title == "Versiones", (names, title)


def test_damaged_versions_file_is_set_aside():
    """Un zip de versiones roto no se pisa: se aparta en .bak y se empieza otro."""
    from lnc.ventana import versions

    root, window = versioned_window()
    path = versions.path(window.pdf)
    path.write_bytes(b"no es un zip")
    assert window.add_version("Nueva")
    status = window.status.text()
    saved = versions.load(window.pdf)[0]
    window.close()
    backup = path.with_name(path.name + ".bak")
    assert backup.read_bytes() == b"no es un zip" and backup.name in status, status
    assert [v["name"] for v in saved] == ["Nueva"], saved
    path.write_bytes(b"otro roto")  # el segundo .bak no pisa el primero
    assert versions.load(window.pdf)[1].name == path.name + ".2.bak" and backup.read_bytes() == b"no es un zip"


def test_appending_a_version_never_breaks_the_saved_ones():
    """Añadir una versión escribe sobre una copia: si se corta a medias, el zip de antes sigue entero."""
    from lnc.ventana import versions

    pdf = TMP / "versiones-cortadas.pdf"
    pdf.write_bytes(b"%PDF")
    versions.path(pdf).unlink(missing_ok=True)
    versions.append(pdf, {"name": "Una", "state": {}})
    versions.append(pdf, {"name": "Dos", "state": {}})
    before = versions.path(pdf).read_bytes()
    saved = versions.os.replace
    versions.os.replace = lambda *a: (_ for _ in ()).throw(OSError("corte"))
    try:
        versions.append(pdf, {"name": "Tres", "state": {}})
        raise AssertionError("debía fallar")
    except OSError:
        pass
    finally:
        versions.os.replace = saved
    assert versions.path(pdf).read_bytes() == before
    assert not list(versions.path(pdf).parent.glob(versions.path(pdf).name + "*.tmp"))
    assert [v["name"] for v in versions.load(pdf)[0]] == ["Una", "Dos"]


def test_version_of_another_analysis_is_not_restored():
    """Una versión con otros bloques (otro PDF u otra forma de leerlo) se compara, pero no se aplica."""
    from lnc.ventana import app
    from lnc.ventana import versions

    root, window = versioned_window()
    window.add_version("Vieja")
    saved = versions.load(window.pdf)[0]
    saved[0]["state"]["blocks"] += 1
    versions.write(window.pdf, saved)
    window.publisher_var.set("Grupo X")
    errors = []
    original = app.messagebox.showerror
    app.messagebox.showerror = lambda title, message, **kwargs: errors.append(message)
    try:
        restored = window.restore_version(0)
    finally:
        app.messagebox.showerror = original
    shown = "".join(t for t, _ in window.compare(saved[0]["state"], None))
    publisher = window.publisher_var.get()
    window.close()
    assert restored is False and publisher == "Grupo X" and "otro análisis" in errors[0], (restored, errors)
    assert "No se compara el texto" in shown and "Grupo X" in shown, shown


def test_epub_next_to_its_pdf_has_its_own_review():
    """«Libro.epub», el generado de «Libro.pdf», usaba «Libro.lnepub.json», la revisión del PDF: al abrirlo se
    apartaba a .bak y al volver al PDF se perdía lo revisado. El de un EPUB lleva su extensión; uno de antes, sin
    ella, sigue valiendo si no hay un PDF del mismo nombre."""
    from lnc.ventana import app
    from lnc.util import sidefiles
    from lnc.ventana import versions
    folder = TMP / "revision-propia"
    folder.mkdir()
    pdf, epub = folder / "Libro.pdf", folder / "Libro.epub"
    pdf.write_bytes(b"%PDF")
    epub.write_bytes(b"PK")
    assert app._review_path(pdf).name == "Libro.lnepub.json"
    assert app._review_path(epub).name == "Libro.epub.lnepub.json"
    assert sidefiles.draft_path(epub).name == "Libro.epub.lnepub.borrador.json"
    alone = folder / "Solo.epub"
    alone.write_bytes(b"PK")
    (folder / "Solo.lnepub.json").write_text("{}", encoding="utf-8")
    assert app._review_path(alone).name == "Solo.lnepub.json"  # la de antes, sin perderla
    assert versions.path(alone).name == "Solo.lnepub.versiones.zip"


def test_review_that_cannot_be_moved_aside_is_copied():
    """OneDrive o el antivirus tienen abierta una revisión que ya no vale: no se puede apartar con un renombrado, así
    que se copia en .bak antes de que la ventana escriba encima (antes, None y la revisión vieja se perdía)."""
    from lnc.ventana.app import review as review_module

    pdf = TMP / f"bloqueada-{time_ns()}.pdf"
    path = review_module._review_path(pdf)
    path.write_text('{"edits": []}', encoding="utf-8")
    real = review_module.os.replace

    def locked(src, dst):
        raise PermissionError(13, "El archivo está en uso")
    review_module.os.replace = locked
    try:
        backup = review_module._set_aside(pdf)
    finally:
        review_module.os.replace = real
    none = review_module._set_aside(TMP / f"sin-revision-{time_ns()}.pdf")
    assert backup and backup.read_text(encoding="utf-8") == '{"edits": []}', backup
    assert none is None


def test_review_with_an_edit_that_no_longer_fits_keeps_a_copy():
    """Un cambio de la revisión que ya no encaja en el libro (el .json se tocó a mano) corta la lista al volver a
    aplicarla: el siguiente guardado perdía los cambios de después. La revisión entera queda en .bak."""
    import json

    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    review = app._review_path(window.pdf)
    for old in TMP.glob(review.name + "*"):
        old.unlink()
    window.show_book(convert.analyze(window.pdf))
    window.save_review()
    window.close()
    state = json.loads(review.read_text(encoding="utf-8"))
    state["edits"] = [[10 ** 6, 10 ** 6, "No encaja"], [0, 0, "Tampoco se aplica"]]
    review.write_text(json.dumps(state), encoding="utf-8")
    root, window = visible_window()
    window.pdf = TMP / "novela.pdf"
    window.show_book(convert.analyze(window.pdf))
    window.show_book(convert.analyze(window.pdf))  # abrirlo otra vez sin cambios: no otra copia igual
    window.close()
    backup = review.with_name(review.name + ".bak")
    assert backup.is_file() and json.loads(backup.read_text(encoding="utf-8"))["edits"] == state["edits"]
    assert not review.with_name(review.name + ".2.bak").exists()
