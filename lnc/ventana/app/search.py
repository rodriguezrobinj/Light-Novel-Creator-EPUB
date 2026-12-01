"""Busca texto y presenta las coincidencias en la ventana."""

import html
import re
from PySide6.QtCore import QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics
from PySide6.QtWidgets import QApplication, QStyle, QStyleOptionViewItem, QStyledItemDelegate
from lnc.motor import convert


class _FindHits(QStyledItemDelegate):
    """Fila de resultados de búsqueda: resalta el término buscado con fondo sel y seminegrita en los dos temas,
    manteniendo el texto plano del ítem y el recorte con «…» a la derecha."""

    def __init__(self, view, colors):
        super().__init__(view)
        self.colors = colors  # () -> theme.colors(dark)
        self.term = ""

    def runs(self, text, term=None):
        """Parte text en [(trozo, coincide)] sin tocar «pág. N · » ni perder caracteres."""
        needle = self.term if term is None else term
        if not needle:
            return [(text, False)]
        prefix, sep, body = text.partition(" · ")
        head = [(prefix + sep, False)] if sep else []
        target = body if sep else text
        out, pos = [], 0
        for m in re.finditer(re.escape(needle), target, re.IGNORECASE):
            if m.start() > pos:
                out.append((target[pos:m.start()], False))
            out.append((m.group(0), True))
            pos = m.end()
        if pos < len(target):
            out.append((target[pos:], False))
        return head + out

    def fit_runs(self, runs, fm_norm, fm_hit, width):
        """Recorta la lista de tramos al ancho disponible terminando con «…» a la derecha."""
        total = sum((fm_hit if hit else fm_norm).horizontalAdvance(piece) for piece, hit in runs)
        if total <= width:
            return runs
        shown, used = [], 0
        for piece, hit in runs:
            fm = fm_hit if hit else fm_norm
            w = fm.horizontalAdvance(piece)
            if used + w <= width:
                shown.append((piece, hit))
                used += w
                continue
            rem = max(0, width - used)
            cut = fm.elidedText(piece, Qt.TextElideMode.ElideRight, rem)
            if cut:
                shown.append((cut, hit))
            elif shown:
                prev_text, prev_hit = shown[-1]
                shown[-1] = (prev_text.rstrip() + "…", prev_hit)
            break
        return shown

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        style = opt.widget.style() if opt.widget else QApplication.style()
        rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget)
        if not rect.isValid() or rect.width() <= 0:
            rect = opt.rect.adjusted(4, 0, -4, 0)
        opt.text = ""
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        tones = self.colors()
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        normal_font = QFont(opt.font)
        hit_font = QFont(opt.font)
        hit_font.setWeight(QFont.Weight.DemiBold)
        fm_norm, fm_hit = QFontMetrics(normal_font), QFontMetrics(hit_font)
        pieces = self.fit_runs(self.runs(text), fm_norm, fm_hit, rect.width())
        painter.save()
        painter.setClipRect(rect)
        x = rect.left()
        ink = QColor(tones["acc_ink"] if selected else tones["ink"])
        bg = QColor(tones["sel"])
        for piece, hit in pieces:
            fm = fm_hit if hit else fm_norm
            w = fm.horizontalAdvance(piece)
            if hit and not selected:  # sobre la fila elegida (acc), basta la seminegrita para no bajar contraste
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(bg)
                painter.drawRoundedRect(QRectF(x - 1, rect.top() + 1, w + 2, rect.height() - 2), 3, 3)
            painter.setFont(hit_font if hit else normal_font)
            painter.setPen(ink)
            painter.drawText(QRect(x, rect.top(), w + 2, rect.height()),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, piece)
            x += w
        painter.restore()


def _plain_fast(block):
    """Texto sin HTML de un bloque; evita regex y unescape cuando no hay etiquetas ni entidades."""
    text = block.html
    return text if "<" not in text and "&" not in text else convert._plain(block)


