from dataclasses import replace
import unittest

from power_utrace_studio.display_filter import CurrentDisplayFilter
from power_utrace_studio.models import Sample, I_CLIPPED, OUTPUT_ON


class DisplayFilterTests(unittest.TestCase):
    def setUp(self):
        self.f = CurrentDisplayFilter()
        self.s = Sample(1_000_000, 1_000_000, None, 2, 0, 0, 0, 0, 1, 1, current_nA=0)

    def push(self, t, value, **kwargs):
        return self.f.push(replace(self.s, t_us=t, current_nA=value, **kwargs))

    def test_time_window_startup_and_duplicates(self):
        self.assertEqual(self.push(1_000_000, 0), 0)
        self.assertEqual(self.push(1_300_000, 1000), 500)
        self.assertEqual(self.push(1_699_999, 2000), 1000)
        self.assertEqual(self.push(1_699_999, 2000), 1000)
        self.assertEqual(self.push(1_700_000, 3000), 2000)
        self.assertEqual(self.push(2_500_000, -500), -500)

    def test_hold_invalid_and_restart_after_state_changes(self):
        self.push(1_000_000, 1000)
        self.assertEqual(self.push(1_020_000, 9999, source=1), 1000)
        self.assertEqual(self.push(1_040_000, None, quality=I_CLIPPED), 1000)
        self.assertEqual(self.f.range_id, 0)  # Held readout keeps its original units/digits.
        self.assertEqual(self.push(1_060_000, 2000), 2000)
        for t, kwargs in ((1_080_000, {'range': 1}),
                          (1_100_000, {'cal_rev': 2}),
                          (1_120_000, {'config_rev': 2}),
                          (1_140_000, {'quality': OUTPUT_ON}),
                          (1_160_000, {'break_before': True})):
            self.assertEqual(self.push(t, -1000, **kwargs), -1000)
        self.f.clear()
        self.assertIsNone(self.f.value)

    def test_display_filter_does_not_mutate_raw_sample(self):
        sample = replace(self.s, current_nA=42, raw_i=123)
        self.f.push(self.s)
        self.f.push(replace(sample, t_us=1_040_000))
        self.assertEqual((sample.current_nA, sample.raw_i), (42, 123))
        self.assertEqual(self.f.value, 21)
