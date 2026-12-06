import os
import re
import zipfile
import pymupdf
from lnc.motor import convert

TMP = None


HEADER = "Mi Novela - Volumen 1"


FOOTER = "Grupo Traductor"


def line(text, width):
    """Rellena text hasta width caracteres: en Courier todas las líneas llenas acaban en el mismo x."""
    return (text + " relleno" * 20)[:width]


def add_page(doc, number, lines):
    """lines: [(x, y, texto, tamaño, fuente)]. Añade encabezado y pie como haría Word."""
    p = doc.new_page(width=595, height=842)
    p.insert_text((72, 40), HEADER, fontsize=10, fontname="hebo")
    p.insert_text((72, 815), f"{FOOTER}   {number}", fontsize=10, fontname="helv")
    for x, y, text, size, font in lines:
        p.insert_text((x, y), text, fontsize=size, fontname=font)
    return p


def make_novel():
    doc = pymupdf.open()
    # 1: índice del PDF (no debe generar capítulos)
    add_page(doc, 1, [
        (72, 100, "Contenido", 20, "hebo"),
        (72, 140, "Capitulo 1: Inicio .......... 3", 11, "helv"),
        (72, 160, "Capitulo 2: Final .......... 4", 11, "helv"),
        (72, 180, "Parte especial .......... 5", 11, "helv"),
    ])
    # 2: ilustración a página completa
    p = add_page(doc, 2, [])
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 85), False)
    pix.clear_with(180)
    p.insert_image(p.rect, pixmap=pix, keep_proportion=False)
    # 3: capítulo 1
    add_page(doc, 3, [
        (72, 100, "Capitulo 1: Inicio", 20, "helv"),
        (92, 140, line("Primera linea del primer parrafo", 57), 11, "cour"),
        (72, 154, line("Segunda linea del primer parrafo", 60), 11, "cour"),
        (72, 168, "fin del primer parrafo.", 11, "cour"),
        (280, 196, "* * *", 11, "helv"),
        (92, 224, "Ella penso ", 11, "cour"),        # dos spans en la misma línea base,
        (164.6, 224, "que era tarde.", 11, "coit"),  # el segundo en cursiva
        (92, 252, line("Parte de mi queria quedarse en casa", 57), 11, "cour"),
        (72, 266, line("Tom & Jerry <3 en la linea siguiente", 60), 11, "cour"),
        (72, 280, line("y la historia sigue en la", 60), 11, "cour"),
    ])
    # 4: continuación del párrafo y capítulo 2
    add_page(doc, 4, [
        (72, 100, "pagina siguiente sin problemas.", 11, "cour"),
        (72, 150, "Capitulo 2: Final", 20, "helv"),
        (92, 190, "Fin.", 11, "cour"),
        (92, 218, "Dijo ", 11, "cour"),          # cursiva pegada a la coma: sin espacio entre ellas
        (125, 218, "hola", 11, "coit"),
        (151.4, 218, ", y se fue.", 11, "cour"),
        (92, 246, "Palabra", 11, "cour"),        # palabras en spans separados por un hueco visible
        (160, 246, "separada.", 11, "cour"),
    ])
    # 5: guion de partición dentro de una cursiva
    add_page(doc, 5, [
        (92, 142, (("relleno " * 10) + "con una ")[-52:], 11, "cour"),
        (435.2, 142, "pala-", 11, "coit"),                # guion dentro de una cursiva
        (72, 156, "bra", 11, "coit"),
        (91.8, 156, " final.", 11, "cour"),
    ])
    path = TMP / "novela.pdf"
    doc.save(path)
    return path


def plain(html_text):
    return re.sub(r"<[^>]+>", "", html_text)


def styled_book():
    blocks = [convert.Block("heading", 1, "Capítulo 3: La Guarida"), convert.Block("p", 1, "Uno."),
              convert.Block("break", 1), convert.Block("p", 1, "Dos."),
              convert.Block("heading", 2, "Epílogo"), convert.Block("p", 2, "Fin.")]
    return convert.Book("Libro", "", JPEG, blocks, [0, 4])


PAGE_MARK = re.compile(r'<span epub:type="pagebreak"[^>]*></span>')


