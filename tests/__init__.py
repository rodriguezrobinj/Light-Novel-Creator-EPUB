"""Preparación compartida por el lanzador y los procesos de trabajo."""
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
# offscreen no ve las fuentes del sistema: sin ninguna, «Segoe UI» salía de la que hubiera registrado otra prueba
# (las de un EPUB abierto en el editor) y los anchos de la interfaz dependían del orden de las pruebas. Las de
# fonts/ y no las de Windows: FreeType deja abierto cada archivo y con cientos se acaban los descriptores
os.environ.setdefault("QT_QPA_FONTDIR", str(REPO_ROOT / "fonts"))

# MuPDF intenta cargar módulos opcionales que el motor y el .exe excluyen.
for _unused in ("pymupdf.layout", "pymupdf4llm"):
    sys.modules.setdefault(_unused, None)
