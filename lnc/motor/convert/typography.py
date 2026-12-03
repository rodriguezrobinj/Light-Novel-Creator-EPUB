"""Reglas tipográficas y correcciones de texto compartidas por la edición y la exportación."""

import functools
import html
import re

from .language import LABEL_FIX, SOFT_HYPHEN
from .markup import ICON_TAG, _inline, _line
from .memo import _memo
from .sections import LINKS


QUOTE_OPENERS = set("  ([¿¡—–«“‘")  # tras estos caracteres, una comilla abre
QUOTE_CLOSE_NEXT = set(" ,.;:!?)»”")      # antes de estos, una comilla cierra aunque siga a un espacio
DASH_CLOSE_NEXT = set(",.;:!?)»”…")       # tras una raya de cierre puede venir puntuación


def _dashes(chunks):
    """Guiones que hacen de raya, al estilo RAE: el que abre el párrafo es la raya de diálogo
    ("- Hola" -> "—Hola") y los demás abren o cierran un inciso ("-dijo-." -> "—dijo—."): la raya de
    apertura va pegada a lo que sigue y la de cierre a lo que precede. Un guion entre letras o cifras
    (Greg-sama, 1-2) no se toca. Las letras quitadas quedan como "" en chunks."""
    chars = [(c, j, i) for j, chunk in enumerate(chunks) for i, c in enumerate(chunk)]
    first = next((n for n, (c, _, _) in enumerate(chars) if not c.isspace()), None)
    opened = False

    def put(n, s):
        if n < len(chars):  # tras un guion al final del párrafo, el espacio siguiente es imaginario
            chunks[chars[n][1]][chars[n][2]] = s

    for n, (c, _, _) in enumerate(chars):
        if c not in "-–—":
            continue
        prev = chars[n - 1][0] if n else " "
        nxt = chars[n + 1][0] if n + 1 < len(chars) else " "
        if n == first:
            put(n, "—")
            if nxt == " ":
                put(n + 1, "")
            continue
        before, after = prev.isspace(), nxt.isspace() or nxt in DASH_CLOSE_NEXT
        if before == after:  # entre espacios decide el inciso abierto; entre letras, palabra compuesta
            if not before:
                continue
            opening = not opened
        elif before:
            if nxt.isdigit():  # número negativo
                continue
            opening = True
        else:
            opening = False
        put(n, "—")
        if opening and nxt == " ":
            put(n + 1, "")
        elif not opening and prev == " ":
            put(n - 1, "")
        opened = opening


@functools.lru_cache(maxsize=50000)  # la vista previa reescribe el capítulo en cada cambio: casi todo igual
def _typography(html_text, dashes=True):
    """Tipografía de un párrafo al estilo RAE: «…» (y “…” dentro), ‘…’, puntos suspensivos, raya
    de diálogo e incisos (_dashes) y espacios. No toca las etiquetas <i>/<b>: la posición de cada
    comilla se mira a través de ellas. La cuenta de comillas abiertas empieza en cada párrafo, para
    no arrastrar errores del PDF. dashes=False en los títulos: en "Serie - Volumen 1" el guion separa."""
    parts = re.split(r"(<[^>]+>)", html_text)  # el texto queda en las posiciones pares
    for k in range(0, len(parts), 2):
        text = parts[k]
        if dashes:  # raya doble japonesa entre palabras («familia——su madre»): inciso, con sus espacios
            text = re.sub(r"(?<=[^\W\d_])\s*[—―─]{2,}\s*(?=[^\W\d_]|[¿¡«“\"])", " — ", text)
        text = re.sub(r"[—―─]{2,}", "—", text)
        text = re.sub(r"…\.+", "…", re.sub(r"\.{3,}", "…", text)).replace("─", "—")  # «….»: sobra el punto
        text = re.sub(r"(?<=[^\W\d_]{2})…(?=[A-ZÁÉÍÓÚÑ])", "… ", text)  # «Uhm…Esta» (Strange Grief 2: 76 veces)
        text = re.sub(r" {2,}", " ", text)
        parts[k] = re.sub(r" +([,.;:!?])", r"\1", text)
    chunks = [list(parts[k]) for k in range(0, len(parts), 2)]
    if dashes:
        _dashes(chunks)  # antes que las comillas: tras una raya, la comilla abre
    chars = [(c, j, i) for j, chunk in enumerate(chunks) for i, c in enumerate(chunk) if c]
    depth = 0
    for n, (c, j, i) in enumerate(chars):
        prev = chunks[chars[n - 1][1]][chars[n - 1][2]] if n else " "  # ya convertido
        nxt = chars[n + 1][0] if n + 1 < len(chars) else " "
        # Abre tras espacio o signo de apertura, o justo tras un cierre (“Hola.”“Adiós.”)
        opening = (prev in QUOTE_OPENERS or prev in "»”") and nxt not in QUOTE_CLOSE_NEXT
        if c in '"“”':
            if opening:
                chunks[j][i] = "“" if depth else "«"
                depth += 1
            else:
                chunks[j][i] = "”" if depth > 1 else "»"
                depth = max(0, depth - 1)
        elif c == "«":
            depth += 1
        elif c == "»":
            depth = max(0, depth - 1)
        elif c == "'":
            chunks[j][i] = "‘" if opening else "’"  # entre letras es apóstrofo: ’
    for j, chunk in enumerate(chunks):
        parts[2 * j] = "".join(chunk)
    # «—Hola, —dijo» -> «—Hola —dijo»: el mismo arreglo que el aviso «Puntuación del inciso del narrador»
    if dashes:
        return _dialog_fix("".join(parts))
    return LABEL_START.sub(_label_accent, "".join(parts))  # títulos: «Prologo:» -> «Prólogo:»


LABEL_START = re.compile(r"^((?:<[^>]+>|[^\w<])*)(capitulo|prologo|epilogo)\b", re.I)


def _label_accent(m):
    """La tilde que le falta a Capítulo, Prólogo o Epílogo al empezar un título, con sus mayúsculas."""
    word, fixed = m[2], LABEL_FIX[m[2].lower()]
    return m[1] + (fixed.upper() if word.isupper() else fixed if word[0].isupper() else fixed.lower())



LONG_WORD = re.compile(r"(?<![\w&-])[^\W\d_]{7,}(?![\w-])")  # «&»: no partir entidades como &hellip;


@functools.lru_cache(maxsize=1)
def _hyphenator():
    import pyphen  # patrones españoles de hyph-utf8, los mismos de LibreOffice
    return pyphen.Pyphen(lang="es", left=2, right=2)