def epub_file(path, name, marks=False):
    """Un archivo del EPUB; sin las marcas de página, salvo que la prueba sea de ellas."""
    with zipfile.ZipFile(path) as z:
        text = z.read(name).decode()
    return text if marks else PAGE_MARK.sub("", text)


def make_covers():
    """Página 1: ilustración que tapa el título, repetido en la 2. Página 3: fondo decorativo bajo un título."""
    doc = pymupdf.open()
    pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 85), False)
    pix.clear_with(20)
    p = add_page(doc, 1, [(150, 150, "Capitulo 1: Inicio!", 16, "hebo")])  # la repetición puede perder el "!"
    p.insert_image(p.rect, pixmap=pix, keep_proportion=False)  # la ilustración tapa el título
    add_page(doc, 2, [
        (150, 150, "Capitulo 1: Inicio", 16, "hebo"),
        (92, 190, line("Primera linea del capitulo", 57), 11, "cour"),
        (72, 204, line("Segunda linea del capitulo", 60), 11, "cour"),
        (72, 218, "fin.", 11, "cour"),
    ])
    p = add_page(doc, 3, [(150, 400, "Capitulo 2: Final", 16, "hebo")])
    deco = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 85), False)
    deco.clear_with(120)  # otra imagen: si fuera la misma, saldría como ilustración repetida
    p.insert_image(p.rect, pixmap=deco, keep_proportion=False, overlay=False)  # fondo decorativo
    add_page(doc, 4, [
        (92, 150, line("Texto del segundo capitulo", 57), 11, "cour"),
        (72, 164, line("que sigue en otra linea", 60), 11, "cour"),
        (72, 178, "fin.", 11, "cour"),
    ])
    path = TMP / "portadas.pdf"
    doc.save(path)
    return path


JPEG = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 4, 4), False).tobytes("jpg")


def chapter_page(doc, number, title_lines):
    """Página con unas líneas de título y un párrafo debajo."""
    add_page(doc, number, title_lines + [
        (92, 230, line("Primera linea del parrafo", 57), 11, "cour"),
        (72, 244, line("Segunda linea del parrafo", 60), 11, "cour"),
        (72, 258, "fin.", 11, "cour"),
    ])


def first_title(window):
    """Primera fila de título de la lista: las ilustraciones van intercaladas entre los títulos."""
    return next(i for i in window.tree.get_children() if not window.is_image(i))


class Root:
    """Lo que las pruebas usan de la ventana principal, con los nombres de Tk que ya tenían."""

    def __init__(self, window):
        self.window = window

    def update(self):
        from lnc.qt import qtk
        qtk.pump()

    def geometry(self, spec):
        size, x, y = spec.split("+")
        width, height = size.split("x")
        self.window.root.showNormal()  # se abre maximizada: las pruebas la quieren de un tamaño fijo
        self.window.root.setGeometry(int(x), int(y), int(width), int(height))
        self.update()

    def winfo_exists(self):
        import shiboken6
        return shiboken6.isValid(self.window.root) and self.window.root.isVisible()

    def destroy(self):
        if self.winfo_exists():
            self.window.root.on_close = None
            self.window.close()

    def dialogs(self):
        """Ventanas secundarias abiertas (los Toplevel de Tk)."""
        from PySide6.QtWidgets import QDialog
        return [w for w in self.window.root.findChildren(QDialog) if w.isVisible()]


def visible_window(settings=None):
    """Ventana Qt sin pantalla (QT_QPA_PLATFORM=offscreen), con su tamaño: la lista calcula posiciones.
    settings: ajustes.json ya escrito, para probar lo que la ventana hace con él."""
    from lnc.ventana import app
    from lnc.editor import editor
    from lnc.util import sidefiles

    sidefiles.SETTINGS = settings or TMP / f"ajustes-{time_ns()}.json"  # cada ventana sin preferencias de otra prueba
    editor.start_spell_process = lambda: None  # sin el proceso de ortografía del editor (su prueba pone uno falso)
    from lnc.editor.texteditor import search
    search.PREVIEW = False  # sin la vista previa modal de «Reemplazar todo» (su prueba la pone)
    app.files._start_thumbs = lambda jobs: None  # ni el de las miniaturas de recientes (su prueba llama a _render_thumbs)
    app.workers.STANDBY = False  # ni el de trabajo preparado (su prueba lo enciende)
    window = app.App(app.Window())
    window.theme_var.set("Claro")
    window.apply_theme()
    root = Root(window)
    window.root.show()
    root.geometry("780x560+0+0")
    return root, window


