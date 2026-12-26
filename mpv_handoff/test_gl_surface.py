import os
import unittest
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')

from PySide6.QtCore import QObject, Signal
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from mpv_handoff.gl_surface import MpvGlSurface


class Context(QObject):
    aboutToBeDestroyed = Signal()

    def getProcAddress(self, name):
        return 42


class Core:
    def __init__(self):
        self.render_context = False
        self.calls = []
        self.create_error: Exception | None = None
        self.render_error: Exception | None = None

    def create_render_context(self, resolver, callback):
        self.calls.append(('create', resolver(None, b'glTest')))
        if self.create_error:
            raise self.create_error
        self.render_context = True
        self.callback = callback

    def render(self, *args):
        self.calls.append(('render', *args))
        if self.render_error:
            raise self.render_error

    def free_render_context(self):
        self.calls.append(('free',))
        self.render_context = False


class SurfaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.core = Core()
        self.surface = MpvGlSurface(self.core, init_timeout_ms=20)
        self.context = Context()
        self.errors = []
        self.ready = []
        self.surface.failed.connect(self.errors.append)
        self.surface.ready.connect(lambda: self.ready.append(True))
        self.patches = [
            patch.object(self.surface, 'context', return_value=self.context),
            patch.object(self.surface, 'makeCurrent'),
            patch.object(self.surface, 'doneCurrent')]
        for p in self.patches:
            p.start()
        context_patch = patch('mpv_handoff.gl_surface.QOpenGLContext')
        self.patches.append(context_patch)
        self.context_class = context_patch.start()
        self.context_class.currentContext.return_value = self.context
        self.addCleanup(self.cleanup)

    def cleanup(self):
        self.surface.shutdown()
        self.surface.deleteLater()
        for p in reversed(self.patches):
            p.stop()

    def test_deadline_rejects_late_initialization(self):
        self.surface.start()
        QTest.qWait(60)
        self.assertEqual(self.errors, ['OpenGL initialization timed out'])
        self.surface.initializeGL()
        self.assertEqual(self.core.calls, [])
        self.assertEqual(self.ready, [])

    def test_initialize_render_and_release(self):
        self.surface.resize(100, 50)
        self.surface.start()
        self.surface.initializeGL()
        self.assertEqual(self.ready, [True])
        with patch.object(self.surface, 'devicePixelRatioF', return_value=2.0), \
             patch.object(self.surface, 'defaultFramebufferObject', return_value=9):
            self.surface.paintGL()
        self.assertEqual(self.core.calls, [('create', 42), ('render', 9, 200, 100)])
        self.surface.shutdown()
        self.surface.shutdown()
        self.assertEqual(self.core.calls[-1], ('free',))
        self.assertEqual(self.errors, [])

    def test_init_error_emits_once(self):
        self.core.create_error = RuntimeError('bad renderer')
        self.surface.start()
        self.surface.initializeGL()
        self.surface._init_timed_out()
        self.assertEqual(len(self.errors), 1)
        self.assertIn('bad renderer', self.errors[0])
        self.assertFalse(self.core.render_context)

    def test_unexpected_init_error_is_reported(self):
        self.core.create_error = LookupError('unexpected renderer failure')
        self.surface.start()
        self.surface.initializeGL()
        self.assertEqual(self.errors, ['OpenGL initialization failed: unexpected renderer failure'])

    def test_render_error_and_context_loss_release_renderer(self):
        self.surface.start()
        self.surface.initializeGL()
        self.core.render_error = RuntimeError('render error')
        self.surface.paintGL()
        self.context.aboutToBeDestroyed.emit()
        self.assertEqual(len(self.errors), 1)
        self.assertIn('render error', self.errors[0])
        self.assertEqual(self.core.calls[-1], ('free',))

    def test_context_loss_notifies_owner(self):
        self.surface.start()
        self.surface.initializeGL()
        self.context.aboutToBeDestroyed.emit()
        self.assertEqual(self.errors, ['OpenGL context was destroyed'])
        self.assertFalse(self.core.render_context)

    def test_failed_make_current_never_frees_and_can_retry(self):
        self.surface.start()
        self.surface.initializeGL()
        self.context_class.currentContext.return_value = None
        self.context.aboutToBeDestroyed.emit()
        self.assertIn('renderer cleanup failed', self.errors[0])
        self.assertTrue(self.core.render_context)
        self.context_class.currentContext.return_value = self.context
        self.surface.shutdown()
        self.assertFalse(self.core.render_context)

    def test_shutdown_cleanup_failure_can_be_retried(self):
        self.surface.start()
        self.surface.initializeGL()
        self.context_class.currentContext.return_value = None
        with self.assertRaises(RuntimeError):
            self.surface.shutdown()
        self.assertTrue(self.core.render_context)
        self.context_class.currentContext.return_value = self.context
        self.surface.shutdown()
        self.assertFalse(self.core.render_context)

    def test_invalid_start_and_existing_renderer(self):
        self.core.render_context = True
        with self.assertRaises(ValueError):
            MpvGlSurface(self.core)
        self.core.render_context = False
        self.surface.start()
        with self.assertRaises(RuntimeError):
            self.surface.start()


if __name__ == '__main__':
    unittest.main()
