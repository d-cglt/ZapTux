"""Tests for the AppImage builder's selective PySide6 copy."""

import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

spec = importlib.util.spec_from_file_location('build_appimage', Path(__file__).with_name('build-appimage.py'))
assert spec is not None and spec.loader is not None
builder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(builder)


class OutputTests(unittest.TestCase):
    def test_default_output_uses_versioned_linux_name(self):
        self.assertEqual(builder.DEFAULT_OUTPUT.name, 'zaptux-0.0.3-linux-x86_64.appimage')

    def test_existing_output_is_rejected_before_staging(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'candidate.AppImage'
            output.write_bytes(b'existing')
            args = ['build-appimage.py', '--runtime', 'runtime', '--streamlink-site', 'site',
                    '--output', str(output)]
            with mock.patch.object(sys, 'argv', args), self.assertRaises(SystemExit) as exc:
                builder.main()
            self.assertEqual(exc.exception.code, 2)
            self.assertEqual(output.read_bytes(), b'existing')

    def test_dangling_output_symlink_is_rejected_without_touching_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'candidate.AppImage'
            target = Path(tmp) / 'missing'
            output.symlink_to(target)
            args = ['build-appimage.py', '--runtime', 'runtime', '--streamlink-site', 'site',
                    '--output', str(output)]
            with mock.patch.object(sys, 'argv', args), self.assertRaises(SystemExit) as exc:
                builder.main()
            self.assertEqual(exc.exception.code, 2)
            self.assertTrue(output.is_symlink())
            self.assertFalse(target.exists())

    def test_unsupported_hard_links_fail_before_dependency_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / 'candidate.AppImage'
            args = ['build-appimage.py', '--runtime', 'runtime', '--streamlink-site', 'site',
                    '--output', str(output)]
            with mock.patch.object(sys, 'argv', args), \
                    mock.patch.object(builder.os, 'link', side_effect=OSError('not supported')), \
                    mock.patch.object(builder, 'check_streamlink_stage') as stage, \
                    self.assertRaises(SystemExit) as exc:
                builder.main()
            self.assertEqual(exc.exception.code, 2)
            stage.assert_not_called()
            self.assertFalse(output.exists())
            self.assertEqual(list(Path(tmp).iterdir()), [])


class MpvNoticeTests(unittest.TestCase):
    def test_copies_exact_source_bytes_to_attributed_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'source'
            source.mkdir()
            contents = {'Copyright': b'authors\n', 'LICENSE.GPL': b'gpl\n',
                        'LICENSE.LGPL': b'lgpl\n'}
            for name, data in contents.items():
                (source / name).write_bytes(data)
            builder.copy_mpv_notices(source, root / 'share')
            target = root / 'share/licenses/mpv'
            self.assertEqual({p.name: p.read_bytes() for p in target.iterdir()}, contents)

    def test_missing_or_empty_notice_fails_before_copy(self):
        for bad in ('Copyright', 'LICENSE.GPL', 'LICENSE.LGPL'):
            for empty in (False, True):
                with self.subTest(bad=bad, empty=empty), tempfile.TemporaryDirectory() as tmp:
                    root = Path(tmp)
                    source = root / 'source'
                    source.mkdir()
                    for name in ('Copyright', 'LICENSE.GPL', 'LICENSE.LGPL'):
                        if name != bad or empty:
                            (source / name).write_bytes(b'' if name == bad else b'notice')
                    with self.assertRaisesRegex(ValueError, 'mpv notice missing or empty'):
                        builder.copy_mpv_notices(source, root / 'share')
                    self.assertFalse((root / 'share/licenses/mpv').exists())


class StagedValidationTests(unittest.TestCase):
    def test_staged_check_uses_bundled_interpreter_and_clean_environment(self):
        app = Path('/tmp/staged app')
        with mock.patch.object(builder, 'run') as run:
            builder.check_staged_ytdlp(app)
        args, kwargs = run.call_args
        self.assertEqual(args[:3], (str(app / 'usr/bin/python3'), '-I', '-c'))
        self.assertIn("checks['check_yt_dlp_provider']()", args[3])
        self.assertEqual(args[4], str(app / 'usr/share/zaptux-package-check.py'))
        self.assertEqual(kwargs['timeout'], 100)
        self.assertEqual(kwargs['env']['PYTHONPATH'], str(app / 'usr/lib/python-site'))
        self.assertEqual(kwargs['env']['LD_LIBRARY_PATH'], str(app / 'usr/lib'))
        self.assertEqual(set(kwargs['env']), {'HOME', 'PATH', 'PYTHONHOME', 'PYTHONPATH',
                                              'PYTHONNOUSERSITE', 'LD_LIBRARY_PATH'})
        self.assertNotIn('NODE_OPTIONS', kwargs['env'])

    def test_failed_or_timed_out_stage_check_never_builds_or_publishes(self):
        for failure in (RuntimeError('incompatible'), subprocess.TimeoutExpired('check', 100)):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                output = root / 'candidate.AppImage'
                image = root / 'payload.squashfs'
                with mock.patch.object(builder, 'check_staged_ytdlp', side_effect=failure), \
                        mock.patch.object(builder, 'run') as run, \
                        self.assertRaises(type(failure)):
                    builder.publish_appimage(root / 'AppDir', image, output, root / 'runtime', 'mksquashfs')
                run.assert_not_called()
                self.assertFalse(image.exists())
                self.assertFalse(output.exists())


class YtDlpPackagingTests(unittest.TestCase):
    def test_ejs_requires_matching_metadata_solver_scripts_and_license(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = root / 'yt_dlp_ejs'
            solver = package / 'yt/solver'
            solver.mkdir(parents=True)
            metadata = root / 'yt_dlp_ejs-0.8.0.dist-info'
            (metadata / 'licenses').mkdir(parents=True)
            (metadata / 'METADATA').write_text('Name: yt-dlp-ejs\nVersion: 0.8.0\n')
            (metadata / 'licenses/LICENSE').write_text('notice')
            for name in ('core.min.js', 'lib.min.js'):
                (solver / name).write_text('script')
            self.assertEqual(builder.ejs_metadata(package), metadata)
            (metadata / 'licenses/LICENSE').unlink()
            with self.assertRaisesRegex(ValueError, 'required file'):
                builder.ejs_metadata(package)
            (metadata / 'licenses/LICENSE').write_text('notice')
            (metadata / 'METADATA').write_text('Name: yt-dlp-ejs\nVersion: 0.7.0\n')
            with self.assertRaisesRegex(ValueError, '0.8.0'):
                builder.ejs_metadata(package)

    def test_real_yt_dlp_option_parser_preserves_policy_after_ignore_config(self):
        try:
            from yt_dlp.options import parseOpts
            from yt_dlp.version import __version__
        except ImportError:
            self.skipTest('yt-dlp is not installed')
        if __version__ != '2026.10.21':
            self.skipTest('requires yt-dlp 2026.10.21')
        spec = importlib.util.spec_from_file_location('yt_dlp_launcher',
                                                      Path(__file__).with_name('yt-dlp-launcher.py'))
        assert spec is not None and spec.loader is not None
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        args = ['launcher', '--ignore-config', '--remote-components', 'ejs:github',
                '--js-runtimes', 'deno', '--', 'https://example.test/a b']
        with mock.patch.object(sys, 'argv', args), \
                mock.patch.object(launcher, '__file__', '/tmp/bundled tools/yt-dlp-launcher.py'), \
                mock.patch.object(launcher.runpy, 'run_module'):
            launcher.main()
            _, opts, urls = parseOpts(sys.argv[1:])
        self.assertEqual(opts.remote_components, [])
        self.assertEqual(opts.js_runtimes, ['node:/tmp/bundled tools/node'])
        self.assertTrue(opts.ignoreconfig)
        self.assertEqual(urls, ['https://example.test/a b'])

    def test_launcher_enforces_policy_before_separator_with_space_safe_arguments(self):
        with tempfile.TemporaryDirectory(prefix='zaptux path ') as tmp:
            root = Path(tmp)
            bindir = root / 'bin with spaces'
            bindir.mkdir()
            (bindir / 'python3').symlink_to(sys.executable)
            site = root / 'site'
            (site / 'yt_dlp').mkdir(parents=True)
            (site / 'yt_dlp/__init__.py').touch()
            (site / 'yt_dlp/__main__.py').write_text('import json,sys; print(json.dumps(sys.argv[1:]))\n')
            builder.write_ytdlp_launcher(bindir)
            env = dict(os.environ, PYTHONPATH=str(site), PYTHONHOME='')
            for args in (['--ignore-config', '--flat-playlist', '--', 'https://example.test/a b'],
                         ['--remote-components', 'ejs:github', '--js-runtimes', 'deno',
                          '--no-playlist', '--', 'https://example.test/live']):
                result = subprocess.run([str(bindir / 'yt-dlp'), *args], env=env,
                                        text=True, capture_output=True, check=True, timeout=10)
                parsed = json.loads(result.stdout)
                marker = args.index('--')
                self.assertEqual(parsed[:marker], args[:marker])
                self.assertEqual(parsed[marker:marker + 5], ['--ignore-config', '--no-remote-components',
                                 '--no-js-runtimes', '--js-runtimes', f'node:{bindir / "node"}'])
                self.assertEqual(parsed[marker + 5:], args[marker:])


class StreamlinkStageTests(unittest.TestCase):
    def test_validate_stage_without_host_site_packages(self):
        with tempfile.TemporaryDirectory() as tmp:
            site = Path(tmp)
            metadata = site / 'streamlink-8.6.3.dist-info'
            metadata.mkdir()
            (metadata / 'METADATA').write_text('Name: streamlink\nVersion: 8.6.3\n')
            cli = site / 'streamlink_cli'
            cli.mkdir()
            (cli / '__init__.py').touch()
            (cli / '__main__.py').write_text('print("streamlink 8.6.3")\n')
            builder.check_streamlink_stage(site)
            (cli / '__main__.py').write_text('import nonexistent_stage_dependency\n')
            with self.assertRaisesRegex(ValueError, 'CLI check failed'):
                builder.check_streamlink_stage(site)
            (metadata / 'METADATA').write_text('Name: streamlink\nVersion: 1.0\n')
            with self.assertRaisesRegex(ValueError, '8.6.3'):
                builder.check_streamlink_stage(site)

    def test_copy_and_launcher_use_bundled_python_and_private_site(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source, bindir = root / 'stage', root / 'usr/bin'
            source.mkdir()
            bindir.mkdir(parents=True)
            (source / 'bin').mkdir()
            (source / 'bin/streamlink').write_text('host script')
            (source / 'example.dist-info/licenses').mkdir(parents=True)
            (source / 'example.dist-info/licenses/LICENSE').write_text('notice')
            (source / 'streamlink_cli').mkdir()
            (source / 'streamlink_cli/__main__.py').write_text(
                'import sys; print("|".join(sys.argv[1:]))\n')
            (bindir / 'python3').symlink_to(sys.executable)
            destination = root / 'usr/lib/streamlink-site'
            builder.copy_streamlink_stage(source, destination, bindir)
            self.assertFalse((destination / 'bin').exists())
            self.assertEqual((destination / 'example.dist-info/licenses/LICENSE').read_text(), 'notice')
            env = dict(os.environ, PYTHONPATH='/nonexistent', PYTHONHOME='')
            result = subprocess.run([str(bindir / 'streamlink'), 'one two', '--stdout'], env=env,
                                    text=True, capture_output=True, check=True, timeout=10)
            self.assertEqual(result.stdout.strip(), 'one two|--stdout')


class StdlibCopyTests(unittest.TestCase):
    def test_excludes_unused_extensions_profiler_and_build_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, destination = Path(tmp) / 'source', Path(tmp) / 'copy'
            removed = ('tkinter/__init__.py', 'turtle.py', 'turtledemo/main.py', 'idlelib/idle.py',
                       'lib-dynload/_tkinter.abi3.so', 'lib-dynload/_dbm.abi3.so',
                       'lib-dynload/_gdbm.cpython-315-x86_64-linux-gnu.so',
                       'lib-dynload/readline.abi3.so', 'profiling/sampling/_vendor/d3.js',
                       'config-3.15-x86_64-linux-gnu/Setup')
            kept = ('LICENSE.txt', 'sysconfig/__init__.py', '_sysconfigdata_test.py',
                    'ssl.py', 'lib-dynload/_ssl.abi3.so', 'lib-dynload/_sqlite3.abi3.so',
                    'dbm/sqlite3.py', 'profiling/__init__.py')
            for name in (*removed, *kept):
                file = source / name
                file.parent.mkdir(parents=True, exist_ok=True)
                file.touch()
            builder.copy_stdlib(source, destination)
            self.assertEqual({str(p.relative_to(destination)) for p in destination.rglob('*')
                              if p.is_file()}, set(kept))


class PySideCopyTests(unittest.TestCase):
    def test_excludes_only_selected_bindings_and_qt_libraries(self):
        excluded = ('Charts', 'DataVisualization', 'NetworkAuth', 'Graphs', 'GraphsWidgets',
                    'HttpServer', 'Pdf', 'PdfWidgets', 'WebEngineCore', 'WebEngineQuick', 'WebEngineWidgets')
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'PySide6'
            destination = Path(tmp) / 'copy'
            removed = ['Qt/plugins/printsupport/libcupsprintersupport.so',
                                   'Qt/plugins/designer/libqwebengineview.so',
                       'Qt/plugins/egldeviceintegrations/libqeglfs-kms-integration.so',
                       'Qt/plugins/qmltooling/libqmldbg.so', 'Qt/plugins/sqldrivers/libqsqlmysql.so',
                       'Qt/qml/QtQuick/Pdf/libpdfquickplugin.so',
                       'Qt/qml/QtQuick/Scene2D/plugin.so', 'Qt/qml/QtQuick/Scene3D/plugin.so',
                       'Qt/qml/QtQml/StateMachine/plugin.so',
                       'Qt/plugins/platforminputcontexts/libqtvirtualkeyboardplugin.so',
                       'Qt/qml/QtQuick/VirtualKeyboard/libqtvkbplugin.so',
                       'Qt/qml/QtWayland/Compositor/IviApplication/plugin.so',
                       'Qt/qml/QtWayland/Compositor/PresentationTime/plugin.so',
                       'Qt/qml/QtWayland/Compositor/WlShell/plugin.so',
                       'Qt/qml/QtWayland/Compositor/XdgShell/plugin.so',
                       'Qt/plugins/imageformats/libqpdf.so', 'Qt/plugins/imageformats/kimg_jxr.so',
                       'Qt/plugins/platforms/libqeglfs.so', 'Qt/plugins/styles/breeze6.so',
                       'Qt/plugins/platformthemes/libqgtk3.so',
                       'Qt/plugins/wayland-decoration-client/libbradient.so', 'QtQml.abi3.so', 'QtQuick.pyi',
                       'Qt3DCore.abi3.so', 'QtDesigner.pyi', 'QtUiTools.abi3.so', 'QtHelp.pyi',
                       'QtOpenGLWidgets.abi3.so', 'QtBluetooth.pyi', 'QtMultimedia.abi3.so',
                       'QtSerialPort.pyi', 'QtGraphsExtra.abi3.so',
                       'QtAsyncio/__init__.py', 'scripts/deploy.py',
                       'Qt/libexec/qmlcachegen', 'Qt/libexec/qmlimportscanner',
                       'Qt/libexec/qmltyperegistrar', 'Qt/libexec/rcc', 'Qt/libexec/uic']
            for module in excluded:
                removed.extend((f'Qt{module}.cpython-315-x86_64-linux-gnu.so',
                                f'Qt{module}.pyi', f'Qt/lib/libQt6{module}.so.6'))
            kept = ('__init__.py', 'QtCore.abi3.so', 'QtGui.pyi', 'QtWidgets.abi3.so',
                    'QtNetwork.abi3.so', 'QtNetwork.pyi', 'support/__init__.py',
                    'Qt/lib/libQt6Qml.so.6', 'Qt/lib/libQt6Quick.so.6',
                    'Qt/lib/libQt6Core.so.6', 'Qt/lib/libQt6GraphsExtra.so.6',
                    'Qt/lib/libQt6DBus.so.6', 'Qt/lib/libQt6Svg.so.6',
                    'Qt/plugins/platforms/libqxcb.so', 'Qt/plugins/platforms/libqoffscreen.so',
                    'Qt/plugins/platforms/libqwayland-egl.so', 'Qt/plugins/imageformats/libqjpeg.so',
                    'Qt/plugins/platformthemes/libqxdgdesktopportal.so',
                    'Qt/plugins/platforminputcontexts/libcomposeplatforminputcontextplugin.so',
                    'Qt/plugins/platforminputcontexts/libibusplatforminputcontextplugin.so',
                    'Qt/plugins/wayland-graphics-integration-client/libwayland-egl.so',
                    'Qt/qml/QtQuick/Controls/plugin.so')
            for name in (*removed, *kept, '__pycache__/cached.pyc', 'tests/test_example.py'):
                path = source / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(b'fixture')
            builder.copy_pyside(source, destination)
            for name in removed:
                with self.subTest(removed=name):
                    self.assertFalse((destination / name).exists())
            for name in kept:
                with self.subTest(kept=name):
                    self.assertTrue((destination / name).is_file())
            self.assertFalse((destination / '__pycache__').exists())
            self.assertFalse((destination / 'tests').exists())

    def test_host_plugin_copy_keeps_common_images_and_desktop_backends(self):
        cases = {
            'imageformats': ({'libqjpeg.so', 'libqwebp.so', 'libqgif.so', 'libqico.so', 'libqsvg.so'},
                             {'libqpdf.so', 'kimg_raw.so', 'libqmng.so'}),
            'platforms': ({'libqxcb.so', 'libqwayland.so', 'libqoffscreen.so'},
                          {'libqeglfs.so', 'libqlinuxfb.so', 'libqvnc.so'}),
            'platformthemes': ({'libqxdgdesktopportal.so'}, {'libqgtk3.so', 'KDEPlasmaPlatformTheme6.so'}),
            'styles': (set(), {'breeze6.so', 'UnionWidgetsStyle.so'}),
            'wayland-decoration-client': (set(), {'libbradient.so'}),
        }
        with tempfile.TemporaryDirectory() as tmp:
            for group, (kept, removed) in cases.items():
                with self.subTest(group=group):
                    source = Path(tmp) / group
                    source.mkdir()
                    destination = Path(tmp) / 'copy' / group
                    for name in kept | removed:
                        (source / name).touch()
                    builder.copy_tree(source, destination, ignore=builder.ignore_unused_qt_plugins)
                    self.assertEqual({p.name for p in destination.iterdir()}, kept)

    def test_other_packages_use_normal_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / 'other'
            source.mkdir()
            (source / 'QtCharts.pyi').write_text('kept')
            destination = Path(tmp) / 'copy'
            builder.copy_tree(source, destination)
            self.assertTrue((destination / 'QtCharts.pyi').is_file())


class StagedFFmpegTests(unittest.TestCase):
    def test_dependency_parser_preserves_spaces(self):
        output = '\tlibavcodec.so.63 => /a path/libavcodec.so.63 (0x1234)\n\tlinux-vdso.so.1 (0x34)'
        self.assertEqual(list(builder.resolved_dependencies(output)),
                         [('libavcodec.so.63', Path('/a path/libavcodec.so.63'))])
    def test_requires_complete_stage_without_external_symlinks(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prefix = root / 'stage'
            (prefix / 'bin').mkdir(parents=True)
            (prefix / 'lib').mkdir()
            (prefix / 'bin/ffprobe').touch()
            for name in builder.FFMPEG_LIBRARIES[1:]:
                (prefix / 'lib' / name).touch()
            codec = prefix / 'lib' / builder.FFMPEG_LIBRARIES[0]
            with self.assertRaisesRegex(ValueError, 'missing libavcodec'):
                builder.staged_ffmpeg(prefix)
            outside = root / codec.name
            outside.touch()
            codec.symlink_to(outside)
            with self.assertRaisesRegex(ValueError, 'outside'):
                builder.staged_ffmpeg(prefix)
            codec.unlink()
            codec.touch()
            self.assertEqual(builder.staged_ffmpeg(prefix)[codec.name], codec)

    def test_rejects_host_ffmpeg_and_fdk_even_if_a_library_was_preseeded(self):
        name = 'libavcodec.so.63'
        stage = {name: Path('/staged/lib') / name}
        builder.check_multimedia_dependency(name, stage[name], stage)
        for dependency in (name, 'libavcodec.so.62', 'libfdk-aac.so.2', 'libfdk-xhe-aac.so.0'):
            with self.subTest(dependency=dependency), self.assertRaises(RuntimeError):
                builder.check_multimedia_dependency(dependency, Path('/host/lib') / dependency, stage)


class StagedMpvTests(unittest.TestCase):
    def test_requires_matching_cli_and_library_inside_prefix(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            prefix = root / 'stage'
            (prefix / 'bin').mkdir(parents=True)
            (prefix / 'lib').mkdir()
            cli = prefix / 'bin/mpv'
            cli.touch()
            lib = prefix / 'lib/libmpv.so.2'
            with self.assertRaisesRegex(ValueError, 'missing libmpv'):
                builder.staged_mpv(prefix)
            outside = root / 'outside.so'
            outside.touch()
            lib.symlink_to(outside)
            with self.assertRaisesRegex(ValueError, 'outside'):
                builder.staged_mpv(prefix)
            lib.unlink()
            versioned = prefix / 'lib/libmpv.so.2.5.0'
            versioned.touch()
            lib.symlink_to(versioned.name)
            self.assertEqual(builder.staged_mpv(prefix), {'mpv': cli, 'libmpv.so.2': lib})


class DynamicXcbShapeTests(unittest.TestCase):
    def test_seed_requires_x86_64_library_and_copies_soname_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib = root / 'lib'
            lib.mkdir()
            source = root / 'shape.so.0.0.0'
            link = root / 'shape.so.0'
            link.symlink_to(source.name)
            cache = f'\tlibxcb-shape.so.0 (libc6,x86-64) => {link}\n'
            with self.assertRaisesRegex(RuntimeError, 'libxcb-shape.so.0 x86-64'):
                builder.seed_xcb_shape(lib, cache)
            source.write_bytes(b'xcb shape')
            with self.assertRaisesRegex(RuntimeError, 'libxcb-shape.so.0 x86-64'):
                builder.seed_xcb_shape(lib, cache.replace('x86-64', 'x86'))
            target = builder.seed_xcb_shape(lib, cache)
            self.assertEqual(target, lib / 'libxcb-shape.so.0')
            self.assertFalse(target.is_symlink())
            self.assertEqual(target.read_bytes(), b'xcb shape')

    def test_main_seeds_before_dependency_scan(self):
        self.assertIsNotNone(builder.__file__)
        assert builder.__file__ is not None
        source = Path(builder.__file__).read_text()
        self.assertLess(source.index('seed_xcb_shape(lib, loader_cache)', source.index('def main():')),
                        source.index("candidates = [p for p in (app / 'usr').rglob"))


class DynamicSDLTests(unittest.TestCase):
    def test_sdl3_is_seeded_with_notice_only_for_the_compat_library(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib = root / 'lib'
            lib.mkdir()
            share = root / 'share'
            sdl2 = root / 'sdl2.so'
            sdl3 = root / 'sdl3.so'
            notice = root / 'notice.txt'
            cache = f'\tlibSDL3.so.0 (libc6,x86-64) => {sdl3}\n'
            sdl2.write_bytes(b'ordinary SDL2')
            self.assertIsNone(builder.seed_sdl3(sdl2, lib, share, '', notice))
            sdl2.write_bytes(b'compat library\x00libSDL3.so.0\x00')
            with self.assertRaisesRegex(RuntimeError, 'requires x86-64 SDL3'):
                builder.seed_sdl3(sdl2, lib, share, cache, notice)
            sdl3.write_bytes(b'library')
            notice.write_bytes(b'license')
            result = builder.seed_sdl3(sdl2, lib, share, cache, notice)
            self.assertEqual(result, lib / 'libSDL3.so.0')
            self.assertEqual(result.read_bytes(), b'library')
            self.assertEqual((share / 'licenses/SDL3/LICENSE.txt').read_bytes(), b'license')


if __name__ == '__main__':
    unittest.main()
