import json
import os
import re
import zipfile
from pathlib import Path
import pymupdf
from lnc.motor import convert

from tests.helpers import (
    add_page,
    epub_file,
    epub_text,
    first_title,
    jpeg,
    make_novel,
    time_ns,
    versioned_window,
    visible_window,
)

TMP = None


def test_window_metadata_cover_and_shrink_reach_the_epub():
    import time

    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    window.translator_var.set("Ana")
    window.lang_var.set("en")
    cover = TMP / "otra-portada.jpg"
    cover.write_bytes(jpeg(2000, 3000))
    out = TMP / "metadatos-desde-ventana.epub"
    originals = app.filedialog.askopenfilename, app.filedialog.asksaveasfilename, app.messagebox.showinfo
    app.filedialog.askopenfilename = lambda **kwargs: str(cover)
    app.filedialog.asksaveasfilename = lambda **kwargs: str(out)
    app.messagebox.showinfo = lambda *args: None
    try:
        window.cover_from_file()
        label = window.cover_label.text()
        window.generate()
        deadline = time.time() + 60
        while window.done and time.time() < deadline:
            root.update()
            time.sleep(0.05)
    finally:
        app.filedialog.askopenfilename, app.filedialog.asksaveasfilename, app.messagebox.showinfo = originals
        window.close()
    assert label == "Portada: otra-portada.jpg", label
    opf = epub_file(out, "OEBPS/content.opf")
    assert "<dc:language>en</dc:language>" in opf and ">Ana</dc:contributor>" in opf, opf
    with zipfile.ZipFile(out) as z:
        pix = pymupdf.Pixmap(z.read("OEBPS/cover.jpg"))
    assert (pix.width, pix.height) == (933, convert.SHRINK), (pix.width, pix.height)  # reducida por defecto


def test_window_more_data_title_page_and_options_reach_the_epub():
    """«Más datos…»: cerrar sin Aceptar no cambia nada; lo escrito y la ilustración elegida van a la revisión y a la
    página de título del EPUB. Las opciones nuevas llegan a write_epub, el logo borrado no, y el separador se escribe."""
    import time

    from lnc.ventana import app
    from PySide6.QtWidgets import QLabel, QListWidget, QPushButton

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    out = TMP / "mas-datos.epub"
    originals = app.filedialog.asksaveasfilename, app.messagebox.showinfo
    app.filedialog.asksaveasfilename = lambda **kwargs: str(out)
    app.messagebox.showinfo = lambda *args: None
    try:
        window.edit_more_data()
        win, entries, links, save = window.more_window
        entries["subtitle"].setText("No vale")
        win.close()
        cancelled = window.subtitle_var.get()
        window.edit_more_data()
        win, entries, links, save = window.more_window
        entries["subtitle"].setText("  Planet Mukuro ")
        entries["author_native"].setText("橘 公司")
        entries["isbn"].setText("978-40-4070-695-5")
        links.setPlainText("Web = https://a.com")
        next(b for b in win.findChildren(QPushButton) if b.text() == "Elegir ilustración…").click()
        grid = window.picture_window.findChild(QListWidget)
        grid.itemClicked.emit(grid.item(0))
        picked = next(b.image for b in window.book.blocks if b.kind == "image")
        save()
        state = window.review_state()
        window.credits_var.set(True)
        window.author_var.set("Koushi Tachibana")
        window.generate()
        deadline = time.time() + 60
        while window.done and time.time() < deadline:
            root.update()
            time.sleep(0.05)
        # el separador: una lista que no se escribe; «Otro…» pide el propio y lo deja en la lista
        box, asked = window.separator_box, []
        saved_ask = app.core._ask_line
        app.core._ask_line = lambda parent, title, label, text: asked.append(text) or "§ § §"
        try:
            box.setCurrentIndex(box.count() - 1)
            box.activated.emit(box.count() - 1)
        finally:
            app.core._ask_line = saved_ask
        own_separator = (box.isEditable(), box.currentText(), window.separator_var.get(), box.itemText(box.count() - 1))
        window.separator_var.set("◇")  # uno propio guardado en la revisión: sale en la lista
        loaded = box.currentText()
        options = window.open_options("Páginas")  # el logo es una página más del libro
        labels = [w.text() for w in options.win.findChildren(QLabel) if w.isVisible()]
        options.cancel()
    finally:
        app.filedialog.asksaveasfilename, app.messagebox.showinfo = originals
        window.close()
    assert cancelled == "", cancelled
    assert "Logo del grupo:" in labels and "Ninguna" in labels, labels  # la fila de archivo dice qué archivo es
    assert (state["subtitle"], state["isbn"], state["links"]) == ("Planet Mukuro", "978-40-4070-695-5",
                                                                  "Web = https://a.com"), state
    assert state["title_image"] == convert.image_key(picked) and state["synopsis"] is True, state
    page = epub_file(out, "OEBPS/credits.xhtml")
    assert '<span class="tp-sub">Planet Mukuro</span>' in page and "<ruby>橘 公司" in page, page
    assert 'src="img/titulo.jpg"' in page and '<a href="https://a.com">Web</a>' in page, page
    assert "urn:isbn:9784040706955" in epub_file(out, "OEBPS/content.opf")
    logo = TMP / "logo-borrado.png"
    options = app._write_options({"logo": str(logo), "heading_font": "Eagle Lake", "box_style": "Pantalla de juego",
                                  "endnotes": True, "note_style": "❮01❯", "separator": "※ ・ ※ ・ ※"})
    assert options["logo"] == "" and options["heading_font"] == "Eagle Lake" and options["endnotes"], options
    assert (options["box_style"], options["note_style"], options["separator"]) == (
        "Pantalla de juego", "❮01❯", "※ ・ ※ ・ ※"), options
    logo.write_bytes(b"\x89PNG")
    own = TMP / "titulos.ttf"
    own.write_bytes(b"x")
    options = app._write_options({"logo": str(logo), "heading_font": app.HEADING_OWN, "heading_font_file": str(own),
                                  "note_style": "otra", "box_style": "otra"})
    assert (options["logo"], options["heading_font"]) == (str(logo), str(own)), options
    assert (options["note_style"], options["box_style"], options["synopsis"]) == ("1", "Sencillo", True), options
    assert own_separator == (False, "§ § §", "§ § §", "Otro…") and len(asked) == 1, (own_separator, asked)
    assert loaded == "◇", loaded


