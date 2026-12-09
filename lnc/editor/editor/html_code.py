"""Conversión, presentación y validación del código HTML."""

import re
from collections import deque

from lnc.motor import convert

from .document import align_of, validate_line
from .formats import VOID_TAGS


# ------------------------------------------------------------------ vista de código
# Cada línea del editor como el elemento que será en el libro, uno por línea; las alineaciones de la app con sus
# clases (las de convert.BASE_CSS) y las ilustraciones como comentario, que se mueven o se borran pero no se escriben
CODE_CLASSES = {"center": '<p class="center">', "right": '<p class="right">',
                "table": '<p class="tabla">', "table-head": '<p class="tabla cabecera">'} | {
    f"list-{style}": f'<li class="lista-{style}">' for style in convert.LIST_STYLES} | {
    convert.frame_align(side, kind, border):
        f'<p class="marco{"".join(" " + c for c in (kind, side, border) if c)}">'
    for kind in ("", *convert.BOX_KINDS)
    for side in ("", "center", "right")
    for border in ("", *convert.FRAME_BORDERS)}
# <p class="marco …"> con sus colores: las clases mandan (fondo-1a2b3c) y el style, que solo los pinta, se rehace
FRAME_OPENING = re.compile(r'<p class="marco((?: [\w-]+)*)"(?: style="([^"<>]*)")?>')
FRAME_WORDS = {*convert.BOX_KINDS, *convert.FRAME_BORDERS, convert.NO_GLOW, "center", "right"}
FRAME_CSS_PROPS = {"background-color", "border-color", "color", "box-shadow", "text-shadow"}  # los de convert.frame_css
TABLE_OPENING = re.compile(r'<p class="tabla((?: [\w-]+)*)"(?: style="([^"<>]*)")?>')
TABLE_CSS_PROPS = FRAME_CSS_PROPS | {"width", "margin", "border-style"}
CODE_LINE = re.compile(r'<(p|h[1-6]|li|div|blockquote|dd|dt|pre|table)((?:\s+[\w:.-]+="[^"<>]*")*)\s*>(.*)</\1>', re.S)
CODE_TOKEN = re.compile(r"<!--\s*((?:<(?:izquierda|derecha|justificado|center)>)?\[[^\]]+\])\s*-->")  # como las escribía antes (y la hoja web): se siguen leyendo
_IMG_ALIGN_ATTR = re.compile(r'\bclass="img-(left|right|justify)"')
# Ilustraciones, imágenes nuevas y separadores en el código, como etiquetas: <img> y <hr> (antes un comentario, que
# parecía texto). Su archivo no es el del EPUB: el nombre lleva el número del bloque, para volver a su marca
CODE_OBJECT = re.compile(r'<img(?:\s+class="img-(?:left|right|justify)")?\s+src="(?:ilustracion-(\d+)\.jpg|([0-9a-f]{16}\.jpg))"[^<>]*?/?>'
                         r'|<hr\s+class="separador"\s+id="separador-(\d+)"\s*/?>'
                         r'|<img\s+class="separador"\s+src="([0-9a-f]{16}\.jpg)"[^<>]*?/?>')
# etiqueta empezada y sin su «>»; también «<» o «</» solos al final, la primera letra de «<hr>»
HALF_TAG = re.compile(r"</?(?:[A-Za-z][\w:.-]*(?:\s[^<>]*)?)?(?=<|$)")


def code_opening(align):
    """Etiqueta de apertura de una línea con esa alineación en «Código HTML»; una tabla, con sus opciones de clase."""
    if align.startswith("table"):
        head, options = convert.table_options(align)
        return '<p class="tabla' + " cabecera" * head + "".join(" " + o for o in options) + '">'
    if align.startswith("frame") and align not in CODE_CLASSES:
        side = align.partition(":")[0].removeprefix("frame").lstrip("-")
        style = convert.box_border(align)
        classes = "".join(" " + c for c in (convert.box_kind(align), side, style) if c)
        colors = convert.frame_css(style, convert.box_kind(align))
        return f'<p class="marco{classes}"' + (f' style="{colors}"' if colors else "") + ">"
    return CODE_CLASSES.get(align, "<p>")


