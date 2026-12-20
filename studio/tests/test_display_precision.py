import unittest

from power_utrace_studio.models import current_reading


class DisplayPrecisionTests(unittest.TestCase):
    def test_all_ranges_sources_and_magnitude_units(self):
        for r in range(4):
            unit = 'µA' if r < 2 else 'mA'
            ads = ('10.1', '101', '1.01', '10.1')[r]
            fast = ('10', '100', '1.0', '10')[r]
            self.assertEqual(current_reading(10_075*10**r, r, 2), (ads, unit))
            self.assertEqual(current_reading(10_075*10**r, r, 1), (fast, unit))
            self.assertEqual(current_reading(-10_075*10**r, r, 2), ('-'+ads, unit))
            self.assertEqual(current_reading(None, r), ('—', 'µA'))
        self.assertEqual(current_reading(999_999, 1), ('1.000', 'mA'))
        self.assertEqual(current_reading(1_000_001, 1), ('1.000', 'mA'))
        self.assertEqual(current_reading(1, 3), ('0', 'µA'))

    def test_reported_sub_milliamp_current_and_unit_boundaries(self):
        self.assertEqual(current_reading(762_300, 1), ('762', 'µA'))
        self.assertEqual(current_reading(-762_300, 1), ('-762', 'µA'))
        self.assertEqual(current_reading(762_300, 0), ('762.3', 'µA'))
        self.assertEqual(current_reading(762_300, 2), ('760', 'µA'))
        self.assertEqual(current_reading(762_300, 3), ('800', 'µA'))
        self.assertEqual(current_reading(999_499, 1), ('999', 'µA'))
        self.assertEqual(current_reading(999_500, 1), ('1.000', 'mA'))
        self.assertEqual(current_reading(1_762_300, 1), ('1.762', 'mA'))

    def test_rounding_carry_negative_zero_and_extremes(self):
        for r in range(4):
            for source in (1, 2):
                step=(100 if source==2 else 1000)*10**r
                self.assertFalse(current_reading(-step/2+1, r, source)[0].startswith('-'))
                self.assertTrue(current_reading(-step/2, r, source)[0].startswith('-'))
                self.assertEqual(current_reading(step/2, r, source), current_reading(step, r, source))
        self.assertEqual(current_reading(399_950, 0), ('400.0', 'µA'))
        self.assertEqual(current_reading(-2_147_483_648, 3), ('-2147.5', 'mA'))
        self.assertEqual(current_reading(float('nan'), 0), ('—', 'µA'))
        self.assertEqual(current_reading(10, 255), ('—', ''))
