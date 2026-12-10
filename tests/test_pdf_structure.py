import html
import re
import xml.etree.ElementTree as ET
import zipfile
import pymupdf
import lnc
from lnc.motor import convert

from tests.helpers import (
    FOOTER,
    HEADER,
    add_page,
    chapter_page,
    epub_file,
    epub_text,
    framed_pdf,
    jpeg,
    line,
    make_novel,
    painted,
    plain,
    styled_book,
    visible_window,
)

TMP = None


def _save_layout(doc, name):
    path = TMP / f"{name}.pdf"
    doc.save(path)
    doc.close()
    return convert.analyze(path)


def _two_column_book(name, spanning=()):
    doc = pymupdf.open()
    content = [(x, y + offset, line(f"{side} {i:02d} ", 32), 11, "cour")
               for i, y in enumerate(range(145, 682, 28))
               for x, side, offset in ((65, "Izquierda", 0), (330, "Derecha", 2 if i % 2 else 7))]
    add_page(doc, 1, [*spanning, *content])
    add_page(doc, 2, [(65, 110, "Termina el libro con este parrafo.", 11, "cour")])
    return _save_layout(doc, name)


def test_pdf_reads_left_column_before_right():
    book = _two_column_book("dos-columnas")
    text = " ".join(plain(b.html) for b in book.blocks if b.page == 1)
    assert re.findall(r"(Izquierda|Derecha) \d+", text) == ["Izquierda"] * 20 + ["Derecha"] * 20, text


def test_pdf_keeps_spanning_title_above_both_columns():
    title = "El titulo abarca las dos columnas"
    footer = "Esta linea queda debajo de ambas columnas."
    book = _two_column_book("titulo-a-lo-ancho", [(143, 106, title, 19, "cobo"), (72, 730, footer, 11, "cour")])
    blocks = [b for b in book.blocks if b.page == 1]
    text = " ".join(plain(b.html) for b in blocks)
    assert blocks[0].kind == "heading" and text.startswith(title) and text.endswith(footer), text
    assert text.index("Izquierda 19") < text.index("Derecha 00"), text


def test_pdf_column_of_short_entries_keeps_each_entry_apart():
    """Farming Life 2: entre fichas hay más aire que entre líneas y se repite más; no debe ser el interlineado."""
    doc = pymupdf.open()
    content = []
    for x, side, offset in ((60, "L", 0), (320, "R", 3)):
        y = 110
        for g in range(7):
            content.append((x, y + offset, f"Raza {side}{g}", 10, "cour"))
            y += 20
            for e in range(2):
                content.append((x, y + offset, f"[Nombre {side}{g}{e}]", 10, "cour"))
                content.append((x, y + 14 + offset, line(f"Descripcion {side}{g}{e} que llena.", 36)[:-1] + ".", 10, "cour"))
                y += 34
    add_page(doc, 1, content)
    add_page(doc, 2, [(65, 110, "Termina el libro con este parrafo.", 11, "cour")])
    book = _save_layout(doc, "fichas-en-columnas")
    texts = [plain(b.html) for b in book.blocks if b.page == 1]
    names = [t for t in texts if t.startswith("[Nombre")]
    assert len(names) == 28 and not any(re.search(r"\. \[Nombre", t) for t in texts), texts



def test_pdf_table_in_right_column_stays_in_that_column():
    """Una tabla de la columna derecha sale entre sus líneas, no a media columna izquierda."""
    doc = pymupdf.open()
    content = [(65, y, line(f"Izquierda {i:02d} ", 32), 11, "cour") for i, y in enumerate(range(145, 682, 28))]
    content += [(330, y + 2, line(f"Derecha {i:02d} ", 32), 11, "cour")
                for i, y in enumerate(range(145, 682, 28)) if not 260 < y < 400]
    content += [(338 + j * 100, 298 + i * 25, text, 11, "helv")
                for i, row in enumerate((("Oro", "3"), ("Plata", "5"), ("Cobre", "9"))) for j, text in enumerate(row)]
    page = add_page(doc, 1, content)
    _grid(page, [330, 430, 530], [280, 305, 330, 355])
    add_page(doc, 2, [(65, 110, "Termina el libro con este parrafo.", 11, "cour")])
    book = _save_layout(doc, "tabla-en-columna-derecha")
    order = [("tabla",) if b.align.startswith("table") else tuple(re.findall(r"(?:Izquierda|Derecha) \d+", plain(b.html)))
             for b in book.blocks if b.page == 1]
    flat = [x for item in order for x in item]
    assert flat.index("tabla") == flat.index("Derecha 04") + 1 and "Izquierda 19" in flat[:flat.index("tabla")], flat


def test_pdf_column_pages_stay_out_of_the_book_profile():
    """Las dos columnas intercalan sus líneas: su margen y su interlineado no son los del libro."""
    from lnc.motor.convert import pdf_input

    seen, real = [], pdf_input._document_profile

    def spy(pages, body, inside_pages, skipped):
        seen.append(set(skipped))
        return real(pages, body, inside_pages, skipped)

    pdf_input._document_profile = spy
    try:
        _two_column_book("dos-columnas-perfil")
    finally:
        pdf_input._document_profile = real
    assert seen and 0 in seen[0], seen

def _grid(page, xs, ys):
    for x in xs:
        page.draw_line((x, ys[0]), (x, ys[-1]))
    for y in ys:
        page.draw_line((xs[0], y), (xs[-1], y))


def test_pdf_grid_uses_native_table_with_formatted_cells():
    doc = pymupdf.open()
    page = add_page(doc, 1, [
        (80, 160, "Nombre", 11, "hebo"), (207, 160, "Raza", 11, "hebo"), (334, 160, "Nivel", 11, "hebo"),
        (80, 185, "Ana | Luz", 11, "helv"), (207, 185, "Humana", 11, "heit"), (334, 185, "3", 11, "helv"),
        (80, 210, "Sol", 11, "helv"), (207, 210, "Elfo", 11, "helv"), (334, 210, "7", 11, "helv"),
    ])
    _grid(page, [72, 199, 326, 453], [141, 166, 191, 216])
    book = _save_layout(doc, "tabla-con-malla")
    assert [(b.kind, b.align, b.html) for b in book.blocks if b.align.startswith("table")] == [
        ("p", "table-head", "<b>Nombre</b> | <b>Raza</b> | <b>Nivel</b>"),
        ("p", "table", "Ana &#124; Luz | <i>Humana</i> | 3"),
        ("p", "table", "Sol | Elfo | 7"),
    ]
    assert sum("Ana" in b.html for b in book.blocks) == 1
    out = TMP / "tabla-con-malla.epub"
    convert.write_epub(book, [(0, "Tabla")], out)
    text = epub_text(out)
    assert text.count("<table") == 1 and "<th" in text and "Ana &#124; Luz" in text, text


def test_pdf_single_cell_stays_a_frame():
    doc = pymupdf.open()
    page = add_page(doc, 1, [(82, 170, "Aviso del sistema.", 11, "cour")])
    page.draw_rect((72, 150, 440, 190))
    book = _save_layout(doc, "recuadro-una-celda")
    assert [b.align for b in book.blocks if "Aviso" in b.html] == ["frame"]
    assert not any(b.align.startswith("table") for b in book.blocks)


def test_pdf_table_continues_on_next_page_without_repeating_header():
    doc = pymupdf.open()
    for number, top, names in ((1, 730, ("Ana", "Luis")), (2, 58, ("Sol", "Paz"))):
        x = 72 + number - 1
        page = add_page(doc, number, [(x + 8, top + 17, "Nombre", 11, "hebo"),
                                     (x + 135, top + 17, "Nivel", 11, "hebo"),
                                     *[(col, top + 42 + i * 25, text, 11, "helv")
                                       for i, name in enumerate(names) for col, text in ((x + 8, name), (x + 135, "4"))]])
        _grid(page, [x, x + 127, x + 254], [top + i * 25 for i in range(4)])
    book = _save_layout(doc, "tabla-entre-paginas")
    assert [(b.page, b.align, plain(b.html)) for b in book.blocks if b.align.startswith("table")] == [
        (1, "table-head", "Nombre | Nivel"), (1, "table", "Ana | 4"), (1, "table", "Luis | 4"),
        (2, "table", "Sol | 4"), (2, "table", "Paz | 4"),
    ]


def test_pdf_detects_a_grid_of_colored_cells():
    doc = pymupdf.open()
    page = add_page(doc, 1, [])
    for i, row in enumerate((("Zona", "Clima"), ("Norte", "Frio"), ("Sur", "Calido"))):
        for j, text in enumerate(row):
            x, y = 72 + j * 120, 140 + i * 25
            color = (0.8, 0.8, 0.8) if i == 0 else (0.9, 0.9, 0.9)
            page.draw_rect((x, y, x + 120, y + 25), color=None, fill=color)
            page.insert_text((x + 8, y + 18), text, fontsize=11)
    book = _save_layout(doc, "tabla-con-fondos")
    from lnc.motor.convert.markup import BORDER_PRESETS, table_align

    tables = [b for b in book.blocks if b.align.startswith("table")]
    assert [b.html for b in tables] == ["Zona | Clima", "Norte | Frio", "Sur | Calido"]
    assert tables[0].align == table_align(True, (*BORDER_PRESETS["Ninguno"], "fondos-cccccc-cccccc"))



def test_pdf_shaded_totals_row_is_not_a_header():
    """Si la primera fila no tiene fondo y las demás sí (fila de totales), la tabla no tiene cabecera."""
    doc = pymupdf.open()
    page = add_page(doc, 1, [])
    page.draw_rect((72, 165, 312, 190), color=None, fill=(0.85, 0.85, 0.85))
    for i, row in enumerate((("Oro y plata", "8"), ("Total", "8"))):
        for j, text in enumerate(row):
            page.insert_text((80 + j * 120, 158 + i * 25), text, fontsize=11)
    _grid(page, [72, 192, 312], [140, 165, 190])
    book = _save_layout(doc, "tabla-fila-de-totales")
    tables = [b for b in book.blocks if b.align.startswith("table")]
    assert [b.html for b in tables] == ["Oro y plata | 8", "Total | 8"], tables
    assert not tables[0].align.startswith("table-head"), tables[0].align

def test_pdf_borderless_table_between_prose_paragraphs():
    from lnc.motor.convert.markup import BORDER_PRESETS, TABLE_NEW, table_align

    doc = pymupdf.open()
    add_page(doc, 1, [(72, 115, line("Antes, el viajero escribio un inventario ", 60) + ".", 11, "cour"),
                      *[(x, 170 + 20 * i, text, 11, "cour")
                        for i, name in enumerate(("Madera", "Piedra", "Acero", "Crin"))
                        for x, text in ((75 + i % 2 * 2, name), (245 - i % 2, str(i + 1)))],
                      (72, 285, line("Despues, el viajero siguio su camino ", 60) + ".", 11, "cour")])
    book = _save_layout(doc, "tabla-sin-bordes")
    rows = [b for b in book.blocks if b.align.startswith("table")]
    assert [b.html for b in rows] == ["Madera | 1", "Piedra | 2", "Acero | 3", "Crin | 4"]
    borders = BORDER_PRESETS["Ninguno"]
    assert [b.align for b in rows] == [table_align(options=(*borders, TABLE_NEW))] + [table_align(options=borders)] * 3
    first, last = book.blocks.index(rows[0]), book.blocks.index(rows[-1])
    assert book.blocks[first - 1].html.startswith("Antes,") and book.blocks[last + 1].html.startswith("Despues,")


def test_pdf_index_with_aligned_page_numbers_stays_an_index():
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Contenido", 20, "hebo"),
                      *[(x, 160 + 20 * i, text, 11, "cour") for i in range(4)
                        for x, text in ((90, f"Capitulo {i + 1}"), (390, str(15 + 10 * i)))]])
    add_page(doc, 2, [(72, 120, "Capitulo 1", 20, "hebo"), (72, 155, "Aqui empieza la historia.", 11, "cour")])
    book = _save_layout(doc, "indice-alineado")
    assert not any(b.page == 1 or b.align.startswith("table") for b in book.blocks)
    assert any(page == 1 for page, _, _ in book.skipped)


def test_pdf_large_gaps_in_two_prose_paragraphs_do_not_make_a_table():
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 120, line("La historia comienza al pie de la montana ", 60) + ".", 11, "cour"),
                      (72, 175, line("El viajero se alejo de la aldea sin despedirse", 32), 11, "cour"),
                      (330, 175, "porque estaba a punto de anochecer.", 11, "cour"),
                      (72, 225, line("El caballo siguio su camino por el bosque", 32), 11, "cour"),
                      (330, 225, "sin detenerse junto al rio.", 11, "cour")])
    book = _save_layout(doc, "huecos-en-prosa")
    text = " ".join(plain(b.html) for b in book.blocks)
    assert "porque estaba a punto de anochecer." in text and "sin detenerse junto al rio." in text
    assert not any(b.align.startswith("table") for b in book.blocks)


def test_analyze():
    book = convert.analyze(make_novel())
    texts = [plain(b.html) for b in book.blocks]
    everything = " ".join(texts)
    assert HEADER not in everything and FOOTER not in everything, everything
    titles = [plain(book.blocks[i].html) for i in book.candidates]
    assert titles == ["Capitulo 1: Inicio", "Capitulo 2: Final"], titles
    assert book.blocks[0].kind == "image" and book.blocks[0].image[:3] == b"\xff\xd8\xff"
    first = [t for t in texts if t.startswith("Primera linea")]
    assert len(first) == 1 and first[0].endswith("fin del primer parrafo."), texts
    assert any(b.kind == "break" for b in book.blocks)
    ella = [b.html for b in book.blocks if "Ella penso" in b.html]
    assert len(ella) == 1 and "<i>que era tarde.</i>" in ella[0], ella
    parte = [t for t in texts if t.startswith("Parte de mi")]
    assert len(parte) == 1 and parte[0].endswith("pagina siguiente sin problemas."), texts
    assert any("Tom &amp; Jerry &lt;3" in b.html for b in book.blocks)
    assert any(b.html == "Dijo <i>hola</i>, y se fue." for b in book.blocks), [b.html for b in book.blocks[-3:]]
    assert "Palabra separada." in texts, texts[-3:]
    assert any(t.endswith("con una palabra final.") for t in texts), texts[-2:]
    assert book.title == "novela" and book.cover[:3] == b"\xff\xd8\xff"


def test_chapter_title_in_header_band_is_not_its_running_header():
    """El encabezado de cada página repite el nombre del capítulo en pequeño; el título grande de la
    primera página, también en la franja de arriba, no se quita con él."""
    doc = pymupdf.open()
    for n in range(1, 5):
        rows = [(72, 30, "Capitulo 1: Inicio", 9, "helv")]
        rows += [(72, 85, "Capitulo 1: Inicio", 20, "hebo")] if n == 1 else []
        add_page(doc, n, rows + [(92, 140, f"Texto de la pagina {n}.", 11, "cour")])
    path = TMP / "titulo-en-franja.pdf"
    doc.save(path)
    book = convert.analyze(path)
    heads = [plain(b.html) for b in book.blocks if b.kind == "heading"]
    assert heads == ["Capitulo 1: Inicio"], [(b.kind, b.html) for b in book.blocks]


def test_soft_hyphen_at_line_end_joins_word():
    """Algunos PDF entregan el guion de partición como U+00AD: al final de línea une la palabra."""
    def span(text):
        return {"text": text, "flags": 0, "font": "Courier", "size": 11.0,
                "origin": (72.0, 100.0), "bbox": (72.0, 90.0, 72 + 6.6 * len(text), 102.0)}

    first = convert._row([span("una pala­")])
    second = convert._row([span("bra in­visible.")])
    assert convert._join(first.html, second.html) == "una palabra invisible."


def test_series_and_volume_from_file_name():
    cases = [
        ("Maryoku Cheat na Majo ni Narimashita - Volumen 01 [WP]", "", ("Maryoku Cheat na Majo ni Narimashita", "1")),
        ("Nageki no Bourei wa Intai Shitai - Volumen 1", "", ("Nageki no Bourei wa Intai Shitai", "1")),
        ("Volumen 1 World Project", "Am I Actually the Strongest?", ("Am I Actually the Strongest?", "1")),
        # en mayúsculas no casaba con «Kage no Jitsuryokusha ni Naritakute» de los otros tomos: dos series en el lector
        ("Volumen 7 World Project", "KAGE NO JITSURYOKUSHA NI NARITAKUTE!", ("Kage no Jitsuryokusha ni Naritakute", "7")),
        ("Volumen 2", "LA ESPADA DEL REY", ("La Espada del Rey", "2")),
        ("Mi Serie Vol. 2.5", "", ("Mi Serie", "2.5")),
        ("Otra serie - Tomo 3", "", ("Otra serie", "3")),
        ("Una novela suelta", "Una novela suelta", ("", "")),
        ("Volumen 3 [WP]", "Maryoku - Volumen 3", ("Maryoku", "3")),
    ]
    for stem, meta, expected in cases:
        assert convert._series_volume(stem, meta) == expected, (stem, convert._series_volume(stem, meta))


