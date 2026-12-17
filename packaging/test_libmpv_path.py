"""Verify both libmpv users honor the package's explicit library path."""
import ctypes.util
import os
import unittest
from unittest.mock import patch

from mpv_handoff.worker import Core
from prototype.mpv_binding import Mpv, MpvError


class LibraryPathTests(unittest.TestCase):
    def test_explicit_path_works_without_host_lookup(self):
        for constructor in (Mpv, lambda: Core('null')):
            with self.subTest(constructor=constructor), \
                 patch.dict(os.environ, {'ZAPTUX_LIBMPV': '/bundle/libmpv.so.2'}), \
                 patch.object(ctypes.util, 'find_library', side_effect=AssertionError('host lookup')), \
                 patch('ctypes.CDLL', side_effect=OSError('sentinel')) as load:
                with self.assertRaisesRegex(OSError, 'sentinel'):
                    constructor()
                load.assert_called_once_with('/bundle/libmpv.so.2')

    def test_explicit_path_does_not_silently_fall_back(self):
        for constructor in (Mpv, lambda: Core('null')):
            with self.subTest(constructor=constructor), \
                 patch.dict(os.environ, {'ZAPTUX_LIBMPV': '/missing/libmpv.so.2'}), \
                 patch.object(ctypes.util, 'find_library') as lookup, \
                 patch('ctypes.CDLL', side_effect=OSError('missing')):
                with self.assertRaisesRegex(OSError, 'missing'):
                    constructor()
                lookup.assert_not_called()

    def test_system_lookup_without_explicit_path(self):
        for constructor in (Mpv, lambda: Core('null')):
            with self.subTest(constructor=constructor), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch.object(ctypes.util, 'find_library', return_value='system-mpv') as lookup, \
                 patch('ctypes.CDLL', side_effect=OSError('sentinel')) as load:
                with self.assertRaisesRegex(OSError, 'sentinel'):
                    constructor()
                lookup.assert_called_once_with('mpv')
                load.assert_called_once_with('system-mpv')

    def test_missing_system_library_reports_error(self):
        for constructor in (Mpv, lambda: Core('null')):
            with self.subTest(constructor=constructor), \
                 patch.dict(os.environ, {}, clear=True), \
                 patch.object(ctypes.util, 'find_library', return_value=None), \
                 self.assertRaises(MpvError):
                constructor()


if __name__ == '__main__':
    unittest.main()
