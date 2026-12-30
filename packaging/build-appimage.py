#!/usr/bin/env python3
"""Build a host-derived AppImage; see packaging/BUILDING.txt for constraints."""
import argparse
import importlib
import importlib.metadata
import os
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
PACKAGING = ROOT / 'packaging'
FFMPEG_LIBRARIES = ('libavcodec.so.63', 'libavdevice.so.63', 'libavfilter.so.12',
                    'libavformat.so.63', 'libavutil.so.61', 'libswresample.so.7',
                    'libswscale.so.10')
FFMPEG_PREFIXES = tuple(name.rsplit('.', 1)[0] + '.' for name in FFMPEG_LIBRARIES)
DEFAULT_OUTPUT = ROOT / 'build' / 'zaptux-0.0.4-linux-x86_64.appimage'
STREAMLINK_VERSION = '8.6.3'
EJS_VERSION = '0.8.0'


def run(*args, **kwargs):
    return subprocess.run(args, check=True, **kwargs)


def copy_tree(source, destination, ignore=None):
    shutil.copytree(source, destination, dirs_exist_ok=True, symlinks=False,
                    ignore_dangling_symlinks=True,
                    ignore=ignore or shutil.ignore_patterns('__pycache__', 'test_*.py', 'tests'))


def copy_stdlib(source, destination):
    default_ignore = shutil.ignore_patterns('site-packages', 'dist-packages', '__pycache__',
                                           'test', 'tests', 'ensurepip')

    def ignore(directory, names):
        ignored = set(default_ignore(directory, names))
        relative = Path(directory).relative_to(source)
        if relative == Path('.'):
            ignored.update(set(names) & {'tkinter', 'turtle.py', 'turtledemo', 'idlelib'})
            ignored.update(name for name in names if name.startswith('config-'))
        elif relative == Path('lib-dynload'):
            ignored.update(name for name in names
                           if name.partition('.')[0] in {'_tkinter', '_dbm', '_gdbm', 'readline'})
        elif relative == Path('profiling'):
            ignored.update(set(names) & {'sampling'})
        return ignored

    copy_tree(source, destination, ignore=ignore)


def copy_pyside(source, destination):
    # Drop unused bindings before ELF discovery. Retained desktop plugins can still
    # need the native Qt libraries even when ZapTux does not import their bindings.
    bindings = {'QtCore', 'QtGui', 'QtNetwork', 'QtWidgets'}
    excluded = ('Charts', 'DataVisualization', 'NetworkAuth', 'Graphs', 'GraphsWidgets',
                'HttpServer', 'Pdf', 'PdfWidgets', 'WebEngineCore', 'WebEngineQuick', 'WebEngineWidgets')
    tools = {'qmlcachegen', 'qmlimportscanner', 'qmltyperegistrar', 'rcc', 'uic'}
    default_ignore = shutil.ignore_patterns('__pycache__', 'test_*.py', 'tests')

    def ignore(directory, names):
        ignored = set(default_ignore(directory, names))
        relative = Path(directory).relative_to(source)
        if relative == Path('.'):
            ignored.update({'QtAsyncio', 'scripts'}.intersection(names))
            ignored.update(name for name in names
                           if name.startswith('Qt') and name.endswith(('.so', '.pyi'))
                           and name.partition('.')[0] not in bindings)
        elif relative == Path('Qt/lib'):
            ignored.update(name for name in names if any(
                name.startswith('libQt6' + module + '.so') and
                (name == 'libQt6' + module + '.so' or name.startswith('libQt6' + module + '.so.'))
                for module in excluded))
        elif relative == Path('Qt/libexec'):
            ignored.update(tools.intersection(names))
        elif relative == Path('Qt/plugins'):
            ignored.update({'designer', 'egldeviceintegrations', 'printsupport', 'qmltooling', 'sqldrivers'}.intersection(names))
        elif relative == Path('Qt/plugins/platforminputcontexts'):
            # Optional Qt virtual keyboard needs Addons; compose and IBus remain.
            ignored.update({'libqtvirtualkeyboardplugin.so'}.intersection(names))
        elif relative == Path('Qt/qml/QtQml'):
            ignored.update({'StateMachine'}.intersection(names))
        elif relative == Path('Qt/qml/QtQuick'):
            ignored.update({'Pdf', 'Scene2D', 'Scene3D', 'VirtualKeyboard'}.intersection(names))
        elif relative == Path('Qt/qml/QtWayland/Compositor'):
            # Server-side compositor modules are not Wayland client plugins.
            ignored.update({'IviApplication', 'PresentationTime', 'WlShell', 'XdgShell'}.intersection(names))
        elif relative.parent == Path('Qt/plugins'):
            ignored.update(ignore_unused_qt_plugins(directory, names))
        return ignored

    copy_tree(source, destination, ignore=ignore)


