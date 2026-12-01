"""Ventana «Traducir» y traducciones guardadas junto al libro: oculta el archivo .lnepub.traduccion.json,
la memoria de la serie, el hilo de lotes y el diálogo de revisión lado a lado."""
import collections
import concurrent.futures
import json
import queue
import re
import threading
import time
import traceback
from pathlib import Path

from PySide6.QtCore import QRect, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QTextCursor, QTextLayout
from PySide6.QtWidgets import (QAbstractItemView, QButtonGroup, QCheckBox, QComboBox, QFrame, QGridLayout,
                               QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMenu, QPlainTextEdit, QProgressBar,
                               QPushButton, QSplitter, QStyle, QStyleOptionViewItem, QStyledItemDelegate, QTabWidget,
                               QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)
import shiboken6

from lnc.motor import convert
from lnc.editor import editor
from lnc.qt import qtk
from lnc.util import sidefiles
from lnc.qt import theme
from lnc.motor import translate
from lnc.qt.qtk import messagebox


from .jobs import _translate_thread
from .storage import _memory_path, _read_file, memory_index, path, read, remember_series, series_memory
from .views import DONE_STATES, LANG_ROLE, MARKUP, WARN_ROLE, _Cards, _two_lines, lang_code
from .window import show
