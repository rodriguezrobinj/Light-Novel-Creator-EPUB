"""Pestañas contextuales de tabla y recuadro, y menú contextual de recuadros."""

import shiboken6
from PySide6.QtGui import QActionGroup
from PySide6.QtWidgets import QApplication

from lnc.editor import editor
from lnc.motor import convert


class FrameToolsMixin:
    """Sincroniza las pestañas contextuales «Tabla» y «Recuadro» y construye el menú contextual de recuadros."""

    def update_table_tab(self):
        """Muestra la pestaña contextual «Tabla» solo con el cursor dentro de una tabla y sincroniza sus controles."""
        if not shiboken6.isValid(self.ribbon_tabs):
            return
        table = editor.table_of(self.sheet.textCursor().block())
        in_table = table is not None
        if not in_table and self.ribbon_tabs.currentIndex() == self.table_tab:
            self.ribbon_tabs.setCurrentIndex(0)
        if self.ribbon_tabs.isTabVisible(self.table_tab) != in_table:
            self.ribbon_tabs.setTabVisible(self.table_tab, in_table)
            # Qt no pide sitio para la pestaña nueva: la fila se quedaba estrecha y desplazaba «Inicio» fuera
            self.ribbon_tabs.updateGeometry()
            self.fitted = None
            self.fit_ribbon()
        if not in_table:
            self.table_head_btn.setChecked(False)
            self.table_merge_btn.setEnabled(False)
            self.table_split_btn.setEnabled(False)
            for code, action in self.table_style_actions.items():
                action.setChecked(code == "")
            return
        head, _ = editor.table_options(table)
        style = editor.table_style(table)
        self.table_head_btn.setChecked(head)
        self.table_merge_btn.setEnabled(self.sheet.merge_span() is not None)
        cell = table.cellAt(self.sheet.textCursor())
        self.table_split_btn.setEnabled(cell.isValid() and (cell.columnSpan() > 1 or cell.rowSpan() > 1))
        for code, action in self.table_style_actions.items():
            action.setChecked(code == style)

    def update_frame_tab(self):
        """Muestra la pestaña contextual «Recuadro» solo con el cursor en un recuadro y sincroniza sus acciones."""
        if not shiboken6.isValid(self.ribbon_tabs):
            return
        if getattr(self, "web_on", False):
            home = self.web_state.get("home", -1)
            block = self.web_block(home) if home >= 0 else self.sheet.textCursor().block()
            found = self.sheet.frame_at(block)
            in_frame = bool(self.web_state.get("frame")) or found is not None
        else:
            found = self.sheet.frame_at()
            in_frame = found is not None
        if not in_frame and self.ribbon_tabs.currentIndex() == self.frame_tab:
            self.ribbon_tabs.setCurrentIndex(0)
        if self.ribbon_tabs.isTabVisible(self.frame_tab) != in_frame:
            self.ribbon_tabs.setTabVisible(self.frame_tab, in_frame)
            self.ribbon_tabs.updateGeometry()
            self.fitted = None
            self.fit_ribbon()
        kind = found[3] if found else ""
        border = convert.style_border(found[4]) if found else ""
        for code, action in self.frame_kind_actions.items():
            action.setChecked(code == kind)
        for code, action in self.frame_border_actions.items():
            action.setChecked(code == border)

    def frame_menu(self, menu, here, web_selected=None):
        """Opciones del recuadro de here en el clic derecho: editar, quitar y submenú «Recuadro» (tipo, borde, salir)."""
        web = web_selected is not None
        found = self.sheet.frame_at(here.block())
        if not found:
            return

        def run_frame(fn):
            def step():
                # siempre el recuadro del clic: con una selección que abarca dos, se convertía el del final
                if not self.web_on:
                    self.sheet.setTextCursor(here)
                fn()
                self.update_tools()
            self.on_sheet(step)

        menu.addAction("Editar recuadro…", lambda f=None if web else found: self.frame_dialog(f))
        menu.addAction("Quitar recuadro", lambda r=None if web else found[:2]: self.on_sheet(
            lambda: (self.sheet.unframe_box(r), self.update_tools())))
        sub = menu.addMenu("Recuadro")
        kind_menu = sub.addMenu("Tipo")
        kind_group = QActionGroup(kind_menu)
        kind_group.setExclusive(True)
        for code, label in (("", "Normal"), *convert.BOX_KINDS.items()):
            act = kind_menu.addAction(label, lambda k=code: run_frame(lambda: self.sheet.set_frame_kind(k)))
            act.setCheckable(True)
            act.setChecked(found[3] == code)
            kind_group.addAction(act)
        border_menu = sub.addMenu("Borde")
        border_group = QActionGroup(border_menu)
        border_group.setExclusive(True)
        for code, label in (("", "De su tipo"), *convert.FRAME_BORDERS.items()):
            act = border_menu.addAction(label, lambda b=code: run_frame(lambda: self.sheet.set_frame_border(b)))
            act.setCheckable(True)
            act.setChecked(convert.style_border(found[4]) == code)
            border_group.addAction(act)
        sub.addSeparator()
        sub.addAction("Convertir a tabla", lambda: run_frame(self.sheet.frame_to_table))
        sub.addAction("Salir del recuadro (párrafo debajo)",
                      lambda: self.exit_frame() if self.web_on else run_frame(self.sheet.exit_frame))
        menu.addSeparator()

    def exit_frame(self):
        """Párrafo normal vacío bajo el recuadro del cursor. En la hoja web lo hace Chromium (lnc.exitFrame): pasado
        por la hoja de Qt, la web no pinta el párrafo vacío y el cursor caía en el de debajo."""
        if not self.web_on:
            self.on_sheet(self.sheet.exit_frame)
            return
        self.web.call("exitFrame", done=lambda ok: ok or QApplication.beep())
        self.web.setFocus()
