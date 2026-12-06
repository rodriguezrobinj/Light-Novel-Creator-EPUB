import os
import sys
import traceback
from pathlib import Path
import pymupdf
from lnc.motor import convert

from tests.helpers import make_novel, time_ns, visible_window

TMP = None


def test_log_records_each_part_of_the_app():
    """registro.log: el motor apunta cuánto tardó cada análisis, la ventana sus fallos (también en errores.log) y lo
    que el proceso de trabajo manda por su cola (ToQueue) se escribe con el nombre de su parte."""
    import logging
    import queue as queue_
    from lnc.ventana import app
    from lnc.util import sidefiles
    from lnc.util import registro
    folder = TMP / f"registro-{time_ns()}"
    registro.setup(folder)
    handler = next(h for h in logging.getLogger().handlers if isinstance(h, logging.handlers.RotatingFileHandler))
    try:
        convert.analyze(make_novel())
        sidefiles.log_error("Fallo de prueba")
        events = queue_.Queue()
        sent = logging.LogRecord("trabajo", logging.INFO, "", 0, "analyze terminó en %.1f s", (1.5,), None)
        registro.ToQueue(events).emit(sent)
        registro.replay(events.get())
        handler.flush()
        text = registro.path(folder).read_text(encoding="utf-8")
    finally:
        logging.getLogger().removeHandler(handler)
        handler.close()
    assert "[convert] analyze(" in text and "[app] Fallo de prueba" in text, text
    assert "[trabajo] analyze terminó en 1.5 s" in text, text


def test_window_work_uses_the_prepared_process():
    """El proceso de trabajo se deja arrancado de antemano (warm_worker): el análisis lo usa (empieza sin esperar a
    que arranque, 1,7 s en el .exe), da su resultado y, al terminar, queda otro preparado para el siguiente."""
    import time

    from lnc.ventana import app
    root, window = visible_window()
    standby, app.workers.STANDBY = app.workers.STANDBY, True
    try:
        window.warm_worker()
        prepared = window.standby[0]
        got = []
        window.run(convert.analyze, (str(make_novel()),), got.append)
        used = window.proc is prepared
        deadline = time.time() + 60
        while window.done and time.time() < deadline:
            root.update()
            time.sleep(0.05)
        deadline = time.time() + 5
        while window.standby is None and time.time() < deadline:  # finish lo pide al segundo
            root.update()
            time.sleep(0.05)
        again = window.standby is not None and window.standby[0] is not prepared
    finally:
        app.workers.STANDBY = standby
        window.close()
    assert used and got and got[0].candidates, (used, got)
    assert again


def test_log_notes_window_freezes_with_where_it_was():
    """registro.Freezes: si entre dos latidos de la ventana pasa más del límite, apunta cuánto y dónde estaba (la pila
    que tomó su hilo mientras tanto). El primer latido mide el arranque: no cuenta."""
    import logging
    from lnc.util import registro
    seen = []

    class Keep(logging.Handler):
        def emit(self, record):
            seen.append(record.getMessage())
    keep = Keep()
    logging.getLogger("congelada").addHandler(keep)
    try:
        freezes = registro.Freezes(limit=0.3)
        freezes.last -= 5  # el arranque
        freezes.beat()
        first = list(seen)
        stuck_until = time_ns() + 900_000_000
        while time_ns() < stuck_until:  # la ventana «ocupada» casi 1 s, sin latir
            sum(range(1000))
        freezes.beat()
    finally:
        logging.getLogger("congelada").removeHandler(keep)
        freezes.last = float("inf")  # su hilo deja de volcar para el resto de pruebas
    assert first == [], first
    assert len(seen) == 1 and "no respondió" in seen[0] and "test_log_notes_window_freezes" in seen[0], seen


