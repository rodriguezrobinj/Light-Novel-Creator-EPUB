import html
import os
import sys
from pathlib import Path
import pymupdf
from lnc.motor import convert

from tests.helpers import jpeg, make_novel, time_ns, versioned_window, visible_window

TMP = None


def test_write_pdf_bookmarks_numbers_and_metadata():
    """PDF maquetado desde el libro: tamaño elegido, índice como marcadores, título y autor en las propiedades,
    número de página al pie salvo en la portada y en las ilustraciones a página completa; sin restos .tmp."""
    B = convert.Block
    text = "Ella abrió la puerta y miró el pasillo vacío antes de seguir. " * 12
    blocks = ([B("heading", 1, "Capítulo 1: Inicio")] + [B("p", 1, text) for _ in range(10)]
              + [B("image", 2, image=jpeg(600, 900))]
              + [B("heading", 3, "Capítulo 2: Final")] + [B("p", 3, text) for _ in range(4)])
    book = convert.Book("Mi novela", "Autora X", jpeg(400, 600), blocks, [0, 12])
    out = TMP / "libro.pdf"
    convert.write_pdf(book, [(0, "Capítulo 1: Inicio"), (12, "Capítulo 2: Final")], out, size="A5",
                      typography=True)
    pdf = pymupdf.open(out)
    width, height = pdf[-1].rect.width, pdf[-1].rect.height  # una de texto: la portada mide lo que su imagen
    widths = {round(page.rect.width) for page in pdf}
    toc = [title for _, title, _ in pdf.get_toc()]
    meta = pdf.metadata["title"], pdf.metadata["author"]
    foot = lambda page: page.get_text(clip=pymupdf.Rect(0, height - 30, width, height)).strip()
    feet = [foot(page) for page in pdf]
    image_pages = [n for n, page in enumerate(pdf) if not page.get_text(clip=pymupdf.Rect(0, 0, width, height - 30)).strip()
                   and page.get_images()]
    pages = len(pdf)
    pdf.close()
    assert (round(width), round(height)) == (420, 595) and widths == {420}, (width, height, widths)
    assert "Capítulo 1: Inicio" in toc and "Capítulo 2: Final" in toc, toc
    assert meta == ("Mi novela", "Autora X"), meta
    assert feet[0] == "" and all(feet[n] == "" for n in image_pages) and image_pages, (feet, image_pages)
    numbered = [n for n in range(1, pages) if n not in image_pages and feet[n]]
    assert numbered and all(feet[n] == str(n + 1) for n in numbered), feet
    assert not list(TMP.glob("libro.pdf.tmp")), "queda el .tmp"


def test_write_pdf_contents_page_numbers_links_and_body_font():
    """Mitsuha 1 en A5: la página «Contenido» era una lista de títulos sin número de página ni enlace (en papel o en
    una tableta no servía) y el número del pie salía en Times, no en la letra del libro (Charis SIL de MuPDF)."""
    B = convert.Block
    text = "Ella abrió la puerta y miró el pasillo vacío antes de seguir. " * 12
    long = "Capítulo 2: Un título que significa mucho y no cabe en una sola línea de la página del índice"
    blocks = ([B("heading", 1, "Capítulo 1: Inicio")] + [B("p", 1, text) for _ in range(10)]
              + [B("heading", 2, "El lado de la bruja")] + [B("p", 2, text) for _ in range(4)]
              + [B("heading", 3, long)] + [B("p", 3, text) for _ in range(4)])
    book = convert.Book("Mi novela", "Autora X", jpeg(400, 600), blocks, [0, 16])
    out = TMP / "indice.pdf"
    convert.write_pdf(book, [(0, "Capítulo 1: Inicio"), (16, long)], out, size="A5", typography=True)
    with pymupdf.open(out) as pdf:
        toc = {title: page for _, title, page in pdf.get_toc()}
        index = next(page for page in pdf if "Contenido" in page.get_text())
        words = index.get_text("words")
        links = {link["page"] + 1 for link in index.get_links() if link["kind"] == pymupdf.LINK_GOTO}
        right = max(w[2] for w in words)
        numbers = [w for w in words if w[4].isdigit() and w[2] > right - 1]
        fonts = {f[3] for page in pdf for f in page.get_fonts()}
    assert len(toc) == 3 and [w[4] for w in numbers] == [str(p) for p in toc.values()], (toc, numbers)
    assert links == set(toc.values()), (links, toc)
    assert not any("Times" in f or "Tiro" in f for f in fonts), fonts
    # Con el título lejos de su número, la vista se perdía: puntos guía de uno a otro, alineados entre líneas
    for number in numbers:
        same = sorted((w for w in words if abs(w[3] - number[3]) < 2 and w[0] < number[0]), key=lambda w: w[0])
        dots = "".join(w[4] for w in same[-5:])
        assert set(dots) == {"."}, (number[4], [w[4] for w in same])
        assert number[0] - same[-1][2] < 12, (number, same[-1])
    ends = {round(max(w[2] for w in words if abs(w[3] - n[3]) < 2 and set(w[4]) == {"."}), 1) for n in numbers}
    assert max(ends) - min(ends) < 0.6, ends


