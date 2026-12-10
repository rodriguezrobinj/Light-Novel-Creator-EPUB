"""Avisos de calidad del libro, su ubicación y las cachés del informe."""

import collections
import csv
import html
import os
import re
from dataclasses import dataclass, replace

from lnc.util import registro

from .language import CJK, _honorific_forms, _honorific_key, counted, glossary_fixes, honorific_fixes, numbered
from .markup import ICON, NOTE, TAGS, _inline, _letters, _line, _plain, _unhtml, _words_around, shown_text
from .sections import END_PUNCT, PART_TITLE, TOC_SKIPPED
from .typography import (
    ENGLISH,
    LABEL,
    MOJIBAKE,
    QUOTE_LEAD,
    TYPOS,
    UNPAIRED_STYLE,
    _beside_icons,
    _echo,
    _facts,
    _fix_title_case,
    _typos,
    _unpaired,
)


LEVELS = ("Grave", "Revisar", "Menor")  # gravedad de un aviso del informe de calidad, de más a menos


@dataclass
class Issue:
    """Un aviso del informe de calidad, con lo que hace falta para entenderlo y arreglarlo."""
    kind: str                # tipo de aviso ("lower", "number"…): "Arreglar todos" junta los del mismo tipo
    block: int | None        # índice del bloque, o None si es texto que no llegó al libro
    page: int
    level: str               # uno de LEVELS
    title: str               # qué pasa, en una línea
    problem: str             # por qué es sospechoso
    solution: str            # qué hacer
    before: str = ""         # vista previa del texto ahora
    after: str = ""          # y con el arreglo ("" si el arreglo quita el párrafo)
    edit: tuple | None = None  # arreglo automático: (inicio, fin, texto) para edit_section
    text: str = ""           # texto que buscar en las vistas previas
    span: tuple | None = None  # (inicio, fin) del problema en el párrafo como lo muestra el editor (_issue_span)


def _cut(text, n=160, tail=False):
    """El principio (o el final) de un texto largo, para la vista previa."""
    if len(text) <= n:
        return text
    return "…" + text[-n:].lstrip() if tail else text[:n].rstrip() + "…"


def _around(text, start, end, n=70):
    """El texto alrededor de start..end, para la vista previa."""
    a, b = max(0, start - n), min(len(text), end + n)
    return ("…" if a else "") + text[a:b] + ("…" if b < len(text) else "")


def _remojibake(text):
    """Deshace "canciÃ³n" -> "canción", o None si no se puede sin perder nada."""
    try:
        return text.encode("cp1252").decode("utf-8")
    except UnicodeError:
        return None



# Raya de diálogo que abre frase a media línea, tras un fin de frase: otro párrafo que el PDF unió.
# Las mismas rayas que DIALOGUE_OPEN de pdf_profile, «─» (U+2500) incluida
DIALOGUE_INSIDE = re.compile(r"([.!?…][»”\"’)]*)\s+([—―–─])\s?(?=[¡¿A-ZÁÉÍÓÚÑ])")
# Lo mismo en la línea del editor, con etiquetas en medio: el corte va tras el signo y sus cierres
DIALOGUE_INSIDE_LINE = re.compile(
    r"[.!?…][»”\"’)]*(?:</[a-z]+>)*()\s+(?=(?:<[a-z][^>]*>)*[—―–─]\s?(?:<[a-z][^>]*>)*[¡¿A-ZÁÉÍÓÚÑ])")


def _merged_dialogue(text):
    """Cortes de DIALOGUE_INSIDE e índices de los que abren otro párrafo: solo la primera raya de un párrafo de
    narración. Tras otra raya o en un diálogo entre comillas, «¿eh? —Mitsuha miró…» es el narrador, correcto y
    sin forma de distinguirlo de otro hablante (Mitsuha 1: cientos de avisos falsos)."""
    found = list(DIALOGUE_INSIDE.finditer(text))
    if text[:1] in "—―–─“«\"" or not found or re.search("[—―–─]", text[:found[0].start(2)]):
        return found, []
    return found, [0]


def _split_merged(line, total, valid):
    """La línea del editor partida en los cortes válidos, o None si las etiquetas no casan o quedarían abiertas."""
    cuts = list(DIALOGUE_INSIDE_LINE.finditer(line))
    if len(cuts) != total:
        return None
    parts, start = [], 0
    for n in valid:
        parts.append(line[start:cuts[n].start(1)])
        start = cuts[n].end()
    parts.append(line[start:])
    for part in parts:
        opened = collections.Counter(re.findall(r"<([a-z]+)\b[^>]*(?<!/)>", part))
        if opened != collections.Counter(re.findall(r"</([a-z]+)>", part)):
            return None
    return "\n\n".join(parts)


