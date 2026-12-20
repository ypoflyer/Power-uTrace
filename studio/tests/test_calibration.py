from dataclasses import replace
import json
from pathlib import Path
import struct
import tempfile
import unittest

from power_utrace_studio.calibration import (CalibrationPoint, RawCapture, build_candidate, build_selfload_candidate,
    validate_blob, NOMINAL, CalibrationFitError, project_document)
from power_utrace_studio.models import Sample, I_CLIPPED, ADC_ERROR, V_STALE, FULL_SCALES
from power_utrace_studio.session import DeviceSession, CommandError
from power_utrace_studio.simulator import SimulatorTransport


def voltage_points(revision=0):
    return [CalibrationPoint(2, 3, v, v, v/NOMINAL[8]+2, v/NOMINAL[9]-3,
            .3, .4, 2000, 20, 2500, i+1, revision) for i, v in enumerate((1e6, 3e6, 4.5e6))]


def residual_screenshot_points():
    rows = [(998600,614.6369,3994,1.189,.485,1994,17),
            (1999200,1231.7179,7994.375,2.027,.484,1992,16),
            (2997600,1848.5171,11996.6471,2.950,.478,1994,17),
            (2997600,2463.9237,15987,3.886,5.099,2006,17),
            (3998100,2464.2137,15989.2941,3.881,.456,1979,17),
            (4500000,2773.3323,17992.5882,4.506,.492,1995,17)]
    return [CalibrationPoint(2,0,v,v,f,a,sf,sa,nf,na,2500,i+1,0)
            for i,(v,f,a,sf,sa,nf,na) in enumerate(rows)]


def noisy_current_points():
    # First point is the user's screenshot; second is synthetic, with nominal
    # slope, to isolate the stability check from reference/fit errors.
    p = CalibrationPoint(1, 0, 10000, 1e6, 312.3239, 426.1765,
                         19.146, 14.009, 2004, 17, 2500, 1, 0)
    return [p, replace(p, reference=20000, raw_fast=p.raw_fast+10000/NOMINAL[0],
                       raw_ads=p.raw_ads+10000/NOMINAL[4])]