QT_PLUGIN_ALLOWLIST = {
    'imageformats': {'libqgif.so', 'libqico.so', 'libqjpeg.so', 'libqpng.so', 'libqsvg.so', 'libqwebp.so'},
    'platforms': {'libqoffscreen.so', 'libqxcb.so', 'libqwayland.so',
                  'libqwayland-egl.so', 'libqwayland-generic.so'},
    'platformthemes': {'libqxdgdesktopportal.so'},
    'styles': set(),
    'wayland-decoration-client': set(),
}


def ignore_unused_qt_plugins(directory, names):
    allowed = QT_PLUGIN_ALLOWLIST.get(Path(directory).name)
    return set(names) - allowed if allowed is not None else set()


def checked_stage(prefix, component, paths):
    for name, path in paths.items():
        if not path.is_file() or not path.resolve().is_relative_to(prefix):
            raise ValueError(f'{component} stage missing {name} or it resolves outside {prefix}')
    return paths


def staged_ffmpeg(prefix):
    paths = {name: prefix / 'lib' / name for name in FFMPEG_LIBRARIES}
    paths['ffprobe'] = prefix / 'bin/ffprobe'
    return checked_stage(prefix, 'FFmpeg', paths)


def staged_mpv(prefix):
    return checked_stage(prefix, 'mpv', {'mpv': prefix / 'bin/mpv',
                                         'libmpv.so.2': prefix / 'lib/libmpv.so.2'})


def resolved_dependencies(text):
    for line in text.splitlines():
        name, sep, target = line.strip().partition(' => ')
        location, address, _ = target.rpartition(' (0x')
        if sep and address and location.startswith('/'):
            yield name, Path(location)


def check_multimedia_dependency(name, source, stage):
    if name.startswith(('libfdk-aac.so', 'libfdk-xhe-aac.so')):
        raise RuntimeError(f'unexpected FDK dependency: {source}')
    if name.startswith(FFMPEG_PREFIXES):
        expected = stage.get(name)
        if expected is None or source.resolve() != expected.resolve():
            raise RuntimeError(f'FFmpeg dependency resolved outside the selected stack: {name} => {source}')


def seed_xcb_shape(lib, loader_cache):
    # Python loads this dynamically, so it may not appear in ELF dependencies.
    soname = 'libxcb-shape.so.0'
    prefix = f'{soname} (libc6,x86-64) => '
    source = next((Path(line.strip().removeprefix(prefix)) for line in loader_cache.splitlines()
                   if line.strip().startswith(prefix)), None)
    if source is None or not source.is_file():
        raise RuntimeError(f'{soname} x86-64 not found in ldconfig cache')
    target = lib / soname
    shutil.copy2(source.resolve(), target)
    return target


