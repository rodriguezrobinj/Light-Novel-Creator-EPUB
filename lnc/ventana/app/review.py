"""Lee, migra y aplica las revisiones guardadas junto al libro."""

import contextlib
import dataclasses
import glob
import hashlib
import json
import os
import shutil
from datetime import datetime
from lnc.editor.texteditor import WORK_KEYS
from lnc.motor import convert
from lnc.qt import qtk
from lnc.qt.qtk import messagebox
from lnc.util import sidefiles
from lnc.util.sidefiles import images as _images
from lnc.ventana import versions
from lnc.ventana.rows import ON
from pathlib import Path
from .constants import BLOCK_TOOLS, FONT_CHOICES, INHERITED, KIND_TAG, MORE_FIELDS
from .paths import _font_file, _stored_image


def _swap_image(book, k, data):
    """Cambia la imagen del bloque k en una lista nueva: la de antes queda intacta para deshacer."""
    book.blocks = book.blocks[:k] + [dataclasses.replace(book.blocks[k], image=data)] + book.blocks[k + 1:]


# La revisión (tipos, títulos editados, datos del libro y opciones) se guarda junto al PDF en un
# .json: al volver a abrir el mismo PDF se recupera, aunque se haya cerrado la ventana sin generar.
def _review_path(pdf):
    return sidefiles.path(pdf, ".lnepub.json")


def _grammar_path(pdf):
    return sidefiles.path(pdf, ".lnepub.gramatica.json")


def _fingerprint(pdf):
    """Tamaño, fecha y resumen del final del PDF (su índice y su /ID): si cambian el tamaño o el resumen, la
    revisión guardada es de otro PDF y no se usa. La fecha no cuenta: OneDrive la cambia al sincronizar."""
    with open(pdf, "rb") as f:
        size = os.fstat(f.fileno()).st_size
        f.seek(max(0, size - 65536))
        return [size, os.fstat(f.fileno()).st_mtime_ns, hashlib.sha1(f.read()).hexdigest()]


def _same_pdf(saved, pdf):
    """saved (el "pdf" de una revisión) es de este PDF. Las revisiones de antes no traen resumen: basta el tamaño."""
    now = _fingerprint(pdf)
    return saved[0] == now[0] and list(saved[2:]) in ([], now[2:])


def _read_review(pdf, blocks=None):
    """Revisión guardada de este PDF, o None si no hay o si el PDF cambió desde entonces. Sin blocks
    (el panel de serie, que no analiza) solo se compara el PDF (_same_pdf: sin la fecha, que OneDrive cambia y
    apartaba la revisión aunque el PDF fuera el mismo)."""
    try:
        state = json.loads(_review_path(pdf).read_text(encoding="utf-8"))
        if (_same_pdf(state["pdf"], pdf) and blocks in (None, state["blocks"])
                and isinstance(state["rows"], dict)):
            return state
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        pass
    return None


