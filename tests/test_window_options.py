import json
from pathlib import Path
import pymupdf
from lnc.motor import convert

from tests.helpers import JPEG, add_page, editor_book, jpeg, make_novel, time_ns, versioned_window, visible_window

TMP = None


def test_options_editor_page_shapes_the_editor():
    """Opciones → La aplicación → «Editor»: lo elegido se guarda en los ajustes al aceptar y el editor lo usa al
    abrir: tamaño de la hoja, Mostrar cambios, sin «Lo dejaste en…», sin corrector y la pestaña EPUB del panel."""
    from lnc.ventana import app
    from lnc.editor import editor
    root, window = visible_window()
    editor_book(window)
    window.open_options("Editor")
    root.update()
    dialog = window.options_window
    widgets = dialog.parts["widgets"]
    shown = sorted(widgets)
    widgets["editor_zoom"].setValue(140)
    widgets["editor_changes"].setChecked(True)
    widgets["editor_resume"].setChecked(False)
    widgets["editor_spell"].setChecked(False)
    dialog.put("editor_side", "Original")
    dialog.put("editor_undo", "Todo el libro")
    dialog.parts["accept"]()
    root.update()
    saved = {k: window.settings.get(k) for k in ("editor_zoom", "editor_changes", "editor_resume", "editor_spell",
                                                 "editor_side", "editor_undo")}
    window.editor_at = 6  # «Lo dejaste en…» saldría
    started = []
    real, editor.start_spell_process = editor.start_spell_process, lambda: started.append(1)
    try:
        ed = app.TextEditor(window, "0", *window.section_bounds(0))
        root.update()
        used = (ed.text_zoom.value(), ed.show_changes_action.isChecked(), ed.resume_frame.isHidden(), started,
                ed.side_tabs.currentIndex(), ed.book_wide())
        ed.win.done(0)
    finally:
        editor.start_spell_process = real
        window.close()
    assert {"editor_undo", "editor_side", "editor_zoom", "editor_changes", "editor_nav", "editor_dark",
            "editor_spell", "editor_resume"} <= set(shown), shown
    assert saved == {"editor_zoom": 140, "editor_changes": True, "editor_resume": False, "editor_spell": False,
                     "editor_side": "Original", "editor_undo": "Todo el libro"}, saved
    assert used == (140, True, True, [], 0, True), used


def test_options_table_and_search():
    """Cada opción está una vez, en una categoría que existe; buscar «guion» lleva a Texto y a PDF, sin tildes ni
    mayúsculas; y las claves de libro son las que se guardan por libro."""
    from lnc.ventana import options
    keys = [o.key for o in options.OPTIONS if o.kind != options.SECTION]  # los títulos de sección no son opciones
    categories = {c for group in options.CATEGORIES.values() for c in group}
    found = sorted({o.category for o in options.find("GUIÓN")})
    assert len(keys) == len(set(keys)), keys
    assert all(o.category in categories for o in options.OPTIONS)
    assert found == ["PDF", "Texto"], found
    assert options.find("zzz") == []
    assert "font_file" in options.BOOK_KEYS and "theme" not in options.BOOK_KEYS
    assert options.fold("Tipografía ÚNICA") == "tipografia unica"


def test_window_new_books_use_saved_defaults():
    """Libros nuevos: un ajustes.json antiguo (opciones en la raíz, sin «defaults») pasa a «Libros nuevos» sin cambiar
    nada. Un libro sin revisión ni serie abre con esos valores, no con los del libro anterior; uno con revisión, con
    la suya. Un valor mal escrito a mano se ignora."""
    import json
    from lnc.ventana import options
    settings = TMP / f"ajustes-viejos-{time_ns()}.json"
    settings.write_text(json.dumps({"gray": True, "style": "Novela ligera", "credits": "sí", "translate": [],
                                    "options_page": ["mal"]}), encoding="utf-8")
    root, window = visible_window(settings)
    migrated = dict(window.settings["defaults"])
    folder = TMP / f"libros-{time_ns()}"
    folder.mkdir()
    books = {}
    for name in ("con-revision", "nuevo"):
        doc = pymupdf.open()
        add_page(doc, 1, [(72, 100, "Capitulo 1: Uno", 20, "helv"), (72, 150, "Texto.", 11, "cour")])
        doc.save(folder / f"{name}.pdf")
        books[name] = folder / f"{name}.pdf"
    book = lambda: convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1: Uno"),
                                                  convert.Block("p", 1, "Texto.")], [0])
    window.pdf = books["con-revision"]
    window.show_book(book())
    page = window.open_options().category  # última página mal escrita a mano: abre en la primera
    window.options_window.parts["cancel"]()
    window.gray_var.set(False)  # este libro, sin gris
    window.save_review()
    window.pdf = books["nuevo"]
    window.show_book(book())  # sin revisión ni serie: «Libros nuevos», no lo del libro anterior
    fresh = (window.gray_var.get(), window.style_var.get(), window.credits_var.get())
    window.pdf = books["con-revision"]
    window.show_book(book())
    reviewed = window.gray_var.get()
    defaults = window.new_book_options()
    translation = window.settings["translate"]
    window.close()
    assert migrated["gray"] is True and migrated["style"] == "Novela ligera" and "credits" not in migrated, migrated
    assert fresh == (True, "Novela ligera", False), fresh
    assert reviewed is False
    assert defaults["gray"] is True and set(defaults) == set(options.BOOK_KEYS), defaults
    assert translation == {} and page == "Perfil y formato", (translation, page)


