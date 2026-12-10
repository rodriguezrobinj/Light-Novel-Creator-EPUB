"""Lectura de archivos Word (.docx) en bloques editables, con soporte híbrido de tablas."""

import collections
import colorsys
import html
import io
import os
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from PIL import Image

from lnc.util import registro

from .images import _jpeg
from .markup import (
    SCENE_BREAK,
    TABLE_BORDERS,
    _inline,
    _plain,
    align_options,
    frame_align,
    frame_style,
    rowspans_options,
    spans_options,
    table_align,
    valign_options,
    widths_option,
)
from .model import Block, Book, BookError, _series_volume
from .pdf_layout import KEYWORDS
from .sections import _credits

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
R_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
A_NS = "http://schemas.openxmlformats.org/drawingml/2006/main"
V_NS = "urn:schemas-microsoft-com:vml"
W14_NS = "http://schemas.microsoft.com/office/word/2010/wordml"
DC_NS = "http://purl.org/dc/elements/1.1/"
CP_NS = "http://schemas.openxmlformats.org/package/2006/metadata/core-properties"
DCTERMS_NS = "http://purl.org/dc/terms/"
REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"

W = f"{{{W_NS}}}"
R = f"{{{R_NS}}}"
A = f"{{{A_NS}}}"
V = f"{{{V_NS}}}"
W14 = f"{{{W14_NS}}}"

OLE2_MAGIC = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"

# Colores de resaltado de Word (w:highlight) -> hex CSS
HIGHLIGHT_COLORS = {
    "yellow": "#ffff00", "green": "#00ff00", "cyan": "#00ffff", "magenta": "#ff00ff",
    "blue": "#0000ff", "red": "#ff0000", "darkBlue": "#000080", "darkCyan": "#008080",
    "darkGreen": "#008000", "darkMagenta": "#800080", "darkRed": "#800000",
    "darkYellow": "#808000", "darkGray": "#808080", "lightGray": "#c0c0c0",
    "black": "#000000", "white": "#ffffff",
}

# Paleta por defecto de Office si el .docx no trae word/theme/theme1.xml
DEFAULT_THEME = {
    "dk1": "000000", "lt1": "ffffff", "dk2": "44546a", "lt2": "e7e6e6",
    "accent1": "4472c4", "accent2": "ed7d31", "accent3": "a5a5a5",
    "accent4": "ffc000", "accent5": "5b9bd5", "accent6": "70ad47",
    "hlink": "0563c1", "folHlink": "954f72",
}
THEME_ALIAS = {
    "dark1": "dk1", "light1": "lt1", "dark2": "dk2", "light2": "lt2",
    "text1": "dk1", "background1": "lt1", "text2": "dk2", "background2": "lt2",
    "tx1": "dk1", "bg1": "lt1", "tx2": "dk2", "bg2": "lt2",
    "hyperlink": "hlink", "followedHyperlink": "folHlink",
}

# Estilo de borde OOXML -> CSS border-style
BORDER_CSS_STYLE = {
    "single": "solid", "thick": "solid", "wave": "solid", "doubleWave": "double",
    "double": "double", "triple": "double",
    "dotted": "dotted", "dotDash": "dashed", "dotDotDash": "dashed",
    "dashed": "dashed", "dashSmallGap": "dashed", "dashDotStroked": "dashed",
    "thinThickSmallGap": "double", "thickThinSmallGap": "double",
    "thinThickMediumGap": "double", "thickThinMediumGap": "double",
    "thinThickLargeGap": "double", "thickThinLargeGap": "double",
    "inset": "inset", "outset": "outset",
    "threeDEmboss": "ridge", "threeDEngrave": "groove",
    "none": "none", "nil": "none",
}

HEADING_ID = re.compile(r"^(?:heading|t[ií]tulo|titulo|ttulo|encabezado)\s*([1-6])$", re.I)
HEX6 = re.compile(r"^[0-9a-fA-F]{6}$")
NUM_LIST_STYLE = {
    "bullet": "disc", "decimal": "decimal", "decimalZero": "decimal",
    "lowerLetter": "lower-alpha", "upperLetter": "upper-alpha",
    "lowerRoman": "lower-roman", "upperRoman": "upper-roman",
}
BORDER_SIDES = ("top", "bottom", "left", "right")


def _wattr(el, name, default=""):
    return el.get(W + name, default) if el is not None else default


def _bool_prop(el):
    """Propiedad booleana de Word (<w:b/> -> True, <w:b w:val="0"/> -> False, None -> no definida)."""
    if el is None:
        return None
    val = el.get(W + "val", "true").lower()
    return val not in ("0", "false", "off", "none")


def _tint_shade(hex6, tint="", shade=""):
    """Aplica themeTint (aclara hacia blanco) o themeShade (oscurece hacia negro) de OOXML."""
    r, g, b = (int(hex6[i:i + 2], 16) / 255.0 for i in (0, 2, 4))
    h, l, s = colorsys.rgb_to_hls(r, g, b)
    if tint and re.fullmatch(r"[0-9a-fA-F]{1,2}", tint):
        f = int(tint, 16) / 255.0
        l = l * f + (1.0 - f)
    elif shade and re.fullmatch(r"[0-9a-fA-F]{1,2}", shade):
        f = int(shade, 16) / 255.0
        l = l * f
    r, g, b = colorsys.hls_to_rgb(h, max(0.0, min(1.0, l)), s)
    return f"#{round(r * 255):02x}{round(g * 255):02x}{round(b * 255):02x}"


def _resolve_color(val, theme_color="", tint="", shade="", theme=None):
    """Color OOXML (hex explícito o themeColor + tint/shade) -> '#rrggbb' o ''."""
    theme = theme or DEFAULT_THEME
    if theme_color:
        key = THEME_ALIAS.get(theme_color, theme_color)
        base = theme.get(key)
        if base and HEX6.fullmatch(base):
            return _tint_shade(base, tint, shade)
    if val and val.lower() not in ("auto", "none", "transparent") and HEX6.fullmatch(val):
        return "#" + val.lower()
    return ""


def _read_theme(z):
    """Mapa de colores del tema desde word/theme/theme1.xml."""
    theme = dict(DEFAULT_THEME)
    if "word/theme/theme1.xml" not in z.namelist():
        return theme
    try:
        root = ET.fromstring(z.read("word/theme/theme1.xml"))
    except ET.ParseError:
        return theme
    scheme = root.find(f".//{A}clrScheme")
    if scheme is None:
        return theme
    for child in scheme:
        name = child.tag.rsplit("}", 1)[-1]
        srgb = child.find(f"{A}srgbClr")
        sys_clr = child.find(f"{A}sysClr")
        val = (srgb.get("val") if srgb is not None else None) or (sys_clr.get("lastClr") if sys_clr is not None else None)
        if val and HEX6.fullmatch(val):
            theme[name] = val.lower()
    return theme


