"""Pruebas del asistente IA en «Editar texto…» (translate.assist, cuadro Antes/Propuesta, menús y deshacer)."""

import json
import threading
import time

from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QMenu

from lnc.editor.texteditor.assistant import NO_ORIGINAL_TIP
from lnc.motor import convert, translate
from lnc.qt import qtk
from lnc.ventana import palette
from lnc.ventana.translation import storage as translation_storage

from tests.helpers import editor_on

TMP = None


def _configure_ai(window, engine="OpenAI (ChatGPT)", key="sk-prueba", model="gpt-4.1-mini"):
    """Configura un motor de IA válido en settings['translate'] con la clave cifrada."""
    window.settings["translate"] = {
        "engine": engine,
        "models": {engine: model},
        "keys": {engine: translate.protect(key) if key else ""},
        "src": "en",
        "dst": "es",
    }


def _wait_assistant(root, win, seconds=5.0):
    """Bombea eventos Qt hasta que termine la petición en hilo del cuadro del asistente."""
    deadline = time.time() + seconds
    while win.state["busy"] and time.time() < deadline:
        root.update()
        time.sleep(0.01)
    root.update()
    assert not win.state["busy"], "la petición del asistente IA no terminó a tiempo"


def _write_translation(pdf, done):
    """Escribe el archivo .lnepub.traduccion.json junto al PDF temporal."""
    path = translation_storage.path(pdf)
    path.write_text(json.dumps({"src": "en", "dst": "es", "done": done}, ensure_ascii=False), encoding="utf-8")
    return path


def test_translate_assist_prompts_and_errors():
    """translate.assist arma prompts con glosario, nombres, notas y contexto vecino; rechaza motores sin IA."""
    calls = []
    orig_chat = translate._chat

    def fake_chat(name, engine, system, user, api_key, model, base, cached=""):
        calls.append((name, system, user, api_key, model, base))
        return json.dumps({"text": "Propuesta limpia."}, ensure_ascii=False)

    translate._chat = fake_chat
    try:
        out = translate.assist(
            "OpenAI (ChatGPT)",
            "polish",
            "Él dijo una cosa rara.",
            src="en",
            dst="es",
            api_key="sk-1",
            before=("Párrafo anterior 1.", "Párrafo anterior 2."),
            after=("Párrafo siguiente 1.",),
            glossary=[["Witch Cult", "Culto de la Bruja"], "Subaru"],
            notes="Emilia: habla de usted.",
        )
        assert out == "Propuesta limpia.", out
        _, system, user, key, model, _ = calls[-1]
        assert key == "sk-1" and model == "gpt-4.1-mini"
        assert "Witch Cult = Culto de la Bruja" in system and "Subaru" in system, system
        assert "Emilia: habla de usted." in system, system
        assert "Párrafo anterior 1." in user and "Párrafo siguiente 1." in user, user
        assert "Él dijo una cosa rara." in user, user

        translate.assist("Claude", "dialogue", '"Hola", dijo él.', api_key="sk-2")
        assert "RAE" in calls[-1][1] and "—" in calls[-1][1], calls[-1][1]

        translate.assist("Gemini", "retranslate", "Hola.", src="en", dst="es", api_key="sk-3", source="Hello there.")
        assert "Hello there." in calls[-1][2], calls[-1][2]

        # Motores que no son IA deben fallar con el mensaje en español
        for non_ai in ("Google (gratis, sin clave)", "DeepL", ""):
            try:
                translate.assist(non_ai, "polish", "Texto.")
                raise AssertionError(f"debía rechazar {non_ai!r}")
            except translate.TranslateError as e:
                assert "Elige un motor de IA" in str(e), str(e)

        # Retraducir sin original falla
        try:
            translate.assist("OpenAI (ChatGPT)", "retranslate", "Texto.", api_key="sk-1", source="")
            raise AssertionError("debía pedir original")
        except translate.TranslateError as e:
            assert "original" in str(e).lower(), str(e)

        # Respuesta mal formada -> TranslateError en español
        translate._chat = lambda *a, **k: "no es json"
        try:
            translate.assist("OpenAI (ChatGPT)", "polish", "Texto.", api_key="sk-1")
            raise AssertionError("debía fallar con JSON inválido")
        except translate.TranslateError as e:
            assert "no devolvió" in str(e), str(e)
    finally:
        translate._chat = orig_chat


