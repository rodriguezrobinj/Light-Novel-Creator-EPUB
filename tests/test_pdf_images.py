import re
import zipfile
import pymupdf
from lnc.motor import convert

from tests.helpers import (
    JPEG,
    add_page,
    chapter_page,
    editor_dump,
    editor_on,
    epub_text,
    first_title,
    jpeg,
    line,
    make_covers,
    make_novel,
    painted,
    plain,
    sigil_epub,
    two_color,
    visible_window,
)

TMP = None


def test_chapter_art_with_hidden_title_is_kept_once():
    """Portada de capítulo: ilustración que tapa el título (texto oculto) y título repetido en la página siguiente.
    Debe quedar el título una vez, seguido de la ilustración. Sin repetición, es un fondo decorativo:
    queda apuntado como descartado, por si se quiere recuperar."""
    book = convert.analyze(make_covers())
    titles = [plain(book.blocks[i].html) for i in book.candidates]
    assert titles == ["Capitulo 1: Inicio!", "Capitulo 2: Final"], titles
    kinds = [(b.kind, b.page, b.keep) for b in book.blocks]
    assert kinds[:3] == [("heading", 1, True), ("image", 1, True), ("p", 2, True)], kinds
    assert [k for k in kinds if k[:2] == ("image", 3)] == [("image", 3, False)], kinds


def test_inline_image_is_noted_as_discarded():
    """Una imagen mediana dentro del texto queda descartada (se puede recuperar); un fondo repetido, no aparece."""
    doc = pymupdf.open()
    art = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), False)
    art.clear_with(60)
    bar = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 50, 4), False)
    bar.clear_with(30)
    body = [(92, 150, line("Texto de la pagina", 57), 11, "cour"), (72, 164, "fin.", 11, "cour")]
    xref = 0
    for n in (1, 2, 3):
        p = add_page(doc, n, body)
        if xref:
            p.insert_image(pymupdf.Rect(0, 0, 595, 30), xref=xref)  # barra repetida en todas
        else:
            p.insert_image(pymupdf.Rect(0, 0, 595, 30), pixmap=bar)
            xref = p.get_images()[0][0]
        if n == 2:
            p.insert_image(pymupdf.Rect(150, 300, 450, 525), pixmap=art)  # ~13 % de la página
    path = TMP / "imagen-en-texto.pdf"
    doc.save(path)
    images = [(b.page, b.keep) for b in convert.analyze(path).blocks if b.kind == "image"]
    assert images == [(2, False)], images


def test_pdf_repeated_logo_with_distinct_xrefs_is_omitted():
    """Un logotipo copiado a un objeto distinto por página conserva la misma huella comprimida."""
    logo = painted(50, 50, (60, 80, 100))
    doc = pymupdf.open()
    xrefs = []
    rect = pymupdf.Rect(100, 200, 500, 600)
    for _ in range(4):
        page = _figure_page(doc)
        if xrefs:
            xref = doc.get_new_xref()
            doc.update_object(xref, "<<>>")
            doc.xref_copy(xrefs[0], xref)
            page.insert_image(rect, xref=xref, keep_proportion=False)
        else:
            xref = page.insert_image(rect, pixmap=logo, keep_proportion=False)
        xrefs.append(xref)
    assert len(set(xrefs)) == 4 and len({doc.xref_stream_raw(xref) for xref in xrefs}) == 1
    path = TMP / "logotipos-xrefs-distintos.pdf"
    doc.save(path)
    assert not [b for b in convert.analyze(path).blocks if b.kind == "image"]


def _figure_page(doc, after=680):
    page = doc.new_page(width=600, height=800)
    if len(doc) == 1:
        page.insert_text((72, 75), "Capitulo 1: Inicio", fontsize=20)
        doc.set_toc([[1, "Capitulo 1: Inicio", 1]])
    page.insert_text((72, 125), "El grupo cruzo el valle.", fontname="cour", fontsize=11)
    page.insert_text((72, after), "La marcha continuo al amanecer.", fontname="cour", fontsize=11)
    return page


def test_pdf_contiguous_strips_are_one_illustration():
    """Como en Re Zero 7–8, toda la ilustración sale en una pieza aunque el PDF la corte en tiras."""
    doc = pymupdf.open()
    page = _figure_page(doc)
    for n, value in enumerate((30, 90, 150, 210)):
        strip = painted(50, 20, (value, value, value))
        y = 150 + n * 120
        page.insert_image(pymupdf.Rect(0, y, 600, y + 120), pixmap=strip, keep_proportion=False)
    path = TMP / "cuatro-tiras.pdf"
    doc.save(path)
    blocks = convert.analyze(path).blocks
    assert [b.kind for b in blocks] == ["heading", "p", "image", "p"]
    assert blocks[2].keep
    pix = pymupdf.Pixmap(blocks[2].image)
    assert [pix.pixel(pix.width // 2, int(pix.height * (n + 0.5) / 4))[0] for n in range(4)] == [30, 90, 150, 210]


def test_pdf_prose_starts_in_white_margin_of_illustration():
    """Re Zero 6: la última tira tiene un margen blanco donde empieza el texto."""
    doc = pymupdf.open()
    page = _figure_page(doc, after=585)
    first_line = line("El grupo hablo durante el camino y acampo en el valle", 64)
    page.insert_text((92, 570), first_line, fontname="cour", fontsize=11)
    top = painted(80, 40, (40, 70, 90))
    bottom = painted(80, 40, (255, 255, 255), (0, 0, 80, 22, (40, 70, 90)))
    for y, pix in ((150, top), (390, bottom)):
        page.insert_image(pymupdf.Rect(0, y, 600, y + 240), pixmap=pix, keep_proportion=False, overlay=False)
    path = TMP / "tiras-con-margen.pdf"
    doc.save(path)
    blocks = convert.analyze(path).blocks
    assert [b.kind for b in blocks] == ["heading", "p", "image", "p"]
    assert blocks[2].keep and blocks[2].rect[3] < blocks[3].rect[3]
    assert plain(blocks[3].html) == first_line + " La marcha continuo al amanecer."


def test_pdf_full_page_plate_with_illustration_section_label_is_kept():
    """Strongest Exorcist: la primera lámina tapa la etiqueta de su sección, que se guarda como título."""
    doc = pymupdf.open()
    _figure_page(doc)
    page = doc.new_page(width=600, height=800)
    heading = "Ilustraciones Adicionales Sin Texto"
    page.insert_text((120, 115), heading, fontsize=20)
    art = painted(60, 80, (30, 90, 150))
    page.insert_image(page.rect, pixmap=art)
    path = TMP / "lamina-con-etiqueta.pdf"
    doc.save(path)
    blocks = [b for b in convert.analyze(path).blocks if b.page == 2]
    assert [(b.kind, plain(b.html), b.keep) for b in blocks] == [("heading", heading, True), ("image", "", True)]


def test_pdf_midpage_illustration_stays_between_paragraphs():
    doc = pymupdf.open()
    page = _figure_page(doc)
    art = painted(60, 60, (30, 90, 150))
    page.insert_image(pymupdf.Rect(100, 220, 500, 580), pixmap=art, keep_proportion=False)
    path = TMP / "ilustracion-entre-parrafos.pdf"
    doc.save(path)
    blocks = convert.analyze(path).blocks
    assert [(b.kind, plain(b.html), b.keep) for b in blocks[1:]] == [
        ("p", "El grupo cruzo el valle.", True), ("image", "", True),
        ("p", "La marcha continuo al amanecer.", True)]
    pix = pymupdf.Pixmap(blocks[2].image)
    assert (pix.width, pix.height) == (60, 60)  # se conserva la imagen original


def test_pdf_caption_is_separate_from_following_prose():
    for font, x in (("cour", 300 - 11 * 0.6 * len("Mapa del valle") / 2), ("coit", 110)):
        doc = pymupdf.open()
        page = _figure_page(doc, after=615)
        page.insert_image(pymupdf.Rect(100, 220, 500, 580), pixmap=painted(60, 60, (30, 90, 150)),
                          keep_proportion=False)
        page.insert_text((x, 601), "Mapa del valle", fontname=font, fontsize=11)
        path = TMP / f"pie-{font}.pdf"
        doc.save(path)
        blocks = convert.analyze(path).blocks
        assert [b.kind for b in blocks] == ["heading", "p", "image", "p", "p"]
        assert [plain(b.html) for b in blocks[3:]] == ["Mapa del valle", "La marcha continuo al amanecer."]
        assert blocks[3].align == ("center" if font == "cour" else "")



def test_pdf_two_line_caption_stays_one_caption():
    """Un pie de dos líneas centradas es un solo pie: la segunda línea no se une a la prosa siguiente, y una palabra
    partida por guion se junta. Un separador bajo la ilustración, o una línea con aire de párrafo, no son pie."""
    cases = {"dos-lineas": ([(601, "Mapa del valle"), (615, "y sus caminos")], ["Mapa del valle y sus caminos"]),
             "guion": ([(601, "Mapa del valle y sus ca-"), (615, "minos")], ["Mapa del valle y sus caminos"]),
             "separador": ([(601, "* * *")], []),
             "aire": ([(601, "Mapa del valle"), (625, "Al alba")], ["Mapa del valle", "Al alba"])}
    for name, (lines, captions) in cases.items():
        doc = pymupdf.open()
        page = _figure_page(doc, after=650)
        page.insert_image(pymupdf.Rect(100, 220, 500, 580), pixmap=painted(60, 60, (30, 90, 150)),
                          keep_proportion=False)
        for y, text in lines:
            page.insert_text((300 - 11 * 0.6 * len(text) / 2, y), text, fontname="cour", fontsize=11)
        for i in range(1, 7):  # prosa a 14 pt: fija el interlineado del libro
            page.insert_text((72, 650 + 14 * i), line(f"Linea {i} de la prosa ", 60), fontname="cour", fontsize=11)
        path = TMP / f"pie-{name}.pdf"
        doc.save(path)
        blocks = convert.analyze(path).blocks
        got = [(b.kind, plain(b.html), b.align) for b in blocks[2:]]
        got = got[:next(i for i, g in enumerate(got) if g[1].startswith("La marcha")) + 1]
        assert got[0] == ("image", "", "") and got[-1][2] == "", (name, got)
        if name == "separador":
            assert got[1][0] == "break", (name, got)
        else:
            assert [t for k, t, a in got[1:-1] if a == "center"][:1] == captions[:1], (name, got)
            assert [t for k, t, a in got[1:-1]] == captions, (name, got)


def test_pdf_clipped_or_rotated_illustration_matches_page():
    """El recorte del flujo PDF y el giro de su matriz cambian lo que se ve, aunque el xref sea el mismo."""
    rect = pymupdf.Rect(80, 200, 520, 600)
    art = painted(80, 40, (240, 20, 20), (40, 0, 80, 40, (20, 20, 240)))
    for rotate, box in ((0, pymupdf.Rect(170, 240, 460, 560)), (90, rect)):
        doc = pymupdf.open()
        page = _figure_page(doc)
        page.insert_image(rect, pixmap=art, keep_proportion=False, rotate=rotate)
        if not rotate:
            xref = page.get_contents()[-1]
            clip = f"q {box.x0} {page.rect.height - box.y1} {box.width} {box.height} re W n\n".encode()
            doc.update_stream(xref, clip + doc.xref_stream(xref) + b"\nQ")
        path = TMP / f"ilustracion-transformada-{rotate}.pdf"
        doc.save(path)
        block = next(b for b in convert.analyze(path).blocks if b.kind == "image")
        shown = page.get_pixmap(dpi=150, clip=box)
        pix = pymupdf.Pixmap(block.image)
        assert block.keep and block.rect == tuple(box)
        assert (pix.width, pix.height) == (shown.width, shown.height)
        for x, y in ((0.25, 0.25), (0.75, 0.75)):
            point = int(x * pix.width), int(y * pix.height)
            assert max(abs(a - b) for a, b in zip(pix.pixel(*point), shown.pixel(*point))) <= 8


def test_transparent_image_keeps_its_transparency():
    """Un logo con transparencia (color negro y la forma en el canal alfa) no debe salir como un
    rectángulo negro: se guarda en PNG con su transparencia, y el EPUB lo declara como PNG."""
    doc = pymupdf.open()
    logo = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 30), True)
    logo.clear_with(0)  # negro y del todo transparente
    for x in range(10, 30):
        logo.set_pixel(x, 15, (0, 0, 0, 255))  # una raya opaca: la forma del logo
    add_page(doc, 1, [(92, 150, line("Texto de la pagina", 57), 11, "cour"), (72, 164, "fin.", 11, "cour")])
    doc[0].insert_image(pymupdf.Rect(150, 300, 450, 525), pixmap=logo)
    path = TMP / "logo-transparente.pdf"
    doc.save(path)
    book = convert.analyze(path)
    image = next(b for b in book.blocks if b.kind == "image")
    picture = pymupdf.Pixmap(image.image)
    assert image.image[:8] == b"\x89PNG\r\n\x1a\n" and picture.alpha, "se perdió la transparencia"
    image.keep = True
    out = TMP / "logo-transparente.epub"
    convert.write_epub(book, [], out)
    with zipfile.ZipFile(out) as z:
        names = [n for n in z.namelist() if n.startswith("OEBPS/img/")]
        opf = z.read("OEBPS/content.opf").decode()
    assert names and names[0].endswith(".png"), names
    assert f'href="{names[0][6:]}" media-type="image/png"' in opf, opf


