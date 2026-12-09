"""Escritura del EPUB con parches sobre el contenido original."""
import copy
import html
import posixpath
import re
import urllib.parse
import zipfile

from lnc.motor import convert
from lnc.util import registro

from .markup import HEADINGS, OPENING_TAG, _attr, _descendants, _resolve, _start_tag, _tree, parse, shell_span
from .reader import DC, HORIZONTAL_CSS, OPF_NS, _book_meta, _turned, decode_xml, package, xml_to_utf8

# ---------------------------------------------------------------- escritura

ORIGINAL = convert.ORIGINAL  # estilo y separador: el aspecto del EPUB de entrada, sin tocar su CSS
LNC = "lnc"  # carpeta junto al OPF con lo que añade la app: páginas, hoja de estilo, imágenes y fuentes
META_FIELDS = ("title", "author", "translator", "illustrator", "proofreader", "editor", "epub_by", "distributor",
               "publisher", "description", "subjects", "date", "book_type", "isbn", "asin", "source_url", "series",
               "volume", "franchise", "rating", "original_title", "romaji_title", "author_native", "illustrator_native")
# Elementos del OPF que salen de los datos del libro: si alguno cambió, se escriben de nuevo; el resto se copia
MANAGED_DC = ("title", "creator", "contributor", "publisher", "description", "subject", "date", "type", "identifier")
METADATA_ITEM = re.compile(r"<(dc:\w+|meta)\b(?:[^>]*?/>|[^>]*>.*?</\1>)", re.S)
XMLNS = re.compile(r"""\sxmlns:[\w.-]+\s*=\s*(?:"[^"]*"|'[^']*')""")


def _rel(base, target):
    """href de target (ruta del zip) desde el archivo base."""
    return urllib.parse.quote(posixpath.relpath(target, posixpath.dirname(base) or "."))


def _retitle(inner, title):
    """Contenido de un título renombrado: «Número: Nombre» en dos líneas, cada parte en la suya, si el título original
    las tenía (<br/>); si no, el texto nuevo tal cual."""
    parts = re.split(r"(<br\b[^>]*>)", inner)
    m = re.match(r"(.+?)\s*:\s*(.+)", title)
    if m and len(parts) == 3:
        return _swap_text(parts[0], m[1]) + parts[1] + _swap_text(parts[2], m[2])
    return html.escape(title, quote=False)


def _swap_text(fragment, text):
    """fragment con su texto cambiado por text y sus etiquetas tal cual (el texto va en el primer hueco con letras)."""
    pieces = re.split(r"(<[^>]+>)", fragment)
    done = False
    for n, piece in enumerate(pieces):
        if not piece.startswith("<") and piece.strip():
            pieces[n] = "" if done else html.escape(text, quote=False)
            done = True
    return "".join(pieces) if done else html.escape(text, quote=False)


# Cada elemento de lista del editor va en su propia lista, con una marca de su estilo tras el cierre: las seguidas del
# mismo estilo se juntan en una (la numeración sigue) y las marcas que quedan se quitan
LIST_JOIN = re.compile(r'</(ul|ol)><!--lnc-lista ([\w-]+)-->\s*<\1 class="lista" style="list-style-type: \2">')
LIST_MARK = re.compile(r"<!--lnc-lista [\w-]+-->")


def _with_css(tag, css):
    """Etiqueta de apertura con css añadido al final de su style (lo pone la cinta: gana a lo que ya tenía)."""
    m = re.search(r'\sstyle\s*=\s*"([^"]*)"', tag)
    if m:
        old = m[1].strip().rstrip(";")
        return tag[:m.start(1)] + (old + "; " if old else "") + css + tag[m.end(1):]
    return _set_attr(tag, "style", css)


def _set_attr(tag, name, value):
    """Etiqueta de apertura con el atributo name cambiado (o añadido)."""
    value = html.escape(value)
    if re.search(rf"\s{name}\s*=\s*\"[^\"]*\"", tag):
        return re.sub(rf"(\s{name}\s*=\s*)\"[^\"]*\"", lambda m: f'{m[1]}"{value}"', tag, count=1)
    return re.sub(r"\s*(/?)>$", lambda m: f' {name}="{value}"{m[1]}>', tag, count=1)


def _same_format(new, old):
    """new en el formato de old (el manifiesto dice su tipo): una PNG reducida a JPEG vuelve a PNG."""
    if old[:4] == b"\x89PNG" and new[:4] != b"\x89PNG":
        return convert.pymupdf.Pixmap(new).tobytes("png")
    if old[:3] == b"\xff\xd8\xff" and new[:3] != b"\xff\xd8\xff":
        return convert._jpeg(convert._rgb(convert.pymupdf.Pixmap(new), alpha=False), 85)
    return new


