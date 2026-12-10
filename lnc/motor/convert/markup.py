"""Sintaxis del editor y traducción entre sus líneas y los bloques del libro."""

import collections
import collections.abc
import difflib
import html
import re
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple

from .memo import _memo
from .model import Block


SCENE_BREAK = re.compile(r"[\s☆★*＊◆◇●○■□♦♢※✦✧❖◈•·#~◎◯♠♣♥♤♧♡◊_]+")  # «_____» (Easygoing, Bell T)

TAGS = re.compile(r"<[^>]+>")
# Elementos vacíos de HTML según MDN («Elemento vacío»): sin contenido ni etiqueta de cierre; «<hr>» vale igual que
# «<hr/>» (en el EPUB, XHTML, se escriben con la barra). param está obsoleto, pero sigue sin cierre
VOID_ELEMENTS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source",
                           "track", "wbr"})
# Una línea del editor que es solo una raya («<hr>», «<hr/>», con atributos): el elemento <hr> de HTML, que MDN define
# como cambio temático (de escena); en el libro sigue siendo una raya, no «* * *» ni un adorno
RULE_LINE = re.compile(r'<hr(?:\s+[\w:.-]+="[^"<>]*")*\s*/?>')
# U+FFFC: el hueco que PyMuPDF deja en el texto por una imagen en l\u00ednea de un EPUB (la imagen sale aparte)
BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffc\ufffe\uffff]")



NOTE = re.compile(r'<span class="nota">(.*?)</span>')  # nota al pie dentro de su párrafo



# Icono en imagen que no es ningún símbolo de GLYPHS: va en el párrafo con su PNG dentro, así lo llevan igual la vista
# previa, el recopilatorio y las revisiones guardadas; write_epub lo saca a un archivo
ICON = re.compile(r'<img class="icono" src="data:image/png;base64,([A-Za-z0-9+/]+=*)" alt=""/>')
ICON_TAG = re.compile(r'(<img class="icono" [^>]*>)')  # para partir una línea por sus iconos
ICON_MARK = re.compile(r'&lt;(img class="icono" src="data:image/png;base64,[A-Za-z0-9+/]+=*" alt=""/)&gt;')



TOKEN = re.compile(r"\[(Ilustración|Separador) (\d+)\]")  # marcas del editor de texto
# Imagen añadida en el editor: su archivo (hash del contenido) en la carpeta de ilustraciones del programa. Solo el
# nombre, sin ruta: una revisión ajena no hace abrir otra carpeta ni una ruta de red. «Separador»: un separador
# dibujado que se quitó y vuelve con deshacer (su bloque ya no estaba en el libro)
PICTURE = re.compile(r"\[(Imagen|Separador) ([0-9a-f]{16}\.jpg)\]")
INLINE = re.compile(r"&lt;(/?)(i|b|sup|sc)&gt;")
# Etiquetas en línea de un EPUB de entrada que el editor muestra como texto (faithful): al guardar vuelven a serlo
# Etiquetas de dentro del párrafo que una línea del editor conserva al guardar; otro «<…>» es texto («<Habilidad>»)
RAW_TAG_NAMES = ("ruby", "rb", "rt", "rp", "rtc", "span", "br", "small", "sub", "abbr", "cite", "code", "q", "s", "u",
                 "mark", "big", "tt", "del", "ins", "em", "strong", "img", "wbr", "i", "b", "sup", "kbd", "samp", "var",
                 "dfn", "bdi", "bdo", "time", "data")
RAW_TAG = re.compile(r'&lt;(/?)(' + "|".join(RAW_TAG_NAMES) + r')((?:\s+[\w:.-]+="[^"<>]*")*)\s*(/?)&gt;')
# Etiquetas estructurales permitidas dentro de una tabla HTML preservada (<table ...>...</table)
RAW_TABLE_TAG_NAMES = (*RAW_TAG_NAMES, "caption", "colgroup", "col", "thead", "tbody", "tfoot", "tr", "th", "td",
                       "p", "div", "ul", "ol", "li", "hr")
RAW_TABLE_TAG = re.compile(r'&lt;(/?)(' + "|".join(RAW_TABLE_TAG_NAMES) + r')((?:\s+[\w:.-]+="[^"<>]*")*)\s*(/?)&gt;')
_EVENT_ATTR = re.compile(r'\s+on[a-z]+\s*=\s*"[^"<>]*"', re.I)
# «<b>» escrito como texto: en la línea del editor va como «&lt;b>»; sin escapar se tomaba por negrita y se perdía.
# Solo delante de un nombre que la línea entiende (en línea, de párrafo o un prefijo: <center>); «<Habilidad>» va tal cual
_LINE_NAMES = sorted(set(RAW_TAG_NAMES) | {"a", "sc", "center", "marco", "derecha", "izquierda", "justificado",
                                           "tabla", "lista", "p", "li", "div", "blockquote", "dd", "dt", "pre",
                                           "table"} | {f"h{n}" for n in range(1, 7)},
                     key=len, reverse=True)
_AHEAD = r"(?=/?(?:" + "|".join(_LINE_NAMES) + r")(?![\w:.-]))"
LITERAL_LT, ESCAPED_LT = re.compile("<" + _AHEAD), re.compile("&lt;" + _AHEAD)
HASH = "&#35;"  # «# » escrito al principio de un párrafo: en su línea, así; sin escapar, el párrafo pasaba a título
_MARKUP_TAG = re.compile(r"""</?[A-Za-z](?:"[^"]*"|'[^']*'|[^<>"'])*>""")
_ATTR_ENTITY = re.compile(r"&amp;(?=(?:amp|lt|gt|quot|apos|#\d+|#[xX][0-9a-fA-F]+);)")


def line_unescape(text):
    """Descodifica el texto sin abrir los atributos ni convertir un «<b>» literal en negrita."""
    out, at = [], 0
    for tag in _MARKUP_TAG.finditer(text):
        out.extend((LITERAL_LT.sub("&lt;", html.unescape(text[at:tag.start()])), tag[0]))
        at = tag.end()
    out.append(LITERAL_LT.sub("&lt;", html.unescape(text[at:])))
    return "".join(out)
HEADING_TAGS = {f"h{n}" for n in range(1, 7)}
# Etiqueta de apertura de un párrafo al principio de una línea del editor (Block.opening)
OPENING = re.compile(r'<(p|h[1-6]|li|div|blockquote|dd|dt|pre|table)((?:\s+[\w:.-]+="[^"<>]*")*)\s*>')
_SINGLE_QUOTED = re.compile(r"""(\s[\w:.-]+\s*=\s*)'([^'<>]*)'""")


def double_quoted(markup):
    """Los atributos entre comillas simples (<p class='x'>, válidos en XHTML) entre dobles, como los escribe la app:
    el editor solo entendía las dobles y enseñaba la etiqueta como texto, y write_epub fallaba con ella."""
    if "'" not in markup:
        return markup
    return re.sub(r"<[A-Za-z][^<>]*>", lambda tag: _SINGLE_QUOTED.sub(
        lambda m: f'{m[1]}"{m[2].replace(chr(34), "&quot;")}"', tag[0]), markup)


# Título de capítulo que no se ve (sí en el índice): un capítulo de solo una ilustración con su nombre
HIDDEN_TITLE = '<h1 class="oculto" style="display: none">'
RAW_LINK = re.compile(r'&lt;a((?:\s+[\w:.-]+="[^"<>]*")+)\s*&gt;(.*?)&lt;/a&gt;', re.S)  # el par entero
# nota al pie en el editor de texto; puede llevar corchetes dentro («[Nota: ver [Arco 2].]»)
NOTE_MARK = re.compile(r"\[Nota: ((?:[^\[\]]|\[[^\[\]]*\])+)\]")
# Enlace escrito en el editor, ya escapado: solo direcciones web (un javascript: no sirve en un libro)
LINK_MARK = re.compile(r'&lt;a href="(https?://[^"\s<>]+)"&gt;(.*?)&lt;/a&gt;')
CENTER = "<center>"  # al principio de una línea del editor: párrafo centrado (carta, cartel)
FRAME = "<marco>"  # al principio de una línea del editor: párrafo dentro de un recuadro (ventana de estado)
RIGHT = "<derecha>"  # al principio de una línea del editor: párrafo a la derecha (firma de una carta)
# Alineación de una ilustración/imagen en section_text (centrada es la de siempre, sin prefijo). «A la derecha» usa
# el mismo prefijo que un párrafo (RIGHT): split_image_token mira antes si tras él viene una marca de ilustración
IMAGE_ALIGNS = {"left": "<izquierda>", "right": RIGHT, "justify": "<justificado>"}
_IMAGE_PREFIXES = (*((prefix, align) for align, prefix in IMAGE_ALIGNS.items()), (CENTER, ""))