def seed_sdl3(sdl2, lib, share, loader_cache, notice=Path('/usr/share/licenses/SDL3/LICENSE.txt')):
    # Fedora's sdl2-compat loads SDL3 with dlopen, which ldd cannot see.
    soname = 'libSDL3.so.0'
    if f'{soname}\0'.encode() not in sdl2.read_bytes():
        return None
    prefix = f'{soname} (libc6,x86-64) => '
    source = next((Path(line.strip().removeprefix(prefix)) for line in loader_cache.splitlines()
                   if line.strip().startswith(prefix)), None)
    if source is None or not source.is_file() or not notice.is_file():
        raise RuntimeError('sdl2-compat requires x86-64 SDL3 and its Fedora RPM license file')
    target = lib / soname
    shutil.copy2(source.resolve(), target)
    notices = share / 'licenses/SDL3'
    notices.mkdir(parents=True, exist_ok=True)
    shutil.copy2(notice, notices / 'LICENSE.txt')
    return target


def check_streamlink_stage(site):
    distributions = list(importlib.metadata.distributions(path=[str(site)]))
    matches = [dist for dist in distributions if dist.metadata.get('Name', '').lower() == 'streamlink']
    if len(matches) != 1 or matches[0].version != STREAMLINK_VERSION:
        raise ValueError(f'Streamlink stage must contain exactly streamlink {STREAMLINK_VERSION}')
    if not (site / 'streamlink_cli' / '__main__.py').is_file():
        raise ValueError('Streamlink stage is missing its CLI')
    # -S avoids accidentally satisfying imports from the builder's site-packages.
    script = 'import sys, runpy; sys.path.insert(0, sys.argv.pop(1)); runpy.run_module("streamlink_cli", run_name="__main__")'
    env = dict(os.environ)
    env.pop('PYTHONPATH', None)
    env.pop('PYTHONHOME', None)
    result = subprocess.run([sys.executable, '-S', '-c', script, str(site), '--version'],
                            capture_output=True, text=True, timeout=30, check=False, env=env)
    if result.returncode or STREAMLINK_VERSION not in result.stdout:
        raise ValueError(f'Streamlink stage CLI check failed: {result.stderr.strip()}')


def copy_streamlink_stage(source, destination, bindir):
    def ignore(directory, names):
        ignored = set(shutil.ignore_patterns('__pycache__', '*.pyc')(directory, names))
        if Path(directory) == source:
            ignored.update({'bin'}.intersection(names))
        return ignored

    copy_tree(source, destination, ignore=ignore)
    launcher = bindir / 'streamlink'
    launcher.write_text('#!/bin/sh\nHERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)\n'
                        'export PYTHONPATH="$HERE/../lib/streamlink-site"\n'
                        'export PYTHONNOUSERSITE=1\nexec "$HERE/python3" -s -m streamlink_cli "$@"\n')
    launcher.chmod(0o755)


def write_ytdlp_launcher(bindir):
    shutil.copy2(PACKAGING / 'yt-dlp-launcher.py', bindir / 'yt-dlp-launcher.py')
    launcher = bindir / 'yt-dlp'
    launcher.write_text('#!/bin/sh\nHERE=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)\n'
                        'exec "$HERE/python3" "$HERE/yt-dlp-launcher.py" "$@"\n')
    launcher.chmod(0o755)


def ejs_metadata(package):
    metadata = package.parent / f'yt_dlp_ejs-{EJS_VERSION}.dist-info'
    if not metadata.is_dir() or importlib.metadata.Distribution.at(metadata).version != EJS_VERSION:
        raise ValueError(f'yt-dlp-ejs {EJS_VERSION} metadata is required alongside {package}')
    for path in (package / 'yt/solver/core.min.js', package / 'yt/solver/lib.min.js',
                 metadata / 'licenses/LICENSE'):
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f'yt-dlp-ejs required file missing or empty: {path}')
    return metadata