def _cut_tree(text, container, remove, rename, missing=lambda href: False):
    """Quita de un índice (nav o toc.ncx) las entradas (li, navPoint) que llevan a un archivo de remove y cambia el
    nombre de las que llevan a un archivo de rename ({archivo: nombre}). remove(href) y rename(href) resuelven.
    missing(href): su ancla ya no está (la marca de página de un párrafo borrado en el editor): la entrada se quita,
    o, si lleva otras dentro, va al archivo; si no, el enlace quedaba roto."""
    root = parse(text, container)
    if root is None:
        return text
    edits = []  # (inicio, fin, texto nuevo)

    def walk(node):
        for child in node.children:
            if child.tag in ("li", "navpoint"):
                link = next((n for n in _descendants(child) if n.tag in ("a", "content")), None)
                href = (_attr(link.attrs, "href") or _attr(link.attrs, "src")) if link else ""
                if href and remove(href):
                    edits.append((child.start, child.end, ""))
                    continue
                if href and "#" in href and missing(href):
                    if not any(n.tag in ("li", "navpoint") for n in _descendants(child)):
                        edits.append((child.start, child.end, ""))
                        continue
                    opening = text[link.start:link.inner]
                    edits.append((link.start, link.inner, opening.replace(href, href.partition("#")[0])))
                name = rename(href) if href and "#" not in href else None
                label = next((n for n in _descendants(child) if n.tag in ("a", "text")), None) if name else None
                if label is not None:
                    edits.append((label.inner, label.inner_end, html.escape(name, quote=False)))
            walk(child)

    walk(root)
    for start, end, new in sorted(edits, reverse=True):
        text = text[:start] + new + text[end:]
    # una lista sin entradas no vale en el nav (la de un subtítulo quitado)
    return re.sub(r"\s*<ol\b[^>]*>\s*</ol>", "", text) if edits else text


