"""Validación, formato y resaltado de hojas CSS."""

import re

from PySide6.QtGui import QColor, QSyntaxHighlighter, QTextCharFormat

from lnc.qt.qtk import u16


CSS_PROPS = {
    "margin": "Márgenes exteriores (arriba derecha abajo izquierda)",
    "margin-top": "Margen superior", "margin-bottom": "Margen inferior",
    "margin-left": "Margen izquierdo", "margin-right": "Margen derecho",
    "padding": "Relleno interior", "padding-top": "Relleno superior", "padding-bottom": "Relleno inferior",
    "padding-left": "Relleno izquierdo", "padding-right": "Relleno derecho",
    "text-indent": "Sangría de la primera línea del párrafo",
    "text-align": "Alineación del texto (left, right, center, justify)",
    "text-decoration": "Subrayado o tachado (none, underline, line-through)",
    "text-transform": "Mayúsculas y minúsculas (uppercase, lowercase, capitalize)",
    "line-height": "Interlineado (ej. 1.5)",
    "font-family": "Familia tipográfica", "font-size": "Tamaño de letra (ej. 1em, 0.9em)",
    "font-style": "Estilo de letra (normal, italic)", "font-weight": "Grosor (normal, bold)",
    "font-variant": "Versalitas (normal, small-caps)",
    "letter-spacing": "Espacio entre letras", "word-spacing": "Espacio entre palabras",
    "color": "Color del texto", "background-color": "Color de fondo", "background": "Fondo",
    "border": "Borde (ej. 1px solid #888)", "border-left": "Borde izquierdo", "border-top": "Borde superior",
    "border-bottom": "Borde inferior", "border-radius": "Esquinas redondeadas",
    "border-collapse": "Unir bordes de tabla (collapse, separate)",
    "display": "Modo de caja (block, inline, inline-block, none)",
    "width": "Ancho", "max-width": "Ancho máximo", "height": "Alto", "max-height": "Alto máximo",
    "page-break-before": "Salto de página antes (always, avoid, auto)",
    "page-break-after": "Salto de página después (always, avoid, auto)",
    "page-break-inside": "Evitar partir bloque entre páginas (avoid, auto)",
    "break-before": "Salto antes (page, avoid, auto)", "break-after": "Salto después (page, avoid, auto)",
    "break-inside": "Evitar corte interior (avoid, auto)",
    "hyphens": "Partición silábica (auto, none, manual)",
    "-webkit-hyphens": "Partición silábica en lectores WebKit (auto, none)",
    "widows": "Líneas mínimas al inicio de página", "orphans": "Líneas mínimas al final de página",
    "list-style-type": "Viñeta o numeración de lista (disc, decimal, none)",
    "vertical-align": "Alineación vertical (baseline, super, sub, middle)",
    "white-space": "Espacios y saltos (normal, nowrap, pre-wrap)",
    "writing-mode": "Dirección de escritura (horizontal-tb, vertical-rl)",
    "src": "Archivo de fuente en @font-face (url(...))",
}
CSS_VALUES = {
    "text-align": ("left", "right", "center", "justify"),
    "font-style": ("normal", "italic"), "font-weight": ("normal", "bold", "600", "700"),
    "font-variant": ("normal", "small-caps"),
    "text-decoration": ("none", "underline", "line-through"),
    "text-transform": ("none", "uppercase", "lowercase", "capitalize"),
    "display": ("block", "inline", "inline-block", "none"),
    "border-collapse": ("collapse", "separate"),
    "page-break-before": ("always", "avoid", "auto"), "page-break-after": ("always", "avoid", "auto"),
    "page-break-inside": ("avoid", "auto"), "break-before": ("page", "avoid", "auto"),
    "break-after": ("page", "avoid", "auto"), "break-inside": ("avoid", "auto"),
    "hyphens": ("auto", "none", "manual"), "-webkit-hyphens": ("auto", "none", "manual"),
    "list-style-type": ("disc", "circle", "square", "decimal", "lower-alpha", "upper-roman", "none"),
    "vertical-align": ("baseline", "super", "sub", "middle", "top", "bottom"),
    "writing-mode": ("horizontal-tb", "vertical-rl"),
}


