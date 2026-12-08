"""Convierte las tablas del portapapeles en filas de la hoja."""

import re
from html import escape
from html.parser import HTMLParser

from PySide6.QtGui import QTextDocument

from lnc.motor import convert

from .document import block_lines
from .sheet_tables import cell_text, row_line, table_of

_ATTR = re.compile(r"""([^\s=/>]+)(?:\s*=\s*(?:"[^"]*"|'[^']*'|[^\s>]+))?""")


class _TableHeaders(HTMLParser):
    """Marca las cabeceras y traduce los altos hasta el fin del grupo para que Qt los importe."""

    def __init__(self, html):
        super().__init__(convert_charrefs=False)
        self.html = html
        self.line_starts = [0] + [match.end() for match in re.finditer("\n", html)]
        self.edits = []
        self.tables = []

    def source_position(self):
        line, column = self.getpos()
        return self.line_starts[line - 1] + column

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            self.tables.append(dict(in_head=False, first=True, row=None, cells=[], th_tags=[], group_rows=0,
                                    to_group_end=[]))
        elif self.tables:
            table = self.tables[-1]
            if tag in ("thead", "tbody", "tfoot", "tr"):
                self.finish_row(table)
                if tag == "tr":
                    table["group_rows"] += 1
                    if table["first"]:
                        table["row"] = self.source_position()
                else:
                    self.finish_group(table)
                    table["in_head"] = tag == "thead"
                if tag == "thead":
                    start = self.source_position() + 1
                    self.edits.append((start, start + len(tag), "tbody"))
            elif tag in ("th", "td"):
                if table["row"] is not None:
                    table["cells"].append(tag)
                    if tag == "th":
                        start = self.source_position() + 1
                        table["th_tags"].append((start, start + 2, "td"))
                height = dict(attrs).get("rowspan")
                if height and re.fullmatch(r"\s*0+\s*", height):
                    at = self.source_position()
                    attr = next((m for m in _ATTR.finditer(self.get_starttag_text()) if m[1].lower() == "rowspan"), None)
                    if attr is not None:
                        table["to_group_end"].append((at + attr.start(), at + attr.end(), table["group_rows"]))

    def handle_endtag(self, tag):
        if not self.tables:
            return
        table = self.tables[-1]
        if tag == "th" and table["row"] is not None:
            start = self.source_position()
            end = self.html.index(">", start) + 1
            table["th_tags"].append((start, end, "</td>"))
        if tag in ("tr", "thead", "tbody", "tfoot", "table"):
            self.finish_row(table)
        if tag in ("thead", "tbody", "tfoot", "table"):
            self.finish_group(table)
        if tag == "thead":
            table["in_head"] = False
            start = self.source_position()
            end = self.html.index(">", start) + 1
            self.edits.append((start, end, "</tbody>"))
        elif tag == "table":
            self.tables.pop()

    def finish_row(self, table):
        start = table["row"]
        if start is None:
            return
        cells = table["cells"]
        if table["in_head"] or (cells and all(tag == "th" for tag in cells)):
            end = self.source_position()
            if self.html[end:end + 4].lower() == "</tr":
                end = self.html.index(">", end) + 1
            self.edits.extend(((start, start, "<thead>"), (end, end, "</thead>")))
            # El estilo implícito de th no debe convertirse en formato explícito del editor.
            self.edits.extend(table["th_tags"])
        table["row"], table["first"] = None, False

    def finish_group(self, table):
        for start, end, row in table["to_group_end"]:
            height = max(1, table["group_rows"] - row + 1)
            self.edits.append((start, end, f'rowspan="{height}"'))
        table["group_rows"] = 0
        table["to_group_end"].clear()

    def marked_html(self):
        self.feed(self.html)
        self.close()
        for table in self.tables:
            self.finish_row(table)
            self.finish_group(table)
        parts, previous = [], 0
        for start, end, replacement in sorted(self.edits):
            parts.extend((self.html[previous:start], replacement))
            previous = end
        return "".join(parts) + self.html[previous:]


def html_paste_lines(html):
    """Lee el HTML de Qt y conserva las tablas y los párrafos que las rodean."""
    document = QTextDocument()
    document.setHtml(_TableHeaders(html).marked_html())
    lines, block = [], document.firstBlock()
    while block.isValid():
        table = table_of(block)
        if table is None:
            lines.extend(line for line in block_lines(block) if line.strip())
            block = block.next()
        else:
            if lines and convert.TABLE_PREFIX.match(lines[-1]):
                lines.append("")  # dos tablas contiguas deben volver a ser dos tablas
            head = table.format().headerRowCount() > 0
            lines.extend(row_line(table, row, head=head) for row in range(table.rows()))
            block = table.lastCursorPosition().block().next()
    return lines


def tsv_paste_lines(text):
    """Solo reconoce TSV si todas sus líneas tienen separador de celdas."""
    rows = [line for line in re.split(r"\r\n?|\n", text) if line.strip() or "\t" in line]
    if any("\t" not in row for row in rows):
        return []
    prefix = convert.align_prefix(convert.table_align())
    return [prefix + " | ".join(cell_text(escape(cell.strip(), quote=False)) for cell in row.split("\t"))
            for row in rows]
