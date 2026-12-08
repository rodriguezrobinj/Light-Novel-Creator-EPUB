import re
import xml.etree.ElementTree as ET
import zipfile
import pymupdf
from lnc.motor import convert

from tests.helpers import (
    epub_file,
    epub_text,
    faithful_chapters,
    jpeg,
    kadokawa_epub,
    make_novel,
    sigil_epub,
    time_ns,
    visible_window,
)

TMP = None


def test_faithful_tables_group_new_rows_and_keep_source_anchors():
    """Las filas nuevas se agrupan y las que conservan su origen llevan el ancla a la celda."""
    src = sigil_epub(TMP / "sigil-tablas.epub")
    book = convert.analyze(src)
    existing = next(k for k, b in enumerate(book.blocks) if b.html == "Quinto párrafo.")
    origin = book.blocks[existing].src
    convert.edit_section(book, existing, existing + 1, "<tabla>Valor | 10", exact=True)
    assert book.blocks[existing].src == origin
    convert.edit_section(book, existing + 1, existing + 1, "<tabla>Otro | 20\n<tabla cabecera juego>Fin | 30", exact=True)
    # Las filas quedan seguidas en el libro aunque sus archivos sean distintos.
    start = existing - 1
    assert book.blocks[start].kind == "heading" and book.blocks[start - 1].src[0] != origin[0]
    convert.edit_section(book, start, existing, "", exact=True)
    convert.edit_section(book, start, start, "<tabla cabecera cebra>Campo | Valor\n<tabla>Nivel | 5\n<tabla>Fuerza | 8",
                         exact=True)
    out = TMP / "sigil-tablas-editadas.epub"
    convert.write_epub(book, faithful_chapters(book), out, style=convert.ORIGINAL, contents=False, stamp=True)
    ns = {"h": "http://www.w3.org/1999/xhtml"}
    page = ET.fromstring(epub_file(out, "OEBPS/Text/capitulo01.xhtml"))
    table, = page.findall(".//h:table", ns)
    head = table.find("h:thead/h:tr", ns)
    first, second = table.findall("h:tbody/h:tr", ns)
    assert table.attrib == {"class": "tabla cebra", "data-lnc": str(start)}
    assert head[0].text == "Campo" and first.get("data-lnc") == str(start + 1)
    assert second.attrib == {"class": "par", "data-lnc": str(start + 2)}
    page = ET.fromstring(epub_file(out, "OEBPS/Text/capitulo02.xhtml", marks=True))
    table, game = page.findall(".//h:table", ns)
    row, new = table.findall("h:tbody/h:tr", ns)
    mark = row[0].find("h:span", ns)
    assert mark is not None and mark.get("id") == "pg9" and mark.tail == "Valor"
    assert new[0].text == "Otro" and game.find("h:thead/h:tr/h:th", ns).text == "Fin"
    assert not page.findall(".//h:p", ns)
    css = epub_file(out, "OEBPS/lnc/estilo.css")
    assert "table.tabla.compacta" in css and "table.tabla.cebra tr.par" in css and "table.tabla.juego" in css
    assert not convert.check_epub(out), convert.check_epub(out)


def test_faithful_table_rowspan_keeps_the_anchor_on_its_own_row():
    src = sigil_epub(TMP / "sigil-tabla-alta.epub")
    book = convert.analyze(src)
    k = next(k for k, b in enumerate(book.blocks) if b.html == "Quinto párrafo.")
    convert.edit_section(book, k, k, "<tabla alto-2>A | B", exact=True)
    convert.edit_section(book, k + 1, k + 2, "<tabla>C", exact=True)
    out = TMP / "sigil-tabla-alta-editada.epub"
    convert.write_epub(book, faithful_chapters(book), out, style=convert.ORIGINAL, contents=False)
    ns = {"h": "http://www.w3.org/1999/xhtml"}
    root = ET.fromstring(epub_file(out, "OEBPS/Text/capitulo02.xhtml", marks=True))
    first, second = root.findall(".//h:table/h:tbody/h:tr", ns)
    assert [(cell.text, cell.get("rowspan")) for cell in first] == [("A", "2"), ("B", None)]
    assert len(second) == 1
    mark = second[0].find("h:span", ns)
    assert mark is not None and mark.get("id") == "pg9" and mark.tail == "C"
    assert not convert.check_epub(out), convert.check_epub(out)


def test_faithful_table_in_a_list_item_and_marks_with_their_namespace():
    """Una fila que era un <li> va dentro de un <li> (un <ul> solo admite <li>), y la marca de página que se lleva a
    la celda conserva el xmlns de su elemento: sin él, el XHTML no se podía leer."""
    src = sigil_epub(TMP / "sigil-tabla-lista.epub")
    with zipfile.ZipFile(src) as z:
        files = {n: z.read(n) for n in z.namelist()}
    page = files["OEBPS/Text/capitulo02.xhtml"].decode()
    page = page.replace('<p><span epub:type="pagebreak" id="pg9" title="9"></span>Quinto párrafo.</p>',
                        '<ul><li>Uno</li><li>Dos</li></ul>\n'
                        '  <p xmlns:y="urn:y"><span y:kind="page" id="pg7"></span>Sexto.</p>')
    files["OEBPS/Text/capitulo02.xhtml"] = page.encode()
    with zipfile.ZipFile(src, "w") as z:
        for n, data in files.items():
            z.writestr(n, data, compress_type=zipfile.ZIP_STORED if n == "mimetype" else zipfile.ZIP_DEFLATED)
    book = convert.analyze(src)
    one = next(k for k, b in enumerate(book.blocks) if b.html == "Uno")
    sixth = next(k for k, b in enumerate(book.blocks) if b.html == "Sexto.")
    convert.edit_section(book, one, one + 1, "<tabla>Uno | 1", exact=True)
    convert.edit_section(book, sixth, sixth + 1, "<tabla>Sexto | 6", exact=True)
    out = TMP / "sigil-tabla-lista-editada.epub"
    convert.write_epub(book, faithful_chapters(book), out, style=convert.ORIGINAL, contents=False)
    text = epub_file(out, "OEBPS/Text/capitulo02.xhtml")
    ns = {"h": "http://www.w3.org/1999/xhtml"}
    root = ET.fromstring(text)  # sin el xmlns:y en la celda, falla aquí
    items = root.findall(".//h:ul/h:li", ns)
    assert len(items) == 2 and items[0].find("h:table", ns) is not None, text
    assert not root.findall(".//h:ul/h:table", ns)
    mark = next(e for e in root.iter() if e.get("id") == "pg7")
    assert mark.get("{urn:y}kind") == "page"
    assert not convert.check_epub(out), convert.check_epub(out)


def test_faithful_index_drops_links_to_removed_anchors():
    """Un párrafo borrado en el editor se lleva su marca de página (<span epub:type="pagebreak" id="pg9">): su
    entrada de la lista de páginas del nav se quita, y la de un subtítulo borrado también (y su lista, vacía). Antes quedaban como
    enlaces rotos (check_epub, Eminence 7: 26). Las demás entradas siguen."""
    src = sigil_epub(TMP / "Sigil paginas.epub")
    with zipfile.ZipFile(src) as z:
        files = {n: z.read(n) for n in z.namelist()}
    nav = files["OEBPS/Text/nav.xhtml"].decode()
    nav = nav.replace("</body>", '<nav epub:type="page-list" hidden=""><ol><li><a href="capitulo02.xhtml#pg9">9</a>'
                                 '</li><li><a href="capitulo01.xhtml#encabezado">1</a></li></ol></nav>\n</body>')
    files["OEBPS/Text/nav.xhtml"] = nav.encode()
    with zipfile.ZipFile(src, "w") as z:
        for n, data in files.items():
            z.writestr(n, data, compress_type=zipfile.ZIP_STORED if n == "mimetype" else zipfile.ZIP_DEFLATED)
    book = convert.analyze(src)
    k = next(n for n, b in enumerate(book.blocks) if "Quinto" in b.html)
    convert.edit_section(book, k, k + 1, "")
    h = next(n for n, b in enumerate(book.blocks) if b.kind == "heading" and "Parte uno" in b.html)
    convert.edit_section(book, h, h + 1, "")
    out = TMP / "Sigil paginas (LNC).epub"
    chapters = [(c, book.blocks[c].title) for c in book.candidates if book.blocks[c].kind == "heading"]
    convert.write_epub(book, chapters, out, style=convert.ORIGINAL, typography=False, contents=False,
                       separator="Imagen del original")
    written = epub_file(out, "OEBPS/Text/nav.xhtml")
    problems = [p for p in convert.check_epub(out) if "enlace roto" in p]
    assert not problems, problems
    assert not re.search(r"<ol>\s*</ol>", written), written  # sin entradas, sin su lista
    assert "#pg9" not in written and "#p1" not in written, written
    assert 'href="capitulo01.xhtml#encabezado">1<' in written and 'href="capitulo02.xhtml">Capítulo 2' in written, written


