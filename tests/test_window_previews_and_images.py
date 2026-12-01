import re
import zipfile
import pymupdf
from lnc.motor import convert

from tests.helpers import (
    JPEG,
    add_page,
    epub_file,
    epub_text,
    first_title,
    jpeg,
    make_covers,
    make_novel,
    time_ns,
    two_color,
    visible_window,
)

TMP = None


def test_window_lists_all_headings_with_chapters_checked():
    """La lista muestra también los subtítulos, desmarcados, para poder convertirlos en capítulo."""
    from lnc.ventana import app

    root, window = visible_window()
    book = convert.Book("Libro", "", b"", [
        convert.Block("heading", 1, "Capitulo 1: Inicio"),
        convert.Block("p", 1, "Texto."),
        convert.Block("heading", 2, "El lado de la bruja"),
        convert.Block("p", 2, "Mas texto."),
    ], [0])
    window.show_book(book)
    rows = [(window.tree.set(i, "inc"), window.tree.set(i, "title")) for i in window.tree.get_children()]
    root.destroy()
    assert rows == [(app.ON, "Capitulo 1: Inicio"), (app.OFF, "El lado de la bruja")], rows


def test_window_subtitles_continue_their_chapter():
    """Maryoku 6: la vista previa de un capítulo sigue con sus subtítulos («El lado del gran anciano»), no se
    corta en el primero; un subtítulo quitado no sale. En la columna Tipo, una flecha baja de cada capítulo a
    sus filas (subtítulos, quitados…); lo de antes del primer capítulo no cuelga de nada."""
    from lnc.ventana import app

    root, window = visible_window()
    book = convert.Book("Libro", "", b"", [
        convert.Block("heading", 1, "Lado previo"), convert.Block("p", 1, "Antes."),
        convert.Block("heading", 2, "Capítulo 22: Seguimos"), convert.Block("p", 2, "Uno."),
        convert.Block("heading", 3, "El lado del gran anciano"), convert.Block("p", 3, "Texto A. " + "palabra " * 690),
        convert.Block("heading", 4, "El lado quitado"), convert.Block("p", 4, "Texto B."),
        convert.Block("heading", 5, "Cazadores furtivos"), convert.Block("p", 5, "Dos."),
        convert.Block("heading", 6, "El lado de la bruja"), convert.Block("p", 6, "Texto C."),
    ], [2, 8])
    window.show_book(book)
    window.tree.selection_set("6")
    window.shortcut(app.CUT)
    window.tree.selection_set("2")
    root.update()
    with zipfile.ZipFile(window.preview_path) as z:
        body = "".join(z.read(n).decode() for n in z.namelist() if re.fullmatch(r"OEBPS/sec\d+\.xhtml", n))
    branches = dict(window.tree.branches)
    values = [window.tree.set(i, "inc") for i in ("0", "4", "10")]
    reading = window.tree.set("2", "min")  # el capítulo se lee con sus subtítulos: 3 min, no 1
    window.tree.selection_set("8")
    window.epub_step(-1)  # hacia atrás desde el capítulo siguiente: el capítulo 22, no su subtítulo
    back = window.tree.selection()
    window.close()
    assert "El lado del gran anciano" in body and "Texto A." in body and "Uno." in body, body
    assert "Texto B." not in body and "Dos." not in body, body
    assert branches == {"2": "root", "4": "mid", "6": "last", "8": "root", "10": "last"}, branches
    assert values == [app.OFF] * 3, values
    assert back == ("2",), back
    assert reading == "3 min", reading


def test_window_previews_pdf_page_and_epub_for_selected_title():
    """Al seleccionar un título se ven su página del PDF y cómo quedará en el EPUB."""
    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    window.tree.selection_set(first_title(window))  # Capitulo 1: Inicio, página 3
    root.update()
    widths = [view.image.width() if view.image else 0 for view in (window.pdf_view, window.epub_view)]
    caption = window.pdf_caption.text()
    window.close()
    assert widths[0] > 0, "sin vista previa del PDF"
    assert widths[1] > 0, "sin vista previa del EPUB"
    assert "página 3" in caption, caption


def test_window_bottom_bar_stays_visible_with_previews():
    """En pantallas bajas las vistas previas no deben empujar fuera la barra de progreso y el botón."""
    root, window = visible_window()
    root.geometry("1300x600+0+0")
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    window.tree.selection_set(first_title(window))
    root.update()
    from PySide6.QtCore import QPoint

    bottom = window.root.height()
    shown = [(w.isVisible(), w.mapTo(window.root, QPoint(0, w.height())).y() <= bottom)
             for w in (window.gen_btn, window.status, window.quality_btn)]
    idle_hidden = not window.progress.isVisible()
    image_height = window.pdf_view.image.height() if window.pdf_view.image else 0
    fits = window.root.minimumSizeHint().height() <= 600 and window.root.height() == 600  # no crece por debajo
    window.close()
    assert shown == [(True, True)] * 3 and idle_hidden, (shown, idle_hidden)
    assert 0 < image_height < 560, image_height  # se ajustó al alto disponible
    assert fits, window.root.minimumSizeHint()


def test_window_fits_the_free_screen_area():
    """Al abrir, la ventana cabe en la pantalla sin la barra de tareas (1366×768: «Generar EPUB» a la vista)."""
    from lnc.ventana import app
    from lnc.util import sidefiles

    sidefiles.SETTINGS = TMP / f"ajustes-{time_ns()}.json"
    window = app.App(app.Window())
    area = window.root.screen().availableGeometry()
    inside = area.contains(window.root.geometry())
    window.root.on_close = None
    window.close()
    assert inside, (area, window.root.geometry())


