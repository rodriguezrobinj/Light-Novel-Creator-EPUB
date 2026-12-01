"""Reconocimiento y reconstrucción de títulos dibujados en el PDF."""

import collections
import difflib
import functools
import io
import re

import pymupdf
from PIL import Image, ImageChops, ImageOps

from lnc import ROOT

from .fonts import FONT_DIR
from .images import _rgb
from .pdf_layout import CHAPTER_LABEL, KEYWORDS
from .typography import LABEL_START, _label_accent


OCR_DIR = ROOT / "tessdata"  # modelo de español de Tesseract (tessdata_fast); en el .exe, junto a los módulos
OCR_SATURATION = 60  # de 255: por encima, letra de color; el gris de la sombra y el blanco del fondo quedan debajo
OCR_BORDER = 20  # píxeles de blanco alrededor: pegado al borde, Tesseract leía «El Btague» por «El Ataque»
OCR_SHADOW = 0.05  # gris oscuro por píxel de color: Mitsuha 4 a 6, 0,18 o más; Farming Life 2 y Oukoku, 0


def _ocr(page, clip):
    """Texto de una zona de la página con el Tesseract que trae MuPDF, o "" si no se puede leer."""
    try:
        pix = page.get_pixmap(dpi=300, clip=clip, alpha=False)
        # Mitsuha 4 a 6: letras doradas con sombra gris se leían «fircipreste», «Vegenerada». Con sombra, solo lo
        # de color, en negro sobre blanco. Sin sombra se lee tal cual: así, Farming Life 2 perdía espacios
        _, sat, value = Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("HSV").split()
        color = sat.point(lambda v: 255 if v > OCR_SATURATION else 0)
        shadow = ImageChops.multiply(ImageChops.invert(color), value.point(lambda v: 255 if v < 200 else 0))
        colored = color.histogram()[255]
        if colored > 0.01 * pix.width * pix.height and shadow.histogram()[255] > OCR_SHADOW * colored:
            mask = ImageOps.expand(ImageChops.invert(color), border=OCR_BORDER, fill=255)
            pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.Pixmap(pymupdf.csGRAY, mask.width, mask.height, mask.tobytes(),
                                                               False))  # en gris, el OCR de MuPDF no lee nada
        with pymupdf.open("pdf", pix.pdfocr_tobytes(language="spa", tessdata=str(OCR_DIR))) as scan:
            return " ".join(scan[0].get_text().split())
    except Exception:  # sin modelo o sin OCR en este MuPDF: el título se queda sin leer, como antes
        return ""


