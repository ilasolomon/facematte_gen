#!/usr/bin/env python3
"""Facematte In-Between Generator: a GUI for SDF in-between generation."""
import json
import os
import sys
import tempfile
import threading
import traceback
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import Qt, Signal, Slot

from facematte_gen import images, interp

# -- About box: edit these freely ---------------------------------------------
APP_NAME = "Facematte In-Between Generator"
APP_VERSION = "1.0"
ABOUT_DETAILS = "ICON Creative Studio | Ila S. & Claude"  # optional extra line(s) for the About box, e.g. credits or a URL

# Help notes live in facematte_gen/help.md (Markdown), shown by Help → Help notes.
HELP_FILE = Path(__file__).resolve().parent / "facematte_gen" / "help.md"
# ------------------------------------------------------------------------------

APP = APP_NAME
FORMAT_ITEMS = [("Same as input", "same"), ("PNG", "png"), ("TIFF", "tiff"),
                ("OpenEXR", "exr"), ("JPEG", "jpeg")]
DEPTH_LABELS = {8: "8-bit", 16: "16-bit", 32: "32-bit float"}
EXR_DEPTH_LABELS = {16: "16-bit half", 32: "32-bit float"}
FILE_FILTER = "Images (" + " ".join("*" + e for e in images.READ_EXTS) + ")"
SESSION_EXT = ".fmsession"
SESSION_FILTER = f"Facematte sessions (*{SESSION_EXT});;All files (*)"
SESSION_APP = "facematte_gen"
SESSION_VERSION = 1
MAX_RECENT = 10


def to_qimage(rgb8):
    h, w = rgb8.shape[:2]
    rgb8 = np.ascontiguousarray(rgb8)
    return QtGui.QImage(rgb8.data, w, h, 3 * w, QtGui.QImage.Format_RGB888).copy()


def inside(child, parent):
    try:
        Path(child).resolve().relative_to(Path(parent).resolve())
        return True
    except ValueError:
        return False


class Background(QtCore.QObject):
    """One worker thread for palette detection and previews; results are
    delivered back on the GUI thread."""
    _deliver = Signal(object, object)

    def __init__(self):
        super().__init__()
        self._pool = ThreadPoolExecutor(max_workers=1)
        self._deliver.connect(self._call)

    @Slot(object, object)
    def _call(self, callback, value):
        callback(value)

    def submit(self, fn, on_done, on_error):
        def task():
            try:
                value = fn()
            except Exception as e:  # reported in the GUI
                traceback.print_exc()
                self._deliver.emit(on_error, e)
            else:
                self._deliver.emit(on_done, value)
        self._pool.submit(task)


class RunThread(QtCore.QThread):
    """Runs interp.run (export or quick GIF) off the GUI thread."""
    progress = Signal(int, int, str)
    message = Signal(str)
    succeeded = Signal(object)
    failed = Signal(str)

    def __init__(self, kwargs):
        super().__init__()
        self.kwargs = kwargs
        self._cancel = threading.Event()

    def cancel(self):
        self._cancel.set()

    def run(self):
        try:
            result = interp.run(progress=self.progress.emit, log=self.message.emit,
                                cancel=self._cancel.is_set, **self.kwargs)
        except interp.Cancelled:
            self.failed.emit("Cancelled.")
        except Exception as e:
            traceback.print_exc()
            self.failed.emit(f"{type(e).__name__}: {e}")
        else:
            self.succeeded.emit(result)


THEMES = (("system", "System"), ("light", "Light"), ("dark", "Dark"))


def dark_palette():
    P, C = QtGui.QPalette, QtGui.QColor
    pal = P()
    for role, color in [
        (P.Window, "#2b2b2e"), (P.WindowText, "#e6e6e6"), (P.Base, "#1f1f22"),
        (P.AlternateBase, "#29292d"), (P.ToolTipBase, "#3a3a3e"), (P.ToolTipText, "#e6e6e6"),
        (P.Text, "#e6e6e6"), (P.Button, "#38383c"), (P.ButtonText, "#e6e6e6"),
        (P.BrightText, "#ff6b6b"), (P.Link, "#5aa2ff"), (P.Highlight, "#3d7ee0"),
        (P.HighlightedText, "#ffffff"), (P.PlaceholderText, "#8a8a8f"),
        (P.Light, "#4a4a4f"), (P.Midlight, "#404044"), (P.Mid, "#333337"),
        (P.Dark, "#1a1a1c"), (P.Shadow, "#000000"),
    ]:
        pal.setColor(role, C(color))
    for role in (P.WindowText, P.Text, P.ButtonText):
        pal.setColor(P.Disabled, role, C("#75757a"))
    pal.setColor(P.Disabled, P.Base, C("#262629"))
    pal.setColor(P.Disabled, P.Button, C("#303034"))
    pal.setColor(P.Disabled, P.Highlight, C("#4a4a4f"))
    return pal


def apply_theme(theme):
    app = QtWidgets.QApplication.instance()
    dark = theme == "dark" or (
        theme == "system" and app.styleHints().colorScheme() == Qt.ColorScheme.Dark)
    app.setPalette(dark_palette() if dark else app.style().standardPalette())


class Section(QtWidgets.QWidget):
    """A settings group whose body folds away under its header."""

    def __init__(self, title):
        super().__init__()
        self.title = title
        self.button = QtWidgets.QToolButton()
        self.button.setText(title)
        self.button.setCheckable(True)
        self.button.setChecked(True)
        self.button.setAutoRaise(True)
        self.button.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        self.button.setArrowType(Qt.DownArrow)
        self.button.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Fixed)
        font = self.button.font()
        font.setBold(True)
        self.button.setFont(font)
        self.body = QtWidgets.QFrame()
        self.body.setFrameShape(QtWidgets.QFrame.StyledPanel)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        layout.addWidget(self.button)
        layout.addWidget(self.body)
        self.button.toggled.connect(self.set_expanded)

    def set_expanded(self, expanded):
        self.button.setChecked(expanded)
        self.button.setArrowType(Qt.DownArrow if expanded else Qt.RightArrow)
        self.body.setVisible(expanded)

    def is_expanded(self):
        return self.button.isChecked()


class ImageView(QtWidgets.QWidget):
    def __init__(self, message=""):
        super().__init__()
        self._image = None
        self._message = message
        self.setMinimumSize(320, 320)
        self.setSizePolicy(QtWidgets.QSizePolicy.Expanding, QtWidgets.QSizePolicy.Expanding)

    def set_image(self, image):
        self._image, self._message = image, ""
        self.update()

    def set_message(self, text, keep_image=False):
        self._message = text
        if not keep_image:
            self._image = None
        self.update()

    def paintEvent(self, event):
        p = QtGui.QPainter(self)
        p.fillRect(self.rect(), QtGui.QColor(30, 30, 32))
        if self._image is not None:
            r = QtCore.QRect(QtCore.QPoint(0, 0),
                             self._image.size().scaled(self.size(), Qt.KeepAspectRatio))
            r.moveCenter(self.rect().center())
            p.setRenderHint(QtGui.QPainter.SmoothPixmapTransform)
            p.drawImage(r, self._image)
        if self._message:
            p.setPen(QtGui.QColor(220, 220, 220))
            box = self.rect().adjusted(12, 12, -12, -12)
            if self._image is not None:
                p.fillRect(QtCore.QRect(0, 0, self.width(), 28), QtGui.QColor(0, 0, 0, 160))
                p.drawText(QtCore.QRect(10, 0, self.width() - 20, 28),
                           Qt.AlignVCenter | Qt.AlignLeft, self._message)
            else:
                p.drawText(box, Qt.AlignCenter | Qt.TextWordWrap, self._message)


