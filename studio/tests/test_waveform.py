"""Waveform data fidelity, cache lifetime and bounded history regressions."""
import math
import os
import random
import unittest
from dataclasses import replace
from unittest.mock import patch

os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
from PySide6.QtCore import QPointF
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication
from power_utrace_studio.appearance import configure_application
from power_utrace_studio.chart import Waveform
from power_utrace_studio.models import Sample


def sample(i, source=1, **changes):
    point = Sample(i*1000,i*1000,i,source,1,100,100,3,1,0,
                   current_nA=float(i % 79), voltage_uV=3e6+i % 17)
    return replace(point, **changes)


def original_reduction(data, start, span, width):
    bucket, column, result = [], None, []
    for t, value, gap in data:
        col = int((t-start)/span*width)
        if gap or value is None or not math.isfinite(value) or col != column:
            if bucket:
                result.extend(sorted({min(bucket,key=lambda p:p[1]),max(bucket,key=lambda p:p[1])}))
                bucket = []
            if gap or value is None or not math.isfinite(value):
                result.append((t,None))
        if value is not None and math.isfinite(value):
            bucket.append((t,value));column = col
    if bucket:
        result.extend(sorted({min(bucket,key=lambda p:p[1]),max(bucket,key=lambda p:p[1])}))
    return result


class WaveformTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app=QApplication.instance() or QApplication([])
        configure_application(cls.app)

    def setUp(self):
        self.chart=Waveform();self.chart.resize(1000,400)

    def tearDown(self):
        self.chart.close();self.chart.deleteLater();self.app.processEvents()

    def test_reduction_matches_original_peaks_and_discontinuities(self):
        randomizer=random.Random(891)
        data=[(i,randomizer.choice((None,float('nan'),0.,1.,100.,-100.)),i%157==0) for i in range(3000)]
        for width in (1,17,533):
            self.assertEqual(list(self.chart.reduce_points(data,0,3000,width)),original_reduction(data,0,3000,width))

    def test_extrema_tree_preserves_exact_pixel_peaks_and_gaps_in_all_quantities(self):
        points=[sample(i,current_nA=None if i%127==0 else float(i%79),
                       voltage_uV=float('nan') if i%313==0 else 3e6+i%17,
                       break_before=i%719==0) for i in range(12000)]
        self.chart.append(points+[sample(i,2) for i in range(2000,12000,53)])
        for kind in ('current','voltage','power'):
            self.chart.kind=kind
            for seconds,offset,width in ((10,0,17),(3.713,.219,97),(.25,2.1,701),(60,0,199)):
                self.chart.seconds=seconds;self.chart.end_offset_s=offset
                raw,start,end=self.chart.series()
                tree,tree_start,tree_end=self.chart.plot_series(width)
                self.assertEqual((start,end),(tree_start,tree_end))
                for source in raw:
                    expected=original_reduction(raw[source],start,seconds*1e6,width)
                    actual=list(self.chart.reduce_points(tree[source],start,seconds*1e6,width))
                    self.assertEqual(actual,expected,(kind,seconds,source))

    def test_cursor_uses_raw_sample_not_only_pixel_extremes(self):
        points=[sample(i,current_nA=50. if i==505 else float(i%2)*100.) for i in range(1000)]
        self.chart.append(points)
        self.assertEqual(self.chart.cursor_sample(1,505000),(505000,50.))
        self.chart.append([sample(1000,current_nA=None),sample(1001,current_nA=7.)])
        self.assertEqual(self.chart.cursor_sample(1,1000000),(999000,100.))
        self.chart.kind='voltage'
        self.assertEqual(self.chart.cursor_sample(1,505000),(505000,points[505].voltage_uV))

    def test_hover_and_exposure_reuse_frame_append_and_resize_invalidate(self):
        chart=self.chart;chart.append([sample(i) for i in range(2000)])
        chart.show();self.app.processEvents()
        with patch.object(chart,'_draw_plot',wraps=chart._draw_plot) as draw:
            chart.kind='voltage';chart.grab()
            self.assertEqual(draw.call_count,1)
            for i in range(20):
                chart.hover=QPointF(100+i,100);chart.grab()
            self.assertEqual(draw.call_count,1)
            chart.append([sample(2000)]);chart.grab()
            self.assertEqual(draw.call_count,1)  # Live data cannot force 20+ full redraws/s.
            QTest.qWait(115);chart.grab()
            self.assertEqual(draw.call_count,2)
            chart.resize(900,400);chart.grab()
            self.assertEqual(draw.call_count,3)
            chart.zoom_time(.5);chart.grab()
            self.assertEqual(draw.call_count,4)
            chart.visible_sources={2};chart.grab()
            self.assertEqual(draw.call_count,5)

    def test_paused_snapshot_survives_live_append_and_clear(self):
        chart=self.chart;chart.append([sample(i) for i in range(1000)])
        chart.set_paused(True)
        before=chart.plot_series(300)
        chart.append([sample(i) for i in range(1000,2000)])
        self.assertEqual(chart.plot_series(300),before)
        self.assertEqual(chart.cursor_sample(1,1000000)[0],999000)
        chart.set_paused(False)
        self.assertEqual(chart.plot_series(300)[2],1999000)
        chart.set_paused(True);chart.clear()
        self.assertFalse(any(chart.plot_series(300)[0].values()))

    def test_retention_does_not_leak_old_block_points(self):
        chart=self.chart
        chart.append([sample(i) for i in range(91003)])
        chart.append([sample(i,2) for i in range(11003)])
        self.assertEqual((len(chart.history[1]),len(chart.history[2])),(90000,10000))
        chart.seconds=60;chart.end_offset_s=80
        raw,start,end=chart.series();tree,_,_=chart.plot_series(31)
        for source in raw:
            self.assertEqual(list(chart.reduce_points(tree[source],start,60e6,31)),
                             original_reduction(raw[source],start,60e6,31))

    def test_reordered_timestamps_fall_back_without_losing_breaks(self):
        chart=self.chart
        chart.append([sample(i) for i in range(300)])
        chart.append([sample(200,break_before=True),sample(201)])
        self.assertEqual(chart.plot_series(100),chart.series())
        self.assertIn((200000,42.,True),chart.series()[0][1])


if __name__=='__main__':
    unittest.main(verbosity=2)
