"""Formatos de la hoja y aspecto de las etiquetas del libro."""

import hashlib
import html
import math
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QTextCharFormat, QTextFormat, QTextListFormat

from lnc.motor import convert
from lnc.qt.theme import HIGHLIGHT_INK, HIGHLIGHTS


_USER = QTextFormat.Property.UserProperty.value
SOURCE = _USER + 1    # párrafo: índice del bloque del libro del que viene (el PDF sigue al cursor)
ORIGINAL = _USER + 2  # párrafo: su línea al cargar; si vuelve a quedar igual se guarda tal cual (no pierde página)
CANON = _USER + 3     # párrafo: cómo lo volcaba dump al cargar, para saber si cambió
HEADING = _USER + 4   # párrafo: es un título ("# ")
OBJECT = _USER + 5    # imagen: "Ilustración 12" / "Separador 7", la marca que vuelve a section_text
LEVEL = _USER + 6     # título: tipo de su fila ("Capítulo", "Subtítulo"); al aceptar, la fila queda así
CENTERED = _USER + 7  # párrafo centrado (carta, cartel): vuelve a section_text con <center> delante
FRAMED = _USER + 8    # párrafo dentro de un recuadro (ventana de estado): vuelve con <marco> delante
RIGHTED = _USER + 9   # párrafo a la derecha (firma de una carta): vuelve con <derecha> delante
FRAME_PAD = 16        # píxeles entre el recuadro y su texto
FRAME_GAP = 5         # píxeles entre los párrafos de un recuadro: pegados del todo costaba leerlos
SUB = 18              # sangría de una línea sin viñeta en un recuadro con viñetas («HP: 10/10» bajo «■ Lorna»)
MIME = "application/x-lnc-hoja"  # copiar y pegar dentro de la hoja conserva formato e ilustraciones
WHOLE = MIME + "-parrafos"  # lo copiado acaba en un salto de párrafo: se pegan párrafos enteros
ICON = _USER + 10     # imagen: la etiqueta <img> de un icono del texto (convert.ICON), que vuelve a section_text
STACK = _USER + 11   # letra: etiquetas del libro que la rodean, de fuera adentro (STACK_SEP entre ellas)
VOID = _USER + 12    # letra invisible (VOID_CHAR): una etiqueta vacía del libro que vuelve tal cual
OPENING = _USER + 13  # párrafo: su etiqueta de apertura (convert.Block.opening), con el estilo puesto en la cinta
USER_STYLE = _USER + 14  # letra: tamaño, color o letra puestos en la cinta, en CSS: vuelven como <span style>
TABLE_ROW = _USER + 17  # fila de tabla («Nivel | 5»): "table" o "table-head" (cabecera)
TABLE_PAD = 8           # píxeles entre el borde de una celda y su texto (arriba y abajo, la mitad)
BREAK_TAG = _USER + 18  # carácter de salto: etiqueta original con sus atributos
FRAME_KIND = _USER + 16  # párrafo en recuadro: su tipo (convert.BOX_KINDS), "" el de siempre
BOOK_LOOK = _USER + 15  # párrafo con el aspecto del libro (su etiqueta y su CSS): sin el título azul de la hoja
MONO = _USER + 19  # letra monoespaciada del libro (<code>): pantallas de estado, chats; vuelve como <code>
MARKED = _USER + 20  # letra resaltada del libro (<mark>): vuelve como <mark>
FRAME_BORDER = _USER + 21  # párrafo en recuadro: su borde (convert.FRAME_BORDERS), "" el propio del tipo
RAW_TABLE = _USER + 22     # tabla HTML/CSS preservada (<table …>…): su línea original completa
RAW_CELLS = _USER + 23     # mapa de celdas de RAW_TABLE para actualizar texto editado sin perder estilos
CELL_BG = _USER + 24       # celda de tabla nativa: color de fondo propio ('#rrggbb')
IMG_ALIGN = _USER + 25     # párrafo de imagen: 'left', 'right', 'justify' o '' (centrada)
CELL_BORDER = _USER + 26   # celda de tabla nativa: bordes propios por lado (convert.encode_cell_border)
LINK_COLOR = "#2a62c8"  # enlaces en la hoja, como en Word; TextEditor pone el azul del tema
NOTE = convert.NOTE_MARK  # la de convert: con «[Arco 2]» dentro se pintaba solo hasta su «]»
THUMB = 160  # alto de las miniaturas de ilustración en la hoja, en píxeles
SPACE = 10  # píxeles entre párrafos, como el espaciado de Word (no se guarda)
FONT_SIZE = 12  # puntos del texto a 100 %


