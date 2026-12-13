"""End-user guide for equal-current measurements at several voltages."""
from .i18n import tr, add_tab, bind_caption, caption, translated_checkbox
from dataclasses import asdict
import json
from pathlib import Path

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QComboBox, QDoubleSpinBox, QTableWidgetItem, QFileDialog, QMessageBox, QTabWidget)

from .models import RANGE_NAMES, FULL_SCALES, DeviceInfo, Capabilities
from .calibration import validate_blob
from .selfload import SelfloadPoint, fit_selfload


class SelfloadGuide(QWidget):
    def __init__(self, editor, button, label):
        super().__init__(editor)
        self.editor, self.points, self.result = editor, [], None
        self.last_context = None
        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        self.pages = QTabWidget()
        layout.addWidget(self.pages)
        collect = QWidget()
        layout = QVBoxLayout(collect)
        add_tab(self.pages, collect, caption('逐点测量'))
        layout.addWidget(label(caption('电流表串联外部负载。建议测量 1、2、3、4 V，每次调整负载保持同电流；至少三个电压，总跨度 ≥ 1.5 V。不要仅用同一个固定电阻改变电压。'), 'Muted', True))
        self.instructions = label('', 'ControlFeedback', True)
        controls = QHBoxLayout()
        self.range = QComboBox()
        self.range.addItems(RANGE_NAMES)
        controls.addWidget(self.range)
        self.apply_range = button(caption('固定此量程'), self.set_range)
        self.acquire = button(caption('启用电脑控制'), lambda: editor.host.send('acquire'))
        self.output = button(caption('开启输出'), editor.toggle_output, 'Primary')
        for w in (self.apply_range, self.acquire, self.output):
            controls.addWidget(w)
        layout.addLayout(controls)
        grid = QGridLayout()
        grid.addWidget(label(caption('下一测量电压')), 0, 0)
        self.target = QDoubleSpinBox()
        self.target.setDecimals(3)
        self.target.setRange(1, 4.5)
        self.target.setValue(1)
        self.target.setSuffix(' V')
        grid.addWidget(self.target, 0, 1)
        self.apply_target = button(caption('应用电压'), self.set_target)
        grid.addWidget(self.apply_target, 0, 2)
        grid.addWidget(label(caption('标准表实测电流')), 1, 0)
        self.reference = QDoubleSpinBox()
        self.reference.setDecimals(6)
        self.reference.setRange(.000001, 400)
        self.reference.setValue(100)
        self.reference.setSuffix(' µA')
        grid.addWidget(self.reference, 1, 1)
        self.capture = button(caption('采集此点（10 秒）'), self.start_capture, 'Primary')
        self.stable = translated_checkbox(caption('负载及标准表读数已稳定'))
        bind_caption(self.stable, 'setToolTip', caption('确认已调整负载并填写当前标准表实测电流；采集期间保持接线和负载不变。'))
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        layout.addStretch()
        review = QWidget()
        layout = QVBoxLayout(review)
        add_tab(self.pages, review, caption('测量结果（0）'))
        layout.addWidget(button(caption('继续测量下一电压…'), lambda: self.pages.setCurrentIndex(0)))
        self.table = editor.host.table((caption('实测电压'), caption('标准表电流'), caption('设备平均电流'), caption('原误差'), caption('补偿后预计误差')))
        self.table.verticalHeader().show()
        self.table.setMinimumHeight(110)
        layout.addWidget(self.table, 1)
        self.keep_reference = translated_checkbox(caption('保持最低电压点的原读数，仅修正电压相关偏差'))
        self.keep_reference.setChecked(True)
        bind_caption(self.keep_reference, 'setToolTip', caption('取消勾选将同时修正拟合出的固定偏差。固定偏差可能包含零点和参考表误差，不能据此认定为物理自耗。'))
        layout.addWidget(self.keep_reference)
        tools = QHBoxLayout()
        self.compute = button(caption('计算并预览补偿'), self.calculate, 'Primary')
        self.delete = button(caption('删除选中点'), self.delete_points)
        self.save = button(caption('保存测量…'), self.save_points)
        self.load = button(caption('载入测量…'), self.load_points)
        self.cancel = button(caption('取消采集'), lambda: editor.host.worker.submit('cal_cancel'))
        for w in (self.delete, self.save, self.load):
            tools.addWidget(w)
        layout.addLayout(tools)
        self.summary = label(caption('电压由已校准的设备自动采集；电流取精密采样的原始数据均值，不使用页面滤波值。'), 'Muted', True)
        layout.addWidget(self.summary)
        layout.addWidget(label(caption('计算结果需在另一电流和未参与计算的电压下复核，并检查其他档位。电压相关偏差也可能来自测量电路，不一定全部是物理自耗。'), 'Muted', True))
        self.range.currentIndexChanged.connect(self.range_changed)
        self.target.valueChanged.connect(self.unstable)
        self.reference.valueChanged.connect(self.unstable)
        self.stable.toggled.connect(editor.update_controls)
        self.keep_reference.toggled.connect(self.invalidate)
        self.table.itemSelectionChanged.connect(editor.update_controls)
        self.pages.currentChanged.connect(editor.update_controls)

    def invalidate(self, *args):
        self.result = None
        self.editor.invalidate()
        bind_caption(self.summary, 'setText', caption('测量数据尚未计算；修改测量点或计算方式后，请重新计算预览。'))
        self.refresh_table()

    def unstable(self, *args):
        self.stable.setChecked(False)
        self.editor.update_controls()

    def range_changed(self):
        scale = 1000 if self.range.currentIndex() == 0 else 1000000
        self.reference.setSuffix(' µA' if scale == 1000 else ' mA')
        self.reference.setMaximum(FULL_SCALES[self.range.currentIndex()]/scale)
        self.reference.setValue(FULL_SCALES[self.range.currentIndex()]*.25/scale)
        self.unstable()

    def set_range(self):
        self.unstable()
        self.editor.host.send('range', self.range.currentIndex()+1)

    def set_target(self):
        self.unstable()
        self.editor.host.send('voltage', round(self.target.value()*1e6))

    def start_capture(self):
        if not self.capture.isEnabled():
            return
        scale = 1000 if self.range.currentIndex() == 0 else 1000000
        refs = [p.reference_nA for p in self.points]+[self.reference.value()*scale]
        if max(refs)-min(refs) > sum(refs)/len(refs)*.01:
            self.editor.message(caption('标准表电流与已有测量点相差超过 1%，请调整负载后重新填写。'), 'error')
            return
        self.invalidate()
        self.editor.busy = 'selfload_capture'
        import time
        self.editor.capture_started = time.monotonic()
        self.editor.progress.setRange(0, 100)
        self.editor.progress.setValue(0)
        self.editor.progress.setVisible(True)
        self.editor.message(caption('正在采集 10 秒精密数据，请保持标准表读数和负载稳定…'))
        if not self.editor.host.worker.submit('cal_selfload_capture', self.reference.value()*scale,
                                              self.range.currentIndex(), self.editor.base):
            self.editor.handle(dict(state='error', message=tr('命令队列已满，请稍后重试')))
        self.editor.update_controls()

    def add_point(self, point):
        self.points.append(point)
        self.stable.setChecked(False)
        self.invalidate()
        # Suggest the next target; changing the device always requires a click.
        for voltage in (1, 2, 3, 4, 4.5):
            if voltage > point.voltage_uV/1e6+.25 and self.target.minimum() <= voltage <= self.target.maximum():
                self.target.setValue(voltage)
                break
        self.pages.setCurrentIndex(1)

    def clear(self):
        self.points.clear()
        self.result = None
        self.pages.setCurrentIndex(0)
        self.stable.setChecked(False)
        self.refresh_table()
        bind_caption(self.summary, 'setText', caption('电压由已校准的设备自动采集；电流取精密采样的原始数据均值，不使用页面滤波值。'))

    def refresh_table(self):
        bind_caption(self.pages, 'setTabText', caption('测量结果（{0}）', str(len(self.points))), 1)
        self.table.setRowCount(len(self.points))
        for row, p in enumerate(self.points):
            error = p.current_nA-p.reference_nA
            values = (f'{p.voltage_uV/1e6:.6f} V', f'{p.reference_nA/1000:.4f} µA',
                      f'{p.current_nA/1000:.4f} µA', f'{error/1000:+.4f} µA',
                      f'{self.result.after_nA[row]/1000:+.4f} µA' if self.result else '—')
            for col, value in enumerate(values):
                item = QTableWidgetItem(value)
                bind_caption(item, 'setToolTip', caption('精密电流 {0} 点，电压 {1} 点；电流均值标准误差 {2} µA。\n按独立样本估算，不包含标准表误差和全部相关噪声。', str(p.count), str(p.voltage_count), f'{p.stderr_nA / 1000:.4f}'))
                self.table.setItem(row, col, item)

    def calculate(self):
        self.pages.setCurrentIndex(1)
        self.invalidate()
        try:
            e = self.editor
            m = e.host.metadata
            result = fit_selfload(e.base, self.points, DeviceInfo(**m['info']),
                                  Capabilities(**m['caps']), self.keep_reference.isChecked())
            e.use_selfload_fit(result)
            self.result = result
            summary = caption('计算通过：电导 {0} pS，偏置 {1} nA；拟合残差 {2} µA。',
                              f'{result.conductance_pS:,}', f'{result.offset_nA:,}', f'{result.rms_nA / 1000:.4f}')
            correction = (caption(' 保留 {0} V 处的原读数，该处原误差约 {1} µA。',
                                  f'{result.reference_uV / 1000000.0:.6f}', f'{result.anchor_error_nA / 1000:+.4f}')
                          if self.keep_reference.isChecked() else caption(' 已同时修正线性模型的固定偏差。'))
            bind_caption(self.summary, 'setText', caption('{0}{1}', summary, correction))
            self.refresh_table()
        except (ValueError, TypeError, KeyError) as exc:
            self.editor.message(str(exc), 'error')
        self.editor.update_controls()

    def delete_points(self):
        rows = {item.row() for item in self.table.selectedItems()}
        self.points = [p for row, p in enumerate(self.points) if row not in rows]
        self.invalidate()

    def save_points(self):
        filename, _ = QFileDialog.getSaveFileName(self, tr('保存自耗测量'), str(self.editor.host.record_dir/'selfload_measurements.json'), tr('JSON 文件 (*.json)'))
        if filename:
            try:
                Path(filename).write_text(json.dumps(dict(format='Power-uTrace selfload 1',
                    base_hex=self.editor.base.hex(), points=[asdict(p) for p in self.points],
                    keep_reference=self.keep_reference.isChecked()), ensure_ascii=False, indent=2), encoding='utf-8')
                self.editor.message(caption('自耗测量已保存。'), 'success')
            except OSError as exc:
                self.editor.message(str(exc), 'error')

    def load_points(self):
        filename, _ = QFileDialog.getOpenFileName(self, tr('载入自耗测量'), str(self.editor.host.record_dir), tr('JSON 文件 (*.json)'))
        if not filename:
            return
        try:
            path = Path(filename)
            if path.stat().st_size > 2000000:
                raise ValueError(tr('测量文件过大'))
            data = json.loads(path.read_text(encoding='utf-8'))
            e = self.editor
            if (data['format'] != 'Power-uTrace selfload 1' or
                    bytes.fromhex(data['base_hex']) != e.base or
                    e.base.hex() != e.host.metadata['calibration']['raw_hex']):
                raise ValueError(tr('测量文件与当前设备或校准版本不匹配'))
            if not isinstance(data['keep_reference'], bool) or not isinstance(data['points'], list) or len(data['points']) > 500:
                raise ValueError(tr('测量文件格式错误'))
            points = [SelfloadPoint(**p) for p in data['points']]
            m = e.host.metadata
            cal = validate_blob(e.base, DeviceInfo(**m['info']), Capabilities(**m['caps']))
            for p in points:
                p.validate(cal)
            if self.points and QMessageBox.question(self, tr('载入自耗测量'), tr('替换当前测量点？请先保存需要保留的数据。'),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            self.points = points
            self.keep_reference.setChecked(data['keep_reference'])
            if points:
                self.range.setCurrentIndex(points[0].range)
            self.stable.setChecked(False)
            self.invalidate()
            e.message(caption('测量已载入，请重新计算预览；尚未写入设备。'), 'success')
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
            self.editor.message(caption('载入失败：{0}', str(exc)), 'error')

    def update_controls(self, ready, available, matching, recording):
        e, h = self.editor, self.editor.host
        context = (h.status.config_rev, h.status.range, h.status.output, h.status.owner) if ready else None
        if context != self.last_context:
            self.last_context = context
            self.stable.setChecked(False)
        for w in (self.range, self.reference, self.target, self.stable, self.keep_reference):
            w.setEnabled(not e.busy)
        self.range.setEnabled(not e.busy and not self.points)
        if h.metadata:
            self.target.setRange(h.metadata['caps']['voltage_min_uV']/1e6,
                                 h.metadata['caps']['voltage_max_uV']/1e6)
            self.target.setSingleStep(h.metadata['caps']['voltage_step_uV']/1e6)
        self.acquire.setEnabled(bool(ready and h.status.owner != 1 and not e.busy and not h.pending_actions))
        self.acquire.setText(e.acquire.text())
        self.apply_range.setEnabled(bool(available and h.status.output not in (1, 3)))
        self.apply_target.setEnabled(bool(available))
        self.output.setText(e.output.text())
        self.output.setEnabled(e.output.isEnabled())
        state = e.output.property('controlState')
        if self.output.property('controlState') != state:
            self.output.setProperty('controlState', state)
            self.output.style().unpolish(self.output)
            self.output.style().polish(self.output)
        range_ok = ready and h.status.range_mode and h.status.range == self.range.currentIndex()
        calibrated = False
        if h.metadata:
            cal = h.metadata['calibration']
            calibrated = bool(cal['revision'] and cal['flags'] & 1 and
                              cal['entries'][4+self.range.currentIndex()]['valid'] and cal['entries'][9]['valid'])
        if not ready:
            note = tr('设备状态已过期，请等待连接恢复。') if h.connected else tr('请先连接设备。')
        elif e.busy:
            note = (tr('正在采集，可随时关闭输出或取消；本点会作废。') if e.busy == 'selfload_capture'
                    else tr('请等待当前校准操作完成。'))
        elif h.pending_actions:
            note = tr('正在应用设备操作，请等待完成。')
        elif not calibrated:
            note = tr('请先完成所选档位的精密电流和电压校准。')
        elif h.status.owner != 1:
            note = tr('请启用电脑控制。')
        elif not matching:
            note = tr('设备校准已改变，请保存测量后重置本次采点。')
        elif h.status.fault_flags:
            note = tr('请先解除设备故障。')
        elif recording:
            note = tr('请先停止记录。')
        elif not range_ok:
            note = tr('请点击“固定此量程”。')
        elif h.status.output != 2:
            note = tr('请应用测量电压并开启输出，调整负载至目标电流。')
        elif not self.stable.isChecked():
            note = tr('请勾选“负载及标准表读数已稳定”，再采集。')
        else:
            note = ''
        self.capture.setEnabled(not note)
        if not note:
            note = (tr('可以采集。标准表电流应接近 {0} µA，各点总差异 ≤ 1%。', f'{self.points[0].reference_nA / 1000:.4f}')
                    if self.points else tr('可以采集。请核对标准表实测电流，采集期间保持负载不变。'))
        self.instructions.setText(note)
        self.capture.setToolTip(note)
        collecting = e.tabs.currentIndex() == 3 and self.pages.currentIndex() == 0
        self.instructions.setVisible(collecting)
        self.stable.setVisible(collecting)
        self.capture.setVisible(collecting)
        self.compute.setEnabled(bool(ready and matching and len(self.points) >= 3 and not e.busy))
        self.delete.setEnabled(bool(self.table.selectedItems() and not e.busy))
        self.save.setEnabled(bool(self.points and e.base and not e.busy))
        self.load.setEnabled(bool(ready and matching and not e.busy))
        self.cancel.setVisible(e.busy == 'selfload_capture')
        self.cancel.setEnabled(bool(h.worker and e.busy == 'selfload_capture'))