def _read_rels(z, rels_path):
    """{rId: (target, target_mode)} desde un archivo .rels."""
    rels = {}
    if rels_path not in z.namelist():
        return rels
    try:
        root = ET.fromstring(z.read(rels_path))
    except ET.ParseError:
        return rels
    for rel in root.findall(f"{REL_NS and f'{{{REL_NS}}}'}Relationship"):
        rid = rel.get("Id", "")
        if rid:
            rels[rid] = (rel.get("Target", ""), rel.get("TargetMode", ""))
    return rels


def _media_path(target, base_dir="word"):
    """Normaliza una ruta relativa dentro del ZIP del .docx."""
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(base_dir, target))


def _decode_image(raw):
    """Bytes de imagen de word/media/* -> JPEG (o PNG si tiene transparencia); b'' si no se puede abrir."""
    if not raw:
        return b""
    try:
        with Image.open(io.BytesIO(raw)) as im:
            im.load()
            if im.width < 2 or im.height < 2:
                return b""
            has_alpha = "A" in im.getbands() and im.getchannel("A").getextrema()[0] < 250
            if has_alpha:
                out = io.BytesIO()
                im.convert("RGBA").save(out, format="PNG", optimize=True)
                return out.getvalue()
            if im.format == "JPEG" and im.mode in ("RGB", "L"):
                return raw
            return _jpeg(im)
    except Exception:
        return b""


def _parse_border(el, theme):
    """Elemento de borde OOXML (<w:top .../>) -> dict(style, width_px, color) o None si no existe."""
    if el is None:
        return None
    val = _wattr(el, "val", "").strip()
    if not val:
        return None
    css_style = BORDER_CSS_STYLE.get(val, "solid")
    if css_style == "none":
        return {"style": "none", "width": 0, "color": ""}
    sz_raw = _wattr(el, "sz", "4")
    try:
        sz = max(1, int(sz_raw))
    except ValueError:
        sz = 4
    # sz está en octavos de punto: 4 -> 0.5pt (1px visible), 8 -> 1pt, 12 -> 1.5pt, 24 -> 3pt
    width_px = max(1, round(sz / 6))
    color = _resolve_color(_wattr(el, "color"), _wattr(el, "themeColor"),
                           _wattr(el, "themeTint"), _wattr(el, "themeShade"), theme) or "#000000"
    return {"style": css_style, "width": width_px, "color": color}


def _parse_borders_box(el, theme):
    """{lado: dict} para tblBorders, tcBorders o pBdr."""
    if el is None:
        return {}
    out = {}
    for side in ("top", "bottom", "left", "right", "insideH", "insideV"):
        parsed = _parse_border(el.find(W + side), theme)
        if parsed is not None:
            out[side] = parsed
    # Word RTL/LTR moderno usa start/end como alias de left/right
    if "left" not in out and (parsed := _parse_border(el.find(W + "start"), theme)) is not None:
        out["left"] = parsed
    if "right" not in out and (parsed := _parse_border(el.find(W + "end"), theme)) is not None:
        out["right"] = parsed
    return out


def _parse_shd(el, theme):
    """Color de relleno de <w:shd> -> '#rrggbb' o ''."""
    if el is None:
        return ""
    val = _wattr(el, "val", "")
    if val == "nil":
        return ""
    return _resolve_color(_wattr(el, "fill"), _wattr(el, "themeFill"),
                          _wattr(el, "themeFillTint"), _wattr(el, "themeFillShade"), theme)


def _parse_w14_color(el, theme):
    """Color en efectos w14 (srgbClr o schemeClr) -> '#rrggbb' o ''."""
    if el is None:
        return ""
    srgb = el.find(f"{W14}srgbClr")
    if srgb is not None:
        val = srgb.get(f"{W14}val") or srgb.get("val", "")
        if HEX6.fullmatch(val):
            return "#" + val.lower()
    scheme = el.find(f"{W14}schemeClr")
    if scheme is not None:
        val = scheme.get(f"{W14}val") or scheme.get("val", "")
        return _resolve_color("", val, theme=theme)
    return ""


def _parse_text_glow(rpr, theme):
    """Efectos de iluminación/sombra de Word (w14:glow, w14:shadow, w:shadow) -> declaración CSS text-shadow o ''."""
    if rpr is None:
        return ""
    shadows = []
    glow = rpr.find(f"{W14}glow")
    if glow is not None:
        rad_raw = glow.get(f"{W14}rad") or glow.get("rad", "63500")
        try:
            px = max(2, min(24, round(int(rad_raw) / 9525)))
        except ValueError:
            px = 6
        color = _parse_w14_color(glow, theme) or "#004fff"
        shadows.append(f"0 0 {px}px {color}")
    sh = rpr.find(f"{W14}shadow")
    if sh is not None:
        blur_raw = sh.get(f"{W14}blurRad") or sh.get("blurRad", "38100")
        try:
            px = max(1, min(16, round(int(blur_raw) / 9525)))
        except ValueError:
            px = 3
        color = _parse_w14_color(sh, theme) or "rgba(0,0,0,0.45)"
        shadows.append(f"1px 1px {px}px {color}")
    elif _bool_prop(rpr.find(W + "shadow")):
        shadows.append("1px 1px 2px rgba(0,0,0,0.4)")
    return ", ".join(shadows)


def _parse_rpr(rpr, theme):
    """Propiedades de carácter de un <w:rPr> como dict parcial."""
    if rpr is None:
        return {}
    out = {}
    for prop, key in (("b", "bold"), ("i", "italic"), ("strike", "strike"), ("dstrike", "strike"),
                      ("smallCaps", "small_caps")):
        val = _bool_prop(rpr.find(W + prop))
        if val is not None:
            out[key] = val
    u = rpr.find(W + "u")
    if u is not None:
        out["underline"] = _wattr(u, "val", "single").lower() not in ("none", "0", "false")
    va = rpr.find(W + "vertAlign")
    if va is not None:
        v = _wattr(va, "val", "")
        if v in ("superscript", "subscript", "baseline"):
            out["vert"] = v
    sz = rpr.find(W + "sz")
    if sz is not None:
        try:
            out["size"] = int(_wattr(sz, "val")) / 2.0  # medias unidades de punto
        except ValueError:
            pass
    c = rpr.find(W + "color")
    if c is not None:
        col = _resolve_color(_wattr(c, "val"), _wattr(c, "themeColor"),
                             _wattr(c, "themeTint"), _wattr(c, "themeShade"), theme)
        if col:
            out["color"] = col
    hl = rpr.find(W + "highlight")
    if hl is not None:
        col = HIGHLIGHT_COLORS.get(_wattr(hl, "val", ""), "")
        if col:
            out["bg"] = col
    shd = _parse_shd(rpr.find(W + "shd"), theme)
    if shd and "bg" not in out:
        out["bg"] = shd
    shadow = _parse_text_glow(rpr, theme)
    if shadow:
        out["shadow"] = shadow
    rstyle = rpr.find(W + "rStyle")
    if rstyle is not None:
        out["rstyle"] = _wattr(rstyle, "val")
    return out


