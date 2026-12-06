"""Asistente IA en el editor: retraducir desde el original, pulir fluidez, corregir puntuación de diálogo u otra
instrucción del usuario."""

import difflib
import html
import queue
import re
import threading
import traceback

import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QInputDialog,
    QMenu,
    QPlainTextEdit,
    QProgressBar,
    QSplitter,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from lnc.motor import translate
from lnc.qt import qtk, theme
from lnc.qt.qtk import Dialog, StatusLabel, messagebox
from lnc.qt.qtk import button as _button, label as _label, row as _row
from lnc.util import sidefiles
from lnc.ventana import report

from .source_text import _block_plain_text, _is_source_block

ASSISTANT_ACTIONS = (
    ("retranslate", "Retraducir desde el original",
     "Pide a la IA una nueva traducción usando el original guardado de este párrafo"),
    ("polish", "Pulir fluidez",
     "Mejora la naturalidad y fluidez en español sin cambiar el sentido ni los nombres"),
    ("dialogue", "Corregir puntuación de diálogo",
     "Ajusta rayas (—), incisos y signos de diálogo según la RAE sin cambiar las palabras"),
    ("custom", "Otra instrucción…",
     "Un encargo a tu medida sobre el párrafo o la selección: «pasa a trato de usted», «tono más arcaico», "
     "«conserva el honorífico -sama»…"),
)
RECENT_INSTRUCTIONS = 10  # las últimas instrucciones, en settings["assistant_instructions"]
NO_ORIGINAL_TIP = "No hay texto original guardado para este párrafo"
POLL_MS = 40


def _set_status_style(label, name):
    """Cambia el objectName del rótulo de estado (muted/warn/ok) y vuelve a aplicar el estilo del tema."""
    if label.objectName() != name:
        label.setObjectName(name)
        label.style().unpolish(label)
        label.style().polish(label)


PIECES = re.compile(r"\w+|\s+|[^\w\s]")  # palabras, espacios y signos sueltos


def _changes(before, after):
    """[(op, i1, i2, j1, j2)] de before a after en posiciones de carácter, comparando por palabras: letra a letra,
    una selección de 8000 caracteres tardaba 6 s en el hilo de la ventana."""
    old, new = PIECES.findall(before), PIECES.findall(after)
    starts_old, starts_new = [0], [0]
    for piece in old:
        starts_old.append(starts_old[-1] + len(piece))
    for piece in new:
        starts_new.append(starts_new[-1] + len(piece))
    return [(op, starts_old[a1], starts_old[a2], starts_new[b1], starts_new[b2])
            for op, a1, a2, b1, b2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes()]


def _diff_document(before, after, dark):
    """HTML de diferencias entre before y after con los colores del tema, conservando saltos de línea."""
    colors, tags = theme.colors(dark), theme.diff_tags(dark)
    out = []
    for op, i1, i2, j1, j2 in _changes(before, after):
        if op == "equal":
            out.append(html.escape(before[i1:i2]))
            continue
        if i2 > i1:
            out.append(report._span_html(before[i1:i2], tags["old"]["foreground"], tags["old"]["background"],
                                         strike=True))
        if j2 > j1:
            out.append(report._span_html(after[j1:j2], tags["new"]["foreground"], tags["new"]["background"]))
    body = "".join(out).replace("\n", "<br/>")
    return (f'<div style="color:{colors["ink"]}; line-height:1.45; white-space:pre-wrap;">'
            f'{body}</div>')


def _keep_edges(original, proposed):
    """La propuesta con los espacios de los bordes del original: la IA los quita y, en una selección, pegaba
    dos palabras."""
    lead, trail = re.match(r"\s*", original).group(), re.search(r"\s*$", original).group()
    return lead + proposed.strip() + trail if original.strip() else proposed


