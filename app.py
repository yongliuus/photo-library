"""Photo Library for Windows. Run with python app.py or the supplied launcher."""

from __future__ import annotations

import argparse
import hashlib
import io
import os
import sys
from pathlib import Path

APP_DIR = Path(__file__).resolve().parent
DEV_WORK = APP_DIR.parent.parent / "work"
for directory in (DEV_WORK / "photo_app_lib", DEV_WORK / "face_lib"):
    if directory.is_dir():
        sys.path.append(str(directory))

from PIL import Image, ImageOps
from pillow_heif import register_heif_opener
from PySide6.QtCore import (
    QAbstractListModel, QModelIndex, QObject, QRunnable, QSize, Qt,
    QThreadPool, QTimer, QUrl, Signal,
)
from PySide6.QtGui import QColor, QDesktopServices, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QCheckBox, QComboBox, QDialog,
    QFileDialog, QFrame, QHBoxLayout, QInputDialog, QLabel, QListView,
    QMainWindow, QMessageBox, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

import catalog
import people
from face_groups import EXAMPLES_PER_GROUP, MIN_PHOTOS_PER_GROUP, recurring_groups, sample_faces

register_heif_opener(thumbnails=False)

STYLE = """
QMainWindow, QDialog { background: #f8f7f2; color: #25332d; }
QWidget { font-family: "Segoe UI"; font-size: 13px; color: #25332d; }
QFrame#rail { background: #eae9df; border-right: 1px solid #dddcd0; }
QLabel#brand { font-size: 19px; font-weight: 600; }
QLabel#heading { font-size: 27px; font-weight: 600; }
QLabel#secondary { color: #5b685f; }
QPushButton, QComboBox { background: #fffefa; border: 1px solid #d8dbd2; border-radius: 7px; padding: 7px 11px; }
QPushButton:hover, QComboBox:hover { background: #eef4ec; }
QPushButton:focus, QComboBox:focus { border: 1px solid #2f6953; }
QPushButton:disabled { color: #92988f; background: #eeefe8; }
QPushButton#primary:enabled { background: #245642; color: #fff; border-color: #245642; }
QPushButton#primary:hover:enabled { background: #316a53; }
QPushButton[rail="true"] { text-align: left; border-color: transparent; background: transparent; }
QPushButton[rail="true"]:checked { background: #d5e6d9; color: #173c2d; font-weight: 600; }
QListView { background: #f8f7f2; border: 1px solid #dedfd6; border-radius: 8px; padding: 7px; }
QListView::item:selected { background: #d5e6d9; color: #173c2d; }
QListView#mediaGallery QScrollBar:vertical { width: 14px; background: #eceee7; border-radius: 7px; margin: 2px 1px; }
QListView#mediaGallery QScrollBar::handle:vertical { background: #72857a; min-height: 28px; border-radius: 6px; }
QListView#mediaGallery QScrollBar::handle:vertical:hover { background: #526d5e; }
QListView#mediaGallery QScrollBar::add-line:vertical,
QListView#mediaGallery QScrollBar::sub-line:vertical { height: 0; }
QListView#mediaGallery QScrollBar::add-page:vertical,
QListView#mediaGallery QScrollBar::sub-page:vertical { background: transparent; }
QStatusBar { color: #5b685f; background: #eeeee5; }
"""


class WorkerSignals(QObject):
    report = Signal(str)
    finished = Signal(object)
    failed = Signal(str)


class Worker(QRunnable):
    def __init__(self, fn):
        super().__init__()
        self.fn = fn
        self.signals = WorkerSignals()

    def run(self):
        try:
            self.signals.finished.emit(self.fn(self.signals.report.emit))
        except Exception as exc:
            self.signals.failed.emit(str(exc))


