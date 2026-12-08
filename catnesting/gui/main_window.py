"""Главное окно CatNesting: файлы, позиции, настройки листа, раскладка и просмотр."""
from __future__ import annotations

import os
import sys
import traceback

from PySide6.QtCore import QSettings, Qt, QThread, Signal
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (QSizePolicy, QToolButton, QApplication, QCheckBox, QComboBox, QDialog,
                               QDialogButtonBox, QDoubleSpinBox, QFileDialog,
                               QFormLayout, QGroupBox, QHBoxLayout, QHeaderView,
                               QLabel, QListWidget, QListWidgetItem, QMainWindow,
                               QMessageBox, QProgressBar, QPushButton,
                               QScrollArea, QSpinBox, QSplitter, QTableWidget,
                               QTableWidgetItem, QTextEdit, QToolBar,
                               QVBoxLayout, QWidget)

from .. import APP_NAME, __version__
from ..core.model import ImportOptions
from ..core.project import Project, SheetSettings
from ..importer import read_drawing
from ..nesting.engine import nest, verify_result
from .canvas import Canvas
from .theme import apply_theme

THEME_NAMES = {"auto": "как в системе", "dark": "тёмная", "light": "светлая"}
THEME_ORDER = ["auto", "dark", "light"]

TEXTS = {
    "roast": {
        "add_files": "Захреначь ещё!", "add_folder": "Захреначь папку!",
        "rm_file": "Выкинь файл", "rm_pos": "Выкинь позицию",
        "all_on": "Все в бой", "all_off": "Все по домам",
        "run": "▶  ХРЕНАЧЬ РАСКЛАДКУ!", "run_tb": "▶ Хреначь раскладку!", "busy": "Хреначу…",
        "stop": "Хватит!", "stop_tb": "Хватит!",
        "dxf": "Слить в DXF", "svg": "Слить в SVG",
        "files_title": "Что будем кромсать", "parts_title": "Жертвы раскроя",
        "drop_hint": "⇩  Бросай сюда DXF/SVG или целую папку — не стесняйся",
        "status_start": "Кидай файлы DXF/SVG или папку — прямо в окно, не стесняйся",
        "status_run": "Хреначу раскладку…", "status_done": "Готово. Больше в лист не влезет.",
        "status_added": "Захреначено файлов: {n}",
        "no_parts": "Нечего хреначить: добавь файлы и проверь галочки и количество.",
        "pick_file": "Сначала ткни в файл в списке.", "pick_pos": "Сначала ткни в позицию в таблице.",
        "no_result": "Сначала нахреначь раскладку, потом сливай.",
        "saved": "Готово, унесло:",
        "tone": "Тон: прожарка",
    },
    "normal": {
        "add_files": "Добавить файлы", "add_folder": "Добавить папку",
        "rm_file": "Удалить файл", "rm_pos": "Удалить позицию",
        "all_on": "Все вкл.", "all_off": "Все выкл.",
        "run": "▶  ЗАПУСТИТЬ РАСКЛАДКУ", "run_tb": "▶ Запустить раскладку", "busy": "Идёт расчёт…",
        "stop": "Стоп", "stop_tb": "Остановить",
        "dxf": "Сохранить DXF", "svg": "Сохранить SVG",
        "files_title": "Файлы", "parts_title": "Позиции деталей",
        "drop_hint": "⇩  Перетащите сюда файлы DXF/SVG или целую папку из Проводника",
        "status_start": "Добавьте файлы DXF/SVG или папку с ними (можно перетащить в окно)",
        "status_run": "Раскладка…", "status_done": "Раскладка готова",
        "status_added": "Добавлено файлов: {n}",
        "no_parts": "Нет деталей для раскладки: добавьте файлы и проверьте галочки и количество.",
        "pick_file": "Выберите файл в списке «Файлы».", "pick_pos": "Выберите позицию в таблице.",
        "no_result": "Сначала выполните раскладку.",
        "saved": "Сохранено:",
        "tone": "Тон: деловой",
    },
}


def app_icon():
    """Иконка приложения (кот) из встроенных данных."""
    import base64
    from PySide6.QtGui import QIcon, QPixmap
    from .icon_data import PNG_B64
    pm = QPixmap()
    pm.loadFromData(base64.b64decode(PNG_B64))
    return QIcon(pm)


def roast_verdict(util: float) -> str:
    if util >= 85:
        return "Красавчик: станок будет доволен."
    if util >= 70:
        return "Нормально, но можно хреначить жёстче."
    return "Слабовато, листы плачут. Разреши вращение, сними текстуру или добавь вариантов."


COL_ON, COL_NUM, COL_NAME, COL_QTY, COL_W, COL_H, COL_AREA, COL_ROT, COL_GRAIN = range(9)
ROTATIONS = ["Запрещено", "0° / 180°", "Кратно 90°", "Свободное (авто)"]
ACCURACY = [("Быстро (6 мм)", 6.0), ("Нормально (4 мм)", 4.0), ("Точно (2,5 мм)", 2.5)]


class LayersDialog(QDialog):
    def __init__(self, name: str, layers: dict[str, int], parent=None):
        super().__init__(parent)
        self.setWindowTitle(f"Слои: {name}")
        lay = QVBoxLayout(self)
        lay.addWidget(QLabel("В файле несколько слоёв. Отметьте слои с деталями\n"
                             "(размерные линии, рамки и т.п. можно отключить):"))
        self.lst = QListWidget()
        for lname, cnt in sorted(layers.items()):
            it = QListWidgetItem(f"{lname}  ({cnt} объектов)")
            it.setData(Qt.UserRole, lname)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            it.setCheckState(Qt.Checked)
            self.lst.addItem(it)
        lay.addWidget(self.lst)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def selected(self) -> set[str]:
        return {self.lst.item(i).data(Qt.UserRole) for i in range(self.lst.count())
                if self.lst.item(i).checkState() == Qt.Checked}