def _parse_ppr(ppr, theme):
    """Propiedades de párrafo de un <w:pPr> como dict parcial."""
    if ppr is None:
        return {}
    out = {}
    pstyle = ppr.find(W + "pStyle")
    if pstyle is not None:
        out["pstyle"] = _wattr(pstyle, "val")
    jc = ppr.find(W + "jc")
    if jc is not None:
        v = _wattr(jc, "val", "").lower()
        align_map = {"center": "center", "right": "right", "end": "right",
                     "both": "justify", "distribute": "justify", "left": "left", "start": "left"}
        if v in align_map:
            out["align"] = align_map[v]
    ol = ppr.find(W + "outlineLvl")
    if ol is not None:
        try:
            lvl = int(_wattr(ol, "val"))
            if 0 <= lvl <= 5:
                out["outline"] = lvl
        except ValueError:
            pass
    if _bool_prop(ppr.find(W + "pageBreakBefore")):
        out["page_break_before"] = True
    spacing = ppr.find(W + "spacing")
    if spacing is not None:
        for edge in ("before", "after"):
            value = _wattr(spacing, edge, "")
            if value.isdecimal():
                out[f"space_{edge}"] = int(value) / 20
    numpr = ppr.find(W + "numPr")
    if numpr is not None:
        num_id = _wattr(numpr.find(W + "numId"), "val")
        ilvl = _wattr(numpr.find(W + "ilvl"), "val", "0")
        if num_id and num_id != "0":
            out["num"] = (num_id, ilvl)
    borders = _parse_borders_box(ppr.find(W + "pBdr"), theme)
    if borders:
        out["borders"] = borders
    shd = _parse_shd(ppr.find(W + "shd"), theme)
    if shd:
        out["bg"] = shd
    return out


class _StyleBook:
    """Estilos de párrafo, carácter, tabla y numeración resueltos desde word/styles.xml y numbering.xml."""

    def __init__(self, z, theme):
        self.theme = theme
        self.styles = {}
        self.default_rpr = {}
        self.default_ppr = {}
        self.num_styles = {}  # (numId, ilvl) -> list-style-type
        self._load_styles(z)
        self._load_numbering(z)

    def _load_styles(self, z):
        if "word/styles.xml" not in z.namelist():
            return
        try:
            root = ET.fromstring(z.read("word/styles.xml"))
        except ET.ParseError:
            return
        dd = root.find(W + "docDefaults")
        if dd is not None:
            rdef = dd.find(f"{W}rPrDefault/{W}rPr")
            pdef = dd.find(f"{W}pPrDefault/{W}pPr")
            self.default_rpr = _parse_rpr(rdef, self.theme)
            self.default_ppr = _parse_ppr(pdef, self.theme)
        for st in root.findall(W + "style"):
            sid = _wattr(st, "styleId")
            if not sid:
                continue
            name = _wattr(st.find(W + "name"), "val")
            based = _wattr(st.find(W + "basedOn"), "val")
            tbl_pr = st.find(W + "tblPr")
            tc_pr = st.find(W + "tcPr")
            conds = {}
            for cond in st.findall(W + "tblStylePr"):
                ctype = _wattr(cond, "type")
                if ctype:
                    c_tc = cond.find(W + "tcPr")
                    conds[ctype] = {
                        "rpr": _parse_rpr(cond.find(W + "rPr"), self.theme),
                        "bg": _parse_shd(c_tc.find(W + "shd"), self.theme) if c_tc is not None else "",
                        "borders": _parse_borders_box(c_tc.find(W + "tcBorders"), self.theme) if c_tc is not None else {},
                    }
            self.styles[sid] = {
                "type": _wattr(st, "type"),
                "name": name,
                "based": based,
                "ppr": _parse_ppr(st.find(W + "pPr"), self.theme),
                "rpr": _parse_rpr(st.find(W + "rPr"), self.theme),
                "tbl_borders": _parse_borders_box(tbl_pr.find(W + "tblBorders"), self.theme) if tbl_pr is not None else {},
                "tbl_bg": _parse_shd(tbl_pr.find(W + "shd"), self.theme) if tbl_pr is not None else "",
                "tc_bg": _parse_shd(tc_pr.find(W + "shd"), self.theme) if tc_pr is not None else "",
                "tc_borders": _parse_borders_box(tc_pr.find(W + "tcBorders"), self.theme) if tc_pr is not None else {},
                "conds": conds,
            }

    def _load_numbering(self, z):
        if "word/numbering.xml" not in z.namelist():
            return
        try:
            root = ET.fromstring(z.read("word/numbering.xml"))
        except ET.ParseError:
            return
        abstract = {}
        for ab in root.findall(W + "abstractNum"):
            aid = _wattr(ab, "abstractNumId")
            for lvl in ab.findall(W + "lvl"):
                ilvl = _wattr(lvl, "ilvl", "0")
                fmt = _wattr(lvl.find(W + "numFmt"), "val", "bullet")
                abstract[aid, ilvl] = NUM_LIST_STYLE.get(fmt, "disc")
        for num in root.findall(W + "num"):
            nid = _wattr(num, "numId")
            aid = _wattr(num.find(W + "abstractNumId"), "val")
            for (a, ilvl), css in abstract.items():
                if a == aid:
                    self.num_styles[nid, ilvl] = css

    def _chain(self, sid):
        """Cadena de herencia de estilos [raíz, …, sid] sin ciclos."""
        chain, seen = [], set()
        while sid and sid in self.styles and sid not in seen:
            seen.add(sid)
            chain.append(self.styles[sid])
            sid = self.styles[sid]["based"]
        chain.reverse()
        return chain

    def para_props(self, ppr_el):
        """(ppr_resuelto, rpr_heredado_del_párrafo, nivel_título_o_None)."""
        local = _parse_ppr(ppr_el, self.theme)
        ppr = dict(self.default_ppr)
        rpr = dict(self.default_rpr)
        level = None
        sid = local.get("pstyle", "")
        for st in self._chain(sid):
            ppr.update(st["ppr"])
            rpr.update(st["rpr"])
            for label in (st["name"], sid):
                if m := HEADING_ID.match(label or ""):
                    level = int(m[1])
                elif (label or "").lower() == "title":
                    level = 1
                elif (label or "").lower() == "subtitle":
                    level = 2
        ppr.update(local)
        if level is None and "outline" in ppr:
            level = ppr["outline"] + 1
        if ppr_el is not None:
            rpr.update(_parse_rpr(ppr_el.find(W + "rPr"), self.theme))
        return ppr, rpr, level

    def run_props(self, rpr_el, base_rpr):
        out = dict(base_rpr)
        local = _parse_rpr(rpr_el, self.theme)
        for st in self._chain(local.get("rstyle", "")):
            out.update(st["rpr"])
        out.update(local)
        return out

    def table_props(self, sid):
        borders, bg, conds = {}, "", {}
        for st in self._chain(sid):
            borders.update(st["tbl_borders"])
            borders.update(st["tc_borders"])
            if st["tbl_bg"]:
                bg = st["tbl_bg"]
            if st["tc_bg"]:
                bg = st["tc_bg"]
            for k, v in st["conds"].items():
                merged = dict(conds.get(k, {}))
                merged["rpr"] = {**merged.get("rpr", {}), **v["rpr"]}
                if v["bg"]:
                    merged["bg"] = v["bg"]
                merged["borders"] = {**merged.get("borders", {}), **v["borders"]}
                conds[k] = merged
        return borders, bg, conds

    def list_style(self, ppr):
        num = ppr.get("num")
        if not num:
            return ""
        return self.num_styles.get(num, "disc")


