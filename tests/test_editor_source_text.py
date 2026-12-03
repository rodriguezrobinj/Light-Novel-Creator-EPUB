import json
import os
from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QTextCursor
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from lnc.motor import convert, translate
from lnc.qt import theme
from lnc.ventana.translation import storage as translation_storage

from tests.helpers import editor_on

TMP = None


def _write_translation(pdf, done):
    """Escribe el .lnepub.traduccion.json junto al PDF de prueba en TMP."""
    path = translation_storage.path(pdf)
    path.write_text(json.dumps({"src": "en", "dst": "es", "done": done}, ensure_ascii=False), encoding="utf-8")
    return path


def test_source_text_tab_hidden_without_originals():
    """Sin archivo de traducción o sin originales guardados («source»), la pestaña «Texto original» no aparece."""
    from lnc.ventana import app

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Primer párrafo."), B("p", 1, "Segundo párrafo.")]
    root, window, ed = editor_on(blocks, [0])
    try:
        without_file = (ed.text_tab, ed.source_text_view, ed.side_tabs.count(), ed.side_tabs.tabText(0))
        ed.win.done(0)

        # Archivo con traducciones pero sin campo «source»: tampoco debe mostrarse la pestaña
        _write_translation(window.pdf, {
            translate.key("First paragraph."): {"text": "Primer párrafo.", "hand": False},
        })
        ed2 = app.TextEditor(window, "0", *window.section_bounds(0))
        without_source = (ed2.text_tab, ed2.source_text_view, ed2.side_tabs.count())
        ed2.win.done(0)
    finally:
        window.close()

    assert without_file == (None, None, 1, "Original"), without_file
    assert without_source == (None, None, 1), without_source


