"""Native Qt waveform with bounded history, spike-preserving reduction and gaps."""
from .i18n import current_language, tr
from bisect import bisect_left, bisect_right
from collections import deque
import math
import time

from PySide6.QtCore import Qt, QRectF, QPointF, QTimer
from PySide6.QtGui import QColor, QPainter, QPen, QPainterPath, QPixmap
from PySide6.QtWidgets import QWidget

from .models import quantity, current_reading


def sample_value(sample, kind):
    return sample.current_nA if kind == 'current' else sample.voltage_uV if kind == 'voltage' else sample.power_nW


class TraceChunk:
    """Small immutable time block with lazily built extrema trees.

    A node wholly inside one screen column emits just its extremes. Nodes
    containing gaps/invalid samples descend so discontinuities are never lost.
    """
    SIZE = 256

    def __init__(self, samples):
        self.samples = samples
        self.trees = {}

    def tree(self, kind):
        if kind not in self.trees:
            size = 1 << (len(self.samples)-1).bit_length()
            values = [sample_value(s, kind) for s in self.samples]
            low, high, clean = [-1]*(2*size), [-1]*(2*size), bytearray(2*size)
            for i, (sample, value) in enumerate(zip(self.samples, values)):
                if value is not None and math.isfinite(value):
                    low[size+i] = high[size+i] = i
                    clean[size+i] = not sample.break_before
            for node in range(size-1, 0, -1):
                left, right = node*2, node*2+1
                a, b = low[left], low[right]
                low[node] = b if a < 0 else a if b < 0 or values[a] <= values[b] else b
                a, b = high[left], high[right]
                high[node] = b if a < 0 else a if b < 0 or values[a] >= values[b] else b
                clean[node] = clean[left] and clean[right]
            self.trees[kind] = size, values, low, high, clean
        return self.trees[kind]

    def visible(self, kind, start, end, span, width, origin=None):
        size, values, low, high, clean = self.tree(kind)
        samples = self.samples
        origin = start if origin is None else origin
        result = []

        def visit(node, left, right):
            if left >= len(samples):
                return
            last = min(right, len(samples))-1
            first_t, last_t = samples[left].t_us, samples[last].t_us
            if last_t < start or first_t > end:
                return
            if (clean[node] and first_t >= start and last_t <= end and
                    int((first_t-origin)/span*width) == int((last_t-origin)/span*width)):
                a, b = sorted((low[node], high[node]))
                result.append((samples[a].t_us, values[a], False))
                if b != a:
                    result.append((samples[b].t_us, values[b], False))
            elif right-left == 1:
                result.append((first_t, values[left], samples[left].break_before))
            else:
                middle = (left+right)//2
                visit(node*2, left, middle)
                visit(node*2+1, middle, right)
        visit(1, 0, size)
        return result


