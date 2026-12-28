"""Experimental Qt widget backed by one disposable libmpv subprocess per load."""
import errno
import fcntl
import json
import logging
import math
import mmap
import os
import re
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
from collections import deque
from contextlib import ExitStack
from pathlib import Path
from typing import Any

from PySide6.QtCore import QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QImage, QPainter, QRegion
from PySide6.QtWidgets import QWidget

if __package__:
    from .diagnostics import EXTRACTOR_CLASSES, PLAYBACK_LOG_CLASSES
    from .frame_config import (
        DEFAULT_FRAME_SIZE,
        FRAME_HEADER,
        FRAME_STORAGE,
        MAX_DIMENSION,
        MAX_PIXELS,
        frame_dimensions,
    )
    from .host_graphics import prepare_host_graphics
    from .live_race import LiveRace
    from .x11_native import X11Native
else:
    from diagnostics import EXTRACTOR_CLASSES, PLAYBACK_LOG_CLASSES
    from frame_config import (
        DEFAULT_FRAME_SIZE,
        FRAME_HEADER,
        FRAME_STORAGE,
        MAX_DIMENSION,
        MAX_PIXELS,
        frame_dimensions,
    )
    from host_graphics import prepare_host_graphics
    from live_race import LiveRace
    from x11_native import X11Native

log = logging.getLogger('zaptux.audio')

MAX_START_PACKET = 32768
MAX_EVENTS_PER_TICK = 64
RENDER_HEIGHTS = {'auto': None, 'auto_session': None, '720p': 720, '1080p': 1080, '1440p': 1440, '2160p': 2160}
AUTO_MODES = ('auto', 'auto_session')
AUTO_CAPS = (2160, 1440, 1080, 720, 480, 360)


def _log_player_loaded(player, event, role, generation, transport=None):
    backend = event.get('backend')
    if not isinstance(backend, str) or backend not in ('software', 'x11-egl', 'native-x11'):
        backend = 'unknown'
    pid = player.process.pid
    log.info('player loaded pid=%s backend=%s role=%s generation=%d transport=%s',
             pid, backend, role, generation, transport,
             extra={'worker_pid': pid, 'renderer_backend': backend, 'role': role,
                    'generation': generation, 'transport': transport})


def _native_player(player):
    parent = getattr(player, 'native_parent', None)
    return type(parent) is int and parent > 0


def _native_fallback_error(player, event):
    if not _native_player(player):
        return False
    if event.get('native_stage') == 'create_window':
        return True
    if player.loaded and player.native_ready and player.native_window is not None:
        return False
    # Command replies are playback load errors; property replies include mute.
    return (event.get('error_kind') == 'end_file'
            or (event.get('error_kind') == 'async' and event.get('mpv_event_id') == 5
                and event.get('request') == 1))


def _packaged_runtime():
    # AppRun supplies these paths for both mounted and extracted AppImages.
    # Verify the running code and interpreter belong to that same payload;
    # inherited APPDIR/APPIMAGE alone can also be present in source sessions.
    home = os.environ.get('PYTHONHOME')
    libmpv = os.environ.get('ZAPTUX_LIBMPV')
    if not home or not libmpv:
        return False
    try:
        usr = Path(home).resolve()
        return (Path(__file__).resolve() == (usr / 'share/zaptux/mpv_handoff/video.py').resolve()
                and Path(sys.executable).resolve() == (usr / 'bin/python3').resolve()
                and Path(libmpv).resolve() == (usr / 'lib/libmpv.so.2').resolve())
    except (OSError, RuntimeError, ValueError):
        return False


def validate_youtube_max_height(value):
    if isinstance(value, bool) or not isinstance(value, int) or value not in (0, 144, 240, 360, 480, 720, 1080, 1440, 2160):
        raise ValueError('youtube_max_height must be 0, 144, 240, 360, 480, 720, 1080, 1440, or 2160')