def test_faithful_epub_pages_without_index_entry_continue_their_chapter():
    """Un EPUB japonés de Kadokawa (陰の実力者になりたくて！ 07): cada página es un archivo con el nombre del libro
    como <title>, y salían 44 «capítulos» con ese nombre. Los del índice son los capítulos (con su nombre) y la
    página siguiente, sin entrada ni título propio, es su texto. El dibujo repetido (区切り) es un separador, no una
    ilustración. El EPUB que sale lo deja todo en su sitio."""
    src = kadokawa_epub(TMP / "Kadokawa.epub")
    book = convert.analyze(src)
    titles = [book.blocks[c].title for c in book.candidates]
    kinds = [b.kind for b in book.blocks]
    out = TMP / "Kadokawa (LNC).epub"
    convert.write_epub(book, [(c, book.blocks[c].title) for c in book.candidates], out, style=convert.ORIGINAL,
                       separator="Imagen del original", typography=False, contents=False)
    assert titles == ["序章 春", "一章 夏"], titles
    assert kinds.count("break") == 3 and kinds.count("image") == 2, kinds
    assert book.candidates[1] > kinds.index("break"), book.candidates  # el texto de p-002 va en el primer capítulo
    assert not convert.check_epub(out), convert.check_epub(out)
    assert epub_file(out, "item/xhtml/p-002.xhtml").count("kugiri.jpg") == 2
    # en vertical (de derecha a izquierda): sale en horizontal, con las páginas de izquierda a derecha y el
    # separador (una raya vertical) girado; sin la opción, como el original
    with zipfile.ZipFile(out) as z:
        opf, css = z.read("item/standard.opf").decode(), z.read("item/lnc/estilo.css").decode()
        cut = pymupdf.Pixmap(z.read("item/image/kugiri.jpg"))
    kept = TMP / "Kadokawa vertical.epub"
    convert.write_epub(book, [(c, book.blocks[c].title) for c in book.candidates], kept, style=convert.ORIGINAL,
                       separator="Imagen del original", typography=False, contents=False, horizontal=False)
    with zipfile.ZipFile(kept) as z:
        vertical_opf = z.read("item/standard.opf").decode()
    assert book.vertical and 'page-progression-direction="ltr"' in opf and "horizontal-tb" in css, opf
    assert cut.width > cut.height, (cut.width, cut.height)
    assert 'page-progression-direction="rtl"' in vertical_opf, vertical_opf


def kadokawa_fixed_epub(path):
    """kadokawa_epub con su primera página de maquetación fija: la ilustración en un <svg width="100%"> con viewBox
    y un viewport de 1441×2048."""
    src = kadokawa_epub(path.with_name(path.stem + " base.epub"))
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" version="1.1" xmlns:xlink="http://www.w3.org/1999/xlink" '
           'width="100%" height="100%" viewBox="0 0 1441 2048"><image width="1441" height="2048" '
           'xlink:href="../image/t1.jpg"/></svg>')
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(path, "w") as out:
        for info in z.infolist():
            data = z.read(info)
            if info.filename.endswith("p-001.xhtml"):
                data = re.sub(rb"<p><img[^>]*/></p>", svg.encode(), data).replace(
                    b"</head>", b'<meta name="viewport" content="width=1441, height=2048"/></head>')
            out.writestr(info, data)
    return path