def test_freeze_watcher_never_collects_garbage_in_its_thread():
    """registro.Freezes toma la pila de la ventana desde su propio hilo: si al tomarla saltaba ahí el recolector de
    ciclos, destruía objetos de Qt fuera de su hilo y el proceso caía (CI, código 3221225477, en sitios al azar).
    Ahí no recoge nunca."""
    import gc
    import threading
    import time
    from lnc.util import registro
    where = []

    def note(phase, info):
        if phase == "start":
            where.append(threading.current_thread().name)
    freezes = registro.Freezes(limit=0.1)
    time.sleep(0.1)  # su hilo ya arrancado (el arranque de un hilo es de threading, una vez): se mira lo que muestrea
    old = gc.get_threshold()
    gc.callbacks.append(note)
    gc.set_threshold(1)  # cada objeto nuevo puede hacer recoger: el peor caso
    try:
        junk, stuck_until = [], time_ns() + 1_500_000_000
        while time_ns() < stuck_until:  # la ventana «ocupada», sin latir, haciendo basura con ciclos
            item = []
            item.append(item)
            junk.append(item)
            del junk[:-50]
        taken = len(freezes.stacks())
    finally:
        gc.callbacks.remove(note)
        gc.set_threshold(*old)
        freezes.last = float("inf")  # deja de tomar muestras para el resto de pruebas de este proceso
    assert taken, "el vigilante no tomó muestras"
    assert "congelada" not in where, where.count("congelada")


def test_freeze_watcher_reads_the_stack_without_frame_objects():
    """El vigilante tomaba la pila con sys._current_frames() y f_back desde su hilo: CPython puede caer así (#118680)
    y en CI caía pintando un botón (código 3221225477). La toma de faulthandler, que lee en C, da la misma pila; el
    hilo solo la escribe y se lee en el de la ventana."""
    import sys
    import time
    from lnc.util import registro
    calls = []
    orig = sys._current_frames
    sys._current_frames = lambda: calls.append(1) or orig()
    freezes = registro.Freezes(limit=0.1)
    try:
        time.sleep(0.1)
        stuck_until = time_ns() + 600_000_000
        while time_ns() < stuck_until:  # la ventana «ocupada», sin latir
            sum(range(1000))
        samples = freezes.stacks()
    finally:
        sys._current_frames = orig
        freezes.last = float("inf")
    assert samples and not calls, (len(samples), len(calls))
    names = [f[2] for f in samples[-1]]
    assert "test_freeze_watcher_reads_the_stack_without_frame_objects" in names and len(names) <= 30, names
    dump = ('Thread 0x0000002a [otro] (most recent call first):\n  File "b.py", line 9 in otra\n\n'
            'Current thread 0x00000007 (most recent call first):\n  File "a.py", line 2 in dentro\n'
            '  File "a.py", line 1 in <module>\n')
    assert registro._thread_stacks(dump, 7) == [(("a.py", 1, "<module>", None), ("a.py", 2, "dentro", None))]
    assert registro._thread_stacks(dump, 42) == [(("b.py", 9, "otra", None),)] and registro._thread_stacks(dump, 5) == []
    assert len(registro._thread_stacks(dump + dump, 7)) == 2  # un volcado tras otro: una pila por volcado


def test_log_freezes_skip_windows_dialogs_and_say_after_what():
    """Un «Guardar como» de Windows no deja latir a la ventana: dentro de registro.waiting() no es una congelación
    (salía una por cada EPUB guardado). La que sí lo es dice tras qué acción pasó y la pila más vista contando las
    funciones, no las líneas."""
    import logging
    from lnc.util import registro
    seen = []

    class Keep(logging.Handler):
        def emit(self, record):
            seen.append(record.getMessage())
    keep = Keep()
    logging.getLogger("congelada").addHandler(keep)
    try:
        freezes = registro.Freezes(limit=0.3)
        freezes.beat()  # el arranque
        with registro.waiting():
            stuck_until = time_ns() + 700_000_000
            while time_ns() < stuck_until:
                sum(range(1000))
        freezes.beat()
        quiet = list(seen)
        registro.note_action("Clic «Generar EPUB»")
        stuck_until = time_ns() + 900_000_000
        while time_ns() < stuck_until:
            sum(range(1000))
        freezes.beat()
    finally:
        logging.getLogger("congelada").removeHandler(keep)
        registro.LAST_ACTION = ""
        freezes.last = float("inf")
    assert quiet == [], quiet
    assert len(seen) == 1 and "tras «Clic «Generar EPUB»»" in seen[0] and "muestras" in seen[0], seen
    assert freezes.count == 1 and freezes.worst >= 0.8


