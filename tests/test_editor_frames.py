"""Pruebas de los bordes de recuadro (<marco …>) en motor, EPUB estándar y fiel, hoja Qt, código HTML y hoja web."""
import json
import re

import pymupdf

from lnc.editor import editor, websheet
from lnc.motor import convert, faithful
from tests.helpers import add_page, epub_file, faithful_chapters, line, sigil_epub, time_ns, visual_sheet

TMP = None


def test_frame_border_markup_roundtrip_and_compat():
    """El marcado de bordes de recuadro hace ida y vuelta completa sin alterar el marcado existente."""
    # Compatibilidad exacta con el marcado previo
    legacy = [
        ("<marco>", "frame", "", ""),
        ("<marco centro>", "frame-center", "", ""),
        ("<marco derecha>", "frame-right", "", ""),
        ("<marco juego>", "frame:juego", "juego", ""),
        ("<marco carta centro>", "frame-center:carta", "carta", ""),
        ("<marco nota derecha>", "frame-right:nota", "nota", ""),
        ("<marco cita>", "frame:cita", "cita", ""),
    ]
    for prefix, expected_align, expected_kind, expected_border in legacy:
        assert convert.prefix_align(prefix) == expected_align, (prefix, convert.prefix_align(prefix))
        assert convert.align_prefix(expected_align) == prefix
        assert convert.box_kind(expected_align) == expected_kind
        assert convert.box_border(expected_align) == expected_border

    # Casos con borde (con y sin tipo/posición)
    assert convert.prefix_align("<marco juego centro redondeado>") == "frame-center:juego redondeado"
    assert convert.align_prefix("frame-center:juego redondeado") == "<marco juego centro redondeado>"
    assert convert.box_kind("frame-center:juego redondeado") == "juego"
    assert convert.box_border("frame-center:juego redondeado") == "redondeado"

    assert convert.prefix_align("<marco sin-borde>") == "frame:sin-borde"
    assert convert.align_prefix("frame:sin-borde") == "<marco sin-borde>"
    assert convert.box_kind("frame:sin-borde") == ""
    assert convert.box_border("frame:sin-borde") == "sin-borde"

    assert convert.prefix_align("<marco carta derecha simple>") == "frame-right:carta simple"
    assert convert.align_prefix("frame-right:carta simple") == "<marco carta derecha simple>"
    assert convert.box_kind("frame-right:carta simple") == "carta"
    assert convert.box_border("frame-right:carta simple") == "simple"

    # Todas las combinaciones tipo x posición x borde
    for kind in ("", *convert.BOX_KINDS):
        for side in ("", "center", "right"):
            for border in ("", *convert.FRAME_BORDERS):
                align = convert.frame_align(side, kind, border)
                prefix = convert.align_prefix(align)
                assert prefix.startswith("<marco") and prefix.endswith(">"), (align, prefix)
                assert convert.prefix_align(prefix) == align
                assert convert.split_prefix(prefix + "Texto") == (prefix, "Texto")
                assert convert.box_kind(align) == kind
                assert convert.box_border(align) == border

    # Ida y vuelta en un libro analizado de un PDF sintético vía edit_section / section_text
    doc = pymupdf.open()
    add_page(doc, 1, [
        (72, 100, "Capitulo 1: Recuadros", 20, "helv"),
        (92, 140, line("Parrafo base del capitulo", 55), 11, "cour"),
        (72, 154, "final.", 11, "cour"),
    ])
    pdf = TMP / f"borde-{time_ns()}.pdf"
    doc.save(pdf)
    book = convert.analyze(pdf)
    edited = "\n\n".join([
        "# Capitulo 1: Recuadros",
        "<marco simple>Primero.",
        "<marco juego centro redondeado>Segundo.",
        "<marco carta derecha sin-borde>Tercero.",
    ])
    convert.edit_section(book, 0, len(book.blocks), edited, exact=True)
    assert convert.section_text(book, 0, len(book.blocks)) == edited
    assert [b.align for b in book.blocks[1:]] == [
        "frame:simple", "frame-center:juego redondeado", "frame-right:carta sin-borde",
    ]


