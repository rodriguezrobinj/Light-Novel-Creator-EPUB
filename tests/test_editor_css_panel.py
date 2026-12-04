"""Pruebas del panel acoplable no modal de CSS y su vista previa en vivo."""

import zipfile
from lnc.motor import convert
from tests.helpers import make_novel, sigil_epub, visible_window

TMP = None


def _epub_with_two_css(path):
    """Copia el EPUB de Sigil añadiendo una segunda hoja de estilo OEBPS/Styles/extra.css."""
    base = sigil_epub(TMP / f"base-{path.name}")
    with zipfile.ZipFile(base) as src, zipfile.ZipFile(path, "w") as out:
        for info in src.infolist():
            data = src.read(info)
            if info.filename == "OEBPS/content.opf":
                data = data.replace(
                    b"</manifest>",
                    b'<item id="extra_css" href="Styles/extra.css" media-type="text/css"/></manifest>',
                )
            out.writestr(info, data)
        out.writestr("OEBPS/Styles/extra.css", "p.extra { font-style: italic; }\n")
    return path


def test_css_panel_docked_non_modal_live_preview_cancel_and_save():
    """Un .css del explorador se edita en un panel acoplado no modal; cambios válidos se aplican provisionalmente
    tras el temporizador (sin guardar revisión) y redibujan EPUB y Hoja web; errores no se aplican; Cancelar/✕
    restaura css_overrides y redibuja; Guardar persiste y guarda la revisión."""
    from lnc.editor import editor
    from lnc.ventana import app

    src = sigil_epub(TMP / "Sigil css panel.epub")
    root, window = visible_window()
    window.pdf = src
    window.show_book(convert.analyze(src))
    k = window.book.candidates[2]
    window.tree.selection_set(str(k))
    ed = app.TextEditor(window, str(k), *window.section_bounds(k))
    try:
        ed.toggle_files()
        dialogs_before = [w for w in ed.win.findChildren(app.Dialog) if w.isVisible()]
        ed.show_file("OEBPS/Styles/style.css")
        root.update()
        dialogs_after = [w for w in ed.win.findChildren(app.Dialog) if w.isVisible()]
        panel = ed.css_panel
        parts = panel.parts

        # Panel acoplado dentro del splitter, no modal y sin tapar la hoja
        assert not panel.isHidden() and ed.split.indexOf(panel) == 3
        assert ed.sheet.isVisibleTo(ed.win)
        assert len(dialogs_after) == len(dialogs_before)
        assert isinstance(parts["code"], editor.CssEdit)
        assert "OEBPS/Styles/style.css" in parts["header"].text() and "·" in parts["header"].text()
        assert parts["close"].text() == "✕"
        assert "CSS válido" in parts["status"].text()

        # Espía redibujos y guardado de revisión
        calls = {"draw_web": 0, "reload_web": 0, "save_review": 0, "update_preview": 0}
        orig_draw = ed.draw_web
        orig_reload = ed.reload_web_for_css
        orig_shown = ed.web_shown
        orig_save_review = window.save_review
        orig_update_preview = window.update_preview
        ed.web_shown = lambda: True
        ed.draw_web = lambda *a, **kw: calls.__setitem__("draw_web", calls["draw_web"] + 1)
        ed.reload_web_for_css = lambda: calls.__setitem__("reload_web", calls["reload_web"] + 1)
        window.save_review = lambda *a, **kw: calls.__setitem__("save_review", calls["save_review"] + 1)
        window.update_preview = lambda *a, **kw: calls.__setitem__("update_preview", calls["update_preview"] + 1)
        try:
            # CSS con error: el temporizador NO aplica ni redibuja
            orig_text = parts["code"].toPlainText()
            parts["code"].setPlainText(orig_text + "\n.roto {\n  color red\n}\n")
            applied_bad = parts["preview"]()
            assert not applied_bad
            assert "OEBPS/Styles/style.css" not in window.book.css_overrides
            assert calls["draw_web"] == 0 and calls["reload_web"] == 0

            # CSS válido: el temporizador aplica provisionalmente sin save_review y redibuja EPUB y Hoja web
            provisional = orig_text + "\n.en-vivo { color: green; }\n"
            parts["code"].setPlainText(provisional)
            applied_ok = parts["preview"]()
            assert applied_ok
            assert window.book.css_overrides.get("OEBPS/Styles/style.css") == provisional
            assert calls["save_review"] == 0
            assert calls["draw_web"] == 1 and calls["reload_web"] == 1
            # Otra acción que guarde la revisión ahora no lleva al disco el CSS sin guardar
            assert "OEBPS/Styles/style.css" not in window.review_state()["css_overrides"]

            # Cancelar restaura css_overrides (lo quita porque no existía al abrir) y redibuja
            parts["cancel"].click()
            assert panel.isHidden()
            assert "OEBPS/Styles/style.css" not in window.book.css_overrides
            assert calls["draw_web"] == 2 and calls["reload_web"] == 2
            assert calls["save_review"] == 0

            # Con un override previo, ✕ restaura exactamente el valor anterior
            window.book.css_overrides["OEBPS/Styles/style.css"] = orig_text + "\n.previo { color: blue; }\n"
            ed.show_file("OEBPS/Styles/style.css")
            parts = panel.parts
            parts["code"].setPlainText(orig_text + "\n.temporal { color: red; }\n")
            assert parts["preview"]()
            assert ".temporal" in window.book.css_overrides["OEBPS/Styles/style.css"]
            assert ".previo" in window.review_state()["css_overrides"]["OEBPS/Styles/style.css"]
            parts["close"].click()
            assert panel.isHidden()
            assert ".previo" in window.book.css_overrides["OEBPS/Styles/style.css"]
            assert ".temporal" not in window.book.css_overrides["OEBPS/Styles/style.css"]

            # Guardar persiste, guarda la revisión y actualiza clases y vista previa
            ed.show_file("OEBPS/Styles/style.css")
            parts = panel.parts
            final_css = orig_text + "\n.guardada { color: purple; }\n"
            parts["code"].setPlainText(final_css)
            parts["save"].click()
            assert panel.isHidden()
            assert window.book.css_overrides["OEBPS/Styles/style.css"] == final_css
            assert calls["save_review"] == 1
            assert calls["update_preview"] == 1
            assert "guardada" in ed.code.classes
        finally:
            ed.draw_web = orig_draw
            ed.reload_web_for_css = orig_reload
            ed.web_shown = orig_shown
            window.save_review = orig_save_review
            window.update_preview = orig_update_preview
    finally:
        ed.win.done(0)
        window.close()


