import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


class LaunchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='zaptux launch ')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'scripts').mkdir()
        (self.root / 'bin').mkdir()
        self.launch = self.root / 'scripts/launch.sh'
        shutil.copy2(Path(__file__).with_name('launch.sh'), self.launch)
        self.hw_launch = self.root / 'scripts/launch-hw.sh'
        shutil.copy2(Path(__file__).with_name('launch-hw.sh'), self.hw_launch)
        python = self.root / 'bin/python3'
        python.write_text('#!/bin/sh\nprintf "%s\\n" "${ZAPTUX_STREAMLINK_SITE-unset}" "$@"\n'
                          'printf "renderer=%s native=%s\\n" "${ZAPTUX_GL_WORKER-unset}" "${ZAPTUX_NATIVE_VIDEO-unset}" >&2\n')
        python.chmod(0o755)
        self.env = os.environ.copy()
        self.env.pop('ZAPTUX_STREAMLINK_SITE', None)
        self.env.pop('ZAPTUX_GL_WORKER', None)
        self.env.pop('ZAPTUX_NATIVE_VIDEO', None)

        self.env['PATH'] = str(self.root / 'bin') + os.pathsep + os.defpath

    def launch_app(self, *args):
        return subprocess.run([str(self.launch), *args], env=self.env,
                              cwd='/', text=True, capture_output=True, timeout=5, check=False)

    def test_missing_stage_forwards_arguments_without_setting_site(self):
        result = self.launch_app('argument with spaces', '--example')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines(), ['unset', str(self.root / 'app/main.py'),
                                                       'argument with spaces', '--example'])

    def test_experimental_renderer_is_default_and_can_be_disabled(self):
        result = self.launch_app()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr.strip(), 'renderer=1 native=unset')
        self.env['ZAPTUX_GL_WORKER'] = '0'
        result = self.launch_app()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr.strip(), 'renderer=0 native=unset')

    def test_hw_launcher_requests_egl_and_forwards_arguments(self):
        self.env['ZAPTUX_GL_WORKER'] = '0'
        self.env['ZAPTUX_NATIVE_VIDEO'] = '0'
        result = subprocess.run([str(self.hw_launch), 'argument with spaces'], env=self.env,
                                cwd='/', text=True, capture_output=True, timeout=5, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr.strip(), 'renderer=1 native=1')
        self.assertEqual(result.stdout.splitlines(), ['unset', str(self.root / 'app/main.py'),
                                                       'argument with spaces'])

    def test_local_stage_is_selected_automatically(self):
        stage = self.root / 'build/streamlink-site'
        (stage / 'streamlink').mkdir(parents=True)
        result = self.launch_app()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[0], str(stage))

    def test_incomplete_stage_is_ignored(self):
        (self.root / 'build/streamlink-site').mkdir(parents=True)
        result = self.launch_app()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[0], 'unset')

    def test_explicit_stage_takes_precedence(self):
        (self.root / 'build/streamlink-site/streamlink').mkdir(parents=True)
        self.env['ZAPTUX_STREAMLINK_SITE'] = '/explicit stage'
        result = self.launch_app()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[0], '/explicit stage')

    def test_explicit_empty_value_is_preserved(self):
        (self.root / 'build/streamlink-site/streamlink').mkdir(parents=True)
        self.env['ZAPTUX_STREAMLINK_SITE'] = ''
        result = self.launch_app()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[0], '')


if __name__ == '__main__':
    unittest.main()
