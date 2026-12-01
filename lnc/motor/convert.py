"""Convierte PDFs de novelas ligeras en EPUB con texto fluido."""
import base64
import collections
import collections.abc
import colorsys
import csv
import difflib
import functools
import hashlib
import html
import io
import logging
import math
import os
import posixpath
import re
import tempfile
import unicodedata
import urllib.parse
import uuid
import xml.etree.ElementTree as ET
import zipfile
import zlib
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from pathlib import Path

import pymupdf
from PIL import Image, ImageChops, ImageOps
from lnc import ROOT
from lnc.util import registro

logger = logging.getLogger("convert")

MAX_ZIP_ENTRY_BYTES = 300 * 1024 * 1024   # 300 MB límite por entrada de zip
MAX_ZIP_TOTAL_BYTES = 1024 * 1024 * 1024  # 1 GB límite total descomprimido
MAX_IMAGE_PIXELS = 75_000_000             # píxeles máximos para proteger contra bombas de imagen


def decode_xml(raw):
    """Decodifica texto XML (XHTML, OPF, NCX): respeta el BOM (utf-8/utf-16), la declaración
    XML de encoding si existe, utf-8 si no, y cp1252 como último recurso."""
    if not raw:
        return ""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    m = re.search(rb"""<\?xml\b[^>]*\bencoding\s*=\s*["']([^"']+)["']""", raw[:1024], re.I)
    if m:
        enc = m.group(1).decode("ascii", "ignore").strip()
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            pass
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    return raw.decode("cp1252", "replace")


def xml_to_utf8(text):
    """Convierte texto XML a bytes en UTF-8 asegurando que la declaración encoding diga utf-8."""
    if isinstance(text, str):
        text = re.sub(r"""(<\?xml\b[^>]*\bencoding\s*=\s*)["'][^"']+["']""", r'\1"utf-8"', text, count=1, flags=re.I)
        return text.encode("utf-8")
    return text


MEMO_SIZE = 50000  # resultados por función de _memo: de sobra para varios libros


def _memo(fn):
    """Como functools.lru_cache de un argumento, con su dict a la vista (.cache): el proceso de trabajo se lo
    pasa a la ventana. Lleno, se vacía entero: más simple que llevar el orden de uso."""
    cache = {}

    @functools.wraps(fn)
    def memo(arg):
        try:
            return cache[arg]
        except KeyError:
            pass
        if len(cache) >= MEMO_SIZE:
            cache.clear()
        cache[arg] = value = fn(arg)
        return value

    memo.cache = cache
    return memo


BAND = 0.12     # franja superior/inferior (fracción de la altura) donde viven encabezados y pies
REPEAT = 0.30   # fracción de páginas en que una línea debe repetirse para ser encabezado o pie
KEYWORDS = re.compile(
    r"(cap[ií]tulo|pr[oó]logo|ep[ií]logo|interludio|historia paralela|palabras de cierre"
    r"|extra|parte|chapter|prologue|epilogue|afterword|interlude)\b", re.I)
TOC_TITLE = re.compile(r"(contenidos?|[ií]ndice|tabla de contenidos?|contents|table of contents):?", re.I)
DOT_LEADER = re.compile(r"[.\-_·…]{4,}\s*(?:p[áa]g\.?\s*)?(\d+)\s*\|?$", re.I)  # "..... 12", "---- Pág. 54"
TOC_SKIPPED = "se omitió como índice del PDF"  # motivo en Book.skipped de una página de índice
SCENE_BREAK = re.compile(r"[\s☆★*＊◆◇●○■□♦♢※✦✧❖◈•·#~◎◯♠♣♥♤♧♡◊_]+")  # «_____» (Easygoing, Bell T)
# Fuente Symbol sin tabla Unicode: PyMuPDF da el código de la fuente (Mitsuha 6 [Bell T]: 0xAA es ♠, sale «ª»)
SYMBOL_FONT = str.maketrans({"\xa7": "♣", "\xa8": "♦", "\xa9": "♥", "\xaa": "♠", "\xb7": "•", "\xe0": "◊",
                             "\xb4": "×", "\xa5": "∞", "\xae": "→", "\xac": "←"})
END_PUNCT = (".", "!", "?", "…", '"', "'", "»", "”", "’", ":", ")", "]")  # "]": notas del traductor
SOFT_HYPHEN = "\u00ad"  # guion de partición: solo se ve si cae al final de la línea
TAGS = re.compile(r"<[^>]+>")
# Elementos vacíos de HTML según MDN («Elemento vacío»): sin contenido ni etiqueta de cierre; «<hr>» vale igual que
# «<hr/>» (en el EPUB, XHTML, se escriben con la barra). param está obsoleto, pero sigue sin cierre
VOID_ELEMENTS = frozenset({"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source",
                           "track", "wbr"})
# Una línea del editor que es solo una raya («<hr>», «<hr/>», con atributos): el elemento <hr> de HTML, que MDN define
# como cambio temático (de escena); en el libro sigue siendo una raya, no «* * *» ni un adorno
RULE_LINE = re.compile(r'<hr(?:\s+[\w:.-]+="[^"<>]*")*\s*/?>')
# U+FFFC: el hueco que PyMuPDF deja en el texto por una imagen en l\u00ednea de un EPUB (la imagen sale aparte)
BAD_XML = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffc\ufffe\uffff]")


class BookError(ValueError):
    """Un libro que no se puede convertir y el porqué, para quien usa la app (sin texto, con contraseña, dañado). No
    es un fallo de la app: el registro lo apunta como aviso, sin la pila ni errores.log."""


@dataclass
class Row:
    text: str     # texto plano
    html: str     # texto con <i>/<b>, escapado para XHTML
    x0: float
    x1: float
    y: float      # línea base
    size: float
    bold: bool
    heading: bool = False  # se decide en analyze, cuando ya se conoce el tamaño normal del texto
    starts: bool = False   # con esta línea empieza un marcador del PDF: abre un título nuevo
    box: tuple = ()        # rectángulo propio si la línea junta varias (etiqueta + nombre debajo)


@dataclass
class Block:
    kind: str           # "p" | "heading" | "image" | "break"
    page: int           # página de origen (empieza en 1)
    html: str = ""
    image: bytes = b""  # JPEG si kind == "image"
    keep: bool = True   # imagen: va en el EPUB (False = descartada, se puede recuperar en la ventana)
    layout: str = ""    # imagen doble: "" tal cual, "split" en dos páginas, "rotate" girada 90°
    align: str = ""     # párrafo: "center" si en el PDF va centrado (cartas, carteles, avisos)
    rect: tuple = ()    # (x0, y0, x1, y1) del título en su página, para resaltarlo en la vista previa
    # EPUB de entrada (read_epub): el elemento del que sale, para escribir el libro parcheando el original
    tag: str = ""       # etiqueta del elemento ("p", "h2", "li"…)
    src: tuple = ()     # (archivo, inicio y fin del contenido, inicio y fin del elemento); inicio -1: título sintético
    orig: str = ""      # html tal como se leyó: si html sigue igual, se copian los bytes originales
    ref: str = ""       # imagen: su archivo dentro del EPUB
    title: str = ""     # título: el nombre de la fila (el del índice del EPUB), si no es su texto
    # Etiqueta de apertura del párrafo si no es la de siempre: la del EPUB de entrada (<p class="no-indent">) o la que
    # pone el editor (<h3>, <p style="text-align: justify">). En las líneas del editor va delante del texto
    opening: str = ""
    # Primer bloque de una sección: su cabecera editada en «Código HTML», (archivo del EPUB de entrada o "", lo de
    # antes del texto, lo de después). Vacía: la de siempre
    shell: tuple = ()


@dataclass
class Book:
    title: str
    author: str
    cover: bytes        # JPEG
    blocks: list
    candidates: list    # índices en blocks de los títulos de capítulo detectados
    series: str = ""    # serie a la que pertenece ("" si no se sabe)
    volume: str = ""    # número de volumen dentro de la serie ("1", "2.5")
    publisher: str = ""    # grupo de traducción
    translator: str = ""
    description: str = ""  # sinopsis
    illustrator: str = ""
    proofreader: str = ""  # corrección
    editor: str = ""       # edición (de las ilustraciones, maquetación…)
    original_title: str = ""
    subjects: str = ""     # géneros, separados por comas
    date: str = ""         # fecha de publicación (AAAA o AAAA-MM-DD)
    skipped: list = field(default_factory=list)  # [(página, letras, motivo)] de texto que no entró
    toc: list = field(default_factory=list)  # [(título, página o None)] del índice impreso del PDF
    # [(índice de la ilustración, [bloques que sustituye], [cuáles de ellos eran capítulo])] de
    # _credit_pages_as_images: con ellos una revisión hecha antes sobre esos bloques se traslada (uncredited)
    credit_pages: list = field(default_factory=list)
    # [(índice en el análisis de antes, título)] de los títulos de solo ilustraciones que ya no se ponen (Witch 1:
    # «Insert»): con ellos una revisión hecha antes se traslada (app._migrate_dropped)
    dropped_titles: list = field(default_factory=list)
    # «Más datos…»: página de título y metadatos de catálogo (identificadores, nombres en japonés, colección)
    subtitle: str = ""
    franchise: str = ""          # colección por encima de la serie («Date A Live» sobre «Planet Mukuro»)
    book_type: str = ""          # dc:type; vacío = «Novela ligera»
    rating: str = ""             # valoración 0-5 (calibre:rating va de 0 a 10)
    romaji_title: str = ""
    author_native: str = ""      # nombre en japonés: alternate-script y furigana en la página de título
    illustrator_native: str = ""
    epub_by: str = ""            # maquetación del EPUB (rol mrk)
    distributor: str = ""        # rol dst
    relay: str = ""              # traducción intermedia («chn-ing: Inverse ★ Kurumi»)
    isbn: str = ""
    asin: str = ""
    source_url: str = ""         # página de la traducción original
    links: str = ""              # «Texto = https://…», uno por línea: enlaces de la página de título
    revised: str = ""            # fecha de la última corrección del texto
    origin: str = ""             # EPUB de entrada leído por read_epub: write_epub lo parchea en vez de rehacerlo
    vertical: bool = False       # EPUB japonés escrito en vertical (de derecha a izquierda)
    css_overrides: dict = field(default_factory=dict)  # {ruta_epub: texto_css} editado por el usuario en el editor


VOLUME = re.compile(r"\b(?:vol(?:umen|ume)?\.?|tomo)\s*0*(\d+(?:[.,]\d+)?)", re.I)


def _series_volume(stem, meta_title):
    """Serie y volumen desde el nombre del archivo ("Serie - Volumen 01 [WP]" -> "Serie", "1").
    Si el nombre no dice la serie ("Volumen 1 World Project"), se usa el título del PDF."""
    m = VOLUME.search(stem)
    if not m:
        # «Volumen SS1» (historias cortas, Strange Grief): la serie sí, sin número que ordenar
        side = re.search(r"\b(?:vol(?:umen|ume)?\.?|tomo)\s*[^\W\d_]+\d*\b", stem, re.I)
        series = re.sub(r"\[[^\]]*\]", "", stem[:side.start()]).strip(" -–—_.") if side else ""
        return series, ""
    series = re.sub(r"\[[^\]]*\]", "", stem[:m.start()]).strip(" -–—_.")
    # el título del PDF «Maryoku - Volumen 3» también lleva el volumen: la serie es lo de antes
    if not series:
        series = VOLUME.split(meta_title)[0].strip(" -–—_.") or meta_title.strip()
        if series.isupper():  # «KAGE NO … NARITAKUTE!» (Kage 7): como los otros tomos, o el lector ve dos series
            words = series.rstrip("!¡?¿. ").lower().split(" ")
            series = " ".join(w if n and w in SERIES_PARTICLES else w[:1].upper() + w[1:] for n, w in enumerate(words))
    return series, m.group(1).replace(",", ".")


# Partículas japonesas y palabras cortas del español que van en minúscula en el nombre de una serie
SERIES_PARTICLES = set("no ni wa wo ga to de e mo ka na o del la el los las y en a con por para un una".split())


QUOTE_OPENERS = set("  ([¿¡—–«“‘")  # tras estos caracteres, una comilla abre
QUOTE_CLOSE_NEXT = set(" ,.;:!?)»”")      # antes de estos, una comilla cierra aunque siga a un espacio
DASH_CLOSE_NEXT = set(",.;:!?)»”…")       # tras una raya de cierre puede venir puntuación


def _dashes(chunks):
    """Guiones que hacen de raya, al estilo RAE: el que abre el párrafo es la raya de diálogo
    ("- Hola" -> "—Hola") y los demás abren o cierran un inciso ("-dijo-." -> "—dijo—."): la raya de
    apertura va pegada a lo que sigue y la de cierre a lo que precede. Un guion entre letras o cifras
    (Greg-sama, 1-2) no se toca. Las letras quitadas quedan como "" en chunks."""
    chars = [(c, j, i) for j, chunk in enumerate(chunks) for i, c in enumerate(chunk)]
    first = next((n for n, (c, _, _) in enumerate(chars) if not c.isspace()), None)
    opened = False

    def put(n, s):
        if n < len(chars):  # tras un guion al final del párrafo, el espacio siguiente es imaginario
            chunks[chars[n][1]][chars[n][2]] = s

    for n, (c, _, _) in enumerate(chars):
        if c not in "-–—":
            continue
        prev = chars[n - 1][0] if n else " "
        nxt = chars[n + 1][0] if n + 1 < len(chars) else " "
        if n == first:
            put(n, "—")
            if nxt == " ":
                put(n + 1, "")
            continue
        before, after = prev.isspace(), nxt.isspace() or nxt in DASH_CLOSE_NEXT
        if before == after:  # entre espacios decide el inciso abierto; entre letras, palabra compuesta
            if not before:
                continue
            opening = not opened
        elif before:
            if nxt.isdigit():  # número negativo
                continue
            opening = True
        else:
            opening = False
        put(n, "—")
        if opening and nxt == " ":
            put(n + 1, "")
        elif not opening and prev == " ":
            put(n - 1, "")
        opened = opening


@functools.lru_cache(maxsize=50000)  # la vista previa reescribe el capítulo en cada cambio: casi todo igual
def _typography(html_text, dashes=True):
    """Tipografía de un párrafo al estilo RAE: «…» (y “…” dentro), ‘…’, puntos suspensivos, raya
    de diálogo e incisos (_dashes) y espacios. No toca las etiquetas <i>/<b>: la posición de cada
    comilla se mira a través de ellas. La cuenta de comillas abiertas empieza en cada párrafo, para
    no arrastrar errores del PDF. dashes=False en los títulos: en "Serie - Volumen 1" el guion separa."""
    parts = re.split(r"(<[^>]+>)", html_text)  # el texto queda en las posiciones pares
    for k in range(0, len(parts), 2):
        text = parts[k]
        if dashes:  # raya doble japonesa entre palabras («familia——su madre»): inciso, con sus espacios
            text = re.sub(r"(?<=[^\W\d_])\s*[—―─]{2,}\s*(?=[^\W\d_]|[¿¡«“\"])", " — ", text)
        text = re.sub(r"[—―─]{2,}", "—", text)
        text = re.sub(r"…\.+", "…", re.sub(r"\.{3,}", "…", text)).replace("─", "—")  # «….»: sobra el punto
        text = re.sub(r"(?<=[^\W\d_]{2})…(?=[A-ZÁÉÍÓÚÑ])", "… ", text)  # «Uhm…Esta» (Strange Grief 2: 76 veces)
        text = re.sub(r" {2,}", " ", text)
        parts[k] = re.sub(r" +([,.;:!?])", r"\1", text)
    chunks = [list(parts[k]) for k in range(0, len(parts), 2)]
    if dashes:
        _dashes(chunks)  # antes que las comillas: tras una raya, la comilla abre
    chars = [(c, j, i) for j, chunk in enumerate(chunks) for i, c in enumerate(chunk) if c]
    depth = 0
    for n, (c, j, i) in enumerate(chars):
        prev = chunks[chars[n - 1][1]][chars[n - 1][2]] if n else " "  # ya convertido
        nxt = chars[n + 1][0] if n + 1 < len(chars) else " "
        # Abre tras espacio o signo de apertura, o justo tras un cierre (“Hola.”“Adiós.”)
        opening = (prev in QUOTE_OPENERS or prev in "»”") and nxt not in QUOTE_CLOSE_NEXT
        if c in '"“”':
            if opening:
                chunks[j][i] = "“" if depth else "«"
                depth += 1
            else:
                chunks[j][i] = "”" if depth > 1 else "»"
                depth = max(0, depth - 1)
        elif c == "«":
            depth += 1
        elif c == "»":
            depth = max(0, depth - 1)
        elif c == "'":
            chunks[j][i] = "‘" if opening else "’"  # entre letras es apóstrofo: ’
    for j, chunk in enumerate(chunks):
        parts[2 * j] = "".join(chunk)
    # «—Hola, —dijo» -> «—Hola —dijo»: el mismo arreglo que el aviso «Puntuación del inciso del narrador»
    if dashes:
        return _dialog_fix("".join(parts))
    return LABEL_START.sub(_label_accent, "".join(parts))  # títulos: «Prologo:» -> «Prólogo:»


LABEL_START = re.compile(r"^((?:<[^>]+>|[^\w<])*)(capitulo|prologo|epilogo)\b", re.I)


def _label_accent(m):
    """La tilde que le falta a Capítulo, Prólogo o Epílogo al empezar un título, con sus mayúsculas."""
    word, fixed = m[2], LABEL_FIX[m[2].lower()]
    return m[1] + (fixed.upper() if word.isupper() else fixed if word[0].isupper() else fixed.lower())


def _bold(s):
    return bool(s["flags"] & pymupdf.TEXT_FONT_BOLD) or "bold" in s["font"].lower()


def _italic(s):
    font = s["font"].lower()
    return bool(s["flags"] & pymupdf.TEXT_FONT_ITALIC) or "italic" in font or "oblique" in font


REF = re.compile(r"\d{1,3}|\*{1,3}|[†‡]")  # llamada de nota: número o asterisco en letra pequeña
REF_MARK = re.compile(r'<sup class="ref">([^<]+)</sup>')  # llamada en una fila, hasta saber si hay nota
NOTE = re.compile(r'<span class="nota">(.*?)</span>')  # nota al pie dentro de su párrafo


def _ref(s, spans):
    """Llamada de nota: span de cifras pegado a una palabra en letra mayor y elevado sobre su línea.
    Toma la línea base de esa palabra, porque elevado caería en otra fila. Si no lo es, s tal cual."""
    near = [t for t in spans if t is not s and t["size"] >= s["size"] * 1.25
            and -1 <= t["origin"][1] - s["origin"][1] <= t["size"] * 0.6
            and min(abs(s["bbox"][0] - t["bbox"][2]), abs(t["bbox"][0] - s["bbox"][2])) < t["size"]]
    if not near:
        return s
    t = min(near, key=lambda t: abs(t["origin"][1] - s["origin"][1]))
    return {**s, "origin": (s["origin"][0], t["origin"][1]), "ref": True}


def _row(spans):
    spans.sort(key=lambda s: s["origin"][0])
    texts, parts = [], []
    for k, (prev, s) in enumerate(zip([None] + spans, spans)):
        t = BAD_XML.sub("", s["text"])
        if s.get("ref"):  # fuera del texto plano: no cuenta para títulos ni párrafos
            parts.append(f'<sup class="ref">{html.escape(t.strip())}</sup>')
            continue
        if k == len(spans) - 1 and t.rstrip().endswith(SOFT_HYPHEN):
            t = t.rstrip()[:-1] + "-"
        t = t.replace(SOFT_HYPHEN, "")
        # Espacio solo si hay hueco visible: un cambio de fuente dentro de "<i>hola</i>," no lo lleva.
        if (texts and not texts[-1].endswith(" ") and not t.startswith(" ")
                and s["bbox"][0] - prev["bbox"][2] > s["size"] * 0.15):
            texts.append(" ")
            parts.append(" ")
        texts.append(t)
        part = s.get("icon") or html.escape(t, quote=False)
        if _italic(s):
            part = f"<i>{part}</i>"
        if _bold(s):
            part = f"<b>{part}</b>"
        parts.append(part)
    main = max(spans, key=lambda s: len(s["text"].strip()))
    return Row(" ".join("".join(texts).split()), "".join(parts).strip(),
               spans[0]["bbox"][0], spans[-1]["bbox"][2], spans[0]["origin"][1],
               round(main["size"], 1), all(_bold(s) for s in spans))


def _rows(page, infos):
    """Agrupa los spans por línea base: el texto justificado parte una línea en varios spans.
    Las líneas que no van en horizontal se saltan: son el encabezado y el pie de una página girada
    para una ilustración apaisada (Re Zero 6), que quedarían en mitad de la página como títulos.
    Sin TEXT_PRESERVE_IMAGES: el dict copiaba los bytes de cada imagen y aquí solo cuenta el texto (Maryoku 1: 1,5 s)."""
    flags = pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    spans = [s for b in page.get_text("dict", flags=flags)["blocks"] for line in b.get("lines", [])
             if abs(line["dir"][0]) > 0.9 for s in line["spans"] if BAD_XML.sub("", s["text"]).strip()]
    spans = [_ref(s, spans) if REF.fullmatch(s["text"].strip()) else s for s in spans]
    for s in spans:
        if "symbol" in s["font"].lower():
            s["text"] = s["text"].translate(SYMBOL_FONT)
    _inline_glyphs(page, spans, infos)
    rows, group = [], []
    for s in sorted(spans, key=lambda s: s["origin"][1]):
        if group and abs(s["origin"][1] - group[0]["origin"][1]) > 2:
            rows.append(_row(group))
            group = []
        group.append(s)
    if group:
        rows.append(_row(group))
    return rows


def _footnotes(rows, body, height):
    """Separa las notas al pie de una página: filas de la mitad inferior, en letra menor que el cuerpo,
    que empiezan por una llamada; las filas siguientes en esa letra las continúan. El número puede venir
    en el mismo span que la nota («5 Los tics…», Re Zero 3): vale si la página tiene esa llamada.
    Devuelve (filas del cuerpo, {número: html de la nota})."""
    refs = {n for r in rows for n in REF_MARK.findall(r.html)}
    kept, notes, current = [], {}, None
    for r in rows:
        m = REF_MARK.match(r.html) or re.match(r"(\d{1,3}|\*{1,3}|[†‡])\s+", r.html)
        small = not r.heading and r.size < body - 0.5 and r.y > height / 2
        if small and m and (m[0].startswith("<") or m[1] in refs):
            current = m[1]
            notes[current] = r.html[m.end():].strip()
        elif small and current is not None:
            notes[current] = _join(notes[current], r.html)
        else:
            current = None
            kept.append(r)
    return kept, notes


def _attach_notes(blocks, notes):
    """Cambia cada llamada de los bloques por su nota (dentro del párrafo, así sobrevive a editar y
    mover secciones). Una llamada sin nota vuelve a ser texto («m²»); una nota sin llamada va al final
    del último párrafo, para no perderla. Sin párrafo (página de título), devuelve esas notas para
    que vayan en uno propio."""
    used = set()

    def note(m):
        if m[1] not in notes or m[1] in used:  # cada nota, una vez: el segundo «2» es un exponente
            return m[1]
        used.add(m[1])
        return f'<span class="nota">{notes[m[1]]}</span>'

    for b in blocks:
        b.html = REF_MARK.sub(note, b.html)
    rest = "".join(f'<span class="nota">{text}</span>' for num, text in notes.items() if num not in used)
    last = next((b for b in reversed(blocks) if b.kind == "p"), None)
    if last is None:
        return rest
    last.html += rest
    return ""


def _norm(text):
    return re.sub(r"\d+", "#", " ".join(text.lower().split()))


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


def _strip_margins(pages, heights):
    """Quita encabezados y pies: líneas de las franjas que se repiten en muchas páginas."""
    def in_band(r, h):
        return r.y < h * BAND or r.y > h * (1 - BAND)

    def loose(text):  # "Einherjar Project Prólogo | 11" y "… Capítulo 3 | 25" -> "einherjar project"
        return " ".join(re.sub(r"[\W\d_]+", " ", KEYWORDS.sub(" ", _norm(text).replace("#", " "))).split())

    counts, loose_counts = collections.Counter(), collections.Counter()
    sizes = collections.defaultdict(collections.Counter)  # texto -> tamaños con que sale en las franjas
    numbers = collections.Counter()  # franja (True: la de arriba) -> páginas con un número suelto en ella
    for rows, h in zip(pages, heights):
        band = [r for r in rows if in_band(r, h)]
        counts.update({_norm(r.text) for r in band})
        numbers.update({r.y < h / 2 for r in band if _norm(r.text) == "#"})
        loose_counts.update({loose(r.text) for r in band})
        for r in band:
            sizes[_norm(r.text)][round(r.size)] += 1
    least = max(2, REPEAT * len(pages))
    repeated = {k for k, n in counts.items() if n >= least}

    def big(r):
        # El título del capítulo en la franja, mucho mayor que el encabezado pequeño que repite su texto
        # (no un tamaño algo distinto: Mitsuha 6 numera algunas páginas en otra letra)
        return r.size >= 1.3 * sizes[_norm(r.text)].most_common(1)[0][0]
    # Encabezados que cambian con el capítulo: la variante del prólogo o de las palabras del autor
    # ("Einherjar Project Palabras del autor | 230") sale en pocas páginas, pero empieza igual.
    loose_repeated = tuple(k for k, n in loose_counts.items() if n >= least and len(k) >= 6)

    def page_number(r, h):
        # Oukoku 1, págs. 26 y 146: el apartado «3» cae arriba, en la franja, y la página se numera abajo
        top = r.y < h / 2
        return _norm(r.text) == "#" and not (numbers[top] < least <= numbers[not top])

    def margin(r, h):
        if not in_band(r, h):
            return False
        # La clave suelta solo para líneas con número de página que no abren con "Capítulo…": un título
        # de capítulo en la franja superior también se queda en pocas palabras repetidas
        footer = re.search(r"\d", r.text) and not KEYWORDS.match(r.text.strip(LABEL_DECOR))
        return (page_number(r, h) or (_norm(r.text) in repeated - {"#"} and not big(r))
                or bool(footer and loose_repeated and loose(r.text).startswith(loose_repeated)))

    return [[r for r in rows if not margin(r, h)] for rows, h in zip(pages, heights)]


def _is_heading(r, body):
    if len(r.text) > 120:
        return False
    return r.size >= body * 1.3 or (r.bold and (r.size >= body * 1.1 or bool(KEYWORDS.match(r.text))))


LABEL_DECOR = "»«-–—|·*~ "  # adornos alrededor de una etiqueta de capítulo: "» Capítulo 1 «", "«Prólogo»"
HEADING_DECOR = "◆◇♦■□●○◈❖✦✧★☆ "  # símbolos que adornan un título por delante o detrás: «◆Prólogo»
CHAPTER_LABEL = re.compile(
    r"(?:cap[ií]tulo|chapter|pr[oó]logo|prologue|ep[ií]logo|epilogue|interludio|interlude|anexo|parte|part"
    r"|volumen|historia\b[^:]*)(?: [\w.]+)?", re.I)


def _label(row):
    """Texto de una etiqueta de capítulo sola ("» Capítulo 1 «", "«Prólogo»", "CAPITULO UNO:"), sin
    adornos; None si la línea es otra cosa."""
    text, raw = row.text.strip(LABEL_DECOR).rstrip(":.").strip(), row.text.strip()
    # Con adorno a los dos lados: «Shadow»» es el final de un título partido («… «Absolute» + «Shadow»», Strange
    # Grief 2), no una etiqueta; quitarle el » lo dejaba sin cerrar
    marked = raw.endswith((":", ".")) or (raw[:1] in LABEL_DECOR and raw[-1:] in LABEL_DECOR)  # «Bonus Story:»
    if text and (CHAPTER_LABEL.fullmatch(text) or (marked and text != raw and len(text) <= 40)):
        return text
    return None


def _join_labels(rows):
    """Algunos PDF ponen la etiqueta del capítulo en una línea y el nombre debajo, en negrita y a
    veces más pequeño que un título: se unen en un solo título "Capítulo 1: Nombre"."""
    joined, i = [], 0
    while i < len(rows):
        row = rows[i]
        label = _label(row)
        # Sin ser título, solo si encima de un título: el número de capítulo pequeño y sin negrita de un EPUB
        if not row.heading and not (label and CHAPTER_LABEL.fullmatch(label) and i + 1 < len(rows)
                                    and rows[i + 1].heading):
            label = None
        if label is None:
            joined.append(row)
            i += 1
            continue
        names, j = [], i + 1
        while j < len(rows) and len(names) < 3:
            nxt, last = rows[j], (names[-1] if names else row)
            # Un marcador abre un título nuevo, salvo en la primera línea bajo la etiqueta: hay PDF que
            # marcan "Capitulo 1" y, en el nivel 2, su nombre (Re Zero 3). "Parte 1" no es un nombre.
            # El hueco se mide con la letra mayor: entre líneas base crece con la de abajo (Making Magic: «Chapter 3»
            # en 11 pt y el nombre en 16,5, 27 pt más abajo)
            if (len(nxt.text) > 120 or not (nxt.bold or nxt.heading) or (nxt.starts and names)
                    or SUBPART.fullmatch(nxt.text.strip())
                    or nxt.y - last.y >= 2.2 * max(last.size, nxt.size)
                    or (names and abs(nxt.size - names[0].size) >= 0.5)):
                break
            names.append(nxt)
            j += 1
        text = f"{label}: {' '.join(n.text for n in names)}" if names else label
        group = [row] + names
        joined.append(replace(row, text=text, html=html.escape(text), heading=True, box=_rect(group),
                              x0=min(r.x0 for r in group), x1=max(r.x1 for r in group)))
        i = j
    return joined


def _is_toc(rows):
    """Página de índice del PDF: título "Contenido" en sus primeras líneas (puede haber créditos
    encima) o al menos tres líneas con puntos o guiones hasta el número de página."""
    return (any(TOC_TITLE.fullmatch(r.text) for r in rows[:3])
            or sum(bool(DOT_LEADER.search(r.text)) for r in rows) >= 3)


def _toc_entries(rows):
    """Títulos de una página de índice: [(título, página o None)]. Un título largo sigue en la línea de abajo
    hasta la que acaba en puntos y número; una línea que empieza por palabra clave («Capítulo 11») abre otro
    aunque el de antes acabe en un número sin puntos («… mundo . 36»). Sin puntos en la página, sin páginas."""
    start = next((n + 1 for n, r in enumerate(rows[:3]) if TOC_TITLE.fullmatch(r.text.strip())), 0)  # tras «Contenido»
    leaders = any(DOT_LEADER.search(r.text) for r in rows)
    entries, text = [], ""

    def flush():
        m = re.search(r"[\s.…·]+(\d+)$", text) if leaders else None
        entries.append(((text[:m.start()] if m else text).strip(LABEL_DECOR), int(m[1]) if m else None))

    for r in rows[start:]:
        line = r.text.strip(LABEL_DECOR)  # "| Prólogo | ...... 15"
        if text and KEYWORDS.match(line):
            flush()
            text = ""
        text = f"{text} {line}".strip()
        m = DOT_LEADER.search(text)
        if m:
            entries.append((text[:m.start()].strip(LABEL_DECOR), int(m[1])))
            text = ""
    if text:
        flush()
    return [(title, page) for title, page in entries if title]


TOC_LABEL = re.compile(r"(cap[ií]tulo|chapter|pr[oó]logo|prologue|ep[ií]logo|epilogue|interludio|interlude)\d*")


def _toc_match(a, b):
    """Dos títulos son el mismo (claves de _key): iguales; uno empieza como el otro (el índice dice solo
    «Capítulo 1», o la página corta el título), sin confundir «Capítulo 1» con «Capítulo 10»; o la misma
    etiqueta («Capítulo 4: Thousand Tricks» y «Capítulo 4: Mil trucos», traducidos distinto)."""
    short, long_ = sorted((a, b), key=len)
    if len(short) < 4:
        return short == long_ and bool(short)
    if long_.startswith(short) and (len(short) >= 10 or short == long_ or not long_[len(short)].isdigit()):
        return True
    la, lb = TOC_LABEL.match(a), TOC_LABEL.match(b)
    return bool(la and lb and la[0] == lb[0] and (la[0][-1].isdigit() or not la[0].startswith(("cap", "chap"))))


def _links_only(page, rows):
    """Página cuyas líneas son casi todas enlaces a otras páginas del libro: la continuación de un índice
    (un EPUB compuesto por PyMuPDF reparte el suyo en varias páginas, y solo la primera dice «Contenido»)."""
    links = [link["from"] for link in page.get_links() if link["kind"] == pymupdf.LINK_GOTO]
    inside = sum(any(pymupdf.Point(r.x0 + 1, r.y - r.size / 3) in rect for rect in links) for r in rows)
    return bool(rows) and inside >= 0.8 * len(rows)


def _first_group(rows):
    """Primer título de una página que solo tiene títulos (el resto son duplicados decorativos)."""
    group = [rows[0]]
    for r in rows[1:]:
        if abs(r.size - rows[0].size) >= 0.5:
            break
        group.append(r)
    return group


def _key(text):
    """Clave para comparar títulos: solo letras y números (una repetición puede perder el "!")."""
    return re.sub(r"[\W_]+", "", text.lower())


def _rect(rows):
    """Rectángulo que abarca unas líneas: la caja del span no sirve (Cambria la estira), así que
    se calcula desde la línea base y el tamaño de letra. Un Block aporta su rect: así crece línea a línea."""
    boxes = [r.rect if isinstance(r, Block) else r.box or (r.x0, r.y - r.size, r.x1, r.y + r.size * 0.3) for r in rows]
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def _title(rows):
    """Clave del primer título de la página, para comparar páginas."""
    heads = [r for r in rows if r.heading]
    return _key(" ".join(r.text for r in _first_group(heads))) if heads else ""


def _frames(page, drawings):
    """Recuadros dibujados alrededor de un texto: The World's Strongest Witch 1 pone las ventanas de estado en una
    doble línea hecha de tiras finas. Un marco son tiras que se tocan con lados a izquierda y derecha y algún borde
    arriba o abajo (partido entre páginas le falta uno); también vale un rectángulo trazado de una vez."""
    pieces, boxes = [], []
    for d in drawings:
        r = pymupdf.Rect(d["rect"])
        if min(r.width, r.height) <= 4 and max(r.width, r.height) >= 20:
            pieces.append(r)
        elif ("s" in (d.get("type") or "") and r.width >= 40 and r.height >= 20
              and any(item[0] == "re" for item in d["items"])):
            boxes.append(r)
    groups = []
    for p in pieces:
        near = [g for g in groups if any((p + (-3, -3, 3, 3)).intersects(q) for q in g)]
        groups = [g for g in groups if all(g is not h for h in near)] + [[p] + [q for g in near for q in g]]
    for g in groups:
        box = pymupdf.Rect(g[0])
        for q in g[1:]:
            box |= q
        flat, tall = [q for q in g if q.width > q.height], [q for q in g if q.width <= q.height]
        if (any(abs(q.x0 - box.x0) < 6 for q in tall) and any(abs(q.x1 - box.x1) < 6 for q in tall)
                and any(abs(q.y0 - box.y0) < 6 or abs(q.y1 - box.y1) < 6 for q in flat)):
            boxes.append(box)
    area = page.rect.width * page.rect.height
    return [b for b in boxes if b.height >= 20 and b.width * b.height < 0.85 * area]


# Símbolos que algunas novelas meten como imagen diminuta en el texto, y su dibujo en la fuente de símbolos de Windows
GLYPHS = "■□◆◇●○♥♡★☆♪♫➔→▶▲△▼▽✓✗※"
SYMBOLS_TTF = Path(os.environ.get("WINDIR") or r"C:\Windows") / "Fonts" / "seguisym.ttf"
# Icono en imagen que no es ningún símbolo de GLYPHS: va en el párrafo con su PNG dentro, así lo llevan igual la vista
# previa, el recopilatorio y las revisiones guardadas; write_epub lo saca a un archivo
ICON = re.compile(r'<img class="icono" src="data:image/png;base64,([A-Za-z0-9+/]+=*)" alt=""/>')
ICON_TAG = re.compile(r'(<img class="icono" [^>]*>)')  # para partir una línea por sus iconos
ICON_MARK = re.compile(r'&lt;(img class="icono" src="data:image/png;base64,[A-Za-z0-9+/]+=*" alt=""/)&gt;')


