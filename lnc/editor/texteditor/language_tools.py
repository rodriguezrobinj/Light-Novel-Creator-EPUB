"""Ortografía, sugerencias y lectura en voz alta."""

import json
import queue
import xml.etree.ElementTree as ET
import zipfile

import shiboken6
from PySide6.QtGui import QAction, QTextCursor

from lnc.motor import convert, faithful
from lnc.qt import qtk
from lnc.qt import theme
from lnc.qt.qtk import messagebox
from lnc.editor.speech import RATES, Speaker
from lnc.editor.editor.document import _matches

from .settings import SUGGEST_AHEAD


GRAMMAR_KINDS = frozenset({"grammar", "grammar-style"})  # avisos de LanguageTool (grammar.KINDS)


class LanguageToolsMixin:
    """Revisa la ortografía y lee el texto en voz alta."""

    def next_misspelling(self):
        """Revisar → Ortografía → «Falta siguiente» (Alt+F7, como Word): elige la siguiente palabra subrayada desde el
        cursor (al final del capítulo vuelve al principio) y abre sus sugerencias."""
        if self.web_on:  # las faltas se buscan en la hoja: lo escrito en la web, primero a ella
            self.flush_web(lambda: (self.web_done(), self.next_misspelling()))
            return
        words = {w.lower() for w in self.unknown - self.ignored_words}
        sheet = self.sheet
        cursor = sheet.textCursor()
        here, doc = cursor.block(), sheet.document()
        offset = cursor.selectionEnd() - here.position()
        block, wrapped = here, False
        while block.isValid():
            text = block.text()
            for m in _matches(text, words):
                at = qtk.u16(text, m.start())
                if block == here and not wrapped and at < offset:
                    continue
                if block == here and wrapped and at >= offset:
                    break
                found = QTextCursor(block)
                found.setPosition(block.position() + qtk.u16(text, m.end()))
                found.setPosition(block.position() + at, QTextCursor.MoveMode.KeepAnchor)
                sheet.setTextCursor(found)
                sheet.ensureCursorVisible()
                middle = QTextCursor(block)
                middle.setPosition(block.position() + at + 1)
                self.context_menu(sheet.cursorRect(middle).center())
                return
            if block == here and wrapped:
                break
            block = block.next()
            if not block.isValid() and not wrapped:
                block, wrapped = doc.firstBlock(), True
        self.tell("Sin faltas de ortografía en este capítulo")

    def check_chapter_grammar(self):
        """Revisar → Gramática → «Revisar este capítulo»: LanguageTool revisa el capítulo abierto (lo que no se había
        revisado) y F8 pasa por sus avisos con la barra de siempre."""
        start, end = self.current or (-1, -1)
        if start < 0:
            self.tell("La gramática se revisa en los capítulos, no en «Contenido»")
            return
        changed = bool(self.sheet.changed_blocks())

        def done():
            if self.closed or not shiboken6.isValid(self.win):
                return
            self.load_issues()
            self.refresh_marks()
            count = sum(i.kind in GRAMMAR_KINDS for k, found in self.issues.items() if start <= k < end for i in found)
            later = " · los párrafos que cambiaste se revisan al aceptar" if changed else ""
            if count:
                self.tell(f"Gramática: {convert.counted(count, 'aviso')} en este capítulo{later}")
                self.next_grammar()
            else:
                self.tell(f"Gramática: sin avisos en este capítulo{later}")

        self.tell("Revisando la gramática del capítulo…")
        self.app.check_grammar(self.win, done, (start, end))

    def next_grammar(self):
        """F8 solo por los avisos de gramática hasta cerrar su barra, como «Diálogos sospechosos»."""
        self.issue_kinds = GRAMMAR_KINDS
        self.next_issue()

    def set_speech_rate(self, name):
        """Velocidad de «Leer» (speech.RATES), recordada; leyendo, vale desde el párrafo siguiente."""
        self.app.settings["speech_rate"] = name
        self.app.save_settings()
        if self.speaker is not None:
            self.speaker.rate = RATES.get(name, 0)
        self.tell(f"Velocidad de lectura: {name.lower()}")

    def set_speech_voice(self, name):
        """Recuerda la voz y la aplica al empezar el siguiente párrafo."""
        self.app.settings["speech_voice"] = name
        self.app.save_settings()
        if self.speaker is not None:
            self.speaker.voice = name

    def reading_language(self):
        """Idioma del libro para elegir la voz: el de la ventana (Traducir lo pone) o, si sigue en «es» sin haberse
        traducido, el dc:language del EPUB de entrada (la ventana no lo lee al abrirlo)."""
        from lnc.ventana.translation import storage

        language = self.app.lang_var.get().strip() or "es"
        origin = self.app.book.origin
        pdf = getattr(self.app, "pdf", None)
        translated = bool(pdf) and storage.path(pdf).exists()  # traducido al español: no leerlo con voz inglesa
        if origin and language == "es" and not translated:
            try:
                with zipfile.ZipFile(origin) as archive:
                    _, opf, _, _, _ = faithful.package(archive)
                return opf.findtext(f".//{faithful.DC}language", "").strip() or language
            except (ET.ParseError, KeyError, StopIteration, ValueError, *faithful.ZIP_ERRORS):
                pass  # sin metadatos legibles, vale el idioma de la ventana
        return language

    # Ortografía en vivo
    def send_words(self, text="", words=None):
        """Manda al proceso de ortografía las palabras de text (o words, ya elegidas) que aún no revisó."""
        if words is None:
            skip = convert.spell_skip(self.app.words)
            words = {w for w in convert.spell_words(text) if convert.spell_candidate(w, skip)}
        new = words - self.checked
        if new and self.spell:
            self.checked |= new
            try:
                self.spell[0].put(("check", sorted(new)))
            except (OSError, ValueError):
                self.spell = None

    def check_new_words(self):
        if self.spell and shiboken6.isValid(self.sheet):
            self.send_words(self.sheet.document().toPlainText())

    def poll_spelling(self):
        """Respuestas del proceso de ortografía: palabras que no están (se subrayan y se piden sus
        sugerencias, primero las del capítulo de ahora) y sugerencias. Si el proceso muere, se deja estar."""
        if not self.spell or not shiboken6.isValid(self.sheet):
            return
        requests, replies, proc = self.spell
        new = set()
        while True:
            try:
                reply = replies.get_nowait()
            except queue.Empty:
                break
            except (OSError, ValueError, EOFError):
                self.spell = None
                return
            if reply[0] == "unknown":
                new |= set(reply[1]) - self.unknown
            elif reply[0] == "suggestions":
                self.suggestions[reply[1]] = reply[2]
                self.show_late_suggestions(reply[1])
        if new:
            self.unknown |= new
            self.request_suggestions()
            self.update_unknown(new)
        if proc.is_alive():
            self.later("spell_poll", 300, self.poll_spelling)
        else:
            self.spell = None

    def request_suggestions(self, first=None):
        """Pide las sugerencias de las palabras subrayadas del capítulo de ahora (las de todo el libro serían
        cientos, ~1 s cada una); first, la del clic derecho, antes que ninguna."""
        if not self.spell or not shiboken6.isValid(self.sheet):
            return
        pending = self.unknown - self.ignored_words - set(self.suggestions)
        # En orden de lectura y pocas: con un libro sin traducir son miles, y una expresión regular por palabra
        # congelaba la ventana 10 s (Eminence 7). Las demás se piden con el clic derecho («first»)
        here = convert.spell_words(self.sheet.document().toPlainText())
        ahead = list(dict.fromkeys(w for w in here if w in pending))[:SUGGEST_AHEAD]
        try:
            if first:
                self.suggestions.setdefault(first, None)
                self.spell[0].put(("first", first))
            for word in ahead:
                self.suggestions[word] = None  # None: pedida, aún sin respuesta
                self.spell[0].put(("suggest", word))
        except (OSError, ValueError):
            self.spell = None

    def show_late_suggestions(self, word):
        """Si el menú del clic derecho espera las sugerencias de word, las pone en él sin cerrarlo."""
        menu, wait = getattr(self, "context", None), getattr(self, "context_wait", None)
        if (not wait or getattr(self, "context_word", None) != word or not shiboken6.isValid(menu)
                or not menu.isVisible()):
            return
        for suggestion in self.suggestions[word] or ():
            action = QAction(suggestion, menu)
            action.triggered.connect(lambda _=False, s=suggestion: self.web.call("replaceWord", s)
                                     if self.context_cursor is None else self.replace_word(self.context_cursor, s))
            font = action.font()
            font.setBold(True)
            action.setFont(font)
            menu.insertAction(wait, action)
        if self.suggestions[word]:
            menu.removeAction(wait)
        else:
            wait.setText("Sin sugerencias")
        self.context_wait = None

    def update_unknown(self, changed=None):
        """Subraya en todas las hojas visitadas las palabras que no están, menos las ignoradas; changed: las
        que cambiaron (solo se repintan sus párrafos)."""
        shown = self.unknown - self.ignored_words
        self.sheet.unknown = shown  # las hojas que se carguen después
        for page in self.pages.values():
            page["look"].set_unknown(shown, changed)
        if getattr(self, "web_on", False):
            self.web.call("setSpell", json.dumps(sorted(w.lower() for w in shown)))

    def ignore_word(self, word):
        self.ignored_words.add(word)
        self.update_unknown({word})

    def add_word(self, word):
        """Al diccionario de la serie (el de «Ortografía…»): no se vuelve a marcar en ningún tomo."""
        if word not in self.app.words:
            self.app.words.append(word)
        self.ignore_word(word)
        self.tell(f"«{word}» añadida al diccionario de la serie")

    def context_menu(self, pos):
        """Clic derecho en la hoja, en español: sugerencias de la falta o el aviso subrayado ahí, volver al
        original y editar. Solo con el derecho: con el izquierdo el menú no dejaba poner el cursor ni elegir
        texto."""
        sheet = self.sheet
        here = sheet.cursorForPosition(pos)
        current = sheet.textCursor()
        if not (current.hasSelection() and current.selectionStart() <= here.position() <= current.selectionEnd()):
            sheet.setTextCursor(here)  # como Word: el clic fuera de la selección pone ahí el cursor
        if getattr(self, "context", None) is not None and shiboken6.isValid(self.context):
            self.context.deleteLater()  # el del clic anterior, ya cerrado: si no, quedaba uno vivo por clic
        self.context = self.mark_menu(pos)
        self.context.popup(sheet.viewport().mapToGlobal(pos))

    def replace_word(self, cursor, new):
        cursor.beginEditBlock()
        cursor.insertText(new, cursor.charFormat())
        cursor.endEditBlock()

    # Leer en voz alta
    def toggle_reading(self):
        if self.reading is not None:
            self.stop_reading()
            return
        if self.speaker is None:
            self.speaker = Speaker()
            self.speaker.rate = RATES.get(self.app.settings.get("speech_rate"), 0)
            self.speaker.done.connect(self.read_next)
            self.speaker.failed.connect(self.reading_failed)
        self.speaker.voice = self.app.settings.get("speech_voice") or ""
        self.speaker.language = self.reading_language()
        if self.web_on:
            self.web_read(-1)
        else:
            self.read_block(self.sheet.textCursor().block())

    def read_next(self):
        """Acabó un párrafo: el siguiente, en la hoja o en la hoja web (donde self.reading es su número)."""
        if isinstance(self.reading, int):
            self.web_read(self.reading + 1)
        elif self.reading is not None:
            self.read_block(self.reading.next())

    def web_read(self, i):
        """Lee el párrafo i de la hoja web (-1: el del cursor), o el siguiente con texto, de fondo y con el cursor
        al principio; al acabar el capítulo, para."""
        def got(data):
            info = json.loads(data) if data else None
            if not info or not self.web_on:
                self.stop_reading()
                return
            self.reading = info["i"]
            self.read_btn.setChecked(True)
            self.speaker.say(info["text"])
        self.web.call("readAt", i, theme.mark_colors(self.app.dark)["reading"], done=got)

    def read_block(self, block):
        """Lee el párrafo block (o el siguiente con texto) con el cursor al principio y su fondo marcado; al acabar
        el capítulo, para."""
        while block.isValid() and not block.text().replace("\ufffc", "").strip():  # ilustraciones, separadores
            block = block.next()
        if not block.isValid():
            self.stop_reading()
            return
        self.reading = block
        self.sheet.setTextCursor(QTextCursor(block))
        self.sheet.ensureCursorVisible()
        self.read_btn.setChecked(True)
        self.refresh_marks()
        self.speaker.say(block.text().replace("\ufffc", " "))

    def stop_reading(self):
        self.reading = None
        if self.speaker:
            self.speaker.stop()
        if self.web_on:
            self.web.call("stopReading")
        if shiboken6.isValid(self.read_btn):
            self.read_btn.setChecked(False)
            self.refresh_marks()

    def reading_failed(self, message):
        self.stop_reading()
        messagebox.showinfo("Leer en voz alta", message, parent=self.win)
