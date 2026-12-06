import json
import os
from lnc.motor import convert

from tests.helpers import book_text, first_title, versioned_window

TMP = None


def small_book():
    """Libro en memoria: título, párrafo con cursiva y nota, separador, párrafo centrado e ilustración."""
    blocks = [convert.Block("heading", 1, "Chapter 1: Start"),
              convert.Block("p", 1, 'He said <i>hello</i> to me.<span class="nota">A greeting</span>'),
              convert.Block("break", 1, "* * *"),
              convert.Block("p", 2, "Dear friend &amp; ally", align="center"),
              convert.Block("image", 2, image=b"jpeg"),
              convert.Block("p", 2, "1234")]
    return convert.Book("Libro", "Autor", b"", blocks, [0])


class FakeAI:
    """Hace de API de IA: traduce cada párrafo a "ES:" + texto; con short, la primera respuesta trae uno de menos."""

    def __init__(self, short=False):
        self.calls, self.short = [], short

    def __call__(self, url, headers, body):
        import json
        self.calls.append((url, headers, body))
        user = body["messages"][-1]["content"]
        data = json.loads(user[user.index("Paragraphs:") + len("Paragraphs:"):])
        out = {n: "ES:" + t for n, t in data.items()}
        if self.short:
            self.short = False
            out.pop(next(iter(out)))
        reply = "Aquí tienes:\n```json\n" + json.dumps(out, ensure_ascii=False) + "\n```"
        if "anthropic" in url:
            return {"content": [{"type": "text", "text": reply}]}
        return {"choices": [{"message": {"content": reply}}]}


def test_translate_units_and_section():
    """Se traducen títulos y párrafos con letras, con su prefijo aparte; ilustraciones y separadores quedan igual."""
    from lnc.motor import translate

    book = small_book()
    units = translate.units(book, 0, len(book.blocks))
    assert [(k, p, t) for k, p, t in units] == [
        (0, "# ", "Chapter 1: Start"), (1, "", "He said <i>hello</i> to me.[Nota: A greeting]"),
        (3, convert.CENTER, "Dear friend & ally")], units
    done = {translate.key(units[0][2]): "Capítulo 1: Inicio", translate.key(units[2][2]): "Querido amigo\ny aliado"}
    text = translate.translated_section(book, 0, len(book.blocks), done)
    lines = text.split("\n\n")
    assert lines[0] == "# Capítulo 1: Inicio" and lines[1].startswith("He said") and lines[2] == "[Separador 2]", lines
    assert lines[3] == convert.CENTER + "Querido amigo y aliado" and lines[4] == "[Ilustración 4]", lines
    convert.edit_section(book, 0, len(book.blocks), text)
    assert [b.kind for b in book.blocks] == ["heading", "p", "break", "p", "image", "p"], book.blocks
    assert book.blocks[3].align == "center" and book.blocks[1].html.endswith('<span class="nota">A greeting</span>')


def test_translate_hides_inline_icons():
    """Un icono sin reconocer (convert.ICON) no va a la traducción como su PNG en base64: miles de letras que se
    pagan y que la IA puede romper. Va como «⟦1⟧», que la IA deja en su sitio, y al aplicar vuelve el icono; si el
    motor quitó la marca, el icono queda al final del párrafo en vez de perderse."""
    from lnc.motor import translate

    tag = '<img class="icono" src="data:image/png;base64,iVBORw0KGgo=" alt=""/>'
    other = tag.replace("iVBORw0KGgo=", "QUJD")
    book = small_book()
    book.blocks[3].html = f"He looked {tag} at me {other} and left."
    units = translate.units(book, 0, len(book.blocks))
    text = units[2][2]
    assert text == "He looked ⟦1⟧ at me ⟦2⟧ and left.", units
    assert "⟦" in translate.instructions("en", "es")
    done = {translate.key(text): "Me miró ⟦2⟧ y ⟦1⟧ se fue."}
    lines = translate.translated_section(book, 0, len(book.blocks), done).split("\n\n")
    assert lines[3] == f"{convert.CENTER}Me miró {other} y {tag} se fue.", lines[3]
    done = {translate.key(text): "Me miró y se fue ⟦1⟧."}
    lines = translate.translated_section(book, 0, len(book.blocks), done).split("\n\n")
    assert lines[3] == f"{convert.CENTER}Me miró y se fue {tag}. {other}", lines[3]
    convert.edit_section(book, 0, len(book.blocks), "\n\n".join(lines))
    assert len(convert.ICON.findall(book.blocks[3].html)) == 2, book.blocks[3].html


def test_translate_ai_batches_split_and_marks():
    """La IA recibe lotes numerados con contexto y glosario; si devuelve un párrafo de menos, el lote se parte en dos
    y no se pierde ni se corre ninguno. Las marcas estropeadas («< i>», «[Note: ») se arreglan."""
    from lnc.motor import translate

    fake = FakeAI(short=True)
    original = translate._post
    translate._post = fake
    try:
        texts = [f"Line {n}" for n in range(4)] + ["She <i>smiled</i>.[Nota: x]"]
        out = translate.translate("DeepSeek", texts, "en", "es", api_key="k", glossary=[["Subaru", "Subaru"]],
                                  context=[("Before", "Antes")])
        url, headers, body = fake.calls[0]
        assert out == ["ES:" + t for t in texts], out
        assert len(fake.calls) == 3 and url == "https://api.deepseek.com/chat/completions", fake.calls
        assert headers["Authorization"] == "Bearer k" and body["model"] == "deepseek-flash", (headers, body)
        system = body["messages"][0]["content"]
        assert "Subaru = Subaru" in system and "em dash" in system and "Before\n→ Antes" in body["messages"][1]["content"]
        assert "Line 1\n→ ES:Line 1" in fake.calls[2][2]["messages"][1]["content"], "la segunda mitad ve la primera"
        claude = FakeAI()
        translate._post = claude
        assert translate.translate("Claude", ["Hi"], "auto", "en", api_key="c") == ["ES:Hi"]
        assert claude.calls[0][1]["x-api-key"] == "c" and claude.calls[0][0].endswith("/v1/messages")
        assert "em dash" not in claude.calls[0][2]["system"]  # la raya es cosa del español
        assert translate._fix("[Nota: x]", "< I>Hola</ i>[Note: y]") == "<i>Hola</i>[Nota: y]"
        translate._post = lambda url, headers, body: {"choices": [{"message": {"content": "{}"}}]}
        try:
            translate.translate("OpenAI (ChatGPT)", ["Hi"], "en", "es", api_key="k")
            raise AssertionError("debía fallar")
        except translate.TranslateError as e:
            assert "no devolvió" in str(e), e
    finally:
        translate._post = original


def test_translate_google_deepl_and_errors():
    """Google: sin clave, por formulario. DeepL: clave «:fx» a la API gratuita, marcas como XML y contexto.
    401 da «la clave no es válida»; 429 se reintenta con espera y luego se rinde con un mensaje en español."""
    import io
    import urllib.error
    import urllib.parse
    from lnc.motor import translate

    saved = translate._form, translate._post, translate._sleep
    gets, posts, sleeps = [], [], []
    translate._form = lambda url, fields: gets.append((url, fields)) or [[["Hola ", "Hello "], ["mundo", "world"]]]
    translate._post = lambda url, headers, body: posts.append((url, headers, body)) or {
        "translations": [{"text": t.replace("Tom", "Tomás")} for t in body["text"]]}
    translate._sleep = sleeps.append
    try:
        assert translate.translate("Google (gratis, sin clave)", ["Hello world"], "auto", "es") == ["Hola mundo"]
        query = urllib.parse.parse_qs(urllib.parse.urlparse(gets[0][0]).query)
        assert query["sl"] == ["auto"] and query["tl"] == ["es"] and gets[0][1] == {"q": "Hello world"}, gets
        out = translate.translate("DeepL", ["Tom & <i>Jerry</i>"], "en", "pt", api_key="abc:fx",
                                  context=[("Prev", "Ant")])
        url, headers, body = posts[0]
        assert out == ["Tomás & <i>Jerry</i>"], out
        assert url == "https://api-free.deepl.com/v2/translate" and headers["Authorization"] == "DeepL-Auth-Key abc:fx"
        assert body["text"] == ["Tom &amp; <i>Jerry</i>"] and body["target_lang"] == "PT-BR", body
        assert body["source_lang"] == "EN" and body["context"] == "Prev" and body["tag_handling"] == "xml", body

        def fail(code):
            def call(url, headers, body):
                raise urllib.error.HTTPError(url, code, "x", {}, io.BytesIO(b"detalle"))
            return call

        for code, expected in ((401, "la clave no es válida"), (429, "Revisa la conexión"), (400, "error 400")):
            translate._post = fail(code)
            try:
                translate.translate("DeepL", ["Hi"], "en", "es", api_key="k")
                raise AssertionError("debía fallar")
            except translate.TranslateError as e:
                assert expected in str(e), (code, e)
        assert sleeps == [2, 4, 8], sleeps  # solo el 429 espera y reintenta
        try:
            translate.translate("Claude", ["Hi"], "en", "es")
            raise AssertionError("debía fallar")
        except translate.TranslateError as e:
            assert "Falta la clave de Claude" in str(e), e
    finally:
        translate._form, translate._post, translate._sleep = saved


