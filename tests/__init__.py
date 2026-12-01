"""Preparación compartida por el lanzador y los procesos de trabajo."""
import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# MuPDF intenta cargar módulos opcionales que el motor y el .exe excluyen.
for _unused in ("pymupdf.layout", "pymupdf4llm"):
    sys.modules.setdefault(_unused, None)
