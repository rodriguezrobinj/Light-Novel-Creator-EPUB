"""Líneas del editor <-> HTML de la hoja web: página, limpieza de lo que mete Chromium y fuentes del capítulo."""
import html
import json
import os
import posixpath
import re
import zipfile
from urllib.parse import quote

from lnc.motor import convert
from lnc.editor import editor

from .scripts import SHEET_CSS


def _element(line, objects, base, layout=None):
    """Línea del editor -> su elemento en la hoja. objects: {marca: (ruta en el zip, bytes)} de las ilustraciones;
    base: archivo de la página (para la ruta de sus imágenes)."""
    bare = line.strip()
    img_align, img_tok, img_pic = convert.split_image_token(bare)
    token = img_tok or img_pic or convert.TOKEN.fullmatch(bare) or convert.PICTURE.fullmatch(bare)
    if token:
        mark = html.escape(bare)
        obj = objects.get(bare) or objects.get(token[0])
        if obj and obj[0]:  # ilustración: su imagen
            src = quote(posixpath.relpath(obj[0], posixpath.dirname(base) or "."), safe="/")
            cls = f"lnc-obj img-{img_align}" if img_align else "lnc-obj"
            return (f'<figure class="{cls}" contenteditable="false" data-token="{mark}">'
                    f'<img src="{html.escape(src)}" alt=""/></figure>')
        text = obj[1].decode("utf-8", "replace") if obj else "* * *"
        return f'<p class="lnc-obj lnc-break" contenteditable="false" data-token="{mark}">{html.escape(text)}</p>'
    code = editor.to_code(line)
    return _cells(line, code, layout) if convert.TABLE_PREFIX.match(line) else code


_CELL_OPEN = re.compile(r'<span\b[^>]*\bclass="lnc-cell"[^>]*>', re.I)
_CELL_BAR = re.compile(r'<span\b[^>]*\bclass="lnc-bar"[^>]*>(.*?)</span>', re.I | re.S)
_CELL_COVERED = re.compile(r'<span\b[^>]*\bclass="lnc-covered"[^>]*>\s*</span>', re.I)


def _cells(line, code, layout=None):
    """Fila de tabla en la hoja web: cada celda en su caja (con su alineación) y la « | » escondida entre ellas, que
    clean devuelve a « | »."""
    opening, inner = re.fullmatch(r"(<p[^>]*>)(.*)</p>", code, re.S).groups()
    parts = convert.TABLE_CELL.split(inner)
    options = convert.table_options(convert.prefix_align(convert.split_prefix(line)[0]))[1]
    n = len(parts)
    letters, vletters = convert.cell_aligns(options, n), convert.cell_valigns(options, n)
    bgs = convert.cell_bgs(options, n)
    cborders = convert.cell_borders(options, n)
    t_opts = layout[2] if layout is not None else options
    t_style = next((o for o in t_opts if o in convert.TABLE_STYLES), "")
    t_css_parts = []
    if base_css := convert.table_css(t_opts, t_style):
        t_css_parts.append(base_css)
    t_colors = convert.table_colors(t_opts)
    b_style = {"borde-doble": "double", "borde-punteado": "dotted",
               "borde-discontinuo": "dashed"}.get(convert.table_border_style(t_opts), "")
    if "borde" in t_colors:
        t_css_parts.append(f"border-color: {t_colors['borde']}")
    if b_style:
        t_css_parts.append(f"border-style: {b_style}")
    if t_css_parts:
        opening = opening[:-1] + f' style="{"; ".join(t_css_parts)}">'
    if layout is None:
        indices, widths = range(n), convert.cell_widths(options, n)
        separators = [" | "] * (n - 1)
    else:
        placed, columns, table_options = layout
        opening = opening[:-1] + ' data-lnc-grid="true">'
        indices = [cell.index for cell in placed]
        widths = convert.cell_widths(table_options, n, placed=placed, columns=columns)
        separators = [m[0] for m in convert.TABLE_CELL.finditer(inner)]
        parts = convert.table_cells(inner)
    cells = []
    for i, width in zip(indices, widths):
        sizing = f"width: {width:g}%" if layout is not None else f"flex-grow: {width:g}" if width else ""
        if i is None:
            cells.append(f'<span class="lnc-covered" contenteditable="false" style="{sizing}"></span>')
            continue
        if i:
            cells.append(f'<span class="lnc-bar" contenteditable="false">{separators[i - 1]}</span>')
        letter, vletter, bg, cb = letters[i], vletters[i], bgs[i], cborders[i]
        cb_rules = []
        for side in convert.BORDER_SIDES:
            if side in cb:
                bw, bs, bc = convert.effective_cell_border(
                    t_opts, side, False, False, i == 0, i == n - 1, cb[side], t_colors, t_style
                )
                cb_rules.append(f"border-{side}: 0" if bw <= 0 or bs == "none" else f"border-{side}: {bw}px {bs} {bc}")
        rules = ([sizing] if sizing else []) + (
            [f"text-align: {convert.CELL_ALIGNS[letter]}"] if letter != "i" else []) + (
            [f"align-content: {'center' if vletter == 'm' else 'end'}"] if vletter != "a" else []) + (
            [f"background-color: {bg}"] if bg else []) + (
            [f"border-left-color: {t_colors['borde']}"] if i and "borde" in t_colors and "left" not in cb else []) + (
            [f"border-left-style: {b_style}"] if i and b_style and "left" not in cb else []) + cb_rules
        style = f' style="{"; ".join(rules)}"' if rules else ""
        cells.append(f'<span class="lnc-cell"{style}>{parts[i]}</span>')
    return opening + "".join(cells) + "</p>"


