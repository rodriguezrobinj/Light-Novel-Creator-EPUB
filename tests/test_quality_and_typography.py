import html
import re
import zipfile
import pymupdf
from lnc.motor import convert

from tests.helpers import JPEG, add_page, editor_on, epub_file, line, sectioned_book, time_ns, visible_window

TMP = None


def test_window_quality_report_not_repeated_for_the_same_text():
    """El informe tarda ~1 s en un libro largo: deshacer, cambiar de tema o abrir el informe con el mismo
    texto no lo calculan otra vez (la ventana se congelaba cada vez). Un cambio del texto sí."""
    from lnc.ventana import app

    root, window = visible_window()
    calls = []
    original = app.convert.quality_report
    app.convert.quality_report = lambda book, *options: calls.append(1) or original(book, *options)
    try:
        window.show_book(convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                                         convert.Block("p", 1, "Que haces?")], [0]))
        opened, before = len(calls), window.quality_btn.text()
        window.theme_var.set("Oscuro")
        window.apply_theme()
        window.quality()
        root.update()
        same = len(calls)
        window.apply_edits([(1, 2, "¿Qué haces?")], "0")
        edited, fixed = len(calls), window.quality_btn.text()
        window.undo()
        undone, after = len(calls), window.quality_btn.text()
        # Al abrir un PDF, el informe llega hecho del proceso de trabajo con el análisis (_analyze)
        book = convert.Book("Otro", "", b"", [convert.Block("heading", 1, "Capítulo 1"),
                                              convert.Block("p", 1, "Otro texto.")], [0])
        window.show_book(book, [], original(book))
        seeded = len(calls)
    finally:
        app.convert.quality_report = original
        window.close()
    assert (opened, same, edited, undone, seeded) == (1, 1, 2, 2, 2), (opened, same, edited, undone, seeded)
    assert before == after != fixed, (before, fixed, after)


def test_replacements_change_whole_words_outside_tags():
    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Cap Ana"),
                                           convert.Block("p", 1, "<i>Ana</i> y Anabel: Onii-chan &amp; i.")], [0])
    out = TMP / "reemplazos.epub"
    convert.write_epub(book, [(0, "Cap Ana")], out,
                       replacements=[("Ana", "Hana"), ("Onii-chan", "Onii-san"), ("i", "<x>"), ("", "nada")])
    text = epub_file(out, "OEBPS/sec001.xhtml")
    assert "<p><i>Hana</i> y Anabel: Onii-san &amp; &lt;x&gt;.</p>" in text, text
    assert "Cap Hana" in text and "Cap Hana" in epub_file(out, "OEBPS/nav.xhtml")


def test_dashes_for_dialogue_and_asides():
    cases = {
        "- Hola -dijo él-. Vamos.": "—Hola —dijo él—. Vamos.",
        "Las reliquias -para empezar- eran caras.": "Las reliquias —para empezar— eran caras.",
        "cazadores - incluida la mía - en": "cazadores —incluida la mía— en",
        "-<i>Muy</i> raramente-, los fantasmas": "—<i>Muy</i> raramente—, los fantasmas",
        "Greg-sama vio 1-2 casas a -5 grados": "Greg-sama vio 1-2 casas a -5 grados",
        "—¿Qué? —preguntó—. Nada.": "—¿Qué? —preguntó—. Nada.",
        '-"Hola" -dijo.': "—«Hola» —dijo.",
    }
    got = {k: convert._typography(k) for k in cases}
    assert got == cases, {k: v for k, v in got.items() if v != cases[k]}


def test_line_break_before_honorific_keeps_hyphen():
    assert convert._join("vio a Gilbert-", "kun llegar") == "vio a Gilbert-kun llegar"
    assert convert._join("una pala-", "bra partida") == "una palabra partida"


def test_line_break_after_closing_inciso_hyphen_keeps_it():
    """El guion que cierra un inciso abierto en la misma línea no es una palabra partida."""
    assert convert._join("—No lo sé -dijo Subaru-", "y se marchó.") == "—No lo sé -dijo Subaru- y se marchó."
    assert convert._join("y la contra-", "seña era") == "y la contraseña era"


def test_edit_section_moves_images_and_adds_titles():
    blocks = [("heading", "Cap 1"), ("p", "Uno &amp; <i>dos</i>."), ("image", ""), ("break", "* * *"), ("p", "Tres."),
              ("heading", "Cap 2"), ("p", "Cuatro.")]
    book = convert.Book("Libro", "", b"", [convert.Block(k, 1, h) for k, h in blocks], [0, 5])
    text = convert.section_text(book, 1, 5)
    assert text == "Uno & <i>dos</i>.\n\n[Ilustración 2]\n\n[Separador 3]\n\nTres.", text
    edited = "Uno & <i>dos</i> <b>mal.\n# Nuevo título\n[Ilustración 2]\nTres.\n\n* * *\n[Ilustración 6]"
    mapping = convert.edit_section(book, 1, 5, edited)
    kinds = [(b.kind, b.html) for b in book.blocks]
    assert kinds == [("heading", "Cap 1"), ("p", "Uno &amp; dos mal."), ("heading", "Nuevo título"), ("image", ""),
                     ("p", "Tres."), ("break", "* * *"), ("p", "[Ilustración 6]"), ("heading", "Cap 2"),
                     ("p", "Cuatro.")], kinds  # <b> sin cerrar: se quitan las etiquetas; la marca 6 no es de aquí
    assert mapping[2] == 3 and 3 not in mapping and mapping[5] == 7, mapping  # el separador 3 se borró
    # Se calcula al pedirlo, pero es el diccionario entero de siempre (los párrafos 1 y 4 se sustituyen)
    assert mapping == {0: 0, 2: 3, 5: 7, 6: 8} and len(mapping) == 4 and 4 not in mapping, mapping
    assert book.candidates == [0, 7], book.candidates


def test_section_text_keeps_note_of_a_title():
    """Un título con nota sale en el editor con «[Nota: …]», como un párrafo (salía el <span class="nota"> tal cual),
    y guardarlo sin tocar no lo rehace: sigue en su página."""
    B = convert.Block
    book = convert.Book("Libro", "", b"", [B("heading", 3, 'Capítulo <span class="nota">una nota</span> 1'),
                                           B("p", 3, "Uno.")], [0])
    text = convert.section_text(book, 0, 2)
    convert.edit_section(book, 0, 2, text)
    assert text == "# Capítulo [Nota: una nota] 1\n\nUno.", text
    assert book.blocks[0].page == 3 and 'class="nota"' in book.blocks[0].html, book.blocks[0]


def test_edit_section_uncentered_paragraph_stays_uncentered():
    """Un párrafo centrado que se alinea a la izquierda en el editor se guarda así, también al reabrir el libro
    (la revisión): volvía centrado, porque casaba con el bloque de antes por su texto sin «<center>» (lo que solo
    vale para una revisión de antes de «<center>»)."""
    from lnc.ventana import app
    B = convert.Block
    root, window, editor = editor_on([B("heading", 1, "Cap"), B("p", 1, "Hola mundo.", align="center"),
                                      B("p", 1, "Otro.")], [0])
    from PySide6.QtGui import QTextCursor
    editor.sheet.setTextCursor(QTextCursor(editor.sheet.document().findBlockByNumber(1)))
    editor.sheet.set_align(None)
    editor.save()
    root.update()
    saved = window.book.blocks[1].align
    fresh = convert.Book("Libro", "", b"", [B("heading", 1, "Cap"), B("p", 1, "Hola mundo.", align="center"),
                                            B("p", 1, "Otro.")], [0])
    app._replay(fresh, {"edits": window.edits})
    window.close()
    assert (saved, fresh.blocks[1].align) == ("", ""), (saved, fresh.blocks[1].align)
    book = convert.Book("Libro", "", b"", [B("heading", 1, "Cap"), B("p", 4, "Hola mundo.", align="center"),
                                           B("p", 4, "Otro.")], [0])
    text = convert.section_text(book, 0, 3)
    convert.edit_section(book, 0, 3, text.replace("<center>", ""), exact=True)  # del editor de ahora
    assert book.blocks[1].align == "", book.blocks[1]


def test_edit_section_adds_new_pictures():
    """«[Imagen nombre]» del editor (imagen pegada o de un archivo) es una ilustración nueva con ese archivo de la
    carpeta, y sale en el EPUB. Sin el archivo, una descartada en su sitio: los cambios de después cuadran."""
    folder = TMP / f"imagenes-{time_ns()}"
    folder.mkdir()
    (folder / "0123456789abcdef.jpg").write_bytes(JPEG)
    B = convert.Block
    book = convert.Book("Libro", "", b"", [B("heading", 1, "Cap 1"), B("p", 3, "Uno."), B("p", 4, "Dos.")], [0])
    convert.edit_section(book, 1, 3, "Uno.\n\n[Imagen 0123456789abcdef.jpg]\n\n[Imagen fedcba9876543210.jpg]\n\n"
                                     "[Imagen ../ajustes.jpg]\n\nDos.", folder)
    kinds = [(b.kind, b.page, b.keep, b.image == JPEG) for b in book.blocks]
    assert kinds == [("heading", 1, True, False), ("p", 3, True, False), ("image", 3, True, True),
                     ("image", 3, False, False), ("p", 3, True, False), ("p", 4, True, False)], kinds
    assert book.blocks[4].html == "[Imagen ../ajustes.jpg]"  # con ruta no es una marca: se queda como texto
    out = TMP / f"imagen-nueva-{time_ns()}.epub"
    convert.write_epub(book, [(0, "Cap 1")], out)
    with zipfile.ZipFile(out) as z:
        names = z.namelist()
    assert "OEBPS/img/b00002.jpg" in names and "OEBPS/img/b00003.jpg" not in names, names
    assert convert.to_jpeg(pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 4, 4), False).tobytes("png"))[:3] \
        == b"\xff\xd8\xff"


def test_spanish_case_for_titles():
    body = [convert.Block("p", 1, "Las luchas y el renacimiento de la guarida, al final, con Teto y el Heraldo. "
                                  "Vio a Teto. Habló con el Heraldo y con Teto. Un heraldo más.")]
    words = convert.body_words(convert.Book("Libro", "", b"", body, []))
    cases = {
        "Capítulo Uno: Las Luchas Posteriores Al Renacimiento": "Capítulo uno: Las luchas posteriores al renacimiento",
        "Capítulo 6: Teto Y La Guarida": "Capítulo 6: Teto y la guarida",
        "CAPITULO 2: EL FINAL DE TETO": "Capitulo 2: El final de Teto",
        "Prólogo: ¡Hola, Mundo! ¿Qué Tal?": "Prólogo: ¡Hola, mundo! ¿Qué tal?",
        "La NPC Del Final": "La NPC del final",
    }
    got = {k: convert.spanish_case(k, words) for k in cases}
    assert got == cases, {k: v for k, v in got.items() if v != cases[k]}


def test_hyphenate_soft_hyphens_only_in_paragraph_text():
    """Kindle apenas parte palabras en español: con hyphenate, guiones blandos en las palabras largas de los
    párrafos, nunca en títulos, enlaces ni en libros en otro idioma."""
    book = convert.Book("Libro", "", b"", [
        convert.Block("heading", 1, "Desconocido"),
        convert.Block("p", 1, 'Algo extraordinariamente raro: <a href="https://ejemplo.com/extraordinario">'
                              'extraordinario</a>, Subaru-kun y «abc&amp;def».')], [0])
    out = TMP / "partir.epub"
    convert.write_epub(book, [(0, "Desconocido")], out, hyphenate=True)
    body = epub_file(out, "OEBPS/sec001.xhtml")
    para = re.search(r"<p>.*</p>", body)[0]
    link = re.search(r"<a .*?</a>", para)[0]
    convert.write_epub(book, [(0, "Desconocido")], out)
    plain = epub_file(out, "OEBPS/sec001.xhtml")
    convert.write_epub(book, [(0, "Desconocido")], out, hyphenate=True, lang="en")
    english = epub_file(out, "OEBPS/sec001.xhtml")
    convert.write_epub(book, [(0, "Desconocido")], out, hyphenate=True)
    assert "ex­tra­or­di­na­ria­men­te" in para, para
    assert "­" not in link and "­" not in body.split("<p>")[0], body
    assert "Subaru-kun" in para and "&amp;" in para, para
    assert "­" not in plain and "­" not in english, (plain, english)
    assert convert.check_epub(out) == [], convert.check_epub(out)