def test_write_pdf_small_caps_keep_their_letters():
    """Making Magic: en el PDF del estilo «Novela ligera», sin tipografía elegida, «Chapter 3» (versalitas) se
    leía «CƒĵǙǵŧǡ 3»: las versalitas de la letra por defecto de MuPDF no guardan sus letras. Al reabrir el PDF
    no había etiqueta y el capítulo perdía su número; copiar o buscar en el PDF tampoco iba. Se leen las letras, y
    el PDF reabierto da «Chapter 3: Nombre»."""
    B = convert.Block
    text = "Ella abrió la puerta y miró el pasillo vacío antes de seguir. " * 12
    blocks = ([B("heading", 1, "Chapter 3: Becoming a Witch")]
              + [B("p", 1, 'Dijo <small class="sc">versalitas</small> en voz baja. ' + text) for _ in range(6)])
    book = convert.Book("Mi novela", "Autora X", jpeg(400, 600), blocks, [0])
    out = TMP / "versalitas.pdf"
    convert.write_pdf(book, [(0, "Chapter 3: Becoming a Witch")], out, size="A5", style="Novela ligera")
    with pymupdf.open(out) as pdf:
        text = " ".join(page.get_text() for page in pdf)
    again = convert.analyze(out)
    titles = [html.unescape(again.blocks[k].html) for k in again.candidates]
    assert "CHAPTER 3" in text.upper() and "VERSALITAS" in text.upper(), text[:300]
    assert titles == ["Chapter 3: Becoming a Witch"], titles


def test_write_pdf_moves_subtitle_left_at_page_foot():
    """Maryoku 1, pág. 74: «Lado del trío de aventureros» al pie de la página con una línea debajo. Un subtítulo
    con menos de 3 líneas debajo pasa arriba de la página siguiente; uno con sitio se queda donde está."""
    B = convert.Block

    def place(words):
        blocks = [B("heading", 1, "Capítulo 1: Uno"), B("p", 1, "Texto " * words), B("heading", 1, "Lado de la bruja"),
                  B("p", 1, "Más palabras " * 300)]
        out = TMP / f"subtitulo-pie-{words}.pdf"
        convert.write_pdf(convert.Book("Libro", "", b"", blocks, [0]), [(0, "Capítulo 1: Uno")], out, "A5",
                          contents=False)
        with pymupdf.open(out) as pdf:
            for n, page in enumerate(pdf):
                hit = page.search_for("Lado de la bruja")
                if hit:
                    lines = [l["bbox"] for b in page.get_text("dict")["blocks"] for l in b.get("lines", [])]
                    return n, round(hit[0].y0), sum(1 for box in lines if box[1] >= hit[0].y1 - 1)

    stranded, roomy = place(692), place(560)  # sin arreglo: 1 línea debajo (el número de página); 12 líneas
    assert stranded[1] < 60 and stranded[2] > 3, stranded
    assert roomy[1] > 300 and roomy[2] > 3, roomy


def test_write_pdf_frame_split_across_pages_stays_in_text_area():
    """Witch 1 (e-reader 6″, págs. 45-46): un recuadro de estado que no cabe en la página seguía por el pie (pasaba
    por el número de página) y empezaba en el borde de arriba de la siguiente. Se corta al final del texto, con su
    borde cerrado, y sigue abajo del margen de la siguiente, también cerrado."""
    B = convert.Block
    blocks = ([B("heading", 1, "Capítulo 1: Uno"), B("p", 1, "Texto " * 300)]
              + [B("p", 1, f"Dato {n}: {n * 7}", align="frame") for n in range(40)] + [B("p", 1, "Fin del capítulo.")])
    out = TMP / "recuadro-partido.pdf"
    convert.write_pdf(convert.Book("Libro", "", b"", blocks, [0]), [(0, "Capítulo 1: Uno")], out, "e-reader 6″",
                      contents=False)
    found = []
    with pymupdf.open(out) as pdf:
        for page in pdf:
            boxes = [d["rect"] for d in page.get_drawings() if d.get("fill") and d["rect"].width < 3
                     and d["rect"].height > 10]  # los lados del recuadro
            if not boxes:
                continue
            text = [b for b in page.get_text("blocks") if b[4].strip() and not b[4].strip().isdigit()]
            number = [b[1] for b in page.get_text("blocks") if b[4].strip().isdigit()]
            pix = page.get_pixmap(dpi=72)
            side = round(min(box.x0 for box in boxes)) + 1
            lines = [d["rect"].y1 for d in page.get_drawings() if d.get("fill") and d["rect"].height < 3
                     and 0 < d["rect"].y1 < page.rect.height]  # las líneas de arriba y abajo del recuadro
            found.append((page.number, pix.pixel(side, 3), pix.pixel(side, round(page.rect.height) - 3),
                          max(lines) if lines else 0, min(number) if number else page.rect.height))
    assert len(found) >= 2, found  # partido entre páginas
    for number, top, bottom, closing, foot in found:
        assert top[:3] == (255, 255, 255) and bottom[:3] == (255, 255, 255), (number, top, bottom)  # márgenes limpios
        assert foot - closing >= 8, (number, closing, foot)  # el borde de abajo, lejos del número (pág. 79)