def split_image_token(line):
    """Si line es una marca de ilustración/imagen (con o sin prefijo de alineación), (align, token_match, pic_match).
    align: 'left' | 'right' | 'justify' | '' (centrada). Si no es una imagen, ('', None, None)."""
    bare = line.strip()
    align = ""
    for prefix, code in _IMAGE_PREFIXES:
        if bare.startswith(prefix):
            align, bare = code, bare[len(prefix):].strip()
            break
    if (m := TOKEN.fullmatch(bare)) and m.group(1) == "Ilustración":
        return align, m, None
    if (p := PICTURE.fullmatch(bare)) and p.group(1) == "Imagen":
        return align, None, p
    return "", None, None


def object_match(line):
    """Match de marca de ilustración, imagen o separador (con o sin prefijo de alineación), o None."""
    _, img_tok, img_pic = split_image_token(line)
    if img_tok or img_pic:
        return img_tok or img_pic
    bare = line.strip()
    return TOKEN.fullmatch(bare) or PICTURE.fullmatch(bare)
# Estilos de lista del editor, con su nombre de CSS (list-style-type): viñetas y numeradas, como en Word
LIST_STYLES = ("disc", "circle", "square", "decimal", "lower-alpha", "upper-alpha", "lower-roman", "upper-roman")
# alineación de Block -> prefijo de su línea. Un recuadro puede ir centrado o a la derecha; un elemento de lista
# lleva el estilo de su lista ("list-decimal")
# Tipos de recuadro de la cinta («Recuadro ▾»): cada recuadro el suyo, sin escribir CSS
BOX_KINDS = {"juego": "Pantalla de juego", "carta": "Carta o mensaje", "nota": "Nota del traductor",
             "cita": "Cita destacada"}
# Bordes opcionales de un recuadro: sin palabra, el borde propio del tipo
FRAME_BORDERS = {"simple": "Simple", "redondeado": "Redondeado", "sin-borde": "Sin borde"}
# Su aspecto en un párrafo suelto (el escritor fiel parchea el párrafo, no lo mete en un <div>)
BOX_INLINE = {"juego": "background-color: #000000; color: #ffffff; padding: 0.4em 0.8em",
              "carta": "border: 1px solid #b9a77f; background-color: #fbf6e9; color: #3a3226; font-style: italic; "
                       "padding: 0.4em 0.8em",
              "nota": "border-left: 4px solid #8a8a8a; background-color: #f2f2f2; color: #333333; font-size: 0.85em; "
                      "padding: 0.3em 0.8em",
              "cita": "font-style: italic; font-size: 1.1em; padding: 0.3em 0.8em"}
# CSS en línea del borde elegido para el escritor fiel, detrás del estilo del tipo
BORDER_INLINE = {"simple": "border: 1px solid #777777",
                 "redondeado": "border: 1px solid #777777; border-radius: 8px",
                 "sin-borde": "border: 0; box-shadow: none"}


# Colores propios de un recuadro, tras su borde en la marca («fondo-1a2b3c»); sin ellos, los de su tipo
FRAME_COLORS = {"fondo": "Fondo", "borde": "Borde", "texto": "Letra", "brillo": "Brillo"}
FRAME_COLOR = re.compile(r"(fondo|borde|texto|brillo)-([0-9a-f]{6})")
NO_GLOW = "sin-brillo"  # sin el brillo de la caja ni el de las letras (el azul de la Pantalla de juego)


def frame_style(words):
    """Estilo canónico de un recuadro (su borde y sus colores, «redondeado fondo-1a2b3c») de sus palabras, en
    texto o lista; lo que no es ni borde ni color se ignora. Es lo que guarda Block.align tras el tipo."""
    words = words.split() if isinstance(words, str) else list(words)
    border = next((w for w in words if w in FRAME_BORDERS), "")
    colors = {m[1]: m[0] for w in words if (m := FRAME_COLOR.fullmatch(w))}
    dark = NO_GLOW in words and "brillo" not in colors  # un color de brillo elegido manda
    return " ".join([border] * bool(border) + [NO_GLOW] * dark + [colors[name] for name in FRAME_COLORS
                                                                   if name in colors])


def style_border(style):
    """Borde (FRAME_BORDERS) de un estilo de recuadro; "" el propio del tipo."""
    return next((w for w in (style or "").split() if w in FRAME_BORDERS), "")


def style_colors(style):
    """{nombre de FRAME_COLORS: "#rrggbb"} de un estilo de recuadro; «brillo»: "none" si va sin brillo."""
    words = (style or "").split()
    colors = {m[1]: "#" + m[2] for w in words if (m := FRAME_COLOR.fullmatch(w))}
    if NO_GLOW in words and "brillo" not in colors:
        colors["brillo"] = "none"
    return colors


def with_border(style, border):
    """El estilo con otro borde y los mismos colores."""
    return frame_style([border, *(style or "").split()[bool(style_border(style)):]])


def with_colors(style, colors):
    """El estilo con su borde y los colores de colors ({nombre: "#rrggbb" o None}); None o "" quita ese color y
    «brillo»: "none" lo deja sin brillo."""
    picked = {name: (value or "").lstrip("#").lower() for name, value in colors.items()}
    return frame_style([style_border(style)] + [NO_GLOW if (name, value) == ("brillo", "none") else
                                                f"{name}-{value}" for name, value in picked.items() if value])


def frame_css(style, kind=""):
    """CSS en línea de los colores del estilo (el <div class="marco"> del EPUB, el párrafo del escritor fiel y de
    la hoja web); "" sin colores. El brillo es la sombra de la caja y, en la Pantalla de juego (kind «juego»),
    también la de sus letras; «sin brillo» quita las dos."""
    colors = style_colors(style)
    rules = {"fondo": "background-color: {}", "borde": "border-color: {}", "texto": "color: {}",
             "brillo": "box-shadow: 0 0 10px 1px {}" + "; text-shadow: -1px 0 10px {}, -1px 0 6px {}" * (kind == "juego")}
    if colors.get("brillo") == "none":
        rules["brillo"] = "box-shadow: none; text-shadow: none"
    return "; ".join(rules[name].format(*[colors[name]] * 3) for name in FRAME_COLORS if name in colors)


def frame_align(side="", kind="", border=""):
    """Alineación canónica (Block.align) de un recuadro: «frame[-side][:kind estilo]»; border: el estilo
    (frame_style: borde y colores)."""
    base = f"frame-{side}" if side in ("center", "right") else "frame"
    parts = [p for p in (kind if kind in BOX_KINDS else "", frame_style(border or "")) if p]
    return f"{base}:{' '.join(parts)}" if parts else base


def frame_prefix(align):
    """Prefijo de línea de un recuadro: «<marco tipo lado estilo>»."""
    side = {"frame-center": "centro", "frame-right": "derecha"}.get(align.partition(":")[0], "")
    return f"<marco{''.join(' ' + w for w in (box_kind(align), side, box_border(align)) if w)}>"


TABLE_CELL = re.compile(r"[ \t]*\|[ \t]*")  # « | » entre las celdas de una fila de tabla del editor (conserva vacías)
ALIGN_PREFIX = ({"center": CENTER, "right": RIGHT, "table": "<tabla>", "table-head": "<tabla cabecera>"}
                | {frame_align(side, kind, border): f"<marco{''.join(' ' + w for w in (kind, word, border) if w)}>"
                   for kind in ("", *BOX_KINDS)
                   for side, word in (("", ""), ("center", "centro"), ("right", "derecha"))
                   for border in ("", *FRAME_BORDERS)}
                | {f"list-{style}": f"<lista {style}>" for style in LIST_STYLES})
