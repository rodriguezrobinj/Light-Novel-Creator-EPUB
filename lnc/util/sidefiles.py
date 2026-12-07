"""Archivos auxiliares junto al libro y en la carpeta de datos: rutas, copias .bak, escritura atómica, errores.log
y el peso de un archivo dicho para leerlo."""
from datetime import datetime
import json
import logging
import os
from pathlib import Path
import sys
import time

from lnc.util import registro


APP_NAME = "LightScriptor"
LEGACY_DATA_DIR_NAME = "PDF a EPUB"


def _migrate_legacy_data_dir(base):
    """Si existía la carpeta de preferencias heredada («PDF a EPUB») y aún no existe «LightScriptor», la migra
    para conservar ajustes, series y cachés. Si está bloqueada por otra ventana o antivirus, sigue usando la anterior."""
    new_dir = base / APP_NAME
    old_dir = base / LEGACY_DATA_DIR_NAME
    if new_dir.exists() or not old_dir.is_dir():
        return new_dir
    try:
        old_dir.rename(new_dir)
        return new_dir
    except OSError:
        return old_dir


def data_dir():
    """Carpeta de preferencias y cachés. La versión portable trae «datos» junto al .exe: todo queda ahí,
    se lleva en un USB y no deja nada en el equipo."""
    portable = Path(sys.executable).parent / "datos"
    if getattr(sys, "frozen", False) and portable.is_dir():
        return portable
    return _migrate_legacy_data_dir(Path(os.environ.get("APPDATA") or Path.home()))


# Preferencias de la ventana entre sesiones (opciones, última carpeta y PDF recientes)
SETTINGS = data_dir() / "ajustes.json"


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


def write_json(file_path, data):
    """Escribe el .json entero o nada: un corte a mitad dejaba el archivo roto y la revisión se ignoraba."""
    tmp = file_path.with_name(f"{file_path.name}.{os.getpid()}.tmp")  # propio: dos ventanas renombraban el mismo a medias
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        for attempt in range(5):  # OneDrive o el antivirus tienen el archivo abierto un momento al sincronizarlo
            try:
                os.replace(tmp, file_path)
                break
            except PermissionError:
                if attempt == 4:
                    raise
                time.sleep(0.2)
    except OSError:
        tmp.unlink(missing_ok=True)
        raise


def log_error(text, tb=None):
    """Apunta un fallo en errores.log, junto a las preferencias: el .exe no tiene consola donde verlo. Con la pila
    (tb, o la del except en curso), también las variables de donde saltó y tras qué acción."""
    tb = tb or sys.exc_info()[2]
    details = registro.crash_details(tb) if tb else ""
    if details:
        text = f"{text.rstrip()}\n{details}"
    if registro.LAST_ACTION:
        text = f"{text.rstrip()}\nTras: {registro.LAST_ACTION}"
    file_path = SETTINGS.parent / "errores.log"
    try:
        file_path.parent.mkdir(parents=True, exist_ok=True)
        with open(file_path, "a", encoding="utf-8") as f:
            f.write(f"--- {datetime.now():%Y-%m-%d %H:%M:%S}\n{text.rstrip()}\n")
    except OSError:
        pass  # sin registro; el aviso en pantalla sale igual
    logging.getLogger("app").error("%s", text.rstrip())  # y en registro.log, con lo que pasó antes
    return file_path


def images():
    """Carpeta de las imágenes elegidas o pegadas, junto a las preferencias: las revisiones apuntan ahí."""
    return SETTINGS.parent / "ilustraciones"


def store_image(data, suffix, folder=None):
    """Guarda una imagen hecha o pegada en la app en folder (images() si no se da), con su contenido por nombre.
    Devuelve la ruta. Se escribe aparte y se renombra: un corte a medias dejaba un archivo truncado que, por existir
    ya, nunca se volvía a escribir."""
    import hashlib
    dest = Path(folder or images()) / (hashlib.sha1(data).hexdigest()[:16] + suffix)
    if not dest.is_file():
        dest.parent.mkdir(parents=True, exist_ok=True)
        part = dest.with_name(dest.name + f".{os.getpid()}.part")
        part.write_bytes(data)
        os.replace(part, dest)
    return str(dest)


def size_text(size):
    """Tamaño en MB decimales, como da Amazon sus límites, con coma decimal."""
    return f"{size / 1e6:.1f} MB".replace(".", ",")


def file_size(size):
    """Peso de un archivo para leerlo de un vistazo: B, KB o MB (decimales, como size_text), con coma."""
    if size < 1000:
        return f"{size} B"
    return f"{size / 1000:.1f} KB".replace(".", ",") if size < 1e6 else size_text(size)


def draft_path(pdf):
    """Borrador del editor: lo cambiado sin aceptar, por si la aplicación se cierra a mitad."""
    return path(pdf, ".lnepub.borrador.json")
