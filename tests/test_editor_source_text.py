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


def test_source_text_disambiguates_duplicate_translations():
    """Dos originales distintos con la misma traducción normalizada se asignan en orden de aparición; si el
    recuento no permite distinguir cuál corresponde, se muestran ambos separados por « / »."""
    from lnc.ventana import app

    B = convert.Block
    done = {
        translate.key("Hello."): {"text": "Hola.", "source": "Hello.", "hand": False},
        translate.key("Hi."): {"text": "<i>Hola.</i>", "source": "Hi.", "hand": False},
    }
    # Caso 1: ambos párrafos aparecen en el capítulo -> se asignan en orden
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Hola."), B("p", 1, "<i>Hola.</i>")]
    root, window, first = editor_on(blocks, [0])
    first.win.done(0)
    _write_translation(window.pdf, done)
    window.settings["editor_side"] = "Texto original"
    ed = app.TextEditor(window, "0", *window.section_bounds(0))
    try:
        root.update()
        doc = ed.source_text_view.document()
        ordered = [doc.findBlockByNumber(i).text() for i in range(doc.blockCount())]
        ed.win.done(0)
    finally:
        window.close()
    assert ordered == ["(sin original guardado)", "Hello.", "Hi."], ordered

    # Caso 2: solo aparece una vez en el libro -> ambiguo, muestra ambos con « / »
    blocks_one = [B("heading", 1, "Capítulo 1"), B("p", 1, "Hola.")]
    root2, window2, first2 = editor_on(blocks_one, [0])
    first2.win.done(0)
    _write_translation(window2.pdf, done)
    window2.settings["editor_side"] = "Texto original"
    ed2 = app.TextEditor(window2, "0", *window2.section_bounds(0))
    try:
        root2.update()
        doc2 = ed2.source_text_view.document()
        ambiguous = [doc2.findBlockByNumber(i).text() for i in range(doc2.blockCount())]
        ed2.win.done(0)
    finally:
        window2.close()
    assert ambiguous == ["(sin original guardado)", "Hello. / Hi."], ambiguous


def test_source_text_loose_key_keeps_link_after_typography_edits():
    """Cambios de tipografía guardados (puntos suspensivos, comillas, rayas) conservan el vínculo gracias a la
    clave suelta (solo letras y dígitos en minúscula)."""
    from lnc.ventana import app

    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Hola…"),
        B("p", 1, "—Adiós —dijo él."),
        B("p", 1, "Otro texto distinto."),
    ]
    root, window, first = editor_on(blocks, [0])
    first.win.done(0)
    _write_translation(window.pdf, {
        translate.key("Hello..."): {"text": "Hola...", "source": "Hello...", "hand": False},
        translate.key('"Goodbye," he said.'): {
            "text": '"Adiós", dijo él.',
            "source": '"Goodbye," he said.',
            "hand": False,
        },
    })
    window.settings["editor_side"] = "Texto original"
    ed = app.TextEditor(window, "0", *window.section_bounds(0))
    try:
        root.update()
        doc = ed.source_text_view.document()
        shown = [doc.findBlockByNumber(i).text() for i in range(doc.blockCount())]
        ed.win.done(0)
    finally:
        window.close()
    assert shown == [
        "(sin original guardado)",
        "Hello...",
        '"Goodbye," he said.',
        "(sin original guardado)",
    ], shown


def test_source_text_cache_updates_on_edit_and_skips_redundant_walks():
    """Editar un párrafo en la hoja para que coincida con una traducción guardada actualiza la vista al instante;
    mover el cursor sin editar reutiliza la caché y evita recorrer el capítulo dos veces."""
    from lnc.ventana import app

    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Texto sin original."),
        B("p", 1, "Dos traducido."),
    ]
    root, window, first = editor_on(blocks, [0])
    first.win.done(0)
    _write_translation(window.pdf, {
        translate.key("One."): {"text": "Uno traducido.", "source": "One.", "hand": False},
        translate.key("Two."): {"text": "Dos traducido.", "source": "Two.", "hand": False},
    })
    window.settings["editor_side"] = "Texto original"
    ed = app.TextEditor(window, "0", *window.section_bounds(0))
    try:
        root.update()
        doc = ed.source_text_view.document()
        assert [doc.findBlockByNumber(i).text() for i in range(doc.blockCount())] == [
            "(sin original guardado)", "(sin original guardado)", "Two.",
        ]

        # Editar el bloque 1 en la hoja para que coincida con la traducción guardada
        b1 = ed.sheet.document().findBlockByNumber(1)
        cur = QTextCursor(b1)
        cur.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
        cur.insertText("Uno traducido.")
        ed.draw_source_text()
        assert [doc.findBlockByNumber(i).text() for i in range(doc.blockCount())] == [
            "(sin original guardado)", "One.", "Two.",
        ]

        # Mover el cursor sin editar: draw_source + follow_cursor no vuelven a recorrer self.blocks()
        walks = []
        orig_blocks = ed.blocks
        ed.blocks = lambda: (walks.append(1), orig_blocks())[1]
        try:
            ed.sheet.setTextCursor(QTextCursor(ed.sheet.document().findBlockByNumber(2)))
            ed.draw_source()
            ed.follow_cursor()
        finally:
            ed.blocks = orig_blocks
        assert walks == [], walks
        assert ed.page_label.text() == "Párrafo 3 de 3", ed.page_label.text()
        ed.win.done(0)
    finally:
        window.close()


