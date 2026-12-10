"""Hoja del editor de texto estilo Word: lo que se ve es lo que sale en el EPUB. Lee y escribe el formato de
convert.section_text (un párrafo por línea con <i>/<b>, "# " delante de un título, las ilustraciones y los
separadores del PDF como [Ilustración N] / [Separador N]), que es lo que guarda convert.edit_section."""
import base64
import bisect
import collections
import difflib
import hashlib
import html
import multiprocessing
import queue
import re
import unicodedata
from pathlib import Path

from PySide6.QtCore import QBuffer, QEvent, QMimeData, QObject, QPoint, QPointF, QRect, QRectF, QRegularExpression, QSizeF, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import (QColor, QFont, QFontInfo, QFontMetrics, QImage, QPainter, QPalette, QPen, QStandardItem, QStandardItemModel,
                           QSyntaxHighlighter, QTextBlockFormat,
                           QTextBlockUserData, QTextCharFormat, QTextCursor, QTextDocument, QTextFormat,
                           QTextImageFormat, QTextLength, QTextListFormat, QKeySequence)
from PySide6.QtWidgets import QApplication, QCompleter, QTextEdit, QToolTip, QWidget

from lnc.motor import convert
from lnc.qt.qtk import u16, watch

from . import code_widgets, document, formats, objects, sheet, sheet_painter
from .changes import (
    Changes,
    DELETED_THUMB,
    GAP,
    TALL_FAMILY,
    _LOOKS,
    _deleted_look,
    _no_descent,
    _x,
    added_spans,
    code_group,
    code_pieces,
    deleted_look,
    diff_ops,
    group_changes,
    label_font,
    make_room,
    mark_changes,
    object_boxes,
    original_group,
    paint_pieces,
    paint_removed,
    removed_pieces,
    removed_spans,
    removed_tip,
    row_height,
    settle,
    text_beside,
    thumb_size,
    watch_groups,
)
from .code_widgets import (
    ATTR_VALUES,
    BLOCK_TAGS,
    CodeEdit,
    CodeLook,
    CssEdit,
    ENTITIES,
    HTML_ATTRS,
    HTML_TAGS,
    HTML_VOID,
    INLINE_TAGS,
    _Gutter,
    _tag_items,
    closing_tag,
    complete_at,
    expand_abbreviation,
    fold,
    open_tag_here,
    open_tags,
)
from .css_code import CSS_PROPS, CSS_VALUES, CssLook, complete_css_at, format_css, validate_css
from .document import (
    _canonical,
    _frame_runs,
    _insert_marked,
    _is_text,
    _lines,
    _matches,
    _same,
    _strip,
    align_format,
    align_of,
    block_lines,
    block_look,
    char_format,
    compared,
    deleted_paragraphs,
    dump,
    dump_levels,
    format_spans,
    frame_format,
    insert_lines,
    is_heading_line,
    list_style,
    load,
    objects_of,
    original_of,
    plain_line,
    removed_text,
    shape_format,
    side_of,
    source_of,
    trail_key,
    unframe_format,
)
from .formats import (
    BOOK_LOOK,
    CANON,
    CENTERED,
    FAMILIES,
    FONT_SIZE,
    FRAMED,
    FRAME_BORDER,
    RAW_CELLS,
    RAW_TABLE,
    CELL_BG,
    CELL_BORDER,
    IMG_ALIGN,
    FRAME_GAP,
    FRAME_KIND,
    FRAME_PAD,
    HEADING,
    HEADING_SIZES,
    ICON,
    KEPT_TAGS,
    LEVEL,
    LINE_BREAK,
    LISTS,
    MIME,
    NOTE,
    OBJECT,
    OPENING,
    ORIGINAL,
    RIGHTED,
    SIZES,
    SOURCE,
    SPACE,
    STACK,
    STACK_SEP,
    SUB,
    TABLE_PAD,
    TABLE_ROW,
    TAG,
    THUMB,
    USER_STYLE,
    VOID,
    VOID_CHAR,
    VOID_TAGS,
    WHOLE,
    _USER,
    _attr,
    _css,
    _name,
    _plain_format,
    _retag,
    _serialize,
    _stack_of,
    _still,
    _style,
    _wanted,
    _with_style,
    link_format,
    look_format,
    paragraph_look,
    parse_inline,
    use_css,
    visual,
)
from .html_code import (
    CODE_CLASSES,
    FRAME_CSS_PROPS,
    FRAME_OPENING,
    FRAME_WORDS,
    CODE_LINE,
    CODE_OBJECT,
    CODE_TOKEN,
    HALF_TAG,
    INDENT,
    MARKUP_TOKEN,
    SUB_LINE,
    XML_ERRORS,
    _content_line,
    _tag_kind,
    check_shell,
    clean,
    code_object,
    format_html,
    from_code,
    line_depths,
    page_code,
    pretty_line,
    split_page,
    to_code,
    validate_html,
    validate_xml,
)
from .objects import PICTURE_FILES, _insert_object, _insert_title, _symbol, object_image
from .paste_tables import html_paste_lines, tsv_paste_lines
from .raw_table import build_raw_table, is_raw_table, parse_raw_table, raw_table_line
from .sheet import Look, REPAINT_BATCH, Sheet
from .sheet_frames import FrameMixin
from .sheet_tables import TableMixin
from .table_doc import (build_table, cell_bg, cell_border, row_cells, row_line, row_offset, row_position, row_start,
                        row_text, set_cell_bg, set_cell_border, style_table, sync_table_margins, table_cell_bgs,
                        table_cell_borders, table_margins, table_of, table_options, table_style)
from .sheet_lists import ListMixin
from .sheet_links import LinkMixin
from .sheet_painter import PainterMixin
from .spelling import (CJK, WORD, WORDS, _plural, _spell_server, match_case, start_spell_process, synonyms,
                       synonyms_title, verb_lemma)
