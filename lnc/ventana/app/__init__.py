"""Expone la interfaz de la ventana y prepara su arranque."""
import os

# Programas de Windows por su ruta, y sin buscar en la carpeta actual: un explorer.exe o un java.exe puesto en la
# carpeta del PDF (una descarga) se ejecutaría en vez del de Windows
os.environ["NoDefaultCurrentDirectoryInExePath"] = "1"

import bisect
import collections
import contextlib
import copy
import ctypes
import dataclasses
import difflib
import hashlib
import html
import http.server
import io
import json
import logging
import multiprocessing
import pickle
import queue
import re
import secrets
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
import urllib.parse
import urllib.request
import webbrowser
import zipfile
from datetime import datetime
from pathlib import Path

import pymupdf
import segno
import shiboken6
from PySide6.QtCore import (QDate, QEvent, QLocale, QLockFile, QRect, QRectF, QSize, Qt, QTimer)
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QIcon, QImage, QKeySequence, QPainter, QPixmap, QShortcut,
                           QTextCharFormat)
from PySide6.QtWidgets import (QApplication, QCalendarWidget, QCheckBox, QComboBox, QFrame, QGridLayout, QHBoxLayout,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow, QMenu, QPlainTextEdit,
                               QProgressBar, QAbstractItemView, QStyle, QStyledItemDelegate, QStyleOptionViewItem,
                               QPushButton, QScrollArea, QSizePolicy, QSplitter, QStackedWidget, QTabBar, QTextBrowser,
                               QVBoxLayout, QWidget)

from lnc import ROOT
from lnc.motor import convert
from lnc.editor import editor
from lnc.motor import grammar
from lnc.ventana import illustrations
from lnc.ventana import options
from lnc.ventana import palette
from lnc.qt import qtk
from lnc.util import registro
from lnc.ventana import report
from lnc.util import sidefiles
from lnc.qt import theme
from lnc.motor import translate
from lnc.ventana import translation
from lnc.util import updater
from lnc.motor import upscale
from lnc.ventana import versions
from lnc.qt.qtk import Dialog, StatusLabel, filedialog, messagebox
from lnc.qt.qtk import (ask_line as _ask_line, button as _button, label as _label, lock as _lock, menu_button as _menu_button,
                 row as _row)
from lnc.ventana.pages import DEVICES, epub_block_page as _epub_block_page, match_key as _match_key, page_pixmap as _page_pixmap
from lnc.ventana.pages import source_plain as _source_plain
from lnc.ventana.report import issue_key as _issue_key
from lnc.ventana.rows import CUT, DROPPED, IMG, LAYOUT, OFF, ON, ROTATED, SEP, SPLIT, plan as _plan, title_text as _title_text
from lnc.util.sidefiles import APP_NAME, images as _images, size_text as _size_text
from lnc.editor.texteditor import EDITOR_DEFAULTS, EDITOR_SIDES, EXACT, UNDO_SCOPES, WORK_KEYS, TextEditor
from lnc.qt.theme import MARK_COLORS

from .chapters import _block_title
from .constants import (
    APP_DEFAULTS,
    BLOCK_TOOLS,
    BOOK_FIELDS,
    BOOK_TOOLS,
    CONTENTS,
    COVER,
    EPUB_DEFAULTS,
    EXPLORER,
    FONT_CHOICES,
    HEADING_OWN,
    ICON,
    IMAGE_NEXT,
    INDEX,
    INHERITED,
    KEYS,
    KIND_COLOR,
    KIND_TAG,
    LANG,
    LANGUAGES,
    LEVEL_NAMES,
    LEVEL_PLURAL,
    LOG,
    MARK_TIPS,
    MORE_FIELDS,
    NEXT,
    OUT_NAMES,
    PREVIEW_BOX,
    PREVIEW_CHROME,
    PROFILES,
    PROFILE_DEVICES,
    RECENT,
    SERIES_VOCAB,
    THUMB_HEIGHT,
    TOC_TITLES,
    WIDE_NEXT,
    WINDOWS,
)
from .conversion import (
    WATCH_MS,
    _all_caps,
    _analyze,
    _batch,
    _batch_partials,
    _cover_image,
    _heading_font,
    _omnibus,
    _prepare,
    _ready,
    _toc_page,
    _write_checked,
    _write_options,
    _write_pdf,
)
from .core import App, Window, _check_chromium, _log_start, _skeleton_page, _skeleton_rows, _skeleton_strip, main
from .delivery import (
    KINDLE_MAIL,
    SEND_MINUTES,
    _calibre,
    _drives,
    _lan_ip,
    _reader_kind,
    _record_send,
    _sent_key,
    _sent_path,
    _sent_text,
    _serve,
)
from .editing import _parse_replacements
from .epubcheck import (
    EPUBCHECK_LEVELS,
    EPUBCHECK_SHA256,
    EPUBCHECK_URL,
    EPUBCHECK_VERSION,
    _download_epubcheck,
    _epubcheck,
    _epubcheck_digest,
    _epubcheck_jar,
    _epubcheck_messages,
)
from .files import _start_thumbs
from .grammar_tools import _diff_spans
from .help import DONATE, SHORTCUTS, SHORTCUT_GROUPS
from .images import _alive_or_none
from .metadata import (
    ANILIST,
    ANILIST_QUERY,
    GENRES,
    ROLES,
    _ONLINE_YEAR,
    _OnlineItem,
    _anilist_results,
    _combo,
    _fold_icon,
    _lookup,
    _missing_volumes,
    _split_online_name,
    _title_score,
    _volume_epub,
    _volume_status,
)
from .paths import (
    MAX_PATH,
    _disk_error,
    _dropped_pdf,
    _epub_name,
    _font_file,
    _has_epub,
    _image_file,
    _in_cloud,
    _network_path,
    _out,
    _sources,
    _store_bytes,
    _store_image,
    _stored_image,
    _sweep_temp,
    _thumb_path,
)
from .preview import THUMBS_PER_TICK, THUMBS_TICK_S
from .quality import _comment_block, _quality_summary, _word_count_fast
from .review import (
    AUTOSAVE_MS,
    _fingerprint,
    _fit_review,
    _grammar_path,
    _inherited,
    _migrate_dropped,
    _migrate_review,
    _read_review,
    _remember_series,
    _replay,
    _review_for,
    _review_path,
    _same_pdf,
    _series_path,
    _series_store,
    _set_aside,
    _swap_image,
)
from .search import _FindHits, _plain_fast, _snippet
from .settings import _same_type
from .workers import STANDBY, _kill_tree, _render_thumbs, _standby, _start_standby, _worker
