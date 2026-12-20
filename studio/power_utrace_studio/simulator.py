"""Explicit DEMO transport. Exercises the real framing and command path.

This is a resistor-load software model, not a simulation of protection timing
or an acceptance test of the physical device.
"""
from collections import deque
import struct
import time
import zlib

from .wire import Frame, StreamDecoder, encode_frame
from .models import FAST_GAINS, ADS_GAINS, FULL_SCALES, Calibration, DeviceInfo, Capabilities
from .current_rule import FEATURE_CURRENT_RULE, RULE_IDLE, RULE_ARMED, RULE_TRIGGERED, RULE_STOPPED, RuleResult
from .battery import FEATURE_BATTERY, MAX_DROP_UV


class SimulatorTransport:
    is_demo = True
    port = "DEMO"

    def __init__(self, clock=time.monotonic):
        self.clock, self.started = clock, clock()
        self.decoder = StreamDecoder()
        self.queue = deque()
        self.session, self.expected = 0, 1
        self.cache_request = self.cache_response = None
        self.output = self.owner = self.faults = 0
        self.voltage = 1000000
        self.range, self.range_mode = 3, 0
        self.config_rev = 1
        self.resistance = 1000
        self.streams, self.last, self.stream_seq = {}, {}, {}
        self.raw_index = 0
        self.last_command = self.clock()
        self.closed = False
        self.drop_next_response = False
        self.requests = deque(maxlen=256)
        self.active_calibration = self.calibration_blob()
        self.staged_calibration = None
        self.rule = RuleResult(RULE_IDLE, 0, 0, 0, 0, 0)
        self.counter_at = self.now()
        self.counter_epoch = self.valid_us = 0
        self.charge_nC = self.energy_nJ = 0.0

    def stop_rule(self):
        if self.rule.state == RULE_ARMED:
            self.rule = RuleResult(RULE_STOPPED, self.rule.voltage_uV, self.rule.threshold_nA, 0, 0, 0)

    def now(self):
        return max(1, int((self.clock()-self.started)*1e6))

    def current(self):
        return self.voltage/self.resistance*1000 if self.output == 2 else 0

    def update_range(self):
        if not self.range_mode:
            current = abs(self.current())
            self.range = next((r for r, fs in enumerate(FULL_SCALES) if current < fs*0.8), 3)

    def calibration_blob(self):
        if hasattr(self, 'active_calibration'):
            return self.active_calibration
        b = bytearray(208)
        struct.pack_into("<HH", b, 0, 1, 10)
        b[16:28] = bytes.fromhex("D3D000000000000000000001")
        struct.pack_into("<II", b, 28, 0xF1030101, 0x11151280)
        gains = (*FAST_GAINS, *ADS_GAINS, 1611.7216, 250)
        for i, gain in enumerate(gains):
            struct.pack_into("<BBBBffhH", b, 48+16*i, 1 if i < 4 or i == 8 else 2,
                             1 if i < 8 else 2, i % 4 if i < 8 else 255, 0,
                             248.1818 if i < 4 else 0, gain, 32767, 0)
        return bytes(b)

    @property
    def cal_revision(self):
        return struct.unpack_from('<I', self.active_calibration, 4)[0]

    def converted(self, source, ri, rv, q):
        b = self.active_calibration
        index = (0 if source == 1 else 4)+self.range
        zero, gain = struct.unpack_from('<ff', b, 52+16*index)
        vz, vg = struct.unpack_from('<ff', b, 52+16*(7+source))
        current, voltage = (ri-zero)*gain, (rv-vz)*vg
        iv = bool(self.cal_revision and b[51+16*index] and struct.unpack_from('<I', b, 36)[0] & 1)
        vv = bool(self.cal_revision and b[51+16*(7+source)])
        conductance, offset = struct.unpack_from('<Ii', b, 40)
        current -= voltage*conductance/1e9+offset
        if conductance and not vv:
            iv = False
        flags = q | (1 if iv else 0) | (2 if vv else 0) | (0 if iv and vv else 512)
        return round(current) if iv else 0, max(0, round(voltage)) if vv else 0, flags

    def summary(self):
        b = bytearray(120)
        active = self.active_calibration
        valid = self.cal_revision and struct.unpack_from('<I', active, 36)[0] & 1 and all(active[51+16*i] for i in range(10))
        struct.pack_into("<QIIIII", b, 0, self.now(), self.config_rev, self.cal_revision, self.counter_epoch,
                         16 | (32 if self.owner else 0) | int(bool(valid)) | (2 if self.staged_calibration else 0), self.faults)
        b[28:32] = bytes((self.range, self.output, self.owner, self.range_mode))
        struct.pack_into("<I", b, 32, self.voltage)
        struct.pack_into('<qqQ', b, 64, round(self.charge_nC), round(self.energy_nJ), self.valid_us)
        struct.pack_into("<IhH", b, 104, 1000, 2530, 512 | (64 if self.output == 2 else 0))
        return bytes(b)

    def dispatch(self, op, p):
        if op == 2:
            caps = bytes.fromhex("ff05000040420f0020aa440088130000801a060000093d00005a62020084d71700048000e8030000010000000c10030010270000010103f180121511")
            return 0, struct.pack('<I', int.from_bytes(caps[:4], 'little') | FEATURE_CURRENT_RULE | FEATURE_BATTERY | 0x2000) + caps[4:]
        if op == 0x0703:
            if p:
                return 2, b''
            r = self.rule
            return 0, struct.pack('<B3xIIiQQ', r.state, r.voltage_uV, r.threshold_nA, r.current_nA, r.sample_us, r.cutoff_us)
        if op == 0x0702:
            if len(p) != 8:
                return 2, b''
            if not self.owner:
                return 6, b''
            if self.output or self.range_mode or self.staged_calibration is not None:
                return 4, b''
            if self.faults:
                return 7, b''
            voltage, threshold = struct.unpack('<II', p)
            if not 1000000 <= voltage <= 4500000 or voltage % 5000 or not 0 < threshold < 400000000:
                return 3, b''
            if voltage != self.voltage:
                self.config_rev += 1
            self.voltage, self.output = voltage, 2
            self.rule = RuleResult(RULE_ARMED, voltage, threshold, 0, 0, 0)
            return 0, b''
        if op == 0x0704:
            if len(p) != 4:
                return 2, b''
            if not self.owner:
                return 6, b''
            uv, = struct.unpack('<I', p)
            if not max(1000000, self.voltage - MAX_DROP_UV) <= uv <= self.voltage or uv % 5000:
                return 3, b''
            if self.output != 2 or self.faults or self.rule.state == RULE_ARMED:
                return 4, b''
            if self.voltage != uv:
                self.config_rev += 1
                self.voltage = uv
            return 0, b''
        if op in (3, 0x0301):
            return 0, self.summary()
        if op == 4:
            return 0, struct.pack("<Q", self.now())
        if op == 0x0100:
            b = bytearray(32)
            struct.pack_into("<IIIII", b, 0, self.voltage, 1000, 100000, self.config_rev, 0)
            b[20:26] = bytes((self.range_mode, self.range, 0, self.owner, self.output, 0))
            return 0, bytes(b)
        if op == 0x0506 and len(p) == 16:
            if not self.owner:
                return 6, b''
            base, range_id, fast_zero, ads_zero = struct.unpack('<IB3xff', p)
            if self.output or self.faults or range_id > 3 or range_id != self.range or base != self.cal_revision:
                return 4, b''
            if not (0 <= fast_zero <= 4095 and -32768 <= ads_zero <= 32767):
                return 3, b''
            updated = bytearray(self.active_calibration)
            struct.pack_into('<f', updated, 52+16*range_id, fast_zero)
            struct.pack_into('<f', updated, 52+16*(4+range_id), ads_zero)
            if updated != self.active_calibration:
                if base == 0xFFFFFFFF:
                    return 8, b''
                struct.pack_into('<I', updated, 4, base+1)
                self.active_calibration = bytes(updated)
            return 0, struct.pack('<II', self.cal_revision, zlib.crc32(self.active_calibration))
        if op == 0x0501 and p in (b'\0', b'\1'):
            blob = self.active_calibration if p == b'\0' else self.staged_calibration
            return (0, blob) if blob is not None else (4, b'')
        if op == 0x0101:
            self.owner = 1
            return 0, struct.pack("<I", 3000)
        if op == 0x0102:
            self.stop_rule()
            if self.owner:
                self.output = 0
            self.owner = 0
            self.staged_calibration = None
            return 0, b""
        if op == 0x0201 and len(p) == 8:
            stream, source, batch, period = struct.unpack("<BBHI", p)
            if stream not in (1, 2, 3) or not batch or not period:
                return 3, b""
            self.streams[stream] = (source, batch, period)
            self.last[stream] = self.now()
            self.stream_seq[stream] = 0
            return 0, p + struct.pack("<II", self.config_rev, 10000)
        if op == 0x0202 and len(p) == 1:
            for key in list(self.streams):
                if not p[0] or p[0] == key:
                    del self.streams[key]
            return 0, bytes((sum(1 << (i-1) for i in self.streams),))
        if op == 0x0104 and len(p) == 4:
            if p[0] and not self.owner:
                return 6, b""
            if p[0] and self.faults:
                return 7, b""
            self.output = 2 if p[0] else 0
            if not p[0]:
                self.stop_rule()
            self.update_range()
            return 0, struct.pack("<IQ", self.output, self.now())
        if not self.owner:
            return 6, b""
        if op in (0x0502, 0x0503, 0x0504, 0x0505):
            if self.output != 0 or self.streams:
                return 4, b''
            if len(p) != (208 if op == 0x0503 else 8 if op == 0x0504 else 0):
                return 2, b''
            if op == 0x0505:
                self.staged_calibration = None
                return 0, b''
            if op == 0x0502:
                if self.staged_calibration is not None:
                    return 4, b''
                self.staged_calibration = self.active_calibration
                return 0, struct.pack('<I', self.cal_revision)
            if self.staged_calibration is None:
                return 4, b''
            if op == 0x0503:
                from .calibration import validate_blob
                try:
                    info = DeviceInfo('D3D000000000000000000001', '0.4.1', 1, 0, self.cal_revision, self.config_rev)
                    validate_blob(p, info, Capabilities.parse(self.dispatch(2, b'')[1]))
                    if struct.unpack_from('<I', p, 4)[0] != self.cal_revision:
                        return 8, b''
                except ValueError:
                    return 8, b''
                self.staged_calibration = p
                return 0, struct.pack('<I', zlib.crc32(p))
            base, crc = struct.unpack('<II', p)
            if base != self.cal_revision or crc != zlib.crc32(self.staged_calibration) or base == 0xFFFFFFFF:
                return 8, b''
            active = bytearray(self.staged_calibration)
            struct.pack_into('<I', active, 4, base+1)
            self.active_calibration = bytes(active)
            self.staged_calibration = None
            return 0, struct.pack('<II', self.cal_revision, zlib.crc32(active))
        if op == 0x0103 and len(p) == 4:
            uv = struct.unpack("<I", p)[0]
            if not 1000000 <= uv <= 4500000 or uv % 5000:
                return 3, b""
            if self.voltage != uv:
                self.voltage = uv
                self.config_rev += 1
            self.update_range()
            return 0, struct.pack("<II", self.config_rev, self.voltage)
        if op == 0x0105 and len(p) == 4:
            if p[0] not in (0, 1) or (p[0] and p[1] > 3):
                return 3, b""
            self.range_mode = p[0]
            if p[0]:
                self.range = p[1]
            self.config_rev += 1
            self.update_range()
            return 0, struct.pack("<IBBH", self.config_rev, p[0], p[1], 0)
        if op == 0x0106:
            if self.output:
                return 4, b""
            self.faults = 0
            return 0, b""
        if op == 0x0302:
            self.counter_epoch += 1
            self.charge_nC = self.energy_nJ = self.valid_us = 0
            return 0, struct.pack("<IQQ", self.counter_epoch, self.now(), self.raw_index)
        return 1, b""

    def write(self, data):
        self.generate()
        for f in self.decoder.feed(data):
            self.requests.append(f)
            if f.opcode == 1 and len(f.payload) == 8:
                self.session = struct.unpack_from("<I", f.payload)[0]
                self.expected = 1
                self.cache_request = self.cache_response = None
                self.streams.clear()
                if self.owner:
                    self.output = 0
                    self.stop_rule()
                self.owner = 0
                self.staged_calibration = None
                payload = struct.pack("<12sBBBBQII", bytes.fromhex("D3D000000000000000000001"), 0, 4, 1, 1, self.now(), self.cal_revision, self.config_rev)
                self.queue.append(encode_frame(Frame(2, 1, self.session, 0, payload)))
                continue
            if f.session_id != self.session:
                code, payload = 10, b""
            elif self.cache_request and f.seq == self.cache_request.seq:
                if f == self.cache_request:
                    self.last_command = self.clock()
                    self.queue.append(self.cache_response)
                    continue
                code, payload = 11, b""
            elif f.seq != self.expected:
                code, payload = 12, b""
            else:
                code, payload = self.dispatch(f.opcode, f.payload)
            if code:
                payload = struct.pack("<HH", 0, 65535)
            response = encode_frame(Frame(2, f.opcode, self.session, f.seq, payload, status=code))
            if code not in (5, 10, 11, 12):
                self.cache_request, self.cache_response = f, response
                self.expected = 1 if f.seq == 65535 else f.seq+1
                self.last_command = self.clock()
            if self.drop_next_response:
                self.drop_next_response = False
            else:
                self.queue.append(response)

    def data(self, stream, opcode, payload):
        seq = self.stream_seq[stream]
        self.queue.append(encode_frame(Frame(3, opcode, self.session, seq, payload)))
        self.stream_seq[stream] = (seq+1) & 65535

    def generate(self):
        now = self.now()
        elapsed = now - self.counter_at
        if self.output == 2:
            charge = self.current() * elapsed / 1e6
            self.charge_nC += charge
            self.energy_nJ += charge * self.voltage / 1e6
            self.valid_us += elapsed
        self.counter_at = now
        if self.owner and self.clock()-self.last_command >= 3:
            self.stop_rule()
            self.owner, self.output, self.faults = 0, 0, self.faults | 16
            self.streams.clear()
        self.update_range()
        if self.rule.state == RULE_ARMED and self.output == 2:
            current = round(self.current())
            if current > self.rule.threshold_nA:
                self.rule = RuleResult(RULE_TRIGGERED, self.voltage, self.rule.threshold_nA, current, now, now)
                self.output = 0
        q = (64 if self.output == 2 else 0) | (8 if abs(self.current()) > FULL_SCALES[self.range] else 0)
        ri = max(0, min(4095, round(248.1818+self.current()/FAST_GAINS[self.range])))
        rv = round((self.voltage if self.output == 2 else 0)/1611.7216)
        for stream, (source, batch, period) in list(self.streams.items()):
            if stream == 1:
                count = min(256, (now-self.last[stream])//period)
                if count < min(batch, 16):
                    continue
                for offset in range(0, count, 16):
                    n = min(16, count-offset)
                    t0 = self.last[stream]+period
                    payload = struct.pack("<HHIIQQI", 1, n, self.config_rev, self.cal_revision, self.raw_index, t0, period)
                    payload += struct.pack("<HHBB", ri, rv, self.range, q | 3)*n
                    self.data(1, 0x8001, payload)
                    self.raw_index += n
                    self.last[1] += n*period
            elif now-self.last[stream] >= period:
                self.last[stream] = now
                if stream == 3:
                    self.data(3, 0x8003, self.summary())
                else:
                    ai = max(-32768, min(32767, round(self.current()/ADS_GAINS[self.range])))
                    av = round((self.voltage if self.output == 2 else 0)/250)
                    ci, cv, aq = self.converted(2, ai, av, q)
                    payload = struct.pack("<HHIIIQQiIhhBBH", 2, 1, self.config_rev, self.cal_revision, 0,
                                          now, now, ci, cv, ai, av, self.range, 2, aq)
                    self.data(2, 0x8002, payload)

    def read(self):
        self.generate()
        if not self.queue:
            time.sleep(0.002)
            return b""
        return self.queue.popleft()

    def close(self):
        self.stop_rule()
        if self.owner:
            self.output = 0
        self.owner = 0
        self.closed = True