class NestWorker(QThread):
    progress = Signal(float, str)
    done = Signal(object)
    failed = Signal(str)

    def __init__(self, groups, settings):
        super().__init__()
        self.groups = groups
        self.settings = settings
        self._cancel = False

    def cancel(self):
        self._cancel = True

    def run(self):
        try:
            results = nest(self.groups, self.settings,
                           lambda f, m: self.progress.emit(f, m), lambda: self._cancel)
            results[0].verify          # проверка лучшего варианта считается здесь, в фоне; остальных — при открытии
            self.done.emit(results)
        except InterruptedError:
            self.failed.emit("")
        except Exception:  # noqa: BLE001
            self.failed.emit(traceback.format_exc())


def _dspin(lo, hi, val, dec=1, step=1.0, suffix=" мм"):
    s = QDoubleSpinBox()
    s.setRange(lo, hi)
    s.setDecimals(dec)
    s.setSingleStep(step)
    s.setValue(val)
    s.setSuffix(suffix)
    s.setGroupSeparatorShown(False)
    return s


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APP_NAME} {__version__}")
        self.setWindowIcon(app_icon())
        self.resize(1500, 900)
        self.project = Project()
        self.entries: list = []
        self.results: list = []
        self.worker: NestWorker | None = None
        self._busy = False
        try:
            r = QSettings("CatNesting", "CatNesting").value("roast", True)
            self.roast = str(r).lower() in ("1", "true", "yes")
        except Exception:  # noqa: BLE001
            self.roast = True

        try:
            self.theme_mode = str(QSettings("CatNesting", "CatNesting").value("theme", "auto"))
        except Exception:  # noqa: BLE001
            self.theme_mode = "auto"
        if self.theme_mode not in THEME_ORDER:
            self.theme_mode = "auto"
        self._build_toolbar()
        split = QSplitter()
        split.setHandleWidth(12)
        split.setContentsMargins(12, 8, 12, 4)
        self.left = self._build_left()
        split.addWidget(self.left)
        split.addWidget(self._build_center())
        self.right = self._build_right()
        split.addWidget(self.right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setStretchFactor(2, 0)
        split.setSizes([620, 700, 330])
        self.setCentralWidget(split)
        # Принимает файлы всё окно; дочерние виджеты пропускают их наверх
        self.setAcceptDrops(True)
        for wdg in (self.canvas, self.canvas.viewport(), self.table, self.table.viewport(),
                    self.file_list, self.file_list.viewport(), self.report, self.report.viewport()):
            wdg.setAcceptDrops(False)
        self.progress = QProgressBar()
        self.progress.setMaximumWidth(260)
        self.progress.setVisible(False)
        self.statusBar().addPermanentWidget(self.progress)
        self.refresh_all()
        self._apply_theme()
        self._apply_texts()
        self.statusBar().showMessage(self.tx("status_start"))

    def _apply_theme(self):
        colors = apply_theme(QApplication.instance(), self.theme_mode)
        self.canvas.set_theme_colors(colors["canvas"])
        self._tune_selection(colors)
        self._ok_color, self._bad_color = colors["ok"], colors["bad"]
        self.act_theme.setText(f"Тема: {THEME_NAMES[self.theme_mode]}")
        if self.results:
            self._show_stats(self.results[max(0, self.cb_variant.currentIndex())])

    def _tune_selection(self, colors):
        """Выделенная строка — спокойная зелёная подложка, а не яркая полоса, сливающаяся с галочками."""
        from PySide6.QtGui import QColor, QPalette
        for wdg in (self.table, self.file_list):
            pal = wdg.palette()
            for grp in (QPalette.Active, QPalette.Inactive, QPalette.Disabled):
                pal.setColor(grp, QPalette.Highlight, QColor(colors["sel"]))
                pal.setColor(grp, QPalette.HighlightedText, QColor(colors["text"]))
            wdg.setPalette(pal)

    def cycle_theme(self):
        self.theme_mode = THEME_ORDER[(THEME_ORDER.index(self.theme_mode) + 1) % len(THEME_ORDER)]
        try:
            QSettings("CatNesting", "CatNesting").setValue("theme", self.theme_mode)
        except Exception:  # noqa: BLE001
            pass
        self._apply_theme()

    def tx(self, key: str) -> str:
        return TEXTS["roast" if self.roast else "normal"][key]

    def _apply_texts(self):
        t = self.tx
        self.act_add.setText(t("add_files"))
        self.act_folder.setText(t("add_folder"))
        self.act_run.setText(t("run_tb"))
        self.act_cancel.setText(t("stop_tb"))
        self.act_dxf.setText(t("dxf"))
        self.act_svg.setText(t("svg"))
        self.act_tone.setText(t("tone"))
        self.b_add.setText(t("add_files"))
        self.b_folder.setText(t("add_folder"))
        self.b_rmfile.setText(t("rm_file"))
        self.b_rmpos.setText(t("rm_pos"))
        self.b_on.setText(t("all_on"))
        self.b_off.setText(t("all_off"))
        self.lbl_files.setText(f"<b>{t('files_title')}</b>")
        self.lbl_parts.setText(f"<b>{t('parts_title')}</b>")
        self.btn_stop.setText(t("stop"))
        self.btn_run.setText(t("busy") if self._busy else t("run"))
        self.refresh_all()
        if self.results:
            self._show_stats(self.results[max(0, self.cb_variant.currentIndex())])

    def toggle_tone(self):
        self.roast = not self.roast
        try:
            QSettings("CatNesting", "CatNesting").setValue("roast", self.roast)
        except Exception:  # noqa: BLE001
            pass
        self._apply_texts()

    # ---------------------------------------------------------------- панели
    def _build_toolbar(self):
        tb = QToolBar("Основная")
        tb.setObjectName("SideBar")
        tb.setMovable(False)
        tb.setFloatable(False)
        tb.setFixedWidth(214)
        self.addToolBar(Qt.LeftToolBarArea, tb)
        self.sidebar = tb
        brand = QWidget()
        bl = QHBoxLayout(brand)
        bl.setContentsMargins(0, 0, 0, 6)
        logo = QLabel()
        logo.setPixmap(app_icon().pixmap(40, 40))
        name = QLabel(APP_NAME)
        name.setObjectName("Brand")
        bl.addWidget(logo)
        bl.addWidget(name, 1)
        tb.addWidget(brand)

        def head(text):
            lab = QLabel(text)
            lab.setObjectName("Head")
            tb.addWidget(lab)
        head("ФАЙЛЫ")
        self.act_add = QAction("Добавить файлы", self)
        self.act_add.setShortcut(QKeySequence.Open)
        self.act_add.triggered.connect(self.add_files)
        tb.addAction(self.act_add)
        self.act_folder = QAction("Добавить папку", self)
        self.act_folder.triggered.connect(self.add_folder)
        tb.addAction(self.act_folder)
        head("РАСКЛАДКА")
        self.act_run = QAction("▶ Запустить раскладку", self)
        self.act_run.setShortcut("F5")
        self.act_run.triggered.connect(self.run_nesting)
        tb.addAction(self.act_run)
        self.act_cancel = QAction("Остановить", self)
        self.act_cancel.setEnabled(False)
        self.act_cancel.triggered.connect(self.cancel_nesting)
        tb.addAction(self.act_cancel)
        head("СОХРАНИТЬ")
        self.act_dxf = QAction("Сохранить DXF", self)
        self.act_dxf.setEnabled(False)
        self.act_dxf.setToolTip("Сохранить текущий вариант раскладки в DXF (1:1, мм)")
        self.act_dxf.triggered.connect(lambda: self._export("dxf"))
        tb.addAction(self.act_dxf)
        self.act_svg = QAction("Сохранить SVG", self)
        self.act_svg.setEnabled(False)
        self.act_svg.setToolTip("Сохранить текущий вариант раскладки в SVG (1:1, мм)")
        self.act_svg.triggered.connect(lambda: self._export("svg"))
        tb.addAction(self.act_svg)
        head("ПРОСМОТР")
        self.act_parts = QAction("Детали", self)
        self.act_parts.setCheckable(True)
        self.act_parts.setChecked(True)
        self.act_parts.triggered.connect(self.show_parts_view)
        tb.addAction(self.act_parts)
        self.act_sheet = QAction("Раскладка", self)
        self.act_sheet.setCheckable(True)
        self.act_sheet.setEnabled(False)
        self.act_sheet.triggered.connect(self.show_sheet_view)
        tb.addAction(self.act_sheet)
        head("ХОЛСТ")
        fit = QAction("Показать всё", self)
        fit.triggered.connect(lambda: self.canvas.fit_all())
        tb.addAction(fit)
        lab = QAction("Номера", self)
        lab.setCheckable(True)
        lab.setChecked(True)
        lab.toggled.connect(lambda on: self.canvas.set_labels_visible(on))
        tb.addAction(lab)
        head("ПРАВКА (Пробел — поворот)")
        self.act_rot = QAction("Повернуть на 90°", self)
        self.act_rot.setToolTip("Повернуть выбранные детали на 90° (клавиша Пробел). Выбор: щелчок, Shift+щелчок — несколько.\n"
                                "Ось вращения — в меню правой кнопки мыши.")
        self.act_rot.triggered.connect(lambda: self.canvas.rotate_selected(90.0))
        tb.addAction(self.act_rot)
        self.act_undo = QAction("Отменить правку", self)
        self.act_undo.triggered.connect(lambda: self.canvas.undo())
        tb.addAction(self.act_undo)
        head("ВНЕШНИЙ ВИД")
        self.act_theme = QAction("Тема", self)
        self.act_theme.triggered.connect(self.cycle_theme)
        tb.addAction(self.act_theme)
        self.act_tone = QAction("Тон: прожарка", self)
        self.act_tone.setToolTip("Переключить подписи: прожарка / деловой тон")
        self.act_tone.triggered.connect(self.toggle_tone)
        tb.addAction(self.act_tone)
        for a in tb.actions():
            w = tb.widgetForAction(a)
            if w is not None and isinstance(w, QToolButton):
                w.setToolButtonStyle(Qt.ToolButtonTextOnly)
                w.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                w.setMinimumHeight(36)
                w.setCursor(Qt.PointingHandCursor)
                w.setFocusPolicy(Qt.NoFocus)          # Пробел должен достаться холсту, а не кнопке
        rb = tb.widgetForAction(self.act_run)
        if rb is not None:
            rb.setObjectName("PrimaryTool")

    def _build_left(self) -> QWidget:
        w = QWidget()
        w.setObjectName("Panel")
        w.setAttribute(Qt.WA_StyledBackground, True)
        lay = QVBoxLayout(w)
        lay.setContentsMargins(14, 14, 14, 14)
        self.lbl_files = QLabel("<b>Файлы</b>")
        lay.addWidget(self.lbl_files)
        self.file_list = QListWidget()
        self.file_list.setMaximumHeight(130)
        lay.addWidget(self.file_list)
        row = QHBoxLayout()
        self.b_add = QPushButton("Добавить файлы")
        self.b_add.clicked.connect(self.add_files)
        self.b_folder = QPushButton("Добавить папку")
        self.b_folder.clicked.connect(self.add_folder)
        self.b_rmfile = QPushButton("Удалить файл")
        self.b_rmfile.clicked.connect(self.remove_file)
        for b in (self.b_add, self.b_folder, self.b_rmfile):
            row.addWidget(b)
        lay.addLayout(row)

        self.lbl_parts = QLabel("<b>Позиции деталей</b>")
        lay.addWidget(self.lbl_parts)
        self.table = QTableWidget(0, 9)
        self.table.setHorizontalHeaderLabels(["", "№", "Название / файл", "Кол-во", "Ширина", "Высота",
                                              "Площадь, мм²", "Вращение", "Текстура"])
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setDefaultSectionSize(46)
        self.table.setShowGrid(False)
        self.table.setFocusPolicy(Qt.NoFocus)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        hh = self.table.horizontalHeader()
        hh.setSectionResizeMode(QHeaderView.ResizeToContents)
        hh.setSectionResizeMode(COL_NAME, QHeaderView.Stretch)
        self.table.itemChanged.connect(self._on_item_changed)
        self.table.itemSelectionChanged.connect(self._on_table_selection)
        lay.addWidget(self.table)
        row = QHBoxLayout()
        self.b_rmpos = QPushButton("Удалить позицию")
        self.b_rmpos.clicked.connect(self.remove_group)
        self.b_on = QPushButton("Все вкл.")
        self.b_on.clicked.connect(lambda: self._set_all(True))
        self.b_off = QPushButton("Все выкл.")
        self.b_off.clicked.connect(lambda: self._set_all(False))
        for b in (self.b_rmpos, self.b_on, self.b_off):
            row.addWidget(b)
        lay.addLayout(row)
        self.total_label = QLabel("")
        lay.addWidget(self.total_label)
        run_row = QHBoxLayout()
        self.btn_run = QPushButton("▶  ЗАПУСТИТЬ РАСКЛАДКУ")
        self.btn_run.setObjectName("RunButton")
        self.btn_run.setMinimumHeight(48)
        self.btn_run.setCursor(Qt.PointingHandCursor)
        self.btn_run.clicked.connect(self.run_nesting)
        run_row.addWidget(self.btn_run, 3)
        self.btn_stop = QPushButton("Стоп")
        self.btn_stop.setMinimumHeight(48)
        self.btn_stop.setEnabled(False)
        self.btn_stop.clicked.connect(self.cancel_nesting)
        run_row.addWidget(self.btn_stop, 1)
        lay.addLayout(run_row)
        return w

    def _build_center(self) -> QWidget:
        w = QWidget()
        w.setObjectName("Center")
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        bar = QHBoxLayout()
        bar.addWidget(QLabel("Вариант:"))
        self.cb_variant = QComboBox()
        self.cb_variant.setMinimumWidth(320)
        self.cb_variant.currentIndexChanged.connect(self._on_variant)
        bar.addWidget(self.cb_variant)
        bar.addWidget(QLabel("Лист:"))
        self.cb_sheet = QComboBox()
        self.cb_sheet.currentIndexChanged.connect(self._on_sheet)
        bar.addWidget(self.cb_sheet)
        bar.addStretch(1)
        lay.addLayout(bar)
        self.canvas = Canvas()
        self.canvas.group_clicked.connect(self._on_canvas_group)
        self.canvas.edited.connect(self._on_canvas_edit)
        lay.addWidget(self.canvas, 1)
        self.stats = QLabel("")
        self.stats.setObjectName("StatsCard")
        self.stats.setWordWrap(True)
        self.stats.setTextFormat(Qt.RichText)
        lay.addWidget(self.stats)
        return w

    def _build_right(self) -> QWidget:
        inner = QWidget()
        inner.setObjectName("RightInner")
        lay = QVBoxLayout(inner)
        lay.setContentsMargins(12, 8, 12, 12)

        box = QGroupBox("Лист материала")
        form = QFormLayout(box)
        self.sp_w = _dspin(10, 20000, 2800)
        self.sp_h = _dspin(10, 20000, 2070)
        self.sp_count = QSpinBox()
        self.sp_count.setRange(0, 1000)
        self.sp_count.setSpecialValueText("сколько потребуется")
        self.sp_count.setToolTip("Сколько листов доступно. 0 — программа сама определит нужное количество")
        self.sp_margin = _dspin(0, 500, 10)
        self.sp_margin.setToolTip("Отступ от края листа до деталей")
        self.sp_gap = _dspin(0, 200, 5)
        self.sp_gap.setToolTip("Минимальное расстояние между контурами деталей. Меньше 1 мм программа не использует")
        self.sp_tool = _dspin(0, 100, 0)
        self.sp_tool.setToolTip("Если задан, зазор между деталями будет не меньше диаметра фрезы")
        form.addRow("Длина листа (X)", self.sp_w)
        form.addRow("Ширина листа (Y)", self.sp_h)
        form.addRow("Количество листов", self.sp_count)
        form.addRow("Отступ от края", self.sp_margin)
        form.addRow("Расстояние между деталями", self.sp_gap)
        form.addRow("Диаметр фрезы", self.sp_tool)
        lay.addWidget(box)

        box = QGroupBox("Текстура и алгоритм")
        form = QFormLayout(box)
        self.chk_texture = QCheckBox("Сохранять направление текстуры")
        self.chk_texture.setChecked(True)
        self.chk_texture.setToolTip("Включено: детали с отметкой «Текстура» не поворачиваются на 90°, "
                                    "допустимы только 0° и 180°.\nВыключено: действует выбранное вращение позиции.")
        form.addRow(self.chk_texture)
        self.chk_free = QCheckBox("Свободное вращение (угол подбирает программа)")
        self.chk_free.setToolTip("Программа сама подбирает угол поворота каждой детали, в том числе косые углы,\n"
                                 "чтобы уложить плотнее. Несовместимо с сохранением текстуры.")
        self.chk_free.toggled.connect(lambda on: on and self.chk_texture.setChecked(False))
        self.chk_texture.toggled.connect(lambda on: on and self.chk_free.setChecked(False))
        form.addRow(self.chk_free)
        self.cb_acc = QComboBox()
        for text, _ in ACCURACY:
            self.cb_acc.addItem(text)
        self.cb_acc.setCurrentIndex(1)
        form.addRow("Точность поиска", self.cb_acc)
        self.sp_simp = _dspin(0, 1.0, 0.05, 3, 0.01)
        self.sp_simp.setSpecialValueText("без упрощения")
        self.sp_simp.setToolTip("При сохранении в DXF/SVG прямые участки из множества точек сливаются в одну линию,\n"
                                "плавные кривые заменяются несколькими кривыми Безье. Допуск отклонения формы.\n"
                                "Меньше значение — больше точек. «Без упрощения» — все исходные точки.")
        form.addRow("Упрощение при сохранении", self.sp_simp)
        self.sp_var = QSpinBox()
        self.sp_var.setRange(1, 10)
        self.sp_var.setValue(6)
        self.sp_var.setToolTip("Сколько вариантов с разным порядком деталей попробовать. Лучший показывается первым")
        form.addRow("Вариантов раскладки", self.sp_var)
        self.sp_workers = QSpinBox()
        self.sp_workers.setRange(0, 64)
        self.sp_workers.setSpecialValueText("все ядра")
        self.sp_workers.setToolTip("Сколько процессов использовать для расчёта: варианты считаются одновременно.\n"
                                   "«Все ядра» — по числу ядер процессора. Меньше — компьютер остаётся отзывчивее.")
        form.addRow("Процессов расчёта", self.sp_workers)
        lay.addWidget(box)

        box = QGroupBox("Параметры импорта")
        form = QFormLayout(box)
        self.join_tol = _dspin(0.001, 5.0, 0.05, 3, 0.01)
        self.join_tol.setToolTip("Концы линий ближе этого расстояния считаются соединёнными")
        self.flat_tol = _dspin(0.001, 1.0, 0.02, 3, 0.01)
        self.flat_tol.setToolTip("Максимальное отклонение полигона от настоящей кривой")
        self.chk_engrave = QCheckBox("Гравировка: сохранять рисунок внутри детали")
        self.chk_engrave.setChecked(True)
        self.chk_engrave.setToolTip("Вырезы с контурами внутри (кольца, лепестки) и открытые линии внутри детали\n"
                                    "не вырезаются, а сохраняются как рисунок на слое ENGRAVE.")
        form.addRow(self.chk_engrave)
        self.drop_frame = QCheckBox("Игнорировать внешнюю рамку")
        form.addRow("Допуск стыковки", self.join_tol)
        form.addRow("Точность кривых", self.flat_tol)
        form.addRow(self.drop_frame)
        btn = QPushButton("Применить к файлам")
        btn.clicked.connect(self.rebuild_import)
        form.addRow(btn)
        lay.addWidget(box)

        lay.addWidget(QLabel("<b>Отчёт</b>"))
        self.report = QTextEdit()
        self.report.setReadOnly(True)
        self.report.setMinimumHeight(140)
        lay.addWidget(self.report)
        lay.addStretch(1)

        sa = QScrollArea()
        sa.setObjectName("RightScroll")
        sa.setWidgetResizable(True)
        sa.setWidget(inner)
        sa.setMinimumWidth(380)
        sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        return sa

    # ------------------------------------------------------------ файлы
    def _import_paths(self, paths: list[str], ask_layers: bool):
        errors = []
        added = 0
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            for p in paths:
                try:
                    raw = read_drawing(p)
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{os.path.basename(p)}: {exc}")
                    continue
                layers = None
                if ask_layers and len(raw.layers) > 1:
                    QApplication.restoreOverrideCursor()
                    dlg = LayersDialog(os.path.basename(p), raw.layers, self)
                    ok = dlg.exec() == QDialog.Accepted
                    QApplication.setOverrideCursor(Qt.WaitCursor)
                    if not ok:
                        continue
                    layers = dlg.selected()
                try:
                    self._sync_options()
                    self.project.add_raw(raw, layers)
                    added += 1
                except Exception as exc:  # noqa: BLE001
                    errors.append(f"{os.path.basename(p)}: {exc}")
        finally:
            QApplication.restoreOverrideCursor()
        self.refresh_all()
        self.statusBar().showMessage(self.tx("status_added").format(n=added))
        if errors:
            QMessageBox.warning(self, "Не все файлы загружены", "\n".join(errors[:15]))

    def add_files(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Добавить чертежи", "", "Чертежи (*.dxf *.svg);;Все файлы (*)")
        if paths:
            self._import_paths(paths, ask_layers=len(paths) == 1)

    def add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Папка с чертежами")
        if not d:
            return
        paths = []
        for root, _dirs, files in os.walk(d):
            for f in sorted(files):
                if f.lower().endswith((".dxf", ".svg")):
                    paths.append(os.path.join(root, f))
        if not paths:
            QMessageBox.information(self, "Папка пуста", "В папке нет файлов DXF или SVG.")
            return
        self._import_paths(paths, ask_layers=False)

    # ------------------------------------------------- перетаскивание файлов
    @staticmethod
    def _collect_dropped(urls) -> list[str]:
        paths: list[str] = []
        for u in urls:
            if not u.isLocalFile():
                continue
            p = u.toLocalFile()
            if os.path.isdir(p):
                for root, _dirs, files in os.walk(p):
                    paths += [os.path.join(root, f) for f in sorted(files) if f.lower().endswith((".dxf", ".svg"))]
            elif p.lower().endswith((".dxf", ".svg")):
                paths.append(p)
        return paths

    def dragEnterEvent(self, e):
        if not self._busy and e.mimeData().hasUrls() and self._collect_dropped(e.mimeData().urls()):
            e.acceptProposedAction()
        else:
            e.ignore()

    def dragMoveEvent(self, e):
        e.acceptProposedAction() if not self._busy and e.mimeData().hasUrls() else e.ignore()

    def dropEvent(self, e):
        paths = self._collect_dropped(e.mimeData().urls())
        if not paths or self._busy:
            e.ignore()
            return
        e.acceptProposedAction()
        self._import_paths(paths, ask_layers=len(paths) == 1)

    def remove_file(self):
        i = self.file_list.currentRow()
        if i < 0 or i >= len(self.project.files):
            QMessageBox.information(self, "Удаление", self.tx("pick_file"))
            return
        self.project.remove_file(i)
        self._clear_results()
        self.refresh_all()

    def remove_group(self):
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            QMessageBox.information(self, "Удаление", self.tx("pick_pos"))
            return
        _sf, g = self.entries[rows[0].row()]
        self.project.remove_group(g)
        self._clear_results()
        self.refresh_all()

    def _sync_options(self):
        self.project.options = ImportOptions(flatten_tol=self.flat_tol.value(), join_tol=self.join_tol.value(),
                                             drop_container=self.drop_frame.isChecked(),
                                             engrave=self.chk_engrave.isChecked())

    def rebuild_import(self):
        self._sync_options()
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self.project.rebuild()
        finally:
            QApplication.restoreOverrideCursor()
        self._clear_results()
        self.refresh_all()

    # ------------------------------------------------------------ таблица
    def refresh_all(self):
        self.file_list.clear()
        for sf in self.project.files:
            self.file_list.addItem(f"{sf.name}  —  позиций: {len(sf.result.groups)}")
        if not self.project.files:
            hint = QListWidgetItem(self.tx("drop_hint"))
            hint.setFlags(Qt.NoItemFlags)
            self.file_list.addItem(hint)
        self.entries = self.project.entries()
        self._fill_table()
        self._fill_report()
        if self.act_sheet.isChecked() and self.results:
            return
        self.act_parts.setChecked(True)
        self.canvas.show_groups([g for _, g in self.entries])

    def _fill_table(self):
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.entries))
        for r, (sf, g) in enumerate(self.entries):
            on = QTableWidgetItem()
            on.setFlags(Qt.ItemIsUserCheckable | Qt.ItemIsEnabled)
            on.setCheckState(Qt.Checked if g.enabled else Qt.Unchecked)
            on.setToolTip("Включить позицию в раскладку")
            self.table.setItem(r, COL_ON, on)
            num = QTableWidgetItem(str(r + 1))
            num.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.table.setItem(r, COL_NUM, num)
            name = QTableWidgetItem(f"{g.name} — {sf.name}")
            name.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
            self.table.setItem(r, COL_NAME, name)
            spin = QSpinBox()
            spin.setRange(0, 100000)
            spin.setValue(g.qty)
            spin.valueChanged.connect(lambda v, grp=g: self._on_qty(grp, v))
            self.table.setCellWidget(r, COL_QTY, spin)
            for col, val in ((COL_W, f"{g.width:.1f}"), (COL_H, f"{g.height:.1f}"),
                             (COL_AREA, f"{g.area:,.0f}".replace(",", " "))):
                it = QTableWidgetItem(val)
                it.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable)
                it.setTextAlignment(Qt.AlignRight | Qt.AlignVCenter)
                self.table.setItem(r, col, it)
            cb = QComboBox()
            cb.addItems(ROTATIONS)
            cb.setCurrentIndex(g.rotation)
            cb.currentIndexChanged.connect(lambda v, grp=g: setattr(grp, "rotation", v))
            self.table.setCellWidget(r, COL_ROT, cb)
            ck = QCheckBox()
            ck.setChecked(g.grain)
            ck.setToolTip("У детали есть направление текстуры (при включённой общей галочке не вращается на 90°)")
            ck.toggled.connect(lambda v, grp=g: setattr(grp, "grain", v))
            holder = QWidget()
            hl = QHBoxLayout(holder)
            hl.setContentsMargins(0, 0, 0, 0)
            hl.setAlignment(Qt.AlignCenter)
            hl.addWidget(ck)
            self.table.setCellWidget(r, COL_GRAIN, holder)
        self.table.blockSignals(False)
        self._update_totals()

    def _fill_report(self):
        lines = []
        for sf in self.project.files:
            i = sf.result.info
            lines.append(f"<b>{sf.name}</b>: {i['units']}; деталей {i['parts']}, отверстий {i['holes']}")
            for w in sf.result.warnings:
                lines.append(f"&nbsp;&nbsp;• {w}")
        self.report.setHtml("<br>".join(lines) if lines else "Файлы не добавлены.")

    def _update_totals(self):
        pcs = sum(g.qty for _, g in self.entries if g.enabled)
        area = sum(g.qty * g.area for _, g in self.entries if g.enabled)
        self.total_label.setText(f"К раскладке: {pcs} шт., общая площадь {area / 1e6:.3f} м²")

    def _set_all(self, on: bool):
        for _sf, g in self.entries:
            g.enabled = on
        self._fill_table()
        self.canvas.refresh_styles()

    def _on_item_changed(self, item: QTableWidgetItem):
        if item.column() == COL_ON and 0 <= item.row() < len(self.entries):
            self.entries[item.row()][1].enabled = item.checkState() == Qt.Checked
            self.canvas.refresh_styles()
            self._update_totals()

    def _on_qty(self, grp, value: int):
        grp.qty = value
        self._update_totals()

    def _on_table_selection(self):
        rows = self.table.selectionModel().selectedRows()
        if rows and self.act_parts.isChecked():
            self.canvas.select_group(rows[0].row())

    def _on_canvas_edit(self, msg: str):
        self.statusBar().showMessage(msg)
        v = self.cb_variant.currentIndex()
        if 0 <= v < len(self.results) and msg.startswith(("Поворот", "Сдвиг", "Правка")):
            res = self.results[v]
            res.manual_note = msg                   # проверка после ручной правки не пересчитывается
            self._show_stats(res)

    def _on_canvas_group(self, gi: int):
        self.table.blockSignals(True)
        self.table.selectRow(gi)
        self.table.blockSignals(False)

    # ------------------------------------------------------------ раскладка
    def _settings(self) -> SheetSettings:
        return SheetSettings(
            width=self.sp_w.value(), height=self.sp_h.value(), count=self.sp_count.value(),
            margin=self.sp_margin.value(), gap=self.sp_gap.value(), tool_diameter=self.sp_tool.value(),
            keep_texture=self.chk_texture.isChecked(), free_rotation=self.chk_free.isChecked(), resolution=ACCURACY[self.cb_acc.currentIndex()][1],
            variants=self.sp_var.value(), workers=self.sp_workers.value())

    def _set_busy(self, busy: bool):
        self._busy = busy
        self.left.setEnabled(not busy)
        self.right.setEnabled(not busy)
        self.act_run.setEnabled(not busy)
        self.act_cancel.setEnabled(busy)
        self.btn_run.setEnabled(not busy)
        self.btn_run.setText(self.tx("busy") if busy else self.tx("run"))
        self.btn_stop.setEnabled(busy)
        self.progress.setVisible(busy)

    def run_nesting(self, *_args):
        try:
            self._run_nesting()
        except Exception:  # noqa: BLE001
            self._set_busy(False)
            QMessageBox.critical(self, "Ошибка запуска раскладки", traceback.format_exc())

    def _run_nesting(self):
        if self._busy:
            return
        groups = [g for _, g in self.entries]
        if not any(g.enabled and g.qty > 0 for g in groups):
            QMessageBox.information(self, "Раскладка", self.tx("no_parts"))
            return
        s = self._settings()
        if s.usable_w <= 0 or s.usable_h <= 0:
            QMessageBox.warning(self, "Раскладка", "Отступ от края больше размера листа.")
            return
        self.progress.setValue(0)
        self._set_busy(True)
        self.statusBar().showMessage(self.tx("status_run"))
        self.worker = NestWorker(groups, s)
        self.worker.progress.connect(self._on_progress)
        self.worker.done.connect(self._on_done)
        self.worker.failed.connect(self._on_failed)
        self.worker.start()

    def cancel_nesting(self):
        if self.worker:
            self.worker.cancel()
            self.statusBar().showMessage("Останавливаю…")

    def _on_progress(self, f: float, msg: str):
        self.progress.setValue(int(f * 100))
        self.statusBar().showMessage(msg)

    def _on_failed(self, text: str):
        self._set_busy(False)
        if text:
            QMessageBox.critical(self, "Ошибка раскладки", text)
        self.statusBar().showMessage("Раскладка остановлена" if not text else "Ошибка раскладки")

    def _on_done(self, results: list):
        self._set_busy(False)
        self.results = results
        self.cb_variant.blockSignals(True)
        self.cb_variant.clear()
        for k, r in enumerate(results, 1):
            mark = "  ★ лучший" if k == 1 else ""
            self.cb_variant.addItem(f"{k}. {r.strategy}: листов {r.stats['sheets']}, "
                                    f"плотность {r.stats['density']:.0f}%{mark}")
        self.cb_variant.blockSignals(False)
        self.act_sheet.setEnabled(True)
        self.cb_variant.setCurrentIndex(0)
        self._on_variant(0)
        self.act_sheet.setChecked(True)
        self.act_parts.setChecked(False)
        self.act_dxf.setEnabled(True)
        self.act_svg.setEnabled(True)
        self.statusBar().showMessage(self.tx("status_done"))

    def _clear_results(self):
        self.results = []
        self.cb_variant.blockSignals(True)
        self.cb_variant.clear()
        self.cb_variant.blockSignals(False)
        self.cb_sheet.blockSignals(True)
        self.cb_sheet.clear()
        self.cb_sheet.blockSignals(False)
        self.stats.setText("")
        self.act_sheet.setEnabled(False)
        self.act_sheet.setChecked(False)
        self.act_parts.setChecked(True)
        self.act_dxf.setEnabled(False)
        self.act_svg.setEnabled(False)

    def _export(self, kind: str):
        v = self.cb_variant.currentIndex()
        if v < 0 or v >= len(self.results) or not self.results[v].sheets:
            QMessageBox.information(self, "Сохранение", self.tx("no_result"))
            return
        res = self.results[v]
        ext = kind
        path, _ = QFileDialog.getSaveFileName(self, f"Сохранить раскладку в {ext.upper()}",
                                              f"раскладка.{ext}", f"{ext.upper()} (*.{ext})")
        if not path:
            return
        base = path[:-(len(ext) + 1)] if path.lower().endswith("." + ext) else path
        try:
            from ..export.writers import write_dxf, write_svg
            writer = write_dxf if kind == "dxf" else write_svg
            saved = []
            for sh in res.sheets:
                p = f"{base}.{ext}" if len(res.sheets) == 1 else f"{base}_лист{sh.index}.{ext}"
                writer(p, sh, simplify=self.sp_simp.value())
                saved.append(p)
        except Exception:  # noqa: BLE001
            QMessageBox.critical(self, "Ошибка сохранения", traceback.format_exc())
            return
        names = "\n".join(saved[:8]) + ("\n…" if len(saved) > 8 else "")
        QMessageBox.information(self, "Сохранение", f"{self.tx('saved')}\n{names}\n\nМасштаб 1:1, миллиметры.")
        self.statusBar().showMessage(f"{self.tx('saved')} {saved[0]}")

    def _on_variant(self, idx: int):
        if idx < 0 or idx >= len(self.results):
            return
        res = self.results[idx]
        self.cb_sheet.blockSignals(True)
        self.cb_sheet.clear()
        for sh in res.sheets:
            self.cb_sheet.addItem(f"Лист {sh.index} ({len(sh.placed)} дет.)")
        self.cb_sheet.blockSignals(False)
        self._show_stats(res)
        if res.sheets:
            self.cb_sheet.setCurrentIndex(0)
            self._on_sheet(0)
        else:
            self.canvas.show_groups([])

    def _on_sheet(self, idx: int):
        v = self.cb_variant.currentIndex()
        if v < 0 or v >= len(self.results) or idx < 0:
            return
        res = self.results[v]
        if idx < len(res.sheets):
            self.act_sheet.setChecked(True)
            self.act_parts.setChecked(False)
            self.canvas.show_sheet(res.sheets[idx], res.settings.eff_gap)

    def show_parts_view(self):
        self.act_parts.setChecked(True)
        self.act_sheet.setChecked(False)
        self.canvas.show_groups([g for _, g in self.entries])

    def show_sheet_view(self):
        self.act_sheet.setChecked(True)
        self.act_parts.setChecked(False)
        self._on_sheet(self.cb_sheet.currentIndex())

    def _show_stats(self, res):
        st = res.stats
        v = getattr(res, "verify", None)
        rows = [
            f"<b>Листов использовано:</b> {st['sheets']} &nbsp; <b>Размещено деталей:</b> {st['placed']} из {st['requested']}",
            f"<b>Площадь деталей:</b> {st['parts_area'] / 1e6:.3f} м² &nbsp; "
            f"<b>Площадь листов:</b> {st['sheet_area'] / 1e6:.3f} м² &nbsp; "
            f"<b>Отходы:</b> {st['waste_area'] / 1e6:.3f} м²",
            f"<b>Плотность укладки:</b> {st['density']:.1f}% "
            f"<span style='color:gray'>(детали / занятая ими область; последний лист считается по занятому прямоугольнику)</span>",
            f"<b>Использование всего листа:</b> {st['utilization']:.1f}% "
            f"<span style='color:gray'>(остаток листа остаётся свободным для следующих заказов)</span>",
        ]
        if self.roast:
            rows.append(f"<i>{roast_verdict(st['density'])}</i>")
        for g, n, why in res.unplaced:
            rows.append(f"<span style='color:{self._bad_color}'>Не размещено: {g.name} × {n} ({why})</span>")
        note = getattr(res, "manual_note", None)
        if note:
            rows.append(f"<i>Ручная правка: {note} Проверка раскладки после правок не пересчитывается.</i>")
        if v is not None:
            if v["ok"]:
                md = v["min_distance"]
                rows.append(f"<span style='color:{self._ok_color}'>Проверка: пересечений нет, зазоры соблюдены"
                            + (f" (минимальный {md:.2f} мм)" if md is not None else "") + "</span>")
            else:
                rows.append(f"<span style='color:{self._bad_color}'>Проверка нашла проблемы: " + "; ".join(v["problems"][:3]) + "</span>")
        self.stats.setText("<br>".join(rows))


def _install_excepthook():
    """В оконном .exe нет консоли: любую необработанную ошибку показываем и пишем в файл."""
    log = os.path.join(os.path.expanduser("~"), "CatNesting_error.log")

    def hook(etype, value, tb):
        text = "".join(traceback.format_exception(etype, value, tb))
        try:
            with open(log, "a", encoding="utf-8") as f:
                f.write(text + "\n")
        except OSError:
            pass
        try:
            QMessageBox.critical(None, "Ошибка CatNesting", f"{text}\n\nЖурнал: {log}")
        except Exception:  # noqa: BLE001
            pass

    sys.excepthook = hook


def run(argv=None) -> int:
    _install_excepthook()
    app = QApplication(argv if argv is not None else sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(app_icon())
    win = MainWindow()
    win.show()
    return app.exec()