def complete_css_at(before):
    """Sugerencias de CSS para before: propiedades dentro de una regla y valores tras «propiedad: »."""
    if m := re.search(r"([a-z-]+)\s*:\s*([a-z0-9_-]*)$", before, re.I):
        prop, typed = m[1].lower(), m[2].lower()
        vals = [v for v in CSS_VALUES.get(prop, ()) if v.startswith(typed) and v != typed]
        return len(typed), [(v, f"{v};", 0, "") for v in vals]
    if m := re.search(r"(?:^|[{;\s])([a-z-]{1,})$", before, re.I):
        typed = m[1].lower()
        if ":" in before[before.rfind("{") + 1:] and ";" not in before[before.rfind(":") + 1:]:
            return 0, []
        first = [p for p in CSS_PROPS if p.startswith(typed)]
        more = [p for p in CSS_PROPS if p not in first and len(typed) >= 2 and typed in p]
        return len(typed), [(p, f"{p}: ;", 1, CSS_PROPS[p]) for p in first + more]
    return 0, []


def validate_css(text):
    """[(línea 1-based, mensaje)] de errores de sintaxis CSS: comentarios «/*» sin cerrar, cadenas sin cerrar,
    llaves «{» / «}» desequilibradas y declaraciones sin «:» o sin «;»."""
    errors = []
    in_comment, comment_line = False, 0
    braces = []  # [(línea, es_atrule_anidada)]
    at_nest = re.compile(r"@(?:media|supports|layer|document|container)\b", re.I)
    lines = text.splitlines()
    for n, raw in enumerate(lines, 1):
        i, length = 0, len(raw)
        clean_parts = []
        quote = ""
        while i < length:
            ch = raw[i]
            if in_comment:
                end = raw.find("*/", i)
                if end < 0:
                    i = length
                else:
                    in_comment = False
                    i = end + 2
                continue
            if quote:
                if ch == "\\" and i + 1 < length:
                    clean_parts.append("  ")
                    i += 2
                    continue
                if ch == quote:
                    quote = ""
                clean_parts.append(" ")
                i += 1
                continue
            if ch == "/" and i + 1 < length and raw[i + 1] == "*":
                in_comment, comment_line = True, n
                i += 2
                continue
            if ch in ('"', "'"):
                quote = ch
                clean_parts.append(ch)
                i += 1
                continue
            clean_parts.append(ch)
            i += 1
        if quote:
            errors.append((n, f"Línea {n}: falta cerrar las comillas ({quote})"))
        stripped = "".join(clean_parts).strip()
        if not stripped:
            continue
        depth_before = len(braces)
        in_decl_block = bool(braces) and not braces[-1][1]
        for idx, ch in enumerate(stripped):
            if ch == "{":
                head = stripped[:idx].strip()
                braces.append((n, bool(at_nest.match(head))))
            elif ch == "}":
                if not braces:
                    errors.append((n, f"Línea {n}: llave de cierre «}}» sin una «{{» abierta antes"))
                else:
                    braces.pop()
        if in_decl_block and "{" not in stripped and "}" not in stripped:
            for stmt in stripped.split(";"):
                stmt = stmt.strip()
                if not stmt:
                    continue
                if ":" not in stmt:
                    errors.append((n, f"Línea {n}: declaración sin «:»: {stmt[:50]}"))
                else:
                    prop, _, val = stmt.partition(":")
                    if not prop.strip() or not re.fullmatch(r"[-A-Za-z_][-\w]*", prop.strip()):
                        errors.append((n, f"Línea {n}: nombre de propiedad no válido: «{prop.strip()[:30]}»"))
                    elif not val.strip():
                        errors.append((n, f"Línea {n}: falta el valor tras «{prop.strip()}:»"))
            if not stripped.endswith(";") and depth_before == len(braces):
                nxt = next((s.strip() for s in lines[n:] if s.strip() and not s.strip().startswith("/*")), "")
                if nxt and not nxt.startswith("}"):
                    errors.append((n, f"Línea {n}: falta «;» al final de la declaración"))
    if in_comment:
        errors.append((comment_line, f"Línea {comment_line}: comentario «/*» sin cerrar con «*/»"))
    for open_line, _ in braces:
        errors.append((open_line, f"Línea {open_line}: llave «{{» sin cerrar con «}}»"))
    return sorted(errors, key=lambda item: item[0])


