import html
import io
import re
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
import pymupdf
from lnc.motor import convert

from tests.helpers import (
    PAGE_MARK,
    add_page,
    epub_file,
    epub_text,
    framed_pdf,
    jpeg,
    line,
    make_covers,
    make_novel,
    plain,
    sectioned_book,
    styled_book,
    time_ns,
    visible_window,
)

TMP = None


def test_epub_groups_table_blocks_and_keeps_row_marks():
    """La tabla comparte columnas y cada fila conserva su posición en el libro."""
    blocks = [
        convert.Block("heading", 1, "Entrada"),
        convert.Block("p", 2, "Campo | Nivel | Valor", align="table-head:anchos-20-30-50"),
        convert.Block("p", 3, "Estado | 5", align="table:unir-2-1"),
        convert.Block("p", 4, "Vacío", align="table"),
        convert.Block("p", 5, "Otra cabecera", align="table-head"),
        convert.Block("p", 5, "Fin de la entrada."),
        convert.Block("heading", 6, "Salida"),
        convert.Block("p", 7, "Final", align="table"),
        convert.Block("p", 7, "Fin de la salida."),
    ]
    book = convert.Book("Tablas", "", b"", blocks, [0, 6])
    ns = {"h": "http://www.w3.org/1999/xhtml"}
    for epub2 in (False, True):
        out = TMP / f"tablas-{2 if epub2 else 3}.epub"
        convert.write_epub(book, [(0, "Entrada"), (6, "Salida")], out, epub2=epub2, stamp=not epub2, contents=False)
        page = epub_file(out, "OEBPS/sec001.xhtml", marks=True)
        first, second = ET.fromstring(page).findall(".//h:table", ns)
        assert first.attrib["class"] == second.attrib["class"] == "tabla"
        assert "</table><table" not in page
        cols = first.findall("h:colgroup/h:col", ns)
        assert [col.get("style") for col in cols] == ["width: 20%", "width: 30%", "width: 50%"]
        head = first.find("h:thead/h:tr", ns)
        merged, short = first.findall("h:tbody/h:tr", ns)
        assert len(head) == len(short) == 3 and short[1].text is None and short[2].text is None
        assert merged[0].attrib == {"colspan": "2"} and len(merged) == 2
        if epub2:
            assert second.find("h:tbody/h:tr/h:th", ns).text == "Otra cabecera"
        else:
            assert [node.get("data-lnc") for node in (first, merged, short, second)] == ["1", "2", "3", "4"]
            tail = second.find("h:thead/h:tr", ns)
            for page_no, row in enumerate((head, merged, short, tail), 2):
                mark = row[0].find("h:span", ns)
                assert mark is not None and mark.get("id") == f"pg{page_no}"
                assert mark.get("{http://www.idpf.org/2007/ops}type") == "pagebreak"
        chapter2 = ET.fromstring(epub_file(out, "OEBPS/sec002.xhtml"))
        assert len(chapter2.findall(".//h:table/h:tbody/h:tr", ns)) == 1
        assert not convert.check_epub(out), convert.check_epub(out)


def test_epub_table_styles_follow_the_first_row():
    """La primera fila elige el estilo y las franjas cuentan solo las filas del cuerpo."""
    for style in convert.TABLE_STYLES:
        prefix = f"<tabla cabecera {style}>"
        align = convert.prefix_align(prefix)
        assert convert.align_prefix(align) == prefix
        assert convert.table_kept(convert.table_options(align)[1]) == [style]
    blocks = [convert.Block("p", 1, "Uno", align="table:compacta"),
              convert.Block("p", 1, "Cabecera", align="table-head:cebra"),
              convert.Block("p", 1, "Dos", align="table:juego"),
              convert.Block("p", 1, "Tres", align="table"),
              convert.Block("p", 1, "Cuatro", align="table"),
              convert.Block("p", 1, "Pantalla", align="table-head:juego")]
    out = TMP / "estilos-tabla.epub"
    convert.write_epub(convert.Book("Tablas", "", b"", blocks, []), [], out, contents=False)
    page = epub_file(out, "OEBPS/sec001.xhtml")
    assert re.findall(r'<table class="([^"]+)"', page) == ["tabla compacta", "tabla cebra", "tabla juego"]
    assert page.count('class="par"') == 1 and '<tr class="par"><td>Tres</td></tr>' in page
    css = epub_file(out, "OEBPS/style.css")
    assert "table.tabla th { background-color: rgba(128, 128, 128, 0.16);" in css
    assert "table.tabla.compacta th { font-size: 0.85em; padding: 0.1em 0.25em;" in css
    assert "table.tabla.cebra tr.par td { background-color: rgba(128, 128, 128, 0.07);" in css
    assert "table.tabla.juego th { border-color: #00219b; color: #ffffff;" in css
    assert not convert.check_epub(out), convert.check_epub(out)


def test_epub_table_rowspans_clip_and_keep_columns_and_borders():
    book = convert.Book("Tablas", "", b"", [convert.Block("p", 1, "Texto.")], [])
    text = ("<tabla alto-2>A | B\n<tabla>C\nSeparación.\n"
            "<tabla unir-2 alto-9 sin-abajo sin-derecha>Todo\n<tabla>\nSeparación.\n"
            "<tabla cabecera alto-2 sin-izquierda sin-verticales anchos-30-70>D | E\n<tabla>F")
    convert.edit_section(book, 0, 1, text, exact=True)
    out = TMP / "tablas-altas.epub"
    convert.write_epub(book, [], out, contents=False)
    ns = {"h": "http://www.w3.org/1999/xhtml"}
    first, full, head = ET.fromstring(epub_file(out, "OEBPS/sec001.xhtml")).findall(".//h:table", ns)
    row, below = first.findall("h:tbody/h:tr", ns)
    assert [(cell.text, cell.attrib) for cell in row] == [("A", {"rowspan": "2"}), ("B", {})]
    assert len(below) == 1 and below[0].text == "C"
    assert len(full.findall("h:colgroup/h:col", ns)) == 2
    row, empty = full.findall("h:tbody/h:tr", ns)
    assert len(empty) == 0 and row[0].attrib == {"colspan": "2", "rowspan": "2",
                                               "style": "border-bottom: 0; border-right: 0"}
    row, below = head.findall("h:tbody/h:tr", ns)
    assert row[0].tag == f"{{{ns['h']}}}th" and row[0].get("rowspan") == "2"
    assert below[0].attrib == {"style": "border-left: 0"}
    assert [col.get("style") for col in head.findall("h:colgroup/h:col", ns)] == ["width: 30%", "width: 70%"]
    assert not convert.check_epub(out), convert.check_epub(out)
    prefix = "<tabla unir-2 alto-2 sin-abajo>"
    assert convert.align_prefix(convert.prefix_align("<tabla alto-2 alto-3 sin-abajo unir-2>")) == prefix


def test_epub_has_series_metadata():
    ns = {"o": "http://www.idpf.org/2007/opf"}
    book = convert.analyze(make_novel())
    book.series, book.volume = "Mi Serie", "3"
    out = TMP / "serie.epub"
    convert.write_epub(book, [], out)
    with zipfile.ZipFile(out) as z:
        opf = ET.fromstring(z.read("OEBPS/content.opf"))
    metas = opf.findall("o:metadata/o:meta", ns)
    collection = [m for m in metas if m.get("property") == "belongs-to-collection"]
    assert len(collection) == 1 and collection[0].text == "Mi Serie", [(m.attrib, m.text) for m in metas]
    refined = {m.get("property"): m.text for m in metas if m.get("refines") == "#" + collection[0].get("id")}
    assert refined.pop("dcterms:identifier").startswith("urn:uuid:"), refined  # el mismo en todos los tomos
    assert refined == {"collection-type": "series", "group-position": "3"}, refined
    calibre = {m.get("name"): m.get("content") for m in metas if m.get("name", "").startswith("calibre:")}
    assert calibre == {"calibre:series": "Mi Serie", "calibre:series_index": "3"}, calibre
    book.series = ""
    convert.write_epub(book, [], out)
    with zipfile.ZipFile(out) as z:
        assert b"belongs-to-collection" not in z.read("OEBPS/content.opf")  # sin serie, nada


def test_counted_uses_singular_for_one():
    """«1 capítulo detectado», no «1 capítulos detectados»."""
    assert convert.counted(1, "capítulo detectado", "capítulos detectados") == "1 capítulo detectado"
    assert convert.counted(3, "capítulo detectado", "capítulos detectados") == "3 capítulos detectados"
    assert (convert.counted(0, "aviso"), convert.counted(1, "vez", "veces")) == ("0 avisos", "1 vez")


