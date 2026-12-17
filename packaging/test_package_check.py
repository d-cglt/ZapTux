"""Regression tests for the packaged video decode smoke check."""

import importlib.util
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


if __name__ == '__main__':
    unittest.main()
