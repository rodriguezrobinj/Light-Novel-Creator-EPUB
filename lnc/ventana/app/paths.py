"""Resuelve las rutas del libro y de sus archivos auxiliares."""

import contextlib
import hashlib
import os
import re
import shutil
import tempfile
import time
from lnc.util import sidefiles
from lnc.util.sidefiles import images as _images
from pathlib import Path


def _store_image(path):
    """Copia la imagen elegida junto a las preferencias y devuelve esa ruta: la revisión la guarda, y la del usuario
    (una carpeta de exportación) puede borrarse; entonces, al reabrir, el cambio se perdía."""
    return _store_bytes(Path(path).read_bytes(), Path(path).suffix.lower())


def _store_bytes(data, suffix):
    """Guarda una imagen hecha por la app (una mejorada) donde _store_image, por su contenido. Devuelve la ruta."""
    dest = _images() / (hashlib.sha1(data).hexdigest()[:16] + suffix)
    if not dest.is_file():
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
    return str(dest)


def _network_path(path):
    """Ruta de red (\\\\servidor\\…): con solo mirarla, Windows se conecta y entrega el hash de la contraseña. Una
    revisión de otro (el .json junto al PDF) puede traerla, así que se mira el texto antes de tocar el disco."""
    return re.match(r"[\\/]{2}", str(path)) is not None


def _font_file(path):
    """Fuente propia de una revisión o de los ajustes si es una ruta local absoluta a un .ttf/.otf; si no, ""."""
    path = str(path or "")
    return path if Path(path).is_absolute() and not _network_path(path) and path.lower().endswith((".ttf", ".otf")) \
        else ""


def _stored_image(path):
    """La ruta es de la carpeta de ilustraciones del programa (_store_image), la única que escribe la ventana."""
    folder = os.path.normcase(str(_images())) + os.sep
    return not _network_path(path) and os.path.normcase(os.path.normpath(str(path))).startswith(folder)


def _thumb_path(path):
    """Miniatura de la portada de un tomo para la pantalla de inicio, junto a las preferencias."""
    return sidefiles.SETTINGS.parent / "miniaturas" / (hashlib.sha1(str(Path(path).resolve()).lower().encode()).hexdigest()[:16]
                                             + ".jpg")


MAX_PATH = 260  # caracteres de ruta desde los que Windows y casi todos los programas ya no abren un archivo


def _disk_error(e):
    """Un OSError del proceso de trabajo, en español y con qué hacer: «[Errno 13] Permission denied: '….epub.tmp'»
    salía tal cual y se apuntaba como fallo de la aplicación."""
    import errno
    where = f" «{Path(str(e.filename)).name}»" if getattr(e, "filename", None) else ""
    if isinstance(e, PermissionError):
        return (f"No se pudo escribir{where}: la carpeta es de solo lectura o el archivo está abierto en otro "
                "programa. Elige otra carpeta o cierra ese programa.")
    if e.errno == errno.ENOSPC:
        return f"No queda espacio en el disco para escribir{where}."
    if isinstance(e, FileNotFoundError):
        return f"No se encontró{where}: puede que se haya movido o borrado."
    return f"No se pudo leer o escribir{where}: {e.strerror or e}."


def _sweep_temp(age=86400):
    """Borra de %TEMP% los datos de trabajos y las vistas previas de más de un día: los deja una ventana que se
    cerró de golpe (corte de luz, Administrador de tareas)."""
    for path in Path(tempfile.gettempdir()).glob("lnepub-*"):
        if path.name.startswith(("lnepub-trabajo-", "lnepub-vista-")) and path.suffix in (".pickle", ".epub"):
            with contextlib.suppress(OSError):  # otra ventana lo tiene abierto
                if time.time() - path.stat().st_mtime > age:
                    path.unlink()
        elif path.name.startswith("lnepub-pdf-") and path.is_dir():  # la de write_pdf que el antivirus no dejó borrar
            with contextlib.suppress(OSError):
                if time.time() - path.stat().st_mtime > age:
                    shutil.rmtree(path, ignore_errors=True)


def _image_file(path):
    """Imagen PNG o JPG local de los ajustes (el logo); "" si no lo es o ya no existe."""
    path = str(path or "")
    return path if (Path(path).is_absolute() and not _network_path(path) and path.lower().endswith((".png", ".jpg", ".jpeg"))
                    and Path(path).is_file()) else ""


def _epub_name(path, kepub):
    """Nombre del EPUB: el Kobo solo usa su motor KEPUB si el archivo acaba en .kepub.epub."""
    return re.sub(r"(\.kepub)?\.epub$", "", str(path), flags=re.I) + (".kepub.epub" if kepub else ".epub")


def _out(source):
    """Ruta del EPUB de salida sin extensión: junto al original y con su nombre; un EPUB de entrada lleva
    además «(LNC)» para no pisarse."""
    source = Path(source)
    return source.with_name(source.stem + " (LNC)") if source.suffix.lower() == ".epub" else source.with_suffix("")


def _has_epub(source):
    """El original ya tiene su EPUB de salida (normal o KEPUB)."""
    return any(Path(_epub_name(_out(source), kepub)).exists() for kepub in (False, True))


def _sources(folder):
    """PDF y EPUB de la carpeta que se pueden convertir. Un EPUB que es la salida de otro archivo no lo es:
    acaba en «(LNC)» o .kepub.epub, o hay un PDF con su nombre."""
    found = []
    for path in sorted(Path(folder).iterdir()):
        suffix = path.suffix.lower()
        if suffix == ".pdf" or (suffix == ".epub" and not path.stem.endswith(" (LNC)")
                                and not path.name.lower().endswith(".kepub.epub")
                                and not any(path.with_suffix(ext).exists() for ext in (".pdf", ".PDF"))):
            found.append(path)
    return [path for path in found if path.is_file()]


def _dropped_pdf(mime):
    """El primer .pdf o .epub de lo que se suelta sobre la ventana; None si no hay ninguno."""
    for url in mime.urls() if mime.hasUrls() else []:
        path = url.toLocalFile()
        if path.lower().endswith((".pdf", ".epub")) and Path(path).is_file():
            return path
    return None


def _in_cloud(path):
    """El archivo es un marcador de OneDrive (u otro proveedor) cuyos datos aún no están en el equipo."""
    try:
        # FILE_ATTRIBUTE_OFFLINE, RECALL_ON_OPEN y RECALL_ON_DATA_ACCESS
        return bool(getattr(os.stat(path), "st_file_attributes", 0) & (0x1000 | 0x40000 | 0x400000))
    except OSError:
        return False