def test_typography_rae_style():
    cases = [
        ('Dijo "hola" y se fue...', "Dijo «hola» y se fue…"),
        ('“Hola" , dijo', "«Hola», dijo"),                      # comillas mezcladas y espacio antes de coma
        ('<i>"Hola</i>"', "<i>«Hola</i>»"),                     # la posición se mira a través de etiquetas
        ('"Ella dijo "ven" ayer"', "«Ella dijo “ven” ayer»"),   # comillas dentro de comillas
        ("Tom's 'casa'", "Tom’s ‘casa’"),                       # apóstrofo y comillas simples
        ("Espera─dijo  él .", "Espera—dijo él."),               # raya de caja, espacio doble y antes de punto
        ('"...Bueno"', "«…Bueno»"),
        ("«Ya» lo sé", "«Ya» lo sé"),                           # ya correcto: no cambia
        ("“Hola.”“Adiós.”", "«Hola.»«Adiós.»"),                 # cierre y apertura pegados
        ("Tom &amp; Jerry &lt;3", "Tom &amp; Jerry &lt;3"),     # no toca entidades
    ]
    for source, expected in cases:
        assert convert._typography(source) == expected, (source, convert._typography(source))


def test_write_epub_applies_typography_only_when_asked():
    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Cap 1"),
                                           convert.Block("p", 1, 'Dijo "hola"...')], [0])
    out = TMP / "tipografia.epub"
    convert.write_epub(book, [(0, "Cap 1")], out, typography=True)
    assert "Dijo «hola»…" in epub_text(out)
    convert.write_epub(book, [(0, "Cap 1")], out)
    assert 'Dijo "hola"...' in epub_text(out)


def test_epub_styles_and_print_typography():
    signatures = {"Clásico": ("serif", "justify"), "Moderno": ("sans-serif",), "Novela ligera": ("small-caps",)}
    for style, marks in signatures.items():
        out = TMP / f"estilo-{style}.epub"
        convert.write_epub(styled_book(), [(0, "Capítulo 3: La Guarida"), (4, "Epílogo")], out, style=style)
        css, text = epub_file(out, "OEBPS/style.css"), epub_text(out)
        assert all(m in css for m in marks), (style, css)
        for rule in ("hyphens: auto", "orphans", "widows", "h1 + p"):  # tipografía de libro, en todos
            assert rule in css, (style, rule)
        separator = "❖" if style == "Novela ligera" else "* * *"
        assert f'<p class="brk">{separator}</p>' in text, (style, separator)


def test_epub_landmarks_guide_and_contents_page():
    """Puntos de referencia del lector (portada, índice, inicio de la lectura), <guide> para Kindle y
    una página "Contenido" tras la portada con enlaces a capítulos y subtítulos."""
    ops, opf_ns = "{http://www.idpf.org/2007/ops}type", {"o": "http://www.idpf.org/2007/opf"}
    book = convert.analyze(make_novel())  # tiene "Inicio" (ilustración) antes del primer capítulo
    out = TMP / "navegacion.epub"
    convert.write_epub(book, [(book.candidates[0], "Capitulo 1: Inicio")], out)
    with zipfile.ZipFile(out) as z:
        nav = ET.fromstring(z.read("OEBPS/nav.xhtml"))
        opf = ET.fromstring(z.read("OEBPS/content.opf"))
        contents = z.read("OEBPS/contents.xhtml").decode()
        first_chapter = next(n for n in sorted(z.namelist()) if re.fullmatch(r"OEBPS/sec\d+\.xhtml", n)
                             and '<h1 id="titulo">' in z.read(n).decode())
    landmarks = next(e for e in nav.iter() if e.get(ops) == "landmarks")
    marks = {a.get(ops): a.get("href") for a in landmarks.iter() if a.get("href")}
    assert marks == {"cover": "cover.xhtml", "toc": "contents.xhtml",
                     "bodymatter": first_chapter.split("/")[-1]}, marks  # el primer capítulo, no "Inicio"
    guide = {r.get("type"): r.get("href") for r in opf.findall("o:guide/o:reference", opf_ns)}
    assert guide == {"cover": "cover.xhtml", "toc": "contents.xhtml", "text": marks["bodymatter"]}, guide
    spine = [r.get("idref") for r in opf.findall("o:spine/o:itemref", opf_ns)]
    assert spine[:3] == ["cover", "s0", "contents"], spine  # las láminas del principio, antes del índice
    assert 'href="' + marks["bodymatter"] + '"' in contents and "Capitulo 2: Final" in contents
    assert re.search(r'href="sec\d+\.xhtml#t\d+"', contents), contents  # subtítulos enlazados


def test_write_epub():
    book = convert.analyze(make_novel())
    chapters = [(i, plain(book.blocks[i].html)) for i in book.candidates]
    out = TMP / "novela.epub"
    convert.write_epub(book, chapters, out)
    with zipfile.ZipFile(out) as z:
        first = z.infolist()[0]
        assert first.filename == "mimetype" and first.compress_type == zipfile.ZIP_STORED
        assert z.read("mimetype") == b"application/epub+zip"
        names = z.namelist()
        assert "OEBPS/nav.xhtml" in names and "OEBPS/cover.jpg" in names
        sections = sorted(n for n in names if re.fullmatch(r"OEBPS/sec\d+\.xhtml", n))
        assert len(sections) == 3, sections  # Inicio (ilustración) + 2 capítulos
        for name in names:
            if name.endswith((".xhtml", ".opf", ".ncx", ".xml")):
                ET.fromstring(z.read(name))  # XML bien formado
        assert "Capitulo 1: Inicio" in z.read("OEBPS/nav.xhtml").decode()
        assert '<span class="num">Capitulo 2</span> <span class="name">Final</span>' in z.read(sections[2]).decode()
    assert not Path(f"{out}.tmp").exists()


def test_removed_subtitle_leaves_out_only_its_part():
    out = TMP / "quitar-subtitulo.epub"
    convert.write_epub(sectioned_book(), [(0, "Cap 1"), (6, "Cap 2")], out, removed=[2])
    text = epub_text(out)
    assert "Lado A" not in text and "Texto A." not in text, text
    assert all(x in text for x in ("Uno.", "Lado B", "Texto B.", "Cap 2", "Dos.")), text


def test_removed_chapter_takes_its_subtitles_and_index_entry():
    out = TMP / "quitar-capitulo.epub"
    convert.write_epub(sectioned_book(), [(6, "Cap 2")], out, removed=[0])
    text = epub_text(out)  # incluye nav.xhtml: tampoco debe estar en el índice
    assert not any(x in text for x in ("Cap 1", "Uno.", "Lado A", "Texto A.", "Lado B", "Texto B.")), text
    assert "Cap 2" in text and "Dos." in text, text


def test_epub_metadata_group_translator_synopsis():
    book = sectioned_book()
    book.publisher, book.translator, book.description = "Grupo & Co", "Ana", "Una bruja <muy> fuerte."
    out = TMP / "metadatos.epub"
    convert.write_epub(book, [(0, "Cap 1")], out)
    opf = epub_file(out, "OEBPS/content.opf")
    ET.fromstring(opf.encode())  # sigue siendo XML válido con & y <>
    assert "<dc:publisher>Grupo</dc:publisher>\n<dc:publisher>Co</dc:publisher>" in opf, opf  # uno por grupo
    assert '<dc:contributor id="trl">Ana</dc:contributor>' in opf and ">trl</meta>" in opf, opf
    assert "<dc:description>Una bruja &lt;muy&gt; fuerte.</dc:description>" in opf, opf


def full_book():
    """Libro con todo lo del EPUB de referencia (Date A Live 14, ZeePubs): láminas, prólogo con nota, capítulo con
    recuadro, palabras del autor y todos los datos de «Más datos…»."""
    B = convert.Block
    blocks = [B("image", 1, image=jpeg(300, 400)), B("heading", 2, "Prólogo: Estrellas"),
              B("p", 2, 'Texto<span class="nota">Una nota</span>.'), B("heading", 3, "Capítulo 1: Templo"),
              B("p", 3, "Más."), B("break", 3, "* * *"), B("p", 3, "① Opción", align="frame"),
              B("heading", 4, "Palabras del autor"), B("p", 4, 'Gracias<span class="nota">Otra</span>.')]
    book = convert.Book("Date A Live", "Koushi Tachibana", jpeg(300, 400), blocks, [1, 3, 7], series="Date A Live",
                        volume="14", translator="Jorelex & AddLu y Neo", publisher="DALT, EHJR",
                        description="**¿¡Haz que se enamore!?**\nSegundo *párrafo* con 3 * 4 y <etiqueta> & más.",
                        illustrator="Tsunako", original_title="デート・ア・ライブ")
    for name, value in (("subtitle", "Planet Mukuro"), ("franchise", "Date A Live Universo"), ("rating", "4,5"),
                        ("romaji_title", "Deeto a Raibu"), ("author_native", "橘 公司"), ("illustrator_native", "つなこ"),
                        ("epub_by", "Zhi"), ("distributor", "ZeePubs"), ("relay", "chn-ing: Inverse ★ Kurumi"),
                        ("isbn", "978-40-4070-695-5"), ("asin", "B01CZALD9Y"),
                        ("source_url", "https://datealivetranslation.blogspot.com/"),
                        ("links", "Date A Live Translations = https://datealivetranslation.blogspot.com/\n"
                                  "mal = ftp://algo\nhttps://yenpress.com"),
                        ("revised", "08.04.2026")):
        setattr(book, name, value)
    chapters = [(1, "Prólogo: Estrellas"), (3, "Capítulo 1: Templo"), (7, "Palabras del autor")]
    return book, chapters