def test_mask_wins_over_opaque_alpha():
    """PyMuPDF a veces entrega la imagen con un canal alfa opaco y la forma en una máscara aparte
    (el logo de Kage Vol 06): manda la máscara, o el logo sale como un rectángulo negro."""
    rect = pymupdf.IRect(0, 0, 20, 10)
    image = pymupdf.Pixmap(pymupdf.csRGB, rect, True)
    image.clear_with(0)
    for x in range(20):
        for y in range(10):
            image.set_pixel(x, y, (0, 0, 0, 255))  # negro y opaco: la forma no está aquí
    mask = pymupdf.Pixmap(pymupdf.csGRAY, rect, False)
    mask.clear_with(0)  # transparente…
    for x in range(5, 15):
        mask.set_pixel(x, 5, (255,))  # …salvo una raya: la forma del logo
    result = convert._with_mask(image, mask)
    assert result.alpha and result.pixel(0, 0)[3] == 0 and result.pixel(10, 5)[3] == 255, (
        result.pixel(0, 0), result.pixel(10, 5))


def make_ornament_pdf():
    """Página 1: adorno centrado entre dos párrafos. Página 2: la misma imagen pegada al margen."""
    doc = pymupdf.open()
    ornament = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 10, 16), False)
    ornament.clear_with(40)
    lines = [(92, 150, line("Primer parrafo de la escena", 57), 11, "cour"), (72, 164, "fin uno.", 11, "cour"),
             (92, 240, line("Segundo parrafo tras el adorno", 57), 11, "cour"), (72, 254, "fin dos.", 11, "cour")]
    add_page(doc, 1, [(72, 110, "Capitulo 1: Inicio", 20, "helv")] + lines)
    doc[0].insert_image(pymupdf.Rect(290, 190, 305, 214), pixmap=ornament)  # centrado entre los dos
    add_page(doc, 2, lines)
    doc[1].insert_image(pymupdf.Rect(40, 190, 55, 214), pixmap=ornament)  # pegado al margen
    path = TMP / "adorno.pdf"
    doc.save(path)
    return path


def test_ornament_image_between_paragraphs_is_a_scene_break():
    """Un adorno pequeño y centrado entre dos párrafos (Kage, Nageki) es un separador de escena;
    una imagen pequeña pegada al margen, no."""
    blocks = convert.analyze(make_ornament_pdf()).blocks
    page1 = [b.kind for b in blocks if b.page == 1]
    page2 = [b.kind for b in blocks if b.page == 2]
    assert page1 == ["heading", "p", "break", "p"], page1
    assert "break" not in page2, page2


def test_page_full_of_strokes_is_analyzed_quickly():
    """Una ilustración vectorial de miles de trazos tardaba decenas de segundos en agruparse: no es un separador."""
    import time
    doc = pymupdf.open()
    page = add_page(doc, 1, [(72, 110, "Capitulo 1: Inicio", 20, "helv"), (92, 150, "Texto.", 11, "cour")])
    shape = page.new_shape()
    for k in range(2000):
        x, y = 72 + (k % 50) * 9, 200 + (k // 50) * 12
        shape.draw_line((x, y), (x + 4, y))
        shape.finish()
    shape.commit()
    start = time.perf_counter()
    boxes = convert._drawn(doc[0])
    assert time.perf_counter() - start < 2 and boxes == [], (time.perf_counter() - start, len(boxes))


def test_drawn_ornament_between_paragraphs_is_a_scene_break():
    """Eminence 7: el separador de escena va dibujado con trazos (dos barras y una raya cruzada), sin imagen ni
    texto. Es un separador y guarda su dibujo; el subrayado ancho bajo el título y el fondo de página, no."""
    doc = pymupdf.open()
    page = add_page(doc, 1, [(72, 110, "Capitulo 1: Inicio", 20, "helv"),
                             (92, 150, line("Primer parrafo de la escena", 57), 11, "cour"), (72, 164, "fin uno.", 11, "cour"),
                             (92, 250, line("Segundo parrafo de la escena", 57), 11, "cour"), (72, 264, "fin dos.", 11, "cour")])
    page.draw_rect(pymupdf.Rect(0, 0, 595, 842), color=None, fill=(1, 1, 1), overlay=False)  # fondo de página
    page.draw_line((72, 116), (400, 116))  # subrayado del título
    page.draw_rect(pymupdf.Rect(292, 185, 298, 220), color=None, fill=(0, 0, 0))  # las dos barras
    page.draw_rect(pymupdf.Rect(297, 200, 303, 235), color=None, fill=(0, 0, 0))
    page.draw_line((285, 225), (310, 195))  # la raya cruzada
    # 2: el adorno cierra la página, sin texto debajo (pág. 58): la escena sigue en la 3
    page = add_page(doc, 2, [(92, 150, line("Tercer parrafo de la escena", 57), 11, "cour"), (72, 164, "fin tres.", 11, "cour")])
    page.draw_rect(pymupdf.Rect(292, 600, 298, 635), color=None, fill=(0, 0, 0))
    page.draw_rect(pymupdf.Rect(297, 615, 303, 650), color=None, fill=(0, 0, 0))
    # 3: raya corta justo bajo un título («Afterword», pág. 246): subrayado, no separador
    page = add_page(doc, 3, [(250, 110, "Epilogo", 20, "helv"),
                             (92, 150, line("Cuarto parrafo de otra escena", 57), 11, "cour"), (72, 164, "fin cuatro.", 11, "cour")])
    page.draw_line((250, 120), (345, 120))
    # 4: enlace centrado y subrayado entre dos párrafos (créditos de Re Zero 6): la raya es del enlace
    page = add_page(doc, 4, [(92, 150, line("Quinto parrafo de otra escena", 57), 11, "cour"), (72, 164, "fin.", 11, "cour"),
                             (230, 300, "http://grupo.net/", 11, "helv"),
                             (92, 400, line("Sexto parrafo de otra escena", 57), 11, "cour"), (72, 414, "fin.", 11, "cour")])
    page.draw_line((230, 303), (325, 303))
    path = TMP / "adorno-dibujado.pdf"
    doc.save(path)
    blocks = convert.analyze(path).blocks
    kinds = [[b.kind for b in blocks if b.page == n] for n in (1, 2, 3, 4)]
    image = next((b.image for b in blocks if b.kind == "break"), b"")
    assert kinds == [["heading", "p", "break", "p"], ["p", "break"], ["heading", "p"], ["p", "p", "p"]], kinds
    assert image[:4] == b"\x89PNG", image[:8]


def test_wide_colored_title_image_is_not_a_scene_break():
    """Mitsuha 4, pág. 190: «Ilustrador», un título dorado hecho imagen (ancho, 4:1) entre dos párrafos de los
    créditos, salía como separador. Ancho y de color es un título; una floritura ancha en negro sí es un adorno."""
    def picture(color):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 160, 40), False)
        pix.set_rect(pix.irect, (255, 255, 255))
        pix.set_rect(pymupdf.IRect(10, 10, 150, 30), color)
        return pix.tobytes("png")

    doc = pymupdf.open()
    for n, color in ((1, (230, 170, 20)), (2, (20, 20, 20))):
        page = add_page(doc, n, [(92, 150, line("Un parrafo antes de la imagen", 57), 11, "cour"), (72, 164, "fin.", 11, "cour"),
                                 (92, 250, line("Un parrafo despues de la imagen", 57), 11, "cour"), (72, 264, "fin.", 11, "cour")])
        page.insert_image(pymupdf.Rect(237, 190, 357, 220), stream=picture(color))
    path = TMP / "titulo-imagen.pdf"
    doc.save(path)
    blocks = convert.analyze(path).blocks
    kinds = [[b.kind for b in blocks if b.page == n and b.keep] for n in (1, 2)]
    assert kinds == [["p", "p"], ["p", "break", "p"]], kinds


def test_inline_image_in_a_text_line_is_not_a_scene_break():
    """Una imagen pequeña y centrada dentro de una línea de texto («LEVEL UP! Lv. 2 → Lv. 3», con la flecha como
    imagen: The World's Strongest Witch), ni la pegada al final de una línea corta (♡, ♪), es un separador de
    escena: va en la línea, no entre párrafos."""
    doc = pymupdf.open()
    arrow = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 42, 33), False)
    arrow.clear_with(40)
    add_page(doc, 1, [(72, 110, "Capitulo 1: Inicio", 20, "helv"),
                      (92, 150, line("Primer parrafo de la escena", 57), 11, "cour"), (72, 164, "fin uno.", 11, "cour"),
                      (230, 200, "LEVEL UP! Lv. 2", 11, "helv"), (310, 200, "Lv. 3", 11, "helv"),
                      (92, 240, line("Segundo parrafo tras la linea", 57), 11, "cour"), (72, 254, "fin dos.", 11, "cour"),
                      (190, 290, "Hmph. No he perdido.", 11, "helv"),
                      (92, 330, line("Tercer parrafo tras el corazon", 57), 11, "cour"), (72, 344, "fin tres.", 11, "cour")])
    doc[0].insert_image(pymupdf.Rect(296, 191.4, 307, 200), pixmap=arrow)  # en la línea, entre «Lv. 2» y «Lv. 3»
    doc[0].insert_image(pymupdf.Rect(300, 280.4, 309, 290), pixmap=arrow)  # ♡ pegado al final de una línea corta
    # Kage 5, pág. 99: adorno de verdad con la línea siguiente pegada debajo (base a una letra de su borde)
    add_page(doc, 2, [(92, 150, line("Fin de la escena anterior", 57), 11, "cour"), (72, 164, "fin uno.", 11, "cour"),
                      (92, 240.5, line("Nueva escena justo debajo", 57), 11, "cour"), (72, 254.5, "fin dos.", 11, "cour")])
    doc[1].insert_image(pymupdf.Rect(283, 182, 311, 230), pixmap=arrow)
    path = TMP / "flecha-en-linea.pdf"
    doc.save(path)
    blocks = convert.analyze(path).blocks
    assert "break" not in [b.kind for b in blocks if b.page == 1], [b.kind for b in blocks]
    assert [b.kind for b in blocks if b.page == 2] == ["p", "break", "p"], [b.kind for b in blocks]