def series_folder():
    folder = TMP / f"serie-{time_ns()}"
    folder.mkdir()
    for n in (1, 2):
        make_novel().replace(folder / f"Mi Serie - Volumen 0{n}.pdf")
    return folder


def review_volume_one(folder):
    """Revisa el tomo 1 en la ventana y la cierra (lo que guarda la revisión)."""
    root, window = visible_window()
    window.pdf = folder / "Mi Serie - Volumen 01.pdf"
    window.show_book(convert.analyze(window.pdf))
    window.tree.set(first_title(window), "title", "Capítulo uno")
    window.publisher_var.set("Grupo X")
    window.translator_var.set("Ana")
    window.style_var.set("Moderno")
    window.description = "Solo del tomo 1."
    window.replacements = [["Primera", "Inicial"]]
    window.close()


def test_series_data_is_inherited_from_another_folder():
    """El tomo 2 en otra carpeta que el 1: hereda reemplazos y datos de la serie guardados al revisar el 1."""
    from lnc.ventana import app
    from lnc.util import sidefiles

    sidefiles.SETTINGS = TMP / f"ajustes-{time_ns()}.json"
    other = TMP / f"otra-{time_ns()}"
    other.mkdir()
    assert app._inherited(other / "Saga X - Volumen 2.pdf", "Saga X") == {}
    app._remember_series({"series": "Saga X ", "translator": "Ana", "replacements": [["Primera", "Inicial"]],
                          "title": "Solo del tomo 1", "kepub": True, "font": "Mi Letra.ttf",
                          "font_file": "C:/Fuentes/Mi Letra.ttf"})
    got = app._inherited(other / "Saga X - Volumen 2.pdf", "saga x")
    assert got == {"translator": "Ana", "replacements": [["Primera", "Inicial"]], "kepub": True,
                   "font": "Mi Letra.ttf", "font_file": "C:/Fuentes/Mi Letra.ttf"}, got
    assert app._inherited(other / "Otra - Volumen 2.pdf", "Otra") == {}


def test_watched_folder_converts_new_pdfs_once():
    import time

    from lnc.ventana import app

    folder = TMP / f"vigilada-{time_ns()}"
    folder.mkdir()
    make_novel().replace(folder / "Ya estaba.pdf")
    root, window = visible_window()
    window.set_watch(str(folder))  # lo que había al activarla no se convierte
    make_novel().replace(folder / "Mi Serie - Volumen 05.pdf")
    (folder / "roto.pdf").write_bytes(b"no es un pdf")
    runs = []
    original = window.run
    window.run = lambda *args, **kwargs: runs.append(args[1][0]) or original(*args, **kwargs)
    try:
        window.poll_watch()  # primera vuelta: apunta tamaños (podría estar copiándose)
        assert not runs, runs
        window.poll_watch()
        deadline = time.time() + 120
        while window.done and time.time() < deadline:
            root.update()
            time.sleep(0.05)
        window.poll_watch()  # el roto no se reintenta; el convertido ya tiene EPUB
        status = window.status.text()
    finally:
        window.close()
    assert [sorted(Path(p).name for p in r) for r in runs] == [["Mi Serie - Volumen 05.pdf", "roto.pdf"]], runs
    assert (folder / "Mi Serie - Volumen 05.epub").is_file() and not (folder / "Ya estaba.epub").exists()
    assert "Carpeta vigilada" in status and "roto.pdf" in status, status


