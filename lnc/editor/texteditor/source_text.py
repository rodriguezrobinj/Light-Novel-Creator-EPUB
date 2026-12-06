"""Pestaña «Texto original» del panel lateral: muestra el original guardado de cada párrafo del capítulo."""

import html

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QFont, QTextBlockFormat, QTextCharFormat, QTextCursor, QTextFormat
from PySide6.QtWidgets import QApplication, QMenu, QTextEdit

from lnc.editor import editor
from lnc.motor import convert, translate
from lnc.qt import theme
from lnc.ventana.translation import storage as translation_storage

NO_SOURCE = "(sin original guardado)"


def _normalize_tr_text(text):
    """Texto sin iconos ni etiquetas y con espacios colapsados, para emparejar traducciones con su original."""
    if not text:
        return ""
    text = convert.ICON_TAG.sub("", text)
    text = translate.ICON_MARK.sub("", text)
    text = convert.TAGS.sub("", text)
    return " ".join(html.unescape(text).split())


def _loose_tr_text(text):
    """Solo letras y dígitos en minúscula: conserva el vínculo tras corregir tipografía (…, comillas, rayas)."""
    norm = _normalize_tr_text(text)
    return "".join(c for c in norm.lower() if c.isalnum()) if norm else ""


def _block_plain_text(block):
    """Texto visible del párrafo de la hoja, quitando marcas de objeto (￼) y caracteres vacíos de <hr/>."""
    return block.text().replace("\ufffc", "").replace(editor.VOID_CHAR, "").strip()


def _is_source_block(block):
    """¿El párrafo de la hoja lleva texto propio que mostrar en «Texto original»? Salta separadores, <hr/> e
    ilustraciones solas; si un bloque mezcla texto e ilustración, usa su texto."""
    if block.blockFormat().hasProperty(QTextFormat.Property.BlockTrailingHorizontalRulerWidth):
        return False
    bare = _block_plain_text(block)
    return bool(bare) and not convert.SCENE_BREAK.fullmatch(bare) and not convert.RULE_LINE.fullmatch(bare)


class _SourceTextView(QTextEdit):
    """Vista de solo lectura del texto original: clic sin arrastrar salta al párrafo en la hoja; seleccionar y
    copiar funcionan como en cualquier cuadro de texto."""

    def __init__(self, on_click, on_menu, on_wheel=None, parent=None):
        super().__init__(parent)
        self.setObjectName("sourceText")
        self.setReadOnly(True)
        self.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self._on_click = on_click
        self._on_menu = on_menu
        self._on_wheel = on_wheel
        self._press_pos = None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._press_pos = event.position().toPoint()
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        super().mouseReleaseEvent(event)
        if event.button() == Qt.MouseButton.LeftButton and self._press_pos is not None:
            pos = event.position().toPoint()
            moved = (pos - self._press_pos).manhattanLength()
            self._press_pos = None
            if moved <= QApplication.startDragDistance() and not self.textCursor().hasSelection():
                layout = self.document().documentLayout()
                if pos.y() + self.verticalScrollBar().value() <= layout.documentSize().height():
                    self._on_click(self.cursorForPosition(pos).blockNumber())

    def contextMenuEvent(self, event):
        self._on_menu(event.pos()).popup(event.globalPos())

    def wheelEvent(self, event):
        if self._on_wheel and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._on_wheel(25 if event.angleDelta().y() > 0 else -25)
            event.accept()
            return
        super().wheelEvent(event)