def test_window_epub_preview_follows_include_mark():
    """Desmarcar un título regenera la vista previa del EPUB: pasa de capítulo a subtítulo."""
    from types import SimpleNamespace

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    item = first_title(window)
    window.tree.selection_set(item)
    root.update()
    x, y, w, h = window.tree.bbox(item, "inc")
    window.on_click(SimpleNamespace(x=x + w // 2, y=y + h // 2))  # desmarcar
    root.update()
    with zipfile.ZipFile(window.preview_path) as z:
        body = "".join(z.read(n).decode() for n in z.namelist() if re.fullmatch(r"OEBPS/sec\d+\.xhtml", n))
    window.close()
    assert re.search(r"<h2[^>]*>Capítulo 1: Inicio</h2>", body), re.findall(r"<h\d[^>]*>[^<]*</h\d>", body)


def test_window_series_fields_reach_the_epub():
    """La ventana muestra serie y volumen deducidos; lo que el usuario escriba llega al EPUB."""
    import time

    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = TMP / "Mi Serie - Volumen 03.pdf"
    make_novel().replace(window.pdf)
    window.show_book(convert.analyze(window.pdf))
    shown = (window.series_var.get(), window.volume_var.get())
    window.series_var.set("Serie Corregida")
    window.volume_var.set("4")
    out = TMP / "desde-ventana.epub"
    originals = app.filedialog.asksaveasfilename, app.messagebox.showinfo
    app.filedialog.asksaveasfilename = lambda **kwargs: str(out)
    app.messagebox.showinfo = lambda *args: None
    try:
        window.generate()
        deadline = time.time() + 60
        while window.done and time.time() < deadline:
            root.update()
            time.sleep(0.05)
    finally:
        app.filedialog.asksaveasfilename, app.messagebox.showinfo = originals
        window.close()
    assert shown == ("Mi Serie", "3"), shown
    with zipfile.ZipFile(out) as z:
        opf = z.read("OEBPS/content.opf").decode()
    assert "Serie Corregida" in opf and 'content="4"' in opf, opf[:400]


def test_window_removed_section_preview_and_epub():
    """Un título en "Quitar": la vista previa lo avisa y la sección no llega al EPUB."""
    import time

    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    item = first_title(window)  # Capitulo 1: Inicio
    window.tree.selection_set(item)
    root.update()
    window.tree.set(item, "inc", app.CUT)
    window.update_preview()
    preview = (window.epub_view.message, window.epub_view.image)
    out = TMP / "quitado-desde-ventana.epub"
    originals = app.filedialog.asksaveasfilename, app.messagebox.showinfo
    app.filedialog.asksaveasfilename = lambda **kwargs: str(out)
    app.messagebox.showinfo = lambda *args: None
    try:
        window.generate()
        deadline = time.time() + 60
        while window.done and time.time() < deadline:
            root.update()
            time.sleep(0.05)
    finally:
        app.filedialog.asksaveasfilename, app.messagebox.showinfo = originals
        window.close()
    assert preview == ("Esta sección no irá en el EPUB", None), preview
    text = epub_text(out)
    assert "Capítulo 1: Inicio" not in text and "Primera linea" not in text
    assert "Capítulo 2: Final" in text  # la limpieza tipográfica pone la tilde


def test_window_typography_checkbox_reaches_the_epub():
    """La casilla viene marcada; desmarcada, el EPUB conserva la tipografía original."""
    import time

    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Cap 1"),
                                                      convert.Block("p", 1, 'Dijo "hola"...')], [0]))
    default = window.typography_var.get()
    window.typography_var.set(False)
    out = TMP / "sin-tipografia.epub"
    originals = app.filedialog.asksaveasfilename, app.messagebox.showinfo
    app.filedialog.asksaveasfilename = lambda **kwargs: str(out)
    app.messagebox.showinfo = lambda *args: None
    try:
        window.generate()
        deadline = time.time() + 60
        while window.done and time.time() < deadline:
            root.update()
            time.sleep(0.05)
    finally:
        app.filedialog.asksaveasfilename, app.messagebox.showinfo = originals
        window.close()
    assert default is True
    assert 'Dijo "hola"...' in epub_text(out)


def long_book(paragraphs=80):
    blocks = [convert.Block("heading", 1, "Cap 1")]
    blocks += [convert.Block("p", 1, f"Parrafo {n} " + "texto de relleno " * 12) for n in range(paragraphs)]
    return convert.Book("Libro", "", b"", blocks, [0])


def test_window_highlights_detected_title_on_pdf_preview():
    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    window.tree.selection_set(first_title(window))
    root.update()
    canvas = window.pdf_view
    boxes = [rect for rect, _ in canvas.marks]
    coords = [boxes[0].left(), boxes[0].top(), boxes[0].right(), boxes[0].bottom()] if boxes else []
    size = (canvas.image.width(), canvas.image.height())  # la página sobre la que va el recuadro
    window.close()
    assert coords, "sin recuadro sobre el título"
    assert 0 <= coords[0] < coords[2] <= size[0] and 0 <= coords[1] < coords[3] <= size[1], (coords, size)


def test_window_preview_page_navigation():
    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(long_book())
    window.tree.selection_set(first_title(window))
    root.update()
    window.pdf_step(1)
    pdf_caption = window.pdf_caption.text()
    first = window.epub_caption.text()
    window.epub_step(1)
    second = window.epub_caption.text()
    window.epub_step(-5)  # no baja de la primera
    back = window.epub_caption.text()
    window.close()
    assert "página 2" in pdf_caption, pdf_caption
    assert "1/" in first and "2/" in second and "1/" in back, (first, second, back)


def test_window_contents_row_looks_for_the_printed_index_once():
    """«Contenido»: buscar el índice impreso leía 30 páginas en cada cambio de la opción y, en un EPUB, contar sus
    páginas lo compone entero (registro.log: 2,3 s congelada al abrir un EPUB japonés). Una vez por documento."""
    root, window = visible_window()
    try:
        window.pdf = make_novel()
        window.show_book(convert.analyze(window.pdf))
        first = window.toc_page()
        calls = []
        real = type(window.pdf_doc).load_page
        type(window.pdf_doc).load_page = lambda self, *a, **k: calls.append(a) or real(self, *a, **k)
        try:
            window.contents_var.set(not window.contents_var.get())
            window.contents_var.set(not window.contents_var.get())
            again = window.toc_page()
        finally:
            type(window.pdf_doc).load_page = real
    finally:
        window.close()
    assert again == first and calls == [], calls


def test_window_printed_index_comes_from_the_worker():
    """Strange Grief 1: aun una vez, leer sus 30 primeras páginas buscando el índice congelaba la ventana 0,8 s al
    mostrar el libro (registro.log, .exe). Lo busca el proceso de trabajo con el análisis (_analyze)."""
    from lnc.ventana import app
    root, window = visible_window()
    try:
        window.pdf = make_novel()
        result = app._analyze(str(window.pdf))
        real, read = pymupdf.Page.get_text, []
        pymupdf.Page.get_text = lambda self, *a, **k: read.append(self.number) or real(self, *a, **k)
        try:
            window.show_book(*result)
            page = window.toc_page()
        finally:
            pymupdf.Page.get_text = real
    finally:
        window.close()
    assert result[4] == {"toc": 0, "jpx": []} and page == 0, (result[4], page)  # make_novel: índice en la primera
    assert 0 not in read, read


