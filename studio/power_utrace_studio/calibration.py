"""Calibration fitting and raw-code collection, independent of Qt and I/O.

The wire field historically called selfload_nS in the client is in pS.
Electronic zero and voltage-dependent instrument load remain separate.
"""
from .i18n import tr
from dataclasses import dataclass, asdict
import math
import statistics
import struct
import time

from .models import (Calibration, FAST_GAINS, ADS_GAINS, FULL_SCALES,
                     SETTLING, I_CLIPPED, V_CLIPPED, GAP, ADC_ERROR, V_STALE)

NOMINAL = (*FAST_GAINS, *ADS_GAINS, 1611.7216, 250.0)
# Protocol coefficients and the firmware's nominal constants are float32.
# Compare their inclusive bounds in the same representation.
WIRE_NOMINAL = tuple(struct.unpack('<f', struct.pack('<f', value))[0] for value in NOMINAL)
SIGNED_VOLTAGE_ZERO_FEATURE = 0x400
REFERENCE_VOLTAGE_MAX_UV = 6_000_000


class CalibrationFitError(ValueError):
    def __init__(self, message, rows):
        super().__init__(message)
        self.rows = rows


def validate_blob(blob, info, caps, *, require_device_support=True):
    if not caps.nominal_supported:
        raise ValueError(tr('当前 ADC 配置尚未支持校准拟合'))
    cal = Calibration.parse(blob, info, caps)
    if cal.flags & ~1 or not 0 <= cal.selfload_nS <= 10_000_000 or abs(cal.offset_nA) > 1_000_000:
        raise ValueError(tr('自耗参数超出设备范围'))
    for i, entry in enumerate(cal.entries):
        name = f"{'FAST' if entry.source == 1 else 'ADS'} {tr('电压') if entry.quantity == 2 else tr('电流档 {0}', str(entry.range))}"
        low, high = ((-4095 if entry.quantity == 2 else 0), 4095) if entry.source == 1 else (-32768, 32767)
        if not low <= entry.zero <= high:
            raise ValueError(tr('{0}零点 {1} 码超出允许范围 [{2}, {3}]', str(name), f'{entry.zero:.6g}', str(low), str(high)))
        if not WIRE_NOMINAL[i]*0.25 <= entry.gain <= WIRE_NOMINAL[i]*4:
            raise ValueError(tr('{0}增益 {1} 超出允许范围 [{2}, {3}]', str(name), f'{entry.gain:.9g}', f'{WIRE_NOMINAL[i] * 0.25:.9g}', f'{WIRE_NOMINAL[i] * 4:.9g}'))
        if require_device_support and i == 8 and entry.zero < 0 and not caps.features & SIGNED_VOLTAGE_ZERO_FEATURE:
            raise ValueError(tr('FAST 电压零点为 {0} 码；当前固件不支持负零点，请先升级到 v0.4.9 或更新版本。采点可保存后继续使用。', f'{entry.zero:.6g}'))
    return cal


@dataclass(frozen=True)
class CalibrationPoint:
    quantity: int
    range: int
    reference: float  # nA or uV, measured by the reference instrument
    voltage_uV: float  # actual terminal voltage for self-load compensation
    raw_fast: float
    raw_ads: float
    std_fast: float
    std_ads: float
    count_fast: int
    count_ads: int
    temperature: int
    config_rev: int
    cal_rev: int

    def standard_error(self, source):
        """Estimated uncertainty of the raw mean, assuming independent samples.

        Keep the original population standard deviation and count in saved points.
        This does not estimate drift or account for correlated noise.
        """
        std, count = (self.std_fast, self.count_fast) if source == 1 else (self.std_ads, self.count_ads)
        return std / math.sqrt(count)

    def validate(self):
        if self.quantity not in (1, 2) or self.range not in range(4):
            raise ValueError(tr('采点项目或量程错误'))
        values = (self.reference, self.voltage_uV, self.raw_fast, self.raw_ads, self.std_fast, self.std_ads)
        if not all(math.isfinite(v) for v in values):
            raise ValueError(tr('采点数值必须有限'))
        if not 0 <= self.voltage_uV <= 6_000_000 or not 0 <= self.raw_fast < 4090 or not -32760 < self.raw_ads < 32760:
            raise ValueError(tr('采点电压或原始码超范围'))
        if self.std_fast < 0 or self.std_ads < 0 or self.count_fast < 100 or self.count_ads < 8:
            raise ValueError(tr('有效采样数量不足'))
        if not -32768 <= self.temperature <= 32767:
            raise ValueError(tr('采点温度错误'))
        if not 0 <= self.reference <= (FULL_SCALES[self.range] if self.quantity == 1 else REFERENCE_VOLTAGE_MAX_UV):
            raise ValueError(tr('参考值超出当前校准范围'))


