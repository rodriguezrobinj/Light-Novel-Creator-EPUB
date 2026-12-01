"""Paleta de comandos (Ctrl+Mayús+P): busca y ejecuta cualquier acción de menús y botones de una ventana."""
from dataclasses import dataclass
import json
import re
import unicodedata
from typing import Callable

import shiboken6
from PySide6.QtCore import QEvent, QRect, QSize, SIGNAL, Qt
from PySide6.QtGui import QColor, QFont, QFontMetrics, QKeySequence, QPen, QShortcut
from PySide6.QtWidgets import (QApplication, QLineEdit, QListWidget, QListWidgetItem, QMenuBar, QPushButton,
                               QStackedWidget, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTabBar, QTabWidget,
                               QToolButton, QVBoxLayout, QWidget, QWidgetAction)

from lnc.qt import qtk
from lnc.util import sidefiles
from lnc.qt import theme

RECENT_KEY = "palette_recent"
RECENT_LIMIT = 8
COMMAND_ROLE = Qt.ItemDataRole.UserRole
RECENT_ROLE = Qt.ItemDataRole.UserRole + 1

_NO_BOOK = "Abre un libro primero"
_UNAVAILABLE = "No disponible ahora"
_SKIP_OBJECTS = frozenset(("captionButton", "captionClose", "ScrollLeftButton", "ScrollRightButton"))
_CLOSE_GLYPHS = frozenset(("✕", "×", "✖", theme.ICONS["close"]))

# Atajo entre paréntesis al final de una ayuda emergente: «(Ctrl+K)», «(Ctrl+F, Ctrl+H)», «(Mayús+F3)», «(F9)»
_KEY_TOKEN = (
    r"(?:Ctrl|Alt|May[uú]s|Shift|F(?:1[0-2]|[1-9])|Esc|Intro|Enter|ReP[aá]g|AvP[aá]g|Supr|Del|Tab)"
    r"(?:\+(?:May[uú]s|Shift|Alt|Ctrl|Intro|Enter|ReP[aá]g|AvP[aá]g|F(?:1[0-2]|[1-9])|[A-Za-z0-9,+\-.=<>¡¿/↑↓←→]))*"
)
_TIP_SHORTCUT = re.compile(rf"\s*\((?P<sc>{_KEY_TOKEN}(?:\s*,\s*{_KEY_TOKEN})*)\)\s*$")
_COUNT_TAIL = re.compile(r"\s*\(\d+\)\s*$")
_SPACES = re.compile(r"\s+")


@dataclass
class Command:
    """Una acción descubierta en la ventana, con su ruta legible, atajo y estado."""
    name: str
    path: str
    shortcut: str = ""
    enabled: bool = True
    reason: str = ""
    run: Callable[[], None] = lambda: None


def _fold(text):
    """Minúsculas sin tildes ni diacríticos, para que «ortografia» encuentre «Ortografía»."""
    nfkd = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in nfkd if not unicodedata.combining(ch)).lower()


def _widget(window):
    """Acepta tanto un QWidget (Window, Dialog) como su controlador (App con .root o TextEditor con .win)."""
    if isinstance(window, QWidget):
        return window
    for attr in ("root", "win"):
        w = getattr(window, attr, None)
        if isinstance(w, QWidget):
            return w
    return window


def _has_book(window, root):
    """True si hay libro abierto, False si falta libro, None en ventanas que no distinguen ese estado."""
    prop = root.property("has_book") if isinstance(root, QWidget) else None
    if isinstance(prop, bool):
        return prop
    if hasattr(window, "book"):
        return window.book is not None
    return None


def _clean_text(text):
    """Limpia mnemónicos '&', saltos de línea de botones grandes y espacios repetidos."""
    return _SPACES.sub(" ", (text or "").replace("&", "")).strip()


def _strip_ellipsis(text):
    """Quita «…» o «...» finales del nombre visible."""
    cleaned = text.rstrip()
    if cleaned.endswith("…"):
        cleaned = cleaned[:-1].rstrip()
    elif cleaned.endswith("..."):
        cleaned = cleaned[:-3].rstrip()
    return cleaned


def _split_tip(tip):
    """Devuelve (texto sin atajo, atajo) sacados de la ayuda emergente de un botón."""
    first = (tip or "").strip().splitlines()[0].strip() if tip and tip.strip() else ""
    if not first:
        return "", ""
    m = _TIP_SHORTCUT.search(first)
    shortcut = m.group("sc").strip() if m else ""
    body = first[:m.start()].strip() if m else first
    return body, shortcut