@registro.timed
def write_faithful(book, chapters, out_path, lang="es", removed=(), typography=False, style=ORIGINAL, contents=False,
                   separator=ORIGINAL, shrink=False, replacements=(), credits=False, gray=False, breaks=(), trim=False,
                   font="", reading=False, kepub=False, hyphenate=False, alts=None, progress=None, fit=None,
                   whole_words=False, css_extra="", synopsis=False, title_image=None, logo="", endnotes=False,
                   note_style="1", heading_font="", box_style="Sencillo", horizontal=True, preview=False,
                   separator_icon="", stamp=False):
    """Escribe el libro leído por read_epub copiando su EPUB original (book.origin) y parcheando solo lo que cambió:
    un XHTML sin cambios sale con los mismos bytes. Mismas opciones que convert.write_epub; style, font y separator
    con ORIGINAL (o vacíos) dejan el aspecto del original. stamp: como en write_epub, cada elemento con data-lnc."""
    rules = convert._rules(replacements)
    separator = convert.separator_choice(separator)  # «Original del PDF» de antes: el adorno como icono
    hyphenate = hyphenate and not whole_words and lang.split("-")[0].lower() == "es"
    note_mark = convert.NOTE_STYLES.get(note_style, "{}").format
    limit = convert.SHRINK if shrink is True else int(shrink or 0)
    skip, titles, breaks = convert.skipped(book, chapters, removed), dict(chapters), set(breaks)

    def fix(s):
        s = convert._replace(s, rules) if rules else s
        s = convert._typography(s, True) if typography else s
        return convert._hyphenate(s) if hyphenate else s

    with zipfile.ZipFile(book.origin) as z:
        names = list(dict.fromkeys(z.namelist()))
        opf_path, opf, items, order, ncx_id = package(z)
        root_dir = posixpath.dirname(opf_path)
        lnc = posixpath.join(root_dir, LNC) if root_dir else LNC
        kinds = {path: kind for path, kind, _ in items.values()}
        nav_path = next((p for p, kind, props in items.values() if "nav" in props.split()), None)
        spine = [items[i][0] for i in order]
        originals = {}  # archivo -> texto original

        def source(name):
            if name not in originals:
                originals[name] = decode_xml(z.read(name))
            return originals[name]

        # Archivos con bloques en el original: los que read_epub convirtió en secciones
        spans = {}
        for name in spine:
            if "html" in kinds.get(name, "") and name in names and name != nav_path:
                root, found = _tree(source(name))
                if found:
                    spans[name] = (root, found)
        first = next(iter(spans), None)
        # Bloque nuevo (sin elemento) al principio de una sección: va a su archivo, no al de la anterior. Unir el
        # título con su primer párrafo lo mandaba al final del prólogo, y con él el ancla de la nota
        cuts, ahead, coming = set(book.candidates) | {k for k, _ in chapters}, {}, None
        for k in range(len(book.blocks) - 1, -1, -1):
            src_ = book.blocks[k].src
            coming = src_[0] if src_ and src_[0] in spans else coming
            ahead[k] = coming
            coming = None if k in cuts else coming
        per_file, file_order, current, fresh = {}, [], None, True
        for k, b in enumerate(book.blocks):
            fresh = fresh or k in cuts
            if b.src and b.src[0] in spans:
                name, fresh = b.src[0], False
            else:
                name = (ahead[k] if fresh else None) or current or first
            current = name
            if name not in per_file:
                per_file[name] = []
                file_order.append(name)
            if k not in skip and not (b.kind == "image" and not b.keep):
                per_file[name].append((k, b))
        gone = {name for name in spans if not any(b.src[3:4] != (-1,) for _, b in per_file.get(name, []))}

        added, new_items = {}, []  # ruta del zip -> bytes; (id, ruta, media-type) que van al manifiesto
        all_notes, counter = [], [0]

        def add(path, data, media):
            if path not in added:
                added[path] = data
                new_items.append((f"lnc-{len(new_items) + 1}", path, media))
            return path

        def picture(data, base, alt):
            """Ilustración nueva (añadida, cambiada o partida en dos): archivo en lnc/ y su <img>."""
            ext, media = ("png", "image/png") if data[:4] == b"\x89PNG" else ("jpg", "image/jpeg")
            path = add(f"{lnc}/img-{convert.image_key(data)}.{ext}", data, media)
            return f'<img src="{_rel(base, path)}" alt="{html.escape(alt)}"/>'

        def notes_in(new, base, notes):
            def ref(m):
                counter[0] += 1
                n = counter[0]
                (all_notes if endnotes else notes).append((n, m[1], base))
                target = _rel(base, f"{lnc}/notas.xhtml") if endnotes else ""
                return (f'<a epub:type="noteref" role="doc-noteref" href="{target}#lnc-nota{n}" id="lnc-ref{n}">'
                        f'<sup>{note_mark(n)}</sup></a>')
            return convert.NOTE.sub(ref, new)

        def rebreak(b, k):
            if convert.is_rule(b):  # una raya <hr> no es un separador: ninguna opción la cambia
                return "<hr/>"
            icon = separator_icon if separator == "Icono propio" else (
                convert.trace_svg(b.image) if separator == "Icono del original" and b.image else "")
            if icon:  # SVG en el texto, del color de la letra
                return f'<p style="text-align: center; text-indent: 0; margin: 1em 0">{convert.icon_html(icon)}</p>'
            if separator == "Línea":
                return "<hr/>"
            if separator == "Espacio en blanco":
                return '<p style="margin: 1.5em 0; text-indent: 0">&#160;</p>'
            symbol = (html.escape(separator, quote=False)
                      if separator not in (ORIGINAL, "Imagen del original", "Según el estilo", "", "Icono propio",
                                           "Icono del original") else b.html or "* * *")
            return f'<p style="text-align: center; text-indent: 0; margin: 1em 0">{symbol}</p>'

        def render(k, b, base, notes, own, table):
            """XHTML del bloque en el archivo base; own: ocupa su propio elemento del original."""
            if k in table:
                return table[k]
            alt = (alts or {}).get(convert.image_key(b.image)) if b.kind == "image" and b.image else None
            if b.kind == "image":
                if own:
                    raw = source(base)[b.src[3]:b.src[4]]
                    if b.layout:
                        return "".join(f'<div style="text-align: center; page-break-before: always">'
                                       f'{picture(part, base, alt or "")}</div>' for part in convert._spread(b.image, b.layout))
                    if b.ref and b.ref in names and b.image != z.read(b.ref):  # «Cambiar ilustración»
                        path = add(f"{lnc}/img-{convert.image_key(b.image)}.{'png' if b.image[:4] == b'\x89PNG' else 'jpg'}",
                                   b.image, "image/png" if b.image[:4] == b"\x89PNG" else "image/jpeg")
                        raw = re.sub(r"((?:src|href)\s*=\s*\")[^\"]*(\")", lambda m: m[1] + _rel(base, path) + m[2], raw)
                    if alt:
                        raw = re.sub(r"<img\b[^>]*>", lambda m: _set_attr(m[0], "alt", alt), raw, count=1)
                    if b.align in ("left", "right", "justify"):
                        raw = f'<div class="img img-{b.align}">{raw}</div>'
                    if preview:  # en la vista previa, sola en su página: ni texto ni otra ilustración al lado. Dentro
                        # de <section> o <figure> MuPDF no hace caso de page-break-before: un bloque vacío que salta
                        # después; la página en blanco que deja al empezar un archivo no se enseña (App.preview_epub)
                        # (sellada, la pestaña EPUB del editor: sin el vacío, que se llevaba el sello)
                        return (("" if stamp else '<div style="page-break-after: always"></div>')
                                + f'<div style="page-break-after: always">{raw}</div>')
                    return raw
                cls = f' class="img img-{b.align}"' if b.align in ("left", "right", "justify") else ""
                align_css = "" if cls else "text-align: center; "
                return "".join(f'<div{cls} style="{align_css}page-break-before: always; page-break-after: always">'
                               f'{picture(part, base, alt or "")}</div>'
                               for part in (convert._spread(b.image, b.layout) if b.layout else [b.image]) if part)
            if b.kind == "break" or k in breaks:
                if own and b.kind == "break" and (convert.is_rule(b)
                                                  or separator in (ORIGINAL, "Imagen del original", "Según el estilo", "")
                                                  or separator == "Icono del original" and not b.image):
                    return source(base)[b.src[3]:b.src[4]]
                return rebreak(b, k)
            new = fix(b.html)
            if b.kind == "heading" and k in titles and b.title and titles[k] != b.title:
                new = _retitle(new, titles[k])
            new = notes_in(new, base, notes)
            if b.src and b.src[3] >= 0:
                text = source(b.src[0])
                name, i0, i1, o0, o1 = b.src
                start = text[o0:text.index(">", o0) + 1]  # etiqueta de apertura del original
                retag = b.opening and _start_tag(b.opening) != _start_tag(start)  # estilo cambiado en el editor
                shaped = b.kind == "p" and bool(b.align)  # lista, recuadro o alineación puestos con la cinta
                if own and new == b.orig and not retag and not shaped:
                    return text[o0:o1]
                opening, closing = (b.opening if retag else start), text[i1:o1]
                if retag:  # otra etiqueta (p -> h3): también el cierre
                    closing = re.sub(r"</[\w:.-]+>\s*$", f"</{OPENING_TAG.match(b.opening)[1]}>", closing)
                if not own:  # copia de un párrafo que ya está en su sitio: el id no puede repetirse
                    opening = re.sub(r"\sid\s*=\s*\"[^\"]*\"", "", opening)
                if b.kind == "heading" and k in titles and titles[k] != b.title and re.search(r"\stitle=", opening):
                    opening = _set_attr(opening, "title", titles[k])
                if shaped:  # antes se escribía el elemento de siempre: la lista o el recuadro no llegaban al EPUB
                    opening, closing, before, after = shape(b, opening, closing)
                    return before + opening + text[o0 + len(start):i0] + new + closing + after
                return opening + text[o0 + len(start):i0] + new + closing
            if b.opening:  # párrafo nuevo con el estilo que le dio el editor
                return f"{b.opening}{new}</{OPENING_TAG.match(b.opening)[1]}>"
            if b.kind == "heading":
                tag = b.tag if b.tag in HEADINGS else ("h1" if k in titles else "h2")
                return f"<{tag}>{new}</{tag}>"
            opening, closing, before, after = shape(b, "<p>", "</p>")
            return before + opening + new + closing + after

        def shape(b, opening, closing):
            """(apertura, cierre, antes, después) del párrafo b con lo puesto en la cinta (b.align): centrado, a la
            derecha o recuadro en su style; un elemento de lista pasa a <li> dentro de su <ul>/<ol> (las listas seguidas
            iguales se juntan luego, LIST_JOIN)."""
            side = b.align.partition(":")[0]
            if side.startswith("list-"):
                kind = side[5:]
                tag = "ul" if kind in convert.LIST_STYLES[:3] else "ol"
                opening = re.sub(r"^<[\w:.-]+", "<li", opening)
                closing = re.sub(r"</[\w:.-]+>\s*$", "</li>", closing)
                return (opening, closing, f'<{tag} class="lista" style="list-style-type: {kind}">',
                        f"</{tag}><!--lnc-lista {kind}-->")
            css = {"center": "text-align: center; text-indent: 0", "right": "text-align: right; text-indent: 0"}.get(
                side.removeprefix("frame-"), "")
            if b.align.startswith("frame"):  # recuadro: el de siempre o el de su tipo (convert.BOX_INLINE) y su borde
                css = (css + "; " if css else "") + convert.BOX_INLINE.get(
                    convert.box_kind(b.align), "border: 1px solid #777777; padding: 0.4em 0.8em")
                style = convert.box_border(b.align)
                for extra in (convert.BORDER_INLINE.get(convert.style_border(style), ""), convert.frame_css(style, convert.box_kind(b.align))):
                    css += "; " + extra if extra else ""
                css += "; overflow-wrap: break-word"  # una palabra muy larga se salía del recuadro
            return (_with_css(opening, css) if css else opening), closing, "", ""

        chapter_src = {title: book.blocks[k].src[0] for k, title in chapters if book.blocks[k].src}
        shells = {b.shell[0]: b.shell for b in book.blocks if b.shell and b.shell[0] in spans}
        texts = {}  # archivo -> texto nuevo

        def row_marks(text, block, node):
            """Lleva las anclas del elemento sustituido a la primera celda para conservar los enlaces."""
            ident = _attr(node.attrs, "id")
            marks = text[node.inner:block.src[1]] + text[block.src[2]:node.inner_end]
            # un xmlns:epub declarado en el elemento quitado: sin él, las marcas de página no serían XML válido
            spaces = "".join(XMLNS.findall(node.attrs or ""))
            if not ident and not spaces:
                return marks
            return f'<span{f' id="{html.escape(ident)}"' if ident else ""}{spaces}>{marks}</span>'

        def in_list(pos):
            """¿El elemento del original en pos es un <li>? Una tabla en su sitio quedaría suelta dentro del <ul>."""
            return pos in nodes and nodes[pos].tag == "li"

        for name in file_order:
            if name is None or name in gone:
                continue
            text = source(name)
            root, found = spans[name]
            nodes = {n.start: n for n in found}
            placed, inserts, last, notes = {}, {}, None, []
            blocks = ((k, b) for k, b in per_file[name] if b.src[3:4] != (-1,))  # sin títulos sintéticos
            for is_table, group in convert.group_table_blocks(blocks, breaks):
                entries, last_pos = [], last
                for k, b in group:
                    own = (bool(b.src) and b.src[0] == name and b.src[3] in nodes
                           and (last_pos is None or b.src[3] > last_pos))
                    entries.append((k, b, own))
                    if own:
                        last_pos = b.src[3]
                table = {}
                if is_table:
                    rows = [(notes_in(fix(b.html), name, notes), *convert.table_options(b.align)) for _, b, _ in entries]
                    marks = [row_marks(text, b, nodes[b.src[3]]) if own else "" for _, b, own in entries]
                    table = dict(zip((k for k, _, _ in entries), convert.table_parts(rows, marks)))
                pieces = []
                for k, b, own in entries:
                    piece = render(k, b, name, notes, own, table)
                    pieces.append(convert._stamp(piece, k) if stamp else piece)
                # Los elementos de origen pueden tener envoltorios distintos: la tabla entera va en el primer hueco.
                piece = "".join(pieces)
                _, first_block, first_own = entries[0]
                if is_table and in_list(first_block.src[3] if first_own else last):
                    piece = f'<li style="list-style-type: none">{piece}</li>'  # <ul> solo admite <li>
                if first_own:
                    placed[first_block.src[3]] = piece
                else:
                    inserts.setdefault(last, []).append(piece)
                last = last_pos
            out, cursor = [], 0
            if None in inserts:
                at = found[0].start
                out += [text[:at], "\n".join(inserts[None])]
                cursor = at
            for n in found:
                out += [text[cursor:n.start], placed.get(n.start, ""), "".join("\n" + p for p in inserts.get(n.start, []))]
                cursor = n.end
            out.append(text[cursor:])
            if name in shells:  # cabecera editada en «Código HTML»: en lugar de lo de antes y después de los bloques
                a, b = shell_span(text, root, found)
                pre, post = text[:a], text[b:]
                body = "".join(out)
                out = [shells[name][1], body[len(pre):len(body) - len(post)], shells[name][2]]
            # enlaces internos del editor (lnc:cap:Título): el archivo del capítulo con ese título, desde este
            new = convert.link_targets("".join(out), lambda title, base=name: _rel(base, chapter_src[title])
                                       if title in chapter_src else "#")
            if notes:
                back = f'<p><a href="#lnc-ref{{}}" role="doc-backlink">{{}}</a> {{}}</p>'
                asides = "".join(f'\n<aside epub:type="footnote" id="lnc-nota{n}">{back.format(n, note_mark(n), body)}</aside>'
                                 for n, body, _ in notes)
                cut = new.rfind("</body>")
                new = new[:cut] + asides + "\n" + new[cut:]
            new = LIST_MARK.sub("", LIST_JOIN.sub("", new))
            if new != text:
                texts[name] = new

        # Hoja de la app sobre el original: solo si se eligió otro aspecto
        css = "" if style in (ORIGINAL, "", None) else convert.BASE_CSS + convert.STYLES.get(style, "")
        if not css and any(convert.MARKUP_CLASS.search(text) for text in texts.values()):
            css = convert.MARKUP_CSS  # versalitas, recuadros… escritos en el editor: el original no trae sus reglas
        fonts = {}
        if font in convert.FONTS:
            for weight, slant in (("400", "normal"), ("400", "italic"), ("700", "normal"), ("700", "italic")):
                fonts[f"fonts/{convert.FONTS[font]}-{weight}-{slant}.ttf"] = convert.FONT_DIR / f"{convert.FONTS[font]}-{weight}-{slant}.ttf"
                css += (f'@font-face {{ font-family: "{font}"; font-weight: {weight}; font-style: {slant}; '
                        f'src: url("fonts/{convert.FONTS[font]}-{weight}-{slant}.ttf"); }}\n')
            css += f'body, p {{ font-family: "{font}", serif; }}\n'
        elif font and convert.Path(font).is_file():
            fonts[f"fonts/propia{convert.Path(font).suffix.lower()}"] = convert.Path(font)
            css += (f'@font-face {{ font-family: "Propia"; src: url("fonts/propia{convert.Path(font).suffix.lower()}"); }}\n'
                    'body, p { font-family: "Propia", serif; }\n')
        bundled = convert.HEADING_FONTS.get(heading_font)
        if bundled or (heading_font and heading_font not in convert.HEADING_FONT_CHOICES
                       and convert.Path(heading_font).is_file()):
            src = f"fonts/{bundled}" if bundled else f"fonts/titulos{convert.Path(heading_font).suffix.lower()}"
            fonts[src] = convert.FONT_DIR / bundled if bundled else convert.Path(heading_font)
            css += (f'@font-face {{ font-family: "Titulos"; src: url("{src}"); }}\n'
                    'h1, h1 span, h2, h3 { font-family: "Titulos", serif; }\n')
        css += convert.BOX_STYLES.get(box_style, "") + css_extra
        turned = {}  # separadores dibujados en vertical (区切り), girados para el texto en horizontal
        if horizontal and book.vertical:
            css += HORIZONTAL_CSS
            turned = {b.ref: _turned(b.image) for b in book.blocks if b.kind == "break" and b.image and b.ref}
            turned = {ref: data for ref, data in turned.items() if data}
            # girado, el separador es una raya ancha y baja: con el alto de página de su clase («fit») ocupaba una
            # página en blanco
            # página en blanco. Clase propia en su <img> (MuPDF no entiende [src$=…]), sin la del original
            if turned:
                css += ("img.lnc-sep { width: 60% !important; height: auto !important; max-height: none !important; "
                        "display: block !important; margin: 1em auto !important; }\n")
                sep = re.compile(r'<img\b[^>]*?src="[^"]*?(?:%s)"[^>]*>'
                                 % "|".join(re.escape(posixpath.basename(ref)) for ref in turned))

                def as_sep(m):
                    return re.sub(r'\sclass="[^"]*"', "", m[0]).replace("<img", '<img class="lnc-sep"', 1)
                for name in spine:
                    if "html" in kinds.get(name, "") and name in names and name not in gone:
                        text = texts.get(name) or source(name)
                        new = sep.sub(as_sep, text)
                        if new != text:
                            texts[name] = new
        for src, path in fonts.items():
            add(f"{lnc}/{src}", convert.Path(path).read_bytes(), "font/ttf" if src.endswith(".ttf") else "font/otf")
        if css:
            sheet = add(f"{lnc}/estilo.css", css.encode(), "text/css")
            for name in spine:
                if "html" in kinds.get(name, "") and name in names and name not in gone:
                    text = texts.get(name) or source(name)
                    link = f'<link href="{_rel(name, sheet)}" rel="stylesheet" type="text/css"/>'
                    texts[name] = text.replace("</head>", link + "</head>", 1)

        # Páginas de la app: van en lnc/ con su propia hoja
        page_css = convert.BASE_CSS + (convert.STYLES.get(style) or convert.STYLES["Clásico"]) + convert.BOX_STYLES.get(box_style, "")
        pages = []  # (ruta, texto) en el orden en que van tras la portada
        if synopsis and convert._rich(book.description):
            pages.append((f"{lnc}/sinopsis.xhtml", convert._xhtml("Sinopsis", '<h1 id="titulo">Sinopsis</h1>\n' + "\n".join(
                f"<p>{line}</p>" for line in convert._rich(book.description)), lang, kind=("frontmatter", "abstract", "doc-abstract"),
                css="lnc.css")))
        if credits:
            image = next((b.image for b in book.blocks if title_image and b.kind == "image" and b.image
                          and convert.image_key(b.image) == title_image), b"")
            src = ""
            if image:
                ext = "png" if image[:4] == b"\x89PNG" else "jpg"
                src = posixpath.basename(add(f"{lnc}/titulo.{ext}", image, f"image/{'png' if ext == 'png' else 'jpeg'}"))
            pages.append((f"{lnc}/titulo.xhtml", convert._title_page(book, src, lang, False).replace(
                'href="style.css"', 'href="lnc.css"')))
        if logo:
            try:
                data = convert.Path(logo).read_bytes()
            except OSError:
                data = b""
            if data[:4] == b"\x89PNG" or data[:3] == b"\xff\xd8\xff":
                ext = "png" if data[:4] == b"\x89PNG" else "jpg"
                add(f"{lnc}/logo.{ext}", data, f"image/{'png' if ext == 'png' else 'jpeg'}")
                pages.append((f"{lnc}/logo.xhtml", convert._xhtml("Logo", f'<div class="logo"><img src="logo.{ext}" alt="Logo"/></div>',
                                                                lang, kind=("frontmatter", "colophon", "doc-colophon"), css="lnc.css")))
        keep_files = [n for n in file_order if n and n not in gone]
        if contents:
            rows = "\n".join(f'<li><a href="{_rel(f"{lnc}/contenido.xhtml", book.blocks[k].src[0])}">'
                             f'{html.escape(title, quote=False)}</a></li>'
                             for k, title in chapters if book.blocks[k].src and book.blocks[k].src[0] in keep_files)
            pages.append((f"{lnc}/contenido.xhtml", convert._xhtml("Contenido", f'<h1 class="toc" id="titulo">Contenido</h1>\n'
                                                                    f'<ol class="toc">\n{rows}\n</ol>', lang,
                                                                    kind=("frontmatter", "", ""), css="lnc.css")))
        notes_page = None
        if all_notes:
            notes_page = (f"{lnc}/notas.xhtml", convert._xhtml("Notas", '<h1 id="titulo">Notas</h1>\n<ol class="notes">\n' + "\n".join(
                f'<li id="lnc-nota{n}"><p><a href="{_rel(f"{lnc}/notas.xhtml", base)}#lnc-ref{n}" role="doc-backlink">'
                f'{note_mark(n)}</a> {body}</p></li>' for n, body, base in all_notes) + "\n</ol>", lang,
                kind=("backmatter", "endnotes", "doc-endnotes"), css="lnc.css"))
        cover_page = None
        if spine and spine[0] in gone:  # sin la portada del original (o en la vista previa de una sección): la de la app
            cover_page = (f"{lnc}/portada.xhtml", convert._xhtml(book.title, '<div class="img"><img src="portada.jpg" alt="Portada"/></div>',
                                                                 lang, kind=("frontmatter", "cover", ""), css="lnc.css"))
            add(f"{lnc}/portada.jpg", book.cover, "image/jpeg")
        app_pages = ([cover_page] if cover_page else []) + pages + ([notes_page] if notes_page else [])
        if app_pages:
            add(f"{lnc}/lnc.css", page_css.encode(), "text/css")
        for path, text in app_pages:
            add(path, (convert._kepub(text) if kepub else text).encode(), "application/xhtml+xml")
        if kepub:
            texts = {name: convert._kepub(text) for name, text in texts.items()}
            for name in spine:
                if "html" in kinds.get(name, "") and name not in texts and name in names and name not in gone:
                    texts[name] = convert._kepub(source(name))

        # Enlaces a un archivo quitado (las llamadas de nota si se quitó «Notas»): el texto queda, sin enlace
        if gone:
            def unlink(m, base):
                return m[2] if _resolve(base, _attr(m[1], "href")) in gone else m[0]
            for name in spine:
                if "html" in kinds.get(name, "") and name in names and name not in gone and name != nav_path:
                    text = texts.get(name) or source(name)
                    new = re.sub(r"<a\b([^>]*\bhref=\"(?![a-z][\w+.-]*:)[^\"#][^\"]*\"[^>]*)>(.*?)</a>",
                                 lambda m, base=name: unlink(m, base), text, flags=re.S)
                    if new != text:
                        texts[name] = new

        # Índices: sin los archivos quitados y con los títulos renombrados
        retitle = {book.blocks[k].src[0]: title for k, title in chapters
                   if book.blocks[k].src and title != book.blocks[k].title and book.blocks[k].title}
        def missing(href, base):
            target, anchor = _resolve(base, href.partition("#")[0]), href.partition("#")[2]
            if target not in texts or target in gone:  # sin cambios: sus anclas siguen
                return False
            if target not in ids:
                ids[target] = set(re.findall(r"""\sid\s*=\s*["']([^"']+)["']""", texts[target]))
            return html.unescape(anchor) not in ids[target]

        ids = {}  # archivo -> sus id, ya escrito
        for path in [p for p in (nav_path, items.get(ncx_id, ("",))[0]) if p and p in names]:
            text = texts.get(path) or source(path)
            new = _cut_tree(text, "body" if path == nav_path else "navMap",
                            lambda href, p=path: _resolve(p, href) in gone,
                            lambda href, p=path: retitle.get(_resolve(p, href)),
                            lambda href, p=path: missing(href, p))
            if new != source(path):
                texts[path] = new

        # OPF: spine, manifiesto, guía y, si cambiaron, los datos del libro
        opf_text = decode_xml(z.read(opf_path))
        new_opf = _patch_opf(opf_text, opf, opf_path, items, order, gone, file_order, new_items,
                             cover_page and cover_page[0], [p for p, _ in pages], notes_page and notes_page[0], book, lang)
        for ident, (path, kind, props) in items.items():  # un separador hecho icono: SVG en el XHTML (EPUB 3)
            if path in texts and "<svg" in texts[path] and "svg" not in props.split():
                new_opf = re.sub(rf'(<(?:\w+:)?item\b(?=[^>]*\bid=[\"\']{re.escape(ident)}[\"\'])[^>]*?)(\s*/?>)',
                                 lambda m: (re.sub(r'properties=(["\'])([^"\']*)\1', r'properties="\2 svg"', m[1])
                                            if "properties=" in m[1] else m[1] + ' properties="svg"') + m[2],
                                 new_opf, count=1)
        nav_id = next((i for i, (p, *_) in items.items() if p == nav_path), None) if nav_path else None
        if preview and nav_id:  # el índice del libro en el spine (linear="no"): MuPDF lo dibujaba tras la sección
            new_opf = re.sub(rf'\s*<(?:\w+:)?itemref\b[^>]*\bidref=[\"\']{re.escape(nav_id)}[\"\'][^>]*/>', "", new_opf)
        if horizontal and book.vertical:  # las páginas se pasan de izquierda a derecha
            new_opf = new_opf.replace('page-progression-direction="rtl"', 'page-progression-direction="ltr"')
            new_opf = re.sub(r'(<meta\b[^>]*name="primary-writing-mode"[^>]*content=")[^"]*', r"\1horizontal-lr", new_opf)

        cover_item = next((p for p, kind, props in items.values() if "cover-image" in props.split()), None)
        meta_cover = next((m.get("content") for m in opf.iter(OPF_NS + "meta") if m.get("name") == "cover"), None)
        cover_item = cover_item or (items[meta_cover][0] if meta_cover in items else None)
        images = {p for p, kind, _ in items.values() if kind in ("image/jpeg", "image/png") and p in names}
        unused = set()
        if preview:  # la sección empieza a mitad de archivo: sin las líneas en blanco de lo que se quitó delante
            blank = re.compile(r"(<body\b[^>]*>(?:\s|<div\b[^>]*>)*)(?:<p\b[^>]*>\s*(?:<br\s*/?>)?\s*</p>\s*)+")
            for name in spine:
                if "html" in kinds.get(name, "") and name in names and name not in gone:
                    text = texts.get(name) or source(name)
                    new = blank.sub(r"\1", text, count=1)
                    if new != text:
                        texts[name] = new
        if preview:  # solo una sección: sin las imágenes que no usa ninguno de sus archivos ni sus hojas de estilo
            used = {cover_item}
            for name in spine:
                if "html" in kinds.get(name, "") and name in names and name not in gone:
                    used.update(_resolve(name, href) for href in re.findall(
                        r'(?:src|href)="([^"#]+)', texts.get(name) or source(name)))
            for name in names:
                if name.lower().endswith(".css"):
                    used.update(_resolve(name, url) for url in re.findall(
                        r"url\(\s*[\"']?([^\"')]+)", z.read(name).decode("utf-8", "replace")))
            unused = images - used
        tmp = convert.partial_path(out_path)
        total, done = len(names) + len(added), 0
        try:
            # la vista previa sin comprimir: comprimir era más de un tercio de lo que tardaba al escribir
            with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED if preview else zipfile.ZIP_DEFLATED) as out:
                out.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
                for name in names:
                    done += 1
                    if progress:
                        progress(done, total)
                    if name == "mimetype" or name in gone or name in unused:
                        continue
                    if name == opf_path:
                        out.writestr(name, xml_to_utf8(new_opf))
                    elif name in (book.css_overrides or {}):
                        out.writestr(name, book.css_overrides[name])
                    elif name in texts:
                        out.writestr(name, xml_to_utf8(texts[name]))
                    elif name in turned:
                        out.writestr(name, turned[name])
                    elif name in images and (gray or trim or limit or name == cover_item):
                        data = z.read(name)
                        new = data
                        if name == cover_item and book.cover and convert.to_jpeg(data) != book.cover:
                            new = book.cover  # portada cambiada en la ventana
                        if trim and name != cover_item:
                            new = convert._trim(new)
                        if gray and name != cover_item:
                            new = convert._gray(new)
                        if limit:
                            new = convert._shrink(new, limit)
                        out.writestr(name, _same_format(new, data) if new is not data else data)
                    else:
                        info = z.getinfo(name)
                        if preview:  # sin volver a comprimir lo que no cambia: la mitad de lo que tardaba
                            info = copy.copy(info)
                            info.compress_type = zipfile.ZIP_STORED
                        out.writestr(info, z.read(name))
                for path, data in added.items():
                    done += 1
                    if progress:
                        progress(done, total)
                    out.writestr(path, xml_to_utf8(data) if isinstance(data, str) else data)
                if fonts and "META-INF/com.apple.ibooks.display-options.xml" not in names:
                    out.writestr("META-INF/com.apple.ibooks.display-options.xml", convert.APPLE_OPTIONS)
            convert.os.replace(tmp, out_path)
        except Exception:
            if convert.os.path.exists(tmp):
                convert.os.remove(tmp)
            raise