def test_assistant_accept_replaces_paragraph_and_undo_single_step():
    """Aceptar reemplaza el párrafo (permitiendo retocar la propuesta), corre en un hilo y Ctrl+Z lo devuelve en 1 paso."""
    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Antes del cambio."),
        B("p", 1, "Este texto suena algo tosco al leerlo."),
        B("p", 1, "Después del cambio."),
    ]
    root, window, ed = editor_on(blocks, [0])
    _configure_ai(window)
    main_tid = threading.get_ident()
    seen_tids = []
    orig_chat = translate._chat

    def fake_chat(*args, **kwargs):
        seen_tids.append(threading.get_ident())
        return json.dumps({"text": "Este texto fluye mucho mejor al leerlo."}, ensure_ascii=False)

    translate._chat = fake_chat
    try:
        target_block = ed.sheet.document().findBlockByNumber(2)
        ed.sheet.setTextCursor(QTextCursor(target_block))
        win = ed.open_assistant("polish")
        assert win is not None and ed.assistant_window is win
        _wait_assistant(root, win)

        assert seen_tids and seen_tids[0] != main_tid, "la petición debe ejecutarse fuera del hilo de Qt"
        assert win.before_view.toPlainText() == "Este texto suena algo tosco al leerlo."
        assert win.proposal_edit.toPlainText() == "Este texto fluye mucho mejor al leerlo."
        assert "<span" in win.diff_view.toHtml()
        assert win.accept_btn.isEnabled()

        # El usuario puede retocar a mano la propuesta antes de aceptar
        win.proposal_edit.setPlainText("Este texto fluye con total naturalidad.")
        root.update()
        win.accept_btn.click()
        root.update()

        assert ed.assistant_window is None
        lines = [ed.sheet.document().findBlockByNumber(i).text() for i in range(4)]
        assert lines == [
            "Capítulo 1",
            "Antes del cambio.",
            "Este texto fluye con total naturalidad.",
            "Después del cambio.",
        ], lines

        # Un solo paso de deshacer devuelve el párrafo exacto anterior
        ed.sheet.undo()
        root.update()
        assert ed.sheet.document().findBlockByNumber(2).text() == "Este texto suena algo tosco al leerlo."
        ed.win.done(0)
    finally:
        translate._chat = orig_chat
        window.close()


def test_assistant_selection_only_changes_selected_text():
    """Con una selección parcial, solo se envía y reemplaza el fragmento seleccionado."""
    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Ella dijo hola mundo con una sonrisa."),
    ]
    root, window, ed = editor_on(blocks, [0])
    _configure_ai(window)
    received = []
    orig_chat = translate._chat

    def fake_chat(name, engine, system, user, *args, **kwargs):
        received.append(user)
        return json.dumps({"text": "buenos días"}, ensure_ascii=False)

    translate._chat = fake_chat
    try:
        blk = ed.sheet.document().findBlockByNumber(1)
        pos = blk.position() + blk.text().index("hola mundo")
        cur = QTextCursor(ed.sheet.document())
        cur.setPosition(pos)
        cur.setPosition(pos + len("hola mundo"), QTextCursor.MoveMode.KeepAnchor)
        ed.sheet.setTextCursor(cur)

        win = ed.open_assistant("polish")
        _wait_assistant(root, win)
        assert "hola mundo" in received[0]
        win.accept_btn.click()
        root.update()

        assert ed.sheet.document().findBlockByNumber(1).text() == "Ella dijo buenos días con una sonrisa."
        ed.sheet.undo()
        root.update()
        assert ed.sheet.document().findBlockByNumber(1).text() == "Ella dijo hola mundo con una sonrisa."
        ed.win.done(0)
    finally:
        translate._chat = orig_chat
        window.close()


