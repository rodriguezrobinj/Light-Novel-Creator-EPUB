"""Páginas del original (PDF o EPUB dibujado por MuPDF): en cuál está un bloque, el recuadro de un párrafo
japonés y la página dibujada, también en modo oscuro."""
import functools
import re

import pymupdf

from lnc.motor import convert
from lnc.qt import theme

DEVICES = {"Móvil": (300, 560), 'E-reader 6"': (420, 560), "Tablet": (560, 750)}  # página en puntos


def epub_block_page(book, doc, k):
    """Página (desde 0) del original de MuPDF donde está el bloque k de un EPUB: el bloque solo sabe la primera
    página de su archivo, y un capítulo ocupa varias. Se busca su texto (o el del párrafo siguiente, si es una
    ilustración o un separador) en las páginas de su archivo."""
    block = book.blocks[k]
    start = block.page - 1
    if doc is None or not block.src:
        return start
    end = next((b.page - 1 for b in book.blocks[k:] if b.src and b.src[0] != block.src[0]), doc.page_count)
    if block.kind == "image":  # la n.ª imagen de su archivo: la página donde se llega a ella
        nth = sum(1 for b in book.blocks[:k] if b.image and b.src and b.src[0] == block.src[0])
        seen = 0
        for i in range(start, min(end + 1, doc.page_count)):
            seen += len(doc[i].get_image_info())
            if seen > nth:
                return i
        return start
    probe = next((b for b in book.blocks[k:k + 8] if b.kind == "p" and b.src and b.src[0] == block.src[0]
                  and len(source_plain(b)) >= 4), None)
    if probe is None:
        return start
    if convert.CJK.search(source_plain(probe)):  # japonés: 24 letras seguidas cruzan de línea y search_for no las halla
        # «「ん？」» es una letra y sale en cualquier página: se busca el primer párrafo con algo más
        longer = next((b for b in book.blocks[k:k + 8] if b.kind == "p" and b.src and b.src[0] == block.src[0]
                       and len(match_key(source_plain(b))) >= 6), probe)
        key = match_key(source_plain(longer))[:16]
        return next((i for i in range(start, min(end + 1, doc.page_count)) if key in match_key(doc[i].get_text())),
                    start)
    words = " ".join(source_plain(probe).translate(convert.PREVIEW_TABLE).split())[:24]
    return next((i for i in range(start, min(end + 1, doc.page_count)) if doc[i].search_for(words)), start)


def docx_block_page(book, doc, k):
    """Página (desde 0) de la vista previa paginada en A4 de un Word (.docx) donde está el bloque k."""
    if doc is None or doc.page_count <= 0:
        return 0
    sec_pages = getattr(doc, "docx_pages", None) or []
    start, end = 0, doc.page_count
    for idx, (sec_k, page_no) in enumerate(sec_pages):
        if sec_k <= k:
            start = page_no
            end = sec_pages[idx + 1][1] if idx + 1 < len(sec_pages) else doc.page_count
        else:
            break
    start = max(0, min(start, doc.page_count - 1))
    end = max(start + 1, min(end, doc.page_count))
    block = book.blocks[k]
    if block.kind == "image":
        return next((i for i in range(start, end) if doc[i].get_image_info()), start)
    words = " ".join(source_plain(block).translate(convert.PREVIEW_TABLE).split())[:24]
    if words:
        found = next((i for i in range(start, end) if doc[i].search_for(words)), None)
        if found is not None:
            return found
    return start


@functools.lru_cache(maxsize=8)  # se busca párrafo a párrafo en las mismas páginas
def page_chars(doc, number):
    """Letras de la página (sin espacios) en orden de lectura y el recuadro de cada una."""
    chars = [(c["c"], pymupdf.Rect(c["bbox"])) for b in doc[number].get_text("rawdict")["blocks"] if b["type"] == 0
             for line in b["lines"] for span in line["spans"] for c in span["chars"] if not c["c"].isspace()]
    return "".join(c for c, _ in chars), [r for _, r in chars]


def cjk_box(doc, number, text):
    """Recuadro de un párrafo japonés en la página, letra a letra desde su principio (el furigana va en línea,
    como en _plain); hasta el final de la página si sigue en la siguiente. None si no empieza en ella o si es
    corto y se repite («「──っ！」»)."""
    flat, boxes = page_chars(doc, number)
    at = flat.find(text[:12])
    if at < 0 or (len(text) <= 6 and flat.count(text) > 1):
        return None
    box = pymupdf.Rect(boxes[at])
    for r in boxes[at + 1:at + len(text)]:
        box |= r
    return box


def source_plain(block):
    """Texto del bloque como está en el original: el que se leyó de un EPUB (traducido o corregido, el original
    sigue con el de antes); en un PDF, el de ahora."""
    return convert._unhtml(block.orig) if block.orig else convert._plain(block)


def match_key(text):
    """Texto para buscar un párrafo en una página dibujada: solo letras y cifras, en minúsculas (sin espacios,
    rayas ni comillas, que la tipografía cambia)."""
    return re.sub(r"\W+", "", text.translate(convert.PREVIEW_TABLE)).lower()


def page_pixmap(page, matrix, dark=False):
    """Pixmap de una página; dark: como el modo oscuro de los lectores, invierte el papel y el texto, no las
    ilustraciones."""
    pix = page.get_pixmap(matrix=matrix)
    if dark:
        art = pymupdf.Pixmap(pix, 0)  # copia, sin alfa como pix (copy exige el mismo)
        pix.invert_irect()
        if pix.colorspace and pix.colorspace.n in (1, 3):  # el papel del gris de la hoja, la letra la del tema
            pix.tint_with(int(theme.DARK["sheet"][1:], 16), int(theme.DARK["ink"][1:], 16))
        for info in page.get_image_info():
            box = (pymupdf.Rect(info["bbox"]) * matrix).irect & pix.irect
            if not box.is_empty:
                pix.copy(art, box)
    return pix
