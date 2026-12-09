"""Prepara libros y ejecuta conversiones individuales, por lotes y en ómnibus."""

import contextlib
import html
from lnc.motor import convert
from lnc.ventana.rows import plan as _plan
from pathlib import Path
from .chapters import _block_title
from .constants import BOOK_FIELDS, EPUB_DEFAULTS, HEADING_OWN, LANG, TOC_TITLES
from .paths import _epub_name, _font_file, _has_epub, _image_file, _network_path, _out, _sources
from .review import _fit_review, _inherited, _replay, _review_for


def _toc_page(doc):
    """Página del índice impreso (desde 0) entre las 30 primeras de doc; None si no lo tiene."""
    for n in range(min(30, doc.page_count if doc else 0)):
        if any(line.strip().lower() in TOC_TITLES for line in doc[n].get_text().splitlines()):
            return n
    return None


def _analyze(pdf, progress=None):
    """convert.analyze, las ilustraciones repetidas, el informe de calidad y la página del índice impreso, en el
    proceso de trabajo: en la ventana congelaban al abrir (Kage 5: 2,4 s las repetidas; Nageki 1: 0,9 s el informe;
    Strange Grief 1: 0,8 s leer sus 30 primeras páginas buscando el índice)."""
    book = convert.analyze(pdf, progress)
    # Word: su vista previa es un EPUB escrito aquí; en la ventana congelaba al abrir. Antes de la revisión: el original
    preview = convert.docx_preview(book) if str(pdf).lower().endswith(".docx") else None
    _fit_review(pdf, book)
    doc = convert.open_pdf(pdf, preview=preview)
    if doc is not None:
        with contextlib.closing(doc):  # la ventana lo abre sin volver a recorrerlo
            shown = {"toc": _toc_page(doc), "jpx": doc.jpx}
    else:
        shown = {"toc": None, "jpx": []}
    if preview:
        shown["docx"] = preview
    return book, convert.duplicate_images(book), convert.quality_report(book), convert.report_memos(), shown


def _write_options(state, breaks=()):
    """Opciones de write_epub a partir de una revisión, de los campos de la ventana o de lo heredado."""
    lang, style = str(state.get("lang", "es")).strip(), state.get("style")
    font, path = state.get("font"), _font_file(state.get("font_file"))
    return {"lang": lang if LANG.fullmatch(lang) else "es",
            "typography": bool(state.get("typography", True)),
            "style": style if style in convert.STYLES or style == convert.ORIGINAL else "Clásico",
            "separator": convert.separator_choice(str(state.get("separator", "Según el estilo"))),
            "separator_icon": icon if (icon := str(state.get("separator_icon") or "")).startswith("<svg") else "",
            "shrink": int(state.get("shrink_size") or convert.SHRINK) if state.get("shrink", True) else False,
            "replacements": [tuple(rule) for rule in state.get("replacements", [])],
            "credits": bool(state.get("credits")), "gray": bool(state.get("gray")), "trim": bool(state.get("trim")),
            "font": font if font in convert.FONTS
            else path if path and Path(path).name == font and Path(path).is_file() else "",
            "epub2": bool(state.get("epub2")), "reading": bool(state.get("reading")), "kepub": bool(state.get("kepub")),
            "horizontal": bool(state.get("horizontal", True)),
            "contents": bool(state.get("contents", True)), "hyphenate": bool(state.get("hyphenate")), "breaks": list(breaks),
            "synopsis": bool(state.get("synopsis", True)), "endnotes": bool(state.get("endnotes")),
            "note_style": note if (note := str(state.get("note_style", "1"))) in convert.NOTE_STYLES else "1",
            "box_style": box if (box := str(state.get("box_style", "Sencillo"))) in convert.BOX_STYLES else "Sencillo",
            "heading_font": _heading_font(state), "logo": _image_file(state.get("logo")),
            "title_image": str(state.get("title_image") or ""),
            "alts": {str(k): str(v) for k, v in state["alts"].items()} if isinstance(state.get("alts"), dict) else {}}


def _heading_font(state):
    """Letra de los títulos de write_epub: una de las incluidas o la ruta de la propia si sigue en su sitio."""
    choice = str(state.get("heading_font", ""))
    if choice in convert.HEADING_FONTS:
        return choice
    return _font_file(state.get("heading_font_file")) if choice == HEADING_OWN else ""


def _write_pdf(book, chapters, out, removed, options, size, progress=None):
    """convert.write_pdf en el proceso de trabajo (maquetar un libro largo tarda unos segundos)."""
    convert.write_pdf(book, chapters, out, size, progress, removed=removed, **options)
    return []


def _write_checked(book, chapters, out, removed, options, progress=None):
    """write_epub y, en el mismo proceso de trabajo, check_epub: devuelve los problemas del EPUB."""
    convert.write_epub(book, chapters, out, removed=removed, progress=progress, **options)
    rebuilt = ["EPUB 2 no admite el HTML del EPUB original: el libro se rehízo con el aspecto de la app."
               ] if book.origin and options.get("epub2") else []
    return rebuilt + convert.check_epub(out)