def test_window_fixed_layout_epub_preview_matches_original_and_device():
    """Re Zero 1 (Kadokawa): la sección que empieza en la primera página del EPUB perdía esa página en la vista
    previa (se saltaba como si fuera la portada de la app) y el original iba una página por detrás; y la página de
    maquetación fija salía a su tamaño (716×1024, la ilustración pequeña en una esquina), no en la pantalla del
    celular. Ahora la primera página es la ilustración, el original la acompaña y se ve encajada en el celular."""
    from lnc.ventana import app
    from PySide6.QtGui import QColor
    root, window = visible_window()
    window.pdf = kadokawa_fixed_epub(TMP / "Kadokawa movil.epub")
    window.device_var.set("Móvil")
    window.show_book(convert.analyze(window.pdf))
    window.tree.selection_set("0")
    root.update()
    first = window.epub_load(0)
    pictured = bool(first.get_image_info()) and not first.get_text().strip()
    shot = window.device_image(first, False)
    width, height = app.DEVICES["Móvil"]
    middle = QColor(shot.pixel(shot.width() // 2, shot.height() // 2)).lightness()
    pages = [(window.epub_page, window.pdf_page)]
    while window.epub_page < window.epub_pages - 1:
        window.epub_step(1)
        pages.append((window.epub_page, window.pdf_page))
    window.close()
    assert pictured, first.get_text()
    assert abs(shot.width() / shot.height() - width / height) < 0.02, (shot.width(), shot.height())
    assert middle < 100, middle  # la ilustración (gris oscuro) llena el centro, no una esquina
    assert pages[0] == (0, 0) and pages[1][1] == 1, pages


def test_window_epub_illustration_preview_skips_app_cover():
    """Ilustración de un libro leído de un EPUB: la vista previa la escribe sin el EPUB de origen (portada de la app
    en cover.xhtml) y solo saltaba la portada de la copia fiel (lnc/portada.xhtml): salía «1/2», la portada antes de
    la ilustración. Ahora es «1/1», la ilustración."""
    root, window = visible_window()
    window.pdf = kadokawa_epub(TMP / "Kadokawa ilustración.epub")
    window.show_book(convert.analyze(window.pdf))
    image = next(str(n) for n, b in enumerate(window.book.blocks) if b.kind == "image" and window.tree.exists(str(n)))
    window.tree.selection_set(image)
    root.update()
    pages = window.epub_pages
    first = window.epub_load(0)
    text = first.get_text().strip()
    pictured = bool(first.get_image_info()) and not text
    window.close()
    assert pages == 1 and pictured, (pages, text)


def test_editor_original_marks_japanese_paragraphs():
    """«Editar texto…» de un EPUB japonés (陰の実力者 07): el panel Original no recuadraba uno de cada cuatro
    párrafos. Sin espacios, el párrafo entero era una «palabra» y search_for no la halla si cruza de línea; con
    el furigana en línea («溢あふれ») igual. Ahora se recuadra entero, en todas sus líneas; «「ん？」», que sale
    en cualquier página, ya no lleva el párrafo a otra."""
    from lnc.ventana import app
    long = "体の中の血が<ruby>全<rt>すべ</rt></ruby>て<ruby>溢<rt>あふ</rt></ruby>れてしまったような錯覚に陥る。" * 6
    src = kadokawa_epub(TMP / "Kadokawa largo base.epub")
    out = TMP / "Kadokawa largo.epub"
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(out, "w") as copy:
        for info in z.infolist():
            data = z.read(info)
            if info.filename.endswith("p-004.xhtml"):
                data = re.sub(rb"<p>.*</p>", f"<p>「ん？」</p><p>{long}</p><p>次の段落はここから。</p>".encode(), data)
            copy.writestr(info, data)
    book = convert.analyze(out)
    with convert.open_pdf(out) as doc:
        k = next(k for k, b in enumerate(book.blocks) if "錯覚" in b.html)
        page = app._epub_block_page(book, doc, k - 1)  # «「ん？」»: la página del párrafo largo que le sigue
        box = app.TextEditor.find_box(doc[page], book.blocks[k])
        line = doc[page].search_for("次の段落")[0].height
    assert box is not None and box.height > 3 * line, (box, line)


def test_window_original_page_with_a_sentence_of_the_next_chapter_goes_to_its_own():
    """Re:Zero 1 (EPUB japonés): con el capítulo 1 elegido, ◀ del original a una página del prólogo con una frase
    que también está en el capítulo 1 dejaba la fila en el capítulo 1 y el EPUB en su final. Un párrafo solo cuenta
    en las páginas de su archivo: la fila pasa al prólogo."""
    src = kadokawa_epub(TMP / "Kadokawa frase base.epub")
    out = TMP / "Kadokawa frase.epub"
    same = "<p>同じ一文がどちらの章にも出てくる。</p>"
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(out, "w") as copy:
        for info in z.infolist():
            data = z.read(info)
            if info.filename.endswith(("p-002.xhtml", "p-004.xhtml")):
                data = data.replace(b'<div class="main">', b'<div class="main">' + same.encode())
            copy.writestr(info, data)
    root, window = visible_window()
    window.pdf = out
    window.show_book(convert.analyze(out))
    blocks = window.book.blocks
    second = str(window.book.candidates[1])
    window.tree.selection_set(second)
    root.update()
    page = next(b.page - 1 for b in blocks if b.src and b.src[0].endswith("p-002.xhtml"))  # texto del prólogo
    window.pdf_page = page
    window.follow_original()
    chosen = window.tree.selection()[0]
    window.close()
    assert chosen == str(window.book.candidates[0]), (chosen, page)


def test_window_repeated_paragraph_in_a_file_keeps_original_and_epub_together():
    """Re:Zero 1, 奥付: «Ｒｅ：ゼロ…１» abre la sección y vuelve a salir en su 2.ª página. Esa página del original
    llevaba el EPUB a su página 1 (se tomaba la primera aparición) y la página del EPUB que la tiene empezaba en el
    párrafo de después. Cada aparición cuenta en su sitio."""
    src = kadokawa_epub(TMP / "Kadokawa repetido base.epub")
    out = TMP / "Kadokawa repetido.epub"
    same = "<p>同じ題名がもう一度ここに出てくる</p>"
    filler = [f"<p>{n}番目の段落はこのページを埋めるための長い文章です。</p>" for n in range(60)]
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(out, "w") as copy:
        for info in z.infolist():
            data = z.read(info)
            if info.filename.endswith("p-004.xhtml"):
                # 21 párrafos llenan la página: la repetición abre la siguiente
                data = re.sub(rb"<p>.*</p>", (same + "".join(filler[:21]) + same + "".join(filler[21:])).encode(), data)
            copy.writestr(info, data)
    from lnc.ventana import app
    root, window = visible_window()
    window.pdf = out
    window.show_book(convert.analyze(out))
    blocks = window.book.blocks
    first, second = [k for k, b in enumerate(blocks) if "同じ題名" in b.html]
    window.tree.selection_set(str(window.book.candidates[1]))
    root.update()
    key = app._match_key(convert._plain(blocks[second]))
    pages = [n for n in range(window.pdf_doc.page_count) if key in app._match_key(window.pdf_doc[n].get_text())]
    at = window.block_at_original(pages[-1])
    firsts = window.epub_firsts()
    window.close()
    assert len(pages) == 2 and at == second, (at, first, second, pages)
    assert second in firsts or any(a < second < b for a, b in zip(firsts, firsts[1:])), firsts
    assert sorted(firsts) == firsts and firsts.count(first) <= 1, firsts


def test_translated_japanese_epub_keeps_original_page():
    """陰の実力者 07: traducido del japonés, el original (en japonés) ya no tenía el texto de los párrafos y el
    editor y las vistas previas iban a la primera página del archivo. Se busca el texto que se leyó (Block.orig)."""
    src = kadokawa_epub(TMP / "Kadokawa traducido base.epub")
    out = TMP / "Kadokawa traducido.epub"
    filler = [f"<p>{n}番目の段落はこのページを埋めるための長い文章です。</p>" for n in range(60)]
    with zipfile.ZipFile(src) as z, zipfile.ZipFile(out, "w") as copy:
        for info in z.infolist():
            data = z.read(info)
            if info.filename.endswith("p-004.xhtml"):
                data = re.sub(rb"<p>.*</p>", "".join(filler).encode(), data)
            copy.writestr(info, data)
    from lnc.ventana import app
    root, window = visible_window()
    window.pdf = out
    book = convert.analyze(out)
    k = next(k for k, b in enumerate(book.blocks) if "40番目" in b.html)
    start = max(c for c in book.candidates if c <= k)
    end = next((c for c in book.candidates if c > k), len(book.blocks))
    lines = convert.section_text(book, start, end).split("\n\n")
    convert.edit_section(book, start, end, "\n\n".join(
        f"Párrafo {n} traducido al español." if "番目" in line else line for n, line in enumerate(lines)))
    window.show_book(book)
    window.tree.selection_set(str(start))
    root.update()
    doc = window.pdf_doc
    page = next(n for n in range(doc.page_count) if "40番目" in doc[n].get_text())
    found = app._epub_block_page(book, doc, k)
    box = app.TextEditor.find_box(doc[page], book.blocks[k])
    at = window.block_at_original(page)
    window.close()
    assert "español" in book.blocks[k].html and found == page, (found, page)
    assert box is not None
    assert at is not None and start < at <= k and "español" in book.blocks[at].html, at


def test_fixed_layout_illustration_fills_its_original_page():
    """Página de maquetación fija (Kadokawa): la ilustración es un <svg width="100%" height="100%"> con su viewBox.
    En la vista «Original» MuPDF la dibujaba pequeña en la esquina de arriba de una página grande; ahora la llena."""
    fixed = kadokawa_fixed_epub(TMP / "Kadokawa fija con svg.epub")
    with convert.open_pdf(fixed) as doc:
        page = doc[0].rect
        box = pymupdf.Rect(doc[0].get_image_info()[0]["bbox"])
    assert box.width > 0.9 * page.width and box.height > 0.9 * page.height, (box, page)


def test_faithful_single_quoted_attributes_are_tags():
    """Un EPUB con atributos entre comillas simples (<p class='no-indent'>, válidos en XHTML): el editor enseñaba la
    etiqueta como texto, la escrita a mano en «Código HTML» tampoco valía y write_epub fallaba (TypeError) con un
    párrafo así. Ahora se leen como las de comillas dobles; lo no tocado sigue igual en el EPUB."""
    from lnc.editor import editor
    src = sigil_epub(TMP / "Sigil comillas base.epub")
    quoted = TMP / "Sigil comillas.epub"
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(quoted, "w") as zo:
        for info in zi.infolist():
            data = zi.read(info)
            if info.filename.endswith("capitulo01.xhtml"):
                data = re.sub(rb'<(p|i|span) class="([^"]*)"', rb"<\1 class='\2'", data)
            zo.writestr(info, data)
    book = convert.analyze(quoted)
    k = next(n for n, b in enumerate(book.blocks) if b.src and b.src[0].endswith("capitulo01.xhtml")
             and b.opening.startswith("<p class"))
    end = next(c for c in book.candidates if c > k)
    lines = convert.section_text(book, k, end).split("\n\n")
    out = TMP / "Sigil comillas (LNC).epub"
    convert.write_epub(book, [(c, book.blocks[c].title) for c in book.candidates], out, style=convert.ORIGINAL)
    with zipfile.ZipFile(quoted) as z:
        before = z.read("OEBPS/Text/capitulo01.xhtml")
    with zipfile.ZipFile(out) as z:
        after = z.read("OEBPS/Text/capitulo01.xhtml")
    plain = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, "Hola.")], [0])
    plain.blocks[1].opening = "<p class='x'>"
    convert.write_epub(plain, [(0, "Capítulo 1")], TMP / "comillas simples.epub")
    with zipfile.ZipFile(TMP / "comillas simples.epub") as z:
        written = "".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith(".xhtml"))
    assert book.blocks[k].opening == '<p class="no-indent">', book.blocks[k].opening
    assert not any("class='" in line for line in lines), lines[:3]
    assert editor.from_code("<p><span class='nota'>hola</span></p>") == "[Nota: hola]"
    assert after == before  # sin tocar nada, el archivo sale igual
    assert re.search(r'<p class="x">(<span[^>]*></span>)?Hola\.</p>', written), written[-300:]
    assert editor.NOTE.search("Texto [Nota: del arco [Arco 2] aquí] fin")[0].endswith("aquí]")


