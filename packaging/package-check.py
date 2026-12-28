"""Exercise the packaged interpreter, Qt, libmpv, and external executables."""
import ctypes.util
import hashlib
import importlib
import json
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


def check_ejs_scripts():
    from yt_dlp.extractor.youtube.jsc._builtin import vendor

    yt_dlp_ejs = importlib.import_module('yt_dlp_ejs')
    solver = importlib.import_module('yt_dlp_ejs.yt.solver')

    if yt_dlp_ejs.version != vendor.VERSION:
        raise RuntimeError('bundled EJS version does not match yt-dlp')
    for name, script in (('yt.solver.core.min.js', solver.core()),
                         ('yt.solver.lib.min.js', solver.lib())):
        if hashlib.sha3_512(script.encode()).hexdigest() != vendor.HASHES[name]:
            raise RuntimeError(f'bundled EJS script does not match yt-dlp: {name}')
    return solver.core(), solver.lib()


# Synthetic player: its two transforms reverse the challenge strings.
EJS_PLAYER = (
    '(function(){function Y(){this.d={}};'
    'Y.prototype={set:function(k,v){this.d[k]=v},get:function(k){return this.d[k]},'
    'clone:function(){},transform:function(){'
    'if(this.d.n)this.d.n=this.d.n.split("").reverse().join("");'
    'if(this.d.s)this.d.s=this.d.s.split("").reverse().join("")}};'
    'function convert(u,k,v){var x=new Y();x.set("alr","yes");x.set(k,v);return x}'
    '}).call(this);'
)


def check_ejs_solve(node, core, lib):
    data = {'type': 'player', 'player': EJS_PLAYER, 'output_preprocessed': False,
            'requests': [{'type': 'n', 'challenges': ['abcde']},
                         {'type': 'sig', 'challenges': ['pqrst']}]}
    script = (lib + '\nObject.assign(globalThis,lib);\n' + core +
              '\nconsole.log(JSON.stringify(jsc(' + json.dumps(data) + ')));\n')
    env = dict(os.environ)
    env.pop('NODE_OPTIONS', None)
    env.pop('NODE_PATH', None)
    result = subprocess.run([str(node), '--experimental-permission',
                             '--no-warnings=ExperimentalWarning', '-'],
                            input=script, capture_output=True, text=True, timeout=15, check=False, env=env)
    expected = {'type': 'result', 'responses': [
        {'type': 'result', 'data': {'abcde': 'edcba'}},
        {'type': 'result', 'data': {'pqrst': 'tsrqp'}}]}
    try:
        output = json.loads(result.stdout)
    except (ValueError, TypeError) as exc:
        raise RuntimeError('bundled EJS/Node returned invalid JSON') from exc
    if result.returncode or result.stderr or output != expected:
        raise RuntimeError('bundled EJS/Node failed the offline challenge')


def check_ejs_execution():
    package_check = Path(__file__).resolve()
    usr = package_check.parent.parent
    script = ("import runpy,sys; sys.path.insert(0,sys.argv[1]); "
              "checks=runpy.run_path(sys.argv[2]); "
              "core,lib=checks['check_ejs_scripts'](); "
              "checks['check_ejs_solve'](sys.argv[3],core,lib)")
    subprocess.run([sys.executable, '-I', '-c', script, str(usr / 'lib/python-site'),
                    str(package_check), str(usr / 'bin/node')], check=True, timeout=30)