def check_staged_ytdlp(app):
    """Verify the staged launcher and Node/EJS provider before publication."""
    usr = app / 'usr'
    with tempfile.TemporaryDirectory(prefix='zaptux-ytdlp-check-') as home:
        env = {'HOME': home, 'PATH': str(usr / 'bin') + os.pathsep + '/usr/bin:/bin',
               'PYTHONHOME': str(usr), 'PYTHONPATH': str(usr / 'lib/python-site'),
               'PYTHONNOUSERSITE': '1', 'LD_LIBRARY_PATH': str(usr / 'lib')}
        script = ("import runpy,sys; checks=runpy.run_path(sys.argv[1]); "
                  "checks['check_ejs_execution'](); checks['check_yt_dlp_provider'](); "
                  "checks['check_yt_dlp_runtime']()")
        run(str(usr / 'bin/python3'), '-I', '-c', script,
            str(usr / 'share/zaptux-package-check.py'), env=env, cwd=home, timeout=100)


def publish_appimage(app, image, output, runtime, mksquashfs):
    check_staged_ytdlp(app)
    run(mksquashfs, str(app), str(image), '-noappend', '-comp', 'zstd',
        '-processors', '2', stdout=subprocess.DEVNULL)
    with tempfile.NamedTemporaryFile(prefix=output.name + '.', dir=output.parent) as staged:
        with runtime.open('rb') as prefix, image.open('rb') as payload:
            shutil.copyfileobj(prefix, staged)
            shutil.copyfileobj(payload, staged)
        staged.flush()
        os.chmod(staged.name, 0o755)
        os.link(staged.name, output)


def check_output_filesystem(output):
    """Fail before building if atomic, no-clobber publication is unavailable."""
    output.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix='.zaptux-link-test-', dir=output.parent) as tmp:
            source = Path(tmp) / 'source'
            source.touch()
            os.link(source, Path(tmp) / 'link')
    except OSError as exc:
        raise RuntimeError(f'output filesystem must support hard links: {exc}') from exc


def prepare_output(requested):
    requested = Path(requested)
    output = requested.parent.resolve() / requested.name
    if os.path.lexists(output):
        raise FileExistsError(f'output already exists: {output}')
    check_output_filesystem(output)
    return output