def test_window_thumbnails_stop_each_batch_in_time():
    """Re:Zero 1 (EPUB): la primera tanda de miniaturas eran sus 6 láminas a color y paraba la ventana 0,9 s. Una
    tanda dibuja al menos una página y deja el resto para la siguiente cuando se le acaba el tiempo."""
    from lnc.ventana import app
    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    saved, app.preview.THUMBS_TICK_S = app.preview.THUMBS_TICK_S, 0
    try:
        window.thumb_job += 1  # sin las tandas que show_book ya dejó en marcha
        window.thumbs = {}
        window.add_thumbs(window.thumb_job, 0, set(), set())
        first = sorted(window.thumbs)
    finally:
        app.preview.THUMBS_TICK_S = saved
        window.close()
    assert first == [0], first


def test_window_reading_skips_illustrations_inside_a_chapter():
    """Re:Zero 1 (EPUB): su primer capítulo es la portada con las láminas a color. ▶ al final de un capítulo pasa al
    siguiente, no a sus ilustraciones, que ya se vieron con él (salían dos veces); ◀ desde el siguiente vuelve al
    capítulo. Las de antes del primer capítulo sí se leen una a una, y una ilustración seleccionada, también."""
    root, window = visible_window()
    picture = _jpeg_bytes()
    blocks = [convert.Block("image", 1, image=picture), convert.Block("heading", 2, "Cap 1"),
              convert.Block("image", 2, image=picture), convert.Block("p", 2, "Uno."),
              convert.Block("image", 3, image=picture), convert.Block("heading", 4, "Cap 2"),
              convert.Block("p", 4, "Dos."), convert.Block("image", 4, image=picture)]
    window.show_book(convert.Book("Libro", "", b"", blocks, [1, 5]))
    steps = []
    for start, delta in (("0", 1), ("1", 1), ("5", -1), ("2", 1), ("5", 1)):
        window.tree.selection_set(start)
        root.update()
        window.epub_page, window.epub_pages = 0, 0  # en el borde de la sección: ▶ ◀ pasan de fila
        window.epub_step(delta)
        steps.append(window.tree.selection()[0])
    window.close()
    assert steps == ["1", "5", "1", "5", "5"], steps


def _jpeg_bytes():
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 60), False)
    pix.clear_with(200)
    return pix.tobytes("jpeg")


def test_window_original_and_epub_previews_follow_each_other():
    """Original y EPUB sincronizados: pasar página en el EPUB lleva el original a la página de ese texto, y pasarla
    en el original lleva el EPUB a la suya; una página de otra sección elige su fila."""
    root, window = visible_window()
    window.pdf = make_novel()  # 5 páginas
    blocks = [convert.Block("heading", 1, "Cap 1")]
    blocks += [convert.Block("p", 1 + n // 12, f"Parrafo {n} " + "texto de relleno " * 12) for n in range(36)]
    blocks += [convert.Block("heading", 5, "Cap 2"), convert.Block("p", 5, "Final del libro.")]
    window.show_book(convert.Book("Libro", "", b"", blocks, [0, 37]))
    window.tree.selection_set("0")
    root.update()
    pages = []
    while window.epub_page < window.epub_pages - 1:
        window.epub_step(1)
        pages.append(window.pdf_page)
    last = window.pdf_page, window.epub_page
    window.pdf_step(-1)  # a la página 2 del original: el EPUB vuelve a donde empieza su texto
    firsts = window.epub_firsts()
    back = window.pdf_page, window.epub_page, firsts[window.epub_page] <= 13 < (firsts + [99])[window.epub_page + 1]
    for _ in range(3):  # la página 5 es del capítulo 2
        window.pdf_step(1)
    other = window.tree.selection()[0], window.epub_page, window.pdf_page
    window.close()
    assert pages == sorted(pages) and pages[0] == 0 and last[0] == 2, pages
    assert back[0] == 1 and back[1] < last[1] and back[2], (back, last, firsts)
    assert other == ("37", 0, 4), other


def test_window_list_styles_follow_type():
    from types import SimpleNamespace

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    item = first_title(window)
    root.update()
    x, y, w, h = window.tree.bbox(item, "inc")
    styles = [window.tree.item(item)["tags"]]
    for _ in range(3):
        window.on_click(SimpleNamespace(x=x + w // 2, y=y + h // 2))
        styles.append(window.tree.item(item)["tags"])
    window.close()
    assert [tuple(s) for s in styles] == [("chapter",), ("subtitle",), ("separator",), ("cut",)], styles


def test_window_device_preview_and_dark_mode():
    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(long_book())
    window.tree.selection_set(first_title(window))
    root.update()
    shapes = {}
    for device in ("Móvil", "Tablet"):
        window.device_var.set(device)
        window.draw_epub()
        shapes[device] = window.epub_view.image.height() / window.epub_view.image.width()
    light = sum(window.epub_view.image.pixelColor(2, 2).getRgb()[:3])
    window.dark_var.set(True)
    window.draw_epub()
    dark = sum(window.epub_view.image.pixelColor(2, 2).getRgb()[:3])
    window.close()
    assert shapes["Móvil"] > shapes["Tablet"], shapes  # el móvil es más alargado
    assert light > 600 and dark < 150, (light, dark)


def test_window_dark_mode_keeps_illustrations():
    """Modo oscuro de las vistas previas (PDF y EPUB): invierte papel y texto, no las ilustraciones."""
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=400)
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
    pix.set_rect(pix.irect, (200, 30, 30))  # ilustración roja
    page.insert_image(pymupdf.Rect(100, 100, 200, 200), pixmap=pix)
    page.insert_text((40, 300), "Texto de la novela", fontsize=14)
    root, window = visible_window()
    image, zoom = window.render(page, dark=True)
    art = image.pixelColor(int(150 * zoom), int(150 * zoom)).getRgb()[:3]
    paper = image.pixelColor(int(20 * zoom), int(20 * zoom)).getRgb()[:3]
    window.close()
    assert art[0] > 150 and art[1] < 80, art  # sigue roja, no cian
    assert sum(paper) < 100, paper  # el papel, oscuro


def test_window_thumbnail_strip():
    import time

    root, window = visible_window()
    window.pdf = make_novel()  # 5 páginas: 2 con ilustración, 3 y 4 con título
    window.show_book(convert.analyze(window.pdf))
    deadline = time.time() + 30
    while len(window.thumbs) < 5 and time.time() < deadline:
        root.update()
        time.sleep(0.02)
    count = len(window.thumbs)
    marks = {n: window.strip.outline(n) for n in (1, 2, 4)}  # páginas 2, 3 y 5
    window.jump(3)  # página 4: tiene "Capitulo 2: Final"
    root.update()
    caption = window.pdf_caption.text()
    selected = window.tree.set(window.tree.selection()[0], "title") if window.tree.selection() else ""
    window.close()
    assert count == 5, count
    assert marks[1] == app_colors()["image"] and marks[2] == app_colors()["title"] and marks[4] == "", marks
    assert "página 4" in caption and selected == "Capitulo 2: Final", (caption, selected)


def test_window_strip_thumbnails_stay_put_while_more_arrive():
    """Nageki 1: al cargar, las portadas anchas del principio de la tira y sus vecinas parpadeaban unos segundos.
    Cada tanda nueva apretaba la fila (el hueco interior aún del ancho viejo) y todas las miniaturas se movían y
    se pisaban. Una miniatura ya puesta no se mueve al llegar las siguientes."""
    from PySide6.QtGui import QImage

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))  # la tira se ve: oculta, Qt no la coloca
    window.thumb_job += 1  # sin las tandas de show_book: las pone la prueba
    strip = window.strip
    strip.clear()
    root.update()
    seen, moved = {}, []
    for batch in range(6):
        for n in range(batch * 10, batch * 10 + 10):
            image = QImage(96 if n in (1, 2) else 52, 70, QImage.Format.Format_RGB32)  # 1 y 2: dobles páginas
            image.fill(0x808080)
            strip.add(n, image, "")
        root.update()
        for n, label in strip.labels.items():
            if seen.setdefault(n, label.x()) != label.x():
                moved.append((n, seen[n], label.x()))
    labels = [strip.labels[n] for n in sorted(strip.labels)]
    overlaps = [(a.x(), b.x()) for a, b in zip(labels, labels[1:]) if a.geometry().right() >= b.x()]
    window.close()
    assert not moved, moved[:5]
    assert not overlaps, overlaps[:5]


def test_window_strip_cover_thumbnail_shows_the_cover_in_the_epub():
    """Nageki 1: clic en la miniatura de la portada dejaba en el EPUB la ilustración que estaba antes. La portada
    no es un bloque: su miniatura elige la fila «Portada». Y desde la portada, una página de en medio de un capítulo
    elige ese capítulo, no deja la portada en el EPUB."""
    from lnc.ventana import app

    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "PORTADA", 30, "hebo")])
    add_page(doc, 2, [(72, 100, "Capitulo 1: Inicio", 20, "helv"), (92, 140, "Un parrafo.", 11, "cour")])
    add_page(doc, 3, [(92, 140, "Otro parrafo del mismo capitulo.", 11, "cour")])
    doc.save(TMP / "portada-tira.pdf")
    B = convert.Block
    root, window = visible_window()
    window.pdf = TMP / "portada-tira.pdf"
    window.show_book(convert.Book("Libro", "", b"", [B("heading", 2, "Capitulo 1: Inicio"), B("p", 2, "Un parrafo."),
                                                      B("p", 3, "Otro parrafo del mismo capitulo.")], [0]))
    window.tree.selection_set("0")
    root.update()
    window.jump(0)
    root.update()
    on_cover = window.tree.current(), window.epub_caption.text()
    window.jump(2)
    root.update()
    middle = window.tree.current(), window.pdf_page, window.epub_caption.text()
    window.close()
    assert on_cover == (app.COVER, "EPUB · portada"), on_cover
    assert middle[:2] == ("0", 2) and "portada" not in middle[2], middle


