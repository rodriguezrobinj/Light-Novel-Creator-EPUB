"""Escritura del libro y empaquetado de los recursos del EPUB."""

import base64
import html
import os
import re
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import pymupdf

from lnc.util import registro

from .epub_render import (
    APPLE_OPTIONS,
    BASE_CSS,
    BOX_STYLES,
    CONTAINER,
    NOTE_STYLES,
    STATUS,
    STYLES,
    _accessibility,
    _chapter_heading,
    _fit_style,
    _kepub,
    _metadata,
    _rich,
    _section_kind,
    _separator,
    _stamp,
    _title_page,
    _xhtml,
)
from .fonts import FONTS, FONT_DIR, HEADING_FONTS, HEADING_FONT_CHOICES, _needed_chars, _subset_font
from .images import SHRINK, _gray, _jpeg, _rgb, _shrink, _spread, _trim, image_key
from .language import reading_minutes
from .markup import (
    BAD_XML,
    BULLETS,
    HEADING_TAGS,
    HIDDEN_TITLE,
    ICON,
    LIST_STYLES,
    NOTE,
    OPENING,
    TAGS,
    _plain,
    box_border,
    box_kind,
    frame_css,
    style_border,
    double_quoted,
    group_table_blocks,
    link_targets,
    table_options,
    table_parts,
)
from .model import Block
from .pdf_ocr import title_picture
from .sections import skipped
from .storage import partial_path
from .typography import _hyphenate, _replace, _rules, _typography