def _migrate_review(state, book):
    """Revisión hecha con el análisis de antes de convert._credit_pages_as_images (la página del grupo como texto),
    trasladada a los bloques de ahora: sus cambios se repiten sobre el libro de antes y cada índice se cuenta con
    la página ya en una ilustración. None si no es de ese análisis o si algún cambio tocaba la página del grupo."""
    raw, candidates, spans_before = convert.uncredited(book)
    raw = [dataclasses.replace(b) for b in raw]  # copias: repetir los cambios no toca el libro
    regions = [raw[s:s + n] for s, n in spans_before]
    if not regions or state.get("blocks") != len(raw):
        return None
    work = dataclasses.replace(book, blocks=raw, candidates=candidates, credit_pages=[])

    def spans():  # dónde está ahora cada página del grupo: (inicio, bloques)
        found = []
        for region in regions:
            at = next((i for i, b in enumerate(work.blocks) if b is region[0]), None)
            if at is None or any(work.blocks[at + j] is not b for j, b in enumerate(region)):
                raise LookupError
            found.append((at, len(region)))
        return found

    def new(i, where):  # índice de antes -> de ahora; dentro de una página del grupo no hay
        if any(s < i < s + n for s, n in where):
            raise LookupError
        return i - sum(n - 1 for s, n in where if s + n <= i)

    edits = []
    try:
        for edit in state.get("edits", []):
            where = spans()
            if edit[0] == "image":
                edits.append(["image", new(int(edit[1]), where), edit[2]])
            elif edit[0] in ("head", "title"):
                edits.append([edit[0], new(int(edit[1]), where), *edit[2:5]])
            elif edit[0] == "move":
                start, end, dest = int(edit[1]), int(edit[2]), int(edit[3])
                if any(start < s + n and end > s for s, n in where):
                    raise LookupError
                edits.append(["move", new(start, where), new(end, where), new(dest, where)])
                convert.move_section(work, start, end, dest)
            else:
                start, end = int(edit[0]), int(edit[1])
                if any(start < s + n and end > s for s, n in where):
                    raise LookupError
                edits.append([new(start, where), new(end, where), *edit[2:4]])
                convert.edit_section(work, start, end, str(edit[2]), _images(), exact=len(edit) > 3)
        where = spans()
        rows = {}
        for item, row in state["rows"].items():
            k = int(item)
            if not any(s <= k < s + n for s, n in where):  # las filas de la página del grupo ya no existen
                rows[str(new(k, where))] = row
        at = state.get("editor_at")
        at = new(at, where) if isinstance(at, int) and not any(s <= at < s + n for s, n in where) else None
    except (LookupError, ValueError, TypeError, IndexError):
        return None
    return {**state, "blocks": len(book.blocks), "edits": edits, "rows": rows, "editor_at": at}


def _migrate_dropped(state, book):
    """Revisión hecha cuando los títulos de solo ilustraciones (Witch 1: «Insert», «Title Page») aún eran
    capítulos, trasladada: cada índice se cuenta sin ellos y sus filas se van. None si no es de ese análisis o si
    algún cambio de texto los tocaba."""
    marks = [i for i, _ in book.dropped_titles]  # dónde estaban, en el análisis de antes
    if not marks or state.get("blocks") != len(book.blocks) + len(marks):
        return None

    def new(i):
        if i in marks:
            raise LookupError
        return i - sum(1 for m in marks if m < i)

    try:
        edits = []
        for edit in state.get("edits", []):
            if edit[0] == "image":
                edits.append(["image", new(int(edit[1])), edit[2]])
            elif edit[0] in ("head", "title"):
                edits.append([edit[0], new(int(edit[1])), *edit[2:5]])
            elif edit[0] == "move" or int(edit[0]) <= max(marks):
                raise LookupError  # mover, o reescribir antes de ellos (cambia dónde quedan): ya no se puede contar
            else:
                edits.append([new(int(edit[0])), new(int(edit[1])), *edit[2:4]])
        rows = {str(new(int(item))): row for item, row in state["rows"].items() if int(item) not in marks}
        at = state.get("editor_at")
        at = new(at) if isinstance(at, int) and at not in marks else None
    except (LookupError, ValueError, TypeError, IndexError, KeyError):
        return None
    return {**state, "blocks": len(book.blocks), "edits": edits, "rows": rows, "editor_at": at}


def _review_for(pdf, book):
    """La revisión guardada de pdf para este análisis: la suya o, si se hizo con la página del grupo como texto o
    con los títulos de solo ilustraciones, trasladada (_migrate_review, _migrate_dropped). None si no hay o es de
    otro análisis."""
    state = _read_review(pdf, len(book.blocks))
    if book.origin and state and not state.get("faithful"):  # de cuando un EPUB se leía como PDF: no casa
        return None
    if state or not (book.credit_pages or book.dropped_titles):
        return state
    old = _read_review(pdf)
    if not old:
        return None
    return (_migrate_review(old, book) if book.credit_pages else None) or _migrate_dropped(old, book)