class CalibrationTests(unittest.TestCase):
    def setUp(self):
        self.transport = SimulatorTransport()
        self.session = DeviceSession(self.transport, timeout=.015)
        self.session.connect()
        self.base = bytes.fromhex(self.session.calibration.raw_hex)

    def tearDown(self):
        self.session.close()

    def candidate(self, points=None, conductance=0, offset=0, confirmed=False):
        return build_candidate(self.base, points if points is not None else voltage_points(), conductance,
                               offset, confirmed, self.session.info, self.session.caps)[0]

    def selfload_base(self):
        base = bytearray(self.base)
        struct.pack_into('<I', base, 4, 1)
        struct.pack_into('<IIi', base, 36, 1, 50000, 12)
        for i in range(10):
            base[51+16*i] = 1 if i != 3 else 0
        return bytes(base)

    def test_independent_selfload_preserves_every_coefficient_and_commits(self):
        base = self.selfload_base()
        # Seed a previously calibrated device, then exercise the real write path.
        self.transport.active_calibration = base
        self.session.read_calibration()
        blob = build_selfload_candidate(base, 1050000, 12, True, self.session.info, self.session.caps)
        self.assertEqual(blob[48:], base[48:])
        self.assertEqual(blob[:8], base[:8])
        self.assertEqual(blob[16:36], base[16:36])
        self.assertEqual(struct.unpack_from('<IIi', blob, 36), (1, 1050000, 12))
        self.session.acquire()
        with tempfile.TemporaryDirectory() as tmp:
            self.session.write_calibration(blob, base, tmp)
        self.assertEqual(self.session.calibration.revision, 2)
        self.assertEqual(bytes.fromhex(self.session.calibration.raw_hex)[48:], base[48:])

    def test_selfload_anchor_keeps_reference_and_corrects_other_voltages(self):
        base = self.selfload_base()
        for new_g in (0, 1050000, 9000000):
            blob = build_selfload_candidate(base, new_g, 12, True, self.session.info, self.session.caps, 1e6)
            g, offset = struct.unpack_from('<Ii', blob, 40)
            old_g, old_offset = struct.unpack_from('<Ii', base, 40)
            self.assertEqual(1e6*(g-old_g)/1e9+offset-old_offset, 0)
            self.assertAlmostEqual(3e6*(g-old_g)/1e9+offset-old_offset, (new_g-old_g)*2e6/1e9)
            self.assertEqual(blob[48:], base[48:])
        blob = build_selfload_candidate(base, 1050000, 112, True, self.session.info, self.session.caps, 1e6)
        self.assertEqual(struct.unpack_from('<i', blob, 44)[0], -888)

    def test_selfload_rejects_unconfirmed_uncalibrated_noop_and_invalid_anchor(self):
        base = self.selfload_base()
        for g, offset, confirmed, anchor in ((50000, 12, True, None), (1050000, 12, False, None),
                (-1, 12, True, None), (float('nan'), 12, True, None),
                (10000001, 12, True, None), (1050000, 1000001, True, None),
                (1050000, 12, True, float('nan')), (1050000, 12, True, 6000001),
                (10000000, -1000000, True, 6e6)):
            with self.subTest(g=g, offset=offset, anchor=anchor), self.assertRaises(ValueError):
                build_selfload_candidate(base, g, offset, confirmed, self.session.info, self.session.caps, anchor)
        with self.assertRaisesRegex(ValueError, '至少一个'):
            build_selfload_candidate(self.base, 100000, 0, True, self.session.info, self.session.caps)
        for position, pattern in ((36, '未确认'), (51+16*8, '电压校准')):
            bad = bytearray(base)
            bad[position] = 0
            with self.assertRaisesRegex(ValueError, pattern):
                build_selfload_candidate(bytes(bad), 100000, 0, True, self.session.info, self.session.caps,
                                         1e6 if position == 36 else None)

    def test_voltage_fit_both_sources_preserves_other_records(self):
        blob = self.candidate()
        cal = validate_blob(blob, self.session.info, self.session.caps)
        self.assertAlmostEqual(cal.entries[8].zero, 2, places=4)
        self.assertAlmostEqual(cal.entries[9].zero, -3, places=4)
        self.assertAlmostEqual(cal.entries[8].gain, NOMINAL[8], places=3)
        self.assertEqual(blob[48:176], self.base[48:176])
        self.assertTrue(cal.entries[8].valid)
        self.assertFalse(cal.flags & 1)

    def test_user_residual_data_identifies_fourth_point_and_accepts_true_upper_reference(self):
        points = residual_screenshot_points()
        with self.assertRaises(CalibrationFitError) as error:
            self.candidate(points)
        self.assertEqual(error.exception.rows, [3])
        self.assertIn('第 4 点', str(error.exception))
        self.assertIn('RMS', str(error.exception))
        self.assertEqual(points[3].reference, 2997600)  # No automatic exclusion or edit.
        corrected = [p for i,p in enumerate(points) if i != 3]
        corrected[-1] = replace(corrected[-1], reference=4500200, voltage_uV=4500200)
        cal=validate_blob(self.candidate(corrected),self.session.info,self.session.caps)
        self.assertTrue(cal.entries[8].valid and cal.entries[9].valid)
        with self.assertRaises(ValueError):
            self.candidate([*corrected[:-1],replace(corrected[-1],reference=6000001,voltage_uV=6000001)])

    def test_user_four_voltage_points_negative_fast_zero_roundtrip(self):
        rows = [(998700,614.6538,3994.1765,1.218,.381,1993,17),
                (1999200,1231.8060,7995.1176,1.970,.322,1995,17),
                (2997700,1847.1675,11988.3529,2.939,.478,1994,17),
                (4198500,2587.7408,16789.6875,4.146,.464,1975,16)]
        points = [CalibrationPoint(2,0,v,v,f,a,sf,sa,nf,na,2500,i+1,0)
                  for i,(v,f,a,sf,sa,nf,na) in enumerate(rows)]
        blob = self.candidate(points)
        cal = validate_blob(blob,self.session.info,self.session.caps)
        self.assertAlmostEqual(cal.entries[8].zero,-1.0711663,places=5)
        self.assertAlmostEqual(cal.entries[8].gain,1621.8045,places=3)
        self.assertAlmostEqual(cal.entries[9].zero,.597445,places=5)
        self.session.acquire()
        with tempfile.TemporaryDirectory() as tmp:
            self.session.write_calibration(blob,self.base,tmp)
        self.assertLess(self.session.calibration.entries[8].zero,0)

    def test_old_firmware_allows_preview_but_rejects_negative_zero_before_write(self):
        points=[replace(p,raw_fast=p.raw_fast-4) for p in voltage_points()]
        self.session.caps=replace(self.session.caps,features=self.session.caps.features & ~0x400)
        candidate=self.candidate(points)
        self.assertLess(struct.unpack_from('<f',candidate,180)[0],0)
        self.session.acquire()
        with tempfile.TemporaryDirectory() as tmp,self.assertRaisesRegex(ValueError,'v0.4.9'):
            self.session.write_calibration(candidate,self.base,tmp)
        self.assertNotIn(0x0502,[f.opcode for f in self.transport.requests])

    def test_invalid_zero_gain_errors_identify_source_quantity_and_value(self):
        for offset,value,pattern in ((180,-4096,'FAST 电压零点 -4096'),(52,-1,'FAST 电流档 0零点 -1'),(184,1,'FAST 电压增益 1')):
            blob=bytearray(self.base);struct.pack_into('<f',blob,offset,value)
            with self.assertRaisesRegex(ValueError,pattern):
                validate_blob(bytes(blob),self.session.info,self.session.caps)

    def test_each_current_range_separates_electronic_zero_from_selfload(self):
        points = []
        for r in range(4):
            for i in (.1*FULL_SCALES[r], .7*FULL_SCALES[r]):
                self_i = 3e6*500000/1e9+15
                points.append(CalibrationPoint(1, r, i, 3e6,
                    (i+self_i)/NOMINAL[r]+248, (i+self_i)/NOMINAL[r+4]-2,
                    .2, .4, 2000, 20, 2500, 1, 0))
        blob = self.candidate(points, 500000, 15, True)
        cal = validate_blob(blob, self.session.info, self.session.caps)
        self.assertEqual(cal.selfload_nS, 500000)  # Wire unit is pS.
        for r in range(4):
            self.assertAlmostEqual(cal.entries[r].zero, 248, places=3)
            self.assertAlmostEqual(cal.entries[r+4].zero, -2, places=3)
            self.assertTrue(cal.entries[r].valid)
        self.assertEqual(blob[176:], self.base[176:])

    def test_reject_missing_selfload_stale_revision_and_insufficient_span(self):
        p = CalibrationPoint(1, 0, 10000, 3e6, 320, 400, .2, .2, 2000, 20, 2500, 1, 0)
        with self.assertRaisesRegex(ValueError, '自耗'):
            self.candidate([p, replace(p, reference=50000, raw_fast=570, raw_ads=2000)])
        with self.assertRaisesRegex(ValueError, '修订'):
            self.candidate(voltage_points(1))
        with self.assertRaisesRegex(ValueError, '跨度'):
            self.candidate([voltage_points()[0], voltage_points()[0]])
        with self.assertRaisesRegex(ValueError, '至少'):
            self.candidate(voltage_points()[:1])

    def test_raw_noisy_current_mean_passes_without_changing_fit_or_saved_sigma(self):
        points = noisy_current_points()
        p = points[0]
        self.assertAlmostEqual(p.standard_error(1), .427690, places=5)
        self.assertAlmostEqual(p.standard_error(2), 3.397682, places=5)
        cal = validate_blob(self.candidate(points, confirmed=True), self.session.info, self.session.caps)
        quiet = [replace(p, std_fast=.1, std_ads=.1) for p in points]
        quiet_cal = validate_blob(self.candidate(quiet, confirmed=True), self.session.info, self.session.caps)
        self.assertEqual(cal.entries, quiet_cal.entries)
        self.assertTrue(cal.entries[0].valid and cal.entries[4].valid)
        saved = json.loads(json.dumps(project_document(self.base, points, 0, 0, True)))
        loaded = [CalibrationPoint(**row) for row in saved['points']]
        self.assertEqual(loaded, points)
        self.assertEqual((saved['points'][0]['std_fast'], saved['points'][0]['std_ads']), (19.146, 14.009))

    def test_mean_error_rejects_insufficient_ads_averaging_and_identifies_row(self):
        points = noisy_current_points()
        points[0] = replace(points[0], count_ads=8)
        with self.assertRaises(CalibrationFitError) as error:
            self.candidate(points, confirmed=True)
        self.assertEqual(error.exception.rows, [0])
        self.assertIn('ADS', str(error.exception))
        self.assertIn('均值标准误差', str(error.exception))
        self.assertIn('上限 4.000', str(error.exception))
        self.assertIn('原始 σ 14.009', str(error.exception))
        self.assertIn('N=8', str(error.exception))

    def test_mean_error_keeps_two_code_floor_and_rejects_noisy_fast(self):
        points = noisy_current_points()
        points[1] = replace(points[1], std_fast=95)
        with self.assertRaises(CalibrationFitError) as error:
            self.candidate(points, confirmed=True)
        self.assertEqual(error.exception.rows, [1])
        self.assertIn('FAST', str(error.exception))
        self.assertIn('上限 2.000', str(error.exception))
        self.assertIn('N=2004', str(error.exception))

    def test_model_change_invalidates_untouched_current_and_rejects_noise_or_nan(self):
        base = bytearray(self.base)
        for i in range(8):
            base[51+16*i] = 1
        self.base = bytes(base)
        cal = validate_blob(self.candidate(conductance=123, confirmed=True), self.session.info, self.session.caps)
        self.assertTrue(all(not e.valid for e in cal.entries[:8]))
        with self.assertRaisesRegex(ValueError, '波动'):
            self.candidate([replace(p, std_fast=2000) for p in voltage_points()])
        with self.assertRaisesRegex(ValueError, '有限'):
            self.candidate([replace(p, reference=float('nan')) for p in voltage_points()])
        with self.assertRaisesRegex(ValueError, '残差'):
            p = voltage_points()
            self.candidate([p[0], replace(p[1], raw_fast=p[1].raw_fast+150), p[2]])

    def test_capture_uses_raw_codes_filters_quality_and_deduplicates_voltage(self):
        self.session.acquire()
        status = self.session.status
        capture = RawCapture(status, 2, status.range, 0, 0)
        samples = []
        for source, count in ((1, 150), (2, 10)):
            for i in range(count):
                t = status.t_us+1000+i*1000
                samples.append(Sample(t, t, None, source, status.range, 2000, 12, 512, status.config_rev, 0,
                                      current_nA=999, voltage_uV=999))
                samples.append(Sample(t+1, t, None, source, status.range, 2000, 4000, V_STALE, status.config_rev, 0))
        capture.feed(samples)
        p = capture.finish()
        self.assertEqual((p.raw_fast, p.raw_ads, p.count_fast, p.count_ads), (12, 12, 150, 10))
        with self.assertRaisesRegex(ValueError, '状态'):
            capture.check_status(replace(status, config_rev=status.config_rev+1))
        with self.assertRaisesRegex(ValueError, '非零'):
            RawCapture(status, 2, status.range, 1e6, 1e6)
        with self.assertRaisesRegex(ValueError, '工程量程'):
            RawCapture(status, 1, status.range, 0, 0)
        empty = RawCapture(status, 2, status.range, 0, 0)
        empty.feed([replace(samples[0], quality=ADC_ERROR)])
        with self.assertRaisesRegex(ValueError, '不足'):
            empty.finish()

    def test_transaction_backs_up_stages_verifies_and_resumes_streams_off(self):
        self.session.acquire()
        candidate = self.candidate()
        with tempfile.TemporaryDirectory() as tmp:
            result = self.session.write_calibration(candidate, self.base, tmp)
            backup = json.loads(Path(result['backup']).read_text(encoding='utf-8'))
            self.assertEqual(backup['calibration']['raw_hex'], self.base.hex())
            self.assertEqual(result['revision'], 1)
        self.assertEqual(self.session.calibration.revision, 1)
        self.assertTrue(self.session.calibration.entries[8].valid)
        self.assertEqual(self.transport.output, 0)
        self.assertEqual(set(self.transport.streams), {1, 2, 3})
        ops = [f.opcode for f in self.transport.requests]
        self.assertLess(ops.index(0x0202), ops.index(0x0502))
        self.assertLess(ops.index(0x0503), ops.index(0x0504))
        self.assertNotIn(0x0104, ops)  # Does not enable or silently change output.

    def test_wrong_device_stale_base_and_live_output_rejected_before_staging(self):
        self.session.acquire()
        candidate = self.candidate()
        with tempfile.TemporaryDirectory() as tmp:
            wrong = bytearray(candidate)
            wrong[16] ^= 1
            with self.assertRaisesRegex(ValueError, 'UID'):
                self.session.write_calibration(bytes(wrong), self.base, tmp)
            self.transport.output = 2
            with self.assertRaisesRegex(RuntimeError, '关闭输出'):
                self.session.write_calibration(candidate, self.base, tmp)
            self.transport.output = 0
            stale = bytearray(self.base)
            struct.pack_into('<I', stale, 4, 1)
            self.transport.active_calibration = bytes(stale)
            with self.assertRaisesRegex(RuntimeError, '已改变'):
                self.session.write_calibration(candidate, self.base, tmp)
        self.assertNotIn(0x0502, [f.opcode for f in self.transport.requests])

    def test_backup_failure_never_begins_flash_transaction(self):
        self.session.acquire()
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp)/'file'
            bad.write_text('cannot be a folder')
            with self.assertRaisesRegex(RuntimeError, '备份失败'):
                self.session.write_calibration(self.candidate(), self.base, bad)
        self.assertNotIn(0x0502, [f.opcode for f in self.transport.requests])
        self.assertEqual(self.transport.active_calibration, self.base)

    def test_stage_crc_mismatch_and_flash_failure_leave_active_record_and_resume(self):
        self.session.acquire()
        original = self.transport.dispatch
        for opcode in (0x0503, 0x0504):
            def faulty(op, payload):
                if op == opcode:
                    return (0, bytes(4)) if op == 0x0503 else (9, b'')
                return original(op, payload)
            self.transport.dispatch = faulty
            with tempfile.TemporaryDirectory() as tmp, self.assertRaises((RuntimeError, CommandError)):
                self.session.write_calibration(self.candidate(), self.base, tmp)
            self.assertEqual(self.transport.active_calibration, self.base)
            self.assertIsNone(self.transport.staged_calibration)
            self.assertEqual(set(self.transport.streams), {1, 2, 3})
        self.transport.dispatch = original

    def test_lost_commit_ack_retries_same_sequence_without_second_revision(self):
        self.session.acquire()
        original = self.transport.dispatch
        def drop_commit(op, payload):
            result = original(op, payload)
            if op == 0x0504:
                self.transport.drop_next_response = True
            return result
        self.transport.dispatch = drop_commit
        with tempfile.TemporaryDirectory() as tmp:
            self.session.write_calibration(self.candidate(), self.base, tmp)
        commits = [f for f in self.transport.requests if f.opcode == 0x0504]
        self.assertEqual(len(commits), 2)
        self.assertEqual(commits[0], commits[1])
        self.assertEqual(self.transport.cal_revision, 1)

    def test_bad_readback_after_commit_never_reports_success(self):
        self.session.acquire()
        original = self.transport.dispatch
        def corrupt(op, payload):
            code, result = original(op, payload)
            if op == 0x0501 and payload == b'\0' and self.transport.cal_revision:
                result = bytearray(result)
                result[8] ^= 1
                result = bytes(result)
            return code, result
        self.transport.dispatch = corrupt
        with tempfile.TemporaryDirectory() as tmp, self.assertRaisesRegex(RuntimeError, '读回不一致'):
            self.session.write_calibration(self.candidate(), self.base, tmp)
        self.assertEqual(self.transport.cal_revision, 1)
        self.assertEqual(self.transport.output, 0)


if __name__ == '__main__':
    unittest.main()