def copy_mpv_notices(source, share):
    """Copy notices from the caller-identified source, not from an unrelated host."""
    names = ('Copyright', 'LICENSE.GPL', 'LICENSE.LGPL')
    for name in names:
        path = source / name
        if not path.is_file() or not path.stat().st_size:
            raise ValueError(f'mpv notice missing or empty: {path}')
    target = share / 'licenses/mpv'
    target.mkdir(parents=True)
    for name in names:
        shutil.copyfile(source / name, target / name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--runtime', required=True, type=Path, help='type-2 AppImage runtime for this architecture')
    parser.add_argument('--output', type=Path)
    parser.add_argument('--streamlink-site', required=True, type=Path,
                        help='isolated pip --target directory containing Streamlink and dependencies')
    parser.add_argument('--ffmpeg-prefix', type=Path, help='experimental staged no-FDK FFmpeg 9 prefix (bin/ and lib/)')
    parser.add_argument('--mpv-prefix', type=Path, help='staged matching mpv CLI and libmpv (requires --ffmpeg-prefix)')
    parser.add_argument('--mpv-notice-source', type=Path,
                        help='matching mpv source directory containing Copyright and license texts')
    args = parser.parse_args()
    try:
        output = prepare_output(args.output or DEFAULT_OUTPUT)
    except (OSError, RuntimeError) as exc:
        parser.error(str(exc))
    streamlink_site = args.streamlink_site.resolve()
    try:
        check_streamlink_stage(streamlink_site)
    except (ValueError, subprocess.TimeoutExpired) as exc:
        parser.error(str(exc))
    stage = None
    if args.ffmpeg_prefix is not None:
        if args.output is None or output == DEFAULT_OUTPUT.resolve() or output.exists():
            parser.error('--ffmpeg-prefix requires a new --output path distinct from the default')
        prefix = args.ffmpeg_prefix.resolve()
        try:
            stage = staged_ffmpeg(prefix)
        except ValueError as exc:
            parser.error(str(exc))
    mpv_stage = None
    if args.mpv_prefix is not None:
        if stage is None:
            parser.error('--mpv-prefix requires --ffmpeg-prefix')
        try:
            mpv_stage = staged_mpv(args.mpv_prefix.resolve())
        except ValueError as exc:
            parser.error(str(exc))
    ldd_env = None
    if args.ffmpeg_prefix is not None:
        ldd_env = dict(os.environ, LD_LIBRARY_PATH=str(args.ffmpeg_prefix.resolve() / 'lib'))
        ldd_env.pop('LD_PRELOAD', None)
        ldd_env.pop('LD_AUDIT', None)
    if os.uname().machine != 'x86_64':
        parser.error('this build recipe currently supports x86_64 only')
    runtime = args.runtime.resolve(strict=True)
    if runtime.read_bytes()[8:11] != b'AI\x02':
        parser.error('runtime is not a type-2 AppImage runtime (missing AI marker)')
    tools = {name: shutil.which(name) for name in ('mpv', 'ffprobe', 'node', 'mksquashfs', 'ldd')}
    if stage is not None:
        tools['ffprobe'] = stage['ffprobe']
    if mpv_stage is not None:
        tools['mpv'] = mpv_stage['mpv']
    if not all(tools.values()):
        parser.error('missing required tools: ' + ', '.join(k for k, v in tools.items() if not v))
    tools = {name: path for name, path in tools.items() if path is not None}
    modules = {}
    for name in ('PySide6', 'shiboken6', 'yt_dlp', 'yt_dlp_ejs'):
        module_file = importlib.import_module(name).__file__
        if module_file is None:
            raise RuntimeError(f'{name} has no module file')
        modules[name] = Path(module_file).parent
    try:
        ejs_info = ejs_metadata(modules['yt_dlp_ejs'])
    except ValueError as exc:
        parser.error(str(exc))
    qt_plugins = Path(subprocess.check_output(['qtpaths6', '--plugin-dir'], text=True).strip())
    with tempfile.TemporaryDirectory(prefix='zaptux-appimage-') as tmp:
        app = Path(tmp) / 'AppDir'
        bindir, lib, share = app / 'usr/bin', app / 'usr/lib', app / 'usr/share'
        for path in (bindir, lib, share):
            path.mkdir(parents=True)
        (app / 'usr' / sys.platlibdir).symlink_to('lib', target_is_directory=True) if sys.platlibdir != 'lib' else None
        for name in ('AppRun', 'zaptux.desktop', 'zaptux.svg'):
            shutil.copy2(PACKAGING / name, app / name)

        (app / 'AppRun').chmod(0o755)
        shutil.copy2(PACKAGING / 'package-check.py', share / 'zaptux-package-check.py')
        shutil.copy2(PACKAGING / 'ICON-LICENSE.txt', share / 'ICON-LICENSE.txt')
        shutil.copy2(PACKAGING / 'MIMALLOC-NOTICE.txt', share / 'MIMALLOC-NOTICE.txt')
        shutil.copy2(ROOT / 'LICENSE', share / 'ZAPTUX-LICENSE.txt')
        if args.mpv_notice_source is not None:
            copy_mpv_notices(args.mpv_notice_source, share)
        code = share / 'zaptux'
        code.mkdir()
        for name in ('app', 'channels', 'mpv_handoff', 'setup_ui', 'virtual_tv', 'assets'):
            copy_tree(ROOT / name, code / name)
        (code / 'packaging').mkdir()
        shutil.copy2(PACKAGING / 'zaptux.svg', code / 'packaging/zaptux.svg')
        (code / 'prototype').mkdir()
        shutil.copy2(ROOT / 'prototype/mpv_binding.py', code / 'prototype/mpv_binding.py')
        shutil.copy2(ROOT / 'timeline.py', code / 'timeline.py')
        version = f'python{sys.version_info.major}.{sys.version_info.minor}'
        stdlib = Path(sysconfig.get_path('stdlib'))

        copy_stdlib(stdlib, lib / version)
        site = lib / 'python-site'
        for name, source in modules.items():
            if name == 'PySide6':
                copy_pyside(source, site / name)
            else:
                copy_tree(source, site / name)
        copy_tree(ejs_info, site / ejs_info.name)
        copy_streamlink_stage(streamlink_site, lib / 'streamlink-site', bindir)
        shutil.copy2(Path(sys.executable).resolve(), bindir / 'python3')
        for name in ('mpv', 'ffprobe', 'node'):
            shutil.copy2(Path(tools[name]).resolve(), bindir / name)
        write_ytdlp_launcher(bindir)
        for name in ('platforms', 'platformthemes', 'wayland-decoration-client',
                     'wayland-graphics-integration-client', 'imageformats', 'iconengines',
                     'styles', 'tls', 'xcbglintegrations'):
            if (qt_plugins / name).is_dir():
                ignore = ignore_unused_qt_plugins if name in QT_PLUGIN_ALLOWLIST else None
                copy_tree(qt_plugins / name, app / 'usr/qt-plugins' / name, ignore=ignore)
        # Seed libmpv, which ctypes loads by SONAME rather than via an ELF dependency.
        loader_cache = subprocess.check_output(['ldconfig', '-p'], text=True)
        mpv = (mpv_stage['libmpv.so.2'] if mpv_stage is not None else
               next((line.split('=>', 1)[1].strip() for line in loader_cache.splitlines()
                     if 'libmpv.so.2 ' in line and '=>' in line), None))
        if not mpv:
            raise RuntimeError('libmpv.so.2 not found in ldconfig cache')
        shutil.copy2(Path(mpv).resolve(), lib / 'libmpv.so.2')
        seed_xcb_shape(lib, loader_cache)
        if stage is not None:
            for name in FFMPEG_LIBRARIES:
                shutil.copy2(stage[name], lib / name)
        # ldd reports transitive dependencies. Keep glibc and the loader from the host;
        # mixing those with a different host loader is unsafe.
        skip = ('libc.so.', 'libm.so.', 'libpthread.so.', 'libdl.so.', 'librt.so.', 'libresolv.so.', 'libutil.so.', 'ld-linux')
        candidates = [p for p in (app / 'usr').rglob('*') if p.is_file() and not p.is_symlink()]
        sdl2_checked = False
        for path in candidates:
            with path.open('rb') as f:
                if f.read(4) != b'\x7fELF':
                    continue
            result = subprocess.run([tools['ldd'], str(path)], text=True, capture_output=True, env=ldd_env, check=False)
            if 'not found' in result.stdout or (stage is not None and result.returncode):
                raise RuntimeError(f'dependency scan failed for {path}: {result.stdout}{result.stderr}')
            for name, source in resolved_dependencies(result.stdout):
                if name.partition('.so')[0] in {'libQt6HttpServer', 'libgdbm', 'libgdbm_compat', 'libreadline'}:
                    raise RuntimeError(f'{path.relative_to(app)} requires excluded library {name}: {source}')
                if stage is not None:
                    check_multimedia_dependency(name, source, stage)
                if name == 'libSDL2-2.0.so.0' and not sdl2_checked:
                    sdl2_checked = True
                    sdl3 = seed_sdl3(source, lib, share, loader_cache)
                    if sdl3 is not None:
                        candidates.append(sdl3)
                if name.startswith(skip) or (lib / name).exists():
                    continue
                shutil.copy2(source.resolve(), lib / name)
        image = Path(tmp) / 'payload.squashfs'
        publish_appimage(app, image, output, runtime, tools['mksquashfs'])
    print(f'Built {output}')


if __name__ == '__main__':
    main()
