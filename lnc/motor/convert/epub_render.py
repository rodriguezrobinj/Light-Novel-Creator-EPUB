"""Convenciones de XHTML, estilos, metadatos y marcado Kobo para escribir EPUB."""

import html
import io
import re
import uuid
from dataclasses import replace
from datetime import datetime

from PIL import Image

from .markup import BAD_XML, TAGS, _balanced, is_rule
from .storage import MAX_IMAGE_PIXELS
from .svg import icon_html, trace_svg


# Tipografía de libro impreso, común a todos los estilos: partición de palabras (el idioma ya va en
# cada página), sin sangría tras un título, separador o ilustración, y sin líneas sueltas.
BASE_CSS = """body { margin: 0 4%; line-height: 1.5; }
p { margin: 0 0 0.4em; orphans: 2; widows: 2; -webkit-hyphens: auto; hyphens: auto; overflow-wrap: break-word; word-wrap: break-word; }
h1, h2, h3, h4, h5, h6, li, blockquote { overflow-wrap: break-word; word-wrap: break-word; }
h1, h2 { -webkit-hyphens: none; hyphens: none; page-break-after: avoid; }
h1 .num, h1 .name { display: block; }
h2 { text-align: left; font-size: 1.15em; margin: 1.5em 0 1em; }  /* bajo un título centrado, se distingue de él */
p.brk { text-indent: 0; text-align: center; margin: 1em 0; }
hr.brk { border: 0; border-top: 1px solid #999999; width: 33%; margin: 1.2em auto; }
div.brk-gap { height: 1.5em; }
div.brk-img { text-align: center; margin: 1em 0; }
div.brk-img img { height: 1.4em; }
svg.brk-icono { vertical-align: middle; max-width: 80%; }
h1 + p, h2 + p, p.brk + p, hr.brk + p, div.brk-gap + p, div.brk-img + p, div.img + p { text-indent: 0; }
div.img { text-align: center; margin: 0; page-break-before: always; page-break-after: always; }
div.img img { max-width: 100%; max-height: 95vh; }
div.img.img-left, div.img.img-left > p, div.img.img-left > div { text-align: left; }
div.img.img-right, div.img.img-right > p, div.img.img-right > div { text-align: right; }
div.img.img-justify img { width: 100%; height: auto; max-height: none; }
h1.imagen { border: 0; padding: 0; text-align: center; }
h1.imagen img { max-width: 100%; }
h1.toc { text-align: center; }
ol.toc, ol.toc ol { list-style: none; margin: 0; }
ol.toc { padding: 0; }
ol.toc ol { padding-left: 1em; margin-left: 0.4em; border-left: 1px solid #999999; font-size: 0.9em; }  /* subtítulos colgados de su capítulo */
ol.toc li { margin: 0.35em 0; }
ol.toc a { text-decoration: none; color: inherit; }
p.credits { text-indent: 0; text-align: center; margin: 0.6em 0; }
p.center { text-indent: 0; text-align: center; }
p.right { text-indent: 0; text-align: right; }
small.sc { font-size: 1em; font-variant: small-caps; }
img.icono { height: 1em; vertical-align: -0.15em; }
div.marco { border: 3px double #777777; padding: 0.5em 0.9em; margin: 1em 0; font-family: sans-serif;
  font-size: 0.95em; overflow-wrap: break-word; word-wrap: break-word; }
div.marco p { text-indent: 0; margin: 0.3em 0; text-align: left; }
div.marco p.center { text-align: center; }
div.marco p.right { text-align: right; }
.lista { margin: 0.6em 0; padding-left: 1.8em; }
.lista li { text-indent: 0; margin: 0.2em 0; }
div.marco p.sub { padding-left: 1.3em; }
div.marco p.head { margin-top: 0.6em; }
div.marco.juego { border: 0; border-radius: 5px; background-color: #000000; box-shadow: 0 0 10px 1px #00219b;
  color: #ffffff; padding: 0.6em 1.2em; }
div.marco.juego { text-shadow: -1px 0 10px #004fff, -1px 0 6px #002775; }
div.marco.carta { border: 1px solid #b9a77f; border-radius: 3px; background-color: #fbf6e9; color: #3a3226;
  font-family: serif; font-style: italic; }
div.marco.nota { border: 0; border-left: 4px solid #8a8a8a; background-color: #f2f2f2; color: #333333;
  font-size: 0.85em; }
div.marco.cita { border: 0; border-top: 1px solid #999999; border-bottom: 1px solid #999999; font-family: serif;
  font-size: 1.1em; font-style: italic; }
div.marco.cita p { text-align: center; }
div.marco.simple { border: 1px solid #777777; }
div.marco.redondeado { border: 1px solid #777777; border-radius: 8px; }
div.marco.sin-borde { border: 0; box-shadow: none; }
table.tabla { width: 100%; table-layout: fixed; border-collapse: collapse; margin: 0.8em 0; }
table.tabla td, table.tabla th { border: 1px solid #888888; padding: 0.2em 0.4em; text-align: left;
  vertical-align: top; text-indent: 0; font-size: 0.95em; overflow-wrap: break-word; word-wrap: break-word; }
table.tabla th { background-color: rgba(128, 128, 128, 0.16); font-weight: bold; }
table.tabla.compacta td, table.tabla.compacta th { font-size: 0.85em; padding: 0.1em 0.25em; }
table.tabla.cebra tr.par td { background-color: rgba(128, 128, 128, 0.07); }
table.tabla.juego { background-color: #000000; color: #ffffff; }
table.tabla.juego td, table.tabla.juego th { border-color: #00219b; color: #ffffff; }
table.tabla.juego th { background-color: #001248; }
p.status { text-indent: 0; text-align: center; font-family: sans-serif; font-size: 0.9em; margin: 0.8em 8%;
  padding: 0.4em; border: 1px solid #888888; }
p.status + p.status { margin-top: -0.85em; border-top: 0; }
span.min { font-size: 0.8em; color: #777777; }
a.nref { font-size: 0.75em; vertical-align: super; line-height: 0; text-decoration: none; }
.nota { font-size: 0.85em; margin-top: 1.5em; }
.nota p { text-indent: 0; }
ol.notes { list-style: none; margin: 0; padding: 0; font-size: 0.9em; }
ol.notes li { margin: 0 0 0.8em; }
ol.notes p { text-indent: 0; }
ol.notes a { text-decoration: none; font-weight: bold; }
div.tp-img { text-align: center; margin: 0; page-break-after: always; }
div.tp-img img { max-width: 100%; max-height: 95vh; }
h1.tp-title { text-align: center; font-size: 1.6em; margin: 1.5em 0 0.3em; border: 0; }
h1.tp-title .tp-sub { display: block; font-size: 0.7em; font-weight: normal; margin-top: 0.3em; }
p.tp-vol { text-indent: 0; text-align: center; font-size: 1.15em; margin: 0 0 1.5em; }
div.tp-credits p { text-indent: 0; text-align: center; margin: 0.2em 0; }
div.tp-credits p.gap { margin-top: 1em; }
rt { font-size: 0.6em; }
div.logo { text-align: center; margin-top: 30%; }
div.logo img { width: 54%; }
/* Kindle: alto de línea mínimo y sin «no partir dentro», que deja páginas en blanco */
@media amzn-kf8 { h1, h2 { line-height: 1.2; page-break-inside: auto; } }
@media amzn-mobi { h1 { font-size: xx-large; } h2 { font-size: x-large; } }
"""
# Lo que el editor escribe con clases propias (versalitas, recuadro, centrar, listas): un EPUB de entrada no trae sus
# reglas, y con su aspecto original el escritor fiel las añade solo si un texto cambiado las usa
MARKUP_CSS = "".join(rule.strip() + "\n" for rule in re.findall(r"[^{}]+\{[^}]*\}", BASE_CSS)
                     if re.match(r"\s*(?:p\.center|p\.right|small\.sc|img\.icono|div\.marco|div\.img\.img-|\.lista|table\.tabla)\b",
                                 rule))
