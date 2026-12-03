"""Historial de cambios y deshacer por capítulo."""

import difflib
import hashlib
import html
import re

from lnc.motor import convert


HISTORY_STEPS = 100  # pasos de deshacer (y de rehacer) del editor que se guardan por capítulo
# shortcut: se guardan los últimos 400 capítulos editados del libro; si alguien necesita más, subirlo
HISTORY_KEPT = 400


def _history_lines(text):
    return [line.strip() for line in text.split("\n\n") if line.strip()]


TAG = re.compile(r"""</?[A-Za-z](?:"[^"]*"|'[^']*'|[^<>"'])*>""")


def same_tags(line):
    """La línea con sus atributos sin escapar: hasta PR #58 section_text daba «href="?a=1&b=2"» y ahora
    «&amp;b=2». Lo guardado antes (historial, borrador) se compara así y sigue encajando."""
    return TAG.sub(lambda m: html.unescape(m[0]), line)


BARE_AMP = re.compile(r"&(?!(?:[A-Za-z][A-Za-z0-9]*|#\d+|#[xX][0-9A-Fa-f]+);)")


def escaped_tags(text):
    """Lo guardado antes de PR #58 (historial, borrador: «href="?a=1&b=2"») al formato de ahora («&amp;b=2»), para
    que «Mostrar cambios» no vea cambiado un párrafo que no se tocó. Lo de ahora queda igual."""
    return TAG.sub(lambda m: BARE_AMP.sub("&amp;", m[0]), text)


def _history_key(text):
    """Clave del texto de un capítulo en editor_history: sin el número de sus marcas («[Separador 7]»), que cambia
    al añadir o quitar párrafos en otro capítulo, y corta, para guardarla en la revisión. Un «* * *» escrito y una
    [Imagen x.jpg] nueva son, al aceptar, un separador y una ilustración del libro (convert.edit_section): la hoja
    los vuelve a abrir como [Separador N] e [Ilustración N], y su deshacer no se encontraba."""
    def same(line):
        if m := convert.PICTURE.fullmatch(line):
            return "[Separador]" if m[1] == "Separador" else "[Ilustración]"
        return "[Separador]" if convert.SCENE_BREAK.fullmatch(line) else convert.TOKEN.sub(r"[\1]", same_tags(line))
    plain = "\n\n".join(same(line) for line in _history_lines(text))
    return hashlib.sha1(plain.encode("utf-8")).hexdigest()[:20]


def _history_delta(after, before):
    """before escrito frente a after: [i, j] es after[i:j] tal cual y un texto es una línea suya. Así la revisión
    guarda solo lo cambiado, y lo igual toma las marcas de ahora."""
    a, b = _history_lines(after), _history_lines(before)
    out = []
    for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        out += [[i1, i2]] if op == "equal" else b[j1:j2]
    return out


def _history_apply(delta, text):
    lines = _history_lines(text)
    return "\n\n".join(x for part in delta for x in (lines[part[0]:part[1]] if isinstance(part, list) else [part]))


def history_entry(history, text):
    """(versiones del deshacer del capítulo que ahora es text, de la más vieja a la más nueva; posición de text en
    ellas; el texto del principio), o None si no hay. Lo de después de text es lo que se puede rehacer."""
    entry = history.get(_history_key(text))
    try:
        if isinstance(entry, dict):
            versions, at = [escaped_tags(_history_apply(d, text)) for d in entry["v"]], int(entry["at"])
            return ((versions, at, escaped_tags(_history_apply(entry["first"], text))) if 0 <= at < len(versions)
                    else None)
        if isinstance(entry, list):  # revisión de antes: [el de antes de aceptar, el del principio], uno por aceptar
            first, versions = _history_apply(entry[1], text), [text]
            while isinstance(entry, list) and len(versions) < HISTORY_STEPS:
                older = _history_apply(entry[0], versions[0])
                if older in versions:
                    break
                versions.insert(0, older)
                entry = history.get(_history_key(older))
            return [escaped_tags(v) for v in versions], len(versions) - 1, escaped_tags(first)
    except (TypeError, IndexError, KeyError, ValueError):  # revisión editada a mano
        pass
    return None


def history_add(history, versions, at, first, loaded=None):
    """Al aceptar en el editor: el deshacer del capítulo (versions, de la más vieja a la más nueva), el capítulo como
    queda (versions[at]) y como estaba al principio. loaded: como estaba al abrir, cuya entrada ya no vale."""
    text = versions[at]
    key = _history_key(text)
    if loaded is not None:
        history.pop(_history_key(loaded), None)
    history.pop(key, None)  # al final: es lo más nuevo
    if len(versions) > 1 or _history_lines(first) != _history_lines(text):
        history[key] = {"v": [_history_delta(text, v) for v in versions], "at": at,
                        "first": _history_delta(text, first)}
    for old in list(history)[:-HISTORY_KEPT]:
        del history[old]


def history_firsts(first, versions):
    """{línea de cada versión: su línea en first, None si es un párrafo nuevo desde entonces}, para «Mostrar
    cambios» frente al principio (editor.compared). Los párrafos que cambian a la vez se emparejan en orden."""
    old, out = _history_lines(first), {}
    for version in versions:
        new = _history_lines(version)
        for op, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
            for n in range(j2 - j1):
                out.setdefault(new[j1 + n], old[i1 + n] if op != "insert" and n < i2 - i1 else None)
    return out


def undo_versions(doc, dumped, limit=HISTORY_STEPS):
    """([texto de cada paso del deshacer de doc, del más viejo al más nuevo], posición del de ahora): se deshace y
    rehace entero para leerlos y doc queda como estaba. Los pasos que no cambian el texto no cuentan."""
    versions, back = [dumped(doc)], 0
    while back < limit and doc.isUndoAvailable():
        doc.undo()
        back += 1
        versions.insert(0, dumped(doc))
    for _ in range(back):
        doc.redo()
    at, ahead = len(versions) - 1, 0
    while ahead < limit and doc.isRedoAvailable():
        doc.redo()
        ahead += 1
        versions.append(dumped(doc))
    for _ in range(ahead):
        doc.undo()
    out, now = [], at
    for n, version in enumerate(versions):
        if not out or _history_lines(out[-1]) != _history_lines(version):
            out.append(version)
        if n == now:  # contado con su índice de antes de quitar los iguales: restando a la vez, se salía de la lista
            at = len(out) - 1
    return out, at
