"""Reglas de arquitectura de lnc/: qué área puede importar a cuál y que los mixins no lean atributos que nadie crea.
Las reglas son las de CLAUDE.md; sin esta prueba se rompían en silencio (el editor llegó a importar de app)."""
import ast
import inspect
import textwrap
from pathlib import Path

import lnc

TMP = None

PACKAGE = Path(lnc.__file__).parent

# Área -> áreas de lnc que puede importar (además de sí misma y de lnc a secas, por lnc.ROOT)
ALLOWED = {
    "util": set(),
    "motor": {"util"},  # sin interfaz: corre en el proceso de trabajo
    "qt": {"util"},
    "editor": {"util", "qt", "motor", "ventana"},
    "ventana": {"util", "qt", "motor", "editor"},
}
# Excepciones a sabiendas: (módulo que importa, módulo importado) -> por qué
EXCEPTIONS = {
    ("lnc.qt.qtk.application", "lnc.editor.webview"): "Chromium se prepara antes de crear la QApplication",
}


def _modules():
    """{nombre del módulo: ruta} de todo lnc/."""
    found = {}
    for path in PACKAGE.rglob("*.py"):
        parts = path.relative_to(PACKAGE.parent).with_suffix("").parts
        found[".".join(parts[:-1] if parts[-1] == "__init__" else parts)] = path
    return found


def _imports(name, path, modules):
    """Los módulos de lnc que importa name, también los de dentro de funciones."""
    package = name if path.name == "__init__.py" else name.rsplit(".", 1)[0]
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom):
            base = node.module or ""
            if node.level:
                base = ".".join(package.split(".")[:len(package.split(".")) - node.level + 1] + ([base] if base else []))
            targets = [f"{base}.{a.name}" if f"{base}.{a.name}" in modules else base for a in node.names]
        elif isinstance(node, ast.Import):
            targets = [a.name for a in node.names]
        else:
            continue
        for target in targets:
            yield target


def test_each_area_imports_only_the_areas_below_it():
    """motor y util no tocan la interfaz; qt no conoce la ventana ni el editor; fuera de la ventana nadie importa app
    (el editor llega al libro y a la ventana por self.app). Una excepción nueva se anota en EXCEPTIONS con su motivo."""
    modules = _modules()
    wrong = []
    for name, path in sorted(modules.items()):
        area = name.split(".")[1] if "." in name else ""
        for target in _imports(name, path, modules):
            if (name, target) in EXCEPTIONS:
                continue
            if area in ("util", "motor") and target.split(".")[0] in ("PySide6", "shiboken6"):
                wrong.append(f"{name} importa {target}: {area} no tiene interfaz")
            if not target.startswith("lnc.") or not area:
                continue
            other = target.split(".")[1]
            if other != area and other not in ALLOWED[area]:
                wrong.append(f"{name} importa {target}")
            if target.startswith("lnc.ventana.app") and not name.startswith("lnc.ventana.app"):
                wrong.append(f"{name} importa {target}: solo la ventana principal importa app")
    assert not wrong, "\n".join(wrong)


def _missing_attributes(cls, created=()):
    """Atributos que los métodos de cls (y de sus mixins de lnc) leen de self y que ni la clase, ni Qt, ni ninguna
    asignación self.x = … crean: un AttributeError esperando a que alguien pulse ese botón."""
    defined, used = set(dir(cls)) | set(created), {}
    for klass in cls.__mro__:
        if not klass.__module__.startswith("lnc."):
            continue
        for node in ast.walk(ast.parse(textwrap.dedent(inspect.getsource(klass)))):
            if isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Attribute):
                node = ast.Attribute(node.target.value, node.target.attr, ast.Load())  # self.x += 1 primero lo lee
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == "self":
                if isinstance(node.ctx, ast.Load):
                    used.setdefault(node.attr, f"{klass.__module__}.{klass.__name__}")
                else:
                    defined.add(node.attr)
            elif (isinstance(node, ast.Call) and getattr(node.func, "id", "") == "setattr" and len(node.args) > 1
                  and getattr(node.args[0], "id", "") == "self" and isinstance(node.args[1], ast.Constant)):
                defined.add(node.args[1].value)
    return {f"{attr} ({where})" for attr, where in used.items() if attr not in defined}


def test_mixins_only_read_attributes_that_exist():
    """App, TextEditor y Sheet se arman con mixins que comparten estado por self: renombrar un atributo en uno
    dejaba a otro leyendo el viejo, y el fallo solo salía al usar esa función."""
    from lnc.editor import editor, texteditor
    from lnc.ventana import app
    more = {f"{name}_var" for name, _ in app.MORE_FIELDS}  # los crea un setattr en App.__init__
    for cls, created in ((app.App, more), (texteditor.TextEditor, ()), (editor.Sheet, ())):
        missing = _missing_attributes(cls, created)
        assert not missing, f"{cls.__name__}: " + ", ".join(sorted(missing))
