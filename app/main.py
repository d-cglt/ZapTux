"""Experimental integration of the setup, configuration and video experiments."""

from __future__ import annotations

import logging
import os
import queue
import random
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict, replace
from datetime import date
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast
from urllib.parse import parse_qs, urlsplit

ROOT = Path(__file__).resolve().parent.parent
playback_log = logging.getLogger('zaptux.audio')
DIRECT_AUTH_RETRY_DELAY = 3.0
DIRECT_AUTH_MAX_RETRIES = 5
CHANNEL_LOAD_LOG_LIMIT = 200


def _lavfi_escape(text, special):
    return ''.join('\\' + char if char in special else char for char in text)


_static_path = str(ROOT / 'assets' / 'pal-static' / 'pal-static.mp4')
# The movie filename passes through both the filtergraph and option parsers.
_static_option = _lavfi_escape(_static_path, "\\': \t\r\n")
_static_graph_path = _lavfi_escape(_static_option, "\\'[],; \t\r\n")
OFFLINE_STATIC_SOURCE = (
    f'av://lavfi:movie=filename={_static_graph_path}:loop=0,setpts=N/(50*TB),setsar=64/45[out0];'
    'anoisesrc=color=white:amplitude=0.15:r=48000[out1]'
)
sys.path.insert(0, str(ROOT))


from PySide6.QtCore import (
    QEvent,
    QLibraryInfo,
    QRect,
    QStandardPaths,
    Qt,
    QThread,
    QTimer,
    Signal,
)
from PySide6.QtGui import QIcon, QMouseEvent
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QSlider,
    QWidget,
    QWidgetAction,
)

from app.discovery_worker import DiscoveryCache, DiscoveryWorker
from app.hud import BANNER_RADIUS, Hud, banner_margin
from app.offline_probe import probe
from app.platform_selection import prefer_xwayland
from app.session_store import SaveWorker
from app.session_store import load as load_sessions
from app.session_store import restore as restore_sessions
from app.session_store import snapshot as snapshot_sessions
from app.video_area import VideoArea
from app.window_shape import RoundedWindowEffect, native_video_region
from app.youtube_session_worker import YouTubeSessionCursor, YouTubeSessionWorker
from channels import ConfigError, ConfigStore, Settings
from mpv_handoff.network_diagnostics import Status, diagnose_connectivity
from mpv_handoff.network_diagnostics import diagnose as diagnose_network
from mpv_handoff.video import VideoWidget
from setup_ui import SetupDialog
from virtual_tv.discovery import youtube_channel_url
from virtual_tv.incremental_session import IncrementalSession
from virtual_tv.session import LocalDirectoryRecovery, Session

if TYPE_CHECKING:
    from app.native_overlay import NativeOverlay


_network_diagnostics_slots = threading.BoundedSemaphore(2)


def start_network_diagnostics(channel_number, source):
    if not _network_diagnostics_slots.acquire(blocking=False):
        playback_log.warning('network diagnostic channel=%s result=busy', channel_number)
        return

    def run():
        try:
            result = diagnose_network(source)
            playback_log.warning('network diagnostic channel=%s internet=%s source_http=%s',
                                 channel_number, result.connectivity.value, result.source.value)
        except Exception:  # noqa: BLE001 - diagnostics must not interrupt playback
            playback_log.warning('network diagnostic channel=%s result=unavailable', channel_number)
        finally:
            _network_diagnostics_slots.release()

    try:
        threading.Thread(target=run, daemon=True, name='network-diagnostic').start()
    except RuntimeError:
        _network_diagnostics_slots.release()
        playback_log.warning('network diagnostic channel=%s result=unavailable', channel_number)


def start_youtube_connectivity_check(results):
    def deliver(status):
        results.put_nowait(status)

    if not _network_diagnostics_slots.acquire(blocking=False):
        deliver(Status.UNKNOWN)
        return

    def run():
        try:
            try:
                status = diagnose_connectivity()
            except Exception:  # noqa: BLE001 - diagnostics must not interrupt playback
                status = Status.UNKNOWN
            deliver(status)
        finally:
            _network_diagnostics_slots.release()

    try:
        threading.Thread(target=run, daemon=True, name='youtube-connectivity').start()
    except RuntimeError:
        _network_diagnostics_slots.release()
        deliver(Status.UNKNOWN)


class AppVideoWidget(VideoWidget):
    def _player_render_options(self, mode):
        if mode not in ('software', 'software_low'):
            update_clip = getattr(self, 'native_clip_updater', None)
            if update_clip is not None:
                update_clip(strict=True)
        if mode in ('auto', 'hardware') and getattr(self, 'overlay_unavailable', False):
            raise RuntimeError('native HUD overlay unavailable')
        try:
            return super()._player_render_options(mode)
        except (OSError, RuntimeError, ValueError):
            playback_log.exception('native video host initialization failed')
            raise


DEFAULT_VIDEO_FACTORY = partial(AppVideoWidget, dynamic_resize=True)


class YouTubeSession(IncrementalSession):
    """Playback schedule and its resumable background discovery state."""

    def __init__(self, first, offset, anchor_time, cursor):
        super().__init__(first, offset, anchor_time, clock=time.monotonic)
        self.cursor: YouTubeSessionCursor = cursor
        self.anchor_time = anchor_time
        self.refill_failed = False

    def arrive(self, now=None):
        position = super().arrive(now)
        if position is None:
            position = self.replay_tail_if_exhausted(self._last_time)
            self.anchor_time = float(self._anchor_time)
        return position


class OfflineProbeWorker(QThread):
    def __init__(self, channel, parent=None):
        super().__init__(parent)
        self.channel = channel
        self.cancel_event = threading.Event()
        self.result = None
        self.availability_generation = 0

    def run(self):
        self.result = probe(self.channel, cancel_event=self.cancel_event)

    def cancel(self):
        self.cancel_event.set()


