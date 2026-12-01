"""Traducciones guardadas y memoria compartida por serie."""
import collections
import json
import re
from pathlib import Path

from lnc.motor import convert
from lnc.util import sidefiles


def path(pdf):
    return sidefiles.path(pdf, ".lnepub.traduccion.json")


def read(pdf):
    """Traducciones guardadas de este libro: {"src", "dst", "done": {clave del original: {"text", "hand", "src",
    "dst"}}}. Cada párrafo lleva sus idiomas: se puede haber traducido parte a otro por error. Los guardados antes
    sin ellos toman los del archivo. Además, si los tiene: "source" (el original, para la memoria de la serie),
    "memory" (la traducción viene de otro tomo) y "review" (lo que dijo la IA revisora: {"for": clave de la
    traducción que miró, y "ok" o "problem" y "fix"})."""
    return _read_file(path(pdf))


def _read_file(file_path):
    empty = {"src": "auto", "dst": "es", "done": {}}
    try:
        data = json.loads(Path(file_path).read_text(encoding="utf-8"))
        src, dst = str(data.get("src") or "auto"), str(data.get("dst") or "es")
        done = {}
        for k, v in data["done"].items():
            if isinstance(v, dict) and str(v.get("text") or "").strip():  # el .json se puede editar a mano
                entry = done[str(k)] = {"text": str(v["text"]), "hand": bool(v.get("hand")),
                                        "src": str(v.get("src") or src), "dst": str(v.get("dst") or dst)}
                if v.get("source"):
                    entry["source"] = str(v["source"])
                if v.get("memory"):
                    entry["memory"] = True
                check = v.get("review")
                if isinstance(check, dict) and check.get("for"):
                    entry["review"] = {"for": str(check["for"])} | (
                        {"problem": str(check.get("problem") or ""), "fix": str(check["fix"])}
                        if str(check.get("fix") or "").strip() else {"ok": True})
        return {"src": src, "dst": dst, "done": done}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return empty


def _memory_path():
    return sidefiles.SETTINGS.with_suffix(".memoria.json")  # junto a las preferencias: vale para cualquier carpeta


def memory_index():
    """{serie en minúsculas: [archivos de traducción de sus tomos]}."""
    try:
        store = json.loads(_memory_path().read_text(encoding="utf-8"))
        return store if isinstance(store, dict) else {}
    except (OSError, ValueError):
        return {}


def remember_series(pdf, series):
    """Apunta dónde está la traducción de este tomo con el nombre de su serie: los demás tomos reutilizan lo ya
    traducido aunque estén en otra carpeta. No copia nada: cada tomo sigue con su archivo."""
    series, file_path = series.strip().lower(), str(path(pdf).resolve())
    store = memory_index()
    paths = store.get(series) if isinstance(store.get(series), list) else []
    if not series or file_path in paths:
        return
    store[series] = paths + [file_path]
    try:
        _memory_path().parent.mkdir(parents=True, exist_ok=True)
        sidefiles.write_json(_memory_path(), store)
    except OSError:
        pass  # sin esto solo se reutiliza lo de la misma carpeta


def series_memory(pdf, series):
    """Lo ya traducido en los otros tomos de la serie: {clave del original: {"text", "hand", "src", "dst", "volume"
    y, si se guardó, "source"}}. Tomos apuntados por remember_series y los de la carpeta de este (uno movido
    pierde su ruta); cada uno, solo si su revisión dice que es de la serie. Entre dos tomos gana lo corregido a
    mano y luego el más reciente."""
    series = series.strip().lower()
    if not series:
        return {}
    store, own = memory_index(), path(pdf).resolve()
    listed = [Path(p) for p in store.get(series, []) if isinstance(p, str)] if isinstance(store.get(series), list) else []
    alive = [p for p in listed if p.is_file()]
    if len(alive) != len(listed):  # tomos borrados o movidos: fuera del índice
        store[series] = [str(p) for p in alive]
        try:
            sidefiles.write_json(_memory_path(), store)
        except OSError:
            pass
    found, seen = [], {own}
    for file_path in alive + sorted(own.parent.glob("*.lnepub.traduccion.json")):
        file_path = file_path.resolve()
        if file_path in seen:
            continue
        seen.add(file_path)
        try:
            review = file_path.with_name(file_path.name.removesuffix(".traduccion.json") + ".json")
            state = json.loads(review.read_text(encoding="utf-8"))
            if str(state.get("series", "")).strip().lower() == series:
                found.append((file_path.stat().st_mtime, str(state.get("volume", "")).strip(),
                              _read_file(file_path)["done"]))
        except (OSError, ValueError, AttributeError):
            continue
    memory = {}
    for _, volume, done in sorted(found, key=lambda f: f[0]):
        for k, entry in done.items():
            if k not in memory or entry["hand"] or not memory[k]["hand"]:
                memory[k] = entry | {"volume": volume}
    return memory
