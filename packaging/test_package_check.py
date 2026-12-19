"""Regression tests for packaged video decode and Python import checks."""

import hashlib
import importlib.util
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('package_check', Path(__file__).with_name('package-check.py'))
assert spec is not None and spec.loader is not None
package_check = importlib.util.module_from_spec(spec)
spec.loader.exec_module(package_check)


class VideoDecodeTests(unittest.TestCase):
    def test_successful_exit_without_frame_fails(self):
        with patch.object(package_check.subprocess, 'run'), \
             self.assertRaisesRegex(RuntimeError, 'decoded video frame'):
            package_check.check_video_decode(Path('fixture.mp4'))

    def test_empty_frame_fails(self):
        def run(command, **kwargs):
            directory = next(arg.split('=', 1)[1] for arg in command if arg.startswith('--vo-image-outdir='))
            (Path(directory) / '00000001.png').touch()
        with patch.object(package_check.subprocess, 'run', side_effect=run), \
             self.assertRaisesRegex(RuntimeError, 'decoded video frame'):
            package_check.check_video_decode(Path('fixture.mp4'))

    def test_nonempty_frame_succeeds(self):
        def run(command, **kwargs):
            directory = next(arg.split('=', 1)[1] for arg in command if arg.startswith('--vo-image-outdir='))
            (Path(directory) / '00000001.png').write_bytes(b'frame')
        with patch.object(package_check.subprocess, 'run', side_effect=run):
            package_check.check_video_decode(Path('fixture.mp4'))


