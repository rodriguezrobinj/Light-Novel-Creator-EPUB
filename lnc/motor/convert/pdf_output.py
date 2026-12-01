"""Maquetación para PDF con MuPDF, ajuste de ilustraciones y paginación."""

import collections
import os
import tempfile
import unicodedata
import zipfile
from pathlib import Path

import pymupdf

from lnc.util import registro

from .epub_output import write_epub
from .fonts import FONTS, FONT_DIR
from .storage import partial_path


PDF_SIZES = {"A5": (420, 595, 10.5), "e-reader 6″": (300, 400, 9), "A4": (595, 842, 12)}


ILLUSTRATION_SHARE = 0.25  # una imagen que ocupa más de esto de la página es una ilustración, no un adorno


def _image_page(pdf, xref, pno, width):
    """Página nueva en la posición pno de pdf con su imagen xref llenándola entera: el ancho es el del libro
    (todas las páginas iguales de ancho) y el alto sigue a la imagen; con el alto del libro, una ilustración
    doble quedaba pequeña entre márgenes blancos (Witch 1)."""
    info = pdf.extract_image(xref)
    page = pdf.new_page(pno, width=width, height=width * info["height"] / info["width"])
    if info.get("smask"):  # con transparencia: la máscara va aparte en el PDF
        page.insert_image(page.rect, pixmap=pymupdf.Pixmap(pymupdf.Pixmap(pdf, xref), pymupdf.Pixmap(pdf, info["smask"])))
    else:
        page.insert_image(page.rect, stream=info["image"])  # el JPEG tal cual: sin volver a comprimir


def _full_page_images(pdf):
    """Pone cada ilustración (y la portada) de pdf en una página entera. Una que compartía página con texto sale
    de ella: antes del texto si estaba encima, después si estaba debajo; el texto se queda. Los adornos de
    separador (pequeños) no se tocan. Cambia pdf en su sitio: copiar página a página duplicaba las letras
    incrustadas (Re Zero 1: de 4 a 20 MB). Devuelve [página nueva de cada página vieja], para el índice."""
    plans = []  # por página: (imágenes antes, se queda la página con su texto, imágenes después, cajas a quitar)
    for page in pdf:
        area = page.rect.width * page.rect.height
        big = []
        for image in page.get_images(full=True):
            try:
                box = page.get_image_bbox(image)
            except ValueError:
                continue
            if box.width * box.height > ILLUSTRATION_SHARE * area:
                big.append((image[0], box))
        text = [pymupdf.Rect(b[:4]) for b in page.get_text("blocks") if b[6] == 0 and b[4].strip()]
        if not big:
            plans.append(([], True, [], []))
        elif not text:
            plans.append(([xref for xref, _ in big], False, [], []))
        else:
            top = min(r.y0 for r in text)
            before = [xref for xref, box in big if box.y1 <= top + 1]
            plans.append((before, True, [xref for xref, _ in big if xref not in before], [box for _, box in big]))
    # El ancho del libro, el de casi todas sus páginas: una de maquetación fija (la portada de un EPUB japonés)
    # sale de MuPDF a su tamaño, 1125×1600, y su ilustración no debe heredarlo
    width = collections.Counter(page.rect.width for page in pdf).most_common(1)[0][0] if len(pdf) else 0
    moved, count = [], 0
    for before, keep, after, _ in plans:
        moved.append(count)
        count += len(before) + keep + len(after)
    for n in range(len(plans) - 1, -1, -1):  # desde el final: las páginas de antes no se mueven
        before, keep, after, boxes = plans[n]
        if not before and keep and not after:
            continue
        for xref in reversed(after):
            _image_page(pdf, xref, n + 1, width)
        if keep:
            page = pdf[n]
            for box in boxes:  # quitar la imagen solo de esta página: delete_image cambia el objeto compartido
                page.add_redact_annot(box)
            page.apply_redactions(images=pymupdf.PDF_REDACT_IMAGE_REMOVE, graphics=pymupdf.PDF_REDACT_LINE_ART_NONE,
                                  text=pymupdf.PDF_REDACT_TEXT_NONE)
        for xref in reversed(before):
            _image_page(pdf, xref, n, width)
        if not keep:
            pdf.delete_page(n + len(before))
    return moved


PAGE_FOOT = 4  # margen de abajo del PDF maquetado, en em: el número de página va en su mitad


