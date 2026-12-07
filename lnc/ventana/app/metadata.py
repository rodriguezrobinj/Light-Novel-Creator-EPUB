"""Gestiona la ficha del libro, la serie y los resultados de AniList."""

import difflib
import html
import json
import os
import re
import shiboken6
import urllib.parse
import urllib.request
from PySide6.QtCore import QDate, QLocale, QRect, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPixmap, QTextCharFormat
from PySide6.QtWidgets import (
    QApplication,
    QCalendarWidget,
    QCheckBox,
    QComboBox,
    QFrame,
    QGridLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMenu,
    QPlainTextEdit,
    QScrollArea,
    QStyle,
    QStyleOptionViewItem,
    QStyledItemDelegate,
    QVBoxLayout,
    QWidget,
)
from lnc.motor import convert, translate
from lnc.qt import qtk, theme
from lnc.qt.qtk import (
    button as _button,
    filedialog,
    label as _label,
    menu_button as _menu_button,
    messagebox,
    row as _row,
)
from lnc.util.sidefiles import APP_NAME
from lnc.ventana.rows import ON
from pathlib import Path
from .constants import KIND_TAG, MORE_FIELDS
from .delivery import _sent_text
from .paths import _epub_name, _in_cloud, _out, _sources
from .review import _read_review, _review_path


ANILIST = "https://graphql.anilist.co"  # API pública, sin clave
ROLES = {"MAIN": "Principal", "SUPPORTING": "Secundario", "BACKGROUND": "De fondo"}  # papeles de AniList
ANILIST_QUERY = """query ($q: String) { Page(perPage: 6) { media(search: $q, type: MANGA, format: NOVEL) {
  title { romaji english native } startDate { year } genres description(asHtml: false)
  staff(perPage: 10) { edges { role node { name { full native } } } }
  characters(sort: [ROLE, RELEVANCE], perPage: 25) { edges { role node { name { full } } } } } } }"""
GENRES = {"Action": "Acción", "Adventure": "Aventura", "Comedy": "Comedia", "Drama": "Drama", "Ecchi": "Ecchi",
          "Fantasy": "Fantasía", "Horror": "Terror", "Mahou Shoujo": "Mahō shōjo", "Mecha": "Mecha",
          "Music": "Música", "Mystery": "Misterio", "Psychological": "Psicológico", "Romance": "Romance",
          "Sci-Fi": "Ciencia ficción", "Slice of Life": "Recuentos de la vida", "Sports": "Deportes",
          "Supernatural": "Sobrenatural", "Thriller": "Suspense"}  # los géneros de AniList, en español