@registro.timed
def write_epub(book, chapters, out_path, lang="es", removed=(), typography=False, style="Clásico", contents=True,
               separator="Según el estilo", shrink=False, replacements=(), credits=False, gray=False,
               breaks=(), trim=False, font="", epub2=False, reading=False, kepub=False, hyphenate=False, alts=None,
               progress=None, fit=None, whole_words=False, css_extra="", synopsis=False, title_image=None, logo="",
               endnotes=False, note_style="1", heading_font="", box_style="Sencillo", horizontal=True, preview=False,
               separator_icon="", stamp=False):
    """Escribe el EPUB. chapters: [(índice de bloque, título)] elegidos por el usuario.
    horizontal: un EPUB japonés en vertical sale de izquierda a derecha (faithful.HORIZONTAL_CSS).
    preview: para la vista previa de una sección: un EPUB de entrada se copia sin las imágenes que no usa.
    removed: índices de títulos cuya sección se quita (agradecimientos, enlaces del grupo…).
    Un capítulo se lleva todo hasta el siguiente capítulo, subtítulos incluidos; un subtítulo,
    hasta el siguiente título.
    typography: aplica la limpieza tipográfica al estilo RAE (_typography) a textos y títulos.
    style: uno de STYLES. contents: añade la página "Contenido" tras la portada (la vista previa
    la omite para dibujar directamente la sección). separator: una de SEPARATOR_CHOICES.
    shrink: reduce las imágenes y la portada (_shrink); True a SHRINK píxeles o un número de píxeles.
    replacements: [(buscar, reemplazo)] del usuario, en textos y títulos (nombres, honoríficos…).
    credits: añade tras la portada una página "Créditos" con los datos del libro.
    gray: ilustraciones en escala de grises (la portada no: en la biblioteca del lector se ve en color).
    breaks: títulos que se escriben como separador de escena ("Parte 1" sin nombre).
    trim: recorta el margen blanco de las ilustraciones (_trim). font: una de FONTS o la ruta de un .ttf/.otf, incrustada.
    epub2: paquete EPUB 2 para lectores antiguos. reading: minutos de lectura en la página "Contenido".
    kepub: secciones en formato Kobo (_kepub); el archivo debe acabar en .kepub.epub.
    hyphenate: guiones blandos en los párrafos (_hyphenate), solo en libros en español.
    whole_words: ninguna palabra se parte con guion al final de línea; la que no cabe pasa entera a la siguiente.
    alts: {image_key: descripción} de las ilustraciones que describió el usuario; las demás, «Ilustración de
    «capítulo»». Con los metadatos de accesibilidad (EPUB 3), el lector de pantalla las anuncia.
    Cada página del PDF deja una marca invisible (page-list): el lector puede mostrar su número.
    progress(hechos, total): avanza por sección e ilustración escritas (reducir las imágenes es lo lento).
    fit: (ancho, alto) de la página de la vista previa: cada ilustración lleva un tamaño que cabe en ella
    (_fit_style). Solo para MuPDF; el EPUB de verdad no lo lleva. css_extra: reglas al final de la hoja (write_pdf).
    synopsis: página «Sinopsis» tras la portada, si el libro tiene sinopsis. credits: página de título (ilustración
    title_image, su image_key; título, volumen, créditos con furigana, enlaces y fechas). logo: ruta de una
    imagen PNG/JPG, en su propia página tras la de título. endnotes: todas las notas en «Notas», al final del libro.
    note_style: una de NOTE_STYLES. heading_font: una de HEADING_FONTS o la ruta de un .ttf/.otf, para los títulos.
    box_style: uno de BOX_STYLES, el aspecto de los recuadros. separator_icon: el SVG (trace_svg) del separador
    «Icono propio». stamp: la pestaña EPUB del editor: cada elemento lleva data-lnc con el n.º de su bloque (_stamp),
    y la hoja y la vista se encuentran por él, sin adivinar por las letras ni contar imágenes.
    Devuelve {archivo de sección: su primer bloque} (None con un EPUB de entrada: ahí lo dice Block.src).
    Un libro leído de un EPUB (book.origin) se escribe parcheando el original (faithful.write_faithful), salvo en
    EPUB 2, que no puede llevar su HTML de EPUB 3 y se rehace."""
    if book.origin and Path(book.origin).is_file():
        from lnc.motor import faithful
        if not epub2:
            return faithful.write_faithful(book, chapters, out_path, **{
                k: v for k, v in locals().items() if k not in ("book", "chapters", "out_path", "faithful", "epub2")})
        book = faithful.flattened(book)
    rules = _rules(replacements)
    hyphenate = hyphenate and not whole_words and lang.split("-")[0].lower() == "es"
    typo = (lambda s, dashes=False: _typography(s, dashes)) if typography else (lambda s, dashes=False: s)
    fix = lambda s, dashes=False: typo(_replace(s, rules) if rules else s, dashes)  # títulos: sin rayas
    limit = SHRINK if shrink is True else int(shrink or 0)
    starts, breaks = dict(chapters), set(breaks)
    skip = skipped(book, chapters, removed)
    sections = []  # [título, es_capítulo, [(índice, bloque)]]
    drawn = {}  # número de sección -> (bloque, imagen) de su título dibujado (Witch 1)
    veiled = set()  # números de sección con el título oculto del editor
    firsts = {}  # archivo de cada sección -> su primer bloque: el explorador de archivos del editor abre ese capítulo
    styled = {}  # número de sección -> HTML de su título con formato (cursiva, versalitas) puesto en el editor
    for k, b in enumerate(book.blocks):
        if k in skip or (b.kind == "image" and not b.keep):  # sección quitada o imagen descartada
            continue
        if k in starts:
            sections.append([starts[k], True, []])
            firsts[f"sec{len(sections):03d}.xhtml"] = k
            if b.kind == "heading" and b.image:
                drawn[len(sections)] = k, b.image
            if b.kind == "heading" and b.opening == HIDDEN_TITLE:
                veiled.add(len(sections))
            # el título de la fila es texto; si dice lo mismo que el bloque, el del bloque, con su formato
            if (b.kind == "heading" and "<" in b.html and not NOTE.search(b.html)
                    and " ".join(_plain(b).split()) == " ".join(starts[k].split())):
                styled[len(sections)] = b.html
        else:
            if not sections:
                sections.append(["Inicio", False, []])
                firsts["sec001.xhtml"] = k
            sections[-1][2].append((k, b))

    if sections and not sections[0][1] and sections[0][2] and all(b.kind == "image" for _, b in sections[0][2]):
        sections[0][0] = "Ilustraciones"  # las láminas a color del principio, con su nombre en el índice
    files, images, kinds = {}, {}, {}  # kinds: archivo -> (materia, epub:type, role)
    note_mark = NOTE_STYLES.get(note_style, "{}").format
    all_notes = []  # con endnotes: (número, html, archivo de la llamada)

    def icon_file(m):
        """El icono de ICON como archivo: el mismo ♡ en todo el libro, uno solo."""
        data = base64.b64decode(m[1])
        src = f"img/icono-{image_key(data)}.png"
        images[src] = data
        return f'<img class="icono" src="{src}" alt=""/>'

    # enlaces internos del editor (lnc:cap:Título): el archivo de cada capítulo, por su título
    chapter_file = {}
    for n, (title, is_chapter, _) in enumerate(sections, 1):
        if is_chapter:
            chapter_file.setdefault(title, f"sec{n:03d}.xhtml")
    subtitles = {}  # archivo -> [(ancla, título escapado)]: subentradas del índice
    pages, marked = [], set()  # [(archivo, página)] de la lista de páginas; páginas ya marcadas
    noted = 0  # notas al pie escritas: numeración seguida en todo el libro, ids únicos
    for n, (title, is_chapter, blocks) in enumerate(sections, 1):
        name = f"sec{n:03d}.xhtml"
        # quote=False: la limpieza tipográfica ve las comillas («"Hola"» -> «“Hola”»), no &quot;
        heading = fix(styled[n]) if n in styled else fix(html.escape(title, quote=False))
        parts = [_chapter_heading(heading).replace("<h1", '<h1 id="titulo"', 1)] if is_chapter else []
        if n in veiled:  # en el índice y para los lectores de voz, pero no se ve
            parts = [f'<h1 id="titulo" class="oculto" style="display: none">{heading}</h1>']
        if n in drawn:  # el dibujo del PDF en lugar del texto; el nombre queda para el índice y los lectores de voz
            k, data = drawn[n]
            data = title_picture(data, title)  # traducido o corregido: el dibujo dice el título de ahora
            src = f"img/t{k:05d}.{'png' if data[:4] == b'\x89PNG' else 'jpg'}"
            images[src] = data
            parts = [f'<h1 class="imagen" id="titulo"><img src="{src}" alt="{html.escape(title)}"/></h1>']
        if stamp and is_chapter:  # el título del capítulo es su primer bloque
            parts = [_stamp(part, firsts[name]) for part in parts]
        pending = None  # página que empieza en este tramo: su marca va en el siguiente párrafo o título
        notes = []  # (número, html) de las notas de esta sección: van al final, tras el texto

        def noteref(m):
            nonlocal noted
            noted += 1
            notes.append((noted, m[1]))
            kind = "" if epub2 else ' epub:type="noteref" role="doc-noteref"'
            where = "notas.xhtml" if endnotes else ""
            return f'<a class="nref"{kind} href="{where}#nota{noted}" id="ref{noted}">{note_mark(noted)}</a>'

        def mark():
            nonlocal pending
            if pending is None or epub2:
                return ""
            page, pending = pending, None
            pages.append((name, page))
            return f'<span epub:type="pagebreak" role="doc-pagebreak" id="pg{page}" title="{page}"></span>'

        def paragraph(b, frame=False):
            body = NOTE.sub(noteref, ICON.sub(icon_file, fix(b.html, dashes=not frame)))
            return _hyphenate(body) if hyphenate else body

        table_ends = {k: k == group[-1][0] for table, group in group_table_blocks(blocks, breaks) if table
                      for k, _ in group}
        rows, row_marks, row_keys = [], [], []
        framed = [b.kind == "p" and b.align.startswith("frame") for _, b in blocks]
        # estilo de la lista de cada párrafo ("" si no es de una): los seguidos del mismo estilo son una lista
        listed = [b.align[5:] if b.kind == "p" and b.align.startswith("list-") else "" for _, b in blocks]
        # Con viñetas en el recuadro, las líneas sin viñeta son sus datos y van sangradas (Witch 1: «HP: 10/10»)
        bulleted, run = set(), []
        for at, inside in enumerate(framed):
            if inside:
                run.append(at)
            if not inside or at == len(blocks) - 1:
                if any(_plain(blocks[j][1])[:1] in BULLETS for j in run):
                    bulleted |= set(run)
                run = []
        for at, (k, b) in enumerate(blocks):
            if b.page not in marked:
                marked.add(b.page)
                pending = b.page
            if k in table_ends:
                rows.append((paragraph(b), *table_options(b.align)))
                row_marks.append(mark())
                row_keys.append(k)
                if table_ends[k]:
                    pieces = table_parts(rows, row_marks, epub2=epub2)
                    if stamp:
                        pieces = [_stamp(piece, key) for piece, key in zip(pieces, row_keys)]
                    parts.extend(pieces)
                    rows, row_marks, row_keys = [], [], []
                continue
            frame_key = (box_kind(b.align), box_border(b.align)) if framed[at] else None
            if framed[at] and (at == 0 or not framed[at - 1]
                               or (box_kind(blocks[at - 1][1].align), box_border(blocks[at - 1][1].align)) != frame_key):
                classes = " ".join(c for c in ("marco", frame_key[0], style_border(frame_key[1])) if c)
                colors = frame_css(frame_key[1], frame_key[0])  # los colores elegidos: en línea, cada recuadro los suyos
                parts.append(f'<div class="{classes}"' + (f' style="{colors}"' if colors else "") + ">")
            if listed[at] and (at == 0 or listed[at - 1] != listed[at]):
                tag = "ul" if listed[at] in LIST_STYLES[:3] else "ol"
                parts.append(f'<{tag} class="lista" style="list-style-type: {listed[at]}">')
            own = len(parts)  # los elementos de este bloque, sin los de recuadro y lista que lo envuelven
            if b.kind == "image":
                alt = (alts or {}).get(image_key(b.image)) or (f"Ilustración de «{title}»" if is_chapter else "Ilustración")
                for i, data in enumerate(_spread(b.image, b.layout) if b.layout else [b.image]):
                    ext = "png" if data[:4] == b"\x89PNG" else "jpg"  # PNG si trae transparencia
                    src = f"img/b{k:05d}{'_' + str(i) if b.layout else ''}.{ext}"  # por bloque: una página puede tener varias
                    images[src] = data
                    sized = "" if b.align == "justify" else (_fit_style(data, fit) if fit else "")
                    cls = f"img img-{b.align}" if b.align in ("left", "right", "justify") else "img"
                    parts.append(f'<div class="{cls}"><img src="{src}" alt="{html.escape(alt)}"{sized}/></div>')
            elif b.kind == "break" or k in breaks:
                parts.append(_separator(b if b.kind == "break" else Block("break", b.page), k, style, separator, images,
                                        separator_icon))
            elif b.kind == "heading":  # título que no es capítulo: subtítulo ("El lado de la bruja")
                level = b.tag if b.tag in HEADING_TAGS - {"h1"} else "h2"  # «Título 3» del editor: <h3>
                parts.append(f'{mark()}<{level} id="t{k}">{NOTE.sub(noteref, fix(b.html))}</{level}>')  # fuera: el título queda limpio
                # en el índice, texto solo: <i> no vale en el <text> del NCX y la nota no es del título
                subtitles.setdefault(name, []).append((f"t{k}", TAGS.sub("", NOTE.sub("", fix(b.html)))))
            else:
                if framed[at]:
                    bullet = _plain(b)[:1] in BULLETS  # un apartado nuevo del recuadro («◆ Equipment») se separa
                    css = ("sub" if at in bulleted and not bullet else "head" if bullet and at and framed[at - 1]
                           else "")
                    css = f"{css} {b.align.partition(':')[0][6:]}".strip()  # "frame-center": centrado dentro
                elif listed[at]:
                    css = ""
                else:
                    css = ("status" if STATUS.fullmatch(_plain(b)) else "right" if b.align == "right"
                           else "center" if b.align else "")
                attr = f' class="{css}"' if css else ""
                body = paragraph(b, framed[at])
                item = "li" if listed[at] else "p"
                if b.opening and not listed[at] and not framed[at]:  # estilo del editor: justificado, cita, sin sangría
                    opened = OPENING.match(double_quoted(b.opening))
                    if opened:
                        if opened[1].lower() == "table":  # en XHTML un <span> de página no puede ser hijo directo de <table>
                            parts.append(f"{mark()}{opened[0]}{body}</{opened[1]}>")
                        else:
                            parts.append(f"{opened[0]}{mark()}{body}</{opened[1]}>")
                    else:  # una etiqueta que no se entiende: el párrafo de siempre (antes, TypeError al generar)
                        parts.append(f"<{item}{attr}>{mark()}{body}</{item}>")
                else:
                    parts.append(f"<{item}{attr}>{mark()}{body}</{item}>")
            if stamp:
                parts[own:] = [_stamp(part, k) for part in parts[own:]]
            if listed[at] and (at == len(blocks) - 1 or listed[at + 1] != listed[at]):
                parts.append("</ul>" if listed[at] in LIST_STYLES[:3] else "</ol>")
            if framed[at] and (at == len(blocks) - 1 or not framed[at + 1]
                               or (box_kind(blocks[at + 1][1].align), box_border(blocks[at + 1][1].align)) != frame_key):
                parts.append("</div>")
        # Los lectores con notas emergentes (Kobo, Kindle, Apple Books) ocultan el aside y lo muestran
        # al tocar la llamada; los demás lo dejan al final de la sección, con enlace de vuelta.
        tag, kind = ("div", "") if epub2 else ("aside", ' epub:type="footnote" role="doc-footnote"')
        if endnotes:
            all_notes += [(k, text, name) for k, text in notes]
        else:
            parts += [f'<{tag}{kind} class="nota" id="nota{k}"><p><a href="#ref{k}">{note_mark(k)}</a>'
                      f'{"." if note_style == "1" else ""} {text}</p></{tag}>' for k, text in notes]
        kinds[name] = _section_kind(title, is_chapter)
        shell = book.blocks[firsts[name]].shell if name in firsts else ()
        if shell and not shell[0] and not epub2:  # cabecera editada (EPUB 3: en EPUB 2 no valdría)
            page = BAD_XML.sub("", shell[1] + "\n".join(parts) + shell[2])
        else:
            page = _xhtml(html.unescape(heading), "\n".join(parts), lang, epub2, kinds[name])
        files[name] = link_targets(page, chapter_file.get)

    title_src = logo_src = ""  # ilustración de la página de título y logo, si van
    # por su image_key: el índice del bloque cambia al editar, la ilustración no
    data = next((b.image for b in book.blocks if title_image and b.kind == "image" and b.image
                 and image_key(b.image) == title_image), b"") if credits else b""
    if data:
        title_src = f"img/titulo.{'png' if data[:4] == b'\x89PNG' else 'jpg'}"
        images[title_src] = data
    if logo:
        try:
            data = Path(logo).read_bytes()
        except OSError:
            data = b""  # el archivo ya no está: el libro sale sin la página del logo
        if data[:4] == b"\x89PNG" or data[:3] == b"\xff\xd8\xff":
            logo_src = f"img/logo.{'png' if data[:4] == b'\x89PNG' else 'jpg'}"
            images[logo_src] = data
    synopsis = bool(synopsis and _rich(book.description))
    endnotes = bool(endnotes and all_notes)

    # el mismo libro exportado otra vez conserva su identificador: el lector no lo duplica ni pierde la posición
    uid = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, f'{book.series}|{book.volume}|{book.title}|{book.author}')}"
    title = html.escape(book.title)
    meta = _metadata(book, epub2)
    if not epub2:
        meta.append(f'<meta property="dcterms:modified">{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}</meta>')
        meta += _accessibility(bool(images))
    nav_props, cover_props = ("", "") if epub2 else (' properties="nav"', ' properties="cover-image"')
    manifest = [] if epub2 else [f'<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml"{nav_props}/>']
    manifest += [  # EPUB 2 no tiene nav.xhtml: su índice es toc.ncx
        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
        '<item id="css" href="style.css" media-type="text/css"/>',
        f'<item id="cover-image" href="cover.jpg" media-type="image/jpeg"{cover_props}/>',
        '<item id="cover" href="cover.xhtml" media-type="application/xhtml+xml"/>',
    ]
    # un separador hecho icono es SVG dentro del XHTML: EPUB 3 pide la propiedad svg en su archivo
    manifest += [f'<item id="s{k}" href="{name}" media-type="application/xhtml+xml"'
                 f'{" properties=\"svg\"" if not epub2 and "<svg" in files[name] else ""}/>' for k, name in enumerate(files)]
    manifest += [f'<item id="i{k}" href="{src}" media-type="image/{"png" if src.endswith(".png") else "jpeg"}"/>'
                 for k, src in enumerate(images)]
    fonts = {}  # ruta en el EPUB -> archivo de la carpeta fonts
    css = BASE_CSS + STYLES.get(style, STYLES["Clásico"])  # «Original» rehecho (EPUB 2): el clásico
    if whole_words:  # el PDF maquetado por MuPDF partía «mu-jer», «cue-ro» con hyphens: auto
        css += "p { -webkit-hyphens: none; hyphens: none; }\n"
    if font in FONTS:
        for weight, slant in (("400", "normal"), ("400", "italic"), ("700", "normal"), ("700", "italic")):
            fonts[f"fonts/{FONTS[font]}-{weight}-{slant}.ttf"] = FONT_DIR / f"{FONTS[font]}-{weight}-{slant}.ttf"
            css += (f'@font-face {{ font-family: "{font}"; font-weight: {weight}; font-style: {slant}; '
                    f'src: url("fonts/{FONTS[font]}-{weight}-{slant}.ttf"); }}\n')
        css += f'body {{ font-family: "{font}", serif; }}\n'
    elif font and Path(font).is_file():  # fuente propia: un solo archivo, el lector simula negrita y cursiva
        src, family = f"fonts/propia{Path(font).suffix.lower()}", re.sub(r'["\\]', "", Path(font).stem)
        fonts[src] = Path(font)  # nombre fijo: el del usuario puede llevar espacios o tildes, que rompen el href
        css += f'@font-face {{ font-family: "{family}"; src: url("{src}"); }}\nbody {{ font-family: "{family}", serif; }}\n'
    bundled = HEADING_FONTS.get(heading_font)
    if bundled or (heading_font and heading_font not in HEADING_FONT_CHOICES and Path(heading_font).is_file()):
        src = f"fonts/{bundled}" if bundled else f"fonts/titulos{Path(heading_font).suffix.lower()}"
        fonts[src] = FONT_DIR / bundled if bundled else Path(heading_font)
        css += (f'@font-face {{ font-family: "Titulos"; src: url("{src}"); }}\n'
                'h1, h1 span, h2 { font-family: "Titulos", serif; font-weight: normal; }\n')
    css += BOX_STYLES.get(box_style, "")
    css += css_extra
    # El CSS propio del editor, detrás: gana sobre el de la app y Estilo, Letra y Perfil siguen cambiándolo
    css += (book.css_overrides or {}).get("OEBPS/style.css", "")
    manifest += [f'<item id="f{k}" href="{src}" media-type="application/vnd.ms-opentype"/>' for k, src in enumerate(fonts)]
    toc_page = "contents.xhtml" if contents else "nav.xhtml"
    # Orden de la referencia (Sigil): portada, sinopsis, láminas, página de título, logo, índice, lectura, notas
    front = [next(iter(files))] if sections and sections[0][0] == "Ilustraciones" else []
    extra = [("synopsis", "sinopsis.xhtml", synopsis)] + [(name, name, True) for name in front] + [
        ("credits", "credits.xhtml", credits), ("logo", "logo.xhtml", bool(logo_src)),
        ("contents", "contents.xhtml", contents)]
    spine = ['<itemref idref="cover"/>']
    for ident, href, on in extra:
        if on and href in files:
            spine.append(f'<itemref idref="s{list(files).index(href)}"/>')
        elif on:
            manifest.append(f'<item id="{ident}" href="{href}" media-type="application/xhtml+xml"/>')
            spine.append(f'<itemref idref="{ident}"/>')
    spine += [f'<itemref idref="s{k}"/>' for k, name in enumerate(files) if name not in front]
    if endnotes:
        manifest.append('<item id="notas" href="notas.xhtml" media-type="application/xhtml+xml"/>')
        spine.append('<itemref idref="notas"/>')
    # Inicio de la lectura: el primer capítulo (no "Inicio", que son las láminas del principio)
    reading_start = next((name for name, sec in zip(files, sections) if sec[1]), next(iter(files), "cover.xhtml"))
    manifest_xml, spine_xml, meta_xml = "\n".join(manifest), "\n".join(spine), "\n".join(meta)
    opf_ns = ' xmlns:opf="http://www.idpf.org/2007/opf"' if epub2 else ""
    opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="{'2.0' if epub2 else '3.0'}" unique-identifier="uid">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"{opf_ns}>