# Cada tipo de aviso de quality_report con su título corto y su gravedad: Opciones → Informe de calidad deja
# apagarlos o cambiarles la gravedad
QUALITY_KINDS = [
    ("skipped", "Texto no incluido", "Grave"), ("broken", "Caracteres rotos", "Grave"),
    ("gap", "Falta un capítulo", "Grave"), ("lower", "Párrafo partido", "Revisar"),
    ("long", "Párrafo muy largo", "Revisar"), ("number", "Número suelto", "Revisar"),
    ("repeated", "Línea repetida", "Revisar"), ("duplicate", "Párrafo duplicado", "Revisar"),
    ("english", "Texto sin traducir", "Revisar"), ("unpaired", "Signo sin pareja", "Revisar"),
    ("short", "Capítulo muy corto", "Revisar"), ("link", "Enlace o red social", "Menor"),
    ("echo", "Palabra repetida cerca", "Menor"), ("icon", "Icono sin reconocer", "Menor"),
    ("honorific", "Honorífico escrito de varias formas", "Menor"), ("glossary", "Nombre distinto al glosario", "Menor"),
    ("capital", "Minúscula tras un punto", "Menor"), ("end", "Falta el punto final", "Menor"),
    ("name-variant", "Nombre escrito de dos formas", "Menor"), ("broken-link", "Enlace interno roto", "Revisar"),
    ("title_case", "Mayúsculas de título al estilo inglés", "Menor"), ("merged", "Posible párrafo unido", "Revisar"),
] +[(kind, title, "Menor") for kind, title, _, _, _ in TYPOS]



REPORT_MEMOS = (_unhtml, _letters, _honorific_key, _honorific_forms, _facts, _typos, _unpaired, _echo)


def report_memos():
    """Lo que quality_report recuerda de cada párrafo. El primer informe de un libro se hace en el proceso de
    trabajo: la ventana recibe esto con él, y su primera edición no lo recalcula entero (2–3 s parada)."""
    return {f.__name__: f.cache for f in REPORT_MEMOS}


def seed_report_memos(memos):
    """Añade a la ventana lo que el proceso de trabajo recordó (report_memos)."""
    for f in REPORT_MEMOS:
        f.cache.update(memos.get(f.__name__, {}))



def _issue_span(issue, blocks):
    """(inicio, fin) del problema del aviso en el texto del párrafo como lo muestra el editor (sin etiquetas, con
    «[Nota: …]»): el editor lo subraya ahí, como Word, y no el párrafo entero. None si no se sabe."""
    b = blocks[issue.block]
    shown = shown_text(b, issue.block)
    if issue.kind == "icon":
        return shown.find("￼"), shown.find("￼") + 1
    text, lead = shown.strip(), len(shown) - len(shown.lstrip())
    edit = issue.edit
    if edit and edit[2] and edit[:2] == (issue.block, issue.block + 1):  # arreglo de este párrafo: lo que cambia
        after = TAGS.sub("", edit[2])
        if b.kind == "heading" and after.startswith("# "):
            after = after[2:]
        start = len(os.path.commonprefix([shown, after]))
        tail = len(os.path.commonprefix([shown[start:][::-1], after[start:][::-1]]))
        return _words_around(shown, start, max(start, len(shown) - tail))
    if b.kind != "p" or text != _plain(b).strip():  # con notas, las posiciones de _plain no valen aquí
        return (lead, lead + len(text)) if text else None
    if issue.kind == "capital":
        start, end = _facts(text)[4]
        return _words_around(shown, lead + start, lead + end)
    if issue.kind == "broken":
        m = MOJIBAKE.search(text) or re.search("�", text)
        return _words_around(shown, lead + m.start(), lead + m.end()) if m else None
    if issue.kind == "unpaired" and _unpaired(text):
        pos = _unpaired(text)[0]
        return lead + pos, lead + pos + 1
    if issue.kind == "echo" and _echo(text):
        return tuple(lead + p for p in _echo(text))
    if issue.kind == "lower":
        return lead, lead + len(text.split()[0])
    if issue.kind == "end":
        return lead + len(text) - len(text.split()[-1]), lead + len(text)
    return lead, lead + len(text)