def _hyphenate(html_text):
    """Guiones blandos en las palabras largas, fuera de etiquetas y enlaces: Kindle apenas parte en español
    y el texto justificado queda con huecos. Una palabra con guion propio («Subaru-kun») no se toca."""
    parts, link = re.split(r"(<[^>]+>)", html_text), False
    for i, part in enumerate(parts):
        if part.startswith("<"):
            link = part.startswith("<a ") or (link and part != "</a>")
        elif not link:
            parts[i] = LONG_WORD.sub(lambda m: _hyphenator().inserted(m[0], hyphen=SOFT_HYPHEN), part)
    return "".join(parts)


def _replace(html_text, rules):
    """Aplica los reemplazos del usuario (_rules) solo al texto, sin tocar las etiquetas <i>/<b>."""
    parts = re.split(r"(<[^>]+>)", html_text)
    for k in range(0, len(parts), 2):
        for pattern, new, regex in rules:
            if not regex:
                parts[k] = pattern.sub(lambda _: new, parts[k])
                continue
            # La regex ve el texto sin entidades («;» no rompe «&amp;») y lo que sale se escapa:
            # una plantilla «\074script\076» no mete etiquetas en el EPUB
            plain = html.unescape(parts[k])
            if pattern.search(plain):
                parts[k] = html.escape(pattern.sub(new, plain), quote=False)
    return "".join(parts)


def rule_pattern(find):
    """Expresión de una regla: "re:…" es una expresión regular tal cual; si no, la palabra o frase
    completa ("Ana" no cambia "Anabel"), escapada como el texto del EPUB ("Tom & Jerry" está como
    "Tom &amp; Jerry"). Lanza re.error si la expresión regular no es válida."""
    if find.startswith("re:"):
        return re.compile(find[3:])
    return re.compile(rf"(?<!\w){re.escape(html.escape(find, quote=False))}(?!\w)")


def _rules(replacements):
    """[(buscar, reemplazo)] a [(expresión, reemplazo, es_regex)]. Una expresión regular o una plantilla
    no válida («\\2» con un solo grupo) se salta: la ventana ya avisa al escribirla, y así una conversión
    por lotes no se para."""
    rules = []
    for find, new in replacements:
        if not find:
            continue
        try:
            rules.append(_rule(find, new))
        except (re.error, IndexError):
            continue
    return rules


def _rule(find, new):
    """Una regla de _rules. La plantilla de una regex va sin escapar: «\\g<1>» escapado ya no sería un
    grupo. Lanza re.error o IndexError si la expresión o su plantilla no valen."""
    pattern, regex = rule_pattern(find), find.startswith("re:")
    if regex:
        pattern.sub(new, "")  # compila la plantilla aunque no haya coincidencias: avisa de grupos que no hay
    return pattern, new if regex else html.escape(new, quote=False), regex


def count_matches(book, replacements):
    """Cuántas veces aplica cada regla en los párrafos y títulos del libro: [(buscar, veces o error)]."""
    texts = [b.html for b in book.blocks if b.kind in ("p", "heading")]
    counts = []
    for find, new in replacements:
        try:
            pattern, _, regex = _rule(find, new)
        except (re.error, IndexError) as e:
            counts.append((find, f"expresión no válida: {e}"))
            continue
        see = html.unescape if regex else str  # como _replace: la regex ve el texto sin entidades
        counts.append((find, sum(len(pattern.findall(see(part))) for t in texts for part in re.split(r"<[^>]+>", t))))
    return counts


SAFE = re.compile(r"(</?(?:i|b|sup|sc)>|\[Nota: |<img [^>]*>)")  # marcas del editor que un reemplazo no debe romper


def replace_text(book, find, new, word=False, blocks=None):
    """Arreglos para edit_section que cambian find por new en los párrafos (todos o los índices blocks).
    Sin distinguir mayúsculas, pero si lo encontrado empieza en mayúscula el reemplazo también ("Dijó" ->
    "Dijo"). word: solo palabras completas. Los títulos no: su texto es el de la lista."""
    body = re.escape(find)
    pattern = re.compile(rf"(?<!\w){body}(?!\w)" if word else body, re.I)
    swap = (lambda m: new[:1].upper() + new[1:] if m[0][:1].isupper() else new)
    edits = []
    for k in range(len(book.blocks)) if blocks is None else blocks:
        if book.blocks[k].kind != "p":
            continue
        line = _line(book.blocks[k], k)
        fixed = "".join(p if n % 2 else pattern.sub(swap, p) for n, p in enumerate(SAFE.split(line)))
        if fixed != line:
            edits.append((k, k + 1, fixed))
    return edits



MOJIBAKE = re.compile(r"Ã[\x80-\xbf]|Â[\xa0-\xbf]|â€")  # UTF-8 leído como Windows-1252: "canciÃ³n"
ENGLISH = set("the and you is are was were of to that it its this what with for on in at be have has had "
              "not but my your his her he she they we i i'm don't it's can will would there their about "
              "from as an".split())  # palabras vacías: en un texto inglés son una de cada tres o más
SPANISH = set("el la los las de que y en un una es por con se lo su para al del me te le mi tu".split())


# Una oración que acaba en ? o !, desde el corte anterior. Los puntos suspensivos, la raya y el cierre de
# comillas no cortan: «¿El grupo que... los fundó?», «¿Conoces este país —el reino— ahora?» (Re Zero 2,
# Nageki 1), «¿Desde cuándo el concepto de «hacer trampa» se aplica?» (Maryoku)
SENTENCE = re.compile(r"((?:\.{2,}+|[^.!?])*?)([?!]+)")  # posesivo: «Pensé....» largo no se cuelga
LEAD = re.compile(r"(?:\s|[«»“”\"'(—–-]|</?(?:i|b|sup)>|<small class=\"sc\">|</small>)*")   # lo que va antes de la primera palabra
DOUBLED = re.compile(r"\b(de|la|el|que|en|y|los|las|un|una|por|con|se|lo) \1\b", re.I)


# Tratamientos en inglés delante de un nombre («Mr. Smith»): en español van traducidos
ENGLISH_TITLE = re.compile(r"\b(Mrs|Mr|Ms|Miss)\.?(?= [A-ZÁÉÍÓÚÑ])")
ENGLISH_TITLES = {"mrs": "Sra.", "mr": "Sr.", "ms": "Srta.", "miss": "Srta."}
# Tratamientos que van delante de un nombre: su punto nunca acaba la frase («¡Lo siento, Sr. Drago!»). «etc.» no:
# suele cerrar una
TITLE_DOT = re.compile(r"\b(Srta|Sra|Sr|Dra|Dr|Uds|Ud|Vd|Prof|Lic|Ing|Mrs|Mr|Ms|St)\.", re.I)
HELD_DOT = ""  # el punto de un tratamiento mientras se buscan las frases (uso privado: no sale en un libro)


