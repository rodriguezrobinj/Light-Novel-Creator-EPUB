"""Archivos auxiliares junto al libro: rutas sin mezclar un EPUB con su PDF y copias .bak."""
from pathlib import Path


def path(pdf, tail):
    """Archivo de datos junto al libro (revisión, borrador, traducción, gramática, versiones). El de un EPUB lleva su
    extensión: «Libro.epub», el generado de «Libro.pdf», compartía la revisión del PDF y al abrirlo se apartaba a
    .bak. Los de un EPUB de antes, sin ella, siguen valiendo mientras no haya un PDF del mismo nombre."""
    pdf = Path(pdf)
    legacy = pdf.with_name(pdf.stem + tail)
    if pdf.suffix.lower() == ".pdf":
        return legacy
    if (not pdf.with_name(pdf.name + ".lnepub.json").exists() and pdf.with_name(pdf.stem + ".lnepub.json").exists()
            and not pdf.with_suffix(".pdf").exists()):
        return legacy
    return pdf.with_name(pdf.name + tail)


def backup(file_path):
    """.bak libre para apartar file_path: uno anterior no se pisa (.bak, .2.bak, .3.bak…)."""
    copy, n = file_path.with_name(file_path.name + ".bak"), 1
    while copy.exists():
        n += 1
        copy = file_path.with_name(f"{file_path.name}.{n}.bak")
    return copy
