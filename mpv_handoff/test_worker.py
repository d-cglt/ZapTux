import ctypes.util
import fcntl
import json
import os
import socket
import struct
import tempfile
import threading
import time
import unittest
from collections.abc import Callable
from unittest.mock import Mock, patch

import worker
from frame_config import (
    DEFAULT_FRAME_SIZE,
    FRAME_HEADER,
    FRAME_STORAGE,
    frame_dimensions,
)


class RenderStatsTests(unittest.TestCase):
    def test_container_rate_preferred(self):
        core = Mock()
        core.property_string.return_value = '29.97'
        self.assertEqual(worker.source_fps(core), 29.97)
        core.property_string.assert_called_once_with(b'container-fps')

    def test_fallback_and_invalid_rates(self):
        for invalid in (None, 'unavailable', '', '0', '-1', '0.099', '240.01', 'nan', 'inf', '-inf', '1e999'):
            with self.subTest(invalid=invalid):
                core = Mock()
                core.property_string.side_effect = [invalid, '23.976']
                self.assertEqual(worker.source_fps(core), 23.976)
                self.assertEqual([call.args[0] for call in core.property_string.call_args_list],
                                 [b'container-fps', b'estimated-vf-fps'])
                core.property_string.side_effect = [invalid, invalid]
                self.assertIsNone(worker.source_fps(core))

    def test_rate_bounds_are_inclusive(self):
        for rate in ('0.1', '240'):
            core = Mock()
            core.property_string.return_value = rate
            self.assertEqual(worker.source_fps(core), float(rate))
            core.property_string.assert_called_once_with(b'container-fps')

    def test_selected_decoder_normalization_and_privacy(self):
        core = Mock()
        for raw, expected in [(' NO ', 'no'), ('VAAPI-Copy', 'vaapi-copy'),
                              ('cuda', 'cuda'), ('d3d11va_copy', 'd3d11va_copy'),
                              (None, None), ('', None), ('https://example.com/secret', None),
                              ('vaapi\nsecret', None), ('a' * 65, None), (123, None)]:
            with self.subTest(raw=raw):
                core.property_string.return_value = raw
                self.assertEqual(worker.selected_hwdec(core), expected)
                core.property_string.assert_called_with(b'hwdec-current')

    def test_reply_and_backpressure(self):
        core = Mock()
        core.property_string.side_effect = [None, None, ' VAAPI ']
        send = Mock(side_effect=BlockingIOError())
        worker.send_render_stats(send, core, 42)
        send.assert_called_once_with('render_stats', request=42, source_fps=None, hwdec_current='vaapi')


class BufferingEventTests(unittest.TestCase):
    def test_native_cache_property_flag_and_unavailable(self):
        core = worker.Core.__new__(worker.Core)
        core.handle = 1
        for value in (0, 1):
            flag = worker.C.c_int(value)
            prop = worker.EventProperty(b'paused-for-cache', 3, worker.C.cast(worker.C.pointer(flag), worker.C.c_void_p))
            event = worker.Event(22, 0, 0, worker.C.cast(worker.C.pointer(prop), worker.C.c_void_p))
            core._wait_event = Mock(return_value=worker.C.pointer(event))
            result = core.poll_event()
            self.assertIsNotNone(result)
            assert result is not None
            self.assertIs(result['buffering'], bool(value))
        prop.format = 0
        result = core.poll_event()
        self.assertIsNotNone(result)
        assert result is not None
        self.assertIsNone(result['buffering'])


class ExtractorLogTests(unittest.TestCase):
    def test_allowlist_and_bounded_input(self):
        samples = {
            b'Requested format is not available': 'format_unavailable',
            b'Sign in to confirm': 'authentication_required',
            b'Video unavailable': 'video_unavailable',
            b'HTTP Error 403': 'http_403',
            b'HTTP Error 429': 'http_429',
            b'Unable to download webpage': 'webpage_download_failed',
            b'Unsupported URL': 'unsupported_url',
            b'Unable to extract': 'extraction_failed',
        }
        for message, label in samples.items():
            with self.subTest(label=label):
                self.assertEqual(worker.classify_extractor_log(b'ytdl_hook', message + b' token=secret'), label)
        self.assertIsNone(worker.classify_extractor_log(b'ytdl_hook', b'x' * 16384 + b' HTTP Error 403'))
        self.assertIsNone(worker.classify_extractor_log(b'ytdl_hook', None))

    def test_only_allowlisted_labels_leave_native_event(self):
        secret = b'https://user:password@example.invalid/?token=secret'
        cases = (
            (b'ytdl_hook', b'ERROR: [youtube] id: Requested format is not available ' + secret, 'format_unavailable'),
            (b'ytdl_hook', b'ERROR: Sign in to confirm your age ' + secret, 'authentication_required'),
            (b'ytdl_hook', b'ERROR: HTTP Error 403: ' + secret, 'http_403'),
            (b'ytdl_hook', b'ERROR: unknown ' + secret, None),
            (b'other', b'Requested format is not available ' + secret, None),
        )
        for prefix, text, expected in cases:
            with self.subTest(expected=expected):
                message = worker.LogMessage(prefix, b'error', text, 20)
                event = worker.Event(2, 0, 0, worker.C.cast(worker.C.pointer(message), worker.C.c_void_p))
                core = worker.Core.__new__(worker.Core)
                core.handle = 1
                core._wait_event = Mock(return_value=worker.C.pointer(event))
                result = core.poll_event()
                assert result is not None
                self.assertEqual(result['extractor_class'], expected)
                self.assertNotIn('secret', repr(result))
                self.assertNotIn('password', repr(result))