def test_css_panel_prompts_on_file_switch_and_editor_close_and_remembers_width():
    """Cambiar a otro .css o cerrar el editor con cambios sin guardar pregunta (askyesnocancel); el panel recuerda
    su ancho en settings['editor_css_width']."""
    from lnc.ventana import app

    src = _epub_with_two_css(TMP / "Sigil dos css.epub")
    root, window = visible_window()
    window.pdf = src
    window.show_book(convert.analyze(src))
    k = window.book.candidates[2]
    window.tree.selection_set(str(k))
    ed = app.TextEditor(window, str(k), *window.section_bounds(k))
    orig_ask = app.messagebox.askyesnocancel
    asked = []
    answer = [None]
    app.messagebox.askyesnocancel = lambda title, msg, **kw: asked.append(msg) or answer[0]
    try:
        ed.toggle_files()
        ed.show_file("OEBPS/Styles/style.css")
        orig_style = ed.css_panel.parts["code"].toPlainText()
        ed.css_panel.parts["code"].setPlainText(orig_style + "\n.uno { color: red; }\n")
        ed.css_panel.parts["preview"]()

        # 1) Cambiar a otro .css y pulsar Cancelar (None): se queda en style.css
        answer[0] = None
        ed.show_file("OEBPS/Styles/extra.css")
        assert len(asked) == 1 and "style.css" in asked[-1], asked
        assert ed._css_path == "OEBPS/Styles/style.css"
        assert ".uno" in ed.css_panel.parts["code"].toPlainText()

        # 2) Cambiar a otro .css y pulsar No (False): descarta cambios de style.css y abre extra.css
        answer[0] = False
        ed.show_file("OEBPS/Styles/extra.css")
        assert len(asked) == 2 and "style.css" in asked[-1], asked
        assert ed._css_path == "OEBPS/Styles/extra.css"
        assert "OEBPS/Styles/style.css" not in window.book.css_overrides

        # 3) Editar extra.css, cambiar a style.css y pulsar Sí (True): guarda extra.css y abre style.css
        orig_extra = ed.css_panel.parts["code"].toPlainText()
        ed.css_panel.parts["code"].setPlainText(orig_extra + "\n.dos { color: navy; }\n")
        answer[0] = True
        ed.show_file("OEBPS/Styles/style.css")
        assert len(asked) == 3 and "extra.css" in asked[-1], asked
        assert ed._css_path == "OEBPS/Styles/style.css"
        assert ".dos" in window.book.css_overrides.get("OEBPS/Styles/extra.css", "")

        # 4) Ancho recordado en settings['editor_css_width']
        ed.win.showNormal()
        ed.win.resize(1300, 760)
        root.update()
        ed.split.setSizes([0, 0, 500, 380, 420])
        root.update()
        ed.save_css_width()
        saved_w = window.settings.get("editor_css_width")
        assert isinstance(saved_w, int) and saved_w >= 260, saved_w

        # 5) Cerrar el editor con cambios sin guardar en el panel: Cancelar mantiene abierto; No descarta y cierra
        ed.css_panel.parts["code"].setPlainText(orig_style + "\n.sin-guardar { color: teal; }\n")
        ed.css_panel.parts["preview"]()
        answer[0] = None
        ed.cancel()
        assert len(asked) == 4 and "style.css" in asked[-1], asked
        assert ed.win.isVisible()

        answer[0] = False
        ed.cancel()
        assert len(asked) == 5
        assert not ed.win.isVisible()
        assert "OEBPS/Styles/style.css" not in window.book.css_overrides
    finally:
        app.messagebox.askyesnocancel = orig_ask
        if not ed.closed:
            ed.win.done(0)
        window.close()


def test_css_panel_reload_flushes_active_websheet_before_loading():
    """Si la hoja web está activa (web_on), recargarla por vista previa de CSS hace flush_web antes de load_web."""
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    k = window.book.candidates[0]
    window.tree.selection_set(str(k))
    ed = app.TextEditor(window, str(k), *window.section_bounds(k))
    try:
        events = []

        class FakeWeb:
            loaded = True

        ed.web = FakeWeb()
        ed.web_on = True
        ed.web_tab = lambda: True
        ed.css_panel_focused = lambda: False
        ed.flush_web = lambda then: (events.append("flush"), then())
        ed.load_web = lambda active=True: events.append(("load", active))
        ed.reload_web_for_css()
        assert events == ["flush", ("load", True)], events
    finally:
        ed.web = None
        ed.web_on = False
        ed.win.done(0)
        window.close()