@registro.timed
def quality_report(book, echoes=False, glossary=(), lang="es", titles=None):
    """Lo sospechoso del libro, para revisarlo: [Issue], por página. Cada aviso dice el problema, la
    solución y, si se puede arreglar solo, el cambio para edit_section y su vista previa. Con echoes, también
    las palabras repetidas cerca (muchos avisos de estilo); glossary, los nombres de la serie como deben ir.
    lang: idioma del libro; las erratas, calcos y ecos son del español, y «sin traducir» busca inglés.
    titles: los títulos de capítulo de la lista de la ventana, a los que llegan los enlaces «lnc:cap:»."""
    spanish, in_english = lang.lower().startswith("es"), lang.lower().startswith("en")
    blocks = book.blocks
    unpaired_signs = {}  # bloque -> signo de su aviso «Signo sin pareja»
    report = [Issue("skipped", None, page, "Grave", f"Texto no incluido ({letters} letras)",
                    f"La página {page} tiene texto que no entró en el libro: {why}.",
                    "Mira la página en la vista previa del PDF. Si era texto de la novela, cópialo en su "
                    "capítulo con «Editar texto…» (tecla E). Si era un índice o créditos, ignora el aviso.")
              for page, letters, why in book.skipped
              if letters >= 20 and not (why == TOC_SKIPPED and book.toc)]  # índice leído: lo compara la ventana
    # Los recuadros («HP: 10/10») se repiten por la historia: no son encabezados del PDF
    lines = collections.Counter(_plain(b).strip() for b in blocks if b.kind == "p" and b.align != "frame")
    heads = [k for k, b in enumerate(blocks) if b.kind == "heading"] + [len(blocks)]
    drop = (lambda k: (k, k + 1, ""))
    honorifics = honorific_fixes([_plain(b) for b in blocks if b.kind == "p"])
    honorific = re.compile(r"(?<![\w-])(" + "|".join(sorted(map(re.escape, honorifics), key=len, reverse=True))
                           + r")(?![\w-])", re.I) if honorifics else None
    named = glossary_fixes(book, glossary) if glossary else {}
    names = re.compile(r"(?<![\w-])(" + "|".join(sorted(map(re.escape, named), key=len, reverse=True))
                       + r")(?![\w-])") if named else None
    prev_text = None
    for k, b in enumerate(blocks):
        if b.kind != "p":
            prev_text = None if b.kind == "heading" else prev_text
            continue
        text = _plain(b).strip()
        number, link, broken, english, capital, letter_end = _facts(text)
        english = english and not in_english
        japanese = bool(CJK.search(text))  # aún sin traducir: las reglas del español no le valen
        # un EPUB no tiene números de página ni encabezados: «１» es el número de sección (Re Zero 1, Kadokawa)
        number = number and not book.origin
        if text[:1].islower() and not re.match(r"(https?:|www\.)", text):  # una dirección web no es una frase
            # El párrafo anterior, saltando ilustraciones y separadores (la página se cortó con una imagen)
            j = next((j for j in range(k - 1, -1, -1) if blocks[j].kind in ("p", "heading")), None)
            head = _plain(blocks[j]).strip() if j is not None and blocks[j].kind == "p" else ""
            before = _cut(head, tail=True) + " ¶\n" + _cut(text) if head else _cut(text)
            problem = ("Empieza en minúscula: suele ser el final de la frase del párrafo anterior, cortada por "
                       "un cambio de página o una ilustración.")
            if head and not head.endswith(END_PUNCT):
                between = [_line(blocks[i], i) for i in range(j + 1, k)]  # se quedan tras el párrafo unido
                # el segundo pierde su <center>/<marco>: si no, quedaría escrito en medio del párrafo
                tail = _line(replace(b, align=""), k).lstrip()
                edit = (j, k + 1, "\n\n".join([_line(blocks[j], j).rstrip() + " " + tail] + between))
                report.append(Issue("lower", k, b.page, "Revisar", "Párrafo partido", problem,
                                    "Unirlo al párrafo anterior.", before,
                                    _cut(head, tail=True) + " " + _cut(text), edit, text))
            else:  # Maryoku 9: el anterior ya acaba la frase; unirlos a ciegas mezclaría texto desordenado
                report.append(Issue("lower", k, b.page, "Revisar", "Párrafo partido", problem + (
                                    " Pero el párrafo anterior ya termina la frase: puede faltar texto o estar "
                                    "desordenado." if head else " Pero va justo tras un título."),
                                    "Compáralo con la página del PDF y corrígelo con «Editar texto…» (tecla E): "
                                    "busca de dónde viene el principio de la frase.", before, text=text))
        if len(text) > 3000:
            report.append(Issue("long", k, b.page, "Revisar", f"Párrafo muy largo ({len(text)} caracteres)",
                                "Un párrafo tan largo suele ser varios unidos: el PDF no marcaba bien dónde "
                                "empieza cada uno.",
                                "Ábrelo con «Editar texto…» (tecla E) y deja una línea en blanco donde empiece "
                                "cada párrafo.", _cut(text, 400), text=text))
        found, valid = _merged_dialogue(text) if spanish and not (b.align or b.opening) else ([], [])
        if valid:
            first = found[valid[0]]
            split = _split_merged(_line(b, k), len(found), valid)
            report.append(Issue("merged", k, b.page, "Revisar", "Posible párrafo unido",
                                "Una raya de diálogo abre frase tras la narración: en español cada intervención "
                                "va en su propio párrafo, y en el PDF a menudo lo era.",
                                "Separarlo en dos párrafos." if split else
                                "Compáralo con la página del PDF y sepáralo con «Editar texto…» (tecla E).",
                                _cut(text[:first.end()], tail=True) + _cut(text[first.end():]),
                                _cut(text[:first.end(1)], tail=True) + " ¶\n" + _cut(text[first.start(2):])
                                if split else "", (k, k + 1, split) if split else None, text))
        if number:
            report.append(Issue("number", k, b.page, "Revisar", "Número suelto",
                                "Un párrafo que solo es un número suele ser el número de página del PDF.",
                                "Quitarlo.", text, "", drop(k), text))
        elif (len(text) < 60 and lines[text] >= 3 and text[:1].isalnum() and not text.endswith(END_PUNCT)
              and not book.origin):
            # "Einherjar Project" sí; un diálogo repetido ("¿Eh?", "Ya veo.") empieza con signo o acaba en punto
            report.append(Issue("repeated", k, b.page, "Revisar", f"Línea repetida {lines[text]} veces",
                                "Una línea corta que se repite por todo el libro suele ser el encabezado o el "
                                "pie de página del PDF.", "Quitarla (con «Arreglar todos» se quitan todas).",
                                text, "", drop(k), text))
        elif text == prev_text and len(text) >= 20:
            report.append(Issue("duplicate", k, b.page, "Revisar", "Párrafo duplicado",
                                "Es igual que el párrafo anterior: el PDF lo repetía o se pegó dos veces.",
                                "Quitar la copia.", _cut(text), "", drop(k), text))
        if link:
            short = len(text) < 200  # un aviso del grupo; uno largo puede ser texto de la novela con un nombre
            report.append(Issue("link", k, b.page, "Menor", "Enlace o red social",
                                "Enlaces y redes del grupo de traducción: en un lector no se pueden abrir.",
                                "Quitarlo." if short else "Quita el enlace con «Editar texto…» (tecla E).",
                                _cut(text), "", drop(k) if short else None, text))
        if broken:
            m = MOJIBAKE.search(text) or re.search("�", text)
            fixed = _remojibake(_line(b, k)) if MOJIBAKE.search(text) else None
            report.append(Issue("broken", k, b.page, "Grave", "Caracteres rotos",
                                "Hay letras que el PDF guardó mal (tildes o eñes cambiadas por símbolos).",
                                "Corregirlas." if fixed else "Corrígelas con «Editar texto…» (tecla E) o con "
                                "«Reemplazos…» si se repiten en todo el libro.",
                                _around(text, m.start(), m.end()),
                                _around(_remojibake(text) or "", m.start(), m.end()) if fixed else "",
                                (k, k + 1, fixed) if fixed else None, text))
        if english:
            report.append(Issue("english", k, b.page, "Revisar", "Texto sin traducir",
                                "El párrafo parece estar en inglés: el traductor se lo saltó o es una nota del "
                                "grupo.", "Tradúcelo o quítalo con «Editar texto…» (tecla E).", _cut(text),
                                text=text))
        nxt = _plain(blocks[k + 1]).strip() if k + 1 < len(blocks) and blocks[k + 1].kind == "p" else ""
        unpaired = _unpaired(text) if not link else None
        if unpaired:
            sign, open_ = unpaired[1:]
            twin = _unpaired(nxt if open_ else prev_text or "")
            # Cita o diálogo de varios párrafos: los siguientes empiezan con comillas y solo el último cierra
            # (Maryoku, Kage); o el PDF partió el párrafo y el signo que falta está en el de al lado
            if sign != "(" and QUOTE_LEAD.match(nxt if open_ else text) or twin and twin[1:] == (sign, not open_):
                unpaired = None
        if unpaired:
            pos = unpaired[0]
            unpaired_signs[k] = unpaired[1]
            report.append(Issue("unpaired", k, b.page, "Revisar", "Signo sin pareja",
                                "Se abren comillas o un paréntesis que no se cierran, o se cierran sin abrirse: "
                                "falta un signo o sobra.",
                                "Compáralo con el PDF y corrígelo con «Editar texto…» (tecla E).",
                                _around(text, pos, pos + 1), text=text))
        echo = _echo(text) if echoes and spanish else None
        if echo:
            report.append(Issue("echo", k, b.page, "Menor", "Palabra repetida cerca",
                                f"«{text[echo[0]:echo[1]]}» sale dos veces en pocas palabras: suena repetido.",
                                "Cambia una por un sinónimo o reescribe la frase con «Editar texto…» (tecla E).",
                                _around(text, *echo), text=text))
        line = _line(b, k)
        if ICON.search(line):
            report.append(Issue("icon", k, b.page, "Menor", "Icono sin reconocer",
                                "El PDF dibuja aquí un símbolo como imagen y no se parece a ningún carácter conocido: "
                                "va en el libro como una imagen pequeña dentro del texto.",
                                "Si es un símbolo de texto (♡, ★, ♪…), bórralo y escribe el carácter con «Editar "
                                "texto…» (tecla E), en «Insertar › Símbolos». Si se ve bien, ignora el aviso.",
                                _cut(_unhtml(ICON.sub("[icono]", b.html)).strip()), text=text))
        for t, fixed in _typos(line) if spanish and not link and not japanese else ():
            kind, title, _, why, solution = TYPOS[t]
            before, after = TAGS.sub("", line), TAGS.sub("", fixed)
            n = len(os.path.commonprefix([before, after]))
            report.append(Issue(kind, k, b.page, "Menor", title, why, solution,
                                _around(before, n, n), _around(after, n, n + len(after) - len(before)),
                                (k, k + 1, fixed), text))
        bare = ICON.sub("￼", line)  # honoríficos y nombres, no en las letras del PNG de un icono
        m = honorific.search(bare) if honorific else None
        if m:
            fixed = _beside_icons(lambda s: honorific.sub(lambda h: (str.upper if h[0][:1].isupper() else str.lower)(
                honorifics[h[0].lower()][0][:1]) + honorifics[h[0].lower()][0][1:], s), line)
            best, n_best, n_here = honorifics[m[0].lower()]
            before, after = TAGS.sub("", line), TAGS.sub("", fixed)
            n = len(os.path.commonprefix([before, after]))
            report.append(Issue("honorific", k, b.page, "Menor", "Honorífico escrito de varias formas",
                                f"El libro escribe «{best}» {counted(n_best, 'vez', 'veces')} y «{m[0]}» "
                                f"{counted(n_here, 'vez', 'veces')}: mejor una sola forma.",
                                f"Unificarlo en «{best}».", _around(before, n, n),
                                _around(after, n, n + len(after) - len(before)), (k, k + 1, fixed), text))
        m = names.search(bare) if names else None
        if m:
            fixed = _beside_icons(lambda s: names.sub(lambda h: named[h[0]], s), line)
            before, after = TAGS.sub("", line), TAGS.sub("", fixed)
            n = len(os.path.commonprefix([before, after]))
            report.append(Issue("glossary", k, b.page, "Menor", "Nombre distinto al glosario",
                                f"El glosario de la serie escribe «{named[m[0]]}»; aquí sale «{m[0]}».",
                                f"Cambiarlo por «{named[m[0]]}». Si las dos formas valen, añade esta al glosario.",
                                _around(before, n, n), _around(after, n, n + len(after) - len(before)),
                                (k, k + 1, fixed), text))
        # La nota al pie va dentro del párrafo: su punto final no corta la frase (Psychology of Harem 2)
        flow = _unhtml(NOTE.sub(" ", b.html)).strip() if capital and NOTE.search(b.html) else text
        capital = _facts(flow)[4] if flow is not text else capital
        if capital and not link:
            report.append(Issue("capital", k, b.page, "Menor", "Minúscula tras un punto",
                                "Tras un punto la frase nueva empieza en mayúscula. Si la frase sigue, el punto "
                                "sobra: suele quedar de un salto de línea del PDF.",
                                "Compáralo con el PDF y corrígelo con «Editar texto…» (tecla E): quita el punto o "
                                "pon la mayúscula.", _around(flow, *capital), text=text))
        if (len(text) >= 40 and letter_end and nxt[:1].isupper() and not link
                and not LABEL.match(text.strip()) and not LABEL.match(nxt)):
            report.append(Issue("end", k, b.page, "Menor", "Falta el punto final",
                                "El párrafo acaba sin punto y el siguiente empieza en mayúscula: falta el punto, "
                                "o el párrafo está partido y el siguiente sigue la frase.",
                                "Compáralo con el PDF y corrígelo con «Editar texto…» (tecla E): pon el punto o "
                                "une los dos párrafos.", _cut(text, tail=True) + " ¶\n" + _cut(nxt), text=text))
        prev_text = text
    # Un signo sin pareja en todo el libro es el estilo del grupo (Maryoku no cierra las “ del diálogo), no una
    # errata: decenas de avisos que nadie va a revisar uno a uno
    many = {s for s, n in collections.Counter(unpaired_signs.values()).items() if n > UNPAIRED_STYLE}
    report = [i for i in report if not (i.kind == "unpaired" and unpaired_signs[i.block] in many)]
    last = None
    for k, end in zip(heads, heads[1:]):
        title = _plain(blocks[k]).strip()
        if spanish:
            line = _line(blocks[k], k)
            fixed = _fix_title_case(line, blocks[k].opening)
            if fixed:
                prefix = blocks[k].opening or ("# " if fixed.startswith("# ") else "")
                after_plain = _unhtml(_inline(fixed[len(prefix):])).strip()
                report.append(Issue(
                    "title_case", k, blocks[k].page, "Menor", "Mayúsculas de título al estilo inglés",
                    "En español solo va en mayúscula la primera palabra del título y los nombres propios, no todas "
                    "las palabras.",
                    "«Arreglar» pone en minúscula solo artículos, preposiciones y conjunciones; el resto (por si hay "
                    "nombres propios) revísalo con «Editar texto…» (tecla E).",
                    _cut(title), _cut(after_plain), (k, k + 1, fixed), title))
        if k not in book.candidates:
            continue
        nxt = next((j for j in heads if j > k and j in book.candidates), len(blocks))
        letters = sum(_letters(_plain(b)) for b in blocks[k + 1:nxt] if b.kind == "p")
        if letters < 300 and not PART_TITLE.match(title):
            report.append(Issue("short", k, blocks[k].page, "Revisar", f"Capítulo muy corto ({counted(letters, 'letra')})",
                                f"«{title}» casi no tiene texto: puede ser un título mal detectado (una cita, "
                                "un cartel) o un capítulo cuyo texto quedó en otro.",
                                "Si no es un capítulo, cámbialo a Subtítulo (tecla S) o quítalo (tecla Q) en la "
                                "lista.", _cut(title + "\n" + " ".join(_plain(b) for b in blocks[k + 1:nxt]
                                                                      if b.kind == "p")), text=title))
        m = re.match(r"Cap[ií]tulo (\d+)\b", numbered(title), re.I)
        if m:
            n = int(m[1])
            if last is not None and n > last + 1:  # menor o igual: otra parte que vuelve a empezar
                missing = str(last + 1) if n == last + 2 else f"{last + 1} a {n - 1}"
                report.append(Issue("gap", k, blocks[k].page, "Grave", f"Falta el capítulo {missing}",
                                    f"Tras el capítulo {last} viene «{title}».",
                                    "Busca su título en el PDF (Ctrl+F) y márcalo como Capítulo (tecla C). Si "
                                    "el PDF tampoco lo tiene, ignora el aviso.", title, text=title))
            last = n
    if spanish:
        report += _name_variants(blocks)
    report += broken_links(book, titles)
    for issue in report:
        if issue.block is not None:
            issue.span = _issue_span(issue, blocks)
    return sorted(report, key=lambda r: (r.page, r.block if r.block is not None else -1))


