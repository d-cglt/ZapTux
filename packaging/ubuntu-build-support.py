#!/usr/bin/env python3
"""Helpers for the isolated Ubuntu build; this is not a hermetic build system."""
import argparse
import hashlib
import importlib.util
import os
import subprocess
import tempfile
from pathlib import Path

SOURCE_DIRS = ('app', 'channels', 'mpv_handoff', 'setup_ui', 'virtual_tv',
               'assets', 'prototype', 'packaging')
SOURCE_FILES = ('LICENSE', 'timeline.py')


def source_files(root):
    """Reject symlinks rather than omit content that the AppImage builder follows."""
    root = Path(root)
    files = []

    def check_link(path):
        if path.is_symlink():
            raise ValueError(f'Ubuntu source manifest does not support symlinks: {path}')

    def walk_error(exc):
        raise exc

    for name in SOURCE_DIRS:
        directory = root / name
        check_link(directory)
        if not directory.is_dir():
            raise ValueError(f'missing source directory: {directory}')
        for parent, directories, filenames in os.walk(directory, onerror=walk_error):
            parent = Path(parent)
            directories[:] = sorted(d for d in directories if d != '__pycache__')
            for name in directories:
                check_link(parent / name)
            for name in sorted(filenames):
                path = parent / name
                check_link(path)
                if path.is_file():
                    files.append(path.relative_to(root))
    for name in SOURCE_FILES:
        path = root / name
        check_link(path)
        if not path.is_file():
            raise ValueError(f'missing source file: {path}')
        files.append(path.relative_to(root))
    return sorted(files)


def write_manifest(root, stream):
    root = Path(root)
    for relative in source_files(root):
        with (root / relative).open('rb') as source:
            digest = hashlib.sha256()
            for chunk in iter(lambda: source.read(1024 * 1024), b''):
                digest.update(chunk)
        name = str(relative)
        escaped = '\\' in name or '\n' in name
        name = name.replace('\\', '\\\\').replace('\n', '\\n')
        print(f'{chr(92) if escaped else ""}{digest.hexdigest()}  {name}', file=stream)


def preflight_output(output):
    builder_path = Path(__file__).with_name('build-appimage.py')
    spec = importlib.util.spec_from_file_location('zaptux_build_appimage', builder_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f'cannot load builder: {builder_path}')
    builder = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(builder)
    builder.prepare_output(output)


def check_artifact(artifact):
    """Run the candidate's own offline check without inherited Python or Qt settings."""
    with tempfile.TemporaryDirectory(prefix='zaptux-check-home-') as home:
        env = {'HOME': home, 'PATH': '/usr/bin:/bin', 'QT_QPA_PLATFORM': 'offscreen'}
        subprocess.run([str(artifact), '--appimage-extract-and-run', '--package-check'],
                       env=env, check=True, timeout=150)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('manifest', 'output', 'check'))
    parser.add_argument('path', type=Path)
    args = parser.parse_args()
    if args.action == 'manifest':
        import sys
        write_manifest(args.path, sys.stdout)
    elif args.action == 'output':
        preflight_output(args.path)
    else:
        check_artifact(args.path)


if __name__ == '__main__':
    main()