class EjsSolveTests(unittest.TestCase):
    def test_runs_raw_player_challenges_with_the_specified_node(self):
        expected = {'type': 'result', 'responses': [
            {'type': 'result', 'data': {'abcde': 'edcba'}},
            {'type': 'result', 'data': {'pqrst': 'tsrqp'}}]}
        result = subprocess.CompletedProcess([], 0, json.dumps(expected), '')
        with patch.dict(os.environ, {'NODE_OPTIONS': '--require ./malicious.js', 'NODE_PATH': '.'}), \
                patch.object(package_check.subprocess, 'run', return_value=result) as run:
            package_check.check_ejs_solve('/bundled path/node', 'core-script', 'lib-script')
        command = run.call_args.args[0]
        self.assertEqual(command, ['/bundled path/node', '--experimental-permission',
                                   '--no-warnings=ExperimentalWarning', '-'])
        self.assertIn('"type": "player"', run.call_args.kwargs['input'])
        self.assertIn('"challenges": ["abcde"]', run.call_args.kwargs['input'])
        self.assertIn('core-script', run.call_args.kwargs['input'])
        self.assertIn('lib-script', run.call_args.kwargs['input'])
        self.assertEqual(run.call_args.kwargs['timeout'], 15)
        self.assertNotIn('NODE_OPTIONS', run.call_args.kwargs['env'])
        self.assertNotIn('NODE_PATH', run.call_args.kwargs['env'])

    def test_rejects_bad_json_wrong_result_nonzero_exit_and_stderr(self):
        good = {'type': 'result', 'responses': [
            {'type': 'result', 'data': {'abcde': 'edcba'}},
            {'type': 'result', 'data': {'pqrst': 'tsrqp'}}]}
        cases = [(0, 'not json', ''), (0, json.dumps({'type': 'error'}), ''),
                 (1, json.dumps(good), ''), (0, json.dumps(good), 'node error')]
        for code, output, error in cases:
            with self.subTest(code=code, output=output, error=error), \
                    patch.object(package_check.subprocess, 'run',
                                 return_value=subprocess.CompletedProcess([], code, output, error)):
                with self.assertRaises(RuntimeError):
                    package_check.check_ejs_solve('/node', 'core', 'lib')
        with patch.object(package_check.subprocess, 'run', side_effect=subprocess.TimeoutExpired('/node', 15)):
            with self.assertRaises(subprocess.TimeoutExpired):
                package_check.check_ejs_solve('/node', 'core', 'lib')

    def test_isolated_child_ignores_hostile_working_directory(self):
        with tempfile.TemporaryDirectory(prefix='ejs bundle ') as tmp:
            root = Path(tmp)
            usr = root / 'usr'
            share, site, bindir = usr / 'share', usr / 'lib/python-site', usr / 'bin'
            for path in (share, site, bindir):
                path.mkdir(parents=True)
            check_file = share / 'zaptux-package-check.py'
            shutil.copyfile(Path(__file__).with_name('package-check.py'), check_file)
            for name in ('yt_dlp_ejs', 'yt_dlp_ejs/yt', 'yt_dlp', 'yt_dlp/extractor',
                         'yt_dlp/extractor/youtube', 'yt_dlp/extractor/youtube/jsc',
                         'yt_dlp/extractor/youtube/jsc/_builtin'):
                directory = site / name
                directory.mkdir(exist_ok=True)
                (directory / '__init__.py').touch()
            (site / 'yt_dlp_ejs/__init__.py').write_text('version="0.8.0"\n')
            (site / 'yt_dlp_ejs/yt/solver.py').write_text('def core(): return "core"\ndef lib(): return "lib"\n')
            hashes = {name: hashlib.sha3_512(value.encode()).hexdigest()
                      for name, value in (('yt.solver.core.min.js', 'core'), ('yt.solver.lib.min.js', 'lib'))}
            (site / 'yt_dlp/extractor/youtube/jsc/_builtin/vendor.py').write_text(
                f'VERSION="0.8.0"\nHASHES={hashes!r}\n')
            node = bindir / 'node'
            node.write_text('#!/bin/sh\ncat >/dev/null\nprintf \'%s\\n\' '
                            '\'{"type":"result","responses":[{"type":"result","data":{"abcde":"edcba"}},'
                            '{"type":"result","data":{"pqrst":"tsrqp"}}]}\'\n')
            node.chmod(0o755)
            bad = root / 'hostile'
            bad.mkdir()
            for name in ('yt_dlp.py', 'yt_dlp_ejs.py'):
                (bad / name).write_text('raise RuntimeError("imported working directory")\n')
            with patch.object(package_check, '__file__', str(check_file)), \
                    patch.object(package_check.subprocess, 'run') as run:
                package_check.check_ejs_execution()
            command = run.call_args.args[0]
            self.assertEqual(command[1:3], ['-I', '-c'])
            env = dict(os.environ, PYTHONPATH=str(bad))
            subprocess.run(command, cwd=bad, env=env, check=True, timeout=30)
            vendor = site / 'yt_dlp/extractor/youtube/jsc/_builtin/vendor.py'
            vendor.write_text(f'VERSION="incorrect"\nHASHES={hashes!r}\n')
            result = subprocess.run(command, cwd=bad, env=env, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('version does not match', result.stderr)
            vendor.write_text('VERSION="0.8.0"\nHASHES={"yt.solver.core.min.js": "incorrect"}\n')
            result = subprocess.run(command, cwd=bad, env=env, capture_output=True, text=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('script does not match', result.stderr)


class YtDlpProviderTests(unittest.TestCase):
    def test_runs_bundled_launcher_with_local_provider_fixture_and_isolated_options(self):
        def run(command, **kwargs):
            self.assertEqual(command[0], '/bundle/usr/bin/yt-dlp')
            self.assertIn('--ignore-config', command)
            self.assertIn('--no-plugin-dirs', command)
            self.assertIn('--no-cache-dir', command)
            self.assertEqual(command[-2:], ['--', 'zaptux-ejs:fixture'])
            directory = Path(command[command.index('--plugin-dirs') + 1])
            source = (directory / 'fixture/yt_dlp_plugins/extractor/zaptux_ejs_fixture.py').read_text()
            self.assertIn('initialize_jsc_director(self)', source)
            self.assertIn('self._jsc_director.bulk_solve(requests)', source)
            self.assertIn('ScriptSource.PYPACKAGE', source)
            self.assertIn("NODE = '/bundle/usr/bin/node'", source)
            self.assertNotIn('NODE_OPTIONS', kwargs['env'])
            self.assertNotIn('NODE_PATH', kwargs['env'])
            self.assertNotIn('YTDLP_NO_PLUGINS', kwargs['env'])
            self.assertEqual(kwargs['timeout'], 40)
            return subprocess.CompletedProcess(command, 0, 'fixture\n', '')
        with patch.object(package_check, '__file__', '/bundle/usr/share/zaptux-package-check.py'), \
                patch.dict(os.environ, {'NODE_OPTIONS': '--require ./bad', 'NODE_PATH': '.',
                                        'YTDLP_NO_PLUGINS': '1'}), \
                patch.object(package_check.subprocess, 'run', side_effect=run):
            package_check.check_yt_dlp_provider()

    def test_provider_failure_wrong_result_and_timeout_fail_the_check(self):
        cases = (subprocess.CompletedProcess([], 1, '', 'provider failed'),
                 subprocess.CompletedProcess([], 0, 'wrong result\n', ''),
                 subprocess.TimeoutExpired('yt-dlp', 40))
        for result in cases:
            with self.subTest(result=result), patch.object(package_check.subprocess, 'run',
                    side_effect=result if isinstance(result, Exception) else None,
                    return_value=result):
                with self.assertRaises((RuntimeError, subprocess.TimeoutExpired)):
                    package_check.check_yt_dlp_provider()


class YtDlpRuntimeTests(unittest.TestCase):
    def test_requires_offline_file_failure_with_bundled_node_and_ejs(self):
        good = subprocess.CompletedProcess([], 1, '',
            '[debug] JS runtimes: node-22.15.0\n'
            '[debug] Optional libraries: yt_dlp_ejs-0.8.0\n'
            'ERROR: file:// URLs are disabled\n')
        with patch.object(package_check.subprocess, 'run', return_value=good) as run:
            package_check.check_yt_dlp_runtime()
        self.assertIn('--ignore-config', run.call_args.args[0])
        self.assertEqual(run.call_args.args[0][-2:], ['--', 'file:///zaptux-package-check'])
        for stderr in ('file:// URLs are disabled', good.stderr.replace('node-', 'deno-'),
                       good.stderr.replace('yt_dlp_ejs-0.8.0', 'missing')):
            with self.subTest(stderr=stderr), patch.object(package_check.subprocess, 'run',
                    return_value=subprocess.CompletedProcess([], 1, '', stderr)):
                with self.assertRaisesRegex(RuntimeError, 'EJS/Node'):
                    package_check.check_yt_dlp_runtime()


class PythonImportTests(unittest.TestCase):
    def test_child_ignores_working_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good, bad = root / 'good', root / 'bad'
            bad.mkdir()
            (bad / 'app.py').write_text('raise RuntimeError("imported working directory")\n')
            for name in ('app/main.py', 'app/offline_probe.py', 'mpv_handoff/worker.py', 'setup_ui/dialog.py'):
                path = good / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.touch()
            with patch.object(package_check.subprocess, 'run') as run:
                package_check.check_python_imports()
            command = run.call_args.args[0]
            self.assertEqual(run.call_args.kwargs, {'check': True, 'timeout': 15})
            env = dict(os.environ, PYTHONPATH=str(good))
            subprocess.run(command, cwd=bad, env=env, check=True, timeout=15)


if __name__ == '__main__':
    unittest.main()