def test_frame_border_epub_grouping_and_faithful_inline():
    """write_epub agrupa solo recuadros del mismo tipo y borde y añade sus reglas CSS; write_faithful lleva el borde en línea."""
    B = convert.Block
    book = convert.Book("Libro", "", b"", [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Simple 1.", align="frame:simple"),
        B("p", 1, "Simple 2.", align="frame:simple"),
        B("p", 1, "Normal.", align="frame"),
        B("p", 1, "Simple 3.", align="frame:simple"),
        B("p", 1, "Juego red.", align="frame-center:juego redondeado"),
        B("p", 1, "Juego sin.", align="frame:juego sin-borde"),
    ], [0])
    out = TMP / f"bordes-{time_ns()}.epub"
    convert.write_epub(book, [(0, "Capítulo 1")], out)
    sec = epub_file(out, "OEBPS/sec001.xhtml")
    css = epub_file(out, "OEBPS/style.css")

    # Dos <marco simple> seguidos -> un solo <div class="marco simple">
    assert '<div class="marco simple">\n<p>Simple 1.</p>\n<p>Simple 2.</p>\n</div>' in sec, sec
    # <marco> seguido de <marco simple> -> dos div distintos
    assert '<div class="marco">\n<p>Normal.</p>\n</div>\n<div class="marco simple">\n<p>Simple 3.</p>\n</div>' in sec, sec
    # Mismo tipo con distinto borde -> dos div distintos
    assert '<div class="marco juego redondeado">\n<p class="center">Juego red.</p>\n</div>' in sec, sec
    assert '<div class="marco juego sin-borde">\n<p>Juego sin.</p>\n</div>' in sec, sec
    for rule in ("div.marco.simple { border: 1px solid #777777; }",
                 "div.marco.redondeado { border: 1px solid #777777; border-radius: 8px; }",
                 "div.marco.sin-borde { border: 0; box-shadow: none; }"):
        assert rule in css, rule
        assert rule in convert.MARKUP_CSS, rule
    assert convert.MARKUP_CLASS.search('class="marco simple"')
    assert convert.check_epub(out) == []

    # EPUB fiel: el estilo en línea lleva el CSS del borde detrás del tipo
    src = sigil_epub(TMP / f"fiel-borde-{time_ns()}.epub")
    fbook = faithful.read_epub(src)
    chap_start = next(k for k in fbook.candidates if "Templo" in fbook.blocks[k].title)
    p_idx = next(k for k in range(chap_start + 1, len(fbook.blocks)) if fbook.blocks[k].kind == "p")
    text = convert.section_text(fbook, p_idx, p_idx + 2)
    lines = text.split("\n\n")
    lines[0] = "<marco juego redondeado>" + convert.split_prefix(lines[0])[1]
    lines[1] = "<marco carta sin-borde>" + convert.split_prefix(lines[1])[1]
    convert.edit_section(fbook, p_idx, p_idx + 2, "\n\n".join(lines), exact=True)
    fout = TMP / f"fiel-borde-out-{time_ns()}.epub"
    convert.write_epub(fbook, faithful_chapters(fbook), fout)
    fsec = epub_file(fout, fbook.blocks[p_idx].src[0])
    assert "border: 1px solid #777777; border-radius: 8px" in fsec, fsec
    assert "border: 0; box-shadow: none" in fsec, fsec
    assert "overflow-wrap: break-word" in fsec, fsec  # una palabra muy larga no se sale del recuadro
    assert convert.check_epub(fout) == []