def _wrap_run(text_html, props, body_color="#000000"):
    """Envuelve un fragmento ya escapado con sus etiquetas HTML/CSS de formato."""
    if not text_html:
        return ""
    out = text_html
    if props.get("small_caps"):
        out = f'<small class="sc">{out}</small>'
    if props.get("bold"):
        out = f"<b>{out}</b>"
    if props.get("italic"):
        out = f"<i>{out}</i>"
    if props.get("underline"):
        out = f"<u>{out}</u>"
    if props.get("strike"):
        out = f"<s>{out}</s>"
    if props.get("vert") == "superscript":
        out = f"<sup>{out}</sup>"
    elif props.get("vert") == "subscript":
        out = f"<sub>{out}</sub>"
    styles = []
    color = props.get("color", "")
    if color and color != body_color:
        styles.append(f"color: {color}")
    if props.get("bg"):
        styles.append(f"background-color: {props['bg']}")
    if props.get("shadow"):
        styles.append(f"text-shadow: {props['shadow']}")
    if styles:
        out = f'<span style="{"; ".join(styles)}">{out}</span>'
    return out


def _read_notes(z, path, elem_name, theme, styles, rels):
    """Lee word/footnotes.xml o word/endnotes.xml -> {id: xhtml_de_nota}."""
    notes = {}
    if path not in z.namelist():
        return notes
    try:
        root = ET.fromstring(z.read(path))
    except ET.ParseError:
        return notes
    for item in root.findall(W + elem_name):
        nid = _wattr(item, "id")
        ntype = _wattr(item, "type")
        if not nid or ntype in ("separator", "continuationSeparator", "continuationNotice"):
            continue
        try:
            if int(nid) <= 0:
                continue
        except ValueError:
            pass
        parts = []
        for p in item.findall(W + "p"):
            _, base_rpr, _ = styles.para_props(p.find(W + "pPr"))
            frag, _, _ = _extract_para_runs(p, base_rpr, styles, theme, rels, {}, {}, z)
            if frag.strip():
                parts.append(frag.strip())
        if parts:
            notes[nid] = " ".join(parts)
    return notes


def _image_rids(elem):
    """rId de imágenes incrustadas en un <w:r> (DrawingML a:blip o VML v:imagedata)."""
    rids = []
    for blip in elem.findall(f".//{A}blip"):
        rid = blip.get(R + "embed") or blip.get(R + "link")
        if rid:
            rids.append(rid)
    for vimg in elem.findall(f".//{V}imagedata"):
        rid = vimg.get(R + "id")
        if rid:
            rids.append(rid)
    return rids


def _extract_para_runs(p, base_rpr, styles, theme, rels, footnotes, endnotes, z, body_color="#000000"):
    """Extrae (html_del_párrafo, [bytes_de_imágenes], saltos_de_página) de un <w:p>, respetando control de cambios."""
    pieces, images, breaks = [], [], 0
    sizes = []

    def walk(node, link_href=""):
        nonlocal breaks
        for child in node:
            tag = child.tag
            if tag in (W + "del", W + "moveFrom", W + "commentRangeStart", W + "commentRangeEnd",
                       W + "bookmarkStart", W + "bookmarkEnd", W + "proofErr", W + "pPr", W + "fldSimple"):
                if tag == W + "fldSimple":
                    walk(child, link_href)
                continue
            if tag in (W + "ins", W + "moveTo", W + "sdt", W + "sdtContent", W + "smartTag"):
                walk(child, link_href)
                continue
            if tag == W + "hyperlink":
                rid = child.get(R + "id", "")
                href = ""
                if rid and rid in rels:
                    target, mode = rels[rid]
                    if mode == "External" and target.lower().startswith(("http://", "https://", "mailto:")):
                        href = target
                buf = []
                saved = len(pieces)
                walk(child, href)
                if href and len(pieces) > saved:
                    joined = "".join(pieces[saved:])
                    pieces[saved:] = [f'<a href="{html.escape(href, quote=True)}">{joined}</a>']
                continue
            if tag != W + "r":
                continue
            props = styles.run_props(child.find(W + "rPr"), base_rpr)
            if "size" in props:
                sizes.append(props["size"])
            run_buf = []
            for part in child:
                pt = part.tag
                if pt == W + "t":
                    if part.text:
                        run_buf.append(html.escape(part.text, quote=False))
                elif pt == W + "tab":
                    run_buf.append(" ")
                elif pt == W + "br":
                    if _wattr(part, "type") == "page":
                        breaks += 1
                    else:
                        run_buf.append("<br/>")
                elif pt == W + "cr":
                    run_buf.append("<br/>")
                elif pt == W + "lastRenderedPageBreak":
                    breaks += 1
                elif pt == W + "noBreakHyphen":
                    run_buf.append("&#8209;")
                elif pt == W + "softHyphen":
                    pass
                elif pt == W + "footnoteReference":
                    note = footnotes.get(_wattr(part, "id"), "")
                    if note:
                        if run_buf:
                            pieces.append(_wrap_run("".join(run_buf), props, body_color))
                            run_buf.clear()
                        pieces.append(f'<span class="nota">{note}</span>')
                elif pt == W + "endnoteReference":
                    note = endnotes.get(_wattr(part, "id"), "")
                    if note:
                        if run_buf:
                            pieces.append(_wrap_run("".join(run_buf), props, body_color))
                            run_buf.clear()
                        pieces.append(f'<span class="nota">{note}</span>')
                elif pt in (W + "drawing", W + "pict", W + "object"):
                    for rid in _image_rids(part):
                        if rid in rels:
                            mpath = _media_path(rels[rid][0])
                            if mpath in z.namelist():
                                img = _decode_image(z.read(mpath))
                                if img:
                                    images.append(img)
            if run_buf:
                pieces.append(_wrap_run("".join(run_buf), props, body_color))

    walk(p)
    # Limpiar espacios múltiples fuera de etiquetas, conservando el orden
    joined = "".join(pieces).strip()
    return joined, images, breaks