ANILIST_SAMPLE = {"data": {"Page": {"media": [{
    "title": {"romaji": "Maryoku Cheat na Majo ni Narimashita", "english": "I Became a Witch with Cheat Mana",
              "native": "魔力チートな魔女になりました"},
    "startDate": {"year": 2019}, "genres": ["Fantasy", "Slice of Life", "Raro"],
    "description": "Chise was an office worker.<br><br>Now she is a <i>witch</i> &amp; more.\n(Source: J-Novel Club)",
    "staff": {"edges": [{"role": "Illustration", "node": {"name": {"full": "Kei"}}},
                        {"role": "Story", "node": {"name": {"full": "Aloha Zaregoto", "native": "アロハ座長"}}}]},
    "characters": {"edges": [{"role": "MAIN", "node": {"name": {"full": "Chise Itou"}}},
                             {"role": "SUPPORTING", "node": {"name": {"full": None}}},
                             {"role": "BACKGROUND", "node": {"name": {"full": "Teto"}}}]}}]}}}


def test_anilist_results_and_fill_only_empty_fields():
    from lnc.ventana import app

    found = app._anilist_results(ANILIST_SAMPLE)
    assert found == [{"name": "Maryoku Cheat na Majo ni Narimashita (2019) · I Became a Witch with Cheat Mana",
                      "author": "Aloha Zaregoto", "illustrator": "Kei", "original_title": "魔力チートな魔女になりました",
                      "author_native": "アロハ座長", "illustrator_native": "",
                      "romaji_title": "Maryoku Cheat na Majo ni Narimashita",
                      "subjects": "Fantasía, Recuentos de la vida, Raro",
                      "description": "Chise was an office worker.\n\nNow she is a witch & more.",
                      "characters": [("Chise Itou", "MAIN"), ("Teto", "BACKGROUND")]}], found
    assert app._anilist_results({"errors": [{"message": "x"}]}) == []
    original = app.urllib.request.urlopen
    app.urllib.request.urlopen = lambda *args, **kwargs: (_ for _ in ()).throw(OSError("sin red"))
    try:
        app._lookup("Maryoku")
        raise AssertionError("sin red debía fallar")
    except ValueError as e:
        assert "No se pudo consultar AniList" in str(e) and "sin red" in str(e), e
    finally:
        app.urllib.request.urlopen = original
    root, window = visible_window()
    asked = []
    original = app.messagebox.askyesno
    app.messagebox.askyesno = lambda title, message: asked.append(message) or True
    try:
        window.author_var.set("Autor del PDF")
        window.apply_online(found[0])
        got = (window.author_var.get(), window.illustrator_var.get(), window.subjects_var.get(), window.description)
        natives = (window.author_native_var.get(), window.romaji_title_var.get())
    finally:
        app.messagebox.askyesno = original
        window.close()
    assert got == ("Autor del PDF", "Kei", "Fantasía, Recuentos de la vida, Raro",
                   "Chise was an office worker.\n\nNow she is a witch & more."), got
    assert "Aloha" not in asked[0] and "Ilustrador/a: Kei" in asked[0] and "en inglés" in asked[0], asked
    assert natives == ("アロハ座長", "Maryoku Cheat na Majo ni Narimashita"), natives  # para «Más datos…»


def test_window_character_page():
    """«Página de personajes»: solo los principales vienen marcados, cada fila cuenta cuántas veces sale el
    nombre en el libro (y se recalcula al escribir), la página va antes del primer capítulo y Ctrl+Z la quita."""
    from lnc.ventana import app

    pdf = TMP / "Personajes - Volumen 1.pdf"
    make_novel().replace(pdf)
    root, window = visible_window()
    window.pdf = pdf
    window.show_book(convert.analyze(pdf))
    chapters = [i for i in window.tree.get_children() if window.tree.set(i, "inc") == app.ON]
    blocks = len(window.book.blocks)
    window.character_dialog([("Tom Cat", "MAIN"), ("Jerry", "SUPPORTING")])
    root.update()
    rows = root.dialogs()[-1].parts["rows"]
    checked = [row["check"].isChecked() for row in rows]
    before = rows[0]["count"].text()
    rows[0]["name"].setText("Tom")
    after = rows[0]["count"].text()
    rows[0]["note"].setText("el gato")
    root.dialogs()[-1].parts["save"]()
    root.update()
    first = int(chapters[0])
    page = [b.html for b in window.book.blocks[first:first + 2]], window.tree.set(str(first), "inc")
    window.undo()
    undone = len(window.book.blocks)
    window.close()
    assert checked == [True, False] and before == "0 veces" and after == "1 vez", (checked, before, after)
    assert page == (["Personajes", "<b>Tom</b>: el gato"], app.ON), page
    assert undone == blocks, (undone, blocks)