def test_frame_border_sheet_load_dump_edit_undo_and_painter():
    """Hoja Qt: load/dump conserva bordes y vecinos distintos, set_frame_border cambia todo el recuadro en un deshacer,
    set_frame(kind) conserva el borde y la brocha lo copia."""
    from PySide6.QtGui import QTextCursor

    sample = [
        (0, "<marco>Uno."),
        (1, "<marco simple>Dos."),
        (2, "<marco simple>Tres."),
        (3, "<marco juego centro redondeado>Cuatro."),
        (4, "<marco carta derecha sin-borde>Cinco."),
        (5, "Normal."),
    ]
    sheet = visual_sheet(sample)
    assert sheet.content() == "\n\n".join(line_text for _, line_text in sample)

    doc = sheet.document()
    b0, b1, b2 = (doc.findBlockByNumber(i) for i in range(3))
    # <marco> y <marco simple> son recuadros distintos (sus márgenes los separan); los dos <marco simple> comparten caja
    assert b0.blockFormat().bottomMargin() == editor.FRAME_PAD + editor.SPACE
    assert b1.blockFormat().topMargin() == editor.FRAME_PAD
    assert b1.blockFormat().bottomMargin() == 0
    assert b2.blockFormat().topMargin() == editor.FRAME_GAP
    assert b2.blockFormat().bottomMargin() == editor.FRAME_PAD + editor.SPACE

    # set_frame_border en un párrafo del recuadro de 2 párrafos cambia ambos en un solo deshacer
    sheet.setTextCursor(QTextCursor(b1))
    sheet.set_frame_border("redondeado")
    assert sheet.frame_border() == "redondeado"
    lines_after = sheet.content().split("\n\n")
    assert lines_after[1] == "<marco redondeado>Dos." and lines_after[2] == "<marco redondeado>Tres.", lines_after
    sheet.undo()
    lines_undone = sheet.content().split("\n\n")
    assert lines_undone[1] == "<marco simple>Dos." and lines_undone[2] == "<marco simple>Tres.", lines_undone

    # set_frame(kind) conserva el borde existente del párrafo
    b3 = doc.findBlockByNumber(3)
    sheet.setTextCursor(QTextCursor(b3))
    sheet.set_frame("carta")
    assert sheet.content().split("\n\n")[3] == "<marco carta centro redondeado>Cuatro."
    assert b3.blockFormat().property(editor.FRAME_BORDER) == "redondeado"

    # set_frame_border("") vuelve al borde propio del tipo
    sheet.set_frame_border("")
    assert sheet.content().split("\n\n")[3] == "<marco carta centro>Cuatro."
    assert sheet.frame_border() == ""
    sheet.undo()
    assert sheet.content().split("\n\n")[3] == "<marco carta centro redondeado>Cuatro."

    # Brocha: copiar formato de <marco carta centro redondeado> a un párrafo normal copia tipo, alineación y borde
    sheet.setTextCursor(QTextCursor(b3))
    fmt = sheet.copy_format()
    assert fmt["framed"] and fmt["frame_kind"] == "carta" and fmt["frame_border"] == "redondeado"
    b5 = doc.findBlockByNumber(5)
    sheet.setTextCursor(QTextCursor(b5))
    assert sheet.paste_format(fmt)
    assert sheet.content().split("\n\n")[5] == "<marco carta centro redondeado>Normal."
    sheet.undo()
    assert sheet.content().split("\n\n")[5] == "Normal."

    # restore devuelve también el borde original del párrafo
    b4 = doc.findBlockByNumber(4)
    sheet.setTextCursor(QTextCursor(b4))
    sheet.set_frame(None)
    assert sheet.content().split("\n\n")[4] == "<derecha>Cinco."
    sheet.restore(b4)
    assert sheet.content().split("\n\n")[4] == "<marco carta derecha sin-borde>Cinco."


def test_frame_border_painting_light_and_dark():
    """El pintado Qt dibuja simple (1 px), redondeado (radio 6) y sin-borde (solo fondo) en claro y oscuro."""
    from lnc.qt import qtk

    qtk.app()

    def render(text, dark=False):
        sheet = editor.Sheet()
        sheet.dark = dark
        sheet.set_content([(0, text)], {})
        sheet.resize(500, 180)
        sheet.show()
        sheet.settle_shown()
        img = sheet.viewport().grab().toImage()
        sheet.close()
        return img

    for dark, border_hex in ((False, "#777777"), (True, "#555555")):
        # Normal sin borde: no dibuja ningún trazo de borde
        img_none = render("<marco sin-borde>Solo texto.", dark=dark)
        assert not any(img_none.pixelColor(50, y).name() == border_hex for y in range(img_none.height()))

        # Simple: una sola raya de 1 px (no la doble línea con inset=3) y esquina recta
        img_simple = render("<marco simple>Un recuadro.", dark=dark)
        edge_ys = [y for y in range(img_simple.height()) if img_simple.pixelColor(250, y).name() == border_hex]
        assert len(edge_ys) == 2, (dark, edge_ys)
        assert img_simple.pixelColor(50, edge_ys[0]).name() == border_hex

        # Redondeado: trazo suavizado en la parte superior e inferior, sin píxel de borde en la esquina exacta
        img_round = render("<marco redondeado>Un recuadro.", dark=dark)
        back = img_round.pixelColor(5, 5)
        round_rows = [y for y in range(img_round.height())
                      if sum(img_round.pixelColor(x, y) != back for x in range(100, 400, 4)) > 60]
        assert round_rows and max(round_rows) - min(round_rows) > 15, (dark, round_rows)
        assert img_round.pixelColor(50, min(round_rows)) == back

    # Nota sin-borde (claro): conserva su fondo #f2f2f2 pero sin la barra izquierda #8a8a8a
    img_nota = render("<marco nota sin-borde>Una nota.", dark=False)
    assert any(img_nota.pixelColor(250, y).name() == "#f2f2f2" for y in range(img_nota.height()))
    assert not any(img_nota.pixelColor(51, y).name() == "#8a8a8a" for y in range(img_nota.height()))

    # Juego sin-borde (claro): fondo negro sin brillo azul fuera del recuadro
    img_juego = render("<marco juego sin-borde>Estado.", dark=False)
    assert any(img_juego.pixelColor(250, y).name() == "#000000" for y in range(img_juego.height()))
    assert not any(img_juego.pixelColor(45, y).blue() > img_juego.pixelColor(45, y).red() + 2
                   for y in range(img_juego.height()))


