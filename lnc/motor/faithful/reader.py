"""Lectura del EPUB, su manifiesto, sus metadatos y sus estilos."""
import functools
import html
import posixpath
import re
import xml.etree.ElementTree as ET
import zipfile

from lnc.motor import convert
from lnc.util import registro

from .markup import (
    EMPTY_MARK, HEADINGS, TRAILING_MARKS, _attr, _descendants, _normal, _plain, _resolve, _start_tag, leaves, parse,
)

MAX_ZIP_ENTRY_BYTES = convert.MAX_ZIP_ENTRY_BYTES
MAX_ZIP_TOTAL_BYTES = convert.MAX_ZIP_TOTAL_BYTES
MAX_IMAGE_PIXELS = convert.MAX_IMAGE_PIXELS
decode_xml = convert.decode_xml
xml_to_utf8 = convert.xml_to_utf8

OPF_NS = "{http://www.idpf.org/2007/opf}"
DC = "{http://purl.org/dc/elements/1.1/}"


def package(z):
    """(ruta del OPF, árbol del OPF, {id: (ruta, media-type, properties)}, [ids del spine], id del toc NCX)."""
    container = ET.fromstring(decode_xml(z.read("META-INF/container.xml")))
    path = next(e.get("full-path") for e in container.iter() if e.tag.endswith("rootfile"))
    opf = ET.fromstring(decode_xml(z.read(path)))
    # Acepta prefijos opcionales en el tag (<opf:item> o <item>)
    items = {i.get("id"): (_resolve(path, i.get("href", "")), i.get("media-type", ""), i.get("properties", ""))
             for i in opf.iter() if i.tag.split("}")[-1] == "item" and i.get("id")}
    spine = next((e for e in opf.iter() if e.tag.split("}")[-1] == "spine"), None)
    order = [r.get("idref") for r in spine.iter() if r.tag.split("}")[-1] == "itemref" and r.get("idref") in items] if spine is not None else []
    return path, opf, items, order, (spine.get("toc", "") if spine is not None else "")


