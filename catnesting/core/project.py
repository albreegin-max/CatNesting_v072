"""Проект: несколько файлов, позиции деталей, настройки листа."""
from __future__ import annotations

import dataclasses
import os
from dataclasses import dataclass

from .assemble import build_parts
from .model import ImportOptions, ImportResult, PartGroup, RawDrawing


@dataclass
class SheetSettings:
    width: float = 2800.0        # длина листа, мм
    height: float = 2070.0       # ширина листа, мм
    count: int = 0               # доступно листов; 0 — сколько потребуется
    margin: float = 10.0         # отступ от края листа, мм
    gap: float = 5.0             # расстояние между деталями, мм
    keep_texture: bool = True    # сохранять направление текстуры
    free_rotation: bool = False  # свободное вращение: программа сама подбирает углы
    tool_diameter: float = 0.0   # диаметр фрезы, мм (0 — не учитывать)
    resolution: float = 4.0      # шаг сетки поиска позиций, мм
    variants: int = 3            # число пробных вариантов раскладки
    workers: int = 0             # процессов для расчёта; 0 — по числу ядер процессора

    @property
    def eff_gap(self) -> float:
        """Минимальное расстояние между контурами: не меньше зазора и диаметра фрезы, но не менее 1 мм
        (при меньшем зазоре контуры нельзя надёжно развести, а на станке нужен рез)."""
        return max(self.gap, self.tool_diameter, 1.0)

    @property
    def usable_w(self) -> float:
        return self.width - 2 * self.margin

    @property
    def usable_h(self) -> float:
        return self.height - 2 * self.margin


class SourceFile:
    def __init__(self, raw: RawDrawing, layers: set | None):
        self.raw = raw
        self.layers = layers
        self.result: ImportResult | None = None
        self.removed: set = set()
        self.state: dict = {}

    @property
    def name(self) -> str:
        return os.path.basename(self.raw.path)

    def capture(self):
        if self.result:
            for g in self.result.groups:
                self.state[g.sample.signature()] = (g.qty, g.enabled, g.rotation, g.grain)


class Project:
    def __init__(self):
        self.files: list[SourceFile] = []
        self.settings = SheetSettings()
        self.options = ImportOptions()

    # ---------------------------------------------------------------- файлы
    def add_raw(self, raw: RawDrawing, layers: set | None = None) -> SourceFile:
        sf = SourceFile(raw, layers)
        self._build(sf)
        self.files.append(sf)
        return sf

    def _build(self, sf: SourceFile):
        opts = dataclasses.replace(self.options, layers=sf.layers)
        res = build_parts(sf.raw, opts)
        groups = []
        for g in res.groups:
            sig = g.sample.signature()
            if sig in sf.removed:
                continue
            if sig in sf.state:
                g.qty, g.enabled, g.rotation, g.grain = sf.state[sig]
            g.source = sf.name
            groups.append(g)
        res.groups = groups
        sf.result = res

    def rebuild(self):
        for sf in self.files:
            sf.capture()
            self._build(sf)

    def remove_file(self, index: int):
        del self.files[index]

    def remove_group(self, group: PartGroup):
        for sf in self.files:
            if group in sf.result.groups:
                sf.removed.add(group.sample.signature())
                sf.result.groups.remove(group)
                return

    def entries(self) -> list[tuple[SourceFile, PartGroup]]:
        return [(sf, g) for sf in self.files for g in sf.result.groups]