def test_window_options_this_book_live_and_cancel():
    """Opciones en «Este libro»: la limpieza tipográfica cambia el libro y la vista previa al momento; Cancelar lo
    deja todo como estaba. Aceptar lo guarda en la revisión."""
    import json
    from lnc.ventana import app
    root, window = visible_window()
    window.pdf = TMP / f"opciones-{time_ns()}.pdf"
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo 1: Uno", 20, "helv")])
    doc.save(window.pdf)
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1: Uno"),
                                                    convert.Block("p", 1, "Texto.")], [0]))
    redrawn = []
    window.update_preview = lambda _=None: redrawn.append(window.typography_var.get())
    before = window.typography_var.get()
    dialog = window.open_options()
    first = dialog.scope
    dialog.parts["show"]("Texto")
    dialog.parts["put"]("typography", not before)
    live = window.typography_var.get()
    dialog.parts["cancel"]()
    cancelled, redrawn_after_cancel = window.typography_var.get(), redrawn[-1]
    dialog = window.open_options()
    dialog.parts["show"]("Texto")
    dialog.parts["put"]("typography", not before)
    dialog.parts["accept"]()
    saved = json.loads(app._review_path(window.pdf).read_text(encoding="utf-8"))["typography"]
    window.close()
    assert first == "book" and live is not before and redrawn_after_cancel == before, (first, live, redrawn)
    assert cancelled == before and saved is not before, (cancelled, saved)


def test_window_options_new_books_without_book():
    """Sin libro abierto, Opciones sigue visible y accesible en Herramientas (en «Libros nuevos» y «La aplicación»);
    «Vigilar una carpeta…» elige la carpeta directamente. Con libro abierto, «Libros nuevos» guarda en defaults
    solo al Aceptar."""
    import json
    from lnc.ventana import app
    from lnc.util import sidefiles
    root, window = visible_window()
    visible_before = window.options_action.isVisible()
    no_book_dialog = window.open_options()
    no_book_state = (no_book_dialog.scope, no_book_dialog.category, no_book_dialog.parts["this_book"].isEnabled())
    no_book_dialog.parts["cancel"]()
    folder = TMP / f"vigilar-inicio-{time_ns()}"
    folder.mkdir()
    window.ask_folder = lambda: str(folder)
    shown_info, orig_info, orig_yesno = [], app.messagebox.showinfo, app.messagebox.askyesno
    app.messagebox.showinfo = lambda *a, **kw: shown_info.append(a)
    app.messagebox.askyesno = lambda *a, **kw: True
    try:
        window.watch_folder()
        watching_after = window.watch
        saved_watch = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8")).get("watch")
        window.watch_folder()
        stopped_watch = window.watch
    finally:
        app.messagebox.showinfo, app.messagebox.askyesno = orig_info, orig_yesno
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Texto.")], []))
    visible_after = window.options_action.isVisible()
    dialog = window.open_options("Ilustraciones", "new")
    scope = dialog.scope
    dialog.parts["put"]("gray", True)
    dialog.parts["cancel"]()
    after_cancel = window.settings["defaults"].get("gray")
    dialog = window.open_options("Ilustraciones", "new")
    dialog.parts["put"]("gray", True)
    dialog.parts["accept"]()
    stored = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8"))["defaults"]["gray"]
    window.close()
    assert visible_before and no_book_state == ("new", "Apariencia", False), (visible_before, no_book_state)
    assert watching_after == str(folder) and saved_watch == str(folder) and stopped_watch == "", (
        watching_after, saved_watch, stopped_watch)
    assert shown_info and visible_after, (shown_info, visible_after)
    assert scope == "new" and after_cancel in (None, False) and stored is True, (scope, after_cancel, stored)


def test_window_options_search_profile_and_missing_font():
    """Buscar «guion» deja Texto y PDF y resalta la opción; sin coincidencias, un aviso. El perfil Kindle marca los
    guiones con su nota; desmarcarlos pasa a «Personalizado». «Copiar esta página a «Libros nuevos»» copia la página."""
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Texto.")], []))
    dialog = window.open_options("Perfil y formato", "book")
    dialog.parts["search"].setText("guion")
    listing = dialog.parts["list"]
    shown = [listing.item(n).text().strip() for n in range(listing.count()) if not listing.item(n).isHidden()]
    page = dialog.category
    dialog.parts["search"].setText("zzz")
    empty = not dialog.parts["empty"].isHidden()
    dialog.parts["search"].clear()
    dialog.parts["show"]("Perfil y formato")
    lang = dialog.parts["widgets"]["lang"]  # el idioma por su nombre, en una lista que no se escribe
    lang_shown, lang_editable = lang.currentText(), lang.isEditable()
    lang.setCurrentIndex(lang.findText("Inglés"))
    lang.activated.emit(lang.currentIndex())
    lang_put = dialog.get("lang")
    window.update_header()
    header = window.book_line.text()  # la cabecera del libro dice el idioma por su nombre
    dialog.parts["put"]("profile", "Kindle")
    dialog.parts["show"]("Texto")
    note = dialog.parts["notes"]["hyphenate"].text()
    dialog.parts["put"]("hyphenate", False)
    profile = window.profile_var.get()
    dialog.parts["copy"].click()
    copied = dialog.defaults["hyphenate"]
    dialog.parts["cancel"]()
    window.close()
    assert shown == ["El libro", "Texto", "PDF"] and page == "Texto", (shown, page)
    assert empty and "Del perfil Kindle" in note and profile == "Personalizado", (empty, note, profile)
    assert copied is False, copied
    assert (lang_shown, lang_editable, lang_put) == ("Español", False, "en"), (lang_shown, lang_editable, lang_put)
    assert header.endswith("Español") or header.endswith("Inglés"), header


def test_window_close_button_closes_at_first_click():
    """La X de la barra de título cierra la ventana (QWidget.close, no App.close) con un clic: antes App.close
    limpiaba y su root.close() de dentro no cerraba, y hacía falta un segundo clic."""
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Texto.")], []))
    window.root.close()
    assert window.closed and not window.root.isVisible(), (window.closed, window.root.isVisible())


def test_dialog_close_button_closes_at_first_click():
    """La ✕ de la barra de título de un diálogo (Opciones, que cancela en on_reject) lo cierra con un clic: su
    close() de dentro no cerraba (Qt no cierra dos veces a la vez) y hacía falta un segundo clic."""
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Texto.")], []))
    dialog = window.open_options()
    dialog.win.close()  # lo que hace la ✕ de qtk.Caption
    shown = dialog.win.isVisible()
    window.close()
    assert not shown


