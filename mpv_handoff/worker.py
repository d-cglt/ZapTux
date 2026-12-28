"""One disposable libmpv core. This module is launched only as a subprocess."""
import contextlib
import ctypes as C
import fcntl
import json
import locale
import logging
import math
import mmap
import os
import re
import socket
import struct
import sys
import threading
import time
from collections import deque
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from mpv_handoff.diagnostics import classify_extractor_log, classify_playback_log
from mpv_handoff.frame_config import FRAME_HEADER, FRAME_STORAGE, frame_dimensions
from mpv_handoff.streamlink_producer import Producer
from prototype.mpv_binding import (
    EndFile,
    Event,
    Mpv,
    MpvError,
    RenderParam,
    StartFile,
    UpdateCallback,
    _bind,
)

logger = logging.getLogger('zaptux.mpv_worker')


def validate_volume(value):
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= 100:
        raise ValueError('volume must be an integer between 0 and 100')


def validate_youtube_max_height(value):
    if isinstance(value, bool) or not isinstance(value, int) or value not in (0, 144, 240, 360, 480, 720, 1080, 1440, 2160):
        raise ValueError('youtube_max_height must be 0, 144, 240, 360, 480, 720, 1080, 1440, or 2160')


class LogMessage(C.Structure):
    _fields_ = [('prefix', C.c_char_p), ('level', C.c_char_p),
                ('text', C.c_char_p), ('log_level', C.c_int)]


class EventProperty(C.Structure):
    _fields_ = [('name', C.c_char_p), ('format', C.c_int), ('data', C.c_void_p)]