def test_window_new_volume_inherits_series_data():
    folder = series_folder()
    review_volume_one(folder)
    root, window = visible_window()
    window.pdf = folder / "Mi Serie - Volumen 02.pdf"
    window.show_book(convert.analyze(window.pdf))
    got = (window.publisher_var.get(), window.translator_var.get(), window.style_var.get(), window.replacements,
           window.description, window.volume_var.get(), window.tree.set(first_title(window), "title"))
    status = window.status.text()
    window.close()
    assert got == ("Grupo X", "Ana", "Moderno", [["Primera", "Inicial"]], "", "2", "Capitulo 1: Inicio"), got
    assert "otro tomo" in status, status


def test_window_series_translation_glossary_reaches_every_volume():
    """Making Magic: el glosario de traducción y los personajes se hicieron en el EPUB «(LNC)» del tomo 1, pero en la
    carpeta está también la revisión del EPUB original del tomo 1, sin glosario y guardada después: el tomo 2
    heredaba de esa, vacía. Cada dato sale del tomo más reciente que lo tiene. Un tomo que ya tenía revisión (se
    convirtió la serie antes de traducir) toma el glosario y los personajes si los suyos están vacíos; si tiene los
    suyos, se quedan."""
    import json
    from lnc.ventana import app

    folder = series_folder()
    terms, notes = [["Lady Teto", "Señorita Teto"]], "Teto: chica alegre, trata de tú"
    for n, (name, glossary, people) in enumerate((("Mi Serie - Volumen 01 (LNC)", terms, notes),
                                                  ("Mi Serie - Volumen 01", [], ""))):
        path = folder / f"{name}.lnepub.json"
        path.write_text(json.dumps({"series": "Mi Serie", "tr_glossary": glossary, "tr_notes": people}), encoding="utf-8")
        os.utime(path, (1_700_000_000 + n, 1_700_000_000 + n))  # la del EPUB original, más reciente
    got = []
    for opened_before in (False, True):
        root, window = visible_window()
        window.pdf = folder / "Mi Serie - Volumen 02.pdf"
        window.show_book(convert.analyze(window.pdf))
        got.append((window.tr_glossary, window.tr_notes))
        if not opened_before:  # deja el tomo 2 con revisión y sin glosario, como al convertir la serie primero
            window.tr_glossary, window.tr_notes = [], ""
        window.close()
    root, window = visible_window()
    window.pdf = folder / "Mi Serie - Volumen 02.pdf"
    window.show_book(convert.analyze(window.pdf))
    window.tr_glossary = [["Lady Teto", "Dama Teto"]]  # el suyo propio
    window.close()
    root, window = visible_window()
    window.pdf = folder / "Mi Serie - Volumen 02.pdf"
    window.show_book(convert.analyze(window.pdf))
    own = window.tr_glossary
    window.close()
    assert got == [(terms, notes), (terms, notes)], got
    assert own == [["Lady Teto", "Dama Teto"]], own


def test_batch_converts_with_review_and_inherited_data():
    from lnc.ventana import app

    folder = series_folder()
    review_volume_one(folder)
    pdfs = [str(folder / f"Mi Serie - Volumen 0{n}.pdf") for n in (1, 2)] + [str(folder / "roto.pdf")]
    (folder / "roto.pdf").write_bytes(b"no es un pdf")
    seen = []
    results = app._batch(pdfs, {"style": "Clásico", "shrink": False}, progress=lambda d, t: seen.append((d, t)))
    assert [r[0] for r in results] == ["Mi Serie - Volumen 01.pdf", "Mi Serie - Volumen 02.pdf", "roto.pdf"]
    assert results[0][1] == results[1][1] == "" and results[2][1], results
    assert seen[-1] == (3, 3), seen
    one, two = (folder / f"Mi Serie - Volumen 0{n}.epub" for n in (1, 2))
    assert "Capítulo uno" in epub_text(one) and "Solo del tomo 1." in epub_file(one, "OEBPS/content.opf")
    opf = epub_file(two, "OEBPS/content.opf")
    assert "Grupo X" in opf and "Solo del tomo 1." not in opf, opf
    assert "Inicial linea" in epub_text(two) and "Primera linea" not in epub_text(two)
    assert "sans-serif" in epub_file(two, "OEBPS/style.css")  # estilo heredado, no el de la ventana