def test_analyze_unreadable_files_say_why_in_spanish():
    """Un PDF vacío, un texto renombrado, un PDF cortado (descarga a medias, decía «parece escaneado») y un zip que no
    es EPUB dicen la causa en español, sin el inglés de MuPDF o zipfile («Failed to open file… as type pdf»)."""
    import zipfile
    folder = TMP / "ilegibles"
    folder.mkdir(exist_ok=True)
    (folder / "vacio.pdf").write_bytes(b"")
    (folder / "texto.pdf").write_text("no soy un pdf", encoding="utf-8")
    (folder / "texto.epub").write_text("no soy un zip", encoding="utf-8")
    with zipfile.ZipFile(folder / "zip.epub", "w") as z:
        z.writestr("hola.txt", "hola")
    whole = pymupdf.open()
    for n in range(3):
        add_page(whole, n + 1, [(72, 100, f"Pagina {n} con texto", 11, "helv")])
    data = whole.tobytes(use_objstms=1, compression_effort=0)  # como uno real: las páginas, al final
    (folder / "mitad.pdf").write_bytes(data[: len(data) * 3 // 10])
    said = {}
    for name in ("vacio.pdf", "texto.pdf", "texto.epub", "zip.epub", "mitad.pdf"):
        try:
            convert.analyze(str(folder / name))
        except convert.BookError as e:
            said[name] = str(e)
    assert said == {"vacio.pdf": "No se pudo abrir el PDF: el archivo está vacío.",
                    "texto.pdf": "No se pudo abrir el PDF: no es un PDF o está dañado.",
                    "texto.epub": "No se pudo abrir el EPUB: no es un EPUB o está dañado.",
                    "zip.epub": "El EPUB está dañado: no se puede leer su lista de archivos.",
                    "mitad.pdf": "No se pudo abrir el PDF: está dañado o incompleto (¿una descarga a medias?)."}, said


def test_analyze_titles_volume_after_series():
    """Si el título del PDF no dice el volumen, el título del libro pasa a "Serie - Volumen N"."""
    path = TMP / "Mi Serie - Volumen 03 [WP].pdf"
    make_novel().replace(path)
    book = convert.analyze(path)
    assert (book.series, book.volume, book.title) == ("Mi Serie", "3", "Mi Serie - Volumen 3"), (
        book.series, book.volume, book.title)


def test_analyze_ignores_metadata_title_of_another_series():
    """Oukoku e Tsuzuku Michi 1: el título del PDF es «Amagi Brilliant Park Volumen 1», de la plantilla de otra
    serie, con el mismo número. Si no comparte ninguna palabra con la serie del archivo, manda la serie."""
    path = TMP / "Mi Serie - Volumen 01 [WP].pdf"
    with pymupdf.open(make_novel()) as doc:
        doc.set_metadata({"title": "Amagi Brilliant Park Volumen 1"})
        doc.save(path)
    assert convert.analyze(path).title == "Mi Serie - Volumen 1"


def test_novela_ligera_chapter_name_is_not_oversized():
    """El nombre del capítulo no pasa de 1,5 veces el texto normal; los nombres largos, menos aún."""
    css = convert.STYLES["Novela ligera"]
    h1 = float(re.search(r"h1 \{[^}]*font-size: ([\d.]+)em", css).group(1))
    name = float(re.search(r"h1 \.name \{[^}]*font-size: ([\d.]+)em", css).group(1))
    long_name = float(re.search(r"h1 \.name\.long \{[^}]*font-size: ([\d.]+)em", css).group(1))
    assert h1 * name <= 1.5 and h1 * long_name < h1 * name, (h1, name, long_name)
    long_title = "Capítulo 2: Una Mañana Impactante, ¡El Caso de Asesinato por Empalamiento!"
    assert 'class="name long"' in convert._chapter_heading(long_title)
    assert 'class="name"' in convert._chapter_heading("Capítulo 3: La Guarida")


def test_joined_title_rectangle_covers_the_name():
    """El recuadro del título unido ("» Capitulo 1 «" + nombre debajo) abarca también el nombre."""
    doc = pymupdf.open()
    chapter_page(doc, 1, [(230, 120, "» Capitulo 1 «", 20, "hebo"), (200, 140, "¡El regreso!", 12, "hebo")])
    path = TMP / "recuadro-unido.pdf"
    doc.save(path)
    book = convert.analyze(path)
    x0, y0, x1, y1 = book.blocks[book.candidates[0]].rect
    assert y0 < 120 and y1 > 140, book.blocks[book.candidates[0]].rect


def test_chapter_title_split_into_number_and_name():
    out = TMP / "titulo-partido.epub"
    convert.write_epub(styled_book(), [(0, "Capítulo 3: La Guarida"), (4, "Epílogo")], out)
    text = epub_text(out)
    assert '<h1 id="titulo"><span class="num">Capítulo 3</span> <span class="name">La Guarida</span></h1>' in text, text
    assert '<h1 id="titulo">Epílogo</h1>' in text  # sin número ni nombre: una sola línea
    assert "Capítulo 3: La Guarida" in epub_file(out, "OEBPS/nav.xhtml")  # el índice conserva el título entero


def test_scanned_pdf_is_rejected():
    doc = pymupdf.open()
    p = doc.new_page()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 10, 10), False)
    p.insert_image(p.rect, pixmap=pix)
    path = TMP / "escaneado.pdf"
    doc.save(path)
    try:
        convert.analyze(path)
    except ValueError as e:
        assert "OCR" in str(e)
    else:
        raise AssertionError("debía lanzar ValueError")


def test_pdf_without_novel_text_is_rejected():
    doc = pymupdf.open()
    add_page(doc, 1, [
        (72, 150, "Contenido", 20, "hebo"),
        (72, 190, "Capitulo 1: Inicio .......... 3", 11, "helv"),
    ])
    add_page(doc, 2, [(72, 150, "Contenido", 20, "hebo")])
    path = TMP / "solo-indice.pdf"
    doc.save(path)
    try:
        convert.analyze(path)
    except ValueError as e:
        assert "texto de la novela" in str(e), e
    else:
        raise AssertionError("debía lanzar ValueError: un EPUB sin texto no es válido")


def test_index_without_title_is_skipped():
    """Un índice sin título "Contenido" se reconoce por las líneas de puntos, aunque vayan en negrita."""
    doc = pymupdf.open()
    add_page(doc, 1, [
        (72, 100, "Capitulo 1: Inicio .......... 2", 13, "hebo"),
        (72, 130, "Capitulo 2: Final .......... 3", 13, "hebo"),
        (72, 160, "Epilogo .......... 4", 13, "hebo"),
    ])
    add_page(doc, 2, [
        (72, 100, "Capitulo 1: Inicio", 20, "helv"),
        (92, 140, line("Primera linea del parrafo", 57), 11, "cour"),
        (72, 154, line("Segunda linea del parrafo", 60), 11, "cour"),
        (72, 168, line("Tercera linea del parrafo", 60), 11, "cour"),
        (72, 182, "fin.", 11, "cour"),
    ])
    path = TMP / "indice-sin-titulo.pdf"
    doc.save(path)
    book = convert.analyze(path)
    titles = [plain(book.blocks[i].html) for i in book.candidates]
    assert titles == ["Capitulo 1: Inicio"], titles


def test_point_of_view_titles_under_chapter_are_subtitles_without_bookmarks():
    """Maryoku 6, sin marcadores: "El lado de Beretta" justo bajo "Capítulo 21: …" era otro capítulo y
    dejaba el 21 vacío. Es subtítulo, y también los demás "El lado de…" del libro."""
    doc = pymupdf.open()
    chapter_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"), (72, 140, "El lado de Beretta", 16, "helv")])
    chapter_page(doc, 2, [(72, 100, "El lado de Selene", 16, "helv")])
    chapter_page(doc, 3, [(72, 100, "Capitulo 2: Final", 20, "helv")])
    chapter_page(doc, 4, [(72, 100, "Palabras del autor", 20, "helv")])
    path = TMP / "el-lado-de.pdf"
    doc.save(path)
    book = convert.analyze(path)
    titles = [book.blocks[k].html for k in book.candidates]
    assert titles == ["Capitulo 1: Inicio", "Capitulo 2: Final", "Palabras del autor"], titles


def test_index_with_credit_line_and_dashed_leaders_is_skipped():
    """Índice con una línea de créditos encima del título y líneas "| Capítulo 1 | ---- Pág. 3"."""
    doc = pymupdf.open()
    add_page(doc, 1, [
        (200, 130, "Grupo Scan Team", 10, "hebo"),
        (200, 170, "Tabla De Contenido", 24, "helv"),
        (54, 210, "| Capitulo 1 | ------------------ Pág. 2", 16, "helv"),
        (54, 240, "| Capitulo 2 | ------------------ Pág. 3", 16, "helv"),
        (54, 270, "| Epilogo | -------------------- Pág. 4", 16, "helv"),
    ])
    chapter_page(doc, 2, [(72, 150, "Capitulo 1: Inicio", 20, "helv")])
    path = TMP / "indice-guiones.pdf"
    doc.save(path)
    book = convert.analyze(path)
    titles = [plain(book.blocks[i].html) for i in book.candidates]
    assert titles == ["Capitulo 1: Inicio"], titles


def test_chapter_label_joins_the_name_below():
    """"» Capitulo 1 «" con el nombre debajo en negrita (aunque no llegue a tamaño de título), o
    "«Capitulo 2»" con un nombre en dos líneas de otro tamaño: un solo capítulo, sin adornos."""
    doc = pymupdf.open()
    chapter_page(doc, 1, [(230, 120, "» Capitulo 1 «", 20, "hebo"),
                          (200, 140, "¡El regreso!", 12, "hebo")])
    chapter_page(doc, 2, [(230, 120, "«Capitulo 2»", 18, "hebo"),
                          (180, 145, "Un titulo largo", 14, "hebo"),
                          (190, 165, "en dos lineas", 14, "hebo")])
    path = TMP / "etiquetas.pdf"
    doc.save(path)
    book = convert.analyze(path)
    titles = [plain(book.blocks[i].html) for i in book.candidates]
    assert titles == ["Capitulo 1: ¡El regreso!", "Capitulo 2: Un titulo largo en dos lineas"], titles
    assert not any(plain(b.html) == "¡El regreso!" for b in book.blocks if b.kind == "p")


def test_small_label_joins_a_bigger_one_line_name():
    """Making Magic (EPUB de la propia app, reabierto): «Chapter 3» en 11 pt y el nombre debajo en una línea de
    16,5 pt, 27 pt más abajo. Con el nombre en dos líneas (13,8 pt, 23,5 pt) se unían; en una, no, y salían
    «Chapter 3» y el nombre como subtítulo: el hueco entre líneas base crece con la letra de la línea de abajo."""
    doc = pymupdf.open()
    chapter_page(doc, 1, [(172, 130, "Chapter 2", 11, "helv"), (116, 157.2, "A Strange Fruit a Day", 16.5, "hebo")])
    chapter_page(doc, 2, [(172, 130, "Chapter 3", 11, "helv"), (54, 153.5, "One Day, About Five Hundred", 13.8, "hebo"),
                          (166, 174.1, "Years into My Life", 13.8, "hebo")])
    doc.set_toc([[1, "Chapter 2: A Strange Fruit a Day", 1], [1, "Chapter 3: One Day, About Five Hundred Years into My Life", 2]])
    path = TMP / "etiqueta-nombre-mayor.pdf"
    doc.save(path)
    book = convert.analyze(path)
    heads = [(plain(b.html), k in book.candidates) for k, b in enumerate(book.blocks) if b.kind == "heading"]
    assert heads == [("Chapter 2: A Strange Fruit a Day", True),
                     ("Chapter 3: One Day, About Five Hundred Years into My Life", True)], heads


def test_front_matter_before_first_chapter_is_not_a_chapter():
    """Sin marcadores, la portadilla ("Mi Serie", "- Volumen 5 -") no cuenta como capítulo."""
    doc = pymupdf.open()
    add_page(doc, 1, [(150, 200, "Mi Serie", 30, "hebo"), (150, 400, "- Volumen 5 -", 30, "helv")])
    chapter_page(doc, 2, [(72, 150, "Capitulo 1: Inicio", 20, "helv")])
    path = TMP / "portadilla.pdf"
    doc.save(path)
    book = convert.analyze(path)
    headings = [(plain(b.html), k in book.candidates) for k, b in enumerate(book.blocks) if b.kind == "heading"]
    assert ("Capitulo 1: Inicio", True) in headings, headings
    assert all(not chosen for title, chosen in headings if title != "Capitulo 1: Inicio"), headings


def design_book():
    """Página 1: portada. Página 2: portadilla con logo y créditos. Página 3: capítulo.
    Página 4: agradecimiento con logo."""
    doc = pymupdf.open()
    cover = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 85), False)
    cover.clear_with(150)
    logo = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), False)
    logo.clear_with(70)
    add_page(doc, 1, [])
    doc[0].insert_image(doc[0].rect, pixmap=cover, keep_proportion=False)
    add_page(doc, 2, [(200, 500, "Volumen 6", 20, "helv"), (72, 760, "Autor", 9, "helv"),
                      (72, 772, "Fulano de Tal", 9, "hebo")])
    doc[1].insert_image(pymupdf.Rect(100, 250, 500, 450), pixmap=logo)  # ~16 % de la página
    chapter_page(doc, 3, [(72, 150, "Capitulo 1: Inicio", 20, "helv")])
    add_page(doc, 4, [(200, 500, "Gracias por leer", 20, "helv")])
    doc[3].insert_image(pymupdf.Rect(100, 250, 500, 450), pixmap=logo)
    path = TMP / "diseno.pdf"
    doc.save(path)
    return path


def test_design_page_before_first_chapter_is_kept_whole():
    """La portadilla con logo y créditos se conserva entera, como una imagen de la página."""
    book = convert.analyze(design_book())
    first = [(b.kind, b.keep) for b in book.blocks if b.page == 2]
    page = [b for b in book.blocks if b.page == 2 and b.kind == "image"]
    assert first == [("image", True)], first  # ni el logo suelto ni los textos por separado
    picture = pymupdf.Pixmap(page[0].image)
    assert abs(picture.height / picture.width - 842 / 595) < 0.02, (picture.width, picture.height)


def test_design_like_page_after_first_chapter_is_unchanged():
    """Después del primer capítulo no se toca: título como texto y el logo como descartado."""
    book = convert.analyze(design_book())
    last = [(b.kind, b.keep) for b in book.blocks if b.page == 4]
    assert ("heading", True) in last and ("image", False) in last, last


def test_outline_bookmarks_choose_chapters():
    """Si el PDF tiene marcadores, los de primer nivel mandan sobre los títulos detectados. Uno que solo marca
    ilustraciones, sin texto en la página («Insert», «Title Page» de Witch 1), no es capítulo: era una página vacía
    con su nombre antes de las ilustraciones."""
    doc = pymupdf.open(make_novel())
    doc.set_toc([[1, "Ilustraciones", 2], [1, "Capitulo 1: Inicio", 3], [2, "Seccion", 3]])
    path = TMP / "marcadores.pdf"
    doc.save(path)
    book = convert.analyze(path)
    titles = [plain(book.blocks[i].html) for i in book.candidates]
    # "Capitulo 2: Final" no tiene marcador, pero es un capítulo: se añade (hay PDF con marcadores incompletos)
    assert titles == ["Capitulo 1: Inicio", "Capitulo 2: Final"], titles
    assert book.blocks[0].kind == "image" and "Ilustraciones" not in [plain(b.html) for b in book.blocks]


def test_outline_bookmark_without_page_is_not_a_chapter():
    """Un marcador sin destino (página -1) no crea un capítulo falso al principio del libro."""
    doc = pymupdf.open(make_novel())
    doc.set_toc([[1, "Roto", -1], [1, "Capitulo 1: Inicio", 3]])
    path = TMP / "marcador-roto.pdf"
    doc.save(path)
    book = convert.analyze(path)
    titles = [plain(book.blocks[i].html) for i in book.candidates]
    assert "Roto" not in titles and titles[0] == "Capitulo 1: Inicio", titles


def test_illustration_under_text_is_kept():
    """Ilustración a página completa con el texto de la novela encima: se guarda el texto y la imagen
    incrustada original (sin el texto). Una imagen repetida en muchas páginas es un fondo y se ignora."""
    doc = pymupdf.open()
    art = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 85), False)
    art.clear_with(90)
    texture = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 30, 40), False)
    texture.clear_with(240)
    body = [(92, 150, line("Texto encima de la ilustracion", 57), 11, "cour"),
            (72, 164, line("que sigue en la segunda linea", 60), 11, "cour"),
            (72, 178, line("y en la tercera linea tambien", 60), 11, "cour"),
            (72, 192, line("y en la cuarta linea tambien", 60), 11, "cour"),
            (72, 206, "fin.", 11, "cour")]
    p = add_page(doc, 1, [(150, 110, "Capitulo 1: Inicio", 20, "helv")] + body)
    p.insert_image(p.rect, pixmap=texture, keep_proportion=False, overlay=False)
    xref = p.get_images()[0][0]
    p = add_page(doc, 2, body)
    p.insert_image(p.rect, pixmap=art, keep_proportion=False, overlay=False)  # ilustración bajo el texto
    for n in (3, 4):
        p = add_page(doc, n, body)
        p.insert_image(p.rect, xref=xref, keep_proportion=False, overlay=False)  # el mismo fondo en todas
    path = TMP / "ilustracion-bajo-texto.pdf"
    doc.save(path)
    book = convert.analyze(path)
    images = [b for b in book.blocks if b.kind == "image"]
    assert [b.page for b in images] == [2], [b.page for b in images]
    picture = pymupdf.Pixmap(images[0].image)
    assert (picture.width, picture.height) == (60, 85), (picture.width, picture.height)  # la original, no la página
    assert sum(1 for b in book.blocks if b.kind == "p" and b.page == 2) == 1
    # El texto de la página va antes: la imagen sale al acabar la página (Maryoku 5, página 47)
    kinds = [b.kind for b in book.blocks if b.page == 2]
    assert kinds == ["p", "image"], kinds


def test_indented_lowercase_line_continues_unfinished_paragraph():
    """Algunos PDF ponen en línea nueva y con sangría el final de una frase: si el párrafo anterior no
    terminó y la línea empieza en minúscula, es continuación. Tras un punto, es otro párrafo."""
    doc = pymupdf.open()
    add_page(doc, 1, [
        (72, 110, "Capitulo 1: Inicio", 20, "helv"),
        (92, 150, line("Primera linea del parrafo", 57), 11, "cour"),
        (72, 164, line("Asenti, liberando el aliento que habia estado", 60), 11, "cour"),
        (92, 178, "conteniendo la risa.", 11, "cour"),
        (92, 206, "Termina aqui.", 11, "cour"),
        (92, 220, "del mundo que faltaba.", 11, "cour"),
    ])
    add_page(doc, 2, [(92, 150, "Otra pagina.", 11, "cour")])
    path = TMP / "continuacion.pdf"
    doc.save(path)
    texts = [plain(b.html) for b in convert.analyze(path).blocks if b.kind == "p"]
    assert any(t.startswith("Primera linea") and t.endswith("conteniendo la risa.") for t in texts), texts
    assert "Termina aqui." in texts and "del mundo que faltaba." in texts, texts


def test_bold_line_with_paragraph_indent_is_not_a_subtitle():
    """Una línea en negrita algo más grande que el texto (×1,15) que empieza con la sangría del párrafo y no va
    centrada es texto destacado («Obtained Title: …» de The World's Strongest Witch), no un subtítulo; la misma
    línea pegada al margen («El lado de la bruja», Maryoku) sí lo es."""
    doc = pymupdf.open()
    text = [(92, 150, line("Un parrafo cualquiera del capitulo", 57), 11, "cour"), (72, 164, "fin uno.", 11, "cour")]
    after = [(92, 230, line("Otro parrafo despues de la linea", 57), 11, "cour"), (72, 244, "fin dos.", 11, "cour")]
    add_page(doc, 1, [(72, 110, "Capitulo 1: Inicio", 20, "helv")] + text + [(92, 196, "Titulo obtenido: Bruja", 12.6, "hebo")]
             + after)
    add_page(doc, 2, text + [(72, 196, "El lado de la bruja", 12.6, "hebo")] + after)
    path = TMP / "negrita-sangria.pdf"
    doc.save(path)
    heads = [(b.page, plain(b.html)) for b in convert.analyze(path).blocks if b.kind == "heading"]
    assert heads == [(1, "Capitulo 1: Inicio"), (2, "El lado de la bruja")], heads