class Core(Mpv):
    def __init__(self, audio, start_offset: object = 0, loop=False, volume=100, *, youtube_max_height: object = 0, native_window=None, render_backend=None):
        if isinstance(start_offset, bool) or not isinstance(start_offset, (int, float)) or not math.isfinite(start_offset) or start_offset < 0:
            raise ValueError('start_offset must be finite and non-negative')
        if not isinstance(loop, bool):
            raise TypeError('loop must be a bool')
        validate_volume(volume)
        validate_youtube_max_height(youtube_max_height)
        import ctypes.util
        locale.setlocale(locale.LC_NUMERIC, 'C')
        path = os.environ.get('ZAPTUX_LIBMPV') or ctypes.util.find_library('mpv')
        if not path:
            raise MpvError('libmpv not found')
        self.lib = C.CDLL(path)
        ptr = C.c_void_p
        self._create = _bind(self.lib, 'mpv_create', ptr)
        self._initialize = _bind(self.lib, 'mpv_initialize', C.c_int, ptr)
        self._set_option = _bind(self.lib, 'mpv_set_option_string', C.c_int, ptr, C.c_char_p, C.c_char_p)
        self._command_async = _bind(self.lib, 'mpv_command_async', C.c_int, ptr, C.c_uint64, C.POINTER(C.c_char_p))
        self._set_property_async = _bind(self.lib, 'mpv_set_property_async', C.c_int, ptr, C.c_uint64, C.c_char_p, C.c_int, ptr)
        self._set_property_string = _bind(self.lib, 'mpv_set_property_string', C.c_int, ptr, C.c_char_p, C.c_char_p)
        self._wait_event = _bind(self.lib, 'mpv_wait_event', C.POINTER(Event), ptr, C.c_double)
        self._request_logs = _bind(self.lib, 'mpv_request_log_messages', C.c_int, ptr, C.c_char_p)
        self._get_property_string = _bind(self.lib, 'mpv_get_property_string', ptr, ptr, C.c_char_p)
        try:
            self._observe_property = _bind(self.lib, 'mpv_observe_property', C.c_int, ptr, C.c_uint64, C.c_char_p, C.c_int)
        except AttributeError:
            self._observe_property = None
        self._free = _bind(self.lib, 'mpv_free', None, ptr)
        self._error = _bind(self.lib, 'mpv_error_string', C.c_char_p, C.c_int)
        self._destroy = _bind(self.lib, 'mpv_terminate_destroy', None, ptr)
        self._render_create = _bind(self.lib, 'mpv_render_context_create', C.c_int, C.POINTER(ptr), ptr, C.POINTER(RenderParam))
        self._render_callback = _bind(self.lib, 'mpv_render_context_set_update_callback', None, ptr, ptr, ptr)
        self._render = _bind(self.lib, 'mpv_render_context_render', C.c_int, ptr, C.POINTER(RenderParam))
        self._render_free = _bind(self.lib, 'mpv_render_context_free', None, ptr)
        self.handle = self._create()
        self.render_context = ptr()
        if not self.handle:
            raise MpvError('mpv_create failed')
        try:
            for key, value in ((b'vo', b'gpu' if native_window is not None else b'libmpv'), (b'terminal', b'no'),
                               (b'config', b'no'), (b'osc', b'no'),
                               (b'osd-level', b'0'), (b'mute', b'yes'),
                               (b'ytdl', b'yes'), (b'tls-verify', b'yes')):
                self.check(self._set_option(self.handle, key, value))
            if native_window is not None:
                for key, value in ((b'wid', str(native_window).encode('ascii')),
                                   (b'gpu-api', b'opengl'), (b'gpu-context', b'x11egl'),
                                   (b'hwdec', b'auto-copy')):
                    self.check(self._set_option(self.handle, key, value))
            elif render_backend == 'software':
                self.check(self._set_option(self.handle, b'hwdec', b'no'))
            elif os.environ.get('ZAPTUX_GL_WORKER') == '1':
                # Copy-back decoders also work if EGL initialization falls back to sw.
                hwdec = os.environ.get('ZAPTUX_HWDEC', 'auto-copy')
                if hwdec not in ('no', 'auto-copy'):
                    logger.warning('mpv worker: invalid hwdec override; using software decoding')
                    hwdec = 'no'
                if self._set_option(self.handle, b'hwdec', hwdec.encode('ascii')) < 0:
                    logger.warning('mpv worker: hwdec option rejected; using mpv default')
            # mpv's TLS backend may not consume OpenSSL's environment variable.
            # Forward the launcher's (or administrator's) file without replacing it.
            ca_file = os.environ.get('SSL_CERT_FILE')
            if ca_file:
                self.check(self._set_option(self.handle, b'tls-ca-file', os.fsencode(ca_file)))
            self.check(self._set_option(self.handle, b'volume', str(volume).encode('ascii')))
            if youtube_max_height:
                sort = f'format-sort=height~{youtube_max_height},format-sort-force='.encode('ascii')
                self.check(self._set_option(self.handle, b'ytdl-raw-options', sort))
                self.check(self._set_option(self.handle, b'ytdl-format',
                                            b'bestvideo*+bestaudio/best/bestvideo*'))
            if start_offset:
                self.check(self._set_option(self.handle, b'start', str(start_offset).encode('ascii')))
            if loop:
                self.check(self._set_option(self.handle, b'loop-file', b'inf'))
            if audio != 'auto':
                self.check(self._set_option(self.handle, b'ao', audio.encode()))
            self.check(self._initialize(self.handle))
            # Optional diagnostics must not make playback depend on log subscription.
            self._request_logs(self.handle, b'error')
            if self._observe_property is not None:
                self._observe_property(self.handle, 0, b'paused-for-cache', 3)
        except Exception:
            self._destroy(self.handle)
            self.handle = None
            raise

    def poll_event(self):
        if not self.handle:
            return None
        event = self._wait_event(self.handle, 0).contents
        if not event.event_id:
            return None
        result = {'id': event.event_id, 'error': event.error, 'request_id': event.reply_userdata}
        if event.event_id == 2 and event.data:
            message = C.cast(event.data, C.POINTER(LogMessage)).contents
            result['extractor_class'] = classify_extractor_log(message.prefix, message.text)
            result['playback_log_class'] = classify_playback_log(message.prefix, message.text)
        elif event.event_id == 22 and event.data:
            prop = C.cast(event.data, C.POINTER(EventProperty)).contents
            if prop.name == b'paused-for-cache':
                result['buffering'] = (bool(C.cast(prop.data, C.POINTER(C.c_int)).contents.value)
                                       if prop.format == 3 and prop.data else None)
        elif event.event_id == 6 and event.data:
            result['entry_id'] = C.cast(event.data, C.POINTER(StartFile)).contents.playlist_entry_id
        elif event.event_id == 7 and event.data:
            end = C.cast(event.data, C.POINTER(EndFile)).contents
            result.update(entry_id=end.playlist_entry_id, reason=end.reason, file_error=end.error,
                          insert_id=end.playlist_insert_id, insert_count=end.playlist_insert_num_entries)
        return result

    def property_string(self, name):
        value = self._get_property_string(self.handle, name)
        if not value:
            return None
        try:
            return C.string_at(value).decode('utf-8', 'replace')
        finally:
            self._free(value)

    def set_volume(self, value):
        validate_volume(value)
        self.check(self._set_property_string(self.handle, b'volume', str(value).encode('ascii')))

    def mute(self, value, request):
        flag = C.c_int(int(value))
        self.check(self._set_property_async(self.handle, request, b'mute', 3, C.byref(flag)))