def sectioned_book():
    """Libro mínimo: dos capítulos, el primero con dos subtítulos."""
    blocks = [("heading", "Cap 1"), ("p", "Uno."), ("heading", "Lado A"), ("p", "Texto A."),
              ("heading", "Lado B"), ("p", "Texto B."), ("heading", "Cap 2"), ("p", "Dos.")]
    return convert.Book("Libro", "", b"", [convert.Block(k, 1, h) for k, h in blocks], [0, 6])


def epub_text(path):
    with zipfile.ZipFile(path) as z:
        return PAGE_MARK.sub("", "".join(z.read(n).decode() for n in z.namelist() if n.endswith(".xhtml")))


def editor_book(window, chapters=3):
    """Libro de chapters capítulos («Capítulo n» y dos párrafos) en la ventana, con un PDF para el panel."""
    window.pdf = make_novel()
    blocks = [b for n in range(1, chapters + 1) for b in (convert.Block("heading", 1, f"Capítulo {n}"),
              convert.Block("p", 1, f"Uno del {n}."), convert.Block("p", 1, f"Dos del {n}."))]
    window.show_book(convert.Book("Libro", "", b"", blocks, list(range(0, 3 * chapters, 3))))


def editor_dump(editor):
    from lnc.editor import editor as ed
    return ed.dump(editor.sheet.document())


def painted(width, height, back, *boxes):
    """Pixmap RGB de color back con rectángulos (x0, y0, x1, y1, color). Con Pillow: set_rect de pymupdf 2.0
    recorre píxel a píxel en Python (40 s en 2000×3000)."""
    from PIL import Image

    img = Image.new("RGB", (width, height), back)
    for *box, color in boxes:
        img.paste(color, box)
    return pymupdf.Pixmap(pymupdf.csRGB, width, height, img.tobytes(), False)