def test_epub_metadata_complete():
    """Metadatos como el EPUB de referencia: una persona por nombre, títulos y autor en japonés, identificadores,
    colección dentro de colección, tipo, valoración y sinopsis con formato (escapada, sin perder lo suelto)."""
    book, chapters = full_book()
    out = TMP / "metadatos-completos.epub"
    convert.write_epub(book, chapters, out)
    opf = epub_file(out, "OEBPS/content.opf")
    ET.fromstring(opf.encode())
    for line in ('<dc:contributor id="trl">Jorelex</dc:contributor>', '<dc:contributor id="trl2">AddLu</dc:contributor>',  # noqa: F402 (tapa la ayuda line solo aquí)
                 '<dc:contributor id="trl3">Neo</dc:contributor>', '<meta refines="#mrk" property="role" '
                 'scheme="marc:relators">mrk</meta>', '<meta refines="#dst" property="role" scheme="marc:relators">dst',
                 "<dc:publisher>DALT</dc:publisher>\n<dc:publisher>EHJR</dc:publisher>",
                 '<meta refines="#title" property="alternate-script" xml:lang="ja">デート・ア・ライブ</meta>',
                 '<meta refines="#title" property="alternate-script" xml:lang="ja-Latn">Deeto a Raibu</meta>',
                 '<meta refines="#aut" property="alternate-script" xml:lang="ja">橘 公司</meta>',
                 '<meta refines="#ill" property="alternate-script" xml:lang="ja">つなこ</meta>',
                 '<dc:identifier id="isbn">urn:isbn:9784040706955</dc:identifier>',
                 'scheme="onix:codelist5">15</meta>', "urn:amazon:B01CZALD9Y",
                 '<dc:identifier id="fuente">https://datealivetranslation.blogspot.com/</dc:identifier>',
                 '<meta property="belongs-to-collection" id="coleccion" refines="#serie">Date A Live Universo</meta>',
                 "<dc:type>Novela ligera</dc:type>", '<meta name="calibre:rating" content="9"/>'):
        assert line in opf, (line, opf)
    description = re.search(r"<dc:description>(.*)</dc:description>", opf)[1]
    assert html.unescape(description) == ("<b>¿¡Haz que se enamore!?</b><br/>Segundo <i>párrafo</i> con 3 * 4 y "
                                          "&lt;etiqueta&gt; &amp; más."), description
    book.isbn, book.rating, book.book_type = "12345", "seis", "Manga"  # mal escritos: no salen
    convert.write_epub(book, chapters, out)
    opf = epub_file(out, "OEBPS/content.opf")
    assert "isbn" not in opf and "calibre:rating" not in opf and "<dc:type>Manga</dc:type>" in opf, opf
    assert convert._isbn("40-4070-695-x") == "404070695X" and convert._people(" , Ana ;") == ["Ana"]
    old = TMP / "metadatos-completos-epub2.epub"
    book.isbn = "9784040706955"
    convert.write_epub(book, chapters, old, epub2=True)
    opf = epub_file(old, "OEBPS/content.opf")
    assert '<dc:identifier opf:scheme="ISBN">9784040706955</dc:identifier>' in opf and "refines" not in opf, opf
    assert not convert.check_epub(old), convert.check_epub(old)


def test_epub_semantics_sections_and_landmarks():
    """Cada página dice qué es (epub:type y role): láminas como preliminares, prólogo, capítulo, palabras del autor
    como finales; los puntos de referencia y el índice del lector llevan todo. Apple Books usa las fuentes."""
    book, chapters = full_book()
    out = TMP / "semantica.epub"
    convert.write_epub(book, chapters, out, synopsis=True)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        pages = {n: z.read(n).decode() for n in names if n.endswith(".xhtml")}
        apple = z.read("META-INF/com.apple.ibooks.display-options.xml").decode()
    assert '<option name="specified-fonts">true</option>' in apple
    expected = {"sec001.xhtml": ('<body epub:type="frontmatter">', '<section aria-label="Ilustraciones">'),
                "sec002.xhtml": ('<body epub:type="bodymatter">', '<section epub:type="prologue" role="doc-prologue" '
                                 'aria-labelledby="titulo">'),
                "sec003.xhtml": ('<body epub:type="bodymatter">', 'epub:type="chapter" role="doc-chapter"'),
                "sec004.xhtml": ('<body epub:type="backmatter">', 'epub:type="afterword" role="doc-afterword"'),
                "sinopsis.xhtml": ('epub:type="abstract" role="doc-abstract"', "<p><b>¿¡Haz que se enamore!?</b></p>"),
                "cover.xhtml": ('epub:type="cover"', 'role="doc-cover"')}
    for name, parts in expected.items():
        for part in parts:
            assert part in pages["OEBPS/" + name], (name, part, pages["OEBPS/" + name])
    nav = pages["OEBPS/nav.xhtml"]
    order = re.findall(r'<li><a href="([^"#]+)">', nav.split("landmarks")[0])
    assert order == ["cover.xhtml", "sinopsis.xhtml", "sec001.xhtml", "contents.xhtml", "sec002.xhtml", "sec003.xhtml",
                     "sec004.xhtml"], order
    marks = dict(re.findall(r'<a epub:type="(\w+)" href="([^"]+)"', nav))
    assert marks == {"cover": "cover.xhtml", "toc": "contents.xhtml", "bodymatter": "sec002.xhtml",
                     "prologue": "sec002.xhtml", "afterword": "sec004.xhtml"}, marks
    spine = re.findall(r'<itemref idref="([^"]+)"', epub_file(out, "OEBPS/content.opf"))
    assert spine == ["cover", "synopsis", "s0", "contents", "s1", "s2", "s3"], spine
    assert "Cubierta" not in epub_file(out, "OEBPS/toc.ncx")  # el índice del PDF sigue siendo solo la lectura
    assert not convert.check_epub(out), convert.check_epub(out)
    kobo = TMP / "semantica.kepub.epub"
    convert.write_epub(book, chapters, kobo, kepub=True)
    assert '<body epub:type="bodymatter">\n<div id="book-columns">' in epub_file(kobo, "OEBPS/sec002.xhtml")
    old = TMP / "semantica-epub2.epub"
    convert.write_epub(book, chapters, old, epub2=True, synopsis=True)
    with zipfile.ZipFile(old) as z:
        assert not any("epub:type" in z.read(n).decode() or "<section" in z.read(n).decode()
                       for n in z.namelist() if n.endswith(".xhtml")), "EPUB 2 con semántica de EPUB 3"
    assert not convert.check_epub(old), convert.check_epub(old)
    book.description = ""
    convert.write_epub(book, chapters, out, synopsis=True)
    assert "sinopsis.xhtml" not in zipfile.ZipFile(out).namelist()  # sin sinopsis, sin página


