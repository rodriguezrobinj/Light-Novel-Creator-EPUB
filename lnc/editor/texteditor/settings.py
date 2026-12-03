"""Preferencias y constantes de la ventana de edición."""

import logging


LOG = logging.getLogger("app")  # registro.log, como la ventana: «Editor: …» (registro.py)
WEB_POLL_MS = 100  # cada cuánto se mira la hoja web mientras se escribe en ella: lo escrito va a las otras vistas

# Estilo de párrafo de la cinta -> etiqueta en la hoja web
WEB_TAGS = {"Normal": "p", "Capítulo": "h1", "Subtítulo": "h2", "Título 3": "h3", "Título 4": "h4", "Cita": "blockquote"}
# Estilos de párrafo en la cinta del editor de texto (editor.Sheet.set_paragraph_style)
STYLES = ["Normal", "Capítulo", "Subtítulo", "Título 3", "Título 4", "Cita"]

FRONT = "Inicio del libro"                           # lo que va antes del primer capítulo, en el editor
TOC_PAGE = "Contenido"  # en el editor, la página de títulos: cambiar uno renombra su capítulo (sección -1..-1)
CHAPTER_WIDTHS = (300, 180, 170, 140)  # botón de capítulo del editor en cada nivel de la cinta (fit_ribbon)
GLYPH = 24                                           # px del glifo de un botón grande de la cinta, como en Word
SMALL_GLYPH = 16                                     # px del glifo de un botón pequeño de la cinta

# Opciones → Editor: cómo es el editor de cada uno. Los que ya existían (editor_nav, editor_dark) se recuerdan también
# al cambiarlos desde el propio editor
UNDO_SCOPES = ("Por capítulo", "Todo el libro")
EDITOR_SIDES = ("La última usada", "Original", "EPUB", "Hoja web", "Texto original")
EDITOR_DEFAULTS = {"editor_undo": UNDO_SCOPES[0], "editor_side": EDITOR_SIDES[0], "editor_zoom": 100,
                   "editor_changes": False, "editor_nav": False, "editor_dark": False, "editor_spell": True,
                   "editor_resume": True}


PAGE_GAP = 8              # píxeles entre la página y la siguiente en el panel del editor

SUGGEST_AHEAD = 40        # sugerencias de ortografía pedidas por adelantado en cada capítulo

# Los errores de re vienen en inglés: los más comunes, dichos para el usuario
REGEX_ERRORS = (("missing )", "falta cerrar un paréntesis"), ("unbalanced parenthesis", "sobra un «)»"),
                ("unterminated character set", "falta cerrar un «[»"), ("nothing to repeat", "«*», «+» o «?» sin nada "
                 "delante"), ("multiple repeat", "dos repeticiones seguidas"), ("bad escape", "barra invertida no "
                 "válida"), ("bad character range", "rango de letras al revés"), ("unknown extension", "«(?» no válido"),
                ("invalid group reference", "ese grupo «\\N» no existe en la expresión"),
                ("unknown group name", "ese grupo «\\g<…>» no existe en la expresión"),
                ("missing group name", "falta el nombre del grupo en «\\g<…>»"))


WEB_TAB = 2  # «Hoja web» en el panel derecho del editor, tras «Original» y «EPUB»


PAGE_PIXELS = 40_000_000  # lo más grande que dibuja el panel del editor: ~160 MB en RGBA
EXACT = "exacto"  # cuarto valor de una edición de la revisión: escrita con «<center>» (convert.edit_section exact)
