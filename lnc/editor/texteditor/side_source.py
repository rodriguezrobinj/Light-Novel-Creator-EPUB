"""Página y selección del PDF original."""

import html

import pymupdf
from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QImage, QKeySequence, QPainter
from PySide6.QtWidgets import QApplication, QMenu

from lnc.editor import editor
from lnc.motor import convert
from lnc.qt import qtk, theme
from lnc.qt.theme import MARK_COLORS
from lnc.ventana.pages import (
    cjk_box as _cjk_box,
    docx_block_page as _docx_block_page,
    epub_block_page as _epub_block_page,
    page_pixmap as _page_pixmap,
)
from lnc.ventana.pages import source_plain as _source_plain

from .settings import PAGE_GAP, PAGE_PIXELS

class SideSourceMixin:
    def source_block(self):
        """Bloque del libro del párrafo del cursor (o de su ilustración); sin ninguno, el título de la sección."""
        k, blocks = self.sheet.current_source(), self.app.book.blocks
        # la fila del editor, dentro del libro: tras Aceptar con todo quitado, el libro puede tener menos bloques
        return k if k is not None and k < len(blocks) else min(int(self.item), len(blocks) - 1)

    def source_key(self):
        """(bloque del cursor, bloques unidos a su párrafo en la misma página, PDF): lo que dibuja el panel. Los
        párrafos unidos en la hoja se recuadran todos, no solo el primero. Al final, el texto del párrafo si no es
        el de su bloque (uno que ya no está en el libro y volvió con Ctrl+Z: draw_source lo busca en la página)."""
        k, blocks = self.source_block(), self.app.book.blocks
        joined = [j for j in self.sheet.current_sources()[1:] if j < len(blocks) and blocks[j].page == blocks[k].page]
        lines = editor.block_lines(self.sheet.textCursor().block())
        text = editor.plain_line(lines[0]) if lines else ""
        stray = text if text.split() and text.split() != convert._plain(blocks[k]).split() else None
        return k, joined, id(self.app.pdf_doc), stray

    def draw_source(self):
        """Panel: la ilustración del bloque del cursor, o su página del PDF con el párrafo recuadrado."""
        if self.scroll.isHidden():  # con la pestaña EPUB, hoja web o texto original: su etiqueta no es la del PDF
            self.drawn = None
            if self.text_tab_shown():
                self.draw_source_text()
            self.update_status()
            return
        key = self.source_key()
        k, joined = key[:2]
        blocks = self.app.book.blocks
        block = blocks[k]
        if key == self.drawn:  # mismo párrafo: la página ya está dibujada
            self.update_status()
            return
        self.drawn = key
        self.source_note.setVisible(self.pictured(block))
        if block.kind == "image" and block.image:
            pix = pymupdf.Pixmap(block.image)
            scale = min(self.panel_width() * self.pdf_zoom / pix.width, 1.5)
            if scale != 1:
                pix = pymupdf.Pixmap(pix, max(1, round(pix.width * scale)), max(1, round(pix.height * scale)), None)
            self.shown, self.box, self.more, self.page = ("image", k), None, None, block.page - 1
            self.put(pix)
            self.page_label.setText(f"Ilustración · pág. {block.page}")
        elif self.app.pdf_doc is None:
            self.shown, self.box, self.more = None, None, None
            size = (self.panel_width(), int(self.panel_width() * 1.4))
            self.canvas.setFixedSize(*size)
            msg = ("No se pudo preparar la vista previa del Word;\nusa la pestaña EPUB o Hoja web"
                   if self.app.pdf and self.app.pdf.suffix.lower() == ".docx"
                   else "Sin el PDF original no se puede mostrar la página")
            self.canvas.show_blank(size, msg, theme.colors(self.app.dark))
            self.page_label.setText("")
        else:
            index = self.source_page(k)
            page = self.app.pdf_doc[index]
            boxes = [pymupdf.Rect(b.rect) if b.rect else self.find_box(page, b)
                     for b in [block] + [blocks[j] for j in joined]]
            boxes = [box for box in boxes if box]
            self.box = boxes[0] if boxes else None
            for box in boxes[1:]:
                self.box |= box
            # El párrafo que sigue en la página siguiente (Backstabbed 1, pág. 96): esa página va debajo y su
            # trozo también se recuadra. En un EPUB o Word las páginas son de MuPDF, no del libro: no se busca
            is_flow = bool(self.app.book.origin or getattr(self.app.pdf_doc, "docx_pages", None) is not None)
            more = None if is_flow else self.continuation(([block] + [blocks[j] for j in joined])[-1])
            self.more = (block.page, more) if more else None
            stray = key[3] and self.find_box(page, convert.Block("p", block.page, html.escape(key[3], quote=False)))
            if stray:  # el párrafo tal como está en la hoja: el de su bloque recuadraba otro
                self.box, self.more = stray, None
            self.show_page(index)
        self.update_status()

    def source_page(self, k):
        """Página (desde 0) del original en la que está el bloque k. En un PDF, la suya. Un bloque de un EPUB solo
        sabe la primera página de su archivo (faithful._first_pages): su texto se busca en las de ese archivo."""
        block, doc = self.app.book.blocks[k], self.app.pdf_doc
        start = block.page - 1
        if doc is None:
            return start
        if getattr(doc, "docx_pages", None) is not None:
            if k not in self.page_cache:
                self.page_cache[k] = _docx_block_page(self.app.book, doc, k)
            return self.page_cache[k]
        if not self.app.book.origin:
            return max(0, min(start, doc.page_count - 1)) if doc.page_count else 0
        if block.kind not in ("p", "heading"):  # ilustración o separador: la página del párrafo que le sigue
            if k not in self.page_cache:
                self.page_cache[k] = _epub_block_page(self.app.book, doc, k)
            return self.page_cache[k]
        if k not in self.page_cache:
            if self.file_starts is None:  # primera página de cada archivo, en orden
                self.file_starts = sorted({b.page for b in self.app.book.blocks})
            after = next((p - 1 for p in self.file_starts if p > block.page), doc.page_count)
            # desde la del párrafo anterior del mismo archivo: van en orden
            near = self.page_cache.get(k - 1, start) if k and self.app.book.blocks[k - 1].page == block.page else start
            self.page_cache[k] = next((i for i in range(near, min(after, doc.page_count))
                                       if self.find_box(doc[i], block)), start)
        return self.page_cache[k]

    def continuation(self, block):
        """Recuadro de lo que el párrafo block sigue en la página siguiente, o None si acaba en la suya."""
        doc, words = self.app.pdf_doc, convert._plain(block).split()
        if block.kind != "p" or len(words) < 6 or block.page >= doc.page_count:
            return None
        # Seis palabras del final; si lo que sigue es más corto, tres (las seis cruzan de página y no se hallan)
        hits = next((hits for tail in (" ".join(words[-6:]), " ".join(words[-3:]))
                     if (hits := doc[block.page].search_for(tail)) and not doc[block.page - 1].search_for(tail)), None)
        if not hits:
            return None
        end = max(r.y1 for r in hits if r.y0 < hits[0].y1 + 2 * hits[0].height)  # el final puede ir en dos líneas
        known, box = {w.lower() for w in words}, None
        lines = [line for b in doc[block.page].get_text("dict")["blocks"] if b["type"] == 0 for line in b["lines"]]
        for line in sorted(lines, key=lambda line: line["bbox"][1]):
            rect = pymupdf.Rect(line["bbox"])
            if rect.y0 > end:
                break
            # Desde la primera línea con las palabras del párrafo: la cabecera de la página no
            text = "".join(span["text"] for span in line["spans"]).lower().split()
            if box is None and not (text and sum(w in known for w in text) >= 0.8 * len(text)):
                continue
            box = rect if box is None else box | rect
        return box

    def pictured(self, block):
        """¿En el PDF el título es una imagen? Su recuadro no tiene texto (lo leyó el OCR) o, sin recuadro (lo
        puso el marcador del PDF, Witch 1), su texto no está en la página y la página lleva imágenes."""
        if self.app.pdf_doc is None or block.kind != "heading":
            return False
        page = self.app.pdf_doc[block.page - 1]
        if block.rect:
            return not page.get_text("text", clip=pymupdf.Rect(block.rect)).strip()
        words = convert._plain(block).split()[:4]
        return bool(words and page.get_images() and not page.search_for(" ".join(words)))

    def show_page(self, index):
        """Dibuja la página index (desde 0) del PDF al ancho del panel por el zoom, con self.box recuadrado; si el
        párrafo sigue en la siguiente (self.more), esa va debajo con su trozo recuadrado."""
        page = self.app.pdf_doc[index]
        self.page, self.shown = index, ("page", index + 1)
        zoom = self.panel_width() / page.rect.width * self.pdf_zoom
        # MuPDF no hace imágenes enormes («Overly large image»): una página muy alta y estrecha, o el panel muy
        # ancho con el zoom al máximo, daba «Algo falló»; se dibuja a lo más PAGE_PIXELS
        zoom = self.page_zoom = min(zoom, (PAGE_PIXELS / max(1.0, page.rect.width * page.rect.height)) ** 0.5)
        matrix = pymupdf.Matrix(zoom, zoom)

        def mark(box, top=0):
            box = box * zoom
            return QRectF(box.x0 - 3, top + box.y0 - 3, box.width + 6, box.height + 6), MARK_COLORS["current"]

        marks = [mark(self.box)] if self.box else []
        image = qtk.qimage(_page_pixmap(page, matrix, self.side_dark))
        self.below = None  # (página de debajo, dónde empieza en píxeles)
        if self.more and self.more[0] == index + 1:
            second = qtk.qimage(_page_pixmap(self.app.pdf_doc[index + 1], matrix, self.side_dark))
            top = image.height() + PAGE_GAP
            both = QImage(max(image.width(), second.width()), top + second.height(), QImage.Format.Format_ARGB32)
            both.fill(Qt.GlobalColor.transparent)
            painter = QPainter(both)
            painter.drawImage(0, 0, image)
            painter.drawImage(0, top, second)
            painter.end()
            image, self.below = both, (index + 1, top)
            marks.append(mark(self.more[1], top))
        self.canvas.setFixedSize(image.width(), image.height())
        self.canvas.show_image((image.width(), image.height()), image, marks)
        if self.box:  # el párrafo a la vista aunque la página no quepa
            self.scroll.ensureVisible(int(self.box.x0 * zoom), int((self.box.y0 + self.box.y1) / 2 * zoom), 40,
                                      self.scroll.viewport().height() // 3)
        if not self.scroll.isHidden():  # con la pestaña EPUB u hoja web a la vista, la etiqueta es la suya
            self.page_label.setText(f"Página {index + 1} de {self.app.pdf_doc.page_count}")

    def put(self, pix, marks=()):
        """Dibuja el pixmap en el panel, a su tamaño (con scroll si no cabe)."""
        image, self.below = qtk.qimage(pix), None
        self.canvas.setFixedSize(image.width(), image.height())
        self.canvas.show_image((image.width(), image.height()), image, marks)

    def on_canvas_event(self, event):
        """Clic en la página del panel: la hoja va a ese párrafo; Ctrl+C copia el recuadrado; clic derecho, el menú."""
        kind = event.type()
        if kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
            self.pick_source(event.position().toPoint())
        elif kind == QEvent.Type.ContextMenu:
            self.pick_source(event.pos())
            self.source_menu(event.pos()).popup(event.globalPos())
            return True
        elif kind == QEvent.Type.KeyPress and event.matches(QKeySequence.StandardKey.Copy):
            if self.shown and self.shown[0] == "image":
                self.copy_image(pymupdf.Pixmap(self.app.book.blocks[self.shown[1]].image))
            elif self.box:
                self.copy_text(self.source_text())
            return True
        return False

    def source_point(self, pos):
        """(página desde 0, punto en ella) bajo pos del panel; None si el panel no muestra una página."""
        if not self.shown or self.shown[0] != "page":
            return None
        index, y = self.page, pos.y()
        if self.below and y >= self.below[1]:
            index, y = self.below[0], y - self.below[1]
        return index, pymupdf.Point(pos.x() / self.page_zoom, y / self.page_zoom)

    def pick_source(self, pos):
        """La hoja al párrafo o título del libro bajo pos, si lo hay en la página mostrada; también el que viene de
        la página anterior y sigue arriba de esta."""
        spot = self.source_point(pos)
        if spot is None:
            return
        index, point = spot
        page, blocks = self.app.pdf_doc[index], self.app.book.blocks
        if self.app.book.origin:  # un EPUB: el párrafo cuyo texto lleva la línea pulsada
            every = page.get_text("words")  # (x0, y0, x1, y1, palabra, bloque, línea, n)
            hit = min(every, key=lambda w: abs((w[1] + w[3]) / 2 - point.y), default=None)
            line = [w for w in every if hit and w[5:7] == hit[5:7]]  # la línea más cercana al clic, entera
            words = " ".join(w[4] for w in sorted(line, key=lambda w: w[0])[:5])
            if words:
                found = [k for _, start, end, _ in self.sections for k in range(start, end)
                         if blocks[k].kind in ("p", "heading") and blocks[k].page <= index + 1
                         and words in " ".join(convert._plain(blocks[k]).split())]
                # del archivo de esa página (el de primera página más alta); si la línea se repite («—Sí.»), el que
                # en esta página se recuadra donde se pulsó
                found = [k for k in found if blocks[k].page == max(blocks[j].page for j in found)]
                k = next((k for k in found if (box := self.find_box(page, blocks[k]))
                          and (box + (-4, -4, 4, 4)).contains(point)), found[0] if found else None)
                if k is not None:
                    self.page_cache[k] = index
                    self.go_block(k)
            return
        last = None  # último párrafo de la página anterior: puede seguir en esta
        for _, start, end, _ in self.sections:
            for k in range(start, end):
                block = blocks[k]
                if block.page == index and block.kind == "p":
                    last = k
                if block.page == index + 1 and block.kind in ("p", "heading"):
                    box = pymupdf.Rect(block.rect) if block.rect else self.find_box(page, block)
                    if box and (box + (-4, -4, 4, 4)).contains(point):
                        self.go_block(k)
                        return
        if last is not None:
            box = self.continuation(blocks[last])
            if box and (box + (-4, -4, 4, 4)).contains(point):
                self.go_block(last)

    def box_text(self, index, box):
        """Texto del PDF en la franja de box de la página index (a lo ancho de la página: la primera línea del
        párrafo puede ser más corta que las demás), en una línea y sin los guiones de partición."""
        page = self.app.pdf_doc[index]
        clip = pymupdf.Rect(0, box.y0 - 1, page.rect.width, box.y1 + 1)
        return " ".join(page.get_text("text", clip=clip, flags=pymupdf.TEXTFLAGS_TEXT | pymupdf.TEXT_DEHYPHENATE).split())

    def source_text(self):
        """Texto del párrafo recuadrado, con lo que sigue en la página siguiente."""
        parts = [(self.page, self.box)] if self.box else []
        if self.below and self.more:
            parts.append(self.more)
        return " ".join(self.box_text(index, box) for index, box in parts)

    def source_menu(self, pos):
        """Menú del clic derecho en el panel: copiar, nunca cambiar, el texto o la imagen del original."""
        menu = QMenu(self.canvas)
        if self.shown and self.shown[0] == "image":
            menu.addAction("Copiar imagen", lambda: self.copy_image(
                pymupdf.Pixmap(self.app.book.blocks[self.shown[1]].image)))
            return menu
        spot = self.source_point(pos)
        if spot is None:
            return menu
        index, point = spot
        page = self.app.pdf_doc[index]
        text = self.source_text()
        copy = menu.addAction("Copiar texto del párrafo\tCtrl+C", lambda: self.copy_text(text))
        copy.setEnabled(bool(text))
        menu.addAction("Copiar texto de la página", lambda: self.copy_text(page.get_text("text").strip()))
        # La imagen bajo el puntero; en un título hecho imagen, su recuadro
        spot = next((pymupdf.Rect(info["bbox"]) for info in page.get_image_info()
                     if pymupdf.Rect(info["bbox"]).contains(point)), None)
        if spot is None and self.box and not text and index == self.page:
            spot = self.box
        menu.addSeparator()
        if spot is not None:
            spot = spot & page.rect  # nuevo Rect: &= cambiaría self.box
            menu.addAction("Copiar imagen", lambda: self.copy_image(page.get_pixmap(matrix=pymupdf.Matrix(3, 3),
                                                                                     clip=spot)))
        menu.addAction("Copiar la página como imagen",
                       lambda: self.copy_image(page.get_pixmap(matrix=pymupdf.Matrix(2, 2))))
        return menu

    def copy_text(self, text):
        QApplication.clipboard().setText(text)
        self.note.setText("Texto del original copiado")

    def copy_image(self, pix):
        QApplication.clipboard().setImage(qtk.qimage(pix))
        self.note.setText("Imagen del original copiada")

    @staticmethod
    def find_box(page, block):
        """Recuadro del párrafo en su página, de sus 6 primeras palabras a sus 6 últimas. None si el texto no
        aparece tal cual (palabra partida con guion en el PDF, párrafo ya editado)."""
        text = _source_plain(block)
        words = (text if page.parent.is_pdf else text.translate(convert.PREVIEW_TABLE)).split()  # EPUB: «・» es «·»
        if convert.CJK.search(text):  # japonés: sin espacios, el párrafo entero era una «palabra» que cruza líneas
            return _cjk_box(page.parent, page.number, "".join(words))
        hits = []
        for r in page.search_for(" ".join(words[:6])) if words else []:
            # letra a letra cuando cambia la fuente («※ · ※»: de reserva cada uno): los trozos seguidos, uno
            if hits and abs(r.x0 - hits[-1].x1) < 1 and r.y0 < hits[-1].y1 and r.y1 > hits[-1].y0:
                hits[-1] |= r
            else:
                hits.append(r)
        if not hits or (len(hits) > 1 and len(words) <= 6):  # línea corta repetida ("—Sí."): no se sabe cuál
            return None
        box = hits[0]
        tail = [r for r in page.search_for(" ".join(words[-6:])) if r.y0 >= box.y0]
        for n, r in enumerate(tail):  # unas palabras que cruzan de línea dan una pieza por línea
            if n and r.y0 > box.y1 + r.height:  # otra aparición más abajo
                break
            box |= r
        # Todo el ancho de sus líneas: la primera (sangrada) y la última pueden ser más cortas que las de en medio
        top, bottom = box.y0, box.y1
        for x0, y0, x1, y1, *_ in page.get_text("words"):
            middle = (y0 + y1) / 2
            if top <= middle <= bottom:
                box |= pymupdf.Rect(x0, y0, x1, y1)
        return box
