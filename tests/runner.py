"""Descubre y reparte las pruebas entre procesos."""
import argparse
import ast
from importlib import import_module
import logging
import os
from pathlib import Path
import sys
import tempfile
import traceback


MODULES = [
    "test_architecture",
    "test_pdf_structure",
    "test_pdf_images",
    "test_epub_output",
    "test_faithful_epub",
    "test_docx_input",
    "test_export_and_delivery",
    "test_window_previews_and_images",
    "test_window_options",
    "test_window_reviews_and_versions",
    "test_window_series",
    "test_window_search_and_commands",
    "test_editor_sheet",
    "test_editor_frames",
    "test_editor_frame_tools",
    "test_editor_picture_actions",
    "test_editor_navigation",
    "test_editor_source_text",
    "test_editor_glossary",
    "test_editor_format_painter",
    "test_editor_code",
    "test_editor_css_panel",
    "test_editor_history",
    "test_editor_spelling_and_marks",
    "test_editor_review_tools",
    "test_editor_assistant",
    "test_qt_controls_and_theme",
    "test_web_preview_and_sync",
    "test_web_lector",
    "test_web_sheet_editing",
    "test_quality_and_typography",
    "test_logging_and_workers",
    "test_translation",
    "test_external_tools",
]


def _test_names(path):
    tree = ast.parse(path.read_bytes(), filename=str(path))
    return [node.name for node in tree.body
            if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")]


def discover():
    """Devuelve los pares (módulo, prueba) en el orden del reparto."""
    directory = Path(__file__).parent
    missing = [path.stem for path in sorted(directory.glob("*.py"))
               if path.stem not in MODULES and _test_names(path)]
    if missing:
        raise ValueError(f"Módulos de pruebas ausentes de MODULES: {', '.join(missing)}")

    tests = []
    seen = set()
    for module in MODULES:
        for name in _test_names(directory / f"{module}.py"):
            if name in seen:
                raise ValueError(f"Nombre de prueba duplicado: {name} ({module})")
            seen.add(name)
            tests.append((module, name))
    return tests


def select(tests, solo):
    """Filtra por nombre de prueba o de módulo, con comodines; un archivo vale por su módulo.
    Devuelve las pruebas elegidas y los patrones que no eligieron ninguna."""
    from fnmatch import fnmatchcase

    patterns = {Path(p.strip()).stem if p.strip().endswith(".py") else p.strip() for p in solo.split(",")}
    patterns.discard("")
    hit = {p: [t for t in tests if fnmatchcase(t[1], p) or fnmatchcase(t[0], p)] for p in patterns}
    chosen = {t for found in hit.values() for t in found}
    return [t for t in tests if t in chosen], {p for p, found in hit.items() if not found}


def no_modal_dialogs():
    """Sin pantalla, un aviso modal bloquearía la prueba: los que ninguna prueba espera se apuntan y responden «No»."""
    from lnc.qt import qtk

    def show(icon, title, message, buttons, parent):
        test = next((f.name for f in reversed(traceback.extract_stack()) if f.name.startswith("test_")), "?")
        print("aviso no previsto:", title, "·", (message or "").splitlines()[:1], "· en", test)

    qtk._MessageBox._show = staticmethod(show)


def _run_tests(part, parts, tests):
    """Ejecuta una parte en este proceso. Devuelve cuántas pruebas fallaron."""
    failed = 0
    # El prefijo lnepub- permite que el hook de limpieza borre restos de una parte interrumpida.
    with tempfile.TemporaryDirectory(prefix="lnepub-test-", ignore_cleanup_errors=True) as tmp:
        temp = Path(tmp)
        # Antes de importar Qt y la app. Los procesos de trabajo heredan este entorno.
        for var in ("APPDATA", "LOCALAPPDATA"):
            os.environ[var] = str(temp / var.lower())
        os.environ["LNC_SIN_CHROMIUM"] = "1"
        no_modal_dialogs()
        logging.getLogger().addHandler(logging.NullHandler())
        from lnc.ventana import app
        from lnc.util import sidefiles
        from tests import helpers

        sidefiles.SETTINGS = temp / "ajustes.json"
        helpers.TMP = temp
        selected = tests[part::parts]
        modules = {}
        for module_name, _ in selected:
            if module_name not in modules:
                module = import_module(f"tests.{module_name}")
                if hasattr(module, "TMP"):
                    module.TMP = temp
                modules[module_name] = module
        for module_name, name in selected:
            try:
                getattr(modules[module_name], name)()
                print("ok", name, flush=True)
            except Exception:
                failed += 1
                print("FAIL", name)
                traceback.print_exc()
                sys.stdout.flush()
    from PySide6.QtWidgets import QApplication
    if QApplication.instance():  # el portapapeles de Qt puede provocar un fallo al salir
        QApplication.clipboard().clear()
    return failed


PART_LIMIT = 900  # s que puede tardar la suite en paralelo (unos 300 en local, 60 en CI): más es una parte colgada


def _quiet_crashes():
    """Un proceso hijo que aborta (Qt, Chromium) se cierra y deja su código: Windows lo dejaba esperando a su
    ventana de error, sin cerrar, y la suite esperaba con él (CI colgada 10 minutos)."""
    if sys.platform != "win32":
        return
    import ctypes
    ctypes.windll.kernel32.SetErrorMode(0x0001 | 0x0002 | 0x8000)  # sin ventanas de error críticos ni de fallo
    try:
        ctypes.cdll.ucrtbase._set_abort_behavior(0, 0x1 | 0x2)  # abort(): sin mensaje ni informe a Windows
    except (OSError, AttributeError):
        pass


def _run_parallel(parts, tests, launcher, only):
    """Reparte la suite en parts procesos, cada uno con su propia carpeta temporal (TEMP): dos pruebas a la vez no
    ven los archivos de la otra. Muestra la salida de cada parte al acabar. Devuelve el código de salida."""
    import subprocess
    import time

    # la salida de las partes, a un archivo en cp1252: una letra que no cabe («❮») tiraba el lanzador y el resultado
    sys.stdout.reconfigure(errors="replace")
    start = time.time()
    with tempfile.TemporaryDirectory(prefix="lnepub-test-", ignore_cleanup_errors=True) as root:
        runs = []
        for part in range(parts):
            temp = Path(root) / f"parte{part}"
            temp.mkdir()
            log = open(temp.with_suffix(".log"), "w+", encoding="utf-8", errors="replace")
            env = {**os.environ, "TEMP": str(temp), "TMP": str(temp), "TMPDIR": str(temp), "PYTHONIOENCODING": "utf-8"}
            # -X faulthandler: si el proceso se cae (código 3221225477) deja la pila de Python en su salida
            args = [sys.executable, "-X", "faulthandler", str(launcher), "--parte", f"{part}/{parts}"]
            if only is not None:
                args.extend(["--solo", only])
            proc = subprocess.Popen(args, stdout=log, stderr=subprocess.STDOUT, env=env)
            runs.append((proc, log))
        ok = failed = 0
        deadline = start + PART_LIMIT
        for part, (proc, log) in enumerate(runs):
            try:
                code = proc.wait(timeout=max(1.0, deadline - time.time()))
            except subprocess.TimeoutExpired:  # colgada: se para y cuenta como caída, con lo que llegó a escribir
                proc.kill()
                code = proc.wait()
                log.seek(0, os.SEEK_END)
                log.write(f"\nparte parada: seguía al cabo de {PART_LIMIT} s\n")
            log.seek(0)
            output = log.read()
            log.close()
            print(output, end="")
            lines = output.splitlines()
            ok_here = sum(line.startswith("ok ") for line in lines)
            failed_here = sum(line.startswith("FAIL ") for line in lines)
            ok, failed = ok + ok_here, failed + failed_here
            done = {line.split()[1] for line in lines if line.startswith(("ok ", "FAIL ")) and len(line.split()) > 1}
            undone = [name for _, name in tests[part::parts] if name not in done]
            if undone or (code and not failed_here):
                failed += 1  # se cayó (con o sin un FAIL antes): las que quedaban no pasan por buenas
                # todas hechas y aun así un código: se cayó al cerrar (orden de destrucción de Qt/WebEngine), no en una prueba
                print(f"FAIL la parte {part + 1} de {parts} terminó con el código {code} " +
                      (f"y {len(undone)} pruebas sin hacer, desde {undone[0]}" if undone else
                       "al salir del proceso, con todas sus pruebas hechas"))
    print(f"\n{ok} correctas, {failed} con FAIL en {time.time() - start:.0f} s ({parts} procesos)")
    return 1 if failed else 0


def main(launcher):
    parser = argparse.ArgumentParser()
    parser.add_argument("--parte", metavar="K/N")
    parser.add_argument("--paralelo", type=int, metavar="N")
    parser.add_argument("--solo", metavar="PRUEBA[,PRUEBA...]",
                        help="pruebas o módulos por nombre o patrón: test_a,test_pdf_*,tests/test_web_sheet_editing.py")
    args = parser.parse_args()
    tests = discover()
    if args.solo is not None:
        tests, unknown = select(tests, args.solo)
        if unknown:
            parser.error(f"Pruebas desconocidas: {', '.join(repr(name) for name in sorted(unknown))}")

    if args.parte is not None:
        part, parts = map(int, args.parte.split("/"))
        _quiet_crashes()
        return int(bool(_run_tests(part, parts, tests)))
    default_parts = 1 if args.solo is not None else min(4, os.cpu_count() or 1)
    parts = args.paralelo if args.paralelo is not None else default_parts
    if parts > 1:
        return _run_parallel(parts, tests, launcher, args.solo)
    return int(bool(_run_tests(0, 1, tests)))
