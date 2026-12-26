"""Small reusable widgets shared by the project pages and the workbench."""

from PyQt6.QtCore import QEvent, Qt
from PyQt6.QtGui import QPalette, QPixmap
from PyQt6.QtWidgets import (QAbstractItemView, QComboBox, QHeaderView, QLabel, QSizePolicy,
                             QStyledItemDelegate, QTableWidget)


class ImageLabel(QLabel):
    """Shows a picture scaled to the space available, or a message.

    ``fill_width`` makes the label as tall as the picture needs at the current
    width, for use in a scrolling column. Otherwise the picture is fitted
    inside whatever area the layout gives the label.
    """

    def __init__(self, text="", fill_width=False, parent=None):
        super().__init__(text, parent)
        self._picture = QPixmap()
        self._fill_width = fill_width
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setWordWrap(True)
        # Ignored: the scaled picture must not dictate the size it is scaled to.
        self.setSizePolicy(QSizePolicy.Policy.Ignored,
                           QSizePolicy.Policy.Fixed if fill_width else QSizePolicy.Policy.Ignored)

    def set_picture(self, pixmap: QPixmap):
        self._picture = pixmap
        self.setText("")
        self._rescale()

    def set_message(self, text: str):
        self._picture = QPixmap()
        self.setPixmap(QPixmap())
        self.setText(text)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._rescale()

    def _rescale(self):
        if self._picture.isNull():
            return
        area = self.contentsRect()
        ratio = self.devicePixelRatioF()
        width = min(area.width(), self._picture.width())
        if width < 10:
            return
        if self._fill_width:
            height = max(1, round(width * self._picture.height() / self._picture.width()))
            self.setFixedHeight(height + self.height() - area.height())
        else:
            height = min(area.height(), self._picture.height())
        if height < 10:
            return
        scaled = self._picture.scaled(round(width * ratio), round(height * ratio),
                                      Qt.AspectRatioMode.KeepAspectRatio,
                                      Qt.TransformationMode.SmoothTransformation)
        scaled.setDevicePixelRatio(ratio)
        self.setPixmap(scaled)


class SheetTable(QTableWidget):
    """A table whose columns fit their contents and share out any spare width."""

    def __init__(self, headers):
        super().__init__(0, len(headers))
        self.setHorizontalHeaderLabels(headers)
        self.setAlternatingRowColors(True)
        self.verticalHeader().setDefaultSectionSize(30)
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setMinimumSectionSize(60)
        self.setHorizontalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)

    def fit_columns(self):
        self.resizeColumnsToContents()
        count = self.columnCount()
        widths = [min(self.columnWidth(i) + 12, 340) for i in range(count)]
        spare = self.viewport().width() - sum(widths)
        extra = max(0, spare // count) if count else 0
        for i, width in enumerate(widths):
            self.setColumnWidth(i, width + extra)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.fit_columns()


class ChoiceDelegate(QStyledItemDelegate):
    """Edits a cell with a dropdown instead of free text.

    ``choices`` returns the options when editing starts, as strings or
    ``(value, description)`` pairs, so they can depend on the open study. The
    cell itself still holds plain text. A value that is not an option stays
    selectable, so opening an editor can never change it.
    """

    def __init__(self, choices, parent, editable=False):
        super().__init__(parent)
        self._choices = choices
        self._editable = editable

    def createEditor(self, parent, option, index):
        combo = QComboBox(parent)
        combo.setEditable(self._editable)
        current = str(index.data() or "")
        values = []
        for choice in self._choices():
            value, note = choice if isinstance(choice, tuple) else (choice, "")
            values.append(value)
            combo.addItem(value or "(none)", value)
            if note:
                combo.setItemData(combo.count() - 1, note, Qt.ItemDataRole.ToolTipRole)
        if current not in values:
            combo.insertItem(0, current or "(none)", current)
        combo.activated.connect(lambda *_: self._commit(combo))
        return combo

    def _commit(self, combo):
        self.commitData.emit(combo)
        self.closeEditor.emit(combo)

    def setEditorData(self, editor, index):
        editor.setCurrentIndex(max(0, editor.findData(str(index.data() or ""))))

    def setModelData(self, editor, model, index):
        position = editor.findText(editor.currentText())
        value = editor.itemData(position) if position >= 0 else editor.currentText().strip()
        model.setData(index, value)

    def eventFilter(self, editor, event):
        # The list opening takes focus from the editor; that must not close it.
        if event.type() == QEvent.Type.FocusOut and isinstance(editor, QComboBox) \
                and editor.view().isVisible():
            return False
        return super().eventFilter(editor, event)

    def paint(self, painter, option, index):
        super().paint(painter, option, index)
        painter.save()
        painter.setPen(option.palette.color(QPalette.ColorRole.PlaceholderText))
        painter.drawText(option.rect.adjusted(0, 0, -6, 0),
                         Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, "▾")
        painter.restore()

    def sizeHint(self, option, index):
        size = super().sizeHint(option, index)
        size.setWidth(size.width() + 18)
        return size