class RawCapture:
    """Collect both sources without UI decimation or repeated ADS voltage codes."""
    def __init__(self, status, quantity, range_id, reference, voltage_uV, duration=2.0):
        if quantity not in (1, 2) or range_id not in range(4):
            raise ValueError(tr('校准项目错误'))
        if status.owner != 1 or status.fault_flags or status.output not in (0, 2):
            raise ValueError(tr('请先接管设备，等待输出稳定并解除故障'))
        if status.output == 0 and reference != 0:
            raise ValueError(tr('输出已关闭，非零参考值请先开启并稳定输出'))
        if quantity == 1 and (not status.range_mode or status.range != range_id):
            raise ValueError(tr('电流采点需先应用对应工程量程'))
        self.context = (status.config_rev, status.cal_rev, status.range, status.output, status.owner)
        self.quantity, self.range = quantity, range_id
        self.reference, self.voltage = reference, voltage_uV
        self.temperature = status.temperature_centi_C
        self.values = {1: [], 2: []}
        self.last_time = {1: 0, 2: 0}
        self.start_us = status.t_us
        self.deadline = time.monotonic()+duration

    def check_status(self, status):
        if status.fault_flags or self.context != (status.config_rev, status.cal_rev, status.range, status.output, status.owner):
            raise ValueError(tr('采点期间设备状态或量程改变，本次采点已作废'))

    def feed(self, samples):
        for s in samples:
            if (s.config_rev, s.cal_rev, s.range) != self.context[:3]:
                continue
            timestamp = s.t_us if self.quantity == 1 else s.v_t_us
            blocked = (SETTLING | I_CLIPPED | GAP | ADC_ERROR) if self.quantity == 1 else (V_CLIPPED | GAP | ADC_ERROR | V_STALE)
            raw = s.raw_i if self.quantity == 1 else s.raw_v
            if s.source not in self.values or timestamp <= max(self.start_us, self.last_time[s.source]) or s.quality & blocked:
                continue
            if not (0 <= raw < 4090 if s.source == 1 else -32760 < raw < 32760):
                continue
            self.last_time[s.source] = timestamp
            if len(self.values[s.source]) < 20_000:
                self.values[s.source].append(raw)

    def finish(self):
        fast, ads = self.values[1], self.values[2]
        if len(fast) < 100 or len(ads) < 8:
            raise ValueError(tr('有效采样不足；请检查数据流、量程和接线后重试'))
        point = CalibrationPoint(self.quantity, self.range, self.reference, self.voltage,
            statistics.mean(fast), statistics.mean(ads), statistics.pstdev(fast), statistics.pstdev(ads),
            len(fast), len(ads), self.temperature, self.context[0], self.context[1])
        point.validate()
        return point


def linear_fit(xs, ys, nominal):
    if len(xs) < 2:
        raise ValueError(tr('每个项目至少需要两个不同参考值的采点'))
    if max(xs)-min(xs) < 16 or max(ys)-min(ys) < nominal*16:
        raise ValueError(tr('采点跨度太小，请增加参考值间距'))
    mx, my = statistics.mean(xs), statistics.mean(ys)
    gain = sum((x-mx)*(y-my) for x, y in zip(xs, ys))/sum((x-mx)**2 for x in xs)
    if not math.isfinite(gain) or gain <= 0:
        raise ValueError(tr('拟合增益无效，请检查参考值和接线'))
    zero = mx-my/gain
    rms = math.sqrt(statistics.mean(((x-zero)*gain-y)**2 for x, y in zip(xs, ys)))
    return zero, gain, rms



def build_selfload_candidate(base, conductance_pS, offset_nA, confirmed, info, caps, reference_uV=None):
    """Change compensation only; preserve all coefficient records byte for byte.

    With an anchor, apply the conductance *difference* relative to the active
    model around that voltage. Encode this in the existing signed offset so
    both firmware and desktop use the same correction without a wire change.
    """
    cal = validate_blob(base, info, caps)
    if not confirmed:
        raise ValueError(tr('请先确认自耗参数'))
    if not cal.revision or not any(e.valid for e in cal.entries[:8]):
        raise ValueError(tr('请先完成至少一个电流档的校准，再独立调整自耗补偿'))
    if (not isinstance(conductance_pS, int) or not isinstance(offset_nA, int) or
            not 0 <= conductance_pS <= 10_000_000 or abs(offset_nA) > 1_000_000):
        raise ValueError(tr('自耗参数超出设备范围'))
    if reference_uV is not None:
        if not math.isfinite(reference_uV) or not 0 <= reference_uV <= REFERENCE_VOLTAGE_MAX_UV:
            raise ValueError(tr('基准电压超出范围'))
        if not cal.flags & 1:
            raise ValueError(tr('原自耗模型未确认，不能以原读数为基准'))
        offset_nA = round(offset_nA-(conductance_pS-cal.selfload_nS)*reference_uV/1e9)
    if abs(offset_nA) > 1_000_000:
        raise ValueError(tr('基准修正后的偏置超出设备范围，请减小修正量'))
    if conductance_pS and any(e.valid and not cal.entries[8 if e.source == 1 else 9].valid
                             for e in cal.entries[:8]):
        raise ValueError(tr('有效电流通路需要先完成电压校准，才能按电压补偿'))
    candidate = bytearray(base)
    struct.pack_into('<Q', candidate, 8, int(time.time()))
    struct.pack_into('<IIi', candidate, 36, 1, conductance_pS, offset_nA)
    validate_blob(bytes(candidate), info, caps)
    if candidate[36:48] == base[36:48]:
        raise ValueError(tr('补偿参数与设备当前值相同，无需写入'))
    return bytes(candidate)


