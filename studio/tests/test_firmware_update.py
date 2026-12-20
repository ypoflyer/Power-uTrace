import struct
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import zlib

from power_utrace_studio.firmware_update import (BootloaderClient, EXPECTED_APP_BASE,
    EXPECTED_CALIBRATION_BASE, EXPECTED_IMAGE_SIZE, crc16, wait_for_bootloader)
from power_utrace_studio.session import discover_ports


class FakeBootloaderPort:
    def __init__(self, *args, **kwargs):
        self.incoming = bytearray()
        self.writes = []
        self.image = bytearray()
        self.max_image = EXPECTED_IMAGE_SIZE
        self.closed = False

    @property
    def in_waiting(self):
        return len(self.incoming)

    def read(self, count):
        data = self.incoming[:count]
        del self.incoming[:count]
        return bytes(data)

    def write(self, data):
        self.writes.append(bytes(data))
        self.assert_request(data)
        command, sequence = data[3], struct.unpack_from("<H", data, 4)[0]
        payload = data[8:-2]
        extra = b""
        status = 0
        if command == 0x01:
            extra = bytes((1, 0))+struct.pack("<III", self.max_image, EXPECTED_APP_BASE, EXPECTED_CALIBRATION_BASE)
        elif command == 0x10:
            size, crc = struct.unpack("<II", payload)
            if size != self.max_image:
                status = 2
            self.expected_crc = crc
            self.image = bytearray()
        elif command == 0x11:
            offset = struct.unpack_from("<I", payload)[0]
            chunk = payload[4:]
            if offset != len(self.image):
                status = 3
            else:
                self.image.extend(chunk)
                extra = struct.pack("<I", len(self.image))
        elif command == 0x12:
            if len(self.image) != self.max_image or zlib.crc32(self.image) & 0xFFFFFFFF != self.expected_crc:
                status = 4
        self.incoming.extend(self.reply(command | 0x80, sequence, bytes((status,))+extra))
        return len(data)

    @staticmethod
    def assert_request(data):
        if data[:2] != b"\xA5\x5A" or struct.unpack_from("<H", data, -2)[0] != crc16(data[:-2]):
            raise AssertionError("bad request frame")
        if len(data) != 10 + struct.unpack_from("<H", data, 6)[0]:
            raise AssertionError("bad request length")

    @staticmethod
    def reply(command, sequence, payload):
        body = b"\xA5\x5A\x01"+bytes((command,))+struct.pack("<HH", sequence, len(payload))+payload
        return body+struct.pack("<H", crc16(body))

    def flush(self):
        pass

    def close(self):
        self.closed = True