class Swatches(QtWidgets.QWidget):
    def __init__(self):
        super().__init__()
        self._layout = QtWidgets.QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.set_text("No palette yet")

    def _clear(self):
        while self._layout.count():
            w = self._layout.takeAt(0).widget()
            if w:
                w.deleteLater()

    def set_text(self, text):
        self._clear()
        label = QtWidgets.QLabel(text)
        label.setStyleSheet("color: gray")
        self._layout.addWidget(label)
        self._layout.addStretch()

    def set_palette(self, palette):
        self._clear()
        for hexcode, cov in zip(palette.hex(), palette.coverage):
            chip = QtWidgets.QLabel()
            chip.setFixedSize(34, 22)
            chip.setStyleSheet(f"background: {hexcode}; border: 1px solid #888; border-radius: 3px")
            chip.setToolTip(f"{hexcode}  ·  {cov * 100:.1f}% of pixels")
            self._layout.addWidget(chip)
        self._layout.addStretch()


class KeyframeList(QtWidgets.QListWidget):
    changed = Signal()

    def __init__(self):
        super().__init__()
        self.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.setDragDropMode(QtWidgets.QAbstractItemView.InternalMove)
        self.setAlternatingRowColors(True)
        self.model().rowsMoved.connect(lambda *a: self.changed.emit())

    def paths(self):
        return [Path(self.item(i).data(Qt.UserRole)) for i in range(self.count())]

    def set_paths(self, paths):
        self.clear()
        self.add_paths(paths)

    def add_paths(self, paths):
        existing = {str(p) for p in self.paths()}
        for p in paths:
            if str(p) in existing or not images.is_image(p):
                continue
            item = QtWidgets.QListWidgetItem(Path(p).name)
            item.setData(Qt.UserRole, str(p))
            item.setToolTip(str(p))
            self.addItem(item)
        self.changed.emit()

    def remove_selected(self):
        for item in self.selectedItems():
            self.takeItem(self.row(item))
        self.changed.emit()

    def sort_by_name(self):
        self.set_paths(sorted(self.paths(), key=interp.natural_key))


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(APP)
        self.setAcceptDrops(True)
        self.settings = QtCore.QSettings("facematte_gen", "facematte_gen")
        self.bg = Background()
        self.engine = interp.PreviewEngine()
        self.palette = None
        self.palette_error = None
        self._palette_token = 0
        self._preview_busy = False
        self._preview_pending = None
        self._frame_cache = {}
        self.run_thread = None
        self.playing = False
        self.session_path = None
        self._dirty = False
        self._loading = False

        self._build_ui()
        self._defaults = self._values()
        self._build_menu()
        self._restore()
        self._connect()
        self._update_format_controls()
        self._update_gif_path()
        self._on_keyframes_changed()
        self._set_dirty(self.settings.value("session_dirty") in (True, "true"))

    # -- UI construction -----------------------------------------------------

    def _build_ui(self):
        splitter = QtWidgets.QSplitter()
        self.setCentralWidget(splitter)

        controls = QtWidgets.QWidget()
        form = QtWidgets.QVBoxLayout(controls)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(controls)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        left = QtWidgets.QWidget()
        left_layout = QtWidgets.QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 0, 0)
        left_layout.addWidget(scroll, 1)
        left_layout.addWidget(self._build_run_box())
        splitter.addWidget(left)
        splitter.addWidget(self._build_preview())
        splitter.setStretchFactor(1, 1)

        form.addWidget(self._build_keyframes_box())
        form.addWidget(self._build_inbetween_box())
        form.addWidget(self._build_shape_box())
        form.addWidget(self._build_palette_box())
        form.addWidget(self._build_output_box())
        form.addWidget(self._build_gif_box())
        form.addStretch()
        self.sections = controls.findChildren(Section)
        width = max(500, controls.sizeHint().width())
        controls.setMinimumWidth(width)
        scroll.setMinimumWidth(width + scroll.verticalScrollBar().sizeHint().width() + 4)
        splitter.setSizes([width + 30, 1000])

    def _build_menu(self):
        file = self.menuBar().addMenu("&File")
        file.addAction("&New session", QtGui.QKeySequence.New, self.new_session)
        file.addAction("&Open session…", QtGui.QKeySequence.Open, self.open_session)
        self.recent_menu = file.addMenu("Open &recent")
        self.recent_menu.aboutToShow.connect(self._fill_recent_menu)
        file.addSeparator()
        file.addAction("&Save session", QtGui.QKeySequence.Save, self.save_session)
        file.addAction("Save session &as…", QtGui.QKeySequence.SaveAs, self.save_session_as)
        file.addSeparator()
        file.addAction("&Quit", QtGui.QKeySequence.Quit, self.close)

        view = self.menuBar().addMenu("&View")
        theme_menu = view.addMenu("Theme")
        self.theme_group = QtGui.QActionGroup(self)
        self.theme_actions = {}
        for key, label in THEMES:
            action = theme_menu.addAction(label)
            action.setCheckable(True)
            action.setData(key)
            self.theme_group.addAction(action)
            self.theme_actions[key] = action
        self.theme_group.triggered.connect(lambda a: self.set_theme(a.data()))
        QtWidgets.QApplication.instance().styleHints().colorSchemeChanged.connect(
            lambda *_: self.theme == "system" and apply_theme("system"))
        view.addSeparator()
        view.addAction("Expand all sections", lambda: self._expand_all(True))
        view.addAction("Collapse all sections", lambda: self._expand_all(False))

        help_menu = self.menuBar().addMenu("&Help")
        help_menu.addAction("&Help notes", QtGui.QKeySequence.HelpContents, self.show_help)
        help_menu.addSeparator()
        help_menu.addAction(f"&About {APP_NAME}", self.show_about)
        self.help_dialog = None

    def show_help(self):
        if self.help_dialog is None:
            self.help_dialog = QtWidgets.QDialog(self)
            self.help_dialog.setWindowTitle(f"{APP_NAME} — Help")
            self.help_dialog.resize(760, 720)
            layout = QtWidgets.QVBoxLayout(self.help_dialog)
            self.help_text = QtWidgets.QTextBrowser()
            self.help_text.setOpenExternalLinks(True)
            layout.addWidget(self.help_text)
            close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Close)
            close.rejected.connect(self.help_dialog.close)
            layout.addWidget(close)
        try:  # re-read each time, so edits to help.md show up without a restart
            self.help_text.setMarkdown(HELP_FILE.read_text(encoding="utf-8"))
        except OSError as e:
            self.help_text.setPlainText(f"Help notes not found:\n{HELP_FILE}\n\n{e}")
        self.help_dialog.show()
        self.help_dialog.raise_()
        self.help_dialog.activateWindow()

    def show_about(self):
        text = f"<h3>{APP_NAME}</h3><p>Version {APP_VERSION}</p>"
        if ABOUT_DETAILS:
            text += "<p>" + ABOUT_DETAILS.replace("\n", "<br>") + "</p>"
        QtWidgets.QMessageBox.about(self, f"About {APP_NAME}", text)

    def set_theme(self, theme):
        self.theme = theme if theme in self.theme_actions else "dark"
        self.theme_actions[self.theme].setChecked(True)
        apply_theme(self.theme)

    def _expand_all(self, expanded):
        for section in self.sections:
            section.set_expanded(expanded)

    def _build_keyframes_box(self):
        box = Section("Keyframes")
        layout = QtWidgets.QVBoxLayout(box.body)
        self.keys = KeyframeList()
        self.keys.setMinimumHeight(140)
        layout.addWidget(self.keys)
        row = QtWidgets.QHBoxLayout()
        self.btn_add_files = QtWidgets.QPushButton("Add files…")
        self.btn_add_folder = QtWidgets.QPushButton("Add folder…")
        self.btn_remove = QtWidgets.QPushButton("Remove")
        self.btn_clear = QtWidgets.QPushButton("Clear")
        self.btn_sort = QtWidgets.QPushButton("Sort")
        self.btn_sort.setToolTip("Sort by file name (natural order)")
        for b in (self.btn_add_files, self.btn_add_folder, self.btn_remove, self.btn_clear, self.btn_sort):
            row.addWidget(b)
        layout.addLayout(row)
        self.keys_info = QtWidgets.QLabel()
        self.keys_info.setStyleSheet("color: gray")
        self.keys_info.setWordWrap(True)
        layout.addWidget(self.keys_info)
        return box

    def _build_inbetween_box(self):
        box = Section("In-betweens")
        f = QtWidgets.QFormLayout(box.body)
        self.n_spin = QtWidgets.QSpinBox()
        self.n_spin.setRange(1, 9999)
        self.n_spin.setValue(8)
        self.n_spin.setToolTip("Frames generated between each pair of keyframes")
        f.addRow("In-betweens per pair", self.n_spin)
        self.easing = QtWidgets.QComboBox()
        for key, (label, _) in interp.EASINGS.items():
            self.easing.addItem(label, key)
        f.addRow("Easing", self.easing)
        self.include_keys = QtWidgets.QCheckBox("Write keyframes into the sequence")
        self.include_keys.setChecked(True)
        f.addRow(self.include_keys)
        self.keep_keys = QtWidgets.QCheckBox("Keep original keyframe pixels")
        self.keep_keys.setToolTip("Copy keyframes untouched instead of re-rendering them "
                                  "with the same edge treatment as the in-betweens")
        f.addRow(self.keep_keys)
        return box

    def _build_shape_box(self):
        box = Section("Shape")
        f = QtWidgets.QFormLayout(box.body)
        self.softness = QtWidgets.QDoubleSpinBox()
        self.softness.setRange(0, 16)
        self.softness.setSingleStep(0.25)
        self.softness.setValue(1.0)
        self.softness.setSuffix(" px")
        self.softness.setToolTip("Width of the anti-aliased edge. 0 = hard edges using "
                                 "only the palette colors.")
        f.addRow("Edge softness", self.softness)
        self.smooth = QtWidgets.QDoubleSpinBox()
        self.smooth.setRange(0, 200)
        self.smooth.setSingleStep(1)
        self.smooth.setSuffix(" px")
        self.smooth.setToolTip("Rounds corners and thin slivers in the in-betweens. Fades "
                               "out towards the keyframes, so they stay exact.")
        f.addRow("Shape smoothing", self.smooth)
        self.island = QtWidgets.QSpinBox()
        self.island.setRange(0, 10_000_000)
        self.island.setSingleStep(100)
        self.island.setSuffix(" px²")
        self.island.setSpecialValueText("off")
        self.island.setToolTip("Removes stray islands smaller than this area that appear "
                               "while shapes melt. Small features that exist in the "
                               "keyframes are kept.")
        f.addRow("Speck cleanup", self.island)
        return box

    def _build_palette_box(self):
        box = Section("Palette")
        f = QtWidgets.QFormLayout(box.body)
        self.swatches = Swatches()
        f.addRow("Detected", self.swatches)
        self.min_cov = QtWidgets.QDoubleSpinBox()
        self.min_cov.setRange(0.0, 20.0)
        self.min_cov.setDecimals(3)
        self.min_cov.setSingleStep(0.05)
        self.min_cov.setValue(0.1)
        self.min_cov.setSuffix(" %")
        self.min_cov.setToolTip("Ignore colors covering less than this share of the image "
                                "(anti-aliasing, compression noise)")
        f.addRow("Min. coverage", self.min_cov)
        self.merge_tol = QtWidgets.QDoubleSpinBox()
        self.merge_tol.setRange(0, 255)
        self.merge_tol.setValue(24)
        self.merge_tol.setToolTip("Colors closer than this (8-bit RGB distance) count as one. "
                                  "Raise it for JPEG input.")
        f.addRow("Merge tolerance", self.merge_tol)
        self.max_colors = QtWidgets.QSpinBox()
        self.max_colors.setRange(1, 32)
        self.max_colors.setValue(8)
        f.addRow("Max. colors", self.max_colors)
        self.linear = QtWidgets.QCheckBox("Float images (EXR, 32-bit TIFF) are linear")
        self.linear.setChecked(True)
        self.linear.setToolTip("Used when converting between float and 8/16-bit formats "
                               "and for previews")
        f.addRow(self.linear)
        return box

    def _build_output_box(self):
        box = Section("Export")
        f = QtWidgets.QFormLayout(box.body)
        row = QtWidgets.QHBoxLayout()
        self.out_dir = QtWidgets.QLineEdit()
        self.out_dir.setPlaceholderText("Choose an output folder")
        self.btn_out = QtWidgets.QPushButton("Browse…")
        row.addWidget(self.out_dir)
        row.addWidget(self.btn_out)
        f.addRow("Folder", row)
        self.fmt = QtWidgets.QComboBox()
        for label, key in FORMAT_ITEMS:
            self.fmt.addItem(label, key)
        f.addRow("Format", self.fmt)
        self.depth = QtWidgets.QComboBox()
        f.addRow("Bit depth", self.depth)
        self.jpeg_q = QtWidgets.QSpinBox()
        self.jpeg_q.setRange(1, 100)
        self.jpeg_q.setValue(95)
        f.addRow("JPEG quality", self.jpeg_q)
        self.scale = QtWidgets.QComboBox()
        for pct in (100, 75, 50, 25):
            self.scale.addItem(f"{pct}%", pct / 100)
        self.scale.setToolTip("Resolution of the exported frames relative to the keyframes")
        f.addRow("Resolution", self.scale)
        self.prefix = QtWidgets.QLineEdit("inbetween_")
        f.addRow("File prefix", self.prefix)
        num = QtWidgets.QHBoxLayout()
        self.start = QtWidgets.QSpinBox()
        self.start.setRange(0, 10_000_000)
        self.start.setValue(1)
        self.pad = QtWidgets.QSpinBox()
        self.pad.setRange(1, 10)
        self.pad.setValue(4)
        num.addWidget(QtWidgets.QLabel("start"))
        num.addWidget(self.start)
        num.addWidget(QtWidgets.QLabel("digits"))
        num.addWidget(self.pad)
        num.addStretch()
        f.addRow("Numbering", num)
        self.name_example = QtWidgets.QLabel()
        self.name_example.setStyleSheet("color: gray")
        f.addRow("", self.name_example)
        return box

    def _build_gif_box(self):
        box = Section("GIF preview")
        f = QtWidgets.QFormLayout(box.body)
        self.gif_on = QtWidgets.QCheckBox("Write a preview GIF with each export")
        self.gif_on.setChecked(True)
        f.addRow(self.gif_on)
        self.gif_auto = QtWidgets.QCheckBox("Next to the export folder (<folder>_preview.gif)")
        self.gif_auto.setChecked(True)
        f.addRow(self.gif_auto)
        row = QtWidgets.QHBoxLayout()
        self.gif_path = QtWidgets.QLineEdit()
        self.btn_gif = QtWidgets.QPushButton("Browse…")
        row.addWidget(self.gif_path)
        row.addWidget(self.btn_gif)
        f.addRow("File", row)
        self.gif_size = QtWidgets.QSpinBox()
        self.gif_size.setRange(64, 4096)
        self.gif_size.setSingleStep(64)
        self.gif_size.setValue(512)
        self.gif_size.setSuffix(" px")
        f.addRow("Size", self.gif_size)
        self.gif_fps = QtWidgets.QDoubleSpinBox()
        self.gif_fps.setRange(1, 50)
        self.gif_fps.setValue(12)
        self.gif_fps.setSuffix(" fps")
        f.addRow("Speed", self.gif_fps)
        self.gif_mode = QtWidgets.QComboBox()
        for mode in interp.GIF_MODES:
            self.gif_mode.addItem(mode.capitalize(), mode)
        f.addRow("Playback", self.gif_mode)
        return box

    def _build_run_box(self):
        box = QtWidgets.QWidget()
        layout = QtWidgets.QVBoxLayout(box)
        self.progress = QtWidgets.QProgressBar()
        self.progress.setFormat("%v / %m  %p%")
        self.progress.setValue(0)
        self.progress.setTextVisible(False)
        self.status = QtWidgets.QLabel("Ready")
        self.status.setStyleSheet("color: gray")
        row = QtWidgets.QHBoxLayout()
        self.btn_export = QtWidgets.QPushButton("Export")
        self.btn_export.setDefault(True)
        self.btn_export.setMinimumHeight(34)
        font = self.btn_export.font()
        font.setBold(True)
        self.btn_export.setFont(font)
        self.btn_cancel = QtWidgets.QPushButton("Cancel")
        self.btn_cancel.setEnabled(False)
        self.btn_open = QtWidgets.QPushButton("Open folder")
        row.addWidget(self.btn_export, 2)
        row.addWidget(self.btn_cancel, 1)
        row.addWidget(self.btn_open, 1)
        layout.addWidget(self.progress)
        layout.addWidget(self.status)
        layout.addLayout(row)
        return box

    def _build_preview(self):
        self.tabs = QtWidgets.QTabWidget()

        frame_tab = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(frame_tab)
        top = QtWidgets.QHBoxLayout()
        self.pair = QtWidgets.QComboBox()
        self.pair.setMinimumContentsLength(18)
        self.preview_res = QtWidgets.QComboBox()
        for px in (512, 1024, 2048):
            self.preview_res.addItem(f"{px} px", px)
        self.preview_res.setCurrentIndex(1)
        self.preview_res.setToolTip("Preview resolution (export always uses the full resolution)")
        top.addWidget(QtWidgets.QLabel("Pair"))
        top.addWidget(self.pair, 1)
        top.addWidget(QtWidgets.QLabel("Preview"))
        top.addWidget(self.preview_res)
        v.addLayout(top)
        self.view = ImageView("Add at least two keyframes to see a preview")
        v.addWidget(self.view, 1)
        bottom = QtWidgets.QHBoxLayout()
        self.btn_play = QtWidgets.QPushButton("Play")
        self.btn_play.setCheckable(True)
        self.btn_play.setFixedWidth(70)
        self.slider = QtWidgets.QSlider(Qt.Horizontal)
        self.frame_label = QtWidgets.QLabel()
        self.frame_label.setMinimumWidth(210)
        bottom.addWidget(self.btn_play)
        bottom.addWidget(self.slider, 1)
        bottom.addWidget(self.frame_label)
        v.addLayout(bottom)
        self.tabs.addTab(frame_tab, "Frame preview")

        gif_tab = QtWidgets.QWidget()
        g = QtWidgets.QVBoxLayout(gif_tab)
        self.gif_view = ImageView("No GIF yet: export, or build a quick preview GIF.")
        g.addWidget(self.gif_view, 1)
        row = QtWidgets.QHBoxLayout()
        self.btn_quick_gif = QtWidgets.QPushButton("Build preview GIF")
        self.btn_quick_gif.setToolTip("Renders the whole sequence at GIF size only, without "
                                      "exporting frames (fast)")
        self.btn_open_gif = QtWidgets.QPushButton("Open in viewer")
        self.gif_file_label = QtWidgets.QLabel()
        self.gif_file_label.setStyleSheet("color: gray")
        row.addWidget(self.btn_quick_gif)
        row.addWidget(self.btn_open_gif)
        row.addWidget(self.gif_file_label, 1)
        g.addLayout(row)
        self.tabs.addTab(gif_tab, "GIF preview")

        self.log = QtWidgets.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(5000)
        self.tabs.addTab(self.log, "Log")

        self.movie = None
        self.play_timer = QtCore.QTimer(self)
        self.palette_timer = QtCore.QTimer(self)
        self.palette_timer.setSingleShot(True)
        self.palette_timer.setInterval(300)
        return self.tabs

    def _connect(self):
        for w in self._persisted().values():
            if isinstance(w, (QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox)):
                w.valueChanged.connect(self._mark_dirty)
            elif isinstance(w, QtWidgets.QCheckBox):
                w.toggled.connect(self._mark_dirty)
            elif isinstance(w, QtWidgets.QLineEdit):
                w.textChanged.connect(self._mark_dirty)
            else:
                w.currentIndexChanged.connect(self._mark_dirty)
        self.keys.changed.connect(self._mark_dirty)
        self.btn_add_files.clicked.connect(self._add_files)
        self.btn_add_folder.clicked.connect(self._add_folder)
        self.btn_remove.clicked.connect(self.keys.remove_selected)
        self.btn_clear.clicked.connect(lambda: self.keys.set_paths([]))
        self.btn_sort.clicked.connect(self.keys.sort_by_name)
        self.keys.changed.connect(self._on_keyframes_changed)

        for w in (self.min_cov, self.merge_tol):
            w.valueChanged.connect(self._schedule_palette)
        self.max_colors.valueChanged.connect(self._schedule_palette)
        self.linear.toggled.connect(self._schedule_palette)
        self.palette_timer.timeout.connect(self._detect_palette)

        for w in (self.n_spin,):
            w.valueChanged.connect(self._on_n_changed)
        for w in (self.softness, self.smooth):
            w.valueChanged.connect(self._on_render_params_changed)
        self.island.valueChanged.connect(self._on_render_params_changed)
        self.easing.currentIndexChanged.connect(self._on_render_params_changed)
        self.keep_keys.toggled.connect(self._on_render_params_changed)
        self.scale.currentIndexChanged.connect(self._on_render_params_changed)
        self.include_keys.toggled.connect(self._update_info)
        self.preview_res.currentIndexChanged.connect(self._on_render_params_changed)
        self.pair.currentIndexChanged.connect(self._on_render_params_changed)
        self.slider.valueChanged.connect(self._request_preview)

        self.btn_out.clicked.connect(self._choose_out)
        self.out_dir.textChanged.connect(self._update_gif_path)
        self.out_dir.textChanged.connect(self._update_info)
        self.fmt.currentIndexChanged.connect(self._update_format_controls)
        self.depth.currentIndexChanged.connect(self._update_info)
        for w in (self.prefix,):
            w.textChanged.connect(self._update_info)
        self.start.valueChanged.connect(self._update_info)
        self.pad.valueChanged.connect(self._update_info)
        self.gif_auto.toggled.connect(self._update_gif_path)
        self.btn_gif.clicked.connect(self._choose_gif)

        self.btn_play.toggled.connect(self._toggle_play)
        self.play_timer.timeout.connect(self._advance_play)
        self.gif_fps.valueChanged.connect(self._update_play_interval)

        self.btn_export.clicked.connect(self._export)
        self.btn_cancel.clicked.connect(self._cancel)
        self.btn_open.clicked.connect(self._open_out)
        self.btn_quick_gif.clicked.connect(self._quick_gif)
        self.btn_open_gif.clicked.connect(self._open_gif)

    # -- settings ------------------------------------------------------------

    def _persisted(self):
        return {
            "n": self.n_spin, "easing": self.easing, "include_keys": self.include_keys,
            "keep_keys": self.keep_keys, "softness": self.softness, "smooth": self.smooth,
            "island": self.island, "min_cov": self.min_cov, "merge_tol": self.merge_tol,
            "max_colors": self.max_colors, "linear": self.linear, "out_dir": self.out_dir,
            "fmt": self.fmt, "depth": self.depth, "jpeg_q": self.jpeg_q, "scale": self.scale,
            "prefix": self.prefix, "start": self.start, "pad": self.pad,
            "gif_on": self.gif_on, "gif_auto": self.gif_auto, "gif_path": self.gif_path,
            "gif_size": self.gif_size, "gif_fps": self.gif_fps, "gif_mode": self.gif_mode,
            "preview_res": self.preview_res,
        }

    def _values(self):
        return {name: widget_value(w) for name, w in self._persisted().items()}

    def _apply_values(self, values):
        for name, w in self._persisted().items():
            if name in values and values[name] is not None:
                set_widget_value(w, values[name])
                if name == "fmt":  # depth choices depend on the format
                    self._update_format_controls()

    def _restore(self):
        s = self.settings
        self._apply_values({name: s.value(name) for name in self._persisted()})
        keys = s.value("keyframes") or []
        if isinstance(keys, str):
            keys = [keys]
        self.keys.set_paths([Path(k) for k in keys if Path(k).exists()])
        self.set_theme(s.value("theme", "dark"))
        collapsed = s.value("collapsed") or []
        if isinstance(collapsed, str):
            collapsed = [collapsed]
        for section in self.sections:
            section.set_expanded(section.title not in collapsed)
        session = s.value("session_path")
        if session and Path(session).exists():
            self.session_path = Path(session)
        geometry = s.value("geometry")
        if geometry is not None:
            self.restoreGeometry(geometry)
        else:
            self.resize(1400, 900)

    def closeEvent(self, event):
        if self.run_thread and self.run_thread.isRunning():
            if QtWidgets.QMessageBox.question(self, APP, "A job is running. Cancel it and quit?") \
                    != QtWidgets.QMessageBox.Yes:
                event.ignore()
                return
        if self.session_path and not self._maybe_save():
            event.ignore()
            return
        if self.run_thread and self.run_thread.isRunning():
            self.run_thread.cancel()
            self.run_thread.wait(10000)
        s = self.settings
        for name, value in self._values().items():
            s.setValue(name, value)
        s.setValue("session_path", str(self.session_path) if self.session_path else "")
        s.setValue("session_dirty", self._dirty)
        s.setValue("keyframes", [str(p) for p in self.keys.paths()])
        s.setValue("geometry", self.saveGeometry())
        s.setValue("theme", self.theme)
        s.setValue("collapsed", [x.title for x in self.sections if not x.is_expanded()])
        super().closeEvent(event)

    # -- sessions ------------------------------------------------------------

    def _set_dirty(self, dirty):
        self._dirty = bool(dirty)
        name = self.session_path.stem if self.session_path else "Untitled"
        self.setWindowTitle(f"{name}[*] — {APP}")
        self.setWindowModified(self._dirty)

    def _mark_dirty(self, *_):
        if not self._loading and not self._dirty:
            self._set_dirty(True)

    def _maybe_save(self):
        """Ask about unsaved changes. False means the user cancelled."""
        if not self._dirty or (self.session_path is None and not self.keys.count()):
            return True
        name = self.session_path.name if self.session_path else "this session"
        answer = QtWidgets.QMessageBox.question(
            self, APP, f"Save changes to {name}?",
            QtWidgets.QMessageBox.Save | QtWidgets.QMessageBox.Discard |
            QtWidgets.QMessageBox.Cancel, QtWidgets.QMessageBox.Save)
        if answer == QtWidgets.QMessageBox.Save:
            return self.save_session()
        return answer == QtWidgets.QMessageBox.Discard

    def new_session(self):
        if not self._maybe_save():
            return
        self._loading = True
        try:
            self.keys.set_paths([])
            self._apply_values(self._defaults)
            self._update_gif_path()
        finally:
            self._loading = False
        self.session_path = None
        self._set_dirty(False)
        self._log("--- new session ---")

    def open_session(self):
        if not self._maybe_save():
            return
        start = str(self.session_path.parent) if self.session_path else \
            self.settings.value("last_dir", str(Path.home()))
        path, _ = QtWidgets.QFileDialog.getOpenFileName(self, "Open session", start, SESSION_FILTER)
        if path:
            self.load_session(path, ask=False)

    def save_session(self):
        if self.session_path:
            return self._write_session(self.session_path)
        return self.save_session_as()

    def save_session_as(self):
        if self.session_path:
            start = str(self.session_path)
        else:
            folder = self.keys.paths()[0].parent.parent if self.keys.count() else \
                Path(self.settings.value("last_dir", str(Path.home())))
            start = str(folder / f"untitled{SESSION_EXT}")
        path, _ = QtWidgets.QFileDialog.getSaveFileName(self, "Save session", start, SESSION_FILTER)
        if not path:
            return False
        path = Path(path)
        if not path.suffix:
            path = path.with_suffix(SESSION_EXT)
        return self._write_session(path)

    def session_data(self, path):
        base = Path(path).resolve().parent
        values = self._values()
        values["out_dir"] = path_ref(values["out_dir"], base)
        values["gif_path"] = path_ref(values["gif_path"], base)
        return {
            "app": SESSION_APP,
            "version": SESSION_VERSION,
            "keyframes": [path_ref(p, base) for p in self.keys.paths()],
            "settings": values,
            "preview": {"pair": self.pair.currentIndex(), "frame": self.slider.value()},
        }

    def _write_session(self, path):
        path = Path(path)
        tmp = path.with_name(path.name + ".tmp")
        try:
            tmp.write_text(json.dumps(self.session_data(path), indent=2) + "\n", encoding="utf-8")
            tmp.replace(path)  # never leave a half-written session behind
        except OSError as e:
            QtWidgets.QMessageBox.critical(self, APP, f"Could not save the session:\n{e}")
            return False
        self.session_path = path.resolve()
        self._set_dirty(False)
        self._add_recent(self.session_path)
        self.status.setText(f"Saved session {path.name}")
        self._log(f"saved session: {path}")
        return True

    def load_session(self, path, ask=True):
        if ask and not self._maybe_save():
            return False
        path = Path(path)
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("app") != SESSION_APP:
                raise ValueError("not a Facematte session file")
        except (OSError, ValueError) as e:
            QtWidgets.QMessageBox.critical(self, APP, f"Could not open {path.name}:\n{e}")
            return False
        if data.get("version", 1) > SESSION_VERSION:
            self._log(f"warning: {path.name} was saved by a newer version")

        base = path.resolve().parent
        settings = dict(data.get("settings") or {})
        for name in ("out_dir", "gif_path"):
            if name in settings:
                p = resolve_ref(settings[name], base, must_exist=False)
                settings[name] = str(p) if p else ""
        found, missing = [], []
        for ref in data.get("keyframes") or []:
            p = resolve_ref(ref, base, must_exist=True)
            if p:
                found.append(p)
            else:
                missing.append(ref.get("abs") or ref.get("rel") if isinstance(ref, dict) else ref)

        self._loading = True
        try:
            self._apply_values(self._defaults)  # settings missing from the file reset
            self._apply_values(settings)
            self.keys.set_paths(found)
            self._update_gif_path()
            preview = data.get("preview") or {}
            if self.pair.count():
                self.pair.setCurrentIndex(min(max(int(preview.get("pair", 0)), 0),
                                              self.pair.count() - 1))
            self.slider.setValue(int(preview.get("frame", 0)))
        finally:
            self._loading = False
        self.session_path = path.resolve()
        self._set_dirty(bool(missing))
        self._add_recent(self.session_path)
        self.settings.setValue("last_dir", str(base))
        self.status.setText(f"Opened session {path.name}")
        self._log(f"opened session: {path} ({len(found)} keyframes)")
        if missing:
            QtWidgets.QMessageBox.warning(
                self, APP, f"{len(missing)} keyframe(s) from the session were not found and "
                "were left out:\n\n" + "\n".join(map(str, missing[:12])) +
                ("\n…" if len(missing) > 12 else ""))
        return True

    def _recent(self):
        recent = self.settings.value("recent_sessions") or []
        return [recent] if isinstance(recent, str) else list(recent)

    def _add_recent(self, path):
        recent = [r for r in self._recent() if Path(r) != Path(path)]
        self.settings.setValue("recent_sessions", ([str(path)] + recent)[:MAX_RECENT])

    def _fill_recent_menu(self):
        self.recent_menu.clear()
        recent = [r for r in self._recent() if Path(r).exists()]
        for r in recent:
            self.recent_menu.addAction(Path(r).name, lambda r=r: self.load_session(r)) \
                .setToolTip(r)
        self.recent_menu.setToolTipsVisible(True)
        if not recent:
            self.recent_menu.addAction("No recent sessions").setEnabled(False)
        else:
            self.recent_menu.addSeparator()
            self.recent_menu.addAction(
                "Clear list", lambda: self.settings.setValue("recent_sessions", []))

    # -- gathering parameters ------------------------------------------------

    def params(self):
        return interp.Params(
            inbetweens=self.n_spin.value(),
            easing=self.easing.currentData(),
            softness=self.softness.value(),
            smooth_sigma=self.smooth.value(),
            min_island=self.island.value(),
            scale=self.scale.currentData(),
            include_keys=self.include_keys.isChecked(),
            keep_key_pixels=self.keep_keys.isChecked(),
            float_is_linear=self.linear.isChecked(),
            min_coverage=self.min_cov.value() / 100,
            merge_tol=self.merge_tol.value(),
            max_colors=self.max_colors.value(),
        )

    def output_spec(self):
        return interp.OutputSpec(
            folder=Path(self.out_dir.text().strip()).expanduser(),
            fmt=self.fmt.currentData(),
            depth=self.depth.currentData() or 0,
            prefix=self.prefix.text(),
            start=self.start.value(),
            pad=self.pad.value(),
            jpeg_quality=self.jpeg_q.value(),
        )

    def gif_spec(self, path=None):
        return interp.GifSpec(path or Path(self.gif_path.text().strip()).expanduser(),
                              self.gif_size.value(), self.gif_fps.value(),
                              self.gif_mode.currentData())

    # -- keyframes -----------------------------------------------------------

    def _add_files(self):
        start = self.settings.value("last_dir", str(Path.home()))
        files, _ = QtWidgets.QFileDialog.getOpenFileNames(self, "Add keyframes", start, FILE_FILTER)
        if files:
            self.settings.setValue("last_dir", str(Path(files[0]).parent))
            self.keys.add_paths(sorted(map(Path, files), key=interp.natural_key))

    def _add_folder(self):
        start = self.settings.value("last_dir", str(Path.home()))
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Add a folder of keyframes", start)
        if folder:
            self.settings.setValue("last_dir", folder)
            found = interp.list_images(folder)
            if not found:
                QtWidgets.QMessageBox.information(self, APP, "No supported images in that folder.")
            self.keys.add_paths(found)

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        paths = [Path(u.toLocalFile()) for u in event.mimeData().urls() if u.isLocalFile()]
        sessions = [p for p in paths if p.suffix == SESSION_EXT]
        if sessions:
            self.load_session(sessions[0])
        else:
            self.keys.add_paths(interp.expand_inputs(paths))

    def _on_keyframes_changed(self):
        paths = self.keys.paths()
        if paths and not self.out_dir.text().strip():
            first = paths[0].parent
            self.out_dir.setText(str(first.parent / f"{first.name}_inbetweens"))
        self.pair.blockSignals(True)
        current = self.pair.currentIndex()
        self.pair.clear()
        for i in range(len(paths) - 1):
            self.pair.addItem(f"{i + 1}: {paths[i].stem} → {paths[i + 1].stem}", i)
        self.pair.setCurrentIndex(min(max(current, 0), self.pair.count() - 1))
        self.pair.blockSignals(False)
        self._update_info()
        self._schedule_palette()

    def _update_info(self, *_):
        paths = self.keys.paths()
        p = self.params()
        if len(paths) < 2:
            self.keys_info.setText(f"{len(paths)} keyframe(s). Add at least two: files, a folder, "
                                   "or drag & drop. Drag rows to reorder.")
        else:
            total = interp.count_frames(len(paths), p)
            self.keys_info.setText(f"{len(paths)} keyframes → {len(paths) - 1} pair(s) → "
                                   f"{total} frames exported")
        ext = self._output_ext()
        o = self.output_spec()
        self.name_example.setText(f"{o.prefix}{o.start:0{o.pad}d}{ext} …")
        self.slider.blockSignals(True)
        self.slider.setRange(0, p.inbetweens + 1)
        self.slider.blockSignals(False)
        self._update_frame_label()

    def _output_ext(self):
        fmt = self.fmt.currentData()
        if fmt == "same":
            paths = self.keys.paths()
            return paths[0].suffix if paths else ".png"
        return images.FORMATS[fmt][0]

    # -- palette -------------------------------------------------------------

    def _schedule_palette(self, *_):
        self.palette_timer.start()

    def _detect_palette(self):
        paths = self.keys.paths()
        self._palette_token += 1
        token = self._palette_token
        if not paths:
            self.palette = None
            self.swatches.set_text("No palette yet")
            self._invalidate_frames()
            return
        self.swatches.set_text("Detecting…")
        params = self.params()
        self.bg.submit(lambda: (token, interp.detect_palette(paths, params)),
                       self._palette_done, self._palette_failed)

    def _palette_done(self, value):
        token, palette = value
        if token != self._palette_token:
            return
        self.palette, self.palette_error = palette, None
        self.swatches.set_palette(palette)
        self._log("palette: " + "  ".join(f"{h} ({c * 100:.1f}%)"
                                          for h, c in zip(palette.hex(), palette.coverage)))
        self._invalidate_frames()

    def _palette_failed(self, error):
        self.palette, self.palette_error = None, error
        self.swatches.set_text(f"Error: {error}")
        self.view.set_message(f"Could not read keyframes:\n{error}")
        self._log(f"palette error: {error}")

    # -- preview -------------------------------------------------------------

    def _on_n_changed(self, *_):
        old = self.slider.value()
        old_max = max(1, self.slider.maximum())
        self._update_info()
        self.slider.setValue(round(old / old_max * self.slider.maximum()))
        self._invalidate_frames()

    def _on_render_params_changed(self, *_):
        self._update_info()
        self._invalidate_frames()

    def _invalidate_frames(self):
        self._frame_cache.clear()
        self._request_preview()

    def _render_key(self):
        p = self.params()
        return (self.pair.currentData(), self.slider.value(), self.preview_res.currentData(),
                self.palette.key if self.palette else None, p.inbetweens, p.easing, p.softness,
                p.smooth_sigma, p.min_island, p.scale, p.keep_key_pixels)

    def _update_frame_label(self):
        n = self.n_spin.value()
        j = self.slider.value()
        t = j / (n + 1)
        te = interp.ease(t, self.easing.currentData())
        kind = "keyframe A" if j == 0 else "keyframe B" if j == n + 1 else f"in-between {j}/{n}"
        self.frame_label.setText(f"{kind}   t={t:.3f}" + (f" (eased {te:.3f})" if te != t else ""))

    def _request_preview(self, *_):
        self._update_frame_label()
        paths = self.keys.paths()
        if len(paths) < 2 or self.pair.currentData() is None:
            self.view.set_message("Add at least two keyframes to see a preview")
            return
        if self.palette is None:
            if self.palette_error is None:
                self.view.set_message("Detecting palette…", keep_image=True)
            return
        key = self._render_key()
        if key in self._frame_cache:
            self.view.set_image(self._frame_cache[key])
            return
        p = key[0]
        self._preview_pending = (key, paths[p], paths[p + 1], key[1], self.palette,
                                 self.params(), key[2])
        if not self._preview_busy:
            self._launch_preview()

    def _launch_preview(self):
        req, self._preview_pending = self._preview_pending, None
        self._preview_busy = True
        key, a, b, j, palette, params, res = req
        if not self._frame_cache:
            self.view.set_message("Rendering preview…", keep_image=True)
        self.bg.submit(lambda: (key, self.engine.render(a, b, j, palette, params, res)),
                       self._preview_done, self._preview_failed)

    def _preview_done(self, value):
        self._preview_busy = False
        key, rgb8 = value
        image = to_qimage(rgb8)
        if key[3] == (self.palette.key if self.palette else None):
            if len(self._frame_cache) > 96:
                self._frame_cache.pop(next(iter(self._frame_cache)))
            self._frame_cache[key] = image
        if key == self._render_key():
            self.view.set_image(image)
        if self._preview_pending:
            self._launch_preview()
        elif key != self._render_key():
            self._request_preview()

    def _preview_failed(self, error):
        self._preview_busy = False
        self.view.set_message(f"Preview failed:\n{error}")
        self._log(f"preview error: {error}")
        if self._preview_pending:
            self._launch_preview()

    def _toggle_play(self, on):
        self.btn_play.setText("Stop" if on else "Play")
        if on:
            self._update_play_interval()
            self.play_timer.start()
        else:
            self.play_timer.stop()

    def _update_play_interval(self, *_):
        self.play_timer.setInterval(max(20, round(1000 / self.gif_fps.value())))

    def _advance_play(self):
        if self._preview_busy and self._render_key() not in self._frame_cache:
            return  # wait for the current frame; first loop renders, later loops are cached
        j = self.slider.value() + 1
        self.slider.setValue(0 if j > self.slider.maximum() else j)

    # -- output paths --------------------------------------------------------

    def _choose_out(self):
        start = self.out_dir.text() or self.settings.value("last_dir", str(Path.home()))
        folder = QtWidgets.QFileDialog.getExistingDirectory(self, "Export folder", start)
        if folder:
            self.out_dir.setText(folder)

    def _auto_gif_path(self):
        text = self.out_dir.text().strip()
        if not text:
            return ""
        out = Path(text).expanduser()
        return str(out.parent / f"{out.name}_preview.gif")

    def _update_gif_path(self, *_):
        auto = self.gif_auto.isChecked()
        self.gif_path.setEnabled(not auto)
        self.btn_gif.setEnabled(not auto)
        if auto:
            self.gif_path.setText(self._auto_gif_path())

    def _choose_gif(self):
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "GIF preview file", self.gif_path.text() or self._auto_gif_path(), "GIF (*.gif)")
        if path:
            if not path.lower().endswith(".gif"):
                path += ".gif"
            self.gif_path.setText(path)

    def _update_format_controls(self, *_):
        fmt = self.fmt.currentData()
        current = self.depth.currentData()
        self.depth.blockSignals(True)
        self.depth.clear()
        if fmt == "same":
            self.depth.addItem("Same as input", 0)
        else:
            labels = EXR_DEPTH_LABELS if fmt == "exr" else DEPTH_LABELS
            for d in images.FORMATS[fmt][1]:
                self.depth.addItem(labels[d], d)
        i = self.depth.findData(current)
        self.depth.setCurrentIndex(i if i >= 0 else 0)
        self.depth.blockSignals(False)
        self.depth.setEnabled(self.depth.count() > 1)
        self.jpeg_q.setEnabled(fmt in ("jpeg", "same"))
        self._update_info()

    # -- running -------------------------------------------------------------

    def _check_ready(self):
        paths = self.keys.paths()
        if len(paths) < 2:
            QtWidgets.QMessageBox.warning(self, APP, "Add at least two keyframes.")
            return None
        missing = [p for p in paths if not p.exists()]
        if missing:
            QtWidgets.QMessageBox.warning(self, APP, "Missing files:\n" +
                                          "\n".join(map(str, missing[:10])))
            return None
        return paths

    def _export(self):
        paths = self._check_ready()
        if not paths:
            return
        out = self.output_spec()
        if not self.out_dir.text().strip():
            QtWidgets.QMessageBox.warning(self, APP, "Choose an export folder.")
            return
        gif = None
        if self.gif_on.isChecked():
            if not self.gif_path.text().strip():
                QtWidgets.QMessageBox.warning(self, APP, "Choose a file for the GIF preview.")
                return
            gif = self.gif_spec()
            if inside(gif.path, out.folder):
                QtWidgets.QMessageBox.warning(self, APP, "The GIF preview has to be outside the "
                                              "export folder. Pick another location.")
                return
        if any(p.parent.resolve() == out.folder.resolve() and p.name.startswith(out.prefix)
               for p in paths):
            QtWidgets.QMessageBox.warning(self, APP, "The export would overwrite the keyframes. "
                                          "Choose another folder or prefix.")
            return
        if out.folder.exists():
            existing = [p for p in out.folder.iterdir() if p.name.startswith(out.prefix)]
            if existing:
                answer = QtWidgets.QMessageBox.question(
                    self, APP, f"{len(existing)} file(s) starting with “{out.prefix}” already exist "
                    f"in\n{out.folder}\n\nFrames with the same names will be overwritten. Continue?")
                if answer != QtWidgets.QMessageBox.Yes:
                    return
        self._start_run(dict(paths=paths, params=self.params(), output=out, gif=gif,
                             palette=self.palette), "Exporting")

    def _quick_gif(self):
        paths = self._check_ready()
        if not paths:
            return
        path = self.gif_path.text().strip()
        if not path:
            QtWidgets.QMessageBox.warning(self, APP, "Choose an export folder or a GIF file first.")
            return
        gif = self.gif_spec(Path(path).expanduser())
        self._start_run(dict(paths=paths, params=self.params(), output=None, gif=gif,
                             palette=self.palette, max_size=gif.size), "Building GIF")

    def _start_run(self, kwargs, title):
        self.run_thread = RunThread(kwargs)
        self.run_thread.progress.connect(self._on_progress)
        self.run_thread.message.connect(self._log)
        self.run_thread.succeeded.connect(self._run_done)
        self.run_thread.failed.connect(self._run_failed)
        self.run_thread.finished.connect(self._run_finished)
        self._set_running(True)
        self.progress.setValue(0)
        self.progress.setTextVisible(True)
        self.status.setText(f"{title}…")
        self._log(f"--- {title.lower()} ---")
        self.run_thread.start()

    def _set_running(self, running):
        for w in (self.btn_export, self.btn_quick_gif):
            w.setEnabled(not running)
        self.btn_cancel.setEnabled(running)

    def _on_progress(self, done, total, message):
        self.progress.setMaximum(max(1, total))
        self.progress.setValue(done)
        self.status.setText(message)

    def _run_done(self, result):
        n = len(result.frames)
        msg = f"Wrote {n} frames" if n else "Preview GIF ready"
        if result.gif:
            self._show_gif(result.gif)
        self.status.setText(msg + (f" to {result.frames[0].parent}" if n else ""))
        self._log(msg)

    def _run_failed(self, message):
        self.status.setText(message)
        self._log(message)
        if message != "Cancelled.":
            QtWidgets.QMessageBox.critical(self, APP, message)

    def _run_finished(self):
        self._set_running(False)

    def _cancel(self):
        if self.run_thread:
            self.run_thread.cancel()
            self.status.setText("Cancelling after the current frame…")

    def _show_gif(self, path):
        if self.movie:
            self.movie.stop()
        self.movie = QtGui.QMovie(str(path))
        self.movie.setCacheMode(QtGui.QMovie.CacheAll)
        # Paint frames ourselves so the GIF scales to fit the panel.
        self.movie.frameChanged.connect(lambda _: self.gif_view.set_image(self.movie.currentImage()))
        self.movie.start()
        self.gif_file_label.setText(str(path))
        self.tabs.setCurrentIndex(1)

    def _open_gif(self):
        path = Path(self.gif_path.text().strip()).expanduser()
        if path.exists():
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(path)))
        else:
            QtWidgets.QMessageBox.information(self, APP, "No GIF has been written yet.")

    def _open_out(self):
        folder = Path(self.out_dir.text().strip()).expanduser()
        if folder.exists():
            QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(str(folder)))
        else:
            QtWidgets.QMessageBox.information(self, APP, "The export folder doesn't exist yet.")

    def _log(self, text):
        self.log.appendPlainText(str(text))