def test_unknown_inline_icon_is_kept_as_image():
    """Un icono en imagen dentro de la línea que no se parece a ningún símbolo de GLYPHS (dos puntos, como unos
    ojos) se perdía sin aviso. Va en el párrafo como imagen pequeña, sobrevive al editor, a edit_section y a los
    reemplazos, sale en el EPUB como archivo y el informe de calidad lo avisa."""
    from lnc.qt import qtk
    from PySide6.QtGui import QTextDocument

    from lnc.editor import editor

    icon = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
    icon.set_rect(icon.irect, (255, 255, 255))
    for cell in ((4, 16, 12, 24), (28, 16, 36, 24)):
        icon.set_rect(pymupdf.IRect(*cell), (20, 20, 20))
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 110, "Capitulo 1: Inicio", 20, "helv"),
                      (92, 150, line("Primer parrafo de la escena", 57), 11, "cour"), (72, 164, "fin uno.", 11, "cour"),
                      (92, 200, "Me miro asi", 11, "cour"), (184, 200, "y se fue.", 11, "cour")])
    doc[0].insert_image(pymupdf.Rect(169, 191, 179, 201), pixmap=icon)  # entre «asi» y «y se fue.»
    path = TMP / "icono-desconocido.pdf"
    doc.save(path)
    book = convert.analyze(path)
    k, b = next((k, b) for k, b in enumerate(book.blocks) if "Me miro" in b.html)
    assert convert.ICON.search(b.html), b.html
    assert convert._plain(b) == "Me miro asi y se fue.", convert._plain(b)
    # Editor de texto: el icono es un objeto de la hoja y vuelve a la misma línea
    qtk.app()
    line_text = convert._line(b, k)
    sheet = QTextDocument()
    editor.load(sheet, [(k, line_text)], {})
    block = sheet.firstBlock()
    assert "￼" in block.text(), block.text()
    assert editor._lines(block) == [line_text], editor._lines(block)
    assert editor.plain_line(line_text) == "Me miro asi ￼ y se fue.", editor.plain_line(line_text)
    # Editado a mano y con un reemplazo que nombra la clase: el icono sigue
    convert.edit_section(book, k, k + 1, line_text.replace("asi", "así"))
    assert convert.ICON.search(book.blocks[k].html) and "así" in book.blocks[k].html, book.blocks[k].html
    for edit in convert.replace_text(book, "icono", "x"):
        convert.edit_section(book, *edit)
    assert convert.ICON.search(book.blocks[k].html), book.blocks[k].html
    issues = [i for i in convert.quality_report(book) if i.kind == "icon"]
    assert [i.block for i in issues] == [k], issues
    out = TMP / "icono-desconocido.epub"
    convert.write_epub(book, [(c, "Capítulo 1") for c in book.candidates], out)
    assert convert.check_epub(out) == [], convert.check_epub(out)
    with zipfile.ZipFile(out) as z:
        names = [n for n in z.namelist() if "/img/icono-" in n]
        text = "".join(z.read(n).decode() for n in z.namelist() if n.endswith(".xhtml"))
    assert len(names) == 1 and names[0].endswith(".png"), names
    assert f'src="{names[0].removeprefix("OEBPS/")}"' in text and "data:" not in text, names
    # Nageki 1, pág. 9: el adorno-separador (unas huellas) queda dentro del bbox, muy alto, de la línea de debajo;
    # está dos letras por encima de su línea base: es el separador, no un icono del párrafo. Cambria da ese bbox;
    # aquí, el span medido
    doc = pymupdf.open()
    page = doc.new_page(width=595, height=842)
    page.insert_image(pymupdf.Rect(223.4, 451.7, 230.1, 462.9), pixmap=icon)
    spans = [{"text": "Me desperté con el peor de los humores.", "bbox": (110.0, 449.3, 318.6, 516.3),
              "origin": (110.0, 486.7), "size": 12.0, "flags": 0, "font": "Cambria"}]
    convert._inline_glyphs(page, spans)
    assert len(spans) == 1, spans[1:]


def test_ornament_at_page_top_opens_a_scene():
    """Un adorno arriba del todo, sin texto encima (la escena cambia con la página: The World's Strongest Witch
    86 y 144), es un separador. Con un título debajo es la decoración del capítulo, y la misma imagen en el mismo
    sitio de la página anterior es una cabecera; una imagen ancha es un título hecho imagen (Mitsuha), y lo que
    tiene otra imagen debajo, su decoración: nada de eso."""
    doc = pymupdf.open()
    ornament = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 50, 50), False)
    ornament.clear_with(40)
    text = [(92, 150, line("Un parrafo cualquiera de la escena", 57), 11, "cour"), (72, 164, "fin uno.", 11, "cour"),
            (92, 192, line("Otro parrafo de la misma escena", 57), 11, "cour"), (72, 206, "fin dos.", 11, "cour")]
    top = pymupdf.Rect(288, 62, 307, 81)  # dentro del margen de arriba, por encima de todo el texto
    add_page(doc, 1, [(72, 110, "Capitulo 1: Inicio", 20, "helv")] + text)
    add_page(doc, 2, text)  # 2: adorno arriba y texto: separador
    doc[1].insert_image(top, pixmap=ornament)
    add_page(doc, 3, [(72, 110, "Capitulo 2: Otro", 20, "helv")] + text)  # 3: adorno sobre un título
    doc[2].insert_image(top, pixmap=ornament)
    add_page(doc, 4, text)  # 4 y 5: la misma imagen arriba en las dos, una cabecera
    add_page(doc, 5, text)
    doc[3].insert_image(top, pixmap=ornament)
    doc[4].insert_image(top, pixmap=ornament)
    # 6: título de capítulo hecho imagen, ancho (Mitsuha). 7: adorno pequeño sobre esa imagen
    add_page(doc, 6, text)
    doc[5].insert_image(pymupdf.Rect(230, 92, 368, 132), pixmap=ornament, keep_proportion=False)
    add_page(doc, 7, text)
    doc[6].insert_image(pymupdf.Rect(290, 50, 305, 59), pixmap=ornament, keep_proportion=False)
    doc[6].insert_image(pymupdf.Rect(230, 92, 368, 132), pixmap=ornament, keep_proportion=False)
    path = TMP / "adorno-arriba.pdf"
    doc.save(path)
    breaks = [b.page for b in convert.analyze(path).blocks if b.kind == "break"]
    assert breaks == [2], breaks


def text_image(text, size=16):
    """Texto rojo pasado a imagen, como los títulos de Oukoku e Tsuzuku Michi 3 y 4: (pixmap, ancho, alto) en pt."""
    tmp = pymupdf.open()
    p = tmp.new_page(width=600, height=60)
    width = pymupdf.get_text_length(text, fontname="hebo", fontsize=size)
    p.insert_text((5, 40), text, fontsize=size, fontname="hebo", color=(0.9, 0.1, 0.1))
    clip = pymupdf.Rect(2, 40 - size, width + 8, 40 + size * 0.3)
    return p.get_pixmap(dpi=300, clip=clip), clip.width, clip.height


def test_title_made_of_images_is_read_with_ocr():
    """Oukoku e Tsuzuku Michi 3 y 4: el título del capítulo es texto rojo hecho imagen, en trozos en una franja
    sobre el texto, sin texto ni marcador. Se lee con OCR y abre capítulo; un trozo no es un adorno-separador."""
    doc = pymupdf.open()
    text = [(92, 150, line("Un parrafo cualquiera de la escena", 57), 11, "cour"), (72, 164, "fin uno.", 11, "cour"),
            (92, 192, line("Otro parrafo de la misma escena", 57), 11, "cour"), (72, 206, "fin dos.", 11, "cour")]
    # Trozos de una línea; el tercero, título de dos líneas (Mitsuha 5)
    for n, lines in enumerate(([["Capítulo 1 -", "El nuevo reino"]], [["Capítulo 2 - Una batalla"], ["muy larga"]],
                               [["Palabras del autor"]]), 1):
        add_page(doc, 2 * n - 1, [(x, y + 30, t, s, f) for x, y, t, s, f in text])
        for row, parts in enumerate(lines):
            widths = [text_image(t) for t in parts]
            x, y = (595 - sum(w + 3 for _, w, _ in widths)) / 2, 90 + row * 26
            for pix, w, h in widths:  # trozos en la misma línea, centrados
                doc[-1].insert_image(pymupdf.Rect(x, y, x + w, y + h), pixmap=pix)
                x += w + 3
        add_page(doc, 2 * n, text)
    path = TMP / "titulo-imagen.pdf"
    doc.save(path)
    book = convert.analyze(path)
    titles = [(book.blocks[k].page, book.blocks[k].html) for k in book.candidates]
    assert titles == [(1, "Capítulo 1 - El nuevo reino"), (3, "Capítulo 2 - Una batalla muy larga"),
                      (5, "Palabras del autor")], titles
    assert not any(b.kind == "break" for b in book.blocks), [b.page for b in book.blocks if b.kind == "break"]
    # La página con marcador toma su título de él, sin OCR (Mitsuha 7); las que no tienen marcador se leen por OCR
    doc.set_toc([[1, "Uno", 1]])
    doc.save(TMP / "titulo-imagen-marcadores.pdf")
    book = convert.analyze(TMP / "titulo-imagen-marcadores.pdf")
    titles = [(book.blocks[k].page, book.blocks[k].html) for k in book.candidates]
    assert titles == [(1, "Uno"), (3, "Capítulo 2 - Una batalla muy larga"), (5, "Palabras del autor")], titles


def test_section_number_at_top_band_is_not_a_page_number():
    """Oukoku 1, págs. 26 y 146: el apartado «3» cae arriba del todo, en la franja de cabecera. Los números de
    página van abajo: el número suelto de arriba es el apartado, no se quita."""
    doc = pymupdf.open()
    text = [(92, y, line("Un parrafo cualquiera de la escena", 57), 11, "cour") for y in range(300, 700, 30)]
    for n in range(1, 7):
        section = {1: [(72, 150, "Capitulo 1: Inicio", 20, "helv"), (72, 250, "1", 14, "hebo")],
                   4: [(72, 70, "2", 14, "hebo")]}.get(n, [])
        add_page(doc, n, section + text + [(540, 800, str(n), 11, "helv")])
    path = TMP / "apartado-arriba.pdf"
    doc.save(path)
    blocks = convert.analyze(path).blocks
    heads = [(b.page, b.html) for b in blocks if b.kind == "heading"]
    assert heads == [(1, "Capitulo 1: Inicio"), (1, "1"), (4, "2")], heads
    assert not any(b.html.strip() in "23456" for b in blocks if b.kind == "p"), "número de página en el texto"


