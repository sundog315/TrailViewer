# -*- coding: utf-8 -*-
"""
拖尾查看器 — browse the measured frames, view them with a soft stretch, and
delete the ones you don't want.

    启动查看器.bat        (or: python viewer.py)
    拖尾查看器.exe       the packaged program, no Python needed; the first
                        start asks for the folder holding the FITS files and
                        measures everything in it

Left: the list. One check box per verdict decides what is listed (the choice
is kept in viewer_settings.json). Click a header to sort, type to search,
Ctrl or Shift + click to select several rows. 重新扫描 goes through the data
folder again: new files are measured, rows whose file is gone are dropped.
数据文件夹… switches to another folder; the results of the previous one are
kept aside, so nothing measured is lost.
Right: the frame with an asinh stretch around the sky background. 适应窗口
shows the whole frame, 1:1 / 2:1 / 4:1 show the real pixels (drag to pan).
Delete (or the button) removes the selected files: to the Recycle Bin unless
彻底删除 is ticked. They leave the list at once and their rows are dropped
from scan_results.csv; every deletion is appended to deleted_log.txt.

Keys: Up / Down browse, Space or PgDn next, PgUp previous, Delete delete,
F fit to window, 1 / 2 / 4 magnification. Drag the image to pan.

Results, logs and settings sit next to the scripts (next to the program once
packaged - see appdir.py). A results table stores paths relative to the data
folder, so the same data on another drive letter is picked up as is.

    拖尾查看器.exe --selftest [数据文件夹]
        package check: Qt, FITS reading, a rescan with worker processes on two
        copies; writes selftest_report.txt and exits (exit code 0 = fine)
"""
import ctypes
import glob
import html
import json
import math
import os
import re
import shutil
import sys
import tempfile
import threading
import time
import traceback
from collections import Counter

if sys.platform == "win32":
    try:
        ctypes.windll.user32.SetProcessDPIAware()   # 1:1 = one image pixel per screen pixel
    except Exception:
        pass

import numpy as np
import pandas as pd
import send2trash
from PIL import Image
from PyQt5.QtCore import QByteArray, QObject, QRectF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QFont, QImage, QKeySequence, QPainter, QPixmap, QTransform
from PyQt5.QtWidgets import (QAbstractItemView, QApplication, QButtonGroup, QCheckBox, QFileDialog,
                             QGraphicsPixmapItem, QGraphicsScene, QGraphicsView, QHBoxLayout, QHeaderView,
                             QLabel, QLineEdit, QMainWindow, QMessageBox, QProgressDialog, QPushButton, QShortcut,
                             QSlider, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget)

import appdir
import review
import scan_all
import survey_headers
import trailmetrics as tm

HERE = appdir.app_dir()          # next to the program once packaged
LOG = os.path.join(HERE, "deleted_log.txt")
ERROR_LOG = os.path.join(HERE, "viewer_error.log")
SETTINGS = os.path.join(HERE, "viewer_settings.json")
SELFTEST_REPORT = os.path.join(HERE, "selftest_report.txt")
DISTORTED = review.DISTORTED
# list order: worst trailing first; the table is sorted by this on start-up
ORDER = ["严重拖尾", "明显拖尾", DISTORTED, "轻微拉长", "正常", "无法自动判定"]
SEVERITY = {v: i for i, v in enumerate(ORDER)}
DEFAULT_CHECKED = ["严重拖尾", "明显拖尾", DISTORTED, "无法自动判定"]
# compact wording for the narrow table column; the info panel above the image
# shows the full verdict
SHORT = {DISTORTED: "星点变形", "无法自动判定": "无法判定"}


def short(verdict):
    return SHORT.get(verdict, verdict)


VERDICT_COLORS = {"严重拖尾": QColor(255, 214, 214), "明显拖尾": QColor(255, 232, 204),
                  DISTORTED: QColor(228, 214, 247), "轻微拉长": QColor(255, 248, 214),
                  "正常": None, "无法自动判定": QColor(222, 222, 222)}
VERDICT_INK = {"严重拖尾": "#b00000", "明显拖尾": "#c05a00", DISTORTED: "#6a2fa8",
               "轻微拉长": "#3f6bb5", "正常": "#0a7d00", "无法自动判定": "#555555"}
COLS = ["路径", "判定", "椭圆度", "拖尾(角秒)", "FWHM(角秒)", "方向一致性", "目标", "夜晚", "时间", "文件名"]
COL_PATH, COL_VERDICT = 0, 1
_FILE_TIME = re.compile(r"(\d{4}-\d{2}-\d{2})[-_](\d{2})[-_]?(\d{2})[-_]?(\d{2})")     # the time inside a file name
# display modes: label, magnification (None = fit to window)
MODES = [("适应窗口", None), ("1:1", 1), ("2:1", 2), ("4:1", 4)]
MODE_LABEL = {zoom: label for label, zoom in MODES}
DEFAULT_STRETCH = 44          # slider position, i.e. a softening factor of ~8 sigma
LOAD_DELAY = 60               # ms: coalesces the key-repeat of fast browsing
SCAN_WORKERS = 16
LOG_HEADER = "时间\t方式\t判定\t椭圆度\t拖尾(角秒)\t文件"


def fmt(v, spec, none="—"):
    return none if v is None else format(v, spec)


# ---------------------------------------------------------------- data

def load_records():
    """Every measured frame, worst first, as plain dicts with absolute paths (NaN -> None)."""
    d = review.load()
    d = d.assign(_sev=d.verdict.map(SEVERITY).fillna(9)).sort_values(["_sev", "elong"], ascending=[True, False])
    keys = ["path", "verdict", "elong", "trail_arcsec", "fwhm_min_arcsec", "pa_R", "folder", "night",
            "同夜中位椭圆度", "备注"]
    recs = []
    for _, r in d.iterrows():
        rec = {}
        for k in keys:
            v = r[k] if k in r.index else None
            rec[k] = None if v is None or (isinstance(v, float) and math.isnan(v)) else v
        rec["path"] = os.path.join(scan_all.ROOT, rec["path"])   # the scan stores paths relative to its data root
        # for the list: the time stamped in the file name, and the name without
        # the target prefix (the target has its own column)
        name = os.path.basename(rec["path"])
        m = _FILE_TIME.search(name)
        rec["time"] = f"{m[2]}:{m[3]}:{m[4]}" if m else ""
        folder = rec["folder"] or ""
        rec["name"] = name[len(folder) + 1:] if folder and name.lower().startswith(folder.lower() + "_") else name
        recs.append(rec)
    return recs


