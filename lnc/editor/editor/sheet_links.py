"""Enlaces y notas de la hoja."""

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication

from lnc.motor import convert
from lnc.qt.qtk import u16

from .formats import _name, _plain_format, _stack_of, link_format

class LinkMixin:
    def link_at(self):
        """Dirección del enlace donde está el cursor (o el principio de la selección), o ""."""
        cursor = QTextCursor(self.textCursor())
        cursor.setPosition(cursor.selectionStart() + (1 if cursor.hasSelection() else 0))
        f = cursor.charFormat()
        return f.anchorHref() if f.isAnchor() else ""

    def set_link(self, href):
        """Pone el enlace href en la selección (o en el enlace del cursor); con href vacío, lo quita."""
        cursor = self.textCursor()
        if not cursor.hasSelection():  # sobre un enlace sin seleccionar: todo el enlace
            here = self.link_at()
            if not here:
                QApplication.beep()
                return
            block, pos = cursor.block(), cursor.position()
            link = next((tag for tag in reversed(_stack_of(cursor.charFormat())) if _name(tag) == "a"), None)
            start = end = None
            it = block.begin()
            while not it.atEnd():
                fragment = it.fragment()
                it += 1
                f = fragment.charFormat()
                tag = next((tag for tag in reversed(_stack_of(f)) if _name(tag) == "a"), None)
                at, stop = fragment.position(), fragment.position() + fragment.length()
                if f.anchorHref() == here and tag == link:
                    start = at if start is None else start
                    end = stop
                elif start is not None:
                    if start <= pos <= end:
                        break
                    start = end = None
            if start is None or not start <= pos <= end:
                return
            cursor.setPosition(start)
            cursor.setPosition(end, QTextCursor.MoveMode.KeepAnchor)
        if href:
            target_format = link_format(href)
            # si todos los caracteres de la selección ya tienen exactamente ese enlace, no-op
            start, end = cursor.selectionStart(), cursor.selectionEnd()
            all_same = True
            block = self.document().findBlock(start)
            while block.isValid() and block.position() < end:
                it = block.begin()
                while not it.atEnd():
                    fragment = it.fragment()
                    a, b = max(start, fragment.position()), min(end, fragment.position() + fragment.length())
                    if a < b:
                        cf = fragment.charFormat()
                        if not cf.isAnchor() or cf.anchorHref() != href:
                            all_same = False
                            break
                    it += 1
                if not all_same:
                    break
                block = block.next()
            if all_same and cursor.hasSelection():
                return
            cursor.beginEditBlock()
            cursor.mergeCharFormat(target_format)
            cursor.endEditBlock()
        else:  # mergeCharFormat no borra el color: quitado el enlace, el texto se quedaba azul
            start, end = cursor.selectionStart(), cursor.selectionEnd()
            piece = QTextCursor(self.document())
            block = self.document().findBlock(start)
            changes = []
            while block.isValid() and block.position() < end:
                it = block.begin()
                while not it.atEnd():
                    fragment = it.fragment()
                    a, b = max(start, fragment.position()), min(end, fragment.position() + fragment.length())
                    if a < b and fragment.charFormat().isAnchor():
                        changes.append((a, b, link_format("", fragment.charFormat())))
                    it += 1
                block = block.next()
            if not changes:
                return
            cursor.beginEditBlock()
            for a, b, new_fmt in changes:
                piece.setPosition(a)
                piece.setPosition(b, QTextCursor.MoveMode.KeepAnchor)
                piece.setCharFormat(new_fmt)
            cursor.endEditBlock()

    def note_at(self, position):
        """(inicio, fin, texto) de la nota «[Nota: …]» que contiene position, o None."""
        block = self.document().findBlock(position)
        text, offset = block.text(), position - block.position()
        for m in convert.NOTE_MARK.finditer(text):
            start, end = u16(text, m.start()), u16(text, m.end())
            if start <= offset <= end:
                return block.position() + start, block.position() + end, m[1]
        return None

    def set_note(self, text, where=None):
        """Pone la nota text: en where (inicio, fin) de una que ya está, o en el cursor. Vacía, quita la de where."""
        cursor = self.textCursor()
        cursor.beginEditBlock()
        if where:
            cursor.setPosition(where[0])
            cursor.setPosition(where[1], QTextCursor.MoveMode.KeepAnchor)
            cursor.removeSelectedText()
        else:
            cursor.clearSelection()
        text = " ".join(text.replace("[", "(").replace("]", ")").split())  # dentro, sin corchetes que la corten
        if text:
            cursor.insertText(f"[Nota: {text}]", _plain_format())
        cursor.endEditBlock()
        self.setTextCursor(cursor)

    def insert_note(self):
        """Nota del traductor en el cursor, con el cursor dentro para escribirla: «[Nota: |]»."""
        cursor = self.textCursor()
        cursor.beginEditBlock()
        cursor.insertText("[Nota: ]", _plain_format())
        cursor.endEditBlock()
        cursor.movePosition(QTextCursor.MoveOperation.Left)
        self.setTextCursor(cursor)