def _striped(element, r, head, options):
    """La fila r de una tabla «cebra» con su marca de fila par de cuerpo (como table_parts); lines_of la quita."""
    number = r if head else r + 1
    if "cebra" in options and number > 0 and number % 2 == 0:
        return element.replace("<p", '<p data-lnc-par="true"', 1)
    return element


def _elements(lines, objects, path):
    """Elementos de la hoja de las líneas; las filas de cada tabla juntas, para colocar sus celdas altas."""
    lines = list(lines)
    i = 0
    while i < len(lines):
        line = lines[i]
        if not convert.TABLE_PREFIX.match(line):
            if line.strip():
                yield _element(line, objects, path)
            i += 1
            continue
        end, rows, table_options, head0 = i, [], [], False
        while end < len(lines) and (prefix := convert.TABLE_PREFIX.match(lines[end])):
            head, options = convert.table_options(convert.prefix_align(prefix[0]))
            if (head or convert.TABLE_NEW in options) and end > i:
                break
            if end == i:
                table_options, head0 = options, head
            rows.append(convert.table_row(lines[end][prefix.end():], options))
            end += 1
        if any(any(h > 1 for h in heights) for _, _, heights in rows):
            cols, grid, occupied = convert.table_grid(rows)
            starts = {(r, cell.column): cell for r, placed in enumerate(grid) for cell in placed}
            for r, placed in enumerate(grid):
                covered = []
                for c in range(cols):
                    rr, start = occupied.get((r, c), (r, c))
                    if rr < r and start == c:
                        covered.append(starts[rr, c]._replace(index=None))
                slots = sorted(placed + covered, key=lambda cell: cell.column)
                yield _striped(_element(lines[i + r], objects, path, (slots, cols, table_options)), r, head0,
                               table_options)
        else:
            yield from (_striped(_element(line, objects, path), r, head0, table_options)
                        for r, line in enumerate(lines[i:end]))
        i = end


def page(lines, objects, head="", body_attrs="", path="hoja.xhtml", css=""):
    """XHTML de la hoja con las líneas; head: el <head> del archivo original (su CSS y sus fuentes) o el de la app."""
    body = "\n".join(_elements(lines, objects, path))
    head = head or '<head><meta charset="utf-8"/><title>Hoja</title></head>'
    head = _head_css(head, SHEET_CSS + css)
    return ('<?xml version="1.0" encoding="utf-8"?>\n<!DOCTYPE html>\n<html xmlns="http://www.w3.org/1999/xhtml" '
            'xmlns:epub="http://www.idpf.org/2007/ops">\n' + head +
            f'\n<body{body_attrs}>\n<div id="lnc-sheet" contenteditable="true" spellcheck="false">\n{body}\n</div>\n'
            '</body>\n</html>\n')


INLINE_JUNK = (
    (re.compile(r'\sxmlns(?::\w+)?="[^"]*"'), ""),  # Chromium lo repite en cada elemento al serializar XHTML
    (re.compile(r"<(/?)strike\b", re.I), r"<\1s"),
    (re.compile(r"<font\b[^>]*>|</font>", re.I), ""),
    (re.compile(r'\sstyle=""'), ""),
    (re.compile(r"<(p|div|h[1-6]|li|blockquote)\b[^>]*>|</(p|div|h[1-6]|li|blockquote)>", re.I), ""),
)
_SPAN_TAG = re.compile(r"<(/?)span(\b[^>]*)>", re.I)
_HEAD_PART = re.compile(r"""<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>|"""
                        r"""<(/?)([a-z][\w:.-]*)(?=[\s/>])(?:[^<>"']|"[^"]*"|'[^']*')*>""", re.S | re.I)