def test_bookmarked_subtitles_at_body_size_are_headings():
    """Subtítulos del tamaño del texto ("El lado de la bruja") que el PDF marca como nivel 2:
    se reconocen como títulos por el marcador, sin ser capítulos."""
    doc = pymupdf.open()
    paragraph = [(92, 0, line("Primera linea del parrafo", 57), 11, "cour"),
                 (72, 14, line("Segunda linea del parrafo", 60), 11, "cour"),
                 (72, 28, "fin.", 11, "cour")]

    def at(y, lines):
        return [(x, y + dy, t, s, f) for x, dy, t, s, f in lines]

    add_page(doc, 1, [(72, 120, "Capitulo 1: Inicio", 20, "helv")] + at(160, paragraph))
    add_page(doc, 2, [(72, 120, "Capitulo 2: Final", 11, "cobo"),        # capítulo y subtítulo seguidos,
                      (72, 140, "El lado de la bruja", 11, "cobo")]      # mismo tamaño: no deben unirse
             + at(180, paragraph))
    add_page(doc, 3, [(72, 120, "Lado de Teto", 11, "cour")] + at(160, paragraph))  # ni siquiera negrita
    add_page(doc, 4, [(72, 120, "El lado del heredero", 11, "cobo"),     # subtítulo partido en dos líneas
                      (72, 140, "Sutherland Olvart", 11, "cobo")] + at(180, paragraph))
    doc.set_toc([[1, "Capitulo 1: Inicio", 1], [1, "Capitulo 2: Final", 2], [2, "El lado de la bruja", 2],
                 [2, "Lado de Teto", 3], [2, "El lado del heredero Sutherland Olvart", 4]])
    path = TMP / "subtitulos.pdf"
    doc.save(path)
    book = convert.analyze(path)
    headings = [(plain(b.html), k in book.candidates) for k, b in enumerate(book.blocks) if b.kind == "heading"]
    assert headings == [("Capitulo 1: Inicio", True), ("Capitulo 2: Final", True), ("El lado de la bruja", False),
                        ("Lado de Teto", False), ("El lado del heredero Sutherland Olvart", False)], headings


def test_distant_heading_lines_are_separate_titles():
    """Sin marcadores: capítulo y subtítulo seguidos, mismo tamaño pero separados en vertical, son dos títulos.
    Las líneas de un título partido van juntas y sí se unen."""
    doc = pymupdf.open()
    paragraph = [(92, 0, line("Primera linea del parrafo", 57), 11, "cour"),
                 (72, 14, line("Segunda linea del parrafo", 60), 11, "cour"),
                 (72, 28, "fin.", 11, "cour")]

    def at(y, lines):
        return [(x, y + dy, t, s, f) for x, dy, t, s, f in lines]

    add_page(doc, 1, [(180, 120, "Capitulo 1: Defendiendo", 16, "hebo"),
                      (72, 190, "El lado de la fortaleza", 16, "hebo")] + at(230, paragraph))
    add_page(doc, 2, [(150, 120, "Capitulo 2: Un titulo tan largo", 16, "hebo"),
                      (200, 140, "que ocupa dos lineas", 16, "hebo")] + at(180, paragraph))
    path = TMP / "titulos-separados.pdf"
    doc.save(path)
    headings = [plain(b.html) for b in convert.analyze(path).blocks if b.kind == "heading"]
    assert headings == ["Capitulo 1: Defendiendo", "El lado de la fortaleza",
                        "Capitulo 2: Un titulo tan largo que ocupa dos lineas"], headings


def test_body_size_subtitles_use_the_document_style():
    """Maryoku 8 enseña el estilo con marcadores; Maryoku 1 deja una historia extra sin marcar."""
    doc = pymupdf.open()
    for n, title in enumerate(("El lado de Beretta", "El lado de la bruja", "El lado de Selene",
                               "Historia extra: La aldea pionera"), 1):
        color = (0.2, 0.3, 0.6) if n < 4 else (0, 0, 0)
        page = doc.new_page()
        page.insert_text((72, 115), f"Capítulo {n}: El viaje", fontsize=20, fontname="hebo")
        page.insert_text((72, 140), title, fontsize=11, fontname="hebo", color=color)
        for y in (173, 188, 203):
            page.insert_text((72, y), line("Un párrafo sigue contando la historia de la aldea", 62),
                             fontsize=11, fontname="cour")
        if n == 3:
            page.insert_text((72, 218), "Una frase destacada", fontsize=11, fontname="hebo", color=color)
            page.insert_text((72, 233), line("El párrafo sigue en el mismo bloque de texto", 62),
                             fontsize=11, fontname="cour")
    doc.set_toc([[1, "Capítulo 1: El viaje", 1], [2, "El lado de Beretta", 1],
                 [1, "Capítulo 2: El viaje", 2], [2, "El lado de la bruja", 2],
                 [1, "Capítulo 3: El viaje", 3], [1, "Capítulo 4: El viaje", 4]])
    book = _save_layout(doc, "subtitulos-tipograficos")
    heads = [(plain(b.html), k in book.candidates) for k, b in enumerate(book.blocks) if b.kind == "heading"]
    assert heads == [
        ("Capítulo 1: El viaje", True), ("El lado de Beretta", False),
        ("Capítulo 2: El viaje", True), ("El lado de la bruja", False),
        ("Capítulo 3: El viaje", True), ("El lado de Selene", False),
        ("Capítulo 4: El viaje", True), ("Historia extra: La aldea pionera", False),
    ], heads


def test_loud_prose_and_framed_status_are_not_headings():
    """Mitsuha 7 destaca un estruendo; The World's Strongest Witch enmarca las ventanas de estado."""
    doc = pymupdf.open()
    page = add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "hebo"),
                             (72, 150, line("La roca caía con gran velocidad", 60), 11, "cour"),
                             (72, 180, "¡BOOOM!", 20, "hebo"),
                             (72, 210, line("La roca se partió contra el suelo", 60), 11, "cour"),
                             (72, 225, "Y la tierra tembló.", 11, "cour"),
                             (85, 280, "ESTADO", 20, "hebo"),
                             (85, 305, "Nivel actual: 2", 11, "cour"),
                             (72, 365, line("Después siguieron caminando hacia la aldea", 60), 11, "cour")])
    page.draw_rect(pymupdf.Rect(72, 250, 395, 320))
    page = add_page(doc, 2, [(85, 140, "Capitulo 2: Final", 20, "hebo"),
                             (72, 220, line("Ahora la historia continuaba por otro camino", 60), 11, "cour")])
    page.draw_rect(pymupdf.Rect(72, 110, 395, 160))
    book = _save_layout(doc, "estruendo-y-estado")
    assert [convert._plain(b) for b in book.blocks if b.kind == "heading"] == [
        "Capitulo 1: Inicio", "Capitulo 2: Final"]
    assert any(b.kind == "p" and "¡BOOOM!" in convert._plain(b) for b in book.blocks)
    assert any(b.kind == "p" and "ESTADO" in convert._plain(b) and b.align.startswith("frame")
               for b in book.blocks)


def test_multiline_bookmark_recovers_unreadable_small_caps_label():
    """Eminence 7 A5: el marcador da la etiqueta de versalitas que el PDF extrae con letras erróneas."""
    from lnc.motor.convert.pdf_ocr import FONT_DIR

    doc = pymupdf.open()
    page = doc.new_page()
    font = pymupdf.Font(fontfile=str(FONT_DIR / "liberation-400-normal.ttf"))
    writer = pymupdf.TextWriter(page.rect)
    corrupt = "CĵǙƘǵǼƯǈ 3"
    writer.append(((page.rect.width - font.text_length(corrupt, fontsize=11)) / 2, 85), corrupt, font, 11)
    writer.write_text(page)
    for y, text in ((108, "La guerra de"), (128, "sucesión")):
        x = (page.rect.width - pymupdf.get_text_length(text, fontname="hebo", fontsize=14)) / 2
        page.insert_text((x, y), text, fontsize=14, fontname="hebo")
    for y in (169, 184, 199):
        page.insert_text((72, y), line("La ciudad se extendía delante de nosotros", 62), fontsize=11, fontname="cour")
    doc.set_toc([[1, "Capítulo 3: La guerra de sucesión", 1]])
    book = _save_layout(doc, "titulo-versalitas-multilinea")
    heads = [convert._plain(b) for b in book.blocks if b.kind == "heading"]
    assert heads == ["Capítulo 3: La guerra de sucesión"], heads
    assert all(corrupt not in convert._plain(b) for b in book.blocks)


def test_image_title_uses_ocr_only_where_bookmark_is_missing():
    """Oukoku 3 tiene títulos rasterizados; el marcador de Mitsuha 7 evita leer su imagen de nuevo."""
    from tests.test_pdf_images import text_image

    doc = pymupdf.open()
    for n in (1, 2):
        page = doc.new_page()
        for y in (159, 174, 189):
            page.insert_text((72, y), line("La historia continúa después de la ilustración", 62),
                             fontsize=11, fontname="cour")
        pix, w, h = text_image(f"Capítulo {n} - El nuevo reino")
        x = (page.rect.width - w) / 2
        page.insert_image(pymupdf.Rect(x, 90, x + w, 90 + h), pixmap=pix)
    doc.set_toc([[1, "Capítulo 1: Texto del marcador", 1]])
    book = _save_layout(doc, "ocr-con-marcador-parcial")
    assert [convert._plain(book.blocks[k]) for k in book.candidates] == [
        "Capítulo 1: Texto del marcador", "Capítulo 2 - El nuevo reino"]


def test_contents_with_chapter_number_glued_to_prose_stays_out_of_chapters():
    """Eminence 7 A5 mezcla entradas del índice con extractos y conserva marcadores para los capítulos."""
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 115, "CHAPTER 5Was it a certain anime?", 18, "hebo"),
                      (72, 150, "CHAPTER 6Who was waiting there?", 18, "hebo")])
    add_page(doc, 2, [(72, 115, "Chapter 5: The war begins", 18, "hebo"),
                      (72, 155, line("The war had just begun in the old city", 60), 11, "cour"),
                      (72, 170, line("The noise filled the streets of the capital", 60), 11, "cour"),
                      (72, 185, "We walked on.", 11, "cour")])
    doc.set_toc([[1, "Chapter 5: The war begins", 2]])
    book = _save_layout(doc, "indice-pegado-a-prosa")
    heads = [convert._plain(b) for b in book.blocks if b.kind == "heading"]
    assert heads == ["Chapter 5: The war begins"], heads
    assert any("CHAPTER 5Was" in convert._plain(b) for b in book.blocks if b.kind == "p")


def test_heading_that_is_not_a_chapter_is_written_as_subtitle():
    """Un título que no es capítulo (p. ej. "El lado de la bruja") se ve como subtítulo, no como texto normal."""
    book = convert.analyze(make_novel())
    first = book.candidates[0]
    out = TMP / "subtitulo.epub"
    convert.write_epub(book, [(first, "Capitulo 1: Inicio")], out)
    with zipfile.ZipFile(out) as z:
        body = "".join(z.read(n).decode() for n in z.namelist() if re.fullmatch(r"OEBPS/sec\d+\.xhtml", n))
    assert re.search(r"<h2[^>]*>Capitulo 2: Final</h2>", body), re.findall(r"<[^>]+>Capitulo 2[^<]*<", body)


def test_epub_index_nests_subtitles_under_their_chapter():
    """En el índice del lector, los subtítulos salen como subentradas de su capítulo, con enlace a su sitio."""
    book = convert.analyze(make_novel())
    out = TMP / "indice.epub"
    convert.write_epub(book, [(book.candidates[0], "Capitulo 1: Inicio")], out)
    toc = [(level, title) for level, title, _ in pymupdf.open(out).get_toc()]
    assert toc == [(1, "Ilustraciones"), (1, "Capitulo 1: Inicio"), (2, "Capitulo 2: Final")], toc
    ns = {"n": "http://www.daisy.org/z3986/2005/ncx/"}
    with zipfile.ZipFile(out) as z:
        ncx = ET.fromstring(z.read("OEBPS/toc.ncx"))
        nav = z.read("OEBPS/nav.xhtml").decode()
        sections = {n: z.read(n).decode() for n in z.namelist() if re.fullmatch(r"OEBPS/sec\d+\.xhtml", n)}
    chapter = ncx.findall("n:navMap/n:navPoint", ns)[1]  # [0] es Inicio
    sub = chapter.findall("n:navPoint", ns)
    assert [p.find("n:navLabel/n:text", ns).text for p in sub] == ["Capitulo 2: Final"]
    orders = [int(p.get("playOrder")) for p in ncx.iter("{%s}navPoint" % ns["n"])]
    assert orders == list(range(1, len(orders) + 1)), orders  # correlativos, sin repetir
    target = sub[0].find("n:content", ns).get("src")
    page, anchor = target.split("#")
    assert f'id="{anchor}"' in sections["OEBPS/" + page], target  # el enlace lleva al subtítulo
    assert f'href="{target}"' in nav


def test_epub_titles_without_controls_tags_in_index_or_hidden_quotes():
    """Un carácter de control pegado en un título o en el texto no rompe el XML; un subtítulo en cursiva
    con nota sale en el índice como texto, con la nota como llamada en el <h2>; las comillas del título
    pasan por la limpieza tipográfica, también en <title>."""
    blocks = [convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Uno\x01 dos."),
              convert.Block("heading", 1, '<i>El</i> lado<span class="nota">Una nota.</span>'),
              convert.Block("p", 1, convert._inline("Tres\x0b cuatro."))]
    book = convert.Book("Libro\x08", "Autora\x02", b"", blocks, [0])
    out = TMP / "controles.epub"
    convert.write_epub(book, [(0, 'Capítulo 1: "Hola"\x07')], out, typography=True)
    with zipfile.ZipFile(out) as z:
        texts = {n: z.read(n).decode() for n in z.namelist() if n.endswith((".xhtml", ".opf", ".ncx"))}
    for name, text in texts.items():
        ET.fromstring(text.replace("<!DOCTYPE html>", ""))  # XML válido
        assert not convert.BAD_XML.search(text), name
    ns = {"n": "http://www.daisy.org/z3986/2005/ncx/"}
    labels = [t.text for t in ET.fromstring(texts["OEBPS/toc.ncx"]).iter("{%s}text" % ns["n"])]
    assert "El lado" in labels and all(t and "<" not in t for t in labels), labels
    assert '<a href="sec001.xhtml#t2">El lado</a>' in texts["OEBPS/nav.xhtml"], texts["OEBPS/nav.xhtml"]
    section = texts["OEBPS/sec001.xhtml"]
    assert re.search(r'<h2 id="t2"><i>El</i> lado<a class="nref"[^>]*>1</a></h2>', section), section
    assert "<title>Capítulo 1: «Hola»</title>" in section and "«Hola»" in texts["OEBPS/nav.xhtml"], section


def test_heading_keeps_its_rectangle_on_the_page():
    book = convert.analyze(make_novel())
    title = book.blocks[book.candidates[0]]  # "Capitulo 1: Inicio" en (72, 100), 20 pt
    x0, y0, x1, y1 = title.rect
    assert abs(x0 - 72) < 2 and y0 < 100 < y1 and x1 > 150, title.rect


def test_open_pdf_with_a_dangling_object_entry():
    """Re Zero 3 y Megami 3: la última entrada de la tabla de objetos apunta a la palabra «xref», no a un objeto.
    Mirar todos los objetos en busca de JPEG 2000 (open_pdf) daba «cannot find object» y el libro no abría."""
    objects = [b"<</Type/Catalog/Pages 2 0 R>>", b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
               b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 100 100]>>"]
    data, offsets = b"%PDF-1.5\r\n", []
    for n, body in enumerate(objects, 1):
        offsets.append(len(data))
        data += b"%d 0 obj\r\n%s\r\nendobj\r\n" % (n, body)
    xref = len(data)
    data += (b"xref\r\n0 5\r\n0000000000 65535 f\r\n" + b"".join(b"%010d 00000 n\r\n" % o for o in offsets)
             + b"%010d 00000 n\r\n" % xref  # el objeto 4 «está» donde empieza la tabla
             + b"trailer\r\n<</Size 5/Root 1 0 R>>\r\nstartxref\r\n%d\r\n%%%%EOF\r\n" % xref)
    path = TMP / "objeto-perdido.pdf"
    path.write_bytes(data)
    with convert.open_pdf(path) as doc:
        assert doc.page_count == 1


def test_name_variants_finds_names_written_two_ways():
    text = ["Vio a Greg-sama y luego a Greg sama.", "Dijo que Tino y Tiño eran la misma.", "Él vio el mar.",
            "Utilizó la llave.", "Utilizo la llave.", "Lo saludó Claire."]
    book = convert.Book("Libro", "", b"", [convert.Block("p", 1, t) for t in text], [])
    groups = [sorted(g) for g in convert.name_variants(book)]
    assert sorted(groups) == [["Greg sama", "Greg-sama"], ["Tino", "Tiño"]], groups


def test_link_sections_and_credits_page():
    blocks = [("heading", "Cap 1"), ("p", "Texto largo. " * 200), ("heading", "Agradecimientos"),
              ("p", "Síguenos en https://discord.gg/abc y en Patreon."), ("heading", "Cap 2"),
              ("p", "Mira mi Twitter, dijo. " + "Más texto. " * 300)]
    book = convert.Book("Mi libro", "Autora", b"", [convert.Block(k, 1, h) for k, h in blocks], [0, 2, 4],
                        series="Serie", volume="2", translator="Ana", publisher="Grupo")
    assert convert.link_sections(book) == [2]  # el capítulo 2 menciona Twitter, pero es largo
    out = TMP / "creditos.epub"
    convert.write_epub(book, [(0, "Cap 1"), (4, "Cap 2")], out, credits=True)
    credits = epub_file(out, "OEBPS/credits.xhtml")
    for line in (">Mi libro</h1>", "<b>Serie:</b> Serie, volumen 2", "<b>Autor:</b> Autora", "<b>Traducción:</b> Ana",  # noqa: F402 (tapa la ayuda line solo aquí)
                 "<b>Grupo:</b> Grupo", "Volumen 2<br/><small>[Novela ligera]</small>"):
        assert line in credits, credits
    opf = epub_file(out, "OEBPS/content.opf")
    assert opf.index('idref="cover"') < opf.index('idref="credits"') < opf.index('idref="contents"'), opf