def load_settings():
    try:
        with open(SETTINGS, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def save_settings(data):
    try:
        tmp = SETTINGS + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=1)
        os.replace(tmp, SETTINGS)
    except OSError:
        pass


def log_error(text):
    try:
        with open(ERROR_LOG, "a", encoding="utf-8") as f:
            f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')}\n{text}\n\n")
    except OSError:
        pass


def log_deletion(records, gone):
    """gone: (path, how) pairs, how being 回收站 / 彻底删除 / 已不存在."""
    new = not os.path.exists(LOG) or os.path.getsize(LOG) == 0
    with open(LOG, "a", encoding="utf-8") as f:
        if new:
            f.write(LOG_HEADER + "\n")
        for p, how in gone:
            r = records.get(p, {})
            f.write("\t".join([time.strftime("%Y-%m-%d %H:%M:%S"), how, str(r.get("verdict")),
                               fmt(r.get("elong"), ".3f"), fmt(r.get("trail_arcsec"), ".1f"), p]) + "\n")


# ---------------------------------------------------------------- data folder

def folder_label(root):
    return os.path.basename(root.rstrip("\\/")) or root


def ask_data_root(parent, start=None):
    """Folder picker for the data; None when cancelled."""
    return QFileDialog.getExistingDirectory(
        parent, "选择存放 FITS 文件的文件夹（可以是移动硬盘或网络盘）", start or "")


def same_dataset(root):
    """Do the frames recorded in scan_results.csv live under `root`? Paths are
    stored relative to the data folder, so the same data under another drive
    letter still counts as the same data set."""
    try:
        paths = pd.read_csv(review.SCAN, usecols=["path"], keep_default_na=False)["path"]
    except Exception:
        return False
    if not len(paths):
        return True
    sample = paths.sample(min(60, len(paths)), random_state=0)
    return sum(os.path.exists(os.path.join(root, p)) for p in sample) >= len(sample) / 2


def adopt_data_root(root):
    """Point every module at `root`. A results table that belongs to another
    data set is renamed and kept, so that nothing measured is lost."""
    root = os.path.normpath(os.path.abspath(root))
    if os.path.exists(review.SCAN) and os.path.normcase(root) != os.path.normcase(scan_all.ROOT) \
            and not same_dataset(root):
        stamp = time.strftime("%Y%m%d_%H%M%S")
        old = folder_label(scan_all.ROOT)
        os.replace(review.SCAN, review.SCAN[:-4] + f"_来自_{old}_{stamp}.csv")
        if os.path.exists(survey_headers.OUT):
            os.replace(survey_headers.OUT, survey_headers.OUT[:-4] + f"_来自_{old}_{stamp}.csv")
    scan_all.ROOT = review.ROOT = survey_headers.ROOT = root
    return root


# ---------------------------------------------------------------- image loading

class Frame:
    """One file as read from disk, before stretching."""

    def __init__(self, path, data, bg, sigma):
        self.path, self.data, self.bg, self.sigma = path, data, bg, sigma


def read_frame(path):
    from astropy.io import fits
    with fits.open(path, memmap=False) as h:
        data = np.asarray(h[0].data)
    if data.ndim != 2:
        raise ValueError(f"not a 2-D image: shape {data.shape}")
    f = data.astype(np.float32)
    bg = float(np.median(f[::8, ::8]))
    sigma = float(tm.robust_sigma(f[::16, ::16] - bg))
    if not math.isfinite(bg):
        bg = 0.0
    if not math.isfinite(sigma) or sigma < 1e-3:       # e.g. an empty frame
        sigma = 1.0
    # uint16 keeps the stretch a table lookup; anything else goes the slow way
    return Frame(path, data if data.dtype == np.uint16 else f, bg, sigma)


class Loader(QObject):
    """Reads frames in a background thread; `loaded` carries (generation, result)
    back to the GUI thread. Results older than the latest request are dropped."""
    loaded = pyqtSignal(int, object)

    def __init__(self):
        super().__init__()
        self.gen = 0

    def request(self, path):
        self.gen += 1
        threading.Thread(target=self._read, args=(self.gen, path), daemon=True).start()

    def _read(self, gen, path):
        try:
            res = read_frame(path)
        except Exception as e:              # reported in the GUI, the thread must not die silently
            res = e
        self.loaded.emit(gen, res)


def stretch_lut(bg, sigma, k):
    """uint16 ADU -> display gray: asinh stretch around the sky background,
    softened by k noise sigmas, white at 60 (i.e. 60 k sigma above the sky)."""
    x = np.arange(65536, dtype=np.float64)
    v = np.arcsinh(np.maximum((x - bg) / (k * sigma), -1.0)) / np.arcsinh(60.0)
    return (np.clip(v, 0, 1) * 255 + 0.5).astype(np.uint8)


def stretch_array(data, bg, sigma, k):
    v = np.arcsinh(np.maximum((data - bg) / (k * sigma), -1.0)) / np.arcsinh(60.0)
    return (np.nan_to_num(np.clip(v, 0, 1)) * 255 + 0.5).astype(np.uint8)


def softening(slider):          # slider 0..100 -> k; smaller k = stronger stretch
    return 40.0 ** (1.0 - slider / 100.0)


# ---------------------------------------------------------------- image view

def _to_qimage(pil):
    w, h = pil.size
    return QImage(pil.tobytes(), w, h, w, QImage.Format_Grayscale8).copy()