def test_faithful_ribbon_list_frame_and_center_reach_the_epub():
    """EPUB de entrada: lista, recuadro o centrado puestos con la cinta en un párrafo que ya estaba se veían en el
    editor, pero el EPUB salía con el elemento de siempre (<p>): se perdían. Ahora la lista es una sola <ul> con sus
    <li> (conservan la clase del párrafo), y el recuadro y el centrado van en su style."""
    from lnc.ventana import app
    from PySide6.QtGui import QTextCursor
    src = sigil_epub(TMP / "Sigil cinta.epub")
    root, window = visible_window()
    window.pdf = src
    window.show_book(convert.analyze(src))
    k = next(c for c in window.book.candidates if window.book.blocks[c].title.startswith("Capítulo 1"))
    try:
        ed = app.TextEditor(window, str(k), *window.section_bounds(k))
        sheet, doc = ed.sheet, ed.sheet.document()

        def at(text):
            block = doc.firstBlock()
            while not block.text().startswith(text):
                block = block.next()
            return block
        cursor = QTextCursor(at("Las leyendas"))
        cursor.setPosition(at("Segundo").position(), QTextCursor.MoveMode.KeepAnchor)
        sheet.setTextCursor(cursor)
        sheet.set_list("decimal")
        sheet.setTextCursor(QTextCursor(at("— ¡")))
        sheet.set_frame("")
        sheet.setTextCursor(QTextCursor(at("Tercero")))
        sheet.set_align("center")
        ed.save()
        out = TMP / "Sigil cinta (LNC).epub"
        convert.write_epub(window.book, [(c, window.book.blocks[c].title) for c in window.book.candidates], out,
                           style=convert.ORIGINAL)
    finally:
        window.close()
    with zipfile.ZipFile(out) as z:
        body = z.read("OEBPS/Text/capitulo01.xhtml").decode()
    with zipfile.ZipFile(src) as z:
        before = z.read("OEBPS/Text/capitulo01.xhtml").decode()
    lists = re.findall(r'<ol class="lista" style="list-style-type: decimal">(.*?)</ol>', body, re.S)
    assert len(lists) == 1 and lists[0].count("<li") == 2 and '<li class="no-indent">' in lists[0], body
    assert "lnc-lista" not in body
    assert re.search(r'<p style="[^"]*border[^"]*">— ¡', body), body
    assert re.search(r'<p style="text-align: center; text-indent: 0">Tercero', body), body
    assert "<h3>Subparte</h3>" in body and "<h3>Subparte</h3>" in before  # lo no tocado, igual


def test_faithful_keeps_the_apps_svg_separator_icon():
    """Un EPUB hecho por la app con «Icono propio» lleva cada separador como <p class="brk"><svg …></svg></p>: al
    abrirlo no era un bloque (un dibujo sin imagen que leer) y al guardarlo otra vez el separador salía vacío. Ahora
    es un separador: se conserva tal cual y otra opción de separador lo cambia entero."""
    svg = ('<p class="brk"><svg class="brk-icono" width="0.74em" height="1.3em" role="img" aria-label="* * *" '
           'xmlns="http://www.w3.org/2000/svg" viewBox="0 0 73 128"><path fill="currentColor" d="M31 0L35 4.5Z"/>'
           '</svg></p>')
    src = sigil_epub(TMP / "Sigil icono base.epub")
    iconed = TMP / "Sigil icono.epub"
    with zipfile.ZipFile(src) as zi, zipfile.ZipFile(iconed, "w") as zo:
        for info in zi.infolist():
            data = zi.read(info)
            if info.filename.endswith("capitulo01.xhtml"):
                data = data.replace('<p class="text align-center"><b>※ ・ ※ ・ ※</b></p>'.encode(), svg.encode())
                assert svg.encode() in data
            zo.writestr(info, data)
    book = convert.analyze(iconed)
    breaks = [b for b in book.blocks if b.kind == "break" and b.src and b.src[0].endswith("capitulo01.xhtml")]
    chapters = [(c, book.blocks[c].title) for c in book.candidates]
    same, star = TMP / "Sigil icono (igual).epub", TMP / "Sigil icono (estrellas).epub"
    convert.write_epub(book, chapters, same, style=convert.ORIGINAL)
    convert.write_epub(book, chapters, star, style=convert.ORIGINAL, separator="✦ ✦ ✦")
    with zipfile.ZipFile(iconed) as z:
        before = z.read("OEBPS/Text/capitulo01.xhtml")
    with zipfile.ZipFile(same) as z:
        kept = z.read("OEBPS/Text/capitulo01.xhtml")
    with zipfile.ZipFile(star) as z:
        changed = z.read("OEBPS/Text/capitulo01.xhtml").decode()
    assert len(breaks) == 1 and not convert.is_rule(breaks[0]), breaks
    assert kept == before
    assert "✦ ✦ ✦" in changed and "brk-icono" not in changed and '<p class="brk"><p' not in changed, changed


def test_faithful_preview_of_a_section_is_light():
    """Vista previa de una sección de un EPUB: sin las imágenes del resto del libro (copiaba 14 MB en cada fila) y,
    si empieza a mitad de archivo, sin las líneas en blanco de lo quitado delante (salía una página en blanco)."""
    src = kadokawa_epub(TMP / "Kadokawa vista.epub")
    book = convert.analyze(src)
    k = next(n for n, b in enumerate(book.blocks) if b.kind == "break" and b.src[0].endswith("p-002.xhtml"))
    end = book.candidates[1]
    part = convert.Book(book.title, "", book.cover, book.blocks[k:end], [], origin=book.origin, vertical=book.vertical)
    out = TMP / "Kadokawa vista (LNC).epub"
    convert.write_epub(part, [], out, style=convert.ORIGINAL, separator="Imagen del original", typography=False,
                       contents=False, preview=True)
    with zipfile.ZipFile(out) as z:
        files = z.namelist()
        body = z.read("item/xhtml/p-002.xhtml").decode()
    body = body[body.index("<body"):]
    assert "item/image/t2.jpg" not in files and "item/image/kugiri.jpg" in files, files
    assert "<br" not in body.split("kugiri", 1)[0], body[:300]


def test_faithful_preview_puts_each_illustration_on_its_own_page():
    """Vista previa de un capítulo de un EPUB: la ilustración del final iba en la misma página que el texto (Date A
    Live 14). En la vista es o texto o ilustración; el EPUB que sale sigue como el original."""
    src = sigil_epub(TMP / "Sigil láminas.epub")
    book = convert.analyze(src)
    start = next(k for k, b in enumerate(book.blocks) if b.kind == "heading" and "Templo" in b.title)
    end = next(k for k, b in enumerate(book.blocks) if k > start and b.kind == "heading" and "Héroe" in b.title)
    part = convert.Book(book.title, "", book.cover, book.blocks[start:end], [], origin=book.origin)
    out = TMP / "Sigil láminas (LNC).epub"
    convert.write_epub(part, [(0, "Capítulo 1")], out, style=convert.ORIGINAL, separator="Imagen del original",
                       typography=False, contents=False, preview=True)
    with pymupdf.open(out) as epub:
        epub.layout(width=360, height=640, fontsize=11)
        pages = [(bool(p.get_text().strip()), bool(p.get_image_info())) for p in epub if p.get_image_info()
                 or p.get_text().strip()]
    whole = TMP / "Sigil láminas completo (LNC).epub"
    convert.write_epub(book, [(c, book.blocks[c].title) for c in book.candidates], whole, style=convert.ORIGINAL,
                       separator="Imagen del original", typography=False, contents=False)
    assert (False, True) in pages and (True, True) not in pages, pages
    assert "page-break" not in epub_file(whole, "OEBPS/Text/capitulo01.xhtml")


