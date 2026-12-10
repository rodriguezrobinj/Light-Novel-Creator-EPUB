"""Tablas HTML/CSS preservadas (<table …>…) en la hoja de Qt: vista real y edición completa sin perder CSS."""

import html
import json
import re
from html.parser import HTMLParser

from PySide6.QtCore import Qt
from PySide6.QtGui import (
    QBrush,
    QColor,
    QTextBlockFormat,
    QTextCharFormat,
    QTextFormat,
    QTextFrameFormat,
    QTextLength,
    QTextTableFormat,
)

from lnc.motor import convert

from .document import _insert_marked, _plain_lines
from .formats import CANON, ORIGINAL, RAW_CELLS, RAW_TABLE, SOURCE, SPACE, TABLE_PAD, _style

_ALIGN_MAP = {
    "left": Qt.AlignmentFlag.AlignLeft, "start": Qt.AlignmentFlag.AlignLeft,
    "center": Qt.AlignmentFlag.AlignHCenter,
    "right": Qt.AlignmentFlag.AlignRight, "end": Qt.AlignmentFlag.AlignRight,
    "justify": Qt.AlignmentFlag.AlignJustify,
}
_ALIGN_TO_CODE = {"left": "i", "start": "i", "center": "c", "right": "d", "end": "d", "justify": "j"}
_CODE_TO_ALIGN = {"i": "left", "c": "center", "d": "right", "j": "justify"}
_VALIGN_MAP = {
    "top": QTextCharFormat.VerticalAlignment.AlignTop,
    "middle": QTextCharFormat.VerticalAlignment.AlignMiddle,
    "bottom": QTextCharFormat.VerticalAlignment.AlignBottom,
}
_VALIGN_TO_CODE = {"top": "a", "middle": "m", "bottom": "b"}
_CODE_TO_VALIGN = {"a": "top", "m": "middle", "b": "bottom"}
_BORDER_STYLE_MAP = {
    "none": QTextFrameFormat.BorderStyle.BorderStyle_None,
    "hidden": QTextFrameFormat.BorderStyle.BorderStyle_None,
    "solid": QTextFrameFormat.BorderStyle.BorderStyle_Solid,
    "double": QTextFrameFormat.BorderStyle.BorderStyle_Double,
    "dashed": QTextFrameFormat.BorderStyle.BorderStyle_Dashed,
    "dotted": QTextFrameFormat.BorderStyle.BorderStyle_Dotted,
    "groove": QTextFrameFormat.BorderStyle.BorderStyle_Groove,
    "ridge": QTextFrameFormat.BorderStyle.BorderStyle_Ridge,
    "inset": QTextFrameFormat.BorderStyle.BorderStyle_Inset,
    "outset": QTextFrameFormat.BorderStyle.BorderStyle_Outset,
}
_BSTYLE_TO_OPT = {"double": "borde-doble", "dotted": "borde-punteado", "dashed": "borde-discontinuo"}
_OPT_TO_BSTYLE = {v: k for k, v in _BSTYLE_TO_OPT.items()}
_SIDES = (("top", "Top"), ("bottom", "Bottom"), ("left", "Left"), ("right", "Right"))
_P_BLOCK = re.compile(r'<p\b([^>]*)>(.*?)</p>', re.I | re.S)
_HEX_RE = re.compile(r"#[0-9a-fA-F]{6}\b")
_DARK_INK = QColor(26, 26, 26)
_LIGHT_INK = QColor(236, 236, 236)


def is_raw_table(table):
    """¿Es una tabla de Qt creada desde un bloque HTML/CSS preservado (<table …>)?"""
    return table is not None and bool(table.format().property(RAW_TABLE))


class _RawTableParser(HTMLParser):
    """Extrae filas, celdas, estilos y posiciones exactas del contenido de cada <td>/<th> dentro de la línea."""

    def __init__(self, source):
        super().__init__(convert_charrefs=False)
        self.source = source
        self.table_attrs = {}
        self.col_widths = []
        self.has_thead = False
        self.rows = []
        self._cur_row = None
        self._cur_cell = None
        self._depth = 0

    def _offset(self):
        _, col = self.getpos()
        return col

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        ad = {k.lower(): v or "" for k, v in attrs}
        if t == "table" and not self.table_attrs and self._cur_cell is None:
            self.table_attrs = ad
            return
        if t == "thead" and self._cur_cell is None:
            self.has_thead = True
            return
        if t == "col" and self._cur_cell is None:
            st = _style(ad.get("style", ""))
            m = re.match(r"(\d+(?:\.\d+)?)\s*%", st.get("width", ""))
            if m:
                self.col_widths.append(float(m[1]))
            return
        if t == "tr" and self._cur_cell is None:
            self._cur_row = []
            self.rows.append(self._cur_row)
            return
        if t in ("td", "th") and self._cur_row is not None and self._cur_cell is None:
            start = self._offset() + len(self.get_starttag_text() or "")
            try:
                colspan = max(1, int(ad.get("colspan", "1")))
            except ValueError:
                colspan = 1
            try:
                rowspan = max(1, int(ad.get("rowspan", "1")))
            except ValueError:
                rowspan = 1
            self._cur_cell = {
                "tag": t, "attrs": ad, "colspan": colspan, "rowspan": rowspan,
                "start": start, "end": start,
            }
            self._depth = 1
            return
        if self._cur_cell is not None and t in ("td", "th"):
            self._depth += 1

    def handle_endtag(self, tag):
        t = tag.lower()
        if self._cur_cell is not None and t in ("td", "th"):
            self._depth -= 1
            if self._depth == 0:
                self._cur_cell["end"] = self._offset()
                self._cur_row.append(self._cur_cell)
                self._cur_cell = None
        elif t == "tr" and self._cur_cell is None:
            self._cur_row = None