_HTTP_EQUIV = re.compile(r""""[^"]*"|'[^']*'|\s(http-equiv)(?=[\s=/>])""", re.I)
_EVENT_ATTR = re.compile(r'\s+on[a-z]+\s*=\s*(?:"[^"]*"|\'[^\']*\'|[^\s>]+)', re.I)
_ZIP_CACHE = (None, None)  # ((ruta, mtime_ns, tamaño), {nombre: bytes}): evita releer el zip entero por capítulo


def _unwrap_plain_spans(text):
    """Quita solo <span> sin atributos respetando el anidamiento, sin cruzar etiquetas con <span ...> interiores."""
    out, stack, pos = [], [], 0
    for m in _SPAN_TAG.finditer(text):
        out.append(text[pos:m.start()])
        pos = m.end()
        if not m[1]:
            attrs = m[2].rstrip()
            plain = not attrs.removesuffix("/").strip()
            if not attrs.endswith("/"):  # un span vacío autocerrado no consume el cierre de su padre
                stack.append(plain)
            if not plain:
                out.append(m[0])
        elif stack:
            if not stack.pop():
                out.append(m[0])
        else:
            out.append(m[0])
    out.append(text[pos:])
    return "".join(out)


MONO_FONT = "lnc-mono"  # letra falsa de lnc.mono(): Chromium quita un <code> insertado, pero sí deshace fontName


def _mono_spans(text):
    """<span style="font-family: lnc-mono"> de lnc.mono() -> <code> (con el resto del estilo en su <span>)."""
    out, stack, pos = [], [], 0
    for m in _SPAN_TAG.finditer(text):
        out.append(text[pos:m.start()])
        pos = m.end()
        if not m[1]:
            style = re.search(r'\sstyle="([^"]*)"', m[2])
            decls = _style_decls(html.unescape(style[1])) if style else {}
            mono = decls.get("font-family", "").strip("\"' ") == MONO_FONT
            if mono:
                decls.pop("font-family")
                rest = style_attr("; ".join(f"{k}: {v}" for k, v in decls.items()))
                attrs = m[2].replace(style[0], f' style="{html.escape(rest)}"' if rest else "")
                wrapped = attrs.strip() not in ("", "/")
                out.append((f"<span{attrs}>" if wrapped else "") + "<code>")
                stack.append("</code></span>" if wrapped else "</code>")
            else:
                out.append(m[0])
                if not m[2].rstrip().endswith("/"):
                    stack.append(None)
        else:
            close = stack.pop() if stack else None
            out.append(close or m[0])
    out.append(text[pos:])
    return "".join(out)


def _sheet_head(text):
    """Recorta los elementos activos sin reescribir el CSS, los comentarios ni el CDATA."""
    out, at, raw, void = [], None, "", ""
    for part in _HEAD_PART.finditer(text):
        closing, tag = part.groups()
        if tag is None:
            continue
        tag = tag.lower()
        if at is None:
            if not closing and tag == "head":
                at = part.start()
            elif not closing and tag == "body":
                break
        elif raw:
            if closing and tag == raw:
                if raw == "script":
                    at = part.end()
                raw = ""
        elif closing and tag == "head":
            return "".join(out) + text[at:part.end()]
        elif closing and tag == void:
            out.append(text[at:part.start()])
            at, void = part.end(), ""
        elif not closing:
            empty = part[0].endswith("/>")
            void = ""
            if tag == "script" or tag == "base" or (
                tag == "meta" and any(m[1] for m in _HTTP_EQUIV.finditer(part[0]))
            ):
                out.append(text[at:part.start()])
                at = part.end()
                if tag != "script" and not empty:
                    void = tag  # XHTML también admite un cierre explícito para estas etiquetas.
            if tag in ("style", "script") and not empty:
                raw = tag
    return ""


def _head_css(head, css):
    # Solo el cierre real, aunque el mismo texto aparezca dentro de un estilo.
    return re.sub(r"</head\s*>\s*\Z", lambda m: f"<style>{css}</style>{m[0]}", head, flags=re.I)


