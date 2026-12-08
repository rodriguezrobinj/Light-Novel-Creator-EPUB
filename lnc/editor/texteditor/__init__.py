"""«Editar texto…»: la ventana del editor como Word (TextEditor) alrededor de la hoja (editor.Sheet), con la
cinta, el panel del original, el EPUB y la hoja web, el deshacer guardado por capítulo y el borrador. No importa
app: lo que necesita del libro y de la ventana lo pide a App (self.app)."""
import collections
import contextlib
import copy
import difflib
import hashlib
import html
import io
import json
import logging
import os
import queue
import re
import tempfile
import time
import traceback
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime
from pathlib import Path

import pymupdf
import shiboken6
from PySide6.QtCore import (QEvent, QEventLoop, QMimeData, QPoint, QRectF, QSize, Qt, QTimer)
from PySide6.QtGui import (QAction, QColor, QFont, QFontDatabase, QIcon, QImage, QKeyEvent, QKeySequence, QPainter,
                           QPainterPath, QPalette, QPixmap, QShortcut, QTextCharFormat, QTextCursor)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout, QInputDialog,
                               QTreeWidget, QTreeWidgetItem, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu,
                               QHeaderView, QTableWidget, QTableWidgetItem, QPushButton, QScrollArea, QSizePolicy,
                               QSlider, QSpinBox, QSplitter, QStackedWidget, QTabBar, QLayout, QTextBrowser, QTextEdit,
                               QToolButton, QVBoxLayout, QWidget, QWidgetAction)

from lnc.motor import convert
from lnc.editor import editor
from lnc.motor import faithful
from lnc.ventana import illustrations
from lnc.ventana import palette
from lnc.qt import qtk
from lnc.util import sidefiles
from lnc.qt import theme
from lnc.ventana import versions
from lnc.qt.qtk import Dialog, StatusLabel, filedialog, messagebox
from lnc.qt.qtk import attach as _attach, button as _button, label as _label, row as _row
from lnc.ventana.pages import DEVICES, cjk_box as _cjk_box, epub_block_page as _epub_block_page, page_pixmap as _page_pixmap
from lnc.ventana.pages import source_plain as _source_plain
from lnc.ventana.report import issue_key as _issue_key
from lnc.ventana.rows import OFF, ON, plan as _plan, title_text as _title_text
from lnc.util.sidefiles import draft_path as _draft_path, file_size as _file_size, images as _images
from lnc.qt.theme import MARK_COLORS

from . import assistant, css_panel, epub_device, frame_tools, frames, language_tools, reviews, source_text, tables, window
from .assistant import ASSISTANT_ACTIONS, AssistantMixin
from .css_panel import CSS_DEFAULT_WIDTH, CSS_MIN_WIDTH, CSS_PREVIEW_MS, CssPanelMixin
from .epub_device import EPUB_DEVICES, EPUB_FREE, EpubDeviceMixin, _EpubStage
from .frame_tools import FrameToolsMixin
from .history import (
    HISTORY_KEPT,
    HISTORY_STEPS,
    _history_apply,
    _history_delta,
    _history_key,
    _history_lines,
    history_add,
    history_entry,
    history_firsts,
    undo_versions,
)
from .language_tools import Speaker
from .navigation_history import NavigationHistoryMixin
from .picture_actions import PictureActionsMixin
from .reviews import WORK_KEYS, _ask_note, _duration, _log_work, _work_summary
from .chapter_picker import ChapterPickerMixin
from .ribbon import ALIGN_LINES, _glyph_icon
from .settings import (
    CHAPTER_WIDTHS,
    EDITOR_DEFAULTS,
    EDITOR_SIDES,
    EXACT,
    FRONT,
    GLYPH,
    LOG,
    PAGE_GAP,
    PAGE_PIXELS,
    REGEX_ERRORS,
    SMALL_GLYPH,
    STYLES,
    SUGGEST_AHEAD,
    TOC_PAGE,
    UNDO_SCOPES,
    WEB_POLL_MS,
    WEB_TAB,
    WEB_TAGS,
)
from .side_panel import _zoom_bar
from .side_source import SideSourceMixin
from .source_text import NO_SOURCE, SourceTextMixin, _SourceTextView
from .web import websheet_text_file
from .view_toggles import ViewTogglesMixin
from .window import DRAFT_MS, TextEditor