def test_window_quality_report_e_key_opens_the_editor():
    """La solución del informe dice «corrígelo con «Editar texto…» (tecla E)», pero E en la lista del informe no
    hacía nada. Ahora abre el editor en el aviso elegido, como «Abrir en el editor»."""
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtCore import QEvent, Qt

    B = convert.Block
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1: Inicio"),
                                                      B("p", 1, "Ella dijo hola.. y se fue.")], [0]))
    opened = []
    window.edit_issue = opened.append
    window.quality()
    root.update()
    parts = root.dialogs()[-1].parts
    table = parts["table"]
    row = next(i for i in parts["rows"]() if not i.startswith("k:"))
    table.selection_set(row)
    table.keyPressEvent(QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_E, Qt.KeyboardModifier.NoModifier, "e"))
    root.update()
    window.close()
    assert len(opened) == 1, opened


def app_colors():
    from lnc.ventana import app
    return app.MARK_COLORS


def test_window_starts_with_blank_canvases():
    """Al iniciar, las vistas previas y la tira muestran una hoja en blanco, no un hueco vacío."""
    root, window = visible_window()
    root.update()
    message = window.pdf_view.message
    sheets = [int(view.sheet) for view in (window.pdf_view, window.epub_view)]
    placeholders = len(window.strip.blanks)
    window.close()
    assert sheets == [1, 1] and "Abre un PDF" in message, (sheets, message)
    assert placeholders > 0


def test_window_device_change_keeps_layout():
    """Cambiar de dispositivo no cambia el tamaño de las vistas previas ni mueve la lista."""
    root, window = visible_window()
    root.geometry("1366x690+0+0")  # como una pantalla de portátil: ahí se notaba el salto
    window.pdf = make_novel()
    window.show_book(long_book())
    window.tree.selection_set(first_title(window))
    root.update()
    sizes = set()
    for device in ("Móvil", 'E-reader 6"', "Tablet", "Móvil"):
        window.device_var.set(device)
        window.draw_epub()
        root.update()
        sizes.add((window.views.width(), window.epub_view.size_[0], window.epub_view.size_[1], window.tree.width()))
    window.close()
    assert len(sizes) == 1, sizes


