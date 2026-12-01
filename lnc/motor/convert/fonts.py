"""Fuentes empaquetadas y reducción a los caracteres usados por el EPUB."""

import html
import logging

from lnc import ROOT


logger = logging.getLogger("convert")


# tipografías libres (OFL) en la carpeta fonts; Liberation Serif se parece a Times New Roman
FONTS = {"Literata": "literata", "Bitter": "bitter", "Liberation Serif": "liberation"}
FONT_DIR = ROOT / "fonts"  # en el .exe, junto a los módulos (--add-data fonts;fonts)



HEADING_FONTS = {"Eagle Lake": "eaglelake.ttf"}  # fuentes de títulos libres (OFL) en la carpeta fonts
HEADING_FONT_CHOICES = ["La del texto"] + list(HEADING_FONTS)

def _needed_chars(texts):
    """Caracteres que debe conservar una fuente reducida: el texto de las páginas, sus mayúsculas y minúsculas
    (CSS text-transform y versalitas), ASCII visible y la puntuación que usa el libro."""
    chars = set("«»—–…¡¿“”‘’\u00a0") | {chr(c) for c in range(0x20, 0x7f)}
    for text in texts:
        chars.update(html.unescape(text))
    return chars | {c for ch in list(chars) for c in ch.upper() + ch.lower()}


def _subset_font(data, chars):
    """Fuente reducida a los glifos de chars con fontTools (el pyftsubset de Google Fonts): guarda interletraje y
    ligaduras (GPOS, GSUB y la tabla kern, la que leen Kindle y Adobe). Si falla, pierde un carácter o no pesa
    menos, la entera: el EPUB sale igual, solo más grande."""
    import io
    import logging

    logging.getLogger("fontTools").setLevel(logging.ERROR)  # «FFTM NOT subset» en cada libro llenaba el registro
    try:
        from fontTools import subset  # dentro: sin fontTools en el .exe, fuentes enteras en vez de sin EPUB
        from fontTools.ttLib import TTFont

        options = subset.Options()
        options.layout_features, options.name_IDs, options.name_languages = ["*"], ["*"], ["*"]
        options.legacy_kern, options.notdef_outline = True, True
        font = TTFont(io.BytesIO(data))
        cmap = font.getBestCmap() or {}
        subsetter = subset.Subsetter(options)
        subsetter.populate(unicodes=[ord(ch) for ch in chars])
        subsetter.subset(font)
        out = io.BytesIO()
        font.save(out)
        reduced = out.getvalue()
        if len(reduced) >= len(data):
            raise ValueError("el resultado no pesa menos")
        kept = TTFont(io.BytesIO(reduced)).getBestCmap() or {}
        lost = next((ch for ch in chars if ord(ch) in cmap and ord(ch) not in kept), None)
        if lost:
            raise ValueError(f"la fuente reducida pierde {lost!r}")
        return reduced
    except Exception as e:  # fuente propia rara: mejor entera que sin EPUB
        logger.info("Fuente sin reducir (%s bytes): %s", len(data), e)
        return data


