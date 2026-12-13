"""Piecewise-linear battery curves driven by device counters."""
from bisect import bisect_right
from dataclasses import dataclass
from math import isfinite

FEATURE_BATTERY = 0x1000
UNITS = {'charge': 'mAh', 'energy': 'mWh'}
COUNTER_PER_UNIT = 3_600_000_000
MAX_DROP_UV = 25_000
MAX_CURVE_AMOUNT = 1_000_000
AA_POINTS = ((0, 1.72), (50, 1.65), (750, 1.62), (1500, 1.57),
             (2000, 1.41), (2800, 1.22), (3200, 1.02), (3500, .80))


@dataclass(frozen=True)
class BatteryCurve:
    axis: str
    points: tuple

    def __post_init__(self):
        if self.axis not in UNITS or not 2 <= len(self.points) <= 100 or self.points[0][0] != 0:
            raise ValueError('points')
        if any(not isfinite(x) or not isfinite(v) or not 0 <= x <= MAX_CURVE_AMOUNT or not 0 < v <= 4.5
               for x, v in self.points):
            raise ValueError('values')
        if any(x1 >= x2 or v1 < v2 for (x1, v1), (x2, v2) in zip(self.points, self.points[1:])):
            raise ValueError('order')

    def limit(self, minimum_v):
        for (x1, v1), (x2, v2) in zip(self.points, self.points[1:]):
            if v2 < minimum_v:
                return x1 + (x2 - x1) * (v1 - minimum_v) / (v1 - v2)
        return self.points[-1][0]

    def check_device(self, caps):
        if not caps.voltage_min_uV <= round(self.points[0][1] * 1e6) <= caps.voltage_max_uV:
            raise ValueError('voltage')
        if self.limit(caps.voltage_min_uV / 1e6) <= 0:
            raise ValueError('limit')

    def voltage(self, amount):
        right = bisect_right(self.points, (amount, float('inf')))
        if right == 0:
            return self.points[0][1]
        if right == len(self.points):
            return self.points[-1][1]
        x1, v1 = self.points[right - 1]
        x2, v2 = self.points[right]
        return v1 + (v2 - v1) * (amount - x1) / (x2 - x1)

    def setpoint(self, amount, caps):
        step = caps.voltage_step_uV
        voltage = round(self.voltage(amount) * 1e6 / step) * step
        return min(caps.voltage_max_uV, max(caps.voltage_min_uV, voltage))


class BatteryRun:
    def __init__(self, curve, baseline):
        self.curve = curve
        self.epoch = baseline.epoch
        self.cal_rev = baseline.cal_rev
        self.baseline_charge = baseline.charge_nC
        self.baseline_energy = baseline.energy_nJ
        self.charge = self.energy = self.progress = 0.0
        self.valid_us = baseline.valid_us

    def observe(self, status):
        if status.epoch != self.epoch or status.cal_rev != self.cal_rev:
            raise ValueError('counters')
        self.charge = (status.charge_nC - self.baseline_charge) / COUNTER_PER_UNIT
        self.energy = (status.energy_nJ - self.baseline_energy) / COUNTER_PER_UNIT
        amount = self.charge if self.curve.axis == 'charge' else self.energy
        self.progress = max(self.progress, amount)
