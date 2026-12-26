"""Rounded borderless window geometry and antialiased composition."""

from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap, QRegion
from PySide6.QtWidgets import QGraphicsEffect

from app.hud import BANNER_RADIUS, banner_margin


class RoundedWindowEffect(QGraphicsEffect):
    """Antialias the outer edge of a widget and its painted descendants.

    Attach with ``widget.setGraphicsEffect(RoundedWindowEffect())``. The
    radius follows the same banner inset as the top-level window region.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._mask_key = None
        self._mask = QPixmap()

    def draw(self, painter):
        offset = QPoint()
        source = self.sourcePixmap(
            Qt.CoordinateSystem.DeviceCoordinates, offset,
            QGraphicsEffect.PixmapPadMode.NoPad,
        )

        if source.isNull():
            return
        dpr = source.devicePixelRatio()
        key = (source.width(), source.height(), dpr)
        if key != self._mask_key:
            width, height = source.width() / dpr, source.height() / dpr
            radius = min(BANNER_RADIUS + banner_margin(width, height), width / 2, height / 2)
            mask = QPixmap(source.size())
            mask.setDevicePixelRatio(dpr)
            mask.fill(Qt.GlobalColor.transparent)
            mask_painter = QPainter(mask)
            mask_painter.setRenderHint(QPainter.RenderHint.Antialiasing)
            mask_painter.setPen(Qt.PenStyle.NoPen)
            mask_painter.setBrush(QColor(Qt.GlobalColor.white))
            mask_painter.drawRoundedRect(QRectF(0, 0, width, height), radius, radius)
            mask_painter.end()
            self._mask_key, self._mask = key, mask

        result = source.copy()
        result_painter = QPainter(result)
        result_painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
        result_painter.drawPixmap(QPointF(0, 0), self._mask)
        result_painter.end()
        painter.save()
        painter.setWorldTransform(painter.worldTransform().inverted()[0], True)
        painter.drawPixmap(offset, result)
        painter.restore()


def native_video_region(area, video, dpr):
    """Binary rounded area intersected with the video host, in physical pixels.

    X11 bounding shapes cannot reproduce the antialiased edge of the Qt effect.
    Build the curve at device resolution rather than scaling a logical region.
    """
    width, height = area.width(), area.height()
    offset = video.mapTo(area, QPoint(0, 0))
    radius = min(BANNER_RADIUS + banner_margin(width, height), width / 2, height / 2)
    path = QPainterPath()
    path.addRoundedRect(QRectF(-offset.x() * dpr, -offset.y() * dpr,
                               width * dpr, height * dpr), radius * dpr, radius * dpr)
    region = QRegion(path.toFillPolygon().toPolygon())
    return region.intersected(QRegion(QRect(0, 0, round(video.width() * dpr),
                                            round(video.height() * dpr))))


def rounded_window_region(width, height):
    """Use outer radius = banner radius + the banner's inset."""
    radius = BANNER_RADIUS + banner_margin(width, height)
    path = QPainterPath()
    r = min(radius, max(0, width) / 2, max(0, height) / 2)
    path.addRoundedRect(QRectF(0, 0, max(0, width), max(0, height)), r, r)
    return QRegion(path.toFillPolygon().toPolygon())