MARKUP_CLASS = re.compile(r'class="(?:[^"]* )?(?:sc|center|right|marco|icono|lista|tabla|img-(?:left|right|justify))(?: [^"]*)?"')
STYLES = {  # nombre en la ventana -> CSS propio del estilo
    "Clásico": """body { font-family: serif; }
p { text-indent: 1.5em; text-align: justify; }
h1 { text-align: center; font-size: 1.4em; margin: 2em 0 1em; }
h1 .num { font-size: 0.7em; font-weight: normal; }
""",
    "Moderno": """body { font-family: sans-serif; }
p { text-indent: 0; text-align: left; margin-bottom: 0.8em; }
h1 { text-align: left; font-size: 1.3em; margin: 1.5em 0 1em; }
h1 .num { font-size: 0.65em; font-weight: normal; text-transform: uppercase; letter-spacing: 0.1em; color: #666666; }
""",
    "Novela ligera": """body { font-family: serif; }
p { text-indent: 1.5em; text-align: justify; }
h1 { text-align: center; font-size: 1.25em; margin: 12% 0 1.2em; padding-bottom: 0.5em; border-bottom: 1px solid #999999; }
h1 .num { font-size: 0.8em; font-weight: normal; font-variant: small-caps; letter-spacing: 0.15em; }
h1 .name { font-size: 1.2em; margin-top: 0.3em; }
h1 .name.long { font-size: 1em; }
p.brk { font-size: 1.2em; }
""",
}
ORIGINAL = "Original"  # estilo de un EPUB de entrada (faithful): su CSS tal cual
SEPARATORS = {"Novela ligera": "❖"}  # separador de escena; el resto usa "* * *"
# En la ventana, desplegable "Separador"; editable: un texto que no es de la lista se usa tal cual (_separator)
# «Icono del original»: el adorno dibujado, como silueta SVG del color del texto; «Icono propio»: una imagen elegida
SEPARATOR_CHOICES = ["Según el estilo", "Icono del original", "Imagen del original", "Icono propio", "* * *", "❖", "✦",
                     "⁂", "◆ ◆ ◆", "※ ・ ※ ・ ※", "~", "Línea", "Espacio en blanco"]
