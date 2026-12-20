from dataclasses import replace
import math
import struct
import unittest

from power_utrace_studio.calibration import validate_blob
from power_utrace_studio.models import Sample, I_VALID, V_VALID, GAP, ADC_ERROR, V_STALE
from power_utrace_studio.selfload import SelfloadCapture, SelfloadPoint, fit_selfload
from power_utrace_studio.session import DeviceSession
from power_utrace_studio.simulator import SimulatorTransport


def calibrated_base(base):
    blob = bytearray(base)
    struct.pack_into('<I', blob, 4, 7)
    struct.pack_into('<IIi', blob, 36, 1, 50000, 12)
    for i in range(10):
        blob[51+16*i] = 1
    return bytes(blob)


def measured_point(cal, voltage, reference=100000, error=None, range_id=0):
    error = 200+1000*(voltage-1) if error is None else error
    ir, vr = cal.entries[4+range_id], cal.entries[9]
    v = voltage*1e6
    current = reference+error
    return SelfloadPoint(v, reference, current, 10, 100, 50,
        ir.zero+(current+v*cal.selfload_nS/1e9+cal.offset_nA)/ir.gain,
        vr.zero+v/vr.gain, 100, 100, range_id, int(voltage), cal.revision, 9.9)


class SelfloadTests(unittest.TestCase):
    def setUp(self):
        self.session = DeviceSession(SimulatorTransport(), timeout=.015)
        self.session.connect()
        self.base = calibrated_base(bytes.fromhex(self.session.calibration.raw_hex))
        self.cal = validate_blob(self.base, self.session.info, self.session.caps)
        self.points = [measured_point(self.cal, v) for v in (1, 2, 3, 4)]

    def tearDown(self):
        self.session.close()

    def fit(self, points=None, keep=True):
        return fit_selfload(self.base, self.points if points is None else points,
                            self.session.info, self.session.caps, keep)

    def test_fit_increment_anchor_and_coefficients_are_preserved(self):
        result = self.fit()
        self.assertEqual(result.conductance_pS, 1050000)
        self.assertEqual(result.offset_nA, -988)
        self.assertAlmostEqual(result.anchor_error_nA, 200)
        self.assertLess(result.rms_nA, 1e-9)
        for error in result.after_nA:
            self.assertAlmostEqual(error, 200)
        self.assertEqual(result.candidate[48:], self.base[48:])
        self.assertEqual(result.candidate[:8], self.base[:8])

    def test_full_fit_removes_intercept_and_decreasing_slope_is_supported(self):
        result = self.fit(keep=False)
        self.assertEqual(result.offset_nA, -788)
        self.assertTrue(all(abs(e) < 1e-8 for e in result.after_nA))
        points = [measured_point(self.cal, v, error=50-25*(v-1)) for v in (1, 2, 3, 4)]
        result = self.fit(points)
        self.assertEqual(result.conductance_pS, 25000)
        self.assertTrue(all(abs(e-50) < 1e-8 for e in result.after_nA))

    def test_small_reference_variations_use_actual_meter_readings(self):
        points = [measured_point(self.cal, v, reference=100000+(i-1)*200)
                  for i, v in enumerate((1, 2, 3, 4))]
        self.assertEqual(self.fit(points).conductance_pS, 1050000)
        points[-1] = measured_point(self.cal, 4, reference=110000)
        with self.assertRaisesRegex(ValueError, '1%'):
            self.fit(points)

    def test_reject_few_duplicate_or_narrow_voltage_points(self):
        for points in (self.points[:2], [self.points[0]]*4,
                       [measured_point(self.cal, v) for v in (1, 1.2, 1.4, 1.6)]):
            with self.subTest(points=points), self.assertRaises(ValueError):
                self.fit(points)

    def test_reject_nonlinear_and_unresolved_voltage_errors(self):
        points = self.points.copy()
        points[1] = measured_point(self.cal, 2, error=10000)
        with self.assertRaisesRegex(ValueError, '不够线性'):
            self.fit(points)
        for slope in (0, .1):
            points = [measured_point(self.cal, v, error=200+slope*v) for v in (1, 2, 3, 4)]
            with self.assertRaisesRegex(ValueError, '无需修改电导'):
                self.fit(points)
        result = self.fit([measured_point(self.cal, v, error=200) for v in (1, 2, 3, 4)], keep=False)
        self.assertEqual(result.offset_nA, 212)

    def test_reject_stale_mixed_tampered_and_unstable_points(self):
        variants = (replace(self.points[0], cal_rev=6), replace(self.points[0], range=1),
                    replace(self.points[0], raw_i=self.points[0].raw_i+1),
                    replace(self.points[0], voltage_uV=1000100),
                    replace(self.points[0], stderr_nA=10000),
                    replace(self.points[0], voltage_std_uV=10000),
                    replace(self.points[0], reference_nA=float('nan')),
                    replace(self.points[0], duration=1), replace(self.points[0], count=1))
        for p in variants:
            with self.subTest(p=p), self.assertRaises(ValueError):
                self.fit([p, *self.points[1:]])
        with self.assertRaisesRegex(ValueError, '同一固定'):
            self.fit([self.points[0], measured_point(self.cal, 2, range_id=1), *self.points[2:]])

    def test_reject_parameters_outside_firmware_limits_without_clamping(self):
        for slope in (-1000, 20000):
            points = [measured_point(self.cal, v, error=slope*(v-1)) for v in (1, 2, 3, 4)]
            with self.subTest(slope=slope), self.assertRaisesRegex(ValueError, '范围'):
                self.fit(points)

    def capture(self):
        status = replace(self.session.status, owner=1, output=2, range_mode=1,
                         range=0, cal_rev=self.cal.revision)
        return SelfloadCapture(status, 100000, 0, self.base, self.session.info, self.session.caps), status

    def samples(self, status, future_voltage=True):
        for i in range(100):
            t = status.t_us+(i+1)*100000
            yield Sample(t, t+20000 if future_voltage else t, None, 2, 0, 4000, 4000,
                         I_VALID | V_VALID, status.config_rev, status.cal_rev)

    def test_capture_uses_unique_raw_values_with_independent_voltage_timestamps(self):
        capture, status = self.capture()
        samples = list(self.samples(status))
        capture.feed(samples+samples)
        p = capture.finish()
        self.assertEqual(p.count, 100)
        self.assertEqual(p.voltage_count, 100)
        self.assertEqual(p.voltage_uV, 1e6)
        self.assertEqual(p.current_nA, 100000-50-12)
        self.assertEqual(p.duration, 9.9)

    def test_capture_rejects_bad_quality_stale_repeated_voltage_and_state_changes(self):
        for mask in (GAP, ADC_ERROR, V_STALE):
            capture, status = self.capture()
            capture.feed([replace(s, quality=s.quality | mask) for s in self.samples(status)])
            with self.assertRaisesRegex(ValueError, '不足'):
                capture.finish()
        capture, status = self.capture()
        capture.feed([replace(s, v_t_us=status.t_us+100000) for s in self.samples(status)])
        with self.assertRaisesRegex(ValueError, '不足'):
            capture.finish()
        for changes in (dict(owner=0), dict(output=0), dict(range=1), dict(range_mode=0),
                        dict(config_rev=status.config_rev+1), dict(cal_rev=8), dict(fault_flags=1)):
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, '作废'):
                capture.check_status(replace(status, **changes))

    def test_capture_detects_drift_despite_small_standard_error(self):
        capture, status = self.capture()
        capture.feed([replace(s, raw_i=s.raw_i+(0 if i < 50 else 120))
                      for i, s in enumerate(self.samples(status))])
        with self.assertRaisesRegex(ValueError, '漂移'):
            capture.finish()


if __name__ == '__main__':
    unittest.main(verbosity=2)
