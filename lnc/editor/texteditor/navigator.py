"""Navegación por el capítulo y los archivos del libro."""

import json
import os
import re
import tempfile
import traceback
import unicodedata
import zipfile
from pathlib import Path

import pymupdf
import shiboken6
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPixmap, QTextCursor
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QTreeWidget,
    QTreeWidgetItem,
    QLabel,
    QLineEdit,
    QHeaderView,
    QSplitter,
    QTabBar,
    QVBoxLayout,
    QWidget,
)

from lnc.motor import convert
from lnc.editor import editor
from lnc.motor import faithful
from lnc.ventana import illustrations
from lnc.qt import qtk
from lnc.util import sidefiles
from lnc.qt import theme
from lnc.qt.qtk import Dialog, filedialog, messagebox
from lnc.qt.qtk import button as _button, label as _label, row as _row
from lnc.ventana.rows import plan as _plan
from lnc.util.sidefiles import file_size as _file_size


def _fold_filter(text):
    """Minúsculas sin tildes para filtrar el glosario mientras se escribe."""
    return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c)).lower()


class NavigatorMixin:
    """Abre bloques, capítulos y archivos desde el panel."""

    def web_nav(self):
        """El panel de navegación de la hoja web, con lo escrito en ella: títulos, avisos, comentarios y cambios;
        cada entrada lleva ("web", número del párrafo)."""
        def got(data):
            if not self.web_on or not data:
                return
            d = json.loads(data)
            entries = {"Títulos": [], "Avisos": [], "Comentarios": [], "Cambios": []}
            entries["Títulos"] = [(("web", i), text) for i, text in d.get("titles", [])]
            entries["Cambios"] = [(("web", i), text) for i, text in d.get("changed", [])]
            for i, text, ident in d.get("issues", []):
                issue = self.web_issues.get(ident)
                if issue is not None:
                    entries["Comentarios" if issue.kind == "comment" else "Avisos"].append((("web", i), text))
            self.nav_entries = entries
            self.fill_nav()
        self.web.call("outline", done=got)

    # Panel de navegación, como el de Word: pestañas «Capítulo» (lo del capítulo) y «Glosario» (de la serie)
    def nav_panel(self):
        self.nav_box = QWidget()
        self.nav_box.setMinimumWidth(200)
        column = QVBoxLayout(self.nav_box)
        column.setContentsMargins(0, 8, 0, 0)
        column.setSpacing(0)

        self.nav_tabs = QTabBar()
        self.nav_tabs.addTab("Capítulo")
        self.nav_tabs.addTab("Glosario")
        self.nav_tabs.setDrawBase(False)
        saved_tab = self.app.settings.get("editor_nav_tab", 0)
        if saved_tab not in (0, 1):
            saved_tab = 0
        self.nav_tabs.setCurrentIndex(saved_tab)
        self.nav_tabs.currentChanged.connect(self.on_nav_tab_changed)
        column.addWidget(self.nav_tabs, 0, Qt.AlignmentFlag.AlignLeft)

        self.nav = QTreeWidget()
        self.nav.setHeaderHidden(True)
        self.nav.setMinimumWidth(200)
        self.nav.itemClicked.connect(self.nav_go)
        self.nav_entries = {}
        column.addWidget(self.nav, 1)

        self.glossary_panel = QWidget()
        g_col = QVBoxLayout(self.glossary_panel)
        g_col.setContentsMargins(0, theme.SPACE["gap"], 0, 0)
        g_col.setSpacing(theme.SPACE["gap"])

        self.glossary_filter = QLineEdit()
        self.glossary_filter.setPlaceholderText("Buscar en el glosario…")
        self.glossary_filter.setClearButtonEnabled(True)
        self.glossary_filter.textChanged.connect(self.filter_glossary)
        g_col.addWidget(self.glossary_filter)

        self.glossary_tree = QTreeWidget()
        self.glossary_tree.setHeaderHidden(True)
        self.glossary_tree.setColumnCount(2)  # término y apariciones en el libro
        self.glossary_tree.header().setStretchLastSection(False)
        self.glossary_tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.glossary_tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.glossary_tree.itemClicked.connect(self.glossary_go)
        self.glossary_tree.itemActivated.connect(self.glossary_go)
        g_col.addWidget(self.glossary_tree, 1)

        self.glossary_marks_box = QCheckBox("Resaltar en la hoja")
        self.glossary_marks_box.setToolTip("Resalta en la hoja los términos y personajes del glosario de la serie")
        self.glossary_marks_box.setChecked(bool(self.app.settings.get("editor_glossary_marks", False)))
        self.glossary_marks_box.toggled.connect(self.set_glossary_marks)
        self.glossary_edit_btn = _button("Editar glosario…", self.open_glossary_editor)
        g_col.addWidget(self.glossary_marks_box)
        g_col.addLayout(_row(self.glossary_edit_btn, 1))
        column.addWidget(self.glossary_panel, 1)

        self._glossary_sig = None
        self._glossary_counts = {}
        self._glossary_pat_key = None
        self._glossary_pat = None

        shown = bool(self.app.settings.get("editor_nav"))
        self.nav_box.setVisible(shown)
        self.sync_nav_tab(shown)
        self.nav_btn.setChecked(shown)
        return self.nav_box

    def sync_nav_tab(self, shown=None):
        """Muestra solo la pestaña activa cuando el panel está abierto; cerrado, oculta ambas para que
        nav.isHidden() refleje si el árbol de navegación está visible."""
        if shown is None:
            shown = not self.nav_box.isHidden()
        tab = self.nav_tabs.currentIndex()
        self.nav.setVisible(shown and tab == 0)
        self.glossary_panel.setVisible(shown and tab == 1)

    def on_nav_tab_changed(self, index):
        """Cambia entre «Capítulo» y «Glosario» y recuerda la pestaña elegida."""
        self.app.settings["editor_nav_tab"] = index
        self.app.save_settings()
        shown = not self.nav_box.isHidden()
        self.sync_nav_tab(shown)
        if not shown:
            return
        if index == 1:
            self.refresh_glossary(recount=True)  # lo escrito desde la última vez cambia las cuentas
        else:
            self.refill_nav()

    def toggle_nav(self):
        """F9: muestra u oculta el panel; se recuerda para la próxima vez."""
        show = self.nav_box.isHidden()
        self.nav_box.setVisible(show)
        self.sync_nav_tab(show)
        self.nav_btn.setChecked(show)
        self.app.settings["editor_nav"] = show
        self.app.save_settings()
        if show:
            if self.nav_tabs.currentIndex() == 1:
                self.refresh_glossary(recount=True)
            else:
                self.refill_nav()

    @staticmethod
    def _glossary_target(selected, word):
        """Texto válido para las acciones de glosario del clic derecho: selección de una línea ≤ 60 caracteres, o la
        palabra bajo el cursor si no hay selección."""
        raw = (selected or "").replace("\r", "")
        if raw:
            if "\u2029" in raw or "\u2028" in raw or "\n" in raw:
                return ""
            text = raw.strip()
        else:
            text = (word or "").strip()
        if not text or len(text) > 60 or not any(c.isalnum() for c in text):
            return ""
        return text

    def glossary_entries(self):
        """Entradas del glosario de la serie en tres grupos: [(grupo, [(etiqueta, término, tooltip, filtro)])]."""
        names = []
        for raw in getattr(self.app, "glossary", ()) or ():
            term = str(raw).strip()
            if term:
                names.append((term, term, term, _fold_filter(term)))

        translations = []
        for pair in getattr(self.app, "tr_glossary", ()) or ():
            if not isinstance(pair, (list, tuple)) or len(pair) < 2:
                continue
            orig, tr = str(pair[0]).strip(), str(pair[1]).strip()
            term = tr or orig
            if term:
                label = f"{orig} → {tr}" if orig and tr else term
                translations.append((label, term, label, _fold_filter(f"{orig} {tr}")))

        characters = []
        for line in (getattr(self.app, "tr_notes", "") or "").splitlines():
            found = re.match(r"\s*([^:]{1,40}?)\s*:\s*(\S.*)", line)
            if found and len(found[1].split()) <= 4:
                name, note = found[1].strip(), found[2].strip()
                characters.append((name, name, f"{name}: {note}", _fold_filter(f"{name} {note}")))

        return [("Nombres", names), ("Traducciones", translations), ("Personajes", characters)]

    def glossary_terms(self):
        """Términos únicos a resaltar en la hoja: nombres, traducciones y personajes."""
        terms = []
        for _, rows in self.glossary_entries():
            for _, term, _, _ in rows:
                if term:
                    terms.append(term)
        return list(dict.fromkeys(terms))

    def glossary_pattern(self):
        """Regex compilado para resaltar términos del glosario en la hoja (cacheado mientras no cambie la lista)."""
        terms = tuple(self.glossary_terms())
        if terms != self._glossary_pat_key:
            self._glossary_pat_key = terms
            if terms:
                # Más largos primero para que «Subaru-kun» gane sobre «Subaru» al solaparse
                parts = "|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True))
                self._glossary_pat = re.compile(rf"(?<!\w)(?:{parts})(?!\w)", re.I)
            else:
                self._glossary_pat = None
        return self._glossary_pat

    def count_glossary_terms(self, terms):
        """Cuenta las apariciones de cada término en el libro entero (bloques p/heading, por palabra completa)."""
        unique = list(dict.fromkeys(t for t in terms if t))
        if not unique:
            return {}
        sections = [s for s in getattr(self, "sections", ()) if s[1] >= 0]
        if sections:
            full_text = "\n".join(self.searchable(start, end) for _, start, end, _ in sections)
        else:
            full_text = "\n".join(convert._plain(b) for b in self.app.book.blocks if b.kind in ("p", "heading"))
        # Una pasada con todos a la vez: uno por término tardaba 6 s con 200 términos en un libro largo
        counts = dict.fromkeys(unique, 0)
        by_key = {t.casefold(): t for t in unique}
        parts = "|".join(re.escape(t) for t in sorted(unique, key=len, reverse=True))
        for m in re.finditer(rf"(?<!\w)(?:{parts})(?!\w)", full_text, re.I):
            term = by_key.get(m[0].casefold())
            if term is not None:
                counts[term] += 1
        return counts

    def _glossary_signature(self):
        return (tuple(getattr(self.app, "glossary", ()) or ()),
                tuple(tuple(p) for p in (getattr(self.app, "tr_glossary", ()) or ()) if isinstance(p, (list, tuple))),
                getattr(self.app, "tr_notes", "") or "")

    def refresh_glossary(self, recount=False):
        """Rellena la pestaña Glosario; solo recalcula cuentas al abrirla o cuando cambia el glosario."""
        if not hasattr(self, "glossary_tree") or not shiboken6.isValid(self.glossary_tree):
            return
        sig = self._glossary_signature()
        groups = self.glossary_entries()
        if recount or sig != self._glossary_sig:
            all_terms = [term for _, rows in groups for _, term, _, _ in rows]
            self._glossary_counts = self.count_glossary_terms(all_terms)
            self._glossary_sig = sig
        tree = self.glossary_tree
        tree.clear()
        bold = QFont(tree.font())
        bold.setWeight(QFont.Weight.DemiBold)
        muted = QColor(self.colors["muted"])
        for name, rows in groups:
            group = QTreeWidgetItem(tree, [f"{name} ({len(rows)})"])
            group.setFont(0, bold)
            group.setData(0, Qt.ItemDataRole.UserRole, None)
            group.setData(0, Qt.ItemDataRole.UserRole + 1, name)
            for label, term, tip, folded in rows:
                count = self._glossary_counts.get(term, 0)
                item = QTreeWidgetItem(group, [label, str(count)])
                item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                item.setForeground(1, muted)
                item.setToolTip(0, tip)
                item.setToolTip(1, f"{convert.counted(count, 'aparición', 'apariciones')} en el libro")
                item.setData(0, Qt.ItemDataRole.UserRole, term)
                item.setData(0, Qt.ItemDataRole.UserRole + 1, folded)
            group.setExpanded(bool(rows))
        self.filter_glossary()

    def filter_glossary(self, text=None):
        """Filtra las filas del glosario sin tildes ni mayúsculas, sin recalcular cuentas."""
        if not hasattr(self, "glossary_tree") or not shiboken6.isValid(self.glossary_tree):
            return
        query = _fold_filter(self.glossary_filter.text() if text is None else text).strip()
        tree = self.glossary_tree
        for n in range(tree.topLevelItemCount()):
            group = tree.topLevelItem(n)
            name = group.data(0, Qt.ItemDataRole.UserRole + 1) or ""
            visible = 0
            for m in range(group.childCount()):
                child = group.child(m)
                folded = child.data(0, Qt.ItemDataRole.UserRole + 1) or ""
                match = not query or query in folded
                child.setHidden(not match)
                if match:
                    visible += 1
            group.setText(0, f"{name} ({visible})")
            group.setExpanded(bool(visible))

    def glossary_go(self, item):
        """Clic en una fila del glosario: busca y selecciona la siguiente aparición en el capítulo o en el libro."""
        term = item.data(0, Qt.ItemDataRole.UserRole)
        if not term:
            item.setExpanded(not item.isExpanded())
            return
        if self.find_term(re.escape(term), delta=1, whole=True, case=False, regex=True):
            self.focus_page()
        else:
            self.tell(f"«{term}» no aparece en el libro")
            QApplication.beep()

    def set_glossary_marks(self, on):
        """Activa o desactiva el resaltado del glosario en la hoja y recuerda la preferencia."""
        self.app.settings["editor_glossary_marks"] = bool(on)
        self.app.save_settings()
        self.refresh_marks()

    def open_glossary_editor(self):
        """Abre el diálogo del glosario de la serie y refresca el panel y el resaltado al cerrarse."""
        self.app.edit_glossary(parent=self.win)
        gw = getattr(self.app, "glossary_window", None)
        if gw and shiboken6.isValid(gw[0]):
            dlg = gw[0]
            if not dlg.property("_lnc_glos_hooked"):
                dlg.setProperty("_lnc_glos_hooked", True)
                dlg.finished.connect(lambda *_: (not self.closed and (
                    self.refresh_glossary(recount=True),
                    self.refresh_marks(),
                )))

    def add_to_glossary(self, term):
        """Añade term al glosario de la serie sin duplicar, actualiza el informe y refresca el panel y la hoja."""
        term = (term or "").strip()
        if not term:
            return
        if term not in self.app.glossary:
            self.app.glossary.append(term)
            self.app.update_quality()
            self.app.save_review()
            self.tell(f"«{term}» añadido al glosario de la serie")
        else:
            self.tell(f"«{term}» ya estaba en el glosario de la serie")
        self.refresh_glossary(recount=True)
        if self.glossary_marks_box.isChecked():
            self.refresh_marks()

    def fill_nav(self):
        """Cuatro grupos con su cuenta; cada entrada, el párrafo recortado. Los vacíos salen sin desplegar."""
        self.nav.clear()
        bold = QFont(self.nav.font())
        bold.setWeight(QFont.Weight.DemiBold)
        for name, entries in self.nav_entries.items():
            group = QTreeWidgetItem(self.nav, [f"{name} ({len(entries)})"])
            group.setFont(0, bold)
            for block, text in entries:
                text = " ".join(text.replace("￼", "").split())
                item = QTreeWidgetItem(group, [text[:60] + ("…" if len(text) > 60 else "")])
                item.setToolTip(0, text)
                item.setData(0, Qt.ItemDataRole.UserRole, block if isinstance(block, tuple) else block.blockNumber())
            group.setExpanded(bool(entries))

    def nav_go(self, item):
        number = item.data(0, Qt.ItemDataRole.UserRole)
        if number is None:
            item.setExpanded(not item.isExpanded())
            return
        if isinstance(number, tuple):  # ("web", párrafo) de web_nav
            if self.web_on:
                self.web.call("select", number[1], 0)
                self.web.setFocus()
            return
        block = self.sheet.document().findBlockByNumber(number)
        if block.isValid():
            self.goto_block(block)
            (self.web if self.web_on else self.sheet).setFocus()

    # Explorador de archivos, como el de Calibre «Modificar libro»: los archivos del EPUB por grupos
    def files_panel(self):
        self.files = QTreeWidget()
        self.files.setHeaderHidden(True)
        self.files.setColumnCount(2)  # nombre y peso
        self.files.header().setStretchLastSection(False)
        self.files.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.files.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.files.setMinimumWidth(240)
        self.files.itemClicked.connect(lambda item: self.files_go(item, False))
        self.files.itemActivated.connect(lambda item: self.files_go(item))  # doble clic o Intro (sin la columna)
        self.files_path = os.path.join(tempfile.gettempdir(), f"lnepub-vista-archivos-{os.getpid()}.epub")
        self.file_sections, self.file_view, self.files_written = {}, None, False
        self.separator_images = {}  # separator_group
        self.files.setVisible(bool(self.app.settings.get("editor_files")))
        self.files_btn.setChecked(not self.files.isHidden())
        if not self.files.isHidden():
            self.fill_files()
        return self.files

    def toggle_files(self):
        """Muestra u oculta el explorador; se recuerda para la próxima vez."""
        self.files.setVisible(self.files.isHidden())
        self.files_btn.setChecked(not self.files.isHidden())
        self.app.settings["editor_files"] = not self.files.isHidden()
        self.app.save_settings()
        if not self.files.isHidden():
            self.fill_files()

    def write_files(self, path):
        """El EPUB de un PDF como se generará con las opciones de ahora, sin reducir imágenes, con el cursor de
        espera. Devuelve lo de write_epub."""
        book = self.app.book
        chapters, removed, breaks = _plan(book, self.app.rows())
        options = self.app.write_options(breaks)
        options.update(shrink=False, trim=False, gray=False, kepub=False, preview=True)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            return convert.write_epub(book, chapters, path, removed=removed, **options)
        finally:
            QApplication.restoreOverrideCursor()

    def fill_files(self):
        """Los archivos del EPUB original o, con un PDF, los del que se generará con las opciones de ahora (escrito
        aparte, sin reducir imágenes: los nombres son los mismos). Ese se escribe una vez por editor: tarda un segundo
        en un libro grande, con el cursor de espera."""
        book = self.app.book
        self.files.clear()
        try:
            if book.origin:
                path = book.origin
                self.file_sections = {}
                for k, b in enumerate(book.blocks):
                    if b.src:
                        self.file_sections.setdefault(b.src[0], k)
            else:
                path = self.files_path
                if not self.files_written:
                    firsts = self.write_files(path)
                    self.file_sections = {f"OEBPS/{name}": k for name, k in firsts.items()}
                    self.files_written = True
            with zipfile.ZipFile(path) as z:
                groups = faithful.file_groups(z)
                sizes = {info.filename: info.file_size for info in z.infolist()}
                groups = self.separator_group(z, groups, sizes)
        except Exception:
            sidefiles.log_error(traceback.format_exc())
            QTreeWidgetItem(self.files, ["No se pudo leer el EPUB"])
            return
        bold = QFont(self.files.font())
        bold.setBold(True)
        for name, paths in groups:
            group = QTreeWidgetItem(self.files, [name])
            group.setFont(0, bold)
            for path in paths:
                item = QTreeWidgetItem(group, [path.rsplit("/", 1)[-1], _file_size(sizes.get(path, 0))])
                item.setTextAlignment(1, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
                item.setForeground(1, QColor(self.colors["muted"]))  # gris: el nombre es lo primero
                item.setToolTip(0, "Adorno del original, dibujado dentro del texto (Separador: «Icono del original»)"
                                if path in self.separator_images else path)
                item.setData(0, Qt.ItemDataRole.UserRole, path)
            group.setExpanded(True)

    def separator_group(self, z, groups, sizes):
        """groups con «Separadores» tras «Imágenes»: las imágenes del EPUB que son separadores de escena y, si el
        separador va dibujado dentro del texto (Separador: «Icono del original»), su adorno del original, con una
        nombre «separador-N.png» que no es del zip (separator_images: show_file lo muestra desde el libro)."""
        adornos = {}  # clave de la imagen -> datos, en orden de aparición
        self.separator_images = {}  # nombre -> datos de los adornos que no son archivo del EPUB
        for b in self.app.book.blocks:
            if b.kind == "break" and b.image:
                adornos.setdefault(convert.image_key(b.image), b.image)
        if not adornos:
            return groups
        found, out = [], []
        for name, paths in groups:
            if name == "Imágenes":
                found = [p for p in paths if convert.image_key(z.read(p)) in adornos]
                paths = [p for p in paths if p not in found]
            out.append((name, paths))
        shown = {convert.image_key(z.read(p)) for p in found}
        for data in (data for key, data in adornos.items() if key not in shown):
            path = f"separador-{len(self.separator_images) + 1}.{'png' if data[:4] == b'\x89PNG' else 'jpg'}"
            self.separator_images[path] = data
            found.append(path)
            sizes[path] = len(data)
        at = next((n + 1 for n, (name, _) in enumerate(out) if name == "Imágenes"), len(out))
        out.insert(at, ("Separadores", found))
        return [(name, paths) for name, paths in out if paths]

    def image_actions(self, win, column, path, k, data):
        """Bajo una ilustración del explorador: su descripción y «Describir…», «Cambiar…» y «Exportar…», como en
        Herramientas → «Ilustraciones…»."""
        described = _label("")
        described.setWordWrap(True)
        described.setTextFormat(Qt.TextFormat.PlainText)

        def show_alt():
            alt = self.app.alts.get(convert.image_key(self.app.book.blocks[k].image), "")
            described.setText(f"Descripción: {alt}" if alt else "Sin descripción: el lector de pantalla dirá "
                                                               + self.app.default_alt(k))

        def describe():
            if self.app.describe(k, win) is not None:
                show_alt()

        def change():
            if self.change_picture(k, win):
                self.files_written = False  # el EPUB del explorador lleva aún la de antes
                self.fill_files()
                win.close()
                self.show_file(path)

        def export():
            name = path.rsplit("/", 1)[-1]
            chosen = filedialog.asksaveasfilename(initialfile=name, filetypes=illustrations.IMAGE_TYPES, parent=win)
            target = chosen if Path(chosen).suffix else chosen + Path(name).suffix
            if chosen and qtk.confirm_name(chosen, target, win):
                Path(target).write_bytes(data)
                described.setText(f"Exportada en {target}")

        show_alt()
        column.addWidget(described)
        column.addLayout(_row(_button("Describir…", describe), _button("Cambiar…", change),
                              _button("Exportar…", export), 1))
        win.parts = {"described": described, "describe": describe, "change": change, "export": export}

    def files_go(self, item, opening=True):
        """Un clic en el archivo de un capítulo lo abre en la hoja; doble clic (opening) en otro, lo muestra."""
        path = item.data(0, Qt.ItemDataRole.UserRole)
        if path is None:
            if not opening:
                item.setExpanded(not item.isExpanded())
            return
        k = self.file_sections.get(path)
        section = next((s for s in self.sections if s[1] <= k < s[2]), None) if k is not None else None
        if section is not None:
            if section[1:3] != self.current:
                self.open_section(*section[1:3])
        elif opening:
            self.show_file(path)

    def image_block(self, path):
        """Bloque del libro de una imagen del EPUB: con un PDF por su nombre (img/b00012.jpg es el bloque 12), con
        un EPUB por el archivo del que se leyó (Block.ref). None si no es una ilustración del libro (portada,
        iconos)."""
        blocks = self.app.book.blocks
        if self.app.book.origin:
            return next((k for k, b in enumerate(blocks) if b.kind == "image" and b.ref == path), None)
        m = re.search(r"/img/b(\d{5})(?:_\d+)?\.\w+$", path)
        k = int(m[1]) if m else None
        return k if k is not None and k < len(blocks) and blocks[k].kind == "image" else None

    def show_file(self, path):
        """Un archivo del EPUB de solo lectura: el código con colores, la imagen con sus medidas o una muestra de la
        letra. Una ilustración del libro, además, se cambia, se describe o se exporta desde aquí. Una sola ventana:
        el mismo archivo trae al frente la abierta, otro la sustituye (varios dobles clics abrían varias)."""
        old = self.file_view
        if old is not None and shiboken6.isValid(old) and old.isVisible():
            if old.property("path") == path:
                old.raise_()
                old.activateWindow()
                return
            old.close()
        k = self.image_block(path)
        try:
            if path in self.separator_images:
                data = self.separator_images[path]
            else:
                with zipfile.ZipFile(self.app.book.origin or self.files_path) as z:
                    data = z.read(path)
            if k is not None and self.app.book.blocks[k].image:
                data = self.app.book.blocks[k].image  # la de ahora: cambiada, el EPUB de entrada aún tiene la vieja
        except Exception:
            sidefiles.log_error(traceback.format_exc())
            messagebox.showwarning("Explorador de archivos", f"No se pudo leer {path}.", parent=self.win)
            return
        win = Dialog(self.win)
        win.setWindowTitle(path.rsplit("/", 1)[-1])
        win.setProperty("path", path)
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        column = QVBoxLayout(win)
        size = _file_size(len(data))
        low = path.lower()
        picture = QPixmap()
        has_actions = False
        if low.endswith(faithful.FILE_GROUPS[2][1]) and not low.endswith(".svg") and picture.loadFromData(data):
            label = QLabel()
            label.setPixmap(picture.scaled(800, 480, Qt.AspectRatioMode.KeepAspectRatio,  # con sus botones cabe en 768
                                           Qt.TransformationMode.SmoothTransformation)
                            if picture.width() > 800 or picture.height() > 480 else picture)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column.addWidget(label, 1)
            column.addWidget(_label(f"{picture.width()} × {picture.height()} px · {size}", "muted"))
            if k is not None:
                self.image_actions(win, column, path, k, data)
                has_actions = True
        elif low.endswith(faithful.FILE_GROUPS[3][1]):
            font_id = QFontDatabase.addApplicationFontFromData(data)
            families = QFontDatabase.applicationFontFamilies(font_id) if font_id >= 0 else []
            if font_id >= 0:  # solo mientras se ve: no se queda en las letras de la app
                win.destroyed.connect(lambda: QFontDatabase.removeApplicationFont(font_id))
            sample = QLabel("El veloz murciélago hindú comía feliz cardillo y kiwi.\n"
                            "¿ABCDEFGHIJKLMNÑOPQRSTUVWXYZ? ¡0123456789! «áéíóú»")
            if families:
                sample.setFont(QFont(families[0], 20))
            column.addWidget(sample, 1)
            column.addWidget(_label(f"{families[0] if families else 'Letra que no se puede mostrar'} · {size}",
                                    "muted"))
        elif low.endswith(".css"):
            overrides, whole = self.app.book.css_overrides, data.decode("utf-8", "replace")
            # Un PDF: la app rehace su hoja con Estilo, Letra y Perfil; lo propio va detrás (write_epub) y gana
            # sobre ella sin congelarla. Un EPUB de entrada: su hoja es suya, se sustituye entera
            layered = not self.app.book.origin
            code = editor.CssEdit(theme.code_colors(self.app.dark))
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
                    half_column = QVBoxLayout(half)
                    half_column.setContentsMargins(0, 0, 0, 0)
                    half_column.addWidget(_label(caption, "muted"))
                    half_column.addWidget(widget, 1)
                    halves.addWidget(half)
                column.addWidget(halves, 1)
            else:
                original_css = whole
                current_css = overrides.get(path, original_css)
                column.addWidget(code, 1)
            code.setPlainText(current_css)
            css_errors = []
            status_btn = _button(f"{theme.ICONS['ok']} CSS válido",
                                 lambda: css_errors and code.goto_line(css_errors[0][0]), "ok")
            status_btn.setFlat(True)

            def check_css():
                css_errors[:] = editor.validate_css(code.toPlainText())
                code.set_errors(css_errors)
                if css_errors:
                    n = len(css_errors)
                    first = css_errors[0][1]
                    label = first if n == 1 else f"{convert.counted(n, 'aviso')} — {first}"
                    status_btn.setText(f"{theme.ICONS['warn']} {label}")
                    status_btn.setObjectName("warn")
                else:
                    status_btn.setText(f"{theme.ICONS['ok']} CSS válido")
                    status_btn.setObjectName("ok")
                status_btn.style().unpolish(status_btn)
                status_btn.style().polish(status_btn)

            def do_format():
                formatted = editor.format_css(code.toPlainText())
                if formatted != code.toPlainText():
                    cursor = code.textCursor()
                    cursor.select(QTextCursor.SelectionType.Document)
                    cursor.insertText(formatted)
                check_css()

            def do_reset():
                if code.toPlainText() != original_css:
                    cursor = code.textCursor()
                    cursor.select(QTextCursor.SelectionType.Document)
                    cursor.insertText(original_css)
                check_css()

            def do_save():
                text = code.toPlainText()
                errs = editor.validate_css(text)
                if errs:
                    msg = "\n".join(m for _, m in errs[:5])
                    if not messagebox.askyesno("CSS con avisos", f"Se encontraron avisos en {path}:\n\n{msg}\n\n"
                                               "¿Guardar este CSS de todos modos?", parent=win):
                        code.goto_line(errs[0][0])
                        return
                if text == original_css:
                    overrides.pop(path, None)
                else:
                    overrides[path] = text
                self.files_written = False
                self.code.classes = self.book_classes()
                self.app.save_review()
                if self.web_shown():
                    self.draw_web()
                self.app.update_preview()
                win.close()

            val_timer = QTimer(win)
            val_timer.setSingleShot(True)
            val_timer.timeout.connect(check_css)
            code.textChanged.connect(lambda: val_timer.start(180))
            fmt_btn = _button("Formatear", do_format)
            reset_btn = _button("Restablecer", do_reset)
            reset_btn.setToolTip("Vacía tu CSS: queda solo el de la app" if layered else "Vuelve al CSS original del libro")
            save_btn = _button("Guardar", do_save, "primary")
            cancel_btn = _button("Cancelar", win.close)
            column.addLayout(_row(status_btn, 1, fmt_btn, reset_btn))
            column.addWidget(_label(f"{path} · {size}", "muted"))
            column.addLayout(_row(1, save_btn, cancel_btn))
            check_css()
            win.resize(900, 650)
            win.parts = {"code": code, "status": status_btn, "format": fmt_btn, "reset": reset_btn,
                         "save": save_btn, "cancel": cancel_btn, "check": check_css, "reference": reference}
            win.show()
            self.file_view = win
            return
        else:
            text = data.decode("utf-8", "replace")
            code = editor.CodeEdit(theme.code_colors(self.app.dark))
            code.setPlainText(text)
            code.setReadOnly(True)
            column.addWidget(code, 1)
            if low.endswith((".xhtml", ".html", ".xml", ".opf", ".ncx", ".svg")):
                xml_errors = editor.validate_xml(text)
                code.set_errors(xml_errors)
                if xml_errors:
                    status_btn = _button(f"{theme.ICONS['warn']} {xml_errors[0][1]}",
                                         lambda: code.goto_line(xml_errors[0][0]), "warn")
                else:
                    status_btn = _button(f"{theme.ICONS['ok']} XML válido", lambda: None, "ok")
                status_btn.setFlat(True)
                column.addLayout(_row(status_btn, 1))
                win.parts = {"code": code, "status": status_btn}
            column.addWidget(_label(f"{path} · {size} · solo lectura", "muted"))
            win.resize(900, 650)
        column.addLayout(_row(1, _button("Cerrar", win.close, None if has_actions else "primary")))
        win.show()
        self.file_view = win

    def pictures(self, start, end):
        """Miniaturas de las ilustraciones y adornos de la sección, y el texto de los separadores escritos."""
        found = {}
        # Ya leídas y reducidas, de una vez a otra del editor (registro.log: abrir un capítulo con láminas a color
        # congelaba la ventana 1,6 s leyéndolas enteras cada vez, para verlas de 160 px de alto)
        memo = self.app.__dict__.setdefault("picture_memo", {})
        for k in range(start, end):
            block = self.app.book.blocks[k]
            if block.kind in ("image", "break") and block.image:
                ink = self.colors["ink"] if block.kind == "break" else None
                key = (hash(block.image), len(block.image), ink)
                if key not in memo:
                    image = qtk.scaled_jpeg(block.image, 1260, 3 * editor.THUMB) if ink is None else None
                    try:
                        # el adorno transparente, del color del texto: un símbolo más, no una foto con fondo blanco
                        image = image or qtk.qimage(pymupdf.Pixmap(block.image), ink)
                    except Exception:
                        continue  # imagen que MuPDF no lee: queda su marca
                    if image.height() > 3 * editor.THUMB or image.width() > 1260:  # 3 veces lo que se ve: nítida
                        image = image.scaled(1260, 3 * editor.THUMB, Qt.AspectRatioMode.KeepAspectRatio,
                                             Qt.TransformationMode.SmoothTransformation)
                    if len(memo) > 300:
                        memo.clear()
                    memo[key] = image
                found[k] = memo[key]
            elif block.kind == "break":
                found[k] = convert._plain(block).strip() or "❖"  # «<b>※ ・ ※</b>» de un EPUB: sin etiquetas
            elif block.kind == "heading" and block.image:  # título dibujado: con el texto de ahora (traducido)
                found[f"título {k}"] = QImage.fromData(convert.title_picture(block.image, convert._plain(block)))
        return found