# «<marco …>» con cualquier tipo, lado, borde y colores: los colores no caben en ALIGN_PREFIX
FRAME_PREFIX = re.compile(r"<marco((?: (?:" + "|".join((*BOX_KINDS, "centro", "derecha", *FRAME_BORDERS, NO_GLOW))
                          + r"|" + FRAME_COLOR.pattern + r"))*)>")
_LINE_PREFIXES = ("# ", *ALIGN_PREFIX.values())  # los de split_prefix, en su orden: se mira miles de veces por capítulo
# Opciones de una tabla del editor, en este orden: alineación del texto (sin ella, a la izquierda) y bordes quitados.
# Van en la alineación de cada fila («table-head:centro sin-verticales») y en su prefijo («<tabla cabecera centro …>»).
# La alineación es de la fila entera (TABLE_ALIGNS) o de cada celda, una letra por celda: «alinear-icd»
TABLE_ALIGNS = {"centro": "center", "derecha": "right", "justificado": "justify"}
CELL_ALIGNS = {"i": "left", "c": "center", "d": "right", "j": "justify"}  # letra de «alinear-…» -> CSS
_ALIGN_LETTER = {"": "i", "centro": "c", "derecha": "d", "justificado": "j"}
CELL_ALIGN = re.compile(r"alinear-[icdj]+")
TABLE_BORDERS = {"sin-arriba": "Arriba", "sin-abajo": "Abajo", "sin-izquierda": "Izquierda", "sin-derecha": "Derecha",
                 "sin-horizontales": "Entre filas", "sin-verticales": "Entre columnas"}  # opción -> su casilla
BORDER_PRESETS = {"Todos": (), "Ninguno": tuple(TABLE_BORDERS),
                  "Solo fuera": ("sin-horizontales", "sin-verticales"),
                  "Solo entre filas": ("sin-arriba", "sin-abajo", "sin-izquierda", "sin-derecha", "sin-verticales")}
TABLE_STYLES = {"compacta": "Compacta", "cebra": "Filas alternas", "juego": "Pantalla de juego"}
TABLE_BORDER_STYLES = {"borde-doble": "Doble", "borde-punteado": "Punteado", "borde-discontinuo": "Discontinuo"}
_TABLE_BORDER_CSS = {"borde-doble": "double", "borde-punteado": "dotted", "borde-discontinuo": "dashed"}
TABLE_POS = {"pos-centro": "Centrada", "pos-derecha": "Derecha"}
TABLE_WIDTH = re.compile(r"ancho-(\d{2,3})")
CELL_BGS = re.compile(r"fondos(?:-(?:[0-9a-f]{6}|_))+")
BORDER_SIDES = ("top", "bottom", "left", "right")
_BORDER_SIDE_CODE = {"top": "t", "bottom": "b", "left": "l", "right": "r"}
_CODE_BORDER_SIDE = {v: k for k, v in _BORDER_SIDE_CODE.items()}
_BORDER_STYLE_CODE = {"none": "0", "solid": "s", "double": "d", "dotted": "p", "dashed": "g", "": "k"}
_CODE_BORDER_STYLE = {v: k for k, v in _BORDER_STYLE_CODE.items()}
_SIDE_BORDER_RE = re.compile(r"([tblr])(?:(0)|([sdpgk])([1-4])?([0-9a-f]{6})?)")
_SIDE_BORDER_TOKEN = r"[tblr](?:0|[sdpgk][1-4]?(?:[0-9a-f]{6})?)"
CELL_BORDERS = re.compile(rf"bordes(?:-(?:_|{_SIDE_BORDER_TOKEN}(?:_{_SIDE_BORDER_TOKEN})*))+")
TABLE_OPTIONS = (*TABLE_ALIGNS, *TABLE_BORDERS, *TABLE_STYLES, *TABLE_BORDER_STYLES, *TABLE_POS)
COL_WIDTHS = re.compile(r"anchos(?:-\d{1,3})+")  # ancho de cada columna en %, arrastrando su borde: «anchos-30-70»
# Alineación vertical de cada celda, una letra por celda («vertical-ma»: la primera en medio); sin ella, arriba
CELL_VALIGNS = {"a": "top", "m": "middle", "b": "bottom"}
CELL_VALIGN = re.compile(r"vertical-[amb]+")
# Celdas unidas a lo ancho: cuántas columnas ocupa cada celda de la fila («unir-2-1»).
CELL_SPANS = re.compile(r"unir(?:-\d{1,2})+")
CELL_ROWSPANS = re.compile(r"alto(?:-\d{1,9})+")
# Primera fila de una tabla pegada a otra sin cabecera: sin esta marca, al recargar las dos eran una sola
TABLE_NEW = "nueva"
TABLE_PREFIX = re.compile(
    r"<tabla((?: (?:cabecera|nueva|alinear-[icdj]+|vertical-[amb]+|unir(?:-\d{1,2})+|"
    + CELL_ROWSPANS.pattern + r"|anchos(?:-\d{1,3})+|" + TABLE_WIDTH.pattern + r"|" + CELL_BGS.pattern
    + r"|" + CELL_BORDERS.pattern + r"|" + FRAME_COLOR.pattern + r"|" + NO_GLOW + r"|" + "|".join(TABLE_OPTIONS) + r"))*)>"
)


def table_starts(align):
    """¿La fila de tabla empieza una tabla nueva? Sí con cabecera o con «nueva»."""
    head, options = table_options(align)
    return head or TABLE_NEW in options


def table_align(head=False, options=()):
    """Alineación (Block.align) de una fila de tabla: "table", "table-head" y sus opciones tras «:»."""
    colors = {m[1]: m[0] for o in options if (m := FRAME_COLOR.fullmatch(o))}
    no_glow = NO_GLOW in options and "brillo" not in colors
    widths = [o for o in options if TABLE_WIDTH.fullmatch(o) and 20 <= int(o[6:]) < 100][:1]
    chosen = ([TABLE_NEW] * (TABLE_NEW in options and not head)
              + [o for o in TABLE_ALIGNS if o in options] + [o for o in options if CELL_ALIGN.fullmatch(o)][:1]
              + [o for o in options if CELL_VALIGN.fullmatch(o)][:1] + [o for o in options if CELL_SPANS.fullmatch(o)][:1]
              + [o for o in options if CELL_ROWSPANS.fullmatch(o)][:1]
              + [o for o in options if CELL_BGS.fullmatch(o)][:1]
              + [o for o in options if CELL_BORDERS.fullmatch(o)][:1]
              + [o for o in TABLE_BORDERS if o in options] + [o for o in options if COL_WIDTHS.fullmatch(o)][:1]
              + [o for o in options if o in TABLE_STYLES][:1]
              + [o for o in options if o in TABLE_BORDER_STYLES][:1]
              + widths + [o for o in options if o in TABLE_POS][:1]
              + [NO_GLOW] * no_glow + [colors[name] for name in FRAME_COLORS if name in colors])
    return ("table-head" if head else "table") + (":" + " ".join(chosen) if chosen else "")


def table_kept(options):
    """Conserva las opciones de tabla completa (bordes, anchos, estilo, posición y colores) al editar una fila."""
    return [o for o in options if o in TABLE_BORDERS or o in TABLE_STYLES or o in TABLE_BORDER_STYLES
            or o in TABLE_POS or o == NO_GLOW or COL_WIDTHS.fullmatch(o) or TABLE_WIDTH.fullmatch(o)
            or FRAME_COLOR.fullmatch(o)]


def table_colors(options):
    """{nombre de FRAME_COLORS: '#rrggbb'} de las opciones de una tabla; 'brillo': 'none' si lleva sin-brillo."""
    colors = {m[1]: "#" + m[2] for o in options if (m := FRAME_COLOR.fullmatch(o))}
    if NO_GLOW in options and "brillo" not in colors:
        colors["brillo"] = "none"
    return colors


