"""Resizable viewing area with a bounded surface for video and overlays."""

from typing import ClassVar

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QLayout, QStackedLayout, QWidget


class VideoArea(QWidget):
    """Center a video surface within black bars without constraining the window.

    ``surface`` is the parent for overlays such as Hud. Add video and status
    widgets to ``stack``; it uses StackAll and has no margins. ``auto`` fills
    the available rectangle; the fixed modes fit the largest centered rectangle.
    Integer dimensions are rounded down, so a bar can be one pixel uneven.
    """

    _RATIOS: ClassVar[dict[str, tuple[int, int]]] = {'16:9': (16, 9), '4:3': (4, 3)}

    def __init__(self, parent=None, *, aspect='auto'):
        super().__init__(parent)
        self.surface = QWidget(self)
        self.stack = QStackedLayout(self.surface)
        self.stack.setContentsMargins(0, 0, 0, 0)
        self.stack.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self.stack.setStackingMode(QStackedLayout.StackingMode.StackAll)
        self._aspect = 'auto'
        self.set_aspect(aspect)

    @property
    def aspect(self):
        return self._aspect

    def set_aspect(self, aspect):
        """Set the viewing mode to ``auto``, ``16:9``, or ``4:3``."""
        if aspect not in ('auto', *self._RATIOS):
            raise ValueError(f'Unsupported video aspect: {aspect!r}')
        self._aspect = aspect
        self._update_surface_geometry()

    def _update_surface_geometry(self):
        width, height = self.width(), self.height()
        if self._aspect != 'auto':
            numerator, denominator = self._RATIOS[self._aspect]
            if width * denominator > height * numerator:
                width = height * numerator // denominator
            else:
                height = width * denominator // numerator
        self.surface.setGeometry((self.width() - width) // 2,
                                 (self.height() - height) // 2, width, height)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._update_surface_geometry()

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(event.rect(), Qt.GlobalColor.black)