def source_fps(core):
    """Prefer the nominal source rate; fall back to mpv's measured filter rate.

    The estimate can vary with timestamps, so use it only if container metadata
    is unavailable or invalid. Neither rate measures display presentation.
    """
    for name in (b'container-fps', b'estimated-vf-fps'):
        try:
            value = float(core.property_string(name))
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(value) and 0.1 <= value <= 240.0:
            return value
    return None


def selected_hwdec(core):
    """Return a bounded mpv decoder method, never arbitrary property text."""
    value = core.property_string(b'hwdec-current')
    if not isinstance(value, str):
        return None
    value = value.strip().lower()
    return value if re.fullmatch(r'[a-z0-9][a-z0-9_-]{0,63}', value, flags=re.ASCII) else None


def send_render_stats(send, core, request):
    try:
        send('render_stats', request=request, source_fps=source_fps(core),
             hwdec_current=selected_hwdec(core))
    except BlockingIOError:
        pass  # Optional metrics must not delay worker commands or events.


def native_playback_ready(core):
    """A playback-progress heuristic, not evidence of a presented video frame."""
    if not core.property_string(b'video-out-params') or not core.property_string(b'current-vo'):
        return False
    try:
        position = float(core.property_string(b'time-pos'))
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(position) and position > 0


def error_event(core, event):
    if event['id'] == 7:
        return {'detail': core.error_string(event['file_error']) if event.get('reason') == 4 else 'playback ended',
                'error_kind': 'end_file', 'mpv_reason': event.get('reason'), 'mpv_error': event.get('file_error')}
    return {'detail': core.error_string(event['error']), 'request': event['request_id'],
            'error_kind': 'async', 'mpv_event_id': event['id'], 'mpv_error': event['error']}


class EventQueueOverflow(RuntimeError):
    pass


class EventDelivery:
    """Serialize both senders; retain critical packets in a bounded FIFO.

    Overflow terminates playback explicitly rather than silently losing a reply.
    Optional packets cannot pass queued critical packets. Frame notifications
    wait for loaded and any observed, unsent buffering state.
    """
    LIMIT = 128
    MAX_PACKET = 4096  # GUI receives one SOCK_SEQPACKET message into 4096 bytes.
    CRITICAL = frozenset(('native_window', 'loaded', 'native_ready', 'volume_ack', 'mute_ack', 'error'))
    OVERFLOW = b'{"kind":"error","detail":"worker event queue overflow"}'

    def __init__(self, sock):
        self.sock = sock
        self.lock = threading.Lock()
        self.pending = deque()
        self.loaded = False
        self.overflow = False
        self.buffering_pending = False
        self.buffering = None
        self.buffering_interrupted = False

    def update_buffering(self, active):
        with self.lock:
            if self.buffering_pending and self.buffering is not active:
                self.buffering_interrupted = True
            self.buffering = active
            self.buffering_pending = True

    def _flush(self):
        while self.pending:
            try:
                self.sock.send(self.pending[0])
            except BlockingIOError:
                return
            self.pending.popleft()
        if self.overflow:
            try:
                self.sock.send(self.OVERFLOW)
            except BlockingIOError:
                return
            self.overflow = False
        if self.buffering_pending:
            values = {'kind': 'buffering', 'active': self.buffering}
            if self.buffering_interrupted:
                values['interrupted'] = True
            try:
                self.sock.send(json.dumps(values).encode())
            except BlockingIOError:
                return
            self.buffering_pending = False
            self.buffering_interrupted = False

    def flush(self):
        with self.lock:
            self._flush()
            return not self.pending and not self.overflow

    def send(self, kind, **values):
        packet = json.dumps(dict(kind=kind, **values)).encode()
        with self.lock:
            if kind in self.CRITICAL:
                if self.overflow or len(self.pending) >= self.LIMIT or len(packet) > self.MAX_PACKET:
                    self.overflow = True
                    raise EventQueueOverflow('worker event queue overflow')
                self.pending.append(packet)
                if kind == 'loaded':
                    self.loaded = True
                self._flush()
            else:
                if (len(packet) > self.MAX_PACKET or self.pending or self.overflow or
                        (kind == 'frame' and (not self.loaded or self.buffering_pending))):
                    raise BlockingIOError()
                self.sock.send(packet)


