"""Tipos de fila de la lista de títulos (capítulo, subtítulo, quitar, separador, ilustración…) y lo que hacen
con el libro: plan da los capítulos, lo quitado y los separadores; title_text, el nombre de una fila."""
import html
import re

ON, OFF, CUT = "Capítulo", "Subtítulo", "Quitar"  # tipo de cada título de la lista

SEP = "Separador"                                   # título que se escribe como separador de escena

IMG, DROPPED = "Ilustración", "Descartada"           # tipo de las filas de imagen

SPLIT, ROTATED = "Dividida", "Girada"                # ilustración doble: en dos páginas o girada 90°

LAYOUT = {SPLIT: "split", ROTATED: "rotate"}         # tipo de la fila -> Block.layout

# Etiquetas de formato en un título: en la lista (y en el índice del EPUB) el título va sin ellas. Solo estas: un
# título como «<Interludio>» se queda como está
TITLE_TAGS = re.compile(r"</?(?:b|i|em|strong|span|sup|sub|small|sc|u|s|br|a)\b[^>]*>", re.I)
# la llamada a una nota (EPUB) no es parte del nombre: «saisen-box❮01❯» con la etiqueta a la vista en la lista
NOTE_CALL = re.compile(r'<a\b[^>]*noteref[^>]*>.*?</a>', re.I | re.S)


def title_text(text):
    """Título de una fila sin etiquetas de formato («<b>La Tienda</b>» -> «La Tienda»)."""
    cut = TITLE_TAGS.sub(lambda m: " " if m[0][1:3].lower() == "br" else "", NOTE_CALL.sub("", text))  # «Capí<i>tulo</i>» sin espacio
    return " ".join(html.unescape(cut).split()) if "<" in text or "&" in text else text


def plan(book, rows):
    """Capítulos, secciones quitadas y títulos que van como separador según los tipos de la lista
    ({fila: (tipo, título)}); marca también qué ilustraciones entran y cómo."""
    chapters, removed, breaks = [], [], []
    for item, (kind, title, *_) in rows.items():  # el tercer valor, si está, es la marca de revisado
        k = int(item)
        if not 0 <= k < len(book.blocks):  # fila de una edición que _replay ya no pudo aplicar
            continue
        if book.blocks[k].kind == "break":  # ya es un separador: su fila solo lo muestra
            continue
        if book.blocks[k].kind == "image":
            book.blocks[k].keep = kind in (IMG, SPLIT, ROTATED)
            book.blocks[k].layout = LAYOUT.get(kind, "")
        elif kind == ON:
            chapters.append((k, title_text(title)))  # sin «<b>» de revisiones de antes
        elif kind == CUT:
            removed.append(k)
        elif kind == SEP:
            breaks.append(k)
    return chapters, removed, breaks
