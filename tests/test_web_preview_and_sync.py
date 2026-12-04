import json
import re
import zipfile
import pymupdf
from lnc.motor import convert

from tests.helpers import (
    SIGIL_PAGE,
    add_page,
    editor_dump,
    editor_on,
    jpeg,
    js,
    kadokawa_epub,
    sigil_epub,
    time_ns,
    visible_window,
    wait_for,
    web_editor,
    with_chromium,
)

TMP = None


def test_web_preview_paginates_with_the_whole_css():
    """Chromium dibuja la sección con todo el CSS del libro, también lo que la hoja del editor no sabe (p + p), con
    su fuente incrustada, seguida y con barra de desplazamiento (una página: lo que cabe en la vista); go() baja una
    página, find_page encuentra la de un texto y el modo oscuro aclara la letra. Sin pantalla no hay píxeles: se mira
    el DOM."""
    from lnc.qt import qtk
    with with_chromium() as webview:
        qtk.app()
        assert webview.available()
        data = sigil_epub(TMP / "Sigil - Volumen 14.epub").read_bytes()
        view = webview.EpubView()
        view.resize(300, 400)
        view.show()
        paged = []
        view.paged.connect(paged.append)
        view.show_file(data, "OEBPS/Text/capitulo01.xhtml", (180, 240))
        assert wait_for(lambda: paged), "Chromium no cargó la sección"
        family = js(view, "getComputedStyle(document.querySelector('h1')).fontFamily")
        indents = json.loads(js(view, "JSON.stringify(Array.from(document.querySelectorAll('section > p')).slice(0,2)"
                                      ".map(p => getComputedStyle(p).textIndent))") or "[]")
        columns = js(view, "getComputedStyle(document.body).columnWidth")
        view.go(1)
        left = js(view, "Math.round(document.scrollingElement.scrollTop / window.innerHeight)")
        found = []
        view.find_page("Cuarto.", found.append)
        wait_for(lambda: found)
        paged.clear()
        view.show_file(data, "OEBPS/Text/capitulo01.xhtml", (180, 240), dark=True)
        wait_for(lambda: paged)
        color = js(view, "getComputedStyle(document.body).color")
        view.close()
    assert "Lucida" in family, family
    assert indents[0] == "0px" and indents[1] != "0px", indents  # p + p, que la hoja no aplica
    assert columns == "auto" and paged[0] >= 1, (columns, paged)  # sin columnas: seguido
    assert left == (1 if view.pages > 1 else 0), (left, view.pages)
    assert found and 0 <= found[0] < view.pages, found
    assert color == "rgb(236, 236, 236)", color  # la letra clara del tema oscuro


def test_editor_epub_tab_follows_what_is_written():
    """En el editor, la pestaña «EPUB» del panel dibuja el capítulo como saldrá, con lo escrito y sin guardar."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    with with_chromium():
        src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = window.book.candidates[2]
            window.tree.selection_set(str(k))
            window.settings["editor_web"] = False  # se escribe en la hoja de Qt
            ed = app.TextEditor(window, str(k), *window.section_bounds(k))
            ed.side_tabs.setCurrentIndex(1)
            assert wait_for(lambda: ed.side_web.pages > 0), "la pestaña EPUB no cargó"
            cursor = ed.sheet.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            cursor.insertText(" Final escrito ahora.")
            found = wait_for(lambda: (js(ed.side_web, "document.body.innerText.indexOf('Final escrito ahora')")
                                      or -1) >= 0)
            # la llamada a nota sale como nota emergente (su archivo de notas va en la vista previa), sin salir de la página
            js(ed.side_web, "(function(){var a=document.querySelector('a[href*=\"#nt1\"]');"
                            "if(a)a.click();return !!a;})()")
            note = wait_for(lambda: "nota" in (js(ed.side_web, "(function(){var n=document.getElementById('lnc-note');"
                                                               "return n?n.textContent:'';})()") or "").lower(), 15)
            stayed = ed.side_web.url().path().endswith("capitulo01.xhtml")
            ed.side_tabs.setCurrentIndex(0)
            back = (ed.scroll.isVisible() or not ed.side_web.isVisible())
            ed.win.done(0)
        finally:
            window.close()
    assert found and back, (found, back)
    assert note and stayed, (note, stayed)


def test_editor_epub_tab_marks_every_paragraph_and_pages_into_next_chapter():
    """Pestaña «EPUB» del editor: el recuadro del párrafo del cursor sale en todos, también en el título de dos líneas
    (<br/>), en uno con nota, en «— ¡...!» (sin letras, y la tipografía lo cambia), en el separador «※ ・ ※» y en la
    ilustración. Un clic en la ilustración o en el separador lleva la hoja a él. Pasar página al final del capítulo
    abre el siguiente, y hacia atrás al principio, el anterior por su final."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    marked = "window.lncMarked ? window.lncMarked.textContent.replace(/\\s+/g, ' ').trim() || window.lncMarked.tagName : ''"
    with with_chromium():
        src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            window.settings["editor_web"] = False
            ed = app.TextEditor(window, str(k), *window.section_bounds(k))
            first = ed.current
            ed.side_tabs.setCurrentIndex(1)
            assert wait_for(lambda: ed.side_web.pages > 0), "la pestaña EPUB no cargó"
            stamped = js(ed.side_web, "document.querySelectorAll('[data-lnc]').length")  # sellada también
            missing = []
            for b in list(ed.blocks()):
                if not b.text().strip():
                    continue
                js(ed.side_web, "window.lncMarked && (window.lncMarked.style.outline = ''); window.lncMarked = null")
                ed.sheet.setTextCursor(QTextCursor(b))
                ed.mark_epub()
                if not wait_for(lambda: js(ed.side_web, marked), 5):
                    missing.append(b.text() + " ".join(editor_objects(b)))
            # clic en la ilustración y en el separador de la pestaña: la hoja va a ellos
            ed.sheet.setTextCursor(QTextCursor(ed.sheet.document().firstBlock()))
            js(ed.side_web, "document.querySelector('img').click()")
            picked = wait_for(lambda: "Ilustración" in " ".join(editor_objects(ed.sheet.textCursor().block())), 5)
            js(ed.side_web, "Array.from(document.querySelectorAll('p')).find(p => p.textContent.includes('※')).click()")
            symbol = wait_for(lambda: "Separador" in " ".join(editor_objects(ed.sheet.textCursor().block())), 5)
            # al final del capítulo, «Página siguiente» abre el siguiente; al principio, «anterior» vuelve por el final
            bar = ed.side_web.bar
            bar.setValue(bar.maximum())
            loads = ed.side_web.loads
            ed.step_page(1)
            ahead = ed.current
            wait_for(lambda: ed.side_web.loads > loads, 10)  # hasta que carga, los clics de más no saltan otro
            ed.side_web.bar.setValue(0)
            ed.step_page(-1)
            back = ed.current
            at_end = ed.sheet.textCursor().block() == ed.sheet.document().lastBlock()
            ed.win.done(0)
        finally:
            window.close()
    assert stamped, "la vista de un EPUB de entrada no lleva las líneas (data-lnc)"
    assert not missing, missing
    assert picked and symbol, (picked, symbol)
    assert ahead != first and back == first and at_end, (first, ahead, back, at_end)