def _parse_border_decl(val):
    """Declaración CSS de borde ('2px double red' o '0') -> (width_px, BorderStyle, QColor|None)."""
    val = (val or "").strip().lower()
    if not val or val in ("0", "none", "0px"):
        return 0, QTextFrameFormat.BorderStyle.BorderStyle_None, None
    width, style, color = 1, QTextFrameFormat.BorderStyle.BorderStyle_Solid, None
    for part in val.split():
        if part in _BORDER_STYLE_MAP:
            style = _BORDER_STYLE_MAP[part]
        elif m := re.fullmatch(r"(\d+(?:\.\d+)?)(px|pt)?", part):
            num = float(m[1])
            width = 0 if num <= 0 else max(1, round(num * (1.33 if m[2] == "pt" else 1)))
        elif QColor(part).isValid():
            color = QColor(part)
    if style == QTextFrameFormat.BorderStyle.BorderStyle_None or width <= 0:
        return 0, QTextFrameFormat.BorderStyle.BorderStyle_None, None
    return width, style, color


def _border_parts(val):
    """Declaración CSS de borde -> (width_px, css_style, color_hex_o_str)."""
    val = (val or "").strip().lower()
    if not val or val in ("0", "none", "0px"):
        return 0, "none", ""
    width, style, color = 1, "solid", ""
    for part in val.split():
        if part in _BORDER_STYLE_MAP:
            style = part
        elif m := re.fullmatch(r"(\d+(?:\.\d+)?)(px|pt)?", part):
            num = float(m[1])
            width = 0 if num <= 0 else max(1, round(num * (1.33 if m[2] == "pt" else 1)))
        elif QColor(part).isValid():
            color = QColor(part).name()
    if style in ("none", "hidden") or width <= 0:
        return 0, "none", ""
    return width, style, color


def _cell_paragraphs(inner):
    """Divide el HTML de una celda en [(texto_html, align_o_'')] o [inner] si es texto directo."""
    stripped = inner.strip()
    if not stripped:
        return [("", "")], False
    matches = list(_P_BLOCK.finditer(stripped))
    if matches and not _P_BLOCK.sub("", stripped).strip():
        out = []
        for m in matches:
            st = _style(re.search(r'style="([^"]*)"', m[1])[1]) if 'style="' in m[1] else {}
            out.append((m[2].strip(), st.get("text-align", "").lower()))
        return out, True
    return [(stripped, "")], False


def _dump_cell(cell, multi_p):
    """Texto editado de una celda Qt -> HTML para parchear RAW_TABLE."""
    from .table_doc import cell_blocks
    blocks = cell_blocks(cell)
    items = []
    for b in blocks:
        txt = " ".join(_plain_lines(b, bare=True)).strip()
        al = b.blockFormat().alignment()
        css_a = ("center" if al & Qt.AlignmentFlag.AlignHCenter else
                 "right" if al & Qt.AlignmentFlag.AlignRight else
                 "justify" if al & Qt.AlignmentFlag.AlignJustify else "")
        items.append((txt, css_a))
    if multi_p or len(items) > 1:
        non_empty = [(ln, a) for ln, a in items if ln]
        if len(non_empty) <= 1 and not multi_p:
            return non_empty[0][0] if non_empty else ""
        return "".join(
            f'<p style="margin: 0.15em 0; text-indent: 0' + (f'; text-align: {a}' if a else '') + f'">{ln}</p>'
            for ln, a in non_empty
        )
    return items[0][0] if items else ""


def _luma(col):
    return 0.299 * col.red() + 0.587 * col.green() + 0.114 * col.blue()


def _grid_layout(rows):
    """Posiciones (col, colspan, rowspan, cell) y mapa occupied[(r, c)] = (r_orig, c_orig, cell) de las filas."""
    occupied, placed = {}, []
    for r, row in enumerate(rows):
        prow, col = [], 0
        for cell in row:
            while (r, col) in occupied:
                col += 1
            cs, rs = cell["colspan"], min(cell["rowspan"], len(rows) - r)
            prow.append((col, cs, rs, cell))
            for rr in range(r, r + rs):
                for cc in range(col, col + cs):
                    occupied[rr, cc] = (r, col, cell)
            col += cs
        placed.append(prow)
    num_cols = max((c + 1 for _, c in occupied), default=1)
    return num_cols, placed, occupied


