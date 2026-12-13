"""Display-only moving mean. Never modifies samples used for metrology."""
from collections import deque
import math

from .models import I_CLIPPED, SETTLING, GAP, ADC_ERROR, OUTPUT_ON


class CurrentDisplayFilter:
    def __init__(self):
        self.clear()

    def clear(self):
        self.points = deque()
        self.total = 0.0
        self.context = None
        self.last_time = None
        self.value = None
        self.range_id = None

    def push(self, sample):
        if sample.source != 2:
            return self.value
        if (sample.current_nA is None or not math.isfinite(sample.current_nA)
                or sample.quality & (I_CLIPPED | SETTLING | GAP | ADC_ERROR)):
            self.context = None  # Hold the readout; restart on recovery.
            return self.value
        context = (sample.range, sample.config_rev, sample.cal_rev, bool(sample.quality & OUTPUT_ON))
        if context == self.context and sample.t_us == self.last_time:
            return self.value  # UI refreshes must not count a sample twice.
        if (context != self.context or sample.break_before or
                (self.last_time is not None and sample.t_us < self.last_time)):
            self.points.clear()
            self.total = 0.0
            self.last_time = None
        self.context = context
        self.last_time = sample.t_us
        while self.points and sample.t_us-self.points[0][0] >= 700_000:
            self.total -= self.points.popleft()[1]
        self.points.append((sample.t_us, sample.current_nA))
        self.total += sample.current_nA
        self.value = self.total / len(self.points)
        self.range_id = sample.range
        return self.value
