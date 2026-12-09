"""Revisión del libro, comentarios y registro de trabajo."""

import copy
import difflib
import html
import re
import time
from datetime import datetime

import shiboken6
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QActionGroup, QColor, QPalette, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGridLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QTextBrowser,
    QTextEdit,
    QVBoxLayout,
    QWidgetAction,
)

from lnc.motor import convert
from lnc.editor import editor
from lnc.qt import qtk
from lnc.qt import theme
from lnc.ventana import versions
from lnc.qt.qtk import Dialog, messagebox
from lnc.qt.qtk import button as _button, label as _label, row as _row
from lnc.ventana.report import issue_key as _issue_key
from lnc.ventana.rows import ON

from .history import history_entry
from .language_tools import GRAMMAR_KINDS
from .settings import FRONT

DIALOG_KINDS = frozenset({"dialog", "dialog-quotes", "dialog-case"})  # avisos de convert.TYPOS sobre diálogos
COMMENT_KINDS = frozenset({"comment"})
NAME_KINDS = frozenset({"glossary", "name-variant", "honorific"})  # pasada de glosario y nombres
ECHO_KINDS = frozenset({"echo", "repeated", "duplicate"})  # pasada de ecos y repeticiones
# Lo que dice F8 al acabar un repaso filtrado (issue_kinds)
DONE_MESSAGES = {DIALOG_KINDS: "No quedan diálogos sospechosos", COMMENT_KINDS: "No quedan comentarios",
                 GRAMMAR_KINDS: "No quedan avisos de gramática",
                 NAME_KINDS: "No quedan avisos de glosario ni de nombres",
                 ECHO_KINDS: "No quedan ecos ni repeticiones"}


def _ask_note(parent, note):
    """Texto del comentario del revisor (note: el de ahora), o None si se cancela."""
    text, ok = QInputDialog.getMultiLineText(parent, "Comentario del revisor",
                                             "Nota sobre este párrafo, para ti o para el traductor (no sale en el "
                                             "EPUB). Vacía, quita el comentario:", note)
    return text if ok else None


WORK_KEYS = ("minutes", "paragraphs", "reviewed")


def _log_work(work, day, **amounts):
    """Suma minutos, párrafos cambiados o capítulos revisados al día day ("AAAA-MM-DD") de work."""
    entry = work.setdefault(day, {})
    for key, n in amounts.items():
        entry[key] = round(entry.get(key, 0) + n, 1)


def _work_summary(work, today):
    """[(rótulo, minutos, párrafos, revisados)] de hoy, de los últimos 7 días y del total del libro."""
    from datetime import date, timedelta
    week = {(date.fromisoformat(today) - timedelta(days=n)).isoformat() for n in range(7)}
    out = []
    for label, days in (("Hoy", {today}), ("Últimos 7 días", week), ("Total del libro", None)):
        picked = [w for day, w in work.items() if days is None or day in days]
        out.append((label, *(sum(w.get(key, 0) for w in picked) for key in WORK_KEYS)))
    return out


_P_CELL = re.compile(r"<p\b[^>]*>(.*?)</p>", re.I | re.S)


def _contrast_ink(color):
    """Tinta legible (#1a1a1a sobre fondos claros, #ececec sobre oscuros) o '' si el color no es válido."""
    c = QColor(color or "")
    if not c.isValid() or not c.alpha():
        return ""
    lum = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
    return "#1a1a1a" if lum >= 150 else "#ececec"


def _raw_cell_plain(inner):
    """Texto plano de una celda HTML preservada, conservando saltos entre párrafos y <br/>."""
    text = _P_CELL.sub(lambda m: m[1] + "\n", inner or "")
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = convert.NOTE.sub(r"[Nota: \1]", text)
    text = html.unescape(convert.TAGS.sub("", text))
    return "\n".join(part.strip() for part in text.splitlines()).strip()


def _raw_cell_rich(inner):
    """HTML interior de una celda preservada adaptado a QTextBrowser (sin <p> anidados que añadan márgenes)."""
    if _P_CELL.search(inner or ""):
        parts = [m[1].strip() for m in _P_CELL.finditer(inner)]
        body = "<br/>".join(parts)
    else:
        body = (inner or "").strip()
    return convert.NOTE.sub(r"[Nota: \1]", body)


def _diff_text_html(pieces, skip, tint):
    """Trozos de word_diff -> HTML con tintado y saltos de línea como <br/>."""
    out = []
    for t, tag in pieces:
        if tag == skip:
            continue
        esc = html.escape(t).replace("\n", "<br/>")
        out.append(f'<span style="background-color:{tint[tag]}">{esc}</span>' if tag else esc)
    return "".join(out)


def _raw_table_html(line, other_line, side, tint):
    """Tabla HTML preservada (<table …>…) dibujada con sus estilos en «Todos los cambios», resaltando solo lo cambiado."""
    model = editor.parse_raw_table(line)
    other = editor.parse_raw_table(other_line) if other_line and convert.is_raw_table(other_line) else None
    t_style = dict(model["style"])
    t_bg = t_style.get("background-color", "")
    t_fg = t_style.get("color", "")
    w_attr = ' width="100%"'
    if w_val := t_style.get("width", ""):
        if m := re.match(r"(\d+(?:\.\d+)?)\s*%", w_val):
            w_attr = f' width="{m[1]}%"'
    align_attr = ""
    margin = t_style.get("margin", "")
    if "auto" in margin:
        parts = margin.split()
        if len(parts) == 2 or (len(parts) == 4 and parts[1] == "auto" and parts[3] == "auto"):
            align_attr = ' align="center"'
        elif len(parts) == 4 and parts[3] == "auto":
            align_attr = ' align="right"'
    t_bg_attr = f' bgcolor="{html.escape(t_bg, quote=True)}"' if t_bg and QColor(t_bg).isValid() else ""
    t_css = ["border-collapse: collapse"]
    for key in ("background-color", "color", "border", "border-color", "border-style", "border-width"):
        if key in t_style:
            t_css.append(f"{key}: {t_style[key]}")
    if t_bg and not t_fg and (ink := _contrast_ink(t_bg)):
        t_css.append(f"color: {ink}")
    skip = "new" if side == "old" else "old"
    rows_html = []
    for r, row in enumerate(model["rows"]):
        cells_html = []
        for c, cell in enumerate(row):
            other_cell = (other["rows"][r][c]
                          if other and r < len(other["rows"]) and c < len(other["rows"][r]) else None)
            my_plain = _raw_cell_plain(cell["inner"])
            other_plain = _raw_cell_plain(other_cell["inner"]) if other_cell is not None else None
            if other_cell is not None and my_plain != other_plain:
                pieces = versions.word_diff(my_plain, other_plain) if side == "old" else versions.word_diff(other_plain, my_plain)
                body = _diff_text_html(pieces, skip, tint)
            elif other is not None and other_cell is None:
                esc = html.escape(my_plain).replace("\n", "<br/>")
                body = f'<span style="background-color:{tint[side]}">{esc}</span>' if esc else ""
            else:
                body = _raw_cell_rich(cell["inner"])
            cs = dict(cell["style"])
            bg = cs.get("background-color", "") or t_bg
            fg = cs.get("color", "") or t_fg
            if bg and not fg and (ink := _contrast_ink(bg)):
                cs["color"] = ink
            bg_attr = f' bgcolor="{html.escape(bg, quote=True)}"' if bg and QColor(bg).isValid() else ""
            span_attr = (f' colspan="{cell["colspan"]}"' if cell["colspan"] > 1 else "") + (
                f' rowspan="{cell["rowspan"]}"' if cell["rowspan"] > 1 else "")
            c_css = "; ".join(f"{k}: {v}" for k, v in cs.items() if k != "padding" and v)
            style_attr = f' style="{html.escape(c_css, quote=True)}"' if c_css else ""
            tag = "th" if cell["tag"] == "th" else "td"
            cells_html.append(f"<{tag}{span_attr}{bg_attr}{style_attr}>{body}</{tag}>")
        rows_html.append(f"<tr>{''.join(cells_html)}</tr>")
    table_html = (f'<table{w_attr}{align_attr}{t_bg_attr} cellspacing="0" cellpadding="4" '
                  f'style="{html.escape("; ".join(t_css), quote=True)}">{"".join(rows_html)}</table>')
    # Si solo cambiaron anchos o estilo visual, indicarlo de forma breve bajo la tabla
    if other is not None:
        notes = []
        if model["col_widths"] != other["col_widths"] and model["col_widths"]:
            fmt_w = [f"{round(w)} %" for w in model["col_widths"]]
            other_w = [f"{round(w)} %" for w in other["col_widths"]]
            shown_w = [
                f'<span style="background-color:{tint[side]}">{w}</span>'
                if i >= len(other_w) or w != other_w[i] else w
                for i, w in enumerate(fmt_w)
            ]
            notes.append("Anchos: " + " · ".join(shown_w))
        elif model["style"] != other["style"]:
            notes.append(f'<span style="background-color:{tint[side]}">Estilo de tabla actualizado</span>')
        if notes:
            table_html += f'<div style="font-size: 85%; margin-top: 2px">{" · ".join(notes)}</div>'
    return table_html