# Estilos de lista (convert.LIST_STYLES, nombres de CSS) y el de Qt con que se ven en la hoja
LISTS = dict(zip(convert.LIST_STYLES, (
    QTextListFormat.Style.ListDisc, QTextListFormat.Style.ListCircle, QTextListFormat.Style.ListSquare,
    QTextListFormat.Style.ListDecimal, QTextListFormat.Style.ListLowerAlpha, QTextListFormat.Style.ListUpperAlpha,
    QTextListFormat.Style.ListLowerRoman, QTextListFormat.Style.ListUpperRoman)))


def _plain_format():
    return QTextCharFormat()


# ------------------------------------------------------------------ texto con formato: lo que se ve es el HTML
# Cada letra de la hoja recuerda las etiquetas que la rodean en el libro (STACK), tal cual: un <span class>, un
# <ruby> o una nota <a id=… epub:type=…> vuelven enteros aunque la hoja no sepa dibujarlos. Lo que sí sabe dibujar
# (cursiva, negrita, subrayado, tachado, superíndice, subíndice, tamaño, color, letra, enlaces) se ve como en el
# libro; al volcar, lo que se cambió con la cinta añade o quita sus etiquetas (_wanted).
STACK_SEP = "\x1f"
VOID_CHAR = "⁠"  # unión de palabras: ni se ve ni separa; lleva una etiqueta vacía del libro (VOID)
LINE_BREAK = " "  # salto de línea dentro del párrafo: <br/> (Mayús+Intro)
TAG = re.compile(r'<(/?)([A-Za-z][\w:.-]*)((?:\s+[^\s=<>/"]+(?:\s*=\s*"[^"<>]*")?)*)\s*(/?)>')
VOID_TAGS = convert.VOID_ELEMENTS  # los de MDN: sin cierre
# Las que convert._inline conserva al guardar: otro «<…>» es texto («<Habilidad adquirida>» de una ventana de estado);
# como etiqueta se comía su texto en la hoja
KEPT_TAGS = set(convert.RAW_TAG_NAMES) | {"i", "b", "sup", "sc", "a"}
MARK_COLOR = HIGHLIGHTS[0][1]  # el amarillo con que los lectores pintan <mark>
SIZES = (0.7, 0.8, 1.0, 1.2, 1.5, 2.0, 2.4)  # tamaños relativos de Qt: FontSizeAdjustment de -2 a 4
HEADING_SIZES = {"h1": "1.5em", "h2": "1.3em", "h3": "1.15em", "h4": "1.05em"}
CSS = None  # hoja del EPUB de entrada (faithful.BookStyle): sus clases y fuentes se ven en la hoja; None con un PDF
FAMILIES = {}  # familia del CSS del libro abierto -> familia registrada en Qt (sus fuentes incrustadas)
_REGISTERED = {}  # sha1 de la fuente -> (id en QFontDatabase, familia en Qt) de las del libro abierto


def use_css(style):
    """La hoja se ve con el CSS de un EPUB de entrada (faithful.BookStyle), con sus fuentes incrustadas; None: la de
    siempre. FAMILIES es solo del libro de ahora: con un mapa para siempre, otro EPUB con el mismo nombre de familia
    («body-font») y otra fuente se veía con la del primero. Las fuentes del libro anterior se quitan de Qt: dos con
    el mismo nombre interno y distinto dibujo hacían que Qt eligiera la que quisiera."""
    from PySide6.QtCore import QByteArray
    from PySide6.QtGui import QFontDatabase
    global CSS
    CSS = style
    FAMILIES.clear()  # se vacía y no se reasigna: editor.FAMILIES es el mismo dict
    fonts = {hashlib.sha1(data).digest(): (family, data) for family, data in (style.fonts.items() if style else ())}
    for key in [key for key in _REGISTERED if key not in fonts]:
        QFontDatabase.removeApplicationFont(_REGISTERED.pop(key)[0])
    for key, (family, data) in fonts.items():
        if key not in _REGISTERED:
            ident = QFontDatabase.addApplicationFontFromData(QByteArray(data))
            names = QFontDatabase.applicationFontFamilies(ident) if ident >= 0 else []
            _REGISTERED[key] = ident, (names[0] if names else None)
        FAMILIES[family] = _REGISTERED[key][1] or family