def test_log_keeps_library_debug_out_and_crash_variables_in():
    """PIL apuntaba en DEBUG cada etiqueta TIFF de cada lámina: 7 de cada 10 líneas del registro. De las bibliotecas
    solo van los avisos. Un fallo apunta las variables de donde saltó (el .exe no trae el código en la pila) y tras
    qué acción."""
    import logging
    from lnc.ventana import app
    from lnc.util import sidefiles
    from lnc.util import registro
    folder = TMP / f"registro-ruido-{time_ns()}"
    registro.setup(folder)
    handler = next(h for h in logging.getLogger().handlers if isinstance(h, logging.handlers.RotatingFileHandler))
    saved = sidefiles.SETTINGS
    sidefiles.SETTINGS = folder / "ajustes.json"
    try:
        logging.getLogger("PIL.TiffImagePlugin").debug("tag: ImageWidth")
        logging.getLogger("PIL.Image").warning("Imagen rara")
        logging.getLogger("convert").debug("analyze(x): 0.10 s")
        registro.note_action("Menú «Generar EPUB»")

        def broken(chapter):
            return chapter.text.strip()
        try:
            broken(None)
        except AttributeError:
            sidefiles.log_error(traceback.format_exc())
        handler.flush()
        text = registro.path(folder).read_text(encoding="utf-8")
        errors = (folder / "errores.log").read_text(encoding="utf-8")
    finally:
        sidefiles.SETTINGS = saved
        registro.LAST_ACTION = ""
        logging.getLogger().removeHandler(handler)
        handler.close()
    assert "ImageWidth" not in text and "Imagen rara" in text and "analyze(x)" in text, text
    assert "[acciones] Menú «Generar EPUB»" in text, text
    assert "Variables en broken:" in errors and "chapter = None" in errors, errors
    assert "Tras: Menú «Generar EPUB»" in errors, errors


def test_log_summary_groups_errors_freezes_and_slow_work():
    """python -m lnc.util.registro: el resumen cuenta sesiones, agrupa los fallos por su última línea, las congelaciones por
    la función de la app más adentro y las operaciones por veces, media y peor."""
    from lnc.util import registro
    text = "\n".join([
        "2026-11-20 18:00:00,000 INFO    10 [app] === Light Novel Creator · exe",
        "2026-11-20 18:00:01,000 DEBUG   10 [convert] write_epub(a.epub): 0.02 s",
        "2026-11-20 18:00:02,000 INFO    10 [convert] analyze(b.pdf): 3.50 s",
        "2026-11-20 18:00:03,000 WARNING 10 [congelada] La ventana no respondió 1.5 s tras «x». Estaba en: 1 de 2",
        '  File "app.py", line 3, in show_book',
        '  File "editor.py", line 9, in insert_lines',
        "2026-11-20 18:00:04,000 ERROR   10 [app] Traceback (most recent call last):",
        '  File "editor.py", line 1548, in changed',
        "AttributeError: 'NoneType' object has no attribute 'findBlock'",
        "2026-11-20 18:00:05,000 ERROR   10 [app] Traceback (most recent call last):",
        "AttributeError: 'NoneType' object has no attribute 'findBlock'",
        "2026-11-20 18:00:06,000 INFO    10 [app] Trabajo _analyze: hecho en 4.0 s",
        # desde lnc/: el archivo de dentro del paquete, aunque no esté en la lista de antes
        "2026-11-20 18:00:07,000 WARNING 10 [congelada] La ventana no respondió 2.0 s tras «y». Estaba en: 1 de 1",
        r'  File "C:\x\lnc\ventana\app.py", line 3, in show_book',
        r'  File "C:\x\lnc\motor\convert\pdf_layout.py", line 5, in _rows'])
    out = registro.summary(text)
    assert "1 sesiones" in out and "2 × AttributeError: 'NoneType' object has no attribute 'findBlock'" in out, out
    assert "1 × editor.insert_lines: 1.5 s" in out and "1 × pdf_layout._rows: 2.0 s" in out, out
    assert "convert.analyze: 1 · 3.50 s" in out and "app._analyze: 1 · 4.00 s" in out, out
    assert registro.summary("") == "El registro está vacío."
    # La memoria del proceso: salía «None MB» en el .exe (el HANDLE de 64 bits cortado por ctypes)
    assert sys.platform != "win32" or (registro.peak_memory_mb() or 0) > 0, registro.peak_memory_mb()