def test_epub_title_page_logo_and_endnotes():
    """Página de título con ilustración, subtítulo, volumen, furigana, enlaces y fechas; logo en su página; notas al
    final con su vuelta y la llamada «❮01❯». Un enlace mal escrito sale como texto y un logo borrado no sale."""
    book, chapters = full_book()
    logo = TMP / "logo.png"
    pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 20), 1).save(logo)
    out = TMP / "pagina-de-titulo.epub"
    convert.write_epub(book, chapters, out, credits=True, title_image=convert.image_key(book.blocks[0].image),
                       logo=str(logo), endnotes=True,
                       note_style="❮01❯")
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        title = z.read("OEBPS/credits.xhtml").decode()
        notes = z.read("OEBPS/notas.xhtml").decode()
        prologue = z.read("OEBPS/sec002.xhtml").decode()
        nav = z.read("OEBPS/nav.xhtml").decode()
        opf = z.read("OEBPS/content.opf").decode()
    for part in ('<div class="tp-img"><img src="img/titulo.jpg" alt=""/></div>', '<section epub:type="titlepage"',
                 '>Date A Live<br/><span class="tp-sub">Planet Mukuro</span></h1>',
                 "Volumen 14<br/><small>[Novela ligera]</small>",
                 "<b>Autor:</b> <ruby>橘 公司<rp>(</rp><rt>Koushi Tachibana</rt><rp>)</rp></ruby>",
                 "<b>Traducción intermedia:</b> chn-ing: Inverse ★ Kurumi", "<b>Maquetación EPUB:</b> Zhi",
                 '<a href="https://datealivetranslation.blogspot.com/">Date A Live Translations</a>', "<p>mal</p>",
                 '<a href="https://yenpress.com">https://yenpress.com</a>', "<b>Última corrección:</b> 08.04.2026",
                 "EPUB creado el "):
        assert part in title, (part, title)
    assert "OEBPS/img/logo.png" in names and 'epub:type="colophon"' in epub_file(out, "OEBPS/logo.xhtml")
    assert '<li id="nota1"><p><a href="sec002.xhtml#ref1" role="doc-backlink">❮01❯</a> Una nota</p></li>' in notes
    assert '<li id="nota2"><p><a href="sec004.xhtml#ref2"' in notes and 'epub:type="endnotes"' in notes, notes
    assert 'href="notas.xhtml#nota1" id="ref1">❮01❯</a>' in prologue and "<aside" not in prologue, prologue
    assert '<a epub:type="endnotes" href="notas.xhtml">' in nav and '<a epub:type="titlepage"' in nav, nav
    spine = re.findall(r'<itemref idref="([^"]+)"', opf)
    assert spine == ["cover", "s0", "credits", "logo", "contents", "s1", "s2", "s3", "notas"], spine
    assert not convert.check_epub(out), convert.check_epub(out)
    logo.unlink()
    old = TMP / "pagina-de-titulo-epub2.epub"
    convert.write_epub(book, chapters, old, epub2=True, credits=True, logo=str(logo), endnotes=True)
    title = epub_file(old, "OEBPS/credits.xhtml")
    assert "<b>Autor:</b> Koushi Tachibana (橘 公司)" in title and "<ruby>" not in title, title
    assert "logo.xhtml" not in zipfile.ZipFile(old).namelist()  # el logo ya no está: sin página, sin error
    assert not convert.check_epub(old), convert.check_epub(old)


def test_epub_heading_font_separator_and_game_box():
    """Fuente de títulos aparte (Eagle Lake o un archivo propio, que si se borró no sale), Liberation Serif para el
    texto, separador escrito a mano y recuadros «Pantalla de juego»."""
    book, chapters = full_book()
    out = TMP / "estilo-referencia.epub"
    convert.write_epub(book, chapters, out, heading_font="Eagle Lake", font="Liberation Serif",
                       separator="※ ・ ※ ・ ※", box_style="Pantalla de juego")
    with zipfile.ZipFile(out) as z:
        names, css = z.namelist(), z.read("OEBPS/style.css").decode()
        chapter = z.read("OEBPS/sec003.xhtml").decode()
    assert "OEBPS/fonts/eaglelake.ttf" in names and "OEBPS/fonts/liberation-700-italic.ttf" in names, names
    assert 'font-family: "Titulos"' in css and 'src: url("fonts/eaglelake.ttf")' in css, css
    assert "box-shadow: 0 0 10px 1px #00219b" in css and "@media amzn-kf8" in css
    assert '<p class="brk">※ ・ ※ ・ ※</p>' in chapter and '<div class="marco">' in chapter, chapter
    convert.write_epub(book, chapters, out, heading_font="Lo que sea", separator="<b>~ ~</b>")
    with zipfile.ZipFile(out) as z:
        assert not any("fonts/" in n for n in z.namelist()) and "Titulos" not in z.read("OEBPS/style.css").decode()
        assert '<p class="brk">&lt;b&gt;~ ~&lt;/b&gt;</p>' in z.read("OEBPS/sec003.xhtml").decode()
    own = TMP / "Mi letra.ttf"
    own.write_bytes((convert.FONT_DIR / "eaglelake.ttf").read_bytes())
    convert.write_epub(book, chapters, out, heading_font=str(own))
    assert "OEBPS/fonts/titulos.ttf" in zipfile.ZipFile(out).namelist()
    assert not convert.check_epub(out), convert.check_epub(out)


def test_write_epub_reduces_embedded_fonts():
    """Las fuentes del EPUB se incrustan reducidas: pesan menos y conservan el cmap de los caracteres que aparecen
    en el texto, el índice, el título y las notas (incluidas mayúsculas, minúsculas y la puntuación del libro)."""
    text = 'Árbol niño «cita» — fin… ¡¿“”‘’ Última'
    book = convert.Book(text, text, b"", [convert.Block(0, 1, "Árbol niño «cita»"),
                                         convert.Block(1, 1, f'<p>{text} <span class="nota">Nota «final»…</span></p>')],
                        [0])
    out = TMP / "fuentes-reducidas.epub"
    convert.write_epub(book, [(0, text)], out, font="Liberation Serif", heading_font="Eagle Lake",
                       credits=True, synopsis=True, endnotes=True)
    with zipfile.ZipFile(out) as z:
        names, pages = z.namelist(), "".join(z.read(n).decode() for n in z.namelist() if n.endswith(".xhtml"))
        assert 'Nota «final»…' in pages and "OEBPS/notas.xhtml" in names, pages  # la nota se escribe
        for path in ("OEBPS/fonts/liberation-400-normal.ttf", "OEBPS/fonts/liberation-400-italic.ttf",
                     "OEBPS/fonts/eaglelake.ttf"):
            original = (convert.FONT_DIR / path.rsplit("/", 1)[1]).read_bytes()
            reduced = z.read(path)
            assert len(reduced) < len(original), (path, len(original), len(reduced))
            before, after = pymupdf.Font(fontbuffer=original), pymupdf.Font(fontbuffer=reduced)
            for ch in text + '«»—–…¡¿“”‘’ ':
                if before.has_glyph(ord(ch)):
                    assert after.has_glyph(ord(ch)), (path, ch)
        # interletraje y ligaduras siguen: GPOS/GSUB y la tabla kern que leen Kindle y Adobe
        from fontTools.ttLib import TTFont
        tables = TTFont(io.BytesIO(z.read("OEBPS/fonts/liberation-400-normal.ttf"))).keys()
        assert {"GPOS", "GSUB", "kern", "cmap"} <= set(tables), sorted(tables)
    assert not convert.check_epub(out), convert.check_epub(out)


def test_subset_font_keeps_rendered_pixels():
    """Reducir la fuente no cambia un píxel del texto dibujado, en redonda ni en cursiva."""
    text = 'Árbol niño «cita» — fin… ¡¿“”‘’'
    chars = convert._needed_chars([text])

    def render(data):
        doc = pymupdf.open()
        page = doc.new_page(width=300, height=100)
        page.insert_font(fontname="F0", fontbuffer=data)
        page.insert_text((10, 50), text, fontsize=20, fontname="F0")
        pix = page.get_pixmap(dpi=100, colorspace=pymupdf.csRGB, alpha=False)
        samples = pix.samples
        doc.close()
        return samples

    for name in ("liberation-400-normal.ttf", "liberation-400-italic.ttf"):
        original = (convert.FONT_DIR / name).read_bytes()
        reduced = convert._subset_font(original, chars)
        assert len(reduced) < len(original), name
        assert render(reduced) == render(original), name


def test_broken_subset_keeps_original_font():
    """Una fuente propia que fontTools no sabe reducir (rota) se escribe entera y se registra por qué: el EPUB se
    abre igual, solo ocupa un poco más."""
    import logging

    broken = TMP / "rota.ttf"
    broken.write_bytes((convert.FONT_DIR / "literata-400-normal.ttf").read_bytes()[:4000])  # cortada a medias
    records = []

    class Capture(logging.Handler):
        def emit(self, record):
            records.append(record)

    handler, logger = Capture(), convert.logger
    handler.setLevel(logging.INFO)
    logger.addHandler(handler)
    level = logger.level
    logger.setLevel(logging.INFO)
    try:
        out = TMP / "fuente-rota.epub"
        convert.write_epub(sectioned_book(), [(0, "Cap 1"), (6, "Cap 2")], out, font=str(broken))
    finally:
        logger.removeHandler(handler)
        logger.setLevel(level)
    assert zipfile.ZipFile(out).read("OEBPS/fonts/propia.ttf") == broken.read_bytes()
    assert any("Fuente sin reducir" in r.getMessage() for r in records), records