def test_faithful_preview_leaves_out_the_book_index():
    """Vista previa de una sección de un EPUB con su índice en el spine (linear="no", Date A Live 14): MuPDF lo
    dibujaba como página tras cada sección, «Índice de contenido» en todas. El EPUB completo lo conserva."""
    src = sigil_epub(TMP / "Sigil índice.epub")
    with zipfile.ZipFile(src) as z:
        files = {n: z.read(n) for n in z.namelist()}
    files["OEBPS/content.opf"] = files["OEBPS/content.opf"].replace(
        b"\n  </spine>", b'\n    <itemref idref="nav" linear="no"/>\n  </spine>')
    with zipfile.ZipFile(src, "w") as z:
        for name, data in files.items():
            z.writestr(name, data)
    book = convert.analyze(src)
    k = next(c for c in book.candidates if book.blocks[c].title.startswith("Capítulo 2"))
    part = convert.Book(book.title, "", book.cover, book.blocks[k:k + 2], [], origin=book.origin)
    out, whole = TMP / "Sigil índice vista.epub", TMP / "Sigil índice (LNC).epub"
    convert.write_epub(part, [(0, "Capítulo 2: Héroe")], out, style=convert.ORIGINAL, separator="Imagen del original",
                       typography=False, contents=False, preview=True)
    convert.write_epub(book, [(c, book.blocks[c].title) for c in book.candidates], whole, style=convert.ORIGINAL,
                       separator="Imagen del original", typography=False)
    with pymupdf.open(out) as doc:
        text = "".join(page.get_text() for page in doc)
    with zipfile.ZipFile(whole) as z:
        opf = z.read("OEBPS/content.opf").decode()
    assert "Quinto párrafo" in text and "Índice" not in text, text
    assert 'idref="nav"' in opf, opf


def test_page_pixmap_dark_keeps_illustrations():
    """Modo oscuro de las vistas (ventana y panel del original del editor): papel y letra invertidos, la ilustración
    tal cual."""
    from lnc.ventana import app
    doc = pymupdf.open()
    page = doc.new_page(width=200, height=200)
    page.insert_text((20, 40), "Texto", fontsize=20)
    pic = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 40), False)
    pic.clear_with(255)
    page.insert_image(pymupdf.Rect(100, 100, 180, 180), pixmap=pic)
    dark = app._page_pixmap(page, pymupdf.Matrix(1, 1), True)
    assert dark.pixel(5, 5)[:3] == (0x1a, 0x1a, 0x1a), dark.pixel(5, 5)  # el papel, del gris de la hoja (no negro)
    assert dark.pixel(140, 140)[:3] == (255, 255, 255), dark.pixel(140, 140)  # la ilustración blanca, igual


def test_faithful_epub_read_blocks_titles_and_metadata():
    """Un EPUB de Sigil se lee por su HTML: un capítulo por archivo con el nombre del índice (la portada sin título
    visible también), h2/h3 como subtítulos, furigana, enlaces y notas tal cual, <em>/<strong> como <i>/<b>, el
    separador «※ ・ ※ ・ ※», las ilustraciones de <img> y del <svg> de la portada, la marca de página fuera del
    texto, y los datos del OPF."""
    book = convert.analyze(sigil_epub(TMP / "Sigil - Volumen 14.epub"))
    titles = [book.blocks[k].title for k in book.candidates]
    assert titles == ["Cubierta", "Página de título", "Capítulo 1: El Templo", "Capítulo 2: Héroe", "Notas"], titles
    kinds = [(b.kind, b.tag) for b in book.blocks]
    assert kinds[:2] == [("heading", "h1"), ("image", "svg")] and ("heading", "h3") in kinds, kinds
    by_html = {b.html: b for b in book.blocks}
    assert '<b>Autor:</b> <ruby>橘 公司<rp>(</rp><rt>Koushi Tachibana</rt><rp>)</rp></ruby>' in by_html, list(by_html)
    assert ('Las <i>leyendas</i> dicen<a href="notas.xhtml#nt1" id="rf1" epub:type="noteref"><sup>❮01❯</sup></a> que '
            'el <b>cielo</b> es azul.') in by_html
    assert "Quinto párrafo." in by_html and by_html["<b>※ ・ ※ ・ ※</b>"].kind == "break"
    assert by_html["—…"].kind == by_html["— ¡...!"].kind == "p", "un diálogo sin letras no es un separador"
    synthetic = book.blocks[book.candidates[1]]
    assert synthetic.src[1] == -1 and synthetic.html == "Página de título"
    assert sum(b.kind == "image" for b in book.blocks) == 3
    assert (book.title, book.author, book.translator, book.publisher) == ("Date A Live 14", "Koushi Tachibana",
                                                                          "Jorelex & AddLu", "DALT"), book
    assert (book.series, book.volume, book.original_title, book.description) == ("Date A Live", "14", "デート・ア・ライブ",
                                                                                 "**¡Hola!**\nMás."), book
    assert book.cover and book.origin.endswith("Sigil - Volumen 14.epub")


def test_faithful_epub_small_caps_from_the_editor_get_their_css():
    """Versalitas puestas en el editor (<small class="sc">) en un EPUB con su aspecto original: el original no trae
    esa regla, así que el escritor fiel añade la hoja de la app con las de sus marcas, enlazada desde las páginas; y
    solo entonces (sin cambios sale igual, lo mira la prueba de abajo). Pasa check_epub."""
    src = sigil_epub(TMP / "Sigil versalitas.epub")
    book = convert.analyze(src)
    start, end = book.candidates[2], book.candidates[3]
    text = convert.section_text(book, start, end).replace("Tercero.", '<small class="sc">Tercero</small>.')
    convert.edit_section(book, start, end, text)
    out = TMP / "Sigil versalitas (LNC).epub"
    convert.write_epub(book, faithful_chapters(book), out, typography=False, style=convert.ORIGINAL,
                       separator="Imagen del original", contents=False)
    with zipfile.ZipFile(out) as z:
        sheets = [n for n in z.namelist() if n.endswith("lnc/estilo.css")]
        css = z.read(sheets[0]).decode() if sheets else ""
        chapter = z.read("OEBPS/Text/capitulo01.xhtml").decode()
    assert "small.sc" in css and "font-variant: small-caps" in css, sheets
    assert '<small class="sc">Tercero</small>' in chapter and "estilo.css" in chapter, chapter
    assert not convert.check_epub(out), convert.check_epub(out)


