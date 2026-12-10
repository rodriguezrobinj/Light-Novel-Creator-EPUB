"""Análisis del documento y ensamblado de sus páginas en un libro editable."""

import collections
import html
import os
import re
import unicodedata
from dataclasses import replace
from pathlib import Path

import pymupdf

from lnc.util import registro

from .document_io import open_pdf
from .images import _image_uses, _jpeg
from .markup import BULLETS, SCENE_BREAK, _letters, _plain
from .model import Block, Book, BookError, Row, _series_volume
from .pdf_layout import (
    BAND,
    CHAPTER_LABEL,
    DOT_LEADER,
    HEADING_DECOR,
    KEYWORDS,
    LABEL_DECOR,
    SHOUT,
    _Table,
    _attach_notes,
    _borderless_tables,
    _caption,
    _column_layout,
    _drawn,
    _first_group,
    _footnotes,
    _frames,
    _grid_tables,
    _illustration,
    _image_coverage,
    _image_info,
    _images,
    _initial,
    _is_heading,
    _is_toc,
    _join,
    _join_drop_caps,
    _join_labels,
    _key,
    _label,
    _links_only,
    _ornament_image,
    _ornaments,
    _picture_image,
    _rect,
    _render,
    _rows,
    _strip_margins,
    _title,
    _toc_entries,
    _toc_match,
)
from .pdf_ocr import _image_lines, _image_title, _renumber
from .pdf_profile import _column_profile, _document_profile, _paragraph_break, _sentence_end
from .sections import BARE_PART, LINKS, TOC_SKIPPED, _credits, is_subpart, link_sections


# Preliminares con texto que no son capítulos aunque lleven prosa debajo
FRONT_MATTER = re.compile(r"\W*(personajes|characters|sinopsis|synopsis|cr[ée]ditos|credits|staff|glosario|glossary"
                          r"|dramatis personae)\b", re.I)
ART_SECTION = re.compile(r"(?:ilustraci[oó]n(?:es)?|illustrations?)(?:\s+(?:adicional(?:es)?|sin texto|extra|bonus))*", re.I)
EXTRA_SUBTITLE = re.compile(r"historia extra\s*:", re.I)
BROKEN_SMALL_CAPS = re.compile(r"\w*[\u0100-\u024f]\w*[\u0100-\u024f]\w*(?: \d+)?")
GLUED_CHAPTER = re.compile(r"(?:chapter|cap[ií]tulo)\s+\d+(?=[^\W\d_])", re.I)
CHAPTER_LETTERS = 1500  # prosa suficiente para distinguir una sección de una portadilla


