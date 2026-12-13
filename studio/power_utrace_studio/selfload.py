"""Guided voltage-dependent current correction, using calibrated ADS raw data."""
from .i18n import tr
from dataclasses import dataclass
import math
import statistics
import time

from .calibration import validate_blob, build_selfload_candidate
from .models import (FULL_SCALES, I_VALID, V_VALID, SETTLING, I_CLIPPED,
                     V_CLIPPED, GAP, ADC_ERROR, V_STALE, CAL_INVALID)


@dataclass(frozen=True)
class SelfloadPoint:
    voltage_uV: float
    reference_nA: float
    current_nA: float
    stderr_nA: float
    std_nA: float
    voltage_std_uV: float
    raw_i: float
    raw_v: float
    count: int
    voltage_count: int
    range: int
    config_rev: int
    cal_rev: int
    duration: float

    def validate(self, cal):
        values = (self.voltage_uV, self.reference_nA, self.current_nA, self.stderr_nA,
                  self.std_nA, self.voltage_std_uV, self.raw_i, self.raw_v, self.duration)
        if not all(math.isfinite(v) for v in values):
            raise ValueError(tr('测量数据必须为有限数值'))
        if (not all(isinstance(v, int) for v in (self.count, self.voltage_count, self.range,
                                                self.config_rev, self.cal_rev)) or
                self.range not in range(4) or self.cal_rev != cal.revision):
            raise ValueError(tr('测量点量程或校准版本不匹配，请重新测量'))
        if (not 30 <= self.count <= 20000 or not 10 <= self.voltage_count <= 20000 or self.duration < 8 or
                min(self.stderr_nA, self.std_nA, self.voltage_std_uV) < 0 or
                not 0 < self.reference_nA <= FULL_SCALES[self.range] or
                not 0 < self.voltage_uV <= 6e6 or abs(self.current_nA) > FULL_SCALES[self.range] or
                not -32760 < self.raw_i < 32760 or not 0 <= self.raw_v < 32760):
            raise ValueError(tr('测量点超出范围或有效采样不足，请重新采集'))
        ir, vr = cal.entries[4+self.range], cal.entries[9]
        if not cal.flags & 1 or not ir.valid or not vr.valid:
            raise ValueError(tr('请先完成所选档位的精密电流和电压校准'))
        voltage = (self.raw_v-vr.zero)*vr.gain
        current = (self.raw_i-ir.zero)*ir.gain-voltage*cal.selfload_nS/1e9-cal.offset_nA
        if abs(voltage-self.voltage_uV) > 1 or abs(current-self.current_nA) > 1:
            raise ValueError(tr('测量值与原始数据或校准表不一致，请重新采集'))
        limit = max(100.0, self.reference_nA*.002)
        if self.stderr_nA > limit:
            raise ValueError(tr('均值波动过大，请稳定负载后重新采集该点'))
        if self.voltage_std_uV > max(5000, self.voltage_uV*.002):
            raise ValueError(tr('输出电压波动过大，请稳定输出后重新采集'))


class SelfloadCapture:
    """Ten seconds of unique, valid ADS current and voltage samples.

    Raw data are converted with the frozen active calibration, independently
    of GUI rounding/filtering. Current and voltage use their own timestamps.
    """
    def __init__(self, status, reference_nA, range_id, base, info, caps):
        self.cal = validate_blob(base, info, caps)
        if (range_id not in range(4) or status.owner != 1 or status.output != 2 or
                status.fault_flags or not status.range_mode or status.range != range_id):
            raise ValueError(tr('请启用电脑控制，固定所选量程，并开启稳定输出'))
        if not math.isfinite(reference_nA) or not 0 < reference_nA <= FULL_SCALES[range_id]:
            raise ValueError(tr('请填写当前标准表实测电流，数值需在所选档位内且大于零'))
        if (status.cal_rev != self.cal.revision or not self.cal.revision or not self.cal.flags & 1 or
                not self.cal.entries[4+range_id].valid or not self.cal.entries[9].valid):
            raise ValueError(tr('请先完成所选档位的精密电流和电压校准'))
        self.context = (status.config_rev, status.cal_rev, status.range, status.output, status.owner)
        self.reference, self.range = reference_nA, range_id
        self.start_us = status.t_us
        self.deadline = time.monotonic()+10
        self.values, self.voltages = [], []
        self.last_i = self.last_v = status.t_us
        self.first_i = None

    def check_status(self, status):
        if (status.fault_flags or not status.range_mode or self.context !=
                (status.config_rev, status.cal_rev, status.range, status.output, status.owner)):
            raise ValueError(tr('采集期间输出、控制权、量程或校准改变，本点已作废'))

    def feed(self, samples):
        blocked = SETTLING | I_CLIPPED | V_CLIPPED | GAP | ADC_ERROR | V_STALE | CAL_INVALID
        for s in samples:
            if (s.source != 2 or (s.config_rev, s.cal_rev, s.range) != self.context[:3] or
                    s.quality & blocked or s.quality & (I_VALID | V_VALID) != (I_VALID | V_VALID)):
                continue
            if not (-32760 < s.raw_i < 32760 and 0 <= s.raw_v < 32760):
                continue
            if abs(s.t_us-s.v_t_us) > 100000 or s.break_before:
                continue
            if s.t_us > self.last_i and s.v_t_us > self.start_us:
                if len(self.values) < 20000:
                    self.values.append(s.raw_i)
                    self.first_i = s.t_us if self.first_i is None else self.first_i
                    self.last_i = s.t_us
            if s.v_t_us > self.last_v and s.t_us > self.start_us:
                if len(self.voltages) < 20000:
                    self.voltages.append(s.raw_v)
                    self.last_v = s.v_t_us

    def finish(self):
        if len(self.values) < 30 or len(self.voltages) < 10 or self.first_i is None:
            raise ValueError(tr('有效精密采样不足，请检查数据流后重新采集'))
        ir, vr = self.cal.entries[4+self.range], self.cal.entries[9]
        raw_i, raw_v = statistics.mean(self.values), statistics.mean(self.voltages)
        voltage = (raw_v-vr.zero)*vr.gain
        sigma_i = statistics.pstdev(self.values)*ir.gain
        sigma_v = statistics.pstdev(self.voltages)*vr.gain
        stderr = math.hypot(sigma_i/math.sqrt(len(self.values)),
                            sigma_v/math.sqrt(len(self.voltages))*self.cal.selfload_nS/1e9)
        current = (raw_i-ir.zero)*ir.gain-voltage*self.cal.selfload_nS/1e9-self.cal.offset_nA
        point = SelfloadPoint(voltage, self.reference, current, stderr, sigma_i, sigma_v,
                              raw_i, raw_v, len(self.values), len(self.voltages), self.range,
                              self.context[0], self.context[1], (self.last_i-self.first_i)/1e6)
        point.validate(self.cal)
        # A small standard error alone does not rule out drift.
        half = len(self.values)//2
        drift = abs(statistics.mean(self.values[:half])-statistics.mean(self.values[half:]))*ir.gain
        if drift > max(300, self.reference*.003, 6*stderr):
            raise ValueError(tr('采集前后电流有明显漂移，请稳定负载后重试'))
        return point