def test_translate_gcloud_models_and_hints():
    """Google Cloud: API oficial por lotes con la clave en una cabecera, no en la URL. Google gratis con una página de captcha o sin
    respuesta: el aviso dice qué hacer. Un modelo que ya no existe se nombra, y «Buscar modelos» trae los de hoy."""
    import io
    import urllib.error
    from lnc.motor import translate

    saved = translate._get, translate._post, translate._sleep, translate._form
    posts, gets = [], []
    translate._post = lambda url, headers, body: posts.append((url, headers, body)) or {
        "data": {"translations": [{"translatedText": t.replace("Tom", "Tomás")} for t in body["q"]]}}
    translate._sleep = lambda s: None
    try:
        assert translate.translate("Google Cloud (clave)", ["Tom &amp; <i>Jerry</i>", "Hi"], "auto", "es",
                                   api_key="AIza") == ["Tomás &amp; <i>Jerry</i>", "Hi"]
        url, headers, body = posts[0]
        assert url.endswith("/language/translate/v2") and body["format"] == "html", (url, body)
        assert headers == {"X-Goog-Api-Key": "AIza"}, headers
        assert body["q"][0] == "Tom &amp;amp; <i>Jerry</i>" and "source" not in body and body["target"] == "es"
        assert translate.batches(["x"] * 150, "gcloud") == [list(range(100)), list(range(100, 150))]

        def captcha(url, headers=None):
            raise ValueError("<html>captcha</html>")

        def down(url, headers=None):
            raise urllib.error.HTTPError(url, 429, "x", {}, io.BytesIO(b""))

        for fake in (captcha, down, lambda url, headers=None: {"raro": 1}):
            translate._form = fake
            try:
                translate.translate("Google (gratis, sin clave)", ["Hi"], "en", "es")
                raise AssertionError("debía fallar")
            except translate.TranslateError as e:
                assert "Google Cloud, DeepL o una IA" in str(e), e

        def no_model(url, headers, body):
            raise urllib.error.HTTPError(url, 404, "x", {}, io.BytesIO(b'{"error": "The model `gpt-9` does not exist"}'))

        translate._post = no_model
        try:
            translate.translate("OpenAI (ChatGPT)", ["Hi"], "en", "es", api_key="k", model="gpt-9")
            raise AssertionError("debía fallar")
        except translate.TranslateError as e:
            assert "«gpt-9» no existe" in str(e) and "Buscar modelos" in str(e), e
        translate._get = lambda url, headers=None: gets.append((url, headers)) or {
            "data": [{"id": "models/gemini-x"}, {"id": "b"}, {"id": "a"}, {"id": "b"}]}
        assert translate.models("Gemini", "g") == ["a", "b", "gemini-x"]
        assert translate.models("Claude", "c") == ["a", "b", "gemini-x"]
        assert gets[0] == ("https://generativelanguage.googleapis.com/v1beta/openai/models", {"Authorization": "Bearer g"})
        assert gets[1][0] == "https://api.anthropic.com/v1/models" and gets[1][1]["x-api-key"] == "c", gets
        translate.models("Compatible con OpenAI (Ollama, LM Studio…)", "", "http://127.0.0.1:1234/v1/")
        assert gets[2] == ("http://127.0.0.1:1234/v1/models", {}), gets
    finally:
        translate._get, translate._post, translate._sleep, translate._form = saved


def test_translate_batches_and_dpapi():
    """Lotes por número de párrafos y letras; la clave API cifrada no se lee en claro y vuelve igual."""
    from lnc.motor import translate

    assert translate.batches(["a"] * 30, "google") == [list(range(25)), list(range(25, 30))]
    assert translate.batches(["x" * 5000, "y" * 5000, "z"], "openai") == [[0], [1, 2]]
    assert [len(b) for b in translate.batches(["w"] * 70, "openai")] == [40, 30]
    # El japonés crece al traducirse: pesa el triple y el lote lleva menos, para que la respuesta no se corte
    assert translate.batches(["あ" * 2000] * 3, "openai") == [[0], [1], [2]]
    assert translate.batches(["あ" * 2000] * 3, "deepl") == [[0, 1, 2]]
    secret = translate.protect("sk-secreta-ñ")
    assert secret and "sk-secreta" not in secret and translate.unprotect(secret) == "sk-secreta-ñ"
    assert translate.unprotect("no es base64 válido!") == "" and translate.protect("") == ""
    # Un blob corrupto (base64 válido pero no cifrado por DPAPI) devuelve vacío en vez de fallar
    assert translate.unprotect("YWJjZGVm") == ""


def test_translate_doubts_and_second_pass():
    """Una traducción dudosa (sin ¿, con comillas en vez de raya, sin traducir, cortada, sin el término del glosario,
    sin las cursivas) se nota; la IA la repasa una vez con el motivo y solo se cambia si queda mejor."""
    import json
    from lnc.motor import translate

    doubts = translate.doubts
    assert doubts("Where are you going?", "—¿Adónde vas?", "es") == []
    assert "apertura" in doubts("Where are you going?", "—Adónde vas?", "es")[0]
    assert "raya" in doubts('"Hello," she said.', '"Hola", dijo ella.', "es")[0]
    # Making Magic con DeepSeek: el original marca el diálogo con «» (la tipografía de la app) y un capítulo entero
    # salió con comillas mientras los demás iban con raya
    assert "raya" in doubts("«Hello,» she said.", "«Hola», dijo ella.", "es")[0]
    assert "even when" in translate.instructions("en", "es")
    assert doubts('"Hello," she said.', '"Hello," she said in English.', "en") == []
    assert "sin traducir" in doubts("He walked to the door.", "He walked to the door.", "es")[0]
    assert doubts("Subaru.", "Subaru.", "es") == []  # un nombre solo queda igual
    assert "original" in doubts("彼は言った。", "Él dijo 彼。", "es")[0]
    assert "corta" in doubts("x " * 60, "y", "es")[0] and "larga" in doubts("x " * 60, "y " * 200, "es")[0]
    assert doubts("彼は静かにドアを開けて、ゆっくりと部屋の中に入っていった。", "Abrió la puerta en silencio y entró "
                  "despacio en la habitación.", "es") == []
    assert "cursivas" in doubts("He <i>ran</i>.", "Corrió.", "es")[0] and doubts("He <i>ran</i>.", "<i>Corrió</i>.", "es") == []
    assert "Nota" in doubts("Hi.[Nota: a]", "Hola.", "es")[0]
    found = doubts("The Witch Cult came.", "La Secta de la Bruja llegó.", "es", [["Witch Cult", "Culto de la Bruja"]])
    assert found == ["el glosario pide «Culto de la Bruja» para «Witch Cult»"], found
    assert doubts("The Witches came.", "Las brujas llegaron.", "es", [["Witch", "Hechicera"]]) == []  # otra palabra
    # Witch vol. 1 con DeepSeek: el término concuerda en género y número, o lleva otro artículo, y está bien
    assert doubts("Enchanted Wings!", "¡Alas Encantadas!", "es", [["Enchanted", "Encantado"]]) == []
    assert doubts("Forget those Guugelheits.", "Olvida a esos Guugelheit.", "es", [["Guugelheits", "los Guugelheit"]]) == []
    assert doubts("Enchanted Wings!", "¡Alas Mágicas!", "es", [["Enchanted", "Encantado"]]) != []

    calls = []

    def fake(url, headers, body):
        user = body["messages"][-1]["content"]
        calls.append(user)
        data = json.loads(user[user.index("Paragraphs:") + len("Paragraphs:"):])
        fixed = "previous translation" in user
        out = {n: ("—¿" if fixed else "—") + t for n, t in data.items()}
        return {"choices": [{"message": {"content": json.dumps(out)}}]}

    original = translate._post
    translate._post = fake
    try:
        out = translate.translate("DeepSeek", ["Bien.", "Vienes?", "Claro."], "en", "es", api_key="k")
        assert out == ["—Bien.", "—¿Vienes?", "—Claro."], out
        assert len(calls) == 2 and "1: falta el signo de apertura" in calls[1] and '"1": "Vienes?"' in calls[1], calls
        assert "Bien." not in calls[1].split("Paragraphs:")[1], "solo se repasa el dudoso"
        # Si el repaso no mejora, queda la primera y no se pide más
        translate._post = lambda url, headers, body: calls.append(1) or fake(url, headers, {"messages": [
            {"content": body["messages"][-1]["content"].replace("previous translation", "")}]})
        del calls[:]
        assert translate.translate("DeepSeek", ["Vienes?"], "en", "es", api_key="k") == ["—Vienes?"]
        assert calls.count(1) == 2, calls
    finally:
        translate._post = original


def test_translate_inconsistent_terms():
    """Un término del original traducido de dos formas sale con cada forma y sus párrafos; un nombre que no se
    traduce, un plural o una mayúscula distinta y un término dentro de otro más largo no son incoherencias."""
    from lnc.motor import translate

    pairs = [(f"a{n}", f"Then the Witch Cult attacked village {n}.", f"Entonces el Culto de la Bruja atacó la aldea {n}.")
             for n in range(8)]
    pairs += [(f"b{n}", f"Nobody saw the Witch Cult near gate {n}.", f"Nadie vio a la Secta de la Bruja junto al portón {n}.")
              for n in range(3)]
    pairs += [(f"c{n}", f"Later Subaru ran to house {n}.", f"Después Subaru corrió a la casa {n}.") for n in range(6)]
    pairs += [(f"d{n}", f"He feared the Witch on day {n}.", f"Temía a la Bruja el día {n}.") for n in range(4)]
    pairs += [(f"e{n}", f"All the Knights left on night {n}.", f"Todos los {'caballeros' if n % 2 else 'Caballero'} "
               f"se fueron la noche {n}.") for n in range(4)]
    found = dict(translate.inconsistent(pairs))
    assert list(found) == ["Witch Cult"], found
    forms = found["Witch Cult"]
    assert [(f, len(keys)) for f, keys in forms] == [("Culto de la Bruja", 8), ("Secta de la Bruja", 3)], forms
    assert forms[1][1] == ["b0", "b1", "b2"]
    assert translate.inconsistent(pairs[:8]) == []  # una sola forma
    # El glosario también da términos, aunque empiecen frase o vayan en minúscula
    ends = ["fluye por el río", "llena la sala", "arde en su mano", "se agota pronto", "vuelve despacio", "brilla hoy"]
    low = [(f"g{n}", f"mana does thing number {n}.", f"El {'maná' if n < 3 else 'poder mágico'} {end}.")
           for n, end in enumerate(ends)]  # frases distintas, como en un libro: solo el término se repite
    assert translate.inconsistent(low) == []
    assert [t for t, _ in translate.inconsistent(low, [["mana", "maná"]])] == ["mana"]


