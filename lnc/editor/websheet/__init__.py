"""Hoja web del editor: el capítulo dibujado por Chromium con el CSS del libro, y editable (contenteditable). Se carga
desde las líneas del editor (convert.section_text, como editor.dump) y vuelve a ellas: el modelo del libro no cambia.

El navegador ensucia el HTML al editar (por eso Sigil quitó su vista visual): Intro reparte las etiquetas del párrafo
sin repetir su id, pegar solo deja cursiva, negrita y enlaces, y clean() quita lo que Chromium mete (<font>, <strike>,
style vacíos, &nbsp; sueltos, bloques dentro de un párrafo) antes de volver a líneas (editor.from_code)."""
from .diff import _GONE, DEL_CSS, DIFF_JS, gone_css
from .markup import (
    _EVENT_ATTR, _HEAD_PART, _HTTP_EQUIV, _SPAN_TAG, INLINE_JUNK, QT_ONLY, _element, _head_css,
    _normalize_block_align, _sheet_head, _style_decls, _unwrap_plain_spans, _zip_files, clean, lines_of, page,
    positions, sources, style_attr, text_file, web_position,
)
from .scripts import GAME_BOX_CSS, SHEET_CSS, SHEET_JS
