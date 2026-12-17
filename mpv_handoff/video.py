"""Experimental Qt widget backed by one disposable libmpv subprocess per load."""
import fcntl
import json
import logging
import math
import mmap
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path

from PySide6.QtCore import QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QWidget

if __package__:
    from .diagnostics import EXTRACTOR_CLASSES
    from .frame_config import DEFAULT_FRAME_SIZE, frame_dimensions
else:
    from diagnostics import EXTRACTOR_CLASSES
    from frame_config import DEFAULT_FRAME_SIZE, frame_dimensions

log = logging.getLogger('zaptux.audio')

MAX_START_PACKET = 32768


def validate_youtube_max_height(value):
    if isinstance(value, bool) or not isinstance(value, int) or value not in (0, 144, 240, 360, 480, 720, 1080, 1440, 2160):
        raise ValueError('youtube_max_height must be 0, 144, 240, 360, 480, 720, 1080, 1440, or 2160')


class Player:
    def __init__(self, source, audio, frame_size=DEFAULT_FRAME_SIZE, *, start_offset: object = 0, loop=False, volume=100, youtube_max_height: object = 0):
        self.width, self.height = frame_dimensions(frame_size)
        size = self.width * self.height * 4
        if isinstance(start_offset, bool) or not isinstance(start_offset, (int, float)) or not math.isfinite(start_offset) or start_offset < 0:
            raise ValueError('start_offset must be finite and non-negative')
        if not isinstance(loop, bool):
            raise TypeError('loop must be a bool')
        validate_youtube_max_height(youtube_max_height)
        startup = {'source': os.fsdecode(os.fspath(source)), 'audio': audio,
                   'frame_size': (self.width, self.height), 'start_offset': start_offset,
                   'loop': loop, 'volume': volume}
        if youtube_max_height:
            startup['youtube_max_height'] = youtube_max_height
        packet = json.dumps(startup).encode()
        if len(packet) > MAX_START_PACKET:
            raise ValueError('source and audio settings exceed the IPC size limit')
        with ExitStack() as cleanup:
            self.file = cleanup.enter_context(tempfile.TemporaryFile())
            self.file.truncate(size)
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
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.socket = parent
            self.resources = cleanup.pop_all()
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

    def send(self, kind, **values):
        self.socket.send(json.dumps(dict(kind=kind, **values)).encode())

    def events(self):
        for _ in range(64):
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
            with memoryview(self.memory) as pixels:
                image = QImage(pixels, self.width, self.height, self.width * 4,
                               QImage.Format.Format_RGB32).copy()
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

    def reap(self):
        if self.process.poll() is None and self.kill_at is not None and time.monotonic() >= self.kill_at:
            log.info('worker kill requested pid=%s reason=retirement_deadline', self.process.pid,
                     extra={'worker_pid': self.process.pid, 'reason': 'retirement_deadline'})
            try:
                os.killpg(self.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            self.kill_at = None
        if self.process.poll() is None:
            return False
        # Kill any descendants that outlived their leader, too.
        try:
            os.killpg(self.process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        log.info('worker exited pid=%s returncode=%s', self.process.pid, self.process.returncode,
                 extra={'worker_pid': self.process.pid, 'returncode': self.process.returncode})
        self.resources.close()
        return True


class VideoWidget(QWidget):
    """GUI-thread API for playback; extractor_hint is a best-effort per-load label."""
    status_changed = Signal(str, object)
    frame_changed = Signal(QImage)
    shutdown_finished = Signal()

    def __init__(self, parent=None, *, audio='auto', max_processes=3, frame_size=DEFAULT_FRAME_SIZE):
        super().__init__(parent)
        if not isinstance(max_processes, int) or isinstance(max_processes, bool) or max_processes < 2:
            raise ValueError('max_processes must be at least 2')
        self.audio, self.max_processes = audio, max_processes
        self.volume = 100
        self.frame_size = frame_dimensions(frame_size)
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
        self.deadline = 0
        self.started_at = None
        self.phase = None
        self.preserve_current_on_failure = False
        self.mute_request_id = 1
        self.handoff_mute_request = None
        self.closed = False

        self._shutdown_emitted = False
        self.timer = QTimer(self)
        self.timer.timeout.connect(self._tick)
        self.timer.start(15)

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
        frame_size = frame_dimensions(self.frame_size if frame_size is None else frame_size)
        path = os.fsdecode(os.fspath(path))
        self._cancel_pending('superseded')
        self.extractor_hint = None
        self._pending_extractor_hint = None
        self.generation += 1
        self.started_at = time.monotonic()
        self.deadline = self.started_at + timeout
        self.waiting = (path, start_offset, loop, frame_size, youtube_max_height)
        self.preserve_current_on_failure = preserve_current_on_failure
        self.phase = 'loading'
        self._status('loading')
        return self.generation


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

    def _retire(self, player, reason, *, role=None):
        if player:
            role = role or ('pending' if player is self.pending else 'current' if player is self.current else 'other')
            phase = self.phase or 'playing'
            log.info('player retiring pid=%s reason=%s role=%s phase=%s generation=%d',
                     player.process.pid, reason, role, phase, self.generation,
                     extra={'worker_pid': player.process.pid, 'reason': reason, 'role': role,
                            'phase': phase, 'generation': self.generation})
            player.retire()
            self.retired.append(player)

    def _send_mute(self, player, value):
        self.mute_request_id += 1
        player.send('mute', value=value, request=self.mute_request_id)
        return self.mute_request_id

    def _restore_old(self):
        if self.current and self.phase in ('muting', 'ready_unmute', 'unmuting'):
            if self.phase == 'unmuting' and self.pending:
                # The unmute may already have taken effect. Never restore the old
                # audio until that process is dead, even if its ack is delayed.
                try:
                    os.killpg(self.pending.process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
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
        log.info('load cancelled reason=%s phase=%s generation=%d waiting=%s',
                 reason, self.phase, self.generation, self.waiting is not None,
                 extra={'reason': reason, 'phase': self.phase, 'generation': self.generation,
                        'waiting': self.waiting is not None})
        self._restore_old()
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
        log.info('playback stopped reason=%s phase=%s generation=%d waiting=%s',
                 reason, self.phase or 'playing', self.generation, self.waiting is not None,
                 extra={'reason': reason, 'phase': self.phase or 'playing',
                        'generation': self.generation, 'waiting': self.waiting is not None})
        if self.phase == 'unmuting' and self.pending:
            try:
                os.killpg(self.pending.process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        self.restore_after = None
        self.restore_player = None
        self._retire(self.pending, reason)
        self._retire(self.current, reason)
        self.pending = self.current = None
        self.waiting = None
        self.phase = None
        self.generation += 1
        self.update()

    def _diagnose_failure(self, category, *, player=None, event=None):
        phase = self.phase or 'playing'
        if self.waiting is not None:
            phase = ('waiting_capacity' if len(self.retired) + bool(self.current) >= self.max_processes
                     else 'waiting_restore' if self.restore_after or self.restore_player else 'loading')
        duration = max(0.0, time.monotonic() - self.started_at) if self.started_at is not None else 0.0
        active = len(self.retired) + bool(self.current) + bool(self.pending)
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
        returncode = player.process.poll() if player is not None else None
        returncode = number(returncode)
        role = 'pending' if player is self.pending else 'current' if player is self.current else None
        log.warning('player failure category=%s phase=%s duration_seconds=%.3f capacity=%d/%d role=%s error_kind=%s mpv_reason=%s mpv_error=%s mpv_event_id=%s request=%s returncode=%s',
                    category, phase, duration, active, self.max_processes, role, kind, reason, error, event_id, request, returncode,
                    extra={'category': category, 'phase': phase, 'duration_seconds': duration,
                           'capacity_used': active, 'capacity_max': self.max_processes, 'role': role,
                           'error_kind': kind, 'mpv_reason': reason, 'mpv_error': error,
                           'mpv_event_id': event_id, 'request': request, 'returncode': returncode,
                           'generation': self.generation})

    def _fail(self, state, detail=None, *, category='handoff_failure', player=None, event=None):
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

    def _tick(self):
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
        if self.phase and time.monotonic() >= self.deadline:
            self._fail('timeout', category='timeout')
        if self.restore_player is not None and self.restore_player is not self.current:
            self.restore_player = None
        if self.waiting is not None and not self.restore_after and not self.restore_player and len(self.retired) + bool(self.current) < self.max_processes:
            (path, start_offset, loop, frame_size, youtube_max_height), self.waiting = self.waiting, None
            try:
                options = {'youtube_max_height': youtube_max_height} if youtube_max_height else {}
                self.pending = Player(path, self.audio, frame_size, start_offset=start_offset,
                                      loop=loop, volume=self.volume, **options)

            except (OSError, ValueError, TypeError, RuntimeError) as exc:
                self._fail('error', str(exc), category='startup_failure')
        for player in (self.current, self.pending):
            if not player or (player is not self.current and player is not self.pending):
                continue
            try:
                frame_available = False
                for event in player.events():
                    kind = event['kind']
                    if kind == 'frame':
                        if player.loaded:
                            frame_available = True
                    elif kind == 'loaded':
                        player.loaded = True
                        player.audio_codec = event.get('audio_codec')
                        player.mute = event.get('mute')
                        player.volume = event.get('volume')
                        log.info('player loaded pid=%s', player.process.pid)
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
                    elif kind == 'error':
                        if player is self.pending:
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
                    elif kind == 'mute_ack':
                        player.mute = event.get('mute')
                        log.info('mute acknowledged pid=%s', player.process.pid)
                        if player is self.current and self.phase == 'muting' and event['request'] == self.handoff_mute_request:
                            if player.mute != 'yes':
                                self._fail('error', 'previous player did not mute')
                                break
                            if self.pending is None:
                                self._fail('error', 'incoming player disappeared')
                                break
                            self.phase = 'ready_unmute'
                        elif player is self.pending and self.phase == 'unmuting' and event['request'] == self.handoff_mute_request:
                            if player.mute != 'no':
                                self._fail('error', 'incoming player did not unmute')
                                break
                            self._pending_extractor_hint = None
                            old, self.current, self.pending = self.current, self.pending, None
                            self._retire(old, 'handoff_complete', role='current')
                            self.phase = None
                            self._status('loaded')
                            if self.current and self.current.image:
                                self.frame_changed.emit(self.current.image)
                            self.update()
                if not player.retiring:
                    self._flush_volume(player)
                if frame_available and not player.retiring:
                    image = player.frame()
                    if image is not None:
                        player.has_frame = True
                        if player is self.current:
                            self.frame_changed.emit(image)
                            self.update()
                if player.process.poll() is not None and not player.retiring:
                    if player is self.pending:
                        self._fail('error', 'player exited', category='worker_exit', player=player)
                    elif player is self.current:
                        self._diagnose_failure('worker_exit', player=player)
                        self._retire(player, 'worker_exit')
                        self.current = None
                        if not self.phase:
                            self._status('error', 'player exited')
            except (OSError, ValueError, KeyError) as exc:
                if player is self.pending:
                    self._fail('error', str(exc), category='worker_communication', player=player)
                elif player is self.current:
                    self._diagnose_failure('worker_communication', player=player)
                    self._retire(player, 'worker_communication')
                    self.current = None
                    if not self.phase:
                        self._status('error', str(exc))
        if self.phase == 'loading' and self.pending and self.pending.loaded and self.pending.has_frame:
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
        if self.restore_player and self.restore_player is self.current:
            self._unmute_old(self.restore_player)
        if self.phase == 'ready_unmute' and self.pending and self.pending.volume_sent == self.volume:
            try:
                self.handoff_mute_request = self._send_mute(self.pending, False)
                self.phase = 'unmuting'
            except BlockingIOError:
                pass
            except OSError as exc:
                self._fail('error', str(exc), category='worker_communication')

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

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)