def test_frame_border_html_code_and_websheet():
    """Código HTML (to_code/from_code) y hoja web (page/lines_of/SHEET_CSS) conservan y pintan el borde."""
    lines = [
        "<marco simple>Uno.",
        "<marco redondeado>Dos.",
        "<marco sin-borde>Tres.",
        "<marco juego centro redondeado>Cuatro.",
        "<marco carta derecha simple>Cinco.",
    ]
    text = "\n\n".join(lines)
    code = editor.to_code(text)
    assert code == "\n".join([
        '<p class="marco simple">Uno.</p>',
        '<p class="marco redondeado">Dos.</p>',
        '<p class="marco sin-borde">Tres.</p>',
        '<p class="marco juego center redondeado">Cuatro.</p>',
        '<p class="marco carta right simple">Cinco.</p>',
    ]), code
    assert editor.from_code(code) == text

    # Hoja web: page() -> simulación de volcado DOM -> lines_of() conserva el borde y el orden de clases al alinear
    html_page = websheet.page(lines, {})
    tags = re.findall(r'<p class="([^"]+)">([^<]+)</p>', html_page)
    assert tags == [
        ("marco simple", "Uno."),
        ("marco redondeado", "Dos."),
        ("marco sin-borde", "Tres."),
        ("marco juego center redondeado", "Cuatro."),
        ("marco carta right simple", "Cinco."),
    ], tags
    dumped = json.dumps([{"tag": "p", "attrs": {"class": cls}, "html": body} for cls, body in tags])
    assert websheet.lines_of(dumped) == text

    # Alineación en Chromium sobre un recuadro con borde: conserva el borde al final (marco [tipo] [side] [borde])
    aligned = json.dumps([
        {"tag": "p", "attrs": {"class": "marco juego redondeado", "style": "text-align: center"}, "html": "Centrado."},
        {"tag": "p", "attrs": {"class": "marco simple", "style": "text-align: right"}, "html": "Derecha."},
        {"tag": "p", "attrs": {"class": "marco carta center sin-borde", "style": "text-align: left"}, "html": "Izquierda."},
    ])
    assert websheet.lines_of(aligned) == "\n\n".join([
        "<marco juego centro redondeado>Centrado.",
        "<marco derecha simple>Derecha.",
        "<marco carta sin-borde>Izquierda.",
    ])

    # CSS de la hoja web: bordes propios y unión solo entre párrafos del mismo tipo y borde
    for needle in (
        "#lnc-sheet p.marco.simple { border: 1px solid #777777; }",
        "#lnc-sheet p.marco.redondeado { border: 1px solid #777777; border-radius: 8px; }",
        "#lnc-sheet p.marco.sin-borde { border: 0; box-shadow: none; }",
        "p.marco.juego.simple + p.marco.juego.simple",
        "p.marco.carta.redondeado:has(+ p.marco.carta.redondeado)",
    ):
        assert needle in websheet.SHEET_CSS, needle
    for b in convert.FRAME_BORDERS:
        assert f":not(.{b})" in websheet.scripts._PLAIN_FRAME


