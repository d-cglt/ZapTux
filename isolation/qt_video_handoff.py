"""Qt OpenGL adapter for the separate core-per-attempt experiment."""


import logging
import os
import re
from pathlib import Path
from urllib.parse import urlsplit

from mpv_attempt import _binding
from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from video_handoff import VideoHandoff

logger = logging.getLogger(__name__)


def _video_source(value):
    """Return (source type, mpv input) for a local file or HTTP(S) URL.

    This checks only the initial input, not redirects or references in media or
    playlists. It is not a network sandbox; do not use with untrusted URLs or
    media. URL playback may invoke the installed yt-dlp/youtube-dl executable,
    which can make additional requests and has its own configuration.
    """
    value = os.fsdecode(os.fspath(value))
    if re.match(r'^[a-zA-Z][a-zA-Z0-9+.-]*:', value):
        if any(c.isspace() or ord(c) < 32 or ord(c) == 127 or c == '\\' for c in value):
            raise ValueError('invalid URL')
        try:
            url = urlsplit(value)
            if url.scheme.lower() not in ('http', 'https') or not url.hostname:
                raise ValueError('expected an HTTP(S) URL or existing local file')
            _ = url.port  # Validate the port without changing the original URL.
        except ValueError:
            raise ValueError('invalid or unsupported URL') from None
        return 'url', value
    path = Path(value).resolve()
    if not path.is_file():
        raise ValueError('expected an existing local file')
    return 'file', str(path)


class QtAttempt:
    def __init__(self, widget, path, generation):
        self.widget, self.path, self.generation = widget, path, generation
        self.core = None
        self.source_type = None


    def start(self):
        self.source_type, source = _video_source(self.path)
        if not self.widget.isValid():
            raise RuntimeError('Qt OpenGL widget is not initialized')
        self.core = _binding.Mpv(ytdl=self.source_type == 'url')

        widget = self.widget
        widget.makeCurrent()
        try:
            context = widget.context()

            def resolve(_ctx, name):
                address = context.getProcAddress(name)
                return int(address) if address else None

            def request_frame(_ctx):
                try:
                    widget.frame_requested.emit(self.generation)
                except RuntimeError:
                    pass

            self.core.create_render_context(resolve, request_frame)
        finally:
            widget.doneCurrent()
        self.core.load(source, 1)

    def poll(self):
        core = self.core
        if core is None:
            raise RuntimeError('cannot poll an unstarted or retired attempt')
        results = []
        for _ in range(256):
            event = core.poll_event()
            if event is None:
                break
            if event['id'] == 8:
                results.append(('loaded', None))
            elif event['id'] == 5 and event['error'] < 0:
                results.append(('error', core.error_string(event['error'])))
            elif event['id'] == 7:
                if event.get('reason') == 4:
                    results.append(('error', core.error_string(event['file_error'])))
                elif event.get('reason') == 5:
                    results.append(('error', 'playlist redirects are not supported'))
            elif event['id'] in (1, 24):
                results.append(('error', 'libmpv shutdown or event queue overflow'))

        return results

    def retire(self, finished):
        if self.core is None:
            finished()
            return
        core, self.core = self.core, None
        if core.render_context:
            self.widget.makeCurrent()
            try:
                core.free_render_context()
            finally:
                self.widget.doneCurrent()
        core.close(finished)


class VideoWidget(QOpenGLWidget):
    """Use on the Qt GUI thread; call shutdown before destroying the widget."""

    frame_requested = Signal(object)

    def __init__(self, parent=None, max_retired=2):
        super().__init__(parent)
        self.handoff = VideoHandoff(lambda path, gen: QtAttempt(self, path, gen), max_retired)
        self.frame_requested.connect(self._request_frame, Qt.ConnectionType.QueuedConnection)
        self.timer = QTimer(self)
        self.timer.setInterval(20)
        self.timer.timeout.connect(self._pump)
        self.timer.start()
        self._gl_context = None

    def initializeGL(self):
        self._gl_context = self.context()
        self._gl_context.aboutToBeDestroyed.connect(self._context_lost, Qt.ConnectionType.DirectConnection)

    def load_file(self, path, timeout=10):
        """Load a local file or HTTP(S) URL, using mpv's yt-dlp hook for URLs.

        Extraction requires a compatible mpv hook and yt-dlp on PATH. Errors
        are reported through handoff.status. Cancellation retires the core
        asynchronously; prompt termination of an active extractor is unverified.
        Renderer cleanup and attempt startup still run on the GUI thread, so
        the timeout cannot interrupt either. A stuck destroy occupies a retired
        slot and may delay later loads or process exit. Keep the event loop
        running until all retired cores have completed.
        """
        return self.handoff.load(path, timeout)

    def cancel_pending(self):
        """Cancel a request still loading; do not stop loaded playback."""
        return self.handoff.cancel_pending()

    def _pump(self):
        previous = self.handoff.current
        self.handoff.pump()
        if self.handoff.current is not previous:
            self.update()

    @Slot(object)
    def _request_frame(self, generation):
        current = self.handoff.current
        if current and generation == current[0]:
            self.update()


    def paintGL(self):
        current = self.handoff.current
        if current and current[1].core and current[1].core.render_context:
            try:
                ratio = self.devicePixelRatioF()
                current[1].core.render(self.defaultFramebufferObject(), round(self.width() * ratio), round(self.height() * ratio))
            except Exception as exc:
                logger.exception('Video rendering failed')
                self.handoff._retire_current()
                self.handoff.status = ('error', str(exc))

    @Slot()
    def _context_lost(self):
        self.handoff.cancel()
        self.handoff.status = ('error', 'Qt OpenGL context was destroyed')
        self._gl_context = None

    def shutdown(self):
        self.handoff.close()
        # Keep pumping after shutdown so retirement completions remain observable.

    def closeEvent(self, event):
        self.shutdown()
        super().closeEvent(event)
