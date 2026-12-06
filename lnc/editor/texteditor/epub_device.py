"""Simulador de lector y detección de desbordes en la pestaña «EPUB» del panel lateral."""

from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QWidget

from lnc.qt import theme
from lnc.ventana.pages import DEVICES

EPUB_FREE = "Libre"
# (etiqueta visible, clave en DEVICES o «Libre»): la prima doble se ve mejor que la comilla recta de DEVICES
EPUB_DEVICES = [("Móvil", "Móvil"), ("E-reader 6″", 'E-reader 6"'), ("Tablet", "Tablet"), (EPUB_FREE, EPUB_FREE)]


class _EpubStage(QWidget):
    """Contenedor de la vista EPUB: centra y encaja el lector a proporción fija (letterbox) o llena el panel."""

    def __init__(self, on_resize, dark_fn, parent=None):
        super().__init__(parent)
        self._on_resize = on_resize
        self._dark = dark_fn
        self.framed = False

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._on_resize()

    def showEvent(self, event):
        super().showEvent(event)
        self._on_resize()

    def paintEvent(self, event):
        super().paintEvent(event)
        if not self.framed:
            return
        child = next((w for w in self.children() if isinstance(w, QWidget) and w.isVisible()), None)
        if child is None:
            return
        painter = QPainter(self)
        painter.setPen(QColor(theme.colors(self._dark())["line"]))
        painter.drawRect(child.geometry().adjusted(-1, -1, 0, 0))
        painter.end()


class EpubDeviceMixin:
    """Ajusta el tamaño del lector simulado y gestiona los avisos de desborde horizontal en la pestaña EPUB."""

    def fit_epub_box(self):
        """Encaja y centra la vista EPUB en el panel según el lector elegido (proporción fija o libre)."""
        if self.closed or self.side_web is None or self.epub_stage is None:
            return
        avail_w, avail_h = self.epub_stage.width(), self.epub_stage.height()
        if avail_w <= 0 or avail_h <= 0:
            return
        device = self.epub_device
        if device in DEVICES:
            dev_w, dev_h = DEVICES[device]
            pad = 4 if avail_w > 8 and avail_h > 8 else 0
            ratio = min((avail_w - 2 * pad) / dev_w, (avail_h - 2 * pad) / dev_h)
            w, h = max(1, round(dev_w * ratio)), max(1, round(dev_h * ratio))
            self.side_web.setGeometry((avail_w - w) // 2, (avail_h - h) // 2, w, h)
            self.epub_stage.framed = True
        else:
            self.side_web.setGeometry(0, 0, avail_w, avail_h)
            self.epub_stage.framed = False
        self.side_web.fit()
        self.epub_stage.update()
        if self.web_shown() and device == EPUB_FREE and self.side_web.loads:
            self.later("overflow", 150, self.check_epub_overflows)

    def epub_device_changed(self, index):
        """Cambio del lector simulado en la pestaña EPUB: se recuerda aparte de la ventana y se redibuja."""
        if self.device_combo is None or index < 0:
            return
        key = self.device_combo.itemData(index)
        if not key or key == self.epub_device:
            return
        self.epub_device = key
        self.app.settings["editor_device"] = key
        self.app.save_settings()
        self.fit_epub_box()
        if self.web_shown():
            self.draw_web()

    def check_epub_overflows(self):
        """Busca elementos que se salen a lo ancho en la pestaña EPUB y actualiza el aviso de la fila."""
        if self.closed or not self.web_shown() or self.overflow_btn is None:
            return
        view = self.side_web
        loads = view.loads

        def show(count):
            if self.closed or view is not self.side_web or not self.web_shown() or view.loads != loads:
                return
            self.epub_overflows = count
            if count > 0:
                word = "1 elemento se sale del ancho" if count == 1 else f"{count} elementos se salen del ancho"
                self.overflow_btn.setText(f"{theme.ICONS['warn']} {word}")
                self.overflow_btn.show()
            else:
                self.overflow_btn.hide()

        view.overflows(show, color=theme.colors(self.side_dark)["warn"])

    def goto_epub_overflow(self):
        """Desplaza la vista EPUB hasta el primer elemento que se sale del ancho."""
        if self.web_shown():
            self.side_web.goto_overflow(0)