def test_editor_epub_tab_follows_the_cursor_line_by_line_in_a_pdf_book():
    """Pestaña «EPUB» con un libro de PDF: el recuadro sale siempre en el elemento del párrafo del cursor, sellado
    con su línea (data-lnc), y un clic en un elemento lleva la hoja a su párrafo. Un separador dibujado que sale
    como texto («* * *», la opción por defecto) recuadraba la ilustración de después; también párrafos repetidos,
    japonés, sin letras («—…») y un título."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    picture = jpeg(60, 80)
    blocks = [convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, "Primero."),
              convert.Block("break", 1, "", image=jpeg(40, 10)), convert.Block("p", 1, "Repetido."),
              convert.Block("p", 1, "Repetido."), convert.Block("p", 2, "—…"),
              convert.Block("image", 2, image=picture), convert.Block("p", 2, "「まさか……」と<ruby>彼<rt>かれ</rt></ruby>は言った。"),
              convert.Block("heading", 2, "Un subtítulo"), convert.Block("break", 2, "* * *"),
              convert.Block("p", 2, "Último.")]
    with with_chromium():
        root, window, ed = editor_on(blocks, [0])
        try:
            ed.side_tabs.setCurrentIndex(1)
            assert wait_for(lambda: ed.side_web.pages > 0), "la pestaña EPUB no cargó"
            starts = ed.line_starts()
            wrong, unclicked = [], []
            for b in list(ed.blocks()):
                start, count = starts[b.blockNumber()]
                if not count:
                    continue
                js(ed.side_web, "window.lncMarked && (window.lncMarked.style.outline = ''); window.lncMarked = null")
                ed.sheet.setTextCursor(QTextCursor(b))
                ed.mark_epub()
                wait_for(lambda: js(ed.side_web, "window.lncMarked ? 1 : 0"), 5)
                got = js(ed.side_web, "window.lncMarked ? window.lncMarked.getAttribute('data-lnc') + ' ' + "
                                      "window.lncMarked.tagName : ''")
                if not got or got.split()[0] != str(start):
                    wrong.append((b.text() or " ".join(editor_objects(b)), start, got))
            for b in list(ed.blocks()):
                start, count = starts[b.blockNumber()]
                if not count:
                    continue
                ed.sheet.setTextCursor(QTextCursor(ed.sheet.document().lastBlock() if b.blockNumber() == 0
                                                   else ed.sheet.document().firstBlock()))
                js(ed.side_web, f"document.querySelector('[data-lnc=\"{start}\"]').click()")
                if not wait_for(lambda: ed.sheet.textCursor().blockNumber() == b.blockNumber(), 5):
                    unclicked.append((b.text() or " ".join(editor_objects(b)), ed.sheet.textCursor().blockNumber()))
            ed.win.done(0)
        finally:
            window.close()
    assert not wrong, wrong
    assert not unclicked, unclicked


def test_editor_epub_separator_plain_and_boxed_in_original():
    """Separador «<b>※ ・ ※ ・ ※</b>» de un EPUB: en la hoja, sin etiquetas; en el panel del original, recuadrado y con
    «・» dibujado (MuPDF lo dejaba en un cuadro con la letra latina: la vista lleva «·»)."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
    root, window = visible_window()
    try:
        window.pdf = src
        window.show_book(convert.analyze(src))
        k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
        window.settings["editor_web"] = False
        ed = app.TextEditor(window, str(k), *window.section_bounds(k))
        texts = [v for v in ed.pictures(*ed.current).values() if isinstance(v, str)]
        block = next(b for b in ed.blocks() if "Separador" in " ".join(editor_objects(b)))
        ed.sheet.setTextCursor(QTextCursor(block))
        root.update()
        ed.draw_source()
        box, page = ed.box, window.pdf_doc[ed.page].get_text()
        ed.win.done(0)
    finally:
        window.close()
    assert texts == ["※ ・ ※ ・ ※"], texts
    assert "※ · ※ · ※" in page and "�" not in page, page
    assert box is not None, box


