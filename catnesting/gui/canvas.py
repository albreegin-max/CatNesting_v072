"""Рабочая область: показ деталей и раскладки, выбор деталей (Shift — несколько),
ось вращения, поворот через меню и клавишей Пробел, сдвиг стрелками, отмена правок."""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import (QAction, QActionGroup, QBrush, QColor, QKeySequence, QPainter, QPainterPath, QPen,
                           QPolygonF, QTransform)
from PySide6.QtWidgets import (QGraphicsItem, QGraphicsPathItem, QGraphicsRectItem, QGraphicsScene,
                               QGraphicsSimpleTextItem, QGraphicsView, QInputDialog, QMenu, QStyle,
                               QStyleOptionGraphicsItem)
from scipy.spatial import cKDTree

from ..core.geometry import apply_mat, mat_rotate, mat_translate
from ..core.model import Part, PartGroup
from ..nesting.engine import _densify, _in_solid


def _palette(i: int) -> QColor:
    c = QColor()
    c.setHsv((i * 47) % 360, 110, 235)
    return c


# ----------------------------------------------------- построение путей (один раз на деталь)
def _decimate(poly: np.ndarray, step: float = 0.25) -> np.ndarray:
    """Для показа: убираем лишние точки (шаг не менее step мм) — на экране разницы не видно, рисуется быстрее."""
    if len(poly) < 40:
        return poly
    d = np.hypot(*np.diff(np.vstack([poly, poly[:1]]), axis=0).T)
    cs = np.concatenate([[0.0], np.cumsum(d)])[:-1]
    idx = np.unique(np.searchsorted(cs, np.arange(0.0, cs[-1], step)))
    return poly[idx] if len(idx) >= 3 else poly


def _poly_path(path: QPainterPath, pts, closed=True):
    poly = QPolygonF([QPointF(float(x), -float(y)) for x, y in pts])
    path.addPolygon(poly)
    if closed:
        path.closeSubpath()


_QCACHE: dict = {}
_DCACHE: dict = {}


def part_paths(part: Part):
    """(контур с отверстиями, гравировка) в координатах детали, Y перевёрнут для сцены. Кэшируется."""
    cached = _QCACHE.get(id(part))       # не храним Qt-объекты в самой детали: её нужно уметь передавать в процессы
    if cached is not None and cached[0] is part:
        return cached[1:]
    outline = QPainterPath()
    outline.setFillRule(Qt.OddEvenFill)
    for lp in [part.outer] + list(part.holes):
        _poly_path(outline, _decimate(lp.polygon))
    extras = QPainterPath()
    for segs, closed in part.extras:
        pts = []
        for s in segs:
            f = s.flatten(0.15)
            pts.extend(f if not pts else f[1:])
        if len(pts) >= 2:
            sub = QPainterPath()
            _poly_path(sub, _decimate(np.array(pts), 0.2), closed)
            extras.addPath(sub)
    _QCACHE[id(part)] = (part, outline, extras)
    return outline, extras


def scene_transform(m: np.ndarray) -> QTransform:
    """Матрица детали (Y вверх) -> преобразование для путей с перевёрнутым Y."""
    return QTransform(m[0, 0], -m[1, 0], -m[0, 1], m[1, 1], m[0, 2], -m[1, 2])


def _dense_local(part: Part) -> np.ndarray:
    c = _DCACHE.get(id(part))
    if c is None or c[0] is not part:
        c = (part, np.vstack([_densify(lp.polygon, 0.7) for lp in [part.outer] + list(part.holes)]))
        _DCACHE[id(part)] = c
    return c[1]


class PartItem(QGraphicsPathItem):
    def __init__(self, part: Part, group_index: int, path: QPainterPath):
        super().__init__(path)
        self.part = part
        self.group_index = group_index
        self.setFlag(QGraphicsItem.ItemIsSelectable, True)
        self.setAcceptHoverEvents(True)
        self.setToolTip(f"{part.name}\n{part.width:.2f} × {part.height:.2f} мм\n"
                        f"Площадь: {part.area:,.1f} мм²".replace(",", " "))


class SheetItem(QGraphicsPathItem):
    """Деталь на листе: выбирается, подсвечивается рамкой выбора."""

    def __init__(self, idx: int, placed, path: QPainterPath):
        super().__init__(path)
        self.idx = idx
        self.placed = placed
        self.group_index = placed.group_index
        self.extras_item: QGraphicsPathItem | None = None
        self.label: QGraphicsSimpleTextItem | None = None
        self.setFlag(QGraphicsItem.ItemIsSelectable, True)

    def paint(self, painter, option, widget=None):
        opt = QStyleOptionGraphicsItem(option)
        opt.state &= ~QStyle.State_Selected
        super().paint(painter, opt, widget)
        if self.isSelected():
            pen = QPen(QColor(20, 110, 255))
            pen.setCosmetic(True)
            pen.setWidthF(3.0)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            painter.drawPath(self.path())


