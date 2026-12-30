"""Working-copy channel editor for a host application's F12 setup action."""

import ntpath
import os
from copy import deepcopy
from urllib.parse import parse_qs, urljoin, urlsplit
from uuid import uuid4

from PySide6.QtCore import QIODevice, QSaveFile, Qt, QTimer, QUrl
from PySide6.QtGui import QDrag  # noqa: F401 - used by ChannelTable's lazy import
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
    QPlainTextEdit,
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
from virtual_tv.discovery import youtube_channel_url

MAX_LIST_BYTES = 5 * 1024 * 1024
LIST_TIMEOUT_MS = 30000
# QTableWidget materializes five items per row; bound memory and UI work.
MAX_CHANNEL_ROW = 10000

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
    """Edit settings; an optional GUI-thread callback supplies recent channel-load events.

    Without a callback, the standalone diagnostics log stays empty. The callback
    returns a snapshot of safe, already-formatted events, not general log records.
    result_settings() is None unless saved.
    """

    def __init__(self, settings, parent=None, *, current_channel_number=None, channel_load_log_snapshot=None):
        super().__init__(parent)
        if not isinstance(settings, dict):
            raise TypeError("settings must be a dictionary")
        self._settings = deepcopy(settings)
        self._result_settings = None
        self._preview_active = False
        self._number_edit_active = False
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
        self._original_channels = {channel["number"]: channel for channel in self._channels}
        self._rows: list[dict | None] = []
        self._sheet_error = None
        try:
            self._replace_channels(self._channels)
        except ValueError as exc:
            self._sheet_error = str(exc)
            self._channels = []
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

        insert = QPushButton("Insert")
        renumber = QPushButton("Renumber")
        active = QPushButton("Activate / Deactivate")
        delete = QPushButton("Delete")
        insert.clicked.connect(self.insert_empty_row)
        renumber.clicked.connect(self.renumber_channels)
        active.clicked.connect(self.toggle_active)
        delete.clicked.connect(self.delete_channel)
        actions = QHBoxLayout()
        for button in (insert, renumber, active, delete):
            actions.addWidget(button)
        actions.addStretch()
        channel_page = QWidget()
        channel_layout = QVBoxLayout(channel_page)
        if self._sheet_error:
            warning = QLabel(f"Cannot edit this channel list: {self._sheet_error} No settings can be saved here.")
            warning.setWordWrap(True)
            channel_layout.addWidget(warning)
            self.table.setEnabled(False)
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
        self.startup_channel_number.setRange(1, 2147483647)
        self.borderless_windowed = QCheckBox("Borderless when windowed")
        self.always_on_top = QCheckBox("Always on top")
        self.import_shuffle = QCheckBox("Shuffle newly imported folders and playlists")
        self.playback_diagnostics = QCheckBox("Playback diagnostics")

        self.auto_remove_after = QSpinBox()
        self.auto_remove_after.setRange(0, 2147483647)
        auto_remove = settings.get("auto_remove_after", 3)
        self.auto_remove_after.setValue(auto_remove if type(auto_remove) is int and 0 <= auto_remove <= 2147483647 else 0)
        self.offline_check_interval_days = QSpinBox()
        self.offline_check_interval_days.setRange(0, 2147483647)
        interval = settings.get("offline_check_interval_days", 3)
        self.offline_check_interval_days.setValue(interval if type(interval) is int and 0 <= interval <= 2147483647 else 0)
        self.aspect_ratio = QComboBox()
        for label, value in (("16:9", "16:9"), ("4:3", "4:3")):
            self.aspect_ratio.addItem(label, value)
        self.render_mode = QComboBox()
        mode = settings.get("render_mode")
        known_modes = ("auto", "hardware", "software", "software_low")
        self._unknown_render_mode = mode is not None and (not isinstance(mode, str) or mode not in known_modes)
        if mode is None or self._unknown_render_mode:
            self.render_mode.addItem("Legacy (keep previous resolution)", None)
        for label, value in (("Hardware", "hardware"),
                             ("Software", "software"), ("Software (low)", "software_low")):
            self.render_mode.addItem(label, value)
        self.render_mode.setToolTip(
            "Rendering mode applies on the next video load. Hardware requires native X11 rendering. "
            "Legacy keeps the previous resolution and session-cap behavior."
        )
        if mode == "auto":
            self.render_mode.setToolTip(self.render_mode.toolTip() +
                                        " Saved Auto mode will change to the selected mode when you save "
                                        "(Hardware by default); "
                                        "Hardware does not automatically fall back to software.")
        index = self.render_mode.findData("hardware" if mode == "auto" else mode) if not self._unknown_render_mode else 0
        self.render_mode.setCurrentIndex(index)
        self._render_mode_changed = False
        self.render_mode.currentIndexChanged.connect(self._mark_render_mode_changed)
        self.render_mode.activated.connect(self._mark_render_mode_changed)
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
        self.borderless_windowed.setChecked(settings.get("borderless_windowed", True) is True)
        self.always_on_top.setChecked(settings.get("always_on_top", False) is True)
        self.import_shuffle.setChecked(settings.get("import_shuffle", True) is True)
        self.playback_diagnostics.setChecked(settings.get("playback_diagnostics", False) is True)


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
        options.addRow("Rendering", self.render_mode)
        if mode == "auto":
            migration_notice = QLabel("Previously saved Auto rendering will change to the selected mode on save "
                                      "(Hardware by default). Hardware does not automatically fall back to software.")
            migration_notice.setWordWrap(True)
            options.addRow("", migration_notice)
        options.addRow("YouTube preferred quality", self.youtube_max_height)
        options.addRow("Channel banner (Spacebar)", self.banner_mode)

        self.diagnostics_tab = QWidget()
        self.diagnostics_layout = QVBoxLayout(self.diagnostics_tab)
        self.diagnostics_layout.addWidget(self.playback_diagnostics)

        info = QLabel("Recent channel loads (this session only). Events update automatically and contain "
                      "only channel numbers, timings and diagnostic categories.")
        info.setWordWrap(True)
        self.diagnostics_layout.addWidget(info)
        self.channel_load_log_view = QPlainTextEdit()
        self.channel_load_log_view.setReadOnly(True)
        self.channel_load_log_view.setPlaceholderText("No channel load events yet.")
        self.diagnostics_layout.addWidget(self.channel_load_log_view)
        self._channel_load_log_snapshot = channel_load_log_snapshot
        self._channel_load_log_last = None
        self._channel_load_log_timer = QTimer(self)
        self._channel_load_log_timer.setInterval(250)
        self._channel_load_log_timer.timeout.connect(self._refresh_channel_load_log)
        self.finished.connect(self._channel_load_log_timer.stop)
        if channel_load_log_snapshot is not None:
            self._refresh_channel_load_log()
            self._channel_load_log_timer.start()

        tabs = QTabWidget()
        tabs.addTab(channel_page, "Channels")
        tabs.addTab(options_page, "Options")
        tabs.addTab(self.diagnostics_tab, "Diagnostics")
        tabs.addTab(about_page, "About")
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        if self._sheet_error:
            buttons.button(QDialogButtonBox.StandardButton.Save).setEnabled(False)
        layout = QVBoxLayout(self)
        layout.addWidget(tabs)
        layout.addWidget(buttons)
        self._refresh()
        if current_channel_number is not None:
            for row, entry in enumerate(self._rows):
                if entry is not None and entry is self._original_channels.get(current_channel_number):
                    self.table.setCurrentCell(row, 0)
                    self.table.selectRow(row)
                    self.table.setFocus(Qt.FocusReason.OtherFocusReason)
                    item = self.table.item(row, 0)
                    if item is not None:
                        self.table.scrollToItem(item)
                    break

    def _refresh_channel_load_log(self):
        if self._channel_load_log_snapshot is None:
            return
        snapshot = tuple(self._channel_load_log_snapshot())
        if snapshot != self._channel_load_log_last:
            self._channel_load_log_last = snapshot
            self.channel_load_log_view.setPlainText('\n'.join(snapshot))

    def _replace_channels(self, channels):
        """Place records at their numbers, retaining a legacy zero in a free row."""
        channels = [c for c in channels if c["name"].strip() or c["source"].strip()]
        numbers = [c["number"] for c in channels]
        if len(numbers) != len(set(numbers)):
            raise ValueError("channel numbers must be unique")
        positive = [c for c in channels if c["number"] > 0]
        maximum = max((c["number"] for c in positive), default=0)
        if maximum > MAX_CHANNEL_ROW or (0 in numbers and maximum == MAX_CHANNEL_ROW and len(positive) == maximum):
            raise ValueError(f"channel numbers exceed the spreadsheet limit of {MAX_CHANNEL_ROW}")
        self._rows = [None] * maximum
        for channel in positive:
            index = channel["number"] - 1
            if self._rows[index] is not None:
                raise ValueError("channel numbers must be unique")
            self._rows[index] = channel
        for channel in channels:
            channel["locked"] = False
            channel.setdefault("active", True)
            channel.setdefault("shuffle", False)
            channel.setdefault("offline_count", 0)
            channel.setdefault("shuffle_seed", str(uuid4()))
            if channel["number"] == 0:
                try:
                    index = self._rows.index(None)
                except ValueError:
                    index = len(self._rows)
                    self._rows.append(None)
                self._rows[index] = channel
        self._sync_rows()

    def _sync_rows(self):
        while self._rows and self._rows[-1] is None:
            self._rows.pop()
        self._channels = []
        self._separators = []
        for index, channel in enumerate(self._rows):
            if channel is not None:
                channel["number"] = index + 1
                channel["locked"] = False
                self._channels.append(channel)

    def _refresh(self):
        self._sync_rows()
        self.table.blockSignals(True)
        self.table.setRowCount(len(self._rows) + 100)
        for row in range(self.table.rowCount()):
            entry = self._rows[row] if row < len(self._rows) else None
            values = (str(row + 1), entry["name"] if entry else "", entry["source"] if entry else "")
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if (column == 0 and entry is None) or row >= MAX_CHANNEL_ROW:
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                if entry and not entry["active"]:
                    font = item.font()
                    font.setStrikeOut(True)
                    item.setFont(font)
                self.table.setItem(row, column, item)
            item = QTableWidgetItem()
            item.setFlags((item.flags() & ~Qt.ItemFlag.ItemIsEditable) | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Checked if entry and entry["shuffle"] else Qt.CheckState.Unchecked)
            if not entry or not _shuffle_available(entry):
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEnabled & ~Qt.ItemFlag.ItemIsUserCheckable)
            self.table.setItem(row, 3, item)
            item = QTableWidgetItem(str(entry.get("offline_count", 0)) if entry else "")
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable & ~Qt.ItemFlag.ItemIsUserCheckable)
            self.table.setItem(row, 4, item)
        self.table.blockSignals(False)

    def _selected_rows(self):
        return sorted(index.row() for index in self.table.selectionModel().selectedRows())

    def _item_changed(self, item):
        row, column = item.row(), item.column()
        channel = self._rows[row] if 0 <= row < len(self._rows) else None
        if column == 0:
            if not self._number_edit_active:
                self._edit_channel_number(item, row, channel)
            return
        if column == 3:
            if channel and _shuffle_available(channel):
                channel["shuffle"] = item.checkState() == Qt.CheckState.Checked
            return
        if column not in (1, 2) or row >= MAX_CHANNEL_ROW:
            return
        value = item.text().strip()
        if channel is None:
            if not value:
                return
            self._rows.extend([None] * (row + 1 - len(self._rows)))
            channel = {"number": row + 1, "name": "", "source": "", "type": "url",
                       "locked": False, "active": True, "shuffle": False,
                       "shuffle_seed": str(uuid4()), "offline_count": 0}
            self._rows[row] = channel
        field = FIELDS[column]
        channel[field] = value
        if not channel["name"].strip() and not channel["source"].strip():
            self._rows[row] = None
        if field == "source" and value:
            channel["type"] = _source_type(value)
        selected = self._selected_rows()
        self._refresh()
        self._select_rows(selected)

    def _edit_channel_number(self, item, row, channel):
        """Move a populated row to an edited channel number."""
        text = item.text().strip()
        blocked = self.table.blockSignals(True)
        try:
            item.setText(str(row + 1))
        finally:
            self.table.blockSignals(blocked)
        if channel is None:
            return
        try:
            number = int(text)
        except ValueError:
            return
        if not 1 <= number <= MAX_CHANNEL_ROW or number == row + 1:
            return
        target = number - 1
        self._number_edit_active = True
        try:
            if target < len(self._rows) and self._rows[target] is not None:
                prompt = QMessageBox(self)
                prompt.setWindowTitle("Channel number occupied")
                prompt.setText(f"Channel {number} is already occupied.")
                insert = prompt.addButton("Insert", QMessageBox.ButtonRole.AcceptRole)
                swap = prompt.addButton("Swap positions", QMessageBox.ButtonRole.ActionRole)
                prompt.addButton(QMessageBox.StandardButton.Cancel)
                prompt.exec()
                clicked = prompt.clickedButton()
                if clicked == insert:
                    moved = self.spreadsheet_drop([row], target, "above" if target < row else "below")
                elif clicked == swap:
                    moved = self.spreadsheet_drop([row], target, "swap")
                else:
                    return
                if not moved:
                    return
            else:
                self._rows.extend([None] * max(0, target + 1 - len(self._rows)))
                self._rows[target], self._rows[row] = self._rows[row], None
                self._refresh()
                self.table.clearSelection()
                self._select_rows([target])
            self.table.setCurrentCell(target, 0)
            self.table.setFocus(Qt.FocusReason.OtherFocusReason)
            target_item = self.table.item(target, 0)
            if target_item is not None:
                self.table.scrollToItem(target_item)
        finally:
            self._number_edit_active = False

    def insert_empty_row(self):
        """Insert a blank before the first selected row, shifting later rows."""
        rows = self._selected_rows()
        if not rows or rows[0] >= MAX_CHANNEL_ROW:
            return
        row = rows[0]
        if len(self._rows) >= MAX_CHANNEL_ROW:
            QMessageBox.warning(self, "Cannot insert row",
                                f"Insertion would move a channel beyond {MAX_CHANNEL_ROW}.")
            return
        if row < len(self._rows):
            self._rows.insert(row, None)
        self._refresh()
        self.table.clearSelection()
        self.table.setCurrentCell(row, 1)
        self.table.setFocus(Qt.FocusReason.OtherFocusReason)
        item = self.table.item(row, 1)
        if item is not None:
            self.table.scrollToItem(item)

    def toggle_active(self):
        rows = self._selected_rows()
        channels = [channel for row in rows if row < len(self._rows)
                    if (channel := self._rows[row]) is not None]
        if channels:
            value = not all(channel["active"] for channel in channels)
            for channel in channels:
                channel["active"] = value
            self._refresh()
            self._select_rows(rows)

    def _select_rows(self, rows):
        selection = self.table.selectionModel()
        for row in rows:
            selection.select(self.table.model().index(row, 0),
                             selection.SelectionFlag.Select | selection.SelectionFlag.Rows)

    def _clear_preview(self):
        self._preview_active = False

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
        self._list_target = self._selected_rows()[0] if self._selected_rows() else max((c["number"] for c in self._channels), default=0)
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
                QMessageBox.warning(self, "Cannot add list", f"The list would exceed the spreadsheet limit of {MAX_CHANNEL_ROW} rows.")
        elif QMessageBox.question(self, "Replace list", "Replace the current channel list?",
                                  QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                  QMessageBox.StandardButton.No) == QMessageBox.StandardButton.Yes:
            try:
                self._replace_channels(deepcopy(parsed["channels"]))
            except ValueError as exc:
                QMessageBox.warning(self, "Cannot load list", str(exc))
                return
            self._clear_preview()
            self._refresh()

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
        imported = sorted((channel for channel in deepcopy(parsed["channels"])
                           if channel["name"].strip() or channel["source"].strip()),
                          key=lambda channel: channel["number"])
        if not imported:
            return True
        target = max(0, min(target, self.table.rowCount()))
        first = imported[0]["number"]
        span = imported[-1]["number"] - first + 1
        if span > MAX_CHANNEL_ROW or target + span > MAX_CHANNEL_ROW:
            return False
        block = [None] * span
        for channel in imported:
            channel["locked"] = False
            channel.setdefault("active", True)
            channel.setdefault("shuffle", False)
            channel.setdefault("offline_count", 0)
            channel.setdefault("shuffle_seed", str(uuid4()))
            block[channel["number"] - first] = channel
        rows = self._rows.copy()
        rows.extend([None] * max(0, target + span - len(rows)))
        if all(entry is None for entry in rows[target:target + span]):
            rows[target:target + span] = block
        else:
            rows[target:target] = block
        if any(entry is not None for entry in rows[MAX_CHANNEL_ROW:]):
            return False
        selected = [target + channel["number"] - first for channel in imported]
        self._rows = rows
        self._refresh()
        self.table.clearSelection()
        self._select_rows(selected)
        return True

    def spreadsheet_drop(self, rows, target, action):
        """Move selected spreadsheet rows, including any gaps between them."""
        rows = sorted(set(rows))
        count = self.table.rowCount()
        if (not rows or any(row < 0 or row >= count for row in rows)
                or target < 0 or target >= count or action not in ("above", "below", "swap")):
            return False
        if action == "swap" and len(rows) != 1:
            return False
        if target in rows:
            return False
        sheet = self._rows.copy()
        sheet.extend([None] * max(0, max(target, rows[-1]) + 1 - len(sheet)))
        if action == "swap":
            source = rows[0]
            sheet[source], sheet[target] = sheet[target], sheet[source]
            selected = [target]
        else:
            moving = [sheet[row] for row in rows]
            remaining = [entry for row, entry in enumerate(sheet) if row not in rows]
            position = target + (action == "below") - sum(row < target + (action == "below") for row in rows)
            sheet = remaining[:position] + moving + remaining[position:]
            selected = range(position, position + len(moving))
        if any(entry is not None for entry in sheet[MAX_CHANNEL_ROW:]):
            return False
        self._rows = sheet
        self._refresh()
        self.table.clearSelection()
        self._select_rows(selected)
        return True

    def renumber_channels(self):
        selected = self._selected_rows()
        if selected:
            start, end = selected[0], selected[-1] + 1
        else:
            answer = QMessageBox.question(self, "Renumber channels", "Compact the entire channel list?",
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                          QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
            start, end = 0, len(self._rows)
        end = min(end, len(self._rows))
        if start >= end:
            return
        entries = [entry for entry in self._rows[start:end] if entry is not None]
        self._rows[start:end] = entries + [None] * (end - start - len(entries))
        self._refresh()
        self.table.clearSelection()
        self._select_rows(range(start, start + len(entries)))

    def delete_channel(self):
        rows = self._selected_rows()
        occupied = [row for row in rows if row < len(self._rows) and self._rows[row] is not None]
        empty = [row for row in rows if row < len(self._rows) and self._rows[row] is None]
        if not occupied and not empty:
            return
        if occupied:
            answer = QMessageBox.question(self, "Delete rows", f"Clear {len(occupied)} selected channel(s)?",
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                          QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                return
        for row in occupied:
            self._rows[row] = None
        for row in reversed(empty):
            del self._rows[row]
        selected = sorted({row - sum(removed < row for removed in empty) for row in rows})
        self._refresh()
        self.table.clearSelection()
        self._select_rows(selected)

    def _mark_render_mode_changed(self):
        self._render_mode_changed = True

    def accept(self):
        if self._sheet_error:
            return
        self._cancel_list_load()
        result = deepcopy(self._settings)
        result.pop("full_reload_channels", None)
        result.update(startup_window=self.startup_window.currentData(),
                      startup_channel=self.startup_channel.currentData(),
                      startup_channel_number=self.startup_channel_number.value(),
                      borderless_windowed=self.borderless_windowed.isChecked(),
                      always_on_top=self.always_on_top.isChecked(),
                      import_shuffle=self.import_shuffle.isChecked(),
                      auto_renumber=False,
                      auto_remove_after=self.auto_remove_after.value(),
                      offline_check_interval_days=self.offline_check_interval_days.value(),
                      aspect_ratio=self.aspect_ratio.currentData(),
                      playback_diagnostics=self.playback_diagnostics.isChecked(),

                      youtube_max_height=self.youtube_max_height.currentData(),
                      banner_mode=self.banner_mode.currentData())
        if not self._unknown_render_mode or self._render_mode_changed:
            result["render_mode"] = self.render_mode.currentData()

        result["separators"] = []
        result["channels"] = sorted(deepcopy(self._channels), key=lambda channel: channel["number"])
        current = {id(channel): channel["number"] for channel in self._channels}
        result["_channel_number_map"] = {number: current.get(id(channel))
                                         for number, channel in self._original_channels.items()}
        self._result_settings = result
        super().accept()

    def reject(self):
        self._cancel_list_load()
        self._result_settings = None
        super().reject()

    def result_settings(self):
        """Return an independent saved dictionary, or None if not accepted."""
        return deepcopy(self._result_settings)
