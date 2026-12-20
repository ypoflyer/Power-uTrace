"""Single-owner serial session; UI and file writing run elsewhere."""
from .i18n import tr
from dataclasses import asdict
import secrets
import struct
import time
import json
import os
from pathlib import Path
import zlib

from .wire import Frame, StreamDecoder, encode_frame
from .models import Capabilities, DeviceInfo, Status, Calibration

ERRORS = {1: tr('固件不支持此功能'), 2: tr('负载长度错误'), 3: tr('参数错误'), 4: tr('当前设备状态不允许'), 5: tr('设备忙'),
          6: tr('请先接管设备'), 7: tr('保护故障尚未解除'), 8: tr('缺少有效校准'), 9: tr('Flash 操作失败'),
          10: tr('会话已改变，请重新连接'), 11: tr('命令序号冲突，请重新连接'), 12: tr('命令序号失步，请重新连接'), 13: tr('带宽超出固件能力')}


BOOT_ENTRY_FEATURE = 0x200
BOOT_ENTRY_COMMAND = 0x0601
BOOT_ENTRY_MAGIC = 0x42524C51


class CommandError(RuntimeError):
    def __init__(self, opcode, status):
        self.opcode, self.status = opcode, status
        super().__init__(f"{ERRORS.get(status, tr('设备拒绝命令'))} (0x{opcode:04X}, {status})")


class SerialTransport:
    is_demo = False

    def __init__(self, port):
        import serial
        self.port = port
        self.serial = serial.Serial(port, 115200, timeout=0.02, write_timeout=0.3)
        self.serial.dtr = True

    def write(self, data):
        if self.serial.write(data) != len(data):
            raise OSError(tr('串口写入不完整'))

    def read(self):
        return self.serial.read(max(1, min(65536, self.serial.in_waiting)))

    def close(self):
        self.serial.close()


def discover_ports():
    from serial.tools import list_ports
    result = []
    for p in sorted(list_ports.comports(), key=lambda p: (not (p.vid == 0xCAFE and p.pid == 0x4001), p.device)):
        description = p.description or tr('串口设备')
        product = getattr(p, "product", None) or ""
        label = f"{p.device} · {description}"
        if product and product.lower() not in description.lower():
            label += f" · {product}"
        identity = f"{description} {product}".lower()
        named_bootloader = "bootloader" in identity or "引导程序" in identity
        matching = p.vid == 0xCAFE and p.pid == 0x4001
        # The application and bootloader use the same CDC VID/PID. Windows
        # often exposes only "USB Serial Device (COMx)", so the OS cannot
        # reliably tell which firmware is running until the boot protocol is
        # queried. Offer matching hardware as a candidate and verify it before
        # issuing any erase command.
        bootloader_candidate = matching or named_bootloader
        result.append(dict(port=p.device, label=label,
                           matching=matching, bootloader=named_bootloader,
                           bootloader_candidate=bootloader_candidate))
    return result