class Canvas(QGraphicsView):
    group_clicked = Signal(int)
    edited = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setResizeAnchor(QGraphicsView.AnchorUnderMouse)
        self.setBackgroundBrush(QBrush(QColor(250, 250, 250)))
        self.setViewportUpdateMode(QGraphicsView.SmartViewportUpdate)
        self.setFocusPolicy(Qt.StrongFocus)
        self._groups: list[PartGroup] = []
        self._labels_on = True
        self._labels: list[QGraphicsSimpleTextItem] = []
        self._items: list[QGraphicsPathItem] = []
        # правка раскладки
        self._sheet = None
        self._need = 5.0
        self._sitems: list[SheetItem] = []
        self._undo: list = []
        self._bad: set[int] = set()
        self.pivot_mode = "each"          # each / selection / corner / point
        self.pivot_point = None           # (x, y) мм, если mode == point
        self._pick_pivot = False
        self._marker: QGraphicsPathItem | None = None
        self._scene.selectionChanged.connect(self._on_selection)

    # ------------------------------------------------------------ показ деталей
    def show_groups(self, groups: list[PartGroup]):
        self._groups = groups
        self._sheet = None
        self._reset_scene()
        for gi, g in enumerate(groups):
            for part in g.parts:
                outline, extras = part_paths(part)
                item = PartItem(part, gi, outline)
                if not extras.isEmpty():
                    ch = QGraphicsPathItem(extras, item)
                    self._style_extras(ch)
                self._scene.addItem(item)
                self._items.append(item)
                b = part.bbox
                self._add_label(str(gi + 1), (b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
        self.refresh_styles()
        self.fit_all()

    def _reset_scene(self):
        self._scene.clear()
        self._labels.clear()
        self._items.clear()
        self._sitems = []
        self._undo = []
        self._bad = set()
        self._marker = None

    @staticmethod
    def _style_extras(ch: QGraphicsPathItem):
        pen = QPen(QColor(60, 60, 60, 210))
        pen.setCosmetic(True)
        pen.setWidthF(0.8)
        ch.setPen(pen)
        ch.setBrush(Qt.NoBrush)
        ch.setAcceptedMouseButtons(Qt.NoButton)

    def _add_label(self, text, x, y):
        lab = QGraphicsSimpleTextItem(text)
        lab.setFlag(QGraphicsItem.ItemIgnoresTransformations, True)
        lab.setPos(x, -y)
        lab.setVisible(self._labels_on)
        lab.setAcceptedMouseButtons(Qt.NoButton)
        self._scene.addItem(lab)
        self._labels.append(lab)
        return lab

    def set_theme_colors(self, rgb: tuple):
        self.setBackgroundBrush(QBrush(QColor(*rgb)))

    # ------------------------------------------------------------ показ листа
    def show_sheet(self, sheet, need: float = 5.0):
        self._groups = []
        self._reset_scene()
        self._sheet = sheet
        self._need = need
        sheet_rect = QGraphicsRectItem(0, -sheet.height, sheet.width, sheet.height)
        pen = QPen(QColor(30, 30, 30))
        pen.setCosmetic(True)
        pen.setWidthF(2.0)
        sheet_rect.setPen(pen)
        sheet_rect.setBrush(QBrush(QColor(255, 255, 255)))
        sheet_rect.setZValue(-2)
        sheet_rect.setAcceptedMouseButtons(Qt.NoButton)
        self._scene.addItem(sheet_rect)
        m = sheet.margin
        if m > 0:
            inner = QGraphicsRectItem(m, -(sheet.height - m), sheet.width - 2 * m, sheet.height - 2 * m)
            ip = QPen(QColor(150, 150, 150))
            ip.setCosmetic(True)
            ip.setStyle(Qt.DashLine)
            inner.setPen(ip)
            inner.setBrush(Qt.NoBrush)
            inner.setZValue(-1)
            inner.setAcceptedMouseButtons(Qt.NoButton)
            self._scene.addItem(inner)
        for k, p in enumerate(sheet.placed):
            outline, extras = part_paths(p.part)
            tr = scene_transform(p.matrix)
            item = SheetItem(k, p, tr.map(outline))
            pp = QPen(QColor(40, 40, 40))
            pp.setCosmetic(True)
            pp.setWidthF(1.2)
            item.setPen(pp)
            item.setBrush(QBrush(_palette(p.group_index)))
            item.setToolTip(f"Позиция {p.group_index + 1}: {p.group.name}\n"
                            f"{p.part.width:.1f} × {p.part.height:.1f} мм")
            if not extras.isEmpty():
                ch = QGraphicsPathItem(tr.map(extras), item)
                self._style_extras(ch)
                item.extras_item = ch
            self._scene.addItem(item)
            self._items.append(item)
            self._sitems.append(item)
            b = p.bbox
            item.label = self._add_label(str(p.group_index + 1), (b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
        self.fit_all()

    # ------------------------------------------------------------ стили
    def refresh_styles(self):
        if not self._groups:
            return
        for it in self._items:
            g = self._groups[it.group_index]
            pen = QPen(QColor(40, 40, 40) if g.enabled else QColor(150, 150, 150))
            pen.setCosmetic(True)
            pen.setWidthF(1.2)
            if not g.enabled:
                pen.setStyle(Qt.DashLine)
            it.setPen(pen)
            col = _palette(it.group_index) if g.enabled else QColor(225, 225, 225)
            it.setBrush(QBrush(col))

    def set_labels_visible(self, on: bool):
        self._labels_on = on
        for lab in self._labels:
            lab.setVisible(on)

    def select_group(self, gi: int):
        if not self._groups:
            return
        self._scene.blockSignals(True)
        for it in self._items:
            it.setSelected(it.group_index == gi)
        self._scene.blockSignals(False)
        self.viewport().update()

    def _on_selection(self):
        if self._sheet is not None:
            return
        sel = self._scene.selectedItems()
        if sel and isinstance(sel[0], PartItem):
            self.group_clicked.emit(sel[0].group_index)

    def fit_all(self):
        rect = self._scene.itemsBoundingRect()
        if rect.isNull():
            return
        m = max(rect.width(), rect.height()) * 0.05 + 5
        self._scene.setSceneRect(rect.adjusted(-m * 20, -m * 20, m * 20, m * 20))
        self.fitInView(rect.adjusted(-m, -m, m, m), Qt.KeepAspectRatio)

    def wheelEvent(self, e):
        factor = 1.2 if e.angleDelta().y() > 0 else 1 / 1.2
        self.scale(factor, factor)

    # ------------------------------------------------------------ правка раскладки
    def has_sheet(self) -> bool:
        return self._sheet is not None

    def selected_indices(self) -> list[int]:
        return sorted(it.idx for it in self._sitems if it.isSelected())

    def select_all(self):
        for it in self._sitems:
            it.setSelected(True)

    def clear_selection(self):
        self._scene.clearSelection()

    def _snapshot(self, ids):
        return [(i, self._sheet.placed[i].matrix.copy(), self._sheet.placed[i].angle,
                 self._sheet.placed[i].bbox) for i in ids]

    def _restore(self, snap):
        for i, m, a, bb in snap:
            p = self._sheet.placed[i]
            p.matrix, p.angle, p.bbox = m, a, bb
            self._refresh_item(i)

    def _refresh_item(self, i: int):
        it = self._sitems[i]
        p = it.placed
        outline, extras = part_paths(p.part)
        tr = scene_transform(p.matrix)
        it.setPath(tr.map(outline))
        if it.extras_item is not None:
            it.extras_item.setPath(tr.map(extras))
        b = p.bbox
        it.label.setPos((b[0] + b[2]) / 2, -(b[1] + b[3]) / 2)

    def _new_bbox(self, p) -> tuple:
        poly = apply_mat(p.matrix, p.part.outer.polygon)
        mn, mx = poly.min(axis=0), poly.max(axis=0)
        return (float(mn[0]), float(mn[1]), float(mx[0]), float(mx[1]))

    def _apply(self, ids, mats: dict, dangle: float, what: str):
        if not ids:
            return
        self._undo.append(self._snapshot(ids))
        del self._undo[:-50]
        for i in ids:
            p = self._sheet.placed[i]
            p.matrix = mats[i] @ p.matrix
            p.angle = (p.angle + dangle) % 360.0
            p.bbox = self._new_bbox(p)
            self._refresh_item(i)
        self._recheck(set(ids))
        n = len(self._bad)
        msg = f"{what}: деталей {len(ids)}."
        msg += f" Внимание: конфликтов с соседями или краем листа — {n} (подсвечены красным)." if n else " Конфликтов нет."
        self.edited.emit(msg)

    def undo(self):
        if not self._undo or self._sheet is None:
            return
        snap = self._undo.pop()
        self._restore(snap)
        self._recheck({i for i, *_ in snap})
        self.edited.emit("Правка отменена.")

    # --- ось вращения
    def _pivot_for(self, ids, i):
        sel = np.array([self._sheet.placed[k].bbox for k in ids])
        if self.pivot_mode == "each":
            b = self._sheet.placed[i].bbox
            return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)
        if self.pivot_mode == "selection":
            return ((sel[:, 0].min() + sel[:, 2].max()) / 2, (sel[:, 1].min() + sel[:, 3].max()) / 2)
        if self.pivot_mode == "corner":
            return (float(sel[:, 0].min()), float(sel[:, 1].min()))
        return self.pivot_point or (self._sheet.width / 2, self._sheet.height / 2)

    def rotate_selected(self, deg: float):
        if self._sheet is None:
            return
        ids = self.selected_indices()
        if not ids:
            self.edited.emit("Сначала выберите детали (щелчок, Shift+щелчок — несколько).")
            return
        r = mat_rotate(math.radians(deg))
        mats = {}
        for i in ids:
            px, py = self._pivot_for(ids, i)
            mats[i] = mat_translate(px, py) @ r @ mat_translate(-px, -py)
        self._apply(ids, mats, deg, f"Поворот на {deg:g}°")

    def move_selected(self, dx: float, dy: float):
        if self._sheet is None:
            return
        ids = self.selected_indices()
        if ids:
            m = mat_translate(dx, dy)
            self._apply(ids, {i: m for i in ids}, 0.0, f"Сдвиг на {dx:g}; {dy:g} мм")

    # --- проверка конфликтов
    def _world_pts(self, i):
        p = self._sheet.placed[i]
        return apply_mat(p.matrix, _dense_local(p.part))

    def _loops_world(self, i):
        p = self._sheet.placed[i]
        return [apply_mat(p.matrix, lp.polygon) for lp in [p.part.outer] + list(p.part.holes)]

    def _conflicts_of(self, i) -> bool:
        sh = self._sheet
        a = sh.placed[i]
        bb = a.bbox
        eps = 0.01
        if (bb[0] < sh.margin - eps or bb[1] < sh.margin - eps or
                bb[2] > sh.width - sh.margin + eps or bb[3] > sh.height - sh.margin + eps):
            return True
        need = self._need
        pts_a = None
        la = None
        for j, b in enumerate(sh.placed):
            if j == i:
                continue
            c = b.bbox
            if c[0] > bb[2] + need or c[2] < bb[0] - need or c[1] > bb[3] + need or c[3] < bb[1] - need:
                continue
            if pts_a is None:
                pts_a = self._world_pts(i)
                la = self._loops_world(i)
            d, _ = cKDTree(self._world_pts(j)).query(pts_a)
            if float(d.min()) < need - 0.2:
                return True
            lb = self._loops_world(j)
            if _in_solid(la[0][0], lb) or _in_solid(lb[0][0], la):
                return True
        return False

    def _recheck(self, moved: set):
        todo = set(moved) | set(self._bad)
        for i in todo:
            bad = self._conflicts_of(i)
            (self._bad.add if bad else self._bad.discard)(i)
            it = self._sitems[i]
            pen = QPen(QColor(230, 30, 30) if bad else QColor(40, 40, 40))
            pen.setCosmetic(True)
            pen.setWidthF(2.4 if bad else 1.2)
            it.setPen(pen)

    # --- маркер оси
    def _update_marker(self):
        if self._marker is not None:
            self._scene.removeItem(self._marker)
            self._marker = None
        if self.pivot_mode == "point" and self.pivot_point is not None and self._sheet is not None:
            path = QPainterPath()
            path.moveTo(-9, 0)
            path.lineTo(9, 0)
            path.moveTo(0, -9)
            path.lineTo(0, 9)
            path.addEllipse(QPointF(0, 0), 5, 5)
            mk = QGraphicsPathItem(path)
            pen = QPen(QColor(230, 30, 30))
            pen.setWidthF(2.0)
            mk.setPen(pen)
            mk.setFlag(QGraphicsItem.ItemIgnoresTransformations, True)
            mk.setPos(self.pivot_point[0], -self.pivot_point[1])
            mk.setZValue(50)
            mk.setAcceptedMouseButtons(Qt.NoButton)
            self._scene.addItem(mk)
            self._marker = mk

    def set_pivot_mode(self, mode: str):
        self.pivot_mode = mode
        if mode == "point":
            self._pick_pivot = True
            self.edited.emit("Ось вращения: щёлкните по листу, куда её поставить (Esc — отмена).")
            self.viewport().setCursor(Qt.CrossCursor)
        else:
            self._pick_pivot = False
            self.viewport().unsetCursor()
            names = {"each": "центр каждой детали", "selection": "центр выделения",
                     "corner": "левый нижний угол выделения"}
            self.edited.emit(f"Ось вращения: {names[mode]}.")
        self._update_marker()

    # --- события
    def mousePressEvent(self, e):
        self.setFocus()
        if self._sheet is not None and e.button() == Qt.LeftButton:
            if self._pick_pivot:
                sp = self.mapToScene(e.position().toPoint())
                self.pivot_point = (sp.x(), -sp.y())
                self._pick_pivot = False
                self.viewport().unsetCursor()
                self._update_marker()
                self.edited.emit(f"Ось вращения: точка {sp.x():.1f}; {-sp.y():.1f} мм.")
                return
            if e.modifiers() & Qt.ShiftModifier:
                it = self.itemAt(e.position().toPoint())
                while it is not None and not isinstance(it, SheetItem):
                    it = it.parentItem()
                if isinstance(it, SheetItem):
                    it.setSelected(not it.isSelected())
                    return
        super().mousePressEvent(e)

    def keyPressEvent(self, e):
        if self._sheet is None:
            return super().keyPressEvent(e)
        k, mods = e.key(), e.modifiers()
        if k == Qt.Key_Space:
            self.rotate_selected(-90.0 if mods & Qt.ShiftModifier else 90.0)
        elif k == Qt.Key_Escape:
            self._pick_pivot = False
            self.viewport().unsetCursor()
            self.clear_selection()
        elif k == Qt.Key_A and mods & Qt.ControlModifier:
            self.select_all()
        elif k == Qt.Key_Z and mods & Qt.ControlModifier:
            self.undo()
        elif k in (Qt.Key_Left, Qt.Key_Right, Qt.Key_Up, Qt.Key_Down):
            st = 10.0 if mods & Qt.ShiftModifier else (0.1 if mods & Qt.ControlModifier else 1.0)
            dx = {Qt.Key_Left: -st, Qt.Key_Right: st}.get(k, 0.0)
            dy = {Qt.Key_Up: st, Qt.Key_Down: -st}.get(k, 0.0)
            self.move_selected(dx, dy)
        else:
            super().keyPressEvent(e)

    def contextMenuEvent(self, e):
        if self._sheet is None:
            return
        menu = QMenu(self)
        has_sel = bool(self.selected_indices())
        a = menu.addAction("Выделить всё\tCtrl+A")
        a.triggered.connect(self.select_all)
        a = menu.addAction("Снять выделение\tEsc")
        a.triggered.connect(self.clear_selection)
        menu.addSeparator()
        ax = menu.addMenu("Ось вращения")
        grp = QActionGroup(ax)
        for mode, text in (("each", "Центр каждой детали"), ("selection", "Центр выделенных деталей"),
                           ("corner", "Левый нижний угол выделения"), ("point", "Своя точка на листе…")):
            act = QAction(text, ax)
            act.setCheckable(True)
            act.setChecked(self.pivot_mode == mode)
            act.triggered.connect(lambda _c=False, m=mode: self.set_pivot_mode(m))
            grp.addAction(act)
            ax.addAction(act)
        menu.addSeparator()
        for text, deg in (("Повернуть на 90° против часовой\tПробел", 90.0),
                          ("Повернуть на 90° по часовой\tShift+Пробел", -90.0),
                          ("Повернуть на 180°", 180.0)):
            act = menu.addAction(text)
            act.setEnabled(has_sel)
            act.triggered.connect(lambda _c=False, d=deg: self.rotate_selected(d))
        act = menu.addAction("Повернуть на угол…")
        act.setEnabled(has_sel)
        act.triggered.connect(self._ask_angle)
        menu.addSeparator()
        act = menu.addAction("Отменить правку\tCtrl+Z")
        act.setEnabled(bool(self._undo))
        act.triggered.connect(self.undo)
        hint = menu.addAction("Сдвиг: стрелки (Shift — 10 мм, Ctrl — 0,1 мм)")
        hint.setEnabled(False)
        menu.exec(e.globalPos())

    def _ask_angle(self):
        v, ok = QInputDialog.getDouble(self, "Поворот", "Угол, градусов (против часовой):", 15.0, -360.0, 360.0, 2)
        if ok and abs(v) > 1e-9:
            self.rotate_selected(v)