class SearchMixin:
    """Recorre las coincidencias y permite reemplazarlas."""

    def show_found(self, page, term):
        """Tras buscar: la página del PDF con el resultado y, en la sección, la página del EPUB que lo tiene."""
        self.find_target = None
        self.pdf_page, self.highlight = page - 1, None
        self.draw_pdf()
        try:
            epub, pages = self.preview_epub()
            self.epub_page = next((n for n in range(pages) if self.epub_load(n).search_for(term)), 0)
        except Exception:
            pass  # sin vista previa del EPUB: se queda en su primera página
        self.draw_epub()

    def replace_found(self, every=False):
        """Cambia lo buscado por «Reemplazar por» en el párrafo del resultado elegido o en todos los párrafos.
        Solo palabras completas, como las reglas: «Tino» no cambia dentro de «destino»."""
        term, new, row = self.find_entry.text().strip(), self.replace_entry.text().strip(), self.find_results.currentRow()
        if not self.book or len(term) < 2 or not (every or 0 <= row < len(self.matches)):
            return
        edits = convert.replace_text(self.book, term, new, word=True,
                                     blocks=None if every else [self.matches[row][0]])
        if not edits:
            self.status.setText("Nada que reemplazar: solo se cambian palabras completas de los párrafos; "
                                "los títulos, en la lista (F2)")
            return
        self.apply_fixes(edits, f"{convert.counted(len(edits), 'párrafo cambiado', 'párrafos cambiados')} · Ctrl+Z para deshacer")
        self.search_book()

    def find(self, _=None):
        """Ctrl+F: barra de búsqueda sobre la lista; al elegir un resultado, las vistas previas van a él."""
        if not self.book:
            return
        self.find_bar.show()
        self.find_entry.setFocus()
        self.find_entry.selectAll()

    def show_match(self, k, page, term):
        """Selecciona el título de la sección donde está el bloque k y lleva las vistas previas al texto."""
        item = next((str(j) for j in range(k, -1, -1) if self.tree.exists(str(j)) and self.is_title(str(j))), None)
        self.find_target = (page, term)
        if item is None:
            self.show_found(page, term)
        elif self.tree.selection() == (item,):
            self.update_preview()
        else:  # al cambiar la selección, Tk llama a update_preview, que aplica find_target
            self.tree.selection_set(item)
            self.tree.see(item)

    def search_book(self):
        term = self.find_entry.text().strip()
        self.find_results.clear()
        self.matches = []
        if len(term) < 2:
            self.find_hits.term = ""
            self.find_count.setText("Escribe al menos dos letras")
            self.find_results.hide()
            return
        self.find_hits.term = term
        total = 0  # párrafos con el término: se cuentan todos aunque la lista enseñe solo los 500 primeros
        for k, block in enumerate(self.book.blocks):
            if block.kind not in ("p", "heading"):
                continue
            plain = html.unescape(convert.TAGS.sub("", block.html))
            pos = plain.lower().find(term.lower())
            if pos < 0:
                continue
            total += 1
            if len(self.matches) < 500:
                self.matches.append((k, block.page, term))
                self.find_results.addItem(f"pág. {block.page} · {_snippet(plain, pos, len(term))}")
        self.find_count.setText(convert.counted(total, "párrafo") + (" · se ven los 500 primeros" if total > 500 else ""))
        self.find_results.setVisible(bool(self.matches))

    def pick_found(self, row):
        if 0 <= row < len(self.matches):
            self.show_match(*self.matches[row])

    def close_find(self):
        self.find_bar.hide()
        self.find_results.hide()
        self.tree.setFocus()


def _snippet(plain, pos, size, before=40, after=60):
    """El trozo de plain alrededor de lo encontrado, cortado entre palabras: «…r de los cazadores» no se leía."""
    a, b = max(0, pos - before), min(len(plain), pos + size + after)
    if a > 0 and " " in plain[a:pos]:
        a = plain.index(" ", a) + 1
    if b < len(plain) and " " in plain[pos + size:b]:
        b = plain.rindex(" ", pos + size, b)
    return ("…" if a > 0 else "") + plain[a:b] + ("…" if b < len(plain) else "")