def test_title_made_of_images_at_left_margin_mid_page():
    """Farming Life 2: el título hecho imagen va pegado al margen izquierdo, a media página entre párrafos, y el de
    dos líneas deja un renglón vacío entre ellas. El guion suelto del título cae centrado y no es un adorno."""
    doc = pymupdf.open()
    para = [(92, 0, line("Un parrafo cualquiera de la escena", 57), 11, "cour"), (72, 14, "fin uno.", 11, "cour")]
    add_page(doc, 1, [(x, 90 + y, t, s, f) for x, y, t, s, f in para] + [(x, 250 + y, t, s, f) for x, y, t, s, f in para])
    for row, parts in enumerate([["1 - El largo viaje del viejo rey", "-", "otra vez"], ["y su vuelta"]]):
        x, y = 72, 150 + row * 34
        for t in parts:
            pix, w, h = text_image(t)
            if t == "-":
                assert abs(x + w / 2 - 595 / 2) < 50, x  # el guion, centrado como en la pág. 199
            doc[-1].insert_image(pymupdf.Rect(x, y, x + w, y + h), pixmap=pix)
            x += w - 2
    add_page(doc, 2, [(x, 90 + y, t, s, f) for x, y, t, s, f in para])
    path = TMP / "titulo-imagen-izquierda.pdf"
    doc.save(path)
    book = convert.analyze(path)
    titles = [(book.blocks[k].page, book.blocks[k].html) for k in book.candidates]
    assert titles == [(1, "1 - El largo viaje del viejo rey - otra vez y su vuelta")], titles
    assert not any(b.kind == "break" for b in book.blocks), [b.page for b in book.blocks if b.kind == "break"]


def test_renumber_fixes_ocr_chapter_numbers():
    """Mitsuha 4 a 6: en la letra dorada el OCR lee «3)» por 31 y 49 por 40; la secuencia los delata."""
    assert convert._renumber(["Capítulo 3) - A", "Capítulo 32 - B", "Capítulo 39 - C", "Capítulo 49 - D",
                              "Capítulo Extra - E", "Capítulo 41 - F", "Palabras del autor"]) == [
        "Capítulo 31 - A", "Capítulo 32 - B", "Capítulo 39 - C", "Capítulo 40 - D", "Capítulo Extra - E",
        "Capítulo 41 - F", "Palabras del autor"]
    # Mitsuha 5 y 6: el 0 de la letra dorada sale 8 al final o antes de otro mal leído; un salto real se queda
    assert convert._renumber(["Capitulo 49 - A", "Capítulo 58 - B", "Capítulo Extra - C"]) == [
        "Capítulo 49 - A", "Capítulo 50 - B", "Capítulo Extra - C"]
    assert convert._renumber(["Capítulo 59 - A", "Capítulo 68 - B", "Capítulo 6) - C"]) == [
        "Capítulo 59 - A", "Capítulo 60 - B", "Capítulo 61 - C"]
    assert convert._renumber(["Capítulo 49 - A", "Capítulo 58 - B", "Capítulo 59 - C"]) == [
        "Capítulo 49 - A", "Capítulo 58 - B", "Capítulo 59 - C"]


def test_ocr_reads_gold_letters_without_their_shadow():
    """Mitsuha 4 a 6: letras doradas con sombra gris debajo; el OCR leía «fircipreste», «Vegenerada». Se lee solo
    lo de color. El texto negro, o de color sin sombra (Farming Life 2), se sigue leyendo tal cual."""
    doc = pymupdf.open()
    title = "Capítulo 39 - El Regreso de la Arcipreste"
    for color, shadow in (((0.95, 0.75, 0.1), (1, 2, 3)), ((0, 0, 0), ()), ((0.2, 0.4, 0.7), ())):
        p = doc.new_page(width=600, height=60)
        for k in shadow:  # sombra gris gruesa, abajo a la derecha
            p.insert_text((5 + k, 40 + k), title, fontsize=16, fontname="tibo", color=(0.55, 0.55, 0.55))
        p.insert_text((5, 40), title, fontsize=16, fontname="tibo", color=color)
    gold, black, blue = (convert._ocr(p, pymupdf.Rect(0, 20, 400, 50)) for p in doc)
    assert gold == title, gold
    assert "Regreso" in black, black
    assert blue == title, blue  # Farming Life 2: de color sin sombra, tal cual


def test_image_info_matches_pymupdf_xrefs():
    """_image_info guarda las huellas para todo el PDF: da los mismos xref que get_image_info(xrefs=True)."""
    with pymupdf.open(make_ornament_pdf()) as doc:
        digests = {}
        for page in doc:
            ours = [(i["bbox"], i["xref"]) for i in convert._image_info(page, digests)]
            theirs = [(i["bbox"], i["xref"]) for i in doc[page.number].get_image_info(xrefs=True)]
            assert ours == theirs and all(x for _, x in ours), (ours, theirs)


def test_jpeg_encoder_is_fast_and_keeps_the_picture():
    """Las páginas-ilustración se codifican con Pillow: el JPEG de MuPDF tardaba 270–600 ms por página, casi la
    mitad del análisis (Kage 6). La imagen conserva tamaño, color y gris."""
    import time

    color = painted(1240, 1754, (200, 200, 200), (0, 0, 620, 877, (200, 30, 30)))
    gray = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 40, 30), False)
    gray.clear_with(90)
    convert._jpeg(gray, 85)  # el primer uso carga el codificador
    start = time.process_time()
    data = convert._jpeg(color, 85)
    took = time.process_time() - start
    start = time.process_time()
    color.tobytes("jpg", jpg_quality=85)
    mupdf = time.process_time() - start
    back, back_gray = pymupdf.Pixmap(data), pymupdf.Pixmap(convert._jpeg(gray, 85))
    assert data[:3] == b"\xff\xd8\xff" and (back.width, back.height) == (1240, 1754), (back.width, back.height)
    assert all(abs(a - b) < 8 for a, b in zip(back.pixel(100, 100), (200, 30, 30))), back.pixel(100, 100)
    assert back_gray.n == 1 and abs(back_gray.pixel(5, 5)[0] - 90) < 4, back_gray.pixel(5, 5)
    assert took * 3 < mupdf, f"{took:.3f} s frente a {mupdf:.3f} s de MuPDF"


def make_strips_pdf():
    """Una ilustración cortada en 6 tiras del mismo tamaño en píxeles, de arriba abajo (Re Zero 8, pág. 8)."""
    doc = pymupdf.open()
    page = add_page(doc, 1, [])
    height = page.rect.height / 6
    for n in range(6):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 10), False)
        pix.clear_with(30 * n + 10)
        page.insert_image(pymupdf.Rect(0, n * height, page.rect.width, (n + 1) * height), pixmap=pix,
                          keep_proportion=False)
    path = TMP / "tiras.pdf"
    doc.save(path)
    return path


def test_image_info_finds_xrefs_without_decoding():
    """Saber qué xref es cada imagen dibujada decodificaba todas las imágenes para su huella MD5: un tercio del
    análisis de Kage 6. Si el tamaño en píxeles no se repite en la página basta con él; si se repite (tiras
    iguales), la huella."""
    for path, decodes in ((make_ornament_pdf(), 0), (make_strips_pdf(), None)):
        with pymupdf.open(path) as doc:
            original, made = pymupdf.Pixmap, []

            class Counted(original):
                def __init__(self, *args):
                    made.append(args)
                    super().__init__(*args)

            pymupdf.Pixmap = Counted
            try:
                digests = {}
                ours = [[(i["bbox"], i["xref"]) for i in convert._image_info(page, digests)] for page in doc]
            finally:
                pymupdf.Pixmap = original
            theirs = [[(tuple(i["bbox"]), i["xref"]) for i in page.get_image_info(xrefs=True)] for page in doc]
        assert ours == theirs, (path.name, ours, theirs)
        assert decodes is None or len(made) == decodes, (path.name, len(made))


def test_rotated_full_page_illustration_is_not_cropped():
    """Re Zero 8: ilustración doble en una página girada 90°. Las imágenes vienen en coordenadas sin
    girar; mezcladas con las de la página girada, el recorte la dejaba en un cuadrado."""
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"), (92, 140, "Texto del capitulo.", 11, "cour")])
    p = doc.new_page(width=595, height=842)
    art = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 85), False)
    art.clear_with(180)
    p.insert_image(p.rect, pixmap=art, keep_proportion=False)
    p.set_rotation(90)
    path = TMP / "girada.pdf"
    doc.save(path)
    image = next(b.image for b in convert.analyze(path).blocks if b.kind == "image" and b.page == 2)
    pix = pymupdf.Pixmap(image)
    assert pix.width > pix.height * 1.3, (pix.width, pix.height)  # apaisada entera, no un cuadrado


def test_scene_breaks_keep_their_original_form():
    """Cada separador guarda lo que traía el PDF: el texto de un separador escrito, la imagen de un adorno."""
    text_breaks = [b for b in convert.analyze(make_novel()).blocks if b.kind == "break"]
    ornament_breaks = [b for b in convert.analyze(make_ornament_pdf()).blocks if b.kind == "break"]
    assert [b.html for b in text_breaks] == ["* * *"], [b.html for b in text_breaks]
    assert len(ornament_breaks) == 1 and pymupdf.Pixmap(ornament_breaks[0].image).width == 10


def test_symbol_font_suits_are_scene_breaks_not_chapters():
    """Mitsuha 6 [Bell T]: los separadores «♠♠» van en la fuente Symbol, que PyMuPDF lee como «ªª» (0xAA),
    centrados y en letra de título (35,6 pt). Salían como capítulos «ªª»; son separadores de escena «♠♠»."""
    doc = pymupdf.open()
    for n, title in ((1, "Capitulo 1: Inicio"), (2, "Capitulo 2: Final")):
        add_page(doc, n, [(72, 100, title, 20, "helv"),
                          (92, 140, line("Primera linea del primer parrafo", 57), 11, "cour"),
                          (72, 154, "fin del primer parrafo.", 11, "cour"),
                          (282, 200, "ªª", 35.6, "symb"),
                          (92, 240, line("Primera linea del segundo parrafo", 57), 11, "cour"),
                          (72, 254, "fin del segundo parrafo.", 11, "cour")])
    path = TMP / "simbolos.pdf"
    doc.save(path)
    book = convert.analyze(path)
    titles = [book.blocks[k].html for k in book.candidates]
    breaks = [b.html for b in book.blocks if b.kind == "break"]
    headings = [b.html for b in book.blocks if b.kind == "heading"]
    assert titles == ["Capitulo 1: Inicio", "Capitulo 2: Final"], titles
    assert breaks == ["♠♠", "♠♠"] and "ªª" not in headings, (breaks, headings)