def _diff_sides(before, after, tint):
    """(html_antes, html_ahora) para una pareja de «Todos los cambios», dibujando tablas Word/nativas con sus estilos."""
    b_lines = before.split("\n") if before else []
    a_lines = after.split("\n") if after else []
    has_raw = any(convert.is_raw_table(x) for x in b_lines + a_lines)
    if not has_raw:
        pieces = versions.word_diff(_shown(before), _shown(after))
        old_marks, new_marks, kinds = _format_marks(pieces, before, after)
        note = (f'<div style="font-size: 85%">Formato cambiado: {", ".join(sorted(kinds))}</div>' if kinds else "")
        return (_change_html(pieces, before, "new", tint, _char_stacks(before), old_marks),
                _change_html(pieces, after, "old", tint, _char_stacks(after), new_marks) + note)
    if len(b_lines) <= 1 and len(a_lines) <= 1:
        b_one = b_lines[0] if b_lines else ""
        a_one = a_lines[0] if a_lines else ""
        old_h = (_raw_table_html(b_one, a_one, "old", tint) if convert.is_raw_table(b_one)
                 else (_change_html(versions.word_diff(_shown(b_one), ""), b_one, "new", tint) if b_one else ""))
        new_h = (_raw_table_html(a_one, b_one, "new", tint) if convert.is_raw_table(a_one)
                 else (_change_html(versions.word_diff("", _shown(a_one)), a_one, "old", tint) if a_one else ""))
        return old_h, new_h

    def render_many(lines, side):
        out = []
        for line in lines:
            if convert.is_raw_table(line):
                out.append(_raw_table_html(line, "", side, tint))
            else:
                pieces = versions.word_diff(_shown(line), "") if side == "old" else versions.word_diff("", _shown(line))
                out.append(_change_html(pieces, line, "new" if side == "old" else "old", tint))
        return "".join(out)

    return render_many(b_lines, "old"), render_many(a_lines, "new")


def _cell_tag(line):
    """"th" o "td" si la línea es una fila de tabla (cabecera o no); None si no lo es."""
    prefix = convert.split_prefix(line)[0]
    return ("th" if " cabecera" in prefix else "td") if prefix.startswith("<tabla") else None


def _shown(text):
    """Líneas del editor (una por «\\n») como se leen: sin marcas, y las celdas de una fila separadas por un
    tabulador, que _change_html vuelve a poner en su casilla."""
    return "\n".join("\t".join(editor.plain_line(c) for c in convert.table_cells(convert.split_prefix(line)[1]))
                     if _cell_tag(line) else editor.plain_line(line) for line in text.split("\n"))


_TAG_FORMATS = {"b": "negrita", "strong": "negrita", "i": "cursiva", "em": "cursiva", "u": "subrayado", "s": "tachado",
                "del": "tachado", "strike": "tachado", "sup": "superíndice", "sub": "subíndice", "sc": "versalitas",
                "a": "enlace"}
_STYLE_FORMATS = {"color": "color de letra", "background-color": "resaltado", "font-family": "fuente",
                  "font-size": "tamaño de letra", "font-weight": "negrita", "font-style": "cursiva"}
# Etiquetas que el rich text de Qt dibuja; <a> no: su enlace se confundiría con el n.º que lleva al párrafo
INK = re.compile(r"(?<![\w-])color\s*:")  # color de letra, no el de fondo
_SHOWN_TAGS = {"b", "strong", "i", "em", "u", "s", "del", "strike", "ins", "sup", "sub", "span", "small", "big", "code"}


def _format_names(raw):
    """Nombres de formato de una etiqueta abierta: '<span style="color: #c00000">' -> {"color de letra"}."""
    name = editor._name(raw)
    style = re.search(r'style="([^"]*)"', raw)
    return ({_TAG_FORMATS[name]} if name in _TAG_FORMATS else set()) | {
        _STYLE_FORMATS[p] for p in re.findall(r"([\w-]+)\s*:", style[1] if style else "") if p in _STYLE_FORMATS}


def _char_stacks(text):
    """Etiquetas abiertas sobre cada letra de _shown(text); las filas de tabla, sin formato."""
    out = []
    for n, line in enumerate(text.split("\n")):
        if n:
            out.append(())
        if _cell_tag(line):
            out += [()] * len(_shown(line))
        else:
            for kind, value, stack in editor.parse_inline(convert.split_prefix(line)[1]):
                out += [stack] * (len(value) if kind == "text" else 1)
    return out


def _format_marks(pieces, before, after):
    """Lo que no cambió de texto pero sí de formato (negrita, color, fuente…): (letras de antes, letras de ahora,
    nombres del formato). Sin esto, poner una palabra en negrita salía como un cambio sin nada marcado."""
    a, b = _char_stacks(before), _char_stacks(after)
    old, new, kinds, i, j = set(), set(), set(), 0, 0
    for t, tag in pieces:
        for n in range(len(t)) if not tag else ():
            if i + n < len(a) and j + n < len(b) and set(a[i + n]) != set(b[j + n]):
                old.add(i + n)
                new.add(j + n)
                kinds |= {k for raw in set(a[i + n]) ^ set(b[j + n]) for k in _format_names(raw)} or {"formato"}
        i += len(t) if tag != "new" else 0
        j += len(t) if tag != "old" else 0
    return old, new, kinds


def _frame_table(prefix):
    """Apertura de la caja de un recuadro («<marco carta>…») como la pinta la hoja (Sheet.paint_frames y Look): fondo,
    borde y letra de su tipo o los elegidos; la raya a la izquierda de la nota y las de arriba y abajo de la cita."""
    align = convert.prefix_align(prefix)
    kind, look = convert.box_kind(align), convert.box_border(align)
    palette = theme.frame_colors(QApplication.palette().color(QPalette.ColorRole.Base).lightness() < 128)
    style = dict(palette.get(kind, palette[""]))
    border, chosen = convert.style_border(look), convert.style_colors(look)
    if border in ("simple", "redondeado") and "borde" not in chosen:
        style["border"] = palette[""]["border"]
    style.update({key: chosen[name] for name, key in (("fondo", "bg"), ("borde", "border"), ("texto", "ink"))
                  if chosen.get(name, "none") != "none"})
    line = style.get("border", palette[""]["border"])
    if border:  # el elegido pisa el del tipo; «sin borde», nada
        css = [] if border == "sin-borde" else [f"border: 1px solid {line}"]
    else:
        css = {"carta": [f"border: 1px solid {line}"], "nota": [f"border-left: 4px solid {line}"],
               "cita": [f"border-top: 1px solid {line}", f"border-bottom: 1px solid {line}"],
               "": [f"border: 3px double {line}"]}.get(kind, [])
    ink = style.get("ink") or _contrast_ink(style.get("bg"))
    css += [f"color: {ink}"] * bool(ink) + [f"background-color: {style.get('bg')}"] * bool(style.get("bg"))
    css += {"carta": ["font-family: Georgia, serif", "font-style: italic"], "nota": ["font-size: small"],
            "cita": ["font-family: Georgia, serif", "font-style: italic", "font-size: large"]}.get(kind, [])
    side = editor.side_of(align) or ("center" if kind == "cita" else "")
    css += [f"text-align: {side}"] * bool(side)
    # todo en la celda: dentro de otra tabla, Qt no pinta el fondo de la tabla, y los bordes por lado solo en celdas
    return ('<table width="100%" cellspacing="0" cellpadding="8" style="border-collapse: collapse">'
            f'<tr><td style="{"; ".join(css)}">')