class PlaybackLogTests(unittest.TestCase):
    def test_fixed_labels_prefixes_bounds_and_privacy(self):
        samples = (
            (b'ffmpeg/http', b'HTTP error 403 Forbidden', 'http_403'),
            (b'ffmpeg', b'HTTP 404 Not Found', 'http_404'),
            (b'ytdl_hook', b'HTTP Error 429', 'http_429'),
            (b'ffmpeg/http', b'HTTP error 503 Service Unavailable', 'http_5xx'),
            (b'ffmpeg/http', b'Server returned 403 Forbidden (access denied)', 'http_403'),
            (b'ffmpeg/tcp', b'Connection refused', 'connection_refused'),
            (b'ffmpeg/tcp', b'Connection timed out', 'connection_timed_out'),
            (b'ffmpeg/tcp', b'Failed to resolve hostname', 'dns_error'),
            (b'ffmpeg/tls', b'Certificate verification failed', 'tls_error'),
            (b'ytdl_hook', b'Unable to extract player', 'extraction_error'),
        )
        secret = b' https://user:password@example.invalid/?token=secret'
        for prefix, text, expected in samples:
            with self.subTest(expected=expected):
                message = worker.LogMessage(prefix, b'error', text + secret, 20)
                event = worker.Event(2, 0, 0, worker.C.cast(worker.C.pointer(message), worker.C.c_void_p))
                core = worker.Core.__new__(worker.Core)
                core.handle = 1
                core._wait_event = Mock(return_value=worker.C.pointer(event))
                result = core.poll_event()
                self.assertIsNotNone(result)
                assert result is not None
                self.assertEqual(result['playback_log_class'], expected)
                self.assertNotIn('secret', repr(result))
                self.assertNotIn('password', repr(result))
        for prefix, text in ((b'other', b'HTTP 403'), (b'ffmpeg/http', b'HTTP 4030'),
                             (b'ffmpeg', b'unable to extract'), (b'ffmpeg', b'x' * 16384 + b' HTTP 403'),
                             (None, b'HTTP 403'), (b'ffmpeg', None)):
            with self.subTest(prefix=prefix, text=text):
                self.assertIsNone(worker.classify_playback_log(prefix, text))

    def test_diagnostics_are_optional_when_socket_is_blocked(self):
        sock = Mock()
        sock.send.side_effect = [BlockingIOError(), None]
        delivery = worker.EventDelivery(sock)
        with self.assertRaises(BlockingIOError):
            delivery.send('playback_log_diagnostic', classification='http_403')
        delivery.send('error', detail='failed')
        self.assertFalse(delivery.overflow)
        self.assertEqual(len(delivery.pending), 0)


class ErrorEventTests(unittest.TestCase):
    def test_end_file_and_async_codes_are_preserved(self):
        core = Mock()
        core.error_string.return_value = 'private detail'
        self.assertEqual(worker.error_event(core, {'id': 7, 'reason': 4, 'file_error': -13}),
                         {'detail': 'private detail', 'error_kind': 'end_file', 'mpv_reason': 4, 'mpv_error': -13})
        self.assertEqual(worker.error_event(core, {'id': 7, 'reason': 0, 'file_error': 0})['detail'], 'playback ended')
        self.assertEqual(worker.error_event(core, {'id': 5, 'error': -4, 'request_id': 1}),
                         {'detail': 'private detail', 'request': 1, 'error_kind': 'async',
                          'mpv_event_id': 5, 'mpv_error': -4})


class FrameDimensionsTests(unittest.TestCase):
    def test_bounds_and_default(self):
        self.assertEqual(DEFAULT_FRAME_SIZE, (1280, 720))
        for size in ((1, 1), (3840, 2160), (2160, 3840), (3840, 1), (1, 3840)):
            with self.subTest(size=size):
                self.assertEqual(frame_dimensions(size), size)
        for size in ((0, 1), (1, 0), (3841, 1), (1, 3841), (3840, 2161),
                     (2161, 3840), (True, 1), (1, 2.0), (1,), 'bad'):
            with self.subTest(size=size), self.assertRaises(ValueError):
                frame_dimensions(size)