def run(fd, frame_fd):
    sock = socket.socket(fileno=fd)
    packet = sock.recv(32769)
    if not packet or len(packet) > 32768:
        raise ValueError('invalid startup packet')
    startup = json.loads(packet)
    source, audio = startup['source'], startup['audio']
    start_offset = startup.get('start_offset', 0)
    loop = startup.get('loop', False)
    volume = startup.get('volume', 100)
    youtube_max_height = startup.get('youtube_max_height', 0)
    transport = startup.get('transport', 'direct')
    native_parent = startup.get('native_parent')
    render_backend = startup.get('render_backend')
    width, height = frame_dimensions(startup['frame_size'])
    frame_bytes = width * height * 4
    if not isinstance(source, str) or not isinstance(audio, str):
        raise TypeError('invalid startup settings')
    sock.setblocking(False)
    frame_fd = os.open(f'/proc/self/fd/{frame_fd}', os.O_RDWR)
    storage_size = os.fstat(frame_fd).st_size
    # Accept the original fixed-size layout for older direct worker callers.
    legacy = storage_size == frame_bytes
    if not legacy and storage_size != FRAME_STORAGE:
        raise ValueError('frame storage size does not match dimensions')
    shared = mmap.mmap(frame_fd, storage_size)
    core = None
    producer = None
    native = None
    ready = threading.Event()
    changed = threading.Event()
    stopping = threading.Event()
    failures = []
    backend = None
    resize_lock = threading.Lock()
    requested_size: list[tuple[int, int] | None] = [None]

    delivery = EventDelivery(sock)
    send = delivery.send
    terminal = False
    stopped = False

    def render(core):
        nonlocal backend

        def backend_log(message):
            try:
                print(message, file=sys.stderr, flush=True)
            except OSError:
                pass

        def on_update(_):
            with resize_lock:
                changed.set()
        callback = UpdateCallback(on_update)
        gl = None
        unsafe_cleanup = False
        unsafe_renderer = None
        try:
            current_size = (width, height)
            if render_backend != 'software' and os.environ.get('ZAPTUX_GL_WORKER') == '1':
                from mpv_handoff.egl_renderer import (
                    EglCleanupError,
                    EglRenderer,
                    EglRendererError,
                )
                try:
                    gl = EglRenderer(core, current_size, lambda: on_update(None))
                except EglCleanupError as exc:
                    unsafe_renderer = exc.renderer
                    unsafe_cleanup = True
                    raise
                except (EglRendererError, MpvError):
                    # The constructor guarantees complete cleanup on these errors.
                    if core.render_context:
                        unsafe_cleanup = True
                        raise RuntimeError('EGL initialization left an attached renderer')
                    backend_log('mpv worker: EGL initialization failed; using software')
            if gl is None:
                api = C.create_string_buffer(b'sw')
                params = (RenderParam * 2)(RenderParam(1, C.cast(api, C.c_void_p)), RenderParam(0, None))
                core.check(core._render_create(C.byref(core.render_context), core.handle, params))
                core._render_callback(core.render_context, C.cast(callback, C.c_void_p), None)
            backend = 'x11-egl' if gl is not None else 'software'
            backend_log('mpv worker: render backend=' + backend)
            fmt = C.create_string_buffer(b'bgr0')
            def allocate(dimensions):
                w, h = dimensions
                size = (C.c_int * 2)(w, h)
                stride = C.c_size_t(w * 4)
                pixels = (C.c_ubyte * (w * h * 4))()
                rp = (RenderParam * 5)(RenderParam(17, C.cast(size, C.c_void_p)),
                                      RenderParam(18, C.cast(fmt, C.c_void_p)),
                                      RenderParam(19, C.cast(C.byref(stride), C.c_void_p)),
                                      RenderParam(20, C.cast(pixels, C.c_void_p)), RenderParam(0, None))
                return size, stride, pixels, rp
            # Keep the software parameter backing objects alive as long as rp is used.
            rp = None
            if gl is None:
                _size, _stride, pixels, rp = allocate(current_size)
            else:
                pixels = b''
            ready.set()
            notify_pending = False
            publish_pending = False
            while not stopping.is_set():
                if notify_pending:
                    try:
                        send('frame')
                        notify_pending = False
                    except BlockingIOError:
                        pass
                timeout = 0.005 if publish_pending else (0.02 if notify_pending else 0.1)
                updated = changed.wait(timeout)
                if stopping.is_set():
                    break
                if updated:
                    with resize_lock:
                        changed.clear()
                        target, requested_size[0] = requested_size[0], None
                    if target is not None and target != current_size:
                        if gl is None:
                            _size, _stride, pixels, rp = allocate(target)
                        else:
                            gl.resize(target)
                        current_size = target
                    if gl is None:
                        if rp is None:
                            raise RuntimeError('software render parameters are unavailable')
                        core.check(core._render(core.render_context, rp))
                    else:
                        # Render and publication share this thread; callbacks only wake it.
                        pixels = gl.render_view()
                    publish_pending = True
                if not publish_pending:
                    continue
                try:
                    fcntl.flock(frame_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                try:
                    if legacy:
                        shared[:] = pixels
                    else:
                        shared[FRAME_HEADER:FRAME_HEADER + len(pixels)] = pixels
                        shared[:FRAME_HEADER] = struct.pack('=II', *current_size)
                finally:
                    fcntl.flock(frame_fd, fcntl.LOCK_UN)
                publish_pending = False
                try:
                    send('frame')
                except BlockingIOError:
                    notify_pending = True  # Retry even if playback is paused.
                else:
                    notify_pending = False
        except BaseException as exc:  # Always wake the owner if the render thread fails.
            failures.append(str(exc))
            ready.set()
            with contextlib.suppress(BaseException):
                logging.getLogger('zaptux.worker').exception('mpv render thread failed')
        finally:
            if gl is not None:
                try:
                    gl.close()
                except BaseException as exc:
                    failures.append(f'EGL renderer cleanup failed: {exc}')
                    ready.set()
                    unsafe_cleanup = True
                    with contextlib.suppress(BaseException):
                        logging.getLogger('zaptux.worker').exception('EGL renderer cleanup failed')
            elif not unsafe_cleanup and core.render_context:
                core._render_callback(core.render_context, None, None)
                core._render_free(core.render_context)
                core.render_context = C.c_void_p()
            if unsafe_cleanup:
                # Preserve the core, callbacks and native context until the parent
                # escalates process termination; destroying them here is unsafe.
                def retain_until_terminated(_renderer):
                    threading.Event().wait()
                retain_until_terminated(unsafe_renderer if unsafe_renderer is not None else gl)

    thread = None
    native_stage = None
    try:
        validate_youtube_max_height(youtube_max_height)
        if 'render_backend' in startup and render_backend not in ('software', 'native'):
            raise ValueError('invalid render_backend')
        if render_backend == 'native' and 'native_parent' not in startup:
            raise ValueError('native render_backend requires native_parent')
        if transport not in ('direct', 'streamlink'):
            raise ValueError('invalid player transport')
        if transport == 'streamlink' and (start_offset or loop):
            raise ValueError('Streamlink transport does not support seeking or looping')
        options = {'youtube_max_height': youtube_max_height} if youtube_max_height else {}
        if render_backend == 'software':
            options['render_backend'] = 'software'
        if render_backend != 'software' and 'native_parent' in startup:
            if isinstance(native_parent, bool) or not isinstance(native_parent, int) or not 0 < native_parent <= 0xffffffff:
                raise ValueError('native_parent must be a positive X11 window ID')
            from mpv_handoff.native_x11 import NativeWindow
            native_stage = 'create_window'
            native = NativeWindow(native_parent, (width, height))
            native_stage = None
            send('native_window', window=native.window)
            options['native_window'] = native.window
            backend = 'native-x11'
            native_stage = 'initialize_mpv'
        core = Core(audio, start_offset, loop, volume, **options)
        native_stage = None
        if native is None:
            thread = threading.Thread(target=render, args=(core,), name='mpv-render')
            thread.start()
            ready.wait()
            if failures:
                raise MpvError(failures[0])
        if transport == 'streamlink':
            producer = Producer.start(source, max_height=youtube_max_height, worker_owned=True)
            source = f'fd://{producer.stream.fileno()}'
        core.load(source, 1)
        volume_reply = None

        extractor_classes = set()
        playback_log_classes = set()
        loaded = False
        native_ready_sent = False

        def report_classification(event):
            for field, kind, seen in (('extractor_class', 'extractor_diagnostic', extractor_classes),
                                      ('playback_log_class', 'playback_log_diagnostic', playback_log_classes)):
                classification = event.get(field)
                if classification and classification not in seen:
                    try:
                        send(kind, classification=classification)
                    except BlockingIOError:
                        pass  # Existing extractor diagnostics remain best effort.
                    else:
                        seen.add(classification)

        while True:
            delivery.flush()
            if failures:
                raise MpvError(failures[0])
            if native is not None and loaded and not native_ready_sent and native_playback_ready(core):
                try:
                    send('native_ready')
                except BlockingIOError:
                    pass
                else:
                    native_ready_sent = True

            if volume_reply is not None:
                send('volume_ack', volume=volume_reply[0])
                volume_reply = None
            try:
                packet = sock.recv(4096)
                if not packet:
                    stopped = True
                    break
                msg = json.loads(packet)
                if msg['kind'] == 'stop':
                    stopped = True
                    break
                if msg['kind'] == 'volume':
                    core.set_volume(msg['value'])
                    volume_reply = (core.property_string(b'volume'),)
                if msg['kind'] == 'mute':
                    core.mute(msg['value'], msg['request'])
                if msg['kind'] == 'render_stats':
                    send_render_stats(send, core, msg.get('request'))
                if msg['kind'] == 'resize':
                    target = frame_dimensions(msg['frame_size'])
                    if native is not None:
                        native.resize(target)
                    else:
                        if legacy:
                            raise ValueError('resize requires bounded frame storage')
                        with resize_lock:
                            requested_size[0] = target
                            changed.set()

            except BlockingIOError:
                pass
            event = core.poll_event()
            if event:
                if event['id'] == 2:
                    report_classification(event)
                elif event['id'] == 22 and 'buffering' in event:
                    delivery.update_buffering(event['buffering'])
                elif event['id'] == 8:
                    loaded = True
                    send('loaded', audio_codec=core.property_string(b'audio-codec'),
                         mute=core.property_string(b'mute'), volume=core.property_string(b'volume'),
                         backend=backend)
                elif event['id'] in (5, 4) and event['error'] < 0:
                    send('error', **error_event(core, event))
                elif event['id'] == 4:
                    send('mute_ack', request=event['request_id'], mute=core.property_string(b'mute'))
                elif event['id'] == 7:
                    # libmpv can deliver queued log messages after END_FILE.
                    # Drain without waiting or processing unrelated events: this
                    # worker was already going to exit at END_FILE.
                    for _ in range(64):
                        queued = core.poll_event()
                        if not queued:
                            break
                        if queued['id'] == 2:
                            report_classification(queued)
                    send('error', **error_event(core, event))
                    terminal = True
                    break
                elif event['id'] in (1, 24):
                    raise MpvError('libmpv shutdown or event queue overflow')
            else:
                time.sleep(0.005)
    except EventQueueOverflow:
        terminal = True
    except (MpvError, OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        terminal = True
        try:
            values: dict[str, str | int] = {'detail': str(exc)}
            if native_stage is not None:
                values['native_stage'] = native_stage
                match = re.fullmatch(r'X11 request failed \(error (\d{1,3})\)', str(exc))
                if match:
                    values['x11_error'] = int(match.group(1))
            send('error', **values)
        except (OSError, EventQueueOverflow):
            pass
    finally:
        if terminal and not stopped:
            # Give a congested GUI a bounded opportunity to receive the FIFO and
            # terminal error; stop or peer closure always ends this grace period.
            deadline = time.monotonic() + 0.25
            while time.monotonic() < deadline:
                try:
                    if delivery.flush():
                        break
                    packet = sock.recv(4096)
                    if not packet or json.loads(packet).get('kind') == 'stop':
                        break
                except BlockingIOError:
                    time.sleep(0.005)
                except (OSError, ValueError, TypeError):
                    break
        if producer:
            # Keep the pipe descriptor open for libmpv, but stop its writer first.
            # If it cannot be reaped, remain alive for the GUI's group escalation.
            while not producer.stop_worker(timeout=0.1):
                pass
        stopping.set()
        changed.set()
        if thread:
            thread.join()
        if core and core.handle:
            core._destroy(core.handle)
        if producer:
            producer.stream.close()
        if native:
            native.close()
        shared.close()
        os.close(frame_fd)
        sock.close()


if __name__ == '__main__':
    run(int(sys.argv[1]), int(sys.argv[2]))
