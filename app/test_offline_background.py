"""Qt controller tests for background offline checks."""

from dataclasses import replace
from datetime import date
from typing import Any, cast
from unittest.mock import Mock, patch

from PySide6.QtCore import QObject, Signal

from app import app_test_support
from channels import Channel, Settings


class MockProbeWorker(QObject):
    finished = Signal()

    def __init__(self, channel, parent=None):
        super().__init__(parent)
        self.channel = channel
        self.result = None
        self.start = Mock()
        self.cancel = Mock()
        self.deleteLater = Mock()

    def complete(self, result):
        self.result = result
        self.finished.emit()


class OfflineBackgroundTests(app_test_support.AppTestCase):
    def setUp(self):
        super().setUp()
        self.today = date(2024, 3, 10)
        self.selected = Channel(1, 'Selected', 'file', '/selected', offline_count=1,
                                offline_last_date='2024-03-01')
        self.due = Channel(2, 'Due', 'file', '/due', offline_count=2,
                           offline_last_date='2024-03-07')
        self.store.save(Settings(False, 1, (self.selected, self.due), offline_check_interval_days=3))
        self.w = self.window()
        self.w.timer.stop()
        self.w.offline_check_timer.stop()
        worker_patcher = patch('main.OfflineProbeWorker', side_effect=MockProbeWorker)
        self.worker_factory = worker_patcher.start()
        self.addCleanup(worker_patcher.stop)
        clock_patcher = patch('main.date', wraps=date)
        self.clock = clock_patcher.start()
        self.clock.today.return_value = self.today
        self.addCleanup(clock_patcher.stop)

    def tearDown(self):
        if self.w.offline_probe_worker is not None:
            cast(Any, self.w.offline_probe_worker).complete(None)
        super().tearDown()

    def check(self) -> Any:
        self.w.check_offline_channels()
        return self.w.offline_probe_worker

    def test_due_boundary_skips_selected_and_starts_only_one_worker(self):
        another = Channel(3, 'Another', 'file', '/another', offline_count=1,
                          offline_last_date='2024-03-01')
        self.w.settings = replace(self.w.settings, channels=(self.selected, self.due, another))
        worker = self.check()
        self.assertIsNotNone(worker)
        self.worker_factory.assert_called_once_with(self.due, self.w)
        worker.start.assert_called_once_with()
        self.assertEqual(worker.availability_generation, self.w.availability_generation)
        self.assertIs(self.check(), worker)
        self.worker_factory.assert_called_once()
        worker.complete(None)
        self.assertIsNone(self.w.offline_probe_worker)
        worker.deleteLater.assert_called_once_with()
        next_worker = self.check()
        self.assertEqual(next_worker.channel.number, 3)

    def test_ineligible_channels_and_disabled_or_setup_are_skipped(self):
        candidates = (
            self.selected,
            replace(self.due, offline_count=0),
            replace(self.due, number=3, offline_last_date=None),
            replace(self.due, number=4, offline_last_date='2024-03-08'),
            replace(self.due, number=5, offline_last_date='2024-03-11'),
            replace(self.due, number=6, active=False),
        )
        self.w.settings = replace(self.w.settings, channels=candidates)
        self.assertIsNone(self.check())
        self.w.settings = replace(self.w.settings, channels=(self.selected, self.due),
                                  offline_check_interval_days=0)
        self.assertIsNone(self.check())
        self.w.settings = replace(self.w.settings, offline_check_interval_days=3)
        self.w.setup_open = True
        try:
            self.assertIsNone(self.check())
        finally:
            self.w.setup_open = False
        self.worker_factory.assert_not_called()

    def test_finished_signal_applies_results_without_playback_or_ui_changes(self):
        for result, expected_count in ((False, 3), (True, 0)):
            with self.subTest(result=result):
                self.w.settings = replace(self.w.settings, channels=(self.selected, self.due))
                self.w.offline_probe_attempts.clear()
                worker = self.check()
                selected = self.w.selected
                current_widget = self.w.stack.currentWidget()
                status = self.w.status.text()
                loads = list(self.w.video.loads)
                with (patch.object(self.w, 'observe_channel', wraps=self.w.observe_channel) as observe,
                      patch.object(self.w, 'select', wraps=self.w.select) as select,
                      patch.object(self.w.video, 'load_file', wraps=self.w.video.load_file) as load,
                      patch.object(self.w.video, 'stop', wraps=self.w.video.stop) as stop,
                      patch.object(self.w, 'show_status', wraps=self.w.show_status) as show_status):
                    worker.complete(result)
                    observe.assert_called_once_with(self.due, result, quiet=True)
                    select.assert_not_called()
                    load.assert_not_called()
                    stop.assert_not_called()
                    show_status.assert_not_called()
                self.assertEqual(self.w.settings.channels[1].offline_count, expected_count)
                self.assertEqual(self.store.load().channels[1].offline_count, expected_count)
                self.assertEqual(self.w.selected, selected)
                self.assertIs(self.w.stack.currentWidget(), current_widget)
                self.assertEqual(self.w.status.text(), status)
                self.assertEqual(self.w.video.loads, loads)
                self.assertIsNone(self.w.offline_probe_worker)
                worker.deleteLater.assert_called_once_with()

    def test_background_threshold_deactivates_only_after_successful_save(self):
        self.w.persist(replace(self.w.settings, auto_remove_after=3))
        worker = self.check()
        worker.complete(False)
        channels = self.store.load().channels
        self.assertEqual([c.number for c in channels], [1, 2])
        self.assertFalse(channels[1].active)
        self.assertEqual(channels[1].offline_count, 3)
        self.assertEqual(self.w.selected, 1)

    def test_background_save_failure_is_silent_and_does_not_deactivate(self):
        from channels import ConfigError
        self.w.persist(replace(self.w.settings, auto_remove_after=3))
        worker = self.check()
        with patch.object(self.store, 'save', side_effect=ConfigError('failed')), \
             patch('main.QMessageBox.warning') as warning:
            worker.complete(False)
        warning.assert_not_called()
        self.assertEqual(self.store.load().channels[1].offline_count, 2)
        self.assertEqual(self.w.settings.channels[1].offline_count, 2)
        self.assertTrue(self.w.settings.channels[1].active)

    def test_inconclusive_is_throttled_for_the_day_and_retried_next_day(self):
        worker = self.check()
        with patch.object(self.w, 'observe_channel', wraps=self.w.observe_channel) as observe:
            worker.complete(None)
            observe.assert_not_called()
        self.assertEqual(self.store.load().channels[1].offline_count, 2)
        self.assertIsNone(self.check())
        self.worker_factory.assert_called_once()
        self.clock.today.return_value = date(2024, 3, 11)
        self.assertEqual(self.check().channel.number, self.due.number)
        self.assertEqual(self.worker_factory.call_count, 2)

    def test_obsolete_results_are_ignored(self):
        for case in ('generation', 'source', 'removed', 'metadata', 'inactive',
                     'selected', 'disabled', 'setup', 'closing'):
            with self.subTest(case=case):
                self.w.settings = replace(self.w.settings, channels=(self.selected, self.due),
                                          offline_check_interval_days=3)
                self.w.selected = self.selected.number
                self.w.offline_probe_attempts.clear()
                worker = self.check()
                if case == 'generation':
                    self.w.availability_generation += 1
                elif case == 'source':
                    self.w.settings = replace(self.w.settings, channels=(self.selected, replace(self.due, source='/new')))
                elif case == 'removed':
                    self.w.settings = replace(self.w.settings, channels=(self.selected,))
                elif case == 'metadata':
                    self.w.settings = replace(self.w.settings, channels=(self.selected, replace(self.due, offline_count=3)))
                elif case == 'inactive':
                    self.w.settings = replace(self.w.settings, channels=(self.selected, replace(self.due, active=False)))
                elif case == 'selected':
                    self.w.selected = self.due.number
                elif case == 'disabled':
                    self.w.settings = replace(self.w.settings, offline_check_interval_days=0)
                elif case == 'setup':
                    self.w.setup_open = True
                elif case == 'closing':
                    self.w.closing = True
                try:
                    with patch.object(self.w, 'observe_channel', wraps=self.w.observe_channel) as observe:
                        worker.complete(False)
                        observe.assert_not_called()
                    self.assertIsNone(self.w.offline_probe_worker)
                    worker.deleteLater.assert_called_once_with()
                    self.assertEqual(self.store.load().channels[1].offline_count, 2)
                finally:
                    self.w.setup_open = False
                    self.w.closing = False