def _with_breaks(raw, proposed):
    """proposed con cada salto que la IA ve como «nueva línea» vuelto salto de línea (<br/>) o de párrafo, como los
    de raw: insertText de Qt hace de cada uno un párrafo y partía en dos un párrafo con <br/>. Mismo largo."""
    breaks = [c for c in raw if c in "\u2028\u2029"]
    count = proposed.count("\n")
    if count != len(breaks):  # la IA juntó o partió: lo nuevo, de línea solo si raw solo tenía saltos de línea
        breaks = ["\u2028" if breaks and "\u2029" not in breaks else "\u2029"] * count
    kinds = iter(breaks)
    return "".join(next(kinds) if c == "\n" else c for c in proposed)


class AssistantMixin:
    """Pide propuestas al motor de IA de Traducir sin congelar la ventana y las aplica en un paso de deshacer."""

    def assistant_original(self, block=None):
        """Texto original guardado del párrafo block (o el del cursor), reutilizando SourceTextMixin; '' si falta."""
        if not self.load_source_texts():
            return ""
        if block is None:
            block = self.sheet.textCursor().block()
        if not block.isValid() or not _is_source_block(block):
            return ""
        match = self._match_texts(self._candidates_for(block))
        if not match:
            return ""
        if len(match[1]) == 1:
            return match[1][0]
        # Varios originales para la misma traducción: la resolución por capítulo desambigua por orden de aparición
        text_blocks = [b for b in self.blocks() if _is_source_block(b)]
        originals = self._resolve_originals(text_blocks)
        num = block.blockNumber()
        for b, orig in zip(text_blocks, originals):
            if b.blockNumber() == num:
                return orig or ""
        return ""

    def build_assistant_menu(self):
        """Menú del botón «IA» en la cinta (pestaña Revisar); actualiza «Retraducir» al abrirse."""
        menu = QMenu(self.win)
        menu.setToolTipsVisible(True)
        for key, label, tip in ASSISTANT_ACTIONS:
            action = menu.addAction(label, lambda _=False, a=key: (self.drop_ribbon(), self.run_assistant(a)))
            action.setData(key)
            action.setToolTip(tip)
        menu.aboutToShow.connect(lambda m=menu: self.sync_assistant_menu(m))
        self.assistant_ribbon_menu = menu
        return menu

    def sync_assistant_menu(self, menu=None, block=None):
        """Activa o desactiva «Retraducir desde el original» según haya original guardado para el párrafo."""
        menu = getattr(self, "assistant_ribbon_menu", None) if menu is None else menu
        if menu is None or not shiboken6.isValid(menu):
            return
        has_orig = bool(self.assistant_original(block))
        retranslate_tip = ASSISTANT_ACTIONS[0][2]
        for action in menu.actions():
            if action.data() == "retranslate":
                action.setEnabled(has_orig)
                action.setToolTip(retranslate_tip if has_orig else NO_ORIGINAL_TIP)

    def assistant_menu(self, menu, block=None, on_web=False):
        """Añade el submenú «IA» al menú contextual de la hoja (o de la hoja web, pasando por on_sheet)."""
        if block is None:
            block = self.sheet.textCursor().block()
        if not self.sheet.textCursor().hasSelection() and (not block.isValid() or not _is_source_block(block)):
            return None
        sub = menu.addMenu("IA")
        sub.setToolTipsVisible(True)
        for key, label, tip in ASSISTANT_ACTIONS:
            if on_web:
                cb = lambda _=False, a=key: self.on_sheet(lambda a=a: self.open_assistant(a))
            else:
                cb = lambda _=False, a=key: self.open_assistant(a)
            action = sub.addAction(label, cb)
            action.setData(key)
            action.setToolTip(tip)
        self.sync_assistant_menu(sub, block)
        return sub

    def run_assistant(self, action):
        """Lanza el asistente sobre la hoja; si se edita en la hoja web, sincroniza antes con on_sheet."""
        if getattr(self, "web_on", False) and not getattr(self, "web_busy", False):
            self.on_sheet(lambda a=action: self.open_assistant(a))
        else:
            self.open_assistant(action)

    def assistant_config(self):
        """(motor, clave, modelo, url, src, dst) de settings['translate'], o None tras avisar qué falta."""
        prefs = self.app.settings.get("translate")
        if not isinstance(prefs, dict):
            prefs = {}
        name = str(prefs.get("engine") or "")
        info = translate.ENGINES.get(name)
        where = "Herramientas → Traducir… (u Opciones → Traducción)"
        if not info or "model" not in info:
            messagebox.showinfo(
                "Asistente IA",
                f"No hay ningún motor de IA configurado.\n\nElige uno (OpenAI, Claude, Gemini…) en {where}.",
                parent=self.win,
            )
            return None
        models = prefs.get("models") if isinstance(prefs.get("models"), dict) else {}
        keys = prefs.get("keys") if isinstance(prefs.get("keys"), dict) else {}
        model = str(models.get(name) or info.get("model") or "").strip()
        api_key = translate.unprotect(str(keys.get(name) or "")).strip()
        base = (str(prefs.get("base") or "").strip() if info.get("custom") else "") or info.get("base", "")
        if not model:
            messagebox.showinfo(
                "Asistente IA",
                f"Falta elegir un modelo para {name}.\n\nConfigúralo en {where}.",
                parent=self.win,
            )
            return None
        if info.get("key") and not api_key:
            messagebox.showinfo(
                "Asistente IA",
                f"Falta la clave API de {name}.\n\nConfigúrala en {where}.",
                parent=self.win,
            )
            return None
        if info.get("custom") and not base:
            messagebox.showinfo(
                "Asistente IA",
                f"Falta la dirección URL del servidor para {name}.\n\nConfigúrala en {where}.",
                parent=self.win,
            )
            return None
        src = str(prefs.get("src") or "auto")
        dst = str(prefs.get("dst") or "es")
        return name, api_key, model, base, src, dst

    def assistant_glossary(self):
        """Glosario de traducción [[original, traducción]] y nombres propios de la serie para la IA."""
        items = []
        for pair in getattr(self.app, "tr_glossary", ()) or ():
            if isinstance(pair, (list, tuple)) and len(pair) >= 2:
                a, b = str(pair[0]).strip(), str(pair[1]).strip()
                if a and b:
                    items.append([a, b])
        for name in getattr(self.app, "glossary", ()) or ():
            term = str(name).strip()
            if term:
                items.append(term)
        return items

    def _assistant_neighbors(self, block, step, limit=2):
        """Hasta limit párrafos vecinos con texto antes (step=-1) o después (step=1) de block."""
        found, cur = [], block.previous() if step < 0 else block.next()
        while cur.isValid() and len(found) < limit:
            if _is_source_block(cur):
                plain = _block_plain_text(cur)
                if plain:
                    found.append(plain)
            cur = cur.previous() if step < 0 else cur.next()
        return list(reversed(found)) if step < 0 else found

    def _assistant_target(self):
        """Rango de la selección (o del párrafo del cursor), su instantánea y los párrafos vecinos."""
        sheet = self.sheet
        doc = sheet.document()
        cursor = sheet.textCursor()
        if cursor.hasSelection():
            start_pos, end_pos = cursor.selectionStart(), cursor.selectionEnd()
            raw = cursor.selectedText()
        else:
            block = cursor.block()
            sel = QTextCursor(block)
            sel.movePosition(QTextCursor.MoveOperation.EndOfBlock, QTextCursor.MoveMode.KeepAnchor)
            start_pos, end_pos = sel.selectionStart(), sel.selectionEnd()
            raw = sel.selectedText()
        if "\ufffc" in raw:
            messagebox.showinfo(
                "Asistente IA",
                "La selección contiene una ilustración o separador. Elige solo texto.",
                parent=self.win,
            )
            return None
        text = raw.replace("\u2029", "\n").replace("\u2028", "\n")
        if not text.strip():
            messagebox.showinfo(
                "Asistente IA",
                "Pon el cursor en un párrafo con texto o selecciona un fragmento.",
                parent=self.win,
            )
            return None
        first_block = doc.findBlock(start_pos)
        last_block = doc.findBlock(end_pos)
        block_range = range(first_block.blockNumber(), last_block.blockNumber() + 1)
        block_texts = tuple(doc.findBlockByNumber(n).text() for n in block_range)
        sources = []
        for n in block_range:
            orig = self.assistant_original(doc.findBlockByNumber(n))
            if orig:
                sources.append(orig)
        return {
            "doc": doc,
            "section": self.current,
            "start": start_pos,
            "end": end_pos,
            "raw": raw,
            "text": text,
            "block_start": first_block.blockNumber(),
            "block_texts": block_texts,
            "before": self._assistant_neighbors(first_block, -1),
            "after": self._assistant_neighbors(last_block, 1),
            "source": "\n".join(sources),
        }

    def close_assistant(self):
        """Cierra el cuadro del asistente si sigue abierto."""
        win = getattr(self, "assistant_window", None)
        if win is not None and shiboken6.isValid(win):
            win.done(0)
        self.assistant_window = None

    def ask_instruction(self):
        """«Otra instrucción…»: lo que debe hacer la IA, con las últimas usadas a mano; None si se cancela."""
        recent = [str(x) for x in self.app.settings.get("assistant_instructions") or () if str(x).strip()]
        text, ok = QInputDialog.getItem(self.win, "Otra instrucción",
                                        "Qué debe hacer la IA con el párrafo o la selección:", recent, 0, True)
        text = str(text).strip()
        if not ok or not text:
            return None
        self.app.settings["assistant_instructions"] = [text] + [x for x in recent if x != text][
            :RECENT_INSTRUCTIONS - 1]
        self.app.save_settings()
        return text

    def open_assistant(self, action, instruction=None):
        """Abre el cuadro Antes / Propuesta con diff y pide la propuesta en un hilo sin congelar el editor.
        action "custom" pide antes la instrucción (o usa instruction)."""
        meta = next((item for item in ASSISTANT_ACTIONS if item[0] == action), None)
        if meta is None:
            return None
        action_label = meta[1].rstrip("…")
        target = self._assistant_target()
        if target is None:
            return None
        if action == "retranslate" and not target["source"]:
            messagebox.showinfo("Asistente IA", f"{NO_ORIGINAL_TIP}.", parent=self.win)
            return None
        config = self.assistant_config()
        if config is None:
            return None
        if action == "custom":
            instruction = str(instruction or "").strip() or self.ask_instruction()
            if not instruction:
                return None
        engine_name, api_key, model, base, src, dst = config
        glossary = self.assistant_glossary()
        notes = str(getattr(self.app, "tr_notes", "") or "").strip()

        self.close_assistant()
        win = Dialog(self.win)
        shown = instruction if len(instruction or "") <= 60 else instruction[:59] + "…"
        win.setWindowTitle(f"Asistente IA · {shown if action == 'custom' else action_label}")
        win.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        win.resize(*theme.DIALOG["m"])

        column = QVBoxLayout(win)
        column.setSpacing(theme.SPACE["gap"])
        status = StatusLabel("Pidiendo propuesta…", objectName="muted")
        progress = QProgressBar()
        progress.setTextVisible(False)
        progress.setRange(0, 0)
        column.addWidget(status)
        column.addWidget(progress)

        if action == "retranslate" and target["source"]:
            column.addWidget(_label("Original", "section"))
            src_box = QPlainTextEdit()
            src_box.setReadOnly(True)
            src_box.setPlainText(target["source"])
            src_box.setMaximumHeight(64)
            column.addWidget(src_box)

        split = QSplitter(Qt.Orientation.Horizontal)
        left_pane, right_pane = QWidget(), QWidget()
        left_col, right_col = QVBoxLayout(left_pane), QVBoxLayout(right_pane)
        left_col.setContentsMargins(0, 0, 0, 0)
        right_col.setContentsMargins(0, 0, 0, 0)
        left_col.setSpacing(theme.SPACE["tight"])
        right_col.setSpacing(theme.SPACE["tight"])

        before_view = QPlainTextEdit()
        before_view.setReadOnly(True)
        before_view.setPlainText(target["text"])
        left_col.addWidget(_label("Antes", "section"))
        left_col.addWidget(before_view, 1)

        proposal_edit = QPlainTextEdit()
        proposal_edit.setReadOnly(True)
        proposal_edit.setPlaceholderText("Pidiendo propuesta…")
        right_col.addWidget(_label("Propuesta (puedes retocarla antes de aceptar)", "section"))
        right_col.addWidget(proposal_edit, 1)

        split.addWidget(left_pane)
        split.addWidget(right_pane)
        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 1)
        column.addWidget(split, 3)

        column.addWidget(_label("Diferencias", "section"))
        diff_view = QTextBrowser()
        diff_view.setReadOnly(True)
        diff_view.setMinimumHeight(90)
        diff_view.setHtml(_diff_document(target["text"], target["text"], self.app.dark))
        column.addWidget(diff_view, 2)

        state = {"req": 0, "busy": False, "timer": None, "queue": queue.Queue(), "error": ""}

        def update_diff():
            if not shiboken6.isValid(diff_view) or not shiboken6.isValid(proposal_edit):
                return
            proposed = typed()
            if state["busy"] or (not proposed and state["error"]):
                diff_view.setHtml(_diff_document(target["text"], target["text"], self.app.dark))
                return
            diff_view.setHtml(_diff_document(target["text"], proposed, self.app.dark))
            if not state["busy"] and not state["error"]:
                accept_btn.setEnabled(bool(proposed.strip()))

        def typed():
            """La propuesta tal cual: toPlainText cambiaba los espacios duros por normales."""
            return proposal_edit.document().toRawText().replace("\u2029", "\n").replace("\u2028", "\n")

        # al retocarla, el diff cuando se para de escribir: no en cada tecla
        proposal_edit.textChanged.connect(lambda: self.later("assistant_diff", 250, update_diff))

        def stop_timer():
            if state["timer"] is not None:
                qtk.cancel(state["timer"])
                state["timer"] = None

        def poll():
            state["timer"] = None
            if self.closed or not shiboken6.isValid(win):
                return
            while True:
                try:
                    req_id, kind, payload = state["queue"].get_nowait()
                except queue.Empty:
                    break
                if req_id != state["req"]:
                    continue
                state["busy"] = False
                win.unsetCursor()
                progress.hide()
                retry_btn.setEnabled(True)
                if kind == "ok":
                    state["error"] = ""
                    proposal_edit.setReadOnly(False)
                    payload = _keep_edges(target["text"], payload)
                    proposal_edit.setPlainText(payload)
                    _set_status_style(status, "muted")
                    status.setText(f"Propuesta de {engine_name} lista. Puedes retocarla antes de aceptar.")
                    accept_btn.setEnabled(bool(payload.strip()))
                    update_diff()
                    self.tell(f"IA ({action_label}): propuesta lista")
                else:
                    state["error"] = payload
                    proposal_edit.setReadOnly(True)
                    accept_btn.setEnabled(False)
                    _set_status_style(status, "warn")
                    status.setText(payload)
                    diff_view.setHtml(
                        f'<div style="color:{theme.colors(self.app.dark)["warn"]};">'
                        f'{html.escape(payload)}</div>'
                    )
                    self.tell(payload)
            if state["busy"]:
                state["timer"] = qtk.after(POLL_MS, poll)

        def request():
            stop_timer()
            state["req"] += 1
            req_id = state["req"]
            state["busy"] = True
            state["error"] = ""
            accept_btn.setEnabled(False)
            retry_btn.setEnabled(False)
            proposal_edit.setReadOnly(True)
            proposal_edit.clear()
            _set_status_style(status, "muted")
            status.setText("Pidiendo propuesta…")
            progress.show()
            win.setCursor(Qt.CursorShape.WaitCursor)
            self.tell("Pidiendo propuesta…")

            def worker(rid):
                try:
                    proposed = translate.assist(
                        engine_name,
                        action,
                        target["text"],
                        src=src,
                        dst=dst,
                        api_key=api_key,
                        model=model,
                        base=base,
                        before=target["before"],
                        after=target["after"],
                        source=target["source"] if action in ("retranslate", "custom") else "",
                        glossary=glossary,
                        notes=notes,
                        instruction=instruction or "",
                    )
                    state["queue"].put((rid, "ok", proposed))
                except translate.TranslateError as e:
                    state["queue"].put((rid, "error", str(e)))
                except Exception as e:
                    sidefiles.log_error(traceback.format_exc())
                    state["queue"].put((rid, "error", f"Fallo inesperado del asistente IA: {e or type(e).__name__}"))

            threading.Thread(target=worker, args=(req_id,), daemon=True).start()
            state["timer"] = qtk.after(POLL_MS, poll)

        def paragraph_unchanged():
            if (self.closed or not shiboken6.isValid(self.sheet)
                    or self.sheet.document() is not target["doc"] or self.current != target["section"]):
                return False
            doc = target["doc"]
            if target["end"] > doc.characterCount() - 1:
                return False
            for offset, expected in enumerate(target["block_texts"]):
                blk = doc.findBlockByNumber(target["block_start"] + offset)
                if not blk.isValid() or blk.text() != expected:
                    return False
            check = QTextCursor(doc)
            check.setPosition(target["start"])
            check.setPosition(target["end"], QTextCursor.MoveMode.KeepAnchor)
            return check.selectedText() == target["raw"]

        def accept():
            if state["busy"]:
                return
            proposed = typed()
            if not proposed.strip():
                return
            # con la hoja web, lo escrito en ella pasa antes a la de Qt: si no, se comprobaba la vieja y la recarga
            # de la web pisaba lo recién escrito
            self.on_sheet(lambda: apply(proposed))

        def apply(proposed):
            if not shiboken6.isValid(win):
                return
            if not paragraph_unchanged():
                messagebox.showwarning(
                    "Asistente IA",
                    "El párrafo cambió mientras se preparaba la propuesta. No se aplicó ningún cambio.",
                    parent=win,
                )
                return
            old, doc, at = target["text"], target["doc"], target["start"]
            if proposed == old:  # sin paso vacío en Ctrl+Z ni «cambio aplicado»
                self.tell(f"IA ({action_label}): sin cambios que aplicar")
                cancel()
                return
            # Solo los trozos que cambian, del último al primero: lo igual conserva su cursiva, negrita o enlace
            real = _with_breaks(target["raw"], proposed)
            cur = QTextCursor(doc)
            cur.beginEditBlock()
            for tag, i1, i2, j1, j2 in reversed(_changes(old, proposed)):
                if tag != "equal":
                    piece = QTextCursor(doc)
                    piece.setPosition(at + qtk.u16(old, i1))
                    piece.setPosition(at + qtk.u16(old, i2), QTextCursor.MoveMode.KeepAnchor)
                    piece.insertText(real[j1:j2])
            cur.endEditBlock()
            cur.setPosition(at)
            cur.setPosition(at + qtk.u16(proposed, len(proposed)), QTextCursor.MoveMode.KeepAnchor)
            self.sheet.setTextCursor(cur)
            self.mark_changed()
            self.update_status()
            self.refresh_marks()
            self.sync_undo()
            self.tell(f"IA ({action_label}): cambio aplicado · Ctrl+Z para deshacer")
            cancel()
            self.back_to_page()

        def cancel():
            state["req"] += 1
            state["busy"] = False
            stop_timer()
            if shiboken6.isValid(win):
                win.done(0)

        def on_finished(_):
            state["req"] += 1
            state["busy"] = False
            stop_timer()
            if getattr(self, "assistant_window", None) is win:
                self.assistant_window = None

        retry_btn = _button("Reintentar", request)
        accept_btn = _button("Aceptar", accept, "primary")
        accept_btn.setEnabled(False)
        cancel_btn = _button("Cancelar", cancel)
        column.addLayout(_row(retry_btn, 1, accept_btn, cancel_btn))

        win.on_reject = cancel
        win.finished.connect(on_finished)
        win.before_view = before_view
        win.proposal_edit = proposal_edit
        win.diff_view = diff_view
        win.status_label = status
        win.accept_btn = accept_btn
        win.retry_btn = retry_btn
        win.cancel_btn = cancel_btn
        win.state = state
        win.recolor = update_diff
        win.parts = {
            "before": before_view,
            "proposal": proposal_edit,
            "diff": diff_view,
            "status": status,
            "accept": accept_btn,
            "retry": retry_btn,
            "cancel": cancel_btn,
            "state": state,
        }
        self.assistant_window = win
        win.show()
        request()
        return win