def _name(raw):
    """Nombre de una etiqueta: '<span class="x">' -> "span"."""
    m = TAG.match(raw)
    return m[2].lower() if m else ""


def _attr(raw, name):
    m = re.search(r"\s" + name + r'\s*=\s*"([^"]*)"', raw or "")
    return html.unescape(m[1]) if m else ""


def _style(text):
    """Declaraciones de un atributo style: {"font-size": "1.2em", …}."""
    out = {}
    for part in (text or "").split(";"):
        key, _, value = part.partition(":")
        if key.strip() and value.strip():
            out[key.strip().lower()] = value.strip()
    return out


def css_number(value, units, strict=False):
    """Ignora valores desconocidos; señala los números mal formados al validar el código."""
    m = re.fullmatch(r"([0-9.]+)\s*" + units, value)
    if m:
        try:
            number = float(m[1])
        except ValueError:
            number = math.inf
        if math.isfinite(number):
            return number, m[2]
        if strict:
            raise ValueError(f"Valor CSS numérico no válido: «{value}».")
    return 0, None


def css_color(value):
    """QColor de un color de CSS: también rgb()/rgba(), que es como Chromium escribe los colores (QColor no los lee
    y los dejaba en negro)."""
    m = re.fullmatch(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)\s*(?:,\s*([\d.]+)\s*)?\)", (value or "").strip())
    if m:
        alpha = float(m[4]) if m[4] else 1.0
        return QColor(*(min(255, int(m[n])) for n in (1, 2, 3)), round(255 * min(1.0, alpha)))
    return QColor(value or "")


def _css(v, decls):
    """Aplica declaraciones de CSS al aspecto v (las que la hoja sabe dibujar)."""
    for key, value in decls.items():
        value = value.lower().replace("!important", "").strip()
        if value in ("inherit", "initial", "unset", "revert"):  # lo del padre sigue (el reinicio de los EPUB de Sigil)
            continue
        if key == "font-style":
            v["italic"] = value in ("italic", "oblique")
        elif key == "font-weight":
            v["bold"] = value in ("bold", "bolder") or (value.isdigit() and int(value) >= 600)
        elif key == "font-size":
            size, unit = css_number(value, "(em|rem|%)")
            if unit:
                v["size"] = v.get("size", 1.0) * size / (100 if unit == "%" else 1)
            elif value in ("smaller", "small", "x-small"):
                v["size"] = v.get("size", 1.0) * 0.83
            elif value in ("larger", "large", "x-large"):
                v["size"] = v.get("size", 1.0) * 1.2
        elif key == "font-variant":
            v["smallcaps"] = "small-caps" in value
        elif key in ("text-decoration", "text-decoration-line"):
            v["underline"], v["strike"] = "underline" in value, "line-through" in value
        elif key == "vertical-align" and value in ("super", "sub", "baseline"):
            v["valign"] = value
        elif key == "color" and re.fullmatch(r"#[0-9a-f]{3,8}|[a-z]+|rgba?\([^)]*\)", value):
            v["color"] = value
        elif key in ("background-color", "background") and re.fullmatch(r"#[0-9a-f]{3,8}|[a-z]+|rgba?\([^)]*\)", value):
            v["background"] = None if value in ("transparent", "none") else value
        elif key == "font-family":
            first = decls[key].split(",")[0].strip().strip("\"'")
            if first.lower() not in ("serif", "sans-serif", "inherit", "monospace"):
                v["family"] = FAMILIES.get(first, first)
            elif first.lower() == "monospace":
                v["family"] = "Consolas"