def decoded(path: Path, size: int, face=None) -> QImage:
    with Image.open(path) as img:
        if img.format == "JPEG":
            edge = max(size, 1024) if face else size
            img.draft("RGB", (edge, edge))
        img = ImageOps.exif_transpose(img)
        if face:
            _, x, y, w, h = face[:5]
            width, height = img.size
            left = max(0, int((x - w * .18) * width))
            top = max(0, int((y - h * .18) * height))
            right = min(width, int((x + w * 1.18) * width + 1))
            bottom = min(height, int((y + h * 1.18) * height + 1))
            if right <= left or bottom <= top:
                return QImage()
            img = img.crop((left, top, right, bottom))
        img.thumbnail((size, size), Image.Resampling.LANCZOS)
        stream = io.BytesIO()
        img.convert("RGB").save(stream, "JPEG", quality=86)
        return QImage.fromData(stream.getvalue())


class ThumbnailWorker(QRunnable):
    def __init__(self, photo: catalog.Media, cache: Path, signals: QObject, key, face):
        super().__init__()
        self.photo = photo
        self.cache = cache
        self.signals = signals
        self.key = key
        self.face = face

    def run(self):
        p = Path(self.photo.path)
        token = hashlib.sha256(f"{p}|{self.photo.mtime}|{self.photo.size}".encode()).hexdigest()
        thumb = self.cache / (token + ".jpg")
        try:
            if self.face:
                image = decoded(p, 240, self.face)
            elif thumb.is_file():
                image = QImage(str(thumb))
            else:
                image = decoded(p, 240)
                if not image.isNull():
                    image.save(str(thumb), "JPEG", 86)
        except (OSError, ValueError, SyntaxError):
            image = QImage()
        self.signals.ready.emit(self.key, image)


class ThumbnailSignals(QObject):
    ready = Signal(str, QImage)


class Gallery(QAbstractListModel):
    def __init__(self, thumb_dir: Path, video_icon: QIcon, photo_icon: QIcon):
        super().__init__()
        self.rows = []
        self.face_tiles = None
        self.group_numbers = {}
        self.lookup = {}
        self.candidates = {}
        self.cache = thumb_dir
        self.cache.mkdir(parents=True, exist_ok=True)
        self.icons = {}
        self.pending = set()
        self.video_icon = video_icon
        self.photo_icon = photo_icon
        self.thread = QThreadPool(self)
        self.thread.setMaxThreadCount(3)
        self.signals = ThumbnailSignals(self)
        self.signals.ready.connect(self.loaded, Qt.ConnectionType.QueuedConnection)

    def replace(self, rows, candidates, face_tiles=None):
        self.beginResetModel()
        self.rows = list(rows)
        self.face_tiles = face_tiles
        self.group_numbers = {
            group: number for number, group in enumerate(dict.fromkeys(face[5] for face in face_tiles or ()), 1)
        }
        self.lookup = {self.key(i): i for i in range(len(self.rows))}
        self.candidates = candidates
        self.endResetModel()

    def face_at(self, i):
        return self.face_tiles[i] if self.face_tiles is not None else None

    def key(self, i):
        item = self.rows[i]
        face = self.face_at(i)
        return f"{item.path}|{item.size}|{item.mtime}|{face[0] if face else ''}"

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, idx, role=Qt.ItemDataRole.DisplayRole):
        if not idx.isValid() or not 0 <= idx.row() < len(self.rows):
            return None
        item = self.rows[idx.row()]
        face = self.face_at(idx.row())
        path = Path(item.path)
        if role == Qt.ItemDataRole.DisplayRole:
            if face:
                return f"Group {self.group_numbers[face[5]]:,} · Face {face[0] + 1}\n{path.name}"
            label = item.day if item.day != catalog.UNKNOWN_DATE else item.year
            if item.path in self.candidates and self.candidates[item.path][0] < 0.50:
                label += " · Review match"
            return f"{path.name}\n{label}"
        if role == Qt.ItemDataRole.ToolTipRole:
            prefix = f"Face {face[0] + 1} · " if face else ""
            return f"{prefix}{path.name}\n{item.day} · {item.place}\n{path}"
        if role == Qt.ItemDataRole.DecorationRole:
            if item.kind == "Video":
                return self.video_icon
            key = self.key(idx.row())
            if key in self.icons:
                return self.icons[key]
            if key not in self.pending and len(self.pending) < 100:
                self.pending.add(key)
                self.thread.start(ThumbnailWorker(item, self.cache, self.signals, key, face))
            return self.photo_icon
        return None

    def loaded(self, path, image):
        self.pending.discard(path)
        if len(self.icons) >= 600:
            self.icons.pop(next(iter(self.icons)))
        self.icons[path] = self.photo_icon if image.isNull() else QIcon(QPixmap.fromImage(image))
        if path in self.lookup:
            idx = self.index(self.lookup[path])
            self.dataChanged.emit(idx, idx, [Qt.ItemDataRole.DecorationRole])