def jpeg(width, height):
    pix = painted(width, height, (200, 120, 40), (0, 0, width // 2, height // 3, (20, 60, 200)))
    return pix.tobytes("jpg", jpg_quality=95)


def two_color(width, height):
    """JPEG con la mitad izquierda roja y la derecha azul, para saber qué mitad es cada página."""
    pix = painted(width, height, (255, 0, 0), (width // 2, 0, width, height, (0, 0, 255)))
    return pix.tobytes("jpg", jpg_quality=95)


def time_ns():
    import time
    return time.time_ns()


def make_group_pdf():
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"),
                      (72, 140, "La espada Excalibur brillaba.", 11, "cour"),
                      (72, 168, "Otro parrafo del capitulo.", 11, "cour")])
    # con el final del capítulo en la misma página: la publicidad sigue como texto para quitar (una página entera
    # del grupo iría como ilustración, _credit_pages_as_images)
    add_page(doc, 2, [(72, 60, "Y el capitulo termino.", 11, "cour"), (72, 100, "Agradecimientos", 20, "helv"),
                      (72, 140, "Siguenos en https://discord.gg/grupo", 11, "cour")])
    add_page(doc, 3, [(72, 100, "Capitulo 2: Final", 20, "helv"),
                      (72, 140, "El final de la historia.", 11, "cour")])
    path = TMP / "grupo.pdf"
    doc.save(path)
    return path


def editor_on(blocks, candidates, dark=False):
    """Ventana con un libro hecho a mano (y un PDF de una página por bloque) y su editor en la primera sección;
    dark: con el tema oscuro."""
    from lnc.ventana import app
    root, window = visible_window()
    if dark:
        window.theme_var.set("Oscuro")
        window.apply_theme()
    doc = pymupdf.open()
    for n in range(max(b.page for b in blocks)):
        add_page(doc, n + 1, [(72, 100, f"Pagina {n}", 11, "helv")])
    window.pdf = TMP / f"hecho-{time_ns()}.pdf"
    doc.save(window.pdf)
    window.show_book(convert.Book("Libro", "", b"", blocks, candidates))
    window.tree.selection_set("0")
    return root, window, app.TextEditor(window, "0", *window.section_bounds(0))


def visual_sheet(lines, css=None):
    """Hoja del editor con lines ([(bloque, línea)]); css: faithful.BookStyle de un EPUB o None (la de un PDF)."""
    from lnc.qt import qtk

    from lnc.editor import editor
    qtk.app()
    editor.use_css(css)
    sheet = editor.Sheet()
    sheet.set_content(lines, {})
    return sheet


def code_block(ed, n):
    """Línea n del texto en «Código HTML» (tras la cabecera de la página)."""
    return ed.code.document().findBlockByNumber(ed.code_parts()[1] + n)


def framed_pdf():
    """Página como la ventana de estado de Witch 1: doble línea de tiras finas alrededor de líneas cortas en negrita
    con viñetas en imagen (■ y ◆) y, debajo, un recuadro con prosa de dos líneas."""
    import io
    from PIL import Image, ImageDraw

    def bullet(diamond):
        image = Image.new("RGB", (24, 24), "white")
        draw = ImageDraw.Draw(image)
        if diamond:
            draw.polygon([(12, 0), (23, 12), (12, 23), (0, 12)], fill="black")
        else:
            draw.rectangle([0, 0, 23, 23], fill="black")
        out = io.BytesIO()
        image.save(out, "PNG")
        return out.getvalue()

    doc = pymupdf.open()
    page = add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"),
                             (92, 140, line("Abrio su ventana de estado y la miro un rato largo", 60), 11, "cour"),
                             (72, 154, "con calma.", 11, "cour"),
                             (106, 200, "Lorna Hermit, Lv. 1", 11, "hebo"), (110, 214, "HP: 10/10", 11, "hebo"),
                             (106, 236, "Equipment", 11, "hebo"), (110, 250, "Weapon: None", 11, "hebo"),
                             (92, 300, "Siguio andando por el bosque.", 11, "cour"),
                             (100, 350, line("Aviso del sistema que ocupa dos lineas dentro del", 55), 11, "cour"),
                             (100, 364, "recuadro y acaba aqui.", 11, "cour")])
    for x0, y0, x1, y1, gap in ((80, 180, 520, 262, 0), (80, 180, 520, 262, 3), (80, 332, 520, 376, 0)):
        for r in ((x0 + gap, y0 + gap, x1 - gap, y0 + gap + 1.5), (x0 + gap, y1 - gap - 1.5, x1 - gap, y1 - gap),
                  (x0 + gap, y0 + gap, x0 + gap + 1.5, y1 - gap), (x1 - gap - 1.5, y0 + gap, x1 - gap, y1 - gap)):
            page.draw_rect(pymupdf.Rect(r), color=None, fill=(0, 0, 0), width=0)
    page.insert_image(pymupdf.Rect(95, 192, 102, 199), stream=bullet(False))
    page.insert_image(pymupdf.Rect(94, 228, 102, 236), stream=bullet(True))
    path = TMP / "recuadro-estado.pdf"
    doc.save(path)
    return path


SIGIL_PAGE = ('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n<html xmlns="http://www.w3.org/1999/xhtml" '
              'xmlns:epub="http://www.idpf.org/2007/ops" lang="es" xml:lang="es">\n<head>\n  <title>{title}</title>\n'
              '  <link href="../Styles/style.css" rel="stylesheet" type="text/css"/>\n</head>\n<body>\n{body}\n</body>\n</html>\n')