def test_assistant_cancel_retry_and_error():
    """Cancelar no toca la hoja; Reintentar vuelve a pedir; TranslateError muestra el error sin tocar nada."""
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Párrafo original.")]
    root, window, ed = editor_on(blocks, [0])
    _configure_ai(window)
    replies = iter([
        json.dumps({"text": "Primera propuesta."}),
        json.dumps({"text": "Segunda propuesta."}),
    ])
    orig_chat = translate._chat

    def fake_chat(*args, **kwargs):
        return next(replies)

    translate._chat = fake_chat
    try:
        ed.sheet.setTextCursor(QTextCursor(ed.sheet.document().findBlockByNumber(1)))
        win = ed.open_assistant("polish")
        _wait_assistant(root, win)
        assert win.proposal_edit.toPlainText() == "Primera propuesta."

        win.retry_btn.click()
        _wait_assistant(root, win)
        assert win.proposal_edit.toPlainText() == "Segunda propuesta."

        win.cancel_btn.click()
        root.update()
        assert ed.assistant_window is None
        assert ed.sheet.document().findBlockByNumber(1).text() == "Párrafo original."

        # TranslateError: muestra el error y no modifica la hoja
        def fail_chat(*args, **kwargs):
            raise translate.TranslateError("OpenAI (ChatGPT): la clave no es válida o no tiene permiso.")

        translate._chat = fail_chat
        win2 = ed.open_assistant("dialogue")
        _wait_assistant(root, win2)
        assert "la clave no es válida" in win2.status_label.text(), win2.status_label.text()
        assert not win2.accept_btn.isEnabled() and win2.retry_btn.isEnabled()
        win2.cancel_btn.click()
        root.update()
        assert ed.sheet.document().findBlockByNumber(1).text() == "Párrafo original."
        ed.win.done(0)
    finally:
        translate._chat = orig_chat
        window.close()


def test_assistant_warns_when_unconfigured_or_paragraph_changed():
    """Sin motor/clave de IA avisa dónde configurarlo; si el párrafo cambió mientras tanto, avisa y no lo pisa."""
    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "Texto inicial del párrafo.")]
    root, window, ed = editor_on(blocks, [0])
    shown = []
    orig_show = qtk._MessageBox._show
    orig_chat = translate._chat
    qtk._MessageBox._show = staticmethod(lambda icon, title, msg, buttons, parent: shown.append((title, msg)))
    try:
        ed.sheet.setTextCursor(QTextCursor(ed.sheet.document().findBlockByNumber(1)))
        # Sin motor configurado
        window.settings.pop("translate", None)
        assert ed.open_assistant("polish") is None
        assert shown and "Herramientas" in shown[-1][1] and "Traducir" in shown[-1][1], shown[-1]

        # Motor que no es IA (DeepL)
        window.settings["translate"] = {"engine": "DeepL", "keys": {}, "models": {}}
        assert ed.open_assistant("polish") is None
        assert "motor de IA" in shown[-1][1], shown[-1]

        # Motor de IA sin clave
        _configure_ai(window, key="")
        assert ed.open_assistant("polish") is None
        assert "clave" in shown[-1][1].lower(), shown[-1]

        # Párrafo cambiado mientras el cuadro estaba abierto: avisa y no pisa el texto
        _configure_ai(window, key="sk-ok")
        translate._chat = lambda *a, **k: json.dumps({"text": "Propuesta tardía."})
        win = ed.open_assistant("polish")
        _wait_assistant(root, win)

        blk = ed.sheet.document().findBlockByNumber(1)
        cur = QTextCursor(blk)
        cur.movePosition(QTextCursor.MoveOperation.EndOfBlock)
        cur.insertText(" Editado a mano.")
        root.update()

        shown.clear()
        win.accept_btn.click()
        root.update()
        assert shown and "cambió" in shown[-1][1].lower(), shown
        assert ed.sheet.document().findBlockByNumber(1).text() == "Texto inicial del párrafo. Editado a mano."
        win.cancel_btn.click()
        root.update()
        ed.win.done(0)
    finally:
        qtk._MessageBox._show = orig_show
        translate._chat = orig_chat
        window.close()


