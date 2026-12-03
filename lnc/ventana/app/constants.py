"""Reúne los valores que comparten las herramientas de la ventana."""

import logging
import os
import re
from lnc import ROOT
from lnc.motor import convert
from lnc.qt import theme
from lnc.ventana.rows import CUT, DROPPED, IMG, OFF, ON, ROTATED, SEP, SPLIT
from pathlib import Path


WINDOWS = Path(os.environ.get("SystemRoot") or "C:/Windows")
EXPLORER = str(WINDOWS / "explorer.exe")

NEXT = {ON: OFF, OFF: SEP, SEP: CUT, CUT: ON}       # cada clic pasa al siguiente
IMAGE_NEXT = {IMG: CUT, CUT: IMG, DROPPED: IMG}      # clic en una imagen: se quita o se recupera
WIDE_NEXT = {IMG: SPLIT, SPLIT: ROTATED, ROTATED: CUT, CUT: IMG, DROPPED: IMG}
COVER = "cover"  # fila fija de la portada, arriba de la lista: no es un bloque del libro
CONTENTS = "contents"  # fila fija de la página «Contenido» del EPUB, bajo la portada
INDEX = "Índice"  # tipo de la fila «Contenido» cuando el EPUB la lleva (si no, CUT)
TOC_TITLES = ("contents", "table of contents", "contenido", "contenidos", "índice", "indice")  # índice impreso
KIND_TAG = {ON: "chapter", OFF: "subtitle", CUT: "cut", IMG: "image", DROPPED: "dropped", INDEX: "chapter",
            SPLIT: "image", ROTATED: "image", SEP: "separator"}  # estilo por tipo
KEYS = {"c": ON, "s": OFF, "q": CUT, "i": IMG, "d": SPLIT, "g": ROTATED, "x": SEP}  # atajos de teclado en la lista
LANGUAGES = ["es", "en", "pt", "fr", "it", "ja"]     # idioma del EPUB: lo usan la partición de palabras y la voz
LANG = re.compile(r"[A-Za-z]{2,3}(-[A-Za-z0-9]{1,8})*")  # el idioma va tal cual en el XML del EPUB
# Lo que comparten los tomos de una serie: al abrir un tomo sin revisión se toma de otro ya revisado
INHERITED = ("author", "publisher", "translator", "illustrator", "subjects", "lang", "style", "separator",
             "separator_icon",
             "typography", "shrink", "shrink_size", "gray", "trim", "font", "font_file", "epub2", "reading",
             "contents", "credits", "profile", "replacements", "horizontal", "kepub", "words", "hyphenate", "glossary", "tr_glossary", "tr_notes", "snippets",
             "book_type", "franchise", "author_native", "illustrator_native", "relay", "epub_by", "distributor", "links",
             "synopsis", "endnotes", "note_style", "heading_font", "heading_font_file", "box_style", "logo")
# De INHERITED, lo que es de toda la serie aunque el tomo ya tenga revisión: glosarios, diccionario, personajes y fragmentos
SERIES_VOCAB = ("words", "glossary", "tr_glossary", "tr_notes", "snippets")
LOG = logging.getLogger("app")  # registro.log: lo que hace la ventana (registro.py)


RECENT = 8  # PDF recientes que recuerda el menú
OUT_NAMES = ["Como el PDF", "Título del libro", "Serie - Volumen N"]  # Opciones → Salida → Nombre del EPUB
# Lo de «La aplicación» en Opciones que no es del editor: sus valores de fábrica
APP_DEFAULTS = {"accent": "Azul", "ui_font": "9 pt", "reopen_last": False, "recent_max": RECENT, "check_updates": True,
                "out_name": OUT_NAMES[0],
                "out_folder": "", "spell_caps": False, "quality_off": [], "quality_levels": {},
                "grammar": {"engine": "local", "url": "", "user": "", "key": ""}}  # key: cifrada (translate.protect)
BOOK_FIELDS = ("title", "author", "series", "volume", "publisher", "translator", "description", "illustrator",
               "proofreader", "editor", "original_title", "subjects", "date")  # datos del libro en la revisión