def test_window_options_app_pages():
    """Tema: se ve al momento y Cancelar lo devuelve. Aceptar guarda dispositivo, modo oscuro y ecos, que la ventana
    usa al abrir la próxima vez. Carpeta vigilada: elegir y aceptar la vigila; una que ya no existe avisa en rojo."""
    from lnc.ventana import app
    from lnc.util import sidefiles
    from PySide6.QtWidgets import QPushButton
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Texto.")], []))
    dialog = window.open_options("Apariencia")
    dialog.parts["put"]("theme", "Oscuro")
    live = window.dark
    dialog.parts["cancel"]()
    back = window.dark
    from lnc.qt import qtk
    from lnc.qt import theme
    dialog = window.open_options("Apariencia")  # el acento y la letra también se ven al elegirlos
    dialog.parts["put"]("accent", "Verde")
    dialog.parts["put"]("ui_font", "11 pt")
    live_look = (theme.colors(False)["acc"], qtk.app().font().pointSize())
    dialog.parts["cancel"]()
    back_look = (theme.colors(False)["acc"], qtk.app().font().pointSize())
    folder = TMP / f"vigilada-{time_ns()}"
    folder.mkdir()
    window.ask_folder = lambda: str(folder)
    dialog = window.open_options("Carpeta vigilada")
    next(b for b in dialog.win.findChildren(QPushButton) if b.text() == "Elegir…").click()
    dialog.parts["put"]("device", "Tablet")
    dialog.parts["put"]("dark", True)
    dialog.parts["put"]("echoes", True)
    dialog.parts["accept"]()
    watching, echoes = window.watch, window.echoes_var.get()
    folder.rmdir()
    dialog = window.open_options("Carpeta vigilada")
    lost = dialog.parts["watch_error"]
    lost_text = lost.text() if lost else ""
    dialog.parts["cancel"]()
    window.set_watch("")  # que la ventana siguiente no vigile una carpeta borrada
    window.save_settings()
    settings = sidefiles.SETTINGS
    window.close()
    root, again = visible_window(settings)
    reopened = (again.device_var.get(), again.dark_var.get(), again.echoes_var.get())
    again.close()
    theme.apply(qtk.app(), "Claro")  # las demás pruebas, en claro
    assert live and not back and watching == str(folder) and echoes, (live, back, watching, echoes)
    assert live_look == (theme.ACCENTS["Verde"][False]["acc"], 11), live_look
    assert back_look == (theme.LIGHT["acc"], 9), back_look
    assert "ya no existe" in lost_text, lost_text
    assert reopened == ("Tablet", True, True), reopened


def test_window_options_translation_page():
    """Traducción en Opciones: clave oculta con 👁; al Aceptar, Traducir abierto usa el motor y la clave nuevos, y
    al cerrarse no los pisa con los de antes."""
    from lnc.motor import translate
    from PySide6.QtWidgets import QLineEdit
    root, window = versioned_window()
    tr = window.translate_book().parts
    dialog = window.open_options("Traducción")
    parts = dialog.parts
    parts["engine"].setCurrentIndex(parts["engine"].findText("DeepSeek"))
    parts["engine"].activated.emit(parts["engine"].currentIndex())
    hidden = parts["key"].echoMode() == QLineEdit.EchoMode.Password
    parts["key"].setText("sk-nueva")
    parts["eye"].click()
    shown = parts["key"].echoMode() == QLineEdit.EchoMode.Normal
    parts["accept"]()
    root.update()
    summary, used = tr["summary"].text(), (tr["engine"].currentText(), tr["key"].text())
    tr["close"]()
    root.update()
    stored = translate.unprotect(window.settings["translate"]["keys"]["DeepSeek"])
    window.close()
    assert hidden and shown, (hidden, shown)
    assert "DeepSeek" in summary and used == ("DeepSeek", "sk-nueva") and stored == "sk-nueva", (summary, used, stored)


def test_window_bar_style_changes_preview_at_once():
    """Estilo y Separador de la barra de abajo cambian el libro y rehacen la vista previa, sin abrir Opciones."""
    from PySide6.QtWidgets import QComboBox
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Cap 1"),
                                                    convert.Block("p", 1, "Texto.")], [0]))
    redrawn = []
    window.draw_pdf = lambda: redrawn.append((window.style_var.get(), window.separator_var.get()))  # la llama update_preview
    style, separator = window.options_row.findChildren(QComboBox)[1:3]
    other = next(n for n in range(style.count()) if style.itemText(n) != window.style_var.get())
    style.setCurrentIndex(other)
    style.activated.emit(other)
    last = separator.count() - 2  # el último es «Otro…», que pide uno escrito
    separator.setCurrentIndex(last)
    separator.activated.emit(last)
    got = (window.style_var.get(), window.separator_var.get())
    window.close()
    assert got == (style.itemText(other), separator.itemText(last)) and redrawn[-1] == got, (got, redrawn)


def test_window_opens_on_first_chapter_and_edits_without_choosing():
    """Al abrir un libro la lista ya tiene elegido el primer capítulo y las vistas previas lo muestran, sin
    «Selecciona un título». «Editar texto…» sin fila elegida abre ese capítulo en vez de no hacer nada."""
    root, window = visible_window()
    window.pdf = TMP / f"primero-{time_ns()}.pdf"
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo 1: Uno", 20, "helv")])
    doc.save(window.pdf)
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Prólogo."),
                                                    convert.Block("heading", 1, "Capítulo 1: Uno"),
                                                    convert.Block("p", 1, "Texto.")], [1]))
    root.update()
    selected, message = window.tree.selection(), window.pdf_view.message
    window.tree.clearSelection()
    editor = window.edit_text()
    opened = editor and editor.item
    editor and editor.win.done(0)
    window.close()
    assert selected == ("1",) and message == "", (selected, message)
    assert opened == "1", opened


