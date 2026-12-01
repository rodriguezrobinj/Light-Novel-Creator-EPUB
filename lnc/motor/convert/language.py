"""Ortografía, nombres, honoríficos y métricas de lectura."""

import collections
import difflib
import functools
import html
import re
import unicodedata

from lnc import ROOT

from .markup import TAGS, _plain
from .memo import _memo


SOFT_HYPHEN = "\u00ad"  # guion de partición: solo se ve si cae al final de la línea

HONORIFICS = {"san", "sama", "kun", "chan", "dono", "sensei", "senpai", "sempai", "nee", "nii", "onee", "onii",
              "neesan", "niisan", "oneesan", "oniisan", "ue"}


def _fold(text):
    """Clave de un nombre sin tildes, mayúsculas, guiones ni espacios: "Tiño-Sama" -> "tinosama"."""
    plain = "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))
    return re.sub(r"[\s\-]", "", plain.lower())


@_memo  # por párrafo: el informe con glosario lo pide tras cada edición, y el libro entero tardaba 0,3 s
def _block_names(block_html):
    """_name_forms de un párrafo."""
    text = html.unescape(TAGS.sub("", block_html))
    tokens = re.findall(r"[^\W\d_]+(?:-[^\W\d_]+)*", text)
    common = frozenset(_fold(t) for t in tokens if t[:1].islower())
    proper = frozenset(_fold(re.split(r"[- ]", m.group(1))[0])
                       for m in re.finditer(r"(?<=[\w,;]) ([^\W\d_][\w-]*)", text) if m.group(1)[:1].isupper())
    forms = collections.Counter(t for t in tokens if t[:1].isupper() and not (len(t) > 1 and t.isupper()))
    forms.update(f"{a} {b}" for a, b in zip(tokens, tokens[1:]) if a[:1].isupper() and b.lower() in HONORIFICS)
    return forms, common, proper


def _name_forms(book):
    """(formas con mayúscula y sus veces, claves _fold de las palabras que salen en minúscula, claves de las que
    van con mayúscula a mitad de frase, como los nombres propios)."""
    forms, common, proper = collections.Counter(), set(), set()
    for b in book.blocks:
        if b.kind in ("p", "heading"):
            f, c, p = _block_names(b.html)
            forms.update(f)
            common |= c
            proper |= p
    return forms, common, proper


def proper_names(book):
    """Los nombres propios del libro y sus veces: {forma: veces}. Palabras con mayúscula que nunca salen en
    minúscula y que van con mayúscula a mitad de frase; sin las formas con el honorífico aparte."""
    forms, common, proper = _name_forms(book)
    return {f: n for f, n in forms.items() if " " not in f and len(_fold(f)) >= 3 and _fold(f) not in common
            and _fold(f.split("-")[0]) in proper}


def _one_edit(a, b):
    """a y b se diferencian en una letra: cambiada, de más o de menos."""
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    a, b = sorted((a, b), key=len)
    return len(b) - len(a) == 1 and any(b[:i] + b[i + 1:] == a for i in range(len(b)))


def glossary_fixes(book, glossary):
    """{forma del libro: término del glosario} de los nombres que no están en el glosario pero son uno de sus
    términos con otras tildes o guiones, o con una letra distinta si el término tiene 5 o más ("Emilía",
    "Reinhart"). Con menos, una letra separa nombres distintos ("Rem" / "Ram")."""
    terms = {_fold(t): t for t in glossary}
    known = set(glossary)
    fixes = {}
    for form in proper_names(book):
        key = _fold(form)
        term = terms.get(key) or next((t for k, t in terms.items() if len(k) >= 5 and _one_edit(key, k)), None)
        if term and form not in known:
            fixes[form] = term
    return fixes


def name_variants(book):
    """Nombres escritos de varias formas ("Greg-sama" / "Greg sama", "Tino" / "Tiño"):
    [[forma más usada, otras…]], los más frecuentes primero. Solo palabras con mayúscula que nunca
    salen en minúscula ("Él" / "El", "Tú" / "Tu") y que alguna vez van con mayúscula en mitad de una
    frase, como los nombres propios ("Utilizó" / "Utilizo" al empezar frase, "Ja-ja" / "Jaja", no)."""
    forms, common, proper = _name_forms(book)
    groups = collections.defaultdict(dict)
    for form, n in forms.items():
        key = _fold(form)
        if len(key) >= 3 and key not in common:
            groups[key][form] = n
    found = [sorted(g, key=lambda f: -g[f]) for g in groups.values()
             if len(g) > 1 and any(_fold(re.split(r"[- ]", f)[0]) in proper for f in g)]
    return sorted(found, key=lambda g: -sum(forms[f] for f in g))