def test_editor_changes_inline_in_epub_tab_and_web_sheet():
    """«Mostrar cambios» en Chromium: quitado «Segundo» y puesto «Primer», la hoja web enseña lo quitado tachado en
    su sitio y lo puesto subrayado; la pestaña EPUB no (es como saldrá el libro). En la hoja web lo quitado no es
    texto: escribir y deshacer (Ctrl+Z de Chromium) dejan el párrafo como estaba, y lo que vuelve a la hoja no lleva
    sus marcas. Un párrafo nuevo con Intro sale entero como puesto, sin tachar el de arriba."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    dels = "Array.from(document.querySelectorAll('.lnc-del')).map(e => e.getAttribute('data-del')).join('|')"
    added = "Array.from(CSS.highlights.get('lnc-change') || []).map(r => r.toString()).join('|')"
    with with_chromium():
        src = sigil_epub(TMP / "Sigil cambios.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            window.settings["editor_web"] = False
            ed = app.TextEditor(window, str(k), *window.section_bounds(k))
            block = next(b for b in ed.blocks() if b.text().startswith("Segundo"))
            c = QTextCursor(block)
            c.movePosition(QTextCursor.MoveOperation.EndOfWord, QTextCursor.MoveMode.KeepAnchor)
            c.insertText("Primer")
            ed.show_changes_action.setChecked(True)
            ed.side_tabs.setCurrentIndex(1)
            wait_for(lambda: ed.side_web.pages > 0, 15)
            epub_clean = not js(ed.side_web, dels) and not js(ed.side_web, added)
            ed.side_tabs.setCurrentIndex(2)
            ed.activate_web()
            wait_for(lambda: ed.web_on and ed.web.loaded)
            web_del = wait_for(lambda: "Segundo" in (js(ed.web, dels) or ""), 15)
            web_add = "Primer" in (js(ed.web, added) or "")
            plain = js(ed.web, "Array.from(document.querySelectorAll('#lnc-sheet p')).find(p => p.textContent"
                               ".startsWith('Primer')).textContent")
            # escribir y deshacer en Chromium con las marcas puestas
            js(ed.web, "(function(){var p=Array.from(document.querySelectorAll('#lnc-sheet p')).find(e=>e.textContent"
                       ".startsWith('Primer'));var r=document.createRange();r.selectNodeContents(p);r.collapse(false);"
                       "var s=getSelection();s.removeAllRanges();s.addRange(r);document.execCommand('insertText',false,"
                       "' X');return true;})()")
            wait_for(lambda: "Segundo" in (js(ed.web, dels) or ""), 5)  # repintado tras escribir
            js(ed.web, "lnc.undo(false)")
            undone = js(ed.web, "Array.from(document.querySelectorAll('#lnc-sheet p')).find(p => p.textContent"
                                ".startsWith('Primer')).textContent")
            dumped = js(ed.web, "lnc.dump()")
            js(ed.web, "(function(){var p=Array.from(document.querySelectorAll('#lnc-sheet p')).find(e=>e.textContent"
                       ".startsWith('Primer'));var r=document.createRange();r.selectNodeContents(p);r.collapse(false);"
                       "var s=getSelection();s.removeAllRanges();s.addRange(r);document.execCommand('insertParagraph');"
                       "document.execCommand('insertText',false,'Nuevo.');return true;})()")
            fresh = wait_for(lambda: "Nuevo." in (js(ed.web, added) or ""), 5)
            only_segundo = js(ed.web, dels)
            ed.win.done(0)
        finally:
            window.close()
    assert epub_clean
    assert fresh and only_segundo == "Segundo", (fresh, only_segundo)
    assert web_del and web_add and plain == "Primer párrafo & más.", (web_del, web_add, plain)
    assert undone == "Primer párrafo & más." and "lnc-del" not in dumped, (undone, dumped[:300])


def test_editor_views_follow_typing_without_reloading():
    """Lo escrito en la hoja sale al momento en la hoja web y en la pestaña EPUB, sin recargar la página (tardaba
    segundos y volvía arriba): solo cambia su párrafo. Un párrafo nuevo (Intro) también llega a la hoja web sin
    recargar; la pestaña EPUB lo rehace al parar."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    with with_chromium():
        src = sigil_epub(TMP / "Sigil en vivo.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            window.settings["editor_web"] = False
            ed = app.TextEditor(window, str(k), *window.section_bounds(k))
            ed.side_tabs.setCurrentIndex(2)  # hoja web, solo mirando
            assert wait_for(lambda: ed.web.loaded), "la hoja web no cargó"
            js(ed.web, "window.lncSame = 1")
            block = next(b for b in ed.blocks() if b.text().startswith("Segundo"))
            c = QTextCursor(block)
            c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            ed.sheet.setTextCursor(c)
            c.insertText(" Vivo")
            web_text = wait_for(lambda: "Segundo párrafo & más. Vivo" in (js(ed.web, "document.getElementById("
                                                                             "'lnc-sheet').textContent") or ""), 3)
            c.insertBlock()
            c.insertText("Párrafo nuevo")
            web_new = wait_for(lambda: js(ed.web, "Array.from(document.querySelectorAll('#lnc-sheet p')).some(p => "
                                                  "p.textContent === 'Párrafo nuevo')"), 3)
            web_same = js(ed.web, "window.lncSame") == 1
            ed.side_tabs.setCurrentIndex(1)  # pestaña EPUB
            assert wait_for(lambda: ed.side_web.pages > 0 and ed.epub_lines is not None, 15), "la pestaña EPUB no cargó"
            wait_for(lambda: "web" not in ed.pending, 5)
            js(ed.side_web, "window.lncSame = 1")
            c = QTextCursor(next(b for b in ed.blocks() if b.text().startswith("Tercero")))
            c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            c.insertText(" ahora")
            epub_text = wait_for(lambda: "Tercero. ahora" in (js(ed.side_web, "document.body.textContent") or ""), 3)
            epub_same = js(ed.side_web, "window.lncSame") == 1
            no_rebuild = "web" not in ed.pending  # todo puesto: no hace falta rehacer el capítulo
            ed.win.done(0)
        finally:
            window.close()
    assert web_text and web_new and web_same, (web_text, web_new, web_same)
    assert epub_text and epub_same and no_rebuild, (epub_text, epub_same, no_rebuild)


def test_websheet_click_on_picture_or_separator_moves_the_cursor():
    """Hoja web: un clic en la ilustración o en el separador (no se escribe en ellos) los hace el párrafo de ahora: la
    banda va a ellos y la hoja de Qt (con ella el original y la pestaña EPUB) también."""
    with with_chromium():
        src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            ed = web_editor(window, k)
            found = {}
            for kind, css in (("Ilustración", "figure.lnc-obj"), ("Separador", "p.lnc-break")):
                js(ed.web, f"document.querySelector('{css}').dispatchEvent(new MouseEvent('mousedown', {{bubbles: true}}))")
                found[kind] = wait_for(lambda: kind in " ".join(editor_objects(ed.sheet.textCursor().block())), 8)
                found[kind + " banda"] = js(ed.web, f"lnc.hereAt === Array.prototype.indexOf.call("
                                                    f"document.getElementById('lnc-sheet').children, "
                                                    f"document.querySelector('{css}'))")
            ed.win.done(0)
        finally:
            window.close()
    assert all(found.values()), found


def test_websheet_new_page_keeps_the_editor_open():
    """«Página nueva…» con el cursor en la hoja web: el editor no se cierra y se abre otro; el mismo pasa a la página
    nueva, y la hoja web la enseña."""
    with with_chromium():
        src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            ed = web_editor(window, k)
            ed.new_page()
            dialog = window.page_window
            dialog.parts["title"].setText("Nota del traductor")
            dialog.parts["body"].setPlainText("Gracias por leer.")
            dialog.parts["save"]()
            same = wait_for(lambda: window.text_editor is ed and "Nota del traductor" in ed.win.windowTitle(), 10)
            shown = wait_for(lambda: ed.web.loaded and "Gracias por leer." in (
                js(ed.web, "document.getElementById('lnc-sheet').innerText") or ""), 15)
            alive = not ed.closed and ed.win.isVisible()
            ed.win.done(0)
        finally:
            window.close()
    assert same and alive, (same, alive)
    assert shown


def test_websheet_page_label_is_not_the_pdf_one():
    """Con la pestaña «Hoja web», volver a dibujar el original (zoom, «Vistas en oscuro») no pone en la barra del
    panel «Página 7 de 406» del PDF: la etiqueta es de la pestaña a la vista. Con el tema oscuro, la hoja web
    también sale oscura (era blanca al lado de la hoja oscura)."""
    with with_chromium():
        src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            window.theme_var.set("Oscuro")
            window.apply_theme()
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            ed = web_editor(window, k)
            before = ed.page_label.text()
            ed.set_side_dark(True)
            ed.set_side_dark(False)
            ed.redraw()
            after, dark = ed.page_label.text(), ed.web.dark
            ed.win.done(0)
        finally:
            window.close()
    assert "del PDF" not in after and not re.search(r"de \d{3}", after) and after == before, (before, after)
    assert dark, "la hoja web, clara con el tema oscuro"


def editor_objects(block):
    from lnc.editor import editor
    return editor.objects_of(block)


def test_note_html_takes_the_note_without_its_backlink():
    """La nota emergente de la vista del EPUB: lo de dentro del elemento con su id (con sus anidados), sin la flecha
    de vuelta a la llamada."""
    from lnc.editor import webview
    xhtml = ('<ol><li id="nt9"><p><a href="c.xhtml#rf9" role="doc-backlink"><sup>9</sup></a> Una <i>nota</i>.</p>'
             '<li id="x"><p>anidada</p></li></li><li id="nt10"><p>Otra.</p></li></ol>')
    assert webview.note_html(xhtml, "nt9") == '<p> Una <i>nota</i>.</p><li id="x"><p>anidada</p></li>',         webview.note_html(xhtml, "nt9")
    assert webview.note_html(xhtml, "nt10") == "<p>Otra.</p>" and webview.note_html(xhtml, "zz") == ""


def test_epub_view_late_answer_after_closing():
    """La respuesta de Chromium a la vista EPUB llegaba con el editor ya cerrado: «Algo falló» (Internal C++ object
    (EpubView) already deleted, en _paged). Con la vista borrada, no se hace nada."""
    with with_chromium():
        import shiboken6

        from lnc.editor import webview
        root, window = visible_window()
        try:
            view = webview.EpubView()
            paged, unveil = webview._alive(view, view._paged), webview._alive(view, lambda _: view.unveil())
            shiboken6.delete(view)
            paged(3)
            unveil(None)
        finally:
            window.close()


def test_editor_original_panel_finds_epub_paragraph_page():
    """Un EPUB: cada párrafo solo sabe la primera página de su archivo, y un capítulo largo ocupa varias. El panel
    del original va a la página en la que está el párrafo y lo recuadra, la barra de estado la dice, y un clic en
    una línea de esa página lleva la hoja a su párrafo."""
    from lnc.ventana import app
    from PySide6.QtCore import QPoint
    src = sigil_epub(TMP / "Sigil corto.epub")
    out = TMP / "Sigil largo.epub"
    body = '<section epub:type="chapter">\n  <h1>Capítulo 1: El Templo</h1>\n' + "".join(
        f"  <p>Párrafo número {n} con bastante texto de relleno para que el capítulo ocupe varias páginas.</p>\n"
        for n in range(1, 121)) + "</section>"
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(out, "w") as b:
        for info in a.infolist():
            data = a.read(info)
            if info.filename.endswith("capitulo01.xhtml"):
                data = SIGIL_PAGE.format(title="Capítulo 1: El Templo", body=body).encode()
            b.writestr(info, data)
    root, window = visible_window()
    try:
        window.pdf = out
        window.show_book(convert.analyze(out))
        blocks = window.book.blocks
        k = next(n for n, b in enumerate(blocks) if b.html.startswith("Párrafo número 100 "))
        other = next(n for n, b in enumerate(blocks) if b.html.startswith("Párrafo número 3 "))
        head = next(c for c in window.book.candidates if c < k and blocks[c].page == blocks[k].page)
        window.tree.selection_set(str(head))
        ed = app.TextEditor(window, str(head), *window.section_bounds(head))
        ed.go_block(k)
        page, box = ed.page, ed.box
        found = "número 100" in window.pdf_doc[page].get_text() if box else False
        status = ed.status.text()
        ed.step_page(1)  # ▶: la página siguiente del capítulo, no el capítulo siguiente
        stepped = (ed.current == window.section_bounds(head), ed.page)
        ed.step_page(-1)
        back = ed.page
        ed.go_block(other)
        center = QPoint(round((box.x0 + 30) * ed.page_zoom), round((box.y0 + 5) * ed.page_zoom))  # su primera línea
        ed.show_page(page)  # el panel en la página del párrafo 100, como al pasar de página
        ed.pick_source(center)
        picked = editor_source(ed)
        ed.win.done(0)
    finally:
        window.close()
    assert page > blocks[k].page - 1 and found, (page, blocks[k].page, box)
    assert status.startswith(f"Página {page + 1} del original"), status
    assert picked == k, (picked, k)
    assert stepped == (True, page + 1) and back == page, (stepped, back, page)


def test_websheet_shows_removed_paragraphs_and_format_changes():
    """La hoja web enseña lo quitado entero (en su línea, encima del que lo seguía) y una palabra puesta en cursiva,
    como la hoja: antes solo marcaba el texto cambiado dentro de un párrafo. Dos párrafos unidos no salen con el
    texto del segundo como nuevo."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    with with_chromium():
        root, window = visible_window()
        doc = pymupdf.open()
        add_page(doc, 1, [(72, 100, "Pagina", 11, "helv")])
        window.pdf = TMP / f"web-quitado-{time_ns()}.pdf"
        doc.save(window.pdf)
        window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno dos."),
                                                         B("p", 1, "Tres cuatro."), B("p", 1, "El gato negro."),
                                                         B("p", 1, "Seis."), B("p", 1, "Siete.")], [0]))
        window.settings["editor_web"] = True
        ed = app.TextEditor(window, "0", *window.section_bounds(0))
        try:
            assert wait_for(lambda: ed.web.loaded), "la hoja web no cargó"
            ed.show_changes_action.setChecked(True)
            sheet = ed.sheet
            c = QTextCursor(sheet.document().findBlockByNumber(1))
            c.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
            c.removeSelectedText()
            block = sheet.document().findBlockByNumber(2)
            c = QTextCursor(block)
            c.setPosition(block.position() + 3)
            c.setPosition(block.position() + 7, QTextCursor.MoveMode.KeepAnchor)
            sheet.setTextCursor(c)
            sheet.toggle_italic()
            QTextCursor(sheet.document().findBlockByNumber(4)).deletePreviousChar()  # «Seis.» y «Siete.», unidos
            above = "(function(){var e=document.querySelector('[data-lnc-above]');return e?e.getAttribute(" \
                    "'data-lnc-above')+'|'+e.textContent:'';})()"
            shown = wait_for(lambda: js(ed.web, above) == "Uno dos.|Tres cuatro.")
            changed = "(function(){var h=CSS.highlights.get('lnc-change');var o=[];if(h)h.forEach(function(r)" \
                      "{o.push(r.toString());});return o.join('|');})()"
            italic = wait_for(lambda: "gato" in js(ed.web, changed).split("|"))
            got = js(ed.web, above), js(ed.web, changed)
        finally:
            ed.win.done(0)
            window.close()
        assert shown and italic, got
        assert "Siete." not in got[1].split("|"), got  # unido: su texto no es nuevo (solo la unión, como en la hoja)


def test_websheet_shows_deleted_and_added_pictures_as_images():
    """La hoja web enseña la ilustración quitada con su imagen (en el CSS de lo quitado), no «[Ilustración]», y
    recuadra de verde la puesta, como la hoja."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 80), False)
    pix.clear_with(90)
    with with_chromium():
        root, window = visible_window()
        doc = pymupdf.open()
        add_page(doc, 1, [(72, 100, "Pagina", 11, "helv")])
        window.pdf = TMP / f"web-ilustracion-{time_ns()}.pdf"
        doc.save(window.pdf)
        window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."),
                                                         B("image", 1, image=pix.tobytes("png")), B("p", 1, "Dos."),
                                                         B("p", 1, "Tres.")], [0]))
        window.settings["editor_web"] = True
        ed = app.TextEditor(window, "0", *window.section_bounds(0))
        try:
            assert wait_for(lambda: ed.web.loaded), "la hoja web no cargó"
            ed.show_changes_action.setChecked(True)
            sheet = ed.sheet
            c = QTextCursor(sheet.document().findBlockByNumber(1))  # «Uno.» y la ilustración: texto e imagen
            c.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
            c.movePosition(QTextCursor.MoveOperation.NextBlock, QTextCursor.MoveMode.KeepAnchor)
            c.removeSelectedText()
            sheet.setTextCursor(QTextCursor(sheet.document().lastBlock()))
            sheet.insert_picture(pix.tobytes("jpg"))
            # la regla de la imagen gana a la del texto sin depender del orden de los <style>
            probe = "(function(){var r=document.getElementById('lnc-gone');return (r&&r.textContent.indexOf(" \
                    "'[data-lnc-above][data-lnc-ga=')>=0&&r.textContent.indexOf('data:image/png')>=0?'quitada':'')" \
                    "+'|'+document.querySelectorAll('.lnc-obj[data-lnc-added]').length;})()"
            shown = wait_for(lambda: js(ed.web, probe) == "quitada|1")
            got = js(ed.web, probe)
            # en el modo oscuro de la hoja web, la fila quitada se vuelve a pintar con letra clara
            rule = "document.getElementById('lnc-gone').textContent"
            light = js(ed.web, rule)
            ed.dark_box.setChecked(True)
            redrawn = wait_for(lambda: js(ed.web, rule) not in ("", light))
        finally:
            ed.win.done(0)
            window.close()
        assert shown, got
        assert redrawn, "la fila quitada no cambió de letra con el modo oscuro"


