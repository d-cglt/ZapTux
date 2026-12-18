"""Custom-painted channel banner and its optional mouse controls.

Call ``notify_mouse_move(global_pos)`` with a global QPoint from the video or
window when that surface receives mouse movement. The parent widget's own Qt
mouse movements are observed automatically. Native video surfaces may need to
forward movement explicitly. The HUD sets a pointing cursor over its controls.
"""

from PySide6.QtCore import QEvent, QObject, QPoint, QRect, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QMouseEvent, QPainter, QPen, QPolygon
from PySide6.QtWidgets import QWidget

BANNER_RADIUS = 12


def banner_margin(width, height):
    """Return the banner's inset within its viewing surface."""
    return min(16 if width >= 480 else 8, width // 2, height)


class Hud(QWidget):
    channel_down = Signal()
    channel_up = Signal()
    menu_requested = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setMouseTracking(True)
        self.hide_timer = QTimer(self)
        self.hide_timer.setSingleShot(True)
        self.hide_timer.setInterval(3000)
        self.hide_timer.timeout.connect(self._hide_if_idle)
        self._display = None
        self._number_input = None
        self._progress = None
        self._mouse_anchor = None
        self._hovered = None
        self._pressed = None
        self._inside = False
        self._menu_open = False
        self._pinned = False
        self.setCursor(Qt.CursorShape.ArrowCursor)
        parent.setMouseTracking(True)
        parent.installEventFilter(self)
        self.hide()

    def eventFilter(self, watched: QObject, event: QEvent):
        if watched is self.parent():
            if event.type() == QEvent.Type.Resize:
                self.reposition()
            elif isinstance(event, QMouseEvent) and event.type() == QEvent.Type.MouseMove:
                self.notify_mouse_move(event.globalPosition().toPoint())
        return super().eventFilter(watched, event)

    def notify_mouse_move(self, global_pos: QPoint):
        """Reveal after 15 pixels of movement; ``global_pos`` is in screen coordinates.

        Forward movements from video/window widgets here if they do not reach
        the parent event filter. The first position establishes the baseline.
        """
        pos = QPoint(global_pos)
        if self._mouse_anchor is None:
            self._mouse_anchor = pos
            return
        delta = pos - self._mouse_anchor
        if delta.x() ** 2 + delta.y() ** 2 < 15 ** 2:
            return
        self._mouse_anchor = pos
        if self._display is not None:
            self.reposition()
            self.show()
            self.raise_()
            self._restart_hide_timer()

    def _restart_hide_timer(self):
        self.hide_timer.stop()
        if self._number_input is None and self._display is not None and self._display[2] not in ('loading', 'preparing') and not self._inside and self._pressed is None and not self._menu_open and not self._pinned:
            self.hide_timer.start(3000)

    def _hide_if_idle(self):
        if self._number_input is None and not self._inside and self._pressed is None and not self._menu_open and not self._pinned and self._display is not None and self._display[2] not in ('loading', 'preparing'):
            self.hide()

    def set_pinned(self, pinned):
        """Set banner visibility mode without changing the displayed channel."""
        self._pinned = pinned
        if self._pinned and self._display is not None:
            self.reposition()
            self.show()
            self.raise_()
        self._restart_hide_timer()

    def toggle_pinned(self):
        self.set_pinned(not self._pinned)

    def set_menu_open(self, opened):
        """Keep the banner visible while its popup is being used."""
        self._menu_open = opened
        self._restart_hide_timer()

    def menu_position(self, menu_size):
        button = self._buttons()['menu']
        return self.mapToGlobal(QPoint(button.left(), -menu_size.height()))

    def reposition(self):
        parent = self.parentWidget()
        if parent is not None:
            margin = banner_margin(parent.width(), parent.height())
            height = min(56, parent.height() - margin)
            self.setGeometry(margin, parent.height() - height - margin, parent.width() - 2 * margin, height)

    def _buttons(self):
        size = min(36, self.height(), self.width() // 3)
        left = min(8, max(0, (self.width() - 3 * size) // 2))
        y = (self.height() - size) // 2
        return {
            'menu': QRect(left, y, size, size),
            'down': QRect(left + size, y, size, size),
            'up': QRect(left + 2 * size, y, size, size),
        }

    def _button_at(self, pos):
        return next((name for name, rect in self._buttons().items() if rect.contains(pos)), None)

    def _set_hovered(self, name):
        if self._hovered != name:
            self._hovered = name
            if name is None:
                self.setCursor(Qt.CursorShape.ArrowCursor)
            else:
                self.setCursor(Qt.CursorShape.PointingHandCursor)
            self.update()

    def mouseMoveEvent(self, event):
        self.notify_mouse_move(event.globalPosition().toPoint())
        self._set_hovered(self._button_at(event.position().toPoint()))
        super().mouseMoveEvent(event)

    def enterEvent(self, event):
        self._inside = True
        self.hide_timer.stop()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._inside = False
        self._set_hovered(None)
        self._restart_hide_timer()
        super().leaveEvent(event)

    def hideEvent(self, event):
        self._pressed = None
        self._inside = False
        self._set_hovered(None)
        super().hideEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._pressed = self._button_at(event.position().toPoint())
            if self._pressed is not None:
                event.accept()
                return
        super().mousePressEvent(event)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            pressed, self._pressed = self._pressed, None
            if pressed is not None:
                if pressed == self._button_at(event.position().toPoint()):
                    {'down': self.channel_down, 'up': self.channel_up,
                     'menu': self.menu_requested}[pressed].emit()
                self._restart_hide_timer()
                event.accept()
                return
        super().mouseReleaseEvent(event)

    def paintEvent(self, event):
        if self._display is None and self._number_input is None:
            return
        number, name, state = self._display if self._display is not None else ('', '', '')
        if self._number_input is not None:
            number = self._number_input
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(34, 49, 70, 217))
        painter.drawRoundedRect(self.rect(), BANNER_RADIUS, BANNER_RADIUS)

        buttons = self._buttons()
        color = QColor('#dce5ef')
        painter.setPen(QPen(color, 2, Qt.PenStyle.SolidLine,
                            Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        for key in ('down', 'up'):
            center = buttons[key].center()
            direction = 1 if key == 'down' else -1
            painter.drawPolyline(QPolygon([center + QPoint(-6, -3 * direction),
                                          center + QPoint(0, 3 * direction),
                                          center + QPoint(6, -3 * direction)]))
        center = buttons['menu'].center()
        for y in (-6, 0, 6):
            painter.drawLine(center + QPoint(-8, y), center + QPoint(8, y))

        gap = 14
        number_font = QFont(self.font())
        number_font.setPointSize(16)
        number_font.setBold(True)
        title_font = QFont(self.font())
        title_font.setPointSize(14)
        state_font = QFont(self.font())
        state_font.setPointSize(11)
        state_font.setBold(True)

        painter.setFont(state_font)
        state_text = state.capitalize()
        if state in ('loading', 'preparing') and self._progress is not None:
            state_text += f' {self._progress[0]}/{self._progress[1]}'
        metrics = painter.fontMetrics()
        natural_state_width = max(metrics.horizontalAdvance(state_text), metrics.boundingRect(state_text).width()) + 8
        state_right = max(0, self.width() - 16)
        state_left = buttons['up'].right() + 1
        state_width = min(natural_state_width, max(0, state_right - state_left))
        state_x = state_right - state_width
        if state_width:
            painter.save()
            painter.translate(state_x, 0)
            painter.scale(state_width / natural_state_width, 1)
            painter.setPen(color)
            painter.drawText(QRect(0, 0, natural_state_width, self.height()),
                             Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                             state_text)
            painter.restore()

        number_x = buttons['up'].right() + 1 + gap
        left_space = max(0, state_x - gap - number_x)
        painter.setFont(number_font)
        number_text = str(number)
        metrics = painter.fontMetrics()
        natural_width = max(metrics.horizontalAdvance(number_text), metrics.boundingRect(number_text).width()) + 2
        number_width = min(left_space, natural_width)
        if number_width > 0:
            # Compress only when necessary instead of replacing digits with an ellipsis.
            painter.save()
            painter.translate(number_x, 0)
            painter.scale(number_width / natural_width, 1)
            painter.setPen(color)
            painter.drawText(QRect(0, 0, natural_width, self.height()),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, number_text)
            painter.restore()

        divider_x = number_x + number_width + gap
        title_x = divider_x + gap
        title_width = max(0, state_x - gap - title_x)
        if title_width > 0:
            painter.setPen(QColor('#718096'))
            painter.drawLine(divider_x, self.height() // 2 - 12, divider_x, self.height() // 2 + 12)
            painter.setFont(title_font)
            painter.setPen(color)
            painter.drawText(QRect(title_x, 0, title_width, self.height()),
                             Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                             painter.fontMetrics().elidedText(name, Qt.TextElideMode.ElideRight, title_width))

    def set_number_input(self, digits):
        """Temporarily show entered digits without changing the playback display."""
        self._number_input = digits
        self.update()
        if digits is not None:
            self.reposition()
            self.show()
            self.raise_()
        elif self._display is None:
            self.hide()
        self._restart_hide_timer()

    def displays_channel(self, channel):
        """Whether the current banner represents this channel, regardless of player state."""
        return channel is not None and self._display is not None and self._display[:2] == (channel.number, channel.name)

    def update_hud(self, channel, state, progress=None, *, reveal=True):
        """Update banner content; optionally preserve its current visibility."""
        if channel is None:
            self.hide_timer.stop()
            self._display = None
            self._progress = None
            if self._number_input is None:
                self.hide()
            return
        display = (channel.number, channel.name, state)
        if state not in ('loading', 'preparing'):
            progress = None
        if display == self._display and progress == self._progress:
            return
        self._display = display
        self._progress = progress
        self.reposition()
        self.update()
        if reveal:
            self.show()
            self.raise_()
        self._restart_hide_timer()