def test_link_sections_ignores_words_containing_a_network_name():
    blocks = [("heading", "Cap 1"), ("p", "Sembró la discordia entre ellos."), ("heading", "Cap 2"),
              ("p", "Síguenos en Discord."), ("heading", "Agradecimiento a los Patreons"), ("p", "Gracias.")]
    book = convert.Book("Libro", "", b"", [convert.Block(k, 1, h) for k, h in blocks], [0, 2, 4])
    assert convert.link_sections(book) == [2, 4], convert.link_sections(book)  # «discordia» no es un enlace


def test_link_sections_takes_handles_and_empty_titles_before_the_ads():
    """Mitsuha 6 (Bell Traducciones): al final, «¡Gracias por Leer!» sin texto, enlaces y «@Dierch», «@Dierch90»
    como títulos. Salían como capítulos vacíos en el EPUB. Un correo o una arroba en el texto no cuentan."""
    blocks = [("heading", "Capítulo 1"), ("p", "Texto largo. " * 200), ("heading", "¡Gracias por Leer!"),
              ("heading", "¡Suscríbete a nuestro Patreon!"), ("heading", "patreon.com/Grupo"),
              ("p", "Traducción por:"), ("heading", "@Dierch"), ("heading", "@Dierch90"),
              ("heading", "Capítulo 2"), ("p", "Le escribió a ana@correo.es y a @ ella. " + "Más texto. " * 30)]
    book = convert.Book("Libro", "", b"", [convert.Block(k, 1, h) for k, h in blocks], [0, 2, 3, 4, 6, 7, 8])
    assert convert.link_sections(book) == [2, 3, 4, 6, 7], convert.link_sections(book)


def test_strange_grief_titles_bookmarks_and_patreon_page():
    """Strange Grief Wants to Retire (Astral Novel). Tomo 10: el marcador del prólogo apunta a la página en blanco
    de antes y el título salía dos veces; a doble espacio, «Capítulo Tres: La Batalla De Los» y «Dioses» (38 pt más
    abajo, letra de 18) eran dos títulos y el capítulo quedaba cortado. Tomo 2: «… De «Absolute» + «Shadow»» perdía
    el ». Tomo 3: la página de mecenas (nombres en 8 pt) avisaba de «Texto no incluido», ya en su ilustración."""
    doc = pymupdf.open()
    body = lambda y, n: [(85, y + 28 * j, line(f"Texto de la parte {n} linea {j}", 52), 12, "cour") for j in range(4)]
    add_page(doc, 1, [])  # en blanco: aquí apunta el marcador del prólogo
    add_page(doc, 2, [(85, 76, "Prologo: Divinidad", 18, "helv")] + body(130, 1))
    add_page(doc, 3, [(85, 76, "Capitulo Tres: La Batalla De Los", 18, "helv"), (85, 114, "Dioses", 18, "helv")]
             + body(160, 2))
    add_page(doc, 4, [(85, 76, "Capitulo Cuatro: El Regreso De «Absolute", 18, "helv"), (85, 98, "Shadow»", 18, "helv")]
             + body(160, 3))
    # Tomos 4 y 6: «Bonus Story:» con su nombre en la línea de abajo sigue siendo un solo título
    add_page(doc, 5, [(85, 76, "Bonus Story:", 18, "helv"), (85, 98, "La Coleccion de Reliquias", 18, "helv")]
             + body(160, 4))
    add_page(doc, 6, [(89, 107, "Especial Agradecimiento a los Patreons:", 26, "helv")]
             + [(57, 152 + 19 * j, name, 8, "helv") for j, name in enumerate(("Carlos Ivan", "Marco Alvarez", "Pedro"))])
    # Tomo 7: el marcador, solo «Bonus Story:», apunta a la ilustración de antes del título entero
    p = add_page(doc, 7, [])
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 85), False)
    pix.clear_with(180)
    p.insert_image(p.rect, pixmap=pix, keep_proportion=False)
    add_page(doc, 8, [(85, 60, "Bonus Story:", 18.6, "helv"), (85, 94, "La Columna de Consejos de Mil", 16, "helv"),
                      (85, 111, "Trucos - Parte 2", 16, "helv")] + body(160, 5))
    doc.set_toc([[1, "Prologo: Divinidad", 1], [1, "Capitulo Tres: La Batalla De Los Dioses", 3],
                 [1, "Capitulo Cuatro: El Regreso De «Absolute Shadow»", 4], [1, "Bonus Story: La Coleccion de Reliquias", 5],
                 [1, "Bonus Story:", 7]])
    path = TMP / "strange-grief.pdf"
    doc.save(path)
    book = convert.analyze(path)
    chapters = [html.unescape(book.blocks[k].html) for k in book.candidates]
    assert chapters == ["Prologo: Divinidad", "Capitulo Tres: La Batalla De Los Dioses",
                        "Capitulo Cuatro: El Regreso De «Absolute Shadow»", "Bonus Story: La Coleccion de Reliquias",
                        "Bonus Story: La Columna de Consejos de Mil Trucos - Parte 2"], chapters
    assert [b.kind for b in book.blocks if b.page == 6] == ["image"] and not book.skipped, (book.skipped, book.blocks[-1])
    assert [b.kind for b in book.blocks if b.page == 7] == ["image"], [b for b in book.blocks if b.page == 7]
    assert convert._series_volume("Strange Grief Wants to Retire - Volumen SS1 [Astral Novel]", "") == (
        "Strange Grief Wants to Retire", "")
    assert convert._typography("Uhm...Esta bien, y …Ya.") == "Uhm… Esta bien, y …Ya."  # 76 veces en el tomo 2


def test_group_credits_page_becomes_an_illustration():
    """Easygoing 1 (Bell T): la última página («¡Gracias por Leer!», Patreon, redes, «@Dierch», logos) salía como
    cuatro secciones de texto en «Quitar». La página entera de publicidad del grupo es una ilustración, que se
    conserva; en una página con texto de la novela, la publicidad sigue como texto para quitar."""
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"),
                      (72, 140, "La espada Excalibur brillaba.", 11, "cour"),
                      (72, 168, "Otro parrafo del capitulo.", 11, "cour")])
    add_page(doc, 2, [(72, 100, "y el capitulo termino.", 11, "cour"),
                      (72, 150, "Agradecimientos", 20, "helv"),
                      (72, 190, "Siguenos en https://discord.gg/grupo", 11, "cour")])
    add_page(doc, 3, [(72, 100, "Capitulo 2: Final", 20, "helv"),
                      (72, 140, "El final de la historia.", 11, "cour")])
    add_page(doc, 4, [(200, 100, "Gracias por Leer!", 20, "helv"), (200, 140, "Suscribete a nuestro Patreon!", 14, "helv"),
                      (200, 170, "patreon.com/Grupo", 14, "helv"), (200, 220, "@Dierch @Dierch90", 14, "helv")])
    # Mitsuha 1: el epílogo del autor, con un enlace, es prosa: sigue como texto aunque su sección sea corta
    add_page(doc, 5, [(72, 100, "Epilogo 1", 20, "helv")]
             + [(72, 140 + 14 * n, line(f"Hola, soy la autora y escribo la linea {n} del epilogo", 70), 11, "cour")
                for n in range(18)] + [(72, 420, "Mi blog: http://autora.blog/", 11, "cour")])
    path = TMP / "creditos-grupo.pdf"
    doc.save(path)
    book = convert.analyze(path)
    kinds = [(b.kind, b.page) for b in book.blocks]
    chapters = [convert._plain(book.blocks[k]) for k in book.candidates]
    assert [k for k in kinds if k[1] == 4] == [("image", 4)], kinds
    image = next(b for b in book.blocks if b.page == 4)
    assert image.keep and image.image[:3] == b"\xff\xd8\xff", image
    shown = pymupdf.Pixmap(image.image).width, pymupdf.Pixmap(image.image).height  # sin el pie ni el blanco
    assert shown[1] < shown[0] * 0.6, shown
    assert ("heading", 5) in kinds and ("image", 5) not in kinds, kinds
    assert chapters == ["Capitulo 1: Inicio", "Agradecimientos", "Capitulo 2: Final", "Epilogo 1"], chapters
    # como texto, se siguen proponiendo para quitar (el epílogo, por su enlace, como ya pasaba)
    assert [convert._plain(book.blocks[k]) for k in convert.link_sections(book)] == ["Agradecimientos", "Epilogo 1"]


def test_link_sections_takes_empty_titles_after_the_ads_at_the_end():
    """Easygoing 3-6 (Bell T): tras «@Dierch @Dierch90», «Ilustraciones por RicMo90» y el logo, sin texto, cierran el
    libro. Salía como capítulo vacío. Un capítulo con texto tras la publicidad se queda."""
    blocks = [("heading", "Capítulo 1"), ("p", "Texto largo. " * 200), ("heading", "@Dierch @Dierch90"),
              ("heading", "Ilustraciones por RicMo90"), ("image", "")]
    book = convert.Book("Libro", "", b"", [convert.Block(k, 1, h) for k, h in blocks], [0, 2, 3])
    assert convert.link_sections(book) == [2, 3], convert.link_sections(book)
    book.blocks.append(convert.Block("p", 1, "Un epílogo con texto. " * 20))
    assert convert.link_sections(book) == [2], convert.link_sections(book)


def test_point_of_view_names_are_subtitles_and_underscores_a_scene_break():
    """Easygoing Territory Defense (Bell T): «Capítulo 2: …» en 36 pt y, dentro, el nombre de quien narra («Van»,
    «Arte») en 20 pt negrita, tras una línea de guiones bajos que cambia de escena. Sin marcadores en el PDF, cada
    nombre salía como capítulo (hasta 41 en un tomo) y la línea «____» como párrafo, sin ningún separador."""
    doc = pymupdf.open()
    body = lambda y, n: [(106, y, line(f"Texto de la escena {n} que sigue", 50), 13, "cour"),
                         (78, y + 15, line(f"y continua la escena {n} hasta", 54), 13, "cour"),
                         (78, y + 30, f"el final {n}.", 13, "cour")]
    add_page(doc, 1, [(121, 90, "Capitulo 1: Inicio", 36, "helv"), (64, 205, "Panamera", 20, "hebo")]
             + body(260, 1) + body(320, 2) + [(71, 380, "_" * 50, 14, "cour"), (64, 420, "Van", 20, "hebo")]
             + body(460, 3) + body(520, 4))
    add_page(doc, 2, body(100, 5) + body(160, 6) + [(71, 220, "_" * 50, 14, "cour")] + body(260, 7) + body(320, 8))
    add_page(doc, 3, [(121, 90, "Capitulo 2: Final", 36, "helv"), (64, 205, "Arte", 20, "hebo")]
             + body(260, 9) + body(320, 10) + [(71, 380, "_" * 50, 14, "cour"), (64, 420, "Panamera", 20, "hebo")]
             + body(460, 11))
    path = TMP / "punto-de-vista.pdf"
    doc.save(path)
    book = convert.analyze(path)
    heads = [convert._plain(b) for b in book.blocks if b.kind == "heading"]
    chapters = [convert._plain(book.blocks[k]) for k in book.candidates]
    breaks = [b.page for b in book.blocks if b.kind == "break"]
    assert chapters == ["Capitulo 1: Inicio", "Capitulo 2: Final"], chapters
    assert heads == ["Capitulo 1: Inicio", "Panamera", "Van", "Capitulo 2: Final", "Arte", "Panamera"], heads
    assert breaks == [1, 2, 3] and not any("___" in b.html for b in book.blocks if b.kind == "p"), breaks
    # cada separador recuerda dónde está en su página: el editor lo recuadra en la vista del original (antes, nada)
    rects = [b.rect for b in book.blocks if b.kind == "break"]
    assert all(len(r) == 4 and 60 < r[0] < r[2] and 200 < r[1] < r[3] < 400 for r in rects), rects


def test_blank_line_in_short_dialogue_book_splits_paragraphs():
    """Kage 7 (World Project): diálogos de una línea, el paso entre párrafos (25 pt) sale más que el de línea
    (17 pt), y la escena cambia con una línea en blanco (50 pt). No es separador (las líneas en blanco nunca lo
    son), pero los párrafos de los dos lados quedan separados."""
    doc = pymupdf.open()
    for number in (1, 2, 3):
        lines, y = [(72, 100, "Capitulo 1: Inicio", 20, "helv")] if number == 1 else [], 130
        for n in range(9):
            if number == 2 and n == 5:
                y += 25  # la línea en blanco
            lines.append((92, y, f"“Sí, ya voy {number}{n}.”", 14, "cour"))
            lines.append((92, y + 25, f"“Bien, entonces {number}{n}.”", 14, "cour"))
            lines.append((92, y + 50, line(f"Ella lo miro {number}{n} y luego", 50), 14, "cour"))
            lines.append((72, y + 67, f"se marcho {number}{n}.", 14, "cour"))
            y += 92
            if y > 700:
                break
        add_page(doc, number, lines)
    path = TMP / "escena-en-blanco.pdf"
    doc.save(path)
    book = convert.analyze(path)
    breaks = [(k, b.page) for k, b in enumerate(book.blocks) if b.kind == "break"]
    assert breaks == [], breaks
    k = next(k for k, b in enumerate(book.blocks) if "Sí, ya voy 25" in b.html)
    assert book.blocks[k - 1].html.endswith("se marcho 24."), (book.blocks[k - 1].html, book.blocks[k].html)


def test_slightly_wider_gap_without_indent_splits_paragraphs():
    """Rendatsu no Kyoushitsu 2: sin sangría, las líneas de un párrafo van a 19 pt y los párrafos a 22. Un párrafo
    cuya última línea llega al margen se unía al siguiente: el corte pedía 1,3 veces el paso más común (22)."""
    doc = pymupdf.open()
    for number in (1, 2):
        lines, y = [(72, 100, "Capitulo 1: Inicio", 20, "helv")] if number == 1 else [], 130
        for n in range(9):
            lines.append((72, y, line(f"Parrafo {number}{n} que ocupa", 60), 11, "cour"))
            lines.append((72, y + 19, line(f"todo el ancho {number}{n}", 59) + ".", 11, "cour"))
            lines.append((72, y + 41, f"“Dialogo {number}{n}.”", 11, "cour"))
            y += 63
        add_page(doc, number, lines)
    path = TMP / "aire-entre-parrafos.pdf"
    doc.save(path)
    book = convert.analyze(path)
    texts = [b.html for b in book.blocks if b.kind == "p"]
    assert len(texts) == 36, texts[:4]
    assert texts[0].startswith("Parrafo 10") and texts[0].endswith("."), texts[0]
    assert texts[2].startswith("Parrafo 11"), texts[2]
    # Re Zero 3: líneas a 12,5 pt (pasos de 12 y 13 al redondear) y párrafos a 24: el párrafo sigue entero
    doc = pymupdf.open()
    lines, y = [(72, 100, "Capitulo 1: Inicio", 20, "helv")], 130.0
    for n in range(9):
        for k in range(4):
            lines.append((72, y, line(f"Linea {k} del parrafo {n}", 60) + ("." if k == 3 else ""), 11, "cour"))
            y += 12.4 if k % 2 else 12.6
        y += 24 - 12.4
    add_page(doc, 1, lines)
    path = TMP / "paso-medio.pdf"
    doc.save(path)
    texts = [b.html for b in convert.analyze(path).blocks if b.kind == "p" and b.html.startswith("Linea")]
    assert len(texts) == 9, [t[:30] for t in texts]


def test_protruding_dash_does_not_move_body_margins():
    """Una raya fuera de caja no convierte todas las líneas de prosa en líneas sangradas."""
    doc = pymupdf.open()
    first = line("La expedición siguió bajo la tormenta", 59) + "x"
    second = line("Nadie quiso mirar hacia atrás", 59) + "x"
    end = line("Solo se oía el viento", 50) + "."
    start = line("Al alba el camino volvió a abrirse", 59) + "."
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"),
                      (42, 140, line("-Volvamos antes de que anochezca", 70), 11, "cour"),
                      (72, 154, first, 11, "cour"), (72, 168, second, 11, "cour"),
                      (72, 182, end, 11, "cour"), (72, 196, start, 11, "cour")])
    path = TMP / "raya-fuera-de-caja.pdf"
    doc.save(path)
    paras = [b.html for b in convert.analyze(path).blocks if b.kind == "p"]
    assert any(p.endswith(f"{first} {second} {end}") for p in paras), paras
    assert start in paras, paras


def test_word_fit_splits_short_paragraph_and_joins_long_proper_name():
    """Al 85 % cabía «Otro»; al 75 % no cabía el nombre partido en dos spans."""
    doc = pymupdf.open()
    full = line("Primera línea hasta el borde", 59) + "x"
    end = line("Aquí termina el primer párrafo", 50) + "."
    wrap = line("Otro párrafo comienza con el nombre", 44) + "x"
    name, tail = "Constantino", line("politano y sus compañeros en el camino", 48) + "x"
    last = line("Siguieron juntos hasta la ciudad", 59) + "."
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"),
                      (72, 140, full, 11, "cour"), (72, 154, end, 11, "cour"),
                      (72, 168, wrap, 11, "cour"), (72, 182, name, 11, "coit"),
                      (72 + 6.6 * len(name), 182, tail, 11, "cour"), (72, 196, last, 11, "cour")])
    path = TMP / "ajuste-de-palabra.pdf"
    doc.save(path)
    paras = [convert._plain(b) for b in convert.analyze(path).blocks if b.kind == "p"]
    assert f"{full} {end}" in paras, paras
    assert f"{wrap} {name}{tail} {last}" in paras, paras


def test_dialogue_opens_paragraph_at_the_same_margin_and_spacing():
    """La raya, las comillas de apertura y el cierre de un diálogo marcan el cambio de voz."""
    doc = pymupdf.open()
    prose = line("Les contó lo que había pasado", 59) + "."
    dash = line("—Falta alguien en el campamento", 59) + "."
    quote = line("«Volveré antes que nadie», prometió al salir", 58) + ".»"
    after = line("Nadie volvió a saber de ella", 59) + "."
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"), (72, 140, prose, 11, "cour"),
                      (72, 154, "—", 11, "china-s"), (83, 154, dash[1:], 11, "cour"),
                      (72, 168, quote, 11, "cour"), (72, 182, after, 11, "cour")])
    path = TMP / "dialogo-sin-sangria.pdf"
    doc.save(path)
    paras = [b.html for b in convert.analyze(path).blocks if b.kind == "p"]
    assert [p for p in paras if p in (prose, dash, quote, after)] == [prose, dash, quote, after], paras