def test_window_reviews_illustrations():
    """Las ilustraciones salen en la lista: se pueden quitar, recuperar las descartadas, y eso llega al EPUB."""
    import time
    from types import SimpleNamespace

    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_covers()
    window.show_book(convert.analyze(window.pdf))
    root.update()
    rows = {window.tree.set(i, "title"): i for i in window.tree.get_children()}
    art, decor = rows["Ilustración · página 1"], rows["Ilustración · página 3"]
    types = (window.tree.set(art, "inc"), window.tree.set(decor, "inc"))

    def click(item):
        x, y, w, h = window.tree.bbox(item, "inc")
        window.on_click(SimpleNamespace(x=x + w // 2, y=y + h // 2))

    click(decor)  # Descartada -> Ilustración
    click(art)    # Descartada (es la misma imagen que la portada, la página 1) -> Ilustración
    click(art)    # Ilustración -> Quitar
    window.tree.selection_set(art)
    root.update()
    message = window.epub_view.message
    out = TMP / "ilustraciones-elegidas.epub"
    originals = app.filedialog.asksaveasfilename, app.messagebox.showinfo
    app.filedialog.asksaveasfilename = lambda **kwargs: str(out)
    app.messagebox.showinfo = lambda *args: None
    try:
        window.generate()
        deadline = time.time() + 60
        while window.done and time.time() < deadline:
            root.update()
            time.sleep(0.05)
    finally:
        app.filedialog.asksaveasfilename, app.messagebox.showinfo = originals
        after = (window.tree.set(art, "inc"), window.tree.set(decor, "inc"))
        window.close()
    assert types == (app.DROPPED, app.DROPPED), types  # repetida de la portada; fondo de título
    assert after == (app.CUT, app.IMG), after
    assert message == "Esta ilustración no irá en el EPUB", message
    with zipfile.ZipFile(out) as z:
        pictures = [n for n in z.namelist() if n.startswith("OEBPS/img/")]
    assert len(pictures) == 1, pictures  # entra el fondo recuperado, no la ilustración quitada


def test_window_style_reaches_preview_and_epub():
    import time

    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    default = window.style_var.get()
    window.style_var.set("Novela ligera")
    window.tree.selection_set(first_title(window))
    root.update()
    preview_css = epub_file(window.preview_path, "OEBPS/style.css")
    out = TMP / "estilo-desde-ventana.epub"
    originals = app.filedialog.asksaveasfilename, app.messagebox.showinfo
    app.filedialog.asksaveasfilename = lambda **kwargs: str(out)
    app.messagebox.showinfo = lambda *args: None
    try:
        window.generate()
        deadline = time.time() + 60
        while window.done and time.time() < deadline:
            root.update()
            time.sleep(0.05)
    finally:
        app.filedialog.asksaveasfilename, app.messagebox.showinfo = originals
        window.close()
    assert default == "Clásico", default
    assert "small-caps" in preview_css and "small-caps" in epub_file(out, "OEBPS/style.css")
    with zipfile.ZipFile(out) as z:
        assert "OEBPS/contents.xhtml" in z.namelist()  # el EPUB final lleva la página de índice


def test_window_preview_shows_the_section_not_the_contents_page():
    """La vista previa dibuja el capítulo seleccionado, no la página "Contenido"."""
    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    window.tree.selection_set(first_title(window))
    root.update()
    with zipfile.ZipFile(window.preview_path) as z:
        names = z.namelist()
    window.close()
    assert "OEBPS/contents.xhtml" not in names, names


def test_window_separator_reaches_preview_and_epub():
    import time

    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()  # su capítulo 1 tiene un separador "* * *"
    window.show_book(convert.analyze(window.pdf))
    default = window.separator_var.get()
    window.separator_var.set("✦")
    window.tree.selection_set(first_title(window))
    window.update_preview()  # como al elegirlo en la barra: el primer capítulo ya estaba elegido al abrir
    root.update()
    preview = epub_text(window.preview_path)
    out = TMP / "separador-desde-ventana.epub"
    originals = app.filedialog.asksaveasfilename, app.messagebox.showinfo
    app.filedialog.asksaveasfilename = lambda **kwargs: str(out)
    app.messagebox.showinfo = lambda *args: None
    try:
        window.generate()
        deadline = time.time() + 60
        while window.done and time.time() < deadline:
            root.update()
            time.sleep(0.05)
    finally:
        app.filedialog.asksaveasfilename, app.messagebox.showinfo = originals
        window.close()
    assert default == "Según el estilo", default
    assert '<p class="brk">✦</p>' in preview and '<p class="brk">✦</p>' in epub_text(out)


def test_window_illustrations_export_and_replace_with_comparison():
    """«Ilustraciones…»: exportar todas con nombres estables; «Reemplazar desde carpeta» empareja por nombre, se
    salta las que no cambiaron y pregunta con antes y después (aceptar una, saltar otra); cancelar no cambia nada;
    un Ctrl+Z lo deshace todo, y la revisión guarda una copia propia: borrar la carpeta no pierde el cambio."""
    from lnc.ventana import app
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QPushButton

    B = convert.Block
    pics = [jpeg(300, 400), jpeg(320, 440), jpeg(340, 480)]
    blocks = [B("heading", 1, "Capítulo 1"), B("image", 1, image=pics[0]), B("p", 1, "Texto."),
              B("heading", 2, "Capítulo 2"), B("image", 2, image=pics[1]), B("image", 3, image=pics[2])]
    folder = TMP / "ilustraciones-exportadas"
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", list(blocks), [0, 3]))
    saved = app.filedialog.askdirectory, app.filedialog.askopenfilename
    answers = ["replace", "skip"]
    asked = []
    try:
        app.filedialog.askdirectory = lambda **options: str(folder)
        window.images_dialog()
        root.update()
        dialog = root.dialogs()[-1]
        listed = dialog.parts["list"].count()
        dialog.parts["export_all"]()
        exported = sorted(f.name for f in folder.iterdir())
        new2, new3 = jpeg(640, 880), jpeg(680, 960)
        (folder / exported[1]).write_bytes(new2)
        (folder / exported[2]).write_bytes(new3)
        window.confirm_image = lambda k, data, batch=False, parent=None: asked.append((k, batch)) or answers.pop(0)
        dialog.parts["replace_folder"]()
        note = dialog.parts["note"].text()
        after = [b.image for b in window.book.blocks if b.kind == "image"]
        state = app.json.loads(app.json.dumps(window.review_state()))  # como se guarda: Ctrl+Z ya no la toca
        # Cancelar a mitad de un lote: nada cambia
        window.confirm_image = lambda k, data, batch=False, parent=None: None
        before_cancel = [b.image for b in window.book.blocks]
        cancelled = window.replace_from_folder(folder)
        unchanged = [b.image for b in window.book.blocks] == before_cancel
        window.undo()
        undone = [b.image for b in window.book.blocks if b.kind == "image"]
        # La comparación de verdad: Reemplazar responde "replace"
        del window.confirm_image
        QTimer.singleShot(300, lambda: next(b for b in window.image_compare.findChildren(QPushButton)
                                            if b.text() == "Reemplazar").click())
        real = window.confirm_image(1, new2)
        window.close()
    finally:
        app.filedialog.askdirectory, app.filedialog.askopenfilename = saved
    for f in folder.iterdir():  # la carpeta de exportación ya no está
        f.unlink()
    folder.rmdir()
    fresh = convert.Book("Libro", "", b"", list(blocks), [0, 3])
    app._replay(fresh, state)
    assert listed == 3, listed
    assert exported == ["ilustracion-01-pag-001.jpg", "ilustracion-02-pag-002.jpg", "ilustracion-03-pag-003.jpg"], \
        exported
    assert asked == [(4, True), (5, True)], asked
    assert after == [pics[0], new2, pics[2]], "la aceptada cambia; la saltada y la igual, no"
    assert note.startswith("1 ilustración reemplazada · 1 saltadas"), note
    assert cancelled is None and unchanged
    assert undone == pics, "un Ctrl+Z deshace el lote"
    assert real == "replace", real
    assert fresh.blocks[4].image == new2, "al reabrir, sin la carpeta de exportación, el cambio sigue"


def test_window_illustrations_list_rows_are_even():
    """Lista de «Ilustraciones…»: una apaisada (doble página) tiene la fila tan alta como una vertical, con la
    miniatura en el mismo marco, y un título de capítulo largo no abre barra horizontal (Kage 7: filas
    desiguales). El título entero, al pasar el ratón."""
    from PySide6.QtCore import Qt

    from lnc.ventana import app
    from lnc.ventana import illustrations

    B = convert.Block
    title = "Capítulo II: ¡Esta Vez Seguro Que No Descubren Nuestro Escondite En El Bosque Del Norte!"
    blocks = [B("heading", 1, title), B("image", 1, image=jpeg(300, 420)), B("image", 2, image=jpeg(900, 640)),
              B("image", 3, image=jpeg(1200, 300))]
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    window.images_dialog()
    root.update()
    listing = root.dialogs()[-1].parts["list"]
    rows = [listing.visualItemRect(listing.item(n)).height() for n in range(listing.count())]
    icons = [listing.item(n).icon().pixmap(app.QSize(*illustrations.THUMB_BOX)).size().toTuple() for n in range(listing.count())]
    scroll = listing.horizontalScrollBar().isVisible(), listing.horizontalScrollBarPolicy()
    tip = listing.item(0).toolTip()
    window.close()
    assert len(set(rows)) == 1 and rows[0] >= illustrations.THUMB_BOX[1], rows
    assert set(icons) == {illustrations.THUMB_BOX}, icons
    assert scroll == (False, Qt.ScrollBarPolicy.ScrollBarAlwaysOff), scroll
    assert title in tip, tip


def test_window_describe_image_reaches_the_epub():
    """«Describir…» en «Ilustraciones…» guarda la descripción por la imagen (no por la fila) en la revisión, la
    enseña bajo la vista previa, y el EPUB la lleva como texto alternativo."""
    from lnc.ventana import app

    pic = jpeg(300, 400)
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Texto."), B("image", 2, image=pic)]
    original, told = app.images._ask_line, []
    info = app.messagebox.showinfo
    labels = []
    app.images._ask_line = lambda parent, title, label, text: labels.append(label) or "Emilia en el mercado"
    app.messagebox.showinfo = lambda title, message, **_: told.append(message)
    try:
        root, window = visible_window()
        window.show_book(convert.Book("Libro", "", b"", blocks, [0]))  # sin portada: la parecida se descarta
        window.images_dialog()
        dialog = window.images_window
        before = dialog.parts["described"].text()
        dialog.parts["describe"]()
        shown = dialog.parts["described"].text()
        dialog.close()
        state = window.review_state()
        out = TMP / "descrita.epub"
        chapters, removed, breaks = app._plan(window.book, window.rows())
        convert.write_epub(window.book, chapters, out, removed=removed, **window.write_options(breaks))
        window.close()
    finally:
        app.images._ask_line, app.messagebox.showinfo = original, info
    assert before.startswith("Sin descripción") and shown == "Descripción: Emilia en el mercado", (before, shown)
    # lo que dirá de verdad, con el capítulo y comillas de segundo nivel (no «Ilustración de «capítulo»»)
    assert before.endswith("dirá «Ilustración de “Capítulo 1”»") and "Vacío: «Ilustración de “Capítulo 1”»" in labels[0], (
        before, labels)
    assert state["alts"] == {convert.image_key(pic): "Emilia en el mercado"}, state["alts"]
    with zipfile.ZipFile(out) as z:
        pages = {n: z.read(n).decode() for n in z.namelist() if n.endswith(".xhtml")}
    assert any('alt="Emilia en el mercado"' in p for p in pages.values()), {
        n: re.findall(r"<img[^>]*>", p) for n, p in pages.items()}


def wide_book():
    return convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Texto."),
                                           convert.Block("image", 1, image=two_color(400, 200)),
                                           convert.Block("image", 1, image=jpeg(200, 300))], [0])