class EventDeliveryTests(unittest.TestCase):
    def test_loaded_is_retried_after_backpressure(self):
        class Socket:
            blocked = True

            def __init__(self):
                self.packets = []

            def send(self, packet):
                if self.blocked:
                    raise BlockingIOError()
                self.packets.append(json.loads(packet))
                return len(packet)

        sock = Socket()
        delivery = worker.EventDelivery(sock)
        delivery.send('loaded', backend='software')
        sock.blocked = False
        delivery.flush()
        self.assertEqual(sock.packets, [{'kind': 'loaded', 'backend': 'software'}])


    def test_real_full_socket_retries_critical_before_optional_frame(self):
        sender, receiver = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(sender.close)
        self.addCleanup(receiver.close)
        sender.setblocking(False)
        receiver.setblocking(False)
        sender.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 4096)
        while True:
            try:
                sender.send(b'filler')
            except BlockingIOError:
                break
        delivery = worker.EventDelivery(sender)
        with self.assertRaises(BlockingIOError):
            delivery.send('frame')
        delivery.send('loaded', backend='software')
        delivery.send('mute_ack', request=7, mute='yes')
        with self.assertRaises(BlockingIOError):
            delivery.send('frame')
        while True:
            try:
                receiver.recv(4096)
            except BlockingIOError:
                break
        self.assertTrue(delivery.flush())
        delivery.send('frame')
        self.assertEqual([json.loads(receiver.recv(4096))['kind'] for _ in range(3)],
                         ['loaded', 'mute_ack', 'frame'])

    def test_all_critical_events_retain_fifo_while_optional_events_wait(self):
        sock = Mock()
        sock.send.side_effect = BlockingIOError()
        delivery = worker.EventDelivery(sock)
        kinds = ('native_window', 'loaded', 'native_ready', 'volume_ack', 'mute_ack', 'error')
        for kind in kinds:
            delivery.send(kind)
        for kind in ('frame', 'buffering', 'render_stats', 'extractor_diagnostic'):
            with self.assertRaises(BlockingIOError):
                delivery.send(kind)
        sock.send.reset_mock(side_effect=True)
        self.assertTrue(delivery.flush())
        self.assertEqual([json.loads(call.args[0])['kind'] for call in sock.send.call_args_list], list(kinds))

    def test_packet_limit_matches_receiver_for_critical_and_optional(self):
        sender, receiver = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.addCleanup(sender.close)
        self.addCleanup(receiver.close)
        delivery = worker.EventDelivery(sender)
        for kind in ('loaded', 'render_stats'):
            prefix = len(json.dumps({'kind': kind, 'detail': ''}).encode())
            delivery.send(kind, detail='x' * (4096 - prefix))
            packet = receiver.recv(4096)
            self.assertEqual(len(packet), 4096)
            self.assertEqual(json.loads(packet)['kind'], kind)
            with self.assertRaises(worker.EventQueueOverflow if kind == 'loaded' else BlockingIOError):
                delivery.send(kind, detail='x' * (4097 - prefix))
            if kind == 'loaded':
                self.assertTrue(delivery.flush())
                self.assertEqual(json.loads(receiver.recv(4096))['detail'], 'worker event queue overflow')

    def test_pending_buffering_blocks_frame_until_sticky_state_is_sent(self):
        sock = Mock()
        delivery = worker.EventDelivery(sock)
        delivery.send('loaded')
        sock.reset_mock()
        sock.send.side_effect = BlockingIOError()
        delivery.update_buffering(True)
        delivery.flush()
        delivery.update_buffering(None)
        delivery.update_buffering(False)
        sock.send.reset_mock(side_effect=True)
        with self.assertRaises(BlockingIOError):
            delivery.send('frame')
        sock.send.assert_not_called()
        delivery.flush()
        delivery.send('frame')
        self.assertEqual([json.loads(call.args[0]) for call in sock.send.call_args_list],
                         [{'kind': 'buffering', 'active': False, 'interrupted': True}, {'kind': 'frame'}])

    def test_buffering_send_and_concurrent_frame_are_serialized(self):
        entered = threading.Event()
        release = threading.Event()
        frame_started = threading.Event()
        packets = []
        class Socket:
            def send(self, packet):
                event = json.loads(packet)
                if event['kind'] == 'buffering':
                    entered.set()
                    if not release.wait(2):
                        raise RuntimeError('test did not release buffering send')
                packets.append(event)
                return len(packet)
        delivery = worker.EventDelivery(Socket())
        delivery.send('loaded')
        delivery.send('frame')  # A frame already sent cannot be recalled.
        delivery.update_buffering(True)
        flush_thread = threading.Thread(target=delivery.flush)
        def send_frame():
            frame_started.set()
            delivery.send('frame')
        frame_thread = threading.Thread(target=send_frame)
        flush_thread.start()
        try:
            self.assertTrue(entered.wait(1))
            frame_thread.start()
            self.assertTrue(frame_started.wait(1))
            self.assertEqual([packet['kind'] for packet in packets], ['loaded', 'frame'])
        finally:
            release.set()
            flush_thread.join(2)
            if frame_thread.ident is not None:
                frame_thread.join(2)
        self.assertFalse(flush_thread.is_alive())
        self.assertFalse(frame_thread.is_alive())
        self.assertEqual([packet['kind'] for packet in packets], ['loaded', 'frame', 'buffering', 'frame'])

    def test_overflow_is_bounded_and_reported_after_retained_packets(self):
        sock = Mock()
        sock.send.side_effect = BlockingIOError()
        delivery = worker.EventDelivery(sock)
        for request in range(delivery.LIMIT):
            delivery.send('mute_ack', request=request)
        with self.assertRaises(worker.EventQueueOverflow):
            delivery.send('mute_ack', request=delivery.LIMIT)
        self.assertEqual(len(delivery.pending), delivery.LIMIT)
        sock.send.reset_mock(side_effect=True)
        self.assertTrue(delivery.flush())
        packets = [json.loads(call.args[0]) for call in sock.send.call_args_list]
        self.assertEqual([p['request'] for p in packets[:-1]], list(range(delivery.LIMIT)))
        self.assertEqual(packets[-1], {'kind': 'error', 'detail': 'worker event queue overflow'})

    def test_oversized_critical_packet_reports_overflow(self):
        sock = Mock()
        delivery = worker.EventDelivery(sock)
        with self.assertRaises(worker.EventQueueOverflow):
            delivery.send('error', detail='x' * delivery.MAX_PACKET)
        self.assertTrue(delivery.flush())
        self.assertEqual(json.loads(sock.send.call_args.args[0])['detail'], 'worker event queue overflow')

    def test_terminal_events_retry_and_terminal_wait_is_bounded(self):
        for release in (True, False):
            with self.subTest(release=release), tempfile.TemporaryFile() as frames:
                core = Mock()
                core.handle = 1
                core.render_context = worker.C.c_void_p()
                core._render_create.return_value = 0
                core.property_string.return_value = 'yes'
                core.poll_event.side_effect = [{'id': 8}, {'id': 7, 'reason': 0, 'file_error': 0}, None]
                real_socket = socket.socket
                blocked = threading.Event()
                can_send = threading.Event()
                class GatedSocket:
                    def __init__(self, *, fileno, socket_factory=real_socket):
                        self.socket = socket_factory(fileno=fileno)
                    def __getattr__(self, name):
                        return getattr(self.socket, name)
                    def send(self, packet, can_send=can_send, blocked=blocked):
                        if not can_send.is_set():
                            blocked.set()
                            raise BlockingIOError()
                        return self.socket.send(packet)
                os.posix_fallocate(frames.fileno(), 0, FRAME_STORAGE)
                parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                parent.settimeout(1)
                parent.send(json.dumps({'source': 'source', 'audio': 'null', 'frame_size': [2, 2]}).encode())
                with patch.object(worker, 'Core', return_value=core), patch.object(worker.socket, 'socket', GatedSocket):
                    thread = threading.Thread(target=worker.run, args=(child.detach(), frames.fileno()))
                    thread.start()
                    try:
                        self.assertTrue(blocked.wait(1))
                        if release:
                            can_send.set()
                            self.assertEqual(json.loads(parent.recv(4096))['kind'], 'loaded')
                            self.assertEqual(json.loads(parent.recv(4096))['error_kind'], 'end_file')
                        thread.join(1)
                        self.assertFalse(thread.is_alive(), 'terminal delivery did not time out')
                    finally:
                        parent.close()
                        thread.join(3)

    def test_worker_services_stop_with_full_socket_and_pending_volume(self):
        class Core:
            def __init__(self):
                self.handle = 1
                self.render_context = worker.C.c_void_p()
                self.volume_set = threading.Event()
            def check(self, code):
                pass
            def _render_create(self, context, handle, params):
                worker.C.cast(context, worker.C.POINTER(worker.C.c_void_p))[0] = 1
                return 0
            def _render_callback(self, *args):
                pass
            def _render_free(self, *args):
                pass
            def _destroy(self, *args):
                pass
            def load(self, *args):
                pass
            def poll_event(self):
                return None
            def set_volume(self, value):
                self.volume_set.set()
            def property_string(self, name):
                return '50'

        core = Core()
        real_socket = socket.socket
        blocked = threading.Event()
        class FullSocket:
            def __init__(self, *, fileno):
                self.socket = real_socket(fileno=fileno)
            def __getattr__(self, name):
                return getattr(self.socket, name)
            def send(self, packet):
                blocked.set()
                raise BlockingIOError()

        with tempfile.TemporaryFile() as frames:
            os.posix_fallocate(frames.fileno(), 0, FRAME_STORAGE)
            parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            parent.send(json.dumps({'source': 'source', 'audio': 'null', 'frame_size': [2, 2]}).encode())
            with patch.object(worker, 'Core', return_value=core), patch.object(worker.socket, 'socket', FullSocket):
                thread = threading.Thread(target=worker.run, args=(child.detach(), frames.fileno()))
                thread.start()
                try:
                    parent.send(json.dumps({'kind': 'volume', 'value': 50}).encode())
                    self.assertTrue(core.volume_set.wait(3))
                    self.assertTrue(blocked.wait(3))
                    parent.send(json.dumps({'kind': 'stop'}).encode())
                    thread.join(1)
                    self.assertFalse(thread.is_alive(), 'full socket prevented stop')
                finally:
                    parent.close()
                    thread.join(3)