def test_window_convert_folder_skips_existing_epubs_on_no():
    import time

    from lnc.ventana import app

    folder = series_folder()
    (folder / "Mi Serie - Volumen 01.epub").write_bytes(b"mio")
    root, window = visible_window()
    asked, done = [], []
    originals = (app.filedialog.askdirectory, app.messagebox.askyesnocancel, app.messagebox.showinfo,
                 app.messagebox.showwarning)
    app.filedialog.askdirectory = lambda **kwargs: str(folder)
    app.messagebox.askyesnocancel = lambda title, message: asked.append(message) or False
    app.messagebox.showinfo = app.messagebox.showwarning = lambda title, message: done.append(message)
    try:
        window.convert_folder()
        deadline = time.time() + 120
        while window.done and time.time() < deadline:
            root.update()
            time.sleep(0.05)
    finally:
        (app.filedialog.askdirectory, app.messagebox.askyesnocancel, app.messagebox.showinfo,
         app.messagebox.showwarning) = originals
        status = window.status.text()
        window.close()
    assert asked and "1 de 2" in asked[0], asked
    assert (folder / "Mi Serie - Volumen 01.epub").read_bytes() == b"mio"  # "No": no se reemplaza
    assert zipfile.is_zipfile(folder / "Mi Serie - Volumen 02.epub")
    assert status == "1 de 1 EPUB generados", (status, done)


def test_omnibus_joins_volumes():
    from lnc.ventana import app

    folder = series_folder()
    out = folder / "recopilatorio.epub"
    pdfs = [str(folder / f"Mi Serie - Volumen 0{n}.pdf") for n in (1, 2)]
    problems = app._omnibus(pdfs, str(out), {"shrink": False})
    nav = epub_file(out, "OEBPS/nav.xhtml")
    titles = re.findall(r'<li><a href="sec\d+\.xhtml">([^<]+)</a>', nav)
    assert problems == [], problems
    assert titles[0] == "Mi Serie - Volumen 1" and "Mi Serie - Volumen 2" in titles, titles
    assert titles.count("Capítulo 1: Inicio") == 2, titles
    assert "Mi Serie - Volúmenes 1-2" in epub_file(out, "OEBPS/content.opf")


def test_window_omnibus_result_stays_out_of_the_open_book():
    """El recopilatorio no es el libro abierto: sus avisos y su versión automática no se apuntan en él (el panel
    de serie mostraba los avisos del recopilatorio en el tomo abierto)."""
    from lnc.ventana import app
    from lnc.ventana import versions

    root, window = versioned_window()
    out = str(TMP / "Recopilatorio.epub")
    saved = app.filedialog.askopenfilenames, app.filedialog.asksaveasfilename, window.run
    app.filedialog.askopenfilenames = lambda **_: (str(TMP / "a.pdf"), str(TMP / "b.pdf"))
    app.filedialog.asksaveasfilename = lambda **_: out
    window.run = lambda work, args, done, **_: done(["un aviso"]) or True
    try:
        window.omnibus()
        root.update()
    finally:
        app.filedialog.askopenfilenames, app.filedialog.asksaveasfilename, window.run = saved
    result = [d.windowTitle() for d in root.dialogs()]
    kept = window.last_problems, versions.load(window.pdf)[0], window.status.text()
    window.close()
    assert kept[:2] == (None, []) and "Recopilatorio.epub" in kept[2], kept
    assert result, "sin el diálogo del EPUB generado"


def test_missing_volumes_text():
    """El panel de serie dice qué tomos enteros faltan entre el primero y el último de cada serie."""
    from lnc.ventana import app
    names = lambda *stems: [Path(f"{s}.pdf") for s in stems]
    one = app._missing_volumes(names("Re Zero - Volumen 01", "Re Zero - Volumen 03", "Re Zero - Volumen 1.5",
                                     "Re Zero Extra"))
    two = app._missing_volumes(names("Kage Vol 1", "Kage Vol 4"))
    many = app._missing_volumes(names("Kage Vol 1", "Kage Vol 3", "Kage Vol 5", "Kage Vol 7"))
    series = app._missing_volumes(names("Kage Vol 1", "Kage Vol 3", "Nageki Vol 2", "Nageki Vol 4"))
    none = app._missing_volumes(names("Kage Vol 1", "Kage Vol 2", "Suelto"))
    assert one == "Falta el tomo 2", one
    assert two == "Faltan los tomos 2 y 3", two
    assert many == "Faltan los tomos 2, 4 y 6", many
    assert series == "Kage: falta el tomo 2\nNageki: falta el tomo 3", series
    assert none == "", none