class SourceTextMixin:
    """Sincroniza la pestaña «Texto original» con el cursor de la hoja y los originales guardados del libro."""

    def text_tab_shown(self):
        """¿Está abierta la pestaña «Texto original» del panel lateral?"""
        return (self.text_tab is not None and shiboken6.isValid(self.side_tabs)
                and self.side_tabs.currentIndex() == self.text_tab)

    def source_text_stamp(self):
        """Identifica el archivo que determina si existe la pestaña de texto original."""
        if not self.app.pdf:
            return None
        file_path = translation_storage.path(self.app.pdf)
        try:
            st = file_path.stat()
        except OSError:
            return None
        return str(file_path), st.st_mtime_ns, st.st_size

    def load_source_texts(self):
        """Lee los originales guardados del archivo de traducción del libro si cambió de fecha (mtime)."""
        stamp = self.source_text_stamp()
        if stamp is None:
            self.source_mtime, self.source_done, self.source_by_tr, self.source_by_loose = None, {}, {}, {}
            return False
        if stamp == self.source_mtime:
            return bool(self.source_by_tr or any(v.get("source") for v in self.source_done.values()))
        done = translation_storage.read(self.app.pdf)["done"]
        by_tr, by_loose = {}, {}
        for entry in done.values():
            src = _normalize_tr_text(entry.get("source", ""))
            if not src:
                continue
            norm = _normalize_tr_text(entry.get("text", ""))
            if norm:
                items = by_tr.setdefault(norm, [])
                if src not in items:
                    items.append(src)
            loose = _loose_tr_text(entry.get("text", ""))
            if loose:
                items = by_loose.setdefault(loose, [])
                if src not in items:
                    items.append(src)
        self.source_mtime, self.source_done, self.source_by_tr, self.source_by_loose = stamp, done, by_tr, by_loose
        return any(v.get("source") for v in done.values())

    def _block_source_id(self, block):
        """Índice del bloque de texto del libro asociado a block, ignorando objetos (ilustraciones) incrustados."""
        blocks = self.app.book.blocks
        prop = block.blockFormat().property(editor.SOURCE)
        k = int(prop) if prop is not None else None
        if k is not None and 0 <= k < len(blocks) and blocks[k].kind in ("p", "heading"):
            return k
        k = editor.source_of(block)
        if k is not None and 0 <= k < len(blocks) and blocks[k].kind in ("p", "heading"):
            return k
        return None

    def _candidates_for(self, block):
        """Textos candidatos del párrafo (bloque del libro y texto actual de la hoja) para buscar su original."""
        blocks = self.app.book.blocks
        candidates = []
        k = self._block_source_id(block)
        if k is not None:
            b = blocks[k]
            _, text = translate._split(convert._line(b, k), b.kind)
            candidates.append(text)
        text_lines = [line for line in editor.block_lines(block)
                      if line.strip() and not convert.TOKEN.fullmatch(line.strip())
                      and not convert.PICTURE.fullmatch(line.strip())
                      and not convert.RULE_LINE.fullmatch(line.strip())]
        if text_lines:
            sheet_text = " ".join(convert.split_prefix(line)[1] for line in text_lines).strip()
            if sheet_text and sheet_text not in candidates:
                candidates.append(sheet_text)
        return candidates

    def _match_texts(self, candidates):
        """Busca el original en orden: clave directa, traducción exacta normalizada y clave suelta (solo letras y
        dígitos). Devuelve (clave_de_agrupación, [originales]) o None."""
        for text in candidates:
            entry = self.source_done.get(translate.key(translate._hide_icons(text)))
            if entry and entry.get("source"):
                src = _normalize_tr_text(entry["source"])
                if src:
                    return ("direct", src), [src]
            norm = _normalize_tr_text(text)
            if norm and norm in self.source_by_tr:
                return ("exact", norm), self.source_by_tr[norm]
        for text in candidates:
            loose = _loose_tr_text(text)
            if loose and loose in self.source_by_loose:
                return ("loose", loose), self.source_by_loose[loose]
        return None

    def _resolve_originals(self, text_blocks):
        """Original de cada bloque del capítulo. Con varios originales para la misma traducción, los asigna en el
        orden de aparición del libro si el recuento coincide; si es ambiguo, los muestra separados por « / »."""
        matches = [self._match_texts(self._candidates_for(b)) for b in text_blocks]
        ambiguous = {m[0] for m in matches if m and len(m[1]) > 1}
        if not ambiguous:
            return [m[1][0] if m else None for m in matches]

        chap_counts = {}
        for m in matches:
            if m and m[0] in ambiguous:
                chap_counts[m[0]] = chap_counts.get(m[0], 0) + 1

        before_counts, after_counts = {}, {}
        if self.current and self.current[0] >= 0:
            start, end = self.current
            blocks = self.app.book.blocks
            for idx_range, bucket in ((range(0, start), before_counts), (range(end, len(blocks)), after_counts)):
                for k in idx_range:
                    b = blocks[k]
                    if b.kind not in ("p", "heading"):
                        continue
                    _, text = translate._split(convert._line(b, k), b.kind)
                    m = self._match_texts((text,))
                    if m and m[0] in ambiguous:
                        bucket[m[0]] = bucket.get(m[0], 0) + 1

        seen, out = {}, []
        for m in matches:
            if not m:
                out.append(None)
                continue
            key, sources = m
            if len(sources) == 1:
                out.append(sources[0])
                continue
            nth = seen.get(key, 0)
            seen[key] = nth + 1
            before = before_counts.get(key, 0)
            total = before + chap_counts.get(key, 0) + after_counts.get(key, 0)
            if total == len(sources):
                out.append(sources[before + nth])
            elif chap_counts.get(key, 0) == len(sources):
                out.append(sources[nth])
            else:
                out.append(" / ".join(sources))
        return out

    def draw_source_text(self, force=False):
        """Rellena «Texto original» con el original de cada párrafo de texto del capítulo, en el orden de la hoja."""
        if self.closed or not self.text_tab_shown() or self.source_text_view is None:
            return
        self.load_source_texts()
        fast_key = (self.current, self.source_mtime, self.app.dark, self.doc_rev())
        # Sin edición ni cambio de capítulo/archivo/tema: evita recorrer el capítulo en cada movimiento del cursor
        if not force and self.source_drawn is not None and fast_key == self.source_fast_key:
            self.mark_source_text()
            return
        text_blocks = [b for b in self.blocks() if _is_source_block(b)]
        key = (
            self.current,
            self.source_mtime,
            self.app.dark,
            tuple((b.blockNumber(), self._block_source_id(b), bool(b.blockFormat().property(editor.HEADING)), b.text())
                  for b in text_blocks),
        )
        self.source_fast_key = fast_key
        if not force and key == self.source_drawn:
            self.mark_source_text()
            return
        self.source_drawn = key
        self.source_blocks = [b.blockNumber() for b in text_blocks]
        originals = self._resolve_originals(text_blocks)
        view = self.source_text_view
        bar = view.verticalScrollBar()
        old_scroll = bar.value()
        colors = theme.colors(self.app.dark)
        normal_fmt = QTextCharFormat()
        normal_fmt.setForeground(QColor(colors["ink"]))
        heading_fmt = QTextCharFormat(normal_fmt)
        heading_fmt.setFontWeight(QFont.Weight.DemiBold)
        missing_fmt = QTextCharFormat()
        missing_fmt.setForeground(QColor(colors["muted"]))
        missing_fmt.setFontItalic(True)
        para_fmt = QTextBlockFormat()
        para_fmt.setBottomMargin(theme.SPACE["pad"])
        doc = view.document()
        doc.clear()
        cursor = QTextCursor(doc)
        cursor.beginEditBlock()
        for n, (sheet_block, original) in enumerate(zip(text_blocks, originals)):
            if n:
                cursor.insertBlock(para_fmt)
            else:
                cursor.setBlockFormat(para_fmt)
            if original:
                fmt = heading_fmt if sheet_block.blockFormat().property(editor.HEADING) else normal_fmt
                cursor.insertText(original, fmt)
            else:
                cursor.insertText(NO_SOURCE, missing_fmt)
        cursor.endEditBlock()
        bar.setValue(old_scroll)
        self.source_marked = None
        self.source_mark_key = None
        self.mark_source_text()

    def mark_source_text(self):
        """Resalta y trae a la vista el párrafo original del cursor de la hoja, y actualiza «Párrafo n de m»."""
        if self.closed or not self.text_tab_shown() or self.source_text_view is None:
            return
        here = self.sheet.textCursor().block().blockNumber()
        mark_key = (here, self.app.dark, self.source_drawn)
        if mark_key == self.source_mark_key:
            return
        self.source_mark_key = mark_key
        total = len(self.source_blocks)
        if not total:
            self.source_text_view.setExtraSelections([])
            self.page_label.setText("")
            self.source_marked = None
            return
        try:
            idx = self.source_blocks.index(here)
        except ValueError:
            self.source_text_view.setExtraSelections([])
            self.page_label.setText(f"{total} párrafo" + ("" if total == 1 else "s"))
            self.source_marked = None
            return
        self.page_label.setText(f"Párrafo {idx + 1} de {total}")
        target = self.source_text_view.document().findBlockByNumber(idx)
        if not target.isValid():
            return
        sel = QTextEdit.ExtraSelection()
        sel.format.setBackground(QColor(theme.colors(self.app.dark)["sel"]))
        sel.format.setProperty(QTextFormat.Property.FullWidthSelection, True)
        cursor = QTextCursor(target)
        cursor.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        sel.cursor = cursor
        self.source_text_view.setExtraSelections([sel])
        if idx != self.source_marked:
            self.source_marked = idx
            layout = self.source_text_view.document().documentLayout()
            box = layout.blockBoundingRect(target)
            bar = self.source_text_view.verticalScrollBar()
            vp_h = self.source_text_view.viewport().height()
            if vp_h > 0:
                top, bottom = int(box.top()), int(box.bottom())
                if top < bar.value() or bottom > bar.value() + vp_h:
                    margin = vp_h // 3 if bottom - top < vp_h else 0
                    bar.setValue(max(0, top - margin))

    def pick_source_text(self, block_num):
        """Clic en un párrafo de «Texto original»: mueve el cursor de la hoja a su párrafo."""
        if not self.text_tab_shown() or not 0 <= block_num < len(self.source_blocks):
            return
        sheet_block = self.sheet.document().findBlockByNumber(self.source_blocks[block_num])
        if sheet_block.isValid():
            self.goto_block(sheet_block)
            self.mark_source_text()
            self.update_status()

    def source_text_menu(self, pos):
        """Menú contextual de «Texto original»: copiar la selección (o el párrafo) y seleccionar todo."""
        view = self.source_text_view
        menu = QMenu(view)
        has_sel = view.textCursor().hasSelection()
        copy_act = menu.addAction("Copiar\tCtrl+C", view.copy)
        copy_act.setEnabled(has_sel)
        if not has_sel:
            block = view.cursorForPosition(pos).block()
            text = block.text().strip()
            if text and text != NO_SOURCE:
                menu.addAction("Copiar párrafo", lambda t=text: self.copy_text(t))
        menu.addSeparator()
        menu.addAction("Seleccionar todo\tCtrl+A", view.selectAll)
        return menu

    def apply_source_zoom(self):
        """Ajusta el tamaño de letra de «Texto original» al zoom del panel, manteniendo la fuente de la interfaz."""
        if self.source_text_view is None:
            return
        base = QApplication.font().pointSizeF()
        font = QFont(QApplication.font())
        font.setPointSizeF(max(6.0, (base if base > 0 else theme.FONT["body"]) * self.source_zoom / 100))
        self.source_text_view.setFont(font)
        self.source_text_view.document().setDefaultFont(font)