def _opening_marks(line):
    """Pone ¿ o ¡ al principio de las oraciones que solo llevan el signo de cierre ("Qué haces?")."""
    if "?" not in line and "!" not in line:  # sin signos, nada que recorrer
        return line
    held = TITLE_DOT.sub(r"\1" + HELD_DOT, line)

    def fix(m):
        body, close = m[1], m[2]
        lead = LEAD.match(body).end()
        # Tras «?, me pregunto» la oración sigue: no empieza otra
        if "¿" in body or "¡" in body or not any(c.isalpha() for c in body) or body[lead:lead + 1] in ",;:":
            return m[0]
        return body[:lead] + ("¿" if close[0] == "?" else "¡") + body[lead:] + close
    return SENTENCE.sub(fix, held).replace(HELD_DOT, ".")


# "(N.T.: …)", "[NdT: …]", "(Nota del traductor: …)" dentro del párrafo; sin paréntesis dentro de la nota
INLINE_NOTE = re.compile(r"\s*[(\[]\s*(?:N\.\s?T\.?|N/T|NdT|T/N|Nota del? traductor)\s*[:.\-–—]?\s*([^()\[\]]+?)\s*[)\]]",
                         re.I)

def _subs(*rules):
    """Arreglo de una línea que aplica varias sustituciones seguidas: una función o (patrón, cambio[, pistas]).
    Con pistas (textos), el patrón solo se prueba si la línea tiene alguna: mucho más rápido que el patrón."""
    rules = [r if callable(r) else (functools.partial(re.compile(r[0]).sub, r[1]), r[2] if len(r) > 2 else ())
             for r in rules]

    def fix(s):
        for rule in rules:
            if callable(rule):
                s = rule(s)
            elif not rule[1] or any(h in s for h in rule[1]):
                s = rule[0](s)
        return s
    return fix


def _table(table, names=()):
    """Arreglo de las palabras de table {mal: bien}, con su mayúscula inicial. Las de names, que también son
    nombres propios ("Ivan", "Dragon"), solo en minúscula."""
    keys = list(table) + [k.capitalize() for k in table if k not in names]
    pattern = re.compile(r"\b(?:" + "|".join(sorted(keys, key=len, reverse=True)) + r")\b")

    def repl(m):
        # En mayúscula a media frase es un nombre o un título («The Legend of the Heroes»); con guion, una risa
        # o un sonido («Ahi-ha»)
        if (m[0][0].isupper() and m.string[:m.start()].rstrip()[-1:].isalpha()
                or m.string[m.end():m.end() + 1] == "-"):  # «A-Asi», tartamudeo, sí
            return m[0]
        return _case(table[m[0].lower()], m[0])

    def fix(s):
        # Mirar antes si sale alguna: recorrer cientos de alternativas en cada párrafo es lo lento
        if table.keys().isdisjoint(_words(s)):
            return s
        return pattern.sub(repl, s)
    return fix


@functools.lru_cache(maxsize=4)
def _words(s):
    """Las palabras de una línea, en minúscula; las miran varias reglas seguidas."""
    return frozenset(re.findall(r"[^\W\d_]+", s.lower()))


def _after(words, new, n=1):
    """Cambio por new de lo encontrado si lo preceden una de words (sus n palabras de antes, en minúscula).
    El patrón empieza por su palabra rara («echo», «ves»): una alternativa larga al principio, en cada
    posición de cada párrafo, hacía el informe tres veces más lento."""
    tail = re.compile(r"[^\W\d_]+" + r" [^\W\d_]+" * (n - 1) + "$")

    def repl(m):
        w = tail.search(m.string, max(0, m.start() - 40), m.start())
        return new if w and w[0].lower() in words else m[0]
    return repl


def _ion(m):
    """«informacion» -> «información»: solo palabras en minúscula ("Fusion", nombre, no) y sin "ss"
    ("mission", inglés, no)."""
    w = re.search(r"[^\W\d_]+$", m.string[max(0, m.start() - 30):m.start()])
    return "ión" if w and w[0].islower() and w[0][-1] in "cs" and w[0][-2:] != "ss" else m[0]


def _case(new, old):
    """new con la mayúscula inicial de old: ("tú", "Tu") -> "Tú"."""
    return new.capitalize() if old[:1].isupper() else new


BARE = str.maketrans("áéíóú", "aeiou")
# Palabras que sin tilde no existen («mas» y «aun», sí: «mas no», «aun así» están bien); de erratas reales
# de las traducciones de la carpeta de muestras
ACCENTS = {w.translate(BARE): w for w in (
    "también después aquí ahí allí allá acá así además quizás jamás detrás atrás todavía adiós demás ningún "
    "algún según común razón corazón ojalá país día días mío mía míos mías tío tía oír reír sonreír héroe "
    "héroes café fácil difícil útil inútil débil rápido rápida rápidos rápidas rápidamente último última "
    "últimos últimas últimamente único única únicos únicas únicamente prácticamente básicamente mágico mágica "
    "mágicos mágicas técnica técnicas música próximo próxima máximo máxima mínimo mínima lágrima lágrimas "
    "jóvenes imágenes dragón jardín están éramos íbamos estábamos").split()}
ACCENTS |= {"fué": "fue", "dió": "dio", "vió": "vio", "fuí": "fui", "tí": "ti", "ví": "vi"}
# Imperfecto y condicional: "tenia" -> "tenía". Solo raíces cuyo "-ia" sin tilde no es otra palabra ("sabia",
# "hacia", "seria" y "venia", sí)
ACCENTS |= {stem + end: stem + "í" + end[1:] for end in ("ia", "ias", "ian", "iamos") for stem in (
    "hab ten pod quer dec viv parec conoc cre le ve com deb segu sent ped sal exist sonre ment tem corr entend "
    "perd dorm ofrec volv pon tra ca o podr tendr har querr deber estar habr dir sabr vendr saldr pondr "
    "gustar encantar importar preferir").split()}
NAMES = {"dragon", "mia", "mio", "dia", "tia", "tio", "iva", "ivan", "ivas"}  # también nombres: solo en minúscula
INTERROGATIVE = {w.translate(BARE): w for w in "qué cómo dónde quién quiénes cuál cuáles cuánto cuánta cuántos "
                                                "cuántas".split()}