def test_window_anilist_picks_the_closest_title_first():
    """AniList ordena por popularidad: con «Nageki no Bourei wa Intai Shitai» salía elegida primero otra serie del
    autor (… Bouken Shitai …). La más parecida va arriba y elegida, y los nombres largos no piden barra horizontal."""
    from lnc.ventana import app
    found = [{"name": "Nageki no Bourei wa Bouken Shitai: Nageki no Bourei wa Intai Shita Tanpenshuu (2025)",
              "romaji_title": "Nageki no Bourei wa Bouken Shitai: Nageki no Bourei wa Intai Shita Tanpenshuu"},
             {"name": "Nageki no Bourei wa Intai Shitai: Saijiyaku Hunter ni Yoru Saikiyou Party Ikusei Jutsu (2018)"
                      " · Let This Grieving Soul Retire",
              "romaji_title": "Nageki no Bourei wa Intai Shitai: Saijiyaku Hunter ni Yoru Saikiyou Party Ikusei Jutsu"}]
    root, window = visible_window()
    chosen = []
    window.pick_online(found, "Nageki no Bourei wa Intai Shitai", chosen.append)
    win, box, pick = window.online_window
    first, wrap = box.currentItem().text(), box.wordWrap()
    pick()
    window.close()
    assert first.startswith("Nageki no Bourei wa Intai Shitai:") and wrap, (first, wrap)
    assert chosen and chosen[0] is found[1], chosen


def test_window_series_panel_shows_missing_and_sent():
    """Con los tomos 1 y 3, el panel avisa del 2; el envío al lector apuntado sale en la columna «Enviado»."""
    from lnc.ventana import app
    folder = TMP / f"serie-{time_ns()}"
    folder.mkdir()
    for n in (1, 3):
        with pymupdf.open() as doc:
            add_page(doc, 1, [(72, 100, "Texto.", 11, "cour")])
            doc.save(folder / f"Serie - Volumen 0{n}.pdf")
    (folder / "Serie - Volumen 01.epub").write_bytes(b"x")
    root, window = visible_window()
    app._record_send(folder / "Serie - Volumen 01.epub", "USB")
    window.pdf = folder / "Serie - Volumen 01.pdf"
    review = {"blocks": 1, "rows": {}, "problems": [],  # tomo 3 revisado sin EPUB: sus avisos no son «Ninguno»
              "pdf": app._fingerprint(folder / "Serie - Volumen 03.pdf")}
    app._review_path(folder / "Serie - Volumen 03.pdf").write_text(json.dumps(review), encoding="utf-8")
    window.series_var.set("Mi Serie")
    window.series_panel()
    root.update()
    win, table = window.series_window
    sent = [table.set(i, "sent") for i in table.get_children()]
    warn = [table.set(i, "warn") for i in table.get_children()]
    labels = [w.text() for w in win.findChildren(app.QLabel)]
    title = win.windowTitle()
    window.close()
    assert sent == [f"USB · {app.datetime.now():%d/%m}", "—"], sent
    assert "Falta el tomo 2" in labels, labels
    assert title == "Serie · Mi Serie" and warn[1] == "—", (title, warn)


def test_volume_status_in_progress_and_not_started():
    """«Revisado» es solo el ✓ de un capítulo: un tomo con revisión guardada pero sin EPUB está «En curso», y
    sin revisión «Sin empezar»."""
    from lnc.ventana import app

    pdf = TMP / "estado-tomo.pdf"
    pdf.write_bytes(make_novel().read_bytes())
    for path in (app._review_path(pdf), app._volume_epub(pdf)):
        path.unlink(missing_ok=True)
    root, window = visible_window()
    fresh = app._volume_status(pdf)
    window.pdf = pdf
    window.show_book(convert.analyze(pdf))
    window.save_review()
    reviewed = sum(window.tree.set(i, "ok") == "✓" for i in window.tree.get_children())
    started = app._volume_status(pdf)
    epub = app._volume_epub(pdf)
    epub.write_bytes(b"x")
    stamp = app._review_path(pdf).stat().st_mtime
    os.utime(epub, (stamp - 100, stamp - 100))
    stale = app._volume_status(pdf)
    os.utime(epub, (stamp + 100, stamp + 100))
    done = app._volume_status(pdf)
    window.close()
    epub.unlink()
    app._review_path(pdf).unlink()
    assert fresh == "Sin empezar" and reviewed == 0 and started == "En curso, sin EPUB", (fresh, reviewed, started)
    assert stale == "EPUB anterior a la revisión" and done == "EPUB generado", (stale, done)


