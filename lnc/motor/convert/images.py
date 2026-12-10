"""Portadas y operaciones ráster para reutilizar imágenes entre formatos."""

import colorsys
import functools
import hashlib
import io
import zlib
from collections import defaultdict
from pathlib import Path

import pymupdf
from PIL import Image, ImageOps

from .fonts import FONT_DIR
from .model import BookError
from .storage import MAX_IMAGE_PIXELS


def _image_uses(doc):
    """Páginas por xref y por contenido comprimido, para fondos exportados como objetos distintos (Jitsu 1)."""
    pages, resources = defaultdict(set), {}
    for index, page in enumerate(doc):
        for xref, mask, width, height, bpc, space, alt, _, encoding in page.get_images():
            pages[xref].add(index)
            resources[xref] = width, height, bpc, space, alt, encoding, mask
    uses = {xref: len(found) for xref, found in pages.items()}
    sizes = defaultdict(list)
    for xref, spec in resources.items():
        sizes[spec[:-1]].append(xref)
    hashes, matches = {}, defaultdict(list)
    for spec, xrefs in sizes.items():
        if len(xrefs) == 1:
            continue
        for xref in xrefs:
            mask = resources[xref][-1]
            for stream in (xref, mask) if mask else (xref,):
                if stream not in hashes:
                    data = doc.xref_stream_raw(stream)
                    hashes[stream] = hashlib.blake2b(data, digest_size=16).digest() if data else None
            if hashes[xref] is not None:
                matches[spec, hashes[xref], hashes.get(mask)].append(xref)
    for xrefs in matches.values():
        if len(xrefs) > 1:
            count = len(set().union(*(pages[xref] for xref in xrefs)))
            uses.update(dict.fromkeys(xrefs, count))
    return uses


def _jpeg(pix, quality):
    """JPEG de un pixmap sin transparencia. Con Pillow (libjpeg-turbo): el codificador de MuPDF tardaba 270–600 ms
    por página-ilustración, casi la mitad del análisis (Kage 6). CMYK y otros raros, con MuPDF."""
    mode = {1: "L", 3: "RGB"}.get(pix.n)
    if mode is None or pix.alpha:
        return pix.tobytes("jpg", jpg_quality=quality)
    out = io.BytesIO()
    Image.frombuffer(mode, (pix.width, pix.height), pix.samples_mv, "raw", mode, pix.stride, 1).save(
        out, "JPEG", quality=quality)
    return out.getvalue()


def _rgb(pix, alpha=True):
    """Pixmap en gris o RGB: CMYK u otros pasan a RGB. Con alpha=False, sin transparencia."""
    if pix.alpha and not alpha:
        pix = pymupdf.Pixmap(pix, 0)
    if pix.colorspace and pix.colorspace.n not in (1, 3):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    return pix



def load_cover(path):
    """Imagen de portada desde un archivo, en JPEG: el EPUB declara la portada como cover.jpg."""
    try:
        data = Path(path).read_bytes()
    except OSError as e:
        raise BookError(f"No se pudo abrir la imagen: {e}") from e
    return to_jpeg(data)


def to_jpeg(data):
    """La imagen (JPEG, PNG, WebP…) en JPEG, como van las ilustraciones del libro."""
    if data[:3] == b"\xff\xd8\xff":
        return data
    try:
        pix = pymupdf.Pixmap(data)
    except Exception as e:
        raise BookError(f"No se pudo abrir la imagen: {e}") from e
    return _jpeg(_rgb(pix, alpha=False), 90)


def text_cover(book):
    """Portada dibujada con serie, volumen, título y autor, para cuando el PDF no trae una buena. El color
    del fondo sale de la serie: todos los tomos de una serie comparten color."""
    hue = zlib.crc32((book.series or book.title).encode()) % 360 / 360
    with pymupdf.open() as doc:
        page = doc.new_page(width=600, height=900)
        page.draw_rect(page.rect, color=None, fill=colorsys.hls_to_rgb(hue, 0.22, 0.45))
        page.insert_font("bold", fontfile=str(FONT_DIR / "literata-700-normal.ttf"))
        page.insert_font("text", fontfile=str(FONT_DIR / "literata-400-normal.ttf"))
        top = " · ".join(filter(None, [book.series, book.volume and f"Volumen {book.volume}"]))
        for rect, text, font, size in (((50, 110, 550, 260), top, "text", 30),
                                       ((50, 300, 550, 680), book.title, "bold", 64),
                                       ((50, 740, 550, 850), book.author, "text", 28)):
            while text and size > 10 and page.insert_textbox(rect, text, fontname=font, fontsize=size,
                                                             color=(1, 1, 1), align=1) < 0:
                size -= 4  # no cabe: nada se escribió, se prueba más pequeño
        page.draw_line((200, 285), (400, 285), color=(1, 1, 1), width=1.5)
        return _jpeg(page.get_pixmap(matrix=pymupdf.Matrix(2, 2)), 90)


SHRINK = 1400  # lado mayor de las imágenes reducidas, en píxeles: de sobra para un celular o un e-reader


def _shrink(data, limit=SHRINK):
    """Imagen más ligera: lado mayor de limit píxeles como mucho y JPEG de calidad 75. Con
    transparencia sigue en PNG. Si no gana nada, devuelve la original."""
    pix = pymupdf.Pixmap(data)
    scale = limit / max(pix.width, pix.height)
    if scale < 1:
        pix = pymupdf.Pixmap(pix, round(pix.width * scale), round(pix.height * scale), None)
    small = pix.tobytes("png") if pix.alpha else _jpeg(pix, 75)
    return small if len(small) < len(data) else data