def test_write_pdf_whole_words_never_splits_a_word():
    """PDF maquetado: el CSS pide hyphens: auto y MuPDF parte «mu-jer», «cue-ro» al final de línea. Con
    whole_words la palabra que no cabe pasa entera a la línea siguiente; sin la opción se sigue partiendo.
    Marcada en Opciones → PDF, la opción llega a write_pdf."""
    B = convert.Block
    text = ("Los que aparecieron ante nosotros eran humanos: un hombre y una mujer cargando a un hombre herido "
            "sobre sus hombros. Su armadura de cuero estaba manchada de sangre y cubierta de suciedad. ") * 4
    book = convert.Book("Mi novela", "Autora X", jpeg(400, 600), [B("heading", 1, "Capítulo 1: Inicio")]
                        + [B("p", 1, text) for _ in range(4)], [0])
    split = {}
    for whole in (False, True):
        out = TMP / f"palabras-{whole}.pdf"
        convert.write_pdf(book, [(0, "Capítulo 1: Inicio")], out, size="A5", hyphenate=True, whole_words=whole)
        with pymupdf.open(out) as pdf:
            split[whole] = sum(line.rstrip().endswith(("-", "­")) for page in pdf
                               for line in page.get_text().splitlines())
    assert split[False] > 0 and split[True] == 0, split
    from lnc.ventana import app
    root, window = visible_window()
    window.show_book(book)
    window.pdf = TMP / "original.pdf"
    if not window.pdf.exists():  # al cerrar se guarda la revisión, con la huella del PDF: sin él avisaba
        with pymupdf.open() as doc:
            doc.new_page()
            doc.save(window.pdf)
    dialog = window.open_options("PDF", "book")  # la casilla vive en Opciones → PDF
    dialog.parts["widgets"]["whole_words"].setChecked(True)
    dialog.parts["accept"]()
    sent = []
    originals = app.filedialog.asksaveasfilename, window.run
    app.filedialog.asksaveasfilename = lambda **kwargs: str(TMP / "menu.pdf")
    window.run = lambda fn, args, *rest, **kwargs: sent.append(args[4]) or True
    try:
        window.generate_pdf("A5")
    finally:
        app.filedialog.asksaveasfilename, window.run = originals
    checked = window.whole_words_var.get()
    window.close()
    assert checked and sent and sent[0]["whole_words"] is True, (checked, sent)


def test_write_epub_and_pdf_report_progress():
    """Generar EPUB o PDF avanza la barra de abajo con su porcentaje, como al abrir: el progreso sube sin
    retroceder y acaba lleno."""
    B = convert.Block
    blocks = ([B("heading", 1, "Capítulo 1: Inicio"), B("p", 1, "Texto.")] + [B("image", 2, image=jpeg(600, 900))]
              + [B("heading", 3, "Capítulo 2: Final"), B("p", 3, "Más texto.")])
    book = convert.Book("Mi novela", "Autora X", jpeg(400, 600), blocks, [0, 3])
    chapters = [(0, "Capítulo 1: Inicio"), (3, "Capítulo 2: Final")]
    for write, out in ((convert.write_epub, TMP / "progreso.epub"), (convert.write_pdf, TMP / "progreso.pdf")):
        seen = []
        write(book, chapters, out, progress=lambda done, total: seen.append((done, total)))
        values = [done / total for done, total in seen]
        assert len(seen) > 2 and values == sorted(values) and seen[-1][0] == seen[-1][1], (write.__name__, seen)