def _zip_files(origin):
    """Archivos del EPUB original cacheados por (ruta, mtime_ns, tamaño) para un único EPUB."""
    global _ZIP_CACHE
    st = os.stat(origin)
    key = (str(origin), st.st_mtime_ns, st.st_size)
    if _ZIP_CACHE[0] != key:
        with zipfile.ZipFile(origin) as z:
            _ZIP_CACHE = (key, {name: z.read(name) for name in z.namelist() if not name.endswith("/")})
    return dict(_ZIP_CACHE[1])


def _style_decls(value):
    """Declaraciones normalizadas de un atributo style: {clave: valor}, sin caret-color y con 0px como 0."""
    decls = {}
    for part in (value or "").split(";"):
        key, _, val = part.partition(":")
        key, val = key.strip().lower(), " ".join(val.split())
        if key and val and key != "caret-color":
            decls[key] = re.sub(r"(?<![\d.])0px\b", "0", val)
    return decls


def style_attr(value):
    """Un atributo style como lo escribe la app: «k: v; k: v», sin «;» final, 0px como 0 y sin lo que pone la
    propia hoja (caret-color)."""
    return "; ".join(f"{k}: {v}" for k, v in _style_decls(value).items())


def clean_table(inner):
    """HTML interior de una <table> preservada desde Chromium -> XHTML limpio en una sola línea."""
    inner = re.sub(r"\s*\r?\n\s*", " ", inner)
    inner = re.sub(r'\sxmlns(?::\w+)?="[^"]*"', "", inner)
    inner = re.sub(r'\sstyle="([^"]*)"', lambda m: f' style="{style_attr(html.unescape(m[1]))}"', inner)
    inner = re.sub(r'\sstyle=""', "", inner)
    inner = re.sub(r"<(/?)strike\b", r"<\1s", inner, flags=re.I)
    inner = re.sub(r"<font\b[^>]*>|</font>", "", inner, flags=re.I)
    inner = _unwrap_plain_spans(_mono_spans(inner) if MONO_FONT in inner else inner)
    inner = re.sub(r"(?<![^\s>])\xa0|\xa0(?![^\s<])", " ", inner.replace("&nbsp;", "\xa0"))
    inner = re.sub(r"<(br|hr|col)\b([^<>]*?)/?>", lambda m: f"<{m[1].lower()}{m[2].rstrip()}/>", inner, flags=re.I)
    return inner.strip()


def clean(inner):
    """HTML de un párrafo tal como lo deja Chromium -> como lo escribiría la app."""
    if "lnc-cell" in inner or "lnc-bar" in inner or "lnc-covered" in inner:
        inner = _CELL_OPEN.sub("<span>", _CELL_BAR.sub(r"\1", _CELL_COVERED.sub("", inner)))
    inner = re.sub(r"\s*\r?\n\s*", " ", inner)  # un salto literal dentro de un párrafo rompía editor.from_code
    inner = re.sub(r'\sstyle="([^"]*)"', lambda m: f' style="{style_attr(html.unescape(m[1]))}"', inner)
    for pattern, new in INLINE_JUNK:
        inner = pattern.sub(new, inner)
    inner = _unwrap_plain_spans(_mono_spans(inner) if MONO_FONT in inner else inner)
    # Chromium pone espacios duros para que se vean dos espacios seguidos o uno junto a una etiqueta o al borde: esos
    # vuelven a ser espacios. Uno entre dos letras es del texto («Capítulo 1», «100 %» sin partir) y se queda
    inner = re.sub(r"(?<![^\s>])\xa0|\xa0(?![^\s<])", " ", inner.replace("&nbsp;", "\xa0"))
    inner = re.sub(r"<br\s*/?>\s*$", "", inner)  # el <br> que Chromium deja al final de un párrafo vacío
    return re.sub(r"<br\s*/?\s*>", "<br/>", inner)


QT_ONLY = {editor.LINE_BREAK, editor.VOID_CHAR, "￼"}  # en el texto de la hoja de Qt, no en el de Chromium


def positions(web, qt):
    """[posición en el texto qt de un párrafo de la hoja de Qt de cada posición 0..len(web) del mismo párrafo en la
    web]. La hoja de Qt tiene de más los saltos de línea (<br/>), las etiquetas vacías y los objetos; un espacio
    duro y uno normal valen igual. Lo que no casa se salta: un párrafo distinto da posiciones aproximadas."""
    out, j = [], 0
    for ch in web:
        while j < len(qt) and qt[j] in QT_ONLY and qt[j] != ch:
            j += 1
        out.append(j)
        if j < len(qt) and (qt[j] == ch or qt[j].isspace() and ch.isspace()):
            j += 1
    out.append(j)
    return out