def test_faithful_epub_unchanged_is_identical_and_changes_are_patched():
    """Sin cambios, cada archivo sale con los mismos bytes. Con cambios solo cambia lo tocado: un párrafo editado en el
    editor (con su furigana y su enlace), un capítulo renombrado (índice y título de dos líneas), una sección quitada
    (fuera del spine, del manifiesto y del índice), una ilustración descartada, un párrafo duplicado (sin repetir su
    id), la portada nueva y los datos cambiados (lo demás del OPF se queda). Todo pasa check_epub."""
    src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
    book = convert.analyze(src)
    out = TMP / "Sigil - Volumen 14 (LNC).epub"
    options = {"typography": False, "style": convert.ORIGINAL, "separator": "Imagen del original", "contents": False}
    convert.write_epub(book, faithful_chapters(book), out, **options)
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(out) as b:
        assert a.namelist() == b.namelist() or sorted(a.namelist()) == sorted(b.namelist())
        assert [n for n in a.namelist() if a.read(n) != b.read(n)] == [], "sin cambios debía salir igual"
    # editor: el párrafo de la portada de título con furigana, cambiado; otro duplicado
    k = next(k for k, b in enumerate(book.blocks) if "<ruby>" in b.html)
    end = book.candidates[2]
    text = convert.section_text(book, book.candidates[1], end)
    assert "<ruby>橘 公司<rp>(</rp><rt>Koushi Tachibana</rt><rp>)</rp></ruby>" in text, text
    lines = text.split("\n\n")
    lines[lines.index(next(line for line in lines if "ruby" in line))] = lines[2].replace("Autor:", "Autora:")
    lines.append(lines[-1])  # el enlace dos veces
    convert.edit_section(book, book.candidates[1], end, "\n\n".join(lines))
    dropped = next(k for k, b in enumerate(book.blocks) if b.kind == "image" and b.ref.endswith("lamina 1.jpg"))
    book.blocks[dropped].keep = False
    book.cover = jpeg(70, 100)
    book.translator, book.publisher = "Jorelex & Neo", "DALT & EHJR"
    chapters = [(k, "Capítulo 1: El Santuario" if t.startswith("Capítulo 1") else t) for k, t in faithful_chapters(book)]
    notes = next(k for k, t in chapters if t == "Notas")
    convert.write_epub(book, chapters, out, removed=[notes], **options)
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(out) as b:
        changed = sorted(n for n in a.namelist() if n in b.namelist() and a.read(n) != b.read(n))
        missing = sorted(set(a.namelist()) - set(b.namelist()))
        title = b.read("OEBPS/Text/titulo.xhtml").decode()
        chapter = b.read("OEBPS/Text/capitulo01.xhtml").decode()
        nav = b.read("OEBPS/Text/nav.xhtml").decode()
        opf = b.read("OEBPS/content.opf").decode()
    assert missing == ["OEBPS/Text/notas.xhtml"], missing
    assert changed == ["OEBPS/Images/cover.jpg", "OEBPS/Text/capitulo01.xhtml", "OEBPS/Text/nav.xhtml",
                       "OEBPS/Text/titulo.xhtml", "OEBPS/content.opf"], changed
    assert '<p class="space-1"><b>Autora:</b> <ruby>橘 公司<rp>(</rp><rt>Koushi Tachibana</rt><rp>)</rp></ruby></p>' in title
    assert title.count('href="https://ejemplo.com/?a=1&amp;b=2"') == 2, title
    assert ('<h1 title="Capítulo 1: El Santuario" class="lucida" id="encabezado"><i>Capítulo 1</i><br/> <span class="small">'
            '<i>El Santuario</i></span></h1>') in chapter, chapter
    assert "lamina%201.jpg" not in chapter and "<p>Segundo párrafo &amp; más.</p>" in chapter
    assert ">Capítulo 1: El Santuario</a>" in nav and "notas.xhtml" not in opf, (nav, opf)
    assert ("<dc:contributor id=\"trl2\">Neo</dc:contributor>" in opf and "<dc:publisher>EHJR</dc:publisher>" in opf
            and "Sigil version" in opf and "Hecho a mano." in opf and "AddLu" not in opf), opf
    assert opf.count("<dc:identifier") == 1 and "urn:uuid:019f0f81" in opf, opf
    assert not convert.check_epub(out), convert.check_epub(out)


def test_faithful_epub_title_joined_with_its_first_paragraph_stays_in_its_chapter():
    """Retroceso al principio del primer párrafo lo une al título (como Word). Ese título ya no es el elemento de
    antes: iba al final del archivo anterior (la página de título), y con él el ancla de la nota: «enlace roto» en
    las notas (caos del editor, semilla 23). Ahora va al principio de su capítulo."""
    src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
    out = TMP / "Sigil - Volumen 14 (LNC).epub"
    book = convert.analyze(src)
    chapters = faithful_chapters(book)
    n, start = next((n, k) for n, (k, t) in enumerate(chapters) if t.startswith("Capítulo 1"))
    end = book.candidates[book.candidates.index(start) + 1]
    lines = convert.section_text(book, start, end).split("\n\n")
    lines[0:2] = [lines[0] + lines[1][lines[1].index(">") + 1:]]  # el título y el primer párrafo, en uno
    mapping = convert.edit_section(book, start, end, "\n\n".join(lines))
    # como la lista de la ventana: el título escrito sigue siendo el capítulo
    chapters = [(start, t) if j == n else (mapping[k], t) for j, (k, t) in enumerate(chapters)]
    convert.write_epub(book, chapters, out, typography=False, style=convert.ORIGINAL, contents=False)
    with zipfile.ZipFile(out) as z:
        title, chapter = (z.read(f"OEBPS/Text/{n}.xhtml").decode() for n in ("titulo", "capitulo01"))
    assert "leyendas" not in title, title
    assert chapter.index('id="rf1"') < chapter.index("Segundo párrafo"), chapter
    assert not convert.check_epub(out), convert.check_epub(out)


def test_faithful_epub_move_options_pages_and_epub2():
    """Mover un capítulo cambia el spine; otro estilo, otra letra o la fuente de títulos se añaden en una hoja propia
    sin tocar la del libro; la página de título, la sinopsis y la portada de la app (si se quita la del libro) van en
    lnc/; KEPUB envuelve las frases. EPUB 2 no puede ser fiel: se rehace con el furigana como «base (lectura)»."""
    src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
    book = convert.analyze(src)
    two, notes = book.candidates[3], book.candidates[4]
    convert.move_section(book, two, notes, book.candidates[2])  # el capítulo 2 antes del 1
    out = TMP / "Sigil movido.epub"
    cover = book.candidates[0]
    convert.write_epub(book, faithful_chapters(book), out, removed=[cover], style="Clásico", font="Literata",
                       heading_font="Eagle Lake", credits=True, synopsis=True, contents=False, typography=False,
                       separator="❖", kepub=True)
    with zipfile.ZipFile(out) as z:
        opf = z.read("OEBPS/content.opf").decode()
        spine = re.findall(r'<itemref idref="([^"]+)"', opf)
        chapter = z.read("OEBPS/Text/capitulo01.xhtml").decode()
        css = z.read("OEBPS/lnc/estilo.css").decode()
        names = z.namelist()
        original_css = z.read("OEBPS/Styles/style.css").decode()
    ids = {i: h for i, h in re.findall(r'<item id="([^"]+)" href="([^"]+)"', opf)}
    assert [ids[i] for i in spine] == ["lnc/portada.xhtml", "lnc/sinopsis.xhtml", "lnc/titulo.xhtml", "Text/titulo.xhtml",
                                       "Text/capitulo02.xhtml", "Text/capitulo01.xhtml", "Text/notas.xhtml"], spine
    assert '<link href="../lnc/estilo.css" rel="stylesheet" type="text/css"/></head>' in chapter
    assert 'font-family: "Literata"' in css and '"Titulos"' in css and "OEBPS/lnc/fonts/eaglelake.ttf" in names
    assert original_css.startswith('@font-face { font-family: "Lucida"')  # la del libro, intacta
    assert "koboSpan" in chapter and "❖" in chapter and "※ ・ ※ ・ ※" not in chapter, chapter
    assert not convert.check_epub(out), convert.check_epub(out)
    old = TMP / "Sigil EPUB 2.epub"
    convert.write_epub(convert.analyze(src), faithful_chapters(convert.analyze(src)), old, epub2=True)
    text = epub_text(old)
    assert "Koushi Tachibana (橘 公司)" not in text and "橘 公司 (Koushi Tachibana)" in text, text[:400]
    assert "<ruby>" not in text and "epub:type" not in text and not convert.check_epub(old), convert.check_epub(old)


def test_window_opens_epub_as_original():
    """La ventana abre un EPUB con su aspecto: estilo «Original» (que solo se ofrece con un EPUB), sin limpieza
    tipográfica ni páginas de la app, la lista con los nombres del índice, y generar sin tocar nada da el mismo libro."""
    import time

    from lnc.ventana import app

    src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
    root, window = visible_window()
    out = TMP / "Sigil desde la ventana.epub"
    originals = app.filedialog.asksaveasfilename, app.messagebox.showinfo
    app.filedialog.asksaveasfilename = lambda **kwargs: str(out)
    app.messagebox.showinfo = lambda *args: None
    try:
        window.pdf = src
        window.show_book(convert.analyze(src))
        state = (window.style_var.get(), window.style_box.currentText(), window.typography_var.get(),
                 window.contents_var.get(), window.credits_var.get())
        titles = [window.tree.set(i, "title") for i in window.tree.get_children() if window.is_title(i)]
        window.generate()
        deadline = time.time() + 60
        while window.done and time.time() < deadline:
            root.update()
            time.sleep(0.05)
        window.pdf = make_novel()
        window.show_book(convert.analyze(window.pdf))
        pdf_styles = [window.style_box.itemText(i) for i in range(window.style_box.count())]
    finally:
        app.filedialog.asksaveasfilename, app.messagebox.showinfo = originals
        window.close()
    assert state == ("Original", "Original", False, False, False), state
    assert titles[:3] == ["Cubierta", "Página de título", "Capítulo 1: El Templo"], titles
    assert "Original" not in pdf_styles, pdf_styles
    with zipfile.ZipFile(src) as a, zipfile.ZipFile(out) as b:
        differ = [n for n in a.namelist() if a.read(n) != b.read(n)]
    assert differ == [], differ