def test_websheet_pager_keeps_its_pages_when_the_cursor_moves():
    """Con la pestaña «Hoja web» (o EPUB) a la vista, mover el cursor de la hoja no pone en su paginador «Página n de
    m» del PDF (el panel «Original», oculto, se dibujaba igual). Al volver a «Original», su página es la del cursor."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    with with_chromium():
        root, window = visible_window()
        doc = pymupdf.open()
        for n in range(3):
            add_page(doc, n + 1, [(72, 100, f"Pagina {n}", 11, "helv")])
        window.pdf = TMP / f"paginador-{time_ns()}.pdf"
        doc.save(window.pdf)
        window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."),
                                                         B("p", 3, "Tres.")], [0]))
        window.settings["editor_web"] = True
        ed = app.TextEditor(window, "0", *window.section_bounds(0))
        try:
            assert wait_for(lambda: ed.web.loaded), "la hoja web no cargó"
            ed.sheet.setTextCursor(QTextCursor(ed.sheet.document().findBlockByNumber(2)))
            ed.draw_source()
            web_label = ed.page_label.text()
            ed.show_side(0)
            original = ed.page_label.text()
        finally:
            ed.win.done(0)
            window.close()
        assert "de 3" not in web_label, web_label
        assert original == "Página 3 de 3", original


def test_websheet_navigation_changes_bar_and_close_follow_typing():
    """Lo escrito en la hoja web, sin volver a la hoja: el panel de navegación lo lista en «Cambios» y su clic lleva
    el cursor ahí; con «Mostrar cambios», la barra dice lo puesto; cerrar la ventana justo después de escribir
    pregunta (no espera al sondeo)."""
    from lnc.ventana import app
    import shiboken6
    with with_chromium():
        src = sigil_epub(TMP / "Sigil hoja web navegación.epub")
        root, window = visible_window()
        asked, original = [], app.messagebox.askyesno
        app.messagebox.askyesno = lambda title, message, **_: asked.append(message) or False
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = window.book.candidates[2]
            window.tree.selection_set(str(k))
            ed = web_editor(window, k)
            assert wait_for(lambda: ed.web_on and ed.web.loaded), "la hoja web no cargó"
            if ed.nav.isHidden():
                ed.toggle_nav()
            ed.show_changes_action.setChecked(True)
            js(ed.web, "(function(){var p=Array.from(document.querySelectorAll('#lnc-sheet p')).find(e=>e.textContent"
                       ".startsWith('Segundo'));var r=document.createRange();r.selectNodeContents(p);r.collapse(false);"
                       "var s=getSelection();s.removeAllRanges();s.addRange(r);document.execCommand('insertText',false,"
                       "' Escrito ahora.');return true;})()")

            def changes():
                group = next((ed.nav.topLevelItem(n) for n in range(ed.nav.topLevelItemCount())
                              if ed.nav.topLevelItem(n).text(0).startswith("Cambios")), None)
                return [group.child(n) for n in range(group.childCount())] if group else []
            listed = wait_for(lambda: any("Escrito ahora" in c.toolTip(0) for c in changes()), 10)
            groups = [ed.nav.topLevelItem(n).text(0) for n in range(ed.nav.topLevelItemCount())]
            # lo puesto, subrayado en la propia hoja web (no en una barra aparte)
            bar = wait_for(lambda: "Escrito" in (js(ed.web, "Array.from(CSS.highlights.get('lnc-change') || [])"
                                                            ".map(r => r.toString()).join('|')") or ""), 10)
            js(ed.web, "(function(){var s=getSelection();var r=document.createRange();r.setStart(document.getElementById("
                       "'lnc-sheet'),0);r.collapse(true);s.removeAllRanges();s.addRange(r);return true;})()")
            ed.nav_go(next(c for c in changes() if "Escrito ahora" in c.toolTip(0)))
            went = wait_for(lambda: "Escrito ahora" in (ed.web_state.get("text") or ""), 5)
            js(ed.web, "(function(){document.execCommand('insertText',false,'X');return true;})()")
            ed.web_dirty = False  # como si el sondeo aún no hubiera pasado
            closed = window.close()
            if shiboken6.isValid(ed.win):
                ed.win.done(0)
        finally:
            app.messagebox.askyesno = original
            window.close()
    assert listed and bar and went, (listed, bar, went)
    assert "Títulos (3)" in groups, groups  # h1, h2 y h3 del capítulo
    assert asked and closed is False, (asked, closed)


def editor_source(ed):
    return ed.sheet.current_source()


def test_websheet_beside_the_sheet_follows_both():
    """La hoja web va en su pestaña del panel derecho, junto a la hoja: lo escrito en la web pasa a la hoja al volver
    el cursor a ella (sin moverlo de donde se pulsó), y lo escrito luego en la hoja sale en la web; al volver a la web,
    nada se pisa."""
    from PySide6.QtGui import QTextCursor
    with with_chromium():
        src = sigil_epub(TMP / "Sigil dos hojas.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = window.book.candidates[2]
            window.tree.selection_set(str(k))
            ed = web_editor(window, k)
            js(ed.web, "(function(){var w=document.createTreeWalker(document.getElementById('lnc-sheet'),4),n;"
                       "while((n=w.nextNode())){var i=n.data.indexOf('Tercero');if(i>=0){var r=document.createRange();"
                       "r.setStart(n,i+7);r.collapse(true);var g=getSelection();g.removeAllRanges();g.addRange(r);"
                       "document.execCommand('insertText',false,' Desde la web.');return true;}}return false;})()")
            cursor = ed.sheet.textCursor()
            cursor.setPosition(3)
            ed.sheet.setTextCursor(cursor)
            ed.on_focus(ed.web, ed.sheet)  # clic en la hoja
            left = wait_for(lambda: not ed.web_on and "Desde la web." in editor_dump(ed), 15)
            kept = ed.sheet.textCursor().position() == 3
            cursor = ed.sheet.textCursor()
            cursor.movePosition(QTextCursor.MoveOperation.End)
            cursor.insertText(" Desde la hoja.")
            text = "document.getElementById('lnc-sheet').innerText"
            shown = wait_for(lambda: "Desde la hoja." in (js(ed.web, text) or ""), 15)
            ed.on_focus(ed.sheet, ed.web)  # clic en la web
            back = wait_for(lambda: ed.web_on and ed.web.loaded, 15)
            done = []
            ed.flush_web(lambda: done.append(True))
            wait_for(lambda: done)
            both = editor_dump(ed)
            ed.on_focus(ed.web, ed.sheet)
            wait_for(lambda: not ed.web_on, 15)
            # la banda del párrafo del cursor en la web (fuera de la hoja: su HTML no cambia)
            cursor = QTextCursor(ed.sheet.document().findBlockByNumber(2))
            ed.sheet.setTextCursor(cursor)
            ed.follow_cursor()
            wait_for(lambda: False, 1.5)  # que la página se asiente (fuentes, reflujo) antes de medir la banda
            band = wait_for(lambda: js(ed.web, "(function(){var m=document.getElementById('lnc-here');return m ? "
                                               "[m.style.display, document.getElementById('lnc-sheet').contains(m)]"
                                               ".join(',') : 'no';})()") == ",false", 10)
            # y sobre su párrafo (el CSS del libro puede desplazar al <body>: antes bajaba al de al lado)
            aligned = js(ed.web, "(function(){var m=document.getElementById('lnc-here').getBoundingClientRect(),b="
                                 "document.getElementById('lnc-sheet').children[2].getBoundingClientRect();"
                                 "return String(Math.abs(m.top+3-b.top)<2);})()") == "true"
            # el tamaño de abajo es el de la hoja y el código; la web lleva el suyo (− y + del panel)
            zoom = ed.web.zoomFactor()
            ed.text_zoom.setValue(150)
            sizes = (ed.web.zoomFactor() == zoom, ed.code.font().pointSizeF())  # 9 pt a 150 %
            ed.zoom(25)
            panel = round(ed.web.zoomFactor(), 2)
            # el código abre en la línea del párrafo del cursor, y moverse en él lleva la hoja a ese párrafo
            ed.view_tabs.setCurrentIndex(1)
            head = ed.code_parts()[1]  # las líneas de la cabecera de la página van antes del texto
            line = ed.code.textCursor().blockNumber() - head
            target = next(n for n, x in enumerate(ed.code.code().splitlines()) if "Segundo" in x)
            ed.code.setTextCursor(QTextCursor(ed.code.document().findBlockByNumber(target)))
            ed.code_moved()
            followed = ed.web_index(ed.sheet.textCursor().block())
            # con el código a la vista: lo escrito en él sale al momento en la hoja y la web, que sigue editable
            ed.code.setPlainText(ed.code.code().replace("Segundo", "Segundísimo", 1))
            ed.apply_code_live()
            live = wait_for(lambda: "Segundísimo" in (js(ed.web, text) or ""), 15) and "Segundísimo" in editor_dump(ed)
            editable = ed.web.isEnabled()
            # escribir en la web con el código a la vista: al volver al código, el código lo tiene
            ed.on_focus(ed.code, ed.web)
            wait_for(lambda: ed.web_on and ed.web.loaded, 15)
            js(ed.web, "(function(){var w=document.createTreeWalker(document.getElementById('lnc-sheet'),4),n;"
                       "while((n=w.nextNode())){var i=n.data.indexOf('Cuarto');if(i>=0){var r=document.createRange();"
                       "r.setStart(n,i+6);r.collapse(true);var g=getSelection();g.removeAllRanges();g.addRange(r);"
                       "document.execCommand('insertText',false,' Web y código');return true;}}return false;})()")
            ed.on_focus(ed.web, ed.code)
            coded_web = wait_for(lambda: not ed.web_on and "Web y código" in ed.code.toPlainText(), 15)
            ed.view_tabs.setCurrentIndex(0)
            # la pestaña EPUB recuadra ese párrafo
            ed.side_tabs.setCurrentIndex(1)
            marked = wait_for(lambda: bool(js(ed.side_web, "window.lncMarked ? 1 : 0")), 20)
            # clic en un párrafo del EPUB: la hoja (y con ella las demás vistas) va a él
            ed.side_web.page().clicked.emit("Cuarto Web y código.")  # el texto entero del párrafo, como lo manda
            clicked = ed.sheet.textCursor().block().text().startswith("Cuarto")
            ed.win.done(0)
        finally:
            window.close()
    assert band and aligned, ("sin la banda del párrafo en la hoja web", band, aligned)
    assert sizes == (True, 13.5) and panel == 1.25, (sizes, panel)
    assert line == 2 and followed == target - head, (line, followed, target, head)
    assert marked and clicked, ("la pestaña EPUB no recuadra el párrafo del cursor", marked, clicked)
    assert live and editable and coded_web, (live, editable, coded_web)
    assert left and kept, (left, kept)
    assert shown and back, (shown, back)
    assert "Desde la web." in both and "Desde la hoja." in both, both


def test_websheet_positions_skip_what_only_qt_has():
    """La selección pasa de la web a la hoja de Qt y vuelve: la hoja de Qt tiene de más el salto de línea (<br/> no
    es texto en Chromium) y las marcas vacías; un espacio duro vale como uno normal."""
    from lnc.editor import editor
    from lnc.editor import websheet
    qt = "Hola" + editor.LINE_BREAK + "mundo" + editor.VOID_CHAR + " azul"
    table = websheet.positions("Holamundo azul", qt)
    assert table[4] == 5 and table[9] == 11 and table[10] == 12 and table[-1] == len(qt), table  # «m», « », «a»
    assert websheet.web_position(table, 5) == 4 and websheet.web_position(table, 12) == 10, table


def test_websheet_is_default_and_does_what_chromium_cannot():
    """La hoja web sale sola al abrir el editor. Lo que Chromium no hace (versalitas) pasa por la hoja de Qt con la
    selección y vuelve con ella; Ctrl+Z, sin nada que deshacer en Chromium, lo deshace allí. «Contenido» va en la
    hoja de Qt y al salir de él vuelve la web. Apagarla se recuerda para la próxima vez."""
    from lnc.ventana import app
    from lnc.editor import texteditor
    with with_chromium():
        src = sigil_epub(TMP / "Sigil hoja web A4.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = window.book.candidates[2]
            window.tree.selection_set(str(k))
            ed = web_editor(window, k)
            default = wait_for(lambda: ed.web_on and ed.web.loaded and ed.side_tabs.currentIndex() == texteditor.WEB_TAB)
            js(ed.web, "(function(){var b=Array.from(document.getElementById('lnc-sheet').children).findIndex("
                       "e=>e.textContent.startsWith('Tercero'));return lnc.select(b,0,7);})()")
            ed.web.loaded = False
            ed.do("toggle_small_caps")
            wait_for(lambda: ed.web.loaded)
            caps = wait_for(lambda: js(ed.web, "getSelection().toString()") == "Tercero", 15)
            ribbon = wait_for(lambda: ed.caps_btn.isChecked(), 15)  # la cinta la marca, como en la hoja
            line = next(x for x in editor_dump(ed).split("\n\n") if "Tercero" in x)
            ed.web.loaded = False
            js(ed.web, "(function(){document.getElementById('lnc-sheet').dispatchEvent(new KeyboardEvent('keydown',"
                       "{keyCode:90,ctrlKey:true,bubbles:true,cancelable:true}));return true;})()")
            undone = wait_for(lambda: not ed.web_busy and ed.web.loaded
                              and "Tercero." in editor_dump(ed).split("\n\n"), 15)
            # dos clics seguidos, sin esperar: los dos llegan (la cola de on_sheet), y Ctrl+Z quita el centrado
            js(ed.web, "(function(){var b=Array.from(document.getElementById('lnc-sheet').children).findIndex("
                       "e=>e.textContent.startsWith('Tercero'));return lnc.select(b,0,7);})()")
            ed.do("toggle_small_caps")
            ed.do("toggle_center")
            both = wait_for(lambda: not ed.web_busy and any(x.startswith("<center>") and "Tercero" in x
                                                          and x != "<center>Tercero." for x in editor_dump(ed).split("\n\n")),
                            15)
            tercero = [x for x in editor_dump(ed).split("\n\n") if "Tercero" in x]
            ed.do("undo")
            uncentered = wait_for(lambda: not ed.web_busy and not any(x.startswith("<center>") and "Tercero" in x
                                                                      for x in editor_dump(ed).split("\n\n")), 15)
            ed.open_section(*ed.sections[0][1:3])  # «Contenido»
            contents = wait_for(lambda: ed.current[0] < 0 and not ed.web_on and ed.sheet.isVisible(), 15)
            ed.open_section(*window.section_bounds(k))
            back = wait_for(lambda: ed.web.loaded and ed.web_section == ed.current, 10)  # la web enseña el capítulo
            # pestañas sobre la hoja: «Código HTML» en lugar de la hoja (una a la vez); la web sigue editable y enseña
            # lo cambiado en el código
            ed.view_tabs.setCurrentIndex(1)
            coded = wait_for(lambda: ed.code.isVisible() and not ed.sheet.isVisible() and ed.web.isEnabled(), 15)
            ed.code.setPlainText(ed.code.code().replace("Tercero", "Tercerísimo", 1))
            ed.view_tabs.setCurrentIndex(0)
            reweb = wait_for(lambda: ed.web.loaded and ed.web.isEnabled() and ed.sheet.isVisible()
                             and not ed.code.isVisible()
                             and "Tercerísimo" in (js(ed.web, "document.getElementById('lnc-sheet').innerText") or ""),
                             15)
            ed.toggle_web()
            wait_for(lambda: not ed.web_on, 15)
            ed.win.done(0)
            again = app.TextEditor(window, str(k), *window.section_bounds(k))
            remembered = not again.web_on
            again.win.done(0)
        finally:
            window.close()
    assert default, "la hoja web no salió sola al abrir el editor"
    assert caps and ribbon and line != "Tercero." and "Tercero" in line, (caps, ribbon, line)
    assert undone, editor_dump(ed)
    assert both and uncentered, (both, uncentered, tercero)
    assert contents and back, (contents, back)
    assert coded and reweb, (coded, reweb)
    assert remembered and window.settings.get("editor_web") is False, window.settings.get("editor_web")


def test_editor_epub_tab_does_not_count_the_section_name():
    """Re:Zero 1: un capítulo de EPUB sin título propio lleva en la hoja su nombre del índice («序章 春»), que no se
    escribe. La pestaña EPUB busca un párrafo corto («「春──」») por sus letras y cuántos de antes las tienen;
    contando ese nombre, el clic recuadraba el «春» siguiente del capítulo."""
    from lnc.ventana import app
    src = kadokawa_epub(TMP / "Kadokawa nombre base.epub")
    out = TMP / "Kadokawa nombre.epub"
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(out, "w") as copy:
        for info in z.infolist():
            data = z.read(info)
            if info.filename.endswith("p-002.xhtml"):
                data = re.sub(rb"<p>.*</p>", "<p>春が来た。</p><p>「春──」</p><p>春の終わり。</p>".encode(), data)
            copy.writestr(info, data)
    root, window = visible_window()
    window.pdf = out
    window.show_book(convert.analyze(out))
    ed = app.TextEditor(window, "0", *window.section_bounds(0))
    blocks = list(ed.blocks())
    n = next(n for n, b in enumerate(blocks) if b.text() == "「春──」")
    key = ed.epub_key(blocks[n], blocks[:n])
    first = blocks[0].text()
    ed.win.done(0)
    window.close()
    assert first == "序章 春" and key == ("春", 1), (first, key)


def test_epub_view_does_not_run_the_book_scripts():
    """Chromium ejecutaba los <script> y onerror= de un EPUB junto a window.lnc (podían cambiar lo que se guarda) y
    cargaba imágenes de file:// (sabía qué archivos hay en el equipo). La CSP lo frena; el JS de la app sigue."""
    import io
    with with_chromium():
        from lnc.editor import webview
        from lnc.qt import qtk
        qtk.app()
        if not webview.AVAILABLE:
            return
        body = ('<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>c'
                '</title></head><body><script>window.__ran=1;</script><p>x</p><img src="data:image/gif;base64,R0lG'
                'ODlhAQABAAAAACw=" onerror="window.__h=1" onload="window.__h=2"/></body></html>')
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as z:
            z.writestr("OEBPS/c.xhtml", body)
        view = webview.EpubView()
        view.resize(400, 600)
        view.show()
        loaded = []
        view.loadFinished.connect(loaded.append)
        view.show_file(data.getvalue(), "OEBPS/c.xhtml", (300, 400))
        wait_for(lambda: loaded, 30)
        got = js(view, "JSON.stringify([window.__ran || null, window.__h || null, 1 + 1])")
        view.close()
    assert got == "[null,null,2]", got


