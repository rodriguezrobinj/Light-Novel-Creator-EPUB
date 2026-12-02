"""Ortografía, léxico y sugerencias del editor."""

import multiprocessing
import queue
import re

from lnc.motor import convert


WORD = re.compile(r"\w+")  # como (?<!\w)palabra(?!\w): «abc1» no es «abc»


_thesaurus = None  # {palabra en minúsculas: [[sinónimos de cada acepción]]}, leído la primera vez que se pide


def synonyms(word, limit=12):
    """Sinónimos de word del tesauro de LibreOffice (OpenThesaurus-es, dict/th_es_v2.dat), sin repetir ni la
    propia palabra, alternando sus acepciones («casa»: vivienda, hogar, edificio…) para que las 12 no sean de
    una sola. El tesauro solo trae lemas: si no está, se prueba el singular y el masculino.
    shortcut: las formas verbales conjugadas («corría») no tienen sinónimos; con Hunspell se podría buscar su infinitivo."""
    global _thesaurus
    if _thesaurus is None:
        _thesaurus = {}
        try:
            lines = (convert.SPELL_DIR / "th_es_v2.dat").read_text(encoding="latin-1").splitlines()
        except OSError:
            lines = []  # sin el archivo, sin sinónimos: el menú no los ofrece
        i = 1  # la primera línea es la codificación
        while i < len(lines):
            head, _, count = lines[i].partition("|")
            n = int(count) if count.isdigit() else 0
            found = _thesaurus.setdefault(head.lower(), [])
            for line in lines[i + 1:i + 1 + n]:
                found.append([re.sub(r"\s*\(.*?\)", "", w).strip() for w in line.split("|")[1:]])  # «necio (fig.)»
            i += 1 + n
    low = word.lower()
    # (lema, ¿plural?, ¿femenino?): lo hallado vuelve a la forma de word («casas» → «hogares», «bonita» → «linda»)
    tries = [(low, False, False)] + ([(low[:-2], True, False), (low[:-1], True, False)] if low.endswith("es")
                                     else [(low[:-1], True, False)] if low.endswith("s") else [])
    tries += [(key[:-1] + "o", plural, True) for key, plural, _ in tries if key.endswith("a")]
    out = []
    for key, plural, feminine in tries:
        senses = _thesaurus.get(key, [])
        for n in range(max(map(len, senses), default=0)):
            for w in (sense[n] for sense in senses if n < len(sense)):
                if " " not in w:  # una locución («en seguida») no se declina
                    w = w[:-1] + "a" if feminine and w.endswith("o") else w
                    w = _plural(w) if plural and w else w
                if w and w.lower() not in (low, key) and w not in out:
                    out.append(w)
        if out:
            break
    return out[:limit]


def _plural(word):
    """Plural español sencillo: «casa» → «casas», «hogar» → «hogares», «edificación» → «edificaciones»; lo que
    ya acaba en s o x («crisis») queda igual."""
    if word[-1] in "aeiouáéíóú":
        return word + "s"
    if word[-1] in "sx":
        return word
    if word[-1] == "z":  # «lápiz» → «lápices», no «lápizes»
        return word[:-1] + "ces"
    if len(word) > 1 and word[-2] in "áéíóú":  # la tilde de «-ción» se va al ganar una sílaba
        word = word[:-2] + "aeiou"["áéíóú".index(word[-2])] + word[-1]
    return word + "es"


def match_case(model, word):
    """word con las mayúsculas de model: «CASA» → «HOGAR», «Casa» → «Hogar»."""
    if model.isupper() and len(model) > 1:
        return word.upper()
    return word[:1].upper() + word[1:] if model[:1].isupper() else word


# Piezas que se comparan en «Mostrar cambios»: cada etiqueta entera (el código), cada letra de chino o japonés (no
# llevan espacios: una «palabra» era el párrafo entero), las demás palabras, cada signo y los espacios. El signo va
# aparte: con «atención.» de una pieza, escribir tras «atención» marcaba también la palabra de antes
CJK = "⺀-鿿豈-﫿＀-￯"
WORDS = re.compile(rf"<[^<>]*>|[{CJK}]|\w+|[^\w\s<]|\s+|<")


def _spell_server(requests, replies):
    """Proceso de ortografía del editor: carga Hunspell una vez (~4 s) y responde mientras el editor está
    abierto. ("check", [palabras]) -> ("unknown", [las que no están]); ("suggest", palabra) -> ("suggestions",
    palabra, [sugerencias]); ("first", palabra): la misma, antes que las demás (clic derecho); ("reset",): el
    editor se cerró, se olvida lo pedido (el proceso sigue para el siguiente, App.spell_process); None termina.
    Las revisiones pasan antes que las sugerencias pendientes (~1 s cada una): lo que se escribe se subraya
    enseguida."""
    spell, pending, done, good = convert._hunspell(), [], set(), set()  # good: las correctas, para sugerir
    parent = multiprocessing.parent_process()  # None si corre en un hilo (pruebas)
    while True:
        if not pending:
            try:
                pending.append(requests.get(timeout=2))
            except queue.Empty:
                if parent is not None and not parent.is_alive():
                    return  # la ventana murió sin avisar: la cola no se cierra y esperaría para siempre
                continue
        while True:
            try:
                pending.append(requests.get_nowait())
            except queue.Empty:
                break
        if None in pending:
            return
        if ("reset",) in pending:  # lo de antes era del editor cerrado: sus sugerencias ya no hacen falta
            pending = pending[len(pending) - pending[::-1].index(("reset",)):]
            done.clear()
            good.clear()
        for _, words in [r for r in pending if r[0] == "check"]:
            unknown = [w for w in words if not spell.lookup(w)]
            good.update(set(words) - set(unknown))
            replies.put(("unknown", unknown))
        firsts = [r[1] for r in pending if r[0] == "first"]
        pending = [("suggest", w) for w in reversed(firsts)] + [r for r in pending if r[0] == "suggest"]
        pending = [r for n, r in enumerate(pending) if r[1] not in done and r not in pending[:n]]
        if pending:
            word = pending.pop(0)[1]
            done.add(word)
            replies.put(("suggestions", word, convert.spell_suggestions(word, good)))


def start_spell_process():
    """(peticiones, respuestas, proceso) de _spell_server, o None si no arranca: el editor sigue sin él."""
    try:
        requests, replies = multiprocessing.Queue(), multiprocessing.Queue()
        # al cerrar, el servidor se detiene y nadie lee lo que quedó por enviar: sin esto, la app no termina
        requests.cancel_join_thread()
        proc = multiprocessing.Process(target=_spell_server, args=(requests, replies), daemon=True)
        proc.start()
        return requests, replies, proc
    except Exception:
        return None
