"""Gestiona los procesos de trabajo y los eventos que recibe la ventana."""

import contextlib
import logging
import multiprocessing
import os
import pickle
import pymupdf
import queue
import subprocess
import tempfile
import time
import traceback
from lnc.motor import convert
from lnc.qt import qtk
from lnc.qt.qtk import messagebox
from lnc.util import registro, sidefiles
from pathlib import Path
from .constants import LOG
from .paths import _disk_error


STANDBY = True  # un proceso de trabajo preparado de antemano (warm_worker); las pruebas lo apagan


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
            if str(src).lower().endswith(".docx"):
                cover = convert.docx_cover(src)
                if not cover:
                    continue
                pix = pymupdf.Pixmap(cover)
                zoom = 124 / max(pix.height, 1)
                if zoom < 1:
                    pix = pymupdf.Pixmap(pix, max(1, round(pix.width * zoom)), max(1, round(pix.height * zoom)), None)
                data = pix.tobytes("jpg", jpg_quality=85)
            else:
                with convert.open_pdf(src) as doc:
                    page = doc[0]
                    zoom = 124 / max(page.rect.height, 1)
                    data = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom)).tobytes("jpg", jpg_quality=85)
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            Path(dest).write_bytes(data)
        except Exception:  # PDF roto, protegido o vacío: la tarjeta se queda con el icono
            continue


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


class WorkerMixin:
    """Arranca, supervisa y detiene el proceso de trabajo."""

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
            self.proc.join(5)
        for path in self.partial or ():
            # El antivirus aún lo tiene abierto: sin suppress, Cancelar fallaba antes de finish y la ventana se quedaba
            # ocupada para siempre; el .tmp lo barre la próxima escritura
            with contextlib.suppress(OSError):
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
