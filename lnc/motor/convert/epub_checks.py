"""Comprobaciones de estructura y accesibilidad del EPUB final."""

import collections
import posixpath
import re
import urllib.parse
import xml.etree.ElementTree as ET
import zipfile

from lnc.util import registro

from .sections import PART_TITLE
from .storage import decode_xml


XHTML = "{http://www.w3.org/1999/xhtml}"

IMAGE_MAGIC = {"image/jpeg": b"\xff\xd8\xff", "image/png": b"\x89PNG", "image/gif": b"GIF8"}  # primeros bytes


def _zip_path(base, href):
    """Ruta dentro del zip de href (relativo, con %20…) escrito en el archivo base."""
    href = urllib.parse.unquote(href.split("#")[0])
    return posixpath.normpath(posixpath.join(posixpath.dirname(base), href)) if href else base


@registro.timed
def check_epub(path):
    """Revisa un EPUB ya escrito: XML válido, mimetype el primero y sin comprimir, ningún archivo, imagen
    ni enlace (también «#ancla» del mismo archivo) que falte, imágenes del tipo declarado y ningún capítulo
    vacío (salvo portadillas como "Parte uno"). Devuelve los problemas, en español."""
    problems = []
    manifest = {}
    with zipfile.ZipFile(path) as z:
        raw_names = z.namelist()
        names = set(raw_names)
        counts = collections.Counter(raw_names)
        for name, count in counts.items():
            if count > 1:
                problems.append(f"Entrada duplicada en el zip: {name}")

        first = z.infolist()[0] if z.infolist() else None
        if first is None or first.filename != "mimetype" or first.compress_type != zipfile.ZIP_STORED:
            problems.append("El archivo mimetype no va el primero y sin comprimir: algunos lectores no abren el libro")

        # El OPF donde diga container.xml (Sigil y Calibre no usan OEBPS/content.opf); las rutas, desde cada archivo
        try:
            container = ET.fromstring(decode_xml(z.read("META-INF/container.xml")))
            opf_path = next(e.get("full-path") for e in container.iter() if e.tag.endswith("rootfile"))
        except (KeyError, StopIteration, ET.ParseError):
            opf_path = "OEBPS/content.opf"
        base = posixpath.dirname(opf_path) + "/" if "/" in opf_path else ""

        trees = {}
        if opf_path in names:
            try:
                opf = ET.fromstring(decode_xml(z.read(opf_path)))
                trees[opf_path] = opf
                for item in opf.iter():
                    if item.tag.split("}")[-1] == "item":
                        href, kind = _zip_path(opf_path, item.get("href", "")), item.get("media-type", "")
                        manifest[href] = kind
                        if href not in names:
                            problems.append(f"Falta {item.get('href')}, declarado en content.opf")
                        # vacía (libro sin portada) no es de otro tipo
                        elif kind in IMAGE_MAGIC and (head := z.open(href).read(4)) and not head.startswith(IMAGE_MAGIC[kind]):
                            problems.append(f"{item.get('href')} no es una imagen {kind[6:].upper()}, aunque así se declara")
            except ET.ParseError as e:
                problems.append(f"{opf_path}: XML no válido ({e})")

        # Validar XML de .xhtml, .opf, .ncx y archivos declarados como application/xhtml+xml (.html, .htm)
        xml_targets = sorted({n for n in names if n.endswith((".xhtml", ".opf", ".ncx"))} |
                             {href for href, kind in manifest.items() if kind == "application/xhtml+xml" and href in names})
        for name in xml_targets:
            if name not in trees:
                try:
                    trees[name] = ET.fromstring(decode_xml(z.read(name)))
                except ET.ParseError as e:
                    problems.append(f"{name}: XML no válido ({e})")

        # Avisar de los XHTML del zip que no están en el manifiesto
        if opf_path in trees:
            for name in sorted(n for n in names if n.endswith(".xhtml")):
                if name not in manifest:
                    problems.append(f"El archivo {name} no está en el manifiesto")

    ids = {name: {e.get("id") for e in tree.iter() if e.get("id")} for name, tree in trees.items()}
    for name, tree in trees.items():
        if not (name.endswith((".xhtml", ".html", ".htm")) or manifest.get(name) == "application/xhtml+xml"):
            continue
        shown = name.removeprefix(base)
        for img in tree.iter(XHTML + "img"):
            if not img.get("src", "").startswith("data:") and _zip_path(name, img.get("src", "")) not in names:
                problems.append(f"{shown}: falta la imagen {img.get('src')}")
        for a in tree.iter(XHTML + "a"):
            target, _, anchor = a.get("href", "").partition("#")
            file = _zip_path(name, target) if target else name  # «#nota3»: ancla del mismo archivo
            if ((target or anchor) and not re.match(r"[a-z][\w+.-]*:", target)  # https:, mailto:
                    and (file not in names or (anchor and anchor not in ids.get(file, ())))):
                problems.append(f"{shown}: enlace roto a {a.get('href')}")
        h1 = next(tree.iter(XHTML + "h1"), None)
        if (re.fullmatch(r"OEBPS/sec\d+\.xhtml", name) and h1 is not None
                and not any(True for tag in ("p", "img", "td", "th") for _ in tree.iter(XHTML + tag))):  # una tabla sola no está vacía
            title = " ".join("".join(h1.itertext()).split())
            if not PART_TITLE.match(title):
                problems.append(f"Capítulo vacío: {title}")
    return problems


