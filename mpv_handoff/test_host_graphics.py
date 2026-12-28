"""Tests for the isolated, opt-in host graphics library selection."""

import os
import stat
import tempfile
import unittest
from pathlib import Path
from typing import cast
from unittest.mock import patch

from mpv_handoff import host_graphics as graphics

ELF = b'\x7fELF\x02\x01\x01' + bytes(9) + b'\x03\x00\x3e\x00'


class HostGraphicsTests(unittest.TestCase):
    def setUp(self):
        self.fixture = tempfile.TemporaryDirectory()
        self.addCleanup(self.fixture.cleanup)
        self.root = Path(self.fixture.name) / 'lib'
        self.root.mkdir()
        self.multiarch = self.root / 'multiarch'
        self.multiarch.mkdir()
        for name in graphics._LIBRARIES:
            (self.multiarch / (name + '.real')).write_bytes(ELF)
            (self.multiarch / name).symlink_to(name + '.real')
        # The temporary test tree is not a trusted system root. Simulate root
        # ownership only inside it, while retaining actual type and mode checks.
        original_secure = graphics._secure_path
        def secure(path, *, directory):
            if path.is_relative_to(self.root):
                try:
                    info = path.lstat()
                    return not info.st_mode & 0o022 and (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
                except OSError:
                    return False
            return original_secure(path, directory=directory)
        real_fstat = os.fstat
        def fstat(fd):
            info = real_fstat(fd)
            values = list(info)
            values[4] = 0
            return os.stat_result(values)

        self.roots = patch.object(graphics, '_ROOTS', (self.root,))
        self.secure = patch.object(graphics, '_secure_path', side_effect=secure)
        self.fstat = patch.object(graphics.os, 'fstat', side_effect=fstat)
        for mock in (self.roots, self.secure, self.fstat):
            mock.start()
            self.addCleanup(mock.stop)

    def prepare(self):
        return graphics.prepare_host_graphics(requested=True, packaged_native_worker=True)

    def test_explicit_opt_in_and_platform(self):
        with patch.object(graphics, '_find_libraries') as find:
            self.assertIsNone(graphics.prepare_host_graphics())
            self.assertIsNone(graphics.prepare_host_graphics(requested=True))
            self.assertIsNone(graphics.prepare_host_graphics(packaged_native_worker=True))
            self.assertIsNone(graphics.prepare_host_graphics(requested=cast(bool, 1), packaged_native_worker=True))
            with patch.object(graphics.platform, 'machine', return_value='aarch64'):
                self.assertIsNone(self.prepare())
            with patch.object(graphics.sys, 'platform', 'win32'):
                self.assertIsNone(self.prepare())
            find.assert_not_called()

    def test_all_three_private_links_and_cleanup(self):
        with patch.dict(os.environ, {'TMPDIR': str(self.root), 'LD_LIBRARY_PATH': '/existing::/bundled'}):
            before = dict(os.environ)
            owner = self.prepare()
            self.assertIsNotNone(owner)
            assert owner is not None
            with owner:
                directory = Path(owner.path)
                self.assertEqual(directory.parent, Path('/tmp'))
                self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)
                self.assertEqual({p.name for p in directory.iterdir()}, set(graphics._LIBRARIES))
                for name in graphics._LIBRARIES:
                    link = directory / name
                    self.assertTrue(link.is_symlink())
                    self.assertEqual(link.resolve(), (self.multiarch / (name + '.real')).resolve())
                self.assertEqual(dict(os.environ), before)
            self.assertFalse(directory.exists())
            owner.close()

    def test_missing_or_invalid_library_falls_back(self):
        target = self.multiarch / (graphics._LIBRARIES[1] + '.real')
        for contents in (b'', b'not ELF', ELF[:4] + b'\x01' + ELF[5:],
                         ELF[:5] + b'\x02' + ELF[6:], ELF[:16] + b'\x02\x00\x3e\x00',
                         ELF[:18] + b'\x28\x00'):
            with self.subTest(contents=contents):
                target.write_bytes(contents)
                self.assertIsNone(self.prepare())
        target.unlink()
        self.assertIsNone(self.prepare())

    def test_outside_root_directory_and_unsafe_targets_rejected(self):
        name = graphics._LIBRARIES[0]
        link = self.multiarch / name
        link.unlink()
        outside = Path(self.fixture.name) / 'outside'
        outside.write_bytes(ELF)
        link.symlink_to(outside)
        self.assertIsNone(self.prepare())
        link.unlink()
        link.symlink_to(self.multiarch, target_is_directory=True)
        self.assertIsNone(self.prepare())
        link.unlink()
        target = self.multiarch / (name + '.real')
        link.symlink_to(target)
        target.chmod(0o666)
        self.assertIsNone(self.prepare())
        target.chmod(0o644)
        self.multiarch.chmod(0o777)
        self.assertIsNone(self.prepare())

    def test_untrusted_file_owner_and_mode_are_rejected_after_open(self):
        target = self.multiarch / graphics._LIBRARIES[0]
        for uid, mode in ((1000, stat.S_IFREG | 0o644), (0, stat.S_IFREG | 0o666),
                          (0, stat.S_IFDIR | 0o755)):
            with self.subTest(uid=uid, mode=mode), \
                    patch.object(graphics.os, 'fstat', return_value=os.stat_result(
                        (mode, 0, 0, 1, uid, 0, 0, 0, 0, 0))):
                self.assertIsNone(graphics._valid_library(target, [self.root]))

    def test_context_cleans_up_on_exception(self):
        owner = self.prepare()
        self.assertIsNotNone(owner)
        assert owner is not None
        with self.assertRaisesRegex(RuntimeError, 'worker failed'), owner:
            raise RuntimeError('worker failed')
        self.assertFalse(Path(owner.path).exists())

    def test_partial_creation_failure_cleans_directory(self):
        created = []
        real_symlink = os.symlink
        def symlink(source, destination):
            created.append(Path(destination).parent)
            if len(created) == 2:
                raise OSError('simulated failure')
            real_symlink(source, destination)
        with patch.object(graphics.os, 'symlink', side_effect=symlink):
            self.assertIsNone(self.prepare())
        self.assertEqual(len(created), 2)
        self.assertFalse(created[0].exists())

    def test_untrusted_ancestry_is_rejected_by_real_checker(self):
        self.secure.stop()
        self.assertFalse(graphics._secure_path(self.root, directory=True))
        self.assertFalse(graphics._secure_path(self.multiarch / graphics._LIBRARIES[0], directory=False))


if __name__ == '__main__':
    unittest.main()