def _lookup(series):
    """Busca la serie entre las novelas ligeras de AniList (_anilist_results). En el proceso de trabajo:
    la red puede tardar y la ventana no debe quedarse colgada."""
    body = json.dumps({"query": ANILIST_QUERY, "variables": {"q": series}}).encode()
    request = urllib.request.Request(ANILIST, body, {"Content-Type": "application/json", "Accept": "application/json",
                                                     "User-Agent": "LightScriptor"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            data = json.load(response)
    except (OSError, ValueError) as e:
        raise convert.BookError(f"No se pudo consultar AniList: {e}") from e
    return _anilist_results(data)


def _anilist_results(data):
    """Respuesta de AniList -> [{name, author, illustrator, original_title, subjects, description, characters}],
    characters: [(nombre, papel)] con papel una clave de ROLES, los principales primero.
    La sinopsis de AniList está en inglés; se le quitan las etiquetas y la nota "(Source: …)"."""
    found = []
    for m in (((data.get("data") or {}).get("Page") or {}).get("media") or []):
        title = m.get("title") or {}
        staff = [(edge.get("role") or "", ((edge.get("node") or {}).get("name") or {}).get("full") or "",
                  ((edge.get("node") or {}).get("name") or {}).get("native") or "")
                 for edge in (m.get("staff") or {}).get("edges") or []]
        author, author_native = next(((n, j) for role, n, j in staff if re.search(r"story|original", role, re.I)),
                                     ("", ""))
        illustrator, illustrator_native = next(((n, j) for role, n, j in staff
                                                if re.search(r"\b(art|illustration)\b", role, re.I)
                                                and not re.search(r"story", role, re.I)), ("", ""))
        name = title.get("romaji") or title.get("english") or ""
        year = (m.get("startDate") or {}).get("year")
        english = title.get("english") or ""
        text = re.sub(r"<br\s*/?>", "\n", m.get("description") or "", flags=re.I)
        text = html.unescape(re.sub(r"<[^>]+>", "", text))
        text = re.sub(r"\(Source:[^)]*\)\s*$", "", text.strip()).strip()
        found.append({"name": name + (f" ({year})" if year else "") + (f" · {english}" if english and english != name else ""),
                      "author": author, "illustrator": illustrator, "original_title": title.get("native") or "",
                      "author_native": author_native, "illustrator_native": illustrator_native,
                      "romaji_title": title.get("romaji") or "",
                      "subjects": ", ".join(GENRES.get(g, g) for g in m.get("genres") or []),
                      "description": re.sub(r"\n{3,}", "\n\n", text),
                      "characters": [(edge["node"]["name"]["full"], edge.get("role") or "")
                                     for edge in (m.get("characters") or {}).get("edges") or []
                                     if ((edge.get("node") or {}).get("name") or {}).get("full")]})
    return found


def _missing_volumes(paths):
    """«Faltan los tomos 2 y 5»: los tomos enteros que faltan entre el primero y el último de cada serie de la
    carpeta. Con varias series, una línea por serie con su nombre."""
    series = {}
    for path in paths:
        name, volume = convert._series_volume(Path(path).stem, "")
        if volume and float(volume).is_integer():
            series.setdefault(name.casefold(), (name, set()))[1].add(int(float(volume)))
    lines = []
    for name, numbers in series.values():
        gaps = [str(n) for n in range(min(numbers), max(numbers)) if n not in numbers]
        if gaps:
            listed = gaps[0] if len(gaps) == 1 else ", ".join(gaps[:-1]) + " y " + gaps[-1]
            lines.append((name, ("falta el tomo " if len(gaps) == 1 else "faltan los tomos ") + listed))
    if len(lines) == 1:
        return lines[0][1][0].upper() + lines[0][1][1:]
    return "\n".join(f"{name}: {text}" for name, text in lines)


def _volume_epub(pdf):
    """El EPUB de un tomo: el normal o el de Kobo, el que exista."""
    epub = Path(_epub_name(_out(pdf), False))
    return epub if epub.exists() else Path(_epub_name(_out(pdf), True))


def _title_score(series, item):
    """Cuánto se parece series a algún título del resultado de AniList (romanizado, inglés o japonés): 1 si es igual."""
    wanted = series.casefold().strip()
    names = [item.get("romaji_title", ""), item.get("original_title", "")]
    names += [re.sub(r" \(\d{4}\)$", "", part) for part in item.get("name", "").split(" · ")]
    names += [n.split(":")[0] for n in names]  # sin el subtítulo: «Serie: Subtítulo largo» es la serie
    return max((difflib.SequenceMatcher(None, wanted, n.casefold().strip()).ratio() for n in names if n), default=0)


def _volume_status(pdf):
    """Estado de un tomo: «EPUB generado», «EPUB anterior a la revisión», «En curso, sin EPUB» o «Sin empezar».
    «Revisado» queda para el ✓ de cada capítulo: una revisión guardada no dice cuántos se han revisado."""
    pdf = Path(pdf)
    # Un PDF solo en la nube (OneDrive «disponible en línea»): leer su huella lo descargaba entero al abrir la app
    state = (_review_path(pdf).exists() or None) if _in_cloud(pdf) else _read_review(pdf)
    epub = _volume_epub(pdf)
    if epub.exists() and (not state or epub.stat().st_mtime >= _review_path(pdf).stat().st_mtime - 5):
        return "EPUB generado"
    if epub.exists():
        return "EPUB anterior a la revisión"
    return "En curso, sin EPUB" if state else "Sin empezar"


def _combo(var, values, width, other=None, changed=None):
    """Desplegable de var. other: el último elemento («Otro…»), que pide uno propio con other(el de antes)."""
    box = QComboBox()
    box.addItems(values + (["Otro…"] if other else []))
    box.setMinimumContentsLength(width)
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    var.combo(box, own=bool(other))
    if other:
        qtk.ask_other(box, other)
    if changed:
        box.activated.connect(lambda _: changed())
    return box


_ONLINE_YEAR = re.compile(r"\s*\((\d{4})\)\s*$")


def _split_online_name(item):
    """Parte un resultado de AniList en (título principal, «año · título en inglés») para no cortarlo a mitad."""
    left, _, english = item.get("name", "").partition(" · ")
    match = _ONLINE_YEAR.search(left)
    year = match.group(1) if match else ""
    main = left[:match.start()].strip() if match else left.strip()
    sub = " · ".join(part for part in (year, english.strip()) if part)
    return main, sub


class _OnlineItem(QStyledItemDelegate):
    """Resultado de AniList en dos niveles: título principal arriba y, si hay año o título en inglés, debajo más
    pequeño y en gris (muted) para que los títulos largos se lean sin partirse a mitad."""
    PAD_X, PAD_Y, GAP = 6, 4, 2

    def __init__(self, view, colors):
        super().__init__(view)
        self.colors = colors  # () -> theme.colors(dark)

    @staticmethod
    def _sub_font(base):
        font = QFont(base)
        pt = font.pointSizeF()
        if pt > 0:
            font.setPointSizeF(max(7.5, pt - 1.0))
        return font

    def _width(self, option):
        view = self.parent()
        w = option.rect.width() if option.rect.width() > 40 else (view.viewport().width() if view else 600)
        return max(120, w - 2 * self.PAD_X - 8)

    def sizeHint(self, option, index):
        main, _, sub = (index.data() or "").partition("\n")
        width = self._width(option)
        flags = int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap)
        h = QFontMetrics(option.font).boundingRect(QRect(0, 0, width, 1000), flags, main).height()
        if sub:
            sub_fm = QFontMetrics(self._sub_font(option.font))
            h += self.GAP + sub_fm.boundingRect(QRect(0, 0, width, 1000), flags, sub).height()
        return QSize(width + 2 * self.PAD_X, h + 2 * self.PAD_Y)

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = index.data() or ""  # initStyleOption cambia «\n» por U+2028
        style = opt.widget.style() if opt.widget else QApplication.style()
        opt.text = ""
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        main, _, sub = text.partition("\n")
        tones = self.colors()
        rect = option.rect.adjusted(self.PAD_X, self.PAD_Y, -self.PAD_X, -self.PAD_Y)
        flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap)
        painter.save()
        painter.setFont(opt.font)
        painter.setPen(QColor(tones["ink"]))
        main_h = QFontMetrics(opt.font).boundingRect(QRect(0, 0, rect.width(), 1000), flags, main).height()
        painter.drawText(QRect(rect.left(), rect.top(), rect.width(), main_h + 2), flags, main)
        if sub:
            sub_font = self._sub_font(opt.font)
            painter.setFont(sub_font)
            painter.setPen(QColor(tones["muted"]))
            y = rect.top() + main_h + self.GAP
            painter.drawText(QRect(rect.left(), y, rect.width(), max(1, rect.bottom() - y + 2)), flags, sub)
        painter.restore()


