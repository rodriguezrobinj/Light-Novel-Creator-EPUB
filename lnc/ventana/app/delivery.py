"""Presenta la salida y ofrece formas de enviar el EPUB a otros lectores."""

import ctypes
import http.server
import io
import json
import os
import secrets
import segno
import shiboken6
import shutil
import socket
import subprocess
import threading
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from PySide6.QtCore import QEvent, Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QLabel, QMenu, QPlainTextEdit
from datetime import datetime
from lnc.motor import convert
from lnc.qt import qtk, theme
from lnc.qt.qtk import button as _button, label as _label, menu_button as _menu_button, messagebox, row as _row
from lnc.util import sidefiles
from lnc.util.sidefiles import size_text as _size_text
from lnc.ventana.report import issue_key as _issue_key
from pathlib import Path
from .constants import EXPLORER, PROFILE_DEVICES
from .paths import MAX_PATH
from .quality import _quality_summary


KINDLE_MAIL = 50_000_000  # límite de Send to Kindle por correo; la web admite hasta 200 MB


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


def _lan_ip():
    """IP de este equipo en la red local: la de la ruta por defecto. Conectar un socket UDP no envía nada."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
        try:
            s.connect(("10.255.255.255", 1))
            return s.getsockname()[0]
        except OSError:
            return "127.0.0.1"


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


def _copy_into(src, folder):
    """Copia src en folder (el lector por USB) a un .tmp y lo renombra al acabar: copiar encima dejaba truncado el EPUB
    que ya estaba si se cancelaba o se desconectaba el lector a mitad. Devuelve la ruta final."""
    dest = Path(folder) / Path(src).name
    part = convert.partial_path(dest)
    try:
        shutil.copy2(src, part)
        os.replace(part, dest)
    except OSError:
        Path(part).unlink(missing_ok=True)  # lector lleno o desconectado: que no quede el .tmp en él
        raise
    return str(dest)


def _calibre():
    """calibre.exe si está instalado: en el PATH o en su carpeta de siempre."""
    found = shutil.which("calibre")
    for var in ("ProgramFiles", "ProgramFiles(x86)"):
        if not found and os.environ.get(var) and (Path(os.environ[var]) / "Calibre2" / "calibre.exe").is_file():
            found = str(Path(os.environ[var]) / "Calibre2" / "calibre.exe")
    return found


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


class DeliveryMixin:
    """Abre y envía el EPUB generado a lectores y aplicaciones."""

    def sync_device(self):
        """La vista previa en el aparato del perfil (PROFILE_DEVICES), sin tocar los valores del perfil: el usuario
        pudo cambiarlos. «Personalizado» y los perfiles sin aparato dejan el que había."""
        device = PROFILE_DEVICES.get(self.profile_var.get())
        if device and self.device_var.get() != device:
            self.device_var.set(device)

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

    def copy_to(self, out, root, win):
        """Copia el EPUB al lector, en Books/ si la tiene, en el proceso de trabajo (USB lento)."""
        folder = Path(root) / "Books" if (Path(root) / "Books").is_dir() else Path(root)
        if self.run(_copy_into, (str(out), str(folder)),
                    lambda dest: (_record_send(out, "USB"), messagebox.showinfo("Copiado", f"EPUB copiado en:\n{dest}")),
                    busy="Copiando…", partial=[convert.partial_path(folder / Path(out).name)]):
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