def test_window_opening_another_book_clears_the_old_one():
    """Abrir otro libro con uno abierto (Recientes): bajo el esqueleto quedaban las miniaturas, la leyenda del EPUB
    («1/5») y el recuento de revisados del anterior."""
    import time
    root, window = visible_window()
    first = TMP / f"uno-{time_ns()}.pdf"
    make_novel().replace(first)
    window.open_path(str(first))
    deadline = time.time() + 60
    while window.done and time.time() < deadline:
        root.update()
        time.sleep(0.05)
    while window.thumb_job and not window.strip.labels and time.time() < deadline:
        root.update()
    had = bool(window.strip.labels)
    window.open_path(str(make_novel()))
    root.update()
    window.redraw()  # como al cambiar de tamaño: los rectángulos tenues de la tira vacía salían bajo el esqueleto
    during = (len(window.strip.labels) + len(window.strip.blanks), window.epub_caption.text(),
              window.tree.headerItem().text(window.tree.columns.index("ok")))
    while window.done and time.time() < deadline:
        root.update()
        time.sleep(0.05)
    window.close()
    assert had and during == (0, "EPUB", "✓"), (had, during)


def test_window_pdf_menu_puts_preferred_size_first():
    """El tamaño preferido en Opciones sale primero en «PDF ▾», con «(preferido)»."""
    root, window = visible_window()
    window.pdf_size_var.set("A4")
    window.fill_pdf_menu()
    first = window.pdf_btn.menu().actions()[0].text()
    window.close()
    assert first.startswith("Generar PDF (A4") and "(preferido)" in first, first


def test_window_options_are_only_in_options():
    """La barra deja Perfil, Estilo, Separador y Letra (se cambian mirando la vista previa), PDF y Generar; Opciones
    solo en Herramientas, sin «Opciones del libro…», y con su página Aspecto, que cambia lo mismo que la barra; ni
    Tema en Herramientas, ni idioma en «Editar datos». El informe lleva a sus opciones."""
    from PySide6.QtWidgets import QAbstractButton, QComboBox, QPushButton, QToolButton
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Texto.")], []))
    bar = [b.text() for b in window.options_row.findChildren(QAbstractButton)]
    combos = [c.currentText() for c in window.options_row.findChildren(QComboBox)]
    dialog = window.open_options()
    pages = [dialog.parts["list"].item(n).text().strip() for n in range(dialog.parts["list"].count())]
    dialog.parts["show"]("Aspecto")
    style_shown = dialog.parts["widgets"]["style"].currentText()
    dialog.parts["put"]("style", "Moderno")
    from_options = window.style_box.currentText()
    dialog.parts["cancel"]()
    menus = [a.text() for b in window.root.findChildren(QToolButton) if b.menu() for a in b.menu().actions()]
    data_combos = window.data_panel.findChildren(QComboBox)
    window.quality()
    report = root.dialogs()[-1]
    link = [b.text() for b in report.findChildren(QPushButton) if b.text() == "Opciones del informe…"]
    window.close()
    assert "Opciones ▾" not in bar and "Opciones del libro…" not in bar and len(combos) == 4, (bar, combos)
    assert window.style_var.get() in combos and "Aspecto" in pages and style_shown == combos[1], (combos, pages)
    assert from_options == "Moderno", from_options
    assert "Tema" not in menus and "Opciones…\tCtrl+," in menus, menus
    assert not data_combos and link, (data_combos, link)


def test_window_support_menu_opens_donation_pages():
    """Herramientas → «Apoyar el proyecto» abre GitHub Sponsors y Ko-fi en el navegador, sin libro abierto."""
    import webbrowser
    from PySide6.QtWidgets import QToolButton
    root, window = visible_window()
    tools = next(b.menu() for b in window.root.findChildren(QToolButton) if b.text() == "Herramientas")
    support = next(a.menu() for a in tools.actions() if a.text() == "Apoyar el proyecto")
    opened, real = [], webbrowser.open
    webbrowser.open = opened.append
    try:
        for action in support.actions():
            action.trigger()
    finally:
        webbrowser.open = real
        window.close()
    assert opened == ["https://github.com/sponsors/rodriguezrobinj", "https://ko-fi.com/rodriguezrobinj"], opened


def test_window_options_new_pages_and_effects():
    """Las opciones nuevas hacen lo que dicen: apagar un tipo de aviso lo quita del informe y cambiar su gravedad la
    cambia; el nombre de salida propone «Serie - Volumen N»; quitar una palabra del diccionario la quita del libro;
    «Restablecer» vuelve la página a como viene de fábrica; el acento y la letra se ponen al Aceptar; la
    ortografía revisa también las mayúsculas si se pide."""
    from lnc.ventana import app
    from lnc.qt import qtk
    from lnc.qt import theme

    B = convert.Block
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Que haces?"),
                                                     B("p", 1, "12")], [0]))
    window.series_var.set("Re:Zero")
    window.volume_var.set("3")
    window.words = ["golem", "rimuru"]
    kinds = lambda: sorted(i.kind for i in window.quality_report())
    before = kinds()
    dialog = window.open_options("Informe de calidad")
    rows = dialog.parts["widgets"]["quality"]
    rows["number"][0].setChecked(False)  # «Número suelto», fuera
    rows["opening"][1].setCurrentText("Grave")
    rows["opening"][1].activated.emit(rows["opening"][1].currentIndex())
    dialog.parts["show"]("Ortografía")
    words = dialog.parts["widgets"]["words"]
    words.setCurrentRow([words.item(n).text() for n in range(words.count())].index("golem"))
    next(b for b in dialog.win.findChildren(app.QPushButton) if b.text() == "Quitar").click()
    dialog.parts["put"]("spell_caps", True)
    dialog.parts["show"]("Salida")
    dialog.parts["put"]("out_name", "Serie - Volumen N")
    dialog.parts["show"]("Apariencia")
    dialog.parts["put"]("accent", "Verde")
    dialog.parts["put"]("ui_font", "10 pt")
    dialog.parts["show"]("Inicio")
    dialog.parts["put"]("recent_max", 3)
    dialog.parts["accept"]()
    after = kinds()
    levels = {i.kind: i.level for i in window.quality_report()}
    look = (theme.colors(False)["acc"], qtk.app().font().pointSize())
    name, words_now = window.out_name(), list(window.words)
    dialog = window.open_options("Apariencia")
    asked, orig_ask = [], qtk.messagebox.askyesno
    try:
        # Al cancelar la confirmación de «Restablecer» no se pierden los cambios
        qtk.messagebox.askyesno = lambda *a, **kw: (asked.append(a), False)[1]
        dialog.parts["reset"].click()
        kept = (dialog.get("accent"), dialog.get("ui_font"))
        qtk.messagebox.askyesno = lambda *a, **kw: (asked.append(a), True)[1]
        dialog.parts["reset"].click()
    finally:
        qtk.messagebox.askyesno = orig_ask
    reset = (dialog.get("accent"), dialog.get("ui_font"))
    dialog.parts["accept"]()
    back = (theme.colors(False)["acc"], qtk.app().font().pointSize())
    window.close()
    from lnc.motor import convert as cv
    caps = [w for w, _, _ in cv.unknown_words(["Ella vio a Zzyzx en la plaza."], caps=True)]
    plain = [w for w, _, _ in cv.unknown_words(["Ella vio a Zzyzx en la plaza."])]
    assert len(asked) == 2 and kept == ("Verde", "10 pt"), (asked, kept)
    assert "number" in before and "number" not in after and levels["opening"] == "Grave", (before, after, levels)
    assert name == "ReZero - Volumen 3", name  # sin «:», que Windows no deja en un nombre
    assert words_now == ["rimuru"], words_now
    assert look == (theme.ACCENTS["Verde"][False]["acc"], 10), look
    assert reset == ("Azul", "9 pt") and back == (theme.LIGHT["acc"], 9), (reset, back)
    assert caps == ["Zzyzx"] and plain == [], (caps, plain)


