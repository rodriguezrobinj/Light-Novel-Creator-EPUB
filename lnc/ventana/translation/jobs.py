"""Traducción y revisión por lotes, ortografía y búsqueda de modelos."""
import concurrent.futures
import queue
import threading
import traceback

import shiboken6
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QMenu

from lnc.editor import editor
from lnc.motor import convert, translate
from lnc.qt import qtk
from lnc.qt.qtk import messagebox
from lnc.util import sidefiles

from .views import MARKUP, WARN_ROLE


def _translate_thread(job, out, stop):
    """Traduce job["groups"] (uno por capítulo: {"items": [(clave, texto)], "context", "chapter"}) por lotes y pone
    en out ("done", {clave: traducción}) tras cada uno, ("error", mensaje) si falla y ("end",) al acabar. Van
    job["workers"] capítulos a la vez, cada uno con su contexto: el libro sale antes y el tono no se mezcla. Es un
    hilo, no un proceso: la red no retiene el GIL (PyMuPDF sí) y así pausar es solo marcar stop.
    Con job["mode"] == "review" no traduce: la IA revisa lo traducido. Los items son (clave, original, traducción) y
    pone ("reviewed", {clave: (traducción que miró, resultado de translate.review)})."""
    kind = translate.ENGINES[job["engine"]]["kind"]

    def check(group):
        items, style = group["items"], job["style"] | {"chapter": group["chapter"]}
        for batch in translate.batches([a + b for _, a, b in items], kind):  # cada párrafo va dos veces
            if stop.is_set():
                return
            part = [items[n] for n in batch]
            result = translate.review(job["engine"], [(a, b) for _, a, b in part], job["src"], job["dst"], job["key"],
                                      job["model"], job["base"], job["glossary"], style)
            out.put(("reviewed", {k: (b, found) for (k, _, b), found in zip(part, result)}))

    def chapter(group):
        if job.get("mode") == "review":
            return check(group)
        texts, context = [t for _, t in group["items"]], list(group["context"])
        style = job["style"] | {"chapter": group["chapter"]}
        for batch in translate.batches(texts, kind):
            if stop.is_set():
                return
            part = [texts[n] for n in batch]
            result = translate.translate(job["engine"], part, job["src"], job["dst"], job["key"], job["model"],
                                         job["base"], job["glossary"], context, style)
            context = (context + list(zip(part, result)))[-translate.CONTEXT:]
            out.put(("done", {group["items"][n][0]: t for n, t in zip(batch, result)}))

    try:
        with concurrent.futures.ThreadPoolExecutor(job["workers"]) as pool:
            try:
                for future in [pool.submit(chapter, group) for group in job["groups"]]:
                    future.result()
            except BaseException:
                stop.set()  # los demás capítulos acaban su lote, que se guarda, y paran
                raise
    except translate.TranslateError as e:
        out.put(("error", str(e)))
    except Exception as e:
        out.put(("error", f"Fallo inesperado al traducir: {e or type(e).__name__}"))
        out.put(("log", traceback.format_exc()))
    out.put(("end",))


def _report_quality(found, pairs, glossary):
    try:
        found.put(translate.quality(pairs, glossary))
    except Exception:
        found.put({})
        sidefiles.log_error(traceback.format_exc())


def _request_models(found, name, api_key, url):
    try:
        found.put(translate.models(name, api_key.text().strip(), url))
    except Exception as e:  # TranslateError ya viene en español
        found.put(str(e) or type(e).__name__)