def sigil_epub(path):
    """EPUB hecho a mano como los de Sigil (ZeePubs): carpetas Text/Images/Styles/Fonts, portada SVG, h1 de dos líneas,
    h2 y h3, furigana, notas enlazadas, <em>/<strong>, separador «※ ・ ※», nav anidado y metadatos completos."""
    pic = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 60, 90), False)
    pic.clear_with(90)
    texts = {
        "cubierta": ("Cubierta", '<section epub:type="cover"><h1 class="hidden">Cubierta</h1>\n'
                                 '<svg xmlns="http://www.w3.org/2000/svg" xmlns:xlink="http://www.w3.org/1999/xlink" '
                                 'viewBox="0 0 60 90"><image width="60" height="90" xlink:href="../Images/cover.jpg"/>'
                                 '</svg></section>'),
        "titulo": ("Página de título", '<section epub:type="titlepage">\n  <figure class="fill"><img src="../Images/lamina.jpg" '
                                       'alt=""/></figure>\n  <p class="space-1"><b>Autor:</b> <ruby>橘 公司<rp>(</rp>'
                                       '<rt>Koushi Tachibana</rt><rp>)</rp></ruby></p>\n  <p><b>Web:</b> <a href='
                                       '"https://ejemplo.com/?a=1&amp;b=2">Grupo</a></p>\n</section>'),
        "capitulo01": ("Capítulo 1: El Templo", '<section epub:type="chapter">\n  <h1 title="Capítulo 1: El Templo" '
                       'class="lucida" id="encabezado">\n    <i>Capítulo 1</i><br/>\n    <span class="small"><i>El Templo'
                       '</i></span>\n  </h1>\n  <p class="no-indent">Las <em>leyendas</em> dicen<a href="notas.xhtml#nt1" '
                       'id="rf1" epub:type="noteref"><sup>❮01❯</sup></a> que el <strong>cielo</strong> es azul.</p>\n'
                       '  <p>Segundo párrafo &amp; más.</p>\n  <p class="text align-center"><b>※ ・ ※ ・ ※</b></p>\n'
                       '  <p>—…</p>\n  <p>— ¡...!</p>\n'
                       '  <h2 id="p1">Parte uno</h2>\n  <p>Tercero.</p>\n  <h3>Subparte</h3>\n  <p>Cuarto.</p>\n'
                       '  <figure class="fill"><img src="../Images/lamina%201.jpg" alt=""/></figure>\n</section>'),
        "capitulo02": ("Capítulo 2: Héroe", '<section epub:type="chapter">\n  <h1>Capítulo 2: Héroe</h1>\n'
                       '  <p><span epub:type="pagebreak" id="pg9" title="9"></span>Quinto párrafo.</p>\n</section>'),
        "notas": ("Notas", '<section epub:type="endnotes">\n  <h1>Notas</h1>\n  <ol>\n    <li id="nt1"><p><a href='
                  '"capitulo01.xhtml#rf1">❮01❯</a> Una nota.</p></li>\n  </ol>\n</section>'),
    }
    nav = ('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n<html xmlns="http://www.w3.org/1999/xhtml" '
           'xmlns:epub="http://www.idpf.org/2007/ops" lang="es" xml:lang="es">\n<head><title>Índice</title></head>\n<body>\n'
           '<nav epub:type="toc" id="toc"><h1>Índice</h1>\n<ol>\n<li><a href="cubierta.xhtml">Cubierta</a></li>\n'
           '<li><a href="capitulo01.xhtml">Capítulo 1: El Templo</a>\n<ol><li><a href="capitulo01.xhtml#p1">Parte uno</a>'
           '</li></ol></li>\n<li><a href="capitulo02.xhtml">Capítulo 2: Héroe</a></li>\n</ol>\n</nav>\n'
           '<nav epub:type="landmarks" hidden=""><ol><li><a epub:type="bodymatter" href="capitulo01.xhtml">Inicio</a></li>'
           '</ol></nav>\n</body>\n</html>\n')
    manifest = "".join(f'\n    <item id="{n}" href="Text/{n}.xhtml" media-type="application/xhtml+xml"/>' for n in texts)
    spine = "".join(f'\n    <itemref idref="{n}"/>' for n in texts)
    opf = ('<?xml version="1.0" encoding="utf-8"?>\n<package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
           'unique-identifier="BookId" xml:lang="es">\n  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">\n'
           '    <dc:identifier id="BookId">urn:uuid:019f0f81-ed68-7f68-bb2d-481b5179b572</dc:identifier>\n'
           '    <dc:title id="title">Date A Live 14</dc:title>\n'
           '    <meta refines="#title" property="alternate-script" xml:lang="ja">デート・ア・ライブ</meta>\n'
           '    <dc:language>es</dc:language>\n    <dc:creator id="c1">Koushi Tachibana</dc:creator>\n'
           '    <meta refines="#c1" property="role" scheme="marc:relators">aut</meta>\n'
           '    <dc:contributor id="t1">Jorelex</dc:contributor>\n'
           '    <meta refines="#t1" property="role" scheme="marc:relators">trl</meta>\n'
           '    <dc:contributor id="t2">AddLu</dc:contributor>\n'
           '    <meta refines="#t2" property="role" scheme="marc:relators">trl</meta>\n'
           '    <dc:publisher>DALT</dc:publisher>\n    <dc:description>&lt;b&gt;¡Hola!&lt;/b&gt;&lt;br/&gt;Más.</dc:description>\n'
           '    <meta property="belongs-to-collection" id="serie">Date A Live</meta>\n'
           '    <meta refines="#serie" property="collection-type">series</meta>\n'
           '    <meta refines="#serie" property="group-position">14</meta>\n'
           '    <meta property="schema:accessibilitySummary">Hecho a mano.</meta>\n'
           '    <meta property="dcterms:modified">2026-11-15T01:36:18Z</meta>\n'
           '    <meta name="Sigil version" content="2.8.1"/>\n    <meta name="cover" content="cover.jpg"/>\n  </metadata>\n'
           f'  <manifest>{manifest}\n    <item id="nav" href="Text/nav.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
           '\n    <item id="style.css" href="Styles/style.css" media-type="text/css"/>\n'
           '    <item id="cover.jpg" href="Images/cover.jpg" media-type="image/jpeg" properties="cover-image"/>\n'
           '    <item id="lamina.jpg" href="Images/lamina.jpg" media-type="image/jpeg"/>\n'
           '    <item id="lamina1.jpg" href="Images/lamina%201.jpg" media-type="image/jpeg"/>\n'
           '    <item id="lucida" href="Fonts/Lucida.ttf" media-type="font/ttf"/>\n  </manifest>\n'
           f'  <spine>{spine}\n  </spine>\n</package>\n')
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:tc:'
                   'opendocument:xmlns:container"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type='
                   '"application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("OEBPS/content.opf", opf)
        z.writestr("OEBPS/Text/nav.xhtml", nav)
        for name, (title, body) in texts.items():
            z.writestr(f"OEBPS/Text/{name}.xhtml", SIGIL_PAGE.format(title=title, body=body))
        z.writestr("OEBPS/Styles/style.css", '@font-face { font-family: "Lucida"; src: url(../Fonts/Lucida.ttf); }\n'
                   '.lucida { font-family: "Lucida", serif; }\n.hidden { display: none; }\n'
                   'p { text-indent: 0; }\np + p { text-indent: 1.5em; }\n')
        z.writestr("OEBPS/Fonts/Lucida.ttf", (convert.FONT_DIR / "eaglelake.ttf").read_bytes())
        for name in ("cover.jpg", "lamina.jpg", "lamina 1.jpg"):
            z.writestr(f"OEBPS/Images/{name}", pic.tobytes("jpg"))
    return path


