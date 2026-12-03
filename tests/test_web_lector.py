import json
import zipfile

from lnc.motor import convert
from lnc.ventana.pages import DEVICES

from tests.helpers import (
    SIGIL_PAGE,
    js,
    sigil_epub,
    visible_window,
    wait_for,
    with_chromium,
)

TMP = None


def _epub_with_body(name, body):
    """Copia del EPUB de Sigil sustituyendo el cuerpo de capitulo01.xhtml."""
    src = sigil_epub(TMP / f"base-{name}.epub")
    out = TMP / f"{name}.epub"
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(out, "w") as b:
        for info in a.infolist():
            data = a.read(info)
            if info.filename.endswith("capitulo01.xhtml"):
                data = SIGIL_PAGE.format(title="Capítulo 1", body=body).encode("utf-8")
            b.writestr(info, data)
    return out


def test_editor_epub_device_selector_saves_and_keeps_ratio():
    """Selector «Lector:» solo en la pestaña EPUB; guarda settings['editor_device'] sin tocar app.device_var,
    mantiene la proporción del dispositivo centrada en el panel y llena el panel con zoom 1×scale en «Libre»."""
    from lnc.ventana import app
    from lnc.util import sidefiles

    body = '<section epub:type="chapter"><h1>Capítulo 1</h1>' + "".join(
        f"<p>Párrafo {n} con bastante texto repetido para comprobar cómo cambia la cuenta de páginas según el lector.</p>"
        for n in range(1, 70)
    ) + "</section>"
    src = _epub_with_body("lector-ratio", body)
    with with_chromium():
        root, window = visible_window()
        try:
            window.pdf = src
            window.show_book(convert.analyze(src))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            window.tree.selection_set(str(k))
            window.settings["editor_web"] = False
            initial_window_dev = window.device_var.get()
            ed = app.TextEditor(window, str(k), *window.section_bounds(k))
            root.update()
            ed.win.showNormal()
            ed.win.resize(1366, 760)
            root.update()

            # En «Original» el selector está oculto
            hidden_original = not ed.device_box.isVisible()
            labels = [ed.device_combo.itemText(i) for i in range(ed.device_combo.count())]
            keys = [ed.device_combo.itemData(i) for i in range(ed.device_combo.count())]
            initial_editor_dev = ed.epub_device

            # En «Hoja web» sigue oculto
            ed.side_tabs.setCurrentIndex(2)
            root.update()
            hidden_web = not ed.device_box.isVisible()

            # En «EPUB» aparece el selector
            ed.side_tabs.setCurrentIndex(1)
            assert wait_for(lambda: ed.side_web.loads > 0 and ed.side_web.pages > 0, 15), "EPUB no cargó"
            root.update()
            shown_epub = ed.device_box.isVisible()

            # Cambiar a Móvil: guarda en settings, no cambia app.device_var, mantiene proporción 300:560 centrada
            loads = ed.side_web.loads
            ed.device_combo.setCurrentIndex(ed.device_combo.findData("Móvil"))
            assert wait_for(lambda: ed.side_web.loads > loads and ed.side_web.pages > 0, 15), "Móvil no recargó"
            root.update()
            mobile_pages = ed.side_web.pages
            mobile_ratio = ed.side_web.width() / max(ed.side_web.height(), 1)
            expected_mobile = DEVICES["Móvil"][0] / DEVICES["Móvil"][1]
            mobile_centered = abs(ed.side_web.x() - (ed.epub_stage.width() - ed.side_web.width()) // 2) <= 1
            saved_mobile = window.settings.get("editor_device")
            disk_mobile = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8")).get("editor_device")
            window_dev_untouched = window.device_var.get() == initial_window_dev

            # Cambiar a Tablet: proporción 560:750 y menos páginas que en Móvil
            loads = ed.side_web.loads
            ed.device_combo.setCurrentIndex(ed.device_combo.findData("Tablet"))
            assert wait_for(lambda: ed.side_web.loads > loads and ed.side_web.pages > 0, 15), "Tablet no recargó"
            root.update()
            wait_for(lambda: ed.side_web.pages < mobile_pages, 5)
            tablet_pages = ed.side_web.pages
            tablet_ratio = ed.side_web.width() / max(ed.side_web.height(), 1)
            expected_tablet = DEVICES["Tablet"][0] / DEVICES["Tablet"][1]

            # Cambiar a «Libre»: ocupa todo el contenedor y zoom = 1 × scale
            loads = ed.side_web.loads
            ed.device_combo.setCurrentIndex(ed.device_combo.findData("Libre"))
            assert wait_for(lambda: ed.side_web.loads > loads, 15), "Libre no recargó"
            root.update()
            free_fills = (ed.side_web.width() == ed.epub_stage.width()
                          and ed.side_web.height() == ed.epub_stage.height())
            free_zoom_1 = abs(ed.side_web.zoomFactor() - 1.0) < 0.02
            ed.set_side_zoom(150)
            free_zoom_150 = abs(ed.side_web.zoomFactor() - 1.5) < 0.02
            ed.win.done(0)

            # Al reabrir el editor recuerda settings['editor_device']
            again = app.TextEditor(window, str(k), *window.section_bounds(k))
            remembered = again.epub_device
            again.win.done(0)
        finally:
            window.close()

    assert hidden_original and hidden_web and shown_epub, (hidden_original, hidden_web, shown_epub)
    assert labels == ["Móvil", "E-reader 6″", "Tablet", "Libre"], labels
    assert keys == ["Móvil", 'E-reader 6"', "Tablet", "Libre"], keys
    assert initial_editor_dev == initial_window_dev, (initial_editor_dev, initial_window_dev)
    assert saved_mobile == "Móvil" and disk_mobile == "Móvil" and window_dev_untouched, (
        saved_mobile, disk_mobile, window_dev_untouched)
    assert abs(mobile_ratio - expected_mobile) < 0.02 and mobile_centered, (
        mobile_ratio, expected_mobile, mobile_centered)
    assert abs(tablet_ratio - expected_tablet) < 0.02, (tablet_ratio, expected_tablet)
    assert tablet_pages < mobile_pages, (tablet_pages, mobile_pages)
    assert free_fills and free_zoom_1 and free_zoom_150, (free_fills, free_zoom_1, free_zoom_150)
    assert remembered == "Libre", remembered


def test_editor_epub_overflow_marks_and_jumps():
    """Un capítulo con tabla de ancho fijo 2000px en Móvil da 1 desborde (contorno rojo discontinuo, aviso visible
    y clic desplaza hasta él); dos elementos anchos dan 2 en plural; un capítulo normal da 0 y oculta el aviso."""
    from lnc.ventana import app

    filler = "".join(f"<p>Párrafo de relleno {n} para empujar la tabla hacia abajo en la pantalla.</p>"
                     for n in range(1, 45))
    body_one = ('<section epub:type="chapter"><h1>Capítulo 1</h1>' + filler
                + '<table style="width:2000px"><tr><td>Columna uno</td><td>Columna dos</td></tr></table></section>')
    body_two = ('<section epub:type="chapter"><h1>Capítulo 1</h1>'
                '<table style="width:2000px"><tr><td>A</td><td>B</td></tr></table>'
                '<div style="width:1800px">Recuadro demasiado ancho</div></section>')
    body_ok = '<section epub:type="chapter"><h1>Capítulo 1</h1><p>Párrafo completamente normal.</p></section>'

    src_one = _epub_with_body("desborde-uno", body_one)
    src_two = _epub_with_body("desborde-dos", body_two)
    src_ok = _epub_with_body("desborde-cero", body_ok)

    with with_chromium() as webview:
        root, window = visible_window()
        try:
            window.settings["editor_web"] = False
            window.settings["editor_device"] = "Móvil"

            # 1) Capítulo con tabla de 2000px -> 1 desborde, contorno rojo discontinuo y clic desplaza a ella
            window.pdf = src_one
            window.show_book(convert.analyze(src_one))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            window.tree.selection_set(str(k))
            ed = app.TextEditor(window, str(k), *window.section_bounds(k))
            ed.side_tabs.setCurrentIndex(1)
            assert wait_for(lambda: ed.side_web.loads > 0 and ed.epub_overflows == 1
                            and ed.overflow_btn.isVisible(), 15), (
                f"no detectó el desborde: count={ed.epub_overflows}, visible={ed.overflow_btn.isVisible()}")
            one_text = ed.overflow_btn.text()
            marked_tag = js(ed.side_web, "document.querySelector('[data-lnc-overflow]')?.tagName?.toLowerCase() || ''")
            outline_style = js(ed.side_web,
                               "getComputedStyle(document.querySelector('[data-lnc-overflow]')).outlineStyle")
            js(ed.side_web, "window.scrollTo(0, 0); true")
            wait_for(lambda: js(ed.side_web, "window.scrollY") == 0, 5)
            ed.overflow_btn.click()
            scrolled = wait_for(lambda: (js(ed.side_web, "window.scrollY") or 0) > 50, 5)
            # Al cambiar de pestaña el aviso se oculta
            ed.side_tabs.setCurrentIndex(0)
            hidden_away = not ed.overflow_btn.isVisible()
            ed.win.done(0)

            # 2) Capítulo normal -> 0 desbordes y botón oculto
            window.pdf = src_ok
            window.show_book(convert.analyze(src_ok))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            window.tree.selection_set(str(k))
            ed = app.TextEditor(window, str(k), *window.section_bounds(k))
            ed.side_tabs.setCurrentIndex(1)
            assert wait_for(lambda: ed.side_web.loads > 0, 15), "capítulo normal no cargó"
            direct_ok = []
            ed.side_web.overflows(direct_ok.append)
            assert wait_for(lambda: direct_ok, 10), "overflows() no respondió"
            ok_hidden = not ed.overflow_btn.isVisible()
            ed.win.done(0)

            # 3) Capítulo con 2 elementos anchos -> 2 en plural
            window.pdf = src_two
            window.show_book(convert.analyze(src_two))
            k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
            window.tree.selection_set(str(k))
            ed = app.TextEditor(window, str(k), *window.section_bounds(k))
            ed.side_tabs.setCurrentIndex(1)
            assert wait_for(lambda: ed.side_web.loads > 0 and ed.epub_overflows == 2
                            and ed.overflow_btn.isVisible(), 15), (
                f"no detectó 2 desbordes: count={ed.epub_overflows}")
            two_text = ed.overflow_btn.text()
            ed.win.done(0)
        finally:
            window.close()

    assert "1 elemento se sale del ancho" in one_text, one_text
    assert marked_tag == "table" and outline_style == "dashed", (marked_tag, outline_style)
    assert scrolled and hidden_away, (scrolled, hidden_away)
    assert direct_ok == [0] and ok_hidden, (direct_ok, ok_hidden)
    assert "2 elementos se salen del ancho" in two_text, two_text
