#!/usr/bin/env python3
"""Run bundled yt-dlp with the bundled Node and without remote components."""
import runpy
import sys
from pathlib import Path


def main():
    args = sys.argv[1:]
    try:
        end_options = args.index('--')
    except ValueError:
        end_options = len(args)
    node = Path(__file__).resolve().with_name('node')
    policy = ['--ignore-config', '--no-remote-components', '--no-js-runtimes',
              '--js-runtimes', f'node:{node}']
    sys.argv = ['yt-dlp', *args[:end_options], *policy, *args[end_options:]]
    runpy.run_module('yt_dlp', run_name='__main__', alter_sys=False)


if __name__ == '__main__':
    main()