def web_position(table, pos):
    """Al revés que positions: la posición en la web de la posición pos de la hoja de Qt."""
    return next((k for k, at in enumerate(table) if at >= pos), len(table) - 1)


def _normalize_block_align(tag, values, kept_openings):
    """Traduce el text-align que pone Chromium (justifyCenter/Right/Left/Full) a las clases/marcas de la hoja Qt
    (<center>, <derecha>, <marco centro>…) y quita style="text-align: left" redundantes."""
    decls = _style_decls(values.get("style", ""))
    legacy = values.pop("align", "").strip().lower() if tag in ("p", "div", "blockquote") else ""
    align = decls.get("text-align", "").lower().removesuffix("!important").strip()
    if not align and legacy in ("left", "center", "right", "justify"):
        align = legacy
    if not align:
        return values
    raw_attrs = "".join(f' {k}="{html.escape(v)}"' for k, v in values.items() if k != "style" or v)
    if f"<{tag}{raw_attrs}>" in kept_openings:
        return values
    classes = values.get("class", "").split()
    other_attrs = {k for k in values if k not in ("class", "style")}
    framed = bool(classes) and classes[0] == "marco"
    # los colores de un recuadro (editor.FRAME_CSS_PROPS) salen de sus clases: no hacen del párrafo uno del libro
    other_styles = set(decls) - {"text-align"} - (editor.FRAME_CSS_PROPS if framed else set())
    # Párrafo simple o con clase propia de alineación/recuadro: como editor.Sheet (sin style suelto en el EPUB)
    if tag == "p" and not other_attrs and not other_styles:
        if not classes or classes in (["center"], ["right"]):
            if align in ("center", "right"):
                values["class"] = align
                decls.pop("text-align", None)
            elif align in ("left", "start"):
                values.pop("class", None)
                decls.pop("text-align", None)
            elif align == "justify":
                values.pop("class", None)
                decls["text-align"] = "justify"
            values["style"] = "; ".join(f"{k}: {v}" for k, v in decls.items())
            return values
        if framed and all(c in editor.FRAME_WORDS or convert.FRAME_COLOR.fullmatch(c) for c in classes[1:]):
            kind = next((c for c in classes[1:] if c in convert.BOX_KINDS), "")
            border = convert.frame_style(classes[1:])

            def frame_classes(side=""):
                return " ".join(c for c in ("marco", kind, side, border) if c)

            if align in ("center", "right"):
                values["class"] = frame_classes(align)
                decls.pop("text-align", None)
            elif align in ("left", "start"):
                values["class"] = frame_classes()
                decls.pop("text-align", None)
            elif align == "justify":
                values["class"] = frame_classes()
                decls["text-align"] = "justify"
            values["style"] = "; ".join(f"{k}: {v}" for k, v in decls.items())
            return values
    # Párrafo con clase/atributos del libro: conserva center/right/justify; quita left si la clase no alinea distinto
    if align in ("left", "start"):
        without = {k: v for k, v in decls.items() if k != "text-align"}
        test_vals = dict(values)
        test_vals["style"] = "; ".join(f"{k}: {v}" for k, v in without.items())
        test_attrs = "".join(f' {k}="{html.escape(v)}"' for k, v in test_vals.items() if k != "style" or v)
        if editor.paragraph_look(f"<{tag}{test_attrs}>")[1].get("align", "") in ("", "left", "start"):
            decls.pop("text-align", None)
    elif legacy and "text-align" not in decls:
        decls["text-align"] = align
    values["style"] = "; ".join(f"{k}: {v}" for k, v in decls.items())
    return values


def lines_of(dumped, known=()):
    """lnc.dump() (JSON) -> texto para la hoja de Qt (como editor.dump), con las ilustraciones como sus marcas."""
    known = list(known)
    kept_openings = {m[0] for old in known if (m := convert.OPENING.match(old))}
    code = []
    for item in json.loads(dumped):
        if item.get("token"):
            code.append(f"<!-- {item['token']} -->")
            continue
        values = {k: (style_attr(v) if k == "style" else v) for k, v in item["attrs"].items()
                  if k not in ("contenteditable", "spellcheck", "data-token") and not k.startswith("data-lnc")}
        values = _normalize_block_align(item["tag"], values, kept_openings)
        attrs = "".join(f' {k}="{html.escape(v)}"' for k, v in values.items() if k != "style" or v)
        if item["tag"] == "hr":  # <hr/> no tiene innerHTML: sin esto se borraba al editar la hoja web
            code.append(f"<hr{attrs}/>")
            continue
        inner = (clean_table(item["html"]) if item["tag"] == "table" else clean(item["html"])).strip()
        if inner or (item["tag"] == "p" and "tabla" in values.get("class", "").split()):
            code.append(f"<{item['tag']}{attrs}>{inner}</{item['tag']}>")
    return editor.from_code("\n".join(code), known)