@dataclass(frozen=True)
class SelfloadFit:
    candidate: bytes
    conductance_pS: int
    offset_nA: int
    delta_pS: float
    rms_nA: float
    limit_nA: float
    reference_uV: float
    anchor_error_nA: float
    before_nA: tuple
    after_nA: tuple


def fit_selfload(base, points, info, caps, keep_reference=True):
    cal = validate_blob(base, info, caps)
    if len(points) < 3:
        raise ValueError(tr('至少采集三个不同电压点，建议使用 1、2、3、4 V'))
    for row, p in enumerate(points):
        try:
            p.validate(cal)
        except ValueError as exc:
            raise ValueError(tr('第 {0} 点：{1}', str(row + 1), str(exc))) from exc
    if len({p.range for p in points}) != 1:
        raise ValueError(tr('全部测量点必须使用同一固定电流档位'))
    xs = [p.voltage_uV for p in points]
    levels = []
    for voltage in sorted(xs):
        if not levels or voltage-levels[-1] >= 250000:
            levels.append(voltage)
    if len(levels) < 3 or max(xs)-min(xs) < 1500000:
        raise ValueError(tr('请使用至少三个间隔 0.25 V 的电压点，总跨度至少 1.5 V'))
    refs = [p.reference_nA for p in points]
    reference = statistics.mean(refs)
    if max(refs)-min(refs) > reference*.01:
        raise ValueError(tr('各点标准表电流相差超过 1%，请调整负载保持同电流后重新采集'))
    ys = [p.current_nA-p.reference_nA for p in points]
    mx, my = statistics.mean(xs), statistics.mean(ys)
    sxx = sum((x-mx)**2 for x in xs)
    slope = sum((x-mx)*(y-my) for x, y in zip(xs, ys))/sxx
    intercept = my-slope*mx
    residual = [y-(slope*x+intercept) for x, y in zip(xs, ys)]
    rms = math.sqrt(statistics.mean(r*r for r in residual))
    # A constant raw code does not imply zero uncertainty: keep a quantization
    # floor rather than divide it away as independent random noise.
    noise = max(math.sqrt(statistics.mean(p.stderr_nA**2 for p in points)),
                cal.entries[4+points[0].range].gain/math.sqrt(12))
    limit = max(100, reference*.001, 3*noise)
    if max(abs(r) for r in residual) > limit:
        worst = max(range(len(residual)), key=lambda row: abs(residual[row]))
        raise ValueError(tr('误差随电压变化不够线性，第 {0} 点偏离最大。请核对标准表读数并重新测量；不要直接套用线性补偿', str(worst + 1)))
    slope_error = max(noise, math.sqrt(sum(r*r for r in residual)/(len(points)-2)))/math.sqrt(sxx)
    if keep_reference and abs(slope) <= 3*slope_error:
        raise ValueError(tr('未检测到足够明确的电压相关偏差，无需修改电导；可增加跨度或稳定负载后重测'))
    new_g = round(cal.selfload_nS+slope*1e9)
    reference_uV = min(xs)
    new_b = cal.offset_nA if keep_reference else round(cal.offset_nA+intercept)
    candidate = build_selfload_candidate(base, new_g, new_b, True, info, caps,
                                         reference_uV if keep_reference else None)
    new_cal = validate_blob(candidate, info, caps)
    after = tuple(y-((new_g-cal.selfload_nS)*x/1e9+new_cal.offset_nA-cal.offset_nA)
                  for x, y in zip(xs, ys))
    return SelfloadFit(candidate, new_g, new_cal.offset_nA, slope*1e9, rms, limit,
                       reference_uV, slope*reference_uV+intercept, tuple(ys), after)
