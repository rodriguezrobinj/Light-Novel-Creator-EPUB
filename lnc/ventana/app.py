"""Ventana para convertir PDFs de novelas ligeras a EPUB."""
import bisect
import collections
import contextlib
import copy
import ctypes
import dataclasses
import difflib
import hashlib
import html
import http.server
import io
import json
import logging
import multiprocessing
import os
import pickle
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from datetime import datetime
from pathlib import Path

import pymupdf
import segno
import shiboken6
from PySide6.QtCore import (QDate, QEvent, QLocale, QLockFile, QRect, QRectF, QSize, Qt, QTimer)
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QIcon, QImage, QKeySequence, QPainter, QPixmap, QShortcut,
                           QTextCharFormat)
from PySide6.QtWidgets import (QApplication, QCalendarWidget, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QPlainTextEdit,
                               QProgressBar, QAbstractItemView, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
                               QPushButton, QScrollArea, QSizePolicy, QSplitter, QStackedWidget, QTabBar, QTextBrowser,
                               QVBoxLayout, QWidget)

from lnc import ROOT
from lnc.motor import convert
from lnc.editor import editor
from lnc.motor import grammar
from lnc.ventana import illustrations
from lnc.ventana import options
from lnc.ventana import palette
from lnc.qt import qtk
from lnc.util import registro
from lnc.ventana import report
from lnc.util import sidefiles
from lnc.qt import theme
from lnc.motor import translate
from lnc.ventana import translation
from lnc.util import updater
from lnc.motor import upscale
from lnc.ventana import versions
from lnc.qt.qtk import Dialog, StatusLabel, filedialog, messagebox
from lnc.qt.qtk import (ask_line as _ask_line, button as _button, label as _label, lock as _lock, menu_button as _menu_button,
                 row as _row)
from lnc.ventana.pages import DEVICES, epub_block_page as _epub_block_page, match_key as _match_key, page_pixmap as _page_pixmap
from lnc.ventana.pages import source_plain as _source_plain
from lnc.ventana.report import issue_key as _issue_key
from lnc.ventana.rows import CUT, DROPPED, IMG, LAYOUT, OFF, ON, ROTATED, SEP, SPLIT, plan as _plan, title_text as _title_text
from lnc.util.sidefiles import APP_NAME, images as _images, size_text as _size_text
from lnc.editor.texteditor import EDITOR_DEFAULTS, EDITOR_SIDES, EXACT, UNDO_SCOPES, WORK_KEYS, TextEditor
from lnc.qt.theme import MARK_COLORS

# Programas de Windows por su ruta, y sin buscar en la carpeta actual: un explorer.exe o un java.exe puesto en la
# carpeta del PDF (una descarga) se ejecutaría en vez del de Windows
os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"
WINDOWS = Path(os.environ.get("SystemRoot") or "C:/Windows")
EXPLORER = str(WINDOWS / "explorer.exe")

NEXT = {ON: OFF, OFF: SEP, SEP: CUT, CUT: ON}       # cada clic pasa al siguiente
IMAGE_NEXT = {IMG: CUT, CUT: IMG, DROPPED: IMG}      # clic en una imagen: se quita o se recupera
WIDE_NEXT = {IMG: SPLIT, SPLIT: ROTATED, ROTATED: CUT, CUT: IMG, DROPPED: IMG}
COVER = "cover"  # fila fija de la portada, arriba de la lista: no es un bloque del libro
CONTENTS = "contents"  # fila fija de la página «Contenido» del EPUB, bajo la portada
INDEX = "Índice"  # tipo de la fila «Contenido» cuando el EPUB la lleva (si no, CUT)
TOC_TITLES = ("contents", "table of contents", "contenido", "contenidos", "índice", "indice")  # índice impreso
KIND_TAG = {ON: "chapter", OFF: "subtitle", CUT: "cut", IMG: "image", DROPPED: "dropped", INDEX: "chapter",
            SPLIT: "image", ROTATED: "image", SEP: "separator"}  # estilo por tipo
KEYS = {"c": ON, "s": OFF, "q": CUT, "i": IMG, "d": SPLIT, "g": ROTATED, "x": SEP}  # atajos de teclado en la lista
LANGUAGES = ["es", "en", "pt", "fr", "it", "ja"]     # idioma del EPUB: lo usan la partición de palabras y la voz
LANG = re.compile(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8})*")  # el idioma va tal cual en el XML del EPUB
# Lo que comparten los tomos de una serie: al abrir un tomo sin revisión se toma de otro ya revisado
INHERITED = ("author", "publisher", "translator", "illustrator", "subjects", "lang", "style", "separator",
             "separator_icon",
             "typography", "shrink", "shrink_size", "gray", "trim", "font", "font_file", "epub2", "reading",
             "contents", "credits", "profile", "replacements", "horizontal", "kepub", "words", "hyphenate", "glossary", "tr_glossary", "tr_notes",
             "book_type", "franchise", "author_native", "illustrator_native", "relay", "epub_by", "distributor", "links",
             "synopsis", "endnotes", "note_style", "heading_font", "heading_font_file", "box_style", "logo")
# De INHERITED, lo que es de toda la serie aunque el tomo ya tenga revisión: glosarios, diccionario y personajes
SERIES_VOCAB = ("words", "glossary", "tr_glossary", "tr_notes")
LOG = logging.getLogger("app")  # registro.log: lo que hace la ventana (registro.py)
STANDBY = True  # un proceso de trabajo preparado de antemano (warm_worker); las pruebas lo apagan
RECENT = 8  # PDF recientes que recuerda el menú
OUT_NAMES = ["Como el PDF", "Título del libro", "Serie - Volumen N"]  # Opciones → Salida → Nombre del EPUB
# Lo de «La aplicación» en Opciones que no es del editor: sus valores de fábrica
APP_DEFAULTS = {"accent": "Azul", "ui_font": "9 pt", "reopen_last": False, "recent_max": RECENT, "check_updates": True,
                "out_name": OUT_NAMES[0],
                "out_folder": "", "spell_caps": False, "quality_off": [], "quality_levels": {},
                "grammar": {"engine": "local", "url": "", "user": "", "key": ""}}  # key: cifrada (translate.protect)
BOOK_FIELDS = ("title", "author", "series", "volume", "publisher", "translator", "description", "illustrator",
               "proofreader", "editor", "original_title", "subjects", "date")  # datos del libro en la revisión
# Los de «Más datos…» (página de título y catálogo): también son datos del libro, como convert.Book
MORE_FIELDS = (("subtitle", "Subtítulo"), ("book_type", "Tipo"), ("franchise", "Franquicia"),
               ("rating", "Valoración (0-5)"), ("romaji_title", "Título romanizado"),
               ("author_native", "Autor en japonés"), ("illustrator_native", "Ilustrador en japonés"),
               ("relay", "Traducción intermedia"), ("epub_by", "Maquetación EPUB"), ("distributor", "Distribuye"),
               ("isbn", "ISBN"), ("asin", "ASIN"), ("source_url", "Enlace de la fuente"),
               ("revised", "Última corrección"), ("links", "Enlaces"))
BOOK_FIELDS += tuple(name for name, _ in MORE_FIELDS)
# Perfil de salida -> opciones que fija (los demás perfiles dejan las opciones como estén)
PROFILES = {"Personalizado": {},
            "Móvil": {"gray": False, "shrink": True, "shrink_size": 1200, "epub2": False, "kepub": False, "hyphenate": False},
            "E-reader de tinta": {"gray": True, "shrink": True, "shrink_size": 1400, "epub2": False, "kepub": False, "hyphenate": False},
            "Tablet": {"gray": False, "shrink": True, "shrink_size": 2000, "epub2": False, "kepub": False, "hyphenate": False},
            # Kindle en color: Amazon convierte el EPUB y la app del móvil y el Colorsoft lo muestran
            "Kindle": {"gray": False, "shrink": True, "shrink_size": 1600, "epub2": False, "kepub": False, "hyphenate": True},
            "Kobo": {"gray": True, "shrink": True, "shrink_size": 1400, "epub2": False, "kepub": True, "hyphenate": False},
            "Lector antiguo (EPUB 2)": {"gray": False, "shrink": True, "shrink_size": 1400, "epub2": True,
                                        "kepub": False, "hyphenate": False}}
FONT_CHOICES = ["Del lector"] + list(convert.FONTS) + ["Otra…"]  # «Otra…» pide un archivo
HEADING_OWN = "Archivo propio"  # fuente de títulos de un archivo (heading_font_file)
# Un EPUB abierto sale como es: su CSS, sus separadores y sus páginas; la limpieza tipográfica ya la tiene
EPUB_DEFAULTS = {"style": convert.ORIGINAL, "separator": "Icono del original", "typography": False, "contents": False,
                 "credits": False, "synopsis": False}
KIND_COLOR = theme.kind_colors(False)  # colores de cada tipo de fila; en oscuro, theme.kind_colors(True)
PREVIEW_BOX = (480, 640)  # ancho y alto máximos de cada vista previa, en píxeles
PREVIEW_CHROME = 40       # alto de la fila ◀ leyenda ▶ de cada vista previa
PROFILE_DEVICES = {"Móvil": "Móvil", "Tablet": "Tablet", "E-reader de tinta": 'E-reader 6"', "Kindle": 'E-reader 6"',
                   "Kobo": 'E-reader 6"', "Lector antiguo (EPUB 2)": 'E-reader 6"'}  # perfil -> vista previa
THUMB_HEIGHT = 64         # alto de las miniaturas del PDF, en píxeles
THUMBS_PER_TICK = 6       # miniaturas por tanda como mucho: dibujarlas todas de golpe congelaría la ventana
THUMBS_TICK_S = 0.05      # y no más de 50 ms por tanda: 6 láminas a color de un EPUB, juntas, la paraban 0,9 s
MARK_TIPS = {"title": "empieza un capítulo (borde azul)", "image": "ilustración (borde violeta)"}
ICON = ROOT / "icon.ico"  # en el .exe, junto a los módulos (--add-data icon.ico;.)
LEVEL_NAMES = {"Grave": ("grave", "graves"), "Revisar": ("por revisar", "por revisar"),
               "Menor": ("menor", "menores")}  # singular y plural: «1 grave», «2 graves»
LEVEL_PLURAL = {level: names[1] for level, names in LEVEL_NAMES.items()}
# Herramientas con índices de bloques del libro: se cierran al restaurar una versión y al abrir otro libro
BLOCK_TOOLS = ("spelling_window", "page_window", "quality_window", "images_window", "cover_window", "goto_window")
# Las que guardan en el libro abierto lo que leyeron del anterior: se cierran al abrir otro libro
BOOK_TOOLS = ("translate_window", "versions_window", "replacements_window", "glossary_window", "online_window")
# Atajos de teclado por grupos: la ventana «Atajos de teclado…» los enseña en tabla. «+» separa teclas que van a la
# vez; «/» alternativas
SHORTCUT_GROUPS = [
    ("Lista de capítulos", [
        ("C", "Marcar como capítulo"), ("S", "Marcar como subtítulo"), ("X", "Marcar como separador de escena"),
        ("Q", "Quitar del libro"), ("I", "Marcar como ilustración"), ("D / G", "Ilustración doble: dividir o girar"),
        ("F2", "Cambiar el título (también doble clic)"), ("E", "Editar el texto de la fila"),
        ("R", "Marcar como revisado"), ("Ctrl+G", "Ir al capítulo"),
        ("Alt+↑ / Alt+↓", "Mover la fila (también arrastrándola)")]),
    ("Editor de texto", [
        ("Ctrl+K / Ctrl+I", "Cursiva"), ("Ctrl+N / Ctrl+B", "Negrita"), ("Ctrl+S", "Subrayado"),
        ("Ctrl+Mayús+=", "Superíndice"), ("Ctrl+=", "Subíndice"),
        ("Ctrl+Mayús+> / Ctrl+Mayús+<", "Agrandar o reducir la letra"),
        ("Ctrl+T", "Título o párrafo"), ("Ctrl+E", "Centrar"), ("Ctrl+D", "Alinear a la derecha"),
        ("Ctrl+J", "Unir con el párrafo siguiente"), ("Mayús+Intro", "Salto de línea en el mismo párrafo"),
        ("Mayús+F3", "Mayúsculas y minúsculas"), ("Ctrl+Alt+-", "Raya (—)"), ("Ctrl+Alt+.", "Puntos suspensivos (…)"),
        ("Ctrl+Alt+Q", "Comillas «»"), ("Ctrl+Alt+K", "Enlace"), ("Ctrl+F", "Buscar"), ("Ctrl+H", "Reemplazar"),
        ("F7", "Cambio siguiente"), ("F8", "Aviso siguiente"), ("F9", "Panel de navegación"),
        ("F11", "Modo concentración"), ("Ctrl+Intro", "Revisado y al capítulo siguiente sin revisar"),
        ("Ctrl+RePág / Ctrl+AvPág", "Capítulo anterior o siguiente")]),
    ("General", [
        ("Ctrl+Mayús+P", "Paleta de comandos"), ("Ctrl+O", "Abrir PDF o EPUB"), ("Ctrl+Z", "Deshacer"),
        ("Ctrl+Y", "Rehacer (en el editor)"), ("Ctrl+F", "Buscar en el libro"), ("Ctrl+,", "Opciones"),
        ("F1", "Atajos de teclado")]),
]
SHORTCUTS = ("Clic en Tipo, o teclas C (capítulo), S (subtítulo), X (separador), Q (quitar), I (ilustración),"
             " D/G (doble: dividir o girar)\nDoble clic o F2: editar título · E: editar texto · R: revisado"
             " · Ctrl+G: ir al capítulo\n"
             "Arrastrar o Alt+↑/↓: mover · Ctrl+F: buscar · Ctrl+Z: deshacer · Ctrl+,: opciones")


def _quality_summary(report):
    """"2 graves · 5 por revisar" de un informe de calidad, o "" si no hay avisos."""
    counts = collections.Counter(i.level for i in report)
    return " · ".join(f"{counts[level]} {LEVEL_NAMES[level][counts[level] != 1]}" for level in convert.LEVELS
                      if counts[level])


def _swap_image(book, k, data):
    """Cambia la imagen del bloque k en una lista nueva: la de antes queda intacta para deshacer."""
    book.blocks = book.blocks[:k] + [dataclasses.replace(book.blocks[k], image=data)] + book.blocks[k + 1:]


def _diff_spans(before, after):
    """Tramos que cambian entre la vista previa de antes y la de después: ([(i, j) en before], [(i, j) en after])."""
    ops = difflib.SequenceMatcher(None, before, after, autojunk=False).get_opcodes()
    return ([(i1, i2) for op, i1, i2, _, _ in ops if op in ("replace", "delete")],
            [(j1, j2) for op, _, _, j1, j2 in ops if op in ("replace", "insert")])


def _worker(events, work, args, report):
    """Corre en otro proceso: PyMuPDF retiene el GIL y, en un hilo, trabaría la ventana. args es la tupla o,
    desde App.run, la ruta del archivo donde la guardó."""
    if multiprocessing.parent_process() is not None:  # su registro, a la ventana (en las pruebas corre aquí mismo)
        logging.getLogger().handlers[:] = [registro.ToQueue(events)]
        logging.getLogger().setLevel(logging.DEBUG)
    log = logging.getLogger("trabajo")
    started = time.perf_counter()
    try:
        if isinstance(args, str):
            path = args
            try:
                with open(path, "rb") as f:
                    args = pickle.load(f)
            finally:
                with contextlib.suppress(OSError):
                    os.remove(path)
        if report:
            result = work(*args, progress=lambda done, total: events.put(("progress", done, total)))
        else:
            result = work(*args)
        log.info("%s terminó en %.1f s · memoria máx. %s MB", getattr(work, "__name__", work),
                 time.perf_counter() - started, registro.peak_memory_mb())
        events.put(("done", result))
    except convert.BookError as e:  # el libro no se puede convertir: se avisa, no es un fallo de la app
        log.warning("%s no pudo: %s", getattr(work, "__name__", work), e)
        events.put(("error", str(e)))
    except OSError as e:  # carpeta de solo lectura, disco lleno, archivo abierto en otro programa: no es un fallo
        log.warning("%s no pudo escribir: %s", getattr(work, "__name__", work), e)
        events.put(("error", _disk_error(e)))
    except Exception as e:
        details = registro.crash_details(e.__traceback__)  # qué valía qué donde saltó
        log.exception("%s falló tras %.1f s · memoria máx. %s MB\n%s", getattr(work, "__name__", work),
                      time.perf_counter() - started, registro.peak_memory_mb(), details)
        events.put(("error", str(e) or type(e).__name__))  # MemoryError() no trae mensaje
        events.put(("log", f"{traceback.format_exc()}{details}"))  # la ventana lo apunta en errores.log


# EPUBCheck, el validador oficial de EPUB (W3C, licencia BSD): se descarga una vez, a petición, junto a las preferencias
EPUBCHECK_VERSION = "5.4.0"
# Herramientas → «Apoyar el proyecto»: las mismas cuentas que .github/FUNDING.yml
DONATE = (("GitHub Sponsors", "https://github.com/sponsors/rodriguezrobinj"), ("Ko-fi", "https://ko-fi.com/rodriguezrobinj"))
EPUBCHECK_URL = (f"https://github.com/w3c/epubcheck/releases/download/v{EPUBCHECK_VERSION}/"
                 f"epubcheck-{EPUBCHECK_VERSION}.zip")
# Resumen de lo que trae el zip oficial (_epubcheck_digest), sacado de la copia de 5.4.0 descargada de GitHub: el zip
# no se guarda y así vale sea cual sea su compresión. Con otra versión hay que sacarlo de nuevo; vacío, no se comprueba
EPUBCHECK_SHA256 = "2f6c560858b770a2278c4c319f3a4f657f1e580e91ca0a0f948975a259281886"
EPUBCHECK_LEVELS = {"FATAL": "Error grave", "ERROR": "Error", "WARNING": "Advertencia", "USAGE": "Sugerencia",
                    "INFO": "Información"}


def _epubcheck_jar():
    return sidefiles.SETTINGS.parent / f"epubcheck-{EPUBCHECK_VERSION}" / "epubcheck.jar"


def _epubcheck_digest(z):
    """sha256 de los nombres y el sha256 de cada archivo del zip, en orden."""
    digest = hashlib.sha256()
    for name in sorted(n for n in z.namelist() if not n.endswith("/")):
        digest.update(name.encode() + b"\0" + hashlib.sha256(z.read(name)).digest())
    return digest.hexdigest()


def _download_epubcheck(folder):
    """Descarga EPUBCheck y lo descomprime en folder (proceso de trabajo). Devuelve la ruta de su .jar."""
    folder, inside = Path(folder), f"epubcheck-{EPUBCHECK_VERSION}/"
    folder.mkdir(parents=True, exist_ok=True)
    part = folder / "epubcheck.zip.part"
    try:
        with urllib.request.urlopen(EPUBCHECK_URL, timeout=60) as response, open(part, "wb") as f:
            shutil.copyfileobj(response, f)
    except OSError as e:
        part.unlink(missing_ok=True)
        raise RuntimeError("No se pudo descargar EPUBCheck: comprueba la conexión a internet.") from e
    try:
        with zipfile.ZipFile(part) as z:
            names = z.namelist()
            # Solo su carpeta: un nombre con «..» o fuera de ella escribiría donde no debe
            if not names or any(not n.startswith(inside) or ".." in Path(n).parts for n in names):
                raise RuntimeError("El archivo descargado de EPUBCheck no es el esperado.")
            if EPUBCHECK_SHA256 and _epubcheck_digest(z) != EPUBCHECK_SHA256:  # Java ejecutaría lo que traiga
                raise RuntimeError("El EPUBCheck descargado no coincide con el oficial: no se usa.")
            # Se descomprime aparte y se pone en su sitio de una vez: un corte a mitad dejaba el .jar sin sus
            # bibliotecas y la ventana ya no lo volvía a descargar
            tmp = Path(tempfile.mkdtemp(prefix="lnepub-epubcheck-", dir=folder))
            try:
                z.extractall(tmp)
                shutil.rmtree(folder / inside, ignore_errors=True)
                os.replace(tmp / inside, folder / inside)
            finally:
                shutil.rmtree(tmp, ignore_errors=True)
    except zipfile.BadZipFile as e:
        raise RuntimeError("El archivo descargado de EPUBCheck no es el esperado.") from e
    finally:
        part.unlink(missing_ok=True)
    return str(folder / inside / "epubcheck.jar")


def _epubcheck_messages(data):
    """[(gravedad, dónde, mensaje)] del informe JSON de EPUBCheck, en español."""
    found = []
    for m in data.get("messages", []):
        where = (m.get("locations") or [{}])[0]
        place = where.get("path", "") + (f", línea {where['line']}" if (where.get("line") or -1) > 0 else "")
        found.append((EPUBCHECK_LEVELS.get(m.get("severity"), str(m.get("severity"))), place,
                      str(m.get("message", "")).strip()))
    return found


def _epubcheck(jar, epub):
    """EPUBCheck sobre epub con sus mensajes en español (proceso de trabajo: tarda de 5 a 30 s)."""
    with tempfile.TemporaryDirectory(prefix="lnepub-epubcheck-") as tmp:
        report = Path(tmp) / "informe.json"
        java = shutil.which("java")
        if not java:
            raise RuntimeError("EPUBCheck necesita Java, que no está instalado en este equipo.")
        run = subprocess.run([java, "-jar", jar, str(epub), "--json", str(report), "--locale", "es"],
                             capture_output=True, timeout=600,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))  # sin consola negra
        if not report.is_file():
            detail = (run.stderr or run.stdout).decode("utf-8", "replace").strip().splitlines()[-1:]
            raise RuntimeError("EPUBCheck no pudo revisar el libro." + (f"\n{detail[0]}" if detail else ""))
        return _epubcheck_messages(json.loads(report.read_text(encoding="utf-8")))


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


def _comment_block(blocks, texts, comment):
    """Párrafo del libro de un comentario: el que empieza por su texto (mejor en su página) o, si se editó, el más
    parecido de su página. texts: [(índice, texto)] de los párrafos. None si ya no está."""
    start, page = comment["text"], comment.get("page")
    hits = [k for k, t in texts if t.startswith(start)]
    if hits:
        return min(hits, key=lambda k: blocks[k].page != page)
    near = [(difflib.SequenceMatcher(None, t[:len(start)], start).ratio(), k) for k, t in texts if blocks[k].page == page]
    ratio, k = max(near, default=(0, None))
    return k if ratio >= 0.6 else None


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


def _alive_or_none(widget):
    """widget si sigue vivo; None (la ventana principal) si ya se cerró: avisar sobre uno borrado lanzaba RuntimeError."""
    return widget if widget is not None and shiboken6.isValid(widget) else None


def _kill_tree(pid):
    """Mata el proceso de trabajo con los que lanzó (java de EPUBCheck, Real-ESRGAN): terminate() solo mataba a
    ese y los suyos seguían hasta 10 min gastando CPU o GPU."""
    if os.name == "nt":
        with contextlib.suppress(OSError, subprocess.SubprocessError):
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True, timeout=10,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def _render_thumbs(jobs):
    """Proceso aparte: miniatura de la primera página de cada tomo [(archivo, destino)], que en las novelas es su
    portada. En la ventana, PyMuPDF congelaba el arranque."""
    for src, dest in jobs:
        try:
            with convert.open_pdf(src) as doc:
                page = doc[0]
                zoom = 124 / max(page.rect.height, 1)
                data = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("jpg", jpg_quality=85)
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            Path(dest).write_bytes(data)
        except Exception:  # PDF roto, protegido o vacío: la tarjeta se queda con el icono
            continue


def _start_thumbs(jobs):
    """Arranca _render_thumbs; None si no se pudo (la tarjeta se queda con el icono)."""
    try:
        proc = multiprocessing.Process(target=_render_thumbs, args=(jobs,), daemon=True)
        proc.start()
        return proc
    except Exception:
        return None


def _standby(events, jobs):
    """Proceso de trabajo preparado de antemano: con todo ya importado, espera su encargo (work, args, report) y lo
    hace como _worker. Arrancar uno nuevo para cada trabajo costaba 1,7 s en el .exe antes de empezar."""
    parent = multiprocessing.parent_process()
    while True:
        try:
            job = jobs.get(timeout=2)
            break
        except queue.Empty:
            if parent is not None and not parent.is_alive():
                return  # la ventana murió sin avisar: nadie le daría encargo
    _worker(events, *job)


def _start_standby():
    """(proceso, eventos, encargos) de _standby, o None si no arranca: los trabajos arrancan su proceso al momento."""
    try:
        events, jobs = multiprocessing.Queue(), multiprocessing.Queue()
        proc = multiprocessing.Process(target=_standby, args=(events, jobs), daemon=True)
        proc.start()
        return proc, events, jobs
    except Exception:
        LOG.warning("No se pudo preparar el proceso de trabajo", exc_info=True)
        return None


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
    _fit_review(pdf, book)
    with contextlib.closing(convert.open_pdf(pdf)) as doc:  # la ventana lo abre sin volver a recorrerlo
        shown = {"toc": _toc_page(doc), "jpx": doc.jpx}
    return book, convert.duplicate_images(book), convert.quality_report(book), convert.report_memos(), shown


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


def _same_type(value, like):
    """Valor de ajustes.json válido para una opción: el mismo tipo que su valor de fábrica (escrito a mano puede
    traer «sí» donde va true)."""
    return isinstance(value, bool) if isinstance(like, bool) else type(value) is type(like)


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


def _image_file(path):
    """Imagen PNG o JPG local de los ajustes (el logo); "" si no lo es o ya no existe."""
    path = str(path or "")
    return path if (Path(path).is_absolute() and not _network_path(path) and path.lower().endswith((".png", ".jpg", ".jpeg"))
                    and Path(path).is_file()) else ""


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


KINDLE_MAIL = 50_000_000  # límite de Send to Kindle por correo; la web admite hasta 200 MB


def _block_title(block):
    """El nombre de la fila de un título: el del índice del EPUB de entrada o su texto, sin etiquetas."""
    return block.title or _title_text(block.html)


def _reader_kind(root):
    """"kindle", "kobo" o "usb" según las carpetas de la unidad."""
    root = Path(root)
    if (root / "documents").is_dir() and (root / "system").is_dir():
        return "kindle"
    return "kobo" if (root / ".kobo").is_dir() else "usb"


def _drives():
    """Unidades extraíbles con disco: [(raíz, etiqueta)]. Los lectores MTP no tienen letra y no salen;
    un lector de tarjetas vacío falla en GetVolumeInformationW y se salta."""
    k32 = ctypes.windll.kernel32
    mask, found = k32.GetLogicalDrives(), []
    for n in range(26):
        root = f"{chr(65 + n)}:\\"
        if mask >> n & 1 and k32.GetDriveTypeW(root) == 2:  # DRIVE_REMOVABLE
            label = ctypes.create_unicode_buffer(261)
            if k32.GetVolumeInformationW(root, label, 261, None, None, None, None, 0):
                found.append((root, label.value or "USB"))
    return found


# La revisión (tipos, títulos editados, datos del libro y opciones) se guarda junto al PDF en un
# .json: al volver a abrir el mismo PDF se recupera, aunque se haya cerrado la ventana sin generar.
def _review_path(pdf):
    return sidefiles.path(pdf, ".lnepub.json")


def _grammar_path(pdf):
    return sidefiles.path(pdf, ".lnepub.gramatica.json")


def _fingerprint(pdf):
    """Tamaño, fecha y resumen del final del PDF (su índice y su /ID): si cambian el tamaño o el resumen, la
    revisión guardada es de otro PDF y no se usa. La fecha no cuenta: OneDrive la cambia al sincronizar."""
    with open(pdf, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        f.seek(max(0, size - 65536))
        return [size, os.fstat(f.fileno()).st_mtime_ns, hashlib.sha1(f.read()).hexdigest()]


def _same_pdf(saved, pdf):
    """saved (el "pdf" de una revisión) es de este PDF. Las revisiones de antes no traen resumen: basta el tamaño."""
    now = _fingerprint(pdf)
    return saved[0] == now[0] and list(saved[2:]) in ([], now[2:])


def _read_review(pdf, blocks=None):
    """Revisión guardada de este PDF, o None si no hay o si el PDF cambió desde entonces. Sin blocks
    (el panel de serie, que no analiza) solo se compara el PDF (_same_pdf: sin la fecha, que OneDrive cambia y
    apartaba la revisión aunque el PDF fuera el mismo)."""
    try:
        state = json.loads(_review_path(pdf).read_text(encoding="utf-8"))
        if (_same_pdf(state["pdf"], pdf) and blocks in (None, state["blocks"])
                and isinstance(state["rows"], dict)):
            return state
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        pass
    return None


def _migrate_review(state, book):
    """Revisión hecha con el análisis de antes de convert._credit_pages_as_images (la página del grupo como texto),
    trasladada a los bloques de ahora: sus cambios se repiten sobre el libro de antes y cada índice se cuenta con
    la página ya en una ilustración. None si no es de ese análisis o si algún cambio tocaba la página del grupo."""
    raw, candidates, spans_before = convert.uncredited(book)
    raw = [dataclasses.replace(b) for b in raw]  # copias: repetir los cambios no toca el libro
    regions = [raw[s:s + n] for s, n in spans_before]
    if not regions or state.get("blocks") != len(raw):
        return None
    work = dataclasses.replace(book, blocks=raw, candidates=candidates, credit_pages=[])

    def spans():  # dónde está ahora cada página del grupo: (inicio, bloques)
        found = []
        for region in regions:
            at = next((i for i, b in enumerate(work.blocks) if b is region[0]), None)
            if at is None or any(work.blocks[at + j] is not b for j, b in enumerate(region)):
                raise LookupError
            found.append((at, len(region)))
        return found

    def new(i, where):  # índice de antes -> de ahora; dentro de una página del grupo no hay
        if any(s < i < s + n for s, n in where):
            raise LookupError
        return i - sum(n - 1 for s, n in where if s + n <= i)

    edits = []
    try:
        for edit in state.get("edits", []):
            where = spans()
            if edit[0] == "image":
                edits.append(["image", new(int(edit[1]), where), edit[2]])
            elif edit[0] in ("head", "title"):
                edits.append([edit[0], new(int(edit[1]), where), *edit[2:5]])
            elif edit[0] == "move":
                start, end, dest = int(edit[1]), int(edit[2]), int(edit[3])
                if any(start < s + n and end > s for s, n in where):
                    raise LookupError
                edits.append(["move", new(start, where), new(end, where), new(dest, where)])
                convert.move_section(work, start, end, dest)
            else:
                start, end = int(edit[0]), int(edit[1])
                if any(start < s + n and end > s for s, n in where):
                    raise LookupError
                edits.append([new(start, where), new(end, where), *edit[2:4]])
                convert.edit_section(work, start, end, str(edit[2]), _images(), exact=len(edit) > 3)
        where = spans()
        rows = {}
        for item, row in state["rows"].items():
            k = int(item)
            if not any(s <= k < s + n for s, n in where):  # las filas de la página del grupo ya no existen
                rows[str(new(k, where))] = row
        at = state.get("editor_at")
        at = new(at, where) if isinstance(at, int) and not any(s <= at < s + n for s, n in where) else None
    except (LookupError, ValueError, TypeError, IndexError):
        return None
    return {**state, "blocks": len(book.blocks), "edits": edits, "rows": rows, "editor_at": at}


def _migrate_dropped(state, book):
    """Revisión hecha cuando los títulos de solo ilustraciones (Witch 1: «Insert», «Title Page») aún eran
    capítulos, trasladada: cada índice se cuenta sin ellos y sus filas se van. None si no es de ese análisis o si
    algún cambio de texto los tocaba."""
    marks = [i for i, _ in book.dropped_titles]  # dónde estaban, en el análisis de antes
    if not marks or state.get("blocks") != len(book.blocks) + len(marks):
        return None

    def new(i):
        if i in marks:
            raise LookupError
        return i - sum(1 for m in marks if m < i)

    try:
        edits = []
        for edit in state.get("edits", []):
            if edit[0] == "image":
                edits.append(["image", new(int(edit[1])), edit[2]])
            elif edit[0] in ("head", "title"):
                edits.append([edit[0], new(int(edit[1])), *edit[2:5]])
            elif edit[0] == "move" or int(edit[0]) <= max(marks):
                raise LookupError  # mover, o reescribir antes de ellos (cambia dónde quedan): ya no se puede contar
            else:
                edits.append([new(int(edit[0])), new(int(edit[1])), *edit[2:4]])
        rows = {str(new(int(item))): row for item, row in state["rows"].items() if int(item) not in marks}
        at = state.get("editor_at")
        at = new(at) if isinstance(at, int) and at not in marks else None
    except (LookupError, ValueError, TypeError, IndexError, KeyError):
        return None
    return {**state, "blocks": len(book.blocks), "edits": edits, "rows": rows, "editor_at": at}


def _review_for(pdf, book):
    """La revisión guardada de pdf para este análisis: la suya o, si se hizo con la página del grupo como texto o
    con los títulos de solo ilustraciones, trasladada (_migrate_review, _migrate_dropped). None si no hay o es de
    otro análisis."""
    state = _read_review(pdf, len(book.blocks))
    if book.origin and state and not state.get("faithful"):  # de cuando un EPUB se leía como PDF: no casa
        return None
    if state or not (book.credit_pages or book.dropped_titles):
        return state
    old = _read_review(pdf)
    if not old:
        return None
    return (_migrate_review(old, book) if book.credit_pages else None) or _migrate_dropped(old, book)


def _fit_review(pdf, book):
    """Si la revisión de antes tocaba la página del grupo (Eminence 7 editó la suya) y no se puede trasladar, el
    libro vuelve a llevar esas páginas como texto: así la revisión coincide entera y no se pierde nada."""
    if not book.credit_pages or _review_for(pdf, book):
        return
    old = _read_review(pdf)
    blocks, candidates, _ = convert.uncredited(book)
    if old and old.get("blocks") == len(blocks):
        book.blocks, book.candidates, book.credit_pages = blocks, candidates, []


def _set_aside(pdf):
    """Revisión guardada que ya no vale (otro análisis u otro PDF), apartada en .bak antes de que la ventana
    escriba la nueva encima. Devuelve la copia, o None si no había revisión."""
    review = _review_path(pdf)
    backup = sidefiles.backup(review)
    try:
        os.replace(review, backup)
    except OSError:
        return None  # no había revisión
    return backup


def _inherited(pdf, series):
    """Datos de la serie (INHERITED) de otros tomos de la misma serie en la misma carpeta: cada uno, del más reciente
    que lo tiene (Making Magic: la revisión del EPUB original, sin glosario y más reciente que la del traducido, dejaba
    el tomo 2 sin glosario). Sin ninguno ahí, lo guardado al revisar otro tomo (_remember_series). {} si no hay."""
    found = []
    for path in Path(pdf).parent.glob("*.lnepub.json") if series else ():
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            if path != _review_path(pdf) and str(state.get("series", "")).strip().lower() == series.strip().lower():
                found.append((path.stat().st_mtime, path.name, state))
        except (OSError, ValueError, AttributeError):
            continue
    if not found:  # tomo en otra carpeta
        state = _series_store().get(series.strip().lower(), {}) if series else {}
        return {name: state[name] for name in INHERITED if name in state}
    found.sort(key=lambda f: f[:2], reverse=True)
    out = {}
    for name in INHERITED:
        have = [state[name] for _, _, state in found if name in state]
        if have:
            out[name] = next((v for v in have if v not in ("", [], {})), have[0])
    return out


def _series_path():
    return sidefiles.SETTINGS.with_suffix(".series.json")  # junto a las preferencias: vale para cualquier carpeta


def _series_store():
    try:
        store = json.loads(_series_path().read_text(encoding="utf-8"))
        return store if isinstance(store, dict) else {}
    except (OSError, ValueError):
        return {}


def _remember_series(state):
    """Guarda lo que comparten los tomos (INHERITED) con el nombre de la serie, para heredarlo aunque
    el siguiente tomo esté en otra carpeta."""
    series = str(state.get("series", "")).strip().lower()
    if not series:
        return
    store = _series_store()
    store[series] = {name: state[name] for name in INHERITED if name in state}
    try:
        _series_path().parent.mkdir(parents=True, exist_ok=True)
        sidefiles.write_json(_series_path(), store)
    except OSError:
        pass  # sin esto solo se hereda en la misma carpeta, como antes


def _replay(book, state):
    """Vuelve a aplicar al libro recién analizado los cambios de bloques de una revisión, en su orden
    (cada uno cuenta los bloques tal como los dejó el anterior): textos editados [inicio, fin, texto],
    secciones movidas ["move", inicio, fin, destino], ilustraciones cambiadas ["image", bloque, archivo] y
    cabeceras de capítulo editadas ["head", bloque, archivo, antes, después] y títulos con formato ["title",
    bloque, línea sin «# »]. Devuelve los aplicados."""
    done = []
    for edit in state.get("edits", []):
        try:
            if edit[0] == "image":
                k, path = int(edit[1]), str(edit[2])
                if not (0 <= k < len(book.blocks) and book.blocks[k].kind in ("image", "heading")):  # o un título dibujado
                    break
                try:
                    if _stored_image(path):  # otra ruta (de red, de una revisión ajena) no se abre
                        _swap_image(book, k, convert.load_cover(path))
                except ValueError:
                    pass  # la imagen ya no está: se queda la del PDF, y el cambio se recuerda por si vuelve
                done.append(["image", k, path])
                continue
            if edit[0] == "title":
                k, text = int(edit[1]), str(edit[2])
                if not (0 <= k < len(book.blocks) and book.blocks[k].kind == "heading"):
                    break
                convert.set_title_html(book, k, text)
                done.append(["title", k, text])
                continue
            if edit[0] == "head":
                k, shell = int(edit[1]), [str(part) for part in edit[2:5]]
                if not 0 <= k < len(book.blocks) or len(shell) != 3:
                    break
                convert.set_shell(book, k, shell)
                done.append(["head", k, *shell])
                continue
            if edit[0] == "move":
                start, end, dest = int(edit[1]), int(edit[2]), int(edit[3])
                if not (0 <= start < end <= len(book.blocks) and 0 <= dest <= len(book.blocks)) or start <= dest < end:
                    break
                convert.move_section(book, start, end, dest)
                done.append(["move", start, end, dest])
                continue
            start, end, text = int(edit[0]), int(edit[1]), str(edit[2])
            if not 0 <= start <= end <= len(book.blocks):  # 0: página propia o arreglo al principio del libro
                break
        except (TypeError, ValueError, IndexError):
            break  # el .json se puede editar a mano
        exact = len(edit) > 3  # de ahora: «<center>» escrito; una vieja reconoce el centrado sin él
        convert.edit_section(book, start, end, text, _images(), exact=exact)
        done.append([start, end, text, *edit[3:4]])
    return done


def _cover_image(doc, choice, book=None):
    """Portada elegida: ("page", n) es una página del PDF (desde 0); ("file", ruta), una imagen;
    ("image", k), la ilustración del bloque k; ("text", ""), la dibujada con los datos del libro."""
    kind, value = choice
    if kind == "text":
        return convert.text_cover(book)
    if kind == "page":
        return convert._render(doc[value], crop=True)
    if kind == "image":
        return book.blocks[int(value)].image
    if _network_path(value):
        raise convert.BookError("La imagen está en una carpeta de red: cópiala al equipo y elígela desde ahí.")
    return convert.load_cover(value)


def _parse_replacements(text):
    """Una regla por línea, "buscar -> reemplazo"; las líneas sin flecha no cuentan."""
    rules = []
    for line in text.splitlines():
        if "->" in line:
            find, new = (s.strip() for s in line.split("->", 1))
            if find:
                rules.append([find, new])
    return rules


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
            with convert.open_pdf(pdf) as doc:
                book.cover = _cover_image(doc, state["cover"], book)
        except Exception:
            pass  # la imagen de portada ya no existe: se queda la del PDF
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


ANILIST = "https://graphql.anilist.co"  # API pública, sin clave
ROLES = {"MAIN": "Principal", "SUPPORTING": "Secundario", "BACKGROUND": "De fondo"}  # papeles de AniList
ANILIST_QUERY = """query ($q: String) { Page(perPage: 6) { media(search: $q, type: MANGA, format: NOVEL) {
  title { romaji english native } startDate { year } genres description(asHtml: false)
  staff(perPage: 10) { edges { role node { name { full native } } } }
  characters(sort: [ROLE, RELEVANCE], perPage: 25) { edges { role node { name { full } } } } } } }"""
GENRES = {"Action": "Acción", "Adventure": "Aventura", "Comedy": "Comedia", "Drama": "Drama", "Ecchi": "Ecchi",
          "Fantasy": "Fantasía", "Horror": "Terror", "Mahou Shoujo": "Mahō shōjo", "Mecha": "Mecha",
          "Music": "Música", "Mystery": "Misterio", "Psychological": "Psicológico", "Romance": "Romance",
          "Sci-Fi": "Ciencia ficción", "Slice of Life": "Recuentos de la vida", "Sports": "Deportes",
          "Supernatural": "Sobrenatural", "Thriller": "Suspense"}  # los géneros de AniList, en español


def _lookup(series):
    """Busca la serie entre las novelas ligeras de AniList (_anilist_results). En el proceso de trabajo:
    la red puede tardar y la ventana no debe quedarse colgada."""
    body = json.dumps({"query": ANILIST_QUERY, "variables": {"q": series}}).encode()
    request = urllib.request.Request(ANILIST, body, {"Content-Type": "application/json", "Accept": "application/json",
                                                     "User-Agent": "PDF a EPUB"})
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            data = json.load(response)
    except (OSError, ValueError) as e:
        raise convert.BookError(f"No se pudo consultar AniList: {e}") from e
    return _anilist_results(data)


def _anilist_results(data):
    """Respuesta de AniList -> [{name, author, illustrator, original_title, subjects, description, characters}],
    characters: [(nombre, papel)] con papel una clave de ROLES, los principales primero.
    La sinopsis de AniList está en inglés; se le quitan las etiquetas y la nota "(Source: …)"."""
    found = []
    for m in (((data.get("data") or {}).get("Page") or {}).get("media") or []):
        title = m.get("title") or {}
        staff = [(edge.get("role") or "", ((edge.get("node") or {}).get("name") or {}).get("full") or "",
                  ((edge.get("node") or {}).get("name") or {}).get("native") or "")
                 for edge in (m.get("staff") or {}).get("edges") or []]
        author, author_native = next(((n, j) for role, n, j in staff if re.search(r"story|original", role, re.I)),
                                     ("", ""))
        illustrator, illustrator_native = next(((n, j) for role, n, j in staff
                                                if re.search(r"\b(art|illustration)\b", role, re.I)
                                                and not re.search(r"story", role, re.I)), ("", ""))
        name = title.get("romaji") or title.get("english") or ""
        year = (m.get("startDate") or {}).get("year")
        english = title.get("english") or ""
        text = re.sub(r"<br\s*/?>", "\n", m.get("description") or "", flags=re.I)
        text = html.unescape(re.sub(r"<[^>]+>", "", text))
        text = re.sub(r"\(Source:[^)]*\)\s*$", "", text.strip()).strip()
        found.append({"name": name + (f" ({year})" if year else "") + (f" · {english}" if english and english != name else ""),
                      "author": author, "illustrator": illustrator, "original_title": title.get("native") or "",
                      "author_native": author_native, "illustrator_native": illustrator_native,
                      "romaji_title": title.get("romaji") or "",
                      "subjects": ", ".join(GENRES.get(g, g) for g in m.get("genres") or []),
                      "description": re.sub(r"\n{3,}", "\n\n", text),
                      "characters": [(edge["node"]["name"]["full"], edge.get("role") or "")
                                     for edge in (m.get("characters") or {}).get("edges") or []
                                     if ((edge.get("node") or {}).get("name") or {}).get("full")]})
    return found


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


def _lan_ip():
    """IP de este equipo en la red local: la de la ruta por defecto. Conectar un socket UDP no envía nada."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


AUTOSAVE_MS = 2000  # la revisión se guarda sola este tiempo después del último cambio
SEND_MINUTES = 10  # «Enviar al móvil» deja de enviar solo, por si la ventana se queda abierta


def _serve(path, host):
    """Sirve el EPUB por HTTP en un puerto libre, desde un hilo: solo lee un archivo, no usa PyMuPDF. Solo en
    server.path, con una clave al azar: cualquiera en la misma Wi-Fi (un café, una residencia) podía bajarlo
    probando puertos. server.shutdown() lo para."""
    data, name = Path(path).read_bytes(), Path(path).name

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path != self.server.path:
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/epub+zip")
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{urllib.parse.quote(name)}")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)  # si el móvil corta a mitad, falla aquí y no cuenta como enviado
            self.server.downloaded = True  # el panel de serie lo cuenta como enviado al cerrar la ventana

        def log_message(self, *args):
            pass  # el .exe no tiene consola: escribir en stderr (None) fallaría

    server = http.server.ThreadingHTTPServer((host, 0), Handler)
    server.path, server.downloaded = f"/{secrets.token_urlsafe(8)}/{urllib.parse.quote(name)}", False
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def _calibre():
    """calibre.exe si está instalado: en el PATH o en su carpeta de siempre."""
    found = shutil.which("calibre")
    for var in ("ProgramFiles", "ProgramFiles(x86)"):
        if not found and os.environ.get(var) and (Path(os.environ[var]) / "Calibre2" / "calibre.exe").is_file():
            found = str(Path(os.environ[var]) / "Calibre2" / "calibre.exe")
    return found


def _dropped_pdf(mime):
    """El primer .pdf o .epub de lo que se suelta sobre la ventana; None si no hay ninguno."""
    for url in mime.urls() if mime.hasUrls() else []:
        path = url.toLocalFile()
        if path.lower().endswith((".pdf", ".epub")) and Path(path).is_file():
            return path
    return None


def _sent_path():
    return sidefiles.SETTINGS.with_suffix(".envios.json")  # junto a las preferencias: vale para cualquier carpeta


def _sent_key(epub):
    return os.path.normcase(os.path.abspath(epub))


def _record_send(epub, how):
    """Apunta el último envío del EPUB al lector, para el panel de serie. Si falla no se avisa: el envío ya
    está hecho y el registro solo informa."""
    try:
        path = _sent_path()
        sent = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}
        sent[_sent_key(epub)] = {"how": how, "when": f"{datetime.now():%Y-%m-%d}"}
        path.parent.mkdir(parents=True, exist_ok=True)
        sidefiles.write_json(path, sent)
    except (OSError, ValueError, AttributeError, TypeError):
        pass


def _sent_text(epub):
    """«USB · 07/11»: cómo y cuándo se envió el EPUB por última vez, o «—»."""
    try:
        entry = json.loads(_sent_path().read_text(encoding="utf-8")).get(_sent_key(epub))
        _, month, day = entry["when"].split("-")
        return f"{entry['how']} · {day}/{month}"
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        return "—"


def _missing_volumes(paths):
    """«Faltan los tomos 2 y 5»: los tomos enteros que faltan entre el primero y el último de cada serie de la
    carpeta. Con varias series, una línea por serie con su nombre."""
    series = {}
    for path in paths:
        name, volume = convert._series_volume(Path(path).stem, "")
        if volume and float(volume).is_integer():
            series.setdefault(name.casefold(), (name, set()))[1].add(int(float(volume)))
    lines = []
    for name, numbers in series.values():
        gaps = [str(n) for n in range(min(numbers), max(numbers)) if n not in numbers]
        if gaps:
            listed = gaps[0] if len(gaps) == 1 else ", ".join(gaps[:-1]) + " y " + gaps[-1]
            lines.append((name, ("falta el tomo " if len(gaps) == 1 else "faltan los tomos ") + listed))
    if len(lines) == 1:
        return lines[0][1][0].upper() + lines[0][1][1:]
    return "\n".join(f"{name}: {text}" for name, text in lines)


def _volume_epub(pdf):
    """El EPUB de un tomo: el normal o el de Kobo, el que exista."""
    epub = Path(_epub_name(_out(pdf), False))
    return epub if epub.exists() else Path(_epub_name(_out(pdf), True))


def _title_score(series, item):
    """Cuánto se parece series a algún título del resultado de AniList (romanizado, inglés o japonés): 1 si es igual."""
    wanted = series.casefold().strip()
    names = [item.get("romaji_title", ""), item.get("original_title", "")]
    names += [re.sub(r" \(\d{4}\)$", "", part) for part in item.get("name", "").split(" · ")]
    names += [n.split(":")[0] for n in names]  # sin el subtítulo: «Serie: Subtítulo largo» es la serie
    return max((difflib.SequenceMatcher(None, wanted, n.casefold().strip()).ratio() for n in names if n), default=0)


def _in_cloud(path):
    """El archivo es un marcador de OneDrive (u otro proveedor) cuyos datos aún no están en el equipo."""
    try:
        # FILE_ATTRIBUTE_OFFLINE, RECALL_ON_OPEN y RECALL_ON_DATA_ACCESS
        return bool(getattr(os.stat(path), "st_file_attributes", 0) & (0x1000 | 0x40000 | 0x400000))
    except OSError:
        return False


def _volume_status(pdf):
    """Estado de un tomo: «EPUB generado», «EPUB anterior a la revisión», «En curso, sin EPUB» o «Sin empezar».
    «Revisado» queda para el ✓ de cada capítulo: una revisión guardada no dice cuántos se han revisado."""
    pdf = Path(pdf)
    # Un PDF solo en la nube (OneDrive «disponible en línea»): leer su huella lo descargaba entero al abrir la app
    state = (_review_path(pdf).exists() or None) if _in_cloud(pdf) else _read_review(pdf)
    epub = _volume_epub(pdf)
    if epub.exists() and (not state or epub.stat().st_mtime >= _review_path(pdf).stat().st_mtime - 5):
        return "EPUB generado"
    if epub.exists():
        return "EPUB anterior a la revisión"
    return "En curso, sin EPUB" if state else "Sin empezar"


class Window(QMainWindow):
    """Ventana principal: pasa a App el cierre (puede cancelarlo) y el PDF que se suelta encima."""
    on_close = on_drop = None

    def __init__(self):
        qtk.app()  # sin QApplication, Qt aborta el proceso al crear la ventana, sin decir nada
        super().__init__()
        self.setAcceptDrops(True)
        self.caption = None

    def showEvent(self, event):
        qtk.use_caption(self)  # barra de título del tema (la de Windows 10 era negra)
        super().showEvent(event)

    def nativeEvent(self, kind, message):
        handled, result = qtk.caption_event(self, kind, message)
        return (handled, result) if handled else super().nativeEvent(kind, message)

    def closeEvent(self, event):
        if self.on_close:  # App.close decide. Su root.close() de dentro no cierra (Qt no cierra dos veces a la
            event.setAccepted(bool(self.on_close()))  # vez): la X de la barra pedía un segundo clic

    def dragEnterEvent(self, event):
        if _dropped_pdf(event.mimeData()):
            event.acceptProposedAction()

    def dropEvent(self, event):
        path = _dropped_pdf(event.mimeData())
        if path and self.on_drop:
            event.acceptProposedAction()
            self.on_drop(path)


def _skeleton_rows(tree):
    """Barras de la lista mientras se analiza: tipo, título de largo variado, lectura y página."""
    def bars(width, height):
        step, header = tree.fontMetrics().height() + 8, tree.header()
        rects = []
        for row in range(height // step):
            y = row * step + step / 2 - 5
            for n in range(4):
                x, w = header.sectionPosition(n), header.sectionSize(n)
                if n == 1:  # el título, alineado a la izquierda y de largo distinto en cada fila
                    rects.append(QRectF(x + 8, y, (w - 16) * (0.4 + 0.12 * (row * 3 % 5)), 10))
                else:
                    rects.append(QRectF(x + w * 0.25, y, w * 0.5, 10))
        return rects
    return bars


def _skeleton_page(view):
    """Barras de una hoja de vista previa mientras se analiza: un título y párrafos de líneas."""
    def bars(width, height):
        w, h = view.size_
        left = (width - w) / 2  # la hoja va centrada arriba (Preview)
        rects, y, n = [QRectF(left + w * 0.25, h * 0.08, w * 0.5, 12)], h * 0.08 + 34, 0
        while w and y + 8 < h * 0.94:
            n += 1
            rects.append(QRectF(left + w * 0.1, y, w * 0.8 * (0.55 if n % 6 == 0 else 1), 7))
            y += 22 if n % 6 == 0 else 14
        return rects
    return bars


def _skeleton_strip(width, height):
    """Miniaturas de la tira mientras se analiza, donde irán las de verdad (Strip: márgenes 4, separación 6)."""
    thumb = int(THUMB_HEIGHT * 0.71)
    return [QRectF(4 + n * (thumb + 6), 4, thumb, THUMB_HEIGHT) for n in range(width // (thumb + 6) + 1)]


def _combo(var, values, width, other=None, changed=None):
    """Desplegable de var. other: el último elemento («Otro…»), que pide uno propio con other(el de antes)."""
    box = QComboBox()
    box.addItems(values + (["Otro…"] if other else []))
    box.setMinimumContentsLength(width)
    box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    var.combo(box, own=bool(other))
    if other:
        qtk.ask_other(box, other)
    if changed:
        box.activated.connect(lambda _: changed())
    return box


class _FindHits(QStyledItemDelegate):
    """Fila de resultados de búsqueda: resalta el término buscado con fondo sel y seminegrita en los dos temas,
    manteniendo el texto plano del ítem y el recorte con «…» a la derecha."""

    def __init__(self, view, colors):
        super().__init__(view)
        self.colors = colors  # () -> theme.colors(dark)
        self.term = ""

    def runs(self, text, term=None):
        """Parte text en [(trozo, coincide)] sin tocar «pág. N · » ni perder caracteres."""
        needle = self.term if term is None else term
        if not needle:
            return [(text, False)]
        prefix, sep, body = text.partition(" · ")
        head = [(prefix + sep, False)] if sep else []
        target = body if sep else text
        out, pos = [], 0
        for m in re.finditer(re.escape(needle), target, re.IGNORECASE):
            if m.start() > pos:
                out.append((target[pos:m.start()], False))
            out.append((m.group(0), True))
            pos = m.end()
        if pos < len(target):
            out.append((target[pos:], False))
        return head + out

    def fit_runs(self, runs, fm_norm, fm_hit, width):
        """Recorta la lista de tramos al ancho disponible terminando con «…» a la derecha."""
        total = sum((fm_hit if hit else fm_norm).horizontalAdvance(piece) for piece, hit in runs)
        if total <= width:
            return runs
        shown, used = [], 0
        for piece, hit in runs:
            fm = fm_hit if hit else fm_norm
            w = fm.horizontalAdvance(piece)
            if used + w <= width:
                shown.append((piece, hit))
                used += w
                continue
            rem = max(0, width - used)
            cut = fm.elidedText(piece, Qt.TextElideMode.ElideRight, rem)
            if cut:
                shown.append((cut, hit))
            elif shown:
                prev_text, prev_hit = shown[-1]
                shown[-1] = (prev_text.rstrip() + "…", prev_hit)
            break
        return shown

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = opt.text
        style = opt.widget.style() if opt.widget else QApplication.style()
        rect = style.subElementRect(QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget)
        if not rect.isValid() or rect.width() <= 0:
            rect = opt.rect.adjusted(4, 0, -4, 0)
        opt.text = ""
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        tones = self.colors()
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        normal_font = QFont(opt.font)
        hit_font = QFont(opt.font)
        hit_font.setWeight(QFont.Weight.DemiBold)
        fm_norm, fm_hit = QFontMetrics(normal_font), QFontMetrics(hit_font)
        pieces = self.fit_runs(self.runs(text), fm_norm, fm_hit, rect.width())
        painter.save()
        painter.setClipRect(rect)
        x = rect.left()
        ink = QColor(tones["acc_ink"] if selected else tones["ink"])
        bg = QColor(tones["sel"])
        for piece, hit in pieces:
            fm = fm_hit if hit else fm_norm
            w = fm.horizontalAdvance(piece)
            if hit and not selected:  # sobre la fila elegida (acc), basta la seminegrita para no bajar contraste
                painter.setPen(Qt.PenStyle.NoPen)
                painter.setBrush(bg)
                painter.drawRoundedRect(QRectF(x - 1, rect.top() + 1, w + 2, rect.height() - 2), 3, 3)
            painter.setFont(hit_font if hit else normal_font)
            painter.setPen(ink)
            painter.drawText(QRect(x, rect.top(), w + 2, rect.height()),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, piece)
            x += w
        painter.restore()


_ONLINE_YEAR = re.compile(r"\s*\((\d{4})\)\s*$")


def _plain_fast(block):
    """Texto sin HTML de un bloque; evita regex y unescape cuando no hay etiquetas ni entidades."""
    text = block.html
    return text if "<" not in text and "&" not in text else convert._plain(block)


def _word_count_fast(text):
    """Palabras de text: sin caracteres CJK (ningún código >= U+2E80) evita la regex de convert.word_count."""
    if not text:
        return 0
    return len(text.split()) if max(text) < "\u2e80" else convert.word_count(text)


def _split_online_name(item):
    """Parte un resultado de AniList en (título principal, «año · título en inglés») para no cortarlo a mitad."""
    left, _, english = item.get("name", "").partition(" · ")
    match = _ONLINE_YEAR.search(left)
    year = match.group(1) if match else ""
    main = left[:match.start()].strip() if match else left.strip()
    sub = " · ".join(part for part in (year, english.strip()) if part)
    return main, sub


class _OnlineItem(QStyledItemDelegate):
    """Resultado de AniList en dos niveles: título principal arriba y, si hay año o título en inglés, debajo más
    pequeño y en gris (muted) para que los títulos largos se lean sin partirse a mitad."""
    PAD_X, PAD_Y, GAP = 6, 4, 2

    def __init__(self, view, colors):
        super().__init__(view)
        self.colors = colors  # () -> theme.colors(dark)

    @staticmethod
    def _sub_font(base):
        font = QFont(base)
        pt = font.pointSizeF()
        if pt > 0:
            font.setPointSizeF(max(7.5, pt - 1.0))
        return font

    def _width(self, option):
        view = self.parent()
        w = option.rect.width() if option.rect.width() > 40 else (view.viewport().width() if view else 600)
        return max(120, w - 2 * self.PAD_X - 8)

    def sizeHint(self, option, index):
        main, _, sub = (index.data() or "").partition("\n")
        width = self._width(option)
        flags = int(Qt.AlignmentFlag.AlignLeft | Qt.TextFlag.TextWordWrap)
        h = QFontMetrics(option.font).boundingRect(QRect(0, 0, width, 1000), flags, main).height()
        if sub:
            sub_fm = QFontMetrics(self._sub_font(option.font))
            h += self.GAP + sub_fm.boundingRect(QRect(0, 0, width, 1000), flags, sub).height()
        return QSize(width + 2 * self.PAD_X, h + 2 * self.PAD_Y)

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        text = index.data() or ""  # initStyleOption cambia «\n» por U+2028
        style = opt.widget.style() if opt.widget else QApplication.style()
        opt.text = ""
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)
        main, _, sub = text.partition("\n")
        tones = self.colors()
        rect = option.rect.adjusted(self.PAD_X, self.PAD_Y, -self.PAD_X, -self.PAD_Y)
        flags = int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap)
        painter.save()
        painter.setFont(opt.font)
        painter.setPen(QColor(tones["ink"]))
        main_h = QFontMetrics(opt.font).boundingRect(QRect(0, 0, rect.width(), 1000), flags, main).height()
        painter.drawText(QRect(rect.left(), rect.top(), rect.width(), main_h + 2), flags, main)
        if sub:
            sub_font = self._sub_font(opt.font)
            painter.setFont(sub_font)
            painter.setPen(QColor(tones["muted"]))
            y = rect.top() + main_h + self.GAP
            painter.drawText(QRect(rect.left(), y, rect.width(), max(1, rect.bottom() - y + 2)), flags, sub)
        painter.restore()


def _fold_icon(dark, up):
    """La flecha ▾ (▴ con up) de las listas como icono de 20x12 con 8 px vacíos a la izquierda: el hueco con el
    texto del botón, que Qt deja en 4 px y la pegaba."""
    pixmap = QPixmap(40, 24)  # al doble, como el PNG: nítida con zoom
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.drawPixmap(16, 0, QPixmap(theme.chevron(theme.colors(dark)["muted"], up=up)))
    painter.end()
    pixmap.setDevicePixelRatio(2)
    return QIcon(pixmap)


class App:
    def __init__(self, root):
        self.root, self.book, self.pdf = root, None, None
        self.events = multiprocessing.Queue()  # el proceso de trabajo envía aquí progreso y resultado
        self.done = None                       # qué hacer con el resultado del trabajo en curso
        self.latest = None                     # último progreso (hecho, total) pendiente de pintar
        self.partial = None                    # archivos a medio escribir del trabajo en curso (ver run)
        self.args_file = ""                    # datos del trabajo en curso, para el proceso (ver run)
        self.reports = {}                      # informes de calidad ya calculados (ver quality_report)
        self.editor_save = None                # guarda y cierra el cuadro de edición abierto
        self.view = None                       # última posición del scroll de la lista
        self.pdf_doc = None                    # PDF abierto para la vista previa
        self.preview_path = os.path.join(tempfile.gettempdir(), f"lnepub-vista-{os.getpid()}.epub")
        _sweep_temp()
        # Lo que se escribió en preview_path y ese EPUB ya maquetado ((ancho, alto), documento, páginas): un
        # cambio pedía la vista previa hasta 4 veces y maquetarla cada vez paraba la ventana medio segundo
        self.preview_key, self.preview_doc = None, None
        self.preview_faithful = False  # la vista previa del EPUB es una copia fiel (book.origin): sin portada de la app
        self.pdf_page = 0                      # página del PDF que muestra la vista previa (desde 0)
        self.highlight = None                  # (página, rectángulo) del título seleccionado
        self.epub_page, self.epub_pages = 0, 0  # página mostrada y total de la sección en el EPUB
        self.epub_cut = False                  # la sección seleccionada está en "Quitar"
        self.epub_message = ""                 # aviso de la vista previa del EPUB si la sección no va
        self.thumbs = {}                       # miniaturas dibujadas: página -> tamaño
        self.thumb_job = 0                     # tanda de miniaturas en curso (para cancelarla)
        self.wide = set()                      # filas de ilustraciones dobles (apaisadas)
        self.history = []                      # para deshacer: [(fila, tipo, título) de antes] o copia antes de editar texto
        self.busy = ""                         # qué dice la barra de estado mientras avanza el trabajo
        self.edits, self.analyzed = [], 0      # textos editados [(inicio, fin, texto)] y bloques del análisis
        self.find_target = None                # (página, texto) que la vista previa debe mostrar tras buscar
        self.next_page = 0                     # página de la sección del EPUB al seleccionarla (◀ desde la siguiente: la última)
        self.settings = {}                     # preferencias guardadas (SETTINGS)
        self.last_problems = None              # avisos del último EPUB generado (para el panel de serie)
        self.drag_source = None                # fila que se arrastra para moverla
        self.text_editor = None                # editor de texto abierto (TextEditor), si lo hay
        self.result_window = None              # diálogo del último EPUB generado
        self.matches = []                      # resultados de la búsqueda: (bloque, página, texto)
        self.dark = False                      # tema oscuro activo
        self.proc = None
        self.standby = None                    # proceso de trabajo ya arrancado para el siguiente (warm_worker)
        self.book_lock = self.lock_key = None  # candado del libro abierto (ver lock_book)
        self.closed = False                    # ventana cerrada: lo diferido (miniaturas, repintar) ya no se hace
        self._description = ""                 # sinopsis (propiedad description)
        self.replacements = []                 # [[buscar, reemplazo]]; se editan en su propio cuadro
        self.words = []                        # diccionario de la serie: palabras que la ortografía da por buenas
        self.glossary = []                     # glosario de la serie: los nombres como deben ir
        self.tr_glossary = []                  # glosario de traducción de la serie: [[original, traducción]]
        self.tr_notes = ""                     # personajes y estilo para la IA que traduce, de la serie
        self.comments = []                     # comentarios del revisor: {"text", "page", "note"}; no van al EPUB
        self.editor_at = None                  # bloque del cursor al cerrar el editor: «Lo dejaste en…»
        # _history_key de un capítulo aceptado en el editor -> [el de antes, para su deshacer; el del principio, para
        # «Ver todos los cambios»], como _history_delta. Va en la revisión: sigue al cerrar la aplicación
        self.editor_history = {}
        self.work = {}                         # trabajo en el editor por día: {"AAAA-MM-DD": {"minutes", …}}
        self.alts = {}                         # descripciones de ilustraciones: {convert.image_key: texto}
        # Proceso de las miniaturas de recientes y archivos ya probados (self.thumbs es la tira de páginas)
        self.recent_thumbs, self.thumbs_tried = None, set()
        self.ignored = []                      # avisos del informe que no se muestran (_issue_key)
        self.unknown = set()                   # palabras desconocidas de la última revisión ortográfica
        self.spell_server = None               # proceso de ortografía del editor (spell_process)
        self.lt_server = None                  # LanguageTool local: (proceso, dirección, registro), uno por sesión
        self.grammar_memo = (None, [])         # (lo que mira grammar_issues, sus avisos)
        # ("page", n), ("file", ruta), ("image", k), ("text", "") o None: la que eligió el análisis
        self.cover_choice = None
        self.device_var, self.dark_var = qtk.Var('E-reader 6"'), qtk.Var(False)
        self.theme_var = qtk.Var("Sistema")
        self.title_var, self.author_var, self.series_var, self.volume_var = (qtk.Var() for _ in range(4))
        self.publisher_var, self.translator_var = qtk.Var(), qtk.Var()
        # Datos de la página de créditos y del catálogo: en el panel «Editar datos»
        self.illustrator_var, self.proofreader_var, self.editor_var = qtk.Var(), qtk.Var(), qtk.Var()
        self.original_title_var, self.subjects_var, self.date_var = qtk.Var(), qtk.Var(), qtk.Var()
        for name, _ in MORE_FIELDS:  # «Más datos…»
            setattr(self, f"{name}_var", qtk.Var())
        self.title_image_var = qtk.Var("")  # image_key de la ilustración de la página de título ("" sin ilustración)
        self.synopsis_var, self.endnotes_var = qtk.Var(True), qtk.Var(False)  # página «Sinopsis»; notas al final
        self.note_style_var = qtk.Var("1")  # cómo se ve la llamada de nota (convert.NOTE_STYLES)
        self.heading_font_var = qtk.Var("La del texto")  # convert.HEADING_FONT_CHOICES o «Archivo propio»
        self.heading_font_file_var = qtk.Var("")  # ruta de la fuente propia de títulos
        self.box_style_var = qtk.Var("Sencillo")  # aspecto de los recuadros (convert.BOX_STYLES)
        self.logo_var = qtk.Var("")  # imagen del logo del grupo, en su propia página
        self.lang_var = qtk.Var("es")
        self.autocase_var = qtk.Var(False)
        self.profile_var = qtk.Var("Personalizado")  # fija gris, tamaño de imagen, EPUB 2 y KEPUB
        self.separator_var = qtk.Var("Según el estilo")  # cómo se ven los separadores de escena
        self.separator_icon_var = qtk.Var("")  # SVG del «Icono propio» (convert.trace_svg de la imagen elegida)
        self.separator_before = "Según el estilo"  # al cancelar «Icono propio» sin icono, se vuelve a este
        self.style_var = qtk.Var("Clásico")  # aspecto del EPUB: letra, párrafos e inicio de capítulo
        self.font_var = qtk.Var("Del lector")  # tipografía incrustada (convert.FONTS) o nombre de la propia
        self.font_file_var = qtk.Var("")  # ruta de la fuente propia
        self.typography_var = qtk.Var(True)  # comillas «», puntos suspensivos, raya, espacios
        self.gray_var = qtk.Var(False)  # para e-readers de tinta: pesa menos y se ve igual
        self.shrink_var = qtk.Var(True)  # las imágenes son casi todo el peso del EPUB
        self.shrink_size_var = qtk.Var(convert.SHRINK)  # lado mayor de las imágenes reducidas
        self.trim_var, self.credits_var, self.reading_var = qtk.Var(False), qtk.Var(False), qtk.Var(False)
        self.horizontal_var = qtk.Var(True)  # un EPUB japonés en vertical sale de izquierda a derecha
        self.epub2_var, self.kepub_var = qtk.Var(False), qtk.Var(False)
        self.contents_var = qtk.Var(True)  # página «Contenido» tras la portada, con capítulos y subtítulos
        self.contents_var.listeners.append(lambda: self.book is not None and self.contents_row())  # su fila
        self.echoes_var = qtk.Var(False)  # ecos en el informe: muchos avisos de estilo, solo si se piden
        self.hyphenate_var = qtk.Var(False)  # guiones blandos: el Kindle apenas parte palabras en español
        self.whole_words_var = qtk.Var(False)  # PDF maquetado sin palabras partidas al final de línea
        self.pdf_size_var = qtk.Var("A5")  # tamaño de PDF que sale primero en «PDF ▾»

        root.setWindowTitle(APP_NAME)
        root.on_close, root.on_drop = self.close, self.open_path
        if ICON.exists():
            root.setWindowIcon(QIcon(str(ICON)))
        # A la medida de la pantalla libre: en 1366×768 con la barra de tareas, «Generar EPUB» debe verse
        area = root.screen().availableGeometry()
        # (setGeometry no cuenta la barra de título: unos 32 px encima y 8 de borde debajo)
        width, height = min(1300, area.width() - 20), min(760, area.height() - 48)
        root.setGeometry(area.x() + 10, area.y() + 34, width, height)  # el tamaño al restaurarla
        root.setWindowState(Qt.WindowState.WindowMaximized)  # se abre ocupando la pantalla
        sys.excepthook = self.on_error  # un fallo en un botón o atajo se apunta y se avisa

        central = QWidget()
        root.setCentralWidget(central)
        outer = QVBoxLayout(central)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        # Barra superior
        top = QFrame(objectName="topBar")
        self.open_btn = _button("Abrir PDF o EPUB…", self.open_pdf)
        self.open_btn.setToolTip("Abrir un PDF o EPUB (Ctrl+O)")
        self.batch_btn = _button("Convertir carpeta…", self.convert_folder)
        self.recent_menu = QMenu(root)
        tools = QMenu(root)
        # Las que trabajan sobre el libro abierto: ocultas sin libro (update_chrome), no un aviso al pulsarlas
        self.book_actions = [tools.addAction(text, action) for text, action in (
            ("Ir al capítulo…\tCtrl+G", self.goto_chapter), ("Informe de calidad…", self.quality),
            ("Ortografía…", self.spelling),
            ("Reemplazos…", self.edit_replacements), ("Glosario…", self.edit_glossary),
            ("Página de personajes…", self.character_page), ("Ilustraciones…", self.images_dialog),
            ("Traducir…", self.translate_book),
            ("Versiones…", self.versions))]
        self.book_actions.append(tools.addSeparator())
        tools.addAction("Panel de serie…", self.series_panel)
        tools.addAction("Volumen recopilatorio…", self.omnibus)
        tools.addAction("Vigilar una carpeta…", self.watch_folder)
        tools.addSeparator()
        tools.addAction("Paleta de comandos…\tCtrl+Mayús+P", self.open_palette)
        self.options_action = tools.addAction("Opciones…\tCtrl+,", lambda: self.open_options())
        tools.addAction("Atajos de teclado…\tF1", self.show_shortcuts)
        tools.addAction("Registro de la aplicación", self.open_log)
        tools.addAction("Buscar actualizaciones…", self.check_updates)
        tools.addSeparator()
        support = tools.addMenu("Apoyar el proyecto")
        for text, url in DONATE:
            support.addAction(text, lambda url=url: webbrowser.open(url))
        self.recent_btn = _menu_button("Recientes", self.recent_menu)
        self.tools_btn = _menu_button("Herramientas", tools)
        self.find_btn = _button("Buscar", self.find)
        self.find_btn.setToolTip("Buscar y reemplazar en el libro (Ctrl+F)")
        top.setLayout(_row(self.open_btn, self.batch_btn, self.recent_btn, self.tools_btn,
                           1, self.find_btn, margins=(10, 8, 10, 8)))  # «Opciones…», solo en Herramientas
        outer.addWidget(top)
        QShortcut(QKeySequence("Ctrl+O"), root, self.open_pdf)
        QShortcut(QKeySequence("Ctrl+F"), root, self.find)
        QShortcut(QKeySequence("Ctrl+G"), root, self.goto_chapter)
        QShortcut(QKeySequence("Ctrl+Shift+P"), root, self.open_palette)
        QShortcut(QKeySequence("Ctrl+,"), root, lambda: self.open_options())
        QShortcut(QKeySequence("F1"), root, self.show_shortcuts)
        # En toda la ventana: tras «Editar texto…» o «Todos» el foco se queda en el botón, no en la lista.
        # Un campo de texto con el foco se queda Ctrl+Z para deshacer lo escrito en él.
        QShortcut(QKeySequence("Ctrl+Z"), root, self.undo)

        self.stack = QStackedWidget()
        outer.addWidget(self.stack, 1)
        self.stack.addWidget(self.empty_page())
        page = QWidget()
        self.stack.addWidget(page)
        body = QVBoxLayout(page)
        body.setContentsMargins(10, 8, 10, 8)  # abajo también: la lista y la tira de páginas tocaban el borde
        body.setSpacing(8)

        # Tarjeta del libro: lo esencial a la vista; «Editar datos» despliega el resto
        card = QFrame(objectName="card")
        self.cover_thumb = QLabel()
        self.cover_thumb.setFixedSize(40, 56)
        # Recortados con «…»: un título de 2000 letras ensanchaba la ventana a 16 000 px
        self.book_title, self.book_line = StatusLabel(objectName="title"), StatusLabel(objectName="muted")
        for label in (self.book_title, self.book_line):
            label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.data_btn = _button("Editar datos", self.toggle_data)
        # La flecha a la derecha, la misma de «Recientes» y «Herramientas» (el «▾» de texto no se parecía)
        self.data_btn.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.data_btn.setIconSize(QSize(20, 12))  # la flecha mide 12: lo de más es el hueco con el texto (_fold_icon)
        self.data_btn.setStyleSheet("padding-right: 6px;")  # a 9 px del borde, como la de «menu» en el QSS
        text = QVBoxLayout()
        text.setSpacing(2)
        text.addWidget(self.book_title)
        text.addWidget(self.book_line)
        row = _row(self.cover_thumb, text, self.data_btn, margins=(10, 8, 10, 8), spacing=10)
        row.setStretchFactor(text, 1)  # el sitio para el título: con un hueco elástico, el recortado quedaba en 0 px
        card.setLayout(row)
        body.addWidget(card)
        # Con barra de desplazamiento si no cabe: la tarjeta entera subía el alto mínimo de la ventana por encima de la
        # pantalla, y la ventana crecía por debajo de la barra de tareas
        self.data_panel = QScrollArea(objectName="dataScroll")
        self.data_panel.setWidget(self.book_data())
        self.data_panel.setWidgetResizable(True)
        self.data_panel.setFrameShape(QFrame.Shape.NoFrame)
        self.data_panel.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.data_panel.hide()  # va en el sitio de las vistas previas (toggle_data): encima, tapaba la lista
        for var in (self.title_var, self.author_var, self.publisher_var, self.lang_var, self.series_var,
                    self.volume_var):
            var.listeners.append(self.update_header)
        self.lang_timer = None
        self.lang_var.listeners.append(self.lang_changed)
        self.autosave_timer = None
        for var in self.fields().values():  # los datos del libro y sus opciones van en la revisión
            var.listeners.append(self.autosave)

        # Lista a la izquierda, vistas previas a la derecha, con divisor
        split = QSplitter(Qt.Orientation.Horizontal)
        body.addWidget(split, 1)
        left = QWidget()
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        self.find_entry = QLineEdit(placeholderText="Buscar en el libro (Intro)")
        self.find_entry.setClearButtonEnabled(True)
        self.find_count = _label("", "muted")
        self.find_bar = QFrame(objectName="card")
        self.replace_entry = QLineEdit(placeholderText="Reemplazar por")
        self.replace_entry.setClearButtonEnabled(True)
        self.replace_entry.setMinimumWidth(150)  # en ventana pequeña los botones lo dejaban sin sitio para escribir
        # «Cerrar» con palabra: un ✕ al lado del ✕ que vacía el campo no decía cuál cierra la barra
        find_close = _button("Cerrar", self.close_find)
        find_close.setToolTip("Cerrar la búsqueda (Esc)")
        bar = QVBoxLayout(self.find_bar)
        bar.setContentsMargins(6, 4, 6, 4)
        bar.setSpacing(4)
        bar.addLayout(_row(self.find_entry, self.find_count, find_close))
        bar.addLayout(_row(self.replace_entry, _button("Reemplazar", self.replace_found),
                           _button("Reemplazar todo", lambda: self.replace_found(every=True)),
                           _button("Guardar como regla", self.save_rule)))
        self.find_results = QListWidget()
        self.find_results.setMaximumHeight(160)
        self.find_results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.find_results.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.find_hits = _FindHits(self.find_results, lambda: theme.colors(self.dark))
        self.find_results.setItemDelegate(self.find_hits)
        self.find_bar.hide()
        self.find_results.hide()
        column.addWidget(self.find_bar)
        column.addWidget(self.find_results)
        self.tree = qtk.RowList(("inc", "title", "min", "page", "ok"),
                                {"inc": "Tipo", "title": "Título", "min": "Lectura", "page": "Página", "ok": "✓"},
                                {"inc": 112, "min": 64, "page": 60, "ok": 64})  # con el margen de las flechas
        self.tree.setToolTip(SHORTCUTS)
        column.addWidget(self.tree, 1)
        split.addWidget(left)
        self.views = qtk.Box()
        split.addWidget(self.views)
        split.setStretchFactor(0, 2)
        split.setStretchFactor(1, 3)
        split.setSizes([470, 700])
        _lock(split)  # la lista tiene su ancho: no se arrastra el divisor
        self.left_pane = left
        qtk.watch(left, lambda e: e.type() == QEvent.Type.Resize and self.fit_tree_columns() and False)
        views = QVBoxLayout(self.views)
        views.setContentsMargins(6, 0, 0, 0)
        views.setSpacing(6)
        self.tabs = QTabBar()
        for name in ("PDF", "EPUB", "Ambos"):
            self.tabs.addTab(name)
        self.tabs.setCurrentIndex(2)
        self.tabs.currentChanged.connect(lambda _: self.show_panes())
        # otro tamaño de página: el EPUB de la vista previa se rehace con sus ilustraciones a la medida
        device = _combo(self.device_var, list(DEVICES), 10, changed=self.update_preview)
        # «Vistas en oscuro», no «Modo oscuro»: el tema oscuro de la ventana es otra cosa (Opciones → Apariencia)
        dark = qtk.Var.check(self.dark_var, QCheckBox("Vistas en oscuro"))
        dark.setToolTip("Las vistas previas del PDF y del EPUB con fondo oscuro, como el modo noche de los lectores")
        dark.toggled.connect(lambda _: self.book and (self.draw_pdf(), self.draw_epub()))  # las dos vistas
        self.dark_var.listeners.append(self.sync_dark_views)  # el panel «Original» del editor sigue este ajuste
        self.views_head = QWidget()  # se oculta con «Editar datos», que ocupa el sitio de las vistas
        self.views_head.setLayout(_row(self.tabs, 1, device, dark, _button("Editar texto…", self.edit_text),
                                       margins=(0, 0, 0, 0)))
        views.addWidget(self.views_head)
        self.pages = qtk.Box()
        panes = QHBoxLayout(self.pages)
        panes.setContentsMargins(0, 0, 0, 0)
        panes.setSpacing(theme.SPACE["pad"])
        self.pdf_pane, self.pdf_caption, self.pdf_view = self.preview_pane("PDF", self.pdf_step)
        self.epub_pane, self.epub_caption, self.epub_view = self.preview_pane("EPUB", self.epub_step)
        from lnc.editor import webview  # aquí y no arriba: los procesos de trabajo no cargan Chromium
        if webview.available():
            # Oculta y vacía: con ella, la ventana nace preparada para Chromium y Chromium ya está en marcha. Sin
            # ella, abrir «Editar texto…» la volvía a crear y parecía que se cerraba y se abría otra aplicación
            self.chromium = webview.EpubView()
            self.chromium.hide()
            self.epub_pane.layout().addWidget(self.chromium)
        panes.addWidget(self.pdf_pane, 1)
        panes.addWidget(self.epub_pane, 1)
        views.addWidget(self.pages, 1)
        self.strip = qtk.Strip(THUMB_HEIGHT)
        self.strip.clicked.connect(self.jump)
        views.addWidget(self.strip)
        views.addWidget(self.data_panel, 1)
        # Mientras se analiza, lista, hojas y tira muestran su esqueleto: se ve que algo está cargando
        self.loading = False
        self.shimmers = (qtk.Shimmer(self.tree.viewport(), _skeleton_rows(self.tree)),
                         qtk.Shimmer(self.pdf_view, _skeleton_page(self.pdf_view)),
                         qtk.Shimmer(self.epub_view, _skeleton_page(self.epub_view)),
                         qtk.Shimmer(self.strip.viewport(), _skeleton_strip))

        # Barra inferior: opciones del EPUB, estado, avisos y la acción principal
        bottom = QFrame(objectName="bottomBar")
        rows = QVBoxLayout(bottom)
        rows.setContentsMargins(10, 6, 10, 6)
        rows.setSpacing(4)
        self.quality_btn = _button("Calidad…", self.quality)
        self.quality_btn.setEnabled(False)
        self.gen_btn = _button("Generar EPUB…", self.generate, "primary")
        self.pdf_menu = QMenu(root)
        self.pdf_menu.aboutToShow.connect(self.fill_pdf_menu)  # el tamaño preferido puede cambiar en Opciones
        self.fill_pdf_menu()
        self.pdf_btn = _menu_button("PDF", self.pdf_menu)
        self.pdf_btn.setToolTip("El libro maquetado en PDF, con las mismas opciones que el EPUB")
        self.gen_btn.setEnabled(False)
        self.pdf_btn.setEnabled(False)
        self.options_row = QWidget()  # perfil, aspecto y «Generar»: solo con un libro abierto (update_chrome)
        rows.addWidget(self.options_row)
        # Aquí lo que se cambia mirando la vista previa: el lector de destino y el aspecto. El resto, en
        # Herramientas → Opciones
        self.font_last = "Del lector"  # a la que se vuelve si «Otra…» no elige archivo
        self.font_box = _combo(self.font_var, FONT_CHOICES, 8, changed=self.font_changed)
        # «Original» solo con un EPUB de entrada (show_book la pone o la quita): su CSS, sin tocar
        self.style_box = _combo(self.style_var, list(convert.STYLES), 10, changed=self.update_preview)
        self.style_box.setToolTip("«Original»: el aspecto del EPUB abierto, con su CSS y sus fuentes")
        # «Otro…»: el texto que se escriba es el separador, tal cual
        self.separator_box = _combo(self.separator_var, convert.SEPARATOR_CHOICES, 12, changed=self.separator_changed,
                                    other=lambda now: _ask_line(root, "Separador", "Separador de escena (se pone tal "
                                                                "cual entre las escenas):", now))
        self.separator_box.setToolTip("Elige uno, u «Otro…» para escribir el tuyo. «Icono propio»: una imagen tuya "
                                      "(PNG o JPG) hecha icono del color del texto")
        index = qtk.Var.check(self.contents_var, QCheckBox("Índice"))
        index.setToolTip("Página «Contenido» tras la portada, con los capítulos y sus subtítulos")
        self.options_row.setLayout(_row(_label("Perfil:"), _combo(self.profile_var, list(PROFILES), 15,
                                                                 changed=self.apply_profile),
                            _label("Estilo:"), self.style_box,
                            _label("Separador:"), self.separator_box,
                            _label("Letra:"), self.font_box, index, 1, self.pdf_btn, self.gen_btn))
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedWidth(160)
        self.status = StatusLabel(objectName="muted")
        # Un estado largo se recorta en vez de ensanchar la ventana más allá de la pantalla
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.cancel_btn = _button("Cancelar", self.cancel_work)  # solo con un trabajo en curso (update_chrome)
        self.cancel_btn.setToolTip("Detiene el trabajo en curso; lo que estaba a medio escribir se borra")
        status_row = _row(self.progress, self.cancel_btn, self.status, self.quality_btn)
        status_row.setStretchFactor(self.status, 1)  # con un hueco elástico al lado, Ignored se quedaba en 0 px
        rows.addLayout(status_row)
        outer.addWidget(bottom)
        self.bottom = bottom

        self.tree.pressed.connect(self.on_click)
        self.tree.double_clicked.connect(self.on_double_click)
        self.tree.released.connect(self.on_drop)
        self.tree.selected.connect(self.update_preview)
        self.tree.verticalScrollBar().valueChanged.connect(lambda _: self.on_scroll())
        for key, kind in KEYS.items():
            self.tree.bind_key(getattr(Qt.Key, f"Key_{key.upper()}"), lambda kind=kind: self.shortcut(kind))
        self.tree.bind_key(Qt.Key.Key_F2, lambda: self.tree.selection() and self.edit_title(self.tree.selection()[0]))
        self.tree.bind_key(Qt.Key.Key_Up, lambda: self.move_selected(-1), Qt.KeyboardModifier.AltModifier)
        self.tree.bind_key(Qt.Key.Key_Down, lambda: self.move_selected(1), Qt.KeyboardModifier.AltModifier)
        self.tree.bind_key(Qt.Key.Key_E, self.edit_text)
        self.tree.bind_key(Qt.Key.Key_R, self.toggle_reviewed)
        self.find_entry.returnPressed.connect(self.search_book)
        self.find_results.currentRowChanged.connect(self.pick_found)
        QShortcut(QKeySequence("Escape"), self.find_bar, self.close_find,
                  context=Qt.ShortcutContext.WidgetWithChildrenShortcut)
        base = self.tree.font()
        self.fonts = {name: QFont(base) for name in KIND_COLOR}
        self.fonts["dropped"].setItalic(True)
        self.fonts["chapter"].setBold(True)
        self.fonts["subtitle"].setItalic(True)
        self.fonts["cut"].setStrikeOut(True)
        self.fonts["separator"].setItalic(True)
        # Marcos de tamaño fijo: solo cambian si cambia el sitio de las vistas previas, no con cada página
        self.idle_text, self.views_size = "Abre un PDF para ver la vista previa", None
        self.pages.resized.connect(self.on_resize)
        # Valores de fábrica: lo que no esté en «Libros nuevos» (o esté mal escrito) sale de aquí
        self.factory = {key: var.get() for key, var in self.fields().items() if key in options.BOOK_KEYS}
        self.load_settings()
        self.update_chrome()
        self.apply_theme()
        theme.follow(qtk.app(), self.apply_theme)
        self.poller = QTimer()
        self.poller.timeout.connect(self.poll)
        self.poller.start(100)
        qtk.after(2000, self.warm_worker)  # tras abrirse la ventana: arrancarlo no le quita el sitio
        # Carpeta vigilada de la sesión anterior: lo llegado con la ventana cerrada también se convierte
        self.watch, self.watch_sizes, self.watch_skip = "", {}, set()
        watch = self.settings.get("watch")
        if isinstance(watch, str) and watch and Path(watch).is_dir():  # Path("") sería la carpeta actual
            self.watch = watch
        self.watcher = QTimer()
        self.watcher.timeout.connect(self.poll_watch)
        self.watcher.start(WATCH_MS)

    @property
    def description(self):
        return self._description

    @description.setter
    def description(self, text):
        self._description = text
        if self.synopsis.toPlainText() != text:
            self.synopsis.blockSignals(True)
            self.synopsis.setPlainText(text)
            self.synopsis.blockSignals(False)

    def empty_page(self):
        """Sin PDF abierto: dónde soltarlo, el botón para abrirlo y los recientes con su estado."""
        page = QWidget()
        drop = QFrame(objectName="drop")
        inner = QVBoxLayout(drop)
        inner.setSpacing(theme.SPACE["pad"])
        inner.addStretch(1)
        icon = _label(theme.ICONS["doc"])
        icon.setStyleSheet("font-size: 40pt;")
        link_btn = _button("¿Muchos tomos? Convertir una carpeta entera", self.convert_folder, "link")
        link_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        open_btn = _button("Abrir PDF o EPUB…", self.open_pdf, "primary")
        open_btn.setToolTip("Abrir un PDF o EPUB (Ctrl+O)")
        # Separador con líneas finas a ambos lados de «o» para que no parezca una letra suelta
        or_row = QWidget()
        or_row.setFixedWidth(max(open_btn.sizeHint().width() * 2, 240))
        or_lines = []
        for _ in range(2):
            line = QFrame(objectName="sep")
            line.setFrameShape(QFrame.Shape.HLine)
            line.setFrameShadow(QFrame.Shadow.Plain)
            line.setFixedHeight(1)
            or_lines.append(line)
        or_layout = _row(or_lines[0], _label("o", "muted"), or_lines[1], spacing=theme.SPACE["pad"])
        or_layout.setStretch(0, 1)
        or_layout.setStretch(2, 1)
        or_row.setLayout(or_layout)
        inner.addWidget(icon, 0, Qt.AlignmentFlag.AlignHCenter)
        inner.addSpacing(theme.SPACE["tight"])
        inner.addWidget(_label("Suelta aquí un PDF o EPUB de novela ligera", "big"), 0, Qt.AlignmentFlag.AlignHCenter)
        inner.addWidget(or_row, 0, Qt.AlignmentFlag.AlignHCenter)
        inner.addWidget(open_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        inner.addSpacing(theme.SPACE["pad"])
        inner.addWidget(link_btn, 0, Qt.AlignmentFlag.AlignHCenter)
        inner.addStretch(1)
        recent = QFrame(objectName="card")
        column = QVBoxLayout(recent)
        column.setContentsMargins(theme.SPACE["section"], theme.SPACE["section"],
                                  theme.SPACE["section"], theme.SPACE["section"])
        column.setSpacing(theme.SPACE["pad"])
        column.addWidget(_label("Recientes", "title"))
        self.recent_list = QListWidget()
        self.recent_list.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)  # tarjetas altas
        self.recent_list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.recent_list.itemClicked.connect(lambda item: item.data(Qt.ItemDataRole.UserRole)
                                             and self.open_path(item.data(Qt.ItemDataRole.UserRole)))
        self.recent_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.recent_list.customContextMenuRequested.connect(self.recent_context)
        column.addWidget(self.recent_list, 1)
        # Sin recientes, un aviso en el medio del panel: una línea gris arriba de la lista vacía apenas se veía
        self.recent_empty = QWidget()
        hint = _label("Los PDF y EPUB que abras saldrán aquí con su portada, para volver a ellos con un clic.", "muted")
        hint.setWordWrap(True)
        hint.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        empty_column = QVBoxLayout(self.recent_empty)
        empty_column.addStretch(1)
        empty_column.addWidget(_label("Aún no hay libros recientes", "title"), 0, Qt.AlignmentFlag.AlignHCenter)
        empty_column.addWidget(hint)
        empty_column.addStretch(1)
        column.addWidget(self.recent_empty, 1)
        page.setLayout(_row(drop, recent, margins=(16, 16, 16, 16), spacing=16))
        page.layout().setStretch(0, 3)
        page.layout().setStretch(1, 2)
        return page

    def book_data(self):
        """Panel «Editar datos»: todos los datos del libro, la sinopsis, la portada y AniList."""
        panel = QFrame(objectName="card")
        grid = QGridLayout(panel)
        grid.setContentsMargins(10, 8, 10, 8)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        # Dos campos por fila: el panel ocupa el sitio de las vistas previas, no el ancho entero de la ventana
        fields = ((("Título:", self.title_var), ("Autor:", self.author_var)),
                  (("Serie:", self.series_var), ("Volumen:", self.volume_var)),
                  (("Grupo de traducción:", self.publisher_var), ("Traductor:", self.translator_var)),
                  (("Ilustrador/a:", self.illustrator_var), ("Fecha:", self.date_var)),
                  (("Corrector/a:", self.proofreader_var), ("Editor/a:", self.editor_var)),
                  (("Título original:", self.original_title_var),))
        for r, row in enumerate(fields):
            for c, (label, var) in enumerate(row):
                grid.addWidget(QLabel(label), r, c * 2)
                widget = var.entry(QLineEdit())
                if var is self.date_var:  # «AAAA o AAAA-MM-DD» no cabía en la columna: el resto, en la ayuda
                    widget.setPlaceholderText("AAAA-MM-DD")
                    widget.setToolTip("El año (AAAA) o la fecha entera (AAAA-MM-DD)")
                    widget.setMinimumWidth(widget.fontMetrics().horizontalAdvance("AAAA-MM-DD") + 24)
                    self.date_btn = _button("Elegir…", self.pick_date)
                    self.date_btn.setToolTip("Elegir la fecha en un calendario")
                    self.date_popup = None
                    date_row = _row(widget, self.date_btn, spacing=theme.SPACE["tight"])
                    date_row.setStretch(0, 1)
                    grid.addLayout(date_row, r, c * 2 + 1)
                    continue
                align = Qt.AlignmentFlag(0)
                if var is self.volume_var:  # un número: tan ancho como el título era otra pista falsa
                    widget.setMaximumWidth(widget.fontMetrics().horizontalAdvance("0000") + 24)
                    align = Qt.AlignmentFlag.AlignLeft
                # Título original ocupa el resto de su fila: la rejilla queda sin agujero
                grid.addWidget(widget, r, c * 2 + 1, 1, 3 if var is self.original_title_var else 1, align)
        grid.addWidget(QLabel("Géneros:"), 6, 0)
        subjects = self.subjects_var.entry(QLineEdit(placeholderText="separados por comas"))
        grid.addWidget(subjects, 6, 1, 1, 3)
        grid.addWidget(QLabel("Sinopsis:"), 7, 0, Qt.AlignmentFlag.AlignTop)
        self.synopsis = QPlainTextEdit()
        self.synopsis.setMinimumHeight(62)  # crece con el sitio que dejan las vistas previas
        self.synopsis.textChanged.connect(lambda: setattr(self, "_description", self.synopsis.toPlainText().strip()))
        grid.addWidget(self.synopsis, 7, 1, 1, 3)
        grid.setRowStretch(7, 1)
        titles = QMenu(self.root)
        titles.addAction("Mayúsculas al estilo español", self.fix_case)
        titles.addAction("Numeración uniforme (Capítulo 1, 2…)", self.fix_numbers)
        titles.addAction("Apartados sin nombre (Parte 1…) como separador", self.parts_as_breaks)
        self.cover_label = _label("", "muted")
        self.titles_btn = _menu_button("Títulos", titles)
        # Reemplazos y Glosario son herramientas del libro, no metadatos: viven en el menú Herramientas
        grid.addLayout(_row(_button("Portada…", self.choose_cover), self.titles_btn,
                            _button("Más datos…", self.edit_more_data), 1), 8, 0, 1, 4)
        grid.addLayout(_row(self.cover_label, 1, _button("Buscar en internet (AniList)…", self.search_online)),
                       9, 0, 1, 4)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        return panel

    def pick_date(self):
        """Abre un calendario junto al campo «Fecha» para elegir AAAA-MM-DD sin impedir escribir solo el año."""
        if self.date_popup is not None and shiboken6.isValid(self.date_popup[0]):
            self.date_popup[0].deleteLater()
        pop = QFrame(self.root, Qt.WindowType.Popup)
        pop.setObjectName("card")
        column = QVBoxLayout(pop)
        m = theme.SPACE["pad"]
        column.setContentsMargins(m, m, m, m)
        cal = QCalendarWidget(pop)
        cal.setLocale(QLocale(QLocale.Language.Spanish, QLocale.Country.Spain))
        cal.setVerticalHeaderFormat(QCalendarWidget.VerticalHeaderFormat.NoVerticalHeader)
        # Los fines de semana por defecto salen en rojo puro (ilegible en oscuro): usar colores del tema
        colors = theme.colors(self.dark)
        weekend = QTextCharFormat()
        weekend.setForeground(QColor(colors["muted"]))
        cal.setWeekdayTextFormat(Qt.DayOfWeek.Saturday, weekend)
        cal.setWeekdayTextFormat(Qt.DayOfWeek.Sunday, weekend)
        header = QTextCharFormat()
        header.setBackground(QColor(colors["card"]))
        header.setForeground(QColor(colors["muted"]))
        cal.setHeaderTextFormat(header)
        parsed = QDate.fromString(self.date_var.get().strip(), "yyyy-MM-dd")
        if parsed.isValid():
            cal.setSelectedDate(parsed)

        def choose(date):
            self.date_var.set(date.toString("yyyy-MM-dd"))
            pop.close()

        cal.clicked.connect(choose)
        cal.activated.connect(choose)
        column.addWidget(cal)
        pop.adjustSize()
        corner = self.date_btn.mapToGlobal(self.date_btn.rect().bottomRight())
        area = self.date_btn.screen().availableGeometry()
        x = max(area.left(), min(corner.x() - pop.width(), area.right() - pop.width()))
        y = corner.y() + 2
        if y + pop.height() > area.bottom():
            y = max(area.top(), self.date_btn.mapToGlobal(self.date_btn.rect().topLeft()).y() - pop.height() - 2)
        pop.move(x, y)
        pop.show()
        cal.setFocus()
        self.date_popup = pop, cal
        return pop, cal

    def toggle_data(self):
        """Los datos del libro en el sitio de las vistas previas, con la lista entera a la vista: encima de todo
        (antes) dejaban la lista y las vistas en unas pocas filas. «Ocultar datos» vuelve a las vistas."""
        shown = self.data_panel.isHidden()
        for widget in (self.views_head, self.pages, self.strip):
            widget.setVisible(not shown)
        self.data_panel.setVisible(shown)
        self.data_btn.setText("Ocultar datos" if shown else "Editar datos")
        self.data_btn.setIcon(_fold_icon(self.dark, shown))
        self.views_size = None
        qtk.after(0, self.redraw)

    def fit_tree_columns(self):
        """En ventanas estrechas oculta «Lectura» para que los títulos de capítulos sigan leyéndose."""
        narrow = self.left_pane.width() > 0 and self.left_pane.width() < 420
        if self.tree.isColumnHidden(2) != narrow:
            self.tree.setColumnHidden(2, narrow)

    def update_header(self):
        """Tarjeta del libro: título, y autor · grupo · serie y tomo · idioma."""
        title = self.title_var.get().strip() or (self.pdf.stem if self.pdf else "")
        self.book_title.setText(title)
        self.root.setWindowTitle(f"{self.pdf.name} — {APP_NAME}" if self.pdf else APP_NAME)
        series = self.series_var.get().strip()
        if series and self.volume_var.get().strip():
            series += f" · vol. {self.volume_var.get().strip()}"
        lang = self.lang_var.get().strip()
        parts = [self.author_var.get().strip(), self.publisher_var.get().strip(), series,
                 translate.LANGS.get(lang, lang)]  # «Español», no «es»
        self.book_line.setText(" · ".join(p for p in parts if p))

    def update_cover(self):
        image = QImage.fromData(self.book.cover) if self.book and self.book.cover else QImage()
        if image.isNull():
            self.cover_thumb.clear()
            return
        self.cover_thumb.setPixmap(QPixmap.fromImage(image).scaled(40, 56, Qt.AspectRatioMode.KeepAspectRatio,
                                                                   Qt.TransformationMode.SmoothTransformation))

    def apply_theme(self):
        """Pone el tema elegido y vuelve a pintar lo que tiene colores propios (lista, vistas previas y diálogos)."""
        self.dark = theme.apply(qtk.app(), self.theme_var.get(), self.settings.get("accent", "Azul"),
                                theme.UI_SIZES.get(self.settings.get("ui_font"), 9))
        colors = theme.kind_colors(self.dark)
        for tag in KIND_TAG.values():
            self.tree.tag_configure(tag, font=self.fonts[tag], foreground=colors[tag])
        self.update_quality()
        self.redraw()
        self.find_results.viewport().update()
        if self.text_editor:
            self.text_editor.recolor(self.dark)
        for name in ("quality_window", "spelling_window", "translate_window", "versions_window"):
            win = getattr(self, name, None)
            if win and shiboken6.isValid(win) and hasattr(win, "recolor"):
                win.recolor(self.dark)
        pal = getattr(self.root, "_palette_window", None)
        if pal and shiboken6.isValid(pal) and hasattr(pal, "recolor"):
            pal.recolor(self.dark)
        if self.book is None:  # las tarjetas de recientes llevan colores del tema
            self.fill_recent()
        self.data_btn.setIcon(_fold_icon(self.dark, not self.data_panel.isHidden()))
        # QToolButton#menu en Fusion es ~1-3 px distinto a QPushButton: igualarlo al alto de los botones vecinos
        bar_h = max(self.open_btn.sizeHint().height(), self.batch_btn.sizeHint().height())
        if bar_h > 0:
            for btn in (self.recent_btn, self.tools_btn, self.titles_btn):
                btn.setFixedHeight(bar_h)
        gen_h = self.gen_btn.sizeHint().height()
        if gen_h > 0:
            self.pdf_btn.setFixedHeight(gen_h)

    def sync_dark_views(self):
        """Sincroniza el panel «Original» del editor abierto con la casilla «Vistas en oscuro» de la ventana."""
        if self.text_editor:
            self.text_editor.sync_side_dark(self.dark_var.get())

    def show_panes(self):
        mode = self.tabs.currentIndex()  # 0 PDF, 1 EPUB, 2 los dos
        self.pdf_pane.setVisible(mode != 1)
        self.epub_pane.setVisible(mode != 0)
        self.views_size = None
        self.redraw()

    def run(self, work, args, done, report=False, busy="Analizando…", partial=()):
        """Ejecuta work(*args) en otro proceso y llama a done(resultado) en la ventana.
        Con report=True, work recibe progress=... y la barra avanza junto al texto busy. partial: archivos a medio
        escribir que se borran si el trabajo se cancela o se cierra la ventana. False si ya había un trabajo en
        curso (su resultado llegaría a este done) o si no se pudo empezar."""
        if self.done:
            self.status.setText("Espera a que termine el trabajo en curso")  # el menú no se desactiva como los botones
            return False
        self.open_btn.setEnabled(False)
        self.batch_btn.setEnabled(False)
        self.gen_btn.setEnabled(False)
        self.pdf_btn.setEnabled(False)
        self.done, self.busy, self.partial = done, busy, list(partial)
        self.progress.setRange(0, 0)  # barra animada mientras arranca el proceso o en tareas sin porcentaje
        self.update_chrome()  # sin libro, la barra de abajo aparece para el progreso
        # Los datos van en un archivo: por la tubería del proceso nuevo, la ventana esperaba a que arrancara
        # para leerlos (unos 3 s con un libro con ilustraciones). Así start() vuelve enseguida.
        try:
            fd, self.args_file = tempfile.mkstemp(prefix="lnepub-trabajo-", suffix=".pickle")
            with os.fdopen(fd, "wb") as f:
                pickle.dump(args, f, protocol=pickle.HIGHEST_PROTOCOL)
            standby, self.standby = self.standby, None
            if standby and standby[0].is_alive():  # el preparado: ya importado, empieza enseguida
                self.proc, self.events, jobs = standby
                jobs.put((work, self.args_file, report))
            else:
                self.proc = multiprocessing.Process(target=_worker, args=(self.events, work, self.args_file, report),
                                                    daemon=True)
                self.proc.start()
            self.work_log = (getattr(work, "__name__", str(work)), time.perf_counter())
            LOG.info("Trabajo %s: empieza (proceso %s) · %s", self.work_log[0], self.proc.pid, busy)
        except Exception as e:  # disco lleno, sin permisos en %TEMP%: sin esto la ventana se quedaba ocupada
            sidefiles.log_error(traceback.format_exc())
            self.proc = None
            self.finish(("error", f"No se pudo empezar el trabajo: {e or type(e).__name__}"))
            return False
        return True

    def warm_worker(self):
        """Deja un proceso de trabajo arrancado y esperando (_standby), para que el siguiente trabajo no espere a que
        arranque. Uno solo, y no mientras trabaja otro (le quitaría CPU)."""
        if not STANDBY or self.closed or self.done or (self.standby and self.standby[0].is_alive()):
            return
        self.standby = _start_standby()

    def stop_work(self):
        """Detiene el proceso de trabajo y borra lo que dejó a medias: el EPUB o PDF y el archivo de sus datos."""
        if self.proc is not None and self.proc.is_alive():
            _kill_tree(self.proc.pid)
            self.proc.terminate()
            self.proc.join()
        for path in self.partial or ():
            Path(path).unlink(missing_ok=True)
        if self.args_file:
            with contextlib.suppress(OSError):  # el proceso lo borra al leerlo
                os.remove(self.args_file)

    def cancel_work(self):
        """«Cancelar», junto a la barra de progreso."""
        if not self.done:
            return
        self.stop_work()
        self.events = multiprocessing.Queue()  # la del proceso detenido puede quedar a medias o con su último aviso
        self.finish(("cancel",))

    def update_chrome(self):
        """Sin libro abierto, solo lo que sirve para empezar: Herramientas, Opciones y la pantalla de inicio (Abrir y
        Convertir ya están en el centro). Las opciones del EPUB, Generar, Calidad, Buscar y Recientes llegan con el
        libro; la barra de progreso y Cancelar solo salen mientras hay un trabajo en curso."""
        has, busy = self.book is not None, self.done is not None
        self.root.setProperty("has_book", has)
        for widget in (self.open_btn, self.batch_btn, self.options_row, self.quality_btn, self.recent_btn, self.find_btn):
            widget.setVisible(has)
        # «Opciones…» siempre en el mismo sitio, con libro o sin él: desaparecía al abrir uno y en su sitio salía «Buscar»
        self.bottom.setVisible(has or busy)
        self.progress.setVisible(busy)
        self.cancel_btn.setVisible(busy)
        loading = not has and busy and self.stack.currentIndex() == 1  # analizando un libro
        if loading != self.loading:
            self.loading = loading
            self.idle_text = "" if loading else "Abre un PDF para ver la vista previa"  # sin aviso bajo las barras
            self.redraw()
            colors = theme.colors(self.dark)
            for shimmer in self.shimmers:
                shimmer.start(colors["line"], colors["shine"]) if loading else shimmer.stop()
        for action in self.book_actions:  # ocultas: en gris, en el tema oscuro parecían activas
            action.setVisible(has)

    def report(self, done, total):
        # Solo se guarda el último valor: pintar cada evento de progreso cuesta llamadas a Tk.
        self.latest = (done, total)

    def poll(self):
        while True:  # el proceso envía 2 eventos por página: la ventana lee mucho más rápido
            try:
                event = self.events.get_nowait()
            except queue.Empty:
                break
            if event[0] == "progress":
                self.report(event[1], event[2])
            elif event[0] == "log":  # detalle del fallo del proceso de trabajo, tras su "error"
                sidefiles.log_error(event[1])
            elif event[0] == "rec":  # una línea de su registro
                registro.replay(event)
            else:
                self.finish(event)
        # Un proceso que muere sin avisar (fallo de MuPDF, falta de memoria) no envía "error".
        # Su último evento ya está en la cola antes de que termine, así que se mira después de vaciarla.
        if self.done and not self.proc.is_alive() and self.events.empty():
            self.finish(("error", f"El proceso de trabajo terminó inesperadamente (código {self.proc.exitcode})."))
        latest, self.latest = self.latest, None
        if latest:
            done, total = latest
            self.progress.setRange(0, total)
            self.progress.setValue(done)
            self.status.setText(f"{self.busy} {done * 100 // total} %")

    def finish(self, event):
        """Cierra el trabajo en curso: desbloquea la ventana y entrega el resultado o el error."""
        done, self.done, self.latest, self.partial = self.done, None, None, None
        qtk.after(1000, self.warm_worker)  # el de este trabajo ya terminó: otro preparado para el siguiente
        name, started = getattr(self, "work_log", ("?", time.perf_counter()))
        ok = event[0] in ("done", "cancel")
        LOG.log(logging.INFO if ok else logging.ERROR, "Trabajo %s: %s en %.1f s%s", name,
                {"done": "hecho", "cancel": "cancelado"}.get(event[0], "error"), time.perf_counter() - started,
                "" if ok else f" · {event[1]}")
        self.update_chrome()
        with contextlib.suppress(OSError):  # el proceso lo borra al leerlo; si murió antes, queda aquí
            os.remove(self.args_file)
        self.open_btn.setEnabled(True)
        self.batch_btn.setEnabled(True)
        if self.book:
            self.gen_btn.setEnabled(True)
            self.pdf_btn.setEnabled(True)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        if event[0] != "done" and not self.book:
            # análisis cancelado o fallido: el libro de antes ya se cerró, se vuelve al inicio (con un error se
            # quedaba la página de un libro vacío y su candado puesto)
            self.pdf = None
            self.lock_book(None)  # otra ventana ya lo puede abrir
            self.stack.setCurrentIndex(0)
            self.update_header()
        if event[0] == "done":
            done(event[1])
        elif event[0] == "cancel":
            self.status.setText("Cancelado")
        else:
            self.status.setText("Error")
            messagebox.showerror("Error", f"{event[1]}\n\nEl detalle queda en {sidefiles.SETTINGS.parent / 'errores.log'}")

    def on_error(self, kind, value, tb):
        """Fallo dentro de la ventana (un botón, un atajo): se apunta en errores.log y se avisa, en vez
        de perderse en una consola que el .exe no tiene."""
        path = sidefiles.log_error("".join(traceback.format_exception(kind, value, tb)), tb)
        messagebox.showerror("Algo falló", f"{value or kind.__name__}\n\nEl detalle queda en:\n{path}")

    def close(self):
        """Al cerrar a mitad de un trabajo, detiene el proceso y borra el EPUB a medio escribir.
        False si se canceló (editor de texto con cambios)."""
        editor = self.text_editor
        if editor:
            editor.sync_web()
        if editor and editor.dirty() and not messagebox.askyesno(
                "Cerrar", "El texto que estás editando tiene cambios sin guardar. ¿Cerrar y descartarlos?",
                parent=editor.win):
            editor.win.raise_()
            return False
        if self.translations_running() and not messagebox.askyesno(
                "Cerrar", "Hay una traducción en curso: si sales ahora se pierde el lote que se está traduciendo (hasta "
                          "30 párrafos; lo anterior ya está guardado). ¿Salir igual?"):
            return False
        if not self.save_review() and not messagebox.askyesno(
                "Cerrar", f"{self.status.text()}.\n\n¿Cerrar igual? Se pierde lo revisado desde la última vez que se "
                          "guardó."):
            return False
        if editor:
            editor.win.done(0)
            self.save_review()  # con dónde quedó el editor (editor_at)
        self.poller.stop()
        self.watcher.stop()
        if self.lang_timer:  # el informe se recalcularía sobre la ventana ya cerrada
            qtk.cancel(self.lang_timer)
        if self.autosave_timer:  # ya se guardó arriba
            qtk.cancel(self.autosave_timer)
        self.save_settings()
        if self.done:
            self.stop_work()
        if self.standby and self.standby[0].is_alive():
            self.standby[0].terminate()
        if self.lt_server and self.lt_server[0].poll() is None:  # Java con ~1 GB: no se queda tras la ventana
            self.lt_server[0].terminate()
        self.thumb_job += 1  # cancela las miniaturas pendientes
        if self.pdf_doc:
            self.pdf_doc.close()
            self.pdf_doc = None
        if self.preview_doc:
            self.preview_doc[1].close()
        Path(self.preview_path).unlink(missing_ok=True)
        self.lock_book(None)
        self.root.on_close, self.closed = None, True
        freezes = getattr(_log_start, "freezes", None)
        LOG.info("Se cierra la ventana · memoria máx. %s MB · %s congelaciones (la peor, %.1f s)",
                 registro.peak_memory_mb(), freezes.count if freezes else 0, freezes.worst if freezes else 0)
        self.root.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)  # libera la ventana y sus diálogos
        self.root.close()
        return True

    def preview_pane(self, name, step):
        """Tarjeta de una vista previa: leyenda, la hoja y los botones ◀ ▶. Devuelve (tarjeta, leyenda, hoja)."""
        pane = QFrame(objectName="card")
        column = QVBoxLayout(pane)
        column.setContentsMargins(theme.SPACE["pad"], theme.SPACE["gap"], theme.SPACE["pad"], theme.SPACE["pad"])
        column.setSpacing(theme.SPACE["gap"])
        caption = _label(name, "muted")
        caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
        view = qtk.Preview()
        # ◀ leyenda ▶ en una sola línea: en pantallas bajas, cada píxel de alto es de la hoja
        back = qtk.ArrowButton(-1, lambda: step(-1), "Página anterior")
        forward = qtk.ArrowButton(1, lambda: step(1), "Página siguiente")
        column.addLayout(_row(back, caption, forward))
        column.addWidget(view, 1)
        return pane, caption, view

    def box_size(self):
        """Tamaño fijo de cada vista previa (proporción 3:4) según el sitio que tienen. No depende de la
        página: así cambiar de dispositivo o de página no mueve el resto de la ventana."""
        if self.views_size is None:
            shown = 1 if self.tabs.currentIndex() != 2 else 2
            room_w = self.pages.width() // shown - (24 if shown == 2 else 20)
            room_h = self.pages.height() - PREVIEW_CHROME - 16
            if self.pages.height() < 60:  # aún sin dibujar: tamaño normal
                return 315, 420
            height = max(90, min(PREVIEW_BOX[1], room_h, int(room_w / 0.75)))
            self.views_size = (int(height * 0.75), height)
        return self.views_size

    def blank(self, view, text):
        """Hoja en blanco del tamaño de la vista previa, con un aviso tenue en el centro."""
        view.show_blank(self.box_size(), text, theme.colors(self.dark))

    def redraw(self):
        """Vuelve a dibujar las vistas previas (al iniciar, al cargar un libro o al cambiar de tamaño)."""
        if self.closed:
            return
        if self.book and self.tree.current() == COVER:
            self.show_cover()
            return
        if self.book and self.tree.current() == CONTENTS:
            self.show_contents()
            return
        if self.book and self.tree.selection():
            self.draw_pdf()
            self.draw_epub()
            return
        self.blank(self.pdf_view, self.idle_text)
        self.blank(self.epub_view, self.idle_text)
        # Tira vacía: rectángulos tenues en lugar de un hueco; analizando no, que va el esqueleto y salían dobles
        if not self.thumbs and not self.loading:
            self.strip.placeholders(20, int(THUMB_HEIGHT * 0.71), theme.colors(self.dark)["line"])

    def on_resize(self):
        size = (self.pages.width(), self.pages.height())
        if size != getattr(self, "pages_size", None):
            self.pages_size, self.views_size = size, None
            qtk.after(30, self.redraw)  # una vez al terminar de arrastrar, no en cada píxel

    def render(self, page, dark=False):
        """Imagen de una página (del PDF o del EPUB) ajustada a su marco, y su escala."""
        width, height = self.box_size()
        zoom = min(width / page.rect.width, height / page.rect.height)
        matrix = pymupdf.Matrix(zoom, zoom)
        return qtk.qimage(_page_pixmap(page, matrix, dark)), zoom

    def cover_page(self):
        """Página del PDF de donde sale la portada (desde 0): la elegida o la primera. None si no sale del PDF
        (un archivo o la portada con título)."""
        kind, value = self.cover_choice or ("", None)
        if kind == "page":
            return int(value)
        if kind == "image" and self.book:
            return self.book.blocks[int(value)].page - 1
        return None if kind in ("file", "text") else 0

    def cover_cell(self):
        page = self.cover_page()
        return "" if page is None else page + 1

    def show_cover(self):
        """Fila «Portada»: su página del PDF y la portada tal como abre el EPUB."""
        self.pdf_page, self.highlight = self.cover_page() or 0, None
        self.draw_pdf()
        self.epub_cut, self.epub_pages = False, 0
        image = QImage.fromData(self.book.cover) if self.book.cover else QImage()
        if image.isNull():
            self.blank(self.epub_view, "El EPUB llevará una portada con el título")
        else:
            width, height = self.box_size()
            self.epub_view.show_image((width, height), image.scaled(width, height, Qt.AspectRatioMode.KeepAspectRatio,
                                                                     Qt.TransformationMode.SmoothTransformation))
        self.epub_caption.setText("EPUB · portada")

    def spell_candidates(self):
        """Las palabras del libro que revisa la ortografía del editor. Una vez por libro: sacarlas en cada apertura
        del editor tardaba 0,16 s (Strange Grief 1, 8033 palabras). Se rehacen si cambia el texto o el diccionario
        propio."""
        blocks = [b for b in self.book.blocks if b.kind in ("p", "heading")]
        key = (id(self.book), len(blocks), sum(len(b.html) for b in blocks), tuple(sorted(self.words)))
        if getattr(self, "spell_memo", (None,))[0] != key:
            skip = convert.spell_skip(self.words)
            text = " ".join(convert._plain(b) for b in blocks)
            self.spell_memo = (key, {w for w in convert.spell_words(text) if convert.spell_candidate(w, skip)})
        return self.spell_memo[1]

    def toc_page(self):
        """Página del índice impreso del PDF (desde 0), entre las primeras; None si no lo tiene. Una vez por
        documento: cada cambio de «Contenido» la buscaba de nuevo y, en un EPUB, contar sus páginas lo compone entero
        (registro.log: la ventana congelada 2,3 s al abrir un EPUB japonés)."""
        doc = self.pdf_doc
        if getattr(self, "toc_memo", (None,))[0] is not doc:
            self.toc_memo = (doc, _toc_page(doc))
        return self.toc_memo[1]

    def contents_row(self):
        """La fila «Contenido» como va: «Índice» si el EPUB la lleva, «Quitar» si no; con la página del índice
        impreso del PDF."""
        on = self.contents_var.get()
        page = self.toc_page()
        values = (INDEX if on else CUT, "Contenido", "", "" if page is None else page + 1, "")
        if self.tree.exists(CONTENTS):
            for column, value in zip(self.tree.columns, values):
                self.tree.set(CONTENTS, column, value)
            self.tree.item(CONTENTS, tags=(KIND_TAG[values[0]],))
        else:
            self.tree.pin(CONTENTS, values, (KIND_TAG[values[0]],), index=1)
        if self.tree.current() == CONTENTS:
            self.show_contents()

    def show_contents(self):
        """Fila «Contenido»: el índice impreso del PDF y la página «Contenido» del EPUB, con los capítulos y
        subtítulos de la lista como irán (renombrados, sin los quitados)."""
        page = self.toc_page()
        self.pdf_page, self.highlight = page or 0, None
        if page is None:
            self.blank(self.pdf_view, "El PDF no tiene índice impreso")
        else:
            self.draw_pdf()
        self.epub_page, self.epub_pages = 0, 0
        self.epub_cut, self.epub_message = not self.contents_var.get(), "El EPUB irá sin «Contenido»"
        if not self.epub_cut:
            rows = [(self.tree.set(i, "inc"), self.tree.set(i, "title"), self.book.blocks[int(i)].page)
                    for i in self.tree.get_children() if self.is_title(i) and self.tree.set(i, "inc") in (ON, OFF)]
            # Solo los títulos: escribir el libro entero para una página de nombres tardaba
            part = convert.Book(self.book.title, "", self.book.cover,
                                [convert.Block("heading", page, html.escape(title)) for _, title, page in rows], [])
            chapters = [(n, title) for n, (kind, title, _) in enumerate(rows) if kind == ON]
            options = self.write_options([])
            options.update(shrink=False, trim=False, epub2=False, credits=False, contents=True, reading=False,
                           synopsis=False, logo="")
            key = ("contents", chapters, rows, sorted(options.items()))
            try:
                if key != self.preview_key:  # «Contenido» va justo tras la portada: el capítulo 1 del EPUB
                    self.preview_key, self.preview_doc = None, self.preview_doc and self.preview_doc[1].close()
                    convert.write_epub(part, chapters, self.preview_path, **options)
                    self.preview_key, self.preview_faithful = key, False
            except Exception:
                LOG.warning("Vista previa de «Contenido»", exc_info=True)
                self.epub_pages = -1
        self.draw_epub()

    def update_preview(self, _=None):
        """Al seleccionar (o cambiar) un título: su página del PDF y su sección en el EPUB."""
        if self.book and self.tree.current() == COVER:
            self.show_cover()
            return
        if self.book and self.tree.current() == CONTENTS:
            self.show_contents()
            return
        selected = self.tree.selection()
        if not selected or not self.book:
            return
        item = selected[0]
        index = int(item)
        block = self.book.blocks[index]
        self.pdf_page = _epub_block_page(self.book, self.pdf_doc, index) if self.book.origin else block.page - 1
        self.highlight = (self.pdf_page, block.rect) if block.rect else None
        self.draw_pdf()
        self.epub_page, self.epub_pages, self.next_page = self.next_page, 0, 0
        is_image = block.kind == "image"
        kind = self.tree.set(item, "inc")
        self.epub_cut = kind in (CUT, DROPPED)
        self.epub_message = "Esta ilustración no irá en el EPUB" if is_image else "Esta sección no irá en el EPUB"
        if not self.epub_cut:
            # EPUB mínimo con solo esta sección (del título al siguiente) o esta ilustración: rápido
            try:
                inner = {}  # tipos de los títulos dentro del tramo (subtítulos de un capítulo), desde 0
                if is_image:
                    part_blocks = [convert.Block("image", block.page, image=block.image, layout=LAYOUT.get(kind, ""))]
                else:
                    # Un capítulo sigue con sus subtítulos, como en el EPUB: no se corta en el primero
                    end = self.section_of(item)[1]
                    part_blocks = self.book.blocks[index:end]
                    inner = {k - index: self.tree.set(str(k), "inc") for k in range(index + 1, end)
                             if self.tree.exists(str(k)) and self.is_title(str(k))}
                # Una ilustración sola, sin el EPUB de origen: la copia fiel solo sabe escribir bloques de sus archivos
                part = convert.Book(self.book.title, "", self.book.cover, part_blocks, [],
                                    origin=None if is_image else self.book.origin, vertical=self.book.vertical)
                # una fila de separador que ya es un separador (el dibujo de un EPUB) va como es, no como título
                options = self.write_options([0] * (kind == SEP and block.kind != "break")
                                             + [k for k, v in inner.items() if v == SEP])
                options["removed"] = [k for k, v in inner.items() if v == CUT]
                # rápido: solo lo que se ve; sin página de índice: el capítulo 1 es la sección
                options.update(shrink=False, trim=False, epub2=False, credits=False, contents=False, synopsis=False,
                               logo="")
                chapters = [(0, self.tree.set(item, "title"))] if kind == ON else []
                options["fit"] = DEVICES[self.device_var.get()]  # ilustraciones que caben en la página de MuPDF
                options["preview"] = True  # un EPUB de entrada: sin las imágenes del resto del libro
                key = (self.book.title, self.book.cover, chapters, sorted(options.items()),
                       [(b.kind, b.page, b.html, b.image, b.layout, b.align, b.keep) for b in part_blocks])
                if key != self.preview_key:  # lo mismo que ya está escrito y maquetado: no se rehace
                    self.preview_key, self.preview_doc = None, self.preview_doc and self.preview_doc[1].close()
                    convert.write_epub(part, chapters, self.preview_path, **options)
                    self.preview_key, self.preview_faithful = key, bool(part.origin) and Path(part.origin).is_file()
            except Exception:
                LOG.warning("Vista previa de la sección %s", index, exc_info=True)  # sin rastro, no se arreglaba
                self.epub_pages = -1  # no se pudo generar
        self.draw_epub()
        if self.epub_page:  # se entró por el final (◀ desde la sección de después): el original, a esa página
            self.follow_epub()
        if self.find_target:
            self.show_found(*self.find_target)

    def show_found(self, page, term):
        """Tras buscar: la página del PDF con el resultado y, en la sección, la página del EPUB que lo tiene."""
        self.find_target = None
        self.pdf_page, self.highlight = page - 1, None
        self.draw_pdf()
        try:
            epub, pages = self.preview_epub()
            self.epub_page = next((n for n in range(pages) if self.epub_load(n).search_for(term)), 0)
        except Exception:
            pass  # sin vista previa del EPUB: se queda en su primera página
        self.draw_epub()

    def draw_pdf(self):
        canvas = self.pdf_view
        try:
            image, zoom = self.render(self.pdf_doc[self.pdf_page], dark=self.dark_var.get())
        except Exception:
            LOG.warning("Vista previa del original, página %s", self.pdf_page, exc_info=True)  # sin rastro, no se arreglaba
            self.blank(canvas, "Sin vista previa")
            return
        marks = []
        if self.highlight and self.highlight[0] == self.pdf_page:  # recuadro sobre la línea tomada como título
            x0, y0, x1, y1 = (v * zoom for v in self.highlight[1])
            marks.append((QRectF(x0 - 3, y0 - 2, x1 - x0 + 6, y1 - y0 + 4), MARK_COLORS["current"]))  # rojo era error
        canvas.show_image(self.box_size(), image, marks)
        self.pdf_caption.setText(f"{self.source_name()} · página {self.pdf_page + 1}")
        self.mark_current()

    def preview_epub(self):
        """El EPUB de la vista previa maquetado para el dispositivo elegido, y sus páginas: recordado mientras
        no se reescriba ni cambie el dispositivo."""
        size = DEVICES[self.device_var.get()]
        if not self.preview_doc or self.preview_doc[0] != size:
            if self.preview_doc:
                self.preview_doc[1].close()
            self.preview_doc = None
            # Desde los bytes: abierto por ruta, Windows no dejaría reescribir el archivo. Arreglado como el original
            # (_preview_epub): sin eso la ilustración de una página Kadokawa salía pequeña en una esquina
            data = convert._preview_epub(self.preview_path) or Path(self.preview_path).read_bytes()
            epub = pymupdf.open(stream=data, filetype="epub")
            epub.layout(width=size[0], height=size[1], fontsize=11)
            # La portada (capítulo 0) no es de la sección, salvo en un EPUB cuya sección empieza en la portada del
            # original: entonces no se añade la de la app (faithful) y saltarla desfasaba el original una página.
            # Solo en la copia fiel: una ilustración o «Contenido» se escriben sin el origen, siempre con portada
            with zipfile.ZipFile(io.BytesIO(data)) as z:
                skip = 0 if self.preview_faithful and not any(
                    n.endswith("lnc/portada.xhtml") for n in z.namelist()) else 1
            # Todas las páginas de la sección: un capítulo de un EPUB puede ocupar varios archivos (portadilla y texto)
            pages = [(c, p) for c in range(skip, epub.chapter_count) for p in range(epub.chapter_page_count(c))]
            if self.book and self.book.origin:  # sin las páginas en blanco del salto antes de cada ilustración
                pages = [n for n in pages if epub.load_page(n).get_bboxlog()] or pages
            self.preview_doc = size, epub, pages
        return self.preview_doc[1], len(self.preview_doc[2])

    def epub_load(self, n):
        """Página n (desde 0) de la sección en la vista previa del EPUB."""
        return self.preview_doc[1].load_page(self.preview_doc[2][n])

    def draw_epub(self):
        view = self.epub_view
        if self.epub_cut or self.epub_pages < 0:
            self.blank(view, self.epub_message if self.epub_cut else "Sin vista previa")
            self.epub_caption.setText("EPUB")
            return
        try:
            epub, self.epub_pages = self.preview_epub()
            self.epub_page = max(0, min(self.epub_page, self.epub_pages - 1))
            image = self.device_image(self.epub_load(self.epub_page), self.dark_var.get())
        except Exception:
            LOG.warning("Vista previa del EPUB, página %s", self.epub_page, exc_info=True)
            self.blank(view, "Sin vista previa")
            return
        view.show_image(self.box_size(), image)
        self.epub_caption.setText(f"EPUB · {self.device_var.get()} · {self.epub_page + 1}/{self.epub_pages}")

    def device_image(self, page, dark):
        """Página del EPUB en la pantalla del dispositivo. Una de maquetación fija (Kadokawa: 716×1024, o el doble
        si es una ilustración a dos páginas) no se adapta al tamaño elegido: el lector la encaja entera en la
        pantalla, con bandas de papel, y así se ve."""
        width, height = DEVICES[self.device_var.get()]
        if abs(page.rect.width - width) < 1 and abs(page.rect.height - height) < 1:
            return self.render(page, dark)[0]
        box_w, box_h = self.box_size()
        zoom = min(box_w / width, box_h / height)
        screen = QImage(round(width * zoom), round(height * zoom), QImage.Format.Format_RGB32)
        screen.fill(QColor(theme.DARK["sheet"] if dark else "white"))
        scale = min(screen.width() / page.rect.width, screen.height() / page.rect.height)
        image = qtk.qimage(_page_pixmap(page, pymupdf.Matrix(scale, scale), dark))
        painter = QPainter(screen)
        painter.drawImage((screen.width() - image.width()) // 2, (screen.height() - image.height()) // 2, image)
        painter.end()
        return screen

    def pdf_step(self, delta):
        if self.pdf_doc:
            self.pdf_page = max(0, min(self.pdf_page + delta, self.pdf_doc.page_count - 1))
            self.draw_pdf()
            self.follow_original()

    # Original y EPUB sincronizados: al pasar página en uno, el otro va a la misma parte del libro
    def epub_firsts(self):
        """Bloque del libro con que empieza cada página de la vista previa del EPUB (el que sigue de la anterior si
        no empieza ninguno), buscando el texto de cada párrafo en las páginas, en orden. Una vez por vista previa."""
        doc, selected = self.preview_doc, self.tree.selection()
        if not doc or not selected or not self.book or self.epub_cut or self.tree.current() in (COVER, CONTENTS):
            return []
        if len(doc) > 3:
            return doc[3]
        start, end = self.section_of(selected[0])
        blocks, firsts, k = self.book.blocks, [], start

        def where(j, text, alone, at):
            """(posición, avance) del bloque j en la página, detrás de at: un párrafo repetido («Ｒｅ：ゼロ…１» en
            奥付) no se toma por el de antes. Sin letras (un separador), corto («Sí.») o una ilustración sola: con lo
            de antes, sin avanzar. None si no está."""
            if blocks[j].kind == "image":
                return (at, 0) if alone else None
            probe = _match_key(convert._plain(blocks[j]))[:16]
            if len(probe) < 6:
                return at, 0
            spot = text.find(probe, at)
            return (spot, 1) if spot >= 0 else None
        for n in doc[2]:
            page = doc[1].load_page(n)
            text = _match_key(page.get_text())
            alone = not text and bool(page.get_image_info())  # una ilustración, sola en su página
            first, at = None, 0
            while k < end:
                spot = where(k, text, alone, at)
                if spot is None:  # uno que no se encuentra (quitado, renombrado): los de detrás
                    k = next((j for j in range(k + 1, min(k + 9, end)) if (blocks[j].kind == "image" or len(
                        _match_key(convert._plain(blocks[j]))) >= 6) and where(j, text, alone, at)), k)
                    spot = where(k, text, alone, at)
                    if spot is None:
                        break
                at = spot[0] + spot[1]
                first = k if first is None else first
                k += 1
                if alone and blocks[k - 1].kind == "image":  # una ilustración por página
                    break
            firsts.append(first if first is not None else max(start, k - 1))
        self.preview_doc = (*doc, firsts)
        return firsts

    def original_page(self, k):
        """Página del original (desde 0) donde está el bloque k."""
        return _epub_block_page(self.book, self.pdf_doc, k) if self.book.origin else self.book.blocks[k].page - 1

    def block_at_original(self, page):
        """Primer bloque de la sección de la fila que está en la página page del original (o el que viene de la
        anterior); None si la página no es de la sección."""
        selected = self.tree.selection()
        if not selected or not self.book:
            return None
        start, end = self.section_of(selected[0])
        blocks = self.book.blocks
        if self.book.origin and self.pdf_doc:  # un EPUB: el bloque solo sabe la primera página de su archivo
            text = _match_key(self.pdf_doc[page].get_text())
            # Solo los del archivo de esa página (su page es la primera del archivo): una frase del capítulo 1 que
            # también está en el prólogo dejaba la fila en el capítulo y el EPUB en su final
            here = max((b.page - 1 for b in blocks if b.page - 1 <= page), default=-1)
            # el que empieza más arriba; uno corto («Sí.») está en cualquier página: no cuenta
            hits = [(text.find(probe), k) for k in range(start, end) if blocks[k].kind != "image"
                    and blocks[k].page - 1 == here
                    and len(probe := _match_key(_source_plain(blocks[k]))[:16]) >= 8 and probe in text]
            if hits:
                k = min(hits)[1]
                # Un párrafo repetido en el archivo («Ｒｅ：ゼロ…１» al principio y al final de 奥付): el de su orden,
                # contando las veces que ya salió en las páginas de antes; si no, la 2.ª página volvía a la 1.ª
                probe = _match_key(_source_plain(blocks[k]))[:16]
                twins = [j for j in range(start, end) if blocks[j].kind != "image" and blocks[j].page - 1 == here
                         and _match_key(_source_plain(blocks[j]))[:16] == probe]
                if len(twins) > 1:
                    seen = sum(_match_key(self.pdf_doc[n].get_text()).count(probe) for n in range(here, page))
                    k = twins[min(seen, len(twins) - 1)]
                return k
            if not text:  # una ilustración
                found = next((k for k in range(start, end) if blocks[k].kind == "image"
                              and self.original_page(k) == page), None)
                if found is not None:
                    return found
        on = [k for k in range(start, end) if blocks[k].page - 1 == page]
        if on:
            return on[0]
        pages = [blocks[k].page - 1 for k in range(start, end)]
        if pages and min(pages) < page <= max(pages):
            return max(k for k in range(start, end) if blocks[k].page - 1 < page)
        return None

    def reading_rows(self):
        """Filas que se leen una tras otra con ◀ ▶: sin separadores ni lo de dentro de un capítulo (subtítulos e
        ilustraciones: ya se leen con él, y salían dos veces), salvo el elegido."""
        selected, items, until = self.tree.selection(), [], -1
        for i in self.tree.get_children():
            if self.is_break(i) or (int(i) < until and i not in selected):
                continue
            items.append(i)
            if self.is_title(i) and self.tree.set(i, "inc") == ON:
                until = self.section_of(i)[1]
        return items

    def follow_original(self):
        """El original cambió de página: el EPUB, a la página con ese texto; si es de otra sección, a la fila de la
        lista que la tiene."""
        if not self.book or not self.pdf_doc or self.tree.current() in (COVER, CONTENTS) or not self.tree.selection():
            return
        page = self.pdf_page
        k = self.block_at_original(page)
        if k is None:
            item = next((i for i in reversed(self.reading_rows()) if self.book.blocks[int(i)].page - 1 <= page), None)
            if item is None or item == self.tree.selection()[0]:
                return
            self.tree.selection_set(item)  # update_preview: la sección, desde su principio
            self.tree.see(item)
            self.pdf_page = page
            self.draw_pdf()
            k = self.block_at_original(page)
            if k is None:
                return
        firsts = self.epub_firsts()
        n = max((n for n, first in enumerate(firsts) if first <= k), default=0)
        if firsts and n != self.epub_page:
            self.epub_page = n
            self.draw_epub()

    def follow_epub(self):
        """El EPUB cambió de página dentro de la sección: el original, a la página de su primer párrafo."""
        firsts = self.epub_firsts()
        if 0 <= self.epub_page < len(firsts) and self.pdf_doc:
            page = self.original_page(firsts[self.epub_page])
            if page != self.pdf_page and 0 <= page < self.pdf_doc.page_count:
                self.pdf_page = page
                self.draw_pdf()

    def epub_step(self, delta):
        """◀ ▶ del EPUB: páginas de la sección y, al llegar a un extremo, la sección vecina de la lista,
        para leer el libro seguido (hacia atrás se entra por su última página). Un salto largo se queda
        primero en el borde de la sección."""
        edge = 0 if delta < 0 else self.epub_pages - 1
        if self.epub_pages > 0 and self.epub_page != edge:
            self.epub_page = max(0, min(self.epub_page + delta, self.epub_pages - 1))
            self.draw_epub()
            self.follow_epub()
            return
        selected = self.tree.selection()
        # Los separadores no son secciones: desde uno se sigue con la sección de antes o la de después.
        items = self.reading_rows()
        here = int(selected[0]) if selected else None
        if here is None:
            n = 0 if delta > 0 and self.tree.current() in (COVER, CONTENTS) else -1  # de la portada al libro
        elif selected[0] in items:
            n = items.index(selected[0]) + delta
        else:
            n = sum(int(i) < here for i in items) - (1 if delta < 0 else 0)
        if 0 <= n < len(items):
            self.next_page = 10 ** 6 if delta < 0 else 0  # draw_epub la ajusta a la última
            self.tree.selection_set(items[n])
            self.tree.see(items[n])

    def start_thumbs(self):
        """Empieza a dibujar las miniaturas del PDF, por tandas para no congelar la ventana."""
        self.thumb_job += 1  # cancela la tanda de un libro anterior
        self.strip.clear()
        self.thumbs = {}
        titles = {b.page for b in self.book.blocks if b.kind == "heading"}
        images = {b.page for b in self.book.blocks if b.kind == "image"}
        qtk.after(10, self.add_thumbs, self.thumb_job, 0, titles, images)

    def add_thumbs(self, job, start, titles, images):
        if job != self.thumb_job or not self.pdf_doc or self.closed:
            return
        if self.text_editor:  # con el editor abierto, la tira espera: dibujar páginas trababa cada tecla
            qtk.after(1000, self.add_thumbs, job, start, titles, images)
            return
        end, until = min(start + THUMBS_PER_TICK, self.pdf_doc.page_count), time.perf_counter() + THUMBS_TICK_S
        inner = self.strip.widget()
        inner.setUpdatesEnabled(False)  # pintar la tanda de golpe evita parpadeos en las miniaturas ya dibujadas
        try:
            for n in range(start, end):
                if n > start and time.perf_counter() > until:  # el resto, en la tanda siguiente
                    end = n
                    break
                page = self.pdf_doc[n]
                zoom = THUMB_HEIGHT / page.rect.height
                image = qtk.qimage(page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)))
                kind = "title" if n + 1 in titles else "image" if n + 1 in images else ""
                # el color no va solo: la ayuda dice qué es cada borde
                self.strip.add(n, image, MARK_COLORS.get(kind, ""),
                               f"Página {n + 1}" + (f" · {MARK_TIPS[kind]}" if kind else ""))
                self.thumbs[n] = (image.width(), image.height())
        finally:
            inner.setUpdatesEnabled(True)
        if start <= self.pdf_page < end:  # marcar solo cuando llega su página, no en cada tanda siguiente
            self.mark_current()
        if end < self.pdf_doc.page_count:
            qtk.after(10, self.add_thumbs, job, end, titles, images)

    def mark_current(self):
        """Destaca en la tira la miniatura de la página que muestra la vista previa del PDF."""
        self.strip.mark(self.pdf_page)

    def jump(self, n):
        """Clic en una miniatura: esa página en la vista previa y, si tiene un título, seleccionarlo."""
        self.pdf_page = n
        self.draw_pdf()
        item = next((i for i in self.tree.get_children() if self.book.blocks[int(i)].page == n + 1), None)
        if item is None and n == self.cover_page() and self.tree.exists(COVER):
            item = COVER  # la portada no es un bloque: sin esto, el EPUB seguía con la fila de antes
        elif item is None and n == self.toc_page() and self.tree.exists(CONTENTS):
            item = CONTENTS
        if item:
            self.tree.selection_set(item)
            self.tree.see(item)
            return
        if self.tree.current() in (COVER, CONTENTS):  # desde una fila fija, la sección que tiene esa página
            item = next((i for i in reversed(self.reading_rows()) if self.book.blocks[int(i)].page - 1 <= n), None)
            if item is None:
                return
            self.tree.selection_set(item)  # update_preview la abre por su principio: de vuelta a la página n
            self.tree.see(item)
            self.pdf_page = n
            self.draw_pdf()
        self.follow_original()  # una página de en medio de una sección: el EPUB, a ella

    def remember(self, change):
        """Apunta un cambio para Ctrl+Z y guarda la revisión poco después (autosave)."""
        self.history.append(change)
        self.autosave()

    def autosave(self):
        """Guarda la revisión 2 s después del último cambio: una ventana cerrada de golpe (corte de luz, el
        Administrador de tareas) ya no pierde lo revisado, y varios cambios seguidos son una sola escritura."""
        if self.autosave_timer:
            qtk.cancel(self.autosave_timer)
        self.autosave_timer = qtk.after(AUTOSAVE_MS, self.autosaved)

    def autosaved(self):
        self.autosave_timer = None
        if not self.closed:
            self.save_review()

    def row_state(self, item):
        return item, self.tree.set(item, "inc"), self.tree.set(item, "title")

    def set_kind(self, item, kind):
        self.remember([self.row_state(item)])
        self.tree.set(item, "inc", kind)
        self.tree.item(item, tags=(KIND_TAG[kind],))

    def update_reviewed(self):
        """Cabecera de la columna ✓: capítulos revisados de los que hay («✓ 12/30»). De paso, las flechas de
        pertenencia de la columna Tipo y los avisos del índice impreso: tras cualquier cambio de tipo se pasa por aquí."""
        self.link_rows()
        if self.book and self.book.toc:
            self.update_quality()
        chapters = [i for i in self.tree.get_children() if self.tree.set(i, "inc") == ON]
        done = sum(bool(self.tree.set(i, "ok")) for i in chapters)
        column = self.tree.columns.index("ok")
        self.tree.headerItem().setText(column, f"✓ {done}/{len(chapters)}" if chapters else "✓")
        # «✓ 0/10» solo no decía qué cuenta; el editor lo llama igual: «Revisado»
        self.tree.headerItem().setToolTip(column, f"Revisados: {done} de {convert.counted(len(chapters), 'capítulo')} "
                                                  "(tecla R o «Revisado» en el editor)")
        return done, len(chapters)

    def link_rows(self):
        """Columna Tipo: una flecha baja de cada capítulo a las filas que van dentro de él en el EPUB
        (subtítulos, ilustraciones, separadores), hasta el siguiente capítulo."""
        shapes, group = {}, []
        for i in self.tree.get_children() + ("",):  # "": cierra el último grupo
            if not i or self.tree.set(i, "inc") == ON:
                if len(group) > 1:
                    shapes.update(dict.fromkeys(group[1:], "mid"))
                    shapes[group[0]], shapes[group[-1]] = "root", "last"
                group = [i]
            elif group:
                group.append(i)
        self.tree.link(shapes, "inc")

    def toggle_reviewed(self):
        """R: marca el título elegido como revisado y pasa al siguiente capítulo sin revisar; si ya lo estaba,
        lo desmarca."""
        selected = self.tree.selection()
        if not self.book or not selected or not self.is_title(selected[0]):
            return
        item = selected[0]
        mark = "" if self.tree.set(item, "ok") else "✓"
        self.tree.set(item, "ok", mark)
        self.autosave()
        done, total = self.update_reviewed()
        self.status.setText(f"Capítulos revisados: {done} de {total}")
        items = self.tree.get_children()
        following = next((i for i in items[items.index(item) + 1:]
                          if self.tree.set(i, "inc") == ON and not self.tree.set(i, "ok")), None)
        if mark and following:
            self.tree.selection_set(following)
            self.tree.see(following)

    def undo(self, _=None):
        """Ctrl+Z: deshace el último cambio: tipo o título de una fila, títulos corregidos de golpe o
        un texto editado (vuelve la copia de los bloques y de la lista de antes)."""
        if not self.history:
            return
        change = self.history.pop()
        self.autosave()
        if isinstance(change, dict):
            self.book.blocks, self.book.candidates = change["blocks"], change["candidates"]
            del self.edits[change["edits"]:]
            self.fill_tree(change["rows"])
            # Lista vacía, o la fila elegida era la de una página añadida que ya no está: nada que volver a elegir
            if change["item"] is None or not self.tree.exists(change["item"]):
                return
            change = [self.row_state(change["item"])]
        for item, kind, title in change:
            self.tree.set(item, "inc", kind)
            self.tree.item(item, tags=(KIND_TAG[kind],))
            self.tree.set(item, "title", title)
        self.update_reviewed()
        self.tree.selection_set(change[-1][0])
        self.tree.see(change[-1][0])
        self.update_preview()

    def cycle(self, item):
        """Orden de tipos de una fila al hacer clic: título, ilustración o ilustración doble."""
        if self.is_break(item):
            return {}
        if not self.is_image(item):
            return NEXT
        return WIDE_NEXT if item in self.wide else IMAGE_NEXT

    def close_tools(self, names):
        """Cierra las ventanas de herramientas abiertas (atributos names; algunas guardan (ventana, …))."""
        for win in (getattr(self, name, None) for name in names):
            win = win[0] if isinstance(win, tuple) else win
            if win and shiboken6.isValid(win):
                win.close()

    def raise_tool(self, name):
        """True si la herramienta name ya está abierta: se trae al frente. Un doble clic abría dos y al abrir otro
        libro solo se cerraba la última; la otra cambiaba el libro nuevo con datos del anterior."""
        win = getattr(self, name, None)
        win = win[0] if isinstance(win, tuple) else win
        if win and shiboken6.isValid(win) and win.isVisible():
            win.raise_()
            win.activateWindow()
            return True
        return False

    def lock_book(self, path):
        """Candado del libro path para esta ventana, en la carpeta de ajustes (None: suelta el que tenga). False si
        otra ventana lo tiene abierto: las dos guardarían su revisión una encima de la otra."""
        key = hashlib.sha1(str(path).lower().encode()).hexdigest()[:16] if path else None
        if key == self.lock_key:
            return True
        lock = None
        if key:
            folder = sidefiles.SETTINGS.parent / "abiertos"
            with contextlib.suppress(OSError):
                folder.mkdir(parents=True, exist_ok=True)
            lock = QLockFile(str(folder / f"{key}.lock"))
            lock.setStaleLockTime(0)  # vale mientras viva la otra ventana; si murió de golpe, Qt lo quita
            if not lock.tryLock(0):
                if lock.error() == QLockFile.LockError.LockFailedError:
                    return False
                lock = key = None  # sin poder escribir el candado (carpeta de solo lectura), se abre igual
        if self.book_lock:
            self.book_lock.unlock()
        self.book_lock, self.lock_key = lock, key
        return True

    def open_pdf(self):
        path = filedialog.askopenfilename(filetypes=[("PDF o EPUB", "*.pdf *.epub")],
                                          initialdir=self.settings.get("folder"))
        if path:
            self.open_path(path)

    def source_name(self):
        """Nombre del original en pestañas y leyendas: «PDF», u «Original» si es un EPUB (la vista previa de la
        derecha ya se llama EPUB)."""
        return "Original" if self.pdf and self.pdf.suffix.lower() == ".epub" else "PDF"

    def open_path(self, path):
        """Abre un PDF o un EPUB: desde el botón, el menú de recientes o arrastrado sobre el .exe."""
        if self.done:  # hay un trabajo en curso
            self.status.setText("Espera a que termine el trabajo en curso")  # doble clic en el panel de serie
            return
        if not Path(path).is_file():
            messagebox.showerror("Error", f"No se encuentra el archivo:\n{path}")
            return
        if not self.save_review() and not messagebox.askyesno(
                "Abrir", f"{self.status.text()}.\n\n¿Abrir el otro libro igual? Se pierde lo revisado en este desde la "
                         "última vez que se guardó."):
            return
        if not self.lock_book(Path(path).resolve()):
            messagebox.showerror("Abrir", f"«{Path(path).name}» ya está abierto en otra ventana de {APP_NAME}.\n\n"
                                          "Ciérralo allí para abrirlo aquí: si no, cada ventana guardaría su revisión "
                                          "encima de la de la otra.")
            return
        self.close_tools(BLOCK_TOOLS + BOOK_TOOLS)  # sin cerrar, cambiarían el libro nuevo con datos del anterior
        path = str(Path(path).resolve())
        LOG.info("Abrir %s (%s KB)", path, Path(path).stat().st_size // 1024)
        self.settings["folder"] = str(Path(path).parent)
        keep = self.settings.get("recent_max", RECENT)
        self.settings["recent"] = [path] + [p for p in self.settings.get("recent", []) if p != path][:max(1, keep) - 1]
        self.fill_recent()
        self.pdf, self.book = Path(path), None
        self.root.setWindowTitle(f"{self.pdf.name} — {APP_NAME}")  # ya mientras se analiza
        self.tabs.setTabText(0, self.source_name())
        self.pdf_caption.setText(self.source_name())
        self.tree.delete(*self.tree.get_children())
        # Nada del libro anterior bajo el esqueleto: sus miniaturas, sus leyendas y su recuento de revisados
        self.thumb_job += 1
        self.strip.clear()
        self.thumbs = {}
        self.pdf_caption.setText(self.source_name())
        self.epub_caption.setText("EPUB")
        self.tree.headerItem().setText(self.tree.columns.index("ok"), "✓")
        self.cover_thumb.clear()
        self.book_title.setText(self.pdf.stem)  # los datos del libro anterior, no: los del nuevo llegan al analizar
        self.book_line.setText("")
        self.status.setText("Analizando…")  # el resumen del libro anterior no
        self.stack.setCurrentIndex(1)
        self.run(_analyze, (path,), lambda result: self.show_book(*result), report=True)

    def show_book(self, book, twins=None, report=None, memos=None, shown=None):
        """Pone en la ventana un libro analizado. twins, report, memos y shown: sus ilustraciones repetidas, su
        informe de calidad, lo que el informe recuerda de cada párrafo y, para abrir el PDF (_analyze), la página de
        su índice impreso y los JPEG 2000 que arreglar, si ya se calcularon en el proceso de trabajo."""
        self.book = book
        LOG.info("Libro: «%s» · %d bloques · %d títulos · %d ilustraciones · %s", book.title, len(book.blocks),
                 len(book.candidates), sum(b.kind == "image" for b in book.blocks),
                 "EPUB de entrada" if book.origin else "PDF")
        # El análisis tal cual, para restaurar versiones sin volver a analizar: las ediciones hacen listas nuevas
        self.pristine = (list(book.blocks), list(book.candidates), book.cover)
        # Son del libro: llegan con la revisión (el glosario, también heredado de otro tomo)
        self.glossary, self.tr_glossary, self.comments, self.alts = [], [], [], {}
        self.tr_notes, self.editor_at, self.work = "", None, {}
        self.editor_history = {}
        if report is not None and not self.echoes_var.get() and self.spanish():  # el del proceso: sin opciones, en español
            self.reports[self.report_key()] = report
        if memos:
            convert.seed_report_memos(memos)
        if self.pdf_doc:
            self.pdf_doc.close()
        # vista previa, miniaturas y panel del editor
        self.pdf_doc = convert.open_pdf(self.pdf, shown["jpx"] if shown else None, memory=True)  # el archivo, libre
        if shown:
            self.toc_memo = (self.pdf_doc, shown["toc"])
        self.stack.setCurrentIndex(1)
        self.update_chrome()
        self.save_thumb()
        self.apply_state(self.new_book_options())  # la revisión o la serie, si las hay, mandan después
        if book.origin:
            self.apply_state(EPUB_DEFAULTS)
        self.offer_original(bool(book.origin))
        self.title_var.set(book.title)
        self.author_var.set(book.author)
        self.series_var.set(book.series)
        self.volume_var.set(book.volume)
        for name in BOOK_FIELDS:
            if hasattr(self, f"{name}_var"):
                getattr(self, f"{name}_var").set(getattr(book, name))
        self.description = book.description
        self.last_problems = None  # avisos del último EPUB generado (para el panel de serie)
        self.replacements = []  # son de la serie: llegan con la revisión o heredados de otro tomo
        self.words, self.ignored, self.unknown = [], [], set()
        self.cover_choice = None
        self.cover_label.setText(f"Portada: la del {'EPUB' if self.source_name() == 'Original' else 'PDF'}")
        self.edits, self.analyzed = [], len(book.blocks)
        self.fill_tree({})
        cut = convert.link_sections(book)  # publicidad del grupo: se propone quitarla
        for k in cut:
            self.set_kind(str(k), CUT)
        if twins is None:  # la misma ilustración otra vez: se propone descartarla
            twins = convert.duplicate_images(book)
        for k in twins:
            self.set_kind(str(k), DROPPED)
        self.update_reviewed()  # una vez, no por fila: recorre la lista entera
        heads = [i for i in self.tree.get_children() if self.is_title(i)]
        if self.autocase_var.get() and _all_caps([self.tree.set(i, "title") for i in heads]):
            self.fix_case()
        self.idle_text = "Selecciona un título en la lista"
        self.blank(self.pdf_view, self.idle_text)
        self.blank(self.epub_view, self.idle_text)
        self.start_thumbs()
        self.gen_btn.setEnabled(True)
        self.pdf_btn.setEnabled(True)
        self.progress.setValue(0)
        items = self.tree.get_children()
        found = len(book.candidates)
        images = sum(self.is_image(i) for i in items)
        scenes = sum(self.is_break(i) for i in items)
        dropped = sum(self.tree.set(i, "inc") == DROPPED for i in items)
        others = len(items) - found - images - scenes
        text = (convert.counted(found, "capítulo detectado", "capítulos detectados") if found
                else "No se detectaron capítulos: el EPUB tendrá una sola sección")
        text += f", {convert.counted(others, 'subtítulo')}" if others else ""
        text += (f" y {convert.counted(images, 'ilustración', 'ilustraciones')}"
                 + (f" ({convert.counted(dropped, 'descartada')})" if dropped else "") if images else "")
        text += f" · {convert.counted(len(cut), 'sección', 'secciones')} del grupo en Quitar" if cut else ""
        twins_text = convert.counted(len(twins), "ilustración repetida descartada", "ilustraciones repetidas descartadas")
        text += f" · {twins_text}" if twins else ""
        pages = [str(page) for page, _, why in book.skipped if why == convert.TOC_SKIPPED]
        if book.toc:  # el índice impreso no se copia: se usa para encontrar y comprobar los capítulos
            text += f" · índice del PDF en la página {', '.join(pages)} ({convert.counted(len(book.toc), 'título')})"
        text += f" · {convert.counted(scenes, 'separador', 'separadores')}" if scenes else ""  # al final: si no cabe, se corta esto
        if self.load_review():
            text = "Revisión anterior recuperada"
            # Serie convertida antes de traducir: este tomo ya tenía revisión, pero sin glosario ni personajes; los de
            # otro tomo valen. Lo que el tomo tenga suyo no se toca
            shared = {name: value for name, value in _inherited(self.pdf, book.series).items()
                      if name in SERIES_VOCAB and value and not getattr(self, name)}
            if shared:
                self.apply_state(shared)
                text += " · glosario y personajes de la serie tomados de otro tomo"
        elif self.pdf:
            # Del mismo PDF pero de otro análisis (otra versión del programa): los cambios de texto van por número
            # de bloque y ya no encajan, pero los datos del libro (título, serie, glosarios, portada…) sí valen
            stale = _read_review(self.pdf)
            backup = _set_aside(self.pdf)
            if backup:  # delante: si la línea no cabe, se corta el recuento y no esto
                text = f"La revisión guardada no coincide con este análisis: copia en {backup.name} · {text}"
            if stale and book.origin and not stale.get("faithful"):
                # De cuando el EPUB se leía como un PDF: sus datos y opciones eran de aquella lectura (el autor con su
                # furigana pegado, el estilo de la app). Solo vale lo de la serie
                self.apply_state({k: v for k, v in stale.items() if k in SERIES_VOCAB + ("replacements",)})
                text = (f"La revisión guardada era de la lectura anterior de este EPUB: queda en {backup.name}; se "
                        "conservan el glosario y los reemplazos")
            elif stale:
                self.apply_state(stale)
                self.description = stale.get("description", "")
                if stale.get("cover"):
                    try:
                        self.set_cover(stale["cover"])
                    except Exception:
                        pass  # la imagen de portada ya no existe: se queda la del PDF
                text = (f"La revisión guardada no coincide con este análisis: se conservan los datos del libro; los "
                        f"cambios de texto y de la lista quedan en {backup.name}")
            else:
                inherited = _inherited(self.pdf, book.series)
                if book.origin:  # el EPUB trae sus datos y su aspecto: de la serie, solo su vocabulario
                    inherited = {k: v for k, v in inherited.items() if k in SERIES_VOCAB + ("replacements",)}
                if book.author:
                    inherited.pop("author", None)  # el del PDF manda
                if inherited:
                    self.apply_state(inherited)
                    text += " · datos de la serie tomados de otro tomo"
        self.history = []  # lo recuperado no se deshace
        self.status.setText(text)
        self.update_header()
        self.update_cover()
        start = self.first_row()
        if start and not self.tree.selection():  # la vista previa sale sola, sin esperar a que se elija un título
            self.tree.selection_set(start)
            self.tree.see(start)

    def fill_tree(self, rows):
        """Llena la lista con los títulos e ilustraciones del libro, en su orden. rows: {fila: (tipo,
        título)} de las que ya tienen tipo; las demás salen como las dejó el análisis: los capítulos
        detectados como capítulo, los demás títulos ("El lado de…") como subtítulo, y las ilustraciones
        descartadas por el análisis (fondos de título, imágenes dentro del texto) como "Descartada"."""
        self.tree.delete(*self.tree.get_children())
        self.tree.pin(COVER, ("Portada", "Portada", "", self.cover_cell(), ""), ("image",))
        self.contents_row()
        blocks = self.book.blocks
        chapters = set(self.book.candidates)
        self.wide = {str(i) for i, b in enumerate(blocks) if b.kind == "image" and b.image and convert.is_wide(b.image)}
        heads = [i for i, b in enumerate(blocks) if b.kind == "heading"]
        on = {k for k in heads if rows.get(str(k), [ON if k in chapters else OFF])[0] == ON}
        # Un capítulo se lee con sus subtítulos: sus minutos llegan hasta el siguiente capítulo
        minutes = {k: convert.reading_minutes(blocks[k + 1:next((j for j in heads if j > k and (j in on or k not in on)),
                                                                len(blocks))]) for k in heads}
        for i, block in enumerate(blocks):
            if block.kind == "heading":
                # el nombre del índice del EPUB de entrada; si no, el texto del título
                mark, title = (ON if i in chapters else OFF), _block_title(block)
            elif block.kind == "image":
                double = " doble" if str(i) in self.wide else ""
                mark, title = (IMG if block.keep else DROPPED), f"Ilustración{double} · página {block.page}"
            elif block.kind == "break" and not convert.is_rule(block):  # separador de escena: su símbolo
                symbol = convert._plain(block).strip() or ("Adorno" if block.image else "Separador")
                mark, title = SEP, f"{symbol} · página {block.page}"
            else:
                continue
            mark, title, *done = rows.get(str(i), (mark, title))
            if block.kind == "heading":  # revisiones de antes guardaron «<b>…» como título
                title = _title_text(title)
            reading = f"{minutes[i]} min" if minutes.get(i) else ""
            self.tree.insert("", "end", iid=str(i), values=(mark, title, reading, block.page, done[0] if done else ""),
                             tags=(KIND_TAG[mark],))
        self.update_reviewed()
        self.update_quality()

    def is_image(self, item):
        return self.book is not None and self.book.blocks[int(item)].kind == "image"

    def is_title(self, item):
        return self.book is not None and self.book.blocks[int(item)].kind == "heading"

    def is_break(self, item):
        """Fila de un separador de escena del texto: solo se ve; se cambia con «Editar texto…»."""
        return self.book is not None and self.book.blocks[int(item)].kind == "break"

    def on_click(self, event):
        item = self.tree.identify_row(event.y)
        column = self.tree.identify_column(event.x)
        if column == "#1" and self.tree.identify_row(event.y, pinned=True) == CONTENTS:  # como la casilla «Índice»
            self.contents_var.set(not self.contents_var.get())
        if item and column == "#1" and self.tree.set(item, "inc") in self.cycle(item):
            kind = self.cycle(item)[self.tree.set(item, "inc")]
            self.set_kind(item, kind)
            self.update_reviewed()
            self.update_preview()
            if kind == CUT:
                self.status.setText(f"Quitado: «{self.tree.set(item, 'title')}» · Ctrl+Z para deshacer")
        self.drag_source = item if item and column == "#2" else None  # on_drop decide si se movió
        self.tree.drag_iid = self.drag_source if self.drag_source and not self.is_break(item) else None  # su guía

    def on_double_click(self, event):
        item = self.tree.identify_row(event.y)
        column = self.tree.identify_column(event.x)
        if item and column == "#1":  # Tk manda el segundo clic rápido aquí, no a on_click
            self.on_click(event)
        if item and column == "#2":
            self.edit_title(item)
        if self.tree.identify_row(event.y, pinned=True) == COVER:  # cambiarla, como «Portada…» de «Editar datos»
            self.choose_cover()

    def shortcut(self, kind):
        """Atajo (KEYS) sobre la fila seleccionada; se ignora si ese tipo no vale para la fila (C en una
        ilustración, D en una que no es doble)."""
        selected = self.tree.selection()
        if not selected:
            return
        item = selected[0]
        if kind in self.cycle(item) and kind != self.tree.set(item, "inc"):
            self.set_kind(item, kind)
            self.update_reviewed()
            self.update_preview()
            if kind == CUT:
                self.status.setText(f"Quitado: «{self.tree.set(item, 'title')}» · Ctrl+Z para deshacer")

    def goto_chapter(self):
        """Ctrl+G: salta a una fila de la lista filtrando por su título (los atajos de una letra impiden escribir en
        la lista directamente)."""
        if not self.book:
            return
        self.close_tools(["goto_window"])
        win, column = self.dialog("Ir al capítulo")
        win.resize(*theme.DIALOG["s"])
        entry = QLineEdit(placeholderText="Filtrar capítulos por título…")
        entry.setClearButtonEnabled(True)
        listing = QListWidget()
        listing.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        listing.setTextElideMode(Qt.TextElideMode.ElideRight)
        rows = [(iid, self.tree.set(iid, "title")) for iid in self.tree.get_children()]
        folded = [(iid, title, convert._fold(title)) for iid, title in rows]

        def accept():
            current = listing.currentItem()
            if current is None:
                return
            iid = current.data(Qt.ItemDataRole.UserRole)
            win.close()
            if self.tree.exists(iid):
                self.tree.selection_set(iid)
                self.tree.see(iid)
                self.tree.setFocus()

        go_btn = _button("Ir", accept, "primary")

        def refill(query=""):
            needle = convert._fold(query.strip())
            listing.clear()
            for iid, title, key in folded:
                if not needle or needle in key:
                    item = QListWidgetItem(title)
                    item.setData(Qt.ItemDataRole.UserRole, iid)
                    listing.addItem(item)
            if listing.count():
                listing.setCurrentRow(0)
            go_btn.setEnabled(listing.count() > 0)

        def move_in_list(event):
            if event.type() == QEvent.Type.KeyPress and event.key() in (Qt.Key.Key_Down, Qt.Key.Key_Up) and listing.count():
                step = 1 if event.key() == Qt.Key.Key_Down else -1
                listing.setCurrentRow(max(0, min(listing.count() - 1, listing.currentRow() + step)))
                return True
            return False

        qtk.watch(entry, move_in_list)
        entry.textChanged.connect(refill)
        entry.returnPressed.connect(accept)
        listing.itemDoubleClicked.connect(lambda _: accept())
        QShortcut(QKeySequence(Qt.Key.Key_Return), listing, accept, context=Qt.ShortcutContext.WidgetShortcut)
        QShortcut(QKeySequence(Qt.Key.Key_Enter), listing, accept, context=Qt.ShortcutContext.WidgetShortcut)
        column.addWidget(entry)
        column.addWidget(listing, 1)
        column.addLayout(_row(1, go_btn, _button("Cancelar", win.close)))
        refill()
        win.parts = {"entry": entry, "list": listing, "go": accept, "go_btn": go_btn}
        self.goto_window = win
        win.show()
        entry.setFocus()

    def edit_title(self, item):
        if self.is_image(item) or self.is_break(item):  # el nombre de una ilustración o un separador no se edita
            return
        self.tree.see(item)
        x, y, w, h = self.tree.bbox(item, "title")
        entry = QLineEdit(self.tree.set(item, "title"), self.tree.viewport())
        entry.setGeometry(x, y, w, max(h, entry.sizeHint().height()))
        entry.selectAll()
        entry.show()
        entry.setFocus()
        state = {"open": True}

        def save():
            if not state["open"]:  # ya cerrado por otro camino (scroll, Intro, Esc)
                return
            text = entry.text().strip()
            if text and text != self.tree.set(item, "title"):
                self.remember([self.row_state(item)])
                self.tree.set(item, "title", text)
            close()
            self.update_preview()

        def close():
            state["open"] = False
            entry.deleteLater()
            self.editor_save = None
            self.tree.setFocus()

        self.editor_save = save
        entry.editingFinished.connect(save)  # Intro o perder el foco
        QShortcut(QKeySequence("Escape"), entry, close, context=Qt.ShortcutContext.WidgetShortcut)
        self.title_entry = entry

    def on_scroll(self):
        # El cuadro de edición está colocado sobre una fila: si la lista se desplaza, se guarda y se cierra.
        if self.editor_save:
            self.editor_save()

    def generate(self):
        folder = self.settings.get("out_folder") or ""
        chosen = filedialog.asksaveasfilename(filetypes=[("EPUB", "*.epub")],
                                              initialdir=folder if folder and Path(folder).is_dir() else self.pdf.parent,
                                              initialfile=_epub_name(self.out_name(), self.kepub_var.get()))
        out = _epub_name(chosen, self.kepub_var.get())  # sin extensión, o .kepub.epub para el Kobo
        if not chosen or not qtk.confirm_name(chosen, out):
            return
        if Path(out).resolve() == Path(self.pdf).resolve():  # el EPUB abierto: se lee mientras se escribe
            messagebox.showerror("Generar EPUB", "Ese es el EPUB original: elige otro nombre.")
            return
        chapters, removed, breaks = self.prepare_output()
        self.status.setText("Generando EPUB…")
        self.run(_write_checked, (self.book, chapters, out, removed, self.write_options(breaks)),
                 lambda problems: self.saved(out, problems), report=True, busy="Generando EPUB…",
                 partial=[convert.partial_path(out)])

    def fill_pdf_menu(self):
        """«PDF ▾»: el tamaño preferido (Opciones → PDF) primero."""
        labels = {"A5": "A5, para leer o imprimir", "e-reader 6″": "e-reader 6″", "A4": "A4"}
        preferred = self.pdf_size_var.get()
        self.pdf_menu.clear()
        for size in sorted(labels, key=lambda s: s != preferred):
            mark = " (preferido)" if size == preferred else ""
            self.pdf_menu.addAction(f"Generar PDF ({labels[size]}){mark}…", lambda size=size: self.generate_pdf(size))

    def generate_pdf(self, size):
        """«PDF ▾»: el libro maquetado en PDF al tamaño elegido (convert.PDF_SIZES), con las opciones del EPUB."""
        if not self.book:
            return
        chosen = filedialog.asksaveasfilename(filetypes=[("PDF", "*.pdf")], initialdir=self.pdf.parent,
                                              initialfile=f"{_out(self.pdf).name} ({size}).pdf")
        out = chosen if chosen.lower().endswith(".pdf") else chosen + ".pdf"
        if not chosen or not qtk.confirm_name(chosen, out):
            return
        if Path(out).resolve() == Path(self.pdf).resolve():  # mismo nombre que el original: lo pisaría
            messagebox.showerror("Generar PDF", "Ese es el PDF original: elige otro nombre.")
            return
        chapters, removed, breaks = self.prepare_output()
        self.status.setText(f"Generando PDF {size}…")
        options = {**self.write_options(breaks), "whole_words": self.whole_words_var.get()}  # solo el PDF
        self.run(_write_pdf, (self.book, chapters, out, removed, options, size),
                 lambda problems: self.saved(out, problems), report=True, busy="Maquetando el PDF…",
                 partial=[convert.partial_path(out)])

    def prepare_output(self):
        """Los datos de la ventana al libro y la revisión guardada antes de generar: (capítulos, quitados, separadores)."""
        for name in BOOK_FIELDS:
            if hasattr(self, f"{name}_var"):
                setattr(self.book, name, getattr(self, f"{name}_var").get().strip())
        self.book.title = self.book.title or self.pdf.stem
        self.book.description = self.description
        if self.cover_choice and self.cover_choice[0] == "text":  # con el título y la serie de ahora
            self.book.cover = convert.text_cover(self.book)
        self.save_review()
        return _plan(self.book, self.rows())

    def separator_changed(self, parent=None):
        """«Icono propio»: la imagen que se elija (PNG o JPG), sin su fondo y hecha icono (convert.trace_svg). Sin
        imagen ni icono de antes, vuelve el separador de antes."""
        if self.separator_var.get() == "Icono propio":
            path = filedialog.askopenfilename(filetypes=[("Imagen", "*.png *.jpg *.jpeg")], title="Imagen del separador",
                                              parent=parent or self.root)
            svg = convert.trace_svg(Path(path).read_bytes()) if path and Path(path).is_file() else ""
            if path and not svg:
                messagebox.showwarning("Icono propio", "No se encontró ninguna figura en la imagen. Usa una con el "
                                       "fondo liso o transparente.", parent=parent or self.root)
            if svg:
                self.separator_icon_var.set(svg)
            elif not self.separator_icon_var.get():
                self.separator_var.set(self.separator_before)
        self.separator_before = self.separator_var.get()
        self.update_preview()

    def out_name(self):
        """Nombre que propone «Generar EPUB» (Opciones → Salida): el del PDF, el título o «Serie - Volumen N»."""
        how = self.settings.get("out_name", OUT_NAMES[0])
        title, series, volume = (self.title_var.get().strip(), self.series_var.get().strip(),
                                 self.volume_var.get().strip())
        name = (title if how == OUT_NAMES[1] else f"{series} - Volumen {volume}" if how == OUT_NAMES[2] and series
                and volume else "")
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", name).strip(" .")  # lo que Windows no deja en un nombre
        return name or _out(self.pdf).name

    def write_options(self, breaks=()):
        """Opciones de write_epub según la ventana (ver _write_options)."""
        state = {name: var.get() for name, var in self.fields().items()}
        state["replacements"], state["alts"] = self.replacements, self.alts
        return _write_options(state, breaks)

    def saved(self, out, problems=(), of_book=True):
        """El EPUB o PDF out está escrito. of_book=False (el recopilatorio): no es el libro abierto, y sus avisos y
        su versión automática no van en él."""
        self.progress.setValue(0)  # la barra llena se quedaba tras el aviso de guardado
        self.status.setText(f"Guardado: {Path(out).name}" + (" (con avisos)" if problems else ""))
        if not of_book:
            self.result_dialog(out, problems, of_book=False)
            return
        self.last_problems = list(problems)
        self.save_review()  # el panel de serie muestra los avisos del último EPUB
        kind = "PDF" if str(out).lower().endswith(".pdf") else "EPUB"
        self.add_version(f"{kind} generado · {Path(out).name}", auto=True)  # lo publicado, para compararlo luego
        self.result_dialog(out, problems)

    def sync_device(self):
        """La vista previa en el aparato del perfil (PROFILE_DEVICES), sin tocar los valores del perfil: el usuario
        pudo cambiarlos. «Personalizado» y los perfiles sin aparato dejan el que había."""
        device = PROFILE_DEVICES.get(self.profile_var.get())
        if device and self.device_var.get() != device:
            self.device_var.set(device)

    def dialog(self, title, modal=False, parent=None):
        """Ventana secundaria con su columna; sin modal, la principal sigue usable (como Toplevel). parent: otra
        ventana encima de la que debe salir (el editor, que es modal)."""
        win = Dialog(parent or self.root)
        win.setWindowTitle(title)
        win.setModal(modal)
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        column = QVBoxLayout(win)
        m = theme.SPACE["section"]
        column.setContentsMargins(m, m, m, m)
        column.setSpacing(theme.SPACE["pad"])
        return win, column

    def show_late(self, win, name):
        """Muestra win, el resultado de un trabajo que tardó, sin quitar el foco a la herramienta que se abrió
        mientras tanto: Ortografía salía encima de «Página de personajes» y se llevaba lo que se escribía."""
        busy = QApplication.activeWindow()
        win.show()
        if busy is not None and busy is not self.root and busy is not win and busy.isVisible():
            busy.raise_()
            busy.activateWindow()
            self.status.setText(f"{name} lista: está detrás de «{busy.windowTitle()}»")

    def result_dialog(self, out, problems=(), of_book=True):
        """Tras generar: dónde quedó, cuánto pesa, qué avisos dio la revisión y, sin buscarlo, abrirlo, abrir
        su carpeta, copiarlo al lector o enviarlo al Kindle. Un solo diálogo (antes eran dos seguidos).
        of_book=False (recopilatorio, carpeta): no es el libro abierto, así que no lleva su informe de calidad."""
        problems = list(problems or ())
        is_pdf = str(out).lower().endswith(".pdf")
        path = Path(out)
        full = str(path)  # el diálogo de guardar la da con «/»: en Windows, como en el Explorador
        is_file, kindle = path.is_file(), self.profile_var.get() == "Kindle" and not is_pdf
        win, column = self.dialog("PDF listo" if is_pdf else "EPUB guardado con avisos" if problems else "EPUB listo")
        win.setMinimumWidth(theme.DIALOG["s"][0])
        # check_epub solo dice si el EPUB abre bien: «Revisado: sin problemas» se leía como «el libro está bien»
        heading = _label("PDF maquetado." if is_pdf else "La revisión encontró avisos" if problems
                         else "EPUB válido: los lectores lo abrirán." if is_file else "Conversión terminada.",
                         "warn" if problems else "title")
        column.addWidget(heading)
        name = path.name or full
        folder = str(path.parent) if path.name and path.parent != path else ""
        tail = []
        if is_file:
            size = path.stat().st_size
            tail.append(_size_text(size))
            if kindle and size > KINDLE_MAIL:
                tail.append("Pasa de 50 MB: por correo no llega al Kindle; usa la web de Send to Kindle (hasta 200 MB).")
        # Nombre arriba y carpeta recortada al ancho del diálogo debajo: la ruta larga no estira la ventana
        info = _label("\n".join([name] + tail), "muted")
        info.setToolTip(full)
        info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(info)
        if is_file and not is_pdf and not problems and of_book and self.book:
            # Lo pendiente del libro, con el texto de la barra de abajo y una vía directa al informe
            quality = _quality_summary([i for i in self.quality_report() if _issue_key(i) not in self.ignored])
            if quality:
                column.addLayout(_row(_label(f"Informe de calidad: {quality}", "muted"), 1,
                                      _button("Ver informe", self.quality)))
        if problems:
            found = QPlainTextEdit("\n".join(problems[:15]) + ("\n…" if len(problems) > 15 else ""))
            found.setReadOnly(True)
            found.setMinimumSize(560, 120)
            column.addWidget(found)
        # Accesibilidad aparte: el libro abre igual, son avisos para lectores de pantalla (alt, lang, role)
        try:
            access = convert.check_accessibility(out) if is_file and not is_pdf else []
        except (zipfile.BadZipFile, OSError):
            access = []  # lo que no es un zip ya lo dice check_epub en «problems»
        if access:
            listing = QPlainTextEdit("\n".join(access))
            listing.setReadOnly(True)
            listing.setMinimumSize(560, 100)
            listing.hide()
            show = _button("Ver", lambda: (listing.setVisible(listing.isHidden()),
                                           show.setText("Ocultar" if listing.isVisible() else "Ver")))
            column.addLayout(_row(_label(f"Accesibilidad: {len(access)} aviso{'s' if len(access) > 1 else ''} "
                                         "para lectores de pantalla", "muted"), 1, show))
            column.addWidget(listing)
        left, right = [], []
        if is_file:
            right.append(_button("Abrir PDF" if is_pdf else "Abrir EPUB", lambda: self.open_external(out, win),
                                 "primary"))
        left.append(_button("Abrir carpeta", lambda: self.open_external(out, win, folder=True)))
        if is_file:
            left.append(_button("Enviar al móvil…", lambda: self.send_to_phone(out)))
            for root, label in _drives():
                if _reader_kind(root) == "kindle" and not is_pdf:  # el Kindle no lee EPUB por USB: Send to Kindle
                    kindle = True
                    column.addWidget(_label(f"{label} ({root[:2]}) es un Kindle: no lee EPUB por USB. "
                                            "Usa «Enviar a Kindle…».", "muted"))
                    continue
                left.append(_button(f"Copiar a {label} ({root[:2]})", lambda r=root: self.copy_to(out, r, win)))
            if kindle:
                left.append(_button("Enviar a Kindle…", lambda: self.send_to_kindle(out, win)))
            # Calibre y EPUBCheck en «Más» para no juntar seis botones en una sola fila
            more_menu = QMenu(win)
            more_menu.setToolTipsVisible(True)
            if _calibre():
                more_menu.addAction("Añadir a Calibre", lambda: self.add_to_calibre(out))
            if not is_pdf:
                check = more_menu.addAction("Validar con EPUBCheck", lambda: self.validate_epub(out))
                check.setToolTip("El validador oficial de EPUB del W3C: lo que aceptan las tiendas y los lectores exigentes")
            if more_menu.actions():
                left.append(_menu_button("Más", more_menu))
        right.append(_button("Cerrar", win.close))
        column.addLayout(_row(*left, 1, *right))

        def fit_info():
            metrics = (info if win.isVisible() else self.root).fontMetrics()
            base_w = win.width() if win.isVisible() else max(theme.DIALOG["s"][0], win.sizeHint().width())
            room = max(200, base_w - 2 * theme.SPACE["section"])
            elided = metrics.elidedText(folder, Qt.TextElideMode.ElideMiddle, room) if folder else ""
            text = "\n".join([name] + ([elided] if elided else []) + tail)
            if info.text() != text:
                info.setText(text)

        fit_info()
        qtk.watch(win, lambda e: e.type() in (QEvent.Type.Show, QEvent.Type.Resize) and (fit_info() or False))
        win.show()
        fit_info()
        self.result_window = win

    def validate_epub(self, out):
        """«Validar con EPUBCheck»: necesita Java; el programa se descarga una vez si el usuario quiere."""
        if not shutil.which("java"):
            messagebox.showinfo("EPUBCheck", "EPUBCheck necesita Java, que no está instalado en este equipo.\n\n"
                                "Instálalo gratis desde java.com y vuelve a pulsar «Validar con EPUBCheck».")
            return
        jar = _epubcheck_jar()
        if not jar.is_file():
            if messagebox.askyesno("EPUBCheck", "EPUBCheck es el validador oficial de EPUB del W3C. Hay que "
                                   "descargarlo una vez (33 MB, desde GitHub).\n\n¿Descargarlo ahora?"):
                self.run(_download_epubcheck, (str(sidefiles.SETTINGS.parent),), lambda _: self.validate_epub(out),
                         busy="Descargando EPUBCheck…")
            return
        self.status.setText("Validando con EPUBCheck…")
        self.run(_epubcheck, (str(jar), str(out)), lambda found: self.show_epubcheck(out, found),
                 busy="Validando con EPUBCheck…")

    def show_epubcheck(self, out, found):
        """Lo que dijo EPUBCheck: errores y advertencias con su archivo, o que el EPUB cumple el estándar."""
        errors = sum(level.startswith("Error") for level, _, _ in found)
        self.status.setText(f"EPUBCheck: {convert.counted(errors, 'error', 'errores')}, "
                            f"{convert.counted(len(found) - errors, 'advertencia')}")
        win, column = self.dialog("EPUBCheck")
        column.addWidget(_label(Path(out).name, "muted"))
        if not found:
            column.addWidget(_label("Sin errores ni advertencias: el EPUB cumple el estándar.", "title"))
        else:
            column.addWidget(_label(f"{convert.counted(errors, 'error', 'errores')} · "
                                    f"{convert.counted(len(found) - errors, 'advertencia')}", "warn" if errors else "title"))
            table = qtk.RowList(("level", "where", "message"), {"level": "Gravedad", "where": "Dónde",
                                                                "message": "Mensaje"}, {"level": 110, "where": 200})
            for n, row in enumerate(found):
                table.insert("", "end", iid=str(n), values=row)
            table.setMinimumSize(760, 260)
            column.addWidget(table, 1)
        column.addLayout(_row(1, _button("Cerrar", win.close, "primary")))
        win.show()
        self.epubcheck_window = win

    def copy_to(self, out, root, win):
        """Copia el EPUB al lector, en Books/ si la tiene, en el proceso de trabajo (USB lento)."""
        folder = Path(root) / "Books" if (Path(root) / "Books").is_dir() else Path(root)
        if self.run(shutil.copy2, (str(out), str(folder)),
                    lambda dest: (_record_send(out, "USB"), messagebox.showinfo("Copiado", f"EPUB copiado en:\n{dest}")),
                    busy="Copiando…"):
            win.close()

    def send_to_phone(self, out, ip=None):
        """Sirve el EPUB a la red local y muestra su QR: el móvil lo descarga sin cable. Al cerrar la
        ventana se apaga el servidor. ip: solo para las pruebas (127.0.0.1 no es una red local)."""
        if not ip and _lan_ip().startswith("127."):
            messagebox.showerror("Enviar al móvil", "No hay red local: conecta el equipo a la Wi-Fi.")
            return
        ip = ip or _lan_ip()
        try:
            server = _serve(out, ip)
        except OSError as e:
            messagebox.showerror("Enviar al móvil", f"No se pudo enviar: {e.strerror or e}")
            return
        url = f"http://{ip}:{server.server_port}{server.path}"
        png = io.BytesIO()
        segno.make(url).save(png, kind="png", scale=8, border=4)
        pixmap = QPixmap()
        pixmap.loadFromData(png.getvalue(), "PNG")
        win, column = self.dialog("Enviar al móvil")
        qr = QLabel()
        qr.setPixmap(pixmap)
        qr.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(qr)
        link = _label(url, "title")
        link.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(link)
        column.addWidget(_label("Escanea el código con el móvil conectado a la misma Wi-Fi, o escribe la dirección\n"
                                "en su navegador. Si Windows pregunta en el Firewall, permite el acceso.\n"
                                f"Al cerrar esta ventana, o a los {SEND_MINUTES} minutos, deja de enviarse.", "muted"))
        column.addLayout(_row(1, _button("Cerrar", win.close, "primary")))
        win.finished.connect(lambda _: (server.shutdown(), server.server_close(),
                                        server.downloaded and _record_send(out, "Wi-Fi")))
        win.show()
        qtk.after(SEND_MINUTES * 60_000, lambda: shiboken6.isValid(win) and win.isVisible() and win.close())
        self.phone_window = win, server

    def add_to_calibre(self, out):
        """calibre.exe con un libro lo añade a su biblioteca, también si Calibre ya está abierto."""
        try:
            subprocess.Popen([_calibre(), str(out)])
        except OSError as e:
            messagebox.showerror("Añadir a Calibre", f"No se pudo abrir Calibre: {e.strerror or e}")
            return
        _record_send(out, "Calibre")
        self.status.setText("Enviado a Calibre: lo añade a su biblioteca.")

    def send_to_kindle(self, out, win):
        """Send to Kindle no tiene API pública: se abre su web y el archivo, seleccionado, para arrastrarlo."""
        webbrowser.open("https://www.amazon.com/sendtokindle")
        _record_send(out, "Kindle (web)")  # la web de Amazon no confirma el envío: se apunta al abrirla
        self.open_external(out, win, folder=True)

    def open_external(self, path, win=None, folder=False):
        # Making Magic: Windows y los visores (Foxit) no abren una ruta de MAX_PATH o más; daban «no se encuentra»
        target, long_path = Path(path), len(str(path)) >= MAX_PATH
        try:
            if folder:
                # con ruta larga, «/select» tampoco encuentra el archivo: la carpeta a secas
                args = ([EXPLORER, str(target.parent)] if long_path and target.is_file()
                        else [EXPLORER, f"/select,{target}"] if target.is_file() else [EXPLORER, str(target)])
                subprocess.Popen(args)
            else:
                os.startfile(path)
        except OSError as e:
            if long_path and target.exists():
                if messagebox.askyesno(
                        "No se pudo abrir",
                        f"El archivo se guardó bien, pero su ruta tiene {len(str(path))} caracteres y Windows no "
                        f"abre archivos con rutas de {MAX_PATH} o más: los lectores de PDF y EPUB tampoco lo abren ahí.\n\n"
                        f"{path}\n\nMuévelo a una carpeta más corta o acorta su nombre. ¿Abrir su carpeta?"):
                    subprocess.Popen([EXPLORER, str(target.parent)])
            else:
                messagebox.showerror("Error", f"No se pudo abrir:\n{path}\n\n{e}")
        if win is not None:
            win.close()

    def load_settings(self):
        """Preferencias de la sesión anterior: opciones, tema, última carpeta y PDF recientes."""
        try:
            self.settings = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8"))
            if not isinstance(self.settings, dict):
                raise ValueError
        except (OSError, ValueError):
            self.settings = {}
        defaults = self.settings.get("defaults")
        if not isinstance(defaults, dict):  # ajustes de antes: las opciones de libro iban en la raíz
            defaults = {key: self.settings[key] for key in options.BOOK_KEYS if key in self.settings}
        self.settings["defaults"] = {key: value for key, value in defaults.items()
                                     if key in self.factory and _same_type(value, self.factory[key])}
        if self.settings["defaults"].get("profile") == "Celular":  # nombre anterior unificado en «Móvil»
            self.settings["defaults"]["profile"] = "Móvil"
        if self.settings.get("device") == "Celular":
            self.settings["device"] = "Móvil"
        if not isinstance(self.settings.get("translate"), dict):
            self.settings["translate"] = {}
        self.settings_base = json.loads(json.dumps(self.settings))  # lo leído: save_settings mezcla con otra ventana
        self.apply_state(self.new_book_options())
        self.echoes_var.set(self.settings.get("echoes") is True)
        if self.settings.get("device") in DEVICES:
            self.device_var.set(self.settings["device"])
        self.dark_var.set(self.settings.get("dark") is True)
        chosen = self.settings.get("theme")
        self.theme_var.set(chosen if chosen in theme.CHOICES else "Sistema")
        self.fill_recent()

    def option_choices(self):
        """Valores de las listas de «Opciones»."""
        return {"editor_undo": list(UNDO_SCOPES), "editor_side": list(EDITOR_SIDES),
                "profile": list(PROFILES), "lang": LANGUAGES, "pdf_size": list(convert.PDF_SIZES),
                "theme": theme.CHOICES, "device": list(DEVICES), "note_style": list(convert.NOTE_STYLES),
                "heading_font": convert.HEADING_FONT_CHOICES + [HEADING_OWN], "box_style": list(convert.BOX_STYLES),
                # lo de la barra de abajo que pide algo más (un archivo, un texto) se queda en ella
                "style": ([convert.ORIGINAL] if self.book and self.book.origin else []) + list(convert.STYLES),
                "separator": [c for c in convert.SEPARATOR_CHOICES if c != "Icono propio"],
                "font": [c for c in FONT_CHOICES if c != "Otra…"], "accent": list(theme.ACCENTS),
                "ui_font": list(theme.UI_SIZES), "out_name": OUT_NAMES}

    def app_factory(self):
        """Lo de «La aplicación» como viene de fábrica: para «Restablecer» en Opciones."""
        return {**EDITOR_DEFAULTS, **copy.deepcopy(APP_DEFAULTS), "theme": "Sistema", "device": list(DEVICES)[0],
                "dark": False, "echoes": False, "watch": ""}

    @staticmethod
    def quality_kinds():
        """[(tipo, título, gravedad)] de cada aviso del informe, para Opciones → Informe de calidad. Los ecos tienen
        su casilla aparte."""
        return [k for k in convert.QUALITY_KINDS if k[0] != "echo"] + [
            ("comment", "Comentario del revisor", "Revisar"), ("toc", "Falta un capítulo del índice", "Revisar"),
            ("toc-extra", "Capítulo que no está en el índice", "Menor")] + grammar.KINDS

    @staticmethod
    def quality_levels():
        return {level: LEVEL_PLURAL[level] for level in convert.LEVELS}

    def open_options(self, category=None, scope=None, on_close=None):
        """«Opciones»: en category, o en la última vista. Sin libro abierto abre en «Libros nuevos» y «La aplicación»."""
        self.options_window = options.OptionsDialog(self, self.option_choices(), PROFILES,
                                                    category or (self.settings.get("options_page") if self.book else None),
                                                    scope, on_close)
        return self.options_window

    def app_values(self):
        """Lo de «La aplicación» en Opciones, copiado: se edita sin tocar nada hasta Aceptar."""
        return {"theme": self.theme_var.get(), "device": self.settings.get("device", self.device_var.get()),
                "dark": self.settings.get("dark") is True, "echoes": self.echoes_var.get(), "watch": self.watch,
                "translate": copy.deepcopy(self.settings.get("translate") or {}),
                **{key: self.settings.get(key, value) for key, value in EDITOR_DEFAULTS.items()},
                **{key: copy.deepcopy(self.settings.get(key, value)) for key, value in APP_DEFAULTS.items()},
                "words": list(self.words) if self.book else None}  # el diccionario del libro (y su serie)

    def accept_options(self, defaults, values):
        """Aceptar en Opciones: «Libros nuevos» y la aplicación a ajustes.json, el libro a su revisión."""
        self.settings["defaults"] = dict(defaults)
        self.settings.update(device=values["device"], dark=values["dark"], echoes=values["echoes"])
        self.settings.update({key: values[key] for key in EDITOR_DEFAULTS})  # el editor abierto los lee al usarlos
        look = (self.settings.get("accent"), self.settings.get("ui_font"))
        report = (self.settings.get("quality_off"), self.settings.get("quality_levels"))
        self.settings.update({key: values[key] for key in APP_DEFAULTS})
        if values.get("words") is not None and self.book:
            self.words = list(values["words"])
        if look != (values["accent"], values["ui_font"]):
            self.apply_theme()
        if report != (values["quality_off"], values["quality_levels"]):
            self.update_quality()
        translation = self.settings.setdefault("translate", {})
        translation.clear()  # el mismo dict: Traducir, si está abierto, lo tiene y ve lo nuevo
        translation.update(values["translate"])
        open_translation = getattr(self, "translate_window", None)
        if open_translation and shiboken6.isValid(open_translation) and hasattr(open_translation, "parts"):
            open_translation.parts["reload"]()  # Traducir abierto: el motor y la clave nuevos, no los de antes
        if values["echoes"] != self.echoes_var.get():
            self.echoes_var.set(values["echoes"])
            self.update_quality()
        if values["theme"] != self.theme_var.get():
            self.theme_var.set(values["theme"])
            self.apply_theme()
        if values["watch"] != self.watch:
            self.set_watch(values["watch"])
        self.save_settings()
        self.save_review()

    def restore_options(self, book, values):
        """Cancelar en Opciones: el libro y el tema vuelven a como estaban al abrirla."""
        fields = self.fields()
        changed = [key for key, value in book.items() if fields[key].get() != value]
        for key in changed:
            fields[key].set(book[key])
        look = {key: values[key] for key in ("accent", "ui_font")}  # se ven al elegirlos: Cancelar los devuelve
        if self.theme_var.get() != values["theme"] or any(self.settings.get(k) != v for k, v in look.items()):
            self.theme_var.set(values["theme"])
            self.settings.update(look)
            self.apply_theme()
        if changed and self.book:
            self.update_preview()

    def ask_folder(self):
        return filedialog.askdirectory(initialdir=self.settings.get("folder"), title="Carpeta que vigilar")

    def ask_font_file(self):
        return filedialog.askopenfilename(filetypes=[("Fuente", "*.ttf *.otf")])

    def font_changed(self):
        """«Otra…» pide un archivo de fuente; sin elegir ninguno, se queda la letra de antes."""
        if self.font_var.get() == "Otra…":
            path = self.ask_font_file()
            if path:
                self.font_file_var.set(path)
                self.show_font(Path(path).name)
            self.font_var.set(Path(path).name if path else self.font_last)
        self.font_last = self.font_var.get()
        self.update_preview()

    def show_font(self, name):
        """Pone la fuente propia en el combo, antes de «Otra…», y la deja elegida."""
        if self.font_box.findText(name) < 0:
            self.font_box.insertItem(self.font_box.count() - 1, name)
        self.font_box.setCurrentText(name)

    def offer_original(self, epub):
        """«Original» en el desplegable de estilo solo con un EPUB de entrada (con un PDF no hay aspecto original)."""
        at = self.style_box.findText(convert.ORIGINAL)
        if epub and at < 0:
            self.style_box.insertItem(0, convert.ORIGINAL)
        elif not epub and at >= 0:
            if self.style_var.get() == convert.ORIGINAL:
                self.style_var.set("Clásico")
            self.style_box.removeItem(at)
        self.style_box.setCurrentText(self.style_var.get())

    def new_book_options(self):
        """Opciones con las que abre un libro sin revisión ni serie: «Libros nuevos» sobre los valores de fábrica."""
        options = {**self.factory, **self.settings.get("defaults", {})}
        options["separator"] = convert.separator_choice(options.get("separator", ""))  # «Original del PDF» de antes
        return options

    def save_settings(self):
        self.settings["theme"] = self.theme_var.get()
        # Con dos ventanas, la que guardaba borraba lo que la otra había cambiado (Recientes, opciones, carpeta
        # vigilada): de lo que hay en disco se toma lo que esta no tocó desde que lo leyó
        base = getattr(self, "settings_base", None)
        try:
            disk = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8")) if base is not None else None
        except (OSError, ValueError):
            disk = None
        if isinstance(disk, dict):
            for key, value in disk.items():
                if self.settings.get(key) == base.get(key) and value != base.get(key):
                    self.settings[key] = value
        try:
            sidefiles.SETTINGS.parent.mkdir(parents=True, exist_ok=True)
            sidefiles.write_json(sidefiles.SETTINGS, self.settings)
        except OSError:
            pass  # sin preferencias guardadas la próxima vez; nada más
        self.settings_base = json.loads(json.dumps(self.settings))

    def fill_recent(self):
        """Menú «Recientes» y, en la pantalla vacía, una tarjeta por tomo: portada, nombre, PDF o EPUB, estado y
        fecha de la última revisión."""
        self.recent_menu.clear()
        self.recent_list.clear()
        recent = [p for p in self.settings.get("recent", []) if isinstance(p, str)]
        for path in recent:
            self.recent_menu.addAction(Path(path).name, lambda p=path: self.open_path(p))
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, path)
            item.setToolTip(path)
            card = self.recent_card(path)
            # Ancho 0: Qt encaja la tarjeta al viewport y el título largo se recorta antes del distintivo PDF/EPUB
            item.setSizeHint(QSize(0, card.sizeHint().height()))
            self.recent_list.addItem(item)
            self.recent_list.setItemWidget(item, card)
        missing = [(p, str(_thumb_path(p))) for p in recent if p not in self.thumbs_tried and Path(p).is_file()
                   and not _thumb_path(p).is_file()]
        if missing and self.recent_thumbs is None:
            self.thumbs_tried.update(p for p, _ in missing)  # un archivo que no da miniatura no se reintenta
            self.recent_thumbs = _start_thumbs(missing)
            if self.recent_thumbs:
                qtk.after(300, self.wait_thumbs)
        self.recent_list.setVisible(bool(recent))
        self.recent_empty.setVisible(not recent)
        if not recent:
            self.recent_menu.addAction("(ninguno)").setEnabled(False)

    def recent_card(self, path):
        """Tarjeta de un tomo reciente. La portada es la miniatura guardada al abrirlo (save_thumb): abrir cada PDF
        al arrancar para sacarla sería lento."""
        path, colors = Path(path), theme.colors(self.dark)
        found = path.is_file()
        status = _volume_status(path) if found else "No se encuentra"
        color = {"EPUB generado": colors["ok"], "Sin empezar": colors["muted"], "No se encuentra": colors["warn"]}.get(
            status, theme.level_colors(self.dark)["Revisar"])
        card = QWidget()
        thumb = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
        thumb.setFixedSize(44, 62)
        pixmap = QPixmap(str(_thumb_path(path))) if _thumb_path(path).is_file() else QPixmap()
        if pixmap.isNull():
            thumb.setText(theme.ICONS["doc"])
            thumb.setStyleSheet(f"font-size: 20pt; background: {colors['base']}; border: 1px solid {colors['line']};")
        else:
            thumb.setPixmap(pixmap.scaled(44, 62, Qt.AspectRatioMode.KeepAspectRatio,
                                          Qt.TransformationMode.SmoothTransformation))
        name = StatusLabel(path.stem)
        name.setToolTip(str(path))
        bold = QFont(name.font())
        bold.setWeight(QFont.Weight.DemiBold)
        name.setFont(bold)
        # Maximum + minimumSizeHint ancho 0: pegado al distintivo en títulos cortos y recortado con «…» en los largos
        name.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        kind = QLabel("EPUB" if path.suffix.lower() == ".epub" else "PDF")  # Maryoku 01: el PDF y su EPUB, no repetidos
        kind.setStyleSheet(f"color: {colors['muted']}; border: 1px solid {colors['line']}; border-radius: 3px; "
                           "padding: 0 4px; font-size: 8pt;")
        kind.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        when = ""
        if found and _review_path(path).is_file():
            when = f" · revisado el {datetime.fromtimestamp(_review_path(path).stat().st_mtime):%d/%m/%Y}"
        state = QLabel(f'<span style="color:{color}">●</span> {html.escape(status)}{when}')
        state.setObjectName("muted")
        state.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addLayout(_row(name, kind, 1, spacing=6))
        texts.addWidget(state)
        texts.addStretch(1)
        layout = _row(thumb, texts, margins=(6, 6, 10, 6), spacing=10)
        layout.setStretch(1, 1)
        card.setLayout(layout)
        return card

    def wait_thumbs(self):
        """Al acabar las miniaturas, las tarjetas las muestran (si sigue la pantalla de inicio)."""
        if self.closed or self.recent_thumbs is None:
            return
        if self.recent_thumbs.is_alive():
            qtk.after(300, self.wait_thumbs)
            return
        self.recent_thumbs = None
        if self.book is None:
            self.fill_recent()

    def recent_context(self, pos):
        """Clic derecho en un reciente: abrir su carpeta o quitarlo de la lista (el archivo no se toca)."""
        item = self.recent_list.itemAt(pos)
        path = item.data(Qt.ItemDataRole.UserRole) if item else None
        if not path:
            return
        menu = QMenu(self.recent_list)
        menu.addAction("Abrir carpeta", lambda: self.open_external(path, folder=True)).setEnabled(Path(path).exists())
        menu.addAction("Quitar de recientes", lambda: self.forget_recent(path))
        menu.popup(self.recent_list.viewport().mapToGlobal(pos))
        self.recent_popup = menu

    def forget_recent(self, path):
        self.settings["recent"] = [p for p in self.settings.get("recent", []) if p != path]
        self.save_settings()
        self.fill_recent()

    def save_thumb(self):
        """Miniatura de la portada del libro abierto para su tarjeta de recientes."""
        if not (self.book and self.pdf and self.book.cover):
            return
        image = QImage.fromData(self.book.cover)
        if image.isNull():
            return
        target = _thumb_path(self.pdf)
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            image.scaledToHeight(124, Qt.TransformationMode.SmoothTransformation).save(str(target), "JPG", 85)
        except OSError:
            pass  # sin miniatura, la tarjeta muestra el icono

    def edit_replacements(self):
        if self.raise_tool("replacements_window"):
            return
        win, column = self.dialog("Reemplazos")
        column.addWidget(QLabel("Una regla por línea:  buscar -> reemplazo\nCambia palabras completas en textos y "
                                "títulos. Con «re:» delante, expresión regular (re:Onii-?chan -> Onii-chan; \\1 en el "
                                "reemplazo).\nPasan a los demás tomos de la serie."))
        text = QPlainTextEdit("\n".join(f"{find} -> {new}" for find, new in self.replacements))
        text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        text.setMinimumSize(560, 260)
        column.addWidget(text, 1)
        text.setFocus()

        def bad_rules(rules):
            return [f"{find}: {n}" for find, n in convert.count_matches(self.book or convert.Book("", "", b"", [], []), rules)
                    if isinstance(n, str)]

        def save():
            rules = _parse_replacements(text.toPlainText())
            bad = bad_rules(rules)
            if bad:
                messagebox.showerror("Reemplazos", "Corrige estas reglas:\n" + "\n".join(bad), parent=win)
                return
            self.replacements = rules
            win.close()
            self.update_preview()

        def count():
            """Cuántas veces aplica cada regla en el libro, antes de aceptar."""
            rules = _parse_replacements(text.toPlainText())
            if not self.book or not rules:
                return
            lines = [f"{find}: {n if isinstance(n, str) else convert.counted(n, 'vez', 'veces')}"
                     for find, n in convert.count_matches(self.book, rules)]
            messagebox.showinfo("Coincidencias", "\n".join(lines), parent=win)

        def variants():
            """Propone una regla por cada nombre escrito de varias formas: las otras -> la más usada."""
            groups = convert.name_variants(self.book) if self.book else []
            have = {find for find, _ in _parse_replacements(text.toPlainText())}
            rules = [f"{other} -> {group[0]}" for group in groups for other in group[1:] if other not in have]
            if not rules:
                messagebox.showinfo("Variantes de nombres", "No se encontraron nombres escritos de varias formas.",
                                    parent=win)
                return
            lead = "\n" if text.toPlainText().strip() else ""
            text.setPlainText(text.toPlainText() + f"{lead}# Variantes encontradas: borra las que no sean errores\n"
                              + "\n".join(rules))

        column.addLayout(_row(_button("Buscar variantes de nombres", variants), _button("Contar coincidencias", count),
                              1, _button("Aceptar", save, "primary"), _button("Cancelar", win.close)))
        win.show()
        self.replacements_window = win, text, save

    def edit_glossary(self):
        """Glosario de la serie: los nombres y términos como deben ir. El informe avisa de las formas parecidas."""
        if self.raise_tool("glossary_window"):
            return
        win, column = self.dialog("Glosario")
        column.addWidget(QLabel("Un nombre o término por línea, como debe ir escrito («Emilia», «Reinhard»). El informe "
                                "de calidad avisa\nde las formas parecidas («Emilía», «Reinhart»). Lo que va tras # "
                                "no cuenta. Pasa a los demás tomos de la serie."))
        text = QPlainTextEdit("\n".join(self.glossary))
        text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        text.setMinimumSize(560, 260)
        column.addWidget(text, 1)
        text.setFocus()

        def terms():
            return list(dict.fromkeys(t for t in (line.split("#")[0].strip() for line in text.toPlainText().splitlines())
                                      if t))

        def add_names():
            """Añade los nombres propios de este tomo que salen 5 veces o más y aún no están."""
            have = set(terms())
            names = sorted(((n, f) for f, n in (convert.proper_names(self.book) if self.book else {}).items()
                            if n >= 5 and f not in have), reverse=True)
            if not names:
                messagebox.showinfo("Glosario", "No hay nombres nuevos que salgan 5 veces o más en este tomo.", parent=win)
                return
            lead = "\n" if text.toPlainText().strip() else ""
            text.setPlainText(text.toPlainText() + lead + "\n".join(f"{f}  # {convert.counted(n, 'vez', 'veces')}"
                                                                    for n, f in names))

        def save():
            self.glossary = terms()
            win.close()
            self.update_quality()

        column.addLayout(_row(_button("Añadir nombres de este tomo", add_names), 1,
                              _button("Aceptar", save, "primary"), _button("Cancelar", win.close)))
        win.show()
        self.glossary_window = win, text, save

    def edit_text(self):
        """Abre el editor en la sección de la fila seleccionada (la de su título, si es una ilustración o un
        separador), con el cursor en esa fila."""
        if not self.book:
            return None
        item = (self.tree.selection() or (self.first_row(),))[0]
        if not item:
            return None
        return TextEditor(self, item, *self.section_bounds(int(item)))

    def first_row(self):
        """Fila con la que empieza la vista previa: el primer capítulo, o la primera fila si no hay ninguno."""
        items = self.tree.get_children()
        return next((i for i in items if self.is_title(i) and self.tree.set(i, "inc") == ON), items[0] if items else None)

    def section_heads(self):
        """Títulos que abren sección en el editor: los capítulos. Subtítulos, separadores («ªª») y lo quitado
        quedan dentro del capítulo donde están; lo de antes del primero es el inicio del libro."""
        return [k for k, b in enumerate(self.book.blocks) if b.kind == "heading"
                and self.tree.exists(str(k)) and self.tree.set(str(k), "inc") == ON]

    def section_bounds(self, k):
        """Bloques de la sección del bloque k: de su título (o del principio del libro) al siguiente."""
        heads = self.section_heads()
        start = max((j for j in heads if j <= k), default=0)
        end = min((j for j in heads if j > start), default=len(self.book.blocks))
        return start, end

    def issue_places(self, issues):
        """Dónde está cada aviso, en una pasada por el libro: [(corto, completo)], como «Capítulo 0 · párr. 4» y
        «Capítulo 0: El discípulo… › Lado de Teto · párrafo 4 de 38 · pág. 4». El número de párrafo es el de la
        barra de estado del editor: solo párrafos de texto."""
        blocks, heads = self.book.blocks, set(self.section_heads())
        where, totals, start, sub, n = [], {}, 0, None, 0
        for k, b in enumerate(blocks):
            if k in heads:
                start, sub, n = k, None, 0
            elif b.kind == "heading":
                sub = k
            elif b.kind == "p":
                plain = _plain_fast(b).strip()
                n += bool(plain) and (len(plain) > 24 or not convert.SCENE_BREAK.fullmatch(plain))
            where.append((start, sub, n))
            totals[start] = n
        title_col = self.tree.columns.index("title")
        titles = {}

        def title(j):
            if j not in titles:
                row = self.tree.rows.get(str(j))
                titles[j] = row.text(title_col) if row is not None else _plain_fast(blocks[j])
            return titles[j]

        places = []
        for issue in issues:
            if issue.block is None or issue.block >= len(blocks):
                places.append(("", f"Pág. {issue.page} del PDF: texto que no entró en el libro"))
                continue
            start, sub, n = where[issue.block]
            chapter = title(start) if start in heads else "Inicio del libro"
            short = chapter.split(":")[0].strip() if ":" in chapter else chapter
            if issue.block == start or blocks[issue.block].kind == "heading":
                spot = "el título"
            else:
                spot = f"párrafo {n} de {totals[start]}"
            places.append((f"{short} · " + (f"párr. {n}" if spot.startswith("párrafo") else "título"),
                           chapter + (f" › {title(sub)}" if sub is not None and sub != issue.block else "")
                           + f" · {spot} · pág. {issue.page}"))
        return places

    def edit_issue(self, issue):
        """Abre el editor en el aviso: su capítulo, su párrafo y el trozo exacto elegido, con su barra."""
        if not self.book:
            return None
        if issue.block is None or issue.block >= len(self.book.blocks):
            return self.edit_text()  # texto que no entró en el libro: la sección elegida en la lista
        editor = self.text_editor
        if editor is None or not shiboken6.isValid(editor.win):
            rows = self.tree.get_children()
            if not rows:  # libro sin títulos ni ilustraciones: el editor se abre siempre desde una fila
                messagebox.showinfo("Abrir en el editor", "El libro no tiene ninguna fila en la lista, y el editor se "
                                    "abre por capítulos: este libro aún no tiene ninguno.")
                return None
            start, end = self.section_bounds(issue.block)
            item = next((str(j) for j in range(issue.block, -1, -1) if self.tree.exists(str(j))), rows[0])
            editor = TextEditor(self, item, start, end)
        editor.win.raise_()
        editor.goto_issue(issue)
        return editor

    def apply_edit(self, edit, item):
        self.apply_edits([edit], item)

    def apply_edits(self, edits, item, titles=None, follow=False, kinds=None, retype=None, heads=()):
        """Aplica textos editados: cambia los bloques, renumera la lista conservando los tipos elegidos
        y los apunta para la revisión. Guarda una copia de antes para deshacerlos de una vez con Ctrl+Z.
        Varios cambios van de atrás adelante: así los índices de los siguientes siguen valiendo.
        titles: {fila: título nuevo} de títulos renombrados en el editor (conservan su tipo). follow: item es
        la fila de antes de los cambios y se vuelve a elegir donde quede. kinds: por cada edición, el tipo
        (Capítulo/Subtítulo) de sus títulos, en orden. retype: {fila: tipo} de títulos que solo cambian de tipo.
        heads: [(bloque, (archivo, antes, después))] cabeceras editadas en «Código HTML»; van antes que los textos,
        con los índices de antes, y edit_section las deja con su capítulo."""
        rows = self.rows()
        self.remember({"blocks": self.book.blocks, "candidates": self.book.candidates, "rows": rows,
                             "edits": len(self.edits), "item": item})  # edit_section crea listas nuevas
        rows = {k: [v[0], titles[k], *v[2:]] if titles and k in titles else v for k, v in rows.items()}
        rows = {k: [retype[k], *v[1:]] if retype and k in retype else v for k, v in rows.items()}
        for k, shell in heads:
            convert.set_shell(self.book, k, shell)
            self.edits.append(["head", k, *shell])
        # el formato de un título renombrado (cursiva, versalitas) va a su bloque: la fila es solo texto. Con los
        # índices de antes, como las cabeceras
        for k, title in (titles or {}).items():
            block = self.book.blocks[int(k)] if int(k) < len(self.book.blocks) else None
            if (block is not None and block.kind == "heading" and not block.opening
                    and convert._inline(title) != block.html and ("<" in title or "<" in block.html)):
                convert.set_title_html(self.book, int(k), title)
                self.edits.append(["title", int(k), title])
        for n, edit in enumerate(edits):
            # de ahora: un párrafo que deja de estar centrado no vuelve a estarlo (EXACT, en la revisión también)
            mapping = convert.edit_section(self.book, *edit[:3], _images(), exact=True)
            self.edits.append([*edit[:3], EXACT])
            rows = {str(mapping[int(k)]): v for k, v in rows.items() if int(k) in mapping}
            if kinds and kinds[n]:  # títulos escritos en el editor: con el tipo elegido en la cinta
                count = sum(1 for line in edit[2].splitlines() if line.strip())
                heads = [j for j in range(edit[0], edit[0] + count) if self.book.blocks[j].kind == "heading"]
                for j, kind in zip(heads, kinds[n]):
                    if kind in NEXT:  # el editor da Capítulo o Subtítulo; la traducción, el que tenía la fila
                        rows[str(j)] = [kind, _block_title(self.book.blocks[j]), ""]
            if follow and item is not None:
                item = str(mapping[int(item)]) if int(item) in mapping else None
        self.fill_tree(rows)
        if item is not None:  # None: libro sin títulos ni ilustraciones, la lista está vacía
            self.tree.selection_set(item)
            self.tree.see(item)
        self.update_preview()

    def apply_fixes(self, edits, message):
        """Arreglos de un bloque cada uno, de una vez (Ctrl+Z los deshace juntos), con la sección del primero
        seleccionada."""
        edits = sorted(edits, key=lambda e: -e[0])
        item = next((str(j) for j in range(edits[-1][0], -1, -1)
                     if self.tree.exists(str(j)) and self.is_title(str(j))), None)
        self.apply_edits(edits, item or next(iter(self.tree.get_children()), None))
        self.status.setText(message)

    def replace_found(self, every=False):
        """Cambia lo buscado por «Reemplazar por» en el párrafo del resultado elegido o en todos los párrafos.
        Solo palabras completas, como las reglas: «Tino» no cambia dentro de «destino»."""
        term, new, row = self.find_entry.text().strip(), self.replace_entry.text().strip(), self.find_results.currentRow()
        if not self.book or len(term) < 2 or not (every or 0 <= row < len(self.matches)):
            return
        edits = convert.replace_text(self.book, term, new, word=True,
                                     blocks=None if every else [self.matches[row][0]])
        if not edits:
            self.status.setText("Nada que reemplazar: solo se cambian palabras completas de los párrafos; "
                                "los títulos, en la lista (F2)")
            return
        self.apply_fixes(edits, f"{convert.counted(len(edits), 'párrafo cambiado', 'párrafos cambiados')} · Ctrl+Z para deshacer")
        self.search_book()

    def save_rule(self):
        """Lo buscado y su reemplazo como regla de «Reemplazos»: vale para todos los tomos de la serie."""
        rule = [self.find_entry.text().strip(), self.replace_entry.text().strip()]
        if rule[0] and rule not in self.replacements:
            self.replacements.append(rule)
            self.status.setText(f"Regla «{rule[0]} -> {rule[1]}» guardada en Reemplazos: vale para toda la serie")
            self.update_preview()

    def spelling(self):
        """Revisa la ortografía en el proceso de trabajo: cargar el diccionario tarda unos segundos."""
        if not self.book:
            return
        if not self.spanish():
            messagebox.showinfo("Ortografía", f"La ortografía solo revisa libros en español, y este está en "
                                              f"{translate.LANGS.get(self.lang_var.get().strip(), self.lang_var.get().strip()).lower()} "
                                              f"(Herramientas › Opciones › Idioma del libro).")
            return
        texts = [convert._plain(b) for b in self.book.blocks if b.kind == "p"]
        if self.run(convert.unknown_words, (texts, self.words, bool(self.settings.get("spell_caps"))),
                    self.spelling_dialog, report=True, busy="Revisando la ortografía…"):
            self.status.setText("Revisando la ortografía…")
        else:  # el menú no se desactiva como los botones
            self.status.setText("Espera a que termine el trabajo en curso")

    def spelling_dialog(self, found):
        """Palabras que no están en el diccionario (convert.unknown_words): cada aparición con su página y su frase
        entera, la palabra resaltada; las sugerencias como botones, el cambio visto antes de hacerlo, y cambiarla
        en esa aparición o en todo el libro, ignorarla en esta sesión o añadirla al diccionario de la serie. El
        editor de texto las subraya."""
        self.unknown = {w for w, _, _ in found}
        self.status.setText(f"Ortografía: {convert.counted(len(found), 'palabra que no está', 'palabras que no están')} "
                            "en el diccionario")
        self.close_tools(["spelling_window"])  # la búsqueda nueva sustituye a la anterior
        win, column = self.dialog("Ortografía")
        win.resize(*theme.DIALOG["l"])
        column.addWidget(_label("Palabras que no están en el diccionario, las más repetidas primero. "
                                + ("También las que empiezan en mayúscula (Opciones → Ortografía)."
                                   if self.settings.get("spell_caps") else
                                   "Las que empiezan en mayúscula no se revisan: suelen ser nombres."), "muted"))
        panes = QSplitter(Qt.Orientation.Horizontal)
        column.addWidget(panes, 1)
        left = QWidget()
        left_col = QVBoxLayout(left)
        left_col.setContentsMargins(0, 0, 0, 0)
        search = QLineEdit(placeholderText="Buscar palabra")
        search.setClearButtonEnabled(True)
        search.textChanged.connect(lambda: fill())
        table = qtk.RowList(("word", "count"), {"word": "Palabra", "count": "Veces"}, {"count": 60}, stretch="word")
        progress = _label("", "muted")
        left_col.addWidget(search)
        left_col.addWidget(table, 1)
        left_col.addWidget(progress)
        panes.addWidget(left)
        right = QWidget()
        side = QVBoxLayout(right)
        side.setContentsMargins(theme.SPACE["section"], 0, 0, 0)
        side.addWidget(_label("Dónde sale · clic: verla en las vistas previas", "muted"))
        places = QListWidget()
        places.setWordWrap(True)
        places.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        places.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side.addWidget(places, 1)
        side.addWidget(_label("Cambiar por", "muted"))
        chips_row = QHBoxLayout()
        chips_row.setSpacing(theme.SPACE["gap"])
        side.addLayout(chips_row)
        fix = QLineEdit(placeholderText="Otra palabra: escríbela aquí")
        side.addWidget(fix)
        preview = QLabel()
        preview.setWordWrap(True)
        preview.setTextFormat(Qt.TextFormat.RichText)
        side.addWidget(preview)
        one_btn = _button("Cambiar esta", lambda: change(only=True))
        one_btn.setToolTip("Solo en el párrafo elegido en «Dónde sale»")
        # Sin botón principal: la sugerencia sale de palabras parecidas del libro y a veces es otra palabra
        # («genocida» -> «reconocida»); cambiar todas no debe ser lo que hace Intro ni un clic sin mirar
        change_btn = _button("Cambiar todas", lambda: change())
        ignore_btn = _button("Ignorar", lambda: ignore())
        ignore_btn.setToolTip("No la vuelve a enseñar mientras la aplicación siga abierta; no se añade al diccionario")
        add_btn = _button("Añadir al diccionario", lambda: add())
        side.addLayout(_row(one_btn, change_btn, 1, ignore_btn, add_btn))
        panes.addWidget(right)
        panes.setSizes([300, 680])
        _lock(panes)  # las listas tienen su tamaño
        column.addLayout(_row(1, _button("Cerrar", win.close)))
        state = {"found": list(found), "places": [], "total": len(found), "shown": []}

        def fit_places():
            """Recalcula el alto de cada frase al ancho real de la lista: sin esto la última línea se cortaba."""
            width = max(200, places.viewport().width() - 20)
            for n in range(places.count()):
                item = places.item(n)
                label = places.itemWidget(item)
                if label is not None:
                    label.setFixedWidth(width)
                    h = label.heightForWidth(width)  # sizeHint es el de otro ancho: la primera fila salía el doble de alta
                    item.setSizeHint(QSize(0, (h if h > 0 else label.sizeHint().height()) + 8))

        qtk.watch(places.viewport(), lambda e: e.type() == QEvent.Type.Resize and fit_places() and False)

        def fill(select=0):
            table.delete(*table.get_children())
            wanted = search.text().strip().lower()
            state["shown"] = [n for n, (word, _, _) in enumerate(state["found"]) if wanted in word.lower()]
            for n in state["shown"]:
                word, count, _ = state["found"][n]
                table.insert("", "end", iid=str(n), values=(word, count))
            win.setWindowTitle(f"Ortografía · {convert.counted(len(state['found']), 'palabra')}")
            done_count = state["total"] - len(state["found"])
            progress.setText(f"Revisadas {done_count} de {state['total']}")
            if state["shown"]:
                item = str(state["shown"][min(select, len(state["shown"]) - 1)])
                table.selection_set(item)
                table.see(item)
            else:
                pick()

        def chosen():
            selected = table.selection()
            return state["found"][int(selected[0])] if selected else None

        def sentence(plain, start, end):
            """La frase de la palabra: del punto de antes al de después (como mucho 120 letras a cada lado)."""
            a = max((m.end() for m in re.finditer(r"[.!?…]\s+", plain[:start])), default=0)
            stop = re.search(r"[.!?…](?=\s|$)", plain[end:])
            b = end + stop.end() if stop else len(plain)
            cut_a, cut_b = start - 120 > a, end + 120 < b  # «…» solo si se corta a media frase: no «palabras....»
            a, b = max(a, start - 120), min(b, end + 120)
            return ("…" if cut_a else "") + plain[a:b] + ("…" if cut_b else ""), start - a + (1 if cut_a else 0)

        def place_html(page, text, at, word):
            colors, mark = theme.colors(self.dark), theme.diff_tags(self.dark)["old"]
            # Fondo card con borde edge: la insignia sigue viéndose encima de la fila seleccionada
            chip = (f'<span style="background-color: {colors["card"]}; color: {colors["muted"]}; '
                    f'border: 1px solid {colors["edge"]};">&nbsp;pág. {page}&nbsp;</span>&nbsp; ')
            return (chip + html.escape(text[:at]) + f'<span style="background-color: {mark["background"]}; color: '
                    f'{mark["foreground"]}; font-weight: 600;">{html.escape(text[at:at + len(word)])}</span>'
                    + html.escape(text[at + len(word):]))

        def pick():
            entry = chosen()
            places.clear()
            while chips_row.count():
                old = chips_row.takeAt(0).widget()
                if old:
                    old.hide()  # hasta borrarse seguía a la vista, debajo de las nuevas
                    old.deleteLater()
            fix.clear()
            state["places"] = []
            for btn in (one_btn, change_btn, ignore_btn, add_btn):
                btn.setEnabled(bool(entry))
            preview.clear()
            if not entry:
                return
            word, _, suggestions = entry
            for suggestion in (suggestions or [])[:6]:
                chip = QPushButton(suggestion, objectName="chip", checkable=True)
                chip.clicked.connect(lambda _=False, s=suggestion: fix.setText(s))
                chips_row.addWidget(chip)
            chips_row.addStretch(1)
            pattern = re.compile(rf"(?<!\w){re.escape(word)}(?!\w)", re.I)
            for k, block in enumerate(self.book.blocks):
                plain = convert._plain(block) if block.kind == "p" else ""
                m = pattern.search(plain)
                if m and len(state["places"]) < 200:
                    text, at = sentence(plain, m.start(), m.end())
                    state["places"].append((k, block.page, word, text, at))
                    item = QListWidgetItem()
                    label = QLabel(place_html(block.page, text, at, m[0]))
                    label.setWordWrap(True)
                    label.setTextFormat(Qt.TextFormat.RichText)
                    label.setContentsMargins(6, 4, 6, 4)
                    label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)  # el clic, a la fila
                    places.addItem(item)
                    places.setItemWidget(item, label)
            fit_places()
            if places.count():
                places.setCurrentRow(0)
            show_preview()

        def show_preview():
            row = places.currentRow()
            new = fix.text().strip()
            for n in range(chips_row.count()):
                chip = chips_row.itemAt(n).widget()
                if chip:
                    chip.setChecked(chip.text() == new)
            word = chosen()[0] if chosen() else ""
            for btn in (one_btn, change_btn):  # nada elegido aún: un clic no cambia el libro por una sugerencia dudosa
                btn.setEnabled(bool(new) and new != word)
            if not 0 <= row < len(state["places"]) or not new:
                preview.setText("Elige una sugerencia o escribe la palabra correcta para ver el cambio."
                                if 0 <= row < len(state["places"]) else "")
                return
            _, page, word, text, at = state["places"][row]
            found = text[at:at + len(word)]
            new = new[:1].upper() + new[1:] if found[:1].isupper() else new  # como replace_text
            tags = theme.diff_tags(self.dark)
            old_look, new_look = tags["old"], tags["new"]
            # la palabra entera tachada y la nueva al lado: letra a letra, «elf» -> «elfo» solo marcaba la «o»
            preview.setText(f"Así quedaría en la pág. {page}: " + html.escape(text[:at])
                            + f'<span style="color: {old_look["foreground"]}; background-color: '
                              f'{old_look["background"]}; text-decoration: line-through;">{html.escape(found)}</span>'
                            + " → " + f'<span style="color: {new_look["foreground"]}; background-color: '
                              f'{new_look["background"]};">{html.escape(new)}</span>' + html.escape(text[at + len(word):]))

        def recolor(_dark):
            for n, (_, page, word, text, at) in enumerate(state["places"]):
                label = places.itemWidget(places.item(n))
                if label is not None:
                    label.setText(place_html(page, text, at, word))
            fit_places()
            show_preview()

        win.recolor = recolor

        def done(word, message):
            self.unknown.discard(word)
            n = int(table.selection()[0])
            del state["found"][n]
            position = state["shown"].index(n) if n in state["shown"] else 0
            fill(position)
            self.status.setText(message)

        def change(only=False):
            word, new = chosen()[0], fix.text().strip()
            if not new or new == word:
                return
            edits = convert.replace_text(self.book, word, new, word=True)
            row = places.currentRow()
            if only:  # solo el párrafo elegido
                k = state["places"][row][0] if 0 <= row < len(state["places"]) else None
                edits = [e for e in edits if e[0] == k]
            if edits:
                self.apply_fixes(edits, "")
            if only and len(state["places"]) > 1:
                self.status.setText(f"«{word}» cambiada por «{new}» en ese párrafo · Ctrl+Z para deshacer")
                pick()  # quedan otras apariciones: la palabra sigue en la lista
                places.setCurrentRow(min(row, places.count() - 1))
                return
            done(word, f"«{word}» cambiada por «{new}» en {convert.counted(len(edits), 'párrafo')} · Ctrl+Z para deshacer")

        def ignore():
            word = chosen()[0]
            done(word, f"«{word}» ignorada mientras la aplicación siga abierta")

        def add():
            word = chosen()[0]
            self.words.append(word)
            done(word, f"«{word}» añadida al diccionario de la serie")

        table.selected.connect(pick)
        places.currentRowChanged.connect(lambda row: (0 <= row < len(state["places"])
                                                      and self.show_match(*state["places"][row][:3]), show_preview()))
        fix.textChanged.connect(lambda _: show_preview())
        fill()
        self.show_late(win, "Ortografía")
        win.parts = {"table": table, "places": places, "fix": fix, "change": change_btn, "add": add_btn,
                     "one": one_btn, "ignore": ignore_btn, "search": search, "progress": progress, "preview": preview,
                     "chips": chips_row}
        self.spelling_window = win

    def insert_page(self, name, lines, first=True, at=None):
        """Capítulo nuevo con título name y un párrafo por línea, antes del primer capítulo, al final o en el bloque
        at. Devuelve dónde quedó su título."""
        start = next((int(i) for i in self.tree.get_children() if self.tree.set(i, "inc") == ON), None)
        if at is None:
            at = start if start is not None and first else len(self.book.blocks)
        lines = [f"# {name}"] + [line.strip() for line in lines if line.strip()]
        self.apply_edits([(at, at, "\n\n".join(lines))], str(at))
        self.tree.set(str(at), "inc", ON)  # sin entrada propia en deshacer: Ctrl+Z quita la página entera
        self.tree.item(str(at), tags=(KIND_TAG[ON],))
        self.update_reviewed()
        self.update_preview()
        self.status.setText(f"Página «{name}» añadida · E para editarla · Ctrl+Z para quitarla")
        return at

    def character_page(self):
        """Página «Personajes» con los de la serie en AniList (character_dialog)."""
        if self.book:
            self.search_online(lambda item: self.character_dialog(item["characters"]), purpose="characters")

    def character_dialog(self, characters):
        """Personajes de AniList con casilla, nombre y nota editables. Solo los principales vienen marcados: los
        demás pueden destripar la historia. Cada fila cuenta cuántas veces sale el nombre en el libro: con 0 el
        nombre no está escrito como en la traducción."""
        if not characters:
            messagebox.showinfo("Página de personajes", "AniList no tiene personajes de esta serie.")
            return
        win, column = self.dialog("Personajes")
        column.addWidget(_label("Solo vienen marcados los principales: los demás pueden destripar la historia. "
                                "Escribe los nombres como en la traducción: «0 veces» es que no salen así en el libro.",
                                "muted"))
        grid_box = QWidget()
        grid = QGridLayout(grid_box)
        for n, text in enumerate(("", "Nombre", "Nota (opcional)", "Papel", "En el libro")):
            grid.addWidget(_label(text, "muted"), 0, n)
        rows = []

        def count(row):
            name = row["name"].text().strip()
            times = convert.count_matches(self.book, [(name, "")])[0][1] if name else 0
            row["count"].setText(convert.counted(times, "vez", "veces") if name else "")

        for n, (name, role) in enumerate(characters, 1):
            row = {"check": QCheckBox(), "name": QLineEdit(name), "note": QLineEdit(), "count": QLabel()}
            row["check"].setChecked(role == "MAIN")
            row["name"].setMinimumWidth(220)
            row["note"].setMinimumWidth(260)
            row["name"].textChanged.connect(lambda _, row=row: count(row))
            count(row)
            for k, widget in enumerate((row["check"], row["name"], row["note"], QLabel(ROLES.get(role, role)),
                                        row["count"])):
                grid.addWidget(widget, n, k)
            rows.append(row)
        grid.setRowStretch(len(rows) + 1, 1)
        scroll = QScrollArea()
        scroll.setWidget(grid_box)
        scroll.setWidgetResizable(True)
        scroll.setMinimumSize(760, 360)
        column.addWidget(scroll, 1)

        def save():
            chosen = [(r["name"].text().strip(), r["note"].text().strip()) for r in rows
                      if r["check"].isChecked() and r["name"].text().strip()]
            if not chosen:
                messagebox.showerror("Página de personajes", "Marca al menos un personaje.", parent=win)
                return
            # Dos puntos y no raya: la limpieza tipográfica pegaría la raya a la nota, como en un diálogo
            self.insert_page("Personajes", [f"<b>{name}</b>" + (f": {note}" if note else "") for name, note in chosen])
            win.close()

        column.addLayout(_row(1, _button("Añadir antes del primer capítulo", save, "primary"),
                              _button("Cancelar", win.close)))
        win.parts = {"rows": rows, "save": save}
        win.show()

    def add_page(self, parent=None, choices=None, done=None):
        """Página propia (créditos del grupo, agradecimientos, nota del traductor) como capítulo nuevo: desde el
        editor (Insertar → «Página nueva…»), tras su capítulo, antes del primero o al final. Se deshace con Ctrl+Z.
        done(título, líneas, dónde): lo que hace el editor; sin él, se inserta aquí."""
        if not self.book:
            return
        choices = choices or ["Antes del primer capítulo", "Al final del libro"]
        self.close_tools(["page_window"])
        win, column = self.dialog("Página nueva", parent=parent)
        title = QLineEdit("Nota del traductor")
        body = QPlainTextEdit()
        body.setPlaceholderText("Un párrafo por línea. <i>cursiva</i> y <b>negrita</b>, como en «Editar texto…».")
        body.setMinimumSize(520, 220)
        where = qtk.Var(choices[0])
        column.addWidget(_label("Título", "muted"))
        column.addWidget(title)
        column.addWidget(_label("Texto", "muted"))
        column.addWidget(body, 1)

        def save():
            name = title.text().strip()
            if not name:
                messagebox.showerror("Página nueva", "Escribe un título.", parent=win)
                return
            win.close()
            if done:
                done(name, body.toPlainText().splitlines(), where.get())
            else:
                self.insert_page(name, body.toPlainText().splitlines(), where.get().startswith("Antes"))

        where.set(choices[0])
        column.addLayout(_row(_label("Dónde:"), _combo(where, choices, 22), 1,
                              _button("Añadir", save, "primary"), _button("Cancelar", win.close)))
        win.show()
        win.parts = {"title": title, "body": body, "where": where, "save": save, "choices": choices}
        self.page_window = win

    def replace_image(self, k, parent=None):
        """Elige un archivo para la ilustración del bloque k y, tras ver el antes y el después, la cambia."""
        path = filedialog.askopenfilename(filetypes=illustrations.IMAGE_TYPES, parent=parent)
        if not path:
            return False
        try:
            data = convert.load_cover(path)
        except ValueError as e:
            messagebox.showerror("Error", str(e), parent=parent)
            return False
        if self.confirm_image(k, data, parent=parent) != "replace":
            return False
        self.replace_images([(k, data, _store_image(path))])
        self.status.setText(f"Ilustración cambiada por {Path(path).name} · Ctrl+Z para deshacer")
        return True

    def replace_images(self, changes):
        """Cambia ilustraciones [(bloque, imagen, archivo guardado)] en un solo paso de deshacer. Se apuntan en la
        revisión como ["image", bloque, archivo]."""
        rows = self.rows()
        item = self.tree.selection()[0] if self.tree.selection() else None
        self.remember({"blocks": self.book.blocks, "candidates": self.book.candidates, "rows": rows,
                             "edits": len(self.edits), "item": item})
        for k, data, path in changes:
            _swap_image(self.book, k, data)
            self.edits.append(["image", k, path])
            if rows[str(k)][0] in (SPLIT, ROTATED) and not convert.is_wide(data):  # si no, el EPUB la partiría
                rows[str(k)] = [IMG] + rows[str(k)][1:]
        self.fill_tree(rows)
        if item and self.tree.exists(item):
            self.tree.selection_set(item)
            self.tree.see(item)
        self.update_preview()

    def image_blocks(self):
        """Ilustraciones y títulos dibujados (Witch 1): en «Ilustraciones…», aunque los títulos no son filas de imagen."""
        return [k for k, b in enumerate(self.book.blocks) if b.kind in ("image", "heading") and b.image]

    def image_name(self, n, k):
        """Nombre del archivo exportado de la ilustración número n (desde 1): «Reemplazar desde carpeta» lo busca."""
        return f"ilustracion-{n:02d}-pag-{self.book.blocks[k].page:03d}.{illustrations.image_ext(self.book.blocks[k].image)}"

    def image_title(self, n, k):
        """«Ilustración 3 · pág. 12 · Capítulo 2: …», y «(descartada)» si no va al EPUB."""
        start = self.section_bounds(k)[0]
        chapter = (self.tree.set(str(start), "title") if start in self.section_heads() and self.tree.exists(str(start))
                   else "Inicio del libro")
        dropped = self.tree.exists(str(k)) and self.tree.set(str(k), "inc") == DROPPED
        if self.book.blocks[k].kind == "heading":
            return f"Ilustración {n} · pág. {self.book.blocks[k].page} · título de «{chapter}»"
        return f"Ilustración {n} · pág. {self.book.blocks[k].page} · {chapter}" + (" (descartada)" if dropped else "")

    def default_alt(self, k):
        """Lo que dirá el lector de pantalla de la ilustración k sin descripción (convert.write_epub), con comillas
        de segundo nivel: «Ilustración de «capítulo»» salía con el nombre del marcador y no con el del capítulo."""
        start = self.section_bounds(k)[0]
        if start in self.section_heads() and self.tree.exists(str(start)):
            return f"«Ilustración de “{self.tree.set(str(start), 'title')}”»"
        return "«Ilustración»"

    def confirm_image(self, k, new, batch=False, parent=None):
        """Antes y después de cambiar la ilustración del bloque k: "replace", "skip" (solo en lote) o None si se
        cancela. Nada cambia hasta pulsar Reemplazar. parent: la ventana desde la que se pide (el editor)."""
        n = self.image_blocks().index(k) + 1
        win, column = self.dialog("Reemplazar ilustración", modal=True, parent=parent)
        column.addWidget(_label(self.image_title(n, k), "title"))
        sides = []
        for caption, data in (("Antes", self.book.blocks[k].image), ("Después", new)):
            picture = QLabel(alignment=Qt.AlignmentFlag.AlignCenter)
            pixmap = QPixmap()
            pixmap.loadFromData(data)
            picture.setPixmap(pixmap.scaled(380, 470, Qt.AspectRatioMode.KeepAspectRatio,
                                            Qt.TransformationMode.SmoothTransformation))
            picture.setMinimumSize(380, 470)
            side = QVBoxLayout()
            side.addWidget(_label(caption, "title"), 0, Qt.AlignmentFlag.AlignHCenter)
            side.addWidget(picture, 1)
            side.addWidget(_label(illustrations.image_info(data), "muted"), 0, Qt.AlignmentFlag.AlignHCenter)
            sides.append(side)
        column.addLayout(_row(*sides, spacing=16))
        answer = {"value": None}

        def choose(value):
            answer["value"] = value
            win.accept()

        buttons = [1, _button("Reemplazar", lambda: choose("replace"), "primary")]
        if batch:
            buttons.append(_button("Saltar esta", lambda: choose("skip")))
        buttons.append(_button("Cancelar", win.reject))
        column.addLayout(_row(*buttons))
        self.image_compare = win
        win.exec()
        return answer["value"]

    def export_images(self, ks, folder):
        """Guarda las ilustraciones ks en folder tal como salieron del PDF (sin reducir). Devuelve cuántas."""
        order = self.image_blocks()
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        for k in ks:
            (folder / self.image_name(order.index(k) + 1, k)).write_bytes(self.book.blocks[k].image)
        return len(ks)

    def replace_from_folder(self, folder, parent=None):
        """Empareja los archivos de folder con las ilustraciones por el nombre de la exportación (con cualquier
        extensión de imagen) y, para cada uno que cambió, pregunta con el antes y el después. Lo aceptado se
        aplica de una vez. Devuelve (reemplazadas, saltadas) o None si se canceló."""
        files = {f.stem.lower(): f for f in Path(folder).iterdir()
                 if f.is_file() and f.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp")}
        changes, skipped, found = [], 0, 0
        for n, k in enumerate(self.image_blocks(), 1):
            match = files.get(Path(self.image_name(n, k)).stem)
            if match is None or match.read_bytes() == self.book.blocks[k].image:  # igual que la exportada: sin cambio
                continue
            found += 1
            try:
                data = convert.load_cover(match)
            except ValueError:
                continue
            answer = self.confirm_image(k, data, batch=True)
            if answer is None:
                return None
            if answer == "replace":
                changes.append((k, data, _store_image(match)))
            else:
                skipped += 1
        if changes:
            self.replace_images(changes)
        return len(changes), skipped, found

    def images_dialog(self):
        """Herramientas → «Ilustraciones…»: todas las del libro con su miniatura, para exportarlas (una o todas),
        cambiarlas (una, o las de una carpeta con los nombres de la exportación) viendo antes y después y describirlas
        (el texto que lee un lector de pantalla)."""
        illustrations.show(self)

    def upscale_target(self):
        """Lado mayor al que se mejoran las ilustraciones: el de «Tamaño de las imágenes» si se reducen; si no, el de
        una tablet. Más grande no se vería mejor en el lector y el EPUB pesaría más."""
        return int(self.shrink_size_var.get() or convert.SHRINK) if self.shrink_var.get() else upscale.DEFAULT_TARGET

    def small_images(self, ks):
        """Las ilustraciones de ks que no llegan al tamaño del perfil: las que Real-ESRGAN puede mejorar."""
        target = self.upscale_target()
        return [k for k in ks if upscale.scale_for(*illustrations.image_size(self.book.blocks[k].image), target)]

    def improve_images(self, ks, parent=None, then=None):
        """«Mejorar»: Real-ESRGAN agranda y limpia las ilustraciones ks en el proceso de trabajo; luego, cada una con
        su antes y después, y lo aceptado de una vez (un Ctrl+Z). Se descarga una vez si el usuario quiere.
        then(cambiadas): al acabar."""
        home = sidefiles.SETTINGS.parent
        parent = _alive_or_none(parent)  # tras la descarga, el diálogo pudo cerrarse
        if not upscale.installed(home):
            if messagebox.askyesno("Mejorar ilustraciones", "Para mejorar ilustraciones hay que descargar Real-ESRGAN "
                                   f"una vez (unos {upscale.ESR_SIZE}, de GitHub). Funciona con la tarjeta gráfica del "
                                   "equipo. ¿Descargarlo ahora?", parent=parent):
                self.run(upscale.download, (str(home),), lambda _: self.improve_images(ks, parent, then), report=True,
                         busy="Descargando Real-ESRGAN…")
            return
        images = {k: self.book.blocks[k].image for k in ks}

        def done(results):
            changes, owner = [], _alive_or_none(parent)  # «Ilustraciones» cerrado mientras trabajaba: RuntimeError
            for k, data in results:
                # Mientras trabajaba, el libro pudo cambiar: solo se ofrece si sigue la misma ilustración
                if k >= len(self.book.blocks) or self.book.blocks[k].image != images[k]:
                    continue
                answer = self.confirm_image(k, data, batch=len(results) > 1, parent=owner)
                if answer is None:
                    break
                if answer == "replace":
                    changes.append((k, data, _store_bytes(data, "." + illustrations.image_ext(data))))
            if changes:
                self.replace_images(changes)
                self.status.setText(f"{convert.counted(len(changes), 'ilustración mejorada', 'ilustraciones mejoradas')}"
                                    " · Ctrl+Z para deshacer")
            if then:
                then(len(changes))

        self.run(upscale.upscale_many, (str(home), list(images.items()), self.upscale_target()), done, report=True,
                 busy="Mejorando ilustraciones…")

    def describe(self, k, parent=None):
        """Pide la descripción de la ilustración del bloque k (por su imagen: sigue con ella aunque cambie de sitio).
        Devuelve el texto nuevo ("" sin descripción) o None si se canceló."""
        key = convert.image_key(self.book.blocks[k].image)
        text = _ask_line(parent or self.root, "Describir ilustración", "Qué se ve, en una frase: lo lee en voz alta el "
                         f"lector de pantalla de quien no la ve.\nVacío: {self.default_alt(k)}.",
                         self.alts.get(key, ""))
        if text is None:
            return None
        if text.strip():
            self.alts[key] = text.strip()
        else:
            self.alts.pop(key, None)
        self.status.setText("Descripción guardada" if text.strip() else "Sin descripción propia")
        return text.strip()

    def find(self, _=None):
        """Ctrl+F: barra de búsqueda sobre la lista; al elegir un resultado, las vistas previas van a él."""
        if not self.book:
            return
        self.find_bar.show()
        self.find_entry.setFocus()
        self.find_entry.selectAll()

    def show_match(self, k, page, term):
        """Selecciona el título de la sección donde está el bloque k y lleva las vistas previas al texto."""
        item = next((str(j) for j in range(k, -1, -1) if self.tree.exists(str(j)) and self.is_title(str(j))), None)
        self.find_target = (page, term)
        if item is None:
            self.show_found(page, term)
        elif self.tree.selection() == (item,):
            self.update_preview()
        else:  # al cambiar la selección, Tk llama a update_preview, que aplica find_target
            self.tree.selection_set(item)
            self.tree.see(item)

    def convert_folder(self):
        """Genera un EPUB por cada PDF de una carpeta, junto al PDF, sin revisarlos uno a uno."""
        folder = filedialog.askdirectory(initialdir=self.settings.get("folder"))
        if not folder:
            return
        self.save_review()  # el PDF abierto también se convierte con lo revisado hasta ahora
        pdfs = _sources(folder)
        existing = [p for p in pdfs if _has_epub(p)]
        if existing:
            answer = messagebox.askyesnocancel(
                "Convertir carpeta", f"{len(existing)} de {len(pdfs)} PDF ya tienen su EPUB.\n\n"
                "Sí: reemplazarlos · No: convertir solo los que faltan")
            if answer is None:
                return
            if not answer:
                pdfs = [p for p in pdfs if p not in existing]
        if not pdfs:
            messagebox.showinfo("Convertir carpeta", "No hay PDF que convertir en esa carpeta.")
            return
        options = self.new_book_options()
        self.run(_batch, ([str(p) for p in pdfs], options), lambda results: self.batch_done(results, folder),
                 report=True, busy="Convirtiendo…", partial=_batch_partials(pdfs))

    def batch_done(self, results, folder=None):
        self.progress.setValue(0)
        failed = [f"{name}: {error}" for name, error, _ in results if error]
        warned = [f"{name}: {problems[0]}" + (f" (y {len(problems) - 1} más)" if len(problems) > 1 else "")
                  for name, _, problems in results if problems]
        self.status.setText(f"{len(results) - len(failed)} de {len(results)} EPUB generados")
        if failed or warned:
            parts = (["No se pudieron convertir:\n" + "\n".join(failed)] if failed else []) + \
                    (["Generados con avisos:\n" + "\n".join(warned)] if warned else [])
            messagebox.showwarning("Convertir carpeta", "\n\n".join(parts))
        else:
            messagebox.showinfo("Convertir carpeta", f"{len(results)} EPUB generados junto a sus PDF.")
        if folder:
            self.result_dialog(folder)

    def watch_folder(self):
        """Activa o desactiva la carpeta vigilada directamente, sin pasar por Opciones."""
        if self.watch:
            if messagebox.askyesno("Carpeta vigilada", f"Se está vigilando:\n{self.watch}\n\n¿Dejar de vigilarla?"):
                self.set_watch("")
                self.save_settings()
            return
        folder = self.ask_folder()
        if folder:
            self.set_watch(folder)
            self.save_settings()
            messagebox.showinfo("Carpeta vigilada", f"Mientras esta ventana esté abierta, cada PDF nuevo de\n{folder}\n"
                                "se convierte solo, junto al PDF, con su revisión, los datos de su serie o las "
                                "opciones para libros nuevos.\n\nLos PDF que ya están en la carpeta no: para esos, "
                                "«Convertir carpeta…».")

    def set_watch(self, folder):
        # Lo que ya hay al activarla no se toca: solo lo que llegue después
        self.watch, self.watch_sizes = folder, {}
        self.watch_skip = {str(p) for p in _sources(folder)} if folder else set()
        self.settings["watch"] = folder
        self.status.setText(f"Vigilando {folder}" if folder else "Carpeta vigilada desactivada")

    def poll_watch(self):
        """Convierte los PDF nuevos de la carpeta vigilada, salvo si la ventana está ocupada con otro trabajo."""
        if not self.watch or self.done or not Path(self.watch).is_dir():
            return
        ready, self.watch_sizes = _ready(self.watch, self.watch_sizes, self.watch_skip)
        if ready:
            self.watch_skip.update(ready)  # un PDF que falla no se reintenta en cada vuelta
            options = self.new_book_options()
            self.run(_batch, (ready, options), self.watch_done, report=True, busy="Carpeta vigilada:",
                     partial=_batch_partials(ready))

    def watch_done(self, results):
        """Sin ventanas emergentes: la conversión pasa sola, quizá con el usuario en otra cosa."""
        self.progress.setValue(0)
        failed = [name for name, error, _ in results if error]
        warned = [name for name, error, problems in results if problems and not error]
        text = f"Carpeta vigilada: {len(results) - len(failed)} EPUB nuevo(s) ({datetime.now():%H:%M})"
        if warned:
            text += " · con avisos: " + ", ".join(warned)
        if failed:
            text += " · no se pudo: " + ", ".join(failed)
        self.status.setText(text)

    def set_cover(self, choice):
        """Cambia la portada (ver _cover_image)."""
        kind, value = choice
        self.book.cover = _cover_image(self.pdf_doc, choice, self.book)
        self.cover_choice = [kind, value]
        self.autosave()
        labels = {"page": lambda: f"Portada: página {value + 1}", "image": lambda: f"Portada: ilustración de la "
                  f"página {self.book.blocks[int(value)].page}", "file": lambda: f"Portada: {Path(value).name}",
                  "text": lambda: "Portada: con título"}
        self.cover_label.setText(labels[kind]())
        if self.tree.exists(COVER):
            self.tree.set(COVER, "page", self.cover_cell())
        self.update_cover()
        self.update_preview()

    def cover_from_page(self):
        if self.book and self.pdf_doc:
            self.set_cover(("page", self.pdf_page))

    def cover_from_file(self):
        if not self.book:
            return
        path = filedialog.askopenfilename(filetypes=[("Imagen", "*.jpg *.jpeg *.png *.webp")])
        if path:
            try:
                self.set_cover(("file", path))
            except ValueError as e:
                messagebox.showerror("Error", str(e))

    def illustration_grid(self, chosen):
        """Miniaturas de las ilustraciones del libro; un clic llama a chosen(índice del bloque)."""
        grid = QListWidget()
        grid.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)  # sin hueco al final
        grid.setViewMode(QListWidget.ViewMode.IconMode)
        grid.setIconSize(QPixmap(130, 130).size())
        grid.setGridSize(QPixmap(150, 160).size())
        grid.setResizeMode(QListWidget.ResizeMode.Adjust)
        grid.setMovement(QListWidget.Movement.Static)
        grid.setMinimumSize(780, 440)
        images = [k for k, b in enumerate(self.book.blocks) if b.kind == "image" and b.image]
        for k in images:
            pix = convert._rgb(pymupdf.Pixmap(self.book.blocks[k].image), alpha=False)
            scale = 130 / max(pix.width, pix.height)
            pix = pymupdf.Pixmap(pix, max(1, int(pix.width * scale)), max(1, int(pix.height * scale)), None)
            item = QListWidgetItem(QIcon(QPixmap.fromImage(qtk.qimage(pix))), f"página {self.book.blocks[k].page}")
            item.setData(Qt.ItemDataRole.UserRole, k)
            grid.addItem(item)
        if not images:
            grid.addItem("Este libro no tiene ilustraciones")
        grid.itemClicked.connect(lambda item: item.data(Qt.ItemDataRole.UserRole) is not None
                                 and chosen(item.data(Qt.ItemDataRole.UserRole)))
        return grid

    def edit_more_data(self):
        """«Más datos…»: lo de la página de título y del catálogo que no cabe en el panel. Aceptar lo guarda."""
        if not self.book:
            return
        win, column = self.dialog("Más datos del libro")
        column.addWidget(_label("Salen en la página de título (Opciones → Páginas) y en los datos del EPUB que leen "
                                "Calibre y los lectores.", "muted"))
        grid = QGridLayout()
        entries = {}
        for n, (name, label) in enumerate(MORE_FIELDS[:-1]):  # los enlaces, abajo en su caja
            entries[name] = QLineEdit(getattr(self, f"{name}_var").get())
            entries[name].setMinimumWidth(240)  # el nombre japonés o un enlace se leen enteros
            grid.addWidget(QLabel(f"{label}:"), n // 2, (n % 2) * 2)
            grid.addWidget(entries[name], n // 2, (n % 2) * 2 + 1)
        hints = {"book_type": "Novela ligera", "rating": "de 0 a 5, como 4,5", "isbn": "978-…",
                 "relay": "chn-ing: Nombre", "revised": "08.04.2026", "source_url": "https://…",
                 "author_native": "橘 公司", "franchise": "reúne varias series"}
        for name, hint in hints.items():
            entries[name].setPlaceholderText(hint)
        column.addLayout(grid)
        column.addWidget(QLabel("Enlaces (uno por línea, «Texto = https://…»):"))
        links = QPlainTextEdit(self.links_var.get())
        links.setFixedHeight(70)
        column.addWidget(links)
        chosen = [self.title_image_var.get()]
        picture = _label("", "muted")

        def show_picture():
            found = next((b for b in self.book.blocks if b.kind == "image" and b.image and chosen[0]
                          and convert.image_key(b.image) == chosen[0]), None)
            picture.setText(f"Ilustración de la página de título: página {found.page}" if found
                            else "La página de título va sin ilustración")

        def pick_picture():
            box, inner = self.dialog("Ilustración de la página de título", parent=win)
            inner.addWidget(self.illustration_grid(lambda k: (chosen.__setitem__(0, convert.image_key(
                self.book.blocks[k].image)), show_picture(), box.close())), 1)
            box.show()
            self.picture_window = box

        def save():
            for name, entry in entries.items():
                getattr(self, f"{name}_var").set(entry.text().strip())
            self.links_var.set(links.toPlainText().strip())
            self.title_image_var.set(chosen[0])
            win.close()

        show_picture()
        column.addLayout(_row(picture, 1, _button("Elegir ilustración…", pick_picture),
                              _button("Sin ilustración", lambda: (chosen.__setitem__(0, ""), show_picture()))))
        column.addLayout(_row(1, _button("Aceptar", save, "primary"), _button("Cancelar", win.close)))
        win.show()
        self.more_window = win, entries, links, save

    def choose_cover(self):
        """Portada: miniaturas de las ilustraciones para elegir con un clic, o la página mostrada del PDF,
        o una imagen de un archivo."""
        if not self.book or self.raise_tool("cover_window"):
            return
        win, column = self.dialog("Elegir portada")
        grid = self.illustration_grid(lambda k: (self.set_cover(("image", k)), win.close()))
        column.addWidget(grid, 1)
        column.addLayout(_row(_button(f"Página mostrada del original ({self.pdf_page + 1})",
                                      lambda: (self.cover_from_page(), win.close())),
                              _button("Imagen de un archivo…", lambda: (win.close(), self.cover_from_file())),
                              _button("Portada con título", lambda: (self.set_cover(("text", "")), win.close())), 1,
                              _button("Cancelar", win.close)))
        win.show()
        self.cover_window = win, grid

    def search_online(self, then=None, purpose=""):
        """Busca la serie en AniList; la elegida va a then (por defecto, apply_online)."""
        series = (self.series_var.get() or self.title_var.get()).strip()
        if not series:
            messagebox.showinfo("Buscar en internet", "Escribe primero la serie o el título del libro.")
            return
        if self.run(_lookup, (series,), lambda found: self.pick_online(found, series, then, purpose=purpose), busy="Buscando…"):
            self.status.setText(f"Buscando «{series}» en AniList…")

    def pick_online(self, found, series, then=None, purpose=""):
        """Lista de lo que encontró AniList: doble clic o Aceptar lleva la serie a then (apply_online: rellena
        los campos vacíos)."""
        then = then or self.apply_online
        self.status.setText("")
        if not found:
            messagebox.showinfo("Buscar en internet", f"AniList no encontró «{series}» entre las novelas ligeras.\n\n"
                                "Prueba a escribir en Serie el nombre en japonés romanizado o en inglés.")
            return
        self.close_tools(["online_window"])  # la búsqueda nueva sustituye a la anterior
        title = "Página de personajes: elige la serie" if purpose == "characters" else "Resultados de AniList"
        hint = ("Busco los personajes en AniList. ¿Cuál es la serie de este libro?" if purpose == "characters"
                else f"AniList encontró {convert.counted(len(found), 'serie parecida', 'series parecidas')} "
                     f"a «{series}». Elige la de este libro: de ella salen los datos.")
        win, column = self.dialog(title)
        column.addWidget(_label(hint, "muted"))
        # La más parecida primero y elegida: AniList ordena por popularidad y ponía delante otra serie del autor
        found = sorted(found, key=lambda item: -_title_score(series, item))
        box = QListWidget()
        box.setWordWrap(True)  # los nombres largos en dos líneas, no con barra horizontal
        box.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        box.setItemDelegate(_OnlineItem(box, lambda: theme.colors(self.dark)))
        for item in found:
            main, sub = _split_online_name(item)
            box.addItem(f"{main}\n{sub}" if sub else main)
        box.setCurrentRow(0)
        box.setMinimumWidth(620)
        column.addWidget(box, 1)
        win.recolor = lambda _: box.viewport().update()

        def pick():
            if box.currentRow() >= 0:
                win.close()
                then(found[box.currentRow()])

        box.itemDoubleClicked.connect(lambda _: pick())
        column.addLayout(_row(1, _button("Aceptar", pick, "primary"), _button("Cancelar", win.close)))
        self.show_late(win, "La búsqueda en AniList")
        self.online_window = win, box, pick

    def apply_online(self, item):
        """Solo rellena lo vacío: lo escrito a mano o leído del PDF no se pisa."""
        fill = [(label, var, item[key]) for key, label, var in (
            ("author", "Autor", self.author_var), ("illustrator", "Ilustrador/a", self.illustrator_var),
            ("original_title", "Título original", self.original_title_var), ("subjects", "Géneros", self.subjects_var),
            ("romaji_title", "Título romanizado", self.romaji_title_var),
            ("author_native", "Autor en japonés", self.author_native_var),
            ("illustrator_native", "Ilustrador en japonés", self.illustrator_native_var))
            if item.get(key) and not var.get().strip()]
        description = item["description"] if item["description"] and not self.description.strip() else ""
        if not fill and not description:
            messagebox.showinfo("Datos de AniList", "No hay nada que rellenar: esos datos ya están en la ventana.")
            return
        lines = [f"{label}: {value}" for label, _, value in fill]
        if description:
            lines.append(f"Sinopsis (en inglés, puedes cambiarla en «Sinopsis…»): {description[:100]}…")
        if not messagebox.askyesno("Datos de AniList", "Se rellenarán los campos vacíos:\n\n" + "\n".join(lines)):
            return
        for _, var, value in fill:
            var.set(value)
        if description:
            self.description = description
        self.status.setText("Datos tomados de AniList")

    def retitle(self, change, done):
        """Cambia el título de las filas de título según change(título) -> título nuevo; un solo Ctrl+Z
        lo deshace todo."""
        if not self.book:
            return
        changed = []
        for item in self.tree.get_children():
            if self.is_title(item):
                title = change(self.tree.set(item, "title"))
                if title != self.tree.set(item, "title"):
                    changed.append(self.row_state(item))
                    self.tree.set(item, "title", title)
        if changed:
            self.remember(changed)
            self.update_preview()
        self.status.setText(f"{done} en {convert.counted(len(changed), 'título')}")

    def fix_case(self):
        """Pone los títulos con las mayúsculas del español (convert.spanish_case)."""
        if self.book:
            words = convert.body_words(self.book)
            self.retitle(lambda t: convert.spanish_case(t, words), "Mayúsculas corregidas")

    def fix_numbers(self):
        """"Capítulo Uno" / "Capítulo IV" / "Capitulo 3" -> "Capítulo 1" / "Capítulo 4" / "Capítulo 3"."""
        self.retitle(convert.numbered, "Numeración unificada")

    def parts_as_breaks(self):
        """Los apartados sin nombre ("Parte 1", "Parte 2"… de Re Zero) pasan a separador de escena."""
        if not self.book:
            return
        changed = []
        for item in self.tree.get_children():
            if (self.is_title(item) and self.tree.set(item, "inc") != SEP
                    and convert.is_subpart(self.tree.set(item, "title"))):
                changed.append(self.row_state(item))
                self.tree.set(item, "inc", SEP)
                self.tree.item(item, tags=(KIND_TAG[SEP],))
        if changed:
            self.remember(changed)
            self.update_reviewed()
            self.update_preview()
        self.status.setText(f"{convert.counted(len(changed), 'apartado')} como separador")

    def apply_profile(self):
        """El perfil fija las opciones que importan para ese lector (PROFILES)."""
        for name, value in PROFILES.get(self.profile_var.get(), {}).items():
            self.fields()[name].set(value)
        # La vista previa en el mismo aparato: «Perfil: Móvil» con la página de un e-reader de 6" no cuadraba
        self.sync_device()
        self.update_preview()

    def spell_process(self):
        """El proceso de ortografía del editor, el mismo de una apertura a otra: arrancarlo y cargar Hunspell
        tardaba 4,4 s cada vez que se abría el editor. Lo que quede por leer era del editor anterior."""
        server = self.spell_server
        if server and server[2].is_alive():
            with contextlib.suppress(queue.Empty, OSError, ValueError, EOFError):
                while True:
                    server[1].get_nowait()
            return server
        self.spell_server = editor.start_spell_process()
        return self.spell_server

    def spanish(self):
        """El libro está en español: las erratas, los calcos, los ecos y la ortografía solo saben de español."""
        return (self.lang_var.get().strip() or "es").lower().startswith("es")

    def lang_changed(self):
        """Otro idioma cambia los avisos del informe; se espera a que se acabe de escribir en el campo."""
        if self.book:
            if self.lang_timer:
                qtk.cancel(self.lang_timer)
            self.lang_timer = qtk.after(600, lambda: self.book and self.update_quality())

    def quality_report(self):
        """convert.quality_report del libro, recordado por su contenido: tarda ~1 s en un libro largo, y
        deshacer, cambiar de tema o abrir el informe lo pedían otra vez con el mismo texto."""
        key = self.report_key()
        if key not in self.reports:
            if len(self.reports) >= 8:  # los últimos estados: basta para deshacer varias veces
                del self.reports[next(iter(self.reports))]
            self.reports[key] = convert.quality_report(self.book, self.echoes_var.get(), self.glossary,
                                                       self.lang_var.get().strip() or "es")
        found = list(self.reports[key]) + self.toc_issues() + self.comment_issues() + self.grammar_issues()
        off, levels = set(self.settings.get("quality_off") or ()), self.settings.get("quality_levels") or {}
        # Opciones → Informe de calidad: los apagados no salen; los de otra gravedad cuentan como ella en la nota
        return [dataclasses.replace(i, level=levels[i.kind]) if levels.get(i.kind) in convert.LEVELS else i
                for i in found if i.kind not in off]

    def grammar_issues(self):
        """Avisos de LanguageTool de los párrafos ya revisados con «Revisar gramática» (su caché junto al libro).
        Recordados por la caché y los bloques: el informe se pide a menudo."""
        if not self.book or not self.pdf:
            return []
        path, lang = _grammar_path(self.pdf), self.lang_var.get().strip() or "es"
        try:
            stamp = path.stat().st_mtime_ns
        except OSError:
            return []
        memo, issues = self.grammar_memo
        if memo and memo[:3] == (str(path), stamp, lang) and memo[3] is self.book.blocks:
            return issues
        issues = grammar.issues(self.book.blocks, grammar.load(path, lang))
        self.grammar_memo = ((str(path), stamp, lang, self.book.blocks), issues)
        return issues

    def grammar_engine(self):
        """(motor, dirección, usuario, clave) de Opciones → Ortografía → Revisión de gramática."""
        data = self.settings.get("grammar") if isinstance(self.settings.get("grammar"), dict) else {}
        engine = data.get("engine") if data.get("engine") in grammar.ENGINES else "local"
        base = {"public": grammar.PUBLIC_URL, "premium": grammar.PREMIUM_URL}.get(engine, str(data.get("url") or ""))
        premium = engine == "premium"
        return (engine, base.strip(), str(data.get("user") or "").strip() if premium else "",
                translate.unprotect(str(data.get("key") or "")) if premium else "")

    def check_grammar(self, parent=None, then=None):
        """«Revisar gramática»: LanguageTool revisa los párrafos sin revisión (nuevos o editados) en el proceso de
        trabajo y sus avisos entran en el informe. El motor local se descarga una vez si el usuario quiere y su
        servidor arranca una vez por sesión. then: al acabar bien (el informe abierto se rellena)."""
        if not self.book:
            return
        engine, base, user, key = self.grammar_engine()
        path, lang = _grammar_path(self.pdf), self.lang_var.get().strip() or "es"
        # Lo que sigue en inglés (ya es «Texto sin traducir») revisado como español solo da avisos sin sentido
        english = not lang.lower().startswith("en")
        texts = [t for t in (convert._plain(b).strip() for b in self.book.blocks if b.kind == "p")
                 if not (english and convert._facts(t)[3])]
        found = grammar.load(path, lang)
        if not any(t and grammar.key(t) not in found for t in texts):
            messagebox.showinfo("Gramática", "Ya está revisado: no hay párrafos nuevos ni cambiados desde la última "
                                "revisión.", parent=parent)
            return
        if engine == "custom" and not base:
            messagebox.showinfo("Gramática", "Falta la dirección del servidor propio: escríbela en Opciones → "
                                "Ortografía.", parent=parent)
            return
        if engine == "premium" and not (user and key):
            messagebox.showinfo("Gramática", "Faltan el usuario y la clave de LanguageTool Premium: escríbelos en "
                                "Opciones → Ortografía.", parent=parent)
            return
        wait, log = 0, ""
        if engine == "local":
            java = shutil.which("java")
            if not java:
                messagebox.showinfo("Gramática", "Revisar la gramática en este equipo necesita Java, que no está "
                                    "instalado.\n\nInstálalo gratis desde java.com y vuelve a pulsar «Revisar "
                                    "gramática», o elige languagetool.org en Opciones → Ortografía.", parent=parent)
                return
            home = sidefiles.SETTINGS.parent
            if not grammar.installed(home):
                if messagebox.askyesno("Gramática", "Para revisar la gramática en este equipo hay que descargar "
                                       f"LanguageTool una vez (unos {grammar.LT_SIZE}, de languagetool.org). "
                                       "¿Descargarlo ahora?", parent=parent):
                    self.run(grammar.download, (str(home),), lambda _: self.check_grammar(parent, then), report=True,
                             busy="Descargando LanguageTool…")
                return
            if not self.lt_server or self.lt_server[0].poll() is not None:
                try:
                    self.lt_server = grammar.start(home, java)
                except OSError as e:
                    messagebox.showerror("Gramática", f"No se pudo arrancar LanguageTool.\n{e}", parent=parent)
                    return
            _, base, log = self.lt_server
            wait = 90  # al arrancar tarda unos segundos; si ya responde, no espera

        def done(result):
            count, matches = result
            self.update_quality()
            self.status.setText(f"Gramática: {count} párrafos revisados, {matches} avisos")
            if then:
                then()

        self.run(grammar.review, (str(path), base, texts, lang, user, key, grammar.LIMITS[engine], wait, log), done,
                 report=True, busy="Revisando gramática…")

    def comment_issues(self):
        """Los comentarios del revisor como avisos «Revisar»: salen en F8, en el informe y al exportarlo. El de un
        párrafo que ya no está sale con su página."""
        if not self.comments:
            return []
        texts = [(k, convert._plain(b).strip()) for k, b in enumerate(self.book.blocks) if b.kind == "p"]
        by_block, issues = dict(texts), []
        for c in self.comments:
            k = _comment_block(self.book.blocks, texts, c)
            text = by_block[k] if k is not None else c["text"]
            issues.append(convert.Issue("comment", k, self.book.blocks[k].page if k is not None else c.get("page", 0),
                                        "Revisar", "Comentario del revisor", c["note"],
                                        "Cuando esté resuelto, quítalo con «Ignorar» (o en el editor, clic derecho → "
                                        "«Quitar comentario»).", convert._cut(text), text=text))
        return issues

    def set_comment(self, k, note):
        """Pone (o cambia, o con note vacía quita) el comentario del párrafo k del libro."""
        texts = [(j, convert._plain(b).strip()) for j, b in enumerate(self.book.blocks) if b.kind == "p"]
        self.comments = [c for c in self.comments if _comment_block(self.book.blocks, texts, c) != k]
        if note.strip():
            self.comments.append({"text": dict(texts)[k][:80], "page": self.book.blocks[k].page, "note": note.strip()})
        self.update_quality()

    def remove_comment(self, issue):
        texts = [(j, convert._plain(b).strip()) for j, b in enumerate(self.book.blocks) if b.kind == "p"]
        self.comments = [c for c in self.comments if not (c["note"] == issue.problem and
                                                          _comment_block(self.book.blocks, texts, c) == issue.block)]
        self.update_quality()

    def toc_issues(self):
        """Avisos del índice impreso del PDF frente a los capítulos de la lista: un título del índice sin
        capítulo (se quedó como subtítulo o no se detectó) y, si el índice es completo, un capítulo que no nombra."""
        toc = self.book.toc
        if not toc:
            return []
        where = next((page for page, _, why in self.book.skipped if why == convert.TOC_SKIPPED), 0)
        rows = [(i, self.tree.set(i, "inc"), convert._key(self.tree.set(i, "title"))) for i in self.tree.get_children()]
        chapters = [(i, key) for i, kind, key in rows if kind == ON]
        issues = []
        for title, page in toc:
            key = convert._key(title)
            if any(convert._toc_match(key, other) for _, other in chapters):
                continue
            row = next((i for i, kind, other in rows if convert._toc_match(key, other)), None)
            if row is not None:  # está en la lista, como subtítulo o quitado: casi seguro un error
                solution = "Si es un capítulo, márcalo como capítulo en la lista (tecla C)."
                block, page, level = int(row), self.book.blocks[int(row)].page, "Revisar"
            else:  # sin título en el texto: a menudo una página de ilustraciones o una nota
                solution = ("Busca el título en la vista previa del PDF; si es un capítulo, escríbelo con «Editar "
                            "texto…» y el estilo Capítulo (Ctrl+T). Si no lo es (ilustraciones, notas), ignora el aviso.")
                block, level = None, "Menor"
            issues.append(convert.Issue("toc", block, page or where, level, f"Falta un capítulo del índice: «{title}»",
                                        f"El índice del PDF (página {where}) lo nombra, pero en la lista no es un capítulo.",
                                        solution, text=title))
        if len(toc) >= 3:  # con dos o menos títulos, el índice no es la lista entera
            keys = [convert._key(title) for title, _ in toc]
            for i, key in chapters:
                if not any(convert._toc_match(key, other) for other in keys):
                    title = self.tree.set(i, "title")
                    issues.append(convert.Issue("toc-extra", int(i), self.book.blocks[int(i)].page, "Menor",
                                                f"Capítulo que no está en el índice: «{title}»",
                                                f"El índice del PDF (página {where}) no lo nombra.",
                                                "Si no es un capítulo (un apartado, una nota), cámbialo a Subtítulo "
                                                "(tecla S) o quítalo (tecla Q).", text=title))
        return issues

    def word_count(self):
        """Palabras de los párrafos del libro: la nota del informe se mide por cada 10 000."""
        return _word_count_fast("\n".join(_plain_fast(b) for b in self.book.blocks if b.kind == "p"))

    def export_report(self, report, score, parent):
        """«Exportar…» del informe de calidad: .html para leerlo sin la app o .csv para Excel."""
        name = f"{self.pdf.stem if self.pdf else self.book.title} - informe de calidad.html"
        chosen = filedialog.asksaveasfilename(initialfile=name, parent=parent,
                                              initialdir=str(self.pdf.parent) if self.pdf else None,
                                              filetypes=[("Página web", "*.html"), ("Tabla para Excel", "*.csv")],
                                              title="Exportar el informe de calidad")
        path = chosen if Path(chosen).suffix else chosen + ".html"
        if not chosen or not qtk.confirm_name(chosen, path, parent):
            return
        try:
            convert.export_report(report, path, self.title_var.get() or self.book.title, score)
        except OSError as e:
            messagebox.showerror("Exportar", f"No se pudo guardar el informe:\n{e.strerror or e}", parent=parent)
            return
        self.status.setText(f"Informe guardado: {Path(path).name}")

    def report_key(self):
        """Lo que mira convert.quality_report del libro: si no cambia, el informe tampoco."""
        b = self.book
        return (b.title, b.cover, tuple(b.candidates), tuple(tuple(s) for s in b.skipped),
                tuple((x.kind, x.page, x.html, x.image, x.keep, x.layout, x.align) for x in b.blocks),
                self.echoes_var.get(), tuple(self.glossary), self.lang_var.get().strip())

    def update_quality(self):
        """Botón de la barra inferior con los avisos del informe de calidad: dice qué falta antes de generar,
        en rojo si hay algo grave."""
        report = [i for i in self.quality_report() if _issue_key(i) not in self.ignored] if self.book else []
        graves = sum(i.level == "Grave" for i in report)
        rest = _quality_summary([i for i in report if i.level != "Grave"])
        if graves:
            text = ("▲ 1 aviso grave: revísalo antes de generar" if graves == 1
                    else f"▲ {graves} avisos graves: revísalos antes de generar") + (f" · {rest}" if rest else "")
        else:
            text = f"▲ {rest}" if rest else "✓ Sin avisos" if self.book else "Calidad"
        self.quality_btn.setText(text)
        self.quality_btn.setObjectName("warn" if graves else "" if report or not self.book else "ok")
        self.quality_btn.style().unpolish(self.quality_btn)
        self.quality_btn.style().polish(self.quality_btn)
        self.quality_btn.setEnabled(bool(self.book))

    def quality(self):
        """Informe de calidad (convert.quality_report). Arriba, de un vistazo: la nota en un anillo, cuántos hay de
        cada gravedad (un clic filtra), los tipos más frecuentes y un cuadro por capítulo (un clic filtra). Debajo,
        los avisos agrupados por tipo y, del elegido, el problema, la solución, el párrafo con lo señalado
        resaltado y el arreglo como un diff. «Arreglar todos» enseña antes la lista para marcar o desmarcar. Al
        elegir un aviso, las vistas previas de la ventana principal van a él."""
        if not self.book or self.raise_tool("quality_window"):
            return
        win, column = self.dialog("Informe de calidad")
        win.resize(1120, 660)  # cabe en 1366x728 con la barra de tareas
        levels = theme.level_colors(self.dark)
        state = {"report": [], "places": [], "all": [], "score": 100, "kind": "", "chapter": -1, "groups": {}}
        show = qtk.Var("Todos")
        # --- resumen
        ring = report.ScoreRing(self.dark)
        summary = _label("", "title")  # «Nota 64/100 · 8 por revisar · 290 menores», en una línea
        chips = {}
        chip_row = QHBoxLayout()
        chip_row.setSpacing(theme.SPACE["gap"])
        for name in ["Todos"] + [LEVEL_PLURAL[level].capitalize() for level in convert.LEVELS] + ["Ignorados"]:
            chip = QPushButton(name, objectName="chip", checkable=True)
            chip.clicked.connect(lambda _=False, n=name: (show.set(n), fill()))
            chips[name] = chip
            chip_row.addWidget(chip)
        chip_row.addStretch(1)
        filters = _label("", "muted")
        clear_filter = _button("Quitar filtro", lambda: (state.update(kind="", chapter=-1), fill()))
        options_btn = _button("Opciones del informe…", lambda: self.open_options(
            "Informe de calidad", on_close=lambda: shiboken6.isValid(win) and fill()))
        export_btn = _button("Exportar…", lambda: self.export_report(state["all"], state["score"], win))
        export_btn.setToolTip("Guardar el informe como página web (HTML) o tabla para Excel (CSV), para otra persona")
        grammar_btn = _button("Revisar gramática", lambda: self.check_grammar(
            win, then=lambda: shiboken6.isValid(win) and fill()))
        grammar_btn.setToolTip("LanguageTool busca tildes, concordancia y queísmo; solo revisa lo nuevo o editado. "
                               "Dónde corre, en Opciones → Ortografía")
        bars = report.KindBars(self.dark)
        bars.picked.connect(lambda kind: (state.update(kind=kind), fill()))
        strip = report.ChapterStrip(self.dark)
        strip.picked.connect(lambda n: (state.update(chapter=n), fill()))
        head = QVBoxLayout()
        head.setSpacing(theme.SPACE["gap"])
        head.addWidget(summary)
        head.addLayout(chip_row)
        head.addLayout(_row(filters, clear_filter, 1))
        kinds_box = QVBoxLayout()
        kinds_box.setSpacing(2)
        kinds_label = _label("Tipos más frecuentes · clic para ver solo ese", "muted")
        kinds_box.addWidget(kinds_label)
        kinds_box.addWidget(bars)
        kinds_box.addStretch(1)
        actions = QVBoxLayout()
        actions.addWidget(grammar_btn)
        actions.addWidget(options_btn)
        actions.addWidget(export_btn)
        actions.addStretch(1)
        # En tres filas: en una sola, las fichas, las barras y los botones no cabían en 1093 px (125 %)
        column.addLayout(_row(ring, head, 1, spacing=theme.SPACE["section"]))
        middle = _row(kinds_box, actions, spacing=theme.SPACE["section"])
        middle.setStretch(0, 1)
        column.addLayout(middle)
        strip_label = _label("Capítulos", "muted")  # corto: más largo, el informe no cabía en 1093 px (125 %)
        strip_label.setToolTip("Avisos de cada capítulo: cuanto más intenso el color, más avisos; un clic deja solo los suyos")
        column.addLayout(_row(strip_label, strip, spacing=theme.SPACE["pad"]))
        # --- lista y detalle; sin nada que enseñar, en su lugar un aviso en el medio (vacíos parecían rotos)
        body = QStackedWidget()
        column.addWidget(body, 1)
        panes = QSplitter(Qt.Orientation.Horizontal)
        body.addWidget(panes)
        empty = QWidget()
        empty_column = QVBoxLayout(empty)
        empty_column.addStretch(1)
        empty_icon = _label(theme.ICONS["ok"])
        empty_icon.setStyleSheet(f"font-size: 40pt; color: {theme.colors(self.dark)['ok']};")
        empty_title = _label("", "big")
        empty_hint = _label("", "muted")
        empty_hint.setWordWrap(True)
        empty_hint.setAlignment(Qt.AlignmentFlag.AlignHCenter)
        for widget in (empty_icon, empty_title):
            empty_column.addWidget(widget, 0, Qt.AlignmentFlag.AlignHCenter)
        empty_column.addWidget(empty_hint)  # a lo ancho: centrada en el layout, la línea ajustada salía cortada
        empty_column.addStretch(1)
        body.addWidget(empty)
        # El aviso primero y sin columna de gravedad: la dice el color, y el grupo la nombra (antes cada fila
        # repetía «● Menor» y el grupo ponía «N avisos» bajo «Dónde»: parecía otra fila más)
        table = qtk.RowList(("title", "where", "page"), {"title": "Aviso", "where": "Dónde", "page": "Pág."},
                            {"where": 118, "page": 42})
        table.setMinimumWidth(300)  # con 380 el informe pedía 1164 px y no cabía en 1093 (125 %)
        for level, color in levels.items():
            table.tag_configure(level, foreground=color)
        bold = QFont(table.font())
        bold.setWeight(QFont.Weight.DemiBold)
        table.tag_configure("group", font=bold)
        table.double_clicked.connect(lambda _: open_issue())  # doble clic: al editor, en el trozo exacto
        table.bind_key(Qt.Key.Key_E, lambda: open_issue())  # la solución lo dice: «(tecla E)»
        panes.addWidget(table)
        right = QWidget()
        side = QVBoxLayout(right)
        side.setContentsMargins(theme.SPACE["section"], 0, 0, 0)
        # El detalle con su barra: entero pedía 752 px de alto y la ventana no cabía en 1366x728
        detail = QScrollArea()
        detail.setWidgetResizable(True)
        detail.setFrameShape(QFrame.Shape.NoFrame)
        detail.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        detail.setWidget(right)
        heading = _label("", "title")
        heading.setWordWrap(True)
        side.addWidget(heading)
        place = _label("", "muted")  # capítulo › subtítulo · párrafo N de M · página
        place.setWordWrap(True)
        side.addWidget(place)
        texts = {}
        for name, caption in (("problem", "Problema"), ("solution", "Solución")):
            side.addWidget(_label(caption, "section"))  # en seminegrita: en gris pesaban menos que el texto
            texts[name] = QLabel()
            texts[name].setWordWrap(True)
            texts[name].setTextFormat(Qt.TextFormat.PlainText)  # un «<i>» de un comentario no es HTML aquí
            side.addWidget(texts[name])
        previews = {}
        after_label = _label("Arreglo", "section")
        no_fix = _label("Sin arreglo automático: sigue la solución.", "muted")
        no_fix.setWordWrap(True)
        no_fix.setContentsMargins(theme.SPACE["section"], 0, 0, 0)
        no_fix.hide()
        for name, caption in (("before", "En el texto"), ("after", "Arreglo")):
            side.addWidget(after_label if name == "after" else _label(caption, "section"))
            box = QTextBrowser()
            box.setOpenLinks(False)
            box.setFixedHeight(80)
            side.addWidget(box)
            previews[name] = box
        legend = _label("¶ marca un salto de párrafo", "muted")
        side.addWidget(legend)
        fix_btn = _button("Arreglar", lambda: apply([chosen_issue()]), "primary")
        all_btn = _button("Arreglar todos", lambda: confirm_all(same_kind(chosen_kind())))
        all_btn.setToolTip("Arreglar todos los avisos automáticos de este tipo")
        ignore_btn = _button("Ignorar", lambda: ignore(chosen_issue()))
        edit_btn = _button("Abrir en el editor", lambda: open_issue())
        edit_btn.setToolTip("Abre el capítulo con el trozo del aviso elegido (también con doble clic en la lista o la tecla E)")
        side.addStretch(1)
        aside = QWidget()  # el detalle se desplaza; los botones, siempre a la vista debajo
        aside_column = QVBoxLayout(aside)
        aside_column.setContentsMargins(0, 0, 0, 0)
        aside_column.addWidget(detail, 1)
        aside_column.addWidget(no_fix)  # fuera del área con scroll: bajo su borde, el aviso no se veía
        actions_row = _row(fix_btn, all_btn, edit_btn, 1, ignore_btn)
        actions_row.setContentsMargins(theme.SPACE["section"], 0, 0, 0)
        aside_column.addLayout(actions_row)
        panes.addWidget(aside)
        panes.setSizes([620, 500])
        _lock(panes)  # las listas tienen su tamaño
        column.addSpacing(4)
        column.addLayout(_row(1, _button("Cerrar", win.close)))

        def chosen_issue():
            chosen = table.selection()
            return state["report"][int(chosen[0])] if chosen and not chosen[0].startswith("k:") else None

        def chosen_kind():
            chosen = table.selection()
            if not chosen:
                return ""
            return chosen[0][2:] if chosen[0].startswith("k:") else state["report"][int(chosen[0])].kind

        def open_issue():
            issue = chosen_issue()
            if issue:
                self.edit_issue(issue)

        def kind_title(issue):
            """El nombre del tipo, sin lo de cada aviso: «Párrafo muy largo (900 caracteres)» -> «Párrafo muy largo»."""
            return re.sub(r"\s*(\([^)]*\)|:\s*«.*)$", "", issue.title)

        def sections():
            """[(título, inicio, fin)] de los capítulos del libro, como el editor: lo de antes del primero, aparte."""
            heads = self.section_heads() + [len(self.book.blocks)]
            found = [("Inicio del libro", 0, heads[0])] if heads[0] > 0 else []
            return found + [(self.tree.set(str(k), "title"), k, end) for k, end in zip(heads, heads[1:])]

        def fill(select=None):
            state["fill_id"] = fill_id = state.get("fill_id", 0) + 1
            state["pending"] = {}
            everything = self.quality_report()
            ignored_set = {tuple(k) for k in self.ignored}
            ignored, reported = [], []
            for i in everything:
                (ignored if tuple(_issue_key(i)) in ignored_set else reported).append(i)
            parts = sections()
            # Conteo de palabras por capítulo en una sola pasada (también da el total para la nota)
            chapter_words = [_word_count_fast("\n".join(_plain_fast(b) for b in self.book.blocks[s:e] if b.kind == "p"))
                             for _, s, e in parts]
            total_words = sum(chapter_words) if parts else self.word_count()
            state["all"], state["score"] = reported, convert.quality_score(reported, total_words)
            ring.set_score(state["score"])
            # Sin «Nota 98/100»: el anillo de al lado ya dice «98 de 100» (salía dos veces)
            summary.setText((_quality_summary(reported) or "No se encontró nada sospechoso.")
                            + (f" · {convert.counted(len(ignored), 'ignorado')}" if ignored else ""))
            level_counts = collections.Counter(LEVEL_PLURAL[i.level].capitalize() for i in reported)
            for name, chip in chips.items():
                count = len(reported) if name == "Todos" else len(ignored) if name == "Ignorados" else level_counts[name]
                chip.setText(f"{name} ({count})")
                chip.setChecked(name == show.get())
            base = ignored if show.get() == "Ignorados" else [
                i for i in reported if show.get() == "Todos" or LEVEL_PLURAL[i.level].capitalize() == show.get()]
            # tipos y capítulos, de lo que deja la gravedad elegida: un clic en ellos filtra un poco más
            counts = collections.Counter(i.kind for i in base)
            first = {i.kind: i for i in reversed(base)}
            bars.set_rows([(kind, kind_title(first[kind]), n, first[kind].level) for kind, n in counts.most_common()],
                          state["kind"])
            starts = [s for _, s, _ in parts]
            per_chapter = [[] for _ in parts]
            if starts:
                for i in base:
                    if i.block is not None:
                        idx = bisect.bisect_right(starts, i.block) - 1
                        if 0 <= idx < len(parts) and i.block < parts[idx][2]:
                            per_chapter[idx].append(i)
            strip.set_cells([(title, len(found), n,
                              next((lv for lv in convert.LEVELS if any(i.level == lv for i in found)), ""),
                              {lv: sum(i.level == lv for i in found) for lv in convert.LEVELS
                               if any(i.level == lv for i in found)})
                             for (title, _, _), found, n in zip(parts, per_chapter, chapter_words)],
                            state["chapter"])
            ch_bounds = (parts[state["chapter"]][1], parts[state["chapter"]][2]) if 0 <= state["chapter"] < len(parts) else None
            shown = [i for i in base if (not state["kind"] or i.kind == state["kind"])
                     and (ch_bounds is None or (i.block is not None and ch_bounds[0] <= i.block < ch_bounds[1]))]
            notes = ([f"tipo «{kind_title(first[state['kind']])}»"] if state["kind"] in first else []) + (
                [f"«{parts[state['chapter']][0]}»"] if 0 <= state["chapter"] < len(parts) else [])
            filters.setText(("Solo " + " · ".join(notes)) if notes else "")
            clear_filter.setVisible(bool(notes))
            state["report"] = shown
            clean = not reported and show.get() != "Ignorados"
            for widget in (strip_label, strip):  # sin avisos, cuadros grises sobran
                widget.setVisible(not clean)
            kinds_label.setVisible(bool(base))
            bars.setVisible(bool(base))
            body.setCurrentWidget(panes if shown else empty)
            empty_icon.setVisible(clean)
            empty_title.setText("Todo en orden" if clean else "Ningún aviso con este filtro")
            empty_hint.setText(
                ("El informe no encontró nada sospechoso en el libro: ni restos del PDF, ni puntuación rara, ni "
                 "párrafos cortados." + (f" Hay {convert.counted(len(ignored), 'aviso ignorado', 'avisos ignorados')}"
                                         ": míralos en «Ignorados»." if ignored else ""))
                if clean else "Elige «Todos» o quita el filtro para ver los demás avisos.")
            ignore_btn.setText("No ignorar" if show.get() == "Ignorados" else "Ignorar")
            win.setWindowTitle("Informe de calidad")
            state["places"] = self.issue_places(shown)
            by_kind = collections.defaultdict(list)
            for k, found in enumerate(shown):
                by_kind[found.kind].append((k, found))
            order = sorted(by_kind.items(),
                           key=lambda kv: (convert.LEVELS.index(kv[1][0][1].level), -len(kv[1])))
            groups = state["groups"] = {}
            all_rows = [str(k) for _, items in order for k, _ in items]
            target_iid = (all_rows[min(select, len(all_rows) - 1)] if isinstance(select, int)
                          else all_rows[0]) if all_rows else None
            # Primer pintado rápido: se insertan las cabeceras y hasta 60 filas de golpe; el resto (grupos
            # numerosos o plegados) entra por tandas con qtk.after(0, …) para no bloquear la ventana
            sync_budget = 60
            pending = state["pending"]
            state["filling"] = True
            table.setUpdatesEnabled(False)
            try:
                table.delete(*table.get_children())
                for kind, items in order:
                    n = len(items)
                    issue = items[0][1]
                    gid = f"k:{kind}"
                    table.insert("", "end", iid=gid, values=(f"{kind_title(issue)} ({n})", "", ""),
                                 tags=(issue.level, "group"))
                    table.rows[gid].setFirstColumnSpanned(True)  # el grupo, de lado a lado: un encabezado, no una fila
                    table.rows[gid].setToolTip(0, f"{convert.counted(n, 'aviso')} · {LEVEL_NAMES[issue.level][n != 1]}")
                    groups[kind] = [str(k) for k, _ in items]
                    row_specs = [(str(k), (found.title, state["places"][k][0], found.page), (found.level,))
                                 for k, found in items]
                    expanded = n <= 25 or len(order) == 1
                    has_target = target_iid in groups[kind]
                    take = min(n, max(sync_budget, groups[kind].index(target_iid) + 1 if has_target else 0)) if (
                        expanded or has_target) else 0
                    if take:
                        table.insert_batch(gid, row_specs[:take])
                        sync_budget = max(0, sync_budget - take)
                    if take < n:
                        pending[gid] = row_specs[take:]
                    table.rows[gid].setExpanded(expanded)  # los muy numerosos, plegados
            finally:
                state["filling"] = False
                table.setUpdatesEnabled(True)
            # El aviso que se elige solo al abrir o filtrar no mueve la ventana principal: llevarla a su capítulo
            # rehacía el EPUB de la vista previa y congelaba 0,7 s. Las vistas siguen al aviso que elige el usuario
            state["quiet"] = select is None
            if target_iid:
                table.selection_set(target_iid)
                table.see(target_iid)
            else:
                pick()
            state["quiet"] = False
            if pending:
                def drain():
                    if fill_id != state.get("fill_id") or not shiboken6.isValid(win):
                        return
                    todo = state.get("pending")
                    if not todo:
                        return
                    left = 200
                    table.setUpdatesEnabled(False)
                    try:
                        for gid in list(todo):
                            if left <= 0:
                                break
                            chunk = todo[gid][:left]
                            del todo[gid][:left]
                            if not todo[gid]:
                                del todo[gid]
                            if table.exists(gid):
                                table.insert_batch(gid, chunk)
                            left -= len(chunk)
                    finally:
                        table.setUpdatesEnabled(True)
                    if todo:
                        qtk.after(0, drain)

                qtk.after(0, drain)

        def same_kind(kind):
            return [i for i in state["report"] if i.kind == kind and i.edit]

        def pick():
            issue, kind = chosen_issue(), chosen_kind()
            group = [state["report"][int(k)] for k in state["groups"].get(kind, [])] if kind and not issue else []
            shown = issue or (group[0] if group else None)
            heading.setText(issue.title if issue else (f"{group[0].title.split(' (')[0]} · "
                                                        f"{convert.counted(len(group), 'aviso')}" if group else ""))
            cur_levels = theme.level_colors(self.dark)
            heading.setStyleSheet(f"color: {cur_levels[shown.level]};" if shown else "")
            place.setText(state["places"][int(table.selection()[0])][1] if issue else
                          ("Elige uno en la lista para verlo en el texto" if group else ""))
            texts["problem"].setText(shown.problem if shown else "")
            texts["solution"].setText(shown.solution if shown else "")
            if issue:
                block = self.book.blocks[issue.block] if issue.block is not None and issue.block < len(
                    self.book.blocks) else None
                paragraph = convert.shown_text(block, issue.block) if block is not None else issue.before
                previews["before"].setHtml(report.marked_html(paragraph.strip(), issue.span and (
                    issue.span[0] - (len(paragraph) - len(paragraph.lstrip())),
                    issue.span[1] - (len(paragraph) - len(paragraph.lstrip()))), self.dark)
                    if paragraph.strip() else html.escape(f"(texto de la página {issue.page} del original: míralo "
                                                          "en la vista previa)"))
                has_fix = bool(issue.edit)
                after_label.setVisible(has_fix)
                previews["after"].setVisible(has_fix)
                no_fix.setVisible(not has_fix)
                if issue.edit and issue.after:
                    previews["after"].setHtml(report.diff_html(issue.before, issue.after, self.dark))
                elif issue.edit:  # el arreglo quita el párrafo entero
                    previews["after"].setHtml(report.diff_html(issue.before, "", self.dark) + " <i>(se quita)</i>")
                else:
                    previews["after"].setHtml(html.escape("Sin arreglo automático: sigue la solución."))
            else:
                after_label.setVisible(True)
                previews["after"].setVisible(True)
                no_fix.setVisible(False)
                for box in previews.values():
                    box.clear()
            legend.setVisible(bool(issue and "¶" in (issue.before + issue.after)))
            fixable = bool(issue and issue.edit)
            fix_btn.setEnabled(fixable)
            # Desactivado, «Arreglar» no se dibuja como un botón principal gris: pasa a secundario
            if fix_btn.objectName() != ("primary" if fixable else ""):
                fix_btn.setObjectName("primary" if fixable else "")
                fix_btn.style().unpolish(fix_btn)
                fix_btn.style().polish(fix_btn)
            lacks_fix = bool(shown and not shown.edit)  # los controles siguen a la vista: el tooltip dice por qué no
            no_fix_tip = "Este aviso no tiene arreglo automático: corrígelo con «Abrir en el editor»."
            fix_btn.setToolTip(no_fix_tip if issue and not fixable else "")
            ignore_btn.setEnabled(bool(issue))
            edit_btn.setEnabled(bool(issue))
            count = len(same_kind(kind)) if kind else 0
            all_btn.setText(f"Arreglar todos ({count})")
            all_btn.setEnabled(count > 1 or (count == 1 and not issue))
            all_btn.setToolTip(no_fix_tip if lacks_fix and not all_btn.isEnabled()
                               else "Arreglar todos los avisos automáticos de este tipo")
            if issue and not state.get("quiet"):  # vistas previas, después: dibujar el PDF y el EPUB congelaba 0,6 s
                state["move"] = token = state.get("move", 0) + 1
                qtk.after(0, lambda: token == state["move"] and shiboken6.isValid(win) and move_previews(issue))

        def move_previews(issue):
            """Lleva las vistas previas de la ventana principal al aviso: solo el último elegido, si se pasó deprisa."""
            term = " ".join(issue.text.split()[:6])
            if issue.block is None or not term:
                self.show_found(issue.page, term)
            else:
                self.show_match(issue.block, issue.page, term)

        def recolor(dark):
            ring.set_dark(dark)
            bars.set_dark(dark)
            strip.set_dark(dark)
            for level, color in theme.level_colors(dark).items():
                table.tag_configure(level, foreground=color)
            empty_icon.setStyleSheet(f"font-size: 40pt; color: {theme.colors(dark)['ok']};")
            pick()

        win.recolor = recolor

        def apply(issues):
            # De atrás adelante, y sin pisarse: un arreglo que toca lo que otro ya cambió se deja para luego
            edits, limit = [], len(self.book.blocks) + 1
            for issue in sorted(issues, key=lambda i: -i.edit[0]):
                if issue.edit[1] <= limit:
                    edits.append(issue.edit)
                    limit = issue.edit[0]
            self.apply_fixes(edits, f"{convert.counted(len(edits), 'aviso arreglado', 'avisos arreglados')} · Ctrl+Z para deshacer")
            fill(position())

        def position():
            chosen = table.selection()
            rows = [iid for kind in state["groups"] for iid in state["groups"][kind]]
            return rows.index(chosen[0]) if chosen and chosen[0] in rows else 0

        def confirm_all(issues):
            """Antes de «Arreglar todos»: cada cambio con su casilla; solo los marcados, en un único Ctrl+Z."""
            if not issues:
                return
            box, layout = self.dialog("Arreglar todos", parent=win)
            box.resize(760, 460)
            layout.addWidget(_label(f"{issues[0].title.split(' (')[0]}: desmarca los que no quieras cambiar", "title"))
            listing = QListWidget()
            for issue in issues:
                change = report.change_snippet(issue.before, issue.after) if issue.after else f"se quita: {issue.before}"
                item = QListWidgetItem(f"pág. {issue.page} · {change}")
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(Qt.CheckState.Checked)
                item.setToolTip(f"Ahora: {issue.before}\nCon el arreglo: {issue.after or '(se quita)'}")
                listing.addItem(item)
            layout.addWidget(listing, 1)

            def marked():
                return [issue for n, issue in enumerate(issues) if listing.item(n).checkState() == Qt.CheckState.Checked]

            def mark(on):
                for n in range(listing.count()):
                    listing.item(n).setCheckState(Qt.CheckState.Checked if on else Qt.CheckState.Unchecked)

            def go():
                chosen = marked()
                box.close()
                if chosen:
                    apply(chosen)

            go_btn = _button(f"Arreglar {len(issues)}", go, "primary")
            listing.itemChanged.connect(lambda _: (go_btn.setText(f"Arreglar {len(marked())}"),
                                                   go_btn.setEnabled(bool(marked()))))
            layout.addLayout(_row(_button("Marcar todos", lambda: mark(True)),
                                  _button("Desmarcar todos", lambda: mark(False)), 1, go_btn,
                                  _button("Cancelar", box.close)))
            box.parts = {"list": listing, "go": go, "mark": mark}
            box.show()
            self.fix_all_window = box

        def ignore(issue):
            """Ignorar (o volver a mostrar) un aviso: se recuerda en la revisión. Un comentario del revisor se quita."""
            if issue is None:
                return
            key = _issue_key(issue)
            if issue.kind == "comment":
                self.remove_comment(issue)
            else:
                self.ignored = [k for k in self.ignored if k != key] if key in self.ignored else self.ignored + [key]
            self.update_quality()
            fill(position())

        def flush_group(item):
            if state.get("filling"):  # el primer pintado ya dejó las visibles; el resto entra por tandas
                return
            gid = item.data(0, qtk.IID)
            rest = state.get("pending", {}).get(gid)
            if rest and table.exists(gid):
                chunk = rest[:200]
                del rest[:200]
                if not rest:
                    state["pending"].pop(gid, None)
                table.insert_batch(gid, chunk)

        table.itemExpanded.connect(flush_group)
        table.selected.connect(pick)
        QApplication.setOverrideCursor(Qt.CursorShape.WaitCursor)
        try:
            fill()
        finally:
            QApplication.restoreOverrideCursor()
        win.show()
        win.parts = {"table": table, "summary": summary, "heading": heading, "texts": texts, "previews": previews,
                     "fix": fix_btn, "all": all_btn, "ignore": ignore_btn, "show": show, "fill": fill,
                     "echoes": options_btn, "place": place, "edit": edit_btn, "no_fix": no_fix, "ring": ring, "chips": chips,
                     "bars": bars, "strip": strip, "filters": filters, "clear": clear_filter,
                     "empty": empty, "empty_title": empty_title,
                     "rows": lambda: [iid for kind in state["groups"] for iid in state["groups"][kind]],
                     "state": state}
        self.quality_window = win

    def series_panel(self):
        """Los tomos de la carpeta con su estado; doble clic abre uno."""
        folder = self.pdf.parent if self.pdf else filedialog.askdirectory(initialdir=self.settings.get("folder"))
        if not folder:
            return
        # El nombre de la serie del libro abierto; si no, el de la carpeta («Serie · pdf» no decía nada)
        series = self.series_var.get().strip() if self.pdf and Path(folder) == Path(self.pdf).parent else ""
        win, column = self.dialog(f"Serie · {series or Path(folder).name}")
        # «Avisos del EPUB»: los de check_epub al generar, no los del informe de calidad (decía «Ninguno» con 12)
        warn_w = max(140, self.root.fontMetrics().horizontalAdvance("Avisos del EPUB") + 28)
        table = qtk.RowList(("pdf", "state", "warn", "sent"),
                            {"pdf": "Tomo", "state": "Estado", "warn": "Avisos del EPUB", "sent": "Enviado"},
                            {"state": 200, "warn": warn_w, "sent": 130}, stretch="pdf")
        table.setWordWrap(False)
        table.setMinimumSize(800, 420)
        sources = _sources(folder)
        missing = _missing_volumes(sources)
        if missing:
            column.addWidget(_label(missing, "warn"))
        for pdf in sources:
            state = _read_review(pdf)
            problems = state.get("problems") if state else None
            warn = "—" if problems is None or not _volume_epub(pdf).exists() else len(problems) or "Ninguno"
            table.insert("", "end", iid=str(pdf), values=(pdf.name, _volume_status(pdf), warn,
                                                          _sent_text(_volume_epub(pdf))))
        def open_selected():
            if table.selection():
                self.open_path(table.selection()[0])
                win.close()

        open_btn = _button("Abrir", open_selected, "primary")
        open_btn.setEnabled(False)
        table.selected.connect(lambda: open_btn.setEnabled(bool(table.selection())))
        table.double_clicked.connect(lambda _: open_selected())
        # Al abrir queda elegido el tomo actual (o el primero) para que «Abrir» responda sin un clic previo
        children = table.get_children()
        if children:
            current = (str(self.pdf) if self.pdf and table.exists(str(self.pdf)) else
                       next((i for i in children if self.pdf
                             and os.path.normcase(os.path.abspath(i)) == os.path.normcase(os.path.abspath(self.pdf))),
                            children[0]))
            table.selection_set(current)
            table.see(current)
            open_btn.setEnabled(True)
        column.addWidget(table, 1)
        column.addLayout(_row(_label("Doble clic o «Abrir» para abrir el tomo", "muted"), 1,
                              open_btn, _button("Cerrar", win.close)))
        win.show()
        self.series_window = win, table

    def omnibus(self):
        """Volumen recopilatorio: varios PDF (en orden de nombre) en un solo EPUB (ver _omnibus)."""
        if self.done:  # trabajo en curso: el menú no se desactiva como los botones
            return
        paths = filedialog.askopenfilenames(filetypes=[("PDF o EPUB", "*.pdf *.epub")], initialdir=self.settings.get("folder"),
                                            title="Tomos del recopilatorio")
        if len(paths) < 2:
            if paths:
                messagebox.showinfo("Volumen recopilatorio", "Elige al menos dos tomos.")
            return
        pdfs = sorted(paths)
        chosen = filedialog.asksaveasfilename(filetypes=[("EPUB", "*.epub")], initialdir=Path(pdfs[0]).parent,
                                              initialfile=_epub_name("Recopilatorio", self.kepub_var.get()))
        out = _epub_name(chosen, self.kepub_var.get())
        if not chosen or not qtk.confirm_name(chosen, out):
            return
        self.save_review()  # el tomo abierto entra con lo revisado hasta ahora
        options = self.new_book_options()
        options["replacements"] = self.replacements
        self.run(_omnibus, (pdfs, out, options), lambda problems: self.saved(out, problems, of_book=False), report=True,
                 busy="Preparando el recopilatorio…", partial=[convert.partial_path(out)])

    def show_shortcuts(self):
        """Herramientas → «Atajos de teclado…»: una tabla por grupo, cada tecla dibujada como una tecla."""
        win, column = self.dialog("Atajos de teclado")
        search = QLineEdit(placeholderText="Buscar atajo o acción…")
        search.setClearButtonEnabled(True)
        column.addWidget(search)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        inner = QWidget()
        grid = QGridLayout(inner)
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(6)
        row = 0
        groups_ui = []
        for group, keys in SHORTCUT_GROUPS:
            title = _label(group, "title")
            grid.addWidget(title, row, 0, 1, 2)
            row += 1
            entries = []
            for combo, action in keys:
                # En su propio widget: en un layout anidado, la rejilla no se enteraba del alto con el QSS de las
                # teclas y las dejaba aplastadas, con un hueco al final
                keys_box = QWidget()
                keys_row = QHBoxLayout(keys_box)
                keys_row.setContentsMargins(0, 0, 0, 0)
                keys_row.setSpacing(4)
                for n, alternative in enumerate(combo.split(" / ")):
                    if n:
                        keys_row.addWidget(_label("o", "muted"))
                    for m, key in enumerate(alternative.split("+")):
                        if m:
                            keys_row.addWidget(_label("+", "muted"))
                        cap = QLabel(key, objectName="key")
                        cap.setProperty("sign", len(key) == 1 and not key.isalnum())
                        keys_row.addWidget(cap)
                keys_row.addStretch(1)
                action_lbl = _label(action)
                grid.addWidget(keys_box, row, 0)
                grid.addWidget(action_lbl, row, 1)
                entries.append((f"{combo} {action}".lower(), keys_box, action_lbl))
                row += 1
            groups_ui.append((title, entries))
            grid.setRowMinimumHeight(row, 10)
            row += 1
        grid.setColumnStretch(1, 1)
        grid.setRowStretch(row, 1)

        def filter_keys(text):
            needle = options.fold(text.strip())
            for title, entries in groups_ui:
                any_hit = False
                for hay, keys_box, action_lbl in entries:
                    hit = not needle or needle in options.fold(hay)
                    keys_box.setVisible(hit)
                    action_lbl.setVisible(hit)
                    any_hit = any_hit or hit
                title.setVisible(any_hit)

        search.textChanged.connect(filter_keys)
        scroll.setWidget(inner)
        column.addWidget(scroll, 1)
        column.addLayout(_row(1, _button("Cerrar", win.close, "primary")))
        win.resize(660, 620)
        win.show()
        self.shortcuts_window = win

    def open_log(self):
        """Abre registro.log (lo que hizo cada parte de la app) con el editor de texto de Windows."""
        log = registro.path(sidefiles.SETTINGS.parent)
        if not log.is_file():
            messagebox.showinfo("Registro", f"Aún no hay nada apuntado en:\n{log}")
            return
        os.startfile(log)

    def maybe_check_updates(self):
        """Comprobación discreta al abrir (solo en .exe, una vez al día y si está activa en Opciones)."""
        if getattr(sys, "frozen", False) and updater.should_auto_check(self.settings):
            self.check_updates(silent=True)

    def check_updates(self, silent=False):
        """Herramientas → «Buscar actualizaciones…»: consulta GitHub Releases en segundo plano."""
        if getattr(self, "_checking_updates", False):
            if not silent:
                self.status.setText("Ya se están buscando actualizaciones…")
            return
        self._checking_updates = True
        if not silent:
            self.status.setText("Buscando actualizaciones…")
        box = queue.Queue()

        def fetch():
            try:
                box.put(("ok", updater.check_latest()))
            except Exception as e:
                box.put(("err", str(e)))

        def poll():
            try:
                kind, value = box.get_nowait()
            except queue.Empty:
                return
            timer.stop()
            self._checking_updates = False
            if not shiboken6.isValid(self.root):
                return
            if kind == "err":
                if not silent:
                    self.status.setText("No se pudieron buscar actualizaciones")
                    messagebox.showerror("Actualizaciones", value)
                return
            self.settings["last_update_check"] = time.time()
            self.save_settings()
            if value is None:
                if not silent:
                    self.status.setText(f"{APP_NAME} v{updater.APP_VERSION} está al día")
                    messagebox.showinfo(
                        "Actualizaciones",
                        f"Ya tienes la última versión de {APP_NAME} (v{updater.APP_VERSION}).",
                    )
                return
            if silent and self.settings.get("skipped_update") == value.tag:
                return
            if not silent:
                self.status.setText(f"Nueva versión disponible: {value.tag}")
            self.show_update_dialog(value)

        timer = QTimer(self.root)
        timer.timeout.connect(poll)
        timer.start(80)
        self._update_check_timer = timer
        threading.Thread(target=fetch, daemon=True).start()

    def show_update_dialog(self, release):
        """Muestra las novedades de una versión nueva y permite actualizar con el instalador o abrir GitHub."""
        existing = getattr(self, "update_window", None)
        if existing and shiboken6.isValid(existing) and existing.isVisible():
            existing.raise_()
            existing.activateWindow()
            return existing
        win, column = self.dialog("Actualización disponible")
        mode = updater.install_mode()
        can_install = mode == "installed" and bool(release.setup_url)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 2)
        header.setSpacing(12)
        logo = None
        if ICON.is_file():
            logo = QLabel()
            logo.setPixmap(QIcon(str(ICON)).pixmap(QSize(44, 44)))
            logo.setFixedSize(44, 44)
            logo.setAlignment(Qt.AlignmentFlag.AlignCenter)
            header.addWidget(logo, 0, Qt.AlignmentFlag.AlignVCenter)
        titles = QVBoxLayout()
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(2)
        titles.setAlignment(Qt.AlignmentFlag.AlignVCenter)
        headline = f"Hay una versión nueva: {APP_NAME} {release.tag}"
        titles.addWidget(_label(headline, "title"))
        extra = " (versión preliminar, para probar)" if release.prerelease else ""  # de la nueva, no de la actual
        titles.addWidget(_label(f"v{updater.APP_VERSION}  →  {release.tag}{extra}", "muted"))
        header.addLayout(titles, 1)
        column.addLayout(header)

        notes = QTextBrowser()
        notes.setOpenExternalLinks(True)
        notes.document().setDocumentMargin(10)
        notes.setMarkdown(updater.spanish_notes(release.notes) if release.notes else
                          "Consulta los cambios completos en GitHub.")
        column.addWidget(notes, 1)

        if not can_install:
            if mode == "portable":
                hint = ("Usas la versión portable: descarga el nuevo .zip desde GitHub y descomprímelo conservando tu "
                        "carpeta «datos».")
            elif mode == "source":
                hint = "Ejecutando desde código fuente: puedes descargar la nueva versión en GitHub o actualizar con git."
            else:
                hint = "Esta versión no incluye un instalador automático: puedes descargarla desde GitHub."
            note = _label(hint, "muted")
            note.setWordWrap(True)
            column.addWidget(note)

        progress = QProgressBar()
        progress.hide()
        status = _label("", "muted")
        status.hide()
        column.addWidget(progress)
        column.addWidget(status)

        stop = threading.Event()
        downloading = [False]
        dl_timer = [None]

        def skip():
            self.settings["skipped_update"] = release.tag
            self.save_settings()
            win.close()

        def close_or_cancel():
            if downloading[0]:
                stop.set()
                status.setText("Cancelando descarga…")
                return
            win.close()

        def open_release():
            webbrowser.open(release.html_url)
            win.close()

        def start_download():
            if self.text_editor and self.text_editor.dirty():
                messagebox.showinfo(
                    "Actualizaciones",
                    "Guarda o cierra el editor de texto antes de instalar la actualización.",
                    parent=win,
                )
                return
            if self.translations_running():
                messagebox.showinfo(
                    "Actualizaciones",
                    "Espera a que termine o pausa la traducción en curso antes de actualizar.",
                    parent=win,
                )
                return
            downloading[0] = True
            stop.clear()
            action_btn.setEnabled(False)
            skip_btn.setEnabled(False)
            later_btn.setText("Cancelar")
            progress.setRange(0, 0)
            progress.show()
            status.setText("Descargando instalador…")
            status.show()
            box = queue.Queue()

            def run():
                try:
                    path = updater.download_setup(
                        release,
                        on_progress=lambda done, total: box.put(("prog", (done, total))),
                        cancel=stop.is_set,
                    )
                    box.put(("done", path))
                except InterruptedError:
                    box.put(("cancel", None))
                except Exception as e:
                    box.put(("err", str(e)))

            def poll_dl():
                while True:
                    try:
                        kind, payload = box.get_nowait()
                    except queue.Empty:
                        return
                    if not shiboken6.isValid(win):
                        if dl_timer[0]:
                            dl_timer[0].stop()
                        return
                    if kind == "prog":
                        done, total = payload
                        if total > 0:
                            progress.setRange(0, 100)
                            progress.setValue(min(100, int(done * 100 / total)))
                            status.setText(f"Descargando… {done / 1048576:.1f} / {total / 1048576:.1f} MB")
                        else:
                            status.setText(f"Descargando… {done / 1048576:.1f} MB")
                        continue
                    if dl_timer[0]:
                        dl_timer[0].stop()
                    downloading[0] = False
                    action_btn.setEnabled(True)
                    skip_btn.setEnabled(True)
                    later_btn.setText("Más tarde")
                    if kind == "cancel":
                        progress.hide()
                        status.setText("Descarga cancelada.")
                        return
                    if kind == "err":
                        progress.hide()
                        status.setText("")
                        messagebox.showerror("Actualizaciones", payload, parent=win)
                        return
                    status.setText("Iniciando instalador…")
                    win.close()
                    if not self.close():
                        return
                    try:
                        updater.launch_installer(payload)
                    except Exception as e:
                        messagebox.showerror("Actualizaciones", str(e))
                    return

            timer = QTimer(win)
            timer.timeout.connect(poll_dl)
            timer.start(80)
            dl_timer[0] = timer
            threading.Thread(target=run, daemon=True).start()

        win.on_reject = close_or_cancel
        skip_btn = _button("Omitir esta versión", skip)
        later_btn = _button("Más tarde", close_or_cancel)
        if can_install:
            web_btn = _button("Ver en GitHub", lambda: webbrowser.open(release.html_url))
            action_btn = _button("Actualizar ahora", start_download, "primary")
            buttons = _row(skip_btn, web_btn, 1, action_btn, later_btn)
        else:
            action_btn = _button("Abrir página de descarga", open_release, "primary")
            buttons = _row(skip_btn, 1, action_btn, later_btn)
        column.addLayout(buttons)
        win.resize(520, 420)
        win.parts = {"release": release, "logo": logo, "action": action_btn, "skip": skip_btn, "later": later_btn,
                     "progress": progress, "status": status, "notes": notes, "can_install": can_install}
        win.show()
        self.update_window = win
        return win

    def section_of(self, item):
        """Tramo de bloques de una fila: un capítulo hasta el siguiente capítulo (con sus subtítulos);
        otro título, hasta el siguiente título; una ilustración, solo ella."""
        start = int(item)
        blocks = self.book.blocks
        if blocks[start].kind == "image":
            return start, start + 1
        chapter = self.tree.set(item, "inc") == ON
        end = next((j for j in range(start + 1, len(blocks)) if blocks[j].kind == "heading"
                    and (not chapter or self.tree.exists(str(j)) and self.tree.set(str(j), "inc") == ON)), len(blocks))
        return start, end

    def move_row(self, item, dest):
        """Mueve la sección de una fila para que empiece en el bloque dest (len(blocks): al final).
        Se apunta en la revisión como ["move", …] y se deshace con Ctrl+Z."""
        start, end = self.section_of(item)
        if start <= dest <= end:  # ya está ahí
            return
        rows = self.rows()
        self.remember({"blocks": self.book.blocks, "candidates": self.book.candidates, "rows": rows,
                             "edits": len(self.edits), "item": item})
        mapping = convert.move_section(self.book, start, end, dest)
        self.edits.append(["move", start, end, dest])
        self.fill_tree({str(mapping[int(k)]): v for k, v in rows.items()})
        moved = str(mapping[start])
        self.tree.selection_set(moved)
        self.tree.see(moved)
        self.update_preview()

    def move_selected(self, delta):
        """Alt+↑ / Alt+↓: la sección seleccionada pasa antes de la fila anterior o después de la siguiente."""
        selected = self.tree.selection()
        if not self.book or not selected:
            return
        item = selected[0]
        if self.is_break(item):
            return
        items = [i for i in self.tree.get_children() if not self.is_break(i)]
        start, end = self.section_of(item)
        if delta < 0:
            before = [i for i in items if int(i) < start]
            if before:
                self.move_row(item, int(before[-1]))
        else:
            after = [i for i in items if int(i) >= end]
            if after:
                self.move_row(item, self.section_of(after[0])[1])

    def on_drop(self, event):
        """Arrastrar una fila por el título y soltarla sobre otra: su sección pasa delante de esa fila."""
        target = self.tree.identify_row(event.y)
        source = getattr(self, "drag_source", None)
        self.drag_source = None
        if source and target and target != source and self.tree.exists(source) and not self.is_break(source):
            self.move_row(source, int(target))

    def fields(self):
        """Campos de la ventana que se guardan en la revisión."""
        return {"title": self.title_var, "author": self.author_var, "series": self.series_var,
                "volume": self.volume_var, "publisher": self.publisher_var, "translator": self.translator_var,
                "illustrator": self.illustrator_var, "proofreader": self.proofreader_var, "editor": self.editor_var,
                "original_title": self.original_title_var, "subjects": self.subjects_var, "date": self.date_var,
                "lang": self.lang_var, "style": self.style_var, "separator": self.separator_var,
                "separator_icon": self.separator_icon_var,
                "typography": self.typography_var, "shrink": self.shrink_var, "shrink_size": self.shrink_size_var,
                "credits": self.credits_var, "gray": self.gray_var, "trim": self.trim_var, "font": self.font_var,
                "font_file": self.font_file_var, "epub2": self.epub2_var, "reading": self.reading_var, "profile": self.profile_var,
                "horizontal": self.horizontal_var,
                "contents": self.contents_var,
                "autocase": self.autocase_var, "kepub": self.kepub_var,
                "hyphenate": self.hyphenate_var, "whole_words": self.whole_words_var, "pdf_size": self.pdf_size_var,
                **{name: getattr(self, f"{name}_var") for name, _ in MORE_FIELDS},
                "title_image": self.title_image_var, "synopsis": self.synopsis_var, "endnotes": self.endnotes_var,
                "note_style": self.note_style_var, "heading_font": self.heading_font_var,
                "heading_font_file": self.heading_font_file_var, "box_style": self.box_style_var, "logo": self.logo_var}

    def rows(self):
        return {item: [self.tree.set(item, "inc"), self.tree.set(item, "title"), self.tree.set(item, "ok")]
                for item in self.tree.get_children()}

    def review_state(self):
        """Lo que se guarda del trabajo en este libro: en la revisión y en cada versión."""
        state = {name: var.get() for name, var in self.fields().items()}
        state.update(blocks=self.analyzed, edits=self.edits, description=self.description, cover=self.cover_choice,
                     replacements=self.replacements, rows=self.rows(), problems=self.last_problems, words=self.words,
                     glossary=self.glossary, tr_glossary=self.tr_glossary, ignored=self.ignored, comments=self.comments,
                     alts=self.alts, tr_notes=self.tr_notes, editor_at=self.editor_at, work=self.work,
                     editor_history=self.editor_history,
                     css_overrides=dict(getattr(self.book, "css_overrides", None) or {}),
                     faithful=bool(getattr(self.book, "origin", "")))  # revisión del EPUB leído por su HTML
        return state

    def save_review(self):
        """Guarda la revisión del libro abierto. False si no se pudo (el motivo queda en la línea de estado)."""
        if not (self.book and self.pdf):
            return True
        state = self.review_state()
        try:
            state["pdf"] = _fingerprint(self.pdf)
            sidefiles.write_json(_review_path(self.pdf), state)
            _remember_series(state)
            self.save_thumb()  # la portada elegida, para la tarjeta de recientes
        except OSError as e:  # PDF borrado, carpeta de solo lectura, OneDrive bloqueándolo: el trabajo en curso sigue
            self.status.setText(f"No se pudo guardar la revisión: {e.strerror or e}")
            return False
        return True

    def apply_state(self, state):
        """Pone en la ventana los campos y reemplazos de una revisión guardada (o heredada)."""
        for name, var in self.fields().items():
            if name in state:
                try:
                    var.set(state[name])
                except (ValueError, TypeError):
                    pass  # valor mal escrito a mano en el .json
        if self.profile_var.get() == "Celular":  # nombre anterior unificado en «Móvil»
            self.profile_var.set("Móvil")
        if self.style_var.get() not in convert.STYLES and self.style_var.get() != convert.ORIGINAL:  # .json a mano
            self.style_var.set("Clásico")
        self.separator_var.set(convert.separator_choice(self.separator_var.get()))  # «Original del PDF» de antes
        if not _font_file(self.font_file_var.get()):  # ruta de red o que no es una fuente: ni se mira
            self.font_file_var.set("")
        font, path = self.font_var.get(), Path(self.font_file_var.get())
        if font not in FONT_CHOICES or font == "Otra…":
            if self.font_file_var.get() and path.name == font and path.is_file():
                self.show_font(font)
            else:
                self.font_var.set("Del lector")
                self.status.setText(f"No se encontró la fuente {font}: se usa la del lector.")
        self.font_last = self.font_var.get()
        try:
            self.replacements = [[str(a), str(b)] for a, b in state["replacements"]]
        except (KeyError, TypeError, ValueError):
            pass  # sin reemplazos guardados, o mal escritos a mano
        if isinstance(state.get("words"), list):
            self.words = [str(w) for w in state["words"]]
        if isinstance(state.get("glossary"), list):
            self.glossary = [str(w) for w in state["glossary"]]
        if isinstance(state.get("tr_glossary"), list):
            self.tr_glossary = [[str(a), str(b)] for a, b in (p for p in state["tr_glossary"]
                                                               if isinstance(p, list) and len(p) == 2)]
        if isinstance(state.get("tr_notes"), str):
            self.tr_notes = state["tr_notes"]

    def load_review(self, state=None):
        """Recupera la revisión guardada de este PDF, o la de una versión (state). False si no hay o si el PDF
        cambió desde entonces."""
        moved = False
        if state is None:
            state = _review_for(self.pdf, self.book) if self.pdf else None
            moved = bool(state) and state["blocks"] != (_read_review(self.pdf) or {}).get("blocks")
        if not state:
            return False
        if moved:  # revisión del análisis de antes, trasladada: la original queda en .bak y se guarda la de ahora
            try:
                shutil.copy2(_review_path(self.pdf), sidefiles.backup(_review_path(self.pdf)))
                sidefiles.write_json(_review_path(self.pdf), state)
            except OSError:
                pass  # se vuelve a trasladar la próxima vez
        self.edits = _replay(self.book, state)
        self.fill_tree({})
        for item, row in state["rows"].items():
            if not isinstance(row, list) or len(row) < 2:  # una fila rota (a mano, otra versión) no impide abrir
                continue
            kind, title, *done = row
            if self.tree.exists(item) and kind in self.cycle(item):
                self.set_kind(item, kind)
                self.tree.set(item, "title", title)
                self.tree.set(item, "ok", done[0] if done else "")
        self.update_reviewed()
        self.apply_state(state)
        if "profile" in state:  # el aparato va en los ajustes de la app, no en la revisión: sin esto quedaba el de antes
            self.sync_device()
        self.description = state.get("description", "")
        self.last_problems = state.get("problems")
        self.ignored = state["ignored"] if isinstance(state.get("ignored"), list) else []
        self.alts = {str(k): str(v) for k, v in state["alts"].items()} if isinstance(state.get("alts"), dict) else {}
        if isinstance(state.get("css_overrides"), dict):
            self.book.css_overrides = {str(k): str(v) for k, v in state["css_overrides"].items()
                                       if isinstance(v, str)}
        self.comments = [c for c in state.get("comments", []) if isinstance(c, dict)  # el .json se edita a mano
                         and isinstance(c.get("note"), str) and isinstance(c.get("text"), str)]
        history = state.get("editor_history")
        self.editor_history = dict(history) if isinstance(history, dict) else {}  # history_entry valida cada una
        at = state.get("editor_at")
        self.editor_at = at if isinstance(at, int) and not isinstance(at, bool) else None
        work = state.get("work") if isinstance(state.get("work"), dict) else {}
        self.work = {str(day): {key: w[key] for key in WORK_KEYS if isinstance(w.get(key), (int, float))}
                     for day, w in work.items() if isinstance(w, dict)}
        if state.get("cover"):
            try:
                self.set_cover(state["cover"])
            except Exception:
                pass  # la imagen de portada ya no existe: se queda la del PDF
        self.update_quality()  # sin los avisos ignorados
        return True

    def add_version(self, name, auto=False):
        """Guarda lo de ahora como versión. Una automática igual que la última (sin contar los avisos) no se repite.
        True si lo de ahora queda guardado en las versiones; False si no se pudo escribir, con aviso."""
        if not (self.book and self.pdf):
            return False
        try:
            state = json.loads(json.dumps(self.review_state() | {"pdf": _fingerprint(self.pdf)}))
            saved, backup = versions.load(self.pdf)
            if backup:
                self.status.setText(f"El archivo de versiones estaba dañado: copia en {backup.name}")
            same = [{k: v for k, v in s.items() if k not in versions.NOISE} for s in (saved[-1]["state"], state)] \
                if saved else None
            if auto and same and same[0] == same[1]:
                return True
            versions.append(self.pdf, {"name": name, "date": datetime.now().isoformat(timespec="seconds"),
                                       "auto": auto, "state": state})
        except OSError as e:
            self.status.setText(f"No se pudo guardar la versión: {e.strerror or e}")
            return False
        return True

    def restorable(self, state):
        """Una versión vale para este libro si es del mismo análisis: mismos bloques y el mismo PDF (_same_pdf: la
        fecha no: OneDrive la cambia al sincronizar)."""
        try:
            return (state.get("blocks") == self.analyzed and isinstance(state.get("rows"), dict)
                    and _same_pdf(state["pdf"], self.pdf))
        except (OSError, KeyError, TypeError, IndexError):
            return False

    def version_blocks(self, state):
        """Bloques del libro con las ediciones de una versión, sobre el análisis; None si es de otro análisis."""
        if not self.restorable(state):
            return None
        book = dataclasses.replace(self.book, blocks=list(self.pristine[0]), candidates=list(self.pristine[1]))
        _replay(book, state)
        return book.blocks

    def compare(self, old, new=None):
        """Qué cambia de la versión old a la new (None: lo de ahora), como [(texto, tag)] (ver versions.compare)."""
        if new is None:
            new_state, new_blocks = self.review_state(), self.book.blocks
        else:
            new_state, new_blocks = new, self.version_blocks(new)
        return versions.compare(old, new_state, self.version_blocks(old), new_blocks)

    def restore_version(self, n):
        """Vuelve a la versión n (en el orden de versions.load) sin borrar ninguna: antes guarda lo de ahora."""
        try:
            version = versions.load(self.pdf)[0][n]
        except (OSError, IndexError) as e:
            messagebox.showerror("Versiones", f"No se pudo leer la versión: {getattr(e, 'strerror', None) or e}")
            return False
        if not self.restorable(version["state"]):
            messagebox.showerror("Versiones", "Esta versión es de otro análisis del PDF (cambió el PDF o la forma de "
                                              "leerlo): no se puede restaurar, solo comparar.")
            return False
        # Sin el nombre de la restaurada: restaurar una de estas daría «Antes de restaurar «Antes de restaurar…»»
        if not self.add_version("Antes de restaurar otra versión", auto=True):
            return False  # sin esa copia, lo de ahora se perdería
        self.close_tools(BLOCK_TOOLS)
        self.book.blocks, self.book.candidates, self.book.cover = list(self.pristine[0]), list(self.pristine[1]), \
            self.pristine[2]
        self.cover_choice = None  # la versión pone la suya, si eligió otra
        self.cover_label.setText(f"Portada: la del {'EPUB' if self.source_name() == 'Original' else 'PDF'}")
        self.load_review(version["state"])
        self.history = []  # Ctrl+Z volvería a bloques que ya no están; lo de antes quedó como versión
        self.update_header()
        self.update_cover()
        self.update_preview()
        self.save_review()
        self.status.setText(f"Versión «{version['name']}» restaurada · lo de antes quedó en Versiones")
        return True

    def translation_sections(self):
        """[(inicio, fin, nombre)] de lo que se puede traducir por partes: lo de antes del primer capítulo y cada
        capítulo con sus subtítulos, como las secciones del editor."""
        heads = self.section_heads()
        starts = sorted({0, *heads})
        return [(a, b, self.tree.set(str(a), "title") if a in heads else "Inicio del libro")
                for a, b in zip(starts, starts[1:] + [len(self.book.blocks)])]

    def apply_translation(self, done, dst):
        """Cambia cada párrafo del libro que tiene traducción en done ({clave: {"text"}}) de una vez (un Ctrl+Z lo
        deshace), tras guardar lo de antes como versión «Antes de traducir». Los títulos conservan su tipo y el
        idioma del libro pasa a dst. Devuelve los párrafos cambiados, o None si no se pudo guardar la versión."""
        texts = {k: v["text"] for k, v in done.items()}
        edits, kinds, changed = [], [], 0
        for start, end, _ in reversed(self.translation_sections()):  # de atrás adelante, como apply_edits pide
            old, new = convert.section_text(self.book, start, end), translate.translated_section(self.book, start, end, texts)
            if new != old:
                changed += sum(a != b for a, b in zip(old.split("\n\n"), new.split("\n\n")))
                edits.append([start, end, new])
                # edit_section rehace los bloques de la sección: sus títulos recuperan aquí el tipo de su fila
                kinds.append([self.tree.set(str(j), "inc") for j in range(start, end)
                              if self.book.blocks[j].kind == "heading" and self.tree.exists(str(j))])
        if not edits:
            return 0
        if not self.add_version("Antes de traducir", auto=True):
            return None
        selected = self.tree.selection()
        self.apply_edits(edits, selected[0] if selected else next(iter(self.tree.get_children()), None), kinds=kinds)
        self.lang_var.set(dst)
        self.save_review()
        return changed

    def translate_book(self):
        """Traducción automática con revisión lado a lado, como Ebook Translator de Calibre: cada párrafo con su
        traducción, que se corrige a mano o se pide otra vez; «Aplicar al libro» los cambia de una vez. Lo traducido
        se guarda junto al PDF tras cada lote: se puede cerrar y seguir otro día sin pagar dos veces lo mismo."""
        return translation.show(self)

    def translations_running(self):
        """Ventanas «Traducir» con un lote en camino, visibles u ocultas terminándolo."""
        return [w for w in self.root.findChildren(Dialog) if shiboken6.isValid(w) and "merge" in getattr(w, "parts", {})
                and w.parts["work"]["thread"]]

    def versions(self):
        """Versiones del libro, como los commits de git: guardar, comparar (con lo de ahora, o dos entre sí),
        restaurar, renombrar y borrar."""
        versions.show(self)

    def open_palette(self):
        """Paleta de comandos (Ctrl+Mayús+P): busca y ejecuta cualquier comando de menús y botones."""
        return palette.show(self)

    def search_book(self):
        term = self.find_entry.text().strip()
        self.find_results.clear()
        self.matches = []
        if len(term) < 2:
            self.find_hits.term = ""
            self.find_count.setText("Escribe al menos dos letras")
            self.find_results.hide()
            return
        self.find_hits.term = term
        total = 0  # párrafos con el término: se cuentan todos aunque la lista enseñe solo los 500 primeros
        for k, block in enumerate(self.book.blocks):
            if block.kind not in ("p", "heading"):
                continue
            plain = html.unescape(convert.TAGS.sub("", block.html))
            pos = plain.lower().find(term.lower())
            if pos < 0:
                continue
            total += 1
            if len(self.matches) < 500:
                self.matches.append((k, block.page, term))
                self.find_results.addItem(f"pág. {block.page} · {_snippet(plain, pos, len(term))}")
        self.find_count.setText(convert.counted(total, "párrafo") + (" · se ven los 500 primeros" if total > 500 else ""))
        self.find_results.setVisible(bool(self.matches))

    def pick_found(self, row):
        if 0 <= row < len(self.matches):
            self.show_match(*self.matches[row])

    def close_find(self):
        self.find_bar.hide()
        self.find_results.hide()
        self.tree.setFocus()


def _snippet(plain, pos, size, before=40, after=60):
    """El trozo de plain alrededor de lo encontrado, cortado entre palabras: «…r de los cazadores» no se leía."""
    a, b = max(0, pos - before), min(len(plain), pos + size + after)
    if a > 0 and " " in plain[a:pos]:
        a = plain.index(" ", a) + 1
    if b < len(plain) and " " in plain[pos + size:b]:
        b = plain.rindex(" ", pos + size, b)
    return ("…" if a > 0 else "") + plain[a:b] + ("…" if b < len(plain) else "")


def _log_start():
    """Primera línea de cada sesión en el registro: versiones y si hay Chromium, lo que explica muchos fallos. Los
    avisos de Qt y de Chromium, que en el .exe no tenían dónde salir, también van al registro."""
    import platform

    import PySide6
    from PySide6.QtCore import QtMsgType, qInstallMessageHandler

    from lnc.editor import webview
    levels = {QtMsgType.QtDebugMsg: logging.DEBUG, QtMsgType.QtInfoMsg: logging.INFO,
              QtMsgType.QtWarningMsg: logging.WARNING, QtMsgType.QtCriticalMsg: logging.ERROR,
              QtMsgType.QtFatalMsg: logging.CRITICAL}
    qt_log = logging.getLogger("qt")
    qInstallMessageHandler(lambda kind, context, text: qt_log.log(levels.get(kind, logging.INFO), "%s", text))
    freezes, beat = registro.Freezes(), QTimer()  # la ventana que no responde: cuánto y dónde (registro.Freezes)
    beat.timeout.connect(freezes.beat)
    beat.start(100)
    _log_start.keep, _log_start.freezes = beat, freezes  # vivos mientras dure la app
    qtk.log_actions()  # clics, atajos y ventanas: lo que pasó antes de un fallo
    chromium = "sí" if webview.available() else f"no ({webview.ERROR or 'apagado'})"
    screen = qtk.app().primaryScreen()
    LOG.info("=== %s v%s · %s · Python %s · Qt %s · PyMuPDF %s · %s · Chromium: %s · pantalla %s a %d %% · %s",
             APP_NAME, updater.APP_VERSION, "exe" if getattr(sys, "frozen", False) else "fuente",
             platform.python_version(),
             PySide6.__version__, pymupdf.VersionBind, platform.platform(), chromium,
             f"{screen.size().width()}×{screen.size().height()}" if screen else "?",
             round(100 * screen.devicePixelRatio()) if screen else 100,
             f"argumentos {sys.argv[1:]}" if sys.argv[1:] else "sin argumentos")
    LOG.debug("Preferencias en %s%s", sidefiles.SETTINGS.parent, " (portable)" if sidefiles.SETTINGS.parent.name == "datos" else "")


def _check_chromium(report):
    """Carga una página de prueba en la vista web y escribe en report «ok N» (sus páginas) o el error. 0 si funcionó.
    Sin esto, un .exe sin alguna DLL de Chromium caía en silencio a la vista de MuPDF."""
    import io

    from lnc.editor import webview
    if not webview.available():
        Path(report).write_text(f"sin Chromium: {webview.ERROR}", encoding="utf-8")
        return 1
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as z:
        z.writestr("p.xhtml", '<?xml version="1.0" encoding="utf-8"?><html xmlns="http://www.w3.org/1999/xhtml"><head>'
                   '<title>p</title></head><body><p>Prueba de Chromium.</p></body></html>')
    view = webview.EpubView()
    view.resize(300, 400)
    result = []
    view.paged.connect(result.append)
    view.show_file(data.getvalue(), "p.xhtml", (300, 400))
    qtk.after(30000, lambda: result.append(-1))
    while not result:
        qtk.app().processEvents()
        time.sleep(0.02)
    Path(report).write_text(f"ok {result[0]}" if result[0] > 0 else "Chromium no cargó la página", encoding="utf-8")
    return 0 if result[0] > 0 else 1


def main():
    """Arranca la ventana; lo llama main.py, en la raíz."""
    multiprocessing.freeze_support()  # en el .exe, el proceso de trabajo vuelve a lanzar el ejecutable
    sys.excepthook = lambda kind, value, tb: sidefiles.log_error("".join(traceback.format_exception(kind, value, tb)), tb)
    registro.setup(sidefiles.SETTINGS.parent)
    qtk.app()
    _log_start()
    if sys.argv[1:2] == ["--comprobar-chromium"]:  # /build-exe: que el .exe trae Chromium entero y dibuja una página
        sys.exit(_check_chromium(sys.argv[2] if len(sys.argv) > 2 else "chromium.txt"))
    root = Window()
    window = App(root)
    root.show()
    if len(sys.argv) > 1:  # PDF arrastrado sobre el .exe o "Abrir con…"
        qtk.after(200, window.open_path, sys.argv[1])
    elif window.settings.get("reopen_last"):  # Opciones → Inicio
        last = next((p for p in window.settings.get("recent", []) if isinstance(p, str) and Path(p).is_file()), None)
        if last:
            qtk.after(200, window.open_path, last)
    qtk.after(4000, window.maybe_check_updates)  # una vez al día en el .exe; nunca frena el arranque
    sys.exit(qtk.app().exec())
