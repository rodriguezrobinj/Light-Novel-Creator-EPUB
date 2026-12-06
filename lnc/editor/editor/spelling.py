"""Ortografía, léxico y sugerencias del editor."""

import multiprocessing
import queue
import re

from lnc.motor import convert


WORD = re.compile(r"\w+")  # como (?<!\w)palabra(?!\w): «abc1» no es «abc»


_thesaurus = None  # {palabra en minúsculas: [[sinónimos de cada acepción]]}, leído la primera vez que se pide


def _load_thesaurus():
    """{palabra en minúsculas: [[sinónimos de cada acepción]]} del tesauro, leído la primera vez."""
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
    return _thesaurus


# Terminaciones de los verbos regulares -> infinitivos que se prueban (el tesauro solo trae infinitivos)
_VERB_FORMS = (
    ("ando ado ada ados adas aba abas ábamos abais aban aste asteis aron ara aras áramos arais aran ase ases "
     "ásemos aseis asen é ó as a an amos áis", ("ar",)),
    ("iendo yendo ido ida idos idas ía ías íamos íais ían í iste ió imos isteis ieron yó yeron iera ieras iéramos "
     "ierais ieran iese ieses iésemos ieseis iesen ís", ("er", "ir")),
    ("o e es en emos éis", ("ar", "er", "ir")),
    ("a as an amos áis", ("er", "ir")),  # subjuntivo de -er/-ir («vivamos»), igual que el presente de -ar
)
_ENDINGS = sorted(((e, infs) for forms, infs in _VERB_FORMS for e in forms.split()), key=lambda x: -len(x[0]))
_FUTURE = ("é", "ás", "á", "emos", "éis", "án", "ía", "ías", "íamos", "íais", "ían")  # tras el infinitivo: «mirará»
_CLITIC = re.compile(r"(?:me|te|se|nos|os)?(?:lo|la|los|las|le|les)$|(?:me|te|se|nos)$")  # «mirándola», «sentarse»
_PLAIN = str.maketrans("áéíóú", "aeiou")


def verb_lemma(word):
    """Infinitivo de una forma verbal regular que no está en el tesauro («corría» → «correr», «susurraron» →
    «susurrar», «mirándola» → «mirar», «pidió» → «pedir»), o "" si no se halla.
    shortcut: solo verbos regulares y cambios de raíz (e→ie/i, o→ue/u, c→qu, g→gu, z→c); los irregulares («fue»,
    «hizo», «tuvo») siguen sin sinónimos; con el lematizador de Hunspell se cubrirían."""
    thesaurus, low = _load_thesaurus(), word.lower()
    if low in thesaurus:
        return ""
    bases = [low] + [low[:m.start()].translate(_PLAIN) for m in [_CLITIC.search(low)] if m and m.start() >= 3]
    for base in bases:
        if base in thesaurus and base.endswith(("ar", "er", "ir")):  # «sentarse» → «sentar»
            return base
        for end in _FUTURE:
            if base.endswith(end) and base[:-len(end)] in thesaurus and base[:-len(end)].endswith(("ar", "er", "ir")):
                return base[:-len(end)]
        # Los de la terminación más larga que casa; si salen dos («vivamos»: vivar o vivir), no se sabe cuál es
        found, length = set(), 0
        for end, infs in _ENDINGS:
            stem = base[:-len(end)]
            if found and len(end) < length:
                break
            if not base.endswith(end) or len(stem) < 2:
                continue
            # (raíz, infinitivos que admite): e→i y o→u solo pasan en los de -ir («pidió» es «pedir», no «peder»)
            ir = tuple(i for i in infs if i == "ir")
            stems = [(stem, infs), (re.sub(r"ie(?=[^aeiou]*$)", "e", stem), infs),
                     (re.sub(r"ue(?=[^aeiou]*$)", "o", stem), infs), (re.sub(r"i(?=[^aeiou]*$)", "e", stem), ir),
                     (re.sub(r"u(?=[^aeiou]*$)", "o", stem), ir), (re.sub(r"qu$", "c", stem), infs),
                     (re.sub(r"gu$", "g", stem), infs), (re.sub(r"c$", "z", stem), infs)]
            hits = {root + inf for root, allowed in stems for inf in allowed if root + inf in thesaurus}
            if hits:
                found, length = found | hits, len(end)
        if found:
            return found.pop() if len(found) == 1 else ""
    return ""


def _synonym_keys(word):
    """([(lema, ¿plural?, ¿femenino?)] que se buscan en el tesauro, infinitivo si es un verbo conjugado o "")."""
    thesaurus, low = _load_thesaurus(), word.lower()
    # lo hallado vuelve a la forma de word («casas» → «hogares», «bonita» → «linda»)
    tries = [(low, False, False)] + ([(low[:-2], True, False), (low[:-1], True, False)] if low.endswith("es")
                                     else [(low[:-1], True, False)] if low.endswith("s") else [])
    tries += [(key[:-1] + "o", plural, True) for key, plural, _ in tries if key.endswith("a")]
    if not any(thesaurus.get(key) for key, _, _ in tries) and (lemma := verb_lemma(word)):
        return [(lemma, False, False)], lemma
    return tries, ""


def synonyms_title(word):
    """Título del submenú: «Sinónimos de «correr»» si salen los del infinitivo de un verbo conjugado."""
    lemma = _synonym_keys(word)[1]
    return f"Sinónimos de «{lemma}»" if lemma else "Sinónimos"


def synonyms(word, limit=12):
    """Sinónimos de word del tesauro de LibreOffice (OpenThesaurus-es, dict/th_es_v2.dat), sin repetir ni la
    propia palabra, alternando sus acepciones («casa»: vivienda, hogar, edificio…) para que las 12 no sean de
    una sola. El tesauro solo trae lemas: si no está, se prueba el singular, el masculino y el infinitivo
    (verb_lemma: los de un verbo conjugado salen en infinitivo)."""
    low, (tries, _) = word.lower(), _synonym_keys(word)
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
