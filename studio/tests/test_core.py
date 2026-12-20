import csv
from dataclasses import replace
import json
from pathlib import Path
import struct
import tempfile
import unittest

from power_utrace_studio.models import (Sample, Status, Capabilities, DeviceInfo, Calibration,
    convert, parse_samples, I_VALID, V_VALID, SETTLING, GAP, ADC_ERROR, I_CLIPPED, V_CLIPPED, V_STALE)
from power_utrace_studio.recording import Recorder
from power_utrace_studio.session import DeviceSession, CommandError, BOOT_ENTRY_COMMAND, BOOT_ENTRY_MAGIC
from power_utrace_studio.worker import DeviceWorker, Mailbox
from power_utrace_studio.simulator import SimulatorTransport
from power_utrace_studio.wire import Frame, StreamDecoder, encode_frame, crc16


class BootEntryTransport(SimulatorTransport):
    is_demo = False
    port = "COM_APP"

    def dispatch(self, op, p):
        if op == 2:
            status, payload = super().dispatch(op, p)
            return status, struct.pack('<I', 0x3ff)+payload[4:]
        if op == 0x0505:
            return (0 if self.owner and not self.output and not self.streams else 4), b''
        if op == BOOT_ENTRY_COMMAND:
            return (0 if self.owner and not self.output and not self.streams
                    and p == struct.pack('<I', BOOT_ENTRY_MAGIC) else 4), b''
        return super().dispatch(op, p)


class ZeroCurrentGuardTransport(SimulatorTransport):
    def __init__(self):
        super().__init__()
        self.reject_zero = False

    def dispatch(self, op, payload):
        if op == 0x0506:
            if self.streams or self.output:
                return 9, b''  # Mirrors firmware Flash write protection.
            if self.reject_zero:
                return 9, b''
        return super().dispatch(op, payload)


class ZeroRestoreGuardTransport(SimulatorTransport):
    """Model firmware range/output interlocks and require a post-resume FAST frame."""
    def __init__(self):
        super().__init__()
        self.fast_after_resume = False

    def dispatch(self, op, payload):
        if op == 0x0202 and payload == b'\0':
            self.fast_after_resume = False
        if op == 0x0105 and self.output:
            return 4, b''
        if op == 0x0104 and payload[:1] == b'\1' and not self.fast_after_resume:
            return 4, b''
        return super().dispatch(op, payload)

    def data(self, stream, opcode, payload):
        if stream == 1 and opcode == 0x8001:
            self.fast_after_resume = True
        return super().data(stream, opcode, payload)