class DeviceSession:
    def __init__(self, transport, on_frame=None, timeout=0.35):
        self.transport = transport
        self.decoder = StreamDecoder()
        self.nonce = secrets.randbits(32) or 1
        self.seq = 1
        self.remote = False
        self.timeout = timeout
        self.on_frame = on_frame or (lambda frame: None)
        self.last_ping = time.monotonic()
        self.last_rx = self.last_ping
        self.replies = {}
        self.info = self.caps = self.calibration = self.status = None
        self.config = {}
        self.closed = False
        self.ads_interval_us = None
        self.command_trace = []
        self.fast_sample_count = 0

    def poll(self):
        for f in self.decoder.feed(self.transport.read()):
            if f.session_id != self.nonce:
                continue
            self.last_rx = time.monotonic()
            if f.kind == 2:
                # One outstanding request; bound replies even for a malformed peer.
                if len(self.replies) < 8:
                    self.replies[(f.opcode, f.seq)] = f
            elif f.kind in (3, 4):
                if f.kind == 3 and f.opcode == 0x8001 and len(f.payload) >= 32:
                    self.fast_sample_count += 1
                if f.opcode == 0x8003 or (f.kind == 4 and len(f.payload) == 120):
                    self.status = Status.parse(f.payload)
                    self.remote = self.status.owner == 1
                elif f.kind == 4 and f.opcode == 0x9005 and len(f.payload) == 16:
                    self.remote = f.payload[8] == 1
                self.on_frame(f)

    def command(self, opcode, payload=b"", hello=False):
        seq = 0 if hello else self.seq
        packet = encode_frame(Frame(1, opcode, 0 if hello else self.nonce, seq, payload))
        key = (opcode, seq)
        for attempt in range(3):
            self.transport.write(packet)
            deadline = time.monotonic() + self.timeout
            while time.monotonic() < deadline:
                self.poll()
                f = self.replies.pop(key, None)
                if f is None:
                    continue
                if f.status == 5:
                    break  # retry identical bytes and sequence
                if not hello and f.status not in (10, 11, 12):
                    self.seq = 1 if seq == 65535 else seq+1
                self.command_trace.append((opcode, seq, f.status))
                if len(self.command_trace) > 128:
                    self.command_trace.pop(0)
                if f.status:
                    raise CommandError(opcode, f.status)
                self.last_ping = time.monotonic()
                return f.payload
        raise TimeoutError(tr('设备应答超时 (0x{0})；请检查连接', f'{opcode:04X}'))

    def connect(self):
        self.info = DeviceInfo.parse(self.command(1, struct.pack("<IBBH", self.nonce, 1, 1, 0), hello=True))
        self.caps = Capabilities.parse(self.command(2))
        config = self.command(0x0100)
        if len(config) != 32:
            raise ValueError(tr('CONFIG 长度错误'))
        self.config = dict(raw_period_us=struct.unpack_from("<I", config, 4)[0],
                           stale_us=struct.unpack_from("<I", config, 8)[0])
        if not 1000 <= self.config["stale_us"] <= 10_000_000:
            raise ValueError(tr('CONFIG 数据有效期错误'))
        self.refresh_status()
        self.read_calibration()
        # Capability-driven RAW period; no unverified 50k/100k request.
        self.start_streams()
        return self.metadata()

    def refresh_status(self):
        self.status = Status.parse(self.command(3))
        self.remote = self.status.owner == 1
        return self.status

    def read_calibration(self):
        self.calibration = Calibration.parse(self.command(0x0501, b"\0"), self.info, self.caps)
        return self.calibration

    def start_streams(self):
        if self.ads_interval_us is None:
            self.ads_interval_us = 10000
        for payload in (struct.pack("<BBHI", 1, 1, 32, self.caps.raw_period_us),
                        struct.pack("<BBHI", 2, 2, 1, self.ads_interval_us),
                        struct.pack("<BBHI", 3, 0, 1, 100000)):
            self.command(0x0201, payload)
    def set_ads_interval(self, interval_us):
        if self.ads_interval_us != interval_us:
            self.command(0x0201, struct.pack("<BBHI", 2, 2, 1, interval_us))
            self.ads_interval_us = interval_us

    def wait_for_fresh_fast_sample(self, timeout=1.0):
        """Wait for a FAST stream frame received after the current operation began."""
        baseline = self.fast_sample_count
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.poll()
            if self.fast_sample_count > baseline:
                return
        raise TimeoutError(tr('恢复 FAST 电流采样超时；输出保持关闭，请检查数据流或重新连接设备'))

    def zero_current(self, range_id, fast_zero, ads_zero, backup_dir, restore_output=True):
        """Persist a no-load raw-code zero for both ADC paths in one current range."""
        self.require_remote()
        if not self.caps.features & 0x2000:
            raise RuntimeError(tr('电流零点清零需要固件 v0.4.22 或更新版本'))
        if range_id not in range(4):
            raise ValueError(tr('电流量程无效'))
        status = self.refresh_status()
        if status.output != 2 or status.setpoint_uV != 1_000_000 or status.fault_flags or status.range != range_id:
            raise RuntimeError(tr('请先将输出设为 1.00 V 并开启，确认无负载且电流为 0 µA 后再清零'))
        base_blob = bytes.fromhex(self.read_calibration().raw_hex)
        base = self.calibration.revision
        candidate = bytearray(base_blob)
        struct.pack_into('<f', candidate, 52+16*range_id, fast_zero)
        struct.pack_into('<f', candidate, 52+16*(4+range_id), ads_zero)
        if candidate == base_blob:
            return dict(revision=base, changed=False, backup='')
        try:
            backup_path = Path(backup_dir)
            backup_path.mkdir(parents=True, exist_ok=True)
            backup_path = backup_path/f"{self.info.uid}_rev{base}_{time.time_ns()}.json"
            with backup_path.open('x', encoding='utf-8') as file:
                json.dump(dict(self.metadata(), calibration_backup=True), file, ensure_ascii=False, indent=2)
                file.flush()
                os.fsync(file.fileno())
        except OSError as exc:
            raise RuntimeError(tr('保存校准备份失败，尚未清零：{0}', str(exc))) from exc
        payload = struct.pack('<IB3xff', base, range_id, fast_zero, ads_zero)
        # Capture at 1 V, then briefly stop output and streams for the protected flash write.
        self.command(0x0202, b'\0')
        transaction_error = None
        try:
            self.set_output(False)
            reply = self.command(0x0506, payload)
            if len(reply) != 8:
                raise RuntimeError(tr('固件清零应答长度错误'))
            revision, crc = struct.unpack('<II', reply)
            self.read_calibration()
            expected = bytearray(candidate)
            struct.pack_into('<I', expected, 4, revision)
            actual = bytes.fromhex(self.calibration.raw_hex)
            if actual != bytes(expected) or zlib.crc32(actual) != crc:
                raise RuntimeError(tr('电流零点写入后读回校验失败，请重新读取设备校准表'))
        except Exception as exc:
            transaction_error = exc
            raise
        finally:
            restore_error = None
            try:
                self.start_streams()
            except Exception as exc:
                restore_error = tr('恢复数据采样失败：{0}', str(exc))
            if restore_error is None and restore_output:
                try:
                    self.wait_for_fresh_fast_sample()
                except Exception as exc:
                    restore_error = tr('等待新的 FAST 采样失败：{0}', str(exc))
                if restore_error is None:
                    try:
                        self.set_output(True)
                    except Exception as exc:
                        restore_error = tr('恢复 1.00 V 输出失败：{0}', str(exc))
            if restore_error is not None:
                if transaction_error is not None:
                    raise RuntimeError(tr('清零失败：{0}；{1}', str(transaction_error), restore_error)) from transaction_error
                raise RuntimeError(tr('零点写入已验证，但{0}', restore_error))
        self.refresh_status()
        return dict(revision=revision, changed=(revision != base), backup=str(backup_path))
    def write_calibration(self, candidate, expected_base, backup_dir, progress=lambda text: None):
        """Atomic firmware transaction; never enable output or infer success from ACK alone."""
        from .calibration import validate_blob
        self.require_remote()
        validate_blob(candidate, self.info, self.caps)
        validate_blob(expected_base, self.info, self.caps)
        if candidate[4:8] != expected_base[4:8]:
            raise ValueError(tr('校准基础修订不匹配'))
        status = self.refresh_status()
        if status.output != 0 or status.fault_flags:
            raise RuntimeError(tr('请先关闭输出并解除故障，再写入校准'))
        current = bytes.fromhex(self.read_calibration().raw_hex)
        if current != expected_base:
            raise RuntimeError(tr('设备校准表已改变，请重新读取并采点'))
        base = self.calibration.revision
        if base == 0xFFFFFFFF:
            raise ValueError(tr('校准修订号已达到上限'))
        try:
            backup_path = Path(backup_dir)
            backup_path.mkdir(parents=True, exist_ok=True)
            backup_path = backup_path/f"{self.info.uid}_rev{base}_{time.time_ns()}.json"
            with backup_path.open('x', encoding='utf-8') as file:
                json.dump(dict(self.metadata(), calibration_backup=True), file, ensure_ascii=False, indent=2)
                file.flush()
                os.fsync(file.fileno())
        except OSError as exc:
            raise RuntimeError(tr('保存校准备份失败，尚未写入设备：{0}', str(exc))) from exc
        progress(tr('原表已备份：{0}', str(backup_path)))
        self.command(0x0202, b'\0')
        committed = False
        verified = False
        try:
            self.command(0x0505)
            if self.command(0x0502) != struct.pack('<I', base):
                raise RuntimeError(tr('暂存基础修订错误'))
            progress(tr('正在暂存并核对校准表…'))
            crc = zlib.crc32(candidate)
            if self.command(0x0503, candidate) != struct.pack('<I', crc):
                raise RuntimeError(tr('暂存 CRC 不一致'))
            if self.command(0x0501, b'\1') != candidate:
                raise RuntimeError(tr('暂存校准表读回不一致'))
            progress(tr('正在提交并读回验证…'))
            expected = bytearray(candidate)
            struct.pack_into('<I', expected, 4, base+1)
            reply = self.command(0x0504, struct.pack('<II', base, crc))
            committed = True
            if reply != struct.pack('<II', base+1, zlib.crc32(expected)):
                raise RuntimeError(tr('提交应答与预期不一致，请重新连接核对校准表'))
            actual = bytes.fromhex(self.read_calibration().raw_hex)
            if actual != bytes(expected):
                raise RuntimeError(tr('提交后读回不一致，请重新连接核对校准表'))
            self.refresh_status()
            verified = True
            return dict(revision=base+1, backup=str(backup_path), crc32=zlib.crc32(expected))
        finally:
            try:
                if not committed:
                    self.command(0x0505)
                self.start_streams()
            except (OSError, RuntimeError, TimeoutError, ValueError) as exc:
                if verified:
                    raise RuntimeError(tr('校准写入已验证，但恢复采样失败，请重新连接')) from exc

    def metadata(self):
        return dict(info=asdict(self.info), caps=asdict(self.caps),
                    calibration=asdict(self.calibration), config=self.config, demo=self.transport.is_demo,
                    port=self.transport.port, wire_version=1)

    def acquire(self):
        self.command(0x0101)
        self.remote = True
        return self.refresh_status()

    def release(self):
        self.command(0x0104, bytes(4))
        self.command(0x0102)
        self.remote = False
        return self.refresh_status()

    def require_remote(self):
        if not self.remote:
            raise RuntimeError(tr('当前为观察模式，请先点击接管设备'))

    def set_voltage(self, uv):
        self.require_remote()
        c = self.caps
        if not c.voltage_min_uV <= uv <= c.voltage_max_uV or uv % c.voltage_step_uV:
            raise ValueError(tr('目标电压超出设备范围或不符合设定步长'))
        self.command(0x0103, struct.pack("<I", uv))
        return self.refresh_status()

    def lower_battery_voltage(self, uv):
        from .battery import FEATURE_BATTERY
        self.require_remote()
        if not self.caps.features & FEATURE_BATTERY:
            raise RuntimeError('battery capability')
        self.command(0x0704, struct.pack('<I', uv))
        return self.refresh_status()

    def set_range(self, choice):
        self.require_remote()
        if choice not in range(5):
            raise ValueError(tr('未知量程'))
        self.command(0x0105, bytes((bool(choice), choice-1 if choice else 255, 0, 0)))
        return self.refresh_status()

    def set_output(self, on):
        if on:
            self.require_remote()
        self.command(0x0104, bytes((bool(on), 0, 0, 0)))
        return self.refresh_status()

    def heartbeat(self):
        if self.remote and time.monotonic() - self.last_ping >= 0.4:
            self.command(4)

    def start_current_rule(self, voltage_uV, threshold_nA):
        from .current_rule import FEATURE_CURRENT_RULE
        self.require_remote()
        if not self.caps.features & FEATURE_CURRENT_RULE:
            raise RuntimeError('Firmware does not support current cutoff rules')
        self.command(0x0702, struct.pack('<II', voltage_uV, threshold_nA))

    def current_rule_result(self):
        from .current_rule import RuleResult
        return RuleResult.parse(self.command(0x0703))

    def enter_bootloader(self):
        if self.transport.is_demo or not self.caps or not self.caps.features & BOOT_ENTRY_FEATURE:
            raise RuntimeError(tr('当前固件不支持从上位机进入升级模式，请先安装支持此功能的应用固件'))
        status = self.set_output(False)
        if status.output != 0:
            raise RuntimeError(tr('设备尚未确认输出关闭，已取消进入升级模式'))
        self.command(0x0202, b"\0")
        if not self.remote:
            self.acquire()
        self.command(0x0505)  # Discard any uncommitted calibration staging.
        try:
            self.command(BOOT_ENTRY_COMMAND, struct.pack("<I", BOOT_ENTRY_MAGIC))
        finally:
            # The accepted command resets the USB peripheral. Do not send
            # release/stream commands to a port which is changing modes.
            self.remote = False
            self.closed = True
            self.transport.close()

    def close(self):
        """Observer disconnect preserves local output; remote disconnect closes it."""
        errors = []
        if self.closed:
            return errors
        try:
            if self.remote:
                for op, payload in ((0x0104, bytes(4)), (0x0202, b"\0"), (0x0102, b"")):
                    try:
                        self.command(op, payload)
                    except (OSError, RuntimeError, TimeoutError, ValueError) as exc:
                        errors.append(str(exc))
            elif self.info:
                try:
                    self.command(0x0202, b"\0")
                except (OSError, RuntimeError, TimeoutError, ValueError) as exc:
                    errors.append(str(exc))
        finally:
            self.transport.close()
            self.closed = True
        return errors