def test_translate_quality_of_translations():
    """Los avisos de texto del informe de calidad, sobre las traducciones: un signo sin pareja o inglés sin traducir
    salen con la clave de su párrafo; los de estructura (número suelto, línea repetida, párrafo partido) no."""
    from lnc.motor import translate

    pairs = [("a", "—¿Adónde vas?"), ("b", "Abrió la puerta (y no la cerró."), ("c", "1234"),
             ("d", "empieza en minúscula."), ("e", "He walked to the door and then he was gone with the wind."),
             ("f", "Cartel"), ("g", "Cartel"), ("h", "Cartel"), ("i", "Dijo <i>hola</i> sin más.[Nota: un saludo]")]
    found = translate.quality(pairs)
    assert set(found) == {"b", "e"}, found
    assert found["b"][0][0] == "Signo sin pareja" and found["e"][0][0] == "Texto sin traducir", found
    assert "e" not in translate.quality(pairs, lang="en")
    assert translate.quality([]) == {}


def test_translate_review():
    """La IA revisora recibe cada original con su traducción, el glosario y la ficha, y solo cuenta lo que marca con
    una corrección distinta de lo que hay; la corrección conserva las marcas. Una respuesta rota parte el lote, y
    con un solo párrafo se da por no revisado. Un motor que no es IA no revisa."""
    import json
    from lnc.motor import translate

    calls, replies = [], []

    def fake(url, headers, body):
        calls.append(body["messages"])
        reply = replies.pop(0) if replies else {}
        return {"choices": [{"message": {"content": reply if isinstance(reply, str) else json.dumps(reply)}}]}

    pairs = [("He ran.", "Corrió."), ("She fell. Then she cried.", "Ella se cayó."), ("He <i>ran</i> away.", "Huyó.")]
    original = translate._post
    translate._post = fake
    try:
        replies.append({"2": {"problem": "Omite  la segunda frase.", "fix": "Ella se cayó. Luego lloró."}})
        out = translate.review("DeepSeek", pairs, "en", "es", api_key="k", glossary=[["Witch", "Bruja"]],
                               style={"notes": "Emilia: chica, formal"})
        assert out == [None, {"problem": "Omite la segunda frase.", "fix": "Ella se cayó. Luego lloró."}, None], out
        system, user = calls[0][0]["content"], calls[0][1]["content"]
        assert "Witch = Bruja" in system and "Emilia: chica, formal" in system and "editor" in system
        # Making Magic: «los larguísimos anales de este mundo alterno» no se entiende; la revisión lo marca y la
        # traducción pide palabras de todos los días
        assert "bookish" in system and "everyday words" in translate.instructions("en", "es")
        sent = json.loads(user[user.index("Paragraphs:") + len("Paragraphs:"):])
        assert sent["2"] == {"source": "She fell. Then she cried.", "translation": "Ella se cayó."}, sent
        # Lo que no sirve se ignora: número que no existe, sin corrección, corrección igual a lo que hay
        replies.append({"9": {"problem": "x", "fix": "y"}, "1": {"problem": "sin arreglo"},
                        "2": {"problem": "igual", "fix": " Ella se  cayó. "}, "3": "mal"})
        assert translate.review("DeepSeek", pairs, "en", "es", api_key="k") == [None, None, None]
        # Las marcas de la corrección, arregladas como las de una traducción
        replies.append({"3": {"fix": "< i>Huyó</ I> lejos."}})
        out = translate.review("DeepSeek", pairs, "en", "es", api_key="k")
        assert out[2] == {"problem": "La IA propone otra traducción.", "fix": "<i>Huyó</i> lejos."}, out
        # Respuesta rota: el lote se parte; lo que sigue sin entenderse queda sin revisar
        del calls[:]
        replies[:] = ["no es JSON", "tampoco", {"1": {"problem": "Falta el sujeto.", "fix": "Él huyó."}}]
        out = translate.review("DeepSeek", pairs[:1] + pairs[2:], "en", "es", api_key="k")
        assert out == [False, {"problem": "Falta el sujeto.", "fix": "Él huyó."}] and len(calls) == 3, (out, len(calls))
        try:
            translate.review("Google (gratis, sin clave)", pairs, "en", "es")
            assert False, "Google no revisa"
        except translate.TranslateError as e:
            assert "Solo una IA" in str(e)
    finally:
        translate._post = original


def test_translate_style_chapter_and_rejected_params():
    """La instrucción lleva la variante del español, los honoríficos, la ficha de personajes y las correcciones a
    mano como ejemplo; el capítulo entero va al final de la instrucción (en Claude, marcado para la caché) salvo que
    quepa en el lote. Una API que rechaza «temperature» o «response_format» se usa sin ellos y no se le repiten."""
    import io
    import urllib.error
    from lnc.motor import translate

    style = {"variant": "es-419", "honorifics": False, "notes": "Emilia: chica, formal",
             "examples": [("Good morning.", "—Buenos días.")]}
    text = translate.instructions("en", "es", [["Witch", "Bruja"]], style)
    assert "Latin American" in text and "Do not keep Japanese honorifics" in text and "vosotros" in text, text
    assert "Emilia: chica, formal" in text and "Good morning.\n→ —Buenos días." in text and "Witch = Bruja" in text
    plain = translate.instructions("en", "es")
    assert "Keep Japanese honorifics" in plain and "Latin American" not in plain and "gender" in plain, plain
    assert "European Spanish" in translate.instructions("en", "es", style={"variant": "es-ES"})
    assert "European Spanish" not in translate.instructions("es", "en", style={"variant": "es-ES"})

    fake, original = FakeAI(), translate._post
    translate._post = fake
    chapter = "\n".join(f"Chapter line {n}" for n in range(40))
    try:
        translate.translate("DeepSeek", ["Chapter line 3"], "en", "es", api_key="k", style=style | {"chapter": chapter})
        body = fake.calls[0][2]
        system = body["messages"][0]["content"]
        assert system.endswith(chapter) and "only as context" in system and "Emilia" in system, system[-300:]
        assert body["response_format"] == {"type": "json_object"} and body["temperature"] == 0.3, body
        translate.translate("Claude", ["Chapter line 3"], "en", "es", api_key="k", style={"chapter": chapter})
        body = fake.calls[1][2]
        assert body["system"][1]["cache_control"] == {"type": "ephemeral"} and body["system"][1]["text"].endswith(chapter)
        assert "response_format" not in body and "em dash" in body["system"][0]["text"], body
        translate.translate("DeepSeek", ["Uno", "Dos"], "en", "es", api_key="k", style={"chapter": "Uno\nDos"})
        assert "only as context" not in fake.calls[2][2]["messages"][0]["content"], "el capítulo ya iba en el lote"
        long = translate.translate("DeepSeek", ["Uno"], "en", "es", api_key="k",
                                   style={"chapter": "x" * (translate.CHAPTER + 1)})
        assert long == ["ES:Uno"] and "only as context" not in fake.calls[3][2]["messages"][0]["content"]

        seen = []

        def picky(url, headers, body):
            seen.append(sorted(k for k in ("temperature", "response_format") if k in body))
            for name in ("temperature", "response_format"):
                if name in body:
                    raise urllib.error.HTTPError(url, 400, "x", {}, io.BytesIO(
                        f'{{"error": "Unsupported parameter: {name}"}}'.encode()))
            return fake(url, headers, body)

        translate._post = picky
        assert translate.translate("OpenAI (ChatGPT)", ["Hi"], "en", "es", api_key="k", model="o9") == ["ES:Hi"]
        assert translate.translate("OpenAI (ChatGPT)", ["Hi"], "en", "es", api_key="k", model="o9") == ["ES:Hi"]
        assert seen == [["response_format", "temperature"], ["response_format"], [], []], seen
    finally:
        translate._post = original


def test_translate_google_lines_retry_after_and_propose():
    """Google gratis: varios párrafos en una petición, uno por línea; si devuelve otras líneas, de uno en uno. Un 429
    con «Retry-After» espera lo que dice el servidor. «Proponer con la IA» devuelve glosario y personajes limpios."""
    import io
    import json
    import urllib.error
    from lnc.motor import translate

    saved = translate._form, translate._post, translate._sleep
    asked, sleeps = [], []
    translate._sleep = sleeps.append
    try:
        translate._form = lambda url, fields: asked.append(fields["q"]) or [[[
            "\n".join("ES:" + line for line in fields["q"].split("\n")), ""]]]
        assert translate.translate("Google (gratis, sin clave)", ["One", "Two", "Three"], "en", "es") == [
            "ES:One", "ES:Two", "ES:Three"]
        assert asked == ["One\nTwo\nThree"], asked
        del asked[:]
        translate._form = lambda url, fields: asked.append(fields["q"]) or [[["ES:" + fields["q"].replace("\n", " "), ""]]]
        assert translate.translate("Google (gratis, sin clave)", ["One", "Two"], "en", "es") == ["ES:One", "ES:Two"]
        assert asked == ["One\nTwo", "One", "Two"], asked

        fake, tries = FakeAI(), []

        def busy(url, headers, body):
            tries.append(1)
            if len(tries) == 1:
                raise urllib.error.HTTPError(url, 429, "x", {"Retry-After": "7"}, io.BytesIO(b""))
            return fake(url, headers, body)

        translate._post = busy
        assert translate.translate("DeepSeek", ["Hi"], "en", "es", api_key="k") == ["ES:Hi"] and sleeps == [7], sleeps

        reply = {"glossary": {"Witch Cult": "Culto de la Bruja", "": "x", "Roswaal": 3, "Dress": "Vestido",
                              "Elmina": "Elmina"},
                 "characters": {"Emilia": "chica, formal;\n trata de usted a todos"}}
        posts = []
        translate._post = lambda url, headers, body: posts.append(body) or {
            "choices": [{"message": {"content": "```json\n" + json.dumps(reply) + "\n```"}}]}
        terms, people = translate.propose("DeepSeek", "Emilia met the Witch Cult.", "en", "es", api_key="k",
                                          names=["Emilia", "Roswaal"], text="Her dress. Elmina came. Dress: G")
        assert terms == [["Witch Cult", "Culto de la Bruja"], ["Elmina", "Elmina"]] and people == ["Emilia: chica, formal; trata de usted a todos"]
        assert "Emilia, Roswaal" in posts[0]["messages"][1]["content"] and "JSON" in posts[0]["messages"][0]["content"]
        # Making Magic: «Lady Witch» salía «Dama Bruja»; los tratamientos, como los dice un lector en español
        assert "Señorita" in posts[0]["messages"][0]["content"], posts[0]["messages"][0]["content"]
        try:
            translate.propose("DeepL", "x", "en", "es", api_key="k")
            raise AssertionError("debía fallar")
        except translate.TranslateError as e:
            assert "solo los puede proponer una IA" in str(e), e
    finally:
        translate._form, translate._post, translate._sleep = saved