def test_epub_accessibility_metadata_and_alt_text():
    """EPUB 3 accesible: metadatos schema.org (modo visual y texto alternativo solo con ilustraciones) y cada
    ilustración con su descripción: la del usuario o «Ilustración de «capítulo»». En EPUB 2, sin metadatos."""
    pic = jpeg(300, 400)
    other = jpeg(320, 400)
    B = convert.Block
    book = convert.Book("Libro", "", pic, [B("image", 1, image=other), B("heading", 2, "Cap 1"), B("p", 2, "Texto."),
                                           B("image", 3, image=pic)], [1])
    out = TMP / "accesible.epub"
    convert.write_epub(book, [(1, "Cap <1>")], out, alts={convert.image_key(other): "Emilia & Subaru en el mercado"})
    opf = epub_file(out, "OEBPS/content.opf")
    ET.fromstring(opf.encode())
    pages = " ".join(epub_file(out, f"OEBPS/{n}") for n in ("sec001.xhtml", "sec002.xhtml"))
    plain = TMP / "sin-ilustraciones.epub"
    convert.write_epub(convert.Book("Libro", "", pic, book.blocks[1:3], [0]), [(0, "Cap 1")], plain)
    plain_opf = epub_file(plain, "OEBPS/content.opf")
    old = TMP / "epub2.epub"
    convert.write_epub(book, [(1, "Cap 1")], old, epub2=True)
    assert '<meta property="schema:accessMode">visual</meta>' in opf and "alternativeText" in opf, opf
    assert '<meta property="schema:accessibilityHazard">none</meta>' in opf and "conformsTo" not in opf
    assert 'alt="Emilia &amp; Subaru en el mercado"' in pages and 'alt="Ilustración de «Cap &lt;1&gt;»"' in pages, pages
    assert "visual" not in plain_opf and "alternativeText" not in plain_opf and "tableOfContents" in plain_opf
    assert "schema:" not in epub_file(old, "OEBPS/content.opf")
    assert not convert.check_epub(out), convert.check_epub(out)


def test_epubcheck_messages_in_spanish():
    """El informe JSON de EPUBCheck se lee como (gravedad, dónde, mensaje) en español."""
    from lnc.ventana import app

    data = {"messages": [{"severity": "ERROR", "message": "Falta el atributo «alt». ",
                          "locations": [{"path": "OEBPS/sec001.xhtml", "line": 12}]},
                         {"severity": "WARNING", "message": "Aviso", "locations": [{"path": "OEBPS/content.opf",
                                                                                     "line": -1}]},
                         {"severity": "FATAL", "message": "Roto"}]}
    assert app._epubcheck_messages(data) == [("Error", "OEBPS/sec001.xhtml, línea 12", "Falta el atributo «alt»."),
                                             ("Advertencia", "OEBPS/content.opf", "Aviso"), ("Error grave", "", "Roto")]


def test_window_epubcheck_asks_before_downloading():
    """Sin Java, un aviso dice cómo instalarlo; sin EPUBCheck, pregunta antes de descargar nada; el resultado se
    muestra en una lista o como «cumple el estándar»."""
    from lnc.ventana import app

    root, window = visible_window()
    told, asked, ran = [], [], []
    saved = app.shutil.which, app.messagebox.showinfo, app.messagebox.askyesno, window.run
    app.messagebox.showinfo = lambda title, message, **_: told.append(message)
    app.messagebox.askyesno = lambda title, message, **_: asked.append(message) or False
    window.run = lambda work, args, done, **options: ran.append(work) or True
    try:
        app.shutil.which = lambda name: None
        window.validate_epub(TMP / "libro.epub")
        app.shutil.which = lambda name: "java.exe"
        window.validate_epub(TMP / "libro.epub")  # sin el .jar: pregunta, y con «No» no descarga
        window.show_epubcheck(TMP / "libro.epub", [])
        clean = root.dialogs()[-1].findChildren(app.QLabel)[1].text()
        window.show_epubcheck(TMP / "libro.epub", [("Error", "OEBPS/sec001.xhtml", "Mal"), ("Advertencia", "", "Ojo")])
        status = window.status.text()
    finally:
        app.shutil.which, app.messagebox.showinfo, app.messagebox.askyesno, window.run = saved
        window.close()
    assert "Java" in told[0] and "33 MB" in asked[0] and ran == [], (told, asked, ran)
    assert clean == "Sin errores ni advertencias: el EPUB cumple el estándar.", clean
    assert status == "EPUBCheck: 1 error, 1 advertencia", status


def test_epubcheck_download_is_checked_and_replaced_whole():
    """La descarga de EPUBCheck se compara con el resumen del oficial antes de descomprimirla (Java ejecutaría lo
    que traiga), y se pone en su sitio de una vez: un corte a mitad dejaba el .jar sin sus bibliotecas."""
    import io

    from lnc.ventana import app

    inside = f"epubcheck-{app.EPUBCHECK_VERSION}/"
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr(inside + "epubcheck.jar", b"jar")
        z.writestr(inside + "lib/otra.jar", b"lib")
    folder = TMP / "epubcheck-descarga"
    (folder / inside).mkdir(parents=True, exist_ok=True)
    (folder / inside / "epubcheck.jar").write_bytes(b"a medias")  # un corte anterior: sin lib/
    saved = app.urllib.request.urlopen, app.epubcheck.EPUBCHECK_SHA256
    app.urllib.request.urlopen = lambda url, timeout: io.BytesIO(data.getvalue())
    try:
        try:
            app._download_epubcheck(folder)
            refused = ""
        except RuntimeError as e:
            refused = str(e)
        kept = (folder / inside / "epubcheck.jar").read_bytes()
        app.epubcheck.EPUBCHECK_SHA256 = app._epubcheck_digest(zipfile.ZipFile(io.BytesIO(data.getvalue())))
        jar = app._download_epubcheck(folder)
    finally:
        app.urllib.request.urlopen, app.epubcheck.EPUBCHECK_SHA256 = saved
    assert "no coincide" in refused and kept == b"a medias", (refused, kept)
    assert Path(jar).read_bytes() == b"jar" and (folder / inside / "lib" / "otra.jar").is_file(), jar
    assert sorted(p.name for p in folder.iterdir()) == [inside.rstrip("/")], list(folder.iterdir())  # sin restos


def test_epub_png_cover_is_jpeg_and_identifier_is_stable():
    """Una portada PNG (ilustración con transparencia) se guarda como JPEG de verdad en cover.jpg; exportar
    el mismo libro dos veces da el mismo identificador, y otro libro, otro."""
    png = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 60), True).tobytes("png")
    book = convert.Book("Libro", "Autora", png, [convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Uno.")],
                        [0], series="Serie", volume="1")
    uids = []
    for name, title in (("uno", "Libro"), ("dos", "Libro"), ("tres", "Otro libro")):
        book.title = title
        out = TMP / f"portada-{name}.epub"
        convert.write_epub(book, [(0, "Cap 1")], out)
        with zipfile.ZipFile(out) as z:
            assert z.read("OEBPS/cover.jpg")[:3] == b"\xff\xd8\xff"
        uids.append(re.search(r'<dc:identifier id="uid">([^<]+)<', epub_file(out, "OEBPS/content.opf"))[1])
    assert uids[0] == uids[1] != uids[2] and uids[0].startswith("urn:uuid:"), uids


def test_kepub_wraps_sentences_and_keeps_text():
    book = convert.Book("Libro", "", jpeg(60, 80), [
        convert.Block("heading", 1, "Capítulo 1: Inicio"),
        convert.Block("p", 1, "Hola. ¿Vienes? Tom &amp; Jerry <i>dijo algo. Y más</i> fin"),
        convert.Block("p", 1, "Sin punto final")], [0])
    plain, kobo = TMP / "normal.epub", TMP / "kobo.kepub.epub"
    convert.write_epub(book, [(0, "Capítulo 1: Inicio")], plain)
    convert.write_epub(book, [(0, "Capítulo 1: Inicio")], kobo, kepub=True)
    assert convert.check_epub(kobo) == [], convert.check_epub(kobo)
    with zipfile.ZipFile(plain) as a, zipfile.ZipFile(kobo) as b:
        before, after = a.read("OEBPS/sec001.xhtml").decode(), b.read("OEBPS/sec001.xhtml").decode()
    text = lambda s: " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s)).split())
    assert text(before) == text(after), (before, after)
    ids = re.findall(r'class="koboSpan" id="(kobo\.\d+\.\d+)"', after)
    assert len(ids) == len(set(ids)) >= 6, ids
    assert '<span class="koboSpan" id="kobo.2.1">Hola. </span>' in after, after
    assert re.search(r'<i><span class="koboSpan" id="kobo\.2\.\d+">dijo algo\. </span>', after), after
    assert 'id="book-columns"' in after and 'id="book-inner"' in after, after
    assert all("koboSpan" in p for p in re.findall(r"<p[^>]*>.*?</p>", after)), after
    assert convert._sentences("Uno. Dos... ¿Tres? «Cuatro.» cinco") == ["Uno. ", "Dos... ", "¿Tres? ",
                                                                        "«Cuatro.» ", "cinco"]


def test_check_epub_reports_problems():
    out = TMP / "revisar.epub"
    convert.write_epub(sectioned_book(), [(0, "Cap 1"), (6, "Cap 2")], out)
    assert convert.check_epub(out) == []
    broken = TMP / "roto.epub"
    with zipfile.ZipFile(out) as src, zipfile.ZipFile(broken, "w") as dst:
        for name in src.namelist():
            data = PAGE_MARK.sub("", src.read(name).decode()).encode()
            if name == "OEBPS/sec001.xhtml":
                data = data.replace(b"<p>Uno.</p>", b'<p>Uno &amp; <img src="img/no.jpg" alt=""/></p><p>sin cerrar')
            if name == "OEBPS/sec002.xhtml":
                data = re.sub(rb"<p>.*?</p>", b"", data)
            dst.writestr(name, data)
    problems = convert.check_epub(broken)
    assert any("sec001.xhtml: XML no válido" in p for p in problems), problems
    assert "Capítulo vacío: Cap 2" in problems, problems
    empty_part = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Parte uno"),
                                                 convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Ya.")], [0, 1])
    convert.write_epub(empty_part, [(0, "Parte uno"), (1, "Cap 1")], out)
    assert convert.check_epub(out) == []  # una portadilla vacía es a propósito


def test_check_epub_finds_wrong_image_type_local_anchor_and_mimetype():
    """Un PNG guardado como .jpg, un enlace «#ancla» a nada en el mismo archivo y un mimetype comprimido
    que no va el primero: problemas que los lectores no perdonan."""
    blocks = [convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Uno."),
              convert.Block("image", 1, image=jpeg(10, 10))]
    out = TMP / "revisar-tipos.epub"
    convert.write_epub(convert.Book("Libro", "", jpeg(10, 10), blocks, [0]), [(0, "Cap 1")], out)
    assert convert.check_epub(out) == [], convert.check_epub(out)
    png = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 4, 4), False).tobytes("png")
    broken = TMP / "revisar-tipos-roto.epub"
    with zipfile.ZipFile(out) as src, zipfile.ZipFile(broken, "w", zipfile.ZIP_DEFLATED) as dst:
        for name in sorted(src.namelist(), key=lambda n: n == "mimetype"):  # mimetype al final
            data = src.read(name)
            if name == "OEBPS/img/b00002.jpg":
                data = png
            if name == "OEBPS/sec001.xhtml":
                data = data.replace(b"Uno.</p>", b'<a href="#nada">Uno.</a></p>')
            dst.writestr(name, data)
    problems = convert.check_epub(broken)
    assert "img/b00002.jpg no es una imagen JPEG, aunque así se declara" in problems, problems
    assert "sec001.xhtml: enlace roto a #nada" in problems, problems
    assert any(p.startswith("El archivo mimetype no va el primero") for p in problems), problems


