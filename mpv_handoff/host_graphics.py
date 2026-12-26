"""Opt-in host library selection for a packaged native worker.

``prepare_host_graphics(requested=True, packaged_native_worker=True)`` returns
an owner with a private ``path``, or None. Keep the owner alive until the
worker exits, then call ``close()`` (or use it as a context manager). A caller
may prepend that path to its existing LD_LIBRARY_PATH in the *worker's* copied
environment; this module never changes the environment or bundled libraries.

Discovery deliberately searches only fixed system library roots and their
immediate subdirectories. It does not use ldconfig, loader caches, environment
variables, or executable search paths. It can miss legitimate installations.
A matching ELF header does not establish ABI or driver compatibility. The
caller must decide when to opt in and handle startup and later driver failures.
The checks assume root-controlled system paths are not concurrently modified;
they do not defend against root or another process running as the same user.
"""

import os
import platform
import stat
import sys
import tempfile
from pathlib import Path


_LIBRARIES = ('libstdc++.so.6', 'libgbm.so.1', 'libwayland-client.so.0')
_ROOTS = (Path('/lib'), Path('/lib64'), Path('/usr/lib'), Path('/usr/lib64'))


def _secure_path(path, *, directory):
    """Require root-owned, non-writable, non-symlink components from / down."""
    current = Path('/')
    for component in (None, *path.parts[1:]):
        if component is not None:
            current /= component
        info = current.lstat()
        if info.st_uid != 0 or info.st_mode & 0o022:
            return False
        if current == path and not directory:
            if not stat.S_ISREG(info.st_mode):
                return False
        elif not stat.S_ISDIR(info.st_mode):
            return False
    return True


def _valid_library(candidate, roots):
    try:
        target = candidate.resolve(strict=True)
        if not any(target.is_relative_to(root) for root in roots):
            return None
        if not _secure_path(target, directory=False):
            return None
        fd = os.open(target, os.O_RDONLY | os.O_CLOEXEC | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
                return None
            header = os.read(fd, 20)
        finally:
            os.close(fd)
        # ELF64, little-endian, current version, ET_DYN, EM_X86_64.
        if (len(header) != 20 or header[:7] != b'\x7fELF\x02\x01\x01'
                or header[16:20] != b'\x03\x00\x3e\x00'):
            return None
        return target
    except (OSError, RuntimeError, ValueError):
        return None


def _find_libraries():
    roots = []
    for root in _ROOTS:
        try:
            resolved = root.resolve(strict=True)
            if (any(resolved.is_relative_to(allowed) for allowed in _ROOTS)
                    and _secure_path(resolved, directory=True) and resolved not in roots):
                roots.append(resolved)
        except (OSError, RuntimeError):
            continue
    directories = list(roots)
    for root in roots:
        try:
            for child in sorted(root.iterdir()):
                # Do not follow directory aliases or search outside trusted roots.
                try:
                    if _secure_path(child, directory=True):
                        directories.append(child)
                except OSError:
                    continue
        except OSError:
            continue
    result = {}
    for name in _LIBRARIES:
        for directory in directories:
            target = _valid_library(directory / name, roots)
            if target is not None:
                result[name] = target
                break
        else:
            return None
    return result


class HostGraphics:
    """Own the private loader directory for the lifetime of a worker."""

    def __init__(self, temporary_directory):
        self._temporary_directory = temporary_directory
        self.path = temporary_directory.name

    def close(self):
        self._temporary_directory.cleanup()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        self.close()


def prepare_host_graphics(*, requested=False, packaged_native_worker=False):
    """Return a HostGraphics owner only for an explicitly requested native worker.

    None means use the existing bundled-library behavior unchanged. No process
    is launched and no compatibility or runtime fallback is performed here.
    """
    if (requested is not True or packaged_native_worker is not True
            or sys.platform != 'linux' or platform.machine() != 'x86_64'):
        return None
    try:
        libraries = _find_libraries()
        if libraries is None:
            return None
        # Ignore TMPDIR; require a root-owned /tmp with sticky protection if writable.
        tmp = Path('/tmp').lstat()
        if (not _secure_path(Path('/'), directory=True) or not stat.S_ISDIR(tmp.st_mode)
                or tmp.st_uid != 0 or (tmp.st_mode & 0o022 and not tmp.st_mode & stat.S_ISVTX)):
            return None
        temporary_directory = tempfile.TemporaryDirectory(prefix='zaptux-host-graphics-', dir='/tmp')
        try:
            for name in _LIBRARIES:
                os.symlink(libraries[name], os.path.join(temporary_directory.name, name))
        except BaseException:
            temporary_directory.cleanup()
            raise
        return HostGraphics(temporary_directory)
    except (OSError, ValueError):
        return None