def test_typography_double_dash_comma_before_aside_and_ellipsis_period():
    """Mitsuha 1: 325 rayas dobles japonesas («familia——su madre») y 198 «—Hola, —dijo»; Megami 1: 71 «….».
    El informe los marcaba, pero el EPUB y el PDF salían así con la limpieza tipográfica marcada."""
    cases = {
        "Hace seis meses perdió a su familia——su madre y su hermano——en un accidente.":
            "Hace seis meses perdió a su familia —su madre y su hermano— en un accidente.",
        "Oh, pero no te preocupes——suicidarse era lo último.": "Oh, pero no te preocupes —suicidarse era lo último.",
        "——¡Espera!": "—¡Espera!",
        "El jefe de cocina del vizconde Ryner—— ¡Marcel!": "El jefe de cocina del vizconde Ryner —¡Marcel!",
        "—Pero yo——": "—Pero yo—",
        "— No reconozco este techo, — murmuró Mitsuha.": "—No reconozco este techo —murmuró Mitsuha.",
        "—Esa persona…. No, ¿sabes qué?": "—Esa persona… No, ¿sabes qué?",
        "“¡….! ¡Espera!”": "«¡…! ¡Espera!»",
        "—Sí, — respondió el soldado, —un buque.": "—Sí —respondió el soldado—, un buque.",
        "—<i>Hola</i>…. —dijo.": "—<i>Hola</i>… —dijo.",
    }
    # sin cambios: palabra compuesta, inciso bien puesto, abreviatura y raya que abre el diálogo tras la narración
    cases.update({s: s for s in ("Greg-sama vio 1-2 casas.", "—¡Ven! —dijo él.", "pieles, etc.— que",
                                 "El guardia contestó, —tengo hambre.")})
    got = {k: convert._typography(k) for k in cases}
    assert got == cases, {k: v for k, v in got.items() if v != cases[k]}
    assert convert._typography("Título——Final", dashes=False) == "Título—Final"
    # Kage 7 (World Project): «Prologo: …» en el índice; la tilde de Capítulo, Prólogo y Epílogo, solo en títulos
    titles = {"Prologo: La Primavera": "Prólogo: La Primavera", "<i>CAPITULO 3</i>": "<i>CAPÍTULO 3</i>",
              "epilogo": "epílogo", "Capitulos sueltos": "Capitulos sueltos"}
    assert {t: convert._typography(t, dashes=False) for t in titles} == titles
    assert convert._typography("Yo capitulo ante ti.") == "Yo capitulo ante ti."


def test_typography_dash_at_paragraph_end():
    """Kage 5: la portadilla "- Kage no Jitsuryokusha ni Naritakute! -" como párrafo rompía la tipografía."""
    assert convert._typography("- Kage no Jitsuryokusha ni Naritakute! -") == "—Kage no Jitsuryokusha ni Naritakute! —"
    assert convert._typography("-") == "—"


def test_move_section_and_replay():
    from lnc.ventana import app

    book = sectioned_book()  # 0 Cap 1, 1 Uno, 2 Lado A, 3 Texto A, 4 Lado B, 5 Texto B, 6 Cap 2, 7 Dos
    mapping = convert.move_section(book, 6, 8, 2)  # Cap 2 antes de Lado A
    assert [b.html for b in book.blocks] == ["Cap 1", "Uno.", "Cap 2", "Dos.", "Lado A", "Texto A.", "Lado B",
                                             "Texto B."], [b.html for b in book.blocks]
    assert (mapping[6], mapping[2], book.candidates) == (2, 4, [0, 2])
    again = sectioned_book()
    done = app._replay(again, {"edits": [["move", 6, 8, 2], [5, 6, "Texto A cambiado."]]})
    assert done == [["move", 6, 8, 2], [5, 6, "Texto A cambiado."]], done
    assert [b.html for b in again.blocks][4:6] == ["Lado A", "Texto A cambiado."], [b.html for b in again.blocks]


def test_quality_report():
    blocks = [("heading", "Cap 1"), ("p", "Texto normal. " * 40), ("p", "y esto sigue en minúscula."),
              ("p", "Visítanos en https://grupo.com"), ("heading", "Cap 2"), ("p", "Corto.")]
    book = convert.Book("Libro", "", b"", [convert.Block(k, 2, h) for k, h in blocks], [0, 4],
                        skipped=[(1, 400, "se omitió como índice del PDF")])
    report = [(i.block, i.kind, i.level) for i in convert.quality_report(book)]
    assert report == [(None, "skipped", "Grave"), (2, "lower", "Revisar"), (3, "link", "Menor"),
                      (4, "short", "Revisar")], report
    # El párrafo anterior ya acaba en punto: unirlos podría mezclar texto desordenado, sin arreglo automático
    assert convert.quality_report(book)[1].edit is None


def test_quality_report_explains_previews_and_fixes():
    """Cada aviso trae problema, solución y vista previa; los que se pueden arreglar solos traen el
    cambio para edit_section, y aplicarlo deja el libro como dice la vista previa."""
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Ella abrió la puerta y dijo que"),
              B("image", 2, image=b"x"), B("p", 2, "nadie <i>vendría</i> esa noche."),
              B("p", 2, "37"), B("p", 3, "Repetido sin punto final"), B("p", 3, "Otra vez la misma frase larga."),
              B("p", 3, "Otra vez la misma frase larga."), B("p", 3, "La canciÃ³n de la maÃ±ana."),
              B("heading", 4, "Capítulo 3"), B("p", 4, "Texto. " * 60), B("p", 5, "Repetido sin punto final"),
              B("p", 6, "Repetido sin punto final")]
    book = convert.Book("Libro", "", b"", blocks, [0, 9])
    report = convert.quality_report(book)
    kinds = {i.kind: i for i in report}
    assert set(kinds) == {"lower", "number", "repeated", "duplicate", "broken", "gap", "short"}, [i.kind for i in report]
    assert all(i.problem and i.solution and i.level in convert.LEVELS for i in report)
    lower = kinds["lower"]
    assert lower.before == "Ella abrió la puerta y dijo que ¶\nnadie vendría esa noche.", lower.before
    assert lower.after == "Ella abrió la puerta y dijo que nadie vendría esa noche.", lower.after
    assert kinds["broken"].after == "La canción de la mañana." and kinds["broken"].level == "Grave"
    assert kinds["gap"].title == "Falta el capítulo 2" and kinds["gap"].edit is None
    assert kinds["number"].edit == (4, 5, "") and kinds["duplicate"].block == 7
    # Se aplican de atrás adelante, como «Arreglar todos»: los índices de delante no cambian
    for issue in sorted((i for i in report if i.edit), key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    text = [(b.kind, b.html) for b in book.blocks]
    assert text[:3] == [("heading", "Capítulo 1"), ("p", "Ella abrió la puerta y dijo que nadie <i>vendría</i> esa noche."),
                        ("image", "")], text
    assert ("p", "37") not in text and text.count(("p", "Otra vez la misma frase larga.")) == 1, text
    assert ("p", "La canción de la mañana.") in text and ("p", "Repetido sin punto final") not in text, text
    assert book.candidates == [0, 5], book.candidates


def test_quality_fixes_keep_dialogue_numbers_frames_and_alignment():
    """«—¡3!» no es número de página; un recuadro repetido («HP: 10/10») no es encabezado; unir un párrafo
    partido centrado no deja «<center>» escrito en medio del texto."""
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "—¡3!"), B("p", 1, "Ella dijo que")]
    blocks += [B("p", n, "HP: 10/10", align="frame") for n in (2, 3, 4)]
    blocks += [B("p", 5, "La carta decía"), B("p", 5, "que volvería pronto.", align="center")]
    book = convert.Book("Libro", "", b"", blocks, [0])
    report = convert.quality_report(book)
    kinds = [i.kind for i in report]
    assert "number" not in kinds and "repeated" not in kinds, kinds
    joined = next(i for i in report if i.kind == "lower" and i.block == 7)
    assert joined.edit == (6, 8, "La carta decía que volvería pronto."), joined.edit


def test_quality_report_finds_untranslated_text():
    """Un párrafo en inglés se avisa; uno español con palabras inglesas sueltas, no."""
    texts = ["The castle stood on the hill above the village, and its towers were dark.",
             "I don't know what you are talking about, he said.",
             "Subaru dijo OK y el juego terminó con un game over para todos.", "—Hola, ¿qué tal estás hoy?"]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])
    found = [(i.block, i.level, i.edit) for i in convert.quality_report(book) if i.kind == "english"]
    assert found == [(1, "Revisar", None), (2, "Revisar", None)], found


def test_quality_report_by_book_language():
    """Un libro traducido a otro idioma: las erratas de fansub, calcos y ecos son del español y no saltan; en un
    libro en inglés tampoco «Texto sin traducir». Lo que vale en cualquier idioma (número suelto) sigue."""
    texts = ["The castle stood on the hill above the village, and its towers were dark.", "Haber si llegas pronto.",
             "Lo vi de de lejos.", "42", "El tejado viejo cruje y el tejado nuevo brilla al sol."]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])

    def kinds(lang):
        return {i.kind for i in convert.quality_report(book, echoes=True, lang=lang)}

    spanish, english, french = kinds("es"), kinds("en"), kinds("fr")
    assert {"english", "aver", "doubled", "echo", "number"} <= spanish, spanish
    assert "number" in english and not {"english", "aver", "doubled", "echo"} & english, english
    assert "english" in french and not {"aver", "doubled", "echo"} & french, french


def test_quality_report_capital_ignores_footnotes():
    """Psychology of Harem 2: la nota al pie va dentro del párrafo («…más firme[nota: … el ánimo mejora.] y se
    la veía…»). Su punto final seguido de «y se la veía» daba «Minúscula tras un punto»; es otra cosa. Una
    minúscula tras un punto fuera de la nota sigue avisando."""
    note = '<span class="nota"><b>Postura </b> Solo con eso, el ánimo mejora.</span>'
    texts = [f"Su postura era más firme{note} y se la veía segura.",
             f"Era firme{note} y segura. luego se fue."]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])
    found = [i.block for i in convert.quality_report(book) if i.kind == "capital"]
    assert found == [2], found


def test_quality_report_japanese_epub_has_no_pdf_or_spanish_warnings():
    """Re Zero 1 en japonés (EPUB de Kadokawa): «１» es el número de sección, no el de página; una línea repetida
    no es un encabezado (un EPUB no tiene); el japonés no lleva «¿ ¡»; y una dirección web en el colofón no es
    un párrafo partido. Un capítulo japonés tampoco se lee en «1 min»: contaba un párrafo como una palabra."""
    texts = ["１", "「あれ!? 俺の一撃必殺でその程度ってどゆこと!?」", "Ｒｅ：ゼロから始める異世界生活１",
             "Ｒｅ：ゼロから始める異世界生活１", "Ｒｅ：ゼロから始める異世界生活１", "©Tappei Nagatsuki 2014",
             "http://www.kadokawa.co.jp/"]
    blocks = [convert.Block("heading", 1, "第一章")] + [convert.Block("p", 1, t) for t in texts]
    epub = convert.Book("Libro", "", b"", blocks, [0], origin="libro.epub")
    kinds = {i.kind for i in convert.quality_report(epub)}
    assert not kinds & {"number", "repeated", "opening", "lower"}, kinds
    # en un PDF el número y la línea repetida sí avisan, y el español sin «¡» también
    pdf = convert.Book("Libro", "", b"", blocks + [convert.Block("p", 1, "Qué bien!")], [0])
    assert {"number", "repeated", "opening"} <= {i.kind for i in convert.quality_report(pdf)}
    page = [convert.Block("p", 1, "体の中の血が全て溢れてしまったような錯覚に陥る。" * 10)] * 100  # 24 000 letras
    assert 44 <= convert.reading_minutes(page) <= 52, convert.reading_minutes(page)  # a unas 500 por minuto
    assert convert.word_count("Hola, ¿qué tal?") == 3