def wait_translation(root, win, seconds=10):
    import time
    end = time.time() + seconds
    while win.parts["work"]["thread"] is not None and time.time() < end:
        root.update()
        time.sleep(0.02)
    assert win.parts["work"]["thread"] is None, "la traducción no terminó"


def test_window_translate_apply_and_undo():
    """«Traducir…»: la IA traduce el libro entero, un párrafo se corrige a mano, «Aplicar al libro» cambia el texto
    con una versión de antes, los títulos siguen con su tipo y el idioma pasa al destino; Ctrl+Z lo deshace. La
    clave queda cifrada en las preferencias y lo traducido, guardado para la próxima vez."""
    from lnc.ventana import app
    from lnc.ventana import translation
    from lnc.motor import translate
    from lnc.ventana import versions

    root, window = versioned_window()
    translation.path(window.pdf).unlink(missing_ok=True)
    kinds = [window.tree.set(i, "inc") for i in window.tree.get_children()]
    original = translate._post
    translate._post = fake = FakeAI()
    window.tr_glossary = [["Inicio", "Inicio"]]
    try:
        win = window.translate_book()
        parts = win.parts
        parts["engine"].setCurrentIndex(parts["engine"].findText("DeepSeek"))
        parts["engine"].activated.emit(parts["engine"].currentIndex())
        parts["key"].setText("sk-prueba")
        parts["dst"].setCurrentIndex(parts["dst"].findData("en"))
        parts["src"].setCurrentIndex(parts["src"].findData("es"))
        parts["run"]()
        wait_translation(root, win)
        assert "Inicio = Inicio" in fake.calls[0][2]["messages"][0]["content"], "el glosario no llegó a la IA"
        assert window.review_state()["tr_glossary"] == [["Inicio", "Inicio"]]
        table = parts["table"]
        states = {table.set(i, "state") for i in table.get_children()}
        assert states == {"Traducido"}, states
        row = next(i for i in table.get_children() if "fin del primer parrafo" in table.set(i, "orig"))
        table.selection_set(row)
        root.update()
        parts["translation"].setPlainText("Corregido <i>a mano</i>.")
        parts["apply"]()
        text = book_text(window)
        assert "ES:" in text and "Corregido a mano." in text and "fin del primer parrafo" not in text, text
        assert [window.tree.set(i, "inc") for i in window.tree.get_children()] == kinds
        assert window.tree.set(first_title(window), "title").startswith("ES:"), "el título de la lista no cambió"
        assert window.lang_var.get() == "en" and versions.load(window.pdf)[0][-1]["name"] == "Antes de traducir"
        assert {table.set(i, "state") for i in table.get_children()} == {"Aplicado"}
        saved = translation.read(window.pdf)
        assert saved["dst"] == "en" and any(v["hand"] and "a mano" in v["text"] for v in saved["done"].values())
        window.undo()
        assert "fin del primer parrafo" in book_text(window) and "ES:" not in book_text(window)
        parts["close"]()
        secret = window.settings["translate"]["keys"]["DeepSeek"]
        assert "sk-prueba" not in secret and translate.unprotect(secret) == "sk-prueba", secret
        again = window.translate_book()  # al volver, lo traducido sigue ahí: no se paga dos veces
        rows = again.parts["table"]
        found = [(rows.set(i, "state"), rows.set(i, "orig")) for i in rows.get_children()]
        assert {s for s, _ in found} == {"Traducido", "A mano"}, found
        again.parts["close"]()
    finally:
        translate._post = original
        window.close()


def test_window_glossary_proposal_updates_known_characters():
    """En el tomo 2 y siguientes, «Proponer con la IA» le pasa las notas que ya hay y amplía la de un personaje cuando el
    tomo cuenta algo nuevo de él (antes se saltaba a los conocidos). La nota ampliada sale en cursiva con la anterior
    en el tooltip; una igual a la que hay no cuenta; nada se guarda sin «Aceptar»."""
    import json
    import time
    from lnc.ventana import app
    from lnc.ventana import translation
    from lnc.motor import translate

    root, window = versioned_window()
    translation.path(window.pdf).unlink(missing_ok=True)
    original, asked = translate._post, []
    reply = {"glossary": {}, "characters": {"Teto": "chica alegre; en este tomo se vuelve la escolta de la bruja",
                                            "Beretta": "sirvienta, formal", "Liriel": "diosa, de tú"}}
    translate._post = lambda url, headers, body: asked.append(body) or {
        "choices": [{"message": {"content": json.dumps(reply)}}]}
    try:
        win = window.translate_book()
        parts = win.parts
        parts["engine"].setCurrentIndex(parts["engine"].findText("DeepSeek"))
        parts["engine"].activated.emit(parts["engine"].currentIndex())
        parts["key"].setText("k")
        parts["glossary"]()
        box = win.glossary_box
        box["add_person"]("Teto", "chica alegre")
        box["add_person"]("Liriel", "diosa, de tú")
        box["suggest"]()
        end = time.time() + 5
        while "Beretta" not in box["notes"]() and time.time() < end:
            root.update()
            time.sleep(0.02)
        item, same = box["people"].item(0, 1), box["people"].item(1, 1)
        got = (item.text(), item.font().italic(), item.toolTip(), same.font().italic(), box["note"].text())
        saved = window.tr_notes
        box["accept"]()
        accepted = window.tr_notes
    finally:
        translate._post = original
        root.destroy()
    sent = asked[0]["messages"][1]["content"]
    assert "Teto: chica alegre" in sent and "Liriel: diosa, de tú" in sent, sent
    assert got[0] == "chica alegre; en este tomo se vuelve la escolta de la bruja" and got[1] and not got[3], got
    assert "chica alegre" in got[2] and "1 personaje nuevo" in got[4] and "1 nota ampliada" in got[4], got
    assert "escolta" not in saved and "Teto: chica alegre; en este tomo se vuelve la escolta" in accepted, accepted