def _border_css(border):
    """dict de _parse_border -> valor CSS ('1px solid #000000' o '0')."""
    if not border or border["style"] == "none" or border["width"] <= 0:
        return "0"
    return f"{border['width']}px {border['style']} {border['color']}"


def _is_standard_border(border):
    """¿El borde encaja en el borde estándar de <tabla> (sin estilo especial ni color llamativo)?"""
    if border is None:
        return True
    if border["style"] == "none" or border["width"] <= 0:
        return True
    return border["style"] == "solid" and border["width"] <= 2 and border["color"] in ("#000000", "#888888", "#808080", "#666666", "#777777", "#999999", "#cccccc", "#d9d9d9", "#bfbfbf")


def _parse_table(tbl, page, styles, theme, rels, footnotes, endnotes, z):
    """Convierte un <w:tbl> en [Block]: nativo <tabla> si es simple, o <table style=...> preservado si tiene diseño."""
    tbl_pr = tbl.find(W + "tblPr")
    tbl_style_id = _wattr(tbl_pr.find(W + "tblStyle"), "val") if tbl_pr is not None else ""
    st_borders, st_bg, st_conds = styles.table_props(tbl_style_id)

    tbl_borders = dict(st_borders)
    if tbl_pr is not None:
        tbl_borders.update(_parse_borders_box(tbl_pr.find(W + "tblBorders"), theme))
    tbl_bg = (_parse_shd(tbl_pr.find(W + "shd"), theme) if tbl_pr is not None else "") or st_bg

    # Ancho y posición de la tabla
    width_pct = None
    if tbl_pr is not None and (tw := tbl_pr.find(W + "tblW")) is not None:
        wtype, wval = _wattr(tw, "type"), _wattr(tw, "w")
        try:
            n = int(wval)
            if wtype == "pct" and n > 0:
                width_pct = min(100, max(10, round(n / 50)))
            elif wtype == "dxa" and n > 0:
                # Ancho útil estándar de una página Word (6.5 in = 9360 dxa)
                width_pct = min(100, max(15, round(n * 100 / 9360)))
        except ValueError:
            pass
    tbl_jc = _wattr(tbl_pr.find(W + "jc"), "val", "").lower() if tbl_pr is not None else ""

    # Márgenes internos (padding) de celda por defecto
    pad_css = "0.25em 0.45em"
    if tbl_pr is not None and (cm := tbl_pr.find(W + "tblCellMar")) is not None:
        sides = []
        for side, default_px in (("top", 4), ("right", 6), ("bottom", 4), ("left", 6)):
            m = cm.find(W + side)
            if m is not None and _wattr(m, "type") == "dxa":
                try:
                    sides.append(f"{max(0, round(int(_wattr(m, 'w')) / 15))}px")
                    continue
                except ValueError:
                    pass
            sides.append(f"{default_px}px")
        pad_css = " ".join(sides)

    # Anchos de columna desde tblGrid
    grid_cols = []
    tbl_grid = tbl.find(W + "tblGrid")
    if tbl_grid is not None:
        for gc in tbl_grid.findall(W + "gridCol"):
            try:
                w = int(_wattr(gc, "w", "0"))
                if w > 0:
                    grid_cols.append(w)
            except ValueError:
                pass

    # Parsear filas y resolver gridSpan + vMerge (rowspan)
    raw_rows = tbl.findall(W + "tr")
    if not raw_rows:
        return []
    parsed_rows = []
    has_complex = False
    if tbl_bg or (width_pct is not None and width_pct < 95) or tbl_jc in ("center", "right"):
        has_complex = True
    if any(not _is_standard_border(b) for b in tbl_borders.values()):
        has_complex = True

    first_row_style = st_conds.get("firstRow", {})
    band_row_style = st_conds.get("band1Horz", {})
    if first_row_style.get("bg") or band_row_style.get("bg"):
        has_complex = True

    active_vmerge = {}  # col -> cell_dict (celda origen abierta verticalmente)
    explicit_head = False

    for r_idx, tr in enumerate(raw_rows):
        tr_pr = tr.find(W + "trPr")
        is_header = tr_pr is not None and _bool_prop(tr_pr.find(W + "tblHeader")) is True
        if r_idx == 0 and is_header:
            explicit_head = True
        row_cells = []
        col = 0
        for tc in tr.findall(W + "tc"):
            tc_pr = tc.find(W + "tcPr")
            span = 1
            if tc_pr is not None and (gs := tc_pr.find(W + "gridSpan")) is not None:
                try:
                    span = max(1, int(_wattr(gs, "val", "1")))
                except ValueError:
                    span = 1
            vmerge_el = tc_pr.find(W + "vMerge") if tc_pr is not None else None
            vmerge_val = _wattr(vmerge_el, "val", "") if vmerge_el is not None else None
            if vmerge_el is not None and vmerge_val != "restart":
                # Continuación de celda fusionada verticalmente
                origin = active_vmerge.get(col)
                if origin is not None:
                    origin["rowspan"] += 1
                col += span
                continue
            for c in range(col, col + span):
                active_vmerge.pop(c, None)

            # Color de fondo y bordes efectivos de la celda
            cell_bg = _parse_shd(tc_pr.find(W + "shd"), theme) if tc_pr is not None else ""
            if not cell_bg:
                if r_idx == 0 and (explicit_head or first_row_style.get("bg")):
                    cell_bg = first_row_style.get("bg", "")
                elif r_idx > 0 and r_idx % 2 == 1 and band_row_style.get("bg"):
                    cell_bg = band_row_style.get("bg", "")
                elif tbl_bg:
                    cell_bg = tbl_bg
            cell_borders = _parse_borders_box(tc_pr.find(W + "tcBorders"), theme) if tc_pr is not None else {}
            if cell_bg:
                has_complex = True
            if cell_borders and any(not _is_standard_border(b) for b in cell_borders.values()):
                has_complex = True
            if cell_borders:
                # Bordes específicos en una celda distinta al resto de la tabla
                has_complex = True

            # Alineación vertical
            valign_raw = _wattr(tc_pr.find(W + "vAlign"), "val", "").lower() if tc_pr is not None else ""
            valign = {"center": "middle", "bottom": "bottom", "top": "top"}.get(valign_raw, "top")

            # Contenido de la celda (párrafos e imágenes)
            paras, para_aligns, cell_has_shadow = [], [], False
            extra_rpr = first_row_style.get("rpr", {}) if r_idx == 0 else {}
            for p in tc.findall(W + "p"):
                ppr, base_rpr, _ = styles.para_props(p.find(W + "pPr"))
                merged_rpr = {**base_rpr, **extra_rpr}
                frag, imgs, _ = _extract_para_runs(p, merged_rpr, styles, theme, rels, footnotes, endnotes, z)
                if "text-shadow:" in frag:
                    cell_has_shadow = True
                if frag:
                    paras.append(frag)
                    para_aligns.append(ppr.get("align", "left"))
                if imgs:
                    has_complex = True  # imagen dentro de celda (simplificada como texto vacío si no cabe)
            if len(paras) > 1 or cell_has_shadow:
                has_complex = True
            if tc.find(W + "tbl") is not None:
                has_complex = True
            unique_aligns = set(para_aligns)
            cell_align = next(iter(unique_aligns)) if len(unique_aligns) == 1 else "left"

            cell = {
                "col": col, "colspan": span, "rowspan": 1,
                "paras": paras, "para_aligns": para_aligns, "align": cell_align, "valign": valign,
                "bg": cell_bg, "borders": cell_borders, "is_head": is_header,
                "has_shadow": cell_has_shadow,
            }
            row_cells.append(cell)
            if vmerge_el is not None and vmerge_val == "restart":
                for c in range(col, col + span):
                    active_vmerge[c] = cell
            col += span
        parsed_rows.append((is_header, row_cells))

    num_cols = max((c["col"] + c["colspan"] for _, cells in parsed_rows for c in cells), default=1)
    if len(grid_cols) == num_cols and sum(grid_cols) > 0:
        total = sum(grid_cols)
        col_pcts = [max(1, round(w * 100 / total)) for w in grid_cols]
        diff = 100 - sum(col_pcts)
        col_pcts[col_pcts.index(max(col_pcts))] += diff
    else:
        col_pcts = None

    # ¿Tabla simple -> formato nativo <tabla>?
    if not has_complex:
        hidden = []
        for side, opt in (("top", "sin-arriba"), ("bottom", "sin-abajo"), ("left", "sin-izquierda"),
                          ("right", "sin-derecha"), ("insideH", "sin-horizontales"), ("insideV", "sin-verticales")):
            b = tbl_borders.get(side)
            if b is not None and b["style"] == "none":
                hidden.append(opt)
        common = list(hidden)
        if col_pcts and len(set(col_pcts)) > 1:
            common.append(widths_option(col_pcts))
        align_letter = {"left": "i", "center": "c", "right": "d", "justify": "j"}
        valign_letter = {"top": "a", "middle": "m", "bottom": "b"}
        blocks = []
        for r_idx, (is_head, cells) in enumerate(parsed_rows):
            if not cells:
                continue
            codes = "".join(align_letter.get(c["align"], "i") for c in cells)
            vcodes = "".join(valign_letter.get(c["valign"], "a") for c in cells)
            spans = [c["colspan"] for c in cells]
            heights = [c["rowspan"] for c in cells]
            opts = (common + align_options(codes) + valign_options(vcodes)
                    + spans_options(spans) + rowspans_options(heights))
            body = " | ".join((c["paras"][0] if c["paras"] else "").replace("|", "&#124;") for c in cells)
            blocks.append(Block("p", page, body, align=table_align(r_idx == 0 and explicit_head, opts)))
        if blocks:
            return blocks

    # Tabla con diseño personalizado -> HTML/CSS preservado (<table style="...">)
    t_styles = ["border-collapse: collapse"]
    w_val = width_pct if width_pct is not None else 100
    t_styles.append(f"width: {w_val}%")
    if w_val < 100 and tbl_jc == "center":
        t_styles.append("margin: 0.8em auto")
    elif w_val < 100 and tbl_jc == "right":
        t_styles.append("margin: 0.8em 0 0.8em auto")
    else:
        t_styles.append("margin: 0.8em 0")
    if tbl_bg:
        t_styles.append(f"background-color: {tbl_bg}")
    # Si alguna celda tiene glow en el texto y la tabla tiene borde de color, añadir brillo sutil a la caja
    outer_colors = {b["color"] for s, b in tbl_borders.items() if s in BORDER_SIDES and b["style"] != "none"}
    any_glow = any(c["has_shadow"] for _, cells in parsed_rows for c in cells)
    if any_glow and len(outer_colors) == 1 and next(iter(outer_colors)) not in ("#000000", "#888888", "#808080"):
        t_styles.append(f"box-shadow: 0 0 10px 1px {next(iter(outer_colors))}")

    opening = f'<table class="lnc-word" style="{"; ".join(t_styles)}">'
    parts = []
    if col_pcts:
        parts.append("<colgroup>" + "".join(f'<col style="width: {w}%"/>' for w in col_pcts) + "</colgroup>")

    default_border = {"style": "solid", "width": 1, "color": "#888888"}
    total_rows = len(parsed_rows)
    head_rows = [r for r in parsed_rows[:1] if explicit_head and all(c["rowspan"] == 1 for c in r[1])]
    body_rows = parsed_rows[len(head_rows):]

    def render_row(r_idx, cells, tag):
        tds = []
        for c in cells:
            attrs = ""
            if c["colspan"] > 1:
                attrs += f' colspan="{c["colspan"]}"'
            if c["rowspan"] > 1:
                attrs += f' rowspan="{c["rowspan"]}"'
            c_styles = [f"padding: {pad_css}", f"vertical-align: {c['valign']}"]
            if c["align"] != "left":
                c_styles.append(f"text-align: {c['align']}")
            if c["bg"]:
                c_styles.append(f"background-color: {c['bg']}")
            # Resolver cada lado del borde: celda > tabla (borde exterior o interior) > por defecto
            side_map = {
                "top": "top" if r_idx == 0 else "insideH",
                "bottom": "bottom" if r_idx + c["rowspan"] >= total_rows else "insideH",
                "left": "left" if c["col"] == 0 else "insideV",
                "right": "right" if c["col"] + c["colspan"] >= num_cols else "insideV",
            }
            resolved = {}
            for side, tbl_key in side_map.items():
                b = c["borders"].get(side)
                if b is None:
                    b = tbl_borders.get(tbl_key)
                if b is None and not tbl_borders:
                    b = default_border
                resolved[side] = _border_css(b)
            if len(set(resolved.values())) == 1:
                c_styles.append(f"border: {resolved['top']}")
            else:
                for side in BORDER_SIDES:
                    c_styles.append(f"border-{side}: {resolved[side]}")
            if len(c["paras"]) <= 1:
                content = c["paras"][0] if c["paras"] else ""
            else:
                parts_p = []
                for p_html, pa in zip(c["paras"], c["para_aligns"]):
                    extra = f"; text-align: {pa}" if pa != c["align"] else ""
                    parts_p.append(f'<p style="margin: 0.15em 0; text-indent: 0{extra}">{p_html}</p>')
                content = "".join(parts_p)
            tds.append(f'<{tag}{attrs} style="{"; ".join(c_styles)}">{content}</{tag}>')
        return f"<tr>{''.join(tds)}</tr>"

    if head_rows:
        parts.append("<thead>" + render_row(0, head_rows[0][1], "th") + "</thead>")
    if body_rows:
        offset = len(head_rows)
        parts.append("<tbody>" + "".join(render_row(offset + i, cells, "td")
                                         for i, (_, cells) in enumerate(body_rows)) + "</tbody>")
    return [Block("p", page, "".join(parts), tag="table", opening=opening)]