def test_epub_view_blocks_no_head_script_meta_refresh_and_file_css():
    """Seguridad en Chromium: un XHTML/HTML sin <head>, con comentario <!-- <head> --> o atributo con «>» no ejecuta
    <script>; <meta refresh> a http y un clic en enlace externo en WebSheet no sacan la vista de epub://; file:// CSS
    no se carga (sin LocalAccessAllowed); rutas con «#» cargan bien, «..» se rechaza y console mal formado no falla."""
    import io
    from lnc.editor import websheet
    from lnc.qt import qtk
    with with_chromium() as webview:
        qtk.app()  # sola, sin otra prueba antes, no había QApplication y Chromium cerraba el proceso
        if not webview.AVAILABLE:
            return
        local_css = TMP / f"local-{time_ns()}.css"
        local_css.write_text("body { background-color: rgb(12, 34, 56); }", encoding="utf-8")
        # 1) HTML sin <head> con <script> que deja marca en el DOM, más <meta refresh> a http y CSS file://
        no_head = (
            '<html><body><p>Texto</p>'
            '<script>document.body.setAttribute("data-pwn","1");window.__pwn=1;</script></body></html>'
        )
        redir_and_file = (
            '<?xml version="1.0" encoding="utf-8"?>'
            '<html xmlns="http://www.w3.org/1999/xhtml"><!-- <head> -->'
            '<head title=">"><title>R</title>'
            '<meta http-equiv="refresh" content="0;url=http://127.0.0.1:9/escaped"/>'
            f'<link rel="stylesheet" href="{local_css.as_uri()}"/>'
            '</head><body><p>Seguro</p>'
            '<script>document.body.setAttribute("data-pwn","2");window.__pwn=2;</script></body></html>'
        )
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("OEBPS/nohead.html", no_head)
            z.writestr("OEBPS/Cap #1.xhtml", redir_and_file)
            z.writestr("../secreto.txt", "secreto")
        epub_bytes = buf.getvalue()

        view = webview.EpubView()
        view.resize(400, 600)
        view.show()
        loaded = []
        view.loadFinished.connect(loaded.append)
        view.show_file(epub_bytes, "OEBPS/nohead.html", (300, 400))
        assert wait_for(lambda: loaded, 30), "no cargó HTML sin head"
        pwn1 = js(view, "document.body.hasAttribute('data-pwn')")
        has_traversal = any(".." in k for k in view.zip.files)

        loaded.clear()
        view.show_file(epub_bytes, "OEBPS/Cap #1.xhtml", (300, 400))
        assert wait_for(lambda: loaded, 30), "no cargó ruta con #"
        wait_for(lambda: False, 0.5)  # margen por si <meta refresh> intentase navegar
        stayed_epub = view.url().scheme() == "epub"
        pwn2 = js(view, "document.body.hasAttribute('data-pwn')")
        bg = js(view, "getComputedStyle(document.body).backgroundColor")
        # data-lnc corrupto en consola no debe lanzar ValueError
        view.page().javaScriptConsoleMessage(0, "lnc-line abc", 1, "")
        view.page().javaScriptConsoleMessage(0, "lnc-scroll x y z", 1, "")
        view.close()

        # 2) En WebSheet: window.lnc aislado en ApplicationWorld (invisible desde world 0) y clic en http no navega
        ws = webview.WebSheet()
        ws.resize(400, 600)
        ws.show()
        ready = []
        ws.ready.connect(lambda: ready.append(True))
        page_html = websheet.page(['Ver <a href="http://127.0.0.1:9/fuera">enlace</a>'], {}, path="OEBPS/Cap #1.xhtml")
        ws.load_sheet({}, "OEBPS/Cap #1.xhtml", page_html)
        assert wait_for(lambda: ready, 30), "WebSheet no cargó ruta con #"
        main_world_lnc = []
        ws.evaluate("typeof window.lnc", main_world_lnc.append, world=0)
        wait_for(lambda: main_world_lnc, 5)
        js(ws, "document.querySelector('a').click()")
        wait_for(lambda: False, 0.4)
        ws_stayed = ws.url().scheme() == "epub" and bool(js(ws, "!!window.lnc"))
        ws.close()

    assert pwn1 is False and pwn2 is False, (pwn1, pwn2)
    assert not has_traversal, "el zip no rechazó claves con .."
    assert stayed_epub, "meta refresh sacó a EpubView de epub://"
    assert bg != "rgb(12, 34, 56)", f"se cargó CSS de file:// ({bg})"
    # con el JS de la página apagado el mundo 0 ni ejecuta («»): window.lnc no se alcanza desde el libro
    assert main_world_lnc and main_world_lnc[0] in (None, "", "undefined"), main_world_lnc
    assert ws_stayed, "un clic en enlace externo sacó a WebSheet de epub://"


