"""Selector de capítulos de la cinta."""

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLineEdit, QListWidget, QMenu, QToolButton, QVBoxLayout, QWidget, QWidgetAction

from lnc.qt import qtk
from lnc.qt.qtk import attach as _attach

class ChapterPickerMixin:
    def chapters_popup(self):
        """Lista de capítulos bajo el botón: pequeña, con scroll y un filtro. Un menú de una acción por capítulo
        (Mitsuha 1: 34) se repartía en columnas por toda la pantalla: es un menú con la lista dentro, del botón
        como los demás ▾. Como ventana suelta, el clic en el botón para cerrarla la volvía a abrir."""
        pop = self.chapter_popup = QMenu(self.win)
        box = QWidget()
        column = QVBoxLayout(box)
        column.setContentsMargins(6, 6, 6, 6)
        self.chapter_filter = QLineEdit()
        self.chapter_filter.setPlaceholderText("Buscar capítulo")
        self.chapter_filter.textChanged.connect(self.filter_chapters)
        self.chapter_filter.returnPressed.connect(self.pick_first_chapter)
        self.chapter_list = QListWidget()
        self.chapter_list.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.chapter_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.chapter_list.itemClicked.connect(self.pick_chapter)
        self.chapter_list.itemActivated.connect(self.pick_chapter)
        column.addWidget(self.chapter_filter)
        column.addWidget(self.chapter_list, 1)
        box.setFixedSize(460, 380)
        action = QWidgetAction(pop)
        action.setDefaultWidget(box)
        pop.addAction(action)
        pop.aboutToShow.connect(self.show_chapters)
        self.chapter_btn.setMenu(pop)
        self.chapter_btn.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        _attach(self.chapter_btn, pop)  # bajo el botón, o encima en la barra de abajo (pantalla completa)

    def show_chapters(self):
        """Al abrirse la lista: sin filtro, con «•» en los cambiados y el capítulo de ahora a la vista."""
        self.mark_changed()
        self.chapter_filter.clear()

        def ready():  # ya visible: antes no se desplaza ni toma el foco
            current = self.chapter_list.currentItem()
            if current:
                self.chapter_list.scrollToItem(current, QListWidget.ScrollHint.PositionAtCenter)
            self.chapter_filter.setFocus()

        qtk.after(0, lambda: shiboken6.isValid(self.chapter_list) and ready())

    def filter_chapters(self, text):
        for n in range(self.chapter_list.count()):
            item = self.chapter_list.item(n)
            item.setHidden(bool(text) and text.lower() not in item.text().lower())

    def pick_first_chapter(self):
        item = next((self.chapter_list.item(n) for n in range(self.chapter_list.count())
                     if not self.chapter_list.item(n).isHidden()), None)
        if item:
            self.pick_chapter(item)

    def pick_chapter(self, item):
        self.chapter_popup.hide()
        self.open_section(*self.sections[item.data(Qt.ItemDataRole.UserRole)][1:3])