PREPOSITIONS = "a|de|con|para|por|sin|ante|contra|entre|hacia|hasta|según|sobre|tras"
# Tras «a el» / «de el» va un nombre («al asiento»), salvo que «el» sea el pronombre: «a él le», «de él con»
PRONOUN_NEXT = "le|les|lo|me|te|se|nos|no|ni|también|tampoco|con|y|pero"
SPELLING = {"aveces": "a veces", "talvez": "tal vez", "enserio": "en serio", "derepente": "de repente",
            "atravez": "a través", "atraves": "a través", "almenos": "al menos", "porfavor": "por favor",
            "osea": "o sea", "apesar": "a pesar", "sinembargo": "sin embargo", "deveras": "de veras",
            "haci": "así", "haiga": "haya", "haigan": "hayan", "iva": "iba", "ivan": "iban", "ivas": "ibas",
            "hiba": "iba", "hiban": "iban", "aber": "haber", "ubo": "hubo", "ubiera": "hubiera",
            "ubieran": "hubieran", "ubieron": "hubieron", "abia": "había", "abía": "había", "abian": "habían",
            "abían": "habían", "tube": "tuve", "tubiste": "tuviste", "tubimos": "tuvimos", "tubieron": "tuvieron",
            "tubiera": "tuviera", "tubieras": "tuvieras", "tubieran": "tuvieran", "tubiese": "tuviese",
            "hechar": "echar", "hechaba": "echaba", "hechaban": "echaban", "hechando": "echando", "hechó": "echó",
            "hecharon": "echaron", "hechara": "echara", "dijistes": "dijiste", "hicistes": "hiciste",
            "fuistes": "fuiste", "vinistes": "viniste", "tuvistes": "tuviste", "estuvistes": "estuviste",
            "pudistes": "pudiste", "quisistes": "quisiste", "supistes": "supiste"}
# Lo que pide «de que»: «darse cuenta de que», «a pesar de que», «acordarse de que», «estar seguro de que»
# («Seguro que vendrá», sin «estar», está bien)
QUEISMO = ({f"{d} cuenta" for d in "di dio diste dimos dieron doy das da damos dan daba daban dé des darme darte "
            "darse darnos dándome dándote dándose dando".split()} | {"a pesar", "en caso"}
           | {f"{p} {a}" for p in "me te se nos".split()
              for a in "acuerdo acuerdas acuerda acordamos acuerdan acordé acordó acordaba".split()}
           | {f"{e} {s}" for e in "estoy estás está estaba estabas estaban estamos están estaría esté estés".split()
              for s in "seguro segura seguros seguras".split()})
DASHES = ("—", "―", "─", "–")  # rayas del PDF: «—», «―» (Re Zero), «─» (Kage), «–»
PLACES = set("delante detrás encima debajo cerca alrededor enfrente dentro lejos".split())  # «detrás mío»
# Nombres en -ar/-er/-ir: tras «ha» no son un infinitivo («no ha lugar»)
NOT_INFINITIVE = "lugar|mar|hogar|altar|azar|bar|collar|par|mujer|ayer|placer|poder|deber|taller|alquiler"
ABBREVIATIONS = set("sr sra srta dr dra ud uds vd etc aprox pág págs núm vol cap ej av lic ing prof vs st mr mrs "
                    "ms art fig tel min máx mín seg atte".split())  # tras ellas el punto no acaba la frase
# «tomar lugar», «hacer sentido» -> «tener lugar», «tener sentido», en el mismo tiempo
TENER = {"toma": "tiene", "tomó": "tuvo", "tomaba": "tenía", "tomará": "tendrá", "tomaría": "tendría",
         "tomado": "tenido", "tomar": "tener", "toman": "tienen", "tomaron": "tuvieron", "tomaban": "tenían",
         "hace": "tiene", "hizo": "tuvo", "hacía": "tenía", "hará": "tendrá", "haría": "tendría", "hacen": "tienen",
         "hacer": "tener"}
DAYS_MONTHS = ("Lunes|Martes|Miércoles|Jueves|Viernes|Sábado|Enero|Febrero|Marzo|Mayo|Junio|Julio|Agosto|"
               "Septiembre|Setiembre|Octubre|Noviembre|Diciembre")  # Abril y Domingo también son nombres
# «el Señor Demonio», «el Señor Oscuro»: títulos de fantasía que hacen de nombre, con mayúscula
TITLE_NOUNS = "Demonio|Demonios|Oscuro|Supremo|Dragón|Dragones|Feudal|Celestial|Espada|Tiempo|Destino|Lich"
CAPITAL = re.compile(r"([^\W\d_]{2,})\.\s+[a-záéíóúñ]")  # "la mesa. luego"; los puntos suspensivos no cuentan


# Tras «¿que» repiten lo dicho: «¿Que el Maestro…?». Sin «esta», «estas»: suelen ser «está», «estás» sin tilde
DETERMINERS = set("el un una unos unas ese esa esos esas aquel aquella mi mis tu tus su sus nuestro nuestra "
                  "nuestros nuestras".split())
# Tras «¿como» un verbo pide «cómo» («¿Cómo supiste?»); lo demás es comparación: «¿Como tú?», «¿Como qué?»
VERB = re.compile(r" (?:es|eres|era|eras|fue|fuiste|son|soy|somos|está|estás|están|estaba|estabas|estuvo|ha|has|"
                  r"han|he|hemos|hay|había|se|te|me|nos|os|le|les|lo|sé|sabes|sabe|sabías|supiste|supo|puede|puedes|"
                  r"pueden|puedo|pudiste|pudo|podría|podrías|va|vas|van|vamos|voy|iba|hiciste|hizo|haces|hace|"
                  r"hacen|hago|quieres|quiere|quieren|dices|dice|dijiste|dijo|no|sigues|sigue|demonios|diablos|rayos|"
                  r"[^\W\d_]+(?:aste|iste|aron|ieron)|[^\W\d_]{2,}(?:ar|er|ir)(?:me|te|se|lo|la|le|los|las|les|nos)?)"
                  r"\b|\s*[?!….]")
LABEL = re.compile(r"[^.!?:]{2,60}:\s")  # «TÍTULO: …», «Corrección: Rulos»: fichas y créditos, no frases


def _pronoun(m):
    """«tu», «mi», «el», «si» antes de un signo -> «tú», «mí», «él», «sí». No si es la palabra citada a media
    frase («y “si”», «empiezan con “Mi”»; «“Si”, decretó», al principio, sí), ni «Oh mi» (de «Oh my»), ni el artículo de una frase dicha palabra a palabra:
    «¡Ese! ¡Es! ¡El! ¡Problema!» (Re Zero)."""
    before = m.string[:m.start()]
    if (before[-1:] in "“«\"'‘" and before[:-1].strip() or re.search(r"\b[Oo]h $", before)
            or m[0].lower() == "el" and re.search(r"(?:^|[.!?…]\s*)[¡¿“]*[^\W\d_]+[.!?]\s*[¡¿]*$", before)):
        return m[0]
    return _case({"tu": "tú", "mi": "mí", "el": "él", "si": "sí"}[m[0].lower()], m[0])


def _question(m):
    """«¿que…?», «¿como…?» -> «¿qué…?», «¿cómo…?». Salvo «¿Que el Maestro me está usando?», «¿Que habrá
    personas que…?», que repiten lo dicho (tras «que» un artículo o un nombre, o una pregunta larga), y «¿Como
    tú?», comparación (tras «como» no va un verbo)."""
    word, rest = m[2].lower(), m.string[m.end():]
    if word == "que":
        question = re.match(r"[^?]*", rest)[0]
        nxt = re.match(r" ([^\W\d_]+)", rest)
        if nxt and (nxt[1] in DETERMINERS or nxt[1][0].isupper()) or len(question.split()) >= 7:
            return m[0]
    if word == "como" and not VERB.match(rest):
        return m[0]
    return "¿" + m[1] + _case(INTERROGATIVE[word], m[2])