def test_window_actions_go_to_the_log():
    """qtk.ActionLog: el clic en un botón, una pestaña y un atajo con Ctrl quedan en el registro (lo que pasó antes
    de un fallo); lo que se escribe, no."""
    from PySide6.QtCore import QEvent, QPointF, Qt
    from PySide6.QtGui import QKeyEvent, QMouseEvent
    from PySide6.QtWidgets import QPushButton, QTabBar
    from lnc.qt import qtk
    from lnc.util import registro
    seen = []
    saved = registro.note_action
    registro.note_action = seen.append
    qtk.app()  # antes que el primer widget
    log = qtk.ActionLog()
    try:
        button, tabs = QPushButton("Generar EPUB"), QTabBar()
        button.setWindowTitle("Prueba")
        tabs.addTab("Original")
        tabs.addTab("EPUB")
        tabs.resize(300, 30)
        tabs.show()
        qtk.pump()
        def release(widget, point):
            return QMouseEvent(QEvent.Type.MouseButtonRelease, QPointF(point), QPointF(point),
                               Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
        log.eventFilter(button, release(button, button.rect().center()))
        log.eventFilter(tabs, release(tabs, tabs.tabRect(1).center()))
        log.eventFilter(button, QKeyEvent(QEvent.Type.ShortcutOverride, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier))
        # el mismo atajo, que sube a los padres o llega luego como KeyPress: una vez
        log.eventFilter(button, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier))
        log.eventFilter(button, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier, "a"))
        tabs.hide()
    finally:
        registro.note_action = saved
    assert seen == ["Clic «Generar EPUB» (Prueba)", "Pestaña «EPUB»", "Tecla Ctrl+S (Prueba)"], seen


def test_window_error_resets_progress_bar():
    from lnc.ventana import app

    root, window = visible_window()
    original = app.messagebox.showerror
    app.messagebox.showerror = lambda title, message: None
    try:
        window.report(5, 10)
        window.poll()
        assert window.progress.value() == 5
        window.finish(("error", "fallo"))
        value = window.progress.value()
    finally:
        app.messagebox.showerror = original
        root.destroy()
    assert value == 0, value


def test_worker_error_without_message_names_the_exception():
    import queue

    from lnc.ventana import app

    def boom():
        raise MemoryError()

    events = queue.Queue()
    app._worker(events, boom, (), False)
    assert events.get_nowait() == ("error", "MemoryError")


def test_window_close_stops_work_and_removes_partial_epub():
    import time

    root, window = visible_window()
    partial = TMP / "cerrar.epub.tmp"
    partial.write_bytes(b"a medio escribir")
    window.run(time.sleep, (30,), lambda _: None, partial=[partial])
    window.close()
    assert not partial.exists()
    assert not window.proc.is_alive()


def test_window_runs_work_in_another_process():
    """PyMuPDF retiene el GIL: en un hilo traba la ventana, así que el trabajo va en otro proceso."""
    import os
    import time
    from lnc.ventana import app

    root, window = visible_window()
    result = []
    window.run(os.getpid, (), result.append)
    deadline = time.time() + 30
    while not result and time.time() < deadline:
        root.update()
        time.sleep(0.05)
    root.destroy()
    assert result and result[0] != os.getpid(), result


