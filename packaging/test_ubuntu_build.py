"""Focused tests for Ubuntu build isolation and input recording."""
import hashlib
import importlib.util
import io
import json
import os
import shlex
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
    def test_ubuntu_builder_default_output_uses_versioned_linux_name(self):
        script = (HERE / 'build-ubuntu-2204.sh').read_text()
        output, = (line for line in script.splitlines() if line.startswith('output='))
        self.assertEqual(output, 'output=/out/zaptux-0.0.4-linux-x86_64.appimage')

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
            with self.subTest(error=error), mock.patch.object(support.subprocess, 'run', side_effect=error), \
                    self.assertRaises(type(error)):
                support.check_artifact(Path('/artifact'))


class XcbShapePackagingTests(unittest.TestCase):
    def test_ubuntu_builder_installs_shape_runtime(self):
        script = (HERE / 'build-ubuntu-2204.sh').read_text()
        package_line, = (line for line in script.splitlines() if line.startswith('packages=('))
        self.assertIn('libxcb-shape0', shlex.split(package_line[len('packages=('):-1]))


class MpvConfigurationTests(unittest.TestCase):
    def test_native_x11_egl_dependencies_and_required_features(self):
        script = (HERE / 'build-ubuntu-2204.sh').read_text()
        lines = script.splitlines()
        package_line, = (line for line in lines if line.startswith('packages=('))
        packages = shlex.split(package_line[len('packages=('):-1])
        for package in ('libegl-dev', 'libx11-dev', 'libxss-dev', 'libxext-dev',
                        'libxinerama-dev', 'libxpresent-dev', 'libxrandr-dev'):
            with self.subTest(package=package):
                self.assertIn(package, packages)
        setup_line, = (line for line in lines if line.startswith('meson setup '))
        args = shlex.split(setup_line.split(' | ', 1)[0])
        options = [arg for arg in args if arg.startswith('-D')]
        for name, value in (('gpl', 'true'), ('libmpv', 'true'), ('gl', 'enabled'),
                            ('plain-gl', 'enabled'), ('x11', 'enabled'),
                            ('egl', 'enabled'), ('egl-x11', 'enabled')):
            with self.subTest(feature=name):
                self.assertEqual([arg for arg in options if arg.startswith(f'-D{name}=')],
                                 [f'-D{name}={value}'])
        self.assertIn('set -euo pipefail', lines)
        self.assertIn(' | tee /out/mpv-configure.log', setup_line)

    def test_meson_setup_failure_is_not_hidden_by_tee(self):
        script = (HERE / 'build-ubuntu-2204.sh').read_text()
        setup_line, = (line for line in script.splitlines() if line.startswith('meson setup '))
        with tempfile.TemporaryDirectory() as tmp:
            result = subprocess.run(
                ['bash', '-c', 'set -euo pipefail\nmeson() { return 42; }\n'
                 + setup_line.replace('/out/mpv-configure.log', tmp + '/configure.log')
                 + '\necho unexpected-success'],
                env=dict(os.environ, work=tmp), text=True, capture_output=True, check=False, timeout=10)
        self.assertEqual(result.returncode, 42)
        self.assertNotIn('unexpected-success', result.stdout)


class MpvNoticeWiringTests(unittest.TestCase):
    def test_ubuntu_builder_uses_the_same_extracted_source_for_notices(self):
        script = (HERE / 'build-ubuntu-2204.sh').read_text()
        setup, = (line for line in script.splitlines() if line.startswith('meson setup '))
        builder, = (line for line in script.splitlines() if line.startswith('python3 /src/packaging/build-appimage.py '))
        self.assertIn('"$work/mpv-0.36.0"', setup)
        self.assertIn('--mpv-notice-source "$work/mpv-0.36.0"', builder)
        self.assertIn('tar -xzf /inputs/mpv-0.36.0.tar.gz -C "$work"', script)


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