def test_window_epub_ignores_review_from_the_old_reading():
    """Date A Live 14: la revisión guardada cuando un EPUB se leía como PDF ponía su estilo, su limpieza tipográfica y
    el autor «橘 公司(Koushi Tachibana)» sobre el libro fiel. Ahora se aparta (también si por casualidad tiene los mismos
    bloques) y solo pasan el glosario y los reemplazos; una revisión del libro fiel sí se recupera."""
    from lnc.ventana import app
    from lnc.util import sidefiles

    src = sigil_epub(TMP / "Sigil - Volumen 14.epub")
    count = len(convert.analyze(src).blocks)
    root, window = visible_window()
    seen = []
    try:
        for blocks in (count, count + 7):
            old = {"pdf": app._fingerprint(src), "blocks": blocks, "rows": {}, "edits": [], "style": "Novela ligera",
                   "typography": True, "author": "橘 公司(Koushi Tachibana)", "glossary": ["Tohka"],
                   "replacements": [["Shidou", "Shido"]]}
            sidefiles.write_json(app._review_path(src), old)
            window.pdf = src
            window.show_book(convert.analyze(src))
            seen.append((window.style_var.get(), window.typography_var.get(), window.author_var.get(), window.glossary,
                         window.replacements, window.status.text()[:40]))
        window.save_review()
        window.show_book(convert.analyze(src))
        again = window.status.text()
    finally:
        window.close()
    for style, typography, author, glossary, replacements, status in seen:
        assert (style, typography, author) == ("Original", False, "Koushi Tachibana"), seen
        assert glossary == ["Tohka"] and replacements == [["Shidou", "Shido"]], seen
        assert status.startswith("La revisión guardada era de la lectura"), seen
    assert again == "Revisión anterior recuperada", again


def test_analyze_external_epub_long_toc_and_inline_image():
    """EPUB de otro programa (EPUB 2, OPF en la raíz, sin nav): su índice es una sección más, con sus enlaces; cada
    capítulo, la suya con su título; una imagen sola en un párrafo es una ilustración, sin restos (U+FFFC) en el texto."""
    import zipfile

    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 40, 60), False)
    pix.clear_with(120)
    chapters = 60
    places = ["bosque", "río", "ciudad", "torre", "puerto", "castillo", "mercado", "jardín", "desierto", "montaña"]
    heads = {n: f"Capítulo {n}: El {places[n % 10]} y la {places[n // 10]}" for n in range(1, chapters + 1)}
    toc = "".join(f'<p><a href="c{n}.xhtml">{heads[n]}</a></p>' for n in heads)
    page = '<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml"><body>{}</body></html>'
    files = {"toc.xhtml": page.format("<h1>Contenido</h1>" + toc)}
    for n in range(1, chapters + 1):
        files[f"c{n}.xhtml"] = page.format(f'<h1>{heads[n]}</h1>'
                                           f'<p><img src="a.png" alt=""/></p>'
                                           f'<p>{"Texto del capítulo con varias palabras. " * 20}</p>')
    manifest = "".join(f'<item id="{name[:-6]}" href="{name}" media-type="application/xhtml+xml"/>' for name in files)
    spine = "".join(f'<itemref idref="{name[:-6]}"/>' for name in files)
    opf = ('<?xml version="1.0" encoding="utf-8"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0" '
           'unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>Externo</dc:title>'
           '<dc:identifier id="id">x</dc:identifier><dc:language>es</dc:language></metadata><manifest>'
           f'{manifest}<item id="a" href="a.png" media-type="image/png"/></manifest><spine>{spine}</spine></package>')
    epub = TMP / "Externo - Volumen 3.epub"
    with zipfile.ZipFile(epub, "w") as z:
        z.writestr("mimetype", "application/epub+zip")
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" '
                   'xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles>'
                   '<rootfile full-path="content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("content.opf", opf)
        z.writestr("a.png", pix.tobytes("png"))
        for name, text in files.items():
            z.writestr(name, text)
    assert pymupdf.open(epub)[1].get_text().startswith("Capítulo"), "el índice debía ocupar más de una página"
    book = convert.analyze(epub)
    titles = [book.blocks[k].title for k in book.candidates]
    assert titles == ["Contenido"] + list(heads.values()), titles[:3]
    assert sum(b.kind == "image" for b in book.blocks) == chapters
    assert not any("￼" in b.html or (b.kind == "p" and not convert._plain(b)) for b in book.blocks)
    assert book.blocks[1].html == f'<a href="c1.xhtml">{heads[1]}</a>', book.blocks[1].html


def test_epub_sources_and_output_name():
    """Un EPUB de entrada no se pisa: su salida lleva «(LNC)». En una carpeta, un EPUB que es la salida de
    otro archivo (mismo nombre que un PDF, «(LNC)» o .kepub.epub) no es una entrada."""
    from lnc.ventana import app

    folder = TMP / f"fuentes-{time_ns()}"
    folder.mkdir()
    for name in ("A.pdf", "A.epub", "B.epub", "B (LNC).epub", "C.kepub.epub", "D.EPUB", "notas.txt"):
        (folder / name).write_bytes(b"x")
    assert [p.name for p in app._sources(folder)] == ["A.pdf", "B.epub", "D.EPUB"], app._sources(folder)
    assert app._out(folder / "A.pdf") == folder / "A" and app._out(folder / "B.epub") == folder / "B (LNC)"
    assert app._has_epub(folder / "B.epub") and app._has_epub(folder / "A.pdf") and not app._has_epub(folder / "D.EPUB")