def _change_html(pieces, text, skip, tint, stacks=None, marked=frozenset()):
    """HTML de un lado de «Todos los cambios»: los trozos de word_diff (sin los de skip) con lo cambiado tintado; cada
    línea en su renglón y las filas de tabla en una tabla, celda a celda (antes salía «A | B <tabla>C | D»).
    stacks: etiquetas de cada letra (_char_stacks), para ver la negrita, el color…; marked: letras con otro formato,
    tintadas como lo cambiado."""
    if stacks is not None and len(stacks) != sum(len(t) for t, tag in pieces if tag != skip):
        stacks = None  # no casan: sin formato antes que en la letra equivocada
    runs, pos = [], 0  # [texto, (tag, etiquetas, ¿formato cambiado?)]; None: salto de línea o de celda
    for t, tag in pieces:
        if tag == skip:
            continue
        for ch in t:
            key = (tag, stacks[pos] if stacks else (), pos in marked)
            if ch in "\n\t":
                runs.append([ch, None])
            elif runs and runs[-1][1] == key:
                runs[-1][0] += ch
            else:
                runs.append([ch, key])
            pos += 1
    lines = [[""]]
    for bit, key in runs:
        if key is None:
            if bit == "\n":
                lines.append([""])
            else:
                lines[-1].append("")
            continue
        tag, stack, mark = key
        shown = [raw for raw in stack if editor._name(raw) in _SHOWN_TAGS]
        if any("background-color" in raw for raw in shown) and not any(INK.search(raw) for raw in shown):
            shown.append(f'<span style="color: {theme.HIGHLIGHT_INK}">')  # resaltado con letra oscura, como en la hoja
        bit = "".join(shown) + html.escape(bit) + "".join(f"</{editor._name(raw)}>" for raw in reversed(shown))
        if tag or mark:
            bit = f'<span style="background-color:{tint[tag or ("old" if skip == "new" else "new")]}">{bit}</span>'
        lines[-1][-1] += bit
    out, table, t_meta, box = [], False, {}, None
    for cells, line in zip(lines, text.split("\n")):
        kind = _cell_tag(line)
        prefix = convert.split_prefix(line)[0]
        framed = prefix if not kind and convert.FRAME_PREFIX.fullmatch(prefix) else None
        if box and framed != box:  # acaba el recuadro: otro tipo, o ya no va en uno
            out.append("</td></tr></table>")
            box = None
        opts = convert.table_options(convert.prefix_align(prefix))[1] if kind else []
        if table and kind == "th":  # una cabecera empieza otra tabla
            out.append("</table>")
            table = False
        if kind and not table:
            t_style = next((o for o in opts if o in convert.TABLE_STYLES), "")
            t_colors = convert.table_colors(opts)
            t_w = convert.table_width(opts)
            t_pos = convert.table_pos(opts)
            t_bstyle = {"borde-doble": "double", "borde-punteado": "dotted",
                        "borde-discontinuo": "dashed"}.get(convert.table_border_style(opts), "")
            styled = bool(t_style or t_colors or t_w < 100 or t_bstyle)
            t_meta = {"style": t_style, "colors": t_colors, "bstyle": t_bstyle, "styled": styled}
            if not styled:
                out.append('<table width="100%" cellspacing="0" cellpadding="3" border="1" '
                           'style="border-collapse: collapse; border-color: #888888">')
            else:
                game = t_style == "juego"
                bg = t_colors.get("fondo") or ("#000000" if game else "")
                fg = t_colors.get("texto") or ("#ffffff" if game else _contrast_ink(bg))
                bcol = t_colors.get("borde") or ("#00219b" if game else "#888888")
                bcss = f"border-style: {t_bstyle}; " if t_bstyle else ""
                align_attr = (' align="center"' if t_w < 100 and t_pos == "pos-centro"
                              else ' align="right"' if t_w < 100 and t_pos == "pos-derecha" else "")
                bg_attr = f' bgcolor="{bg}"' if bg else ""
                css = f"border-collapse: collapse; border-color: {bcol}; {bcss}" + (f"color: {fg}; " if fg else "")
                out.append(f'<table width="{t_w}%"{align_attr}{bg_attr} cellspacing="0" cellpadding="3" border="1" '
                           f'style="{css.strip()}">')
        elif table and not kind:
            out.append("</table>")
        table = bool(kind)
        if framed and not box:
            out.append(_frame_table(framed))
            box = framed
        if not kind:
            out.append(f"<div>{'&#9;'.join(cells)}</div>")
            continue
        spans = convert.cell_spans(opts, len(cells))
        bgs = convert.cell_bgs(opts, len(cells))
        aligns = convert.cell_aligns(opts, len(cells))
        row_cells = []
        for c, s, cbg, al in zip(cells, spans, bgs, aligns):
            span_attr = f" colspan='{s}'" if s > 1 else ""
            c_bg = cbg or ("#001248" if kind == "th" and t_meta.get("style") == "juego" and not t_meta.get("colors", {}).get("fondo") else "")
            bg_attr = f' bgcolor="{c_bg}"' if c_bg else ""
            c_css = []
            if al != "i":
                c_css.append(f"text-align: {convert.CELL_ALIGNS[al]}")
            if c_bg and not t_meta.get("colors", {}).get("texto") and (ink := _contrast_ink(c_bg)):
                c_css.append(f"color: {ink}")
            st_attr = f' style="{"; ".join(c_css)}"' if c_css else ""
            row_cells.append(f"<{kind}{span_attr}{bg_attr}{st_attr}>{c}</{kind}>")
        out.append("<tr>" + "".join(row_cells) + "</tr>")
    return "".join(out) + "</table>" * table + "</td></tr></table>" * bool(box)


def _paired(old, new, at):
    """Trozo cambiado con distinto n.º de párrafos: [(antes, ahora, línea)] con cada párrafo de antes frente al de
    ahora que más se le parece, en orden, y lo demás quitado o puesto aparte. Una tabla puesta junto a un párrafo
    cambiado salía dentro del cambio de ese párrafo."""
    def apart(gone, put, line):
        return [("\n".join(gone), "\n".join(put), line)] if gone or put else []
    out, j, gone = [], 0, []
    for line in old:
        scores = [difflib.SequenceMatcher(None, line, now, autojunk=False).ratio() for now in new[j:]]
        best = max(range(len(scores)), key=scores.__getitem__, default=None)
        if best is None or scores[best] < 0.5:
            gone.append(line)
            continue
        k = j + best
        out += apart(gone, new[j:k], at + j)
        out.append((line, new[k], at + k))
        gone, j = [], k + 1
    return out + apart(gone, new[j:], at + j)


def _duration(minutes):
    """«45 min», «1 h 05 min»."""
    minutes = round(minutes)
    return f"{minutes // 60} h {minutes % 60:02d} min" if minutes >= 60 else f"{minutes} min"