def test_window_translate_chapters_style_and_doubts():
    """Cada capítulo se traduce por su cuenta, viendo su capítulo entero y no el de otro; «Glosario y estilo…» guarda
    la ficha de personajes con la serie y la variante en las preferencias, y «Proponer con la IA» rellena las dos
    cajas. Lo corregido a mano va de ejemplo, y una traducción que la IA deja mal queda «Dudoso» con su motivo."""
    import json
    import threading
    from PySide6.QtWidgets import QPushButton
    import time
    from lnc.ventana import app
    from lnc.ventana import translation
    from lnc.motor import translate

    root, window = versioned_window()
    translation.path(window.pdf).unlink(missing_ok=True)
    original = translate._post
    translate._post = fake = FakeAI()
    try:
        win = window.translate_book()
        parts = win.parts
        parts["engine"].setCurrentIndex(parts["engine"].findText("DeepSeek"))
        parts["engine"].activated.emit(parts["engine"].currentIndex())
        parts["key"].setText("k")
        parts["src"].setCurrentIndex(parts["src"].findData("es"))
        parts["dst"].setCurrentIndex(parts["dst"].findData("en"))
        # Un libro largo se lee en cuatro trozos a la vez (la ventana lo toma al abrirse)
        window.book.blocks.append(convert.Block("p", 1, "Texto largo del libro. " * 2000))
        parts["glossary"]()
        box = win.glossary_box
        box["add_person"]("Emilia", "chica, formal")
        box["general"].setPlainText("Tono ligero")
        box["add_term"]("Witch", "Bruja")
        assert box["tabs"].tabText(0) == "Glosario (1)" and box["tabs"].tabText(1) == "Personajes (1)"
        box["variant"].setCurrentIndex(box["variant"].findData("es-419"))
        box["honorifics"].setChecked(False)
        reply = {"glossary": {"Culto": "Cult"}, "characters": {"Subaru": "chico, informal"}}
        gate, asked = threading.Event(), []
        translate._post = lambda url, headers, body: asked.append(body) or gate.wait(10) and {
            "choices": [{"message": {"content": json.dumps(reply)}}]}
        # Un libro largo se lee en cuatro trozos a la vez; mientras, el botón y la nota dicen cuánto va
        box["suggest"]()
        end = time.time() + 5
        while len(asked) < 4 and time.time() < end:
            root.update()
            time.sleep(0.02)
        window.book.blocks.pop()
        root.update()
        time.sleep(0.25)
        root.update()
        buttons = [b.text() for b in box["box"].findChildren(QPushButton)]
        assert len(asked) == 4 and "Leyendo el libro… 0 de 4" in buttons and "Van " in box["note"].text(), (
            len(asked), buttons, box["note"].text())
        gate.set()
        end = time.time() + 5
        while "Subaru" not in box["notes"]() and time.time() < end:
            root.update()
            time.sleep(0.02)
        assert box["notes"]() == "Tono ligero\nEmilia: chica, formal\nSubaru: chico, informal", box["notes"]()
        assert ["Culto", "Cult"] in box["pairs"]() and "1 término nuevo y 1 personaje nuevo" in box["note"].text()
        assert box["terms"].item(1, 2).text() == "0 veces" and box["tabs"].tabText(0) == "Glosario (2)"
        box["terms"].selectAll()  # la IA de pega no aplica el glosario: sin él no hay dudosos
        next(b for b in box["box"].findChildren(QPushButton) if b.text() == "Quitar" and b.isVisible()).click()
        assert box["pairs"]() == [] and box["tabs"].tabText(0) == "Glosario (0)", box["pairs"]()
        box["accept"]()
        translate._post = fake
        assert window.review_state()["tr_notes"] == "Tono ligero\nEmilia: chica, formal\nSubaru: chico, informal"
        assert "tr_notes" in app.INHERITED and window.settings["translate"]["variant"] == "es-419"
        assert window.settings["translate"]["honorifics"] is False

        table = parts["table"]
        row = next(i for i in table.get_children() if "fin del primer parrafo" in table.set(i, "orig"))
        table.selection_set(row)
        root.update()
        parts["translation"].setPlainText("Corrected by hand, as the editor wants it.")
        parts["run"]()
        wait_translation(root, win)
        sections = [s for s in window.translation_sections()
                    if translate.units(window.book, s[0], s[1])]
        assert len(sections) >= 2 and len(fake.calls) >= len(sections) - 1, (len(sections), len(fake.calls))
        systems = [body["messages"][0]["content"] for _, _, body in fake.calls]
        assert all("Subaru: chico, informal" in s and "Do not keep Japanese honorifics" in s for s in systems)
        assert all("Corrected by hand, as the editor wants it." in s for s in systems), "falta el ejemplo a mano"
        with_chapter = [s.split("only as context")[1] for s in systems if "only as context" in s]
        for _, _, body in fake.calls:  # el capítulo que acompaña a un lote es el suyo
            system, user = body["messages"][0]["content"], body["messages"][1]["content"]
            if "only as context" in system:
                first = json.loads(user[user.index("Paragraphs:") + len("Paragraphs:"):])["1"]
                assert first in system.split("only as context")[1], first
        assert table.set(row, "state") == "A mano" and {table.set(i, "state") for i in table.get_children()} == {
            "Traducido", "A mano"}, with_chapter

        # Una traducción sin el término del glosario: «Dudoso», y al elegirla se dice por qué
        other = next(i for i in table.get_children() if table.set(i, "state") == "Traducido")
        word = next(w for w in table.set(other, "orig").split() if len(w) > 3 and w.isalpha())
        window.tr_glossary = [[word, "Zzyzx"]]
        parts["merge"]({win.parts["done"] and next(k for k, v in parts["done"].items() if not v["hand"]
                                                    and v["text"] == table.set(other, "trans")): table.set(other, "trans")})
        assert table.set(other, "state") == "Dudoso", table.set(other, "state")
        table.selection_set(other)
        root.update()
        assert "Dudoso: el glosario pide «Zzyzx»" in parts["status"].text(), parts["status"].text()
        assert parts["doubt"].text().startswith("▲ Dudoso: el glosario pide «Zzyzx»"), parts["doubt"].text()

        # Filtros con su cuenta, buscador y «Anterior/Siguiente» entre lo que se ve
        chips, total = parts["chips"], len(table.get_children())
        visible = lambda: [i for i in table.get_children() if not table.rows[i].isHidden()]
        assert chips["all"].text() == f"Todos ({total})" and chips["Dudoso"].text() == "Dudosos (1)", chips["Dudoso"].text()
        assert chips["A mano"].text() == "A mano (1)" and chips["done"].text() == f"Traducidos ({total - 2})"
        chips["Dudoso"].click()
        assert visible() == [other], visible()
        chips["all"].click()
        parts["search"].setText("fin del primer")
        assert visible() == [row], visible()
        parts["search"].clear()
        table.selection_set(row)
        root.update()
        parts["step"](1)
        root.update()
        assert table.selection() == (table.get_children()[table.get_children().index(row) + 1],), table.selection()
        assert not parts["progress"].isVisible()
        parts["close"]()
    finally:
        translate._post = original
        window.close()


def test_window_translate_coherence():
    """«Coherencia…»: un término traducido de dos formas sale con ellas; al elegir una entra en el glosario de la
    serie y la lista deja a la vista, elegidos, los párrafos con la otra. Sin nada incoherente, lo dice."""
    from lnc.ventana import app
    from lnc.ventana import translation
    from lnc.motor import translate

    root, window = versioned_window()
    translation.path(window.pdf).unlink(missing_ok=True)
    texts = {f"Then the Witch Cult attacked village {n}.": f"Entonces el Culto de la Bruja atacó la aldea {n}."
             for n in range(5)}
    texts |= {f"Nobody saw the Witch Cult near gate {n}.": f"Nadie vio a la Secta de la Bruja junto al portón {n}."
              for n in range(2)}
    window.book.blocks += [convert.Block("p", 1, t) for t in texts]
    infos, saved_info = [], app.messagebox.showinfo
    app.messagebox.showinfo = lambda title, message, **_: infos.append(message)
    try:
        win = window.translate_book()
        parts = win.parts
        table, chips = parts["table"], parts["chips"]
        parts["coherence"]()
        assert infos and "nada traducido" in infos[-1], infos
        parts["merge"]({translate.key(a): b for a, b in texts.items()})
        parts["coherence"]()
        box = win.coherence_box
        assert [box["table"].set(i, "term") for i in box["table"].get_children()] == ["Witch Cult"]
        assert "«Culto de la Bruja» 5 · «Secta de la Bruja» 2" in box["table"].set("0", "forms")
        assert [box["forms"].itemText(n) for n in range(box["forms"].count())] == ["Culto de la Bruja",
                                                                                   "Secta de la Bruja"]
        box["use"]()
        assert window.tr_glossary == [["Witch Cult", "Culto de la Bruja"]], window.tr_glossary
        assert window.review_state()["tr_glossary"] == [["Witch Cult", "Culto de la Bruja"]]
        visible = [i for i in table.get_children() if not table.rows[i].isHidden()]
        assert [table.set(i, "orig") for i in visible] == [t for t in texts if "gate" in t], visible
        assert set(table.selection()) == set(visible) and "2 párrafos" in parts["status"].text(), parts["status"].text()
        # El glosario ya pide la forma elegida: los otros quedan «Dudoso», listos para «Retraducir selección»
        assert {table.set(i, "state") for i in visible} == {"Dudoso"}
        chips["all"].click()
        assert not any(item.isHidden() for item in table.rows.values())
        del infos[:]
        parts["done"].clear()
        parts["merge"]({translate.key(a): b.replace("Secta", "Culto") for a, b in texts.items()})
        parts["coherence"]()
        assert infos and "varias formas" in infos[-1], infos
        parts["close"]()
    finally:
        app.messagebox.showinfo = saved_info
        window.close()


def test_window_translate_spanish_warnings():
    """Con destino español, cada traducción lleva sus avisos del informe de calidad y las palabras que no están en
    el diccionario: la tarjeta dice cuántos, el filtro «Con avisos» las junta y al elegirla se leen. Una palabra
    añadida al diccionario de la serie deja de avisar. Con otro destino no hay avisos."""
    import time
    from lnc.ventana import app
    from lnc.editor import editor
    from lnc.ventana import translation
    from lnc.motor import translate

    root, window = versioned_window()
    translation.path(window.pdf).unlink(missing_ok=True)
    window.book.blocks += [convert.Block("p", 1, "He opened the door and did not close it."),
                           convert.Block("p", 1, "She wrote a single wrong word in the letter.")]
    started, saved_spell = [], editor.start_spell_process
    editor.start_spell_process = lambda: started.append(1)  # sin el proceso real: lo que diría se pone a mano
    try:
        win = window.translate_book()
        parts = win.parts
        table, chips = parts["table"], parts["chips"]
        assert parts["dst"].currentData() == "es"
        bad, typo = (next(i for i in table.get_children() if word in table.set(i, "orig")) for word in ("door", "letter"))
        parts["merge"]({translate.key(table.set(bad, "orig")): "Abrió la puerta (y no la cerró.",
                        translate.key(table.set(typo, "orig")): "Escribió una sola palbra mal en la carta."})
        parts["check"](later=False)
        assert started, "con traducciones al español, la ortografía arranca"
        assert table.rows[bad].data(2, translation.WARN_ROLE) == 1 and table.rows[typo].data(2, translation.WARN_ROLE) is None
        assert chips["warn"].text() == "Con avisos (1)", chips["warn"].text()
        chips["warn"].click()
        assert [i for i in table.get_children() if not table.rows[i].isHidden()] == [bad]
        chips["all"].click()
        table.selection_set(bad)
        root.update()
        assert "▲ Signo sin pareja" in parts["doubt"].text(), parts["doubt"].text()
        # Lo que dice el proceso de ortografía: la palabra se subraya y la fila avisa
        parts["spell"]["unknown"].add("palbra")
        parts["check"](later=False)
        assert parts["look"].unknown == {"palbra"} and table.rows[typo].data(2, translation.WARN_ROLE) == 1
        assert parts["warnings"][translate.key(table.set(typo, "orig"))] == ["No está en el diccionario: «palbra»"]
        assert chips["warn"].text() == "Con avisos (2)"
        parts["add_word"]("palbra")
        assert "palbra" in window.words and table.rows[typo].data(2, translation.WARN_ROLE) is None
        assert parts["look"].unknown == set() and chips["warn"].text() == "Con avisos (1)"
        # Corregida a mano, el aviso se va (el informe nuevo llega del hilo)
        parts["translation"].setPlainText("Abrió la puerta y no la cerró.")
        table.selection_set(typo)
        end = time.time() + 5
        while table.rows[bad].data(2, translation.WARN_ROLE) and time.time() < end:
            root.update()
            time.sleep(0.02)
        assert table.rows[bad].data(2, translation.WARN_ROLE) is None and chips["warn"].text() == "Con avisos (0)"
        # A otro idioma, el español no opina
        parts["translation"].setPlainText("Escribió (una sola palabra mal en la carta.")
        parts["dst"].setCurrentIndex(parts["dst"].findData("en"))
        parts["dst"].activated.emit(parts["dst"].currentIndex())
        assert not parts["warnings"] and chips["warn"].text() == "Con avisos (0)"
        parts["close"]()
    finally:
        editor.start_spell_process = saved_spell
        window.close()


