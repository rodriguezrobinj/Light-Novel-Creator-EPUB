"""Agrupa la ayuda, el registro y las actualizaciones de la aplicación."""

import os
import queue
import shiboken6
import sys
import threading
import time
import webbrowser
from PySide6.QtCore import QSize, QTimer, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QProgressBar,
    QScrollArea,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)
from lnc.qt.qtk import button as _button, label as _label, messagebox, row as _row
from lnc.util import registro, sidefiles, updater
from lnc.util.sidefiles import APP_NAME
from lnc.ventana import options, palette
from .constants import ICON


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
        ("Ctrl+Mayús+P", "Paleta de comandos"), ("Ctrl+O", "Abrir libro (PDF, EPUB o Word)"), ("Ctrl+Z", "Deshacer"),
        ("Ctrl+Y", "Rehacer (en el editor)"), ("Ctrl+F", "Buscar en el libro"), ("Ctrl+,", "Opciones"),
        ("F1", "Atajos de teclado")]),
]
SHORTCUTS = ("Clic en Tipo, o teclas C (capítulo), S (subtítulo), X (separador), Q (quitar), I (ilustración),"
             " D/G (doble: dividir o girar)\nDoble clic o F2: editar título · E: editar texto · R: revisado"
             " · Ctrl+G: ir al capítulo\n"
             "Arrastrar o Alt+↑/↓: mover · Ctrl+F: buscar · Ctrl+Z: deshacer · Ctrl+,: opciones")


# Herramientas → «Apoyar el proyecto»: las mismas cuentas que .github/FUNDING.yml
DONATE = (("GitHub Sponsors", "https://github.com/sponsors/rodriguezrobinj"), ("Ko-fi", "https://ko-fi.com/rodriguezrobinj"))


class HelpMixin:
    """Abre los atajos, la paleta, el registro y el diálogo de actualización."""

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

    def open_palette(self):
        """Paleta de comandos (Ctrl+Mayús+P): busca y ejecuta cualquier comando de menús y botones."""
        return palette.show(self)
