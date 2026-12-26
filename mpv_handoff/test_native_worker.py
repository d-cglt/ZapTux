"""Focused tests for the opt-in native worker protocol."""

import json
import os
import socket
import tempfile
import threading

import unittest
from unittest.mock import Mock, patch

import worker
from mpv_handoff import native_x11


class NativeWorkerTests(unittest.TestCase):
    def test_readiness_is_only_a_progress_heuristic(self):
        core = Mock()
        values = {b'video-out-params': 'configured', b'current-vo': 'gpu', b'time-pos': '0.1'}
        core.property_string.side_effect = values.get
        self.assertTrue(worker.native_playback_ready(core))
        for name, invalid in ((b'video-out-params', None), (b'current-vo', ''),
                              (b'time-pos', '0'), (b'time-pos', '-1'),
                              (b'time-pos', 'nan'), (b'time-pos', 'inf'), (b'time-pos', None)):
            with self.subTest(name=name, invalid=invalid):
                original = values[name]
                values[name] = invalid
                self.assertFalse(worker.native_playback_ready(core))
                values[name] = original

    def test_native_core_configures_gpu_before_initialize(self):
        options = []
        functions = {
            'mpv_create': Mock(return_value=1),
            'mpv_set_option_string': lambda handle, key, value: options.append((key, value)) or 0,
            'mpv_initialize': lambda handle: options.append(('initialized', None)) or 0,
            'mpv_observe_property': Mock(return_value=0),
        }
        def bind(lib, name, *args):
            return functions.get(name, Mock())
        with patch.object(native_x11.ctypes.util, 'find_library', return_value='libmpv'), \
             patch.object(worker.C, 'CDLL'), patch.object(worker, '_bind', side_effect=bind), \
             patch.dict(os.environ, {'ZAPTUX_GL_WORKER': '1', 'ZAPTUX_HWDEC': 'no'}, clear=True):
            core = worker.Core('null', native_window=123)
        self.assertEqual(core.handle, 1)
        for option in ((b'vo', b'gpu'), (b'wid', b'123'), (b'gpu-api', b'opengl'),
                       (b'gpu-context', b'x11egl'), (b'hwdec', b'auto-copy')):
            self.assertLess(options.index(option), options.index(('initialized', None)))
        self.assertNotIn((b'vo', b'libmpv'), options)
        self.assertNotIn((b'hwdec', b'no'), options)

    def test_native_protocol_and_cleanup_with_streamlink(self):
        window = Mock(window=123)
        core = Mock(handle=1)
        props = {b'video-out-params': 'configured', b'current-vo': 'gpu', b'time-pos': '0',
                 b'volume': '55', b'mute': 'yes', b'audio-codec': 'aac'}
        core.property_string.side_effect = props.get
        events = []
        core.poll_event.side_effect = lambda: events.pop(0) if events else None
        producer = Mock()
        producer.stream.fileno.return_value = 42
        producer.stop_worker.return_value = True
        with tempfile.TemporaryFile() as frames:
            frames.truncate(16)  # Legacy frame storage is still accepted; never written.
            parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            parent.settimeout(2)
            parent.send(json.dumps({'source': 'source', 'audio': 'null', 'frame_size': [2, 2],
                                    'native_parent': 99, 'transport': 'streamlink', 'render_backend': 'native'}).encode())
            with patch.dict(os.environ, {'ZAPTUX_GL_WORKER': '0', 'ZAPTUX_HWDEC': 'no'}), \
                 patch.object(native_x11, 'NativeWindow', return_value=window) as create, \
                 patch.object(worker, 'Core', return_value=core) as make_core, \
                 patch.object(worker.Producer, 'start', return_value=producer):
                thread = threading.Thread(target=worker.run, args=(child.detach(), frames.fileno()))
                thread.start()
                try:
                    self.assertEqual(json.loads(parent.recv(4096)), {'kind': 'native_window', 'window': 123})
                    events.append({'id': 8})
                    self.assertEqual(json.loads(parent.recv(4096))['kind'], 'loaded')
                    parent.send(json.dumps({'kind': 'resize', 'frame_size': [3, 4]}).encode())
                    parent.send(json.dumps({'kind': 'volume', 'value': 55}).encode())
                    self.assertEqual(json.loads(parent.recv(4096)), {'kind': 'volume_ack', 'volume': '55'})
                    window.resize.assert_called_once_with((3, 4))
                    parent.send(json.dumps({'kind': 'mute', 'value': False, 'request': 9}).encode())
                    events.append({'id': 4, 'request_id': 9, 'error': 0})
                    self.assertEqual(json.loads(parent.recv(4096))['kind'], 'mute_ack')
                    core.mute.assert_called_once_with(False, 9)
                    props[b'time-pos'] = '0.01'
                    self.assertEqual(json.loads(parent.recv(4096)), {'kind': 'native_ready'})
                    parent.settimeout(0.1)
                    with self.assertRaises(TimeoutError):
                        parent.recv(4096)
                    self.assertEqual(os.pread(frames.fileno(), 16, 0), bytes(16))
                finally:
                    parent.send(json.dumps({'kind': 'stop'}).encode())
                    thread.join(2)
                    parent.close()
                self.assertFalse(thread.is_alive())
            create.assert_called_once_with(99, (2, 2))
            make_core.assert_called_once_with('null', 0, False, 100, native_window=123)
            core.load.assert_called_once_with('fd://42', 1)
            core._destroy.assert_called_once_with(1)
            producer.stop_worker.assert_called()
            producer.stream.close.assert_called_once()
            window.close.assert_called_once()

    def test_explicit_backend_validation(self):
        cases = [({'render_backend': 'native'}, 'native_parent'),
                 ({'render_backend': 'native', 'native_parent': None}, 'native_parent'),
                 ({'render_backend': None}, 'render_backend'),
                 ({'render_backend': 'secret-invalid'}, 'render_backend'),
                 ({'render_backend': []}, 'render_backend')]
        for settings, detail in cases:
            with self.subTest(settings=settings), tempfile.TemporaryFile() as frames:
                frames.truncate(16)
                parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                parent.settimeout(2)
                startup = {'source': 'private-source', 'audio': 'null', 'frame_size': [2, 2], **settings}
                parent.send(json.dumps(startup).encode())
                with patch.object(worker, 'Core') as core:
                    worker.run(child.detach(), frames.fileno())
                response = json.loads(parent.recv(4096))
                parent.close()
                core.assert_not_called()
                self.assertEqual(response['kind'], 'error')
                self.assertIn(detail, response['detail'])
                self.assertNotIn('private-source', repr(response))
                self.assertNotIn('secret-invalid', repr(response))

    def test_explicit_software_ignores_native_parent(self):
        with tempfile.TemporaryFile() as frames:
            frames.truncate(16)
            parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            parent.settimeout(2)
            parent.send(json.dumps({'source': 'private-source', 'audio': 'null', 'frame_size': [2, 2],
                                    'native_parent': 99, 'render_backend': 'software'}).encode())
            with patch.object(native_x11, 'NativeWindow') as window, \
                 patch.object(worker, 'Core', side_effect=worker.MpvError('stopped')) as core:
                worker.run(child.detach(), frames.fileno())
            response = json.loads(parent.recv(4096))
            parent.close()
            window.assert_not_called()
            core.assert_called_once_with('null', 0, False, 100, render_backend='software')
            self.assertEqual(response, {'kind': 'error', 'detail': 'stopped'})

    def test_native_window_ipc_failure_is_not_create_window_failure(self):
        window = Mock(window=123)
        sock = Mock()
        sock.recv.return_value = json.dumps({'source': 's', 'audio': 'null', 'frame_size': [2, 2],
                                             'native_parent': 99, 'render_backend': 'native'}).encode()
        sock.send.side_effect = [OSError('socket failure'), None, None]
        with tempfile.TemporaryFile() as frames:
            frames.truncate(16)
            with patch.object(worker.socket, 'socket', return_value=sock), \
                 patch.object(native_x11, 'NativeWindow', return_value=window), \
                 patch.object(worker, 'Core') as core:
                worker.run(123, frames.fileno())
        response = json.loads(sock.send.call_args_list[2].args[0])
        self.assertEqual(response['kind'], 'error')
        self.assertNotIn('native_stage', response)
        core.assert_not_called()
        window.close.assert_called_once()

    def test_explicit_native_core_failure_keeps_stage_and_cleanup(self):
        window = Mock(window=123)
        with tempfile.TemporaryFile() as frames:
            frames.truncate(16)
            parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            parent.settimeout(2)
            parent.send(json.dumps({'source': 'private-source', 'audio': 'null', 'frame_size': [2, 2],
                                    'native_parent': 99, 'render_backend': 'native'}).encode())
            with patch.object(native_x11, 'NativeWindow', return_value=window), \
                 patch.object(worker, 'Core', side_effect=worker.MpvError('initialization failed')):
                worker.run(child.detach(), frames.fileno())
            self.assertEqual(json.loads(parent.recv(4096)), {'kind': 'native_window', 'window': 123})
            response = json.loads(parent.recv(4096))
            parent.close()
            self.assertEqual(response['native_stage'], 'initialize_mpv')
            self.assertNotIn('private-source', repr(response))
            window.close.assert_called_once()

    def test_invalid_parent_and_window_failure_use_error_event(self):
        for parent_id in (0, -1, True, None, '12', 0x100000000, 99):
            with self.subTest(parent_id=parent_id), tempfile.TemporaryFile() as frames:
                frames.truncate(16)
                parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
                parent.settimeout(2)
                parent.send(json.dumps({'source': 's', 'audio': 'null', 'frame_size': [2, 2],
                                        'native_parent': parent_id}).encode())
                with patch.object(native_x11, 'NativeWindow', side_effect=RuntimeError('X11 failed')):
                    thread = threading.Thread(target=worker.run, args=(child.detach(), frames.fileno()))
                    thread.start()
                    response = json.loads(parent.recv(4096))
                    thread.join(2)
                parent.close()
                self.assertFalse(thread.is_alive())
                self.assertEqual(response['kind'], 'error')
                self.assertIn('X11 failed' if parent_id == 99 and type(parent_id) is int else 'native_parent', response['detail'])
                if parent_id == 99 and type(parent_id) is int:
                    self.assertEqual(response['native_stage'], 'create_window')
                    self.assertNotIn('x11_error', response)

    def test_native_x11_error_is_classified_without_source_data(self):
        with tempfile.TemporaryFile() as frames:
            frames.truncate(16)
            parent, child = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            parent.settimeout(2)
            parent.send(json.dumps({'source': 'private-source', 'audio': 'null', 'frame_size': [2, 2],
                                    'native_parent': 99, 'render_backend': 'native'}).encode())
            with patch.object(native_x11, 'NativeWindow', side_effect=RuntimeError('X11 request failed (error 3)')):
                thread = threading.Thread(target=worker.run, args=(child.detach(), frames.fileno()))
                thread.start()
                response = json.loads(parent.recv(4096))
                thread.join(2)
            parent.close()
            self.assertFalse(thread.is_alive())
            self.assertEqual(response['native_stage'], 'create_window')
            self.assertEqual(response['x11_error'], 3)
            self.assertNotIn('private-source', repr(response))

    def test_x11_lower_before_map_and_destroy(self):
        lib = Mock()
        lib.XOpenDisplay.return_value = 1
        lib.XCreateSimpleWindow.return_value = 123
        lib.XSetErrorHandler.return_value = None
        with patch.object(native_x11.ctypes.util, 'find_library', return_value='libX11'), \
             patch.object(native_x11.C, 'CDLL', return_value=lib):
            window = native_x11.NativeWindow(99, (2, 3))
            window.resize((4, 5))
            window.close()
        calls = [call[0] for call in lib.mock_calls]
        self.assertLess(calls.index('XLowerWindow'), calls.index('XMapWindow'))
        lib.XCreateSimpleWindow.assert_called_once_with(1, 99, -32768, -32768, 2, 3, 0, 0, 0)
        lib.XResizeWindow.assert_called_once_with(1, 123, 4, 5)
        lib.XDestroyWindow.assert_called_once_with(1, 123)
        lib.XCloseDisplay.assert_called_once_with(1)


if __name__ == '__main__':
    unittest.main()