class RenderContentionTests(unittest.TestCase):
    def test_locked_frame_is_not_rerendered_and_new_updates_replace_it(self):
        class FakeCore:
            def __init__(self):
                self.handle = 1
                self.render_context = worker.C.c_void_p()
                self.callback: Callable[[object], None] | None = None
                self.loaded = threading.Event()
                self.renders = []
                self.events = []

            def check(self, code):
                assert code == 0

            def _render_create(self, context, handle, params):
                worker.C.cast(context, worker.C.POINTER(worker.C.c_void_p))[0] = 1
                return 0

            def _render_callback(self, context, callback, userdata):
                self.callback = worker.C.cast(callback, worker.UpdateCallback) if callback else None

            def _render(self, context, params):
                dimensions = worker.C.cast(params[0].data, worker.C.POINTER(worker.C.c_int * 2)).contents
                width, height = dimensions
                value = len(self.renders) + 1
                worker.C.memset(params[3].data, value, width * height * 4)
                self.renders.append((width, height))
                return 0

            def _render_free(self, context):
                pass

            def _destroy(self, handle):
                pass

            def load(self, source, request):
                self.loaded.set()

            def poll_event(self):
                return self.events.pop(0) if self.events else None

            def property_string(self, name):
                return {b'container-fps': None, b'estimated-vf-fps': '25.0', b'hwdec-current': 'no'}[name]

        def wait_for(predicate):
            end = time.monotonic() + 3
            while time.monotonic() < end:
                if predicate():
                    return True
                time.sleep(0.005)
            return False

        core = FakeCore()
        writes = []
        real_mmap = worker.mmap.mmap
        real_socket = socket.socket
        block_buffering = threading.Event()
        blocked_send = threading.Event()

        class BufferingSocket:
            def __init__(self, *, fileno):
                self.socket = real_socket(fileno=fileno)

            def __getattr__(self, name):
                return getattr(self.socket, name)

            def send(self, packet):
                if json.loads(packet).get('kind') == 'buffering' and block_buffering.is_set():
                    blocked_send.set()
                    raise BlockingIOError()
                return self.socket.send(packet)

        class RecordingMap:
            def __init__(self, fd, size):
                self.mapping = real_mmap(fd, size)
            def __setitem__(self, key, value):
                writes.append(key.start)
                self.mapping[key] = value
            def close(self):
                self.mapping.close()

        with tempfile.TemporaryFile() as frames:
            os.posix_fallocate(frames.fileno(), 0, FRAME_STORAGE)
            lock_fd = os.open(f'/proc/self/fd/{frames.fileno()}', os.O_RDWR)
            parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            parent.send(json.dumps({'source': 'source', 'audio': 'null', 'frame_size': [2, 2]}).encode())
            fcntl.flock(lock_fd, fcntl.LOCK_EX)
            with patch.object(worker, 'Core', return_value=core), patch.object(worker.mmap, 'mmap', RecordingMap), \
                 patch.object(worker.socket, 'socket', BufferingSocket):
                thread = threading.Thread(target=worker.run, args=(child.detach(), frames.fileno()))
                thread.start()
                try:
                    self.assertTrue(core.loaded.wait(3))
                    parent.settimeout(3)
                    parent.send(json.dumps({'kind': 'render_stats', 'request': 123}).encode())
                    response = json.loads(parent.recv(4096))
                    self.assertEqual(response, {'kind': 'render_stats', 'request': 123,
                                                'source_fps': 25.0, 'hwdec_current': 'no'})
                    core.events.extend([{'id': 22, 'buffering': True}, {'id': 22, 'buffering': False}])
                    self.assertEqual(json.loads(parent.recv(4096)), {'kind': 'buffering', 'active': True})
                    self.assertEqual(json.loads(parent.recv(4096)), {'kind': 'buffering', 'active': False})
                    core.events.append({'id': 22, 'buffering': None})
                    self.assertEqual(json.loads(parent.recv(4096)), {'kind': 'buffering', 'active': None})
                    block_buffering.set()
                    core.events.append({'id': 22, 'buffering': True})
                    self.assertTrue(blocked_send.wait(3))
                    parent.send(json.dumps({'kind': 'render_stats', 'request': 124}).encode())
                    self.assertEqual(json.loads(parent.recv(4096)), {'kind': 'render_stats', 'request': 124,
                                                                    'source_fps': 25.0, 'hwdec_current': 'no'})
                    core.events.extend([{'id': 22, 'buffering': None},
                                        {'id': 22, 'buffering': False}, {'id': 2}])
                    self.assertTrue(wait_for(lambda: not core.events))
                    block_buffering.clear()
                    self.assertEqual(json.loads(parent.recv(4096)), {'kind': 'buffering', 'active': False,
                                                                    'interrupted': True})
                    callback = core.callback
                    assert callback is not None
                    callback(None)
                    self.assertTrue(wait_for(lambda: len(core.renders) == 1))
                    time.sleep(0.1)
                    self.assertEqual(core.renders, [(2, 2)], 'lock retries must not rerender')
                    parent.send(json.dumps({'kind': 'resize', 'frame_size': [3, 2]}).encode())
                    self.assertTrue(wait_for(lambda: len(core.renders) == 2))
                    callback(None)
                    self.assertTrue(wait_for(lambda: len(core.renders) == 3))
                    time.sleep(0.1)
                    self.assertEqual(core.renders, [(2, 2), (3, 2), (3, 2)])
                    self.assertEqual(os.pread(frames.fileno(), FRAME_HEADER, 0), b'\0' * FRAME_HEADER)
                    fcntl.flock(lock_fd, fcntl.LOCK_UN)
                    self.assertTrue(wait_for(lambda: os.pread(frames.fileno(), FRAME_HEADER, 0) == struct.pack('=II', 3, 2)))
                    self.assertEqual(os.pread(frames.fileno(), 24, FRAME_HEADER), b'\3' * 24)
                    self.assertEqual(writes[:2], [FRAME_HEADER, None])
                    time.sleep(0.05)
                    self.assertEqual(len(core.renders), 3)
                    block_buffering.set()
                    blocked_send.clear()
                    core.events.append({'id': 22, 'buffering': True})
                    self.assertTrue(blocked_send.wait(3))
                finally:
                    fcntl.flock(lock_fd, fcntl.LOCK_UN)
                    parent.send(json.dumps({'kind': 'stop'}).encode())
                    thread.join(3)
                    parent.close()
                    os.close(lock_fd)
                    self.assertFalse(thread.is_alive(), 'worker failed to stop')