def format_css(text):
    """Da formato limpio al CSS (sangría de 2 espacios, una declaración por línea) conservando comentarios y cadenas."""
    tokens = re.findall(r"/\*.*?\*/|\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|[{}]|;|\n|[^\"'{};\n/]+|/", text, re.S)
    out, buf, depth = [], [], 0

    def flush_buf():
        part = re.sub(r"[ \t]+", " ", "".join(buf)).strip()
        buf.clear()
        return part

    for tok in tokens:
        if tok == "\n":
            buf.append(" ")
        elif tok.startswith("/*"):
            before = flush_buf()
            if before:
                out.append("  " * depth + before)
            out.append("  " * depth + tok.strip())
        elif tok == "{":
            head = flush_buf()
            if out and depth == 0 and out[-1] != "":
                out.append("")
            out.append("  " * depth + (f"{head} {{" if head else "{"))
            depth += 1
        elif tok == "}":
            tail = flush_buf()
            if tail:
                if ":" in tail and not tail.startswith("@"):
                    k, _, v = tail.partition(":")
                    tail = f"{k.strip()}: {v.strip()}"
                out.append("  " * depth + tail + ("" if tail.endswith(";") else ";"))
            depth = max(0, depth - 1)
            out.append("  " * depth + "}")
        elif tok == ";":
            stmt = flush_buf()
            if stmt:
                if ":" in stmt and not stmt.startswith("@"):
                    k, _, v = stmt.partition(":")
                    stmt = f"{k.strip()}: {v.strip()}"
                out.append("  " * depth + stmt + ";")
        else:
            buf.append(tok)
    tail = flush_buf()
    if tail:
        out.append("  " * depth + tail)
    return "\n".join(out).strip() + ("\n" if out else "")


class CssLook(QSyntaxHighlighter):
    """Resaltado de sintaxis CSS (selectores, @reglas, propiedades, valores, cadenas y comentarios multilínea)."""

    def __init__(self, document, colors):
        super().__init__(document)
        self.colors = colors
        self.changes, self.removed, self.originals, self.images = None, None, False, None

    def highlightBlock(self, text):
        prev = self.previousBlockState()
        in_comment = bool(prev & 1) if prev >= 0 else False
        depth = (prev >> 1) if prev >= 0 else 0
        at = (lambda i: u16(text, i)) if any(ord(c) > 0xFFFF for c in text) else (lambda i: i)
        formats = {}

        def paint(start, end, key):
            if end <= start:
                return
            if key not in formats:
                formats[key] = QTextCharFormat()
                formats[key].setForeground(QColor(self.colors[key]))
            self.setFormat(at(start), at(end) - at(start), formats[key])

        i, n = 0, len(text)
        while i < n:
            if in_comment:
                end = text.find("*/", i)
                if end < 0:
                    paint(i, n, "comment")
                    i = n
                else:
                    paint(i, end + 2, "comment")
                    in_comment = False
                    i = end + 2
                continue
            if text.startswith("/*", i):
                end = text.find("*/", i + 2)
                if end < 0:
                    paint(i, n, "comment")
                    in_comment = True
                    i = n
                else:
                    paint(i, end + 2, "comment")
                    i = end + 2
                continue
            ch = text[i]
            if ch in ('"', "'"):
                j = i + 1
                while j < n and text[j] != ch:
                    j += 2 if text[j] == "\\" and j + 1 < n else 1
                paint(i, min(n, j + 1), "value")
                i = min(n, j + 1)
                continue
            if ch in "{}":
                paint(i, i + 1, "punct")
                depth = depth + 1 if ch == "{" else max(0, depth - 1)
                i += 1
                continue
            if ch == "@":
                m = re.match(r"@[A-Za-z-]+", text[i:])
                if m:
                    paint(i, i + len(m[0]), "atrule")
                    i += len(m[0])
                    continue
            if text.startswith("!important", i):
                paint(i, i + 10, "atrule")
                i += 10
                continue
            if depth == 0:
                m = re.match(r"[^/{}'\"@]+", text[i:])
                if m:
                    seg = m[0]
                    paint(i, i + len(seg), "selector")
                    for pm in re.finditer(r"[,>+~]", seg):
                        paint(i + pm.start(), i + pm.end(), "punct")
                    i += len(seg)
                    continue
            else:
                if ch in ":;":
                    paint(i, i + 1, "punct")
                    i += 1
                    continue
                m = re.match(r"([ \t]*)([-A-Za-z_][-\w]*)([ \t]*:)", text[i:])
                if m:
                    pstart = i + len(m[1])
                    paint(pstart, pstart + len(m[2]), "prop")
                    paint(i + len(m[0]) - 1, i + len(m[0]), "punct")
                    i += len(m[0])
                    continue
                m = re.match(r"[^;{}'\"/!]+", text[i:])
                if m:
                    paint(i, i + len(m[0]), "css_val")
                    i += len(m[0])
                    continue
            i += 1
        self.setCurrentBlockState((depth << 1) | (1 if in_comment else 0))