def _fold_icon(dark, up):
    """La flecha ▾ (▴ con up) de las listas como icono de 20x12 con 8 px vacíos a la izquierda: el hueco con el
    texto del botón, que Qt deja en 4 px y la pegaba."""
    pixmap = QPixmap(40, 24)  # al doble, como el PNG: nítida con zoom
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.drawPixmap(16, 0, QPixmap(theme.chevron(theme.colors(dark)["muted"], up=up)))
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


class MetadataMixin:
    """Edita los metadatos y muestra los tomos de la serie."""

    @property
    def description(self):
        return self._description

    @description.setter
    def description(self, text):
        self._description = text
        if self.synopsis.toPlainText() != text:
            self.synopsis.blockSignals(True)
            self.synopsis.setPlainText(text)
            self.synopsis.blockSignals(False)

    def book_data(self):
        """Panel «Editar datos»: todos los datos del libro, la sinopsis, la portada y AniList."""
        panel = QFrame(objectName="card")
        grid = QGridLayout(panel)
        grid.setContentsMargins(10, 8, 10, 8)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        # Dos campos por fila: el panel ocupa el sitio de las vistas previas, no el ancho entero de la ventana
        fields = ((("Título:", self.title_var), ("Autor:", self.author_var)),
                  (("Serie:", self.series_var), ("Volumen:", self.volume_var)),
                  (("Grupo de traducción:", self.publisher_var), ("Traductor:", self.translator_var)),
                  (("Ilustrador/a:", self.illustrator_var), ("Fecha:", self.date_var)),
                  (("Corrector/a:", self.proofreader_var), ("Editor/a:", self.editor_var)),
                  (("Título original:", self.original_title_var),))
        for r, row in enumerate(fields):
            for c, (label, var) in enumerate(row):
                grid.addWidget(QLabel(label), r, c * 2)
                widget = var.entry(QLineEdit())
                if var is self.date_var:  # «AAAA o AAAA-MM-DD» no cabía en la columna: el resto, en la ayuda
                    widget.setPlaceholderText("AAAA-MM-DD")
                    widget.setToolTip("El año (AAAA) o la fecha entera (AAAA-MM-DD)")
                    widget.setMinimumWidth(widget.fontMetrics().horizontalAdvance("AAAA-MM-DD") + 24)
                    self.date_btn = _button("Elegir…", self.pick_date)
                    self.date_btn.setToolTip("Elegir la fecha en un calendario")
                    self.date_popup = None
                    date_row = _row(widget, self.date_btn, spacing=theme.SPACE["tight"])
                    date_row.setStretch(0, 1)
                    grid.addLayout(date_row, r, c * 2 + 1)
                    continue
                align = Qt.AlignmentFlag(0)
                if var is self.volume_var:  # un número: tan ancho como el título era otra pista falsa
                    widget.setMaximumWidth(widget.fontMetrics().horizontalAdvance("0000") + 24)
                    align = Qt.AlignmentFlag.AlignLeft
                # Título original ocupa el resto de su fila: la rejilla queda sin agujero
                grid.addWidget(widget, r, c * 2 + 1, 1, 3 if var is self.original_title_var else 1, align)
        grid.addWidget(QLabel("Géneros:"), 6, 0)
        subjects = self.subjects_var.entry(QLineEdit(placeholderText="separados por comas"))
        grid.addWidget(subjects, 6, 1, 1, 3)
        grid.addWidget(QLabel("Sinopsis:"), 7, 0, Qt.AlignmentFlag.AlignTop)
        self.synopsis = QPlainTextEdit()
        self.synopsis.setMinimumHeight(62)  # crece con el sitio que dejan las vistas previas
        self.synopsis.textChanged.connect(lambda: setattr(self, "_description", self.synopsis.toPlainText().strip()))
        grid.addWidget(self.synopsis, 7, 1, 1, 3)
        grid.setRowStretch(7, 1)
        titles = QMenu(self.root)
        titles.addAction("Mayúsculas al estilo español", self.fix_case)
        titles.addAction("Numeración uniforme (Capítulo 1, 2…)", self.fix_numbers)
        titles.addAction("Apartados sin nombre (Parte 1…) como separador", self.parts_as_breaks)
        self.cover_label = _label("", "muted")
        self.titles_btn = _menu_button("Títulos", titles)
        # Reemplazos y Glosario son herramientas del libro, no metadatos: viven en el menú Herramientas
        grid.addLayout(_row(_button("Portada…", self.choose_cover), self.titles_btn,
                            _button("Más datos…", self.edit_more_data), 1), 8, 0, 1, 4)
        grid.addLayout(_row(self.cover_label, 1, _button("Buscar en internet (AniList)…", self.search_online)),
                       9, 0, 1, 4)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        return panel

    def pick_date(self):
        """Abre un calendario junto al campo «Fecha» para elegir AAAA-MM-DD sin impedir escribir solo el año."""
        if self.date_popup is not None and shiboken6.isValid(self.date_popup[0]):
            self.date_popup[0].deleteLater()
        pop = QFrame(self.root, Qt.WindowType.Popup)
        pop.setObjectName("card")
        column = QVBoxLayout(pop)
        m = theme.SPACE["pad"]
        column.setContentsMargins(m, m, m, m)
        cal = QCalendarWidget(pop)
        cal.setLocale(QLocale(QLocale.Language.Spanish, QLocale.Country.Spain))
        cal.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        # Los fines de semana por defecto salen en rojo puro (ilegible en oscuro): usar colores del tema
        colors = theme.colors(self.dark)
        weekend = QTextCharFormat()
        weekend.setForeground(QColor(colors["muted"]))
        cal.setWeekdayTextFormat(Qt.DayOfWeek.Saturday, weekend)
        cal.setWeekdayTextFormat(Qt.DayOfWeek.Sunday, weekend)
        header = QTextCharFormat()
        header.setBackground(QColor(colors["card"]))
        header.setForeground(QColor(colors["muted"]))
        cal.setHeaderTextFormat(header)
        parsed = QDate.fromString(self.date_var.get().strip(), "yyyy-MM-dd")
        if parsed.isValid():
            cal.setSelectedDate(parsed)

        def choose(date):
            self.date_var.set(date.toString("yyyy-MM-dd"))
            pop.close()

        cal.clicked.connect(choose)
        cal.activated.connect(choose)
        column.addWidget(cal)
        pop.adjustSize()
        corner = self.date_btn.mapToGlobal(self.date_btn.rect().bottomRight())
        area = self.date_btn.screen().availableGeometry()
        x = max(area.left(), min(corner.x() - pop.width(), area.right() - pop.width()))
        y = corner.y() + 2
        if y + pop.height() > area.bottom():
            y = max(area.top(), self.date_btn.mapToGlobal(self.date_btn.rect().topLeft()).y() - pop.height() - 2)
        pop.move(x, y)
        pop.show()
        cal.setFocus()
        self.date_popup = pop, cal
        return pop, cal

    def toggle_data(self):
        """Los datos del libro en el sitio de las vistas previas, con la lista entera a la vista: encima de todo
        (antes) dejaban la lista y las vistas en unas pocas filas. «Ocultar datos» vuelve a las vistas."""
        shown = self.data_panel.isHidden()
        for widget in (self.views_head, self.pages, self.strip):
            widget.setVisible(not shown)
        self.data_panel.setVisible(shown)
        self.data_btn.setText("Ocultar datos" if shown else "Editar datos")
        self.data_btn.setIcon(_fold_icon(self.dark, shown))
        self.views_size = None
        qtk.after(0, self.redraw)

    def update_header(self):
        """Tarjeta del libro: título, y autor · grupo · serie y tomo · idioma."""
        title = self.title_var.get().strip() or (self.pdf.stem if self.pdf else "")
        self.book_title.setText(title)
        self.root.setWindowTitle(f"{self.pdf.name} — {APP_NAME}" if self.pdf else APP_NAME)
        series = self.series_var.get().strip()
        if series and self.volume_var.get().strip():
            series += f" · vol. {self.volume_var.get().strip()}"
        lang = self.lang_var.get().strip()
        parts = [self.author_var.get().strip(), self.publisher_var.get().strip(), series,
                 translate.LANGS.get(lang, lang)]  # «Español», no «es»
        self.book_line.setText(" · ".join(p for p in parts if p))

    def insert_page(self, name, lines, first=True, at=None):
        """Capítulo nuevo con título name y un párrafo por línea, antes del primer capítulo, al final o en el bloque
        at. Devuelve dónde quedó su título."""
        start = next((int(i) for i in self.tree.get_children() if self.tree.set(i, "inc") == ON), None)
        if at is None:
            at = start if start is not None and first else len(self.book.blocks)
        lines = [f"# {name}"] + [line.strip() for line in lines if line.strip()]
        self.apply_edits([(at, at, "\n\n".join(lines))], str(at))
        self.tree.set(str(at), "inc", ON)  # sin entrada propia en deshacer: Ctrl+Z quita la página entera
        self.tree.item(str(at), tags=(KIND_TAG[ON],))
        self.update_reviewed()
        self.update_preview()
        self.status.setText(f"Página «{name}» añadida · E para editarla · Ctrl+Z para quitarla")
        return at

    def character_page(self):
        """Página «Personajes» con los de la serie en AniList (character_dialog)."""
        if self.book:
            self.search_online(lambda item: self.character_dialog(item["characters"]), purpose="characters")

    def character_dialog(self, characters):
        """Personajes de AniList con casilla, nombre y nota editables. Solo los principales vienen marcados: los
        demás pueden destripar la historia. Cada fila cuenta cuántas veces sale el nombre en el libro: con 0 el
        nombre no está escrito como en la traducción."""
        if not characters:
            messagebox.showinfo("Página de personajes", "AniList no tiene personajes de esta serie.")
            return
        win, column = self.dialog("Personajes")
        column.addWidget(_label("Solo vienen marcados los principales: los demás pueden destripar la historia. "
                                "Escribe los nombres como en la traducción: «0 veces» es que no salen así en el libro.",
                                "muted"))
        grid_box = QWidget()
        grid = QGridLayout(grid_box)
        for n, text in enumerate(("", "Nombre", "Nota (opcional)", "Papel", "En el libro")):
            grid.addWidget(_label(text, "muted"), 0, n)
        rows = []

        def count(row):
            name = row["name"].text().strip()
            times = convert.count_matches(self.book, [(name, "")])[0][1] if name else 0
            row["count"].setText(convert.counted(times, "vez", "veces") if name else "")

        for n, (name, role) in enumerate(characters, 1):
            row = {"check": QCheckBox(), "name": QLineEdit(name), "note": QLineEdit(), "count": QLabel()}
            row["check"].setChecked(role == "MAIN")
            row["name"].setMinimumWidth(220)
            row["note"].setMinimumWidth(260)
            row["name"].textChanged.connect(lambda _, row=row: count(row))
            count(row)
            for k, widget in enumerate((row["check"], row["name"], row["note"], QLabel(ROLES.get(role, role)),
                                        row["count"])):
                grid.addWidget(widget, n, k)
            rows.append(row)
        grid.setRowStretch(len(rows) + 1, 1)
        scroll = QScrollArea()
        scroll.setWidget(grid_box)
        scroll.setWidgetResizable(True)
        scroll.setMinimumSize(760, 360)
        column.addWidget(scroll, 1)

        def save():
            chosen = [(r["name"].text().strip(), r["note"].text().strip()) for r in rows
                      if r["check"].isChecked() and r["name"].text().strip()]
            if not chosen:
                messagebox.showerror("Página de personajes", "Marca al menos un personaje.", parent=win)
                return
            # Dos puntos y no raya: la limpieza tipográfica pegaría la raya a la nota, como en un diálogo
            self.insert_page("Personajes", [f"<b>{name}</b>" + (f": {note}" if note else "") for name, note in chosen])
            win.close()

        column.addLayout(_row(1, _button("Añadir antes del primer capítulo", save, "primary"),
                              _button("Cancelar", win.close)))
        win.parts = {"rows": rows, "save": save}
        win.show()

    def add_page(self, parent=None, choices=None, done=None):
        """Página propia (créditos del grupo, agradecimientos, nota del traductor) como capítulo nuevo: desde el
        editor (Insertar → «Página nueva…»), tras su capítulo, antes del primero o al final. Se deshace con Ctrl+Z.
        done(título, líneas, dónde): lo que hace el editor; sin él, se inserta aquí."""
        if not self.book:
            return
        choices = choices or ["Antes del primer capítulo", "Al final del libro"]
        self.close_tools(["page_window"])
        win, column = self.dialog("Página nueva", parent=parent)
        title = QLineEdit("Nota del traductor")
        body = QPlainTextEdit()
        body.setPlaceholderText("Un párrafo por línea. <i>cursiva</i> y <b>negrita</b>, como en «Editar texto…».")
        body.setMinimumSize(520, 220)
        where = qtk.Var(choices[0])
        column.addWidget(_label("Título", "muted"))
        column.addWidget(title)
        column.addWidget(_label("Texto", "muted"))
        column.addWidget(body, 1)

        def save():
            name = title.text().strip()
            if not name:
                messagebox.showerror("Página nueva", "Escribe un título.", parent=win)
                return
            win.close()
            if done:
                done(name, body.toPlainText().splitlines(), where.get())
            else:
                self.insert_page(name, body.toPlainText().splitlines(), where.get().startswith("Antes"))

        where.set(choices[0])
        column.addLayout(_row(_label("Dónde:"), _combo(where, choices, 22), 1,
                              _button("Añadir", save, "primary"), _button("Cancelar", win.close)))
        win.show()
        win.parts = {"title": title, "body": body, "where": where, "save": save, "choices": choices}
        self.page_window = win

    def edit_more_data(self):
        """«Más datos…»: lo de la página de título y del catálogo que no cabe en el panel. Aceptar lo guarda."""
        if not self.book:
            return
        win, column = self.dialog("Más datos del libro")
        column.addWidget(_label("Salen en la página de título (Opciones → Páginas) y en los datos del EPUB que leen "
                                "Calibre y los lectores.", "muted"))
        grid = QGridLayout()
        entries = {}
        for n, (name, label) in enumerate(MORE_FIELDS[:-1]):  # los enlaces, abajo en su caja
            entries[name] = QLineEdit(getattr(self, f"{name}_var").get())
            entries[name].setMinimumWidth(240)  # el nombre japonés o un enlace se leen enteros
            grid.addWidget(QLabel(f"{label}:"), n // 2, (n % 2) * 2)
            grid.addWidget(entries[name], n // 2, (n % 2) * 2 + 1)
        hints = {"book_type": "Novela ligera", "rating": "de 0 a 5, como 4,5", "isbn": "978-…",
                 "relay": "chn-ing: Nombre", "revised": "08.04.2026", "source_url": "https://…",
                 "author_native": "橘 公司", "franchise": "reúne varias series"}
        for name, hint in hints.items():
            entries[name].setPlaceholderText(hint)
        column.addLayout(grid)
        column.addWidget(QLabel("Enlaces (uno por línea, «Texto = https://…»):"))
        links = QPlainTextEdit(self.links_var.get())
        links.setFixedHeight(70)
        column.addWidget(links)
        chosen = [self.title_image_var.get()]
        picture = _label("", "muted")

        def show_picture():
            found = next((b for b in self.book.blocks if b.kind == "image" and b.image and chosen[0]
                          and convert.image_key(b.image) == chosen[0]), None)
            picture.setText(f"Ilustración de la página de título: página {found.page}" if found
                            else "La página de título va sin ilustración")

        def pick_picture():
            box, inner = self.dialog("Ilustración de la página de título", parent=win)
            inner.addWidget(self.illustration_grid(lambda k: (chosen.__setitem__(0, convert.image_key(
                self.book.blocks[k].image)), show_picture(), box.close())), 1)
            box.show()
            self.picture_window = box

        def save():
            for name, entry in entries.items():
                getattr(self, f"{name}_var").set(entry.text().strip())
            self.links_var.set(links.toPlainText().strip())
            self.title_image_var.set(chosen[0])
            win.close()

        show_picture()
        column.addLayout(_row(picture, 1, _button("Elegir ilustración…", pick_picture),
                              _button("Sin ilustración", lambda: (chosen.__setitem__(0, ""), show_picture()))))
        column.addLayout(_row(1, _button("Aceptar", save, "primary"), _button("Cancelar", win.close)))
        win.show()
        self.more_window = win, entries, links, save

    def search_online(self, then=None, purpose=""):
        """Busca la serie en AniList; la elegida va a then (por defecto, apply_online)."""
        series = (self.series_var.get() or self.title_var.get()).strip()
        if not series:
            messagebox.showinfo("Buscar en internet", "Escribe primero la serie o el título del libro.")
            return
        if self.run(_lookup, (series,), lambda found: self.pick_online(found, series, then, purpose=purpose), busy="Buscando…"):
            self.status.setText(f"Buscando «{series}» en AniList…")

    def pick_online(self, found, series, then=None, purpose=""):
        """Lista de lo que encontró AniList: doble clic o Aceptar lleva la serie a then (apply_online: rellena
        los campos vacíos)."""
        then = then or self.apply_online
        self.status.setText("")
        if not found:
            messagebox.showinfo("Buscar en internet", f"AniList no encontró «{series}» entre las novelas ligeras.\n\n"
                                "Prueba a escribir en Serie el nombre en japonés romanizado o en inglés.")
            return
        self.close_tools(["online_window"])  # la búsqueda nueva sustituye a la anterior
        title = "Página de personajes: elige la serie" if purpose == "characters" else "Resultados de AniList"
        hint = ("Busco los personajes en AniList. ¿Cuál es la serie de este libro?" if purpose == "characters"
                else f"AniList encontró {convert.counted(len(found), 'serie parecida', 'series parecidas')} "
                     f"a «{series}». Elige la de este libro: de ella salen los datos.")
        win, column = self.dialog(title)
        column.addWidget(_label(hint, "muted"))
        # La más parecida primero y elegida: AniList ordena por popularidad y ponía delante otra serie del autor
        found = sorted(found, key=lambda item: -_title_score(series, item))
        box = QListWidget()
        box.setWordWrap(True)  # los nombres largos en dos líneas, no con barra horizontal
        box.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        box.setItemDelegate(_OnlineItem(box, lambda: theme.colors(self.dark)))
        for item in found:
            main, sub = _split_online_name(item)
            box.addItem(f"{main}\n{sub}" if sub else main)
        box.setCurrentRow(0)
        box.setMinimumWidth(620)
        column.addWidget(box, 1)
        win.recolor = lambda _: box.viewport().update()

        def pick():
            if box.currentRow() >= 0:
                win.close()
                then(found[box.currentRow()])

        box.itemDoubleClicked.connect(lambda _: pick())
        column.addLayout(_row(1, _button("Aceptar", pick, "primary"), _button("Cancelar", win.close)))
        self.show_late(win, "La búsqueda en AniList")
        self.online_window = win, box, pick

    def apply_online(self, item):
        """Solo rellena lo vacío: lo escrito a mano o leído del PDF no se pisa."""
        fill = [(label, var, item[key]) for key, label, var in (
            ("author", "Autor", self.author_var), ("illustrator", "Ilustrador/a", self.illustrator_var),
            ("original_title", "Título original", self.original_title_var), ("subjects", "Géneros", self.subjects_var),
            ("romaji_title", "Título romanizado", self.romaji_title_var),
            ("author_native", "Autor en japonés", self.author_native_var),
            ("illustrator_native", "Ilustrador en japonés", self.illustrator_native_var))
            if item.get(key) and not var.get().strip()]
        description = item["description"] if item["description"] and not self.description.strip() else ""
        if not fill and not description:
            messagebox.showinfo("Datos de AniList", "No hay nada que rellenar: esos datos ya están en la ventana.")
            return
        lines = [f"{label}: {value}" for label, _, value in fill]
        if description:
            lines.append(f"Sinopsis (en inglés, puedes cambiarla en «Sinopsis…»): {description[:100]}…")
        if not messagebox.askyesno("Datos de AniList", "Se rellenarán los campos vacíos:\n\n" + "\n".join(lines)):
            return
        for _, var, value in fill:
            var.set(value)
        if description:
            self.description = description
        self.status.setText("Datos tomados de AniList")

    def series_panel(self):
        """Los tomos de la carpeta con su estado; doble clic abre uno."""
        folder = self.pdf.parent if self.pdf else filedialog.askdirectory(initialdir=self.settings.get("folder"))
        if not folder:
            return
        # El nombre de la serie del libro abierto; si no, el de la carpeta («Serie · pdf» no decía nada)
        series = self.series_var.get().strip() if self.pdf and Path(folder) == Path(self.pdf).parent else ""
        win, column = self.dialog(f"Serie · {series or Path(folder).name}")
        # «Avisos del EPUB»: los de check_epub al generar, no los del informe de calidad (decía «Ninguno» con 12)
        warn_w = max(140, self.root.fontMetrics().horizontalAdvance("Avisos del EPUB") + 28)
        table = qtk.RowList(("pdf", "state", "warn", "sent"),
                            {"pdf": "Tomo", "state": "Estado", "warn": "Avisos del EPUB", "sent": "Enviado"},
                            {"state": 200, "warn": warn_w, "sent": 130}, stretch="pdf")
        table.setWordWrap(False)
        table.setMinimumSize(800, 420)
        sources = _sources(folder)
        missing = _missing_volumes(sources)
        if missing:
            column.addWidget(_label(missing, "warn"))
        for pdf in sources:
            state = _read_review(pdf)
            problems = state.get("problems") if state else None
            warn = "—" if problems is None or not _volume_epub(pdf).exists() else len(problems) or "Ninguno"
            table.insert("", "end", iid=str(pdf), values=(pdf.name, _volume_status(pdf), warn,
                                                          _sent_text(_volume_epub(pdf))))
        def open_selected():
            if table.selection():
                self.open_path(table.selection()[0])
                win.close()

        open_btn = _button("Abrir", open_selected, "primary")
        open_btn.setEnabled(False)
        table.selected.connect(lambda: open_btn.setEnabled(bool(table.selection())))
        table.double_clicked.connect(lambda _: open_selected())
        # Al abrir queda elegido el tomo actual (o el primero) para que «Abrir» responda sin un clic previo
        children = table.get_children()
        if children:
            current = (str(self.pdf) if self.pdf and table.exists(str(self.pdf)) else
                       next((i for i in children if self.pdf
                             and os.path.normcase(os.path.abspath(i)) == os.path.normcase(os.path.abspath(self.pdf))),
                            children[0]))
            table.selection_set(current)
            table.see(current)
            open_btn.setEnabled(True)
        column.addWidget(table, 1)
        column.addLayout(_row(_label("Doble clic o «Abrir» para abrir el tomo", "muted"), 1,
                              open_btn, _button("Cerrar", win.close)))
        win.show()
        self.series_window = win, table
