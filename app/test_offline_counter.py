"""Controller tests for offline availability observations."""

from dataclasses import asdict, replace
from datetime import date
from unittest.mock import patch

from PySide6.QtWidgets import QDialog

from app import app_test_support
from channels import Channel, ConfigError, Settings


class OfflineCounterTests(app_test_support.AppTestCase):
    def setUp(self):
        super().setUp()
        self.one = Channel(1, 'One', 'file', '/one')
        self.two = Channel(2, 'Two', 'file', '/two')
        self.store.save(Settings(False, 1, (self.one, self.two)))
        self.w = self.window()

    def metadata(self):
        channel = self.store.load().channels[0]
        return channel.offline_count, channel.offline_last_date

    def test_counts_only_newer_days_and_persists(self):
        for day in ('2024-02-28', '2024-02-28', '2024-02-27', '2024-02-29', '2024-03-01'):
            self.w.observe_channel(self.one, False, day)
        self.assertEqual(self.metadata(), (3, '2024-03-01'))
        self.assertEqual(self.w.settings.channels[0].offline_count, 3)
        self.assertEqual(self.store.load().channels[1].offline_count, 0)

    def test_default_date_and_live_reset_preserves_last_date(self):
        with patch('main.date') as clock:
            clock.today.return_value = date(2024, 3, 1)
            self.w.observe_channel(self.one, False)
        self.assertEqual(self.metadata(), (1, '2024-03-01'))
        self.w.observe_channel(self.one, True, '2024-03-01')
        self.assertEqual(self.metadata(), (0, '2024-03-01'))
        self.w.observe_channel(self.one, False, '2024-03-01')
        self.assertEqual(self.metadata(), (0, '2024-03-01'))
        self.w.observe_channel(self.one, False, '2024-03-02')
        self.assertEqual(self.metadata(), (1, '2024-03-02'))

    def test_ignores_missing_stale_and_closing_observations(self):
        with patch.object(self.w, 'persist', wraps=self.w.persist) as persist:
            self.w.observe_channel(None, False, '2024-03-01')
            self.w.observe_channel(replace(self.one, source='/changed'), False, '2024-03-01')
            self.w.observe_channel(self.one, True, '2024-03-01')
            self.w.closing = True
            try:
                self.w.observe_channel(self.one, False, '2024-03-01')
            finally:
                self.w.closing = False
            persist.assert_not_called()
        self.assertEqual(self.metadata(), (0, None))

    def test_deactivation_threshold_selects_next_active_and_clears_session(self):
        inactive = Channel(3, 'Inactive', 'file', '/three', active=False)
        four = Channel(4, 'Four', 'file', '/four')
        self.w.persist(replace(self.w.settings, channels=(self.one, self.two, inactive, four),
                               last_channel=2, auto_remove_after=2))
        self.w.select(2)
        self.w.sessions[self.two] = object()
        self.w.observe_channel(self.two, False, '2024-03-01')
        self.assertIn(self.two, self.w.sessions)
        self.w.observe_channel(self.two, False, '2024-03-02')
        saved = self.store.load().channels
        self.assertEqual([c.number for c in saved], [1, 2, 3, 4])
        self.assertFalse(saved[1].active)
        self.assertEqual(saved[1].offline_count, 2)
        self.assertEqual(self.store.load().last_channel, 4)
        self.assertNotIn(self.two, self.w.sessions)
        self.assertEqual(self.w.selected, 2)
        self.app.processEvents()
        self.assertEqual(self.w.selected, 4)

    def test_deactivation_wraps_and_handles_no_active_channels(self):
        for channels, expected in (((self.one, self.two), 1), ((self.two,), None)):
            with self.subTest(expected=expected):
                self.w.persist(replace(self.w.settings, channels=channels, last_channel=2, auto_remove_after=1))
                self.w.select(2)
                self.w.observe_channel(self.two, False, '2024-03-01')
                self.assertEqual(self.store.load().last_channel, expected)
                self.app.processEvents()
                self.assertEqual(self.w.selected, expected)

    def test_failed_save_does_not_deactivate_or_select(self):
        self.w.persist(replace(self.w.settings, auto_remove_after=1))
        self.w.sessions[self.one] = object()
        with patch.object(self.store, 'save', side_effect=ConfigError('save failed')), \
             patch('main.QMessageBox.warning') as warning:
            self.w.observe_channel(self.one, False, '2024-03-01')
        warning.assert_called_once()
        self.assertEqual(self.metadata(), (0, None))
        self.assertEqual(self.w.settings.channels[0].offline_count, 0)
        self.assertTrue(self.w.settings.channels[0].active)
        self.assertIn(self.one, self.w.sessions)
        self.w.sessions.pop(self.one)
        self.app.processEvents()
        self.assertEqual(self.w.selected, 1)

    def test_observations_are_queued_while_setup_is_open(self):
        self.w.setup_open = True
        self.w.observe_channel(self.one, False, '2024-03-01')
        self.w.observe_channel(self.one, True, '2024-03-02')
        self.assertEqual(self.w.deferred_availability,
                         [(self.one, False, '2024-03-01'), (self.one, True, '2024-03-02')])
        self.assertEqual(self.metadata(), (0, None))
        self.w.setup_open = False

    def test_setup_defers_observations_and_applies_them_after_cancel(self):
        with patch('main.SetupDialog') as dialog:
            def observe_during_dialog():
                self.w.observe_channel(self.one, False, '2024-03-01')
                self.assertEqual(self.metadata(), (0, None))
                return QDialog.DialogCode.Rejected

            dialog.return_value.exec.side_effect = observe_during_dialog
            self.w.open_setup()
        self.assertEqual(self.metadata(), (1, '2024-03-01'))
        self.assertEqual(self.w.deferred_availability, [])

    def test_setup_recovered_channel_is_not_deactivated_or_switched(self):
        self.w.persist(replace(self.w.settings, auto_remove_after=1))
        with patch('main.SetupDialog') as dialog:
            def observe_during_dialog():
                self.w.observe_channel(self.one, False, '2024-03-01')
                self.w.observe_channel(self.one, True, '2024-03-01')
                return QDialog.DialogCode.Rejected
            dialog.return_value.exec.side_effect = observe_during_dialog
            self.w.open_setup()
        self.app.processEvents()
        saved = self.store.load()
        self.assertTrue(saved.channels[0].active)
        self.assertEqual((saved.channels[0].offline_count, saved.channels[0].offline_last_date), (0, '2024-03-01'))
        self.assertEqual((saved.last_channel, self.w.selected), (1, 1))

    def test_setup_later_offline_observation_still_deactivates(self):
        self.w.persist(replace(self.w.settings, auto_remove_after=1))
        with patch('main.SetupDialog') as dialog:
            def observe_during_dialog():
                self.w.observe_channel(self.one, False, '2024-03-01')
                self.w.observe_channel(self.one, True, '2024-03-01')
                self.w.observe_channel(self.one, False, '2024-03-02')
                return QDialog.DialogCode.Rejected
            dialog.return_value.exec.side_effect = observe_during_dialog
            self.w.open_setup()
        self.app.processEvents()
        saved = self.store.load()
        self.assertFalse(saved.channels[0].active)
        self.assertEqual(saved.channels[0].offline_count, 1)
        self.assertEqual((saved.last_channel, self.w.selected), (2, 2))

    def test_setup_other_channel_recovery_does_not_prevent_deactivation(self):
        self.w.persist(replace(self.w.settings, auto_remove_after=1))
        with patch('main.SetupDialog') as dialog:
            def observe_during_dialog():
                self.w.observe_channel(self.one, False, '2024-03-01')
                self.w.observe_channel(self.two, True, '2024-03-01')
                return QDialog.DialogCode.Rejected
            dialog.return_value.exec.side_effect = observe_during_dialog
            self.w.open_setup()
        self.app.processEvents()
        saved = self.store.load()
        self.assertFalse(saved.channels[0].active)
        self.assertEqual((saved.last_channel, self.w.selected), (2, 2))

    def test_setup_live_observation_does_not_reactivate_inactive_channel(self):
        inactive = replace(self.one, active=False, offline_count=1)
        self.w.persist(replace(self.w.settings, channels=(inactive, self.two), auto_remove_after=1))
        with patch('main.SetupDialog') as dialog:
            def observe_during_dialog():
                self.w.observe_channel(inactive, False, '2024-03-01')
                self.w.observe_channel(inactive, True, '2024-03-01')
                return QDialog.DialogCode.Rejected
            dialog.return_value.exec.side_effect = observe_during_dialog
            self.w.open_setup()
        saved = self.store.load().channels[0]
        self.assertFalse(saved.active)
        self.assertEqual(saved.offline_count, 0)

    def test_setup_save_revalidates_queued_observation_against_source(self):
        for change_source in (False, True):
            with self.subTest(change_source=change_source):
                self.w.persist(replace(self.w.settings, channels=(self.one, self.two)))
                data = asdict(self.w.settings)
                data['channels'] = list(data['channels'])
                data['separators'] = list(data['separators'])
                if change_source:
                    data['channels'][0]['source'] = '/replacement'
                with patch('main.SetupDialog') as dialog:
                    def observe_during_dialog():
                        self.w.observe_channel(self.one, False, '2024-03-01')
                        return QDialog.DialogCode.Accepted
                    dialog.return_value.exec.side_effect = observe_during_dialog
                    dialog.return_value.result_settings.return_value = data
                    self.w.open_setup()
                self.assertEqual(self.store.load().channels[0].offline_count, 0 if change_source else 1)