class ReviewsMixin:
    """Gestiona avisos, comentarios y cambios del libro."""

    # Mostrar cambios, como el control de cambios de Word con todas las marcas: lo puesto subrayado y lo quitado
    # tachado en su sitio, en la hoja, el código y la hoja web (la pestaña EPUB es como saldrá el libro: sin marcas)
    def change_colors(self):
        """(fondo de lo puesto, fondo de lo quitado) del tema, como GitHub."""
        colors = theme.mark_colors(self.app.dark)
        return colors["added"], colors["removed"]

    def set_show_changes(self, on):
        """Solo se repintan los párrafos cambiados de la hoja a la vista (los de la pantalla primero, por tandas); los
        otros capítulos, al volver a ellos, y el código, al abrirlo. Repintarlo todo congelaba la ventana segundos.
        Se recuerda (Opciones → Editor → «Mostrar cambios al abrir»): al reabrir el editor seguía apagado."""
        if self.app.settings.get("editor_changes", False) != bool(on):
            self.app.settings["editor_changes"] = bool(on)
            self.app.save_settings()
        color, removed = self.change_colors()
        for key, page in self.pages.items():
            if key == self.current:
                page["look"].show_changes(color if on else None, removed, self.changes_in_view())
            else:
                page["look"].changes, page["look"].removed, page["stale"] = color if on else None, removed, True
        if self.code.isVisible():
            self.code.show_changes(color if on else None, removed)
            self.refresh_code_wholes(len(self.code_frame[0]))  # lo quitado entero, también si se enciende ahora
        else:
            self.code.look.changes, self.code.look.removed = color if on else None, removed
        if self.web is not None and self.web.loaded:
            self.web_marks()

    def changes_in_view(self):
        """Párrafos cambiados de la hoja, primero los de la pantalla y los que siguen."""
        top = self.sheet.cursorForPosition(QPoint(0, 0)).blockNumber()
        return sorted(self.sheet.changed_blocks(), key=lambda b: (b.blockNumber() < top, b.blockNumber()))

    def issue_bar(self):
        """Barra del aviso elegido (F8): qué pasa, qué hacer y, si se puede, arreglarlo en la hoja."""
        bar = self.issue_frame = QFrame(objectName="ribbon")
        self.issue_title = _label("", "title")
        self.issue_text = QLabel()
        self.issue_text.setWordWrap(True)
        self.issue_fix = _button("Arreglar", self.fix_issue, "accent")
        # al cerrar la barra se acaba el repaso de solo diálogos: F8 vuelve a todos los avisos
        close = _button("✕", lambda: (bar.hide(), setattr(self, "issue_kinds", None), self.focus_page()))
        close.setToolTip("Cerrar")
        column = QVBoxLayout(bar)
        column.setContentsMargins(10, 6, 10, 6)
        column.addLayout(_row(self.issue_title, 1, self.issue_fix, _button("Siguiente (F8)", self.next_issue), close))
        column.addWidget(self.issue_text)
        bar.hide()
        return bar

    # Marcas de la hoja: cambios y avisos
    def loaded(self):
        """Bloques del libro cargados en la hoja de ahora, en orden."""
        return [k for k, _ in self.pages[self.current]["lines"]] if self.current in self.pages else []

    def block_issues(self, block):
        """Avisos del párrafo si sigue como al abrir el editor (si se cambió, ya no valen)."""
        k = block.blockFormat().property(editor.SOURCE)
        if k is None or k not in self.issues or editor.objects_of(block):
            return []
        original = editor.original_of(block)
        page = self.pages.get(self.current, {})
        # la línea de un paso de deshacer de otra vez (replay_history) no es la del libro: sus avisos no valen
        loaded = page.setdefault("loaded", {line for _, line in page.get("lines", ())}) if page else ()
        if original in loaded and editor.block_lines(block) == [original]:
            return list(self.issues[k])
        # el comentario del revisor sigue con su párrafo aunque se edite (no en el trozo nuevo de un Intro, que hereda
        # su origen): puesto en uno ya editado, no se veía ni contaba
        if block.previous().isValid() and editor.source_of(block.previous()) == k:
            return []
        return [i for i in self.issues[k] if i.kind == "comment"]

    def block_issue(self, block):
        kinds = getattr(self, "issue_kinds", None)  # «Diálogos sospechosos»: F8 solo pasa por esos
        issues = [i for i in self.block_issues(block) if kinds is None or i.kind in kinds]
        return issues[0] if issues else None

    def next_dialog(self):
        """Revisar → «Diálogos sospechosos»: F8 recorre solo los avisos de diálogos hasta cerrar su barra."""
        self.next_of(DIALOG_KINDS)

    def next_of(self, kinds):
        """Avisos ▾ → una pasada temática (diálogos, glosario y nombres, ecos): F8 solo por esos hasta cerrar su barra."""
        self.issue_kinds = kinds
        self.next_issue()

    def next_any_issue(self):
        self.issue_kinds = None
        self.next_issue()

    @staticmethod
    def issue_range(block, issue):
        """(inicio, fin) del problema dentro del párrafo de la hoja, en posiciones de Qt (un emoji ocupa dos); sin
        posición, todo el párrafo."""
        text = block.text()
        size = len(text)
        start, end = issue.span or (0, size)
        start, end = min(start, size), min(end, size)
        start, end = (start, end) if end > start else (0, size)
        return qtk.u16(text, start), qtk.u16(text, end)

    def refresh_marks(self):
        """Marcas de la hoja, como Word: ondulado bajo el trozo exacto de cada aviso, del color de su gravedad,
        resaltado opcional del glosario y barrita en el margen de los párrafos cambiados. Solo se pintan: no se
        guardan ni entran en deshacer."""
        if not shiboken6.isValid(self.sheet) or self.current not in self.pages:
            return
        colors = theme.mark_colors(self.app.dark)
        glossary_pat = (self.glossary_pattern()
                        if getattr(self, "glossary_marks_box", None) and self.glossary_marks_box.isChecked()
                        else None)
        glossary_bg = QColor(colors["glossary"]) if glossary_pat else None
        glossary_marks, selections, changed, issues = [], [], self.sheet.changed_blocks(), 0
        nav = {"Títulos": [], "Avisos": [], "Comentarios": [], "Cambios": [(b, b.text()) for b in changed]}
        block = self.sheet.document().firstBlock()
        while block.isValid():
            if block.blockFormat().property(editor.HEADING):
                nav["Títulos"].append((block, block.text()))
            if glossary_pat is not None:
                text = block.text()
                if text:
                    for m in glossary_pat.finditer(text):
                        selection = QTextEdit.ExtraSelection()
                        selection.format.setBackground(glossary_bg)
                        cursor = QTextCursor(block)
                        cursor.setPosition(block.position() + qtk.u16(text, m.start()))
                        cursor.setPosition(block.position() + qtk.u16(text, m.end()), QTextCursor.MoveMode.KeepAnchor)
                        selection.cursor = cursor
                        glossary_marks.append(selection)
            for issue in self.block_issues(block):
                if issue.kind == "comment":
                    nav["Comentarios"].append((block, issue.problem))
                else:
                    nav["Avisos"].append((block, f"{issue.title}: {block.text()}"))
                start, end = self.issue_range(block, issue)
                selection = QTextEdit.ExtraSelection()
                if issue.kind == "comment":  # como una nota adhesiva: fondo amarillo, no ondulado de error
                    selection.format.setBackground(QColor(colors["comment"]))  # la nota, en el clic derecho
                else:
                    selection.format.setUnderlineStyle(QTextCharFormat.UnderlineStyle.WaveUnderline)
                    selection.format.setUnderlineColor(QColor(colors[issue.level]))
                cursor = QTextCursor(block)
                cursor.setPosition(block.position() + start)
                cursor.setPosition(block.position() + end, QTextCursor.MoveMode.KeepAnchor)
                selection.cursor = cursor
                selections.append(selection)
                issues += 1
            if not isinstance(self.reading, int) and block == self.reading:  # el párrafo que se lee en voz alta, de fondo: sin elegirlo, que teclear no lo borre
                selection = QTextEdit.ExtraSelection()
                selection.format.setBackground(QColor(colors["reading"]))
                selection.cursor = QTextCursor(block)
                selection.cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
                selections.insert(0, selection)
            block = block.next()
        if glossary_marks:
            # Debajo de avisos y comentarios (y sobre la lectura en voz alta) para no tapar subrayados
            at = 1 if selections and not isinstance(self.reading, int) and self.reading is not None else 0
            selections[at:at] = glossary_marks
        self.sheet.setExtraSelections(selections)
        self.sheet.set_bars(changed, colors["changed"])
        self.counts = len(changed), issues
        self.comment_count = len(nav["Comentarios"])
        self.show_counts()
        self.nav_entries = nav
        self.refill_nav()

    def refill_nav(self):
        """El panel de navegación, si está a la vista: con la hoja web, de lo que hay en ella (web_nav)."""
        if self.nav.isHidden():
            return
        if self.web_on:
            self.web_nav()
        else:
            self.fill_nav()

    def show_counts(self):
        """Recuentos de Cambios y Avisos en la cinta y en la primera línea de su menú."""
        changed, issues = getattr(self, "counts", (0, 0))
        self.changes_menu.actions()[0].setText(convert.counted(changed, "párrafo cambiado", "párrafos cambiados"))
        self.issues_menu.actions()[0].setText(convert.counted(issues, "aviso", "avisos") + " en este capítulo")
        self.changes_btn.setText(f"Cambios ({changed})" if changed else "Cambios")
        self.issues_btn.setText(f"Avisos ({issues})" if issues else "Avisos")
        comments = getattr(self, "comment_count", 0)
        self.comments_menu.actions()[0].setText(convert.counted(comments, "comentario", "comentarios")
                                                + " en este capítulo")
        self.comments_btn.setText(f"Comentario ({comments})" if comments else "Comentario")

    def goto_block(self, block):
        cursor = self.sheet.textCursor()
        cursor.setPosition(block.position())
        self.sheet.setTextCursor(cursor)
        self.sheet.ensureCursorVisible()
        if self.web_on:
            self.web.call("goHome", self.web_index(block))

    def next_change(self):
        """F7: el siguiente párrafo cambiado del capítulo (vuelve al principio al acabar)."""
        if self.web_on:
            self.web.call("next", "change", done=lambda found: found or self.tell("Sin más cambios en este capítulo"))
            return
        changed = self.sheet.changed_blocks()
        if not changed:
            self.tell("Sin cambios en este capítulo")
            return
        here = self.sheet.textCursor().block().blockNumber()
        self.goto_block(next((b for b in changed if b.blockNumber() > here), changed[0]))

    def restore_current(self):
        block = self.sheet.textCursor().block()
        if not self.sheet.can_restore(block, self.loaded()):
            self.tell("Este párrafo no tiene cambios, o se partió o unió: usa Deshacer (Ctrl+Z)")
            QApplication.beep()
            return
        self.sheet.restore(block)
        self.tell("Párrafo devuelto a su texto original · Ctrl+Z para deshacer")

    def next_issue(self):
        """F8: el siguiente aviso desde el cursor, también en los capítulos siguientes, con su barra. En la hoja web,
        el siguiente pintado; al acabar el capítulo, sigue en la hoja con el de los siguientes."""
        if self.web_on:
            if getattr(self, "issue_kinds", None) is not None:  # la web no sabe filtrar: se sigue en la hoja
                self.flush_web(lambda: (self.web_done(), self.next_issue()))
                return
            self.web.call("next", "issue", done=lambda found: found or self.flush_web(
                lambda: (self.web_done(), self.next_issue())))
            return
        here = self.sheet.textCursor().block()
        block = here.next()
        while block.isValid():
            if self.block_issue(block):
                return self.show_issue(block)
            block = block.next()
        order = [s[1:3] for s in self.sections]
        row = order.index(self.current) if self.current in order else 0
        kinds = getattr(self, "issue_kinds", None)
        for step in range(1, len(order) + 1):
            start, end = order[(row + step) % len(order)]
            # sin avisos (de los buscados) no se abre: abrir cada capítulo para nada tardaba
            if not any(start <= k < end and (kinds is None or any(i.kind in kinds for i in found))
                       for k, found in self.issues.items()):
                continue
            self.open_section(start, end)
            block = self.sheet.document().firstBlock()
            while block.isValid():
                if self.block_issue(block):
                    return self.show_issue(block)
                block = block.next()
        self.issue_frame.hide()
        self.issue_kinds = None
        done = DONE_MESSAGES.get(kinds, "No quedan avisos sin arreglar")
        if kinds == ECHO_KINDS and not self.app.echoes_var.get():  # sin la opción, el informe no busca ecos
            done += "; los ecos se activan en Opciones"  # corto: entero, «… → «Buscar ecos»» salía cortado
        self.tell(done)

    def goto_issue(self, issue):
        """Va al aviso del informe de calidad: su capítulo, su párrafo y su trozo. Si el párrafo ya se cambió en el
        editor, el aviso ya no vale: solo se va al párrafo."""
        k = issue.block
        bounds = next((s[1:3] for s in self.sections if s[1] <= k < s[2]), None)
        if bounds and bounds != self.current:
            self.open_section(*bounds)
        block = self.sheet.document().firstBlock()
        while block.isValid() and editor.source_of(block) != k:
            block = block.next()
        if not block.isValid():
            return False
        same = next((i for i in self.block_issues(block) if (i.kind, i.span, i.text) == (issue.kind, issue.span, issue.text)),
                    None)
        if same:
            self.show_issue(block, same)
        else:
            self.goto_block(block)
            self.tell("Este párrafo cambió desde el informe: revísalo a mano")
        return True

    def show_issue(self, block, issue=None):
        """El aviso del párrafo (o issue) con su barra y el trozo exacto elegido, como un resultado de Buscar."""
        issue = self.shown_issue = issue or self.block_issue(block)
        start, end = self.issue_range(block, issue)
        cursor = QTextCursor(block)
        cursor.setPosition(block.position() + end)
        cursor.setPosition(block.position() + start, QTextCursor.MoveMode.KeepAnchor)  # el cursor, al principio
        self.sheet.setTextCursor(cursor)
        self.sheet.ensureCursorVisible()
        kinds = self.issue_kinds
        self.hide_bars()
        self.issue_kinds = kinds
        self.issue_title.setText(f"● {issue.level} · {issue.title}")
        # los de texto, no los del subrayado: el naranja de «Revisar» se leía a 3:1
        self.issue_title.setStyleSheet(f"color: {theme.level_colors(self.app.dark)[issue.level]};")
        self.issue_text.setText(f"{issue.problem}\nSolución: {issue.solution}")
        self.issue_fix.setEnabled(issue.edit is not None)
        self.issue_frame.show()
        self.sheet.setFocus()

    def fix_issue(self, issue=None, go_next=True):
        """«Arreglar»: el cambio del aviso, en la hoja (un paso de deshacer); desde la barra, luego el siguiente."""
        issue = issue or self.shown_issue
        if not issue or not issue.edit or not self.sheet.replace_sources(*issue.edit):
            QApplication.beep()
            return
        self.refresh_marks()
        self.tell("Aviso arreglado · Ctrl+Z para deshacer")
        if go_next:
            self.next_issue()

    @staticmethod
    def fix_preview(issue):
        """El texto con el arreglo, alrededor de lo que cambia: «…estoy seguro de que se…»."""
        after = re.sub(r"\s+", " ", convert.TAGS.sub("", issue.edit[2]))
        start = issue.span[0] if issue.span else 0
        left = max(0, after.rfind(" ", 0, max(start - 12, 0)) + 1)
        right = after.find(" ", min(start + 36, len(after)))
        right = len(after) if right < 0 else right
        return ("…" if left else "") + after[left:right].strip() + ("…" if right < len(after) else "")

    def ignore_issue(self, issue):
        """«Ignorar este aviso»: como en el informe de calidad, se recuerda en la revisión. Un comentario se quita."""
        key = _issue_key(issue)
        if issue.kind == "comment":
            self.app.remove_comment(issue)
        elif key not in self.app.ignored:
            self.app.ignored.append(key)
            self.app.update_quality()
        self.drop_issues(issue.block, lambda i: i is issue)
        if self.shown_issue is issue:
            self.issue_frame.hide()
        self.refresh_marks()
        self.tell("Comentario quitado" if issue.kind == "comment" else "Aviso ignorado: no vuelve a salir en este libro")

    def drop_issues(self, k, which):
        """Quita de los avisos del párrafo k los que cumplen which."""
        left = [i for i in self.issues.get(k, []) if not which(i)]
        if left:
            self.issues[k] = left
        else:
            self.issues.pop(k, None)

    def edit_comment(self, block):
        """Clic derecho → «Comentario…»: pone, cambia o (vacío) quita el comentario del párrafo."""
        k = editor.source_of(block)
        # uno nuevo (Intro) hereda el origen del de arriba: su comentario iría al párrafo de arriba
        split = block.previous().isValid() and editor.source_of(block.previous()) == k
        if k is None or split or not editor._is_text(block):  # se preguntaba y luego no se guardaba
            QApplication.beep()
            self.tell("Los comentarios van en párrafos del libro: en uno nuevo, acepta antes los cambios")
            return
        old = next((i for i in self.issues.get(k, []) if i.kind == "comment"), None)
        note = _ask_note(self.win, old.problem if old else "")
        if note is None:
            return
        self.app.set_comment(k, note)
        self.drop_issues(k, lambda i: i.kind == "comment")
        for issue in self.app.comment_issues():
            if issue.block == k:
                self.issues.setdefault(k, []).append(issue)
        self.refresh_marks()
        self.tell("Comentario guardado" if note.strip() else "Comentario quitado")

    def comment_here(self):
        """Revisar → Comentario → «Añadir o editar…»: el comentario del párrafo del cursor."""
        if self.web_on:  # el párrafo del cursor de la web, en la hoja
            self.flush_web(lambda: (self.web_done(), self.comment_here()))
            return
        self.edit_comment(self.sheet.textCursor().block())

    def next_comment(self):
        """F8 solo por los comentarios del revisor hasta cerrar su barra."""
        self.issue_kinds = COMMENT_KINDS
        self.next_issue()

    def clear_comments(self):
        """Quita, tras preguntar, los comentarios del revisor de los párrafos de este capítulo."""
        start, end = self.current or (-1, -1)
        found = [i for k, issues in self.issues.items() if start <= k < end for i in issues if i.kind == "comment"]
        if not found:
            self.tell("No hay comentarios en este capítulo")
            return
        if not messagebox.askyesno("Comentarios", f"¿Quitar {convert.counted(len(found), 'comentario')} de este "
                                   "capítulo? No se puede deshacer.", parent=self.win):
            return
        for issue in found:
            self.app.remove_comment(issue)
            self.drop_issues(issue.block, lambda i, gone=issue: i is gone)
        if getattr(self, "shown_issue", None) in found:
            self.issue_frame.hide()
        self.refresh_marks()
        self.tell(f"{convert.counted(len(found), 'comentario quitado', 'comentarios quitados')}")

    def update_review(self):
        """Botón ✓ de la cinta: marcado si el capítulo de ahora está revisado, con la cuenta («✓ 3/25»)."""
        if not shiboken6.isValid(self.review_btn):
            return
        done, total = self.app.update_reviewed()
        item = str(self.current[0]) if self.current else ""
        short = self.ribbon_level >= 3 or getattr(self, "focused", False)  # en la barra de abajo, solo la marca
        self.review_btn.setText("✓" if short else f"✓ Revisado · {done}/{total}")
        self.review_btn.setToolTip(f"Capítulos revisados: {done} de {total}. Marca este como revisado y pasa al "
                                   "siguiente sin revisar (Ctrl+Intro)")
        self.review_btn.setChecked(bool(item and self.app.tree.exists(item) and self.app.tree.set(item, "ok")))

    def toggle_reviewed(self):
        """Ctrl+Intro: marca el capítulo como revisado (la ✓ de la lista, al momento) y abre el siguiente sin
        revisar; si ya lo estaba, lo desmarca."""
        tree, item = self.app.tree, str(self.current[0])
        if not tree.exists(item) or tree.set(item, "inc") != ON:
            self.tell("Solo los capítulos se marcan como revisados")
            QApplication.beep()
            self.update_review()
            return
        mark = "" if tree.set(item, "ok") else "✓"
        # marcar es dar el capítulo por terminado: un clic o un Ctrl+Intro sin querer no lo hace
        if mark and not messagebox.askyesno(
                "Marcar como revisado", f"¿Diste por terminado «{tree.set(item, 'title')}»?\n\nSe marcará como "
                "revisado (✓ en la lista) y se abrirá el siguiente capítulo sin revisar.", parent=self.win):
            self.update_review()
            return
        tree.set(item, "ok", mark)
        done, total = self.app.update_reviewed()
        row = next((n for n, s in enumerate(self.sections) if s[1:3] == self.current), 0)
        following = next((s for s in self.sections[row + 1:] if tree.exists(str(s[1]))
                          and tree.set(str(s[1]), "inc") == ON and not tree.set(str(s[1]), "ok")), None)
        if mark:  # desmarcar no resta: el trabajo de revisarlo ya se hizo
            _log_work(self.app.work, datetime.now().date().isoformat(), reviewed=1)
        if mark and following:
            self.open_section(*following[1:3])
        self.update_review()
        self.tell(f"Capítulos revisados: {done} de {total}" if mark else "Capítulo sin marcar como revisado")

    def show_stats(self):
        """Cifras del capítulo, de la selección y del libro: palabras, párrafos, minutos y diálogo."""
        def texts(doc):
            found, block = [], doc.firstBlock()
            while block.isValid():
                if editor._is_text(block):
                    found.append(block.text())
                block = block.next()
            return found

        book = []
        for _, start, end, _ in self.sections:
            if (start, end) in self.pages:
                book += texts(self.pages[(start, end)]["doc"])
            else:
                book += [convert._plain(b) for b in self.app.book.blocks[start:end] if b.kind == "p"]
        here, whole = convert.text_stats(texts(self.sheet.document())), convert.text_stats(book)
        selected = self.sheet.textCursor().selectedText().replace(" ", " ")
        number = lambda n: f"{n:,}".replace(",", ".")
        win = Dialog(self.win)
        win.setWindowTitle("Estadísticas")
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        column = QVBoxLayout(win)
        grid = QGridLayout()
        rows = [("", "Este capítulo", "Libro"),
                ("Palabras", number(here["words"]), number(whole["words"])),
                ("Párrafos", number(here["paragraphs"]), number(whole["paragraphs"])),
                ("Minutos de lectura", number(here["minutes"]), number(whole["minutes"])),
                ("Diálogo", f"{here['dialog']} %", f"{whole['dialog']} %"),
                ("Narración", f"{100 - here['dialog']} %" if here["words"] else "0 %",
                 f"{100 - whole['dialog']} %" if whole["words"] else "0 %")]
        for r, row in enumerate(rows):
            for c, text in enumerate(row):
                label = _label(text, "muted" if r == 0 or c == 0 else None)
                if c:
                    label.setAlignment(Qt.AlignmentFlag.AlignRight)
                grid.addWidget(label, r, c)
        grid.setHorizontalSpacing(24)
        column.addLayout(grid)
        # Tu trabajo: lo guardado de días anteriores y esta sesión, aunque aún no se haya aceptado
        work = copy.deepcopy(self.app.work)
        _log_work(work, datetime.now().date().isoformat(), paragraphs=self.changed_count(),
                  minutes=(time.monotonic() - self.opened) / 60)
        mine = QGridLayout()
        for c, text in enumerate(("Tu trabajo", "Tiempo", "Párrafos cambiados", "Capítulos revisados")):
            mine.addWidget(_label(text, "muted"), 0, c)
        for r, (label, minutes, paragraphs, reviewed) in enumerate(_work_summary(
                work, datetime.now().date().isoformat()), 1):
            for c, text in enumerate((label, _duration(minutes), number(round(paragraphs)), number(round(reviewed)))):
                cell = _label(text, "muted" if c == 0 else None)
                if c:
                    cell.setAlignment(Qt.AlignmentFlag.AlignRight)
                mine.addWidget(cell, r, c)
        mine.setHorizontalSpacing(24)
        column.addSpacing(12)
        column.addLayout(mine)
        chapters = sum(1 for s in self.sections if s[0] != FRONT)
        extra = f"{convert.counted(chapters, 'capítulo')} en el libro"
        if selected.strip():
            extra += f" · selección: {convert.counted(convert.word_count(selected), 'palabra')}"
        column.addWidget(_label(extra, "muted"))
        column.addLayout(_row(1, _button("Cerrar", win.close, "primary")))
        win.show()
        self.stats_window = win

    def all_changes(self):
        """[(título, inicio, fin, [(antes, después, línea de la hoja)])] de cada capítulo cambiado: lo escrito sin
        aceptar y lo aceptado antes en esta sesión (editor_history), frente a como estaba al principio."""
        history, found = self.app.editor_history, []
        for title, start, end, _ in self.sections:
            page = self.pages.get((start, end))
            if start < 0 or (page is None and not history):
                continue
            loaded = [line for _, line in (page["lines"] if page else self.section_lines(start, end)[0])]
            now = [line for line in self.sheet.dumped(page["doc"]).split("\n\n") if line.strip()] if page else loaded
            here = "\n\n".join(loaded)
            entry = history_entry(history, here)
            old = [line for line in (entry[2] if entry else here).split("\n\n") if line.strip()]
            diffs = []
            # cómo quedó cada párrafo en cada vuelta (Sheet.trail): cada vuelta a él es otro cambio
            trail = self.sheet.trails.get(page["doc"], {}) if page else {}
            keys, block = [], page["doc"].firstBlock() if trail else None
            for lines in self.sheet.all_lines(page["doc"]) if trail else ():
                keys += [editor.trail_key(block)] * len(lines)
                block = block.next()

            def returns(before, after, line):
                chain = [before]
                for text in (trail.get(keys[line], []) if line < len(keys) else []) + [after]:
                    if text != chain[-1]:
                        chain.append(text)
                return [(a, b, line) for a, b in zip(chain, chain[1:])]
            for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, now, autojunk=False).get_opcodes():
                if op == "replace" and i2 - i1 == j2 - j1:  # párrafos seguidos cambiados: uno a uno
                    diffs += [d for n in range(i2 - i1) for d in returns(old[i1 + n], now[j1 + n], j1 + n)]
                elif op == "replace" and (i2 - i1) * (j2 - j1) <= 400:
                    diffs += [d for b, a, n in _paired(old[i1:i2], now[j1:j2], j1)
                              for d in (returns(b, a, n) if b and a and "\n" not in b + a else [(b, a, n)])]
                elif op != "equal":
                    diffs.append(("\n".join(old[i1:i2]), "\n".join(now[j1:j2]), j1))
            if diffs:
                found.append((title, start, end, diffs))
        return found

    def show_all_changes(self, flushed=False):
        """Revisar → Cambios → «Ver todos los cambios»: cada párrafo cambiado del libro, antes y ahora lado a lado
        como GitHub, por capítulos; su número lleva la hoja a él. La ventana se queda abierta mientras se revisa."""
        if self.web_on and not flushed:
            self.flush_web(lambda: self.show_all_changes(True))
            return
        found = self.all_changes()
        if not found:
            self.tell("Sin cambios en el libro desde que se abrió")
            return
        colors = theme.mark_colors(self.app.dark)
        base = QApplication.palette().color(QPalette.ColorRole.Base)

        def solid(key):  # el rich text de Qt no mezcla la transparencia: el color ya mezclado con el fondo
            c = QColor(colors[key])
            k = c.alphaF()
            return QColor(*(round(getattr(c, n)() * k + getattr(base, n)() * (1 - k))
                            for n in ("red", "green", "blue"))).name()
        tint = {"old": solid("removed"), "new": solid("added")}

        def side(text, tag, line):
            return (f'<td width="4%" align="right" bgcolor="{line}">{tag}</td>'
                    f'<td width="46%" bgcolor="{line}">{text}</td>')
        parts, count = [], 0
        for title, start, end, diffs in found:
            parts.append(f"<h3>{html.escape(title)} <span style='font-weight:normal'>· "
                         f"{convert.counted(len(diffs), 'cambio')}</span></h3>"
                         '<table width="100%" cellspacing="0" cellpadding="4">')
            for before, after, line in diffs:
                count += 1
                old, new = _diff_sides(before, after, tint)
                go = f'<a href="{start}-{end}-{line}">{line + 1}</a>'  # el n.º del párrafo, como GitHub: lleva a él
                parts.append("<tr>" + (side(old, "−", solid("removed_line")) if before else side("", "", base.name()))
                             + (side(new, go, solid("added_line")) if after else side("", go, base.name())) + "</tr>"
                             '<tr><td colspan="4" style="font-size:2px">&nbsp;</td></tr>')
            parts.append("</table>")
        if getattr(self, "changes_window", None) is not None and shiboken6.isValid(self.changes_window):
            self.changes_window.close()
        win = Dialog(self.win)
        win.setWindowTitle("Todos los cambios")
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        column = QVBoxLayout(win)
        column.addWidget(_label(f"{convert.counted(count, 'cambio')} en {convert.counted(len(found), 'capítulo')}: "
                                "antes a la izquierda y ahora a la derecha, como GitHub (lo quitado en rojo y lo "
                                "puesto en verde), también lo aceptado antes; el número lleva al párrafo", "muted"))
        view = QTextBrowser()
        view.setOpenLinks(False)
        view.setHtml("".join(parts))
        view.anchorClicked.connect(lambda url: self.goto_change(*map(int, url.toString().split("-"))))
        column.addWidget(view, 1)
        column.addLayout(_row(1, _button("Cerrar", win.close, "primary")))
        win.resize(900, 560)
        win.show()
        self.changes_window = win

    def goto_change(self, start, end, line):
        """«Ir» de «Todos los cambios»: el capítulo y el párrafo n.º line de su hoja."""
        if self.web_on:
            self.flush_web(lambda: (self.web_done(), self.goto_change(start, end, line)))
            return
        if (start, end) != self.current:
            self.open_section(start, end)
        self.sheet.setTextCursor(QTextCursor(self.web_block(line)))
        self.sheet.ensureCursorVisible()
        self.win.activateWindow()
        self.sheet.setFocus()

    def mark_menu(self, pos):
        """Menú de lo que hay en pos: sugerencias de la palabra subrayada (o ignorarla, añadirla al diccionario),
        cada aviso subrayado ahí con su explicación, arreglo e ignorar, volver al original y deshacer, cortar,
        copiar, pegar."""
        sheet, doc = self.sheet, self.sheet.document()
        here = sheet.cursorForPosition(pos)
        word_cursor = QTextCursor(here)
        word_cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        word = word_cursor.selectedText()
        menu = QMenu(sheet)
        self.context_word, self.context_cursor, self.context_wait = word, word_cursor, None
        if word and word in self.unknown - self.ignored_words:
            suggestions = self.suggestions.get(word)
            if suggestions is None:
                self.request_suggestions(first=word)
            for suggestion in suggestions or ():
                action = menu.addAction(suggestion, lambda s=suggestion: self.replace_word(word_cursor, s))
                font = action.font()
                font.setBold(True)
                action.setFont(font)
            if not suggestions:
                wait = menu.addAction("Buscando sugerencias…" if suggestions is None else "Sin sugerencias")
                wait.setEnabled(False)
                self.context_wait = wait if suggestions is None else None
            menu.addAction("Ignorar", lambda: self.ignore_word(word))
            menu.addAction("Añadir al diccionario de la serie", lambda: self.add_word(word))
            menu.addSeparator()
        note = sheet.note_at(here.position())
        if note:  # una nota: editarla o quitarla sin tocar «[Nota: …]» a mano
            menu.addAction("Editar nota…", lambda: self.note_dialog(note))
            menu.addAction("Quitar nota", lambda: self.on_sheet(lambda: self.sheet.set_note("", note[:2])))
            menu.addSeparator()
        ruby = sheet.ruby_at(here.position())
        if ruby:  # furigana: cambiar su lectura o quitarlo dejando el texto base
            at = here.position()
            menu.addAction("Editar furigana…", lambda: self.add_ruby(at))
            menu.addAction("Quitar furigana", lambda: self.on_sheet(lambda: self.sheet.set_ruby(at, "")))
            menu.addSeparator()
        self.table_menu(menu, here)
        self.frame_menu(menu, here)
        block = here.block()
        for name in editor.objects_of(block):
            if name.startswith("Ilustración "):
                self.picture_menu(menu, int(name.split()[1]))
        offset = here.position() - block.position()
        colors = theme.level_colors(self.app.dark)  # de texto: el naranja del subrayado se leía a 3:1
        for issue in self.block_issues(block):
            start, end = self.issue_range(block, issue)
            if not start <= offset <= end:  # como Word: lo subrayado donde se pulsa
                continue
            title = QLabel(f"● {issue.level} · {issue.title}")
            title.setStyleSheet(f"color: {colors[issue.level]}; font-weight: bold; padding: 6px 12px 2px 12px;")
            explain = QLabel(issue.problem)
            explain.setWordWrap(True)
            explain.setMaximumWidth(380)
            explain.setStyleSheet("padding: 0 12px 6px 12px;")
            for label in (title, explain):
                action = QWidgetAction(menu)
                action.setDefaultWidget(label)
                menu.addAction(action)
            if issue.edit:
                change = self.fix_preview(issue)
                menu.addAction(f"Arreglar: «{change}»" if issue.edit[2] else "Arreglar: quitar este párrafo",
                               lambda i=issue: self.fix_issue(i, go_next=False))
            menu.addAction("Quitar comentario" if issue.kind == "comment" else "Ignorar este aviso",
                           lambda i=issue: self.ignore_issue(i))
            menu.addAction("Aviso siguiente\tF8", self.next_issue)
            menu.addSeparator()
        k = editor.source_of(block)  # solo párrafos de texto del libro: un subtítulo («Parte 1») no lleva comentario
        if k is not None and editor._is_text(block) and self.app.book.blocks[k].kind == "p":
            has = any(i.kind == "comment" for i in self.block_issues(block))
            menu.addAction("Cambiar comentario…" if has else "Comentario…", lambda: self.edit_comment(block))
        if not note and not editor.objects_of(block):  # nota nueva donde se hizo clic, escrita en un cuadro
            menu.addAction("Insertar nota aquí…", lambda: (sheet.textCursor().hasSelection() or sheet.setTextCursor(here),
                                                         self.note_dialog()))
        if sheet.can_restore(block, self.loaded()):
            menu.addAction("Volver al original", lambda: (sheet.setTextCursor(QTextCursor(block)), self.restore_current()))
        # Sinónimos de una palabra bien escrita, tras los avisos: como en Word, lo que hay que arreglar va primero
        if word and word.isalpha() and word not in self.unknown - self.ignored_words and self.app.spanish():
            found = editor.synonyms(word)
            if found:
                sub = menu.addMenu(editor.synonyms_title(word))  # «Sinónimos de «correr»»: verbo conjugado
                for synonym in found:
                    shown = editor.match_case(word, synonym)
                    sub.addAction(shown, lambda s=shown: self.replace_word(word_cursor, s))
        current = sheet.textCursor()
        selected = (current.selectedText()
                    if current.hasSelection() and current.selectionStart() <= here.position() <= current.selectionEnd()
                    else "")
        target = self._glossary_target(selected, word)
        if target:
            menu.addAction("Añadir al glosario de la serie", lambda t=target: self.add_to_glossary(t))
            menu.addAction("Ver todas las apariciones en el libro", lambda t=target: self.find_all_in_book(t))
        self.assistant_menu(menu, block)
        if menu.actions() and not menu.actions()[-1].isSeparator():
            menu.addSeparator()
        selection = sheet.textCursor().hasSelection()
        for item in (("Deshacer", sheet.undo, doc.isUndoAvailable()), ("Rehacer", sheet.redo, doc.isRedoAvailable()),
                     None, ("Cortar", sheet.cut, selection), ("Copiar", sheet.copy, selection),
                     ("Pegar", sheet.paste, sheet.canPaste()),
                     ("Pegar sin formato\tCtrl+Alt+V", sheet.paste_plain, bool(QApplication.clipboard().text().strip())),
                     None, ("Seleccionar todo", sheet.selectAll, True)):
            if item is None:
                menu.addSeparator()
            else:
                menu.addAction(item[0], item[1]).setEnabled(item[2])
        return menu


    def table_menu(self, menu, here, web_selected=None):
        """Lo de la tabla de here en el clic derecho: «Editar tabla…», «Quitar tabla» y el submenú «Tabla». Desde
        la hoja web (web_selected: lo elegido allí) actúa en la tabla del cursor de la web, que on_sheet trae."""
        sheet, web = self.sheet, web_selected is not None
        tbl = sheet.table_at(here.block())
        if tbl:  # tabla de la hoja: edición visual, quitar entera y submenú estructural/estilo
            def run_table(fn):
                def step():
                    cur = self.sheet.textCursor()
                    if not self.web_on and not (cur.hasSelection()
                                                and cur.selectionStart() <= here.position() <= cur.selectionEnd()):
                        self.sheet.setTextCursor(here)
                    fn()
                    self.update_tools()
                self.on_sheet(step)

            menu.addAction("Editar tabla…", lambda t=None if web else tbl: self.table_dialog(t))
            menu.addAction("Quitar tabla", lambda r=None if web else tbl[:2]: self.on_sheet(
                lambda: (self.sheet.delete_table(r), self.update_tools())))
            sub = menu.addMenu("Tabla")
            sub.addAction("Insertar fila arriba", lambda: run_table(lambda: self.sheet.insert_row(True)))
            sub.addAction("Insertar fila abajo", lambda: run_table(lambda: self.sheet.insert_row(False)))
            sub.addAction("Eliminar fila", lambda: run_table(self.sheet.delete_row))
            sub.addSeparator()
            sub.addAction("Insertar columna a la izquierda", lambda: run_table(lambda: self.sheet.insert_column(True)))
            sub.addAction("Insertar columna a la derecha", lambda: run_table(lambda: self.sheet.insert_column(False)))
            sub.addAction("Eliminar columna", lambda: run_table(self.sheet.delete_column))
            sub.addSeparator()
            merge = sub.addAction("Unir celdas", lambda: self.on_sheet(
                lambda: (self.sheet.merge_cells(), self.update_tools())))
            merge.setEnabled(bool(web_selected) if web else sheet.merge_span() is not None)
            merge.setToolTip("Elige dos o más celdas seguidas: a lo ancho, a lo alto o un rectángulo")
            table = editor.table_of(here.block())  # en la web no se sabe la celda: cualquiera unida
            cells = ([table.cellAt(r, c) for r in range(table.rows()) for c in range(table.columns())] if web
                     else [table.cellAt(here)])
            split = sub.addAction("Separar celdas", lambda: run_table(self.sheet.split_cell))
            split.setEnabled(any(c.columnSpan() > 1 or c.rowSpan() > 1 for c in cells))
            sub.addSeparator()
            inside = sub.addMenu("Alinear en la celda")
            for label, code in (("Arriba", "a"), ("En medio", "m"), ("Abajo", "b")):
                inside.addAction(label, lambda c=code: run_table(lambda: self.sheet.valign_cells(c)))
            inside.addSeparator()
            inside.addAction("Centrado en medio (horizontal y vertical)",
                             lambda: run_table(self.sheet.center_cells))
            sub.addSeparator()
            head_act = sub.addAction("Primera fila de cabecera", lambda: run_table(self.sheet.toggle_head))
            head_act.setCheckable(True)
            head_act.setChecked(tbl[3])
            borders_menu = sub.addMenu("Bordes")
            for name in convert.BORDER_PRESETS:
                borders_menu.addAction(name, lambda n=name: run_table(lambda: self.sheet.quick_borders(n)))
            style_menu = sub.addMenu("Estilo")
            style_group = QActionGroup(style_menu)
            style_group.setExclusive(True)
            cur_style = next((o for o in tbl[4] if o in convert.TABLE_STYLES), "")
            for code, label in (("", "Normal"), *convert.TABLE_STYLES.items()):
                act = style_menu.addAction(label, lambda s=code: run_table(lambda: self.sheet.set_table_style(s)))
                act.setCheckable(True)
                act.setChecked(cur_style == code)
                style_group.addAction(act)
            sub.addSeparator()
            sub.addAction("Convertir a recuadro", lambda: run_table(self.sheet.table_to_frame))
            menu.addSeparator()