class Window(QMainWindow):
    shutdown_finished = Signal()

    def __init__(self, store, video_factory: Callable[..., Any] = DEFAULT_VIDEO_FACTORY, *, cache_path=None):
        super().__init__()
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.store = store
        self.config_error = None
        self.display_tracking = False
        self.initializing_display = False
        self.initial_display_pending = False
        self.initial_display_reasserted = False
        self.restoring_display = False
        self.initial_fullscreen = None
        self.updating_window_style = False
        self.fitting_borderless = False
        self.native_clip_pending = False
        self.borderless_drag = None
        self.borderless_custom_resize = None
        self.borderless_custom_move = None
        self.borderless_resize_edges = Qt.Edge(0)
        self.borderless_resize_anchor = None
        self.borderless_normal_geometry = None
        self.fullscreen_was_maximized = False
        try:
            self.settings = store.load()
        except ConfigError as exc:
            self.config_error = str(exc)
            self.settings = Settings()
        self.selected = None
        self.pending = None
        self.loading_channel = None
        self.channel_load_attempt = None
        self.channel_handoff_started = None
        self.channel_load_log = deque(maxlen=CHANNEL_LOAD_LOG_LIMIT)
        self.youtube_connectivity_result = None
        self.channel_load_armed = False
        self.channel_load_trigger = 'startup'
        self.loading_live_race = False
        self.direct_auth_channel = None
        self.direct_auth_retries = 0
        self.direct_auth_retry_at = None
        self.live_channel = None
        self.live_player = None
        self.offline_static = None
        self.offline_retry_at = None
        self.offline_retrying = False
        self.offline_retry_player = None
        self.force_next_discovery = False
        self.setup_open = False
        self.deferred_availability = []
        self.last_live_observation = None
        self.availability_generation = 0
        self.offline_probe_worker = None
        self.offline_probe_attempts = {}
        self.unsupported = False
        self.navigation_target = None
        self.navigation_deadline = None
        self.numeric_digits = ''
        self.numeric_deadline = None
        self.closing = False
        self.shutdown_complete = False
        self.restart_requested = False
        self.video_resetting = False
        self.style_reset_selection = None
        self.video_factory = video_factory
        if cache_path is None:
            cache_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
            if not cache_dir:
                raise RuntimeError('Qt could not locate an application cache directory')
            cache_path = Path(cache_dir) / 'discovery' / 'metadata.json'
        self.discovery_cache = DiscoveryCache.shared(cache_path)
        self.discovery_generation = 0
        self.discovery_workers = set()
        self.discovering = False
        self.discovery_preview = False
        self.preview_anchor = None
        self.session_path = Path(cache_path).parent / 'sessions.json'
        self.session_save_worker = None
        self.sessions = (restore_sessions(load_sessions(self.session_path),
                         (c for c in self.settings.channels if c.active and c.source.strip() and self.discovery_kind(c) in ('directory', 'youtube')),
                         time.monotonic(), time.time(), YouTubeSession) if not self.config_error else {})
        self.virtual_channel = None
        self.directory_recovery = None
        self.virtual_failures = 0
        self.virtual_waiting = False
        self.virtual_success_player = None
        self.timeline = None
        self.timeline_position = None
        self.live_virtual = None
        self.video_shutdown_done = False
        self.setWindowTitle('ZapTux')
        self.setWindowIcon(QIcon(str(ROOT / 'packaging' / 'zaptux.svg')))
        self.resize(960, 540)
        self.video = video_factory(self)
        self.video.set_volume(self.settings.volume)
        self.video.set_render_resolution(self.settings.render_resolution)
        self.video.shutdown_finished.connect(self.on_shutdown_finished)


        self.status = QLabel('')
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status.setWordWrap(True)
        self.status.setStyleSheet('background: #090c12; color: white;')
        self.video_area = VideoArea(aspect=self.settings.aspect_ratio)
        self.rounded_window_effect = RoundedWindowEffect(self.video_area)
        self.video_area.setGraphicsEffect(self.rounded_window_effect)
        self.stack = self.video_area.stack
        self.stack.addWidget(self.video)
        self.stack.addWidget(self.status)
        self.setCentralWidget(self.video_area)
        self.video.native_clip_updater = self.update_native_clip
        self.video._app_native_clip_used = False
        self.native_overlay: NativeOverlay | None = None
        self.overlay_unavailable = False
        self.ensure_native_overlay()
        self.configure_render_mode()
        overlay_parent = self.native_overlay or self.video_area.surface
        self.hud = Hud(overlay_parent)
        if self.native_overlay is not None:
            self.native_overlay.attach_hud(self.hud)
        self.hud.set_pinned(self.settings.banner_mode == 'always')
        self.diagnostics_label = QLabel(overlay_parent)
        self.diagnostics_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.diagnostics_label.setStyleSheet('background: rgba(0, 0, 0, 190); color: white; padding: 6px;')
        self.diagnostics_label.move(12, 12)
        self.diagnostics_label.hide()
        self.diagnostics_timer = QTimer(self)
        self.diagnostics_timer.setInterval(1000)
        self.diagnostics_timer.timeout.connect(self.update_diagnostics)
        self.toggle_diagnostics(self.settings.playback_diagnostics)
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self.settings.always_on_top)
        self.apply_window_style(False)
        self.hud.channel_down.connect(lambda: self.navigate(-1))
        self.hud.channel_up.connect(lambda: self.navigate(1))
        self.hud.menu_requested.connect(self.open_menu)
        self.menu = QMenu(self)
        volume_row = QWidget(self.menu)
        volume_layout = QHBoxLayout(volume_row)
        volume_layout.setContentsMargins(12, 4, 12, 4)
        volume_layout.addWidget(QLabel('Volume', volume_row))
        self.volume_slider = QSlider(Qt.Orientation.Horizontal, volume_row)
        self.volume_slider.setAccessibleName('Application volume')
        self.volume_slider.setRange(0, 100)
        self.volume_slider.setValue(self.settings.volume)
        self.volume_slider.setMinimumWidth(140)
        volume_layout.addWidget(self.volume_slider)
        self.volume_label = QLabel(f'{self.settings.volume}%', volume_row)
        self.volume_label.setMinimumWidth(self.volume_label.fontMetrics().horizontalAdvance('100%'))
        volume_layout.addWidget(self.volume_label)
        volume_action = QWidgetAction(self.menu)
        volume_action.setDefaultWidget(volume_row)
        self.menu.addAction(volume_action)
        self.volume_slider.valueChanged.connect(self.set_volume)
        self.menu.addAction('Settings\tF12', self.open_setup)

        self.mode_action = self.menu.addAction('', self.toggle_fullscreen)
        self.menu.addAction('Exit\tEsc', self.close)
        self.menu.aboutToHide.connect(lambda: self.hud.set_menu_open(False))
        self.refresh_key_widgets = (self.menu, volume_row, self.volume_slider)
        for widget in self.refresh_key_widgets:
            widget.installEventFilter(self)
        for surface in (self, self.video_area, self.video_area.surface, self.status, self.video):
            self.track_mouse(surface)
        self.timer = QTimer(self)
        self.timer.setInterval(30)
        self.timer.timeout.connect(self.tick)
        self.timer.start()
        self.offline_check_timer = QTimer(self)
        self.offline_check_timer.setInterval(60000)
        self.offline_check_timer.timeout.connect(self.check_offline_channels)
        self.offline_check_timer.start()
        QTimer.singleShot(10000, self, self.check_offline_channels)
        if self.config_error:
            self.show_status('Configuration error: ' + self.config_error)
        elif self.settings.channels:
            number = (self.settings.startup_channel_number if self.settings.startup_channel == 'channel'
                      else self.settings.last_channel)
            self.select(number)
        else:
            self.show_status('No channels. Press F12 for setup.')
            QTimer.singleShot(0, self.open_setup)

    def track_mouse(self, surface):
        surface.setMouseTracking(True)
        surface.installEventFilter(self)

    def borderless_edges(self, point):
        # Extend the corner hit area past the rounded mask, into the banner margin.
        extent = min(BANNER_RADIUS + banner_margin(self.width(), self.height()),
                     self.width() // 2, self.height() // 2)
        x, y = point.x(), point.y()
        horizontal = (Qt.Edge.LeftEdge if 0 <= x < extent else
                      Qt.Edge.RightEdge if self.width() - extent <= x < self.width() else Qt.Edge(0))
        vertical = (Qt.Edge.TopEdge if 0 <= y < extent else
                    Qt.Edge.BottomEdge if self.height() - extent <= y < self.height() else Qt.Edge(0))
        return horizontal | vertical if horizontal and vertical else Qt.Edge(0)

    def eventFilter(self, watched, event):
        if (event.type() == QEvent.Type.KeyPress and watched in getattr(self, 'refresh_key_widgets', ())
                and event.key() == Qt.Key.Key_F5):
            self.handle_refresh_key(event)
            return True
        if (watched in (self, self.video_area, self.video_area.surface, self.video) and
                event.type() in (QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.WindowStateChange,
                                 QEvent.Type.ScreenChangeInternal,
                                 getattr(QEvent.Type, 'DevicePixelRatioChange', QEvent.Type.ScreenChangeInternal))):
            self.schedule_native_clip()
        if event.type() == QEvent.Type.WindowStateChange and watched is self:
            self.borderless_drag = None
            self.borderless_custom_resize = None
            self.borderless_custom_move = None
            self.borderless_resize_edges = Qt.Edge(0)
            for surface in (self, self.video_area, self.video_area.surface, self.status, self.video,
                            self.native_overlay):
                if surface is not None:
                    surface.unsetCursor()
        mouse_surface = watched in (self, self.video_area, self.video_area.surface, self.status, self.video,
                                    self.native_overlay)
        if event.type() == QEvent.Type.Leave and mouse_surface and isinstance(watched, QWidget):
            watched.unsetCursor()
        if mouse_surface and isinstance(watched, QWidget) and isinstance(event, QMouseEvent):
            kind = event.type()
            global_pos = event.globalPosition().toPoint()
            point = self.hud.mapFromGlobal(global_pos)
            over_hud = self.hud.isVisible() and self.hud.rect().contains(point)
            if kind == QEvent.Type.MouseMove:
                if self.borderless_custom_move is not None:
                    if (event.buttons() & Qt.MouseButton.LeftButton and not self.closing
                            and not self.isFullScreen() and not self.isMaximized()):
                        origin, position = self.borderless_custom_move
                        self.move(position + global_pos - origin)
                        return True
                    self.borderless_custom_move = None
                if self.borderless_custom_resize is not None:
                    if (event.buttons() & Qt.MouseButton.LeftButton and not self.closing
                            and not self.isFullScreen() and not self.isMaximized()):
                        self.resize_custom_corner(global_pos)
                        return True
                    self.borderless_custom_resize = None
                    self.borderless_resize_edges = Qt.Edge(0)
                if not event.buttons() & Qt.MouseButton.LeftButton:
                    self.borderless_resize_edges = Qt.Edge(0)
                self.hud.notify_mouse_move(global_pos)
                for surface in (self, self.video_area, self.video_area.surface, self.status, self.video,
                                self.native_overlay):
                    if surface is not None and surface is not watched:
                        surface.unsetCursor()
                over_hud = self.hud.isVisible() and self.hud.rect().contains(point)
                edges = (self.borderless_edges(self.mapFromGlobal(global_pos))
                         if not over_hud and not self.closing and not self.isFullScreen()
                         and not self.isMaximized() and getattr(self.settings, 'borderless_windowed', False)
                         else Qt.Edge(0))
                horizontal = Qt.Edge.LeftEdge | Qt.Edge.RightEdge
                vertical = Qt.Edge.TopEdge | Qt.Edge.BottomEdge
                if edges & horizontal and edges & vertical:
                    shape = (Qt.CursorShape.SizeFDiagCursor
                             if edges in (Qt.Edge.LeftEdge | Qt.Edge.TopEdge,
                                          Qt.Edge.RightEdge | Qt.Edge.BottomEdge)
                             else Qt.CursorShape.SizeBDiagCursor)
                    watched.setCursor(shape)
                else:
                    watched.unsetCursor()
                if self.borderless_drag is not None:
                    origin, edges = self.borderless_drag
                    if (not event.buttons() & Qt.MouseButton.LeftButton or self.closing
                            or self.isFullScreen() or self.isMaximized()):
                        self.borderless_drag = None
                    elif (global_pos - origin).manhattanLength() >= QApplication.startDragDistance():
                        self.borderless_drag = None
                        if (not edges and getattr(self.settings, 'borderless_windowed', False)
                                and QApplication.platformName() == 'xcb'):
                            self.borderless_custom_move = (origin, self.pos())
                            self.move(self.pos() + global_pos - origin)
                            return True
                        if edges and QApplication.platformName() == 'xcb':
                            self.borderless_custom_resize = (origin, self.geometry(), edges)
                            self.resize_custom_corner(global_pos)
                            return True
                        handle = self.windowHandle()
                        if handle is not None:
                            self.borderless_resize_edges = edges
                            geometry = self.geometry()
                            self.borderless_resize_anchor = (
                                geometry.x() + geometry.width() if edges & Qt.Edge.LeftEdge else geometry.x(),
                                geometry.y() + geometry.height() if edges & Qt.Edge.TopEdge else geometry.y(),
                            ) if edges else None
                            try:
                                started = handle.startSystemResize(edges) if edges else handle.startSystemMove()
                            except Exception:
                                self.borderless_resize_edges = Qt.Edge(0)
                                raise
                            if started:
                                return True
                            self.borderless_resize_edges = Qt.Edge(0)
            elif kind == QEvent.Type.MouseButtonRelease and event.button() == Qt.MouseButton.LeftButton:
                self.borderless_custom_move = None
                self.borderless_custom_resize = None
                self.borderless_drag = None
                self.borderless_resize_edges = Qt.Edge(0)
            elif kind == QEvent.Type.MouseButtonDblClick and event.button() == Qt.MouseButton.LeftButton:
                self.borderless_custom_move = None
                self.borderless_custom_resize = None
                self.borderless_drag = None
                if not self.closing and not over_hud:
                    watched.unsetCursor()
                    self.toggle_fullscreen()
                    return True
            elif kind == QEvent.Type.MouseButtonPress:
                self.borderless_custom_move = None
                self.borderless_custom_resize = None
                self.borderless_drag = None
                self.borderless_resize_edges = Qt.Edge(0)
                if (event.button() == Qt.MouseButton.LeftButton and not self.closing and not over_hud
                        and not self.isFullScreen() and not self.isMaximized()):
                    edges = (self.borderless_edges(self.mapFromGlobal(global_pos))
                             if getattr(self.settings, 'borderless_windowed', False) else Qt.Edge(0))
                    self.borderless_drag = (global_pos, edges)
        return super().eventFilter(watched, event)

    def show_status(self, text):
        self.status.setText(text)
        self.stack.setCurrentWidget(self.status)
        self.status.show()
        self.hud.raise_()

    def sync_live_channel(self):
        if self.offline_static is not None:
            return
        if self.video.current is not self.live_player:
            self.live_player = self.video.current
            self.live_channel = self.loading_channel if self.live_player is not None else None
            if (self.live_player is not None and self.live_channel == self.virtual_channel
                    and self.timeline is not None):
                self.live_virtual = (self.live_channel, self.timeline, self.timeline_position, self.live_player,
                                     self.timeline.generation)
            else:
                self.live_virtual = None

    def observe_channel(self, channel, live, observed_day=None, *, quiet=False, allow_deactivation=True):
        if channel is None or self.closing:
            return
        self.availability_generation += 1
        if observed_day is None:
            observed_day = date.today().isoformat()
        if self.setup_open:
            self.deferred_availability.append((channel, live, observed_day))
            return
        current = next((c for c in self.settings.channels if c.number == channel.number
                        and c.type == channel.type and c.source == channel.source
                        and c.shuffle_seed == channel.shuffle_seed), None)
        if current is None:
            return
        if live:
            if not current.offline_count:
                return
            updated = replace(current, offline_count=0)
        else:
            if current.offline_last_date is not None and observed_day <= current.offline_last_date:
                return
            updated = replace(current, offline_count=current.offline_count + 1, offline_last_date=observed_day)
        threshold = self.settings.auto_remove_after
        deactivate = (allow_deactivation and not live and current.active and threshold > 0
                      and updated.offline_count >= threshold)
        if deactivate:
            updated = replace(updated, active=False)
        channels = tuple(updated if c.number == current.number else c for c in self.settings.channels)
        settings = replace(self.settings, channels=channels)
        if deactivate and settings.last_channel == current.number:
            remaining = [c.number for c in channels if c.active and c.source.strip()]
            next_number = next((n for n in remaining if n > current.number), remaining[0] if remaining else None)
            settings = replace(settings, last_channel=next_number)
        if not self.persist(settings, quiet=quiet):
            return
        if deactivate:
            self.sessions.pop(current, None)
            if self.selected == current.number:
                QTimer.singleShot(0, self, lambda: self.select_after_auto_deactivation(updated))

    def select_after_auto_deactivation(self, channel):
        if (self.closing or self.selected != channel.number
                or not any(c == channel for c in self.settings.channels)):
            return
        remaining = [c.number for c in self.settings.channels if c.active and c.source.strip()]
        next_number = next((n for n in remaining if n > channel.number), remaining[0] if remaining else None)
        self.select(next_number)

    def observe_live_player(self, channel):
        if channel is None or self.video.current is None or channel != self.live_channel:
            return
        key = (channel.number, self.video.current)
        if key != self.last_live_observation:
            self.last_live_observation = key
            self.observe_channel(channel, True)

    def show_offline(self, channel, *, reason='unspecified', observe=True):
        if (not self.closing and self.offline_static is None and channel is not None
                and channel.number == self.selected and self.discovery_kind(channel) == 'youtube'
                and (reason in ('youtube_discovery_failed', 'youtube_refill_failed')
                     or (reason in ('player_error', 'player_timeout', 'player_idle')
                         and isinstance(self.timeline, YouTubeSession)))):
            results = queue.Queue(maxsize=1)
            self.youtube_connectivity_result = (self.discovery_generation, channel.number, results)
            start_youtube_connectivity_check(results)
        if channel is not None and channel.number == self.selected:
            self.finish_channel_load('failed', channel.number)
        retrying = self.offline_retrying
        if self.offline_static is None:
            playback_log.warning('channel offline channel=%s reason=%s player_state=%s pending=%s discovering=%s',
                                 channel.number if channel else 'none', reason, self.video.status[0],
                                 self.pending is not None, self.discovering)
            if observe:
                self.observe_channel(channel, False)
            preserve_static = (retrying and self.offline_retry_player is not None
                               and self.video.current is self.offline_retry_player)
            if not preserve_static:
                self.video.stop()
            self.live_player = self.live_channel = self.loading_channel = None
            self.live_virtual = None
            if preserve_static:
                self.status.hide()
                self.stack.setCurrentWidget(self.video)
            else:
                self.show_status('')
            if channel is not None and not self.closing:
                self.offline_static = 'active' if preserve_static else 'waiting'
                if self.discovery_kind(channel) in ('youtube', 'directory'):
                    self.offline_retry_at = time.monotonic() + 15
        self.offline_retrying = False
        self.offline_retry_player = None
        self.hud.update_hud(channel, 'offline', reveal=not retrying)

    def tick_offline_static(self):
        if self.offline_static == 'waiting':
            # Retired players can still produce audio until their workers exit.
            if not getattr(self.video, 'retired', ()):
                self.offline_static = 'loading'
                try:
                    self.video.load_file(OFFLINE_STATIC_SOURCE)
                except (OSError, ValueError, RuntimeError):
                    self.offline_static = 'failed'
        elif self.offline_static in ('loading', 'active'):
            state = self.video.status[0]
            if state == 'loaded':
                self.offline_static = 'active'
                self.status.hide()
                self.stack.setCurrentWidget(self.video)
                self.hud.raise_()
            elif state in ('error', 'timeout') and not (self.offline_static == 'active' and self.video.current is not None):
                self.video.stop()
                self.offline_static = 'failed'
                self.show_status('')

    def update_hud(self, channel, state):
        self.hud.update_hud(channel, state)

    def persist(self, settings, *, quiet=False):
        if self.config_error:
            return False
        try:
            self.store.save(settings)
        except (ConfigError, ValueError) as exc:
            if not quiet:
                QMessageBox.warning(self, 'Configuration error', str(exc))
            return False
        self.settings = settings
        return True

    def check_offline_channels(self):
        interval = self.settings.offline_check_interval_days
        if (self.closing or self.config_error or self.setup_open or not interval
                or self.offline_probe_worker is not None):
            return
        today = date.today()
        for channel in self.settings.channels:
            if (not channel.active or not channel.source.strip() or not channel.offline_count or not channel.offline_last_date
                    or channel.number == self.selected):
                continue
            if (today - date.fromisoformat(channel.offline_last_date)).days < interval:
                continue
            key = (channel.number, channel.type, channel.source, channel.shuffle_seed)
            if self.offline_probe_attempts.get(key) == today:
                continue
            self.offline_probe_attempts[key] = today
            worker = OfflineProbeWorker(channel, self)
            worker.availability_generation = self.availability_generation
            self.offline_probe_worker = worker
            worker.finished.connect(self.offline_probe_finished)
            worker.start()
            break

    def offline_probe_finished(self):
        worker = self.offline_probe_worker
        if worker is None:
            return
        self.offline_probe_worker = None
        channel = worker.channel
        current = next((c for c in self.settings.channels if c.number == channel.number
                        and c.type == channel.type and c.source == channel.source
                        and c.shuffle_seed == channel.shuffle_seed), None)
        if (not self.closing and not self.setup_open and self.settings.offline_check_interval_days
                and worker.availability_generation == self.availability_generation
                and current is not None and current.active and current.offline_count > 0
                and current.offline_count == channel.offline_count
                and current.offline_last_date == channel.offline_last_date
                and current.offline_last_date is not None
                and (date.today() - date.fromisoformat(current.offline_last_date)).days
                    >= self.settings.offline_check_interval_days
                and self.selected != channel.number and worker.result is not None):
            self.observe_channel(current, worker.result, quiet=True)
        worker.deleteLater()
        self.finish_close_if_ready()

    def cancel_discovery(self):
        self.discovery_generation += 1
        self.discovering = False
        self.discovery_preview = False
        self.preview_anchor = None
        for worker in self.discovery_workers:
            worker.cancel()

    @staticmethod
    def discovery_kind(channel):
        if channel.type == 'directory':
            return 'directory'
        if channel.type not in ('url', 'playlist'):
            return None
        if youtube_channel_url(channel.source) is not None:
            return 'youtube'
        try:
            parts = urlsplit(channel.source)
            if (parts.scheme.lower() in ('http', 'https') and
                    (parts.hostname or '').lower() in ('youtube.com', 'www.youtube.com',
                    'm.youtube.com', 'music.youtube.com', 'youtu.be', 'www.youtu.be') and
                    'list' in parse_qs(parts.query, keep_blank_values=True)):
                return 'youtube'
        except ValueError:
            pass
        return None

    @staticmethod
    def is_direct_youtube_live(channel):
        if channel.type != 'url':
            return False
        try:
            parts = urlsplit(channel.source)
            path = parts.path.rstrip('/')
            return (parts.scheme.lower() in ('http', 'https')
                    and (parts.hostname or '').lower() in
                    ('youtube.com', 'www.youtube.com', 'm.youtube.com', 'music.youtube.com')
                    and (path.endswith('/live') or (path.startswith('/live/') and path.count('/') == 2)))
        except ValueError:
            return False

    def youtube_quality_options(self, channel):
        if not self.settings.youtube_max_height or channel.type not in ('url', 'playlist'):
            return {}
        try:
            parts = urlsplit(channel.source)
            if (parts.scheme.lower() in ('http', 'https') and
                    (parts.hostname or '').lower() in ('youtube.com', 'www.youtube.com',
                    'm.youtube.com', 'music.youtube.com', 'youtu.be', 'www.youtu.be')):
                return {'youtube_max_height': self.settings.youtube_max_height}
        except ValueError:
            pass
        return {}

    def clear_direct_auth_retry(self, *, cancelled=False):
        if cancelled and self.direct_auth_channel is not None:
            playback_log.info('direct URL auth retry cancelled channel=%d retries=%d',
                              self.direct_auth_channel.number, self.direct_auth_retries)
        self.direct_auth_channel = None
        self.direct_auth_retries = 0
        self.direct_auth_retry_at = None

    def begin_channel_load(self, channel):
        if self.channel_load_armed and self.channel_load_attempt is None:
            self.channel_load_armed = False
            trigger = self.channel_load_trigger
            trigger = trigger if trigger in ('startup', 'selection', 'reload', 'retry', 'setup') else 'other'
            self.channel_load_attempt = (channel.number, trigger, time.monotonic(), self.video.current)
            self.channel_load_log.append(f'channel load start channel={channel.number:d} trigger={trigger}')

    def channel_load_stage(self, stage, outcome, elapsed):
        if self.channel_load_attempt is None:
            return
        if stage not in ('channel_resolution', 'playlist_resolution', 'first_page', 'video_metadata',
                         'startup', 'playback_handoff'):
            return
        if outcome not in ('success', 'unavailable', 'timeout', 'extractor_failure', 'invalid_metadata',
                           'cancelled', 'other'):
            outcome = 'other'
        self.channel_load_log.append(f'channel load stage channel={self.channel_load_attempt[0]:d} '
                                     f'stage={stage} outcome={outcome} elapsed_seconds={max(0.0, elapsed):.3f}')

    def drain_youtube_diagnostics(self, worker):
        take = cast(Callable[[], tuple[tuple[str, str, float], ...]] | None,
                    getattr(worker, 'take_diagnostics', None))
        if not callable(take):
            return
        events = take()
        if worker.generation == self.discovery_generation and self.channel_load_attempt is not None:
            for stage, outcome, elapsed in events:
                self.channel_load_stage(stage, outcome, elapsed)

    def finish_channel_load(self, status, number=None):
        attempt = self.channel_load_attempt
        if attempt is None or (number is not None and number != attempt[0]):
            return
        self.channel_load_attempt = None
        self.channel_handoff_started = None
        channel_number, trigger, started, _old_player = attempt
        elapsed = max(0.0, time.monotonic() - started)
        safe_status = status if status in ('success', 'failed', 'cancelled') else 'other'
        self.channel_load_log.append(f'channel load result channel={channel_number:d} trigger={trigger} '
                                     f'status={safe_status} elapsed_seconds={elapsed:.3f}')
        playback_log.info('channel load result channel=%d trigger=%s status=%s elapsed_seconds=%.3f',
                          channel_number, trigger, status, elapsed)

    def finish_channel_load_handoff(self, channel):
        attempt = self.channel_load_attempt
        if (attempt is not None and channel is not None and channel.number == attempt[0]
                and channel == self.loading_channel and self.video.current is not None
                and self.video.current is not attempt[3] and self.video.status[0] == 'loaded'):
            if self.channel_handoff_started is not None:
                self.channel_load_stage('playback_handoff', 'success', time.monotonic() - self.channel_handoff_started)
            self.finish_channel_load('success', channel.number)

    def full_reload_current_channel(self):
        channel = next((c for c in self.settings.channels
                        if c.number == self.selected and c.active and c.source.strip()), None)
        if self.closing or channel is None:
            return
        self.select(channel.number, full_reload=True)

    def select(self, number, *, fresh=False, full_reload=False, _trigger=None):
        channels = tuple(c for c in self.settings.channels if c.active and c.source.strip())
        channel = next((c for c in channels if c.number == number), channels[0] if channels else None)

        if full_reload and channel is not None:
            self.sessions.pop(channel, None)
            self.live_virtual = None
            self.pending = None
            self.video.stop()
            self.live_player = self.live_channel = self.loading_channel = None
            self.cancel_discovery()
        self.finish_channel_load('cancelled')
        self.channel_load_armed = True
        self.channel_load_trigger = (_trigger or ('reload' if full_reload else 'retry' if fresh
                                                 else 'startup' if self.selected is None else 'selection'))
        # A retiring native widget cannot accept loads; retain only the latest selection.
        if self.video_resetting and self.style_reset_selection is not None:
            channels = tuple(c for c in self.settings.channels if c.active and c.source.strip())
            channel = next((c for c in channels if c.number == number), channels[0] if channels else None)
            self.selected = channel.number if channel is not None else None
            self.style_reset_selection = (self.selected, fresh or full_reload)
            self.navigation_target = self.navigation_deadline = None
            self.clear_numeric_input()
            if channel is not None:
                self.persist(replace(self.settings, last_channel=channel.number))
                self.update_hud(channel, 'loading')
            return
        self.clear_numeric_input()
        self.clear_direct_auth_retry(cancelled=True)
        self.offline_retrying = fresh
        self.offline_retry_player = self.video.current if fresh and self.offline_static == 'active' else None
        self.offline_retry_at = None
        self.force_next_discovery = fresh or full_reload
        self.directory_recovery = None
        self.virtual_failures = 0
        self.virtual_waiting = False
        self.virtual_success_player = None
        self.sync_live_channel()
        if self.offline_static is not None:
            self.video.cancel_pending()
            self.offline_static = None
            self.live_player = self.video.current
            self.live_channel = self.loading_channel = None
        if self.timeline is not None:
            self.timeline.depart(time.monotonic())
        self.cancel_discovery()
        self.timeline = self.virtual_channel = self.timeline_position = None
        self.navigation_target = None
        self.navigation_deadline = None
        self.unsupported = False
        channels = tuple(c for c in self.settings.channels if c.active and c.source.strip())
        self.sessions = {channel: session for channel, session in self.sessions.items() if channel in channels}
        if not channels:
            self.selected = None
            self.pending = None
            self.live_player = self.live_channel = self.loading_channel = None
            self.live_virtual = None
            if not self.video_resetting:
                self.video_resetting = True
                self.video.shutdown()
            self.update_hud(None, 'offline')
            message = ('No active channels with a source. Press F12 for setup.' if self.settings.channels
                       else 'No channels. Press F12 for setup.')
            self.show_status(message)
            return
        channel = next((c for c in channels if c.number == number), channels[0])
        self.selected = channel.number
        self.persist(replace(self.settings, last_channel=channel.number))
        session = self.sessions.get(channel)
        if isinstance(session, YouTubeSession) and session.expired(time.monotonic()):
            del self.sessions[channel]
            session = None
        if session is not None:
            self.timeline = session
            self.virtual_channel = channel
            session.arrive(time.monotonic())
            if (self.video.current is not None and channel == self.live_channel
                    and self.live_virtual is not None and self.live_virtual[1] is session
                    and self.live_virtual[3] is self.video.current
                    and self.live_virtual[4] == session.generation):
                self.timeline_position = self.live_virtual[2]
            else:
                self.timeline_position = None
            self.pending = None
            self.video.cancel_pending()
            self.loading_channel = None
            self.advance_timeline()
            if self.timeline_position is None:
                self.begin_channel_load(channel)
            else:
                self.channel_load_armed = False
            if isinstance(session, YouTubeSession):
                session.refill_failed = False
                self.refill_youtube()
            return

        if (not full_reload and self.video.current is not None and channel == self.live_channel
                and self.video.status[0] not in ('error', 'timeout')
                and self.discovery_kind(channel) is None):
            self.pending = None
            self.video.cancel_pending()
            self.loading_channel = None
            self.status.hide()
            self.stack.setCurrentWidget(self.video)
            self.hud.raise_()
            self.update_hud(channel, 'live')
            self.channel_load_armed = False
            return
        self.pending = channel
        if not self.offline_retrying:
            self.update_hud(channel, 'loading')
        if self.video.current is None:
            self.show_status('')
        self.start_pending()

    def start_pending(self):
        if self.pending is None or self.closing or self.video_resetting:
            return
        channel = self.pending
        self.begin_channel_load(channel)
        self.loading_live_race = False
        kind = self.discovery_kind(channel)
        playback_log.info('channel load channel=%d path=%s', channel.number,
                          kind or ('direct_url' if channel.type == 'url' else 'direct_file'))
        if kind:
            self.pending = None
            self.video.cancel_pending()
            self.loading_channel = None
            self.discovering = True
            if kind == 'youtube':
                self.start_youtube_worker(channel)
                return
            if self.force_next_discovery:
                worker = DiscoveryWorker(self.discovery_generation, channel, kind, self.discovery_cache, self,
                                         force_refresh=True)
                self.force_next_discovery = False
            else:
                worker = DiscoveryWorker(self.discovery_generation, channel, kind, self.discovery_cache, self)
            self.discovery_workers.add(worker)
            worker.result.connect(self.on_discovery_result)
            worker.refreshed.connect(self.on_discovery_refresh)
            worker.progress.connect(self.on_discovery_progress)
            worker.preview.connect(self.on_discovery_preview)
            worker.finished.connect(self.on_discovery_finished)
            worker.start()
        elif channel.type not in ('url', 'file'):
            self.pending = None
            self.unsupported = True
            self.show_offline(channel, reason='unsupported_source')
        else:
            self.pending = None
            self.loading_channel = channel
            if self.channel_load_attempt is not None:
                self.channel_handoff_started = time.monotonic()
            if self.video.current is None:
                self.show_status('')
            load_live_race = getattr(self.video, 'load_live_race', None)
            if channel.type == 'url' and self.is_direct_youtube_live(channel) and callable(load_live_race):
                self.loading_live_race = True
                load_live_race(channel.source, timeout=60, **self.youtube_quality_options(channel))
            elif channel.type == 'url':
                self.video.load_file(channel.source, timeout=60, preserve_current_on_failure=True,
                                     **self.youtube_quality_options(channel))
            else:
                self.video.load_file(channel.source)

    def start_youtube_worker(self, channel, session=None):
        worker = YouTubeSessionWorker(self.discovery_generation, channel,
                                      cursor=session.cursor if session else None,
                                      anchor_time=session.anchor_time if session else None, parent=self)
        self.discovery_workers.add(worker)
        worker.session_started.connect(self.on_youtube_started)
        worker.batch.connect(self.on_youtube_batch)
        worker.failed.connect(self.on_youtube_failed)
        worker.finished.connect(self.on_discovery_finished)
        worker.start()

    def on_youtube_started(self, generation, start, anchor_time, cursor):
        worker = self.sender()
        if isinstance(worker, YouTubeSessionWorker):
            self.drain_youtube_diagnostics(worker)
        if self.closing or generation != self.discovery_generation or not self.discovering:
            return
        channel = next((c for c in self.settings.channels if c.number == self.selected and c.active), None)
        if channel is None:
            return
        session = YouTubeSession(start.media, start.offset, anchor_time, cursor)
        self.sessions[channel] = self.timeline = session
        self.virtual_channel = channel
        self.timeline_position = None
        self.discovering = False
        self.advance_timeline()

    def on_youtube_batch(self, generation, media, cursor):
        if self.closing or generation != self.discovery_generation or not isinstance(self.timeline, YouTubeSession):
            return
        self.timeline.append(media)
        self.timeline.cursor = cursor
        self.advance_timeline()

    def on_youtube_failed(self, generation, message):
        worker = self.sender()
        if isinstance(worker, YouTubeSessionWorker):
            self.drain_youtube_diagnostics(worker)
        if self.closing or generation != self.discovery_generation:
            return
        if isinstance(self.timeline, YouTubeSession):
            self.timeline.refill_failed = True
        else:
            self.discovering = False
            self.unsupported = True
            channel = next((c for c in self.settings.channels if c.number == self.selected), None)
            retrying = self.offline_retrying
            self.show_offline(channel, reason='youtube_discovery_failed')
            if not retrying:
                self.show_status('Unable to start the YouTube session. Switch away and back to retry.')

    def refill_youtube(self):
        session = self.timeline
        if (not isinstance(session, YouTubeSession) or session.refill_failed
                or any(isinstance(worker, YouTubeSessionWorker) and
                       worker.generation == self.discovery_generation for worker in self.discovery_workers)):
            return
        if session.coverage_seconds(time.monotonic()) < 10740:
            self.start_youtube_worker(self.virtual_channel, session)

    def on_discovery_progress(self, generation, completed, total):
        if self.closing or generation != self.discovery_generation or not self.discovering:
            return
        channel = next((c for c in self.settings.channels if c.number == self.selected and c.active), None)
        if channel is not None:
            state = 'preparing' if self.discovery_preview else 'loading'
            self.hud.update_hud(channel, state, (completed, total))

    def on_discovery_preview(self, generation, media, offset, anchor_time):
        if self.closing or generation != self.discovery_generation or not self.discovering or self.discovery_preview:
            return
        channel = next((c for c in self.settings.channels if c.number == self.selected and c.active), None)
        if channel is None or self.discovery_kind(channel) != 'youtube':
            return
        if not 0 <= offset < media.duration:
            return
        elapsed = max(0.0, time.monotonic() - anchor_time)
        self.preview_anchor = (media, offset, anchor_time)
        offset += elapsed
        # The probe does not know the next item if its selected video has ended.
        if offset >= media.duration:
            return
        self.discovery_preview = True
        self.loading_channel = channel
        self.video.load_file(media.source, timeout=60, start_offset=offset,
                             preserve_current_on_failure=True, **self.youtube_quality_options(channel))
        self.hud.update_hud(channel, 'preparing', self.hud._progress)

    def on_discovery_result(self, generation, media, error):
        if self.closing or generation != self.discovery_generation or not self.discovering:
            return
        self.discovering = False
        channel = next((c for c in self.settings.channels if c.number == self.selected and c.active), None)
        if error or not media or channel is None:
            self.unsupported = True
            self.show_offline(channel, reason='discovery_empty_or_failed')
            return
        try:
            self.timeline = Session(media, shuffle=channel.shuffle, clock=time.monotonic)
        except (ValueError, TypeError):
            self.unsupported = True
            self.show_offline(channel, reason='invalid_session')
            return
        self.virtual_channel = channel
        self.sessions[channel] = self.timeline
        anchor = self.preview_anchor
        self.timeline_position = None
        if anchor is not None:
            preview, offset, anchor_time = anchor
            matches = [i for i, item in enumerate(self.timeline.media)
                       if item.playlist_index is not None and item.playlist_index == preview.playlist_index
                       and item.source == preview.source and item.duration == preview.duration]
            if len(matches) == 1:
                self.timeline.arrive(anchor_time, anchor=(matches[0], offset))
                position = self.timeline.position(time.monotonic())
                if (self.discovery_preview and self.video.status[0] in ('loading', 'loaded')
                        and position.index == matches[0] and position.cycle == 0):
                    self.timeline_position = (position.cycle, position.index)
            else:
                self.timeline.arrive(time.monotonic())
        else:
            self.timeline.arrive(time.monotonic())
        self.advance_timeline()

    def on_discovery_refresh(self, generation, media):
        if self.closing or generation != self.discovery_generation:
            return
        channel = next((c for c in self.settings.channels if c.number == self.selected and c.active), None)
        if channel is None:
            return
        if (self.virtual_channel == channel and channel.type == 'directory'
                and self.timeline is not None and self.directory_recovery is not None):
            position = self.directory_recovery.refresh(media, time.monotonic())
            if position is not None:
                self.advance_timeline()
            return
        if not media:
            if self.timeline is not None:
                self.timeline.depart(time.monotonic())
            self.sessions.pop(channel, None)
            self.timeline = self.virtual_channel = self.timeline_position = None
            self.unsupported = True
            self.show_offline(channel, reason='discovery_refresh_empty')
            return
        try:
            timeline = Session(media, shuffle=channel.shuffle, clock=time.monotonic)
        except (ValueError, TypeError):
            return
        if (self.virtual_channel == channel and isinstance(self.timeline, Session)
                and [(m.source, m.duration, m.playlist_index) for m in self.timeline.media]
                == [(m.source, m.duration, m.playlist_index) for m in timeline.media]):
            return
        self.unsupported = False
        if self.timeline is not None:
            self.timeline.depart(time.monotonic())
        self.timeline = timeline
        self.sessions[channel] = timeline
        timeline.arrive(time.monotonic())
        self.virtual_channel = channel
        self.timeline_position = None
        self.advance_timeline()

    def on_discovery_finished(self):
        worker = self.sender()
        if isinstance(worker, YouTubeSessionWorker):
            self.drain_youtube_diagnostics(worker)
        self.discovery_workers.discard(worker)
        worker.deleteLater()
        self.finish_close_if_ready()

    def advance_timeline(self):
        if self.timeline is None or self.virtual_channel is None:
            return
        if (self.virtual_channel.type == 'directory' and
                (self.directory_recovery is None or self.directory_recovery.session is not self.timeline)):
            self.directory_recovery = LocalDirectoryRecovery(self.timeline)
        position = self.timeline.position(time.monotonic())
        if position is None:
            self.timeline_position = None
            return
        key = (position.cycle, position.index)
        if key == self.timeline_position:
            return
        self.timeline_position = key
        self.virtual_waiting = False
        self.loading_channel = self.virtual_channel
        self.begin_channel_load(self.virtual_channel)
        if self.channel_load_attempt is not None:
            self.channel_handoff_started = time.monotonic()
        self.video.load_file(position.media.source,
                             timeout=60 if self.discovery_kind(self.virtual_channel) == 'youtube' else 10,
                             start_offset=float(position.offset), preserve_current_on_failure=True,
                                                          **self.youtube_quality_options(self.virtual_channel))
        if not self.offline_retrying:
            same_channel = self.hud.displays_channel(self.virtual_channel)
            self.hud.update_hud(self.virtual_channel, 'loading', reveal=not same_channel)

    def tick(self):
        pending_check = self.youtube_connectivity_result
        if pending_check is not None:
            generation, number, results = pending_check
            if self.closing or generation != self.discovery_generation or number != self.selected or self.navigation_target is not None:
                self.youtube_connectivity_result = None
            else:
                try:
                    result = results.get_nowait()
                except queue.Empty:
                    pass
                else:
                    self.youtube_connectivity_result = None
                    outcome = 'confirmed' if result == Status.CONFIRMED else 'inconclusive'
                    self.channel_load_log.append(f'network diagnostic channel={number:d} internet={outcome}')
        for worker in tuple(self.discovery_workers):
            if isinstance(worker, YouTubeSessionWorker):
                self.drain_youtube_diagnostics(worker)
        if self.closing or self.video_resetting:
            return
        if self.numeric_deadline is not None and time.monotonic() >= self.numeric_deadline:
            digits = self.numeric_digits
            self.clear_numeric_input()
            if not self.setup_open and digits.isdecimal():
                number = int(digits)
                if any(c.number == number and c.active and c.source.strip() for c in self.settings.channels):
                    self.select(number)
        if self.navigation_target is not None:
            if self.navigation_deadline is not None and time.monotonic() >= self.navigation_deadline:
                self.select(self.navigation_target)
            else:
                return
        if self.direct_auth_retry_at is not None:
            channel = self.direct_auth_channel
            if (channel is None or self.selected != channel.number
                    or channel not in self.settings.channels or not channel.active):
                self.clear_direct_auth_retry(cancelled=True)
                return
            if self.setup_open or time.monotonic() < self.direct_auth_retry_at:
                return
            self.direct_auth_retry_at = None
            self.direct_auth_retries += 1
            playback_log.info('direct URL auth retry channel=%d attempt=%d',
                              channel.number, self.direct_auth_retries)
            self.pending = channel
            self.start_pending()
            return
        self.start_pending()
        if self.pending is not None:
            return
        if self.offline_static is not None:
            if (self.offline_retry_at is not None and not self.setup_open
                    and time.monotonic() >= self.offline_retry_at):
                channel = next((c for c in self.settings.channels
                                if c.number == self.selected and c.active), None)
                self.offline_retry_at = None
                if channel is not None and self.discovery_kind(channel) in ('youtube', 'directory'):
                    self.sessions.pop(channel, None)
                    self.select(channel.number, fresh=True)
                    return
            self.tick_offline_static()
            return
        if self.unsupported:
            return
        if self.discovering:
            if self.discovery_preview:
                self.sync_live_channel()
                if self.video.status[0] == 'loaded':
                    self.finish_channel_load_handoff(self.loading_channel)
                    self.observe_live_player(self.loading_channel)
                    self.status.hide()
                    self.stack.setCurrentWidget(self.video)
                    self.hud.raise_()
            return
        if self.timeline is not None:
            self.advance_timeline()
            if isinstance(self.timeline, YouTubeSession):
                self.refill_youtube()
                if self.timeline_position is None:
                    if self.timeline.refill_failed:
                        retrying = self.offline_retrying
                        self.show_offline(self.virtual_channel, reason='youtube_refill_failed')
                        if not retrying:
                            self.show_status('Unable to prepare the next YouTube videos. Switch away and back to retry.')
                    else:
                        same_channel = self.hud.displays_channel(self.virtual_channel)
                        self.hud.update_hud(self.virtual_channel, 'loading', reveal=not same_channel)
                    return
        same_channel = self.timeline is not None and self.hud.displays_channel(self.virtual_channel)
        self.sync_live_channel()
        state, _detail = self.video.status
        channel = next((c for c in self.settings.channels if c.number == self.selected), None)
        if self.virtual_waiting:
            return
        if state == 'loaded' or (state == 'idle' and self.video.current is not None and channel == self.live_channel):
            self.finish_channel_load_handoff(channel)
            if channel == self.loading_channel and channel == self.live_channel:
                self.loading_live_race = False
            if self.direct_auth_channel is not None:
                playback_log.info('direct URL auth retry succeeded channel=%d retries=%d',
                                  self.direct_auth_channel.number, self.direct_auth_retries)
                self.clear_direct_auth_retry()
            if self.timeline is not None and self.video.current is not self.virtual_success_player:
                self.virtual_success_player = self.video.current
                self.virtual_failures = 0
                if self.directory_recovery is not None:
                    self.directory_recovery.succeeded()
            if self.offline_retrying and self.video.current is not self.offline_retry_player:
                self.offline_retrying = False
                self.offline_retry_player = None
            self.observe_live_player(channel)
            self.hud.update_hud(channel, 'live', reveal=not same_channel)
            self.status.hide()
            self.stack.setCurrentWidget(self.video)
            self.hud.raise_()
        elif state in ('error', 'timeout'):
            if self.channel_handoff_started is not None:
                self.channel_load_stage('playback_handoff', 'timeout' if state == 'timeout' else 'other',
                                        time.monotonic() - self.channel_handoff_started)
                self.channel_handoff_started = None
            playback_log.warning('channel playback failure channel=%s state=%s virtual=%s',
                                 channel.number if channel else 'none', state, self.timeline is not None)
            if (state == 'error' and self.timeline is None and channel is not None
                    and channel.active and channel == self.loading_channel and channel.type == 'url'
                    and self.discovery_kind(channel) is None and not self.loading_live_race
                    and getattr(self.video, 'extractor_hint', None) == 'authentication_required'):
                if self.direct_auth_retries < DIRECT_AUTH_MAX_RETRIES:
                    self.direct_auth_channel = channel
                    self.direct_auth_retry_at = time.monotonic() + DIRECT_AUTH_RETRY_DELAY
                    playback_log.info('direct URL auth retry scheduled channel=%d attempt=%d',
                                      channel.number, self.direct_auth_retries + 1)
                    return
                playback_log.warning('direct URL auth retries exhausted channel=%d retries=%d',
                                     channel.number, self.direct_auth_retries)
            self.clear_direct_auth_retry()
            if (self.timeline is None and channel is not None and channel == self.loading_channel
                    and channel.type == 'url'):
                start_network_diagnostics(channel.number, channel.source)
            if self.timeline is not None and self.virtual_channel == channel:
                self.virtual_failures += 1
                if self.virtual_failures < 3:
                    now = time.monotonic()
                    if self.directory_recovery is not None:
                        position = self.timeline.position(now)
                        self.directory_recovery.failed(now, source=position.media.source if position else None)
                    elif isinstance(self.timeline, YouTubeSession):
                        self.timeline.skip_current(now)
                        self.timeline.anchor_time = float(self.timeline._anchor_time)
                    self.timeline_position = None
                    self.virtual_waiting = True
                    self.advance_timeline()
                    return
            race_failure = self.loading_live_race and channel is not None and channel == self.loading_channel
            self.show_offline(channel, reason='player_' + state, observe=not race_failure)
        elif state == 'loading':
            self.hud.update_hud(channel, 'loading', reveal=not same_channel)
        elif state == 'idle' and channel is not None:
            self.show_offline(channel, reason='player_idle')

    def set_volume(self, value):
        self.volume_label.setText(f'{value}%')
        if not self.closing and not self.video_resetting:
            self.video.set_volume(value)
        if not self.closing and value != self.settings.volume:
            self.persist(replace(self.settings, volume=value))

    def toggle_diagnostics(self, enabled):
        self.video.set_render_metrics_enabled(enabled)
        if enabled:
            self.update_diagnostics()
            self.diagnostics_label.show()
            self.diagnostics_label.raise_()
            self.diagnostics_timer.start()
        else:
            self.diagnostics_timer.stop()
            self.diagnostics_label.hide()

    def update_diagnostics(self):
        metrics = self.video.sample_render_metrics()
        source = metrics.get('source_fps')
        percent = metrics.get('efficiency_percent')
        source_text = f'{source:.1f}' if source is not None else '—'
        percent_text = f'{percent:.0f}%' if percent is not None else '—'
        render_size = metrics.get('render_size')
        render_text = f'{render_size[0]} × {render_size[1]}' if render_size else '—'
        target = metrics.get('target_fps')
        target_text = f'{target:.1f} fps' if target is not None else '—'
        auto_target = (f'  |  Auto target: {target_text}'
                       if self.settings.render_resolution in ('auto', 'auto_session') else '')
        fps = metrics['window_gui_acquired_fps']
        fps_text = f'{fps:.1f}' if fps is not None else '—'
        decoder = metrics.get('hwdec_current')
        decoder_text = '—' if decoder is None else ('SW' if decoder == 'no' else f'HW ({decoder})')
        buffering = metrics.get('buffering')
        buffering_text = '  |  Buffering' if buffering is True else ('  |  Cache state unknown' if buffering is None else '')
        self.diagnostics_label.setText(
            f"GUI: {fps_text} fps / {source_text} source fps  ({percent_text}){buffering_text}\n"
            f"Rendering: {render_text}{auto_target}  |  Decoder: {decoder_text}"
        )
        self.diagnostics_label.adjustSize()
        self.diagnostics_label.raise_()

    def open_menu(self):
        if self.closing:
            return
        self.mode_action.setText('Windowed\tF11' if self.isFullScreen() else 'Fullscreen\tF11')
        self.hud.set_menu_open(True)
        self.menu.popup(self.hud.menu_position(self.menu.sizeHint()))

    def restored_borderless_geometry(self, saved=None):
        if saved is None:
            saved = self.settings.borderless_geometry
        if not saved:
            return None
        x, y, width, height = saved
        aspect = self.settings.aspect_ratio
        numerator, denominator = VideoArea._RATIOS['16:9' if aspect == 'auto' else aspect]
        units = max(320 // numerator, min(width // numerator, height // denominator,
                                          16777215 // numerator, 16777215 // denominator))
        geometry = QRect(x, y, units * numerator, units * denominator)
        screens = QApplication.screens()
        if screens and not any(geometry.intersected(screen.availableGeometry()).width() >= 64
                               and geometry.intersected(screen.availableGeometry()).height() >= 64
                               for screen in screens):
            screen = QApplication.primaryScreen() or screens[0]
            available = screen.availableGeometry()
            units = max(320 // numerator, min(units, available.width() // numerator,
                                               available.height() // denominator))
            geometry.setSize(geometry.size().boundedTo(QRect(0, 0, units * numerator,
                                                              units * denominator).size()))
            geometry.moveTopLeft(available.topLeft())
        return geometry

    def show_initial(self):
        self.initial_display_pending = True
        self.initial_display_reasserted = False
        self.initial_fullscreen = (self.settings.fullscreen if self.settings.startup_window == 'last'
                                   else self.settings.startup_window == 'fullscreen')
        self.initializing_display = True
        try:
            self.apply_window_style(self.initial_fullscreen)
            if self.settings.borderless_windowed:
                geometry = self.restored_borderless_geometry()
                if geometry is not None:
                    self.setGeometry(geometry)
                    if self.initial_fullscreen:
                        self.borderless_normal_geometry = geometry
            self.showFullScreen() if self.initial_fullscreen else self.show()
        finally:
            self.initializing_display = False
            self.display_tracking = True
            QTimer.singleShot(500, self, self.finish_initial_display)

    def finish_initial_display(self):
        self.initial_display_pending = False

    def showEvent(self, event):
        super().showEvent(event)
        if not self.initializing_display:
            self.display_tracking = True

    def changeEvent(self, event):
        super().changeEvent(event)
        if (event.type() == QEvent.Type.WindowStateChange and not self.updating_window_style
                and not self.closing and not self.isMinimized() and not self.restoring_display):
            old_state = event.oldState()
            was_fullscreen = bool(old_state & Qt.WindowState.WindowFullScreen)
            if self.isFullScreen() and not was_fullscreen:
                self.fullscreen_was_maximized = bool(old_state & Qt.WindowState.WindowMaximized)
                if (getattr(self.settings, 'borderless_windowed', False)
                        and self.borderless_normal_geometry is None):
                    self.borderless_normal_geometry = self.normalGeometry()
            self.apply_window_style(self.isFullScreen())
            if (not self.isFullScreen() and not self.isMaximized()
                    and self.borderless_normal_geometry is not None
                    and (was_fullscreen or old_state & Qt.WindowState.WindowMaximized)):
                geometry = self.borderless_normal_geometry
                self.borderless_normal_geometry = None
                geometry = self.restored_borderless_geometry(geometry.getRect()) or geometry
                self.setGeometry(geometry)
                self.fit_borderless_window()
            if self.display_tracking:
                self.handle_display_change(event.spontaneous())

    def handle_display_change(self, spontaneous):
        if self.initial_display_pending and spontaneous:
            if self.isFullScreen() != self.initial_fullscreen and not self.initial_display_reasserted:
                self.initial_display_reasserted = True
                self.restoring_display = True
                try:
                    state = self.windowState()
                    if self.initial_fullscreen:
                        state |= Qt.WindowState.WindowFullScreen
                    else:
                        state &= ~Qt.WindowState.WindowFullScreen
                    self.setWindowState(state)
                finally:
                    self.restoring_display = False
                self.apply_window_style(self.isFullScreen())
            return
        self.initial_display_pending = False
        self.persist_display_mode()

    def persist_display_mode(self):
        fullscreen = self.isFullScreen()
        if fullscreen != self.settings.fullscreen:
            self.persist(replace(self.settings, fullscreen=fullscreen))

    def toggle_fullscreen(self):
        self.initial_display_pending = False
        tracking = self.display_tracking
        self.display_tracking = False
        try:
            if self.isFullScreen():
                self.showMaximized() if self.fullscreen_was_maximized else self.showNormal()
            else:
                self.fullscreen_was_maximized = self.isMaximized()
                if (getattr(self.settings, 'borderless_windowed', False)
                        and self.borderless_normal_geometry is None):
                    self.borderless_normal_geometry = (self.normalGeometry() if self.isMaximized()
                                                       else self.geometry())
                self.showFullScreen()
        finally:
            self.display_tracking = tracking or self.isVisible()
        self.persist_display_mode()

    def resize_custom_corner(self, global_pos):
        assert self.borderless_custom_resize is not None
        origin, geometry, edges = self.borderless_custom_resize
        delta = global_pos - origin
        width = geometry.width() + (-delta.x() if edges & Qt.Edge.LeftEdge else delta.x())
        height = geometry.height() + (-delta.y() if edges & Qt.Edge.TopEdge else delta.y())
        aspect = self.settings.aspect_ratio
        numerator, denominator = VideoArea._RATIOS['16:9' if aspect == 'auto' else aspect]
        units = max(320 // numerator, min(width // numerator, height // denominator))
        width, height = units * numerator, units * denominator
        x = geometry.x() + geometry.width() - width if edges & Qt.Edge.LeftEdge else geometry.x()
        y = geometry.y() + geometry.height() - height if edges & Qt.Edge.TopEdge else geometry.y()
        self.fitting_borderless = True
        try:
            self.setGeometry(x, y, width, height)
        finally:
            self.fitting_borderless = False

    def moveEvent(self, event):
        super().moveEvent(event)
        if (self.borderless_resize_edges and self.borderless_resize_anchor is not None
                and not self.fitting_borderless and not self.isFullScreen() and not self.isMaximized()):
            x, y = self.borderless_resize_position(self.width(), self.height())
            if (self.x(), self.y()) != (x, y):
                self.fitting_borderless = True
                try:
                    self.move(x, y)
                finally:
                    self.fitting_borderless = False

    def borderless_resize_position(self, width, height):
        assert self.borderless_resize_anchor is not None
        x, y = self.borderless_resize_anchor
        if self.borderless_resize_edges & Qt.Edge.LeftEdge:
            x -= width
        if self.borderless_resize_edges & Qt.Edge.TopEdge:
            y -= height
        return x, y


    def resizeEvent(self, event):
        super().resizeEvent(event)

        old = event.oldSize()
        size = event.size()
        driver = None
        # Native corner resizes must satisfy both dimensions, including at the minimum.
        if (old.isValid() and not self.borderless_resize_edges
                and not self.updating_window_style and not self.restoring_display):
            if size.width() != old.width() and size.height() == old.height():
                driver = 'width'
            elif size.height() != old.height() and size.width() == old.width():
                driver = 'height'
        self.fit_borderless_window(driver)
        self.update_window_mask()

    def schedule_native_clip(self):
        if not self.native_clip_pending and not self.closing:
            self.native_clip_pending = True
            QTimer.singleShot(0, self, self.update_native_clip)

    def update_native_clip(self, *, strict=False):
        self.native_clip_pending = False
        if self.closing:
            return
        setter = getattr(self.video, 'set_native_clip', None)
        if setter is None:
            return
        try:
            rounded = (getattr(self.settings, 'borderless_windowed', False)
                       and not self.isFullScreen() and not self.isMaximized())
            region = (native_video_region(self.video_area, self.video, self.video.devicePixelRatioF())
                      if rounded else None)
            if region is None and not self.video._app_native_clip_used:
                return
            setter(region)
            self.video._app_native_clip_used = True
        except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
            playback_log.exception('native video clipping update failed')
            if strict:
                raise

    def update_window_mask(self, fullscreen=None):
        if not hasattr(self, 'rounded_window_effect'):
            return
        if fullscreen is None:
            fullscreen = self.isFullScreen()
        self.rounded_window_effect.setEnabled(
            bool(getattr(self.settings, 'borderless_windowed', False))
            and not fullscreen and not self.isMaximized())
        self.schedule_native_clip()

    def fit_borderless_window(self, driver=None):
        if (self.fitting_borderless or not hasattr(self, 'video_area')
                or not getattr(self.settings, 'borderless_windowed', False)
                or self.isFullScreen() or self.isMaximized()):
            return
        aspect = self.settings.aspect_ratio
        numerator, denominator = VideoArea._RATIOS['16:9' if aspect == 'auto' else aspect]
        if driver == 'width':
            units = self.width() // numerator
        elif driver == 'height':
            units = self.height() // denominator
        else:
            units = min(self.width() // numerator, self.height() // denominator)
        units = max(units, 320 // numerator)
        if (self.width(), self.height()) != (units * numerator, units * denominator):
            self.fitting_borderless = True
            try:
                width, height = units * numerator, units * denominator
                edges = self.borderless_resize_edges
                if edges:
                    x, y = self.borderless_resize_position(width, height)
                    self.setGeometry(x, y, width, height)
                else:
                    self.resize(width, height)
                # A flag change can leave QMainWindow's central layout at its old size.
                layout = self.layout()
                if layout is not None:
                    layout.invalidate()
                    layout.activate()
            finally:
                self.fitting_borderless = False

    def apply_window_style(self, fullscreen):
        # Saved native flags must not touch the existing host before restart.
        if self.restart_requested:
            return
        self.borderless_drag = None
        self.borderless_custom_resize = None
        self.borderless_custom_move = None
        self.borderless_resize_edges = Qt.Edge(0)
        # Changing native flags during a fullscreen transition can race the window manager.
        borderless = bool(getattr(self.settings, 'borderless_windowed', False))
        aspect = self.settings.aspect_ratio
        if borderless and not fullscreen:
            self.setMinimumSize(320, 240 if aspect == '4:3' else 180)
        else:
            self.setMinimumSize(0, 0)
        self.video_area.set_aspect('16:9' if borderless and not fullscreen and aspect == 'auto' else aspect)
        flags = self.windowFlags()
        frameless = bool(flags & Qt.WindowType.FramelessWindowHint)
        on_top = bool(flags & Qt.WindowType.WindowStaysOnTopHint)
        if frameless != borderless or on_top != self.settings.always_on_top:
            visible, state, geometry = self.isVisible(), self.windowState(), self.geometry()
            tracking = self.display_tracking
            self.display_tracking = False
            self.updating_window_style = True
            try:
                self.setWindowFlag(Qt.WindowType.FramelessWindowHint, borderless)
                self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self.settings.always_on_top)
                self.setWindowState(state)
                if not fullscreen:
                    self.setGeometry(geometry)
                if visible:
                    self.show()
            finally:
                self.updating_window_style = False
                self.display_tracking = tracking
        if not fullscreen:
            self.fit_borderless_window()
        self.update_window_mask(fullscreen)

    def ensure_native_overlay(self):
        wants_native = (self.settings.render_mode in ('auto', 'hardware') or
                        (self.settings.render_mode is None and os.environ.get('ZAPTUX_NATIVE_VIDEO') == '1'))
        if not wants_native or QApplication.platformName() != 'xcb' or self.native_overlay is not None:
            return
        try:
            from app.native_overlay import NativeOverlay
            self.native_overlay = NativeOverlay(self.video_area.surface)
        except (OSError, RuntimeError, AttributeError) as exc:
            self.overlay_unavailable = True
            print(f'Native HUD overlay unavailable: {exc}', file=sys.stderr)
            return
        self.overlay_unavailable = False
        self.track_mouse(self.native_overlay)
        if hasattr(self, 'hud'):
            hud_visible = not self.hud.isHidden()
            diagnostics_visible = not self.diagnostics_label.isHidden()
            self.hud.setParent(self.native_overlay)
            self.native_overlay.attach_hud(self.hud)
            self.diagnostics_label.setParent(self.native_overlay)
            self.hud.setVisible(hud_visible)
            self.diagnostics_label.setVisible(diagnostics_visible)
            self.native_overlay.follow_host()

    def configure_render_mode(self):
        self.video.overlay_unavailable = self.overlay_unavailable
        if self.overlay_unavailable and self.settings.render_mode is None:
            if getattr(self.video, '_native_parent', None) is not None:
                self.video._overlay_suspended_native = True
                self.video._native_parent = None
        elif not self.overlay_unavailable and getattr(self.video, '_overlay_suspended_native', False):
            # Restore lazy host creation, not the potentially stale X11 window ID.
            if self.video._native_parent is None and getattr(self.video, '_native_x11', None) is not None:
                self.video._native_parent = 0
            self.video._overlay_suspended_native = False
        self.video.set_render_mode(self.settings.render_mode)

    def apply_live_options(self):
        self.ensure_native_overlay()
        self.configure_render_mode()
        self.video.set_render_resolution(self.settings.render_resolution)
        self.toggle_diagnostics(self.settings.playback_diagnostics)
        self.hud.set_pinned(self.settings.banner_mode == 'always')
        self.apply_window_style(self.isFullScreen())

    def open_setup(self):
        if self.closing or self.config_error or self.setup_open or self.restart_requested:
            return
        self.setup_open = True
        try:
            self.run_setup()
        finally:
            self.setup_open = False
            observations, self.deferred_availability = self.deferred_availability, []
            # Keep offline dates, but don't deactivate a channel that recovered before Setup closed.
            recovered = set()
            replay = []
            for channel, live, observed_day in reversed(observations):
                identity = (channel.number, channel.type, channel.source, channel.shuffle_seed)
                if live:
                    recovered.add(identity)
                replay.append((channel, live, observed_day, identity not in recovered))
            for channel, live, observed_day, allow_deactivation in reversed(replay):
                self.observe_channel(channel, live, observed_day, allow_deactivation=allow_deactivation)
            if self.restart_requested:
                QTimer.singleShot(0, self, self.close_for_restart)

    def close_for_restart(self):
        if self.closing:
            return
        if 'APPIMAGE' in os.environ:
            QMessageBox.information(self, 'Restart required',
                                    'The settings were saved. ZapTux will close; please restart the AppImage manually.')
        self.close()

    def run_setup(self):
        self.navigation_target = None
        self.navigation_deadline = None
        self.clear_numeric_input()
        self.tick()
        data = asdict(self.settings)
        data['channels'] = list(data['channels'])
        data['separators'] = list(data['separators'])
        dialog = SetupDialog(data, self, current_channel_number=self.selected,
                             channel_load_log_snapshot=lambda: tuple(self.channel_load_log))

        dialog.setCursor(Qt.CursorShape.ArrowCursor)
        result = dialog.exec()
        if self.closing:
            return
        self.activateWindow()
        self.setFocus()
        if result != QDialog.DialogCode.Accepted:
            return
        try:
            result_settings = dialog.result_settings()
            if not isinstance(result_settings, dict):
                raise TypeError('Setup did not return valid settings')
            result_settings = dict(result_settings)
            # Optional transaction-local old-number -> new-number (or None if deleted).
            number_map = result_settings.pop('_channel_number_map', None)
            if number_map is not None and (not isinstance(number_map, dict) or any(
                    type(old) is not int or old < 0 or
                    (new is not None and (type(new) is not int or new < 0))
                    for old, new in number_map.items())):
                raise ValueError('Setup returned an invalid channel number mapping')
            selected = self.selected
            if number_map is not None and selected in number_map:
                selected = number_map[selected]
            result_settings['fullscreen'] = self.settings.fullscreen
            result_settings['borderless_geometry'] = self.settings.borderless_geometry
            if self.settings.borderless_windowed and not result_settings.get('borderless_windowed', False):
                geometry = self.current_borderless_geometry()
                if geometry.isValid():
                    result_settings['borderless_geometry'] = geometry.getRect()
            updated = Settings.from_dict(result_settings)
            if self.selected is not None and number_map is not None and self.selected in number_map:
                playable = [c.number for c in updated.channels if c.active and c.source.strip()]
                if selected not in playable:
                    position = selected if selected is not None else self.selected
                    selected = next((number for number in playable if number > position),
                                    playable[0] if playable else None)
                updated = replace(updated, last_channel=selected)
        except (ValueError, TypeError) as exc:
            QMessageBox.warning(self, 'Configuration error', str(exc))
            return
        style_changed = (updated.always_on_top != self.settings.always_on_top
                         or updated.borderless_windowed != self.settings.borderless_windowed)
        restart = style_changed and getattr(self.video, '_native_parent', None) is not None
        if restart:
            playable = [c.number for c in updated.channels if c.active and c.source.strip()]
            choice = selected if self.selected is not None else updated.last_channel
            if playable:
                updated = replace(updated, last_channel=choice if choice in playable else playable[0])
        mode_only = (updated.render_mode != self.settings.render_mode and
                     replace(updated, render_mode=self.settings.render_mode) == self.settings)

        if self.persist(updated):
            if restart:
                self.restart_requested = True
                return
            self.apply_live_options()
            if not self.closing and not mode_only:
                choice = selected if self.selected is not None else updated.last_channel
                self.select(choice, _trigger='setup' if choice == self.selected else None)

    def clear_numeric_input(self):
        self.numeric_digits = ''
        self.numeric_deadline = None
        self.hud.set_number_input(None)

    def navigate(self, direction):
        """Preview a channel and debounce loading, regardless of input method."""
        self.clear_numeric_input()
        numbers = [channel.number for channel in self.settings.channels if channel.active and channel.source.strip()]
        if self.closing or not numbers:
            return
        self.sync_live_channel()
        current = self.navigation_target if self.navigation_target is not None else self.selected
        index = numbers.index(current) if current in numbers else 0
        target = numbers[(index + direction) % len(numbers)]
        if target != current:
            self.finish_channel_load('cancelled')
            self.clear_direct_auth_retry(cancelled=True)
            self.cancel_discovery()
            self.pending = None
            if self.video.cancel_pending() and self.video.current is None:
                self.show_status('')
        self.navigation_target = target
        self.navigation_deadline = time.monotonic() + 1.0
        channel = next(c for c in self.settings.channels if c.number == target)
        self.update_hud(channel, 'loading')

    def handle_refresh_key(self, event):
        if (not self.closing and not self.setup_open and QApplication.activeModalWidget() is None
                and not event.isAutoRepeat() and self.navigation_target is None
                and self.numeric_deadline is None):
            self.full_reload_current_channel()
        event.accept()

    def keyPressEvent(self, event):
        if self.closing:
            return
        key = event.key()
        if (Qt.Key.Key_0 <= key <= Qt.Key.Key_9
                and event.modifiers() in (Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.KeypadModifier)):
            if not event.isAutoRepeat():
                self.navigation_target = self.navigation_deadline = None
                self.numeric_digits = (self.numeric_digits + str(key - Qt.Key.Key_0)
                                       if len(self.numeric_digits) < 32 else 'x' * 32)
                self.numeric_deadline = time.monotonic() + 1.0
                self.hud.set_number_input(self.numeric_digits)
            event.accept()
        elif key == Qt.Key.Key_F2:
            if not event.isAutoRepeat():
                self.clear_numeric_input()
                channels = [c.number for c in self.settings.channels if c.active and c.source.strip()]
                alternatives = [number for number in channels if number != self.selected]
                if alternatives or channels:
                    self.select(random.choice(alternatives or channels))
        elif key == Qt.Key.Key_F5:
            self.handle_refresh_key(event)
        elif key == Qt.Key.Key_Escape:
            self.close()
        elif key == Qt.Key.Key_F12:
            self.open_setup()
        elif key == Qt.Key.Key_F11 or (
            key in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
            and event.modifiers() in (Qt.KeyboardModifier.AltModifier,
                                      Qt.KeyboardModifier.AltModifier | Qt.KeyboardModifier.KeypadModifier)
        ):
            if not event.isAutoRepeat():
                self.toggle_fullscreen()
        elif key == Qt.Key.Key_Space:
            if not event.isAutoRepeat():
                mode = 'auto' if self.hud._pinned else 'always'
                if self.persist(replace(self.settings, banner_mode=mode)):
                    self.hud.set_pinned(mode == 'always')
                    if mode == 'auto':
                        self.hud.hide_timer.stop()
                        self.hud.hide()
        elif key in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            self.navigate(1 if key == Qt.Key.Key_Up else -1)
        else:
            super().keyPressEvent(event)

    def on_shutdown_finished(self):
        if self.closing:
            self.video_shutdown_done = True
            self.finish_close_if_ready()
            return
        if self.video_resetting:
            old = self.video
            session_cap = old.get_session_render_cap() if self.settings.render_resolution == 'auto_session' else None
            self.stack.removeWidget(old)
            old.hide()
            old.deleteLater()
            self.video = self.video_factory(self)
            self.video.native_clip_updater = self.update_native_clip
            self.video._app_native_clip_used = False
            self.video.set_volume(self.volume_slider.value())
            self.video.set_render_resolution(self.settings.render_resolution)
            self.configure_render_mode()
            if self.settings.render_resolution == 'auto_session':
                self.video.restore_session_render_cap(session_cap)
            self.video.set_render_metrics_enabled(self.settings.playback_diagnostics)
            self.track_mouse(self.video)
            self.video.shutdown_finished.connect(self.on_shutdown_finished)
            self.stack.insertWidget(0, self.video)
            self.schedule_native_clip()
            self.video_resetting = False
            if self.style_reset_selection is not None:
                selection, fresh = self.style_reset_selection
                self.style_reset_selection = None
                self.live_player = self.live_channel = self.loading_channel = None
                self.live_virtual = None
                self.offline_static = None
                navigation = self.navigation_target, self.navigation_deadline
                self.select(selection, fresh=fresh, _trigger=self.channel_load_trigger)
                self.navigation_target, self.navigation_deadline = navigation
            else:
                self.start_pending()

    def finish_close_if_ready(self):
        if (self.closing and self.video_shutdown_done and not self.discovery_workers
                and self.offline_probe_worker is None and self.session_save_worker is None):
            self.shutdown_complete = True
            self.close()
            self.shutdown_finished.emit()

    def on_session_save_finished(self):
        worker = self.session_save_worker
        self.session_save_worker = None
        if worker is not None:
            worker.deleteLater()
        self.finish_close_if_ready()

    def current_borderless_geometry(self):
        if self.isFullScreen() or self.isMaximized() or self.isMinimized():
            return self.borderless_normal_geometry or self.normalGeometry()
        return self.geometry()

    def closeEvent(self, event):
        if not self.closing:
            if (not self.restart_requested and self.settings.borderless_windowed
                    and self.display_tracking and not self.config_error):
                geometry = self.current_borderless_geometry()
                if geometry.isValid():
                    saved = geometry.getRect()
                    if saved != self.settings.borderless_geometry:
                        self.persist(replace(self.settings, borderless_geometry=saved))
            self.borderless_drag = None
            self.borderless_custom_resize = None
            self.borderless_custom_move = None
            self.borderless_resize_edges = Qt.Edge(0)
            self.closing = True
            self.finish_channel_load('cancelled')
            if self.native_overlay is not None:
                self.native_overlay.shutdown()
            self.clear_direct_auth_retry(cancelled=True)
            self.hide()
            self.offline_check_timer.stop()
            if self.offline_probe_worker is not None:
                self.offline_probe_worker.cancel()
            self.navigation_target = None
            self.navigation_deadline = None
            self.clear_numeric_input()
            self.pending = None
            self.cancel_discovery()
            if not self.config_error:
                try:
                    self.session_path.stat()
                    previous_snapshot = True
                except FileNotFoundError:
                    previous_snapshot = False
                except OSError:
                    previous_snapshot = True
                if self.sessions or previous_snapshot:
                    now = time.monotonic()
                    data = snapshot_sessions(self.sessions, now, time.time())
                    self.session_save_worker = SaveWorker(self.session_path, data, self)
                    self.session_save_worker.finished.connect(self.on_session_save_finished)
                    self.session_save_worker.start()
            self.update_hud(None, 'offline')
            if not self.video_resetting:
                self.video.shutdown()
        if not self.shutdown_complete:
            event.ignore()
        else:
            self.timer.stop()
            event.accept()


def configure_audio_log(cache_dir):
    """Record player volume and mute acknowledgements without source URLs."""
    try:
        directory = Path(cache_dir)
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        for attempt in range(100):
            suffix = '' if attempt == 0 else f'-{attempt}'
            path = directory / f'audio-{os.getpid()}{suffix}.log'
            try:
                fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                break
            except FileExistsError:
                continue
        else:
            raise FileExistsError('all diagnostic log names are in use')
        stream = os.fdopen(fd, 'w', encoding='utf-8', buffering=1)
    except OSError as exc:
        print(f'Audio diagnostic log unavailable: {type(exc).__name__}', file=sys.stderr)
        return None
    handler = logging.StreamHandler(stream)
    handler.setFormatter(logging.Formatter('%(asctime)s %(message)s'))
    logger = logging.getLogger('zaptux.audio')
    logger.setLevel(logging.INFO)
    logger.addHandler(handler)
    logger.propagate = False
    logger.info('audio diagnostics started')
    return path


def main():
    executable = sys.executable
    original_argv = tuple(sys.orig_argv)
    plugins = Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.PluginsPath))
    if prefer_xwayland(os.environ, sys.argv, (plugins / 'platforms' / 'libqxcb.so').is_file()):
        os.environ['QT_QPA_PLATFORM'] = 'xcb'
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName('ZapTux')
    app.setOrganizationName('ZapTux')
    cache_dir = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.CacheLocation)
    if cache_dir:
        configure_audio_log(cache_dir)
    directory = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppConfigLocation)
    if not directory:
        raise RuntimeError('Qt could not locate an application configuration directory')
    window = Window(ConfigStore(Path(directory) / 'settings.json'))
    window.shutdown_finished.connect(app.quit)
    window.show_initial()
    result = app.exec()
    if window.restart_requested and window.shutdown_complete and 'APPIMAGE' not in os.environ:
        try:
            os.execv(executable, original_argv)
        except (OSError, ValueError) as exc:
            message = f'Could not restart ZapTux: {exc}. The settings were saved; please restart manually.'
            print(message, file=sys.stderr)
            QMessageBox.critical(None, 'Restart failed', message)
            return 1
    return result


if __name__ == '__main__':
    sys.exit(main())