def write_volume(folder, name, series, volume, done):
    """Un tomo ya traducido, como lo deja la app: su revisión (serie y volumen) y su archivo de traducción."""
    import json
    folder.mkdir(parents=True, exist_ok=True)
    pdf = folder / f"{name}.pdf"
    (folder / f"{name}.lnepub.json").write_text(json.dumps({"series": series, "volume": volume}), encoding="utf-8")
    (folder / f"{name}.lnepub.traduccion.json").write_text(
        json.dumps({"src": "en", "dst": "es", "done": done}, ensure_ascii=False), encoding="utf-8")
    return pdf


def test_translation_memory_of_series():
    """Lo traducido en otros tomos de la serie se encuentra en la misma carpeta y, apuntado al guardar, en cualquier
    otra; lo corregido a mano gana; un tomo de otra serie, uno borrado o un archivo roto no estorban, y sin serie no
    se lee ni se apunta nada. Un párrafo casi igual a uno de la memoria se reconoce; uno corto o distinto, no."""
    import os
    from time import time_ns
    from lnc.ventana import app
    from lnc.util import sidefiles
    from lnc.ventana import translation
    from lnc.motor import translate

    saved_settings = sidefiles.SETTINGS
    sidefiles.SETTINGS = TMP / f"ajustes-{time_ns()}.json"
    try:
        here, there = TMP / f"memoria-{time_ns()}", TMP / f"memoria-otra-{time_ns()}"
        entry = lambda text, hand=False: {"text": text, "hand": hand, "source": "Original of " + text}
        own = write_volume(here, "Serie 03", "Mi Serie", "3", {"k1": entry("propia")})
        write_volume(here, "Serie 01", "mi serie", "1", {"k1": entry("uno"), "k2": entry("dos a mano", True)})
        write_volume(here, "Otra 01", "Otra Serie", "1", {"k1": entry("ajena"), "k9": entry("ajena")})
        (here / "Rota.lnepub.json").write_text('{"series": "Mi Serie"}', encoding="utf-8")
        (here / "Rota.lnepub.traduccion.json").write_text("{esto no es JSON", encoding="utf-8")
        far = write_volume(there, "Serie 02", "Mi Serie", "2", {"k2": entry("dos nueva"), "k3": entry("tres")})
        os.utime(far.with_name("Serie 02.lnepub.traduccion.json"), (2_000_000_000, 2_000_000_000))  # el más reciente

        memory = translation.series_memory(own, "Mi Serie")
        assert {k: (v["text"], v["volume"]) for k, v in memory.items()} == {"k1": ("uno", "1"), "k2": ("dos a mano", "1")}
        assert memory["k1"]["source"] == "Original of uno" and memory["k1"]["dst"] == "es"
        translation.remember_series(far, "Mi Serie")
        translation.remember_series(far, "Mi Serie")  # dos veces, una sola ruta
        assert len(translation.memory_index()["mi serie"]) == 1
        memory = translation.series_memory(own, " mi serie ")
        assert {k: (v["text"], v["volume"]) for k, v in memory.items()} == {
            "k1": ("uno", "1"), "k2": ("dos a mano", "1"), "k3": ("tres", "2")}, memory
        far.with_name("Serie 02.lnepub.traduccion.json").unlink()
        assert set(translation.series_memory(own, "Mi Serie")) == {"k1", "k2"} and translation.memory_index()["mi serie"] == []
        assert translation.series_memory(own, "") == {} and translation.series_memory(own, "Nadie") == {}
        translation.remember_series(own, "  ")
        assert "" not in translation.memory_index()
    finally:
        sidefiles.SETTINGS = saved_settings

    old = "The knight drew his sword and looked at the dragon without any fear."
    sources = [old, "Something completely different that shares almost nothing with it.", "Short."]
    found = translate.similar("The knight drew her sword and looked at the dragon without fear.", sources)
    assert found and found[0] == old and 0.9 < found[1] < 1, found
    assert translate.similar("The weather was nice on that quiet morning in the village.", sources) is None
    assert translate.similar("Short!", sources) is None and translate.similar(old, [old]) is None


def test_window_translate_series_memory():
    """Al abrir «Traducir» en un tomo de una serie, un párrafo ya traducido en otro tomo sale «De la serie» con su
    traducción (y se guarda con este tomo); corregido pasa a «A mano». Un párrafo pendiente parecido a uno de otro
    tomo lo dice, y «Usar esta» pone esa traducción para corregirla."""
    from time import time_ns
    from lnc.ventana import app
    from lnc.editor import editor
    from lnc.ventana import translation
    from lnc.motor import translate

    root, window = versioned_window()
    translation.path(window.pdf).unlink(missing_ok=True)
    window.book.blocks += [convert.Block("p", 1, "The knight drew his sword and looked at the dragon without any fear."),
                           convert.Block("p", 1, "The princess opened the old gate and walked slowly into the garden.")]
    same, near = (b.html for b in window.book.blocks[-2:])
    older = near.replace("slowly", "quickly")
    write_volume(TMP / f"memoria-ventana-{time_ns()}", "Tomo 5", "Serie de prueba", "5", {
        translate.key(same): {"text": "El caballero desenvainó la espada y miró al dragón sin miedo.", "hand": False,
                              "source": same},
        translate.key(older): {"text": "La princesa abrió el viejo portón y entró deprisa en el jardín.", "hand": True,
                               "source": older}})
    translation.remember_series(next((TMP).glob("memoria-ventana-*/")) / "Tomo 5.pdf", "Serie de prueba")
    window.series_var.set("Serie de prueba")
    saved_spell = editor.start_spell_process
    editor.start_spell_process = lambda: None
    try:
        win = window.translate_book()
        parts = win.parts
        table, chips = parts["table"], parts["chips"]
        row, other = (next(i for i in table.get_children() if table.set(i, "orig") == text) for text in (same, near))
        assert table.set(row, "state") == "De la serie" and "desenvainó" in table.set(row, "trans")
        assert chips["De la serie"].text() == "De la serie (1)" and "ya traducido" in parts["status"].text()
        saved = translation.read(window.pdf)["done"][translate.key(same)]
        assert saved["memory"] and saved["source"] == same and not saved["hand"], saved
        assert str(translation.path(window.pdf).resolve()) in translation.memory_index()["serie de prueba"]
        table.selection_set(other)
        root.update()
        assert table.set(other, "state") == "Pendiente" and not parts["similar_row"].isHidden()
        assert "en el tomo 5" in parts["similar"].text() and "deprisa" in parts["similar"].text(), parts["similar"].text()
        parts["use_similar"]()
        assert table.set(other, "state") == "A mano" and "deprisa" in table.set(other, "trans")
        table.selection_set(row)
        root.update()
        assert parts["similar_row"].isHidden(), "solo un párrafo pendiente busca parecidos"
        parts["translation"].setPlainText("El caballero desenvainó su espada y miró al dragón sin temor.")
        table.selection_set(other)
        root.update()
        assert table.set(row, "state") == "A mano" and chips["De la serie"].text() == "De la serie (0)"
        assert "memory" not in translation.read(window.pdf)["done"][translate.key(same)]
        parts["close"]()
    finally:
        editor.start_spell_process = saved_spell
        window.close()


def test_window_translate_accept_all_review_fixes():
    """Making Magic con DeepSeek: la revisión marcó 9 de 117 párrafos y 8 de sus correcciones eran buenas; en un tomo
    entero son cientos, una a una. «Aceptar todas» pregunta con cuántas son y pone todas las correcciones; con «No»,
    nada cambia."""
    import json
    from lnc.ventana import app
    from lnc.ventana import translation
    from lnc.motor import translate

    root, window = versioned_window()
    translation.path(window.pdf).unlink(missing_ok=True)
    original, saved_ask = translate._post, app.messagebox.askyesno
    translate._post = FakeAI()
    asked, answer, flagged = [], [False], []

    def reviewer(url, headers, body):
        user = body["messages"][-1]["content"]
        data = json.loads(user[user.index("Paragraphs:") + len("Paragraphs:"):])
        out = {n: {"problem": "Calco.", "fix": "ARREGLADO " + v["translation"]} for n, v in data.items()
               if v["source"] in flagged}
        return {"choices": [{"message": {"content": json.dumps(out)}}]}

    app.messagebox.askyesno = lambda title, message, **_: asked.append(message) or answer[0]
    try:
        win = window.translate_book()
        parts = win.parts
        table = parts["table"]
        parts["src"].setCurrentIndex(parts["src"].findData("es"))
        parts["dst"].setCurrentIndex(parts["dst"].findData("en"))
        parts["engine"].setCurrentIndex(parts["engine"].findText("DeepSeek"))
        parts["engine"].activated.emit(parts["engine"].currentIndex())
        parts["key"].setText("k")
        parts["run"]()
        wait_translation(root, win)
        bad = [i for i in table.get_children() if len(table.set(i, "orig")) > 20][:2]
        flagged += [table.set(i, "orig") for i in bad]
        translate._post = reviewer
        parts["review"]()
        wait_translation(root, win)
        table.selection_set(bad[0])
        root.update()
        shown = not parts["accept_all_btn"].isHidden()
        before = [table.set(i, "trans") for i in bad]
        parts["accept_all"]()  # «No»: nada cambia
        kept = [table.set(i, "trans") for i in bad] == before
        answer[0] = True
        parts["accept_all"]()
        after = [(table.set(i, "trans")[:10], table.set(i, "state")) for i in bad]
        hidden = parts["accept_all_btn"].isHidden()
    finally:
        translate._post, app.messagebox.askyesno = original, saved_ask
        root.destroy()
    assert shown and kept and len(asked) == 2 and "2 párrafos" in asked[0], (shown, kept, asked)
    assert after == [("ARREGLADO ", "Revisado")] * 2 and hidden, after