def build_raw_table(cursor, k, line, color=None, remember=False):
    """Inserta en la hoja Qt una tabla visual que conserva intacta la línea HTML/CSS <table …>…."""
    from .table_doc import BORDER
    color = color or BORDER.name()
    clean_line = line.replace("\r", " ").replace("\n", " ")
    parser = _RawTableParser(clean_line + "</table>")
    parser.feed(clean_line + "</table>")
    parser.close()
    rows = [r for r in parser.rows if r]
    if not rows:
        f = QTextBlockFormat()
        f.setBottomMargin(SPACE)
        if k is not None:
            f.setProperty(SOURCE, k)
        if remember:
            f.setProperty(ORIGINAL, line)
            f.setProperty(CANON, line)
        cursor.setBlockFormat(f)
        cursor.insertText("[Tabla]", QTextCharFormat())
        return None

    num_cols, placed, _ = _grid_layout(rows)
    t_style = _style(parser.table_attrs.get("style", ""))
    fmt = QTextTableFormat()
    fmt.setProperty(RAW_TABLE, clean_line)
    fmt.setBorder(0)
    fmt.setBorderCollapse(True)
    fmt.setCellSpacing(0)
    fmt.setCellPadding(TABLE_PAD / 2)
    fmt.setMargin(0)
    fmt.setTopMargin(SPACE / 2)
    fmt.setBottomMargin(SPACE)

    w_pct = 100.0
    if m := re.match(r"(\d+(?:\.\d+)?)\s*%", t_style.get("width", "")):
        w_pct = max(10.0, min(100.0, float(m[1])))
    fmt.setWidth(QTextLength(QTextLength.Type.PercentageLength, w_pct))
    margin = t_style.get("margin", "")
    if w_pct < 100 and "auto" in margin:
        parts = margin.split()
        if len(parts) == 2 or (len(parts) == 4 and parts[1] == "auto" and parts[3] == "auto"):
            fmt.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        elif len(parts) == 4 and parts[3] == "auto":
            fmt.setAlignment(Qt.AlignmentFlag.AlignRight)
    if len(parser.col_widths) == num_cols and sum(parser.col_widths) > 0:
        fmt.setColumnWidthConstraints([QTextLength(QTextLength.Type.PercentageLength, w) for w in parser.col_widths])
    else:
        fmt.setColumnWidthConstraints([QTextLength(QTextLength.Type.PercentageLength, 100 / num_cols)] * num_cols)

    table_bg = QColor(t_style["background-color"]) if QColor(t_style.get("background-color", "")).isValid() else None
    table_fg = QColor(t_style["color"]) if QColor(t_style.get("color", "")).isValid() else None
    table = cursor.insertTable(len(rows), num_cols, fmt)

    cell_records = []
    for r, prow in enumerate(placed):
        for col, cs, rs, info in prow:
            if cs > 1 or rs > 1:
                table.mergeCells(r, col, rs, cs)
            cell = table.cellAt(r, col)
            cst = _style(info["attrs"].get("style", ""))
            cf = cell.format().toTableCellFormat()
            base_border = _parse_border_decl(cst.get("border", "")) if "border" in cst else (
                1, QTextFrameFormat.BorderStyle.BorderStyle_Solid, BORDER)
            for css_side, qt_side in _SIDES:
                bw, bstyle, bcol = (_parse_border_decl(cst[f"border-{css_side}"])
                                    if f"border-{css_side}" in cst else base_border)
                getattr(cf, f"set{qt_side}Border")(bw)
                getattr(cf, f"set{qt_side}BorderStyle")(bstyle)
                if bcol is not None:
                    getattr(cf, f"set{qt_side}BorderBrush")(QBrush(bcol))
            bg_val = cst.get("background-color", "")
            bg_col = QColor(bg_val) if bg_val and QColor(bg_val).isValid() else table_bg
            if bg_col is not None:
                cf.setBackground(QBrush(bg_col))
            fg_val = cst.get("color", "")
            if fg_val and QColor(fg_val).isValid():
                cf.setForeground(QBrush(QColor(fg_val)))
            elif table_fg is not None:
                cf.setForeground(QBrush(table_fg))
            elif bg_col is not None:
                # Contraste legible tanto en tema claro como oscuro sobre celdas con color propio
                cf.setForeground(QBrush(_DARK_INK if _luma(bg_col) > 140 else _LIGHT_INK))
            va = _VALIGN_MAP.get(cst.get("vertical-align", "top").lower(), _VALIGN_MAP["top"])
            cf.setVerticalAlignment(va)
            cell.setFormat(cf)

            inner = clean_line[info["start"]:info["end"]]
            paras, multi_p = _cell_paragraphs(inner)
            cell_align_flag = _ALIGN_MAP.get(cst.get("text-align", "left").lower(), Qt.AlignmentFlag.AlignLeft)
            ccur = cell.firstCursorPosition()
            for pi, (p_html, p_align) in enumerate(paras):
                if pi:
                    ccur.insertBlock()
                bf = QTextBlockFormat(ccur.blockFormat())
                bf.setAlignment(_ALIGN_MAP.get(p_align, cell_align_flag) if p_align else cell_align_flag)
                ccur.setBlockFormat(bf)
                text_line = convert.line_unescape(
                    convert.NOTE.sub(r"[Nota: \1]", p_html)
                    .replace(convert.SC_OPEN, "<sc>").replace(convert.SC_CLOSE, "</sc>")
                )
                _insert_marked(ccur, text_line, color)
                if info["tag"] == "th":
                    sel = cell.firstCursorPosition()
                    sel.setPosition(cell.lastPosition(), sel.MoveMode.KeepAnchor)
                    bold_fmt = QTextCharFormat()
                    bold_fmt.setFontWeight(700)
                    sel.mergeCharFormat(bold_fmt)
            cell_records.append({
                "r": r, "c": col, "start": info["start"], "end": info["end"],
                "multi_p": multi_p, "init": _dump_cell(cell, multi_p),
            })

    from .table_doc import table_margins
    fmt = table.format()
    top_m, bottom_m = table_margins(table)
    fmt.setTopMargin(top_m)
    fmt.setBottomMargin(bottom_m)
    fmt.setProperty(RAW_CELLS, json.dumps(cell_records, ensure_ascii=False))
    table.setFormat(fmt)

    first_cur = table.cellAt(0, 0).firstCursorPosition()
    bf = first_cur.blockFormat()
    if k is not None:
        bf.setProperty(SOURCE, k)
    if remember:
        bf.setProperty(ORIGINAL, line)
        bf.setProperty(CANON, clean_line)
    first_cur.setBlockFormat(bf)
    cursor.setPosition(table.lastPosition() + 1)
    return table


def raw_table_line(table):
    """Devuelve la línea <table …>… actualizada si alguna celda se editó en Qt, o intacta si no cambió nada."""
    raw = table.format().property(RAW_TABLE) or ""
    meta = table.format().property(RAW_CELLS)
    if not meta:
        return raw
    try:
        records = json.loads(meta)
    except ValueError:
        return raw
    edits = []
    for rec in records:
        if rec["r"] >= table.rows() or rec["c"] >= table.columns():
            continue
        cell = table.cellAt(rec["r"], rec["c"])
        now = _dump_cell(cell, rec["multi_p"])
        if now != rec["init"]:
            edits.append((rec["start"], rec["end"], now))
    if not edits:
        return raw
    out = raw
    for start, end, replacement in sorted(edits, reverse=True):
        out = out[:start] + replacement + out[end:]
    return out


# ------------------------------------------------------------------ modelo editable y serialización

def _format_style(decls):
    return "; ".join(f"{k}: {v}" for k, v in decls.items() if k and v)


def parse_raw_table(line):
    """Parsea una línea <table …>… en un modelo mutable conservando todos sus estilos CSS."""
    clean_line = line.replace("\r", " ").replace("\n", " ")
    parser = _RawTableParser(clean_line + "</table>")
    parser.feed(clean_line + "</table>")
    parser.close()
    t_attrs = {k: v for k, v in parser.table_attrs.items() if k != "style"}
    t_style = _style(parser.table_attrs.get("style", ""))
    rows = []
    for row in parser.rows:
        if not row:
            continue
        out_row = []
        for c in row:
            c_attrs = {k: v for k, v in c["attrs"].items() if k not in ("style", "colspan", "rowspan")}
            out_row.append({
                "tag": c["tag"], "colspan": c["colspan"], "rowspan": c["rowspan"],
                "attrs": c_attrs, "style": _style(c["attrs"].get("style", "")),
                "inner": clean_line[c["start"]:c["end"]],
            })
        rows.append(out_row)
    has_head = parser.has_thead or (bool(rows) and all(c["tag"] == "th" for c in rows[0]))
    return {
        "attrs": t_attrs, "style": t_style, "col_widths": list(parser.col_widths),
        "has_head": has_head, "rows": rows,
    }


