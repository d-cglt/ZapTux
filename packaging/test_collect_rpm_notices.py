import importlib.util
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location('notices', Path(__file__).with_name('collect-rpm-notices.py'))
assert spec is not None and spec.loader is not None
notices = importlib.util.module_from_spec(spec)
spec.loader.exec_module(notices)


class CollectNoticesTest(unittest.TestCase):
    def test_inventory_and_artifact_mismatch(self):
        expected, packages = notices.parse_inventory(notices.INVENTORY.read_text())
        self.assertEqual(len(expected), 64)
        self.assertIn('qt6-qtcharts', [package[0] for package in packages])
        with tempfile.TemporaryDirectory() as tmp:
            image = Path(tmp) / 'image'
            image.write_bytes(b'not the audited image')
            output = Path(tmp) / 'out'
            with self.assertRaisesRegex(ValueError, 'artifact hash'):
                notices.collect(image, output)
            self.assertFalse(output.exists())

    def test_architecture_is_included_in_rpm_queries(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            image = root / 'image'
            image.write_bytes(b'image')
            inventory = root / 'inventory'
            inventory.write_text(
                f'Artifact SHA-256: {notices.digest(image)}\n'
                'RPM-MATCHED BUNDLED FILES (owner | epoch:version-release.arch | RPM license)\n'
                'foo | 0:1-1.x86_64 | MIT [1 files]\nPROJECT FILES MATCHING\n')
            with patch.object(notices, 'rpm', side_effect=['0:1-1.x86_64\nfoo.src.rpm\nurl\n', '']) as query:
                self.assertEqual(notices.collect(image, root / 'out', inventory), 1)
            self.assertEqual(query.call_args_list[0].args[-1], 'foo.x86_64')
            self.assertEqual(query.call_args_list[1].args[-1], 'foo.x86_64')
            self.assertIn('No installed RPM license files', (root / 'out/REVIEW.txt').read_text())


if __name__ == '__main__':
    unittest.main()
