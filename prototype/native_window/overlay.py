"""Experimental X11 top-level Qt overlay; not an application backend.

The overlay is a separate translucent X11 window. Its input shape includes only
HUD controls, allowing the rest of the window to pass pointer input through.
This deliberately does not attempt to forward events from the video window.
"""

import ctypes as C
import ctypes.util
import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtWidgets import QLabel, QWidget

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from app.hud import Hud
from native import bind


class Rectangle(C.Structure):
    _fields_ = [('x', C.c_short), ('y', C.c_short),
                ('width', C.c_ushort), ('height', C.c_ushort)]


class NativeOverlay(QWidget):
    """Follow a Qt host using an X11 transient overlay with a shaped input region."""

    def __init__(self, host, diagnostics=None):
        super().__init__(host, Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowDoesNotAcceptFocus)

        x11, xext = ctypes.util.find_library('X11'), ctypes.util.find_library('Xext')
        if not x11 or not xext:
            raise RuntimeError('X11 and Xext libraries are required')
        self._xlib, self._xext = C.CDLL(x11), C.CDLL(xext)
        p, w, i = C.c_void_p, C.c_ulong, C.c_int
        self._open = bind(self._xlib, 'XOpenDisplay', p, C.c_char_p)
        self._close = bind(self._xlib, 'XCloseDisplay', i, p)
        self._sync = bind(self._xlib, 'XSync', i, p, i)
        self._shape = bind(self._xext, 'XShapeCombineRectangles', None, p, w, i, i, i,
                           C.POINTER(Rectangle), i, i, i)
        self._display = self._open(None)
        if not self._display:
            raise RuntimeError('XOpenDisplay failed')
        self._host = host
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.hud = Hud(self)
        self.diagnostics = diagnostics or QLabel()
        self.diagnostics.setParent(self)
        if diagnostics is None:
            self.diagnostics.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            self.diagnostics.setStyleSheet('background: rgba(0, 0, 0, 190); color: white; padding: 6px;')
        self.diagnostics.move(12, 12)
        self.diagnostics.hide()
        host.installEventFilter(self)
        host.window().installEventFilter(self)
        self.hud.installEventFilter(self)

    def eventFilter(self, watched, event):
        if watched is self.hud and event.type() in (QEvent.Type.Show, QEvent.Type.Hide,
                                                    QEvent.Type.Move, QEvent.Type.Resize):
            QTimer.singleShot(0, self.update_input_shape)
        elif watched in (self._host, self._host.window()) and event.type() in (
                QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide,
                QEvent.Type.WindowStateChange):
            QTimer.singleShot(0, self.follow_host)
        return super().eventFilter(watched, event)

    def follow_host(self):
        if not self._display:
            return
        if not self._host.isVisible():
            self.hide()
            return
        self.setGeometry(self._host.mapToGlobal(QPoint(0, 0)).x(),
                         self._host.mapToGlobal(QPoint(0, 0)).y(),
                         self._host.width(), self._host.height())
        self.hud.reposition()
        self.show()
        self.update_input_shape()

    def update_input_shape(self):
        if not self._display or not self.isVisible():
            return
        ratio = self.devicePixelRatioF()
        rect = self.hud.geometry()
        area = Rectangle(round(rect.x() * ratio), round(rect.y() * ratio),
                         round(rect.width() * ratio), round(rect.height() * ratio))
        count = int(self.hud.isVisible() and area.width > 0 and area.height > 0)
        # ShapeInput=2, ShapeSet=0, Unsorted=0. Only the HUD intercepts input.
        self._shape(self._display, int(self.winId()), 2, 0, 0, C.byref(area), count, 0, 0)
        self._sync(self._display, 0)

    def shutdown(self):
        self._host.removeEventFilter(self)
        self._host.window().removeEventFilter(self)
        self.hide()
        if self._display:
            self._close(self._display)
            self._display = None