def bind_jobs(win, owner, pdf, work, done, rows, index, prefs, sections, spell, warnings,
              src, dst, engine, model, base, api_key, scope, table, look, translation_box,
              progress, status, doubt, fix_box, accept_btn, discard_btn, accept_all_btn,
              run_btn, again_btn, models_btn, glossary_btn, coherence_btn, review_btn,
              count, faulty, keep, refresh, remember, reviewed, save):
    """Enlaza los trabajos con el estado y los callbacks de esta ventana."""
    def spanish():
        return dst.currentData() == "es"  # la ortografía y los avisos de calidad solo saben de español

    def send_words(texts):
        """Manda al proceso de ortografía las palabras de texts que aún no revisó; lo arranca si hace falta."""
        if not spanish():
            return
        skip = convert.spell_skip(owner.words)
        new = {w for text in texts for w in convert.spell_words(MARKUP.sub(" ", text))
               if convert.spell_candidate(w, skip)} - spell["checked"]
        if not new:
            return
        if not spell["proc"]:
            spell["proc"] = editor.start_spell_process()
            if not spell["proc"]:
                return  # sin ortografía, lo demás sigue
            qtk.after(300, poll_spell)
        try:
            spell["proc"][0].put(("check", sorted(new)))
            spell["checked"] |= new
        except (OSError, ValueError):
            spell["proc"] = None

    def poll_spell():
        if not spell["proc"] or not shiboken6.isValid(win):
            return
        new = set()
        while True:
            try:
                reply = spell["proc"][1].get_nowait()
            except queue.Empty:
                break
            except (OSError, ValueError, EOFError):
                spell["proc"] = None
                return
            if reply[0] == "unknown":
                new |= set(reply[1]) - spell["unknown"]
            elif reply[0] == "suggestions":
                spell["suggestions"][reply[1]] = reply[2]
        if new:
            spell["unknown"] |= new
            warn()
        if spell["proc"][2].is_alive():
            qtk.after(300, poll_spell)
        else:
            spell["proc"] = None

    def stop_spell():
        if spell["proc"]:
            spell["proc"][2].terminate()  # nada que guardar: lo aprendido ya está en self.words
            spell["proc"] = None

    def misspelled():
        """Palabras que el diccionario no conoce y la serie no da por buenas."""
        return spell["unknown"] - convert.spell_skip(owner.words) if spanish() else set()

    def add_word(word):
        """Al diccionario de la serie (el de «Ortografía…»): no se vuelve a marcar en ningún tomo."""
        if word not in owner.words:
            owner.words.append(word)
            owner.save_review()
        warn()

    def spell_menu(pos):
        """Clic derecho en la traducción, en español: sugerencias de la falta de ahí y lo de siempre."""
        cursor = translation_box.cursorForPosition(pos)
        cursor.select(QTextCursor.SelectionType.WordUnderCursor)
        word, menu = cursor.selectedText(), QMenu(translation_box)
        if word and word.lower() in look.unknown:
            suggestions = spell["suggestions"].get(word)
            if suggestions is None and spell["proc"]:
                try:
                    spell["proc"][0].put(("first", word))
                except (OSError, ValueError):
                    spell["proc"] = None
            for suggestion in suggestions or ():
                action = menu.addAction(suggestion, lambda s=suggestion: cursor.insertText(s))
                font = action.font()
                font.setBold(True)
                action.setFont(font)
            if not suggestions:  # llegan en un momento: al volver a pulsar ya están
                menu.addAction("Buscando sugerencias: vuelve a pulsar" if suggestions is None
                               else "Sin sugerencias").setEnabled(False)
            menu.addAction("Añadir al diccionario de la serie", lambda: add_word(word))
            menu.addSeparator()
        menu.addAction("Deshacer", translation_box.undo)
        menu.addSeparator()
        menu.addAction("Cortar", translation_box.cut)
        menu.addAction("Copiar", translation_box.copy)
        menu.addAction("Pegar", translation_box.paste)
        menu.addAction("Seleccionar todo", translation_box.selectAll)
        menu.exec(translation_box.mapToGlobal(pos))

    def warn(found=None):
        """Pone en cada fila sus avisos de español: los del informe de calidad (found, si llega uno nuevo) y las
        palabras que no están en el diccionario. La tarjeta dice cuántos; el detalle, al elegir la fila."""
        if found is not None:
            work["quality"] = found
        unknown = misspelled()
        look.set_unknown(unknown)
        warnings.clear()
        for k in {code for code, _, _ in rows.values() if code in done} if spanish() else ():
            lines = [f"{title}: {problem}" for title, problem in work["quality"].get(k, ())]
            lines += [f"No está en el diccionario: «{w}»" for w in dict.fromkeys(
                convert.spell_words(MARKUP.sub(" ", done[k]["text"]))) if w in unknown]
            if lines:
                warnings[k] = lines
        for iid, item in table.rows.items():
            item.setData(2, WARN_ROLE, len(warnings.get(rows[iid][0], ())) or None)
        count()
        notes()

    def check(later=True):
        """Revisa el español de las traducciones de la lista: ortografía (en su proceso) e informe de calidad (en
        un hilo: con un libro entero tarda un segundo y la ventana se quedaría parada). later=False, ya."""
        work["check"] += 1  # un informe pedido antes ya no vale
        if not spanish():
            warn({})
            return
        pairs = list({code: (code, done[code]["text"]) for code, _, _ in rows.values() if code in done}.values())
        send_words(text for _, text in pairs)
        if not later:
            warn(translate.quality(pairs, owner.glossary))
            return
        job, found, glossary = work["check"], queue.Queue(), list(owner.glossary)

        def wait():
            if not shiboken6.isValid(win) or job != work["check"]:
                return
            try:
                warn(found.get_nowait())
            except queue.Empty:
                qtk.after(200, wait)

        threading.Thread(target=_report_quality, args=(found, pairs, glossary), daemon=True).start()
        qtk.after(200, wait)

    def notes():
        """Bajo la traducción elegida, por qué merece otro vistazo: lo dudoso y sus avisos de español."""
        iid = work["shown"]
        lines, state = [], table.set(iid, "state") if iid in rows else ""
        for widget in (accept_btn, discard_btn, fix_box):
            widget.setVisible(state == "Con fallos")
        accept_all_btn.setVisible(state == "Con fallos" and len(faulty()) > 1)
        if state == "Con fallos":
            found = reviewed(rows[iid][0])
            lines.append("Revisión de la IA: " + found["problem"] + " Su corrección está bajo la traducción.")
            fix_box.setPlainText(found["fix"])
        if state == "Dudoso":  # la IA ya lo repasó una vez y sigue así
            lines.append("Dudoso: " + "; ".join(translate.doubts(
                rows[iid][2], done[rows[iid][0]]["text"], dst.currentData(), owner.tr_glossary)) + ".")
        if iid in rows:
            lines += warnings.get(rows[iid][0], ())
        doubt.setText("\n".join("▲ " + line for line in lines))
        return lines

    def busy(on):
        run_btn.setText("Pausar" if on else "Traducir")
        run_btn.setEnabled(True)
        progress.setVisible(on)
        progress.setRange(0, max(1, work["total"]))
        progress.setValue(work["count"])
        for widget in (again_btn, src, dst, engine, scope, model, models_btn, base, api_key, glossary_btn,
                       coherence_btn, review_btn):
            widget.setEnabled(not on)
        count()
        if not on:
            check()  # la tanda acabó: sus avisos

    def run(again=False):
        if work["thread"]:  # «Pausar»: el lote en curso termina y se guarda
            work["stop"].set()
            run_btn.setEnabled(False)
            run_btn.setText("Pausando…")
            return
        keep()
        if src.currentData() == dst.currentData():
            messagebox.showinfo("Traducir", "El idioma de origen y el de destino son el mismo.", parent=win)
            return
        picked = {i for i in table.selection() if not table.rows[i].isHidden()}
        ids = [i for i in table.get_children() if (i in picked if again else table.set(i, "state") == "Pendiente")]
        if not ids:
            messagebox.showinfo("Traducir", "Elige en la lista los párrafos que quieres volver a traducir." if again
                                else "No queda nada pendiente de traducir aquí.", parent=win)
            return
        name = engine.currentText()
        info = translate.ENGINES[name]
        if info.get("key") and not api_key.text().strip():
            messagebox.showerror("Traducir", f"Falta la clave de {name}. Ponla en «Motor y claves…».", parent=win)
            owner.open_options("Traducción")
            return
        remember()
        order, wanted = table.get_children(), set(ids)
        place = {iid: n for n, iid in enumerate(order)}
        originals = {k: t for k, _, t in rows.values()}
        ai, cloud = info["kind"] in translate.AI, info["kind"] != "google" and not info.get("custom")
        style = {"variant": prefs.get("variant", ""), "honorifics": prefs.get("honorifics", True),
                 "notes": owner.tr_notes,
                 # Lo corregido a mano enseña a la IA el estilo que se quiere
                 "examples": [(originals[k], v["text"]) for k, v in done.items()
                              if v["hand"] and k in originals and 20 <= len(originals[k]) <= 400][-5:]}
        groups, seen = [], set()
        for start, end, _ in sections if scope.currentData() is None else [sections[scope.currentData()]]:
            members = [i for i in order if start <= int(i) < end]
            mine = [i for i in members if i in wanted]
            # «—¿Eh?» repetido, una vez en todo el libro
            items = list(dict.fromkeys((rows[i][0], rows[i][2]) for i in mine if rows[i][0] not in seen))
            if not items:
                continue
            seen.update(k for k, _ in items)
            before = [rows[i] for i in order[max(0, place[mine[0]] - 60):place[mine[0]]]]
            groups.append({"items": items,
                           "context": [(t, done[k]["text"]) for k, _, t in before if k in done][-translate.CONTEXT:],
                           # Un modelo local suele tener poca memoria de contexto: el capítulo no le cabe
                           "chapter": "\n".join(rows[i][2] for i in members)
                           if ai and cloud and prefs.get("chapter", True) else ""})
        job = {"engine": name, "src": src.currentData(), "dst": dst.currentData(), "key": api_key.text().strip(),
               "model": model.currentText().strip(), "base": base.text().strip() if info.get("custom") else "",
               "glossary": list(owner.tr_glossary), "groups": groups, "style": style,
               # Google gratis corta con peticiones seguidas y un modelo local va de una en una
               "workers": 3 if cloud else 1}
        keys = {k for group in groups for k, _ in group["items"]}
        work.update(stop=threading.Event(), queue=queue.Queue(), count=0, total=len(keys), mode="",
                    again=keys if again else set(), langs=(job["src"], job["dst"]))
        work["thread"] = threading.Thread(target=_translate_thread, args=(job, work["queue"], work["stop"]),
                                          daemon=True)
        work["thread"].start()
        busy(True)
        status.setText(f"Traduciendo con {name}… 0 de {len(keys)} párrafos")
        qtk.after(200, poll)

    def review():
        """La IA compara lo traducido con su original y marca lo que está mal, con una corrección que se acepta o
        se descarta. Revisa las filas elegidas (dos o más) o, si no, lo traducido de la lista que aún no miró;
        nunca lo corregido a mano, que ya lo vio una persona."""
        if work["thread"]:
            return
        keep()
        name = engine.currentText()
        info = translate.ENGINES[name]
        if info["kind"] not in translate.AI:
            messagebox.showinfo("Revisar con IA", "Solo una IA puede revisar la traducción: elige una en «Motor» "
                                                  "(OpenAI, DeepSeek, Gemini, Claude…).", parent=win)
            return
        if info.get("key") and not api_key.text().strip():
            messagebox.showerror("Revisar con IA", f"Falta la clave de {name}. Ponla en «Motor y claves…».", parent=win)
            owner.open_options("Traducción")
            return
        order = table.get_children()
        picked = {i for i in table.selection() if not table.rows[i].isHidden()}
        mine = lambda i: (rows[i][0] in done and not done[rows[i][0]]["hand"]
                          and done[rows[i][0]].get("dst", dst.currentData()) == dst.currentData())
        wanted = {i for i in order if mine(i) and (i in picked if len(picked) > 1 else not reviewed(rows[i][0]))}
        if not wanted:
            messagebox.showinfo("Revisar con IA", "Aquí no queda nada traducido sin revisar. Para revisar otra vez, "
                                                  "elige dos párrafos o más (lo corregido a mano no se revisa).",
                                parent=win)
            return
        remember()
        cloud, groups, seen = not info.get("custom"), [], set()
        for start, end, _ in sections if scope.currentData() is None else [sections[scope.currentData()]]:
            members = [i for i in order if start <= int(i) < end]
            items = list(dict.fromkeys((rows[i][0], rows[i][2], done[rows[i][0]]["text"]) for i in members
                                       if i in wanted and rows[i][0] not in seen))
            if items:
                seen.update(k for k, _, _ in items)
                groups.append({"items": items, "chapter": "\n".join(rows[i][2] for i in members)
                               if cloud and prefs.get("chapter", True) else ""})
        job = {"mode": "review", "engine": name, "src": src.currentData(), "dst": dst.currentData(),
               "key": api_key.text().strip(), "model": model.currentText().strip(),
               "base": base.text().strip() if info.get("custom") else "", "glossary": list(owner.tr_glossary),
               "groups": groups, "style": {"notes": owner.tr_notes}, "workers": 3 if cloud else 1}
        work.update(stop=threading.Event(), queue=queue.Queue(), count=0, total=len(seen), again=set(),
                    mode="review", langs=None)
        work["thread"] = threading.Thread(target=_translate_thread, args=(job, work["queue"], work["stop"]),
                                          daemon=True)
        work["thread"].start()
        busy(True)
        status.setText(f"Revisando con {name}… 0 de {len(seen)} párrafos")
        qtk.after(200, poll)

    def merge_review(found, store=True):
        """Pone cada revisión llegada si su traducción sigue siendo la que la IA miró: una corregida a mano o
        traducida otra vez mientras tanto se queda sin revisión."""
        keep()  # lo que se está escribiendo cuenta como corregido a mano: refresh lo borraba del cuadro
        for k, (text, result) in found.items():
            entry = done.get(k)
            if result is not False and entry and not entry["hand"] and entry["text"] == text:
                entry["review"] = {"for": translate.key(text)} | (result or {"ok": True})
        refresh(set(found))
        if any(work["shown"] in index.get(k, ()) for k in found):
            notes()  # la fila a la vista: su fallo y su corrección, sin tener que elegirla otra vez
        if store:
            save()

    def twins():
        """Cerrada a mitad de lote y abierta otra vez sobre el mismo libro: lo que llega va a la nueva, que es la que
        guarda (si guardaran las dos, una pisaría lo de la otra)."""
        return [w for w in owner.root.findChildren(qtk.Dialog) if w is not win and shiboken6.isValid(w)
                and "merge" in getattr(w, "parts", {}) and w.parts["pdf"] == pdf and w.isVisible()]

    def poll():
        if not shiboken6.isValid(win):
            return
        events, arrived, checked = [], {}, {}
        while True:
            try:
                events.append(work["queue"].get_nowait())
            except queue.Empty:
                break
        for event in events:
            if event[0] == "done":
                arrived.update(event[1])
            elif event[0] == "reviewed":
                checked.update(event[1])
        if checked:
            others = twins()
            merge_review(checked, store=not others)
            for twin in others:
                twin.parts["merge_review"](checked)
            work["count"] += len(checked)
            progress.setValue(work["count"])
            status.setText(f"Revisando… {work['count']} de {work['total']} párrafos "
                           f"({100 * work['count'] // max(1, work['total'])} %)")
        if arrived:  # todos los lotes llegados, de una vez: con Google llegan muchos y cada guardado escribe todo
            others = twins()
            merge(arrived, work["again"], store=not others, langs=work["langs"])
            for twin in others:
                twin.parts["merge"](arrived, work["again"], langs=work["langs"])
            work["count"] += len(arrived)
            progress.setValue(work["count"])
            status.setText(f"Traduciendo… {work['count']} de {work['total']} párrafos "
                           f"({100 * work['count'] // max(1, work['total'])} %)")
        for event in events:
            if event[0] == "error" and not work["closing"]:  # cerrada: nadie lo leería
                messagebox.showerror("Traducir", event[1], parent=win)
            elif event[0] == "log":
                sidefiles.log_error(event[1])
            elif event[0] == "end":
                work["thread"] = None
                if work["closing"]:  # su lote ya está guardado: ahora sí se cierra
                    win.deleteLater()
                    return
                busy(False)
                if work["mode"] == "review":
                    bad = sum(1 for item in table.rows.values() if item.text(2) == "Con fallos")
                    status.setText(f"Revisión terminada: {convert.counted(bad, 'párrafo')} con fallos."
                                   + (" Están en el filtro «Con fallos», cada uno con su corrección." if bad else ""))
                return
        qtk.after(200, poll)

    def merge(arrived, again=(), store=True, langs=None):
        """Pone las traducciones llegadas, salvo las corregidas a mano mientras tanto (si no se pidieron otra vez)."""
        keep()  # lo que se está escribiendo, antes: si no, la traducción llegada lo pisaba en el cuadro
        for k, text in arrived.items():
            if not (done.get(k, {}).get("hand") and k not in again):
                src_code, dst_code = langs or (src.currentData(), dst.currentData())
                done[k] = {"text": text, "hand": False, "src": src_code, "dst": dst_code}
                if k in index:  # el original, para la memoria de la serie
                    done[k]["source"] = rows[index[k][0]][2]
        refresh(set(arrived))
        if store:
            save()
        if work["thread"] is None:
            count()

    def find_models():
        """Pide a la API los modelos de hoy con esta clave, en un hilo: sin conexión tardaría en fallar."""
        name, info = engine.currentText(), translate.ENGINES[engine.currentText()]
        if info.get("key") and not api_key.text().strip():
            messagebox.showerror("Traducir", f"Falta la clave de {name}: sin ella la API no da la lista.", parent=win)
            return
        found, url = queue.Queue(), base.text().strip() if info.get("custom") else ""

        models_btn.setEnabled(False)
        models_btn.setText("Buscando…")
        threading.Thread(target=_request_models, args=(found, name, api_key, url), daemon=True).start()

        def wait():
            if not shiboken6.isValid(win):
                return
            try:
                result = found.get_nowait()
            except queue.Empty:
                qtk.after(200, wait)
                return
            models_btn.setText("Buscar modelos")
            models_btn.setEnabled(work["thread"] is None)
            if isinstance(result, str) or not result or engine.currentText() != name:
                if engine.currentText() == name:
                    messagebox.showerror("Traducir", result or f"{name} no devolvió ningún modelo.", parent=win)
                return
            qtk.fill_choices(model, result, model.currentText().strip())
            status.setText(f"{name} ofrece {convert.counted(len(result), 'modelo')}: elige uno en «Modelo».")

        qtk.after(200, wait)

    return send_words, stop_spell, add_word, spell_menu, check, notes, run, review, merge, merge_review, find_models