# Un nombre propio a mitad de frase: mayúscula tras una minúscula o una coma (al principio de la frase, cualquier
# palabra la lleva)
MID_NAME = re.compile(r"(?<=[a-záéíóúñ,;] )([A-ZÁÉÍÓÚÑ][a-záéíóúñ]{3,})\b")


def _one_apart(rare, common):
    """¿Una letra de diferencia, ni la primera ni las dos últimas? «Rimiru»/«Rimuru» sí; «Zeta»/«Beta» (otro
    personaje), «Tino»/«Tina» o «Mágicas»/«Mágicos» (otro género) y «Rey»/«Reyes» (el plural) no."""
    if abs(len(rare) - len(common)) > 1 or rare[0] != common[0] or rare[-2:] != common[-2:]:
        return False
    if len(rare) == len(common):
        return sum(a != b for a, b in zip(rare, common)) == 1
    short, long = sorted((rare, common), key=len)
    return any(long[:i] + long[i + 1:] == short for i in range(1, len(long) - 2))


def _name_variants(blocks):
    """Nombre escrito de dos formas: un nombre propio que sale poco (3 veces o menos) a una letra de otro mucho
    más usado (8 veces más) es casi siempre una errata del traductor («Nagsuki» entre muchos «Natsuki», Re Zero 1).
    Una palabra inglesa no («Good» y «Gold», Mitsuha 6), ni una forma que sale a menudo («Tiro» 18 veces junto a
    «Tino», Nageki 1: otro nombre). El arreglo pone la forma más usada."""
    counts, where = collections.Counter(), collections.defaultdict(list)
    for k, b in enumerate(blocks):
        if b.kind == "p":
            for name in MID_NAME.findall(_plain(b)):
                counts[name] += 1
                if k not in where[name]:
                    where[name].append(k)
    common = [name for name, n in counts.items() if n >= 8]
    found = []
    for rare, n in counts.items():
        if n > 3 or rare.lower() in ENGLISH:
            continue
        best = max((c for c in common if c != rare and counts[c] >= 8 * n and _one_apart(rare, c)),
                   key=counts.get, default=None)
        if not best:
            continue
        word = re.compile(rf"(?<![\w]){re.escape(rare)}(?![\w])")
        for k in where[rare]:
            line, plain = _line(blocks[k], k), _plain(blocks[k])
            fixed = word.sub(best, line)
            before = _around(plain, *next(word.finditer(plain)).span())
            found.append(Issue("name-variant", k, blocks[k].page, "Menor", "Nombre escrito de dos formas",
                               f"«{rare}» sale {counted(n, 'vez', 'veces')} y «{best}», {counts[best]}: puede ser el "
                               "mismo nombre mal escrito.",
                               "Si es el mismo personaje, arréglalo; si son dos distintos, ignora el aviso.",
                               before, word.sub(best, before), (k, k + 1, fixed) if fixed != line else None, text=rare))
    return found