CHAPTER_NUMBER = re.compile(  # "Capítulo 3: Nombre" -> número y nombre, para el inicio de capítulo
    r"((?:cap[ií]tulo|chapter|pr[oó]logo|prologue|ep[ií]logo|epilogue|interludio|interlude|parte|part"
    r"|historia (?:paralela|adicional|corta))(?: [\w.]+)?)\s*[:.\-–—]\s*(.+)", re.I)


def _chapter_heading(title):
    """<h1> de un capítulo: si empieza por "Capítulo 3:" o similar, número y nombre en dos líneas. Con formato
    (<i>), solo si cada parte cierra sus etiquetas."""
    m = CHAPTER_NUMBER.fullmatch(title)
    if not m or not (_balanced(m.group(1)) and _balanced(m.group(2))):
        return f"<h1>{title}</h1>"
    name = "name long" if len(html.unescape(m.group(2))) > 45 else "name"  # los nombres largos, algo menores
    return f'<h1><span class="num">{m.group(1)}</span> <span class="{name}">{m.group(2)}</span></h1>'

CONTAINER = """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>
"""


def _xhtml(title, body, lang, epub2=False, kind=None, css="style.css"):
    """Página XHTML del libro. epub2: XHTML 1.1, como pide EPUB 2 (sin <meta charset> ni lang, que no existen en él).
    kind: (frontmatter|bodymatter|backmatter, epub:type, role) de EPUB 3: el lector y el lector de pantalla saben
    qué es la página (prólogo, notas…). El contenido va en un <section> con el nombre de su título."""
    if kind and not epub2:
        matter, etype, role = kind
        label = ' aria-labelledby="titulo"' if 'id="titulo"' in body else f' aria-label="{html.escape(title)}"'
        attrs = (f' epub:type="{etype}"' if etype else "") + (f' role="{role}"' if role else "") + label
        body = f"<section{attrs}>\n{body}\n</section>"
        return _xhtml(title, body, lang, css=css).replace("<body>", f'<body epub:type="{matter}">', 1)
    head = (('<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">\n'
             f'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="{lang}">\n'
             '<head><meta http-equiv="Content-Type" content="text/html; charset=utf-8"/>') if epub2 else
            ('<!DOCTYPE html>\n<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"'
             f' lang="{lang}" xml:lang="{lang}">\n<head><meta charset="utf-8"/>'))
    return ('<?xml version="1.0" encoding="utf-8"?>\n' + head
            + f'<title>{html.escape(BAD_XML.sub("", title))}</title>'
            f'<link rel="stylesheet" type="text/css" href="{css}"/></head>\n'
            f'<body>\n{BAD_XML.sub("", body)}\n</body>\n</html>\n')  # un carácter de control rompe el XML


