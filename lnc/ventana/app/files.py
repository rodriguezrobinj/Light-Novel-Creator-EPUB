"""Coordina la apertura y la exportación desde la ventana."""

import contextlib
import hashlib
import html
import multiprocessing
import re
from PySide6.QtCore import QLockFile, QSize, Qt
from PySide6.QtGui import QFont, QImage, QPixmap
from PySide6.QtWidgets import QLabel, QListWidgetItem, QMenu, QSizePolicy, QVBoxLayout, QWidget
from datetime import datetime
from lnc.motor import convert
from lnc.qt import qtk, theme
from lnc.qt.qtk import StatusLabel, filedialog, messagebox, row as _row
from lnc.util import sidefiles
from lnc.util.sidefiles import APP_NAME
from lnc.ventana.rows import CUT, DROPPED, plan as _plan
from pathlib import Path
from .constants import BLOCK_TOOLS, BOOK_FIELDS, BOOK_TOOLS, EPUB_DEFAULTS, LOG, OUT_NAMES, RECENT, SERIES_VOCAB
from .conversion import (
    _all_caps,
    _analyze,
    _batch,
    _batch_partials,
    _omnibus,
    _ready,
    _write_checked,
    _write_options,
    _write_pdf,
)
from .metadata import _volume_status
from .paths import _epub_name, _has_epub, _out, _sources, _thumb_path
from .review import _inherited, _read_review, _review_path, _set_aside
from .workers import _render_thumbs


def _start_thumbs(jobs):
    """Arranca _render_thumbs; None si no se pudo (la tarjeta se queda con el icono)."""
    try:
        proc = multiprocessing.Process(target=_render_thumbs, args=(jobs,), daemon=True)
        proc.start()
        return proc
    except Exception:
        return None