def test_window_translate_review():
    """«Revisar con IA»: lo traducido que la IA marca queda «Con fallos» con su problema y su corrección, y lo demás
    «Revisado». «Aceptar corrección» la pone; «Descartar» deja lo que había; las dos lo dan por revisado. Una
    traducción corregida a mano mientras llega su revisión se queda sin ella. Al volver a abrir, todo sigue."""
    import json
    import threading
    import time
    from lnc.ventana import app
    from lnc.ventana import translation
    from lnc.motor import translate

    root, window = versioned_window()
    translation.path(window.pdf).unlink(missing_ok=True)
    original = translate._post
    translate._post = FakeAI()
    flagged, gate, asked = [], threading.Event(), []
    gate.set()

    def reviewer(url, headers, body):
        user = body["messages"][-1]["content"]
        data = json.loads(user[user.index("Paragraphs:") + len("Paragraphs:"):])
        asked.append(data)
        gate.wait(10)
        out = {n: {"problem": "Omite la segunda frase.", "fix": "ARREGLADO " + v["translation"]}
               for n, v in data.items() if v["source"] in flagged}
        return {"choices": [{"message": {"content": json.dumps(out)}}]}

    infos, saved_info = [], app.messagebox.showinfo
    app.messagebox.showinfo = lambda title, message, **_: infos.append(message)
    try:
        win = window.translate_book()
        parts = win.parts
        table, chips = parts["table"], parts["chips"]
        parts["src"].setCurrentIndex(parts["src"].findData("es"))
        parts["dst"].setCurrentIndex(parts["dst"].findData("en"))
        parts["review"]()  # Google, el motor por defecto, no revisa
        assert infos and "Solo una IA" in infos[-1], infos
        parts["engine"].setCurrentIndex(parts["engine"].findText("DeepSeek"))
        parts["engine"].activated.emit(parts["engine"].currentIndex())
        parts["key"].setText("k")
        parts["run"]()
        wait_translation(root, win)
        total = len(table.get_children())
        first, second, third, fourth = [i for i in table.get_children() if len(table.set(i, "orig")) > 20][:4]
        flagged.append(table.set(first, "orig"))
        translate._post = reviewer
        parts["review"]()
        wait_translation(root, win)
        assert all("source" in v and "translation" in v for data in asked for v in data.values())
        states = {i: table.set(i, "state") for i in table.get_children()}
        assert states[first] == "Con fallos" and set(states.values()) == {"Con fallos", "Revisado"}, states
        assert chips["Con fallos"].text() == "Con fallos (1)" and chips["done"].text() == f"Traducidos ({total - 1})"
        assert "1 párrafo con fallos" in parts["status"].text(), parts["status"].text()
        table.selection_set(first)
        root.update()
        assert "Revisión de la IA: Omite la segunda frase." in parts["doubt"].text()
        assert parts["fix"].toPlainText().startswith("ARREGLADO ES:") and not parts["fix"].isHidden()
        assert not parts["accept_btn"].isHidden()
        parts["accept"]()
        assert table.set(first, "trans").startswith("ARREGLADO ES:") and table.set(first, "state") == "Revisado"
        assert parts["accept_btn"].isHidden() and parts["fix"].isHidden()
        assert parts["translation"].toPlainText().startswith("ARREGLADO")
        del asked[:]
        parts["review"]()  # ya está todo revisado: no se gasta otra vez
        assert not asked and "sin revisar" in infos[-1], infos

        def choose(*iids):
            table.clearSelection()
            for iid in iids:
                table.rows[iid].setSelected(True)
            root.update()

        # Elegidos dos o más, se revisan otra vez; «Descartar» deja la traducción como estaba
        flagged[:] = [table.set(second, "orig")]
        choose(second, third)
        parts["review"]()
        wait_translation(root, win)
        assert sum(len(data) for data in asked) == 2 and table.set(second, "state") == "Con fallos"
        before = table.set(second, "trans")
        table.selection_set(second)
        root.update()
        parts["discard"]()
        assert table.set(second, "trans") == before and table.set(second, "state") == "Revisado"

        # Corregida a mano mientras la IA la mira: su revisión ya no vale
        flagged[:] = [table.set(third, "orig"), table.set(fourth, "orig")]
        gate.clear()
        choose(third, fourth)
        parts["review"]()
        table.selection_set(third)
        root.update()
        parts["translation"].setPlainText("Corrected by hand in the meantime.")
        table.selection_set(first)
        root.update()
        gate.set()
        wait_translation(root, win)
        assert table.set(third, "state") == "A mano" and table.set(fourth, "state") == "Con fallos"
        assert "review" not in parts["done"][translate.key(table.set(third, "orig"))]
        parts["close"]()
        again = window.translate_book()  # la revisión se guarda con la traducción
        rows = again.parts["table"]
        assert [rows.set(i, "state") for i in (first, second, third, fourth)] == [
            "Revisado", "Revisado", "A mano", "Con fallos"]
        again.parts["close"]()
    finally:
        translate._post = original
        app.messagebox.showinfo = saved_info
        window.close()


def test_window_translate_languages_per_paragraph():
    """Cada párrafo guarda de qué idioma a cuál se tradujo: la fila lo dice («ES → JA», en color de aviso si no es el
    destino elegido), el filtro de idiomas encuentra los traducidos por error, «Retraducir selección» con Ctrl+A solo
    toma los que se ven y «Aplicar al libro» avisa antes de meter otro idioma. Lo guardado sin idiomas toma los del
    archivo."""
    import json
    from lnc.ventana import app
    from lnc.ventana import translation
    from lnc.motor import translate

    root, window = versioned_window()
    path = translation.path(window.pdf)
    path.unlink(missing_ok=True)
    original, asked = translate._post, []
    translate._post = fake = FakeAI()
    saved_ask = app.messagebox.askyesno
    app.messagebox.askyesno = lambda title, message, **kwargs: asked.append(message) or False
    try:
        win = window.translate_book()
        parts = win.parts
        parts["engine"].setCurrentIndex(parts["engine"].findText("DeepSeek"))
        parts["engine"].activated.emit(parts["engine"].currentIndex())
        parts["key"].setText("k")
        parts["src"].setCurrentIndex(parts["src"].findData("es"))
        parts["dst"].setCurrentIndex(parts["dst"].findData("en"))
        table = parts["table"]
        first = table.get_children()[:2]
        for iid in first:  # dos párrafos, por error al japonés
            table.selection_set(iid) if iid == first[0] else table.rows[iid].setSelected(True)
        parts["dst"].setCurrentIndex(parts["dst"].findData("ja"))
        parts["run"](again=True)
        wait_translation(root, win)
        parts["dst"].setCurrentIndex(parts["dst"].findData("en"))
        parts["dst"].activated.emit(parts["dst"].currentIndex())
        parts["run"]()
        wait_translation(root, win)
        done = parts["done"]
        assert {(v["src"], v["dst"]) for v in done.values()} == {("es", "ja"), ("es", "en")}, done
        assert table.rows[first[0]].data(2, translation.LANG_ROLE) == ("ES → JA", True)
        assert table.rows[table.get_children()[3]].data(2, translation.LANG_ROLE) == ("ES → EN", False)
        combo = parts["langs"]
        labels = [combo.itemText(n) for n in range(combo.count())]
        assert labels[0] == "Todos los idiomas" and "Español → Japonés (2)" in labels, labels
        combo.setCurrentIndex(combo.findData("es>ja"))
        combo.activated.emit(combo.currentIndex())
        visible = [i for i in table.get_children() if not table.rows[i].isHidden()]
        assert visible == list(first), visible
        table.selectAll()  # Ctrl+A marca también lo que el filtro oculta: solo se retraduce lo que se ve
        calls = len(fake.calls)
        parts["run"](again=True)
        wait_translation(root, win)
        sent = json.loads(fake.calls[-1][2]["messages"][1]["content"].split("Paragraphs:")[1])
        assert len(fake.calls) == calls + 1 and len(sent) == 2, sent
        assert {(v["src"], v["dst"]) for v in done.values()} == {("es", "en")}
        # Uno a mano en japonés: conserva su idioma, y aplicar avisa antes de meterlo en un libro en inglés
        done[translate.key(table.set(first[0], "orig").removeprefix("# "))] = {"text": "日本語", "hand": True, "src": "es",
                                                                              "dst": "ja"}
        parts["apply"]()
        assert asked and "1 párrafo está traducido a otro idioma" in asked[0] and "Japonés: 1" in asked[0], asked
        assert window.lang_var.get() != "en", "aplicó pese a decir que no"
        parts["close"]()
        data = json.loads(path.read_text(encoding="utf-8"))
        data["done"] = {k: {"text": v["text"]} for k, v in data["done"].items()}  # como los guardados antes
        path.write_text(json.dumps(data), encoding="utf-8")
        assert {(v["src"], v["dst"]) for v in translation.read(window.pdf)["done"].values()} == {
            (data["src"], data["dst"])}
    finally:
        translate._post = original
        app.messagebox.askyesno = saved_ask
        window.close()