def page_shell(title, lang="es", is_chapter=True):
    """(antes, después) del texto en la página de una sección de write_epub (EPUB 3): lo que el editor enseña y deja
    cambiar en «Código HTML». Un capítulo lleva su <h1 id="titulo">, y su <section> se nombra con él."""
    tail = ' id="titulo"' if is_chapter else ""
    mark = ""  # uso privado: BAD_XML quitaría un carácter de control
    before, after = _xhtml(title, mark + tail, lang, False, _section_kind(title, is_chapter)).split(mark)
    return before, after[len(tail):]


def set_shell(book, k, shell):
    """Cabecera editada (Block.shell) de la sección que empieza en el bloque k; () vuelve a la de siempre. Lista
    nueva: la de antes sigue en el deshacer de la ventana."""
    book.blocks = list(book.blocks)
    book.blocks[k] = replace(book.blocks[k], shell=tuple(shell))


KOBO_BLOCK = re.compile(r"(<(p|h1|h2)\b[^>]*>)(.*?)(</\2>)", re.S)


def _sentences(text):
    """Trozos de text, cada uno una frase con su espacio final: juntos dan text sin cambios."""
    return [s for s in re.findall(r"[^.!?…]*(?:[.!?…]+[»\"”’)\]]*\s*|$)", text) if s]


def _kepub(xhtml):
    """Sección en formato Kobo (KEPUB): cada frase en un koboSpan, con el que el Kobo cuenta páginas,
    tiempo de lectura y subraya, y el cuerpo en los div que espera su motor (como kepubify).
    Solo se envuelven nodos de texto: las etiquetas quedan igual y el anidado sigue siendo válido."""
    paragraph = 0

    def wrap(m):
        nonlocal paragraph
        paragraph += 1
        n, out = 0, []
        for piece in re.split(r"(<[^>]+>)", m[3]):
            if piece.startswith("<") or not piece.strip():
                out.append(piece)
                continue
            for s in _sentences(piece):
                n += 1
                out.append(f'<span class="koboSpan" id="kobo.{paragraph}.{n}">{s}</span>')
        return m[1] + "".join(out) + m[4]

    body = KOBO_BLOCK.sub(wrap, xhtml)
    body = re.sub(r"(<body[^>]*>)\n?", r'\1' + "\n" + '<div id="book-columns"><div id="book-inner">' + "\n", body, count=1)
    return body.replace("\n</body>", "\n</div></div>\n</body>", 1)



def separator_choice(choice):
    """La opción de separador de una revisión o unos ajustes de antes: «Original del PDF» (el adorno como imagen, con
    su fondo blanco) es ahora «Icono del original», que deja igual los de texto; la imagen tal cual es «Imagen del
    original»."""
    return "Icono del original" if choice == "Original del PDF" else choice


def _stamp(part, k):
    """part con data-lnc="k" en su primer elemento (tras la marca de página, que no es del bloque)."""
    return re.sub(r'^(\s*(?:<span [^>]*></span>)?<[A-Za-z][\w:]*)', rf'\1 data-lnc="{k}"', part, count=1)