# Making Magic: con la letra por defecto de MuPDF (Charis SIL) las versalitas quedan en el PDF como «CƒĵǙǵŧǡ 3»;
# releído, «Chapter 3» no era etiqueta, y copiar o buscar fallaba. Mayúsculas algo menores: se ven casi igual
PDF_CSS = ("h1 .num, small.sc { font-variant: normal; text-transform: uppercase; }\nsmall.sc { font-size: 0.8em; }\n"
           "ol.toc { padding-right: 2.5em; }\n"  # el hueco del número de página en «Contenido» (_contents_numbers)
           # Witch 1, pág. 79: con el margen de MuPDF el texto llegaba al número de página y un recuadro cortado
           # lo tapaba. Arriba y a los lados, los de MuPDF; abajo, sitio para el número (solo vale la forma corta)
           f"@page {{ margin: 3em 2em {PAGE_FOOT}em 2em; }}\n")
PAGE_GRAY = (0.45, 0.45, 0.45)


def _page_font(font):
    """Letra de los números de página: la del texto. Sin fuente elegida, MuPDF maqueta con su Charis SIL."""
    try:
        if font in FONTS:
            return pymupdf.Font(fontfile=str(FONT_DIR / f"{FONTS[font]}-400-normal.ttf"))
        if font and Path(font).is_file():
            return pymupdf.Font(fontfile=str(font))
        m = pymupdf.mupdf  # Charis no está entre las letras con nombre de PyMuPDF: se pide a MuPDF
        charis = m.FzFont(m.fz_new_builtin_font("Charis SIL", 0, 0))
        return pymupdf.Font(fontbuffer=m.fz_buffer_extract_copy(m.FzBuffer(m.ll_fz_keep_buffer(charis.m_internal.buffer))))
    except Exception:  # shortcut: otra versión de PyMuPDF sin esa llamada; Times, como antes, hasta adaptarla
        return pymupdf.Font("tiro")


def _write_number(page, font, text, x, y, size, right=False):
    """Número de página en gris con la letra del libro; x es el borde derecho si right, si no el centro."""
    writer = pymupdf.TextWriter(page.rect, color=PAGE_GRAY)
    width = font.text_length(text, size)
    writer.append((x - width if right else x - width / 2, y), text, font=font, fontsize=size)
    writer.write_text(page)


def _contents_numbers(pdf, toc, font):
    """Número de página y enlace a cada título de la página «Contenido»: MuPDF la maqueta como una lista sin
    números y sin enlaces. Cada título se busca en las líneas, en orden; uno largo ocupa varias."""
    first = min((page for _, _, page, *_ in toc), default=1) - 1
    start = next((n for n in range(first) if any(line.strip() == "Contenido" for line in pdf[n].get_text().splitlines())),
                 None)
    if start is None:
        return
    # NFKC: MuPDF une «fi» en una ligadura (Mitsuha 1: «Signiﬁca») y el título ya no casaba
    norm = lambda s: " ".join(unicodedata.normalize("NFKC", s.replace("\xad", "")).split())
    entries = iter([(norm(title), page) for _, title, page, *_ in toc])
    widest = str(max(page for _, _, page, *_ in toc))  # los puntos guía acaban todos antes del número más ancho
    current, rects, grid = next(entries, None), [], None
    for n in range(start, first):
        page = pdf[n]
        for link in page.get_links():  # MuPDF deja solo los de los subtítulos, y a otra página
            page.delete_link(link)
        lines = [line for block in page.get_text("dict")["blocks"] for line in block.get("lines", [])]
        left = min((line["bbox"][0] for line in lines), default=0)
        for line in lines:
            text = norm("".join(span["text"] for span in line["spans"]))
            if current is None or not text:
                continue
            title, target = current
            remaining = title[len(" ".join(norm("".join(s["text"] for s in l["spans"])) for _, l in rects)):].strip()
            if not (remaining.startswith(text) or text.startswith(remaining)):
                continue  # «Contenido», o un título que no casa: se deja sin número
            rects.append((n, line))
            if len(text) < len(remaining) and remaining.startswith(text):
                continue  # el título sigue en la línea siguiente
            span = line["spans"][-1]
            right = page.rect.width - left
            _write_number(page, font, str(target), right, span["origin"][1], span["size"], right=True)
            # Puntos guía del título a su número: sin ellos la vista se perdía en el hueco. En una rejilla fija desde
            # el margen, para que los de todas las líneas queden alineados
            size = span["size"]
            if grid is None:  # de la letra del primer título: un subtítulo, más pequeño, sigue la misma rejilla
                grid = (right - font.text_length(widest, size) - size * 0.4, size * 0.55)
            end, gap = grid
            dots = pymupdf.TextWriter(page.rect, color=PAGE_GRAY)
            x = end - gap
            while x > line["bbox"][2] + size * 0.4:
                dots.append((x, span["origin"][1]), ".", font=font, fontsize=size)
                x -= gap
            dots.write_text(page)
            for at, part in rects:  # el enlace, en cada línea del título, hasta el número
                box = pymupdf.Rect(part["bbox"])
                box.x1 = right
                pdf[at].insert_link({"kind": pymupdf.LINK_GOTO, "from": box, "page": target - 1, "to": pymupdf.Point(0, 0)})
            current, rects = next(entries, None), []