def code_align(opening):
    """Alineación de una etiqueta de apertura de «Código HTML», al revés que code_opening; "" si no es de una."""
    if m := TABLE_OPENING.fullmatch(opening):
        props = {d.partition(":")[0].strip().lower() for d in (m[2] or "").split(";") if d.strip()}
        if props <= TABLE_CSS_PROPS:
            return convert.prefix_align(f"<tabla{m[1]}>")
    if (m := FRAME_OPENING.fullmatch(opening)) and all(w in FRAME_WORDS or convert.FRAME_COLOR.fullmatch(w)
                                                       for w in m[1].split()):
        props = {d.partition(":")[0].strip().lower() for d in (m[2] or "").split(";") if d.strip()}
        if props <= FRAME_CSS_PROPS:  # otro estilo en línea: es del libro, se queda como etiqueta
            words = m[1].split()
            side = "center" if "center" in words else "right" if "right" in words else ""
            return convert.frame_align(side, next((w for w in words if w in convert.BOX_KINDS), ""),
                                       convert.frame_style(words))
    return next((a for a, o in CODE_CLASSES.items() if o == opening), "")


def code_object(token):
    """[Ilustración N], [Imagen nombre] o [Separador N] -> su etiqueta en «Código HTML» (CODE_OBJECT)."""
    img_align, img_tok, img_pic = convert.split_image_token(token)
    cls = f' class="img-{img_align}"' if img_align else ""
    if m := (img_pic or convert.PICTURE.fullmatch(token)):
        return f'<img class="separador" src="{m[2]}" alt="* * *"/>' if m[1] == "Separador" else f'<img{cls} src="{m[2]}" alt=""/>'
    m = img_tok or convert.TOKEN.fullmatch(token)
    if m[1] == "Separador":
        return f'<hr class="separador" id="separador-{m[2]}"/>'
    return f'<img{cls} src="ilustracion-{m[2]}.jpg" alt=""/>'


def to_code(text):
    """Texto de la hoja (dump) -> su HTML, un elemento por línea."""
    out = []
    for line in (line for line in text.split("\n\n") if line.strip()):
        bare = line.strip()
        if convert.object_match(bare):
            out.append(code_object(bare))
            continue
        if convert.RULE_LINE.fullmatch(bare):  # una raya <hr>: tal cual
            out.append(bare)
            continue
        prefix, rest = convert.split_prefix(line)
        if convert.is_raw_table(line):
            inner = convert._inline_table(rest.strip())
        else:
            inner = convert._inline(rest if prefix.startswith(("<pre>", "<pre ")) else rest.strip())
        if convert.OPENING.match(prefix):
            opening = prefix
        elif prefix == "# ":
            opening = "<h1>"
        else:
            opening = code_opening(align_of(line))
        out.append(f"{opening}{inner}</{convert.OPENING.match(opening)[1]}>")
    return "\n".join(out)


def from_code(code, known=()):
    """HTML de la vista de código -> texto para la hoja (como dump), sin comentarios. ValueError con la línea que
    no se entiende o que deja una etiqueta sin cerrar. known: las líneas de la hoja de ahora; una
    línea de código que es la de una de ellas vuelve a ser esa tal cual. <p class="center"> es tanto el párrafo
    centrado de la app («<center>») como el elemento de un EPUB: al tocar otra línea del código, el del EPUB salía
    cambiado (y perdía su elemento)."""
    incoming = [(n, line) for n, raw in enumerate(_without_comments(code).split("\n"), 1)
                if (line := convert.double_quoted(raw).strip())]
    known = list(known)
    kept = {m[0] for old in known if (m := convert.OPENING.match(old))}
    originals = _match_originals([line for _, line in incoming], known)
    lines = []
    for i, (n, line) in enumerate(incoming):
        if i in originals:
            lines.append(originals[i])
        else:
            try:
                lines.append(_read_line(line, kept))
            except ValueError as e:
                raise ValueError(f"Línea {n}: {e}") from None
    return "\n\n".join(lines)


def _match_originals(incoming, known):
    """Asocia primero las líneas intactas en su sitio; luego las movidas y las copias."""
    previous = [(code, line) for line in known if (code := to_code(line))]
    matched = {}
    start, old_end, end = 0, len(previous), len(incoming)
    while start < min(old_end, end) and previous[start][0] == incoming[start]:
        matched[start] = previous[start][1]
        start += 1
    while old_end > start and end > start and previous[old_end - 1][0] == incoming[end - 1]:
        old_end -= 1
        end -= 1
        matched[end] = previous[old_end][1]
    unused, copies = {}, dict(previous)
    for i in range(start, old_end):
        code, line = previous[i]
        if old_end == end and code == incoming[i]:
            matched[i] = line
        else:
            unused.setdefault(code, deque()).append(line)
    for i in range(start, end):
        if i not in matched and (code := incoming[i]) in copies:
            remaining = unused.get(code)
            matched[i] = remaining.popleft() if remaining else copies[code]
    return matched