class Waveform(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        # Trim these lists once per incoming batch. Unlike deques, they allow
        # binary lookup of the visible time window and exact cursor samples.
        self.history = {1: [], 2: []}
        self._ordered = {1: True, 2: True}
        self._revision = self._frozen_revision = 0
        self._series_key = self._frame_key = None
        self._frame = None
        self._chunks = {1: deque(), 2: deque()}
        self._pending = {1: [], 2: []}
        self._pending_chunks = {}
        self._frame_at = 0.0
        self._frame_shape = None
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.setInterval(100)
        self._refresh_timer.timeout.connect(self.update)
        self.kind, self.seconds = "current", 10
        self.visible_sources = {1, 2}
        self.end_offset_s = 0.0
        self.y_limits = None
        self.paused = False
        self.frozen = None
        self.hover = None
        self.drag_mode = None
        self.drag_origin = None
        self.drag_snapshot = None
        self.setMouseTracking(True)
        self.setMinimumSize(430, 230)
        self.setToolTip(tr('滚轮缩放时间；Shift+滚轮缩放电流/电压/功率轴；左键拖动平移时间，右键拖动平移纵轴；双击复位。'))

    def clear(self):
        for values in self.history.values():
            values.clear()
        self.frozen = None
        self._ordered = {1: True, 2: True}
        self._revision += 1
        self._frozen_revision += 1
        self._series_key = self._frame_key = None
        self._frame = None
        self._chunks = {1: deque(), 2: deque()}
        self._pending = {1: [], 2: []}
        self._pending_chunks.clear()
        self._refresh_timer.stop()
        self._frozen_chunks = None
        self._series = self._render_series = None
        self.end_offset_s = 0.0
        self.y_limits = None
        self.update()

    def append(self, samples):
        for s in samples:
            items = self.history[s.source]
            if items and s.t_us < items[-1].t_us:
                self._ordered[s.source] = False
            items.append(s)
            pending = self._pending[s.source]
            pending.append(s)
            self._pending_chunks.pop(s.source, None)
            if len(pending) == TraceChunk.SIZE:
                self._chunks[s.source].append(TraceChunk(pending))
                self._pending[s.source] = []
        for src, limit in ((1, 90000), (2, 10000)):
            if len(self.history[src]) > limit:
                del self.history[src][:-limit]
            if self.history[src] and self._ordered[src]:
                oldest = self.history[src][0].t_us
                while self._chunks[src] and self._chunks[src][0].samples[-1].t_us < oldest:
                    self._chunks[src].popleft()
            elif not self._ordered[src]:
                # A reset/reordered timestamp uses the conservative raw path.
                self._chunks[src].clear()
        if samples:
            self._revision += 1
        if not self.paused:
            if not self._refresh_timer.isActive():
                self._refresh_timer.start(100)

    def set_paused(self, paused):
        self.paused = paused
        self.frozen = {k: list(v) for k, v in self.history.items()} if paused else None
        self._frozen_ordered = self._ordered.copy()
        self._frozen_chunks = {src: [*chunks, TraceChunk(list(self._pending[src]))]
            if self._pending[src] else list(chunks) for src, chunks in self._chunks.items()} if paused else None
        self._frozen_revision += 1
        self.update()

    def series(self):
        history = self.frozen if self.paused and self.frozen is not None else self.history
        key = self.view_key()
        if key == self._series_key:
            return self._series
        live_end = max((items[-1].t_us for items in history.values() if items), default=0)
        end = live_end-self.end_offset_s*1e6
        start = end-self.seconds*1e6
        values = {}
        ordered = self._frozen_ordered if self.paused and self.frozen is not None else self._ordered
        for src in self.visible_sources:
            data = []
            items = history[src]
            if ordered[src]:
                left = bisect_left(items, start, key=lambda s: s.t_us)
                right = bisect_right(items, end, key=lambda s: s.t_us)
                items = items[left:right]
            for s in items:
                if s.t_us < start or s.t_us > end:
                    continue
                value = sample_value(s, self.kind)
                data.append((s.t_us, value, s.break_before))
            values[src] = data
        self._series_key = key
        self._series = values, start, end
        return self._series

    def view_key(self):
        frozen = self.paused and self.frozen is not None
        return (frozen, self._frozen_revision if frozen else self._revision,
                self.kind, self.seconds, self.end_offset_s, frozenset(self.visible_sources))

    def plot_series(self, width):
        frozen = self.paused and self.frozen is not None
        ordered = self._frozen_ordered if frozen else self._ordered
        if not all(ordered[src] for src in self.visible_sources):
            return self.series()
        history = self.frozen if frozen else self.history
        end = self.latest_time()-self.end_offset_s*1e6
        span = self.seconds*1e6
        start = end-span
        values = {}
        for src in self.visible_sources:
            if frozen:
                chunks = self._frozen_chunks[src]
            else:
                if src not in self._pending_chunks and self._pending[src]:
                    self._pending_chunks[src] = TraceChunk(list(self._pending[src]))
                chunks = list(self._chunks[src])
                if src in self._pending_chunks:
                    chunks.append(self._pending_chunks[src])
            left = max(start, history[src][0].t_us) if history[src] else start
            values[src] = [point for chunk in chunks
                if chunk.samples[-1].t_us >= left and chunk.samples[0].t_us <= end
                for point in chunk.visible(self.kind, left, end, span, width, origin=start)]
        return values, start, end

    @staticmethod
    def plot_area(widget):
        return QRectF(76, 22, max(1, widget.width()-96), max(1, widget.height()-63))

    def latest_time(self):
        history = self.frozen if self.paused and self.frozen is not None else self.history
        return max((items[-1].t_us for items in history.values() if items), default=0)

    def zoom_time(self, factor, anchor_fraction=0.5):
        """Zoom horizontally around a point in the plot; factor < 1 zooms in."""
        old_span = float(self.seconds)
        new_span = max(0.25, min(60.0, old_span*factor))
        live_end = self.latest_time()
        old_end = live_end-self.end_offset_s*1e6
        anchor = old_end-old_span*1e6*(1.0-anchor_fraction)
        new_end = anchor+new_span*1e6*(1.0-anchor_fraction)
        self.seconds = new_span
        self.end_offset_s = max(0.0, (live_end-new_end)/1e6)
        self.update()

    def pan_time(self, fraction):
        """Pan by a fraction of the visible width; positive moves into history."""
        self.end_offset_s = max(0.0, self.end_offset_s+float(fraction)*self.seconds)
        self.update()

    def go_live(self):
        self.end_offset_s = 0.0
        self.update()

    def auto_y(self):
        self.y_limits = None
        self.update()

    def reset_view(self):
        self.seconds = 10
        self.end_offset_s = 0.0
        self.y_limits = None
        self.update()

    def autoscale_limits(self, values):
        numbers = [v for data in values.values() for t, v, gap in data if v is not None and math.isfinite(v)]
        if not numbers:
            return 0.0, 1.0
        low, high = min(numbers), max(numbers)
        if low == high:
            margin = max(abs(high)*0.12, 100.0 if self.kind == 'current' else 1.0)
            low, high = low-margin, high+margin
        margin = (high-low)*0.12
        low, high = low-margin, high+margin
        if low >= 0:
            low = 0.0
        return low, high

    def zoom_y(self, factor, anchor_fraction=0.5):
        values, _, _ = self.plot_series(max(1, int(self.plot_area(self).width())))
        low, high = self.y_limits or self.autoscale_limits(values)
        anchor = high-(high-low)*anchor_fraction
        self.y_limits = (anchor-(anchor-low)*factor, anchor+(high-anchor)*factor)
        if self.y_limits[0] >= self.y_limits[1]:
            self.y_limits = low, high
        self.update()

    @staticmethod
    def reduce_points(data, start, span, width):
        """Keep both extremes in each pixel column; never cross invalid points."""
        low = high = None
        column = None
        for t, value, gap in data:
            col = int((t-start)/span*width)
            valid = value is not None and math.isfinite(value)
            if gap or not valid or col != column:
                if low is not None:
                    yield from sorted({low, high})
                    low = high = None
                if gap or not valid:
                    yield t, None
            if valid:
                point = t, value
                if low is None:
                    low = high = point
                else:
                    if value < low[1]:
                        low = point
                    if value > high[1]:
                        high = point
                column = col
        if low is not None:
            yield from sorted({low, high})

    def paintEvent(self, event):
        area = self.plot_area(self)
        span = self.seconds*1e6
        ratio = self.devicePixelRatioF()
        key = (self.view_key(), self.width(), self.height(), ratio, self.y_limits, current_language())
        shape = (key[0][0], key[0][2:], key[1:])
        now = time.monotonic()
        rebuild = key != self._frame_key
        # Stream redraws are capped at 10 Hz; input/zoom/resize are immediate.
        # Data still enters history at full rate and disk recording is separate.
        if rebuild and self._frame is not None and shape == self._frame_shape and now-self._frame_at < .1:
            if not self._refresh_timer.isActive():
                self._refresh_timer.start(max(1, math.ceil((.1-now+self._frame_at)*1000)))
            rebuild = False
        if rebuild:
            values, start, end = self.plot_series(max(1, int(area.width())))
            self._render_series = values, start, end
            reduced = {src: [(t, v, False) for t, v in self.reduce_points(data, start, span, max(1, int(area.width())))]
                       for src, data in values.items()}
            self._has_numbers = any(v is not None for data in reduced.values() for _, v, _ in data)
            self._limits = self.y_limits or self.autoscale_limits(reduced)
            self._frame = QPixmap(round(self.width()*ratio), round(self.height()*ratio))
            self._frame.setDevicePixelRatio(ratio)
            self._frame.fill(Qt.GlobalColor.transparent)
            frame_painter = QPainter(self._frame)
            self._draw_plot(frame_painter, area, reduced, start, span, *self._limits)
            frame_painter.end()
            self._frame_key = key
            self._frame_shape = shape
            self._frame_at = now
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._frame)
        low, high = self._limits
        values, start, end = self._render_series
        if self.hover and area.contains(self.hover) and self._has_numbers:
            target = start+(self.hover.x()-area.left())/area.width()*span
            value_at_cursor = high-(self.hover.y()-area.top())/area.height()*(high-low)
            painter.setPen(QPen(QColor("#708997"), 1, Qt.PenStyle.DashLine))
            painter.drawLine(QPointF(self.hover.x(), area.top()), QPointF(self.hover.x(), area.bottom()))
            painter.drawLine(QPointF(area.left(), self.hover.y()), QPointF(area.right(), self.hover.y()))
            labels = []
            for src, data in sorted(values.items()):
                sample = self.cursor_measurement(src, target, (start, end))
                if sample is not None:
                    v = sample_value(sample, self.kind)
                    n, u = (current_reading(v, sample.range, src) if self.kind == 'current'
                            else quantity(v, self.kind))
                    labels.append(f"{tr('快速') if src == 1 else tr('精密')}  {n} {u}")
            age = (self.latest_time()-target)/1e6
            label = tr('{0} 秒   ·   ', f'{-age:.2f}') + "   ·   ".join(labels)
            box = QRectF(area.left()+10, area.top()+8, min(area.width()-20, 600), 28)
            painter.fillRect(box, QColor("#192A35"))
            painter.setPen(QColor("#E7EDF2"))
            painter.drawText(box.adjusted(8, 0, -4, 0), Qt.AlignmentFlag.AlignVCenter, label)

    def cursor_sample(self, source, target, bounds=None):
        sample = self.cursor_measurement(source, target, bounds)
        return (sample.t_us, sample_value(sample, self.kind)) if sample is not None else None

    def cursor_measurement(self, source, target, bounds=None):
        # Search original samples, never the reduced screen representation.
        frozen = self.paused and self.frozen is not None
        history = self.frozen if frozen else self.history
        data = history[source]
        end = self.latest_time()-self.end_offset_s*1e6
        start = end-self.seconds*1e6
        if bounds is not None:
            start, end = bounds
        ordered = self._frozen_ordered if frozen else self._ordered
        candidates = []
        if ordered[source]:
            index = bisect_left(data, target, key=lambda s: s.t_us)
            for i, step in ((index-1, -1), (index, 1)):
                while 0 <= i < len(data) and start <= data[i].t_us <= end:
                    value = sample_value(data[i], self.kind)
                    if value is not None and math.isfinite(value):
                        candidates.append(data[i])
                        break
                    i += step
        else:
            candidates = [s for s in data if start <= s.t_us <= end
                and sample_value(s, self.kind) is not None and math.isfinite(sample_value(s, self.kind))]
        return min(candidates, key=lambda s: (abs(s.t_us-target), s.t_us, sample_value(s, self.kind))) if candidates else None

    def _draw_plot(self, painter, area, values, start, span, low, high):
        if not self._has_numbers:
            painter.setPen(QColor("#8A9BA8"))
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter,
                             tr('请选择采样曲线') if not self.visible_sources else tr('等待测量数据'))
            return
        # Dense traces already map to screen columns. Antialiasing long, sharp
        # paths costs substantial CPU and adds blur without sample information.
        painter.setPen(QPen(QColor("#22303A"), 1))
        for i in range(6):
            x = area.left()+area.width()*i/5
            painter.drawLine(QPointF(x, area.top()), QPointF(x, area.bottom()))
            painter.setPen(QColor("#7D8D9B"))
            offset = self.end_offset_s+(5-i)*self.seconds/5
            painter.drawText(QRectF(x-32, area.bottom()+9, 64, 20), Qt.AlignmentFlag.AlignCenter, f"{-offset:g} s")
            painter.setPen(QPen(QColor("#22303A"), 1))
        for i in range(5):
            y = area.top()+area.height()*i/4
            painter.drawLine(QPointF(area.left(), y), QPointF(area.right(), y))
            value = high-(high-low)*i/4
            if self.kind == 'current':
                scale, unit = (1e6, 'mA') if max(abs(low), abs(high)) >= 1e6 else (1000, 'µA')
                interval = (high-low)/4/scale
                decimals = max(0, min(3, math.ceil(-math.log10(interval)))) if interval > 0 else 1
                number = f"{value/scale:.{decimals}f}"
                if float(number) == 0:
                    number = number.lstrip('-')
            else:
                number, unit = quantity(value, self.kind)
            painter.setPen(QColor("#7D8D9B"))
            painter.drawText(QRectF(0, y-10, 67, 20), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{number} {unit}")
            painter.setPen(QPen(QColor("#22303A"), 1))
        painter.save()
        painter.setClipRect(area.adjusted(-1, -1, 1, 1))
        for src, data in sorted(values.items()):
            path, active = QPainterPath(), False
            for t, value, _ in data:
                if value is None:
                    active = False
                    continue
                point = QPointF(area.left()+(t-start)/span*area.width(), area.bottom()-(value-low)/(high-low)*area.height())
                if active:
                    path.lineTo(point)
                else:
                    path.moveTo(point)
                    active = True
            pen = QPen(QColor("#58EDC2" if src == 1 else "#74AEEF"), 1)
            pen.setCosmetic(True)
            pen.setWidthF(self.devicePixelRatioF())
            painter.setPen(pen)
            painter.drawPath(path)
        painter.restore()
        if not self._has_numbers:
            painter.setPen(QColor("#7D8D9B"))
            painter.drawText(area, Qt.AlignmentFlag.AlignCenter, tr('等待有效采样 · 无效区间保留为空白'))

    def mouseMoveEvent(self, event):
        self.hover = event.position()
        if self.drag_mode and self.drag_origin and self.drag_snapshot:
            area = self.plot_area(self)
            dx = self.hover.x()-self.drag_origin.x()
            dy = self.hover.y()-self.drag_origin.y()
            seconds, offset, limits = self.drag_snapshot
            if self.drag_mode == "time":
                self.end_offset_s = max(0.0, offset+dx/max(1.0, area.width())*seconds)
            else:
                low, high = limits
                shift = dy/max(1.0, area.height())*(high-low)
                self.y_limits = (low+shift, high+shift)
        self.update()

    def mousePressEvent(self, event):
        area = self.plot_area(self)
        if not area.contains(event.position()):
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self.drag_mode = "time"
        elif event.button() == Qt.MouseButton.RightButton:
            self.drag_mode = "y"
            values, _, _ = self.plot_series(max(1, int(area.width())))
            limits = self.y_limits or self.autoscale_limits(values)
            self.y_limits = limits
        else:
            return
        self.drag_origin = event.position()
        self.drag_snapshot = (self.seconds, self.end_offset_s, self.y_limits or
                              self.autoscale_limits(self.plot_series(max(1, int(area.width())))[0]))
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseReleaseEvent(self, event):
        if event.button() in (Qt.MouseButton.LeftButton, Qt.MouseButton.RightButton):
            self.drag_mode = self.drag_origin = self.drag_snapshot = None
            self.unsetCursor()

    def mouseDoubleClickEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.reset_view()

    def leaveEvent(self, event):
        self.hover = None
        self.update()

    def wheelEvent(self, event):
        factor = 0.8 if event.angleDelta().y() > 0 else 1.25
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            area = self.plot_area(self)
            fraction = max(0.0, min(1.0, (event.position().y()-area.top())/area.height()))
            self.zoom_y(factor, fraction)
        else:
            area = self.plot_area(self)
            fraction = max(0.0, min(1.0, (event.position().x()-area.left())/area.width()))
            self.zoom_time(factor, fraction)
        event.accept()