def test_horizontal_bar_after_a_full_line_opens_dialogue():
    """Re Zero 3: la raya «―» (U+2015) tras una pregunta que llena la línea abre otra intervención."""
    doc = pymupdf.open()
    first = line("―Querido huesped, querido huesped. Hay algo", 58) + "?"
    second = line("―Querido huesped. Se encuentra enfermo", 58) + "?"
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"),
                      (72, 140, "―", 11, "china-s"), (83, 140, first[1:], 11, "cour"),
                      (72, 154, "―", 11, "china-s"), (83, 154, second[1:], 11, "cour")])
    path = TMP / "raya-horizontal.pdf"
    doc.save(path)
    paras = [convert._plain(b) for b in convert.analyze(path).blocks if b.kind == "p"]
    assert [p for p in paras if p in (first, second)] == [first, second], paras



def test_question_after_closing_quote_opens_paragraph():
    """Tras cerrar un diálogo, «¿» y «¡» abren párrafo como una mayúscula aunque la línea llene el margen."""
    for mark in "¿¡":
        doc = pymupdf.open()
        quote = line("«Volveré antes que nadie», prometió al salir", 58) + ".»"
        ask = line(f"{mark}Quién se atrevería a seguirla después de eso", 58) + ("?" if mark == "¿" else "!")
        add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"),
                          (72, 140, quote, 11, "cour"), (72, 154, ask, 11, "cour")])
        path = TMP / f"pregunta-tras-dialogo-{ord(mark)}.pdf"
        doc.save(path)
        paras = [convert._plain(b) for b in convert.analyze(path).blocks if b.kind == "p"]
        assert [p for p in paras if p in (quote, ask)] == [quote, ask], paras

def test_wider_spacing_inside_a_letter_is_local():
    """Una carta intercalada a doble espacio conserva juntas sus líneas de 26,8 pt."""
    doc = pymupdf.open()
    prose = [line(f"Línea {i} del capítulo", 59) + "." for i in range(6)]
    letter = [line(f"Línea {i} de la carta", 59) + "." for i in range(4)]
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv")]
             + [(72, 140 + 13.4 * i, t, 11, "cour") for i, t in enumerate(prose)]
             + [(72, 245 + 26.8 * i, t, 11, "cour") for i, t in enumerate(letter)]
             + [(72, 365, "Guardó la carta.", 11, "cour")])
    path = TMP / "carta-doble-espacio.pdf"
    doc.save(path)
    paras = [b.html for b in convert.analyze(path).blocks if b.kind == "p"]
    assert " ".join(prose) in paras and " ".join(letter) in paras and "Guardó la carta." in paras, paras


def test_short_replies_do_not_set_the_right_margin_of_ragged_text():
    """Kage 6: texto sin justificar con réplicas cortas («─Ah...») que acaban en el mismo x. Ese x no es el margen
    derecho: la narración que sigue a cada réplica es otro párrafo."""
    doc = pymupdf.open()
    rows, y = [(72, 100, "Capitulo 1: Inicio", 20, "helv")], 140
    for n in range(4):
        reply = f"Ah{n}..."
        story = line(f"Cuando levanto la vista vio la mascara {n}", 50 + 3 * n) + "."
        rows += [(72, y, "─", 11, "china-s"), (83, y, reply, 11, "cour"), (72, y + 14, story, 11, "cour")]
        y += 28
    add_page(doc, 1, rows)
    path = TMP / "replicas-sin-justificar.pdf"
    doc.save(path)
    paras = [convert._plain(b) for b in convert.analyze(path).blocks if b.kind == "p"]
    stories = [line(f"Cuando levanto la vista vio la mascara {n}", 50 + 3 * n) + "." for n in range(4)]
    assert [p for p in paras if p in stories] == stories, paras


def test_page_of_short_paragraphs_keeps_the_book_line_step():
    """Re Zero 2: líneas a 17 pt y párrafos a 24. En una página de párrafos cortos el paso de 24 es el más
    frecuente; tomado como interlineado de la página, el corte subía a 31 pt y los párrafos se unían."""
    doc = pymupdf.open()
    rows, y = [(72, 100, "Capitulo 1: Inicio", 20, "helv")], 130
    for n in range(8):
        for k in range(4):
            rows.append((72, y, line(f"Prosa {n}{k} del capitulo", 60) + ("." if k == 3 else ""), 11, "cour"))
            y += 17
        y += 7
    add_page(doc, 1, rows)
    shorts = [line(f"Un mundo {n} que acaba en punto cerca del borde", 57) + "." for n in range(8)]
    rows, y = [], 130
    for n, t in enumerate(shorts):
        if n in (2, 5):  # dos párrafos de dos líneas: el paso de 17 también sale en la página
            rows.append((72, y, line(f"Parrafo largo {n} que sigue", 60), 11, "cour"))
            y += 17
        rows.append((72, y, t, 11, "cour"))
        y += 24
    add_page(doc, 2, rows)
    path = TMP / "pagina-de-parrafos-cortos.pdf"
    doc.save(path)
    paras = [b.html for b in convert.analyze(path).blocks if b.kind == "p"]
    wanted = [(line(f"Parrafo largo {n} que sigue", 60) + " " if n in (2, 5) else "") + t for n, t in enumerate(shorts)]
    assert [p for p in paras if p in wanted] == wanted, paras


def test_one_line_paragraphs_separated_by_air_stay_apart():
    """Re Zero 4: párrafos de una línea que no llegan al margen, con aire entre ellos. No son una carta a doble
    espacio: el aire los separa aunque la palabra siguiente no quepa al final."""
    doc = pymupdf.open()
    prose = [line(f"Linea {i} del parrafo de prosa", 59) for i in range(6)]
    shorts = [line(f"Frase {i} corta que acaba en punto", 52) + "." for i in range(4)]
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv")]
             + [(72, 140 + 13.4 * i, t, 11, "cour") for i, t in enumerate(prose)]
             + [(72, 245 + 20.7 * i, t, 11, "cour") for i, t in enumerate(shorts)])
    path = TMP / "parrafos-de-una-linea.pdf"
    doc.save(path)
    paras = [b.html for b in convert.analyze(path).blocks if b.kind == "p"]
    assert [p for p in paras if p in shorts] == shorts, paras


def test_only_whole_line_italics_signal_a_style_change():
    """En una línea que llega al margen, un cambio de cursiva por sí solo conserva el párrafo."""
    doc = pymupdf.open()
    prose = line("Leyó la nota y volvió al escritorio", 59) + "."
    letter = line("Recordarás todo lo que hablamos", 59) + "."
    inline = line("de la carta antes de seguir", 51) + "."
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"),
                      (72, 140, "Releyó ", 11, "cour"), (72 + 7 * 6.6, 140, "todo el " + inline, 11, "coit"),
                      (72, 154, prose, 11, "cour"), (72, 168, letter, 11, "coit"),
                      (72, 182, "Volvió a doblar la carta.", 11, "cour")])
    path = TMP / "cursiva-de-linea.pdf"
    doc.save(path)
    paras = [b.html for b in convert.analyze(path).blocks if b.kind == "p"]
    assert f"Releyó <i>todo el {inline}</i> {prose} <i>{letter}</i> Volvió a doblar la carta." in paras, paras


def test_page_break_uses_previous_room_and_margins_by_parity():
    """La página impar de una fila toma su margen de otra impar, no de la par enfrentada."""
    doc = pymupdf.open()
    full = line("El camino siguió junto al río", 59) + "x"
    end = line("Así acabó el día sin que nadie lo viera", 51).rstrip()
    first = line("Otro día abrió el camino de vuelta", 59) + "x"
    indent = line("De nuevo pasó frente a la aldea", 59) + "."
    dialogue = "—Vuelve aquí."
    add_page(doc, 1, [(50, 100, "Capitulo 1: Inicio", 20, "helv"), (50, 140, full, 11, "cour"),
                      (50, 154, full, 11, "cour"), (50, 168, end, 11, "cour")])
    add_page(doc, 2, [(110, 140, first, 11, "cour"), (110, 154, full, 11, "cour")])
    add_page(doc, 3, [(70, 140, indent, 11, "cour")])
    add_page(doc, 4, [(110, 140, dialogue, 11, "china-s")])
    path = TMP / "margenes-pares-e-impares.pdf"
    doc.save(path)
    paras = [(b.page, b.html) for b in convert.analyze(path).blocks if b.kind == "p"]
    assert paras == [(1, f"{full} {full} {end}"), (2, f"{first} {full}"), (3, indent), (4, dialogue)], paras


def test_mid_sentence_quotes_and_lowercase_keep_their_paragraph():
    """Strange Grief: «lo siento» no cierra la oración. Una acotación gana incluso con aire y sangría."""
    samples = (
        ('Sólo desearía que "lo siento"', 'fuera suficiente para compensarlo.'),
        ('Su líder (el maestro del clan de las Grieving Souls)', 'llegó al anochecer.'),
        ('Una cosa quedaba por hacer:', 'compensar todo el daño.'),
        ('"¡Eso es imposible!"', 'dijo sin cambiar de expresión.'),
    )
    doc = pymupdf.open()
    for i, (start, end) in enumerate(samples, 1):
        add_page(doc, i, [(72, 100, f"Capitulo {i}: Inicio", 20, "helv"),
                          (72, 140, start, 11, "cour"), (92, 171, end, 11, "coit")])
    path = TMP / "cierres-a-media-frase.pdf"
    doc.save(path)
    paras = [convert._plain(b) for b in convert.analyze(path).blocks if b.kind == "p"]
    assert all(any(f"{start} {end}" in p for p in paras) for start, end in samples), paras


def test_speech_tag_after_ellipsis_and_quote_joins_its_paragraph():
    """Kage 7: «“…ya no puedo ocultarlo…”» y debajo «dijo Nazono con voz resignada.»: los puntos suspensivos dentro de
    la comilla dejan la frase abierta, como la coma. Tras «."», no (test_dialogue_tag_after_quote_with_comma…)."""
    doc = pymupdf.open()
    page = add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv")])
    font = str(lnc.ROOT / "fonts" / "literata-400-normal.ttf")
    prose = "La arena cubrió el valle entero y nadie supo decir cuánto tiempo pasó hasta que volvió la calma."
    lines = [prose] * 4 + ["“Supongo que ya no puedo ocultarlo…”", "dijo Nazono con voz resignada.", prose]
    for n, text in enumerate(lines):
        page.insert_text((72, 140 + 15 * n), text, fontsize=11, fontname="lit", fontfile=font)
    path = TMP / "acotacion-tras-puntos.pdf"
    doc.save(path)
    paras = [convert._plain(b) for b in convert.analyze(path).blocks if b.kind == "p"]
    assert "“Supongo que ya no puedo ocultarlo…” dijo Nazono con voz resignada." in paras, paras


def test_quote_before_uppercase_continuation_at_the_margin():
    """Una palabra citada puede ir justo antes de un nombre propio en la misma frase."""
    doc = pymupdf.open()
    full = line("El maestro de la academia iba a llamar", 59) + "x"
    short = line("Necesitábamos un supuesto", 50) + ' "héroe"'
    end = "Constantinopolitano que se atreviera a entrar."
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"), (72, 140, full, 11, "cour"),
                      (72, 154, short, 11, "cour"), (72, 168, end, 11, "cour"), (72, 182, full, 11, "cour")])
    closed = line("«No se atrevería ni por todo el oro", 58) + ".»"
    lower = "murmuró sin darse cuenta."
    add_page(doc, 2, [(72, 100, "Capitulo 2: Final", 20, "helv"), (72, 140, closed, 11, "cour"),
                      (72, 154, lower, 11, "cour")])
    path = TMP / "comillas-antes-de-nombre.pdf"
    doc.save(path)
    paras = [convert._plain(b) for b in convert.analyze(path).blocks if b.kind == "p"]
    assert any(f"{short} {end}" in p for p in paras), paras
    assert f"{closed} {lower}" in paras, paras


def test_centered_lowercase_continues_the_previous_sentence():
    """Maryoku y Eminence centran el remate de una lista o una frase sin abrir otro párrafo."""
    doc = pymupdf.open()
    full = line("Segunda línea con el borde del texto", 59) + "."
    start = line("Figuraban entre los requisitos", 59) + ","
    end = "varios otros..."
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"), (72, 140, full, 11, "cour"),
                      (72, 154, full, 11, "cour"), (72, 182, start, 11, "cour"),
                      (270 - 3.3 * len(end), 196, end, 11, "cour")])
    path = TMP / "continuacion-centrada.pdf"
    doc.save(path)
    paras = [b.html for b in convert.analyze(path).blocks if b.kind == "p"]
    assert f"{start} {end}" in paras, paras


def test_opening_quote_after_colon_inside_paragraph_and_across_page():
    """Los dos puntos dan paso al diálogo en una página; al cruzarla hace falta un cierre de frase."""
    doc = pymupdf.open()
    full = line("La pregunta que dejó sin contestar", 59) + ":"
    dialogue = '"Nadie lo sabe."'
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"), (72, 140, full, 11, "cour"),
                      (72, 154, dialogue, 11, "cour"), (72, 168, full, 11, "cour")])
    add_page(doc, 2, [(72, 140, dialogue, 11, "cour")])
    path = TMP / "apertura-tras-dos-puntos.pdf"
    doc.save(path)
    paras = [(b.page, b.html) for b in convert.analyze(path).blocks if b.kind == "p"]
    assert (1, dialogue) in paras and (1, f"{full} {dialogue}") in paras, paras
    assert (2, dialogue) not in paras, paras


def test_word_fit_uses_the_width_of_a_proportional_first_word():
    """Megami: «Demonio» ocupa más que siete letras medias y no cabía después de «el Rey»."""
    doc = pymupdf.open()
    full = line("Texto que alcanza el borde de la página", 59) + "x"
    previous = line("Estaban esperando que regresara", 47) + " el Rey"
    following = "Demonio iba allí, y allí vivía."
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 24, "helv"), (72, 140, full, 14, "cour"),
                      (72, 159, full, 14, "cour"), (72, 178, previous, 14, "cour"),
                      (72, 197, following, 14, "helv")])
    path = TMP / "ancho-real-de-demonio.pdf"
    doc.save(path)
    paras = [b.html for b in convert.analyze(path).blocks if b.kind == "p"]
    assert any(p.endswith(f"{previous} {following}") for p in paras), paras


def test_drop_cap_joins_first_word_with_either_baseline():
    """La capitular comparte línea base o baja hasta la segunda línea sin convertirse en capítulo."""
    for dy in (0, 14):
        doc = pymupdf.open()
        start = line("ra una vez en un pueblo muy lejano", 55) + "x"
        end = "donde todos se conocían.»"
        add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"),
                          (72, 150 + dy, "«E", 24, "cobo"), (103, 150, start, 11, "cour"),
                          (103 if dy else 72, 164, end, 11, "cour")])
        path = TMP / f"capitular-{dy}.pdf"
        doc.save(path)
        book = convert.analyze(path)
        texts = [(b.kind, convert._plain(b)) for b in book.blocks]
        assert ("p", f"«E{start} {end}") in texts, texts
        assert [t for kind, t in texts if kind == "heading"] == ["Capitulo 1: Inicio"], texts
        assert [book.blocks[i].html for i in book.candidates] == ["Capitulo 1: Inicio"], texts


def test_large_initial_stays_in_its_row_when_it_cannot_join_the_body():
    """Mitsuha: una inicial sobre texto de otro tamaño conserva su fila y una letra sola no titula."""
    doc = pymupdf.open()
    prose = line("El pasillo se volvió más estrecho", 56) + "."
    add_page(doc, 1, [(72, 100, "Capitulo 1", 25, "hebo"), (55, 130, "F", 25, "hebo"),
                      (72, 165, "H", 23, "cobo"), (86.5, 165, "ola desde el pie.", 8, "cour"),
                      (72, 200, prose, 12, "cour"), (72, 216, prose, 12, "cour")])
    path = TMP / "inicial-en-su-fila.pdf"
    doc.save(path)
    book = convert.analyze(path)
    assert [b.html for b in book.blocks if b.kind == "heading"] == ["Capitulo 1"], book.blocks
    assert any("Hola desde el pie." in convert._plain(b) for b in book.blocks if b.kind == "p"), book.blocks


def test_unbookmarked_author_afterword_remains_a_chapter():
    """Roku: el PDF marca los capítulos numerados pero omite las palabras del autor."""
    doc = pymupdf.open()
    chapter_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv")])
    chapter_page(doc, 2, [(72, 100, "Palabras del autor", 20, "helv")])
    doc.set_toc([[1, "Capitulo 1: Inicio", 1]])
    path = TMP / "palabras-del-autor-sin-marcador.pdf"
    doc.save(path)
    book = convert.analyze(path)
    assert [(book.blocks[i].page, book.blocks[i].html) for i in book.candidates] == [
        (1, "Capitulo 1: Inicio"), (2, "Palabras del autor")]


def test_large_spans_with_three_point_baseline_offset_share_a_row():
    """Dos spans de 20 pt separados 3 pt en vertical siguen formando una sola línea."""
    doc = pymupdf.open()
    page = add_page(doc, 1, [(72, 150, "Una línea ", 20, "cour"), (192, 153, "con cursiva.", 20, "coit")])
    rows = [r for r in convert._rows(page, []) if 140 < r.y < 160]
    assert [r.html for r in rows] == ["Una línea <i>con cursiva.</i>"], rows