def _read_line(line, kept=()):
    """Convierte y comprueba una línea nueva antes de entregarla a la hoja."""
    if token := CODE_TOKEN.fullmatch(line):
        return token[1]
    if thing := CODE_OBJECT.fullmatch(line):
        align_m = _IMG_ALIGN_ATTR.search(line) if (thing[1] or thing[2]) else None
        prefix = convert.IMAGE_ALIGNS.get(align_m[1], "") if align_m else ""
        return (f"{prefix}[Ilustración {thing[1]}]" if thing[1] else f"{prefix}[Imagen {thing[2]}]" if thing[2]
                else f"[Separador {thing[3]}]" if thing[3] else f"[Separador {thing[4]}]")
    if convert.RULE_LINE.fullmatch(line):
        return re.sub(r"\s*/?>$", "/>", line)
    if "<!--" in line:  # los cerrados ya se quitaron: este se comería en silencio lo que sigue
        raise ValueError("a un comentario «<!--» le falta el «-->» que lo cierra")
    if half := HALF_TAG.search(line):
        raise ValueError(f"a «{half[0][:20]}» le falta el «>» que la cierra")
    m = CODE_LINE.fullmatch(line)
    if not m:
        if convert.OPENING.match(line):
            raise ValueError(f"el párrafo no se cierra en la misma línea: {line[:60]}")
        m = CODE_LINE.fullmatch(f"<p>{line}</p>")
    tag, attrs, inner = m[1], m[2] or "", m[3]
    if not convert._balanced(inner):
        raise ValueError(f"una etiqueta no se cierra o se cierra fuera de orden: {line[:60]}")
    text = convert.line_unescape(convert.NOTE.sub(r"[Nota: \1]", inner).replace(convert.SC_OPEN, "<sc>")
                                 .replace(convert.SC_CLOSE, "</sc>"))
    opening = f"<{tag}{attrs}>"
    prefix = (opening if opening in kept else "" if opening == "<p>" else "# " if opening == "<h1>" else
              convert.align_prefix(code_align(opening)) or opening)
    if tag != "pre":
        text = text.strip()
    result = prefix + (convert.HASH + text[1:] if not prefix and text.startswith("# ") else text)
    validate_line(result)
    return result


# «Código HTML» como un editor de código: sangría por nivel y, dentro de una línea, cada etiqueta que solo lleva
# otras etiquetas en sus sub-líneas (U+2028). Es presentación: clean() las quita y deja la línea como era
SUB_LINE = " "
MARKUP_TOKEN = re.compile(r'''<!--.*?(?:-->|$)|<\?.*?(?:\?>|$)|<![^>]*>|</?[A-Za-z](?:"[^"]*"|'[^']*'|[^<>"'])*>|[^<]+|<''', re.S)
HTML_COMMENT = re.compile(r"<!--.*?-->", re.S)


INDENT = " " * 6  # un nivel de sangría: unos 20 px (con dos espacios apenas se veía)


def _tag_kind(token):
    """«open», «close» o None (texto, comentario, declaración o etiqueta que se cierra sola) y su nombre."""
    m = re.match(r"<(/?)([A-Za-z][\w:.-]*)", token)
    if not m or token.startswith(("<!", "<?")):
        return None, ""
    name = m[2].lower()
    if token.endswith("/>") or name in VOID_TAGS:
        return None, name
    return ("close" if m[1] else "open"), name


def _without_comments(code):
    """Conserva los números de línea y las antiguas marcas de ilustraciones al omitir comentarios."""
    if "<!--" not in code:
        return code

    def omit(match):
        comment = match[0]
        if CODE_TOKEN.fullmatch(comment):
            start = code.rfind("\n", 0, match.start()) + 1
            end = code.find("\n", match.end())
            if not code[start:match.start()].strip() and not code[match.end():None if end < 0 else end].strip():
                return comment
        return "\n" * comment.count("\n")

    return HTML_COMMENT.sub(omit, code)


def clean(text):
    """Línea del código sin sus sub-líneas: como se escribió."""
    return re.sub(SUB_LINE + " *", "", text)