<dc:identifier id="uid">{uid}</dc:identifier>
<dc:title id="title">{title}</dc:title>
{meta_xml}
<dc:language>{lang}</dc:language>
<meta name="cover" content="cover-image"/>
</metadata>
<manifest>
{manifest_xml}
</manifest>
<spine toc="ncx">
{spine_xml}
</spine>
<guide>
<reference type="cover" title="Portada" href="cover.xhtml"/>
{'' if epub2 and not contents else f'<reference type="toc" title="Índice" href="{toc_page}"/>'}
<reference type="text" title="Inicio de la lectura" href="{reading_start}"/>
</guide>
</package>
"""
    # Índice en dos niveles: cada sección y, dentro, sus subtítulos con enlace a su ancla.
    items, shown, points, order = [], [], [], 0
    for (name, sec) in zip(files, sections):
        t = sec[0]
        subs = subtitles.get(name, [])
        children = "".join(f'<li><a href="{name}#{anchor}">{text}</a></li>' for anchor, text in subs)
        children = f"<ol>{children}</ol>" if subs else ""
        items.append(f'<li><a href="{name}">{fix(html.escape(t, quote=False))}</a>{children}</li>')
        minutes = reading_minutes([b for _, b in sec[2]]) if reading else 0
        extra = f' <span class="min">· {minutes} min</span>' if minutes else ""
        shown.append(f'<li><a href="{name}">{fix(html.escape(t, quote=False))}</a>{extra}{children}</li>')
        order += 1  # playOrder: el capítulo antes que sus subtítulos, todos correlativos
        point = (f'<navPoint id="n{order}" playOrder="{order}"><navLabel><text>{fix(html.escape(t, quote=False))}</text></navLabel>'
                 f'<content src="{name}"/>')
        for anchor, text in subs:
            order += 1
            point += (f'<navPoint id="n{order}" playOrder="{order}"><navLabel><text>{text}</text></navLabel>'
                      f'<content src="{name}#{anchor}"/></navPoint>')
        points.append(point + "</navPoint>")
    # El índice del lector también lleva las páginas preliminares, en el orden del libro; toc.ncx no: es el índice
    # del PDF (write_pdf) y su «Contenido» numera solo la lectura
    entry = lambda href, text: f'<li><a href="{href}">{text}</a></li>'
    items = ([entry("cover.xhtml", "Cubierta")] + [entry("sinopsis.xhtml", "Sinopsis")] * synopsis
             + items[:len(front)] + [entry("credits.xhtml", "Página de título")] * bool(credits)
             + [entry("contents.xhtml", "Contenido")] * bool(contents) + items[len(front):]
             + [entry("notas.xhtml", "Notas")] * endnotes)
    items, shown, points = "\n".join(items), "\n".join(shown), "\n".join(points)
    # Puntos de referencia: los botones "Ir a la portada / al índice / al inicio" de los lectores
    marks = [("cover", "cover.xhtml", "Portada")] + [("titlepage", "credits.xhtml", "Página de título")] * bool(credits)
    marks += [("toc", toc_page, "Índice"), ("bodymatter", reading_start, "Inicio de la lectura")]
    for etype, label in (("prologue", "Prólogo"), ("epilogue", "Epílogo"), ("afterword", "Palabras del autor")):
        found = next((name for name in files if kinds[name][1] == etype), None)
        marks += [(etype, found, label)] if found else []
    marks += [("endnotes", "notas.xhtml", "Notas")] * endnotes
    landmarks = ('<nav epub:type="landmarks" id="landmarks" hidden="hidden"><ol>'
                 + "".join(f'<li><a epub:type="{etype}" href="{href}">{label}</a></li>' for etype, href, label in marks)
                 + '</ol></nav>')
    page_list = ('\n<nav epub:type="page-list" id="page-list" hidden="hidden"><ol>'
                 + "".join(f'<li><a href="{name}#pg{page}">{page}</a></li>' for name, page in pages)
                 + "</ol></nav>") if pages else ""
    nav = _xhtml("Índice", f'<nav epub:type="toc" role="doc-toc" id="toc"><h1>Índice</h1><ol>\n{items}\n</ol></nav>\n{landmarks}'
                 f"{page_list}", lang)
    contents_page = _xhtml("Contenido", f'<h1 class="toc" id="titulo">Contenido</h1>\n<ol class="toc">\n{shown}\n</ol>',
                           lang, epub2, ("frontmatter", "", ""))
    ncx = f"""<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