def test_epub_view_tags_nested_blocks_and_cover_recovers_on_load_error():
    """TAG_JS etiqueta bloques con hijos anidados igual que FIND_JS, patch() ignora respuestas tras borrar la vista,
    WebSheet._loaded(False) oculta la portada y suelta failed, y hold() limpia el estilo residual de show_note()."""
    import io
    import shiboken6
    from lnc.qt import qtk
    with with_chromium() as webview:
        qtk.app()
        if not webview.AVAILABLE:
            return
        body = ('<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>x'
                '</title></head><body><div class="box">Texto principal<div class="sub">nota</div></div></body></html>')
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("OEBPS/c.xhtml", body)
        view = webview.EpubView()
        view.resize(400, 600)
        view.show()
        paged = []
        view.paged.connect(paged.append)
        view.show_file(buf.getvalue(), "OEBPS/c.xhtml", (300, 400))
        assert wait_for(lambda: paged, 10)
        view.tag([[0, "textoprincipal", 0, -1]])
        tagged = wait_for(lambda: js(view, "!!document.querySelector('[data-lnc-b=\"0\"]')"), 5)
        # patch sobre vista borrada no lanza error
        called = []
        cb = webview._alive(view, lambda ok: ok is False and called.append(True))
        shiboken6.delete(view)
        cb(False)

        # WebSheet: show_note en modo dead ensucia cover; hold() lo limpia y _loaded(False) oculta cover y emite failed
        ws = webview.WebSheet()
        ws.resize(300, 300)
        ws.show()
        ws.dead = True
        ws.show_note("Aviso temporal")
        had_style = bool(ws.cover.styleSheet()) and ws.cover.text() == "Aviso temporal"
        ws.dead = False
        ws.setUrl(ws.url())  # sin esquema epub aún
        failed = []
        ws.failed.connect(lambda: failed.append(True))
        ws._loaded(False)
        hidden_on_fail = not ws.cover.isVisible() and bool(failed)
        ws.close()
    assert tagged, "TAG_JS no etiquetó <div> con hijo anidado"
    assert called == [], called
    assert had_style and hidden_on_fail, (had_style, hidden_on_fail)


