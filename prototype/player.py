"""Minimal Qt OpenGL video widget and overlay, backed by libmpv."""

import logging
import os
import sys

from gl_info import current_gl_info
from mpv_binding import Mpv
from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication
from PySide6.QtOpenGLWidgets import QOpenGLWidget
from PySide6.QtWidgets import QApplication, QLabel, QMainWindow

logger = logging.getLogger(__name__)


class VideoWidget(QOpenGLWidget):
    """Render libmpv frames only with this widget's GL context current."""

    frame_requested = Signal()
    failed = Signal(str)
    terminated = Signal()
    lifecycle = Signal(object)  # dict: generation, state, and optional details
    gl_info_changed = Signal(object)  # point-in-time context diagnostics

    def __init__(self, filename, parent=None):
        super().__init__(parent)
        self.mpv = Mpv()
        self._closed = False
        self._gl_context = None
        self.gl_info = None  # latest context snapshot, or None without a context
        self._filename = filename
        self._generation = 0
        self._pending = None
        self._inflight = None
        self._entries = {}
        self._redirects = []
        self._playing_entry = None
        self._event_broken = False
        self._event_timer = QTimer(self)
        self._event_timer.setInterval(20)
        self._event_timer.timeout.connect(self._consume_events)
        self._event_timer.start()
        self.frame_requested.connect(self.update, Qt.ConnectionType.QueuedConnection)

    def initializeGL(self):
        """Create libmpv's renderer after Qt has made the GL context current."""
        if self._closed or self.mpv.render_context:
            return
        try:
            self._gl_context = self.context()
            context = self._gl_context
            context.aboutToBeDestroyed.connect(self.cleanup_gl, Qt.ConnectionType.DirectConnection)
            try:
                self.gl_info = current_gl_info()
            except Exception:
                logger.exception("OpenGL diagnostics unavailable")
                self.gl_info = {"platform": None, "vendor": None, "renderer": None,
                                "version": None, "classification": "unknown"}
            self.gl_info_changed.emit(self.gl_info.copy())

            def resolve(_ctx, name):
                address = context.getProcAddress(name)
                return int(address) if address else None

            def request_frame(_ctx):
                # libmpv may call from any thread; never touch GL or widgets here.
                try:
                    self.frame_requested.emit()
                except RuntimeError:
                    pass  # Qt may already have destroyed the receiver.

            self.mpv.create_render_context(resolve, request_frame)
            # Recreating the renderer can discard the video output. Reloading
            # restores playback, but deliberately does not preserve position.
            if self._filename is not None:
                self.load_file(self._filename)
        except Exception as exc:
            logger.exception("OpenGL initialization failed")
            self.failed.emit(f"OpenGL initialization failed: {exc}")

    def load_file(self, filename):
        """Request a local file on the GUI thread and return its generation.

        New requests supersede older ones, including while a command is in
        flight. Lifecycle correlation is experimental: libmpv does not identify
        the command that caused START_FILE. The next unrecognized start is
        assumed to belong to the in-flight command; an unrelated or delayed
        start can be misattributed and affect the active request. Generation
        filtering only excludes events whose associations are already correct.
        Loads require a renderer; before initialization only the latest is retained.
        No timeout, playlist/redirect support, or playback-position restoration
        is provided. A missing reply or start event stalls later submissions.
        Paths are treated as local paths, not URLs. Receivers using queued
        signal delivery must recheck the generation when handling an event;
        it may have been superseded after emission.
        """
        if self._closed or self._event_broken:
            raise RuntimeError("player is closed or event correlation was lost")
        filename = os.path.abspath(os.fsdecode(filename))
        self._filename = filename
        self._generation += 1
        if self._generation >= 2**64:
            raise OverflowError("load generation exhausted")
        self._pending = (self._generation, filename)
        self._submit_pending()
        return self._generation

    def _submit_pending(self):
        if self._closed or self._event_broken or self._inflight or not self._pending or not self.mpv.render_context:
            return
        generation, filename = self._pending
        self._pending = None
        self._inflight = {"generation": generation, "reply": False, "start": False}
        try:
            self.mpv.load(filename, generation)
        except Exception as exc:
            logger.exception("Failed to submit load")
            self._inflight = None
            self._notify(generation, "error", message=str(exc))

    def _notify(self, generation, state, **details):
        if not self._closed and generation == self._generation:
            self.lifecycle.emit(dict(generation=generation, state=state, **details))

    @Slot()
    def _consume_events(self):
        if self._closed:
            return
        # Bound work per tick so a busy event queue cannot monopolize Qt.
        for _ in range(256):
            event = self.mpv.poll_event()
            if event is None:
                break
            kind = event["id"]
            if kind in (1, 24):
                self._event_broken = True
                self._pending = None
                self._inflight = None
                self._entries.clear()
                self._redirects.clear()
                self._playing_entry = None
                self.failed.emit("libmpv shut down" if kind == 1 else "libmpv event queue overflow; correlation lost")
                return
            if kind == 5:
                pending = self._inflight
                if pending and event["request_id"] == pending["generation"]:
                    pending["reply"] = True
                    if event["error"] < 0:
                        self._inflight = None
                        self._notify(pending["generation"], "error", message=self.mpv.error_string(event["error"]))
                    elif pending["start"]:
                        self._inflight = None
            elif kind == 6:
                entry = event.get("entry_id")
                pending = self._inflight
                self._playing_entry = entry
                redirected = entry is not None and any(start <= entry < end for start, end in self._redirects)
                # Heuristic only: neither START_FILE nor the async reply links
                # this entry ID to this command. Redirect information may arrive
                # too late to identify an unrelated start.
                if pending and not pending["start"] and entry is not None and not redirected:
                    pending["start"] = True
                    self._entries[entry] = pending["generation"]
                    self._notify(pending["generation"], "start", entry_id=entry)
                    if pending["reply"]:
                        self._inflight = None
            elif kind == 8:
                entry = self._playing_entry
                generation = self._entries.get(entry)
                if generation is not None:
                    self._notify(generation, "loaded", entry_id=entry)
            elif kind == 7:
                entry = event.get("entry_id")
                generation = self._entries.pop(entry, None)
                if event.get("insert_count", 0) > 0:
                    start = event["insert_id"]
                    self._redirects.append((start, start + event["insert_count"]))
                if entry == self._playing_entry:
                    self._playing_entry = None
                if generation is not None:
                    reason = event["reason"]
                    if reason == 4:
                        self._notify(generation, "error", entry_id=entry, message=self.mpv.error_string(event["file_error"]))
                    elif reason == 5:
                        self._notify(generation, "error", entry_id=entry, message="playlist redirects are not supported")
                    else:
                        self._notify(generation, "end", entry_id=entry, reason=reason)
            self._submit_pending()

    def paintGL(self):
        """Draw into QOpenGLWidget's framebuffer, not the default FBO 0."""
        if self._closed or not self.mpv.render_context:
            return
        try:
            ratio = self.devicePixelRatioF()
            self.mpv.render(self.defaultFramebufferObject(), round(self.width() * ratio), round(self.height() * ratio))
        except Exception as exc:
            logger.exception("Video rendering failed")
            self.failed.emit(f"Video rendering failed: {exc}")

    @Slot()
    def cleanup_gl(self):
        """Release libmpv GL resources before Qt destroys the GL context."""
        if self.mpv.render_context:
            self.makeCurrent()
            try:
                self.mpv.free_render_context()
            finally:
                self.doneCurrent()
        if self._gl_context is not None:
            try:
                self._gl_context.aboutToBeDestroyed.disconnect(self.cleanup_gl)
            except (RuntimeError, TypeError):
                pass
            self._gl_context = None
        self.gl_info = None

    def shutdown(self):
        """Release GL resources, then terminate the core asynchronously."""
        if not self._closed:
            self._closed = True
            self._event_timer.stop()
            self._pending = None
            self._inflight = None
            self._entries.clear()
            self._redirects.clear()
            self.cleanup_gl()

            def notify_terminated():
                try:
                    self.terminated.emit()
                except RuntimeError:
                    pass  # The widget can be deleted before the worker finishes.

            self.mpv.close(notify_terminated)