class ImageView(QGraphicsView):
    hovered = pyqtSignal(int, int, float)      # frame pixel x, y and its ADU (-1, -1, nan off the frame)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setFrameShape(QGraphicsView.NoFrame)
        self.setBackgroundBrush(QColor(12, 12, 12))
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setRenderHint(QPainter.SmoothPixmapTransform, False)   # exact pixels in the zoomed modes
        self._scene = QGraphicsScene(self)
        self.setScene(self._scene)
        self._item = self._scene.addPixmap(QPixmap())
        self._gray = None          # PIL image of the stretched frame
        self._full = None          # the whole frame as a pixmap
        self._fit = None           # the frame pre-reduced to the window (area average, no aliasing)
        self.zoom = None           # None = fit to window, otherwise the magnification
        self._fit_timer = QTimer(self)
        self._fit_timer.setSingleShot(True)
        self._fit_timer.setInterval(80)
        self._fit_timer.timeout.connect(self._refit)
        self.setMouseTracking(True)
        self.viewport().setMouseTracking(True)

    def set_gray(self, gray):
        """Show a stretched frame (PIL, mode L)."""
        self._gray = gray
        self._full = QPixmap.fromImage(_to_qimage(gray))
        self._fit = None
        self._apply(keep_center=False)

    def clear(self):
        self._gray = self._full = self._fit = None
        self._item.setPixmap(QPixmap())
        self.setSceneRect(QRectF())

    def set_zoom(self, zoom):
        if zoom != self.zoom:
            self.zoom = zoom
            self._apply(keep_center=True)

    @property
    def scale(self):
        """Screen pixels per frame pixel."""
        if self._full is None:
            return 0.0
        return self._item.pixmap().width() / self._full.width() * (self.zoom or 1)

    def image_pos(self, pos):
        """Frame pixel under a viewport position, or None outside the frame."""
        if self._full is None:
            return None
        p = self.mapToScene(pos)
        pm = self._item.pixmap()
        x, y = p.x() * self._full.width() / pm.width(), p.y() * self._full.height() / pm.height()
        if 0 <= x < self._full.width() and 0 <= y < self._full.height():
            return int(x), int(y)
        return None

    def resizeEvent(self, e):
        super().resizeEvent(e)
        if self.zoom is None:
            self._fit_timer.start()

    def mouseMoveEvent(self, e):
        super().mouseMoveEvent(e)
        pos = self.image_pos(e.pos())
        if pos:
            self.hovered.emit(pos[0], pos[1], float("nan"))
        else:
            self.hovered.emit(-1, -1, float("nan"))

    def _apply(self, keep_center):
        if keep_center and self._full is not None:
            fx, fy = self._centre_fraction()
        bars = Qt.ScrollBarAsNeeded if self.zoom else Qt.ScrollBarAlwaysOff
        self.setHorizontalScrollBarPolicy(bars)
        self.setVerticalScrollBarPolicy(bars)
        if self._full is None:
            return
        if self.zoom:
            pm = self._full
            self.setTransform(QTransform.fromScale(self.zoom, self.zoom))
        else:
            pm = self._fit_pixmap()
            self.setTransform(QTransform())
        self._item.setPixmap(pm)
        self.setSceneRect(0, 0, pm.width(), pm.height())
        if keep_center:
            self.centerOn(fx * pm.width(), fy * pm.height())
        else:
            self.centerOn(pm.width() / 2, pm.height() / 2)

    def _centre_fraction(self):
        pm = self._item.pixmap()
        if pm.isNull():
            return 0.5, 0.5
        c = self.mapToScene(self.viewport().rect().center())
        clamp = lambda v: min(max(v, 0.0), 1.0)
        return clamp(c.x() / pm.width()), clamp(c.y() / pm.height())

    def _fit_pixmap(self):
        vw, vh = self.width(), self.height()        # no scrollbars in fit mode
        W, H = self._gray.size
        s = min(vw / W, vh / H)
        size = (max(1, int(W * s)), max(1, int(H * s)))
        if self._fit is None or (self._fit.width(), self._fit.height()) != size:
            self._fit = QPixmap.fromImage(_to_qimage(self._gray.resize(size, Image.Resampling.BOX)))
        return self._fit

    def _refit(self):
        self._fit = None
        self._apply(keep_center=True)


# ---------------------------------------------------------------- list widget

class SortItem(QTableWidgetItem):
    """Table item that sorts by `key` instead of by its text (None sorts first)."""

    def __init__(self, text, key):
        super().__init__(text)
        self.setData(Qt.UserRole, key)
        self.setToolTip(text)

    def __lt__(self, other):
        a, b = self.data(Qt.UserRole), other.data(Qt.UserRole)
        try:
            return (a is None, a) < (b is None, b)
        except TypeError:
            return str(a) < str(b)


# ---------------------------------------------------------------- rescanning

class ScanBridge(QObject):
    """Carries the rescan thread's progress and result to the GUI thread."""
    progress = pyqtSignal(int, int, str)
    done = pyqtSignal(object)


# ---------------------------------------------------------------- main window