def test_window_translate_close_mid_batch():
    """Cerrar «Traducir» con un lote en camino no lo pierde: la ventana se oculta, lo termina, lo guarda y se
    cierra. Abrirla otra vez mientras tanto devuelve la misma. Salir de la app pregunta antes de perderlo."""
    import threading
    import time
    import shiboken6
    from lnc.ventana import app
    from lnc.ventana import translation
    from lnc.motor import translate

    root, window = versioned_window()
    translation.path(window.pdf).unlink(missing_ok=True)
    gate, fake, original, sent = threading.Event(), FakeAI(), translate._post, []
    translate._post = lambda url, headers, body: sent.append(1) or gate.wait(10) and fake(url, headers, body)
    groups = sum(bool(translate.units(window.book, a, b)) for a, b, _ in window.translation_sections())
    asked = []
    saved_ask = app.messagebox.askyesno
    app.messagebox.askyesno = lambda title, message, **kwargs: asked.append(message) or False
    try:
        win = window.translate_book()
        parts = win.parts
        parts["engine"].setCurrentIndex(parts["engine"].findText("DeepSeek"))
        parts["engine"].activated.emit(parts["engine"].currentIndex())
        parts["key"].setText("k")
        parts["src"].setCurrentIndex(parts["src"].findData("es"))
        parts["dst"].setCurrentIndex(parts["dst"].findData("en"))
        parts["run"]()
        total = len(parts["table"].get_children())
        end = time.time() + 5  # los lotes ya en camino: pausar antes de pedir nada no tiene nada que guardar
        while len(sent) < min(3, groups) and time.time() < end:
            time.sleep(0.01)
        assert groups <= 3 and len(sent) == groups, (groups, len(sent))
        assert window.close() is False and "traducción en curso" in asked[0], asked  # no sale: se perdería el lote
        parts["close"]()
        root.update()
        assert not win.isVisible() and parts["work"]["thread"] is not None
        assert window.translate_book() is win and win.isVisible(), "abrirla otra vez debía devolver la misma"
        parts["close"]()
        gate.set()
        wait_translation(root, win)
        root.update()
        done = translation.read(window.pdf)["done"]
        assert len(done) == total > 3, (len(done), total)
        assert not window.translations_running() and not shiboken6.isValid(win), "la ventana no se cerró"
    finally:
        gate.set()
        translate._post = original
        app.messagebox.askyesno = saved_ask
        window.close()


def test_window_translate_models_and_book_language():
    """Opciones → Traducción: «Buscar modelos» llena la lista con los de la API; Google Cloud pide clave y no
    modelo; Traducir, abierto, muestra el motor elegido. Un libro en inglés: el informe no da erratas del español,
    «Ortografía…» lo dice y el editor no revisa la ortografía."""
    import time
    from lnc.ventana import app
    from lnc.editor import editor as editor_mod
    from lnc.motor import translate

    root, window = versioned_window()
    original = translate._get
    translate._get = lambda url, headers=None: {"data": [{"id": "deepseek-v4-pro"}, {"id": "deepseek-flash"}]}
    try:
        tr = window.translate_book().parts
        parts = window.open_options("Traducción").parts
        parts["engine"].setCurrentIndex(parts["engine"].findText("DeepSeek"))
        parts["engine"].activated.emit(parts["engine"].currentIndex())
        parts["key"].setText("k")
        parts["models"]()
        end = time.time() + 5
        while parts["model"].count() < 3 and time.time() < end:
            root.update()
            time.sleep(0.02)
        # una lista que no se escribe: los modelos de la API y «Otro…» para uno a mano
        assert [parts["model"].itemText(n) for n in range(parts["model"].count())] == ["deepseek-flash",
                                                                                     "deepseek-v4-pro", "Otro…"]
        assert parts["model"].currentText() == "deepseek-flash" and "2 modelos" in parts["status"].text()
        assert not parts["model"].isEditable()
        parts["engine"].setCurrentIndex(parts["engine"].findText("Google Cloud (clave)"))
        parts["engine"].activated.emit(parts["engine"].currentIndex())
        assert parts["key"].isVisible() and not parts["model"].isVisible()
        parts["accept"]()
        root.update()
        assert "Google Cloud" in tr["summary"].text() and not tr["key"].isVisible(), tr["summary"].text()
        tr["close"]()
    finally:
        translate._get = original
    item = first_title(window)
    start, end = window.section_bounds(int(item))
    text = convert.section_text(window.book, start + 1, end)
    window.apply_edit((start + 1, end, text + "\n\nHaber si llegas pronto."), item)
    kinds = lambda: {i.kind for i in window.quality_report()}
    assert "aver" in kinds()
    window.lang_var.set("en")
    assert "aver" not in kinds(), "un libro en inglés no tiene erratas del español"
    infos = []
    saved_info = app.messagebox.showinfo
    app.messagebox.showinfo = lambda title, message, **kwargs: infos.append(message)
    started = []
    saved_spell = editor_mod.start_spell_process
    editor_mod.start_spell_process = lambda: started.append(1)
    try:
        window.spelling()
        editor = window.edit_text()
        assert infos and "solo revisa libros en español" in infos[0] and not started, (infos, started)
        editor.win.done(0)
    finally:
        app.messagebox.showinfo = saved_info
        editor_mod.start_spell_process = saved_spell
        window.close()


def test_window_translate_arrows_tooltips_and_language_label():
    """Menor 4: en «Traducir», las flechas bajo el original tienen ayuda emergente («Párrafo anterior» / «Párrafo
    siguiente») y el desplegable de idiomas lleva delante la etiqueta «Idioma:»."""
    from lnc.qt import qtk
    from PySide6.QtWidgets import QLabel

    root, window = versioned_window()
    try:
        win = window.translate_book()
        root.update()
        arrows = win.findChildren(qtk.ArrowButton)
        tips = [b.toolTip() for b in arrows]
        combo = win.parts["langs"]
        lang_labels = [lbl for lbl in win.findChildren(QLabel) if lbl.text() == "Idioma:"]
        before_combo = (bool(lang_labels)
                        and abs(lang_labels[0].mapTo(win, lang_labels[0].rect().center()).y()
                                - combo.mapTo(win, combo.rect().center()).y()) <= 6
                        and lang_labels[0].mapTo(win, lang_labels[0].rect().topRight()).x()
                        <= combo.mapTo(win, combo.rect().topLeft()).x())
        win.parts["close"]()
    finally:
        window.close()
    assert "Párrafo anterior" in tips and "Párrafo siguiente" in tips, tips
    assert lang_labels and before_combo, (lang_labels, before_combo)


def test_translate_keeps_the_key_of_another_pc():
    """Modo portable: en otro PC la clave guardada no se puede descifrar y el campo sale vacío; cerrar «Traducir…»
    la cambiaba por "" y en el PC de antes ya no había clave."""
    import base64
    from lnc.motor import translate
    foreign = base64.b64encode(os.urandom(64)).decode()
    assert translate.unprotect(foreign) == ""
    assert translate.kept_key(foreign, "") == foreign
    assert translate.kept_key(translate.protect("clave-de-este-pc"), "") == ""
    assert translate.unprotect(translate.kept_key(foreign, "nueva-clave-1")) == "nueva-clave-1"
    assert translate.kept_key("", "") == ""


def test_translate_retries_without_temperature_the_model_rejects():
    """Un modelo de razonamiento rechaza «temperature» con «…does not support 0.3 with this model»: como el texto
    dice «model», salía «el modelo no existe» en vez de repetir sin ese parámetro."""
    import http.server
    import threading
    import urllib.request
    from lnc.motor import translate
    sent = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            sent.append(sorted(body))
            out, code = (({"error": {"message": "Unsupported value: 'temperature' does not support 0.3 with this "
                                                "model."}}, 400) if "temperature" in body else
                         ({"choices": [{"message": {"content": '{"1": "Hola, amigo."}'}}]}, 200))
            data = json.dumps(out).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    saved = urllib.request._opener
    urllib.request.install_opener(urllib.request.build_opener(urllib.request.ProxyHandler({})))
    try:
        name = next(n for n, e in translate.ENGINES.items() if e.get("custom"))
        got = translate.translate(name, ["Hello, friend."], "en", "es", model="o4-mini-prueba",
                                  base=f"http://127.0.0.1:{server.server_port}/v1")
    finally:
        urllib.request.install_opener(saved)
        server.shutdown()
    assert got == ["Hola, amigo."], got
    assert "temperature" in sent[0] and "temperature" not in sent[-1], sent


def test_window_translate_review_mid_batch_does_not_undo_hand_fixes():
    """«Revisar con IA» en camino, la ventana cerrada (se oculta para terminarlo) y otra «Traducir» abierta sobre el
    mismo libro: lo que llega va a la nueva, que es la que guarda. Antes la oculta guardaba su copia vieja encima y
    se perdía lo corregido a mano en la nueva."""
    import threading
    import time
    from lnc.ventana import translation
    from lnc.motor import translate
    from lnc.util import sidefiles

    root, window = versioned_window()
    translation.path(window.pdf).unlink(missing_ok=True)
    original, gate, entered = translate._post, threading.Event(), threading.Event()

    def reviewer(url, headers, body):
        entered.set()
        gate.wait(10)
        return {"choices": [{"message": {"content": "{}"}}]}

    translate._post = FakeAI()
    try:
        old = window.translate_book()
        parts = old.parts
        parts["src"].setCurrentIndex(parts["src"].findData("es"))
        parts["dst"].setCurrentIndex(parts["dst"].findData("en"))
        parts["engine"].setCurrentIndex(parts["engine"].findText("DeepSeek"))
        parts["engine"].activated.emit(parts["engine"].currentIndex())
        parts["key"].setText("k")
        parts["run"]()
        wait_translation(root, old)
        translate._post = reviewer
        parts["review"]()
        assert entered.wait(5), "la revisión no llegó a pedirse"  # cerrar antes no dejaría nada en camino
        parts["close"]()  # con el lote en camino: solo se oculta
        root.update()
        work = parts["work"]
        window.translate_window = None  # como al volver a este libro desde otro: otra ventana, no la oculta
        new = window.translate_book()
        k = next(iter(new.parts["done"]))
        new.parts["done"][k] = {"text": "CORREGIDO A MANO", "hand": True, "src": "es", "dst": "en"}
        sidefiles.write_json(translation.path(window.pdf), {"src": "es", "dst": "en", "done": new.parts["done"]})
        gate.set()
        end = time.time() + 10
        while work["thread"] is not None and time.time() < end:
            root.update()
            time.sleep(0.02)
        root.update()
        saved = translation.read(window.pdf)["done"][k]["text"]
    finally:
        gate.set()
        translate._post = original
        window.close()
    assert saved == "CORREGIDO A MANO", saved