def test_links_and_centered_paragraphs_reach_the_epub():
    """El editor escribe enlaces (<a href="https://…">) y párrafos centrados (<center> delante): llegan a los
    bloques y al EPUB, que check_epub no da por roto, y section_text los devuelve igual. Una edición vieja de
    un párrafo centrado por el PDF (sin <center>) lo sigue reconociendo sin cambios."""
    blocks = [convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Querida Teto:", align="center"),
              convert.Block("p", 1, "Uno.")]
    book = convert.Book("Libro", "", JPEG, blocks, [0])
    shown = convert.section_text(book, 1, 3)
    convert.edit_section(book, 1, 3, "Querida Teto:\n\nUno.")  # revisión vieja: sin <center>
    old_kept = book.blocks[1].align == "center"
    lines = ['Ver <a href="https://example.com/?a=1&b=2">la <i>web</i></a> ahora.', "<center>Fin de la carta.",
             '<a href="javascript:alert(1)">no</a>']
    convert.edit_section(book, 1, 3, "\n\n".join(lines))
    htmls = [(b.html, b.align) for b in book.blocks[1:]]
    again = convert.section_text(book, 1, 4).split("\n\n")
    out = TMP / "enlaces.epub"
    convert.write_epub(book, [(0, "Cap 1")], out)
    text, problems = epub_text(out), convert.check_epub(str(out))
    assert shown == "<center>Querida Teto:\n\nUno.", shown
    assert old_kept
    assert htmls == [('Ver <a href="https://example.com/?a=1&amp;b=2">la <i>web</i></a> ahora.', ""),
                     ("Fin de la carta.", "center"),
                     ('&lt;a href="javascript:alert(1)"&gt;no&lt;/a&gt;', "")], htmls
    # el enlace javascript: quedó como texto, y así vuelve (escapado: no se toma por enlace al reabrir)
    # el atributo sigue escapado (&amp;), como en «Código HTML»: guardarlo otra vez no lo cambia
    assert again == [lines[0].replace("&b=", "&amp;b="), lines[1], '&lt;a href="javascript:alert(1)">no&lt;/a>'], again
    assert 'href="https://example.com/?a=1&amp;b=2"' in text and 'class="center"' in text, text
    assert not problems, problems


def test_superscript_small_caps_and_right_reach_the_epub():
    """El editor escribe superíndice (<sup>), versalitas (<sc>) y párrafos a la derecha (<derecha> delante): llegan
    a los bloques y al EPUB con su CSS, section_text los devuelve igual (también dentro de una nota) y una <sc> sin
    cerrar se quita para no romper el libro."""
    blocks = [convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Uno.")]
    book = convert.Book("Libro", "", JPEG, blocks, [0])
    lines = ["El 1.<sup>er</sup> aventurero de <sc>Rango S</sc>.", "<derecha>Firmado: Rudeus",
             "Entró[Nota: el <sc>gremio</sc> de Rosa] al salón.", "Mal <sc>cerrado."]
    convert.edit_section(book, 1, 2, "\n\n".join(lines))
    htmls = [(b.html, b.align) for b in book.blocks[1:]]
    again = convert.section_text(book, 1, 5).split("\n\n")
    out = TMP / "versalitas.epub"
    convert.write_epub(book, [(0, "Cap 1")], out)
    text, problems = epub_text(out), convert.check_epub(str(out))
    with zipfile.ZipFile(out) as z:
        css = "".join(z.read(n).decode() for n in z.namelist() if n.endswith(".css"))
    assert htmls[0] == ('El 1.<sup>er</sup> aventurero de <small class="sc">Rango S</small>.', ""), htmls
    assert htmls[1] == ("Firmado: Rudeus", "right"), htmls
    assert htmls[3] == ("Mal cerrado.", ""), htmls
    assert again == lines[:3] + ["Mal cerrado."], again
    assert convert._plain(book.blocks[1]) == "El 1.er aventurero de Rango S.", convert._plain(book.blocks[1])
    assert 'class="right"' in text and '<small class="sc">Rango S</small>' in text and "<sup>er</sup>" in text, text
    assert "small.sc { font-size: 1em; font-variant: small-caps; }" in css and "p.right" in css, css
    assert not problems, problems


def ornament_png(alpha=False):
    """Adorno de separador: rombo con un hueco y dos puntos, negro sobre blanco (o sobre transparente)."""
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=80)
    page.draw_polyline([(110, 40), (150, 10), (190, 40), (150, 70), (110, 40)], color=(0, 0, 0), fill=(0, 0, 0),
                       closePath=True)
    page.draw_circle((150, 40), 10, color=(1, 1, 1), fill=(1, 1, 1))
    for x in (60, 240):
        page.draw_circle((x, 40), 8, color=(0, 0, 0), fill=(0, 0, 0))
    pix = page.get_pixmap(dpi=144)
    if alpha:  # lo blanco, transparente
        pix = pymupdf.Pixmap(pix, 1)
        pix.set_alpha(bytes(255 - pix.samples[i * 4] for i in range(pix.width * pix.height)))
    return pix.tobytes("png")


def test_separator_icon_traces_the_ornament_as_inline_svg():
    """«Icono del original» y «Icono propio»: el adorno (o la imagen elegida) sin su fondo, recortado y trazado como
    silueta SVG de currentColor (el color del texto, también en modo oscuro), con su hueco (evenodd). Va dentro del
    XHTML con la propiedad svg en el manifiesto, también en la copia fiel de un EPUB, y MuPDF lo dibuja."""
    svg = convert.trace_svg(ornament_png())
    see_through = convert.trace_svg(ornament_png(alpha=True))
    blank = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
    blank.clear_with(255)
    B = convert.Block
    book = convert.Book("Prueba", "Autor", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Antes."),
                                                 B("break", 1, "", image=ornament_png()), B("p", 1, "Después.")], [0])
    out = TMP / "icono del original.epub"
    convert.write_epub(book, [(0, "Capítulo 1")], out, separator="Icono del original")
    with zipfile.ZipFile(out) as z:
        opf = z.read("OEBPS/content.opf").decode()
        chapter = next(z.read(n).decode() for n in z.namelist() if n.endswith(".xhtml") and "Antes" in z.read(n).decode())
    with pymupdf.open(out) as doc:
        page = next(p for p in doc if "Antes" in p.get_text())
        above, below = page.search_for("Antes.")[0], page.search_for("Después.")[0]
        between = page.get_pixmap(clip=pymupdf.Rect(0, above.y1 + 1, page.rect.width, below.y0 - 1))
        drawn = min(between.samples) < 100  # algo oscuro entre los dos párrafos: el icono
    problems = convert.check_epub(out)
    # «Icono propio» en un EPUB de entrada: su separador «※ ・ ※» pasa a ser el icono
    src = sigil_epub(TMP / "Sigil icono.epub")
    epub = convert.analyze(src)
    own = TMP / "Sigil icono (LNC).epub"
    convert.write_epub(epub, [(c, epub.blocks[c].title) for c in epub.candidates], own, style=convert.ORIGINAL,
                       separator="Icono propio", separator_icon=svg)
    with zipfile.ZipFile(own) as z:
        own_opf = z.read("OEBPS/content.opf").decode()
        own_chapter = z.read("OEBPS/Text/capitulo01.xhtml").decode()
    assert svg.startswith('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ') and 'fill="currentColor"' in svg
    assert svg.count("M") == 4 and 'fill-rule="evenodd"' in svg, svg[:300]  # rombo, su hueco y los dos puntos
    width, height = map(float, re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg).groups())
    assert 3.0 < width / height < 3.4 and height < 110, (width, height)  # recortado a la figura (240 × 75)
    assert see_through.count("M") == 4 and convert.trace_svg(blank.tobytes("png")) == "" and convert.trace_svg(b"x") == ""
    assert '<svg class="brk-icono"' in chapter and 'role="img"' in chapter, chapter
    assert re.search(r'<item [^>]*properties="svg"', opf) and drawn and not problems, (opf, drawn, problems)
    assert '<svg class="brk-icono"' in own_chapter and "※" not in own_chapter, own_chapter
    # fondo en degradado, una línea fina y una mota suelta (JPEG pequeño): la línea se queda, la mota no
    doc = pymupdf.open()
    page = doc.new_page(width=300, height=80)
    for x in range(300):
        page.draw_line((x, 0), (x, 80), color=(1 - x / 600, 0.8 - x / 900, 0.6), width=1.2)
    page.draw_polyline([(110, 40), (150, 10), (190, 40), (150, 70), (110, 40)], color=(0.1, 0.1, 0.2),
                       fill=(0.1, 0.1, 0.2), closePath=True)
    page.draw_line((20, 40), (90, 40), color=(0, 0, 0), width=0.8)
    page.draw_circle((260, 20), 0.4, color=(0, 0, 0), fill=(0, 0, 0))
    graded = convert.trace_svg(page.get_pixmap(dpi=72).tobytes("jpg"))
    width, height = map(float, re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', graded).groups())
    assert graded.count("M") == 2 and width / height < 3.2, graded[:200]  # rombo y línea, sin la mota de la derecha
    from lnc.ventana import versions
    assert versions._data_changes({}, {"separator_icon": svg}) == [[("Icono del separador: puesto", None)]]
    assert re.search(r'<item [^>]*href="Text/capitulo01.xhtml"[^>]*properties="svg"', own_opf), own_opf


def ornament_bar_diagonal_png():
    """Adorno sintético (a): barra vertical estrecha y raya diagonal fina (alfa antialias < 128) en PNG 68×130."""
    doc = pymupdf.open()
    page = doc.new_page(width=68, height=130)
    page.draw_rect(pymupdf.Rect(32.5, 10, 35.5, 120), color=None, fill=(0, 0, 0))  # barra estrecha 3×110 px
    page.draw_line((8, 108), (60, 22), color=(0, 0, 0), width=0.45)  # raya diagonal fina antialias
    return page.get_pixmap(dpi=72, alpha=True).tobytes("png")


def ornament_paw_jpg(width=53, height=83):
    """Adorno sintético (b): huella de 3 tonos (contorno negro, relleno gris medio, hueco blanco) en JPEG pequeño."""
    doc = pymupdf.open()
    page = doc.new_page(width=width, height=height)
    page.draw_oval(pymupdf.Rect(width * 0.18, height * 0.42, width * 0.82, height * 0.90),
                   color=(0, 0, 0), fill=(0.55, 0.55, 0.55), width=max(1.5, width * 0.06))
    page.draw_circle((width * 0.50, height * 0.66), width * 0.11, color=(1, 1, 1), fill=(1, 1, 1))
    for tx, ty in ((0.26, 0.25), (0.50, 0.16), (0.74, 0.25)):
        page.draw_circle((width * tx, height * ty), width * 0.11,
                         color=(0, 0, 0), fill=(0.55, 0.55, 0.55), width=max(1.2, width * 0.05))
    return page.get_pixmap(dpi=72).tobytes("jpg")


def ornament_flourish_png():
    """Adorno sintético (c): floritura curva con curvas de Bézier y círculos sobre fondo transparente."""
    doc = pymupdf.open()
    page = doc.new_page(width=240, height=70)
    shape = page.new_shape()
    shape.draw_bezier((20, 35), (60, 5), (90, 65), (120, 35))
    shape.draw_bezier((120, 35), (150, 5), (180, 65), (220, 35))
    shape.finish(color=(0, 0, 0), width=4, lineCap=1)
    shape.draw_circle((120, 35), 14)
    shape.finish(color=(0, 0, 0), fill=None, width=3)
    shape.draw_circle((20, 35), 5)
    shape.draw_circle((220, 35), 5)
    shape.finish(color=(0, 0, 0), fill=(0, 0, 0))
    shape.commit()
    return page.get_pixmap(dpi=144, alpha=True).tobytes("png")


def test_trace_svg_keeps_thin_diagonal_and_crisp_bar_corners():
    """Una raya diagonal fina con alfa antialias < 128 sobrevive completa al trazar y una barra estrecha conserva
    sus esquinas rectas (no se afila en punta de lanza)."""
    data = ornament_bar_diagonal_png()
    svg = convert.trace_svg(data)
    assert svg.startswith('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 '), svg[:120]
    assert svg.count("<path ") == 1 and 'fill="currentColor"' in svg and "fill-opacity" not in svg, svg
    assert len(svg.encode("utf-8")) < 4000, len(svg)
    # comprobar sobre el rasterizado real con MuPDF
    with pymupdf.open(stream=svg.encode("utf-8"), filetype="svg") as doc:
        pix = doc[0].get_pixmap(dpi=144)
    w, h = pix.width, pix.height
    cx = w // 2

    def bar_width(y):
        xs = [x for x in range(max(0, cx - w // 5), min(w, cx + w // 5)) if pix.pixel(x, y)[0] < 180]
        return (max(xs) - min(xs) + 1) if xs else 0

    w_top, w_mid, w_bot = bar_width(int(h * 0.04)), bar_width(int(h * 0.50)), bar_width(int(h * 0.96))
    assert w_mid > 0 and w_top >= w_mid * 0.7 and w_bot >= w_mid * 0.7, (w_top, w_mid, w_bot)
    # comprobar que hay tinta a lo largo de la diagonal a ambos lados de la barra
    for frac in (0.12, 0.24, 0.34, 0.66, 0.76, 0.88):
        rx = int(frac * (w - 1))
        ry = int(((108 + (22 - 108) * frac) - 10) / 110 * (h - 1))
        dark = min(pix.pixel(max(0, min(w - 1, rx + dx)), max(0, min(h - 1, ry + dy)))[0]
                   for dx in range(-3, 4) for dy in range(-3, 4))
        assert dark < 180, (frac, rx, ry, dark)
    # comprobar que los trazos finos no engordan respecto al original (tinta SVG / original en 0,85–1,20)
    assert 0.85 <= _svg_ink_ratio(data, svg) <= 1.20, _svg_ink_ratio(data, svg)
    # también a baja resolución (27×46 con alfa, estilo Eminence pequeño)
    doc = pymupdf.open()
    page = doc.new_page(width=27, height=46)
    page.draw_rect(pymupdf.Rect(12.5, 3, 14.5, 43), color=None, fill=(0, 0, 0))
    page.draw_line((3, 38), (24, 8), color=(0, 0, 0), width=0.5)
    low_png = page.get_pixmap(dpi=72, alpha=True).tobytes("png")
    low_svg = convert.trace_svg(low_png)
    assert 0.85 <= _svg_ink_ratio(low_png, low_svg) <= 1.20, _svg_ink_ratio(low_png, low_svg)
    # PNG completamente transparente devuelve ""
    empty = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 20, 20), True)
    empty.clear_with(0)
    empty.set_alpha(bytes(20 * 20))
    assert convert.trace_svg(empty.tobytes("png")) == ""


def test_trace_svg_crops_small_ornament_on_tall_canvas_before_scaling():
    """Un adorno pequeño en un lienzo enorme casi todo blanco (kugiri.jpg de un EPUB japonés: 95×2048) se recorta
    antes de escalar: antes se reducía 16 veces, salía en 2×11 y perdía la raya diagonal fina."""
    doc = pymupdf.open()
    page = doc.new_page(width=95, height=2048)
    page.draw_rect(pymupdf.Rect(33, 770, 48, 860), color=None, fill=(0, 0, 0))  # barra de arriba
    page.draw_rect(pymupdf.Rect(46, 830, 62, 955), color=None, fill=(0, 0, 0))  # barra de abajo, desplazada
    page.draw_line((5, 905), (88, 822), color=(0, 0, 0), width=1)  # raya diagonal fina
    data = page.get_pixmap(dpi=72).tobytes("jpg")
    svg = convert.trace_svg(data)
    vw, vh = map(float, re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg).groups())
    assert vh >= 64, svg[:160]
    # la diagonal (x 5–88) ensancha la figura: solo las barras (x 33–62) darían ~0,16
    assert 0.35 <= vw / vh <= 0.55, (vw, vh)
    assert 0.85 <= _svg_ink_ratio(data, svg) <= 1.20, _svg_ink_ratio(data, svg)


def _svg_ink_ratio(data, svg):
    """Cociente entre la tinta total del SVG renderizado a la misma caja y la del original (1,0 = grosor fiel)."""
    orig = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.Pixmap(data))
    ow, oh = orig.width, orig.height
    if orig.alpha and min(orig.samples[1::2]) < 128:
        g_pre, al = orig.samples[0::2], orig.samples[1::2]
        orig_ink = sum(max(0, a - g) for g, a in zip(g_pre, al)) / 255.0
        ys = [y for y in range(oh) if any(al[y * ow + x] > 16 for x in range(ow))]
        xs = [x for x in range(ow) if any(al[y * ow + x] > 16 for y in range(oh))]
    else:
        gr = orig.samples[0::2] if orig.alpha else orig.samples
        bg = (gr[0] + gr[ow - 1] + gr[(oh - 1) * ow] + gr[oh * ow - 1]) / 4.0
        orig_ink = sum(max(0.0, bg - g) for g in gr) / max(bg, 1.0)
        ys = [y for y in range(oh) if any(abs(gr[y * ow + x] - bg) > 20 for x in range(ow))]
        xs = [x for x in range(ow) if any(abs(gr[y * ow + x] - bg) > 20 for y in range(oh))]
    bw = (max(xs) - min(xs) + 1) if xs else ow
    bh = (max(ys) - min(ys) + 1) if ys else oh
    with pymupdf.open(stream=svg.encode("utf-8"), filetype="svg") as sdoc:
        page = sdoc[0]
        scale = 4.0 * min(bw / max(page.rect.width, 1e-6), bh / max(page.rect.height, 1e-6))
        spix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), colorspace=pymupdf.csGRAY)
    svg_ink = sum(255 - g for g in spix.samples) / 255.0 / 16.0
    return svg_ink / max(orig_ink, 1e-6)