def visual(stack, para=None):
    """Aspecto de una letra con estas etiquetas encima en un párrafo con el aspecto para."""
    v = dict(para or {})
    v.setdefault("size", 1.0)
    for raw in stack:
        name = _name(raw)
        if name in ("i", "em", "cite", "dfn", "var"):
            v["italic"] = True
        elif name in ("b", "strong"):
            v["bold"] = True
        elif name in ("u", "ins"):
            v["underline"] = True
        elif name in ("s", "del", "strike"):
            v["strike"] = True
        elif name == "sup":
            v["valign"] = "super"
        elif name == "sub":
            v["valign"] = "sub"
        elif name == "small":
            v["size"] *= 0.83
        elif name == "big":
            v["size"] *= 1.2
        elif name == "sc":
            v["smallcaps"] = True
        elif name == "rt":  # furigana: la lectura, pequeña y arriba
            v.update(size=v["size"] * 0.6, valign="super", color="#888888")
        elif name == "rp":  # los paréntesis para lectores sin furigana: en la hoja no se ven
            v["hidden"] = True
        elif name in ("code", "tt", "kbd", "samp"):
            v["family"], v["mono"] = "Consolas", True
        elif name == "mark":
            v["background"], v["marked"] = MARK_COLOR, True
        elif name == "a" and _attr(raw, "href"):
            v.update(href=_attr(raw, "href"), underline=True)
        if CSS:
            _css(v, CSS.props(name, _attr(raw, "class").split()))
        _css(v, _style(_attr(raw, "style")))
    return v


def look_format(v):
    """QTextCharFormat de un aspecto de visual()."""
    f = link_format(v["href"]) if v.get("href") else QTextCharFormat()
    f.setFontItalic(bool(v.get("italic")))
    f.setFontWeight(QFont.Weight.Bold if v.get("bold") else QFont.Weight.Normal)
    f.setFontUnderline(bool(v.get("underline")))
    f.setFontStrikeOut(bool(v.get("strike")))
    f.setVerticalAlignment({"super": QTextCharFormat.VerticalAlignment.AlignSuperScript,
                            "sub": QTextCharFormat.VerticalAlignment.AlignSubScript}.get(
        v.get("valign"), QTextCharFormat.VerticalAlignment.AlignNormal))
    f.setFontCapitalization(QFont.Capitalization.SmallCaps if v.get("smallcaps") else QFont.Capitalization.MixedCase)
    size = 0.7 if v.get("hidden") else v.get("size", 1.0)
    step = min(range(len(SIZES)), key=lambda n: abs(SIZES[n] - size)) - 2
    if step:
        f.setProperty(QTextFormat.Property.FontSizeAdjustment, step)
    if v.get("family"):
        f.setFontFamilies([v["family"]])
    if v.get("mono"):
        f.setProperty(MONO, True)
    if v.get("marked"):
        f.setProperty(MARKED, True)
    background = css_color(v["background"]) if v.get("background") else None
    if background is not None and background.isValid() and background.alpha():
        f.setBackground(background)
    if v.get("hidden"):
        f.setForeground(QColor(0, 0, 0, 0))
    elif v.get("color") and not v.get("href"):
        f.setForeground(css_color(v["color"]))
    elif background is not None and background.isValid() and background.alpha() and not v.get("href"):
        f.setForeground(QColor(HIGHLIGHT_INK))  # sobre el resaltado, letra oscura como en los lectores (también en oscuro)
    return f


def parse_inline(text):
    """Línea del editor sin su prefijo -> [(tipo, valor, pila)]: ("text", texto), ("br", etiqueta), ("void", etiqueta
    vacía tal cual: <a id="x"></a>, <span …/>) o ("icon", <img> de un icono); pila: las etiquetas abiertas, de fuera
    adentro, tal cual. Un cierre sin su apertura queda como texto."""
    items, stack, opened, pos = [], [], [], 0
    if text.startswith(convert.HASH):  # «# » de texto al principio del párrafo (convert.HASH)
        text = "#" + text[len(convert.HASH):]

    def add_text(piece):
        if piece:  # «&lt;b>»: el texto «<b>» (convert.LITERAL_LT)
            items.append(("text", convert.ESCAPED_LT.sub("<", piece), tuple(stack)))

    for m in TAG.finditer(text):
        add_text(text[pos:m.start()])
        pos = m.end()
        raw, name = m[0], m[2].lower()
        if convert.ICON.fullmatch(raw):
            items.append(("icon", raw, tuple(stack)))
        elif m[2] not in KEPT_TAGS:
            add_text(raw)
        elif m[1]:
            at = next((n for n in range(len(stack) - 1, -1, -1) if _name(stack[n]) == name), None)
            if at is None:
                add_text(raw)
                continue
            if at == len(stack) - 1 and opened[at] == len(items):  # vacía: <a id="x"></a>
                items.append(("void", stack[at] + raw, tuple(stack[:at])))
            del stack[at:], opened[at:]
        elif m[4] or name in VOID_TAGS:
            items.append(("br" if name == "br" else "void", raw, tuple(stack)))
        else:
            stack.append(raw)
            opened.append(len(items))
    add_text(text[pos:])
    return items


