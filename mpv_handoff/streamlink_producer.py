"""Linux Streamlink binary-pipe producer for standalone or worker ownership.

``Producer.start(url)`` starts a private process group; ``worker_owned=True``
inherits the worker's group instead. Standalone producers must be retired with
``cancel()``; worker-owned producers use ``stop_worker()``, which leaves the
media pipe open until its consumer has been destroyed. Retain the producer if
retirement returns False so reaping can be retried. This synchronous API
belongs off the GUI thread.

The packaged CLI on PATH identifies its adjacent bundled Python and private
site; no URL is placed in arguments, environment, or diagnostic output. This
is not a sandbox: Streamlink, plugins, media servers, redirects and OS-level
inspection can expose sources, and detached descendants can escape the group.
"""

import math
import os
import shutil
import signal
import subprocess
import sys
from pathlib import Path

# The child inherits only the source pipe and media pipe, not the parent's fds.
_CHILD = r'''
import os, re, sys
sys.stdout = sys.stderr
sys.path.insert(0, sys.argv[1])
try:
    import streamlink
    url = sys.stdin.buffer.read().decode("utf-8")
    session = streamlink.Streamlink()
    streams = session.streams(url)
    height = int(sys.argv[2])
    candidates = []
    if height:
        for name in streams:
            match = re.fullmatch(r"([0-9]+)p([0-9]+)?", name)
            if match:
                h = int(match.group(1))
                fps = int(match.group(2) or 0)
                candidates.append((abs(h - height), h, -fps, name))
    quality = min(candidates)[3] if candidates else "best"
    source = streams[quality].open()
    try:
        while True:
            data = source.read(65536)
            if not data:
                break
            view = memoryview(data)
            while view:
                view = view[os.write(1, view):]
    finally:
        source.close()
except BaseException:
    os._exit(1)
'''


class Producer:
    """Own one producer and its output pipe. Not safe for concurrent calls."""

    def __init__(self, process, worker_owned=False):
        self._process = process
        self._worker_owned = worker_owned
        self.stream = process.stdout
        self._retired = False

    @classmethod
    def start(cls, url, *, max_height: object = 0, worker_owned: object = False):
        """Start using packaged Streamlink; choose the nearest requested height.

        Raises a source-free TypeError, ValueError or OSError if setup fails. Runtime failure
        is observable as EOF and a nonzero process status (``returncode``)
        once reaped; cancellation itself can also produce a nonzero status.
        """
        if not isinstance(url, str):
            raise TypeError('source must be a string')
        try:
            encoded = url.encode('utf-8')
        except UnicodeError:
            raise ValueError('invalid source encoding') from None
        if not encoded or len(encoded) > 4096 or b'\x00' in encoded:
            raise ValueError('invalid source length or encoding')
        if type(max_height) is not int or max_height not in (0, 144, 240, 360, 480, 720, 1080, 1440, 2160):
            raise ValueError('invalid max height')
        if type(worker_owned) is not bool:
            raise ValueError('worker_owned must be a bool')
        stage = os.environ.get('ZAPTUX_STREAMLINK_SITE')
        if stage:
            site = Path(stage).resolve()
            python = Path(sys.executable)
            if not (site / 'streamlink').is_dir():
                raise OSError('Streamlink development stage not found')
        else:
            cli = shutil.which('streamlink')
            if not cli:
                raise OSError('packaged Streamlink CLI not found on PATH')
            bindir = Path(cli).absolute().parent
            python = bindir / 'python3'
            site = bindir.parent / 'lib' / 'streamlink-site'
            if not python.is_file() or not (site / 'streamlink').is_dir():
                raise OSError('packaged Streamlink runtime not found')
        read_fd, write_fd = os.pipe()
        try:
            # At most PIPE_BUF bytes, written before spawning, cannot block.
            if len(encoded) > os.fpathconf(write_fd, 'PC_PIPE_BUF'):
                raise ValueError('source too long')
            os.write(write_fd, encoded)
            os.close(write_fd)
            write_fd = -1
            process = subprocess.Popen(
                [str(python), '-s', '-c', _CHILD, str(site), str(max_height)],
                stdin=read_fd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                close_fds=True, start_new_session=not worker_owned, bufsize=0,
            )
        finally:
            os.close(read_fd)
            if write_fd != -1:
                os.close(write_fd)
        return cls(process, worker_owned)

    @property
    def returncode(self):
        """Return the reaped exit status, or None until cancellation reaps it."""
        return self._process.returncode

    def cancel(self, timeout=1.0):
        """Kill the group and reap its leader within timeout; return success.

        False means the leader was not reaped by the deadline; retry later.
        Group members that detach, become zombies outside our ownership, or
        remain in uninterruptible sleep cannot be guaranteed gone. Do not reap
        this process independently or call poll/wait on its Popen object.
        """
        if self._worker_owned:
            raise RuntimeError('cancel is only available for standalone producers')
        if timeout < 0 or not math.isfinite(timeout):
            raise ValueError('timeout must be finite and non-negative')
        if self._retired:
            return True
        self.stream.close()
        # The unreaped leader reserves the PID, avoiding process-group ID reuse.
        try:
            os.killpg(self._process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            self._process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return False
        self._retired = True
        return True

    def stop_worker(self, timeout=0.1):
        """Kill and reap only the worker-owned child, leaving its pipe open.

        Return False on timeout; retain this object and retry. The worker owns
        group-wide cleanup and must close the pipe after its player is destroyed.
        Do not independently reap or poll the child.
        """
        if not self._worker_owned:
            raise RuntimeError('stop_worker is only available for worker-owned producers')
        if timeout < 0 or not math.isfinite(timeout):
            raise ValueError('timeout must be finite and non-negative')
        if self._retired:
            return True
        try:
            os.kill(self._process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        try:
            self._process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            return False
        self._retired = True
        return True