def test_assistant_retranslate_menus_ribbon_and_palette():
    """Sin original, «Retraducir» sale desactivada con tooltip; con original se activa y envía original + glosario."""
    from lnc.ventana import app

    B = convert.Block
    blocks = [
        B("heading", 1, "Capítulo 1"),
        B("p", 1, "Texto traducido."),
        B("p", 1, "Siguiente párrafo."),
    ]
    root, window, ed = editor_on(blocks, [0])
    try:
        blk = ed.sheet.document().findBlockByNumber(1)
        ed.sheet.setTextCursor(QTextCursor(blk))
        ed.sync_assistant_menu()

        # Botón «IA» en la cinta (pestaña Revisar) y recogido por la paleta de comandos
        assert ed.assistant_btn.text() == "IA"
        ribbon_actions = ed.assistant_btn.menu().actions()
        assert [a.text() for a in ribbon_actions] == [
            "Retraducir desde el original",
            "Pulir fluidez",
            "Corregir puntuación de diálogo",
            "Otra instrucción…",
        ]
        assert not ribbon_actions[0].isEnabled() and ribbon_actions[0].toolTip() == NO_ORIGINAL_TIP

        # Menú contextual de la hoja: submenú «IA» antes de Deshacer
        pos = ed.sheet.cursorRect(QTextCursor(blk)).center()
        ctx = ed.mark_menu(pos)
        ia_action = next((a for a in ctx.actions() if a.menu() is not None and a.text() == "IA"), None)
        assert ia_action is not None, [a.text() for a in ctx.actions()]
        retranslate_act = ia_action.menu().actions()[0]
        assert not retranslate_act.isEnabled() and retranslate_act.toolTip() == NO_ORIGINAL_TIP

        # Paleta de comandos recoge las acciones del botón «IA» de la cinta
        cmds = {c.path for c in palette.commands(ed)}
        assert "Revisar › IA › Pulir fluidez" in cmds, sorted(p for p in cmds if "IA" in p)

        # Menú contextual de la hoja web también añade el submenú «IA»
        web_menu = QMenu(ed.win)
        ed.web_menu_more(web_menu, {"home": 1}, "Texto")
        web_ia = next((a.menu() for a in web_menu.actions() if a.menu() is not None and a.text() == "IA"), None)
        assert web_ia is not None and not web_ia.actions()[0].isEnabled()
        ed.win.done(0)

        # Ahora con original guardado + glosario + notas: «Retraducir» se activa y manda todo a la IA
        _write_translation(window.pdf, {
            translate.key("Original English sentence."): {
                "text": "Texto traducido.",
                "source": "Original English sentence.",
                "hand": False,
            },
        })
        _configure_ai(window)
        window.tr_glossary = [["Guild", "Gremio"]]
        window.glossary = ["Kazuma"]
        window.tr_notes = "Kazuma: tono sarcástico."
        ed2 = app.TextEditor(window, "0", *window.section_bounds(0))
        captured = []
        orig_chat = translate._chat
        translate._chat = lambda name, engine, system, user, *a, **k: (
            captured.append((system, user)) or json.dumps({"text": "Frase inglesa original."}, ensure_ascii=False)
        )
        try:
            blk2 = ed2.sheet.document().findBlockByNumber(1)
            ed2.sheet.setTextCursor(QTextCursor(blk2))
            ed2.sync_assistant_menu()
            assert ed2.assistant_btn.menu().actions()[0].isEnabled()

            ctx2 = ed2.mark_menu(ed2.sheet.cursorRect(QTextCursor(blk2)).center())
            ia2 = next(a.menu() for a in ctx2.actions() if a.menu() is not None and a.text() == "IA")
            assert ia2.actions()[0].isEnabled()

            win = ed2.open_assistant("retranslate")
            _wait_assistant(root, win)
            # Repintado del diff al cambiar a tema oscuro con el cuadro abierto
            window.theme_var.set("Oscuro")
            window.apply_theme()
            assert "<span" in win.diff_view.toHtml()
            window.theme_var.set("Claro")
            window.apply_theme()
            system, user = captured[0]
            assert "Guild = Gremio" in system and "Kazuma" in system and "tono sarcástico" in system, system
            assert "Original English sentence." in user and "Siguiente párrafo." in user, user
            win.accept_btn.click()
            root.update()
            assert ed2.sheet.document().findBlockByNumber(1).text() == "Frase inglesa original."
            ed2.win.done(0)
        finally:
            translate._chat = orig_chat
    finally:
        window.close()