def _separator(block, index, style, choice, images, icon=""):
    """XHTML de un separador de escena según la opción elegida (SEPARATOR_CHOICES). Con "Imagen del original" usa
    el adorno dibujado o el texto que traía (una raya <hr> sigue siéndolo); si no trae nada, el del estilo. "Icono del
    original": el adorno dibujado como icono (trace_svg), y los demás como "Imagen del original"; "Icono propio": icon
    (el SVG de la imagen elegida)."""
    if is_rule(block):  # una raya <hr> no es un separador: ninguna opción la cambia
        return "<hr/>"
    choice = separator_choice(choice)
    if choice == "Icono propio":
        if icon:
            return f'<p class="brk">{icon_html(icon)}</p>'
        choice = "Según el estilo"
    if choice == "Icono del original":
        if block.image and (svg := trace_svg(block.image)):
            return f'<p class="brk">{icon_html(svg)}</p>'
        choice = "Imagen del original"
    if choice == "Imagen del original":
        if block.image:
            ext = "png" if block.image[:4] == b"\x89PNG" else "jpg"
            src = f"img/b{index:05d}.{ext}"
            images[src] = block.image
            return f'<div class="brk-img"><img src="{src}" alt="* * *"/></div>'
        if block.html:
            return f'<p class="brk">{block.html}</p>'
        choice = "Según el estilo"
    if choice == "Línea":
        return '<hr class="brk"/>'
    if choice == "Espacio en blanco":
        return '<div class="brk-gap"></div>'
    symbol = SEPARATORS.get(style, "* * *") if choice == "Según el estilo" else html.escape(choice)
    return f'<p class="brk">{symbol}</p>'



def _accessibility(illustrated):
    """Metadatos de accesibilidad de EPUB 3 (schema.org): las tiendas los piden desde la Ley Europea de
    Accesibilidad. Sin dcterms:conformsTo: nadie ha verificado el libro contra WCAG."""
    features = ["tableOfContents", "readingOrder", "structuralNavigation"] + (["alternativeText"] if illustrated else [])
    summary = ("Texto que se adapta a la pantalla, con índice, capítulos navegables y un orden de lectura lógico. "
               + ("Las ilustraciones llevan una descripción breve. " if illustrated else "")
               + "Sin destellos, movimiento ni sonido.")
    return ([f'<meta property="schema:accessMode">{mode}</meta>' for mode in ["textual"] + ["visual"] * illustrated]
            + ['<meta property="schema:accessModeSufficient">textual</meta>']
            + [f'<meta property="schema:accessibilityFeature">{f}</meta>' for f in features]
            + ['<meta property="schema:accessibilityHazard">none</meta>',
               f'<meta property="schema:accessibilitySummary">{summary}</meta>'])


def _file_as(author):
    """Autor para ordenar: "Tappei Nagatsuki" -> "Nagatsuki, Tappei" (si ya lleva coma, tal cual)."""
    words = author.split()
    return author if "," in author or len(words) < 2 else f"{words[-1]}, {' '.join(words[:-1])}"


PEOPLE = re.compile(r"\s*(?:&|,|/|;|\s+y\s+)\s*")


def _people(text):
    """«Jorelex & AddLu y Neo» -> ["Jorelex", "AddLu", "Neo"]: el OPF lleva un dc:contributor por persona."""
    return [p for p in PEOPLE.split(text or "") if p.strip()]