def _is_icon_label(text):
    """Botón de solo glifo o abreviatura de formato (N, K, S, x², Aa, Vᴇʀs, A⁺, ✓): su nombre real está en el tooltip."""
    if not text:
        return True
    if not any(ch.isalpha() for ch in text):
        return True
    if len(text) <= 3:
        return True
    # Versalitas fonéticas (0x1D00..0x1DFF) y super/subíndices (0x2070..0x209F), no puntuación como «…» (0x2026)
    return any(0x1D00 <= ord(ch) <= 0x1DFF or 0x2070 <= ord(ch) <= 0x209F for ch in text)


def _button_name_and_shortcut(button):
    """(nombre, atajo) de un botón QPushButton/QToolButton; nombre vacío si debe omitirse."""
    raw_text = (button.text() or "").strip()
    if raw_text in _CLOSE_GLYPHS:
        return "", ""
    clean = _strip_ellipsis(_clean_text(raw_text))
    if clean in _CLOSE_GLYPHS:
        return "", ""
    tip_body, tip_sc = _split_tip(button.toolTip())
    shortcut = tip_sc or (button.shortcut().toString(QKeySequence.SequenceFormat.NativeText)
                          if not button.shortcut().isEmpty() else "")
    if _is_icon_label(clean) and tip_body:
        # En ayudas largas tipo «Superíndice: 1.ᵉʳ, m²», el nombre corto va antes de los dos puntos
        head = tip_body.split(":", 1)[0].strip()
        name = _strip_ellipsis(head or tip_body)
    else:
        name = clean
    return name, shortcut


def _menu_title(button):
    """Nombre del prefijo de ruta de un botón con menú (sin contadores dinámicos como «Avisos (3)»)."""
    name = _strip_ellipsis(_clean_text(button.text()))
    name = _COUNT_TAIL.sub("", name).strip()
    if not name or not any(ch.isalpha() for ch in name):
        tip_body, _ = _split_tip(button.toolTip())
        name = _strip_ellipsis(tip_body.split(":", 1)[0].strip()) if tip_body else name
    return name


def _action_name_and_shortcut(action):
    """(nombre, atajo) de una QAction de menú."""
    text = action.text() or ""
    if "\t" in text:
        head, tail = text.split("\t", 1)
        shortcut = tail.strip()
    else:
        head = text
        shortcut = action.shortcut().toString(QKeySequence.SequenceFormat.NativeText) if not action.shortcut().isEmpty() else ""
    name = _strip_ellipsis(_clean_text(head))
    if not shortcut:
        _, shortcut = _split_tip(action.toolTip())
    return name, shortcut


def _is_info_action(action, menu):
    """Líneas puramente informativas en menús («(ninguno)», «0 párrafos cambiados») sin señal conectada."""
    if action.isEnabled() or not action.isVisible() or action.isCheckable() or action.menu() is not None:
        return False
    # QMenu conecta 1 receptor interno a triggered(bool); con 1 o menos y sin toggled ni menu.triggered, no hace nada
    return (action.receivers(SIGNAL("triggered(bool)")) <= 1
            and action.receivers(SIGNAL("toggled(bool)")) == 0
            and menu.receivers(SIGNAL("triggered(QAction*)")) <= 1)


def _tab_bars_for_stacks(root):
    """Empareja cada QStackedWidget de una cinta o panel con pestañas con su QTabBar para dar nombre a cada página."""
    stacks = root.findChildren(QStackedWidget)
    bars = root.findChildren(QTabBar)
    mapping = {}
    for stack in stacks:
        if isinstance(stack.parentWidget(), QTabWidget):
            continue
        count = stack.count()
        if count <= 1:
            continue
        parent = stack.parentWidget()
        # Primero busca un QTabBar hermano en el mismo contenedor
        match = next((b for b in bars if b.parentWidget() is parent and b.count() == count), None)
        # Con la cinta flotante/desanclada, las páginas cambian de padre pero ambos siguen bajo un QFrame#ribbon
        if match is None and parent is not None and parent.objectName() == "ribbon":
            match = next((b for b in bars if b.parentWidget() is not None
                          and b.parentWidget().objectName() == "ribbon" and b.count() == count), None)
        if match is not None:
            mapping[stack] = [match.tabText(i).replace("&", "").strip() for i in range(count)]
    return mapping