def serialize_raw_table(model):
    """Serializa el modelo de parse_raw_table en una línea <table …>… válida en XHTML."""
    t_style = dict(model["style"])
    t_style.setdefault("border-collapse", "collapse")
    t_attrs = dict(model["attrs"])
    t_attrs.setdefault("class", "lnc-word")
    attr_str = "".join(f' {k}="{html.escape(v, quote=True)}"' for k, v in t_attrs.items() if v)
    if s := _format_style(t_style):
        attr_str += f' style="{html.escape(s, quote=True)}"'
    parts = [f"<table{attr_str}>"]
    if model["col_widths"]:
        cols = "".join(f'<col style="width: {w:.6g}%"/>' for w in model["col_widths"])
        parts.append(f"<colgroup>{cols}</colgroup>")
    rows = [r for r in model["rows"] if r]
    if not rows:
        return ""
    can_thead = model["has_head"] and all(c["rowspan"] == 1 for c in rows[0])

    def render_row(row, as_head):
        tag_default = "th" if as_head else "td"
        cells = []
        for c in row:
            tag = tag_default
            a = "".join(f' {k}="{html.escape(v, quote=True)}"' for k, v in c["attrs"].items() if v)
            if c["colspan"] > 1:
                a += f' colspan="{c["colspan"]}"'
            if c["rowspan"] > 1:
                a += f' rowspan="{c["rowspan"]}"'
            if cs := _format_style(c["style"]):
                a += f' style="{html.escape(cs, quote=True)}"'
            cells.append(f"<{tag}{a}>{c['inner']}</{tag}>")
        return f"<tr>{''.join(cells)}</tr>"

    if can_thead:
        parts.append("<thead>" + render_row(rows[0], True) + "</thead>")
        body_rows = rows[1:]
    else:
        body_rows = rows
    if body_rows:
        parts.append("<tbody>" + "".join(render_row(r, model["has_head"] and i == 0 and not can_thead)
                                         for i, r in enumerate(body_rows)) + "</tbody>")
    return "".join(parts)


def _cell_border_side(cstyle, side):
    """(width, css_style, color) efectivo de un lado de celda."""
    key = f"border-{side}"
    if key in cstyle:
        return _border_parts(cstyle[key])
    if "border" in cstyle:
        return _border_parts(cstyle["border"])
    return 1, "solid", ""


def raw_table_info(table):
    """Extrae (rows_text, head, options, aligns, valigns, spans, heights, cell_bgs) de una RAW_TABLE para el diálogo."""
    model = parse_raw_table(raw_table_line(table))
    rows = model["rows"]
    num_cols, placed, _ = _grid_layout(rows)
    t_style = model["style"]

    options = []
    # Ancho y posición
    w_pct = 100
    if m := re.match(r"(\d+(?:\.\d+)?)\s*%", t_style.get("width", "")):
        w_pct = max(20, min(100, round(float(m[1]))))
    if w_pct < 100:
        options.append(f"ancho-{w_pct}")
        margin = t_style.get("margin", "")
        parts = margin.split()
        if "auto" in parts:
            if len(parts) == 2 or (len(parts) == 4 and parts[1] == "auto" and parts[3] == "auto"):
                options.append("pos-centro")
            elif len(parts) == 4 and parts[3] == "auto":
                options.append("pos-derecha")
    if len(model["col_widths"]) == num_cols and sum(model["col_widths"]) > 0:
        from .table_doc import _whole_widths
        options.append(convert.widths_option(_whole_widths(model["col_widths"])))

    # Colores de tabla
    if bg := t_style.get("background-color", ""):
        if QColor(bg).isValid():
            options.append("fondo-" + QColor(bg).name().lstrip("#"))
    if fg := t_style.get("color", ""):
        if QColor(fg).isValid():
            options.append("texto-" + QColor(fg).name().lstrip("#"))
    if bs := t_style.get("box-shadow", ""):
        if bs.strip().lower() == "none":
            options.append(convert.NO_GLOW)
        elif m := _HEX_RE.search(bs):
            options.append("brillo-" + m[0].lstrip("#").lower())

    # Detectar borde dominante (color y estilo) y lados ocultos
    b_styles, b_colors = [], []
    side_on = {"top": False, "bottom": False, "left": False, "right": False, "h": False, "v": False}
    has_h = len(rows) > 1
    has_v = num_cols > 1
    for r, prow in enumerate(placed):
        for col, cs, rs, cell in prow:
            st = cell["style"]
            for side in ("top", "bottom", "left", "right"):
                bw, bstyle, bcol = _cell_border_side(st, side)
                visible = bw > 0 and bstyle != "none"
                if visible:
                    b_styles.append(bstyle)
                    if bcol:
                        b_colors.append(bcol)
                if side == "top":
                    side_on["top" if r == 0 else "h"] |= visible
                elif side == "bottom":
                    side_on["bottom" if r + rs >= len(rows) else "h"] |= visible
                elif side == "left":
                    side_on["left" if col == 0 else "v"] |= visible
                elif side == "right":
                    side_on["right" if col + cs >= num_cols else "v"] |= visible
    for zone, opt in (("top", "sin-arriba"), ("bottom", "sin-abajo"), ("left", "sin-izquierda"),
                      ("right", "sin-derecha")):
        if not side_on[zone]:
            options.append(opt)
    if has_h and not side_on["h"]:
        options.append("sin-horizontales")
    if has_v and not side_on["v"]:
        options.append("sin-verticales")
    if b_styles:
        dom_style = max(set(b_styles), key=b_styles.count)
        if dom_style in _BSTYLE_TO_OPT:
            options.append(_BSTYLE_TO_OPT[dom_style])
    if b_colors:
        dom_col = max(set(b_colors), key=b_colors.count)
        options.append("borde-" + dom_col.lstrip("#"))

    rows_text, aligns, valigns, spans, heights, cell_bgs = [], [], [], [], [], []
    for row in rows:
        r_text, r_a, r_v, r_s, r_h, r_bg = [], "", "", [], [], []
        for c in row:
            paras, multi = _cell_paragraphs(c["inner"])
            raw_text = "<br/>".join(p for p, _ in paras) if multi else c["inner"]
            txt = convert.line_unescape(
                convert.NOTE.sub(r"[Nota: \1]", raw_text)
                .replace(convert.SC_OPEN, "<sc>").replace(convert.SC_CLOSE, "</sc>")
            )
            r_text.append(txt)
            r_a += _ALIGN_TO_CODE.get(c["style"].get("text-align", "left").lower(), "i")
            r_v += _VALIGN_TO_CODE.get(c["style"].get("vertical-align", "top").lower(), "a")
            r_s.append(c["colspan"])
            r_h.append(c["rowspan"])
            bg = c["style"].get("background-color", "")
            r_bg.append(QColor(bg).name() if bg and QColor(bg).isValid() else "")
        rows_text.append(r_text)
        aligns.append(r_a)
        valigns.append(r_v)
        spans.append(r_s)
        heights.append(r_h)
        cell_bgs.append(r_bg)
    return rows_text, model["has_head"], options, aligns, valigns, spans, heights, cell_bgs


