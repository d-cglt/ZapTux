"""Regression tests for packaged video decode and Python import checks."""

import importlib.util
import os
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
