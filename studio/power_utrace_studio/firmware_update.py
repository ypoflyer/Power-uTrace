"""USB CDC transport for the STM32F103 USB bootloader protocol."""
from .i18n import tr
import struct
import time
import zlib


SOF = b"\xA5\x5A"
VERSION = 1
CHUNK_SIZE = 48
MAX_PAYLOAD = 54
EXPECTED_APP_BASE = 0x08003000
EXPECTED_CALIBRATION_BASE = 0x0800FC00
EXPECTED_IMAGE_SIZE = EXPECTED_CALIBRATION_BASE - EXPECTED_APP_BASE - 8


def crc16(data):
    value = 0xFFFF
    for byte in data:
        value ^= byte << 8
        for _ in range(8):
            value = ((value << 1) ^ 0x1021) & 0xFFFF if value & 0x8000 else (value << 1) & 0xFFFF
    return value


def encode_frame(command, sequence, payload=b""):
    if len(payload) > MAX_PAYLOAD:
        raise ValueError("Bootloader payload too long")
    body = SOF + bytes((VERSION, command)) + struct.pack("<HH", sequence, len(payload)) + payload
    return body + struct.pack("<H", crc16(body))


class BootloaderClient:
    def __init__(self, port, progress=None, serial_factory=None):
        self.port_name = port
        self.progress = progress or (lambda sent, total, message: None)
        if serial_factory is None:
            import serial
            serial_factory = serial.Serial
        self.port = serial_factory(port, 115200, timeout=0.05, write_timeout=2)
        self.sequence = 0

    def close(self):
        self.port.close()

    def _reply(self, expected_command, expected_sequence, timeout):
        deadline = time.monotonic() + timeout
        data = bytearray()
        while time.monotonic() < deadline:
            waiting = getattr(self.port, "in_waiting", 0)
            data.extend(self.port.read(max(1, min(256, waiting))))
            while len(data) >= 10:
                start = data.find(SOF)
                if start < 0:
                    data[:] = data[-1:] if data.endswith(SOF[:1]) else b""
                    break
                if start:
                    del data[:start]
                if len(data) < 8:
                    break
                length = struct.unpack_from("<H", data, 6)[0]
                total = 10 + length
                if length > MAX_PAYLOAD:
                    del data[0]
                    continue
                if len(data) < total:
                    break
                packet = bytes(data[:total])
                if struct.unpack_from("<H", packet, total - 2)[0] != crc16(packet[:-2]):
                    del data[0]
                    continue
                del data[:total]
                if (packet[2] != VERSION or packet[3] != (expected_command | 0x80) or
                        struct.unpack_from("<H", packet, 4)[0] != expected_sequence):
                    continue
                payload = packet[8:-2]
                if not payload or payload[0] != 0:
                    code = payload[0] if payload else -1
                    raise RuntimeError(tr('引导程序拒绝命令 0x{0}（状态 {1}）', f'{packet[3] & 127:02X}', str(code)))
                return payload[1:]
            time.sleep(0.002)
        raise TimeoutError(tr('引导程序无响应。请检查设备是否处于 USB 引导模式并重新选择端口。'))

    def request(self, command, payload=b"", timeout=2):
        sequence = self.sequence
        packet = encode_frame(command, sequence, payload)
        attempts = 3 if command == 0x01 else 1
        for attempt in range(attempts):
            if self.port.write(packet) != len(packet):
                raise OSError(tr('升级命令串口写入不完整'))
            flush = getattr(self.port, "flush", None)
            if flush:
                flush()
            try:
                reply = self._reply(command, sequence, timeout)
                self.sequence = (sequence + 1) & 0xFFFF
                return reply
            except TimeoutError:
                if attempt + 1 == attempts:
                    raise
        raise TimeoutError("Bootloader timeout")

    @staticmethod
    def validate_info(info):
        if len(info) != 14:
            raise RuntimeError(tr('引导程序信息格式错误'))
        protocol, app_valid = info[0], info[1]
        max_image, app_base, calibration_base = struct.unpack_from("<III", info, 2)
        if (protocol != VERSION or max_image != EXPECTED_IMAGE_SIZE or
                app_base != EXPECTED_APP_BASE or calibration_base != EXPECTED_CALIBRATION_BASE):
            raise RuntimeError(tr('端口没有响应兼容的 Power-uTrace 引导程序（Flash 布局不匹配）'))
        return app_valid, max_image, app_base, calibration_base

    @staticmethod
    def validate_image(image):
        if not image:
            raise ValueError(tr('固件文件为空'))
        if len(image) < 8:
            raise ValueError(tr('文件过短，不像 STM32 应用镜像'))
        stack, reset = struct.unpack_from("<II", image)
        if not 0x20000000 < stack <= 0x20005000 or stack % 8 or not reset & 1:
            raise ValueError(tr('镜像向量表无效（栈地址或 Thumb 复位向量错误）'))
        return stack, reset

    def update(self, image):
        self.validate_image(image)
        info = self.request(0x01)
        app_valid, max_image, app_base, calibration_base = self.validate_info(info)
        if len(image) > max_image:
            raise ValueError(tr('固件超过应用槽容量：{0} > {1} 字节', str(len(image)), str(max_image)))
        _, reset = self.validate_image(image)
        reset_address = reset & ~1
        if not app_base <= reset_address < app_base + len(image):
            raise ValueError(tr('固件复位向量不在应用槽内（应用基址 0x{0}）', f'{app_base:08X}'))
        image = image.ljust(max_image, b"\xFF")
        checksum = zlib.crc32(image) & 0xFFFFFFFF
        self.progress(0, len(image), tr('已识别 USB 引导程序；当前应用{0}，准备擦除应用区', tr('有效') if app_valid else tr('无效')))
        self.request(0x10, struct.pack("<II", len(image), checksum), timeout=4)
        self.progress(0, len(image), tr('应用区已擦除，正在传输…'))
        for offset in range(0, len(image), CHUNK_SIZE):
            chunk = image[offset:offset + CHUNK_SIZE]
            response = self.request(0x11, struct.pack("<I", offset) + chunk, timeout=2)
            if len(response) < 4 or struct.unpack_from("<I", response)[0] != offset + len(chunk):
                raise RuntimeError(tr('引导程序返回的传输位置不匹配'))
            self.progress(offset + len(chunk), len(image), tr('正在传输并逐块校验…'))
        self.request(0x12, timeout=5)
        self.progress(len(image), len(image), tr('镜像 CRC 校验通过，正在请求设备重启…'))
        packet = encode_frame(0x13, self.sequence)
        if self.port.write(packet) != len(packet):
            raise OSError(tr('重启命令串口写入不完整'))
        flush = getattr(self.port, "flush", None)
        if flush:
            flush()
        self.sequence = (self.sequence + 1) & 0xFFFF
        return dict(size=len(image), crc32=checksum, app_base=app_base, calibration_base=calibration_base)


def wait_for_bootloader(application_port, previous_ports, timeout=12):
    """Probe only the resetting board's port or newly enumerated candidates.

    Never erase here, and never select another board that was already present.
    """
    from .session import discover_ports
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        compatible = []
        for item in discover_ports():
            port = item["port"]
            if not item.get("bootloader_candidate") or (port != application_port and port in previous_ports):
                continue
            client = None
            try:
                client = BootloaderClient(port)
                client.validate_info(client.request(0x01, timeout=0.15))
                compatible.append(port)
            except (OSError, RuntimeError, ValueError, TimeoutError):
                pass  # Enumeration and driver readiness can lag USB reset.
            finally:
                if client:
                    client.close()
        if len(compatible) > 1:
            raise RuntimeError(tr('发现多个新的引导端口，请刷新列表后手动选择本设备'))
        if compatible:
            return compatible[0]
        time.sleep(0.15)
    raise TimeoutError(tr('未检测到兼容的引导端口，请保持供电并刷新端口列表'))