def test_faithful_epub_encoding_cp1252_latin1_and_utf16():
    """Un EPUB con XHTML en windows-1252, OPF en iso-8859-1 o XHTML en UTF-16 con BOM se lee
    sin perder caracteres (tildes, comillas angulares) y al escribir se guarda en UTF-8 con
    su cabecera actualizada."""
    cont = '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
    def opf_doc(enc="utf-8", title="Título"):
        return (f'<?xml version="1.0" encoding="{enc}"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
                f'<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>{title}</dc:title><dc:identifier id="id">x</dc:identifier><dc:language>es</dc:language></metadata>'
                f'<manifest><item id="c" href="c.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c"/></spine></package>')
    def xhtml_doc(body, enc="utf-8"):
        return f'<?xml version="1.0" encoding="{enc}"?><html xmlns="http://www.w3.org/1999/xhtml"><head><title>c</title></head><body>{body}</body></html>'

    # Caso windows-1252: sin cambios se conserva idéntico byte a byte; con cambios se reescribe en UTF-8
    p_1252 = TMP / "cp1252.epub"
    raw_original = xhtml_doc("<h1>Capítulo</h1><p>Él dijo: «¿Qué?»</p>", "windows-1252").encode("cp1252")
    with zipfile.ZipFile(p_1252, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", cont)
        z.writestr("OEBPS/content.opf", opf_doc().encode("utf-8"))
        z.writestr("OEBPS/c.xhtml", raw_original)
    b_1252 = convert.analyze(p_1252)
    assert any("Capítulo" in bl.html for bl in b_1252.blocks)
    assert any("«¿Qué?»" in bl.html for bl in b_1252.blocks)
    # Sin cambios: archivo no cambiado sigue byte a byte idéntico
    out_1252_same = TMP / "cp1252-same.epub"
    convert.write_epub(b_1252, [(c, b_1252.blocks[c].title) for c in b_1252.candidates], out_1252_same, style=convert.ORIGINAL)
    with zipfile.ZipFile(out_1252_same) as z:
        assert z.read("OEBPS/c.xhtml") == raw_original
    # Con cambios: archivo cambiado se reescribe en UTF-8 con encoding="utf-8"
    p_block = next(b for b in b_1252.blocks if b.kind == "p")
    p_block.html = "<p>Él dijo: «¡Modificado!»</p>"
    out_1252_changed = TMP / "cp1252-changed.epub"
    convert.write_epub(b_1252, [(c, b_1252.blocks[c].title) for c in b_1252.candidates], out_1252_changed, style=convert.ORIGINAL)
    with zipfile.ZipFile(out_1252_changed) as z:
        raw_changed = z.read("OEBPS/c.xhtml")
        assert b"Cap\xc3\xadtulo" in raw_changed
        assert b"\xc2\xab\xc2\xa1Modificado!\xc2\xbb" in raw_changed
        assert b'encoding="utf-8"' in raw_changed

    # Caso OPF iso-8859-1
    p_latin1 = TMP / "latin1.epub"
    with zipfile.ZipFile(p_latin1, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", cont)
        z.writestr("OEBPS/content.opf", opf_doc(enc="iso-8859-1", title="Canción").encode("latin-1"))
        z.writestr("OEBPS/c.xhtml", xhtml_doc("<h1>A</h1><p>b</p>").encode("utf-8"))
    b_latin1 = convert.analyze(p_latin1)
    assert b_latin1.title == "Canción"
    out_latin1 = TMP / "latin1-out.epub"
    convert.write_epub(b_latin1, [(c, b_latin1.blocks[c].title) for c in b_latin1.candidates], out_latin1, style=convert.ORIGINAL)
    with zipfile.ZipFile(out_latin1) as z:
        raw_opf = z.read("OEBPS/content.opf")
        assert b"Canci\xc3\xb3n" in raw_opf and b'encoding="utf-8"' in raw_opf

    # Caso UTF-16 con BOM
    p_u16 = TMP / "u16.epub"
    with zipfile.ZipFile(p_u16, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", cont)
        z.writestr("OEBPS/content.opf", opf_doc().encode("utf-8"))
        z.writestr("OEBPS/c.xhtml", xhtml_doc("<h1>Capítulo</h1><p>Hola mundo</p>", "utf-16").encode("utf-16"))
    b_u16 = convert.analyze(p_u16)
    assert any("Capítulo" in bl.html for bl in b_u16.blocks)


def test_faithful_parse_redos_linear_time():
    """faithful.TOKEN no sufre de retroceso catastrófico cuando hay atributos repetidos sin cerrar:
    parsear 8000 repeticiones tarda menos de 0.5 s."""
    from lnc.motor import faithful
    import time
    t0 = time.perf_counter()
    faithful.parse("<html><body>" + "<b x " * 8000)
    dt = time.perf_counter() - t0
    assert dt < 0.5, f"faithful.parse tardó demasiado ({dt:.3f} s)"


def test_faithful_opf_namespace_prefix_and_single_quotes():
    """Un OPF con prefijos de namespace (<opf:package>, <opf:manifest>, <opf:item>, <opf:spine>,
    <opf:itemref>) y comillas simples se lee y parchea correctamente conservando el prefijo al
    añadir páginas (como contenido.xhtml)."""
    from lnc.motor import faithful
    cont = '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
    o = ("<?xml version='1.0' encoding='utf-8'?>"
         "<opf:package xmlns:opf='http://www.idpf.org/2007/opf' xmlns:dc='http://purl.org/dc/elements/1.1/' version='2.0' unique-identifier='id'>"
         "<opf:metadata><dc:title>Prefijo</dc:title><dc:identifier id='id'>x</dc:identifier><dc:language>es</dc:language></opf:metadata>"
         "<opf:manifest>"
         "<opf:item id='a' href='a.xhtml' media-type='application/xhtml+xml'/>"
         "<opf:item id='b' href='b.xhtml' media-type='application/xhtml+xml'/>"
         "</opf:manifest>"
         "<opf:spine><opf:itemref idref='a'/><opf:itemref idref='b'/></opf:spine></opf:package>")
    p = TMP / "prefijo.epub"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", cont)
        z.writestr("OEBPS/content.opf", o)
        z.writestr("OEBPS/a.xhtml", '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body><h1>A</h1><p>a</p></body></html>')
        z.writestr("OEBPS/b.xhtml", '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body><h1>B</h1><p>b</p></body></html>')
    book = convert.analyze(p)
    out = TMP / "prefijo-out.epub"
    faithful.write_faithful(book, [(c, book.blocks[c].title) for c in book.candidates], out, contents=True)
    with zipfile.ZipFile(out) as z:
        opf_str = z.read("OEBPS/content.opf").decode()
        assert "lnc/contenido.xhtml" in opf_str, opf_str
        assert "<opf:item " in opf_str
    probs = convert.check_epub(out)
    assert not probs, probs


def test_faithful_read_epub_missing_ncx_and_zip_errors():
    """read_epub tolera NCX ausente o roto ignorando la tabla sin fallar, y convierte fallos de zip
    (BadZipFile, cifrado) en BookError con mensaje en español."""
    from lnc.motor import faithful
    cont = '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
    opf_ncx = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="2.0" unique-identifier="id">'
               '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>T</dc:title><dc:identifier id="id">x</dc:identifier><dc:language>es</dc:language></metadata>'
               '<manifest><item id="c" href="c.xhtml" media-type="application/xhtml+xml"/><item id="n" href="toc.ncx" media-type="application/x-dtbncx+xml"/></manifest>'
               '<spine toc="n"><itemref idref="c"/></spine></package>')
    # NCX ausente del zip
    p_ncx = TMP / "ncx_ausente.epub"
    with zipfile.ZipFile(p_ncx, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", cont)
        z.writestr("OEBPS/content.opf", opf_ncx)
        z.writestr("OEBPS/c.xhtml", '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body><h1>Título</h1><p>Texto</p></body></html>')
    book = faithful.read_epub(p_ncx)
    assert book.blocks

    # Archivo que no es zip / corrupto
    p_bad = TMP / "corrupto.epub"
    p_bad.write_bytes(b"PK\x03\x04este archivo esta truncado")
    try:
        faithful.read_epub(p_bad)
        assert False, "debió lanzar BookError"
    except convert.BookError as e:
        assert "no es un EPUB o está dañado" in str(e)


def test_faithful_epub_duplicate_zip_entries():
    """Un EPUB con entradas de zip duplicadas (mismo nombre dos veces) no revienta en write_faithful
    por colisión de CRC, y check_epub avisa de la entrada duplicada."""
    from lnc.motor import faithful
    cont = '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
    opf = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>T</dc:title><dc:identifier id="id">x</dc:identifier><dc:language>es</dc:language></metadata>'
           '<manifest><item id="c" href="c.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c"/></spine></package>')
    p = TMP / "dup.epub"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", cont)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/c.xhtml", '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body><h1>Uno</h1><p>primero</p></body></html>')
        z.writestr("OEBPS/c.xhtml", '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body><h1>Dos</h1><p>segundo</p></body></html>')
    probs = convert.check_epub(p)
    assert any("Entrada duplicada en el zip: OEBPS/c.xhtml" in pr for pr in probs), probs
    book = faithful.read_epub(p)
    out = TMP / "dup-out.epub"
    faithful.write_faithful(book, [(c, book.blocks[c].title) for c in book.candidates], out)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
        assert len(names) == len(set(names)), f"El archivo de salida tiene duplicados: {names}"
    probs_out = convert.check_epub(out)
    assert not any("Entrada duplicada" in pr for pr in probs_out), probs_out


def test_faithful_read_epub_zip_bomb_rejection():
    """read_epub rechaza con BookError en español si una entrada individual supera 300 MB
    o si la suma de entradas descomprimidas supera 1 GB."""
    from lnc.motor import faithful
    cont = '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
    opf = ('<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" unique-identifier="id">'
           '<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:title>T</dc:title><dc:identifier id="id">x</dc:identifier><dc:language>es</dc:language></metadata>'
           '<manifest><item id="c" href="c.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="c"/></spine></package>')
    p = TMP / "bomba_zip.epub"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", cont)
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/c.xhtml", '<?xml version="1.0"?><html xmlns="http://www.w3.org/1999/xhtml"><body><h1>A</h1><p>b</p></body></html>')
    # Añadir entrada de 301 MB de ceros muy comprimida
    with zipfile.ZipFile(p, "a", zipfile.ZIP_DEFLATED) as z, z.open("OEBPS/huge.bin", "w") as f:
        f.write(b"\0" * (301 * 1024 * 1024))
    try:
        faithful.read_epub(p)
        assert False, "debió rechazar la bomba zip"
    except convert.BookError as e:
        assert "supera el tamaño máximo permitido (300 MB)" in str(e)