def test_window_kindle_profile_hyphenates():
    root, window = visible_window()
    window.profile_var.set("Kindle")
    window.apply_profile()
    kindle = window.write_options()["hyphenate"]
    kindle_device = window.device_var.get()
    window.profile_var.set("Móvil")
    window.apply_profile()
    phone = window.write_options()["hyphenate"]
    phone_device = window.device_var.get()  # la vista previa sigue al perfil
    window.close()
    assert kindle and not phone, (kindle, phone)
    assert (kindle_device, phone_device) == ('E-reader 6"', "Móvil"), (kindle_device, phone_device)


def test_window_remembers_settings_and_recent_pdfs():
    import time

    from lnc.ventana import app
    from lnc.util import sidefiles

    root, window = visible_window()
    settings = sidefiles.SETTINGS
    window.settings["defaults"].update(style="Moderno", gray=True)  # «Libros nuevos», no lo del último libro
    pdf = make_novel()
    window.open_path(str(pdf))  # como un PDF arrastrado sobre el .exe
    deadline = time.time() + 60
    while window.done and time.time() < deadline:
        root.update()
        time.sleep(0.05)
    loaded = window.book is not None
    window.theme_var.set("Oscuro")
    window.close()
    sidefiles.SETTINGS = settings
    window = app.App(app.Window())
    got = (window.style_var.get(), window.gray_var.get(), window.recent_menu.actions()[0].text(),
           window.settings["folder"], window.theme_var.get(), window.dark)
    recent = card_text(window, 0)  # pantalla vacía: el tomo y su estado
    window.root.on_close = None
    window.close()
    from lnc.qt import qtk
    from lnc.qt import theme
    theme.apply(qtk.app(), "Claro")  # las demás pruebas, en claro
    assert loaded
    assert got == ("Moderno", True, "novela.pdf", str(pdf.parent.resolve()), "Oscuro", True), got
    assert "novela" in recent and ("Revisado" in recent or "EPUB" in recent), recent


def test_window_starts_maximized():
    """La ventana se abre maximizada, no en una ventana más pequeña que la pantalla."""
    from lnc.ventana import app
    from lnc.util import sidefiles
    from PySide6.QtCore import Qt

    sidefiles.SETTINGS = TMP / f"ajustes-{time_ns()}.json"
    root = app.Window()
    window = app.App(root)
    root.show()
    maximized = bool(root.windowState() & Qt.WindowState.WindowMaximized)
    window.close()
    assert maximized


def test_window_long_book_title_does_not_widen_the_window():
    """Un título de 2000 letras (o con HTML y emoji) en los datos del libro: la tarjeta lo recorta con «…» y lo da
    entero al pasar el ratón. Antes la ventana crecía a 16 000 px de ancho (saboteador)."""
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", JPEG, [convert.Block("heading", 1, "Capítulo 1"),
                                                      convert.Block("p", 1, "Uno.")], [0]))
    root.update()
    base = window.root.minimumSizeHint().width()
    long = "<b>Título</b> & 📚 " + "x" * 2000
    window.title_var.set(long)
    window.author_var.set("Autor " * 300)
    window.update_header()
    root.update()
    hint, tip = window.root.minimumSizeHint().width(), window.book_title.toolTip()
    shown = window.book_title.width()  # recortado, pero a la vista: con el hueco elástico quedaba en 0 px
    window.close()
    assert hint <= base, (hint, base)
    assert tip == long and shown > 300, (tip, shown)


def test_window_dialogs_fit_the_screen():
    """Con el zoom de Windows a 125 % en 1366x768 quedan 1093x582: el informe de calidad (1060x600) salía
    más alto que la pantalla, con sus botones fuera. Cada diálogo se encoge y se coloca dentro."""
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                                     convert.Block("p", 1, "Texto.")], [0]))
    window.quality()
    root.update()
    report = root.dialogs()[-1]
    narrowest = report.minimumSizeHint().width() + report.frameGeometry().width() - report.width()
    tall, _ = window.dialog("Alto")
    tall.resize(600, 2000)
    tall.move(50, 300)
    tall.show()
    root.update()
    screen = tall.screen().availableGeometry()
    inside = screen.contains(tall.frameGeometry())
    sizes = (tall.frameGeometry().getRect(), screen.getRect())
    window.close()
    assert inside, sizes
    assert narrowest <= 1093, narrowest