def test_window_wide_illustration_types():
    from types import SimpleNamespace

    from lnc.ventana import app

    root, window = visible_window()
    book = wide_book()
    window.show_book(book)
    root.update()
    titles = [window.tree.set(i, "title") for i in ("2", "3")]

    def click(item):
        x, y, w, h = window.tree.bbox(item, "inc")
        window.on_click(SimpleNamespace(x=x + w // 2, y=y + h // 2))
        return window.tree.set(item, "inc")

    wide = [click("2") for _ in range(4)]
    narrow = [click("3") for _ in range(2)]
    click("2")  # Dividida
    window.tree.selection_set("2")
    root.update()
    with zipfile.ZipFile(window.preview_path) as z:
        preview = [n for n in z.namelist() if n.startswith("OEBPS/img/")]
    _, removed, _ = app._plan(book, window.rows())
    window.close()
    assert titles == ["Ilustración doble · página 1", "Ilustración · página 1"], titles
    assert wide == [app.SPLIT, app.ROTATED, app.CUT, app.IMG], wide
    assert narrow == [app.CUT, app.IMG], narrow
    assert len(preview) == 2, preview  # la vista previa ya muestra las dos mitades
    assert (book.blocks[2].layout, book.blocks[2].keep, removed) == ("split", True, []), book.blocks[2].layout


def test_window_epub_preview_continues_into_next_section():
    root, window = visible_window()
    book = long_book()
    book.candidates.append(len(book.blocks))
    book.blocks += [convert.Block("heading", 1, "Cap 2"), convert.Block("p", 1, "Fin.")]
    window.show_book(book)
    items = window.tree.get_children()
    window.tree.selection_set(items[0])
    root.update()
    pages = window.epub_pages
    for _ in range(pages - 1):
        window.epub_step(1)
    last = window.epub_page
    window.epub_step(1)  # pasa a la sección siguiente
    root.update()
    moved = (window.tree.selection()[0], window.epub_page)
    window.epub_step(-1)  # vuelve a la última página de la anterior
    root.update()
    back = (window.tree.selection()[0], window.epub_page, window.epub_pages)
    window.close()
    assert pages > 1 and last == pages - 1, (pages, last)
    assert moved == (items[1], 0), moved
    assert back == (items[0], pages - 1, pages), back


def test_window_add_page_change_image_and_reviewed():
    """«Añadir página» crea un capítulo antes del primero; «Cambiar ilustración» cambia la imagen de la fila;
    R marca revisado y salta al siguiente capítulo. Todo vuelve al reabrir el PDF."""
    from lnc.ventana import app

    pdf = TMP / "Pagina - Volumen 1.pdf"
    make_novel().replace(pdf)
    picture = TMP / "nueva.png"
    pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 30, 40), False).save(picture)
    root, window = visible_window()
    window.pdf = pdf
    book = convert.analyze(pdf)
    window.show_book(book)
    chapters = [i for i in window.tree.get_children() if window.tree.set(i, "inc") == app.ON]
    window.add_page()
    root.update()
    page = root.dialogs()[-1].parts
    page["title"].setText("Créditos del grupo")
    page["body"].setPlainText("Traducción: Grupo.\n\nGracias por leer.")
    page["save"]()
    root.update()
    first = chapters and int(chapters[0])
    added = (window.tree.set(str(first), "inc"), window.tree.set(str(first), "title"),
             [b.html for b in window.book.blocks[first:first + 3]])
    heads = [i for i in window.tree.get_children() if window.tree.set(i, "inc") == app.ON]
    window.tree.selection_set(heads[0])
    window.toggle_reviewed()
    jumped = window.tree.selection()
    header = window.tree.headerItem().text(window.tree.columns.index("ok"))
    # Una ilustración sintética al final para cambiarla
    original = app.filedialog.askopenfilename
    app.filedialog.askopenfilename = lambda **kwargs: str(picture)
    try:
        window.book.blocks.append(convert.Block("image", 1, image=JPEG))
        window.fill_tree(window.rows())
        image = str(len(window.book.blocks) - 1)
        window.tree.selection_set(image)
        window.confirm_image = lambda k, data, batch=False, parent=None: "replace"  # el antes y después: Reemplazar
        window.replace_image(int(window.tree.selection()[0]))  # «Cambiar…» de «Ilustraciones…»
    finally:
        app.filedialog.askopenfilename = original
    changed = pymupdf.Pixmap(window.book.blocks[int(image)].image).width
    window.book.blocks.pop()  # la ilustración no es del PDF: al reabrir no estaría
    window.edits.pop()
    window.words, window.ignored = ["golem"], [["number", "12"]]
    window.save_review()
    window.close()
    root, again = visible_window()
    again.pdf = pdf
    again.show_book(convert.analyze(pdf))
    reopened = (again.tree.set(str(first), "inc"), again.tree.set(str(first), "title"), again.tree.set(heads[0], "ok"),
                again.words, again.ignored)
    again.close()
    assert added == (app.ON, "Créditos del grupo", ["Créditos del grupo", "Traducción: Grupo.", "Gracias por leer."]), added
    assert jumped == (heads[1],) and header == f"✓ 1/{len(heads)}", (jumped, header)
    assert changed == 30, changed
    assert reopened == (app.ON, "Créditos del grupo", "✓", ["golem"], [["number", "12"]]), reopened


