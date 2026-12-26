"""Headless coverage of the completed-shutdown process replacement boundary."""

import io
import tempfile
import unittest
from contextlib import redirect_stderr
from unittest.mock import patch

import main


class RestartLaunchTests(unittest.TestCase):
    def run_main(self, *, requested=True, complete=True, appimage=False, failure=None):
        environment = {'APPIMAGE': '/tmp/ZapTux.AppImage'} if appimage else {}
        with patch.dict('os.environ', environment, clear=True), \
                patch('main.QApplication') as application, patch('main.Window') as window_type, \
                patch('main.ConfigStore'), patch('main.prefer_xwayland', return_value=False), \
                patch('main.QStandardPaths.writableLocation', return_value='/tmp'), \
                patch('main.configure_audio_log'), patch('main.os.execv', side_effect=failure) as execute, \
                patch('main.QMessageBox.critical') as critical, \
                patch.object(main.sys, 'executable', '/opt/python'), \
                patch.object(main.sys, 'orig_argv', ['/alias/python', '-X', 'dev', '-m', 'app.main', '--test']):
            window = window_type.return_value
            window.restart_requested = requested
            window.shutdown_complete = complete
            application.return_value.exec.return_value = 7
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                result = main.main()
            return result, execute.call_args_list, critical.call_args_list, stderr.getvalue()

    def test_exec_restart_uses_a_new_private_log_for_the_same_pid(self):
        with tempfile.TemporaryDirectory() as directory, \
                patch('main.os.getpid', return_value=12345), \
                patch('main.logging.getLogger') as get_logger:
            first = main.configure_audio_log(directory)
            second = main.configure_audio_log(directory)
            handlers = [call.args[0] for call in get_logger.return_value.addHandler.call_args_list]
            try:
                self.assertEqual(first.name, 'audio-12345.log')
                self.assertEqual(second.name, 'audio-12345-1.log')
                self.assertTrue(first.is_file())
                self.assertTrue(second.is_file())
                self.assertEqual(first.stat().st_mode & 0o777, 0o600)
                self.assertEqual(second.stat().st_mode & 0o777, 0o600)
            finally:
                for handler in handlers:
                    handler.stream.close()
                    handler.close()

    def test_completed_restart_uses_captured_interpreter_and_original_arguments(self):
        result, calls, critical, stderr = self.run_main()
        self.assertEqual(result, 7)  # execv does not return outside this mock
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0].args, ('/opt/python', ('/alias/python', '-X', 'dev', '-m', 'app.main', '--test')))
        self.assertFalse(critical)
        self.assertEqual(stderr, '')

    def test_no_exec_without_request_or_completed_shutdown_or_in_appimage(self):
        for options in ({'requested': False}, {'complete': False}, {'appimage': True}):
            with self.subTest(options=options):
                result, calls, critical, _ = self.run_main(**options)
                self.assertEqual(result, 7)
                self.assertFalse(calls)
                self.assertFalse(critical)

    def test_exec_failure_reports_stderr_and_gui(self):
        result, calls, critical, stderr = self.run_main(failure=OSError('denied'))
        self.assertEqual(result, 1)
        self.assertEqual(len(calls), 1)
        self.assertIn('denied', stderr)
        self.assertIn('restart manually', stderr)
        self.assertIn('denied', critical[0].args[2])


if __name__ == '__main__':
    unittest.main()