def raw_table_cell_borders(table):
    """[[{lado: {style, width, color}} de cada celda]] que difieren del borde global detectado en una RAW_TABLE."""
    from .table_doc import BORDER
    model = parse_raw_table(raw_table_line(table))
    rows = model["rows"]
    num_cols, placed, _ = _grid_layout(rows)
    _, _, options, *_ = raw_table_info(table)
    tcolors = convert.table_colors(options)
    out = []
    for r, prow in enumerate(placed):
        row_out = []
        for col, cs, rs, cell in prow:
            st = cell["style"]
            first_r, last_r = r == 0, r + rs >= len(rows)
            first_c, last_c = col == 0, col + cs >= num_cols
            overrides = {}
            for side in convert.BORDER_SIDES:
                bw, bs, bc = _cell_border_side(st, side)
                ebw, ebs, ebc = convert.effective_cell_border(
                    options, side, first_r, last_r, first_c, last_c, None, tcolors
                )
                act_off = bw <= 0 or bs == "none"
                exp_off = ebw <= 0 or ebs == "none"
                if act_off and exp_off:
                    continue
                if act_off and not exp_off:
                    overrides[side] = {"style": "none", "width": 0, "color": ""}
                    continue
                norm_bc = bc.lower() if bc else BORDER.name().lower()
                if exp_off or bs != ebs or bw != ebw or norm_bc != ebc.lower():
                    overrides[side] = {
                        "style": bs if bs in ("solid", "double", "dotted", "dashed") else "solid",
                        "width": bw if 1 <= bw <= 4 else 1,
                        "color": norm_bc if QColor(norm_bc).isValid() else "",
                    }
            row_out.append(overrides)
        out.append(row_out)
    return out


def _clone_cell_style(ref_cell):
    st = dict(ref_cell["style"])
    return st


def mutate_insert_row(line, at, ref_row):
    """Inserta una fila vacía en at copiando estilos visuales de ref_row y ajustando rowspans."""
    model = parse_raw_table(line)
    rows = model["rows"]
    num_cols, placed, occupied = _grid_layout(rows)
    ref_row = max(0, min(ref_row, len(rows) - 1))
    # Celdas que atraviesan el punto de inserción (empezaron antes de at y siguen en at) crecen en rowspan
    covered_cols = set()
    if 0 < at < len(rows):
        for c in range(num_cols):
            orig = occupied.get((at, c))
            if orig and orig[0] < at:
                covered_cols.add(c)
                if orig[1] == c:
                    orig[2]["rowspan"] += 1
    new_row = []
    c = 0
    while c < num_cols:
        if c in covered_cols:
            c += 1
            continue
        ref = occupied.get((ref_row, c))
        st = _clone_cell_style(ref[2]) if ref else {"padding": "4px 6px", "border": "1px solid"}
        new_row.append({"tag": "td", "colspan": 1, "rowspan": 1, "attrs": {}, "style": st, "inner": ""})
        c += 1
    rows.insert(at, new_row)
    return serialize_raw_table(model)


def mutate_delete_row(line, row_idx):
    """Elimina la fila row_idx conservando celdas que cruzan desde arriba o bajan hacia abajo. None si era la última."""
    model = parse_raw_table(line)
    rows = model["rows"]
    if len(rows) <= 1 or not 0 <= row_idx < len(rows):
        return None
    num_cols, placed, occupied = _grid_layout(rows)
    # 1. Celdas que empezaron antes de row_idx y llegan hasta row_idx: reducir rowspan en 1
    seen = set()
    for c in range(num_cols):
        orig = occupied.get((row_idx, c))
        if orig and orig[0] < row_idx and id(orig[2]) not in seen:
            orig[2]["rowspan"] = max(1, orig[2]["rowspan"] - 1)
            seen.add(id(orig[2]))
    # 2. Celdas que empiezan en row_idx con rowspan > 1: bajarlas a row_idx + 1 con rowspan - 1
    carrying = []
    for col, cs, rs, cell in placed[row_idx]:
        if rs > 1:
            carried = dict(cell, rowspan=rs - 1)
            carrying.append((col, carried))
    if carrying and row_idx + 1 < len(rows):
        next_placed = [(col, cell) for col, _, _, cell in placed[row_idx + 1]]
        merged = sorted(next_placed + carrying, key=lambda item: item[0])
        rows[row_idx + 1] = [cell for _, cell in merged]
    del rows[row_idx]
    if row_idx == 0:
        model["has_head"] = False
    return serialize_raw_table(model)


def mutate_insert_col(line, at, neighbour):
    """Inserta una columna vacía en la columna de cuadrícula at copiando el estilo visual de neighbour."""
    model = parse_raw_table(line)
    rows = model["rows"]
    num_cols, placed, occupied = _grid_layout(rows)
    neighbour = max(0, min(neighbour, num_cols - 1))
    seen_span = set()
    for r, prow in enumerate(placed):
        # ¿Alguna celda abarca desde antes de at hasta después de at? Si es así, crece su colspan
        crossing = occupied.get((r, at)) if 0 < at < num_cols else None
        if crossing and crossing[1] < at:
            if id(crossing[2]) not in seen_span:
                crossing[2]["colspan"] += 1
                seen_span.add(id(crossing[2]))
            continue
        ref = occupied.get((r, neighbour))
        st = _clone_cell_style(ref[2]) if ref else {"padding": "4px 6px", "border": "1px solid"}
        tag = "th" if model["has_head"] and r == 0 else "td"
        new_cell = {"tag": tag, "colspan": 1, "rowspan": 1, "attrs": {}, "style": st, "inner": ""}
        insert_pos = next((i for i, (col, _, _, _) in enumerate(prow) if col >= at), len(rows[r]))
        rows[r].insert(insert_pos, new_cell)
    if len(model["col_widths"]) == num_cols:
        ws = model["col_widths"]
        half = ws[neighbour] / 2
        model["col_widths"] = ws[:neighbour] + [half, ws[neighbour] - half] + ws[neighbour + 1:]
    return serialize_raw_table(model)