def test_assistant_accept_keeps_inline_format():
    """Aceptar cambia solo lo que difiere: la cursiva de una palabra que la IA deja igual sigue en cursiva."""
    B = convert.Block
    root, window, ed = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Era <i>muy</i> tosco al hablar.")], [0])
    _configure_ai(window)
    orig_chat = translate._chat
    translate._chat = lambda *a, **k: json.dumps({"text": "Era muy torpe al hablar."}, ensure_ascii=False)
    try:
        ed.sheet.setTextCursor(QTextCursor(ed.sheet.document().findBlockByNumber(1)))
        win = ed.open_assistant("polish")
        _wait_assistant(root, win)
        win.accept_btn.click()
        root.update()
        line = ed.sheet.content().split("\n\n")[1]
        ed.win.done(0)
    finally:
        translate._chat = orig_chat
        window.close()
    assert line == "Era <i>muy</i> torpe al hablar.", line


def _accept_proposal(text, answer):
    """Aplica la propuesta answer de la IA sobre el párrafo text: (línea, párrafos, pasos de deshacer, aviso)."""
    B = convert.Block
    root, window, ed = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, text)], [0])
    _configure_ai(window)
    orig_chat = translate._chat
    translate._chat = lambda *a, **k: json.dumps({"text": answer}, ensure_ascii=False)
    try:
        doc = ed.sheet.document()
        ed.sheet.setTextCursor(QTextCursor(doc.findBlockByNumber(1)))
        steps = doc.availableUndoSteps()
        win = ed.open_assistant("polish")
        _wait_assistant(root, win)
        win.accept_btn.click()
        root.update()
        result = (ed.sheet.content().split("\n\n")[1], doc.blockCount(), doc.availableUndoSteps() - steps,
                  ed.note.text())
        ed.win.done(0)
    finally:
        translate._chat = orig_chat
        window.close()
    return result


def test_assistant_accept_keeps_line_breaks_in_paragraph():
    """En un párrafo con <br/>, el salto nuevo que propone la IA es otro <br/>: insertText de Qt hace párrafo de
    cada «\\n» y lo partía en dos."""
    line, blocks, _, _ = _accept_proposal("Uno<br/>dos.", "Uno,\ndos y\ntres.")
    assert (line, blocks) == ("Uno,<br/>dos y<br/>tres.", 2), (line, blocks)


def test_assistant_accept_moves_paragraph_breaks():
    """Con dos párrafos seleccionados, el corte que la IA mueve sigue siendo de párrafo. Con <br/> y párrafos
    mezclados, cada salto guarda su clase; en un párrafo sin saltos, uno nuevo es párrafo, como antes."""
    B = convert.Block
    root, window, ed = editor_on([B("heading", 1, "Capítulo 1"), B("p", 1, "Uno dos."), B("p", 1, "Tres.")], [0])
    _configure_ai(window)
    orig_chat = translate._chat
    translate._chat = lambda *a, **k: json.dumps({"text": "Uno.\nDos tres."}, ensure_ascii=False)
    try:
        doc = ed.sheet.document()
        cursor = QTextCursor(doc.findBlockByNumber(1))
        last = doc.findBlockByNumber(2)
        cursor.setPosition(last.position() + last.length() - 1, QTextCursor.MoveMode.KeepAnchor)
        ed.sheet.setTextCursor(cursor)
        win = ed.open_assistant("polish")
        _wait_assistant(root, win)
        win.accept_btn.click()
        root.update()
        lines = ed.sheet.content().split("\n\n")[1:]
        ed.win.done(0)
    finally:
        translate._chat = orig_chat
        window.close()
    assert lines == ["Uno.", "Dos tres."], lines
    from lnc.editor.texteditor.assistant import _with_breaks
    line, par = chr(0x2028), chr(0x2029)
    assert _with_breaks(f"a{line}b{par}c", "a b c\nd") == f"a b c{par}d"  # la IA juntó: el nuevo, de párrafo
    assert _with_breaks(f"a{line}b", "a\nb\nc") == f"a{line}b{line}c"  # en un solo párrafo, de línea
    assert _with_breaks(f"a{line}b{par}c", "a\nb c\nd") == f"a{line}b c{par}d"  # mismos saltos, en orden
    assert _with_breaks("a b", "a\nb") == f"a{par}b"


