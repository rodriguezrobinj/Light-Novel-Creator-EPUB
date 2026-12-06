"""Historial de saltos y posición del cursor en el editor."""

from collections import deque
from dataclasses import dataclass, field
import re

from PySide6.QtCore import Qt
from PySide6.QtGui import QKeySequence, QShortcut, QTextCursor, QTextDocument
from PySide6.QtWidgets import QApplication, QToolButton

from lnc.editor import editor
from lnc.qt import qtk


@dataclass(frozen=True)
class _Location:
    chapter: tuple[int, int]
    view: str
    position: int
    css_path: str | None = None
    sheet_cursor: QTextCursor | None = field(default=None, compare=False)


def _paragraph(doc, number):
    block = doc.firstBlock()
    while block.isValid():
        if editor._is_text(block):
            number -= 1
            if number == 0:
                return block.position()
        block = block.next()
    return None


class NavigationHistoryMixin:
    def init_navigation_history(self):
        self.navigation_back = deque(maxlen=50)
        self.navigation_forward = deque(maxlen=50)
        self.navigation_replaying = False
        self.navigation_before_quiet = None
        self.navigation_syncing, self.navigation_pending = False, None
        for key, action in (("Alt+Left", lambda: self.step_navigation(-1)),
                            ("Alt+Right", lambda: self.step_navigation(1)),
                            ("Ctrl+G", self.goto_position)):
            QShortcut(QKeySequence(key), self.win, action).setAutoRepeat(False)

    def history_button(self, text, tip, name, delta):
        button = QToolButton(objectName="tool")
        button.setText(text)
        button.setToolTip(tip)
        button.setAccessibleName(name)
        button.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        button.setEnabled(False)
        button.clicked.connect(lambda: self.step_navigation(delta))
        return button

    def navigation_location(self, code=None):
        if code is None:
            # Un cursor de Qt acompaña a su párrafo si Reemplazar todo edita esa hoja de paso.
            cursor = self.sheet.textCursor()
            cursor.clearSelection()
            return _Location(self.current, "sheet", cursor.position(), sheet_cursor=cursor)
        if code is self.code:
            return _Location(self.current, "html", code.textCursor().position())
        return _Location(self.current, "css", code.textCursor().position(), self._css_path)

    def track_section_navigation(self, previous, destination, quiet):
        if quiet:
            # La apertura normal al terminar el recorrido vuelve al capítulo que se veía.
            self.navigation_before_quiet = self.navigation_before_quiet or previous
            return
        previous = self.navigation_before_quiet or previous
        self.navigation_before_quiet = None
        if previous is not None and previous.chapter != destination and not self.navigation_replaying:
            self.record_navigation(previous)

    def record_navigation(self, previous):
        if not self.navigation_back or self.navigation_back[-1] != previous:
            self.navigation_back.append(previous)
        self.navigation_forward.clear()
        self.sync_navigation_history()

    def sync_navigation_history(self):
        chapters = {section[1:3] for section in self.sections}
        for stack, button in ((self.navigation_back, self.back_btn), (self.navigation_forward, self.forward_btn)):
            while stack and (stack[-1].chapter not in chapters or (
                    stack[-1].view == "css" and stack[-1].css_path != self._css_path)):
                stack.pop()
            button.setEnabled(bool(stack))

    def sync_navigation_cursor(self, action):
        """Toma el cursor de Chromium antes del salto, sin esperar al sondeo de la barra."""
        if self.navigation_syncing:  # el último salto pedido mientras Chromium contesta, no se pierde
            self.navigation_pending = action
            return
        if not self.web_on or not self.web.loaded or self.web_section != self.current or self.web_base is None:
            action()
            return
        self.navigation_syncing, self.navigation_pending = True, None

        def synced():
            self.navigation_syncing = False
            if not self.closed:
                action()
                pending, self.navigation_pending = self.navigation_pending, None
                if pending is not None:
                    self.sync_navigation_cursor(pending)

        self.web_to_sheet(synced)

    def step_navigation(self, delta):
        self.sync_navigation_history()
        source, target = (self.navigation_back, self.navigation_forward) if delta < 0 else (
            self.navigation_forward, self.navigation_back)
        if source:
            self.sync_navigation_cursor(lambda: self.restore_navigation(source, target))

    def restore_navigation(self, source, target):
        if not source:  # El panel de CSS puede cerrarse mientras Chromium copia su cursor.
            return
        location = source[-1]
        previous = self.navigation_location(self.code_target())
        if self.web_on:
            self.web_done()
        self.navigation_replaying = True
        try:
            if self.current != location.chapter:
                self.open_section(*location.chapter)
                if self.current != location.chapter:
                    return  # El HTML tiene un error y conserva su capítulo y el historial.
            if self.focused and location.view != "sheet":
                self.toggle_focus()  # El destino necesita la vista de código o el panel de CSS.
            if location.view != "css" and self.code.isVisible() != (location.view == "html"):
                self.toggle_code()
                if self.code.isVisible() != (location.view == "html"):
                    return
            widget = {"sheet": self.sheet, "html": self.code, "css": self._css_code}[location.view]
            cursor = widget.textCursor()
            doc = widget.document()
            saved = location.sheet_cursor
            position = saved.position() if saved is not None and saved.document() is doc else location.position
            cursor.setPosition(min(position, doc.characterCount() - 1))
            widget.setTextCursor(cursor)
            widget.ensureCursorVisible()
            widget.setFocus()
            source.pop()
            target.append(previous)
        finally:
            self.navigation_replaying = False
            self.sync_navigation_history()

    def goto_position(self):
        code = self.code_target()
        if code is not None:
            value = qtk.ask_line(self.win, "Ir a línea", "Número de línea", "")
            if value is not None:
                line = self.navigation_number(value.strip())
                if not 1 <= line <= code.blockCount():
                    self.invalid_position("Línea fuera de rango")
                    return
                previous = self.navigation_location(code)
                code.goto_line(line)
                if self.navigation_location(code) != previous:
                    self.record_navigation(previous)
            return
        value = qtk.ask_line(self.win, "Ir a párrafo", "Número de párrafo o capítulo:párrafo", "")
        if value is None:
            return
        parts = re.split(r"\s*[:.]\s*", value.strip(), maxsplit=1)
        chapter = self.current
        if len(parts) == 2:
            chapters = [section[1:3] for section in self.sections if section[1] >= 0]
            number = self.navigation_number(parts[0])
            if not 1 <= number <= len(chapters):
                self.invalid_position("Capítulo fuera de rango")
                return
            chapter = chapters[number - 1]
        number = self.navigation_number(parts[-1])
        if number < 1:
            self.invalid_position("Párrafo fuera de rango")
            return
        self.sync_navigation_cursor(lambda: self.goto_paragraph(chapter, number))

    def goto_paragraph(self, chapter, number):
        before = self.navigation_location()
        page = self.pages.get(chapter)
        if page is None:
            # Comprueba el rango con la misma lectura de párrafos, antes de cambiar de capítulo.
            doc = QTextDocument()
            lines, levels = self.section_lines(*chapter)
            editor.load(doc, lines, {}, levels=levels)
        else:
            doc = page["doc"]
        position = _paragraph(doc, number)
        if position is None:
            self.invalid_position("Párrafo fuera de rango")
            return
        if self.web_on:
            self.web_done()
        if chapter != self.current:
            self.open_section(*chapter)
            if chapter != self.current:
                return
            position = _paragraph(self.sheet.document(), number)
            if position is None:
                self.invalid_position("Párrafo fuera de rango")
                return
        cursor = self.sheet.textCursor()
        cursor.setPosition(position)
        self.sheet.setTextCursor(cursor)
        self.sheet.ensureCursorVisible()
        self.sheet.setFocus()
        if chapter == before.chapter and before.position != position:
            self.record_navigation(before)
        self.update_status()

    @staticmethod
    def navigation_number(value):
        try:
            return int(value)
        except ValueError:
            return 0

    def invalid_position(self, message):
        self.tell(message)
        QApplication.beep()

    def update_code_position(self):
        code = self.code_target()
        if code is None:
            return False
        cursor = code.textCursor()
        column = qtk.from_u16(cursor.block().text(), cursor.positionInBlock()) + 1
        self.status.setText(f"Línea {cursor.blockNumber() + 1}, columna {column}")
        return True

    def navigation_focus_changed(self, old, new):
        panel = self.css_panel
        if not self.closed and any(widget is not None and (widget is panel or panel.isAncestorOf(widget))
                                   for widget in (old, new)):
            self.update_status()
