"""Pruebas de lectura de Word (.docx), tablas híbridas (nativas y HTML/CSS preservadas) y apertura en ventana."""

import io
import json
import zipfile
from pathlib import Path

from PIL import Image
from PySide6.QtGui import QTextCursor

from lnc.editor import editor, websheet
from lnc.motor import convert
from lnc.ventana import app
from tests import helpers

TMP = None

_CONTENT_TYPES = """<?xml version="1.0" encoding="UTF-8"?>
<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">
  <Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>
  <Default Extension="xml" ContentType="application/xml"/>
  <Default Extension="jpg" ContentType="image/jpeg"/>
  <Default Extension="png" ContentType="image/png"/>
  <Override PartName="/word/document.xml"
            ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/>
</Types>"""

_W_DECL = (
    'xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main" '
    'xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" '
    'xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" '
    'xmlns:w14="http://schemas.microsoft.com/office/word/2010/wordml"'
)


def _sample_jpg(color=(120, 40, 180), size=(80, 120)):
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def _make_docx(path, body_xml, *, styles_xml="", theme_xml="", footnotes_xml="", numbering_xml="",
               core_xml="", rels=(), media=()):
    """Crea un .docx sintético mínimo válido con los XML y recursos dados."""
    path = Path(path)
    doc_xml = f'<?xml version="1.0" encoding="UTF-8"?><w:document {_W_DECL}><w:body>{body_xml}</w:body></w:document>'
    rel_items = "".join(
        f'<Relationship Id="{rid}" Type="{rtype}" Target="{target}"'
        + (f' TargetMode="{mode}"' if mode else "") + "/>"
        for rid, rtype, target, mode in rels
    )
    rels_xml = ('<?xml version="1.0" encoding="UTF-8"?>'
                f'<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">{rel_items}</Relationships>')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml", _CONTENT_TYPES)
        z.writestr("word/document.xml", doc_xml)
        z.writestr("word/_rels/document.xml.rels", rels_xml)
        if styles_xml:
            z.writestr("word/styles.xml", styles_xml)
        if theme_xml:
            z.writestr("word/theme/theme1.xml", theme_xml)
        if footnotes_xml:
            z.writestr("word/footnotes.xml", footnotes_xml)
        if numbering_xml:
            z.writestr("word/numbering.xml", numbering_xml)
        if core_xml:
            z.writestr("docProps/core.xml", core_xml)
        for name, data in media:
            z.writestr(name, data)
    return path