class with_chromium:
    """Con la vista previa de Chromium encendida (las pruebas la apagan: LNC_SIN_CHROMIUM)."""

    def __enter__(self):
        self.was = os.environ.pop("LNC_SIN_CHROMIUM", None)
        from lnc.editor import webview
        return webview

    def __exit__(self, *exc):
        if self.was is not None:
            os.environ["LNC_SIN_CHROMIUM"] = self.was


def web_editor(window, k):
    """El editor con la pestaña «Hoja web» del panel y el cursor en ella (lo que hace un clic en la web)."""
    from lnc.ventana import app
    window.settings["editor_web"] = True
    ed = app.TextEditor(window, str(k), *window.section_bounds(k))
    wait_for(lambda: ed.web.loaded)
    ed.activate_web()
    wait_for(lambda: ed.web_on and ed.web.loaded)
    return ed


def wait_for(condition, seconds=20):
    """Deja correr la ventana hasta que condition() sea verdad (Chromium contesta por señales)."""
    import time

    from lnc.qt import qtk
    deadline = time.time() + seconds
    while not condition() and time.time() < deadline:
        qtk.app().processEvents()
        time.sleep(0.02)
    return condition()


def js(view, script):
    """Resultado de script en la página de view (webview.EpubView)."""
    out = []
    view.evaluate(script, out.append)
    wait_for(lambda: out)
    return out[0] if out else None