class MainWindow(QMainWindow):
    def __init__(self, records, missing=0):
        super().__init__()
        self.settings = load_settings()
        self.records = {r["path"]: r for r in records}
        self.loader = Loader()
        self.loader.loaded.connect(self.on_loaded)
        self._load_timer = QTimer(self)
        self._load_timer.setSingleShot(True)
        self._load_timer.setInterval(LOAD_DELAY)
        self._load_timer.timeout.connect(self._load_now)
        self._pending_path = None
        self._scan_thread = None
        self._scan_stop = False
        self._scan_bridge = self._scan_dlg = None
        self.frame = None
        self.current_path = None
        self._ready = False
        self.added = set()                           # verdicts whose frames all have a row in the table
        self._set_title()
        geo = self.settings.get("geometry")
        if not (isinstance(geo, str) and self.restoreGeometry(QByteArray.fromBase64(geo.encode("ascii")))):
            screen = QApplication.primaryScreen().availableSize()
            self.resize(int(screen.width() * 0.9), int(screen.height() * 0.88))
        self._build_ui()
        self._ready = True
        self._update_counts()
        self.apply_filter()                         # builds the rows of the ticked verdicts, shows the first frame
        self._update_delete_button()
        if missing:
            self.statusBar().showMessage(f"已跳过 {missing} 个不存在的文件（点“重新扫描”可把它们从结果表里清掉）", 15000)

    # ---- widgets

    def _build_ui(self):
        left = QWidget()
        lv = QVBoxLayout(left)
        lv.setContentsMargins(8, 8, 4, 8)
        top = QHBoxLayout()
        top.addWidget(QLabel("显示"))
        checked = [v for v in self.settings.get("verdicts", DEFAULT_CHECKED) if v in ORDER] or list(DEFAULT_CHECKED)
        self.checks = {}
        for v in ORDER:
            b = QCheckBox()
            b.setChecked(v in checked)
            b.toggled.connect(self.on_checks)
            self.checks[v] = b
            top.addWidget(b)
        top.addStretch(1)
        lv.addLayout(top)
        row = QHBoxLayout()
        self.search = QLineEdit()
        self.search.setPlaceholderText("搜索：文件名 / 目标 / 日期")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.apply_filter)
        self.folder_btn = QPushButton("数据文件夹…")
        self.folder_btn.setToolTip("更换 FITS 数据所在的文件夹；原来的结果表会另存保留")
        self.folder_btn.clicked.connect(self.change_data_root)
        self.rescan_btn = QPushButton("重新扫描")
        self.rescan_btn.setToolTip("重新清点数据目录：测量新文件，移除已不存在的文件")
        self.rescan_btn.clicked.connect(self.rescan)
        row.addWidget(self.search, 1)
        row.addWidget(self.folder_btn)
        row.addWidget(self.rescan_btn)
        lv.addLayout(row)

        t = self.table = QTableWidget(0, len(COLS))
        t.setHorizontalHeaderLabels(COLS)
        t.setSelectionBehavior(QAbstractItemView.SelectRows)
        t.setSelectionMode(QAbstractItemView.ExtendedSelection)
        t.setEditTriggers(QAbstractItemView.NoEditTriggers)
        t.setTextElideMode(Qt.ElideRight)
        t.verticalHeader().setVisible(False)
        t.verticalHeader().setDefaultSectionSize(24)
        t.setColumnHidden(COL_PATH, True)
        hh = t.horizontalHeader()
        hh.setStretchLastSection(False)
        hh.setSectionsMovable(False)
        hh.setSortIndicator(COL_VERDICT, Qt.AscendingOrder)       # the start-up order (stable sort)
        hh.setSectionResizeMode(len(COLS) - 1, QHeaderView.Stretch)   # file name takes the rest
        t.itemSelectionChanged.connect(self.on_selection)
        lv.addWidget(t, 1)

        bottom = QHBoxLayout()
        self.delete_btn = QPushButton("删除所选 (0)")
        self.delete_btn.setEnabled(False)
        self.delete_btn.clicked.connect(self.delete_selected)
        self.permanent_box = QCheckBox("彻底删除（不进回收站）")
        self.permanent_box.toggled.connect(self._update_delete_button)
        self.shown_label = QLabel()
        bottom.addWidget(self.delete_btn)
        bottom.addWidget(self.permanent_box)
        bottom.addStretch(1)
        bottom.addWidget(self.shown_label)
        lv.addLayout(bottom)

        right = QWidget()
        rv = QVBoxLayout(right)
        rv.setContentsMargins(4, 8, 8, 8)
        self.info = QLabel()
        self.info.setWordWrap(True)
        self.info.setTextFormat(Qt.RichText)
        rv.addWidget(self.info)
        bar = QHBoxLayout()
        self.prev_btn, self.next_btn = QPushButton("◀ 上一张"), QPushButton("下一张 ▶")
        self.prev_btn.clicked.connect(lambda: self.step(-1))
        self.next_btn.clicked.connect(lambda: self.step(1))
        bar.addWidget(self.prev_btn)
        bar.addWidget(self.next_btn)
        bar.addSpacing(16)
        self.zoom_group = QButtonGroup(self)
        self.zoom_buttons = {}
        for label, zoom in MODES:
            b = QPushButton(label)
            b.setCheckable(True)
            b.setChecked(zoom is None)
            self.zoom_group.addButton(b)
            self.zoom_buttons[b] = zoom
            bar.addWidget(b)
        self.zoom_group.buttonClicked.connect(self.on_zoom)
        bar.addSpacing(16)
        bar.addWidget(QLabel("拉伸"))
        self.stretch = QSlider(Qt.Horizontal)
        self.stretch.setRange(0, 100)
        self.stretch.setValue(int(self.settings.get("stretch", DEFAULT_STRETCH)))
        self.stretch.setFixedWidth(170)
        self.stretch.setTickPosition(QSlider.TicksBelow)
        self.stretch.setTickInterval(10)
        self.stretch.valueChanged.connect(self.on_stretch)
        self.stretch.setToolTip("数值越小拉伸越强；同一数值下不同帧的显示可比")
        bar.addWidget(self.stretch)
        self.stretch_label = QLabel()
        bar.addWidget(self.stretch_label)
        bar.addStretch(1)
        rv.addLayout(bar)
        self.view = ImageView()
        self.view.hovered.connect(self.on_hover)
        rv.addWidget(self.view, 1)
        self.cursor_label = QLabel(" ")
        self.cursor_label.setTextFormat(Qt.PlainText)
        rv.addWidget(self.cursor_label)

        split = self.split = QSplitter(Qt.Horizontal)
        split.addWidget(left)
        split.addWidget(right)
        split.setStretchFactor(0, 0)
        split.setStretchFactor(1, 1)
        split.setChildrenCollapsible(False)
        sizes = self.settings.get("split")
        split.setSizes(sizes if isinstance(sizes, list) and len(sizes) == 2 and min(sizes) > 100 else [1100, 800])
        self.setCentralWidget(split)

        self.status_label = QLabel()
        self.statusBar().addWidget(self.status_label, 1)
        self._set_stretch_label()
        zoom = self.settings.get("zoom", None)
        self.set_zoom(zoom if zoom in (1, 2, 4) else None)

        for keys, slot in (("Delete", self.delete_selected), ("PgDown", lambda: self.step(1)),
                           ("PgUp", lambda: self.step(-1)), ("Space", lambda: self.step(1)),
                           ("F", lambda: self.set_zoom(None)), ("1", lambda: self.set_zoom(1)),
                           ("2", lambda: self.set_zoom(2)), ("4", lambda: self.set_zoom(4))):
            QShortcut(QKeySequence(keys), self, activated=slot)

    def _set_title(self):
        self.setWindowTitle(f"拖尾查看器 — {folder_label(scan_all.ROOT)}")

    def _set_stretch_label(self):
        self.stretch_label.setText(f"k={softening(self.stretch.value()):.1f}")

    def _save(self):
        save_settings({"verdicts": [v for v, b in self.checks.items() if b.isChecked()],
                       "stretch": self.stretch.value(), "zoom": self.view.zoom,
                       "split": self.split.sizes(), "geometry": bytes(self.saveGeometry().toBase64()).decode("ascii"),
                       "data_root": scan_all.ROOT})

    def closeEvent(self, e):
        self._save()
        super().closeEvent(e)

    # ---- list

    def _add_missing(self, wanted):
        """Give the frames of the ticked verdicts their rows. Only the ticked
        ones get rows at all, so that the window opens quickly even with the
        whole archive in the results table."""
        pending = [v for v in ORDER if v in wanted and v not in self.added]
        if not pending:
            return
        fresh = [r for r in self.records.values() if r["verdict"] in pending]
        t = self.table
        t.setSortingEnabled(False)
        t.setUpdatesEnabled(False)
        first = t.rowCount()
        t.setRowCount(first + len(fresh))
        for i, r in enumerate(fresh):
            self._set_row(first + i, r)
        self.added.update(pending)
        t.setSortingEnabled(True)
        hh = t.horizontalHeader()
        t.sortItems(hh.sortIndicatorSection(), hh.sortIndicatorOrder())   # keeps the start-up order stable
        if first == 0:
            for col in range(1, len(COLS) - 1):        # wide enough for header and numbers; the file name takes the rest
                t.resizeColumnToContents(col)
                t.setColumnWidth(col, min(t.columnWidth(col) + 22, 150))   # room for the sort arrow
        t.setUpdatesEnabled(True)

    def _set_row(self, row, r):
        num = lambda v: -1.0 if v is None else float(v)
        name = r.get("name") or os.path.basename(r["path"])
        items = [SortItem(r["path"], r["path"]),
                 SortItem(short(r["verdict"]), SEVERITY.get(r["verdict"], 9)),
                 SortItem(fmt(r["elong"], ".3f"), num(r["elong"])),
                 SortItem(fmt(r["trail_arcsec"], ".1f"), num(r["trail_arcsec"])),
                 SortItem(fmt(r["fwhm_min_arcsec"], ".2f"), num(r["fwhm_min_arcsec"])),
                 SortItem(fmt(r["pa_R"], ".2f"), num(r["pa_R"])),
                 SortItem(r["folder"] or "", r["folder"] or ""),
                 SortItem(r["night"] or "", r["night"] or ""),
                 SortItem(r.get("time", ""), r.get("time", "")),
                 SortItem(name, name)]
        color = VERDICT_COLORS.get(r["verdict"])
        for col, it in enumerate(items):
            if color is not None:
                it.setBackground(color)
            self.table.setItem(row, col, it)

    def _update_counts(self):
        counts = {v: 0 for v in ORDER}
        for r in self.records.values():
            counts[r["verdict"]] = counts.get(r["verdict"], 0) + 1
        for v, b in self.checks.items():
            b.setText(f"{short(v)} ({counts.get(v, 0)})")

    def visible_rows(self):
        t = self.table
        return [r for r in range(t.rowCount()) if not t.isRowHidden(r)]

    def on_checks(self, *_):
        """A verdict check box was toggled: relist and remember the choice."""
        if self._ready:
            self.apply_filter()
            self._save()

    def apply_filter(self, *_):
        wanted = {v for v, b in self.checks.items() if b.isChecked()}
        self._add_missing(wanted)
        needle = self.search.text().strip().lower()
        t = self.table
        t.setUpdatesEnabled(False)
        shown = 0
        for row in range(t.rowCount()):
            path = t.item(row, COL_PATH).text()
            hide = self.records[path]["verdict"] not in wanted or bool(needle and needle not in path.lower())
            t.setRowHidden(row, hide)
            shown += not hide
        t.setUpdatesEnabled(True)
        self.shown_label.setText(f"显示 {shown} / {len(self.records)}")
        # keep a visible row current, so that something is always shown to delete
        rows = self.visible_rows()
        cur = t.currentItem()
        if rows and (cur is None or t.isRowHidden(cur.row())):
            self._goto(rows[0])
        elif not rows:
            t.clearSelection()
            t.setCurrentItem(None)

    def on_selection(self):
        if not self._ready:
            return
        self._update_delete_button()
        cur = self.table.currentItem()
        if cur is not None and not self.table.isRowHidden(cur.row()):
            self.load(self.table.item(cur.row(), COL_PATH).text())

    def selected_rows(self):
        sm = self.table.selectionModel()
        return sorted({i.row() for i in sm.selectedRows()}) if sm else []

    def _update_delete_button(self, *_):
        n = len(self.selected_rows())
        self.delete_btn.setText(("彻底删除所选" if self.permanent_box.isChecked() else "删除所选") + f" ({n})")
        self.delete_btn.setEnabled(n > 0)

    def step(self, delta):
        rows = self.visible_rows()
        if not rows:
            return
        cur = self.table.currentRow()
        i = rows.index(cur) + delta if cur in rows else (0 if delta > 0 else -1)
        self._goto(rows[min(max(i, 0), len(rows) - 1)])

    def _goto(self, row):
        self.table.setCurrentCell(row, COL_VERDICT)
        self.table.selectRow(row)
        self.table.scrollToItem(self.table.item(row, COL_VERDICT))

    # ---- image

    def load(self, path):
        """Show `path` as the current frame (the file is read shortly after, so
        that holding an arrow key does not start a read for every row passed)."""
        self._pending_path = path
        self._load_timer.start()
        self.status_label.setText(path)
        r = self.records[path]
        note = f"<br><span style='color:#555'>{html.escape(str(r['备注']))}</span>" if r.get("备注") else ""
        ink = VERDICT_INK.get(r["verdict"], "#000000")
        self.info.setText(
            f"<b>{html.escape(os.path.basename(path))}</b><br>"
            f"<span style='color:{ink}'><b>{html.escape(str(r['verdict']))}</b></span>"
            f"&nbsp;&nbsp; 椭圆度 {fmt(r['elong'], '.3f')}"
            f" &nbsp;|&nbsp; 拖尾 {fmt(r['trail_arcsec'], '.1f')}″"
            f" &nbsp;|&nbsp; FWHM {fmt(r['fwhm_min_arcsec'], '.2f')}″"
            f" &nbsp;|&nbsp; 方向一致性 {fmt(r['pa_R'], '.2f')}"
            f" &nbsp;|&nbsp; 同夜中位 {fmt(r['同夜中位椭圆度'], '.3f')}"
            f" &nbsp;|&nbsp; {html.escape(str(r['folder']))} &nbsp; {html.escape(str(r['night']))}{note}")

    def _load_now(self):
        path = self._pending_path
        if path is None or path == self.current_path:
            return
        self.current_path = path
        self.loader.request(path)
        self.cursor_label.setText("正在读取…")

    def on_loaded(self, gen, frame):
        if gen != self.loader.gen or (isinstance(frame, Frame) and frame.path not in self.records):
            return                                   # a newer request, or a file deleted meanwhile
        if not isinstance(frame, Frame):
            self.frame = None
            self.view.clear()
            self.cursor_label.setText(f"读取失败：{frame}")
            return
        self.frame = frame
        self.render()

    def render(self):
        if self.frame is None:
            return
        k = softening(self.stretch.value())
        f = self.frame
        u8 = stretch_lut(f.bg, f.sigma, k)[f.data] if f.data.dtype == np.uint16 \
            else stretch_array(f.data, f.bg, f.sigma, k)
        self.view.set_gray(Image.fromarray(u8))
        self.on_hover(-1, -1, float("nan"))

    def on_stretch(self, *_):
        self._set_stretch_label()
        self.render()

    def on_hover(self, x, y, _value):
        if self.frame is None:
            self.cursor_label.setText(" ")
            return
        f, mode = self.frame, self.view.zoom
        text = MODE_LABEL[mode] + ("" if mode is None else f"（{self.view.scale:.0f} 倍）")
        text += f"    {f.data.shape[1]}×{f.data.shape[0]}    天空背景 {f.bg:.0f} ADU"
        if x >= 0:
            text += f"    x {x}   y {y}   值 {float(f.data[y, x]):.0f} ADU"
        self.cursor_label.setText(text)

    def on_zoom(self, button):
        self.view.set_zoom(self.zoom_buttons[button])
        self.on_hover(-1, -1, float("nan"))

    def set_zoom(self, zoom):
        """Select a display mode (also used by the shortcuts)."""
        for b, z in self.zoom_buttons.items():
            b.setChecked(z == zoom)
        self.view.set_zoom(zoom)
        self.on_hover(-1, -1, float("nan"))

    # ---- rescan

    def rescan(self, first_time=False):
        """`first_time`: the folder was just chosen and has no results yet, so
        measure it straight away instead of asking."""
        if self._scan_thread is not None:
            return                                   # one at a time
        if first_time:
            full = False
        else:
            box = QMessageBox(self)
            box.setWindowTitle("重新扫描")
            box.setIcon(QMessageBox.Question)
            box.setText("先清点数据目录里的 FITS 文件（约 20 秒），把已经不存在的文件从结果表里去掉，"
                        "再测量还没有结果的新文件。")
            box.setInformativeText("要把全部文件都重新测量一遍吗？\n每张约 5 秒，五千多张要 25 分钟左右；只有测量方法变了才需要。")
            only = box.addButton("只测新文件", QMessageBox.AcceptRole)
            every = box.addButton("全部重测", QMessageBox.DestructiveRole)
            box.addButton("取消", QMessageBox.RejectRole)
            box.exec_()
            if box.clickedButton() is every:
                full = True
            elif box.clickedButton() is only:
                full = False
            else:
                return

        self._scan_stop = False
        dlg = self._scan_dlg = QProgressDialog("正在清点文件…", "取消", 0, 0, self)
        dlg.setWindowTitle("重新扫描")
        dlg.setWindowModality(Qt.WindowModal)
        dlg.setMinimumDuration(0)
        dlg.setAutoClose(False)
        dlg.setAutoReset(False)
        dlg.canceled.connect(self._cancel_scan)
        bridge = self._scan_bridge = ScanBridge()
        bridge.progress.connect(self._on_scan_progress)
        bridge.done.connect(self._on_scan_done)

        def run():
            try:
                res = scan_all.rescan(SCAN_WORKERS, full, progress=bridge.progress.emit,
                                      should_stop=lambda: self._scan_stop)
            except Exception as e:
                res = e
            bridge.done.emit(res)

        self._scan_thread = threading.Thread(target=run, daemon=True)
        self._scan_thread.start()
        dlg.show()

    def _cancel_scan(self):
        self._scan_stop = True
        if self._scan_dlg is not None:
            self._scan_dlg.setLabelText("正在取消，等当前的文件测完…")

    def _on_scan_progress(self, done, total, text):
        if self._scan_dlg is not None and not self._scan_stop:
            self._scan_dlg.setLabelText(f"{text}    {done} / {total}")
            self._scan_dlg.setMaximum(total)
            self._scan_dlg.setValue(done)

    def _on_scan_done(self, res):
        if self._scan_dlg is not None:
            self._scan_dlg.close()
            self._scan_dlg = None
        self._scan_thread = None
        if isinstance(res, Exception):
            log_error(traceback.format_exception(type(res), res, res.__traceback__))
            QMessageBox.warning(self, "重新扫描失败", f"{res}\n详情见 viewer_error.log")
            return
        self.reload()
        if res["measured"] or res["pruned"]:
            QMessageBox.information(
                self, "重新扫描完成",
                f"清点到 {res['found']} 个文件。\n"
                f"新测量 {res['measured']} 个（失败 {res['failed']}），"
                f"移除已不存在的记录 {res['pruned']} 条。" + ("\n（已取消，没测完的下次继续）" if res["cancelled"] else ""))
        else:
            self.statusBar().showMessage("重新扫描完成：没有新文件，也没有需要移除的记录", 10000)

    def reload(self):
        """Read the results table again and rebuild the list, keeping an eye on the current frame."""
        keep = self.current_path
        records = load_records() if os.path.exists(review.SCAN) else []
        self.records = {r["path"]: r for r in records}
        self.added = set()
        self.table.setRowCount(0)
        self._update_counts()
        self.apply_filter()
        row = next((r for r in range(self.table.rowCount()) if self.table.item(r, COL_PATH).text() == keep), None)
        if row is not None and not self.table.isRowHidden(row):
            self._goto(row)

    # ---- data folder

    def change_data_root(self):
        """数据文件夹…: work on another folder from now on."""
        if self._scan_thread is not None:
            return
        new = ask_data_root(self, scan_all.ROOT)
        if new is None or os.path.normcase(os.path.normpath(new)) == os.path.normcase(scan_all.ROOT):
            return
        adopt_data_root(new)
        self._set_title()
        self._save()
        self.reload()
        if not os.path.exists(review.SCAN):
            self.rescan(first_time=True)             # nothing measured in this folder yet
        else:
            self.statusBar().showMessage("数据文件夹已更换；结果表对应的是同一批数据，可以直接用", 15000)

    # ---- delete

    def delete_selected(self):
        rows = self.selected_rows()
        if not rows:
            return
        permanent = self.permanent_box.isChecked()
        paths = [self.table.item(r, COL_PATH).text() for r in rows]
        vanished = sum(not os.path.exists(p) for p in paths)
        names = "".join(f"<br>&nbsp;&nbsp;{html.escape(os.path.basename(p))}" for p in paths[:10]) + \
            (f"<br>&nbsp;&nbsp;… 等共 {len(paths)} 个" if len(paths) > 10 else "")
        text = (f"<b>彻底删除 {len(paths)} 个文件，无法恢复！</b>" if permanent
                else f"把 {len(paths)} 个文件<b>移到回收站</b>（之后还能从回收站恢复）：")
        if vanished:
            text += f"<br>其中 {vanished} 个文件已经不存在，只会从列表里去掉。"
        if QMessageBox.warning(self, "确认删除", text + names, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        gone, failed = [], []                        # gone: (path, how)
        for p in paths:
            try:
                if not os.path.exists(p):
                    gone.append((p, "已不存在"))
                elif permanent:
                    os.remove(p)
                    gone.append((p, "彻底删除"))
                else:
                    send2trash.send2trash(p)
                    gone.append((p, "回收站"))
            except Exception as e:
                failed.append((p, e))
        log_deletion(self.records, gone)
        try:
            scan_all.forget([os.path.relpath(p, scan_all.ROOT) for p, _ in gone])
        except Exception as e:
            if gone:
                QMessageBox.warning(self, "扫描结果表没能同步",
                                    f"文件已删除、列表已更新，但 scan_results.csv 里还留着它们的记录：\n{e}")
        gone_rows = {r for r in rows if self.table.item(r, COL_PATH).text() in {p for p, _ in gone}}
        for r in sorted(gone_rows, reverse=True):         # highest first, the other indices stay valid
            self.table.removeRow(r)
        for p, _ in gone:
            self.records.pop(p, None)
        self._update_counts()
        tally = [f"{how} {n} 个" for how, n in Counter(how for _, how in gone).items()]
        if failed:
            tally.append(f"{len(failed)} 个失败")
        self.statusBar().showMessage("，".join(tally), 8000)
        if failed:
            QMessageBox.warning(self, "有些文件没能删除",
                                "".join(f"<br>{html.escape(os.path.basename(p))}：{html.escape(str(e))}"
                                        for p, e in failed[:10]))
        self.apply_filter()
        # carry on with the frame that took the place of the first deleted one
        visible = self.visible_rows()
        if not visible:
            self.current_path = self._pending_path = self.frame = None
            self.view.clear()
            self.info.setText("列表里没有帧了。")
            self.cursor_label.setText(" ")
            return
        first = min(gone_rows) if gone_rows else 0
        after = [r for r in visible if r >= first]
        self._goto(after[0] if after else visible[-1])


def apply_style(app):
    """Microsoft YaHei for readability; selected rows stay clearly visible
    also when the window is not the active one."""
    app.setFont(QFont("Microsoft YaHei", 10))
    app.setStyleSheet(
        "QTableView { selection-background-color: #9cc3ff; selection-color: black; gridline-color: #d0d0d0; }\n"
        "QTableView::item:selected { background: #9cc3ff; color: black; }\n"
        "QTableView::item:hover { background: #eef4ff; }\n")


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "--selftest":
        return selftest(argv[1] if len(argv) > 1 else None)

    app = QApplication.instance() or QApplication(sys.argv[:1])
    apply_style(app)
    root = load_settings().get("data_root")
    if not (isinstance(root, str) and os.path.isdir(root)):
        root = scan_all.ROOT if os.path.isdir(scan_all.ROOT) else None     # the built-in default, where it exists
        if root is None:
            root = ask_data_root(None)
            if root is None:
                return 0                      # the picker was closed: nothing to show
    adopt_data_root(root)
    try:
        records = load_records() if os.path.exists(review.SCAN) else []
    except Exception:
        log_error(traceback.format_exc())
        QMessageBox.critical(None, "拖尾查看器", "读取扫描结果失败。详情见 viewer_error.log")
        return 1
    existing = [r for r in records if os.path.exists(r["path"])]
    win = MainWindow(existing, missing=len(records) - len(existing))
    win.show()
    rows = win.visible_rows()
    if rows:
        win.table.scrollToItem(win.table.item(rows[0], COL_VERDICT))
    if not records:
        win.rescan(first_time=True)            # this data folder is measured for the first time
    return app.exec_()


def remove_tree(path):
    """shutil.rmtree that gives Windows a moment: an antivirus scan or a worker
    process that is still exiting can hold the folder for a short while."""
    for i in range(6):
        shutil.rmtree(path, ignore_errors=True)
        if not os.path.lexists(path):
            return True
        time.sleep(0.5 * (i + 1))
    return not os.path.lexists(path)


def selftest(data_dir=None):
    """Package check, built into the program: 拖尾查看器.exe --selftest [folder].
    Loads the Qt platform plugin, reads and stretches a FITS frame, and runs a
    rescan with worker processes on two copies (nothing in the data folder is
    written). Writes selftest_report.txt next to the program; returns 0 when
    every step works."""
    import astropy
    import multiprocessing
    import scipy
    from PyQt5.QtCore import QT_VERSION_STR
    import PIL
    lines, state = [], {"ok": True}

    def step(name, cond, detail=""):
        state["ok"] = state["ok"] and bool(cond)
        lines.append(("PASS " if cond else "FAIL ") + name + (f"   [{detail}]" if detail else ""))

    lines += [f"{time.strftime('%Y-%m-%d %H:%M:%S')}  拖尾查看器自检",
              f"packaged: {appdir.is_frozen()}   Python {sys.version.split()[0]}   program: {sys.executable}",
              f"program folder: {HERE}",
              f"Qt {QT_VERSION_STR}   numpy {np.__version__}   scipy {scipy.__version__}   pandas {pd.__version__}"
              f"   astropy {astropy.__version__}   Pillow {PIL.__version__}"
              f"   process start: {multiprocessing.get_start_method()}"]
    for stale in glob.glob(os.path.join(tempfile.gettempdir(), "autofilter_selftest_*")):
        if time.time() - os.path.getmtime(stale) > 3600:      # an earlier check that could not clean up
            remove_tree(stale)
    tmp = tempfile.mkdtemp(prefix="autofilter_selftest_")
    saved = (scan_all.ROOT, scan_all.OUT, survey_headers.OUT, review.SCAN)
    try:
        app = QApplication.instance() or QApplication(sys.argv[:1])     # loads the windows platform plugin
        step("Qt platform plugin", app.platformName() in ("windows", "qwindows"), app.platformName())

        data_dir = os.path.normpath(data_dir or scan_all.ROOT)
        files = [p for p in survey_headers.find_files(data_dir) if os.path.getsize(p) > 5_000_000][:2]
        step("two FITS frames found to copy", len(files) == 2, data_dir)
        if len(files) == 2:
            data = os.path.join(tmp, "data", "TargetA")
            os.makedirs(data)
            copies = [os.path.join(data, f"Selftest_{i}_{os.path.basename(p)}") for i, p in enumerate(files)]
            for src, dst in zip(files, copies):
                shutil.copy2(src, dst)
            frame = read_frame(copies[0])
            step("FITS frame read", frame.data.ndim == 2 and frame.data.size > 1_000_000,
                 f"{frame.data.dtype} {frame.data.shape}")
            step("stretch lookup", stretch_lut(frame.bg, frame.sigma, 8.0)[frame.data].shape == frame.data.shape)
            out, _ = tm.frame_metrics(copies[1])
            step("one frame measured", out["n_stars"] > 0 and np.isfinite(out["elong"]),
                 f"{out['n_stars']} stars, elongation {out['elong']:.3f}")

            scan_all.ROOT = review.ROOT = survey_headers.ROOT = data     # the private copies only
            scan_all.OUT = review.SCAN = os.path.join(tmp, "scan_results.csv")
            survey_headers.OUT = os.path.join(tmp, "headers.csv")
            info = scan_all.rescan(workers=2)
            step("rescan measured both copies with worker processes", info["measured"] == 2 and info["failed"] == 0,
                 str(info))
            recs = load_records()
            step("records load with a verdict", len(recs) == 2 and all(r["verdict"] in SEVERITY for r in recs),
                 str([(r["verdict"], round(r["elong"], 3)) for r in recs]))
            os.remove(copies[0])
            info = scan_all.rescan(workers=2)
            step("row of a deleted file is pruned", info["pruned"] == 1 and len(load_records()) == 1, str(info))
            step("forget() drops a row", scan_all.forget([os.path.relpath(copies[1], data)]) == 1)
    except Exception:
        state["ok"] = False
        lines.append("FAIL exception\n" + traceback.format_exc())
    finally:
        scan_all.ROOT, scan_all.OUT, survey_headers.OUT, review.SCAN = saved
        scan_all.ROOT = review.ROOT = survey_headers.ROOT = saved[0]
        time.sleep(1.0)                                  # let the worker processes finish exiting
        lines.append(("PASS " if remove_tree(tmp) else "FAIL ") + "temporary copies removed")
    lines.append("RESULT: " + ("all steps passed" if state["ok"] else "SOME STEPS FAILED"))
    try:
        with open(SELFTEST_REPORT, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
    except OSError:
        state["ok"] = False
    if sys.stdout is not None:
        print("\n".join(lines), flush=True)
    return 0 if state["ok"] else 1


def _hook(exc_type, exc, tb):
    """PyQt aborts on an exception inside a slot; log it and keep the window alive instead."""
    log_error("".join(traceback.format_exception(exc_type, exc, tb)))
    try:
        QMessageBox.warning(None, "拖尾查看器出错", f"出了个错，已记到 viewer_error.log：\n{exc}")
    except Exception:
        pass


if __name__ == "__main__":
    import multiprocessing
    multiprocessing.freeze_support()      # packaged program: the scan's worker processes start through here
    sys.excepthook = _hook
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception:
        log_error(traceback.format_exc())
        if sys.platform == "win32":
            ctypes.windll.user32.MessageBoxW(0, "拖尾查看器启动失败，详情见 viewer_error.log", "拖尾查看器", 0x10)