def widget_value(w):
    if isinstance(w, (QtWidgets.QSpinBox, QtWidgets.QDoubleSpinBox)):
        return w.value()
    if isinstance(w, QtWidgets.QCheckBox):
        return w.isChecked()
    if isinstance(w, QtWidgets.QLineEdit):
        return w.text()
    return w.currentData()


def set_widget_value(w, value):
    """Set a control from a JSON value or an INI string; bad values are ignored."""
    try:
        if isinstance(w, QtWidgets.QSpinBox):
            w.setValue(int(float(value)))
        elif isinstance(w, QtWidgets.QDoubleSpinBox):
            w.setValue(float(value))
        elif isinstance(w, QtWidgets.QCheckBox):
            w.setChecked(value in (True, "true", "1", 1))
        elif isinstance(w, QtWidgets.QLineEdit):
            w.setText(str(value))
        else:
            i = w.findData(value)
            if i < 0 and _is_number(value):  # INI settings come back as strings
                i = max(w.findData(float(value)), w.findData(int(float(value))))
            if i >= 0:
                w.setCurrentIndex(i)
    except (TypeError, ValueError):
        pass


def path_ref(path, base):
    """A path stored both absolute and relative to the session file."""
    text = str(path).strip()
    if not text:
        return None
    p = Path(text).expanduser().resolve()
    ref = {"abs": str(p)}
    try:
        ref["rel"] = os.path.relpath(p, base)
    except ValueError:  # different drive on Windows
        pass
    return ref