def accessibility_epub(path, version, body, lang="", metadata=""):
    """EPUB mínimo de un solo XHTML para las pruebas de check_accessibility."""
    lang_attr = f' lang="{lang}" xml:lang="{lang}"' if lang else ""
    page = ('<?xml version="1.0" encoding="utf-8"?>\n'
            f'<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"{lang_attr}>'
            f'<head><title>Libro</title></head><body>{body}</body></html>')
    opf = ('<?xml version="1.0" encoding="utf-8"?>\n'
           f'<package xmlns="http://www.idpf.org/2007/opf" version="{version}" unique-identifier="id">\n'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/">'
           '<dc:identifier id="id">x</dc:identifier><dc:title>Libro</dc:title><dc:language>es</dc:language>'
           f'{metadata}</metadata>\n'
           '<manifest><item id="sec" href="sec001.xhtml" media-type="application/xhtml+xml"/></manifest>\n'
           '<spine><itemref idref="sec"/></spine></package>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:'
                   'tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type='
                   '"application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/sec001.xhtml", page)


def test_check_accessibility_reports_problems():
    """Los cinco avisos de accesibilidad de un EPUB 3: sin idioma, un título que salta de h1 a h3, una imagen sin
    alt, notas e índice sin role (uno por archivo y tipo, no por elemento) y sin schema:accessMode."""
    out = TMP / "accesibilidad-avisos.epub"
    accessibility_epub(out, "3.0", '<h1>Cap 1</h1><h3>Sub</h3><img src="img/foto.jpg"/>'
                        '<p><a epub:type="noteref" href="#n1">1</a> y <a epub:type="noteref" href="#n2">2</a></p>'
                        '<aside epub:type="footnote" id="n1">Nota</aside>')
    assert convert.check_accessibility(out) == [
        "sec001.xhtml: sin idioma (lang)",
        "sec001.xhtml: el título salta de h1 a h3",
        "sec001.xhtml: imagen sin texto alternativo (img/foto.jpg)",
        'sec001.xhtml: epub:type="noteref" sin role (los lectores de pantalla usan role)',
        'sec001.xhtml: epub:type="footnote" sin role (los lectores de pantalla usan role)',
        "Faltan los metadatos de accesibilidad (schema:accessMode)"], convert.check_accessibility(out)


def test_check_accessibility_accepts_correct_epub():
    """Un EPUB 3 correcto no da avisos: idioma, alt (aunque sea vacío, decorativo), h1 seguido de h2, role en las
    notas y schema:accessMode."""
    out = TMP / "accesibilidad-correcta.epub"
    accessibility_epub(out, "3.0", '<h1>Cap 1</h1><h2>Sub</h2><img src="img/foto.jpg" alt=""/>'
                        '<p><a epub:type="noteref" role="doc-noteref" href="#n1">1</a></p>'
                        '<aside epub:type="footnote" role="doc-footnote" id="n1">Nota</aside>',
                        lang="es", metadata='<meta property="schema:accessMode">textual</meta>')
    assert convert.check_accessibility(out) == []


def test_check_accessibility_reads_epub_type_as_tokens():
    """epub:type puede ser una lista («footnote rearnote»): se compara por tokens y el aviso nombra el token."""
    out = TMP / "accesibilidad-tokens.epub"
    accessibility_epub(out, "3.0", '<h1>Cap 1</h1><h2>Sub</h2>'
                        '<aside epub:type="footnote rearnote" id="n1">Nota</aside>',
                        lang="es", metadata='<meta property="schema:accessMode">textual</meta>')
    assert convert.check_accessibility(out) == [
        'sec001.xhtml: epub:type="footnote" sin role (los lectores de pantalla usan role)']


def test_check_accessibility_accepts_generated_epub_and_epub2():
    """El EPUB 3 y el EPUB 2 que escribe la app, con ilustración y nota, no dan avisos: alt, idioma, títulos en
    orden, role en las notas y el índice, y los metadatos de accesibilidad del EPUB 3."""
    doc = pymupdf.open()
    cw = 11 * 0.6
    x = 92 + len("Primera linea del capitulo con su nota") * cw
    add_page(doc, 1, [
        (72, 100, "Capitulo 1: Inicio", 20, "helv"),
        (92, 140, line("Primera linea del capitulo con su nota", 57), 11, "cour"),
        (x, 137, "1", 7, "cour"),
        (x + 7 * 0.6, 140, ". Fin.", 11, "cour"),
        (72, 720, "1 Una nota al pie.", 9, "cour"),
    ])
    body = [(92, 150, line("Texto encima de la ilustracion", 57), 11, "cour"),
            (72, 164, line("que sigue en la segunda linea", 60), 11, "cour"),
            (72, 178, "fin.", 11, "cour")]
    page = add_page(doc, 2, body)
    art = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 85), False)
    art.clear_with(120)
    page.insert_image(page.rect, pixmap=art, keep_proportion=False, overlay=False)
    path = TMP / "accesibilidad.pdf"
    doc.save(path)
    book = convert.analyze(path)
    chapters = [(k, convert._plain(book.blocks[k])) for k in book.candidates]
    for epub2 in (False, True):
        out = TMP / ("accesibilidad-3.epub" if not epub2 else "accesibilidad-2.epub")
        convert.write_epub(book, chapters, out, epub2=epub2)
        text = epub_text(out)
        assert '<img src="img/' in text and 'id="ref1"' in text, (epub2, text)  # ilustración y nota de verdad
        assert convert.check_epub(out) == [], (epub2, convert.check_epub(out))
        assert convert.check_accessibility(out) == [], (epub2, convert.check_accessibility(out))
    final = TMP / "accesibilidad-3-notas-finales.epub"
    convert.write_epub(book, chapters, final, endnotes=True)
    assert "OEBPS/notas.xhtml" in zipfile.ZipFile(final).namelist(), zipfile.ZipFile(final).namelist()
    assert convert.check_accessibility(final) == [], convert.check_accessibility(final)