FILE_GROUPS = (("Texto", (".xhtml", ".html", ".htm")), ("Estilos", (".css",)),
               ("Imágenes", (".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".bmp")),
               ("Tipos de letra", (".ttf", ".otf", ".woff", ".woff2")))


def file_groups(z):
    """Archivos del EPUB en los grupos del explorador de Calibre: [(grupo, [rutas])], sin los vacíos. El texto en
    orden de lectura (spine) y lo demás por nombre; «mimetype» no es del libro, es la marca del zip."""
    try:
        _, _, items, order, _ = package(z)
        rank = {items[i][0]: n for n, i in enumerate(order)}
    except Exception:  # sin OPF legible: todo por nombre
        rank = {}
    groups = {name: [] for name, _ in FILE_GROUPS} | {"Miscelánea": []}
    names = (n for n in z.namelist() if not n.endswith("/") and n != "mimetype")
    for name in sorted(names, key=lambda n: (rank.get(n, len(rank)), n)):
        groups[next((g for g, ends in FILE_GROUPS if name.lower().endswith(ends)), "Miscelánea")].append(name)
    return [(group, files) for group, files in groups.items() if files]


def toc_labels(z, items, ncx_id):
    """{archivo: nombre en el índice}: del nav de EPUB 3 o, si no hay, del toc.ncx. El primero de cada archivo.
    Un nav o toc.ncx roto o ausente no impide abrir el libro (se ignora la tabla)."""
    labels = {}
    nav = next((p for p, kind, props in items.values() if "nav" in props.split()), None)
    if nav:
        try:
            text = decode_xml(z.read(nav))
            toc = re.search(r"<nav\b[^>]*epub:type=\"[^\"]*\btoc\b[^\"]*\"[^>]*>(.*?)</nav>", text, re.S)
            for href, label in re.findall(r"<a\b[^>]*href=\"([^\"]*)\"[^>]*>(.*?)</a>", toc.group(1) if toc else "", re.S):
                labels.setdefault(_resolve(nav, href), _plain(label))
        except (KeyError, *ZIP_ERRORS):
            pass  # nav ausente o roto: el libro se abre sin sus nombres
    if not labels and ncx_id in items:
        ncx = items[ncx_id][0]
        try:
            for point in ET.fromstring(decode_xml(z.read(ncx))).iter():
                if point.tag.endswith("navPoint"):
                    text = next((t.text for t in point.iter() if t.tag.endswith("text")), "") or ""
                    content = next((c.get("src") for c in point if c.tag.endswith("content")), "")
                    if content:
                        labels.setdefault(_resolve(ncx, content), " ".join(text.split()))
        except (KeyError, ET.ParseError, ValueError, *ZIP_ERRORS):
            pass  # NCX ausente o roto (KeyError «There is no item named…»): el libro se abre sin sus nombres
    return labels


def _meta(opf, book):
    """Datos del OPF al libro: lo que la ventana muestra en «Editar datos» y «Más datos…»."""
    meta = opf.find(OPF_NS + "metadata")
    refines = {}  # id -> {propiedad: [valores]}
    for m in meta.iter(OPF_NS + "meta"):
        if m.get("refines"):
            refines.setdefault(m.get("refines")[1:], {}).setdefault(m.get("property"), []).append(
                ((m.text or "").strip(), m.get("{http://www.w3.org/XML/1998/namespace}lang", "")))
    names = {m.get("name"): m.get("content", "") for m in meta.iter(OPF_NS + "meta") if m.get("name")}
    role = lambda e: (refines.get(e.get("id"), {}).get("role", [("", "")])[0][0]
                      or e.get(OPF_NS + "role", "") or e.get("role", ""))
    people = {}
    for e in list(meta.iter(DC + "creator")) + list(meta.iter(DC + "contributor")):
        value = (e.text or "").strip()
        r = role(e) or ("aut" if e.tag == DC + "creator" else "")
        if value:
            people.setdefault(r, []).append((value, e))
    native = lambda r: " & ".join(next((v for v, lang in refines.get(e.get("id"), {}).get("alternate-script", [])
                                        if lang.startswith("ja") and lang != "ja-Latn"), "")
                                  for _, e in people.get(r, [])).strip(" &")
    for field, r in (("author", "aut"), ("translator", "trl"), ("illustrator", "ill"), ("proofreader", "pfr"),
                     ("editor", "edt"), ("epub_by", "mrk"), ("distributor", "dst")):
        setattr(book, field, " & ".join(v for v, _ in people.get(r, [])))
    book.author_native, book.illustrator_native = native("aut"), native("ill")
    title = meta.find(DC + "title")
    if title is not None and (title.text or "").strip():
        book.title = title.text.strip()
        for value, lang in refines.get(title.get("id"), {}).get("alternate-script", []):
            if lang == "ja-Latn":
                book.romaji_title = value
            elif lang.startswith("ja"):
                book.original_title = value
    book.publisher = " & ".join((e.text or "").strip() for e in meta.iter(DC + "publisher") if (e.text or "").strip())
    description = meta.find(DC + "description")
    if description is not None and description.text:
        text = re.sub(r"<br\s*/?>|</p>", "\n", description.text)
        text = re.sub(r"</?(?:b|strong)>", "**", text)
        text = re.sub(r"</?(?:i|em)>", "*", text)
        book.description = "\n".join(line.strip() for line in html.unescape(convert.TAGS.sub("", text)).splitlines()
                                     if line.strip())
    book.subjects = ", ".join((e.text or "").strip() for e in meta.iter(DC + "subject") if (e.text or "").strip())
    date = meta.find(DC + "date")
    book.date = (date.text or "").strip()[:10] if date is not None else ""
    kind = meta.find(DC + "type")
    book.book_type = (kind.text or "").strip() if kind is not None and (kind.text or "").strip() != "Novela ligera" else ""
    for e in meta.iter(DC + "identifier"):
        value = (e.text or "").strip()
        if value.lower().startswith("urn:isbn:") or e.get(OPF_NS + "scheme", "").upper() == "ISBN":
            if len(convert._isbn(value.split(":")[-1])) >= len(convert._isbn(book.isbn)):  # el de 13 cifras gana
                book.isbn = value.split(":")[-1]
        elif value.lower().startswith("urn:amazon:"):
            book.asin = value.split(":")[-1]
        elif re.match(r"https?://", value):
            book.source_url = value
    collections = {m.get("id"): ((m.text or "").strip(), m.get("refines")) for m in meta.iter(OPF_NS + "meta")
                   if m.get("property") == "belongs-to-collection"}
    for ident, (name, parent) in collections.items():
        props = refines.get(ident, {})
        if parent:
            book.franchise = name
        elif props.get("collection-type", [("", "")])[0][0] == "series" or not book.series:
            book.series = name
            book.volume = props.get("group-position", [("", "")])[0][0]
    book.series = names.get("calibre:series") or book.series
    book.volume = names.get("calibre:series_index", "").removesuffix(".0") or book.volume
    try:
        stars = float(names.get("calibre:rating", "0")) / 2
        book.rating = (f"{stars:g}".replace(".", ",")) if stars else ""
    except ValueError:
        pass


# Texto en horizontal sobre un EPUB japonés en vertical: se lee de izquierda a derecha, como un libro en español
HORIZONTAL_CSS = """
html, body, html * { writing-mode: horizontal-tb !important; -epub-writing-mode: horizontal-tb !important;
                     -webkit-writing-mode: horizontal-tb !important; }
"""
VERTICAL = re.compile(r"writing-mode\s*:\s*(?:tb-rl|vertical-rl)", re.I)
ORNAMENT_USES = 3  # una imagen que sale tantas veces o más en el texto es un adorno: separador de escena


def _repeated(z, items, order, names):
    """(imágenes que salen ORNAMENT_USES veces o más en el spine: los separadores dibujados (区切り), <title> que se
    repiten en tres archivos o más: el nombre del libro en cada página, que no nombra ningún capítulo)."""
    import collections
    uses, titles, most = collections.Counter(), collections.Counter(), collections.Counter()
    for ident in order:
        name, kind, _ = items[ident]
        if "html" in kind and name in names:
            text = decode_xml(z.read(name))
            here = collections.Counter(_resolve(name, href) for href in
                                       re.findall(r"<(?:img|image)\b[^>]*?(?:src|href)=\"([^\"]+)\"", text))
            uses.update(here)
            for ref, n in here.items():
                most[ref] = max(most[ref], n)
            titles[_file_title(text)] += 1

    def ornament(ref):
        """Entre escenas: sale dos veces en un mismo archivo, o es una raya. La misma ilustración una vez por
        capítulo (una cabecera) no lo es."""
        if most[ref] >= 2:
            return True
        try:
            from PIL import Image
            import io
            with Image.open(io.BytesIO(z.read(ref))) as im:
                w, h = im.size
                if w * h > MAX_IMAGE_PIXELS:
                    return False  # imagen descomunal tratada como no procesable
                return max(w, h) >= 4 * min(w, h)
        except Exception:
            return False
    return ({ref for ref, n in uses.items() if n >= ORNAMENT_USES and ref in names and ornament(ref)},
            {title for title, n in titles.items() if n >= 3})


# Lo que zipfile lanza con una entrada rota, cifrada o con otra compresión: su texto va en inglés
ZIP_ERRORS = (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError, EOFError)


def _zip_problem(e):
    """La causa de un fallo del zip, en español, para BookError."""
    if isinstance(e, NotImplementedError):
        return "No se pudo abrir el EPUB: usa un método de compresión que la aplicación no admite."
    if isinstance(e, RuntimeError) and ("encrypted" in str(e).lower() or "password" in str(e).lower()):
        return "No se pudo abrir el EPUB: está cifrado con contraseña."
    return "No se pudo abrir el EPUB: no es un EPUB o está dañado."


def _turned(image):
    """La imagen de un separador alto y estrecho (una raya vertical) girada un cuarto de vuelta, en su formato; o b""
    si no es alta (ya va bien en horizontal). Lee solo la cabecera para no decodificar bombas en memoria."""
    try:
        from PIL import Image
        import io
        with Image.open(io.BytesIO(image)) as picture:
            w, h = picture.size
            if w * h > MAX_IMAGE_PIXELS or h < 2 * w:
                return b""
            out = io.BytesIO()
            picture.rotate(90, expand=True).save(out, format=picture.format or "PNG")
            return out.getvalue()
    except Exception:
        return b""


def _file_title(text):
    m = re.search(r"<title>(.*?)</title>", text, re.S)
    return _plain(m.group(1)) if m else ""


@registro.timed
def read_epub(path, progress=None):
    """Libro de un EPUB: cada párrafo, título, ilustración y separador del spine como un bloque que recuerda su
    elemento (Block.src). Cada archivo del spine es un capítulo, con el nombre de su índice; si el EPUB tiene índice,
    un archivo que no sale en él ni empieza con título es la continuación del anterior (el texto de un capítulo tras
    su portadilla, una ilustración suelta). Una imagen repetida es un separador."""
    try:
        z = zipfile.ZipFile(path)
    except (OSError, zipfile.BadZipFile) as e:
        # el texto de zipfile va en inglés («File is not a zip file»): al usuario, la causa en español
        raise convert.BookError("No se pudo abrir el EPUB: no es un EPUB o está dañado.") from e
    with z:
        total_size = 0
        for info in z.infolist():
            if info.file_size > MAX_ZIP_ENTRY_BYTES:
                raise convert.BookError(
                    f"No se pudo abrir el EPUB: la entrada '{info.filename}' supera el tamaño máximo permitido (300 MB)."
                )
            total_size += info.file_size
            if total_size > MAX_ZIP_TOTAL_BYTES:
                raise convert.BookError(
                    "No se pudo abrir el EPUB: el tamaño total descomprimido supera el límite de 1 GB."
                )
        try:
            opf_path, opf, items, order, ncx_id = package(z)
        except convert.BookError:
            raise
        except (KeyError, StopIteration, ET.ParseError, AttributeError) as e:
            raise convert.BookError("El EPUB está dañado: no se puede leer su lista de archivos.") from e
        except ZIP_ERRORS as e:
            raise convert.BookError(_zip_problem(e)) from e
        names = set(z.namelist())
        labels = toc_labels(z, items, ncx_id)
        ornaments, generic = _repeated(z, items, order, names)
        starts = _first_pages(path, len(order))
        blocks, candidates = [], []
        for n, ident in enumerate(order):
            name, kind, props = items[ident]
            if "html" not in kind or name not in names or "nav" in props.split():
                continue
            try:
                text = decode_xml(z.read(name))
            except ZIP_ERRORS as e:
                raise convert.BookError(_zip_problem(e)) from e
            root = parse(text)
            if root is None:
                continue
            page = starts[n] + 1
            found = []
            for what, node in leaves(root):
                i0, i1 = node.inner, node.inner_end
                if what == "text":  # marcas vacías al borde (página, ancla): con la etiqueta, no en el texto editable
                    while m := EMPTY_MARK.match(text, i0, i1):
                        i0 = m.end()
                    if m := TRAILING_MARKS.search(text[i0:i1]):
                        i1 = i0 + m.start()
                inner = text[i0:i1]
                spot = (name, i0, i1, node.start, node.end)
                if what == "image":
                    href = _attr(node.attrs, "src") or next(
                        (_attr(c.attrs, "href") for c in _descendants(node) if c.tag == "image"), "")
                    ref = _resolve(name, href) if href and not href.startswith("data:") else ""
                    if ref in ornaments:  # el mismo dibujo entre escenas: separador, con su imagen
                        found.append(convert.Block("break", page, "", image=z.read(ref), tag=node.tag, src=spot,
                                                   orig="", ref=ref))
                    elif ref in names:
                        found.append(convert.Block("image", page, image=z.read(ref), tag=node.tag, src=spot, ref=ref))
                elif what == "break":
                    # tag: «hr» es una raya (convert.is_rule); un párrafo con un icono es un separador de escena
                    found.append(convert.Block("break", page, "", tag=node.tag, src=spot, orig=""))
                else:
                    html_ = _normal(inner)
                    plain = _plain(inner)
                    heading = node.tag in HEADINGS
                    # «※ ・ ※ ・ ※», «* * *»: solo símbolos de separador; «—…» o «— ¡…!» son diálogo
                    if not heading and plain and convert.SCENE_BREAK.fullmatch(plain.replace("・", "")):
                        found.append(convert.Block("break", page, html_, tag=node.tag, src=spot, orig=html_))
                    else:
                        opening = _start_tag(text[node.start:node.inner])
                        # Un <p> o <h1> sin atributos es el de siempre: sin prefijo en la línea, como uno de un PDF
                        # (la hoja web y la vista de código lo devuelven así)
                        opening = "" if opening in ("<p>", "<h1>") else opening
                        found.append(convert.Block("heading" if heading else "p", page, html_, tag=node.tag, src=spot,
                                                   orig=html_, title=plain if heading else "", opening=opening))
            if not found:
                continue
            label = labels.get(name) or (found[0].title if found[0].kind == "heading" else "")
            # fuera del índice, sin título y con el <title> de todas las páginas: sigue el capítulo de antes
            if not label and labels and candidates and _file_title(text) in generic | {""}:
                blocks += found
                if progress:
                    progress(n + 1, len(order))
                continue
            if found[0].kind != "heading":  # sin título al principio: uno sintético, que no se escribe
                title = label or _plain(re.search(r"<title>(.*?)</title>", text, re.S).group(1)
                                        if re.search(r"<title>(.*?)</title>", text, re.S) else "") or posixpath.basename(name)
                found.insert(0, convert.Block("heading", page, html.escape(title, quote=False), tag="h1",
                                              src=(name, -1, -1, -1, -1), orig=html.escape(title, quote=False),
                                              title=title))
            else:
                found[0].title = label or found[0].title or posixpath.basename(name)
            candidates.append(len(blocks))
            blocks += found
            if progress:
                progress(n + 1, len(order))
        if not any(b.kind in ("p", "heading") for b in blocks):
            raise convert.BookError("El EPUB no tiene texto.")
        book = convert.Book("", "", b"", blocks, candidates, origin=str(path))
        # En vertical: el spine de derecha a izquierda o alguna hoja de estilo con writing-mode vertical
        book.vertical = 'page-progression-direction="rtl"' in decode_xml(z.read(opf_path)) or any(
            VERTICAL.search(z.read(n).decode("utf-8", "replace")) for n in names if n.lower().endswith(".css"))
        _meta(opf, book)
        if not book.series:
            book.series, book.volume = convert._series_volume(convert.Path(path).stem, book.title)
        book.title = book.title or convert.Path(path).stem
        cover = next((p for p, kind, props in items.values() if "cover-image" in props.split()), None)
        meta_cover = next((m.get("content") for m in opf.iter(OPF_NS + "meta") if m.get("name") == "cover"), None)
        cover = cover or (items[meta_cover][0] if meta_cover in items else None)
        if cover and cover in names:
            book.cover = convert.to_jpeg(z.read(cover))
        else:
            book.cover = next((b.image for b in blocks if b.kind == "image"), b"")
        return book


def _first_pages(path, count):
    """Primera página de cada archivo del spine en MuPDF: la que muestra la vista del original."""
    try:
        with convert.open_pdf(path) as doc:
            sizes = [doc.chapter_page_count(i) for i in range(doc.chapter_count)]
    except Exception:
        sizes = []
    if len(sizes) != count:
        return [0] * count
    starts, total = [], 0
    for size in sizes:
        starts.append(total)
        total += size
    return starts


# ---------------------------------------------------------------- aspecto (para la hoja del editor)

CSS_RULE = re.compile(r"([^{}]+)\{([^{}]*)\}")
SIMPLE_SELECTOR = re.compile(r"([a-z][\w-]*)?((?:\.[\w-]+)*)", re.I)


class BookStyle:
    """Lo que la hoja del editor sabe dibujar del CSS de un EPUB: reglas de etiqueta y de clase (h1, .lucida,
    p.no-indent) y sus fuentes incrustadas. Los selectores compuestos y los @media se ignoran."""

    def __init__(self, path):
        self.rules, self.fonts = [], {}  # [(especificidad, orden, etiqueta, clases, declaraciones)]; {familia: bytes}
        try:
            with zipfile.ZipFile(path) as z:
                _, _, items, _, _ = package(z)
                names = set(z.namelist())
                for href, kind, _ in items.values():
                    if kind == "text/css" and href in names:
                        self._read(z, href, z.read(href).decode("utf-8", "replace"), names)
        except (OSError, zipfile.BadZipFile, KeyError, StopIteration, ET.ParseError, AttributeError):
            pass  # sin su aspecto: la hoja se ve como la de un PDF
        self.rules.sort(key=lambda rule: rule[:2])
        self.cache = {}  # (etiqueta, clases) -> props: se pide por cada trozo de texto de la hoja

    def _read(self, z, href, text, names):
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        text = re.sub(r"@media[^{]*\{(?:[^{}]*\{[^{}]*\})*[^{}]*\}", "", text)  # Kindle, Kobo: no son la pantalla
        for selectors, body in CSS_RULE.findall(text):
            decls = {k.strip().lower(): v.strip() for k, _, v in (d.partition(":") for d in body.split(";")) if v.strip()}
            if selectors.strip().lower() == "@font-face":
                family = decls.get("font-family", "").strip("\"' ")
                url = re.search(r"url\(\s*['\"]?([^'\")]+)", decls.get("src", ""))
                target = _resolve(href, url[1]) if url else ""
                if family and target in names and family not in self.fonts:
                    self.fonts[family] = z.read(target)
                continue
            for selector in selectors.split(","):
                m = SIMPLE_SELECTOR.fullmatch(selector.strip())
                if m and (m[1] or m[2]):
                    classes = tuple(c for c in m[2].split(".") if c)
                    self.rules.append((bool(m[1]) + 10 * len(classes), len(self.rules), (m[1] or "").lower(), classes,
                                       decls))

    def props(self, tag, classes):
        """Declaraciones que tocan a <tag class="classes">, de menos a más específicas."""
        key = (tag, tuple(classes))
        if key not in self.cache:
            out = {}
            for _, _, rule_tag, rule_classes, decls in self.rules:
                if (not rule_tag or rule_tag == tag) and all(c in classes for c in rule_classes):
                    out.update(decls)
            self.cache[key] = out
        return self.cache[key]


@functools.lru_cache(maxsize=4)
def book_style(path, stamp):
    """BookStyle de un EPUB, recordado mientras no cambie (stamp: su fecha y tamaño): leerlo al abrir cada vez el
    editor tardaba un segundo."""
    return BookStyle(path)


def _book_meta(opf, path):
    """Datos del OPF como los deja read_epub (con lo que se deduce del nombre si falta)."""
    book = convert.Book("", "", b"", [], [])
    _meta(opf, book)
    if not book.series:
        book.series, book.volume = convert._series_volume(convert.Path(path).stem, book.title)
    book.title = book.title or convert.Path(path).stem
    return book