def _open_space(m):
    """Quita el espacio tras «¿ ¡ « “ (». No si “ va suelta entre espacios y en la línea sobran “: hace de raya
    («La palabra “Torre “ probablemente…», Mitsuha), ni ¡ ¿ pegados a otro signo («…?¡ campo», Re Zero)."""
    s = m.string
    before = re.sub(r"(?:<[^>]+>)+$", "", s[:m.start()])
    if (m[1] == "“" and before[-1:].isspace() and s.count("“") > s.count("”")
            or m[1] in "¿¡" and before[-1:] in ("?", "!")):
        return m[0]
    return m[1]


def _quote_space(m):
    """Espacio tras » ” ) pegados a una palabra. Una ” sin “ antes no cierra: hace de raya («piezas” quiero
    decir», Mitsuha)."""
    if m[1] in "»”" and not re.search("[«“\"]", m.string[:m.start()]):
        return m[0]
    return m[1] + " "


def _inciso(m):
    """«—Hola, — dijo» -> «—Hola —dijo». No si la raya, pegada al signo, cierra un inciso («pieles, etc.— que»,
    Maryoku), ni si es la primera y única de la línea: abre el diálogo tras la narración, «El guardia contestó,
    ―tengo entendido…» (Re Zero)."""
    s = m.string
    if re.match(r"[^\W\d_][.,][—―─–]\s", m[0]) or (
            not any(d in s[:m.start()] or d in s[m.end():] for d in DASHES)):
        return m[0]
    return m[1] + " —"


def _close(m):
    """Cambia por ? o ! el punto que acaba una pregunta o exclamación abierta. No tras una abreviatura («¡Hola,
    Sr. García!»), ni si la frase que sigue la cierra: «¡Oh, wow. Esos son barcos!» (Mitsuha)."""
    rest = re.search(r"[¿¡?!]", m.string[m.end():])
    if m[3].lower() in ABBREVIATIONS or rest and rest[0] in "?!":
        return m[0]
    return m[1] + m[2] + m[3] + ("?" if m[1] == "¿" else "!")


DIALOG_LEAD = re.compile(r"(?:\s|<[^>]+>)*[—―─–]")  # la raya que abre el párrafo de diálogo
# Verbos de habla frecuentes, en pretérito, presente e imperfecto: solo estos se ponen en minúscula tras la raya
SPEECH_VERBS = set(
    "dijo dice decía preguntó pregunta preguntaba respondió responde respondía contestó contesta contestaba "
    "gritó grita gritaba murmuró murmura murmuraba susurró susurra susurraba exclamó exclama exclamaba replicó "
    "replica replicaba añadió añade añadía continuó continúa continuaba explicó explica explicaba pensó piensa "
    "pensaba insistió insiste insistía comentó comenta comentaba masculló masculla mascullaba suspiró suspira "
    "suspiraba rio rió ríe reía rieron reían".split())


def _first_dash(line):
    """La posición de la primera raya de la línea fuera de las etiquetas, o None."""
    for m in re.finditer(r"<[^>]+>|[—―─–]", line):
        if not m[0].startswith("<"):
            return m.start()
    return None


def _dialog_quotes(line):
    """Comillas inglesas en una cita dentro de un diálogo: “…” o "…" pasan a «…». Solo si el párrafo abre
    con raya y la pareja se cierra en el mismo párrafo; una comilla suelta puede ser un apóstrofo («Oni"s»)."""
    if not DIALOG_LEAD.match(line):
        return line
    parts = re.split(r"(<[^>]+>)", line)  # las comillas de una etiqueta no son del texto
    spots, depth = [], 0
    for k in range(0, len(parts), 2):
        for i, c in enumerate(parts[k]):
            if c == "«":
                depth += 1
            elif c == "»":
                depth = max(0, depth - 1)
            elif c in '"“”':
                spots.append((k, i, depth))
    if len(spots) < 2 or len(spots) % 2:
        return line  # sin pareja completa no se sabe dónde cierra
    pairs = list(zip(spots[0::2], spots[1::2]))
    for (ko, io, _), (kc, ic, _) in pairs:
        opening, closing = parts[ko][io], parts[kc][ic]
        after = parts[kc][ic + 1:ic + 2]
        # «Oni"s y Dragon"s» son apóstrofos, y “a “b” c” comillas anidadas: emparejar por orden las partiría
        if opening == "”" or closing == "“" or after.isalnum():
            return line
    edits = {}
    for (ko, io, nested), (kc, ic, _) in pairs:
        if nested:
            continue  # dentro de «…» la cita va con “…” (RAE): no se anida otra angular
        edits[(ko, io)] = "«"
        edits[(kc, ic)] = "»"
        # La comilla suele venir pegada a los dos puntos o a la palabra: se separa como una cita
        before = parts[ko][io - 1] if io else ""
        if before and not before.isspace() and before not in "([¿¡«“‘—–―─":
            edits[(ko, io)] = " «"
    return "".join(part if k % 2 else "".join(edits.get((k, i), c) for i, c in enumerate(part))
                   for k, part in enumerate(parts))


def _dialog_case(line):
    """Mayúscula o minúscula tras el inciso: «—Vamos —Dijo Ana.» -> «—Vamos —dijo Ana.» (solo con verbos de
    habla y sin tocar nombres) y, tras el cierre «—. », la narración sigue en mayúscula. La primera raya
    abre el diálogo, no un inciso; un punto antes del inciso tampoco se toca."""
    first = _first_dash(line)

    def in_tag(i):  # dentro de una etiqueta (un href con «—. ana») cambiarlo rompería el enlace
        return line.rfind("<", 0, i) > line.rfind(">", 0, i)

    def lower(m):
        before = re.sub(r"<[^>]+>", "", m.string[:m.start()]).rstrip()  # «<span>—Ven.</span> —Dijo»: acabó en punto
        word = m[1]
        # La primera raya abre el diálogo; si el diálogo acabó en punto, el inciso del narrador no se toca
        if m.start() == first or in_tag(m.start()) or before.endswith(".") and not before.endswith("..."):
            return m[0]
        return m[0][:-len(word)] + word.lower() if word.lower() in SPEECH_VERBS else m[0]

    def upper(m):
        return m[0] if m.start() == first or in_tag(m.start()) else m[0][:-1] + m[1].upper()

    fixed = re.sub(r"(?<!\S)[—―─–]\s*([A-ZÁÉÍÓÚÑ][a-záéíóúñü]+)\b", lower, line)
    return re.sub(r"[—―─–]\.\s+([a-záéíóúñü])", upper, fixed)  # «—. vámonos»: empieza otra frase


