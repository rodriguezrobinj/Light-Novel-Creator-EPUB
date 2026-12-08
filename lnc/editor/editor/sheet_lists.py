"""Formato de listas de la hoja."""

import contextlib

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication

from .document import align_format, list_style, unframe_format
from .formats import FRAMED, HEADING, LISTS

class ListMixin:
    def list_style(self):
        """Estilo de la lista del párrafo del cursor ("disc", "decimal"…) o None."""
        return list_style(self.textCursor().block())

    def set_list(self, style):
        """Pone los párrafos elegidos en una lista de viñetas o numerada (style de convert.LIST_STYLES), como en
        Word, o los saca (None, o el estilo que ya tienen). Se unen a la lista vecina del mismo estilo: la
        numeración sigue. Un elemento de lista no va en recuadro ni alineado. Un solo deshacer."""
        blocks = self._selected_text_blocks()
        here = self.textCursor().block()
        if not blocks and not self.textCursor().hasSelection() and not here.text() and not here.blockFormat().property(
                HEADING):
            blocks = [here]  # como Word: la lista se empieza en el párrafo vacío y luego se escribe en ella
        if not blocks:
            QApplication.beep()
            return
        if style == list_style(blocks[0]):
            style = None
        # si se pide quitar la lista y ningún párrafo está en lista, no se crea paso de deshacer
        if not style and all(list_style(b) is None and b.blockFormat().objectIndex() == -1 for b in blocks):
            return
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        group = None
        for block in blocks:
            if style:
                self._unopen(block)
            f = block.blockFormat()
            f.setObjectIndex(-1)
            if style:
                align_format(f)
                if f.property(FRAMED):
                    unframe_format(f)
            edit.setPosition(block.position())
            edit.setBlockFormat(f)
            if style and group is None:
                near = [n for n in (block.previous(), blocks[-1].next()) if n.isValid() and list_style(n) == style]
                if near:
                    group = near[0].textList()
                    group.add(block)
                else:
                    group = edit.createList(LISTS[style])
            elif style:
                group.add(block)
        self.refit_frames(blocks)
        edit.endEditBlock()
        for block in blocks:
            self.look.rehighlightBlock(block)
        self.viewport().update()

    @contextlib.contextmanager
    def lists_joined(self):
        """Un borrado que puede dejar pegadas dos listas del mismo estilo: se unen en su mismo paso de deshacer (uno
        aparte, tras el borrado, deshacía fuera de orden con «Todo el libro»)."""
        edit = QTextCursor(self.document())
        edit.beginEditBlock()
        try:
            yield
        finally:
            self.join_lists(self.document(), self.textCursor().position())
            edit.endEditBlock()

    def joins_blocks(self, key=None):
        """¿Borrar ahora (key: Retroceso o Supr; None: cortar o pegar encima) junta dos párrafos?"""
        cursor, doc = self.textCursor(), self.document()
        if cursor.hasSelection():
            return doc.findBlock(cursor.selectionStart()) != doc.findBlock(cursor.selectionEnd())
        return (key == Qt.Key.Key_Backspace and cursor.atBlockStart()) or (key == Qt.Key.Key_Delete
                                                                           and cursor.atBlockEnd())

    def join_lists(self, document, position):
        """Dos listas del mismo estilo que quedan pegadas al borrar lo de en medio pasan a ser una, como salen en el
        EPUB (1, 2, 3, 4 y no 1, 2 / 1, 2). Dentro del paso de deshacer del borrado (lists_joined)."""
        if not shiboken6.isValid(document) or position >= document.characterCount():
            return
        block = document.findBlock(position)
        for after in (block, block.next()):
            before = after.previous() if after.isValid() else None
            first, last = after.textList() if after.isValid() else None, before.textList() if before else None
            if (first is None or last is None or first.objectIndex() == last.objectIndex()
                    or list_style(after) != list_style(before) or first.itemNumber(after) != 0
                    or last.itemNumber(before) != last.count() - 1):
                continue
            edit = QTextCursor(document)
            edit.beginEditBlock()
            for item in [first.item(i) for i in range(first.count())]:
                last.add(item)
            edit.endEditBlock()
            self.viewport().update()
            return