def _fit_review(pdf, book):
    """Si la revisión de antes tocaba la página del grupo (Eminence 7 editó la suya) y no se puede trasladar, el
    libro vuelve a llevar esas páginas como texto: así la revisión coincide entera y no se pierde nada."""
    if not book.credit_pages or _review_for(pdf, book):
        return
    old = _read_review(pdf)
    blocks, candidates, _ = convert.uncredited(book)
    if old and old.get("blocks") == len(blocks):
        book.blocks, book.candidates, book.credit_pages = blocks, candidates, []


def _set_aside(pdf):
    """Revisión guardada que ya no vale (otro análisis u otro PDF), apartada en .bak antes de que la ventana
    escriba la nueva encima. Devuelve la copia, o None si no había revisión."""
    review = _review_path(pdf)
    backup = sidefiles.backup(review)
    try:
        os.replace(review, backup)
    except FileNotFoundError:
        return None  # no había revisión
    except OSError:  # OneDrive o el antivirus la tienen abierta: al menos una copia antes de que se escriba encima
        try:
            shutil.copy2(review, backup)
        except OSError:
            return None
    return backup


def _valid_snippets(raw):
    """Valida una lista de fragmentos [{"name": str, "lines": [str]}]; None si el valor no es una lista."""
    if not isinstance(raw, list):
        return None
    return [
        {"name": item["name"].strip(),
         "lines": [line for line in item["lines"] if isinstance(line, str) and line.strip()]}
        for item in raw
        if isinstance(item, dict) and isinstance(item.get("name"), str) and item["name"].strip()
        and isinstance(item.get("lines"), list)
        and any(isinstance(line, str) and line.strip() for line in item["lines"])
    ]


def _inherited(pdf, series):
    """Datos de la serie (INHERITED) de otros tomos de la misma serie en la misma carpeta: cada uno, del más reciente
    que lo tiene (Making Magic: la revisión del EPUB original, sin glosario y más reciente que la del traducido, dejaba
    el tomo 2 sin glosario). Para snippets gana la revisión válida más reciente aunque esté vacía (borrado explícito),
    validando antes de elegir. Sin ninguno ahí, lo guardado al revisar otro tomo (_remember_series). {} si no hay."""
    found = []
    for path in Path(pdf).parent.glob("*.lnepub.json") if series else ():
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
            if path != _review_path(pdf) and str(state.get("series", "")).strip().lower() == series.strip().lower():
                found.append((path.stat().st_mtime, path.name, state))
        except (OSError, ValueError, AttributeError):
            continue
    if not found:  # tomo en otra carpeta
        state = _series_store().get(series.strip().lower(), {}) if series else {}
        out = {name: state[name] for name in INHERITED if name in state}
        if "snippets" in out:
            raw = out["snippets"]
            valid = _valid_snippets(raw)
            if valid is not None and (valid or raw == []):
                out["snippets"] = valid
            else:
                out.pop("snippets", None)
        return out
    found.sort(key=lambda f: f[:2], reverse=True)
    out = {}
    for name in INHERITED:
        if name == "snippets":
            for _, _, state in found:
                if "snippets" not in state:
                    continue
                raw = state["snippets"]
                valid = _valid_snippets(raw)
                # Gana el más reciente si tiene entradas válidas o si el usuario lo vació explícitamente ([])
                if valid is not None and (valid or raw == []):
                    out["snippets"] = valid
                    break
            continue
        have = [state[name] for _, _, state in found if name in state]
        if have:
            out[name] = next((v for v in have if v not in ("", [], {})), have[0])
    return out


def _series_path():
    return sidefiles.SETTINGS.with_suffix(".series.json")  # junto a las preferencias: vale para cualquier carpeta


def _series_store():
    try:
        store = json.loads(_series_path().read_text(encoding="utf-8"))
        return store if isinstance(store, dict) else {}
    except (OSError, ValueError):
        return {}