def test_pdf_illustrations_fill_their_own_page():
    """En el PDF cada ilustración ocupa una página entera: la que estaba sola con márgenes se amplía, la que
    compartía página con unas líneas de texto (Re Zero 1, págs. 108, 140, 256) sale a su propia página tras el
    texto, que se queda; un adorno de separador pequeño no se toca."""
    pic, small = jpeg(600, 860), jpeg(60, 20)
    pdf = pymupdf.open()
    alone = pdf.new_page(width=420, height=595)
    alone.insert_image(pymupdf.Rect(60, 80, 360, 510), stream=pic)
    shared = pdf.new_page(width=420, height=595)
    shared.insert_text((40, 60), "Rom le hizo un guiño a Subaru.", fontsize=11)
    shared.insert_image(pymupdf.Rect(40, 100, 380, 560), stream=pic)
    ornament = pdf.new_page(width=420, height=595)
    ornament.insert_text((40, 60), "Fin de la escena.", fontsize=11)
    ornament.insert_image(pymupdf.Rect(180, 80, 240, 100), stream=small)
    moved = convert._full_page_images(pdf)  # en su sitio
    out = pdf
    pages = []
    for page in out:
        boxes = [page.get_image_bbox(i) for i in page.get_images(full=True)]
        big = [b for b in boxes if b.width * b.height > 0.25 * 420 * 595]
        pages.append((page.get_text().strip(), [(round(b.width), round(b.height)) for b in big], len(boxes)))
    assert moved == [0, 1, 3], moved
    assert [p[0] for p in pages] == ["", "Rom le hizo un guiño a Subaru.", "", "Fin de la escena."], pages
    full = [p[1][0] for p in pages if p[1]]
    assert len(full) == 2 and all(w >= 410 or h >= 585 for w, h in full), full  # a toda la página, sin recortar
    assert not pages[1][1] and pages[3][2] == 1, pages  # el texto sin la imagen; el adorno sigue


def test_pdf_illustration_page_height_follows_the_image():
    """Una ilustración doble (Witch 1, págs. 2-3) llena su página: mismo ancho que el libro y el alto de la
    imagen, sin márgenes blancos; una vertical más larga que la hoja alarga su página, no se encoge."""
    pdf = pymupdf.open()
    for size in ((1200, 860), (600, 1200)):
        page = pdf.new_page(width=420, height=595)
        page.insert_image(pymupdf.Rect(20, 20, 400, 580), stream=jpeg(*size))
    convert._full_page_images(pdf)
    sizes = [(round(page.rect.width), round(page.rect.height)) for page in pdf]
    fills = [page.get_image_bbox(page.get_images(full=True)[0]) == page.rect for page in pdf]
    assert sizes == [(420, 301), (420, 840)] and all(fills), (sizes, fills)


def test_pdf_fixed_layout_cover_takes_the_book_width():
    """即死チート 1 (EPUB japonés): la portada es de maquetación fija y MuPDF la maqueta a su tamaño (1125×1600);
    en el PDF de 6″ salía casi cuatro veces más ancha que las demás páginas. Ahora tiene el ancho del libro."""
    pdf = pymupdf.open()
    cover = pdf.new_page(width=1125, height=1600)
    cover.insert_image(cover.rect, stream=jpeg(1125, 1456))
    for _ in range(2):
        pdf.new_page(width=300, height=400).insert_text((40, 60), "Texto del capítulo.")
    convert._full_page_images(pdf)
    sizes = [(round(page.rect.width), round(page.rect.height)) for page in pdf]
    assert sizes == [(300, 388), (300, 400), (300, 400)], sizes


