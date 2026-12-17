"""Local-file attempt tested with audio and a fake renderer, not real video.

The controller attaches only after FILE_LOADED, too late to create the libmpv
render context needed before video load. Workers poll and request core shutdown;
retirement does not guarantee when resources are reclaimed.
"""

import importlib.util
import logging
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

# Resolve relative to this file, not the current working directory or sys.path.
_spec = importlib.util.spec_from_file_location('zaptux_prototype_mpv', Path(__file__).resolve().parent.parent / 'prototype' / 'mpv_binding.py')
if _spec is None or _spec.loader is None:
    raise ImportError('could not load prototype mpv binding')
_binding = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_binding)


class MpvAttempt:
    def __init__(self, path, emit):
        self.path, self.emit = path, emit
        self.stop = threading.Event()
        self.thread = None

    def start(self):
        path = Path(self.path).resolve()
        if not path.is_file():
            raise ValueError('expected an existing local file')
        self.path = str(path)
        self.thread = threading.Thread(target=self._run, name='isolated-mpv', daemon=True)
        self.thread.start()

    def retire(self):
        self.stop.set()

    def _run(self):
        core = None
        try:
            if self.stop.is_set():
                return
            core = _binding.Mpv()
            if self.stop.is_set():
                return
            core.load(self.path, 1)
            while not self.stop.is_set():
                event = core.poll_event()
                if event is None:
                    self.stop.wait(0.01)
                elif event['id'] == 8:  # MPV_EVENT_FILE_LOADED
                    self.emit('loaded', core)
                    # Keep the handle alive until the owner detaches and retires it.
                    self.stop.wait()
                    break
                elif event['id'] == 5 and event['error'] < 0:  # command reply
                    self.emit('error', core.error_string(event['error']))
                elif event['id'] == 7 and event.get('reason') == 4:  # end-file error
                    self.emit('error', core.error_string(event['file_error']))
        except Exception as exc:
            logger.exception('Isolated mpv attempt failed')
            self.emit('error', str(exc))
        finally:
            if core is not None:
                core.close()
