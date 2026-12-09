import json
import os
import re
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
            # y la hoja web recargada: a medio cargar flush_web no vuelca (pisaría el capítulo con el DOM viejo)
            wait_for(lambda: "MEDIO" not in ed.sheet.dumped() and not ed.web_busy and ed.web.loaded
                     and ed.web_base is not None, 10)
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
    # una respuesta, nunca la espera eterna: None si murió antes, o la de verdad si contestó antes del kill (lento)
    assert len(asked) == 1 and not on and "Chromium" in note, (asked, on, note)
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


def test_websheet_table_rows_show_their_cells_and_come_back_as_lines():
    """En la hoja web una fila de tabla salía como texto con « | » en letra de máquina: ahora cada celda va en su
    caja (con su alineación) y la « | », escondida entre ellas. Lo que Chromium devuelve (con un texto escrito en una
    celda) vuelve a ser la línea con sus « | », sin las cajas."""
    from lnc.editor import websheet
    from lnc.editor.websheet import markup

    line = "<tabla cabecera alinear-ic sin-verticales>Nivel | <i>5</i>"
    shown = markup._element(line, {}, "hoja.xhtml")
    assert shown == ('<p class="tabla cabecera alinear-ic sin-verticales"><span class="lnc-cell">Nivel</span>'
                     '<span class="lnc-bar" contenteditable="false"> | </span>'
                     '<span class="lnc-cell" style="text-align: center"><i>5</i></span></p>'), shown
    assert "lnc-cell" not in markup._element("Un párrafo normal.", {}, "hoja.xhtml")
    page = websheet.page([line], {})
    assert "display: flex" in page and 'class="lnc-bar"' in page
    # la hoja es XHTML: un «<» en su CSS (un comentario con <p>) rompía la página entera
    assert "<" not in markup.SHEET_CSS and "&" not in markup.SHEET_CSS
    inner = shown[shown.index(">") + 1:-len("</p>")].replace("Nivel", "Nivel máximo")  # escrito en la celda
    dumped = json.dumps([{"tag": "p", "attrs": {"class": "tabla cabecera alinear-ic sin-verticales"},
                          "html": inner, "token": ""},
                         {"tag": "p", "attrs": {"class": "tabla"}, "html": '<span class="lnc-cell"></span>'
                          '<span class="lnc-bar" contenteditable="false"> | </span><span class="lnc-cell">x</span>',
                          "token": ""}])
    assert websheet.lines_of(dumped) == ("<tabla cabecera alinear-ic sin-verticales>Nivel máximo | <i>5</i>"
                                         "\n\n<tabla>| x"), websheet.lines_of(dumped)


def test_websheet_table_rowspans_keep_column_widths_and_covered_rows():
    from lnc.editor import websheet
    from lnc.qt import qtk

    lines = ["<tabla alto-2 anchos-35-65>A|B", "<tabla>C", "Entre tablas.",
             "<tabla unir-2 alto-2>Todo", "<tabla>"]
    with with_chromium() as webview:
        qtk.app()
        view = webview.WebSheet()
        try:
            view.resize(500, 300)
            view.show()
            view.load_sheet({}, "hoja.xhtml", websheet.page(lines, {}))
            assert wait_for(lambda: view.loaded)
            assert websheet.lines_of(view.initial_dump, lines).split("\n\n") == lines
            geometry = js(view, "(function(){var r=document.getElementById('lnc-sheet').children;"
                          "var b=r[0].lastElementChild,c=r[1].lastElementChild,h=r[1].firstElementChild;"
                          "return JSON.stringify([b.getBoundingClientRect().left,c.getBoundingClientRect().left,"
                          "h.getAttribute('contenteditable'),r[4].childElementCount]);})()")
            x_b, x_c, editable, cells = json.loads(geometry)
            assert abs(x_b - x_c) < 1 and editable == "false" and cells == 1
            dumped = js(view, "document.querySelectorAll('.lnc-cell')[2].textContent='C editada';window.lnc.dump()")
            assert websheet.lines_of(dumped, lines).split("\n\n") == [lines[0], "<tabla>C editada", *lines[2:]]
        finally:
            view.close()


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


def test_websheet_clean_hr_newlines_spans_sources_and_zip_cache():
    """lines_of conserva <hr/>, clean() colapsa saltos y desenvuelve <span> anidados sin cruzar etiquetas,
    sources() sanea <head>/<body>, no falla con [Ilustración N] sin imagen y cachea el zip por (ruta, mtime, tamaño)."""
    import zipfile
    from lnc.editor import websheet
    from lnc.editor.websheet import markup

    # <hr/> sobrevive al volcado
    dumped_hr = json.dumps([
        {"tag": "p", "attrs": {}, "html": "Antes", "token": ""},
        {"tag": "hr", "attrs": {}, "html": "", "token": ""},
        {"tag": "p", "attrs": {}, "html": "Después", "token": ""},
    ])
    assert websheet.lines_of(dumped_hr) == "Antes\n\n<hr/>\n\nDespués", websheet.lines_of(dumped_hr)

    # \n en innerHTML y <span> anidados no rompen editor.from_code
    dumped_complex = json.dumps([
        {"tag": "p", "attrs": {}, "html": "Primera\nsegunda", "token": ""},
        {"tag": "p", "attrs": {}, "html": '<span>a <i><span style="color: red">b</span></i></span>', "token": ""},
    ])
    got = websheet.lines_of(dumped_complex)
    assert "Primera segunda" in got and '<i><span style="color: red">b</span></i>' in got, got

    # [Ilustración 0] sobre un bloque sin imagen no lanza TypeError
    empty_book = convert.Book("T", "", b"", [convert.Block("p", 1, "texto", image=None)], [], origin=None)
    files, objects, *_ = websheet.sources(empty_book, 0, 1, ["[Ilustración 0]"], {})
    assert "[Ilustración 0]" in objects and objects["[Ilustración 0]"][0] is None, objects

    # sources() sanea <script>, <base>, <meta http-equiv>, onload= y cachea lecturas del zip
    src = sigil_epub(TMP / "Sigil cache.epub")
    dirty_epub = TMP / "Sigil sucio.epub"
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(dirty_epub, "w") as b:
        for info in a.infolist():
            data = a.read(info)
            if info.filename.endswith("capitulo01.xhtml"):
                data = data.replace(
                    b"</head>",
                    b'<script>alert(1)</script><base href="https://evil.example/"/>'
                    b'<meta http-equiv="refresh" content="0;url=https://evil.example/"/></head>',
                ).replace(b"<body>", b'<body class="ok" onload="alert(2)">')
            b.writestr(info, data)
    book = convert.analyze(dirty_epub)
    k = next(c for c in book.candidates if book.blocks[c].title.startswith("Capítulo 1"))
    opens = []
    real_zip = markup.zipfile.ZipFile

    class CountingZip(real_zip):
        def __init__(self, *args, **kwargs):
            opens.append(args[0])
            super().__init__(*args, **kwargs)

    markup._ZIP_CACHE = (None, None)
    markup.zipfile.ZipFile = CountingZip
    try:
        _, _, _, head1, body1 = websheet.sources(book, k, k + 3, ["Hola"], {})
        _, _, _, head2, body2 = websheet.sources(book, k, k + 3, ["Hola"], {})
    finally:
        markup.zipfile.ZipFile = real_zip
    assert len(opens) == 1, f"se releyó el zip {len(opens)} veces"
    assert "<script" not in head1.lower() and "<base" not in head1.lower() and "http-equiv" not in head1.lower(), head1
    assert "onload" not in body1.lower() and 'class="ok"' in body1, body1
    assert head1 == head2 and body1 == body2