# Honorífico tras un nombre: «Subaru-kun», «Subaru kun»
HONORIFIC = re.compile(r"(?<![\w-])([^\W\d_]+)(-| )((?i:" + "|".join(sorted(HONORIFICS, key=len, reverse=True))
                       + r"))(?![\w-])")
SOLE_WORD = re.compile(r"(?<![\w-])[^\W\d_]+(?![\w-])")
HONORIFIC_ENDS = tuple(HONORIFICS)  # solo una palabra que acaba en honorífico puede ser una forma junta


@_memo
def _honorific_key(form):
    """Clave de un honorífico: «Subaru-kun», «Subaru kun» y «Subarukun» son el mismo; «sempai» es «senpai»."""
    return _fold(form).replace("sempai", "senpai")


@_memo  # el informe lo pide para todo el libro tras cada edición
def _honorific_forms(text):
    """(formas con guion o espacio, palabras que acaban en honorífico) de un párrafo."""
    compounds = tuple(m[0] for m in HONORIFIC.finditer(text) if m[2] == "-"
                      or (m[3].islower() and (m[1][:1].isupper() or m[1].lower() in HONORIFICS)))
    return compounds, tuple(w for w in SOLE_WORD.findall(text) if w.lower().endswith(HONORIFIC_ENDS))


def honorific_fixes(texts):
    """Honoríficos escritos de varias formas en el libro: {forma en minúsculas: (forma elegida, sus veces, veces
    de esta)}, solo de las que no son la elegida: la más usada, o la de guion si la otra no le dobla. Con espacio solo cuentan en minúscula («San Pedro» no es uno). Juntas
    («Subarukun») solo si la separada también sale: «Hassan» no es «Has-san»."""
    forms = collections.Counter()
    for text in texts:
        forms.update(_honorific_forms(text)[0])
    keys = {_honorific_key(f) for f in forms} | {"senpai"}
    for text in texts:
        forms.update(w for w in _honorific_forms(text)[1] if _honorific_key(w) in keys)
    groups = collections.defaultdict(collections.Counter)
    for form, n in forms.items():
        groups[_honorific_key(form)][form] += n
    fixes = {}
    for group in groups.values():
        same = collections.Counter()  # «Senpai» al empezar frase y «senpai» son la misma forma
        for form, n in group.items():
            same[form.lower()] += n
        if len(same) > 1:
            top = same.most_common(1)[0][0]
            # Con guion es lo habitual en las traducciones: gana si la más usada no le dobla («sama» 2, «-sama» 1)
            hyphen = max((low for low in same if "-" in low), key=same.__getitem__, default=None)
            if hyphen and same[top] <= 2 * same[hyphen]:
                top = hyphen
            best = max((f for f in group if f.lower() == top), key=group.__getitem__)
            fixes.update({low: (best, same[top], n) for low, n in same.items() if low != top})
    return fixes


SPELL_DIR = ROOT / "dict"  # Hunspell es_ES de LibreOffice (RLA-ES); en el .exe, junto a los módulos


@functools.lru_cache(maxsize=1)
def _hunspell():
    from spylls.hunspell import Dictionary  # tarda unos 4 s: solo cuando se pide la ortografía
    return Dictionary.from_files(str(SPELL_DIR / "es_ES"))


def spell_words(text):
    """Palabras de un texto, como las cuenta la ortografía."""
    return re.findall(r"[^\W\d_]+", unicodedata.normalize("NFC", text))


def spell_skip(known=()):
    """Lo que la ortografía no revisa: el diccionario de la serie (known) y los honoríficos."""
    return {w.lower() for w in known} | HONORIFICS


def spell_candidate(word, skip, caps=False):
    """¿Se revisa la palabra? Solo en minúscula (con caps, también en mayúscula: con ella suelen ser nombres) y de 3
    letras o más, fuera de skip (spell_skip) y sin onomatopeyas ("aaah")."""
    return ((word[:1].islower() or caps) and len(word) >= 3 and word not in skip
            and not re.search(r"(.)\1\1", word))