def _para_frame_align(ppr):
    """Si un párrafo de Word tiene bordes o sombreado propio (recuadro), devuelve su align <marco …>; si no, ''."""
    borders = ppr.get("borders") or {}
    bg = ppr.get("bg", "")
    visible = [b for s, b in borders.items() if s in BORDER_SIDES and b["style"] != "none"]
    if not visible and not bg:
        return ""
    # Un solo borde inferior en párrafo vacío es raya horizontal, no recuadro (se trata aparte)
    if len(visible) == 1 and "bottom" in borders and not bg:
        return ""
    side = ppr.get("align", "")
    side = side if side in ("center", "right") else ""
    colors = []
    if bg:
        colors.append(f"fondo-{bg.lstrip('#')}")
    if visible and visible[0]["color"] not in ("#000000", "#777777", "#888888"):
        colors.append(f"borde-{visible[0]['color'].lstrip('#')}")
    border_opt = "simple" if visible else "sin-borde"
    return frame_align(side, "", frame_style([border_opt, *colors]))


def _is_horizontal_rule(p, ppr, plain):
    """Párrafo vacío con borde inferior o línea de dibujo -> raya horizontal <hr/>."""
    if plain.strip():
        return False
    borders = ppr.get("borders") or {}
    bottom = borders.get("bottom")
    if bottom and bottom["style"] != "none" and not any(
            borders.get(s) and borders[s]["style"] != "none" for s in ("top", "left", "right")):
        return True
    return p.find(f".//{V}rect") is not None