def test_footnotes_leave_body_and_keep_reference_place():
    """Re Zero: llamada elevada en letra pequeña tras una palabra y, al pie, la nota en letra menor que
    empieza por ese número. La llamada se quedaba al principio del párrafo o suelta, y la nota, en el cuerpo."""
    doc = pymupdf.open()
    cw = 11 * 0.6  # ancho de una letra de Courier a 11 pt
    x = 92 + cw * len("Pero estaba grabada en piedra")
    m = 92 + cw * len("Media tres m")
    add_page(doc, 1, [
        (72, 100, "Capitulo 1: Inicio", 20, "helv"),
        (92, 154, "Pero estaba grabada en piedra", 11, "cour"),
        (x, 151, "2", 7, "cour"),            # llamada elevada 3 pt
        (x + 7 * 0.6, 154, ". Fin.", 11, "cour"),
        (92, 182, "Media tres m", 11, "cour"),
        (m, 179, "2", 7, "cour"),            # exponente sin nota: «m2» sigue siendo texto
        (m + 7 * 0.6, 182, " de alto.", 11, "cour"),
        (92, 240, "Un tic", 11, "cour"),
        (92 + cw * 6, 237, "4", 7, "cour"),
        (92 + cw * 6 + 7 * 0.6, 240, " raro.", 11, "cour"),
        (72, 720, "4 Un gesto involuntario.", 9, "cour"),  # Re Zero 3: el número va en el span de la nota
        (72, 737, "2", 7, "cour"),           # la nota al pie, en letra menor
        (72 + 7 * 0.6 + 0.8, 740, "Su respuesta permanecia firme y", 9, "cour"),
        (72, 752, "no cambio", 9, "coit"),
        (72 + 9 * 0.6 * 9, 752, ".", 9, "cour"),
    ])
    for number in (2, 3):
        add_page(doc, number, [(92, 140, line("Otra pagina con texto normal de la novela", 57), 11, "cour"),
                               (72, 154, "y su final.", 11, "cour")])
    path = TMP / "notas-al-pie.pdf"
    doc.save(path)
    book = convert.analyze(path)
    note = next(b for b in book.blocks if "piedra" in b.html)
    assert note.html == ('Pero estaba grabada en piedra<span class="nota">Su respuesta permanecia firme y '
                         '<i>no cambio</i>.</span>. Fin.'), note.html
    assert any(b.html == "Media tres m2 de alto." for b in book.blocks), [b.html for b in book.blocks]
    assert any(b.html == 'Un tic<span class="nota">Un gesto involuntario.</span> raro.' for b in book.blocks), \
        [b.html for b in book.blocks]
    assert not any("permanecia" in b.html for b in book.blocks if b is not note), [b.html for b in book.blocks]


def test_footnote_on_page_without_paragraph_is_kept():
    """Una nota al pie en una página con solo el título del capítulo se perdía: no había párrafo donde ponerla."""
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"), (72, 737, "1", 7, "cour"),
                      (72 + 7 * 0.6 + 0.8, 740, "Una nota del titulo.", 9, "cour")])
    for number in (2, 3):
        add_page(doc, number, [(92, 140, line("Otra pagina con texto normal de la novela", 57), 11, "cour"),
                               (72, 154, "y su final.", 11, "cour")])
    path = TMP / "nota-sin-parrafo.pdf"
    doc.save(path)
    book = convert.analyze(path)
    assert any("Una nota del titulo." in b.html for b in book.blocks), [b.html for b in book.blocks]


def test_note_mark_with_brackets_inside():
    """«[Nota: …]» del editor con corchetes dentro sigue siendo una sola nota."""
    out = convert._inline("Hola[Nota: Pasa en [Arco 2] luego.] y fin.")
    assert out == 'Hola<span class="nota">Pasa en [Arco 2] luego.</span> y fin.', out


def test_footnotes_become_popup_notes():
    book = convert.Book("Libro", "", jpeg(60, 80), [
        convert.Block("heading", 1, "Capitulo 1"),
        convert.Block("p", 1, 'Hola<span class="nota">Nota <i>uno</i>.</span>. Fin.'),
        convert.Block("heading", 2, "Capitulo 2"),
        convert.Block("p", 2, 'Adios<span class="nota">Nota dos.</span>.')], [0, 2])
    chapters = [(0, "Capitulo 1"), (2, "Capitulo 2")]
    out, old, kobo = TMP / "notas.epub", TMP / "notas2.epub", TMP / "notas.kepub.epub"
    convert.write_epub(book, chapters, out)
    convert.write_epub(book, chapters, old, epub2=True)
    convert.write_epub(book, chapters, kobo, kepub=True)
    for path in (out, old, kobo):
        assert convert.check_epub(path) == [], (path, convert.check_epub(path))
    first, second = epub_file(out, "OEBPS/sec001.xhtml"), epub_file(out, "OEBPS/sec002.xhtml")
    assert 'Hola<a class="nref" epub:type="noteref" role="doc-noteref" href="#nota1" id="ref1">1</a>. Fin.' in first, first
    assert ('<aside epub:type="footnote" role="doc-footnote" class="nota" id="nota1"><p><a href="#ref1">1</a>. '
            'Nota <i>uno</i>.</p>'
            '</aside>') in first, first
    assert 'href="#nota2"' in second and 'id="nota2"' in second, second  # numeración seguida en el libro
    epub2 = epub_file(old, "OEBPS/sec001.xhtml")
    assert '<div class="nota" id="nota1">' in epub2 and "epub:type" not in epub2.split("<body>")[1], epub2
    text = convert.section_text(book, 1, 2)
    assert text == "Hola[Nota: Nota <i>uno</i>.]. Fin.", text
    convert.edit_section(book, 1, 2, text + "\n\nNuevo[Nota: Otra.] y [Nota: <i>mal]</i>")
    assert book.blocks[1].html == 'Hola<span class="nota">Nota <i>uno</i>.</span>. Fin.', book.blocks[1].html
    assert book.blocks[2].html == 'Nuevo<span class="nota">Otra.</span> y [Nota: <i>mal]</i>', book.blocks[2].html


def make_rezero_like():
    """Como Re Zero: página de créditos con enlaces, capítulos con "Parte 1, 2…" que vuelven a empezar,
    pie que cambia con el capítulo ("Grupo X Capítulo 1 | 3") y una página girada con texto vertical."""
    doc = pymupdf.open()

    def page(n, lines, footer):
        p = doc.new_page(width=595, height=842)
        p.insert_text((200, 815), footer, fontsize=10, fontname="helv")
        for x, y, text, size, font in lines:
            p.insert_text((x, y), text, fontsize=size, fontname=font)
        return p

    page(1, [(200, 100, "OBRA ORIGINAL", 16, "hebo"), (150, 130, "Autor: Tappei Nagatsuki", 11, "helv"),
             (200, 170, "TRADUCCION", 16, "hebo"), (150, 200, "Traduccion al ingles: YenPress", 11, "helv"),
             (150, 220, "Traduccion al espanol: Ana - Luis -", 11, "helv"), (150, 240, "Eva", 11, "helv"),
             (150, 280, "Visitanos en http://grupo.wordpress.com/", 11, "helv")], "Grupo X Creditos | 1")
    n = 2
    for chapter in (1, 2):
        for part in (1, 2):
            names = {1: "El fin del principio", 2: "Una prueba tardia"}  # distintos, como en los libros
            lines = [(72, 130, f"Capitulo {chapter}: {names[chapter]}", 20, "helv")] if part == 1 else []
            lines += [(72, 160, f"Parte {part}", 11, "hebo")]
            lines += [(72, 190 + 14 * i, line(f"Texto del capitulo {chapter} parte {part} linea {i}", 60), 11, "cour")
                      for i in range(20)]
            page(n, lines, f"Grupo X Capitulo {chapter} | {n}")
            n += 1
    p = page(n, [(72, 140, line("Ultima pagina del libro", 60), 11, "cour")], f"Grupo X Palabras del autor | {n}")
    p.insert_text((300, 400), "Re Zero Volumen 1", fontsize=16, fontname="hebo", rotate=90)  # texto vertical
    path = TMP / "rezero.pdf"
    doc.save(path)
    return path


def test_rezero_like_pdf():
    book = convert.analyze(make_rezero_like())
    heads = [(html.unescape(book.blocks[k].html), k in book.candidates) for k, b in enumerate(book.blocks)
             if b.kind == "heading"]
    assert heads == [("Capitulo 1: El fin del principio", True),
                     ("Parte 1", False), ("Parte 2", False), ("Capitulo 2: Una prueba tardia", True),
                     ("Parte 1", False), ("Parte 2", False)], heads
    assert (book.author, book.translator) == ("Tappei Nagatsuki", "Ana - Luis - Eva"), (book.author, book.translator)
    text = " ".join(b.html for b in book.blocks)
    assert "Grupo X" not in text and "Re Zero Volumen" not in text, text[-300:]
    # toda la página de créditos, con sus dos títulos, es publicidad del grupo: va como su ilustración
    assert (book.blocks[0].kind, book.blocks[0].page) == ("image", 1) and not convert.link_sections(book)


def test_named_part_stays_a_chapter():
    """"Parte uno: Stifled Shadow" (Nageki) es una parte del libro: tiene nombre y no se repite."""
    doc = pymupdf.open()
    for n, title in enumerate(("Parte 1: La sombra", "Capitulo 1: Inicio", "Capitulo 2: Final"), 1):
        add_page(doc, n, [(72, 100, title, 20, "helv"), (72, 140, "Texto de la pagina.", 11, "cour")])
    path = TMP / "partes.pdf"
    doc.save(path)
    book = convert.analyze(path)
    assert [html.unescape(book.blocks[k].html) for k in book.candidates] == [
        "Parte 1: La sombra", "Capitulo 1: Inicio", "Capitulo 2: Final"]


def test_title_page_with_label_below_name_and_repeat_on_next_page():
    """Eminence 7: portadilla con el nombre arriba, «Chapter 1» enorme abajo y la marca del libro en letra diminuta;
    la página siguiente repite la etiqueta (pequeña, en negrita) y el nombre antes del texto. Era tres capítulos:
    es uno, «Chapter 1: Nombre», sin la marca ni la repetición."""
    doc = pymupdf.open()
    body = [(92, 230 + 14 * n, line(f"Linea {n} del texto de la novela", 60), 11, "cour") for n in range(30)]
    for number, label, name, typo in ((1, "Prologue", ["Spring is the Season", "for New Journeys!"], "Journeys!"),
                                      (3, "Chapter 1", ["This Time, There's No", "Way You'll See Through"], "Thruogh")):
        add_page(doc, number, [(200, 200, name[0], 18, "helv"), (220, 225, name[1], 18, "helv"),
                               (330, 260, "Mi Novela Ligera", 6, "hebo"), (380, 268, "Volume 7", 6, "hebo"),
                               (40, 700, label, 58, "helv")])
        add_page(doc, number + 1, [(260, 70, label, 7.5, "hebo"), (200, 95, name[0], 14, "helv"),
                                   (200, 113, name[1].replace("Through", typo), 14, "helv")] + body)
    doc.set_toc([[1, "Prologue: Spring is the Season for New Journeys!", 1],
                 [1, "Chapter 1: This Time, There's No Way You'll See Through", 3]])
    path = TMP / "portadilla-etiqueta-abajo.pdf"
    doc.save(path)
    book = convert.analyze(path)
    heads = [(html.unescape(b.html), k in book.candidates) for k, b in enumerate(book.blocks) if b.kind == "heading"]
    after = [plain(book.blocks[k + 1].html)[:8] for k in book.candidates]
    stray = [b.html for b in book.blocks if b.kind == "p" and ("Volume" in b.html or "Way You" in b.html)]
    assert heads == [("Prologue: Spring is the Season for New Journeys!", True),
                     ("Chapter 1: This Time, There's No Way You'll See Through", True)], heads
    assert after == ["Linea 0 ", "Linea 0 "] and not stray, (after, stray)
    # Lo omitido ya estaba en el título: no es «Texto no incluido»; solo la línea con la errata cuenta
    assert [(page, letters) for page, letters, _ in book.skipped] == [(4, 18)], book.skipped


def test_blank_lines_are_never_a_scene_break():
    """Las líneas en blanco no son separador de escena en ningún libro: en Maryoku 2 (pág. 8) el hueco bajo
    «El lado de una cierta chica rural» salía como ❖, y los de Mitsuha (GambaTrans), Re Zero o Strange Grief
    también. Solo cuentan los símbolos y los adornos. Los párrafos de los dos lados siguen separados."""
    doc = pymupdf.open()
    para = lambda y, t: [(92, y, line(t, 57), 11, "cour"), (72, y + 14, line("sigue el parrafo", 60), 11, "cour"),
                         (72, y + 28, "fin.", 11, "cour")]
    # Maryoku 2: subtítulo del tamaño del texto, sin negrita, con una línea en blanco debajo (hueco de ~3 líneas)
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"), (72, 150, "El lado de una chica rural", 11, "cour")]
             + para(198, "Yo era una chica de un pueblo"))
    # Mitsuha (GambaTrans): la escena cambia con unas tres líneas en blanco
    add_page(doc, 2, para(150, "Primera escena de la pagina") + para(194, "Sigue la primera escena")
             + para(290, "Cayo la noche y empezo otra") + para(334, "Mas de la segunda escena"))
    for n in range(3, 8):  # texto corrido: un libro de verdad no tiene un hueco por página
        add_page(doc, n, [row for y in range(150, 700, 44) for row in para(y, "Texto corrido sin huecos")])
    path = TMP / "lineas-en-blanco.pdf"
    doc.save(path)
    blocks = convert.analyze(path).blocks
    kinds = [[b.kind for b in blocks if b.page == n] for n in (1, 2)]
    assert kinds == [["heading", "p", "p"], ["p", "p", "p", "p"]], kinds
    assert _plain_of(blocks, 2)[2].startswith("Cayo la noche"), _plain_of(blocks, 2)


def _plain_of(blocks, page):
    return [convert._plain(b) for b in blocks if b.page == page]


def test_blank_line_alone_is_not_a_break_when_symbols_are_padded():
    """Oukoku 2 a 4: la escena cambia con «◇◇◇◇◇» entre dos líneas en blanco: el símbolo es el separador. Una línea
    en blanco sola es una pausa (salían 40 a 70 de más por tomo), y dos tampoco: las líneas en blanco nunca lo son."""
    para = lambda y, t: [(92, y, line(t, 57), 11, "cour"), (72, y + 14, line("sigue el parrafo", 60), 11, "cour"),
                         (72, y + 28, "fin.", 11, "cour")]
    doc = pymupdf.open()
    for n in range(1, 13):
        rows = para(150, "Primer parrafo de la pagina")
        if n in (2, 4, 6):  # separador entre líneas en blanco
            rows += [(280, 224, "* * *", 11, "cour")] + para(270, "Otra escena empieza aqui")
        elif n in (3, 5, 7):  # línea en blanco sola
            rows += para(224, "Sigue la misma escena")
        elif n == 8:  # dos líneas en blanco, sin símbolo (Oukoku 2, pág. 94): no es separador
            rows += para(254, "Otra escena sin simbolo")
        else:
            rows += para(194, "Sigue la misma escena")
        add_page(doc, n, ([(72, 100, "Capitulo 1: Inicio", 20, "helv")] if n == 1 else []) + rows)
    doc.save(TMP / "huecos-con-simbolo.pdf")
    breaks = [(b.page, b.html) for b in convert.analyze(TMP / "huecos-con-simbolo.pdf").blocks if b.kind == "break"]
    assert breaks == [(2, "* * *"), (4, "* * *"), (6, "* * *")], breaks


def test_blank_line_after_bold_subtitle_is_not_a_scene_break():
    """Maryoku 1 (pág. 177): «Historias Cortas Adicionales» y «Un Lindo Monstruo» van en negrita del tamaño del
    texto, con una línea en blanco debajo. Ese hueco es el aire del subtítulo: salían dos separadores de escena
    que el PDF no tiene."""
    doc = pymupdf.open()
    # Sin sangría: interlínea de 14, párrafos a 21 (línea y media) y la línea en blanco deja 42 (tres líneas)
    para = lambda y, t: [(72, y, line(t, 60), 11, "cour"), (72, y + 14, line("sigue el parrafo", 60), 11, "cour"),
                         (72, y + 28, "fin.", 11, "cour")]
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv")] + para(150, "Primer parrafo del epilogo")
             + para(199, "Segundo parrafo del epilogo") + para(248, "Tercer parrafo del epilogo")
             + [(72, 297, "Historias cortas adicionales", 11, "cobo"), (72, 339, "Un lindo monstruo", 11, "cobo")]
             + para(381, "Texto de la historia corta") + para(430, "Sigue la historia corta"))
    path = TMP / "subtitulo-negrita-hueco.pdf"
    doc.save(path)
    blocks = convert.analyze(path).blocks
    kinds = [b.kind for b in blocks]
    assert "break" not in kinds, [(b.kind, b.html[:30]) for b in blocks]
    assert any("Un lindo monstruo" in b.html for b in blocks), [b.html[:30] for b in blocks]


def test_heading_decoration_and_lowercase_continuation_across_pages():
    """Psychology of Harem 2 (Next Novels): los títulos llevan un rombo delante («◆Capítulo 1: El Discurso»),
    que se quedaba en el capítulo. Y sin sangría (párrafos separados por espacio), un párrafo que sigue en la
    página siguiente tras «¡Gran escritor!"» con minúscula («y pasabas…») salía partido en dos."""
    doc = pymupdf.open()
    text = lambda y, t: [(72, y, line(t, 60), 11, "cour"), (72, y + 14, line("y sigue el parrafo", 60), 11, "cour"),
                         (72, y + 28, "fin del parrafo.", 11, "cour")]
    add_page(doc, 1, [(72, 100, "◆Capitulo 1: El Discurso", 16, "china-s")] + text(150, "Primer parrafo")
             + text(210, "Segundo parrafo") + [(72, 270, line("Tercer parrafo que sigue", 60), 11, "cour"),
                                                (72, 284, 'te llamaban "¡Gran escritor!"', 11, "cour")])
    add_page(doc, 2, [(72, 100, line("y pasabas a la historia, que envidia", 60), 11, "cour"), (72, 114, "la era.", 11, "cour")]
             + text(160, "Otro parrafo"))
    path = TMP / "rombo-y-pagina.pdf"
    doc.save(path)
    book = convert.analyze(path)
    heads = [convert._plain(b) for b in book.blocks if b.kind == "heading"]
    joined = [convert._plain(b) for b in book.blocks if "Gran escritor" in b.html]
    assert heads == ["Capitulo 1: El Discurso"], heads
    assert len(joined) == 1 and "y pasabas" in joined[0], joined