class PlayerWindow(QMainWindow):
    """A video window with a small non-interactive HUD and fullscreen keys."""

    def __init__(self, filename):
        super().__init__()
        self._exit_code = 0
        self.setWindowTitle("libmpv OpenGL prototype")
        self.video = VideoWidget(filename, self)
        self.setCentralWidget(self.video)
        self.hud = QLabel("F11: fullscreen   Esc: exit fullscreen / close", self.video)
        self.hud.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.hud.setStyleSheet("color: white; background: rgba(0, 0, 0, 160); padding: 6px;")
        self.hud.move(12, 12)
        self.hud.adjustSize()
        self.hud.show()
        self.video.failed.connect(self._error)
        self.video.lifecycle.connect(self._lifecycle)
        self.resize(960, 540)

    @Slot(object)
    def _lifecycle(self, event):
        if event["state"] == "error":
            self._error(f"File playback failed: {event['message']}")

    @Slot(str)
    def _error(self, message):
        if not self.video._closed:
            print(message, file=sys.stderr)
            self._exit_code = 1
            self.close()

    def keyPressEvent(self, event):
        """Toggle fullscreen with F11; Escape exits fullscreen or closes."""
        if event.key() == Qt.Key.Key_F11:
            self.showNormal() if self.isFullScreen() else self.showFullScreen()
        elif event.key() == Qt.Key.Key_Escape:
            self.showNormal() if self.isFullScreen() else self.close()
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        """Tear down the renderer before Qt destroys the widget."""
        self.video.shutdown()
        super().closeEvent(event)


def main():
    """Open a local media file specified as the sole command-line argument."""
    import os

    if len(sys.argv) != 2 or not os.path.isfile(sys.argv[1]):
        print(f"Usage: {sys.argv[0]} LOCAL_VIDEO_FILE", file=sys.stderr)
        return 2
    app = QApplication(sys.argv)
    # The single-window prototype must not exit while mpv is terminating.
    app.setQuitOnLastWindowClosed(False)
    if QGuiApplication.platformName() == "offscreen":
        print("The Qt offscreen platform does not support QOpenGLWidget; use a graphical display.", file=sys.stderr)
        return 1
    try:
        window = PlayerWindow(os.path.abspath(sys.argv[1]))
        window.video.gl_info_changed.connect(lambda info: print(f"OpenGL context: {info}", file=sys.stderr))
        window.video.terminated.connect(lambda: app.exit(window._exit_code), Qt.ConnectionType.QueuedConnection)
        window.show()
        return app.exec()
    except Exception as exc:
        logger.exception("Cannot start player")
        print(f"Cannot start player: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
