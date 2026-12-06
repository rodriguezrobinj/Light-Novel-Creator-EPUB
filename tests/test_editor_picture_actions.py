import json
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import Mock, patch

from PySide6.QtCore import QMimeData
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QApplication, QMenu, QToolButton

from lnc.editor.texteditor import picture_actions
from lnc.motor import convert
from lnc.ventana import illustrations
from lnc.ventana.app import images as app_images
from tests.helpers import JPEG, editor_on, jpeg, painted

TMP = None

PICTURE_LABELS = ["Cambiar ilustración…", "Texto alternativo…", "Girar 90°", "Recortar bordes blancos", "Exportar…"]
PLAIN_PASTE = "Pegar sin formato\tCtrl+Alt+V"


@contextmanager
def picture_editor(data=JPEG):
    block = convert.Block
    _, window, ed = editor_on([block("heading", 1, "Capítulo 1"), block("image", 1, image=data),
                               block("p", 1, "Uno.")], [0])
    try:
        yield window, ed
    finally:
        if not ed.closed:
            ed.win.done(0)
        window.close()


def picture_menu(ed):
    cursor = QTextCursor(ed.sheet.document().findBlockByNumber(1))
    ed.sheet.setTextCursor(cursor)
    return ed.mark_menu(ed.sheet.cursorRect(cursor).center())


def menu_action(menu, label):
    return next(action for action in menu.actions() if action.text() == label)


def rich_clipboard(text):
    mime = QMimeData()
    mime.setText(text)
    mime.setHtml("<p><i>Contenido con formato</i></p>")
    QApplication.clipboard().setMimeData(mime)


def test_editor_picture_menu_has_five_actions():
    with picture_editor() as (_, ed):
        menu = picture_menu(ed)
        labels = [action.text() for action in menu.actions()][:5]
        assert labels == PICTURE_LABELS, labels
        assert "Ctrl+X" in menu_action(menu, PICTURE_LABELS[0]).toolTip()


def test_editor_picture_rotates_and_undoes_in_main_window():
    data = jpeg(80, 40)
    with picture_editor(data) as (window, ed):
        history, edits = len(window.history), len(window.edits)
        window.alts[convert.image_key(data)] = "Una espada."
        menu = picture_menu(ed)
        menu_action(menu, "Girar 90°").trigger()
        rotated = window.book.blocks[1].image
        assert illustrations.image_size(rotated) == (40, 80)
        assert window.alts[convert.image_key(rotated)] == "Una espada."
        picture = ed.sheet.pictures[1]
        assert (picture.width(), picture.height()) == (40, 80)
        assert ed.shown == ("image", 1) and ed.canvas.width() < ed.canvas.height()
        assert not ed.dirty()
        assert len(window.history) == history + 1 and len(window.edits) == edits + 1
        kind, index, path = window.edits[-1]
        assert (kind, index) == ("image", 1) and Path(path).read_bytes() == rotated
        ed.win.done(0)
        window.undo()
        assert window.book.blocks[1].image == data and len(window.edits) == edits


def test_editor_picture_trims_only_if_there_are_white_borders():
    data = painted(100, 80, (255, 255, 255), (8, 6, 92, 74, (20, 20, 20))).tobytes("png")
    with picture_editor(data) as (window, ed):
        history, edits = len(window.history), len(window.edits)
        menu_action(picture_menu(ed), "Recortar bordes blancos").trigger()
        cropped = window.book.blocks[1].image
        assert illustrations.image_size(cropped) == (84, 68)
        assert len(window.history) == history + 1 and len(window.edits) == edits + 1
        with patch.object(QApplication, "beep") as beep:
            menu_action(picture_menu(ed), "Recortar bordes blancos").trigger()
            beep.assert_called_once_with()
        assert ed.note.text() == "No hay bordes blancos que recortar"
        assert window.book.blocks[1].image == cropped
        assert len(window.history) == history + 1 and len(window.edits) == edits + 1


def test_editor_picture_exports_and_saves_alt_text():
    with picture_editor() as (window, ed):
        target = TMP / "exportada"
        menu = picture_menu(ed)
        with patch.object(picture_actions.filedialog, "asksaveasfilename", return_value=str(target)) as dialog:
            menu_action(menu, "Exportar…").trigger()
            dialog.assert_called_once_with(initialfile="ilustracion-1.jpg", filetypes=illustrations.IMAGE_TYPES,
                                           parent=ed.win)
        assert target.with_suffix(".jpg").read_bytes() == JPEG
        with patch.object(app_images, "_ask_line", return_value=" Una espada. "):
            menu_action(menu, "Texto alternativo…").trigger()
        assert window.alts[convert.image_key(JPEG)] == "Una espada."


def test_editor_pastes_plain_text_from_sheet_menu_and_ribbon():
    with picture_editor() as (_, ed):
        clipboard = QApplication.clipboard()
        try:
            clipboard.clear()
            assert not menu_action(picture_menu(ed), PLAIN_PASTE).isEnabled()
            rich_clipboard("Más texto")
            menu = picture_menu(ed)
            labels = [action.text() for action in menu.actions()]
            assert labels[labels.index("Pegar") + 1] == PLAIN_PASTE
            assert menu_action(menu, PLAIN_PASTE).isEnabled()
            buttons = ed.edit_group.parentWidget().findChildren(QToolButton, "tool")
            button = next(button for button in buttons if button.accessibleName() == "Pegar sin formato")
            ed.sheet.moveCursor(QTextCursor.MoveOperation.End)
            ed.do("paste_plain")
            assert ed.sheet.dumped().endswith("Uno.Más texto")
            ed.sheet.undo()
            button.click()
            assert ed.sheet.dumped().endswith("Uno.Más texto")
        finally:
            clipboard.clear()


def test_editor_web_picture_menu_syncs_and_invalidates_cached_image():
    token, path, data = "[Ilustración 1]", "lnc/lnc-obj/1.jpg", jpeg(80, 40)
    with picture_editor(data) as (window, ed):
        files, original = {}, {token: (path, data)}
        ed.version_web_pictures(files, original)
        with patch.object(ed, "on_sheet", wraps=ed.on_sheet) as sync:
            menu = QMenu(ed.win)
            ed.web_menu_more(menu, {"token": token}, "")
            assert [action.text() for action in menu.actions()][:5] == PICTURE_LABELS
            menu_action(menu, "Girar 90°").trigger()
            sync.assert_called_once()
        rotated = window.book.blocks[1].image
        refreshed = {token: (path, rotated)}
        ed.version_web_pictures(files, refreshed)
        old_path, new_path = original[token][0], refreshed[token][0]
        assert old_path != new_path and files[new_path] == rotated


def test_editor_web_paste_shortcut_inserts_plain_clipboard_text():
    with picture_editor() as (_, ed):
        try:
            text = "Texto plano\nSegunda línea"
            rich_clipboard(text)
            web = Mock()
            with patch.multiple(ed, web=web, web_on=True):
                ed.web_polled(json.dumps({"wants": "paste_plain"}))
            web.call.assert_called_once_with("cmd", "insertText", text)
        finally:
            QApplication.clipboard().clear()