TYPOS = (  # (tipo, título, arreglo de la línea, por qué, solución): erratas típicas de las traducciones fan
    ("opening", "Falta el signo de apertura", _opening_marks,
     "En español las preguntas y exclamaciones llevan signo de apertura (¿ ¡) además del de cierre.", "Corregirlo."),
    ("doubled", "Palabra repetida", lambda s: DOUBLED.sub(r"\1", s),
     "La misma palabra dos veces seguidas suele ser un error al escribir.", "Corregirlo."),
    ("aver", "«Haber si» en vez de «a ver si»",
     lambda s: re.sub(r"(^|[¿¡—«“\"(.…]\s*)([Hh])aber si\b",
                      lambda m: m[1] + ("A" if m[2] == "H" else "a") + " ver si", s),
     "«A ver si» (del verbo ver) se confunde a menudo con «haber».", "Corregirlo."),
    ("porque", "«¿Porque» en vez de «¿por qué»", lambda s: re.sub(r"¿([Pp])orque\b", r"¿\1or qué", s),
     "En una pregunta va «por qué», separado y con tilde.", "Corregirlo."),
    ("note", "Nota del traductor en el texto", lambda s: INLINE_NOTE.sub(lambda m: f"[Nota: {m[1]}]", s),
     "Una nota entre paréntesis corta la lectura; como nota emergente se lee al tocar la llamada.",
     "Convertirla en nota emergente."),
    ("accent", "Falta o sobra una tilde", _subs(
        _table(ACCENTS, NAMES),
        # Antes de un signo, «tu», «mi», «el» y «si» son pronombres o afirmación: «para mí», «¡Tú!», «¿Sí?».
        # Tras puntos suspensivos o una coma puede ser un titubeo: «mi… mi espada», «el, eh, enviado»
        (r"\b(?:[Tt]u|[Mm]i|[Ee]l|[Ss]i)(?=[.;:!?»”)](?!\.))", _pronoun),
        (rf" el(?=,| (?:{PRONOUN_NEXT})\b)", _after(set(PREPOSITIONS.split("|")), " él")),
        # «¿Que no vienes?», «¿Que si vendrá?» repiten lo dicho: ahí «que» no lleva tilde
        (r"¿(\s*(?:[Yy] )?)(" + "|".join(list(INTERROGATIVE) + [w.capitalize() for w in INTERROGATIVE]) +
         r")\b(?! (?:no|si)\b)", _question),
        (r"\bmas\b(?! no\b)", "más"),
        (r"ion\b", _ion)),
     "Palabras que sin tilde no existen («tambien», «tenia», «informacion»), pronombres que la llevan («para "
     "mí», «con él», «¡Tú!»), preguntas («¿cómo?») y monosílabos que no la llevan («fue», «dio», «ti»).",
     "Corregirlo."),
    ("spelling", "Palabra mal escrita", _subs(
        _table(SPELLING, NAMES),
        (r" ha\b", _after(set("voy vas va vamos van iba ibas iban íbamos".split()), " a")),
        (rf"\b([Hh])a (?=(?!(?:{NOT_INFINITIVE})\b)[a-záéíóúñ]+(?:ar|er|ir)\b)", lambda m: ("A" if m[1] == "H" else "a") + " ",
         ("ha ", "Ha ")),
        (r"\b([Aa]) (?=(?:sido|habido|tenido|podido)\b)", lambda m: ("Ha" if m[1] == "A" else "ha") + " ",
         ("sido", "habido", "tenido", "podido")),
        (r"\b([Ee]) (?=(?:sido|estado|hecho|visto|dicho|tenido|podido|habido|oído|querido|pensado)\b)",
         lambda m: ("He" if m[1] == "E" else "he") + " ", ("ido", "hecho", "visto", "dicho", "oído")),
        (r" echo\b", _after(set("he has ha hemos han había habías habían haber habría hubiera hubiese de".split()),
                            " hecho")),
        (r" ves\b", _after(set("una otra tal cada alguna esta primera última de".split()), " vez")),  # «¿La ves?», no
        (r" ves\b", _after({"a la"}, " vez", 2))),
     "Errata frecuente: palabras juntas que van separadas («a veces», «en serio»), «ha» por «a» («va a llover», "
     "«vino a ver»), «a» o «e» por «ha» o «he» («ha sido», «he visto»), «echo» por «hecho», «ves» por «vez».",
     "Corregirlo."),
    ("queismo", "Falta «de» antes de «que»", _subs(
        (r" que\b", _after(QUEISMO, " de que", 2))),
     "Se dice «darse cuenta de que», «a pesar de que», «estar seguro de que», «acordarse de que»: sin el "
     "«de» es queísmo.", "Corregirlo."),
    ("dequeismo", "Sobra «de» antes de «que»", _subs(
        (r" de que\b", _after(set("pienso piensas piensa pensé pensó pensaba creo crees cree creí creyó creía opino "
                                  "supongo supuso suponía parece parecía imagino imaginé considero dije dijo dijiste "
                                  "dijeron".split()), " que"))),
     "Se dice «pienso que», «creo que», «dijo que», «parece que»: con «de» es dequeísmo.", "Corregirlo."),
    ("haber", "«Había muchos», no «habían muchos»", _subs(
        (r"\b(?i:habían|hubieron|habrán|habrían|hayan|hubiesen|hubieran)(?= (?i:muchos|muchas|varios|varias|"
         r"algunos|algunas|unos|unas|pocos|pocas|tantos|tantas|demasiados|demasiadas|dos|tres|cuatro|cinco|seis|"
         r"siete|ocho|nueve|diez|cientos|miles|decenas|docenas|más)\b)",
         lambda m: _case({"habían": "había", "hubieron": "hubo", "habrán": "habrá", "habrían": "habría",
                           "hayan": "haya", "hubiesen": "hubiese", "hubieran": "hubiera"}[m[0].lower()], m[0]),
         ("abían", "ubieron", "abrán", "abrían", "ayan", "ubiesen", "ubieran"))),
     "«Haber» con el sentido de «existir» no tiene plural: «había muchos soldados», «hubo dos ataques».",
     "Corregirlo."),
    ("contraction", "«a el» o «de el» sin contraer", _subs(
        (rf"\b(a|[Dd]e) el (?!(?:{PRONOUN_NEXT}|la|los|las|os|e|o|u|mismo|misma|solo|sólo|ya|como|cómo|cuando|"
         r"mientras|en|por|para|sin|a|de)\b)(?=[a-záéíóúñ])", lambda m: {"a": "al ", "de": "del ", "De": "Del "}[m[1]],
         ("a el ", "e el "))),
     "Delante de un nombre, «a el» y «de el» se contraen: «volvió al asiento del carro». Si «el» es el "
     "pronombre, no se contrae y lleva tilde: «a él».", "Corregirlo."),
    ("grammar", "Construcción incorrecta", _subs(
        (r"\b([Mm])ás (mejor|peor|mejores|peores)\b", lambda m: m[2].capitalize() if m[1] == "M" else m[2],
         ("ás mejor", "ás peor")),
        (r" mí[oa]\b", _after(PLACES, " de mí")), (r" tuy[oa]\b", _after(PLACES, " de ti"))),
     "«Más mejor» y «más peor» repiten la comparación (basta «mejor», «peor»); «detrás mío» es «detrás de mí».",
     "Corregirlo."),
    ("space", "Espacio de más junto a un signo", _subs((r"([¿¡«“(])\s+", _open_space), (r"\s+([»”)])", r"\1")),
     "Tras los signos de apertura (¿ ¡ « “ () y antes de los de cierre (» ” )) no va espacio.", "Quitarlo."),
    ("nospace", "Falta un espacio tras un signo", _subs(
        (r"(?<=[^\W\d_])([,;])(?=[^\W\d_]|[¿¡«])", r"\1 "),
        # "se burló.Shinichi"; "S.A." o "p.ej.", no; "…¡?" (signos revueltos), tampoco
        (r"(?<=[a-záéíóúñü]{2})([.?!…])(?=[A-ZÁÉÍÓÚÑ]|[¿¡]+[^\W\d_])", r"\1 "),
        (r"([»”)])(?<=[^\s¿¡(«“—―─–][»”)])(?=[^\W\d_]|[¿¡«])", _quote_space)),  # tras «¿» la ” abre: «¿”amiga”?»
     "Tras la coma, el punto, el cierre de pregunta o exclamación y el cierre de comillas va un espacio: sin él "
     "las palabras se leen pegadas.", "Ponerlo."),
    ("punct", "Signos de puntuación repetidos", _subs(
        (r",{2,}", ","), (r"[,;]\s*\.(?!\.)", "."), (r"([?!])\.(?!\.)", r"\1"), (r"…\.(?!\.)", "…"),
        (r"(?<![.…])(?<![.…] )\.\s+\.(?!\s*[.…])", ".", (". .", ".  .")),  # ". ." suelto; ". . ." son puntos suspensivos
        (r"([!?¡¿])\1{3,}", r"\1\1\1", ("!!!!", "????", "¡¡¡¡", "¿¿¿¿"))),
     "Dos signos donde va uno: «,,», «?.», «….», «. .». Tras los puntos suspensivos o el cierre de pregunta "
     "o exclamación no va punto, y más de tres «!» o «?» seguidos sobran.", "Corregirlo."),
    ("dialog", "Puntuación del inciso del narrador", _subs(
        # Mitsuha: «—Sí, — respondió el soldado, —un buque…» -> «—Sí —respondió el soldado—, un buque…»
        (r",\s*[—―─–]\s*([a-záéíóúñ][^—―─–.!?]*?),\s*[—―─–]\s*", r" —\1—, ", DASHES),
        (r"([^\W\d_])[.,]\s*[—―─–]\s*(?=[a-záéíóúñ])", _inciso, DASHES),
        # Making Magic (DeepSeek): «Creación!— Y aquello» -> «Creación! —Y aquello»: la narración abre con su raya
        (r"([!?…])[—―─–]\s*(?=[A-ZÁÉÍÓÚÑ¿¡])", r"\1 —", DASHES)),
     "En un diálogo, el punto o la coma no van antes del inciso del narrador sino tras su raya de cierre: "
     "«—Sí —respondió—, vamos.»", "Corregirlo."),
    ("dialog-quotes", "Comillas inglesas en un diálogo", _dialog_quotes,
     "En español las citas dentro de un diálogo van con comillas angulares «…»; las inglesas “…” o \"…\" son "
     "un resto del texto original.", "Corregirlo."),
    ("dialog-case", "Mayúscula o minúscula tras el inciso", _dialog_case,
     "El inciso del narrador va en minúscula tras su raya y, tras el cierre «—. », la narración sigue en "
     "mayúscula.", "Corregirlo."),
    ("calque", "Calco del inglés", _subs(
        (r"\b([Ee])n base a\b", lambda m: ("Con" if m[1] == "E" else "con") + " base en", ("base a",)),
        (r"\b((?i:tom(?:a|ó|aba|ará|aría|ado|ar|an|aron|aban)))(?= lugar\b)",
         lambda m: _case(TENER[m[1].lower()], m[1]), ("lugar",)),
        (r"\b((?i:hace|hizo|hacía|hará|haría|hacen|hacer))(?= sentido\b)",
         lambda m: _case(TENER[m[1].lower()], m[1]), ("sentido",)),
        (rf"\b([Ee])n orden (?:de|a) (?=(?!(?:{NOT_INFINITIVE})\b)[a-záéíóúñ]+(?:ar|er|ir)\b)",
         lambda m: ("Para" if m[1] == "E" else "para") + " ", ("orden",))),
     "Traducción literal del inglés: «based on» es «con base en», «take place» es «tener lugar», «make sense» es "
     "«tener sentido», «in order to» es «para».", "Corregirlo."),
    ("uppercase", "Mayúscula innecesaria", _subs(
        (rf"(?<=[a-záéíóúñ,] )({DAYS_MONTHS})\b", lambda m: m[1].lower()),
        (rf"(?<=[a-záéíóúñ,] )(Señor|Señora|Señorita|Don|Doña)(?= (?!(?:{TITLE_NOUNS})\b)[A-ZÁÉÍÓÚÑ][a-záéíóúñ])",
         lambda m: m[1].lower())),
     "En español los días, los meses y los tratamientos («señor», «don») van en minúscula a mitad de frase.",
     "Corregirlo."),
    ("closing", "Falta el signo de cierre", _subs(
        # «80.000», «G.I.», no; ni con una comilla o un paréntesis antes del punto: el signo falta dentro
        # («¡Esa sí que es una gran noticia,” celebró…», Mitsuha) y no sabemos dónde
        (r"([¿¡])([^¿¡?!…—―─.”»\"')]*?)([^\W\d_]*)\.(?![.…\w])", _close)),
     "La pregunta o la exclamación se abre con ¿ o ¡ pero acaba en punto: le falta su signo de cierre.",
     "Corregirlo."),
    ("mr", "Tratamiento en inglés", lambda s: ENGLISH_TITLE.sub(lambda m: ENGLISH_TITLES[m[1].lower()], s),
     "«Mr.», «Mrs.» y «Ms.» son abreviaturas inglesas: en español, «Sr.», «Sra.» y «Srta.».", "Traducirlo."),
)
_dialog_fix = next(rule for kind, _, rule, _, _ in TYPOS if kind == "dialog")  # también en _typography