def test_window_series_panel_selects_open_book_and_enables_open():
    """V10: al abrir el panel de serie queda seleccionada la fila del tomo abierto (o la primera sin libro abierto),
    «Abrir» está activo y la cabecera cabe en una sola línea."""
    from lnc.ventana import app
    from PySide6.QtWidgets import QPushButton

    folder = TMP / f"serie-v10-{time_ns()}"
    folder.mkdir()
    vols = []
    for n in (1, 2):
        path = folder / f"Serie - Volumen 0{n}.pdf"
        with pymupdf.open() as doc:
            add_page(doc, 1, [(72, 100, f"Capítulo {n}", 18, "helv"), (72, 140, "Texto del tomo.", 11, "cour")])
            doc.save(path)
        vols.append(path)
    root, window = visible_window()
    window.pdf = vols[1]
    window.show_book(convert.analyze(vols[1]))
    window.series_panel()
    root.update()
    win, table = window.series_window
    open_btn = next(b for b in win.findChildren(QPushButton) if b.text() == "Abrir")
    with_book = (table.selection(), open_btn.isEnabled(), open_btn.objectName())
    header_h = table.header().height()
    line_h = table.fontMetrics().height()
    warn_room = (table.columnWidth(2), table.header().fontMetrics().horizontalAdvance("Avisos del EPUB"))
    win.close()

    window.pdf = None
    askdir = app.filedialog.askdirectory
    app.filedialog.askdirectory = lambda **kw: str(folder)
    try:
        window.series_panel()
        root.update()
        win2, table2 = window.series_window
        open_btn2 = next(b for b in win2.findChildren(QPushButton) if b.text() == "Abrir")
        without_book = (table2.selection(), open_btn2.isEnabled())
    finally:
        app.filedialog.askdirectory = askdir
        window.close()

    assert with_book == ((str(vols[1]),), True, "primary"), with_book
    assert without_book == ((str(vols[0]),), True), without_book
    assert header_h <= line_h + 18 and warn_room[0] >= warn_room[1] + 16, (header_h, line_h, warn_room)


def test_window_series_panel_header_single_line_and_vcentered():
    """V10: la cabecera del Panel de serie tiene altura de una sola línea y todos los títulos centrados en vertical
    (incluido «Tomo», que quedaba arriba por faltar AlignVCenter)."""
    from PySide6.QtCore import Qt

    folder = TMP / f"serie-hdr-{time_ns()}"
    folder.mkdir()
    pdf = folder / "Serie - Volumen 01.pdf"
    with pymupdf.open() as doc:
        add_page(doc, 1, [(72, 100, "Capítulo 1", 18, "helv"), (72, 140, "Texto.", 11, "cour")])
        doc.save(pdf)
    root, window = visible_window()
    try:
        window.pdf = pdf
        window.show_book(convert.analyze(pdf))
        window.series_panel()
        root.update()
        win, table = window.series_window
        hdr = table.header()
        aligns = [table.headerItem().textAlignment(n) for n in range(table.columnCount())]
        elide = hdr.textElideMode()
        h_normal = hdr.height()
        table.setColumnWidth(2, 70)  # incluso estrechada, no parte a dos líneas
        root.update()
        h_narrow = hdr.height()
        line_h = hdr.fontMetrics().height()
        win.close()
    finally:
        window.close()
    assert aligns[0] == int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter), aligns
    assert all(a & int(Qt.AlignmentFlag.AlignVCenter) for a in aligns), aligns
    assert elide == Qt.TextElideMode.ElideRight, elide
    assert h_normal <= line_h + 18 and h_narrow == h_normal, (h_normal, h_narrow, line_h)