<head><meta name="dtb:uid" content="{uid}"/></head>
<docTitle><text>{title}</text></docTitle>
<navMap>
{points}
</navMap>
</ncx>
"""
    doc_cover = "" if epub2 else ' role="doc-cover"'
    cover = _xhtml(book.title, f'<div class="img"><img{doc_cover} src="cover.jpg" alt="Portada"/></div>', lang, epub2,
                   ("frontmatter", "cover", ""))
    credits_page = _title_page(book, title_src, lang, epub2)
    synopsis_page = _xhtml("Sinopsis", '<h1 id="titulo">Sinopsis</h1>\n'
                           + "\n".join(f"<p>{line}</p>" for line in _rich(book.description)), lang, epub2,
                           ("frontmatter", "abstract", "doc-abstract"))
    logo_page = _xhtml("Logo", f'<div class="logo"><img src="{logo_src}" alt="Logo"/></div>', lang, epub2,
                       ("frontmatter", "colophon", "doc-colophon"))
    back = "" if epub2 else ' role="doc-backlink"'
    notes_page = _xhtml("Notas", '<h1 id="titulo">Notas</h1>\n<ol class="notes">\n' + "\n".join(
        f'<li id="nota{k}"><p><a href="{where}#ref{k}"{back}>{note_mark(k)}</a> {text}</p></li>'
        for k, text, where in all_notes) + "\n</ol>", lang, epub2, ("backmatter", "endnotes", "doc-endnotes"))

    # Solo se escriben estas páginas: sus caracteres (y los del índice y las notas) son los que necesita la fuente.
    written = [cover, nav, *files.values()]
    if contents:
        written.append(contents_page)
    written.extend(page for on, _, page in ((credits, "credits.xhtml", credits_page),
                                            (synopsis, "sinopsis.xhtml", synopsis_page),
                                            (logo_src, "logo.xhtml", logo_page), (endnotes, "notas.xhtml", notes_page))
                   if on)
    chars = _needed_chars(written)

    tmp = partial_path(out_path)
    try:
        # la vista previa sin comprimir: comprimir era más de un tercio de lo que tardaba al escribir
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED if preview else zipfile.ZIP_DEFLATED) as z:
            z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
            z.writestr("META-INF/container.xml", CONTAINER)
            z.writestr("OEBPS/content.opf", BAD_XML.sub("", opf))  # metadatos pegados con controles
            if not epub2:  # en EPUB 2 el índice es toc.ncx
                z.writestr("OEBPS/nav.xhtml", nav)
            if contents:
                z.writestr("OEBPS/contents.xhtml", contents_page)
            for on, name, text in ((credits, "credits.xhtml", credits_page), (synopsis, "sinopsis.xhtml", synopsis_page),
                                   (logo_src, "logo.xhtml", logo_page), (endnotes, "notas.xhtml", notes_page)):
                if on:
                    z.writestr(f"OEBPS/{name}", _kepub(text) if kepub else text)
            z.writestr("META-INF/com.apple.ibooks.display-options.xml", APPLE_OPTIONS)
            z.writestr("OEBPS/toc.ncx", BAD_XML.sub("", ncx))
            z.writestr("OEBPS/style.css", css)
            z.writestr("OEBPS/cover.xhtml", cover)
            cover_data = _shrink(book.cover, limit) if limit and book.cover else book.cover
            if cover_data[:4] == b"\x89PNG":  # ilustración con transparencia como portada: cover.jpg es JPEG
                cover_data = _jpeg(_rgb(pymupdf.Pixmap(cover_data), alpha=False), 90)
            z.writestr("OEBPS/cover.jpg", cover_data)
            total, done = len(files) + len(images) + 1, 1
            if progress:
                progress(done, total)
            for name, text in files.items():
                z.writestr(f"OEBPS/{name}", _kepub(text) if kepub else text)
                done += 1
                if progress:
                    progress(done, total)
            for src, data in images.items():
                data = _trim(data) if trim else data
                data = _gray(data) if gray else data
                z.writestr(f"OEBPS/{src}", _shrink(data, limit) if limit else data)
                done += 1
                if progress:
                    progress(done, total)
            reduced = {}  # una misma fuente puede servir de texto y de títulos: reducirla una sola vez
            for src, path in fonts.items():
                if path not in reduced:
                    # la vista previa no se lleva a ningún lector: reducir eran ~0,3 s por fuente cada vez
                    reduced[path] = path.read_bytes() if preview else _subset_font(path.read_bytes(), chars)
                z.writestr(f"OEBPS/{src}", reduced[path])
        os.replace(tmp, out_path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return firsts