def test_window_open_file_with_too_long_path():
    """Making Magic: el PDF se guardó en una ruta de 298 caracteres y «Abrir PDF» decía «[WinError 2] El sistema no
    puede encontrar el archivo», aunque estaba ahí: Windows y los visores (Foxit) no abren rutas de 260 o más. La
    ventana lo explica y ofrece abrir su carpeta; «Abrir carpeta» abre la carpeta sin seleccionar el archivo, que
    con esa ruta tampoco funciona."""
    from lnc.ventana import app
    from lnc.editor import speech

    folder = TMP / ("carpeta muy larga de una serie " * 4).strip() / ("otra carpeta larga con el nombre " * 3).strip()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / ("Nombre largo del libro vol 1 Premium (LNC) (A5)" + "x" * max(0, 262 - len(str(folder)) - 52) + ".pdf")
    path.write_bytes(b"%PDF")
    root, window = visible_window()
    asked, launched = [], []
    originals = app.os.startfile, app.subprocess.Popen, app.messagebox.askyesno, app.messagebox.showerror

    def startfile(target):  # lo que hace Windows con una ruta así
        raise FileNotFoundError(2, "El sistema no puede encontrar el archivo especificado", str(target))

    app.os.startfile, app.subprocess.Popen = startfile, lambda args, **_: launched.append(args)
    app.messagebox.askyesno = lambda title, message, **_: asked.append(message) or True
    app.messagebox.showerror = lambda title, message, **_: asked.append("error: " + message)
    try:
        window.open_external(path)
        window.open_external(path, folder=True)
    finally:
        app.os.startfile, app.subprocess.Popen, app.messagebox.askyesno, app.messagebox.showerror = originals
        root.destroy()
    assert len(str(path)) >= 260, len(str(path))
    assert len(asked) == 1 and "260" in asked[0] and "caracteres" in asked[0], asked
    assert launched == [[app.EXPLORER, str(folder)], [app.EXPLORER, str(folder)]], launched
    assert Path(app.EXPLORER).is_absolute() and Path(speech.POWERSHELL).is_file(), (app.EXPLORER, speech.POWERSHELL)
    assert os.environ["NoDefaultCurrentDirectoryInExePath"] == "1"  # ni java ni calibre salen de la carpeta actual


def test_window_reports_worker_crash():
    """Si el proceso de trabajo muere sin avisar, la ventana muestra el error y se desbloquea."""
    import os
    import time
    from lnc.ventana import app

    root, window = visible_window()
    shown = []
    original = app.messagebox.showerror
    app.messagebox.showerror = lambda title, message: shown.append(message)
    try:
        window.run(os._exit, (3,), lambda _: None)
        deadline = time.time() + 30
        while not shown and time.time() < deadline:
            root.update()
            time.sleep(0.05)
        unlocked = window.open_btn.isEnabled()
    finally:
        app.messagebox.showerror = original
        root.destroy()
    assert shown and "inesperadamente" in shown[0], shown
    assert unlocked


def test_window_starts_work_with_big_data_without_freezing():
    """Generar un libro con ilustraciones congelaba la ventana ~3 s: los datos iban por la tubería del
    proceso nuevo y la ventana esperaba a que arrancara para leerlos. Ahora van en un archivo temporal."""
    import time

    root, window = visible_window()
    results = []
    started = time.time()
    window.run(len, (b"x" * 3_000_000,), results.append)
    took = time.time() - started
    deadline = time.time() + 30
    while not results and time.time() < deadline:
        root.update()
        time.sleep(0.05)
    root.destroy()
    assert results == [3_000_000], results
    assert took < 0.5, took