def _read_core_meta(z):
    """Metadatos básicos de docProps/core.xml."""
    meta = {}
    if "docProps/core.xml" not in z.namelist():
        return meta
    try:
        root = ET.fromstring(z.read("docProps/core.xml"))
    except ET.ParseError:
        return meta
    for key, tag in (("title", f"{DC_NS and f'{{{DC_NS}}}'}title"),
                     ("author", f"{DC_NS and f'{{{DC_NS}}}'}creator"),
                     ("description", f"{DC_NS and f'{{{DC_NS}}}'}description"),
                     ("subjects", f"{DC_NS and f'{{{DC_NS}}}'}subject"),
                     ("date", f"{DCTERMS_NS and f'{{{DCTERMS_NS}}}'}created")):
        el = root.find(tag)
        if el is not None and el.text and el.text.strip():
            val = el.text.strip()
            if key == "date" and len(val) >= 10:
                val = val[:10]
            meta[key] = val
    return meta


def docx_cover(docx_path):
    """Extrae rápido la primera imagen (portada) de un .docx para la miniatura de recientes; b'' si no tiene."""
    try:
        with zipfile.ZipFile(docx_path) as z:
            if "word/document.xml" not in z.namelist():
                return b""
            rels = _read_rels(z, "word/_rels/document.xml.rels")
            root = ET.fromstring(z.read("word/document.xml"))
            body = root.find(W + "body")
            if body is None:
                return b""
            for child in body:
                if child.tag != W + "p":
                    break
                rids = _image_rids(child)
                if rids:
                    mpath = _media_path(rels.get(rids[0], ("", ""))[0])
                    if mpath in z.namelist():
                        return _decode_image(z.read(mpath))
                if "".join(t.text or "" for t in child.findall(f".//{W}t")).strip():
                    break
    except Exception:
        return b""
    return b""


def _flatten_body(node):
    """Devuelve los párrafos y tablas de body en orden, desplegando controles de contenido <w:sdt>."""
    out = []
    for child in node:
        if child.tag in (W + "p", W + "tbl"):
            out.append(child)
        elif child.tag == W + "sdt":
            content = child.find(W + "sdtContent")
            if content is not None:
                out.extend(_flatten_body(content))
    return out