def test_epub_keeps_frame_alignment_and_lists():
    """Lo que el editor guarda como «<marco centro>» o «<lista decimal>» sale en el EPUB: el párrafo centrado dentro
    de su recuadro y los elementos seguidos del mismo estilo en una sola lista, y vuelve igual al texto del editor."""
    import zipfile

    book = convert.analyze(framed_pdf())
    start = book.candidates[0] + 1
    lines = convert.section_text(book, start, len(book.blocks)).split("\n\n")
    lines[2] = lines[2].replace("<marco>", "<marco centro>")
    lines[5:6] = ["<lista decimal>Primero", "<lista decimal>Segundo", "<lista circle>Suelto"]
    convert.edit_section(book, start, len(book.blocks), "\n\n".join(lines))
    assert [b.align for b in book.blocks[start + 1:start + 3]] == ["frame", "frame-center"]
    assert convert.section_text(book, start, len(book.blocks)).split("\n\n")[:8] == lines[:8]
    out = TMP / "recuadro-listas.epub"
    convert.write_epub(book, [(book.candidates[0], "Capitulo 1")], out)
    with zipfile.ZipFile(out) as z:
        page = next(z.read(n).decode() for n in z.namelist() if n.endswith(".xhtml") and b"Lorna" in z.read(n))
    assert '<p class="sub center">' in page and page.count('<div class="marco">') == 2, page
    assert ('<ol class="lista" style="list-style-type: decimal">\n<li>Primero</li>\n<li>Segundo</li>\n</ol>\n'
            '<ul class="lista" style="list-style-type: circle">\n<li>Suelto</li>\n</ul>') in page, page
    assert convert.check_epub(out) == [], convert.check_epub(out)


def test_epub_extras_pages_classes_fonts_metadata():
    blocks = [convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Uno."),
              convert.Block("p", 1, "Querida Ana:", align="center"), convert.Block("p", 2, "【Habilidad adquirida】"),
              convert.Block("heading", 2, "Parte 1"), convert.Block("p", 3, "Tres.")]
    book = convert.Book("Libro", "Tappei Nagatsuki", b"", blocks, [0], illustrator="Otsuka", proofreader="HaruK",
                        subjects="Fantasía, Isekai", date="2014", original_title="Re:Zero")
    out = TMP / "extras.epub"
    convert.write_epub(book, [(0, "Cap 1")], out, breaks=[4], font="Literata", reading=True)
    sec, nav = epub_file(out, "OEBPS/sec001.xhtml", marks=True), epub_file(out, "OEBPS/nav.xhtml")
    opf, css = epub_file(out, "OEBPS/content.opf"), epub_file(out, "OEBPS/style.css")
    assert '<p class="center">Querida Ana:</p>' in sec and '<p class="status">' in sec, sec
    assert "<h2" not in sec and "Parte 1" not in sec, sec  # el apartado va como separador
    assert 'id="pg1"' in sec and 'id="pg2"' in sec and 'id="pg3"' in sec, sec
    assert 'epub:type="page-list"' in nav and 'href="sec001.xhtml#pg3"' in nav, nav
    assert ">ill</meta>" in opf and ">pfr</meta>" in opf and "Nagatsuki, Tappei" in opf, opf
    assert "<dc:subject>Isekai</dc:subject>" in opf and "<dc:date>2014</dc:date>" in opf and "Re:Zero" in opf, opf
    assert '@font-face' in css and 'font-family: "Literata"' in css, css
    with zipfile.ZipFile(out) as z:
        assert sum(n.endswith(".ttf") for n in z.namelist()) == 4
    assert "min</span>" in epub_file(out, "OEBPS/contents.xhtml")
    assert convert.check_epub(out) == []
    old = TMP / "epub2.epub"
    convert.write_epub(book, [(0, "Cap 1")], old, epub2=True)
    opf2 = epub_file(old, "OEBPS/content.opf")
    assert 'version="2.0"' in opf2 and "refines" not in opf2 and 'opf:role="aut"' in opf2, opf2
    assert 'properties=' not in opf2 and "nav.xhtml" not in opf2  # EPUB 2: el índice es toc.ncx
    ET.fromstring(opf2.encode())


def test_epub2_files_are_xhtml_11_without_nav():
    """EPUBCheck daba unos 85 errores por libro con «EPUB 2»: DOCTYPE de HTML5 en vez del de XHTML 1.1,
    <meta charset> (no existe en XHTML 1.1) y nav.xhtml con <nav epub:type>, que EPUB 2 no tiene: su índice es toc.ncx."""
    B = convert.Block
    book = convert.Book("Libro", "Autora", jpeg(300, 400), [B("heading", 1, "Cap 1"), B("p", 1, 'Texto<span class="nota">una nota</span>.')], [0])
    for contents in (True, False):
        out = TMP / f"epub2-{contents}.epub"
        convert.write_epub(book, [(0, "Cap 1")], out, epub2=True, contents=contents, credits=True)
        with zipfile.ZipFile(out) as z:
            names = z.namelist()
            pages = {n: z.read(n).decode() for n in names if n.endswith(".xhtml")}
            opf = z.read("OEBPS/content.opf").decode()
        assert "OEBPS/nav.xhtml" not in names and "nav.xhtml" not in opf, (names, opf)
        for name, text in pages.items():
            assert ('<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">'
                    in text), (name, text[:200])
            assert "<meta charset" not in text and 'http-equiv="Content-Type"' in text and "epub:" not in text, name
            ET.fromstring(text.encode())
        toc = '<reference type="toc" title="Índice" href="contents.xhtml"/>'
        assert (toc in opf) == contents and ('type="toc"' in opf) == contents, opf
        assert not convert.check_epub(out), convert.check_epub(out)
    epub3 = TMP / "epub3.epub"
    convert.write_epub(book, [(0, "Cap 1")], epub3)
    assert "<!DOCTYPE html>" in epub_file(epub3, "OEBPS/sec001.xhtml") and "OEBPS/nav.xhtml" in zipfile.ZipFile(epub3).namelist()


def test_contents_subtitles_hang_from_chapter_and_sit_left():
    """En «Contenido» los subtítulos cuelgan de su capítulo con una raya a la izquierda, como las flechas de la
    lista de la ventana; en el texto van a la izquierda: centrados bajo un título centrado se confundían con él.
    Sin la opción «Índice», no hay página «Contenido» (el índice del lector, nav, sigue)."""
    B = convert.Block
    book = convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1: Uno"), B("p", 1, "Texto."),
                                          B("heading", 1, "Lado de la bruja"), B("p", 1, "Más.")], [0])
    out = TMP / "contenido-subtitulos.epub"
    convert.write_epub(book, [(0, "Capítulo 1: Uno")], out, style="Novela ligera")
    css, page = epub_file(out, "OEBPS/style.css"), epub_file(out, "OEBPS/contents.xhtml")
    bare = TMP / "sin-contenido.epub"
    convert.write_epub(book, [(0, "Capítulo 1: Uno")], bare, contents=False)
    with zipfile.ZipFile(bare) as z:
        names = z.namelist()
    assert re.search(r"ol\.toc ol \{[^}]*border-left", css) and re.search(r"\nh2 \{ text-align: left", css), css
    assert "<ol><li><a" in page and "Lado de la bruja" in page, page
    assert "OEBPS/contents.xhtml" not in names and "OEBPS/nav.xhtml" in names, names
    assert convert.check_epub(out) == [] and convert.check_epub(bare) == []


def test_window_cover_row_and_contents_option():
    """La lista empieza por «Portada»: elegirla muestra su página del PDF y la portada del EPUB, y no cuenta como
    fila del libro. La casilla «Índice» de la barra decide si el EPUB lleva la página «Contenido». Bajo la portada,
    la fila «Contenido»: muestra el índice impreso del PDF y la página del EPUB con los títulos de la lista, y un
    clic en su tipo la pone o la quita, como la casilla."""
    from lnc.ventana import app
    from PySide6.QtWidgets import QCheckBox
    root, window = visible_window()
    window.pdf = TMP / f"portada-{time_ns()}.pdf"
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo 1: Uno", 20, "helv")])
    add_page(doc, 2, [(72, 100, "Contents", 20, "helv"), (72, 140, "Capitulo 1: Uno ..... 1", 11, "helv")])
    doc.save(window.pdf)
    cover = pymupdf.open(window.pdf)[0].get_pixmap(dpi=30).tobytes("jpg")
    window.show_book(convert.Book("Libro", "", cover, [convert.Block("heading", 1, "Capítulo 1: Uno"),
                                                      convert.Block("p", 1, "Texto.")], [0]))
    window.tree.set("0", "title", "Capítulo 1: El comienzo")  # renombrado en la lista: así va al índice
    toc = window.tree.topLevelItem(1)
    toc_row = [toc.text(n) for n in range(4)]
    window.tree.setCurrentItem(toc)
    root.update()
    toc_shown = window.pdf_page, window.epub_caption.text()
    with pymupdf.open(window.preview_path) as epub:
        epub.layout(width=300, height=500)
        toc_text = epub.load_page((1, 0)).get_text()
    window.contents_var.set(False)  # la casilla: la fila pasa a «Quitar»
    root.update()
    toc_off, toc_epub = toc.text(0), window.epub_view.message
    window.contents_var.set(True)
    first = window.tree.topLevelItem(0)
    row = [first.text(n) for n in range(3)]
    children = window.tree.get_children()
    window.tree.setCurrentItem(first)
    root.update()
    shown = window.epub_caption.text(), window.pdf_page, window.tree.selection()
    box = next(b for b in window.options_row.findChildren(QCheckBox) if b.text() == "Índice")
    default = window.write_options()["contents"]
    box.click()
    off = window.write_options()["contents"]
    window.close()
    assert row == ["Portada", "Portada", ""] and app.COVER not in children and children[0] == "0", (row, children)
    assert shown == ("EPUB · portada", 0, ()), shown
    assert default is True and off is False, (default, off)
    assert toc_row == ["Índice", "Contenido", "", "2"] and app.CONTENTS not in children, toc_row
    assert toc_shown[0] == 1 and "Contenido" in toc_text and "El comienzo" in toc_text, (toc_shown, toc_text)
    assert toc_off == "Quitar" and "sin" in toc_epub, (toc_off, toc_epub)