def test_assistant_accept_same_text_changes_nothing():
    """Una propuesta igual al original no deja paso en Ctrl+Z ni dice «cambio aplicado»."""
    line, _, steps, note = _accept_proposal("Era muy torpe.", "Era muy torpe.")
    assert (line, steps) == ("Era muy torpe.", 0), (line, steps)
    assert "sin cambios" in note, note


def test_assistant_custom_instruction_prompt_history_and_retry():
    """«Otra instrucción…» manda la instrucción con el mismo glosario y contexto, la recuerda arriba del historial
    (sin repetir, como mucho 10) y Reintentar la reutiliza sin volver a preguntar."""
    from lnc.editor.texteditor import assistant

    B = convert.Block
    blocks = [B("heading", 1, "Capítulo 1"), B("p", 1, "—Hola, Kazuma-sama —dijo ella."), B("p", 1, "Siguiente.")]
    root, window, ed = editor_on(blocks, [0])
    _configure_ai(window)
    window.glossary = ["Kazuma"]
    window.settings["assistant_instructions"] = ["pasa a trato de usted"] + [f"vieja {n}" for n in range(12)]
    captured, asked = [], []
    orig_chat, orig_ask = translate._chat, assistant.QInputDialog.getItem
    translate._chat = lambda name, engine, system, user, *a, **k: (
        captured.append((system, user)) or json.dumps({"text": "—Buenas, Kazuma-sama —dijo ella."}, ensure_ascii=False))

    def fake_ask(parent, title, label, items, current, editable):
        asked.append(list(items))
        return "  conserva el honorífico -sama ", True

    assistant.QInputDialog.getItem = fake_ask
    try:
        ed.sheet.setTextCursor(QTextCursor(ed.sheet.document().findBlockByNumber(1)))
        win = ed.open_assistant("custom")
        _wait_assistant(root, win)
        assert asked and asked[0][0] == "pasa a trato de usted", asked
        system, user = captured[-1]
        assert "conserva el honorífico -sama" in system and "Kazuma" in system, system
        assert "Kazuma-sama" in user and "Siguiente." in user, user
        assert "conserva el honorífico -sama" in win.windowTitle(), win.windowTitle()
        recent = window.settings["assistant_instructions"]
        assert recent[0] == "conserva el honorífico -sama" and recent[1] == "pasa a trato de usted", recent
        assert len(recent) == assistant.RECENT_INSTRUCTIONS, recent
        win.retry_btn.click()
        _wait_assistant(root, win)
        assert len(asked) == 1 and len(captured) == 2 and "honorífico" in captured[-1][0]
        win.accept_btn.click()
        root.update()
        assert ed.sheet.document().findBlockByNumber(1).text() == "—Buenas, Kazuma-sama —dijo ella."

        # Cancelar la instrucción no abre nada ni toca el historial
        assistant.QInputDialog.getItem = lambda *a: ("", False)
        assert ed.open_assistant("custom") is None and window.settings["assistant_instructions"] == recent
        try:
            translate.assist("OpenAI (ChatGPT)", "custom", "Texto.", api_key="sk-1", instruction="  ")
            raise AssertionError("debía pedir la instrucción")
        except translate.TranslateError as e:
            assert "Escribe qué debe hacer" in str(e), str(e)
        ed.win.done(0)
    finally:
        translate._chat = orig_chat
        assistant.QInputDialog.getItem = orig_ask
        window.close()