def test_dialogue_tag_after_quote_with_comma_joins_its_paragraph():
    """Kage 7 (World Project): el diálogo a la inglesa acaba en coma dentro de las comillas («…a todos,"») y la
    acotación va como párrafo aparte («dijo Sakura, bajando la mirada.»), también al pasar de página. La coma dice que
    la frase sigue: era el aviso «Párrafo partido» más repetido del libro (12). Tras un punto, no se une."""
    doc = pymupdf.open()
    gap = lambda y, t: [(72, y, t, 11, "cour")]
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 16, "helv")]
             + gap(150, line("Una o dos personas con rencor no serian ni de lejos", 60)) + gap(164, 'suficientes,"')
             + gap(190, "dijo Sakura, bajando la mirada.") + gap(216, '"Tengo una propuesta."')
             + gap(242, "dijo Otoutorion.") + gap(268, line("Un parrafo que acaba al pie de la pagina", 60))
             + gap(282, 'con la guerra,"'))
    add_page(doc, 2, gap(100, "dijo Lalanoa con emocion.") + gap(126, line("Otro parrafo cualquiera", 60))
             + gap(140, "y su final."))
    path = TMP / "acotacion-coma.pdf"
    doc.save(path)
    paras = [convert._plain(b) for b in convert.analyze(path).blocks if b.kind == "p"]
    assert any(p.endswith('suficientes," dijo Sakura, bajando la mirada.') for p in paras), paras
    assert any(p.endswith('con la guerra," dijo Lalanoa con emocion.') for p in paras), paras
    assert "dijo Otoutorion." in paras, paras


def test_bold_bare_number_marks_a_part():
    """Re Zero 4 y 5: los apartados de cada capítulo van marcados con un número solo, en negrita y del tamaño del
    texto («2»), y la numeración vuelve a empezar en cada capítulo. Salía como un párrafo «2» dentro del texto:
    es un apartado, como «Parte 2» (subtítulo, no capítulo). Un número sin negrita (página que sobra) no."""
    doc = pymupdf.open()
    text = lambda y, t: [(92, y, line(t, 57), 11, "cour"), (72, y + 14, "fin.", 11, "cour")]
    for n, chapter in ((1, "Capitulo 1: Inicio"), (2, "Capitulo 2: Final")):
        add_page(doc, n, [(72, 100, chapter, 20, "helv")] + text(150, "Primer apartado del capitulo")
                 + [(72, 200, "2", 11, "cobo")] + text(240, "Segundo apartado del capitulo")
                 + [(72, 290, "61", 11, "cour")] + text(330, "Sigue el segundo apartado"))
    path = TMP / "apartados-numero.pdf"
    doc.save(path)
    book = convert.analyze(path)
    heads = [(html.unescape(b.html).strip(), k in book.candidates) for k, b in enumerate(book.blocks) if b.kind == "heading"]
    assert heads == [("Capitulo 1: Inicio", True), ("2", False), ("Capitulo 2: Final", True), ("2", False)], heads
    assert convert.is_subpart("2") and convert.is_subpart("Parte 3") and not convert.is_subpart("Capitulo 2")


def test_bookmarked_chapter_name_joins_bare_label():
    """Re Zero 3: marcador de nivel 1 "Capitulo 1" y de nivel 2 su nombre, en líneas separadas."""
    doc = pymupdf.open()
    add_page(doc, 1, [(150, 118, "Capitulo 1", 40, "helv"), (100, 170, "El reinicio de Subaru", 24, "helv"),
                      (72, 218, "Parte 1", 11, "hebo"), (72, 250, "Texto del capitulo.", 11, "cour")])
    add_page(doc, 2, [(150, 118, "Capitulo 2", 40, "helv"), (100, 170, "Llore y grite", 24, "helv"),
                      (72, 250, "Mas texto.", 11, "cour")])
    doc.set_toc([[1, "Capitulo 1", 1], [2, "El reinicio de Subaru", 1], [1, "Capitulo 2", 2], [2, "Llore y grite", 2]])
    path = TMP / "marcadores-nombre.pdf"
    doc.save(path)
    book = convert.analyze(path)
    heads = [(html.unescape(b.html), k in book.candidates) for k, b in enumerate(book.blocks) if b.kind == "heading"]
    assert heads == [("Capitulo 1: El reinicio de Subaru", True), ("Parte 1", False),
                     ("Capitulo 2: Llore y grite", True)], heads


def glyph_png(ch):
    """PNG del símbolo ch dibujado con la fuente de símbolos de Windows, como las imágenes de Witch 1."""
    doc = pymupdf.open()
    page = doc.new_page(width=60 * len(ch), height=60)
    page.insert_font(fontname="sym", fontfile=str(convert.SYMBOLS_TTF))
    page.insert_text((8, 48), ch, fontsize=44, fontname="sym")
    import io
    from PIL import Image, ImageOps
    image = Image.open(io.BytesIO(page.get_pixmap().tobytes("png"))).convert("L")
    image = image.crop(ImageOps.invert(image).getbbox())  # justo la tinta, como las imágenes del EPUB
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def test_inline_symbol_images_become_letters_and_image_pages_stay():
    """The World's Strongest Witch 1: ♡, ♪, ➔ y «♥♥» van como imágenes diminutas en el texto y se perdían; ahora son
    su letra, en su sitio aunque caigan dentro del texto de un span («find! ♪”»). Una página solo con una ilustración
    de menos de media página (portadilla, ilustraciones a color) se perdía entera; y una sección del índice del EPUB
    que queda sin nada («Cover», cuya imagen es la portada) ya no sale como capítulo vacío."""
    doc = pymupdf.open()
    cover = doc.new_page(width=595, height=842)
    cover.insert_image(cover.rect, stream=glyph_png("■"))
    page = add_page(doc, 2, [(72, 100, "Capitulo 1: Inicio", 20, "helv"),
                             (92, 140, "Muy bien, Margrave!", 11, "cour"),
                             (92, 160, 'Bien hecho!     " dijo ella.', 11, "cour"),
                             (92, 180, "Sube de nivel 1    2 y celebra.", 11, "cour"),
                             (92, 200, "Registro completo", 11, "cour"),
                             (72, 220, line("Una linea de texto hasta el margen", 60), 11, "cour")])
    width = pymupdf.get_text_length("Muy bien, Margrave! ", "cour", 11)
    page.insert_image(pymupdf.Rect(92 + width, 131, 92 + width + 9, 141), stream=glyph_png("♡"))
    width = pymupdf.get_text_length("Bien hecho!     ", "cour", 11)  # pegado a la comilla, como en Witch
    page.insert_image(pymupdf.Rect(92 + width - 7, 151, 92 + width, 161), stream=glyph_png("♪"))
    width = pymupdf.get_text_length("Sube de nivel 1 ", "cour", 11)
    page.insert_image(pymupdf.Rect(92 + width + 2, 172, 92 + width + 13, 180), stream=glyph_png("➔"))
    width = pymupdf.get_text_length("Registro completo", "cour", 11)
    page.insert_image(pymupdf.Rect(92 + width + 2, 192, 92 + width + 19, 200), stream=glyph_png("♥♥"))
    art = add_page(doc, 3, [])
    art.insert_image(pymupdf.Rect(72, 100, 523, 400), stream=glyph_png("★"))  # un 30 % de la página
    add_page(doc, 4, [(72, 100, "Capitulo 2: Final", 20, "helv"), (92, 140, "Fin del libro.", 11, "cour")])
    doc.set_toc([[1, "Cover", 1], [1, "Capitulo 1: Inicio", 2], [1, "Capitulo 2: Final", 4]])
    path = TMP / "simbolos.pdf"
    doc.save(path)
    book = convert.analyze(path)
    text = [convert._plain(b) for b in book.blocks if b.kind == "p" and "Grupo" not in b.html and "Novela" not in b.html]
    assert text[:3] == ["Muy bien, Margrave! ♡", 'Bien hecho! ♪" dijo ella.', "Sube de nivel 1 ➔ 2 y celebra."], text
    assert text[3].startswith("Registro completo ♥♥"), text
    heads = [convert._plain(book.blocks[k]) for k in book.candidates]
    assert heads == ["Capitulo 1: Inicio", "Capitulo 2: Final"], heads  # «Cover» vacío ya no es capítulo
    kinds = [(b.kind, b.page) for b in book.blocks]
    assert ("image", 3) in kinds, kinds  # la ilustración de menos de media página sigue ahí


def test_status_box_keeps_frame_bullets_and_survives_edits():
    """The World's Strongest Witch 1: las ventanas de estado van en un recuadro de doble línea con viñetas en imagen
    (■, ◆), y salían como párrafos sueltos sin borde ni viñeta. Ahora cada línea va en recuadro («<marco>» en el
    texto del editor), con su viñeta como letra; la prosa de un recuadro se une como siempre; el EPUB los mete en un
    div con borde y sangra las líneas sin viñeta. Traducido sin la marca, sigue en su recuadro."""
    from lnc.motor import translate

    book = convert.analyze(framed_pdf())
    rows = [(b.align, convert._plain(b)) for b in book.blocks[book.candidates[0] + 1:] if b.kind == "p"
            and "Grupo Traductor" not in b.html]
    assert rows == [("", "Abrio su ventana de estado y la miro un rato largo relleno r con calma."),
                    ("frame", "■ Lorna Hermit, Lv. 1"), ("frame", "HP: 10/10"), ("frame", "◆ Equipment"),
                    ("frame", "Weapon: None"), ("", "Siguio andando por el bosque."),
                    ("frame", "Aviso del sistema que ocupa dos lineas dentro del relle recuadro y acaba aqui.")], rows
    start = book.candidates[0] + 1
    text = convert.section_text(book, start, len(book.blocks))
    assert "\n\n<marco>■ <b>Lorna Hermit, Lv. 1</b>\n\n<marco><b>HP: 10/10</b>\n\n" in text, text
    units = translate.units(book, start, len(book.blocks))
    assert ("<marco>", "<b>HP: 10/10</b>") in [(p, t) for _, p, t in units], units
    # La traducción vuelve con su prefijo; una revisión de antes de los recuadros, sin él y sin viñeta, también
    old = convert.section_text(book, start, len(book.blocks))
    lines = old.split("\n\n")
    lines[1] = "<b>Lorna Hermit, nv. 1</b>"
    lines[2] = "<marco><b>PV: 10/10</b>"
    convert.edit_section(book, start, len(book.blocks), "\n\n".join(lines))
    again = [(b.align, convert._plain(b)) for b in book.blocks[start:start + 3]]
    assert again[1:] == [("frame", "■ Lorna Hermit, nv. 1"), ("frame", "PV: 10/10")], again
    lines = convert.section_text(book, start, len(book.blocks)).split("\n\n")
    lines[3] = lines[3].removeprefix("<marco>")  # quitar solo el recuadro: se queda sin él
    convert.edit_section(book, start, len(book.blocks), "\n\n".join(lines))
    assert book.blocks[start + 3].align == "" and book.blocks[start + 2].align == "frame"
    out = TMP / "recuadro.epub"
    convert.write_epub(book, [(book.candidates[0], "Capitulo 1")], out)
    import zipfile
    with zipfile.ZipFile(out) as z:
        page = next(z.read(n).decode() for n in z.namelist() if n.endswith(".xhtml") and b"Lorna" in z.read(n))
    box = page[page.index('<div class="marco">'):page.index("</div>", page.index('<div class="marco">'))]
    assert box.count("<p") == 2 and '<p class="sub">' in box and "■" in box, box
    assert '<p class="head">◆' not in page  # «◆ Equipment» quedó fuera del recuadro
    assert page.count('<div class="marco">') == 3, page  # el «◆ Equipment» sacado parte el recuadro en dos
    assert convert.check_epub(out) == [], convert.check_epub(out)


def test_bookmarked_page_starts_new_paragraph_without_indent():
    """The World's Strongest Witch 1 (EPUB, pág. 204): el Afterword lleva el título solo en una imagen y su primera
    línea va sin sangría; con párrafos marcados por sangría se unía al último párrafo del capítulo anterior, antes
    del título. Una página que el índice marca empieza párrafo; una página sin marca sigue el párrafo abierto.
    Witch 1, pág. 11: también si el párrafo anterior acaba sin punto (los créditos, «…chat with»): la primera línea
    del capítulo se iba con él."""
    doc = pymupdf.open()
    body = [(92, 140 + 20 * n, line("Una linea de texto con sangria", 60), 11, "cour") for n in range(3)]
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv")] + body
             + [(72, 220, line("y su continuacion sin sangria hasta el borde", 60), 11, "cour"),
                (92, 240, line("Ultimo parrafo del capitulo que sigue", 60), 11, "cour")])
    add_page(doc, 2, [(72, 140, "en la pagina siguiente y acaba.", 11, "cour")])
    add_page(doc, 3, [(72, 300, "Hola, me llamo Autor.", 11, "cour"),
                      (92, 320, line("Gracias por leer esta historia", 60), 11, "cour"),
                      (92, 340, line("Unete a nuestro grupo y charla con", 60), 11, "cour")])
    add_page(doc, 4, [(72, 300, "No puedo creer que me hayan echado.", 11, "cour"),
                      (92, 320, line("Para ir al grano: Lorna estaba sola", 60), 11, "cour")])
    doc.set_toc([[1, "Capitulo 1: Inicio", 1], [1, "Epilogo", 3], [1, "Capitulo 2: Fuera", 4]])
    path = TMP / "marcador-sin-sangria.pdf"
    doc.save(path)
    book = convert.analyze(path)
    text = [(b.kind, convert._plain(b)) for b in book.blocks]
    last = next(t for kind, t in text if "Ultimo parrafo" in t)
    assert last.endswith("en la pagina siguiente y acaba."), text  # sin marca: sigue el párrafo
    k = next(k for k, (kind, t) in enumerate(text) if t == "Epilogo")
    assert text[k + 1] == ("p", "Hola, me llamo Autor.") and "Hola" not in last, text
    k = next(k for k, (kind, t) in enumerate(text) if t == "Capitulo 2: Fuera")
    assert text[k + 1] == ("p", "No puedo creer que me hayan echado."), text


def test_bookmarked_title_drawn_as_image():
    """The World's Strongest Witch 1: el título de cada capítulo es un dibujo encima del texto y el marcador del PDF
    da su nombre. El título lleva esa imagen y el EPUB la muestra en su lugar (con el nombre de texto alternativo);
    el índice sigue con el texto. Corregir el nombre en el editor no la pierde. Un logo repetido en cada página no
    es título."""
    import zipfile

    doc = pymupdf.open()
    banner = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 300, 90), False)
    banner.clear_with(200)
    logo = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
    logo.clear_with(60)
    for n, first in ((1, "Primera linea del libro."), (2, "No puedo creer que me hayan echado.")):
        page = add_page(doc, n, [(72, 300, first, 11, "cour"),
                                 (92, 320, line("Para ir al grano: Lorna estaba sola", 60), 11, "cour"),
                                 (72, 334, "y sin nada.", 11, "cour")])
        page.insert_image(pymupdf.Rect(500, 50, 540, 90), pixmap=logo)  # el logo de todas las páginas
        if n == 2:
            page.insert_image(pymupdf.Rect(72, 94, 523, 239), pixmap=banner)
    doc.set_toc([[1, "Capitulo 1: Dentro", 1], [1, "Capitulo 2: Fuera", 2]])
    path = TMP / "titulo-dibujado.pdf"
    doc.save(path)
    book = convert.analyze(path)
    heads = {convert._plain(b): b for b in book.blocks if b.kind == "heading"}
    pictured = {name: bool(b.image) for name, b in heads.items()}
    kept = [b for b in book.blocks if b.kind == "image" and b.keep]
    out = TMP / "titulo-dibujado.epub"
    chapters = [(k, convert._plain(book.blocks[k])) for k in book.candidates]
    convert.write_epub(book, chapters, out)
    with zipfile.ZipFile(out) as z:
        pages = [z.read(n).decode() for n in z.namelist() if n.endswith(".xhtml")]
    second = next(p for p in pages if "No puedo creer" in p)
    nav = next(p for p in pages if 'epub:type="toc"' in p)
    k = next(k for k, b in enumerate(book.blocks) if b is heads["Capitulo 2: Fuera"])
    convert.edit_section(book, k, k + 2, "# Capítulo 2: Fuera de casa\n\nNo puedo creer que me hayan echado.")
    renamed = book.blocks[k]
    assert pictured == {"Capitulo 1: Dentro": False, "Capitulo 2: Fuera": True}, pictured
    box = [round(v) for v in heads["Capitulo 2: Fuera"].rect]
    assert box == [72, 99, 523, 234], box  # el panel del editor recuadra el dibujo
    assert not kept, kept
    assert '<h1 class="imagen" id="titulo"><img src="img/' in second and 'alt="Capitulo 2: Fuera"' in second, second
    assert "Capitulo 2: Fuera" in nav, nav
    assert convert.check_epub(out) == [], convert.check_epub(out)
    assert convert._plain(renamed) == "Capítulo 2: Fuera de casa" and renamed.image, renamed


def test_title_picture_writes_translated_title():
    """El dibujo de un título con su texto (Witch 1): si el título dice lo mismo, queda tal cual; traducido, el OCR
    encuentra el texto, se tapa con el fondo y se escribe el título nuevo en su sitio, sin tocar el dibujo de al
    lado. Sin texto que leer, queda tal cual."""
    import io

    from PIL import Image, ImageDraw, ImageFont

    picture = Image.new("RGB", (900, 160), (210, 210, 210))
    draw = ImageDraw.Draw(picture)
    draw.rectangle((40, 30, 860, 130), fill="white", outline="black", width=3)
    draw.text((70, 80), "Chapter 1  The Forest", fill="black", anchor="lm",
              font=ImageFont.truetype(str(convert.FONT_DIR / "bitter-700-normal.ttf"), 44))
    draw.rectangle((760, 50, 830, 110), fill=(40, 40, 40))  # el dibujo de al lado
    out = io.BytesIO()
    picture.save(out, "PNG")
    data = out.getvalue()
    same = convert.title_picture(data, "Chapter 1: The Forest")
    new = Image.open(io.BytesIO(convert.title_picture(data, "Capítulo 1: El bosque"))).convert("RGB")
    blank = io.BytesIO()
    Image.new("RGB", (300, 80), "white").save(blank, "PNG")
    assert same is data
    assert new.size == picture.size and new.getpixel((795, 80)) == (40, 40, 40)  # el dibujo sigue
    assert new.crop((60, 50, 700, 110)).tobytes() != picture.crop((60, 50, 700, 110)).tobytes()  # otro texto
    assert convert.title_picture(blank.getvalue(), "Capítulo 1") == blank.getvalue()


def test_numbered_chapter_titles():
    cases = {"Capítulo Uno: Las luchas": "Capítulo 1: Las luchas", "Capítulo IV: ¡Mi nombre!": "Capítulo 4: ¡Mi nombre!",
             "Capitulo 3": "Capítulo 3", "CAPITULO DOS: FIN": "CAPÍTULO 2: FIN", "Prologo: Un sueño": "Prólogo: Un sueño",
             "Capítulo Final": "Capítulo Final", "Interludio: Rem": "Interludio: Rem"}
    got = {k: convert.numbered(k) for k in cases}
    assert got == cases, {k: v for k, v in got.items() if v != cases[k]}


