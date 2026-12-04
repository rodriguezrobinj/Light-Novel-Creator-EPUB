"""Adaptadores Qt con la API de Tk."""
import bisect
import os
import re
import time
from contextlib import contextmanager
from pathlib import Path

import pymupdf
from PySide6.QtCore import (QEasingCurve, QEvent, QItemSelectionModel, QObject, QPoint, QPointF, QRectF, QSize, Qt,
                            QTimer, QVariantAnimation, Signal)
from PySide6.QtGui import (QColor, QFont, QFontMetrics, QImage, QLinearGradient, QPainter, QPainterPath, QPalette,
                           QPen, QPixmap, QPolygonF, QTextCharFormat, QTextCursor, QTextFormat)
from PySide6.QtWidgets import (QAbstractItemView, QApplication, QDialog, QFileDialog, QFrame, QHBoxLayout,
                               QHeaderView, QInputDialog, QLabel, QLayout, QPushButton,
                               QMessageBox, QPlainTextEdit, QScrollArea, QSizePolicy, QStyle, QStyledItemDelegate,
                               QStyleOptionViewItem, QTabBar, QTextEdit, QToolButton, QToolTip, QTreeWidget,
                               QTreeWidgetItem, QWidget)

from lnc.util import registro

from .application import (
    CAPTION, ActionLog, Caption, Dialog, _FileDialog, _HT, _MessageBox, _timers, after, app,
    ask_line, cancel, caption_event, confirm_name, filedialog, filters, log_actions, messagebox,
    pump, use_caption,
)
from .controls import (
    ASTRAL, BASE, SRC, STEP, Box, StatusLabel, TextBox, Var, _Filter, ask_other, attach, button,
    fill_choices, label, lock, menu_button, row, set_choice, u16, from_u16, watch,
)
from .views import (
    IID, TAGS, ArrowButton, Preview, RowList, Shimmer, Strip, _Branches, qimage, scaled_jpeg,
)