def mutate_delete_col(line, col_idx):
    """Elimina la columna col_idx; None si era la última columna."""
    model = parse_raw_table(line)
    rows = model["rows"]
    num_cols, placed, occupied = _grid_layout(rows)
    if num_cols <= 1 or not 0 <= col_idx < num_cols:
        return None
    seen = set()
    for r in range(len(rows)):
        orig = occupied.get((r, col_idx))
        if not orig or id(orig[2]) in seen:
            continue
        seen.add(id(orig[2]))
        cell = orig[2]
        if cell["colspan"] > 1:
            cell["colspan"] -= 1
        else:
            rows[orig[0]].remove(cell)
    rows[:] = [r for r in rows if r]
    if not rows:
        return None
    if len(model["col_widths"]) == num_cols:
        rest = model["col_widths"][:col_idx] + model["col_widths"][col_idx + 1:]
        total = sum(rest)
        model["col_widths"] = [w * 100 / total for w in rest] if total else [100 / len(rest)] * len(rest)
    return serialize_raw_table(model)


def mutate_merge(line, r0, height, c0, width):
    """Une las celdas en el rectángulo (r0..r0+height-1, c0..c0+width-1) conservando su estilo y contenido."""
    model = parse_raw_table(line)
    rows = model["rows"]
    _, _, occupied = _grid_layout(rows)
    anchor_info = occupied.get((r0, c0))
    if not anchor_info:
        return line
    anchor = anchor_info[2]
    texts, to_remove = [], []
    seen = set()
    for r in range(r0, r0 + height):
        for c in range(c0, c0 + width):
            orig = occupied.get((r, c))
            if not orig or id(orig[2]) in seen:
                continue
            seen.add(id(orig[2]))
            cell = orig[2]
            if cell["inner"].strip():
                texts.append(cell["inner"].strip())
            if cell is not anchor:
                to_remove.append((orig[0], cell))
    anchor["colspan"] = width
    anchor["rowspan"] = height
    anchor["inner"] = ("<br/>" if height > 1 else " ").join(texts)
    for r, cell in to_remove:
        if cell in rows[r]:
            rows[r].remove(cell)
    return serialize_raw_table(model)


def mutate_split(line, r0, c0):
    """Separa una celda unida en (r0, c0) en celdas 1x1 copiando su estilo visual."""
    model = parse_raw_table(line)
    rows = model["rows"]
    _, placed, occupied = _grid_layout(rows)
    orig = occupied.get((r0, c0))
    if not orig:
        return line
    r_start, c_start, cell = orig
    cs, rs = cell["colspan"], cell["rowspan"]
    if cs <= 1 and rs <= 1:
        return line
    cell["colspan"], cell["rowspan"] = 1, 1
    for rr in range(r_start, r_start + rs):
        row_items = [(col, item) for col, _, _, item in placed[rr]]
        for cc in range(c_start, c_start + cs):
            if rr == r_start and cc == c_start:
                continue
            blank = {"tag": cell["tag"], "colspan": 1, "rowspan": 1, "attrs": {},
                     "style": _clone_cell_style(cell), "inner": ""}
            row_items.append((cc, blank))
        row_items.sort(key=lambda item: item[0])
        rows[rr] = [item for _, item in row_items]
    return serialize_raw_table(model)


def mutate_cells_style(line, coords, *, align=None, valign=None, bg=...):
    """Actualiza alineación horizontal/vertical o color de fondo en las celdas coords=[(r, c), ...]."""
    model = parse_raw_table(line)
    _, _, occupied = _grid_layout(model["rows"])
    touched = set()
    for r, c in coords:
        orig = occupied.get((r, c))
        if not orig or id(orig[2]) in touched:
            continue
        touched.add(id(orig[2]))
        st = orig[2]["style"]
        if align is not None:
            css_a = _CODE_TO_ALIGN.get(align, "left")
            if css_a == "left":
                st.pop("text-align", None)
            else:
                st["text-align"] = css_a
        if valign is not None:
            st["vertical-align"] = _CODE_TO_VALIGN.get(valign, "top")
        if bg is not ...:
            if bg and QColor(bg).isValid():
                st["background-color"] = QColor(bg).name()
            else:
                st.pop("background-color", None)
    return serialize_raw_table(model)


def mutate_toggle_head(line):
    model = parse_raw_table(line)
    model["has_head"] = not model["has_head"]
    return serialize_raw_table(model)


def _apply_border_changes(model, *, hidden=None, bstyle=None, bcolor=None):
    """Aplica bordes ocultos, estilo de borde o color de borde en todas las celdas del modelo."""
    from .table_doc import BORDER
    rows = model["rows"]
    num_cols, placed, _ = _grid_layout(rows)
    for r, prow in enumerate(placed):
        for col, cs, rs, cell in prow:
            st = cell["style"]
            sides = {s: _cell_border_side(st, s) for s in ("top", "bottom", "left", "right")}
            st.pop("border", None)
            for s in ("top", "bottom", "left", "right"):
                bw, bs, bc = sides[s]
                if hidden is not None:
                    is_off = (
                        ("sin-arriba" if r == 0 else "sin-horizontales") in hidden if s == "top" else
                        ("sin-abajo" if r + rs >= len(rows) else "sin-horizontales") in hidden if s == "bottom" else
                        ("sin-izquierda" if col == 0 else "sin-verticales") in hidden if s == "left" else
                        ("sin-derecha" if col + cs >= num_cols else "sin-verticales") in hidden
                    )
                    if is_off:
                        bw, bs = 0, "none"
                    elif bw <= 0 or bs == "none":
                        bw = 3 if bstyle == "double" else 1
                        bs = bstyle or "solid"
                        bc = bc or bcolor or BORDER.name()
                if bstyle is not None and bw > 0 and bs != "none":
                    bs = bstyle or "solid"
                    bw = 3 if bs == "double" else max(1, bw if bw <= 2 else 1)
                if bcolor is not None and bw > 0 and bs != "none":
                    bc = bcolor or BORDER.name()
                st[f"border-{s}"] = "0" if (bw <= 0 or bs == "none") else f"{bw}px {bs} {bc or BORDER.name()}"
            vals = [st[f"border-{s}"] for s in ("top", "bottom", "left", "right")]
            if len(set(vals)) == 1:
                for s in ("top", "bottom", "left", "right"):
                    st.pop(f"border-{s}", None)
                st["border"] = vals[0]