# Los de «Más datos…» (página de título y catálogo): también son datos del libro, como convert.Book
MORE_FIELDS = (("subtitle", "Subtítulo"), ("book_type", "Tipo"), ("franchise", "Franquicia"),
               ("rating", "Valoración (0-5)"), ("romaji_title", "Título romanizado"),
               ("author_native", "Autor en japonés"), ("illustrator_native", "Ilustrador en japonés"),
               ("relay", "Traducción intermedia"), ("epub_by", "Maquetación EPUB"), ("distributor", "Distribuye"),
               ("isbn", "ISBN"), ("asin", "ASIN"), ("source_url", "Enlace de la fuente"),
               ("revised", "Última corrección"), ("links", "Enlaces"))
BOOK_FIELDS += tuple(name for name, _ in MORE_FIELDS)
# Perfil de salida -> opciones que fija (los demás perfiles dejan las opciones como estén)
PROFILES = {"Personalizado": {},
            "Móvil": {"gray": False, "shrink": True, "shrink_size": 1200, "epub2": False, "kepub": False, "hyphenate": False},
            "E-reader de tinta": {"gray": True, "shrink": True, "shrink_size": 1400, "epub2": False, "kepub": False, "hyphenate": False},
            "Tablet": {"gray": False, "shrink": True, "shrink_size": 2000, "epub2": False, "kepub": False, "hyphenate": False},
            # Kindle en color: Amazon convierte el EPUB y la app del móvil y el Colorsoft lo muestran
            "Kindle": {"gray": False, "shrink": True, "shrink_size": 1600, "epub2": False, "kepub": False, "hyphenate": True},
            "Kobo": {"gray": True, "shrink": True, "shrink_size": 1400, "epub2": False, "kepub": True, "hyphenate": False},
            "Lector antiguo (EPUB 2)": {"gray": False, "shrink": True, "shrink_size": 1400, "epub2": True,
                                        "kepub": False, "hyphenate": False}}
FONT_CHOICES = ["Del lector"] + list(convert.FONTS) + ["Otra…"]  # «Otra…» pide un archivo
HEADING_OWN = "Archivo propio"  # fuente de títulos de un archivo (heading_font_file)
# Un EPUB abierto sale como es: su CSS, sus separadores y sus páginas; la limpieza tipográfica ya la tiene
EPUB_DEFAULTS = {"style": convert.ORIGINAL, "separator": "Icono del original", "typography": False, "contents": False,
                 "credits": False, "synopsis": False}
KIND_COLOR = theme.kind_colors(False)  # colores de cada tipo de fila; en oscuro, theme.kind_colors(True)
PREVIEW_BOX = (480, 640)  # ancho y alto máximos de cada vista previa, en píxeles
PREVIEW_CHROME = 40       # alto de la fila ◀ leyenda ▶ de cada vista previa
PROFILE_DEVICES = {"Móvil": "Móvil", "Tablet": "Tablet", "E-reader de tinta": 'E-reader 6"', "Kindle": 'E-reader 6"',
                   "Kobo": 'E-reader 6"', "Lector antiguo (EPUB 2)": 'E-reader 6"'}  # perfil -> vista previa
THUMB_HEIGHT = 64         # alto de las miniaturas del PDF, en píxeles


MARK_TIPS = {"title": "empieza un capítulo (borde azul)", "image": "ilustración (borde violeta)"}
ICON = ROOT / "icon.ico"  # en el .exe, junto a los módulos (--add-data icon.ico;.)
LEVEL_NAMES = {"Grave": ("grave", "graves"), "Revisar": ("por revisar", "por revisar"),
               "Menor": ("menor", "menores")}  # singular y plural: «1 grave», «2 graves»
LEVEL_PLURAL = {level: names[1] for level, names in LEVEL_NAMES.items()}
# Herramientas con índices de bloques del libro: se cierran al restaurar una versión y al abrir otro libro
BLOCK_TOOLS = ("spelling_window", "page_window", "quality_window", "images_window", "cover_window", "goto_window")
# Las que guardan en el libro abierto lo que leyeron del anterior: se cierran al abrir otro libro
BOOK_TOOLS = ("translate_window", "versions_window", "replacements_window", "glossary_window", "online_window")