def test_printed_toc_finds_chapters_and_is_not_a_grave_warning():
    """Maryoku 1: la página «Tabla de contenido» se omite y salía como aviso grave («Texto no incluido»). Ahora
    se leen sus títulos (uno partido en dos líneas): un capítulo sin palabra clave antes del primero que la
    lleva cuenta como capítulo, y la ventana avisa del título del índice que no está en la lista."""
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Tabla de contenido", 20, "hebo"),
                      (72, 140, "El comienzo de un viaje muy largo .......... 2", 11, "helv"),
                      (72, 160, "Capitulo 1: Inicio de la historia de la bruja y", 11, "helv"),
                      (72, 174, "su golem .......... 3", 11, "helv"),
                      (72, 194, "Capitulo 2: Perdido .......... 4", 11, "helv")])
    body = [(72, 140 + 14 * n, line(f"Linea {n} del texto de la novela", 60), 11, "cour") for n in range(12)]
    add_page(doc, 2, [(72, 100, "El comienzo de un viaje muy largo", 20, "helv")] + body)
    add_page(doc, 3, [(72, 100, "Capitulo 1: Inicio de la historia de la bruja y su golem", 20, "helv")] + body)
    add_page(doc, 4, body)
    pdf = TMP / "indice-impreso.pdf"
    doc.save(pdf)
    book = convert.analyze(pdf)
    titles = [convert._plain(book.blocks[k]) for k in book.candidates]
    assert book.toc == [("El comienzo de un viaje muy largo", 2),
                        ("Capitulo 1: Inicio de la historia de la bruja y su golem", 3),
                        ("Capitulo 2: Perdido", 4)], book.toc
    assert titles == ["El comienzo de un viaje muy largo", "Capitulo 1: Inicio de la historia de la bruja y su golem"], titles
    assert not [i for i in convert.quality_report(book) if i.kind == "skipped"], "el índice leído no es un aviso grave"
    root, window = visible_window()
    window.pdf = pdf
    window.show_book(book)
    issues = [(i.kind, i.text, i.level) for i in window.toc_issues()]
    status = window.status.text()
    window.close()
    assert issues == [("toc", "Capitulo 2: Perdido", "Menor")], issues  # sin título en el texto: menor
    assert "índice del PDF en la página 1 (3 títulos)" in status, status


def test_printed_toc_lines_and_matching():
    """Índices reales: «| Prólogo | .... 15» (Kage 5), un número sin puntos antes del capítulo siguiente
    (Maryoku 1: «… mundo . 36»), títulos partidos sin puntos ni páginas (Nageki 1). Al comparar, «Capítulo 1»
    del índice es «Capítulo 1: …» de la página pero no «Capítulo 10: …», y la misma etiqueta con el título
    traducido distinto («Thousand Tricks» / «Mil trucos») es el mismo capítulo."""
    from types import SimpleNamespace as R

    rows = lambda *texts: [R(text=t) for t in texts]
    assert convert._toc_entries(rows("Contenido", "| Prólogo | .......... 15", "| Capítulo 1 | ...... 54")) == [
        ("Prólogo", 15), ("Capítulo 1", 54)]
    assert convert._toc_entries(rows("Tabla de contenido", "Capítulo 10: Los viajes y el encuentro con", "otro mundo . 36",
                                     "Capítulo 11: Personas que vienen ......... 43")) == [
        ("Capítulo 10: Los viajes y el encuentro con otro mundo", 36), ("Capítulo 11: Personas que vienen", 43)]
    assert convert._toc_entries(rows("Contenido", "Capítulo 1: Hacer Frente Al Servicio", "Comunitario",
                                     "Epílogo: Que se", "Retire (1)")) == [
        ("Capítulo 1: Hacer Frente Al Servicio Comunitario", None), ("Epílogo: Que se Retire (1)", None)]
    key = convert._key
    assert convert._toc_match(key("Capítulo 1"), key("Capítulo 1: ¡Nee-san regresó!"))
    assert not convert._toc_match(key("Capítulo 1"), key("Capítulo 10: Los viajes"))
    assert convert._toc_match(key("Capítulo 4: Thousand Tricks"), key("Capítulo 4: Mil Trucos"))
    assert not convert._toc_match(key("Capítulo 4: Mil Trucos"), key("Capítulo 5: Mil Trucos"))


def test_printed_toc_dash_wrapped_page_numbers():
    """Mitsuha 7 y 11 (Bell T): el índice impreso rodea el número de página con guiones («…… - 20 -»);
    _toc_entries debe separar título y número, y analyze() reconocer la página como índice."""
    from types import SimpleNamespace as R

    rows = lambda *texts: [R(text=t) for t in texts]
    assert convert._toc_entries(rows(
        "Capitulo 63: Contraataque ........ - 20 -",
        "Capitulo 64: Victoria …… – 35",
        "Epilogo …… 50",
    )) == [("Capitulo 63: Contraataque", 20), ("Capitulo 64: Victoria", 35), ("Epilogo", 50)]
    doc = pymupdf.open()
    add_page(doc, 1, [
        (72, 120, "Capitulo 63: Contraataque ............. - 20 -", 11, "helv"),
        (72, 145, "Capitulo 64: Victoria ............. - 35 -", 11, "helv"),
        (72, 170, "Epilogo ............. - 50 -", 11, "helv"),
    ])
    chapter_page(doc, 2, [(72, 100, "Capitulo 63: Contraataque", 20, "helv")])
    path = TMP / "indice-guiones-pagina.pdf"
    doc.save(path)
    book = convert.analyze(path)
    assert book.toc == [("Capitulo 63: Contraataque", 20), ("Capitulo 64: Victoria", 35), ("Epilogo", 50)], book.toc
    assert [plain(book.blocks[k].html) for k in book.candidates] == ["Capitulo 63: Contraataque"]


def test_printed_toc_promotes_body_size_headings_and_demotes_acts():
    """Strongest Exorcist 2-6 y Kage 5: títulos del índice impreso en letra de texto y sin negrita («Acto 1»,
    «Nota Final del Traductor – Falscher») pasan a heading; los «Acto N» repetidos por capítulo quedan como
    subtítulos, los capítulos como candidatos y la prosa normal no cambia."""
    doc = pymupdf.open()
    para = lambda y, t: [(92, y, line(t, 57), 11, "cour"),
                         (72, y + 14, line("sigue el parrafo del texto", 60), 11, "cour"),
                         (72, y + 28, "fin.", 11, "cour")]
    add_page(doc, 1, [
        (72, 100, "Contenido", 20, "hebo"),
        (72, 140, "Capitulo 1 .......... 2", 11, "helv"),
        (72, 160, "Acto 1 .......... 2", 11, "helv"),
        (72, 180, "Acto 2 .......... 3", 11, "helv"),
        (72, 200, "Capitulo 2 .......... 4", 11, "helv"),
        (72, 220, "Acto 1 .......... 4", 11, "helv"),
        (72, 240, "Nota Final del Traductor .......... 5", 11, "helv"),
    ])
    add_page(doc, 2, [(72, 120, "Capitulo 1", 11, "cour"), (72, 140, "Acto 1", 11, "cour")]
             + para(180, "Primera escena del primer capitulo")
             + [(72, 240, "Acto 1.", 11, "cour")])  # termina en punto: prosa, no título
    add_page(doc, 3, [(72, 120, "Acto 2", 11, "cour")] + para(160, "Segunda escena del primer capitulo"))
    add_page(doc, 4, [(72, 120, "Capitulo 2", 11, "cour"), (72, 140, "Acto 1", 11, "cour")]
             + para(180, "Primera escena del segundo capitulo"))
    add_page(doc, 5, [(72, 120, "Nota Final del Traductor - Falscher", 11, "cour")]
             + para(160, "Gracias por leer la traduccion del tomo"))
    path = TMP / "indice-cuerpo-actos.pdf"
    doc.save(path)
    book = convert.analyze(path)
    heads = [(plain(b.html), k in book.candidates) for k, b in enumerate(book.blocks) if b.kind == "heading"]
    assert heads == [
        ("Capitulo 1", True), ("Acto 1", False), ("Acto 2", False),
        ("Capitulo 2", True), ("Acto 1", False), ("Nota Final del Traductor - Falscher", True),
    ], heads
    assert any(b.kind == "p" and plain(b.html) == "Acto 1." for b in book.blocks)
    assert convert.is_subpart("Acto 1")


def test_chapters_without_keywords_before_late_chapter_zero():
    """Megami no Yuusha 6 (sin marcadores ni índice): los capítulos no llevan palabra clave y el único «Capítulo 0»
    está al final en un avance. Los títulos previos con prosa larga son capítulos; la portadilla sin prosa, no."""
    doc = pymupdf.open()
    long_prose = [(72, 150 + 14 * n, line(f"Linea {n} de la historia principal del capitulo", 58), 11, "cour")
                  for n in range(38)]
    add_page(doc, 1, [(150, 200, "Megami no Yuusha", 28, "hebo"), (170, 320, "- Volumen 6 -", 24, "helv")])
    titles = ["Hacer limpieza cuando la guerra ha terminado", "Horario Escolar", "Una gran historia de amor"]
    for n, title in enumerate(titles, 2):
        add_page(doc, n, [(72, 110, title, 20, "hebo")] + long_prose)
    # Más grande que los capítulos reales: prueba que no lo quita el filtro de heading_size
    add_page(doc, 5, [(72, 110, "Capitulo 0: Avance", 30, "hebo"),
                      (72, 160, "Avance breve de otra novela.", 11, "cour")])
    path = TMP / "capitulos-sin-clave.pdf"
    doc.save(path)
    book = convert.analyze(path)
    chapters = [plain(book.blocks[k].html) for k in book.candidates]
    assert chapters == titles + ["Capitulo 0: Avance"], chapters
    assert "Megami no Yuusha" not in chapters and "- Volumen 6 -" not in chapters


def test_separated_chapter_label_and_name_on_same_page_join():
    """Maryoku 6 (pág. 190): «Historia corta adicional» y «Juego de rol de mesa» separados en vertical en la misma
    página salían como dos capítulos; deben unirse en uno sin juntar apartados ni otro título con palabra clave."""
    doc = pymupdf.open()
    body = lambda y: [(92, y, line("Texto normal de la historia de esta pagina", 57), 11, "cour"),
                      (72, y + 14, "fin del parrafo.", 11, "cour")]
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "hebo")] + body(150))
    add_page(doc, 2, [(72, 120, "Historia corta adicional", 20, "hebo"),
                      (72, 220, "Juego de rol de mesa", 20, "hebo")] + body(270))
    add_page(doc, 3, [(72, 120, "Capitulo 2", 20, "hebo"), (72, 220, "Parte 1", 16, "hebo")] + body(270))
    add_page(doc, 4, [(72, 120, "Anexo", 20, "hebo"), (72, 220, "Epilogo: Despedida", 20, "hebo")] + body(270))
    path = TMP / "etiqueta-separada.pdf"
    doc.save(path)
    book = convert.analyze(path)
    page2 = [b for b in book.blocks if b.page == 2 and b.kind == "heading"]
    assert [plain(b.html) for b in page2] == ["Historia corta adicional: Juego de rol de mesa"], page2
    assert page2[0].rect[1] < 120 and page2[0].rect[3] > 220, page2[0].rect
    assert [plain(b.html) for b in book.blocks if b.page == 3 and b.kind == "heading"] == ["Capitulo 2", "Parte 1"]
    assert [plain(b.html) for b in book.blocks if b.page == 4 and b.kind == "heading"] == ["Anexo", "Epilogo: Despedida"]


def test_link_sections_keeps_prose_epilogue_with_single_url():
    """Mitsuha 1: «Epílogo 1» son varios párrafos de prosa del autor con una URL a una revista oficial;
    no debe proponerse como publicidad, mientras que una sección corta de redes sí."""
    doc = pymupdf.open()
    para = lambda y, t: [(92, y, line(t, 57), 11, "cour"),
                         (72, y + 14, line("sigue escribiendo el autor en este parrafo", 60), 11, "cour"),
                         (72, y + 28, "muchas gracias por leer.", 11, "cour")]
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv")] + para(150, "Comienza la aventura"))
    add_page(doc, 2, [(72, 100, "Epilogo 1", 20, "helv")]
             + para(140, "Hola a todos, gracias por leer este volumen")
             + para(195, "Trabaje mucho en la historia con el ilustrador")
             + para(250, "El manga salio en https://revista.ejemplo.jp/mitsuha")
             + para(305, "Espero que nos veamos pronto en el volumen dos")
             + para(360, "Tambien quiero agradecer a todo el equipo editorial")
             + para(415, "Fue un proceso divertido escribir sobre Mitsuha")
             + para(470, "Sin mas que decir, hasta la proxima ocasion")
             + para(525, "Muchas gracias de nuevo a todos los lectores")
             + [(72, 595, "Redes del grupo", 20, "helv"),
                (92, 635, "Siguenos en https://discord.gg/grupo y Patreon.", 11, "cour")])
    path = TMP / "epilogo-url.pdf"
    doc.save(path)
    book = convert.analyze(path)
    proposed = [plain(book.blocks[k].html) for k in convert.link_sections(book)]
    assert proposed == ["Redes del grupo"], proposed


def test_printed_toc_spaced_dots_and_pages_that_repeat_it():
    """Maryoku 1 A5 (el «Contenido» de write_pdf): índice con puntos espaciados («. . . . 219»). Una página que
    repite tres títulos del índice es otra lista (Eminence 7, pág. 7, la del original en inglés) y un enlace del
    índice («PATREON.COM/…», Mitsuha 11) es publicidad: ninguno de los dos pasa a título."""
    from types import SimpleNamespace as R

    assert convert._toc_entries([R(text="Historia extra: La aldea pionera . . . . . . . . 219")]) == [
        ("Historia extra: La aldea pionera", 219)]
    doc = pymupdf.open()
    add_page(doc, 1, [
        (72, 100, "Contenido", 20, "hebo"),
        (72, 140, "Prologo: Un comienzo . . . . . . . . 3", 11, "helv"),
        (72, 160, "Capitulo 1: La ciudad . . . . . . . . 4", 11, "helv"),
        (72, 180, "Historia extra: La aldea pionera . . . . . . . . 5", 11, "helv"),
        (72, 200, "patreon.com/grupo . . . . . . . . 6", 11, "helv"),
    ])
    add_page(doc, 2, [(72, 120, "Prologo: Un comienzo", 11, "cour"), (72, 140, "Capitulo 1: La ciudad", 11, "cour"),
                      (72, 160, "Historia extra: La aldea pionera", 11, "cour")])  # otra lista, no capítulos
    for n, title in enumerate(["Prologo: Un comienzo", "Capitulo 1: La ciudad", "Historia extra: La aldea pionera",
                               "patreon.com/grupo"], 3):
        add_page(doc, n, [(72, 120, title, 11, "cour"), (92, 160, line("Texto de la historia que sigue", 57), 11, "cour"),
                          (72, 174, "fin.", 11, "cour")])
    path = TMP / "indice-puntos-espaciados.pdf"
    doc.save(path)
    book = convert.analyze(path)
    heads = [(b.page, plain(b.html)) for b in book.blocks if b.kind == "heading"]
    assert heads == [(3, "Prologo: Un comienzo"), (4, "Capitulo 1: La ciudad"),
                     (5, "Historia extra: La aldea pionera")], heads


def test_late_keyword_guards_character_pages_and_smaller_subtitles():
    """Sin marcadores: la ficha «Personajes» con biografías antes del primer capítulo no pasa a capítulo aunque lleve
    prosa, y un subtítulo menor bajo «Prologo» en la misma página no se une a la etiqueta."""
    doc = pymupdf.open()
    long_prose = [(72, 150 + 14 * n, line(f"Linea {n} con la biografia de un personaje del libro", 58), 11, "cour")
                  for n in range(38)]
    add_page(doc, 1, [(72, 110, "Personajes", 20, "hebo")] + long_prose)
    add_page(doc, 2, [(72, 110, "Prologo", 24, "hebo"), (72, 200, "El lado de Selene", 16, "hebo"),
                      (92, 240, line("Texto del prologo que sigue", 57), 11, "cour"), (72, 254, "fin.", 11, "cour")])
    path = TMP / "personajes-y-prologo.pdf"
    doc.save(path)
    book = convert.analyze(path)
    heads = [(plain(b.html), k in book.candidates) for k, b in enumerate(book.blocks) if b.kind == "heading"]
    assert heads == [("Personajes", False), ("Prologo", True), ("El lado de Selene", False)], heads


def test_printed_toc_indented_entries_are_subtitles_and_shouts_are_prose():
    """El «Contenido» que escribe write_pdf (Maryoku 1 A5) cuelga los subtítulos sangrados bajo su capítulo: siguen
    siendo subtítulos. Una línea de diálogo que grita una entrada corta («¡VAN!», Easygoing 1 A5) es prosa."""
    doc = pymupdf.open()
    add_page(doc, 1, [
        (72, 100, "Contenido", 20, "hebo"),
        (72, 140, "Capitulo 1: La ciudad . . . . . . . . 2", 11, "helv"),
        (100, 160, "Lado de la bruja . . . . . . . . 2", 11, "helv"),
        (100, 180, "Van . . . . . . . . 3", 11, "helv"),
        (72, 200, "Capitulo 2: El bosque . . . . . . . . 3", 11, "helv"),
    ])
    text = lambda y: [(92, y, line("Texto de la historia que sigue", 57), 11, "cour"), (72, y + 14, "fin.", 11, "cour")]
    add_page(doc, 2, [(72, 110, "Capitulo 1: La ciudad", 20, "hebo")] + text(150)
             + [(72, 220, "Lado de la bruja", 11, "cour")] + text(260) + [(92, 320, "¡VAN!", 11, "cour")])
    add_page(doc, 3, [(72, 110, "Van", 11, "cour")] + text(150) + [(72, 220, "Capitulo 2: El bosque", 20, "hebo")]
             + text(260))
    path = TMP / "indice-sangrado.pdf"
    doc.save(path)
    book = convert.analyze(path)
    heads = [(plain(b.html), k in book.candidates) for k, b in enumerate(book.blocks) if b.kind == "heading"]
    assert heads == [("Capitulo 1: La ciudad", True), ("Lado de la bruja", False), ("Van", False),
                     ("Capitulo 2: El bosque", True)], heads