def table_width(options):
    """Ancho de la tabla en % (20..99), o 100 si no se indicó."""
    for o in options:
        if m := TABLE_WIDTH.fullmatch(o):
            val = int(m[1])
            if 20 <= val < 100:
                return val
    return 100


def table_pos(options):
    """Posición de la tabla ('pos-centro', 'pos-derecha' o '')."""
    return next((o for o in options if o in TABLE_POS), "")


def table_border_style(options):
    """Estilo de borde de tabla ('borde-doble', 'borde-punteado', 'borde-discontinuo' o '')."""
    return next((o for o in options if o in TABLE_BORDER_STYLES), "")


def cell_bgs(options, count):
    """['#rrggbb' o ''] de las count celdas de una fila según su «fondos-…»."""
    raw = next((o.split("-")[1:] for o in options if CELL_BGS.fullmatch(o)), [])
    return [("" if v == "_" else "#" + v) for v in (raw + ["_"] * count)[:count]]


def cell_bgs_options(colors):
    """Opción «fondos-…» para una fila con esos colores de celda ('#rrggbb' o '')."""
    clean = [(c or "").lstrip("#").lower() for c in colors]
    clean = [c if len(c) == 6 and all(ch in "0123456789abcdef" for ch in c) else "_" for c in clean]
    while clean and clean[-1] == "_":
        clean.pop()
    return ["fondos-" + "-".join(clean)] if clean else []


def parse_cell_border_token(token):
    """Token de bordes propios de una celda ('_' o 't0_bd3ffd700') -> {lado: {style, width, color}}."""
    if not token or token == "_":
        return {}
    out = {}
    for part in token.split("_"):
        if m := _SIDE_BORDER_RE.fullmatch(part):
            side = _CODE_BORDER_SIDE[m[1]]
            if m[2] == "0":
                out[side] = {"style": "none", "width": 0, "color": ""}
            else:
                st = _CODE_BORDER_STYLE[m[3]]
                w = int(m[4]) if m[4] else 0
                col = "#" + m[5] if m[5] else ""
                if st or w or col:
                    out[side] = {"style": st, "width": w, "color": col}
    return out


def encode_cell_border(spec):
    """{lado: {style, width, color}} de una celda -> token canónico ('_' si no lleva bordes propios)."""
    if not isinstance(spec, dict) or not spec:
        return "_"
    parts = []
    for side in BORDER_SIDES:
        entry = spec.get(side)
        if not isinstance(entry, dict):
            continue
        code = _BORDER_SIDE_CODE[side]
        st = (entry.get("style") or "").lower()
        if st == "none":
            parts.append(f"{code}0")
            continue
        if st not in _BORDER_STYLE_CODE:
            st = ""
        try:
            w = int(entry.get("width") or 0)
        except (TypeError, ValueError):
            w = 0
        w = w if 1 <= w <= 4 else 0
        raw_col = (entry.get("color") or "").lstrip("#").lower()
        col = raw_col if len(raw_col) == 6 and all(ch in "0123456789abcdef" for ch in raw_col) else ""
        if st or w or col:
            parts.append(f"{code}{_BORDER_STYLE_CODE[st]}{str(w) if w else ''}{col}")
    return "_".join(parts) if parts else "_"


def cell_borders(options, count):
    """[{lado: {style, width, color}}, …] de las count celdas de una fila según su «bordes-…»."""
    raw = next((o.split("-")[1:] for o in options if CELL_BORDERS.fullmatch(o)), [])
    return [parse_cell_border_token(v) for v in (raw + ["_"] * count)[:count]]


def cell_borders_options(borders):
    """Opción «bordes-…» para una fila con esos bordes propios por celda."""
    clean = [encode_cell_border(spec) for spec in (borders or ())]
    while clean and clean[-1] == "_":
        clean.pop()
    return ["bordes-" + "-".join(clean)] if clean else []


def effective_cell_border(options, side, first, last, left, right, override=None, colors=None, style=""):
    """(ancho_px, estilo_css, color_hex) efectivo de un lado de celda, combinando el borde global y el propio."""
    colors = table_colors(options) if colors is None else colors
    t_style = style or next((o for o in options if o in TABLE_STYLES), "")
    base_style = _TABLE_BORDER_CSS.get(table_border_style(options), "solid")
    base_width = 3 if base_style == "double" else 1
    base_color = colors.get("borde") or ("#00219b" if t_style == "juego" else "#888888")
    if isinstance(override, dict) and override:
        ov_style = (override.get("style") or "").lower()
        if ov_style == "none":
            return 0, "none", ""
        eff_style = ov_style if ov_style in ("solid", "double", "dotted", "dashed") else base_style
        eff_width = int(override.get("width") or 0) or (3 if eff_style == "double" else 1)
        if eff_style == "double" and eff_width < 3:
            eff_width = 3
        eff_color = override.get("color") or base_color
        return eff_width, eff_style, eff_color
    gone = {
        "top": ("sin-arriba" if first else "sin-horizontales") in options,
        "bottom": ("sin-abajo" if last else "sin-horizontales") in options,
        "left": ("sin-izquierda" if left else "sin-verticales") in options,
        "right": ("sin-derecha" if right else "sin-verticales") in options,
    }[side]
    if gone:
        return 0, "none", ""
    return base_width, base_style, base_color


_OPP_SIDE = {"top": "bottom", "bottom": "top", "left": "right", "right": "left"}


def apply_selection_borders(rects, borders_map, selected, edge, spec=None):
    """Aplica spec ({style, width, color} o None para heredar) a los bordes edge ('top'|'bottom'|'left'|'right'|
    'outer'|'inner_h'|'inner_v'|'all'|'reset') de las celdas selected (conjunto de (r, c)) y sincroniza el lado
    compartido de las celdas vecinas para que border-collapse pinte el trazo pedido en Qt y en cualquier lector."""
    if not selected:
        return borders_map
    if edge == "reset":
        for rc in selected:
            borders_map[rc] = {}
        return borders_map
    occ = {}
    for r, c, rs, cs in rects:
        for rr in range(r, r + rs):
            for cc in range(c, c + cs):
                occ[rr, cc] = (r, c, rs, cs)

    def neighbors_of(r, c, rs, cs, side):
        if side == "top":
            return {occ[r - 1, cc] for cc in range(c, c + cs) if (r - 1, cc) in occ}
        if side == "bottom":
            return {occ[r + rs, cc] for cc in range(c, c + cs) if (r + rs, cc) in occ}
        if side == "left":
            return {occ[rr, c - 1] for rr in range(r, r + rs) if (rr, c - 1) in occ}
        return {occ[rr, c + cs] for rr in range(r, r + rs) if (rr, c + cs) in occ}

    def put(rc, side, value):
        cell_d = dict(borders_map.get(rc) or {})
        if value is None:
            cell_d.pop(side, None)
        else:
            cell_d[side] = dict(value)
        borders_map[rc] = cell_d

    for r, c, rs, cs in rects:
        if (r, c) not in selected:
            continue
        for side in BORDER_SIDES:
            nbs = neighbors_of(r, c, rs, cs, side)
            has_in = any((nr, nc) in selected for nr, nc, _, _ in nbs)
            has_out = not nbs or any((nr, nc) not in selected for nr, nc, _, _ in nbs)
            want = (
                edge == "all"
                or (edge == side and has_out)
                or (edge == "outer" and has_out)
                or (edge == "inner_h" and side in ("top", "bottom") and has_in)
                or (edge == "inner_v" and side in ("left", "right") and has_in)
            )
            if not want:
                continue
            put((r, c), side, spec)
            opp = _OPP_SIDE[side]
            for nr, nc, nrs, ncs in nbs:
                if (nr, nc) in selected:
                    continue
                # Si la celda vecina no sobrepasa nuestra selección en ese eje, reflejamos exactamente el mismo borde;
                # si es una celda unida más ancha/alta, suprimimos su lado para no pisar el nuestro.
                if side in ("top", "bottom"):
                    boundary_row = r if side == "top" else r + rs - 1
                    fits = all((boundary_row, cc) in occ and occ[boundary_row, cc][:2] in selected
                               for cc in range(nc, nc + ncs))
                else:
                    boundary_col = c if side == "left" else c + cs - 1
                    fits = all((rr, boundary_col) in occ and occ[rr, boundary_col][:2] in selected
                               for rr in range(nr, nr + nrs))
                if fits:
                    put((nr, nc), opp, spec)
                elif spec is not None:
                    put((nr, nc), opp, {"style": "none", "width": 0, "color": ""})
    return borders_map