def _beside_icons(fix, line):
    """fix(texto) aplicado a line salvo a sus iconos: las letras del base64 de su PNG no son palabras."""
    if "icono" not in line:
        return fix(line)
    parts = ICON_TAG.split(line)
    return "".join(p if n % 2 else fix(p) for n, p in enumerate(parts))


@_memo
def _typos(line):
    """Las erratas de TYPOS de una línea: ((índice en TYPOS, línea arreglada)…). Recordadas por línea: tras un
    arreglo, el informe solo vuelve a mirar los párrafos que cambiaron."""
    found = []
    for n, (_, _, rule, _, _) in enumerate(TYPOS):
        fixed = _beside_icons(rule, line)
        # Lo que la limpieza tipográfica del EPUB ya arregla («— dijo» -> «—dijo»), no se avisa
        if fixed != line and _typography(_inline(fixed)) != _typography(_inline(line)):
            found.append((n, fixed))
    return tuple(found)


@_memo  # tras una edición casi todos los párrafos siguen igual
def _facts(text):
    """Lo que el informe mira de un párrafo sin sus vecinos: (número suelto, enlace, caracteres rotos, inglés,
    posición de la minúscula tras un punto o None, acaba en letra)."""
    words = re.findall(r"[a-záéíóúñü']+", text.lower())
    english = sum(w in ENGLISH for w in words)
    capital = next((m.span() for m in CAPITAL.finditer(text) if m[1].lower() not in ABBREVIATIONS), None)
    # «—¡3!» es un diálogo (una cuenta atrás), no un número de página
    return (bool(re.fullmatch(r"\W*\d+\W*", text)) and not re.search(r"[—―¡¿!?«»]", text),
            bool(LINKS.search(text)),
            "\ufffd" in text or bool(MOJIBAKE.search(text)),
            len(words) >= 6 and english >= 0.35 * len(words) and sum(w in SPANISH for w in words) < english,
            capital, bool(re.search(r"[^\W\d_]$", text)))