GRAY_GAMMA = [round(255 * (v / 255) ** 1.15) for v in range(256)]  # oscurece un poco los grises medios


def _gray(data):
    """Imagen en escala de grises con más contraste: en un e-reader de tinta pesa menos, y las ilustraciones
    escaneadas, que salen lavadas (grises en vez de negro y blanco), se ven nítidas."""
    pix = pymupdf.Pixmap(data)
    if pix.n - pix.alpha != 1:
        pix = pymupdf.Pixmap(pymupdf.csGRAY, pix)
    mode = "LA" if pix.alpha else "L"
    img = Image.frombuffer(mode, (pix.width, pix.height), pix.samples_mv, "raw", mode, pix.stride, 1)
    gray = ImageOps.autocontrast(img.getchannel("L"), cutoff=0.5).point(GRAY_GAMMA)
    out = io.BytesIO()
    if pix.alpha:
        Image.merge("LA", (gray, img.getchannel("A"))).save(out, "PNG")
    else:
        gray.save(out, "JPEG", quality=85)
    return out.getvalue()


@functools.lru_cache(maxsize=256)  # la lista lo pregunta en cada edición: decodificar costaba 2 s (Kage 5)
def is_wide(data):
    """Ilustración doble (dos páginas del libro en una imagen apaisada): en un celular en vertical
    se ve diminuta, así que la ventana ofrece dividirla o girarla."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            width, height = im.size
            if width * height > MAX_IMAGE_PIXELS:
                return False
    except Image.DecompressionBombError:
        return False
    except Exception:  # un formato que Pillow no lee
        try:
            pix = pymupdf.Pixmap(data)
            if pix.width * pix.height > MAX_IMAGE_PIXELS:
                return False
            width, height = pix.width, pix.height
        except Exception:
            return False
    return width > height * 1.15


def _spread(data, layout):
    """Imagen doble preparada para una pantalla vertical: "split", las dos mitades como páginas
    (la derecha primero, como en el libro japonés); "rotate", girada 90° a la derecha."""
    pix = pymupdf.Pixmap(data)
    with pymupdf.open() as doc:
        page = doc.new_page(width=pix.width, height=pix.height)  # 1 punto = 1 píxel a 72 ppp
        page.insert_image(page.rect, stream=data)
        if layout == "rotate":
            page.set_rotation(90)
            return [_jpeg(page.get_pixmap(), 90)]
        w, h = page.rect.width, page.rect.height
        return [_jpeg(page.get_pixmap(clip=pymupdf.Rect(x0, 0, x0 + w / 2, h)), 90)
                for x0 in (w / 2, 0)]



def _hash(data):
    """Huella de 64×64 en gris de una imagen, para encontrar repetidas aunque cambie la compresión."""
    pix = _rgb(pymupdf.Pixmap(data), alpha=False)
    pix = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.Pixmap(pix, 64, 64, None))
    return pix.samples


def _same(a, b):
    """Misma imagen salvo la compresión: como mucho un 1 % de píxeles muy distintos. Las portadas de
    capítulo con el mismo marco y otro título (Kage) cambian bastante más en la zona del título."""
    return sum(abs(x - y) > 40 for x, y in zip(a, b)) <= len(a) // 100


def duplicate_images(book):
    """Ilustraciones repetidas (la portada otra vez dentro del libro, un inserto duplicado): índices
    de las que sobran. Se conserva la primera; la portada cuenta como ya vista. En un EPUB de entrada, ninguna: la
    portada repetida en su página de portada es parte del libro."""
    if book.origin:
        return []
    seen = [_hash(book.cover)] if book.cover else []
    found = []
    for k, b in enumerate(book.blocks):
        if b.kind != "image" or not b.image:
            continue
        mark = _hash(b.image)
        if any(_same(mark, other) for other in seen):
            found.append(k)
        else:
            seen.append(mark)
    return found


def _trim(data):
    """Recorta el margen blanco uniforme de una ilustración escaneada; si el borde no es blanco o el
    recorte se comería más de la mitad, la deja como está."""
    pix = pymupdf.Pixmap(data)
    if pix.alpha:
        return data
    gray = pymupdf.Pixmap(pymupdf.csGRAY, pix) if pix.n > 1 else pix
    w, h, s = gray.width, gray.height, gray.samples

    def ink(line):
        return min(line) < 235

    top = next((y for y in range(h) if ink(s[y * w:(y + 1) * w])), h)
    bottom = next((y for y in range(h - 1, -1, -1) if ink(s[y * w:(y + 1) * w])), -1) + 1
    left = next((x for x in range(w) if ink(s[x::w])), w)
    right = next((x for x in range(w - 1, -1, -1) if ink(s[x::w])), -1) + 1
    if bottom <= top or right <= left:
        return data
    if (right - left) * (bottom - top) < 0.5 * w * h or (left, top, right, bottom) == (0, 0, w, h):
        return data
    with pymupdf.open() as doc:
        page = doc.new_page(width=w, height=h)
        page.insert_image(page.rect, stream=data)
        return _jpeg(page.get_pixmap(clip=pymupdf.Rect(left, top, right, bottom)), 90)



def image_key(data):
    """Clave de una ilustración para recordar su descripción: el índice del bloque cambia al editar, ella no."""
    return hashlib.sha1(data).hexdigest()[:16]