def table_css(options, style=""):
    """CSS en línea del elemento <table class="tabla …"> según su ancho, posición, colores y brillo."""
    rules = []
    w = table_width(options)
    pos = table_pos(options)
    if w < 100:
        rules.append(f"width: {w}%")
        if pos == "pos-centro":
            rules.append("margin: 0.8em auto")
        elif pos == "pos-derecha":
            rules.append("margin: 0.8em 0 0.8em auto")
    colors = table_colors(options)
    if "fondo" in colors:
        rules.append(f"background-color: {colors['fondo']}")
    if "texto" in colors:
        rules.append(f"color: {colors['texto']}")
    if colors.get("brillo") == "none":
        rules.append("box-shadow: none; text-shadow: none")
    elif "brillo" in colors:
        glow = colors["brillo"]
        rules.append(f"box-shadow: 0 0 10px 1px {glow}")
        if style == "juego":
            rules.append(f"text-shadow: -1px 0 10px {glow}, -1px 0 6px {glow}")
    return "; ".join(rules)


def col_widths(options, count):
    """[% de cada una] de las count columnas según su «anchos-…», o None si no lleva o es de otro número de ellas."""
    widths = next(([int(n) for n in o.split("-")[1:]] for o in options if COL_WIDTHS.fullmatch(o)), None)
    return widths if widths and len(widths) == count and all(widths) else None


def widths_option(widths):
    """«anchos-…» de esos % (enteros que suman 100)."""
    return "anchos-" + "-".join(str(w) for w in widths)


def cell_aligns(options, count):
    """Letras de CELL_ALIGNS de las count celdas de una fila: las de su «alinear-…», si no la de toda la fila."""
    codes = next((o[8:] for o in options if CELL_ALIGN.fullmatch(o)), None)
    if codes is None:
        codes = _ALIGN_LETTER[next((o for o in options if o in TABLE_ALIGNS), "")] * count
    return (codes + "i" * count)[:count]


def cell_valigns(options, count):
    """Letras de CELL_VALIGNS de las count celdas de una fila (las que faltan, arriba)."""
    codes = next((o[9:] for o in options if CELL_VALIGN.fullmatch(o)), "")
    return (codes + "a" * count)[:count]


def valign_options(codes):
    """Opción de alineación vertical de una fila con esas letras: ninguna si todas arriba."""
    return ["vertical-" + codes.rstrip("a")] if codes.strip("a") else []


def cell_spans(options, count):
    """Columnas que ocupa cada una de las count celdas de una fila (las que faltan, una)."""
    spans = next(([max(1, int(n)) for n in o.split("-")[1:]] for o in options if CELL_SPANS.fullmatch(o)), [])
    return (spans + [1] * count)[:count]


def spans_options(spans):
    """Opción de celdas unidas de una fila con esos anchos en columnas: ninguna si ninguna está unida."""
    return ["unir-" + "-".join(map(str, spans))] if any(s > 1 for s in spans) else []


def cell_rowspans(options, count):
    """Filas que ocupa cada celda de la fila; las que faltan ocupan una."""
    heights = next(([max(1, int(n)) for n in o.split("-")[1:]] for o in options if CELL_ROWSPANS.fullmatch(o)), [])
    return (heights + [1] * count)[:count]


def rowspans_options(heights):
    """Omite los unos finales, que ya son el alto por defecto."""
    end = max((i for i, height in enumerate(heights, 1) if height > 1), default=0)
    return ["alto-" + "-".join(map(str, heights[:end]))] if end else []


def table_row(body, options):
    cells = table_cells(body)
    return cells, cell_spans(options, len(cells)), cell_rowspans(options, len(cells))


class TableCell(NamedTuple):
    index: int | None
    column: int
    colspan: int
    rowspan: int


def table_grid(rows):
    """Columnas, celdas propias y origen de posiciones ocupadas. Cada fila trae (celdas, anchos, altos)."""
    grid, occupied = [], {}
    for r, (cells, spans, heights) in enumerate(rows):
        placed, col = [], 0
        # Un cuerpo vacío solo necesita celda si al final queda una columna libre.
        if cells != [""] or any(s > 1 for s in (*spans, *heights)):
            for n in range(len(cells)):
                span = spans[n] if n < len(spans) else 1
                height = min(heights[n] if n < len(heights) else 1, len(rows) - r)
                while any((r, c) in occupied for c in range(col, col + span)):
                    col += 1
                placed.append(TableCell(n, col, span, height))
                for rr in range(r, r + height):
                    for c in range(col, col + span):
                        occupied[rr, c] = r, col
                col += span
        grid.append(placed)
    cols = max((c + 1 for _, c in occupied), default=1)
    for r, placed in enumerate(grid):
        free = [c for c in range(cols) if (r, c) not in occupied]
        if not placed and free and rows[r][0] == [""]:
            placed.append(TableCell(0, free.pop(0), 1, 1))
        placed.extend(TableCell(None, c, 1, 1) for c in free)
        placed.sort(key=lambda cell: cell.column)
    return cols, grid, occupied


def table_rectangle(top, left, height, width, cells):
    """Amplía la selección hasta incluir enteras las celdas que toca; None si abarca una sola."""
    bottom, right = top + height, left + width
    while True:
        touched = [(r, c, h, w) for r, c, h, w in cells if r < bottom and c < right and r + h > top and c + w > left]
        if len(touched) < 2:
            return None
        bounds = (min(r for r, _, _, _ in touched), min(c for _, c, _, _ in touched),
                  max(r + h for r, _, h, _ in touched), max(c + w for _, c, _, w in touched))
        if bounds == (top, left, bottom, right):
            return top, left, bottom - top, right - left
        top, left, bottom, right = bounds


def cell_widths(options, count, *, placed=None, columns=None):
    """Suma los anchos de las columnas de cada celda para la hoja web, que muestra las filas por separado."""
    if placed is None:
        columns, (placed,), _ = table_grid([([None] * count, cell_spans(options, count), [])])
        widths = col_widths(options, columns) or ([100 / columns] * columns if columns > count else None)
        if not widths or not count:
            return [None] * count
    else:
        widths = col_widths(options, columns) or [100 / columns] * columns
        total = sum(widths)
        widths = [100 * width / total for width in widths]
    return [round(sum(widths[col:col + span]), 2) for _, col, span, _ in placed]


def align_options(codes):
    """Opciones de alineación de una fila con esas letras: ninguna si todas a la izquierda, la de la fila si son
    todas iguales y «alinear-…» si no."""
    if not codes.strip("i"):
        return []
    if len(set(codes)) == 1:
        return [next(word for word, letter in _ALIGN_LETTER.items() if letter == codes[0])]
    return ["alinear-" + codes.rstrip("i")]


def with_cell_aligns(options, codes):
    """Cambia la alineación de las celdas y conserva el formato de la tabla."""
    return table_kept(options) + align_options(codes)


def table_options(align):
    """(cabecera, [opciones]) de la alineación de una fila de tabla."""
    kind, _, chosen = align.partition(":")
    return kind == "table-head", chosen.split()


def align_prefix(align):
    """Prefijo de línea de una alineación (ALIGN_PREFIX, y las tablas con sus opciones); "" si no lleva."""
    if align.startswith("table"):
        head, options = table_options(align)
        return "<tabla" + " cabecera" * head + "".join(" " + o for o in options) + ">"
    if align in ALIGN_PREFIX:
        return ALIGN_PREFIX[align]
    return frame_prefix(align) if align.startswith("frame") else ""


