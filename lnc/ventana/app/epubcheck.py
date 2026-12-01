"""Administra EPUBCheck y traduce sus resultados para la ventana."""

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import urllib.parse
import urllib.request
import zipfile
from lnc.motor import convert
from lnc.qt import qtk
from lnc.qt.qtk import button as _button, label as _label, messagebox, row as _row
from lnc.util import sidefiles
from pathlib import Path


# EPUBCheck, el validador oficial de EPUB (W3C, licencia BSD): se descarga una vez, a petición, junto a las preferencias
EPUBCHECK_VERSION = "5.4.0"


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


class EpubCheckMixin:
    """Ofrece la validación de los EPUB generados."""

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
