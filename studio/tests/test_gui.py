import csv
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
import time
import struct
import threading
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QRawFont
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QMessageBox, QDialog, QDoubleSpinBox, QLineEdit
from power_utrace_studio import APPLICATION_NAME, DEVELOPER, __version__

from power_utrace_studio.window import MainWindow
from power_utrace_studio.appearance import configure_application
from power_utrace_studio.i18n import install_language, preferred_language, tr
import test_firmware_update as update_tests
from test_core import BootEntryTransport


class GuiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        families = configure_application(cls.app)
        if not families:
            raise RuntimeError("Bundled font did not load")

    def wait(self, predicate, timeout=4):
        end = time.monotonic()+timeout
        while time.monotonic() < end:
            self.app.processEvents()
            if predicate():
                return
            QTest.qWait(15)
        self.fail("Timed out waiting for GUI/backend state")

    def setUp(self):
        self.window = MainWindow()
        self.window.show()
        self.window.connect_port("DEMO")
        self.wait(lambda: self.window.connected)

    def tearDown(self):
        self.window.close()
        self.wait(lambda: self.window.worker is None)
        self.window.deleteLater()
        self.app.processEvents()

    def click(self, widget):
        self.assertTrue(widget.isEnabled())
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton)

    def test_current_zero_requires_one_volt_output_and_preserves_it_afterward(self):
        w = self.window
        self.wait(lambda: w.zero_button.isVisible())
        self.assertFalse(w.zero_button.isEnabled())
        self.click(w.acquire_button)
        self.wait(lambda: w.status and w.status.owner == 1)
        self.click(w.output_button)  # Turn on the default 1.00 V output.
        self.wait(lambda: w.status and w.status.output == 2 and w.zero_button.isEnabled())
        self.assertEqual(w.status.setpoint_uV, 1_000_000)
        with tempfile.TemporaryDirectory() as directory:
            w.record_dir = Path(directory)
            before = w.status.cal_rev
            self.click(w.zero_button)
            self.wait(lambda: w.zero_event and w.zero_event['state'] == 'complete', timeout=5)
            self.wait(lambda: w.status and w.status.output == 2 and w.status.setpoint_uV == 1_000_000)
            transport = w.worker.session.transport
            self.assertEqual(w.zero_event['revision'], before+1)
            self.assertEqual(transport.range_mode, 0)
            self.assertEqual(transport.owner, 1)
            self.assertEqual(transport.output, 2)
            self.assertEqual(w.status.setpoint_uV, 1_000_000)
            self.assertTrue(list((Path(directory)/'CalibrationBackups'/'DEMO').glob('*.json')))

    def test_current_cutoff_runs_once_and_saves_device_timestamps(self):
        from power_utrace_studio.current_rule import RULE_ARMED, RULE_TRIGGERED

        w = self.window
        self.click(w.nav[3])
        self.assertFalse(w.cutoff_start.isVisible())
        self.click(w.nav[4])
        self.assertEqual(w.title.text(), tr('实用工具'))
        self.assertTrue(w.cutoff_start.isVisible())
        self.click(w.cutoff_acquire)
        self.wait(lambda: w.cutoff_start.isEnabled())
        with tempfile.TemporaryDirectory() as directory:
            w.record_dir = Path(directory)
            w.cutoff_threshold.setValue(3)
            self.click(w.cutoff_start)
            self.wait(lambda: w.cutoff_result and w.cutoff_result[0].state == RULE_ARMED)
            self.assertEqual(w.status.setpoint_uV, 2_000_000)
            self.assertFalse(w.cutoff_start.isEnabled())
            w.send('sim_load', 330)
            self.wait(lambda: w.cutoff_result and w.cutoff_result[0].state == RULE_TRIGGERED)
            self.wait(lambda: w.status.output == 0)
            _, path, error = w.cutoff_result
            self.assertIsNone(error)
            event = json.loads(path.read_text(encoding='utf-8'))
            self.assertEqual(event['threshold_nA'], 3_000_000)
            self.assertGreater(event['trigger_current_nA'], event['threshold_nA'])
            self.assertLessEqual(event['trigger_device_us'], event['cutoff_device_us'])
            self.assertEqual(list(path.parent.glob('*.json')), [path])

    def test_battery_curve_follows_counters_and_stops(self):
        from power_utrace_studio.battery import BatteryCurve

        w = self.window
        w.navigate(4)
        w.utility_tabs.setCurrentIndex(1)
        page = w.utility_tabs.currentWidget()
        w.resize(1100, 720)
        self.app.processEvents()
        small_height = w.battery_preview.height()
        small_page = page.height()
        w.resize(1440, 900)
        self.app.processEvents()
        self.assertGreater(w.battery_preview.height(), small_height)
        self.assertGreaterEqual(w.battery_preview.height() - small_height, page.height() - small_page - 8)
        self.assertTrue(w.rect().contains(w.battery_start.mapTo(w, w.battery_start.rect().center())))
        self.click(w.battery_acquire)
        for axis in ('charge', 'energy'):
            with self.subTest(axis=axis), patch('power_utrace_studio.window.settings'):
                w.battery_axis.setCurrentIndex(w.battery_axis.findData(axis))
                w.load_battery_points(((0, 1.50), (.0006, 1.46), (.0012, 1.43)))
                self.assertEqual(w.battery_curve.axis, axis)
                self.wait(lambda: w.battery_start.isEnabled())
                self.click(w.battery_start)
                self.wait(lambda: w.status.output == 2 and w.status.setpoint_uV < 1_500_000)
                self.assertFalse(w.battery_table.isEnabled())
                self.wait(lambda: w.battery_result and w.battery_result[0] == 'complete')
                self.assertEqual(w.status.output, 0)
                self.assertGreaterEqual(w.battery_result[3], .0012)
                self.assertGreater(w.battery_result[1], 0)
                self.assertGreater(w.battery_result[2], 0)
        curve = BatteryCurve('charge', ((0, 1.5), (100, .8)))
        self.assertAlmostEqual(curve.limit(1.0), 100 * .5 / .7)
        self.assertAlmostEqual(curve.voltage(curve.limit(1.0)), 1.0)

    def test_battery_point_appears_and_previews_edits(self):
        w = self.window
        w.navigate(4)
        w.utility_tabs.setCurrentIndex(1)
        table = w.battery_table
        with patch('power_utrace_studio.window.settings'):
            w.battery_axis.setCurrentIndex(w.battery_axis.findData('charge'))
            w.load_battery_points(((0, 1.6), (100, 1.4), (200, 1.2)))
            table.setCurrentCell(1, 0)
            self.click(w.battery_add)
            self.assertEqual(w.battery_preview.curve.points[2], (150, 1.3))
            self.assertEqual(w.battery_preview.selected_row, 2)
            table.setCurrentCell(2, 1)
            table.editItem(table.currentItem())
            editor = table.findChild(QLineEdit)
            self.assertIsNotNone(editor)
            editor.selectAll()
            QTest.keyClicks(editor, '1.25')
            self.assertEqual(w.battery_preview.curve.points[2], (150, 1.25))
            self.assertEqual(w.battery_curve.points[2], (150, 1.3))
            QTest.keyClick(editor, Qt.Key.Key_Escape)
            self.assertEqual(w.battery_preview.curve.points[2], (150, 1.3))
            table.editItem(table.currentItem())
            editor = self.app.focusWidget()
            self.assertIsInstance(editor, QLineEdit)
            editor.selectAll()
            QTest.keyClicks(editor, '1.28')
            QTest.keyClick(editor, Qt.Key.Key_Return)
            self.wait(lambda: w.battery_curve.points[2] == (150, 1.28))

    def test_live_language_switch_preserves_recording_and_calibration(self):
        from PySide6.QtCore import QSettings
        from test_calibration import voltage_points

        w, editor = self.window, self.window.cal_editor
        worker = w.worker
        editor.points = voltage_points()
        editor.fit()
        self.assertIsNotNone(editor.candidate, editor.feedback.text())
        points, candidate = list(editor.points), editor.candidate
        editor.points_table.selectRow(0)
        editor.reference.setValue(1.25)
        w.navigate(3)
        w.pause_chart()
        snapshot = w.chart.frozen
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'language.csv'
            preferences = QSettings(str(Path(tmp) / 'locale.ini'), QSettings.Format.IniFormat)
            w.send('record_start', str(path))
            self.wait(lambda: w.recording and w.recording['state'] == 'recording')
            try:
                with patch('power_utrace_studio.window.settings', return_value=preferences), \
                     patch('power_utrace_studio.i18n.settings', return_value=preferences):
                    for lang in ('es', 'ja', 'ko', 'zh-TW', 'en', 'zh-CN'):
                        with self.subTest(lang=lang):
                            w.language_choice.setCurrentIndex(w.language_choice.findData(lang))
                            self.assertEqual(preferred_language(), lang)
                            self.assertEqual(w.title.text(), tr('设备设置'))
                            self.assertEqual(w.device_tabs.tabText(0), tr('设备信息'))
                            self.assertEqual(w.nav[4].text(), tr('实用工具'))
                            w.navigate(4)
                            w.utility_tabs.setCurrentIndex(1)
                            self.assertEqual(w.title.text(), tr('实用工具'))
                            self.assertEqual(w.utility_tabs.tabText(1), tr('电池放电模拟'))
                            w.battery_axis.setCurrentIndex(0)
                            self.app.processEvents()
                            header = w.battery_table.horizontalHeader()
                            for column in (0, 1):
                                self.assertGreaterEqual(header.sectionSize(column), header.sectionSizeHint(column))
                            self.assertEqual(w.battery_table.horizontalScrollBar().maximum(), 0)
                            if lang == 'en':
                                self.assertEqual(w.battery_table.horizontalHeaderItem(0).text(), 'Charge (mAh)')
                                self.assertEqual(w.battery_table.horizontalHeaderItem(1).text(), 'Voltage (V)')
                            w.navigate(3)
                            self.assertEqual(w.kind.itemText(0), tr('电流'))
                            self.assertEqual(editor.tabs.tabText(0), tr('参考采点'))
                            self.assertEqual(editor.preview_table.horizontalHeaderItem(2).text(), tr('增益'))
                            self.assertEqual(w.records_table.item(0, 1).text(), tr('正在记录'))
                            self.assertEqual(editor.points, points)
                            self.assertEqual(editor.points_table.currentRow(), 0)
                            self.assertEqual(editor.reference.value(), 1.25)
                            self.assertIs(editor.candidate, candidate)
                            self.assertIs(w.worker, worker)
                            self.assertIs(w.chart.frozen, snapshot)
                    self.wait(lambda: w.recording['rows'] > 0)
            finally:
                install_language(self.app, 'zh-CN')
                configure_application(self.app)
                w.send('record_stop')
                self.wait(lambda: w.recording['state'] == 'complete')

    def test_independent_selfload_preview_commit_anchor_and_interlocks(self):
        w = self.window
        w.navigate(2)
        e = w.cal_editor
        self.click(e.acquire)
        self.wait(lambda: w.status.owner == 1 and not w.pending_actions)
        # Seed previously calibrated coefficients through the normal write path.
        seed = bytearray(e.base)
        struct.pack_into('<I', seed, 36, 1)
        for i in range(10):
            seed[51+16*i] = 1 if i != 3 else 0
        e.candidate = bytes(seed)
        e.report = [dict(index=i) for i in range(10)]
        e.update_controls()
        with tempfile.TemporaryDirectory() as tmp:
            w.record_dir = Path(tmp)
            with patch('power_utrace_studio.calibration_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
                self.click(e.write_button)
                self.wait(lambda: not e.busy and w.metadata['calibration']['revision'] == 1)
            original = bytes.fromhex(w.metadata['calibration']['raw_hex'])
            for anchor, expected_offset in ((False, 0), (True, -1000)):
                e.tabs.setCurrentIndex(1)
                self.assertFalse(e.points)
                self.assertFalse(e.fit_button.isVisible())
                self.assertFalse(e.write_button.isEnabled())
                self.assertIn('预览自耗补偿', e.write_hint.text())
                e.conductance.setValue(50000 if not anchor else 1050000)
                e.anchor_model.setChecked(anchor)
                before = len([f for f in w.worker.session.transport.requests if f.opcode == 0x0502])
                self.click(e.model_preview_button)
                self.assertEqual(e.candidate_kind, 'selfload', e.feedback.text())
                self.assertEqual(e.candidate[48:], original[48:])
                self.assertIn('-0.150' if not anchor else '-2.000', e.model_preview.text())
                self.assertEqual(len([f for f in w.worker.session.transport.requests if f.opcode == 0x0502]), before)
                self.assertTrue(e.write_button.isEnabled())
                self.click(e.output)
                self.wait(lambda: w.status.output == 2 and not w.pending_actions)
                self.assertFalse(e.write_button.isEnabled())
                self.assertIn('关闭输出', e.write_hint.text())
                self.click(e.output)
                self.wait(lambda: w.status.output == 0 and not w.pending_actions)
                saved = e.candidate
                e.offset.setValue(e.offset.value()+1)
                self.assertIsNone(e.candidate)
                self.assertFalse(e.write_button.isEnabled())
                e.offset.setValue(e.offset.value()-1)
                self.click(e.model_preview_button)
                self.assertEqual(e.candidate[36:], saved[36:])
                revision = w.metadata['calibration']['revision']
                with patch('power_utrace_studio.calibration_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes) as dialog:
                    self.click(e.write_button)
                    self.assertIn('全部校准系数保持不变', dialog.call_args.args[2])
                    self.wait(lambda: not e.busy and w.metadata['calibration']['revision'] == revision+1)
                self.assertEqual(bytes.fromhex(w.metadata['calibration']['raw_hex'])[48:], original[48:])
                self.assertEqual(e.offset.value(), expected_offset)
                self.assertFalse(e.anchor_model.isChecked())
                self.assertFalse(e.write_button.isEnabled())
            self.assertEqual(len(list((Path(tmp)/'CalibrationBackups'/'DEMO').glob('*.json'))), 3)

    def test_reset_calibration_draft_confirms_without_points_and_keeps_device(self):
        e = self.window.cal_editor
        original = self.window.metadata['calibration']['raw_hex']
        e.conductance.setValue(50000)
        with patch('power_utrace_studio.calibration_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.No) as dialog:
            e.restart()
            dialog.assert_called_once()
        self.assertEqual(e.conductance.value(), 50000)
        with patch('power_utrace_studio.calibration_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
            e.restart()
        self.assertEqual(e.conductance.value(), 0)
        self.assertEqual(self.window.metadata['calibration']['raw_hex'], original)
        self.assertIn('设备已保存的校准不变', e.feedback.text())

    def test_selfload_guide_real_ten_second_capture_fit_save_load_cancel_and_write(self):
        from test_selfload import calibrated_base
        w, e = self.window, self.window.cal_editor
        w.navigate(2)
        g = e.guide
        self.click(e.acquire)
        self.wait(lambda: w.status.owner == 1 and not w.pending_actions)
        seed = bytearray(calibrated_base(e.base))
        seed[4:8] = e.base[4:8]
        e.candidate = bytes(seed)
        e.report = [dict(index=i) for i in range(10)]
        e.update_controls()
        with tempfile.TemporaryDirectory() as tmp:
            w.record_dir = Path(tmp)
            with patch('power_utrace_studio.calibration_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
                self.click(e.write_button)
                self.wait(lambda: not e.busy and w.metadata['calibration']['revision'] == 1)
            original = e.base
            e.tabs.setCurrentIndex(3)
            self.click(g.apply_range)
            self.wait(lambda: w.status.range_mode and w.status.range == 0 and not w.pending_actions)
            transport = w.worker.session.transport
            real_current = transport.current
            with patch.object(transport, 'current', side_effect=lambda: real_current()+1000*(transport.voltage/1e6-1)):
                for index, voltage in enumerate((1, 2, 3)):
                    g.pages.setCurrentIndex(0)
                    w.send('sim_load', voltage*10000)
                    g.target.setValue(voltage)
                    self.click(g.apply_target)
                    self.wait(lambda: w.status.setpoint_uV == voltage*1000000 and not w.pending_actions)
                    if w.status.output == 0:
                        self.click(g.output)
                        self.wait(lambda: w.status.output == 2 and not w.pending_actions)
                    self.assertFalse(g.capture.isEnabled())
                    g.reference.setValue(100)
                    g.stable.setChecked(True)
                    self.click(g.capture)
                    self.wait(lambda: w.worker.capture is not None)
                    self.assertFalse(g.apply_target.isEnabled())
                    self.assertTrue(g.output.isEnabled())
                    self.wait(lambda: len(g.points) == index+1 and not e.busy, timeout=12)
                    self.assertGreaterEqual(g.points[-1].duration, 8)
                    self.assertGreaterEqual(g.points[-1].count, 30)
                self.click(g.compute)
                self.assertIsNotNone(g.result, e.feedback.text())
                self.assertEqual(g.result.conductance_pS, 1000000)
                self.assertEqual(e.candidate[48:], original[48:])
                self.assertFalse(e.write_button.isEnabled())
                path = Path(tmp)/'measurements.json'
                with patch('power_utrace_studio.selfload_ui.QFileDialog.getSaveFileName', return_value=(str(path), '')):
                    self.click(g.save)
                # An interrupted new point must not discard the completed points.
                g.pages.setCurrentIndex(0)
                g.stable.setChecked(True)
                self.click(g.capture)
                self.wait(lambda: w.worker.capture is not None)
                self.click(g.cancel)
                self.wait(lambda: not e.busy and w.worker.capture is None)
                self.assertEqual(len(g.points), 3)
                self.wait(lambda: w.worker.session.ads_interval_us == 10000)
                g.clear()
                with patch('power_utrace_studio.selfload_ui.QFileDialog.getOpenFileName', return_value=(str(path), '')):
                    g.load_points()
                self.assertEqual(len(g.points), 3)
                self.assertIsNone(e.candidate)
                self.click(g.compute)
                self.click(g.output)
                self.wait(lambda: w.status.output == 0 and not w.pending_actions and e.write_button.isEnabled())
                with patch('power_utrace_studio.calibration_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
                    self.click(e.write_button)
                    self.wait(lambda: not e.busy and w.metadata['calibration']['revision'] == 2)
            self.assertFalse(g.points)
            self.assertEqual(bytes.fromhex(w.metadata['calibration']['raw_hex'])[48:], original[48:])
            self.assertEqual(w.metadata['calibration']['selfload_nS'], 1000000)
            self.assertEqual(w.status.output, 0)
            self.assertEqual(len(list((Path(tmp)/'CalibrationBackups'/'DEMO').glob('*.json'))), 2)

    def test_selfload_guide_import_validation_same_current_stale_and_compact_layout(self):
        from test_selfload import calibrated_base, measured_point
        from power_utrace_studio.calibration import validate_blob
        from power_utrace_studio.models import DeviceInfo, Capabilities
        w, e = self.window, self.window.cal_editor
        g = e.guide
        w.navigate(2)
        self.click(e.acquire)
        self.wait(lambda: w.status.owner == 1 and not w.pending_actions)
        seed = bytearray(calibrated_base(e.base))
        seed[4:8] = e.base[4:8]
        e.candidate = bytes(seed)
        e.report = [dict(index=i) for i in range(10)]
        e.update_controls()
        with tempfile.TemporaryDirectory() as tmp:
            w.record_dir = Path(tmp)
            with patch('power_utrace_studio.calibration_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
                self.click(e.write_button)
                self.wait(lambda: not e.busy and w.metadata['calibration']['revision'] == 1)
            e.tabs.setCurrentIndex(3)
            m = w.metadata
            cal = validate_blob(e.base, DeviceInfo(**m['info']), Capabilities(**m['caps']))
            g.points = [measured_point(cal, v) for v in (1, 2, 3)]
            g.refresh_table()
            g.calculate()
            self.assertIsNotNone(e.candidate, e.feedback.text())
            w.resize(1100, 720)
            self.app.processEvents()
            for button in (g.compute, e.write_button):
                self.assertTrue(button.isVisible())
                self.assertLess(button.mapTo(w, button.rect().bottomRight()).y(), w.height())
            path = Path(tmp)/'measurements.json'
            with patch('power_utrace_studio.selfload_ui.QFileDialog.getSaveFileName', return_value=(str(path), '')):
                g.save_points()
            document = json.loads(path.read_text(encoding='utf-8'))
            original = list(g.points)
            for change in ('revision', 'raw', 'format'):
                bad = json.loads(json.dumps(document))
                if change == 'revision':
                    base = bytearray.fromhex(bad['base_hex']); base[4] += 1
                    bad['base_hex'] = base.hex()
                elif change == 'raw':
                    bad['points'][0]['raw_i'] += 1
                else:
                    bad['format'] = 'unknown'
                path.write_text(json.dumps(bad), encoding='utf-8')
                with patch('power_utrace_studio.selfload_ui.QFileDialog.getOpenFileName', return_value=(str(path), '')):
                    g.load_points()
                self.assertIn('载入失败', e.feedback.text())
                self.assertEqual(g.points, original)
            self.click(g.apply_range)
            self.wait(lambda: w.status.range_mode and w.status.range == 0 and not w.pending_actions)
            w.send('sim_load', 10000)
            self.click(g.output)
            self.wait(lambda: w.status.output == 2 and not w.pending_actions)
            self.assertFalse(g.capture.isEnabled())
            self.assertIn('请勾选', g.instructions.text())
            self.assertEqual(g.capture.toolTip(), g.instructions.text())
            self.assertLessEqual(abs(g.capture.mapTo(w, g.capture.rect().center()).y()-
                                     g.stable.mapTo(w, g.stable.rect().center()).y()), 1)
            w.pending_actions['voltage'] = (1000000,)
            w.update_controls()
            self.assertIn('等待完成', g.instructions.text())
            w.pending_actions.pop('voltage')
            w.update_controls()
            g.reference.setValue(110)
            g.stable.setChecked(True)
            self.click(g.capture)
            self.assertIsNone(e.busy)
            self.assertIn('1%', e.feedback.text())
            self.assertNotIn('cal_selfload_capture', [r[0] for r in w.mailbox.results])
            w.status_host = time.monotonic()-2
            w.update_controls()
            self.assertFalse(g.capture.isEnabled())
            self.assertFalse(g.compute.isEnabled())
            self.assertFalse(e.write_button.isEnabled())

    def test_calibration_real_capture_fit_commit_and_live_interlocks_in_demo(self):
        w = self.window
        w.navigate(2)
        e = w.cal_editor
        self.assertFalse(e.capture_button.isEnabled())
        self.click(e.acquire)
        self.wait(lambda: w.status.owner == 1 and not w.pending_actions)
        self.click(e.output)
        self.wait(lambda: w.status.output == 2 and not w.pending_actions)
        for i, voltage in enumerate((2.0, 4.0)):
            e.target.setValue(voltage)
            self.click(e.apply_target)
            self.wait(lambda: w.status.setpoint_uV == int(voltage*1e6) and not w.pending_actions)
            e.reference.setValue(voltage)
            self.click(e.capture_button)
            self.assertFalse(e.capture_button.isEnabled())
            self.assertFalse(e.apply_target.isEnabled())
            self.wait(lambda: w.worker.capture is not None)
            self.assertEqual(w.worker.session.ads_interval_us, 100000)
            self.wait(lambda: len(e.points) == i+1 and not e.busy)
            self.wait(lambda: w.worker.session.ads_interval_us == 10000)
            self.assertGreater(e.points[-1].count_fast, 100)
            self.assertGreater(e.points[-1].count_ads, 8)
        self.click(e.fit_button)
        self.assertIsNotNone(e.candidate, e.feedback.text())
        self.assertEqual(len(e.report), 2)
        self.assertFalse(e.write_button.isEnabled())  # Output still ON.
        e.tabs.setCurrentIndex(0)
        self.click(e.output)
        self.wait(lambda: w.status.output == 0 and not w.pending_actions and e.write_button.isEnabled())
        with tempfile.TemporaryDirectory() as tmp:
            w.record_dir = Path(tmp)
            w.send('record_start', str(Path(tmp)/'capture.csv'))
            self.wait(lambda: w.recording and w.recording['state'] == 'recording')
            self.assertFalse(e.write_button.isEnabled())
            w.send('record_stop')
            self.wait(lambda: w.recording['state'] == 'complete' and e.write_button.isEnabled())
            with patch('power_utrace_studio.calibration_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
                self.click(e.write_button)
                self.assertEqual(e.busy, 'write')
                self.assertFalse(e.capture_button.isEnabled())
                self.assertFalse(e.output.isEnabled())
                self.wait(lambda: not e.busy and w.metadata['calibration']['revision'] == 1)
            self.assertEqual(len(list((Path(tmp)/'CalibrationBackups'/'DEMO').glob('*.json'))), 1)
        self.assertIn('读回验证', e.feedback.text())
        self.assertEqual(w.status.output, 0)
        self.assertFalse(e.points)
        self.assertFalse(e.write_button.isEnabled())
        self.assertTrue(e.capture_button.isEnabled())

    def test_calibration_project_load_checks_identity_and_does_not_write(self):
        from test_calibration import voltage_points
        w = self.window
        e = w.cal_editor
        e.points = voltage_points()
        e.refresh_points()
        e.update_controls()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'points.json'
            with patch('power_utrace_studio.calibration_ui.QFileDialog.getSaveFileName', return_value=(str(path), '')):
                e.save_project()
            document = json.loads(path.read_text(encoding='utf-8'))
            e.points.clear()
            with patch('power_utrace_studio.calibration_ui.QFileDialog.getOpenFileName', return_value=(str(path), '')):
                e.load_project()
            self.assertEqual(len(e.points), 3)
            bad = bytearray.fromhex(document['base_hex'])
            bad[16] ^= 1
            document['base_hex'] = bad.hex()
            path.write_text(json.dumps(document), encoding='utf-8')
            with patch('power_utrace_studio.calibration_ui.QFileDialog.getOpenFileName', return_value=(str(path), '')):
                e.load_project()
            self.assertIn('不匹配', e.feedback.text())
            self.assertEqual(len(e.points), 3)
        self.assertNotIn(0x0502, [f.opcode for f in w.worker.session.transport.requests])
        self.assertEqual(w.status.owner, 0)

    def test_calibration_measured_voltage_range_independent_of_output_target(self):
        e = self.window.cal_editor
        e.reference.setValue(4.5002)
        self.assertEqual(e.reference.value(), 4.5002)
        self.assertEqual(e.target.maximum(), 4.5)
        e.kind.setCurrentIndex(1)
        e.voltage.setValue(4.5002)
        self.assertEqual(e.voltage.value(), 4.5002)
        e.kind.setCurrentIndex(0)
        self.assertEqual(e.reference.maximum(), 6.)

    def test_calibration_displays_mean_error_preserves_raw_sigma_and_highlights_failure(self):
        from test_calibration import noisy_current_points
        w = self.window
        w.navigate(2)
        e = w.cal_editor
        e.points = noisy_current_points()
        e.confirm_model.setChecked(True)
        e.fit()
        self.assertIsNotNone(e.candidate, e.feedback.text())
        self.assertEqual(e.points_table.horizontalHeaderItem(2).text(), '快速采样（码）')
        self.assertEqual(e.points_table.item(0, 2).text(), '312.3239 ± 0.428')
        self.assertEqual(e.points_table.item(0, 3).text(), '426.1765 ± 3.398')
        self.assertIn('原始 σ：14.009000', e.points_table.item(0, 3).toolTip())
        self.assertIn('N=17', e.points_table.item(0, 3).toolTip())
        self.assertEqual(e.points[0].std_ads, 14.009)
        e.points[0] = replace(e.points[0], count_ads=8)
        e.fit()
        self.assertIsNone(e.candidate)
        self.assertEqual(e.points_table.currentRow(), 0)
        self.assertIn('ADS', e.feedback.text())
        self.assertIn('均值标准误差', e.feedback.text())

    def test_calibration_residual_highlights_row_and_reference_edit_invalidates_fit(self):
        from test_calibration import residual_screenshot_points
        w=self.window;w.navigate(2);e=w.cal_editor
        e.points=residual_screenshot_points()
        e.fit()
        self.assertIn('第 4 点',e.feedback.text())
        self.assertEqual(e.points_table.currentRow(),3)
        self.assertTrue(e.edit_button.isEnabled())
        original=e.points[3]
        def accept_edit(value):
            dialog=QApplication.activeModalWidget()
            self.assertIsInstance(dialog,QDialog)
            dialog.findChild(QDoubleSpinBox,'PointReference').setValue(value)
            dialog.accept()
        # Only the operator's reference value changes; all raw statistics stay.
        QTimer.singleShot(0,lambda:accept_edit(3.9981))
        e.edit_point()
        self.assertEqual(e.points[3],replace(original,reference=3998100,voltage_uV=3998100))
        e.points_table.selectRow(5)
        QTimer.singleShot(0,lambda:accept_edit(4.5002))
        e.edit_point()
        self.assertEqual(e.points[-1].reference,4500200)
        e.fit()
        self.assertIsNotNone(e.candidate,e.feedback.text())
        e.points_table.selectRow(5)
        QTimer.singleShot(0,lambda:accept_edit(4.5003))
        e.edit_point()
        self.assertIsNone(e.candidate)
        self.assertEqual(e.preview_table.rowCount(),0)
        self.assertNotIn(0x0502,[f.opcode for f in w.worker.session.transport.requests])

    def test_negative_voltage_zero_preview_prompts_upgrade_for_older_firmware(self):
        from test_calibration import voltage_points
        w=self.window;e=w.cal_editor
        w.navigate(2)
        w.send('acquire')
        self.wait(lambda:w.status.owner==1 and not w.pending_actions)
        w.metadata['caps']['features'] &= ~0x400
        e.points=[replace(p,raw_fast=p.raw_fast-4) for p in voltage_points()]
        e.fit()
        self.assertIsNotNone(e.candidate,e.feedback.text())
        self.assertLess(struct.unpack_from('<f',e.candidate,180)[0],0)
        self.assertIn('v0.4.9',e.feedback.text())
        self.assertTrue(e.save_button.isEnabled())
        self.assertFalse(e.write_button.isEnabled())
        w.metadata['caps']['features'] |= 0x400
        e.update_controls()
        self.assertTrue(e.write_button.isEnabled())

    def test_calibration_backup_restore_is_preview_only_until_confirmed(self):
        from test_calibration import voltage_points
        from power_utrace_studio.calibration import build_candidate
        from power_utrace_studio.models import DeviceInfo, Capabilities
        w = self.window
        e = w.cal_editor
        current = w.metadata
        blob, _ = build_candidate(e.base, voltage_points(), 0, 0, False,
            DeviceInfo(**current['info']), Capabilities(**current['caps']))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'backup.json'
            path.write_text(json.dumps(dict(calibration=dict(raw_hex=blob.hex()))), encoding='utf-8')
            with patch('power_utrace_studio.calibration_ui.QFileDialog.getOpenFileName', return_value=(str(path), '')):
                e.restore_backup()
            self.assertEqual(e.candidate[48:], blob[48:])
            self.assertEqual(w.metadata['calibration']['revision'], 0)
            self.assertIn('尚未写入', e.feedback.text())
            self.assertFalse(e.write_button.isEnabled())  # Still LOCAL.
            bad = bytearray(blob)
            bad[16] ^= 1
            path.write_text(json.dumps(dict(calibration=dict(raw_hex=bad.hex()))), encoding='utf-8')
            with patch('power_utrace_studio.calibration_ui.QFileDialog.getOpenFileName', return_value=(str(path), '')):
                e.restore_backup()
            self.assertIn('UID', e.feedback.text())
        self.assertNotIn(0x0502, [f.opcode for f in w.worker.session.transport.requests])

    def test_calibration_failure_keeps_draft_and_stop_cancels_capture(self):
        from test_calibration import voltage_points
        w = self.window
        w.navigate(2)
        e = w.cal_editor
        self.click(e.acquire)
        self.wait(lambda: w.status.owner == 1 and not w.pending_actions)
        e.points = voltage_points()
        e.fit()
        original = w.worker.action
        def failure(name, args):
            if name == 'cal_write':
                raise RuntimeError('simulated calibration failure')
            return original(name, args)
        with patch.object(w.worker, 'action', side_effect=failure), \
             patch('power_utrace_studio.calibration_ui.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes):
            self.click(e.write_button)
            self.wait(lambda: not e.busy)
        self.assertIn('simulated calibration failure', e.feedback.text())
        self.assertEqual(len(e.points), 3)
        self.assertEqual(w.metadata['calibration']['revision'], 0)
        self.assertTrue(e.write_button.isEnabled())
        e.tabs.setCurrentIndex(0)
        self.click(e.output)
        self.wait(lambda: w.status.output == 2 and not w.pending_actions)
        e.reference.setValue(1.0)
        self.click(e.capture_button)
        self.wait(lambda: w.worker.capture is not None)
        self.click(e.output)
        self.wait(lambda: w.status.output == 0 and not e.busy)
        self.assertEqual(len(e.points), 3)
        self.assertIn('作废', e.feedback.text())

    def test_calibration_current_capture_requires_correct_range_and_model(self):
        w = self.window
        w.navigate(2)
        e = w.cal_editor
        self.click(e.acquire)
        self.wait(lambda: w.status.owner == 1 and not w.pending_actions)
        w.send('sim_load', 10000)
        self.wait(lambda: w.worker.session.transport.resistance == 10000)
        e.kind.setCurrentIndex(1)  # 400 uA, reference input is uA.
        self.assertFalse(e.capture_button.isEnabled())
        self.click(e.apply_range)
        self.wait(lambda: w.status.range_mode == 1 and w.status.range == 0 and not w.pending_actions)
        self.click(e.output)
        self.wait(lambda: w.status.output == 2 and not w.pending_actions)
        for i, v in enumerate((2., 3.)):
            e.target.setValue(v)
            self.click(e.apply_target)
            self.wait(lambda: w.status.setpoint_uV == round(v*1e6) and not w.pending_actions)
            e.reference.setValue(v*100)  # uA through a 10 kohm model load.
            e.voltage.setValue(v)
            self.click(e.capture_button)
            self.wait(lambda: len(e.points) == i+1 and not e.busy)
        self.click(e.fit_button)
        self.assertIn('自耗', e.feedback.text())
        self.assertIsNone(e.candidate)
        e.confirm_model.setChecked(True)  # Explicitly confirm zero self-load in DEMO.
        self.click(e.fit_button)
        self.assertIsNotNone(e.candidate, e.feedback.text())
        self.assertEqual([r['index'] for r in e.report], [0, 4])
        self.assertFalse(e.write_button.isEnabled())  # Must close output first.
        self.assertEqual(e.points[0].reference, 200000)

    def test_ui_uses_real_font_faces_with_complete_glyphs_and_unclipped_headings(self):
        w = self.window
        characters = (Path(__file__).resolve().parents[1]/'power_utrace_studio/assets/font-charset.txt').read_text(encoding='utf-8')
        for family, style, weight in (('Power uTrace UI', 'Regular', 400),
                                     ('Power uTrace UI SemiBold', 'Regular', 600),
                                     ('Power uTrace UI Bold', 'Regular', 700)):
            raw = QRawFont.fromFont(QFont(family, 10, weight))
            self.assertEqual(struct.unpack_from('>H', bytes(raw.fontTable('OS/2')), 4)[0], weight)
            missing = [ch for ch in characters if not raw.supportsCharacter(ord(ch))]
            self.assertFalse(missing, (family, style, missing))
        for size in ((1440, 900), (1100, 720)):
            w.resize(*size)
            for index in range(w.pages.count()):
                w.navigate(index)
                self.app.processEvents()
                if index == 2:
                    for control in (w.cal_editor.fit_button, w.cal_editor.write_button, w.cal_editor.feedback):
                        self.assertTrue(w.rect().contains(control.mapTo(w, control.rect().center())), control.objectName())
                widgets = [*w.findChildren(QLabel), w.connect_button, w.off_button, w.target]
                for widget in widgets:
                    if not widget.isVisible():
                        continue
                    raw = QRawFont.fromFont(widget.font())
                    self.assertEqual(struct.unpack_from('>H', bytes(raw.fontTable('OS/2')), 4)[0],
                                     int(widget.font().weight()), widget.objectName())
                    if widget.objectName() in ('SectionTitle', 'Title'):
                        self.assertGreaterEqual(widget.height(), widget.sizeHint().height())

    def test_waveform_navigation_zoom_pan_and_reset(self):
        chart = self.window.chart
        self.assertEqual(chart.seconds, 10)
        chart.zoom_time(0.5, 0.5)
        self.assertEqual(chart.seconds, 5)
        self.assertGreater(chart.end_offset_s, 0)
        chart.pan_time(0.5)
        self.assertGreater(chart.end_offset_s, 2.5)
        chart.go_live()
        self.assertEqual(chart.end_offset_s, 0)
        chart.zoom_y(0.8)
        self.assertIsNotNone(chart.y_limits)
        chart.auto_y()
        self.assertIsNone(chart.y_limits)
        chart.reset_view()
        self.assertEqual((chart.seconds, chart.end_offset_s, chart.y_limits), (10, 0, None))

    def test_control_feedback_waits_for_device_ack_and_reports_failure(self):
        w = self.window
        allow = threading.Event()
        action = w.worker.action
        def delayed(name, args):
            if name == 'acquire':
                allow.wait(3)
            if name == 'voltage':
                raise RuntimeError('test rejected voltage')
            return action(name, args)
        try:
            with patch.object(w.worker, 'action', side_effect=delayed):
                self.click(w.acquire_button)
                self.assertEqual(w.status.owner, 0)
                self.assertIn('正在启用', w.acquire_button.text())
                self.assertEqual(w.acquire_button.property('controlState'), 'pending')
                self.assertFalse(w.acquire_button.isEnabled())
                self.assertFalse(w.output_button.isEnabled())
                allow.set()
                self.wait(lambda: not w.pending_actions and w.status.owner == 1)
                self.assertEqual(w.acquire_button.property('controlState'), 'remote')
                self.assertIn('已启用', w.control_feedback.text())
                before = w.status.setpoint_uV
                w.target.setValue(3.3)
                self.click(w.apply_voltage)
                self.assertEqual(w.apply_voltage.text(), '正在应用…')
                self.assertFalse(w.apply_voltage.isEnabled())
                self.wait(lambda: 'voltage' not in w.pending_actions)
                self.assertEqual(w.status.setpoint_uV, before)
                self.assertTrue(w.dirty_voltage)
                self.assertEqual(w.apply_voltage.text(), '应用失败')
                self.assertEqual(w.control_feedback.property('level'), 'error')
        finally:
            allow.set()

    def test_output_button_press_and_confirmed_state_have_distinct_visuals(self):
        w = self.window
        self.click(w.acquire_button)
        self.wait(lambda: w.status.owner == 1 and not w.pending_actions)
        button = w.output_button
        normal = button.grab().toImage().pixelColor(8, 8)
        QTest.mousePress(button, Qt.MouseButton.LeftButton)
        pressed = button.grab().toImage().pixelColor(8, 8)
        self.assertNotEqual(pressed, normal)
        QTest.mouseRelease(button, Qt.MouseButton.LeftButton)
        self.assertEqual(button.property('controlState'), 'pending')
        self.assertIn('正在开启', button.text())
        self.wait(lambda: w.status.output == 2 and not w.pending_actions)
        self.assertEqual(button.property('controlState'), 'on')
        self.assertEqual(button.text(), '关闭输出')
        self.click(button)
        self.wait(lambda: w.status.output == 0 and not w.pending_actions)
        self.assertEqual(button.text(), '开启输出')
        self.assertEqual(button.property('controlState'), '')

    def test_queue_rejection_clears_pending_feedback_and_keeps_stop_available(self):
        w = self.window
        with patch.object(w.worker, 'submit', return_value=False):
            w.send('acquire')
        self.assertFalse(w.pending_actions)
        self.assertIn('命令队列已满', w.control_feedback.text())
        self.assertEqual(w.control_feedback.property('level'), 'error')
        self.assertTrue(w.acquire_button.isEnabled())
        self.assertTrue(w.off_button.isEnabled())

    def test_observation_control_recording_pause_and_release(self):
        w = self.window
        self.assertIn("演示模式", w.badge.text())
        self.assertFalse(w.apply_voltage.isEnabled())
        self.assertFalse(w.output_button.isEnabled())
        self.click(w.acquire_button)
        self.wait(lambda: w.status.owner == 1)
        w.target.setValue(3.3)
        self.click(w.apply_voltage)
        self.wait(lambda: w.status.setpoint_uV == 3300000)
        w.navigate(2)
        w.calibration_tabs.setCurrentIndex(2)
        w.range_choice.setCurrentIndex(3)
        self.click(w.apply_range)
        self.wait(lambda: w.status.range_mode == 1 and w.status.range == 2)
        w.navigate(0)
        self.click(w.output_button)
        self.wait(lambda: w.status.output == 2)
        self.assertFalse(w.off_button.isVisible())
        self.assertEqual(w.stop_shortcut.key().toString(), "Esc")
        self.wait(lambda: w.fresh_sample(2) and w.fresh_sample(2).current_nA > 1e6)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"demo.csv"
            w.send("record_start", str(path))
            self.wait(lambda: w.recording and w.recording["state"] == "recording")
            self.click(w.pause_button)
            before = len(w.chart.history[1])
            self.wait(lambda: w.recording["rows"] > 500)
            self.assertTrue(w.chart.paused)
            self.assertGreater(len(w.chart.history[1]), before)
            w.send("record_stop")
            self.wait(lambda: w.recording["state"] == "complete")
            with path.open(encoding="utf-8-sig", newline="") as source:
                rows = list(csv.DictReader(source))
            self.assertGreater(len(rows), 500)
            self.assertTrue(all(r["current_A"] == "" for r in rows))
            self.assertTrue(any(r["estimated_current_A"] for r in rows))
            metadata = json.loads(path.with_suffix(".meta.json").read_text(encoding="utf-8"))
            self.assertEqual(metadata["state"], "complete")
            self.assertTrue(metadata["demo"])
            self.assertEqual(metadata["application"], APPLICATION_NAME)
            self.assertEqual(metadata["application_version"], __version__)
            self.assertEqual(metadata["developer"], DEVELOPER)
        self.click(w.pause_button)
        artifacts = Path(__file__).resolve().parents[1]/"artifacts"
        artifacts.mkdir(exist_ok=True)
        QTest.qWait(80)
        self.assertTrue(w.grab().save(str(artifacts/"power-utrace-demo-v0.1.5.png")))
        w.navigate(2)
        QTest.qWait(80)
        self.assertTrue(w.grab().save(str(artifacts/"power-utrace-advanced-v0.1.5.png")))
        w.navigate(3)
        QTest.qWait(80)
        self.assertTrue(w.grab().save(str(artifacts/"power-utrace-developer-v0.1.5.png")))
        w.navigate(0)
        self.click(w.acquire_button)
        self.wait(lambda: w.status.owner == 0 and w.status.output == 0)
        self.assertFalse(w.off_button.isVisible())

    def test_display_stale_data_and_import_do_not_replace_active_recorder(self):
        w = self.window
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"demo.csv"
            w.send("record_start", str(path))
            self.wait(lambda: w.recording is not None)
            active = dict(w.recording)
            w.update_recording(dict(path="other.csv", state="complete", rows=12), active=False)
            self.assertEqual(w.recording, active)
            w.send("record_stop")
            self.wait(lambda: w.recording["state"] == "complete")
        self.wait(lambda: bool(w.samples))
        previous = w.current.value.text()
        w.status_host = time.monotonic()-2
        self.assertIsNone(w.fresh_sample(1))
        w.update_readings()
        w.update_controls()
        self.assertEqual(w.current.value.text(), previous)
        self.assertFalse(w.output_button.isEnabled())

    def test_main_current_uses_only_ads_even_when_fast_is_valid(self):
        from power_utrace_studio.models import Sample, I_CLIPPED
        from power_utrace_studio.worker import Mailbox
        w = self.window
        self.wait(lambda: w.status is not None)
        now = time.monotonic()
        w.status = replace(w.status, t_us=1_000_000, range=0)
        w.status_host = now
        fast = Sample(1_000_000, 1_000_000, None, 1, w.status.range,
                      0, 0, 0, w.status.config_rev, w.status.cal_rev,
                      current_nA=9_876_543, voltage_uV=3_300_000)
        ads = replace(fast, source=2, current_nA=11_075)
        with patch('power_utrace_studio.window.time.monotonic', return_value=now):
            w.last_ads_current = None
            w.current_filter.clear()
            w.samples = {1: (fast, now)}
            w.update_readings()
            self.assertEqual(w.current.value.text(), "—")
            w.samples[2] = (replace(ads, current_nA=None), now)
            w.update_readings()
            self.assertEqual(w.current.value.text(), "—")
            w.samples[2] = (ads, now)
            w.update_readings()
            cases = (
                ("missing ADS", None),
                ("invalid ADS", (replace(ads, current_nA=None), now)),
                ("clipped ADS", (replace(ads, current_nA=None, quality=I_CLIPPED), now)),
                ("host stale ADS", (ads, now-1)),
                ("device stale ADS", (replace(ads, t_us=1), now)),
                ("old revision ADS", (replace(ads, config_rev=ads.config_rev+1), now)),
            )
            for name, entry in cases:
                with self.subTest(name=name):
                    w.samples = {1: (fast, now)}
                    if entry:
                        w.samples[2] = entry
                    w.update_readings()
                    self.assertEqual(w.current.value.text(), "11.1")
                    self.assertEqual(w.current.unit.text(), "µA")
                    self.assertEqual(w.current.subtitle.text(), "保持上次读数")
                    self.assertNotEqual(w.voltage.value.text(), "—")
            w.samples = {2: (replace(ads, t_us=1_100_000, current_nA=22_150), now)}
            w.update_readings()
            self.assertEqual(w.current.value.text(), "16.6")
            # A valid sample followed by an invalid one in the same UI batch is kept.
            mailbox = Mailbox()
            mailbox.append([replace(ads, t_us=1_120_000, current_nA=None),
                            replace(ads, t_us=1_130_000, current_nA=0),
                            replace(ads, t_us=1_140_000, current_nA=None)])
            with patch.object(w, 'mailbox', mailbox):
                w.tick()
            self.assertEqual(w.current.value.text(), "0.0")
            w.samples.clear()
            w.update_readings()
            self.assertEqual(w.current.value.text(), "0.0")
            w.connected = False
            w.update_readings()
            self.assertEqual(w.current.value.text(), "—")
            w.connected = True
            w.samples = {1: (fast, now)}
            w.update_readings()
            self.assertEqual(w.current.value.text(), "—")

    def test_stop_cancels_older_queued_enable_requests(self):
        w = self.window
        self.click(w.acquire_button)
        self.wait(lambda: w.status.owner == 1)
        w.send("on")
        w.send("off")
        self.wait(lambda: "操作完成：off" in w.logs.toPlainText())
        QTest.qWait(250)
        self.app.processEvents()
        self.assertEqual(w.status.output, 0)
        self.assertEqual(w.worker.session.transport.output, 0)
        ops = list(w.worker.session.transport.requests)
        stops = [i for i, f in enumerate(ops) if f.opcode == 0x0104 and f.payload == bytes(4)]
        self.assertTrue(stops)
        self.assertFalse(any(f.opcode == 0x0104 and f.payload[0] for f in ops[stops[-1]+1:]))

    def test_manual_overload_holds_ads_current_and_no_false_power(self):
        w = self.window
        self.click(w.acquire_button)
        self.wait(lambda: w.status.owner == 1)
        w.navigate(2)
        w.calibration_tabs.setCurrentIndex(2)
        w.range_choice.setCurrentIndex(1)
        self.click(w.apply_range)
        self.wait(lambda: w.status.range_mode == 1 and w.status.range == 0)
        w.navigate(0)
        self.wait(lambda: w.fresh_sample(2) and w.fresh_sample(2).current_nA is not None)
        previous = w.current.value.text()
        self.click(w.output_button)
        self.wait(lambda: w.status.output == 2 and w.fresh_sample(2)
                  and w.fresh_sample(2).current_nA is None and w.power.value.text() == "—")
        self.assertEqual(w.current.value.text(), previous)
        self.assertEqual(w.power.value.text(), "—")

    def test_manual_range_is_advanced_only_and_overview_can_restore_auto(self):
        w = self.window
        self.assertFalse(w.range_choice.isVisible())
        self.assertFalse(w.apply_range.isVisible())
        self.assertFalse(w.auto_range_button.isVisible())
        w.navigate(2)
        self.assertFalse(w.range_choice.isVisible())
        w.calibration_tabs.setCurrentIndex(2)
        self.assertTrue(w.range_choice.isVisible())
        self.assertFalse(w.apply_range.isEnabled())
        w.navigate(0)
        self.click(w.acquire_button)
        self.wait(lambda: w.status.owner == 1)
        w.navigate(2)
        w.calibration_tabs.setCurrentIndex(2)
        w.range_choice.setCurrentIndex(3)
        self.click(w.apply_range)
        self.wait(lambda: w.status.range_mode == 1 and w.status.range == 2)
        w.navigate(0)
        self.assertFalse(w.range_choice.isVisible())
        self.assertTrue(w.auto_range_button.isVisible())
        self.assertIn("工程手动", w.range_label.text())
        QTest.qWait(80)
        self.assertGreaterEqual(w.auto_range_button.height(), 30)
        artifacts = Path(__file__).resolve().parents[1]/"artifacts"
        self.assertTrue(w.grab().save(str(artifacts/"power-utrace-manual-v0.1.3.png")))
        self.click(w.auto_range_button)
        self.wait(lambda: w.status.range_mode == 0)
        self.assertFalse(w.auto_range_button.isVisible())
        self.assertIn("自动量程", w.range_label.text())
        self.assertEqual(w.status.output, 0)

    def test_browsing_advanced_settings_never_applies_a_range_or_acquires(self):
        w = self.window
        before = len(w.worker.session.transport.requests)
        w.navigate(2)
        w.calibration_tabs.setCurrentIndex(2)
        w.range_choice.setCurrentIndex(4)
        w.navigate(0)
        self.app.processEvents()
        later = list(w.worker.session.transport.requests)[before:]
        self.assertFalse(any(f.opcode in (0x0101, 0x0104, 0x0105) for f in later))
        self.assertEqual(w.status.range_mode, 0)
        self.assertEqual(w.status.output, 0)

    def test_branding_and_clean_ui_preserve_underlying_quality(self):
        w = self.window
        self.wait(lambda: w.fresh_sample(2) is not None)
        self.assertEqual(w.windowTitle(), f"{APPLICATION_NAME} {__version__}")
        self.assertFalse(w.company_logo.pixmap().isNull())
        self.assertFalse(w.windowIcon().isNull())
        self.assertLessEqual(w.company_logo.pixmap().width(), 80)
        self.assertLessEqual(w.company_logo.pixmap().height(), 35)
        self.assertEqual(w.developer_label.text().replace("\n", ""), DEVELOPER)
        self.assertEqual(w.about_developer.text(), DEVELOPER)
        for index in range(w.pages.count()):
            w.navigate(index)
            self.app.processEvents()
            for widget in w.findChildren(QLabel):
                self.assertNotRegex(widget.text(), r"未校准|估算|UNCAL")
        self.wait(lambda: w.fresh_sample(2) is not None)
        sample = w.fresh_sample(2)
        self.assertTrue(sample.estimated_i and sample.estimated_v)
        self.assertFalse(sample.valid_i or sample.valid_v)
        self.assertEqual(w.status.cal_rev, 0)
        self.assertEqual(w.energy.value.text(), "—")
        self.assertEqual(w.status.output, 0)

    def test_clean_ui_preserves_demo_fault_and_stale_banners(self):
        w = self.window
        self.assertIn("演示数据", w.banner.text())
        w.metadata["demo"] = False
        w.update_controls()
        self.assertFalse(w.banner.isVisible())
        w.status = replace(w.status, fault_flags=1)
        w.update_controls()
        self.assertTrue(w.banner.isVisible())
        self.assertIn("保护已触发", w.banner.text())
        w.status_host = time.monotonic()-2
        w.update_controls()
        self.assertIn("已过期", w.banner.text())
        self.assertFalse(w.output_button.isEnabled())

    def test_customer_view_keeps_diagnostics_separate_and_output_accessible(self):
        w = self.window
        self.assertEqual(w.chart.visible_sources, {2})
        self.assertFalse(w.fast_toggle.isChecked())
        self.assertFalse(w.fast_reading.isVisible())
        self.assertFalse(w.stream_info.isVisible())
        self.assertFalse(w.demo_button.isVisible())
        self.assertFalse(w.clear_fault.isVisible())
        self.click(w.acquire_button)
        self.wait(lambda: w.status.owner == 1 and not w.pending_actions)
        self.click(w.output_button)
        self.wait(lambda: w.status.output == 2 and not w.pending_actions)
        w.resize(1100, 720)
        self.app.processEvents()
        # Compact layout must leave the primary stop action on screen and
        # never paint the graph over the recording or tools below it.
        point = w.output_button.mapTo(w, w.output_button.rect().center())
        self.assertTrue(w.rect().contains(point))
        chart_bottom = w.chart.mapTo(w, w.chart.rect().bottomLeft()).y()
        tools_top = w.view_tools_toggle.mapTo(w, w.view_tools_toggle.rect().topLeft()).y()
        self.assertLess(chart_bottom, tools_top)
        w.navigate(3)
        w.device_tabs.setCurrentIndex(2)
        self.assertTrue(w.fast_reading.isVisible())
        self.assertTrue(w.stream_info.isVisible())
        w.navigate(0)
        self.click(w.output_button)
        self.wait(lambda: w.status.output == 0)

    def test_record_summary_handles_missing_or_malformed_metadata(self):
        w = self.window
        w.navigate(1)
        self.assertTrue(w.records_empty.isVisible())
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'measurement.csv'
            path.write_text('device_time_us,current_A\n1,0.001\n', encoding='utf-8')
            w.update_recording(dict(path=str(path),state='complete',rows=1), active=False)
            w.inspect_record(0)
            self.assertIn('measurement.csv',w.record_detail.toPlainText())
            self.assertNotIn('device_time_us',w.record_detail.toPlainText())
            self.assertTrue(w.record_technical.isVisible())
            self.assertFalse(w.record_raw_detail.isVisible())
            self.click(w.record_details_toggle)
            self.assertTrue(w.record_raw_detail.isVisible())
            path.with_suffix('.meta.json').write_text('{invalid metadata',encoding='utf-8')
            w.inspect_record(0)
            self.assertIn('已保存',w.record_detail.toPlainText())
            self.assertFalse(w.record_raw_detail.isVisible())
            path.unlink()
            w.inspect_record(0)
            self.assertIn('无法读取文件',w.record_detail.toPlainText())
            self.assertFalse(w.record_technical.isVisible())

    def test_customer_fault_state_preserves_clear_interlock_and_stop(self):
        w = self.window
        w.status = replace(w.status, fault_flags=1, output=4)
        w.update_controls()
        self.assertTrue(w.clear_fault.isVisible())
        self.assertFalse(w.clear_fault.isEnabled())  # Observer cannot clear.
        self.assertIn('保护已触发', w.banner.text())
        self.assertEqual(w.output_state.text(), '故障关断')
        w.status = replace(w.status, owner=1)
        w.update_controls()
        self.assertTrue(w.clear_fault.isEnabled())
        self.assertFalse(w.output_button.isEnabled())
        w.status_host = time.monotonic()-2
        w.update_controls()
        self.assertFalse(w.clear_fault.isEnabled())

    def test_firmware_update_requires_selected_bootloader_and_safety_confirmation(self):
        w = self.window
        w.navigate(3)
        self.assertIn("固件更新", [item.text() for item in w.findChildren(QLabel)])
        self.assertFalse(w.firmware_choose.isEnabled())
        w.firmware_ports_combo.addItem("COM99 · Power-uTrace Bootloader", "COM99")
        w.firmware_safe_check.setChecked(True)
        self.assertFalse(w.firmware_choose.isEnabled())  # Never start while the meter session owns a port.
        self.assertFalse(w.firmware_enter.isEnabled())  # DEMO never resets hardware.

    def test_software_boot_entry_disconnects_measurement_and_selects_verified_port(self):
        w = self.window
        w.navigate(3)
        # Present the connected board's real capability without touching hardware.
        w.metadata['demo'] = False
        w.metadata['port'] = 'COM_APP'
        w.metadata['caps']['features'] |= 0x200
        w.update_controls()
        self.assertTrue(w.firmware_enter.isEnabled())
        transport = BootEntryTransport()
        transport.output = 2
        ports = [dict(port='COM_BOOT', label='USB Serial Device', matching=True, bootloader_candidate=True)]
        with patch('power_utrace_studio.window.QMessageBox.question', return_value=QMessageBox.StandardButton.Cancel):
            w.enter_firmware_mode()
        self.assertIsNone(w.firmware_entry)
        self.assertTrue(w.connected)
        with patch('power_utrace_studio.window.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes), \
             patch('power_utrace_studio.worker.SerialTransport', return_value=transport), \
             patch('power_utrace_studio.worker.wait_for_bootloader', return_value='COM_BOOT'), \
             patch('power_utrace_studio.window.discover_ports', return_value=ports):
            w.enter_firmware_mode()
            self.assertFalse(w.connect_button.isEnabled())
            self.assertFalse(w.demo_button.isEnabled())
            self.wait(lambda: w.worker is None and w.firmware_worker is None)
        self.assertEqual(w.firmware_state, 'ready')
        self.assertEqual(w.firmware_ports_combo.currentData(), 'COM_BOOT')
        self.assertEqual(transport.output, 0)
        self.assertTrue(w.firmware_safe_check.isEnabled())
        self.assertFalse(w.firmware_safe_check.isChecked())
        self.assertFalse(w.firmware_choose.isEnabled())
        self.assertTrue(w.connect_button.isEnabled())

    def test_software_boot_entry_rejects_changed_device_identity(self):
        w = self.window
        w.metadata['demo'] = False
        w.metadata['caps']['features'] |= 0x200
        w.metadata['info']['uid'] = 'WRONG_UID'
        w.update_controls()
        transport = BootEntryTransport()
        with patch('power_utrace_studio.window.QMessageBox.question', return_value=QMessageBox.StandardButton.Yes), \
             patch('power_utrace_studio.worker.SerialTransport', return_value=transport), \
             patch('power_utrace_studio.worker.wait_for_bootloader') as discover:
            w.enter_firmware_mode()
            self.wait(lambda: w.worker is None and w.firmware_worker is None)
        self.assertEqual(w.firmware_state, 'failed')
        self.assertIn('身份已改变', w.firmware_status.text())
        discover.assert_not_called()
        self.assertNotIn(0x0601, [f.opcode for f in transport.requests])

    def test_firmware_update_worker_success_and_failure_restore_controls(self):
        w = self.window
        w.disconnect()
        self.wait(lambda: w.worker is None)
        w.navigate(3)
        for fail in (False, True):
            with self.subTest(fail=fail), tempfile.TemporaryDirectory() as tmp:
                image = Path(tmp)/'application.bin'
                image.write_bytes(update_tests.FirmwareUpdateTests().image())
                port = update_tests.FakeBootloaderPort()
                port_name = 'COM99'
                with patch('power_utrace_studio.window.discover_ports', return_value=[dict(
                        port=port_name, label='USB Serial Device', matching=True, bootloader_candidate=True)]):
                    w.refresh_firmware_ports()
                    w.firmware_safe_check.setChecked(True)
                    self.assertTrue(w.firmware_choose.isEnabled())
                    serial_args = dict(side_effect=OSError('test disconnect')) if fail else dict(return_value=port)
                    with patch('serial.Serial', **serial_args), \
                         patch('power_utrace_studio.window.QFileDialog.getOpenFileName', return_value=(str(image), '')), \
                         patch('power_utrace_studio.window.QMessageBox.warning', return_value=QMessageBox.StandardButton.Yes):
                        w.choose_firmware()
                        self.assertFalse(w.connect_button.isEnabled())
                        self.assertFalse(w.demo_button.isEnabled())
                        w.connect_port('DEMO')
                        self.assertIsNone(w.worker)
                        self.wait(lambda: w.firmware_worker is None)
                    self.assertEqual(w.firmware_state, 'failed' if fail else 'complete')
                    self.assertTrue(w.connect_button.isEnabled())
                    self.assertTrue(w.firmware_choose.isEnabled())
                    if not fail:
                        self.assertEqual(w.firmware_progress.value(), 100)
                        self.assertTrue(port.closed)


if __name__ == "__main__":
    unittest.main(verbosity=2)