def pretty_line(line):
    """La línea con cada etiqueta que solo contiene etiquetas partida en sub-líneas sangradas; los espacios de
    entre ellas se quedan (al final de la sub-línea de antes): clean() devuelve la línea igual. Con texto suelto
    (un párrafo con cursivas) va entera, como en VS Code."""
    root, stack = [], []
    for m in MARKUP_TOKEN.finditer(line):
        token = m[0]
        kind, name = _tag_kind(token)
        if kind == "close" and any(n["name"] == name for n in stack):
            while stack:
                node = stack.pop()
                if node["name"] == name:
                    node["close"] = token
                    break
            continue
        children = stack[-1]["kids"] if stack else root
        if kind == "open":
            node = {"name": name, "open": token, "kids": [], "close": ""}
            children.append(node)
            stack.append(node)
        else:
            children.append(token)

    def raw(node):
        return node if isinstance(node, str) else node["open"] + "".join(map(raw, node["kids"])) + node["close"]

    def texty(nodes):
        return any(isinstance(n, str) and not n.startswith("<") and n.strip() for n in nodes)

    def render(nodes, depth, out):
        for n in nodes:
            if isinstance(n, str) and not n.strip():
                if out:
                    out[-1][1] += n  # espacio de entre etiquetas: se conserva
                continue
            if isinstance(n, str) or not n["kids"] or texty(n["kids"]):
                out.append([depth, raw(n)])
                continue
            out.append([depth, n["open"]])
            render(n["kids"], depth + 1, out)
            if n["close"]:
                out.append([depth, n["close"]])

    if texty(root):
        return line
    out = []
    render(root, 0, out)
    if not out:
        return line
    pretty = (SUB_LINE).join(INDENT * depth + text if k else text for k, (depth, text) in enumerate(out))
    return pretty if clean(pretty) == line else line  # nunca cambia lo escrito


def line_depths(lines):
    """Nivel de sangría de cada línea: las etiquetas abiertas antes de ella (una que empieza cerrando, uno menos)."""
    depths, open_ = [], 0
    for line in lines:
        low = level = open_
        for m in MARKUP_TOKEN.finditer(line):
            kind, _ = _tag_kind(m[0])
            level += {"open": 1, "close": -1}.get(kind, 0)
            low = min(low, level)
        depths.append(max(0, low))
        open_ = max(0, level)
    return depths


def page_code(shell, body):
    """El código de la página entera: lo de antes del texto (shell[1]), el texto (body) y lo de después."""
    if not shell:
        return body
    head = [line for line in shell[1].rstrip().split("\n")]
    foot = [line for line in shell[2].strip().split("\n") if line.strip()]
    return "\n".join([line.strip() for line in head] + ([body] if body else []) + [line.strip() for line in foot])


def _content_line(line):
    """¿Una línea del texto del capítulo? (las de to_code: un párrafo o título con algo dentro, una marca, una raya
    o texto suelto). Un ancla vacía o un <div> sin nada de la cabecera de un EPUB no lo es."""
    m = CODE_LINE.fullmatch(line)
    return bool(m and m[3].strip() or CODE_TOKEN.fullmatch(line) or CODE_OBJECT.fullmatch(line)
                or convert.RULE_LINE.fullmatch(line)
                or (line and not line.startswith("<")))


def split_page(lines):
    """(h, f) de las líneas de la página: cabecera lines[:h] (hasta <body> y lo que envuelve el texto), texto
    lines[h:f] y pie lines[f:] (desde la primera que cierra un envoltorio). Sin <body>: (0, len), todo es texto."""
    body = next((n for n, line in enumerate(lines) if re.search(r"<body\b", line)), None)
    if body is None:
        return 0, len(lines)
    h = body + 1
    while h < len(lines) and lines[h].strip() and not _content_line(lines[h].strip()):  # una línea vacía: del texto
        h += 1
    f = h
    while f < len(lines):
        net = sum({"open": 1, "close": -1}.get(_tag_kind(m[0])[0], 0) for m in MARKUP_TOKEN.finditer(lines[f]))
        if net < 0:
            break
        f += 1
    return h, f