def test_websheet_paste_creates_qt_tables():
    from PySide6.QtGui import QTextTable

    def paste(html_text, plain_text):
        return ("(function(){var sheet=document.getElementById('lnc-sheet'); sheet.focus();"
                "var p=Array.from(sheet.querySelectorAll('p')).find(e=>e.textContent.startsWith('Tercero'));"
                "var r=document.createRange();r.selectNodeContents(p);r.collapse(false);"
                "var s=getSelection();s.removeAllRanges();s.addRange(r);var dt=new DataTransfer();"
                f"dt.setData('text/html', {json.dumps(html_text)});"
                f"dt.setData('text/plain', {json.dumps(plain_text)});"
                "sheet.dispatchEvent(new ClipboardEvent('paste', {clipboardData: dt, cancelable: true}));"
                "return 1})()")

    with with_chromium():
        src = sigil_epub(TMP / "Sigil pegar tablas.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            ed = web_editor(window, k)
            html_text = "<table><tr><th>Nombre</th><th>Nivel</th></tr><tr><td><b>Aria</b></td><td>5</td></tr></table>"
            js(ed.web, paste(html_text, "Texto\ttabulado"))
            assert wait_for(lambda: "<tabla><b>Aria</b> | 5" in ed.sheet.dumped() and not ed.web_busy, 10)
            assert "<tabla cabecera>Nombre | Nivel" in ed.sheet.dumped()

            js(ed.web, paste("", "Clase\tNivel\nMaga\t7"))
            assert wait_for(lambda: "<tabla>Maga | 7" in ed.sheet.dumped() and not ed.web_busy, 10)
            assert "<tabla>Clase | Nivel" in ed.sheet.dumped()
            tables = [frame for frame in ed.sheet.document().rootFrame().childFrames() if isinstance(frame, QTextTable)]
            assert [(table.rows(), table.columns()) for table in tables] == [(2, 2), (2, 2)]
            ed.win.done(0)
        finally:
            window.close()


def test_websheet_paste_html5_sanitizes_token_and_escapes_href():
    """Hoja web (XHTML): pegar HTML5 de navegador/Word (<meta>, <br>, &nbsp;, href con &) no falla con SyntaxError;
    un data-token externo sin .lnc-obj ni formato válido no inyecta marcas en la hoja."""
    def paste(html_text):
        return ("(function(){var dt=new DataTransfer(); dt.setData('text/html', " + json.dumps(html_text) + ");"
                "dt.setData('text/plain', 'fallback'); document.getElementById('lnc-sheet').dispatchEvent("
                "new ClipboardEvent('paste', {clipboardData: dt, bubbles: true, cancelable: true})); return 1})()")

    with with_chromium():
        src = sigil_epub(TMP / "Sigil html5 paste.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            ed = web_editor(window, k)
            js(ed.web, "(function(){var p=Array.from(document.querySelectorAll('#lnc-sheet p')).find("
                       "e=>e.textContent.startsWith('Tercero'));var r=document.createRange();r.selectNodeContents(p);"
                       "r.collapse(false);var s=getSelection();s.removeAllRanges();s.addRange(r);return 1})()")
            js(ed.web, paste('<meta charset="utf-8"><p>Pegado<br><b>HTML5</b>&nbsp;'
                             '<a href="https://ejemplo.com/?a=1&b=2">web</a></p>'))
            pasted_ok = wait_for(lambda: "HTML5" in (js(ed.web, "document.getElementById('lnc-sheet').innerText") or ""), 5)
            # data-token falso desde fuera no debe convertirse en título ni en objeto
            js(ed.web, paste('<p>Texto <span data-token="# Falso">normal</span></p>'))
            flushed = []
            ed.flush_web(lambda: flushed.append(True))
            wait_for(lambda: flushed, 5)
            dumped = editor_dump(ed)
            ed.win.done(0)
        finally:
            window.close()
    assert pasted_ok, "pegar HTML5 falló en el documento XHTML"
    assert 'href="https://ejemplo.com/?a=1&amp;b=2"' in dumped or 'href="https://ejemplo.com/?a=1&b=2"' in dumped, dumped
    assert "# Falso" not in dumped and "<b>HTML5</b>" in dumped, dumped


def test_websheet_chapter_switch_and_live_sync_never_overwrite_or_lose_edits():
    """Ni un volcado tardío ni un flush_web mientras carga sobreescriben otro capítulo; además sync_web_live actualiza
    web_base para que editar en Qt y deshacer luego en la hoja web no se pierda al volcar."""
    from PySide6.QtGui import QTextCursor
    with with_chromium():
        src = sigil_epub(TMP / "Sigil carreras.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k1 = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            k2 = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 2"))
            ed = web_editor(window, k1)
            cap1_dump = js(ed.web, "lnc.dump()")

            # 1) Simular cambio al capítulo 2 y flush_web antes de que termine load_web + take_web tardío del cap 1
            ed.open_section(*window.section_bounds(k2))
            assert wait_for(lambda: ed.current == window.section_bounds(k2) and ed.web.loaded, 15)
            cap2_before = editor_dump(ed)
            # Simula que web todavía carga (loaded=False, web_base=None) y llega un flush_web: no debe pisar cap 2
            ed.web.loaded = False
            ed.web_base = None
            called = []
            ed.flush_web(lambda: called.append(True))
            wait_for(lambda: called, 5)
            # Simula también un take_web tardío cuya web_section pertenece al capítulo 1
            ed.web_section = window.section_bounds(k1)
            ed.take_web(cap1_dump)
            cap2_after = editor_dump(ed)
            ed.web_section = ed.current
            ed.load_web(active=False)
            assert wait_for(lambda: ed.web.loaded and not ed.web_on, 10)

            # 2) sync_web_live actualiza web_base: editar en Qt, entrar a la web y volver al texto original debe guardarse
            orig_block = next(b for b in ed.blocks() if "Quinto" in b.text())
            c = QTextCursor(orig_block)
            c.movePosition(QTextCursor.MoveOperation.EndOfBlock)
            c.insertText(" EditadoQt")
            assert wait_for(lambda: "EditadoQt" in (js(ed.web, "document.getElementById('lnc-sheet').innerText") or ""), 5)
            ed.activate_web()
            assert wait_for(lambda: ed.web_on and ed.web.loaded, 5)
            js(ed.web, "(function(){var p=Array.from(document.querySelectorAll('#lnc-sheet p')).find("
                       "e=>e.textContent.includes('EditadoQt'));p.textContent=p.textContent.replace(' EditadoQt','');"
                       "return 1})()")
            done = []
            ed.flush_web(lambda: done.append(True))
            wait_for(lambda: done, 5)
            reverted = "EditadoQt" not in editor_dump(ed)

            # 3) web_text con código roto avisa al usuario con self.tell en español
            bad = ed.web_text(json.dumps([{"tag": "p", "attrs": {}, "html": "<i>sin cerrar", "token": ""}]))
            warned = bad is None and "hoja web" in ed.note.text().lower()
            ed.win.done(0)
        finally:
            window.close()
    assert cap2_after == cap2_before and "Quinto" in cap2_after, (cap2_before, cap2_after)
    assert reverted, "sync_web_live dejó web_base obsoleto y se perdió la vuelta al texto original"
    assert warned, "web_text no avisó al usuario al fallar el volcado"


def test_websheet_empty_paragraph_mapping_picture_reload_and_visual_sync():
    """Párrafos vacíos en WebSheet no desplazan home ni on_sheet ni marcas; clic derecho en ilustración devuelve su
    token; change_picture recarga la web; web_menu busca ortografía sin distinguir mayúsculas; lncDiff tiene tope."""
    from PySide6.QtCore import QPoint
    import shiboken6
    with with_chromium():
        src = sigil_epub(TMP / "Sigil mapeo y visual.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            ed = web_editor(window, k)

            # 1) Insertar párrafo vacío al principio: home de «Tercero.» y on_sheet siguen apuntando al párrafo correcto
            js(ed.web, "(function(){var s=document.getElementById('lnc-sheet');var e=document.createElement('p');"
                       "e.innerHTML='<br/>';s.insertBefore(e,s.firstChild);lnc.rehome();return 1})()")
            js(ed.web, "(function(){var p=Array.from(document.querySelectorAll('#lnc-sheet p')).find("
                       "e=>e.textContent.startsWith('Tercero'));var r=document.createRange();r.selectNodeContents(p);"
                       "var g=getSelection();g.removeAllRanges();g.addRange(r);return 1})()")
            ed.do("toggle_center")
            centered_tercero = wait_for(
                lambda: any(x.startswith("<center>") and "Tercero" in x for x in editor_dump(ed).split("\n\n")), 10)
            ed.do("toggle_small_caps")  # on_sheet sobre el mismo párrafo: el vacío inicial no lo desplaza
            assert wait_for(lambda: not ed.web_busy and ed.web.loaded, 10)
            centered_tercero = centered_tercero and any(
                x.startswith("<center>") and "<sc>" in x and "Tercero" in x for x in editor_dump(ed).split("\n\n"))

            # 2) Clic derecho sobre <figure class="lnc-obj"> devuelve su token
            fig_xy = json.loads(js(ed.web, "(function(){var f=document.querySelector('#lnc-sheet figure.lnc-obj');"
                                           "f.scrollIntoView({block:'center'});var b=f.getBoundingClientRect();"
                                           "return JSON.stringify([Math.round(b.left+b.width/2),Math.round(b.top+b.height/2)]);})()"))
            at_fig = json.loads(js(ed.web, f"lnc.at({fig_xy[0]}, {fig_xy[1]})") or "{}")
            has_fig_token = at_fig.get("token", "").startswith("[Ilustración ")

            # 3) web_menu reconoce palabra desconocida sin distinguir mayúsculas («templo» vs «Templo»)
            ed.unknown |= {"templo"}
            ed.suggestions["templo"] = ["tiemplo"]
            t_xy = json.loads(js(ed.web, "(function(){var w=document.createTreeWalker(document.getElementById('lnc-sheet'),4),n;"
                                         "while((n=w.nextNode())){var i=n.data.indexOf('Templo');if(i>=0){var r=document.createRange();"
                                         "r.setStart(n,i+1);r.setEnd(n,i+2);r.startContainer.parentElement.scrollIntoView({block:'center'});"
                                         "var b=r.getBoundingClientRect();return JSON.stringify([Math.round(b.left+b.width/2),Math.round(b.top+b.height/2)]);}}"
                                         "return '[0,0]';})()"))
            ed.web_menu(QPoint(t_xy[0], t_xy[1]))
            menu_ok = wait_for(lambda: getattr(ed, "context", None) is not None and shiboken6.isValid(ed.context)
                               and any(a.text() == "tiemplo" for a in ed.context.actions()), 5)
            if getattr(ed, "context", None) is not None and shiboken6.isValid(ed.context):
                ed.context.close()

            # 4) tope de lncDiff en párrafos gigantes (no cuelga ni dispara OOM)
            big_ops = json.loads(js(ed.web, "JSON.stringify(lncDiff('a '.repeat(2000), 'b '.repeat(2000)))") or "[]")
            capped = len(big_ops) == 1 and big_ops[0][0] == "add"

            # 5) change_picture invalida web_rev y recarga la Hoja web cuando solo está mostrando la hoja
            pic_k = next(n for n, b in enumerate(window.book.blocks) if b.kind == "image" and n >= k)
            ed.web_done()
            old_loads = ed.web.loads
            saved_replace = window.replace_image
            window.replace_image = lambda idx, parent=None: True
            try:
                ed.change_picture(pic_k)
            finally:
                window.replace_image = saved_replace
            reloaded = wait_for(lambda: ed.web.loads > old_loads and ed.web.loaded, 10)
            ed.win.done(0)
        finally:
            window.close()
    assert centered_tercero, "un párrafo vacío desplazó on_sheet al párrafo equivocado"
    assert has_fig_token, at_fig
    assert menu_ok, "web_menu no reconoció la palabra desconocida con distinta mayúscula"
    assert capped, big_ops
    assert reloaded, "change_picture no recargó la hoja web con la imagen nueva"


def test_websheet_live_splice_keeps_qt_nonbreaking_space():
    from PySide6.QtGui import QTextCursor
    from lnc.editor.texteditor import WEB_TAB
    from tests.helpers import editor_on

    with with_chromium():
        blocks = [convert.Block("heading", 1, "Capítulo"), convert.Block("p", 1, "Uno dos.")]
        _, window, ed = editor_on(blocks, [0])
        try:
            ed.side_tabs.setCurrentIndex(WEB_TAB)
            assert wait_for(lambda: ed.web.loaded and not ed.web_on)
            block = ed.sheet.document().lastBlock()
            cursor = QTextCursor(block)
            cursor.setPosition(block.position() + 3)
            cursor.movePosition(QTextCursor.MoveOperation.NextCharacter, QTextCursor.MoveMode.KeepAnchor)
            cursor.insertText("\u00a0")
            assert "Uno\u00a0dos." in editor_dump(ed)
            ed.sync_web_live()
            ed.activate_web()
            assert js(ed.web, "document.querySelector('#lnc-sheet p').textContent") == "Uno\u00a0dos."
            done = []
            ed.flush_web(lambda: done.append(True))
            assert wait_for(lambda: done)
            assert "Uno\u00a0dos." in editor_dump(ed)
        finally:
            ed.win.done(0)
            window.close()


def test_websheet_command_keeps_index_after_break_with_id():
    from lnc.editor.texteditor import WEB_TAB
    from tests.helpers import editor_on

    with with_chromium():
        blocks = [convert.Block("heading", 1, "Capítulo"), convert.Block("p", 1, '<br id="marca"/>'),
                  convert.Block("p", 1, "Siguiente.")]
        _, window, ed = editor_on(blocks, [0])
        try:
            ed.side_tabs.setCurrentIndex(WEB_TAB)
            assert wait_for(lambda: ed.web.loaded)
            ed.activate_web()
            assert wait_for(lambda: ed.web_on and ed.web.loaded)
            assert js(ed.web, "lnc.select(2, 0, 10)")
            ed.do("toggle_center")
            assert wait_for(lambda: "<center>Siguiente." in editor_dump(ed), 10)
            title, anchor, paragraph = editor_dump(ed).split("\n\n")
            assert title == "# Capítulo" and anchor in ('<br id="marca"/>', '<br id="marca" />'), (title, anchor)
            assert paragraph == "<center>Siguiente.", paragraph
        finally:
            ed.win.done(0)
            window.close()


def test_websheet_dump_preserves_nested_self_closing_span():
    from lnc.editor import websheet

    dumped = json.dumps([{"tag": "p", "attrs": {}, "html": '<span><span id="marca"/>Texto</span>', "token": ""}])
    assert websheet.lines_of(dumped) == '<span id="marca"/>Texto'


def test_websheet_draft_ignores_late_dump_after_chapter_change():
    from lnc.util import sidefiles

    with with_chromium():
        src = sigil_epub(TMP / "Sigil borrador tardío.epub")
        _, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            first, second = [k for k in window.book.candidates if window.book.blocks[k].title.startswith("Capítulo")][:2]
            ed = web_editor(window, first)
            assert ed.web_on and ed.web.loaded
            ed.web_poll.stop()
            section = ed.current
            delayed = []
            call = ed.web.call
            ed.web.call = lambda name, *args, done=None: delayed.append(done)
            try:
                ed.write_draft()
            finally:
                ed.web.call = call
            assert len(delayed) == 1
            ed.open_section(*window.section_bounds(second))
            assert wait_for(lambda: ed.current != section and ed.web.loaded)
            path = sidefiles.draft_path(src)
            fresh = editor_dump(ed) + "\n\nEdición del segundo."
            ed.write_draft(fresh)
            before = json.loads(path.read_text(encoding="utf-8"))
            assert before["pages"][0]["start"] == ed.current[0]
            delayed[0](json.dumps([{"tag": "p", "attrs": {}, "html": "Edición tardía del primero.", "token": ""}]))
            assert json.loads(path.read_text(encoding="utf-8")) == before
            ed.win.done(0)
        finally:
            window.close()


def test_websheet_native_alignment_undo_and_dump_match_qt():
    """Alineación nativa en la hoja web (toggle_center, toggle_right, set_align, toggle_justify): usa execCommand sin
    pasar por on_sheet ni web_to_sheet, se deshace con Ctrl+Z en Chromium y el volcado produce exactamente la misma
    línea que la hoja Qt, sin style="text-align:…" sueltos en párrafos normales."""
    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from lnc.editor import websheet

    # Normalización directa de lines_of (sin style sueltos en párrafos simples o en marco)
    dumped_align = json.dumps([
        {"tag": "p", "attrs": {"style": "text-align: center;"}, "html": "Centrado", "token": ""},
        {"tag": "p", "attrs": {"style": "text-align: right;"}, "html": "Derecha", "token": ""},
        {"tag": "p", "attrs": {"class": "center", "style": "text-align: left;"}, "html": "Vuelve", "token": ""},
        {"tag": "p", "attrs": {"class": "marco", "style": "text-align: center;"}, "html": "Caja", "token": ""},
        {"tag": "p", "attrs": {"style": "text-align: justify;"}, "html": "Justo", "token": ""},
    ])
    assert websheet.lines_of(dumped_align) == (
        "<center>Centrado\n\n<derecha>Derecha\n\nVuelve\n\n<marco centro>Caja\n\n"
        '<p style="text-align: justify">Justo'
    ), websheet.lines_of(dumped_align)

    with with_chromium():
        src = sigil_epub(TMP / "Sigil alineacion nativa.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))

            # Referencia exacta de la hoja Qt sobre «Segundo párrafo»
            qt_ed = window.edit_text()
            qt_ed.open_section(*window.section_bounds(k))

            def qt_line_after(action, *args):
                c = qt_ed.sheet.document().find("Segundo párrafo")
                qt_ed.sheet.setTextCursor(c)
                getattr(qt_ed.sheet, action)(*args)
                line = next(x for x in editor_dump(qt_ed).split("\n\n") if "Segundo párrafo" in x)
                qt_ed.sheet.undo()
                return line

            qt_center = qt_line_after("toggle_center")
            qt_right = qt_line_after("toggle_right")
            qt_justify = qt_line_after("toggle_justify")
            qt_ed.win.done(0)

            ed = web_editor(window, k)
            on_sheet_calls, web_to_sheet_calls = [], []
            orig_on_sheet, orig_web_to_sheet = ed.on_sheet, ed.web_to_sheet
            ed.on_sheet = lambda fn: (on_sheet_calls.append(fn), orig_on_sheet(fn))
            ed.web_to_sheet = lambda then: (web_to_sheet_calls.append(then), orig_web_to_sheet(then))
            try:
                def pick(prefix):
                    assert js(ed.web, "(function(t){var s=document.getElementById('lnc-sheet');"
                                      "var p=Array.prototype.find.call(s.children,function(b){return b.textContent.startsWith(t)});"
                                      "if(!p)return false;var r=document.createRange();r.setStart(p.firstChild,0);r.collapse(true);"
                                      "var g=getSelection();g.removeAllRanges();g.addRange(r);s.focus();return true;})(%s)" % json.dumps(prefix))

                def line_of(prefix):
                    return next(x for x in editor_dump(ed).split("\n\n") if prefix in x)

                # 1) toggle_center nativo + Ctrl+Z en la web
                pick("Segundo párrafo")
                ed.do("toggle_center")
                assert wait_for(lambda: line_of("Segundo párrafo") == qt_center, 5), (line_of("Segundo párrafo"), qt_center)
                ed.web.setFocus()
                QTest.keyClick(ed.web.focusProxy() or ed.web, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
                assert wait_for(lambda: line_of("Segundo párrafo") == "Segundo párrafo & más.", 5), line_of("Segundo párrafo")

                # 2) toggle_right nativo + set_align(None) sin style suelto
                pick("Segundo párrafo")
                ed.do("toggle_right")
                assert wait_for(lambda: line_of("Segundo párrafo") == qt_right, 5), (line_of("Segundo párrafo"), qt_right)
                ed.do("set_align", None)
                assert wait_for(lambda: line_of("Segundo párrafo") == "Segundo párrafo & más.", 5), line_of("Segundo párrafo")

                # 3) toggle_justify nativo + Ctrl+Z
                pick("Segundo párrafo")
                ed.do("toggle_justify")
                assert wait_for(lambda: line_of("Segundo párrafo") == qt_justify, 5), (line_of("Segundo párrafo"), qt_justify)
                ed.web.setFocus()
                QTest.keyClick(ed.web.focusProxy() or ed.web, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
                assert wait_for(lambda: line_of("Segundo párrafo") == "Segundo párrafo & más.", 5), line_of("Segundo párrafo")

                assert on_sheet_calls == [] and web_to_sheet_calls == [], (on_sheet_calls, web_to_sheet_calls)
            finally:
                ed.on_sheet, ed.web_to_sheet = orig_on_sheet, orig_web_to_sheet
                ed.win.done(0)
        finally:
            window.close()


def test_css_panel_live_preview_updates_websheet_and_cancel_restores():
    """Panel acoplado de CSS con Chromium: un cambio válido se refleja en vivo en la Hoja web tras el temporizador
    y Cancelar devuelve el estilo original."""
    with with_chromium():
        src = sigil_epub(TMP / "Sigil css vivo.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            ed = web_editor(window, k)
            ed.toggle_files()
            ed.show_file("OEBPS/Styles/style.css")
            parts = ed.css_panel.parts
            orig_color = js(ed.web, "getComputedStyle(document.querySelector('#lnc-sheet p')).color")
            parts["code"].setPlainText(parts["code"].toPlainText() + "\np { color: rgb(220, 20, 60); }\n")
            loads_before = ed.web.loads
            assert parts["preview"]()
            assert wait_for(lambda: ed.web.loads > loads_before and ed.web.loaded, 10)
            live_color = js(ed.web, "getComputedStyle(document.querySelector('#lnc-sheet p')).color")
            # Comprueba también que la pestaña «EPUB» recibe el CSS provisional y se actualiza en vivo
            ed.side_tabs.setCurrentIndex(1)
            assert wait_for(lambda: ed.side_web.loads >= 1, 10)
            epub_live_color = js(ed.side_web, "getComputedStyle(document.querySelector('p')).color")
            ed.side_tabs.setCurrentIndex(2)
            assert wait_for(lambda: ed.web.loaded, 10)
            loads_before = ed.web.loads
            parts["cancel"].click()
            assert wait_for(lambda: ed.web.loads > loads_before and ed.web.loaded, 10)
            restored_color = js(ed.web, "getComputedStyle(document.querySelector('#lnc-sheet p')).color")
            ed.win.done(0)
        finally:
            window.close()
    assert live_color == "rgb(220, 20, 60)" and epub_live_color == "rgb(220, 20, 60)", (orig_color, live_color, epub_live_color)
    assert restored_color == orig_color, (orig_color, restored_color)


def test_websheet_find_and_selection_after_an_emoji():
    """Chromium cuenta en UTF-16 (un emoji ocupa dos) y Python en caracteres: tras un emoji, buscar en la hoja web
    elegía dos letras de más a la izquierda, y la selección pasaba corrida de una hoja a otra."""
    from PySide6.QtGui import QTextCursor
    with with_chromium():
        src = sigil_epub(TMP / "Sigil emoji buscar.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            ed = web_editor(window, window.book.candidates[2])
            assert wait_for(lambda: ed.web.loaded), "la hoja web no cargó"
            js(ed.web, "(function(){var p=document.querySelector('#lnc-sheet p');var r=document.createRange();"
                       "r.setStart(p,0);r.collapse(true);var s=getSelection();s.removeAllRanges();s.addRange(r);"
                       "document.execCommand('insertText',false,'😀😀 Hola mundo. ');return true;})()")
            ed.show_find_bar(False)
            ed.find_entry.setText("mundo")
            ed.find(1)
            found = wait_for(lambda: js(ed.web, "getSelection().toString()") == "mundo", 10)
            picked = js(ed.web, "getSelection().toString()")
            got = []  # la selección de la web pasa a la hoja de Qt
            ed.web_to_sheet(lambda: got.append(ed.sheet.textCursor().selectedText()))
            wait_for(lambda: got, 15)
            # y la de la hoja de Qt vuelve a la web: «Hola»
            cursor = ed.sheet.textCursor()
            block = cursor.block()
            at = block.text().index("Hola")
            cursor.setPosition(block.position() + at + 2)  # + 2: el emoji doble cuenta 4 en Qt
            cursor.setPosition(block.position() + at + 6, QTextCursor.MoveMode.KeepAnchor)
            ed.sheet.setTextCursor(cursor)
            ed.sheet_to_web()
            back = wait_for(lambda: js(ed.web, "getSelection().toString()") == "Hola", 15)
            back_text = js(ed.web, "getSelection().toString()")
            ed.win.done(0)
        finally:
            window.close()
    assert found, picked
    assert got == ["mundo"], got
    assert back, back_text


def _web_select(ed, text, start, end):
    """Elige en la hoja web las letras start..end del primer texto que contiene text."""
    js(ed.web, "(function(){var w=document.createTreeWalker(document.getElementById('lnc-sheet'),4),n;"
               f"while((n=w.nextNode())){{var i=n.data.indexOf({json.dumps(text)});if(i>=0){{"
               f"var r=document.createRange();r.setStart(n,i+{start});r.setEnd(n,i+{end});"
               "var g=getSelection();g.removeAllRanges();g.addRange(r);return 1}}return 0})()")


def test_websheet_review_tools_from_the_web():
    """Con el cursor en la hoja web, lo nuevo de la cinta pasa por la hoja: monoespaciado, resaltado, espacio duro
    (entre dos letras se queda), comentario del párrafo, falta siguiente y ocultar el panel (lo escrito, antes a la
    hoja)."""
    from lnc.editor import texteditor
    original = texteditor.reviews._ask_note
    texteditor.reviews._ask_note = lambda parent, note: "Revisar en la web"
    with with_chromium():
        root, window = visible_window()
        try:
            from tests.helpers import editor_book
            editor_book(window, 2)
            ed = web_editor(window, 0)
            _web_select(ed, "Uno del 1.", 0, 3)
            ed.do("toggle_mono")
            native = [not ed.web_busy]  # nativo en Chromium: sin recargar la web desde la hoja de Qt
            wait_for(lambda: "<code>" in (js(ed.web, "document.getElementById('lnc-sheet').innerHTML") or ""), 10)
            ed.flush_web(lambda: None)
            mono = wait_for(lambda: not ed.web_busy and "<code>Uno</code> del 1." in editor_dump(ed), 15)
            _web_select(ed, "Dos del 1.", 4, 7)
            ed.do("set_highlight", "#c8f7c5")
            native.append(not ed.web_busy)
            wait_for(lambda: "background-color" in (js(ed.web, "document.getElementById('lnc-sheet').innerHTML") or ""), 10)
            ed.flush_web(lambda: None)
            lit = wait_for(lambda: not ed.web_busy and any(
                f'<span style="background-color: {c}">del</span>' in editor_dump(ed)
                for c in ("#c8f7c5", "rgb(200, 247, 197)")), 15)  # Chromium lo escribe en rgb()
            ed.do("undo")  # Ctrl+Z de Chromium quita el resaltado nativo
            wait_for(lambda: "background-color" not in (js(ed.web, "document.getElementById('lnc-sheet').innerHTML") or ""), 10)
            ed.flush_web(lambda: None)
            undone = wait_for(lambda: not ed.web_busy and "background-color" not in editor_dump(ed), 15)
            wait_for(lambda: ed.web.loaded and not ed.web_busy, 15)
            ed.activate_web()
            wait_for(lambda: ed.web_on, 10)
            _web_select(ed, " 1.", 0, 1)
            ed.do("insert_symbol", " ")
            wait_for(lambda: " " in (js(ed.web, "document.getElementById('lnc-sheet').textContent") or ""), 10)
            ed.flush_web(lambda: None)
            hard = wait_for(lambda: "del 1." in editor_dump(ed), 15)
            ed.activate_web()
            wait_for(lambda: ed.web_on, 10)
            _web_select(ed, "Uno del 1.", 4, 4)
            ed.comment_here()
            commented = wait_for(lambda: [c["note"] for c in window.comments] == ["Revisar en la web"], 15)
            ed.activate_web()
            wait_for(lambda: ed.web_on, 10)
            ed.unknown = {"Dos"}
            ed.update_unknown()
            _web_select(ed, "Uno del 1.", 0, 0)
            ed.next_misspelling()
            spelled = wait_for(lambda: ed.sheet.textCursor().selectedText() == "Dos", 15)
            if getattr(ed, "context", None) is not None:
                ed.context.close()
            ed.activate_web()
            wait_for(lambda: ed.web_on, 10)
            ed.side_btn.click()
            hidden = wait_for(lambda: ed.side.isHidden() and not ed.web_on, 15)
            ed.win.done(0)
        finally:
            window.close()
            texteditor.reviews._ask_note = original
    assert mono, "monoespaciado desde la web"
    assert lit, "resaltado desde la web"
    assert native == [True, True], f"monoespaciado y resaltado recargaban la web: {native}"
    assert undone, "Ctrl+Z de la web no quitó el resaltado nativo"
    assert hard, "el espacio duro entre dos letras no llegó a la hoja"
    assert commented, window.comments
    assert spelled, "falta siguiente desde la web"
    assert hidden, "ocultar el panel con la hoja web activa"


def test_websheet_mono_marker_becomes_code():
    """lnc.mono() marca con una letra falsa (insertHTML quitaba el <code>): el volcado la vuelve <code>, con el resto
    del estilo en su <span> y lo de dentro intacto."""
    from lnc.editor.websheet import clean
    assert clean('<span style="font-family: lnc-mono;">Uno</span> del 1.') == "<code>Uno</code> del 1."
    assert clean('<span style="color: red; font-family: lnc-mono">a <b>b</b> <span style="color: blue">c</span>'
                 '</span> d') == '<span style="color: red"><code>a <b>b</b> <span style="color: blue">c</span>' \
                                 '</code></span> d'
    assert clean('<span style="color: red">x</span>') == '<span style="color: red">x</span>'


def test_websheet_table_dialog_edits_the_table_under_the_web_cursor():
    """Insertar → Tabla… con el cursor de la hoja web en una tabla abría «Tabla» para crear otra: ahora pasa el
    cursor a la hoja de Qt y edita la del cursor («Editar tabla»)."""
    from PySide6.QtCore import QTimer
    with with_chromium():
        root, window = visible_window()
        try:
            from tests.helpers import editor_book
            editor_book(window, 1)
            ed = web_editor(window, 0)
            ed.on_sheet(lambda: ed.sheet.set_table([["Atributo", "Valor"], ["Nivel", "7"]], head=True))
            wait_for(lambda: not ed.web_busy and "Nivel" in (js(ed.web, "document.body.textContent") or ""), 15)
            ed.activate_web()
            wait_for(lambda: ed.web_on, 10)
            _web_select(ed, "Nivel", 1, 1)
            seen = []

            def close_dialog():
                win = getattr(ed, "table_window", None)
                if win is not None and win.isVisible():
                    seen.append(win.windowTitle())
                    win.reject()
                    poll.stop()
            poll = QTimer()
            poll.timeout.connect(close_dialog)
            poll.start(50)
            ed.table_dialog()
            wait_for(lambda: seen, 15)
            poll.stop()
            ed.win.done(0)
        finally:
            window.close()
    assert seen == ["Editar tabla"], seen


def test_websheet_table_band_marks_the_cell_and_widths_show():
    """Hoja web: la banda del cursor en una tabla marca solo su celda (antes la fila entera), con el cursor en la web
    o en la hoja de Qt; y las columnas ensanchadas en la hoja («anchos-70-30») se ven igual de anchas."""
    from PySide6.QtGui import QTextCursor
    band = ("(function(){var m=document.getElementById('lnc-here').getBoundingClientRect(),c=document."
            "querySelectorAll('#lnc-sheet p.tabla')[1].querySelectorAll('.lnc-cell');var a=c[0].getBoundingClientRect()"
            ",b=c[1].getBoundingClientRect();return [Math.round(m.left-b.left),Math.round(m.width-b.width),"
            "Math.round(a.width/(a.width+b.width)*100)].join(',')})()")
    with with_chromium():
        root, window = visible_window()
        try:
            from tests.helpers import editor_book
            editor_book(window, 1)
            ed = web_editor(window, 0)
            ed.on_sheet(lambda: ed.sheet.set_table([["Atributo", "Valor"], ["Nivel", "7"]], head=True,
                                                   options=["anchos-70-30"]))
            wait_for(lambda: not ed.web_busy and "Nivel" in (js(ed.web, "document.body.textContent") or ""), 15)
            ed.activate_web()
            wait_for(lambda: ed.web_on, 10)
            _web_select(ed, "7", 0, 1)
            from_web = wait_for(lambda: (js(ed.web, band) or "").startswith("0,0,"), 10) and js(ed.web, band)
            _web_select(ed, "Atributo", 0, 1)  # la banda, a otra celda
            ed.sheet.setFocus()  # clic en la hoja de Qt
            ed.on_focus(ed.web, ed.sheet)
            left = wait_for(lambda: not ed.web_on, 15)
            ed.sheet.setTextCursor(QTextCursor(ed.sheet.document().findBlock(
                ed.sheet.table_at()[1].position())))  # «7», en la hoja de Qt
            ed.follow_cursor()
            from_sheet = wait_for(lambda: (js(ed.web, band) or "").startswith("0,0,"), 10) and js(ed.web, band)
            ed.win.done(0)
        finally:
            window.close()
    assert left and from_sheet and from_web, (left, from_sheet, from_web)
    assert 66 <= int(from_web.split(",")[2]) <= 74, from_web


def test_websheet_ruby_menu_and_cancel_keeps_the_page():
    """Hoja web: el clic derecho sobre un furigana ofrece «Editar furigana…» y «Quitar furigana», como la hoja de
    Qt. Cancelar el cuadro no recarga Chromium (se perdía su rehacer); cambiar la lectura sí la vuelve a cargar."""
    from PySide6.QtWidgets import QInputDialog, QMenu
    with with_chromium():
        src = sigil_epub(TMP / "Sigil furigana web.epub")
        root, window = visible_window()
        orig_get = QInputDialog.getText
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = next(k for k, b in enumerate(window.book.blocks) if "<ruby>" in (b.html or ""))
            item = next(c for c in window.book.candidates if window.section_bounds(c)[0] <= k
                        < window.section_bounds(c)[1])
            ed = web_editor(window, item)
            spot = json.loads(js(ed.web, "var r = document.querySelector('ruby').getBoundingClientRect();"
                                         "JSON.stringify([r.left + 4, r.bottom - 4])"))
            got = []
            ed.web.call("at", *spot, done=got.append)
            wait_for(lambda: got, 10)
            info = json.loads(got[0])
            assert info.get("ruby"), info
            menu = QMenu(ed.win)
            ed.web_menu_more(menu, info, info.get("word", ""))
            texts = [a.text() for a in menu.actions()]
            assert "Editar furigana…" in texts and "Quitar furigana" in texts, texts

            loads = []
            load = ed.load_web
            ed.load_web = lambda *a, **kw: (loads.append(1), load(*a, **kw))[1]
            asked = []
            QInputDialog.getText = lambda parent, title, label, text="": asked.append(text) or ("", False)
            ed.add_ruby()
            wait_for(lambda: asked and not ed.web_busy, 15)
            assert asked == ["Koushi Tachibana"] and not loads, (asked, loads)

            QInputDialog.getText = lambda *a, **kw: ("Tachibana Kōshi", True)
            ed.add_ruby()
            wait_for(lambda: loads and not ed.web_busy, 15)
            assert "<rt>Tachibana Kōshi</rt>" in ed.sheet.dumped() and loads, (ed.sheet.dumped(), loads)
            ed.win.done(0)
        finally:
            QInputDialog.getText = orig_get
            window.close()


def test_websheet_zebra_rows_are_marked_per_table():
    """Hoja web: en una tabla «cebra» las filas pares de cuerpo llevan su fondo (data-lnc-par), contando desde cada
    tabla como el EPUB; la marca no vuelve a la línea."""
    from lnc.editor import websheet

    lines = ["<tabla cabecera cebra>Campo | Valor", "<tabla cebra>A | 1", "<tabla cebra>B | 2",
             "Entre medias.", "<tabla cebra>C | 3", "<tabla cebra>D | 4"]
    page = websheet.page(lines, {})
    rows = [chunk for chunk in page.split("\n") if 'class="tabla' in chunk]
    assert ["data-lnc-par" in row for row in rows] == [False, False, True, False, True], rows
    assert "p.tabla.cebra[data-lnc-par]" in websheet.markup.SHEET_CSS
    dumped = json.dumps([{"tag": "p", "attrs": {"class": "tabla cebra", "data-lnc-par": "true"},
                          "html": '<span class="lnc-cell">D</span><span class="lnc-bar" contenteditable="false"> | '
                                  '</span><span class="lnc-cell">4</span>', "token": ""}])
    assert websheet.lines_of(dumped) == "<tabla cebra>D | 4", websheet.lines_of(dumped)


def test_websheet_dragging_a_column_edge_sets_the_widths():
    """Hoja web: arrastrar el borde entre dos celdas ensancha la columna como en la hoja de Qt: la tabla guarda
    «anchos-…» (con su deshacer) y la web la vuelve a enseñar así."""
    drag = ("(function(){var c=document.querySelectorAll('#lnc-sheet p.tabla')[1].querySelectorAll('.lnc-cell');"
            "var r=c[1].getBoundingClientRect(),y=r.top+r.height/2,x=r.left;"
            "function ev(t,X,o){o.dispatchEvent(new MouseEvent(t,{bubbles:true,cancelable:true,clientX:X,clientY:y,"
            "button:0}))}ev('mousedown',x,c[1]);ev('mousemove',x+120,c[1]);ev('mouseup',x+120,c[1]);return 'ok'})()")
    with with_chromium():
        root, window = visible_window()
        try:
            from tests.helpers import editor_book
            editor_book(window, 1)
            ed = web_editor(window, 0)
            ed.on_sheet(lambda: ed.sheet.set_table([["Atributo", "Valor"], ["Nivel", "7"]], head=True))
            wait_for(lambda: not ed.web_busy and "Nivel" in (js(ed.web, "document.body.textContent") or ""), 15)
            ed.activate_web()
            wait_for(lambda: ed.web_on, 10)
            done = js(ed.web, drag)
            found = wait_for(lambda: re.search(r"anchos(-\d+)+", ed.sheet.content()), 15)
            widths = found and found[0]
            ed.win.done(0)
        finally:
            window.close()
    assert done == "ok" and widths, (done, widths)
    left, right = map(int, widths.split("-")[1:])
    assert left > right and left + right == 100, widths


def test_websheet_returns_to_a_paragraph_count_apart():
    """«Ver todos los cambios» tras escribir en la hoja web en un párrafo, luego en otro y otra vez en el primero:
    el primero sale dos veces (cada vuelta es otro cambio), como al escribir en la hoja de Qt."""
    def type_at_end(start, text):
        return js(ed.web, "(function(){var p=Array.prototype.find.call(document.getElementById('lnc-sheet').children,"
                          f"function(b){{return b.textContent.indexOf({json.dumps(start)})===0}});"
                          "var r=document.createRange();r.selectNodeContents(p);r.collapse(false);"
                          "var s=getSelection();s.removeAllRanges();s.addRange(r);"
                          f"document.execCommand('insertText',false,{json.dumps(text)});return true;}})()")
    with with_chromium():
        src = sigil_epub(TMP / "Sigil - Volumen 14 vueltas.epub")
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            ed = web_editor(window, k)
            for start, text in (("Segundo", " uno"), ("Tercero", " dos"), ("Segundo", " tres")):
                type_at_end(start, text)
                wait_for(lambda: text in ed.sheet.dumped() and not ed.web_busy, 5)
            found = ed.all_changes()
            ed.win.done(0)
        finally:
            window.close()
    diffs = [(before, after) for _, _, _, d in found for before, after, _ in d]
    firsts = [after for before, after in diffs if after.startswith("Segundo")]
    assert len(firsts) == 2 and firsts[0].endswith(" uno") and firsts[1].endswith(" uno tres"), diffs
    assert len([a for _, a in diffs if a.startswith("Tercero")]) == 1, diffs