def _serialize(seq):
    """[(tipo, valor, etiquetas)] -> HTML con las etiquetas bien anidadas: entre trozo y trozo se cierra lo justo y
    se abre lo que falta (las comunes por fuera siguen abiertas)."""
    out, opened, link_ids = [], [], set()
    for kind, value, tags in seq:
        same = 0
        while same < min(len(opened), len(tags)) and opened[same] == tags[same]:
            same += 1
        out.extend(f"</{_name(t)}>" for t in reversed(opened[same:]))
        for tag in tags[same:]:
            ident = _attr(tag, "id") if _name(tag) == "a" else ""
            if ident in link_ids:
                tag = re.sub(r'\sid\s*=\s*"[^"]*"', "", tag)
            elif ident:
                link_ids.add(ident)
            out.append(tag)
        opened = list(tags)
        out.append(convert.LITERAL_LT.sub("&lt;", value) if kind == "text" else value)
    out += [f"</{_name(t)}>" for t in reversed(opened)]
    return "".join(out)


def _still(raw, f):
    """¿Sigue la etiqueta raw en una letra con el formato f? Las que la cinta pone o quita (cursiva, negrita…) solo
    si su formato sigue ahí; las demás (span, ruby…) siempre."""
    name = _name(raw)
    va = f.verticalAlignment()
    owned = {"i": f.fontItalic(), "em": f.fontItalic(), "b": f.fontWeight() >= QFont.Weight.DemiBold,
             "strong": f.fontWeight() >= QFont.Weight.DemiBold, "u": f.fontUnderline(), "ins": f.fontUnderline(),
             "s": f.fontStrikeOut(), "del": f.fontStrikeOut(), "strike": f.fontStrikeOut(),
             "sup": va == QTextCharFormat.VerticalAlignment.AlignSuperScript,
             "sub": va == QTextCharFormat.VerticalAlignment.AlignSubScript,
             "sc": f.fontCapitalization() == QFont.Capitalization.SmallCaps,
             "code": bool(f.property(MONO)), "tt": bool(f.property(MONO)), "kbd": bool(f.property(MONO)),
             "samp": bool(f.property(MONO)), "mark": bool(f.property(MARKED))}
    if name in owned:
        return owned[name]
    if name == "a" and _attr(raw, "href"):
        return f.isAnchor() and f.anchorHref() == _attr(raw, "href")
    return True