@registro.timed
def analyze(pdf_path, progress=None):
    """Lee el PDF, EPUB o Word (.docx) y lo devuelve como bloques, con los títulos de capítulo candidatos."""
    lower = str(pdf_path).lower()
    if lower.endswith(".epub"):  # su HTML tal cual: el libro sale igual, con lo que se cambie
        from lnc.motor import faithful
        return faithful.read_epub(pdf_path, progress)
    if lower.endswith((".docx", ".doc")):
        from . import docx_input
        return docx_input.read_docx(pdf_path, progress)
    kind = "PDF"
    try:
        doc = open_pdf(pdf_path)
    except Exception as e:
        # el texto de MuPDF va en inglés («Failed to open file… as type pdf»): al usuario, la causa en español
        empty = os.path.isfile(pdf_path) and os.path.getsize(pdf_path) == 0
        raise BookError(f"No se pudo abrir el {kind}: " + ("el archivo está vacío." if empty
                                                          else "no es un PDF o está dañado.")) from e
    with doc:
        if doc.needs_pass:
            raise BookError(f"El {kind} está protegido con contraseña.")
        if not doc.page_count:  # cortado (descarga a medias): MuPDF lo repara sin páginas; no es un escaneado
            raise BookError(f"No se pudo abrir el {kind}: está dañado o incompleto (¿una descarga a medias?).")
        n = doc.page_count
        pages, page_infos, cap_spans = [], [], {}  # page_infos evita pedir dos veces los datos de imagen
        fragments, tables, drawings, heights, widths = [], [], [], [], []
        for i, page in enumerate(doc):
            page_infos.append(page.get_image_info())
            fragments.append({})
            rows = _rows(page, page_infos[-1], cap_spans, fragments[-1])
            drawings.append(page.get_drawings())
            heights.append(page.rect.height)
            widths.append(page.rect.width)
            tables.append(_grid_tables(page, drawings[-1], rows) if rows else [])
            if tables[-1]:
                for r in rows:
                    cap_spans.pop(id(r), None)
                fragments[-1].clear()
                rows = _rows(page, page_infos[-1], cap_spans, fragments[-1], exclude=[t.box for t in tables[-1]])
            pages.append(rows)
            if progress:
                progress(i + 1, 2 * n)
        pages = _strip_margins(pages, heights)
        if not any(pages) and not any(tables):
            raise BookError(f"El {kind} no tiene texto (parece escaneado). Hace falta OCR, que no está soportado.")

        sizes = collections.Counter()  # tamaño de letra -> caracteres
        for rows in pages:
            for r in rows:
                sizes[r.size] += len(r.text)
        if not sizes:  # Un PDF puede tener solo texto dentro de celdas.
            sizes.update(r.size for ts in tables for t in ts for row in t.rows for cell in row.cells for r in cell)
        body = sizes.most_common(1)[0][0]
        pages = [_join_drop_caps(rows, body, cap_spans) for rows in pages]
        outline_entries = [(level, title, p) for level, title, p in doc.get_toc() if 1 <= p <= n]
        for level, title, p in outline_entries:
            label, _, name = title.partition(":")
            rows = pages[p - 1]
            if level != 1 or not name or not CHAPTER_LABEL.fullmatch(label):
                continue
            # Eminence 7 A5: la etiqueta en versalitas tiene un mapa de glifos dañado; el marcador la completa.
            for r, following in zip(rows[:3], rows[1:4]):
                if (BROKEN_SMALL_CAPS.fullmatch(r.text) and 0 < following.y - r.y < 2.2 * following.size
                        and abs(r.x0 + r.x1 - following.x0 - following.x1) < 2 * body
                        and (key := _key(unicodedata.normalize("NFKC", following.text)))
                        and _key(unicodedata.normalize("NFKC", name)).startswith(key)):
                    r.text = label
                    r.html = html.escape(label)
                    break
        # Oukoku 3: el título está en una imagen. En Mitsuha 7 el marcador de esa página lo lee mejor.
        marked_pages = {p for _, _, p in outline_entries}
        image_lines = [_image_lines(page, rows, infos, body) if infos else []
                       for page, rows, infos in zip(doc, pages, page_infos)]
        spots = collections.Counter(tuple(round(v) for v in b) for boxes in image_lines for b in boxes)
        found = [(i, b, text) for i, (page, boxes) in enumerate(zip(doc, image_lines)) if i + 1 not in marked_pages
                 for b in boxes if spots[tuple(round(v) for v in b)] <= 2 and (text := _image_title(page, b))]
        # Con huecos entre títulos del OCR, no se puede deducir la numeración de sus vecinos.
        titles = [_renumber([text])[0] for *_, text in found] if marked_pages else _renumber([text for *_, text in found])
        for (i, b, _), text in zip(found, titles):
            pages[i] = sorted(pages[i] + [Row(text, html.escape(text), b.x0, b.x1, b.y1, round(body * 1.5, 1), True)],
                              key=lambda r: r.y)
            # Sus trozos ya son texto: el guion centrado del título de dos líneas de Farming Life 2 (pág. 199) pasaba
            # por adorno de escena
            page_infos[i] = [info for info in page_infos[i] if not b.contains(pymupdf.Rect(info["bbox"]))]
        # Título por tamaño o negrita, o porque el PDF lo marca: hay subtítulos del tamaño del texto
        # ("El lado de la bruja") que solo se distinguen por su marcador de nivel 2.
        bookmarks = collections.defaultdict(set)
        subtitle_keys = collections.defaultdict(set)
        for level, title, p in outline_entries:
            if key := _key(title):
                bookmarks[p - 1].add(key)
                if level > 1:
                    subtitle_keys[p - 1].add(key)
        # Strongest Exorcist 2-6 («Acto 1»), Kage 5: títulos del índice impreso en letra de texto, sin negrita
        toc_pages, toc_keys, toc_sub, in_toc = set(), [], set(), False
        for i, (page, rows) in enumerate(zip(doc, pages)):
            if not rows:
                continue
            in_toc = _is_toc(rows) or (in_toc and _links_only(page, rows))
            if in_toc:
                toc_pages.add(i)
                toc_keys += [k for title, _ in _toc_entries(rows) if (k := _key(title))]
                # Entrada sangrada: un subtítulo colgado de su capítulo («Lado de la bruja» en el «Contenido» que
                # escribe write_pdf, Maryoku 1 A5). Es título, pero no capítulo
                # el margen de las entradas, no el de un enlace o el título de la página (Easygoing 1)
                left = min((r.x0 for r in rows if DOT_LEADER.search(r.text)), default=float("inf"))
                toc_sub |= {k for r in rows if r.x0 > left + body * 0.8
                            for title, _ in _toc_entries([r]) if (k := _key(title))}
        toc_exact = set(toc_keys)
        toc_long = [k for k in dict.fromkeys(toc_keys) if len(k) >= 10]

        # Maryoku 8: los marcadores de nivel 2 enseñan la firma de «El lado de Beretta».
        subtitle_styles = collections.defaultdict(set)
        for i in subtitle_keys.keys() | (set(range(n)) if toc_sub else set()):
            if i in toc_pages:
                continue
            for r in pages[i]:
                if abs(r.size - body) <= body * 0.2:
                    key = _key(r.text)
                    if key and (key in subtitle_keys.get(i, ()) or key in toc_sub):
                        subtitle_styles[r.size, r.typeface].add(key)
        subtitle_styles = {style for style, keys in subtitle_styles.items() if len(keys) >= 2}
        first_marked_chapter = min((p - 1 for level, title, p in outline_entries
                                    if level == 1 and KEYWORDS.match(title)), default=0)

        frames = [[b for b in _frames(page, d) if not any(t.box.intersects(b) for t in ts)]
                  for page, d, ts in zip(doc, drawings, tables)]
        repeats = collections.Counter(tuple(round(v) for v in b) for page_frames in frames for b in page_frames)
        frames = [[b for b in page_frames if repeats[tuple(round(v) for v in b)] <= max(3, n // 5)]
                  for page_frames in frames]

        def in_contents(r):
            key = _key(r.text)
            # un enlace del índice («PATREON.COM/…», Mitsuha 11) es publicidad, no un título
            # empieza como un título (mayúscula o cifra): «inicio» a media frase es prosa
            initial = r.text.lstrip(LABEL_DECOR + HEADING_DECOR)[:1]
            # una clave corta con «!», «?» o comillas al final es un grito del diálogo («¡VAN!», Easygoing 1 A5)
            shout = len(key) < 10 and r.text.rstrip()[-1:] in "!?»\"”’)…"
            return (bool(key) and not (r.drop_cap or _initial(r.text)) and len(r.text) <= 90
                    and not r.text.endswith((".", ",", ";")) and not LINKS.search(r.text)
                    and (initial.isupper() or initial.isdigit()) and not shout) and (
                key in toc_exact or (len(key) >= 10 and any(
                    len(key) <= len(tk) + 20 and (key.startswith(tk) or tk.startswith(key)) for tk in toc_long)))

        columns, gutter = {}, None
        for i, rows in enumerate(pages):
            layout = None if i in toc_pages else _column_layout(rows, fragments[i], widths[i], heights[i], gutter)
            gutter = None
            if layout:
                gutter, columns[i] = layout

        def mark_headings(i, rows, hits):
            normal = [r for r in rows if abs(r.size - body) < 0.5]
            left, right = min((r.x0 for r in normal), default=0), max((r.x1 for r in normal), default=0)
            page_marks = bookmarks[i]
            # Jitsu wa Ore 3 enmarca solo el título de portada, y Kage 5 enmarca toda la portadilla.
            local_frames = [f for f in frames[i] if abs(f) < widths[i] * heights[i] * 0.7 and any(
                f.x0 <= (r.x0 + r.x1) / 2 <= f.x1 and f.y0 <= r.y - r.size * 0.35 <= f.y1 for r in normal)]
            infer_subtitles = i not in toc_pages
            for j, r in enumerate(rows):
                if r.drop_cap or _initial(r.text):
                    continue
                key = _key(r.text) if page_marks else ""
                marked = key in page_marks or (r.bold and len(key) >= 4 and any(key in mark for mark in page_marks))
                # Eminence 7 A5 en inglés pega al índice fragmentos de prosa como «CHAPTER 5Was it …».
                if i < first_marked_chapter and not marked and GLUED_CHAPTER.match(r.text):
                    continue
                toc_hit = id(r) in hits
                r.starts = toc_hit or (len(key) >= 4 and any(mark.startswith(key) for mark in page_marks))
                r.subtitle = False
                # The World's Strongest Witch: «Obtained Title: …» va en negrita algo más grande, pero con la sangría
                # del párrafo y sin centrar: es texto destacado. Los subtítulos van al margen o centrados
                heading = (_is_heading(r, body) and not (
                    normal and r.size < body * 1.3 and r.x0 > left + body * 0.8 and not KEYWORDS.match(r.text)
                    and abs((r.x0 + r.x1 - left - right) / 2) > (right - left) * 0.05)
                    or (r.bold and bool(BARE_PART.fullmatch(r.text.strip()))))
                # Maryoku 1, pág. 171: «Historia extra: …» comparte tamaño con la narración y lleva aire.
                if ((subtitle_styles or r.bold) and infer_subtitles and len(r.text) <= 100
                        and j + 1 < len(rows) and not (marked or toc_hit)):
                    known_style = (r.size, r.typeface) in subtitle_styles
                    extra = r.bold and abs(r.size - body) < 0.5 and EXTRA_SUBTITLE.match(r.text)
                    if (known_style or extra) and (abs(r.x0 - left) <= body * 0.5
                            or abs((r.x0 + r.x1 - left - right) / 2) <= (right - left) * 0.05):
                        following = rows[j + 1]
                        before = r.y - rows[j - 1].y if j else float("inf")
                        r.subtitle = (len(following.text) >= 30 and bool(_key(r.text)) and following.typeface != r.typeface
                                      and before >= body * 1.45 and following.y - r.y >= body * 1.45)
                # The World's Strongest Witch: la cabecera de una ventana de estado pertenece al marco.
                if (heading or r.subtitle) and not (marked or toc_hit) and (
                        any(f.x0 <= (r.x0 + r.x1) / 2 <= f.x1 and f.y0 <= r.y - r.size * 0.35 <= f.y1
                            for f in local_frames) or SHOUT.fullmatch(r.text)):
                    heading = r.subtitle = False
                r.heading = marked or toc_hit or heading or r.subtitle

        for i, rows in enumerate(pages):
            # Eminence 7 repite el índice en inglés: tres coincidencias forman otra lista de capítulos.
            hits = {id(r) for r in rows if in_contents(r)} if toc_exact and i not in toc_pages else set()
            mark_headings(i, rows, hits if len(hits) < 3 else set())
            if i in columns:
                groups = columns[i]
                hits = {id(r) for group in groups for r in group if in_contents(r)} if toc_exact else set()
                for group in groups:
                    mark_headings(i, group, hits if len(hits) < 3 else set())

        uses = _image_uses(doc)
        # Primera página con un capítulo: lo anterior son preliminares (portadilla, créditos, logos)
        first_chapter = next((i for i, rows in enumerate(pages) if rows and not _is_toc(rows) and any(
            r.heading and KEYWORDS.match(r.text.strip(LABEL_DECOR)) for r in rows)), 0)  # sin capítulos: nada
        blocks, skipped = [], []
        heading_size = {}  # id del bloque de título -> tamaño de su letra: los subtítulos van menores
        inferred_subtitles = {}
        para, last_room, last_text = None, 0.0, ""
        toc = False  # la página anterior era el índice
        contents = []  # títulos del índice impreso
        repeated = ""  # título que la página anterior ya emitió junto a su ilustración
        follow = ""  # título de la portadilla anterior: la página siguiente lo repite antes del texto
        for i, row_fragments in enumerate(fragments):
            if i in toc_pages or i in columns or len(row_fragments) < 3:
                continue
            plain_tables, consumed = _borderless_tables(pages[i], row_fragments, widths[i], body, frames[i])
            if plain_tables:
                tables[i] = sorted(tables[i] + plain_tables, key=lambda t: t.box.y0)
                pages[i] = [r for r in pages[i] if id(r) not in consumed]
        inside_pages = [{id(r): f for r in rows if not r.heading for f in page_frames
                         if pymupdf.Point((r.x0 + r.x1) / 2, r.y - r.size * 0.35) in f}
                        for rows, page_frames in zip(pages, frames)]
        # Las dos columnas intercalan líneas y márgenes: cada columna lleva su perfil (_column_profile)
        profiles, indent_style = _document_profile(pages, body, inside_pages, toc_pages | columns.keys())
        digests, last_boxes = {}, []
        previous_table, table_tail, table_header = None, None, None
        for i, (page, rows) in enumerate(zip(doc, pages)):
            num = i + 1
            groups, page_tables = columns.get(i), tables[i]
            if groups:
                rows = [r for group in groups for r in group]
            if progress:
                progress(n + num, 2 * n)
            pending, repeated = repeated, ""
            # Eminence 7: tras la portadilla, la página repite etiqueta (pequeña) y nombre encima del texto
            if follow and rows and _key(rows[0].text) and _key(rows[0].text) in follow:
                lead = next((j for j, r in enumerate(rows) if abs(r.size - body) < 0.5), len(rows))
                lost = sum(_letters(r.text) for r in rows[:lead] if _key(r.text) not in follow)  # lo ya dicho no avisa
                if lost:
                    skipped.append((num, lost, "título repetido tras su portadilla, omitido"))
                if groups:
                    removed = {id(r) for r in rows[:lead]}
                    groups = [[r for r in group if id(r) not in removed] for group in groups]
                rows = rows[lead:]
            follow = ""
            # Eminence 7: portadilla con el nombre arriba, «Chapter 1» enorme abajo y la marca del libro en letra
            # diminuta. La marca se quita y la etiqueta se une al nombre: eran tres capítulos con la repetición
            if not (groups or page_tables) and any(r.heading for r in rows) and all(
                    r.heading or r.size < body * 0.6 for r in rows):
                rows = [r for r in rows if r.heading]
                label = _label(rows[-1])
                if len(rows) >= 2 and label and CHAPTER_LABEL.fullmatch(label) and not _label(rows[0]):
                    group = _first_group(rows[:-1]) + rows[-1:]
                    text = f"{label}: {' '.join(r.text for r in group[:-1])}"
                    rows = [replace(rows[-1], text=text, html=html.escape(text), box=_rect(group),
                                    x0=min(r.x0 for r in group), x1=max(r.x1 for r in group))]
                    follow = _key(text)
            headings = [r for r in rows if r.heading]
            infos = _image_info(page, digests, page_infos[i])
            table_boxes = [t.box + (-3, -3, 3, 3) for t in page_tables]
            page_drawings = drawings[i] if not table_boxes else [d for d in drawings[i] if not any(
                box.contains(d["rect"]) for box in table_boxes)]
            drawn = _drawn(page, page_drawings)
            before, last_boxes = last_boxes, [info["bbox"] for info in infos + drawn]  # las de la anterior: cabeceras
            images = _images(page, infos, uses)
            short = sum(len(r.text) for r in rows) < 200
            # Kage 5 repite una lámina negra entre capítulos, en páginas sin texto.
            boxes = [p.box for p in images if not rows or not p.repeated]
            coverage = _image_coverage(page, boxes) if short else 0
            covered = coverage > 0.5
            outside = covered and any(not any(box.y0 <= r.y <= box.y1 for box in boxes) for r in rows)
            if covered and not page_tables and not headings and (coverage >= 0.85 or not outside):
                blocks.append(Block("image", num, image=_render(page, crop=True, images=images)))
                para = None
                continue
            # Se guarda la portadilla si el título se repite o anuncia una lámina (Strongest Exorcist 1–6).
            repeat_title = covered and i + 1 < n and _title(rows) == _title(pages[i + 1])
            plate = coverage >= 0.85 and len(rows) == 1 and ART_SECTION.fullmatch(rows[0].text.strip())
            if covered and rows and not page_tables and len(headings) == len(rows) and (repeat_title or plate):
                group = _first_group(rows)
                blocks.append(Block("heading", num, html.escape(" ".join(r.text for r in group)), rect=_rect(group)))
                blocks.append(Block("image", num, image=_render(page, crop=True, images=images)))
                para, repeated = None, _title(rows) if repeat_title else ""
                continue
            if not rows and not page_tables:
                art = pymupdf.Rect()
                for picture in images:
                    if not picture.repeated:
                        art |= picture.box
                if abs(art) >= 0.15 * abs(page.rect):  # Witch 1: la portadilla con el logo ocupa el 45 %
                    blocks.append(Block("image", num, image=_jpeg(page.get_pixmap(dpi=150, clip=art), 85)))
                    para = None
                continue
            toc = _is_toc(rows) or (toc and _links_only(page, rows))
            if toc:  # se apunta: si no era el índice, se habría perdido una página de texto
                skipped.append((num, sum(map(_letters, (r.text for r in rows))), TOC_SKIPPED))
                contents += _toc_entries(rows)
                continue
            # Página de diseño de los preliminares (portadilla con logo y créditos): poco texto y alguna
            # imagen propia. Se conserva entera, como imagen, para no perder su composición.
            if i < first_chapter and short and not page_tables and any(
                    picture.xrefs and picture.share >= 0.02 and not picture.repeated for picture in images):
                blocks.append(Block("image", num, image=_render(page)))
                para = None
                continue
            heading_only = bool(rows) and not (groups or page_tables) and len(headings) == len(rows)
            if heading_only:
                kept = _first_group(rows)
                dropped = sum(_letters(r.text) for r in rows[len(kept):])
                if dropped:
                    skipped.append((num, dropped, "títulos repetidos de una página de título, omitidos"))
                rows = kept
            profile = profiles[i]
            column_profiles = {}
            if groups:
                joined = [_join_labels(group) for group in groups]
                for k, group in enumerate(joined):
                    local = _column_profile(group, body, profile) if k in (1, 2) and group else profile
                    column_profiles.update((id(r), (k, local)) for r in group)
                rows = [r for group in joined for r in group]
            else:
                rows = _join_labels(rows)
            rows, notes = _footnotes(rows, body, page.rect.height)
            start = len(blocks)
            inside = inside_pages[i]
            # Dentro de un recuadro cuentan sus márgenes para la sangría y el ajuste de palabras.
            edges = {}
            for r in rows:
                if id(r) in inside and not r.heading:
                    key = id(inside[id(r)])
                    lo, hi = edges.get(key, (r.x0, r.x1))
                    edges[key] = (min(lo, r.x0), max(hi, r.x1))
            figures, overlay = _illustration(page, images, rows) if not heading_only else ([], None)
            prev = None
            column = None
            ornaments = _ornaments(page, rows, infos + drawn, before)
            # Solo el primer adorno al pie abre escena en la página siguiente (Eminence 7, pág. 58).
            bottom = max((r.y for r in rows), default=0) if groups or page_tables else rows[-1].y
            end = next((j + 1 for j, (y, _) in enumerate(ornaments) if y >= bottom), len(ornaments))
            # En dos columnas, una tabla o un adorno de la derecha sale entre las líneas de su columna
            gutter = None
            if groups and groups[1] and groups[2]:  # mitad del canal entre las dos columnas
                gutter = (max(r.x1 for r in groups[1]) + min(r.x0 for r in groups[2])) / 2

            def place(y, box):
                if gutter is None:
                    return 0, y
                inner = [r.y for group in groups[1:3] for r in group]
                top, bottom = min(inner, default=y), max(inner, default=y)
                return (0 if box.y1 <= top else 3 if box.y0 >= bottom else 2 if box.x0 >= gutter else 1), y

            def order(r):
                return (column_profiles[id(r)][0] if groups else 0), r.y

            items = collections.deque(sorted(
                [(place(y, pymupdf.Rect(o["bbox"])), o) for y, o in ornaments[:end]]
                + [(place(p.box.y1, p.box), p) for p in figures]
                + [(place(t.box.y0, t.box), t) for t in page_tables], key=lambda item: item[0]))
            figure = None  # la ilustración cuyo pie se está leyendo: un pie puede tener varias líneas
            for r in [*rows, None]:
                if r is not None and groups:
                    k, profile = column_profiles[id(r)]
                    if k != column:
                        prev, para, column, figure = None, None, k, None
                while items and (r is None or items[0][0] < order(r)):
                    _, item = items.popleft()
                    if isinstance(item, _Table):
                        continues = (previous_table is not None and blocks and blocks[-1] is table_tail
                                     and table_tail.page == num - 1
                                     and item.follows(previous_table, heights[i - 1], heights[i]))
                        repeated_header = continues and table_header == item.rows[0].signature()
                        blocks.extend(item.blocks(num, first=not continues, repeated=repeated_header))
                        if not continues:
                            table_header = item.rows[0].signature() if item.head else None
                        previous_table, table_tail = item, blocks[-1]
                        prev, figure = None, None
                    elif isinstance(item, dict):  # conserva el original del adorno para el editor
                        if blocks and blocks[-1].kind != "break":
                            blocks.append(Block("break", num, image=_ornament_image(doc, page, item),
                                                rect=tuple(item["bbox"])))
                        figure = None
                    else:
                        figure, caption_box = item, item.box
                        blocks.append(Block("image", num, image=_picture_image(doc, page, figure), rect=tuple(figure.box)))
                        prev = None
                    para = None
                if r is None:
                    break
                # Un separador o un título bajo la ilustración no son su pie; con aire de párrafo, el pie ya acabó
                first_line = figure is not None and caption_box is figure.box
                if figure is not None and not (r.heading or SCENE_BREAK.fullmatch(r.text)) and (
                        first_line or r.y - caption_box.y1 <= profile.split) and (
                        align := _caption(r, caption_box, profile.right)) is not None:
                    if first_line:
                        blocks.append(Block("p", num, r.html, align=align, rect=_rect([r])))
                    else:  # la línea siguiente del mismo pie, con la palabra partida por guion unida
                        blocks[-1].html = _join(blocks[-1].html, r.html)
                        blocks[-1].rect = _rect([blocks[-1], r])
                    caption_box = pymupdf.Rect(figure.box.x0, figure.box.y0, figure.box.x1, r.y)
                    prev = None
                    continue
                figure = None
                # Las líneas en blanco nunca son separador de escena, en ningún libro: en Maryoku 2 el aire de un
                # subtítulo salía como ❖. Solo cuentan los símbolos y los adornos
                if SCENE_BREAK.fullmatch(r.text):  # solo símbolos: separador aunque vaya en letra de título (Mitsuha 6)
                    blocks.append(Block("break", num, r.html, rect=_rect([r])))  # guarda el texto original ("☆", "* * *")
                    para = None
                elif r.heading:
                    # Se une a la línea anterior si es el mismo título partido: mismo tamaño y pegada
                    # (un subtítulo justo debajo del capítulo queda más lejos, o lo abre un marcador).
                    if (prev is not None and prev.heading and abs(prev.size - r.size) < 0.5
                            and r.y - prev.y < 2 * r.size and not (r.starts or r.subtitle)):
                        blocks[-1].html += " " + html.escape(r.text)
                        blocks[-1].rect = _rect([blocks[-1], r])  # el rectángulo abarca todas sus líneas
                    else:
                        # Psychology of Harem 2: «◆Capítulo 1: El Discurso»; el rombo es adorno, no título
                        blocks.append(Block("heading", num, html.escape(r.text.strip(HEADING_DECOR) or r.text),
                                            rect=_rect([r])))
                        heading_size[id(blocks[-1])] = r.size
                        if r.subtitle:
                            inferred_subtitles[id(blocks[-1])] = blocks[-1]
                    para = None
                else:
                    frame = inside.get(id(r))
                    framed = frame is not None
                    lo, hi = edges[id(frame)] if framed else (profile.left, profile.right)
                    indented = not r.cap_inset and r.x0 > lo + body * 0.8
                    # Línea centrada (carta, cartel, aviso): lejos de los dos márgenes y con el centro en el
                    # del texto. La última línea corta de un párrafo empieza en el margen: no cuenta.
                    width = hi - lo
                    centered = not (framed or r.cap_inset) and (width > 0 and r.x0 > lo + width * 0.1
                               and r.x1 < hi - width * 0.1 and abs((r.x0 + r.x1) / 2 - (lo + hi) / 2) < width * 0.05)
                    # Entrar, salir o pasar a otro recuadro abre un párrafo.
                    switch = para is not None and ((para.align == "frame") != framed
                                                   or framed and frame is not inside.get(id(prev)))
                    # Una viñeta abre línea solo en un recuadro: en la prosa, un ♡ al principio de línea sigue la frase
                    if para is None or switch or (framed and r.text[:1] in BULLETS):
                        new = True
                    elif prev is None:  # primera línea de la página: ¿sigue el párrafo anterior?
                        # Witch 1: el Afterword (título solo en imagen) empieza sin sangría en una página que el
                        # índice marca; unido, quedaba al final del capítulo anterior. Witch 1, pág. 11: con el título
                        # solo en imagen, el capítulo empieza arriba aunque lo anterior (créditos, «…chat with») acabe
                        # sin punto; con título de texto, lo de antes de él sí puede seguir el párrafo
                        marked = bool(bookmarks.get(i))
                        page_start = (_sentence_end(last_text) and (not indent_style or marked)
                                      or marked and not headings)
                        new = _paragraph_break(last_text, r, last_room, indented=indented, centered=centered, across=True,
                                               page_start=page_start)
                    else:
                        spaced = r.y - prev.y > profile.split and id(r) not in profile.wide_spacing
                        new = _paragraph_break(prev.text, r, last_room, indented=indented, centered=centered, spaced=spaced,
                                               style=prev.italic != r.italic)
                    if new:
                        para = Block("p", num, r.html, align="frame" if framed else "center" if centered else "",
                                     rect=_rect([r]))
                        blocks.append(para)
                    else:
                        para.html = _join(para.html, r.html)
                        if para.page == num:  # el recuadro, solo en la página donde empieza el párrafo
                            para.rect = _rect([para, r])
                    # Se conserva el hueco al cambiar de página para probar la primera palabra real de la siguiente.
                    last_room = hi - r.x1
                    last_text = r.text
                prev = r
            if groups:
                para = None
            # Desde el párrafo que venía abierto de la página anterior: también puede llevar llamadas de esta
            lost = _attach_notes(blocks[max(start - 1, 0):], notes)
            if lost:
                blocks.append(Block("p", num, lost))
            if overlay:
                blocks.append(Block("image", num, image=_picture_image(doc, page, overlay)))
            # Imágenes que no entran solas, apuntadas como descartadas para poder recuperarlas en la
            # ventana: las de dentro del texto y el fondo de una página de título. Los fondos y barras
            # que se repiten en muchas páginas y las diminutas no: serían ruido.
            discarded = set()
            for picture in images:
                background = heading_only and short and picture is images[0] and picture.share >= 0.5
                if (picture is not overlay and picture not in figures and picture.share >= 0.02
                        and picture.xrefs - discarded and (not picture.repeated or background)):
                    blocks.append(Block("image", num, image=_picture_image(doc, page, picture), keep=False))
                    discarded.update(picture.xrefs)
            if pending:  # quitar el título repetido: ya salió con la ilustración de la página anterior
                k = next((k for k in range(start, len(blocks)) if blocks[k].kind == "heading"), None)
                if k is not None and _key(html.unescape(blocks[k].html)) == pending:
                    del blocks[k]

        if not any(b.kind in ("p", "heading") for b in blocks):
            raise BookError("No se encontró texto de la novela en el PDF (¿solo tiene el índice?).")

        if blocks and blocks[0].kind == "image" and blocks[0].page == 1 and not blocks[0].rect:
            cover = blocks.pop(0).image
        else:
            cover = _render(doc[0], crop=True)

        # un marcador sin destino (página -1) haría un capítulo falso al principio
        outline = [(title, p) for level, title, p in outline_entries if level == 1]
        untitled = []  # (título quitado por no tener texto, bloque que lo seguía)
        if outline:
            chosen, inserted = set(), []
            for title, p in outline:
                k = next((k for k, b in enumerate(blocks) if b.kind == "heading" and b.page == p
                          and id(b) not in inferred_subtitles), None)
                # Strange Grief 10: el marcador apunta a la página en blanco de antes de su título; en el 7, a la
                # ilustración de antes, y el marcador («Bonus Story:») es solo el principio del título
                if k is None and _key(title):
                    k = next((k for k, b in enumerate(blocks) if b.kind == "heading" and b.page == p + 1
                              and _key(html.unescape(b.html))
                              and (_key(title).startswith(_key(html.unescape(b.html)))
                                   or _key(html.unescape(b.html)).startswith(_key(title)))), None)
                # A doble espacio, la segunda línea del título queda lejos y era otro título («Capítulo Tres: La
                # Batalla De Los» + «Dioses», Strange Grief 10): el marcador lo dice entero, y se unen
                while (k is not None and k + 1 < len(blocks) and blocks[k + 1].kind == "heading"
                       and blocks[k + 1].page == blocks[k].page
                       and len(_key(html.unescape(blocks[k].html))) < len(_key(title))
                       and _key(title).startswith(_key(html.unescape(blocks[k].html + " " + blocks[k + 1].html)))):
                    blocks[k].html += " " + blocks[k + 1].html
                    blocks[k].rect = _rect([blocks[k], blocks[k + 1]]) if blocks[k].rect and blocks[k + 1].rect \
                        else blocks[k].rect
                    del blocks[k + 1]
                if k is None:
                    k = next((k for k, b in enumerate(blocks) if b.page >= p), len(blocks))
                    blocks.insert(k, Block("heading", p, html.escape(title)))
                    inserted.append(blocks[k])
                chosen.add(id(blocks[k]))
            # Witch 1: «Cover» (la portada va aparte) y «Table of Contents» (el índice no se copia) no tienen nada:
            # como capítulos, salían vacíos en el EPUB
            for title in inserted:
                k = next(k for k, b in enumerate(blocks) if b is title)
                after = blocks[k + 1] if k + 1 < len(blocks) else None
                # Witch 1: «Insert» y «Title Page» solo tienen ilustraciones: como capítulo, una página vacía con su
                # nombre; las ilustraciones se quedan donde están
                end = next((j for j in range(k + 1, len(blocks)) if blocks[j].kind == "heading"), len(blocks))
                if (after is None or (after.kind == "heading" and id(after) in chosen)
                        or not any(b.kind == "p" for b in blocks[k + 1:end])):
                    if after is not None and after.kind == "image":  # antes era capítulo: se recuerda dónde
                        untitled.append((title, after))
                    del blocks[k]
                    chosen.discard(id(title))
                    continue
                # Witch 1: el título es un dibujo encima del texto de su página (el marcador da el nombre). Va con
                # el título y el EPUB lo muestra en su lugar; un logo de todas las páginas no cuenta
                # Una página solo de ilustración («Insert», «Title Page») no: su imagen es la ilustración
                where, rows = doc[title.page - 1], pages[title.page - 1]
                text_top = min((r.y - r.size for r in rows), default=0)
                banner = next((info for info in where.get_image_info(xrefs=True)
                               if info.get("xref") and uses.get(info["xref"], 0) <= 2 and info["bbox"][3] <= text_top
                               and info["bbox"][2] - info["bbox"][0] > where.rect.width * 0.3), None)
                if banner:
                    banner["bbox"] = tuple(pymupdf.Rect(banner["bbox"]) * where.rotation_matrix)
                    pictures = _images(where, [banner], uses)
                    if not pictures:
                        continue
                    title.image, title.rect = _picture_image(doc, where, pictures[0]), tuple(pictures[0].box)
                    # la misma imagen, apuntada como ilustración de la página, sobraría
                    blocks[:] = [b for b in blocks if not (b.kind == "image" and b.page == title.page
                                                           and b.image == title.image)]
            # Marcadores incompletos: un título de capítulo en una página sin ningún marcador también cuenta.
            chosen |= {id(b) for b in blocks if b.kind == "heading" and b.page not in marked_pages
                       and KEYWORDS.match(html.unescape(b.html))}
            candidates = [k for k, b in enumerate(blocks) if id(b) in chosen]
        else:
            # Maryoku 6 (pág. 190): «Historia corta adicional» y «Juego de rol de mesa» separados en vertical
            # en la misma página salían como dos capítulos; una etiqueta sola se une al título siguiente de su página.
            j = 0
            while j + 1 < len(blocks):
                a, b = blocks[j], blocks[j + 1]
                label = _plain(a).strip(LABEL_DECOR).rstrip(":").strip() if a.kind == "heading" else ""
                name = _plain(b).strip() if b.kind == "heading" else ""
                # un subtítulo menor bajo «Prólogo» («El lado de Selene») va aparte: el nombre no es más pequeño
                if (label and name and a.page == b.page and CHAPTER_LABEL.fullmatch(label)
                        and not is_subpart(name) and not KEYWORDS.match(name.strip(LABEL_DECOR))
                        and heading_size.get(id(b), 0) >= heading_size.get(id(a), 0) - 0.5):
                    a.html = html.escape(f"{label}: {name}")
                    a.rect = _rect([a, b]) if a.rect and b.rect else a.rect
                    del blocks[j + 1]
                else:
                    j += 1
            # La portadilla ("The Eminence in Shadow", "- Volumen 5 -") va antes del primer capítulo con
            # palabra clave: no cuenta como capítulo (en la ventana queda como subtítulo).
            heads = [k for k, b in enumerate(blocks) if b.kind == "heading"]
            first = next((k for k in heads if KEYWORDS.match(html.unescape(blocks[k].html))), None)
            candidates = [k for k in heads if first is None or k >= first]
            # "El lado de Beretta" justo bajo "Capítulo 21: …" (Maryoku 6) es un subtítulo: como capítulo dejaba
            # vacío el 21. Con él, los títulos del libro que empiezan igual ("El lado de Selene").
            text = lambda k: html.unescape(blocks[k].html)
            lead = lambda k: " ".join(text(k).lower().split()[:2])
            under = {lead(k) for k in candidates if k - 1 in candidates and KEYWORDS.match(text(k - 1))
                     and not KEYWORDS.match(text(k))}
            candidates = [k for k in candidates if KEYWORDS.match(text(k)) or lead(k) not in under]
            # Easygoing (Bell T): quien narra («Van», «Arte») en 20 pt bajo capítulos de 36 pt. Un título sin palabra
            # clave bastante menor que todos los que la llevan es un apartado del capítulo, no otro capítulo
            labeled = [heading_size.get(id(blocks[k]), 0) for k in candidates if KEYWORDS.match(text(k))]
            if labeled and min(labeled):
                candidates = [k for k in candidates if KEYWORDS.match(text(k))
                              or heading_size.get(id(blocks[k]), min(labeled)) > min(labeled) * 0.75]
            # Megami no Yuusha 6: capítulos sin palabra clave antes de un «Capítulo 0» de avance al final;
            # un título anterior con bastante prosa debajo es un capítulo, no portadilla. Las fichas de personajes
            # o la sinopsis también llevan texto: esas siguen fuera
            if first is not None:
                prose = [k for k, nxt in zip(heads, heads[1:]) if k < first and not FRONT_MATTER.match(text(k))
                         and sum(_letters(_plain(b)) for b in blocks[k + 1:nxt] if b.kind == "p") >= CHAPTER_LETTERS]
                candidates = sorted(set(candidates) | set(prose))
        # Un título que el índice impreso nombra es un capítulo, aunque no lleve palabra clave ("Un caballero
        # al lado de Ischea"); los subtítulos ("El lado de…") no salen en el índice o salen sangrados (toc_sub).
        keys = [k for title, _ in contents if (k := _key(title)) not in toc_sub]
        candidates = sorted(set(candidates) | {k for k, b in enumerate(blocks) if b.kind == "heading" and any(
            _toc_match(_key(html.unescape(b.html)), key) for key in keys)})
        candidates = [k for k in candidates if id(blocks[k]) not in inferred_subtitles]
        # "Parte 1", "Parte 2"… sin nombre y con la numeración que vuelve a empezar en cada capítulo
        # (Re Zero) son apartados del capítulo: subtítulos. "Parte uno: Stifled Shadow" sí es una parte.
        bare = [k for k in candidates if is_subpart(html.unescape(blocks[k].html))]
        if len({_key(blocks[k].html) for k in bare}) < len(bare):
            candidates = [k for k in candidates if k not in bare]

        meta = doc.metadata or {}
        meta_title = meta.get("title") or ""
        title = meta_title or Path(pdf_path).stem
        series, volume = _series_volume(Path(pdf_path).stem, meta_title)
        # Sin el volumen en el título, todos los tomos se llamarían igual en lectores que no muestran la serie.
        # Sin ninguna palabra de la serie es de otro libro: Oukoku e Tsuzuku Michi 1 trae «Amagi Brilliant Park»
        words = lambda text: set(re.findall(r"[^\W\d_]{3,}", text.lower()))
        if series and volume and (not re.search(rf"(?<!\d)0*{re.escape(volume)}(?!\d)", meta_title)
                                  or not words(series) & words(meta_title)):
            title = f"{series} - Volumen {volume}"
        credits = _credits(blocks[:candidates[0]] if candidates else [])
        # El autor de los metadatos suele ser quien maquetó el PDF: manda la página de créditos
        book = Book(title, credits.get("author") or meta.get("author") or "", cover, blocks, candidates, series,
                    volume, translator=credits.get("translator", ""), illustrator=credits.get("illustrator", ""),
                    proofreader=credits.get("proofreader", ""), editor=credits.get("editor", ""), skipped=skipped,
                    toc=contents)
        _credit_pages_as_images(book, doc)
        before = list(book.blocks)  # el análisis de antes: cada título quitado, delante de lo que lo seguía
        for title, after in untitled:
            at = next((i for i, b in enumerate(before) if b is after), None)
            if at is not None:
                before.insert(at, title)
        book.dropped_titles = [(i, b) for i, b in enumerate(before) if any(b is t for t, _ in untitled)]
        return book


CREDIT_LETTERS = 800  # una página del grupo con más letras es prosa con un enlace, no créditos


def _credit_image(page):
    """La página del grupo como imagen, de su primer a su último texto o logo: sin el número de página del pie
    (Easygoing 1: «- 199 -») ni el medio folio en blanco de debajo."""
    height = page.rect.height
    boxes = [pymupdf.Rect(b[:4]) for b in page.get_text("blocks")
             if b[4].strip() and b[1] > BAND * height and b[3] < (1 - BAND) * height]
    boxes += [pymupdf.Rect(info["bbox"]) & page.rect for info in page.get_image_info()]
    boxes = [box for box in boxes if not box.is_empty]
    if not boxes:
        return _render(page)
    clip = pymupdf.Rect(page.rect.x0, min(b.y0 for b in boxes) - 40, page.rect.x1, max(b.y1 for b in boxes) + 40)
    return _jpeg(page.get_pixmap(dpi=150, clip=clip & page.rect), 85)


def _credit_pages_as_images(book, doc):
    """Easygoing 1 (Bell T): la página de créditos y redes del grupo, con sus logos, salía como varias secciones
    de texto para quitar. Una página cuyo texto es todo publicidad (link_sections) pasa a ser una ilustración de la
    página entera, que se conserva; en una página con texto de la novela, la publicidad sigue como texto."""
    heads = [k for k, b in enumerate(book.blocks) if b.kind == "heading"]
    starts, cut = set(book.candidates), set()
    for k in link_sections(book):
        chapter = k in starts
        cut.update(range(k, next((j for j in heads if j > k and (j in starts or not chapter)), len(book.blocks))))
    by_page = collections.defaultdict(list)
    for k, b in enumerate(book.blocks):
        by_page[b.page].append(k)
    text = lambda ks: " ".join(_plain(book.blocks[k]) for k in ks if book.blocks[k].kind in ("p", "heading"))
    # El enlace, en la misma página y con poco texto: los créditos y redes de las muestras tienen de 34 a 573 letras;
    # el epílogo de FUNA (Mitsuha 1) o las palabras del traductor (Megami 1), con un enlace, más de 1000: son prosa
    pages = {p for p, ks in by_page.items()
             if any(book.blocks[k].kind == "heading" and k in cut for k in ks)
             and all(k in cut for k in ks if book.blocks[k].kind in ("p", "heading"))
             and LINKS.search(text(ks)) and _letters(text(ks)) < CREDIT_LETTERS}
    if not pages:
        return
    # Los bloques de una página van seguidos; si no (un marcador insertado), la página se deja como estaba
    pages = {p for p in pages if by_page[p] == list(range(by_page[p][0], by_page[p][-1] + 1))}
    blocks, mapping = [], {}
    for k, b in enumerate(book.blocks):
        if b.page not in pages:
            mapping[k] = len(blocks)
            blocks.append(b)
        elif k == by_page[b.page][0]:  # los logos y separadores de la página van ya en la imagen
            book.credit_pages.append((len(blocks), [book.blocks[j] for j in by_page[b.page]],
                                      [j - k for j in by_page[b.page] if j in starts]))
            blocks.append(Block("image", b.page, image=_credit_image(doc[b.page - 1])))
    book.blocks = blocks
    book.candidates = [mapping[k] for k in book.candidates if k in mapping]
    # Los nombres de la lista de mecenas (Strange Grief 1) van en la imagen: ya no es texto perdido
    book.skipped = [s for s in book.skipped if s[0] not in pages]


def uncredited(book):
    """El libro con las páginas del grupo otra vez como texto, como lo daba el análisis antes de
    _credit_pages_as_images: (bloques, candidatos, [(inicio, bloques)] de cada página). Los bloques son los mismos
    objetos, no copias."""
    marks = {k: (region, offsets) for k, region, offsets in book.credit_pages}
    blocks, candidates, spans, chapters = [], [], [], set(book.candidates)
    for k, b in enumerate(book.blocks):
        if k in marks:
            region, offsets = marks[k]
            spans.append((len(blocks), len(region)))
            candidates += [len(blocks) + o for o in offsets]
            blocks += region
        else:
            candidates += [len(blocks)] if k in chapters else []
            blocks.append(b)
    return blocks, candidates, spans