def test_quality_report_fixes_fansub_typos():
    """Signo de apertura que falta, palabra repetida, «haber si» y «¿porque»: avisos con arreglo; lo que
    ya está bien escrito o es «haber» de verdad no salta."""
    texts = ["Qué haces? —preguntó. Ven aquí!", "Lo vi de de lejos.", "Haber si llegas pronto.",
             "¿Porque lo hiciste?", "<i>Qué haces?</i>", "«¿Qué?» Ven aquí!", "Oye, ¿qué haces?", "¡¿En serio?!", "No, no, no.",
             "Mañana va a haber fiesta.", "Tiene que haber sitio si vienes.",
             # Re Zero 2, Nageki 1: puntos suspensivos o incisos con raya dentro de la pregunta
             "«¿El grupo que... los fundó?» Rhuda parpadeó.", "¿Conoces este país —el reino de Lugunica— ahora?",
             "¡Pensé que debían vestirse así… pero me gusta!", "— ¡¿Qué estás haciendo?, me pregunto!",
             # Maryoku: una cita entre comillas dentro de la pregunta no la corta
             "“Oh, idiota. ¿Desde cuándo el concepto de «hacer trampa» se aplica a la Reina Lich?”"]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])
    report = [i for i in convert.quality_report(book) if i.kind in ("opening", "doubled", "aver", "porque")]
    assert [(i.block, i.kind, i.level) for i in report] == [
        (1, "opening", "Menor"), (2, "doubled", "Menor"), (3, "aver", "Menor"), (4, "porque", "Menor"),
        (5, "opening", "Menor"), (6, "opening", "Menor")], [(i.block, i.kind) for i in report]
    assert report[0].after.startswith("¿Qué haces?"), report[0].after
    for issue in sorted(report, key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    assert [b.html for b in book.blocks[1:7]] == ["¿Qué haces? —preguntó. ¡Ven aquí!", "Lo vi de lejos.",
                                                  "A ver si llegas pronto.", "¿Por qué lo hiciste?",
                                                  "<i>¿Qué haces?</i>", "«¿Qué?» ¡Ven aquí!"], [b.html for b in book.blocks]


def test_quality_report_flags_dialogue_merged_into_a_paragraph():
    """Una raya de diálogo que abre frase a media línea, tras un punto, suele ser otro párrafo que el PDF unió
    (Kage 6, Roku 2 antes de la puntuación de párrafos; Farming 1, Eminence 5, Re Zero 3). Solo en párrafos de
    narración: en uno de diálogo, la raya tras el punto puede ser el narrador. El inciso en minúscula y la raya
    dentro de la prosa son español correcto y no avisan."""
    texts = ["Él la miró sin decir nada. —¿Vienes conmigo?",
             "Rem interrumpió la pregunta del joven. ―Parece bueno que estemos aquí.",
             "<i>Estaba solo.</i> ―Nadie vendrá —pensó.",
             # Mitsuha 1: narrador tras la pregunta, con rayas espaciadas; igual que otro hablante, no se distingue
             "— ¿Dónde estoy? — Mitsuha miró a su alrededor.",
             "—Hola, ¿qué tal? —Adiós.",
             # Strange Grief 3: diálogo entre comillas; Mitsuha 1: la raya del narrador tras el habla de otra raya
             "“¡¿Hay más en esto?!” —Tino lloró.",
             "Un amigo le había dicho: —Sólo piensas después, ¿eh? — Esto hizo que se riera.",
             "—¿Vienes? —preguntó ella.",
             "Era tarde —demasiado tarde— para volver.",
             "Leyó el cartel. «Prohibido el paso», decía.",
             # La cursiva abierta antes del corte y cerrada después: el arreglo no puede partirla
             "<i>Lo pensó. —Nunca más.</i>"]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])
    report = [i for i in convert.quality_report(book) if i.kind == "merged"]
    assert [(i.block, i.level, bool(i.edit)) for i in report] == [
        (1, "Revisar", True), (2, "Revisar", True), (3, "Revisar", True), (11, "Revisar", False)], report
    for issue in sorted((i for i in report if i.edit), key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    assert [b.html for b in book.blocks[1:7]] == [
        "Él la miró sin decir nada.", "—¿Vienes conmigo?", "Rem interrumpió la pregunta del joven.",
        "―Parece bueno que estemos aquí.", "<i>Estaba solo.</i>", "―Nadie vendrá —pensó."], \
        [b.html for b in book.blocks]



def test_quality_report_flags_dialogue_merged_with_box_drawing_dash():
    """«─» (U+2500) abre diálogo en el PDF como «—»: unido tras un punto también avisa y se parte."""
    blocks = [convert.Block("heading", 1, "Capítulo 1"), convert.Block("p", 1, "Él la miró sin decir nada. ─¿Vienes?")]
    book = convert.Book("Libro", "", b"", blocks, [0])
    report = [i for i in convert.quality_report(book) if i.kind == "merged"]
    assert [(i.block, bool(i.edit)) for i in report] == [(1, True)], report
    convert.edit_section(book, *report[0].edit)
    assert [b.html for b in book.blocks[1:]] == ["Él la miró sin decir nada.", "─¿Vienes?"]

def test_quality_report_flags_english_title_case():
    """Nageki 1: títulos en español con mayúsculas al estilo inglés («La Guarida Del Lobo Blanco») avisan y su
    arreglo pone en minúscula solo las palabras funcionales conservando cursiva y negrita; los títulos en mayúsculas,
    los correctos, los de una palabra, los ingleses o un libro en inglés no avisan."""
    B = convert.Block
    titles = [
        # Nageki 1: deben avisar
        "Capítulo 1: Hacer Frente Al Servicio Comunitario",
        "Capítulo 3: La Guarida Del Lobo Blanco",
        "La <i>Guarida</i> Del Lobo",
        "Capítulo 4: La Bella Y La Bestia",
        "Capítulo 5: <i>El Regreso De</i> <b>Los</b> Héroes",
        # No deben avisar
        "CAPÍTULO 2: EL REVOLTIJO",
        "Capítulo 1: Hacer frente al servicio comunitario",
        "El señor de los anillos",
        "Parte Uno: Stifled Shadow",
        "Prólogo",
        "Epílogo: El final",
        "CAPÍTULO 2: PROYECTO Y",
        "Capítulo 6: Misión de rango A",
        "Capítulo 7 — El comienzo",
        "Capítulo 8: ¿La verdad?",
        "Capítulo 9: Hacer Frente AL Enemigo",
        "Capítulo 10: La Historia de O'Brien",
        "Capítulo 51: Recolectando información ─ Tras la oscuridad",  # Farming Life 1: «─» abre tramo
    ]
    blocks = [B("heading", n + 1, t) for n, t in enumerate(titles)]
    book = convert.Book("Libro", "", b"", blocks, list(range(len(titles))))
    report = [i for i in convert.quality_report(book) if i.kind == "title_case"]
    assert [(i.block, i.level, i.title) for i in report] == [
        (k, "Menor", "Mayúsculas de título al estilo inglés") for k in range(5)], \
        [(i.block, i.text) for i in report]
    assert report[0].text == "Capítulo 1: Hacer Frente Al Servicio Comunitario", report[0]
    assert report[0].before == "Capítulo 1: Hacer Frente Al Servicio Comunitario", report[0]
    assert report[0].after == "Capítulo 1: Hacer Frente al Servicio Comunitario", report[0]
    assert "Editar texto…" in report[0].solution and "tecla E" in report[0].solution, report[0].solution
    assert convert.shown_text(blocks[0], 0)[slice(*report[0].span)] == "Al", report[0].span
    for issue in sorted(report, key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    assert [b.html for b in book.blocks[:5]] == [
        "Capítulo 1: Hacer Frente al Servicio Comunitario",
        "Capítulo 3: La Guarida del Lobo Blanco",
        "La <i>Guarida</i> del Lobo",
        "Capítulo 4: La Bella y la Bestia",
        "Capítulo 5: <i>El Regreso de</i> <b>los</b> Héroes",
    ], [b.html for b in book.blocks[:5]]
    assert book.candidates == list(range(len(titles))), book.candidates
    assert [i for i in convert.quality_report(book) if i.kind == "title_case"] == []
    # Libro en inglés: la regla española no aplica
    english = convert.Book("Book", "", b"", [B("heading", 1, "The Lord Of The Rings"),
                                             B("heading", 2, "La Guarida Del Lobo Blanco")], [0, 1])
    assert [i for i in convert.quality_report(english, lang="en") if i.kind == "title_case"] == []


def test_opening_marks_with_many_dots_is_fast():
    """Muchos puntos seguidos tras un «¡No!» tardaban segundos en el informe (retroceso de la expresión)."""
    import time
    start = time.perf_counter()
    fixed = convert._opening_marks("—¡No! Pensé" + "." * 26 + " y nada más.")
    assert time.perf_counter() - start < 0.1, time.perf_counter() - start
    assert fixed == "—¡No! Pensé" + "." * 26 + " y nada más.", fixed


def test_quality_report_new_checks():
    """Avisos nuevos: tratamiento en inglés (con arreglo) y un nombre a una letra de otro mucho más usado
    («Rimiru» entre «Rimuru», con arreglo). Parecidos que no avisan: «Miss» suelto, «Tina» junto a «Tino» (otro
    personaje), el plural «Reyes» y «Zeta» junto a «Beta». Ni un espacio doble (la limpieza tipográfica lo quita y
    el lector lo ve como uno) ni un diálogo con comillas en un libro con raya (en los libros reales eran
    pensamientos, créditos y carteles)."""
    B = convert.Block

    def report(texts):
        blocks = [B("heading", 1, "Capítulo 1")] + [B("p", 1, t) for t in texts]
        book = convert.Book("Libro", "", b"", blocks, [0])
        return [(i.kind, i.block, i.edit[2] if i.edit else None) for i in convert.quality_report(book)
                if i.kind in ("mr", "name-variant")]

    typos = report(["Dijo  que no.", "Llegó Mr. Smith con Mrs. Smith.", "<i>Hola</i>  <b>adiós</b> fue todo.",
                    "La Miss del concurso sonrió."])
    names = report(["Luego vino Rimuru a casa." for _ in range(16)] + ["Luego vino Rimiru a casa.", "Luego vino Tina.",
                                                                     "Luego vinieron Reyes y más."]
                   + ["Luego vino Tino." for _ in range(16)] + ["Luego vino Rey." for _ in range(16)]
                   + ["Luego vino Beta." for _ in range(16)] + ["Luego vino Zeta."])
    assert typos == [("mr", 2, "Llegó Sr. Smith con Sra. Smith.")], typos
    assert names == [("name-variant", 17, "Luego vino Rimuru a casa.")], names


def test_opening_marks_skip_abbreviations():
    """El punto de «Sr.» no acaba la frase: «¡Lo siento mucho, Sr. Drago!» no lleva otro «¡» (Backstabbed 1 salía
    «Sr. ¡Drago!»), y a «Lo siento, Sr. Drago!» se le pone al principio de la frase, no tras la abreviatura."""
    B = convert.Block
    texts = ["“¡Lo siento mucho, Sr. Drago! Si tienes un problema conmigo, ¡me aseguraré de solucionarlo!”",
             "Lo siento, Sr. Drago!", "Llegó la Dra. Pérez. Qué haces aquí?", "Etc. Hola!"]
    book = convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1")] + [B("p", 1, t) for t in texts], [0])
    fixes = {i.block: i.edit[2] for i in convert.quality_report(book) if i.kind == "opening"}
    assert 1 not in fixes, fixes[1]
    assert fixes[2] == "¡Lo siento, Sr. Drago!", fixes
    assert fixes[3] == "Llegó la Dra. Pérez. ¿Qué haces aquí?", fixes
    assert fixes[4] == "Etc. ¡Hola!", fixes  # al principio de un párrafo, «Etc.» es la frase anterior y no se junta


def test_quality_report_unifies_honorific_variants():
    """«Subaru-kun» y «Subaru kun», «senpai» y «sempai» en el mismo libro: aviso en la forma menos usada, con
    arreglo a la más usada. Lo que solo cambia de mayúscula, una sola forma o «San Pedro» no avisan."""
    texts = ["Subaru-kun llegó tarde.", "Subaru-kun, ven.", "Gracias, Subaru-kun.", "Hola, Subaru kun.",
             "<i>Subaru kun</i> dijo.", "Subarukun es raro.",
             "Senpai, espera.", "Mi senpai es genial.", "Sempai, ¿qué haces?",
             "Fueron a San Pedro.", "La Ciudad San Marcos.", "Emilia-san sonrió.", "Emilia-san asintió.",
             "Onee-san, ayuda.", "La onee-san sonrió.", "Hassan saludó.",
             # Volumen 7 World Project: «Akakidōkutsuno sama» 2 veces y «-sama» 1; con guion es lo habitual
             "Rem sama llegó.", "Gracias, Rem sama.", "Rem-sama sonrió."]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])
    report = [i for i in convert.quality_report(book) if i.kind == "honorific"]
    assert [(i.block, i.level) for i in report] == [(4, "Menor"), (5, "Menor"), (6, "Menor"), (9, "Menor"),
                                                    (17, "Menor"), (18, "Menor")], \
        [(i.block, i.title, i.problem) for i in report]
    assert report[0].problem == "El libro escribe «Subaru-kun» 3 veces y «Subaru kun» 2 veces: mejor una sola forma.", \
        report[0].problem
    assert report[-1].problem == "El libro escribe «Rem-sama» 1 vez y «Rem sama» 2 veces: mejor una sola forma.", \
        report[-1].problem
    for issue in sorted(report, key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    assert [book.blocks[k].html for k in (4, 5, 6, 9, 17, 18)] == [
        "Hola, Subaru-kun.", "<i>Subaru-kun</i> dijo.", "Subaru-kun es raro.", "Senpai, ¿qué haces?",
        "Rem-sama llegó.", "Gracias, Rem-sama."], \
        [b.html for b in book.blocks]


def test_quality_report_spans_point_at_the_problem():
    """Cada aviso dice dónde está el problema en el párrafo tal como lo muestra el editor: el editor lo subraya
    ahí, como Word, y no el párrafo entero. Un «de» que falta subraya las palabras de alrededor."""
    texts = ["Se dio cuenta que <i>era</i> tarde.", "Pasé seis días. para combinar en uno.",
             "y sigue la frase partida.", "Einherjar Project", "Einherjar Project", "Einherjar Project",
             "Habló con Subaru kun ayer.", "Subaru-kun llegó.", "Subaru-kun salió."]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])
    spans = {}
    for issue in convert.quality_report(book):
        if issue.block is not None and issue.span:
            shown = convert.TAGS.sub("", convert._line(blocks[issue.block], issue.block))
            spans.setdefault(issue.kind, shown[slice(*issue.span)])
    assert spans["queismo"] == "cuenta que", spans
    assert spans["capital"] == "días. para", spans
    assert spans["lower"] == "y", spans
    assert spans["repeated"] == "Einherjar Project", spans
    assert spans["honorific"] == "Subaru kun", spans  # cambia el espacio: se subrayan sus palabras