def mutate_borders(line, *, hidden=None, bstyle=None, bcolor=None):
    model = parse_raw_table(line)
    css_bs = _OPT_TO_BSTYLE.get(bstyle, bstyle) if bstyle is not None else None
    _apply_border_changes(model, hidden=hidden, bstyle=css_bs, bcolor=bcolor)
    return serialize_raw_table(model)


def mutate_table_style(line, *, colors=None, width=None, pos=None, col_widths=None, preset_style=None):
    """Cambia colores, brillo, ancho, posición, anchos de columna o estilo rápido de una RAW_TABLE."""
    from .table_doc import GAME_BG, GAME_BORDER, GAME_HEAD, GAME_INK, ZEBRA_TINT
    model = parse_raw_table(line)
    t_style = model["style"]
    if width is not None:
        w = max(20, min(100, int(width)))
        t_style["width"] = f"{w}%"
        if w >= 100:
            t_style["margin"] = "0.8em 0"
    if pos is not None:
        w = 100
        if m := re.match(r"(\d+(?:\.\d+)?)\s*%", t_style.get("width", "")):
            w = round(float(m[1]))
        if w < 100 and pos == "pos-centro":
            t_style["margin"] = "0.8em auto"
        elif w < 100 and pos == "pos-derecha":
            t_style["margin"] = "0.8em 0 0.8em auto"
        else:
            t_style["margin"] = "0.8em 0"
    if col_widths is not None:
        total = sum(col_widths)
        model["col_widths"] = [round(100 * w / total, 2) for w in col_widths] if total > 0 else []
    if colors is not None:
        if "fondo" in colors:
            if colors["fondo"]:
                t_style["background-color"] = QColor(colors["fondo"]).name()
            else:
                t_style.pop("background-color", None)
        if "texto" in colors:
            if colors["texto"]:
                t_style["color"] = QColor(colors["texto"]).name()
            else:
                t_style.pop("color", None)
        if "brillo" in colors:
            if colors["brillo"] == "none":
                t_style["box-shadow"] = "none"
            elif colors["brillo"]:
                t_style["box-shadow"] = f"0 0 10px 1px {QColor(colors['brillo']).name()}"
            else:
                t_style.pop("box-shadow", None)
        if "borde" in colors:
            _apply_border_changes(model, bcolor=QColor(colors["borde"]).name() if colors["borde"] else "")
    if preset_style is not None:
        if preset_style == "juego":
            t_style["background-color"] = GAME_BG.name()
            t_style["color"] = GAME_INK.name()
            t_style["box-shadow"] = f"0 0 10px 1px {GAME_BORDER.name()}"
            _apply_border_changes(model, bcolor=GAME_BORDER.name())
            for r, row in enumerate(model["rows"]):
                for c in row:
                    c["style"]["background-color"] = GAME_HEAD.name() if (model["has_head"] and r == 0) else GAME_BG.name()
                    c["style"]["color"] = GAME_INK.name()
        elif preset_style == "compacta":
            for row in model["rows"]:
                for c in row:
                    c["style"]["padding"] = "0.1em 0.25em"
                    c["style"]["font-size"] = "0.85em"
        elif preset_style == "cebra":
            for r, row in enumerate(model["rows"]):
                if (r if model["has_head"] else r + 1) % 2 == 0 and (not model["has_head"] or r > 0):
                    for c in row:
                        c["style"]["background-color"] = f"rgba({ZEBRA_TINT.red()}, {ZEBRA_TINT.green()}, {ZEBRA_TINT.blue()}, 0.08)"
    return serialize_raw_table(model)


def _collapse_cell_border_style(st):
    vals = [st[f"border-{s}"] for s in ("top", "bottom", "left", "right") if f"border-{s}" in st]
    if len(vals) == 4 and len(set(vals)) == 1:
        for s in ("top", "bottom", "left", "right"):
            st.pop(f"border-{s}", None)
        st["border"] = vals[0]


def _apply_individual_cell_borders(model, options, cell_borders):
    """Aplica los bordes individuales (cell_borders[r][i]) encima de los bordes ya puestos en model."""
    from .table_doc import BORDER
    rows = model["rows"]
    num_cols, placed, _ = _grid_layout(rows)
    tcolors = convert.table_colors(options)
    for r, prow in enumerate(placed):
        row_cb = cell_borders[r] if r < len(cell_borders) else []
        for idx, (col, cs, rs, cell) in enumerate(prow):
            cb = row_cb[idx] if idx < len(row_cb) else {}
            if not cb:
                continue
            st = cell["style"]
            sides = {s: _cell_border_side(st, s) for s in convert.BORDER_SIDES}
            st.pop("border", None)
            first_r, last_r = r == 0, r + rs >= len(rows)
            first_c, last_c = col == 0, col + cs >= num_cols
            for s in convert.BORDER_SIDES:
                if s in cb:
                    bw, bs, bc = convert.effective_cell_border(
                        options, s, first_r, last_r, first_c, last_c, cb[s], tcolors
                    )
                    st[f"border-{s}"] = "0" if (bw <= 0 or bs == "none") else f"{bw}px {bs} {bc or BORDER.name()}"
                else:
                    bw, bs, bc = sides[s]
                    st[f"border-{s}"] = "0" if (bw <= 0 or bs == "none") else f"{bw}px {bs} {bc or BORDER.name()}"
            _collapse_cell_border_style(st)


