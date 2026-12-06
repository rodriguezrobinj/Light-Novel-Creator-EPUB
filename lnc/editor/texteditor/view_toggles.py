"""Controles de vista y concentración del editor."""

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget

from lnc.qt import qtk

class ViewTogglesMixin:
    def toggle_focus(self):
        """F11: modo concentración, solo la hoja a pantalla completa, sin cinta, barras ni paneles. Se cambia de
        capítulo con dos flechas a los lados de la hoja, y el capítulo y Revisado pasan a la barra de abajo (sin
        ellos no había cómo cambiar de capítulo). F11 o Esc vuelven como estaba."""
        if not self.focused and self.code.isVisible():  # pantalla completa: solo la hoja, sin el código
            self.toggle_code()
            if self.code.isVisible():  # el código tiene un error: se arregla antes
                return
        if not self.focused and self.web_on:  # la hoja web se oculta: lo escrito en ella, a la hoja
            self.flush_web(lambda: (self.web_done(), self.sheet.setFocus()))
        self.focused = not self.focused
        self.drop_ribbon()
        for button in (self.focus_prev, self.focus_next):
            button.setVisible(self.focused)
        self.set_text_zoom(self.text_zoom.value())  # el ancho elegido en pantalla completa, solo en ella
        if not self.focused:
            self.desk.unsetCursor()
        self.show_chapter(next((n for n, s in enumerate(self.sections) if s[1:3] == self.current), None))
        row = self.status_row if self.focused else self.tabs_row
        for n, widget in enumerate((self.back_btn, self.forward_btn, self.chapter_btn, self.review_btn), 2):
            row.insertWidget(n, widget)
        if self.focused:
            self.before_focus = [w for w in (self.ribbon_bar, self.side, self.nav_box, self.files, self.css_panel,
                                             self.view_tabs, self.find_frame,
                                             self.link_frame, self.split_frame, self.issue_frame, self.resume_frame)
                                 if not w.isHidden()]
            for widget in self.before_focus:
                widget.hide()
            self.win.showFullScreen()
            self.tell("Modo concentración: F11 o Esc para salir")
        else:
            for widget in self.before_focus:
                widget.show()
            # De pantalla completa a maximizada de golpe, Windows la dejaba más ancha que la pantalla
            self.win.showNormal()
            qtk.after(0, lambda: shiboken6.isValid(self.win) and self.win.showMaximized())
            self.note.setText("")
        self.focus_page()

    def fit_ribbon_to_view(self):
        """La cinta, solo con lo que vale: con el código a la vista, Vista y Deshacer (el deshacer del código: con la
        pestaña entera apagada se quedaba gris aunque hubiera qué deshacer); si se escribe en la hoja web, toda."""
        on = not self.code.isVisible() or self.web_on
        if not on and self.painter_mode is not None:
            self.disarm_painter()
        keep = (self.undo_btn, self.redo_btn, self.edit_group)
        for n in range(self.ribbon_pages.count() - 1):
            page = self.ribbon_pages.widget(n)
            page.setEnabled(True)
            for child in page.findChildren(QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly):
                if child not in keep:
                    child.setEnabled(on)
        self.sync_undo()

    def toggle_marks(self):
        """Vista → «Marcas»: las marcas de formato en la hoja, recordadas."""
        on = self.marks_btn.isChecked()
        self.sheet.show_marks(on)
        self.app.settings["editor_marks"] = on
        self.app.save_settings()

    def side_shown(self):
        return not self.side.isHidden() and self.split.sizes()[4] > 0

    def toggle_side(self):
        """Vista → «Panel lateral»: oculta o muestra el panel de la derecha de un clic, sin arrastrar el divisor.
        Con la hoja web activa, lo escrito en ella pasa antes a la hoja."""
        if self.side_shown():
            if self.web_on:
                self.flush_web(lambda: (self.web_done(), self.toggle_side()))
                return
            self.side.hide()
        else:
            self.side.show()
            sizes = self.split.sizes()
            if sizes[4] <= 0:  # plegado con el divisor: la mitad de la hoja
                sizes[4] = sizes[2] = max(sizes[2], 2) // 2
                self.split.setSizes(sizes)
            self.later("panel", 80, self.redraw)
        self.side_btn.setChecked(self.side_shown())