def test_source_text_skips_hr_and_keeps_text_with_embedded_illustration():
    """Un <hr/> de un EPUB no cuenta como párrafo ni descuadra la numeración; un bloque que combina ilustración y
    texto conserva su texto y encuentra su original."""
    from lnc.ventana import app
    from tests.helpers import JPEG

    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Uno traducido."),
        B("break", 1, "", tag="hr"),
        B("image", 1, "", image=JPEG),
        B("p", 1, "Dos traducido."),
    ]
    root, window, first = editor_on(blocks, [0])
    first.win.done(0)
    _write_translation(window.pdf, {
        translate.key("One."): {"text": "Uno traducido.", "source": "One.", "hand": False},
        translate.key("Two."): {"text": "Dos traducido.", "source": "Two.", "hand": False},
    })
    window.settings["editor_side"] = "Texto original"
    ed = app.TextEditor(window, "0", *window.section_bounds(0))
    try:
        root.update()
        doc = ed.source_text_view.document()
        # Solo 3 bloques de texto (título, Uno, Dos); ni <hr/> ni [Ilustración 3] aparecen
        assert [doc.findBlockByNumber(i).text() for i in range(doc.blockCount())] == [
            "(sin original guardado)", "One.", "Two.",
        ]
        ed.sheet.setTextCursor(QTextCursor(ed.sheet.document().findBlockByNumber(4)))
        ed.follow_cursor()
        assert ed.page_label.text() == "Párrafo 3 de 3", ed.page_label.text()

        # Bloque mixto: texto pegado junto a la ilustración del bloque 3
        img_block = ed.sheet.document().findBlockByNumber(3)
        cur = QTextCursor(img_block)
        cur.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        cur.insertText("Uno traducido.")
        ed.draw_source_text()
        shown = [doc.findBlockByNumber(i).text() for i in range(doc.blockCount())]
        assert shown == ["(sin original guardado)", "One.", "One.", "Two."], shown
        ed.win.done(0)
    finally:
        window.close()


def test_source_text_arrows_stay_enabled_to_cross_chapters():
    """En «Texto original», las flechas ◀ ▶ siguen habilitadas en el primer y último párrafo cuando hay capítulo
    contiguo y permiten saltar entre capítulos."""
    from lnc.ventana import app

    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Uno traducido."),
        B("heading", 2, "Capítulo 2"),
        B("p", 2, "Dos traducido."),
    ]
    root, window, first = editor_on(blocks, [0, 2])
    first.win.done(0)
    _write_translation(window.pdf, {
        translate.key("One."): {"text": "Uno traducido.", "source": "One.", "hand": False},
        translate.key("Two."): {"text": "Dos traducido.", "source": "Two.", "hand": False},
    })
    window.settings["editor_side"] = "Texto original"
    ed = app.TextEditor(window, "0", *window.section_bounds(0))
    try:
        root.update()
        # Último párrafo del capítulo 1: ▶ sigue habilitado para saltar al capítulo 2
        ed.sheet.setTextCursor(QTextCursor(ed.sheet.document().findBlockByNumber(1)))
        ed.draw_source()
        assert ed.next_page.isEnabled(), "▶ debe seguir habilitado para pasar al capítulo siguiente"
        ed.next_page.click()
        root.update()
        assert ed.current == (2, 4), ed.current

        # Primer párrafo del capítulo 2: ◀ sigue habilitado para volver al capítulo 1
        assert ed.prev_page.isEnabled(), "◀ debe seguir habilitado para volver al capítulo anterior"
        ed.prev_page.click()
        root.update()
        assert ed.current == (0, 2), ed.current

        # Último párrafo del último capítulo: ▶ se deshabilita
        ed.open_section(2, 4)
        ed.sheet.setTextCursor(QTextCursor(ed.sheet.document().findBlockByNumber(1)))
        ed.draw_source()
        assert not ed.next_page.isEnabled() and ed.prev_page.isEnabled()
        ed.win.done(0)
    finally:
        window.close()
