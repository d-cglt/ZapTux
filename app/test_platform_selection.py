"""Backend choice must not override explicit Qt or unsupported sessions."""

import unittest

from app.platform_selection import prefer_xwayland


class PlatformSelectionTests(unittest.TestCase):
    def test_kde_wayland_uses_xwayland_when_available(self):
        env = {'XDG_CURRENT_DESKTOP': 'KDE', 'XDG_SESSION_TYPE': 'wayland', 'DISPLAY': ':0'}
        self.assertTrue(prefer_xwayland(env, ['zaptux'], True))
        self.assertTrue(prefer_xwayland(env | {'XDG_CURRENT_DESKTOP': 'KDE:Plasma'}, ['zaptux'], True))
        self.assertFalse(prefer_xwayland(env, ['zaptux'], False))
        self.assertFalse(prefer_xwayland(env | {'DISPLAY': ''}, ['zaptux'], True))

    def test_respects_explicit_platform_and_other_desktops(self):
        env = {'XDG_CURRENT_DESKTOP': 'KDE', 'XDG_SESSION_TYPE': 'wayland', 'DISPLAY': ':0'}
        self.assertFalse(prefer_xwayland(env | {'QT_QPA_PLATFORM': 'wayland'}, ['zaptux'], True))
        self.assertFalse(prefer_xwayland(env, ['zaptux', '-platform', 'wayland'], True))
        self.assertFalse(prefer_xwayland(env, ['zaptux', '-platform=wayland'], True))
        self.assertFalse(prefer_xwayland(env | {'XDG_CURRENT_DESKTOP': 'GNOME'}, ['zaptux'], True))
        self.assertFalse(prefer_xwayland(env | {'XDG_SESSION_TYPE': 'x11'}, ['zaptux'], True))


if __name__ == '__main__':
    unittest.main()
