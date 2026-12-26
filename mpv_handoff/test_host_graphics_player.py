"""Packaged native worker graphics selection and resource ownership."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from mpv_handoff import video

APP_RUN = Path(__file__).resolve().parents[1] / 'packaging/AppRun'


class AppRunSignalTests(unittest.TestCase):
    def test_extract_and_run_sets_payload_paths_without_appimage_variables(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            launcher = root / 'AppRun'
            launcher.write_text(APP_RUN.read_text())
            launcher.chmod(0o755)
            python = root / 'usr/bin/python3'
            python.parent.mkdir(parents=True)
            python.write_text('#!/bin/sh\n'
                              'if [ "$1" = -S ]; then echo /trust; exit 0; fi\n'
                              'printf "%s\\n%s\\n%s\\n" "$PYTHONHOME" "$ZAPTUX_LIBMPV" "$1"\n')
            python.chmod(0o755)
            result = subprocess.run([str(launcher)], env={'PATH': '/usr/bin:/bin'},
                                    text=True, capture_output=True, timeout=10, check=True)
            self.assertEqual(result.stdout.splitlines(), [str(root / 'usr'),
                              str(root / 'usr/lib/libmpv.so.2'),
                              str(root / 'usr/share/zaptux/app/main.py')])


class Owner:
    def __init__(self, resources):
        self.path = '/private/host-graphics'
        self.resources = resources
        self.closed = False
        self.closed_after_resources = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.closed = True
        self.closed_after_resources = all(
            item.closed if hasattr(item, 'closed') else item.fileno() == -1
            for item in self.resources
        )


class HostGraphicsPlayerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.usr = Path(self.temp.name) / 'usr'
        self.module = self.usr / 'share/zaptux/mpv_handoff/video.py'
        self.python = self.usr / 'bin/python3'
        self.libmpv = self.usr / 'lib/libmpv.so.2'
        self.resources = []
        self.owner = Owner(self.resources)
        self.events = []
        self.process = Mock(pid=1234, returncode=0)
        self.process.poll.return_value = 0
        self.env_patch = patch.dict(os.environ, {
            'PYTHONHOME': str(self.usr), 'ZAPTUX_LIBMPV': str(self.libmpv),
            'LD_LIBRARY_PATH': '/bundled:/prior',
        }, clear=True)
        self.env_patch.start()
        self.addCleanup(self.env_patch.stop)
        for p in (patch.object(video, '__file__', str(self.module)),
                  patch.object(video.sys, 'executable', str(self.python))):
            p.start()
            self.addCleanup(p.stop)
        self.prepare = patch.object(video, 'prepare_host_graphics', side_effect=self.prepare_owner)
        self.prepare_mock = self.prepare.start()
        self.addCleanup(self.prepare.stop)
        self.launch = patch.object(video.subprocess, 'Popen', side_effect=self.start_worker)
        self.launch_mock = self.launch.start()
        self.addCleanup(self.launch.stop)
        real_file = video.tempfile.TemporaryFile
        real_mmap = video.mmap.mmap
        real_socketpair = video.socket.socketpair

        def make_file():
            result = real_file()
            self.resources.append(result)
            self.events.append('file')
            return result

        def make_mmap(*args):
            result = real_mmap(*args)
            self.resources.append(result)
            return result

        def make_socketpair(*args):
            result = real_socketpair(*args)
            self.resources.extend(result)
            return result

        for p in (patch.object(video.tempfile, 'TemporaryFile', side_effect=make_file),
                  patch.object(video.mmap, 'mmap', side_effect=make_mmap),
                  patch.object(video.socket, 'socketpair', side_effect=make_socketpair),
                  patch.object(video.os, 'posix_fallocate', side_effect=lambda fd, start, size: os.ftruncate(fd, size))):
            p.start()
            self.addCleanup(p.stop)

    def prepare_owner(self, **kwargs):
        self.events.append('prepare')
        return self.owner

    def start_worker(self, *args, **kwargs):
        self.events.append('launch')
        self.worker_env = kwargs['env']
        return self.process

    def native(self):
        return video.Player('fixture', 'null', (2, 2), native_parent=42, render_backend='native')

    def test_extract_and_run_owner_lives_until_reap_and_closes_last(self):
        # AppRun's payload paths suffice without APPIMAGE or APPDIR.
        original = dict(os.environ)
        player = self.native()
        self.addCleanup(player.resources.close)
        self.prepare_mock.assert_called_once_with(requested=True, packaged_native_worker=True)
        self.assertEqual(self.events, ['prepare', 'file', 'launch'])
        self.assertEqual(self.worker_env['LD_LIBRARY_PATH'], '/private/host-graphics:/bundled:/prior')
        self.assertEqual(dict(os.environ), original)
        self.assertIsNot(self.worker_env, os.environ)
        self.assertFalse(self.owner.closed)
        with patch.object(player, 'exited', return_value=False):
            self.assertFalse(player.reap())
        self.assertFalse(self.owner.closed)
        with patch.object(player, 'exited', return_value=True), patch.object(player, 'kill_group', return_value=False):
            self.assertFalse(player.reap())
        self.assertFalse(self.owner.closed)
        with patch.object(player, 'exited', return_value=True), patch.object(player, 'kill_group', return_value=True):
            self.assertTrue(player.reap())
        self.assertTrue(self.owner.closed)
        self.assertTrue(self.owner.closed_after_resources)

    def test_packaged_native_empty_loader_path_has_no_empty_component(self):
        for value in (None, ''):
            with self.subTest(value=value):
                if value is None:
                    os.environ.pop('LD_LIBRARY_PATH', None)
                else:
                    os.environ['LD_LIBRARY_PATH'] = value
                player = self.native()
                self.assertEqual(self.worker_env['LD_LIBRARY_PATH'], self.owner.path)
                player.resources.close()

    def test_software_and_source_never_request_host_graphics(self):
        cases = (
            ('software', str(self.module), str(self.python), 'software', None),
            ('legacy', str(self.module), str(self.python), None, None),
            ('source', '/source/mpv_handoff/video.py', str(self.python), 'native', 42),
            ('other_interpreter', str(self.module), '/usr/bin/python3', 'native', 42),
        )
        os.environ['APPDIR'] = self.temp.name
        os.environ['APPIMAGE'] = '/example/AppImage'
        for name, module, python, backend, parent in cases:
            with self.subTest(name=name), patch.object(video, '__file__', module), \
                    patch.object(video.sys, 'executable', python):
                player = video.Player('fixture', 'null', (2, 2), native_parent=parent, render_backend=backend)
                self.assertIsNone(self.worker_env)
                player.resources.close()
        self.prepare_mock.assert_not_called()

    def test_inconsistent_launcher_paths_are_not_packaged(self):
        for key in ('PYTHONHOME', 'ZAPTUX_LIBMPV'):
            with self.subTest(key=key), patch.dict(os.environ, {key: '/unrelated'}):
                player = self.native()
                self.assertIsNone(self.worker_env)
                player.resources.close()
        self.prepare_mock.assert_not_called()

    def test_unavailable_helper_preserves_existing_worker_environment(self):
        self.prepare_mock.side_effect = None
        self.prepare_mock.return_value = None
        original = dict(os.environ)
        player = self.native()
        self.assertIsNone(self.worker_env)
        self.assertEqual(dict(os.environ), original)
        player.resources.close()

    def test_popen_failure_closes_resources_before_owner(self):
        self.launch_mock.side_effect = OSError('launch failed')
        with self.assertRaisesRegex(OSError, 'launch failed'):
            self.native()
        self.assertTrue(self.owner.closed)
        self.assertTrue(self.owner.closed_after_resources)
        self.assertEqual(len(self.resources), 4)

    def test_preparation_failure_never_allocates_or_launches(self):
        self.prepare_mock.side_effect = RuntimeError('preparation failed')
        with self.assertRaisesRegex(RuntimeError, 'preparation failed'):
            self.native()
        self.assertEqual(self.resources, [])
        self.launch_mock.assert_not_called()

    def test_reservation_failure_closes_owner_without_launch(self):
        with patch.object(video.os, 'posix_fallocate', side_effect=OSError('full')), \
                self.assertRaisesRegex(OSError, 'unable to reserve frame storage'):
            self.native()
        self.assertTrue(self.owner.closed)
        self.assertTrue(self.owner.closed_after_resources)
        self.launch_mock.assert_not_called()


if __name__ == '__main__':
    unittest.main()