def test_tables_side_by_side_stay_apart_pipe_in_link_and_long_words():
    """Recuadro convertido en tabla justo tras otra tabla: su primera fila lleva «nueva» y al recargar, en el código y
    en el EPUB siguen siendo dos tablas; un «|» dentro de un href no parte la celda (&#124;); una palabra muy larga no
    se sale del recuadro (overflow-wrap) y la banda del párrafo no se sale de su borde en la hoja."""
    from PySide6.QtGui import QTextCursor

    def find(doc, text):
        block = doc.firstBlock()
        while block.isValid() and text not in block.text():
            block = block.next()
        return block

    sheet = visual_sheet([(0, "<tabla>A | 1"), (1, "<marco>B: 2"), (2, "Fin.")])
    sheet.setTextCursor(QTextCursor(find(sheet.document(), "B: 2")))
    sheet.frame_to_table()
    text = sheet.content()
    assert text == "<tabla>A | 1\n\n<tabla nueva>B | 2\n\nFin.", text
    again = visual_sheet(list(enumerate(text.split("\n\n"))))
    tables = {editor.table_of(b) for b in (find(again.document(), "A"), find(again.document(), "B"))}
    assert len(tables) == 2 and again.content() == text, again.content()
    assert editor.from_code(editor.to_code(text)) == text
    assert convert.prefix_align("<tabla nueva>") == "table:nueva" and convert.table_starts("table:nueva")
    assert not convert.table_starts("table") and convert.table_starts("table-head")

    B = convert.Block
    book = convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "A | 1", align="table"),
                                           B("p", 1, "B | 2", align="table:nueva")], [0])
    out = TMP / f"tablas-pegadas-{time_ns()}.epub"
    convert.write_epub(book, [(0, "Capítulo 1")], out)
    assert epub_file(out, "OEBPS/sec001.xhtml").count("<table") == 2
    assert convert.check_epub(out) == []

    link = visual_sheet([(0, '<marco>Web: <a href="https://e.com/a|b">aquí</a>'), (1, "<marco>Otra: cosa")])
    link.setTextCursor(QTextCursor(link.document().firstBlock()))
    link.frame_to_table()
    rows = link.content().split("\n\n")
    assert rows == ['<tabla>Web | <a href="https://e.com/a&#124;b">aquí</a>', "<tabla>Otra | cosa"], rows
    piped = visual_sheet([(0, '<marco>Uno <a href="https://e.com/x|y">l</a> | Dos'), (1, "<marco>Tres | Cuatro")])
    piped.setTextCursor(QTextCursor(piped.document().firstBlock()))
    piped.frame_to_table()
    assert piped.content().split("\n\n")[0] == '<tabla>Uno <a href="https://e.com/x&#124;y">l</a> | Dos'

    assert re.search(r"div\.marco \{[^}]*overflow-wrap: break-word", convert.MARKUP_CSS)
    assert re.search(r"#lnc-sheet p\.marco \{[^}]*overflow-wrap: break-word", websheet.SHEET_CSS)

    bands = visual_sheet([(0, "Normal."), (1, "<marco juego>Dentro.")])
    plain, framed = (bands.band_x(find(bands.document(), t)) for t in ("Normal.", "Dentro."))
    assert framed[0] > plain[0] and framed[0] + framed[1] < plain[0] + plain[1], (plain, framed)