def spell_suggestions(word, good=(), limit=4):
    """Sugerencias para una palabra que no está, como en «Ortografía…»: primero la que solo cambia en tildes,
    luego las palabras correctas parecidas de good (las del libro). Las de Hunspell tardaban de 1 a más de 15 s
    por palabra: el clic derecho se quedaba en «Buscando sugerencias…»."""
    spell = _hunspell()
    accents = [v for v in _accents(word) if v != word and spell.lookup(v)]
    near = difflib.get_close_matches(word, [g for g in good if abs(len(g) - len(word)) <= 2], limit, 0.75)
    return list(dict.fromkeys(accents + near))[:limit]


DIALOG_START = ("—", "–", "-", "«", "“", '"', "'", "‘")  # un párrafo de diálogo empieza por raya o comillas


def text_stats(texts):
    """Cifras de unos párrafos: palabras, párrafos, minutos de lectura (230 por minuto, como
    reading_minutes) y el porcentaje de palabras en párrafos de diálogo."""
    texts = [t.strip() for t in texts if t.strip()]
    counts = [word_count(t) for t in texts]
    words = sum(counts)
    dialog = sum(n for t, n in zip(texts, counts) if t.startswith(DIALOG_START))
    return {"words": words, "paragraphs": len(texts), "minutes": max(1, round(words / 230)) if words else 0,
            "dialog": round(100 * dialog / words) if words else 0}