def test_serve_gives_the_epub_over_http():
    """El servidor de «Enviar al móvil» da el EPUB solo en su ruta con clave al azar (otra da 404 y no cuenta como
    enviado), deja de hacerlo al cerrar la ventana y la ventana se cierra sola a los SEND_MINUTES."""
    import urllib.error
    import urllib.request

    from lnc.ventana import app
    from PySide6.QtWidgets import QLabel

    epub = TMP / "Mi novela.epub"
    epub.write_bytes(b"PK" + os.urandom(5000))
    server = app._serve(epub, "127.0.0.1")
    other = app._serve(epub, "127.0.0.1")
    port = server.server_port
    missing = []
    for path in ("/x", "/Mi%20novela.epub", other.path):  # sin la clave de este servidor, nada
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}{path}", timeout=5)
            missing.append(200)
        except urllib.error.HTTPError as e:
            missing.append(e.code)
    guessed = server.downloaded
    with urllib.request.urlopen(f"http://127.0.0.1:{port}{server.path}", timeout=5) as r:
        got = (r.read() == epub.read_bytes(), r.headers["Content-Type"], r.headers["Content-Disposition"])
    for s in (server, other):
        s.shutdown()
        s.server_close()
    assert missing == [404] * 3 and not guessed, (missing, guessed)
    assert got == (True, "application/epub+zip", "attachment; filename*=UTF-8''Mi%20novela.epub"), got
    assert server.path.endswith("/Mi%20novela.epub") and len(server.path) > 20 and server.downloaded, server.path
    root, window = visible_window()
    shown = []
    original, lan = app.messagebox.showerror, app.delivery._lan_ip
    try:
        app.messagebox.showerror = lambda title, message: shown.append(message)
        app.delivery._lan_ip = lambda: "127.0.0.1"
        window.send_to_phone(epub)  # sin red local
        window.send_to_phone(epub, ip="127.0.0.1")
    finally:
        app.messagebox.showerror, app.delivery._lan_ip = original, lan
    win, server = window.phone_window
    qr = [label for label in win.findChildren(QLabel) if label.pixmap() and not label.pixmap().isNull()]
    texts = " ".join(label.text() for label in win.findChildren(QLabel))
    with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}{server.path}", timeout=5) as r:
        served = r.read() == epub.read_bytes()
    win.close()
    root.update()
    try:
        urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/", timeout=0.5)  # cerrado: no contesta
        stopped = False
    except (urllib.error.URLError, OSError):
        stopped = True
    sent = app._sent_text(epub)  # el móvil lo descargó: el panel de serie lo cuenta como enviado
    send_minutes, app.delivery.SEND_MINUTES = app.delivery.SEND_MINUTES, 0  # a los SEND_MINUTES la ventana se cierra sola
    try:
        window.send_to_phone(epub, ip="127.0.0.1")
        expiring = window.phone_window[0]
        for _ in range(20):
            root.update()
        expired = not app.shiboken6.isValid(expiring) or not expiring.isVisible()  # cerrada, o ya borrada
    finally:
        app.delivery.SEND_MINUTES = send_minutes
    window.close()
    assert expired, "la ventana de «Enviar al móvil» no se cerró sola"
    assert sent.startswith("Wi-Fi · "), sent
    assert shown == ["No hay red local: conecta el equipo a la Wi-Fi."], shown
    assert len(qr) == 1 and served and stopped, (len(qr), served, stopped)
    assert f"http://127.0.0.1:{server.server_port}{server.path}" in texts and "Firewall" in texts, texts


def test_portable_exe_keeps_data_next_to_it():
    """El zip portable trae «datos» junto al .exe: las preferencias van ahí y no a %APPDATA%. Sin esa
    carpeta, o desde Python, siguen en %APPDATA%."""
    from lnc.util import sidefiles

    folder = TMP / "portable"
    exe = folder / "LightScriptor.exe"
    folder.mkdir()
    saved = sys.executable, getattr(sys, "frozen", None)
    try:
        sys.executable = str(exe)
        assert "datos" not in sidefiles.data_dir().parts, sidefiles.data_dir()  # desde Python no es portable
        sys.frozen = True
        assert sidefiles.data_dir().name == "LightScriptor", sidefiles.data_dir()  # .exe sin «datos»: %APPDATA%
        (folder / "datos").mkdir()
        assert sidefiles.data_dir() == folder / "datos", sidefiles.data_dir()
    finally:
        sys.executable = saved[0]
        if saved[1] is None:
            del sys.frozen
        else:
            sys.frozen = saved[1]


def test_legacy_appdata_migrates_to_lightscriptor():
    """Al actualizar desde «PDF a EPUB», la carpeta de preferencias en %APPDATA% se migra a «LightScriptor»
    conservando los archivos, sin sobrescribir una carpeta nueva ni fallar si el renombrado no es posible."""
    from lnc.util import sidefiles

    base = TMP / "migra-appdata"
    old_dir = base / "PDF a EPUB"
    old_dir.mkdir(parents=True)
    (old_dir / "ajustes.json").write_text('{"tema": "oscuro"}', encoding="utf-8")

    # Migra si solo existe la carpeta heredada
    got = sidefiles._migrate_legacy_data_dir(base)
    assert got == base / "LightScriptor" and not old_dir.exists()
    assert (got / "ajustes.json").read_text(encoding="utf-8") == '{"tema": "oscuro"}'

    # Si existen las dos, no pisa la nueva
    old_dir.mkdir()
    (old_dir / "ajustes.json").write_text('{"tema": "viejo"}', encoding="utf-8")
    got2 = sidefiles._migrate_legacy_data_dir(base)
    assert got2 == base / "LightScriptor"
    assert (got2 / "ajustes.json").read_text(encoding="utf-8") == '{"tema": "oscuro"}'

    # Si no se puede renombrar (p. ej. archivo bloqueado), sigue usando la anterior sin perder datos
    locked_base = TMP / "migra-bloqueada"
    locked_old = locked_base / "PDF a EPUB"
    locked_old.mkdir(parents=True)
    orig_rename = Path.rename

    def fail_rename(self, target):
        if self == locked_old:
            raise PermissionError("bloqueada")
        return orig_rename(self, target)

    Path.rename = fail_rename
    try:
        assert sidefiles._migrate_legacy_data_dir(locked_base) == locked_old
    finally:
        Path.rename = orig_rename