def test_window_tools_close_when_another_pdf_opens_and_spelling_waits():
    """Ortografía, «Añadir página», Versiones, el informe de calidad, Ilustraciones, la portada, Reemplazos y Glosario
    abren una sola ventana aunque se pidan dos veces, y se cierran al abrir otro PDF (si no, cambiarían el libro nuevo: «Borrar» de Versiones escribía las del libro anterior en el nuevo);
    con un trabajo en curso, «Ortografía…» lo dice en vez de no hacer nada."""
    import time

    pdf = TMP / "Otra - Volumen 1.pdf"
    make_novel().replace(pdf)
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                                     convert.Block("p", 1, "Ella dijó que sí."),
                                                     convert.Block("image", 1, image=jpeg(40, 60))], [0]))
    window.done = lambda result: None  # un trabajo en curso
    window.spelling()
    busy = window.status.text()
    window.done = None
    window.pdf = pdf  # Versiones pide un PDF
    for _ in range(2):  # un doble clic abría dos, y al abrir otro libro solo se cerraba la última (caos semilla 7)
        window.spelling_dialog([("dijó", 1, ["dijo"])])
        window.add_page()
        window.versions()
        window.quality()
        window.images_dialog()
        window.choose_cover()
        window.edit_replacements()
        window.edit_glossary()
    root.update()
    opened = len(root.dialogs())
    window.open_path(str(pdf))
    root.update()
    left = len(root.dialogs())
    deadline = time.time() + 60
    while window.done and time.time() < deadline:
        root.update()
        time.sleep(0.05)
    window.close()
    assert busy == "Espera a que termine el trabajo en curso", busy
    assert (opened, left) == (8, 0), (opened, left)


def test_window_refuses_a_book_open_in_another_window():
    """Dos ventanas con el mismo libro guardarían su revisión una encima de la otra: la segunda no lo abre y lo
    dice; al cerrar la primera, ya se puede. Volver a abrirlo en su misma ventana sí vale."""
    import time

    from lnc.ventana import app

    def wait(window):
        deadline = time.time() + 60
        while window.done and time.time() < deadline:
            window.root.repaint()
            app.qtk.pump()
            time.sleep(0.05)

    pdf = TMP / "Candado - Volumen 1.pdf"
    make_novel().replace(pdf)
    settings = TMP / f"ajustes-candado-{time.time_ns()}.json"  # las dos ventanas, con la misma carpeta de ajustes
    root, first = visible_window(settings)
    first.open_path(str(pdf))
    wait(first)
    first.open_path(str(pdf))  # el mismo libro en su ventana: se vuelve a abrir
    reopened = first.done is not None
    wait(first)
    shown, original = [], app.messagebox.showerror
    app.messagebox.showerror = lambda title, message, **_: shown.append(message)
    try:
        root2, second = visible_window(settings)
        second.open_path(str(pdf))
        refused = second.done is None and second.book is None
        first.close()
        second.open_path(str(pdf))
        accepted = second.done is not None
        wait(second)
    finally:
        app.messagebox.showerror = original
    second.close()
    assert reopened, "no se pudo volver a abrir el libro en su ventana"
    assert refused and len(shown) == 1 and "ya está abierto en otra ventana" in shown[0], (refused, shown)
    assert accepted, "tras cerrar la primera ventana el libro seguía bloqueado"


def card_text(window, n):
    """Texto de la tarjeta n de recientes en la pantalla de inicio."""
    from PySide6.QtWidgets import QLabel

    item = window.recent_list.item(n)
    card = window.recent_list.itemWidget(item)
    if card is None:
        return item.text()
    return " ".join(label.text() for label in card.findChildren(QLabel))


def test_window_start_screen_shows_only_what_needs_no_book():
    """Sin libro abierto: ni las opciones del EPUB, ni Generar, Calidad, Buscar, «Ningún archivo» o el botón
    Recientes; las herramientas del libro, en gris. Con el libro, todo vuelve. Los recientes son tarjetas con PDF o
    EPUB, estado, portada guardada al abrir y «Quitar de recientes»."""
    from lnc.ventana import app

    root, window = visible_window()
    hidden = [w.isVisible() for w in (window.bottom, window.options_row, window.gen_btn, window.quality_btn,
                                      window.find_btn, window.recent_btn, window.open_btn, window.batch_btn)]
    tools_off = [a.isVisible() for a in window.book_actions]  # ocultas: en gris parecían activas (tema oscuro)
    top_options = [b for b in window.root.findChildren(app.QPushButton) if b.text() == "Opciones…"]
    pdf = TMP / "inicio.pdf"  # copia propia: otras pruebas dejan revisión y EPUB junto a novela.pdf
    pdf.write_bytes(make_novel().read_bytes())
    gone = TMP / "perdido.epub"
    window.settings["recent"] = [str(pdf), str(gone)]
    window.fill_recent()
    cards = [card_text(window, 0), card_text(window, 1)]
    window.pdf = pdf
    window.show_book(convert.Book("Libro", "", jpeg(300, 420), [convert.Block("heading", 1, "Capítulo 1"),
                                                                 convert.Block("p", 1, "Texto.")], [0]))
    shown = [w.isVisible() for w in (window.bottom, window.options_row, window.gen_btn, window.quality_btn,
                                     window.find_btn, window.recent_btn, window.open_btn, window.batch_btn)]
    tools_on = [a.isVisible() for a in window.book_actions]
    top_options += [b for b in window.root.findChildren(app.QPushButton) if b.text() == "Opciones…" and b.isVisible()]
    thumb = app._thumb_path(pdf).is_file()
    card = window.recent_card(str(pdf))
    with_cover = any(not label.pixmap().isNull() for label in card.findChildren(app.QLabel))
    window.forget_recent(str(gone))
    left = window.settings["recent"], window.recent_list.count()
    # Un tomo nunca abierto: su miniatura es la primera página (la portada en las novelas); un archivo roto, nada
    never = TMP / "nunca-abierto.pdf"
    never.write_bytes(make_novel().read_bytes())
    broken = TMP / "roto.pdf"
    broken.write_bytes(b"no es un pdf")
    app._render_thumbs([(str(never), str(app._thumb_path(never))), (str(broken), str(app._thumb_path(broken)))])
    first_page = app.QPixmap(str(app._thumb_path(never)))
    # Con miniaturas de páginas en la tira (otro atributo que el proceso de recientes), un reciente nuevo pide la suya
    window.thumbs = {0: (40, 60)}
    later = TMP / "sin-miniatura.pdf"
    later.write_bytes(make_novel().read_bytes())
    started, start = [], app.files._start_thumbs
    app.files._start_thumbs = lambda jobs: started.append(jobs)  # None: como si no arrancara
    try:
        window.settings["recent"] = [str(later)]
        window.fill_recent()
    finally:
        app.files._start_thumbs = start
    window.close()
    assert started and started[0][0][0] == str(later), started
    assert hidden == [False] * 8 and not any(tools_off), (hidden, tools_off)
    assert shown == [True] * 8 and all(tools_on), (shown, tools_on)
    assert not top_options, top_options  # «Opciones…» solo en Herramientas, ni en la bienvenida ni con libro
    assert "inicio" in cards[0] and "PDF" in cards[0] and "Sin empezar" in cards[0], cards[0]
    assert "perdido" in cards[1] and "EPUB" in cards[1] and "No se encuentra" in cards[1], cards[1]
    assert thumb and with_cover, (thumb, with_cover)
    assert left == ([str(pdf)], 1), left
    assert first_page.height() == 124 and not app._thumb_path(broken).exists(), first_page.size()


