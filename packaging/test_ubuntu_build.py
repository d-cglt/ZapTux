"""Focused tests for Ubuntu build isolation and input recording."""
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).parent
spec = importlib.util.spec_from_file_location('ubuntu_build_support', HERE / 'ubuntu-build-support.py')
assert spec is not None and spec.loader is not None
support = importlib.util.module_from_spec(spec)
spec.loader.exec_module(support)


class SourceManifestTests(unittest.TestCase):
    def make_source(self, root):
        for name in support.SOURCE_DIRS:
            (root / name).mkdir()
        for name in support.SOURCE_FILES:
            (root / name).write_text(name)
        (root / 'app/example.py').write_text('source')

    def test_records_regular_files_as_sha256sum_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self.make_source(root)
            (root / 'app/standalone.pyc').write_bytes(b'bytecode')
            stream = io.StringIO()
            support.write_manifest(root, stream)
            self.assertIn(hashlib.sha256(b'source').hexdigest() + '  app/example.py\n', stream.getvalue())
            self.assertIn(hashlib.sha256(b'bytecode').hexdigest() + '  app/standalone.pyc\n', stream.getvalue())
            manifest = root / 'manifest'
            manifest.write_text(stream.getvalue())
            subprocess.run(['sha256sum', '--quiet', '-c', str(manifest)], cwd=root, check=True, timeout=10)

    def test_rejects_file_and_directory_symlinks_instead_of_omitting_targets(self):
        for directory in (False, True):
            with self.subTest(directory=directory), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp) / 'source'
                root.mkdir()
                self.make_source(root)
                target = Path(tmp) / 'external'
                if directory:
                    target.mkdir()
                    (target / 'data').write_text('external')
                else:
                    target.write_text('external')
                (root / 'app/link').symlink_to(target, target_is_directory=directory)
                with self.assertRaisesRegex(ValueError, 'does not support symlinks'):
                    support.write_manifest(root, io.StringIO())


class OutputPreflightTests(unittest.TestCase):
    def test_preflight_leaves_no_files_and_rejects_dangling_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'candidate.AppImage'
            support.preflight_output(output)
            self.assertEqual(list(Path(tmp).iterdir()), [])
            output.symlink_to(Path(tmp) / 'missing')
            with self.assertRaises(FileExistsError):
                support.preflight_output(output)
            self.assertTrue(output.is_symlink())


class ArtifactCheckTests(unittest.TestCase):
    def test_check_runs_candidate_with_clean_environment_and_timeout(self):
        with mock.patch.object(support.subprocess, 'run') as run:
            support.check_artifact(Path('/artifact'))
        args, kwargs = run.call_args
        self.assertEqual(args[0], ['/artifact', '--appimage-extract-and-run', '--package-check'])
        self.assertEqual(kwargs['timeout'], 150)
        self.assertTrue(kwargs['check'])
        self.assertEqual(set(kwargs['env']), {'HOME', 'PATH', 'QT_QPA_PLATFORM'})

    def test_check_failure_and_timeout_are_not_ignored(self):
        for error in (subprocess.CalledProcessError(1, 'artifact'), subprocess.TimeoutExpired('artifact', 150)):
            with self.subTest(error=error), mock.patch.object(support.subprocess, 'run', side_effect=error):
                with self.assertRaises(type(error)):
                    support.check_artifact(Path('/artifact'))


class PipIsolationTests(unittest.TestCase):
    def test_pip_install_disables_inherited_config_and_site_packages(self):
        script = (HERE / 'build-ubuntu-2204.sh').read_text()
        functions = '\n'.join(line for line in script.splitlines()
                              if line.startswith(('pip_isolated() ', 'pip_install() ')))
        self.assertEqual(len(functions.splitlines()), 2)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            python = root / 'python3'
            python.write_text('#!/usr/bin/python3\nimport json, os, sys\n'
                              'print(json.dumps([sys.argv[1:], os.environ.get("PIP_CONFIG_FILE")]))\n')
            python.chmod(0o755)
            env = dict(os.environ, PATH=tmp + ':/usr/bin:/bin', PIP_CONFIG_FILE='/host/pip.conf',
                       PYTHONPATH='/host/site', PIP_INDEX_URL='https://invalid.example')
            result = subprocess.run(['bash', '-c', functions + '\nwork=/fresh\npip_install --target /target package'],
                                    env=env, text=True, capture_output=True, check=True, timeout=10)
            args, config = json.loads(result.stdout)
        self.assertEqual(config, '/dev/null')
        self.assertEqual(args[:4], ['-I', '-m', 'pip', '--isolated'])
        for flag in ('--no-index', '--ignore-installed', '--no-cache-dir'):
            self.assertIn(flag, args)
        self.assertEqual(args[args.index('--find-links') + 1], '/fresh/wheels')
        self.assertEqual(args[args.index('--target') + 1], '/target')


if __name__ == '__main__':
    unittest.main()