def test_docx_basic_structure_notes_changes_and_epub():
    """Un .docx con portada, capítulos, formato en línea, notas al pie, control de cambios y listas genera EPUB válido."""
    cover_bytes = _sample_jpg((30, 80, 160), (200, 300))
    illus_bytes = _sample_jpg((180, 90, 40), (160, 120))
    styles_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <w:styles {_W_DECL}>
      <w:style w:type="paragraph" w:styleId="Heading1"><w:name w:val="heading 1"/><w:pPr><w:outlineLvl w:val="0"/></w:pPr></w:style>
      <w:style w:type="paragraph" w:styleId="Heading2"><w:name w:val="heading 2"/><w:pPr><w:outlineLvl w:val="1"/></w:pPr></w:style>
    </w:styles>"""
    footnotes_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <w:footnotes {_W_DECL}>
      <w:footnote w:type="separator" w:id="-1"><w:p/></w:footnote>
      <w:footnote w:id="1"><w:p><w:r><w:t>Aclaración del traductor.</w:t></w:r></w:p></w:footnote>
    </w:footnotes>"""
    numbering_xml = f"""<?xml version="1.0" encoding="UTF-8"?>
    <w:numbering {_W_DECL}>
      <w:abstractNum w:abstractNumId="0"><w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/></w:lvl></w:abstractNum>
      <w:num w:numId="1"><w:abstractNumId w:val="0"/></w:num>
    </w:numbering>"""
    core_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <cp:coreProperties xmlns:cp="http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
                       xmlns:dc="http://purl.org/dc/elements/1.1/">
      <dc:title>Crónica de Prueba</dc:title>
      <dc:creator>Autor Ejemplo</dc:creator>
    </cp:coreProperties>"""
    body = """
      <w:p><w:r><w:drawing><a:blip r:embed="rIdCover"/></w:drawing></w:r></w:p>
      <w:p><w:pPr><w:pStyle w:val="Heading1"/></w:pPr><w:r><w:t>Capítulo 1: El comienzo</w:t></w:r></w:p>
      <w:p>
        <w:r><w:t xml:space="preserve">Texto en </w:t></w:r>
        <w:r><w:rPr><w:b/></w:rPr><w:t>negrita</w:t></w:r>
        <w:r><w:t xml:space="preserve"> y </w:t></w:r>
        <w:r><w:rPr><w:i/></w:rPr><w:t>cursiva</w:t></w:r>
        <w:del w:id="1"><w:r><w:delText>BORRADO</w:delText></w:r></w:del>
        <w:ins w:id="2"><w:r><w:t xml:space="preserve"> añadido</w:t></w:r></w:ins>
        <w:r><w:footnoteReference w:id="1"/></w:r>
        <w:r><w:t>.</w:t></w:r>
      </w:p>
      <w:p><w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr><w:r><w:t>Objeto mágico</w:t></w:r></w:p>
      <w:p><w:pPr><w:jc w:val="center"/></w:pPr><w:r><w:t>* * *</w:t></w:r></w:p>
      <w:p><w:pPr><w:pStyle w:val="Heading2"/></w:pPr><w:r><w:t>Escena 2</w:t></w:r></w:p>
      <w:p><w:r><w:drawing><a:blip r:embed="rIdIllus"/></w:drawing></w:r></w:p>
      <w:p><w:r><w:t>Párrafo final tras la lámina.</w:t></w:r></w:p>
    """
    docx = _make_docx(
        TMP / "Crónica de Prueba - Volumen 01.docx",
        body,
        styles_xml=styles_xml,
        footnotes_xml=footnotes_xml,
        numbering_xml=numbering_xml,
        core_xml=core_xml,
        rels=[
            ("rIdCover", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image", "media/cover.jpg", ""),
            ("rIdIllus", "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image", "media/illus.jpg", ""),
        ],
        media=[("word/media/cover.jpg", cover_bytes), ("word/media/illus.jpg", illus_bytes)],
    )

    book = convert.analyze(docx)
    assert book.title == "Crónica de Prueba"
    assert book.author == "Autor Ejemplo"
    assert book.series == "Crónica de Prueba" and book.volume == "1"
    assert book.cover, "La primera imagen debe tomarse como portada"
    assert len(book.candidates) == 1
    assert convert._plain(book.blocks[book.candidates[0]]) == "Capítulo 1: El comienzo"

    para_html = book.blocks[book.candidates[0] + 1].html
    assert "<b>negrita</b>" in para_html and "<i>cursiva</i>" in para_html
    assert "añadido" in para_html and "BORRADO" not in para_html
    assert '<span class="nota">Aclaración del traductor.</span>' in para_html
    assert any(b.align == "list-disc" for b in book.blocks)
    assert any(b.kind == "break" for b in book.blocks)
    assert any(b.kind == "heading" and b.tag == "h2" for b in book.blocks)
    assert sum(b.kind == "image" for b in book.blocks) == 1  # la portada no se duplica

    out = TMP / "cronica.epub"
    chapters = [(k, convert._plain(book.blocks[k])) for k in book.candidates]
    convert.write_epub(book, chapters, out)
    assert convert.check_epub(out) == []


def test_docx_body_size_subtitles_need_spacing_and_are_not_chapters():
    """El aire separa los subtítulos en negrita de Maryoku 1 y los centrados de Easygoing 1."""
    prose = "<w:p><w:r><w:t>La historia continúa durante nuestro viaje a la aldea.</w:t></w:r></w:p>"
    spacing = '<w:spacing w:before="140" w:after="120"/>'
    bold = "<w:rPr><w:b/></w:rPr>"
    path = _make_docx(TMP / "subtitulos-del-tamano-del-cuerpo.docx", f"""
      <w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>Capítulo 1: Inicio</w:t></w:r></w:p>
      {prose}
      <w:p><w:pPr>{spacing}</w:pPr><w:r>{bold}<w:t>El lado de la bruja</w:t></w:r></w:p>
      {prose}
      <w:p><w:pPr>{spacing}<w:jc w:val="center"/></w:pPr><w:r><w:t>Desde la fortaleza</w:t></w:r></w:p>
      {prose}
      <w:p><w:r>{bold}<w:t>Solo un énfasis</w:t></w:r></w:p>
      {prose}
    """)
    book = convert.analyze(path)
    heads = [(convert._plain(b), b.tag) for b in book.blocks if b.kind == "heading"]
    assert heads == [("Capítulo 1: Inicio", "h1"), ("El lado de la bruja", "h2"), ("Desde la fortaleza", "h2")]
    assert [convert._plain(book.blocks[k]) for k in book.candidates] == ["Capítulo 1: Inicio"]
    path = _make_docx(TMP / "subtitulo-bajo-tercer-nivel.docx", f"""
      <w:p><w:pPr><w:outlineLvl w:val="2"/></w:pPr><w:r><w:t>Inicio</w:t></w:r></w:p>
      {prose}
      <w:p><w:pPr>{spacing}</w:pPr><w:r>{bold}<w:t>El lado de la bruja</w:t></w:r></w:p>
      {prose}
    """)
    book = convert.analyze(path)
    assert [convert._plain(book.blocks[k]) for k in book.candidates] == ["Inicio"]
    assert any(b.tag == "h2" and convert._plain(b) == "El lado de la bruja" for b in book.blocks)


def test_docx_errors_for_legacy_doc_and_corrupt_files():
    """Un .doc antiguo, un archivo vacío o uno dañado dan BookError claro en español."""
    old = TMP / "viejo.doc"
    old.write_bytes(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 64)
    try:
        convert.analyze(old)
        assert False, "Debió fallar con .doc"
    except convert.BookError as e:
        assert ".docx" in str(e)

    empty = TMP / "vacio.docx"
    empty.write_bytes(b"")
    try:
        convert.analyze(empty)
        assert False, "Debió fallar con archivo vacío"
    except convert.BookError as e:
        assert "vacío" in str(e)

    bad = TMP / "roto.docx"
    bad.write_bytes(b"no soy un zip")
    try:
        convert.analyze(bad)
        assert False, "Debió fallar con zip roto"
    except convert.BookError as e:
        assert "válido" in str(e) or "dañado" in str(e)


def test_docx_hybrid_tables_simple_native_and_styled_html():
    """Una tabla simple de Word pasa a <tabla> nativa; una diseñada con colores/bordes/brillo/posición se preserva en HTML/CSS."""
    body = """
      <w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>Capítulo 1: Tablas</w:t></w:r></w:p>
      <w:tbl>
        <w:tblGrid><w:gridCol w:w="3000"/><w:gridCol w:w="7000"/></w:tblGrid>
        <w:tr>
          <w:trPr><w:tblHeader/></w:trPr>
          <w:tc><w:p><w:r><w:t>Atributo</w:t></w:r></w:p></w:tc>
          <w:tc><w:p><w:r><w:t>Valor</w:t></w:r></w:p></w:tc>
        </w:tr>
        <w:tr>
          <w:tc><w:p><w:r><w:t>Nivel</w:t></w:r></w:p></w:tc>
          <w:tc><w:p><w:pPr><w:jc w:val="right"/></w:pPr><w:r><w:t>12</w:t></w:r></w:p></w:tc>
        </w:tr>
      </w:tbl>
      <w:p><w:r><w:t>Entre tablas.</w:t></w:r></w:p>
      <w:tbl>
        <w:tblPr>
          <w:tblW w:w="4000" w:type="pct"/>
          <w:jc w:val="center"/>
          <w:tblBorders>
            <w:top w:val="double" w:sz="12" w:color="004FFF"/>
            <w:bottom w:val="double" w:sz="12" w:color="004FFF"/>
            <w:left w:val="double" w:sz="12" w:color="004FFF"/>
            <w:right w:val="double" w:sz="12" w:color="004FFF"/>
            <w:insideH w:val="dashed" w:sz="6" w:color="3366CC"/>
            <w:insideV w:val="none"/>
          </w:tblBorders>
        </w:tblPr>
        <w:tblGrid><w:gridCol w:w="4000"/><w:gridCol w:w="6000"/></w:tblGrid>
        <w:tr>
          <w:trPr><w:tblHeader/></w:trPr>
          <w:tc>
            <w:tcPr><w:gridSpan w:val="2"/><w:shd w:val="clear" w:fill="001248"/></w:tcPr>
            <w:p><w:pPr><w:jc w:val="center"/></w:pPr>
              <w:r><w:rPr><w:b/><w:color w:val="FFFFFF"/><w14:glow w14:rad="76200"><w14:srgbClr w14:val="00AFFF"/></w14:glow></w:rPr>
              <w:t>VENTANA DE ESTADO</w:t></w:r>
            </w:p>
          </w:tc>
        </w:tr>
        <w:tr>
          <w:tc>
            <w:tcPr><w:shd w:val="clear" w:fill="101820"/></w:tcPr>
            <w:p><w:r><w:rPr><w:color w:val="80D8FF"/></w:rPr><w:t>Nombre</w:t></w:r></w:p>
          </w:tc>
          <w:tc>
            <w:tcPr><w:shd w:val="clear" w:fill="1A2433"/></w:tcPr>
            <w:p><w:r><w:rPr><w:color w:val="FFFFFF"/></w:rPr><w:t>Kaito</w:t></w:r></w:p>
            <w:p><w:r><w:rPr><w:i/><w:color w:val="CCCCCC"/></w:rPr><w:t>Espadachín</w:t></w:r></w:p>
          </w:tc>
        </w:tr>
      </w:tbl>
    """
    docx = _make_docx(TMP / "Tablas.docx", body)
    book = convert.analyze(docx)

    native_rows = [b for b in book.blocks if b.align.startswith("table")]
    raw_tables = [b for b in book.blocks if convert.is_raw_table(b)]
    assert len(native_rows) == 2, f"La tabla simple debe ir como <tabla> nativa: {native_rows}"
    assert native_rows[0].align.startswith("table-head")
    assert "anchos-30-70" in native_rows[0].align
    assert len(raw_tables) == 1, "La tabla diseñada debe preservarse como <table ...>"

    raw = raw_tables[0]
    assert "width: 80%" in raw.opening
    assert "margin: 0.8em auto" in raw.opening
    assert "box-shadow:" in raw.opening
    assert "background-color: #001248" in raw.html
    assert "background-color: #101820" in raw.html
    assert "background-color: #1a2433" in raw.html
    assert "double #004fff" in raw.html
    assert "dashed #3366cc" in raw.html
    assert "text-shadow:" in raw.html
    assert 'colspan="2"' in raw.html
    assert "Espadachín" in raw.html

    # El EPUB generado pasa todas las comprobaciones y conserva los estilos de la tabla
    out = TMP / "tablas.epub"
    convert.write_epub(book, [(0, "Capítulo 1: Tablas")], out)
    assert convert.check_epub(out) == []
    with zipfile.ZipFile(out) as z:
        xhtml = "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith(".xhtml"))
    assert 'class="lnc-word"' in xhtml
    assert "background-color: #1a2433" in xhtml
    assert "double #004fff" in xhtml
    assert "box-shadow:" in xhtml


def test_raw_table_roundtrip_sheet_code_and_websheet():
    """Una tabla HTML/CSS preservada se ve en la hoja Qt, sobrevive a Código HTML/Hoja web y deja editar texto sin perder estilos."""
    line = (
        '<table class="lnc-word" style="border-collapse: collapse; width: 80%; margin: 0.8em auto; box-shadow: 0 0 10px 1px #004fff">'
        '<tbody><tr>'
        '<td style="padding: 4px 6px; background-color: #101820; border: 2px double #004fff">Nombre</td>'
        '<td style="padding: 4px 6px; background-color: #1a2433; border: 2px double #004fff">Kaito</td>'
        '</tr></tbody>'
    )
    # 1. Código HTML ida y vuelta
    code = editor.to_code(f"# Capítulo 1\n\n{line}")
    assert code.splitlines()[1].startswith('<table class="lnc-word"') and code.splitlines()[1].endswith("</table>")
    back = editor.from_code(code)
    assert back.split("\n\n")[1] == line

    # 2. Hoja Qt: carga visual como QTextTable, volcado intacto, y edición de celda preservando CSS
    sheet = helpers.visual_sheet([(0, "# Capítulo 1"), (1, line)])
    assert sheet.content().split("\n\n")[1] == line

    # Localizar la QTextTable creada y verificar sus colores y marca RAW_TABLE
    tbl = None
    b = sheet.document().firstBlock()
    while b.isValid():
        t = editor.table_of(b)
        if t is not None:
            tbl = t
            break
        b = b.next()
    assert tbl is not None and editor.is_raw_table(tbl)
    found = sheet.table_at(tbl.cellAt(0, 0).firstCursorPosition().block())
    assert found is not None and found[2] == [["Nombre", "Kaito"]]
    assert "ancho-80" in found[4] and "pos-centro" in found[4] and "brillo-004fff" in found[4]
    assert editor.table_cell_bgs(tbl) == [["#101820", "#1a2433"]]
    assert tbl.cellAt(0, 0).format().background().color().name() == "#101820"
    assert tbl.cellAt(0, 1).format().background().color().name() == "#1a2433"

    # Editar el texto de la segunda celda y comprobar que se conserva el CSS de tabla y celdas
    cell = tbl.cellAt(0, 1)
    cur = cell.firstCursorPosition()
    cur.setPosition(cell.lastPosition(), QTextCursor.MoveMode.KeepAnchor)
    cur.insertText("Ren")
    edited = sheet.content().split("\n\n")[1]
    assert "Ren</td>" in edited and "Kaito" not in edited
    assert "background-color: #1a2433" in edited
    assert "box-shadow: 0 0 10px 1px #004fff" in edited

    # 3. Hoja web: lines_of conserva <p> internos y estilos dentro de <table>
    dumped = json.dumps([
        {"tag": "h1", "attrs": {}, "html": "Capítulo 1", "token": ""},
        {"tag": "table", "attrs": {"class": "lnc-word", "style": "width: 80%; box-shadow: 0 0 8px #004fff"},
         "html": '<tbody><tr><td style="background-color: #101820"><p>Línea 1</p><p>Línea 2</p></td></tr></tbody>',
         "token": ""},
    ])
    web_back = websheet.lines_of(dumped)
    assert "<p>Línea 1</p><p>Línea 2</p>" in web_back
    assert "background-color: #101820" in web_back


def test_window_opens_docx_and_sources_include_docx():
    """La ventana abre un .docx con vista previa real en A4, sin botones fantasma en pestañas, y _sources incluye .docx."""
    body = """
      <w:p><w:pPr><w:outlineLvl w:val="0"/></w:pPr><w:r><w:t>Capítulo 1</w:t></w:r></w:p>
      <w:p><w:r><w:t>Había una vez una novela ligera escrita en Word.</w:t></w:r></w:p>
    """
    folder = TMP / "carpeta_word"
    folder.mkdir(exist_ok=True)
    docx = _make_docx(folder / "Novela - Volumen 02.docx", body)
    assert docx in app._sources(folder)

    # La vista previa se escribe en el proceso de trabajo: la ventana solo la abre, sin volver a leer el Word
    *_, shown = app._analyze(str(docx))
    assert shown["docx"][0][:2] == b"PK", shown

    def reread(*_args, **_kwargs):
        raise AssertionError("la ventana vuelve a leer el Word")

    real, convert.docx_input.read_docx = convert.docx_input.read_docx, reread
    try:
        doc = convert.open_pdf(docx, preview=shown["docx"])
        assert doc is not None and doc.docx_pages and doc.docx_pages[0][0] == 0, getattr(doc, "docx_pages", None)
    finally:
        convert.docx_input.read_docx = real

    root, win = helpers.visible_window()
    try:
        assert not win.tabs.usesScrollButtons(), "QTabBar no debe sacar botones fantasma al cambiar PDF -> Word"
        win.open_path(str(docx))
        assert helpers.wait_for(lambda: win.book is not None and not win.done, 15.0)
        assert win.source_name() == "Word"
        assert win.pdf_doc is not None and win.pdf_doc.page_count >= 1
        assert getattr(win.pdf_doc, "docx_pages", None) is not None
        assert win.book.series == "Novela" and win.book.volume == "2"
        assert len(win.book.candidates) == 1
        # Comprobar que BASE_CSS envuelve palabras largas sin espacio en párrafos para no desbordar el EPUB
        assert "overflow-wrap: break-word" in convert.BASE_CSS.splitlines()[1]
    finally:
        root.destroy()


def test_native_table_colors_glow_borders_layout_and_cell_bgs():
    """Las tablas nativas <tabla> admiten colores, brillo, estilo de borde, ancho/posición y color por celda en hoja, código, web y EPUB."""
    opts = ["juego", "borde-doble", "ancho-80", "pos-centro", "fondo-050a18", "borde-004fff",
            "texto-e8f4ff", "brillo-00afff", "fondos-001248-1a2433"]
    head_line = convert.align_prefix(convert.table_align(True, opts)) + "Atributo | Valor"
    body_opts = ["juego", "borde-doble", "ancho-80", "pos-centro", "fondo-050a18", "borde-004fff",
                 "texto-e8f4ff", "brillo-00afff", "fondos-_-102030"]
    body_line = convert.align_prefix(convert.table_align(False, body_opts)) + "Nivel | 99"

    # 1. Ida y vuelta en hoja Qt + métodos de edición visual
    sheet = helpers.visual_sheet([(0, "# Capítulo 1"), (1, head_line), (2, body_line)])
    dumped = sheet.content().split("\n\n")
    assert dumped[1] == head_line and dumped[2] == body_line

    tbl = editor.table_of(sheet.document().findBlockByNumber(1))
    if tbl is None:
        b = sheet.document().firstBlock()
        while b.isValid() and tbl is None:
            tbl = editor.table_of(b)
            b = b.next()
    assert tbl is not None and not editor.is_raw_table(tbl)
    assert editor.table_cell_bgs(tbl) == [["#001248", "#1a2433"], ["", "#102030"]]
    assert tbl.cellAt(0, 0).format().background().color().name() == "#001248"
    assert tbl.cellAt(1, 1).format().background().color().name() == "#102030"

    # Cambiar color de celda, estilo de borde, colores de tabla y ancho desde la hoja
    cur = tbl.cellAt(1, 0).firstCursorPosition()
    sheet.setTextCursor(cur)
    sheet.set_cell_bg("#223344")
    sheet.set_table_border_style("borde-discontinuo")
    sheet.set_table_layout(60, "pos-derecha")
    sheet.set_table_colors({"fondo": "#111111", "borde": "#ff5500", "texto": "#ffffff", "brillo": "none"})
    updated = sheet.content().split("\n\n")
    assert "borde-discontinuo" in updated[1]
    assert "ancho-60" in updated[1] and "pos-derecha" in updated[1]
    assert "sin-brillo" in updated[1] and "borde-ff5500" in updated[1]
    assert "fondos-223344-102030" in updated[2]

    # 2. Ida y vuelta en Código HTML y Hoja web
    code = editor.to_code(sheet.content())
    assert editor.from_code(code) == sheet.content()
    html_page = websheet.page([head_line, body_line], {})
    assert "background-color: #001248" in html_page
    assert "box-shadow: 0 0 10px 1px #00afff" in html_page
    assert "width: 80%" in html_page

    # 3. Generación de EPUB válido con todos los estilos aplicados
    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1")], [0])
    convert.edit_section(book, 0, 1, f"# Capítulo 1\n\n{head_line}\n\n{body_line}", exact=True)
    out = TMP / "tabla_nativa_diseno.epub"
    convert.write_epub(book, [(0, "Capítulo 1")], out)
    assert convert.check_epub(out) == []
    with zipfile.ZipFile(out) as z:
        xhtml = "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith(".xhtml"))
    assert "width: 80%" in xhtml and "margin: 0.8em auto" in xhtml
    assert "box-shadow: 0 0 10px 1px #00afff" in xhtml
    assert "border-style: double" in xhtml and "border-color: #004fff" in xhtml
    assert "background-color: #001248" in xhtml and "background-color: #102030" in xhtml


def test_dark_mode_keeps_styled_tables_and_raw_tables_are_fully_editable():
    """En modo oscuro se conservan los diseños de tablas y las tablas importadas de Word se editan completas (filas, columnas, colores, bordes, posición y diálogo)."""
    from lnc.editor import webview

    # 1. Modo oscuro: EPUB (DARK) y Hoja web (SHEET_DARK) protegen tablas diseñadas de Word y tablas nativas con color
    assert ":not(table.lnc-word)" in webview.DARK and ":not(table.lnc-word *)" in webview.DARK
    assert ":not(table.tabla.juego)" in webview.DARK and ":not(table.tabla[style])" in webview.DARK
    assert ":not(table.lnc-word)" in webview.SHEET_DARK and ":not(p.tabla.juego)" in webview.SHEET_DARK
    assert "table.lnc-word { color: #1a1a1a; }" in webview.DARK

    # 2. Edición completa de una tabla de Word (RAW_TABLE) desde la hoja Qt
    line = (
        '<table class="lnc-word" style="border-collapse: collapse; width: 80%; margin: 0.8em auto; box-shadow: 0 0 10px 1px #004fff">'
        '<tbody><tr>'
        '<td style="padding: 4px 6px; background-color: #101820; border: 2px double #004fff">Nombre</td>'
        '<td style="padding: 4px 6px; background-color: #1a2433; border: 2px double #004fff">Kaito</td>'
        '</tr></tbody>'
    )
    sheet = helpers.visual_sheet([(0, "# Capítulo 1"), (1, line), (2, "Párrafo final.")])

    def find_table():
        b = sheet.document().firstBlock()
        while b.isValid():
            if (t := editor.table_of(b)) is not None:
                return t
            b = b.next()
        return None

    tbl = find_table()
    assert tbl is not None and editor.is_raw_table(tbl)
    sheet.setTextCursor(tbl.cellAt(0, 0).firstCursorPosition())

    # Insertar fila abajo (clona estilos de celda) y deshacer
    assert sheet.insert_row(False)
    tbl = find_table()
    assert tbl.rows() == 2 and tbl.columns() == 2
    assert "background-color: #101820" in sheet.content()
    sheet.undo()
    assert find_table().rows() == 1

    # Volver a insertar fila y columna, cambiar color de celda, borde, posición y brillo
    tbl = find_table()
    sheet.setTextCursor(tbl.cellAt(0, 0).firstCursorPosition())
    assert sheet.insert_row(False)
    assert sheet.insert_column(False)
    tbl = find_table()
    assert tbl.rows() == 2 and tbl.columns() == 3

    sheet.setTextCursor(tbl.cellAt(0, 1).firstCursorPosition())
    sheet.set_cell_bg("#5c1a1a")
    sheet.set_table_layout(60, "pos-derecha")
    sheet.set_table_border_style("borde-punteado")
    sheet.set_table_colors({"brillo": "#00ffaa"})
    assert sheet.toggle_head()
    dumped = sheet.content().split("\n\n")[1]
    assert "background-color: #5c1a1a" in dumped
    assert "width: 60%" in dumped and "margin: 0.8em 0 0.8em auto" in dumped
    assert "dotted" in dumped
    assert "box-shadow: 0 0 10px 1px #00ffaa" in dumped
    assert "<thead>" in dumped

    # Eliminar fila y columna
    tbl = find_table()
    sheet.setTextCursor(tbl.cellAt(1, 2).firstCursorPosition())
    assert sheet.delete_column()
    assert sheet.delete_row()
    tbl = find_table()
    assert tbl.rows() == 1 and tbl.columns() == 2

    # Unir y separar celdas
    tbl = find_table()
    cur = tbl.cellAt(0, 0).firstCursorPosition()
    cur.setPosition(tbl.cellAt(0, 1).lastPosition(), QTextCursor.MoveMode.KeepAnchor)
    sheet.setTextCursor(cur)
    assert sheet.merge_cells()
    assert 'colspan="2"' in sheet.content()
    tbl = find_table()
    sheet.setTextCursor(tbl.cellAt(0, 0).firstCursorPosition())
    assert sheet.split_cell()
    assert 'colspan="2"' not in sheet.content()

    # Editar mediante set_table (como hace el diálogo «Editar tabla…»)
    found = sheet.table_at()
    assert found is not None
    sheet.set_table(
        [["Atributo", "Valor"], ["Nivel", "50"]],
        head=True, replace=found[:2],
        options=["ancho-70", "pos-centro", "borde-doble", "borde-d4af37", "brillo-ffd54f"],
        aligns=["cc", "id"], valigns=["mm", "aa"],
        cell_bgs=[["#2b2111", "#2b2111"], ["#101820", "#174527"]],
    )
    after_dialog = sheet.content().split("\n\n")[1]
    assert 'class="lnc-word"' in after_dialog
    assert "width: 70%" in after_dialog and "margin: 0.8em auto" in after_dialog
    assert "double #d4af37" in after_dialog and "box-shadow: 0 0 10px 1px #ffd54f" in after_dialog
    assert "background-color: #174527" in after_dialog
    assert "Párrafo final." in sheet.content()

    # 3. En el editor de texto real, entrar en la tabla Word muestra la pestaña contextual «Tabla»
    blocks = [
        convert.Block("heading", 1, "Capítulo 1"),
        convert.Block("p", 1, line.split(">", 1)[1].removesuffix("</table>"), tag="table", opening=line.split(">", 1)[0] + ">"),
    ]
    root, win, ed = helpers.editor_on(blocks, [0])
    try:
        t = None
        b = ed.sheet.document().firstBlock()
        while b.isValid() and t is None:
            t = editor.table_of(b)
            b = b.next()
        assert t is not None and editor.is_raw_table(t)
        ed.sheet.setTextCursor(t.cellAt(0, 0).firstCursorPosition())
        ed.update_tools()
        assert ed.ribbon_tabs.isTabVisible(ed.table_tab)

        # 4. Escribir directamente en la tabla NO debe llamar a side_web.patch con HTML roto, sino marcar epub_stale y programar draw_web
        patched_calls = []

        class _FakeWeb:
            def patch(self, k, h, on_miss=None):
                patched_calls.append((k, h))

        ed.side_web = _FakeWeb()
        ed.web_shown = lambda: True
        ed.epub_lines = ed.sheet.all_lines()
        ed.epub_stale = False
        cur = t.cellAt(0, 1).firstCursorPosition()
        cur.insertText("X")
        ed.patch_epub()
        assert patched_calls == [], f"patch_epub no debe parchear innerHTML de una RAW_TABLE: {patched_calls}"
        assert ed.epub_stale is True
        assert "web" in ed.pending
        ed.sheet.undo()
    finally:
        ed.win.close()
        root.destroy()


def test_table_mark_epub_hr_invisible_and_image_alignment():
    """mark_epub señala y mantiene la vista EPUB en cualquier celda de tabla; <hr/> no enseña texto HTML en Hoja; las imágenes se alinean (izq, centro, der, justificado)."""
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QImage, QTextCursor

    # 1. <hr/> en Hoja Qt: sin texto HTML literal visible, pero se vuelca como <hr/>
    sheet_hr = helpers.visual_sheet([(0, "Antes de la raya"), (1, "<hr/>"), (2, "Después de la raya")])
    hr_block = sheet_hr.document().findBlockByNumber(1)
    assert hr_block.text() == editor.VOID_CHAR, f"<hr/> no debe mostrar texto literal: {hr_block.text()!r}"
    assert sheet_hr.content() == "Antes de la raya\n\n<hr/>\n\nDespués de la raya"

    # 2. mark_epub en tabla Word (RAW_TABLE) y tabla nativa: cualquier celda resuelve el data-lnc real de la tabla
    raw_line = (
        '<table class="lnc-word" style="width: 80%; margin: 0.8em auto; border-collapse: collapse">'
        '<tbody><tr><td>A1</td><td>B1</td></tr><tr><td>A2</td><td>B2</td></tr></tbody></table>'
    )
    img_bytes = _sample_jpg((60, 40, 110), (120, 80))
    blocks = [
        convert.Block("heading", 1, "Capítulo 1"),
        convert.Block("p", 1, "Introducción."),
        convert.Block("p", 1, raw_line.split(">", 1)[1].removesuffix("</table>"), tag="table", opening=raw_line.split(">", 1)[0] + ">"),
        convert.Block("p", 1, "Col 1 | Col 2", align="table-head"),
        convert.Block("p", 1, "Val 1 | Val 2", align="table"),
        convert.Block("image", 1, image=img_bytes),
    ]
    # Comprobar sellado en write_epub(stamp=True)
    stamped_out = TMP / "stamped_tables.epub"
    convert.write_epub(convert.Book("Libro", "", b"", list(blocks), [0]), [(0, "Capítulo 1")], stamped_out, stamp=True)
    with zipfile.ZipFile(stamped_out) as z:
        xhtml = "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith(".xhtml"))
    assert '<table data-lnc="2" class="lnc-word"' in xhtml
    assert '<tr data-lnc="4">' in xhtml

    root, win, ed = helpers.editor_on(blocks, [0])
    try:
        marks = []

        class _CaptureWeb:
            def mark(self, text, color, nth=0, image=-1, line=-1):
                marks.append((text, nth, image, line))

        ed.side_web = _CaptureWeb()
        ed.web_shown = lambda: True

        # Buscar la tabla Word (RAW_TABLE) y la tabla nativa en la hoja
        tables = []
        b = ed.sheet.document().firstBlock()
        while b.isValid():
            t = editor.table_of(b)
            if t is not None and t not in tables:
                tables.append(t)
            b = b.next()
        assert len(tables) == 2 and editor.is_raw_table(tables[0]) and not editor.is_raw_table(tables[1])

        # Celda (1, 1) de la tabla Word -> debe resolver line=2 (no -1)
        ed.sheet.setTextCursor(tables[0].cellAt(1, 1).firstCursorPosition())
        marks.clear()
        ed.mark_epub()
        assert marks and marks[-1][3] == 2, f"mark_epub en RAW_TABLE (1,1) debe devolver line=2: {marks}"

        # Celda (1, 1) de la tabla nativa -> debe resolver line=4 (no -1)
        ed.sheet.setTextCursor(tables[1].cellAt(1, 1).firstCursorPosition())
        marks.clear()
        ed.mark_epub()
        assert marks and marks[-1][3] == 4, f"mark_epub en tabla nativa (1,1) debe devolver line=4: {marks}"

        # 3. Alineación de imagen desde la hoja y reflejo en los botones de la cinta
        img_block = None
        b = ed.sheet.document().firstBlock()
        while b.isValid():
            if any(name.startswith("Ilustración ") for name in editor.objects_of(b)):
                img_block = b
                break
            b = b.next()
        assert img_block is not None
        ed.sheet.setTextCursor(QTextCursor(img_block))
        ed.update_tools()
        assert ed.center_btn.isChecked() and not ed.left_btn.isChecked() and not ed.right_btn.isChecked() and not ed.justify_btn.isChecked()

        # Izquierda
        ed.sheet.set_align(None)
        ed.update_tools()
        assert ed.left_btn.isChecked() and not ed.center_btn.isChecked()
        assert img_block.blockFormat().alignment() == Qt.AlignmentFlag.AlignLeft
        assert "<izquierda>[Ilustración 5]" in ed.sheet.content()

        # Derecha
        ed.sheet.set_align("right")
        ed.update_tools()
        assert ed.right_btn.isChecked() and not ed.left_btn.isChecked()
        assert img_block.blockFormat().alignment() == Qt.AlignmentFlag.AlignRight
        assert "<derecha>[Ilustración 5]" in ed.sheet.content()

        # Justificado (ancho completo de hoja: 420 px)
        ed.sheet.toggle_justify()
        ed.update_tools()
        assert ed.justify_btn.isChecked() and not ed.right_btn.isChecked()
        assert "<justificado>[Ilustración 5]" in ed.sheet.content()
        img_fmt = img_block.begin().fragment().charFormat().toImageFormat()
        assert abs(img_fmt.width() - 420.0) < 1.0

        # Deshacer vuelve a Derecha
        ed.sheet.undo()
        assert "<derecha>[Ilustración 5]" in ed.sheet.content()

        # Centro devuelve la marca limpia sin prefijo
        ed.sheet.set_align("center")
        ed.update_tools()
        assert ed.center_btn.isChecked()
        assert "\n\n[Ilustración 5]" in ed.sheet.content()
    finally:
        ed.win.close()
        root.destroy()

    # 4. Ida y vuelta en Código HTML, Hoja web y EPUB válido para las 4 alineaciones de imagen
    for align_code, prefix, expected_cls in (
        ("left", "<izquierda>", 'img-left'),
        ("right", "<derecha>", 'img-right'),
        ("justify", "<justificado>", 'img-justify'),
        ("", "", ""),
    ):
        line = f"{prefix}[Ilustración 1]"
        code = editor.to_code(f"# Capítulo 1\n\n{line}")
        if expected_cls:
            assert f'class="{expected_cls}"' in code
        assert editor.from_code(code) == f"# Capítulo 1\n\n{line}"

        book = convert.Book("Libro", "", b"", [
            convert.Block("heading", 1, "Capítulo 1"),
            convert.Block("image", 1, image=img_bytes),
        ], [0])
        convert.edit_section(book, 0, 2, f"# Capítulo 1\n\n{line}", exact=True)
        assert book.blocks[1].align == align_code

        # Hoja web
        files, objs, path, head, body_attrs = websheet.sources(book, 0, 2, ["# Capítulo 1", line], {})
        page_html = websheet.page(["# Capítulo 1", line], objs, head, body_attrs, path)
        if expected_cls:
            assert f'class="lnc-obj {expected_cls}"' in page_html
        dumped_web = json.dumps([
            {"tag": "h1", "attrs": {}, "html": "Capítulo 1", "token": ""},
            {"tag": "figure", "attrs": {"class": f"lnc-obj {expected_cls}".strip()}, "html": "", "token": line},
        ])
        assert websheet.lines_of(dumped_web) == f"# Capítulo 1\n\n{line}"

        # EPUB
        out = TMP / f"img_align_{align_code or 'center'}.epub"
        convert.write_epub(book, [(0, "Capítulo 1")], out)
        assert convert.check_epub(out) == []
        with zipfile.ZipFile(out) as z:
            sec = "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith(".xhtml"))
        if expected_cls:
            assert f'<div class="img {expected_cls}">' in sec
        else:
            assert '<div class="img">' in sec


def test_changes_styled_tables_dialog_row_heights_and_dark_highlights():
    """Historial muestra tablas con estilos (no HTML crudo); «Editar tabla» ajusta altura de filas multilínea; modo oscuro conserva resaltados y colores de texto."""
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QTextBrowser
    from lnc.editor import webview
    from lnc.editor.texteditor import reviews, tables

    # 1. «Todos los cambios» con tabla Word (RAW_TABLE): sin HTML crudo, con estilos y diff por celda
    raw_before = (
        '<table class="lnc-word" style="width: 90%; margin: 0.8em auto; border-collapse: collapse">'
        '<colgroup><col style="width: 22%"/><col style="width: 26%"/><col style="width: 52%"/></colgroup>'
        '<thead><tr><th style="background-color: #1e293b; color: #ffffff">Rama</th>'
        '<th style="background-color: #991b1b; color: #ffffff">Fuego</th>'
        '<th style="background-color: #1d4ed8; color: #ffffff">Detalle</th></tr></thead>'
        '<tbody><tr><td style="background-color: #e2e8f0">Ataque</td>'
        '<td style="background-color: #fee2e2">Lanza Solar</td>'
        '<td style="background-color: #dbeafe"><p>Línea uno</p><p>Línea dos</p></td></tr></tbody></table>'
    )
    raw_after = (
        raw_before.replace('width: 26%', 'width: 34%').replace('width: 52%', 'width: 44%')
        .replace('Lanza Solar', 'Lanza Estelar')
    )
    tint = {"old": "#5a2020", "new": "#205a20"}
    old_h, new_h = reviews._diff_sides(raw_before, raw_after, tint)
    for fragment in (old_h, new_h):
        assert "<colgroup>" not in fragment and "&lt;td" not in fragment and "&lt;colgroup" not in fragment
        assert 'bgcolor="#1e293b"' in fragment and 'bgcolor="#991b1b"' in fragment and 'bgcolor="#fee2e2"' in fragment
        assert "Anchos:" in fragment
    assert f'<span style="background-color:{tint["old"]}">Solar</span>' in old_h
    assert f'<span style="background-color:{tint["new"]}">Estelar</span>' in new_h

    # En la ventana real «Todos los cambios» (QTextBrowser), el texto visible no contiene etiquetas HTML
    blocks = [
        convert.Block("heading", 1, "Capítulo 1"),
        convert.Block("p", 1, raw_before.split(">", 1)[1].removesuffix("</table>"),
                      tag="table", opening=raw_before.split(">", 1)[0] + ">"),
    ]
    root, win, ed = helpers.editor_on(blocks, [0])
    try:
        t = None
        b = ed.sheet.document().firstBlock()
        while b.isValid() and t is None:
            t = editor.table_of(b)
            b = b.next()
        assert t is not None
        cur = t.cellAt(1, 1).firstCursorPosition()
        cur.insertText("Nueva ")
        ed.show_all_changes()
        browser = ed.changes_window.findChild(QTextBrowser)
        plain = browser.toPlainText()
        html_out = browser.toHtml()
        ed.changes_window.close()
        assert "<colgroup>" not in plain and "<td" not in plain and "border-top:" not in plain, plain
        assert "Lanza Solar" in plain and "Nueva" in plain
        assert "#1e293b" in html_out and "#fee2e2" in html_out

        # 2. Diálogo «Editar tabla»: filas con varias líneas y texto largo se muestran completas (sin recortarse a 30 px)
        long_cell = (
            "<b>◆ Lectura Instantánea (Rango S)</b><br/>"
            "◆ Barrera de Tinta Astral (Nv. 8)<br/>"
            "◆ <i>Invocación de Códice Sellado con descripción extensa que ocupa varias líneas en la celda</i>"
        )
        ed.sheet.setTextCursor(QTextCursor(ed.sheet.document().firstBlock()))
        ed.sheet.set_table([["Atributo", "Valor"], ["Nombre", "Kaito"], ["Habilidades", long_cell]], head=True)
        t2 = None
        b = ed.sheet.document().firstBlock()
        while b.isValid():
            cand = editor.table_of(b)
            if cand is not None and not editor.is_raw_table(cand):
                t2 = cand
                break
            b = b.next()
        assert t2 is not None
        ed.sheet.setTextCursor(t2.cellAt(0, 0).firstCursorPosition())
        measured = {}

        def inspect_dialog():
            dlg = getattr(ed, "table_window", None)
            if dlg is not None:
                dlg.parts["fit_rows"]()
                g = dlg.parts["table"]
                measured["short"] = g.rowHeight(1)
                measured["tall"] = g.rowHeight(2)
                dlg.reject()

        QTimer.singleShot(80, inspect_dialog)
        tables.show(ed, ed.sheet.table_at())
        assert measured.get("tall", 0) > measured.get("short", 0) + 30, f"La fila multilínea debe crecer: {measured}"
        assert measured["tall"] >= 65, f"La fila multilínea quedó demasiado baja: {measured}"
    finally:
        ed.win.done(0)
        root.destroy()

    # 3. Modo oscuro conserva resaltados (<mark>, background-color) y colores de texto (color) en EPUB y Hoja web
    for css in (webview.DARK, webview.SHEET_DARK):
        assert ":not(mark):not(mark *)" in css
        assert ':not(span[style*="background"]):not(span[style*="background"] *)' in css
        assert ':not(span[style*="color"]):not(span[style*="color"] *)' in css
        assert "color: #1a1a1a !important;" in css


def test_individual_table_borders_markup_sheet_dialog_raw_and_epub():
    """Los bordes individuales por celda y lado se editan desde el diálogo «Editar tabla» y desde la hoja, sincronizan
    el lado vecino en border-collapse y se conservan en hoja Qt, código HTML, hoja web, tablas Word y EPUB."""
    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QTextCursor, QTextFrameFormat
    from PySide6.QtWidgets import QTableWidgetSelectionRange
    from lnc.editor import websheet
    from lnc.editor.texteditor import tables

    # 1. Codificación y decodificación canónica (incluidos colores que empiezan por 1-4 sin grosor)
    spec_row = [
        {"top": {"style": "none"}, "bottom": {"style": "double", "width": 3, "color": "#ffd700"}},
        {"left": {"style": "dashed", "width": 2, "color": "#112233"}, "right": {"style": "solid", "color": "#223344"}},
    ]
    opts = convert.cell_borders_options(spec_row)
    assert opts == ["bordes-t0_bd3ffd700-lg2112233_rs223344"]
    decoded = convert.cell_borders(opts, 2)
    assert decoded[0]["top"] == {"style": "none", "width": 0, "color": ""}
    assert decoded[0]["bottom"] == {"style": "double", "width": 3, "color": "#ffd700"}
    assert decoded[1]["left"] == {"style": "dashed", "width": 2, "color": "#112233"}
    assert decoded[1]["right"] == {"style": "solid", "width": 0, "color": "#223344"}

    # 2. Edición directa desde la hoja Qt (sincronización del lado compartido y deshacer)
    sheet = helpers.visual_sheet([
        (0, "# Capítulo 1"),
        (1, "<tabla cabecera juego>Atributo | Valor"),
        (2, "<tabla juego>Nombre | Kaito"),
        (3, "<tabla juego>Nivel | 42"),
    ])
    tbl = editor.table_of(sheet.document().findBlockByNumber(1))
    assert tbl is not None
    sheet.setTextCursor(tbl.cellAt(0, 0).firstCursorPosition())
    assert sheet.set_cell_borders("bottom", {"style": "double", "width": 3, "color": "#ffd700"})
    cf00 = tbl.cellAt(0, 0).format().toTableCellFormat()
    cf10 = tbl.cellAt(1, 0).format().toTableCellFormat()
    cf01 = tbl.cellAt(0, 1).format().toTableCellFormat()
    assert cf00.bottomBorderStyle() == QTextFrameFormat.BorderStyle.BorderStyle_Double
    assert cf00.bottomBorderBrush().color().name() == "#ffd700"
    assert cf10.topBorderStyle() == QTextFrameFormat.BorderStyle.BorderStyle_Double
    assert cf10.topBorderBrush().color().name() == "#ffd700"
    assert cf01.bottomBorderStyle() == QTextFrameFormat.BorderStyle.BorderStyle_Solid

    dumped = sheet.content()
    assert "bordes-bd3ffd700" in dumped and "bordes-td3ffd700" in dumped
    assert editor.from_code(editor.to_code(dumped)) == dumped
    ws_html = websheet.page(dumped.split("\n\n"), {})
    assert "border-bottom: 3px double #ffd700" in ws_html and "border-top: 3px double #ffd700" in ws_html

    # Deshacer devuelve el borde anterior
    sheet.undo()
    assert tbl.cellAt(0, 0).format().toTableCellFormat().bottomBorderStyle() == QTextFrameFormat.BorderStyle.BorderStyle_Solid

    # 3. Diálogo «Editar tabla» -> pestaña «Bordes» -> «Celdas elegidas» (selección múltiple, ocultar un lado, EPUB)
    blocks = [
        convert.Block("heading", 1, "Capítulo 1"),
        convert.Block("p", 1, "Atributo | Valor", align="table-head:juego"),
        convert.Block("p", 1, "Nombre | Kaito", align="table:juego"),
        convert.Block("p", 1, "Nivel | 42", align="table:juego"),
    ]
    root, _win, ed = helpers.editor_on(blocks, [0])
    try:
        t = editor.table_of(ed.sheet.document().findBlockByNumber(1))
        assert t is not None
        ed.sheet.setTextCursor(t.cellAt(0, 0).firstCursorPosition())

        def edit_borders():
            dlg = ed.table_window
            p = dlg.parts
            p["props_tabs"].setCurrentIndex(1)
            p["set_border_scope"](1)
            g = p["table"]
            # Fila 0 entera -> borde inferior doble dorado
            g.setCurrentCell(0, 0)
            g.setRangeSelected(QTableWidgetSelectionRange(0, 0, 0, 1), True)
            assert p["border_edge_btns"]["inner_v"].isEnabled()
            assert not p["border_edge_btns"]["inner_h"].isEnabled()
            p["cell_border_style"].setCurrentIndex(p["cell_border_style"].findData("double"))
            p["pick_cell_border_color"]("#ffd700")
            p["apply_cell_border"]("bottom")
            # Solo celda (2, 0) -> ocultar borde derecho (también oculta el izquierdo de (2, 1))
            g.clearSelection()
            g.setCurrentCell(2, 0)
            p["apply_cell_border"]("right", {"style": "none"})
            dlg.accept()

        QTimer.singleShot(60, edit_borders)
        tables.show(ed, ed.sheet.table_at(), start_tab=1, start_border_scope=1)
        out_text = ed.sheet.content()
        assert "bordes-bd3ffd700-bd3ffd700" in out_text
        assert "bordes-td3ffd700-td3ffd700" in out_text
        assert "bordes-r0-l0" in out_text

        # Exportar a EPUB válido con los bordes individuales en el XHTML
        book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1")], [0])
        convert.edit_section(book, 0, 1, out_text, exact=True)
        out_epub = TMP / "tabla_bordes_individuales.epub"
        convert.write_epub(book, [(0, "Capítulo 1")], out_epub)
        assert convert.check_epub(out_epub) == []
        with zipfile.ZipFile(out_epub) as z:
            xhtml = "\n".join(z.read(n).decode("utf-8", "replace") for n in z.namelist() if n.endswith(".xhtml"))
        assert "border-bottom: 3px double #ffd700" in xhtml
        assert "border-top: 3px double #ffd700" in xhtml
        assert "border-right: 0" in xhtml and "border-left: 0" in xhtml

        # 4. RAW_TABLE (Word HTML) conserva y edita bordes individuales desde el diálogo
        raw_line = (
            '<table class="lnc-word" style="border-collapse: collapse; width: 100%">'
            '<tbody><tr>'
            '<td style="padding: 4px; border: 1px solid #888888; border-bottom: 2px dashed #cc3333">A</td>'
            '<td style="padding: 4px; border: 1px solid #888888">B</td>'
            '</tr><tr>'
            '<td style="padding: 4px; border: 1px solid #888888; border-top: 2px dashed #cc3333">C</td>'
            '<td style="padding: 4px; border: 1px solid #888888">D</td>'
            '</tr></tbody>'
        )
        ed.sheet.set_content([(0, "# Capítulo 1"), (1, raw_line)], {})
        rt = editor.table_of(ed.sheet.document().findBlockByNumber(1))
        assert rt is not None and editor.is_raw_table(rt)
        cbs = editor.table_cell_borders(rt)
        assert cbs[0][0]["bottom"] == {"style": "dashed", "width": 2, "color": "#cc3333"}
        assert cbs[1][0]["top"] == {"style": "dashed", "width": 2, "color": "#cc3333"}
        ed.sheet.setTextCursor(rt.cellAt(0, 1).firstCursorPosition())
        assert ed.sheet.set_cell_borders("left", {"style": "none"})
        raw_after = ed.sheet.content()
        assert "border-left: 0" in raw_after and "border-right: 0" in raw_after
        assert "border-bottom: 2px dashed #cc3333" in raw_after
    finally:
        ed.win.done(0)
        root.destroy()





