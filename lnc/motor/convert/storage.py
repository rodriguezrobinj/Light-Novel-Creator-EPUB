"""Límites de lectura, codificación XML y rutas para la escritura parcial."""

import re


MAX_ZIP_ENTRY_BYTES = 300 * 1024 * 1024   # 300 MB límite por entrada de zip
MAX_ZIP_TOTAL_BYTES = 1024 * 1024 * 1024  # 1 GB límite total descomprimido
MAX_IMAGE_PIXELS = 75_000_000             # píxeles máximos para proteger contra bombas de imagen


def decode_xml(raw):
    """Decodifica texto XML (XHTML, OPF, NCX): respeta el BOM (utf-8/utf-16), la declaración
    XML de encoding si existe, utf-8 si no, y cp1252 como último recurso."""
    if not raw:
        return ""
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig")
    m = re.search(rb"""<\?xml\b[^>]*\bencoding\s*=\s*["']([^"']+)["']""", raw[:1024], re.I)
    if m:
        enc = m.group(1).decode("ascii", "ignore").strip()
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            pass
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        pass
    return raw.decode("cp1252", "replace")


def xml_to_utf8(text):
    """Convierte texto XML a bytes en UTF-8 asegurando que la declaración encoding diga utf-8."""
    if isinstance(text, str):
        text = re.sub(r"""(<\?xml\b[^>]*\bencoding\s*=\s*)["'][^"']+["']""", r'\1"utf-8"', text, count=1, flags=re.I)
        return text.encode("utf-8")
    return text



def partial_path(out_path):
    """Nombre del archivo a medio escribir: write_epub y write_pdf escriben ahí y renombran al acabar; la ventana lo
    borra si se cierra o se cancela antes."""
    return f"{out_path}.tmp"