def test_frame_colors_markup_epub_faithful_code_and_web():
    """Los colores de un recuadro (fondo, borde, letra, brillo) hacen ida y vuelta en la marca, separan recuadros, van en
    línea en el EPUB y en el fiel, y pasan por «Código HTML» y la hoja web sin volverse un párrafo del libro."""
    line_text = "<marco juego centro redondeado fondo-112233 borde-ff0000 texto-ffffff brillo-00ff00>Estado."
    prefix, body = convert.split_prefix(line_text)
    assert body == "Estado."
    align = convert.prefix_align(prefix)
    assert align == "frame-center:juego redondeado fondo-112233 borde-ff0000 texto-ffffff brillo-00ff00", align
    assert convert.align_prefix(align) == prefix
    assert convert.box_kind(align) == "juego" and convert.style_border(convert.box_border(align)) == "redondeado"
    assert convert.style_colors(convert.box_border(align)) == {"fondo": "#112233", "borde": "#ff0000",
                                                               "texto": "#ffffff", "brillo": "#00ff00"}
    # el orden de las palabras no importa; un color repetido, el último
    assert convert.frame_style("texto-000000 simple fondo-111111 texto-222222") == "simple fondo-111111 texto-222222"
    assert convert.with_border("redondeado fondo-111111", "") == "fondo-111111"
    assert convert.with_colors("simple fondo-111111", {"fondo": None, "texto": "#ABCDEF"}) == "simple texto-abcdef"
    assert convert.split_prefix("<marco fondo-zzzzzz>x") == ("", "<marco fondo-zzzzzz>x")  # color mal escrito: texto

    # Ida y vuelta en un libro de un PDF sintético: section_text devuelve la marca con sus colores
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo 1: Colores", 20, "helv"), (72, 140, "Texto del capitulo.", 11, "helv")])
    pdf = TMP / f"colores-{time_ns()}.pdf"
    doc.save(pdf)
    pdf_book = convert.analyze(pdf)
    edited = "\n\n".join(["# Capitulo 1: Colores", line_text, "<marco texto-abcdef>Otro."])
    convert.edit_section(pdf_book, 0, len(pdf_book.blocks), edited, exact=True)
    assert convert.section_text(pdf_book, 0, len(pdf_book.blocks)) == edited
    assert pdf_book.blocks[2].align == "frame:texto-abcdef"

    B = convert.Block
    book = convert.Book("Libro", "", b"", [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Rojo 1.", align="frame:carta fondo-ff0000"),
        B("p", 1, "Rojo 2.", align="frame:carta fondo-ff0000"),
        B("p", 1, "Azul.", align="frame:carta fondo-0000ff"),
        B("p", 1, "Normal.", align="frame:carta"),
    ], [0])
    out = TMP / f"colores-{time_ns()}.epub"
    convert.write_epub(book, [(0, "Capítulo 1")], out)
    sec = epub_file(out, "OEBPS/sec001.xhtml")
    assert ('<div class="marco carta" style="background-color: #ff0000">\n<p>Rojo 1.</p>\n<p>Rojo 2.</p>\n</div>\n'
            '<div class="marco carta" style="background-color: #0000ff">\n<p>Azul.</p>\n</div>\n'
            '<div class="marco carta">\n<p>Normal.</p>\n</div>') in sec, sec
    assert convert.check_epub(out) == []

    # Fiel: los colores en línea, detrás del estilo del tipo (que lleva su propio color de letra)
    src = sigil_epub(TMP / f"fiel-color-{time_ns()}.epub")
    fbook = faithful.read_epub(src)
    chap_start = next(k for k in fbook.candidates if "Templo" in fbook.blocks[k].title)
    p_idx = next(k for k in range(chap_start + 1, len(fbook.blocks)) if fbook.blocks[k].kind == "p")
    text = convert.section_text(fbook, p_idx, p_idx + 1)
    convert.edit_section(fbook, p_idx, p_idx + 1, "<marco carta texto-123456>" + convert.split_prefix(text)[1],
                         exact=True)
    fout = TMP / f"fiel-color-out-{time_ns()}.epub"
    convert.write_epub(fbook, faithful_chapters(fbook), fout)
    fsec = epub_file(fout, fbook.blocks[p_idx].src[0])
    assert "color: #3a3226; font-style: italic; padding: 0.4em 0.8em; color: #123456" in fsec, fsec
    assert convert.check_epub(fout) == []

    # Código HTML: clases (lo que manda) y style (lo que pinta); un style ajeno lo deja como etiqueta del libro
    code = editor.to_code(line_text)
    assert code == ('<p class="marco juego center redondeado fondo-112233 borde-ff0000 texto-ffffff brillo-00ff00" '
                    'style="background-color: #112233; border-color: #ff0000; color: #ffffff; '
                    'box-shadow: 0 0 10px 1px #00ff00; text-shadow: -1px 0 10px #00ff00, -1px 0 6px #00ff00">'
                    'Estado.</p>'), code
    assert editor.from_code(code) == line_text
    stale = '<p class="marco carta fondo-112233" style="background-color: #000000">Viejo.</p>'
    assert editor.from_code(stale) == "<marco carta fondo-112233>Viejo."  # el color, el de la clase
    foreign = '<p class="marco carta" style="font-size: 2em">Otro.</p>'
    assert editor.from_code(foreign) == foreign.removesuffix("</p>")

    # Hoja web: el párrafo llega con su style; alinear en Chromium conserva los colores
    html_page = websheet.page([line_text], {})
    assert 'style="background-color: #112233; border-color: #ff0000' in html_page, html_page
    styled = convert.frame_css("fondo-112233") + "; text-align: right"
    dumped = json.dumps([{"tag": "p", "attrs": {"class": "marco carta center fondo-112233", "style": styled},
                          "html": "Derecha."}])
    assert websheet.lines_of(dumped) == "<marco carta derecha fondo-112233>Derecha.", websheet.lines_of(dumped)


