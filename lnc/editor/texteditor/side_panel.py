"""Vistas laterales del PDF y del EPUB."""

import contextlib
import copy
import html
import io
import re
import time
import traceback
import zipfile
from pathlib import Path

import pymupdf
from PySide6.QtCore import QEvent, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QKeySequence, QPainter, QPalette, QTextCursor
from PySide6.QtWidgets import QApplication, QMenu, QSlider, QWidget

from lnc.motor import convert
from lnc.editor import editor
from lnc.motor import faithful
from lnc.qt import qtk
from lnc.util import sidefiles
from lnc.qt import theme
from lnc.qt.qtk import button as _button, label as _label, row as _row
from lnc.ventana.pages import (
    DEVICES,
    cjk_box as _cjk_box,
    epub_block_page as _epub_block_page,
    page_pixmap as _page_pixmap,
)
from lnc.ventana.pages import source_plain as _source_plain
from lnc.qt.theme import MARK_COLORS

from .settings import PAGE_GAP, PAGE_PIXELS, WEB_TAB
from .web import websheet_text_file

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


def _zoom_bar(target, low, high, step, value, on_change, width=140, min_width=None):
    """Control común de zoom «− [deslizador] + N %» para la hoja y el panel derecho del editor."""
    box = QWidget()
    slider = QSlider(Qt.Orientation.Horizontal)
    slider.setMinimumWidth(width if min_width is None else min_width)
    slider.setMaximumWidth(width)
    slider.setRange(low, high)
    slider.setSingleStep(step)
    slider.setPageStep(step)
    slider.setValue(value)
    slider.setToolTip(f"Zoom {target}")
    out_btn = _button("−", lambda: slider.setValue(slider.value() - step))
    in_btn = _button("+", lambda: slider.setValue(slider.value() + step))
    out_btn.setToolTip(f"Reducir zoom {target}")
    in_btn.setToolTip(f"Aumentar zoom {target}")
    label = _label(f"{slider.value()} %", "muted")
    # Del ancho de «300 %»: al pasar de 100 % a 90 % la barra no cambia de ancho ni mueve los botones
    label.setMinimumWidth(label.fontMetrics().horizontalAdvance("300 %") + 4)
    label.setAlignment(Qt.AlignmentFlag.AlignCenter)
    slider.valueChanged.connect(on_change)
    box.setLayout(_row(out_btn, slider, in_btn, label, spacing=theme.SPACE["gap"]))
    box.out_btn, box.slider, box.in_btn, box.label = out_btn, slider, in_btn, label
    return box