@registro.timed
def read_docx(docx_path, progress=None):
    """Lee un archivo Word (.docx) y devuelve un Book listo para editar y convertir a EPUB/PDF."""
    path = Path(docx_path)
    if path.suffix.lower() == ".doc":
        raise BookError("Los archivos .doc antiguos (Word 97-2003) no están soportados. "
                        "Ábrelo en Word o LibreOffice y guárdalo como .docx.")
    if not path.is_file():
        raise BookError(f"No se encontró el archivo Word: {path.name}")
    if path.stat().st_size == 0:
        raise BookError("No se pudo abrir el documento Word: el archivo está vacío.")
    with open(path, "rb") as f:
        head = f.read(8)
    if head.startswith(OLE2_MAGIC):
        raise BookError("El archivo es un documento Word antiguo (.doc) o está protegido con contraseña. "
                        "Guárdalo como .docx sin contraseña desde Word o LibreOffice.")
    try:
        z = zipfile.ZipFile(path)
    except zipfile.BadZipFile as e:
        raise BookError("No se pudo abrir el documento Word: no es un .docx válido o está dañado.") from e

    with z:
        if "word/document.xml" not in z.namelist():
            raise BookError("No se pudo abrir el documento Word: le falta word/document.xml.")
        try:
            doc_root = ET.fromstring(z.read("word/document.xml"))
        except ET.ParseError as e:
            raise BookError("No se pudo leer el documento Word: su XML está dañado.") from e

        body = doc_root.find(W + "body")
        if body is None:
            raise BookError("El documento Word no tiene contenido.")

        theme = _read_theme(z)
        styles = _StyleBook(z, theme)
        rels = _read_rels(z, "word/_rels/document.xml.rels")
        footnotes = _read_notes(z, "word/footnotes.xml", "footnote", theme, styles, rels)
        endnotes = _read_notes(z, "word/endnotes.xml", "endnote", theme, styles, rels)
        meta = _read_core_meta(z)

        # Tamaño dominante del texto del cuerpo (para heurística de títulos cuando no usan estilos Heading)
        size_counts = collections.Counter()
        for p in body.findall(W + "p"):
            _, base_rpr, _ = styles.para_props(p.find(W + "pPr"))
            for r in p.findall(W + "r"):
                txt = "".join(t.text or "" for t in r.findall(W + "t"))
                if txt.strip():
                    rp = styles.run_props(r.find(W + "rPr"), base_rpr)
                    size_counts[round(rp.get("size", 11.0), 1)] += len(txt)
        body_size = size_counts.most_common(1)[0][0] if size_counts else 11.0

        elements = _flatten_body(body)
        total = max(1, len(elements))
        blocks, heading_levels = [], {}  # block_index -> nivel (1..6)
        page = 1
        after_break = True  # principio del documento

        for idx, el in enumerate(elements):
            if progress and (idx % 25 == 0 or idx == total - 1):
                progress(idx + 1, total)

            if el.tag == W + "tbl":
                tbl_blocks = _parse_table(el, page, styles, theme, rels, footnotes, endnotes, z)
                blocks.extend(tbl_blocks)
                after_break = False
                continue

            if el.tag != W + "p":
                continue

            ppr_el = el.find(W + "pPr")
            ppr, base_rpr, level = styles.para_props(ppr_el)
            if ppr.get("page_break_before") and blocks:
                page += 1
                after_break = True

            frag, imgs, breaks = _extract_para_runs(el, base_rpr, styles, theme, rels, footnotes, endnotes, z)
            plain = html.unescape(re.sub(r"<[^>]+>", "", frag)).strip()

            if _is_horizontal_rule(el, ppr, plain):
                blocks.append(Block("break", page, "", tag="hr"))
                after_break = False
            elif plain and SCENE_BREAK.fullmatch(plain) and not imgs:
                blocks.append(Block("break", page, html.escape(plain, quote=False)))
                after_break = False
            elif frag:
                # Heurística de título si el autor no usó estilos Heading de Word
                inferred = level
                visual_subtitle = False
                if inferred is None and len(plain) <= 120 and not plain.endswith((".", ",", ";")):
                    runs = [styles.run_props(r.find(W + "rPr"), base_rpr) for r in el.findall(W + "r")
                            if any(t.text and t.text.strip() for t in r.findall(W + "t"))]
                    max_sz = max((r.get("size", body_size) for r in runs), default=body_size)
                    all_bold = bool(runs) and all(r.get("bold") for r in runs)
                    kw = bool(KEYWORDS.match(plain))
                    if kw and (max_sz >= body_size * 1.15 or all_bold or ppr.get("align") == "center" or after_break):
                        inferred = 1
                    elif max_sz >= body_size * 1.35 and (all_bold or ppr.get("align") == "center" or after_break):
                        inferred = 1 if after_break or max_sz >= body_size * 1.5 else 2
                    # El apartado lleva aire propio en Maryoku 1 y Easygoing 1.
                    elif (heading_levels and runs and not imgs and abs(max_sz - body_size) < 0.5
                          and (all_bold or ppr.get("align") == "center")
                          and min(ppr.get("space_before", 0), ppr.get("space_after", 0)) >= body_size * 0.4
                          and not (styles.list_style(ppr) or _para_frame_align(ppr))
                          and plain[0].isupper() and not plain.endswith(("!", "?", "…", ":"))):
                        inferred = 2
                        visual_subtitle = True

                if inferred is not None:
                    tag = f"h{min(6, max(1, inferred))}"
                    if not visual_subtitle:
                        heading_levels[len(blocks)] = inferred
                    blocks.append(Block("heading", page, frag, tag=tag))
                else:
                    lst = styles.list_style(ppr)
                    frame = "" if lst else _para_frame_align(ppr)
                    if lst:
                        align = f"list-{lst}"
                    elif frame:
                        align = frame
                    elif ppr.get("align") in ("center", "right"):
                        align = ppr["align"]
                    else:
                        align = ""
                    blocks.append(Block("p", page, frag, align=align))
                after_break = False

            for img_data in imgs:
                blocks.append(Block("image", page, image=img_data))
                after_break = False

            if breaks:
                page += breaks
                after_break = True
            if ppr_el is not None and ppr_el.find(W + "sectPr") is not None:
                page += 1
                after_break = True

        if not blocks:
            raise BookError("El documento Word no contiene texto ni imágenes.")

        # Portada: si el primer bloque antes del texto es una imagen, pasa a ser la portada del libro
        cover = b""
        if blocks and blocks[0].kind == "image" and blocks[0].image:
            cover = blocks[0].image
            blocks.pop(0)
            heading_levels = {k - 1: v for k, v in heading_levels.items() if k > 0}

        # Capítulos candidatos: los de nivel 1 (o el nivel más alto presente si no hay h1)
        candidates = [k for k, lvl in sorted(heading_levels.items()) if lvl == 1]
        if not candidates and heading_levels:
            top = min(heading_levels.values())
            candidates = [k for k, lvl in sorted(heading_levels.items()) if lvl == top]

        # Metadatos desde core.xml, nombre de archivo y créditos preliminares
        meta_title = meta.get("title", "").strip()
        series, volume = _series_volume(path.stem, meta_title)
        title = meta_title or path.stem
        front_end = candidates[0] if candidates else min(20, len(blocks))
        credits = _credits(blocks[:front_end])
        author = meta.get("author") or credits.get("author", "")

        return Book(
            title=title,
            author=author,
            cover=cover,
            blocks=blocks,
            candidates=candidates,
            series=series,
            volume=volume,
            translator=credits.get("translator", ""),
            illustrator=credits.get("illustrator", ""),
            proofreader=credits.get("proofreader", ""),
            editor=credits.get("editor", ""),
            description=meta.get("description", ""),
            subjects=meta.get("subjects", ""),
            date=meta.get("date", ""),
        )