def _cover_image(doc, choice, book=None):
    """Portada elegida: ("page", n) es una página del PDF (desde 0); ("file", ruta), una imagen;
    ("image", k), la ilustración del bloque k; ("text", ""), la dibujada con los datos del libro."""
    kind, value = choice
    if kind == "text":
        return convert.text_cover(book)
    if kind == "page":
        if doc is None:
            raise convert.BookError("Este formato no tiene páginas fijas para tomar como portada.")
        return convert._render(doc[value], crop=True)
    if kind == "image":
        return book.blocks[int(value)].image
    if _network_path(value):
        raise convert.BookError("La imagen está en una carpeta de red: cópiala al equipo y elígela desde ahí.")
    return convert.load_cover(value)


def _all_caps(titles):
    """Los títulos vienen en MAYÚSCULAS (Re Zero 1): al menos 4 de cada 5."""
    titles = [t for t in titles if any(c.isalpha() for c in t)]
    return bool(titles) and sum(t.isupper() for t in titles) >= 0.8 * len(titles)


def _prepare(pdf, options):
    """Un PDF listo para escribir sin pasar por la ventana: con su revisión guardada si la hay y, si no,
    con lo detectado y los datos heredados de otro tomo de la serie (options: las opciones de la ventana
    para los PDF sin revisión). Devuelve (book, chapters, removed, state)."""
    book = convert.analyze(pdf)
    _fit_review(pdf, book)
    state = _review_for(pdf, book)
    if state:
        _replay(book, state)
        chapters, removed, breaks = _plan(book, state["rows"])
    else:
        state = {**options, **(EPUB_DEFAULTS if book.origin else {}), **_inherited(pdf, book.series)}
        state["author"] = book.author or state.get("author", "")
        chapters = [(k, _block_title(book.blocks[k])) for k in book.candidates]
        removed, breaks = convert.link_sections(book), []
        for k in convert.duplicate_images(book):
            book.blocks[k].keep = False
        heads = [k for k, b in enumerate(book.blocks) if b.kind == "heading"]
        if state.get("autocase") and _all_caps([convert._plain(book.blocks[k]) for k in heads]):
            words = convert.body_words(book)
            chapters = [(k, convert.spanish_case(t, words)) for k, t in chapters]
            for k in heads:
                book.blocks[k].html = html.escape(convert.spanish_case(convert._plain(book.blocks[k]), words))
    for name in BOOK_FIELDS:
        if name in state:
            setattr(book, name, str(state[name]).strip())
    if state.get("cover"):
        try:
            doc = convert.open_pdf(pdf)
            if doc is not None:
                with contextlib.closing(doc):
                    book.cover = _cover_image(doc, state["cover"], book)
            else:
                book.cover = _cover_image(None, state["cover"], book)
        except Exception:
            pass  # la imagen de portada ya no existe: se queda la del original
    state["_breaks"] = breaks
    return book, chapters, removed, state


def _batch_partials(pdfs):
    """Los EPUB a medio escribir que _batch puede dejar junto a cada PDF (normal o KEPUB, según su revisión)."""
    return [convert.partial_path(_epub_name(_out(pdf), kepub)) for pdf in pdfs for kepub in (False, True)]


def _batch(pdfs, options, progress=None):
    """Convierte varios PDF, cada uno junto a su EPUB (ver _prepare). Devuelve [(nombre del PDF,
    error o "", problemas del EPUB según check_epub)]."""
    results = []
    for n, pdf in enumerate(pdfs):
        try:
            book, chapters, removed, state = _prepare(pdf, options)
            written = _write_options(state, state["_breaks"])
            problems = _write_checked(book, chapters, _epub_name(_out(pdf), written["kepub"]),
                                      removed, written)
            results.append((Path(pdf).name, "", problems))
        except Exception as e:
            results.append((Path(pdf).name, str(e) or type(e).__name__, []))
        if progress:
            progress(n + 1, len(pdfs))
    return results


WATCH_MS = 10_000  # cada cuánto se mira la carpeta vigilada


def _ready(folder, sizes, skip):
    """PDF de la carpeta vigilada listos para convertir: sin EPUB, fuera de skip y con el mismo tamaño
    que en la vuelta anterior (si cambia, aún se está copiando o descargando).
    Devuelve (listos, {pdf: tamaño} para la vuelta siguiente)."""
    ready, now = [], {}
    for pdf in _sources(folder):
        if str(pdf) in skip or _has_epub(pdf):
            continue
        try:
            now[str(pdf)] = size = pdf.stat().st_size
        except OSError:
            continue
        if size and sizes.get(str(pdf)) == size:
            ready.append(str(pdf))
    return ready, now


def _omnibus(pdfs, out, options, progress=None):
    """Recopilatorio: los tomos, en el orden dado, en un solo EPUB (convert.combine). Las opciones
    son las de la ventana; los datos del libro, los del primer tomo. Devuelve los problemas del EPUB."""
    parts = []
    for n, pdf in enumerate(pdfs):
        book, chapters, removed, state = _prepare(pdf, options)
        parts.append((book, chapters, removed, state["_breaks"]))
        if progress:
            progress(n + 1, len(pdfs) + 1)
    first, last = parts[0][0], parts[-1][0]
    title = (f"{first.series} - Volúmenes {first.volume}-{last.volume}" if first.series and first.volume and last.volume
             else f"{first.title} (recopilatorio)")
    book, chapters, removed, breaks = convert.combine(parts, title)
    problems = _write_checked(book, chapters, out, removed, _write_options(options, breaks))
    if progress:
        progress(len(pdfs) + 1, len(pdfs) + 1)
    return problems