def unknown_words(texts, known=(), caps=False, progress=None):
    """Palabras de texts que no están en el diccionario: [(palabra, veces, [sugerencias])], las más repetidas
    primero. Solo en minúscula y de 3 letras o más: con mayúscula suelen ser nombres. No cuentan known (el
    diccionario de la serie), los honoríficos ni las onomatopeyas ("aaah"). Se sugieren palabras correctas
    del propio libro, primero la que solo cambia en tildes: las de Hunspell tardan ~1 s cada una. caps: también
    las que empiezan en mayúscula (Opciones → Ortografía)."""
    if progress:
        progress(2, 100)
    words = collections.Counter(w for t in texts for w in spell_words(t))
    skip = spell_skip(known)
    spell, good, bad = _hunspell(), [], []
    candidates = [w for w in words if spell_candidate(w, skip, caps)]
    if progress:
        progress(15, 100)
    total_c = max(1, len(candidates))
    step_c = max(1, total_c // 50)
    for i, w in enumerate(candidates, 1):
        (good if spell.lookup(w) else bad).append(w)
        if progress and (i % step_c == 0 or i == total_c):
            progress(15 + i * 50 // total_c, 100)
    folded = {_fold(w): w for w in sorted(good, key=lambda w: words[w])}  # la más usada gana
    found = []
    total_b = max(1, len(bad))
    step_b = max(1, total_b // 35)
    for i, w in enumerate(bad, 1):
        accents = [v for v in _accents(w) if v != w and spell.lookup(v)]
        near = difflib.get_close_matches(w, [g for g in good if abs(len(g) - len(w)) <= 2], 4, 0.75)
        same = [folded[_fold(w)]] if _fold(w) in folded else []
        found.append((w, words[w], list(dict.fromkeys(accents + same + near))[:4]))
        if progress and (i % step_b == 0 or i == total_b):
            progress(65 + i * 35 // total_b, 100)
    if progress:
        progress(100, 100)
    return sorted(found, key=lambda f: (-f[1], f[0]))


def _accents(word):
    """La palabra sin tildes y con una tilde en cada vocal ("dijó" -> "dijo", "tambien" -> "también"): la
    errata más común, y pocas consultas al diccionario. La ñ y la ü se conservan."""
    bare = unicodedata.normalize("NFC", unicodedata.normalize("NFD", word).replace("́", ""))
    marks = {"a": "á", "e": "é", "i": "í", "o": "ó", "u": "ú"}
    return [bare] + [bare[:n] + marks[c] + bare[n + 1:] for n, c in enumerate(bare) if c in marks]


def body_words(book):
    """Cómo escribe el libro cada palabra: (veces en minúscula, veces con mayúscula en mitad de una
    frase), para saber cuáles son nombres propios."""
    text = " ".join(html.unescape(TAGS.sub("", b.html)) for b in book.blocks if b.kind == "p")
    lower = collections.Counter(w for w in re.findall(r"[^\W\d_]+", text) if w.islower())
    proper = collections.Counter(m.group(1).lower() for m in re.finditer(r"(?<=[\w,;] )([^\W\d_]+)", text)
                                 if m.group(1)[:1].isupper())
    return lower, proper


def spanish_case(title, words):
    """Título con las mayúsculas del español: solo la primera palabra (y la que sigue a ":" o a un
    punto, cierre de exclamación o interrogación) y los nombres propios. words: body_words; es nombre
    la palabra que el libro escribe con mayúscula en mitad de frase más veces que en minúscula."""
    lower, proper = words
    all_caps = title.isupper()
    parts = re.split(r"([^\W\d_]+)", title)  # las palabras quedan en las posiciones impares
    capital = True
    for k, part in enumerate(parts):
        if k % 2 == 0:
            if re.search(r"[.:!?]", part):
                capital = True
            continue
        low = part.lower()
        if capital:
            parts[k] = low[:1].upper() + low[1:] if all_caps else part[:1].upper() + part[1:]
        elif proper[low] > lower[low]:
            parts[k] = low[:1].upper() + low[1:] if all_caps else part
        elif all_caps or part[1:] == low[1:]:  # "Al" -> "al"; una sigla ("NPC") en un título normal, no
            parts[k] = low
        capital = False
    return "".join(parts)



def counted(n, one, many=None):
    """«1 capítulo», «3 capítulos»: el número con su palabra (many si el plural no es one + "s")."""
    return f"{n} {one if n == 1 else (many or one + 's')}"



NUMBER_WORDS = ("cero uno dos tres cuatro cinco seis siete ocho nueve diez once doce trece catorce quince dieciséis"
                " diecisiete dieciocho diecinueve veinte veintiuno veintidós veintitrés veinticuatro veinticinco"
                " veintiséis veintisiete veintiocho veintinueve treinta").split()
LABEL_FIX = {"capitulo": "Capítulo", "prologo": "Prólogo", "epilogo": "Epílogo"}  # sin tilde -> con tilde
ROMAN = re.compile(r"(?=[IVXLC])(C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})")


def _roman(text):
    """Valor de un número romano ("XIV" -> 14) o None."""
    m = ROMAN.fullmatch(text.upper())
    if not m or text != text.upper():
        return None
    values = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}
    total = 0
    for a, b in zip(text, text[1:] + " "):
        total += -values[a] if values.get(b, 0) > values[a] else values[a]
    return total


def numbered(title):
    """Numeración uniforme: "Capítulo Uno" / "Capítulo IV" / "Capitulo 3" -> "Capítulo 1" / "Capítulo 4" /
    "Capítulo 3". También pone la tilde que falte en Capítulo, Prólogo y Epílogo."""
    m = re.match(r"(cap[ií]tulo|chapter|parte|part|volumen|libro|pr[oó]logo|ep[ií]logo)\b(\s+)?([^\W_]+)?", title, re.I)
    if not m:
        return title
    word = m.group(1)
    fixed = LABEL_FIX.get(_fold(word), word)
    fixed = fixed if word[:1].isupper() or word.isupper() else fixed.lower()
    if word.isupper() and len(word) > 1:
        fixed = fixed.upper()
    number = m.group(3)
    if number and m.group(2):
        value = NUMBER_WORDS.index(number.lower()) if number.lower() in NUMBER_WORDS else _roman(number)
        if value is not None:
            return f"{fixed} {value}{title[m.end():]}"
    return fixed + title[len(word):]


CJK_CHARS = "⺀-鿿豈-﫿＀-￯"  # chino y japonés (kana, kanji, signos de ancho completo)
CJK = re.compile(f"[{CJK_CHARS}]")


def word_count(text):
    """Palabras de text. El japonés no lleva espacios (un párrafo era una palabra y un capítulo, «1 min»): se lee
    a unas 500 letras por minuto, así que cada 2,2 letras cuentan como una de las 230 palabras por minuto."""
    letters = len(CJK.findall(text))
    if not letters:
        return len(text.split())
    return len(CJK.sub(" ", text).split()) + round(letters / 2.2)


def reading_minutes(blocks):
    """Minutos de lectura de unos bloques, a 230 palabras por minuto."""
    words = sum(word_count(_plain(b)) for b in blocks if b.kind in ("p", "heading"))
    return max(1, round(words / 230)) if words else 0