def _is_chrome_button(button, root):
    """Botones internos de Qt (flechas de QTabBar, limpiar QLineEdit) o de la barra de título propia."""
    if button.objectName() in _SKIP_OBJECTS:
        return True
    cur = button.parentWidget()
    while cur is not None and cur is not root:
        if cur.objectName() == "caption" or isinstance(cur, (QLineEdit, QTabBar)):
            return True
        cur = cur.parentWidget()
    return False


def _ancestor_hidden_state(widget, root, tab_stacks):
    """Analiza si widget está visible, en una pestaña oculta de la cinta, en una página inactiva de un stack o dentro
    de un panel/barra oculto explícitamente. Devuelve (estado, prefijo_pestaña).
    estado: 'visible' | 'tab' | 'inactive_stack' | 'hidden'."""
    cur = widget
    in_inactive_tab = False
    in_inactive_stack = False
    tab_prefix = []
    while cur is not None and cur is not root:
        parent = cur.parentWidget()
        if isinstance(parent, QTabWidget):
            idx = parent.indexOf(cur)
            if idx >= 0:
                title = parent.tabText(idx).replace("&", "").strip()
                if title:
                    tab_prefix.append(title)
                if parent.currentIndex() != idx:
                    in_inactive_tab = True
                cur = parent
                continue
        if isinstance(parent, QStackedWidget):
            idx = parent.indexOf(cur)
            if idx >= 0:
                if parent in tab_stacks:
                    title = tab_stacks[parent][idx]
                    if title:
                        tab_prefix.append(title)
                    if parent.currentIndex() != idx:
                        in_inactive_tab = True
                    # Si la cinta está plegada, ribbon_pages está oculto pero sus pestañas siguen siendo comandos activos
                    cur = parent.parentWidget()
                    continue
                if parent.currentIndex() != idx:
                    in_inactive_stack = True
                cur = parent
                continue
        if cur.isHidden():
            return "hidden", list(reversed(tab_prefix))
        cur = parent
    prefix = list(reversed(tab_prefix))
    if in_inactive_stack:
        return "inactive_stack", prefix
    if in_inactive_tab:
        return "tab", prefix
    return "visible", prefix


def _add_command(found, by_path, cmd):
    """Añade cmd evitando duplicados por ruta; si se repite, gana el habilitado y se conserva el atajo."""
    existing_idx = by_path.get(cmd.path)
    if existing_idx is None:
        by_path[cmd.path] = len(found)
        found.append(cmd)
        return
    prev = found[existing_idx]
    if not prev.enabled and cmd.enabled:
        if not cmd.shortcut and prev.shortcut:
            cmd.shortcut = prev.shortcut
        found[existing_idx] = cmd
    elif not prev.shortcut and cmd.shortcut:
        prev.shortcut = cmd.shortcut


def _walk_menu(menu, trail, parent_enabled, has_book, found, by_path, seen_menus):
    """Recorre recursivamente las QAction de un QMenu y sus submenús."""
    if menu is None or id(menu) in seen_menus:
        return
    seen_menus.add(id(menu))
    for action in menu.actions():
        if action.isSeparator() or isinstance(action, QWidgetAction):
            continue
        sub = action.menu()
        if sub is not None:
            sub_name = _strip_ellipsis(_clean_text(action.text()))
            sub_enabled = parent_enabled and action.isVisible() and action.isEnabled()
            _walk_menu(sub, trail + ([sub_name] if sub_name else []), sub_enabled, has_book, found, by_path, seen_menus)
            continue
        if _is_info_action(action, menu):
            continue
        name, shortcut = _action_name_and_shortcut(action)
        if not name or name in _CLOSE_GLYPHS:
            continue
        enabled = parent_enabled and action.isVisible() and action.isEnabled()
        reason = "" if enabled else (_NO_BOOK if has_book is False else _UNAVAILABLE)
        path = " › ".join(trail + [name]) if trail else name
        _add_command(found, by_path, Command(name, path, shortcut, enabled, reason,
                                             lambda a=action: shiboken6.isValid(a) and a.trigger()))


def _iter_widgets(widget):
    """Recorrido en orden natural: en QStackedWidget recorre sus páginas por índice 0..N-1 (orden de pestañas)."""
    yield widget
    if isinstance(widget, QStackedWidget):
        for i in range(widget.count()):
            page = widget.widget(i)
            if page is not None:
                yield from _iter_widgets(page)
        return
    for child in widget.children():
        if isinstance(child, QWidget):
            yield from _iter_widgets(child)