def test_review_field_lists_agree():
    """Las listas de campos de la revisión van a mano: un campo que falta en una se pierde sin aviso (no se
    hereda, no sale al comparar versiones, la opción no llega a la ventana o al libro)."""
    import dataclasses
    import types

    from lnc.ventana import app
    from lnc.ventana import options
    from lnc.ventana import versions

    class Window:  # sin ventana: cada atributo es un Var que devuelve su propio nombre
        fields = app.App.fields
        text_editor = None  # sin editor abierto, como la ventana recién creada

        def __getattr__(self, name):
            return types.SimpleNamespace(get=lambda: name)

        def rows(self):
            return {}

    fields = Window().fields()
    state = set(app.App.review_state(Window()))
    assert all(var.get() == f"{key}_var" for key, var in fields.items())  # BOOK_FIELDS se leen como <campo>_var
    assert set(options.BOOK_KEYS) <= set(fields), set(options.BOOK_KEYS) - set(fields)
    assert set(app.BOOK_FIELDS) - {"description"} <= set(fields) and "description" in state
    assert set(app.BOOK_FIELDS) <= {f.name for f in dataclasses.fields(convert.Book)}
    assert set(app.INHERITED) <= state, set(app.INHERITED) - state
    assert set(app.SERIES_VOCAB) <= set(app.INHERITED)
    shown_apart = {"blocks", "edits", "rows"}  # análisis, ediciones y filas: no son datos ni opciones del libro
    unlabeled = state - shown_apart - set(versions.NOISE) - set(versions.FIELD_LABELS)
    assert not unlabeled, unlabeled


def test_window_asks_before_overwriting_the_final_name():
    """El diálogo de guardar solo pregunta por el nombre elegido: «Libro.epub» con el formato Kobo se escribe como
    «Libro.kepub.epub», y «Libro» sin extensión como «Libro.pdf»; si ese archivo ya existe, se pregunta antes de
    pisarlo, y con «No» no se genera nada."""
    from lnc.ventana import app

    root, window = versioned_window()
    for name in ("Pisar.kepub.epub", "Pisar.pdf"):
        (TMP / name).write_bytes(b"de antes")
    asked, ran, answers = [], [], [False, True, False]
    saved = app.filedialog.asksaveasfilename, app.messagebox.askyesno, window.run
    app.messagebox.askyesno = lambda title, message, **_: asked.append(message) or answers.pop(0)
    window.run = lambda work, args, done, **_: ran.append(args[2]) or True
    try:
        window.kepub_var.set(True)
        app.filedialog.asksaveasfilename = lambda **_: str(TMP / "Pisar.epub")
        window.generate()  # «No»: nada
        window.generate()  # «Sí»: el .kepub.epub
        app.filedialog.asksaveasfilename = lambda **_: str(TMP / "Pisar")
        window.generate_pdf("A5")  # «No»
        app.filedialog.asksaveasfilename = lambda **_: str(TMP / "Nuevo")
        window.generate_pdf("A5")  # no existe: sin preguntar
    finally:
        app.filedialog.asksaveasfilename, app.messagebox.askyesno, window.run = saved
    window.close()
    assert len(asked) == 3 and "Pisar.kepub.epub" in asked[0] and "Pisar.pdf" in asked[2], asked
    assert ran == [str(TMP / "Pisar.kepub.epub"), str(TMP / "Nuevo.pdf")], ran


def test_batch_with_kobo_writes_kepub():
    from lnc.ventana import app

    pdf = TMP / "lote-kobo" / "Mi Novela - Volumen 1.pdf"
    pdf.parent.mkdir(exist_ok=True)
    make_novel().replace(pdf)
    results = app._batch([str(pdf)], {"kepub": True})
    assert results[0][1] == "", results
    assert pdf.with_name("Mi Novela - Volumen 1.kepub.epub").is_file(), list(pdf.parent.iterdir())


def test_reader_kind_and_size_text():
    from lnc.ventana import app

    kindle, kobo, usb = (TMP / f"unidad-{name}" for name in ("kindle", "kobo", "usb"))
    for folder in (kindle / "documents", kindle / "system", kobo / ".kobo", usb):
        folder.mkdir(parents=True, exist_ok=True)
    assert [app._reader_kind(r) for r in (kindle, kobo, usb)] == ["kindle", "kobo", "usb"]
    assert app._size_text(18_400_000) == "18,4 MB" and app._size_text(51_000_000) == "51,0 MB"
    assert app.KINDLE_MAIL == 50_000_000
    assert all(len(root) == 3 and root.endswith(":\\") for root, _ in app._drives())