class SidePanelMixin:
    """Dibuja el original y la vista del EPUB."""

    def page_starts(self):
        """{página del PDF: primer bloque que empieza en ella}, solo de lo que sale en los capítulos."""
        starts = {}
        for _, start, end, _ in self.sections:
            for k in range(start, end):
                starts.setdefault(self.app.book.blocks[k].page, k)
        return starts

    def show_side(self, index):
        """Pestaña del panel: «Original» (la página de origen), «EPUB» (el capítulo como saldrá) u «Hoja web» (el
        capítulo con el aspecto del libro, editable)."""
        web, sheet_web = index == 1 and self.side_web is not None, index == WEB_TAB and self.web is not None
        flushing = self.web is not None and self.web_on and not sheet_web
        if self.web is not None:
            if flushing:  # lo escrito en la web pasa a la hoja antes de dibujar la pestaña nueva
                if self.leaving is None:
                    self.leaving = []

                def after_leave():
                    self.web_done()
                    waiting, self.leaving = self.leaving or [], None
                    for name, args in waiting:
                        self.do(name, *args)
                    if self.closed:
                        return
                    if self.web_shown():
                        self.draw_web()
                    elif not self.web_tab():
                        self.drawn = None
                        self.draw_source()
                        self.update_status()
                self.flush_web(after_leave)
            self.web_box.setVisible(sheet_web)
            self.app.settings["editor_web"] = sheet_web  # la próxima vez, el editor abre con la misma pestaña
            self.app.save_settings()
        self.scroll.setVisible(not web and not sheet_web)
        if self.side_web is not None:
            self.epub_box.setVisible(web)
            self.device_box.setVisible(web)
            if not web:
                self.overflow_btn.hide()
                self.epub_overflows = 0
        # «Título en imagen» solo guarda su hueco en «Original» para no estrechar el selector de lector en «EPUB»
        policy = self.source_note.sizePolicy()
        retain = not web and not sheet_web
        if policy.retainSizeWhenHidden() != retain:
            policy.setRetainSizeWhenHidden(retain)
            self.source_note.setSizePolicy(policy)
        if not retain:
            self.source_note.hide()
        zoom = self.web_zoom if sheet_web else self.epub_zoom if web else round(self.pdf_zoom * 100)
        self.side_zoom.blockSignals(True)
        self.side_zoom.setValue(zoom)
        self.side_zoom.blockSignals(False)
        self.zoom_label.setText(f"{zoom} %")
        if sheet_web:
            self.page_label.setText("")
            self.refresh_web()
        elif flushing:
            return
        elif web:
            self.draw_web()
        else:
            self.drawn = None  # el cursor pudo moverse con otra pestaña a la vista: su página de ahora
            self.draw_source()
            self.update_status()

    def draw_web(self, text=None):
        """El capítulo de la hoja escrito como irá al EPUB (con lo cambiado y sin guardar) y dibujado por Chromium en
        el tamaño del dispositivo de la ventana, en la página del párrafo del cursor. Con la hoja web, lo escrito en
        ella (text)."""
        if self.closed or not self.web_shown() or not self.current or self.current[0] < 0:
            return
        if self.web_on and text is None:
            self.web.call("dump", done=lambda d: self.draw_web(self.web_text(d) or editor.dump(self.sheet.document())))
            return
        from lnc.editor import webview
        book, (start, end) = self.app.book, self.current
        self.epub_drawn, self.epub_stale = self.sheet.all_lines(), False  # lo escrito después lo pone patch_epub
        text = "\n\n".join(line for lines in self.epub_drawn for line in lines) if text is None else text
        draft = copy.copy(book)  # el libro con este capítulo como está en la hoja; el de la ventana no se toca
        draft.blocks, draft.candidates = list(book.blocks), list(book.candidates)
        try:
            convert.edit_section(draft, start, end, text, editor.objects.IMAGES, exact=True)
            stop = end + len(draft.blocks) - len(book.blocks)
            # Con un EPUB, también el archivo de sus notas (notas.xhtml): sin él, la vista previa quitaba el enlace de
            # cada llamada y la nota emergente no salía
            here = book.blocks[start].src[0] if book.origin and book.blocks[start].src else ""
            wanted = {faithful._resolve(here, m[1]) for m in re.finditer(r'href="([^"#:]+)#', text)} - {here}
            notes = [b for b in book.blocks if here and b.src and b.src[0] in wanted]
            part = convert.Book(book.title, "", book.cover, draft.blocks[start:stop] + notes, [], origin=book.origin,
                                vertical=book.vertical)
            first = part.blocks[0] if part.blocks else None
            chapters = [(0, self.app.tree.set(str(start), "title") if self.app.tree.exists(str(start))
                         else convert._plain(first))] if first is not None and first.kind == "heading" else []
            options = self.app.write_options([])
            options.update(shrink=False, trim=False, epub2=False, credits=False, contents=False, synopsis=False,
                           logo="", kepub=False, preview=True, stamp=True)
            convert.write_epub(part, chapters, self.web_path, **options)
            data = Path(self.web_path).read_bytes()
            path, override = webview.section_path(data), None
            # Un capítulo de varios archivos (portadilla de página fija y texto, como en los EPUB de Kadokawa): todos
            # en una página, sobre el de texto, que trae su hoja de estilo
            mine = {b.src[0] for b in part.blocks[:stop - start] if b.src}
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                _, _, items, order, _ = faithful.package(z)
                spine = [items[i][0] for i in order if "html" in items[i][1] and items[i][0] in mine]
                base = websheet_text_file(part.blocks[:stop - start])
                if len(spine) > 1 and base in spine:
                    files = {name: z.read(name) for name in spine}
                    path, override = base, {base: webview.merge_files(files, spine, base)}
        except Exception:
            sidefiles.log_error(traceback.format_exc())
            self.page_label.setText("Sin vista del EPUB")
            return
        self.fit_epub_box()
        if self.epub_device in DEVICES:
            width, height = DEVICES[self.epub_device]
            size = (round(width * 16 / 11), round(height * 16 / 11))
        else:
            size = None
        with contextlib.suppress(KeyError, zipfile.BadZipFile):
            self.note_scripts((override or {}).get(path) or zipfile.ZipFile(io.BytesIO(data)).read(path))
        self.side_web.show_file(data, path, size, self.side_dark, override=override)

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
        loads = self.side_web.loads

        def show(count):
            if self.closed or not self.web_shown() or self.side_web.loads != loads:
                return
            self.epub_overflows = count
            if count > 0:
                word = "1 elemento se sale del ancho" if count == 1 else f"{count} elementos se salen del ancho"
                self.overflow_btn.setText(f"{theme.ICONS['warn']} {word}")
                self.overflow_btn.show()
            else:
                self.overflow_btn.hide()

        self.side_web.overflows(show, color=theme.colors(self.side_dark)["warn"])

    def goto_epub_overflow(self):
        """Desplaza la vista EPUB hasta el primer elemento que se sale del ancho."""
        if self.web_shown():
            self.side_web.goto_overflow(0)

    def note_scripts(self, page):
        """La vista no ejecuta el JavaScript del libro (seguridad): si el capítulo lo trae, se dice una vez, para que
        nadie crea que el EPUB lo perdió (lo conserva)."""
        told = self.__dict__.setdefault("scripts_told", set())
        if page and re.search(rb"<script\b", page, re.I) and self.current not in told:
            told.add(self.current)
            self.tell("Este capítulo trae JavaScript: la vista previa no lo ejecuta, por seguridad; el EPUB lo conserva")

    def mark_epub(self):
        """Pestaña EPUB: el párrafo del cursor recuadrado como en el panel del original, y a la vista. Se busca por sus
        letras (un párrafo repetido, por su orden); una ilustración, por su número en el capítulo."""
        if not self.web_shown():
            return
        block = self.sheet.textCursor().block()
        starts = self.line_starts()
        start, count = starts[block.blockNumber()] if block.blockNumber() < len(starts) else (0, 0)
        line = start if count else -1  # con un PDF, la vista va sellada por líneas (convert._stamp): sin adivinar
        before = [b for b in self.blocks() if b.blockNumber() < block.blockNumber()]
        if self.drawn_object(block):  # ilustración o separador dibujado: el n.º tal de las imágenes
            self.side_web.mark("", MARK_COLORS["current"], image=sum(1 for b in before if self.drawn_object(b)),
                               line=line)
            return
        if not block.text().strip():  # una línea vacía: nada que recuadrar
            self.side_web.mark(None, MARK_COLORS["current"], line=line)
            return
        words, nth = self.epub_key(block, before)
        self.side_web.mark(words, MARK_COLORS["current"], nth, line=line)

    def line_starts(self):
        """[(primera línea, cuántas)] de cada párrafo de la hoja en el capítulo que escribe draw_web: edit_section
        hace un bloque de cada línea con texto, y convert._stamp sella su elemento con ese n.º. Con los mismos
        párrafos que cuando se dibujó, los de entonces: la vista es esa hasta que se rehaga."""
        lines = self.sheet.all_lines()
        drawn = self.epub_drawn if self.epub_drawn is not None and len(self.epub_drawn) == len(lines) else lines
        starts, j = [], 0
        for chunk in drawn:
            count = sum(1 for line in chunk for part in line.splitlines() if part.strip())
            starts.append((j, count))
            j += count
        return starts

    def epub_line(self, j):
        """Clic en la línea j de la pestaña EPUB sellada (convert._stamp): la hoja va a su párrafo."""
        if self.web_on:  # lo escrito en la web, antes a la hoja
            self.flush_web(lambda: (self.web_done(), self.epub_line(j)))
            return
        n = next((n for n, (start, count) in enumerate(self.line_starts()) if start <= j < start + count), None)
        block = self.sheet.document().findBlockByNumber(n) if n is not None else None
        if self.current and self.current[0] >= 0 and block is not None and block.isValid():
            self.sheet.setTextCursor(QTextCursor(block))
            self.sheet.ensureCursorVisible()

    @staticmethod
    def epub_letters(block):
        """Solo las letras del párrafo: comillas, rayas, notas «01» y <br/> cambian en el EPUB."""
        return "".join(c for c in editor.NOTE.sub("", block.text()).lower() if c.isalpha())

    def epub_key(self, block, before):
        """(letras, n.º) con que la pestaña EPUB encuentra el párrafo block (webview.FIND_JS): un trozo de sus letras
        y cuántos de los de antes (before) también lo tienen."""
        letters = self.epub_letters
        # un separador escrito («※ ・ ※») no tiene letras: se cuenta entre los párrafos sin ellas
        text = "" if editor.objects_of(block) else letters(block)
        words = text if len(text) <= 40 else text[len(text) // 4:][:30]  # un trozo del medio
        ghost = self.ghost_title()
        nth = sum(1 for b in before if b.text().strip() and not self.drawn_object(b) and b != ghost
                  and (words in letters(b) if words else not letters(b)))
        return words, nth

    def ghost_title(self):
        """Primer párrafo de la hoja si es el título sintético de un EPUB de entrada (el nombre de la sección, que no
        se escribe): la pestaña EPUB no lo tiene y contarlo llevaba «「ま──」» a la siguiente «ま» del capítulo."""
        start = self.current[0] if self.current else -1
        title = self.app.book.blocks[start] if start >= 0 else None
        if title is None or title.kind != "heading" or not title.src or title.src[1] >= 0:
            return None
        first = self.sheet.document().firstBlock()
        return first if self.epub_letters(first) == "".join(c for c in convert._plain(title).lower() if c.isalpha()) \
            else None

    def tag_epub(self):
        """Tras dibujar la pestaña EPUB: cada párrafo suyo con su n.º en la hoja (webview.TAG_JS), y cómo era cada
        párrafo entonces: lo que se escriba luego va al suyo al momento (patch_epub)."""
        blocks = list(self.blocks())
        # como epub_key, con las letras de cada párrafo una sola vez: párrafo a párrafo tardaba segundos
        ghost = self.ghost_title()
        shown = [bool(b.text().strip()) and not self.drawn_object(b) and b != ghost for b in blocks]
        letters = [self.epub_letters(b) if on else "" for b, on in zip(blocks, shown)]
        starts = self.line_starts()
        items = []
        for n, block in enumerate(blocks):
            if not shown[n]:
                continue
            text = "" if editor.objects_of(block) else letters[n]
            words = text if len(text) <= 40 else text[len(text) // 4:][:30]
            nth = sum(1 for k in range(n) if shown[k] and (words in letters[k] if words else not letters[k]))
            items.append([n, words, nth, starts[n][0] if n < len(starts) and starts[n][1] else -1])
        self.side_web.tag(items)
        self.epub_lines = self.epub_drawn or self.sheet.all_lines()
        self.patch_epub()  # lo escrito mientras se dibujaba

    def patch_epub(self):
        """Lo escrito, en su párrafo de la pestaña EPUB al momento (sin rehacer el capítulo, que tarda): cada párrafo
        de la hoja que cambió desde que se dibujó, como irá (reemplazos y tipografía). Con párrafos de más o de menos
        espera a draw_web."""
        if not self.web_shown() or self.epub_lines is None:
            return
        lines = self.sheet.all_lines()
        if len(lines) != len(self.epub_lines):
            self.epub_stale = True
            return
        typography, rules = self.app.typography_var.get(), convert._rules(self.app.replacements)
        whole, patched = True, False  # todo puesto tal cual irá: no hace falta rehacer el capítulo al parar
        for k, (old, new) in enumerate(zip(self.epub_lines, lines)):
            if old is new or old == new:
                continue
            patched = True
            if len(new) != 1 or convert.TOKEN.fullmatch(new[0].strip()) or convert.PICTURE.fullmatch(new[0].strip()):
                whole = False
                continue
            whole = (whole and "[Nota:" not in new[0]
                     and convert.split_prefix(new[0])[0] == convert.split_prefix((old or [""])[0])[0])
            html = convert._replace(convert._inline(convert.split_prefix(new[0])[1]), rules) if rules else                 convert._inline(convert.split_prefix(new[0])[1])
            self.side_web.patch(k, convert._typography(html) if typography else html,
                                lambda: self.later("web", 300, self.draw_web))  # sin su párrafo: se rehace
        self.epub_lines = lines
        self.epub_stale = self.epub_stale or not whole  # hasta que draw_web lo rehaga
        if patched:
            self.later("overflow", 250, self.check_epub_overflows)
        if patched and not self.epub_stale and "web" in self.pending:  # el capítulo rehecho saldría igual: se ahorra (bloqueaba la ventana)
            qtk.cancel(self.pending.pop("web"))

    def drawn_object(self, block):
        """¿El párrafo de la hoja es una ilustración o un separador dibujado (una imagen en el EPUB)?"""
        for name in editor.objects_of(block):
            kind, _, n = name.partition(" ")
            if kind in ("Ilustración", "Imagen") or (kind == "Separador" and not n.isdigit()) or (
                    kind == "Separador" and n.isdigit() and int(n) < len(self.app.book.blocks)
                    and self.app.book.blocks[int(n)].image):
                return True
        return False

    def epub_picked(self, n):
        """Clic en la imagen n.º n de la pestaña EPUB: la hoja va a la ilustración (o separador dibujado) n.º n."""
        if self.web_on:
            self.flush_web(lambda: (self.web_done(), self.epub_picked(n)))
            return
        found = [b for b in self.blocks() if self.drawn_object(b)]
        if self.current and self.current[0] >= 0 and found:
            self.sheet.setTextCursor(QTextCursor(found[min(n, len(found) - 1)]))
            self.sheet.ensureCursorVisible()

    def epub_clicked(self, text):
        """Clic en un párrafo de la pestaña EPUB: la hoja va al párrafo con ese texto (el más cercano al cursor, si
        se repite), y con ella el original, la hoja web y el código. La limpieza tipográfica cambia comillas y rayas:
        se compara sin ellas."""
        def bare(s):
            return re.sub(r"[\W_]+", " ", s).strip().lower()
        def symbols(b):  # un separador escrito, por sus símbolos: «※ ・ ※» no tiene letras
            names = editor.objects_of(b)
            k = int(names[0].split()[-1]) if names and names[0].startswith("Separador ") else -1
            return "".join(convert._plain(self.app.book.blocks[k]).split()) if 0 <= k < len(self.app.book.blocks) \
                else ""
        want, signs = bare(text)[:60], "".join(text.split())
        if not (want or signs) or not self.current or self.current[0] < 0:
            return
        if self.web_on:  # lo escrito en la web, antes a la hoja
            self.flush_web(lambda: (self.web_done(), self.epub_clicked(text)))
            return
        here = self.sheet.textCursor().blockNumber()
        found = [b for b in self.blocks() if want and bare(b.text())[:60] == want]
        if not found and not want:
            found = [b for b in self.blocks() if symbols(b) == signs or "".join(b.text().split()) == signs]
        if not found:
            found = [b for b in self.blocks() if len(want) > 12 and want[:30] in bare(b.text())]
        if found:
            block = min(found, key=lambda b: abs(b.blockNumber() - here))
            self.sheet.setTextCursor(QTextCursor(block))
            self.sheet.ensureCursorVisible()

    def blocks(self):
        b = self.sheet.document().firstBlock()
        while b.isValid():
            yield b
            b = b.next()

    def follow_cursor(self):
        """El párrafo del cursor de la hoja (o del código), en las otras vistas: recuadrado en el EPUB y con la banda
        de la hoja en la hoja web (cuando no se escribe en ella: entonces la pone su propio cursor)."""
        if self.closed:
            return
        self.mark_epub()
        lines, h, f = self.code_parts() if self.code.isVisible() else ([], 0, 0)
        if self.code.isVisible() and "\n".join(lines[h:f]) == self.code_text:  # sin editar: las líneas casan
            block = self.code.document().findBlockByNumber(h + self.web_index(self.sheet.textCursor().block()))
            if block.isValid() and block != self.code.textCursor().block():
                self.code.setTextCursor(QTextCursor(block))
                self.code.centerCursor()
        if self.web_tab() and not self.web_on and self.web.loaded:
            self.web.call("here", self.web_index(self.sheet.textCursor().block()), True, self.here_color())

    def here_color(self):
        """La banda del párrafo del cursor de la hoja (Sheet.paintEvent), en CSS."""
        c = QApplication.palette().color(QPalette.ColorRole.Highlight)
        return f"rgba({c.red()},{c.green()},{c.blue()},0.1)"

    def step_page(self, delta):
        """◀ ▶ bajo el PDF: la hoja va al primer párrafo de la página anterior o siguiente (abriendo su capítulo si
        es otro) y el panel la dibuja. Las páginas sin nada del libro se saltan: no hay qué mostrar en la hoja.
        En la pestaña «EPUB», las páginas del capítulo como saldrá."""
        if self.web_shown() or self.web_tab():  # una pantalla más abajo o más arriba, como la barra
            view = self.side_web if self.web_shown() else self.web
            # Recién pasado de capítulo, la barra sigue siendo la del anterior (al final) hasta que Chromium carga el
            # nuevo: con clics rápidos cada uno saltaba otro capítulo. Hasta que llegue (3 s como mucho), se ignoran
            waiting = getattr(self, "turning", None)
            if waiting and waiting[0] is view and waiting[1] == view.loads and time.monotonic() - waiting[2] < 3:
                return
            bar = view.bar
            if bar.value() >= bar.maximum() if delta > 0 else bar.value() <= 0:  # al final: el capítulo de al lado
                before = self.current
                self.step_section(delta, at_end=delta < 0)
                if self.current != before:
                    self.turning = (view, view.loads, time.monotonic())
            else:
                view.step(delta)
            return
        if self.app.book.origin and self.app.pdf_doc is not None:
            # Un EPUB: sus bloques solo saben la primera página de su archivo, y con ella ◀ ▶ saltaban de capítulo
            order = [k for _, start, end, _ in self.sections for k in range(start, end)]
            k = self.source_block()
            here, i = self.source_page(k), order.index(k) if k in order else 0
            ahead = order[i + 1:] if delta > 0 else order[i - 1::-1] if i else []
            target = next((j for j in ahead if (self.source_page(j) > here if delta > 0
                                                else self.source_page(j) < here)), None)
            if target is not None and delta < 0:  # al primer párrafo de esa página
                n = order.index(target)
                while n and self.source_page(order[n - 1]) == self.source_page(target):
                    n -= 1
                target = order[n]
            if target is not None:
                self.go_block(target)
            return
        here, starts = self.app.book.blocks[self.source_block()].page, self.page_starts()
        pages = [p for p in starts if (p > here if delta > 0 else p < here)]
        if pages:
            self.go_block(starts[min(pages) if delta > 0 else max(pages)])

    def go_block(self, k):
        """La hoja al párrafo del bloque k, abriendo su capítulo si es otro, y el panel lo dibuja."""
        bounds = next(s[1:3] for s in self.sections if s[1] <= k < s[2])
        if bounds != self.current and self.web_on:  # la hoja web se vuelve a cargar en ese párrafo (web_ready)
            self.open_section(*bounds, k)
            return
        if bounds != self.current:
            self.open_section(*bounds)
        self.sheet.goto_source(k)
        self.sheet.ensureCursorVisible()
        self.draw_source()  # sin esperar a la pausa del cursor: el clic se ve al momento
        if self.web_on:
            self.web.call("goHome", self.web_index(self.sheet.textCursor().block()))

    def on_panel_event(self, event):
        """Ctrl+rueda amplía la página; al cambiar el tamaño del panel se vuelve a ajustar."""
        if event.type() == QEvent.Type.Wheel and event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom(25 if event.angleDelta().y() > 0 else -25)
            return True
        if event.type() == QEvent.Type.Resize:
            self.later("panel", 80, self.redraw)
        return False

    def set_side_zoom(self, percent):
        """Aplica el porcentaje del deslizador del panel a la pestaña activa (original, EPUB u hoja web)."""
        self.zoom_label.setText(f"{percent} %")
        if self.web_tab():
            self.web_zoom = percent
            self.web.scale = percent / 100
            self.web.fit()
            return
        if self.web_shown():
            self.epub_zoom = percent
            self.side_web.scale = percent / 100
            self.side_web.fit()
            self.later("overflow", 150, self.check_epub_overflows)
            return
        self.pdf_zoom = percent / 100
        self.redraw()

    def zoom(self, delta):
        """−, + y Ctrl+rueda del panel: el zoom de la pestaña a la vista (original, EPUB u hoja web)."""
        now = self.web_zoom if self.web_tab() else self.epub_zoom if self.web_shown() else round(self.pdf_zoom * 100)
        target = min(300, max(50, now + delta))
        if self.side_zoom.value() != target:
            self.side_zoom.setValue(target)
        else:
            self.set_side_zoom(target)

    def sync_side_dark(self, on):
        """Aplica el ajuste «Vistas en oscuro» de la ventana principal al panel sin sobreescribir editor_dark."""
        self.dark_box.blockSignals(True)
        self.dark_box.setChecked(on)
        self.dark_box.blockSignals(False)
        self.set_side_dark(on, save=False)

    def set_side_dark(self, on, save=True):
        """Modo oscuro de las vistas del panel: se vuelven a dibujar el original y el EPUB, y la hoja web lo pone."""
        self.side_dark = on
        if save:
            self.app.settings["editor_dark"] = on
            self.app.save_settings()
        self.drawn = None
        self.redraw()
        if self.web_shown():
            self.draw_web()
        if self.web is not None:
            self.web.set_dark(on or self.app.dark)  # con el tema oscuro, la hoja web nunca en blanco
            if self.web.loaded:
                self.web_marks()  # lo quitado con ilustraciones es una imagen: con la letra del modo nuevo

    def show_web_page(self, view):
        """«Página n de m» de la pestaña EPUB u hoja web: lo que cabe en la vista es una página."""
        self.page_label.setText(f"Página {view.page_ + 1} de {view.pages}")

    def redraw(self):
        """Vuelve a dibujar lo que muestra el panel con su tamaño y zoom de ahora."""
        if self.shown and self.shown[0] == "image":
            self.drawn = None
            self.draw_source()
        elif self.shown:
            self.show_page(self.page)

    def panel_width(self):
        return max(200, self.scroll.viewport().width() - 4)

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
        if self.scroll.isHidden():  # con la pestaña EPUB u hoja web: su «Página n de m» no es la del PDF
            self.drawn = None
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
            self.canvas.show_blank(size, "Sin el PDF original no se puede mostrar la página",
                                   theme.colors(self.app.dark))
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
            # trozo también se recuadra. En un EPUB las páginas son de MuPDF, no del libro: no se busca
            more = None if self.app.book.origin else self.continuation(([block] + [blocks[j] for j in joined])[-1])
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
        if not self.app.book.origin or doc is None:
            return start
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
