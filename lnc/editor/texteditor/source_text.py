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


def _is_source_block(block):
    """¿El párrafo de la hoja lleva texto propio que mostrar en «Texto original»? Incluye títulos y párrafos."""
    bare = block.text().strip()
    return bool(bare) and not editor.objects_of(block) and not convert.SCENE_BREAK.fullmatch(bare)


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

    def load_source_texts(self):
        """Lee los originales guardados del archivo de traducción del libro si cambió de fecha (mtime)."""
        if not self.app.pdf:
            self.source_mtime, self.source_done, self.source_by_tr = None, {}, {}
            return False
        file_path = translation_storage.path(self.app.pdf)
        try:
            st = file_path.stat()
            stamp = (str(file_path), st.st_mtime_ns, st.st_size)
        except OSError:
            self.source_mtime, self.source_done, self.source_by_tr = None, {}, {}
            return False
        if stamp == self.source_mtime:
            return bool(self.source_by_tr or any(v.get("source") for v in self.source_done.values()))
        done = translation_storage.read(self.app.pdf)["done"]
        by_tr = {}
        for entry in done.values():
            src = entry.get("source")
            if src:
                norm = _normalize_tr_text(entry.get("text", ""))
                if norm:
                    by_tr.setdefault(norm, src)
        self.source_mtime, self.source_done, self.source_by_tr = stamp, done, by_tr
        return any(v.get("source") for v in done.values())

    def _original_for(self, block):
        """Texto original guardado del párrafo de la hoja block, o None si no se conoce."""
        blocks = self.app.book.blocks
        k = editor.source_of(block)
        candidates = []
        if k is not None and 0 <= k < len(blocks) and blocks[k].kind in ("p", "heading"):
            b = blocks[k]
            _, text = translate._split(convert._line(b, k), b.kind)
            candidates.append(text)
        lines = editor.block_lines(block)
        if lines:
            _, text = convert.split_prefix(lines[0])
            if text not in candidates:
                candidates.append(text)
        for text in candidates:
            norm = _normalize_tr_text(text)
            if norm and norm in self.source_by_tr:
                return _normalize_tr_text(self.source_by_tr[norm])
            entry = self.source_done.get(translate.key(translate._hide_icons(text)))
            if entry and entry.get("source"):
                return _normalize_tr_text(entry["source"])
        return None

    def draw_source_text(self, force=False):
        """Rellena «Texto original» con el original de cada párrafo de texto del capítulo, en el orden de la hoja."""
        if self.closed or not self.text_tab_shown() or self.source_text_view is None:
            return
        self.load_source_texts()
        text_blocks = [b for b in self.blocks() if _is_source_block(b)]
        key = (self.current, self.source_mtime, self.app.dark,
               [(b.blockNumber(), editor.source_of(b), bool(b.blockFormat().property(editor.HEADING)))
                for b in text_blocks])
        if not force and key == self.source_drawn:
            self.mark_source_text()
            return
        self.source_drawn = key
        self.source_blocks = [b.blockNumber() for b in text_blocks]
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
        for n, sheet_block in enumerate(text_blocks):
            if n:
                cursor.insertBlock(para_fmt)
            else:
                cursor.setBlockFormat(para_fmt)
            original = self._original_for(sheet_block)
            if original:
                fmt = heading_fmt if sheet_block.blockFormat().property(editor.HEADING) else normal_fmt
                cursor.insertText(original, fmt)
            else:
                cursor.insertText(NO_SOURCE, missing_fmt)
        cursor.endEditBlock()
        bar.setValue(old_scroll)
        self.source_marked = None
        self.mark_source_text()

    def mark_source_text(self):
        """Resalta y trae a la vista el párrafo original del cursor de la hoja, y actualiza «Párrafo n de m»."""
        if self.closed or not self.text_tab_shown() or self.source_text_view is None:
            return
        total = len(self.source_blocks)
        if not total:
            self.source_text_view.setExtraSelections([])
            self.page_label.setText("")
            self.source_marked = None
            return
        here = self.sheet.textCursor().block().blockNumber()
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