def test_window_cancels_work_and_cleans_up():
    """«Cancelar» junto a la barra detiene el trabajo y borra lo que dejó a medias; un trabajo que no llega a
    empezar (datos que no se pueden pasar al proceso) avisa y no deja la ventana ocupada; cerrar a mitad borra los
    datos del trabajo, y al arrancar se barren los de más de un día que dejó una ventana cerrada de golpe."""
    import tempfile
    import time

    from lnc.ventana import app

    root, window = visible_window()
    shown, original = [], app.messagebox.showerror
    app.messagebox.showerror = lambda title, message, **_: shown.append(message)
    try:
        started = window.run(len, (lambda: None,), lambda _: None)  # una lambda no se puede pasar al proceso
        window.poll()
        failed = started, window.done, window.open_btn.isEnabled()
    finally:
        app.messagebox.showerror = original
    partial = TMP / "a medias.epub.tmp"
    partial.write_bytes(b"PK")
    window.run(time.sleep, (30,), lambda _: None, partial=[partial])
    root.update()
    visible = window.cancel_btn.isVisible()
    proc, args_file = window.proc, window.args_file
    window.cancel_btn.click()
    root.update()
    window.poll()
    cancelled = (proc.is_alive(), partial.exists(), Path(args_file).exists(), window.done, window.cancel_btn.isVisible(),
                 window.status.text(), window.open_btn.isEnabled())
    window.run(time.sleep, (30,), lambda _: None)
    args_file = window.args_file
    window.close()
    closed = Path(args_file).exists()
    saved, tempfile.tempdir = tempfile.tempdir, str(TMP)  # el barrido mira en %TEMP%: aquí, la carpeta de la prueba
    try:
        old, new, other = TMP / "lnepub-trabajo-viejo.pickle", TMP / "lnepub-vista-1.epub", TMP / "lnepub-otro.epub"
        for path in (old, new, other):
            path.write_bytes(b"x")
        os.utime(old, (time.time() - 2 * 86400,) * 2)
        os.utime(other, (time.time() - 2 * 86400,) * 2)
        pdf_tmp = TMP / "lnepub-pdf-viejo"  # la de write_pdf que el antivirus no dejó borrar
        pdf_tmp.mkdir()
        (pdf_tmp / "libro0.epub").write_bytes(b"x")
        os.utime(pdf_tmp, (time.time() - 2 * 86400,) * 2)
        app._sweep_temp()
        swept = old.exists(), new.exists(), other.exists(), pdf_tmp.exists()
    finally:
        tempfile.tempdir = saved
    assert failed == (False, None, True) and shown and "No se pudo empezar" in shown[0], (failed, shown)
    assert visible, "sin botón Cancelar durante el trabajo"
    assert cancelled == (False, False, False, None, False, "Cancelado", True), cancelled
    assert not closed, "quedó el archivo de datos del trabajo"
    assert swept == (False, True, True, False), swept
    assert app._batch_partials([TMP / "Libro.pdf"]) == [f"{TMP / 'Libro.epub'}.tmp", f"{TMP / 'Libro.kepub.epub'}.tmp"]


def test_window_skeleton_while_analyzing():
    """Mientras se analiza un PDF, lista, vistas previas y tira muestran su esqueleto animado; al terminar se va
    y la vista previa enseña el primer capítulo."""
    import time
    root, window = visible_window()
    window.open_path(str(make_novel()))
    root.update()
    during = [s.isVisible() and s.timer.isActive() for s in window.shimmers]
    hint = window.pdf_view.message
    deadline = time.time() + 60
    while window.done and time.time() < deadline:
        root.update()
        time.sleep(0.05)
    after = [s.isVisible() for s in window.shimmers]
    selected = window.tree.selection()
    window.close()
    assert all(during) and hint == "", (during, hint)
    assert not any(after) and selected, (after, selected)


def test_worker_error_is_logged():
    from lnc.ventana import app
    from lnc.util import sidefiles

    events = multiprocessing_queue()

    def boom():
        chapter = "Capítulo 3"
        raise ValueError("roto")

    app._worker(events, boom, (), False)
    first, second = events.get(timeout=5), events.get(timeout=5)
    assert first == ("error", "roto") and second[0] == "log" and "ValueError: roto" in second[1], (first, second)
    assert "chapter = 'Capítulo 3'" in second[1], second[1]  # las variables de donde saltó
    # Un PDF escaneado no es un fallo de la app: se avisa, sin pila en errores.log (salía como fallo en el registro)
    scanned = pymupdf.open()
    scanned.new_page()
    path = TMP / "escaneado.pdf"
    scanned.save(path)
    app._worker(events, convert.analyze, (str(path),), False)
    first = events.get(timeout=5)
    assert first[0] == "error" and "no tiene texto" in first[1], first
    assert events.empty(), events.get(timeout=1)
    path = sidefiles.log_error(second[1])
    assert path.parent == sidefiles.SETTINGS.parent and "ValueError: roto" in path.read_text(encoding="utf-8")