def test_quality_report_fixes_grammar_and_typography():
    """Tildes, erratas, gramática, espacios, signos dobles, incisos y cierres que faltan: cada caso con su
    arreglo; lo que se parece pero está bien escrito no salta."""
    cases = [  # (texto, tipo, arreglado)
        ("Lo hizo para mi.", "accent", "Lo hizo para mí."), ("¡Tu! Vuelve aquí.", "accent", "¡Tú! Vuelve aquí."),
        ("¿Si? Claro.", "accent", "¿Sí? Claro."), ("¿Como lo supiste?", "accent", "¿Cómo lo supiste?"),
        ("Tambien vino despues.", "accent", "También vino después."), ("Fui con el, y nada.", "accent", "Fui con él, y nada."),
        ("No tenia la informacion.", "accent", "No tenía la información."), ("Ya no puedo mas.", "accent", "Ya no puedo más."),
        ("Fué ella.", "accent", "Fue ella."), ("Me aferré a el con fuerza.", "accent", "Me aferré a él con fuerza."),
        ("Talvez venga enserio.", "spelling", "Tal vez venga en serio."), ("Tubiera tiempo.", "spelling", "Tuviera tiempo."),
        ("Va ha llover.", "spelling", "Va a llover."), ("Vino ha ver a su madre.", "spelling", "Vino a ver a su madre."),
        ("Eso a sido culpa mía.", "spelling", "Eso ha sido culpa mía."), ("Yo e visto eso.", "spelling", "Yo he visto eso."),
        ("Lo he echo yo. De echo, sí.", "spelling", "Lo he hecho yo. De hecho, sí."),
        ("Otra ves lo mismo.", "spelling", "Otra vez lo mismo."),
        ("Se dio cuenta que era tarde.", "queismo", "Se dio cuenta de que era tarde."),
        ("A pesar que llovía, estaba seguro que vendría.", "queismo", "A pesar de que llovía, estaba seguro de que vendría."),
        ("Pienso de que es tarde.", "dequeismo", "Pienso que es tarde."),
        ("Habían muchos soldados.", "haber", "Había muchos soldados."),
        ("Volvió a el asiento de el carro.", "contraction", "Volvió al asiento del carro."),
        ("Se sintió más peor detrás mío.", "grammar", "Se sintió peor detrás de mí."),
        ("¡ Hay una fila!", "space", "¡Hay una fila!"), ("“Pasa ”, dijo.", "space", "“Pasa”, dijo."),
        ("“¡ Láser!\xa0”", "space", "“¡Láser!”"),  # Maryoku: espacio duro antes del cierre
        ("Lo siento,no puedo.", "nospace", "Lo siento, no puedo."),
        ("Se burló.Shinichi lo miró.", "nospace", "Se burló. Shinichi lo miró."),
        ("“¡Entendido!”dijo Teto.", "nospace", "“¡Entendido!” dijo Teto."),
        ("¿Qué?. Y entonces….", "punct", "¿Qué? Y entonces…"), ("Hola,, adiós.", "punct", "Hola, adiós."),
        ("Lo dejé así. . Además, nada.", "punct", "Lo dejé así. Además, nada."),
        ("¡El comercio va a explotar. ¡Lo sé!", "closing", "¡El comercio va a explotar! ¡Lo sé!"),
        # Aciertos que no deben perderse con las excepciones de abajo
        ("“Si”, decretó Shinichi.", "accent", "“Sí”, decretó Shinichi."),
        ("¿Que estas haciendo?", "accent", "¿Qué estas haciendo?"), ("¿A-Asi que sí?", "accent", "¿A-Así que sí?"),
        ("Cerró. —Un momento, por favor, — dijo, y se fue.", "dialog", "Cerró. —Un momento, por favor —dijo, y se fue."),
    ]
    fine = ["Aun así, vino.", "Lo juzgó estricta, mas no indiferente.", "Acabamos de llegar.", "¿Que no vienes?",
            "Es mi… mi espada.", "Y el... el objeto cayó.", "El Land Dragon rugió.", "¡El, eh, enviado llegó!",
            "¿La ves?", "Ivan sonrió.", "Lo echo de menos.", "No ha lugar.", "Seguro que vendrá.",
            "La cuenta que pagó era alta.", "Me alegro de que vengas.", "Habían muerto muchos.",
            "Subió al rango A el año pasado.", "Son 3,5 kilos.", "Re:Zero es genial.", "¿”amiga” es la palabra?",
            "Bueno...", "Trajo pan, leche, etc., y se fue.", "—¿Qué? —preguntó.", "—Ya veo —dijo—. Vamos.",
            "¿Cómo… No, da igual.", "—¿No sería lo mejor──", "“¿Eh~...”.", "Lo vio el Dr. ramírez.",
            "Un arma simple: un tubo que no parece robusto.",  # Mitsuha: «tubo» es el nombre
            # Mitsuha: la exclamación sigue tras el punto, o el punto es de un número o una sigla
            "¡Oh, wow. Esos son barcos, sin duda!", "Gracias por leer ¡Ahorrando 80.000 oros!", "¡G.I. Samurai ya existe!",
            # Revisión de los 41 libros de muestra: «¿como» de comparación y «¿que» que repite lo dicho
            "¿Como tú? ¿Demonios, quieres decir?", "—¿Como qué?", "¿Como el Sr. Lyp Bariel?",
            "¿Qué? ¿Que el Maestro me está usando?", "¿Que habrá personas que simularán ataques para eso?",
            "¿Y que Mitsuha fundó una empresa?",
            # La palabra citada, «Oh my», frase dicha palabra a palabra, títulos ingleses, risas
            "Las palabras clave fueron “podría” y “si”, nada más.", "Empiezan con “Mi”, como ella.", "Oh mi. ¡Bienvenido!",
            "¡Ese! ¡Es! ¡El! ¡Problema!", "Dónde. Son. El. ¡¿Niños?!", "Lo leí en The Legend of the Heroes hoy.",
            "Hi-ha… Ahi-ha, hi-hi.",
            # Mitsuha: “ y ” sueltas que hacen de raya; Re Zero: signos revueltos
            "La palabra “Torre “ probablemente era mejor.", "“¡El Kalliad “ el buque insignia “ avisa!”, gritó.", "Por mis valiosas piezas” quiero decir, amigas!",
            "—¿¡Qué…¡?", "¿Por qué estarían?¡ campo de prácticas, dices?",
            # Maryoku: la raya cierra el inciso; Re Zero: narración y luego el diálogo
            "Los materiales —huesos, pieles, etc.— que quedaron.", "El guardia contestó, ―tengo entendido que sí.",
            # Mitsuha: coma o punto antes de la raya del narrador; ya lo arregla la limpieza tipográfica del EPUB
            "—Sí, — respondió el soldado, —un buque llegó.", "—Está muerto. —señaló Ferris—. Vamos.",
            # Mitsuha: el signo de cierre falta antes de la comilla o el paréntesis, no al final
            "“¡Esa sí que es una gran noticia,” celebró Mitsuha dando saltos.", "¡Quizás usan una aleación diferente)."]
    texts = [t for t, _, _ in cases] + fine
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, html.escape(t, quote=False))
                                                            for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])
    kinds = {kind for _, kind, _ in cases}
    report = [i for i in convert.quality_report(book) if i.kind in kinds]
    found = sorted((i.block, i.kind) for i in report)
    assert found == [(k + 1, kind) for k, (_, kind, _) in enumerate(cases)], [
        (i.block, i.kind, texts[i.block - 1]) for i in report if (i.block, i.kind) not in
        [(k + 1, kind) for k, (_, kind, _) in enumerate(cases)]] or found
    assert all(i.level == "Menor" and i.after and i.problem and i.solution for i in report)
    for issue in sorted(report, key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    got = [html.unescape(b.html) for b in book.blocks[1:len(cases) + 1]]
    assert got == [fixed for _, _, fixed in cases], [(g, f) for g, (_, _, f) in zip(got, cases) if g != f]


def _typo_book(texts):
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, html.escape(t, quote=False))
                                                            for t in texts]
    return convert.Book("Libro", "", b"", blocks, [0])