class Player:
    def __init__(self, source, audio, frame_size=DEFAULT_FRAME_SIZE, *, start_offset: object = 0, loop=False, volume=100, youtube_max_height: object = 0, transport: object = 'direct', native_parent=None, render_backend=None):
        self.width, self.height = frame_dimensions(frame_size)
        size = FRAME_STORAGE
        if isinstance(start_offset, bool) or not isinstance(start_offset, (int, float)) or not math.isfinite(start_offset) or start_offset < 0:
            raise ValueError('start_offset must be finite and non-negative')
        if not isinstance(loop, bool):
            raise TypeError('loop must be a bool')
        validate_youtube_max_height(youtube_max_height)
        if transport not in ('direct', 'streamlink'):
            raise ValueError('invalid player transport')
        if transport == 'streamlink' and (start_offset or loop):
            raise ValueError('Streamlink transport does not support seeking or looping')
        if native_parent is not None and (type(native_parent) is not int or not 0 < native_parent <= 0xffffffff):
            raise ValueError('native_parent must be a positive X11 window ID')
        if render_backend is not None and render_backend not in ('software', 'native'):
            raise ValueError('invalid render_backend')
        if render_backend == 'native' and native_parent is None:
            raise ValueError('native render_backend requires native_parent')
        startup = {'source': os.fsdecode(os.fspath(source)), 'audio': audio,
                   'frame_size': (self.width, self.height), 'start_offset': start_offset,
                   'loop': loop, 'volume': volume}
        if native_parent is not None:
            startup['native_parent'] = native_parent
        if render_backend is not None:
            startup['render_backend'] = render_backend
        if youtube_max_height:
            startup['youtube_max_height'] = youtube_max_height
        if transport != 'direct':
            startup['transport'] = transport
        packet = json.dumps(startup).encode()
        if len(packet) > MAX_START_PACKET:
            raise ValueError('source and audio settings exceed the IPC size limit')
        with ExitStack() as cleanup:
            worker_env = None
            if render_backend == 'native' and _packaged_runtime():
                owner = prepare_host_graphics(requested=True, packaged_native_worker=True)
                if owner is not None:
                    cleanup.enter_context(owner)
                    worker_env = os.environ.copy()
                    previous = worker_env.get('LD_LIBRARY_PATH')
                    worker_env['LD_LIBRARY_PATH'] = owner.path + (os.pathsep + previous if previous else '')
            self.file = cleanup.enter_context(tempfile.TemporaryFile())
            # Reserve the entire mapping before starting a worker: a sparse mmap
            # can SIGBUS later when a frame write runs out of backing space.
            allocate = getattr(os, 'posix_fallocate', None)
            if allocate is None:
                raise OSError(errno.ENOTSUP, 'frame storage reservation is unavailable')
            try:
                allocate(self.file.fileno(), 0, size)
            except OSError as exc:
                raise OSError(exc.errno, 'unable to reserve frame storage') from exc
            self.memory = cleanup.enter_context(mmap.mmap(self.file.fileno(), size))
            parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            cleanup.callback(parent.close)
            with child:
                parent.setblocking(False)
                parent.sendall(packet)
                self.process = subprocess.Popen(
                    [sys.executable, str(Path(__file__).with_name('worker.py')), str(child.fileno()),
                     str(self.file.fileno())],
                    pass_fds=(child.fileno(), self.file.fileno()), start_new_session=True,
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    env=worker_env)
            self.socket = parent
            self.resources = cleanup.pop_all()
        self.native_parent = native_parent
        self.native_window = None
        self.native_ready = False
        self.loaded = False
        self.audio_codec = None
        self.mute = None
        self.volume = None
        self.volume_sent = volume
        log.info('player started pid=%s requested_volume=%d', getattr(self.process, 'pid', None), volume)
        self.volume_inflight = False
        self.has_frame = False
        self.retiring = False
        self.kill_at = None
        self.image = None
        self.dynamic = False
        self._render_mode: str | None = None
        self.resize_wanted = (self.width, self.height)
        self.resize_sent = self.resize_wanted
        self.frame_pending = False
        self.buffering = None

    def request_resize(self, dimensions):
        self.resize_wanted = frame_dimensions(dimensions)

    def flush_resize(self):
        if self.resize_wanted == self.resize_sent:
            return
        try:
            self.send('resize', frame_size=self.resize_wanted)
        except BlockingIOError:
            return
        self.resize_sent = self.resize_wanted

    def send(self, kind, **values):
        self.socket.send(json.dumps(dict(kind=kind, **values)).encode())

    def events(self):
        for _ in range(MAX_EVENTS_PER_TICK):
            try:
                packet = self.socket.recv(4096)
            except BlockingIOError:
                break
            if not packet:
                break
            yield json.loads(packet)

    def frame(self):
        try:
            fcntl.flock(self.file.fileno(), fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return None
        try:
            width, height = struct.unpack('=II', self.memory[:FRAME_HEADER])
            if not width or not height:
                return None
            width, height = frame_dimensions((width, height))
            with memoryview(self.memory)[FRAME_HEADER:FRAME_HEADER + width * height * 4] as pixels:
                image = QImage(pixels, width, height, width * 4,
                               QImage.Format.Format_RGB32).copy()
            self.width, self.height = width, height
        finally:
            fcntl.flock(self.file.fileno(), fcntl.LOCK_UN)
        # libmpv's bgr0 padding is not alpha; normalize it for translucent composition.
        self.image = image.convertToFormat(QImage.Format.Format_RGB888).convertToFormat(QImage.Format.Format_RGB32)
        return self.image

    def retire(self):
        if self.retiring:
            return
        self.retiring = True
        try:
            self.send('stop')
        except OSError:
            pass
        self.kill_at = time.monotonic() + 0.3

    def exited(self):
        """Observe exit without releasing the worker's process-group identity."""
        if getattr(self, '_ownership_lost', False):
            return True
        if self.process.returncode is not None:
            self._ownership_lost = True
            log.error('worker ownership lost pid=%s; group cleanup cannot be verified', self.process.pid)
            return True
        try:
            event = os.waitid(os.P_PID, self.process.pid, os.WEXITED | os.WNOHANG | os.WNOWAIT)
        except ChildProcessError:
            self._ownership_lost = True
            log.error('worker ownership lost pid=%s; group cleanup cannot be verified', self.process.pid)
            return True
        if event is not None:
            self.exit_code = event.si_status if event.si_code == os.CLD_EXITED else -event.si_status
            return True
        return False

    def kill_group(self):
        """Signal only while this Player still owns the unreaped group leader."""
        self.exited()
        if getattr(self, '_ownership_lost', False):
            return False
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            log.exception('worker group kill failed pid=%s', self.process.pid)
            return False
        return True

    def reap(self):
        exited = self.exited()
        if getattr(self, '_ownership_lost', False):
            return False
        if not exited and self.kill_at is not None and time.monotonic() >= self.kill_at:
            log.info('worker kill requested pid=%s reason=retirement_deadline', self.process.pid,
                     extra={'worker_pid': self.process.pid, 'reason': 'retirement_deadline'})
            if self.kill_group():
                self.kill_at = None
        if not exited:
            return False
        # Keep the leader unreaped until its group has been signaled.
        if not self.kill_group():
            return False
        if self.process.poll() is None:
            return False
        log.info('worker exited pid=%s returncode=%s', self.process.pid, self.process.returncode,
                 extra={'worker_pid': self.process.pid, 'returncode': self.process.returncode})
        self.resources.close()
        return True


class VideoWidget(QWidget):
    """GUI-thread playback API; dynamic_resize opts into physical-pixel rendering.

    Per-load frame_size overrides remain fixed, even in dynamic mode. The render
    resolution cap applies only to dynamic sizes, not decoding or source quality.
    Auto starts at full physical size and steps down when a complete two-second
    GUI-copy observation falls below 95% of the stable source FPS capped at 30.
    It accepts source rates from 0.1 to 240 fps and restarts the observation if
    the rate changes by more than 5%. Auto resets the cap for each player;
    auto_session retains it across players until the render mode changes. Copy
    throughput is not display presentation FPS.
    extractor_hint is a best-effort per-load label.

    ZAPTUX_NATIVE_VIDEO=1 opts in to legacy native rendering on Qt xcb.
    Native readiness is a worker heuristic, not presentation. Explicit auto
    retries with software only for native host or create_window failures.
    """
    status_changed = Signal(str, object)
    frame_changed = Signal(QImage)
    shutdown_finished = Signal()

    def __init__(self, parent=None, *, audio='auto', max_processes=3, frame_size=DEFAULT_FRAME_SIZE, dynamic_resize=False):
        super().__init__(parent)
        if not isinstance(max_processes, int) or isinstance(max_processes, bool) or max_processes < 2:
            raise ValueError('max_processes must be at least 2')
        self._native_x11 = None
        self._native_parent = None
        self._native_clip = None
        self._native_clip_requested = False
        self._native_clip_host = None
        self._native_explicit_only = False
        if os.environ.get('ZAPTUX_NATIVE_VIDEO') == '1' and QGuiApplication.platformName() == 'xcb':
            try:
                self._native_x11 = X11Native()
                # Do not create the native widget until after the containing
                # window has applied its startup flags and been shown. Qt can
                # otherwise destroy the child XID during top-level recreation.
                self._native_parent = 0
            except (AttributeError, OSError, RuntimeError) as exc:
                if self._native_x11 is not None:
                    self._native_x11.close()
                    self._native_x11 = None
                self._native_parent = None
                log.warning('native video unavailable; using existing renderer: %s', exc)
        self.audio, self.max_processes = audio, max_processes
        self.volume = 100
        self.frame_size = frame_dimensions(frame_size)
        if not isinstance(dynamic_resize, bool):
            raise TypeError('dynamic_resize must be a bool')
        self.dynamic_resize = dynamic_resize
        self.render_resolution = 'auto'
        self.render_mode = None
        self._waiting_mode = self._race_mode = None
        self._render_metrics = {'frame_notifications': 0, 'coalesced_notifications': 0,
                                'gui_acquired_frames': 0}
        self._metrics_started = None
        self._metrics_enabled = False
        self._metrics_elapsed = 0.0
        self._metrics_player = None
        self._metrics_epoch = 0
        self._metrics_sample = (0.0, 0)

        self._source_request = 0
        self._source_expected = None
        self._source_sent_at = None
        self._source_next = 0.0
        self._source_fps = None
        self._source_at = None
        self._hwdec_current = self._hwdec_at = None
        self._copy_times = deque()
        self._auto_cap = None
        self._auto_started = None
        self._auto_source_fps = None
        self._last_copy_at = None
        self._size_observed = None
        self._size_changed_at = 0
        self._waiting_dynamic = False
        self._race_dynamic = False
        self.handoff = self  # familiar status/current surface; not a drop-in app integration
        self.status = ('idle', None)
        self.extractor_hint = None
        self._pending_extractor_hint = None
        self.current = self.pending = None
        self.retired = []
        self.restore_after = None
        self.restore_player = None
        self.generation = 0
        self.waiting = None
        self._single_options = None
        self.race = None
        self.race_players = {}
        self.race_started = set()
        self.race_frames = set()
        self.race_options: tuple[str, float, tuple[int, int], int] | None = None
        self.race_deadline = None
        self.race_failure: tuple[str, Any, str] | None = None
        self.deadline = 0
        self.started_at = None
        self.phase = None
        self.preserve_current_on_failure = False
        self.mute_request_id = 1
        self.handoff_mute_request = None
        self._handoff_ack = None
        self.closed = False

        self._shutdown_emitted = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(15)

    def set_render_mode(self, mode):
        """Select the renderer for subsequent loads; None retains legacy behavior.

        Explicit software modes use per-video adaptive sizing unless a fixed
        per-load size is supplied. software_low caps all requested sizes at 720p.
        Auto retries native host, create_window and pre-ready playback failures
        with software; hardware and other native failures remain strict.
        """
        if mode is not None and (not isinstance(mode, str) or mode not in
                                 ('auto', 'hardware', 'software', 'software_low')):
            raise ValueError('render mode must be auto, hardware, software, software_low, or None')
        self.render_mode = mode

    def _effective_render_mode(self):
        if self.render_mode == 'auto' and QGuiApplication.platformName() != 'xcb':
            return 'software'
        return self.render_mode

    def _resolution_for(self, player):
        mode = getattr(player, '_render_mode', None)
        return 'auto' if mode in ('software', 'software_low') else self.render_resolution

    @staticmethod
    def _cap_size(size, cap):
        width, height = size
        scale = min(1.0, cap / height)
        return max(1, int(width * scale)), max(1, int(height * scale))

    def _initial_size(self, size, dynamic, mode):
        if dynamic and mode in ('software', 'software_low') and self.isVisible():
            ratio = self.devicePixelRatioF()
            width, height = max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio))
            scale = min(1.0, MAX_DIMENSION / width, MAX_DIMENSION / height,
                        math.sqrt(MAX_PIXELS / (width * height)))
            size = max(1, int(width * scale)), max(1, int(height * scale))
        return self._cap_size(size, 720) if mode == 'software_low' else size

    def _player_render_options(self, mode):
        if mode in ('software', 'software_low'):
            return {'render_backend': 'software'}
        if mode in ('auto', 'hardware'):
            if QGuiApplication.platformName() != 'xcb':
                if mode == 'hardware':
                    raise RuntimeError('hardware rendering requires Qt xcb and a native X11 host')
                return {'render_backend': 'software'}
            if self._native_x11 is None:
                try:
                    self._native_x11 = X11Native()
                    self._native_parent = 0
                    self._native_explicit_only = True
                except (AttributeError, OSError, RuntimeError) as exc:
                    raise RuntimeError(f'native X11 rendering unavailable: {exc}') from exc
            return {'native_parent': self._native_host(), 'render_backend': 'native'}
        return ({'native_parent': self._native_host()}
                if self._native_parent is not None and not self._native_explicit_only else {})

    def set_render_resolution(self, value):
        """Set a dynamic render height cap or an adaptive render mode."""
        if not isinstance(value, str) or value not in RENDER_HEIGHTS:
            raise ValueError('render resolution must be auto, auto_session, 720p, 1080p, 1440p, or 2160p')
        if value != self.render_resolution:
            self.render_resolution = value
            self._auto_cap = None
            self._reset_render_metrics()
            self._size_observed = None

    def get_session_render_cap(self):
        """Export the in-memory auto_session cap (None means uncapped)."""
        if self.render_resolution != 'auto_session':
            raise RuntimeError('session render cap requires auto_session mode')
        return self._auto_cap

    def restore_session_render_cap(self, cap):
        """Restore an exported cap in auto_session mode, restarting measurement."""
        if self.render_resolution != 'auto_session':
            raise RuntimeError('session render cap requires auto_session mode')
        if cap is not None and (type(cap) is not int or cap not in AUTO_CAPS):
            raise ValueError('session render cap must be None or an adaptive cap height')
        self._auto_cap = cap
        self._reset_render_metrics()
        self._size_observed = None

    def _reset_render_metrics(self):
        self._metrics_player = self.current
        self._metrics_epoch += 1
        self._render_metrics = {'frame_notifications': 0, 'coalesced_notifications': 0,
                                'gui_acquired_frames': 0}
        self._metrics_elapsed = 0.0
        self._metrics_started = (time.monotonic() if self._metrics_enabled and self.current is not None
                                 and getattr(self.current, 'buffering', False) is not True else None)
        self._metrics_sample = (0.0, 0)

        self._source_expected = None
        self._source_sent_at = None
        self._source_next = 0.0
        self._source_fps = self._source_at = None
        self._hwdec_current = self._hwdec_at = None
        self._copy_times.clear()
        self._reset_auto_observation()

    def _reset_auto_observation(self):
        self._auto_started = None
        self._auto_source_fps = None
        self._copy_times.clear()
        self._last_copy_at = None

    def _sync_metrics_player(self):
        if self._metrics_player is not self.current:
            if self._resolution_for(self.current) != 'auto_session':
                self._auto_cap = None
            self._size_observed = None
            self._reset_render_metrics()

    def set_render_metrics_enabled(self, enabled):
        """Enable a fresh measurement interval, or freeze the current snapshot."""
        if not isinstance(enabled, bool):
            raise TypeError('enabled must be a bool')
        self._sync_metrics_player()
        if enabled and not self._metrics_enabled:
            self._metrics_enabled = True
            self._reset_render_metrics()
        elif not enabled and self._metrics_enabled:
            if self._metrics_started is not None:
                self._metrics_elapsed = time.monotonic() - self._metrics_started
            self._metrics_enabled = False
            self._metrics_started = None
            if self._resolution_for(self.current) not in AUTO_MODES:
                self._source_expected = None
                self._source_sent_at = None
                self._source_fps = self._source_at = None
                self._hwdec_current = self._hwdec_at = None

    def render_metrics(self) -> dict[str, Any]:
        """Snapshot current-player GUI counts, not display presentation rates.

        Acquisitions are shared-frame reads, not necessarily unique or presented
        frames; coalesced notifications are not mpv drop counts.
        """
        self._sync_metrics_player()
        counts = self._render_metrics or {'frame_notifications': 0, 'coalesced_notifications': 0,
                                          'gui_acquired_frames': 0}
        elapsed = (time.monotonic() - self._metrics_started
                   if self._metrics_started is not None else self._metrics_elapsed)
        image = self.current.image if self.current is not None else None
        render_size = (image.width(), image.height()) if isinstance(image, QImage) and not image.isNull() else None
        buffering = getattr(self.current, 'buffering', None) if self.current is not None else None
        if type(buffering) is not bool:
            buffering = None
        native = _native_player(self.current)
        return dict(counts, enabled=self._metrics_enabled, player_epoch=self._metrics_epoch,
                    buffering=buffering,
                    elapsed_seconds=elapsed, render_size=render_size,
                    gui_acquired_fps=None if native else (counts['gui_acquired_frames'] / elapsed if elapsed > 0 else 0.0))

    def sample_render_metrics(self):
        """Return interval metrics and the fresh mpv-selected decoder method.

        hwdec_current is None when unavailable, 'no' for software decoding,
        or an mpv hardware decoding method; it does not describe the renderer.
        """
        result = self.render_metrics()
        previous_time, previous_frames = self._metrics_sample
        duration = max(0.0, result['elapsed_seconds'] - previous_time)
        frames = result['gui_acquired_frames'] - previous_frames
        self._metrics_sample = (result['elapsed_seconds'], result['gui_acquired_frames'])
        native = _native_player(self.current)
        fps = None if native or result['buffering'] is True else (frames / duration if duration > 0 else 0.0)
        now = time.monotonic()
        source = self._source_fps if self._source_at is not None and now - self._source_at <= 2.0 else None
        hwdec = self._hwdec_current if self._hwdec_at is not None and now - self._hwdec_at <= 2.0 else None
        result.update(window_seconds=duration, window_gui_acquired_frames=frames,
                      window_gui_acquired_fps=fps, source_fps=source, hwdec_current=hwdec,
                      target_fps=min(source, 30.0) if not native and source and self._resolution_for(self.current) in AUTO_MODES else None,
                      efficiency_percent=min(100.0, 100.0 * fps / source) if source and fps is not None else None)
        return result

    def _request_render_stats(self, player):
        if (player is not self.current or not player.loaded or player.retiring
                or not (self._metrics_enabled or self._resolution_for(player) in AUTO_MODES)):
            return
        now = time.monotonic()
        if now < self._source_next:
            return
        self._source_next = now + 1.0
        self._source_request += 1
        self._source_expected = None
        self._source_sent_at = None
        try:
            player.send('render_stats', request=self._source_request)
        except BlockingIOError:
            return
        self._source_expected = self._source_request
        self._source_sent_at = now

    def _update_auto(self, now):
        player = self.current
        if (self._resolution_for(player) not in AUTO_MODES or player is None
                or _native_player(player)
                or getattr(player, 'buffering', None) is not False
                or not self.isVisible() or self.status[0] != 'loaded' or self.phase is not None
                or player.dynamic is not True or not player.loaded or player.retiring
                or self._size_observed != self.frame_size
                or (player.width, player.height) != self.frame_size
                or player.resize_wanted != self.frame_size or player.resize_sent != self.frame_size
                or self._source_fps is None or self._source_at is None
                or now - self._source_at > 2.0 or self._last_copy_at is None
                or now - self._last_copy_at > 1.0):
            self._reset_auto_observation()
            return
        # Reset on a significant change rather than comparing a mixed-rate window
        # against a single, potentially transient, source estimate.
        if self._auto_source_fps is not None and abs(self._source_fps - self._auto_source_fps) > 0.05 * self._auto_source_fps:
            self._reset_auto_observation()
        if self._auto_started is None:
            self._auto_started = now
            self._auto_source_fps = self._source_fps
            self._copy_times.clear()
            return
        elapsed = now - self._auto_started
        if elapsed < 2.0:
            return
        assert self._auto_source_fps is not None
        if len(self._copy_times) / elapsed < 0.95 * min(self._auto_source_fps, 30.0):
            height = self.frame_size[1]
            for cap in AUTO_CAPS:
                if cap < height and (self._auto_cap is None or cap < self._auto_cap):
                    self._auto_cap = cap
                    self._size_observed = None
                    self._reset_auto_observation()
                    return
        # Start a fresh, nonoverlapping observation, even at the minimum cap.
        self._auto_started = now
        self._auto_source_fps = self._source_fps
        self._copy_times.clear()

    def _status(self, state, detail=None):
        self.status = (state, detail)
        self.status_changed.emit(state, detail)

    def load_file(self, path, timeout=10.0, *, start_offset: object = 0,
                  preserve_current_on_failure=False, loop=False, youtube_max_height: object = 0,
                  frame_size=None):
        if self.closed:
            raise RuntimeError('widget is shut down')
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError('timeout must be finite and positive')
        if isinstance(start_offset, bool) or not isinstance(start_offset, (int, float)) or not math.isfinite(start_offset) or start_offset < 0:
            raise ValueError('start_offset must be finite and non-negative')
        if not isinstance(loop, bool):
            raise TypeError('loop must be a bool')
        validate_youtube_max_height(youtube_max_height)
        mode = self._effective_render_mode()
        size_dynamic = frame_size is None
        dynamic = size_dynamic and (self.dynamic_resize or mode in ('software', 'software_low'))
        frame_size = frame_dimensions(self.frame_size if frame_size is None else frame_size)
        frame_size = self._initial_size(frame_size, dynamic, mode)
        path = os.fsdecode(os.fspath(path))
        self._cancel_pending('superseded')
        self.extractor_hint = None
        self._pending_extractor_hint = None
        self.generation += 1
        self.started_at = time.monotonic()
        self.deadline = self.started_at + timeout
        self.waiting = (path, start_offset, loop, frame_size, youtube_max_height)
        self._single_options = self.waiting
        self._waiting_dynamic = dynamic
        self._single_size_dynamic = size_dynamic
        self._waiting_mode = mode
        self.preserve_current_on_failure = preserve_current_on_failure
        self.phase = 'loading'
        self._status('loading')
        return self.generation


    def load_live_race(self, path, timeout=60.0, *, youtube_max_height=0, frame_size=None):
        """Race direct and Streamlink loads without interrupting the current player."""
        if self.closed:
            raise RuntimeError('widget is shut down')
        if self.max_processes < 3:
            raise ValueError('live race requires max_processes >= 3')
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError('timeout must be finite and positive')
        validate_youtube_max_height(youtube_max_height)
        mode = self._effective_render_mode()
        dynamic = frame_size is None and (self.dynamic_resize or mode in ('software', 'software_low'))
        size = frame_dimensions(self.frame_size if frame_size is None else frame_size)
        size = self._initial_size(size, dynamic, mode)
        path = os.fsdecode(os.fspath(path))
        generation = self.generation
        cancelled = self._cancel_pending('superseded')
        if self.closed or self.generation != generation + int(cancelled):
            return generation
        self.extractor_hint = self._pending_extractor_hint = None
        self.generation += 1
        generation = self.generation
        self.started_at = time.monotonic()
        self._single_options = None
        self.race = LiveRace()
        self.race_players = {}
        self.race_started = set()
        self.race_frames = set()
        self.race_options = (path, timeout, size, youtube_max_height)
        self._race_dynamic = dynamic
        self._race_size_dynamic = frame_size is None
        self._race_mode = mode
        self.race_deadline = self.started_at + timeout
        self.race_failure = None
        self.preserve_current_on_failure = True
        self.phase = 'race'
        self._status('loading')
        return generation

    def _clear_race(self, reason):
        if self.race is not None:
            self.race.cancel()
        for player, _ in list(self.race_players.values()):
            self._retire(player, reason, role='candidate')
        self.race_players.clear()
        self.race = None
        self.race_started.clear()
        self.race_frames.clear()
        self.race_options = None
        self.race_deadline = None
        self.race_failure = None

    def _fallback_single(self):
        if self._waiting_mode != 'auto' or self._single_options is None or self.phase != 'loading':
            return False
        self._retire(self.pending, 'native_fallback', role='pending')
        self.pending = None
        self._pending_extractor_hint = None
        self._waiting_mode = 'software'
        self._waiting_dynamic = self._single_size_dynamic
        path, offset, loop, size, height = self._single_options
        size = self._initial_size(size, self._waiting_dynamic, 'software')
        self.waiting = (path, offset, loop, size, height)
        return True

    def _fallback_race(self):
        if self._race_mode != 'auto' or self.race is None or self.race_options is None or self.phase != 'race':
            return False
        options, deadline = self.race_options, self.race_deadline
        self._clear_race('native_fallback')
        self._race_mode = 'software'
        self._race_dynamic = self._race_size_dynamic
        path, timeout, size, height = options
        size = self._initial_size(size, self._race_dynamic, 'software')
        self.race = LiveRace()
        self.race_options, self.race_deadline = (path, timeout, size, height), deadline
        return True

    def _race_fail(self, name, attempt, now, state, detail, category, player=None, event=None):
        if self.race is None or not self.race.fail(attempt, now):
            return
        self._diagnose_failure(category, player=player, event=event)
        self.race_failure = (state, detail, category)
        self.race_frames.discard(name)
        entry = self.race_players.pop(name, None)
        if entry:
            self._retire(entry[0], category, role='candidate')

    def _tick_race(self):
        race = self.race
        race_options = self.race_options
        if race is None or race_options is None:
            return
        now = time.monotonic()
        if race.state == 'waiting' and race.advance(now):
            self.race_started.clear()
            self.race_deadline = now + race_options[1]
        if race.state == 'active' and self.race_deadline is not None and now >= self.race_deadline:
            for name in race.CANDIDATES:
                if name in self.race_players:
                    player, attempt = self.race_players[name]
                elif name not in self.race_started:
                    player, attempt = None, race.start(name)
                    self.race_started.add(name)
                else:
                    continue
                event = self._drain_timeout_hints(player, 'candidate', name) if player is not None else None
                self._race_fail(name, attempt, now, 'timeout', None, 'timeout', player, event)
        if race.state == 'active' and not self.restore_after and not self.restore_player:
            path, _, size, height = race_options
            for name in race.CANDIDATES:
                if name in self.race_started:
                    continue
                if len(self.retired) + bool(self.current) + bool(self.pending) + len(self.race_players) >= self.max_processes:
                    break
                attempt = race.start(name)
                self.race_started.add(name)
                try:
                    options: dict[str, Any] = {'youtube_max_height': height} if height else {}
                    if name != 'direct':
                        options['transport'] = name
                    try:
                        options.update(self._player_render_options(self._race_mode))
                    except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
                        if self._fallback_race():
                            self._diagnose_failure('native_host_failure')
                            return
                        raise
                    player = Player(path, self.audio, size, volume=self.volume, **options)
                    player.dynamic = self._race_dynamic
                    player._render_mode = self._race_mode
                    self.race_players[name] = (player, attempt)
                except Exception as exc:  # noqa: BLE001 - either startup may fail independently
                    self._race_fail(name, attempt, now, 'error', str(exc), 'startup_failure')

        for name, (player, attempt) in list(self.race_players.items()):
            if self.race is not race or race.state != 'active':
                break
            try:
                exited_before_drain = player.exited() is True
                events = list(player.events())
                exited_now = exited_before_drain or player.exited() is True
                for event in events:
                    kind = event['kind']
                    if kind == 'buffering' and 'active' in event and (event['active'] is None or type(event['active']) is bool):
                        player.buffering = event['active']
                    elif kind == 'loaded':
                        player.loaded = True
                        player.audio_codec = event.get('audio_codec')
                        player.mute = event.get('mute')
                        player.volume = event.get('volume')
                        _log_player_loaded(player, event, 'candidate', self.generation, name)
                        if player.mute != 'yes':
                            self._race_fail(name, attempt, now, 'error', 'incoming player did not start muted', 'worker_error', player, event)
                            break
                    elif kind in ('native_window', 'native_ready') and _native_player(player):
                        if not exited_now:
                            self._native_event(player, event)
                    elif kind == 'frame' and player.loaded and not _native_player(player):
                        self.race_frames.add(name)
                    elif kind == 'extractor_diagnostic':
                        classification = event.get('classification')
                        if isinstance(classification, str) and classification in EXTRACTOR_CLASSES:
                            log.warning('extractor diagnostic classification=%s role=candidate transport=%s generation=%d',
                                        classification, name, self.generation,
                                        extra={'extractor_class': classification, 'role': 'candidate',
                                               'transport': name, 'generation': self.generation,
                                               'worker_pid': player.process.pid})
                    elif kind == 'playback_log_diagnostic':
                        self._log_playback_hint(player, event, 'candidate', name)
                    elif kind == 'error':
                        if _native_fallback_error(player, event) and self._race_mode == 'auto':
                            self._diagnose_failure('worker_error', player=player, event=event)
                            if self._fallback_race():
                                return
                        self._race_fail(name, attempt, now, 'error', event.get('detail'), 'worker_error', player, event)
                        break
                    elif kind == 'volume_ack':
                        player.volume = event.get('volume')
                        player.volume_inflight = False
                if name not in self.race_players:
                    continue
                if exited_now:
                    if exited_before_drain and len(events) < MAX_EVENTS_PER_TICK:
                        self._race_fail(name, attempt, now, 'error', 'player exited', 'worker_exit', player)
                    continue
                if len(events) >= MAX_EVENTS_PER_TICK:
                    continue
                if _native_player(player):
                    self._native_place(player, False)
                self._flush_volume(player)
                if player.dynamic is True:
                    player.flush_resize()
                native_ready = (_native_player(player) and player.loaded
                                and player.native_ready and player.native_window is not None)
                if name in self.race_frames or native_ready:
                    image = None if native_ready else player.frame()
                    if native_ready or image is not None:
                        self.race_frames.discard(name)
                        player.has_frame = True
                        if race.ready(attempt):
                            self.race_players.pop(name)
                            timeout = race_options[1]
                            self._clear_race('race_lost')
                            self.pending = player
                            self.phase = 'loading'
                            self.deadline = time.monotonic() + timeout
                            return
            except (OSError, ValueError, KeyError) as exc:
                self._race_fail(name, attempt, now, 'error', str(exc), 'worker_communication', player)

        if race.state == 'exhausted' and self.race_failure is not None:
            state, detail, category = self.race_failure
            self._clear_race(category)
            self._fail(state, detail, category=category)

    def set_volume(self, value):
        """Set the desired per-player volume (integer 0..100) on the GUI thread."""
        if isinstance(value, bool) or not isinstance(value, int):
            raise TypeError('volume must be an integer')
        if not 0 <= value <= 100:
            raise ValueError('volume must be between 0 and 100')
        if self.closed:
            raise RuntimeError('widget is shut down')
        self.volume = value
        log.info('volume requested=%d', value)

    def _flush_volume(self, player):
        if player.volume_inflight or player.volume_sent == self.volume:
            return
        try:
            player.send('volume', value=self.volume)
        except BlockingIOError:
            return
        player.volume_sent = self.volume
        player.volume_inflight = True

    def set_native_clip(self, region: QRegion | None):
        """Set the native host's bounding shape in host-local physical pixels.

        None restores the default rectangular shape; an empty QRegion hides the
        host. No native host is created here. The caller must update the region
        for size or DPR changes. This does not create a host for software-only
        rendering or clip separate overlay windows. A shaped host remains shaped
        if its renderer changes. X11 errors are raised to the caller.
        """
        if region is not None and not isinstance(region, QRegion):
            raise TypeError('region must be a QRegion or None')
        region = QRegion(region) if region is not None else None
        if self._native_parent and self._native_x11 is not None:
            self._native_x11.set_bounding_shape(self._native_parent, region)
            self._native_clip_host = self._native_parent
        self._native_clip = region
        self._native_clip_requested = True

    def _native_host(self):
        if self._native_parent is None:
            return None
        x11 = self._native_x11
        if x11 is None:
            raise RuntimeError('native X11 connection is unavailable')
        self.setAttribute(Qt.WidgetAttribute.WA_NativeWindow)
        parent = int(self.winId())
        QGuiApplication.sync()
        if not 0 < parent <= 0xffffffff or not x11.window_exists(parent):
            raise RuntimeError('invalid native host window')
        self._native_parent = parent
        if self._native_clip_requested and self._native_clip_host != parent:
            x11.set_bounding_shape(parent, self._native_clip)
            self._native_clip_host = parent
        return parent

    def _native_place(self, player, visible):
        window = getattr(player, 'native_window', None)
        if window is not None and self._native_x11 is not None:
            ratio = self.devicePixelRatioF()
            placement = (window, max(1, round(self.width() * ratio)),
                         max(1, round(self.height() * ratio)), visible)
            if getattr(player, '_native_placement', None) != placement:
                self._native_x11.place(*placement)
                player._native_placement = placement

    def _native_event(self, player, event):
        if event['kind'] == 'native_window':
            window = event.get('window')
            if type(window) is not int or not 0 < window <= 0xffffffff:
                raise ValueError('invalid native window ID')
            if player.native_window is not None and player.native_window != window:
                raise ValueError('native window changed unexpectedly')
            player.native_window = window
        else:
            player.native_ready = True
        player.has_frame = player.native_ready and player.native_window is not None

    def _retire(self, player, reason, *, role=None):
        if player:
            role = role or ('pending' if player is self.pending else 'current' if player is self.current else 'other')
            phase = self.phase or 'playing'
            log.info('player retiring pid=%s reason=%s role=%s phase=%s generation=%d',
                     player.process.pid, reason, role, phase, self.generation,
                     extra={'worker_pid': player.process.pid, 'reason': reason, 'role': role,
                            'phase': phase, 'generation': self.generation})
            window = getattr(player, 'native_window', None)
            if window is not None and self._native_x11 is not None:
                try:
                    self._native_x11.hide(window)
                except OSError:
                    log.warning('could not hide retired native window', exc_info=True)
            player.retire()
            self.retired.append(player)

    def _send_mute(self, player, value):
        self.mute_request_id += 1
        self._handoff_ack = None
        player.send('mute', value=value, request=self.mute_request_id)
        return self.mute_request_id

    def _restore_old(self):
        if self.current and self.phase in ('muting', 'ready_unmute', 'unmuting'):
            if self.phase == 'unmuting' and self.pending:
                # The unmute may already have taken effect. Never restore the old
                # audio until that process is dead, even if its ack is delayed.
                self.pending.kill_group()
                self.restore_after = (self.pending, self.current)
            else:
                self._unmute_old(self.current)

    def _unmute_old(self, player):
        if player is self.current and not self.closed:
            if player.volume_sent != self.volume:
                self.restore_player = player
                return
            self.restore_player = None
            try:
                self._send_mute(player, False)
            except BlockingIOError:
                self.restore_player = player
            except OSError:
                self._diagnose_failure('restore_communication', player=player)
                self._retire(player, 'restore_communication')
                self.current = None

    def cancel_pending(self):
        self.extractor_hint = None
        self._pending_extractor_hint = None
        return self._cancel_pending('cancelled')

    def _cancel_pending(self, reason):
        if self.phase is None:
            return False
        self._handoff_ack = None
        log.info('load cancelled reason=%s phase=%s generation=%d waiting=%s',
                 reason, self.phase, self.generation, self.waiting is not None,
                 extra={'reason': reason, 'phase': self.phase, 'generation': self.generation,
                        'waiting': self.waiting is not None})
        self._restore_old()
        self._clear_race(reason)
        self._retire(self.pending, reason)
        self.pending = None
        self.waiting = None
        self.phase = None
        self.generation += 1
        self._status('idle')
        return True

    def stop(self):
        """Retire both players without restoring audio; reaping remains asynchronous."""
        self._stop('stop')

    def _stop(self, reason):
        self._pending_extractor_hint = None
        self._handoff_ack = None
        log.info('playback stopped reason=%s phase=%s generation=%d waiting=%s',
                 reason, self.phase or 'playing', self.generation, self.waiting is not None,
                 extra={'reason': reason, 'phase': self.phase or 'playing',
                        'generation': self.generation, 'waiting': self.waiting is not None})
        if self.phase == 'unmuting' and self.pending:
            self.pending.kill_group()
        self.restore_after = None
        self.restore_player = None
        self._clear_race(reason)
        self._retire(self.pending, reason)
        self._retire(self.current, reason)
        self.pending = self.current = None
        self.waiting = None
        self.phase = None
        self.generation += 1
        self.update()

    def _log_playback_hint(self, player, event, role, transport=None):
        classification = event.get('classification')
        if isinstance(classification, str) and classification in PLAYBACK_LOG_CLASSES:
            log.warning('mpv log hint classification=%s role=%s transport=%s generation=%d',
                        classification, role, transport, self.generation,
                        extra={'playback_log_class': classification, 'role': role,
                               'transport': transport, 'generation': self.generation,
                               'worker_pid': player.process.pid})

    def _drain_timeout_hints(self, player, role, transport=None):
        # Preserve the deadline while giving already queued hints one bounded drain.
        error_event = None
        try:
            for event in player.events():
                if event.get('kind') == 'error' and error_event is None:
                    error_event = event
                elif event.get('kind') == 'playback_log_diagnostic':
                    self._log_playback_hint(player, event, role, transport)
                elif event.get('kind') == 'extractor_diagnostic':
                    classification = event.get('classification')
                    if isinstance(classification, str) and classification in EXTRACTOR_CLASSES:
                        log.warning('extractor log hint classification=%s role=%s transport=%s generation=%d',
                                    classification, role, transport, self.generation,
                                    extra={'extractor_class': classification, 'role': role,
                                           'transport': transport, 'generation': self.generation,
                                           'worker_pid': player.process.pid})
        except (OSError, ValueError, KeyError):
            pass
        return error_event

    def _diagnose_failure(self, category, *, player=None, event=None):
        phase = self.phase or 'playing'
        if self.waiting is not None:
            phase = ('waiting_capacity' if len(self.retired) + bool(self.current) >= self.max_processes
                     else 'waiting_restore' if self.restore_after or self.restore_player else 'loading')
        duration = max(0.0, time.monotonic() - self.started_at) if self.started_at is not None else 0.0
        active = len(self.retired) + bool(self.current) + bool(self.pending) + len(self.race_players)
        event = event if isinstance(event, dict) else {}
        # Only fixed labels and bounded integer fields from the worker enter logs.
        kind = event.get('error_kind')
        kind = kind if kind in ('async', 'end_file') else None
        def number(value):
            return value if type(value) is int and -(2**63) <= value < 2**63 else None
        reason = number(event.get('mpv_reason')) if kind == 'end_file' else None
        error = number(event.get('mpv_error')) if kind else None
        event_id = number(event.get('mpv_event_id')) if kind == 'async' else None
        request = number(event.get('request')) if kind == 'async' else None
        returncode = getattr(player, 'exit_code', None) if player is not None else None
        returncode = number(returncode)
        native_stage = event.get('native_stage')
        native_stage = native_stage if isinstance(native_stage, str) and native_stage in ('create_window', 'initialize_mpv') else None
        x11_error = event.get('x11_error')
        x11_error = x11_error if type(x11_error) is int and 0 <= x11_error <= 255 and native_stage else None
        role = ('pending' if player is not None and player is self.pending
                else 'current' if player is not None and player is self.current
                else 'candidate' if player is not None and any(player is entry[0] for entry in self.race_players.values())
                else None)
        log.warning('player failure category=%s phase=%s duration_seconds=%.3f capacity=%d/%d role=%s error_kind=%s mpv_reason=%s mpv_error=%s mpv_event_id=%s request=%s returncode=%s native_stage=%s x11_error=%s',
                    category, phase, duration, active, self.max_processes, role, kind, reason, error, event_id, request, returncode, native_stage, x11_error,
                    extra={'category': category, 'phase': phase, 'duration_seconds': duration,
                           'capacity_used': active, 'capacity_max': self.max_processes, 'role': role,
                           'error_kind': kind, 'mpv_reason': reason, 'mpv_error': error,
                           'mpv_event_id': event_id, 'request': request, 'returncode': returncode,
                           'native_stage': native_stage, 'x11_error': x11_error,
                           'generation': self.generation})

    def _fail(self, state, detail=None, *, category='handoff_failure', player=None, event=None):
        self._handoff_ack = None
        self._diagnose_failure(category, player=player, event=event)
        candidate = self._pending_extractor_hint
        self.extractor_hint = (candidate[1] if category == 'worker_error' and player is not None
                               and player is self.pending and candidate is not None
                               and candidate[0] is player else None)
        self._pending_extractor_hint = None
        if self.preserve_current_on_failure:
            self._restore_old()
            self._retire(self.pending, category)
            self.pending = None
            self.waiting = None
            self.phase = None
            self.generation += 1
        else:
            self._stop(category)
        self._status(state, detail)

    def _update_dynamic_size(self):
        players = [self.current, self.pending] + [p for p, _ in self.race_players.values()]
        if (not self.isVisible() or not (self.dynamic_resize
                or (self.waiting is not None and self._waiting_dynamic)
                or (self.race_options is not None and self._race_dynamic)
                or any(p is not None and p.dynamic is True for p in players))):
            return
        ratio = self.devicePixelRatioF()
        width, height = max(1, round(self.width() * ratio)), max(1, round(self.height() * ratio))
        resolution = self._resolution_for(self.current)
        cap = self._auto_cap if resolution in AUTO_MODES else RENDER_HEIGHTS[resolution]
        scale = min(1.0, MAX_DIMENSION / width, MAX_DIMENSION / height,
                    math.sqrt(MAX_PIXELS / (width * height)),
                    cap / height if cap is not None else 1.0)
        dimensions = (max(1, int(width * scale)), max(1, int(height * scale)))
        if getattr(self.current, '_render_mode', None) == 'software_low':
            dimensions = self._cap_size(dimensions, 720)
        now = time.monotonic()
        if dimensions != self._size_observed:
            self._size_observed, self._size_changed_at = dimensions, now
            return
        if now - self._size_changed_at < 0.1:
            return
        if dimensions != self.frame_size:
            self.frame_size = dimensions
            self._reset_auto_observation()

        def size_for(mode, is_current=False):
            if mode not in ('software', 'software_low') or is_current:
                size = dimensions
            else:
                size = self._initial_size(dimensions, True, mode)
            return self._cap_size(size, 720) if mode == 'software_low' else size

        if self.waiting is not None and self._waiting_dynamic:
            path, offset, loop, _, height = self.waiting
            self.waiting = (path, offset, loop, size_for(self._waiting_mode), height)
        if self.race_options is not None and self._race_dynamic:
            path, timeout, _, height = self.race_options
            self.race_options = (path, timeout, size_for(self._race_mode), height)
        for player in players:
            if player is not None and player.dynamic is True:
                size = size_for(getattr(player, '_render_mode', None), player is self.current)
                if getattr(player, 'resize_wanted', None) != size:
                    player.request_resize(size)

    def _tick(self):
        self._sync_metrics_player()
        self._update_dynamic_size()

        reaped = [p for p in self.retired if p.reap()]
        self.retired = [p for p in self.retired if p not in reaped]
        if self.restore_after and self.restore_after[0] in reaped:
            _, old = self.restore_after
            self.restore_after = None
            self._unmute_old(old)
        if self.closed:
            if not self.retired and not self._shutdown_emitted:
                self._shutdown_emitted = True
                self.timer.stop()
                self.shutdown_finished.emit()
            return
        if self.phase and self.phase != 'race' and time.monotonic() >= self.deadline:
            player = self.pending
            event = self._drain_timeout_hints(player, 'pending') if player is not None else None
            self._fail('timeout', category='timeout', player=player, event=event)
        if self.restore_player is not None and self.restore_player is not self.current:
            self.restore_player = None
        if self.waiting is not None and not self.restore_after and not self.restore_player and len(self.retired) + bool(self.current) < self.max_processes:
            (path, start_offset, loop, frame_size, youtube_max_height), self.waiting = self.waiting, None
            self._single_options = (path, start_offset, loop, frame_size, youtube_max_height)
            try:
                options = {'youtube_max_height': youtube_max_height} if youtube_max_height else {}
                try:
                    options.update(self._player_render_options(self._waiting_mode))
                except (AttributeError, OSError, RuntimeError, TypeError, ValueError):
                    if self._fallback_single():
                        self._diagnose_failure('native_host_failure')
                        return
                    raise
                self.pending = Player(path, self.audio, frame_size, start_offset=start_offset,
                                      loop=loop, volume=self.volume, **options)
                self.pending.dynamic = self._waiting_dynamic
                self.pending._render_mode = self._waiting_mode

            except (AttributeError, OSError, ValueError, TypeError, RuntimeError) as exc:
                self._fail('error', str(exc), category='startup_failure')
        if self.phase == 'race':
            self._tick_race()
        blocked_players = []
        for player in (self.current, self.pending):
            if not player or (player is not self.current and player is not self.pending):
                continue
            try:
                exited_before_drain = player.exited() is True
                events = list(player.events())
                exited_now = exited_before_drain or player.exited() is True
                frame_available = player.frame_pending is True
                for event in events:
                    kind = event['kind']
                    if kind in ('native_window', 'native_ready') and _native_player(player):
                        if not exited_now:
                            self._native_event(player, event)
                    elif kind == 'frame' and not _native_player(player):
                        if self._metrics_started is not None and player is self.current:
                            self._render_metrics['frame_notifications'] += 1
                            if player.loaded and frame_available:
                                self._render_metrics['coalesced_notifications'] += 1
                        if player.loaded:
                            frame_available = True
                    elif kind == 'buffering' and 'active' in event and (event['active'] is None or type(event['active']) is bool):
                        changed = getattr(player, 'buffering', None) is not event['active']
                        player.buffering = event['active']
                        if player is self.current and (changed or event.get('interrupted') is True):
                            if self._metrics_enabled:
                                self._reset_render_metrics()
                            else:
                                self._source_expected = None
                                self._source_sent_at = None
                                self._source_next = 0.0
                                self._source_fps = self._source_at = None
                                self._hwdec_current = self._hwdec_at = None
                                self._reset_auto_observation()
                    elif kind == 'loaded':
                        player.loaded = True
                        player.audio_codec = event.get('audio_codec')
                        player.mute = event.get('mute')
                        player.volume = event.get('volume')
                        role = 'pending' if player is self.pending else 'current'
                        _log_player_loaded(player, event, role, self.generation)
                        if player is self.pending and player.mute != 'yes':
                            self._fail('error', 'incoming player did not start muted')
                            break
                    elif kind == 'extractor_diagnostic':
                        classification = event.get('classification')
                        if isinstance(classification, str) and classification in EXTRACTOR_CLASSES:
                            role = 'pending' if player is self.pending else 'current'
                            if player is self.pending:
                                self._pending_extractor_hint = (player, classification)
                            log.warning('extractor diagnostic classification=%s role=%s generation=%d',
                                        classification, role, self.generation,
                                        extra={'extractor_class': classification, 'role': role,
                                               'generation': self.generation, 'worker_pid': player.process.pid})
                    elif kind == 'playback_log_diagnostic':
                        role = 'pending' if player is self.pending else 'current'
                        self._log_playback_hint(player, event, role)
                    elif kind == 'error':
                        if player is self.pending:
                            if (_native_fallback_error(player, event)
                                    and self._waiting_mode == 'auto' and self._single_options is not None
                                    and self.phase == 'loading'):
                                self._diagnose_failure('worker_error', player=player, event=event)
                                if self._fallback_single():
                                    break
                            self._fail('error', event.get('detail'), category='worker_error', player=player, event=event)
                        elif player is self.current:
                            self._diagnose_failure('worker_error', player=player, event=event)
                            self._retire(player, 'worker_error')
                            self.current = None
                            if not self.phase:
                                self._status('error', event.get('detail'))
                        break
                    elif kind == 'volume_ack':
                        player.volume = event.get('volume')
                        player.volume_inflight = False
                        log.info('volume acknowledged pid=%s', player.process.pid)

                    elif kind == 'render_stats':
                        if (player is self.current and self._source_expected is not None
                                and event.get('request') == self._source_expected):
                            now = time.monotonic()
                            sent_at = self._source_sent_at
                            self._source_expected = self._source_sent_at = None
                            # The worker may have replied while the GUI was stalled.
                            if sent_at is None or now - sent_at > 2.0:
                                continue
                            value = event.get('source_fps')
                            if self._source_at is not None and now - self._source_at > 2.0:
                                self._reset_auto_observation()
                            # Ignore pathological rates rather than letting an invalid
                            # estimate drive resizing or overflow ratio calculations.
                            self._source_fps = (float(value) if type(value) in (int, float)
                                                and 0.1 <= value <= 240.0 else None)
                            self._source_at = sent_at if self._source_fps is not None else None
                            hwdec = event.get('hwdec_current')
                            self._hwdec_current = (hwdec if isinstance(hwdec, str)
                                                   and re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', hwdec, flags=re.ASCII)
                                                   else None)
                            self._hwdec_at = sent_at if self._hwdec_current is not None else None
                            if self._source_fps is None:
                                self._reset_auto_observation()
                    elif kind == 'mute_ack':
                        player.mute = event.get('mute')
                        log.info('mute acknowledged pid=%s', player.process.pid)
                        if (not exited_now
                                and ((player is self.current and self.phase == 'muting')
                                     or (player is self.pending and self.phase == 'unmuting'))
                                and event['request'] == self.handoff_mute_request):
                            self._handoff_ack = (player, event['request'], player.mute)
                # An exit observed after draining may have raced with an empty
                # read. Only an empty post-exit drain proves the queue is clear.
                if not player.retiring and exited_now:
                    blocked_players.append(player)
                    if exited_before_drain and len(events) < MAX_EVENTS_PER_TICK:
                        if player is self.pending:
                            self._fail('error', 'player exited', category='worker_exit', player=player)
                        elif player is self.current:
                            self._diagnose_failure('worker_exit', player=player)
                            self._retire(player, 'worker_exit')
                            self.current = None
                            if not self.phase:
                                self._status('error', 'player exited')
                    continue
                if not player.retiring and len(events) >= MAX_EVENTS_PER_TICK:
                    blocked_players.append(player)
                    player.frame_pending = frame_available
                    continue
                if not player.retiring:
                    # Also updates placement after DPR changes without a resize.
                    if _native_player(player):
                        self._native_place(player, player is self.current)
                    self._flush_volume(player)
                    if player.dynamic is True:
                        player.flush_resize()

                    self._request_render_stats(player)
                if frame_available and not player.retiring:
                    image = player.frame()
                    player.frame_pending = image is None
                    if image is not None:
                        if player is self.current and getattr(player, 'buffering', False) is not True:
                            now = time.monotonic()
                            if self._last_copy_at is not None and now - self._last_copy_at > 1.0:
                                self._reset_auto_observation()
                            self._last_copy_at = now
                            if self._auto_started is not None:
                                self._copy_times.append(now)
                        if self._metrics_started is not None and player is self.current:
                            self._render_metrics['gui_acquired_frames'] += 1
                        player.has_frame = True
                        if player is self.current:
                            self.frame_changed.emit(image)
                            self.update()

            except (OSError, ValueError, KeyError) as exc:
                if player is self.pending:
                    self._fail('error', str(exc), category='worker_communication', player=player)
                elif player is self.current:
                    self._diagnose_failure('worker_communication', player=player)
                    self._retire(player, 'worker_communication')
                    self.current = None
                    if not self.phase:
                        self._status('error', str(exc))
        # A full batch may hide an error behind a readiness or mute reply.
        # Retain only the matching reply until both participants are caught up.
        if self._handoff_ack is not None and self.current not in blocked_players and self.pending not in blocked_players:
            player, request, mute = self._handoff_ack
            self._handoff_ack = None
            try:
                if request == self.handoff_mute_request and player is self.current and self.phase == 'muting':
                    if mute != 'yes':
                        self._fail('error', 'previous player did not mute')
                    elif self.pending is None:
                        self._fail('error', 'incoming player disappeared')
                    else:
                        self.phase = 'ready_unmute'
                elif request == self.handoff_mute_request and player is self.pending and self.phase == 'unmuting':
                    if mute != 'no':
                        self._fail('error', 'incoming player did not unmute')
                    else:
                        self._pending_extractor_hint = None
                        if _native_player(player) and player.native_window is not None:
                            x11 = self._native_x11
                            if x11 is None:
                                raise OSError('native X11 connection is unavailable')
                            self._native_place(player, True)
                            x11.raise_window(player.native_window)
                        old, self.current, self.pending = self.current, self.pending, None
                        self._sync_metrics_player()
                        self._retire(old, 'handoff_complete', role='current')
                        self.phase = None
                        self._status('loaded')
                        if self.current and self.current.image:
                            self.frame_changed.emit(self.current.image)
                        self.update()
            except (OSError, ValueError, KeyError) as exc:
                self._fail('error', str(exc), category='worker_communication', player=player)
        if self.current is not None and self.current in blocked_players:
            # Unread buffering transitions can invalidate the entire interval.
            self._reset_auto_observation()
        else:
            self._update_auto(time.monotonic())
        if (self.phase == 'loading' and self.pending and self.pending not in blocked_players
                and self.current not in blocked_players and self.pending.loaded and self.pending.has_frame):
            try:
                if self.current:
                    self.handoff_mute_request = self._send_mute(self.current, True)
                    self.phase = 'muting'
                else:
                    self.phase = 'ready_unmute'
            except BlockingIOError:
                pass
            except OSError as exc:
                self._fail('error', str(exc), category='worker_communication')
        if self.restore_player and self.restore_player is self.current and self.restore_player not in blocked_players:
            self._unmute_old(self.restore_player)
        if (self.phase == 'ready_unmute' and self.pending and self.pending not in blocked_players
                and self.current not in blocked_players and self.pending.volume_sent == self.volume):
            try:
                self.handoff_mute_request = self._send_mute(self.pending, False)
                self.phase = 'unmuting'
            except BlockingIOError:
                pass
            except OSError as exc:
                self._fail('error', str(exc), category='worker_communication')

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for player in [self.current, self.pending] + [p for p, _ in self.race_players.values()]:
            if player is not None:
                try:
                    self._native_place(player, player is self.current)
                except OSError:
                    log.warning('could not resize native window', exc_info=True)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor('black'))
        if self.current and self.current.image:
            image = self.current.image
            size = image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            x, y = (self.width() - size.width()) // 2, (self.height() - size.height()) // 2
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(QRect(x, y, size.width(), size.height()), image)

    def shutdown(self):
        if self.closed:
            return
        self.closed = True
        self._stop('shutdown')
        if self._native_x11 is not None:
            self._native_x11.close()
            self._native_x11 = None

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)