def test_window_anilist_results_show_two_lines_with_muted_subtitle():
    """Menor 6: «Resultados de AniList» muestra cada serie en dos líneas (título principal arriba y año · título en
    inglés debajo más pequeño y en color muted), manteniendo selección y doble clic."""
    from lnc.ventana import app
    import shiboken6
    from lnc.qt import theme
    from PySide6.QtCore import QRect
    from PySide6.QtGui import QImage, QPainter
    from PySide6.QtWidgets import QStyleOptionViewItem

    found = [{"name": "Nageki no Bourei wa Intai Shitai: Saijiyaku Hunter (2018) · Let This Grieving Soul Retire",
              "romaji_title": "Nageki no Bourei wa Intai Shitai: Saijiyaku Hunter"},
             {"name": "Solo Titulo (2024)", "romaji_title": "Solo Titulo"}]
    root, window = visible_window()
    chosen = []
    try:
        window.pick_online(found, "Nageki no Bourei wa Intai Shitai", chosen.append)
        root.update()
        win, box, _ = window.online_window
        texts = [box.item(n).text() for n in range(box.count())]
        delegate = box.itemDelegate()
        assert isinstance(delegate, app._OnlineItem)
        muted_drawn = {}
        smaller_sub = delegate._sub_font(box.font()).pointSizeF() < box.font().pointSizeF()
        for choice, dark in (("Claro", False), ("Oscuro", True)):
            window.theme_var.set(choice)
            window.apply_theme()
            img = QImage(620, 60, QImage.Format.Format_ARGB32)
            img.fill(theme.colors(dark)["base"])
            opt = QStyleOptionViewItem()
            opt.rect = QRect(0, 0, 620, 60)
            opt.font = box.font()
            opt.widget = box
            painter = QPainter(img)
            painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, False)
            delegate.paint(painter, opt, box.model().index(0, 0))
            painter.end()
            want_ink = theme.colors(dark)["ink"].lower()
            want_muted = theme.colors(dark)["muted"].lower()
            seen = {img.pixelColor(x, y).name().lower() for y in range(img.height()) for x in range(img.width())}
            muted_drawn[choice] = want_ink in seen and want_muted in seen
        box.setCurrentRow(1)
        box.itemDoubleClicked.emit(box.item(1))
        root.update()
        closed_after = not (shiboken6.isValid(win) and win.isVisible())
    finally:
        window.close()
    assert texts[0] == "Nageki no Bourei wa Intai Shitai: Saijiyaku Hunter\n2018 · Let This Grieving Soul Retire", texts
    assert texts[1] == "Solo Titulo\n2024", texts
    assert smaller_sub and all(muted_drawn.values()), (smaller_sub, muted_drawn)
    assert closed_after and chosen == [found[1]], (closed_after, chosen)


def test_window_data_panel_date_picker_opens_and_fills_date():
    """I6a: en «Editar datos», el botón «Elegir…» junto a Fecha abre un calendario en la fecha válida del campo (si
    la hay) y al elegir un día escribe AAAA-MM-DD, sin impedir escribir solo el año a mano."""
    from PySide6.QtCore import QDate
    from PySide6.QtWidgets import QCalendarWidget, QPushButton

    root, window = visible_window()
    try:
        window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                                          convert.Block("p", 1, "Texto.")], [0]))
        window.toggle_data()
        root.update()
        pick_btn = next((b for b in window.data_panel.findChildren(QPushButton) if b.text() == "Elegir…"), None)
        tip = pick_btn.toolTip() if pick_btn else ""
        # Con fecha válida en el campo, el calendario abre en ella
        window.date_var.set("2024-05-03")
        pick_btn.click()
        root.update()
        pop, cal = window.date_popup
        opened_on = (pop.isVisible(), isinstance(cal, QCalendarWidget),
                     cal.selectedDate(), cal.yearShown(), cal.monthShown())
        # Barra de meses con el fondo de la tarjeta (no el azul de selección) y días de otros meses atenuados
        from PySide6.QtGui import QPalette
        from PySide6.QtWidgets import QAbstractItemView, QWidget
        from lnc.qt import theme
        bar = cal.findChild(QWidget, "qt_calendar_navigationbar")
        days = cal.findChild(QAbstractItemView)
        look = (bar.palette().color(bar.backgroundRole()).name(),
                days.palette().color(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text).name())
        wanted = (theme.colors(window.dark)["card"], theme.colors(window.dark)["hint"])
        # Al elegir un día se escribe AAAA-MM-DD y se cierra el popup
        cal.clicked.emit(QDate(2025, 11, 7))
        root.update()
        after_pick = (window.date_var.get(), pop.isVisible())
        # Escribir solo el año sigue funcionando sin romperse
        window.date_var.set("2024")
        pick_btn.click()
        root.update()
        pop2, _ = window.date_popup
        year_only = (window.date_var.get(), pop2.isVisible())
        pop2.close()
    finally:
        window.close()
    assert pick_btn is not None and tip == "Elegir la fecha en un calendario", (pick_btn, tip)
    assert opened_on == (True, True, QDate(2024, 5, 3), 2024, 5), opened_on
    assert look == wanted, (look, wanted)
    assert after_pick == ("2025-11-07", False), after_pick
    assert year_only == ("2024", True), year_only