def test_window_generates_pdf_from_menu():
    """«PDF ▾» → «Generar PDF (A5…)»: el PDF sale en el proceso de trabajo, abre «PDF listo» con «Abrir PDF» y sin
    EPUBCheck, y no deja pisar el PDF original."""
    import time

    from lnc.ventana import app
    from lnc.editor import texteditor
    from PySide6.QtWidgets import QPushButton

    root, window = visible_window()
    window.pdf = make_novel()
    window.show_book(convert.analyze(window.pdf))
    out = TMP / "desde-menu.pdf"
    saved, errors = app.filedialog.asksaveasfilename, []
    showerror = app.messagebox.showerror
    app.messagebox.showerror = lambda title, message, **_: errors.append(message)
    try:
        app.filedialog.asksaveasfilename = lambda **options: str(window.pdf)  # el original: no
        window.generate_pdf("A5")
        app.filedialog.asksaveasfilename = lambda **options: str(out)
        [action] = [a for a in window.pdf_btn.menu().actions() if a.text().startswith("Generar PDF (A5")]
        action.trigger()
        deadline = time.time() + 60
        while window.done and time.time() < deadline:
            root.update()
            time.sleep(0.05)
        root.update()
        dialog = root.dialogs()[-1]
        title = dialog.windowTitle()
        buttons = [b.text() for b in dialog.findChildren(QPushButton)]
        more_actions = [a.text() for b in dialog.findChildren(texteditor.QToolButton) if b.menu() for a in b.menu().actions()]
        pages = len(pymupdf.open(out))
        window.close()
    finally:
        app.filedialog.asksaveasfilename, app.messagebox.showerror = saved, showerror
    assert errors == ["Ese es el PDF original: elige otro nombre."], errors
    assert title == "PDF listo" and "Abrir PDF" in buttons and "Validar con EPUBCheck" not in buttons + more_actions, (
        title, buttons, more_actions)
    assert pages > 1, pages


def test_window_result_dialog_phone_and_calibre():
    """«Enviar al móvil» siempre; «Añadir a Calibre» solo si Calibre está instalado, y lo abre con el EPUB."""
    from lnc.ventana import app
    from PySide6.QtWidgets import QPushButton, QToolButton

    out = TMP / "calibre.epub"
    out.write_bytes(b"x")
    root, window = visible_window()
    calibre, popen = app.delivery._calibre, app.subprocess.Popen
    launched, seen = [], []
    try:
        app.subprocess.Popen = lambda args, **kw: launched.append(args)
        for found in (None, "C:/Calibre2/calibre.exe"):
            app.delivery._calibre = lambda: found
            window.result_dialog(str(out))
            buttons = {b.text(): b for b in window.result_window.findChildren(QPushButton)}
            more = next(b for b in window.result_window.findChildren(QToolButton) if b.text() == "Más")
            actions = {a.text(): a for a in more.menu().actions()}
            seen.append(("Enviar al móvil…" in buttons, "Añadir a Calibre" in actions))
            if "Añadir a Calibre" in actions:
                actions["Añadir a Calibre"].trigger()
            window.result_window.close()
    finally:
        app.delivery._calibre, app.subprocess.Popen = calibre, popen
    sent = app._sent_text(out)
    window.close()
    assert seen == [(True, False), (True, True)], seen
    assert launched == [["C:/Calibre2/calibre.exe", str(out)]], launched
    assert sent.startswith("Calibre · "), sent


def test_window_result_dialog_mentions_quality():
    """«Revisado: sin problemas» se leía como «el libro está bien» con 12 avisos de calidad: el encabezado dice solo
    que el EPUB es válido, y bajo él van los avisos del informe (el texto de la barra) y «Ver informe»."""
    from lnc.ventana import app
    from PySide6.QtWidgets import QLabel, QPushButton

    B = convert.Block
    out = TMP / "calidad.epub"
    out.write_bytes(b"x" * 1000)
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Texto de prueba. " * 250)]  # un párrafo muy largo: aviso
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    bar = window.quality_btn.text()
    window.result_dialog(str(out))
    dialog = window.result_window
    labels = [w.text() for w in dialog.findChildren(QLabel)]
    buttons = {b.text(): b for b in dialog.findChildren(QPushButton)}
    shown = "Ver informe" in buttons
    buttons["Ver informe"].click()
    root.update()
    opened = window.quality_window.isVisible()
    window.quality_window.close()
    dialog.close()
    window.quality_report = lambda: []  # sin avisos de calidad: ni la línea ni el botón
    window.result_dialog(str(out))
    clean_labels = [w.text() for w in window.result_window.findChildren(QLabel)]
    clean_buttons = [b.text() for b in window.result_window.findChildren(QPushButton)]
    window.result_window.close()
    window.result_dialog(str(out), ["sec1.xhtml: algo raro"])  # con avisos de check_epub, sin cambios
    warned = [w.text() for w in window.result_window.findChildren(QLabel)]
    window.close()
    line = next((t for t in labels if t.startswith("Informe de calidad: ")), "")
    assert "EPUB válido: los lectores lo abrirán." in labels and "Revisado: sin problemas." not in labels, labels
    assert line and bar == f"▲ {line.removeprefix('Informe de calidad: ')}", (line, bar)
    assert shown and opened, (shown, opened)
    assert "EPUB válido: los lectores lo abrirán." in clean_labels, clean_labels
    assert not any(t.startswith("Informe de calidad") for t in clean_labels) and "Ver informe" not in clean_buttons
    assert "La revisión encontró avisos" in warned and not any(t.startswith("Informe de calidad") for t in warned)