def test_frame_colors_sheet_paint_and_edges_follow_neighbours():
    """Hoja Qt: pinta el fondo y la letra elegidos; dos recuadros iguales salvo el color son dos; el margen de abajo del
    último párrafo (lo que separa el borde del párrafo siguiente) se rehace al pulsar Intro dentro, al meter o sacar
    un vecino y al hacerlo título."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QTextCursor
    from PySide6.QtTest import QTest

    sheet = visual_sheet([(0, "<marco carta fondo-ff0000 texto-00ff00>Rojo."), (1, "<marco carta>Normal."),
                          (2, "Fuera.")])
    sheet.resize(500, 300)
    sheet.show()
    sheet.settle_shown()
    doc = sheet.document()
    red, plain = doc.findBlockByNumber(0), doc.findBlockByNumber(1)
    assert red.blockFormat().bottomMargin() == editor.FRAME_PAD + editor.SPACE  # otro color, otro recuadro
    assert plain.blockFormat().topMargin() == editor.FRAME_PAD
    img = sheet.viewport().grab().toImage()
    y = int(red.layout().position().y() + red.layout().boundingRect().height() / 2 - sheet.verticalScrollBar().value())
    assert img.pixelColor(300, y).name() == "#ff0000", img.pixelColor(300, y).name()
    assert any(img.pixelColor(x, y).green() > 150 and img.pixelColor(x, y).red() < 100 for x in range(50, 150))
    assert sheet.content().split("\n\n")[0] == "<marco carta fondo-ff0000 texto-00ff00>Rojo."
    # cambiar el borde conserva los colores
    sheet.setTextCursor(QTextCursor(red))
    sheet.set_frame_border("simple")
    assert sheet.content().split("\n\n")[0] == "<marco carta simple fondo-ff0000 texto-00ff00>Rojo."
    assert sheet.frame_border() == "simple"

    def margins():
        return [(round(b.blockFormat().topMargin()), round(b.blockFormat().bottomMargin()))
                for b in (doc.findBlockByNumber(n) for n in range(doc.blockCount()))]

    gap, pad, space = editor.FRAME_GAP, editor.FRAME_PAD, editor.SPACE
    sheet.set_content([(0, "<marco carta>Uno."), (0, "<marco carta>Dos."), (1, "Fuera.")], {})
    doc = sheet.document()  # set_content hace un documento nuevo
    end = QTextCursor(doc.findBlockByNumber(1))
    end.movePosition(QTextCursor.MoveOperation.EndOfBlock)
    sheet.setTextCursor(end)
    QTest.keyClick(sheet, Qt.Key.Key_Return)
    QTest.keyClicks(sheet, "Tres.")
    # «Dos.» ya no es el último: sin el hueco de debajo; «Tres.» sí lo lleva
    assert margins() == [(pad, 0), (gap, 0), (gap, pad + space), (0, space)], margins()
    sheet.undo()
    sheet.undo()
    assert margins()[1] == (gap, pad + space), margins()
    # meter «Fuera.» en el recuadro y volver a sacarlo: el borde vuelve a apartarse de él
    sheet.setTextCursor(QTextCursor(doc.findBlockByNumber(2)))
    sheet.set_frame("carta")
    assert margins() == [(pad, 0), (gap, 0), (gap, pad + space)], margins()
    sheet.set_frame(None)
    assert margins() == [(pad, 0), (gap, pad + space), (0, space)], margins()
    # el último del recuadro pasa a título: el de antes acaba el recuadro
    sheet.setTextCursor(QTextCursor(doc.findBlockByNumber(1)))
    sheet.set_paragraph_style("Capítulo")
    assert margins()[0] == (pad, pad + space), margins()
    sheet.close()


def test_frame_glow_follows_brillo_and_dark_mode_keeps_frames():
    """El brillo elegido colorea también las letras de la Pantalla de juego y «sin brillo» quita los dos (antes el
    azul de las letras no se podía cambiar); el modo oscuro del visor y de la hoja web no borra el diseño de los
    recuadros (fondo transparente y letra clara forzados también dentro)."""
    from lnc.editor import webview

    assert convert.with_colors("simple", {"brillo": "none"}) == "simple sin-brillo"
    assert convert.style_colors("sin-brillo") == {"brillo": "none"}
    assert convert.frame_style("sin-brillo brillo-ff0000") == "brillo-ff0000"  # el color elegido manda
    assert convert.frame_css("sin-brillo", "juego") == "box-shadow: none; text-shadow: none"
    assert convert.frame_css("brillo-ff0000", "juego") == (
        "box-shadow: 0 0 10px 1px #ff0000; text-shadow: -1px 0 10px #ff0000, -1px 0 6px #ff0000")
    assert convert.frame_css("brillo-ff0000", "carta") == "box-shadow: 0 0 10px 1px #ff0000"
    line_text = "<marco juego sin-brillo>Estado."
    assert convert.align_prefix(convert.prefix_align(convert.split_prefix(line_text)[0])) == "<marco juego sin-brillo>"
    assert editor.from_code(editor.to_code(line_text)) == line_text

    # EPUB: el brillo de las letras va en el div (se hereda), así el estilo en línea lo pisa
    B = convert.Block
    book = convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"),
                                           B("p", 1, "Estado.", align="frame:juego sin-brillo")], [0])
    out = TMP / f"brillo-{time_ns()}.epub"
    convert.write_epub(book, [(0, "Capítulo 1")], out)
    assert '<div class="marco juego" style="box-shadow: none; text-shadow: none">' in epub_file(out, "OEBPS/sec001.xhtml")
    css = epub_file(out, "OEBPS/style.css")
    assert "div.marco.juego { text-shadow:" in css and "div.marco.juego p { text-shadow" not in css

    # Hoja Qt: sin brillo no pinta el resplandor fuera de la caja
    sheet = visual_sheet([(0, "<marco juego sin-brillo>Estado.")])
    sheet.resize(500, 180)
    sheet.show()
    sheet.settle_shown()
    img = sheet.viewport().grab().toImage()
    assert not any(img.pixelColor(45, y).blue() > img.pixelColor(45, y).red() + 2 for y in range(img.height()))
    sheet.close()

    for dark_css in (webview.DARK, webview.SHEET_DARK):
        assert ":not(.marco):not(.marco *)" in dark_css


def test_frame_above_and_below_table_keeps_spacing_in_sheet():
    """Un recuadro encima o debajo de una tabla (nativa o Word HTML) deja separación visual con el borde de la tabla
    al cargarlo, crearlo con set_frame_box/set_frame, quitarlo o deshacer, sin marcar la tabla como cambiada."""
    from PySide6.QtGui import QTextCursor
    from lnc.editor.editor.table_doc import cell_box

    sheet = visual_sheet([
        (0, "Párrafo arriba"),
        (1, "<tabla cabecera juego>Atributo | Valor"),
        (2, "<tabla juego>Nivel | 42"),
    ])
    sheet.resize(600, 420)
    doc = sheet.document()
    doc.setTextWidth(500)
    tbl = editor.table_of(doc.findBlockByNumber(1))
    assert tbl is not None
    assert tbl.format().topMargin() == editor.SPACE / 2

    # Crear un recuadro justo encima de la tabla (como desde el diálogo «Recuadro…»)
    sheet.setTextCursor(QTextCursor(doc.findBlockByNumber(0)))
    sheet.set_frame_box(["NT: Nota del traductor encima de la tabla."], kind="nota")
    frame_blk = doc.findBlockByNumber(1)
    tbl = editor.table_of(doc.findBlockByNumber(2))
    assert tbl is not None
    assert tbl.format().topMargin() == editor.FRAME_PAD + editor.SPACE
    frame_bottom = frame_blk.layout().position().y() + frame_blk.layout().boundingRect().height() + editor.FRAME_PAD / 2
    table_top_border = cell_box(tbl.cellAt(0, 0)).top() - editor.TABLE_PAD / 2
    assert table_top_border - frame_bottom >= 14, (frame_bottom, table_top_border)
    assert all(editor.table_of(b) is None for b in sheet.changed_blocks())

    # Quitar el recuadro o deshacer devuelve el margen normal de la tabla
    sheet.undo()
    tbl = editor.table_of(doc.findBlockByNumber(1))
    assert tbl.format().topMargin() == editor.SPACE / 2

    # Cargar recuadros tanto encima como debajo de una tabla nativa y de una RAW_TABLE
    raw_tbl = '<table class="lnc-word" style="border-collapse: collapse; width: 100%"><tbody><tr><td style="border: 1px solid #888888">A</td></tr></tbody>'
    sheet2 = visual_sheet([
        (0, "<marco nota>Encima nativa"),
        (1, "<tabla cabecera>A | B"),
        (2, "<tabla>C | D"),
        (3, "<marco nota>Entre tablas"),
        (4, raw_tbl),
        (5, "<marco nota>Debajo raw"),
    ])
    doc2 = sheet2.document()
    seen_tables, b = [], doc2.firstBlock()
    while b.isValid():
        t = editor.table_of(b)
        if t is not None and (not seen_tables or seen_tables[-1] != t):
            seen_tables.append(t)
        b = b.next()
    assert len(seen_tables) == 2
    for t in seen_tables:
        assert t.format().topMargin() == editor.FRAME_PAD + editor.SPACE
        assert t.format().bottomMargin() == editor.FRAME_PAD + editor.SPACE
    assert sheet2.changed_blocks() == []