def test_window_empty_screen_and_dropped_pdf():
    """Sin PDF: la pantalla vacía con los recientes; sin ninguno, un aviso centrado que nombra PDF y EPUB en vez de
    una línea suelta arriba de la lista. Soltar archivos sobre la ventana abre el primer .pdf y no hace nada si no
    hay ninguno."""
    from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
    from PySide6.QtGui import QDropEvent

    from lnc.ventana import app

    root, window = visible_window()
    from PySide6.QtWidgets import QLabel
    root.update()
    hint = " ".join(label.text() for label in window.recent_empty.findChildren(QLabel))
    empty = (window.stack.currentIndex(), window.recent_list.isVisible(), window.recent_empty.isVisible(),
             "PDF" in hint and "EPUB" in hint)
    notes = TMP / "notas.txt"
    notes.write_text("no es un pdf", encoding="utf-8")
    pdf = make_novel()

    def mime(*paths):
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(p)) for p in paths])
        return data

    picked = (app._dropped_pdf(mime(notes)), app._dropped_pdf(mime(notes, pdf)))
    opened = []
    window.root.on_drop = opened.append
    for data in (mime(notes), mime(notes, pdf)):
        window.root.dropEvent(QDropEvent(QPointF(20, 20), Qt.DropAction.CopyAction, data,
                                         Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))
    window.pdf = pdf
    window.show_book(convert.analyze(pdf))
    book_page = window.stack.currentIndex()
    window.close()
    assert empty == (0, False, True, True), (empty, hint)
    assert picked == (None, str(pdf).replace("\\", "/")) or picked == (None, str(pdf)), picked
    assert len(opened) == 1 and Path(opened[0]) == pdf, opened
    assert book_page == 1


def test_window_recent_long_title_keeps_format_badge_inside():
    """En Recientes, un título muy largo se recorta con «…» para que PDF/EPUB nunca cruce el borde ni saque scroll
    horizontal."""
    from lnc.ventana import app
    from PySide6.QtCore import Qt

    root, window = visible_window()
    long_epub = TMP / ("陰の実力者になりたくて 07 (逢沢 大介, 東西) " + "x" * 90 + ".epub")
    short_pdf = TMP / "Corto.pdf"
    try:
        window.settings["recent"] = [str(short_pdf), str(long_epub)]
        window.fill_recent()
        app.qtk.app().processEvents()
        assert window.recent_list.horizontalScrollBarPolicy() == Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        viewport_w = window.recent_list.viewport().width()
        for idx, expected in ((0, "PDF"), (1, "EPUB")):
            card = window.recent_list.itemWidget(window.recent_list.item(idx))
            badge = next(lbl for lbl in card.findChildren(app.QLabel) if lbl.text() == expected)
            assert card.width() <= viewport_w, (idx, card.width(), viewport_w)
            assert badge.geometry().right() < card.width(), (idx, badge.geometry(), card.width())
        assert long_epub.stem in card_text(window, 1)
    finally:
        window.close()


def test_window_top_bar_buttons_same_height_and_strip_no_flicker():
    """Los botones de la barra superior (Abrir, Convertir, Recientes, Herramientas) tienen exactamente el mismo alto;
    la tira de miniaturas solo marca/desplaza una vez su página actual y no parpadea al añadir tandas siguientes."""
    from lnc.ventana import app

    root, window = visible_window()
    try:
        window.pdf = make_novel()
        window.show_book(convert.analyze(window.pdf))
        app.qtk.app().processEvents()
        heights = {b.text(): b.height() for b in (window.open_btn, window.batch_btn, window.tools_btn, window.recent_btn)}
        assert len(set(heights.values())) == 1, heights
        assert window.pdf_btn.height() == window.gen_btn.height(), (
            window.pdf_btn.height(), window.gen_btn.height())

        # Tira con varias tandas: ensureWidgetVisible no se dispara de nuevo tras marcar la página actual
        calls = []
        orig_ensure = window.strip.ensureWidgetVisible
        window.strip.ensureWidgetVisible = lambda w, *a, **kw: (calls.append(w), orig_ensure(w, *a, **kw))
        window.pdf_page = 0
        window.strip.mark(0)
        calls.clear()
        for n in range(1, 5):
            window.strip.add(n, app.qtk.qimage(window.pdf_doc[n].get_pixmap(matrix=pymupdf.Matrix(0.1, 0.1))), "")
            window.strip.mark(0)
        assert calls == [], calls
    finally:
        window.close()


