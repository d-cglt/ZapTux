"""XCB top-level input and HUD overlay for a native video child window."""

import logging

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer
from PySide6.QtGui import QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget

log = logging.getLogger('zaptux.audio')



class NativeOverlay(QWidget):
    """Follow the video surface while keeping the application's own HUD above it."""

    def __init__(self, host):
        # The HUD follows the video surface, including fullscreen over panels.
        # A WM-managed tool window can be confined to the available work area.
        super().__init__(host.window(), Qt.WindowType.Tool | Qt.WindowType.FramelessWindowHint |
                         Qt.WindowType.WindowDoesNotAcceptFocus |
                         Qt.WindowType.X11BypassWindowManagerHint)
        self._running = True
        self._host = host
        self.hud = None
        self._geometry_timer = QTimer(self)
        self._geometry_timer.setSingleShot(True)
        self._geometry_timer.setInterval(400)
        self._geometry_timer.timeout.connect(self._log_geometry)

        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        # Observe modal dialogs as well as the host; override-redirect windows
        # are not stacked below dialogs or other applications by the WM.
        app = QApplication.instance()
        if app is None:
            raise RuntimeError('QApplication is required')
        app.installEventFilter(self)

    def attach_hud(self, hud):
        self.hud = hud

    def eventFilter(self, watched, event):
        kind = event.type()

        window = self._host.window()
        if isinstance(event, QMouseEvent) and (watched is self or watched is self.hud):
            if QApplication.activeModalWidget() is not None:
                return True
            if (kind in (QEvent.Type.MouseButtonPress, QEvent.Type.MouseButtonDblClick)
                    and self._running and self.isVisible() and self._host.isVisible()
                    and not window.isMinimized() and not window.isActiveWindow()):
                # An ignored HUD press can propagate to the overlay; request activation once.
                over_hud = (watched is self and self.hud is not None and self.hud.isVisible()
                            and self.hud.rect().contains(self.hud.mapFromGlobal(event.globalPosition().toPoint())))
                if not over_hud:
                    window.activateWindow()
        topmost = bool(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        if ((not topmost and (kind == QEvent.Type.ApplicationDeactivate or
                              (watched is window and kind == QEvent.Type.WindowDeactivate))) or
                (isinstance(watched, QWidget) and watched.isModal() and kind == QEvent.Type.Show) or
                (watched in (self._host, window) and kind == QEvent.Type.Hide) or
                (watched is window and kind == QEvent.Type.WindowStateChange and window.isMinimized())):
            self.hide()
        if ((watched in (self._host, self._host.window()) and kind in (
                QEvent.Type.Move, QEvent.Type.Resize, QEvent.Type.Show, QEvent.Type.Hide,
                QEvent.Type.WindowStateChange, QEvent.Type.WindowActivate, QEvent.Type.WindowDeactivate)) or
                kind in (QEvent.Type.ApplicationActivate, QEvent.Type.ApplicationDeactivate) or
                (isinstance(watched, QWidget) and watched.isModal() and
                 kind in (QEvent.Type.Show, QEvent.Type.Hide))):
            QTimer.singleShot(0, self, self.follow_host)
        return super().eventFilter(watched, event)

    def follow_host(self):
        if not self._running:
            return
        window = self._host.window()
        topmost = bool(window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
        if (not self._host.isVisible() or window.isMinimized() or
                QApplication.activeModalWidget() is not None or
                (not topmost and (QApplication.applicationState() != Qt.ApplicationState.ApplicationActive or
                                  not window.isActiveWindow()))):
            self.hide()
            return
        origin = self._host.mapToGlobal(QPoint(0, 0))
        self.setGeometry(origin.x(), origin.y(), self._host.width(), self._host.height())
        if self.hud is not None:
            self.hud.reposition()
        self.show()
        self._geometry_timer.start()

    def _log_geometry(self):
        if not self._running or not self.isVisible():
            return
        host_pos = self._host.mapToGlobal(QPoint(0, 0))
        overlay_pos = self.mapToGlobal(QPoint(0, 0))
        screen = self._host.screen()
        hud = self.hud.geometry().getRect() if self.hud is not None else None
        log.info('native overlay geometry fullscreen=%s host=%s overlay=%s hud=%s screen=%s available=%s dpr=%.2f',
                 self._host.window().isFullScreen(),
                 (host_pos.x(), host_pos.y(), self._host.width(), self._host.height()),
                 (overlay_pos.x(), overlay_pos.y(), self.width(), self.height()), hud,
                 screen.geometry().getRect() if screen else None,
                 screen.availableGeometry().getRect() if screen else None,
                 self.devicePixelRatioF())


    def shutdown(self):
        self._geometry_timer.stop()
        app = QApplication.instance()
        if app is not None:
            app.removeEventFilter(self)
        self.hide()
        self._running = False
