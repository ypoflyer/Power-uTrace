"""Wire layouts and honest calibrated/estimated display conversions.

Integer device timestamps and counters stay integers. Nominal previews never
become valid measurements or contribute to device charge/energy counters.
"""
from .i18n import tr
from dataclasses import dataclass, asdict
import math
import struct

I_VALID, V_VALID = 1, 2
SETTLING, I_CLIPPED, V_CLIPPED, GAP = 4, 8, 16, 32
OUTPUT_ON, ADC_ERROR, V_STALE, CAL_INVALID = 64, 128, 256, 512
FAST_GAINS = (161.17216, 1611.7216, 16117.216, 161172.16)
ADS_GAINS = (25.0, 250.0, 2500.0, 25000.0)
FULL_SCALES = (400000, 4000000, 40000000, 400000000)
RANGE_NAMES = ("400 µA", "4 mA", "40 mA", "400 mA")
OUTPUT_NAMES = ("输出关闭", "正在开启", "输出开启", "正在关闭", "故障关断")


@dataclass(frozen=True)
class DeviceInfo:
    uid: str
    firmware: str
    hardware: int
    uptime_us: int
    cal_rev: int
    config_rev: int

    @classmethod
    def parse(cls, payload):
        if len(payload) != 32:
            raise ValueError(tr('HELLO 长度错误'))
        uid, major, minor, patch, hw, up, cal, config = struct.unpack("<12sBBBBQII", payload)
        return cls(uid.hex().upper(), f"{major}.{minor}.{patch}", hw, up, cal, config)


@dataclass(frozen=True)
class Capabilities:
    features: int
    voltage_min_uV: int
    voltage_max_uV: int
    voltage_step_uV: int
    ranges_nA: tuple
    raw_period_us: int
    fast_config: int
    ads_config: int

    @classmethod
    def parse(cls, payload):
        if len(payload) != 60:
            raise ValueError(tr('CAPS 长度错误'))
        v = struct.unpack("<IIIIIIIIHHIIBBBBIII", payload)
        if not v[3] or v[1] > v[2] or not v[10] or v[8] > 1024:
            raise ValueError(tr('CAPS 参数无效'))
        return cls(v[0], v[1], v[2], v[3], tuple(v[4:8]), v[10], v[17], v[18])

    @property
    def nominal_supported(self):
        return self.fast_config == 0xF1030101 and self.ads_config == 0x11151280


@dataclass(frozen=True)
class Status:
    t_us: int
    config_rev: int
    cal_rev: int
    epoch: int
    state_flags: int
    fault_flags: int
    range: int
    output: int
    owner: int
    range_mode: int
    setpoint_uV: int
    voltage_uV: int
    current_nA: int
    charge_nC: int
    energy_nJ: int
    valid_us: int
    invalid_us: int
    tx_dropped: int
    acq_gaps: int
    voltage_age_us: int
    temperature_centi_C: int
    quality: int

    @classmethod
    def parse(cls, p):
        if len(p) != 120:
            raise ValueError(tr('SUMMARY 长度错误'))
        return cls(*struct.unpack_from("<QIIIII", p), *p[28:32],
                   *struct.unpack_from("<IIi", p, 32),
                   *struct.unpack_from("<qqQQIIIhH", p, 64))

    @property
    def calibrated(self):
        return self.cal_rev > 0 and bool(self.state_flags & 1)


@dataclass(frozen=True)
class CalibrationEntry:
    source: int
    quantity: int
    range: int
    valid: bool
    zero: float
    gain: float