def commands(window, extra=()):
    """Lista ordenada de Command disponibles (y deshabilitados) en los menús y botones de window."""
    root = _widget(window)
    has_book = _has_book(window, root)
    tab_stacks = _tab_bars_for_stacks(root)
    found, by_path, seen_menus = [], {}, set()

    # Menús de barra de menú clásica, si la ventana tiene QMenuBar
    for bar in root.findChildren(QMenuBar):
        for action in bar.actions():
            if action.menu() is not None:
                title = _strip_ellipsis(_clean_text(action.text()))
                _walk_menu(action.menu(), [title] if title else [], action.isVisible() and action.isEnabled(),
                           has_book, found, by_path, seen_menus)

    for widget in _iter_widgets(root):
        if not isinstance(widget, (QPushButton, QToolButton)):
            continue
        if _is_chrome_button(widget, root):
            continue
        state, tab_prefix = _ancestor_hidden_state(widget, root, tab_stacks)
        # Botones de barras/paneles cerrados (Buscar, Enlace, Cancelar…): no aplican salvo deshabilitados sin libro
        if state == "hidden":
            if has_book is False and not widget.isEnabled() and not widget.isHidden():
                pass  # p. ej. Generar EPUB y PDF dentro de options_row oculto al no haber libro
            else:
                continue
        if state == "inactive_stack" and has_book is not False:
            continue  # p. ej. la pantalla de inicio cuando ya hay un libro abierto
        base_enabled = widget.isEnabled() and state in ("visible", "tab")
        menu = widget.menu()
        if menu is not None:
            title = _menu_title(widget)
            trail = tab_prefix + ([title] if title else [])
            _walk_menu(menu, trail, base_enabled, has_book, found, by_path, seen_menus)
            continue
        name, shortcut = _button_name_and_shortcut(widget)
        if not name:
            continue
        reason = "" if base_enabled else (_NO_BOOK if has_book is False else _UNAVAILABLE)
        path = " › ".join(tab_prefix + [name]) if tab_prefix else name
        _add_command(found, by_path, Command(name, path, shortcut, base_enabled, reason,
                                             lambda b=widget: shiboken6.isValid(b) and b.click()))

    for item in extra or ():
        if isinstance(item, Command):
            _add_command(found, by_path, item)
    return found


def load_recent():
    """Últimas rutas usadas en la paleta, leídas de sidefiles.SETTINGS."""
    try:
        data = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    raw = data.get(RECENT_KEY) if isinstance(data, dict) else None
    if not isinstance(raw, list):
        return []
    out = []
    for entry in raw:
        if isinstance(entry, str) and entry and entry not in out:
            out.append(entry)
            if len(out) >= RECENT_LIMIT:
                break
    return out