def resolve_ref(ref, base, must_exist):
    """Prefer the location relative to the session (the project moved), then
    the absolute one. Outputs need not exist, only their parent folder."""
    if not isinstance(ref, dict):
        return Path(ref).expanduser() if ref else None
    candidates = [Path(base) / ref["rel"]] if ref.get("rel") else []
    if ref.get("abs"):
        candidates.append(Path(ref["abs"]))
    check = (lambda p: p.exists()) if must_exist else (lambda p: p.parent.exists())
    for c in candidates:
        if check(c):
            return c.resolve()
    return None if must_exist else (candidates[0] if candidates else None)


def _is_number(value):
    try:
        float(value)
        return True
    except (TypeError, ValueError):
        return False


LOG_FILE = Path(tempfile.gettempdir()) / "facematte_gen.log"


def _setup_error_reporting():
    """Without a console (pythonw on Windows) there is nowhere to print, so
    output goes to a log file and uncaught errors are shown in a dialog."""
    if sys.stdout is None or sys.stderr is None:
        log = open(LOG_FILE, "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or log
        sys.stderr = sys.stderr or log

    def excepthook(kind, value, tb):
        text = "".join(traceback.format_exception(kind, value, tb))
        sys.stderr.write(text)
        if QtWidgets.QApplication.instance():
            QtWidgets.QMessageBox.critical(
                None, APP, f"Unexpected error:\n\n{value}\n\nDetails were written to "
                f"{LOG_FILE if sys.stderr.name == str(LOG_FILE) else 'the console'}.")
    sys.excepthook = excepthook


def main():
    _setup_error_reporting()
    app = QtWidgets.QApplication(sys.argv)
    app.setApplicationName(APP)
    app.setStyle("Fusion")
    win = MainWindow()
    win.show()
    args = sys.argv[1:]
    if args and args[0].endswith(SESSION_EXT):
        win.load_session(args[0], ask=False)
    elif args:  # keyframes or folders given on the command line
        win.keys.set_paths(interp.expand_inputs(args))
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
