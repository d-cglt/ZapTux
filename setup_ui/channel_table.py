"""Channel table drag/drop handling for the setup dialog."""

import os
from uuid import uuid4

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QTableWidget


class ChannelTable(QTableWidget):
    """Move selected unlocked rows without using Qt's cell-level drop behavior."""

    def __init__(self, rows, columns, owner):
        super().__init__(rows, columns, owner)
        self.owner = owner
        self._drag_rows = None
        self._preview_target = None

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
                self.owner._clear_preview()
                self._drag_rows = None
                self._preview_target = None

    def _drop_target(self, event):
        from setup_ui.dialog import Separator

        index = self.indexAt(event.position().toPoint())
        header = self.verticalHeader()
        rows = self._drag_rows if self._drag_rows is not None else self.owner._selected_rows()
        moving = {row for row in rows if 0 <= row < len(self.owner._rows)
                  and (isinstance(self.owner._rows[row], Separator) or not self.owner._rows[row]["locked"])}
        if index.isValid():
            if index.row() in moving and self._preview_target is not None:
                return self._preview_target
            target = header.visualIndex(index.row())
            if event.position().y() > self.visualRect(index).center().y():
                target += 1
        else:
            target = 0 if event.position().y() < 0 else self.rowCount()
        for visual in range(target, self.rowCount()):
            logical = header.logicalIndex(visual)
            if logical not in moving:
                return logical
        return self.rowCount()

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
            super().dragEnterEvent(event)
        elif self._folders(event) is not None:
            self._accept_copy(event)
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.source() is not self:
            self.owner._clear_preview()
            if self._folders(event) is not None:
                self._accept_copy(event)
            else:
                event.ignore()
            return
        rows = self._drag_rows if self._drag_rows is not None else self.owner._selected_rows()
        target = self._drop_target(event)
        self.owner._preview_reorder(rows, target)
        self._preview_target = target
        super().dragMoveEvent(event)
        # Qt's cell-level drop rules can reject the selected rows now under the
        # pointer after the header moves; our row-level plan is authoritative.
        if self.owner._preview_active:
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragLeaveEvent(self, event):
        self.owner._clear_preview()
        self._preview_target = None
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
                target = index.row() + (event.position().y() > self.visualRect(index).center().y())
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
                    "Locked numbers or separator boundaries prevent insertion at this position. "
                    "Try another drop position or adjust the locks or separators.",
                )
            return
        target = self._drop_target(event)
        self.owner._clear_preview()
        self._preview_target = None
        rows = self._drag_rows if self._drag_rows is not None else self.owner._selected_rows()
        if self.owner.reorder_channels(rows, target):
            event.acceptProposedAction()
        else:
            event.ignore()