def test_window_change_double_image_for_single():
    """Una ilustración doble en «Dividida» cambiada por una imagen vertical vuelve a «Ilustración»: si no, el
    EPUB la partiría por la mitad."""
    from lnc.ventana import app

    wide = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 10), False).tobytes("jpg")
    picture = TMP / "vertical.png"
    pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 30, 40), False).save(picture)
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                                     convert.Block("image", 1, image=wide)], [0]))
    window.tree.selection_set("1")
    window.shortcut(app.SPLIT)
    split = window.tree.set("1", "inc")
    original = app.filedialog.askopenfilename
    app.filedialog.askopenfilename = lambda **kwargs: str(picture)
    window.confirm_image = lambda k, data, batch=False, parent=None: "replace"  # el antes y después: Reemplazar
    try:
        window.replace_image(int(window.tree.selection()[0]))  # «Cambiar…» de «Ilustraciones…»
    finally:
        app.filedialog.askopenfilename = original
    kind = window.tree.set("1", "inc")
    window.close()
    assert (split, kind) == (app.SPLIT, app.IMG), (split, kind)


def test_replay_image_and_page_at_start():
    """La revisión repite una ilustración cambiada (o deja la del PDF si el archivo ya no está) y una página
    añadida en el bloque 0."""
    from lnc.ventana import app

    picture = TMP / "repetida.png"
    pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 10), False).save(picture)
    blocks = [convert.Block("heading", 1, "Capítulo 1"), convert.Block("image", 1, image=JPEG),
              convert.Block("image", 2, image=JPEG)]
    book = convert.Book("Libro", "", b"", blocks, [0])
    stored = app._store_image(picture)  # la ventana guarda así cada ilustración cambiada
    state = {"edits": [["image", 1, stored], ["image", 2, str(TMP / "no-existe.png")], [0, 0, "# Créditos\n\nGracias."]]}
    done = app._replay(book, state)
    assert done == state["edits"], done
    assert [b.kind for b in book.blocks] == ["heading", "p", "heading", "image", "image"], book.blocks
    assert pymupdf.Pixmap(book.blocks[3].image).width == 20 and book.blocks[4].image == JPEG, book.blocks
    assert book.candidates == [2], book.candidates


def test_window_cover_from_illustration_quality_and_series_panel():
    root, window = visible_window()
    window.pdf = make_covers()
    window.show_book(convert.analyze(window.pdf))
    image = next(i for i in window.tree.get_children() if window.is_image(i))
    window.set_cover(("image", int(image)))
    label = window.cover_label.text()
    same = window.book.cover == window.book.blocks[int(image)].image
    window.choose_cover()
    window.quality()
    window.series_panel()
    root.update()
    panels = root.dialogs()
    table = window.series_window[1]
    states = [table.set(i, "state") for i in table.get_children()]
    window.close()
    assert label.startswith("Portada: ilustración de la página") and same, label
    assert len(panels) == 3, panels
    assert "Sin empezar" in states or "En curso, sin EPUB" in states, states