def test_websheet_preserves_head_style_cdata_and_comments():
    from lnc.editor import websheet
    from lnc.qt import qtk

    style = '<style><![CDATA[p { color: rgb(12, 34, 56); } p::before { content: "<script></head>"; }]]></style>'
    comment = '<!-- <script> <base> </head> -->'
    path = "capitulo.xhtml"
    origin = TMP / "estilo-cdata.epub"
    with zipfile.ZipFile(origin, "w") as z:
        z.writestr(path, f'<html xmlns="http://www.w3.org/1999/xhtml"><head>{comment}{style}'
                   '<script type="application/json">{}</script><base href="otro/"></base>'
                   '<meta http-equiv="refresh" content="0;url=otro.xhtml"/>'
                   '</head><body><p>Texto</p></body></html>')
    book = convert.Book("Libro", "", b"", [convert.Block("p", 1, "Texto", src=(path,))], [], origin=origin)
    lines = ["Texto"]
    files, objects, sheet_path, head, body = websheet.sources(book, 0, 1, lines, {})
    assert style in head and comment in head, head
    assert 'type="application/json"' not in head and 'href="otro/"' not in head and "http-equiv" not in head

    with with_chromium() as webview:
        qtk.app()
        view = webview.WebSheet()
        try:
            view.resize(400, 600)
            view.show()
            view.load_sheet(files, sheet_path, websheet.page(lines, objects, head, body, sheet_path))
            assert wait_for(lambda: view.loaded)
            assert js(view, "getComputedStyle(document.querySelector('#lnc-sheet p')).color") == "rgb(12, 34, 56)"
            assert js(view, "typeof lnc.dump") == "function"
        finally:
            view.close()