def check_typo_cases(kind, cases, fine, **options):
    """cases [(texto, arreglado)] avisan de kind y su arreglo los deja así; fine no avisa."""
    texts = [t for t, _ in cases] + fine
    book = _typo_book(texts)
    report = [i for i in convert.quality_report(book, **options) if i.kind == kind]
    found = sorted(i.block for i in report)
    assert found == list(range(1, len(cases) + 1)), [(i.block, texts[i.block - 1]) for i in report]
    assert all(i.level == "Menor" and i.after and i.problem and i.solution for i in report)
    for issue in sorted(report, key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    got = [html.unescape(b.html) for b in book.blocks[1:len(cases) + 1]]
    assert got == [fixed for _, fixed in cases], [(g, f) for g, (_, f) in zip(got, cases) if g != f]


def check_dialog_cases(cases, fine):
    """La puntuación del inciso del narrador la arregla la limpieza tipográfica del EPUB: cases [(texto, arreglado)]
    salen arreglados y sin aviso (ya no hace falta); fine no cambia."""
    assert [convert._typography(t) for t, _ in cases] == [f for _, f in cases], [convert._typography(t) for t, _ in cases]
    assert [convert._dialog_fix(t) for t in fine] == fine, [convert._dialog_fix(t) for t in fine]
    assert not [i for i in convert.quality_report(_typo_book([t for t, _ in cases] + fine)) if i.kind == "dialog"]


def test_quality_report_leaves_narration_after_aside():
    """Tras «—dijo él.» casi siempre sigue narración, no diálogo (Mitsuha 1: 31 de 31, Re Zero 1: 16 de 16): no se
    pide raya de cierre. El punto antes del inciso sí se corrige."""
    check_dialog_cases([("—Ven. —dijo él.", "—Ven —dijo él.")],
                       ["—Ven —dijo él. Luego se fue.", "—No te muevas —dijo la chica—. Podía verse en sus ojos.",
                        "—Ven —dijo él.", "—Ven —dijo él—. Vamos ya."])


def test_quality_report_finds_english_quotes_in_dialogue():
    """Comillas inglesas en una cita dentro de un diálogo. Solo avisan cuando la limpieza tipográfica del EPUB
    no las arregla sola: la comilla pegada a los dos puntos, a la coma o a la palabra, que la tipografía lee
    como cierre («—Dijo:»Hola»»). Un párrafo sin raya inicial, una comilla simple o una que no cierra en el
    mismo párrafo no avisan."""
    check_typo_cases("dialog-quotes", [
        ("—Dijo:“Hola” y se fue.", "—Dijo: «Hola» y se fue."),
        ("—Dijo,\"Hola\" y se fue.", "—Dijo, «Hola» y se fue."),
        ("—Dijo;“Hola” y se fue.", "—Dijo; «Hola» y se fue."),
        ("—Pensó:“No puede ser”.", "—Pensó: «No puede ser»."),
        ("—Exclamó:“¡Hola!”", "—Exclamó: «¡Hola!»"),
        ("—Dijo:“Hola” y “adiós”.", "—Dijo: «Hola» y «adiós»."),
        ("—Le dijo a Ana“Hola”.", "—Le dijo a Ana «Hola»."),
    ], [
        "—Dijo “Hola” y se fue.",  # la tipografía ya las convierte: no hace falta avisar
        "—Dijo \"Hola\" y se fue.",
        "—Dijo: «Hola» y se fue.",
        "—Dijo «Hola» y se fue.",
        "—Dijo ‘Hola’ y se fue.",  # comilla simple: no es una cita inglesa
        "—Dijo “Hola y se fue.",  # no cierra en el párrafo
        "—«Dijo “Hola” ayer».",  # dentro de «…» la cita va con “…” (RAE)
        "—Ana dijo: «No puedo más» y se fue.",  # diálogo ya bien puntuado
        "—«Hola» —dijo Ana—, ¿qué tal?",
        "“Hola” —dijo.",  # sin raya inicial
        "Dijo “Hola” y se fue.",
        "—Oni\"s y dragones.",  # apóstrofo suelto, no una pareja
        "—Oni\"s y Dragon\"s.",  # dos apóstrofos: emparejarlos partiría las palabras
        "—Dijo:“Ella dijo “no” y se fue”.",  # comillas anidadas
    ])
    # Lo de dentro de una etiqueta no es texto: un arreglo ahí rompería el enlace
    assert convert.typography._dialog_case('—Ven —<a href="x —. ana.xhtml">dijo</a> Ana.') == \
        '—Ven —<a href="x —. ana.xhtml">dijo</a> Ana.'
    assert convert.typography._dialog_case("<span>—Ven.</span> —Dijo Ana.") == "<span>—Ven.</span> —Dijo Ana."


def test_quality_report_fixes_case_after_dialogue_aside():
    """Inciso del narrador: el verbo de habla va en minúscula tras su raya aunque el diálogo acabe en ? ! o …
    («—Vamos —Dijo Ana.»), y tras el cierre «—. » la narración sigue en mayúscula («—Vale —dijo—. vámonos.»).
    Un nombre propio («—Vamos —Ana sonrió.»), la primera raya del diálogo y un punto antes del inciso no se tocan;
    una raya sin cerrar al final del párrafo tampoco se avisa, porque en español no se cierra."""
    check_typo_cases("dialog-case", [
        ("—Vamos —Dijo Ana.", "—Vamos —dijo Ana."),
        ("—¿Vienes? —Preguntó.", "—¿Vienes? —preguntó."),
        ("—¡Ven! —Gritó ella.", "—¡Ven! —gritó ella."),
        ("—No lo sé… —Murmuró.", "—No lo sé… —murmuró."),
        ("—Ya veo —Respondió—, y se fue.", "—Ya veo —respondió—, y se fue."),
        ("—Vale —dijo—. vámonos.", "—Vale —dijo—. Vámonos."),
        ("—Claro —Comentó—. espera.", "—Claro —comentó—. Espera."),
        ("—Es tarde —Añadió—. nos vamos.", "—Es tarde —añadió—. Nos vamos."),
    ], [
        "—Vamos —dijo Ana.",
        "—¿Vienes? —preguntó.",
        "—Vale —dijo—. Vámonos.",
        "—Vamos —Ana sonrió.",  # nombre propio: no es un verbo de habla
        "—Vamos —dijo Ana—. Luego se fue.",
        "—Vamos. —Dijo Ana.",  # el diálogo terminó en punto: no se toca
        "—Dijo Ana, y se fue.",  # la primera raya abre el diálogo
        "—Vamos —sonrió Ana.",  # sonreír no es verbo de habla
        "—Vamos —dijo Ana sin mirar.",  # inciso al final del párrafo: no se pide raya de cierre
        "Cerró. —Un momento, por favor —dijo, y se fue.",
    ])


def test_quality_report_moves_dash_after_exclamation():
    """Making Magic traducido por DeepSeek: «—¡Por favor… Creación!— Y aquello…»: tras ! o ? acaba lo que se dice y
    la narración que sigue abre con su raya pegada: «…Creación! —Y aquello…». Con minúscula es un inciso: no."""
    check_dialog_cases([("—¡Por favor, Creación!— Y aquello fue una fruta.",
                         "—¡Por favor, Creación! —Y aquello fue una fruta."),
                        ("—¿Vienes?—Ella no respondió.", "—¿Vienes? —Ella no respondió.")],
                       ["—¡Ven! —dijo él.", "—¡Ven! —Y se fue.", "Gritó: ¡Fuego!—"])


def test_quality_report_finds_calques():
    """Calcos del inglés de frase fija: «en base a», «tomar lugar», «hacer sentido», «en orden de» + infinitivo."""
    check_typo_cases("calque", [
        ("Lo hizo en base a eso.", "Lo hizo con base en eso."),
        ("La boda tomó lugar ayer.", "La boda tuvo lugar ayer."),
        ("Eso no hace sentido.", "Eso no tiene sentido."),
        ("Hace sentido, ¿no?", "Tiene sentido, ¿no?"),
        ("Corrió en orden de llegar antes.", "Corrió para llegar antes.")],
        ["Tomó su lugar en la mesa.", "Fueron en orden de llegada.", "Eso me hace sentir mal."])


def test_quality_report_finds_needless_capitals():
    """Días, meses y tratamientos en mayúscula a mitad de frase; los títulos de fantasía («el Señor Demonio»)
    y los que también son nombres («Abril», «Domingo») no."""
    check_typo_cases("uppercase", [
        ("Llegó el Lunes por la mañana.", "Llegó el lunes por la mañana."),
        ("Nació en Enero, creo.", "Nació en enero, creo."),
        ("Habló con el Señor Pérez ayer.", "Habló con el señor Pérez ayer.")],
        ["Lunes. Otra vez.", "Apareció el Señor Demonio.", "Lo dijo el Rey Demonio.", "Fue a la casa de Abril.",
         "Habló con Domingo ayer.", "Gracias, Señor."])


def test_quality_report_unpaired_and_repeated_marks():
    """Más de tres signos seguidos sobran; comillas o paréntesis sin pareja avisan para revisar, sin arreglo, salvo
    emoticonos, enumeraciones y citas que siguen en el párrafo siguiente."""
    check_typo_cases("punct", [("¡¡¡¡No!!!!", "¡¡¡No!!!"), ("¿¿¿¿Qué????", "¿¿¿Qué???")], ["¡¡¡No!!!", "¿Eh?!"])
    texts = ["Dijo «hola y se fue.", "Lo vio (de lejos y calló.", "Ella dijo «sí».", "¿Qué? :)",
             "a) primero esto.", "Era así: «primero lo uno,", "»y luego lo otro».", "Lo dijo así.)"]
    book = _typo_book(texts)
    report = [i for i in convert.quality_report(book) if i.kind == "unpaired"]
    assert [i.block for i in report] == [1, 2, 8], [(i.block, texts[i.block - 1]) for i in report]
    assert all(i.level == "Revisar" and i.edit is None for i in report)
    assert report[0].span == (5, 6), report[0].span  # el subrayado del editor, en la «
    # Kage, Maryoku: diálogo de varios párrafos que solo cierra el último; párrafo partido por el PDF ("Zenis.”");
    # Nageki: comilla recta que cierra la curva
    fine = ["“Bien. En ese caso será el almuerzo", "Zenis.”", "“Primero lo uno.", "“Y luego lo otro.”",
            '“Lo siento mucho, pero deberíamos empezar."']
    assert not [i for i in convert.quality_report(_typo_book(fine)) if i.kind == "unpaired"]
    # El mismo signo sin cerrar en más de 20 párrafos es el estilo del libro (Maryoku): no se avisa ninguno
    style = ["“Hola, ¿qué tal?", "Ella sonrió."] * 21
    assert not [i for i in convert.quality_report(_typo_book(style)) if i.kind == "unpaired"]
    assert len([i for i in convert.quality_report(_typo_book(style[:40])) if i.kind == "unpaired"]) == 20


def test_quality_report_echoes_only_when_asked():
    """Ecos: la misma palabra cerca, solo si se piden; ni nombres, ni repetición buscada, ni palabras comunes."""
    texts = ["Miró la puerta y luego volvió a mirar la puerta cerrada.", "Espera, espera, ¡espera!",
             "Subaru dijo que Subaru no vendría.", "Estaba cansado y estaba triste."]
    book = _typo_book(texts)
    assert not [i for i in convert.quality_report(book) if i.kind == "echo"]
    report = [i for i in convert.quality_report(book, echoes=True) if i.kind == "echo"]
    assert [(i.block, i.level, i.edit) for i in report] == [(1, "Menor", None)], [(i.block, i.title) for i in report]
    start, end = report[0].span
    assert texts[0][start:end] == "puerta" and start > texts[0].index("puerta"), report[0].span


def test_quality_report_glossary():
    """Glosario de la serie: un nombre que es un término con otras tildes o una letra distinta avisa, con arreglo;
    los cortos («Ram» frente a «Rem»), las formas que también están en el glosario y las de honorífico, no."""
    texts = ["Ayer vi a Emilía en la plaza.", "Luego llegó Reinhart con la espada.", "Mañana vendrá Emilia otra vez.",
             "Hoy vi a Rem y a Ram juntas.", "La saludó Emilia-sama al llegar.", "Vino Felis con Felix."]
    book = _typo_book(texts)
    glossary = ["Emilia", "Reinhard", "Rem", "Felix", "Felis"]
    assert not [i for i in convert.quality_report(book) if i.kind == "glossary"]
    report = [i for i in convert.quality_report(book, glossary=glossary) if i.kind == "glossary"]
    assert [(i.block, i.level) for i in report] == [(1, "Menor"), (2, "Menor")], [(i.block, i.problem) for i in report]
    assert "«Emilia»" in report[0].problem and "«Emilía»" in report[0].problem
    for issue in sorted(report, key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    assert [b.html for b in book.blocks[1:3]] == ["Ayer vi a Emilia en la plaza.", "Luego llegó Reinhard con la espada."]
    names = convert.proper_names(book)
    assert names["Emilia"] == 2 and "Luego" not in names and "Hoy" not in names, names


def test_quality_report_finds_lowercase_after_period_and_missing_end():
    """Minúscula tras un punto (no tras una abreviatura ni puntos suspensivos) y párrafo sin punto final al que
    sigue otro en mayúscula: avisos sin arreglo automático, porque puede sobrar el punto o faltar texto."""
    texts = ["Lo dejó en la mesa. luego se fue.", "Trajo pan, etc. y se fue... luego volvió.",
             "Necesitamos una opinión de un tercero sin dudarlo", "Hubiera sido genial.",
             "Clic", "Nada más.", "La identidad verdadera de Jack el", "destripador asustaba.", "Era el final del libro",
             # Maryoku y Re Zero: fichas de estado y créditos, una línea por dato
             "TÍTULO: Diosa de la aldea pionera, aventurera de rango C", "NIVEL: 60",
             "Edición de las ilustraciones en español: Kaori - Luilgo", "Corrección: HaruK"]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])
    found = [(i.block, i.kind, i.edit) for i in convert.quality_report(book) if i.kind in ("capital", "end")]
    assert found == [(1, "capital", None), (3, "end", None)], found


