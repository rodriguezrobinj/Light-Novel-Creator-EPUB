"""Apertura con MuPDF y ajustes de compatibilidad para lectura y previsualización."""

import io
import logging
import re
import tempfile
import zipfile
from pathlib import Path

import pymupdf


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


def docx_preview(book):
    """Vista previa «Word» de un libro leído de un .docx: (EPUB en bytes, primer bloque de cada sección, ¿portada?).
    Escribir el EPUB es lo lento: se hace en el proceso de trabajo y la ventana solo lo abre (_open_docx_preview)."""
    from .epub_output import write_epub
    from .markup import _plain

    chapters = [(k, _plain(book.blocks[k])) for k in book.candidates]
    with tempfile.TemporaryDirectory(prefix="lnc-docx-") as tmp:
        out = Path(tmp) / "word.epub"
        firsts = write_epub(book, chapters, out, style="Moderno", contents=False, shrink=False, trim=False) or {}
        return out.read_bytes(), [k for _, k in sorted(firsts.items())], bool(book.cover)


def _open_docx_preview(preview):
    """Documento MuPDF paginado en A4 de la vista previa «Word» (docx_preview). doc.docx_pages: (primer bloque, página)
    de cada sección, para ir al bloque elegido."""
    data, firsts, cover = preview
    doc = pymupdf.open(stream=data, filetype="epub")
    doc.layout(rect=pymupdf.paper_rect("a4"), fontsize=11)
    skip = 1 if cover else 0  # el capítulo 0 del EPUB es la portada
    doc.docx_pages = sorted((k, doc.page_number_from_location((skip + i, 0)))
                            for i, k in enumerate(firsts) if skip + i < doc.chapter_count)
    doc.jpx = []
    return doc


def open_pdf(path, jpx=None, memory=False, preview=None):
    """Abre el PDF, EPUB o Word (.docx) para leerlo o dibujarlo. Para .doc heredado, o si la vista previa del Word
    falla, devuelve None. preview: la vista previa del Word ya hecha en el proceso de trabajo (docx_preview).
    Una imagen JPEG 2000 que trae su propia paleta y el PDF
    marca /Indexed salía como ruido al dibujarla más pequeña que su tamaño (Eminence 7, las ilustraciones):
    MuPDF la reduce promediando los índices de la paleta como si fueran colores. Sin el /ColorSpace del PDF
    usa los colores del propio JPEG 2000. Solo en memoria: el archivo no cambia. doc.jpx: los objetos
    arreglados; jpx: esos mismos, ya buscados por otro proceso (buscarlos recorre todo el PDF: 0,23 s en la
    ventana con los 6347 objetos de Strange Grief 1). memory: leído entero a memoria; abierto del disco, Windows no
    deja mover ni borrar el archivo mientras la ventana lo enseña."""
    if path and str(path).lower().endswith(".doc"):
        return None
    if path and str(path).lower().endswith(".docx"):
        try:
            if preview is None:
                from .docx_input import read_docx
                preview = docx_preview(read_docx(path))
            return _open_docx_preview(preview)
        except Exception:
            logging.getLogger("convert").exception("Vista previa del Word «%s»", Path(path).name)
            return None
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