class FirmwareUpdateTests(unittest.TestCase):
    def test_boot_discovery_handles_port_change_without_probing_other_existing_boards(self):
        port = FakeBootloaderPort()
        items = [dict(port='COM_OTHER', bootloader_candidate=True),
                 dict(port='COM_NEW', bootloader_candidate=True)]
        with patch('power_utrace_studio.session.discover_ports', return_value=items), \
             patch('serial.Serial', return_value=port) as serial_open:
            self.assertEqual(wait_for_bootloader('COM_APP', {'COM_APP', 'COM_OTHER'}, timeout=0.5), 'COM_NEW')
        self.assertEqual(serial_open.call_args.args[0], 'COM_NEW')
        self.assertEqual([p[3] for p in port.writes], [1])
        self.assertTrue(port.closed)

    def test_boot_discovery_accepts_same_port_and_rejects_ambiguous_new_ports(self):
        for names in (['COM_APP'], ['COM_NEW1', 'COM_NEW2']):
            with self.subTest(names=names), \
                 patch('power_utrace_studio.session.discover_ports', return_value=[
                     dict(port=p, bootloader_candidate=True) for p in names]), \
                 patch('serial.Serial', side_effect=lambda *a, **k: FakeBootloaderPort()):
                if len(names) == 1:
                    self.assertEqual(wait_for_bootloader('COM_APP', {'COM_APP'}, timeout=0.5), 'COM_APP')
                else:
                    with self.assertRaisesRegex(RuntimeError, '多个'):
                        wait_for_bootloader('COM_APP', {'COM_APP'}, timeout=0.5)

    def test_boot_discovery_timeout_does_not_claim_readiness(self):
        with patch('power_utrace_studio.session.discover_ports', return_value=[]):
            with self.assertRaises(TimeoutError):
                wait_for_bootloader('COM_APP', {'COM_APP'}, timeout=0.01)

    def image(self, length=300):
        data = bytearray((n*13) & 0xFF for n in range(length))
        struct.pack_into("<II", data, 0, 0x20004000, 0x08003101)
        return bytes(data)

    def test_update_pads_to_device_slot_checks_crc_and_reports_progress(self):
        port = FakeBootloaderPort()
        progress = []
        client = BootloaderClient("COM9", lambda *item: progress.append(item), lambda *a, **k: port)
        result = client.update(self.image())
        self.assertEqual(result["size"], EXPECTED_IMAGE_SIZE)
        self.assertEqual(result["app_base"], EXPECTED_APP_BASE)
        self.assertEqual(len(port.image), EXPECTED_IMAGE_SIZE)
        self.assertEqual(zlib.crc32(port.image) & 0xFFFFFFFF, result["crc32"])
        self.assertTrue(any(sent == total for sent, total, _ in progress))
        self.assertEqual([data[3] for data in port.writes][-2:], [0x12, 0x13])

    def test_invalid_vector_and_wrong_slot_are_rejected_before_erase(self):
        port = FakeBootloaderPort()
        client = BootloaderClient("COM9", serial_factory=lambda *a, **k: port)
        bad = bytearray(self.image())
        struct.pack_into("<I", bad, 4, 0x08001001)
        with self.assertRaisesRegex(ValueError, "复位向量不在应用槽"):
            client.update(bytes(bad))
        self.assertEqual([data[3] for data in port.writes], [0x01])
        with self.assertRaisesRegex(ValueError, "超过应用槽容量"):
            client.update(self.image(EXPECTED_IMAGE_SIZE+1))
        self.assertEqual([data[3] for data in port.writes].count(0x10), 0)

    def test_vector_beyond_actual_image_is_rejected_before_erase(self):
        port = FakeBootloaderPort()
        client = BootloaderClient("COM9", serial_factory=lambda *a, **k: port)
        bad = bytearray(self.image())
        struct.pack_into("<I", bad, 4, EXPECTED_APP_BASE + 501)
        with self.assertRaisesRegex(ValueError, "复位向量不在应用槽"):
            client.update(bytes(bad))
        self.assertEqual([data[3] for data in port.writes], [0x01])

    def test_mismatched_layout_and_partial_write_never_erase(self):
        port = FakeBootloaderPort()
        port.max_image -= 1024
        client = BootloaderClient("COM9", serial_factory=lambda *a, **k: port)
        with self.assertRaisesRegex(RuntimeError, "Flash 布局不匹配"):
            client.update(self.image())
        self.assertEqual([data[3] for data in port.writes], [0x01])
        port.write = lambda data: len(data)-1
        with self.assertRaisesRegex(OSError, "写入不完整"):
            client.request(0x01)

    def test_wrong_command_corrupt_crc_and_fragmented_header_resynchronize(self):
        port = FakeBootloaderPort()
        response = port.reply(0x81, 0, bytes((0,))+b"accepted")
        corrupt = bytearray(response);corrupt[-1] ^= 1
        stream = bytearray(port.reply(0x92, 0, bytes((0,))) + corrupt + b"noise" + response)
        port.read = lambda count: bytes([stream.pop(0)]) if stream else b""
        client = BootloaderClient("COM9", serial_factory=lambda *a, **k: port)
        self.assertEqual(client._reply(0x01, 0, 0.5), b"accepted")

    def test_transfer_or_crc_failure_never_sends_reset(self):
        for failed_command in (0x11, 0x12):
            with self.subTest(command=failed_command):
                port = FakeBootloaderPort()
                original_write = port.write
                def reject(data):
                    count = original_write(data)
                    if data[3] == failed_command:
                        port.incoming.clear()
                        port.incoming.extend(port.reply(data[3] | 0x80,
                            struct.unpack_from('<H', data, 4)[0], bytes((4,))))
                    return count
                port.write = reject
                client = BootloaderClient("COM9", serial_factory=lambda *a, **k: port)
                with self.assertRaises(RuntimeError):
                    client.update(self.image())
                self.assertFalse(any(data[3] == 0x13 for data in port.writes))

    def test_flash_commands_are_not_replayed_after_lost_ack(self):
        port = FakeBootloaderPort()
        port.write = lambda data: port.writes.append(bytes(data)) or len(data)
        client = BootloaderClient("COM9", serial_factory=lambda *a, **k: port)
        with self.assertRaises(TimeoutError):
            client.request(0x11, bytes(8), timeout=0.01)
        self.assertEqual(len(port.writes), 1)

    def test_windows_generic_cdc_name_still_offers_board_for_bootloader_handshake(self):
        device = SimpleNamespace(device="COM9", description="USB Serial Device (COM9)", product=None,
                                 vid=0xCAFE, pid=0x4001)
        with patch("serial.tools.list_ports.comports", return_value=[device]):
            ports = discover_ports()
        self.assertEqual(len(ports), 1)
        self.assertTrue(ports[0]["bootloader_candidate"])
        self.assertFalse(ports[0]["bootloader"])


if __name__ == "__main__":
    unittest.main()
