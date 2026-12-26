"""Experimental Qt/libmpv render surface; not connected to the player controller.

The caller owns the core and its playback lifecycle. It must keep the core alive
until shutdown() has freed the render context and must not render it elsewhere.
A failed signal is a request to abandon this surface, not a software fallback.
If cleanup fails, the owner must not destroy the core while its render context
still exists; shutdown() may be retried if the GL context remains usable.
"""

from PySide6.QtCore import Qt, QTimer, Signal, Slot
from PySide6.QtGui import QOpenGLContext
from PySide6.QtOpenGLWidgets import QOpenGLWidget


class MpvGlSurface(QOpenGLWidget):
    ready = Signal()
    failed = Signal(str)
    _frame_requested = Signal()

    def __init__(self, core, parent=None, *, init_timeout_ms=3000):
        super().__init__(parent)
        if type(init_timeout_ms) is not int or init_timeout_ms <= 0:
            raise ValueError('init_timeout_ms must be a positive integer')
        if core.render_context:
            raise ValueError('core already has a render context')
        self._core = core
        self._state = 'new'
        self._context = None
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(init_timeout_ms)
        self._timer.timeout.connect(self._init_timed_out)
        self._frame_requested.connect(self.update, Qt.ConnectionType.QueuedConnection)

    def start(self):
        """Arm the deadline before showing the widget; the Qt event loop must run.

        This bounds waiting for Qt to invoke initializeGL, not a blocking native
        GL or libmpv call, which cannot be interrupted on the GUI thread.
        """
        if self._state != 'new':
            raise RuntimeError('surface already started or closed')
        self._state = 'initializing'
        self._timer.start()

    def initializeGL(self):
        if self._state != 'initializing':
            return
        try:
            self._context = self.context()
            if self._context is None:
                raise RuntimeError('Qt did not provide an OpenGL context')
            self._context.aboutToBeDestroyed.connect(self._context_destroyed, Qt.ConnectionType.DirectConnection)
            context = self._context

            def resolve(_opaque, name):
                address = context.getProcAddress(name)
                return int(address) if address else None

            def request_frame(_opaque):
                try:
                    self._frame_requested.emit()
                except RuntimeError:
                    pass  # Qt may already have deleted the widget.

            self._core.create_render_context(resolve, request_frame)
        except Exception as exc:  # noqa: BLE001 - Qt callback boundary must report failures to the owner.
            self._fail(f'OpenGL initialization failed: {exc}')
            return
        self._timer.stop()
        self._state = 'ready'
        self.ready.emit()

    def paintGL(self):
        if self._state != 'ready':
            return
        try:
            ratio = self.devicePixelRatioF()
            self._core.render(self.defaultFramebufferObject(), round(self.width() * ratio),
                              round(self.height() * ratio))
        except Exception as exc:  # noqa: BLE001 - Qt callback boundary must report failures to the owner.
            self._fail(f'OpenGL rendering failed: {exc}')

    @Slot()
    def _init_timed_out(self):
        if self._state == 'initializing':
            self._fail('OpenGL initialization timed out')

    @Slot()
    def _context_destroyed(self):
        if self._state not in ('closed', 'failed'):
            self._fail('OpenGL context was destroyed')

    def _release(self):
        context = self._context
        if self._core.render_context:
            self.makeCurrent()
            try:
                if context is None or QOpenGLContext.currentContext() != context:
                    raise RuntimeError('cannot make renderer context current')
                self._core.free_render_context()
            finally:
                self.doneCurrent()
        if context is not None:
            try:
                context.aboutToBeDestroyed.disconnect(self._context_destroyed)
            except (RuntimeError, TypeError):
                pass
        self._context = None

    def _fail(self, message):
        if self._state in ('closed', 'failed'):
            return
        self._state = 'failed'
        self._timer.stop()
        try:
            self._release()
        except Exception as exc:  # noqa: BLE001 - Include cleanup failures in the signal to the owner.
            message += f'; renderer cleanup failed: {exc}'
        self.failed.emit(message)

    def shutdown(self):
        """Release the renderer on the GUI thread before the core is destroyed."""
        if self._state == 'closed':
            return
        self._timer.stop()
        self._state = 'failed'
        self._release()
        self._state = 'closed'