def prefix_align(prefix):
    """Alineación de un prefijo de línea, al revés que align_prefix; "" si no es de una."""
    if m := TABLE_PREFIX.fullmatch(prefix):
        words = m[1].split()
        return table_align("cabecera" in words, words)
    if m := FRAME_PREFIX.fullmatch(prefix):
        words = m[1].split()
        side = "center" if "centro" in words else "right" if "derecha" in words else ""
        return frame_align(side, next((w for w in words if w in BOX_KINDS), ""), frame_style(words))
    return next((a for a, p in ALIGN_PREFIX.items() if p == prefix), "")


def group_table_blocks(blocks, breaks=()):
    """Agrupa las filas contiguas y deja los demás bloques sueltos; cada cabecera abre otra tabla."""
    run = []
    for k, block in blocks:
        table = block.kind == "p" and block.align.startswith("table") and k not in breaks
        # un hueco en k (una ilustración quitada) también separa: en el editor eran dos tablas
        if run and (not table or table_starts(block.align) or k != run[-1][0] + 1):
            yield True, run
            run = []
        if table:
            run.append((k, block))
        else:
            yield False, [(k, block)]
    if run:
        yield True, run


def table_parts(rows, marks=None, *, epub2=False):
    """Una pieza XHTML por fila (texto, cabecera, opciones), para colocar su sello y sus marcas de página."""
    if not rows:
        return []
    parsed = [table_row(body, options) for body, _, options in rows]
    cols, grid, occupied = table_grid(parsed)
    head, options = rows[0][1:]
    # XHTML 1.1 exige al menos una fila de cuerpo si hay thead.
    # Un alto que sale de la cabecera necesita compartir el grupo de filas con el cuerpo.
    thead = head and (len(rows) > 1 or not epub2) and all(cell.rowspan == 1 for cell in grid[0])
    style = next((o for o in options if o in TABLE_STYLES), "")
    widths = col_widths(options, cols) or [100 / cols] * cols
    columns = "".join(f'<col style="width: {width:.6g}%"/>' for width in widths)
    t_css, colors = table_css(options, style), table_colors(options)
    t_style_attr = f' style="{t_css}"' if t_css else ""
    opening = f'<table class="tabla{" " + style if style else ""}"{t_style_attr}><colgroup>{columns}</colgroup>'
    anchors = {}
    if marks is not None:
        for r, (placed, mark) in enumerate(zip(grid, marks)):
            if mark:
                # Una fila tapada conserva su ancla dentro de una celda que la abarca.
                key = (r, placed[0].column) if placed else occupied[r, 0]
                anchors[key] = anchors.get(key, "") + mark
    parts = []
    for r, ((cells, _, _), placed, (_, _, row_options)) in enumerate(zip(parsed, grid, rows)):
        first, last = r == 0, r == len(parsed) - 1
        tag = "th" if head and first else "td"
        codes, vcodes = cell_aligns(row_options, len(cells)), cell_valigns(row_options, len(cells))
        bgs = cell_bgs(row_options, len(cells))
        cborders = cell_borders(row_options, len(cells))
        rendered = []
        for n, col, span, height in placed:
            cell, code, vcode, cbg, cb = (
                (cells[n], codes[n], vcodes[n], bgs[n], cborders[n]) if n is not None else ("", "i", "a", "", {})
            )
            colspan = f' colspan="{span}"' if span > 1 else ""
            rowspan = f' rowspan="{height}"' if height > 1 else ""
            css = _cell_style(options, first, r + height == len(rows), col == 0, col + span == cols, code, vcode, cbg,
                              colors, cb, style)
            mark = anchors.get((r, col), "")
            rendered.append(f"<{tag}{colspan}{rowspan}{css}>{mark}{cell}</{tag}>")
        body_number = r if head else r + 1
        stripe = ' class="par"' if style == "cebra" and body_number > 0 and body_number % 2 == 0 else ""
        part = f'<tr{stripe}>{"".join(rendered)}</tr>'
        if first:
            part = opening + ("<thead>" if thead else "<tbody>") + part
            if thead:
                part += "</thead>" if last else "</thead><tbody>"
        if last:
            part += ("" if thead and first else "</tbody>") + "</table>"
        parts.append(part)
    return parts


def table_cells(body):
    """Celdas de una fila de tabla del editor («Nivel | <b>5</b>»), cada una con sus etiquetas cerradas: una negrita
    que cruza celdas («<b>A | B</b>», Ctrl+B en la fila entera) se cierra y se reabre en cada una (partida tal cual
    daba <td><b>A</td><td>B</b></td>, XHTML roto)."""
    cells, carried = [], ""
    for cell in TABLE_CELL.split(body):
        cell = carried + cell.strip()
        opened = _unclosed(cell)
        cells.append(cell + "".join(f"</{name}>" for name, _ in reversed(opened)))
        carried = "".join(whole for _, whole in opened)
    return cells


def _cell_style(options, first, last, left, right, code, vcode, bg="", colors=None, borders=None, style=""):
    """Quita ambos lados de cada borde interior oculto y aplica color/estilo de borde, texto, fondo y bordes propios
    de celda. colors: table_colors(options), calculado una vez por tabla."""
    rules = ([f"text-align: {CELL_ALIGNS[code]}"] if code != "i" else []) + (
        [f"vertical-align: {CELL_VALIGNS[vcode]}"] if vcode != "a" else [])
    colors = table_colors(options) if colors is None else colors
    if bg:
        rules.append(f"background-color: {bg}")
    if "texto" in colors:
        rules.append(f"color: {colors['texto']}")
    bstyle = _TABLE_BORDER_CSS.get(table_border_style(options), "")
    if bstyle:
        rules.append(f"border-style: {bstyle}")
        if bstyle == "double":
            rules.append("border-width: 3px")
    if "borde" in colors:
        rules.append(f"border-color: {colors['borde']}")
    gone = {"top": ("sin-arriba" if first else "sin-horizontales") in options,
            "bottom": ("sin-abajo" if last else "sin-horizontales") in options,
            "left": ("sin-izquierda" if left else "sin-verticales") in options,
            "right": ("sin-derecha" if right else "sin-verticales") in options}
    borders = borders or {}
    for side in BORDER_SIDES:
        if side in borders:
            bw, bs, bc = effective_cell_border(options, side, first, last, left, right, borders[side], colors, style)
            rules.append(f"border-{side}: 0" if bw <= 0 or bs == "none" else f"border-{side}: {bw}px {bs} {bc}")
        elif gone[side]:
            rules.append(f"border-{side}: 0")
    return f' style="{"; ".join(rules)}"' if rules else ""


def _unclosed(text):
    """Las etiquetas que text deja abiertas, en orden: [(nombre, etiqueta entera)]. Un cierre de más se ignora."""
    stack = []
    for m in re.finditer(r"<(/?)([A-Za-z][\w:.-]*)[^<>]*?(/?)>", text):
        if m[3] or m[2].lower() in VOID_ELEMENTS:
            continue
        if not m[1]:
            stack.append((m[2], m[0]))
        elif stack and stack[-1][0] == m[2]:
            stack.pop()
    return stack


def link_targets(text, resolve):
    """Enlaces internos del editor (href="lnc:cap:Título") con su archivo: resolve(título) -> href ("#" si no está)."""
    from urllib.parse import unquote
    return re.sub(r'href="lnc:cap:([^"]*)"', lambda m: f'href="{html.escape(resolve(unquote(m[1])) or "#")}"', text)


def box_kind(align):
    """Tipo del recuadro de una alineación («frame-center:carta simple» -> «carta»); "" si es el de siempre o no es uno."""
    if not align or not align.startswith("frame"):
        return ""
    words = align.partition(":")[2].split()
    return words[0] if words and words[0] in BOX_KINDS else ""


def box_border(align):
    """Estilo (frame_style: borde y colores) del recuadro de una alineación («frame-center:juego redondeado
    fondo-112233» -> «redondeado fondo-112233»); "" si usa el borde y los colores de su tipo."""
    if not align or not align.startswith("frame"):
        return ""
    return frame_style(align.partition(":")[2])



