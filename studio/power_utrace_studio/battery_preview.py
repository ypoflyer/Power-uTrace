"""Qt preview of the configured discharge curve and live progress."""
from math import ceil, log10

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QStyledItemDelegate, QWidget

from .battery import UNITS


class BatteryPointDelegate(QStyledItemDelegate):
    draftChanged = Signal(int, int, str)

    def createEditor(self, parent, option, index):
        editor = super().createEditor(parent, option, index)
        row, column = index.row(), index.column()
        editor.textEdited.connect(lambda value: self.draftChanged.emit(row, column, value))
        return editor


class BatteryPreview(QWidget):
    def __init__(self):
        super().__init__()
        self.setMinimumSize(260, 210)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.curve = None
        self.minimum_v = 1.0
        self.progress = None
        self.selected_row = -1

    def paintEvent(self, event):
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor('#0d151b'))
        curve = self.curve
        if not curve:
            return
        minimum = min(curve.points[-1][1], self.minimum_v) - .02
        maximum = max(curve.points[0][1], self.minimum_v) + .05
        end = curve.points[-1][0]
        metrics = p.fontMetrics()
        y_labels = [f'{minimum + i * (maximum - minimum) / 4:.2f} V' for i in range(5)]
        left = 16 + max(metrics.horizontalAdvance(label) for label in y_labels)
        for intervals in (4, 2, 1):
            step = end / intervals
            decimals = max(0, ceil(2 - log10(step))) if step >= .001 else 0
            x_labels = ['0'] + [f'{i * step:.{decimals}f}'.rstrip('0').rstrip('.') if decimals
                                else f'{i * step:.0f}' if step >= .001 else f'{i * step:.3g}'
                                for i in range(1, intervals + 1)]
            label_width = max(metrics.horizontalAdvance(label) for label in x_labels)
            right = 10 + label_width / 2
            plot_width = self.width() - left - right
            if plot_width >= intervals * (label_width + 12):
                break
        top = 10 + metrics.height() / 2
        grid = QRectF(left, top, plot_width, self.height() - top - 2 * metrics.height() - 23)

        def at(x, v):
            return QPointF(grid.left() + grid.width() * x / end,
                           grid.bottom() - grid.height() * (v - minimum) / (maximum - minimum))

        for i, label in enumerate(y_labels):
            y = grid.bottom() - grid.height() * i / 4
            p.setPen(QColor('#263742'))
            p.drawLine(QPointF(grid.left(), y), QPointF(grid.right(), y))
            p.setPen(QColor('#a8bbc6'))
            p.drawText(QRectF(5, y - metrics.height() / 2, left - 13, metrics.height()),
                       Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, label)
        for i, label in enumerate(x_labels):
            x = grid.left() + grid.width() * i / intervals
            p.setPen(QColor('#263742'))
            p.drawLine(QPointF(x, grid.top()), QPointF(x, grid.bottom()))
            p.setPen(QColor('#a8bbc6'))
            p.drawText(QRectF(x - label_width / 2 - 2, grid.bottom() + 5, label_width + 4, metrics.height()),
                       Qt.AlignmentFlag.AlignCenter, label)
        p.drawText(QRectF(grid.left(), grid.bottom() + metrics.height() + 9, grid.width(), metrics.height()),
                   Qt.AlignmentFlag.AlignCenter, UNITS[curve.axis])
        p.setPen(QPen(QColor('#c99859'), 1, Qt.PenStyle.DashLine))
        p.drawLine(at(0, self.minimum_v), at(end, self.minimum_v))
        p.setPen(QPen(QColor('#58edc2'), 2))
        points = [at(x, v) for x, v in curve.points]
        p.drawPolyline(QPolygonF(points))
        p.setBrush(QColor('#0d151b'))
        for point in points:
            p.drawEllipse(point, 3, 3)
        if 0 <= self.selected_row < len(points):
            p.setBrush(QColor('#58edc2'))
            p.drawEllipse(points[self.selected_row], 5, 5)
        if self.progress is not None:
            progress = min(end, self.progress)
            p.setBrush(QColor('#f1bc6b'))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(at(progress, curve.voltage(progress)), 5, 5)
