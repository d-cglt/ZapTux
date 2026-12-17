"""Working-copy channel editor for a host application's F12 setup action."""

import ntpath
import os
from copy import deepcopy
from urllib.parse import parse_qs, urljoin, urlsplit
from uuid import uuid4

from PySide6.QtCore import QIODevice, QSaveFile, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QDrag  # noqa: F401 - used by ChannelTable's lazy import
from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressDialog,
    QPushButton,
    QSpinBox,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from channels.models import legacy_shuffle_seed
from setup_ui.channel_table import ChannelTable
from setup_ui.list_format import apply_import_shuffle, parse_list, serialize_list
from setup_ui.separator_plan import shift_following_groups
from virtual_tv.discovery import youtube_channel_url

MAX_LIST_BYTES = 5 * 1024 * 1024
LIST_TIMEOUT_MS = 30000

TYPES = ("url", "file", "playlist", "directory")
FIELDS = ("number", "name", "source")


def _source_type(source):
    try:
        parts = urlsplit(source)
        if parts.scheme.lower() in ("http", "https") or (parts.scheme.lower() != "file" and parts.netloc):
            return "url"
    except ValueError:
        pass
    return "directory" if os.path.isdir(os.path.expanduser(source)) else "file"


def _shuffle_available(channel):
    if channel["type"] == "directory":
        return True
    if channel["type"] not in ("url", "playlist"):
        return False
    if youtube_channel_url(channel["source"]):
        return True
    try:
        url = urlsplit(channel["source"])
        host = (url.hostname or "").lower()
        return (url.scheme.lower() in ("http", "https")
                and (host == "youtube.com" or host.endswith(".youtube.com") or host == "youtu.be")
                and bool(parse_qs(url.query).get("list")))
    except ValueError:
        return False


