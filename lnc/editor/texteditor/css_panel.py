"""Panel acoplable no modal para editar hojas CSS con vista previa en vivo."""

import os
import traceback
import zipfile

import shiboken6
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication, QFrame, QSplitter, QVBoxLayout, QWidget

from lnc.editor import editor
from lnc.motor import convert
from lnc.qt import theme
from lnc.qt.qtk import button as _button, label as _label, messagebox, row as _row
from lnc.util import sidefiles
from lnc.util.sidefiles import file_size as _file_size


CSS_VALIDATE_MS = 180
CSS_PREVIEW_MS = 400
CSS_DEFAULT_WIDTH = 420
CSS_MIN_WIDTH = 260


class CssPanelMixin:
    """Edita archivos .css del libro en un panel acoplado con vista previa en vivo."""

    def css_panel_widget(self):
        """Crea el contenedor acoplable de CSS (vacío y oculto hasta abrir un .css del explorador)."""
        panel = self.css_panel = QFrame()
        panel.setMinimumWidth(CSS_MIN_WIDTH)
        column = QVBoxLayout(panel)
        pad = theme.SPACE["pad"]
        gap = theme.SPACE["tight"]
        column.setContentsMargins(pad, pad, pad, pad)
        column.setSpacing(gap)

        self._css_val_timer = QTimer(panel)
        self._css_val_timer.setSingleShot(True)
        self._css_val_timer.timeout.connect(self.check_css_panel)

        self._css_preview_timer = QTimer(panel)
        self._css_preview_timer.setSingleShot(True)
        self._css_preview_timer.timeout.connect(self.apply_css_preview)

        self._css_path = None
        self._css_layered = False
        self._css_original = ""
        self._css_initial = ""
        self._css_applied = ""
        self._css_had_override = False
        self._css_saved_override = None
        self._css_errors = []
        self._css_code = None
        self._css_reference = None
        self._css_header = None
        self._css_status = None
        panel.parts = {}
        panel.hide()
        return panel

    def _clear_css_widgets(self):
        """Vacía los widgets internos al cerrar o cambiar de archivo: cerrado no deja botones ocultos en la ventana."""
        layout = self.css_panel.layout()
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
            elif item.layout() is not None:
                sub = item.layout()
                while sub.count():
                    child = sub.takeAt(0)
                    if child.widget() is not None:
                        child.widget().setParent(None)
                        child.widget().deleteLater()
        self._css_code = None
        self._css_reference = None
        self._css_header = None
        self._css_status = None

    def open_css_panel(self, path, data=None):
        """Abre path (.css) en el panel acoplado. Si ya hay otro .css con cambios sin guardar, pregunta antes."""
        if self._css_path == path and not self.css_panel.isHidden():
            if self._css_code is not None and shiboken6.isValid(self._css_code):
                self._css_code.setFocus()
            return True
        if self._css_path is not None and not self.css_panel.isHidden():
            if self.css_panel_dirty():
                if not self.confirm_close_css():
                    return False
            else:
                self._stop_css_timers()
                if self.revert_css_provisional():
                    self._redraw_css_previews()
        if data is None:
            try:
                if not self.app.book.origin and not os.path.exists(self.files_path):
                    self.write_files(self.files_path)
                with zipfile.ZipFile(self.app.book.origin or self.files_path) as z:
                    data = z.read(path)
            except Exception:
                sidefiles.log_error(traceback.format_exc())
                messagebox.showwarning("Explorador de archivos", f"No se pudo leer {path}.", parent=self.win)
                return False

        overrides = self.app.book.css_overrides
        whole = data.decode("utf-8", "replace")
        size = _file_size(len(data))
        # Un PDF: la app rehace su hoja con Estilo, Letra y Perfil; lo propio va detrás (write_epub) y gana
        # sobre ella sin congelarla. Un EPUB de entrada: su hoja es suya, se sustituye entera
        layered = not self.app.book.origin
        self._stop_css_timers()
        self._clear_css_widgets()

        column = self.css_panel.layout()
        header = self._css_header = _label(f"{path} · {size}", "muted")
        header.setWordWrap(False)
        header.setToolTip(path)
        close_btn = _button("✕", self.cancel_css_panel)
        close_btn.setToolTip("Cerrar panel de CSS (descarta cambios sin guardar)")
        column.addLayout(_row(header, 1, close_btn))

        code = editor.CssEdit(theme.code_colors(self.app.dark))
        self.bind_find_keys(code)
        reference = None
        if layered:
            original_css, current_css = "", overrides.get(path, "")  # «Restablecer»: sin CSS propio
            reference = editor.CssEdit(theme.code_colors(self.app.dark))
            reference.setPlainText(whole[:len(whole) - len(current_css)] if current_css
                                   and whole.endswith(current_css) else whole)
            reference.setReadOnly(True)
            halves = QSplitter(Qt.Orientation.Vertical)
            for caption, widget in (("CSS de la app: cambia con Estilo, Letra y Perfil (solo lectura)", reference),
                                    ("Tu CSS: va detrás del de la app y gana sobre él", code)):
                half = QWidget()
                half_col = QVBoxLayout(half)
                half_col.setContentsMargins(0, 0, 0, 0)
                half_col.addWidget(_label(caption, "muted"))
                half_col.addWidget(widget, 1)
                halves.addWidget(half)
            column.addWidget(halves, 1)
        else:
            original_css = whole
            current_css = overrides.get(path, original_css)
            column.addWidget(code, 1)

        status_btn = self._css_status = _button(f"{theme.ICONS['ok']} CSS válido", self._goto_css_error, "ok")
        status_btn.setFlat(True)
        fmt_btn = _button("Formatear", self.format_css_panel)
        reset_btn = _button("Restablecer", self.reset_css_panel)
        reset_btn.setToolTip("Vacía tu CSS: queda solo el de la app" if layered
                             else "Vuelve al CSS original del libro")
        save_btn = _button("Guardar", self.save_css_panel, "primary")
        cancel_btn = _button("Cancelar", self.cancel_css_panel)
        column.addLayout(_row(status_btn, 1, fmt_btn, reset_btn))
        column.addLayout(_row(1, save_btn, cancel_btn))

        code.setPlainText(current_css)
        code.textChanged.connect(self._on_css_text_changed)
        code.cursorPositionChanged.connect(self.update_code_position)

        self._css_path = path
        self._css_layered = layered
        self._css_original = original_css
        self._css_initial = current_css
        self._css_applied = current_css
        self._css_had_override = path in overrides
        self._css_saved_override = overrides.get(path)
        self._css_code = code
        self._css_reference = reference

        self.css_panel.setProperty("path", path)
        self.css_panel.parts = {
            "code": code,
            "status": status_btn,
            "format": fmt_btn,
            "reset": reset_btn,
            "save": save_btn,
            "cancel": cancel_btn,
            "close": close_btn,
            "check": self.check_css_panel,
            "preview": self.apply_css_preview,
            "reference": reference,
            "header": header,
        }
        self.check_css_panel()
        self._show_css_panel()
        code.setFocus()
        self.sync_navigation_history()
        return True

    def _show_css_panel(self):
        """Muestra el panel acoplado con el ancho guardado en ajustes."""
        width = self.css_panel_width()
        self.css_panel.show()
        if not shiboken6.isValid(self.split):
            return
        sizes = self.split.sizes()
        if len(sizes) != 5:
            return
        total = sum(sizes) or self.split.width()
        if total <= 0:
            return
        left_fixed = sizes[0] + sizes[1]
        avail = max(CSS_MIN_WIDTH, total - left_fixed)
        # Reserva espacio para la hoja (mín. 360) y el panel lateral si caben
        max_css = max(CSS_MIN_WIDTH, avail - 560) if avail > 560 + CSS_MIN_WIDTH else max(CSS_MIN_WIDTH, avail // 3)
        css_w = min(width, max_css)
        rest = max(0, avail - css_w)
        left_w = max(360, rest // 2) if rest >= 560 else max(rest - rest // 3, min(360, rest))
        side_w = max(0, rest - left_w)
        self.split.setSizes([sizes[0], sizes[1], left_w, css_w, side_w])

    def css_panel_width(self):
        """Ancho recordado del panel de CSS en settings['editor_css_width']."""
        saved = self.app.settings.get("editor_css_width", CSS_DEFAULT_WIDTH)
        try:
            width = int(saved)
        except (TypeError, ValueError):
            width = CSS_DEFAULT_WIDTH
        return max(CSS_MIN_WIDTH, width)

    def save_css_width(self):
        """Guarda el ancho del panel de CSS al mover el divisor o cerrarlo."""
        if self.closed or not hasattr(self, "css_panel") or not shiboken6.isValid(self.css_panel):
            return
        if self.css_panel.isHidden():
            return
        width = self.css_panel.width()
        if width >= CSS_MIN_WIDTH and self.app.settings.get("editor_css_width") != width:
            self.app.settings["editor_css_width"] = width
            self.app.save_settings()

    def _stop_css_timers(self):
        if hasattr(self, "_css_val_timer") and shiboken6.isValid(self._css_val_timer):
            self._css_val_timer.stop()
        if hasattr(self, "_css_preview_timer") and shiboken6.isValid(self._css_preview_timer):
            self._css_preview_timer.stop()

    def _on_css_text_changed(self):
        self._css_val_timer.start(CSS_VALIDATE_MS)
        self._css_preview_timer.start(CSS_PREVIEW_MS)

    def _goto_css_error(self):
        if self._css_errors and self._css_code is not None and shiboken6.isValid(self._css_code):
            self._css_code.goto_line(self._css_errors[0][0])

    def check_css_panel(self):
        """Valida el CSS actual y actualiza el indicador y el subrayado de errores."""
        if self._css_code is None or not shiboken6.isValid(self._css_code):
            return []
        self._css_errors = editor.validate_css(self._css_code.toPlainText())
        self._css_code.set_errors(self._css_errors)
        if self._css_errors:
            n = len(self._css_errors)
            first = self._css_errors[0][1]
            label = first if n == 1 else f"{convert.counted(n, 'aviso')} — {first}"
            self._css_status.setText(f"{theme.ICONS['warn']} {label}")
            self._css_status.setObjectName("warn")
        else:
            self._css_status.setText(f"{theme.ICONS['ok']} CSS válido")
            self._css_status.setObjectName("ok")
        self._css_status.style().unpolish(self._css_status)
        self._css_status.style().polish(self._css_status)
        return self._css_errors

    def format_css_panel(self):
        """Formatea el CSS del panel conservando el deshacer del editor."""
        if self._css_code is None or not shiboken6.isValid(self._css_code):
            return
        formatted = editor.format_css(self._css_code.toPlainText())
        if formatted != self._css_code.toPlainText():
            cursor = self._css_code.textCursor()
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertText(formatted)
        self.check_css_panel()

    def reset_css_panel(self):
        """Vuelve al CSS original del libro (o vacía el CSS propio en un PDF)."""
        if self._css_code is None or not shiboken6.isValid(self._css_code):
            return
        if self._css_code.toPlainText() != self._css_original:
            cursor = self._css_code.textCursor()
            cursor.select(QTextCursor.SelectionType.Document)
            cursor.insertText(self._css_original)
        self.check_css_panel()

    def css_panel_dirty(self):
        """¿Tiene el panel de CSS cambios sin guardar respecto a lo abierto?"""
        return bool(
            self._css_path
            and hasattr(self, "css_panel")
            and shiboken6.isValid(self.css_panel)
            and not self.css_panel.isHidden()
            and self._css_code is not None
            and shiboken6.isValid(self._css_code)
            and self._css_code.toPlainText() != self._css_initial
        )

    def css_panel_focused(self):
        """¿Está el foco del teclado dentro del panel de CSS?"""
        focus = QApplication.focusWidget()
        return bool(
            focus is not None
            and hasattr(self, "css_panel")
            and shiboken6.isValid(self.css_panel)
            and (focus is self.css_panel or self.css_panel.isAncestorOf(focus))
        )

    def apply_css_preview(self):
        """Aplica el CSS provisionalmente (sin save_review) si no tiene errores y redibuja EPUB y Hoja web."""
        self._css_preview_timer.stop()
        if (self.closed or not self._css_path or not shiboken6.isValid(self.css_panel)
                or self.css_panel.isHidden() or self._css_code is None or not shiboken6.isValid(self._css_code)):
            return False
        if self.check_css_panel():
            return False
        text = self._css_code.toPlainText()
        if text == self._css_applied:
            return False
        overrides = self.app.book.css_overrides
        if text == self._css_original:
            overrides.pop(self._css_path, None)
        else:
            overrides[self._css_path] = text
        self._css_applied = text
        self._redraw_css_previews()
        return True

    def _redraw_css_previews(self):
        """Redibuja la pestaña «EPUB» y recarga la «Hoja web» con el CSS actual del libro."""
        if self.closed:
            return
        if self.side_web is not None and hasattr(self.side_web, "profile_"):
            self.side_web.profile_.clearHttpCache()  # Chromium cacheaba style.css en memoria al recargar la misma URL
        if self.web_shown():
            self.draw_web()
        self.reload_web_for_css()

    def save_css_panel(self):
        """Persiste el CSS editado en book.css_overrides, guarda la revisión y actualiza las vistas."""
        self._stop_css_timers()
        if not self._css_path or self._css_code is None or not shiboken6.isValid(self._css_code):
            return False
        path = self._css_path
        text = self._css_code.toPlainText()
        errs = editor.validate_css(text)
        if errs:
            msg = "\n".join(m for _, m in errs[:5])
            if not messagebox.askyesno("CSS con avisos", f"Se encontraron avisos en {path}:\n\n{msg}\n\n"
                                       "¿Guardar este CSS de todos modos?", parent=self.win):
                self._css_code.goto_line(errs[0][0])
                return False
        overrides = self.app.book.css_overrides
        if text == self._css_original:
            overrides.pop(path, None)
        else:
            overrides[path] = text
        self._css_initial = text
        self._css_applied = text
        self._css_had_override = path in overrides
        self._css_saved_override = overrides.get(path)
        self.files_written = False
        self.code.classes = self.book_classes()
        self.app.save_review()
        self._redraw_css_previews()
        self.app.update_preview()
        self._hide_css_panel()
        return True

    def revert_css_provisional(self):
        """Restaura css_overrides[path] al estado que tenía al abrir el panel. Devuelve True si cambió."""
        if not self._css_path:
            return False
        path = self._css_path
        overrides = self.app.book.css_overrides
        before_has = path in overrides
        before_val = overrides.get(path)
        if self._css_had_override:
            overrides[path] = self._css_saved_override
        else:
            overrides.pop(path, None)
        self._css_applied = self._css_initial
        return (path in overrides) != before_has or overrides.get(path) != before_val

    def saved_css_overrides(self):
        """css_overrides sin la vista previa del panel: lo que va a la revisión en disco aunque se guarde a medias."""
        overrides = dict(getattr(self.app.book, "css_overrides", None) or {})
        if self._css_path:
            overrides.pop(self._css_path, None)
            if self._css_had_override:
                overrides[self._css_path] = self._css_saved_override
        return overrides

    def cancel_css_panel(self):
        """Descarta cambios sin guardar, restaura css_overrides, redibuja si hubo vista previa y oculta el panel."""
        self._stop_css_timers()
        changed = self.revert_css_provisional()
        self._hide_css_panel()
        if changed:
            self._redraw_css_previews()
        return True

    def _hide_css_panel(self):
        self.save_css_width()
        self._stop_css_timers()
        self._css_path = None
        if hasattr(self, "css_panel") and shiboken6.isValid(self.css_panel):
            self.css_panel.hide()
            self._clear_css_widgets()
            self.sync_navigation_history()
            self.update_status()

    def confirm_close_css(self):
        """Si el panel de CSS tiene cambios sin guardar, pregunta si guardarlos. False si el usuario cancela."""
        if not self.css_panel_dirty():
            return True
        name = self._css_path.rsplit("/", 1)[-1]
        answer = messagebox.askyesnocancel("CSS sin guardar", f"¿Guardar los cambios en {name}?", parent=self.win)
        if answer is None:
            return False
        if answer is True:
            return self.save_css_panel()
        self.cancel_css_panel()
        return True

    def recolor_css_panel(self, dark):
        """Actualiza los colores de sintaxis del panel de CSS al cambiar de tema."""
        colors = theme.code_colors(dark)
        for widget in (getattr(self, "_css_code", None), getattr(self, "_css_reference", None)):
            if widget is not None and shiboken6.isValid(widget):
                widget.set_colors(colors)