def faithful_chapters(book):
    return [(k, book.blocks[k].title) for k in book.candidates]


def kadokawa_epub(path):
    """EPUB japonés como los de Kadokawa: cada página un archivo con el nombre del libro en <title>, la portadilla
    del capítulo (una imagen) en uno y su texto en el siguiente, el índice solo con las portadillas, y un dibujo
    (区切り) repetido como separador de escena."""
    def jpeg(w, h, gray):
        pic = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, w, h), False)
        pic.clear_with(gray)
        return pic.tobytes("jpeg")
    page = ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE html>\n<html xmlns="http://www.w3.org/1999/xhtml" '
            'xmlns:epub="http://www.idpf.org/2007/ops" xml:lang="ja"><head><meta charset="UTF-8"/>'
            '<title>陰の本 ０７</title><link rel="stylesheet" type="text/css" href="../style/book.css"/></head>'
            '<body><div class="main">{}</div></body></html>')
    cut = '<p><img class="fit" src="../image/kugiri.jpg" alt=""/></p>'
    files = {"p-001": '<p><img class="fit" src="../image/t1.jpg" alt=""/></p>',
             "p-002": f'<p>一つ目の段落。</p><p><br/></p>{cut}<p>二つ目の段落。</p>{cut}<p>三つ目。</p>',
             "p-003": '<p id="toc-002"><img class="fit" src="../image/t2.jpg" alt=""/></p>',
             "p-004": f'<p>四つ目の段落。</p>{cut}<p>終わり。</p>'}
    nav = ('<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE html>\n<html xmlns="http://www.w3.org/1999/xhtml" '
           'xmlns:epub="http://www.idpf.org/2007/ops"><head><title>Navigation</title></head><body>'
           '<nav epub:type="toc" id="toc"><ol><li><a href="xhtml/p-001.xhtml">序章 春</a></li>'
           '<li><a href="xhtml/p-003.xhtml#toc-002">一章 夏</a></li></ol></nav></body></html>')
    manifest = "".join(f'<item id="{n}" href="xhtml/{n}.xhtml" media-type="application/xhtml+xml"/>' for n in files)
    manifest += ('<item id="nav" href="navigation-documents.xhtml" media-type="application/xhtml+xml" properties="nav"/>'
                 + "".join(f'<item id="{n}" href="image/{n}.jpg" media-type="image/jpeg"/>' for n in ("t1", "t2", "kugiri")))
    opf = ('<?xml version="1.0" encoding="UTF-8"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0" '
           'unique-identifier="id"><metadata xmlns:dc="http://purl.org/dc/elements/1.1/"><dc:identifier id="id">x'
           '</dc:identifier><dc:title>陰の本 ０７</dc:title><dc:language>ja</dc:language></metadata>'
           f'<manifest>{manifest}</manifest><spine page-progression-direction="rtl">'
           + "".join(f'<itemref idref="{n}"/>' for n in files) + '</spine></package>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
        z.writestr("META-INF/container.xml", '<?xml version="1.0"?><container version="1.0" xmlns="urn:oasis:names:'
                   'tc:opendocument:xmlns:container"><rootfiles><rootfile full-path="item/standard.opf" media-type='
                   '"application/oebps-package+xml"/></rootfiles></container>')
        z.writestr("item/standard.opf", opf)
        z.writestr("item/navigation-documents.xhtml", nav)
        for n, body in files.items():
            z.writestr(f"item/xhtml/{n}.xhtml", page.format(body))
        z.writestr("item/image/t1.jpg", jpeg(40, 60, 60))
        z.writestr("item/image/t2.jpg", jpeg(40, 60, 120))
        z.writestr("item/image/kugiri.jpg", jpeg(4, 80, 200))
        z.writestr("item/style/book.css", "html { writing-mode: vertical-rl; -epub-writing-mode: vertical-rl; }")
    return path


def versioned_window():
    """Ventana con la novela de prueba abierta y sin versiones de otras pruebas."""
    from lnc.ventana import versions

    root, window = visible_window()
    window.pdf = make_novel()
    versions.path(window.pdf).unlink(missing_ok=True)
    window.show_book(convert.analyze(window.pdf))
    return root, window


def book_text(window):
    return " ".join(plain(b.html) for b in window.book.blocks)