class ChannelDialog(QDialog):
    """Edit one channel without changing the setup dialog until accepted."""

    def __init__(self, channel=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Channel")
        channel = channel or {}
        self.number = QLineEdit(str(channel.get("number", "")))
        self.name = QLineEdit(channel.get("name", ""))
        self.kind = QComboBox()
        self.kind.addItems(TYPES)
        self.kind.setCurrentText(channel.get("type", "url"))
        self.source = QLineEdit(channel.get("source", ""))
        self.browse = QPushButton("Browse…")
        self.browse.clicked.connect(self._browse)
        self.kind.currentTextChanged.connect(self._update_browse)
        self._update_browse()
        source_row = QHBoxLayout()
        source_row.addWidget(self.source)
        source_row.addWidget(self.browse)
        form = QFormLayout()
        form.addRow("Number", self.number)
        form.addRow("Name", self.name)
        form.addRow("Type", self.kind)
        form.addRow("Source", source_row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(buttons)

    def _update_browse(self):
        self.browse.setEnabled(self.kind.currentText() != "url")

    def _browse(self):
        if self.kind.currentText() == "directory":
            path = QFileDialog.getExistingDirectory(self, "Select directory", self.source.text())
        else:
            path, _ = QFileDialog.getOpenFileName(self, "Select source file", self.source.text())
        if path:
            self.source.setText(path)

    def values(self):
        return (self.number.text().strip(), self.name.text().strip(),
                self.kind.currentText(), self.source.text().strip())

    def accept(self):
        number, name, _, source = self.values()
        if not number or not number.isascii() or not number.isdecimal():
            QMessageBox.warning(self, "Invalid channel", "Number must be a non-negative integer.")
            return
        if not name or not source:
            QMessageBox.warning(self, "Invalid channel", "Name and source are required.")
            return
        super().accept()


class Separator:
    """A distinct boundary, including boundaries with identical values."""

    def __init__(self, boundary):
        self.boundary = boundary


class SetupDialog(QDialog):
    """Edit a settings dictionary. result_settings() is None unless saved."""

    def __init__(self, settings, parent=None):
        super().__init__(parent)
        if not isinstance(settings, dict):
            raise TypeError("settings must be a dictionary")
        self._settings = deepcopy(settings)
        self._result_settings = None
        self._preview_active = False
        self._list_reply = None
        self._list_progress = None
        self._list_timer = QTimer(self)
        self._list_timer.setSingleShot(True)
        self._list_timer.timeout.connect(self._list_timeout)
        self._network = QNetworkAccessManager(self)
        channels = settings.get("channels", [])
        fullscreen = settings.get("fullscreen", True)
        separators = settings.get("separators", [])
        if not isinstance(channels, list) or not isinstance(fullscreen, bool) or not isinstance(separators, list):
            raise TypeError("channels and separators must be lists and fullscreen must be a boolean")
        if any(type(boundary) is not int or boundary < 0 for boundary in separators):
            raise ValueError("separator boundaries must be non-negative integers")
        self._separators = sorted(separators)
        for channel in channels:
            if (not isinstance(channel, dict) or type(channel.get("number")) is not int
                    or channel["number"] < 0 or not isinstance(channel.get("name"), str)
                    or channel.get("type") not in TYPES or not isinstance(channel.get("source"), str)
                    or not isinstance(channel.get("locked", False), bool)
                    or not isinstance(channel.get("active", True), bool)
                    or not isinstance(channel.get("shuffle", False), bool)
                    or (channel.get("shuffle_seed") is not None and
                        (not isinstance(channel["shuffle_seed"], str) or not channel["shuffle_seed"].strip()))):
                raise ValueError("invalid channel record")
        self._channels = deepcopy(channels)
        for channel in self._channels:
            channel.setdefault("locked", False)
            channel.setdefault("active", True)
            channel.setdefault("shuffle", False)
            channel.setdefault("offline_count", 0)
            if channel.get("shuffle_seed") is None:
                channel["shuffle_seed"] = legacy_shuffle_seed(channel["number"], channel["name"], channel["type"], channel["source"])
        self._channels.sort(key=lambda channel: channel["number"])
        self._rows = list(self._channels) + [Separator(value) for value in self._separators]
        self._sort_rows()
        self.setWindowTitle("ZapTux Setup")
        self.resize(720, 420)
        self.table = ChannelTable(0, 5, self)
        self.table.setHorizontalHeaderLabels(("Number", "Name", "Source", "Shuffle", "Offline counter"))
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.verticalHeader().hide()
        self.table.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.table.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.table.setDragEnabled(True)
        self.table.viewport().setAcceptDrops(True)
        self.table.setDropIndicatorShown(True)
        self.table.horizontalHeader().setSectionResizeMode(2, self.table.horizontalHeader().ResizeMode.Stretch)
        self.table.itemChanged.connect(self._item_changed)

        add = QPushButton("Insert channel")
        separator = QPushButton("Insert separator")
        renumber = QPushButton("Renumber")

        lock = QPushButton("Lock / Unlock")
        active = QPushButton("Activate / Deactivate")
        delete = QPushButton("Delete")
        add.clicked.connect(self.insert_channel)
        separator.clicked.connect(self.insert_separator)
        renumber.clicked.connect(self.renumber_channels)

        lock.clicked.connect(self.toggle_lock)
        active.clicked.connect(self.toggle_active)
        delete.clicked.connect(self.delete_channel)
        actions = QHBoxLayout()
        for button in (add, separator, renumber, lock, active, delete):
            actions.addWidget(button)
        actions.addStretch()
        channel_page = QWidget()
        channel_layout = QVBoxLayout(channel_page)
        channel_layout.addWidget(self.table)

        channel_layout.addLayout(actions)
        list_actions = QHBoxLayout()
        for label, callback in (("Export list", self.export_list),
                                ("Import list", self.import_list),
                                ("Add from list", self.add_from_list)):
            button = QPushButton(label)
            button.clicked.connect(callback)
            list_actions.addWidget(button)
        list_actions.addStretch()
        channel_layout.addLayout(list_actions)

        about = QLabel(
            "ZapTux contributors — ZapTux's own code is MIT licensed.\n\n"
            "PySide6 / Qt — Qt for Python and The Qt Company and contributors; "
            "LGPL, GPL or commercial terms vary by component and build.\n\n"
            "mpv — mpv contributors; GPL by default, with LGPL builds possible "
            "under specific build and dependency conditions.\n\n"
            "yt-dlp — yt-dlp contributors; Unlicense; dependencies may have other licenses.\n\n"
            "FFmpeg / ffprobe — FFmpeg developers; LGPL or GPL depending on build and dependencies.\n\n"
            "Third-party components are separate works. Distribution obligations depend "
            "on the actual versions, builds and dependencies; this is not a compliance determination."
        )
        about.setWordWrap(True)
        about.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        about_page = QWidget()
        about_layout = QVBoxLayout(about_page)
        about_layout.addWidget(about)
        options_page = QWidget()
        options = QFormLayout(options_page)
        self.startup_window = QComboBox()
        for label, value in (("Last window state", "last"), ("Fullscreen", "fullscreen"),
                             ("Windowed", "windowed")):
            self.startup_window.addItem(label, value)
        self.startup_channel = QComboBox()
        self.startup_channel.addItem("Last channel", "last")
        self.startup_channel.addItem("Specified channel", "channel")
        self.startup_channel_number = QSpinBox()
        self.startup_channel_number.setRange(0, 2147483647)
        self.borderless_windowed = QCheckBox("Borderless when windowed")
        self.always_on_top = QCheckBox("Always on top")
        self.import_shuffle = QCheckBox("Shuffle newly imported folders and playlists")
        self.auto_remove_after = QSpinBox()
        self.auto_remove_after.setRange(0, 2147483647)
        auto_remove = settings.get("auto_remove_after", 0)
        self.auto_remove_after.setValue(auto_remove if type(auto_remove) is int and 0 <= auto_remove <= 2147483647 else 0)
        self.offline_check_interval_days = QSpinBox()
        self.offline_check_interval_days.setRange(0, 2147483647)
        interval = settings.get("offline_check_interval_days", 0)
        self.offline_check_interval_days.setValue(interval if type(interval) is int and 0 <= interval <= 2147483647 else 0)
        self.aspect_ratio = QComboBox()
        for label, value in (("16:9", "16:9"), ("4:3", "4:3")):
            self.aspect_ratio.addItem(label, value)
        self.youtube_max_height = QComboBox()
        self.youtube_max_height.setToolTip("Selects the closest available resolution. Applies on the next video load.")
        for label, value in (("Auto", 0), ("144p", 144), ("240p", 240), ("360p", 360),
                                     ("480p", 480), ("720p", 720), ("1080p", 1080),
                                     ("1440p", 1440), ("2160p", 2160)):
            self.youtube_max_height.addItem(label, value)
        height = settings.get("youtube_max_height", 0)
        index = self.youtube_max_height.findData(height) if type(height) is int else -1
        self.youtube_max_height.setCurrentIndex(max(index, 0))
        self.banner_mode = QComboBox()
        self.banner_mode.addItem("Auto-hide", "auto")
        self.banner_mode.addItem("Always shown", "always")
        for widget, key, default in ((self.startup_window, "startup_window", "last"),
                                     (self.startup_channel, "startup_channel", "last"),
                                     (self.aspect_ratio, "aspect_ratio", "16:9"),
                                     (self.banner_mode, "banner_mode", "auto")):
            index = widget.findData(settings.get(key, default))
            widget.setCurrentIndex(max(index, 0))
        number = settings.get("startup_channel_number", 1)
        self.startup_channel_number.setValue(number if type(number) is int and 0 <= number <= 2147483647 else 1)
        self.borderless_windowed.setChecked(settings.get("borderless_windowed", False) is True)
        self.always_on_top.setChecked(settings.get("always_on_top", False) is True)
        self.import_shuffle.setChecked(settings.get("import_shuffle", False) is True)
        self.startup_channel.currentIndexChanged.connect(
            lambda: self.startup_channel_number.setEnabled(self.startup_channel.currentData() == "channel"))
        self.startup_channel_number.setEnabled(self.startup_channel.currentData() == "channel")
        options.addRow("Startup window", self.startup_window)
        options.addRow("Startup channel", self.startup_channel)
        options.addRow("Channel number at start", self.startup_channel_number)
        options.addRow("", self.borderless_windowed)
        options.addRow("", self.always_on_top)
        options.addRow("", self.import_shuffle)
        for label, spinbox in (("Deactivate when offline counter reaches", self.auto_remove_after),
                               ("Check offline channels every X days", self.offline_check_interval_days)):
            row = QHBoxLayout()
            row.addWidget(spinbox)
            row.addWidget(QLabel("(0 disables)"))
            row.addStretch()
            options.addRow(label, row)
        options.addRow("Aspect ratio", self.aspect_ratio)
        options.addRow("YouTube preferred quality", self.youtube_max_height)
        options.addRow("Channel banner (Spacebar)", self.banner_mode)

        tabs = QTabWidget()
        tabs.addTab(channel_page, "Channels")
        tabs.addTab(options_page, "Options")
        tabs.addTab(about_page, "About")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addWidget(buttons)
        self._refresh()

    def _sort_rows(self):
        self._rows.sort(key=lambda row: (row.boundary, 1) if isinstance(row, Separator)
                        else (row["number"], 0))
        self._channels = [row for row in self._rows if not isinstance(row, Separator)]
        self._separators = [row.boundary for row in self._rows if isinstance(row, Separator)]

    def _refresh(self):
        self.table.blockSignals(True)
        self.table.setRowCount(len(self._rows))
        for row, entry in enumerate(self._rows):
            if isinstance(entry, Separator):
                values = ("", "── Separator ──", "", "", "")
                for column, value in enumerate(values):
                    item = QTableWidgetItem(value)
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable & ~Qt.ItemFlag.ItemIsUserCheckable)
                    self.table.setItem(row, column, item)
                continue
            for column, field in enumerate(FIELDS):
                item = QTableWidgetItem(str(entry[field]))
                font = item.font()
                font.setItalic(entry["locked"])
                font.setStrikeOut(not entry["active"])
                item.setFont(font)
                if entry["locked"]:
                    item.setForeground(QColor("gray"))
                    if field == "number":
                        item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                self.table.setItem(row, column, item)
            item = QTableWidgetItem()
            item.setFlags((item.flags() & ~Qt.ItemFlag.ItemIsEditable) | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if entry["shuffle"] else Qt.CheckState.Unchecked)
            if not _shuffle_available(entry):
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled & ~Qt.ItemFlag.ItemIsUserCheckable)
            self.table.setItem(row, 3, item)
            item = QTableWidgetItem(str(entry.get("offline_count", 0)))
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable & ~Qt.ItemFlag.ItemIsUserCheckable)
            self.table.setItem(row, 4, item)
        self.table.blockSignals(False)

    def _selected_rows(self):
        return sorted(index.row() for index in self.table.selectionModel().selectedRows())

    def _number_collision_choice(self, number):
        box = QMessageBox(QMessageBox.Icon.Question, "Channel number in use",
                          f"Channel {number} is already in use. Insert here or swap the two channels?",
                          parent=self)
        insert = box.addButton("Insert", QMessageBox.ButtonRole.AcceptRole)
        swap = box.addButton("Swap", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.exec()
        if box.clickedButton() is insert:
            return "insert"
        if box.clickedButton() is swap:
            return "swap"
        return None

    def _resolve_number_collision(self, channel, number):
        others = [entry for entry in self._channels if entry is not channel]
        matches = [entry for entry in others if entry["number"] == number]
        if not matches:
            return True
        if len(matches) != 1 or matches[0]["locked"]:
            QMessageBox.warning(self, "Cannot change channel number",
                                "This number is locked or used by multiple channels.")
            return False
        choice = self._number_collision_choice(number)
        if choice == "swap":
            if any(entry["number"] == channel["number"] for entry in others):
                QMessageBox.warning(self, "Cannot swap channels", "The original number is already in use.")
                return False
            matches[0]["number"] = channel["number"]
            return True
        if choice != "insert":
            return False
        by_number = {}
        for entry in others:
            by_number.setdefault(entry["number"], []).append(entry)
        affected = []
        position = number
        while position in by_number:
            entries = by_number[position]
            if len(entries) != 1 or entries[0]["locked"]:
                QMessageBox.warning(self, "Cannot insert channel",
                                    "A locked or duplicate channel prevents insertion at this number.")
                return False
            affected.append(entries[0])
            position += 1
        for entry in reversed(affected):
            entry["number"] += 1
        return True

    def _item_changed(self, item):
        channel = self._rows[item.row()]
        if isinstance(channel, Separator):
            return
        if item.column() == 3:
            if _shuffle_available(channel):
                channel["shuffle"] = item.checkState() == Qt.CheckState.Checked
            return
        if item.column() >= len(FIELDS):
            return
        field = FIELDS[item.column()]
        value = item.text().strip()
        valid = bool(value)
        if field == "number":
            valid = valid and value.isascii() and value.isdecimal() and not channel["locked"]
            if valid:
                value = int(value)
                if value != channel["number"] and not self._resolve_number_collision(channel, value):
                    self.table.blockSignals(True)
                    item.setText(str(channel["number"]))
                    self.table.blockSignals(False)
                    return
        if valid:
            if field == "source" and value != channel["source"]:
                channel["type"] = _source_type(value)
            channel[field] = value
            if field == "number":
                self._sort_refresh([self._rows[row] for row in self._selected_rows()])
            elif field == "source":
                selected = self._selected_rows()
                self._refresh()
                self._select_rows(selected)
        else:
            QMessageBox.warning(self, "Invalid channel", "Enter a valid number, name, or source.")
            self.table.blockSignals(True)
            item.setText(str(channel[field]))
            self.table.blockSignals(False)

    def toggle_lock(self):
        self._toggle_flag("locked")

    def toggle_active(self):
        self._toggle_flag("active")

    def _toggle_flag(self, flag):
        rows = self._selected_rows()
        channels = [self._rows[row] for row in rows if not isinstance(self._rows[row], Separator)]
        if not channels:
            return
        value = not all(channel[flag] for channel in channels)
        for channel in channels:
            channel[flag] = value
        self._refresh()
        self._select_rows(rows)

    def _select_rows(self, rows):
        selection = self.table.selectionModel()
        for row in rows:
            selection.select(self.table.model().index(row, 0),
                             selection.SelectionFlag.Select | selection.SelectionFlag.Rows)

    def _sort_refresh(self, selected):
        self._sort_rows()
        self._refresh()
        self.table.clearSelection()
        selected_ids = {id(entry) for entry in selected}
        self._select_rows(row for row, entry in enumerate(self._rows) if id(entry) in selected_ids)

    def _adjacent_boundary(self, rows, boundaries):
        effective = boundaries[id(rows[0])]
        for entry in rows[1:]:
            boundary = boundaries[id(entry)]
            effective = max(boundary, (effective // 10 + 1) * 10)
        return effective

    def _segment_numbers(self, following, boundary, next_boundary, numbers):
        following_ids = {id(channel) for channel in following}
        reserved = {numbers[id(channel)] for channel in self._channels
                    if id(channel) not in following_ids or channel["locked"]}
        number = (boundary // 10 + 1) * 10 + 1
        result = {}
        for channel in following:
            if channel["locked"]:
                if channel["number"] < number:
                    return None
                number = channel["number"]
            else:
                while number in reserved:
                    number += 1
            if next_boundary is not None and number > next_boundary:
                return None
            result[id(channel)] = number
            number += 1
        return result

    def _reorder_plan(self, rows, target, allow_same=False, insertion=False, new_group=False):
        rows = sorted({row for row in rows if 0 <= row < len(self._rows)
                       and (isinstance(self._rows[row], Separator) or not self._rows[row]["locked"])})
        if not rows or not 0 <= target <= len(self._rows):
            return None
        moving = [self._rows[row] for row in rows]
        remaining = [entry for row, entry in enumerate(self._rows) if row not in rows]
        target -= sum(row < target for row in rows)
        reordered = remaining[:target] + moving + remaining[target:]
        if not allow_same and all(a is b for a, b in zip(reordered, self._rows)):
            return None
        channels = [entry for entry in reordered if not isinstance(entry, Separator)]
        moving_channels = [entry for entry in moving if not isinstance(entry, Separator)]
        remaining_channels = [entry for entry in remaining if not isinstance(entry, Separator)]
        before = sum(not isinstance(entry, Separator) for entry in remaining[:target])
        numbers = {id(channel): channel["number"] for channel in channels}
        if moving_channels:
            reserved = {channel["number"] for channel in channels if channel["locked"]}
            reserved.update(channel["number"] for channel in remaining_channels[:before])
            number = (remaining_channels[before]["number"] if before < len(remaining_channels)
                      else remaining_channels[-1]["number"] + 1 if remaining_channels else 0)
            if insertion:
                preceding_boundaries = [entry.boundary for entry in remaining[:target]
                                        if isinstance(entry, Separator)]
                previous_number = remaining_channels[before - 1]["number"] if before else -1
                number = max(previous_number, max(preceding_boundaries, default=-1)) + 1
                if new_group and target and isinstance(remaining[target - 1], Separator):
                    start = target - 1
                    while start > 0 and isinstance(remaining[start - 1], Separator):
                        start -= 1
                    separators = remaining[start:target]
                    effective = self._adjacent_boundary(separators, {id(s): s.boundary for s in separators})
                    number = max(number, (effective // 10 + 1) * 10 + 1)
            for channel in moving_channels:
                while number in reserved:
                    number += 1
                numbers[id(channel)] = number
                number += 1
            for channel in remaining_channels[before:]:
                if channel["locked"]:
                    continue
                number = max(number, channel["number"])
                while number in reserved:
                    number += 1
                numbers[id(channel)] = number
                number += 1
        boundaries = {}
        moving_separator_ids = {id(entry) for entry in moving if isinstance(entry, Separator)}
        if moving_separator_ids:
            affected_separators = set()
            for index, entry in enumerate(reordered):
                if not isinstance(entry, Separator):
                    continue
                previous = reordered[index - 1] if index else None
                adjacent_affected = (isinstance(previous, Separator)
                                     and id(previous) in affected_separators)
                if id(entry) not in moving_separator_ids and not adjacent_affected:
                    boundaries[id(entry)] = entry.boundary
                    continue
                affected_separators.add(id(entry))
                if isinstance(previous, Separator):
                    start = index - 1
                    while start > 0 and isinstance(reordered[start - 1], Separator):
                        start -= 1
                    effective = self._adjacent_boundary(reordered[start:index], boundaries)
                    boundary = (effective // 10 + 1) * 10
                else:
                    boundary = numbers[id(previous)] if previous is not None else 0
                if id(entry) not in moving_separator_ids:
                    boundary = max(boundary, entry.boundary)
                following = []
                next_boundary = None
                for later in reordered[index + 1:]:
                    if isinstance(later, Separator):
                        if id(later) not in moving_separator_ids:
                            next_boundary = later.boundary
                        break
                    following.append(later)
                if index == 0 and following and numbers[id(following[0])] == 0:
                    return None
                segment = self._segment_numbers(following, boundary, next_boundary, numbers)
                if segment is None or (next_boundary is not None and boundary > next_boundary):
                    shifted = shift_following_groups(reordered[index + 1:], boundary, numbers,
                                                     lambda row: isinstance(row, Separator), moving_separator_ids)
                    if shifted is None:
                        return None
                    numbers.update(shifted[0])
                    boundaries[id(entry)] = boundary
                    boundaries.update(shifted[1])
                    break
                numbers.update(segment)
                boundaries[id(entry)] = boundary
            last_boundary = 0
            for index, entry in enumerate(reordered):
                if isinstance(entry, Separator):
                    boundary = boundaries[id(entry)]
                    if boundary < last_boundary:
                        return None
                    last_boundary = boundary
                    if any(numbers[id(c)] > boundary for c in reordered[:index] if not isinstance(c, Separator)):
                        return None
                    if any(numbers[id(c)] <= boundary for c in reordered[index + 1:] if not isinstance(c, Separator)):
                        return None
            return numbers, boundaries
        for index, entry in enumerate(reordered):
            if not isinstance(entry, Separator):
                continue
            prior = [numbers[id(c)] for c in reordered[:index] if not isinstance(c, Separator)]
            following = [numbers[id(c)] for c in reordered[index + 1:] if not isinstance(c, Separator)]
            low = max(prior, default=0)
            high = min(following, default=None)
            if high is not None and low >= high:
                return None
            boundaries[id(entry)] = max(low, min(entry.boundary, high - 1) if high is not None else entry.boundary)
        # Adjacent separators must retain their displayed order after sorting.
        last = 0
        for entry in reordered:
            if isinstance(entry, Separator):
                boundaries[id(entry)] = max(last, boundaries[id(entry)])
                last = boundaries[id(entry)]
        return numbers, boundaries

    def _clear_preview(self):
        if not self._preview_active:
            return
        self._preview_active = False
        header = self.table.verticalHeader()
        scroll = self.table.verticalScrollBar().value()
        for logical in range(len(self._rows)):
            header.moveSection(header.visualIndex(logical), logical)
        self.table.verticalScrollBar().setValue(scroll)
        self.table.blockSignals(True)
        for row, entry in enumerate(self._rows):
            item = self.table.item(row, 0)
            assert item is not None
            item.setText("" if isinstance(entry, Separator) else str(entry["number"]))
            item.setForeground(QColor("gray") if not isinstance(entry, Separator) and entry["locked"]
                               else self.table.palette().text())
        self.table.blockSignals(False)

    def _preview_reorder(self, rows, target):
        self._clear_preview()
        plan = self._reorder_plan(rows, target)
        if plan is None:
            return
        numbers, boundaries = plan
        self._preview_active = True
        moving = sorted({row for row in rows if 0 <= row < len(self._rows)
                         and (isinstance(self._rows[row], Separator) or not self._rows[row]["locked"])})
        ordered = [row for row in range(len(self._rows)) if row not in moving]
        position = target - sum(row < target for row in moving)
        ordered[position:position] = moving
        ordered.sort(key=lambda row: (boundaries[id(self._rows[row])], 1)
                     if isinstance(self._rows[row], Separator)
                     else (numbers[id(self._rows[row])], 0))
        header = self.table.verticalHeader()
        scroll = self.table.verticalScrollBar().value()
        for visual, logical in enumerate(ordered):
            header.moveSection(header.visualIndex(logical), visual)
        self.table.verticalScrollBar().setValue(scroll)
        self.table.blockSignals(True)
        for row, entry in enumerate(self._rows):
            if isinstance(entry, Separator):
                continue
            old = entry["number"]
            number = numbers[id(entry)]
            if number != old:
                item = self.table.item(row, 0)
                assert item is not None
                item.setText(str(number))
                item.setForeground(QColor("red"))
        self.table.blockSignals(False)

    def reorder_channels(self, rows, target, *, insertion=False):
        self._clear_preview()
        selected = [self._rows[row] for row in sorted(set(rows)) if 0 <= row < len(self._rows)]
        plan = self._reorder_plan(rows, target, insertion=insertion)
        if plan is None:
            return False
        numbers, boundaries = plan
        for entry in self._rows:
            if isinstance(entry, Separator):
                entry.boundary = boundaries[id(entry)]
            else:
                entry["number"] = numbers[id(entry)]
        moving_indices = sorted({row for row in rows if 0 <= row < len(self._rows)
                                 and (isinstance(self._rows[row], Separator) or not self._rows[row]["locked"])})
        moving = [self._rows[row] for row in moving_indices]
        remaining = [entry for row, entry in enumerate(self._rows) if row not in moving_indices]
        position = target - sum(row < target for row in moving_indices)
        self._rows = remaining[:position] + moving + remaining[position:]
        self._sort_refresh(selected)
        return True

    def export_list(self):
        """Export the current working copy as a native JSON list."""
        try:
            data = serialize_list(self._channels, self._separators).encode("utf-8")
        except (ValueError, UnicodeError) as exc:
            QMessageBox.warning(self, "Cannot export list", str(exc))
            return
        path, _ = QFileDialog.getSaveFileName(self, "Export list", "", "JSON files (*.json);;All files (*)")
        if not path:
            return
        output = QSaveFile(path)
        if not output.open(QIODevice.OpenModeFlag.WriteOnly):
            QMessageBox.warning(self, "Cannot export list", output.errorString())
            return
        if output.write(data) != len(data) or not output.commit():
            error = output.errorString()
            output.cancelWriting()
            QMessageBox.warning(self, "Cannot export list", error)

    def _choose_list_source(self, title):
        dialog = QDialog(self)
        dialog.setWindowTitle(title)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("Enter an HTTP(S) URL or choose a local file:"))
        row = QHBoxLayout()
        source = QLineEdit()
        browse = QPushButton("Browse…")
        def choose_file():
            path, _ = QFileDialog.getOpenFileName(dialog, title, "", "List files (*.json *.m3u *.m3u8);;All files (*)")
            if path:
                source.setText(path)
        browse.clicked.connect(choose_file)
        row.addWidget(source)
        row.addWidget(browse)
        layout.addLayout(row)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        return source.text().strip() if dialog.exec() == QDialog.DialogCode.Accepted else ""

    def import_list(self):
        source = self._choose_list_source("Import list")
        if source:
            self._load_list(source, False)

    def add_from_list(self):
        source = self._choose_list_source("Add from list")
        if source:
            self._load_list(source, True)

    def _load_list(self, source, add):
        if self._list_reply is not None:
            return
        url = QUrl(source)
        if url.scheme().lower() in ("http", "https"):
            if not url.host():
                QMessageBox.warning(self, "Cannot load list", "Enter a valid HTTP(S) URL.")
                return
        elif url.scheme().lower() == "file":
            if not url.isLocalFile() or url.host() not in ("", "localhost"):
                QMessageBox.warning(self, "Cannot load list", "Only local file URLs are supported.")
                return
        elif not url.scheme():
            url = QUrl.fromLocalFile(os.path.abspath(os.path.expanduser(source)))
        else:
            QMessageBox.warning(self, "Cannot load list", "Only HTTP(S) URLs and local files are supported.")
            return
        request = QNetworkRequest(url)
        request.setAttribute(QNetworkRequest.Attribute.RedirectPolicyAttribute,
                             QNetworkRequest.RedirectPolicy.NoLessSafeRedirectPolicy)
        reply = self._network.get(request)
        reply.setReadBufferSize(MAX_LIST_BYTES + 1)
        self._list_reply = reply
        self._list_data = bytearray()
        self._list_add = add
        self._list_target = self._selected_rows()[0] if self._selected_rows() else len(self._rows)
        progress = QProgressDialog("Loading channel list…", "Cancel", 0, 0, self)
        progress.setWindowModality(Qt.WindowModality.WindowModal)
        progress.setAutoClose(False)
        progress.canceled.connect(self._cancel_list_load)
        self._list_progress = progress
        reply.readyRead.connect(self._list_ready_read)
        reply.finished.connect(self._list_finished)
        self._list_timer.start(LIST_TIMEOUT_MS)
        progress.show()

    def _cancel_list_load(self):
        reply = self._list_reply
        if reply is None:
            return
        self._list_reply = None
        self._list_timer.stop()
        reply.abort()
        reply.deleteLater()
        if self._list_progress is not None:
            self._list_progress.close()
            self._list_progress.deleteLater()
            self._list_progress = None

    def _list_timeout(self):
        if self._list_reply is not None:
            self._cancel_list_load()
            QMessageBox.warning(self, "Cannot load list", "Loading the list timed out.")

    def _list_ready_read(self):
        reply = self._list_reply
        if reply is None:
            return
        self._list_data.extend(reply.read(MAX_LIST_BYTES + 1 - len(self._list_data)).data())
        if len(self._list_data) > MAX_LIST_BYTES or reply.bytesAvailable():
            self._cancel_list_load()
            QMessageBox.warning(self, "Cannot load list", "The list exceeds the download size limit.")

    def _list_finished(self):
        reply = self._list_reply
        if reply is None:
            return
        self._list_ready_read()
        if self._list_reply is None:
            return
        error = reply.errorString() if reply.error() != QNetworkReply.NetworkError.NoError else None
        data = bytes(self._list_data)
        base_url = reply.url()
        add, target = self._list_add, self._list_target
        self._cancel_list_load()
        if error:
            QMessageBox.warning(self, "Cannot load list", error)
            return
        try:
            text = data.decode("utf-8-sig")
            parsed = parse_list(text, allow_m3u=add)
            if add and not text.lstrip("\ufeff \t\r\n").startswith(("{", "[")):
                self._resolve_m3u_sources(parsed["channels"], base_url, text)
            apply_import_shuffle(parsed["channels"], self.import_shuffle.isChecked(), _shuffle_available)
        except (ValueError, UnicodeError) as exc:
            QMessageBox.warning(self, "Cannot load list", str(exc))
            return
        if add:
            if not self._add_parsed_list(parsed, target):
                QMessageBox.warning(self, "Cannot add list", "Locked numbers or separator boundaries prevent insertion at the selected position.")
        elif QMessageBox.question(self, "Replace list", "Replace the current channel list?",
                                  QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                  QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            self._clear_preview()
            self._rows = deepcopy(parsed["channels"]) + [Separator(value) for value in parsed["separators"]]
            self._sort_refresh([])

    @staticmethod
    def _resolve_m3u_sources(channels, base_url, text):
        """Resolve M3U references only; native list paths are deliberately untouched."""
        remote = base_url.scheme().lower() in ("http", "https")
        lines = (line.strip() for line in text.lstrip("\ufeff \t\r\n").splitlines()
                 if line.strip() and not line.strip().startswith("#"))
        for channel, original in zip(channels, lines):
            source = channel["source"]
            if channel["type"] != "file" or original.lower().startswith("file:"):
                continue
            if remote and (source.startswith("/") or (not ntpath.isabs(source) and not ntpath.splitdrive(source)[0])):
                channel["source"] = urljoin(base_url.toString(), source)
                channel["type"] = "url"
            elif base_url.isLocalFile() and not os.path.isabs(source) and not ntpath.isabs(source) and not ntpath.splitdrive(source)[0]:
                path = os.path.normpath(os.path.join(os.path.dirname(base_url.toLocalFile()), source))
                channel["source"] = QUrl.fromLocalFile(path).toLocalFile()

    def _add_parsed_list(self, parsed, target):
        """Plan insertion on copies, committing only if the entire list fits."""
        if not parsed["channels"] and not parsed["separators"]:
            return True
        old_rows, old_channels, old_separators = self._rows, self._channels, self._separators
        self._rows = list(old_rows)
        imported = deepcopy(parsed["channels"]) + [Separator(value) for value in parsed["separators"]]
        for entry in imported:
            if not isinstance(entry, Separator):
                entry["locked"] = False
                entry.setdefault("offline_count", 0)
        imported.sort(key=lambda entry: (entry.boundary, 1) if isinstance(entry, Separator)
                      else (entry["number"], 0))
        start = len(self._rows)
        self._rows.extend(imported)
        self._channels = [entry for entry in self._rows if not isinstance(entry, Separator)]
        try:
            plan = self._reorder_plan(range(start, len(self._rows)), target, allow_same=True,
                                      insertion=True, new_group=True)
            if plan is None:
                return False
            numbers, boundaries = plan
            expected = self._rows[:target] + imported + self._rows[target:start]
            keys = [(boundaries[id(entry)], 1) if isinstance(entry, Separator)
                    else (numbers[id(entry)], 0) for entry in expected]
            channel_numbers = [numbers[id(entry)] for entry in expected if not isinstance(entry, Separator)]
            if keys != sorted(keys) or len(channel_numbers) != len(set(channel_numbers)):
                return False
            for entry in self._rows:
                if isinstance(entry, Separator):
                    entry.boundary = boundaries[id(entry)]
                else:
                    entry["number"] = numbers[id(entry)]
            result = expected
        finally:
            self._rows, self._channels, self._separators = old_rows, old_channels, old_separators
        self._clear_preview()
        self._rows = result
        self._sort_refresh(imported)
        return True

    def insert_channel(self):
        rows = self._selected_rows()
        target = rows[0] if rows else len(self._rows)
        before_separator = target < len(self._rows) and isinstance(self._rows[target], Separator)
        used = {channel["number"] for channel in self._channels}
        number = max(max(used, default=0), max(self._separators, default=0)) + 1
        channel = {"number": number, "name": "", "type": "url", "source": "",
                   "locked": False, "active": True, "shuffle": False, "shuffle_seed": str(uuid4()),
                                      "offline_count": 0}
        self._rows.append(channel)
        if target < len(self._rows) - 1:
            if not self.reorder_channels([len(self._rows) - 1], target, insertion=before_separator):
                self._rows.pop()
                QMessageBox.warning(self, "Cannot insert channel", "The selected position cannot be represented with these boundaries or locks.")
                return
        else:
            self._sort_refresh([channel])
        row = next(row for row, entry in enumerate(self._rows) if entry is channel)
        self.table.setCurrentCell(row, 1)
        item = self.table.item(row, 1)
        assert item is not None
        self.table.editItem(item)

    def insert_separator(self):
        rows = self._selected_rows()
        index = rows[-1] + 1 if rows else len(self._rows)
        preceding = [entry for entry in self._rows[:index] if not isinstance(entry, Separator)]
        boundary = preceding[-1]["number"] if preceding else 0
        if index and isinstance(self._rows[index - 1], Separator):
            start = index - 1
            while start > 0 and isinstance(self._rows[start - 1], Separator):
                start -= 1
            prior = self._rows[start:index]
            effective = self._adjacent_boundary(prior, {id(entry): entry.boundary for entry in prior})
            boundary = (effective // 10 + 1) * 10
        adjacent = []
        cursor = index
        effective_boundary = boundary
        while cursor < len(self._rows) and isinstance(self._rows[cursor], Separator):
            entry = self._rows[cursor]
            effective_boundary = max(entry.boundary, (effective_boundary // 10 + 1) * 10)
            adjacent.append((entry, effective_boundary))
            cursor += 1
        following = []
        for entry in self._rows[cursor:]:
            if isinstance(entry, Separator):
                next_boundary = entry.boundary
                break
            following.append(entry)
        else:
            next_boundary = None
        current_numbers = {id(channel): channel["number"] for channel in self._channels}
        numbers = self._segment_numbers(following, effective_boundary, next_boundary, current_numbers)
        if numbers is None or (next_boundary is not None and effective_boundary > next_boundary):
            shifted = shift_following_groups(self._rows[index:], boundary, current_numbers,
                                             lambda row: isinstance(row, Separator))
            if shifted is None:
                QMessageBox.warning(self, "Cannot insert separator", "Locked channel numbers prevent numbering the following groups.")
                return
            numbers, shifted_boundaries = shifted
            following = [entry for entry in self._rows[index:] if not isinstance(entry, Separator)]
            adjacent = [(entry, shifted_boundaries[id(entry)]) for entry in self._rows[index:]
                        if isinstance(entry, Separator)]
        selected = [self._rows[row] for row in rows]
        for channel in following:
            channel["number"] = numbers[id(channel)]
        for entry, updated_boundary in adjacent:
            entry.boundary = updated_boundary
        self._rows.insert(index, Separator(boundary))
        self._sort_refresh(selected)

    def renumber_channels(self):
        selected = [self._rows[row] for row in self._selected_rows()]
        reserved = {channel["number"] for channel in self._channels if channel["locked"]}
        numbers = {}
        boundaries = {}
        number = 1
        for entry in self._rows:
            if isinstance(entry, Separator):
                end = number - 1
                boundaries[id(entry)] = end
                number = (end // 10 + 1) * 10 + 1
            else:
                if entry["locked"]:
                    if entry["number"] < number:
                        QMessageBox.warning(self, "Cannot renumber", "Locked channel numbers prevent renumbering in order.")
                        return
                    number = entry["number"]
                else:
                    while number in reserved:
                        number += 1
                numbers[id(entry)] = number
                number += 1
        for entry in self._rows:
            if isinstance(entry, Separator):
                entry.boundary = boundaries[id(entry)]
            else:
                entry["number"] = numbers[id(entry)]
        self._sort_refresh(selected)

    def delete_channel(self):
        rows = self._selected_rows()
        if not rows:
            return
        answer = QMessageBox.question(self, "Delete rows", f"Delete {len(rows)} selected channel(s) or separator(s)?",
                                      QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                      QMessageBox.StandardButton.No)
        if answer == QMessageBox.StandardButton.Yes:
            for row in reversed(rows):
                del self._rows[row]
            self._sort_refresh([])

    def accept(self):
        self._cancel_list_load()
        numbers = set()
        for channel in self._channels:
            if not channel["name"].strip() or not channel["source"].strip():
                QMessageBox.warning(self, "Invalid channel", "Every channel needs a name and source.")
                return
            if channel["number"] in numbers:
                QMessageBox.warning(self, "Invalid channels", "Channel numbers must be unique.")
                return
            numbers.add(channel["number"])
        result = deepcopy(self._settings)
        result.update(startup_window=self.startup_window.currentData(),
                      startup_channel=self.startup_channel.currentData(),
                      startup_channel_number=self.startup_channel_number.value(),
                      borderless_windowed=self.borderless_windowed.isChecked(),
                      always_on_top=self.always_on_top.isChecked(),
                      import_shuffle=self.import_shuffle.isChecked(),
                      auto_remove_after=self.auto_remove_after.value(),
                      offline_check_interval_days=self.offline_check_interval_days.value(),
                      aspect_ratio=self.aspect_ratio.currentData(),
                      youtube_max_height=self.youtube_max_height.currentData(),
                      banner_mode=self.banner_mode.currentData())

        result["separators"] = list(self._separators)
        result["channels"] = sorted(deepcopy(self._channels), key=lambda channel: channel["number"])
        self._result_settings = result
        super().accept()

    def reject(self):
        self._cancel_list_load()
        self._result_settings = None
        super().reject()

    def result_settings(self):
        """Return an independent saved dictionary, or None if not accepted."""
        return deepcopy(self._result_settings)