XML_ERRORS = {"mismatched tag": "una etiqueta se cierra con otro nombre o queda alguna sin cerrar antes",
              "not well-formed (invalid token)": "hay un carácter o una etiqueta mal escrita",
              "unbound prefix": "un prefijo (como epub:) sin su xmlns en <html>",
              "junk after document element": "hay algo después de </html>",
              "no element found": "falta cerrar alguna etiqueta",
              "undefined entity": "una entidad (&…;) que XHTML no conoce: usa el carácter o &#número;",
              "duplicate attribute": "un atributo repetido en la misma etiqueta",
              "unclosed token": "una etiqueta o un comentario sin cerrar",
              "syntax error": "hay un error de sintaxis"}


def check_shell(head, foot, f):
    """Error de la cabecera editada («Línea N: …») o "": XML bien formado, con <html>, <head> con <title> y <body>,
    y dentro de <body> solo lo que envuelve el texto. head y foot: sus líneas; f: la línea del código donde empieza
    el pie. Así lo escrito a mano no rompe el capítulo en el EPUB."""
    import xml.etree.ElementTree as ET
    doc = "\n".join(head) + "\n<lnc-texto/>\n" + "\n".join(foot)
    try:
        root = ET.fromstring(doc.encode("utf-8"))
    except ET.ParseError as e:
        line, col = e.position
        where = line if line <= len(head) else f + line - len(head) - 1
        reason = XML_ERRORS.get(str(e).split(":")[0], "no es XML bien formado")  # expat lo dice en inglés
        return f"Línea {where}, columna {col + 1}: la cabecera no es XHTML válido: {reason}"
    local = lambda el: el.tag.rsplit("}", 1)[-1]
    if local(root) != "html":
        return "La página tiene que empezar en <html>"
    kids = {local(el): el for el in root}
    if "head" not in kids or not any(local(el) == "title" for el in kids["head"]):
        return "Falta <head> con su <title>"
    if "body" not in kids:
        return "Falta <body>"
    if [local(el) for el in root] != ["head", "body"] or (root.text or "").strip() or \
            any((el.tail or "").strip() for el in root):
        return "Dentro de <html> solo van <head> y, tras él, <body>: lo demás va dentro de uno de los dos"
    if not any(local(el) == "lnc-texto" for el in kids["body"].iter()):
        return "El texto del capítulo tiene que quedar dentro de <body>"
    if "".join(kids["body"].itertext()).strip():  # un párrafo escrito en la cabecera no lo vería la hoja
        return ("Dentro de <body> la cabecera no lleva texto: pon cada párrafo en su propia línea, entre la cabecera "
                "y el pie")
    return ""


def validate_html(lines, h=0, f=None, shell=False, known=()):
    """[(línea 1-based, mensaje)] de todos los fallos del código HTML: cabecera XHTML y cuerpo (etiquetas sin cerrar,
    mal anidadas o partidas). Las mismas reglas que from_code y check_shell, sin detenerse en el primero."""
    if f is None:
        f = len(lines)
    errors = []
    if shell:
        msg = check_shell(lines[:h], lines[f:], f + 1) if h else \
            "Falta <body>: la cabecera tiene que acabar en él y en lo que envuelve el texto"
        if msg:
            m = re.match(r"Línea (\d+)", msg)
            errors.append((int(m[1]) if m else 1, msg))
    known = list(known)
    same = {to_code(old) for old in known}
    kept = {m[0] for old in known if (m := convert.OPENING.match(old))}
    for idx, raw in enumerate(_without_comments("\n".join(lines[h:f])).split("\n")):
        n = h + idx + 1
        line = convert.double_quoted(raw).strip()
        if not line or line in same:
            continue
        try:
            _read_line(line, kept)
        except ValueError as e:
            errors.append((n, f"Línea {n}: {e}"))
    return errors


def validate_xml(text):
    """[(línea 1-based, mensaje)] de un archivo XML/XHTML/OPF/NCX/SVG: [] si es XML bien formado."""
    import xml.etree.ElementTree as ET
    try:
        ET.fromstring(text.encode("utf-8"))
        return []
    except ET.ParseError as e:
        line, col = e.position
        reason = XML_ERRORS.get(str(e).split(":")[0], "no es XML bien formado")
        return [(max(1, line), f"Línea {line}, columna {col + 1}: {reason}")]


def format_html(text):
    """Normaliza comillas en etiquetas, quita espacios sobrantes y sangra las líneas sin tocar el contenido."""
    out = []
    for raw in clean(text).split("\n"):
        line = convert.double_quoted(raw).strip()
        out.append(line)
    return "\n".join(out)