def split_prefix(line):
    """(prefijo, resto) de una línea de section_text: "# " de un título, el de una alineación o la etiqueta de
    apertura del párrafo (Block.opening). Todo el que lea líneas lo quita aquí."""
    if m := OPENING.match(line):
        return m[0], line[m.end():]
    if line.startswith("<tabla") and (m := TABLE_PREFIX.match(line)):  # con sus opciones: no caben en la lista
        return m[0], line[m.end():]
    if line.startswith("<marco") and (m := FRAME_PREFIX.match(line)):  # con sus colores: no caben en la lista
        return m[0], line[m.end():]
    if line.startswith(_LINE_PREFIXES):  # casi nunca: una sola comparación antes de buscar cuál
        for prefix in _LINE_PREFIXES:
            if line.startswith(prefix):
                return prefix, line[len(prefix):]
    return "", line
# Versalitas en el libro: <small> y no <span>, que cortaría la nota (<span class="nota">…</span>) que la lleve
SC_OPEN, SC_CLOSE = '<small class="sc">', "</small>"
BULLETS = "■◆●▪•◇□▶►◼"  # viñetas: dentro de un recuadro, las líneas sin ella van sangradas bajo la anterior


def section_text(book, start, end):
    """Texto editable de los bloques start..end-1: un párrafo por línea (con <i>/<b>), "# " delante
    de un título, y las ilustraciones y separadores como marcas "[Ilustración N]" / "[Separador N]"
    (N, el índice del bloque) para poder moverlos o borrarlos."""
    return "\n\n".join(_line(book.blocks[k], k) for k in range(start, end))


def _line(b, k):
    """Línea de section_text del bloque b, que es el número k del libro."""
    if b.kind in ("p", "heading") and b.opening:
        text = NOTE.sub(r"[Nota: \1]", b.html).replace(SC_OPEN, "<sc>").replace(SC_CLOSE, "</sc>")
        return b.opening + line_unescape(text)
    if b.kind == "p":
        prefix = align_prefix(b.align)
        text = line_unescape(NOTE.sub(r"[Nota: \1]", b.html).replace(SC_OPEN, "<sc>").replace(SC_CLOSE, "</sc>"))
        return prefix + (HASH + text[1:] if not prefix and text.startswith("# ") else text)
    if b.kind == "heading":  # su nota, como en un párrafo: salía como <span class="nota"> y se rehacía al guardar
        return "# " + line_unescape(NOTE.sub(r"[Nota: \1]", b.html).replace(SC_OPEN, "<sc>").replace(SC_CLOSE, "</sc>"))
    if is_rule(b):
        return "<hr/>"
    if b.kind == "image":
        return f"{IMAGE_ALIGNS.get(b.align, '')}[Ilustración {k}]"
    return f"[Separador {k}]"


def is_rule(b):
    """Una raya <hr> (del EPUB o escrita en el código): el elemento de HTML tal cual, nunca un separador de escena."""
    return b.kind == "break" and b.tag == "hr" and not b.image and not b.html


def _balanced(out):
    """Cada etiqueta abierta se cierra, en orden (las vacías, como <br/>, no cuentan)."""
    stack = []
    for close, tag, empty in re.findall(r"<(/?)([A-Za-z][\w:.-]*)[^<>]*?(/?)>", out):
        if empty or tag.lower() in VOID_ELEMENTS:
            continue
        if not close:
            stack.append(tag)
        elif not stack or stack.pop() != tag:
            return False
    return not stack


def is_raw_table(item):
    """¿Es un bloque o línea de tabla HTML preservada (<table …>)?"""
    if isinstance(item, str):
        m = OPENING.match(item)
        return bool(m and m[1].lower() == "table")
    return getattr(item, "kind", "") == "p" and bool(getattr(item, "opening", "")) and is_raw_table(item.opening)


def _raw_tag(m):
    """Etiqueta de un EPUB de entrada escrita en el editor (furigana, span con clase): vuelve a ser etiqueta."""
    attrs = _EVENT_ATTR.sub("", _ATTR_ENTITY.sub("&", m[3]))
    return f"<{m[1]}{m[2]}{attrs}{'/' if m[4] or m[2] in VOID_ELEMENTS else ''}>"


def _raw_link(m):
    """Enlace escrito en el editor (nota de un EPUB, web): vuelve a ser enlace. Uno javascript: se queda como texto."""
    attrs = _EVENT_ATTR.sub("", _ATTR_ENTITY.sub("&", m[1]))
    return m[0] if "javascript:" in html.unescape(attrs).lower() else f"<a{attrs}>{m[2]}</a>"


def _inline_table(text):
    """Contenido de una tabla HTML preservada (<table …>…): conserva estructura y estilos de filas/celdas."""
    out = html.escape(BAD_XML.sub("", text), quote=False)
    out = INLINE.sub(r"<\1\2>", re.sub("&amp;lt;" + _AHEAD, "\x00", out))
    out = RAW_LINK.sub(_raw_link, RAW_TABLE_TAG.sub(_raw_tag, out))
    out = out if _balanced(out) else TAGS.sub("", out)
    out = LINK_MARK.sub(lambda m: f'<a href="{m[1]}">{m[2]}</a>' if _balanced(m[2]) else m[0], out)
    out = NOTE_MARK.sub(lambda m: f'<span class="nota">{m[1]}</span>' if _balanced(m[1]) else m[0], out)
    return ICON_MARK.sub(r"<\1>", out).replace("<sc>", SC_OPEN).replace("</sc>", SC_CLOSE).replace("\x00", "&lt;")


def _inline(text):
    """Línea escrita por el usuario a XHTML: escapada, salvo <i> y <b>, que se conservan si están bien
    cerradas; si no, se quitan para no romper el EPUB. "[Nota: …]" vuelve a ser la nota al pie, si
    dentro las etiquetas también cierran (si no, cruzarían el límite de la nota)."""
    out = html.escape(BAD_XML.sub("", text), quote=False)  # un control rompe el XML
    out = "#" + out[len("&amp;#35;"):] if out.startswith("&amp;#35;") else out  # «&#35; »: un «# » de texto (HASH)
    out = INLINE.sub(r"<\1\2>", re.sub("&amp;lt;" + _AHEAD, "\x00", out))  # «&lt;b>»: el texto «<b>», no negrita
    out = RAW_LINK.sub(_raw_link, RAW_TAG.sub(_raw_tag, out))
    out = out if _balanced(out) else TAGS.sub("", out)
    out = LINK_MARK.sub(lambda m: f'<a href="{m[1]}">{m[2]}</a>' if _balanced(m[2]) else m[0], out)
    out = NOTE_MARK.sub(lambda m: f'<span class="nota">{m[1]}</span>' if _balanced(m[1]) else m[0], out)
    return ICON_MARK.sub(r"<\1>", out).replace("<sc>", SC_OPEN).replace("</sc>", SC_CLOSE).replace("\x00", "&lt;")


def _strip_section_line(line):
    """Quita los espacios de separación; los de un pre forman parte del texto."""
    line = line.lstrip()
    opened = OPENING.match(line)
    return line if opened and opened[1] == "pre" else line.rstrip()


