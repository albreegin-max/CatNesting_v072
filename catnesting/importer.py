"""Единая точка входа импорта: файл -> RawDrawing -> детали."""
from __future__ import annotations

import os

from .core.assemble import build_parts
from .core.model import ImportOptions, ImportResult, RawDrawing
from .formats.dxf_reader import DxfError, read_dxf
from .formats.svg_reader import SvgError, read_svg

ImportError_ = (DxfError, SvgError)


def read_drawing(path: str) -> RawDrawing:
    ext = os.path.splitext(path)[1].lower()
    if ext == ".dxf":
        return read_dxf(path)
    if ext == ".svg":
        return read_svg(path)
    raise ValueError(f"Неподдерживаемый формат «{ext}». Поддерживаются DXF и SVG.")


def import_file(path: str, options: ImportOptions | None = None) -> ImportResult:
    return build_parts(read_drawing(path), options)