class CoreTests(unittest.TestCase):
    def setUp(self):
        self.transport = SimulatorTransport()
        self.session = DeviceSession(self.transport, timeout=0.015)
        self.session.connect()

    def tearDown(self):
        self.session.close()

    def test_connect_subscribes_without_taking_control_or_enabling_output(self):
        self.assertEqual(self.session.info.firmware, "0.4.1")
        self.assertEqual(self.session.status.output, 0)
        self.assertEqual(self.transport.owner, 0)
        ops = [f.opcode for f in self.transport.requests]
        self.assertNotIn(0x0101, ops)
        self.assertNotIn(0x0104, ops)
        self.assertEqual(set(self.transport.streams), {1, 2, 3})
        self.assertEqual(self.session.ads_interval_us, 10000)

    def test_current_zero_updates_only_selected_raw_zeros_and_backs_up_first(self):
        self.session.acquire()
        range_id = self.session.refresh_status().range
        self.session.set_range(range_id + 1)
        self.session.set_output(True)
        range_id = self.session.refresh_status().range
        before = bytes.fromhex(self.session.calibration.raw_hex)
        with tempfile.TemporaryDirectory() as tmp:
            result = self.session.zero_current(range_id, 251.25, -2.5, tmp)
            backup = list(Path(tmp).glob('*.json'))
            self.assertEqual(len(backup), 1)
            saved = json.loads(backup[0].read_text(encoding='utf-8'))
            self.assertTrue(saved['calibration_backup'])
        after = bytes.fromhex(self.session.calibration.raw_hex)
        self.assertEqual(result['revision'], 1)
        self.assertTrue(result['changed'])
        self.assertEqual(struct.unpack_from('<f', after, 52+16*range_id)[0], 251.25)
        self.assertEqual(struct.unpack_from('<f', after, 52+16*(4+range_id))[0], -2.5)
        for i in range(10):
            zero_offset = 52+16*i
            if i not in (range_id, 4+range_id):
                self.assertEqual(after[zero_offset:zero_offset+4], before[zero_offset:zero_offset+4])
            gain_offset = zero_offset+4
            self.assertEqual(after[gain_offset:gain_offset+12], before[gain_offset:gain_offset+12])
        self.assertEqual(after[:4], before[:4])
        self.assertEqual(after[8:48], before[8:48])
        self.assertEqual(self.session.refresh_status().output, 2)
        self.assertEqual(self.session.refresh_status().setpoint_uV, 1_000_000)

    def test_current_zero_stops_streams_before_flash_write_and_resumes_afterward(self):
        transport = ZeroRestoreGuardTransport()
        session = DeviceSession(transport, timeout=0.015)
        try:
            session.connect()
            session.acquire()
            range_id = session.refresh_status().range
            session.set_range(range_id + 1)
            session.wait_for_fresh_fast_sample()
            session.set_output(True)
            range_id = session.refresh_status().range
            session.set_ads_interval(30000)
            with tempfile.TemporaryDirectory() as tmp:
                result = session.zero_current(range_id, 251.25, -2.5, tmp)
            self.assertTrue(result['changed'])
            self.assertEqual(set(transport.streams), {1, 2, 3})
            self.assertEqual(transport.streams[2][2], 30000)
            self.assertEqual(session.ads_interval_us, 30000)
            ops = [frame.opcode for frame in transport.requests]
            zero_index = ops.index(0x0506)
            stop_stream_index = max(i for i, op in enumerate(ops[:zero_index]) if op == 0x0202)
            off_index = max(i for i, op in enumerate(ops[:zero_index]) if op == 0x0104)
            self.assertLess(stop_stream_index, off_index)
            self.assertLess(off_index, zero_index)
            self.assertEqual(ops[zero_index + 1], 0x0501)
            self.assertEqual(transport.output, 2)
            self.assertEqual(set(transport.streams), {1, 2, 3})
        finally:
            session.close()

    def test_current_zero_resumes_streams_when_flash_write_fails(self):
        transport = ZeroCurrentGuardTransport()
        session = DeviceSession(transport, timeout=0.015)
        try:
            session.connect()
            session.acquire()
            range_id = session.refresh_status().range
            session.set_range(range_id + 1)
            session.set_output(True)
            transport.reject_zero = True
            with tempfile.TemporaryDirectory() as tmp:
                with self.assertRaises(CommandError):
                    session.zero_current(session.refresh_status().range, 251.25, -2.5, tmp)
            self.assertEqual(set(transport.streams), {1, 2, 3})
            self.assertEqual(transport.output, 2)
        finally:
            session.close()
    def test_current_zero_requires_one_volt_output_before_creating_backup(self):
        self.session.acquire()
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(RuntimeError, '1.00 V'):
                self.session.zero_current(self.session.refresh_status().range, 251.25, -2.5, tmp)
            self.assertEqual(list(Path(tmp).glob('*.json')), [])

    def test_auto_range_restore_waits_for_fresh_fast_sample_before_reenabling_output(self):
        transport = ZeroRestoreGuardTransport()
        session = DeviceSession(transport, timeout=0.015)
        mailbox = Mailbox()
        worker = DeviceWorker('DEMO', mailbox)
        try:
            session.connect()
            session.acquire()
            range_id = session.refresh_status().range
            session.set_range(range_id + 1)
            session.wait_for_fresh_fast_sample()
            session.set_output(True)
            with tempfile.TemporaryDirectory() as tmp:
                session.zero_current(range_id, 251.25, -2.5, tmp, restore_output=False)
            self.assertEqual(session.refresh_status().output, 0)
            worker.session = session
            worker.zero_restore_auto = True
            worker.zero_restore_output = True
            worker._restore_zero_auto_range()
            status = session.refresh_status()
            self.assertEqual(status.output, 2)
            self.assertEqual(status.setpoint_uV, 1_000_000)
            self.assertEqual(status.range_mode, 0)
            self.assertFalse(worker.zero_restore_auto)
            self.assertNotIn('zero_event', mailbox.drain())
        finally:
            session.close()

    def test_explicit_output_off_during_zero_restore_is_not_undone(self):
        transport = ZeroRestoreGuardTransport()
        session = DeviceSession(transport, timeout=0.015)
        worker = DeviceWorker('DEMO', Mailbox())
        try:
            session.connect()
            session.acquire()
            session.set_range(session.refresh_status().range + 1)
            session.wait_for_fresh_fast_sample()
            session.set_output(True)
            worker.session = session
            worker.capture_mode = 'current_zero'
            worker.zero_restore_auto = True
            worker.zero_restore_output = True
            self.assertTrue(worker.submit('off'))
            self.assertFalse(worker.zero_restore_output)
            worker._restore_zero_auto_range()
            status = session.refresh_status()
            self.assertEqual(status.output, 0)
            self.assertEqual(status.range_mode, 0)
        finally:
            session.close()

    def test_boot_entry_closes_output_stops_streams_and_never_sends_to_resetting_port(self):
        transport = BootEntryTransport()
        s = DeviceSession(transport)
        s.connect()
        transport.output = 2  # Output controlled locally before the operation.
        s.enter_bootloader()
        self.assertEqual(transport.output, 0)
        self.assertFalse(transport.streams)
        self.assertTrue(s.closed)
        self.assertTrue(transport.closed)
        ops = [f.opcode for f in transport.requests]
        self.assertLess(ops.index(0x0104), ops.index(0x0202))
        self.assertEqual(ops[-1], BOOT_ENTRY_COMMAND)
        self.assertEqual(transport.requests[-1].payload, struct.pack('<I', BOOT_ENTRY_MAGIC))
        before = list(transport.requests)
        s.close()
        self.assertEqual(list(transport.requests), before)

    def test_boot_entry_rejects_demo_old_firmware_and_unconfirmed_output_off(self):
        with self.assertRaisesRegex(RuntimeError, '不支持'):
            self.session.enter_bootloader()
        transport = BootEntryTransport()
        s = DeviceSession(transport)
        try:
            s.connect()
            s.caps = replace(s.caps, features=0x1ff)
            before = list(transport.requests)
            with self.assertRaisesRegex(RuntimeError, '不支持'):
                s.enter_bootloader()
            self.assertEqual(before, list(transport.requests))
            s.caps = replace(s.caps, features=0x3ff)
            original = transport.dispatch
            def refuse_off(op, payload):
                if op == 0x0104:
                    return 0, bytes(12)  # Claimed ACK without actually closing output.
                return original(op, payload)
            transport.dispatch = refuse_off
            transport.output = 2
            with self.assertRaisesRegex(RuntimeError, '尚未确认输出关闭'):
                s.enter_bootloader()
            self.assertNotIn(BOOT_ENTRY_COMMAND, [f.opcode for f in transport.requests])
        finally:
            s.close()

    def test_lost_response_retries_identical_sequence_without_second_voltage_change(self):
        self.session.acquire()
        before = self.transport.config_rev
        self.transport.drop_next_response = True
        status = self.session.set_voltage(3300000)
        self.assertEqual(status.setpoint_uV, 3300000)
        self.assertEqual(self.transport.config_rev, before+1)
        attempts = [f for f in self.transport.requests if f.opcode == 0x0103]
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0], attempts[1])

    def test_error_response_consumes_sequence_but_does_not_change_voltage(self):
        before = self.session.seq
        with self.assertRaises(CommandError) as exc:
            self.session.command(0x0103, struct.pack("<I", 3300000))
        self.assertEqual(exc.exception.status, 6)
        self.assertEqual(self.session.seq, before+1)
        self.assertEqual(self.session.refresh_status().setpoint_uV, 1000000)

    def test_control_and_voltage_limits_and_release_shutdown(self):
        with self.assertRaises(RuntimeError):
            self.session.set_output(True)
        self.session.acquire()
        for uv in (999999, 4505000, 3300001):
            with self.assertRaises(ValueError):
                self.session.set_voltage(uv)
        self.session.set_voltage(3300000)
        self.session.set_range(3)
        self.session.set_output(True)
        self.assertEqual(self.transport.output, 2)
        self.session.release()
        self.assertEqual((self.transport.output, self.transport.owner), (0, 0))

    def test_observer_disconnect_preserves_locally_enabled_output(self):
        self.transport.output, self.transport.owner = 2, 0
        self.session.close()
        self.assertEqual(self.transport.output, 2)

    def test_remote_disconnect_closes_output_and_releases_owner(self):
        self.session.acquire()
        self.session.set_output(True)
        self.session.close()
        self.assertEqual((self.transport.output, self.transport.owner), (0, 0))

    def test_watchdog_does_not_silently_reacquire_or_restart(self):
        clock = [0.0]
        transport = SimulatorTransport(clock=lambda: clock[0])
        s = DeviceSession(transport)
        try:
            s.connect()
            s.acquire()
            s.set_output(True)
            clock[0] = 4.0
            transport.generate()
            status = s.refresh_status()
            self.assertEqual((status.output, status.owner), (0, 0))
            self.assertTrue(status.fault_flags & 16)
            self.assertFalse(s.remote)
            with self.assertRaises(RuntimeError):
                s.set_output(True)
        finally:
            s.close()

    def test_large_integer_timestamps_and_split_frame_recovery(self):
        ti = 2**56+123
        p = struct.pack("<HHIIQQIHHBB", 1, 1, 7, 0, 2**55+1, ti, 1000, 800, 2048, 2, 3)
        frame = Frame(3, 0x8001, 77, 65535, p)
        wire = encode_frame(frame)
        decoder = StreamDecoder()
        self.assertEqual(decoder.feed(wire[:7]), [])
        self.assertEqual(decoder.feed(wire[7:]), [frame])
        sample = parse_samples(frame, self.session.calibration, self.session.caps)[0]
        self.assertEqual(sample.t_us, ti)
        self.assertEqual(sample.index, 2**55+1)
        self.assertFalse(sample.valid_i)
        self.assertTrue(sample.estimated_i)

    def test_crc_and_bad_packet_resynchronization(self):
        self.assertEqual(crc16(b"123456789"), 0x29B1)
        frame = Frame(1, 4, 12, 9)
        decoder = StreamDecoder()
        self.assertEqual(decoder.feed(b"\x02\x01\0" + encode_frame(frame)), [frame])
        self.assertEqual(decoder.bad_frames, 1)
        decoder.feed(b"\x01"*2000+b"\0")
        self.assertEqual(decoder.oversize_frames, 1)

    def test_wrong_session_data_is_ignored(self):
        captured = []
        self.session.on_frame = captured.append
        self.transport.queue.append(encode_frame(Frame(3, 0x8003, self.session.nonce ^ 1, 0, self.transport.summary())))
        self.session.poll()
        self.assertEqual(captured, [])

    def test_nominal_all_ranges_and_sources_never_marked_valid(self):
        for source in (1, 2):
            for r in range(4):
                s = Sample(100000, 100000, None, source, r, 500, 100, 3 if source == 1 else 512, 1, 0)
                convert(s, self.session.calibration, self.session.caps)
                self.assertTrue(s.estimated_i)
                self.assertTrue(s.estimated_v)
                self.assertFalse(s.valid_i or s.valid_v)

    def test_invalid_current_is_blank_not_zero(self):
        for flag in (SETTLING, GAP, ADC_ERROR, I_CLIPPED):
            sample = Sample(10, 10, 1, 1, 2, 800, 2000, 3 | flag, 1, 0)
            convert(sample, self.session.calibration, self.session.caps)
            self.assertIsNone(sample.current_nA)
            self.assertIsNone(sample.power_nW)

    def test_invalid_voltage_blocks_power_but_not_independent_current(self):
        for flag in (V_CLIPPED, V_STALE):
            sample = Sample(10, 10, 1, 1, 2, 800, 2000, 3 | flag, 1, 0)
            convert(sample, self.session.calibration, self.session.caps)
            self.assertIsNone(sample.voltage_uV)
            self.assertIsNotNone(sample.current_nA)
            self.assertIsNone(sample.power_nW)

    def test_ads_independent_timestamps_can_have_newer_voltage(self):
        sample = Sample(100000, 130000, None, 2, 2, 1200, 13200, 512, 1, 0)
        convert(sample, self.session.calibration, self.session.caps)
        self.assertEqual(sample.current_nA, 3000000)
        self.assertEqual(sample.voltage_uV, 3300000)
        old = Sample(100000, 250001, None, 2, 2, 1200, 13200, 512, 1, 0)
        convert(old, self.session.calibration, self.session.caps)
        self.assertIsNone(old.power_nW)

    def test_unknown_adc_configuration_does_not_apply_nominal_gain(self):
        caps = replace(self.session.caps, fast_config=123)
        sample = Sample(10, 10, 1, 1, 2, 800, 2000, 3, 1, 0)
        convert(sample, None, caps)
        self.assertIsNone(sample.current_nA)

    def test_calibrated_results_are_preserved_and_snapshot_uid_checked(self):
        blob = bytearray(self.transport.calibration_blob())
        struct.pack_into("<I", blob, 4, 1)
        struct.pack_into("<I", blob, 36, 1)
        for i in range(10):
            blob[48+16*i+3] = 1
        cal = Calibration.parse(blob, self.session.info, self.session.caps)
        sample = Sample(10, 10, None, 2, 2, 1200, 13200, 3, 1, 1)
        convert(sample, cal, self.session.caps, 1234567, 3210000)
        self.assertEqual(sample.current_nA, 1234567)
        self.assertEqual(sample.voltage_uV, 3210000)
        self.assertTrue(sample.valid_i and sample.valid_v)
        self.assertFalse(sample.estimated)
        blob[16] ^= 1
        with self.assertRaises(ValueError):
            Calibration.parse(blob, self.session.info, self.session.caps)

    def test_malformed_data_rejected_before_export(self):
        for payload in (b"", b"\0"*32, struct.pack("<HHIIQQI", 1, 128, 1, 0, 0, 0, 1000)):
            with self.assertRaises(ValueError):
                parse_samples(Frame(3, 0x8001, 1, 1, payload), None, self.session.caps)

    def test_csv_keeps_raw_invalid_rows_and_separate_estimates(self):
        good = convert(Sample(1000, 1000, 1, 1, 2, 800, 2000, 3, 1, 0), self.session.calibration, self.session.caps)
        bad = convert(Sample(2000, 2000, 2, 1, 2, 800, 2000, 3 | GAP, 1, 0), self.session.calibration, self.session.caps)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"capture.csv"
            rec = Recorder(path, self.session.metadata())
            rec.samples([good, bad])
            rec.event("INFO", "test event")
            rec.close()
            with path.open(encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 2)
            self.assertEqual(rows[0]["current_A"], "")
            self.assertNotEqual(rows[0]["estimated_current_A"], "")
            self.assertEqual(rows[1]["estimated_current_A"], "")
            self.assertEqual(rows[1]["raw_i"], "800")
            self.assertEqual(rows[0]["valid_i"], "0")
            meta = json.loads(path.with_suffix(".meta.json").read_text(encoding="utf-8"))
            self.assertEqual(meta["state"], "complete")
            self.assertTrue(meta["demo"])
            self.assertEqual(meta["rows"], 2)
            with self.assertRaises(FileExistsError):
                Recorder(path, {})


if __name__ == "__main__":
    unittest.main(verbosity=2)