class FilesMixin:
    """Abre y exporta libros, y mantiene los recientes y la carpeta vigilada."""

    def lock_book(self, path):
        """Candado del libro path para esta ventana, en la carpeta de ajustes (None: suelta el que tenga). False si
        otra ventana lo tiene abierto: las dos guardarían su revisión una encima de la otra."""
        key = hashlib.sha1(str(path).lower().encode()).hexdigest()[:16] if path else None
        if key == self.lock_key:
            return True
        lock = None
        if key:
            folder = sidefiles.SETTINGS.parent / "abiertos"
            with contextlib.suppress(OSError):
                folder.mkdir(parents=True, exist_ok=True)
            lock = QLockFile(str(folder / f"{key}.lock"))
            lock.setStaleLockTime(0)  # vale mientras viva la otra ventana; si murió de golpe, Qt lo quita
            if not lock.tryLock(0):
                if lock.error() == QLockFile.LockError.LockFailedError:
                    return False
                lock = key = None  # sin poder escribir el candado (carpeta de solo lectura), se abre igual
        if self.book_lock:
            self.book_lock.unlock()
        self.book_lock, self.lock_key = lock, key
        return True

    def open_pdf(self):
        path = filedialog.askopenfilename(
            # .doc también, como al soltarlo: read_docx explica que hay que guardarlo como .docx
            filetypes=[("PDF, EPUB o Word", "*.pdf *.epub *.docx *.doc"), ("Word", "*.docx *.doc"),
                       ("PDF", "*.pdf"), ("EPUB", "*.epub")],
            initialdir=self.settings.get("folder"),
        )
        if path:
            self.open_path(path)

    def source_name(self):
        """Nombre del original en pestañas y leyendas: «PDF», «Word» si es .docx u «Original» si es un EPUB."""
        suffix = self.pdf.suffix.lower() if self.pdf else ""
        return "Original" if suffix == ".epub" else "Word" if suffix == ".docx" else "PDF"

    def source_kind(self):
        """Formato del original para el usuario: «EPUB», «Word» o «PDF» (en «Portada: la del …»)."""
        return {"Original": "EPUB", "Word": "Word"}.get(self.source_name(), "PDF")

    def open_path(self, path):
        """Abre un PDF o un EPUB: desde el botón, el menú de recientes o arrastrado sobre el .exe."""
        if self.done:  # hay un trabajo en curso
            self.status.setText("Espera a que termine el trabajo en curso")  # doble clic en el panel de serie
            return
        if not Path(path).is_file():
            messagebox.showerror("Error", f"No se encuentra el archivo:\n{path}")
            return
        if not self.save_review() and not messagebox.askyesno(
                "Abrir", f"{self.status.text()}.\n\n¿Abrir el otro libro igual? Se pierde lo revisado en este desde la "
                         "última vez que se guardó."):
            return
        if not self.lock_book(Path(path).resolve()):
            messagebox.showerror("Abrir", f"«{Path(path).name}» ya está abierto en otra ventana de {APP_NAME}.\n\n"
                                          "Ciérralo allí para abrirlo aquí: si no, cada ventana guardaría su revisión "
                                          "encima de la de la otra.")
            return
        self.close_tools(BLOCK_TOOLS + BOOK_TOOLS)  # sin cerrar, cambiarían el libro nuevo con datos del anterior
        self.discard_spare_editor()
        path = str(Path(path).resolve())
        LOG.info("Abrir %s (%s KB)", path, Path(path).stat().st_size // 1024)
        self.settings["folder"] = str(Path(path).parent)
        keep = self.settings.get("recent_max", RECENT)
        self.settings["recent"] = [path] + [p for p in self.settings.get("recent", []) if p != path][:max(1, keep) - 1]
        self.fill_recent()
        self.pdf, self.book = Path(path), None
        self.root.setWindowTitle(f"{self.pdf.name} — {APP_NAME}")  # ya mientras se analiza
        self.tabs.setTabText(0, self.source_name())
        self.tabs.updateGeometry()
        self.pdf_caption.setText(self.source_name())
        self.tree.delete(*self.tree.get_children())
        # Nada del libro anterior bajo el esqueleto: sus miniaturas, sus leyendas y su recuento de revisados
        self.thumb_job += 1
        self.strip.clear()
        self.thumbs = {}
        self.pdf_caption.setText(self.source_name())
        self.epub_caption.setText("EPUB")
        self.tree.headerItem().setText(self.tree.columns.index("ok"), "✓")
        self.cover_thumb.clear()
        self.book_title.setText(self.pdf.stem)  # los datos del libro anterior, no: los del nuevo llegan al analizar
        self.book_line.setText("")
        self.status.setText("Analizando…")  # el resumen del libro anterior no
        self.stack.setCurrentIndex(1)
        self.run(_analyze, (path,), lambda result: self.show_book(*result), report=True)

    def show_book(self, book, twins=None, report=None, memos=None, shown=None):
        """Pone en la ventana un libro analizado. twins, report, memos y shown: sus ilustraciones repetidas, su
        informe de calidad, lo que el informe recuerda de cada párrafo y, para abrir el PDF (_analyze), la página de
        su índice impreso y los JPEG 2000 que arreglar, si ya se calcularon en el proceso de trabajo."""
        self.discard_spare_editor()
        self.book = book
        # las palabras que revisa la ortografía del editor, ya sacadas al abrirlo (era parte de lo que tardaba)
        qtk.after(1500, lambda: self.book is book and self.spell_candidates())
        LOG.info("Libro: «%s» · %d bloques · %d títulos · %d ilustraciones · %s", book.title, len(book.blocks),
                 len(book.candidates), sum(b.kind == "image" for b in book.blocks),
                 "EPUB de entrada" if book.origin else "Word (.docx)" if self.source_name() == "Word" else "PDF")
        # El análisis tal cual, para restaurar versiones sin volver a analizar: las ediciones hacen listas nuevas
        self.pristine = (list(book.blocks), list(book.candidates), book.cover)
        # Son del libro: llegan con la revisión (el glosario y los fragmentos, también heredados de otro tomo)
        self.glossary, self.tr_glossary, self.snippets, self.comments, self.alts = [], [], [], [], {}
        self.tr_notes, self.editor_at, self.work = "", None, {}
        self.editor_history = {}
        # el del proceso: sin opciones, en español y con los enlaces «lnc:cap:» mirados en los títulos del libro
        if (report is not None and not self.echoes_var.get() and self.spanish()
                and not any("lnc:cap:" in b.html for b in book.blocks)):
            self.reports[self.report_key()] = report
        if memos:
            convert.seed_report_memos(memos)
        if self.pdf_doc:
            self.pdf_doc.close()
        # vista previa, miniaturas y panel del editor
        self.pdf_doc = convert.open_pdf(self.pdf, shown["jpx"] if shown else None, memory=True,  # el archivo, libre
                                        preview=shown.get("docx") if shown else None)
        if shown:
            self.toc_memo = (self.pdf_doc, shown["toc"])
        self.stack.setCurrentIndex(1)
        self.update_chrome()
        self.save_thumb()
        self.apply_state(self.new_book_options())  # la revisión o la serie, si las hay, mandan después
        if book.origin:
            self.apply_state(EPUB_DEFAULTS)
        self.offer_original(bool(book.origin))
        self.title_var.set(book.title)
        self.author_var.set(book.author)
        self.series_var.set(book.series)
        self.volume_var.set(book.volume)
        for name in BOOK_FIELDS:
            if hasattr(self, f"{name}_var"):
                getattr(self, f"{name}_var").set(getattr(book, name))
        self.description = book.description
        self.last_problems = None  # avisos del último EPUB generado (para el panel de serie)
        self.replacements = []  # son de la serie: llegan con la revisión o heredados de otro tomo
        self.words, self.ignored, self.unknown = [], [], set()
        self.cover_choice = None
        self.cover_label.setText(f"Portada: la del {self.source_kind()}")
        if self.pdf_doc is None and self.tabs.currentIndex() in (0, 2):
            self.tabs.setCurrentIndex(1)  # la vista previa del Word falló: abrir directamente en la del EPUB
        self.edits, self.analyzed = [], len(book.blocks)
        self.fill_tree({})
        cut = convert.link_sections(book)  # publicidad del grupo: se propone quitarla
        for k in cut:
            self.set_kind(str(k), CUT)
        if twins is None:  # la misma ilustración otra vez: se propone descartarla
            twins = convert.duplicate_images(book)
        for k in twins:
            self.set_kind(str(k), DROPPED)
        self.update_reviewed()  # una vez, no por fila: recorre la lista entera
        heads = [i for i in self.tree.get_children() if self.is_title(i)]
        if self.autocase_var.get() and _all_caps([self.tree.set(i, "title") for i in heads]):
            self.fix_case()
        self.idle_text = "Selecciona un título en la lista"
        self.blank(self.pdf_view, self.idle_text)
        self.blank(self.epub_view, self.idle_text)
        self.start_thumbs()
        self.gen_btn.setEnabled(True)
        self.pdf_btn.setEnabled(True)
        self.progress.setValue(0)
        items = self.tree.get_children()
        found = len(book.candidates)
        images = sum(self.is_image(i) for i in items)
        scenes = sum(self.is_break(i) for i in items)
        dropped = sum(self.tree.set(i, "inc") == DROPPED for i in items)
        others = len(items) - found - images - scenes
        text = (convert.counted(found, "capítulo detectado", "capítulos detectados") if found
                else "No se detectaron capítulos: el EPUB tendrá una sola sección")
        text += f", {convert.counted(others, 'subtítulo')}" if others else ""
        text += (f" y {convert.counted(images, 'ilustración', 'ilustraciones')}"
                 + (f" ({convert.counted(dropped, 'descartada')})" if dropped else "") if images else "")
        text += f" · {convert.counted(len(cut), 'sección', 'secciones')} del grupo en Quitar" if cut else ""
        twins_text = convert.counted(len(twins), "ilustración repetida descartada", "ilustraciones repetidas descartadas")
        text += f" · {twins_text}" if twins else ""
        pages = [str(page) for page, _, why in book.skipped if why == convert.TOC_SKIPPED]
        if book.toc:  # el índice impreso no se copia: se usa para encontrar y comprobar los capítulos
            text += f" · índice del PDF en la página {', '.join(pages)} ({convert.counted(len(book.toc), 'título')})"
        text += f" · {convert.counted(scenes, 'separador', 'separadores')}" if scenes else ""  # al final: si no cabe, se corta esto
        if self.load_review():
            text = "Revisión anterior recuperada"
            # Serie convertida antes de traducir: este tomo ya tenía revisión, pero sin glosario ni personajes; los de
            # otro tomo valen. Lo que el tomo tenga suyo no se toca
            shared = {name: value for name, value in _inherited(self.pdf, book.series).items()
                      if name in SERIES_VOCAB and value and not getattr(self, name)}
            if shared:
                self.apply_state(shared)
                text += " · glosario y personajes de la serie tomados de otro tomo"
        elif self.pdf:
            # Del mismo PDF pero de otro análisis (otra versión del programa): los cambios de texto van por número
            # de bloque y ya no encajan, pero los datos del libro (título, serie, glosarios, portada…) sí valen
            stale = _read_review(self.pdf)
            backup = _set_aside(self.pdf)
            if backup:  # delante: si la línea no cabe, se corta el recuento y no esto
                text = f"La revisión guardada no coincide con este análisis: copia en {backup.name} · {text}"
            if stale and book.origin and not stale.get("faithful"):
                # De cuando el EPUB se leía como un PDF: sus datos y opciones eran de aquella lectura (el autor con su
                # furigana pegado, el estilo de la app). Solo vale lo de la serie
                self.apply_state({k: v for k, v in stale.items() if k in SERIES_VOCAB + ("replacements",)})
                text = ("La revisión guardada era de la lectura anterior de este EPUB"
                        + (f": queda en {backup.name}" if backup else "") + "; se conservan el glosario y los reemplazos")
            elif stale:
                self.apply_state(stale)
                self.description = stale.get("description", "")
                if stale.get("cover"):
                    try:
                        self.set_cover(stale["cover"])
                    except Exception:
                        pass  # la imagen de portada ya no existe: se queda la del PDF
                text = ("La revisión guardada no coincide con este análisis: se conservan los datos del libro"
                        + (f"; los cambios de texto y de la lista quedan en {backup.name}" if backup else ""))
            else:
                inherited = _inherited(self.pdf, book.series)
                if book.origin:  # el EPUB trae sus datos y su aspecto: de la serie, solo su vocabulario
                    inherited = {k: v for k, v in inherited.items() if k in SERIES_VOCAB + ("replacements",)}
                if book.author:
                    inherited.pop("author", None)  # el del PDF manda
                if inherited:
                    self.apply_state(inherited)
                    text += " · datos de la serie tomados de otro tomo"
        self.history = []  # lo recuperado no se deshace
        self.status.setText(text)
        self.update_header()
        self.update_cover()
        start = self.first_row()
        if start and not self.tree.selection():  # la vista previa sale sola, sin esperar a que se elija un título
            self.tree.selection_set(start)
            self.tree.see(start)

    def generate(self):
        folder = self.settings.get("out_folder") or ""
        chosen = filedialog.asksaveasfilename(filetypes=[("EPUB", "*.epub")],
                                              initialdir=folder if folder and Path(folder).is_dir() else self.pdf.parent,
                                              initialfile=_epub_name(self.out_name(), self.kepub_var.get()))
        out = _epub_name(chosen, self.kepub_var.get())  # sin extensión, o .kepub.epub para el Kobo
        if not chosen or not qtk.confirm_name(chosen, out):
            return
        if Path(out).resolve() == Path(self.pdf).resolve():  # el EPUB abierto: se lee mientras se escribe
            messagebox.showerror("Generar EPUB", "Ese es el EPUB original: elige otro nombre.")
            return
        chapters, removed, breaks = self.prepare_output()
        self.status.setText("Generando EPUB…")
        self.run(_write_checked, (self.book, chapters, out, removed, self.write_options(breaks)),
                 lambda problems: self.saved(out, problems), report=True, busy="Generando EPUB…",
                 partial=[convert.partial_path(out)])

    def fill_pdf_menu(self):
        """«PDF ▾»: el tamaño preferido (Opciones → PDF) primero."""
        labels = {"A5": "A5, para leer o imprimir", "e-reader 6″": "e-reader 6″", "A4": "A4"}
        preferred = self.pdf_size_var.get()
        self.pdf_menu.clear()
        for size in sorted(labels, key=lambda s: s != preferred):
            mark = " (preferido)" if size == preferred else ""
            self.pdf_menu.addAction(f"Generar PDF ({labels[size]}){mark}…", lambda size=size: self.generate_pdf(size))

    def generate_pdf(self, size):
        """«PDF ▾»: el libro maquetado en PDF al tamaño elegido (convert.PDF_SIZES), con las opciones del EPUB."""
        if not self.book:
            return
        chosen = filedialog.asksaveasfilename(filetypes=[("PDF", "*.pdf")], initialdir=self.pdf.parent,
                                              initialfile=f"{_out(self.pdf).name} ({size}).pdf")
        out = chosen if chosen.lower().endswith(".pdf") else chosen + ".pdf"
        if not chosen or not qtk.confirm_name(chosen, out):
            return
        if Path(out).resolve() == Path(self.pdf).resolve():  # mismo nombre que el original: lo pisaría
            messagebox.showerror("Generar PDF", "Ese es el PDF original: elige otro nombre.")
            return
        chapters, removed, breaks = self.prepare_output()
        self.status.setText(f"Generando PDF {size}…")
        options = {**self.write_options(breaks), "whole_words": self.whole_words_var.get()}  # solo el PDF
        self.run(_write_pdf, (self.book, chapters, out, removed, options, size),
                 lambda problems: self.saved(out, problems), report=True, busy="Maquetando el PDF…",
                 partial=[convert.partial_path(out)])

    def prepare_output(self):
        """Los datos de la ventana al libro y la revisión guardada antes de generar: (capítulos, quitados, separadores)."""
        for name in BOOK_FIELDS:
            if hasattr(self, f"{name}_var"):
                setattr(self.book, name, getattr(self, f"{name}_var").get().strip())
        self.book.title = self.book.title or self.pdf.stem
        self.book.description = self.description
        if self.cover_choice and self.cover_choice[0] == "text":  # con el título y la serie de ahora
            self.book.cover = convert.text_cover(self.book)
        self.save_review()
        return _plan(self.book, self.rows())

    def out_name(self):
        """Nombre que propone «Generar EPUB» (Opciones → Salida): el del PDF, el título o «Serie - Volumen N»."""
        how = self.settings.get("out_name", OUT_NAMES[0])
        title, series, volume = (self.title_var.get().strip(), self.series_var.get().strip(),
                                 self.volume_var.get().strip())
        name = (title if how == OUT_NAMES[1] else f"{series} - Volumen {volume}" if how == OUT_NAMES[2] and series
                and volume else "")
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip(" .")  # lo que Windows no deja en un nombre
        return name or _out(self.pdf).name

    def write_options(self, breaks=()):
        """Opciones de write_epub según la ventana (ver _write_options)."""
        state = {name: var.get() for name, var in self.fields().items()}
        state["replacements"], state["alts"] = self.replacements, self.alts
        return _write_options(state, breaks)

    def saved(self, out, problems=(), of_book=True):
        """El EPUB o PDF out está escrito. of_book=False (el recopilatorio): no es el libro abierto, y sus avisos y
        su versión automática no van en él."""
        self.progress.setValue(0)  # la barra llena se quedaba tras el aviso de guardado
        self.status.setText(f"Guardado: {Path(out).name}" + (" (con avisos)" if problems else ""))
        if not of_book:
            self.result_dialog(out, problems, of_book=False)
            return
        self.last_problems = list(problems)
        self.save_review()  # el panel de serie muestra los avisos del último EPUB
        kind = "PDF" if str(out).lower().endswith(".pdf") else "EPUB"
        self.add_version(f"{kind} generado · {Path(out).name}", auto=True)  # lo publicado, para compararlo luego
        self.result_dialog(out, problems)

    def fill_recent(self):
        """Menú «Recientes» y, en la pantalla vacía, una tarjeta por tomo: portada, nombre, PDF o EPUB, estado y
        fecha de la última revisión."""
        self.recent_menu.clear()
        self.recent_list.clear()
        recent = [p for p in self.settings.get("recent", []) if isinstance(p, str)]
        for path in recent:
            self.recent_menu.addAction(Path(path).name, lambda p=path: self.open_path(p))
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setToolTip(path)
            card = self.recent_card(path)
            # Ancho 0: Qt encaja la tarjeta al viewport y el título largo se recorta antes del distintivo PDF/EPUB
            item.setSizeHint(QSize(0, card.sizeHint().height()))
            self.recent_list.addItem(item)
            self.recent_list.setItemWidget(item, card)
        missing = [(p, str(_thumb_path(p))) for p in recent if p not in self.thumbs_tried and Path(p).is_file()
                   and not _thumb_path(p).is_file()]
        if missing and self.recent_thumbs is None:
            self.thumbs_tried.update(p for p, _ in missing)  # un archivo que no da miniatura no se reintenta
            self.recent_thumbs = _start_thumbs(missing)
            if self.recent_thumbs:
                qtk.after(300, self.wait_thumbs)
        self.recent_list.setVisible(bool(recent))
        self.recent_empty.setVisible(not recent)
        if not recent:
            self.recent_menu.addAction("(ninguno)").setEnabled(False)

    def recent_card(self, path):
        """Tarjeta de un tomo reciente. La portada es la miniatura guardada al abrirlo (save_thumb): abrir cada PDF
        al arrancar para sacarla sería lento."""
        path, colors = Path(path), theme.colors(self.dark)
        found = path.is_file()
        status = _volume_status(path) if found else "No se encuentra"
        color = {"EPUB generado": colors["ok"], "Sin empezar": colors["muted"], "No se encuentra": colors["warn"]}.get(
            status, theme.level_colors(self.dark)["Revisar"])
        card = QWidget()
        thumb = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        thumb.setFixedSize(44, 62)
        pixmap = QPixmap(str(_thumb_path(path))) if _thumb_path(path).is_file() else QPixmap()
        if pixmap.isNull():
            thumb.setText(theme.ICONS["doc"])
            thumb.setStyleSheet(f"font-size: 20pt; background: {colors['base']}; border: 1px solid {colors['line']};")
        else:
            thumb.setPixmap(pixmap.scaled(44, 62, Qt.AspectRatioMode.KeepAspectRatio,
                                          Qt.TransformationMode.SmoothTransformation))
        name = StatusLabel(path.stem)
        name.setToolTip(str(path))
        bold = QFont(name.font())
        bold.setWeight(QFont.Weight.DemiBold)
        name.setFont(bold)
        # Maximum + minimumSizeHint ancho 0: pegado al distintivo en títulos cortos y recortado con «…» en los largos
        name.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        suffix = path.suffix.lower()
        kind = QLabel("EPUB" if suffix == ".epub" else "WORD" if suffix == ".docx" else "PDF")  # Maryoku 01: el PDF y su EPUB, no repetidos
        kind.setStyleSheet(f"color: {colors['muted']}; border: 1px solid {colors['line']}; border-radius: 3px; "
                           "padding: 0 4px; font-size: 8pt;")
        kind.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        when = ""
        if found and _review_path(path).is_file():
            when = f" · revisado el {datetime.fromtimestamp(_review_path(path).stat().st_mtime):%d/%m/%Y}"
        state = QLabel(f'<span style="color:{color}">●</span> {html.escape(status)}{when}')
        state.setObjectName("muted")
        state.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addLayout(_row(name, kind, 1, spacing=6))
        texts.addWidget(state)
        texts.addStretch(1)
        layout = _row(thumb, texts, margins=(6, 6, 10, 6), spacing=10)
        layout.setStretch(1, 1)
        card.setLayout(layout)
        return card

    def wait_thumbs(self):
        """Al acabar las miniaturas, las tarjetas las muestran (si sigue la pantalla de inicio)."""
        if self.closed or self.recent_thumbs is None:
            return
        if self.recent_thumbs.is_alive():
            qtk.after(300, self.wait_thumbs)
            return
        self.recent_thumbs = None
        if self.book is None:
            self.fill_recent()

    def recent_context(self, pos):
        """Clic derecho en un reciente: abrir su carpeta o quitarlo de la lista (el archivo no se toca)."""
        item = self.recent_list.itemAt(pos)
        path = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not path:
            return
        menu = QMenu(self.recent_list)
        menu.addAction("Abrir carpeta", lambda: self.open_external(path, folder=True)).setEnabled(Path(path).exists())
        menu.addAction("Quitar de recientes", lambda: self.forget_recent(path))
        menu.popup(self.recent_list.viewport().mapToGlobal(pos))
        self.recent_popup = menu

    def forget_recent(self, path):
        self.settings["recent"] = [p for p in self.settings.get("recent", []) if p != path]
        self.save_settings()
        self.fill_recent()

    def save_thumb(self):
        """Miniatura de la portada del libro abierto para su tarjeta de recientes."""
        if not (self.book and self.pdf and self.book.cover):
            return
        image = QImage.fromData(self.book.cover)
        if image.isNull():
            return
        target = _thumb_path(self.pdf)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            image.scaledToHeight(124, Qt.TransformationMode.SmoothTransformation).save(str(target), "JPG", 85)
        except OSError:
            pass  # sin miniatura, la tarjeta muestra el icono

    def convert_folder(self):
        """Genera un EPUB por cada PDF de una carpeta, junto al PDF, sin revisarlos uno a uno."""
        folder = filedialog.askdirectory(initialdir=self.settings.get("folder"))
        if not folder:
            return
        self.save_review()  # el PDF abierto también se convierte con lo revisado hasta ahora
        pdfs = _sources(folder)
        existing = [p for p in pdfs if _has_epub(p)]
        if existing:
            answer = messagebox.askyesnocancel(
                "Convertir carpeta", f"{len(existing)} de {len(pdfs)} PDF ya tienen su EPUB.\n\n"
                "Sí: reemplazarlos · No: convertir solo los que faltan")
            if answer is None:
                return
            if not answer:
                pdfs = [p for p in pdfs if p not in existing]
        if not pdfs:
            messagebox.showinfo("Convertir carpeta", "No hay PDF que convertir en esa carpeta.")
            return
        options = self.new_book_options()
        self.run(_batch, ([str(p) for p in pdfs], options), lambda results: self.batch_done(results, folder),
                 report=True, busy="Convirtiendo…", partial=_batch_partials(pdfs))

    def batch_done(self, results, folder=None):
        self.progress.setValue(0)
        failed = [f"{name}: {error}" for name, error, _ in results if error]
        warned = [f"{name}: {problems[0]}" + (f" (y {len(problems) - 1} más)" if len(problems) > 1 else "")
                  for name, _, problems in results if problems]
        self.status.setText(f"{len(results) - len(failed)} de {len(results)} EPUB generados")
        if failed or warned:
            parts = (["No se pudieron convertir:\n" + "\n".join(failed)] if failed else []) + \
                    (["Generados con avisos:\n" + "\n".join(warned)] if warned else [])
            messagebox.showwarning("Convertir carpeta", "\n\n".join(parts))
        else:
            messagebox.showinfo("Convertir carpeta", f"{len(results)} EPUB generados junto a sus PDF.")
        if folder:
            self.result_dialog(folder)

    def watch_folder(self):
        """Activa o desactiva la carpeta vigilada directamente, sin pasar por Opciones."""
        if self.watch:
            if messagebox.askyesno("Carpeta vigilada", f"Se está vigilando:\n{self.watch}\n\n¿Dejar de vigilarla?"):
                self.set_watch("")
                self.save_settings()
            return
        folder = self.ask_folder()
        if folder:
            self.set_watch(folder)
            self.save_settings()
            messagebox.showinfo("Carpeta vigilada", f"Mientras esta ventana esté abierta, cada PDF nuevo de\n{folder}\n"
                                "se convierte solo, junto al PDF, con su revisión, los datos de su serie o las "
                                "opciones para libros nuevos.\n\nLos PDF que ya están en la carpeta no: para esos, "
                                "«Convertir carpeta…».")

    def set_watch(self, folder):
        # Lo que ya hay al activarla no se toca: solo lo que llegue después
        self.watch, self.watch_sizes = folder, {}
        self.watch_skip = {str(p) for p in _sources(folder)} if folder else set()
        self.settings["watch"] = folder
        self.status.setText(f"Vigilando {folder}" if folder else "Carpeta vigilada desactivada")

    def poll_watch(self):
        """Convierte los PDF nuevos de la carpeta vigilada, salvo si la ventana está ocupada con otro trabajo."""
        if not self.watch or self.done or not Path(self.watch).is_dir():
            return
        ready, self.watch_sizes = _ready(self.watch, self.watch_sizes, self.watch_skip)
        if ready:
            self.watch_skip.update(ready)  # un PDF que falla no se reintenta en cada vuelta
            options = self.new_book_options()
            self.run(_batch, (ready, options), self.watch_done, report=True, busy="Carpeta vigilada:",
                     partial=_batch_partials(ready))

    def watch_done(self, results):
        """Sin ventanas emergentes: la conversión pasa sola, quizá con el usuario en otra cosa."""
        self.progress.setValue(0)
        failed = [name for name, error, _ in results if error]
        warned = [name for name, error, problems in results if problems and not error]
        text = f"Carpeta vigilada: {len(results) - len(failed)} EPUB nuevo(s) ({datetime.now():%H:%M})"
        if warned:
            text += " · con avisos: " + ", ".join(warned)
        if failed:
            text += " · no se pudo: " + ", ".join(failed)
        self.status.setText(text)

    def omnibus(self):
        """Volumen recopilatorio: varios PDF (en orden de nombre) en un solo EPUB (ver _omnibus)."""
        if self.done:  # trabajo en curso: el menú no se desactiva como los botones
            return
        paths = filedialog.askopenfilenames(filetypes=[("PDF, EPUB o Word", "*.pdf *.epub *.docx")],
                                            initialdir=self.settings.get("folder"),
                                            title="Tomos del recopilatorio")
        if len(paths) < 2:
            if paths:
                messagebox.showinfo("Volumen recopilatorio", "Elige al menos dos tomos.")
            return
        pdfs = sorted(paths)
        chosen = filedialog.asksaveasfilename(filetypes=[("EPUB", "*.epub")], initialdir=Path(pdfs[0]).parent,
                                              initialfile=_epub_name("Recopilatorio", self.kepub_var.get()))
        out = _epub_name(chosen, self.kepub_var.get())
        if not chosen or not qtk.confirm_name(chosen, out):
            return
        self.save_review()  # el tomo abierto entra con lo revisado hasta ahora
        options = self.new_book_options()
        options["replacements"] = self.replacements
        self.run(_omnibus, (pdfs, out, options), lambda problems: self.saved(out, problems, of_book=False), report=True,
                 busy="Preparando el recopilatorio…", partial=[convert.partial_path(out)])