def _remember_series(state):
    """Guarda lo que comparten los tomos (INHERITED) con el nombre de la serie, para heredarlo aunque
    el siguiente tomo esté en otra carpeta."""
    series = str(state.get("series", "")).strip().lower()
    if not series:
        return
    store = _series_store()
    store[series] = {name: state[name] for name in INHERITED if name in state}
    try:
        _series_path().parent.mkdir(parents=True, exist_ok=True)
        sidefiles.write_json(_series_path(), store)
    except OSError:
        pass  # sin esto solo se hereda en la misma carpeta, como antes


def _replay(book, state):
    """Vuelve a aplicar al libro recién analizado los cambios de bloques de una revisión, en su orden
    (cada uno cuenta los bloques tal como los dejó el anterior): textos editados [inicio, fin, texto],
    secciones movidas ["move", inicio, fin, destino], ilustraciones cambiadas ["image", bloque, archivo] y
    cabeceras de capítulo editadas ["head", bloque, archivo, antes, después] y títulos con formato ["title",
    bloque, línea sin «# »]. Devuelve los aplicados."""
    done = []
    for edit in state.get("edits", []):
        try:
            if edit[0] == "image":
                k, path = int(edit[1]), str(edit[2])
                if not (0 <= k < len(book.blocks) and book.blocks[k].kind in ("image", "heading")):  # o un título dibujado
                    break
                try:
                    if _stored_image(path):  # otra ruta (de red, de una revisión ajena) no se abre
                        _swap_image(book, k, convert.load_cover(path))
                except ValueError:
                    pass  # la imagen ya no está: se queda la del PDF, y el cambio se recuerda por si vuelve
                done.append(["image", k, path])
                continue
            if edit[0] == "title":
                k, text = int(edit[1]), str(edit[2])
                if not (0 <= k < len(book.blocks) and book.blocks[k].kind == "heading"):
                    break
                convert.set_title_html(book, k, text)
                done.append(["title", k, text])
                continue
            if edit[0] == "head":
                k, shell = int(edit[1]), [str(part) for part in edit[2:5]]
                if not 0 <= k < len(book.blocks) or len(shell) != 3:
                    break
                convert.set_shell(book, k, shell)
                done.append(["head", k, *shell])
                continue
            if edit[0] == "move":
                start, end, dest = int(edit[1]), int(edit[2]), int(edit[3])
                if not (0 <= start < end <= len(book.blocks) and 0 <= dest <= len(book.blocks)) or start <= dest < end:
                    break
                convert.move_section(book, start, end, dest)
                done.append(["move", start, end, dest])
                continue
            start, end, text = int(edit[0]), int(edit[1]), str(edit[2])
            if not 0 <= start <= end <= len(book.blocks):  # 0: página propia o arreglo al principio del libro
                break
        except (TypeError, ValueError, IndexError):
            break  # el .json se puede editar a mano
        exact = len(edit) > 3  # de ahora: «<center>» escrito; una vieja reconoce el centrado sin él
        convert.edit_section(book, start, end, text, _images(), exact=exact)
        done.append([start, end, text, *edit[3:4]])
    return done


AUTOSAVE_MS = 2000  # la revisión se guarda sola este tiempo después del último cambio


