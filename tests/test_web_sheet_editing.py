import json
import os
import sys
from lnc.motor import convert

from tests.helpers import (
    editor_dump,
    epub_file,
    faithful_chapters,
    js,
    sigil_epub,
    visible_window,
    wait_for,
    web_editor,
    with_chromium,
)

TMP = None


def test_websheet_typing_reaches_the_sheet_at_once():
    """Hoja web: lo escrito pasaba a la hoja de Qt (y con ella al código y al original) solo al pulsar fuera de la
    web. Ahora llega al momento, con el cursor aún en la web."""
    with with_chromium():
        src = sigil_epub(TMP / "Sigil - Volumen 14 al momento.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            ed = web_editor(window, window.book.candidates[2])
            js(ed.web, "(function(){var p=document.querySelector('#lnc-sheet p');var r=document.createRange();"
                       "r.selectNodeContents(p);r.collapse(false);var s=getSelection();s.removeAllRanges();"
                       "s.addRange(r);document.execCommand('insertText',false,' tecleado');return true;})()")
            arrived = wait_for(lambda: "tecleado" in ed.sheet.document().toPlainText(), 3)
            still = ed.web_on
            ed.win.done(0)
        finally:
            window.close()
    assert arrived and still, (arrived, still)


def test_websheet_paste_keeps_every_paragraph_and_picture():
    """Hoja web: pegar varios párrafos dejaba el segundo y los demás sueltos fuera de los párrafos (Chromium) y el
    volcado solo lee párrafos: se perdían al aceptar; una ilustración pegada se quitaba. Ahora se pegan en la hoja
    de Qt, cada uno en su párrafo y la ilustración en el suyo, y el texto suelto que quede también se vuelca."""
    def at_end_of(css):
        return ("(function(){var s=document.getElementById('lnc-sheet'); s.focus();"
                f"var p=Array.prototype.find.call(s.children, function(b){{return b.matches('{css}')}});"
                "var r=document.createRange(); r.setStart(p, p.childNodes.length); r.collapse(true);"
                "var sel=getSelection(); sel.removeAllRanges(); sel.addRange(r); return 1})()")

    def paste(html_text):
        return ("(function(){var dt=new DataTransfer(); dt.setData('text/html', " + json.dumps(html_text) + ");"
                "dt.setData('text/plain', 'x'); document.getElementById('lnc-sheet').dispatchEvent("
                "new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true})); return 1})()")

    def lines():
        return [x for x in ed.sheet.dumped().split("\n\n") if x.strip()]
    with with_chromium():
        src = sigil_epub(TMP / "Sigil - Volumen 14 pegar.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            ed = web_editor(window, k)
            js(ed.web, at_end_of("p.no-indent"))
            js(ed.web, paste("<p>PEGA uno</p><p>PEGA dos</p><div>PEGA <i>tres</i></div>"))
            wait_for(lambda: "PEGA dos" in ed.sheet.dumped() and not ed.web_busy, 5)
            after_text = lines()
            # cortar el separador y pegarlo tras «Segundo párrafo»
            separator = next(x for x in after_text if x.startswith("[Separador"))
            js(ed.web, "(function(){document.querySelector('#lnc-sheet .lnc-break').remove(); return 1})()")  # cortado
            js(ed.web, at_end_of("p:not([class])"))
            js(ed.web, paste(f'<p>PEGA cuatro</p><p class="lnc-obj lnc-break" data-token="{separator}">※</p>'))
            wait_for(lambda: "PEGA cuatro" in ed.sheet.dumped() and not ed.web_busy, 5)
            after_picture = lines()
            # en medio de un párrafo, con el cursor en su texto (un clic): cada trozo a su lado
            js(ed.web, "(function(){var s=document.getElementById('lnc-sheet'); s.focus();"
                       "var p=Array.prototype.find.call(s.children, function(b){return /^Segundo/.test(b.textContent)});"
                       "var r=document.createRange(); r.setStart(p.firstChild, 7); r.collapse(true);"
                       "var g=getSelection(); g.removeAllRanges(); g.addRange(r); return 1})()")
            js(ed.web, paste("<p>MEDIO a</p><p>MEDIO b</p>"))
            wait_for(lambda: "MEDIO b" in ed.sheet.dumped() and not ed.web_busy, 5)
            middle = [x for x in lines() if "MEDIO" in x]
            ed.do("undo")  # Deshacer de la cinta: lo pegado se deshace entero
            wait_for(lambda: "MEDIO" not in ed.sheet.dumped() and not ed.web_busy, 5)
            undone = [x for x in lines() if "MEDIO" in x or x.startswith("Segundo")]
            js(ed.web, "(function(){var s=document.getElementById('lnc-sheet');"
                       "s.insertBefore(document.createTextNode('SUELTO'), s.children[1]); return 1})()")
            flushed = []
            ed.flush_web(lambda: flushed.append(1))
            wait_for(lambda: flushed, 5)
            loose = lines()
            ed.win.done(0)
        finally:
            window.close()
    first = next(n for n, x in enumerate(after_text) if "PEGA uno" in x)
    assert after_text[first + 1:first + 3] == ["PEGA dos", "PEGA <i>tres</i>"], after_text
    n = next(n for n, x in enumerate(after_picture) if x.endswith("PEGA cuatro"))  # el primero, en su párrafo
    assert after_picture[n + 1] == separator and after_picture.count(separator) == 1, after_picture
    assert middle == ["SegundoMEDIO a", "MEDIO b párrafo &amp; más."] or middle == ["SegundoMEDIO a",
                                                                           "MEDIO b párrafo & más."], middle
    assert undone == ["Segundo párrafo & más."] or undone == ["Segundo párrafo &amp; más."], undone
    assert "SUELTO" in loose, loose


def test_websheet_delete_keys_next_to_a_separator_keep_paragraphs_apart():
    """Hoja web: Retroceso al principio del párrafo de después de un separador (o Supr al final del de antes, o con el
    separador elegido) lo quitaba y además unía los dos párrafos de alrededor; con él elegido, Supr borraba una letra
    del de abajo. Ahora se quita solo el objeto, como en la hoja de Qt. El texto que Chromium deje suelto entre los
    párrafos pasa a su propio párrafo."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    find = ("var s=document.getElementById('lnc-sheet'); var o=s.querySelector('.lnc-break');")
    places = {"retroceso": "var p=o.nextElementSibling; var r=document.createRange(); r.setStart(p.firstChild, 0);",
              "supr": "var p=o.previousElementSibling, n=p.lastChild; var r=document.createRange();"
                      "r.setStart(n, n.nodeType===3 ? n.data.length : n.childNodes.length);",
              "elegido": "var r=document.createRange(); r.selectNode(o);"}
    found = {}
    with with_chromium():
        src = sigil_epub(TMP / "Sigil - Volumen 14 borrar.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            for name, place in places.items():
                ed = web_editor(window, k)
                js(ed.web, "(function(){" + find + place + "s.focus(); var g=getSelection(); g.removeAllRanges();"
                           "g.addRange(r); return 1})()")
                ed.web.setFocus()
                QTest.keyClick(ed.web.focusProxy() or ed.web,
                               Qt.Key.Key_Delete if name != "retroceso" else Qt.Key.Key_Backspace)
                wait_for(lambda: "[Separador" not in ed.sheet.dumped() and not ed.web_busy, 5)
                wait_for(lambda: ed.web.loaded, 5)
                lines = [x for x in ed.sheet.dumped().split("\n\n") if x.strip()]
                found[name] = [x for x in lines if x.startswith(("Segundo", "—", "…", "[Separador"))]
                ed.do("undo")  # un deshacer lo devuelve
                wait_for(lambda: "[Separador" in ed.sheet.dumped() and not ed.web_busy, 5)
                found[name + " deshecho"] = "[Separador" in ed.sheet.dumped()
                ed.win.done(0)
            ed = web_editor(window, k)
            js(ed.web, "(function(){var s=document.getElementById('lnc-sheet');"
                       "s.insertBefore(document.createTextNode('SUELTO'), s.children[2]);"
                       "s.dispatchEvent(new Event('input')); return 1})()")
            wrapped = js(ed.web, "(function(){var s=document.getElementById('lnc-sheet'); return "
                                 "Array.prototype.some.call(s.childNodes, function(n){return n.nodeType===3 && "
                                 "n.data.trim()}) ? 'suelto' : s.children[2].tagName.toLowerCase() + ':' + "
                                 "s.children[2].textContent})()")
            ed.win.done(0)
        finally:
            window.close()
    for name in places:
        assert found[name] == ["Segundo párrafo & más.", "—…", "— ¡...!"] and found[name + " deshecho"], (name, found)
    assert wrapped == "p:SUELTO", wrapped


def test_websheet_escape_closes_the_editor():
    """Con el cursor en la hoja web, Esc no hacía nada (Chromium se quedaba con la tecla): en la hoja pregunta si se
    descarta lo cambiado y cierra. Ahora igual desde la web."""
    from lnc.ventana import app
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    asked = []
    saved = app.messagebox.askyesno
    app.messagebox.askyesno = lambda title, message, **kw: asked.append(title) or True
    with with_chromium():
        src = sigil_epub(TMP / "Sigil - Volumen 14 esc.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            ed = web_editor(window, window.book.candidates[2])
            js(ed.web, "(function(){var p=document.querySelector('#lnc-sheet p');var r=document.createRange();"
                       "r.selectNodeContents(p);r.collapse(false);var s=getSelection();s.removeAllRanges();"
                       "s.addRange(r);document.execCommand('insertText',false,' cambio');return true;})()")
            wait_for(lambda: "cambio" in ed.sheet.dumped(), 3)
            ed.web.setFocus()
            QTest.keyClick(ed.web.focusProxy() or ed.web, Qt.Key.Key_Escape)
            closed = wait_for(lambda: ed.closed, 5)
            text = " ".join(b.html for b in window.book.blocks)
        finally:
            app.messagebox.askyesno = saved
            window.close()
    assert closed and asked == ["Descartar cambios"] and "cambio" not in text, (closed, asked)


def test_websheet_editor_closes_when_chromium_dies():
    """Si el proceso de Chromium moría (memoria, GPU) con el cursor en la hoja web, Aceptar y Cancelar esperaban su
    respuesta para siempre: el editor no se podía cerrar. Ahora se sigue en la hoja con lo que ya llegó de la web,
    se avisa, y Aceptar guarda."""
    import signal
    with with_chromium():
        src = sigil_epub(TMP / "Sigil - Volumen 14 muere.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            ed = web_editor(window, window.book.candidates[2])
            js(ed.web, "(function(){var p=document.querySelector('#lnc-sheet p');var r=document.createRange();"
                       "r.selectNodeContents(p);r.collapse(false);var s=getSelection();s.removeAllRanges();"
                       "s.addRange(r);document.execCommand('insertText',false,' ANTES');return true;})()")
            wait_for(lambda: "ANTES" in ed.sheet.dumped(), 3)
            asked = []
            ed.web.call("state", done=asked.append)  # una pregunta en vuelo cuando muere
            os.kill(ed.web.page().renderProcessPid(), signal.SIGTERM)
            wait_for(lambda: not ed.web_on, 10)
            note, on = ed.note.text(), ed.web_on
            # «Contenido» con el proceso muerto: setHtml cerraba la aplicación; el aviso va encima, en Qt
            ed.open_section(-1, -1)
            wait_for(lambda: ed.web.cover.isVisible(), 3)
            covered = ed.web.cover.isVisible() and "Contenido" in ed.web.cover.text()
            ed.open_section(*window.section_bounds(window.book.candidates[2]))
            back = wait_for(lambda: ed.web.loaded and not ed.web.cover.isVisible(), 20)  # tras la espera, vuelve
            ed.save()
            closed = wait_for(lambda: ed.closed, 5)
            text = " ".join(b.html for b in window.book.blocks)
        finally:
            window.close()
    assert asked == [None] and not on and "Chromium" in note, (asked, on, note)
    assert covered and back, (covered, back)
    assert closed and "ANTES" in text, (closed, text[:200])


def test_websheet_undo_right_after_clicking_the_sheet():
    """Clic de la hoja web a la de Qt y Ctrl+Z al momento: mientras llegaba lo de la web, el Ctrl+Z iba a Chromium
    (y lo deshecho allí no llegaba a la hoja: no hacía nada) o volvía tarde y deshacía fuera de orden. Ahora espera y
    se hace en la hoja."""
    with with_chromium():
        src = sigil_epub(TMP / "Sigil - Volumen 14 clic y deshacer.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            ed = web_editor(window, window.book.candidates[2])
            js(ed.web, "(function(){var p=document.querySelector('#lnc-sheet p');var r=document.createRange();"
                       "r.selectNodeContents(p);r.collapse(false);var s=getSelection();s.removeAllRanges();"
                       "s.addRange(r);document.execCommand('insertText',false,' escrito');return true;})()")
            wait_for(lambda: "escrito" in ed.sheet.document().toPlainText(), 3)
            ed.on_focus(ed.web, ed.sheet.viewport())  # el clic en la hoja de Qt
            ed.do("undo")  # antes de que llegue lo de la web
            wait_for(lambda: not ed.web_on, 5)
            wait_for(lambda: "escrito" not in ed.sheet.document().toPlainText(), 3)
            text, on = ed.sheet.document().toPlainText(), ed.web_on
            ed.win.done(0)
        finally:
            window.close()
    assert not on
    assert "escrito" not in text, text


def test_websheet_click_on_sheet_during_a_ribbon_action():
    """Desde la hoja web, una acción que se hace en la hoja de Qt (Separador) y un clic en la hoja al momento: al
    volver a cargar la web le daba el cursor otra vez (web_on y el foco), y los Ctrl+Z siguientes iban a la web. El
    cursor se queda en la hoja y Ctrl+Z deshace allí."""
    from PySide6.QtWidgets import QApplication
    with with_chromium():
        src = sigil_epub(TMP / "Sigil - Volumen 14 separador y clic.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            ed = web_editor(window, window.book.candidates[2])
            ed.do("insert_break")  # por on_sheet: la web vuelve a cargarse al acabar
            ed.sheet.setFocus()
            ed.on_focus(ed.web, ed.sheet.viewport())
            wait_for(lambda: "* * *" in ed.sheet.document().toPlainText() and not ed.web_on and not ed.web_busy, 8)
            wait_for(lambda: False, 1.5)  # lo que llegue tarde de la web
            now = QApplication.focusWidget()
            on, focus_web = ed.web_on, now is not None and (now is ed.web or ed.web.isAncestorOf(now))
            ed.do("undo")
            wait_for(lambda: "* * *" not in ed.sheet.document().toPlainText(), 3)
            undone = "* * *" not in ed.sheet.document().toPlainText()
            ed.win.done(0)
        finally:
            window.close()
    assert not on and not focus_web, (on, focus_web)
    assert undone


def test_websheet_redo_follows_chromium():
    """Hoja web: Rehacer no seguía a Chromium (solo Deshacer lo hacía) y, tras deshacer lo escrito en la web, se
    quedaba gris aunque se podía rehacer con Ctrl+Y."""
    with with_chromium():
        src = sigil_epub(TMP / "Sigil - Volumen 14 rehacer.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            ed = web_editor(window, window.book.candidates[2])
            js(ed.web, "(function(){var p=document.querySelector('#lnc-sheet p');var r=document.createRange();"
                       "r.selectNodeContents(p);r.collapse(false);var s=getSelection();s.removeAllRanges();"
                       "s.addRange(r);document.execCommand('insertText',false,' escrito');return true;})()")
            typed = wait_for(lambda: ed.undo_btn.isEnabled(), 5)
            ed.do("undo")
            redo = wait_for(lambda: ed.redo_btn.isEnabled(), 5)
            ed.win.done(0)
        finally:
            window.close()
    assert typed and redo, (typed, redo)


def test_websheet_cleans_what_chromium_writes():
    """Lo que Chromium deja al editar vuelve como lo escribiría la app: <strike> como <s>, sin <font>, sin style
    vacíos ni xmlns repetidos, &nbsp; como espacio, <br /> como <br/>, sin bloques dentro de un párrafo ni el <br>
    final de uno vacío; las ilustraciones vuelven como su marca y un párrafo vacío desaparece."""
    from lnc.editor import websheet
    assert websheet.clean('<strike xmlns="http://www.w3.org/1999/xhtml">a</strike>&nbsp;<font face="x">b</font>'
                          '<span style="">c</span><br /><div>d</div><br>') == "<s>a</s> bc<br/>d", "limpieza"
    dumped = json.dumps([{"tag": "h1", "attrs": {"class": "lucida"}, "html": "Título", "token": ""},
                         {"tag": "figure", "attrs": {"class": "lnc-obj", "contenteditable": "false",
                                                     "data-token": "[Ilustración 7]"}, "html": "<img/>",
                          "token": "[Ilustración 7]"},
                         {"tag": "p", "attrs": {}, "html": "<br>", "token": ""},
                         {"tag": "p", "attrs": {"class": "no-indent", "style": "text-align: justify"},
                          "html": "A &amp; B <b>c</b>", "token": ""}])
    assert websheet.lines_of(dumped) == ('<h1 class="lucida">Título\n\n[Ilustración 7]\n\n'
                                         '<p class="no-indent" style="text-align: justify">A & B <b>c</b>'), \
        websheet.lines_of(dumped)


def test_websheet_round_trip_and_editing_reach_the_book():
    """La hoja web carga el capítulo de un EPUB con su CSS y, sin tocar nada, vuelve con las mismas líneas. Editando
    (como el usuario, con las órdenes de la cinta): negrita, «Título 3» con su clase, Intro sin repetir el id, pegar
    desde Word (solo negrita y texto), centrar; al volver a la hoja y aceptar, llega al libro y al EPUB."""
    from lnc.ventana import app
    with with_chromium():
        src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = window.book.candidates[2]
            window.tree.selection_set(str(k))
            ed = web_editor(window, k)
            before = editor_dump(ed)
            # la hoja a la izquierda y la hoja web en su pestaña del panel derecho, las dos a la vista
            assert wait_for(lambda: ed.web.loaded), "la hoja web no cargó"
            swapped = ed.web.isVisibleTo(ed.win) and ed.sheet.isVisibleTo(ed.win)
            # una ilustración no se arrastra (a otro programa, ni dentro del capítulo)
            dragged = js(ed.web, "(function(){var f=document.createElement('figure');f.className='lnc-obj';"
                                 "var i=document.createElement('img');f.appendChild(i);"
                                 "document.getElementById('lnc-sheet').appendChild(f);"
                                 "var e=new DragEvent('dragstart',{bubbles:true,cancelable:true});i.dispatchEvent(e);"
                                 "f.remove();return e.defaultPrevented;})()")
            family = js(ed.web, "getComputedStyle(document.querySelector('#lnc-sheet h1')).fontFamily")
            ed.flush_web(lambda: None)
            wait_for(lambda: False, 1)
            unchanged = editor_dump(ed)

            def select(text):  # elige text en la hoja web, como con el ratón
                js(ed.web, "(function(t){var w=document.createTreeWalker(document.getElementById('lnc-sheet'),4),n;"
                           "while((n=w.nextNode())){var i=n.data.indexOf(t);if(i>=0){var r=document.createRange();"
                           "r.setStart(n,i);r.setEnd(n,i+t.length);var s=getSelection();s.removeAllRanges();"
                           "s.addRange(r);return true;}}return false;})(%s)" % json.dumps(text))
            select("Tercero")
            ed.do("toggle_bold")
            ribbon = wait_for(lambda: ed.web_state.get("bold") and ed.bold_btn.isChecked(), 5)  # la cinta la sigue
            select("Cuarto")
            ed.do("set_paragraph_style", "Título 3")  # pasa por la hoja de Qt (deshacer) y vuelve
            wait_for(lambda: not ed.web_busy and ed.web.loaded)
            select("Segundo párrafo")
            ed.do("toggle_center")
            wait_for(lambda: not ed.web_busy and ed.web.loaded)
            select("azul.")
            js(ed.web, "(function(){var s=getSelection();s.collapseToEnd();document.execCommand('insertParagraph');"
                       "document.execCommand('insertText',false,'Nuevo párrafo.');return true;})()")
            js(ed.web, "(function(){var dt=new DataTransfer();dt.setData('text/html','<div style=\"color:red\"><b>Hola"
                       "</b> <span style=\"font-weight:700\">mundo</span></div>');dt.setData('text/plain','Hola mundo');"
                       "document.getElementById('lnc-sheet').dispatchEvent(new ClipboardEvent('paste',"
                       "{clipboardData:dt,bubbles:true,cancelable:true}));return true;})()")
            ids = js(ed.web, "document.querySelectorAll('#lnc-sheet [id=\"p1\"], #lnc-sheet [id=\"rf1\"]').length")
            done = []
            ed.flush_web(lambda: done.append(True))
            wait_for(lambda: done)
            edited = editor_dump(ed).split("\n\n")
            ed.web_done()
            ed.save()
            out = TMP / "Sigil hoja web.epub"
            convert.write_epub(window.book, faithful_chapters(window.book), out, style=convert.ORIGINAL,
                               typography=False, contents=False, separator="Imagen del original")
            chapter = epub_file(out, "OEBPS/Text/capitulo01.xhtml")
        finally:
            window.close()
    assert swapped and dragged is True, (swapped, dragged)
    assert "Lucida" in family and unchanged == before, (family, [x for x in zip(before.split("\n\n"),
                                                                               unchanged.split("\n\n")) if x[0] != x[1]])
    assert ribbon, "la cinta no marca la negrita de la hoja web"
    assert "<b>Tercero</b>." in edited and "<h3>Cuarto." in edited, edited
    assert "<center>Segundo párrafo & más." in edited, edited  # centrar, como en la hoja
    assert any("Nuevo párrafo.<b>Hola</b> <b>mundo</b>" in line for line in edited), edited
    assert ids == 2, ids  # el párrafo nuevo no repite el id de la nota
    assert "<b>Tercero</b>" in chapter and "<h3>Cuarto.</h3>" in chapter and not convert.check_epub(out), chapter


def test_websheet_marks_spelling_issues_changes_and_menu():
    """En la hoja web se ven las mismas marcas que en la hoja (con resaltados de CSS, sin tocar el HTML): la palabra
    que no está, el aviso en su trozo y, con «Mostrar cambios», lo editado. El clic derecho encuentra la palabra y
    el aviso de ese punto, y cambiar la palabra desde él la cambia. Editar el párrafo del aviso lo quita (ya no
    vale); ignorar la palabra la desmarca; F7 y F8 van al cambio y al aviso."""
    from lnc.ventana import app
    import shiboken6
    from PySide6.QtCore import QPoint
    with with_chromium():
        src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = window.book.candidates[2]
            window.tree.selection_set(str(k))
            ed = web_editor(window, k)
            second = next(n for n, b in enumerate(window.book.blocks) if b.html.startswith("Segundo"))
            ed.issues[second] = [convert.Issue("prueba", second, 1, "Grave", "Palabra dudosa", "Una explicación.", "",
                                               span=(0, 7))]
            ed.unknown |= {"cielo"}
            ed.web_marks()  # la web ya estaba cargada: se pintan las marcas de ahora
            # la hoja a la izquierda y la hoja web en su pestaña del panel derecho, las dos a la vista
            assert wait_for(lambda: ed.web.loaded), "la hoja web no cargó"
            swapped = ed.web.isVisibleTo(ed.win) and ed.sheet.isVisibleTo(ed.win)
            # una ilustración no se arrastra (a otro programa, ni dentro del capítulo)
            dragged = js(ed.web, "(function(){var f=document.createElement('figure');f.className='lnc-obj';"
                                 "var i=document.createElement('img');f.appendChild(i);"
                                 "document.getElementById('lnc-sheet').appendChild(f);"
                                 "var e=new DragEvent('dragstart',{bubbles:true,cancelable:true});i.dispatchEvent(e);"
                                 "f.remove();return e.defaultPrevented;})()")
            count = "(function(n){var h=CSS.highlights.get(n);return h?h.size:0;})(%s)"
            painted = wait_for(lambda: js(ed.web, count % '"lnc-spell"') == 1 and js(ed.web, count % '"lnc-issue-0"') >= 1)
            inner = js(ed.web, "document.getElementById('lnc-sheet').innerHTML")
            html_clean = not any(mark in inner for mark in ("lnc-spell", "lnc-issue", "lnc-change", "<mark"))

            def center(word):
                return json.loads(js(ed.web, "(function(t){var w=document.createTreeWalker(document.getElementById("
                                             "'lnc-sheet'),4),n;while((n=w.nextNode())){var i=n.data.indexOf(t);if(i>=0)"
                                             "{var r=document.createRange();r.setStart(n,i+1);r.setEnd(n,i+2);var b=r."
                                             "getBoundingClientRect();return JSON.stringify([b.left+b.width/2,b.top+b."
                                             "height/2]);}}return '[0,0]';})(%s)" % json.dumps(word)))
            at_word = json.loads(js(ed.web, "lnc.at(%d, %d)" % tuple(round(v) for v in center("cielo"))))
            at_issue = json.loads(js(ed.web, "lnc.at(%d, %d)" % tuple(round(v) for v in center("Segundo"))))
            js(ed.web, "lnc.at(%d, %d)" % tuple(round(v) for v in center("cielo")))
            ed.web.call("replaceWord", "firmamento")
            ed.ignore_word("firmamento")
            js(ed.web, "(function(){var p=Array.from(document.querySelectorAll('#lnc-sheet p')).find(e=>e.textContent"
                       ".startsWith('Segundo'));var r=document.createRange();r.selectNodeContents(p);r.collapse(false);"
                       "var s=getSelection();s.removeAllRanges();s.addRange(r);document.execCommand('insertText',false,"
                       "' Añadido.');return true;})()")
            ed.show_changes_action.setChecked(True)
            mine = at_issue["issues"][0] if at_issue["issues"] else -1
            gone = wait_for(lambda: js(ed.web, "lnc.found.filter(f => f.id === %d).length" % mine) == 0
                            and js(ed.web, count % '"lnc-change"') >= 1, 5)
            js(ed.web, "(function(){var s=getSelection();var r=document.createRange();r.setStart(document.getElementById("
                       "'lnc-sheet'),0);r.collapse(true);s.removeAllRanges();s.addRange(r);return true;})()")
            found_change = js(ed.web, "lnc.next('change')")
            text = js(ed.web, "document.getElementById('lnc-sheet').innerText")
            clicked = [ed.web_issues[i].title for i in at_issue["issues"]]
            # clic derecho en una palabra aún sin sugerencias: «Buscando…»; al llegar, se ponen en el menú abierto
            ed.unknown |= {"Templo"}
            ed.suggestions.pop("Templo", None)
            x, y = center("Templo")
            ed.web_menu(QPoint(round(x), round(y)))
            wait_for(lambda: getattr(ed, "context", None) is not None and shiboken6.isValid(ed.context)
                     and ed.context.isVisible(), 5)
            waiting = [a.text() for a in ed.context.actions()][:1]
            ed.suggestions["Templo"] = ["Tiemplo"]
            ed.show_late_suggestions("Templo")
            late = [a.text() for a in ed.context.actions()][:2]
            more = [a.text() for a in ed.context.actions()]
            ed.context.close()
            x, y = center("Segundo")  # un párrafo, ya editado: comentario y volver al original
            ed.web_menu(QPoint(round(x), round(y)))
            wait_for(lambda: "Comentario…" in [a.text() for a in ed.context.actions()], 5)
            paragraph = [a.text() for a in ed.context.actions()]
            ed.context.close()
            ed.win.done(0)
        finally:
            window.close()
    assert painted and html_clean, (painted, html_clean)
    assert at_word["word"] == "cielo" and clicked == ["Palabra dudosa"], (at_word, at_issue, clicked)
    assert "firmamento" in text and "Segundo párrafo & más. Añadido." in text, text
    assert gone and found_change, (gone, found_change)
    assert waiting == ["Buscando sugerencias…"] and late[0] == "Tiemplo", (waiting, late)
    assert "Comentario…" not in more, more  # un título: sin comentario
    assert "Comentario…" in paragraph and "Volver al original" in paragraph, paragraph


def test_websheet_closed_while_loading_does_not_paint_marks():
    """Cerrar el editor mientras la hoja web carga (Cancelar deprisa, caos semilla 7): la carga que acaba después
    no pinta marcas con las acciones del editor ya borradas («Algo falló» de libshiboken)."""
    import shiboken6

    from lnc.motor import convert
    errors = []
    with with_chromium():
        src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
        root, window = visible_window()
        hook = sys.excepthook  # el de la ventana (on_error), que se pone al crearla
        sys.excepthook = lambda *exc: errors.append(repr(exc[1]))
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = window.book.candidates[2]
            window.tree.selection_set(str(k))
            ed = web_editor(window, k)
            closed = []

            def close_now(ok):
                # recién cargada, con SHEET_JS aún por contestar: al borrarse la página, Chromium contesta igual
                if not closed:
                    closed.append(ok)
                    ed.win.done(0)
                    shiboken6.delete(ed.win)
            ed.web.loadFinished.connect(close_now)
            ed.load_web(active=True)
            wait_for(lambda: closed, 15)
            wait_for(lambda: errors, 1)
        finally:
            sys.excepthook = hook
            window.close()
    assert closed and errors == [], (closed, errors)


def test_websheet_find_read_sync_draft_and_cancel():
    """El resto del editor en la hoja web: el panel del original sigue al párrafo del cursor aunque se haya escrito
    uno nuevo antes, y un clic en el original lleva el cursor de la web a ese párrafo; leer en voz alta va párrafo a
    párrafo con su fondo; buscar sigue en el capítulo siguiente y reemplazar cambia el resultado elegido; el borrador
    guarda lo escrito en la web (también de otro capítulo) y cancelar pregunta antes de descartarlo."""
    from lnc.ventana import app
    from lnc.editor import texteditor
    from lnc.util import sidefiles
    from lnc.editor import editor
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QPushButton

    class FakeSpeaker(QObject):
        done, failed = Signal(), Signal(str)
        said = []

        def say(self, text):
            self.said.append(text)

        def stop(self):
            pass

    original = texteditor.language_tools.Speaker, app.messagebox.askyesno
    asked = []
    texteditor.language_tools.Speaker = FakeSpeaker
    app.messagebox.askyesno = lambda title, message, **_: asked.append(message) or False
    with with_chromium():
        src = sigil_epub(TMP / "Sigil hoja web A3.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            blocks = window.book.blocks
            k = window.book.candidates[2]
            third = next(n for n, b in enumerate(blocks) if b.html.startswith("Tercero"))
            fourth = next(n for n, b in enumerate(blocks) if b.html.startswith("Cuarto"))
            window.tree.selection_set(str(k))
            ed = web_editor(window, k)
            # la hoja web sale sola al abrir el editor (A4), en cuanto está dibujada: hasta entonces, la de Qt
            assert wait_for(lambda: ed.web.loaded), "la hoja web no cargó"
            swapped = ed.web.isVisibleTo(ed.win) and not ed.sheet.isVisibleTo(ed.win)
            # una ilustración no se arrastra (a otro programa, ni dentro del capítulo)
            dragged = js(ed.web, "(function(){var f=document.createElement('figure');f.className='lnc-obj';"
                                 "var i=document.createElement('img');f.appendChild(i);"
                                 "document.getElementById('lnc-sheet').appendChild(f);"
                                 "var e=new DragEvent('dragstart',{bubbles:true,cancelable:true});i.dispatchEvent(e);"
                                 "f.remove();return e.defaultPrevented;})()")
            here = "(function(){var b=getSelection().anchorNode;while(b&&b.parentNode&&b.parentNode.id!=='lnc-sheet')" \
                   "b=b.parentNode;return b&&b.textContent?b.textContent.trim():'';})()"
            # un párrafo nuevo arriba y el cursor en «Cuarto.»: la hoja de Qt (el panel) va a su párrafo
            js(ed.web, "(function(){var p=document.querySelector('#lnc-sheet p');var r=document.createRange();"
                       "r.setStart(p,0);r.collapse(true);var s=getSelection();s.removeAllRanges();s.addRange(r);"
                       "document.execCommand('insertText',false,'Nuevo arriba.');document.execCommand('insertParagraph');"
                       "return true;})()")
            js(ed.web, "lnc.select(Array.from(document.getElementById('lnc-sheet').children).findIndex(b=>b.textContent"
                       ".startsWith('Cuarto')),0,0)")
            synced = wait_for(lambda: editor.source_of(ed.sheet.textCursor().block()) == fourth, 15)
            ed.go_block(third)  # clic en el original
            back = wait_for(lambda: js(ed.web, here).startswith("Tercero"), 15)
            # leer en voz alta desde el cursor: «Tercero.», luego el siguiente con texto
            ed.toggle_reading()
            wait_for(lambda: FakeSpeaker.said, 15)
            ed.speaker.done.emit()
            wait_for(lambda: len(FakeSpeaker.said) >= 2, 15)
            reading = js(ed.web, "(function(){var h=CSS.highlights.get('lnc-reading');return h?h.size:0;})()")
            ed.stop_reading()
            said = list(FakeSpeaker.said)
            # buscar desde «Tercero»: el resultado está en el capítulo 2, que se abre en la hoja web
            ed.show_find_bar(False)
            ed.find_entry.setText("párrafo")
            ed.find(1)
            other = wait_for(lambda: ed.current != window.section_bounds(k) and ed.web.loaded
                             and js(ed.web, "getSelection().toString()") == "párrafo", 10)
            ed.replace_entry.setText("parágrafo")
            ed.replace_one()
            replaced = wait_for(lambda: "Quinto parágrafo." in js(ed.web, "document.getElementById('lnc-sheet')"
                                                                          ".innerText"), 15)
            focused = []  # cerrar la barra devuelve el foco a la hoja web, no a la de Qt (oculta: se escribía a ciegas)
            ed.web.setFocus, ed.sheet.setFocus = lambda: focused.append("web"), lambda: focused.append("qt")
            next(b for b in ed.find_frame.findChildren(QPushButton) if b.text() == "✕").click()
            del ed.web.setFocus, ed.sheet.setFocus
            dirty = wait_for(lambda: ed.dirty(), 15)
            draft = sidefiles.draft_path(src)
            tries = []  # con carga, Chromium contesta tarde: el borrador se vuelve a pedir cada medio segundo

            def drafted_now():
                if len(tries) % 25 == 0:
                    ed.write_draft()
                tries.append(1)
                return draft.exists() and all(w in draft.read_text(encoding="utf-8") for w in ("parágrafo", "Nuevo arriba."))
            drafted = wait_for(drafted_now, 30)
            why = (draft.read_text(encoding="utf-8")[:400] if draft.exists() else "sin borrador", ed.note.text(),
                   ed.web_on, ed.current)
            ed.cancel()
            wait_for(lambda: asked, 15)
            still = ed.win.isVisible()
            ed.win.done(0)
        finally:
            texteditor.language_tools.Speaker, app.messagebox.askyesno = original
            window.close()
    assert synced and back, (synced, back)
    assert said[:2] == ["Tercero.", "Subparte"] and reading == 1, (said, reading)
    assert other and replaced, (other, replaced)
    assert dirty and drafted, (dirty, drafted, why)
    assert "web" in focused and "qt" not in focused, focused
    assert asked and still, (asked, still)  # preguntó y, al decir que no, el editor sigue abierto
