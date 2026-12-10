"""Modelo del libro, series y composición de tomos."""

import html
import re
from dataclasses import dataclass, field, replace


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
    lead: float = 0.0      # ancho estimado de la primera palabra
    italic: bool = False   # cursiva en toda la línea
    drop_cap: bool = False
    cap_inset: bool = False  # la línea deja sitio a la capitular de arriba
    typeface: tuple = ()    # fuente, color y énfasis del tramo dominante
    subtitle: bool = False  # el estilo identifica un apartado sin entrada propia en el índice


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