def test_quality_report_finds_inline_notes():
    """Una nota del traductor entre paréntesis dentro del texto se propone como nota emergente; un paréntesis
    normal no."""
    texts = ["Comió un onigiri (N.T.: bola de arroz) enorme.", "Dijo [NdT: en japonés] adiós.",
             "Ella (Nota del traductor: es su hermana) sonrió.", "(No te preocupes) dijo.", "Era (N.T.: a (b) c) así."]
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts]
    book = convert.Book("Libro", "", b"", blocks, [0])
    report = [i for i in convert.quality_report(book) if i.kind == "note"]
    assert [i.block for i in report] == [1, 2, 3], [(i.block, i.after) for i in report]
    for issue in sorted(report, key=lambda i: -i.edit[0]):
        convert.edit_section(book, *issue.edit)
    assert [b.html for b in book.blocks[1:4]] == ['Comió un onigiri<span class="nota">bola de arroz</span> enorme.',
                                                  'Dijo<span class="nota">en japonés</span> adiós.',
                                                  'Ella<span class="nota">es su hermana</span> sonrió.'], book.blocks


def test_replace_text():
    """Reemplazar en los párrafos: sin distinguir mayúsculas pero respetando la del principio, palabra completa
    si se pide, sin romper <i>, <b> ni las notas, y solo en los bloques pedidos. Los títulos no se tocan."""
    B = convert.Block
    blocks = [B("heading", 1, "Dijó"), B("p", 1, "Dijó que <i>dijó</i> algo."),
              B("p", 1, convert._inline("Nota: dijó[Nota: dijó]")), B("p", 1, "Contradijó."), B("p", 1, "Nada.")]
    book = convert.Book("Libro", "", b"", blocks, [0])
    edits = convert.replace_text(book, "dijó", "dijo", word=True)
    assert [e[:2] for e in edits] == [(1, 2), (2, 3)], edits
    assert edits[0][2] == "Dijo que <i>dijo</i> algo." and edits[1][2] == "Nota: dijo[Nota: dijo]", edits
    loose = convert.replace_text(book, "dijó", "dijo", blocks=[3, 4])
    assert loose == [(3, 4, "Contradijo.")], loose
    assert convert.replace_text(book, "nota", "aviso") == [(2, 3, "Aviso: dijó[Nota: dijó]")]


def test_window_echoes_and_glossary_in_quality_report():
    """«Opciones del informe…» → «Buscar ecos» añade los ecos al informe abierto; el glosario guardado va en la
    revisión y el informe avisa de la variante; «Añadir nombres de este tomo» propone los frecuentes."""
    from PySide6.QtWidgets import QPushButton
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Miró la puerta y luego volvió a mirar la puerta cerrada."),
              B("p", 1, "Ayer vi a Emilía en la plaza.")] + [B("p", 2, "Luego vino Emilia a verla.")] * 5
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    window.quality()
    root.update()
    parts = root.dialogs()[-1].parts
    titles = lambda: [parts["table"].set(i, "title") for i in parts["rows"]()]
    without = titles()
    parts["echoes"].click()  # «Opciones del informe…»
    root.update()
    dialog = window.options_window
    dialog.parts["widgets"]["echoes"].setChecked(True)
    dialog.parts["accept"]()
    root.update()
    with_echoes = titles()
    window.edit_glossary()
    root.update()
    glossary_win, text, save = window.glossary_window
    [add] = [b for b in glossary_win.findChildren(QPushButton) if b.text() == "Añadir nombres de este tomo"]
    add.click()
    proposed = text.toPlainText()
    save()
    root.update()
    state = window.review_state()
    echoes_saved = window.settings.get("echoes")
    kinds = [i.kind for i in window.quality_report()]
    window.close()
    assert "Palabra repetida cerca" not in without and "Palabra repetida cerca" in with_echoes, (without, with_echoes)
    assert proposed == "Emilia  # 5 veces", proposed
    # Los ecos son de la aplicación (Opciones → Informe de calidad), no del libro
    assert state["glossary"] == ["Emilia"] and "echoes" not in state and echoes_saved is True, state
    assert "glossary" in kinds and "echo" in kinds, kinds


def test_quality_score_and_export():
    """La nota resta 10, 3 o 1 por aviso según su gravedad, cada 10 000 palabras, entre 0 y 100. El informe se
    exporta a .csv para Excel («;», UTF-8 con BOM) y a .html que escapa el texto del libro."""
    issue = lambda level, text: convert.Issue("x", 1, 7, level, "Aviso <b>", "Problema", "Solución", text)
    report = [issue("Grave", "Tom & <Jerry>"), issue("Revisar", "a"), issue("Menor", "«b»")]
    assert convert.quality_score(report, 10000) == 86
    assert convert.quality_score(report, 1000) == 0 and convert.quality_score([], 0) == 100
    csv_path, html_path = TMP / "informe.csv", TMP / "informe.html"
    convert.export_report(report, csv_path, "Libro", 86)
    convert.export_report(report, html_path, "Libro & Co", 86)
    raw = csv_path.read_bytes()
    page = html_path.read_text(encoding="utf-8")
    assert raw.startswith(b"\xef\xbb\xbf") and raw.decode("utf-8-sig").splitlines()[1] == \
        "Grave;7;Aviso <b>;Problema;Solución;Tom & <Jerry>", raw[:200]
    assert "Nota 86/100" in page and "Tom &amp; &lt;Jerry&gt;" in page and "Libro &amp; Co" in page, page[:400]
    assert "<Jerry>" not in page


def test_window_quality_report_fits_a_laptop_screen():
    """En 1366x768 (728 px libres) el informe cabe: el detalle se desplaza (entero pedía 752 px de alto) con los
    botones siempre a la vista, y cada grupo de la lista es un encabezado en negrita de lado a lado, sin la columna
    de gravedad que repetía «● Menor» en cada fila."""
    from PySide6.QtWidgets import QScrollArea

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Ella abrió la puerta y dijo que"), B("p", 2, "nadie vendría."),
              B("p", 2, "12"), B("p", 3, "Texto. " * 60), B("p", 3, "13")]
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    window.quality()
    root.update()
    win = root.dialogs()[-1]
    parts = win.parts
    table = parts["table"]
    group = table.rows[table.get_children()[0]]
    found = (win.minimumSizeHint().height(), table.columns, group.isFirstColumnSpanned(), group.font(0).bold())
    scrolled = [name for name in ("fix", "all", "edit", "ignore")
                if isinstance(parts[name].parentWidget().parentWidget(), QScrollArea)]
    window.close()
    assert found[0] <= 450, found  # sin pantalla la letra es menor: antes pedía 579 aquí y 752 en Windows
    assert found[1:] == (["title", "where", "page"], True, True), found
    assert not scrolled, scrolled


def test_window_quality_report_without_issues_says_so():
    """Sin avisos, el informe no enseña una lista y un detalle vacíos: dice en el medio que todo está en orden y
    esconde las barras de tipos y la franja de capítulos. Con avisos pero un filtro sin ninguno, dice eso."""
    B = convert.Block
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"),
                                                     *[B("p", 1, f"Ella abrió la puerta {n} y salió a la calle.")
                                                       for n in range(10)]], [0]))
    window.quality()
    root.update()
    parts = root.dialogs()[-1].parts
    clean = (parts["empty"].isVisible(), parts["table"].isVisible(), parts["bars"].isVisible(),
             parts["strip"].isVisible(), parts["empty_title"].text())
    window.close()
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", [B("heading", 1, "Capítulo 1"), B("p", 1, "Que haces?")], [0]))
    window.quality()
    root.update()
    parts = root.dialogs()[-1].parts
    found = (parts["empty"].isVisible(), parts["table"].isVisible())
    parts["chips"]["Graves"].click()
    root.update()
    filtered = (parts["empty"].isVisible(), parts["empty_title"].text())
    window.close()
    assert clean == (True, False, False, False, "Todo en orden"), clean
    assert found == (False, True), found
    assert filtered == (True, "Ningún aviso con este filtro"), filtered


def test_window_quality_dialog_score_and_export():
    """El informe dice la nota del libro y «Exportar…» guarda el .html con los avisos no ignorados."""
    from lnc.ventana import app

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Ella abrió la puerta y dijo que"), B("p", 2, "nadie vendría."),
              B("p", 2, "12")]
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    window.quality()
    root.update()
    parts = root.dialogs()[-1].parts
    summary, score = parts["summary"].text(), parts["ring"].score
    out = TMP / "exportado.html"
    asked = []
    original = app.filedialog.asksaveasfilename
    app.filedialog.asksaveasfilename = lambda **options: asked.append(options) or str(out)
    try:
        [export] = [b for b in root.dialogs()[-1].findChildren(app.QPushButton) if b.text() == "Exportar…"]
        export.click()
    finally:
        app.filedialog.asksaveasfilename = original
    window.close()
    page = out.read_text(encoding="utf-8")
    assert score == 0 and not summary.startswith("Nota"), (score, summary)  # 2 avisos «Revisar» en 11 palabras
    assert "Párrafo partido" in page and "Número suelto" in page, page[:300]
    assert asked[0]["initialfile"].endswith("informe de calidad.html"), asked


def test_window_quality_report_says_where_and_opens_the_editor_on_the_problem():
    """El informe dice el capítulo, el subtítulo y el número de párrafo de cada aviso; «Abrir en el editor» (o doble
    clic) abre ese capítulo con el trozo exacto del aviso elegido y su barra, no solo el cursor en el párrafo.
    Maryoku 1: «¿Viene alguien, Señora Bruja?» abría el editor sin marcar «Señora»."""
    from lnc.ventana import app

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 0: El discípulo regresa"), B("p", 1, "Primero llegó la carta."),
              B("heading", 2, "Lado de Teto"), B("p", 2, "Ella miró."), B("p", 2, html.escape("“¿Viene alguien, Señora Bruja?”, me preguntó Teto.")),
              B("heading", 3, "Capítulo 1: Otro día"), B("p", 3, "Nada más.")]
    doc = pymupdf.open()
    for n in range(3):  # el editor muestra la página del PDF de cada párrafo
        add_page(doc, n + 1, [])
    doc.save(TMP / "donde.pdf")
    root, window = visible_window()
    window.pdf = TMP / "donde.pdf"
    window.show_book(convert.Book("Libro", "", b"", blocks, [0, 5]))
    window.quality()
    root.update()
    dialog = root.dialogs()[-1]
    parts = dialog.parts
    table = parts["table"]
    row = next(i for i in parts["rows"]() if table.set(i, "title") == "Mayúscula innecesaria")
    table.selection_set(row)
    root.update()
    where, place = table.set(row, "where"), parts["place"].text()
    parts["edit"].click()
    root.update()
    editor = window.text_editor
    chosen = editor.sheet.textCursor().selectedText()
    bar = editor.issue_frame.isVisible(), editor.issue_title.text()
    title = editor.win.windowTitle()
    editor.win.done(0)
    window.close()
    assert where == "Capítulo 0 · párr. 3", where
    assert place == "Capítulo 0: El discípulo regresa › Lado de Teto · párrafo 3 de 3 · pág. 2", place
    assert chosen == "Señora", chosen
    assert bar == (True, "● Menor · Mayúscula innecesaria"), bar
    assert title.startswith("Texto · Capítulo 0"), title