def _shape(pix):
    """(silueta rellena en cuadrícula de 24x24, tinta/silueta, ancho/alto) del dibujo de pix recortado a su tinta;
    None sin tinta. La silueta rellena compara la forma aunque el trazo sea fino; la proporción de tinta distingue
    ♡ de ♥ y ◇ de ◆."""
    w, h, data, stride = pix.width, pix.height, pix.samples, pix.stride
    ink = [[data[y * stride + x] < 128 for x in range(w)] for y in range(h)]
    ys = [y for y in range(h) if any(ink[y])]
    if not ys:
        return None
    xs = [x for x in range(w) if any(ink[y][x] for y in ys)]
    y0, y1, x0, x1 = ys[0], ys[-1] + 1, xs[0], xs[-1] + 1
    w, h = x1 - x0, y1 - y0
    # Una celda tiene tinta si la tiene cualquier punto suyo: tomar uno solo abría huecos en un trazo fino (♡)
    grid = [[any(ink[y][x] for y in range(y0 + h * j // 24, max(y0 + h * (j + 1) // 24, y0 + h * j // 24 + 1))
                 for x in range(x0 + w * i // 24, max(x0 + w * (i + 1) // 24, x0 + w * i // 24 + 1)))
             for i in range(24)] for j in range(24)]
    outside, todo = set(), [(i, j) for i in range(24) for j in (0, 23)] + [(i, j) for j in range(24) for i in (0, 23)]
    while todo:  # lo que se alcanza desde el borde sin cruzar tinta es fuera; el resto, la silueta
        i, j = todo.pop()
        if 0 <= i < 24 and 0 <= j < 24 and (i, j) not in outside and not grid[j][i]:
            outside.add((i, j))
            todo += [(i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)]
    filled = tuple((i, j) not in outside for j in range(24) for i in range(24))
    return filled, sum(map(sum, grid)) / max(1, sum(filled)), w / h


@functools.cache
def _glyph_shapes():
    """{símbolo: _shape} de GLYPHS; vacío sin la fuente de símbolos (entonces la imagen se pierde, como antes)."""
    if not SYMBOLS_TTF.is_file():
        return {}
    doc, out = pymupdf.open(), {}
    for ch in GLYPHS:
        page = doc.new_page(width=100, height=100)
        page.insert_font(fontname="sym", fontfile=str(SYMBOLS_TTF))
        page.insert_text((14, 76), ch, fontsize=64, fontname="sym")
        shape = _shape(page.get_pixmap(colorspace=pymupdf.csGRAY))
        if shape:
            out[ch] = shape
    return out


def _glyph(page, box):
    """El símbolo que dibuja una imagen diminuta del texto (Witch 1: ♡, ♥, ♪, ◇, ➔, viñetas ■ ◆), o "" si no se
    parece a ninguno."""
    zoom = 48 / max(1, box.height)
    pix = page.get_pixmap(clip=box, matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csGRAY)
    return _classify(pix.width, pix.height, pix.stride, pix.samples)


@functools.lru_cache(maxsize=256)  # el mismo ♡ sale decenas de veces en un tomo: se mira una vez
def _classify(width, height, stride, samples):
    """_glyph de un dibujo ya pasado a gris."""
    shapes = _glyph_shapes()
    found = _shape(type("Pix", (), {"width": width, "height": height, "stride": stride, "samples": samples}))
    if not shapes or not found:
        return ""
    filled, density, ratio = found

    def score(shape):
        other, other_density, other_ratio = shape
        overlap = sum(a and b for a, b in zip(filled, other)) / max(1, sum(a or b for a, b in zip(filled, other)))
        return (overlap - abs(density - other_density)
                - (0.3 if abs(ratio - other_ratio) > 0.4 * max(ratio, other_ratio) else 0))

    best = max(shapes, key=lambda ch: score(shapes[ch]))
    return best if score(shapes[best]) >= 0.55 else ""


def _icon(page, box):
    """<img> de ICON con el dibujo de box sin el papel: lo blanco queda transparente y el color, el mismo sobre
    blanco. Un icono que no se reconoce se ve como en el PDF en vez de perderse."""
    zoom = 48 / max(1, box.height)
    pix = page.get_pixmap(clip=box, matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csRGB, alpha=False)
    rgb, out = pix.samples, bytearray()
    for i in range(0, len(rgb), 3):
        px = rgb[i:i + 3]
        a = 255 - min(px)
        out += bytes(255 - (255 - c) * 255 // a if a else 255 for c in px) + bytes([a])
    png = pymupdf.Pixmap(pymupdf.csRGB, pix.width, pix.height, bytes(out), True).tobytes("png")
    return f'<img class="icono" src="data:image/png;base64,{base64.b64encode(png).decode()}" alt=""/>'


def _split_span(page, span, x):
    """span partido en x, donde un símbolo en imagen va dentro de su texto («find! ♪”»); None si no se puede. Las
    letras salen de rawdict con las mismas opciones que _rows (con recorte, MuPDF añadía una letra de más)."""
    flags = pymupdf.TEXTFLAGS_RAWDICT & ~pymupdf.TEXT_PRESERVE_IMAGES
    chars = next((t["chars"] for block in page.get_text("rawdict", flags=flags)["blocks"]
                  for line in block.get("lines", []) for t in line["spans"]
                  if abs(t["origin"][1] - span["origin"][1]) <= 1 and abs(t["bbox"][0] - span["bbox"][0]) <= 1), [])
    chars = [c for c in chars if (c["bbox"][0] + c["bbox"][2]) / 2 <= span["bbox"][2] + 1]  # ya partido: solo lo suyo
    k = sum((c["bbox"][0] + c["bbox"][2]) / 2 < x for c in chars)
    end = k
    while end and not chars[end - 1]["c"].strip():  # la mitad izquierda acaba en su última letra
        end -= 1
    while k < len(chars) and not chars[k]["c"].strip():  # el hueco de las imágenes: la otra mitad empieza tras él
        k += 1
    if not (end and k < len(chars)):
        return None
    text = "".join(c["c"] for c in chars)
    return ({**span, "text": text[:end], "bbox": (*span["bbox"][:2], chars[end - 1]["bbox"][2], span["bbox"][3])},
            {**span, "text": text[k:], "origin": (chars[k]["origin"][0], span["origin"][1]),
             "bbox": (chars[k]["bbox"][0], *span["bbox"][1:])})


def _inline_glyphs(page, spans, infos=None):
    """Añade a spans los símbolos en imagen de una línea de texto: sin ellos «Margrave! ♡» perdía el ♡. Una imagen
    el doble de ancha que alta lleva dos (Witch 1: «♥♥»); dentro del texto de un span, lo parte.
    infos: page.get_image_info(), que _image_info vuelve a usar."""
    for info in page.get_image_info() if infos is None else infos:
        box = pymupdf.Rect(info["bbox"])
        if not (3 <= box.width <= 40 and 3 <= box.height <= 20):
            continue
        middle = (box.y0 + box.y1) / 2

        def away(t):
            return 0 if t["bbox"][0] <= box.x0 <= t["bbox"][2] else min(abs(box.x0 - t["bbox"][2]),
                                                                         abs(t["bbox"][0] - box.x1))

        near = [t for t in spans if t["bbox"][1] - 2 <= middle <= t["bbox"][3] + 2 and away(t) < 3 * t["size"]]
        if not near:
            continue
        line = min(near, key=away)
        words = " ".join(t["text"] for t in spans if abs(t["origin"][1] - line["origin"][1]) <= 2)
        if re.fullmatch(r"[\d\s.|·–—-]*", words):  # Kage 5: el adorno del número de página no es texto
            continue
        text = _glyph(page, box)
        if not text and box.width >= 1.6 * box.height:  # no es un símbolo ancho (➔): varios seguidos («♥♥»)
            n = round(box.width / box.height)
            text = "".join(_glyph(page, pymupdf.Rect(box.x0 + box.width * j / n, box.y0,
                                                     box.x0 + box.width * (j + 1) / n, box.y1)) for j in range(n))
        # Nageki 1, pág. 9: con Cambria el bbox de la línea sube dos letras sobre su base y abarcaba el adorno-separador
        # de encima; un icono va a la altura de las letras de su línea
        if not text and not line["origin"][1] - 1.2 * line["size"] <= middle <= line["origin"][1] + 0.3 * line["size"]:
            continue
        icon = "" if text else _icon(page, box)
        if line["bbox"][0] + 1 < box.x0 and box.x1 < line["bbox"][2] - 1:
            halves = _split_span(page, line, box.x0)
            if halves:
                spans.remove(line)
                spans += halves
        # Sin negrita ni cursiva: el símbolo no parte la etiqueta de su línea («■ <b>Lorna</b>»)
        spans.append({**line, "text": text, "bbox": tuple(box), "origin": (box.x0, line["origin"][1]), "flags": 0,
                      "font": "glyph", "icon": icon})


def _image_info(page, digests, infos=None):
    """Imágenes dibujadas en la página, con su xref y el bbox en coordenadas de la página girada.
    La xref sale del tamaño en píxeles y los bits por componente, que no obligan a decodificar. Si dos imágenes
    de la página coinciden en eso (tiras de Re Zero 8), de la huella MD5, como get_image_info(xrefs=True):
    decodificarlas todas era un tercio del análisis de Kage 6. digests (xref -> huella) vale para todo el PDF.
    infos: page.get_image_info(), ya pedido al leer el texto de la página."""
    sizes = collections.defaultdict(list)
    for xref, _, width, height, bpc, *_ in page.get_images():
        sizes[(width, height, bpc)].append(xref)
    if all(len(xrefs) == 1 for xrefs in sizes.values()):
        # shortcut: una imagen incrustada en el contenido (sin xref) del mismo tamaño que otra de la página
        # tomaría su xref; con huella saldría 0. No se ha visto en ningún PDF.
        return [dict(info, bbox=tuple(_shown(page, info)),
                     xref=sizes.get((info["width"], info["height"], info["bpc"]), [0])[0])
                for info in (page.get_image_info() if infos is None else infos)]
    by_digest = {}
    for xref, *_ in page.get_images():
        if xref not in digests:
            digests[xref] = pymupdf.Pixmap(page.parent, xref).digest
        by_digest[digests[xref]] = xref
    return [dict(info, bbox=tuple(_shown(page, info)), xref=by_digest.get(info["digest"], 0))
            for info in page.get_image_info(hashes=True)]


def _shown(page, info):
    """bbox de una imagen tal como se ve: get_image_info lo da sin girar y page.rect va girado (Re Zero 8)."""
    return pymupdf.Rect(info["bbox"]) * page.rotation_matrix


def _image_coverage(page, infos):
    area = page.rect
    return sum(abs(pymupdf.Rect(i["bbox"]) & area) for i in infos) / abs(area)


def _images(page, infos):
    """Imágenes incrustadas de la página: [(xref, fracción de la página que cubre)], de mayor a menor."""
    area, found = abs(page.rect), {}
    for info in infos:
        if info["xref"]:
            share = abs(pymupdf.Rect(info["bbox"]) & page.rect) / area
            found[info["xref"]] = max(found.get(info["xref"], 0), share)
    return sorted(found.items(), key=lambda item: -item[1])


def _ornaments(page, rows, infos, before=()):
    """Posición vertical de los adornos que hacen de separador de escena (Kage, Nageki): imágenes
    pequeñas, centradas, con texto debajo y solas en su altura; con texto encima, fuera de los márgenes. before:
    los bbox de las imágenes de la página anterior."""
    width, height = page.rect.width, page.rect.height
    found = []
    for info in infos:
        x0, y0, x1, y1 = info["bbox"]
        below = [r for r in rows if r.y > y1]
        # The World's Strongest Witch 86 y 144, Nageki, Megami, Kage: la escena cambia con la página y el adorno la
        # abre, sin texto encima. No lo es: lo que sigue a un título (decoración del capítulo), la misma imagen en
        # el mismo sitio de la página anterior (cabecera), una imagen ancha (título hecho imagen de Mitsuha, logo
        # de J-Novel: los adornos son de ancho/alto ≤ 1,22) ni otra con una imagen entre ella y el texto
        first = min(below, key=lambda r: r.y) if below else None
        top = (first and not first.heading and not any(r.y < y0 for r in rows) and x1 - x0 <= 1.5 * (y1 - y0)
               and not any(other is not info and y1 - 1 <= other["bbox"][1] < first.y for other in infos)
               and not any(all(abs(a - b) < 1 for a, b in zip(info["bbox"], box)) for box in before))
        above = max((r for r in rows if r.y < y0), key=lambda r: r.y, default=None)
        # Eminence 7: el adorno puede cerrar la página (la escena sigue en la siguiente, pág. 58); la raya justo
        # bajo un título («Afterword», pág. 246) o pegada bajo su línea (el enlace de los créditos de Re Zero 6)
        # es su subrayado
        underline = above and (above.heading or y0 - above.y < 0.5 * above.size)
        # Mitsuha 4, pág. 190: «Ilustrador», título dorado hecho imagen, ancho. Los adornos son grises o negros
        title = x1 - x0 >= 2.5 * (y1 - y0) and info["xref"] and _colorful(page.parent, info["xref"])
        if (x1 - x0 < 0.3 * width and y1 - y0 < 0.1 * height and abs((x0 + x1) / 2 - width / 2) < 0.15 * width
                and not title
                and (top or BAND * height < (y0 + y1) / 2 < (1 - BAND) * height and above and not underline)
                # The World's Strongest Witch: la flecha de «Lv. 2 → Lv. 3» y el ♡ o ♪ al final de una línea corta son
                # imágenes en la línea (una línea base cruza su altura); la línea que empieza justo debajo de un adorno
                # (Kage 5, pág. 99) no cuenta
                and not any(y0 < r.y < y1 + 0.3 * r.size for r in rows)):
            found.append(((y0 + y1) / 2, info))
    return sorted(found, key=lambda f: f[0])  # [(posición vertical, info)], de arriba abajo


def _drawn(page, drawings=None):
    """Dibujos de trazos de la página agrupados en cajas, como las imágenes de _image_info ({"bbox", "xref": 0}):
    Eminence 7 dibuja su separador de escena (dos barras y una raya) sin imagen ni texto. El fondo de página
    no cuenta. drawings: page.get_drawings(), compartido con _frames."""
    drawings = page.get_drawings() if drawings is None else drawings
    if len(drawings) > 300:
        # shortcut: agrupar es cuadrático (2000 trazos, 22 s); una página así es una ilustración vectorial, no
        # un separador. Si un PDF dibuja su separador en una página tan cargada, agrupar con una rejilla
        return []
    boxes = []
    for d in drawings:
        r = pymupdf.Rect(d["rect"]) + (-1, -1, 1, 1)  # una línea recta no tiene alto: sin margen no se toca con nada
        if abs(r) > 0.05 * abs(page.rect):
            continue
        while hit := next((b for b in boxes if b.intersects(r)), None):
            boxes.remove(hit)
            r |= hit
        boxes.append(r)
    return [{"bbox": tuple(b), "xref": 0, "drawn": True} for b in boxes]


def _colorful(doc, xref):
    """¿Imagen de color? Media de saturación de la tinta (lo que no es fondo claro): los adornos-separador
    medidos van de 0 a 9 (negros o grises); el título dorado «Ilustrador» de Mitsuha 4, 183."""
    try:
        pix = _rgb(pymupdf.Pixmap(doc, xref), alpha=False)
    except Exception:
        return False
    if pix.n != 3:  # en gris: sin color
        return False
    pix = pymupdf.Pixmap(pix, 40, 40, None)  # muestra pequeña: basta para el color
    data = pix.samples
    ink = [data[i:i + 3] for i in range(0, len(data), 3) if min(data[i:i + 3]) < 230]
    return bool(ink) and sum(max(p) - min(p) for p in ink) / len(ink) > 60


def _ornament_image(doc, page, info):
    """La imagen de un adorno-separador, por si se quiere el original: la incrustada o, si va dibujado, su dibujo."""
    if info["xref"]:
        return _extract(doc, info["xref"])
    return page.get_pixmap(dpi=200, clip=info["bbox"], alpha=True).tobytes("png") if info.get("drawn") else b""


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


def _with_mask(pix, mask):
    """Aplica una máscara de transparencia. PyMuPDF a veces entrega la imagen con un canal alfa
    opaco y la forma en la máscara aparte: ese alfa se descarta y manda la máscara."""
    if pix.alpha:
        pix = pymupdf.Pixmap(pix, 0)
    return pymupdf.Pixmap(pix, mask)


def _extract(doc, xref):
    """Imagen incrustada tal como está en el PDF, sin el texto que tenga encima. Con transparencia
    (logos), en PNG para conservarla: sin el canal alfa, un logo negro con la forma en la
    transparencia quedaría como un rectángulo negro. Sin transparencia, en JPEG."""
    pix = pymupdf.Pixmap(doc, xref)
    smask = doc.extract_image(xref).get("smask")
    if smask:  # la forma está en la máscara: se aplica siempre, aunque la imagen ya traiga un alfa
        mask = pymupdf.Pixmap(doc, smask)
        if (mask.width, mask.height) == (pix.width, pix.height):
            pix = _with_mask(pix, mask)
    pix = _rgb(pix)
    if pix.alpha:
        return pix.tobytes("png")
    return _jpeg(pix, 85)


def _illustration(images, uses):
    """xref de la ilustración a página completa que hay bajo el texto, o None. images: de _images.
    Una imagen usada en más de 2 páginas es un fondo decorativo."""
    if images and images[0][1] >= 0.5 and uses[images[0][0]] <= 2:
        return images[0][0]
    return None


def _render(page, crop=False):
    """La página como JPEG. Con crop, solo la zona de la ilustración: rara vez llega al borde exacto
    de la página (medido: 0,2 a 2,8 pt) y el blanco del papel se veía como un marco. El recorte entra
    1 pt para no dejar píxeles a medias con el blanco."""
    clip = None
    if crop:
        art = pymupdf.Rect()
        for info in page.get_image_info():
            art |= _shown(page, info) & page.rect
        if abs(art) >= 0.5 * abs(page.rect):
            clip = art + (1, 1, -1, -1)
    return _jpeg(page.get_pixmap(dpi=150, clip=clip), 85)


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


LONG_WORD = re.compile(r"(?<![\w&-])[^\W\d_]{7,}(?![\w-])")  # «&»: no partir entidades como &hellip;


@functools.lru_cache(maxsize=1)
def _hyphenator():
    import pyphen  # patrones españoles de hyph-utf8, los mismos de LibreOffice
    return pyphen.Pyphen(lang="es", left=2, right=2)


def _hyphenate(html_text):
    """Guiones blandos en las palabras largas, fuera de etiquetas y enlaces: Kindle apenas parte en español
    y el texto justificado queda con huecos. Una palabra con guion propio («Subaru-kun») no se toca."""
    parts, link = re.split(r"(<[^>]+>)", html_text), False
    for i, part in enumerate(parts):
        if part.startswith("<"):
            link = part.startswith("<a ") or (link and part != "</a>")
        elif not link:
            parts[i] = LONG_WORD.sub(lambda m: _hyphenator().inserted(m[0], hyphen=SOFT_HYPHEN), part)
    return "".join(parts)


def _replace(html_text, rules):
    """Aplica los reemplazos del usuario (_rules) solo al texto, sin tocar las etiquetas <i>/<b>."""
    parts = re.split(r"(<[^>]+>)", html_text)
    for k in range(0, len(parts), 2):
        for pattern, new, regex in rules:
            if not regex:
                parts[k] = pattern.sub(lambda _: new, parts[k])
                continue
            # La regex ve el texto sin entidades («;» no rompe «&amp;») y lo que sale se escapa:
            # una plantilla «\074script\076» no mete etiquetas en el EPUB
            plain = html.unescape(parts[k])
            if pattern.search(plain):
                parts[k] = html.escape(pattern.sub(new, plain), quote=False)
    return "".join(parts)


def rule_pattern(find):
    """Expresión de una regla: "re:…" es una expresión regular tal cual; si no, la palabra o frase
    completa ("Ana" no cambia "Anabel"), escapada como el texto del EPUB ("Tom & Jerry" está como
    "Tom &amp; Jerry"). Lanza re.error si la expresión regular no es válida."""
    if find.startswith("re:"):
        return re.compile(find[3:])
    return re.compile(rf"(?<!\w){re.escape(html.escape(find, quote=False))}(?!\w)")


def _rules(replacements):
    """[(buscar, reemplazo)] a [(expresión, reemplazo, es_regex)]. Una expresión regular o una plantilla
    no válida («\\2» con un solo grupo) se salta: la ventana ya avisa al escribirla, y así una conversión
    por lotes no se para."""
    rules = []
    for find, new in replacements:
        if not find:
            continue
        try:
            rules.append(_rule(find, new))
        except (re.error, IndexError):
            continue
    return rules


def _rule(find, new):
    """Una regla de _rules. La plantilla de una regex va sin escapar: «\\g<1>» escapado ya no sería un
    grupo. Lanza re.error o IndexError si la expresión o su plantilla no valen."""
    pattern, regex = rule_pattern(find), find.startswith("re:")
    if regex:
        pattern.sub(new, "")  # compila la plantilla aunque no haya coincidencias: avisa de grupos que no hay
    return pattern, new if regex else html.escape(new, quote=False), regex


def count_matches(book, replacements):
    """Cuántas veces aplica cada regla en los párrafos y títulos del libro: [(buscar, veces o error)]."""
    texts = [b.html for b in book.blocks if b.kind in ("p", "heading")]
    counts = []
    for find, new in replacements:
        try:
            pattern, _, regex = _rule(find, new)
        except (re.error, IndexError) as e:
            counts.append((find, f"expresión no válida: {e}"))
            continue
        see = html.unescape if regex else str  # como _replace: la regex ve el texto sin entidades
        counts.append((find, sum(len(pattern.findall(see(part))) for t in texts for part in re.split(r"<[^>]+>", t))))
    return counts


SAFE = re.compile(r"(</?(?:i|b|sup|sc)>|\[Nota: |<img [^>]*>)")  # marcas del editor que un reemplazo no debe romper


def replace_text(book, find, new, word=False, blocks=None):
    """Arreglos para edit_section que cambian find por new en los párrafos (todos o los índices blocks).
    Sin distinguir mayúsculas, pero si lo encontrado empieza en mayúscula el reemplazo también ("Dijó" ->
    "Dijo"). word: solo palabras completas. Los títulos no: su texto es el de la lista."""
    body = re.escape(find)
    pattern = re.compile(rf"(?<!\w){body}(?!\w)" if word else body, re.I)
    swap = (lambda m: new[:1].upper() + new[1:] if m[0][:1].isupper() else new)
    edits = []
    for k in range(len(book.blocks)) if blocks is None else blocks:
        if book.blocks[k].kind != "p":
            continue
        line = _line(book.blocks[k], k)
        fixed = "".join(p if n % 2 else pattern.sub(swap, p) for n, p in enumerate(SAFE.split(line)))
        if fixed != line:
            edits.append((k, k + 1, fixed))
    return edits


TOKEN = re.compile(r"\[(Ilustración|Separador) (\d+)\]")  # marcas del editor de texto
# Imagen añadida en el editor: su archivo (hash del contenido) en la carpeta de ilustraciones del programa. Solo el
# nombre, sin ruta: una revisión ajena no hace abrir otra carpeta ni una ruta de red. «Separador»: un separador
# dibujado que se quitó y vuelve con deshacer (su bloque ya no estaba en el libro)
PICTURE = re.compile(r"\[(Imagen|Separador) ([0-9a-f]{16}\.jpg)\]")
INLINE = re.compile(r"&lt;(/?)(i|b|sup|sc)&gt;")
# Etiquetas en línea de un EPUB de entrada que el editor muestra como texto (faithful): al guardar vuelven a serlo
# Etiquetas de dentro del párrafo que una línea del editor conserva al guardar; otro «<…>» es texto («<Habilidad>»)
RAW_TAG_NAMES = ("ruby", "rb", "rt", "rp", "rtc", "span", "br", "small", "sub", "abbr", "cite", "code", "q", "s", "u",
                 "mark", "big", "tt", "del", "ins", "em", "strong", "img", "wbr", "i", "b", "sup", "kbd", "samp", "var",
                 "dfn", "bdi", "bdo", "time", "data")
RAW_TAG = re.compile(r'&lt;(/?)(' + "|".join(RAW_TAG_NAMES) + r')((?:\s+[\w:.-]+="[^"<>]*")*)\s*(/?)&gt;')
# «<b>» escrito como texto: en la línea del editor va como «&lt;b>»; sin escapar se tomaba por negrita y se perdía.
# Solo delante de un nombre que la línea entiende (en línea, de párrafo o un prefijo: <center>); «<Habilidad>» va tal cual
_LINE_NAMES = sorted(set(RAW_TAG_NAMES) | {"a", "sc", "center", "marco", "derecha", "tabla", "lista", "p", "li",
                                           "div", "blockquote", "dd", "dt", "pre"} | {f"h{n}" for n in range(1, 7)},
                     key=len, reverse=True)
_AHEAD = r"(?=/?(?:" + "|".join(_LINE_NAMES) + r")(?![\w:.-]))"
LITERAL_LT, ESCAPED_LT = re.compile("<" + _AHEAD), re.compile("&lt;" + _AHEAD)
HASH = "&#35;"  # «# » escrito al principio de un párrafo: en su línea, así; sin escapar, el párrafo pasaba a título


def line_unescape(text):
    """HTML del libro -> texto de una línea del editor: html.unescape, salvo un «&lt;b>» de texto, que sigue escapado
    (ESCAPED_LT). shortcut: «&lt;b>» escrito tal cual como texto sale «<b>» (ambiguo; nadie lo escribe)."""
    return html.unescape(ESCAPED_LT.sub("\x00", text)).replace("\x00", "&lt;")
HEADING_TAGS = {f"h{n}" for n in range(1, 7)}
# Etiqueta de apertura de un párrafo al principio de una línea del editor (Block.opening)
OPENING = re.compile(r'<(p|h[1-6]|li|div|blockquote|dd|dt|pre)((?:\s+[\w:.-]+="[^"<>]*")*)\s*>')
_SINGLE_QUOTED = re.compile(r"""(\s[\w:.-]+\s*=\s*)'([^'<>]*)'""")


def double_quoted(markup):
    """Los atributos entre comillas simples (<p class='x'>, válidos en XHTML) entre dobles, como los escribe la app:
    el editor solo entendía las dobles y enseñaba la etiqueta como texto, y write_epub fallaba con ella."""
    if "'" not in markup:
        return markup
    return re.sub(r"<[A-Za-z][^<>]*>", lambda tag: _SINGLE_QUOTED.sub(
        lambda m: f'{m[1]}"{m[2].replace(chr(34), "&quot;")}"', tag[0]), markup)


# Título de capítulo que no se ve (sí en el índice): un capítulo de solo una ilustración con su nombre
HIDDEN_TITLE = '<h1 class="oculto" style="display: none">'
RAW_LINK = re.compile(r'&lt;a((?:\s+[\w:.-]+="[^"<>]*")+)\s*&gt;(.*?)&lt;/a&gt;', re.S)  # el par entero
# nota al pie en el editor de texto; puede llevar corchetes dentro («[Nota: ver [Arco 2].]»)
NOTE_MARK = re.compile(r"\[Nota: ((?:[^\[\]]|\[[^\[\]]*\])+)\]")
# Enlace escrito en el editor, ya escapado: solo direcciones web (un javascript: no sirve en un libro)
LINK_MARK = re.compile(r'&lt;a href="(https?://[^"\s<>]+)"&gt;(.*?)&lt;/a&gt;')
CENTER = "<center>"  # al principio de una línea del editor: párrafo centrado (carta, cartel)
FRAME = "<marco>"  # al principio de una línea del editor: párrafo dentro de un recuadro (ventana de estado)
RIGHT = "<derecha>"  # al principio de una línea del editor: párrafo a la derecha (firma de una carta)
# Estilos de lista del editor, con su nombre de CSS (list-style-type): viñetas y numeradas, como en Word
LIST_STYLES = ("disc", "circle", "square", "decimal", "lower-alpha", "upper-alpha", "lower-roman", "upper-roman")
# alineación de Block -> prefijo de su línea. Un recuadro puede ir centrado o a la derecha; un elemento de lista
# lleva el estilo de su lista ("list-decimal")
# Tipos de recuadro de la cinta («Recuadro ▾»): cada recuadro el suyo, sin escribir CSS
BOX_KINDS = {"juego": "Pantalla de juego", "carta": "Carta o mensaje", "nota": "Nota del traductor",
             "cita": "Cita destacada"}
# Su aspecto en un párrafo suelto (el escritor fiel parchea el párrafo, no lo mete en un <div>)
BOX_INLINE = {"juego": "background-color: #000000; color: #ffffff; padding: 0.4em 0.8em",
              "carta": "border: 1px solid #b9a77f; background-color: #fbf6e9; color: #3a3226; font-style: italic; "
                       "padding: 0.4em 0.8em",
              "nota": "border-left: 4px solid #8a8a8a; background-color: #f2f2f2; color: #333333; font-size: 0.85em; "
                      "padding: 0.3em 0.8em",
              "cita": "font-style: italic; font-size: 1.1em; padding: 0.3em 0.8em"}
TABLE_CELL = re.compile(r"[ \t]*\|[ \t]*")  # « | » entre las celdas de una fila de tabla del editor (conserva vacías)
ALIGN_PREFIX = ({"center": CENTER, "frame": FRAME, "right": RIGHT, "frame-center": "<marco centro>",
                 "frame-right": "<marco derecha>", "table": "<tabla>", "table-head": "<tabla cabecera>"}
                | {f"list-{style}": f"<lista {style}>" for style in LIST_STYLES}
                | {f"frame{'-' + side if side else ''}:{kind}": f"<marco {kind}{' ' + word if word else ''}>"
                   for kind in BOX_KINDS for side, word in (("", ""), ("center", "centro"), ("right", "derecha"))})


def table_row(body, head=False):
    """Fila de tabla del editor («Nivel | 5») en XHTML: una tabla de una fila de ancho fijo, para que las de un mismo
    número de columnas casen unas con otras (el escritor fiel parchea párrafo a párrafo, sin agruparlos)."""
    tag = "th" if head else "td"
    cells, carried = [], ""
    for cell in TABLE_CELL.split(body):
        # una negrita que cruza celdas («<b>A | B</b>», Ctrl+B en la fila entera) se cierra y se reabre en cada una:
        # partida tal cual daba <td><b>A</td><td>B</b></td>, XHTML roto
        cell = carried + cell.strip()
        opened = _unclosed(cell)
        cells.append(f"<{tag}>{cell}{''.join(f'</{name}>' for name, _ in reversed(opened))}</{tag}>")
        carried = "".join(whole for _, whole in opened)
    return f'<table class="tabla"><tr>{"".join(cells)}</tr></table>'


def _unclosed(text):
    """Las etiquetas que text deja abiertas, en orden: [(nombre, etiqueta entera)]. Un cierre de más se ignora."""
    stack = []
    for m in re.finditer(r"<(/?)([A-Za-z][\w:.-]*)[^<>]*?(/?)>", text):
        if m[3] or m[2].lower() in VOID_ELEMENTS:
            continue
        if not m[1]:
            stack.append((m[2], m[0]))
        elif stack and stack[-1][0] == m[2]:
            stack.pop()
    return stack


def link_targets(text, resolve):
    """Enlaces internos del editor (href="lnc:cap:Título") con su archivo: resolve(título) -> href ("#" si no está)."""
    from urllib.parse import unquote
    return re.sub(r'href="lnc:cap:([^"]*)"', lambda m: f'href="{html.escape(resolve(unquote(m[1])) or "#")}"', text)


def box_kind(align):
    """Tipo del recuadro de una alineación («frame-center:carta» -> «carta»); "" si es el de siempre o no es uno."""
    return align.partition(":")[2] if align.startswith("frame") else ""


def partial_path(out_path):
    """Nombre del archivo a medio escribir: write_epub y write_pdf escriben ahí y renombran al acabar; la ventana lo
    borra si se cierra o se cancela antes."""
    return f"{out_path}.tmp"


def split_prefix(line):
    """(prefijo, resto) de una línea de section_text: "# " de un título, el de una alineación o la etiqueta de
    apertura del párrafo (Block.opening). Todo el que lea líneas lo quita aquí."""
    if m := OPENING.match(line):
        return m[0], line[m.end():]
    for prefix in ("# ", *ALIGN_PREFIX.values()):
        if line.startswith(prefix):
            return prefix, line[len(prefix):]
    return "", line
# Versalitas en el libro: <small> y no <span>, que cortaría la nota (<span class="nota">…</span>) que la lleve
SC_OPEN, SC_CLOSE = '<small class="sc">', "</small>"
BULLETS = "■◆●▪•◇□▶►◼"  # viñetas: dentro de un recuadro, las líneas sin ella van sangradas bajo la anterior


def section_text(book, start, end):
    """Texto editable de los bloques start..end-1: un párrafo por línea (con <i>/<b>), "# " delante
    de un título, y las ilustraciones y separadores como marcas "[Ilustración N]" / "[Separador N]"
    (N, el índice del bloque) para poder moverlos o borrarlos."""
    return "\n\n".join(_line(book.blocks[k], k) for k in range(start, end))


def _line(b, k):
    """Línea de section_text del bloque b, que es el número k del libro."""
    if b.kind in ("p", "heading") and b.opening:
        text = NOTE.sub(r"[Nota: \1]", b.html).replace(SC_OPEN, "<sc>").replace(SC_CLOSE, "</sc>")
        return b.opening + line_unescape(text)
    if b.kind == "p":
        prefix = ALIGN_PREFIX.get(b.align, "")
        text = line_unescape(NOTE.sub(r"[Nota: \1]", b.html).replace(SC_OPEN, "<sc>").replace(SC_CLOSE, "</sc>"))
        return prefix + (HASH + text[1:] if not prefix and text.startswith("# ") else text)
    if b.kind == "heading":  # su nota, como en un párrafo: salía como <span class="nota"> y se rehacía al guardar
        return "# " + line_unescape(NOTE.sub(r"[Nota: \1]", b.html).replace(SC_OPEN, "<sc>").replace(SC_CLOSE, "</sc>"))
    if is_rule(b):
        return "<hr/>"
    return f"[{'Ilustración' if b.kind == 'image' else 'Separador'} {k}]"


def is_rule(b):
    """Una raya <hr> (del EPUB o escrita en el código): el elemento de HTML tal cual, nunca un separador de escena."""
    return b.kind == "break" and b.tag == "hr" and not b.image and not b.html


def _balanced(out):
    """Cada etiqueta abierta se cierra, en orden (las vacías, como <br/>, no cuentan)."""
    stack = []
    for close, tag, empty in re.findall(r"<(/?)([A-Za-z][\w:.-]*)[^<>]*?(/?)>", out):
        if empty or tag.lower() in VOID_ELEMENTS:
            continue
        if not close:
            stack.append(tag)
        elif not stack or stack.pop() != tag:
            return False
    return not stack


def _raw_tag(m):
    """Etiqueta de un EPUB de entrada escrita en el editor (furigana, span con clase): vuelve a ser etiqueta."""
    return f"<{m[1]}{m[2]}{m[3]}{'/' if m[4] or m[2] in VOID_ELEMENTS else ''}>"


def _raw_link(m):
    """Enlace escrito en el editor (nota de un EPUB, web): vuelve a ser enlace. Uno javascript: se queda como texto."""
    return m[0] if "javascript:" in m[1].lower() else f"<a{m[1]}>{m[2]}</a>"


def _inline(text):
    """Línea escrita por el usuario a XHTML: escapada, salvo <i> y <b>, que se conservan si están bien
    cerradas; si no, se quitan para no romper el EPUB. "[Nota: …]" vuelve a ser la nota al pie, si
    dentro las etiquetas también cierran (si no, cruzarían el límite de la nota)."""
    out = html.escape(BAD_XML.sub("", text), quote=False)  # un control rompe el XML
    out = "#" + out[len("&amp;#35;"):] if out.startswith("&amp;#35;") else out  # «&#35; »: un «# » de texto (HASH)
    out = INLINE.sub(r"<\1\2>", re.sub("&amp;lt;" + _AHEAD, "\x00", out))  # «&lt;b>»: el texto «<b>», no negrita
    out = RAW_LINK.sub(_raw_link, RAW_TAG.sub(_raw_tag, out))
    out = out if _balanced(out) else TAGS.sub("", out)
    out = LINK_MARK.sub(lambda m: f'<a href="{m[1]}">{m[2]}</a>' if _balanced(m[2]) else m[0], out)
    out = NOTE_MARK.sub(lambda m: f'<span class="nota">{m[1]}</span>' if _balanced(m[1]) else m[0], out)
    return ICON_MARK.sub(r"<\1>", out).replace("<sc>", SC_OPEN).replace("</sc>", SC_CLOSE).replace("\x00", "&lt;")


def edit_section(book, start, end, text, folder=None, exact=False):
    """Cambia los bloques start..end-1 por el texto editado (formato de section_text). Las marcas
    recuperan su ilustración o separador; "# Título" crea un título; una línea de solo símbolos
    ("* * *") crea un separador; "[Imagen nombre]", una ilustración nueva con ese archivo de folder. Ajusta book.candidates y devuelve {índice viejo: índice nuevo} de los
    bloques que siguen en el libro (los párrafos se sustituyen: no están). exact: el texto es de ahora (el editor
    escribe «<center>»); sin él, una revisión vieja: un párrafo centrado sin «<center>» sigue siendo el mismo."""
    old = book.blocks
    page = old[start - 1].page if start else 1
    # Un párrafo o título sin cambios sigue igual (página, recuadro, centrado); lo cambiado o nuevo toma
    # la página del anterior
    # Línea -> sus bloques en orden: una repetida («「────ッ」») toma cada vez el siguiente, no siempre el primero
    # (en un EPUB eso la escribía en el elemento de la otra)
    same = {}
    for k in range(start, end):
        if old[k].kind in ("p", "heading"):
            line = _line(old[k], k).strip()
            for key in dict.fromkeys((line, line if exact else line.removeprefix(CENTER))):  # vieja: sin <center>
                same.setdefault(key, []).append(old[k])
    lines = [line for line in (line.strip() for line in text.splitlines()) if line]
    # Párrafo cambiado en su sitio, uno por uno (errata, traducción): sigue siendo el mismo del PDF y conserva
    # su página y su recuadro. Unir o partir párrafos no cuadra uno a uno y toma la página del anterior.
    origin = {}
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, [_line(old[k], k).strip() for k in range(start, end)],
                                                      lines, autojunk=False).get_opcodes():
        if op == "replace" and i2 - i1 == j2 - j1:
            origin |= {j1 + n: (start + i1 + n, old[start + i1 + n]) for n in range(i2 - i1)
                       if old[start + i1 + n].kind in ("p", "heading")}
    new, kept, renamed_heads = [], {}, {}
    for j, line in enumerate(lines):
        m = TOKEN.fullmatch(line)
        k = int(m.group(2)) if m else -1
        picture = PICTURE.fullmatch(line)
        if picture:  # sin su archivo, descartada: el bloque sigue ahí y los cambios de después cuadran
            path = Path(folder) / picture[2] if folder else None
            kind = "break" if picture[1] == "Separador" else "image"
            new.append(Block(kind, page, image=path.read_bytes()) if path and path.is_file()
                       else Block(kind, page, keep=False))
            continue
        if m and start <= k < end and k not in kept and old[k].kind == ("image" if m.group(1) == "Ilustración" else "break"):
            kept[k] = start + len(new)
            new.append(old[k])
            page = old[k].page
        elif line in same:
            was = same[line].pop(0) if len(same[line]) > 1 else same[line][0]  # el último sirve a las copias de más
            new.append(replace(was))  # copia: la línea puede estar dos veces
            page = was.page
        elif (opened := OPENING.match(line)) and line[opened.end():].strip():
            tag = opened[1].lower()
            new.append(Block("heading" if tag in HEADING_TAGS else "p", page, _inline(line[opened.end():].strip()),
                             tag=tag, opening=opened[0]))
        elif line.startswith("# ") and line[2:].strip():
            new.append(Block("heading", page, _inline(line[2:].strip())))
        elif RULE_LINE.fullmatch(line):  # <hr>: el de antes si queda uno (EPUB: su elemento), si no uno nuevo
            k = next((k for k in range(start, end) if is_rule(old[k]) and k not in kept), None)
            if k is not None:
                kept[k] = start + len(new)
            new.append(old[k] if k is not None else Block("break", page, "", tag="hr"))
        elif SCENE_BREAK.fullmatch(line):
            new.append(Block("break", page, html.escape(line, quote=False)))
        else:
            prefix, rest = split_prefix(line)
            align = next((a for a, p in ALIGN_PREFIX.items() if p == prefix), "")
            new.append(Block("p", page, _inline(rest.strip() if align else line), align=align))
        if j in origin and new[-1].kind in ("p", "heading") and not (m or line in same):
            old_k, was = origin[j]
            page = new[-1].page = was.page
            new[-1].rect = was.rect
            now = new[-1]
            if was.src and was.kind in ("p", "heading"):  # EPUB de entrada: se escribe en el mismo elemento
                now.src, now.orig, now.title = was.src, was.orig, was.title
                now.tag = now.tag or was.tag
            if was.kind == now.kind == "heading":
                now.image = was.image  # el título dibujado (Witch 1) sigue con su nombre corregido o traducido
                renamed_heads[old_k] = start + len(new) - 1  # un título editado sigue siendo capítulo si lo era
            # Traducido sin la marca (revisiones de antes de los recuadros, o la IA la quitó): sigue en su recuadro
            # y con su viñeta. Quitar solo el recuadro deja el mismo texto, y eso no se toca.
            if (was.kind == now.kind == "p" and was.align == "frame" and not now.align
                    and _plain(was) != _plain(now)):
                now.align = "frame"
                bullet = _plain(was)[:1]
                if bullet in BULLETS and _plain(now)[:1] not in BULLETS:
                    now.html = f"{bullet} {now.html}"
    if new and start < end and old[start].shell and not new[0].shell:  # la cabecera sigue con su capítulo
        new[0] = replace(new[0], shell=old[start].shell)
    book.blocks = old[:start] + new + old[end:]
    mapping = _Shift(start, end, len(new) - (end - start), kept, len(old))
    book.candidates = [mapping[k] if k in mapping else renamed_heads[k]
                       for k in book.candidates if k in mapping or k in renamed_heads]
    return mapping


def set_title_html(book, k, text):
    """El título k con el formato escrito en el editor (text: su línea sin «# »). Una lista nueva: el deshacer
    de la ventana guarda la de antes."""
    blocks = list(book.blocks)
    blocks[k] = replace(blocks[k], html=_inline(text))
    book.blocks = blocks


class _Shift(collections.abc.Mapping):
    """{índice viejo: nuevo} de edit_section, calculado al pedirlo: hecho entero, «Todos» de la búsqueda (920
    párrafos de Eminence 7) llenaba 920 diccionarios de 8000 bloques y tardaba 0,6 s."""

    def __init__(self, start, end, delta, kept, size):
        self.start, self.end, self.delta, self.kept, self.size = start, end, delta, kept, size

    def __getitem__(self, k):
        if 0 <= k < self.start:
            return k
        if self.end <= k < self.size:
            return k + self.delta
        return self.kept[k]

    def __iter__(self):
        yield from range(self.start)
        yield from self.kept
        yield from range(self.end, self.size)

    def __len__(self):
        return self.start + len(self.kept) + self.size - self.end

    def __repr__(self):
        return repr(dict(self))


HONORIFICS = {"san", "sama", "kun", "chan", "dono", "sensei", "senpai", "sempai", "nee", "nii", "onee", "onii",
              "neesan", "niisan", "oneesan", "oniisan", "ue"}


def _fold(text):
    """Clave de un nombre sin tildes, mayúsculas, guiones ni espacios: "Tiño-Sama" -> "tinosama"."""
    plain = "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))
    return re.sub(r"[\s\-]", "", plain.lower())


@_memo  # por párrafo: el informe con glosario lo pide tras cada edición, y el libro entero tardaba 0,3 s
def _block_names(block_html):
    """_name_forms de un párrafo."""
    text = html.unescape(TAGS.sub("", block_html))
    tokens = re.findall(r"[^\W\d_]+(?:-[^\W\d_]+)*", text)
    common = frozenset(_fold(t) for t in tokens if t[:1].islower())
    proper = frozenset(_fold(re.split(r"[- ]", m.group(1))[0])
                       for m in re.finditer(r"(?<=[\w,;]) ([^\W\d_][\w-]*)", text) if m.group(1)[:1].isupper())
    forms = collections.Counter(t for t in tokens if t[:1].isupper() and not (len(t) > 1 and t.isupper()))
    forms.update(f"{a} {b}" for a, b in zip(tokens, tokens[1:]) if a[:1].isupper() and b.lower() in HONORIFICS)
    return forms, common, proper


def _name_forms(book):
    """(formas con mayúscula y sus veces, claves _fold de las palabras que salen en minúscula, claves de las que
    van con mayúscula a mitad de frase, como los nombres propios)."""
    forms, common, proper = collections.Counter(), set(), set()
    for b in book.blocks:
        if b.kind in ("p", "heading"):
            f, c, p = _block_names(b.html)
            forms.update(f)
            common |= c
            proper |= p
    return forms, common, proper


def proper_names(book):
    """Los nombres propios del libro y sus veces: {forma: veces}. Palabras con mayúscula que nunca salen en
    minúscula y que van con mayúscula a mitad de frase; sin las formas con el honorífico aparte."""
    forms, common, proper = _name_forms(book)
    return {f: n for f, n in forms.items() if " " not in f and len(_fold(f)) >= 3 and _fold(f) not in common
            and _fold(f.split("-")[0]) in proper}


def _one_edit(a, b):
    """a y b se diferencian en una letra: cambiada, de más o de menos."""
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    a, b = sorted((a, b), key=len)
    return len(b) - len(a) == 1 and any(b[:i] + b[i + 1:] == a for i in range(len(b)))


def glossary_fixes(book, glossary):
    """{forma del libro: término del glosario} de los nombres que no están en el glosario pero son uno de sus
    términos con otras tildes o guiones, o con una letra distinta si el término tiene 5 o más ("Emilía",
    "Reinhart"). Con menos, una letra separa nombres distintos ("Rem" / "Ram")."""
    terms = {_fold(t): t for t in glossary}
    known = set(glossary)
    fixes = {}
    for form in proper_names(book):
        key = _fold(form)
        term = terms.get(key) or next((t for k, t in terms.items() if len(k) >= 5 and _one_edit(key, k)), None)
        if term and form not in known:
            fixes[form] = term
    return fixes


def name_variants(book):
    """Nombres escritos de varias formas ("Greg-sama" / "Greg sama", "Tino" / "Tiño"):
    [[forma más usada, otras…]], los más frecuentes primero. Solo palabras con mayúscula que nunca
    salen en minúscula ("Él" / "El", "Tú" / "Tu") y que alguna vez van con mayúscula en mitad de una
    frase, como los nombres propios ("Utilizó" / "Utilizo" al empezar frase, "Ja-ja" / "Jaja", no)."""
    forms, common, proper = _name_forms(book)
    groups = collections.defaultdict(dict)
    for form, n in forms.items():
        key = _fold(form)
        if len(key) >= 3 and key not in common:
            groups[key][form] = n
    found = [sorted(g, key=lambda f: -g[f]) for g in groups.values()
             if len(g) > 1 and any(_fold(re.split(r"[- ]", f)[0]) in proper for f in g)]
    return sorted(found, key=lambda g: -sum(forms[f] for f in g))


# Honorífico tras un nombre: «Subaru-kun», «Subaru kun»
HONORIFIC = re.compile(r"(?<![\w-])([^\W\d_]+)(-| )((?i:" + "|".join(sorted(HONORIFICS, key=len, reverse=True))
                       + r"))(?![\w-])")
SOLE_WORD = re.compile(r"(?<![\w-])[^\W\d_]+(?![\w-])")
HONORIFIC_ENDS = tuple(HONORIFICS)  # solo una palabra que acaba en honorífico puede ser una forma junta


@_memo
def _honorific_key(form):
    """Clave de un honorífico: «Subaru-kun», «Subaru kun» y «Subarukun» son el mismo; «sempai» es «senpai»."""
    return _fold(form).replace("sempai", "senpai")


@_memo  # el informe lo pide para todo el libro tras cada edición
def _honorific_forms(text):
    """(formas con guion o espacio, palabras que acaban en honorífico) de un párrafo."""
    compounds = tuple(m[0] for m in HONORIFIC.finditer(text) if m[2] == "-"
                      or (m[3].islower() and (m[1][:1].isupper() or m[1].lower() in HONORIFICS)))
    return compounds, tuple(w for w in SOLE_WORD.findall(text) if w.lower().endswith(HONORIFIC_ENDS))


def honorific_fixes(texts):
    """Honoríficos escritos de varias formas en el libro: {forma en minúsculas: (forma elegida, sus veces, veces
    de esta)}, solo de las que no son la elegida: la más usada, o la de guion si la otra no le dobla. Con espacio solo cuentan en minúscula («San Pedro» no es uno). Juntas
    («Subarukun») solo si la separada también sale: «Hassan» no es «Has-san»."""
    forms = collections.Counter()
    for text in texts:
        forms.update(_honorific_forms(text)[0])
    keys = {_honorific_key(f) for f in forms} | {"senpai"}
    for text in texts:
        forms.update(w for w in _honorific_forms(text)[1] if _honorific_key(w) in keys)
    groups = collections.defaultdict(collections.Counter)
    for form, n in forms.items():
        groups[_honorific_key(form)][form] += n
    fixes = {}
    for group in groups.values():
        same = collections.Counter()  # «Senpai» al empezar frase y «senpai» son la misma forma
        for form, n in group.items():
            same[form.lower()] += n
        if len(same) > 1:
            top = same.most_common(1)[0][0]
            # Con guion es lo habitual en las traducciones: gana si la más usada no le dobla («sama» 2, «-sama» 1)
            hyphen = max((low for low in same if "-" in low), key=same.__getitem__, default=None)
            if hyphen and same[top] <= 2 * same[hyphen]:
                top = hyphen
            best = max((f for f in group if f.lower() == top), key=group.__getitem__)
            fixes.update({low: (best, same[top], n) for low, n in same.items() if low != top})
    return fixes


SPELL_DIR = ROOT / "dict"  # Hunspell es_ES de LibreOffice (RLA-ES); en el .exe, junto a los módulos


@functools.lru_cache(maxsize=1)
def _hunspell():
    from spylls.hunspell import Dictionary  # tarda unos 4 s: solo cuando se pide la ortografía
    return Dictionary.from_files(str(SPELL_DIR / "es_ES"))


def spell_words(text):
    """Palabras de un texto, como las cuenta la ortografía."""
    return re.findall(r"[^\W\d_]+", unicodedata.normalize("NFC", text))


def spell_skip(known=()):
    """Lo que la ortografía no revisa: el diccionario de la serie (known) y los honoríficos."""
    return {w.lower() for w in known} | HONORIFICS


def spell_candidate(word, skip, caps=False):
    """¿Se revisa la palabra? Solo en minúscula (con caps, también en mayúscula: con ella suelen ser nombres) y de 3
    letras o más, fuera de skip (spell_skip) y sin onomatopeyas ("aaah")."""
    return ((word[:1].islower() or caps) and len(word) >= 3 and word not in skip
            and not re.search(r"(.)\1\1", word))


def spell_suggestions(word, good=(), limit=4):
    """Sugerencias para una palabra que no está, como en «Ortografía…»: primero la que solo cambia en tildes,
    luego las palabras correctas parecidas de good (las del libro). Las de Hunspell tardaban de 1 a más de 15 s
    por palabra: el clic derecho se quedaba en «Buscando sugerencias…»."""
    spell = _hunspell()
    accents = [v for v in _accents(word) if v != word and spell.lookup(v)]
    near = difflib.get_close_matches(word, [g for g in good if abs(len(g) - len(word)) <= 2], limit, 0.75)
    return list(dict.fromkeys(accents + near))[:limit]


DIALOG_START = ("—", "–", "-", "«", "“", '"', "'", "‘")  # un párrafo de diálogo empieza por raya o comillas


def text_stats(texts):
    """Cifras de unos párrafos: palabras, párrafos, minutos de lectura (230 por minuto, como
    reading_minutes) y el porcentaje de palabras en párrafos de diálogo."""
    texts = [t.strip() for t in texts if t.strip()]
    counts = [word_count(t) for t in texts]
    words = sum(counts)
    dialog = sum(n for t, n in zip(texts, counts) if t.startswith(DIALOG_START))
    return {"words": words, "paragraphs": len(texts), "minutes": max(1, round(words / 230)) if words else 0,
            "dialog": round(100 * dialog / words) if words else 0}


def unknown_words(texts, known=(), caps=False, progress=None):
    """Palabras de texts que no están en el diccionario: [(palabra, veces, [sugerencias])], las más repetidas
    primero. Solo en minúscula y de 3 letras o más: con mayúscula suelen ser nombres. No cuentan known (el
    diccionario de la serie), los honoríficos ni las onomatopeyas ("aaah"). Se sugieren palabras correctas
    del propio libro, primero la que solo cambia en tildes: las de Hunspell tardan ~1 s cada una. caps: también
    las que empiezan en mayúscula (Opciones → Ortografía)."""
    if progress:
        progress(2, 100)
    words = collections.Counter(w for t in texts for w in spell_words(t))
    skip = spell_skip(known)
    spell, good, bad = _hunspell(), [], []
    candidates = [w for w in words if spell_candidate(w, skip, caps)]
    if progress:
        progress(15, 100)
    total_c = max(1, len(candidates))
    step_c = max(1, total_c // 50)
    for i, w in enumerate(candidates, 1):
        (good if spell.lookup(w) else bad).append(w)
        if progress and (i % step_c == 0 or i == total_c):
            progress(15 + i * 50 // total_c, 100)
    folded = {_fold(w): w for w in sorted(good, key=lambda w: words[w])}  # la más usada gana
    found = []
    total_b = max(1, len(bad))
    step_b = max(1, total_b // 35)
    for i, w in enumerate(bad, 1):
        accents = [v for v in _accents(w) if v != w and spell.lookup(v)]
        near = difflib.get_close_matches(w, [g for g in good if abs(len(g) - len(w)) <= 2], 4, 0.75)
        same = [folded[_fold(w)]] if _fold(w) in folded else []
        found.append((w, words[w], list(dict.fromkeys(accents + same + near))[:4]))
        if progress and (i % step_b == 0 or i == total_b):
            progress(65 + i * 35 // total_b, 100)
    if progress:
        progress(100, 100)
    return sorted(found, key=lambda f: (-f[1], f[0]))


def _accents(word):
    """La palabra sin tildes y con una tilde en cada vocal ("dijó" -> "dijo", "tambien" -> "también"): la
    errata más común, y pocas consultas al diccionario. La ñ y la ü se conservan."""
    bare = unicodedata.normalize("NFC", unicodedata.normalize("NFD", word).replace("́", ""))
    marks = {"a": "á", "e": "é", "i": "í", "o": "ó", "u": "ú"}
    return [bare] + [bare[:n] + marks[c] + bare[n + 1:] for n, c in enumerate(bare) if c in marks]


def body_words(book):
    """Cómo escribe el libro cada palabra: (veces en minúscula, veces con mayúscula en mitad de una
    frase), para saber cuáles son nombres propios."""
    text = " ".join(html.unescape(TAGS.sub("", b.html)) for b in book.blocks if b.kind == "p")
    lower = collections.Counter(w for w in re.findall(r"[^\W\d_]+", text) if w.islower())
    proper = collections.Counter(m.group(1).lower() for m in re.finditer(r"(?<=[\w,;] )([^\W\d_]+)", text)
                                 if m.group(1)[:1].isupper())
    return lower, proper


def spanish_case(title, words):
    """Título con las mayúsculas del español: solo la primera palabra (y la que sigue a ":" o a un
    punto, cierre de exclamación o interrogación) y los nombres propios. words: body_words; es nombre
    la palabra que el libro escribe con mayúscula en mitad de frase más veces que en minúscula."""
    lower, proper = words
    all_caps = title.isupper()
    parts = re.split(r"([^\W\d_]+)", title)  # las palabras quedan en las posiciones impares
    capital = True
    for k, part in enumerate(parts):
        if k % 2 == 0:
            if re.search(r"[.:!?]", part):
                capital = True
            continue
        low = part.lower()
        if capital:
            parts[k] = low[:1].upper() + low[1:] if all_caps else part[:1].upper() + part[1:]
        elif proper[low] > lower[low]:
            parts[k] = low[:1].upper() + low[1:] if all_caps else part
        elif all_caps or part[1:] == low[1:]:  # "Al" -> "al"; una sigla ("NPC") en un título normal, no
            parts[k] = low
        capital = False
    return "".join(parts)


# palabras completas: «discordia» o «twitteros» no son publicidad del grupo
LINKS = re.compile(r"https?://|www\.|\b(?:facebook|twitter|discord|patreon|ko-fi|paypal|instagram|tiktok|wixsite"
                   r"|blogspot)s?\b|(?<![\w.@])@[^\W\d_]\w{2,}", re.I)  # «Patreons» (Nageki 1) sí; «@Dierch» sí, un correo no


def link_sections(book):
    """Títulos cuya sección es publicidad del grupo (redes, Patreon, enlaces): corta, de menos de 2000
    letras, y con algún enlace. La sección llega hasta donde la quitaría write_epub. En los
    preliminares cuenta también la página: en una página de créditos con enlaces (Re Zero) se quitan
    todos sus títulos, no solo el último. Un EPUB de entrada sale como es: nada que proponer."""
    if book.origin:
        return []
    heads = [k for k, b in enumerate(book.blocks) if b.kind == "heading"]
    first = book.blocks[book.candidates[0]].page if book.candidates else 0
    linked = {b.page for b in book.blocks if b.page < first and b.kind in ("p", "heading") and LINKS.search(b.html)}
    found = [k for k in heads if book.blocks[k].page in linked]
    for k in heads:
        chapter = k in book.candidates
        end = next((j for j in heads if j > k and (j in book.candidates or not chapter)), len(book.blocks))
        text = " ".join(TAGS.sub("", b.html) for b in book.blocks[k:end] if b.kind in ("p", "heading"))
        if len(text) < 2000 and LINKS.search(text) and k not in found:
            found.append(k)
    # Un título sin nada debajo justo antes de la publicidad («¡Gracias por Leer!», Mitsuha 6) va con ella
    for at in range(len(heads) - 2, -1, -1):
        k, nxt = heads[at], heads[at + 1]
        if nxt in found and k not in found and all(b.kind == "heading" for b in book.blocks[k:nxt]):
            found.append(k)
    # Y lo que la sigue sin texto hasta el final del libro («Ilustraciones por RicMo90» y el logo, Easygoing 3)
    if found:
        last = max(found)
        if all(b.kind != "p" for b in book.blocks[last:]):
            found += [k for k in heads if k > last]
    return sorted(found)


def _join(a, b):
    """Une dos líneas de un párrafo; una palabra partida con guion se junta aunque haya etiquetas.
    Un honorífico tras el guion ("Gilbert-" / "kun") no es una palabra partida: conserva el guion."""
    if re.search(r"\w-$", TAGS.sub("", a)) and TAGS.sub("", b)[:1].islower():
        if re.search(r"(?:^|\s)-[^\s-][^-]*\w-$", TAGS.sub("", a)):  # cierra un inciso: «-dijo Subaru-»
            return f"{a} {b}"
        if re.match(r"[^\W\d_]*", TAGS.sub("", b)).group().lower() in HONORIFICS:
            return a + b
        i = a.rindex("-")  # el guion final; detrás solo puede haber etiquetas de cierre
        return a[:i] + a[i + 1:] + b
    return f"{a} {b}"


SUBPART = re.compile(r"(parte|part|secci[oó]n|section)\s+[\w.]+", re.I)
BARE_PART = re.compile(r"\d{1,2}")  # Re Zero 4 y 5: «2» solo, en negrita, marca el apartado como «Parte 2»


def is_subpart(title):
    """¿Apartado sin nombre de un capítulo? «Parte 2», «Sección 3» o el número solo de Re Zero 4."""
    title = title.strip()
    return bool(SUBPART.fullmatch(title) or BARE_PART.fullmatch(title))
CREDIT = re.compile(r"(autor|author|escrito por|historia|traducci[oó]n|traductor(?:es)?|translation|ilustraci[oó]n(?:es)?"
                    r"|ilustrador(?:a|es)?|illustrations?|correcci[oó]n|corrector(?:a|es)?|edici[oó]n|editor(?:a|es)?)"
                    r"([^:]{0,40}):\s*(.+)", re.I)


def _credits(blocks):
    """Autor y traductor desde la página de créditos de los preliminares ("Autor: Tappei Nagatsuki",
    "Traducción al español: …"). Una línea que acaba en guion sigue en la siguiente. La traducción a
    otro idioma ("Traducción al inglés") no cuenta: es la de la edición de la que se tradujo."""
    lines, found = [], {}
    for b in blocks:
        if b.kind == "p":
            text = html.unescape(TAGS.sub("", b.html)).strip()
            if lines and re.search(r"[-–]$", lines[-1]):
                lines[-1] += " " + text
            else:
                lines.append(text)
    for line in lines:
        m = CREDIT.match(line)
        if not m:
            continue
        what, detail, value = m.group(1).lower(), m.group(2).lower(), m.group(3).strip(" -–")
        if what.startswith(("autor", "author", "escrito", "historia")):
            found.setdefault("author", value)
        elif what.startswith(("ilustr", "illustr")):
            found.setdefault("illustrator", value)
        elif what.startswith("correc"):
            found.setdefault("proofreader", value)
        elif what.startswith(("edici", "editor")):  # "Edición de las ilustraciones en español: …"
            found.setdefault("editor", value)
        elif not re.search(r"ingl[eé]s|japon[eé]s|english|japanese", detail) or "español" in detail:
            found.setdefault("translator", value)
    return found


def counted(n, one, many=None):
    """«1 capítulo», «3 capítulos»: el número con su palabra (many si el plural no es one + "s")."""
    return f"{n} {one if n == 1 else (many or one + 's')}"


@_memo  # el informe de calidad lo pide por párrafo tras cada edición
def _letters(text):
    return sum(map(str.isalpha, text))


def _plain(block):
    return _unhtml(block.html)


@_memo  # tras una edición casi todos los párrafos siguen igual
def _unhtml(text):
    if "icono" in text:  # «así ♡ y» sin el icono es «así y», no «así  y»
        text = ICON_TAG.sub("", text.replace(' <img class="icono"', '<img class="icono"'))
    return html.unescape(TAGS.sub("", text))


NUMBER_WORDS = ("cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciséis"
                " diecisiete dieciocho diecinueve veinte veintiuno veintidós veintitrés veinticuatro veinticinco"
                " veintiséis veintisiete veintiocho veintinueve treinta").split()
LABEL_FIX = {"capitulo": "Capítulo", "prologo": "Prólogo", "epilogo": "Epílogo"}  # sin tilde -> con tilde
ROMAN = re.compile(r"(?=[IVXLC])(C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})")


def _roman(text):
    """Valor de un número romano ("XIV" -> 14) o None."""
    m = ROMAN.fullmatch(text.upper())
    if not m or text != text.upper():
        return None
    values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}
    total = 0
    for a, b in zip(text, text[1:] + " "):
        total += -values[a] if values.get(b, 0) > values[a] else values[a]
    return total


def numbered(title):
    """Numeración uniforme: "Capítulo Uno" / "Capítulo IV" / "Capitulo 3" -> "Capítulo 1" / "Capítulo 4" /
    "Capítulo 3". También pone la tilde que falte en Capítulo, Prólogo y Epílogo."""
    m = re.match(r"(cap[ií]tulo|chapter|parte|part|volumen|libro|pr[oó]logo|ep[ií]logo)\b(\s+)?([^\W_]+)?", title, re.I)
    if not m:
        return title
    word = m.group(1)
    fixed = LABEL_FIX.get(_fold(word), word)
    fixed = fixed if word[:1].isupper() or word.isupper() else fixed.lower()
    if word.isupper() and len(word) > 1:
        fixed = fixed.upper()
    number = m.group(3)
    if number and m.group(2):
        value = NUMBER_WORDS.index(number.lower()) if number.lower() in NUMBER_WORDS else _roman(number)
        if value is not None:
            return f"{fixed} {value}{title[m.end():]}"
    return fixed + title[len(word):]


CJK_CHARS = "⺀-鿿豈-﫿＀-￯"  # chino y japonés (kana, kanji, signos de ancho completo)
CJK = re.compile(f"[{CJK_CHARS}]")


def word_count(text):
    """Palabras de text. El japonés no lleva espacios (un párrafo era una palabra y un capítulo, «1 min»): se lee
    a unas 500 letras por minuto, así que cada 2,2 letras cuentan como una de las 230 palabras por minuto."""
    letters = len(CJK.findall(text))
    if not letters:
        return len(text.split())
    return len(CJK.sub(" ", text).split()) + round(letters / 2.2)


def reading_minutes(blocks):
    """Minutos de lectura de unos bloques, a 230 palabras por minuto."""
    words = sum(word_count(_plain(b)) for b in blocks if b.kind in ("p", "heading"))
    return max(1, round(words / 230)) if words else 0


def move_section(book, start, end, dest):
    """Mueve los bloques start..end-1 para que empiecen donde estaba el bloque dest (dest fuera del
    tramo; len(blocks) los lleva al final). Ajusta book.candidates y devuelve {índice viejo: nuevo}."""
    order = list(range(len(book.blocks)))
    moved = order[start:end]
    rest = order[:start] + order[end:]
    at = rest.index(dest) if dest < len(order) else len(rest)
    order = rest[:at] + moved + rest[at:]
    mapping = {old: new for new, old in enumerate(order)}
    book.blocks = [book.blocks[k] for k in order]
    book.candidates = sorted(mapping[k] for k in book.candidates)
    return mapping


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


LEVELS = ("Grave", "Revisar", "Menor")  # gravedad de un aviso del informe de calidad, de más a menos
MOJIBAKE = re.compile(r"Ã[\x80-\xbf]|Â[\xa0-\xbf]|â€")  # UTF-8 leído como Windows-1252: "canciÃ³n"
ENGLISH = set("the and you is are was were of to that it its this what with for on in at be have has had "
              "not but my your his her he she they we i i'm don't it's can will would there their about "
              "from as an".split())  # palabras vacías: en un texto inglés son una de cada tres o más
SPANISH = set("el la los las de que y en un una es por con se lo su para al del me te le mi tu".split())


@dataclass
class Issue:
    """Un aviso del informe de calidad, con lo que hace falta para entenderlo y arreglarlo."""
    kind: str                # tipo de aviso ("lower", "number"…): "Arreglar todos" junta los del mismo tipo
    block: int | None        # índice del bloque, o None si es texto que no llegó al libro
    page: int
    level: str               # uno de LEVELS
    title: str               # qué pasa, en una línea
    problem: str             # por qué es sospechoso
    solution: str            # qué hacer
    before: str = ""         # vista previa del texto ahora
    after: str = ""          # y con el arreglo ("" si el arreglo quita el párrafo)
    edit: tuple | None = None  # arreglo automático: (inicio, fin, texto) para edit_section
    text: str = ""           # texto que buscar en las vistas previas
    span: tuple | None = None  # (inicio, fin) del problema en el párrafo como lo muestra el editor (_issue_span)


def _cut(text, n=160, tail=False):
    """El principio (o el final) de un texto largo, para la vista previa."""
    if len(text) <= n:
        return text
    return "…" + text[-n:].lstrip() if tail else text[:n].rstrip() + "…"


def _around(text, start, end, n=70):
    """El texto alrededor de start..end, para la vista previa."""
    a, b = max(0, start - n), min(len(text), end + n)
    return ("…" if a else "") + text[a:b] + ("…" if b < len(text) else "")


def _remojibake(text):
    """Deshace "canciÃ³n" -> "canción", o None si no se puede sin perder nada."""
    try:
        return text.encode("cp1252").decode("utf-8")
    except UnicodeError:
        return None


# Una oración que acaba en ? o !, desde el corte anterior. Los puntos suspensivos, la raya y el cierre de
# comillas no cortan: «¿El grupo que... los fundó?», «¿Conoces este país —el reino— ahora?» (Re Zero 2,
# Nageki 1), «¿Desde cuándo el concepto de «hacer trampa» se aplica?» (Maryoku)
SENTENCE = re.compile(r"((?:\.{2,}+|[^.!?])*?)([?!]+)")  # posesivo: «Pensé....» largo no se cuelga
LEAD = re.compile(r"(?:\s|[«»“”\"'(—–-]|</?(?:i|b|sup)>|<small class=\"sc\">|</small>)*")   # lo que va antes de la primera palabra
DOUBLED = re.compile(r"\b(de|la|el|que|en|y|los|las|un|una|por|con|se|lo) \1\b", re.I)


# Tratamientos en inglés delante de un nombre («Mr. Smith»): en español van traducidos
ENGLISH_TITLE = re.compile(r"\b(Mrs|Mr|Ms|Miss)\.?(?= [A-ZÁÉÍÓÚÑ])")
ENGLISH_TITLES = {"mrs": "Sra.", "mr": "Sr.", "ms": "Srta.", "miss": "Srta."}
# Tratamientos que van delante de un nombre: su punto nunca acaba la frase («¡Lo siento, Sr. Drago!»). «etc.» no:
# suele cerrar una
TITLE_DOT = re.compile(r"\b(Srta|Sra|Sr|Dra|Dr|Uds|Ud|Vd|Prof|Lic|Ing|Mrs|Mr|Ms|St)\.", re.I)
HELD_DOT = ""  # el punto de un tratamiento mientras se buscan las frases (uso privado: no sale en un libro)


def _opening_marks(line):
    """Pone ¿ o ¡ al principio de las oraciones que solo llevan el signo de cierre ("Qué haces?")."""
    if "?" not in line and "!" not in line:  # sin signos, nada que recorrer
        return line
    held = TITLE_DOT.sub(r"\1" + HELD_DOT, line)

    def fix(m):
        body, close = m[1], m[2]
        lead = LEAD.match(body).end()
        # Tras «?, me pregunto» la oración sigue: no empieza otra
        if "¿" in body or "¡" in body or not any(c.isalpha() for c in body) or body[lead:lead + 1] in ",;:":
            return m[0]
        return body[:lead] + ("¿" if close[0] == "?" else "¡") + body[lead:] + close
    return SENTENCE.sub(fix, held).replace(HELD_DOT, ".")


# "(N.T.: …)", "[NdT: …]", "(Nota del traductor: …)" dentro del párrafo; sin paréntesis dentro de la nota
INLINE_NOTE = re.compile(r"\s*[(\[]\s*(?:N\.\s?T\.?|N/T|NdT|T/N|Nota del? traductor)\s*[:.\-–—]?\s*([^()\[\]]+?)\s*[)\]]",
                         re.I)

def _subs(*rules):
    """Arreglo de una línea que aplica varias sustituciones seguidas: una función o (patrón, cambio[, pistas]).
    Con pistas (textos), el patrón solo se prueba si la línea tiene alguna: mucho más rápido que el patrón."""
    rules = [r if callable(r) else (functools.partial(re.compile(r[0]).sub, r[1]), r[2] if len(r) > 2 else ())
             for r in rules]

    def fix(s):
        for rule in rules:
            if callable(rule):
                s = rule(s)
            elif not rule[1] or any(h in s for h in rule[1]):
                s = rule[0](s)
        return s
    return fix


def _table(table, names=()):
    """Arreglo de las palabras de table {mal: bien}, con su mayúscula inicial. Las de names, que también son
    nombres propios ("Ivan", "Dragon"), solo en minúscula."""
    keys = list(table) + [k.capitalize() for k in table if k not in names]
    pattern = re.compile(r"\b(?:" + "|".join(sorted(keys, key=len, reverse=True)) + r")\b")

    def repl(m):
        # En mayúscula a media frase es un nombre o un título («The Legend of the Heroes»); con guion, una risa
        # o un sonido («Ahi-ha»)
        if (m[0][0].isupper() and m.string[:m.start()].rstrip()[-1:].isalpha()
                or m.string[m.end():m.end() + 1] == "-"):  # «A-Asi», tartamudeo, sí
            return m[0]
        return _case(table[m[0].lower()], m[0])

    def fix(s):
        # Mirar antes si sale alguna: recorrer cientos de alternativas en cada párrafo es lo lento
        if table.keys().isdisjoint(_words(s)):
            return s
        return pattern.sub(repl, s)
    return fix


@functools.lru_cache(maxsize=4)
def _words(s):
    """Las palabras de una línea, en minúscula; las miran varias reglas seguidas."""
    return frozenset(re.findall(r"[^\W\d_]+", s.lower()))


def _after(words, new, n=1):
    """Cambio por new de lo encontrado si lo preceden una de words (sus n palabras de antes, en minúscula).
    El patrón empieza por su palabra rara («echo», «ves»): una alternativa larga al principio, en cada
    posición de cada párrafo, hacía el informe tres veces más lento."""
    tail = re.compile(r"[^\W\d_]+" + r" [^\W\d_]+" * (n - 1) + "$")

    def repl(m):
        w = tail.search(m.string, max(0, m.start() - 40), m.start())
        return new if w and w[0].lower() in words else m[0]
    return repl


def _ion(m):
    """«informacion» -> «información»: solo palabras en minúscula ("Fusion", nombre, no) y sin "ss"
    ("mission", inglés, no)."""
    w = re.search(r"[^\W\d_]+$", m.string[max(0, m.start() - 30):m.start()])
    return "ión" if w and w[0].islower() and w[0][-1] in "cs" and w[0][-2:] != "ss" else m[0]


def _case(new, old):
    """new con la mayúscula inicial de old: ("tú", "Tu") -> "Tú"."""
    return new.capitalize() if old[:1].isupper() else new


BARE = str.maketrans("áéíóú", "aeiou")
# Palabras que sin tilde no existen («mas» y «aun», sí: «mas no», «aun así» están bien); de erratas reales
# de las traducciones de la carpeta de muestras
ACCENTS = {w.translate(BARE): w for w in (
    "también después aquí ahí allí allá acá así además quizás jamás detrás atrás todavía adiós demás ningún "
    "algún según común razón corazón ojalá país día días mío mía míos mías tío tía oír reír sonreír héroe "
    "héroes café fácil difícil útil inútil débil rápido rápida rápidos rápidas rápidamente último última "
    "últimos últimas últimamente único única únicos únicas únicamente prácticamente básicamente mágico mágica "
    "mágicos mágicas técnica técnicas música próximo próxima máximo máxima mínimo mínima lágrima lágrimas "
    "jóvenes imágenes dragón jardín están éramos íbamos estábamos").split()}
ACCENTS |= {"fué": "fue", "dió": "dio", "vió": "vio", "fuí": "fui", "tí": "ti", "ví": "vi"}
# Imperfecto y condicional: "tenia" -> "tenía". Solo raíces cuyo "-ia" sin tilde no es otra palabra ("sabia",
# "hacia", "seria" y "venia", sí)
ACCENTS |= {stem + end: stem + "í" + end[1:] for end in ("ia", "ias", "ian", "iamos") for stem in (
    "hab ten pod quer dec viv parec conoc cre le ve com deb segu sent ped sal exist sonre ment tem corr entend "
    "perd dorm ofrec volv pon tra ca o podr tendr har querr deber estar habr dir sabr vendr saldr pondr "
    "gustar encantar importar preferir").split()}
NAMES = {"dragon", "mia", "mio", "dia", "tia", "tio", "iva", "ivan", "ivas"}  # también nombres: solo en minúscula
INTERROGATIVE = {w.translate(BARE): w for w in "qué cómo dónde quién quiénes cuál cuáles cuánto cuánta cuántos "
                                                "cuántas".split()}
PREPOSITIONS = "a|de|con|para|por|sin|ante|contra|entre|hacia|hasta|según|sobre|tras"
# Tras «a el» / «de el» va un nombre («al asiento»), salvo que «el» sea el pronombre: «a él le», «de él con»
PRONOUN_NEXT = "le|les|lo|me|te|se|nos|no|ni|también|tampoco|con|y|pero"
SPELLING = {"aveces": "a veces", "talvez": "tal vez", "enserio": "en serio", "derepente": "de repente",
            "atravez": "a través", "atraves": "a través", "almenos": "al menos", "porfavor": "por favor",
            "osea": "o sea", "apesar": "a pesar", "sinembargo": "sin embargo", "deveras": "de veras",
            "haci": "así", "haiga": "haya", "haigan": "hayan", "iva": "iba", "ivan": "iban", "ivas": "ibas",
            "hiba": "iba", "hiban": "iban", "aber": "haber", "ubo": "hubo", "ubiera": "hubiera",
            "ubieran": "hubieran", "ubieron": "hubieron", "abia": "había", "abía": "había", "abian": "habían",
            "abían": "habían", "tube": "tuve", "tubiste": "tuviste", "tubimos": "tuvimos", "tubieron": "tuvieron",
            "tubiera": "tuviera", "tubieras": "tuvieras", "tubieran": "tuvieran", "tubiese": "tuviese",
            "hechar": "echar", "hechaba": "echaba", "hechaban": "echaban", "hechando": "echando", "hechó": "echó",
            "hecharon": "echaron", "hechara": "echara", "dijistes": "dijiste", "hicistes": "hiciste",
            "fuistes": "fuiste", "vinistes": "viniste", "tuvistes": "tuviste", "estuvistes": "estuviste",
            "pudistes": "pudiste", "quisistes": "quisiste", "supistes": "supiste"}
# Lo que pide «de que»: «darse cuenta de que», «a pesar de que», «acordarse de que», «estar seguro de que»
# («Seguro que vendrá», sin «estar», está bien)
QUEISMO = ({f"{d} cuenta" for d in "di dio diste dimos dieron doy das da damos dan daba daban dé des darme darte "
            "darse darnos dándome dándote dándose dando".split()} | {"a pesar", "en caso"}
           | {f"{p} {a}" for p in "me te se nos".split()
              for a in "acuerdo acuerdas acuerda acordamos acuerdan acordé acordó acordaba".split()}
           | {f"{e} {s}" for e in "estoy estás está estaba estabas estaban estamos están estaría esté estés".split()
              for s in "seguro segura seguros seguras".split()})
DASHES = ("—", "―", "─", "–")  # rayas del PDF: «—», «―» (Re Zero), «─» (Kage), «–»
PLACES = set("delante detrás encima debajo cerca alrededor enfrente dentro lejos".split())  # «detrás mío»
# Nombres en -ar/-er/-ir: tras «ha» no son un infinitivo («no ha lugar»)
NOT_INFINITIVE = "lugar|mar|hogar|altar|azar|bar|collar|par|mujer|ayer|placer|poder|deber|taller|alquiler"
ABBREVIATIONS = set("sr sra srta dr dra ud uds vd etc aprox pág págs núm vol cap ej av lic ing prof vs st mr mrs "
                    "ms art fig tel min máx mín seg atte".split())  # tras ellas el punto no acaba la frase
# «tomar lugar», «hacer sentido» -> «tener lugar», «tener sentido», en el mismo tiempo
TENER = {"toma": "tiene", "tomó": "tuvo", "tomaba": "tenía", "tomará": "tendrá", "tomaría": "tendría",
         "tomado": "tenido", "tomar": "tener", "toman": "tienen", "tomaron": "tuvieron", "tomaban": "tenían",
         "hace": "tiene", "hizo": "tuvo", "hacía": "tenía", "hará": "tendrá", "haría": "tendría", "hacen": "tienen",
         "hacer": "tener"}
DAYS_MONTHS = ("Lunes|Martes|Miércoles|Jueves|Viernes|Sábado|Enero|Febrero|Marzo|Mayo|Junio|Julio|Agosto|"
               "Septiembre|Setiembre|Octubre|Noviembre|Diciembre")  # Abril y Domingo también son nombres
# «el Señor Demonio», «el Señor Oscuro»: títulos de fantasía que hacen de nombre, con mayúscula
TITLE_NOUNS = "Demonio|Demonios|Oscuro|Supremo|Dragón|Dragones|Feudal|Celestial|Espada|Tiempo|Destino|Lich"
CAPITAL = re.compile(r"([^\W\d_]{2,})\.\s+[a-záéíóúñ]")  # "la mesa. luego"; los puntos suspensivos no cuentan


# Tras «¿que» repiten lo dicho: «¿Que el Maestro…?». Sin «esta», «estas»: suelen ser «está», «estás» sin tilde
DETERMINERS = set("el un una unos unas ese esa esos esas aquel aquella mi mis tu tus su sus nuestro nuestra "
                  "nuestros nuestras".split())
# Tras «¿como» un verbo pide «cómo» («¿Cómo supiste?»); lo demás es comparación: «¿Como tú?», «¿Como qué?»
VERB = re.compile(r" (?:es|eres|era|eras|fue|fuiste|son|soy|somos|está|estás|están|estaba|estabas|estuvo|ha|has|"
                  r"han|he|hemos|hay|había|se|te|me|nos|os|le|les|lo|sé|sabes|sabe|sabías|supiste|supo|puede|puedes|"
                  r"pueden|puedo|pudiste|pudo|podría|podrías|va|vas|van|vamos|voy|iba|hiciste|hizo|haces|hace|"
                  r"hacen|hago|quieres|quiere|quieren|dices|dice|dijiste|dijo|no|sigues|sigue|demonios|diablos|rayos|"
                  r"[^\W\d_]+(?:aste|iste|aron|ieron)|[^\W\d_]{2,}(?:ar|er|ir)(?:me|te|se|lo|la|le|los|las|les|nos)?)"
                  r"\b|\s*[?!….]")
LABEL = re.compile(r"[^.!?:]{2,60}:\s")  # «TÍTULO: …», «Corrección: Rulos»: fichas y créditos, no frases


def _pronoun(m):
    """«tu», «mi», «el», «si» antes de un signo -> «tú», «mí», «él», «sí». No si es la palabra citada a media
    frase («y “si”», «empiezan con “Mi”»; «“Si”, decretó», al principio, sí), ni «Oh mi» (de «Oh my»), ni el artículo de una frase dicha palabra a palabra:
    «¡Ese! ¡Es! ¡El! ¡Problema!» (Re Zero)."""
    before = m.string[:m.start()]
    if (before[-1:] in "“«\"'‘" and before[:-1].strip() or re.search(r"\b[Oo]h $", before)
            or m[0].lower() == "el" and re.search(r"(?:^|[.!?…]\s*)[¡¿“]*[^\W\d_]+[.!?]\s*[¡¿]*$", before)):
        return m[0]
    return _case({"tu": "tú", "mi": "mí", "el": "él", "si": "sí"}[m[0].lower()], m[0])


def _question(m):
    """«¿que…?», «¿como…?» -> «¿qué…?», «¿cómo…?». Salvo «¿Que el Maestro me está usando?», «¿Que habrá
    personas que…?», que repiten lo dicho (tras «que» un artículo o un nombre, o una pregunta larga), y «¿Como
    tú?», comparación (tras «como» no va un verbo)."""
    word, rest = m[2].lower(), m.string[m.end():]
    if word == "que":
        question = re.match(r"[^?]*", rest)[0]
        nxt = re.match(r" ([^\W\d_]+)", rest)
        if nxt and (nxt[1] in DETERMINERS or nxt[1][0].isupper()) or len(question.split()) >= 7:
            return m[0]
    if word == "como" and not VERB.match(rest):
        return m[0]
    return "¿" + m[1] + _case(INTERROGATIVE[word], m[2])


def _open_space(m):
    """Quita el espacio tras «¿ ¡ « “ (». No si “ va suelta entre espacios y en la línea sobran “: hace de raya
    («La palabra “Torre “ probablemente…», Mitsuha), ni ¡ ¿ pegados a otro signo («…?¡ campo», Re Zero)."""
    s = m.string
    before = re.sub(r"(?:<[^>]+>)+$", "", s[:m.start()])
    if (m[1] == "“" and before[-1:].isspace() and s.count("“") > s.count("”")
            or m[1] in "¿¡" and before[-1:] in ("?", "!")):
        return m[0]
    return m[1]


def _quote_space(m):
    """Espacio tras » ” ) pegados a una palabra. Una ” sin “ antes no cierra: hace de raya («piezas” quiero
    decir», Mitsuha)."""
    if m[1] in "»”" and not re.search("[«“\"]", m.string[:m.start()]):
        return m[0]
    return m[1] + " "


def _inciso(m):
    """«—Hola, — dijo» -> «—Hola —dijo». No si la raya, pegada al signo, cierra un inciso («pieles, etc.— que»,
    Maryoku), ni si es la primera y única de la línea: abre el diálogo tras la narración, «El guardia contestó,
    ―tengo entendido…» (Re Zero)."""
    s = m.string
    if re.match(r"[^\W\d_][.,][—―─–]\s", m[0]) or (
            not any(d in s[:m.start()] or d in s[m.end():] for d in DASHES)):
        return m[0]
    return m[1] + " —"


def _close(m):
    """Cambia por ? o ! el punto que acaba una pregunta o exclamación abierta. No tras una abreviatura («¡Hola,
    Sr. García!»), ni si la frase que sigue la cierra: «¡Oh, wow. Esos son barcos!» (Mitsuha)."""
    rest = re.search(r"[¿¡?!]", m.string[m.end():])
    if m[3].lower() in ABBREVIATIONS or rest and rest[0] in "?!":
        return m[0]
    return m[1] + m[2] + m[3] + ("?" if m[1] == "¿" else "!")


TYPOS = (  # (tipo, título, arreglo de la línea, por qué, solución): erratas típicas de las traducciones fan
    ("opening", "Falta el signo de apertura", _opening_marks,
     "En español las preguntas y exclamaciones llevan signo de apertura (¿ ¡) además del de cierre.", "Corregirlo."),
    ("doubled", "Palabra repetida", lambda s: DOUBLED.sub(r"\1", s),
     "La misma palabra dos veces seguidas suele ser un error al escribir.", "Corregirlo."),
    ("aver", "«Haber si» en vez de «a ver si»",
     lambda s: re.sub(r"(^|[¿¡—«“\"(.…]\s*)([Hh])aber si\b",
                      lambda m: m[1] + ("A" if m[2] == "H" else "a") + " ver si", s),
     "«A ver si» (del verbo ver) se confunde a menudo con «haber».", "Corregirlo."),
    ("porque", "«¿Porque» en vez de «¿por qué»", lambda s: re.sub(r"¿([Pp])orque\b", r"¿\1or qué", s),
     "En una pregunta va «por qué», separado y con tilde.", "Corregirlo."),
    ("note", "Nota del traductor en el texto", lambda s: INLINE_NOTE.sub(lambda m: f"[Nota: {m[1]}]", s),
     "Una nota entre paréntesis corta la lectura; como nota emergente se lee al tocar la llamada.",
     "Convertirla en nota emergente."),
    ("accent", "Falta o sobra una tilde", _subs(
        _table(ACCENTS, NAMES),
        # Antes de un signo, «tu», «mi», «el» y «si» son pronombres o afirmación: «para mí», «¡Tú!», «¿Sí?».
        # Tras puntos suspensivos o una coma puede ser un titubeo: «mi… mi espada», «el, eh, enviado»
        (r"\b(?:[Tt]u|[Mm]i|[Ee]l|[Ss]i)(?=[.;:!?»”)](?!\.))", _pronoun),
        (rf" el(?=,| (?:{PRONOUN_NEXT})\b)", _after(set(PREPOSITIONS.split("|")), " él")),
        # «¿Que no vienes?», «¿Que si vendrá?» repiten lo dicho: ahí «que» no lleva tilde
        (r"¿(\s*(?:[Yy] )?)(" + "|".join(list(INTERROGATIVE) + [w.capitalize() for w in INTERROGATIVE]) +
         r")\b(?! (?:no|si)\b)", _question),
        (r"\bmas\b(?! no\b)", "más"),
        (r"ion\b", _ion)),
     "Palabras que sin tilde no existen («tambien», «tenia», «informacion»), pronombres que la llevan («para "
     "mí», «con él», «¡Tú!»), preguntas («¿cómo?») y monosílabos que no la llevan («fue», «dio», «ti»).",
     "Corregirlo."),
    ("spelling", "Palabra mal escrita", _subs(
        _table(SPELLING, NAMES),
        (r" ha\b", _after(set("voy vas va vamos van iba ibas iban íbamos".split()), " a")),
        (rf"\b([Hh])a (?=(?!(?:{NOT_INFINITIVE})\b)[a-záéíóúñ]+(?:ar|er|ir)\b)", lambda m: ("A" if m[1] == "H" else "a") + " ",
         ("ha ", "Ha ")),
        (r"\b([Aa]) (?=(?:sido|habido|tenido|podido)\b)", lambda m: ("Ha" if m[1] == "A" else "ha") + " ",
         ("sido", "habido", "tenido", "podido")),
        (r"\b([Ee]) (?=(?:sido|estado|hecho|visto|dicho|tenido|podido|habido|oído|querido|pensado)\b)",
         lambda m: ("He" if m[1] == "E" else "he") + " ", ("ido", "hecho", "visto", "dicho", "oído")),
        (r" echo\b", _after(set("he has ha hemos han había habías habían haber habría hubiera hubiese de".split()),
                            " hecho")),
        (r" ves\b", _after(set("una otra tal cada alguna esta primera última de".split()), " vez")),  # «¿La ves?», no
        (r" ves\b", _after({"a la"}, " vez", 2))),
     "Errata frecuente: palabras juntas que van separadas («a veces», «en serio»), «ha» por «a» («va a llover», "
     "«vino a ver»), «a» o «e» por «ha» o «he» («ha sido», «he visto»), «echo» por «hecho», «ves» por «vez».",
     "Corregirlo."),
    ("queismo", "Falta «de» antes de «que»", _subs(
        (r" que\b", _after(QUEISMO, " de que", 2))),
     "Se dice «darse cuenta de que», «a pesar de que», «estar seguro de que», «acordarse de que»: sin el "
     "«de» es queísmo.", "Corregirlo."),
    ("dequeismo", "Sobra «de» antes de «que»", _subs(
        (r" de que\b", _after(set("pienso piensas piensa pensé pensó pensaba creo crees cree creí creyó creía opino "
                                  "supongo supuso suponía parece parecía imagino imaginé considero dije dijo dijiste "
                                  "dijeron".split()), " que"))),
     "Se dice «pienso que», «creo que», «dijo que», «parece que»: con «de» es dequeísmo.", "Corregirlo."),
    ("haber", "«Había muchos», no «habían muchos»", _subs(
        (r"\b(?i:habían|hubieron|habrán|habrían|hayan|hubiesen|hubieran)(?= (?i:muchos|muchas|varios|varias|"
         r"algunos|algunas|unos|unas|pocos|pocas|tantos|tantas|demasiados|demasiadas|dos|tres|cuatro|cinco|seis|"
         r"siete|ocho|nueve|diez|cientos|miles|decenas|docenas|más)\b)",
         lambda m: _case({"habían": "había", "hubieron": "hubo", "habrán": "habrá", "habrían": "habría",
                           "hayan": "haya", "hubiesen": "hubiese", "hubieran": "hubiera"}[m[0].lower()], m[0]),
         ("abían", "ubieron", "abrán", "abrían", "ayan", "ubiesen", "ubieran"))),
     "«Haber» con el sentido de «existir» no tiene plural: «había muchos soldados», «hubo dos ataques».",
     "Corregirlo."),
    ("contraction", "«a el» o «de el» sin contraer", _subs(
        (rf"\b(a|[Dd]e) el (?!(?:{PRONOUN_NEXT}|la|los|las|os|e|o|u|mismo|misma|solo|sólo|ya|como|cómo|cuando|"
         r"mientras|en|por|para|sin|a|de)\b)(?=[a-záéíóúñ])", lambda m: {"a": "al ", "de": "del ", "De": "Del "}[m[1]],
         ("a el ", "e el "))),
     "Delante de un nombre, «a el» y «de el» se contraen: «volvió al asiento del carro». Si «el» es el "
     "pronombre, no se contrae y lleva tilde: «a él».", "Corregirlo."),
    ("grammar", "Construcción incorrecta", _subs(
        (r"\b([Mm])ás (mejor|peor|mejores|peores)\b", lambda m: m[2].capitalize() if m[1] == "M" else m[2],
         ("ás mejor", "ás peor")),
        (r" mí[oa]\b", _after(PLACES, " de mí")), (r" tuy[oa]\b", _after(PLACES, " de ti"))),
     "«Más mejor» y «más peor» repiten la comparación (basta «mejor», «peor»); «detrás mío» es «detrás de mí».",
     "Corregirlo."),
    ("space", "Espacio de más junto a un signo", _subs((r"([¿¡«“(])\s+", _open_space), (r"\s+([»”)])", r"\1")),
     "Tras los signos de apertura (¿ ¡ « “ () y antes de los de cierre (» ” )) no va espacio.", "Quitarlo."),
    ("nospace", "Falta un espacio tras un signo", _subs(
        (r"(?<=[^\W\d_])([,;])(?=[^\W\d_]|[¿¡«])", r"\1 "),
        # "se burló.Shinichi"; "S.A." o "p.ej.", no; "…¡?" (signos revueltos), tampoco
        (r"(?<=[a-záéíóúñü]{2})([.?!…])(?=[A-ZÁÉÍÓÚÑ]|[¿¡]+[^\W\d_])", r"\1 "),
        (r"([»”)])(?<=[^\s¿¡(«“—―─–][»”)])(?=[^\W\d_]|[¿¡«])", _quote_space)),  # tras «¿» la ” abre: «¿”amiga”?»
     "Tras la coma, el punto, el cierre de pregunta o exclamación y el cierre de comillas va un espacio: sin él "
     "las palabras se leen pegadas.", "Ponerlo."),
    ("punct", "Signos de puntuación repetidos", _subs(
        (r",{2,}", ","), (r"[,;]\s*\.(?!\.)", "."), (r"([?!])\.(?!\.)", r"\1"), (r"…\.(?!\.)", "…"),
        (r"(?<![.…])(?<![.…] )\.\s+\.(?!\s*[.…])", ".", (". .", ".  .")),  # ". ." suelto; ". . ." son puntos suspensivos
        (r"([!?¡¿])\1{3,}", r"\1\1\1", ("!!!!", "????", "¡¡¡¡", "¿¿¿¿"))),
     "Dos signos donde va uno: «,,», «?.», «….», «. .». Tras los puntos suspensivos o el cierre de pregunta "
     "o exclamación no va punto, y más de tres «!» o «?» seguidos sobran.", "Corregirlo."),
    ("dialog", "Puntuación del inciso del narrador", _subs(
        # Mitsuha: «—Sí, — respondió el soldado, —un buque…» -> «—Sí —respondió el soldado—, un buque…»
        (r",\s*[—―─–]\s*([a-záéíóúñ][^—―─–.!?]*?),\s*[—―─–]\s*", r" —\1—, ", DASHES),
        (r"([^\W\d_])[.,]\s*[—―─–]\s*(?=[a-záéíóúñ])", _inciso, DASHES),
        # Making Magic (DeepSeek): «Creación!— Y aquello» -> «Creación! —Y aquello»: la narración abre con su raya
        (r"([!?…])[—―─–]\s*(?=[A-ZÁÉÍÓÚÑ¿¡])", r"\1 —", DASHES)),
     "En un diálogo, el punto o la coma no van antes del inciso del narrador sino tras su raya de cierre: "
     "«—Sí —respondió—, vamos.»", "Corregirlo."),
    ("calque", "Calco del inglés", _subs(
        (r"\b([Ee])n base a\b", lambda m: ("Con" if m[1] == "E" else "con") + " base en", ("base a",)),
        (r"\b((?i:tom(?:a|ó|aba|ará|aría|ado|ar|an|aron|aban)))(?= lugar\b)",
         lambda m: _case(TENER[m[1].lower()], m[1]), ("lugar",)),
        (r"\b((?i:hace|hizo|hacía|hará|haría|hacen|hacer))(?= sentido\b)",
         lambda m: _case(TENER[m[1].lower()], m[1]), ("sentido",)),
        (rf"\b([Ee])n orden (?:de|a) (?=(?!(?:{NOT_INFINITIVE})\b)[a-záéíóúñ]+(?:ar|er|ir)\b)",
         lambda m: ("Para" if m[1] == "E" else "para") + " ", ("orden",))),
     "Traducción literal del inglés: «based on» es «con base en», «take place» es «tener lugar», «make sense» es "
     "«tener sentido», «in order to» es «para».", "Corregirlo."),
    ("uppercase", "Mayúscula innecesaria", _subs(
        (rf"(?<=[a-záéíóúñ,] )({DAYS_MONTHS})\b", lambda m: m[1].lower()),
        (rf"(?<=[a-záéíóúñ,] )(Señor|Señora|Señorita|Don|Doña)(?= (?!(?:{TITLE_NOUNS})\b)[A-ZÁÉÍÓÚÑ][a-záéíóúñ])",
         lambda m: m[1].lower())),
     "En español los días, los meses y los tratamientos («señor», «don») van en minúscula a mitad de frase.",
     "Corregirlo."),
    ("closing", "Falta el signo de cierre", _subs(
        # «80.000», «G.I.», no; ni con una comilla o un paréntesis antes del punto: el signo falta dentro
        # («¡Esa sí que es una gran noticia,” celebró…», Mitsuha) y no sabemos dónde
        (r"([¿¡])([^¿¡?!…—―─.”»\"')]*?)([^\W\d_]*)\.(?![.…\w])", _close)),
     "La pregunta o la exclamación se abre con ¿ o ¡ pero acaba en punto: le falta su signo de cierre.",
     "Corregirlo."),
    ("mr", "Tratamiento en inglés", lambda s: ENGLISH_TITLE.sub(lambda m: ENGLISH_TITLES[m[1].lower()], s),
     "«Mr.», «Mrs.» y «Ms.» son abreviaturas inglesas: en español, «Sr.», «Sra.» y «Srta.».", "Traducirlo."),
)
_dialog_fix = next(rule for kind, _, rule, _, _ in TYPOS if kind == "dialog")  # también en _typography
# Cada tipo de aviso de quality_report con su título corto y su gravedad: Opciones → Informe de calidad deja
# apagarlos o cambiarles la gravedad
QUALITY_KINDS = [
    ("skipped", "Texto no incluido", "Grave"), ("broken", "Caracteres rotos", "Grave"),
    ("gap", "Falta un capítulo", "Grave"), ("lower", "Párrafo partido", "Revisar"),
    ("long", "Párrafo muy largo", "Revisar"), ("number", "Número suelto", "Revisar"),
    ("repeated", "Línea repetida", "Revisar"), ("duplicate", "Párrafo duplicado", "Revisar"),
    ("english", "Texto sin traducir", "Revisar"), ("unpaired", "Signo sin pareja", "Revisar"),
    ("short", "Capítulo muy corto", "Revisar"), ("link", "Enlace o red social", "Menor"),
    ("echo", "Palabra repetida cerca", "Menor"), ("icon", "Icono sin reconocer", "Menor"),
    ("honorific", "Honorífico escrito de varias formas", "Menor"), ("glossary", "Nombre distinto al glosario", "Menor"),
    ("capital", "Minúscula tras un punto", "Menor"), ("end", "Falta el punto final", "Menor"),
    ("name-variant", "Nombre escrito de dos formas", "Menor"),
    ("title_case", "Mayúsculas de título al estilo inglés", "Menor"),
] + [(kind, title, "Menor") for kind, title, _, _, _ in TYPOS]


def _beside_icons(fix, line):
    """fix(texto) aplicado a line salvo a sus iconos: las letras del base64 de su PNG no son palabras."""
    if "icono" not in line:
        return fix(line)
    parts = ICON_TAG.split(line)
    return "".join(p if n % 2 else fix(p) for n, p in enumerate(parts))


@_memo
def _typos(line):
    """Las erratas de TYPOS de una línea: ((índice en TYPOS, línea arreglada)…). Recordadas por línea: tras un
    arreglo, el informe solo vuelve a mirar los párrafos que cambiaron."""
    found = []
    for n, (_, _, rule, _, _) in enumerate(TYPOS):
        fixed = _beside_icons(rule, line)
        # Lo que la limpieza tipográfica del EPUB ya arregla («— dijo» -> «—dijo»), no se avisa
        if fixed != line and _typography(_inline(fixed)) != _typography(_inline(line)):
            found.append((n, fixed))
    return tuple(found)


@_memo  # tras una edición casi todos los párrafos siguen igual
def _facts(text):
    """Lo que el informe mira de un párrafo sin sus vecinos: (número suelto, enlace, caracteres rotos, inglés,
    posición de la minúscula tras un punto o None, acaba en letra)."""
    words = re.findall(r"[a-záéíóúñü']+", text.lower())
    english = sum(w in ENGLISH for w in words)
    capital = next((m.span() for m in CAPITAL.finditer(text) if m[1].lower() not in ABBREVIATIONS), None)
    # «—¡3!» es un diálogo (una cuenta atrás), no un número de página
    return (bool(re.fullmatch(r"\W*\d+\W*", text)) and not re.search(r"[—―¡¿!?«»]", text),
            bool(LINKS.search(text)),
            "\ufffd" in text or bool(MOJIBAKE.search(text)),
            len(words) >= 6 and english >= 0.35 * len(words) and sum(w in SPANISH for w in words) < english,
            capital, bool(re.search(r"[^\W\d_]$", text)))


PAIRS = (("«", "»"), ("“", "”"), ("(", ")"))
# Emoticonos «:)» y enumeraciones «a)»: un «)» que no cierra nada
LONE_CLOSE = re.compile(r"[:;]-?\)|(?:^|(?<=\s))[a-z0-9]\)")
UNPAIRED_STYLE = 20  # más avisos de un mismo signo en un libro: es su estilo, no se avisan
QUOTE_LEAD = re.compile(r"\s*(?:[—―─–]\s*)?[«»“”\"]")  # párrafo que empieza con comillas: sigue una cita


@_memo
def _unpaired(text):
    """El primer signo sin pareja del párrafo: (posición, signo de apertura, True si falta el cierre), o None."""
    clean = LONE_CLOSE.sub(lambda m: " " * len(m[0]), text)
    for a, b in PAIRS:
        depth, first = 0, None
        for i, c in enumerate(clean):
            if a == "“" and c == '"':  # «“Hola"» (Maryoku, Nageki): la recta cierra la abierta o abre otra
                c = b if depth else a
            if c == a:
                first = first if depth else i
                depth += 1
            elif c == b:
                if not depth:
                    return i, a, False
                depth -= 1
        if depth:
            return first, a, True
    return None


# Palabras de 5 letras o más tan comunes que repetirlas no se nota
ECHO_SKIP = set("cuando porque entonces también estaba estaban había habían tenía tenían puede pueden quiero quería "
                "sobre desde hasta donde mientras siempre todavía mucho mucha muchos muchas nuestro nuestra algún "
                "alguna alguien nadie nada cosas parece podía después antes ahora aquí estoy estás están somos "
                "fueron siendo hacia contra otros otras tanto todos todas porqué quizás realmente simplemente".split())


@_memo
def _echo(text):
    """(inicio, fin) de la segunda de dos palabras iguales a menos de 12 palabras, o None. Solo en minúscula (los
    nombres se repiten a propósito), de 5 letras o más y no comunes; a menos de 3 es repetición buscada
    («espera, espera»)."""
    seen = {}
    for n, m in enumerate(re.finditer(r"[^\W\d_]+", text)):
        w = m[0]
        if len(w) < 5 or not w.islower() or w in ECHO_SKIP:
            continue
        if w in seen and 3 <= n - seen[w] <= 12:
            return m.span()
        seen[w] = n
    return None


REPORT_MEMOS = (_unhtml, _letters, _honorific_key, _honorific_forms, _facts, _typos, _unpaired, _echo)


def report_memos():
    """Lo que quality_report recuerda de cada párrafo. El primer informe de un libro se hace en el proceso de
    trabajo: la ventana recibe esto con él, y su primera edición no lo recalcula entero (2–3 s parada)."""
    return {f.__name__: f.cache for f in REPORT_MEMOS}


def seed_report_memos(memos):
    """Añade a la ventana lo que el proceso de trabajo recordó (report_memos)."""
    for f in REPORT_MEMOS:
        f.cache.update(memos.get(f.__name__, {}))


def _words_around(shown, start, end):
    """Amplía start..end a palabras enteras; si no abarca nada (falta algo, como un «de»), a la palabra de antes
    y la de después: un subrayado de un espacio no se ve."""
    if start == end:
        while start > 0 and shown[start - 1].isspace():
            start -= 1
    while start > 0 and not shown[start - 1].isspace():
        start -= 1
    while end < len(shown) and not shown[end].isspace():
        end += 1
    return start, end


def shown_text(b, k):
    """El texto del bloque k como lo muestra el editor: sin etiquetas, con «[Nota: …]» y el icono como un carácter.
    Sobre él van las posiciones de Issue.span (el informe lo enseña con lo señalado resaltado)."""
    shown = TAGS.sub("", ICON.sub("￼", _line(b, k)))  # en la hoja, el icono es un objeto: un carácter
    return shown[2:] if b.kind == "heading" else shown


# Palabras funcionales españolas que van en minúscula dentro de un título (artículos, preposiciones y conjunciones)
TITLE_LOWER = frozenset(
    "a al con de del el en la las lo los o para por que se sin su sus un una unos unas y e u ni "
    "entre hacia hasta desde sobre tras contra".split()
)
# Signos que abren un tramo nuevo en un título: la palabra que sigue puede ir en mayúscula
TITLE_BREAK = re.compile(r"[:—–―─.¿¡?!\n]|\s+-\s+")  # ─ y ―: rayas de traducciones fan (Farming Life 51)
# Etiquetas HTML y notas al pie dentro de la línea del título: su contenido no se toca
_TITLE_SKIP = re.compile(r"</?[a-z][^>]*>|\[Nota:[^\]]*\]")


def _fix_title_case(line, opening=""):
    """Pone en minúscula las palabras funcionales españolas con mayúscula inicial dentro de cada tramo de un título,
    sobre _line para conservar cursiva, negrita y notas. Devuelve la línea arreglada o None si no hay cambios."""
    prefix = opening or ("# " if line.startswith("# ") else "")
    body = line[len(prefix):]
    chars, pos, cursor = [], [], 0
    for m in _TITLE_SKIP.finditer(body):
        for i in range(cursor, m.start()):
            chars.append(body[i])
            pos.append(i)
        if m[0].startswith("<br"):
            chars.append("\n")
            pos.append(-1)
        cursor = m.end()
    for i in range(cursor, len(body)):
        chars.append(body[i])
        pos.append(i)
    plain = "".join(chars)
    if not plain.strip() or plain.isupper():
        return None
    out = list(body)
    changed = False
    cuts = [0, *(x for m in TITLE_BREAK.finditer(plain) for x in m.span()), len(plain)]
    for s, e in zip(cuts[0::2], cuts[1::2]):
        seg = plain[s:e]
        if not seg.strip() or seg.isupper():
            continue
        words = list(re.finditer(r"[^\W\d_]+", seg))
        for idx, m in enumerate(words):
            if idx == 0:
                continue
            w = m[0]
            if (m.start() > 0 and seg[m.start() - 1] in "-'’"
                    or m.end() < len(seg) and seg[m.end()] in "-'’"):
                continue
            if w.lower() not in TITLE_LOWER:
                continue
            if len(w) == 1:
                # «A», «Y»…: solo si sigue una palabra en mayúscula (no «Rango A» ni «Proyecto Y» ni «Rango A en…»)
                if not (w.isupper() and idx + 1 < len(words) and words[idx + 1][0][0].isupper()):
                    continue
            elif not (w[0].isupper() and w[1:].islower()):
                continue
            at = pos[s + m.start()]
            out[at] = out[at].lower()
            changed = True
    return prefix + "".join(out) if changed else None


def _issue_span(issue, blocks):
    """(inicio, fin) del problema del aviso en el texto del párrafo como lo muestra el editor (sin etiquetas, con
    «[Nota: …]»): el editor lo subraya ahí, como Word, y no el párrafo entero. None si no se sabe."""
    b = blocks[issue.block]
    shown = shown_text(b, issue.block)
    if issue.kind == "icon":
        return shown.find("￼"), shown.find("￼") + 1
    text, lead = shown.strip(), len(shown) - len(shown.lstrip())
    edit = issue.edit
    if edit and edit[2] and edit[:2] == (issue.block, issue.block + 1):  # arreglo de este párrafo: lo que cambia
        after = TAGS.sub("", edit[2])
        if b.kind == "heading" and after.startswith("# "):
            after = after[2:]
        start = len(os.path.commonprefix([shown, after]))
        tail = len(os.path.commonprefix([shown[start:][::-1], after[start:][::-1]]))
        return _words_around(shown, start, max(start, len(shown) - tail))
    if b.kind != "p" or text != _plain(b).strip():  # con notas, las posiciones de _plain no valen aquí
        return (lead, lead + len(text)) if text else None
    if issue.kind == "capital":
        start, end = _facts(text)[4]
        return _words_around(shown, lead + start, lead + end)
    if issue.kind == "broken":
        m = MOJIBAKE.search(text) or re.search("�", text)
        return _words_around(shown, lead + m.start(), lead + m.end()) if m else None
    if issue.kind == "unpaired" and _unpaired(text):
        pos = _unpaired(text)[0]
        return lead + pos, lead + pos + 1
    if issue.kind == "echo" and _echo(text):
        return tuple(lead + p for p in _echo(text))
    if issue.kind == "lower":
        return lead, lead + len(text.split()[0])
    if issue.kind == "end":
        return lead + len(text) - len(text.split()[-1]), lead + len(text)
    return lead, lead + len(text)


@registro.timed
def quality_report(book, echoes=False, glossary=(), lang="es"):
    """Lo sospechoso del libro, para revisarlo: [Issue], por página. Cada aviso dice el problema, la
    solución y, si se puede arreglar solo, el cambio para edit_section y su vista previa. Con echoes, también
    las palabras repetidas cerca (muchos avisos de estilo); glossary, los nombres de la serie como deben ir.
    lang: idioma del libro; las erratas, calcos y ecos son del español, y «sin traducir» busca inglés."""
    spanish, in_english = lang.lower().startswith("es"), lang.lower().startswith("en")
    blocks = book.blocks
    unpaired_signs = {}  # bloque -> signo de su aviso «Signo sin pareja»
    report = [Issue("skipped", None, page, "Grave", f"Texto no incluido ({letters} letras)",
                    f"La página {page} tiene texto que no entró en el libro: {why}.",
                    "Mira la página en la vista previa del PDF. Si era texto de la novela, cópialo en su "
                    "capítulo con «Editar texto…» (tecla E). Si era un índice o créditos, ignora el aviso.")
              for page, letters, why in book.skipped
              if letters >= 20 and not (why == TOC_SKIPPED and book.toc)]  # índice leído: lo compara la ventana
    # Los recuadros («HP: 10/10») se repiten por la historia: no son encabezados del PDF
    lines = collections.Counter(_plain(b).strip() for b in blocks if b.kind == "p" and b.align != "frame")
    heads = [k for k, b in enumerate(blocks) if b.kind == "heading"] + [len(blocks)]
    drop = (lambda k: (k, k + 1, ""))
    honorifics = honorific_fixes([_plain(b) for b in blocks if b.kind == "p"])
    honorific = re.compile(r"(?<![\w-])(" + "|".join(sorted(map(re.escape, honorifics), key=len, reverse=True))
                           + r")(?![\w-])", re.I) if honorifics else None
    named = glossary_fixes(book, glossary) if glossary else {}
    names = re.compile(r"(?<![\w-])(" + "|".join(sorted(map(re.escape, named), key=len, reverse=True))
                       + r")(?![\w-])") if named else None
    prev_text = None
    for k, b in enumerate(blocks):
        if b.kind != "p":
            prev_text = None if b.kind == "heading" else prev_text
            continue
        text = _plain(b).strip()
        number, link, broken, english, capital, letter_end = _facts(text)
        english = english and not in_english
        japanese = bool(CJK.search(text))  # aún sin traducir: las reglas del español no le valen
        # un EPUB no tiene números de página ni encabezados: «１» es el número de sección (Re Zero 1, Kadokawa)
        number = number and not book.origin
        if text[:1].islower() and not re.match(r"(https?:|www\.)", text):  # una dirección web no es una frase
            # El párrafo anterior, saltando ilustraciones y separadores (la página se cortó con una imagen)
            j = next((j for j in range(k - 1, -1, -1) if blocks[j].kind in ("p", "heading")), None)
            head = _plain(blocks[j]).strip() if j is not None and blocks[j].kind == "p" else ""
            before = _cut(head, tail=True) + " ¶\n" + _cut(text) if head else _cut(text)
            problem = ("Empieza en minúscula: suele ser el final de la frase del párrafo anterior, cortada por "
                       "un cambio de página o una ilustración.")
            if head and not head.endswith(END_PUNCT):
                between = [_line(blocks[i], i) for i in range(j + 1, k)]  # se quedan tras el párrafo unido
                # el segundo pierde su <center>/<marco>: si no, quedaría escrito en medio del párrafo
                tail = _line(replace(b, align=""), k).lstrip()
                edit = (j, k + 1, "\n\n".join([_line(blocks[j], j).rstrip() + " " + tail] + between))
                report.append(Issue("lower", k, b.page, "Revisar", "Párrafo partido", problem,
                                    "Unirlo al párrafo anterior.", before,
                                    _cut(head, tail=True) + " " + _cut(text), edit, text))
            else:  # Maryoku 9: el anterior ya acaba la frase; unirlos a ciegas mezclaría texto desordenado
                report.append(Issue("lower", k, b.page, "Revisar", "Párrafo partido", problem + (
                                    " Pero el párrafo anterior ya termina la frase: puede faltar texto o estar "
                                    "desordenado." if head else " Pero va justo tras un título."),
                                    "Compáralo con la página del PDF y corrígelo con «Editar texto…» (tecla E): "
                                    "busca de dónde viene el principio de la frase.", before, text=text))
        if len(text) > 3000:
            report.append(Issue("long", k, b.page, "Revisar", f"Párrafo muy largo ({len(text)} caracteres)",
                                "Un párrafo tan largo suele ser varios unidos: el PDF no marcaba bien dónde "
                                "empieza cada uno.",
                                "Ábrelo con «Editar texto…» (tecla E) y deja una línea en blanco donde empiece "
                                "cada párrafo.", _cut(text, 400), text=text))
        if number:
            report.append(Issue("number", k, b.page, "Revisar", "Número suelto",
                                "Un párrafo que solo es un número suele ser el número de página del PDF.",
                                "Quitarlo.", text, "", drop(k), text))
        elif (len(text) < 60 and lines[text] >= 3 and text[:1].isalnum() and not text.endswith(END_PUNCT)
              and not book.origin):
            # "Einherjar Project" sí; un diálogo repetido ("¿Eh?", "Ya veo.") empieza con signo o acaba en punto
            report.append(Issue("repeated", k, b.page, "Revisar", f"Línea repetida {lines[text]} veces",
                                "Una línea corta que se repite por todo el libro suele ser el encabezado o el "
                                "pie de página del PDF.", "Quitarla (con «Arreglar todos» se quitan todas).",
                                text, "", drop(k), text))
        elif text == prev_text and len(text) >= 20:
            report.append(Issue("duplicate", k, b.page, "Revisar", "Párrafo duplicado",
                                "Es igual que el párrafo anterior: el PDF lo repetía o se pegó dos veces.",
                                "Quitar la copia.", _cut(text), "", drop(k), text))
        if link:
            short = len(text) < 200  # un aviso del grupo; uno largo puede ser texto de la novela con un nombre
            report.append(Issue("link", k, b.page, "Menor", "Enlace o red social",
                                "Enlaces y redes del grupo de traducción: en un lector no se pueden abrir.",
                                "Quitarlo." if short else "Quita el enlace con «Editar texto…» (tecla E).",
                                _cut(text), "", drop(k) if short else None, text))
        if broken:
            m = MOJIBAKE.search(text) or re.search("�", text)
            fixed = _remojibake(_line(b, k)) if MOJIBAKE.search(text) else None
            report.append(Issue("broken", k, b.page, "Grave", "Caracteres rotos",
                                "Hay letras que el PDF guardó mal (tildes o eñes cambiadas por símbolos).",
                                "Corregirlas." if fixed else "Corrígelas con «Editar texto…» (tecla E) o con "
                                "«Reemplazos…» si se repiten en todo el libro.",
                                _around(text, m.start(), m.end()),
                                _around(_remojibake(text) or "", m.start(), m.end()) if fixed else "",
                                (k, k + 1, fixed) if fixed else None, text))
        if english:
            report.append(Issue("english", k, b.page, "Revisar", "Texto sin traducir",
                                "El párrafo parece estar en inglés: el traductor se lo saltó o es una nota del "
                                "grupo.", "Tradúcelo o quítalo con «Editar texto…» (tecla E).", _cut(text),
                                text=text))
        nxt = _plain(blocks[k + 1]).strip() if k + 1 < len(blocks) and blocks[k + 1].kind == "p" else ""
        unpaired = _unpaired(text) if not link else None
        if unpaired:
            sign, open_ = unpaired[1:]
            twin = _unpaired(nxt if open_ else prev_text or "")
            # Cita o diálogo de varios párrafos: los siguientes empiezan con comillas y solo el último cierra
            # (Maryoku, Kage); o el PDF partió el párrafo y el signo que falta está en el de al lado
            if sign != "(" and QUOTE_LEAD.match(nxt if open_ else text) or twin and twin[1:] == (sign, not open_):
                unpaired = None
        if unpaired:
            pos = unpaired[0]
            unpaired_signs[k] = unpaired[1]
            report.append(Issue("unpaired", k, b.page, "Revisar", "Signo sin pareja",
                                "Se abren comillas o un paréntesis que no se cierran, o se cierran sin abrirse: "
                                "falta un signo o sobra.",
                                "Compáralo con el PDF y corrígelo con «Editar texto…» (tecla E).",
                                _around(text, pos, pos + 1), text=text))
        echo = _echo(text) if echoes and spanish else None
        if echo:
            report.append(Issue("echo", k, b.page, "Menor", "Palabra repetida cerca",
                                f"«{text[echo[0]:echo[1]]}» sale dos veces en pocas palabras: suena repetido.",
                                "Cambia una por un sinónimo o reescribe la frase con «Editar texto…» (tecla E).",
                                _around(text, *echo), text=text))
        line = _line(b, k)
        if ICON.search(line):
            report.append(Issue("icon", k, b.page, "Menor", "Icono sin reconocer",
                                "El PDF dibuja aquí un símbolo como imagen y no se parece a ningún carácter conocido: "
                                "va en el libro como una imagen pequeña dentro del texto.",
                                "Si es un símbolo de texto (♡, ★, ♪…), bórralo y escribe el carácter con «Editar "
                                "texto…» (tecla E), en «Insertar › Símbolos». Si se ve bien, ignora el aviso.",
                                _cut(_unhtml(ICON.sub("[icono]", b.html)).strip()), text=text))
        for t, fixed in _typos(line) if spanish and not link and not japanese else ():
            kind, title, _, why, solution = TYPOS[t]
            before, after = TAGS.sub("", line), TAGS.sub("", fixed)
            n = len(os.path.commonprefix([before, after]))
            report.append(Issue(kind, k, b.page, "Menor", title, why, solution,
                                _around(before, n, n), _around(after, n, n + len(after) - len(before)),
                                (k, k + 1, fixed), text))
        bare = ICON.sub("￼", line)  # honoríficos y nombres, no en las letras del PNG de un icono
        m = honorific.search(bare) if honorific else None
        if m:
            fixed = _beside_icons(lambda s: honorific.sub(lambda h: (str.upper if h[0][:1].isupper() else str.lower)(
                honorifics[h[0].lower()][0][:1]) + honorifics[h[0].lower()][0][1:], s), line)
            best, n_best, n_here = honorifics[m[0].lower()]
            before, after = TAGS.sub("", line), TAGS.sub("", fixed)
            n = len(os.path.commonprefix([before, after]))
            report.append(Issue("honorific", k, b.page, "Menor", "Honorífico escrito de varias formas",
                                f"El libro escribe «{best}» {counted(n_best, 'vez', 'veces')} y «{m[0]}» "
                                f"{counted(n_here, 'vez', 'veces')}: mejor una sola forma.",
                                f"Unificarlo en «{best}».", _around(before, n, n),
                                _around(after, n, n + len(after) - len(before)), (k, k + 1, fixed), text))
        m = names.search(bare) if names else None
        if m:
            fixed = _beside_icons(lambda s: names.sub(lambda h: named[h[0]], s), line)
            before, after = TAGS.sub("", line), TAGS.sub("", fixed)
            n = len(os.path.commonprefix([before, after]))
            report.append(Issue("glossary", k, b.page, "Menor", "Nombre distinto al glosario",
                                f"El glosario de la serie escribe «{named[m[0]]}»; aquí sale «{m[0]}».",
                                f"Cambiarlo por «{named[m[0]]}». Si las dos formas valen, añade esta al glosario.",
                                _around(before, n, n), _around(after, n, n + len(after) - len(before)),
                                (k, k + 1, fixed), text))
        # La nota al pie va dentro del párrafo: su punto final no corta la frase (Psychology of Harem 2)
        flow = _unhtml(NOTE.sub(" ", b.html)).strip() if capital and NOTE.search(b.html) else text
        capital = _facts(flow)[4] if flow is not text else capital
        if capital and not link:
            report.append(Issue("capital", k, b.page, "Menor", "Minúscula tras un punto",
                                "Tras un punto la frase nueva empieza en mayúscula. Si la frase sigue, el punto "
                                "sobra: suele quedar de un salto de línea del PDF.",
                                "Compáralo con el PDF y corrígelo con «Editar texto…» (tecla E): quita el punto o "
                                "pon la mayúscula.", _around(flow, *capital), text=text))
        if (len(text) >= 40 and letter_end and nxt[:1].isupper() and not link
                and not LABEL.match(text.strip()) and not LABEL.match(nxt)):
            report.append(Issue("end", k, b.page, "Menor", "Falta el punto final",
                                "El párrafo acaba sin punto y el siguiente empieza en mayúscula: falta el punto, "
                                "o el párrafo está partido y el siguiente sigue la frase.",
                                "Compáralo con el PDF y corrígelo con «Editar texto…» (tecla E): pon el punto o "
                                "une los dos párrafos.", _cut(text, tail=True) + " ¶\n" + _cut(nxt), text=text))
        prev_text = text
    # Un signo sin pareja en todo el libro es el estilo del grupo (Maryoku no cierra las “ del diálogo), no una
    # errata: decenas de avisos que nadie va a revisar uno a uno
    many = {s for s, n in collections.Counter(unpaired_signs.values()).items() if n > UNPAIRED_STYLE}
    report = [i for i in report if not (i.kind == "unpaired" and unpaired_signs[i.block] in many)]
    last = None
    for k, end in zip(heads, heads[1:]):
        title = _plain(blocks[k]).strip()
        if spanish:
            line = _line(blocks[k], k)
            fixed = _fix_title_case(line, blocks[k].opening)
            if fixed:
                prefix = blocks[k].opening or ("# " if fixed.startswith("# ") else "")
                after_plain = _unhtml(_inline(fixed[len(prefix):])).strip()
                report.append(Issue(
                    "title_case", k, blocks[k].page, "Menor", "Mayúsculas de título al estilo inglés",
                    "En español solo va en mayúscula la primera palabra del título y los nombres propios, no todas "
                    "las palabras.",
                    "«Arreglar» pone en minúscula solo artículos, preposiciones y conjunciones; el resto (por si hay "
                    "nombres propios) revísalo con «Editar texto…» (tecla E).",
                    _cut(title), _cut(after_plain), (k, k + 1, fixed), title))
        if k not in book.candidates:
            continue
        nxt = next((j for j in heads if j > k and j in book.candidates), len(blocks))
        letters = sum(_letters(_plain(b)) for b in blocks[k + 1:nxt] if b.kind == "p")
        if letters < 300 and not PART_TITLE.match(title):
            report.append(Issue("short", k, blocks[k].page, "Revisar", f"Capítulo muy corto ({counted(letters, 'letra')})",
                                f"«{title}» casi no tiene texto: puede ser un título mal detectado (una cita, "
                                "un cartel) o un capítulo cuyo texto quedó en otro.",
                                "Si no es un capítulo, cámbialo a Subtítulo (tecla S) o quítalo (tecla Q) en la "
                                "lista.", _cut(title + "\n" + " ".join(_plain(b) for b in blocks[k + 1:nxt]
                                                                      if b.kind == "p")), text=title))
        m = re.match(r"Cap[ií]tulo (\d+)\b", numbered(title), re.I)
        if m:
            n = int(m[1])
            if last is not None and n > last + 1:  # menor o igual: otra parte que vuelve a empezar
                missing = str(last + 1) if n == last + 2 else f"{last + 1} a {n - 1}"
                report.append(Issue("gap", k, blocks[k].page, "Grave", f"Falta el capítulo {missing}",
                                    f"Tras el capítulo {last} viene «{title}».",
                                    "Busca su título en el PDF (Ctrl+F) y márcalo como Capítulo (tecla C). Si "
                                    "el PDF tampoco lo tiene, ignora el aviso.", title, text=title))
            last = n
    if spanish:
        report += _name_variants(blocks)
    for issue in report:
        if issue.block is not None:
            issue.span = _issue_span(issue, blocks)
    return sorted(report, key=lambda r: (r.page, r.block if r.block is not None else -1))


# Un nombre propio a mitad de frase: mayúscula tras una minúscula o una coma (al principio de la frase, cualquier
# palabra la lleva)
MID_NAME = re.compile(r"(?<=[a-záéíóúñ,;] )([A-ZÁÉÍÓÚÑ][a-záéíóúñ]{3,})\b")


def _one_apart(rare, common):
    """¿Una letra de diferencia, ni la primera ni las dos últimas? «Rimiru»/«Rimuru» sí; «Zeta»/«Beta» (otro
    personaje), «Tino»/«Tina» o «Mágicas»/«Mágicos» (otro género) y «Rey»/«Reyes» (el plural) no."""
    if abs(len(rare) - len(common)) > 1 or rare[0] != common[0] or rare[-2:] != common[-2:]:
        return False
    if len(rare) == len(common):
        return sum(a != b for a, b in zip(rare, common)) == 1
    short, long = sorted((rare, common), key=len)
    return any(long[:i] + long[i + 1:] == short for i in range(1, len(long) - 2))


def _name_variants(blocks):
    """Nombre escrito de dos formas: un nombre propio que sale poco (3 veces o menos) a una letra de otro mucho
    más usado (8 veces más) es casi siempre una errata del traductor («Nagsuki» entre muchos «Natsuki», Re Zero 1).
    Una palabra inglesa no («Good» y «Gold», Mitsuha 6), ni una forma que sale a menudo («Tiro» 18 veces junto a
    «Tino», Nageki 1: otro nombre). El arreglo pone la forma más usada."""
    counts, where = collections.Counter(), collections.defaultdict(list)
    for k, b in enumerate(blocks):
        if b.kind == "p":
            for name in MID_NAME.findall(_plain(b)):
                counts[name] += 1
                if k not in where[name]:
                    where[name].append(k)
    common = [name for name, n in counts.items() if n >= 8]
    found = []
    for rare, n in counts.items():
        if n > 3 or rare.lower() in ENGLISH:
            continue
        best = max((c for c in common if c != rare and counts[c] >= 8 * n and _one_apart(rare, c)),
                   key=counts.get, default=None)
        if not best:
            continue
        word = re.compile(rf"(?<![\w]){re.escape(rare)}(?![\w])")
        for k in where[rare]:
            line, plain = _line(blocks[k], k), _plain(blocks[k])
            fixed = word.sub(best, line)
            before = _around(plain, *next(word.finditer(plain)).span())
            found.append(Issue("name-variant", k, blocks[k].page, "Menor", "Nombre escrito de dos formas",
                               f"«{rare}» sale {counted(n, 'vez', 'veces')} y «{best}», {counts[best]}: puede ser el "
                               "mismo nombre mal escrito.",
                               "Si es el mismo personaje, arréglalo; si son dos distintos, ignora el aviso.",
                               before, word.sub(best, before), (k, k + 1, fixed) if fixed != line else None, text=rare))
    return found


SCORE_WEIGHTS = {"Grave": 10, "Revisar": 3, "Menor": 1}


def quality_score(report, words):
    """Nota del libro de 0 a 100: cada aviso resta según su gravedad, por cada 10 000 palabras, para que un libro
    largo y uno corto se comparen igual."""
    if not words:
        return 100
    penalty = sum(SCORE_WEIGHTS.get(i.level, 0) for i in report) * 10000 / words
    return max(0, min(100, round(100 - penalty)))


def export_report(report, path, title, score):
    """Guarda el informe para otra persona: .csv (para Excel en español: «;» y UTF-8 con BOM) o una página .html
    que se lee sin la app."""
    rows = [(i.level, str(i.page), i.title, i.problem, i.solution, i.before) for i in report]
    head = ("Gravedad", "Página", "Aviso", "Problema", "Solución", "Texto")
    if str(path).lower().endswith(".csv"):
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f, delimiter=";").writerows([head, *rows])
        return
    counts = collections.Counter(i.level for i in report)
    summary = " · ".join(f"{counts[level]} {level.lower()}" for level in LEVELS if counts[level]) or "Sin avisos"
    color = {"Grave": "#c62828", "Revisar": "#b26a00", "Menor": "#1f5fb4"}
    cells = "\n".join(f'<tr><td class="lvl" style="color:{color.get(level, "#333")}">{html.escape(level)}</td>'
                      + "".join(f"<td>{html.escape(c)}</td>" for c in rest) + "</tr>" for level, *rest in rows)
    page = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><title>Informe de calidad · {html.escape(title)}</title>
<style>
body {{ font: 15px/1.45 "Segoe UI", sans-serif; margin: 24px; color: #222; background: #fff; }}
h1 {{ font-size: 22px; margin: 0 0 4px; }} .muted {{ color: #666; margin: 0 0 16px; }}
.score {{ font-size: 18px; font-weight: 600; }}
table {{ border-collapse: collapse; width: 100%; }} th, td {{ border-bottom: 1px solid #ddd; padding: 6px 8px;
text-align: left; vertical-align: top; }} th {{ background: #f3f3f3; }} .lvl {{ font-weight: 600; white-space: nowrap; }}
</style></head><body>
<h1>Informe de calidad · {html.escape(title)}</h1>
<p class="muted"><span class="score">Nota {score}/100</span> · {html.escape(summary)}</p>
<table><tr>{"".join(f"<th>{h}</th>" for h in head)}</tr>
{cells}
</table></body></html>
"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)


def combine(parts, title):
    """Une varios tomos en un recopilatorio. parts: [(book, chapters, removed, breaks)] ya revisados.
    Cada tomo empieza con un capítulo con su título y su portada. Devuelve (book, chapters, removed, breaks)."""
    blocks, chapters, removed, breaks, candidates = [], [], [], [], []
    for book, part_chapters, part_removed, part_breaks in parts:
        offset = len(blocks) + 2  # título del tomo y su portada
        chapters.append((len(blocks), book.title))
        candidates.append(len(blocks))
        # sin portada, un bloque vacío que no se escribe: así todos los tomos se desplazan igual
        blocks += [Block("heading", 1, html.escape(book.title)), Block("image", 1, image=book.cover, keep=bool(book.cover))]
        blocks += book.blocks
        chapters += [(k + offset, t) for k, t in part_chapters]
        candidates += [k + offset for k in book.candidates]
        removed += [k + offset for k in part_removed]
        breaks += [k + offset for k in part_breaks]
    first = parts[0][0]
    merged = replace(first, title=title, blocks=blocks, candidates=candidates, volume="", skipped=[], toc=[])
    return merged, chapters, removed, breaks


# tipografías libres (OFL) en la carpeta fonts; Liberation Serif se parece a Times New Roman
FONTS = {"Literata": "literata", "Bitter": "bitter", "Liberation Serif": "liberation"}
FONT_DIR = ROOT / "fonts"  # en el .exe, junto a los módulos (--add-data fonts;fonts)


# «・» entre letras latinas: MuPDF lo busca en su letra latina de reserva, que no lo tiene, y sale un cuadro (Date A
# Live 14, el separador «※ ・ ※ ・ ※»). En la vista del EPUB va «·»; quien busque en ella su texto, igual
PREVIEW_CHARS = {"・": "·"}
PREVIEW_TABLE = str.maketrans(PREVIEW_CHARS)


def _svg_size(m):
    """<svg width="100%" height="100%" viewBox="0 0 W H"> con el tamaño W×H de su viewBox."""
    box = re.search(rb'viewBox="\s*[-\d.]+[\s,]+[-\d.]+[\s,]+([\d.]+)[\s,]+([\d.]+)', m[0])
    if not box:
        return m[0]
    tag = re.sub(rb'\swidth="100%"', b' width="' + box[1] + b'"', m[0])
    return re.sub(rb'\sheight="100%"', b' height="' + box[2] + b'"', tag)


def _preview_epub(path):
    """Bytes del EPUB arreglado para que MuPDF lo dibuje, o None si no hace falta: PREVIEW_CHARS cambiados y, en las
    páginas de maquetación fija (Kadokawa), el <svg> de la ilustración al 100 % con el tamaño de su viewBox: si no,
    MuPDF la dejaba pequeña en una esquina de la página."""
    with zipfile.ZipFile(path) as z:
        pages = {}
        for n in z.namelist():
            if n.lower().endswith((".xhtml", ".html", ".htm")):
                data = z.read(n)
                for old, new in PREVIEW_CHARS.items():
                    data = data.replace(old.encode(), new.encode())
                pages[n] = re.sub(rb"<svg\b[^>]*>", _svg_size, data)
        if all(data == z.read(n) for n, data in pages.items()):
            return None
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as copy:
            for info in z.infolist():
                data = pages.get(info.filename)
                copy.writestr(info, z.read(info) if data is None else data)  # con su compresión: «mimetype» primero
        return out.getvalue()


def open_pdf(path, jpx=None, memory=False):
    """Abre el PDF (o EPUB) para leerlo o dibujarlo. Una imagen JPEG 2000 que trae su propia paleta y el PDF
    marca /Indexed salía como ruido al dibujarla más pequeña que su tamaño (Eminence 7, las ilustraciones):
    MuPDF la reduce promediando los índices de la paleta como si fueran colores. Sin el /ColorSpace del PDF
    usa los colores del propio JPEG 2000. Solo en memoria: el archivo no cambia. doc.jpx: los objetos
    arreglados; jpx: esos mismos, ya buscados por otro proceso (buscarlos recorre todo el PDF: 0,23 s en la
    ventana con los 6347 objetos de Strange Grief 1). memory: leído entero a memoria; abierto del disco, Windows no
    deja mover ni borrar el archivo mientras la ventana lo enseña."""
    preview = _preview_epub(path) if str(path).lower().endswith(".epub") else None
    if preview:
        doc = pymupdf.open(stream=preview, filetype="epub")
    else:
        doc = pymupdf.open(stream=Path(path).read_bytes(), filetype="pdf") if memory and path else pymupdf.open(path)
    doc.jpx = []
    if doc.is_pdf and not doc.needs_pass:
        for xref in range(1, doc.xref_length()) if jpx is None else jpx:
            try:
                if jpx is None:
                    if doc.xref_get_key(xref, "Filter")[1] != "/JPXDecode":
                        continue
                    kind, value = doc.xref_get_key(xref, "ColorSpace")
                    if kind == "xref":
                        value = doc.xref_object(int(value.split()[0]), compressed=True)
                    # la paleta va en la cabecera
                    if "/Indexed" not in value or b"pclr" not in doc.xref_stream_raw(xref)[:4096]:
                        continue
                doc.xref_set_key(xref, "ColorSpace", "null")
                doc.jpx.append(xref)
            except Exception:  # Re Zero 3: una entrada de la tabla sin objeto detrás; el libro abre igual
                continue
    return doc


@registro.timed
def analyze(pdf_path, progress=None):
    """Lee el PDF (o un EPUB, que PyMuPDF compone en páginas) y lo devuelve como bloques, con los títulos de
    capítulo candidatos."""
    if str(pdf_path).lower().endswith(".epub"):  # su HTML tal cual: el libro sale igual, con lo que se cambie
        from lnc.motor import faithful
        return faithful.read_epub(pdf_path, progress)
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
        pages, page_infos = [], []  # page_infos: get_image_info de cada página, para no pedirlo dos veces
        for i, page in enumerate(doc):
            page_infos.append(page.get_image_info())
            pages.append(_rows(page, page_infos[-1]))
            if progress:
                progress(i + 1, 2 * n)
        pages = _strip_margins(pages, [page.rect.height for page in doc])
        if not any(pages):
            raise BookError(f"El {kind} no tiene texto (parece escaneado). Hace falta OCR, que no está soportado.")

        sizes = collections.Counter()  # tamaño de letra -> caracteres
        for rows in pages:
            for r in rows:
                sizes[r.size] += len(r.text)
        body = sizes.most_common(1)[0][0]
        # Títulos hechos imagen, por OCR. Con marcadores no: Mitsuha 7 ya los tiene y el OCR los leía peor
        found = []  # (página, caja, texto)
        if not doc.get_toc():
            candidates = [_image_lines(page, rows, infos, body) for page, rows, infos in zip(doc, pages, page_infos)]
            # La misma franja en muchas páginas es una cabecera o un logo, no un título: ni se lee
            spots = collections.Counter(tuple(round(v) for v in b) for boxes in candidates for b in boxes)
            found = [(i, b, text) for i, (page, boxes) in enumerate(zip(doc, candidates)) for b in boxes
                     if spots[tuple(round(v) for v in b)] <= 2 and (text := _image_title(page, b))]
        for (i, b, _), text in zip(found, _renumber([text for *_, text in found])):
            pages[i] = sorted(pages[i] + [Row(text, html.escape(text), b.x0, b.x1, b.y1, round(body * 1.5, 1), True)],
                              key=lambda r: r.y)
            # Sus trozos ya son texto: el guion centrado del título de dos líneas de Farming Life 2 (pág. 199) pasaba
            # por adorno de escena
            page_infos[i] = [info for info in page_infos[i] if not b.contains(pymupdf.Rect(info["bbox"]))]
        gaps = collections.Counter()
        indents = total = 0
        for rows in pages:
            normal = [r for r in rows if r.size == body]
            gaps.update(round(b.y - a.y) for a, b in zip(normal, normal[1:]) if 0 < b.y - a.y < body * 3)
            if normal:
                left = min(r.x0 for r in normal)
                total += len(normal)
                indents += sum(r.x0 > left + body * 0.8 for r in normal)
        line_gap = gaps.most_common(1)[0][0] if gaps else body * 1.2
        indent_style = indents > total * 0.05  # los párrafos se marcan con sangría
        # Título por tamaño o negrita, o porque el PDF lo marca: hay subtítulos del tamaño del texto
        # ("El lado de la bruja") que solo se distinguen por su marcador de nivel 2.
        bookmarks = collections.defaultdict(set)
        for _, title, p in doc.get_toc():
            if 1 <= p <= n and _key(title):
                bookmarks[p - 1].add(_key(title))
        for i, rows in enumerate(pages):
            normal = [r for r in rows if abs(r.size - body) < 0.5]
            left, right = min((r.x0 for r in normal), default=0), max((r.x1 for r in normal), default=0)
            for r in rows:
                key = _key(r.text)
                # The World's Strongest Witch: «Obtained Title: …» va en negrita algo más grande, pero con la sangría
                # del párrafo y sin centrar: es texto destacado. Los subtítulos van al margen o centrados
                emphasis = (normal and r.size < body * 1.3 and not KEYWORDS.match(r.text) and r.x0 > left + body * 0.8
                            and abs((r.x0 + r.x1) / 2 - (left + right) / 2) > (right - left) * 0.05)
                r.heading = (_is_heading(r, body) and not emphasis or any(
                    key == mark or (r.bold and len(key) >= 4 and key in mark) for mark in bookmarks[i])
                    or (r.bold and bool(BARE_PART.fullmatch(r.text.strip()))))  # apartado «2» (is_subpart)
                r.starts = len(key) >= 4 and any(mark.startswith(key) for mark in bookmarks[i])

        uses = collections.Counter(img[0] for page in doc for img in page.get_images())  # xref -> páginas
        # Primera página con un capítulo: lo anterior son preliminares (portadilla, créditos, logos)
        first_chapter = next((i for i, rows in enumerate(pages) if rows and not _is_toc(rows) and any(
            r.heading and KEYWORDS.match(r.text.strip(LABEL_DECOR)) for r in rows)), 0)  # sin capítulos: nada
        blocks, skipped = [], []
        heading_size = {}  # id del bloque de título -> tamaño de su letra: los subtítulos van menores
        para, short, last_text = None, False, ""
        toc = False  # la página anterior era el índice
        contents = []  # títulos del índice impreso
        repeated = ""  # título que la página anterior ya emitió junto a su ilustración
        follow = ""  # título de la portadilla anterior: la página siguiente lo repite antes del texto
        drawings = [page.get_drawings() for page in doc]  # una vez por página: _frames y _drawn
        frames = [_frames(page, d) for page, d in zip(doc, drawings)]
        repeats = collections.Counter(tuple(round(v) for v in b) for page_frames in frames for b in page_frames)
        frames = [[b for b in page_frames if repeats[tuple(round(v) for v in b)] <= max(3, n // 5)]
                  for page_frames in frames]
        digests, last_boxes = {}, []
        for i, (page, rows) in enumerate(zip(doc, pages)):
            num = i + 1
            if progress:
                progress(n + num, 2 * n)
            pending, repeated = repeated, ""
            # Eminence 7: tras la portadilla, la página repite etiqueta (pequeña) y nombre encima del texto
            if follow and rows and _key(rows[0].text) and _key(rows[0].text) in follow:
                lead = next((j for j, r in enumerate(rows) if abs(r.size - body) < 0.5), len(rows))
                lost = sum(_letters(r.text) for r in rows[:lead] if _key(r.text) not in follow)  # lo ya dicho no avisa
                if lost:
                    skipped.append((num, lost, "título repetido tras su portadilla, omitido"))
                rows = rows[lead:]
            follow = ""
            # Eminence 7: portadilla con el nombre arriba, «Chapter 1» enorme abajo y la marca del libro en letra
            # diminuta. La marca se quita y la etiqueta se une al nombre: eran tres capítulos con la repetición
            if any(r.heading for r in rows) and all(r.heading or r.size < body * 0.6 for r in rows):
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
            drawn = _drawn(page, drawings[i])
            before, last_boxes = last_boxes, [info["bbox"] for info in infos + drawn]  # las de la anterior: cabeceras
            images = _images(page, infos)
            # ponytail: solo ilustraciones a página completa; las pequeñas dentro del texto se descartan
            covered = sum(len(r.text) for r in rows) < 200 and _image_coverage(page, infos) > 0.5
            if covered and not headings:
                blocks.append(Block("image", num, image=_render(page, crop=True)))
                para = None
                continue
            # Portada de capítulo: la ilustración tapa el título (texto oculto) y la página siguiente lo repite.
            # Se emite el título y la ilustración; sin repetición, la imagen es un fondo decorativo y se descarta.
            if covered and len(headings) == len(rows) and i + 1 < n and _title(rows) == _title(pages[i + 1]):
                group = _first_group(rows)
                blocks.append(Block("heading", num, html.escape(" ".join(r.text for r in group)), rect=_rect(group)))
                blocks.append(Block("image", num, image=_render(page, crop=True)))
                para, repeated = None, _title(rows)
                continue
            if not rows:
                art = pymupdf.Rect()
                for info in infos:
                    if info["xref"] == 0 or uses[info["xref"]] <= 2:  # las que se repiten son fondo o adorno
                        art |= pymupdf.Rect(info["bbox"]) & page.rect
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
            if i < first_chapter and sum(len(r.text) for r in rows) < 200 and any(
                    share >= 0.02 and uses[xref] <= 2 for xref, share in images):
                blocks.append(Block("image", num, image=_render(page)))
                para = None
                continue
            heading_only = len(headings) == len(rows)
            if heading_only:
                kept = _first_group(rows)
                dropped = sum(_letters(r.text) for r in rows[len(kept):])
                if dropped:
                    skipped.append((num, dropped, "títulos repetidos de una página de título, omitidos"))
                rows = kept
            rows = _join_labels(rows)
            rows, notes = _footnotes(rows, body, page.rect.height)
            start = len(blocks)
            inside = {id(r): f for r in rows for f in frames[i]
                      if pymupdf.Point((r.x0 + r.x1) / 2, r.y - r.size * 0.35) in f}
            # Márgenes de cada recuadro: dentro, la sangría y la línea corta se miden respecto a él
            edges = {}
            for r in rows:
                if id(r) in inside and not r.heading:
                    key = id(inside[id(r)])
                    lo, hi = edges.get(key, (r.x0, r.x1))
                    edges[key] = (min(lo, r.x0), max(hi, r.x1))
            normal = [r for r in rows if not r.heading]
            # Ilustración con el texto de la novela encima: se guardan las dos cosas, la imagen tras el texto
            # de la página (es la escena que se lee ahí, Maryoku 5). El párrafo abierto sigue abierto, así que
            # su continuación se une a él aunque la imagen quede en medio.
            art = _illustration(images, uses) if normal else None
            left = min((r.x0 for r in normal), default=0)
            right = max((r.x1 for r in normal), default=0)
            prev = None
            ornaments = _ornaments(page, rows, infos + drawn, before)  # adornos-separador, de arriba abajo
            for r in rows:
                while ornaments and ornaments[0][0] < r.y:  # el adorno queda por encima de esta línea
                    info = ornaments.pop(0)[1]
                    if blocks and blocks[-1].kind != "break":  # guarda el adorno, por si se quiere el original
                        blocks.append(Block("break", num, image=_ornament_image(doc, page, info),
                                            rect=tuple(info["bbox"])))  # rect: el editor lo recuadra en la página
                    para = None
                # Las líneas en blanco nunca son separador de escena, en ningún libro: en Maryoku 2 el aire de un
                # subtítulo salía como ❖. Solo cuentan los símbolos y los adornos
                if SCENE_BREAK.fullmatch(r.text):  # solo símbolos: separador aunque vaya en letra de título (Mitsuha 6)
                    blocks.append(Block("break", num, r.html, rect=_rect([r])))  # guarda el texto original ("☆", "* * *")
                    para = None
                elif r.heading:
                    # Se une a la línea anterior si es el mismo título partido: mismo tamaño y pegada
                    # (un subtítulo justo debajo del capítulo queda más lejos, o lo abre un marcador).
                    if (prev is not None and prev.heading and abs(prev.size - r.size) < 0.5
                            and r.y - prev.y < 2 * r.size and not r.starts):
                        blocks[-1].html += " " + html.escape(r.text)
                        blocks[-1].rect = _rect([blocks[-1], r])  # el rectángulo abarca todas sus líneas
                    else:
                        # Psychology of Harem 2: «◆Capítulo 1: El Discurso»; el rombo es adorno, no título
                        blocks.append(Block("heading", num, html.escape(r.text.strip(HEADING_DECOR) or r.text),
                                            rect=_rect([r])))
                        heading_size[id(blocks[-1])] = r.size
                    para = None
                else:
                    framed = id(r) in inside
                    lo, hi = edges[id(inside[id(r)])] if framed else (left, right)
                    indented = r.x0 > lo + body * 0.8
                    # Línea centrada (carta, cartel, aviso): lejos de los dos márgenes y con el centro en el
                    # del texto. La última línea corta de un párrafo empieza en el margen: no cuenta.
                    width = hi - lo
                    centered = not framed and (width > 0 and r.x0 > lo + width * 0.1 and r.x1 < hi - width * 0.1
                                               and abs((r.x0 + r.x1) / 2 - (lo + hi) / 2) < width * 0.05)
                    # Entrar o salir de un recuadro siempre abre párrafo: el de dentro no se une al de fuera
                    switch = para is not None and (para.align == "frame") != framed
                    # Una viñeta abre línea solo en un recuadro: en la prosa, un ♡ al principio de línea sigue la frase
                    if para is None or indented or short or centered or switch or (framed and r.text[:1] in BULLETS):
                        new = True
                    elif prev is None:  # primera línea de la página: ¿sigue el párrafo anterior?
                        # Witch 1: el Afterword (título solo en imagen) empieza sin sangría en una página que el
                        # índice marca; unido, quedaba al final del capítulo anterior. Witch 1, pág. 11: con el título
                        # solo en imagen, el capítulo empieza arriba aunque lo anterior (créditos, «…chat with») acabe
                        # sin punto; con título de texto, lo de antes de él sí puede seguir el párrafo
                        marked = bool(bookmarks.get(num - 1))
                        new = (last_text.endswith(END_PUNCT) and (not indent_style or marked)
                               or marked and not any(x.heading for x in rows))
                    else:
                        new = r.y - prev.y > line_gap * 1.3
                    # Una minúscula sigue la frase; también tras «¡Gran escritor!"» (Psychology of Harem 2, pág. 300)
                    # y tras la coma del diálogo a la inglesa: «…a todos,"» / «dijo Sakura» (Kage 7, World Project)
                    if (new and para is not None and not switch and r.text[:1].islower()
                            and (not last_text.endswith(END_PUNCT) or re.search(r"[!?,][\"”»’)]*\s*$", last_text))):
                        new = False  # algunos PDF ponen con sangría el final de una frase sin acabar
                    if new:
                        para = Block("p", num, r.html, align="frame" if framed else "center" if centered else "",
                                     rect=_rect([r]))
                        blocks.append(para)
                    else:
                        para.html = _join(para.html, r.html)
                        if para.page == num:  # el recuadro, solo en la página donde empieza el párrafo
                            para.rect = _rect([para, r])
                    short = r.x1 < hi - (hi - lo) * 0.2
                    last_text = r.text
                prev = r
            if ornaments and blocks and blocks[-1].kind != "break":  # adorno al pie: la escena sigue en la siguiente
                blocks.append(Block("break", num, image=_ornament_image(doc, page, ornaments[0][1]),
                                    rect=tuple(ornaments[0][1]["bbox"])))
                para = None
            # Desde el párrafo que venía abierto de la página anterior: también puede llevar llamadas de esta
            lost = _attach_notes(blocks[max(start - 1, 0):], notes)
            if lost:
                blocks.append(Block("p", num, lost))
            if art:
                blocks.append(Block("image", num, image=_extract(doc, art)))
            # Imágenes que no entran solas, apuntadas como descartadas para poder recuperarlas en la
            # ventana: las de dentro del texto y el fondo de una página de título. Los fondos y barras
            # que se repiten en muchas páginas y las diminutas no: serían ruido.
            for xref, share in images:
                background = heading_only and covered and xref == images[0][0]
                if xref != art and share >= 0.02 and (uses[xref] <= 2 or background):
                    blocks.append(Block("image", num, image=_extract(doc, xref), keep=False))
            if pending:  # quitar el título repetido: ya salió con la ilustración de la página anterior
                k = next((k for k in range(start, len(blocks)) if blocks[k].kind == "heading"), None)
                if k is not None and _key(html.unescape(blocks[k].html)) == pending:
                    del blocks[k]

        if not any(b.kind in ("p", "heading") for b in blocks):
            raise BookError("No se encontró texto de la novela en el PDF (¿solo tiene el índice?).")

        if blocks and blocks[0].kind == "image" and blocks[0].page == 1:
            cover = blocks.pop(0).image
        else:
            cover = _render(doc[0], crop=True)

        # un marcador sin destino (página -1) haría un capítulo falso al principio
        outline = [(title, p) for level, title, p in doc.get_toc() if level == 1 and 1 <= p <= n]
        untitled = []  # (título quitado por no tener texto, bloque que lo seguía)
        if outline:
            chosen, inserted = set(), []
            for title, p in outline:
                k = next((k for k, b in enumerate(blocks) if b.kind == "heading" and b.page == p), None)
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
                               if info.get("xref") and uses[info["xref"]] <= 2 and info["bbox"][3] <= text_top  # EPUB: sin xref
                               and info["bbox"][2] - info["bbox"][0] > where.rect.width * 0.3), None)
                if banner:
                    title.image, title.rect = _extract(doc, banner["xref"]), tuple(banner["bbox"])
                    # la misma imagen, apuntada como ilustración de la página, sobraría
                    blocks[:] = [b for b in blocks if not (b.kind == "image" and b.page == title.page
                                                           and b.image == title.image)]
            # Marcadores incompletos: un título de capítulo en una página sin ningún marcador también cuenta.
            marked = {p for _, _, p in doc.get_toc()}
            chosen |= {id(b) for b in blocks if b.kind == "heading" and b.page not in marked
                       and KEYWORDS.match(html.unescape(b.html))}
            candidates = [k for k, b in enumerate(blocks) if id(b) in chosen]
        else:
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
        # Un título que el índice impreso nombra es un capítulo, aunque no lleve palabra clave ("Un caballero
        # al lado de Ischea"); los subtítulos ("El lado de…") no salen en el índice.
        keys = [_key(title) for title, _ in contents]
        candidates = sorted(set(candidates) | {k for k, b in enumerate(blocks) if b.kind == "heading" and any(
            _toc_match(_key(html.unescape(b.html)), key) for key in keys)})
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


# Tipografía de libro impreso, común a todos los estilos: partición de palabras (el idioma ya va en
# cada página), sin sangría tras un título, separador o ilustración, y sin líneas sueltas.
BASE_CSS = """body { margin: 0 4%; line-height: 1.5; }
p { margin: 0 0 0.4em; orphans: 2; widows: 2; -webkit-hyphens: auto; hyphens: auto; }
h1, h2 { -webkit-hyphens: none; hyphens: none; page-break-after: avoid; }
h1 .num, h1 .name { display: block; }
h2 { text-align: left; font-size: 1.15em; margin: 1.5em 0 1em; }  /* bajo un título centrado, se distingue de él */
p.brk { text-indent: 0; text-align: center; margin: 1em 0; }
hr.brk { border: 0; border-top: 1px solid #999999; width: 33%; margin: 1.2em auto; }
div.brk-gap { height: 1.5em; }
div.brk-img { text-align: center; margin: 1em 0; }
div.brk-img img { height: 1.4em; }
svg.brk-icono { vertical-align: middle; max-width: 80%; }
h1 + p, h2 + p, p.brk + p, hr.brk + p, div.brk-gap + p, div.brk-img + p, div.img + p { text-indent: 0; }
div.img { text-align: center; margin: 0; page-break-before: always; page-break-after: always; }
div.img img { max-width: 100%; max-height: 95vh; }
h1.imagen { border: 0; padding: 0; text-align: center; }
h1.imagen img { max-width: 100%; }
h1.toc { text-align: center; }
ol.toc, ol.toc ol { list-style: none; margin: 0; }
ol.toc { padding: 0; }
ol.toc ol { padding-left: 1em; margin-left: 0.4em; border-left: 1px solid #999999; font-size: 0.9em; }  /* subtítulos colgados de su capítulo */
ol.toc li { margin: 0.35em 0; }
ol.toc a { text-decoration: none; color: inherit; }
p.credits { text-indent: 0; text-align: center; margin: 0.6em 0; }
p.center { text-indent: 0; text-align: center; }
p.right { text-indent: 0; text-align: right; }
small.sc { font-size: 1em; font-variant: small-caps; }
img.icono { height: 1em; vertical-align: -0.15em; }
div.marco { border: 3px double #777777; padding: 0.5em 0.9em; margin: 1em 0; font-family: sans-serif;
  font-size: 0.95em; }
div.marco p { text-indent: 0; margin: 0.3em 0; text-align: left; }
div.marco p.center { text-align: center; }
div.marco p.right { text-align: right; }
.lista { margin: 0.6em 0; padding-left: 1.8em; }
.lista li { text-indent: 0; margin: 0.2em 0; }
div.marco p.sub { padding-left: 1.3em; }
div.marco p.head { margin-top: 0.6em; }
div.marco.juego { border: 0; border-radius: 5px; background-color: #000000; box-shadow: 0 0 10px 1px #00219b;
  color: #ffffff; padding: 0.6em 1.2em; }
div.marco.juego p { text-shadow: -1px 0 10px #004fff, -1px 0 6px #002775; }
div.marco.carta { border: 1px solid #b9a77f; border-radius: 3px; background-color: #fbf6e9; color: #3a3226;
  font-family: serif; font-style: italic; }
div.marco.nota { border: 0; border-left: 4px solid #8a8a8a; background-color: #f2f2f2; color: #333333;
  font-size: 0.85em; }
div.marco.cita { border: 0; border-top: 1px solid #999999; border-bottom: 1px solid #999999; font-family: serif;
  font-size: 1.1em; font-style: italic; }
div.marco.cita p { text-align: center; }
table.tabla { width: 100%; table-layout: fixed; border-collapse: collapse; margin: 0; }
table.tabla td, table.tabla th { border: 1px solid #888888; padding: 0.2em 0.4em; text-align: left;
  vertical-align: top; text-indent: 0; font-size: 0.95em; }
table.tabla th { background-color: #eeeeee; font-weight: bold; }
p.status { text-indent: 0; text-align: center; font-family: sans-serif; font-size: 0.9em; margin: 0.8em 8%;
  padding: 0.4em; border: 1px solid #888888; }
p.status + p.status { margin-top: -0.85em; border-top: 0; }
span.min { font-size: 0.8em; color: #777777; }
a.nref { font-size: 0.75em; vertical-align: super; line-height: 0; text-decoration: none; }
.nota { font-size: 0.85em; margin-top: 1.5em; }
.nota p { text-indent: 0; }
ol.notes { list-style: none; margin: 0; padding: 0; font-size: 0.9em; }
ol.notes li { margin: 0 0 0.8em; }
ol.notes p { text-indent: 0; }
ol.notes a { text-decoration: none; font-weight: bold; }
div.tp-img { text-align: center; margin: 0; page-break-after: always; }
div.tp-img img { max-width: 100%; max-height: 95vh; }
h1.tp-title { text-align: center; font-size: 1.6em; margin: 1.5em 0 0.3em; border: 0; }
h1.tp-title .tp-sub { display: block; font-size: 0.7em; font-weight: normal; margin-top: 0.3em; }
p.tp-vol { text-indent: 0; text-align: center; font-size: 1.15em; margin: 0 0 1.5em; }
div.tp-credits p { text-indent: 0; text-align: center; margin: 0.2em 0; }
div.tp-credits p.gap { margin-top: 1em; }
rt { font-size: 0.6em; }
div.logo { text-align: center; margin-top: 30%; }
div.logo img { width: 54%; }
/* Kindle: alto de línea mínimo y sin «no partir dentro», que deja páginas en blanco */
@media amzn-kf8 { h1, h2 { line-height: 1.2; page-break-inside: auto; } }
@media amzn-mobi { h1 { font-size: xx-large; } h2 { font-size: x-large; } }
"""
# Lo que el editor escribe con clases propias (versalitas, recuadro, centrar, listas): un EPUB de entrada no trae sus
# reglas, y con su aspecto original el escritor fiel las añade solo si un texto cambiado las usa
MARKUP_CSS = "".join(rule.strip() + "\n" for rule in re.findall(r"[^{}]+\{[^}]*\}", BASE_CSS)
                     if re.match(r"\s*(?:p\.center|p\.right|small\.sc|img\.icono|div\.marco|\.lista|table\.tabla)\b",
                                 rule))
MARKUP_CLASS = re.compile(r'class="(?:[^"]* )?(?:sc|center|right|marco|icono|lista|tabla)(?: [^"]*)?"')
STYLES = {  # nombre en la ventana -> CSS propio del estilo
    "Clásico": """body { font-family: serif; }
p { text-indent: 1.5em; text-align: justify; }
h1 { text-align: center; font-size: 1.4em; margin: 2em 0 1em; }
h1 .num { font-size: 0.7em; font-weight: normal; }
""",
    "Moderno": """body { font-family: sans-serif; }
p { text-indent: 0; text-align: left; margin-bottom: 0.8em; }
h1 { text-align: left; font-size: 1.3em; margin: 1.5em 0 1em; }
h1 .num { font-size: 0.65em; font-weight: normal; text-transform: uppercase; letter-spacing: 0.1em; color: #666666; }
""",
    "Novela ligera": """body { font-family: serif; }
p { text-indent: 1.5em; text-align: justify; }
h1 { text-align: center; font-size: 1.25em; margin: 12% 0 1.2em; padding-bottom: 0.5em; border-bottom: 1px solid #999999; }
h1 .num { font-size: 0.8em; font-weight: normal; font-variant: small-caps; letter-spacing: 0.15em; }
h1 .name { font-size: 1.2em; margin-top: 0.3em; }
h1 .name.long { font-size: 1em; }
p.brk { font-size: 1.2em; }
""",
}
ORIGINAL = "Original"  # estilo de un EPUB de entrada (faithful): su CSS tal cual
SEPARATORS = {"Novela ligera": "❖"}  # separador de escena; el resto usa "* * *"
# En la ventana, desplegable "Separador"; editable: un texto que no es de la lista se usa tal cual (_separator)
# «Icono del original»: el adorno dibujado, como silueta SVG del color del texto; «Icono propio»: una imagen elegida
SEPARATOR_CHOICES = ["Según el estilo", "Icono del original", "Imagen del original", "Icono propio", "* * *", "❖", "✦",
                     "⁂", "◆ ◆ ◆", "※ ・ ※ ・ ※", "~", "Línea", "Espacio en blanco"]
CHAPTER_NUMBER = re.compile(  # "Capítulo 3: Nombre" -> número y nombre, para el inicio de capítulo
    r"((?:cap[ií]tulo|chapter|pr[oó]logo|prologue|ep[ií]logo|epilogue|interludio|interlude|parte|part"
    r"|historia (?:paralela|adicional|corta))(?: [\w.]+)?)\s*[:.\-–—]\s*(.+)", re.I)


def _chapter_heading(title):
    """<h1> de un capítulo: si empieza por "Capítulo 3:" o similar, número y nombre en dos líneas. Con formato
    (<i>), solo si cada parte cierra sus etiquetas."""
    m = CHAPTER_NUMBER.fullmatch(title)
    if not m or not (_balanced(m.group(1)) and _balanced(m.group(2))):
        return f"<h1>{title}</h1>"
    name = "name long" if len(html.unescape(m.group(2))) > 45 else "name"  # los nombres largos, algo menores
    return f'<h1><span class="num">{m.group(1)}</span> <span class="{name}">{m.group(2)}</span></h1>'

CONTAINER = """<?xml version="1.0" encoding="utf-8"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
<rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles>
</container>
"""


def _xhtml(title, body, lang, epub2=False, kind=None, css="style.css"):
    """Página XHTML del libro. epub2: XHTML 1.1, como pide EPUB 2 (sin <meta charset> ni lang, que no existen en él).
    kind: (frontmatter|bodymatter|backmatter, epub:type, role) de EPUB 3: el lector y el lector de pantalla saben
    qué es la página (prólogo, notas…). El contenido va en un <section> con el nombre de su título."""
    if kind and not epub2:
        matter, etype, role = kind
        label = ' aria-labelledby="titulo"' if 'id="titulo"' in body else f' aria-label="{html.escape(title)}"'
        attrs = (f' epub:type="{etype}"' if etype else "") + (f' role="{role}"' if role else "") + label
        body = f"<section{attrs}>\n{body}\n</section>"
        return _xhtml(title, body, lang, css=css).replace("<body>", f'<body epub:type="{matter}">', 1)
    head = (('<!DOCTYPE html PUBLIC "-//W3C//DTD XHTML 1.1//EN" "http://www.w3.org/TR/xhtml11/DTD/xhtml11.dtd">\n'
             f'<html xmlns="http://www.w3.org/1999/xhtml" xml:lang="{lang}">\n'
             '<head><meta http-equiv="Content-Type" content="text/html; charset=utf-8"/>') if epub2 else
            ('<!DOCTYPE html>\n<html xmlns="http://www.w3.org/1999/xhtml" xmlns:epub="http://www.idpf.org/2007/ops"'
             f' lang="{lang}" xml:lang="{lang}">\n<head><meta charset="utf-8"/>'))
    return ('<?xml version="1.0" encoding="utf-8"?>\n' + head
            + f'<title>{html.escape(BAD_XML.sub("", title))}</title>'
            f'<link rel="stylesheet" type="text/css" href="{css}"/></head>\n'
            f'<body>\n{BAD_XML.sub("", body)}\n</body>\n</html>\n')  # un carácter de control rompe el XML


def page_shell(title, lang="es", is_chapter=True):
    """(antes, después) del texto en la página de una sección de write_epub (EPUB 3): lo que el editor enseña y deja
    cambiar en «Código HTML». Un capítulo lleva su <h1 id="titulo">, y su <section> se nombra con él."""
    tail = ' id="titulo"' if is_chapter else ""
    mark = ""  # uso privado: BAD_XML quitaría un carácter de control
    before, after = _xhtml(title, mark + tail, lang, False, _section_kind(title, is_chapter)).split(mark)
    return before, after[len(tail):]


def set_shell(book, k, shell):
    """Cabecera editada (Block.shell) de la sección que empieza en el bloque k; () vuelve a la de siempre. Lista
    nueva: la de antes sigue en el deshacer de la ventana."""
    book.blocks = list(book.blocks)
    book.blocks[k] = replace(book.blocks[k], shell=tuple(shell))


KOBO_BLOCK = re.compile(r"(<(p|h1|h2)\b[^>]*>)(.*?)(</\2>)", re.S)


def _sentences(text):
    """Trozos de text, cada uno una frase con su espacio final: juntos dan text sin cambios."""
    return [s for s in re.findall(r"[^.!?…]*(?:[.!?…]+[»\"”’)\]]*\s*|$)", text) if s]


def _kepub(xhtml):
    """Sección en formato Kobo (KEPUB): cada frase en un koboSpan, con el que el Kobo cuenta páginas,
    tiempo de lectura y subraya, y el cuerpo en los div que espera su motor (como kepubify).
    Solo se envuelven nodos de texto: las etiquetas quedan igual y el anidado sigue siendo válido."""
    paragraph = 0

    def wrap(m):
        nonlocal paragraph
        paragraph += 1
        n, out = 0, []
        for piece in re.split(r"(<[^>]+>)", m[3]):
            if piece.startswith("<") or not piece.strip():
                out.append(piece)
                continue
            for s in _sentences(piece):
                n += 1
                out.append(f'<span class="koboSpan" id="kobo.{paragraph}.{n}">{s}</span>')
        return m[1] + "".join(out) + m[4]

    body = KOBO_BLOCK.sub(wrap, xhtml)
    body = re.sub(r"(<body[^>]*>)\n?", r'\1' + "\n" + '<div id="book-columns"><div id="book-inner">' + "\n", body, count=1)
    return body.replace("\n</body>", "\n</div></div>\n</body>", 1)


ICON_HEIGHT = 1.3     # em: alto de un separador hecho icono
ICON_MAX_WIDTH = 12.0  # em: tope de ancho para separadores muy alargados (rayas)


@functools.lru_cache(maxsize=64)  # el mismo adorno se repite en todo el libro
def trace_svg(data, size=128):
    """Silueta vectorial de un adorno (separador dibujado o imagen propia, PNG o JPG): sin el fondo (transparente, o
    el de las esquinas, también en degradado), sin motas sueltas, recortada y en currentColor (el color del texto,
    también en modo oscuro del lector), con hasta 3 niveles de tono acumulados por fill-opacity, curvas suaves (Q) y
    esquinas nítidas (L). "" si la imagen no se lee o no hay figura."""
    try:
        pix = pymupdf.Pixmap(data)
        if pix.width <= 0 or pix.height <= 0:
            return ""
        if pix.colorspace and pix.colorspace.n not in (1, 3):  # CMYK, paleta
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
        # un adorno pequeño en un lienzo enorme (kugiri.jpg: 95×2048 casi todo blanco) se escalaba entero y perdía
        # las rayas finas: se recorta a lo que no es fondo, a resolución original, y se traza el recorte
        gray = pymupdf.Pixmap(pymupdf.csGRAY, pix)
        box = _content_box(gray)
        if box:
            x0, y0, x1, y1 = box
            n, s, gw = gray.n, gray.samples, gray.width
            crop = b"".join(s[(y * gw + x0) * n:(y * gw + x1) * n] for y in range(y0, y1))
            return trace_svg(pymupdf.Pixmap(pymupdf.csGRAY, x1 - x0, y1 - y0, crop, gray.alpha).tobytes("png"), size)
        orig_w, orig_h = pix.width, pix.height
        # trabajar a más resolución en adornos pequeños conserva rayas finas y esquinas con precisión subpíxel
        out_scale = min(size / max(orig_h, 1), size * 6 / max(orig_w, 1), 4.0)
        work_h = max(size * 2, 128)
        work_scale = max(min(work_h / max(orig_h, 1), size * 6 / max(orig_w, 1), 6.0), min(out_scale, 1.0))
        max_pixels = 85_000  # tope de píxeles aplicado al final y siempre para que sea rápido en Python puro
        if orig_w * work_scale * orig_h * work_scale > max_pixels:
            work_scale = math.sqrt(max_pixels / max(orig_w * orig_h, 1))
        target_w = max(1, round(orig_w * work_scale))
        target_h = max(1, round(orig_h * work_scale))
        while target_w * target_h > max_pixels and (target_w > 1 or target_h > 1):
            if target_w >= target_h and target_w > 1:
                target_w -= 1
            elif target_h > 1:
                target_h -= 1
            else:
                break
        # pasar a gris (con su alfa) antes de escalar ahorra memoria y acelera el remuestreo de MuPDF
        pix_orig = pymupdf.Pixmap(pymupdf.csGRAY, pix)
        if orig_w * orig_h > max_pixels or abs(work_scale - 1) > 0.05:
            pix = pymupdf.Pixmap(pix_orig, target_w, target_h, None)
        else:
            pix = pix_orig
    except Exception:
        return ""
    w, h, samples = pix.width, pix.height, pix.samples
    total = w * h
    sx = out_scale * orig_w / w
    sy = out_scale * orig_h / h
    actual_scale = w / max(orig_w, 1)
    upscaled = w > orig_w or h > orig_h

    if pix.alpha:
        gray_pre = samples[0::2]
        alpha = samples[1::2]
        has_alpha = min(alpha) < 128
    else:
        gray_pre = samples
        alpha = None
        has_alpha = False

    solid_dark = False
    if has_alpha:
        # alfa de fondo a partir de la mediana de las 4 esquinas (descarta fondos semitransparentes)
        bg_alpha = sorted((alpha[0], alpha[w - 1], alpha[(h - 1) * w], alpha[total - 1]))[1]
        if bg_alpha > 0:
            shift_lut = bytes(0 if a <= bg_alpha else a - bg_alpha for a in range(256))
            sig = alpha.translate(shift_lut)
            sig_orig = pix_orig.samples[1::2].translate(shift_lut) if upscaled else sig
        else:
            sig = alpha
            sig_orig = pix_orig.samples[1::2] if upscaled else alpha
        # PNG con transparencia: umbral mínimo bajo para no perder rayas finas antialias, combinado con media altura
        # local para que los bordes de figuras sólidas corten al ~50 % y no engorden al agrandar la imagen
        counts = [sig.count(i) for i in range(256)]
        cut = max(24, min(52, _otsu(counts) // 3))
        if max(sig) < cut:
            return ""
    else:
        # fondo opaco (también en degradado): distancia al fondo bilineal de las 4 esquinas y tono normalizado
        far, tone = _opaque_far_tone(gray_pre, w, h)
        counts = [far.count(i) for i in range(256)]
        # mitad de Otsu como piso: conserva líneas finas y rellenos grises medios dejando fuera el ruido del fondo
        cut = max(_otsu(counts) // 2, 28)
        if max(far) <= cut:
            # imagen uniformemente oscura (p. ej. raya 400×2 o 2000×1 recortada sin margen): toda la imagen es tinta
            if max(gray_pre) < 128 and (pix.alpha or max(orig_w, orig_h) >= 8 * min(orig_w, orig_h)):
                solid_dark = True
            else:
                return ""
        sig = far
        if not solid_dark:
            if upscaled:
                orig_gray = pix_orig.samples[0::2] if pix_orig.alpha else pix_orig.samples
                sig_orig = _opaque_far_tone(orig_gray, orig_w, orig_h)[0]
            else:
                sig_orig = far

    if solid_dark:
        fg = bytearray([1] * total)
        tone = bytearray(255 - g for g in gray_pre)
    else:
        # máximos y mínimos locales 3×3 a resolución original (escalados igual que la imagen) para media altura:
        # con picos sólidos (~255) corta en ~54 % (borde exacto tras interpolar); en rayas subpíxel (<1 px) baja a
        # ~36-40 % porque el remuestreo atenúa picos de 1 px; en interiores (lmin >= cut) no recorta rellenos claros
        sw, sh = (orig_w, orig_h) if upscaled else (w, h)
        lmax_b, lmin_b = _local_extrema(sig_orig, sw, sh)
        if upscaled:
            lmax = pymupdf.Pixmap(pymupdf.Pixmap(pymupdf.csGRAY, sw, sh, lmax_b, 0), w, h, None).samples
            lmin = pymupdf.Pixmap(pymupdf.Pixmap(pymupdf.csGRAY, sw, sh, lmin_b, 0), w, h, None).samples
        else:
            lmax, lmin = lmax_b, lmin_b
        half_lut = bytes(max(cut, int(m * (0.34 + 0.20 * (m / 255.0) ** 2))) for m in range(256))
        thresh = lmax.translate(half_lut)

        fg = bytearray(total)
        if has_alpha:
            # el tono es la oscuridad del color des-premultiplicado usando el alfa real de MuPDF
            tone = bytearray(total)
            for i in range(total):
                s = sig[i]
                if s >= cut and (lmin[i] >= cut or s >= thresh[i]):
                    fg[i] = 1
                    a = alpha[i]
                    lum = (gray_pre[i] * 255 + (a >> 1)) // a
                    tone[i] = 0 if lum >= 255 else 255 - lum
        else:
            for i in range(total):
                s = sig[i]
                if s > cut and (lmin[i] > cut or s >= thresh[i]):
                    fg[i] = 1

    fg = _without_specks(_bridge_diagonals(fg, w), w, h)
    # caja ajustada a la figura
    x0, y0, x1, y1 = w, h, 0, 0
    for y in range(h):
        base = y * w
        row = fg[base:base + w]
        if any(row):
            if y < y0:
                y0 = y
            y1 = y + 1
            first = row.find(1)
            if first < x0:
                x0 = first
            last = row.rfind(1) + 1
            if last > x1:
                x1 = last
    if x0 >= x1 or y0 >= y1:
        return ""

    layers = _tone_layers(fg, tone, w, h, x0, y0, x1, y1, actual_scale)
    # tolerancia en rejilla equivalente a ~0,85 unidades del viewBox final: elimina escalones del reescalado y
    # mantiene pocos nodos sin redondear esquinas ni perder curvas finas
    tol = max(0.85, min(2.4, 0.85 / max(max(sx, sy), 0.1)))
    corner_min = max(2, min(4, round(actual_scale) + 1))
    svg_paths = []
    for mask, op in layers:
        d = _trace_mask(mask, w, h, x0, y0, x1, y1, sx, sy, tol, corner_min)
        if d:
            svg_paths.append((d, op))
    if not svg_paths:
        return ""
    vw = _num((x1 - x0) * sx)
    vh = _num((y1 - y0) * sy)
    if len(svg_paths) == 1:
        # un solo tono: exactamente un <path> sin fill-opacity, igual que antes
        body = f'<path fill="currentColor" fill-rule="evenodd" d="{svg_paths[0][0]}"/>'
    else:
        parts = []
        for d, op in svg_paths:
            op_str = "1" if op is None or op >= 0.995 else f"{op:.2f}".rstrip("0").rstrip(".")
            parts.append(f'<path fill="currentColor" fill-opacity="{op_str}" fill-rule="evenodd" d="{d}"/>')
        body = "".join(parts)
    return f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {vw} {vh}">{body}</svg>'


def _opaque_far_tone(gray, w, h):
    """Distancia al fondo bilineal de las 4 esquinas (far) y oscuridad normalizada (tone) para una imagen en gris."""
    total = w * h
    if w >= 4 and h >= 4:
        c00 = (gray[0] + gray[1] + gray[w] + gray[w + 1]) * 0.25
        c10 = (gray[w - 2] + gray[w - 1] + gray[2 * w - 2] + gray[2 * w - 1]) * 0.25
        c01 = (gray[(h - 2) * w] + gray[(h - 2) * w + 1] + gray[(h - 1) * w] + gray[(h - 1) * w + 1]) * 0.25
        c11 = (gray[(h - 1) * w - 2] + gray[(h - 1) * w - 1] + gray[total - 2] + gray[total - 1]) * 0.25
    else:
        c00, c10, c01, c11 = float(gray[0]), float(gray[w - 1]), float(gray[(h - 1) * w]), float(gray[total - 1])
    if max(c00, c10, c01, c11) - min(c00, c10, c01, c11) <= 4.0:
        # fondo uniforme (caso habitual): tablas de 256 entradas en C con bytes.translate
        bg = (c00 + c10 + c01 + c11) * 0.25
        max_span = max(bg, 255.0 - bg, 1.0)
        far_lut = bytes(min(255, int(abs(g - bg))) for g in range(256))
        tone_lut = bytes(min(255, int(abs(g - bg) * 255.0 / max_span + 0.5)) for g in range(256))
        return gray.translate(far_lut), gray.translate(tone_lut)
    steps = [x / max(w - 1, 1) for x in range(w)]
    far = bytearray(total)
    tone = bytearray(total)
    inv_h = 1.0 / max(h - 1, 1)
    for y in range(h):
        v = y * inv_h
        left = c00 + (c01 - c00) * v
        right = c10 + (c11 - c10) * v
        span = right - left
        base = y * w
        row = gray[base:base + w]
        for x in range(w):
            bg = left + span * steps[x]
            d = abs(row[x] - bg)
            far[base + x] = 255 if d >= 255 else int(d)
            max_span = bg if bg >= 127.5 else 255.0 - bg
            if max_span < 1.0:
                max_span = 1.0
            ti = int(d * 255.0 / max_span + 0.5)
            tone[base + x] = 255 if ti >= 255 else ti
    return bytes(far), bytearray(tone)


def _local_extrema(buf, w, h):
    """Máximo y mínimo en vecindad 3×3 (radio 1) de un plano de bytes, por pasada separable en C con map(max/min)."""
    total = w * h
    if w > 1:
        left = bytearray(total)
        right = bytearray(total)
        left[1:] = buf[:-1]
        right[:-1] = buf[1:]
        for y in range(h):
            b = y * w
            left[b] = buf[b]
            right[b + w - 1] = buf[b + w - 1]
        hmax = bytes(map(max, left, buf, right, strict=True))
        hmin = bytes(map(min, left, buf, right, strict=True))
    else:
        hmax = hmin = buf
    if h > 1:
        omax = bytes(map(max, hmax[:w] + hmax[:-w], hmax, hmax[w:] + hmax[-w:], strict=True))
        omin = bytes(map(min, hmin[:w] + hmin[:-w], hmin, hmin[w:] + hmin[-w:], strict=True))
    else:
        omax, omin = hmax, hmin
    return omax, omin


def _tone_layers(fg, tone, w, h, x0, y0, x1, y1, scale):
    """Clasifica la tinta de fg en 1 a 3 niveles de tono acumulados [(mask, opacity), ...].
    Solo crea un nivel adicional si tiene zonas interiores gruesas (descarta el borde antialias) y área relevante."""
    # histograma de píxeles interiores localmente planos o en cresta (excluye rampas antialias)
    flat_hist = [0] * 256
    fg_area = 0
    for y in range(y0, y1):
        base = y * w
        for x in range(x0, x1):
            i = base + x
            if not fg[i]:
                continue
            fg_area += 1
            if x > x0 and x + 1 < x1 and y > y0 and y + 1 < y1:
                if fg[i - 1] and fg[i + 1] and fg[i - w] and fg[i + w]:
                    if abs(tone[i + 1] - tone[i - 1]) <= 28 and abs(tone[i + w] - tone[i - w]) <= 28:
                        flat_hist[tone[i]] += 1
    n_flat = sum(flat_hist)
    if n_flat < 16 or fg_area < 24:
        return [(fg, None)]

    # probar 2 niveles con Otsu sobre los píxeles planos
    t1 = _otsu(flat_hist)
    n1 = sum(flat_hist[:t1 + 1])
    n2 = n_flat - n1
    if n1 < n_flat * 0.04 or n2 < n_flat * 0.04:
        return [(fg, None)]
    m1 = sum(v * c for v, c in enumerate(flat_hist[:t1 + 1])) / n1
    m2 = sum(v * c for v, c in enumerate(flat_hist[t1 + 1:], t1 + 1)) / n2
    if m2 - m1 < 48.0:
        return [(fg, None)]

    # comprobar si hay un 3.er tono bien separado (k-means 1D sobre el histograma de 256 entradas)
    means = [m1, m2]
    thresholds = [t1]
    sse2 = (sum(c * (v - m1) ** 2 for v, c in enumerate(flat_hist[:t1 + 1]))
            + sum(c * (v - m2) ** 2 for v, c in enumerate(flat_hist[t1 + 1:], t1 + 1)))
    c1, c2, c3 = m1, 0.5 * (m1 + m2), m2
    for _ in range(8):
        b1 = int(0.5 * (c1 + c2))
        b2 = int(0.5 * (c2 + c3))
        s1 = sum(flat_hist[:b1 + 1])
        s2 = sum(flat_hist[b1 + 1:b2 + 1])
        s3 = n_flat - s1 - s2
        if not (s1 and s2 and s3):
            break
        c1 = sum(v * c for v, c in enumerate(flat_hist[:b1 + 1])) / s1
        c2 = sum(v * c for v, c in enumerate(flat_hist[b1 + 1:b2 + 1], b1 + 1)) / s2
        c3 = sum(v * c for v, c in enumerate(flat_hist[b2 + 1:], b2 + 1)) / s3
    else:
        b1 = int(0.5 * (c1 + c2))
        b2 = int(0.5 * (c2 + c3))
        s1 = sum(flat_hist[:b1 + 1])
        s2 = sum(flat_hist[b1 + 1:b2 + 1])
        s3 = n_flat - s1 - s2
        if (s1 >= n_flat * 0.04 and s2 >= n_flat * 0.04 and s3 >= n_flat * 0.04
                and c2 - c1 >= 44.0 and c3 - c2 >= 44.0):
            sse3 = (sum(c * (v - c1) ** 2 for v, c in enumerate(flat_hist[:b1 + 1]))
                    + sum(c * (v - c2) ** 2 for v, c in enumerate(flat_hist[b1 + 1:b2 + 1], b1 + 1))
                    + sum(c * (v - c3) ** 2 for v, c in enumerate(flat_hist[b2 + 1:], b2 + 1)))
            if sse3 < sse2 * 0.45:
                means = [c1, c2, c3]
                thresholds = [b1, b2]

    # construir capas acumuladas y validar que cada nivel más claro tenga zonas gruesas (no un halo antialias)
    erode_r = max(1, min(3, round(scale * 0.75)))
    erode_rw = erode_r * w
    while len(means) > 1:
        masks = [fg]
        for th in thresholds:
            prev = masks[-1]
            cur = bytearray(len(fg))
            for y in range(y0, y1):
                base = y * w
                for x in range(x0, x1):
                    i = base + x
                    # Otsu y k-means incluyen el bin th en la clase clara (hist[:th+1]); la oscura es estrictamente > th
                    if prev[i] and tone[i] > th:
                        cur[i] = 1
            masks.append(_without_specks(cur, w, h))
        drop = -1
        for k in range(len(means) - 1):
            lower, upper = masks[k], masks[k + 1]
            band_area = 0
            thick_area = 0
            for y in range(y0, y1):
                base = y * w
                can_y = y - erode_r >= y0 and y + erode_r < y1
                for x in range(x0, x1):
                    i = base + x
                    if lower[i] and not upper[i]:
                        band_area += 1
                        if can_y and x - erode_r >= x0 and x + erode_r < x1:
                            if (lower[i - 1] and not upper[i - 1]
                                    and lower[i + 1] and not upper[i + 1]
                                    and lower[i - w] and not upper[i - w]
                                    and lower[i + w] and not upper[i + w]
                                    and lower[i - erode_r] and not upper[i - erode_r]
                                    and lower[i + erode_r] and not upper[i + erode_r]
                                    and lower[i - erode_rw] and not upper[i - erode_rw]
                                    and lower[i + erode_rw] and not upper[i + erode_rw]):
                                thick_area += 1
            if band_area < fg_area * 0.04 or thick_area < max(10, fg_area * 0.015):
                drop = k
                break
        if drop < 0:
            # la capa más oscura puede ser fina (contorno), solo se le exige área mínima relevante
            top_area = masks[-1].count(1)
            if top_area < max(12, fg_area * 0.03):
                drop = len(means) - 2
        if drop < 0:
            break
        # fundir el nivel descartado con su vecino y recalcular su media real en el histograma
        thresholds.pop(drop)
        if not thresholds:
            return [(fg, None)]
        th = thresholds[0]
        s1 = sum(flat_hist[:th + 1])
        s2 = n_flat - s1
        if not s1 or not s2:
            return [(fg, None)]
        m1 = sum(v * c for v, c in enumerate(flat_hist[:th + 1])) / s1
        m2 = sum(v * c for v, c in enumerate(flat_hist[th + 1:], th + 1)) / s2
        if m2 - m1 < 48.0:
            return [(fg, None)]
        means = [m1, m2]

    # opacidades compuestas sin costuras: a_k = op_k + a_{k-1} * (1 - op_k) => op_k = 1 - (1 - a_k) / (1 - a_{k-1})
    alphas = [max(0.12, min(1.0, m / 255.0)) for m in means]
    if means[-1] >= 215.0:  # el tono más oscuro casi negro se lleva a opacidad 1 (contorno nítido)
        alphas[-1] = 1.0
    result = []
    prev_a = 0.0
    for mask, target_a in zip(masks, alphas):
        if prev_a >= 0.995:
            break
        op = 1.0 if target_a >= 0.995 else max(0.05, min(1.0, 1.0 - (1.0 - target_a) / (1.0 - prev_a)))
        result.append((mask, op))
        prev_a = target_a
    if len(result) <= 1:
        return [(fg, None)]
    return result


def _trace_mask(fg, w, h, x0, y0, x1, y1, sx, sy, tol, corner_min=2):
    """Recorre los bordes de la máscara fg como lazos cerrados, limpia escalones sin comerse esquinas, simplifica y
    emite el atributo d de un <path> con rectas (L) en esquinas y curvas cuadráticas (Q) en tramos curvos."""
    # aristas dirigidas con la figura a la derecha (horario fuera, antihorario en huecos)
    out = collections.defaultdict(list)
    for y in range(y0, y1):
        base = y * w
        row = fg[base:base + w]
        up = fg[base - w:base] if y > y0 else None
        dn = fg[base + w:base + 2 * w] if y + 1 < y1 else None
        for x in range(x0, x1):
            if not row[x]:
                continue
            if up is None or not up[x]:
                out[(x, y)].append((x + 1, y))
            if x + 1 >= x1 or not row[x + 1]:
                out[(x + 1, y)].append((x + 1, y + 1))
            if dn is None or not dn[x]:
                out[(x + 1, y + 1)].append((x, y + 1))
            if x <= x0 or not row[x - 1]:
                out[(x, y + 1)].append((x, y))

    paths = []
    while out:
        start = next(iter(out))
        loop, here, came = [start], start, None
        while True:
            ends = out[here]
            if came and len(ends) > 1:  # dos figuras que se tocan en una esquina: girar a la derecha, cada una aparte
                dx, dy = here[0] - came[0], here[1] - came[1]
                right = (here[0] - dy, here[1] + dx)
                nxt = right if right in ends else ends[0]
            else:
                nxt = ends[0]
            ends.remove(nxt)
            if not ends:
                del out[here]
            came, here = here, nxt
            if here == start:
                break
            loop.append(here)

        # quitar vértices colineales intermedios para quedarnos con los giros de 90° de la rejilla
        n_loop = len(loop)
        corners = [loop[i] for i in range(n_loop)
                   if (loop[i - 1][0] - loop[i][0]) * (loop[(i + 1) % n_loop][1] - loop[i][1])
                   != (loop[i - 1][1] - loop[i][1]) * (loop[(i + 1) % n_loop][0] - loop[i][0])]
        if len(corners) < 3:
            continue
        cleaned = _clean_loop(corners, x0, y0, corner_min)
        if len(cleaned) < 3:
            continue
        # limitar la tolerancia al grosor del propio lazo para no colapsar rayas de 1-2 px ni huecos de 1×1
        xs_c = [p[0] for p in cleaned]
        ys_c = [p[1] for p in cleaned]
        loop_tol = min(tol, min(max(xs_c) - min(xs_c), max(ys_c) - min(ys_c)) * 0.35)
        poly = _simplify_closed(cleaned, loop_tol)
        if len(poly) < 3:
            poly = cleaned
        # descartar solo lazos realmente degenerados (conservar huecos de 1×1 y rayas de 1 px)
        area2 = 0.0
        for i in range(len(poly)):
            ax, ay = poly[i]
            bx, by = poly[(i + 1) % len(poly)]
            area2 += ax * by - bx * ay
        if abs(area2) < 0.25:
            continue
        is_corner = _find_corners(poly, loop_tol)
        d = _path_d(poly, is_corner, sx, sy, loop_tol)
        if d:
            paths.append(d)
    return "".join(paths)


def _clean_loop(corners, x0, y0, corner_min=2):
    """Suaviza escalones cortos (diagonales y curvas, también al reescalar) sin comerse las esquinas de los lados
    rectos: un rectángulo exacto (4 vértices) o dos lados adyacentes >= corner_min conservan la esquina exacta."""
    m = len(corners)
    if m == 4:
        return [(ax - x0, ay - y0) for ax, ay in corners]
    lengths = [abs(corners[(i + 1) % m][0] - corners[i][0]) + abs(corners[(i + 1) % m][1] - corners[i][1])
               for i in range(m)]
    pts = []
    for i in range(m):
        ax, ay = corners[i]
        bx, by = corners[(i + 1) % m]
        cur_len = lengths[i]
        prev_len = lengths[i - 1]
        next_len = lengths[(i + 1) % m]
        if prev_len >= corner_min and cur_len >= corner_min:
            pts.append((ax - x0, ay - y0))
        if cur_len < corner_min:
            pts.append(((ax + bx) * 0.5 - x0, (ay + by) * 0.5 - y0))
        else:
            ux = (bx - ax) / cur_len
            uy = (by - ay) / cur_len
            if prev_len < corner_min:
                pts.append((ax + 0.5 * ux - x0, ay + 0.5 * uy - y0))
            if next_len < corner_min:
                pts.append((bx - 0.5 * ux - x0, by - 0.5 * uy - y0))
    # eliminar puntos duplicados consecutivos
    out = []
    for p in pts:
        if not out or abs(p[0] - out[-1][0]) > 1e-6 or abs(p[1] - out[-1][1]) > 1e-6:
            out.append(p)
    if len(out) > 1 and abs(out[0][0] - out[-1][0]) <= 1e-6 and abs(out[0][1] - out[-1][1]) <= 1e-6:
        out.pop()
    return out


def _simplify_closed(pts, tolerance):
    """Ramer-Douglas-Peucker sobre un polígono cerrado partiendo por los dos puntos más lejanos (diámetro), para que
    el vértice inicial arbitrario no parta un lado recto en dos."""
    n = len(pts)
    if n <= 3:
        return pts
    p0 = pts[0]
    a = max(range(n), key=lambda i: (pts[i][0] - p0[0]) ** 2 + (pts[i][1] - p0[1]) ** 2)
    pa = pts[a]
    b = max(range(n), key=lambda i: (pts[i][0] - pa[0]) ** 2 + (pts[i][1] - pa[1]) ** 2)
    if a == b:
        return pts[:3]
    if a > b:
        a, b = b, a
    chain1 = _simplify(pts[a:b + 1], tolerance)
    chain2 = _simplify(pts[b:] + pts[:a + 1], tolerance)
    poly = chain1[:-1] + chain2[:-1]
    # quitar vértices casi colineales residuales en los dos puntos de corte a y b
    changed = True
    while changed and len(poly) > 3:
        changed = False
        keep = []
        k = len(poly)
        for i in range(k):
            px, py = poly[i]
            ax, ay = poly[i - 1]
            bx, by = poly[(i + 1) % k]
            ab = math.hypot(bx - ax, by - ay)
            d = abs((bx - ax) * (ay - py) - (ax - px) * (by - ay)) / ab if ab > 1e-9 else 0.0
            if d > tolerance * 0.5:
                keep.append(poly[i])
            else:
                changed = True
        if len(keep) >= 3:
            poly = keep
        else:
            break
    return poly


def _walk_point(poly, idx, step_dir, dist):
    """Punto a distancia dist desde poly[idx] caminando hacia delante (+1) o atrás (-1) por el perímetro."""
    n = len(poly)
    cx, cy = poly[idx]
    rem = dist
    i = idx
    for _ in range(n):
        j = (i + step_dir) % n
        nx, ny = poly[j]
        seg = math.hypot(nx - cx, ny - cy)
        if seg >= rem and seg > 1e-9:
            t = rem / seg
            return (cx + (nx - cx) * t, cy + (ny - cy) * t)
        rem -= seg
        cx, cy = nx, ny
        i = j
    return (cx, cy)


def _find_corners(poly, tol=1.0):
    """Distingue esquinas reales (giro marcado, irán con L) de vértices suaves (irán con curvas Q).
    Usa tres criterios: ángulo local, ángulo en un entorno de ~4 px (esquinas con bisel antialias) y desviación
    de la curva cuadrática (dos tramos rectos largos que se juntan en ángulo suave no deben abombarse)."""
    n = len(poly)
    if n <= 4:
        return [True] * n
    edge_lens = [math.hypot(poly[(i + 1) % n][0] - poly[i][0], poly[(i + 1) % n][1] - poly[i][1])
                 for i in range(n)]
    perim = sum(edge_lens)
    local_cos = []
    for i in range(n):
        ax, ay = poly[i - 1]
        px, py = poly[i]
        bx, by = poly[(i + 1) % n]
        v1x, v1y = px - ax, py - ay
        v2x, v2y = bx - px, by - py
        d1, d2 = math.hypot(v1x, v1y), math.hypot(v2x, v2y)
        if d1 < 1e-9 or d2 < 1e-9:
            local_cos.append(1.0)
        else:
            c = (v1x * v2x + v1y * v2y) / (d1 * d2)
            local_cos.append(max(-1.0, min(1.0, c)))

    win = min(4.0, perim * 0.12)
    check_wide = perim > 20.0 and win >= 1.5
    max_pull = 1.6 * tol
    corners = [False] * n
    for i in range(n):
        if local_cos[i] <= 0.615:  # giro local >= ~52°: esquina nítida
            corners[i] = True
            continue
        # si redondear este vértice aparta la curva Q más de 1,6×tol, es encuentro entre dos rectas (p. ej. unión en Y)
        ax, ay = poly[i - 1]
        px, py = poly[i]
        bx, by = poly[(i + 1) % n]
        if 0.25 * math.hypot(px - 0.5 * (ax + bx), py - 0.5 * (ay + by)) > max_pull:
            corners[i] = True
            continue
        if check_wide and local_cos[i] <= local_cos[i - 1] and local_cos[i] <= local_cos[(i + 1) % n]:
            q1 = _walk_point(poly, i, -1, win)
            q2 = _walk_point(poly, i, 1, win)
            v1x, v1y = px - q1[0], py - q1[1]
            v2x, v2y = q2[0] - px, q2[1] - py
            d1, d2 = math.hypot(v1x, v1y), math.hypot(v2x, v2y)
            if d1 > 1e-9 and d2 > 1e-9:
                c_wide = (v1x * v2x + v1y * v2y) / (d1 * d2)
                if c_wide <= 0.42:  # giro >= ~65° en 4 px: esquina suavizada por antialias
                    corners[i] = True
    return corners


def _path_d(poly, is_corner, sx, sy, tol=1.0):
    """Construye la cadena SVG 'M...L...Q...Z' a partir del polígono y sus marcas de esquina, escalando a (sx, sy)."""
    n = len(poly)
    pts = [(x * sx, y * sy) for x, y in poly]
    max_pull = 1.5 * tol * max(sx, sy)

    def fmt(p):
        return f"{_num(p[0])} {_num(p[1])}"

    def dist(a, b):
        return math.hypot(b[0] - a[0], b[1] - a[1])

    def lerp(a, b, t):
        return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)

    cmds = []
    last = [None]

    def emit_l(p):
        s = fmt(p)
        if s != last[0]:
            cmds.append("L" + s)
            last[0] = s

    def emit_q(ctrl, end):
        se = fmt(end)
        if se == last[0]:
            return
        sc = fmt(ctrl)
        if sc == last[0] or sc == se:
            cmds.append("L" + se)
        else:
            cmds.append(f"Q{sc} {se}")
        last[0] = se

    # caso 1: lazo completamente curvo (sin esquinas, p. ej. un círculo u óvalo)
    if not any(is_corner):
        mids = [lerp(pts[i], pts[(i + 1) % n], 0.5) for i in range(n)]
        start = mids[-1]
        cmds.append("M" + fmt(start))
        last[0] = fmt(start)
        for i in range(n):
            emit_q(pts[i], mids[i])
        cmds.append("Z")
        return "".join(cmds) if len(cmds) > 2 else ""

    # caso 2: al menos una esquina -> rotar para empezar en una esquina
    first = is_corner.index(True)
    pts = pts[first:] + pts[:first]
    is_corner = is_corner[first:] + is_corner[:first]
    start = pts[0]
    cmds.append("M" + fmt(start))
    last[0] = fmt(start)
    for i in range(1, n):
        p = pts[i]
        if is_corner[i]:
            emit_l(p)
            continue
        prev_p = pts[i - 1]
        next_p = pts[(i + 1) % n]
        d_in = dist(prev_p, p)
        d_out = dist(p, next_p)
        if d_in < 1e-6 or d_out < 1e-6:
            continue
        # limitar las tangentes para que un tramo recto largo no se curve al entrar o salir de una curva pequeña
        s_in = min(d_in * 0.5, d_out * 1.5)
        s_out = min(d_out * 0.5, d_in * 1.5)
        a_pt = lerp(p, prev_p, s_in / d_in)
        b_pt = lerp(p, next_p, s_out / d_out)
        if is_corner[i - 1] and d_in <= 2.0 * d_out:
            if 0.5 * dist(p, lerp(prev_p, b_pt, 0.5)) <= max_pull:
                a_pt = prev_p
        if is_corner[(i + 1) % n] and d_out <= 2.0 * d_in:
            if 0.5 * dist(p, lerp(a_pt, next_p, 0.5)) <= max_pull:
                b_pt = next_p
        emit_l(a_pt)
        emit_q(p, b_pt)
    cmds.append("Z")
    return "".join(cmds) if len(cmds) > 2 else ""


def _bridge_diagonals(fg, w):
    """fg con un píxel de puente entre los que solo se tocan en diagonal: una raya de 1 px en escalera se partía en
    motas (motas y trazado van por 4 vecinos) y desaparecía."""
    last = len(fg) - w
    i = fg.find(1)
    while 0 <= i < last:
        x = i % w
        if x + 1 < w and fg[i + w + 1] and not fg[i + 1] and not fg[i + w]:
            fg[i + 1] = 1
        if x > 0 and fg[i + w - 1] and not fg[i - 1] and not fg[i + w]:
            fg[i + w] = 1
        i = fg.find(1, i + 1)
    return fg


def _content_box(pix):
    """Caja (x0, y0, x1, y1) con margen de lo que no es fondo (alfa, o gris frente a las esquinas) de un Pixmap gris;
    None si recortaría poco o el fondo es un degradado (entonces trace_svg trabaja con la imagen entera)."""
    w, h, n, s = pix.width, pix.height, pix.n, pix.samples
    ch = s[n - 1::n] if pix.alpha else s
    corners = sorted((ch[0], ch[w - 1], ch[(h - 1) * w], ch[w * h - 1]))
    if corners[3] - corners[0] > 40:
        return None
    bg = (corners[1] + corners[2]) // 2
    lut = bytes(1 if abs(v - bg) > 24 else 0 for v in range(256))  # 24: por encima del ruido de un JPG
    x0, y0, x1, y1 = w, h, 0, 0
    for y in range(h):
        row = ch[y * w:(y + 1) * w].translate(lut)
        a = row.find(1)
        if a >= 0:
            x0, x1 = min(x0, a), max(x1, row.rfind(1) + 1)
            y0, y1 = min(y0, y), y + 1
    if x1 <= x0:
        return None
    pad = max(3, (x1 - x0 + y1 - y0) // 30)  # margen de fondo: las esquinas del recorte siguen siendo fondo
    box = (max(0, x0 - pad), max(0, y0 - pad), min(w, x1 + pad), min(h, y1 + pad))
    if (box[2] - box[0]) * (box[3] - box[1]) > 0.6 * w * h:
        return None
    return box


def _otsu(counts):
    """Umbral de Otsu de un histograma: el que más separa las dos clases."""
    total = sum(counts)
    if not total:
        return 0
    sum_all, sum_low, weight_low, best, cut = sum(i * c for i, c in enumerate(counts)), 0, 0, -1.0, 0
    for i, c in enumerate(counts):
        weight_low += c
        if not weight_low or weight_low == total:
            continue
        sum_low += i * c
        mean_low, mean_high = sum_low / weight_low, (sum_all - sum_low) / (total - weight_low)
        between = weight_low * (total - weight_low) * (mean_low - mean_high) ** 2
        if between > best:
            best, cut = between, i
    return cut


def _without_specks(fg, w, h):
    """fg sin las manchas sueltas (ruido del JPEG, polvo del escaneo): las de menos del 0,5 % de la figura."""
    total = w * h
    seen = bytearray(total)
    parts = []
    for start in range(total):
        if not fg[start] or seen[start]:
            continue
        seen[start] = 1
        stack = [start]
        part = []
        while stack:
            i = stack.pop()
            part.append(i)
            x = i % w
            if x > 0:
                j = i - 1
                if fg[j] and not seen[j]:
                    seen[j] = 1
                    stack.append(j)
            if x + 1 < w:
                j = i + 1
                if fg[j] and not seen[j]:
                    seen[j] = 1
                    stack.append(j)
            j = i - w
            if j >= 0 and fg[j] and not seen[j]:
                seen[j] = 1
                stack.append(j)
            j = i + w
            if j < total and fg[j] and not seen[j]:
                seen[j] = 1
                stack.append(j)
        parts.append(part)
    keep = sum(len(p) for p in parts) * 0.005
    out = bytearray(total)
    for part in parts:
        if len(part) >= keep:
            for i in part:
                out[i] = 1
    return out


def _num(v):
    s = f"{v:.1f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _simplify(points, tolerance):
    """Ramer-Douglas-Peucker iterativo: los puntos que se apartan más de tolerance de la recta entre sus vecinos."""
    n = len(points)
    if n < 3:
        return list(points)
    keep = bytearray(n)
    keep[0] = 1
    keep[n - 1] = 1
    stack = [(0, n - 1)]
    while stack:
        lo, hi = stack.pop()
        if hi - lo < 2:
            continue
        ax, ay = points[lo]
        bx, by = points[hi]
        dx, dy = bx - ax, by - ay
        length = math.hypot(dx, dy)
        far, at = -1.0, lo
        if length:
            inv = 1.0 / length
            for i in range(lo + 1, hi):
                px, py = points[i]
                d = abs(dx * (ay - py) - (ax - px) * dy) * inv
                if d > far:
                    far, at = d, i
        else:
            for i in range(lo + 1, hi):
                px, py = points[i]
                d = math.hypot(px - ax, py - ay)
                if d > far:
                    far, at = d, i
        if far > tolerance:
            keep[at] = 1
            stack.append((lo, at))
            stack.append((at, hi))
    return [points[i] for i in range(n) if keep[i]]


def icon_html(svg, alt="* * *"):
    """El SVG de trace_svg dentro del texto, ICON_HEIGHT de alto y su ancho en proporción (limitado a ICON_MAX_WIDTH
    bajando el alto en proporción para que una raya muy ancha no desborde la página)."""
    m = re.search(r'viewBox="0 0 ([\d.]+) ([\d.]+)"', svg)
    height = ICON_HEIGHT
    width = height * float(m[1]) / max(float(m[2]), 1e-3) if m else height
    stretch = ""
    if width > ICON_MAX_WIDTH:
        height = height * ICON_MAX_WIDTH / width
        width = ICON_MAX_WIDTH
        if height < 0.1:  # una raya de 1 px quedaba por debajo de un píxel de pantalla (en e-ink no se ve): se engrosa
            height, stretch = 0.1, 'preserveAspectRatio="none" '
    h_str = f"{height:.2f}".rstrip("0").rstrip(".")
    return svg.replace("<svg ", f'<svg class="brk-icono" width="{width:.2f}em" height="{h_str}em" {stretch}'
                                f'role="img" aria-label="{html.escape(alt)}" ', 1)


def separator_choice(choice):
    """La opción de separador de una revisión o unos ajustes de antes: «Original del PDF» (el adorno como imagen, con
    su fondo blanco) es ahora «Icono del original», que deja igual los de texto; la imagen tal cual es «Imagen del
    original»."""
    return "Icono del original" if choice == "Original del PDF" else choice


def _stamp(part, k):
    """part con data-lnc="k" en su primer elemento (tras la marca de página, que no es del bloque)."""
    return re.sub(r'^(\s*(?:<span [^>]*></span>)?<[A-Za-z][\w:]*)', rf'\1 data-lnc="{k}"', part, count=1)


def _separator(block, index, style, choice, images, icon=""):
    """XHTML de un separador de escena según la opción elegida (SEPARATOR_CHOICES). Con "Imagen del original" usa
    el adorno dibujado o el texto que traía (una raya <hr> sigue siéndolo); si no trae nada, el del estilo. "Icono del
    original": el adorno dibujado como icono (trace_svg), y los demás como "Imagen del original"; "Icono propio": icon
    (el SVG de la imagen elegida)."""
    if is_rule(block):  # una raya <hr> no es un separador: ninguna opción la cambia
        return "<hr/>"
    choice = separator_choice(choice)
    if choice == "Icono propio":
        if icon:
            return f'<p class="brk">{icon_html(icon)}</p>'
        choice = "Según el estilo"
    if choice == "Icono del original":
        if block.image and (svg := trace_svg(block.image)):
            return f'<p class="brk">{icon_html(svg)}</p>'
        choice = "Imagen del original"
    if choice == "Imagen del original":
        if block.image:
            ext = "png" if block.image[:4] == b"\x89PNG" else "jpg"
            src = f"img/b{index:05d}.{ext}"
            images[src] = block.image
            return f'<div class="brk-img"><img src="{src}" alt="* * *"/></div>'
        if block.html:
            return f'<p class="brk">{block.html}</p>'
        choice = "Según el estilo"
    if choice == "Línea":
        return '<hr class="brk"/>'
    if choice == "Espacio en blanco":
        return '<div class="brk-gap"></div>'
    symbol = SEPARATORS.get(style, "* * *") if choice == "Según el estilo" else html.escape(choice)
    return f'<p class="brk">{symbol}</p>'


def image_key(data):
    """Clave de una ilustración para recordar su descripción: el índice del bloque cambia al editar, ella no."""
    return hashlib.sha1(data).hexdigest()[:16]


def _accessibility(illustrated):
    """Metadatos de accesibilidad de EPUB 3 (schema.org): las tiendas los piden desde la Ley Europea de
    Accesibilidad. Sin dcterms:conformsTo: nadie ha verificado el libro contra WCAG."""
    features = ["tableOfContents", "readingOrder", "structuralNavigation"] + (["alternativeText"] if illustrated else [])
    summary = ("Texto que se adapta a la pantalla, con índice, capítulos navegables y un orden de lectura lógico. "
               + ("Las ilustraciones llevan una descripción breve. " if illustrated else "")
               + "Sin destellos, movimiento ni sonido.")
    return ([f'<meta property="schema:accessMode">{mode}</meta>' for mode in ["textual"] + ["visual"] * illustrated]
            + ['<meta property="schema:accessModeSufficient">textual</meta>']
            + [f'<meta property="schema:accessibilityFeature">{f}</meta>' for f in features]
            + ['<meta property="schema:accessibilityHazard">none</meta>',
               f'<meta property="schema:accessibilitySummary">{summary}</meta>'])


def _file_as(author):
    """Autor para ordenar: "Tappei Nagatsuki" -> "Nagatsuki, Tappei" (si ya lleva coma, tal cual)."""
    words = author.split()
    return author if "," in author or len(words) < 2 else f"{words[-1]}, {' '.join(words[:-1])}"


PEOPLE = re.compile(r"\s*(?:&|,|/|;|\s+y\s+)\s*")


def _people(text):
    """«Jorelex & AddLu y Neo» -> ["Jorelex", "AddLu", "Neo"]: el OPF lleva un dc:contributor por persona."""
    return [p for p in PEOPLE.split(text or "") if p.strip()]


def _rich(text):
    """Sinopsis escrita a mano -> párrafos HTML: cada línea uno, **negrita** y *cursiva*. Lo demás, escapado."""
    out = []
    for line in (text or "").splitlines():
        line = html.escape(line.strip(), quote=False)
        if line:
            line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
            out.append(re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<i>\1</i>", line))
    return out


def _isbn(text):
    """Cifras de un ISBN-10 o ISBN-13 escrito con guiones o espacios; "" si no lo es."""
    digits = re.sub(r"[\s\-‐–]", "", text or "").upper()
    return digits if re.fullmatch(r"\d{13}|\d{9}[\dX]", digits) else ""


def _links(text):
    """«Texto = https://…» por línea -> [(texto, url o "")]: sin url válida, la línea va como texto."""
    out = []
    for line in (text or "").splitlines():
        label, _, url = line.partition("=")
        label, url = label.strip(), url.strip()
        if not url and re.match(r"https?://\S+$", label):  # solo la dirección
            url = label
        if label or url:
            out.append((label or url, url if re.match(r"https?://\S+$", url) else ""))
    return out


AFTERWORD = re.compile(r"(?:palabras|notas?|ep[ií]logo|comentarios?|mensaje)\s+del?\s+(?:la\s+)?(?:autor|autora)\b"
                       r"|afterword|pos(?:t)?facio", re.I)


def _section_kind(title, is_chapter):
    """(materia, epub:type, role) de una sección por su título: prólogo, epílogo, palabras del autor o capítulo."""
    plain = TAGS.sub("", html.unescape(title)).strip()
    if not is_chapter:
        return "frontmatter", "", ""
    if AFTERWORD.search(plain):
        return "backmatter", "afterword", "doc-afterword"
    if re.match(r"(?:pr[oó]logo|prologue)\b", plain, re.I):
        return "bodymatter", "prologue", "doc-prologue"
    if re.match(r"(?:ep[ií]logo|epilogue)\b", plain, re.I):
        return "bodymatter", "epilogue", "doc-epilogue"
    return "bodymatter", "chapter", "doc-chapter"


def _ruby(name, native, epub2):
    """Nombre con su escritura japonesa encima (furigana) en la página de título; EPUB 2 no tiene <ruby>."""
    name, native = html.escape(name), html.escape(native)
    if not native:
        return name
    if epub2:
        return f"{name} ({native})"
    return f"<ruby>{native}<rp>(</rp><rt>{name}</rt><rp>)</rp></ruby>"


def _title_page(book, image, lang, epub2):
    """Página de título, como en los EPUB hechos a mano: ilustración (image, ruta en el EPUB, o ""), título y
    subtítulo, volumen y tipo, créditos por rol con furigana, enlaces y fechas."""
    esc = html.escape
    parts = [f'<div class="tp-img"><img src="{image}" alt=""/></div>'] if image else []
    sub = f'<br/><span class="tp-sub">{esc(book.subtitle.strip())}</span>' if book.subtitle.strip() else ""
    parts.append(f'<h1 class="tp-title" id="titulo">{esc(book.title)}{sub}</h1>')
    volume = f"Volumen {esc(book.volume)}<br/>" if book.volume else ""
    parts.append(f'<p class="tp-vol">{volume}<small>[{esc(book.book_type.strip() or "Novela ligera")}]</small></p>')
    serie = f"{book.series}, volumen {book.volume}" if book.series and book.volume else book.series
    groups = [[("Autor", _ruby(book.author, book.author_native, epub2)),
               ("Ilustraciones", _ruby(book.illustrator, book.illustrator_native, epub2))],
              [("Título original", esc(book.original_title)), ("Serie", esc(serie))],
              [("Traducción intermedia", esc(book.relay)), ("Traducción", esc(book.translator)),
               ("Corrección", esc(book.proofreader)), ("Edición", esc(book.editor))],
              [("Maquetación EPUB", esc(book.epub_by)), ("Grupo", esc(book.publisher)),
               ("Distribuye", esc(book.distributor))]]
    lines = []
    for group in groups:
        rows = [f"<b>{label}:</b> {value}" for label, value in group if value.strip()]
        lines += [(n == 0, row) for n, row in enumerate(rows)]
    links = [f'<a href="{esc(url)}">{esc(text)}</a>' if url else esc(text) for text, url in _links(book.links)]
    lines += [(n == 0, link) for n, link in enumerate(links)]
    dates = ([f"<b>Última corrección:</b> {esc(book.revised.strip())}"] if book.revised.strip() else []) + [
        f"EPUB creado el {datetime.now():%d/%m/%Y}"]
    lines += [(n == 0, line) for n, line in enumerate(dates)]
    parts.append('<div class="tp-credits">\n' + "\n".join(
        f'<p{" class=\"gap\"" if gap else ""}>{line}</p>' for gap, line in lines) + "\n</div>")
    return _xhtml("Página de título", "\n".join(parts), lang, epub2, ("frontmatter", "titlepage", ""))


HEADING_FONTS = {"Eagle Lake": "eaglelake.ttf"}  # fuentes de títulos libres (OFL) en la carpeta fonts
HEADING_FONT_CHOICES = ["La del texto"] + list(HEADING_FONTS)
NOTE_STYLES = {"1": "{}", "[1]": "[{}]", "❮01❯": "❮{:02d}❯"}  # cómo se ve la llamada de nota
BOX_STYLES = {"Sencillo": "",
              # Ventanas de opciones de los juegos (Date A Live): fondo negro, brillo azul y letra blanca
              "Pantalla de juego": """div.marco { border: 0; border-radius: 5px; background-color: #000000;
  box-shadow: 0 0 10px 1px #00219b; color: #ffffff; padding: 0.6em 1.2em; }
div.marco p { text-shadow: -1px 0 10px #004fff, -1px 0 6px #002775; }
"""}
# Apple Books solo usa las fuentes incrustadas si el libro lo pide
APPLE_OPTIONS = """<?xml version="1.0" encoding="utf-8"?>
<display_options>
<platform name="*">
<option name="specified-fonts">true</option>
</platform>
</display_options>
"""


STATUS = re.compile(r"\s*[【\[].*[】\]]\s*")  # "【Habilidad adquirida】", "[Nivel 5]": ventana de estado


def _fit_style(data, page):
    """Tamaño de una ilustración para la vista previa, que cabe en la página (ancho, alto en pt). MuPDF no entiende
    max-height: una más alta que la página pasaba entera a la siguiente y dejaba la primera en blanco con un borde
    de la imagen abajo (Eminence 7, pág. 23). Solo encoge: una pequeña se ve a su tamaño, como en un lector."""
    try:
        with Image.open(io.BytesIO(data)) as im:
            width, height = im.size
            if width * height > MAX_IMAGE_PIXELS:
                return ""
    except Exception:
        return ""
    scale = min(1, page[0] * 0.78 / width, page[1] * 0.85 / height)  # dentro de los márgenes de MuPDF (~8 %)
    return f' style="width: {width * scale:.0f}px; height: {height * scale:.0f}px"'


def _metadata(book, epub2=False):
    """Metadatos del OPF salvo identificador, título, idioma, fecha de cambio y accesibilidad: personas (una por
    nombre), grupos, sinopsis, géneros, tipo, fecha, identificadores, serie, franquicia y valoración."""
    meta = []  # metadatos: en EPUB 3 los roles y el orden van en <meta refines>; en EPUB 2, como atributos opf:

    def person(tag, ident, value, role, file_as="", native=""):
        value = html.escape(value)
        if epub2:
            extra = f' opf:file-as="{html.escape(file_as)}"' if file_as else ""
            meta.append(f'<dc:{tag} opf:role="{role}"{extra}>{value}</dc:{tag}>')
            return
        meta.append(f'<dc:{tag} id="{ident}">{value}</dc:{tag}>')
        meta.append(f'<meta refines="#{ident}" property="role" scheme="marc:relators">{role}</meta>')
        if file_as:
            meta.append(f'<meta refines="#{ident}" property="file-as">{html.escape(file_as)}</meta>')
        if native:
            meta.append(f'<meta refines="#{ident}" property="alternate-script" xml:lang="ja">{html.escape(native)}</meta>')

    def people(tag, ident, value, role, native="", file_as=False):
        """Una persona por nombre; el nombre japonés va con ella si hay tantos como nombres."""
        names, natives = _people(value), _people(native)
        for n, name in enumerate(names):
            person(tag, ident if n == 0 else f"{ident}{n + 1}", name, role, _file_as(name) if file_as else "",
                   natives[n] if len(natives) == len(names) else "")

    if not epub2:
        meta.append('<meta refines="#title" property="title-type">main</meta>')
        for value, script in ((book.original_title, "ja"), (book.romaji_title, "ja-Latn")):
            if value:
                meta.append(f'<meta refines="#title" property="alternate-script" xml:lang="{script}">'
                            f'{html.escape(value)}</meta>')
    people("creator", "aut", book.author, "aut", book.author_native, file_as=True)
    for ident, value, role, native in (("trl", book.translator, "trl", ""),
                                       ("ill", book.illustrator, "ill", book.illustrator_native),
                                       ("pfr", book.proofreader, "pfr", ""), ("edt", book.editor, "edt", ""),
                                       ("mrk", book.epub_by, "mrk", ""), ("dst", book.distributor, "dst", "")):
        people("contributor", ident, value, role, native)
    meta += [f"<dc:publisher>{html.escape(p)}</dc:publisher>" for p in _people(book.publisher)]
    if book.description:
        rich = _rich(book.description)
        # con formato o varios párrafos va como HTML (Calibre lo muestra así); si no, texto tal cual
        plain = len(rich) == 1 and rich[0] == html.escape(book.description.strip(), quote=False)
        meta.append(f"<dc:description>{html.escape(book.description.strip() if plain else '<br/>'.join(rich))}"
                    "</dc:description>")
    meta += [f"<dc:subject>{html.escape(s.strip())}</dc:subject>" for s in book.subjects.split(",") if s.strip()]
    meta.append(f"<dc:type>{html.escape(book.book_type.strip() or 'Novela ligera')}</dc:type>")
    if book.date:
        meta.append(f"<dc:date>{html.escape(book.date)}</dc:date>")
    isbn = _isbn(book.isbn)
    if isbn:
        if epub2:
            meta.append(f'<dc:identifier opf:scheme="ISBN">{isbn}</dc:identifier>')
        else:  # código ONIX: 15 = ISBN-13, 02 = ISBN-10
            meta.append(f'<dc:identifier id="isbn">urn:isbn:{isbn}</dc:identifier>\n<meta refines="#isbn" '
                        f'property="identifier-type" scheme="onix:codelist5">{"15" if len(isbn) == 13 else "02"}</meta>')
    if book.asin.strip():
        meta.append(f'<dc:identifier id="asin">urn:amazon:{html.escape(book.asin.strip())}</dc:identifier>')
    if re.match(r"https?://\S+$", book.source_url.strip()):
        meta.append(f'<dc:identifier id="fuente">{html.escape(book.source_url.strip())}</dc:identifier>')
    if book.original_title and not epub2:
        meta.append(f'<meta property="dcterms:alternative">{html.escape(book.original_title)}</meta>')
    if book.series:  # serie en EPUB 3 (belongs-to-collection) y en el formato de Calibre
        name, number = html.escape(book.series), html.escape(book.volume)
        if not epub2:
            meta.append(f'<meta property="belongs-to-collection" id="serie">{name}</meta>\n'
                        '<meta refines="#serie" property="collection-type">series</meta>\n'
                        f'<meta refines="#serie" property="dcterms:identifier">urn:uuid:'
                        f'{uuid.uuid5(uuid.NAMESPACE_URL, "serie|" + book.series)}</meta>')
            if number:
                meta.append(f'<meta refines="#serie" property="group-position">{number}</meta>')
        meta.append(f'<meta name="calibre:series" content="{name}"/>')
        if number:
            meta.append(f'<meta name="calibre:series_index" content="{number}"/>')
    if book.franchise.strip() and not epub2:  # la franquicia contiene la serie (o el libro, si no hay serie)
        refines = ' refines="#serie"' if book.series else ""
        meta.append(f'<meta property="belongs-to-collection" id="coleccion"{refines}>{html.escape(book.franchise.strip())}'
                    f'</meta>\n<meta refines="#coleccion" property="dcterms:identifier">urn:uuid:'
                    f'{uuid.uuid5(uuid.NAMESPACE_URL, "coleccion|" + book.franchise.strip())}</meta>')
    try:  # estrellas de 0 a 5 (admite medias); Calibre cuenta de 0 a 10
        stars = float((book.rating or "").strip().replace(",", "."))
    except ValueError:
        stars = 0
    if 0 < stars <= 5:
        meta.append(f'<meta name="calibre:rating" content="{round(stars * 2)}"/>')
    return meta


def skipped(book, chapters, removed):
    """Índices de los bloques de las secciones quitadas: un capítulo se lleva todo hasta el siguiente capítulo; un
    subtítulo, hasta el siguiente título."""
    starts, skip = dict(chapters), set()
    for k in removed:
        chapter = k in book.candidates or k in starts
        end = next((j for j in range(k + 1, len(book.blocks))
                    if book.blocks[j].kind == "heading" and (j in starts or not chapter)), len(book.blocks))
        skip.update(range(k, end))
    return skip


def _needed_chars(texts):
    """Caracteres que debe conservar una fuente reducida: el texto de las páginas, sus mayúsculas y minúsculas
    (CSS text-transform y versalitas), ASCII visible y la puntuación que usa el libro."""
    chars = set("«»—–…¡¿“”‘’\u00a0") | {chr(c) for c in range(0x20, 0x7f)}
    for text in texts:
        chars.update(html.unescape(text))
    return chars | {c for ch in list(chars) for c in ch.upper() + ch.lower()}


def _subset_font(data, chars):
    """Fuente reducida a los glifos de chars con fontTools (el pyftsubset de Google Fonts): guarda interletraje y
    ligaduras (GPOS, GSUB y la tabla kern, la que leen Kindle y Adobe). Si falla, pierde un carácter o no pesa
    menos, la entera: el EPUB sale igual, solo más grande."""
    import io
    import logging

    logging.getLogger("fontTools").setLevel(logging.ERROR)  # «FFTM NOT subset» en cada libro llenaba el registro
    try:
        from fontTools import subset  # dentro: sin fontTools en el .exe, fuentes enteras en vez de sin EPUB
        from fontTools.ttLib import TTFont

        options = subset.Options()
        options.layout_features, options.name_IDs, options.name_languages = ["*"], ["*"], ["*"]
        options.legacy_kern, options.notdef_outline = True, True
        font = TTFont(io.BytesIO(data))
        cmap = font.getBestCmap() or {}
        subsetter = subset.Subsetter(options)
        subsetter.populate(unicodes=[ord(ch) for ch in chars])
        subsetter.subset(font)
        out = io.BytesIO()
        font.save(out)
        reduced = out.getvalue()
        if len(reduced) >= len(data):
            raise ValueError("el resultado no pesa menos")
        kept = TTFont(io.BytesIO(reduced)).getBestCmap() or {}
        lost = next((ch for ch in chars if ord(ch) in cmap and ord(ch) not in kept), None)
        if lost:
            raise ValueError(f"la fuente reducida pierde {lost!r}")
        return reduced
    except Exception as e:  # fuente propia rara: mejor entera que sin EPUB
        logger.info("Fuente sin reducir (%s bytes): %s", len(data), e)
        return data


@registro.timed
def write_epub(book, chapters, out_path, lang="es", removed=(), typography=False, style="Clásico", contents=True,
               separator="Según el estilo", shrink=False, replacements=(), credits=False, gray=False,
               breaks=(), trim=False, font="", epub2=False, reading=False, kepub=False, hyphenate=False, alts=None,
               progress=None, fit=None, whole_words=False, css_extra="", synopsis=False, title_image=None, logo="",
               endnotes=False, note_style="1", heading_font="", box_style="Sencillo", horizontal=True, preview=False,
               separator_icon="", stamp=False):
    """Escribe el EPUB. chapters: [(índice de bloque, título)] elegidos por el usuario.
    horizontal: un EPUB japonés en vertical sale de izquierda a derecha (faithful.HORIZONTAL_CSS).
    preview: para la vista previa de una sección: un EPUB de entrada se copia sin las imágenes que no usa.
    removed: índices de títulos cuya sección se quita (agradecimientos, enlaces del grupo…).
    Un capítulo se lleva todo hasta el siguiente capítulo, subtítulos incluidos; un subtítulo,
    hasta el siguiente título.
    typography: aplica la limpieza tipográfica al estilo RAE (_typography) a textos y títulos.
    style: uno de STYLES. contents: añade la página "Contenido" tras la portada (la vista previa
    la omite para dibujar directamente la sección). separator: una de SEPARATOR_CHOICES.
    shrink: reduce las imágenes y la portada (_shrink); True a SHRINK píxeles o un número de píxeles.
    replacements: [(buscar, reemplazo)] del usuario, en textos y títulos (nombres, honoríficos…).
    credits: añade tras la portada una página "Créditos" con los datos del libro.
    gray: ilustraciones en escala de grises (la portada no: en la biblioteca del lector se ve en color).
    breaks: títulos que se escriben como separador de escena ("Parte 1" sin nombre).
    trim: recorta el margen blanco de las ilustraciones (_trim). font: una de FONTS o la ruta de un .ttf/.otf, incrustada.
    epub2: paquete EPUB 2 para lectores antiguos. reading: minutos de lectura en la página "Contenido".
    kepub: secciones en formato Kobo (_kepub); el archivo debe acabar en .kepub.epub.
    hyphenate: guiones blandos en los párrafos (_hyphenate), solo en libros en español.
    whole_words: ninguna palabra se parte con guion al final de línea; la que no cabe pasa entera a la siguiente.
    alts: {image_key: descripción} de las ilustraciones que describió el usuario; las demás, «Ilustración de
    «capítulo»». Con los metadatos de accesibilidad (EPUB 3), el lector de pantalla las anuncia.
    Cada página del PDF deja una marca invisible (page-list): el lector puede mostrar su número.
    progress(hechos, total): avanza por sección e ilustración escritas (reducir las imágenes es lo lento).
    fit: (ancho, alto) de la página de la vista previa: cada ilustración lleva un tamaño que cabe en ella
    (_fit_style). Solo para MuPDF; el EPUB de verdad no lo lleva. css_extra: reglas al final de la hoja (write_pdf).
    synopsis: página «Sinopsis» tras la portada, si el libro tiene sinopsis. credits: página de título (ilustración
    title_image, su image_key; título, volumen, créditos con furigana, enlaces y fechas). logo: ruta de una
    imagen PNG/JPG, en su propia página tras la de título. endnotes: todas las notas en «Notas», al final del libro.
    note_style: una de NOTE_STYLES. heading_font: una de HEADING_FONTS o la ruta de un .ttf/.otf, para los títulos.
    box_style: uno de BOX_STYLES, el aspecto de los recuadros. separator_icon: el SVG (trace_svg) del separador
    «Icono propio». stamp: la pestaña EPUB del editor: cada elemento lleva data-lnc con el n.º de su bloque (_stamp),
    y la hoja y la vista se encuentran por él, sin adivinar por las letras ni contar imágenes.
    Devuelve {archivo de sección: su primer bloque} (None con un EPUB de entrada: ahí lo dice Block.src).
    Un libro leído de un EPUB (book.origin) se escribe parcheando el original (faithful.write_faithful), salvo en
    EPUB 2, que no puede llevar su HTML de EPUB 3 y se rehace."""
    if book.origin and Path(book.origin).is_file():
        from lnc.motor import faithful
        if not epub2:
            return faithful.write_faithful(book, chapters, out_path, **{
                k: v for k, v in locals().items() if k not in ("book", "chapters", "out_path", "faithful", "epub2")})
        book = faithful.flattened(book)
    rules = _rules(replacements)
    hyphenate = hyphenate and not whole_words and lang.split("-")[0].lower() == "es"
    typo = (lambda s, dashes=False: _typography(s, dashes)) if typography else (lambda s, dashes=False: s)
    fix = lambda s, dashes=False: typo(_replace(s, rules) if rules else s, dashes)  # títulos: sin rayas
    limit = SHRINK if shrink is True else int(shrink or 0)
    starts, breaks = dict(chapters), set(breaks)
    skip = skipped(book, chapters, removed)
    sections = []  # [título, es_capítulo, [(índice, bloque)]]
    drawn = {}  # número de sección -> (bloque, imagen) de su título dibujado (Witch 1)
    veiled = set()  # números de sección con el título oculto del editor
    firsts = {}  # archivo de cada sección -> su primer bloque: el explorador de archivos del editor abre ese capítulo
    styled = {}  # número de sección -> HTML de su título con formato (cursiva, versalitas) puesto en el editor
    for k, b in enumerate(book.blocks):
        if k in skip or (b.kind == "image" and not b.keep):  # sección quitada o imagen descartada
            continue
        if k in starts:
            sections.append([starts[k], True, []])
            firsts[f"sec{len(sections):03d}.xhtml"] = k
            if b.kind == "heading" and b.image:
                drawn[len(sections)] = k, b.image
            if b.kind == "heading" and b.opening == HIDDEN_TITLE:
                veiled.add(len(sections))
            # el título de la fila es texto; si dice lo mismo que el bloque, el del bloque, con su formato
            if (b.kind == "heading" and "<" in b.html and not NOTE.search(b.html)
                    and " ".join(_plain(b).split()) == " ".join(starts[k].split())):
                styled[len(sections)] = b.html
        else:
            if not sections:
                sections.append(["Inicio", False, []])
                firsts["sec001.xhtml"] = k
            sections[-1][2].append((k, b))

    if sections and not sections[0][1] and sections[0][2] and all(b.kind == "image" for _, b in sections[0][2]):
        sections[0][0] = "Ilustraciones"  # las láminas a color del principio, con su nombre en el índice
    files, images, kinds = {}, {}, {}  # kinds: archivo -> (materia, epub:type, role)
    note_mark = NOTE_STYLES.get(note_style, "{}").format
    all_notes = []  # con endnotes: (número, html, archivo de la llamada)

    def icon_file(m):
        """El icono de ICON como archivo: el mismo ♡ en todo el libro, uno solo."""
        data = base64.b64decode(m[1])
        src = f"img/icono-{image_key(data)}.png"
        images[src] = data
        return f'<img class="icono" src="{src}" alt=""/>'

    # enlaces internos del editor (lnc:cap:Título): el archivo de cada capítulo, por su título
    chapter_file = {}
    for n, (title, is_chapter, _) in enumerate(sections, 1):
        if is_chapter:
            chapter_file.setdefault(title, f"sec{n:03d}.xhtml")
    subtitles = {}  # archivo -> [(ancla, título escapado)]: subentradas del índice
    pages, marked = [], set()  # [(archivo, página)] de la lista de páginas; páginas ya marcadas
    noted = 0  # notas al pie escritas: numeración seguida en todo el libro, ids únicos
    for n, (title, is_chapter, blocks) in enumerate(sections, 1):
        name = f"sec{n:03d}.xhtml"
        # quote=False: la limpieza tipográfica ve las comillas («"Hola"» -> «“Hola”»), no &quot;
        heading = fix(styled[n]) if n in styled else fix(html.escape(title, quote=False))
        parts = [_chapter_heading(heading).replace("<h1", '<h1 id="titulo"', 1)] if is_chapter else []
        if n in veiled:  # en el índice y para los lectores de voz, pero no se ve
            parts = [f'<h1 id="titulo" class="oculto" style="display: none">{heading}</h1>']
        if n in drawn:  # el dibujo del PDF en lugar del texto; el nombre queda para el índice y los lectores de voz
            k, data = drawn[n]
            data = title_picture(data, title)  # traducido o corregido: el dibujo dice el título de ahora
            src = f"img/t{k:05d}.{'png' if data[:4] == b'\x89PNG' else 'jpg'}"
            images[src] = data
            parts = [f'<h1 class="imagen" id="titulo"><img src="{src}" alt="{html.escape(title)}"/></h1>']
        if stamp and is_chapter:  # el título del capítulo es su primer bloque
            parts = [_stamp(part, firsts[name]) for part in parts]
        pending = None  # página que empieza en este tramo: su marca va en el siguiente párrafo o título
        notes = []  # (número, html) de las notas de esta sección: van al final, tras el texto

        def noteref(m):
            nonlocal noted
            noted += 1
            notes.append((noted, m[1]))
            kind = "" if epub2 else ' epub:type="noteref" role="doc-noteref"'
            where = "notas.xhtml" if endnotes else ""
            return f'<a class="nref"{kind} href="{where}#nota{noted}" id="ref{noted}">{note_mark(noted)}</a>'

        def mark():
            nonlocal pending
            if pending is None or epub2:
                return ""
            page, pending = pending, None
            pages.append((name, page))
            return f'<span epub:type="pagebreak" role="doc-pagebreak" id="pg{page}" title="{page}"></span>'

        framed = [b.kind == "p" and b.align.startswith("frame") for _, b in blocks]
        # estilo de la lista de cada párrafo ("" si no es de una): los seguidos del mismo estilo son una lista
        listed = [b.align[5:] if b.kind == "p" and b.align.startswith("list-") else "" for _, b in blocks]
        # Con viñetas en el recuadro, las líneas sin viñeta son sus datos y van sangradas (Witch 1: «HP: 10/10»)
        bulleted, run = set(), []
        for at, inside in enumerate(framed):
            if inside:
                run.append(at)
            if not inside or at == len(blocks) - 1:
                if any(_plain(blocks[j][1])[:1] in BULLETS for j in run):
                    bulleted |= set(run)
                run = []
        for at, (k, b) in enumerate(blocks):
            if b.page not in marked:
                marked.add(b.page)
                pending = b.page
            kind = box_kind(b.align) if framed[at] else None
            if framed[at] and (at == 0 or not framed[at - 1] or box_kind(blocks[at - 1][1].align) != kind):
                parts.append(f'<div class="marco{" " + kind if kind else ""}">')
            if listed[at] and (at == 0 or listed[at - 1] != listed[at]):
                tag = "ul" if listed[at] in LIST_STYLES[:3] else "ol"
                parts.append(f'<{tag} class="lista" style="list-style-type: {listed[at]}">')
            own = len(parts)  # los elementos de este bloque, sin los de recuadro y lista que lo envuelven
            if b.kind == "image":
                alt = (alts or {}).get(image_key(b.image)) or (f"Ilustración de «{title}»" if is_chapter else "Ilustración")
                for i, data in enumerate(_spread(b.image, b.layout) if b.layout else [b.image]):
                    ext = "png" if data[:4] == b"\x89PNG" else "jpg"  # PNG si trae transparencia
                    src = f"img/b{k:05d}{'_' + str(i) if b.layout else ''}.{ext}"  # por bloque: una página puede tener varias
                    images[src] = data
                    sized = _fit_style(data, fit) if fit else ""
                    parts.append(f'<div class="img"><img src="{src}" alt="{html.escape(alt)}"{sized}/></div>')
            elif b.kind == "break" or k in breaks:
                parts.append(_separator(b if b.kind == "break" else Block("break", b.page), k, style, separator, images,
                                        separator_icon))
            elif b.kind == "heading":  # título que no es capítulo: subtítulo ("El lado de la bruja")
                level = b.tag if b.tag in HEADING_TAGS - {"h1"} else "h2"  # «Título 3» del editor: <h3>
                parts.append(f'{mark()}<{level} id="t{k}">{NOTE.sub(noteref, fix(b.html))}</{level}>')  # fuera: el título queda limpio
                # en el índice, texto solo: <i> no vale en el <text> del NCX y la nota no es del título
                subtitles.setdefault(name, []).append((f"t{k}", TAGS.sub("", NOTE.sub("", fix(b.html)))))
            else:
                if framed[at]:
                    bullet = _plain(b)[:1] in BULLETS  # un apartado nuevo del recuadro («◆ Equipment») se separa
                    css = ("sub" if at in bulleted and not bullet else "head" if bullet and at and framed[at - 1]
                           else "")
                    css = f"{css} {b.align.partition(':')[0][6:]}".strip()  # "frame-center": centrado dentro
                elif listed[at]:
                    css = ""
                else:
                    css = ("status" if STATUS.fullmatch(_plain(b)) else "right" if b.align == "right"
                           else "center" if b.align else "")
                attr = f' class="{css}"' if css else ""
                body = NOTE.sub(noteref, ICON.sub(icon_file, fix(b.html, dashes=not framed[at])))  # la nota sale del párrafo: no se parte
                item = "li" if listed[at] else "p"
                body = _hyphenate(body) if hyphenate else body
                if b.align in ("table", "table-head"):  # fila de tabla del editor
                    parts.append(mark() + table_row(body, b.align == "table-head"))
                elif b.opening and not listed[at] and not framed[at]:  # estilo del editor: justificado, cita, sin sangría
                    opened = OPENING.match(double_quoted(b.opening))
                    if opened:
                        parts.append(f"{opened[0]}{mark()}{body}</{opened[1]}>")
                    else:  # una etiqueta que no se entiende: el párrafo de siempre (antes, TypeError al generar)
                        parts.append(f"<{item}{attr}>{mark()}{body}</{item}>")
                else:
                    parts.append(f"<{item}{attr}>{mark()}{body}</{item}>")
            if stamp:
                parts[own:] = [_stamp(part, k) for part in parts[own:]]
            if listed[at] and (at == len(blocks) - 1 or listed[at + 1] != listed[at]):
                parts.append("</ul>" if listed[at] in LIST_STYLES[:3] else "</ol>")
            if framed[at] and (at == len(blocks) - 1 or not framed[at + 1]
                               or box_kind(blocks[at + 1][1].align) != box_kind(b.align)):
                parts.append("</div>")
        # Los lectores con notas emergentes (Kobo, Kindle, Apple Books) ocultan el aside y lo muestran
        # al tocar la llamada; los demás lo dejan al final de la sección, con enlace de vuelta.
        tag, kind = ("div", "") if epub2 else ("aside", ' epub:type="footnote" role="doc-footnote"')
        if endnotes:
            all_notes += [(k, text, name) for k, text in notes]
        else:
            parts += [f'<{tag}{kind} class="nota" id="nota{k}"><p><a href="#ref{k}">{note_mark(k)}</a>'
                      f'{"." if note_style == "1" else ""} {text}</p></{tag}>' for k, text in notes]
        kinds[name] = _section_kind(title, is_chapter)
        shell = book.blocks[firsts[name]].shell if name in firsts else ()
        if shell and not shell[0] and not epub2:  # cabecera editada (EPUB 3: en EPUB 2 no valdría)
            page = BAD_XML.sub("", shell[1] + "\n".join(parts) + shell[2])
        else:
            page = _xhtml(html.unescape(heading), "\n".join(parts), lang, epub2, kinds[name])
        files[name] = link_targets(page, chapter_file.get)

    title_src = logo_src = ""  # ilustración de la página de título y logo, si van
    # por su image_key: el índice del bloque cambia al editar, la ilustración no
    data = next((b.image for b in book.blocks if title_image and b.kind == "image" and b.image
                 and image_key(b.image) == title_image), b"") if credits else b""
    if data:
        title_src = f"img/titulo.{'png' if data[:4] == b'\x89PNG' else 'jpg'}"
        images[title_src] = data
    if logo:
        try:
            data = Path(logo).read_bytes()
        except OSError:
            data = b""  # el archivo ya no está: el libro sale sin la página del logo
        if data[:4] == b"\x89PNG" or data[:3] == b"\xff\xd8\xff":
            logo_src = f"img/logo.{'png' if data[:4] == b'\x89PNG' else 'jpg'}"
            images[logo_src] = data
    synopsis = bool(synopsis and _rich(book.description))
    endnotes = bool(endnotes and all_notes)

    # el mismo libro exportado otra vez conserva su identificador: el lector no lo duplica ni pierde la posición
    uid = f"urn:uuid:{uuid.uuid5(uuid.NAMESPACE_URL, f'{book.series}|{book.volume}|{book.title}|{book.author}')}"
    title = html.escape(book.title)
    meta = _metadata(book, epub2)
    if not epub2:
        meta.append(f'<meta property="dcterms:modified">{datetime.now(timezone.utc):%Y-%m-%dT%H:%M:%SZ}</meta>')
        meta += _accessibility(bool(images))
    nav_props, cover_props = ("", "") if epub2 else (' properties="nav"', ' properties="cover-image"')
    manifest = [] if epub2 else [f'<item id="nav" href="nav.xhtml" media-type="application/xhtml+xml"{nav_props}/>']
    manifest += [  # EPUB 2 no tiene nav.xhtml: su índice es toc.ncx
        '<item id="ncx" href="toc.ncx" media-type="application/x-dtbncx+xml"/>',
        '<item id="css" href="style.css" media-type="text/css"/>',
        f'<item id="cover-image" href="cover.jpg" media-type="image/jpeg"{cover_props}/>',
        '<item id="cover" href="cover.xhtml" media-type="application/xhtml+xml"/>',
    ]
    # un separador hecho icono es SVG dentro del XHTML: EPUB 3 pide la propiedad svg en su archivo
    manifest += [f'<item id="s{k}" href="{name}" media-type="application/xhtml+xml"'
                 f'{" properties=\"svg\"" if not epub2 and "<svg" in files[name] else ""}/>' for k, name in enumerate(files)]
    manifest += [f'<item id="i{k}" href="{src}" media-type="image/{"png" if src.endswith(".png") else "jpeg"}"/>'
                 for k, src in enumerate(images)]
    fonts = {}  # ruta en el EPUB -> archivo de la carpeta fonts
    css = BASE_CSS + STYLES.get(style, STYLES["Clásico"])  # «Original» rehecho (EPUB 2): el clásico
    if whole_words:  # el PDF maquetado por MuPDF partía «mu-jer», «cue-ro» con hyphens: auto
        css += "p { -webkit-hyphens: none; hyphens: none; }\n"
    if font in FONTS:
        for weight, slant in (("400", "normal"), ("400", "italic"), ("700", "normal"), ("700", "italic")):
            fonts[f"fonts/{FONTS[font]}-{weight}-{slant}.ttf"] = FONT_DIR / f"{FONTS[font]}-{weight}-{slant}.ttf"
            css += (f'@font-face {{ font-family: "{font}"; font-weight: {weight}; font-style: {slant}; '
                    f'src: url("fonts/{FONTS[font]}-{weight}-{slant}.ttf"); }}\n')
        css += f'body {{ font-family: "{font}", serif; }}\n'
    elif font and Path(font).is_file():  # fuente propia: un solo archivo, el lector simula negrita y cursiva
        src, family = f"fonts/propia{Path(font).suffix.lower()}", re.sub(r'["\\]', "", Path(font).stem)
        fonts[src] = Path(font)  # nombre fijo: el del usuario puede llevar espacios o tildes, que rompen el href
        css += f'@font-face {{ font-family: "{family}"; src: url("{src}"); }}\nbody {{ font-family: "{family}", serif; }}\n'
    bundled = HEADING_FONTS.get(heading_font)
    if bundled or (heading_font and heading_font not in HEADING_FONT_CHOICES and Path(heading_font).is_file()):
        src = f"fonts/{bundled}" if bundled else f"fonts/titulos{Path(heading_font).suffix.lower()}"
        fonts[src] = FONT_DIR / bundled if bundled else Path(heading_font)
        css += (f'@font-face {{ font-family: "Titulos"; src: url("{src}"); }}\n'
                'h1, h1 span, h2 { font-family: "Titulos", serif; font-weight: normal; }\n')
    css += BOX_STYLES.get(box_style, "")
    css += css_extra
    # El CSS propio del editor, detrás: gana sobre el de la app y Estilo, Letra y Perfil siguen cambiándolo
    css += (book.css_overrides or {}).get("OEBPS/style.css", "")
    manifest += [f'<item id="f{k}" href="{src}" media-type="application/vnd.ms-opentype"/>' for k, src in enumerate(fonts)]
    toc_page = "contents.xhtml" if contents else "nav.xhtml"
    # Orden de la referencia (Sigil): portada, sinopsis, láminas, página de título, logo, índice, lectura, notas
    front = [next(iter(files))] if sections and sections[0][0] == "Ilustraciones" else []
    extra = [("synopsis", "sinopsis.xhtml", synopsis)] + [(name, name, True) for name in front] + [
        ("credits", "credits.xhtml", credits), ("logo", "logo.xhtml", bool(logo_src)),
        ("contents", "contents.xhtml", contents)]
    spine = ['<itemref idref="cover"/>']
    for ident, href, on in extra:
        if on and href in files:
            spine.append(f'<itemref idref="s{list(files).index(href)}"/>')
        elif on:
            manifest.append(f'<item id="{ident}" href="{href}" media-type="application/xhtml+xml"/>')
            spine.append(f'<itemref idref="{ident}"/>')
    spine += [f'<itemref idref="s{k}"/>' for k, name in enumerate(files) if name not in front]
    if endnotes:
        manifest.append('<item id="notas" href="notas.xhtml" media-type="application/xhtml+xml"/>')
        spine.append('<itemref idref="notas"/>')
    # Inicio de la lectura: el primer capítulo (no "Inicio", que son las láminas del principio)
    reading_start = next((name for name, sec in zip(files, sections) if sec[1]), next(iter(files), "cover.xhtml"))
    manifest_xml, spine_xml, meta_xml = "\n".join(manifest), "\n".join(spine), "\n".join(meta)
    opf_ns = ' xmlns:opf="http://www.idpf.org/2007/opf"' if epub2 else ""
    opf = f"""<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="{'2.0' if epub2 else '3.0'}" unique-identifier="uid">
<metadata xmlns:dc="http://purl.org/dc/elements/1.1/"{opf_ns}>
<dc:identifier id="uid">{uid}</dc:identifier>
<dc:title id="title">{title}</dc:title>
{meta_xml}
<dc:language>{lang}</dc:language>
<meta name="cover" content="cover-image"/>
</metadata>
<manifest>
{manifest_xml}
</manifest>
<spine toc="ncx">
{spine_xml}
</spine>
<guide>
<reference type="cover" title="Portada" href="cover.xhtml"/>
{'' if epub2 and not contents else f'<reference type="toc" title="Índice" href="{toc_page}"/>'}
<reference type="text" title="Inicio de la lectura" href="{reading_start}"/>
</guide>
</package>
"""
    # Índice en dos niveles: cada sección y, dentro, sus subtítulos con enlace a su ancla.
    items, shown, points, order = [], [], [], 0
    for (name, sec) in zip(files, sections):
        t = sec[0]
        subs = subtitles.get(name, [])
        children = "".join(f'<li><a href="{name}#{anchor}">{text}</a></li>' for anchor, text in subs)
        children = f"<ol>{children}</ol>" if subs else ""
        items.append(f'<li><a href="{name}">{fix(html.escape(t, quote=False))}</a>{children}</li>')
        minutes = reading_minutes([b for _, b in sec[2]]) if reading else 0
        extra = f' <span class="min">· {minutes} min</span>' if minutes else ""
        shown.append(f'<li><a href="{name}">{fix(html.escape(t, quote=False))}</a>{extra}{children}</li>')
        order += 1  # playOrder: el capítulo antes que sus subtítulos, todos correlativos
        point = (f'<navPoint id="n{order}" playOrder="{order}"><navLabel><text>{fix(html.escape(t, quote=False))}</text></navLabel>'
                 f'<content src="{name}"/>')
        for anchor, text in subs:
            order += 1
            point += (f'<navPoint id="n{order}" playOrder="{order}"><navLabel><text>{text}</text></navLabel>'
                      f'<content src="{name}#{anchor}"/></navPoint>')
        points.append(point + "</navPoint>")
    # El índice del lector también lleva las páginas preliminares, en el orden del libro; toc.ncx no: es el índice
    # del PDF (write_pdf) y su «Contenido» numera solo la lectura
    entry = lambda href, text: f'<li><a href="{href}">{text}</a></li>'
    items = ([entry("cover.xhtml", "Cubierta")] + [entry("sinopsis.xhtml", "Sinopsis")] * synopsis
             + items[:len(front)] + [entry("credits.xhtml", "Página de título")] * bool(credits)
             + [entry("contents.xhtml", "Contenido")] * bool(contents) + items[len(front):]
             + [entry("notas.xhtml", "Notas")] * endnotes)
    items, shown, points = "\n".join(items), "\n".join(shown), "\n".join(points)
    # Puntos de referencia: los botones "Ir a la portada / al índice / al inicio" de los lectores
    marks = [("cover", "cover.xhtml", "Portada")] + [("titlepage", "credits.xhtml", "Página de título")] * bool(credits)
    marks += [("toc", toc_page, "Índice"), ("bodymatter", reading_start, "Inicio de la lectura")]
    for etype, label in (("prologue", "Prólogo"), ("epilogue", "Epílogo"), ("afterword", "Palabras del autor")):
        found = next((name for name in files if kinds[name][1] == etype), None)
        marks += [(etype, found, label)] if found else []
    marks += [("endnotes", "notas.xhtml", "Notas")] * endnotes
    landmarks = ('<nav epub:type="landmarks" id="landmarks" hidden="hidden"><ol>'
                 + "".join(f'<li><a epub:type="{etype}" href="{href}">{label}</a></li>' for etype, href, label in marks)
                 + '</ol></nav>')
    page_list = ('\n<nav epub:type="page-list" id="page-list" hidden="hidden"><ol>'
                 + "".join(f'<li><a href="{name}#pg{page}">{page}</a></li>' for name, page in pages)
                 + "</ol></nav>") if pages else ""
    nav = _xhtml("Índice", f'<nav epub:type="toc" role="doc-toc" id="toc"><h1>Índice</h1><ol>\n{items}\n</ol></nav>\n{landmarks}'
                 f"{page_list}", lang)
    contents_page = _xhtml("Contenido", f'<h1 class="toc" id="titulo">Contenido</h1>\n<ol class="toc">\n{shown}\n</ol>',
                           lang, epub2, ("frontmatter", "", ""))
    ncx = f"""<?xml version="1.0" encoding="utf-8"?>
<ncx xmlns="http://www.daisy.org/z3986/2005/ncx/" version="2005-1">
<head><meta name="dtb:uid" content="{uid}"/></head>
<docTitle><text>{title}</text></docTitle>
<navMap>
{points}
</navMap>
</ncx>
"""
    doc_cover = "" if epub2 else ' role="doc-cover"'
    cover = _xhtml(book.title, f'<div class="img"><img{doc_cover} src="cover.jpg" alt="Portada"/></div>', lang, epub2,
                   ("frontmatter", "cover", ""))
    credits_page = _title_page(book, title_src, lang, epub2)
    synopsis_page = _xhtml("Sinopsis", '<h1 id="titulo">Sinopsis</h1>\n'
                           + "\n".join(f"<p>{line}</p>" for line in _rich(book.description)), lang, epub2,
                           ("frontmatter", "abstract", "doc-abstract"))
    logo_page = _xhtml("Logo", f'<div class="logo"><img src="{logo_src}" alt="Logo"/></div>', lang, epub2,
                       ("frontmatter", "colophon", "doc-colophon"))
    back = "" if epub2 else ' role="doc-backlink"'
    notes_page = _xhtml("Notas", '<h1 id="titulo">Notas</h1>\n<ol class="notes">\n' + "\n".join(
        f'<li id="nota{k}"><p><a href="{where}#ref{k}"{back}>{note_mark(k)}</a> {text}</p></li>'
        for k, text, where in all_notes) + "\n</ol>", lang, epub2, ("backmatter", "endnotes", "doc-endnotes"))

    # Solo se escriben estas páginas: sus caracteres (y los del índice y las notas) son los que necesita la fuente.
    written = [cover, nav, *files.values()]
    if contents:
        written.append(contents_page)
    written.extend(page for on, _, page in ((credits, "credits.xhtml", credits_page),
                                            (synopsis, "sinopsis.xhtml", synopsis_page),
                                            (logo_src, "logo.xhtml", logo_page), (endnotes, "notas.xhtml", notes_page))
                   if on)
    chars = _needed_chars(written)

    tmp = partial_path(out_path)
    try:
        # la vista previa sin comprimir: comprimir era más de un tercio de lo que tardaba al escribir
        with zipfile.ZipFile(tmp, "w", zipfile.ZIP_STORED if preview else zipfile.ZIP_DEFLATED) as z:
            z.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
            z.writestr("META-INF/container.xml", CONTAINER)
            z.writestr("OEBPS/content.opf", BAD_XML.sub("", opf))  # metadatos pegados con controles
            if not epub2:  # en EPUB 2 el índice es toc.ncx
                z.writestr("OEBPS/nav.xhtml", nav)
            if contents:
                z.writestr("OEBPS/contents.xhtml", contents_page)
            for on, name, text in ((credits, "credits.xhtml", credits_page), (synopsis, "sinopsis.xhtml", synopsis_page),
                                   (logo_src, "logo.xhtml", logo_page), (endnotes, "notas.xhtml", notes_page)):
                if on:
                    z.writestr(f"OEBPS/{name}", _kepub(text) if kepub else text)
            z.writestr("META-INF/com.apple.ibooks.display-options.xml", APPLE_OPTIONS)
            z.writestr("OEBPS/toc.ncx", BAD_XML.sub("", ncx))
            z.writestr("OEBPS/style.css", css)
            z.writestr("OEBPS/cover.xhtml", cover)
            cover_data = _shrink(book.cover, limit) if limit and book.cover else book.cover
            if cover_data[:4] == b"\x89PNG":  # ilustración con transparencia como portada: cover.jpg es JPEG
                cover_data = _jpeg(_rgb(pymupdf.Pixmap(cover_data), alpha=False), 90)
            z.writestr("OEBPS/cover.jpg", cover_data)
            total, done = len(files) + len(images) + 1, 1
            if progress:
                progress(done, total)
            for name, text in files.items():
                z.writestr(f"OEBPS/{name}", _kepub(text) if kepub else text)
                done += 1
                if progress:
                    progress(done, total)
            for src, data in images.items():
                data = _trim(data) if trim else data
                data = _gray(data) if gray else data
                z.writestr(f"OEBPS/{src}", _shrink(data, limit) if limit else data)
                done += 1
                if progress:
                    progress(done, total)
            reduced = {}  # una misma fuente puede servir de texto y de títulos: reducirla una sola vez
            for src, path in fonts.items():
                if path not in reduced:
                    # la vista previa no se lleva a ningún lector: reducir eran ~0,3 s por fuente cada vez
                    reduced[path] = path.read_bytes() if preview else _subset_font(path.read_bytes(), chars)
                z.writestr(f"OEBPS/{src}", reduced[path])
        os.replace(tmp, out_path)
    except Exception:
        if os.path.exists(tmp):
            os.remove(tmp)
        raise
    return firsts


XHTML = "{http://www.w3.org/1999/xhtml}"
PART_TITLE = re.compile(r"(parte|volumen|libro|part|book)\b", re.I)  # portadillas: sin texto a propósito

# Tamaños del PDF: (ancho, alto en puntos, letra). A5 para leer o imprimir; 6″ para lectores que leen mal el EPUB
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


IMAGE_MAGIC = {"image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG", "image/gif": b"GIF8"}  # primeros bytes


def _zip_path(base, href):
    """Ruta dentro del zip de href (relativo, con %20…) escrito en el archivo base."""
    href = urllib.parse.unquote(href.split("#")[0])
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), href)) if href else base


@registro.timed
def check_epub(path):
    """Revisa un EPUB ya escrito: XML válido, mimetype el primero y sin comprimir, ningún archivo, imagen
    ni enlace (también «#ancla» del mismo archivo) que falte, imágenes del tipo declarado y ningún capítulo
    vacío (salvo portadillas como "Parte uno"). Devuelve los problemas, en español."""
    problems = []
    manifest = {}
    with zipfile.ZipFile(path) as z:
        raw_names = z.namelist()
        names = set(raw_names)
        counts = collections.Counter(raw_names)
        for name, count in counts.items():
            if count > 1:
                problems.append(f"Entrada duplicada en el zip: {name}")

        first = z.infolist()[0] if z.infolist() else None
        if first is None or first.filename != "mimetype" or first.compress_type != zipfile.ZIP_STORED:
            problems.append("El archivo mimetype no va el primero y sin comprimir: algunos lectores no abren el libro")

        # El OPF donde diga container.xml (Sigil y Calibre no usan OEBPS/content.opf); las rutas, desde cada archivo
        try:
            container = ET.fromstring(decode_xml(z.read("META-INF/container.xml")))
            opf_path = next(e.get("full-path") for e in container.iter() if e.tag.endswith("rootfile"))
        except (KeyError, StopIteration, ET.ParseError):
            opf_path = "OEBPS/content.opf"
        base = posixpath.dirname(opf_path) + "/" if "/" in opf_path else ""

        trees = {}
        if opf_path in names:
            try:
                opf = ET.fromstring(decode_xml(z.read(opf_path)))
                trees[opf_path] = opf
                for item in opf.iter():
                    if item.tag.split("}")[-1] == "item":
                        href, kind = _zip_path(opf_path, item.get("href", "")), item.get("media-type", "")
                        manifest[href] = kind
                        if href not in names:
                            problems.append(f"Falta {item.get('href')}, declarado en content.opf")
                        # vacía (libro sin portada) no es de otro tipo
                        elif kind in IMAGE_MAGIC and (head := z.open(href).read(4)) and not head.startswith(IMAGE_MAGIC[kind]):
                            problems.append(f"{item.get('href')} no es una imagen {kind[6:].upper()}, aunque así se declara")
            except ET.ParseError as e:
                problems.append(f"{opf_path}: XML no válido ({e})")

        # Validar XML de .xhtml, .opf, .ncx y archivos declarados como application/xhtml+xml (.html, .htm)
        xml_targets = sorted({n for n in names if n.endswith((".xhtml", ".opf", ".ncx"))} |
                             {href for href, kind in manifest.items() if kind == "application/xhtml+xml" and href in names})
        for name in xml_targets:
            if name not in trees:
                try:
                    trees[name] = ET.fromstring(decode_xml(z.read(name)))
                except ET.ParseError as e:
                    problems.append(f"{name}: XML no válido ({e})")

        # Avisar de los XHTML del zip que no están en el manifiesto
        if opf_path in trees:
            for name in sorted(n for n in names if n.endswith(".xhtml")):
                if name not in manifest:
                    problems.append(f"El archivo {name} no está en el manifiesto")

    ids = {name: {e.get("id") for e in tree.iter() if e.get("id")} for name, tree in trees.items()}
    for name, tree in trees.items():
        if not (name.endswith((".xhtml", ".html", ".htm")) or manifest.get(name) == "application/xhtml+xml"):
            continue
        shown = name.removeprefix(base)
        for img in tree.iter(XHTML + "img"):
            if not img.get("src", "").startswith("data:") and _zip_path(name, img.get("src", "")) not in names:
                problems.append(f"{shown}: falta la imagen {img.get('src')}")
        for a in tree.iter(XHTML + "a"):
            target, _, anchor = a.get("href", "").partition("#")
            file = _zip_path(name, target) if target else name  # «#nota3»: ancla del mismo archivo
            if ((target or anchor) and not re.match(r"[a-z][\w+.-]*:", target)  # https:, mailto:
                    and (file not in names or (anchor and anchor not in ids.get(file, ())))):
                problems.append(f"{shown}: enlace roto a {a.get('href')}")
        h1 = next(tree.iter(XHTML + "h1"), None)
        if (re.fullmatch(r"OEBPS/sec\d+\.xhtml", name) and h1 is not None
                and not any(True for _ in tree.iter(XHTML + "p")) and not any(True for _ in tree.iter(XHTML + "img"))):
            title = " ".join("".join(h1.itertext()).split())
            if not PART_TITLE.match(title):
                problems.append(f"Capítulo vacío: {title}")
    return problems


@registro.timed
def check_accessibility(path):
    """Revisa la accesibilidad de un EPUB ya escrito: texto alternativo de las imágenes, idioma de cada página,
    títulos que no saltan de nivel, role en las notas y el índice de EPUB 3, y los metadatos de accesibilidad
    (schema:accessMode). Son avisos, no errores: el libro abre igual. Devuelve los avisos, en español, sin
    repetir ninguno."""
    warnings = []
    seen = set()
    epub_type = "{http://www.idpf.org/2007/ops}type"
    xml_lang = "{http://www.w3.org/XML/1998/namespace}lang"
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        try:
            container = ET.fromstring(decode_xml(z.read("META-INF/container.xml")))
            opf_path = next(e.get("full-path") for e in container.iter() if e.tag.endswith("rootfile"))
        except (KeyError, StopIteration, ET.ParseError):
            opf_path = "OEBPS/content.opf"
        base = posixpath.dirname(opf_path) + "/" if "/" in opf_path else ""
        manifest, opf = {}, None
        if opf_path in names:
            try:
                opf = ET.fromstring(decode_xml(z.read(opf_path)))
            except ET.ParseError:
                pass  # XML roto: lo dice check_epub
        if opf is not None:
            for item in opf.iter():
                if item.tag.split("}")[-1] == "item":
                    manifest[_zip_path(opf_path, item.get("href", ""))] = item.get("media-type", "")
        epub3 = (opf.get("version") or "").strip().startswith("3") if opf is not None else False
        targets = sorted({n for n in names if n.endswith((".xhtml", ".html", ".htm"))} |
                         {href for href, kind in manifest.items()
                          if kind == "application/xhtml+xml" and href in names})
        for name in targets:
            try:
                tree = ET.fromstring(decode_xml(z.read(name)))
            except ET.ParseError:
                continue  # XML roto: lo dice check_epub
            shown = name.removeprefix(base)
            # Los enlaces de <nav epub:type="landmarks"> no son notas ni el índice: no llevan role
            landmarks = set()
            for nav in tree.iter():
                tokens = (nav.get(epub_type) or nav.get("epub:type") or "").split()
                if nav.tag.rsplit("}", 1)[-1] == "nav" and "landmarks" in tokens:
                    landmarks.update(id(e) for e in nav.iter())

            def add(message):
                if message not in seen:  # un aviso por archivo y tipo, no por elemento
                    seen.add(message)
                    warnings.append(message)

            last = 0  # nivel del título anterior en este archivo
            for e in tree.iter():
                if id(e) in landmarks:
                    continue
                tag = e.tag.rsplit("}", 1)[-1]
                if tag == "html" and not (e.get("lang") or e.get(xml_lang)):
                    add(f"{shown}: sin idioma (lang)")
                elif tag == "img" and e.get("alt") is None:  # alt="" sí vale: es decorativa
                    add(f"{shown}: imagen sin texto alternativo ({e.get('src', '')})")
                elif re.fullmatch(r"h[1-6]", tag):
                    level = int(tag[1])
                    if last and level > last + 1:
                        add(f"{shown}: el título salta de h{last} a h{level}")
                    last = level
                if epub3:  # epub:type es una lista: «bodymatter chapter», «footnote rearnote»
                    for etype in (e.get(epub_type) or e.get("epub:type") or "").split():
                        if (etype in ("noteref", "footnote", "endnote", "endnotes", "backlink", "toc")
                                and not e.get("role")):
                            add(f'{shown}: epub:type="{etype}" sin role (los lectores de pantalla usan role)')
        if epub3 and not any((e.get("property") or "").strip() == "schema:accessMode" for e in opf.iter()):
            if "Faltan los metadatos de accesibilidad (schema:accessMode)" not in seen:
                warnings.append("Faltan los metadatos de accesibilidad (schema:accessMode)")
    return warnings