def _cut_split_frames(pdf):
    """Witch 1: MuPDF dibuja entero un recuadro que no cabe en la página y la página solo lo recorta: el borde
    pasaba por el pie (y el número) y empezaba en el borde de arriba de la siguiente. Se tapa lo que sale del
    área del texto y se cierra el recuadro en el corte con sus mismas líneas, en las dos páginas."""
    for page in pdf:
        drawings = [d for d in page.get_drawings() if d.get("fill")]
        height = page.rect.height
        for down in (True, False):  # sigue en la página siguiente / viene de la anterior
            parts = [d for d in drawings if (d["rect"].y1 > height + 0.5 if down else d["rect"].y0 < -0.5)]
            if not parts:
                continue
            box = pymupdf.Rect(parts[0]["rect"])
            for d in parts[1:]:
                box |= d["rect"]
            # Pegado a su texto en esta página, con el aire de su relleno: al final del área del texto quedaba
            # encima del número de página (Witch 1, pág. 79)
            inside = [b for b in page.get_text("blocks") if b[4].strip() and box.x0 <= b[0] and b[2] <= box.x1
                      and (b[1] >= box.y0 if down else b[3] <= box.y1)]
            if not inside:
                continue
            air = min(b[3] - b[1] for b in inside) * 0.6
            cut = max(b[3] for b in inside) + air if down else min(b[1] for b in inside) - air
            page.draw_rect(pymupdf.Rect(box.x0 - 1, cut, box.x1 + 1, height + 1) if down
                           else pymupdf.Rect(box.x0 - 1, -1, box.x1 + 1, cut), color=None, fill=(1, 1, 1))
            for d in parts:  # las líneas de su borde de abajo (o de arriba), llevadas al corte
                r = d["rect"]
                if r.height > 4 or (r.y0 < box.y1 - 10 if down else r.y1 > box.y0 + 10):
                    continue
                shift = cut - box.y1 if down else cut - box.y0
                page.draw_rect(pymupdf.Rect(r.x0, r.y0 + shift, r.x1, r.y1 + shift), color=None, fill=d["fill"])


def _stranded_subtitles(pdf, toc, fontsize, done=()):
    """Subtítulos (nivel 2 del índice) al pie de una página llena, con menos de 3 líneas debajo: el lector los
    veía colgando solos (Maryoku 1, pág. 74). {ancla: hueco hasta el pie}, el primero de cada capítulo: al pasar
    uno a la página siguiente, lo que sigue en su capítulo cambia de sitio. done: los ya empujados."""
    bottom = max((b[3] for page in pdf for b in page.get_text("blocks")), default=0)  # pie del texto
    found = {}
    for level, title, number, *rest in toc:
        anchor = next((k for k in (rest[0] if rest else {}) if isinstance(k, str) and "#" in k), None)
        chapter = anchor.split("#")[0] if anchor else ""
        if (level < 2 or not anchor or anchor.split("#", 1)[1] in done or not 0 < number <= pdf.page_count
                or chapter in {a.split("#")[0] for a in found}):
            continue
        page = pdf[number - 1]
        hits = page.search_for(" ".join(title.split()[:4]))
        lines = [line["bbox"] for b in page.get_text("dict")["blocks"] for line in b.get("lines", [])]
        if not hits or not lines:
            continue
        below = [box for box in lines if box[1] >= hits[0].y1 - 1]
        full = max(box[3] for box in lines) >= bottom - 2 * fontsize  # si no, el capítulo acaba en esta página
        if full and len(below) < 3:
            found[anchor] = bottom - hits[0].y0 + fontsize
    return {a.split("#", 1)[1]: gap for a, gap in found.items()}