def test_custom_font_is_embedded():
    """Una fuente propia (.ttf/.otf) va dentro del EPUB; si el archivo desaparece, la ventana vuelve a la del
    lector y lo dice."""
    import shutil
    font = TMP / "Mi Letra.ttf"
    shutil.copy(convert.FONT_DIR / "bitter-400-normal.ttf", font)
    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Cap 1"), convert.Block("p", 1, "Uno.")], [0])
    out = TMP / "fuente.epub"
    convert.write_epub(book, [(0, "Cap 1")], out, font=str(font))
    css = epub_file(out, "OEBPS/style.css")
    with zipfile.ZipFile(out) as z:
        names = [n for n in z.namelist() if n.startswith("OEBPS/fonts/")]
    assert names == ["OEBPS/fonts/propia.ttf"] and css.count("@font-face") == 1, (names, css)
    assert 'font-family: "Mi Letra"' in css and convert.check_epub(out) == [], css
    root, window = visible_window()
    window.show_book(book)
    window.apply_state({"font": "Mi Letra.ttf", "font_file": str(font)})
    box = window.font_box  # la «Letra:» de la barra de abajo
    shown, option = box.currentText(), window.write_options()["font"]
    window.apply_state({"font": "Otra.ttf", "font_file": str(TMP / "Otra.ttf")})
    fallback, status = window.font_var.get(), window.status.text()
    picked = []
    for answer in (str(font), ""):  # elegir el archivo; después, cancelar: se queda la anterior
        window.ask_font_file = lambda: answer
        box.setCurrentText("Otra…")
        box.activated.emit(box.currentIndex())
        picked.append((window.font_var.get(), box.currentText()))
    window.close()
    assert picked == [("Mi Letra.ttf", "Mi Letra.ttf")] * 2, picked
    assert shown == "Mi Letra.ttf" and option == str(font), (shown, option)
    assert fallback == "Del lector" and "Otra.ttf" in status, (fallback, status)


def test_text_cover():
    """Portada dibujada: JPEG de 1200×1800, otro color con otra serie, y un título larguísimo no falla."""
    book = convert.Book("Re:Zero", "Tappei Nagatsuki", b"", [], [], series="Re:Zero", volume="3")
    cover = convert.text_cover(book)
    pix = pymupdf.Pixmap(cover)
    other = convert.text_cover(convert.Book("Re:Zero", "Tappei Nagatsuki", b"", [], [], series="Otra", volume="3"))
    long = convert.text_cover(convert.Book("Título " * 45, "", b"", [], []))
    assert cover[:3] == b"\xff\xd8\xff" and (pix.width, pix.height) == (1200, 1800), (pix.width, pix.height)
    assert other != cover and long[:3] == b"\xff\xd8\xff"
    root, window = visible_window()
    window.pdf = make_covers()
    window.show_book(convert.analyze(window.pdf))
    window.set_cover(("text", ""))
    label, drawn = window.cover_label.text(), window.book.cover
    window.close()
    assert label == "Portada: con título" and drawn[:3] == b"\xff\xd8\xff", label


def test_kepub_option_profiles_and_names():
    from lnc.ventana import app

    assert app._epub_name("C:/x/Libro", True) == "C:/x/Libro.kepub.epub"
    assert app._epub_name("C:/x/Libro.epub", True) == "C:/x/Libro.kepub.epub"
    assert app._epub_name("C:/x/Libro.KEPUB.epub", False) == "C:/x/Libro.epub"
    assert app._epub_name("Vol. 1", False) == "Vol. 1.epub"
    assert app.PROFILES["Kobo"]["kepub"] and not app.PROFILES["Kindle"]["kepub"]
    assert app.PROFILES["Kindle"]["shrink_size"] == 1600 and not app.PROFILES["Kindle"]["gray"]
    assert all("kepub" in p for name, p in app.PROFILES.items() if name != "Personalizado")
    assert app._write_options({"kepub": True})["kepub"] and not app._write_options({})["kepub"]
    assert "kepub" in app.INHERITED and "kepub" in sys.modules["lnc.ventana.options"].BOOK_KEYS


def test_analyze_reads_epub():
    """Un EPUB se lee por su HTML (read_epub): cada archivo es una sección con el nombre de su índice, con la cursiva
    y la ilustración; la marca de página al principio del párrafo no entra en el texto editable."""
    pdf = TMP / "Ida y vuelta - Volumen 2.pdf"
    make_novel().replace(pdf)
    book = convert.analyze(pdf)
    epub = TMP / "Ida y vuelta - Volumen 2 (LNC).epub"
    convert.write_epub(book, [(k, convert._plain(book.blocks[k])) for k in book.candidates], epub)
    again = convert.analyze(epub)
    titles = [again.blocks[k].title for k in again.candidates]
    assert titles[-2:] == ["Capitulo 1: Inicio", "Capitulo 2: Final"], titles
    assert "Ella penso <i>que era tarde.</i>" in [b.html for b in again.blocks], [b.html for b in again.blocks][:8]
    assert any(b.kind == "image" for b in again.blocks)
    assert not any(convert._plain(b) == "Capitulo 1" for b in again.blocks), "el número quedó como párrafo"


def test_window_result_dialog_shows_accessibility_warnings():
    """«EPUB listo» cuenta los avisos de accesibilidad aparte (el libro abre igual) y «Ver» despliega la lista."""
    from PySide6.QtWidgets import QLabel, QPlainTextEdit, QPushButton

    out = TMP / "resultado-accesible.epub"
    accessibility_epub(out, "3.0", '<h1>Cap 1</h1><img src="img/foto.jpg"/>')
    root, window = visible_window()
    window.result_dialog(str(out))
    dialog = window.result_window
    listing = next(w for w in dialog.findChildren(QPlainTextEdit))
    hidden_before = listing.isHidden()
    next(b for b in dialog.findChildren(QPushButton) if b.text() == "Ver").click()
    labels = [w.text() for w in dialog.findChildren(QLabel)]
    shown, text = listing.isVisible(), listing.toPlainText()
    window.close()
    assert dialog.windowTitle() == "EPUB listo", dialog.windowTitle()
    assert any(t.startswith("Accesibilidad: 3 avisos") for t in labels), labels
    assert hidden_before and shown and "imagen sin texto alternativo" in text, text


def test_check_epub_validates_html_and_unmanifested_xhtml():
    """check_epub valida el XML de archivos .html/.htm declarados como application/xhtml+xml y avisa
    en español de archivos XHTML presentes en el zip que no están en el manifiesto."""
    cont = '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
    opf = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>T</dc:title><dc:identifier id="id">x</dc:identifier><dc:language>es</dc:language></metadata>'
           '<manifest><item id="c" href="c.html" media-type="application/xhtml+xml"/></manifest>'
           '<spine><itemref idref="c"/></spine></package>')
    # 1. c.html con XML roto
    p1 = TMP / "html_roto.epub"
    with zipfile.ZipFile(p1, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", cont)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/c.html", "<html><body><p>sin cerrar<br></body></html>")
    probs1 = convert.check_epub(p1)
    assert any("c.html: XML no válido" in pr for pr in probs1), probs1

    # 2. archivo .xhtml huérfano en el zip no declarado en content.opf
    p2 = TMP / "xhtml_huerfano.epub"
    with zipfile.ZipFile(p2, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", cont)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/c.html", '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body><p>ok</p></body></html>')
        z.writestr("OEBPS/extra.xhtml", '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body><p>huérfano</p></body></html>')
    probs2 = convert.check_epub(p2)
    assert any("OEBPS/extra.xhtml no está en el manifiesto" in pr for pr in probs2), probs2