def text_file(blocks):
    """Archivo del EPUB con más párrafos de blocks: el del texto del capítulo, no su portadilla de página fija (con
    su hoja de estilo, que en los libros de Kadokawa pone la letra a 0)."""
    import collections
    count = collections.Counter(b.src[0] for b in blocks if b.src and b.kind == "p")
    return count.most_common(1)[0][0] if count else next((b.src[0] for b in blocks if b.src), None)


def sources(book, start, end, lines, pictures, horizontal=False):
    """Lo que la hoja web necesita para dibujar el capítulo start..end del libro: (archivos del zip, ruta de la
    página, su <head>, atributos de su <body>). Con un EPUB de entrada, los del original (su CSS, sus fuentes, sus
    imágenes) y la página en el sitio de su archivo; si no, la hoja de estilo de la app."""
    files, objects = {}, {}
    origin = book.origin
    first = text_file(book.blocks[start:end]) if origin else None
    head, body_attrs = "", ""
    if origin and first:
        files = _zip_files(origin)
        for name, css_text in (book.css_overrides or {}).items():
            files[name] = css_text.encode("utf-8")
        text = files.get(first, b"").decode("utf-8", "replace")
        # lo que el editor escribe con clases propias (versalitas, recuadro): al EPUB van con él (faithful)
        head = _head_css(_sheet_head(text), convert.MARKUP_CSS)
        b = re.search(r"<body\b([^>]*)>", text, re.I)
        body_attrs = _EVENT_ATTR.sub("", b[1]) if b else ""
        path = first
    else:
        extra = (book.css_overrides or {}).get("OEBPS/style.css", "")
        files["lnc/estilo.css"] = (convert.BASE_CSS + convert.STYLES["Clásico"] + extra).encode("utf-8")
        head = ('<head><meta charset="utf-8"/><title>Hoja</title>'
                '<link rel="stylesheet" type="text/css" href="estilo.css"/></head>')
        path = "lnc/hoja.xhtml"
    folder = posixpath.dirname(path)
    for line in lines:
        bare = line.strip()
        _, img_tok, img_pic = convert.split_image_token(bare)
        token = img_tok or convert.TOKEN.fullmatch(bare)
        pic = img_pic or convert.PICTURE.fullmatch(bare)
        if token and token[1] == "Ilustración" and 0 <= int(token[2]) < len(book.blocks) and book.blocks[int(token[2])].image:
            data = book.blocks[int(token[2])].image
            name = posixpath.join(folder, f"lnc-obj/{token[2]}.{'png' if data[:4] == b'\x89PNG' else 'jpg'}")
            files[name] = data
            objects[bare] = objects[token[0]] = (name, data)
        elif token and 0 <= int(token[2]) < len(book.blocks) and book.blocks[int(token[2])].image:
            # separador dibujado: su imagen (girada, si el libro vertical se lee en horizontal)
            data = book.blocks[int(token[2])].image
            if horizontal and book.vertical:
                from lnc.motor import faithful
                data = faithful._turned(data) or data
            name = posixpath.join(folder, f"lnc-obj/{token[2]}.{'png' if data[:4] == b'\x89PNG' else 'jpg'}")
            files[name] = data
            objects[bare] = objects[token[0]] = (name, data)
        elif token:  # separador: su texto
            blockhtml = book.blocks[int(token[2])].html if 0 <= int(token[2]) < len(book.blocks) else ""
            objects[bare] = objects[token[0]] = (None, (convert.TAGS.sub("", html.unescape(blockhtml)).strip() or "* * *").encode())
        elif pic and (bare in pictures or pic[0] in pictures):
            data = pictures.get(bare) or pictures[pic[0]]
            name = posixpath.join(folder, f"lnc-obj/{pic[2]}")
            files[name] = data
            objects[bare] = objects[pic[0]] = (name, data)
    return files, objects, path, head, body_attrs