def test_trace_svg_separates_tones_with_opacity_and_keeps_single_tone_plain():
    """Un adorno de varios tonos (huella JPEG pequeña con contorno negro, relleno gris y hueco blanco) se traza en
    capas acumuladas con fill-opacity distinto dejando el hueco sin tinta; uno negro de un solo tono sale en un único
    <path> sin fill-opacity."""
    svg = convert.trace_svg(ornament_paw_jpg())
    assert svg.startswith('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 '), svg[:120]
    paths = re.findall(r"<path [^>]+/>", svg)
    assert len(paths) >= 2 and all('fill="currentColor"' in p for p in paths), paths
    ops = [m[1] if (m := re.search(r'fill-opacity="([^"]+)"', p)) else "1" for p in paths]
    assert len(set(ops)) >= 2, ops
    assert len(svg.encode("utf-8")) < 4000, len(svg)
    # rasterizar con MuPDF: el centro del hueco queda blanco, el relleno en gris medio y el contorno oscuro
    with pymupdf.open(stream=svg.encode("utf-8"), filetype="svg") as doc:
        pix = doc[0].get_pixmap(dpi=144)
    row_y = int(pix.height * 0.69)
    row_vals = [pix.pixel(x, row_y)[0] for x in range(pix.width)]
    assert pix.pixel(pix.width // 2, row_y)[0] > 240, pix.pixel(pix.width // 2, row_y)  # hueco blanco sin tinta
    assert any(v < 40 for v in row_vals) and any(80 <= v <= 200 for v in row_vals), row_vals[::4]
    # también en tamaño diminuto (21×37) sin engordar los trazos
    tiny_jpg = ornament_paw_jpg(21, 37)
    tiny = convert.trace_svg(tiny_jpg)
    tiny_ops = re.findall(r'fill-opacity="([^"]+)"', tiny)
    assert tiny.count("<path ") >= 2 and len(set(tiny_ops)) >= 2, tiny[:200]
    assert 0.85 <= _svg_ink_ratio(tiny_jpg, tiny) <= 1.20, _svg_ink_ratio(tiny_jpg, tiny)
    # adorno negro de un solo tono: exactamente un <path> y sin fill-opacity
    mono = convert.trace_svg(ornament_png())
    assert mono.count("<path ") == 1 and "fill-opacity" not in mono, mono[:200]


def test_trace_svg_fits_smooth_curves_for_flourish():
    """Una floritura curva se vectoriza con curvas de Bézier (Q o C) y pocos nodos (< 4000 bytes)."""
    svg = convert.trace_svg(ornament_flourish_png())
    assert svg.startswith('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 '), svg[:120]
    assert 'fill="currentColor"' in svg and ("Q" in svg or "C" in svg), svg[:200]
    assert len(svg.encode("utf-8")) < 4000, len(svg)
    with pymupdf.open(stream=svg.encode("utf-8"), filetype="svg") as doc:
        pix = doc[0].get_pixmap(dpi=144)
    assert min(pix.samples) < 80, "la floritura trazada no se dibujó"


def _rgba_png(width, height, bg, rects):
    """PNG RGBA sintético con PyMuPDF: fondo bg=(r,g,b,a) y lista de rectángulos (x0, y0, x1, y1, (r,g,b,a))."""
    buf = bytearray(bytes(bg) * (width * height))
    for x0, y0, x1, y1, color in rects:
        r, g, b, a = color
        row = bytes((r, g, b, a)) * (x1 - x0)
        for y in range(y0, y1):
            at = (y * width + x0) * 4
            buf[at:at + len(row)] = row
    return pymupdf.Pixmap(pymupdf.csRGB, width, height, bytes(buf), 1).tobytes("png")


def test_trace_svg_preserves_thin_rules_and_tiny_holes():
    """Rayas horizontales finas sobre fondo transparente (incluidas 400×2, 400×1 y 2000×1 todo raya) y un hueco
    transparente de 1×1 dentro de un rectángulo negro nunca desaparecen al simplificar."""
    cases = [
        ("300x20 2px", _rgba_png(300, 20, (0, 0, 0, 0), [(37, 9, 263, 11, (0, 0, 0, 255))])),
        ("400x2 todo raya", _rgba_png(400, 2, (0, 0, 0, 255), [])),
        ("400x1 todo raya", _rgba_png(400, 1, (0, 0, 0, 255), [])),
        ("2000x1 todo raya", _rgba_png(2000, 1, (0, 0, 0, 255), [])),
        ("2000x1 con margen", _rgba_png(2000, 1, (0, 0, 0, 0), [(20, 0, 1980, 1, (0, 0, 0, 255))])),
    ]
    for label, data in cases:
        svg = convert.trace_svg(data)
        assert svg.startswith('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ') and svg.count("M") == 1, (label, svg)
    # hueco transparente de 1×1 en un rectángulo negro: conserva contorno exterior y hueco (2 subcaminos)
    hole_png = _rgba_png(80, 80, (0, 0, 0, 0), [(10, 10, 70, 70, (0, 0, 0, 255)), (40, 40, 41, 41, (0, 0, 0, 0))])
    hole_svg = convert.trace_svg(hole_png)
    assert hole_svg.count("M") == 2 and 'fill-rule="evenodd"' in hole_svg, hole_svg[:200]


def test_icon_html_caps_width_of_wide_rules():
    """Un separador muy ancho (como una raya de viewBox 576×2) se limita a 12 em de ancho bajando el alto en
    proporción para no desbordar la página del lector."""
    svg = '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 576 2"><path fill="currentColor" d="M0 0L576 0L576 2L0 2Z"/></svg>'
    html_out = convert.icon_html(svg)
    width = float(re.search(r'width="([\d.]+)em"', html_out)[1])
    height = float(re.search(r'height="([\d.]+)em"', html_out)[1])
    assert width <= 12.0 and 0 < height < convert.ICON_HEIGHT, html_out


def test_trace_svg_separates_two_exact_flat_tones_on_alpha():
    """Dos tonos planos exactos (gris 155 y negro) sobre fondo transparente salen en 2 capas con fill-opacity distinto
    (sin error de borde >= vs > en el umbral de Otsu)."""
    data = _rgba_png(128, 256, (0, 0, 0, 0), [
        (24, 32, 64, 224, (155, 155, 155, 255)),
        (64, 32, 104, 224, (0, 0, 0, 255)),
    ])
    svg = convert.trace_svg(data)
    ops = re.findall(r'fill-opacity="([^"]+)"', svg)
    assert svg.count("<path ") == 2 and len(set(ops)) == 2, (ops, svg[:240])


def test_trace_svg_ignores_semitransparent_background():
    """Un fondo semitransparente (alfa 64) con un rectángulo opaco en el centro se descarta tomando el alfa de las
    esquinas como fondo, y el viewBox refleja solo el rectángulo central."""
    # rectángulo central 64×128 (proporción 1:2) sobre fondo semitransparente 200×200 (1:1) y también sobre 128×256
    data_sq = _rgba_png(200, 200, (0, 0, 0, 64), [(68, 36, 132, 164, (0, 0, 0, 255))])
    svg_sq = convert.trace_svg(data_sq)
    w_sq, h_sq = map(float, re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg_sq).groups())
    assert 0.45 < w_sq / h_sq < 0.55, (w_sq, h_sq)
    data_rect = _rgba_png(160, 256, (0, 0, 0, 64), [(48, 64, 112, 192, (0, 0, 0, 255))])
    svg_rect = convert.trace_svg(data_rect)
    w_r, h_r = map(float, re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg_rect).groups())
    assert 0.45 < w_r / h_r < 0.55, (w_r, h_r)  # recortado al 64×128 (1:2), no al lienzo 160×256 (0,625)