def test_window_result_dialog_elides_folder_and_groups_more_menu():
    """V8: en «EPUB listo», la etiqueta muestra el nombre arriba y la carpeta recortada por el medio al ancho del
    diálogo con la ruta completa en el toolTip, y «Añadir a Calibre» / «Validar con EPUBCheck» van en «Más»."""
    from lnc.ventana import app
    from PySide6.QtWidgets import QLabel, QPushButton, QToolButton

    deep = (TMP / "carpeta_de_novelas_ligeras_traducidas" / "temporada_primera_edicion_revisada"
            / "volumenes_completos_en_espanol")
    deep.mkdir(parents=True, exist_ok=True)
    out = deep / "Novela ligera - Volumen 01.epub"
    out.write_bytes(b"x" * 4096)
    root, window = visible_window()
    validated = []
    calibre = app.delivery._calibre
    orig_validate = window.validate_epub
    window.validate_epub = lambda p: validated.append(p)
    try:
        app.delivery._calibre = lambda: "C:/Calibre2/calibre.exe"
        window.result_dialog(str(out))
        root.update()
        dialog = window.result_window
        info = next(w for w in dialog.findChildren(QLabel) if w.text().startswith(out.name))
        lines = info.text().splitlines()
        full_folder_w = info.fontMetrics().horizontalAdvance(str(out.parent))
        shown_folder_w = info.fontMetrics().horizontalAdvance(lines[1])
        info_w, dlg_w, tip = info.width(), dialog.width(), info.toolTip()
        push_texts = [b.text() for b in dialog.findChildren(QPushButton)]
        more = next((b for b in dialog.findChildren(QToolButton) if b.text() == "Más"), None)
        more_obj = more.objectName() if more else ""
        actions = {a.text(): a for a in more.menu().actions()} if more and more.menu() else {}
        if "Validar con EPUBCheck" in actions:
            actions["Validar con EPUBCheck"].trigger()
        window.close()
    finally:
        app.delivery._calibre, window.validate_epub = calibre, orig_validate

    assert lines[0] == out.name and len(lines) == 3 and "…" in lines[1], lines
    assert info_w <= dlg_w and shown_folder_w <= dlg_w < full_folder_w, (info_w, shown_folder_w, dlg_w, full_folder_w)
    assert tip == str(out), (tip, str(out))
    assert more is not None and more_obj == "menu", (more, more_obj)
    assert "Añadir a Calibre" in actions and "Validar con EPUBCheck" in actions, list(actions)
    assert "Añadir a Calibre" not in push_texts and "Validar con EPUBCheck" not in push_texts, push_texts
    assert validated == [str(out)], validated


def test_copy_to_reader_replaces_the_old_epub_only_when_finished():
    """«Copiar al lector» escribe a un .tmp y renombra: si la copia falla a mitad (lector desconectado), el EPUB que
    ya estaba en el lector sigue entero y no queda el .tmp."""
    from lnc.ventana.app import delivery

    folder = TMP / f"lector-{time_ns()}"
    folder.mkdir()
    src = TMP / f"nuevo-{time_ns()}.epub"
    src.write_bytes(b"PK nuevo")
    old = folder / src.name
    old.write_bytes(b"PK viejo")
    dest = delivery._copy_into(str(src), str(folder))
    copied = Path(dest).read_bytes(), list(folder.iterdir())
    def cut(a, b):  # el lector se desconecta a mitad de la copia
        Path(b).write_bytes(b"PK a me")
        raise OSError(5, "Acceso denegado")
    real, delivery.shutil.copy2 = delivery.shutil.copy2, cut
    try:
        delivery._copy_into(str(src), str(folder))
        failed = False
    except OSError:
        failed = True
    finally:
        delivery.shutil.copy2 = real
    assert copied == (b"PK nuevo", [old]), copied
    assert failed and old.read_bytes() == b"PK nuevo" and list(folder.iterdir()) == [old], list(folder.iterdir())
