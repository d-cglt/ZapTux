"""Folder timeline regressions for hidden banner visibility at video boundaries."""

import unittest
from unittest.mock import patch

from app import app_test_support
from app.test_app_discovery import FixedRandom, session_factory
from channels import Channel, Settings
from virtual_tv.discovery import Media


class FolderBannerBoundaryTests(app_test_support.AppTestCase):
    def setUp(self):
        super().setUp()
        self.channel = Channel(1, 'Folder', 'directory', '/folder', shuffle=False)
        self.store.save(Settings(False, 1, (self.channel,)))
        discovery = patch('app.discovery_worker.Discovery')
        self.service = discovery.start()
        self.addCleanup(discovery.stop)
        async def directory(_source):
            return (Media('/a', 'a', 10), Media('/b', 'b', 10))
        self.service.return_value.directory.side_effect = directory
        clock = patch('main.time')
        self.clock = clock.start()
        self.clock.monotonic.return_value = 100
        self.addCleanup(clock.stop)
        session = patch('main.Session', side_effect=session_factory(FixedRandom(0.5)))
        session.start()
        self.addCleanup(session.stop)

    def ready_folder(self):
        window = self.window()
        window.show()
        self.wait_for(lambda: window.timeline is not None and not window.discovery_workers)
        self.assertEqual(window.video.loads, ['/a'])
        window.video.handoff.status = ('loaded', None)
        window.tick()
        self.assertEqual(window.live_channel, self.channel)
        self.assertEqual(window.hud._display, (1, 'Folder', 'live'))
        window.hud.hide()
        self.clock.monotonic.return_value = 105
        return window

    def test_failed_folder_items_retry_three_times_before_offline(self):
        window = self.ready_folder()
        self.clock.monotonic.return_value = 100
        for attempt in range(1, 4):
            window.video.handoff.status = ('error', 'unavailable')
            window.tick()
            self.assertEqual(window.virtual_failures, attempt)
            if attempt < 3:
                self.assertEqual(window.hud._display[2], 'loading')
                self.assertIsNone(window.offline_static)
            else:
                self.assertEqual(window.hud._display[2], 'offline')

    def test_normal_boundary_keeps_hidden_banner_hidden(self):
        window = self.ready_folder()
        window.tick()
        self.assertEqual(window.video.loads, ['/a', '/b'])
        self.assertEqual(window.hud._display, (1, 'Folder', 'loading'))
        self.assertTrue(window.hud.isHidden())
        window.video.handoff.status = ('loaded', None)
        window.tick()
        self.assertEqual(window.hud._display, (1, 'Folder', 'live'))
        self.assertTrue(window.hud.isHidden())

    def test_old_player_disappears_before_boundary(self):
        window = self.ready_folder()
        window.video.handoff.current = None
        window.tick()
        self.assertEqual(window.video.loads, ['/a', '/b'])
        self.assertEqual(window.hud._display, (1, 'Folder', 'loading'))
        self.assertTrue(window.hud.isHidden(), 'automatic folder boundary revealed the hidden banner')

    def test_old_player_disappears_during_boundary(self):
        window = self.ready_folder()
        window.tick()
        self.assertEqual(window.video.loads, ['/a', '/b'])
        self.assertTrue(window.hud.isHidden())
        window.video.handoff.current = None
        window.tick()
        self.assertEqual(window.hud._display, (1, 'Folder', 'loading'))
        self.assertTrue(window.hud.isHidden())
        window.video.handoff.status = ('loaded', None)
        window.tick()
        self.assertEqual(window.hud._display, (1, 'Folder', 'live'))
        self.assertTrue(window.hud.isHidden())


if __name__ == '__main__':
    unittest.main()