# Con comillas dobles o simples, e id o xml:id (válidos en XHTML): con solo «id="…"» salían enlaces rotos falsos
_HREF = re.compile(r"""<a\b[^>]*?\bhref\s*=\s*(?:"([^"]*)"|'([^']*)')""", re.I)
_ID = re.compile(r"""(?<![\w:-])(?:xml:)?id\s*=\s*(?:"([^"]+)"|'([^']+)')""")


def _values(pattern, text):
    """Los valores de los atributos de pattern (_HREF o _ID) en text, con las comillas que lleven."""
    return [double or single for double, single in pattern.findall(text)]
_APP_ANCHOR = re.compile(r"titulo|lnc-.*")  # anclas que write_epub pone siempre (título del capítulo, notas)


def _origin_ids(origin):
    """{archivo: sus id} de los textos del EPUB de entrada: una nota en otro archivo («notas.xhtml#n1») no es un
    bloque del libro, pero existe."""
    import zipfile
    try:
        with zipfile.ZipFile(origin) as z:
            return {name: set(_values(_ID, z.read(name).decode("utf-8", "replace"))) for name in z.namelist()
                    if name.lower().endswith((".xhtml", ".html", ".htm"))}
    except (OSError, zipfile.BadZipFile):
        return {}


def broken_links(book, titles=None):
    """Enlaces internos que no llegan: «lnc:cap:Título» de un capítulo que ya no se llama así (renombrado o unido)
    y «#id» que no está en su archivo del EPUB. En el EPUB salían a «#» o a ninguna parte."""
    import bisect
    import posixpath
    from urllib.parse import unquote
    blocks = book.blocks
    hrefs = [(k, h) for k, b in enumerate(blocks) if "href" in b.html for h in _values(_HREF, b.html)]
    if not hrefs:
        return []
    names = set(titles) if titles is not None else {_plain(blocks[k]).strip() for k in book.candidates
                                                     if k < len(blocks)}
    # El archivo del EPUB de cada bloque: el suyo en un EPUB de entrada; con un PDF, uno por capítulo
    heads = sorted(book.candidates)
    file_of = ((lambda k: blocks[k].src[0] if blocks[k].src else "") if book.origin
               else (lambda k: bisect.bisect_right(heads, k)))
    ids = collections.defaultdict(set)
    for k, b in enumerate(blocks):
        ids[file_of(k)].update(_values(_ID, b.html + b.opening))
    files = _origin_ids(book.origin) if book.origin and any("#" in h for _, h in hrefs) else {}
    for name, found_ids in files.items():
        ids[name] |= found_ids
    found = []
    for k, href in hrefs:
        href = html.unescape(href)
        if href.startswith("lnc:cap:"):
            target = unquote(href[8:])
            if target in names:
                continue
            what, shown = f"el capítulo «{target}», que ya no hay con ese título", f"lnc:cap:{target}"
        elif "#" in href and not re.match(r"[a-z][\w+.-]*:", href, re.I):  # http:, mailto:… no son del libro
            path, _, anchor = href.partition("#")
            anchor = unquote(anchor)
            if not anchor or _APP_ANCHOR.fullmatch(anchor):
                continue
            if path:  # otro archivo: solo se sabe en un EPUB de entrada (con un PDF, los nombres los pone write_epub)
                if not book.origin or not blocks[k].src:
                    continue
                where = posixpath.normpath(posixpath.join(posixpath.dirname(blocks[k].src[0]), unquote(path)))
                if where not in files:
                    continue  # imagen, archivo sin leer…: lo mira check_epub
            else:
                where = file_of(k)
            sub = re.fullmatch(r"t(\d+)", anchor)  # subtítulo: write_epub le pone t y el número de su bloque
            if anchor in ids[where] or (sub and int(sub[1]) < len(blocks) and blocks[int(sub[1])].kind == "heading"
                                        and file_of(int(sub[1])) == where):
                continue
            what, shown = f"«#{anchor}», que no está en {'ese archivo' if path else 'su capítulo'}", f"#{anchor}"
        else:
            continue
        plain = _plain(blocks[k])
        found.append(Issue("broken-link", k, blocks[k].page, "Revisar", "Enlace interno roto",
                           f"El enlace va a {what}: en el EPUB no lleva a ninguna parte. Pasa al renombrar o unir "
                           "capítulos, o al borrar el párrafo de destino.",
                           "Ábrelo con «Editar texto…» (tecla E), elige el enlace y, en Insertar → Enlace, ponle "
                           "otro capítulo de la lista o quítalo.", _cut(plain), text=shown))
    return found