def _restyle(epub, target, old, new):
    """Copia el EPUB epub en target con las reglas old (las del final de su hoja de estilo, css_extra) cambiadas por
    new. Otro archivo y no el mismo: recién leído por MuPDF, Windows (el antivirus) a veces no deja reescribirlo.
    False si no las encuentra: entonces hay que escribirlo de nuevo."""
    old, new = old.encode(), new.encode()
    with zipfile.ZipFile(epub) as z:
        items = [(info, z.read(info)) for info in z.infolist()]
    if not any(info.filename.endswith(".css") and old in data for info, data in items):
        return False
    # Sin comprimir: es el EPUB de paso que solo lee MuPDF, y volver a comprimir las ilustraciones tardaba más que
    # escribirlo de nuevo
    with zipfile.ZipFile(target, "w", zipfile.ZIP_STORED) as z:
        for info, data in items:  # en su orden: «mimetype» primero
            z.writestr(info.filename, data.replace(old, new, 1) if info.filename.endswith(".css") and old in data
                       else data)
    return True


@registro.timed
def write_pdf(book, chapters, out_path, size="A5", progress=None, **options):
    """PDF maquetado: el mismo libro que write_epub (con sus opciones), compuesto por MuPDF al tamaño de
    PDF_SIZES, con el índice como marcadores, título y autor en las propiedades y número de página al pie
    (no en la portada ni en las ilustraciones). Cada ilustración, y la portada, ocupa una página entera
    (_full_page_images). Se escribe en out_path + ".tmp" y se renombra.
    progress(hechos, 100): por etapas; maquetar con MuPDF es una sola llamada y salta de 40 a 70."""
    step = progress or (lambda done, total: None)
    width, height, fontsize = PDF_SIZES[size]
    pushed = {}  # ancla de un subtítulo -> relleno que lo pasa a la página siguiente
    # ignore_cleanup_errors: el antivirus aún lee un EPUB de paso recién escrito y Windows no deja borrarlo; no es
    # motivo para perder el PDF (lo que quede lo borra la limpieza de lnepub-*)
    with tempfile.TemporaryDirectory(prefix="lnepub-pdf-", ignore_cleanup_errors=True) as tmp:
        epub, written = None, ""
        for attempt in range(4):  # cada vuelta, el primer subtítulo colgado de cada capítulo; casi siempre basta 1
            # MuPDF no hace caso de page-break-before: un relleno arriba del alto que queda lo empuja, y en la
            # página nueva el relleno que sobra no se ve
            css = PDF_CSS + "".join(f"#{a} {{ padding-top: {gap:.0f}px; }}\n" for a, gap in pushed.items())
            # Entre vueltas solo cambia el relleno: se cambia en la hoja de estilo del EPUB ya escrito (reescribir el
            # libro entero costaba 1 s por vuelta, y Re Zero 2 da 4)
            target = Path(tmp) / f"libro{attempt}.epub"
            if not attempt or not _restyle(epub, target, written, css):
                write_epub(book, chapters, target, **{**options, "kepub": False, "epub2": False, "css_extra": css},
                           progress=lambda done, total: step(done * 40 // total, 100) if not attempt else None)
            epub, written = target, css
            with pymupdf.open(epub) as source:
                source.layout(width=width, height=height, fontsize=fontsize)
                toc = source.get_toc(simple=False)
                laid = pymupdf.open("pdf", source.convert_to_pdf())
            more = _stranded_subtitles(laid, toc, fontsize, pushed)
            if not more or attempt == 3:
                break
            pushed.update(more)
            laid.close()
    toc = [[level, title, page] for level, title, page, *_ in toc]
    step(70, 100)
    pdf = laid
    _cut_split_frames(pdf)  # antes de los números de página: si no, el texto llegaría hasta el pie
    moved = _full_page_images(pdf)
    step(80, 100)
    toc = [[level, title, moved[page - 1] + 1, *rest] for level, title, page, *rest in toc]
    pdf.set_toc(toc)
    font = _page_font(options.get("font", ""))
    if options.get("contents", True):
        _contents_numbers(pdf, toc, font)
    pdf.set_metadata({"title": book.title, "author": book.author, "subject": book.series,
                      "creator": "Light Novel Creator", "producer": "Light Novel Creator"})
    for n, page in enumerate(pdf):
        step(80 + n * 15 // len(pdf), 100)
        if n == 0 or (not page.get_text().strip() and page.get_images()):  # portada, ilustración a página completa
            continue
        # En la mitad del margen de abajo: a 17 pt del borde quedaba pegado al texto y a los recuadros
        _write_number(page, font, str(n + 1), width / 2, height - PAGE_FOOT * fontsize / 2 + fontsize * 0.5,
                      fontsize * 0.75)
    partial = partial_path(out_path)
    pdf.save(partial, garbage=3, deflate=True)
    pdf.close()
    os.replace(partial, out_path)
    step(100, 100)