def _patch_opf(text, opf, opf_path, items, order, gone, file_order, new_items, cover, front, notes, book, lang):
    """content.opf con el spine en el orden de la lista y sin los archivos quitados, lo añadido en el manifiesto
    (cover: portada de la app, la primera; front: páginas de la app, tras la portada; notes: al final) y los datos
    del libro si cambiaron."""
    by_path = {path: ident for ident, (path, _, _) in items.items()}
    gone_ids = {by_path[p] for p in gone if p in by_path}
    # manifiesto
    # una pasada para todos: en la vista previa de una sección se quitan casi todos (era una por archivo)
    text = re.sub(r"\s*<(?:\w+:)?item\b[^>]*\bid=[\"']([^\"']+)[\"'][^>]*/>", lambda m: "" if m[1] in gone_ids else m[0], text)
    root_dir = posixpath.dirname(opf_path)
    man_match = re.search(r"</((\w+:)?manifest)>", text)
    pfx = man_match.group(2) if man_match and man_match.group(2) else ""
    lines = "".join(f'\n    <{pfx}item id="{ident}" href="{_rel(opf_path, path)}" media-type="{media}"/>'
                    for ident, path, media in new_items)
    if man_match and lines:
        text = text.replace(man_match.group(0), lines + f"\n  {man_match.group(0)}", 1)
    elif lines:
        text = text.replace("</manifest>", lines + "\n  </manifest>", 1)
    # spine: los archivos con secciones en el orden de la lista; los demás en su sitio
    refs = {m.group(1): m.group(0) for m in re.finditer(r"<(?:\w+:)?itemref\b[^>]*\bidref=[\"']([^\"']+)[\"'][^>]*/>", text)}
    moving = [by_path[p] for p in file_order if p in by_path and p not in gone]
    queue = iter(moving)
    new_order = []
    for ident in order:
        if ident in gone_ids:
            continue
        new_order.append(next(queue) if ident in moving else ident)
    by_new = {path: ident for ident, path, _ in new_items}
    ref = lambda path: f'<{pfx}itemref idref="{by_new[path]}"/>'
    body = [refs.get(i, f'<{pfx}itemref idref="{i}"/>') for i in new_order]
    body = ([ref(cover)] if cover else []) + body
    body = body[:1] + [ref(p) for p in front] + body[1:] + ([ref(notes)] if notes else [])
    if new_order != order or cover or front or notes:
        text = re.sub(r"(<(?:\w+:)?spine\b[^>]*>).*?(</(?:\w+:)?spine>)",
                      lambda m: m[1] + "\n    " + "\n    ".join(body) + "\n  " + m[2],
                      text, count=1, flags=re.S)
    # guía: sin referencias a archivos quitados
    gone_refs = {_rel(opf_path, path) for path in gone}
    text = re.sub(r"\s*<(?:\w+:)?reference\b[^>]*href=[\"']([^\"'#]*)(?:#[^\"']*)?[\"'][^>]*/>",
                  lambda m: "" if m[1] in gone_refs else m[0], text)
    # datos: si alguno cambió, los suyos se escriben de nuevo; lo demás (accesibilidad, Sigil…) se queda
    fresh = _book_meta(opf, book.origin)
    language = opf.find(f"{OPF_NS}metadata/{DC}language")
    old_lang = (language.text or "").strip() if language is not None else ""
    if all(getattr(book, f) == getattr(fresh, f) for f in META_FIELDS) and lang == old_lang:
        return text
    unique = opf.get("unique-identifier", "")
    meta_match = re.search(r"(<metadata\b[^>]*>)(.*?)(</metadata>)", text, re.S)
    inner = meta_match.group(2)
    managed_ids, kept = set(), []
    for m in METADATA_ITEM.finditer(inner):
        raw, tag = m.group(0), m.group(1)
        ident = _attr(raw.split(">", 1)[0], "id")
        if tag.startswith("dc:") and tag[3:] in MANAGED_DC and not (tag == "dc:identifier" and ident == unique):
            managed_ids.add(ident)
        elif tag == "dc:language" or (tag == "meta" and re.search(
                r"property=\"(?:belongs-to-collection|dcterms:modified|dcterms:alternative)\"|name=\"calibre:", raw)):
            managed_ids.add(ident)
    for m in METADATA_ITEM.finditer(inner):
        raw, tag = m.group(0), m.group(1)
        opening = raw.split(">", 1)[0]
        ident = _attr(opening, "id")
        refines = _attr(opening, "refines").lstrip("#")
        if ident and ident in managed_ids or (refines and refines in managed_ids):
            continue
        if tag == "dc:language" or (tag == "meta" and re.search(
                r"property=\"(?:belongs-to-collection|dcterms:modified|dcterms:alternative)\"|name=\"calibre:", raw)):
            continue
        if tag.startswith("dc:") and tag[3:] in MANAGED_DC and not (tag == "dc:identifier" and ident == unique):
            continue
        kept.append(raw)
    ours = ([f'<dc:title id="title">{html.escape(book.title)}</dc:title>', f"<dc:language>{html.escape(lang)}</dc:language>"]
            + convert._metadata(book)
            + [f'<meta property="dcterms:modified">{convert.datetime.now(convert.timezone.utc):%Y-%m-%dT%H:%M:%SZ}</meta>'])
    new_inner = "\n    " + "\n    ".join(kept + ours) + "\n  "
    return text[:meta_match.start(2)] + new_inner + text[meta_match.end(2):]
