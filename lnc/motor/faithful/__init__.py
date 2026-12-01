"""Lectura y escritura de EPUB conservando el original."""
import copy
import functools
import html
import posixpath
import re
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile
from dataclasses import replace

from lnc.motor import convert
from lnc.util import registro

from .markup import (
    EMPTY_MARK, HEADINGS, IMAGES, INLINE_TAGS, OPENING_TAG, TEXT_LEAVES, TOKEN, TRAILING_MARKS,
    Node, _attr, _descendants, _drawn, _flat, _local, _normal, _plain, _resolve, _start_tag, _tree,
    file_shell, flattened, leaves, parse, shell_span,
)
from .reader import (
    CSS_RULE, DC, FILE_GROUPS, HORIZONTAL_CSS, MAX_IMAGE_PIXELS, MAX_ZIP_ENTRY_BYTES, MAX_ZIP_TOTAL_BYTES,
    OPF_NS, ORNAMENT_USES, SIMPLE_SELECTOR, VERTICAL, ZIP_ERRORS, BookStyle, _book_meta, _file_title,
    _first_pages, _meta, _repeated, _turned, _zip_problem, book_style, decode_xml, file_groups, package,
    read_epub, toc_labels, xml_to_utf8,
)
from .writer import (
    LIST_JOIN, LIST_MARK, LNC, MANAGED_DC, METADATA_ITEM, META_FIELDS, ORIGINAL, _cut_tree,
    _patch_opf, _rel, _retitle, _same_format, _set_attr, _swap_text, _with_css, write_faithful,
)