def test_trace_svg_enforces_work_pixel_cap_and_avoids_recursion_error():
    """El tope de 85 000 píxeles de trabajo se aplica siempre (también en 4000×667 y 800×134) y _simplify iterativo
    no lanza RecursionError con una silueta en peine de cientos de dientes."""
    seen_pixels = []
    orig_specks = convert._without_specks

    def spy_specks(fg, w, h):
        seen_pixels.append(w * h)
        return orig_specks(fg, w, h)

    # comprobar tope <= 85 000 en 4000×667 y 800×134
    for ww, hh in ((4000, 667), (800, 134)):
        doc = pymupdf.open()
        page = doc.new_page(width=ww, height=hh)
        page.draw_rect(pymupdf.Rect(ww * 0.25, hh * 0.25, ww * 0.75, hh * 0.75), color=None, fill=(0, 0, 0))
        data = page.get_pixmap(dpi=72).tobytes("png")
        convert.trace_svg.cache_clear()
        seen_pixels.clear()
        convert.svg._without_specks = spy_specks
        try:
            svg = convert.trace_svg(data)
        finally:
            convert.svg._without_specks = orig_specks
        assert svg and seen_pixels and max(seen_pixels) <= 85_000, (ww, hh, seen_pixels)

    # peine 1400×34 con dientes verticales cada 2 px y size=234: antes lanzaba RecursionError en _simplify
    teeth = [(2, 24, 1398, 32, (0, 0, 0, 255))] + [(x, 2, x + 1, 24, (0, 0, 0, 255)) for x in range(2, 1396, 2)]
    comb_png = _rgba_png(1400, 34, (0, 0, 0, 0), teeth)
    comb_svg = convert.trace_svg(comb_png, size=234)
    assert comb_svg.startswith('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 '), comb_svg[:120]


def test_separator_options():
    blocks = [convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Uno."),
              convert.Block("break", 1, "☆"), convert.Block("p", 1, "Dos."),
              convert.Block("break", 1, image=JPEG), convert.Block("p", 1, "Tres.")]
    book = convert.Book("Libro", "", JPEG, blocks, [0])
    expected = {
        "Según el estilo": ['<p class="brk">* * *</p>'] * 2,
        "Imagen del original": ['<p class="brk">☆</p>', '<div class="brk-img"><img src="img/b00004.jpg" alt="* * *"/></div>'],
        "✦": ['<p class="brk">✦</p>'] * 2,
        "Línea": ['<hr class="brk"/>'] * 2,
        "Espacio en blanco": ['<div class="brk-gap"></div>'] * 2,
    }
    for option, marks in expected.items():
        out = TMP / "separador.epub"
        convert.write_epub(book, [(0, "Cap 1")], out, separator=option)
        text = epub_text(out)
        found = re.findall(r'<p class="brk">[^<]*</p>|<div class="brk-img">.*?</div>|<hr class="brk"/>|<div class="brk-gap"></div>', text)
        assert found == marks, (option, found)
    assert set(convert.SEPARATOR_CHOICES) >= set(expected)