def _rich(text):
    """Sinopsis escrita a mano -> párrafos HTML: cada línea uno, **negrita** y *cursiva*. Lo demás, escapado."""
    out = []
    for line in (text or "").splitlines():
        line = html.escape(line.strip(), quote=False)
        if line:
            line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
            out.append(re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", line))
    return out


def _isbn(text):
    """Cifras de un ISBN-10 o ISBN-13 escrito con guiones o espacios; "" si no lo es."""
    digits = re.sub(r"[\s\-‐–]", "", text or "").upper()
    return digits if re.fullmatch(r"\d{13}|\d{9}[\dX]", digits) else ""


def _links(text):
    """«Texto = https://…» por línea -> [(texto, url o "")]: sin url válida, la línea va como texto."""
    out = []
    for line in (text or "").splitlines():
        label, _, url = line.partition("=")
        label, url = label.strip(), url.strip()
        if not url and re.match(r"https?://\S+$", label):  # solo la dirección
            url = label
        if label or url:
            out.append((label or url, url if re.match(r"https?://\S+$", url) else ""))
    return out


AFTERWORD = re.compile(r"(?:palabras|notas?|ep[ií]logo|comentarios?|mensaje)\s+del?\s+(?:la\s+)?(?:autor|autora)\b"
                       r"|afterword|pos(?:t)?facio", re.I)


def _section_kind(title, is_chapter):
    """(materia, epub:type, role) de una sección por su título: prólogo, epílogo, palabras del autor o capítulo."""
    plain = TAGS.sub("", html.unescape(title)).strip()
    if not is_chapter:
        return "frontmatter", "", ""
    if AFTERWORD.search(plain):
        return "backmatter", "afterword", "doc-afterword"
    if re.match(r"(?:pr[oó]logo|prologue)\b", plain, re.I):
        return "bodymatter", "prologue", "doc-prologue"
    if re.match(r"(?:ep[ií]logo|epilogue)\b", plain, re.I):
        return "bodymatter", "epilogue", "doc-epilogue"
    return "bodymatter", "chapter", "doc-chapter"


def _ruby(name, native, epub2):
    """Nombre con su escritura japonesa encima (furigana) en la página de título; EPUB 2 no tiene <ruby>."""
    name, native = html.escape(name), html.escape(native)
    if not native:
        return name
    if epub2:
        return f"{name} ({native})"
    return f"<ruby>{native}<rp>(</rp><rt>{name}</rt><rp>)</rp></ruby>"


def _title_page(book, image, lang, epub2):
    """Página de título, como en los EPUB hechos a mano: ilustración (image, ruta en el EPUB, o ""), título y
    subtítulo, volumen y tipo, créditos por rol con furigana, enlaces y fechas."""
    esc = html.escape
    parts = [f'<div class="tp-img"><img src="{image}" alt=""/></div>'] if image else []
    sub = f'<br/><span class="tp-sub">{esc(book.subtitle.strip())}</span>' if book.subtitle.strip() else ""
    parts.append(f'<h1 class="tp-title" id="titulo">{esc(book.title)}{sub}</h1>')
    volume = f"Volumen {esc(book.volume)}<br/>" if book.volume else ""
    parts.append(f'<p class="tp-vol">{volume}<small>[{esc(book.book_type.strip() or "Novela ligera")}]</small></p>')
    serie = f"{book.series}, volumen {book.volume}" if book.series and book.volume else book.series
    groups = [[("Autor", _ruby(book.author, book.author_native, epub2)),
               ("Ilustraciones", _ruby(book.illustrator, book.illustrator_native, epub2))],
              [("Título original", esc(book.original_title)), ("Serie", esc(serie))],
              [("Traducción intermedia", esc(book.relay)), ("Traducción", esc(book.translator)),
               ("Corrección", esc(book.proofreader)), ("Edición", esc(book.editor))],
              [("Maquetación EPUB", esc(book.epub_by)), ("Grupo", esc(book.publisher)),
               ("Distribuye", esc(book.distributor))]]
    lines = []
    for group in groups:
        rows = [f"<b>{label}:</b> {value}" for label, value in group if value.strip()]
        lines += [(n == 0, row) for n, row in enumerate(rows)]
    links = [f'<a href="{esc(url)}">{esc(text)}</a>' if url else esc(text) for text, url in _links(book.links)]
    lines += [(n == 0, link) for n, link in enumerate(links)]
    dates = ([f"<b>Última corrección:</b> {esc(book.revised.strip())}"] if book.revised.strip() else []) + [
        f"EPUB creado el {datetime.now():%d/%m/%Y}"]
    lines += [(n == 0, line) for n, line in enumerate(dates)]
    parts.append('<div class="tp-credits">\n' + "\n".join(
        f'<p{" class=\"gap\"" if gap else ""}>{line}</p>' for gap, line in lines) + "\n</div>")
    return _xhtml("Página de título", "\n".join(parts), lang, epub2, ("frontmatter", "titlepage", ""))



NOTE_STYLES = {"1": "{}", "[1]": "[{}]", "❮01❯": "❮{:02d}❯"}  # cómo se ve la llamada de nota
BOX_STYLES = {"Sencillo": "",
              # Ventanas de opciones de los juegos (Date A Live): fondo negro, brillo azul y letra blanca
              "Pantalla de juego": """div.marco { border: 0; border-radius: 5px; background-color: #000000;
  box-shadow: 0 0 10px 1px #00219b; color: #ffffff; padding: 0.6em 1.2em; }
div.marco { text-shadow: -1px 0 10px #004fff, -1px 0 6px #002775; }
"""}
# Apple Books solo usa las fuentes incrustadas si el libro lo pide
APPLE_OPTIONS = """<?xml version="1.0" encoding="utf-8"?>
<display_options>
<platform name="*">
<option name="specified-fonts">true</option>
</platform>
</display_options>
"""


STATUS = re.compile(r"\s*[【\[].*[】\]]\s*")  # "【Habilidad adquirida】", "[Nivel 5]": ventana de estado


def _fit_style(data, page):
    """Tamaño de una ilustración para la vista previa, que cabe en la página (ancho, alto en pt). MuPDF no entiende
    max-height: una más alta que la página pasaba entera a la siguiente y dejaba la primera en blanco con un borde
    de la imagen abajo (Eminence 7, pág. 23). Solo encoge: una pequeña se ve a su tamaño, como en un lector."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            width, height = im.size
            if width * height > MAX_IMAGE_PIXELS:
                return ""
    except Exception:
        return ""
    scale = min(1, page[0] * 0.78 / width, page[1] * 0.85 / height)  # dentro de los márgenes de MuPDF (~8 %)
    return f' style="width: {width * scale:.0f}px; height: {height * scale:.0f}px"'


def _metadata(book, epub2=False):
    """Metadatos del OPF salvo identificador, título, idioma, fecha de cambio y accesibilidad: personas (una por
    nombre), grupos, sinopsis, géneros, tipo, fecha, identificadores, serie, franquicia y valoración."""
    meta = []  # metadatos: en EPUB 3 los roles y el orden van en <meta refines>; en EPUB 2, como atributos opf:

    def person(tag, ident, value, role, file_as="", native=""):
        value = html.escape(value)
        if epub2:
            extra = f' opf:file-as="{html.escape(file_as)}"' if file_as else ""
            meta.append(f'<dc:{tag} opf:role="{role}"{extra}>{value}</dc:{tag}>')
            return
        meta.append(f'<dc:{tag} id="{ident}">{value}</dc:{tag}>')
        meta.append(f'<meta refines="#{ident}" property="role" scheme="marc:relators">{role}</meta>')
        if file_as:
            meta.append(f'<meta refines="#{ident}" property="file-as">{html.escape(file_as)}</meta>')
        if native:
            meta.append(f'<meta refines="#{ident}" property="alternate-script" xml:lang="ja">{html.escape(native)}</meta>')

    def people(tag, ident, value, role, native="", file_as=False):
        """Una persona por nombre; el nombre japonés va con ella si hay tantos como nombres."""
        names, natives = _people(value), _people(native)
        for n, name in enumerate(names):
            person(tag, ident if n == 0 else f"{ident}{n + 1}", name, role, _file_as(name) if file_as else "",
                   natives[n] if len(natives) == len(names) else "")

    if not epub2:
        meta.append('<meta refines="#title" property="title-type">main</meta>')
        for value, script in ((book.original_title, "ja"), (book.romaji_title, "ja-Latn")):
            if value:
                meta.append(f'<meta refines="#title" property="alternate-script" xml:lang="{script}">'
                            f'{html.escape(value)}</meta>')
    people("creator", "aut", book.author, "aut", book.author_native, file_as=True)
    for ident, value, role, native in (("trl", book.translator, "trl", ""),
                                       ("ill", book.illustrator, "ill", book.illustrator_native),
                                       ("pfr", book.proofreader, "pfr", ""), ("edt", book.editor, "edt", ""),
                                       ("mrk", book.epub_by, "mrk", ""), ("dst", book.distributor, "dst", "")):
        people("contributor", ident, value, role, native)
    meta += [f"<dc:publisher>{html.escape(p)}</dc:publisher>" for p in _people(book.publisher)]
    if book.description:
        rich = _rich(book.description)
        # con formato o varios párrafos va como HTML (Calibre lo muestra así); si no, texto tal cual
        plain = len(rich) == 1 and rich[0] == html.escape(book.description.strip(), quote=False)
        meta.append(f"<dc:description>{html.escape(book.description.strip() if plain else '<br/>'.join(rich))}"
                    "</dc:description>")
    meta += [f"<dc:subject>{html.escape(s.strip())}</dc:subject>" for s in book.subjects.split(",") if s.strip()]
    meta.append(f"<dc:type>{html.escape(book.book_type.strip() or 'Novela ligera')}</dc:type>")
    if book.date:
        meta.append(f"<dc:date>{html.escape(book.date)}</dc:date>")
    isbn = _isbn(book.isbn)
    if isbn:
        if epub2:
            meta.append(f'<dc:identifier opf:scheme="ISBN">{isbn}</dc:identifier>')
        else:  # código ONIX: 15 = ISBN-13, 02 = ISBN-10
            meta.append(f'<dc:identifier id="isbn">urn:isbn:{isbn}</dc:identifier>\n<meta refines="#isbn" '
                        f'property="identifier-type" scheme="onix:codelist5">{"15" if len(isbn) == 13 else "02"}</meta>')
    if book.asin.strip():
        meta.append(f'<dc:identifier id="asin">urn:amazon:{html.escape(book.asin.strip())}</dc:identifier>')
    if re.match(r"https?://\S+$", book.source_url.strip()):
        meta.append(f'<dc:identifier id="fuente">{html.escape(book.source_url.strip())}</dc:identifier>')
    if book.original_title and not epub2:
        meta.append(f'<meta property="dcterms:alternative">{html.escape(book.original_title)}</meta>')
    if book.series:  # serie en EPUB 3 (belongs-to-collection) y en el formato de Calibre
        name, number = html.escape(book.series), html.escape(book.volume)
        if not epub2:
            meta.append(f'<meta property="belongs-to-collection" id="serie">{name}</meta>\n'
                        '<meta refines="#serie" property="collection-type">series</meta>\n'
                        f'<meta refines="#serie" property="dcterms:identifier">urn:uuid:'
                        f'{uuid.uuid5(uuid.NAMESPACE_URL, "serie|" + book.series)}</meta>')
            if number:
                meta.append(f'<meta refines="#serie" property="group-position">{number}</meta>')
        meta.append(f'<meta name="calibre:series" content="{name}"/>')
        if number:
            meta.append(f'<meta name="calibre:series_index" content="{number}"/>')
    if book.franchise.strip() and not epub2:  # la franquicia contiene la serie (o el libro, si no hay serie)
        refines = ' refines="#serie"' if book.series else ""
        meta.append(f'<meta property="belongs-to-collection" id="coleccion"{refines}>{html.escape(book.franchise.strip())}'
                    f'</meta>\n<meta refines="#coleccion" property="dcterms:identifier">urn:uuid:'
                    f'{uuid.uuid5(uuid.NAMESPACE_URL, "coleccion|" + book.franchise.strip())}</meta>')
    try:  # estrellas de 0 a 5 (admite medias); Calibre cuenta de 0 a 10
        stars = float((book.rating or "").strip().replace(",", "."))
    except ValueError:
        stars = 0
    if 0 < stars <= 5:
        meta.append(f'<meta name="calibre:rating" content="{round(stars * 2)}"/>')
    return meta