@unittest.skipUnless(os.environ.get('ZAPTUX_LIBMPV') or ctypes.util.find_library('mpv'), 'libmpv required')
class RealCoreHwdecTests(unittest.TestCase):
    def test_explicit_software_disables_real_core_hwdec_despite_environment(self):
        with patch.dict(os.environ, {'ZAPTUX_GL_WORKER': '1', 'ZAPTUX_HWDEC': 'auto-copy'}):
            core = worker.Core('null', render_backend='software')
            try:
                self.assertEqual(core.property_string(b'hwdec'), 'no')
            finally:
                done = threading.Event()
                core.close(done.set)
                self.assertTrue(done.wait(5), 'core termination timed out')

    def test_invalid_and_unset_override_initialize_real_core(self):
        for override, expected in (('secret-invalid', 'no'), (None, 'auto-copy')):
            with self.subTest(override=override):
                environment = os.environ.copy()
                environment['ZAPTUX_GL_WORKER'] = '1'
                environment.pop('ZAPTUX_HWDEC', None)
                if override is not None:
                    environment['ZAPTUX_HWDEC'] = override
                with patch.dict(os.environ, environment, clear=True):
                    logs = (self.assertLogs('zaptux.mpv_worker', level='WARNING') if override is not None
                            else self.assertNoLogs('zaptux.mpv_worker', level='WARNING'))
                    with logs:
                        core = worker.Core('null')
                        try:
                            self.assertEqual(core.property_string(b'hwdec'), expected)
                        finally:
                            done = threading.Event()
                            core.close(done.set)
                            self.assertTrue(done.wait(5), 'core termination timed out')