@dataclass(frozen=True)
class Calibration:
    revision: int
    uid: str
    flags: int
    selfload_nS: int
    offset_nA: int
    entries: tuple
    raw_hex: str

    @classmethod
    def parse(cls, p, info, caps):
        if len(p) != 208 or struct.unpack_from("<HH", p) != (1, 10):
            raise ValueError(tr('校准表格式错误'))
        if p[16:28].hex().upper() != info.uid:
            raise ValueError(tr('校准表 UID 不属于当前设备'))
        if struct.unpack_from("<II", p, 28) != (caps.fast_config, caps.ads_config):
            raise ValueError(tr('校准表 ADC 配置不匹配'))
        entries = []
        for i in range(10):
            src, qty, r, flags, zero, gain, temp, reserved = struct.unpack_from("<BBBBffhH", p, 48 + 16*i)
            expected = (1 if i < 4 or i == 8 else 2, 1 if i < 8 else 2, i % 4 if i < 8 else 255)
            if (src, qty, r) != expected or flags & ~1 or reserved or not math.isfinite(zero) or not math.isfinite(gain) or gain <= 0:
                raise ValueError(tr('校准系数无效'))
            entries.append(CalibrationEntry(src, qty, r, bool(flags & 1), zero, gain))
        return cls(struct.unpack_from("<I", p, 4)[0], info.uid,
                   *struct.unpack_from("<IIi", p, 36), tuple(entries), p.hex())


@dataclass
class Sample:
    t_us: int
    v_t_us: int
    index: int | None
    source: int
    range: int
    raw_i: int
    raw_v: int
    quality: int
    config_rev: int
    cal_rev: int
    current_nA: float | None = None
    voltage_uV: float | None = None
    valid_i: bool = False
    valid_v: bool = False
    estimated_i: bool = False
    estimated_v: bool = False
    break_before: bool = False
    wire_quality: int | None = None

    @property
    def power_nW(self):
        if self.current_nA is None or self.voltage_uV is None:
            return None
        return self.current_nA * self.voltage_uV / 1_000_000

    @property
    def estimated(self):
        return self.estimated_i or self.estimated_v


def convert(sample, calibration, caps, reported_i=None, reported_v=None):
    """Convert a sample independently; never repair quality or integrate previews."""
    s = sample
    if s.wire_quality is None:
        s.wire_quality = s.quality
    if s.range not in range(4) or s.source not in (1, 2):
        return s
    cal = calibration if calibration and calibration.revision == s.cal_rev else None
    ir = cal.entries[(0 if s.source == 1 else 4) + s.range] if cal else None
    vr = cal.entries[8 if s.source == 1 else 9] if cal else None
    i_cal = bool(cal and cal.revision and cal.flags & 1 and ir.valid)
    v_cal = bool(cal and cal.revision and vr.valid)
    if not i_cal or not v_cal:
        s.quality |= CAL_INVALID
    v_ok = s.v_t_us > 0 and not s.quality & (V_CLIPPED | GAP | ADC_ERROR | V_STALE)
    # ADS current and voltage have distinct timestamps. Large separations must
    # not form power readings, even if a peer sends superficially valid flags.
    if abs(s.t_us - s.v_t_us) > 100_000:
        v_ok = False
    if v_ok:
        if v_cal and s.quality & V_VALID:
            value = reported_v if reported_v is not None else (s.raw_v - vr.zero) * vr.gain
            if 0 <= value <= 6_000_000:
                s.voltage_uV, s.valid_v = value, True
        elif (not v_cal or s.quality & CAL_INVALID) and caps.nominal_supported and 0 <= s.raw_v < (4090 if s.source == 1 else 32760):
            value = s.raw_v * (1611.7216 if s.source == 1 else 250.0)
            if value <= 6_000_000:
                s.voltage_uV, s.estimated_v = value, True
    if s.t_us > 0 and not s.quality & (SETTLING | I_CLIPPED | GAP | ADC_ERROR):
        if i_cal and s.quality & I_VALID:
            if reported_i is not None:
                value = reported_i
            elif cal.selfload_nS and s.voltage_uV is None:
                return s
            else:
                value = (s.raw_i - ir.zero)*ir.gain - ((s.voltage_uV or 0)*cal.selfload_nS/1e9 + cal.offset_nA)
            s.current_nA, s.valid_i = value, True
        elif (not i_cal or s.quality & CAL_INVALID) and caps.nominal_supported and (0 <= s.raw_i < 4090 if s.source == 1 else -32760 < s.raw_i < 32760):
            value = (s.raw_i - (248.1818 if s.source == 1 else 0)) * (FAST_GAINS if s.source == 1 else ADS_GAINS)[s.range]
            if -1e9 <= value <= FULL_SCALES[s.range]:
                s.current_nA, s.estimated_i = value, True
    return s