def test_window_quality_report_editor_in_a_book_without_rows():
    """Libro sin ningún título ni ilustración: la lista está vacía y el editor se abre por filas. «Abrir en el
    editor» del informe daba «tuple index out of range»; ahora explica qué hacer."""
    from lnc.ventana import app

    B = convert.Block
    blocks = [B("p", 1, "Primero llegó la carta."), B("p", 1, html.escape("“¿Viene alguien, Señora Bruja?”, dijo."))]
    doc = pymupdf.open()
    add_page(doc, 1, [])
    doc.save(TMP / "sin-filas.pdf")
    root, window = visible_window()
    window.pdf = TMP / "sin-filas.pdf"
    window.show_book(convert.Book("Libro", "", b"", blocks, []))
    shown, saved = [], app.messagebox.showinfo
    app.messagebox.showinfo = lambda title, message, **_: shown.append(message)
    try:
        assert not window.tree.get_children()
        window.quality()
        root.update()
        parts = root.dialogs()[-1].parts
        table = parts["table"]
        table.selection_set(parts["rows"]()[0])
        root.update()
        parts["edit"].click()
        root.update()
    finally:
        app.messagebox.showinfo = saved
    editor = window.text_editor
    window.close()
    assert editor is None, editor
    assert shown and "aún no tiene ninguno" in shown[0], shown


def test_window_quality_report_previews_fixes_and_undo():
    """El informe muestra problema, solución, el párrafo y el arreglo como diff; «Arreglar todos» enseña antes
    los cambios con su casilla y quita los marcados de una vez, Ctrl+Z los devuelve, y el botón de la barra inferior
    cuenta los avisos. Los avisos van agrupados por tipo, con su cuenta."""
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Ella abrió la puerta y dijo que"), B("p", 2, "nadie vendría."),
              B("p", 2, "12"), B("p", 3, "Texto. " * 60), B("p", 3, "13")]
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    button = window.quality_btn.text()
    window.quality()
    root.update()
    parts = root.dialogs()[-1].parts
    table = parts["table"]
    before, after = parts["previews"]["before"], parts["previews"]["after"]
    listed = [table.set(i, "title") for i in parts["rows"]()]
    groups = [table.set(i, "title") for i in table.get_children()]
    table.selection_set("0")  # el párrafo partido
    root.update()
    shown = (before.toPlainText(), after.toPlainText(), after.toHtml())
    table.selection_set("1")  # el primer número de página
    root.update()
    fix_all = parts["all"]
    label = fix_all.text()
    fix_all.click()
    root.update()
    confirm = window.fix_all_window.parts
    choices = confirm["list"].count()
    confirm["go"]()
    root.update()
    fixed = ([b.html for b in window.book.blocks], [table.set(i, "title") for i in parts["rows"]()],
             window.quality_btn.text())
    window.undo()
    undone = [b.html for b in window.book.blocks]
    window.close()
    assert button == "▲ 3 por revisar", button
    assert listed == ["Número suelto", "Número suelto", "Párrafo partido"], listed  # el tipo con más, primero
    assert groups == ["Número suelto (2)", "Párrafo partido (1)"], groups
    assert shown[0] == "nadie vendría." and "dijo que ¶" in shown[1] and "line-through" in shown[2], shown
    assert label == "Arreglar todos (2)" and choices == 2, (label, choices)
    assert "12" not in fixed[0] and "13" not in fixed[0] and fixed[1] == ["Párrafo partido"], fixed
    assert fixed[2] == "▲ 1 por revisar", fixed
    assert undone == [b.html for b in blocks], undone


def test_window_quality_report_filters_and_chosen_fixes():
    """Las fichas de gravedad, las barras de tipos y la franja de capítulos filtran la lista; «Arreglar todos» con
    un cambio desmarcado arregla solo los marcados."""
    from PySide6.QtCore import Qt
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Que haces?"), B("p", 1, "12"), B("p", 1, "Dónde estás?"),
              B("heading", 2, "Capítulo 2"), B("p", 2, "Quién eres?"), B("p", 2, "13")]
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0, 4]))
    window.quality()
    root.update()
    parts = window.quality_window.parts
    table = parts["table"]
    kinds = lambda: [parts["state"]["report"][int(i)].kind for i in parts["rows"]()]
    everything = sorted(kinds())
    parts["chips"]["Menores"].click()
    minors = set(kinds())
    parts["chips"]["Todos"].click()
    parts["bars"].picked.emit("number")
    numbers = kinds()
    parts["clear"].click()
    parts["strip"].picked.emit(1)  # el capítulo 2
    second = sorted(kinds())
    parts["clear"].click()
    opening = next(i for i in parts["rows"]() if parts["state"]["report"][int(i)].kind == "opening")
    table.selection_set(opening)
    root.update()
    parts["all"].click()
    confirm = window.fix_all_window.parts
    confirm["list"].item(0).setCheckState(Qt.CheckState.Unchecked)
    confirm["go"]()
    root.update()
    html_now = [b.html for b in window.book.blocks]
    window.close()
    assert everything == ["number", "number", "opening", "opening", "opening", "short", "short"], everything
    assert minors == {"opening"} and numbers == ["number", "number"], (minors, numbers)
    assert second == ["number", "opening", "short"], second
    assert html_now[1] == "Que haces?" and html_now[3] == "¿Dónde estás?" and html_now[5] == "¿Quién eres?", html_now


def test_regex_replacements_and_counts():
    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Cap 1"),
                                           convert.Block("p", 1, "Onii-chan y Oniichan y Onii chan.")], [0])
    rules = [("re:Onii[- ]?chan", "Onii-chan"), ("re:(", "x"), ("Cap", "Capítulo")]
    counts = convert.count_matches(book, rules)
    assert counts[0] == ("re:Onii[- ]?chan", 3) and "no válida" in counts[1][1] and counts[2] == ("Cap", 1), counts
    out = TMP / "regex.epub"
    convert.write_epub(book, [(0, "Cap 1")], out, replacements=rules)  # la regla mala se salta
    text = epub_file(out, "OEBPS/sec001.xhtml")
    assert "<p>Onii-chan y Onii-chan y Onii-chan.</p>" in text and "Capítulo 1" in text, text


def test_regex_replacements_keep_entities_groups_and_tags_safe():
    """Una regex con «\\g<1>» funciona; «;» no rompe «&amp;»; una plantilla «\\074script\\076» no mete
    etiquetas; «\\2» con un solo grupo se avisa y se salta en vez de parar la conversión."""
    book = convert.Book("Libro", "", b"", [convert.Block("heading", 1, "Cap 1"),
                                           convert.Block("p", 1, "Tom &amp; Jerry; Rem-kun.")], [0])
    rules = [(r"re:(\w+)-kun", r"\g<1>-san"), ("re:;", ","), ("re:Jerry", r"\074script\076"), (r"re:(Tom)", r"\2")]
    counts = convert.count_matches(book, rules)
    assert [n for _, n in counts[:3]] == [1, 1, 1] and "no válida" in counts[3][1], counts
    out = TMP / "regex-seguras.epub"
    convert.write_epub(book, [(0, "Cap 1")], out, replacements=rules)
    text = epub_file(out, "OEBPS/sec001.xhtml")
    assert "<p>Tom &amp; &lt;script&gt;, Rem-san.</p>" in text, text


def test_edit_section_keeps_pages_of_unchanged_paragraphs():
    """Corregir una errata no cambia la página de los demás párrafos: la lista de páginas del EPUB y el
    panel del PDF del editor dependen de ella. Lo corregido en su sitio conserva la suya; lo nuevo toma la del
    párrafo anterior."""
    doc = pymupdf.open()
    texts = ("El primer parrafo de la pagina uno.", "El segundo parrafo de la pagina dos.",
             "El tercer parrafo de la pagina tres.")
    for n, text in enumerate(texts, 1):
        title = [(72, 100, "Capitulo 1: Inicio", 20, "helv")] if n == 1 else []
        add_page(doc, n, title + [(92, 140, text, 11, "cour")])
    path = TMP / "paginas.pdf"
    doc.save(path)
    book = convert.analyze(path)
    start, end = book.candidates[0] + 1, len(book.blocks)
    text = convert.section_text(book, start, end).replace("pagina dos.", "pagina dos!") + "\n\nNuevo."
    convert.edit_section(book, start, end, text)
    pages = [b.page for b in book.blocks[start:]]
    assert pages == [1, 2, 3, 3], pages


def test_edit_section_repeated_paragraphs_keep_their_own_element():
    """Re:Zero 1 (EPUB japonés): «「────ッ」» sale dos veces en el capítulo. Sin cambios, cada una sigue siendo su
    elemento del EPUB (página y src); antes las dos tomaban el de la primera y la pestaña EPUB del editor (y el EPUB
    guardado) la ponía donde no iba."""
    blocks = [convert.Block("heading", 1, "Cap 1", src=("a.xhtml", 0, 5, 0, 9)),
              convert.Block("p", 1, "「────ッ」", src=("a.xhtml", 10, 15, 9, 20)),
              convert.Block("p", 1, "Texto.", src=("a.xhtml", 20, 25, 20, 30)),
              convert.Block("p", 2, "「────ッ」", src=("b.xhtml", 10, 15, 9, 20))]
    book = convert.Book("Libro", "", b"", blocks, [0])
    convert.edit_section(book, 0, 4, convert.section_text(book, 0, 4))
    assert [(b.page, b.src[0]) for b in book.blocks] == [(1, "a.xhtml"), (1, "a.xhtml"), (1, "a.xhtml"),
                                                         (2, "b.xhtml")], book.blocks


def test_edit_section_translated_paragraphs_keep_page_and_box():
    """Witch vol. 1 traducido con DeepSeek: tras «Aplicar al libro» el editor no recuadraba nada en el PDF, porque
    cada párrafo traducido perdía su recuadro y su página, y el texto en español no se encuentra en el PDF inglés.
    Cambiado uno por uno, cada párrafo sigue siendo el mismo; unir dos no se queda el recuadro de ninguno."""
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Chapter 1: Start", 20, "helv"), (92, 140, "The first paragraph is here.", 11, "cour")])
    add_page(doc, 2, [(92, 140, "The second paragraph is here.", 11, "cour")])
    add_page(doc, 3, [(92, 140, "The third paragraph on page three.", 11, "cour")])
    path = TMP / "traducido.pdf"
    doc.save(path)
    book = convert.analyze(path)
    start, end = book.candidates[0], len(book.blocks)
    before = [(b.page, b.rect) for b in book.blocks[start:end]]
    assert all(rect for _, rect in before) and [p for p, _ in before] == [1, 1, 2, 3], before
    spanish = ["# Capítulo 1: Inicio", "El primer párrafo está aquí.", "El segundo párrafo está aquí.",
               "El tercer párrafo en la página tres."]
    convert.edit_section(book, start, end, "\n\n".join(spanish))
    assert [(b.page, b.rect) for b in book.blocks[start:end]] == before, book.blocks[start:end]
    assert book.blocks[start].kind == "heading" and "primer" in book.blocks[start + 1].html
    joined = "\n\n".join(spanish[:1] + [spanish[1] + " " + spanish[2]] + spanish[3:])
    convert.edit_section(book, start, end, joined)
    assert not book.blocks[start + 1].rect and book.blocks[start + 2].rect == before[3][1], book.blocks[start:]