class CoreAudioTests(unittest.TestCase):
    def make_core(self, audio, start_offset: float = 0, loop=False, youtube_max_height=0, observe_result: int | None = 0, hwdec_result=0, render_backend=None):
        options = []
        initialize = Mock(side_effect=lambda handle: options.append(('initialized', None)) or 0)
        destroy = Mock()

        def set_option(handle, key, value):
            options.append((key, value))
            if key == b'hwdec':
                return hwdec_result
            return -1 if key == b'ao' and value != b'null' else 0

        functions = {
            'mpv_create': Mock(return_value=1),
            'mpv_initialize': initialize,
            'mpv_observe_property': Mock(return_value=observe_result),
            'mpv_set_option_string': set_option,
            'mpv_error_string': Mock(return_value=b'invalid audio output'),
            'mpv_terminate_destroy': destroy,
        }
        def bind(lib, name, *args):
            if name == 'mpv_observe_property' and observe_result is None:
                raise AttributeError(name)
            return functions.get(name, Mock())

        with patch.object(ctypes.util, 'find_library', return_value='fake-libmpv'), \
             patch.object(worker.C, 'CDLL'), \
             patch.object(worker, '_bind', side_effect=bind):
            try:
                core = worker.Core(audio, start_offset, loop, youtube_max_height=youtube_max_height, render_backend=render_backend)
            except worker.MpvError:
                destroy.assert_called_once_with(1)
                initialize.assert_not_called()
                raise
        initialize.assert_called_once_with(1)
        return core, options

    def test_hwdec_selection_follows_worker_mode_and_override(self):
        cases = [({}, None), ({'ZAPTUX_GL_WORKER': '0', 'ZAPTUX_HWDEC': 'auto'}, None),
                 ({'ZAPTUX_GL_WORKER': 'true', 'ZAPTUX_HWDEC': 'auto'}, None),
                 ({'ZAPTUX_GL_WORKER': '1'}, b'auto-copy'),
                 ({'ZAPTUX_GL_WORKER': '1', 'ZAPTUX_HWDEC': 'no'}, b'no'),
                 ({'ZAPTUX_GL_WORKER': '1', 'ZAPTUX_HWDEC': 'auto-copy'}, b'auto-copy')]
        for environment, expected in cases:
            with self.subTest(environment=environment), patch.dict(os.environ, environment, clear=True):
                _, options = self.make_core('null')
                actual = [value for key, value in options if key == b'hwdec']
                self.assertEqual(actual, [] if expected is None else [expected])
                if expected is not None:
                    self.assertLess(options.index((b'hwdec', expected)), options.index(('initialized', None)))

    def test_explicit_software_forces_hwdec_off_before_initialization(self):
        for environment in ({}, {'ZAPTUX_GL_WORKER': '1', 'ZAPTUX_HWDEC': 'auto-copy'},
                            {'ZAPTUX_GL_WORKER': '0', 'ZAPTUX_HWDEC': 'secret-invalid'}):
            with self.subTest(environment=environment), patch.dict(os.environ, environment, clear=True), \
                 self.assertNoLogs('zaptux.mpv_worker', level='WARNING'):
                _, options = self.make_core('null', render_backend='software')
                self.assertIn((b'vo', b'libmpv'), options)
                self.assertEqual([value for key, value in options if key == b'hwdec'], [b'no'])
                self.assertLess(options.index((b'hwdec', b'no')), options.index(('initialized', None)))

    def test_explicit_software_rejects_failure_to_disable_hwdec(self):
        with self.assertRaises(worker.MpvError):
            self.make_core('null', render_backend='software', hwdec_result=-1)

    def test_rejected_hwdec_does_not_abort_core_initialization(self):
        with patch.dict(os.environ, {'ZAPTUX_GL_WORKER': '1'}, clear=True), self.assertLogs('zaptux.mpv_worker', level='WARNING'):
            core, options = self.make_core('null', hwdec_result=-1)
        self.assertEqual(core.handle, 1)
        self.assertIn(('initialized', None), options)

    def test_invalid_hwdec_override_uses_no_without_echoing_input(self):
        for override in ('', 'invalid\0value', 'vaapi-copy', 'secret-invalid'):
            with self.subTest(override=override), \
                 patch.object(worker.os, 'environ', {'ZAPTUX_GL_WORKER': '1', 'ZAPTUX_HWDEC': override}), \
                 self.assertLogs('zaptux.mpv_worker', level='WARNING') as captured:
                core, options = self.make_core('null')
                self.assertEqual(core.handle, 1)
                self.assertEqual([value for key, value in options if key == b'hwdec'], [b'no'])
                self.assertEqual(len(captured.records), 1)
                self.assertEqual(captured.records[0].getMessage(),
                                 'mpv worker: invalid hwdec override; using software decoding')

    def test_observer_failure_does_not_abort_playback(self):
        for result in (-3, None):
            with self.subTest(result=result):
                core, _ = self.make_core('null', observe_result=result)
                self.assertEqual(core.handle, 1)

    def test_tls_verification_and_ca_file_before_initialization(self):
        for environment, expected in (({}, None), ({'SSL_CERT_FILE': ''}, None),
                                      ({'SSL_CERT_DIR': '/custom/certs'}, None),
                                      ({'SSL_CERT_FILE': '/custom/ca.pem'}, b'/custom/ca.pem')):
            with self.subTest(environment=environment), patch.dict(os.environ, environment, clear=True):
                _, options = self.make_core('null')
                self.assertLess(options.index((b'tls-verify', b'yes')), options.index(('initialized', None)))
                ca_options = [value for key, value in options if key == b'tls-ca-file']
                self.assertEqual(ca_options, [] if expected is None else [expected])
                if expected is not None:
                    self.assertLess(options.index((b'tls-ca-file', expected)), options.index(('initialized', None)))

    def test_auto_omits_audio_output_option(self):
        _, options = self.make_core('auto')
        self.assertNotIn(b'ao', [key for key, _ in options])
        self.assertIn((b'mute', b'yes'), options)
        self.assertIn((b'volume', b'100'), options)

    def test_null_sets_audio_output_option(self):
        _, options = self.make_core('null')
        self.assertIn((b'ao', b'null'), options)

    def test_start_offset_sets_mpv_start_option(self):
        _, options = self.make_core('null', 12.5)
        self.assertIn((b'start', b'12.5'), options)

    def test_loop_option_is_opt_in(self):
        _, default_options = self.make_core('null')
        _, loop_options = self.make_core('null', loop=True)
        self.assertNotIn(b'loop-file', [key for key, _ in default_options])
        self.assertIn((b'loop-file', b'inf'), loop_options)
        with self.assertRaises(TypeError):
            worker.Core('null', loop='yes')  # type: ignore[arg-type]

    def test_youtube_height_sets_preferred_selector_before_initialization(self):
        _, options = self.make_core('null')
        self.assertNotIn(b'ytdl-format', [key for key, _ in options])
        self.assertNotIn(b'ytdl-raw-options', [key for key, _ in options])
        for height in (144, 240, 360, 480, 720, 1080, 1440, 2160):
            with self.subTest(height=height):
                _, options = self.make_core('null', youtube_max_height=height)
                sort = f'format-sort=height~{height},format-sort-force='.encode()
                selector = b'bestvideo*+bestaudio/best/bestvideo*'
                self.assertLess(options.index((b'ytdl-raw-options', sort)), options.index(('initialized', None)))
                self.assertLess(options.index((b'ytdl-format', selector)), options.index(('initialized', None)))
        for value in (True, False, -1, 361, 720.0, '720', None):
            with self.subTest(value=value), self.assertRaises(ValueError):
                worker.Core('null', youtube_max_height=value)

    def test_node_on_path_does_not_change_source_ytdl_options(self):
        with tempfile.TemporaryDirectory() as folder:
            node = os.path.join(folder, 'node')
            with open(node, 'w') as executable:
                executable.write('#!/bin/sh\nexit 0\n')
            os.chmod(node, 0o755)
            with patch.dict(os.environ, {'PATH': folder}):
                _, automatic = self.make_core('null')
                _, preferred = self.make_core('null', youtube_max_height=360)
        self.assertNotIn(b'ytdl-raw-options', dict(automatic))
        self.assertEqual(dict(preferred)[b'ytdl-raw-options'],
                         b'format-sort=height~360,format-sort-force=')

    def test_youtube_selector_with_yt_dlp_synthetic_formats(self):
        try:
            import yt_dlp
        except ImportError:
            self.skipTest('yt-dlp Python module is not installed')

        _, options = self.make_core('null', youtube_max_height=360)
        opts = dict(options)
        selector = opts[b'ytdl-format'].decode()
        sort = opts[b'ytdl-raw-options'].decode().split(',')[0].split('=', 1)[1]
        audio = {'format_id': 'audio', 'vcodec': 'none', 'acodec': 'aac'}
        def video(height, combined=False):
            return {'format_id': f'{"combined" if combined else "video"}-{height}',
                    'height': height, 'vcodec': 'h264', 'acodec': 'aac' if combined else 'none'}
        unknown = {'format_id': 'unknown', 'vcodec': 'h264', 'acodec': 'none'}
        cases = (
            ('nearest above', [audio, video(144), video(480)], ['video-480', 'audio']),
            ('tie', [audio, video(240), video(480)], ['video-240', 'audio']),
            ('exact', [audio, video(360), video(480)], ['video-360', 'audio']),
            ('combined closer', [audio, video(144), video(480, True)], ['combined-480']),
            ('separate closer', [audio, video(480), video(144, True)], ['video-480', 'audio']),
            ('unknown alongside known', [audio, unknown, video(480)], ['video-480', 'audio']),
            ('unknown only', [audio, unknown], ['unknown', 'audio']),
            ('no audio', [video(144), video(480)], ['video-480']),
            ('combined only', [video(480, True)], ['combined-480']),
        )
        with yt_dlp.YoutubeDL({'quiet': True, 'no_warnings': True,
                               'format_sort': [sort], 'format_sort_force': True}) as ydl:  # type: ignore[arg-type]
            select = ydl.build_format_selector(selector)
            for name, formats, expected in cases:
                with self.subTest(case=name):
                    formats = [dict(fmt, ext='mp4', url='file:///synthetic.mp4') for fmt in formats]
                    ydl.sort_formats({'formats': formats})
                    selected = list(select({'formats': formats, 'incomplete_formats': False}))
                    self.assertEqual(len(selected), 1)
                    result = selected[0]
                    chosen = result.get('requested_formats', [result])
                    self.assertEqual([fmt['format_id'] for fmt in chosen], expected)

    def test_startup_packet_passes_height_to_core_and_defaults_compatibly(self):
        for value in (None, 0, 144, 240, 360, 480, 720, 1080, 1440, 2160, True, 999):
            with self.subTest(value=value), tempfile.TemporaryFile() as frames:
                frames.truncate(4)
                parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                startup = {'source': 'source', 'audio': 'null', 'frame_size': [1, 1]}
                if value is not None:
                    startup['youtube_max_height'] = value
                parent.send(json.dumps(startup).encode())
                with patch.object(worker, 'Core', side_effect=worker.MpvError('stopped')) as core:
                    worker.run(child.detach(), frames.fileno())
                response = json.loads(parent.recv(4096))
                parent.close()
                if value is True or value == 999:
                    core.assert_not_called()
                    self.assertIn('youtube_max_height', response['detail'])
                elif value:
                    core.assert_called_once_with('null', 0, False, 100, youtube_max_height=value)
                else:
                    core.assert_called_once_with('null', 0, False, 100)

    def test_volume_property_validation_and_setting(self):
        core, _ = self.make_core('null')
        core._set_property_string = Mock(return_value=0)
        core.set_volume(35)
        core._set_property_string.assert_called_once_with(1, b'volume', b'35')
        for value in (-1, 101, True, 2.5, '20'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                core.set_volume(value)

    def test_invalid_start_offsets_are_rejected(self):
        for offset in (-1, float('nan'), float('inf'), True, '1'):
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                worker.Core('null', offset)


    def test_invalid_audio_output_error_is_not_suppressed(self):
        with self.assertRaisesRegex(worker.MpvError, 'invalid audio output'):
            self.make_core('invalid')


if __name__ == '__main__':
    unittest.main()
