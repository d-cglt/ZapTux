"""Exercise the packaged interpreter, Qt, libmpv, and external executables."""
import ctypes.util
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from pathlib import Path


def check_video_decode(media):
    """Require an actual decoded frame, not just a successful mpv exit."""
    with tempfile.TemporaryDirectory(prefix='zaptux-decode-check-') as tmp:
        subprocess.run(['mpv', '--no-config', '--no-terminal', '--vo=image',
                        '--vo-image-format=png', f'--vo-image-outdir={tmp}',
                        '--frames=1', '--ao=null', '--', str(media)],
                       check=True, timeout=15)
        if not any(frame.is_file() and frame.stat().st_size > 0
                   for frame in Path(tmp).glob('*.png')):
            raise RuntimeError('mpv did not produce a decoded video frame')


def check_python_imports():
    # Remove the implicit -c working-directory entry on Python 3.10 too.
    # This is not general safe-path protection: other path entries are retained.
    script = ("import sys; "
              "sys.path[:] = [p for p in sys.path if p != '']; "
              "import app.main, app.offline_probe, mpv_handoff.worker, setup_ui.dialog")
    subprocess.run([sys.executable, '-c', script], check=True, timeout=15)


def main():
    from PySide6.QtCore import qVersion

    from mpv_handoff.worker import Core
    from prototype.mpv_binding import Mpv

    print('Python:', sys.version.split()[0], 'Qt:', qVersion(), flush=True)
    library = Path(os.environ['ZAPTUX_LIBMPV'])
    expected = Path(__file__).parent.parent / 'lib/libmpv.so.2'
    if library != expected or not library.is_file():
        raise RuntimeError(f'packaged libmpv missing or unexpected: {library}')
    print('libmpv:', library, flush=True)
    # Neither binding may consult the host cache when the bundle supplies a path.
    ctypes.util.find_library = lambda name: (_ for _ in ()).throw(AssertionError('unexpected host library lookup'))
    for instance in (Mpv(ytdl=False), Core('null')):
        done = threading.Event()
        instance.close(done.set)
        if not done.wait(15):
            raise RuntimeError('libmpv shutdown timed out')
    streamlink = Path(__file__).parent.parent / 'bin/streamlink'
    if Path(os.path.realpath(shutil.which('streamlink') or '')) != streamlink:
        raise RuntimeError('streamlink on PATH is not the packaged executable')
    for command in ('streamlink', 'yt-dlp', 'mpv', 'ffprobe', 'node'):
        flag = '-version' if command == 'ffprobe' else '--version'
        result = subprocess.run([command, flag], check=True, capture_output=True,
                                text=True, timeout=15)
        print(command + ':', result.stdout.splitlines()[0], flush=True)
    media = Path(__file__).parent / 'zaptux/assets/pal-static/pal-static.mp4'
    subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                    '-of', 'default=nw=1', str(media)], check=True, timeout=15)
    check_video_decode(media)
    check_python_imports()
    print('Local media decode and Python child process: OK', flush=True)
    print('Package check passed', flush=True)


if __name__ == '__main__':
    main()