@registro.timed
def check_accessibility(path):
    """Revisa la accesibilidad de un EPUB ya escrito: texto alternativo de las imágenes, idioma de cada página,
    títulos que no saltan de nivel, role en las notas y el índice de EPUB 3, y los metadatos de accesibilidad
    (schema:accessMode). Son avisos, no errores: el libro abre igual. Devuelve los avisos, en español, sin
    repetir ninguno."""
    warnings = []
    seen = set()
    epub_type = "{http://www.idpf.org/2007/ops}type"
    xml_lang = "{http://www.w3.org/XML/1998/namespace}lang"
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        try:
            container = ET.fromstring(decode_xml(z.read("META-INF/container.xml")))
            opf_path = next(e.get("full-path") for e in container.iter() if e.tag.endswith("rootfile"))
        except (KeyError, StopIteration, ET.ParseError):
            opf_path = "OEBPS/content.opf"
        base = posixpath.dirname(opf_path) + "/" if "/" in opf_path else ""
        manifest, opf = {}, None
        if opf_path in names:
            try:
                opf = ET.fromstring(decode_xml(z.read(opf_path)))
            except ET.ParseError:
                pass  # XML roto: lo dice check_epub
        if opf is not None:
            for item in opf.iter():
                if item.tag.split("}")[-1] == "item":
                    manifest[_zip_path(opf_path, item.get("href", ""))] = item.get("media-type", "")
        epub3 = (opf.get("version") or "").strip().startswith("3") if opf is not None else False
        targets = sorted({n for n in names if n.endswith((".xhtml", ".html", ".htm"))} |
                         {href for href, kind in manifest.items()
                          if kind == "application/xhtml+xml" and href in names})
        for name in targets:
            try:
                tree = ET.fromstring(decode_xml(z.read(name)))
            except ET.ParseError:
                continue  # XML roto: lo dice check_epub
            shown = name.removeprefix(base)
            # Los enlaces de <nav epub:type="landmarks"> no son notas ni el índice: no llevan role
            landmarks = set()
            for nav in tree.iter():
                tokens = (nav.get(epub_type) or nav.get("epub:type") or "").split()
                if nav.tag.rsplit("}", 1)[-1] == "nav" and "landmarks" in tokens:
                    landmarks.update(id(e) for e in nav.iter())

            def add(message):
                if message not in seen:  # un aviso por archivo y tipo, no por elemento
                    seen.add(message)
                    warnings.append(message)

            last = 0  # nivel del título anterior en este archivo
            for e in tree.iter():
                if id(e) in landmarks:
                    continue
                tag = e.tag.rsplit("}", 1)[-1]
                if tag == "html" and not (e.get("lang") or e.get(xml_lang)):
                    add(f"{shown}: sin idioma (lang)")
                elif tag == "img" and e.get("alt") is None:  # alt="" sí vale: es decorativa
                    add(f"{shown}: imagen sin texto alternativo ({e.get('src', '')})")
                elif re.fullmatch(r"h[1-6]", tag):
                    level = int(tag[1])
                    if last and level > last + 1:
                        add(f"{shown}: el título salta de h{last} a h{level}")
                    last = level
                if epub3:  # epub:type es una lista: «bodymatter chapter», «footnote rearnote»
                    for etype in (e.get(epub_type) or e.get("epub:type") or "").split():
                        if (etype in ("noteref", "footnote", "endnote", "endnotes", "backlink", "toc")
                                and not e.get("role")):
                            add(f'{shown}: epub:type="{etype}" sin role (los lectores de pantalla usan role)')
        if epub3 and not any((e.get("property") or "").strip() == "schema:accessMode" for e in opf.iter()):
            if "Faltan los metadatos de accesibilidad (schema:accessMode)" not in seen:
                warnings.append("Faltan los metadatos de accesibilidad (schema:accessMode)")
    return warnings