def edit_section(book, start, end, text, folder=None, exact=False):
    """Cambia los bloques start..end-1 por el texto editado (formato de section_text). Las marcas
    recuperan su ilustración o separador; "# Título" crea un título; una línea de solo símbolos
    ("* * *") crea un separador; "[Imagen nombre]", una ilustración nueva con ese archivo de folder. Ajusta book.candidates y devuelve {índice viejo: índice nuevo} de los
    bloques que siguen en el libro (los párrafos se sustituyen: no están). exact: el texto es de ahora (el editor
    escribe «<center>»); sin él, una revisión vieja: un párrafo centrado sin «<center>» sigue siendo el mismo."""
    old = book.blocks
    page = old[start - 1].page if start else 1
    # Un párrafo o título sin cambios sigue igual (página, recuadro, centrado); lo cambiado o nuevo toma
    # la página del anterior
    # Línea -> sus bloques en orden: una repetida («「────ッ」») toma cada vez el siguiente, no siempre el primero
    # (en un EPUB eso la escribía en el elemento de la otra)
    same = {}
    for k in range(start, end):
        if old[k].kind in ("p", "heading"):
            line = _strip_section_line(_line(old[k], k))
            for key in dict.fromkeys((line, line if exact else line.removeprefix(CENTER))):  # vieja: sin <center>
                same.setdefault(key, []).append(old[k])
    lines = [line for raw in text.splitlines() if (line := _strip_section_line(raw))]
    # Párrafo cambiado en su sitio, uno por uno (errata, traducción): sigue siendo el mismo del PDF y conserva
    # su página y su recuadro. Unir o partir párrafos no cuadra uno a uno y toma la página del anterior.
    origin = {}
    baseline = [_strip_section_line(_line(old[k], k)) for k in range(start, end)]
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, baseline, lines, autojunk=False).get_opcodes():
        if op == "replace" and i2 - i1 == j2 - j1:
            origin |= {j1 + n: (start + i1 + n, old[start + i1 + n]) for n in range(i2 - i1)
                       if old[start + i1 + n].kind in ("p", "heading")}
    new, kept, renamed_heads = [], {}, {}
    for j, line in enumerate(lines):
        img_align, img_tok, img_pic = split_image_token(line)
        m = img_tok or TOKEN.fullmatch(line)
        k = int(m.group(2)) if m else -1
        picture = img_pic or PICTURE.fullmatch(line)
        if picture:  # sin su archivo, descartada: el bloque sigue ahí y los cambios de después cuadran
            path = Path(folder) / picture[2] if folder else None
            kind = "break" if picture[1] == "Separador" else "image"
            new.append(Block(kind, page, image=path.read_bytes(), align=img_align if kind == "image" else "")
                       if path and path.is_file() else Block(kind, page, keep=False))
            continue
        if m and start <= k < end and k not in kept and old[k].kind == ("image" if m.group(1) == "Ilustración" else "break"):
            kept[k] = start + len(new)
            blk = old[k]
            new.append(replace(blk, align=img_align) if blk.kind == "image" and blk.align != img_align else blk)
            page = blk.page
        elif line in same:
            was = same[line].pop(0) if len(same[line]) > 1 else same[line][0]  # el último sirve a las copias de más
            new.append(replace(was))  # copia: la línea puede estar dos veces
            page = was.page
        elif (opened := OPENING.match(line)) and (body := line[opened.end():] if opened[1].lower() == "pre"
                                                   else line[opened.end():].strip()):
            tag = opened[1].lower()
            inner = _inline_table(body) if tag == "table" else _inline(body)
            new.append(Block("heading" if tag in HEADING_TAGS else "p", page, inner,
                             tag=tag, opening=opened[0]))
        elif line.startswith("# ") and line[2:].strip():
            new.append(Block("heading", page, _inline(line[2:].strip())))
        elif RULE_LINE.fullmatch(line):  # <hr>: el de antes si queda uno (EPUB: su elemento), si no uno nuevo
            k = next((k for k in range(start, end) if is_rule(old[k]) and k not in kept), None)
            if k is not None:
                kept[k] = start + len(new)
            new.append(old[k] if k is not None else Block("break", page, "", tag="hr"))
        elif SCENE_BREAK.fullmatch(line):
            new.append(Block("break", page, html.escape(line, quote=False)))
        else:
            prefix, rest = split_prefix(line)
            align = prefix_align(prefix)
            new.append(Block("p", page, _inline(rest.strip() if align else line), align=align))
        if j in origin and new[-1].kind in ("p", "heading") and not (m or line in same):
            old_k, was = origin[j]
            page = new[-1].page = was.page
            new[-1].rect = was.rect
            now = new[-1]
            if was.src and was.kind in ("p", "heading"):  # EPUB de entrada: se escribe en el mismo elemento
                now.src, now.orig, now.title = was.src, was.orig, was.title
                now.tag = now.tag or was.tag
            if was.kind == now.kind == "heading":
                now.image = was.image  # el título dibujado (Witch 1) sigue con su nombre corregido o traducido
                renamed_heads[old_k] = start + len(new) - 1  # un título editado sigue siendo capítulo si lo era
            # Traducido sin la marca (revisiones de antes de los recuadros, o la IA la quitó): sigue en su recuadro
            # y con su viñeta. Quitar solo el recuadro deja el mismo texto, y eso no se toca.
            if (was.kind == now.kind == "p" and was.align == "frame" and not now.align
                    and _plain(was) != _plain(now)):
                now.align = "frame"
                bullet = _plain(was)[:1]
                if bullet in BULLETS and _plain(now)[:1] not in BULLETS:
                    now.html = f"{bullet} {now.html}"
    if new and start < end and old[start].shell and not new[0].shell:  # la cabecera sigue con su capítulo
        new[0] = replace(new[0], shell=old[start].shell)
    book.blocks = old[:start] + new + old[end:]
    mapping = _Shift(start, end, len(new) - (end - start), kept, len(old))
    book.candidates = [mapping[k] if k in mapping else renamed_heads[k]
                       for k in book.candidates if k in mapping or k in renamed_heads]
    return mapping


def set_title_html(book, k, text):
    """El título k con el formato escrito en el editor (text: su línea sin «# »). Una lista nueva: el deshacer
    de la ventana guarda la de antes."""
    blocks = list(book.blocks)
    blocks[k] = replace(blocks[k], html=_inline(text))
    book.blocks = blocks


class _Shift(collections.abc.Mapping):
    """{índice viejo: nuevo} de edit_section, calculado al pedirlo: hecho entero, «Todos» de la búsqueda (920
    párrafos de Eminence 7) llenaba 920 diccionarios de 8000 bloques y tardaba 0,6 s."""

    def __init__(self, start, end, delta, kept, size):
        self.start, self.end, self.delta, self.kept, self.size = start, end, delta, kept, size

    def __getitem__(self, k):
        if 0 <= k < self.start:
            return k
        if self.end <= k < self.size:
            return k + self.delta
        return self.kept[k]

    def __iter__(self):
        yield from range(self.start)
        yield from self.kept
        yield from range(self.end, self.size)

    def __len__(self):
        return self.start + len(self.kept) + self.size - self.end

    def __repr__(self):
        return repr(dict(self))



@_memo  # el informe de calidad lo pide por párrafo tras cada edición
def _letters(text):
    return sum(map(str.isalpha, text))


def _plain(block):
    return _unhtml(block.html)


@_memo  # tras una edición casi todos los párrafos siguen igual
def _unhtml(text):
    if "icono" in text:  # «así ♡ y» sin el icono es «así y», no «así  y»
        text = ICON_TAG.sub("", text.replace(' <img class="icono"', '<img class="icono"'))
    return html.unescape(TAGS.sub("", text))



def move_section(book, start, end, dest):
    """Mueve los bloques start..end-1 para que empiecen donde estaba el bloque dest (dest fuera del
    tramo; len(blocks) los lleva al final). Ajusta book.candidates y devuelve {índice viejo: nuevo}."""
    order = list(range(len(book.blocks)))
    moved = order[start:end]
    rest = order[:start] + order[end:]
    at = rest.index(dest) if dest < len(order) else len(rest)
    order = rest[:at] + moved + rest[at:]
    mapping = {old: new for new, old in enumerate(order)}
    book.blocks = [book.blocks[k] for k in order]
    book.candidates = sorted(mapping[k] for k in book.candidates)
    return mapping



def _words_around(shown, start, end):
    """Amplía start..end a palabras enteras; si no abarca nada (falta algo, como un «de»), a la palabra de antes
    y la de después: un subrayado de un espacio no se ve."""
    if start == end:
        while start > 0 and shown[start - 1].isspace():
            start -= 1
    while start > 0 and not shown[start - 1].isspace():
        start -= 1
    while end < len(shown) and not shown[end].isspace():
        end += 1
    return start, end


def shown_text(b, k):
    """El texto del bloque k como lo muestra el editor: sin etiquetas, con «[Nota: …]» y el icono como un carácter.
    Sobre él van las posiciones de Issue.span (el informe lo enseña con lo señalado resaltado)."""
    shown = TAGS.sub("", ICON.sub("￼", _line(b, k)))  # en la hoja, el icono es un objeto: un carácter
    return shown[2:] if b.kind == "heading" else shown