def _title_words(pix):
    """Líneas de palabras que el OCR lee en el dibujo de un título: [(caja en píxeles, texto)] por línea. Solo
    las seguidas desde la izquierda: el muñeco de al lado (Witch 1) se leía «5», «EE»."""
    with pymupdf.open("pdf", pix.pdfocr_tobytes(language="spa", tessdata=str(OCR_DIR))) as scan:
        scale = pix.width / scan[0].rect.width
        words = [(pymupdf.Rect(w[:4]) * scale, w[4]) for w in scan[0].get_text("words")]
    if not words:
        return []
    tall = sorted(box.height for box, _ in words)[len(words) // 2] * 0.6
    lines = []
    for box, text in sorted((w for w in words if w[0].height >= tall), key=lambda w: (w[0].y0, w[0].x0)):
        if lines and abs(box.y0 - lines[-1][-1][0].y0) < box.height / 2:
            lines[-1].append((box, text))
        else:
            lines.append([(box, text)])
    runs = []
    for line in lines:
        line.sort(key=lambda w: w[0].x0)
        run = line[:1]
        for box, text in line[1:]:
            if box.x0 - run[-1][0].x1 > 2 * box.height:  # tras un hueco grande, el dibujo
                break
            run.append((box, text))
        runs.append(run)
    # Las líneas que empiezan dentro del ancho de la de más a la izquierda (Witch 1, cap. 2: dos líneas)
    first = min(runs, key=lambda run: run[0][0].x0)
    return [run for run in runs if run[0][0].x0 < first[-1][0].x1]


TITLE_FONTS = ("arial.ttf", "arialbd.ttf")  # letra de palo, como los títulos dibujados; sin Arial, la del EPUB


@functools.lru_cache(maxsize=64)
def title_picture(image, title):
    """El dibujo de un título (Witch 1) con su texto: el original si dice title; si no (traducido o corregido),
    el mismo dibujo con el texto del OCR tapado con el fondo y title escrito en su sitio, la etiqueta
    («Capítulo 1») en negrita. Sin texto que leer, el dibujo tal cual."""
    from PIL import ImageDraw, ImageFont
    try:
        pix = _rgb(pymupdf.Pixmap(image))
        lines = _title_words(pix)
    except Exception:
        return image
    loose = lambda text: re.sub(r"\W", "", text.lower())
    read = " ".join(text for line in lines for _, text in line)
    if not lines or difflib.SequenceMatcher(None, loose(read), loose(title)).ratio() >= 0.75:
        return image
    picture = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
    area = pymupdf.Rect(lines[0][0][0])
    for line in lines:
        for box, _ in line:
            area |= box
    height = area.height / len(lines)
    inside = picture.crop(tuple(round(v) for v in area))
    ink = min(inside.getdata(), key=sum)  # el color de la letra: lo más oscuro
    ring = area + (-4, -4, 4, 4)
    edge = [picture.getpixel((round(x), round(y))) for x in range(int(ring.x0), int(ring.x1), 2)
            for y in (ring.y0, ring.y1) if 0 <= x < pix.width and 0 <= y < pix.height]
    paper = collections.Counter(edge).most_common(1)[0][0] if edge else (255, 255, 255)
    draw = ImageDraw.Draw(picture)
    draw.rectangle(tuple(round(v) for v in area + (-2, -2, 2, 2)), fill=paper)

    def font(bold, size):
        try:
            return ImageFont.truetype(TITLE_FONTS[bold], size)
        except OSError:
            return ImageFont.truetype(str(FONT_DIR / f"bitter-{700 if bold else 400}-normal.ttf"), size)

    # (palabra, negrita, espacios detrás): tras la etiqueta, dos, como en el dibujo
    label, _, name = title.partition(": ")
    if name and CHAPTER_LABEL.fullmatch(label):
        words = [(w, True, 1) for w in label.split()] + [(w, False, 1) for w in name.split()]
        words[len(label.split()) - 1] = (words[len(label.split()) - 1][0], True, 2)
    else:
        words = [(w, True, 1) for w in title.split()]

    def advance(word, size):
        text, bold, gap = word
        return draw.textlength(text + " " * gap, font=font(bold, size))

    size = round(height * 0.8)
    while True:  # en tantas líneas como el original como mucho; si no cabe, letra menor
        # las siguientes van bajo el nombre, como en el dibujo (Witch 1, cap. 2)
        indent = sum(advance(w, size) for w in words if w[1]) if not words[-1][1] else 0
        rows, row = [], []
        for word in words:
            if row and (indent if rows else 0) + sum(advance(w, size) for w in row) + advance(word, size) > area.width:
                rows.append(row)
                row = []
            row.append(word)
        rows.append(row)
        if len(rows) <= len(lines) or size <= 8:
            break
        size -= 2
    top = area.y0 + (area.height - len(rows) * height) / 2
    for n, row in enumerate(rows):
        x = area.x0 + (indent if n else 0)
        for word in row:
            draw.text((x, top + n * height + height / 2), word[0], fill=ink, font=font(word[1], size), anchor="lm")
            x += advance(word, size)
    out = io.BytesIO()
    picture.save(out, "PNG" if image[:4] == b"\x89PNG" else "JPEG", quality=92)
    return out.getvalue()


def _image_lines(page, rows, infos, body):
    """Dónde puede haber un título hecho imagen (Oukoku e Tsuzuku Michi 3 y 4: texto rojo pasado a imagen, en
    trozos de una franja sobre el texto, sin texto ni marcador): la línea de imágenes de alto de un renglón
    grande, ancha, centrada y por encima del texto; o a media página pegada al margen izquierdo del texto, como
    un párrafo más (Farming Life 2). No ilustraciones ni adornos, que van centrados."""
    width = page.rect.width
    text = [r for r in rows if abs(r.size - body) < 0.5]
    if not text:
        return []
    first = min(r.y for r in text)
    left = min(r.x0 for r in text)
    lines = []
    for b in sorted((pymupdf.Rect(i["bbox"]) for i in infos), key=lambda b: b.y0):
        # Mismo alto y misma altura: la misma línea. La barra de la cabecera de Oukoku 4 cruza el título y no es él
        if lines and abs(b.y0 - lines[-1].y0) < 0.2 * b.height and abs(b.y1 - lines[-1].y1) < 0.2 * b.height:
            lines[-1] |= b
        else:
            lines.append(pymupdf.Rect(b))
    found = []
    for b in lines:
        if (body <= b.height <= 3 * body and b.width >= 3 * b.height
                and (b.y1 < first and abs((b.x0 + b.x1) / 2 - width / 2) < 0.15 * width or abs(b.x0 - left) < 0.5 * body)
                and not any(b.y0 - r.size < r.y < b.y1 + r.size for r in rows)):  # el texto no la pisa
            # Mitsuha 5: título de dos o tres líneas; Farming Life 2 deja un renglón vacío entre ellas
            if found and b.y0 - found[-1].y1 < 1.1 * b.height:
                found[-1] |= b
            else:
                found.append(b)
    return found


def _image_title(page, box):
    """Título leído por OCR en box, o "" si lo que hay no se lee como texto (un dibujo da «E =— 5»)."""
    text = _ocr(page, box + (-2, -2, 2, 2))
    letters = sum(c.isalpha() for c in text)
    if len(text) <= 120 and (KEYWORDS.match(text) or 3 <= letters >= 0.6 * len(text.replace(" ", ""))):
        return text
    return ""


OCR_NUMBER = re.compile(r"(cap[ií]tulo\s+)(\d+)(\)?)", re.I)


def _renumber(titles):
    """Arregla los números de capítulo que el OCR lee mal en letra decorativa (Mitsuha 4 a 6): «3)» es 31, y un
    número entre dos que se siguen de dos en dos es el de en medio («39, 49, 41» -> 40), y el 0 que lee 8 o 9 tras
    el número de antes («49, 58» -> 50) si con lo que sigue no hace secuencia."""
    # y la tilde que el OCR pierde en «Capitulo», como la pone la tipografía del EPUB
    titles = [OCR_NUMBER.sub(lambda m: m[1] + m[2] + ("1" if m[3] else ""), LABEL_START.sub(_label_accent, t), count=1)
              for t in titles]
    numbered = [(k, int(m[2])) for k, t in enumerate(titles) if (m := OCR_NUMBER.match(t))]
    for j in range(1, len(numbered)):
        a, (k, n) = numbered[j - 1][1], numbered[j]
        b = numbered[j + 1][1] if j + 1 < len(numbered) else None
        want = a + 1
        wrong = [(x, y) for x, y in zip(str(want), str(n)) if x != y]
        zero = len(str(n)) == len(str(want)) and len(wrong) == 1 and wrong[0][0] == "0" and wrong[0][1] in "89"
        if n != want and (b == a + 2 or zero and b != n + 1):
            titles[k] = OCR_NUMBER.sub(lambda m: m[1] + str(want), titles[k], count=1)
            numbered[j] = (k, want)
    return titles