def test_source_text_tab_shows_originals_syncs_cursor_and_clicks():
    """Con originales guardados, «Texto original» aparece al final, lista los originales en orden y «(sin original
    guardado)» donde falta, sigue al cursor de la hoja, salta al hacer clic y permite seleccionar y copiar."""
    from lnc.ventana import app

    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Primer <i>párrafo</i> traducido."),
        B("break", 1),
        B("p", 1, "Segundo párrafo traducido."),
        B("p", 1, "Tercer párrafo sin original."),
    ]
    root, window, first = editor_on(blocks, [0])
    first.win.done(0)
    _write_translation(window.pdf, {
        translate.key("Chapter 1"): {"text": "Capítulo 1", "source": "Chapter 1", "hand": False},
        translate.key("First <i>paragraph</i>."): {
            "text": "Primer <i>párrafo</i> traducido.",
            "source": "First <i>paragraph</i>.",
            "hand": False,
        },
        translate.key("Second ⟦1⟧ paragraph."): {
            "text": "Segundo ⟦1⟧ párrafo traducido.",
            "source": "Second ⟦1⟧ paragraph.",
            "hand": False,
        },
    })
    ed = app.TextEditor(window, "0", *window.section_bounds(0))
    try:
        ed.win.resize(1200, 720)
        root.update()
        assert ed.text_tab is not None and ed.text_tab == ed.side_tabs.count() - 1
        assert ed.side_tabs.tabText(ed.text_tab) == "Texto original"
        assert ed.side_tabs.tabText(0) == "Original"

        ed.side_tabs.setCurrentIndex(ed.text_tab)
        root.update()
        view = ed.source_text_view
        assert view.isVisible() and ed.scroll.isHidden() and view.isReadOnly()

        doc = view.document()
        shown = [doc.findBlockByNumber(i).text() for i in range(doc.blockCount())]
        assert shown == [
            "Chapter 1",
            "First paragraph.",
            "Second paragraph.",
            "(sin original guardado)",
        ], shown

        # El párrafo sin original va en color «muted» del tema
        missing_cursor = QTextCursor(doc.findBlockByNumber(3))
        missing_cursor.movePosition(QTextCursor.MoveOperation.Right)
        missing_color = missing_cursor.charFormat().foreground().color().name()
        assert missing_color == QColor(theme.colors(False)["muted"]).name(), missing_color

        # Al abrir en el primer bloque (título), se resalta el primero con el color de selección del tema
        sels = view.extraSelections()
        assert len(sels) == 1 and sels[0].cursor.block().blockNumber() == 0
        assert sels[0].format.background().color().name() == QColor(theme.colors(False)["sel"]).name()
        assert ed.page_label.text() == "Párrafo 1 de 4", ed.page_label.text()

        # Mover el cursor en la hoja al bloque 3 (tras el separador) resalta «Second paragraph.»
        target_sheet_block = ed.sheet.document().findBlockByNumber(3)
        ed.sheet.setTextCursor(QTextCursor(target_sheet_block))
        ed.follow_cursor()
        sels = view.extraSelections()
        assert len(sels) == 1 and sels[0].cursor.block().blockNumber() == 2
        assert ed.page_label.text() == "Párrafo 3 de 4", ed.page_label.text()

        # Clic (sin arrastrar) sobre «First paragraph.» (bloque 1) lleva el cursor de la hoja al bloque 1
        layout = doc.documentLayout()
        box = layout.blockBoundingRect(doc.findBlockByNumber(1))
        click_pos = QPoint(int(box.left()) + 12, int(box.center().y()) - view.verticalScrollBar().value())
        QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, click_pos)
        root.update()
        assert ed.sheet.textCursor().block().blockNumber() == 1, ed.sheet.textCursor().block().blockNumber()
        assert ed.page_label.text() == "Párrafo 2 de 4", ed.page_label.text()

        # Seleccionar texto y copiar (Ctrl+C y menú contextual «Copiar») sin mover el cursor de la hoja
        sel_cursor = QTextCursor(doc.findBlockByNumber(2))
        sel_cursor.setPosition(doc.findBlockByNumber(2).position() + 6, QTextCursor.MoveMode.KeepAnchor)
        view.setTextCursor(sel_cursor)
        view.setFocus()
        root.update()
        QApplication.clipboard().clear()
        QTest.keyClick(view, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
        root.update()
        assert QApplication.clipboard().text() == "Second", repr(QApplication.clipboard().text())

        menu = ed.source_text_menu(click_pos)
        copy_action = next(a for a in menu.actions() if a.text().startswith("Copiar"))
        assert copy_action.isEnabled()
        QApplication.clipboard().clear()
        copy_action.trigger()
        assert QApplication.clipboard().text() == "Second", repr(QApplication.clipboard().text())
        assert ed.sheet.textCursor().block().blockNumber() == 1

        # Arrastrar para seleccionar sobre otro párrafo no salta el cursor de la hoja
        box2 = layout.blockBoundingRect(doc.findBlockByNumber(2))
        y2 = int(box2.center().y()) - view.verticalScrollBar().value()
        QTest.mousePress(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                         QPoint(int(box2.left()) + 2, y2))
        QTest.mouseMove(view.viewport(), QPoint(int(box2.left()) + 60, y2))
        QTest.mouseRelease(view.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                           QPoint(int(box2.left()) + 60, y2))
        root.update()
        assert ed.sheet.textCursor().block().blockNumber() == 1, ed.sheet.textCursor().block().blockNumber()
        ed.win.done(0)
    finally:
        window.close()


def test_source_text_reloads_on_mtime_dark_theme_and_option():
    """Al cambiar de mtime el archivo de traducción, la pestaña recarga los originales; respeta tema oscuro,
    la opción «Texto original» al abrir, el cambio de capítulo, las flechas ◀ ▶ y el zoom del panel."""
    from lnc.ventana import app

    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Uno traducido."),
        B("p", 1, "Dos traducido."),
        B("heading", 2, "Capítulo 2"),
        B("p", 2, "Untranslated source."),
    ]
    root, window, first = editor_on(blocks, [0, 3], dark=True)
    first.win.done(0)
    tr_path = _write_translation(window.pdf, {
        translate.key("One."): {"text": "Uno traducido.", "source": "One.", "hand": False},
        translate.key("Untranslated source."): {
            "text": "Traducción no aplicada.",
            "source": "Untranslated source.",
            "hand": False,
        },
    })
    window.settings["editor_side"] = "Texto original"
    ed = app.TextEditor(window, "0", *window.section_bounds(0))
    try:
        ed.win.resize(1200, 720)
        root.update()
        assert ed.side_tabs.currentIndex() == ed.text_tab
        view = ed.source_text_view
        doc = view.document()
        before = [doc.findBlockByNumber(i).text() for i in range(doc.blockCount())]
        assert before == ["(sin original guardado)", "One.", "(sin original guardado)"], before

        # Colores del tema oscuro en resaltado y línea gris, y repintado inmediato al cambiar de tema en vivo
        sels = view.extraSelections()
        assert sels and sels[0].format.background().color().name() == QColor(theme.colors(True)["sel"]).name()
        missing_cursor = QTextCursor(doc.findBlockByNumber(2))
        missing_cursor.movePosition(QTextCursor.MoveOperation.Right)
        assert missing_cursor.charFormat().foreground().color().name() == QColor(theme.colors(True)["muted"]).name()
        window.theme_var.set("Claro")
        window.apply_theme()
        sels_light = view.extraSelections()
        assert sels_light and sels_light[0].format.background().color().name() == QColor(theme.colors(False)["sel"]).name()
        missing_light = QTextCursor(doc.findBlockByNumber(2))
        missing_light.movePosition(QTextCursor.MoveOperation.Right)
        assert missing_light.charFormat().foreground().color().name() == QColor(theme.colors(False)["muted"]).name()
        window.theme_var.set("Oscuro")
        window.apply_theme()

        # Flechas ◀ ▶ avanzan y retroceden por párrafos en «Texto original»
        ed.step_page(1)
        assert ed.sheet.textCursor().block().blockNumber() == 1 and ed.page_label.text() == "Párrafo 2 de 3"
        ed.step_page(-1)
        assert ed.sheet.textCursor().block().blockNumber() == 0 and ed.page_label.text() == "Párrafo 1 de 3"

        # Zoom del panel escala la letra de «Texto original»
        size_100 = view.document().defaultFont().pointSizeF()
        ed.set_side_zoom(150)
        assert view.document().defaultFont().pointSizeF() > size_100

        # Al cambiar el archivo y su mtime, volver a la pestaña recarga el nuevo original
        _write_translation(window.pdf, {
            translate.key("One."): {"text": "Uno traducido.", "source": "One.", "hand": False},
            translate.key("Two."): {"text": "Dos traducido.", "source": "Two.", "hand": False},
            translate.key("Untranslated source."): {
                "text": "Traducción no aplicada.",
                "source": "Untranslated source.",
                "hand": False,
            },
        })
        st = tr_path.stat()
        os.utime(tr_path, (st.st_atime + 5, st.st_mtime + 5))
        ed.side_tabs.setCurrentIndex(0)
        ed.side_tabs.setCurrentIndex(ed.text_tab)
        root.update()
        after = [doc.findBlockByNumber(i).text() for i in range(doc.blockCount())]
        assert after == ["(sin original guardado)", "One.", "Two."], after

        # Cambiar de capítulo actualiza la vista y un bloque sin traducir muestra solo su original
        ed.step_section(1)
        root.update()
        chap2 = [doc.findBlockByNumber(i).text() for i in range(doc.blockCount())]
        assert chap2 == ["(sin original guardado)", "Untranslated source."], chap2
        ed.win.done(0)
    finally:
        window.close()
