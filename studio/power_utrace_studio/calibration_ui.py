"""Reference-instrument calibration workspace sharing the existing device worker."""
from .i18n import tr, add_choices, add_tab, bind_caption, caption, translated_checkbox
import json
from pathlib import Path
import time
from dataclasses import replace

from PySide6.QtGui import QColor

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QGridLayout,
    QComboBox, QDoubleSpinBox, QTabWidget, QTableWidgetItem,
    QFileDialog, QMessageBox, QProgressBar, QScrollArea, QLayout, QDialog, QDialogButtonBox)

from .calibration import (CalibrationPoint, build_candidate, build_selfload_candidate, project_document, validate_blob,
                          SIGNED_VOLTAGE_ZERO_FEATURE, REFERENCE_VOLTAGE_MAX_UV, CalibrationFitError)
from .models import DeviceInfo, Capabilities, RANGE_NAMES
from .selfload_ui import SelfloadGuide


class CalibrationEditor(QWidget):
    def __init__(self, host, button, label):
        super().__init__(host)
        self.host = host
        self.points = []
        self.base = self.candidate = None
        self.candidate_kind = None
        self.report = []
        self.identity = None
        self.busy = None
        self.capture_started = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        self.steps = label('', 'Muted', True)
        layout.addWidget(self.steps)
        self.live = label(caption('尚未连接设备'), 'Muted', True)
        layout.addWidget(self.live)
        self.tabs = QTabWidget()
        layout.addWidget(self.tabs, 1)
        capture_page = QWidget()
        capture_layout = QVBoxLayout(capture_page)
        capture_layout.setSpacing(8)
        add_tab(self.tabs, self.scroll_page(capture_page), caption('参考采点'))
        self.help = label('', 'Muted', True)
        capture_layout.addWidget(self.help)
        output_row = QHBoxLayout()
        output_row.addWidget(label(caption('目标')))
        self.target = QDoubleSpinBox()
        self.target.setDecimals(3)
        self.target.setRange(1, 4.5)
        self.target.setSingleStep(.005)
        self.target.setSuffix(' V')
        self.apply_target = button(caption('应用目标'), self.set_target)
        self.acquire = button(caption('启用电脑控制'), lambda: host.send('acquire'))
        self.output = button(caption('开启输出'), self.toggle_output, 'Primary')
        output_row.addWidget(self.target)
        output_row.addWidget(self.apply_target)
        output_row.addWidget(self.output)
        output_row.addWidget(self.acquire)
        capture_layout.addLayout(output_row)
        row = QGridLayout()
        self.kind = QComboBox()
        add_choices(self.kind, (caption('端口电压'), *(caption('电流 · {0}', str(name)) for name in RANGE_NAMES)))
        self.apply_range = button(caption('应用此档'), lambda: host.send('range', self.kind.currentIndex()))
        self.reference = QDoubleSpinBox()
        self.reference.setDecimals(6)
        self.reference.setMinimumWidth(170)
        self.voltage = QDoubleSpinBox()
        self.voltage.setRange(0, REFERENCE_VOLTAGE_MAX_UV/1e6)
        self.voltage.setDecimals(6)
        self.voltage.setValue(3.0)
        self.voltage.setSuffix(' V')
        self.voltage.setMaximumWidth(230)
        self.voltage_label = label(caption('实测端口电压'))
        self.capture_button = button(caption('采集此点（2 秒）'), self.capture, 'Primary')
        self.delete_button = button(caption('删除选中点'), self.delete_points)
        self.edit_button = button(caption('修改选中点参考值…'), self.edit_point)
        row.addWidget(label(caption('校准项目')), 0, 0)
        choice_row = QHBoxLayout()
        choice_row.addWidget(self.kind, 1)
        choice_row.addWidget(self.apply_range)
        row.addLayout(choice_row, 0, 1)
        row.addWidget(label(caption('标准表实测值')), 1, 0)
        row.addWidget(self.reference, 1, 1)
        row.addWidget(self.voltage_label, 2, 0)
        row.addWidget(self.voltage, 2, 1)
        row.addWidget(self.capture_button, 2, 2)
        edit_row = QHBoxLayout()
        edit_row.addWidget(self.edit_button)
        edit_row.addWidget(self.delete_button)
        row.addLayout(edit_row, 3, 0, 1, 3)
        row.setColumnStretch(1, 1)
        capture_layout.addLayout(row)
        self.points_table = host.table((caption('项目'), caption('参考值'), caption('快速采样（码）'), caption('精密采样（码）'), caption('点数（快速 / 精密）')))
        for col in (2, 3):
            bind_caption(self.points_table.horizontalHeaderItem(col), 'setToolTip', caption('原始码均值 ± 均值标准误差；悬停采样值可查看完整统计。'))
        self.points_table.setMinimumHeight(95)
        self.points_table.verticalHeader().show()
        self.points_table.setStyleSheet('QTableWidget { selection-color:#E7EDF2; } '
            'QTableCornerButton::section { background:#192832; border:0; }')
        self.points_table.itemSelectionChanged.connect(self.update_controls)
        capture_layout.addWidget(self.points_table, 1)
        model_page = QWidget()
        model_layout = QVBoxLayout(model_page)
        add_tab(self.tabs, self.scroll_page(model_page), caption('自耗模型'))
        model_layout.addWidget(label(caption('单独调整补偿，无需重新采点，保留全部档位的校准系数。修改输入框不会立即生效。'), 'Muted', True))
        self.model_active = label('', 'Muted', True)
        model_layout.addWidget(self.model_active)
        model_layout.addWidget(button(caption('测量并自动计算…'), lambda: self.tabs.setCurrentIndex(3), 'Primary'))
        model_help = label(caption('自耗电流 = 电导 × 实测电压 + 偏置'), 'Muted', True)
        bind_caption(model_help, 'setToolTip', caption('50,000 pS 在 3 V 时仅为 0.15 µA，可能小于当前显示步进。'))
        model_layout.addWidget(model_help)
        grid = QGridLayout()
        self.conductance = QDoubleSpinBox()
        self.conductance.setRange(0, 10_000_000)
        self.conductance.setDecimals(0)
        self.conductance.setSuffix(' pS')
        self.offset = QDoubleSpinBox()
        self.offset.setRange(-1_000_000, 1_000_000)
        self.offset.setDecimals(0)
        self.offset.setSuffix(' nA')
        grid.addWidget(label(caption('自耗电导')), 0, 0)
        grid.addWidget(self.conductance, 0, 1)
        grid.addWidget(label(caption('自耗偏置')), 1, 0)
        grid.addWidget(self.offset, 1, 1)
        model_layout.addLayout(grid)
        self.confirm_model = translated_checkbox(caption('已核实自耗模型（确认无自耗时可填写 0）'))
        model_layout.addWidget(self.confirm_model)
        self.anchor_model = translated_checkbox(caption('以原校准电压为基准调整电导'))
        model_layout.addWidget(self.anchor_model)
        anchor_row = QHBoxLayout()
        anchor_row.addWidget(label(caption('原校准实测电压')))
        self.anchor_voltage = QDoubleSpinBox()
        self.anchor_voltage.setRange(0, 6)
        self.anchor_voltage.setDecimals(6)
        self.anchor_voltage.setSuffix(' V')
        self.anchor_voltage.setValue(1)
        anchor_row.addWidget(self.anchor_voltage)
        model_layout.addLayout(anchor_row)
        model_layout.addWidget(label(caption('原校准电压已确认时可勾选。保持偏置不变，可保留基准电压处的原读数，仅修正其他电压。'), 'Muted', True))
        self.model_preview_button = button(caption('预览自耗补偿'), self.preview_selfload, 'Primary')
        self.model_preview = label(caption('尚未预览；独立写入保留所有档位的零点、增益和有效状态。'), 'ControlFeedback', True)
        model_layout.addStretch()
        preview_page = QWidget()
        preview_layout = QVBoxLayout(preview_page)
        add_tab(self.tabs, self.scroll_page(preview_page), caption('拟合预览'))
        preview_layout.addWidget(label(caption('增益单位：电流 nA/码，电压 µV/码；残差为采点拟合 RMS。只有已采点且拟合通过的项目标记为有效，其他项目保留设备原值。'), 'Muted', True))
        self.preview_table = host.table((caption('通路 / 项目'), caption('零点'), caption('增益'), caption('残差 RMS'), caption('状态')))
        preview_layout.addWidget(self.preview_table, 1)
        self.guide = SelfloadGuide(self, button, label)
        add_tab(self.tabs, self.scroll_page(self.guide), caption('自耗测量'))
        layout.addWidget(self.guide.instructions)
        capture_row = QHBoxLayout()
        capture_row.addWidget(self.guide.stable, 1)
        capture_row.addWidget(self.guide.capture)
        layout.addLayout(capture_row)
        layout.addWidget(self.model_preview)
        tools = QHBoxLayout()
        self.save_button = button(caption('保存采点…'), self.save_project)
        self.load_button = button(caption('载入采点…'), self.load_project)
        self.restart_button = button(caption('重置本次采点…'), self.restart)
        bind_caption(self.restart_button, 'setToolTip', caption('清空本次采点、预览和未写入修改，重新载入设备当前参数。不会清除设备已保存的校准。'))
        self.fit_button = button(caption('计算并预览'), self.fit)
        self.write_button = button(caption('写入设备…'), self.write, 'Primary')
        for widget in (self.save_button, self.load_button, self.restart_button, self.model_preview_button,
                       self.guide.cancel, self.guide.compute, self.fit_button, self.write_button):
            tools.addWidget(widget)
        layout.addLayout(tools)
        self.write_hint = label('', 'Muted', True)
        layout.addWidget(self.write_hint)
        self.progress = QProgressBar()
        self.progress.setVisible(False)
        layout.addWidget(self.progress)
        self.feedback = label(caption('连接设备后，可先进行端口电压的两点或多点校准。'), 'ControlFeedback', True)
        layout.addWidget(self.feedback)
        self.kind.currentIndexChanged.connect(self.kind_changed)
        for widget in (self.conductance, self.offset):
            widget.valueChanged.connect(self.invalidate)
        self.confirm_model.toggled.connect(self.invalidate)
        self.anchor_model.toggled.connect(self.invalidate)
        self.anchor_voltage.valueChanged.connect(self.invalidate)
        self.tabs.currentChanged.connect(self.update_controls)
        self.kind_changed()

    @staticmethod
    def scroll_page(page):
        page.setObjectName('Controls')
        page.layout().setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        return scroll

    def message(self, text, level='pending'):
        bind_caption(self.feedback, 'setText', text)
        self.feedback.setProperty('level', level)
        self.feedback.style().unpolish(self.feedback)
        self.feedback.style().polish(self.feedback)

    def bind(self, metadata):
        caps = metadata['caps']
        self.target.setRange(caps['voltage_min_uV']/1e6, caps['voltage_max_uV']/1e6)
        self.target.setSingleStep(caps['voltage_step_uV']/1e6)
        identity = (metadata['info']['uid'], metadata['caps']['fast_config'], metadata['caps']['ads_config'], metadata['demo'])
        if identity != self.identity:
            self.identity = identity
            self.anchor_model.setChecked(False)
            self.points.clear()
            self.guide.clear()
            self.base = bytes.fromhex(metadata['calibration']['raw_hex'])
            self.conductance.setValue(metadata['calibration']['selfload_nS'])
            self.offset.setValue(metadata['calibration']['offset_nA'])
            self.confirm_model.setChecked(bool(metadata['calibration']['flags'] & 1))
            self.invalidate()
            self.refresh_points()
        self.update_controls()

    def restart(self):
        dirty = bool(self.base and self.model_values_changed())
        if (self.points or self.guide.points or self.candidate or dirty) and QMessageBox.question(self, tr('重置本次采点'), tr('清空本次采点、自耗测量、预览和未写入修改，并重新载入设备当前参数？设备已保存的校准不会清除。请先保存需要保留的数据。'),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
            return
        self.identity = None
        self.anchor_model.setChecked(False)
        self.bind(self.host.metadata)
        self.message(caption('本次采点与未写入修改已重置，设备已保存的校准不变。'), 'success')

    def kind_changed(self):
        index = self.kind.currentIndex()
        self.reference.setDecimals(6)
        self.reference.setRange(0, REFERENCE_VOLTAGE_MAX_UV/1e6 if index == 0 else 400 if index == 1 else (4, 40, 400)[index-2])
        self.reference.setSuffix(' V' if index == 0 else ' µA' if index == 1 else ' mA')
        self.reference.setValue(1 if index == 0 else 0)
        self.voltage.setEnabled(index != 0)
        bind_caption(self.help, 'setText', caption('标准表切换到直流电压档，并联输出端口。输入实测电压，至少采集两个不同电压点。') if index == 0 else
            caption('标准表切换到直流电流档，与负载串联。应用对应量程，输入实测电流和端口电压，每档至少采集两个不同点。接线前请先关闭输出。'))
        self.update_controls()

    def invalidate(self, *args):
        self.candidate = None
        self.candidate_kind = None
        self.report = []
        self.preview_table.setRowCount(0)
        if hasattr(self, 'model_preview'):
            bind_caption(self.model_preview, 'setText', caption('尚未预览；独立写入保留所有档位的零点、增益和有效状态。'))
        if hasattr(self, 'guide') and self.guide.result:
            self.guide.result = None
            bind_caption(self.guide.summary, 'setText', caption('预览已失效，请重新计算。'))
            self.guide.refresh_table()
        self.update_controls()

    def model_values_changed(self):
        import struct
        return (int(self.conductance.value()), int(self.offset.value()), int(self.confirm_model.isChecked())) != (
            *struct.unpack_from('<Ii', self.base, 40), struct.unpack_from('<I', self.base, 36)[0] & 1)

    def preview_selfload(self):
        self.invalidate()
        try:
            m = self.host.metadata
            self.candidate = build_selfload_candidate(self.base, int(self.conductance.value()),
                int(self.offset.value()), self.confirm_model.isChecked(), DeviceInfo(**m['info']),
                Capabilities(**m['caps']), self.anchor_voltage.value()*1e6 if self.anchor_model.isChecked() else None)
            self.candidate_kind = 'selfload'
            self.show_selfload_preview()
            self.message(caption('补偿预览已生成，请核对修正方向和幅度，关闭输出后点击“写入自耗补偿”。'), 'success')
        except (ValueError, TypeError, KeyError) as exc:
            self.candidate = None
            self.message(str(exc), 'error')
        self.update_controls()

    def show_selfload_preview(self):
        m = self.host.metadata
        old = validate_blob(self.base, DeviceInfo(**m['info']), Capabilities(**m['caps']))
        new = validate_blob(self.candidate, DeviceInfo(**m['info']), Capabilities(**m['caps']))
        def delta(v):
            value = -(v*(new.selfload_nS-old.selfload_nS)/1e9+new.offset_nA-old.offset_nA)/1000
            return 0.0 if abs(value) < .0005 else value
        bind_caption(self.model_preview, 'setText', caption('尚未写入。相对当前读数：1 V 时 {0} µA；3 V 时 {1} µA。\n将保存：电导 {2} pS，偏置 {3} nA。全部校准系数保持不变。', f'{delta(1000000.0):+.3f}', f'{delta(3000000.0):+.3f}', f'{new.selfload_nS:,}', f'{new.offset_nA:,}'))

    def use_selfload_fit(self, result):
        self.anchor_model.setChecked(False)
        self.conductance.setValue(result.conductance_pS)
        self.offset.setValue(result.offset_nA)
        self.confirm_model.setChecked(True)
        self.candidate = result.candidate
        self.candidate_kind = 'selfload'
        self.report = []
        self.show_selfload_preview()
        self.message(caption('测量计算通过，参数已填入预览。请保存测量，关闭输出后确认写入。'), 'success')
        self.update_controls()

    def refresh_points(self):
        self.points_table.setRowCount(len(self.points))
        for row, p in enumerate(self.points):
            values = (tr('电压') if p.quantity == 2 else RANGE_NAMES[p.range],
                      f'{p.reference/1e6:.6f} V' if p.quantity == 2 else f'{p.reference/1e3:.6f} µA',
                      f'{p.raw_fast:.4f} ± {p.standard_error(1):.3f}', f'{p.raw_ads:.4f} ± {p.standard_error(2):.3f}',
                      f'{p.count_fast} / {p.count_ads}')
            for col, value in enumerate(values):
                self.points_table.setItem(row, col, QTableWidgetItem(value))
            for source, col, std, count in ((1, 2, p.std_fast, p.count_fast), (2, 3, p.std_ads, p.count_ads)):
                self.points_table.item(row, col).setToolTip(
                    tr('原始码均值：{0}\n原始 σ：{1} 码，N={2}\n均值标准误差：{3} 码（σ / √N）\n按独立样本估算；相关噪声或漂移可能使误差被低估。', f'{(p.raw_fast if source == 1 else p.raw_ads):.6f}', f'{std:.6f}', str(count), f'{p.standard_error(source):.6f}'))

    def retranslate_data(self):
        for row, point in enumerate(self.points):
            if point.quantity == 2 and self.points_table.item(row, 0):
                self.points_table.item(row, 0).setText(tr('电压'))
        self.guide.refresh_table()
        if self.candidate_kind == 'selfload' and self.candidate:
            self.show_selfload_preview()
        elif self.candidate and self.preview_table.rowCount():
            metadata = self.host.metadata
            cal = validate_blob(self.candidate, DeviceInfo(**metadata['info']),
                                Capabilities(**metadata['caps']), require_device_support=False)
            fitted = {entry['index'] for entry in self.report}
            for row, entry in enumerate(cal.entries):
                if row >= 8:
                    self.preview_table.item(row, 0).setText(f"{'FAST' if entry.source == 1 else 'ADS'} · {tr('电压')}")
                state = ('备份有效系数' if self.candidate_kind == 'backup' else '拟合通过' if row in fitted else '保留有效')
                self.preview_table.item(row, 4).setText(tr(state if entry.valid or (row in fitted and self.candidate_kind == 'fit') else '默认参数'))

    def capture(self):
        if not self.capture_button.isEnabled():
            return
        index = self.kind.currentIndex()
        reference = self.reference.value()*(1e6 if index == 0 or index > 1 else 1e3)
        voltage = reference if index == 0 else self.voltage.value()*1e6
        self.busy = 'capture'
        self.capture_started = time.monotonic()
        self.message(caption('正在采集两路原始数据（2 秒），请保持参考值、接线和输出不变…'))
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setVisible(True)
        if not self.host.worker.submit('cal_capture', 2 if index == 0 else 1,
                self.host.status.range if index == 0 else index-1, reference, voltage):
            self.handle(dict(state='error', message=tr('命令队列已满，请稍后重试')))
        self.update_controls()

    def set_target(self):
        self.host.send('voltage', round(self.target.value()*1e6))

    def toggle_output(self):
        if self.host.status:
            self.host.send('off' if self.host.status.output == 2 else 'on')

    def delete_points(self):
        rows = {item.row() for item in self.points_table.selectedItems()}
        self.points = [p for i, p in enumerate(self.points) if i not in rows]
        self.invalidate()
        self.refresh_points()

    def edit_point(self):
        rows = sorted({item.row() for item in self.points_table.selectedItems()})
        if len(rows) != 1 or self.busy:
            return
        row = rows[0]
        point = self.points[row]
        voltage_point = point.quantity == 2
        scale = 1e6 if voltage_point or point.range > 0 else 1e3
        dialog = QDialog(self)
        dialog.setWindowTitle(tr('修改第 {0} 点参考值', str(row + 1)))
        dialog.setStyleSheet('QDialog { background:#111A21; }')
        layout = QVBoxLayout(dialog)
        from PySide6.QtWidgets import QLabel
        note = QLabel(tr('填写采集该点时标准表的实际读数。原始采样保持不变；读数不确定时应删除并重新采集。'))
        note.setWordWrap(True)
        layout.addWidget(note)
        reference = QDoubleSpinBox()
        reference.setObjectName('PointReference')
        reference.setDecimals(6)
        reference.setRange(0, (REFERENCE_VOLTAGE_MAX_UV if voltage_point else (400000,4000000,40000000,400000000)[point.range])/scale)
        reference.setSuffix(' V' if voltage_point else ' µA' if point.range == 0 else ' mA')
        reference.setValue(point.reference/scale)
        layout.addWidget(reference)
        voltage = QDoubleSpinBox()
        voltage.setObjectName('PointVoltage')
        voltage.setDecimals(6)
        voltage.setRange(0, REFERENCE_VOLTAGE_MAX_UV/1e6)
        voltage.setSuffix(' V')
        voltage.setValue(point.voltage_uV/1e6)
        if not voltage_point:
            layout.addWidget(QLabel(tr('采点时的实际端口电压')))
            layout.addWidget(voltage)
        buttons = QDialogButtonBox()
        buttons.addButton(tr('保存修改'), QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton(tr('取消'), QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return
        value = reference.value()*scale
        updated = replace(point, reference=value, voltage_uV=value if voltage_point else voltage.value()*1e6)
        updated.validate()
        self.points[row] = updated
        self.invalidate()
        self.refresh_points()
        self.message(caption('第 {0} 点参考值已修改，原始采样未变。请重新计算并预览。', str(row + 1)), 'success')

    def fit(self):
        self.refresh_points()
        try:
            metadata = self.host.metadata
            self.candidate, self.report = build_candidate(self.base, self.points, int(self.conductance.value()),
                int(self.offset.value()), self.confirm_model.isChecked(), DeviceInfo(**metadata['info']), Capabilities(**metadata['caps']))
            self.candidate_kind = 'fit'
            cal = validate_blob(self.candidate, DeviceInfo(**metadata['info']), Capabilities(**metadata['caps']), require_device_support=False)
            fits = {r['index']: r for r in self.report}
            self.preview_table.setRowCount(10)
            for i, entry in enumerate(cal.entries):
                r = fits.get(i)
                values = (f"{'FAST' if entry.source == 1 else 'ADS'} · {RANGE_NAMES[entry.range] if i < 8 else tr('电压')}",
                          f'{entry.zero:.7g}', f'{entry.gain:.9g}', f"{r['rms']:.4g}" if r else '—',
                          tr('拟合通过') if r else tr('保留有效') if entry.valid else tr('默认参数'))
                for col, value in enumerate(values):
                    self.preview_table.setItem(i, col, QTableWidgetItem(value))
            self.tabs.setCurrentIndex(2)
            self.message(caption('已生成 {0} 条系数。请检查拟合结果，关闭输出后再写入。', str(len(self.report))), 'success')
            if self.requires_firmware_update():
                self.message(caption('拟合通过：FAST 电压零点 {0} 码。当前固件不支持负零点，请先保存采点，再升级到 v0.4.9；重新连接后载入采点即可继续。', f'{cal.entries[8].zero:.6g}'), 'pending')
        except (ValueError, TypeError, KeyError) as exc:
            self.candidate = None
            self.report = []
            self.preview_table.setRowCount(0)
            if isinstance(exc, CalibrationFitError):
                self.tabs.setCurrentIndex(0)
                for row in exc.rows:
                    for col in range(self.points_table.columnCount()):
                        self.points_table.item(row, col).setBackground(QColor('#542831'))
                        self.points_table.item(row, col).setToolTip(str(exc))
                self.points_table.selectRow(exc.rows[0])
                self.points_table.scrollToItem(self.points_table.item(exc.rows[0], 0))
            self.message(str(exc), 'error')
        self.update_controls()

    def requires_firmware_update(self):
        import struct
        return bool(self.candidate and self.host.metadata and
                    struct.unpack_from('<f', self.candidate, 180)[0] < 0 and
                    not self.host.metadata['caps']['features'] & SIGNED_VOLTAGE_ZERO_FEATURE)

    def restore_backup(self):
        if not self.host.connected or self.busy:
            return
        filename, _ = QFileDialog.getOpenFileName(self, tr('选择设备校准备份'), str(self.host.record_dir/'CalibrationBackups'), tr('JSON 文件 (*.json)'))
        if not filename:
            return
        try:
            path = Path(filename)
            if path.stat().st_size > 2_000_000:
                raise ValueError(tr('备份文件过大'))
            data = json.loads(path.read_text(encoding='utf-8'))
            blob = bytes.fromhex(data['calibration']['raw_hex'])
            m = self.host.metadata
            cal = validate_blob(blob, DeviceInfo(**m['info']), Capabilities(**m['caps']))
            if self.points and QMessageBox.question(self, tr('载入备份预览'), tr('载入备份会清除当前采点，请先保存需要保留的采点。是否继续？'),
                    QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            self.base = bytes.fromhex(m['calibration']['raw_hex'])
            candidate = bytearray(blob)
            candidate[4:8] = self.base[4:8]
            self.points.clear()
            self.conductance.setValue(cal.selfload_nS)
            self.offset.setValue(cal.offset_nA)
            self.confirm_model.setChecked(bool(cal.flags & 1))
            self.candidate = bytes(candidate)
            self.candidate_kind = 'backup'
            self.report = [dict(index=i) for i in range(10)]
            self.refresh_points()
            self.preview_table.setRowCount(10)
            for i, entry in enumerate(cal.entries):
                values = (f"{'FAST' if entry.source == 1 else 'ADS'} · {RANGE_NAMES[entry.range] if i < 8 else tr('电压')}",
                          f'{entry.zero:.7g}', f'{entry.gain:.9g}', '—', tr('备份有效系数') if entry.valid else tr('默认参数'))
                for col, value in enumerate(values):
                    self.preview_table.setItem(i, col, QTableWidgetItem(value))
            self.host.calibration_tabs.setCurrentIndex(0)
            self.tabs.setCurrentIndex(2)
            self.message(caption('已载入修订 {0} 的备份系数。尚未写入；确认后以新的修订号保存，原备份不变。', str(cal.revision)), 'success')
        except (OSError, ValueError, KeyError, TypeError) as exc:
            self.message(caption('备份载入失败：{0}', str(exc)), 'error')
        self.update_controls()

    def write(self):
        if not self.write_button.isEnabled():
            return
        demo = self.host.metadata['demo']
        details = (self.model_preview.text().replace(tr('尚未写入。'), '')+tr('\n本次只修改补偿，所有档位校准系数保留。\n')
                   if self.candidate_kind == 'selfload' else
                   tr('本次仅更新选中量程的 FAST / ADS 零点，增益及其他档位保持原值。\n')+
                   tr('本次更新 {0} 条系数；其余项目以预览为准。\n', str(len(self.report))))
        answer = QMessageBox.question(self, tr('确认校准写入'),
            (tr('当前为 DEMO，只更新演示模型。\n') if demo else tr('将替换当前设备的校准表。\n'))+
            details+tr('软件会先备份原表，提交后逐字节读回验证。\n')+
            (tr('成功后清空本次采点和自耗测量，请先保存需要保留的数据。\n') if self.points or self.guide.points else '')+
            tr('输出将保持关闭。是否继续？'),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.busy = 'write'
        self.progress.setRange(0, 0)
        self.progress.setVisible(True)
        self.message(caption('正在备份并写入校准，请保持连接…'))
        backup = self.host.record_dir/'CalibrationBackups'/('DEMO' if demo else 'Devices')
        if not self.host.worker.submit('cal_write', self.candidate, self.base, str(backup)):
            self.handle(dict(state='error', message=tr('命令队列已满，请稍后重试')))
        self.update_controls()

    def handle(self, event):
        state = event['state']
        if state == 'point':
            self.points.append(event['point'])
            self.invalidate()
            self.refresh_points()
        if state == 'selfload_point':
            self.guide.add_point(event['point'])
        if state in ('point', 'selfload_point', 'error', 'cancelled', 'written'):
            self.busy = None
            self.progress.setVisible(False)
        if state == 'written':
            self.base = bytes.fromhex(self.host.metadata['calibration']['raw_hex'])
            self.anchor_model.setChecked(False)
            self.conductance.setValue(self.host.metadata['calibration']['selfload_nS'])
            self.offset.setValue(self.host.metadata['calibration']['offset_nA'])
            self.confirm_model.setChecked(bool(self.host.metadata['calibration']['flags'] & 1))
            self.points.clear()
            self.guide.clear()
            self.invalidate()
            self.refresh_points()
            self.host.samples.clear()
            self.host.chart.clear()
        text = event.get('message', '')
        if state == 'written':
            text = caption('{0}{1}', text, caption('\n原表备份：{0}', str(event['backup'])))
        self.message(text, 'error' if state == 'error' else 'success' if state in ('point', 'selfload_point', 'written') else 'pending')
        self.update_controls()

    def update_controls(self):
        # Construction connects a few signals before all widgets are available.
        if not hasattr(self, 'write_button'):
            return
        h = self.host
        ready = bool(h.connected and h.status and time.monotonic()-h.status_host < .8)
        remote = ready and h.status.owner == 1
        available = remote and not self.busy and not h.pending_actions and not h.status.fault_flags
        matching = bool(self.base and h.metadata and self.base.hex() == h.metadata['calibration']['raw_hex'])
        index = self.kind.currentIndex()
        if ready:
            bind_caption(self.live, 'setText', caption('{0}{1} · 设定 {2} V · {3} · {4}', tr('演示 · ') if h.metadata and h.metadata['demo'] else '', tr('电脑控制') if remote else tr('仅查看'), f'{h.status.setpoint_uV / 1000000.0:.3f}', tr('输出开启') if h.status.output == 2 else tr('输出关闭') if h.status.output == 0 else tr('输出状态变化中'), RANGE_NAMES[h.status.range] if h.status.range < 4 else tr('量程切换中')))
        else:
            bind_caption(self.live, 'setText', caption('设备未连接或状态过期'))
        self.acquire.setEnabled(bool(ready and not remote and not self.busy and not h.pending_actions))
        self.acquire.setText(tr('电脑控制已启用') if remote else tr('正在启用…') if 'acquire' in h.pending_actions else tr('启用电脑控制'))
        range_ok = ready and (index == 0 or (h.status.range_mode and h.status.range == index-1))
        self.capture_button.setEnabled(bool(available and matching and range_ok and h.status.output in (0, 2)))
        self.capture_button.setToolTip(tr('电流需先应用对应工程量程；若设备校准表改变，请重新开始采点。') if not range_ok or not matching else tr('同时采集 FAST 和 ADS 原始码，不使用显示平滑值'))
        active_recording = h.recording and h.recording['state'] in ('recording', 'saving')
        if not ready:
            reason = tr('请连接设备并等待状态更新。')
        elif self.busy:
            reason = tr('请等待当前操作完成。')
        elif not remote:
            reason = tr('请先启用电脑控制。')
        elif h.pending_actions:
            reason = tr('请等待设备操作完成。')
        elif h.status.fault_flags:
            reason = tr('请先解除设备故障。')
        elif not matching:
            reason = tr('设备校准表已改变，请保存采点后重置本次采点。')
        elif not self.candidate:
            reason = (tr('请采集至少三个电压点，再点击“计算并预览补偿”。') if self.tabs.currentIndex() == 3 else
                      tr('自耗参数尚未写入：请先点击“预览自耗补偿”。') if self.tabs.currentIndex() == 1
                      else tr('请采集参考点并计算预览；仅调整自耗可进入“自耗模型”。'))
        elif self.requires_firmware_update():
            reason = tr('请先保存采点并升级固件到 v0.4.9，以支持电压负零点。')
        elif h.status.output != 0:
            reason = tr('预览已就绪，请先关闭输出。')
        elif active_recording:
            reason = tr('请先停止记录。')
        else:
            reason = tr('预览已就绪，尚未写入设备。')
        self.write_button.setEnabled(bool(available and matching and self.candidate and h.status.output == 0 and not active_recording and not self.requires_firmware_update()))
        self.write_button.setText(tr('正在写入…') if self.busy == 'write' else tr('写入自耗补偿…') if self.candidate_kind == 'selfload' else tr('写入设备…'))
        self.write_button.setToolTip(reason)
        self.write_hint.setText(reason)
        if h.metadata:
            cal = h.metadata['calibration']
            bind_caption(self.model_active, 'setText', caption('设备已保存：电导 {0} pS，偏置 {1} nA。', f"{cal['selfload_nS']:,}", f"{cal['offset_nA']:,}"))
        else:
            bind_caption(self.model_active, 'setText', caption('设备未连接，无法读取当前补偿。'))
        self.model_preview_button.setEnabled(bool(ready and matching and not self.busy))
        guided_page = self.tabs.currentIndex() == 3
        model_page = self.tabs.currentIndex() in (1, 3)
        self.model_preview_button.setVisible(self.tabs.currentIndex() == 1)
        self.guide.compute.setVisible(guided_page)
        self.model_preview.setVisible(model_page and not (guided_page and self.guide.pages.currentIndex() == 0))
        self.steps.setText(tr('1. 固定量程   →   2. 多电压、同电流采集   →   3. 计算预览   →   4. 关闭输出后写入') if guided_page else
                          tr('1. 调整补偿   →   2. 预览读数变化   →   3. 关闭输出后写入') if model_page else
                           tr('1. 稳定输出   →   2. 采集参考点   →   3. 计算预览   →   4. 关闭输出后写入'))
        self.anchor_model.setEnabled(not self.busy)
        self.anchor_voltage.setEnabled(not self.busy and self.anchor_model.isChecked())
        self.fit_button.setEnabled(bool(self.base and self.points and not self.busy))
        self.fit_button.setVisible(not model_page)
        bind_caption(self.fit_button, 'setToolTip', caption('重新拟合采点；同时更改自耗模型时，未参与拟合的电流档需重新校准。仅修改补偿请使用“自耗模型”中的独立预览。'))
        self.save_button.setEnabled(bool(self.base and self.points and not self.busy))
        self.save_button.setVisible(not guided_page)
        self.load_button.setVisible(not guided_page)
        self.load_button.setEnabled(bool(ready and self.base and not self.busy))
        self.restart_button.setEnabled(bool(ready and not self.busy))
        self.delete_button.setEnabled(bool(self.points and not self.busy))
        selected = {item.row() for item in self.points_table.selectedItems()}
        self.edit_button.setEnabled(bool(len(selected) == 1 and not self.busy))
        for widget in (self.kind, self.reference, self.conductance, self.offset, self.confirm_model):
            widget.setEnabled(not self.busy)
        self.voltage.setEnabled(not self.busy and index != 0)
        self.target.setEnabled(bool(available))
        self.apply_target.setEnabled(bool(available))
        self.apply_range.setVisible(index != 0)
        self.apply_range.setEnabled(bool(available and index != 0 and h.status.output not in (1, 3)))
        self.apply_target.setText(tr('正在应用…') if 'voltage' in h.pending_actions else tr('应用目标'))
        output = h.status.output if ready else 0
        self.output.setText(tr('正在关闭…') if 'off' in h.pending_actions or output == 3 else tr('正在开启…') if 'on' in h.pending_actions or output == 1 else tr('关闭输出') if output == 2 else tr('开启输出'))
        self.output.setEnabled(bool((ready and output == 2 and self.busy != 'write') or (available and output == 0)))
        state = 'on' if output == 2 else ''
        if self.output.property('controlState') != state:
            self.output.setProperty('controlState', state)
            self.output.style().unpolish(self.output)
            self.output.style().polish(self.output)
        if self.busy == 'capture':
            self.progress.setValue(min(99, int((time.monotonic()-self.capture_started)*50)))
        elif self.busy == 'selfload_capture':
            self.progress.setValue(min(99, int((time.monotonic()-self.capture_started)*10)))
        if self.busy and not h.connected:
            self.busy = None
            self.progress.setVisible(False)
            self.message(caption('连接已断开，本次操作结果未确认；请重新连接并读取设备校准表。'), 'error')
        self.guide.update_controls(ready, available, matching, active_recording)

    def save_project(self):
        filename, _ = QFileDialog.getSaveFileName(self, tr('保存校准采点'), str(self.host.record_dir/'calibration_points.json'), tr('JSON 文件 (*.json)'))
        if filename:
            try:
                data = project_document(self.base, self.points, int(self.conductance.value()), int(self.offset.value()), self.confirm_model.isChecked())
                Path(filename).write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
                self.message(caption('校准采点已保存'), 'success')
            except OSError as exc:
                self.message(str(exc), 'error')

    def load_project(self):
        filename, _ = QFileDialog.getOpenFileName(self, tr('载入校准采点'), str(self.host.record_dir), tr('JSON 文件 (*.json)'))
        if not filename:
            return
        try:
            if Path(filename).stat().st_size > 2_000_000:
                raise ValueError(tr('采点文件过大'))
            data = json.loads(Path(filename).read_text(encoding='utf-8'))
            if data['format'] != 'Power-uTrace calibration 1' or bytes.fromhex(data['base_hex']) != bytes.fromhex(self.host.metadata['calibration']['raw_hex']):
                raise ValueError(tr('采点文件与当前设备或校准修订不匹配'))
            points = [CalibrationPoint(**p) for p in data['points']]
            if len(points) > 1000:
                raise ValueError(tr('采点数量过多'))
            for point in points:
                point.validate()
            revision = self.host.metadata['calibration']['revision']
            if any(point.cal_rev != revision for point in points):
                raise ValueError(tr('采点修订与当前设备不匹配'))
            conductance, offset = data['conductance_pS'], data['offset_nA']
            if not isinstance(data['selfload_confirmed'], bool) or not 0 <= conductance <= 10_000_000 or abs(offset) > 1_000_000:
                raise ValueError(tr('采点文件自耗参数错误'))
            self.base = bytes.fromhex(data['base_hex'])
            self.points = points
            self.conductance.setValue(conductance)
            self.offset.setValue(offset)
            self.confirm_model.setChecked(data['selfload_confirmed'])
            self.invalidate()
            self.refresh_points()
            self.message(caption('采点已载入；请重新计算并检查预览。载入不会写入设备。'), 'success')
        except (ValueError, OSError, TypeError, KeyError) as exc:
            self.message(caption('载入失败：{0}', str(exc)), 'error')