def test_window_does_not_decode_illustrations_again():
    """Las ilustraciones repetidas se buscan en el proceso de trabajo y la lista no vuelve a decodificar las
    imágenes en cada edición: en la ventana costaba 4,5 s al abrir Kage 5 y 2 s por edición."""
    from lnc.ventana import app

    root, window = visible_window()
    window.pdf = make_novel()
    book, twins, report, memos, shown = app._analyze(str(window.pdf))
    found = convert.duplicate_images
    original = convert.pymupdf.Pixmap
    decoded = []
    convert.duplicate_images = lambda b: 1 / 0  # ya viene del proceso de trabajo
    try:
        window.show_book(book, twins, report, memos)
        convert.pymupdf.Pixmap = lambda *args: decoded.append(args) or original(*args)
        window.fill_tree(window.rows())
    finally:
        convert.duplicate_images, convert.pymupdf.Pixmap = found, original
    window.close()
    assert twins == found(book) and not decoded, (twins, len(decoded))


def test_window_profile_syncs_preview_device_on_reopen():
    """Al reabrir un libro cuya revisión guarda el perfil «Móvil», la vista previa pasa a «Móvil» (el aparato
    vive en los ajustes de la app, no en la revisión). «Personalizado» deja el aparato como estaba."""
    copy = TMP / "perfil-aparato.pdf"
    copy.write_bytes(make_novel().read_bytes())
    root, window = visible_window()
    window.pdf = copy
    window.show_book(convert.analyze(copy))
    window.profile_var.set("Móvil")
    window.save_review()
    window.profile_var.set("Kindle")
    window.device_var.set('E-reader 6"')
    window.show_book(convert.analyze(copy))
    reopened = (window.profile_var.get(), window.device_var.get())
    window.profile_var.set("Personalizado")
    window.save_review()
    window.device_var.set("Tablet")
    window.show_book(convert.analyze(copy))
    custom = (window.profile_var.get(), window.device_var.get())
    window.close()
    assert reopened == ("Móvil", "Móvil"), reopened
    assert custom == ("Personalizado", "Tablet"), custom


def test_window_strip_tooltips_explain_page_and_marks():
    """V5: cada miniatura de qtk.Strip lleva ayuda emergente con su número de página y explica el borde azul de inicio
    de capítulo y el naranja de la página visible ahora."""
    from lnc.ventana import app
    import pymupdf

    root, window = visible_window()
    try:
        window.pdf = make_novel()
        book = convert.analyze(window.pdf)
        window.show_book(book)
        # Carga directa de la primera tanda de miniaturas (ruta real de add_thumbs, sin esperar al temporizador)
        titles = {b.page for b in window.book.blocks if b.kind == "heading"}
        images = {b.page for b in window.book.blocks if b.kind == "image"}
        window.thumb_job += 1
        window.strip.clear()
        window.add_thumbs(window.thumb_job, 0, titles, images)
        ch_page = min(titles) - 1
        plain_page = next(n for n in window.strip.labels if n + 1 not in titles and n + 1 not in images)
        window.strip.mark(ch_page)
        tips_at_ch = {n: lbl.toolTip() for n, lbl in window.strip.labels.items()}
        window.strip.mark(plain_page)
        tips_at_plain = {n: lbl.toolTip() for n, lbl in window.strip.labels.items()}
        # Incluso añadiendo sin texto explícito, Strip pone el número de página
        raw_img = app.qtk.qimage(window.pdf_doc[0].get_pixmap(matrix=pymupdf.Matrix(0.1, 0.1)))
        window.strip.add(99, raw_img, "")
        default_tip = window.strip.labels[99].toolTip()
    finally:
        window.close()

    assert f"Página {ch_page + 1}" in tips_at_ch[ch_page] and "capítulo" in tips_at_ch[ch_page], tips_at_ch[ch_page]
    assert "Página que se ve ahora" in tips_at_ch[ch_page], tips_at_ch[ch_page]
    assert f"Página {plain_page + 1}" in tips_at_ch[plain_page] and "Página que se ve ahora" not in tips_at_ch[plain_page], tips_at_ch[plain_page]
    assert "Página que se ve ahora" not in tips_at_plain[ch_page] and "capítulo" in tips_at_plain[ch_page], tips_at_plain[ch_page]
    assert f"Página {plain_page + 1}" in tips_at_plain[plain_page] and "Página que se ve ahora" in tips_at_plain[plain_page], tips_at_plain[plain_page]
    assert "Página 100" in default_tip, default_tip


def test_window_images_dialog_groups_improve_in_bottom_menu():
    """Menor 3: en «Ilustraciones» las acciones de mejorar pasan a un botón de menú «Mejorar» en la fila inferior,
    junto a Exportar, Cambiar y Describir; la línea de descripción sigue bajo la imagen."""
    from PySide6.QtWidgets import QPushButton, QToolButton

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("image", 2, image=jpeg(300, 400)), B("p", 2, "Texto.")]
    root, window = visible_window()
    try:
        window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
        window.images_dialog()
        root.update()
        win = window.images_window
        push_texts = [b.text() for b in win.findChildren(QPushButton)]
        tool_btns = {b.text(): b for b in win.findChildren(QToolButton)}
        improve_btn = tool_btns.get("Mejorar")
        improve_actions = [a.text() for a in improve_btn.menu().actions()] if improve_btn and improve_btn.menu() else []
        described_text = win.parts["described"].text()
        same_row = (improve_btn is not None and "Exportar" in tool_btns
                    and abs(improve_btn.mapTo(win, improve_btn.rect().center()).y()
                            - tool_btns["Exportar"].mapTo(win, tool_btns["Exportar"].rect().center()).y()) <= 4)
        described_above = (improve_btn is not None
                           and win.parts["described"].mapTo(win, win.parts["described"].rect().bottomLeft()).y()
                           < improve_btn.mapTo(win, improve_btn.rect().topLeft()).y())
        win.close()
    finally:
        window.close()
    assert "Mejorar esta" not in push_texts and "Mejorar las pequeñas…" not in push_texts, push_texts
    assert improve_actions == ["Esta ilustración", "Las pequeñas…"], improve_actions
    assert same_row and described_above and described_text.startswith("Sin descripción:"), (
        same_row, described_above, described_text)
