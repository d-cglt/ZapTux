"""Shared fixtures for the app integration tests."""

import os
import tempfile
import threading
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from main import Window
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QApplication, QWidget

from channels import ConfigStore


class Handoff:
    def __init__(self):
        self._status: tuple[str, str | None] = ('idle', None)
        self.current = None
        self.generation = 0
        self.retired = set()

    @property
    def status(self):
        return self._status

    @status.setter
    def status(self, value):
        self._status = value
        if value[0] == 'loaded':
            self.current = object()


    def cancel_pending(self):
        if self.status[0] != 'loading':
            return False
        self.generation += 1
        self.status = ('idle', None)
        return True

    def finish(self, generation):
        if generation == self.generation and self.status[0] == 'loading':
            self.status = ('loaded', None)

class Video(QWidget):
    shutdown_finished = Signal()
    def __init__(self, parent):
        super().__init__(parent)
        self.setStyleSheet('background: black;')
        self.handoff = Handoff()
        self.extractor_hint = None
        self.loads = []
        self.load_options = []
        self.load_methods = []
        self.stopped = False
        self.defer_shutdown = False
        self.volume = 100
        self.render_resolution = 'auto'
        self.render_resolution_calls = []
        self.render_mode = None
        self.render_mode_calls = []
        self._session_render_cap = None
        self.metrics_enabled = False
        self.metrics_enabled_calls = []
        self.metrics_samples = 0
        self.metrics = self.empty_metrics()

    @staticmethod
    def empty_metrics():
        return {'enabled': False, 'player_epoch': 0, 'elapsed_seconds': 0.0,
                'frame_notifications': 0, 'coalesced_notifications': 0, 'gui_acquired_frames': 0,
                'gui_acquired_fps': 0.0, 'window_seconds': 0.0, 'window_gui_acquired_frames': 0,
                'window_gui_acquired_fps': 0.0, 'source_fps': None, 'target_fps': None, 'efficiency_percent': None,
                'render_size': None}

    def set_render_mode(self, value):
        self.render_mode = value
        self.render_mode_calls.append(value)

    def set_render_resolution(self, value):
        self.render_resolution_calls.append(value)
        if value != self.render_resolution:
            self._session_render_cap = None
        self.render_resolution = value

    def get_session_render_cap(self):
        return self._session_render_cap

    def restore_session_render_cap(self, cap):
        self._session_render_cap = cap

    def set_render_metrics_enabled(self, enabled):
        self.metrics_enabled_calls.append(enabled)
        if enabled and not self.metrics_enabled:
            self.metrics = self.empty_metrics()
        self.metrics_enabled = enabled
        self.metrics['enabled'] = enabled

    def sample_render_metrics(self):
        self.metrics_samples += 1
        return dict(self.metrics)

    @property
    def status(self):
        return self.handoff.status

    @property
    def current(self):
        return self.handoff.current


    def cancel_pending(self):
        self.extractor_hint = None
        return self.handoff.cancel_pending()

    def set_volume(self, value):
        self.volume = value

    def load_file(self, source, **options):
        self.load_methods.append('file')
        self._load(source, options)

    def load_live_race(self, path, timeout=60.0, *, youtube_max_height=0, frame_size=None):
        self.load_methods.append('live_race')
        options = {'timeout': timeout}
        if youtube_max_height:
            options['youtube_max_height'] = youtube_max_height
        if frame_size is not None:
            options['frame_size'] = frame_size
        self._load(path, options)

    def _load(self, source, options):
        self.extractor_hint = None
        self.loads.append(source)
        self.load_options.append(options)
        self.handoff.generation += 1
        self.handoff.status = ('loading', None)

    def fail_load(self, state='error', hint=None):
        self.extractor_hint = hint
        if (self.load_methods[-1] != 'live_race'
                and not self.load_options[-1].get('preserve_current_on_failure', False)):
            if self.handoff.current is not None:
                self.handoff.retired.add(self.handoff.current)
            self.handoff.current = None
        self.handoff.status = (state, None)

    def stop(self):
        self.handoff.cancel_pending()
        if self.handoff.current is not None:
            self.handoff.retired.add(self.handoff.current)
        self.handoff.current = None

    def shutdown(self):
        self.stopped = True
        self.handoff.cancel_pending()
        self.handoff.current = None
        if not self.defer_shutdown:
            QTimer.singleShot(0, self, self.shutdown_finished.emit)


class AppTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app = QApplication.instance() or QApplication([])
        if not isinstance(app, QApplication):
            raise TypeError('existing Qt application is not a QApplication')
        cls.app = app
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = ConfigStore(Path(self.temp.name) / 'settings.json')
        self.windows = []
        self.disk_condition = threading.Condition()
        self.disk_active = 0
        test = self

        class TrackedExecutor(ThreadPoolExecutor):
            def submit(self, *args, **kwargs):
                with test.disk_condition:
                    test.disk_active += 1
                try:
                    future = super().submit(*args, **kwargs)
                except BaseException:
                    with test.disk_condition:
                        test.disk_active -= 1
                        test.disk_condition.notify_all()
                    raise

                def finished(_future):
                    with test.disk_condition:
                        test.disk_active -= 1
                        test.disk_condition.notify_all()

                future.add_done_callback(finished)
                return future

        patcher = patch('app.discovery_worker.ThreadPoolExecutor', TrackedExecutor)
        patcher.start()
        self.addCleanup(patcher.stop)

    def wait_for_disk(self, timeout=5):
        with self.disk_condition:
            return self.disk_condition.wait_for(lambda: self.disk_active == 0, timeout)

    def tearDown(self):
        for window in self.windows:
            if window.closing and not window.shutdown_complete and window.video.defer_shutdown:
                window.video.shutdown_finished.emit()
            else:
                window.close()
            self.app.processEvents()
        try:
            self.wait_for(lambda: all(not window.discovery_workers and window.session_save_worker is None
                                      for window in self.windows))
            if not self.wait_for_disk():
                self.fail(f'disk operations did not finish; retained {self.temp.name}')
        except BaseException:
            # Keep the directory alive if a worker may still be using it.
            vars(self.temp)['_finalizer'].detach()
            raise
        self.temp.cleanup()

    def window(self):
        window = Window(self.store, Video, cache_path=Path(self.temp.name) / 'cache' / 'metadata.json')
        self.windows.append(window)
        return window

    def key(self, window, key):
        window.keyPressEvent(QKeyEvent(QKeyEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))

    def wait_for(self, predicate, timeout=3):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if predicate():
                return
            time.sleep(.005)
        self.fail('timed out waiting for discovery')