def check_yt_dlp_provider():
    usr = Path(__file__).resolve().parent.parent
    launcher = usr / 'bin/yt-dlp'
    node = usr / 'bin/node'
    with tempfile.TemporaryDirectory(prefix='zaptux-ejs-provider-') as tmp:
        root = Path(tmp)
        extractors = root / 'plugins/fixture/yt_dlp_plugins/extractor'
        extractors.mkdir(parents=True)
        plugin = '''\
from pathlib import Path
from yt_dlp.extractor.youtube._video import YoutubeIE
from yt_dlp.extractor.youtube.jsc._director import initialize_jsc_director
from yt_dlp.extractor.youtube.jsc._builtin.ejs import ScriptSource
from yt_dlp.extractor.youtube.jsc.provider import (
    JsChallengeRequest, JsChallengeType, NChallengeInput, SigChallengeInput,
)

class ZaptuxEjsFixtureIE(YoutubeIE):
    IE_NAME = 'zaptux_ejs_fixture'
    _VALID_URL = r'zaptux-ejs:(?P<id>fixture)'

    def _real_initialize(self):
        self._jsc_director = initialize_jsc_director(self)

    def _load_player(self, video_id, player_url, fatal=True):
        return PLAYER

    def _real_extract(self, url):
        available = [p for p in self._jsc_director.providers.values() if p.is_available()]
        if len(available) != 1 or available[0].PROVIDER_NAME != 'node':
            raise RuntimeError('bundled Node provider not selected')
        provider = available[0]
        if Path(provider.runtime_info.path).resolve() != Path(NODE).resolve():
            raise RuntimeError('unexpected Node executable')
        if self._downloader.params.get('remote_components'):
            raise RuntimeError('remote components unexpectedly enabled')
        player_url = 'https://example.invalid/synthetic-player.js'
        requests = [JsChallengeRequest(JsChallengeType.N, NChallengeInput(player_url, ['abcde'])),
                    JsChallengeRequest(JsChallengeType.SIG, SigChallengeInput(player_url, ['pqrst']))]
        responses = self._jsc_director.bulk_solve(requests)
        solved = {request.type.value: response.output.results for request, response in responses}
        if solved != {'n': {'abcde': 'edcba'}, 'sig': {'pqrst': 'tsrqp'}}:
            raise RuntimeError('unexpected provider solution')
        if provider._core_script.source is not ScriptSource.PYPACKAGE or provider._lib_script.source is not ScriptSource.PYPACKAGE:
            raise RuntimeError('provider did not use bundled EJS')
        return {'id': 'fixture', 'title': 'fixture', 'url': 'file:///not-fetched'}
'''
        (extractors / 'zaptux_ejs_fixture.py').write_text(
            f'PLAYER = {EJS_PLAYER!r}\nNODE = {str(node)!r}\n' + plugin)
        env = dict(os.environ, HOME=tmp, XDG_CONFIG_HOME=tmp, XDG_CACHE_HOME=tmp)
        for name in ('NODE_OPTIONS', 'NODE_PATH', 'YTDLP_NO_PLUGINS'):
            env.pop(name, None)
        result = subprocess.run([str(launcher), '--ignore-config', '--no-plugin-dirs',
                                 '--plugin-dirs', str(root / 'plugins'), '--no-cache-dir',
                                 '--simulate', '--print', 'id', '--', 'zaptux-ejs:fixture'],
                                cwd=tmp, env=env, capture_output=True, text=True, timeout=40, check=False)
        if result.returncode or result.stdout.strip() != 'fixture':
            raise RuntimeError(f'yt-dlp Node provider offline challenge failed: {result.stderr}')


def check_yt_dlp_runtime():
    # file:// is disabled by yt-dlp; this probes initialization without network.
    result = subprocess.run(['yt-dlp', '--verbose', '--ignore-config', '--simulate',
                             '--', 'file:///zaptux-package-check'],
                            capture_output=True, text=True, timeout=30, check=False)
    if (result.returncode == 0 or 'file:// URLs are disabled' not in result.stderr or
            '[debug] JS runtimes: node-' not in result.stderr or
            'yt_dlp_ejs-0.8.0' not in result.stderr):
        raise RuntimeError(f'yt-dlp EJS/Node initialization failed: {result.stderr}')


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
    check_ejs_execution()
    check_yt_dlp_provider()
    check_yt_dlp_runtime()
    print('yt-dlp bundled EJS and Node provider offline solve: OK', flush=True)
    media = Path(__file__).parent / 'zaptux/assets/pal-static/pal-static.mp4'
    subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration',
                    '-of', 'default=nw=1', str(media)], check=True, timeout=15)
    check_video_decode(media)
    check_python_imports()
    print('Local media decode and Python child process: OK', flush=True)
    print('Package check passed', flush=True)


if __name__ == '__main__':
    main()