def _wanted(f, stack, para):
    """Etiquetas de una letra al volcar: las suyas que siguen y las que pide lo puesto con la cinta."""
    original = visual(stack, para)
    kept, original_format = [], None
    for tag in stack:
        if _still(tag, f):
            kept.append(tag)
        elif _name(tag) == "a" and f.isAnchor() and f.anchorHref():
            href = html.escape(f.anchorHref())
            kept.append(re.sub(r'(\shref\s*=\s*)"[^"]*"', lambda m: f'{m[1]}"{href}"', tag))
        else:
            if original_format is None:
                original_format = look_format(original)
            if not _still(tag, original_format):
                kept.append(tag)
    v = original if tuple(kept) == stack else visual(kept, para)
    va = f.verticalAlignment()
    add = []
    if f.isAnchor() and f.anchorHref() and f.anchorHref() != v.get("href"):
        add.append(f'<a href="{html.escape(f.anchorHref())}">')
    if f.fontWeight() >= QFont.Weight.DemiBold and not v.get("bold"):
        add.append("<b>")
    if f.fontItalic() and not v.get("italic"):
        add.append("<i>")
    if f.fontUnderline() and not v.get("underline") and not f.isAnchor():
        add.append("<u>")
    if f.fontStrikeOut() and not v.get("strike"):
        add.append("<s>")
    if f.fontCapitalization() == QFont.Capitalization.SmallCaps and not v.get("smallcaps"):
        add.append("<sc>")
    if va == QTextCharFormat.VerticalAlignment.AlignSuperScript and v.get("valign") != "super":
        add.append("<sup>")
    if va == QTextCharFormat.VerticalAlignment.AlignSubScript and v.get("valign") != "sub":
        add.append("<sub>")
    if f.property(MONO) and not v.get("mono"):
        add.append("<code>")
    if f.property(MARKED) and not v.get("marked"):
        add.append("<mark>")
    overrides = []
    if v.get("bold") and f.fontWeight() < QFont.Weight.DemiBold:
        overrides.append("font-weight: normal")
    if v.get("italic") and not f.fontItalic():
        overrides.append("font-style: normal")
    if v.get("smallcaps") and f.fontCapitalization() != QFont.Capitalization.SmallCaps:
        overrides.append("font-variant: normal")
    if (v.get("underline") and not f.fontUnderline()) or (v.get("strike") and not f.fontStrikeOut()):
        marks = [name for name, on in (("underline", f.fontUnderline()), ("line-through", f.fontStrikeOut())) if on]
        overrides.append("text-decoration: " + (" ".join(marks) or "none"))
    if v.get("valign") in ("super", "sub") and va == QTextCharFormat.VerticalAlignment.AlignNormal:
        overrides.append("vertical-align: baseline")
    if v.get("background") and f.background().style() == Qt.BrushStyle.NoBrush:
        overrides.append("background-color: transparent")  # «Sin resaltado» sobre un fondo del libro
    if user_style := f.property(USER_STYLE):
        overrides.append(user_style)
    if overrides:
        add.append(f'<span style="{html.escape("; ".join(overrides))}">')
    return tuple(kept + add)


def _stack_of(f):
    value = f.property(STACK)
    return tuple(value.split(STACK_SEP)) if isinstance(value, str) and value else ()


def paragraph_look(opening):
    """(aspecto de sus letras, {"align", "indent", "quote"}) de un párrafo con esa etiqueta de apertura: el de su
    etiqueta (un título, más grande), el de sus clases en el CSS del libro y el de su style."""
    m = convert.OPENING.match(opening or "")
    if not m:
        return {}, {}
    tag, attrs = m[1].lower(), m[2] or ""
    decls = {"font-weight": "bold", "font-size": HEADING_SIZES.get(tag, "1em")} if tag in convert.HEADING_TAGS else {}
    if CSS:
        decls.update({k: v for k, v in CSS.props("body", []).items() if k == "font-family"})
        decls.update(CSS.props(tag, _attr(attrs, "class").split()))
    decls.update(_style(_attr(attrs, "style")))
    v = {}
    _css(v, decls)
    v.pop("background", None)  # el fondo de un párrafo del CSS (p { background: #fff }) pintaba cada letra en la hoja
    return v, {"align": decls.get("text-align", "").lower(), "indent": decls.get("text-indent", "").lower(),
               "quote": tag == "blockquote", "above": decls.get("margin-top", "").lower(),
               "below": decls.get("margin-bottom", "").lower()}


def _retag(opening, tag):
    """La etiqueta de apertura con otro nombre y los mismos atributos: '<p class="x">' -> '<h3 class="x">'."""
    m = convert.OPENING.match(opening)
    return f"<{tag}{m[2] if m and m[2] else ''}>"


def _with_style(opening, key, value):
    """La etiqueta de apertura con key: value en su style (None quita key; sin nada, sin style)."""
    m = convert.OPENING.match(opening)
    tag, attrs = (m[1], m[2] or "") if m else ("p", "")
    decls = _style(_attr(attrs, "style"))
    if value is None:
        decls.pop(key, None)
    else:
        decls[key] = value
    style = "; ".join(f"{k}: {v}" for k, v in decls.items())
    attrs = re.sub(r'\sstyle\s*=\s*"[^"]*"', "", attrs)
    return f'<{tag}{attrs} style="{html.escape(style)}">' if style else f"<{tag}{attrs}>"


VOID_TAGS = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source", "track", "wbr"}


def link_format(href, f=None):
    """Formato de carácter de un enlace (o sin enlace, con href vacío): subrayado y en color, como Word."""
    f = f or QTextCharFormat()
    f.setAnchor(bool(href))
    f.setAnchorHref(href)
    f.setFontUnderline(bool(href))
    if href:
        f.setForeground(QColor(LINK_COLOR))
    else:
        f.clearForeground()
    return f