SCORE_WEIGHTS = {"Grave": 10, "Revisar": 3, "Menor": 1}


def quality_score(report, words):
    """Nota del libro de 0 a 100: cada aviso resta según su gravedad, por cada 10 000 palabras, para que un libro
    largo y uno corto se comparen igual."""
    if not words:
        return 100
    penalty = sum(SCORE_WEIGHTS.get(i.level, 0) for i in report) * 10000 / words
    return max(0, min(100, round(100 - penalty)))


def export_report(report, path, title, score):
    """Guarda el informe para otra persona: .csv (para Excel en español: «;» y UTF-8 con BOM) o una página .html
    que se lee sin la app."""
    rows = [(i.level, str(i.page), i.title, i.problem, i.solution, i.before) for i in report]
    head = ("Gravedad", "Página", "Aviso", "Problema", "Solución", "Texto")
    if str(path).lower().endswith(".csv"):
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            csv.writer(f, delimiter=";").writerows([head, *rows])
        return
    counts = collections.Counter(i.level for i in report)
    summary = " · ".join(f"{counts[level]} {level.lower()}" for level in LEVELS if counts[level]) or "Sin avisos"
    color = {"Grave": "#c62828", "Revisar": "#b26a00", "Menor": "#1f5fb4"}
    cells = "\n".join(f'<tr><td class="lvl" style="color:{color.get(level, "#333")}">{html.escape(level)}</td>'
                      + "".join(f"<td>{html.escape(c)}</td>" for c in rest) + "</tr>" for level, *rest in rows)
    page = f"""<!doctype html>
<html lang="es"><head><meta charset="utf-8"><title>Informe de calidad · {html.escape(title)}</title>
<style>
body {{ font: 15px/1.45 "Segoe UI", sans-serif; margin: 24px; color: #222; background: #fff; }}
h1 {{ font-size: 22px; margin: 0 0 4px; }} .muted {{ color: #666; margin: 0 0 16px; }}
.score {{ font-size: 18px; font-weight: 600; }}
table {{ border-collapse: collapse; width: 100%; }} th, td {{ border-bottom: 1px solid #ddd; padding: 6px 8px;
text-align: left; vertical-align: top; }} th {{ background: #f3f3f3; }} .lvl {{ font-weight: 600; white-space: nowrap; }}
</style></head><body>
<h1>Informe de calidad · {html.escape(title)}</h1>
<p class="muted"><span class="score">Nota {score}/100</span> · {html.escape(summary)}</p>
<table><tr>{"".join(f"<th>{h}</th>" for h in head)}</tr>
{cells}
</table></body></html>
"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(page)