def test_paragraph_box_covers_all_its_lines_and_survives_edits():
    """El recuadro del editor sale del análisis, no de buscar el texto: la búsqueda solo cubría la primera línea
    de las últimas palabras y fallaba con "─" en vez de raya (Kage 6, pág. 15). Lo que no se toca lo conserva."""
    doc = pymupdf.open()
    add_page(doc, 1, [(72, 100, "Capitulo 1: Inicio", 20, "helv"),
                      (92, 140, line("─Primera linea del parrafo", 57), 11, "cour"),
                      (72, 154, line("Segunda linea del parrafo", 60), 11, "cour"),
                      (72, 168, "fin del parrafo.", 11, "cour"),
                      (92, 196, "Otro parrafo distinto y completo.", 11, "cour")])
    path = TMP / "recuadro.pdf"
    doc.save(path)
    book = convert.analyze(path)
    start = book.candidates[0] + 1
    first, second = book.blocks[start:start + 2]
    box = pymupdf.Rect(first.rect)
    assert box.y0 < 140 - 8 and 168 < box.y1 < 196 - 8 and box.x0 <= 72 and box.x1 > 400, box
    from lnc.ventana import app  # sin recuadro (párrafo editado), se busca: las últimas palabras cruzan de línea
    edited = convert.Block("p", 1, line("Segunda linea del parrafo", 60) + " fin del parrafo.")
    found = app.TextEditor.find_box(pymupdf.open(path)[0], edited)
    assert found and found.y0 < 154 < 168 < found.y1, found
    text = convert.section_text(book, start, len(book.blocks)).replace("distinto", "nuevo")
    convert.edit_section(book, start, len(book.blocks), text)
    assert book.blocks[start].rect == first.rect and book.blocks[start + 1].rect == second.rect, book.blocks[start + 1]


def test_window_quality_no_fix_label_is_visible_and_controls_explain():
    """Un aviso sin arreglo automático enseña «Sin arreglo automático…» fuera del área con scroll, legible, y deja
    «Arreglar» y «Arreglar todos» a la vista pero desactivados y con su ayuda; «Arreglar» no queda como un botón
    principal gris."""
    from lnc.qt import theme

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Texto de prueba. " * 250)]  # párrafo muy largo: sin arreglo
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0]))
    window.quality()
    root.update()
    win, parts = window.quality_window, window.quality_window.parts
    table = parts["table"]
    first = next(i for i in parts["rows"]() if table.set(i, "title").startswith("Párrafo muy largo"))
    table.selection_set(first)
    root.update()
    label, fix, every = parts["no_fix"], parts["fix"], parts["all"]
    top, bottom = label.mapTo(win, label.rect().topLeft()), label.mapTo(win, label.rect().bottomRight())
    inside = win.rect().contains(top) and win.rect().contains(bottom)
    fix_state = (fix.isVisible(), fix.isEnabled(), fix.toolTip(), fix.objectName())
    all_state = (every.isVisible(), every.isEnabled(), every.toolTip())
    window.close()

    def luminance(color):
        def channel(v):
            v /= 255
            return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
        r, g, b = (int(color[i:i + 2], 16) for i in (1, 3, 5))
        return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b)

    ratios = [(max(luminance(c["muted"]), luminance(c["bg"])) + 0.05) / (min(luminance(c["muted"]), luminance(c["bg"])) + 0.05)
              for c in (theme.colors(False), theme.colors(True))]
    assert label.isVisible() and inside and label.objectName() == "muted", (label.isVisible(), inside)
    assert fix_state[:2] == (True, False) and "Abrir en el editor" in fix_state[2] and fix_state[3] != "primary", fix_state
    assert all_state[:2] == (True, False) and "Abrir en el editor" in all_state[2], all_state
    assert min(ratios) >= 4.5, ratios


def test_window_quality_report_bars_and_strip_have_level_tooltips():
    """V11: en el informe de calidad, cada barra de tipos indica el nivel y la cuenta en su ayuda emergente y cada
    celda de la franja «Capítulos» muestra el capítulo y el desglose de avisos por nivel."""
    from PySide6.QtCore import QEvent, QPoint
    from PySide6.QtGui import QHelpEvent

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Que haces?"), B("p", 1, "12"), B("p", 1, "Dónde estás?"),
              B("heading", 2, "Capítulo 2"), B("p", 2, "Un párrafo limpio sin ningún problema real.")]
    root, window = visible_window()
    window.show_book(convert.Book("Libro", "", b"", blocks, [0, 4]))
    window.quality()
    root.update()
    parts = window.quality_window.parts
    bars, strip = parts["bars"], parts["strip"]
    bars.grab()  # ejercita el pintado con nivel junto a la cuenta
    strip.grab()
    bar_tips = [bars.row_tip(n) for n in range(len(bars.rows))]
    cell_tips = [strip.cell_tip(n) for n in range(len(strip.cells))]
    bar_ev = QHelpEvent(QEvent.Type.ToolTip, QPoint(10, bars.ROW // 2), bars.mapToGlobal(QPoint(10, bars.ROW // 2)))
    strip_ev = QHelpEvent(QEvent.Type.ToolTip, QPoint(10, 10), strip.mapToGlobal(QPoint(10, 10)))
    bar_handled = bars.event(bar_ev)
    strip_handled = strip.event(strip_ev)
    window.close()

    assert bar_tips and all(any(lv in tip for lv in ("Grave", "Por revisar", "Menor")) and "aviso" in tip
                            for tip in bar_tips), bar_tips
    assert len(cell_tips) == 2, cell_tips
    assert "Capítulo 1" in cell_tips[0] and "aviso" in cell_tips[0] and (
        "por revisar" in cell_tips[0] or "menor" in cell_tips[0]), cell_tips[0]
    assert "Capítulo 2" in cell_tips[1] and "aviso" in cell_tips[1], cell_tips[1]
    assert bar_handled and strip_handled, (bar_handled, strip_handled)


def test_empty_page_or_separator_lines_and_doc_icon():
    """V9: la pantalla vacía enmarca la «o» entre dos líneas horizontales (sep) y usa theme.ICONS['doc']."""
    from lnc.qt import theme
    from PySide6.QtWidgets import QFrame, QLabel

    root, window = visible_window()
    try:
        root.update()
        page = window.stack.widget(0)
        labels = page.findChildren(QLabel)
        or_label = next(lbl for lbl in labels if lbl.text() == "o")
        or_row = or_label.parentWidget()
        lines = [f for f in or_row.findChildren(QFrame) if f.objectName() == "sep"]
        icons = [lbl for lbl in labels if "40pt" in lbl.styleSheet()]
        assert len(lines) == 2, lines
        assert all(line.frameShape() == QFrame.Shape.HLine for line in lines)
        left_x, mid_x, right_x = lines[0].geometry().center().x(), or_label.geometry().center().x(), lines[1].geometry().center().x()
        assert left_x < mid_x < right_x, (left_x, mid_x, right_x)
        assert icons and icons[0].text() == theme.ICONS["doc"], [i.text() for i in icons]
    finally:
        window.close()


def test_window_quality_opens_fast_and_drains_large_report():
    """I2: abrir el informe de calidad con miles de avisos no bloquea la ventana (< 250 ms) y termina de poblar
    la tabla por tandas con qtk.after(0, …)."""
    import time

    B = convert.Block
    blocks, candidates = [], []
    for ch in range(1, 31):
        candidates.append(len(blocks))
        blocks.append(B("heading", ch * 10, f"Capítulo {ch}: Título del capítulo {ch}"))
        for p in range(120):
            txt = (f"En el capítulo {ch}, el protagonista caminaba  despacio por el bosque - mientras pensaba "
                   + ("palabra " * 15) + "extra.")
            blocks.append(B("p", ch * 10 + p // 15, txt))
    root, window = visible_window()
    try:
        window.show_book(convert.Book("Novela larga", "Autor", b"", blocks, candidates))
        root.update()
        total_issues = len(window.quality_report())  # ya cacheado, como cuando el usuario abre el diálogo
        t0 = time.perf_counter()
        window.quality()
        elapsed = time.perf_counter() - t0
        parts = window.quality_window.parts
        table, state = parts["table"], parts["state"]
        initial_rows = len(table.rows)
        had_pending = bool(state["pending"])
        for _ in range(60):
            if not state["pending"]:
                break
            root.update()
        final_rows = len(table.rows)
        expected_rows = total_issues + len(state["groups"])
    finally:
        window.close()
    assert total_issues >= 1000, total_issues
    # Lo que garantiza la rapidez es pintar primero unas pocas filas y diferir el resto (~200 ms aislado, ~780 antes).
    # El tiempo, con la suite en 4 procesos o en CI, varía mucho: solo sirve de red contra un bloqueo largo
    assert initial_rows <= 300, initial_rows
    assert elapsed < 1.5, f"App.quality() tardó {elapsed * 1000:.1f} ms"
    assert had_pending and initial_rows < final_rows and final_rows == expected_rows, (
        had_pending, initial_rows, final_rows, expected_rows)


def test_quality_report_broken_internal_links():
    """Enlace interno roto: «lnc:cap:Título» de un capítulo que ya no se llama así (renombrado o unido) y «#id» que
    no está en el libro. En el EPUB salían como «#» o a ninguna parte sin avisar. No avisa de los que sí llegan, de
    las direcciones web ni de las anclas que pone la app al escribir (notas, títulos)."""
    texts = ['Ver <a href="lnc:cap:Capítulo%202">el capítulo 2</a>.',      # sí existe
             'Ver <a href="lnc:cap:Capítulo%209">el 9</a>.',               # roto
             'Ver <a href="lnc:cap:El%20viaje">el viaje</a>.',             # título renombrado en la lista
             'Nota <a href="#n1">1</a> y <a href="#nada">otra</a>.',       # n1 existe; nada, no
             '<span id="n1">Aquí</span> y <a href="https://x.org/#a">web</a> y <a href="#titulo">arriba</a>.']
    blocks = [convert.Block("heading", 1, "Capítulo 1")] + [convert.Block("p", 1, t) for t in texts] + \
        [convert.Block("heading", 2, "Capítulo 2"), convert.Block("heading", 2, "Un subtítulo"),
         # Codex: cada capítulo es su archivo; «#n1» del capítulo 1 no llega desde el 2, ni un subtítulo que no hay
         convert.Block("p", 2, 'Ver <a href="#n1">1</a>, <a href="#t7">esto</a> y <a href="#t999">otro</a>.'),
         # comillas simples y xml:id valen en XHTML; data-id no es un ancla
         convert.Block("p", 2, """<span xml:id="x1">a</span> <span id='s1'>b</span> <a href='#s1'>s</a> """
                               """<a href="#x1">x</a> <span data-id="d1">c</span> <a href='#d1'>d</a>""")]
    book = convert.Book("Libro", "", b"", blocks, [0, 6])
    found = [(i.block, i.level, i.text) for i in convert.quality_report(book) if i.kind == "broken-link"]
    assert found == [(2, "Revisar", "lnc:cap:Capítulo 9"), (3, "Revisar", "lnc:cap:El viaje"),
                     (4, "Revisar", "#nada"), (8, "Revisar", "#n1"), (8, "Revisar", "#t999"),
                     (9, "Revisar", "#d1")], found
    titled = [i.text for i in convert.quality_report(book, titles=["Capítulo 1", "El viaje"])
              if i.kind == "broken-link"]
    # con los títulos de la lista de la ventana: «El viaje» vale y «Capítulo 2» (renombrado) ya no
    assert titled == ["lnc:cap:Capítulo 2", "lnc:cap:Capítulo 9", "#nada", "#n1", "#t999", "#d1"], titled