def parse_samples(frame, calibration, caps):
    p = frame.payload
    samples = []
    if frame.opcode == 0x8001:
        if len(p) < 32:
            raise ValueError(tr('RAW 包过短'))
        stream, count, config, cal, index, t0, period = struct.unpack_from("<HHIIQQI", p)
        if stream != 1 or not 1 <= count <= 128 or len(p) != 32+6*count or not period:
            raise ValueError(tr('RAW 记录数或周期错误'))
        for i in range(count):
            ri, rv, r, q = struct.unpack_from("<HHBB", p, 32+6*i)
            if ri > 4095 or rv > 4095 or r not in (0, 1, 2, 3, 255):
                raise ValueError(tr('RAW 数值越界'))
            samples.append(convert(Sample(t0+i*period, t0+i*period, index+i, 1, r, ri, rv, q, config, cal), calibration, caps))
    elif frame.opcode == 0x8002:
        if len(p) < 16:
            raise ValueError(tr('MEAS 包过短'))
        stream, count, config, cal, dropped = struct.unpack_from("<HHIII", p)
        if stream != 2 or not 1 <= count <= 16 or len(p) != 16+32*count:
            raise ValueError(tr('MEAS 记录数错误'))
        for i in range(count):
            ti, tv, current, voltage, ri, rv, r, src, q = struct.unpack_from("<QQiIhhBBH", p, 16+32*i)
            if src not in (1, 2) or r not in (0, 1, 2, 3, 255):
                raise ValueError(tr('MEAS 通路或量程错误'))
            s = convert(Sample(ti, tv, None, src, r, ri, rv, q, config, cal), calibration, caps, current, voltage)
            s.break_before = bool(dropped)
            samples.append(s)
    return samples


def current_reading(value, range_id, source=2):
    """Conservative readout increments, not a claim of absolute accuracy.

    ADS: 0.1/1/10/100 uA; FAST: 1/10/100/1000 uA. Select uA/mA from
    rounded magnitude, while range determines resolution; no nA readout.
    """
    if range_id not in range(4):
        return "—", ""
    if value is None or not math.isfinite(value):
        return "—", "µA"
    step = (100 if source == 2 else 1000) * 10**range_id
    ticks = math.floor(abs(value)/step + 0.5)
    rounded = ticks*step
    scale, unit = (1_000_000, "mA") if rounded >= 1_000_000 else (1000, "µA")
    decimals = 0
    precision = step
    while precision < scale:
        precision *= 10
        decimals += 1
    sign = "-" if value < 0 and ticks else ""
    return f"{sign}{rounded/scale:.{decimals}f}", unit


def quantity(value, kind="current"):
    if value is None or not math.isfinite(value):
        return "—", {"current": "mA", "voltage": "V", "power": "mW"}.get(kind, "")
    scales = {"current": ((1e9, "A"), (1e6, "mA"), (1e3, "µA"), (1, "nA")),
              "voltage": ((1e6, "V"), (1e3, "mV"), (1, "µV")),
              "power": ((1e9, "W"), (1e6, "mW"), (1e3, "µW"), (1, "nW"))}[kind]
    scale, unit = next(((a, b) for a, b in scales if abs(value) >= a), scales[-1])
    return f"{value/scale:.3f}", unit


def fault_text(flags):
    names = ((1, tr('硬件保护锁存')), (2, tr('软件过压')), (4, tr('持续过量程')),
             (8, tr('内部/启动异常')), (16, tr('远程心跳超时')))
    return "、".join(name for bit, name in names if flags & bit) or (tr('未知故障 0x{0}', f'{flags:X}') if flags else tr('无故障'))