PAIRS = (("«", "»"), ("“", "”"), ("(", ")"))
# Emoticonos «:)» y enumeraciones «a)»: un «)» que no cierra nada
LONE_CLOSE = re.compile(r"[:;]-?\)|(?:^|(?<=\s))[a-z0-9]\)")
UNPAIRED_STYLE = 20  # más avisos de un mismo signo en un libro: es su estilo, no se avisan
QUOTE_LEAD = re.compile(r"\s*(?:[—―─–]\s*)?[«»“”\"]")  # párrafo que empieza con comillas: sigue una cita


@_memo
def _unpaired(text):
    """El primer signo sin pareja del párrafo: (posición, signo de apertura, True si falta el cierre), o None."""
    clean = LONE_CLOSE.sub(lambda m: " " * len(m[0]), text)
    for a, b in PAIRS:
        depth, first = 0, None
        for i, c in enumerate(clean):
            if a == "“" and c == '"':  # «“Hola"» (Maryoku, Nageki): la recta cierra la abierta o abre otra
                c = b if depth else a
            if c == a:
                first = first if depth else i
                depth += 1
            elif c == b:
                if not depth:
                    return i, a, False
                depth -= 1
        if depth:
            return first, a, True
    return None


# Palabras de 5 letras o más tan comunes que repetirlas no se nota
ECHO_SKIP = set("cuando porque entonces también estaba estaban había habían tenía tenían puede pueden quiero quería "
                "sobre desde hasta donde mientras siempre todavía mucho mucha muchos muchas nuestro nuestra algún "
                "alguna alguien nadie nada cosas parece podía después antes ahora aquí estoy estás están somos "
                "fueron siendo hacia contra otros otras tanto todos todas porqué quizás realmente simplemente".split())


@_memo
def _echo(text):
    """(inicio, fin) de la segunda de dos palabras iguales a menos de 12 palabras, o None. Solo en minúscula (los
    nombres se repiten a propósito), de 5 letras o más y no comunes; a menos de 3 es repetición buscada
    («espera, espera»)."""
    seen = {}
    for n, m in enumerate(re.finditer(r"[^\W\d_]+", text)):
        w = m[0]
        if len(w) < 5 or not w.islower() or w in ECHO_SKIP:
            continue
        if w in seen and 3 <= n - seen[w] <= 12:
            return m.span()
        seen[w] = n
    return None



# Palabras funcionales españolas que van en minúscula dentro de un título (artículos, preposiciones y conjunciones)
TITLE_LOWER = frozenset(
    "a al con de del el en la las lo los o para por que se sin su sus un una unos unas y e u ni "
    "entre hacia hasta desde sobre tras contra".split()
)
# Signos que abren un tramo nuevo en un título: la palabra que sigue puede ir en mayúscula
TITLE_BREAK = re.compile(r"[:—–―─.¿¡?!\n]|\s+-\s+")  # ─ y ―: rayas de traducciones fan (Farming Life 51)
# Etiquetas HTML y notas al pie dentro de la línea del título: su contenido no se toca
_TITLE_SKIP = re.compile(r"</?[a-z][^>]*>|\[Nota:[^\]]*\]")


def _fix_title_case(line, opening=""):
    """Pone en minúscula las palabras funcionales españolas con mayúscula inicial dentro de cada tramo de un título,
    sobre _line para conservar cursiva, negrita y notas. Devuelve la línea arreglada o None si no hay cambios."""
    prefix = opening or ("# " if line.startswith("# ") else "")
    body = line[len(prefix):]
    chars, pos, cursor = [], [], 0
    for m in _TITLE_SKIP.finditer(body):
        for i in range(cursor, m.start()):
            chars.append(body[i])
            pos.append(i)
        if m[0].startswith("<br"):
            chars.append("\n")
            pos.append(-1)
        cursor = m.end()
    for i in range(cursor, len(body)):
        chars.append(body[i])
        pos.append(i)
    plain = "".join(chars)
    if not plain.strip() or plain.isupper():
        return None
    out = list(body)
    changed = False
    cuts = [0, *(x for m in TITLE_BREAK.finditer(plain) for x in m.span()), len(plain)]
    for s, e in zip(cuts[0::2], cuts[1::2]):
        seg = plain[s:e]
        if not seg.strip() or seg.isupper():
            continue
        words = list(re.finditer(r"[^\W\d_]+", seg))
        for idx, m in enumerate(words):
            if idx == 0:
                continue
            w = m[0]
            if (m.start() > 0 and seg[m.start() - 1] in "-'’"
                    or m.end() < len(seg) and seg[m.end()] in "-'’"):
                continue
            if w.lower() not in TITLE_LOWER:
                continue
            if len(w) == 1:
                # «A», «Y»…: solo si sigue una palabra en mayúscula (no «Rango A» ni «Proyecto Y» ni «Rango A en…»)
                if not (w.isupper() and idx + 1 < len(words) and words[idx + 1][0][0].isupper()):
                    continue
            elif not (w[0].isupper() and w[1:].islower()):
                continue
            at = pos[s + m.start()]
            out[at] = out[at].lower()
            changed = True
    return prefix + "".join(out) if changed else None