def mutate_cells_borders(line, coords, edge, spec=None):
    """Cambia o restablece bordes individuales de las celdas coords=[(r, c), ...] en una RAW_TABLE."""
    from .table_doc import BORDER
    model = parse_raw_table(line)
    rows = model["rows"]
    num_cols, placed, occupied = _grid_layout(rows)
    rects, cell_by_rc, bmap = [], {}, {}
    for r, prow in enumerate(placed):
        for col, cs, rs, cell in prow:
            rects.append((r, col, rs, cs))
            cell_by_rc[(r, col)] = cell
            bmap[(r, col)] = {}
    selected = {occupied[rc][:2] for rc in coords if rc in occupied}
    if not selected:
        return line
    if edge == "reset":
        # Restablecer a 1px solid del color dominante
        reset_spec = {"style": "solid", "width": 1, "color": BORDER.name()}
        convert.apply_selection_borders(rects, bmap, selected, "all", reset_spec)
    else:
        convert.apply_selection_borders(rects, bmap, selected, edge, spec)
    for rc, ov in bmap.items():
        if not ov:
            continue
        cell = cell_by_rc[rc]
        st = cell["style"]
        sides = {s: _cell_border_side(st, s) for s in convert.BORDER_SIDES}
        st.pop("border", None)
        for s in convert.BORDER_SIDES:
            if s in ov:
                entry = ov[s]
                bs = (entry.get("style") or "solid").lower()
                if bs == "none":
                    st[f"border-{s}"] = "0"
                else:
                    bw = int(entry.get("width") or 0) or (3 if bs == "double" else 1)
                    if bs == "double" and bw < 3:
                        bw = 3
                    bc = entry.get("color") or sides[s][2] or BORDER.name()
                    st[f"border-{s}"] = f"{bw}px {bs} {bc}"
            else:
                bw, bs, bc = sides[s]
                st[f"border-{s}"] = "0" if (bw <= 0 or bs == "none") else f"{bw}px {bs} {bc or BORDER.name()}"
        _collapse_cell_border_style(st)
    return serialize_raw_table(model)


def mutate_from_dialog(line, rows_data, head, options, aligns, valigns, spans, heights, cell_bgs, cell_borders=None):
    """Aplica los cambios del diálogo «Editar tabla…» sobre una RAW_TABLE conservando su estructura HTML/CSS."""
    from .table_doc import BORDER
    old = parse_raw_table(line)
    old_rows = old["rows"]
    _, _, old_occ = _grid_layout(old_rows)
    model = {
        "attrs": dict(old["attrs"]),
        "style": dict(old["style"]),
        "col_widths": list(old["col_widths"]),
        "has_head": bool(head),
        "rows": [],
    }
    # Actualizar celdas manteniendo el padding/bordes extra de las existentes cuando coinciden
    for r, row_vals in enumerate(rows_data):
        codes = aligns[r] if aligns and r < len(aligns) else "i" * len(row_vals)
        vcodes = valigns[r] if valigns and r < len(valigns) else "a" * len(row_vals)
        r_spans = spans[r] if spans and r < len(spans) else [1] * len(row_vals)
        r_heights = heights[r] if heights and r < len(heights) else [1] * len(row_vals)
        r_bgs = cell_bgs[r] if cell_bgs and r < len(cell_bgs) else [""] * len(row_vals)
        out_row = []
        col = 0
        for i, text in enumerate(row_vals):
            ref = old_occ.get((r, col))
            st = dict(ref[2]["style"]) if ref else {"padding": "4px 6px", "border": f"1px solid {BORDER.name()}"}
            css_a = _CODE_TO_ALIGN.get(codes[i] if i < len(codes) else "i", "left")
            if css_a == "left":
                st.pop("text-align", None)
            else:
                st["text-align"] = css_a
            st["vertical-align"] = _CODE_TO_VALIGN.get(vcodes[i] if i < len(vcodes) else "a", "top")
            bg = r_bgs[i] if i < len(r_bgs) else ""
            if bg and QColor(bg).isValid():
                st["background-color"] = QColor(bg).name()
            else:
                st.pop("background-color", None)
            cs = r_spans[i] if i < len(r_spans) else 1
            rs = r_heights[i] if i < len(r_heights) else 1
            raw_txt = str(text).strip()
            inner = convert._inline_table(raw_txt) if "<" in raw_txt else convert._inline(raw_txt)
            out_row.append({
                "tag": "th" if head and r == 0 else "td",
                "colspan": cs, "rowspan": rs,
                "attrs": dict(ref[2]["attrs"]) if ref else {},
                "style": st, "inner": inner,
            })
            col += cs
        model["rows"].append(out_row)

    # Aplicar opciones de tabla (ancho, posición, colores, brillo, bordes, anchos de columna)
    num_cols, _, _ = _grid_layout(model["rows"])
    cw = convert.col_widths(options, num_cols)
    if cw:
        model["col_widths"] = cw
    elif len(model["col_widths"]) != num_cols:
        model["col_widths"] = []
    w_pct = convert.table_width(options)
    pos = convert.table_pos(options)
    model["style"]["width"] = f"{w_pct}%"
    model["style"]["margin"] = ("0.8em auto" if w_pct < 100 and pos == "pos-centro"
                                else "0.8em 0 0.8em auto" if w_pct < 100 and pos == "pos-derecha"
                                else "0.8em 0")
    tcolors = convert.table_colors(options)
    for key, css_key in (("fondo", "background-color"), ("texto", "color")):
        if key in tcolors:
            model["style"][css_key] = tcolors[key]
        else:
            model["style"].pop(css_key, None)
    if tcolors.get("brillo") == "none":
        model["style"]["box-shadow"] = "none"
    elif "brillo" in tcolors:
        model["style"]["box-shadow"] = f"0 0 10px 1px {tcolors['brillo']}"
    else:
        model["style"].pop("box-shadow", None)

    hidden = [o for o in options if o in convert.TABLE_BORDERS]
    bstyle_opt = convert.table_border_style(options)
    css_bs = _OPT_TO_BSTYLE.get(bstyle_opt, "solid")
    _apply_border_changes(model, hidden=hidden, bstyle=css_bs, bcolor=tcolors.get("borde"))
    if cell_borders:
        _apply_individual_cell_borders(model, options, cell_borders)
    return serialize_raw_table(model)