def test_window_options_label_column_is_aligned():
    """V3: todas las páginas de Opciones comparten un ancho de etiqueta común para que el primer control de cada fila
    con etiqueta a la izquierda empiece en la misma coordenada x (tolerancia 2 px) y el formulario no salte."""
    from lnc.ventana import options
    from lnc.motor import translate
    from PySide6.QtCore import QPoint
    from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                                    convert.Block("p", 1, "Texto.")], [0]))
    dialog = window.open_options()
    seen = []

    def record_rows(cat):
        root.update()
        page = dialog.scroll.widget()
        for row in page.findChildren(QWidget):
            if row.parentWidget() is not page or not row.isVisibleTo(dialog.win) or not isinstance(row.layout(), QHBoxLayout):
                continue
            line = row.layout()
            if line.count() < 2:
                continue
            first, second = line.itemAt(0).widget(), line.itemAt(1).widget()
            if isinstance(first, QLabel) and first.text().endswith(":") and second and second.isVisibleTo(dialog.win):
                seen.append((cat, first.text(), second.mapTo(dialog.win, QPoint(0, 0)).x()))

    pages = [name for group in options.CATEGORIES.values() for name in group]
    for cat in pages:
        dialog.show(cat)
        record_rows(cat)
        if cat == "Traducción":
            custom_name = next((n for n, info in translate.ENGINES.items() if info.get("custom")), None)
            if custom_name:
                eng = dialog.parts["engine"]
                eng.setCurrentIndex(eng.findText(custom_name))
                eng.activated.emit(eng.currentIndex())
                record_rows(cat)
        elif cat == "Ortografía":
            gram = dialog.parts["widgets"]["grammar"]
            for code in ("custom", "premium"):
                idx = gram.findData(code)
                if idx >= 0:
                    gram.setCurrentIndex(idx)
                    record_rows(cat)
    # Al subir el tamaño de letra de la ventana, el ancho común se actualiza sin recortar etiquetas
    dialog.show("Apariencia")
    dialog.put("ui_font", "11 pt")
    root.update()
    unclipped_11 = all(lbl.width() >= lbl.fontMetrics().horizontalAdvance(lbl.text()) for lbl in dialog.page_labels)
    dialog.cancel()
    window.close()

    xs = [x for _, _, x in seen]
    checked_cats = {cat for cat, _, _ in seen}
    assert {"Traducción", "Perfil y formato", "Aspecto", "Apariencia", "Ortografía"} <= checked_cats, checked_cats
    assert xs and max(xs) - min(xs) <= 2, seen
    assert unclipped_11


def test_window_recent_card_without_cover_uses_doc_icon_token():
    """Literal 🗎: la miniatura de «Recientes» sin portada usa theme.ICONS['doc'] y no queda el literal suelto."""
    import inspect

    from lnc.ventana import app
    from lnc.qt import theme
    from PySide6.QtWidgets import QLabel

    missing_thumb = TMP / f"sin-portada-{time_ns()}.pdf"
    missing_thumb.write_bytes(make_novel().read_bytes())
    app._thumb_path(missing_thumb).unlink(missing_ok=True)
    root, window = visible_window()
    try:
        card = window.recent_card(str(missing_thumb))
        icons = [lbl.text() for lbl in card.findChildren(QLabel) if lbl.text() == theme.ICONS["doc"]]
    finally:
        window.close()
    src = Path(inspect.getsourcefile(app.App.recent_card)).read_text(encoding="utf-8")
    assert icons == [theme.ICONS["doc"]], icons
    assert '"\U0001f5ce"' not in src and "'\U0001f5ce'" not in src


def test_window_options_copy_to_new_books_label_and_tooltip():
    """I4: en Opciones con libro abierto, el botón de copiar a «Libros nuevos» aclara que copia una vez esta página
    (sin parecer un duplicado de «Aplicar a»), lleva su ayuda emergente y sigue copiando con confirmación."""
    from PySide6.QtWidgets import QLabel

    root, window = visible_window()
    try:
        window.show_book(convert.Book("Libro", "", b"", [convert.Block("p", 1, "Texto.")], []))
        dialog = window.open_options("Texto", "book")
        root.update()
        btn = dialog.parts["copy"]
        text, tip = btn.text(), btn.toolTip()
        want = not dialog.defaults.get("hyphenate", False)
        dialog.parts["put"]("hyphenate", want)
        btn.click()
        root.update()
        copied = dialog.defaults["hyphenate"]
        ok_notes = [lbl.text() for lbl in dialog.win.findChildren(QLabel)
                    if lbl.objectName() == "ok" and lbl.isVisible()]
        dialog.set_scope("new")
        copy_in_new = dialog.parts["copy"]
        dialog.parts["cancel"]()
    finally:
        window.close()
    assert text == "Copiar esta página a «Libros nuevos»", text
    assert tip == ("Copia una vez los valores de esta página a los de «Libros nuevos». "
                   "Para editarlos directamente, elige «Libros nuevos» arriba."), tip
    assert copied is want and any("Copiado a «Libros nuevos»" in n for n in ok_notes), (copied, want, ok_notes)
    assert copy_in_new is None, copy_in_new


def test_two_windows_keep_each_others_settings():
    """Con dos ventanas, la que guardaba escribía todas sus preferencias leídas al abrir: lo que la otra había
    cambiado (Recientes, carpeta vigilada) se perdía. De lo guardado se toma lo que esta no tocó."""
    settings = TMP / "ajustes-dos-ventanas.json"
    settings.write_text("{}", encoding="utf-8")
    _, first = visible_window(settings)
    _, second = visible_window(settings)
    try:
        first.settings["watch"] = "C:/vigilada"
        first.save_settings()
        second.settings["out_folder"] = "C:/salida"
        second.save_settings()
        saved = json.loads(settings.read_text(encoding="utf-8"))
    finally:
        second.close()
        first.close()
    assert saved.get("watch") == "C:/vigilada" and saved.get("out_folder") == "C:/salida", saved
    assert not list(settings.parent.glob("ajustes-dos-ventanas.json*.tmp")), "quedó un temporal"