def record_recent(path):
    """Guarda path como primer reciente (hasta 8) en sidefiles.SETTINGS sin pisar el resto de ajustes."""
    if not path:
        return
    try:
        data = json.loads(sidefiles.SETTINGS.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            data = {}
    except (OSError, ValueError):
        data = {}
    old = data.get(RECENT_KEY) if isinstance(data.get(RECENT_KEY), list) else []
    recent = [path] + [p for p in old if isinstance(p, str) and p != path]
    data[RECENT_KEY] = recent[:RECENT_LIMIT]
    try:
        sidefiles.SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        sidefiles.write_json(sidefiles.SETTINGS, data)
    except OSError:
        pass


def filter_commands(items, query, recent=()):
    """Filtra y ordena items para query. Vacía: primero los últimos 8 recientes. Con texto: insensible a mayúsculas
    y tildes, todas las palabras deben aparecer, primero los nombres que empiezan por la búsqueda."""
    rank = {path: i for i, path in enumerate(recent[:RECENT_LIMIT])}
    words = _fold(query).split()
    if not words:
        recents = sorted((c for c in items if c.path in rank), key=lambda c: rank[c.path])
        # sin libro, lo que se puede hacer ya (Abrir…) antes que la fila de atenuados
        rest = sorted((c for c in items if c.path not in rank), key=lambda c: not c.enabled)
        return recents + rest
    joined = " ".join(words)
    matched = []
    for idx, cmd in enumerate(items):
        name_f = _fold(cmd.name)
        path_f = _fold(cmd.path)
        sc_f = _fold(cmd.shortcut)
        haystack = f"{name_f} {path_f} {sc_f}"
        if not all(w in haystack for w in words):
            continue
        if name_f == joined:
            tier = 0
        elif name_f.startswith(joined):
            tier = 1
        elif any(w.startswith(words[0]) for w in name_f.split()):
            tier = 2
        elif joined in name_f:
            tier = 3
        elif path_f.startswith(joined):
            tier = 4
        else:
            tier = 5
        matched.append(((tier, not cmd.enabled, rank.get(cmd.path, RECENT_LIMIT), idx), cmd))
    matched.sort(key=lambda pair: pair[0])
    return [cmd for _, cmd in matched]


class _RowDelegate(QStyledItemDelegate):
    """Dibuja cada comando en dos líneas: nombre y atajo (o motivo atenuado) arriba, ubicación abajo."""

    def sizeHint(self, option, index):
        fm = QFontMetrics(option.font)
        return QSize(option.rect.width(), max(40, fm.height() * 2 + 12))

    def paint(self, painter, option, index):
        cmd = index.data(COMMAND_ROLE)
        if not isinstance(cmd, Command):
            return super().paint(painter, option, index)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        opt.text = ""
        style = opt.widget.style() if opt.widget else QApplication.style()
        style.drawControl(QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget)

        dark = bool(QApplication.instance().property("theme_dark"))
        tones = theme.colors(dark)
        recent = bool(index.data(RECENT_ROLE))

        painter.save()
        rect = opt.rect.adjusted(10, 5, -10, -5)
        name_font = QFont(opt.font)
        name_font.setWeight(QFont.Weight.DemiBold)
        sub_font = QFont(opt.font)
        sub_font.setPointSize(max(7, opt.font.pointSize() - 1))
        name_fm = QFontMetrics(name_font)
        sub_fm = QFontMetrics(sub_font)
        top_h = name_fm.height()
        top_rect = QRect(rect.left(), rect.top(), rect.width(), top_h)
        bot_rect = QRect(rect.left(), rect.top() + top_h + 2, rect.width(), rect.height() - top_h - 2)

        right_width = 0
        if cmd.enabled and cmd.shortcut:
            key_font = QFont(sub_font)
            key_font.setWeight(QFont.Weight.DemiBold)
            key_fm = QFontMetrics(key_font)
            badge_w = key_fm.horizontalAdvance(cmd.shortcut) + 12
            badge_h = min(top_h, key_fm.height() + 4)
            badge = QRect(top_rect.right() - badge_w, top_rect.top() + (top_h - badge_h) // 2, badge_w, badge_h)
            painter.setPen(QPen(QColor(tones["edge"]), 1))
            painter.setBrush(QColor(tones["card"]))
            painter.drawRoundedRect(badge, 4, 4)
            painter.setFont(key_font)
            painter.setPen(QColor(tones["muted"]))
            painter.drawText(badge, Qt.AlignmentFlag.AlignCenter, cmd.shortcut)
            right_width = badge_w + 8
        elif not cmd.enabled and cmd.reason:
            reason_font = QFont(sub_font)
            reason_font.setItalic(True)
            reason_fm = QFontMetrics(reason_font)
            reason_w = min(top_rect.width() // 2, reason_fm.horizontalAdvance(cmd.reason) + 4)
            reason_rect = QRect(top_rect.right() - reason_w, top_rect.top(), reason_w, top_h)
            painter.setFont(reason_font)
            painter.setPen(QColor(tones["hint"]))
            painter.drawText(reason_rect, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             reason_fm.elidedText(cmd.reason, Qt.TextElideMode.ElideRight, reason_w))
            right_width = reason_w + 8

        # Nombre del comando a la izquierda
        name_w = max(0, top_rect.width() - right_width)
        painter.setFont(name_font)
        painter.setPen(QColor(tones["ink"] if cmd.enabled else tones["hint"]))
        painter.drawText(QRect(top_rect.left(), top_rect.top(), name_w, top_h),
                         Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         name_fm.elidedText(cmd.name, Qt.TextElideMode.ElideRight, name_w))

        # Ruta legible (ubicación) debajo
        loc = cmd.path.rsplit(" › ", 1)[0] if " › " in cmd.path else "Ventana"
        sub_text = f"Reciente · {loc}" if recent else loc
        painter.setFont(sub_font)
        painter.setPen(QColor(tones["muted"] if cmd.enabled else tones["hint"]))
        painter.drawText(bot_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                         sub_fm.elidedText(sub_text, Qt.TextElideMode.ElideRight, bot_rect.width()))
        painter.restore()


def show(window, extra=()):
    """Abre la paleta de comandos sobre window y devuelve el diálogo."""
    parent = _widget(window)
    old = getattr(parent, "_palette_window", None)
    if old is not None and shiboken6.isValid(old):
        old.close()

    items = commands(window, extra=extra)
    recent = load_recent()
    recent_set = set(recent)

    win = qtk.Dialog(parent)
    win.setWindowTitle("Paleta de comandos")
    win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
    win.resize(theme.DIALOG["s"][0], 420)

    column = QVBoxLayout(win)
    m = theme.SPACE["pad"]
    column.setContentsMargins(m, m, m, m)
    column.setSpacing(theme.SPACE["gap"])

    entry = QLineEdit()
    entry.setPlaceholderText("Escribe un comando…")
    entry.setClearButtonEnabled(True)
    column.addWidget(entry)

    listing = QListWidget()
    listing.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    listing.setTextElideMode(Qt.TextElideMode.ElideRight)
    listing.setUniformItemSizes(True)
    listing.setItemDelegate(_RowDelegate(listing))
    column.addWidget(listing, 1)

    hint = qtk.label("Sin coincidencias", "muted")
    hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
    hint.hide()
    column.addWidget(hint)

    def refill(query=""):
        shown = filter_commands(items, query, recent)
        empty_query = not query.strip()
        listing.clear()
        for cmd in shown:
            row_item = QListWidgetItem(cmd.name)
            row_item.setData(COMMAND_ROLE, cmd)
            row_item.setData(RECENT_ROLE, empty_query and cmd.path in recent_set)
            listing.addItem(row_item)
        has_rows = listing.count() > 0
        listing.setVisible(has_rows)
        hint.setVisible(not has_rows)
        if has_rows:
            listing.setCurrentRow(0)

    def execute():
        current = listing.currentItem()
        if current is None:
            return False
        cmd = current.data(COMMAND_ROLE)
        if not isinstance(cmd, Command) or not cmd.enabled:
            return False
        record_recent(cmd.path)
        win.close()
        # Fuera del manejador del doble clic o de Intro: un diálogo modal (nativo, como «Elegir carpeta») borra la
        # paleta en su bucle y, al cancelarlo, Qt volvía a la lista ya borrada y la app se cerraba sola
        qtk.after(0, cmd.run)
        return True

    def on_entry_key(event):
        if event.type() != QEvent.Type.KeyPress or not listing.count():
            return False
        key = event.key()
        if key in (Qt.Key.Key_Down, Qt.Key.Key_Up, Qt.Key.Key_PageDown, Qt.Key.Key_PageUp):
            step = {Qt.Key.Key_Down: 1, Qt.Key.Key_Up: -1, Qt.Key.Key_PageDown: 6, Qt.Key.Key_PageUp: -6}[key]
            row = listing.currentRow()
            if key in (Qt.Key.Key_Down, Qt.Key.Key_Up):
                listing.setCurrentRow((row + step) % listing.count())
            else:
                listing.setCurrentRow(max(0, min(listing.count() - 1, row + step)))
            return True
        return False

    def on_list_key(event):
        if event.type() == QEvent.Type.KeyPress:
            text = event.text()
            if text and text.isprintable() and not (event.modifiers() & Qt.KeyboardModifier.ControlModifier):
                entry.setFocus()
                entry.insert(text)
                return True
        return False

    qtk.watch(entry, on_entry_key)
    qtk.watch(listing, on_list_key)
    entry.textChanged.connect(refill)
    entry.returnPressed.connect(execute)
    listing.itemDoubleClicked.connect(lambda _: execute())
    QShortcut(QKeySequence(Qt.Key.Key_Return), listing, execute, context=Qt.ShortcutContext.WidgetShortcut)
    QShortcut(QKeySequence(Qt.Key.Key_Enter), listing, execute, context=Qt.ShortcutContext.WidgetShortcut)

    win.recolor = lambda _dark=None: listing.viewport().update()
    refill()
    win.parts = {"entry": entry, "list": listing, "run": execute, "commands": items, "hint": hint}
    parent._palette_window = win

    # Centrada cerca de la parte superior de la ventana dueña (Dialog.showEvent asegura que quepa en pantalla)
    if parent is not None and parent.isVisible():
        geom = parent.frameGeometry()
        x = geom.x() + (geom.width() - win.width()) // 2
        y = geom.y() + min(72, max(24, geom.height() // 10))
        win.move(x, y)

    win.show()
    entry.setFocus()
    return win