def test_full_page_illustration_has_no_white_frame():
    """La ilustración rara vez llega al borde exacto de la página (medido: 0,2 a 2,8 pt). Dibujar la
    página entera dejaba el blanco del papel como un marco; se recorta a la zona de la ilustración."""
    doc = pymupdf.open()
    art = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 85), False)
    art.clear_with(40)
    page = doc.new_page(width=595, height=842)
    page.insert_image(pymupdf.Rect(0, 0, 593, 839.5), pixmap=art, keep_proportion=False)  # se queda corta
    chapter_page(doc, 2, [(72, 150, "Capitulo 1: Inicio", 20, "helv")])
    page = doc.new_page(width=595, height=842)
    page.insert_image(pymupdf.Rect(1.5, 0, 595, 842), pixmap=art, keep_proportion=False)  # corta a la izquierda
    path = TMP / "marco-blanco.pdf"
    doc.save(path)
    book = convert.analyze(path)
    images = [book.cover] + [b.image for b in book.blocks if b.kind == "image" and b.keep]
    for data in images:
        pix = pymupdf.Pixmap(data)
        w, h = pix.width, pix.height
        edges = [pix.pixel(w - 1, h // 2), pix.pixel(w // 2, h - 1), pix.pixel(0, h // 2), pix.pixel(w // 2, 0)]
        assert all(max(px) < 120 for px in edges), (w, h, edges)  # ningún borde blanco


def test_write_epub_leaves_out_images_not_kept():
    blocks = [convert.Block("heading", 1, "Cap 1"), convert.Block("image", 1, image=JPEG, keep=True),
              convert.Block("image", 1, image=JPEG, keep=False), convert.Block("p", 1, "Texto.")]
    out = TMP / "imagenes.epub"
    convert.write_epub(convert.Book("Libro", "", JPEG, blocks, [0]), [(0, "Cap 1")], out)
    with zipfile.ZipFile(out) as z:
        pictures = [n for n in z.namelist() if n.startswith("OEBPS/img/")]
    assert len(pictures) == 1, pictures


def test_window_own_icon_separator_from_an_image():
    """«Icono propio» en el desplegable «Separador»: pide una imagen y la hace icono, que sale en la vista previa y se
    guarda con la revisión. Cancelar sin icono vuelve al separador de antes; una imagen sin figura lo avisa."""
    from lnc.ventana import app
    root, window = visible_window()
    image, blank = TMP / "mi separador.png", TMP / "en blanco.png"
    image.write_bytes(ornament_png())
    white = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
    white.clear_with(255)
    blank.write_bytes(white.tobytes("png"))
    picks, warned = [str(blank), "", str(image)], []
    originals = app.filedialog.askopenfilename, app.messagebox.showwarning
    app.filedialog.askopenfilename = lambda **kwargs: picks.pop(0)
    app.messagebox.showwarning = lambda title, message, **kwargs: warned.append(message)
    box = window.separator_box
    try:
        window.pdf = make_novel()
        window.show_book(convert.analyze(window.pdf))
        window.tree.selection_set(first_title(window))
        index = box.findText("Icono propio")
        for _ in range(2):  # una imagen en blanco (aviso) y luego cancelar: vuelve el de antes
            box.setCurrentIndex(index)
            box.activated.emit(index)
            root.update()
        back = window.separator_var.get()
        box.setCurrentIndex(index)
        box.activated.emit(index)
        root.update()
        chosen, icon = window.separator_var.get(), window.separator_icon_var.get()
        preview = epub_text(window.preview_path)
        state = window.review_state()
    finally:
        app.filedialog.askopenfilename, app.messagebox.showwarning = originals
        window.close()
    assert len(warned) == 1 and "figura" in warned[0] and back == "Según el estilo", (warned, back)
    assert chosen == "Icono propio" and icon.startswith("<svg") and 'class="brk-icono"' in preview, (chosen, icon[:60])
    assert state["separator_icon"] == icon


def test_editor_separator_menu_turns_separators_into_icons():
    """Editor, Insertar › «Separador ▾»: «Separadores del libro como icono» pone la opción «Icono del original» del
    libro, e «Icono propio desde una imagen…» la de la imagen elegida; el primero sigue insertando un separador."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno."), B("p", 1, "Dos.")], [0])
    image = TMP / "icono editor.png"
    image.write_bytes(ornament_png())
    original = app.filedialog.askopenfilename
    app.filedialog.askopenfilename = lambda **kwargs: str(image)
    try:
        actions = {a.text(): a for a in editor.break_btn.menu().actions() if a.text()}
        actions["Separadores del libro como icono"].trigger()
        root.update()
        book_icon = window.separator_var.get()
        actions["Icono propio desde una imagen…"].trigger()
        root.update()
        own, icon = window.separator_var.get(), window.separator_icon_var.get()
        editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().findBlockByNumber(1)))
        actions["Separador de escena"].trigger()
        root.update()
        text = editor_dump(editor)
    finally:
        app.filedialog.askopenfilename = original
        editor.win.done(0)
        window.close()
    assert book_icon == "Icono del original" and own == "Icono propio" and icon.startswith("<svg"), (book_icon, own)
    assert "* * *" in text, text


def indexed_jpx(palette, rows):
    """JPEG 2000 de índices con su propia paleta RGB (cajas pclr y cmap), como las ilustraciones de Eminence 7,
    y la tabla de la paleta para el /Indexed del PDF."""
    import io
    import struct

    from PIL import Image

    def box(kind, body):
        return struct.pack(">I4s", 8 + len(body), kind) + body

    im = Image.new("L", (len(rows[0]), len(rows)))
    im.putdata([v for row in rows for v in row])
    out = io.BytesIO()
    im.save(out, "JPEG2000")  # sin pérdida: los índices quedan exactos
    data = out.getvalue()
    start = data.index(b"jp2h") - 4
    end = start + struct.unpack(">I", data[start:start + 4])[0]
    ihdr = data[data.index(b"ihdr", start) - 4:][:22]
    table = b"".join(bytes([v] * 3) for v in palette) + bytes(3 * (256 - len(palette)))
    head = box(b"jp2h", ihdr + box(b"colr", bytes([1, 0, 0]) + struct.pack(">I", 16))  # sRGB
               + box(b"pclr", struct.pack(">HB", 256, 3) + bytes([7, 7, 7]) + table)
               + box(b"cmap", bytes([0, 0, 1, 0, 0, 0, 1, 1, 0, 0, 1, 2])))
    return data[:start] + head + data[end:], table


def test_indexed_jpeg2000_illustration_is_not_noise():
    """Eminence 7: ilustraciones JPEG 2000 con paleta propia y /Indexed en el PDF. Dibujadas más pequeñas que
    su tamaño (vista previa, miniaturas, panel del editor, ilustraciones a página entera), MuPDF promediaba los
    índices y salía ruido. Un damero de los índices 0 y 2 (los dos gris claro) se veía negro: la media es el 1."""
    data, table = indexed_jpx([200, 0, 200], [[0 if (x + y) % 2 else 2 for x in range(256)] for y in range(256)])
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"),
                      (92, 150, line("Un parrafo cualquiera de la escena", 57), 11, "cour"), (72, 164, "fin.", 11, "cour")])
    page = doc.new_page(width=100, height=100)
    page.insert_image(page.rect, stream=data)
    xref = page.get_images(full=True)[0][0]
    doc.xref_set_key(xref, "ColorSpace", f"[/Indexed /DeviceRGB 255 <{table.hex()}>]")
    path = TMP / "jpx-paleta.pdf"
    doc.save(path)
    with convert.open_pdf(path) as shown:
        preview = shown[1].get_pixmap().pixel(50, 50)
        fixed = shown.jpx
    # La ventana lo abre con lo que el proceso de trabajo ya buscó: sin recorrer el PDF, igual de bien
    with convert.open_pdf(path, fixed) as again:
        assert again[1].get_pixmap().pixel(50, 50) == preview and again.jpx == fixed == [xref], (fixed, xref)
    # Como lo abre la ventana (en memoria): igual de bien, y el archivo se puede mover o borrar con el libro abierto
    moved = TMP / "jpx-paleta-movido.pdf"
    with convert.open_pdf(path, fixed, memory=True) as held:
        # el antivirus mira un momento el PDF recién guardado (con la suite en paralelo, WinError 32): se reintenta.
        # Si lo retuviera la app, seguiría fallando
        import time
        for wait in range(20):
            try:
                path.replace(moved)
                break
            except PermissionError:
                if wait == 19:
                    raise
                time.sleep(0.1)
        assert held[1].get_pixmap().pixel(50, 50) == preview and held.jpx == [xref], held.jpx
    moved.replace(path)
    picture = next(b.image for b in convert.analyze(path).blocks if b.kind == "image")
    pix = pymupdf.Pixmap(picture)
    middle = pix.pixel(pix.width // 2, pix.height // 2)[:3]
    assert preview == (200, 200, 200), preview
    assert all(abs(v - 200) <= 8 for v in middle), middle


def test_preview_illustration_fits_its_page():
    """Vista previa del EPUB (MuPDF): no entiende max-height, y una ilustración más alta que la página pasaba
    entera a la siguiente, dejando la primera en blanco con un borde de la imagen abajo (Eminence 7, pág. 23).
    Con fit, la ilustración cabe en la primera página del dispositivo; sin fit, el EPUB no cambia."""
    book = convert.Book("Libro", "", jpeg(40, 60), [convert.Block("image", 1, image=jpeg(831, 1239))], [])
    for size in ((420, 560), (300, 560), (560, 750)):
        out = TMP / f"vista-{size[0]}.epub"
        convert.write_epub(book, [], out, contents=False, fit=size)
        with pymupdf.open(out) as epub:
            epub.layout(width=size[0], height=size[1], fontsize=11)
            pages = epub.chapter_page_count(1)
            box = pymupdf.Rect(epub.load_page((1, 0)).get_image_info()[0]["bbox"])
        assert pages == 1 and box in pymupdf.Rect(0, 0, *size), (size, pages, box)
    convert.write_epub(book, [], TMP / "sin-fit.epub", contents=False)
    with zipfile.ZipFile(TMP / "sin-fit.epub") as z:
        assert "style=" not in z.read("OEBPS/sec001.xhtml").decode()


def test_shrink_makes_big_images_lighter():
    big = jpeg(2000, 3000)
    book = convert.Book("Libro", "", big, [convert.Block("heading", 1, "Cap 1"),
                                            convert.Block("image", 1, image=big)], [0])
    out = TMP / "reducido.epub"
    convert.write_epub(book, [(0, "Cap 1")], out, shrink=True)
    with zipfile.ZipFile(out) as z:
        pictures = [z.read(n) for n in z.namelist() if n.startswith("OEBPS/img/") or n == "OEBPS/cover.jpg"]
    assert len(pictures) == 2, len(pictures)
    for data in pictures:
        pix = pymupdf.Pixmap(data)
        assert max(pix.width, pix.height) == convert.SHRINK, (pix.width, pix.height)
        assert len(data) < len(big) and data[:3] == b"\xff\xd8\xff"
    small = jpeg(300, 400)
    assert convert._shrink(small) == small  # bajo el límite y sin nada que ganar: la original tal cual


def test_load_cover_converts_png_to_jpeg():
    path = TMP / "portada.png"
    pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 60), True).save(path)
    data = convert.load_cover(path)
    assert data[:3] == b"\xff\xd8\xff", data[:4]
    (TMP / "portada.jpg").write_bytes(jpeg(40, 60))
    assert convert.load_cover(TMP / "portada.jpg") == (TMP / "portada.jpg").read_bytes()
    try:
        convert.load_cover(TMP / "no-existe.png")
    except ValueError:
        pass
    else:
        raise AssertionError("debía avisar de la imagen que falta")


def test_wide_illustration_split_or_rotated():
    wide = two_color(400, 200)
    assert convert.is_wide(wide) and not convert.is_wide(jpeg(200, 300))
    for layout in ("split", "rotate"):
        book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Cap 1"),
                                               convert.Block("image", 1, image=wide, layout=layout)], [0])
        out = TMP / f"doble-{layout}.epub"
        convert.write_epub(book, [(0, "Cap 1")], out)
        with zipfile.ZipFile(out) as z:
            section = z.read("OEBPS/sec001.xhtml").decode()
            srcs = re.findall(r'<img src="([^"]+)"', section)
            pixes = [pymupdf.Pixmap(z.read("OEBPS/" + s)) for s in srcs]
        if layout == "split":
            assert [(p.width, p.height) for p in pixes] == [(200, 200), (200, 200)], srcs
            assert pixes[0].pixel(100, 100)[2] > 200 and pixes[1].pixel(100, 100)[0] > 200  # derecha (azul) primero
        else:
            assert [(p.width, p.height) for p in pixes] == [(200, 400)], srcs
            assert pixes[0].pixel(100, 50)[0] > 200  # girada a la derecha: la mitad izquierda queda arriba


def test_drawn_separators_are_icons_by_default():
    """Los adornos dibujados salen como icono del color del texto («Icono del original»): con «Original del PDF» de
    antes (revisiones y ajustes guardados) salían como imagen con su fondo blanco, también en modo oscuro. La imagen tal
    cual sigue en «Imagen del original»; un separador de texto («※ ・ ※») queda igual."""
    from lnc.ventana import app
    ornament = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 30), False)
    ornament.clear_with(255)
    ornament.set_rect(pymupdf.IRect(20, 5, 40, 25), (0, 0, 0))
    drawn = convert.Block("break", 1, "", image=ornament.tobytes("png"))
    written = convert.Block("break", 1, "※ ・ ※")
    old = [convert._separator(b, 0, "Clásico", "Original del PDF", {}) for b in (drawn, written)]
    image = convert._separator(drawn, 0, "Clásico", "Imagen del original", {})
    assert "<svg" in old[0] and "<img" not in old[0], old
    assert old[1] == '<p class="brk">※ ・ ※</p>', old
    assert "<img" in image, image
    assert app.EPUB_DEFAULTS["separator"] == "Icono del original"
    assert "Original del PDF" not in convert.SEPARATOR_CHOICES and "Imagen del original" in convert.SEPARATOR_CHOICES
    assert app._write_options({"separator": "Original del PDF"})["separator"] == "Icono del original"


def test_gray_illustrations_keep_color_cover():
    color = jpeg(200, 300)
    book = convert.Book("Libro", "", color, [convert.Block("heading", 1, "Cap 1"),
                                             convert.Block("image", 1, image=color)], [0])
    out = TMP / "gris.epub"
    convert.write_epub(book, [(0, "Cap 1")], out, gray=True)
    with zipfile.ZipFile(out) as z:
        art = pymupdf.Pixmap(z.read(next(n for n in z.namelist() if n.startswith("OEBPS/img/"))))
        cover = pymupdf.Pixmap(z.read("OEBPS/cover.jpg"))
    assert (art.n, cover.n) == (1, 3), (art.n, cover.n)


def test_gray_stretches_contrast():
    """En tinta una ilustración escaneada sale lavada (grises 60–200): el gris la estira hasta casi negro y blanco.
    Con transparencia sigue en PNG con su alfa."""
    import io
    from PIL import Image
    washed = Image.linear_gradient("L").resize((64, 64)).point(lambda v: 60 + v * 140 // 255)
    data = io.BytesIO()
    washed.save(data, "PNG")
    low, high = Image.open(io.BytesIO(convert._gray(data.getvalue()))).getextrema()
    clear = io.BytesIO()
    Image.new("RGBA", (20, 20), (200, 100, 50, 0)).save(clear, "PNG")
    out = convert._gray(clear.getvalue())
    assert low < 10 and high > 245, (low, high)
    assert out[:4] == b"\x89PNG" and Image.open(io.BytesIO(out)).mode == "LA", out[:4]


def test_duplicate_images_and_trim():
    art = two_color(300, 400)
    other = jpeg(300, 400)
    book = convert.Book("Libro", "", art, [convert.Block("image", 1, image=other), convert.Block("image", 2, image=art),
                                           convert.Block("image", 3, image=other)], [])
    assert convert.duplicate_images(book) == [1, 2]  # la portada otra vez y la repetida
    pix = painted(400, 500, (255, 255, 255), (40, 50, 360, 450, (30, 90, 160)))
    trimmed = pymupdf.Pixmap(convert._trim(pix.tobytes("jpg", jpg_quality=95)))
    assert abs(trimmed.width - 320) <= 4 and abs(trimmed.height - 400) <= 4, (trimmed.width, trimmed.height)
    assert convert._trim(other) == other  # sin margen blanco no cambia


def test_image_decompression_bomb_protection():
    """Imágenes gigantes (bomba de descompresión 20000x20000) son manejadas sin reventar
    por DecompressionBombError y sin decodificar toda la imagen en memoria."""
    import struct
    import zlib
    import time
    from lnc.motor import faithful
    def make_bomb_png(w, h):
        ch = lambda t, d: struct.pack(">I", len(d)) + t + d + struct.pack(">I", zlib.crc32(t + d))
        co = zlib.compressobj(9)
        row = b"\0" * (1 + (w + 7) // 8)
        return b"\x89PNG\r\n\x1a\n" + ch(b"IHDR", struct.pack(">IIBBBBB", w, h, 1, 0, 0, 0, 0)) + ch(b"IDAT", b"".join(co.compress(row) for _ in range(h)) + co.flush()) + ch(b"IEND", b"")
    bomb = make_bomb_png(20000, 20000)
    t0 = time.perf_counter()
    assert convert.is_wide(bomb) is False
    assert time.perf_counter() - t0 < 0.2, "is_wide tardó demasiado con la imagen bomba"
    assert convert._fit_style(bomb, (600, 800)) == ""
    assert faithful._turned(bomb) == b""
