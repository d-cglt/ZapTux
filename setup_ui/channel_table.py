"""Channel table drag/drop handling for the setup dialog."""

import os
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QMessageBox, QTableWidget


class ChannelTable(QTableWidget):
    """Delegate spreadsheet row drops without Qt's cell-level move behavior."""

    def __init__(self, rows, columns, owner):
        super().__init__(rows, columns, owner)
        self.owner = owner
        self._drag_rows = None
        self._drop_preview = None

    def startDrag(self, supported_actions):
        # The custom drop already moves rows; the base implementation can remove them again.
        from setup_ui.dialog import QDrag

        mime = self.model().mimeData(self.selectedIndexes())
        if mime is not None:
            self._drag_rows = self.owner._selected_rows()
            drag = QDrag(self)
            drag.setMimeData(mime)
            try:
                drag.exec(Qt.DropAction.MoveAction)
            finally:
                self._drag_rows = None
                self._set_drop_preview(None)

    def _set_drop_preview(self, preview):
        if preview != self._drop_preview:
            self._drop_preview = preview
            self.viewport().update()

    def _drop_target(self, rows, position):
        index = self.indexAt(position)
        if not rows or not index.isValid() or index.row() in rows:
            return None
        rect = self.visualRect(index)
        offset = position.y() - rect.top()
        if len(rows) == 1:
            action = "above" if offset * 3 < rect.height() else "below" if offset * 3 >= rect.height() * 2 else "swap"
        else:
            action = "above" if offset * 2 < rect.height() else "below"
        return index.row(), action

    def paintEvent(self, event):
        super().paintEvent(event)
        if self._drop_preview is None:
            return
        row, action = self._drop_preview
        rect = self.visualRect(self.model().index(row, 0))
        rect.setLeft(0)
        rect.setRight(self.viewport().width() - 1)
        painter = QPainter(self.viewport())
        color = self.palette().highlight().color()
        if action == "swap":
            fill = QColor(color)
            fill.setAlpha(70)
            painter.fillRect(rect, fill)
            painter.setPen(QPen(color, 2))
            painter.drawRect(rect.adjusted(1, 1, -1, -1))
        else:
            painter.setPen(QPen(color, 3))
            y = rect.top() + 1 if action == "above" else rect.bottom() - 1
            painter.drawLine(rect.left(), y, rect.right(), y)
        painter.end()

    @staticmethod
    def _folders(event):
        if not (event.possibleActions() & Qt.DropAction.CopyAction):
            return None
        mime = event.mimeData()
        if not mime.hasUrls() or not mime.urls():
            return None
        paths = []
        for url in mime.urls():
            if (not url.isLocalFile() or url.host().lower() not in ("", "localhost")
                    or url.hasQuery() or url.hasFragment()):
                return None
            path = url.toLocalFile()
            if not os.path.isabs(path) or not os.path.isdir(path):
                return None
            paths.append(path)
        return paths

    @staticmethod
    def _accept_copy(event):
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()

    def dragEnterEvent(self, event):
        if event.source() is self:
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
        elif self._folders(event) is not None:
            self._accept_copy(event)
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.source() is not self:
            self._set_drop_preview(None)
            self.owner._clear_preview()
            if self._folders(event) is not None:
                self._accept_copy(event)
            else:
                event.ignore()
            return
        rows = self._drag_rows if self._drag_rows is not None else self.owner._selected_rows()
        target = self._drop_target(rows, event.position().toPoint())
        self._set_drop_preview(target)
        if target is not None:
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self._set_drop_preview(None)
        self.owner._clear_preview()
        super().dragLeaveEvent(event)

    def dropEvent(self, event):
        if event.source() is not self:
            self.owner._clear_preview()
            paths = self._folders(event)
            if paths is None:
                event.ignore()
                return
            index = self.indexAt(event.position().toPoint())
            if index.isValid():
                target = index.row()
            else:
                target = 0 if event.position().y() < 0 else self.rowCount()
            channels = [{"number": number, "name": os.path.basename(os.path.normpath(path)).strip() or path,
                         "type": "directory", "source": path, "locked": False, "active": True,
                         "shuffle": self.owner.import_shuffle.isChecked(), "shuffle_seed": str(uuid4())}
                        for number, path in enumerate(paths, 1)]
            if self.owner._add_parsed_list({"channels": channels, "separators": []}, target):
                self._accept_copy(event)
            else:
                event.ignore()
                QMessageBox.warning(
                    self.owner, "Cannot add folders",
                    "The folders cannot be added at this position without exceeding the channel row limit.",
                )
            return
        rows = self._drag_rows if self._drag_rows is not None else self.owner._selected_rows()
        target = self._drop_target(rows, event.position().toPoint())
        self._set_drop_preview(None)
        if target is not None and self.owner.spreadsheet_drop(rows, *target) is not False:
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
        else:
            event.ignore()