def build_candidate(base, points, conductance_pS, offset_nA, selfload_confirmed, info, caps):
    validate_blob(base, info, caps)
    if not points:
        raise ValueError(tr('请先采点'))
    if not 0 <= conductance_pS <= 10_000_000 or abs(offset_nA) > 1_000_000:
        raise ValueError(tr('自耗参数超出设备范围'))
    groups = {}
    revision = struct.unpack_from('<I', base, 4)[0]
    for point_row, point in enumerate(points):
        point.validate()
        if point.cal_rev != revision:
            raise ValueError(tr('采点所属校准修订已改变，请重新采点'))
        if point.quantity == 1 and not selfload_confirmed:
            raise ValueError(tr('电流拟合前请确认自耗模型；电子零点与自耗不能重复扣除'))
        for source in (1, 2):
            index = (0 if source == 1 else 4)+point.range if point.quantity == 1 else 7+source
            raw = point.raw_fast if source == 1 else point.raw_ads
            value = point.reference
            if point.quantity == 1:
                value += point.voltage_uV*conductance_pS/1e9+offset_nA
            groups.setdefault(index, []).append((raw, value, point.temperature, point_row))
    candidate = bytearray(base)
    struct.pack_into('<Q', candidate, 8, int(time.time()))
    struct.pack_into('<IIi', candidate, 36, int(selfload_confirmed), int(conductance_pS), int(offset_nA))
    # Changing a shared model invalidates untouched current coefficients: their
    # original electronic-zero derivation cannot be assumed compatible.
    if bytes(candidate[36:48]) != base[36:48]:
        for i in range(8):
            candidate[51+16*i] = 0
    report = []
    for index, rows in sorted(groups.items()):
        span = max(r[0] for r in rows)-min(r[0] for r in rows)
        source = 1 if index < 4 or index == 8 else 2
        relevant = [(row, p) for row, p in enumerate(points) if (p.quantity == 2 and index >= 8) or
                    (p.quantity == 1 and index < 8 and p.range == index % 4)]
        mean_limit = max(2.0, span*.01)
        for point_row, point in relevant:
            mean_error = point.standard_error(source)
            if mean_error > mean_limit:
                std, count = (point.std_fast, point.count_fast) if source == 1 else (point.std_ads, point.count_ads)
                name = f"{'FAST' if source == 1 else 'ADS'} {tr('电压') if index >= 8 else tr('电流')}"
                raise CalibrationFitError(
                    tr('{0}第 {1} 点采点波动过大：均值标准误差 {2} 码，上限 {3} 码（原始 σ {4} 码，N={5}）。请稳定负载与输出，或增加参考值间距后重新采集。', str(name), str(point_row + 1), f'{mean_error:.3f}', f'{mean_limit:.3f}', f'{std:.3f}', str(count)), [point_row])
        zero, gain, rms = linear_fit([r[0] for r in rows], [r[1] for r in rows], NOMINAL[index])
        limit = max(NOMINAL[index]*2, (max(r[1] for r in rows)-min(r[1] for r in rows))*.005)
        if rms > limit:
            errors = [(abs((raw-zero)*gain-value), row) for raw, value, _, row in rows]
            _, worst = max(errors)
            name = f"{'FAST' if source == 1 else 'ADS'} {tr('电压') if index >= 8 else tr('电流')}"
            scale, unit = (1000, 'mV') if index >= 8 else (1000, 'µA')
            raise CalibrationFitError(
                tr('{0}拟合残差过大：RMS {1} {2}，上限 {3} {4}。优先核对第 {5} 点的参考读数；可选中后修改参考值，或删除后重采。不会自动剔除采点。', str(name), f'{rms / scale:.3f}', str(unit), f'{limit / scale:.3f}', str(unit), str(worst + 1)), [worst])
        struct.pack_into('<Bffh', candidate, 51+index*16, 1, zero, gain, rows[-1][2])
        report.append(dict(index=index, zero=zero, gain=gain, rms=rms, points=len(rows)))
    # Preview mathematical fits on older firmware; submission still requires
    # explicit capability support and is checked again in DeviceSession.
    validate_blob(bytes(candidate), info, caps, require_device_support=False)
    return bytes(candidate), report


def project_document(base, points, conductance_pS, offset_nA, confirmed):
    return dict(format='Power-uTrace calibration 1', base_hex=base.hex(),
                points=[asdict(p) for p in points], conductance_pS=conductance_pS,
                offset_nA=offset_nA, selfload_confirmed=confirmed)