def multiprocessing_queue():
    import multiprocessing
    return multiprocessing.Queue()


def test_window_error_is_logged_and_shown():
    from lnc.ventana import app
    from lnc.util import sidefiles

    root, window = visible_window()
    shown = []
    original = app.messagebox.showerror
    app.messagebox.showerror = lambda title, message: shown.append(message)
    try:
        try:
            raise RuntimeError("fallo de prueba")
        except RuntimeError as e:
            window.on_error(type(e), e, e.__traceback__)
    finally:
        app.messagebox.showerror = original
        root.destroy()
    log = (sidefiles.SETTINGS.parent / "errores.log").read_text(encoding="utf-8")
    assert shown and "fallo de prueba" in shown[0] and "errores.log" in shown[0], shown
    assert "RuntimeError: fallo de prueba" in log


def test_window_does_not_start_a_second_job():
    """Con un trabajo en curso no se lanza otro: el resultado del primero llegaría al segundo."""
    from lnc.ventana import app

    root, window = visible_window()
    asked = []
    original = app.filedialog.askopenfilenames
    app.filedialog.askopenfilenames = lambda **kwargs: asked.append(kwargs) or ()
    try:
        window.done = lambda result: None  # análisis en curso
        window.omnibus()
        started = window.run(convert.analyze, (str(TMP / "no-existe.pdf"),), lambda result: None)
    finally:
        app.filedialog.askopenfilenames = original
        window.done = None
    window.close()
    assert not asked and started is False, (asked, started)


def test_registro_crash_details_redacts_secrets():
    """crash_details nunca vuelca claves API ni cabeceras de autorización en registro.log/errores.log."""
    from lnc.util import registro

    def boom():
        api_key = "sk-proj-supersecreta123456"
        headers = {
            "Authorization": "Bearer sk-ant-otraClavePrivada999",
            "x-api-key": "sk-ant-claveDirecta888",
            "X-Goog-Api-Key": "AIzaSyDummyKeyValue1234567890abcd",
            "DeepL-Auth-Key": "12345678-1234-1234-1234-1234567890ab:fx",
            "Content-Type": "application/json",
        }
        fields = {"text": "hola", "username": "lector@ejemplo.com", "apiKey": "lt-secreta-999"}
        encoded = "text=hola&apiKey=lt-en-url-777&language=es"
        key = "profile"  # nombre común no secreto: debe seguir viéndose para depurar
        count = 42
        raise RuntimeError("fallo de prueba")

    try:
        boom()
    except RuntimeError as exc:
        details = registro.crash_details(exc.__traceback__)
    for leaked in (
        "sk-proj-supersecreta123456",
        "sk-ant-otraClavePrivada999",
        "sk-ant-claveDirecta888",
        "AIzaSyDummyKeyValue1234567890abcd",
        "12345678-1234-1234-1234-1234567890ab:fx",
        "lt-secreta-999",
        "lt-en-url-777",
    ):
        assert leaked not in details, details
    assert "<oculto>" in details, details
    assert "key = 'profile'" in details and "count = 42" in details, details


def _wait_work(window, seconds=90):
    """Deja correr la ventana hasta que acabe el trabajo en curso (análisis, generar)."""
    import time
    from lnc.qt import qtk
    deadline = time.time() + seconds
    while window.done and time.time() < deadline:
        qtk.pump()
        time.sleep(0.05)
    qtk.pump()