class ReviewMixin:
    """Guarda la revisión, deshace cambios y restaura versiones."""

    def remember(self, change):
        """Apunta un cambio para Ctrl+Z y guarda la revisión poco después (autosave)."""
        self.history.append(change)
        self.autosave()

    def autosave(self):
        """Guarda la revisión 2 s después del último cambio: una ventana cerrada de golpe (corte de luz, el
        Administrador de tareas) ya no pierde lo revisado, y varios cambios seguidos son una sola escritura."""
        if self.autosave_timer:
            qtk.cancel(self.autosave_timer)
        self.autosave_timer = qtk.after(AUTOSAVE_MS, self.autosaved)

    def autosaved(self):
        self.autosave_timer = None
        if not self.closed:
            self.save_review()

    def update_reviewed(self):
        """Cabecera de la columna ✓: capítulos revisados de los que hay («✓ 12/30»). De paso, las flechas de
        pertenencia de la columna Tipo y los avisos del índice impreso: tras cualquier cambio de tipo se pasa por aquí."""
        self.link_rows()
        if self.book and self.book.toc:
            self.update_quality()
        chapters = [i for i in self.tree.get_children() if self.tree.set(i, "inc") == ON]
        done = sum(bool(self.tree.set(i, "ok")) for i in chapters)
        column = self.tree.columns.index("ok")
        self.tree.headerItem().setText(column, f"✓ {done}/{len(chapters)}" if chapters else "✓")
        # «✓ 0/10» solo no decía qué cuenta; el editor lo llama igual: «Revisado»
        self.tree.headerItem().setToolTip(column, f"Revisados: {done} de {convert.counted(len(chapters), 'capítulo')} "
                                                  "(tecla R o «Revisado» en el editor)")
        return done, len(chapters)

    def toggle_reviewed(self):
        """R: marca el título elegido como revisado y pasa al siguiente capítulo sin revisar; si ya lo estaba,
        lo desmarca."""
        selected = self.tree.selection()
        if not self.book or not selected or not self.is_title(selected[0]):
            return
        item = selected[0]
        mark = "" if self.tree.set(item, "ok") else "✓"
        self.tree.set(item, "ok", mark)
        self.autosave()
        done, total = self.update_reviewed()
        self.status.setText(f"Capítulos revisados: {done} de {total}")
        items = self.tree.get_children()
        following = next((i for i in items[items.index(item) + 1:]
                          if self.tree.set(i, "inc") == ON and not self.tree.set(i, "ok")), None)
        if mark and following:
            self.tree.selection_set(following)
            self.tree.see(following)

    def undo(self, _=None):
        """Ctrl+Z: deshace el último cambio: tipo o título de una fila, títulos corregidos de golpe o
        un texto editado (vuelve la copia de los bloques y de la lista de antes)."""
        if not self.history:
            return
        change = self.history.pop()
        self.autosave()
        if isinstance(change, dict):
            self.book.blocks, self.book.candidates = change["blocks"], change["candidates"]
            del self.edits[change["edits"]:]
            self.fill_tree(change["rows"])
            # Lista vacía, o la fila elegida era la de una página añadida que ya no está: nada que volver a elegir
            if change["item"] is None or not self.tree.exists(change["item"]):
                return
            change = [self.row_state(change["item"])]
        for item, kind, title in change:
            self.tree.set(item, "inc", kind)
            self.tree.item(item, tags=(KIND_TAG[kind],))
            self.tree.set(item, "title", title)
        self.update_reviewed()
        self.tree.selection_set(change[-1][0])
        self.tree.see(change[-1][0])
        self.update_preview()

    def fields(self):
        """Campos de la ventana que se guardan en la revisión."""
        return {"title": self.title_var, "author": self.author_var, "series": self.series_var,
                "volume": self.volume_var, "publisher": self.publisher_var, "translator": self.translator_var,
                "illustrator": self.illustrator_var, "proofreader": self.proofreader_var, "editor": self.editor_var,
                "original_title": self.original_title_var, "subjects": self.subjects_var, "date": self.date_var,
                "lang": self.lang_var, "style": self.style_var, "separator": self.separator_var,
                "separator_icon": self.separator_icon_var,
                "typography": self.typography_var, "shrink": self.shrink_var, "shrink_size": self.shrink_size_var,
                "credits": self.credits_var, "gray": self.gray_var, "trim": self.trim_var, "font": self.font_var,
                "font_file": self.font_file_var, "epub2": self.epub2_var, "reading": self.reading_var, "profile": self.profile_var,
                "horizontal": self.horizontal_var,
                "contents": self.contents_var,
                "autocase": self.autocase_var, "kepub": self.kepub_var,
                "hyphenate": self.hyphenate_var, "whole_words": self.whole_words_var, "pdf_size": self.pdf_size_var,
                **{name: getattr(self, f"{name}_var") for name, _ in MORE_FIELDS},
                "title_image": self.title_image_var, "synopsis": self.synopsis_var, "endnotes": self.endnotes_var,
                "note_style": self.note_style_var, "heading_font": self.heading_font_var,
                "heading_font_file": self.heading_font_file_var, "box_style": self.box_style_var, "logo": self.logo_var}

    def rows(self):
        return {item: [self.tree.set(item, "inc"), self.tree.set(item, "title"), self.tree.set(item, "ok")]
                for item in self.tree.get_children()}

    def review_state(self):
        """Lo que se guarda del trabajo en este libro: en la revisión y en cada versión."""
        state = {name: var.get() for name, var in self.fields().items()}
        state.update(blocks=self.analyzed, edits=self.edits, description=self.description, cover=self.cover_choice,
                     replacements=self.replacements, rows=self.rows(), problems=self.last_problems, words=self.words,
                     glossary=self.glossary, tr_glossary=self.tr_glossary, snippets=self.snippets,
                     ignored=self.ignored, comments=self.comments,
                     alts=self.alts, tr_notes=self.tr_notes, editor_at=self.editor_at, work=self.work,
                     editor_history=self.editor_history,
                     css_overrides=(self.text_editor.saved_css_overrides() if self.text_editor
                                    else dict(getattr(self.book, "css_overrides", None) or {})),
                     faithful=bool(getattr(self.book, "origin", "")))  # revisión del EPUB leído por su HTML
        return state

    def save_review(self):
        """Guarda la revisión del libro abierto. False si no se pudo (el motivo queda en la línea de estado)."""
        if not (self.book and self.pdf):
            return True
        state = self.review_state()
        try:
            state["pdf"] = _fingerprint(self.pdf)
            sidefiles.write_json(_review_path(self.pdf), state)
            _remember_series(state)
            self.save_thumb()  # la portada elegida, para la tarjeta de recientes
        except OSError as e:  # PDF borrado, carpeta de solo lectura, OneDrive bloqueándolo: el trabajo en curso sigue
            self.status.setText(f"No se pudo guardar la revisión: {e.strerror or e}")
            return False
        return True

    def apply_state(self, state):
        """Pone en la ventana los campos y reemplazos de una revisión guardada (o heredada)."""
        for name, var in self.fields().items():
            if name in state:
                try:
                    var.set(state[name])
                except (ValueError, TypeError):
                    pass  # valor mal escrito a mano en el .json
        if self.profile_var.get() == "Celular":  # nombre anterior unificado en «Móvil»
            self.profile_var.set("Móvil")
        if self.style_var.get() not in convert.STYLES and self.style_var.get() != convert.ORIGINAL:  # .json a mano
            self.style_var.set("Clásico")
        self.separator_var.set(convert.separator_choice(self.separator_var.get()))  # «Original del PDF» de antes
        if not _font_file(self.font_file_var.get()):  # ruta de red o que no es una fuente: ni se mira
            self.font_file_var.set("")
        font, path = self.font_var.get(), Path(self.font_file_var.get())
        if font not in FONT_CHOICES or font == "Otra…":
            if self.font_file_var.get() and path.name == font and path.is_file():
                self.show_font(font)
            else:
                self.font_var.set("Del lector")
                self.status.setText(f"No se encontró la fuente {font}: se usa la del lector.")
        self.font_last = self.font_var.get()
        try:
            self.replacements = [[str(a), str(b)] for a, b in state["replacements"]]
        except (KeyError, TypeError, ValueError):
            pass  # sin reemplazos guardados, o mal escritos a mano
        if isinstance(state.get("words"), list):
            self.words = [str(w) for w in state["words"]]
        if isinstance(state.get("glossary"), list):
            self.glossary = [str(w) for w in state["glossary"]]
        if isinstance(state.get("tr_glossary"), list):
            self.tr_glossary = [[str(a), str(b)] for a, b in (p for p in state["tr_glossary"]
                                                               if isinstance(p, list) and len(p) == 2)]
        valid_snippets = _valid_snippets(state.get("snippets"))
        if valid_snippets is not None:
            self.snippets = valid_snippets
        if isinstance(state.get("tr_notes"), str):
            self.tr_notes = state["tr_notes"]

    def load_review(self, state=None):
        """Recupera la revisión guardada de este PDF, o la de una versión (state). False si no hay o si el PDF
        cambió desde entonces."""
        moved, from_disk = False, state is None
        if state is None:
            state = _review_for(self.pdf, self.book) if self.pdf else None
            moved = bool(state) and state["blocks"] != (_read_review(self.pdf) or {}).get("blocks")
        if not state:
            return False
        if moved:  # revisión del análisis de antes, trasladada: la original queda en .bak y se guarda la de ahora
            try:
                shutil.copy2(_review_path(self.pdf), sidefiles.backup(_review_path(self.pdf)))
                sidefiles.write_json(_review_path(self.pdf), state)
            except OSError:
                pass  # se vuelve a trasladar la próxima vez
        self.edits = _replay(self.book, state)
        if from_disk and not moved and len(self.edits) < len(state.get("edits") or []):
            # Un cambio que ya no encaja corta la lista: el próximo guardado perdería los de después; quedan en .bak
            # (una vez: abrir el libro de nuevo sin cambiar nada no llena la carpeta de copias iguales)
            review = _review_path(self.pdf)
            with contextlib.suppress(OSError):
                data = review.read_bytes()
                if not any(old.read_bytes() == data for old in review.parent.glob(glob.escape(review.name) + "*.bak")):
                    shutil.copy2(review, sidefiles.backup(review))
        self.fill_tree({})
        for item, row in state["rows"].items():
            if not isinstance(row, list) or len(row) < 2:  # una fila rota (a mano, otra versión) no impide abrir
                continue
            kind, title, *done = row
            if self.tree.exists(item) and kind in self.cycle(item):
                self.set_kind(item, kind)
                self.tree.set(item, "title", title)
                self.tree.set(item, "ok", done[0] if done else "")
        self.update_reviewed()
        self.apply_state(state)
        if "profile" in state:  # el aparato va en los ajustes de la app, no en la revisión: sin esto quedaba el de antes
            self.sync_device()
        self.description = state.get("description", "")
        self.last_problems = state.get("problems")
        self.ignored = state["ignored"] if isinstance(state.get("ignored"), list) else []
        self.alts = {str(k): str(v) for k, v in state["alts"].items()} if isinstance(state.get("alts"), dict) else {}
        if isinstance(state.get("css_overrides"), dict):
            self.book.css_overrides = {str(k): str(v) for k, v in state["css_overrides"].items()
                                       if isinstance(v, str)}
        self.comments = [c for c in state.get("comments", []) if isinstance(c, dict)  # el .json se edita a mano
                         and isinstance(c.get("note"), str) and isinstance(c.get("text"), str)]
        history = state.get("editor_history")
        self.editor_history = dict(history) if isinstance(history, dict) else {}  # history_entry valida cada una
        at = state.get("editor_at")
        self.editor_at = at if isinstance(at, int) and not isinstance(at, bool) else None
        work = state.get("work") if isinstance(state.get("work"), dict) else {}
        self.work = {str(day): {key: w[key] for key in WORK_KEYS if isinstance(w.get(key), (int, float))}
                     for day, w in work.items() if isinstance(w, dict)}
        if state.get("cover"):
            try:
                self.set_cover(state["cover"])
            except Exception:
                pass  # la imagen de portada ya no existe: se queda la del PDF
        self.update_quality()  # sin los avisos ignorados
        return True

    def add_version(self, name, auto=False):
        """Guarda lo de ahora como versión. Una automática igual que la última (sin contar los avisos) no se repite.
        True si lo de ahora queda guardado en las versiones; False si no se pudo escribir, con aviso."""
        if not (self.book and self.pdf):
            return False
        try:
            state = json.loads(json.dumps(self.review_state() | {"pdf": _fingerprint(self.pdf)}))
            saved, backup = versions.load(self.pdf)
            if backup:
                self.status.setText(f"El archivo de versiones estaba dañado: copia en {backup.name}")
            same = [{k: v for k, v in s.items() if k not in versions.NOISE} for s in (saved[-1]["state"], state)] \
                if saved else None
            if auto and same and same[0] == same[1]:
                return True
            versions.append(self.pdf, {"name": name, "date": datetime.now().isoformat(timespec="seconds"),
                                       "auto": auto, "state": state})
        except OSError as e:
            self.status.setText(f"No se pudo guardar la versión: {e.strerror or e}")
            return False
        return True

    def restorable(self, state):
        """Una versión vale para este libro si es del mismo análisis: mismos bloques y el mismo PDF (_same_pdf: la
        fecha no: OneDrive la cambia al sincronizar)."""
        try:
            return (state.get("blocks") == self.analyzed and isinstance(state.get("rows"), dict)
                    and _same_pdf(state["pdf"], self.pdf))
        except (OSError, KeyError, TypeError, IndexError):
            return False

    def version_blocks(self, state):
        """Bloques del libro con las ediciones de una versión, sobre el análisis; None si es de otro análisis."""
        if not self.restorable(state):
            return None
        book = dataclasses.replace(self.book, blocks=list(self.pristine[0]), candidates=list(self.pristine[1]))
        _replay(book, state)
        return book.blocks

    def compare(self, old, new=None):
        """Qué cambia de la versión old a la new (None: lo de ahora), como [(texto, tag)] (ver versions.compare)."""
        if new is None:
            new_state, new_blocks = self.review_state(), self.book.blocks
        else:
            new_state, new_blocks = new, self.version_blocks(new)
        return versions.compare(old, new_state, self.version_blocks(old), new_blocks)

    def restore_version(self, n):
        """Vuelve a la versión n (en el orden de versions.load) sin borrar ninguna: antes guarda lo de ahora."""
        try:
            version = versions.load(self.pdf)[0][n]
        except (OSError, IndexError) as e:
            messagebox.showerror("Versiones", f"No se pudo leer la versión: {getattr(e, 'strerror', None) or e}")
            return False
        if not self.restorable(version["state"]):
            messagebox.showerror("Versiones", "Esta versión es de otro análisis del PDF (cambió el PDF o la forma de "
                                              "leerlo): no se puede restaurar, solo comparar.")
            return False
        # Sin el nombre de la restaurada: restaurar una de estas daría «Antes de restaurar «Antes de restaurar…»»
        if not self.add_version("Antes de restaurar otra versión", auto=True):
            return False  # sin esa copia, lo de ahora se perdería
        self.close_tools(BLOCK_TOOLS)
        self.book.blocks, self.book.candidates, self.book.cover = list(self.pristine[0]), list(self.pristine[1]), \
            self.pristine[2]
        self.cover_choice = None  # la versión pone la suya, si eligió otra
        self.cover_label.setText(f"Portada: la del {'EPUB' if self.source_name() == 'Original' else 'PDF'}")
        self.load_review(version["state"])
        self.history = []  # Ctrl+Z volvería a bloques que ya no están; lo de antes quedó como versión
        self.update_header()
        self.update_cover()
        self.update_preview()
        self.save_review()
        self.status.setText(f"Versión «{version['name']}» restaurada · lo de antes quedó en Versiones")
        return True

    def versions(self):
        """Versiones del libro, como los commits de git: guardar, comparar (con lo de ahora, o dos entre sí),
        restaurar, renombrar y borrar."""
        versions.show(self)
