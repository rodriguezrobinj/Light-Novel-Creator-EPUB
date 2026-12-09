"""Imágenes y otros objetos de la hoja."""

import html
from pathlib import Path

from PySide6.QtCore import QBuffer, Qt, QUrl
from PySide6.QtGui import QColor, QFont, QFontMetrics, QImage, QPainter, QTextDocument, QTextImageFormat

from lnc.motor import convert
from lnc.util import sidefiles

from .formats import ICON, OBJECT, THUMB


IMAGES = None  # carpeta de las imágenes nuevas ([Imagen nombre]); TextEditor pone la del programa (app.IMAGES)
PICTURE_FILES = (".jpg", ".jpeg", ".png", ".webp")  # archivos copiados en el Explorador que se pegan como imagen


def _symbol(text, color, height=28, width=420):
    """Imagen con el texto de un separador ("* * *", "☆"): en la hoja va como un objeto que no se edita."""
    font = QFont("Segoe UI", 14)
    # «◇» × 42 (Oukoku 4): letra menor hasta caber; la imagen encogida perdía los trazos finos
    while QFontMetrics(font).horizontalAdvance(text) + 8 > width and font.pointSizeF() > 4:
        font.setPointSizeF(font.pointSizeF() - 0.5)
    metrics = QFontMetrics(font)
    image = QImage(max(metrics.horizontalAdvance(text) + 8, 16), height, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setFont(font)
    painter.setPen(QColor(color))
    painter.drawText(image.rect(), Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    return image


def _object_size(picture, justify=False):
    """(ancho, alto) en px de la miniatura de una imagen en la hoja (justificada: todo el ancho de la hoja)."""
    w, h = max(picture.width(), 1), max(picture.height(), 1)
    scale = (420 / w) if justify else min(1.0, THUMB / h, 420 / w)
    return picture.width() * scale, picture.height() * scale


def _insert_object(cursor, kind, n, pictures, color, justify=False):
    """[Ilustración N] / [Separador N] / [Imagen nombre]: su imagen (o el texto del separador, o la marca si falta)
    como objeto."""
    if kind in ("Imagen", "Separador") and isinstance(n, str) and n not in pictures and IMAGES:  # borrador de otra sesión: la imagen está en su archivo
        pictures[n] = QImage(str(Path(IMAGES) / n))
    picture = pictures.get(n)
    if not isinstance(picture, QImage) or picture.isNull():
        picture = _symbol(picture if isinstance(picture, str) and picture else f"[{kind} {n}]", color)
    name = f"bloque:{n}"
    cursor.document().addResource(QTextDocument.ResourceType.ImageResource, QUrl(name), picture)
    f = QTextImageFormat()
    f.setName(name)
    width, height = _object_size(picture, justify and kind in ("Ilustración", "Imagen"))
    f.setWidth(width)
    f.setHeight(height)
    f.setProperty(OBJECT, f"{kind} {n}")
    cursor.insertImage(f)


def _insert_title(cursor, picture, text, k):
    """El dibujo de un título como objeto del ancho de la hoja; ICON guarda su texto para dump."""
    name = f"titulo:{k}"
    cursor.document().addResource(QTextDocument.ResourceType.ImageResource, QUrl(name), picture)
    f = QTextImageFormat()
    f.setName(name)
    scale = min(1.0, 420 / max(picture.width(), 1))
    f.setWidth(picture.width() * scale)
    f.setHeight(picture.height() * scale)
    f.setProperty(ICON, text)
    f.setToolTip(html.unescape(convert.TAGS.sub("", text)))
    cursor.insertImage(f)


def object_image(doc, n):
    """Imagen de la ilustración o separador n (número o nombre) en la hoja doc: su recurso (_insert_object) o, si
    no llegó a cargarse (un borrador sin ella), la de Sheet.pictures, que queda como recurso. None si no hay."""
    url = QUrl(f"bloque:{n}")
    image = doc.resource(QTextDocument.ResourceType.ImageResource, url)
    if isinstance(image, QImage) and not image.isNull():
        return image
    sheet = doc.parent()
    pictures = getattr(sheet, "pictures", {})
    picture = pictures.get(int(n) if str(n).isdigit() else n)
    if picture is None and not str(n).isdigit() and IMAGES:  # imagen nueva de otra sesión: en su archivo
        picture = QImage(str(Path(IMAGES) / str(n)))
    if isinstance(picture, str) and picture:  # separador escrito: su texto, como en la hoja
        picture = _symbol(picture, getattr(sheet, "color", "#888888"))
    if not isinstance(picture, QImage) or picture.isNull():
        return None
    doc.addResource(QTextDocument.ResourceType.ImageResource, url, picture)
    return picture


class PictureMixin:
    """Guarda imágenes y reconoce las del portapapeles."""

    def store_picture(self, data):
        """Guarda la imagen en IMAGES con el nombre de su contenido; devuelve el nombre de [Imagen nombre]."""
        name = Path(sidefiles.store_image(data, ".jpg", IMAGES)).name
        self.pictures[name] = QImage.fromData(data)
        return name

    def adopt(self, line):
        """[Ilustración k] o [Separador k] dibujado de otro capítulo (cortado allí, pegado aquí): su imagen como
        [Imagen nombre] o [Separador nombre]. Al aceptar, edit_section solo recupera los de su capítulo, y este se
        quedaba como un párrafo con ese texto."""
        img_align, img_tok, _ = convert.split_image_token(line)
        m = img_tok or convert.TOKEN.fullmatch(line)
        if not m or not self.foreign:
            return line
        found = self.foreign(int(m.group(2)))
        if not found:
            return line
        kind, data = found
        prefix = convert.IMAGE_ALIGNS.get(img_align, "") if kind != "break" else ""
        return f"{prefix}[{'Separador' if kind == 'break' else 'Imagen'} {self.store_picture(data)}]"

    @staticmethod
    def pasted_pictures(source):
        """Imágenes (JPEG) de lo pegado: archivos de imagen copiados en el Explorador, o una imagen (captura, «Copiar
        imagen» del navegador) si no trae texto. [] si no hay o no se pueden leer."""
        files = [url.toLocalFile() for url in source.urls() if url.isLocalFile()] if source.hasUrls() else []
        try:
            if files and all(f.lower().endswith(PICTURE_FILES) for f in files):
                return [convert.load_cover(f) for f in files]
            if source.hasImage():
                buffer = QBuffer()
                buffer.open(QBuffer.OpenModeFlag.WriteOnly)
                QImage(source.imageData()).save(buffer, "PNG")  # PNG siempre está en Qt; JPEG lo hace MuPDF
                return [convert.to_jpeg(bytes(buffer.data()))]
        except ValueError:
            pass
        return []