def test_registro_hides_keys_by_value():
    """crash_details solo ocultaba variables con nombres de una lista: «key», «typed» o job["key"] salían en claro
    en errores.log, y una clave larga, cortada por reprlib, dejaba ver su final."""
    from lnc.util import registro
    long_key = "sk-proj-" + "Q7w" * 52
    for value in ("Ab12Cd34Ef56Gh78", "8f3c2a10-1b2c-4d5e-9f00-112233445566"):
        registro.secret(value)

    def check_grammar():
        key = "Ab12Cd34Ef56Gh78"
        job = {"engine": "DeepL", "key": "8f3c2a10-1b2c-4d5e-9f00-112233445566"}
        typed = long_key
        raise AttributeError(f"{key} {job} {typed}")

    try:
        check_grammar()
    except AttributeError as e:
        shown = registro.crash_details(e.__traceback__)
    assert "Variables en check_grammar" in shown, shown
    assert "Ab12Cd34" not in shown and "8f3c2a10" not in shown and "Q7wQ7w" not in shown, shown
    assert registro.redact("clave Ab12Cd34Ef56Gh78 aquí") == "clave <oculto> aquí"


def test_window_failed_analysis_goes_back_home():
    """Con un libro abierto, abrir un PDF dañado: la ventana se quedaba en la página de un libro vacío, con el
    candado del archivo roto puesto (otra ventana no podía abrirlo). Ahora vuelve al inicio, como al cancelar."""
    from lnc.ventana import app
    good, bad = TMP / "Bueno analisis.pdf", TMP / "Roto analisis.pdf"
    make_novel().replace(good)
    bad.write_bytes(b"%PDF-1.4\nbasura" * 10)
    root, window = visible_window()
    errors = []
    saved = app.messagebox.showerror
    app.messagebox.showerror = lambda title, message, **kw: errors.append(message)
    try:
        window.open_path(str(good))
        _wait_work(window)
        window.open_path(str(bad))
        _wait_work(window)
        state = (window.book, window.pdf, window.stack.currentIndex(), window.lock_key)
    finally:
        app.messagebox.showerror = saved
        window.close()
    assert errors and "dañado" in errors[0], errors
    assert state == (None, None, 0, None), state


def test_worker_disk_errors_are_in_spanish():
    """Una carpeta de solo lectura o un disco lleno: el proceso de trabajo pasaba «[Errno 13] Permission denied» tal
    cual y lo apuntaba como fallo de la aplicación."""
    import errno
    from lnc.ventana import app
    said = app._disk_error(PermissionError(errno.EACCES, "Permission denied", "C:/libros/Libro.epub.tmp"))
    assert "solo lectura" in said and "Libro.epub.tmp" in said and "Errno" not in said, said
    assert "espacio" in app._disk_error(OSError(errno.ENOSPC, "No space left on device", "x.epub"))
    assert "No se encontró" in app._disk_error(FileNotFoundError(errno.ENOENT, "No such file", "y.pdf"))


def test_runner_solo_takes_names_modules_and_patterns():
    """--solo aceptaba solo nombres exactos de prueba: ahora también módulos, archivos y comodines."""
    from tests.runner import select

    tests = [("test_pdf_structure", "test_a"), ("test_pdf_images", "test_b"), ("test_web_sheet_editing", "test_c")]
    assert select(tests, "test_a") == ([tests[0]], set())
    assert select(tests, "test_pdf_*") == (tests[:2], set())
    assert select(tests, "tests/test_web_sheet_editing.py, test_a") == ([tests[0], tests[2]], set())
    assert select(tests, "test_a,test_nada*") == ([tests[0]], {"test_nada*"})


def test_cancel_finishes_even_if_the_partial_file_is_locked():
    """Cancelar con el .tmp aún abierto por el antivirus: borrarlo fallaba antes de finish y la ventana se quedaba
    ocupada para siempre («Espera a que termine el trabajo en curso»)."""
    import pathlib
    import time

    root, window = visible_window()
    partial = TMP / f"bloqueado-{time_ns()}.epub.tmp"
    partial.write_bytes(b"PK")
    window.run(time.sleep, (30,), lambda _: None, partial=[partial])
    real = pathlib.Path.unlink

    def locked(self, missing_ok=False):
        if self == partial:
            raise PermissionError(13, "El archivo está en uso")
        return real(self, missing_ok=missing_ok)
    pathlib.Path.unlink = locked
    try:
        window.cancel_work()
    finally:
        pathlib.Path.unlink = real
    free = window.done, window.open_btn.isEnabled()
    window.close()
    assert free == (None, True), free