def muted(text):
    label = QLabel(text)
    label.setObjectName("secondary")
    return label


def combo_label(title, combo):
    layout = QVBoxLayout()
    layout.setSpacing(3)
    label = muted(title)
    label.setBuddy(combo)
    layout.addWidget(label)
    layout.addWidget(combo)
    return layout


class Window(QMainWindow):
    def __init__(self, args):
        super().__init__()
        self.args = args
        self.db = args.data / "catalog.sqlite"
        self.library = []
        self.scores = {}
        self.person_matches = {}
        self.people_revision = 0
        self.people_dirty = False
        self.unknown_by_version = None
        self.unknown_revision = 0
        self.indexed_faces_in = 0
        self.pool = QThreadPool(self)
        self.pool.setMaxThreadCount(2)
        self.jobs = set()
        self.mode = "Time"
        self.searching = False
        self.copying = False
        self.syncing = False
        self.setWindowTitle("Photo Library")
        self.resize(1130, 760)
        self.setMinimumSize(690, 510)
        self.setStyleSheet(STYLE)
        self.build()
        self.load_catalog()
        if not args.no_scan:
            QTimer.singleShot(0, self.scan)

    def build(self):
        content = QWidget()
        self.setCentralWidget(content)
        shell = QHBoxLayout(content)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        rail = QFrame()
        rail.setObjectName("rail")
        rail.setFixedWidth(165)
        side = QVBoxLayout(rail)
        side.setContentsMargins(13, 18, 13, 16)
        brand = QLabel("Photo Library")
        brand.setObjectName("brand")
        side.addWidget(brand)
        side.addSpacing(13)
        self.nav = {}
        for mode in ("Time", "Places", "People", "Unknown faces"):
            button = QPushButton(mode)
            button.setCheckable(True)
            button.setProperty("rail", True)
            button.clicked.connect(lambda _checked=False, value=mode: self.set_mode(value))
            self.nav[mode] = button
            side.addWidget(button)
        side.addStretch()
        self.refresh_button = QPushButton("Refresh library")
        self.refresh_button.clicked.connect(self.scan)
        side.addWidget(self.refresh_button)
        shell.addWidget(rail)

        main = QVBoxLayout()
        main.setContentsMargins(20, 19, 20, 16)
        main.setSpacing(10)
        shell.addLayout(main, 1)
        top = QHBoxLayout()
        self.heading = QLabel()
        self.heading.setObjectName("heading")
        top.addWidget(self.heading)
        top.addStretch()
        self.add_reference = QPushButton("Add reference photos…")
        self.add_reference.clicked.connect(self.reference)
        top.addWidget(self.add_reference)
        main.addLayout(top)

        self.filters = QHBoxLayout()
        self.year, self.month, self.place, self.kind, self.person = (QComboBox() for _ in range(5))
        self.controls = {"year": self.year, "month": self.month, "place": self.place, "kind": self.kind, "person": self.person}
        self.filter_layouts = {}
        for key, combo in self.controls.items():
            combo.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
            name = "Media" if key == "kind" else key.title()
            self.filter_layouts[key] = combo_label(name, combo)
            self.filters.addLayout(self.filter_layouts[key], 1)
            combo.currentIndexChanged.connect(self.filters_changed)
        main.addLayout(self.filters)
        self.review = QCheckBox("Include uncertain matches")
        self.review.toggled.connect(self.show_results)
        main.addWidget(self.review)
        self.summary = muted("")
        main.addWidget(self.summary)

        icons = self.style().StandardPixmap
        self.model = Gallery(
            self.args.data / "thumbnails",
            self.style().standardIcon(icons.SP_MediaPlay),
            self.style().standardIcon(icons.SP_FileIcon),
        )
        self.gallery = QListView()
        self.gallery.setObjectName("mediaGallery")
        self.gallery.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.gallery.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.gallery.setModel(self.model)
        self.gallery.setViewMode(QListView.ViewMode.IconMode)
        self.gallery.setFlow(QListView.Flow.LeftToRight)
        self.gallery.setWrapping(True)
        self.gallery.setUniformItemSizes(True)
        self.gallery.setLayoutMode(QListView.LayoutMode.Batched)
        self.gallery.setBatchSize(75)
        self.gallery.setGridSize(QSize(154, 141))
        self.gallery.setIconSize(QSize(138, 94))
        self.gallery.setResizeMode(QListView.ResizeMode.Adjust)
        self.gallery.setWordWrap(True)
        self.gallery.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.gallery.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.gallery.selectionModel().selectionChanged.connect(self.selection_changed)
        self.gallery.doubleClicked.connect(self.preview)
        main.addWidget(self.gallery, 1)

        bottom = QHBoxLayout()
        self.selection = muted("0 selected")
        bottom.addWidget(self.selection)
        bottom.addStretch()
        self.select_all = QPushButton("Select all results")
        self.select_all.clicked.connect(self.gallery.selectAll)
        bottom.addWidget(self.select_all)
        self.open = QPushButton("Open in Explorer")
        self.open.clicked.connect(self.reveal)
        bottom.addWidget(self.open)
        self.assign_button = QPushButton("Assign person…")
        self.assign_button.clicked.connect(self.assign_person)
        bottom.addWidget(self.assign_button)
        self.export_button = QPushButton("Export to folder…")
        self.export_button.setObjectName("primary")
        self.export_button.clicked.connect(self.export)
        bottom.addWidget(self.export_button)
        main.addLayout(bottom)
        self.update_mode()

    def run_job(self, fn, done, on_error=None):
        job = Worker(fn)
        self.jobs.add(job)
        job.signals.report.connect(lambda message: self.statusBar().showMessage(message), Qt.ConnectionType.QueuedConnection)

        def finished(value):
            self.jobs.discard(job)
            done(value)

        def failed(error):
            self.jobs.discard(job)
            if on_error:
                on_error()
            self.statusBar().showMessage(error)
            QMessageBox.warning(self, "Photo Library", error)

        job.signals.finished.connect(finished, Qt.ConnectionType.QueuedConnection)
        job.signals.failed.connect(failed, Qt.ConnectionType.QueuedConnection)
        self.pool.start(job)

    def scan(self):
        if self.syncing:
            return
        self.syncing = True
        self.refresh_button.setEnabled(False)
        self.statusBar().showMessage("Checking library folders…")

        def reset():
            self.syncing = False
            self.refresh_button.setEnabled(True)

        def ready(value):
            reset()
            count, warnings = value
            self.load_catalog()
            self.statusBar().showMessage(" · ".join(warnings) if warnings else f"Library refreshed · {count:,} files")

        roots = {"Photo": self.args.photos, "Video": self.args.videos}
        self.run_job(lambda report: catalog.refresh(self.db, roots, report), ready, reset)

    def set_choices(self, control, first, values, selected=""):
        if [control.itemText(i) for i in range(control.count())] == [first, *values] and self.value(control) == selected:
            return
        control.blockSignals(True)
        control.clear()
        control.addItem(first)
        control.addItems(values)
        index = control.findText(selected)
        control.setCurrentIndex(max(index, 0))
        control.blockSignals(False)

    def load_catalog(self, preferred=None):
        self.library = catalog.items(self.db)
        self.unknown_by_version = None
        self.unknown_revision += 1
        if self.mode == "Unknown faces":
            self.load_unknown_faces()
        self.show_results()
        self.refresh_people(preferred)

    def set_mode(self, mode):
        entering_unknown = mode == "Unknown faces" and self.mode != mode
        self.mode = mode
        if entering_unknown:
            for key in ("year", "month", "place"):
                control = self.controls[key]
                control.blockSignals(True)
                control.setCurrentIndex(0)
                control.blockSignals(False)
            if self.unknown_by_version is None:
                self.load_unknown_faces()
        self.update_mode()
        self.show_results()
        if mode != "Unknown faces" and self.people_dirty:
            self.refresh_people()

    def load_unknown_faces(self):
        self.unknown_revision += 1
        revision = self.unknown_revision

        def ready(boxes):
            if revision == self.unknown_revision:
                self.unknown_by_version = boxes
                if self.mode == "Unknown faces":
                    self.show_results()

        def failed():
            if revision == self.unknown_revision:
                self.unknown_by_version = {}
                if self.mode == "Unknown faces":
                    self.show_results()

        self.run_job(lambda report: people.unknown_faces(self.db, self.args.faces, report), ready, failed)

    def update_mode(self):
        self.heading.setText(self.mode)
        for key, button in self.nav.items():
            button.setChecked(key == self.mode)
        self.add_reference.setVisible(self.mode == "People")
        self.review.setVisible(self.mode == "People")
        for key, layout in self.filter_layouts.items():
            for i in range(layout.count()):
                layout.itemAt(i).widget().setVisible(key in self.order())
        for key in self.order():
            self.filters.removeItem(self.filter_layouts[key])
            self.filters.addLayout(self.filter_layouts[key], 1)

    def filters_changed(self, *_):
        if hasattr(self, "model"):
            self.show_results()

    def refresh_people(self, preferred=None):
        self.people_dirty = False
        self.people_revision += 1
        revision = self.people_revision
        self.searching = bool(people.names(self.db))
        if not self.searching:
            self.person_matches = {}
            self.show_results()
            return

        def done(value):
            if self.people_revision != revision:
                return
            self.person_matches, self.indexed_faces_in = value
            self.searching = False
            self.show_results(preferred)
            self.statusBar().showMessage(f"Face index covers {self.indexed_faces_in:,} photos")

        def failed():
            if self.people_revision == revision:
                self.searching = False
                self.show_results()

        self.run_job(lambda report: people.search_all(self.db, self.args.faces, report=report), done, failed)

    def order(self):
        return {
            "Time": ("year", "month", "place", "kind", "person"),
            "Places": ("place", "year", "month", "kind", "person"),
            "People": ("person", "year", "month", "place", "kind"),
            "Unknown faces": ("year", "month", "place"),
        }[self.mode]

    @staticmethod
    def value(combo):
        return combo.currentText() if combo.currentIndex() > 0 else ""

    def show_results(self, preferred=None):
        unknown = self.mode == "Unknown faces"
        version = lambda item: (item.path, item.size, item.mtime)
        threshold = 0.42 if self.review.isChecked() else 0.50
        if unknown:
            boxes = self.unknown_by_version or {}
            eligible = recurring_groups(self.library, boxes)
            candidates = [item for item in self.library
                          if any(face[5] in eligible for face in boxes.get(version(item), ()))]
            matches = {}
        else:
            candidates = [m for m in self.library if self.mode != "People" or m.kind == "Photo"]
            current = {item.path: (item.size, item.mtime) for item in candidates}
            matches = {
                person: {p: score for p, score in hits.items() if score[0] >= threshold and current.get(p) == score[1:]}
                for person, hits in self.person_matches.items()
            }
        requested = {field: self.value(v) for field, v in self.controls.items()}
        if isinstance(preferred, str):
            requested["person"] = next((name for name in matches if name.casefold() == preferred.casefold()), preferred)
        previous = {self.model.key(index.row()) for index in self.gallery.selectionModel().selectedIndexes()}
        rows, options, chosen = catalog.facets(candidates, self.order(), requested, matches)
        labels = {"year":"All years", "month":"All months", "place":"All places", "kind":"All media", "person":"All people"}
        for field, combo in self.controls.items():
            if field not in options:
                continue
            self.set_choices(combo, labels[field], options[field], chosen[field])
            combo.setEnabled(bool(options[field]))
        person = chosen.get("person", "")
        self.scores = matches.get(person, {})
        if self.mode == "Places":
            rows.sort(key=lambda x: (x.place == catalog.UNKNOWN_PLACE, x.place.casefold()))
        elif self.mode == "People" and person:
            rows.sort(key=lambda x: self.scores[x.path][0], reverse=True)
        face_tiles = None
        if unknown:
            total_faces = sum(face[5] in eligible for item in rows for face in boxes[version(item)])
            pairs, group_count = sample_faces(rows, boxes, eligible)
            rows = [item for item, _face in pairs]
            face_tiles = [face for _item, face in pairs]
        self.model.replace(rows, self.scores, face_tiles)
        if previous:
            from PySide6.QtCore import QItemSelection, QItemSelectionModel
            retained = QItemSelection()
            for key in previous:
                if key in self.model.lookup:
                    idx = self.model.index(self.model.lookup[key])
                    retained.select(idx, idx)
            self.gallery.selectionModel().select(retained, QItemSelectionModel.SelectionFlag.Select)
        summary = f"{len(rows):,} results"
        if unknown:
            if self.unknown_by_version is None:
                summary = "Loading unknown faces…"
            elif not self.args.faces.is_file():
                summary = "The local face index is unavailable."
            elif rows:
                summary = (f"Showing {len(rows):,} of {total_faces:,} unnamed faces · "
                           f"{group_count:,} suggested groups · Up to {EXAMPLES_PER_GROUP} per group")
            else:
                summary = f"No unnamed groups from at least {MIN_PHOTOS_PER_GROUP} photos match this view."
        elif self.searching:
            summary += " · Updating People matches…"
        if self.mode == "People" and not person:
            summary = "Choose a person or add a reference photo. · " + summary
        if person:
            summary += f" · {person}"
        self.summary.setText(summary)
        self.select_all.setEnabled(bool(rows))
        self.selection_changed()

    def reference(self):
        default = self.person.currentText() if self.person.currentIndex() > 0 else ""
        person, ok = QInputDialog.getText(self, "Name this person", "Person’s name", text=default)
        person = person.strip()
        if not ok or not person:
            return
        files, _ = QFileDialog.getOpenFileNames(
            self, "Choose photos showing this person on their own", "",
            "Images (*.jpg *.jpeg *.heic *.heif *.png *.webp *.bmp *.tif *.tiff *.avif);;All files (*)",
        )
        if not files:
            return
        self.add_reference.setEnabled(False)

        def reset():
            self.add_reference.setEnabled(True)

        def done(value):
            reset()
            count, rejected = value
            if count:
                self.load_catalog(person)
            if rejected:
                QMessageBox.information(self, "Reference photos",
                    f"Saved {count} reference photos.\n\n" + "\n".join(rejected[:12]))

        self.run_job(lambda report: people.add_references(
            self.db, person, [Path(f) for f in files], self.args.models, report), done, reset)

    def selected(self):
        items = [self.model.rows[i.row()] for i in self.gallery.selectionModel().selectedIndexes()]
        return list({item.path: item for item in items}.values())

    def selection_changed(self, *_):
        n = len(self.gallery.selectionModel().selectedIndexes())
        self.selection.setText(f"{n:,} selected")
        self.open.setEnabled(n == 1)
        self.assign_button.setEnabled(n == 1 and self.selected()[0].kind == "Photo")
        self.export_button.setEnabled(n > 0 and not self.copying)

    def assign_person(self):
        selected = self.gallery.selectionModel().selectedIndexes()
        if len(selected) == 1:
            row = selected[0].row()
            item, face = self.model.rows[row], self.model.face_at(row)
            if item.kind == "Photo":
                self.edit_photo_person(item, face[0] if face else None)

    def edit_photo_person(self, item, selected_face=None):
        def ready(faces):
            if selected_face is not None and not any(face[0] == selected_face for face in faces):
                QMessageBox.warning(self, "Assign person", "This face is no longer indexed. Refresh the library and try again.")
                return
            labels = people.assignments(self.db, item)
            dialog = QDialog(self)
            dialog.setWindowTitle("Assign or correct a person")
            layout = QVBoxLayout(dialog)
            preview = QLabel()
            preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(preview)
            try:
                image = QPixmap.fromImage(decoded(Path(item.path), 530))
            except (OSError, ValueError, SyntaxError):
                image = QPixmap()
            choice = QComboBox()
            rows = list(faces) + [(-1, 0, 0, 0, 0, None)]
            for ordinal, *_ in rows:
                caption = f"Face {ordinal + 1}" if ordinal >= 0 else "Whole photo · tag only"
                if ordinal in labels:
                    caption += f" · {labels[ordinal]}"
                choice.addItem(caption)
            if selected_face is not None:
                choice.setCurrentIndex(next(i for i, face in enumerate(rows) if face[0] == selected_face))
            layout.addLayout(combo_label("Face or photo", choice))
            name = QComboBox()
            name.setEditable(True)
            name.addItem("")
            name.addItems(people.names(self.db))
            layout.addLayout(combo_label("Person · select or type a new name", name))
            hint = muted("")
            layout.addWidget(hint)
            buttons = QHBoxLayout()
            buttons.addStretch()
            cancel = QPushButton("Cancel")
            cancel.clicked.connect(dialog.reject)
            buttons.addWidget(cancel)
            save = QPushButton("Save assignment")
            save.setObjectName("primary")
            save.clicked.connect(dialog.accept)
            buttons.addWidget(save)
            layout.addLayout(buttons)

            def update():
                selected_ordinal = rows[choice.currentIndex()][0]
                label = labels.get(selected_ordinal, "")
                name.setEditText(label)
                hint.setText(f"Currently assigned to {label}." if label else
                             "No confirmed person for this selection.")
                if image.isNull():
                    preview.setText("Preview unavailable. Choose Whole photo to tag this file.")
                    return
                painted = image.copy()
                painter = QPainter(painted)
                for ordinal, x, y, w, h, _vector in faces:
                    px, py, pw, ph = (int(x * image.width()), int(y * image.height()),
                                      int(w * image.width()), int(h * image.height()))
                    ink = QColor("#75ffae" if ordinal == selected_ordinal else "#ffffff")
                    painter.setPen(QPen(ink, 3 if ordinal == selected_ordinal else 1))
                    painter.drawRect(px, py, pw, ph)
                    painter.drawText(px + 4, max(15, py + 16), str(ordinal + 1))
                painter.end()
                preview.setPixmap(painted)

            name.editTextChanged.connect(lambda v: save.setEnabled(bool(v.strip())))
            choice.currentIndexChanged.connect(update)
            update()
            save.setEnabled(bool(name.currentText().strip()))
            if dialog.exec() == QDialog.DialogCode.Accepted:
                ordinal, _, _, _, _, vector = rows[choice.currentIndex()]
                person = name.currentText().strip()
                try:
                    people.assign(self.db, item, ordinal, person, vector)
                except (OSError, ValueError) as exc:
                    QMessageBox.warning(self, "Assign person", str(exc))
                    return
                if ordinal >= 0 and self.unknown_by_version is not None:
                    key = (item.path, item.size, item.mtime)
                    remaining = [face for face in self.unknown_by_version.get(key, ()) if face[0] != ordinal]
                    if remaining:
                        self.unknown_by_version[key] = remaining
                    else:
                        self.unknown_by_version.pop(key, None)
                elif ordinal >= 0 and self.mode == "Unknown faces":
                    self.load_unknown_faces()
                if self.mode == "Unknown faces":
                    self.show_results()
                    self.people_dirty = True
                else:
                    self.refresh_people()

        self.run_job(lambda _report: people.faces_for(self.args.faces, item, self.args.models), ready)

    def reveal(self):
        items = self.selected()
        if len(items) == 1:
            import subprocess
            subprocess.Popen(["explorer.exe", f"/select,{items[0].path}"])

    def preview(self, idx):
        item = self.model.rows[idx.row()]
        face = self.model.face_at(idx.row())
        if face is not None:
            self.edit_photo_person(item, face[0])
            return
        p = Path(item.path)
        if item.kind == "Video":
            QDesktopServices.openUrl(QUrl.fromLocalFile(item.path))
            return
        dlg = QDialog(self)
        dlg.setWindowTitle(p.name)
        layout = QVBoxLayout(dlg)
        label = QLabel()
        label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        try:
            image = decoded(p, 850)
            label.setPixmap(QPixmap.fromImage(image))
        except (OSError, ValueError, SyntaxError):
            label.setText("Preview unavailable. Open the original file in your image viewer.")
        layout.addWidget(label)
        info = QLabel(f"{item.day} · {item.place}\n{p}\nDate and place shown from the organized folder.")
        info.setWordWrap(True)
        info.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(info)
        open_file = QPushButton("Open original")
        open_file.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(item.path)))
        actions = QHBoxLayout()
        actions.addStretch()
        assign = QPushButton("Assign person…")
        assign.clicked.connect(lambda: (dlg.accept(), self.edit_photo_person(item)))
        actions.addWidget(assign)
        actions.addWidget(open_file)
        layout.addLayout(actions)
        dlg.exec()

    def export(self):
        items = self.selected()
        if not items:
            return
        selected = QFileDialog.getExistingDirectory(self, "Choose the export destination")
        if not selected:
            return
        folder = Path(selected)
        try:
            resolved = folder.resolve()
            library_paths = [self.args.photos.resolve(), self.args.videos.resolve()]
        except OSError as exc:
            QMessageBox.warning(self, "Export", str(exc))
            return
        if any(resolved.is_relative_to(root) for root in library_paths):
            QMessageBox.information(self, "Choose a separate folder", "Choose an export folder outside the two library folders.")
            return
        if QMessageBox.question(self, "Export selected files", f"Copy {len(items):,} selected files to\n{folder}?") != QMessageBox.StandardButton.Yes:
            return
        self.copying = True
        self.selection_changed()

        def reset():
            self.copying = False
            self.selection_changed()

        def done(value):
            reset()
            copied, skipped, errors = value
            message = f"Copied {copied:,}. Skipped {skipped:,} exact duplicates."
            self.statusBar().showMessage(message)
            if errors:
                message += f"\n\n{len(errors):,} files could not be copied.\n" + "\n".join(errors[:12])
            QMessageBox.information(self, "Export finished", message)

        self.run_job(lambda report: catalog.export(items, folder, report), done, reset)


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--photos", type=Path, default=Path(r"F:\MyFiles\Amazon Photos - Organized"))
    parser.add_argument("--videos", type=Path, default=Path(r"F:\MyFiles\A Google Videos"))
    local_state = DEV_WORK / "photo_library_app_data" if DEV_WORK.is_dir() else APP_DIR / ".data"
    parser.add_argument("--data", type=Path, default=local_state)
    parser.add_argument("--faces", type=Path, default=DEV_WORK / "face_index.sqlite")
    parser.add_argument("--models", type=Path, default=DEV_WORK / "face_models")
    parser.add_argument("--no-scan", action="store_true", help=argparse.SUPPRESS)
    return parser.parse_args()


if __name__ == "__main__":
    args = arguments()
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Photo Library")
    window = Window(args)
    window.show()
    raise SystemExit(app.exec())
