"""Native cross-platform instrument workspace. No browser or local server."""
import csv
from datetime import datetime
import json
from pathlib import Path
import time

from PySide6.QtCore import Qt, QTimer, QUrl, QStandardPaths, QSignalBlocker, QLocale
from PySide6.QtGui import QDesktopServices, QKeySequence, QShortcut, QPixmap, QIcon, QFont
from PySide6.QtWidgets import (QMainWindow, QWidget, QFrame, QLabel, QPushButton, QVBoxLayout,
    QHBoxLayout, QGridLayout, QComboBox, QDoubleSpinBox, QStackedWidget, QTextEdit,
    QTableWidget, QTableWidgetItem, QHeaderView, QFileDialog, QMessageBox, QScrollArea,
    QAbstractItemView, QSizePolicy, QProgressBar, QLayout, QTabWidget, QToolButton, QApplication)

from . import __version__, APPLICATION_NAME, DEVELOPER
from .chart import Waveform
from .models import quantity, current_reading, RANGE_NAMES, OUTPUT_NAMES, fault_text, I_CLIPPED
from .session import discover_ports, BOOT_ENTRY_FEATURE
from .worker import DeviceWorker, FirmwareUpdateWorker, FirmwareEntryWorker, Mailbox
from .appearance import configure_application, interface_stylesheet, language_font_family
from .calibration_ui import CalibrationEditor
from .display_filter import CurrentDisplayFilter
from .current_rule import FEATURE_CURRENT_RULE, RULE_ARMED, RULE_TRIGGERED
from .battery import AA_POINTS, BatteryCurve, FEATURE_BATTERY, MAX_CURVE_AMOUNT, UNITS
from .battery_preview import BatteryPointDelegate, BatteryPreview
from .i18n import (LANGUAGES, current_language, settings, tr, add_choices, add_tab,
                   bind_caption, caption, translated_checkbox, retranslate_widgets,
                   set_headers, install_language)

STYLE = """
QWidget { color:#E7EDF2; font-family:'Noto Sans SC'; font-size:13px; }
QMainWindow, QWidget#Root { background:#0B1015; }
QWidget#Controls, QWidget#ControlViewport, QWidget#UtilitiesPage, QWidget#UtilitiesViewport { background:#0B1015; }
QFrame#Sidebar { background:#0D151B; border-right:1px solid #22303A; }
QFrame#Panel { background:#111A21; border:1px solid #22303A; border-radius:12px; }
QFrame#CurrentCard { background:#102723; border:1px solid #2B5B4F; border-radius:12px; }
QFrame#Connection { background:#111A21; border:1px solid #22303A; border-radius:10px; }
QLabel { background:transparent; border:0; }
QLabel#Muted { color:#8A9BA8; }
QLabel#SectionTitle { font-family:'Noto Sans SC SemiBold'; font-size:16px; font-weight:600; }
QLabel#Eyebrow { color:#6D8C8C; font-family:'Noto Sans SC SemiBold'; font-size:11px; font-weight:600; }
QLabel#Title { font-family:'Noto Sans SC SemiBold'; font-size:25px; font-weight:600; }
QLabel#Brand { font-family:'Noto Sans SC Bold'; font-size:23px; font-weight:700; color:#58EDC2; }
QLabel#Metric { font-family:'Noto Sans SC SemiBold'; font-size:34px; font-weight:600; }
QLabel#Unit { color:#8A9BA8; font-size:16px; }
QLabel#ConnectionState { color:#9CF5D9; padding:6px 11px; background:#16382F; border-radius:5px; }
QLabel#EmptyState { color:#8A9BA8; padding:35px 15px; font-size:15px; }
QToolButton { color:#9BB0BC; background:transparent; border:0; padding:6px 2px; }
QToolButton:hover { color:#9CF5D9; }
QLabel#Banner { color:#F1BC6B; background:#292319; border:1px solid #53432D; border-radius:6px; padding:9px; }
QPushButton { background:#182630; border:1px solid #2C414D; border-radius:6px; padding:8px 12px; }
QPushButton:hover { background:#223844; border-color:#51717B; }
QPushButton:pressed { background:#436978; border-color:#A9E1ED; color:#FFFFFF; padding-top:9px; padding-bottom:7px; }
QPushButton:disabled { color:#50616C; background:#111A21; border-color:#22303A; }
QPushButton#Primary { color:#061D18; background:#58EDC2; border-color:#58EDC2; font-family:'Noto Sans SC SemiBold'; font-weight:600; }
QPushButton#Primary:hover { background:#81F5D2; }
QPushButton#Primary:pressed { background:#239A79; border-color:#B8FFE8; color:#FFFFFF; }
QPushButton#Primary:disabled { background:#183D36; color:#63857D; border-color:#245045; }
QPushButton#Primary[connectionActive="true"] { background:#182630; color:#A8BBC6; border-color:#2C414D; }
QPushButton#Primary[connectionActive="true"]:hover { background:#223844; border-color:#51717B; }
QPushButton#Stop { color:#FA9EA5; background:#302026; border-color:#68404A; font-family:'Noto Sans SC SemiBold'; font-weight:600; }
QPushButton#Stop:hover { background:#58303B; border-color:#DE7D8C; }
QPushButton#Stop:pressed { background:#A13E50; border-color:#FFD0D8; color:#FFFFFF; }
QPushButton#Nav { text-align:left; border:0; padding:12px 18px; background:transparent; color:#8A9BA8; }
QPushButton#Nav:checked { color:#58EDC2; background:#162E2C; border-left:3px solid #58EDC2; border-radius:3px; }
QPushButton#Nav:pressed { background:#31594F; color:#FFFFFF; }
QPushButton[controlState="remote"] { background:#17463B; border-color:#58EDC2; color:#9CF5D9; }
QPushButton#Primary[controlState="on"] { background:#61313B; border-color:#E27D8F; color:#FFD0D8; }
QPushButton#Primary[controlState="on"]:hover { background:#83404D; }
QPushButton#Primary[controlState="on"]:pressed { background:#B34359; border-color:#FFD0D8; color:#FFFFFF; }
QPushButton[controlState="remote"]:pressed { background:#287C64; border-color:#B8FFE8; color:#FFFFFF; }
QPushButton[controlState="pending"]:disabled { background:#473C22; border-color:#BE9850; color:#F9D58A; }
QPushButton#Primary[controlState="pending"]:disabled { background:#473C22; border-color:#BE9850; color:#F9D58A; }
QPushButton[controlState="success"] { background:#17463B; border-color:#58EDC2; color:#9CF5D9; }
QPushButton[controlState="error"] { background:#542831; border-color:#EA8698; color:#FFD0D8; }
QPushButton[clickFlash="true"]:enabled { background:#436978; border-color:#A9E1ED; color:#FFFFFF; }
QPushButton#Primary[clickFlash="true"]:enabled { background:#239A79; border-color:#B8FFE8; color:#FFFFFF; }
QPushButton#Stop[clickFlash="true"]:enabled { background:#A13E50; border-color:#FFD0D8; color:#FFFFFF; }
QLabel#ControlFeedback { padding:7px; border-radius:5px; background:#17242B; color:#A8BBC6; }
QLabel#ControlFeedback[level="pending"] { background:#362E1E; color:#F9D58A; }
QLabel#ControlFeedback[level="success"] { background:#16382F; color:#9CF5D9; }
QLabel#ControlFeedback[level="error"] { background:#41232C; color:#FFAFBC; }
QComboBox, QDoubleSpinBox { background:#0D151B; border:1px solid #30434F; border-radius:5px; padding:7px; min-height:19px; }
QComboBox:disabled, QDoubleSpinBox:disabled { color:#50616C; border-color:#22303A; }
QComboBox QAbstractItemView { background:#172630; color:#E7EDF2; selection-background-color:#285148; }
QDoubleSpinBox#Voltage { font-family:'Noto Sans SC SemiBold'; font-size:25px; font-weight:600; padding:8px; }
QCheckBox { spacing:6px; }
QCheckBox::indicator { width:14px; height:14px; border:1px solid #5A707A; border-radius:3px; background:#0D151B; }
QCheckBox::indicator:checked { background:#58EDC2; border-color:#58EDC2; image:url("__CHECKMARK__"); }
QCheckBox::indicator:unchecked:hover { border-color:#A8C2CA; }
QCheckBox::indicator:disabled { border-color:#3B505A; background:#17242B; }
QCheckBox::indicator:checked:disabled { background:#63857D; border-color:#63857D; }
QTableWidget { background:#101A21; alternate-background-color:#14212A; border:1px solid #22303A; gridline-color:#22303A; selection-background-color:#28463F; }
QHeaderView::section { background:#192832; color:#8A9BA8; border:0; border-bottom:1px solid #30434F; padding:10px; }
QTextEdit { background:#0D151B; border:1px solid #22303A; border-radius:6px; padding:8px; font-family:Consolas,'Noto Sans SC',monospace; font-size:12px; }
QScrollArea { border:0; background:transparent; }
QTabWidget::pane { border:0; background:#111A21; padding-top:12px; }
QTabBar::tab { background:transparent; color:#8A9BA8; padding:10px 17px; border-bottom:2px solid #22303A; }
QTabBar::tab:selected { color:#9CF5D9; border-bottom-color:#58EDC2; }
QScrollBar:vertical { background:#111A21; width:8px; }
QScrollBar::handle:vertical { background:#35505C; min-height:30px; border-radius:4px; }
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical { height:0; }
QStatusBar { background:#0D151B; color:#8A9BA8; border-top:1px solid #22303A; }
QProgressBar { background:#0D151B; border:1px solid #30434F; border-radius:4px; min-height:20px; text-align:center; }
QProgressBar::chunk { background:#245F50; border-radius:3px; }
"""


def label(text="", name=None, wrap=False):
    widget = QLabel()
    bind_caption(widget, 'setText', text)
    if name:
        widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def button(text, callback, name=None):
    widget = QPushButton()
    bind_caption(widget, 'setText', text)
    if name:
        widget.setObjectName(name)
    def flash():
        set_visual_state(widget, "clickFlash", True)
        QTimer.singleShot(180, widget, lambda: set_visual_state(widget, "clickFlash", False))
    widget.clicked.connect(flash)
    widget.clicked.connect(callback)
    return widget


def set_visual_state(widget, key, value):
    if widget.property(key) != value:
        widget.setProperty(key, value)
        widget.style().unpolish(widget)
        widget.style().polish(widget)
        widget.update()


def panel(title=None):
    frame = QFrame()
    frame.setObjectName("Panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(17, 16, 17, 16)
    layout.setSpacing(12)
    if title:
        heading = label(title)
        heading.setObjectName("SectionTitle")
        heading.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout.addWidget(heading)
    return frame, layout


def disclosure(title, content):
    """Details stay available without competing with the primary task."""
    container = QWidget()
    layout = QVBoxLayout(container)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(4)
    toggle = QToolButton()
    bind_caption(toggle, 'setText', title)
    toggle.setCheckable(True)
    toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
    toggle.setArrowType(Qt.ArrowType.RightArrow)
    content.setVisible(False)
    def expand(checked):
        content.setVisible(checked)
        toggle.setArrowType(Qt.ArrowType.DownArrow if checked else Qt.ArrowType.RightArrow)
    toggle.toggled.connect(expand)
    layout.addWidget(toggle, 0, Qt.AlignmentFlag.AlignLeft)
    layout.addWidget(content)
    return container, toggle


class Metric(QFrame):
    def __init__(self, title, subtitle, color):
        super().__init__()
        self.setObjectName("Panel")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(17, 14, 17, 13)
        layout.setSpacing(8)
        layout.setAlignment(Qt.AlignmentFlag.AlignTop)
        title_label = label(title, "Muted")
        title_label.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout.addWidget(title_label)
        row = QHBoxLayout()
        self.value, self.unit = label("—", "Metric"), label("", "Unit")
        self.value.setMinimumHeight(58)
        self.value.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.value.setStyleSheet(f"color:{color}")
        row.addWidget(self.value)
        row.addWidget(self.unit, 0, Qt.AlignmentFlag.AlignBottom)
        row.addStretch()
        layout.addLayout(row)
        self.subtitle = label(subtitle, "Muted")
        self.subtitle.setStyleSheet("font-size:11px")
        self.subtitle.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        layout.addWidget(self.subtitle)
        self.subtitle.setVisible(bool(subtitle))

    def set(self, number, unit="", subtitle=None):
        self.value.setText(number)
        self.unit.setText(unit)
        if subtitle is not None:
            self.subtitle.setText(subtitle)
            self.subtitle.setVisible(bool(subtitle))


class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"{APPLICATION_NAME} {__version__}")
        self.setWindowIcon(QIcon(str(Path(__file__).resolve().parent/"assets/power-utrace.ico")))
        self.resize(1440, 900)
        self.setMinimumSize(1100, 720)
        self.setStyleSheet(interface_stylesheet(STYLE))
        self.worker = None
        self.firmware_worker = None
        self.firmware_entry = None
        self.firmware_ports = []
        self.firmware_image = None
        self.firmware_state = "idle"
        self.mailbox = Mailbox()
        self.connected = False
        self.metadata = self.status = None
        self.samples = {}
        self.last_ads_current = None
        self.current_filter = CurrentDisplayFilter()
        self.status_host = 0
        self.dirty_voltage = False
        self.pending_actions = {}
        self.zero_busy = False
        self.zero_event = None
        self.voltage_feedback = ("", 0)
        self.control_feedback_until = 0
        self.recording = None
        self.cutoff_result = None
        self.cutoff_pending = False
        self.cutoff_failed = False
        self.battery_pending = False
        self.battery_result = None
        self.battery_curve = None
        self.battery_last_valid = None
        self.battery_editing = False
        self.battery_message = None
        self.closing = False
        self.recordings = []
        self.latest_counters = {}
        self.record_dir = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation))/"Power uTrace"
        self._build()
        self.refresh_ports()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(50)
        self.stop_shortcut = QShortcut(QKeySequence("Escape"), self)
        self.stop_shortcut.activated.connect(lambda: self.send("off") if self.connected else None)
        self.update_controls()

    def _build(self):
        root = QWidget()
        root.setObjectName("Root")
        self.setCentralWidget(root)
        outer = QHBoxLayout(root)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        sidebar = self.sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        left = QVBoxLayout(sidebar)
        left.setContentsMargins(16, 27, 16, 18)
        self.company_logo = label()
        self.company_logo.setObjectName("CompanyLogo")
        bind_caption(self.company_logo, 'setAccessibleName', caption('芯知心公司 Logo'))
        self.company_logo.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        self.company_logo.setFixedSize(80, 35)
        self.company_logo.setPixmap(QPixmap(str(Path(__file__).resolve().parent/"assets/xinzhixin-logo.png")).scaled(
            80, 35, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation))
        left.addWidget(self.company_logo, 0, Qt.AlignmentFlag.AlignLeft)
        left.addSpacing(8)
        self.brand = label(APPLICATION_NAME, "Brand")
        self.brand.ensurePolished()
        left.addWidget(self.brand)
        # Keep the full name visible with the actual font and display scaling.
        left.addSpacing(22)
        self.nav = []
        for i, text in enumerate((caption('实时测量'), caption('测量记录'), caption('校准'),
                                  caption('设备设置'), caption('实用工具'))):
            item = button(text, lambda checked=False, index=i: self.navigate(index), "Nav")
            item.setCheckable(True)
            left.addWidget(item)
            self.nav.append(item)
        self.resize_sidebar()
        left.addStretch()
        self.developer_label = label(DEVELOPER.replace("（", "\n（"), "Muted", True)
        self.developer_label.setStyleSheet("font-size:11px")
        left.addWidget(self.developer_label)
        left.addSpacing(16)
        left.addWidget(label(f"v{__version__}", "Muted"))
        outer.addWidget(sidebar)
        body = QWidget()
        content = QVBoxLayout(body)
        content.setContentsMargins(24, 23, 24, 18)
        content.setSpacing(15)
        top = QHBoxLayout()
        self.title = label(caption('实时测量'), "Title")
        self.badge = label(caption('●  未连接'), "Muted")
        top.addWidget(self.title)
        top.addStretch()
        top.addWidget(self.badge)
        content.addLayout(top)
        connection = QFrame()
        connection.setObjectName("Connection")
        connect = QHBoxLayout(connection)
        connect.setContentsMargins(12, 10, 12, 10)
        self.connection_name = label("", "Muted")
        self.connection_name.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        connect.addWidget(self.connection_name)
        self.ports = QComboBox()
        self.ports.setMinimumWidth(210)
        self.ports.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.refresh = button(caption('刷新'), self.refresh_ports)
        self.connect_button = button(caption('连接设备'), self.connect_selected, "Primary")
        self.connect_button.setMinimumWidth(120)
        self.demo_button = button(caption('演示模式'), lambda: self.connect_port("DEMO"))
        connect.addWidget(self.ports, 1)
        connect.addWidget(self.refresh)
        connect.addWidget(self.connect_button)
        content.addWidget(connection)
        self.banner = label(caption('连接设备后开始测量。'), "Banner", True)
        content.addWidget(self.banner)
        self.pages = QStackedWidget()
        content.addWidget(self.pages, 1)
        self.pages.addWidget(self._overview())
        self.pages.addWidget(self._records())
        self.pages.addWidget(self._calibration())
        self.pages.addWidget(self._system())
        self.pages.addWidget(self._utilities())
        outer.addWidget(body, 1)
        self.footer = label(caption('  连接设备，开始测量'))
        self.statusBar().addWidget(self.footer, 1)
        self.record_status = label("")
        self.statusBar().addPermanentWidget(self.record_status)
        self.navigate(0)

    def _overview(self):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        metrics = QHBoxLayout()
        self.current = Metric(caption('电流'), caption('等待测量'), "#58EDC2")
        self.current.setObjectName("CurrentCard")
        self.current.value.setStyleSheet("color:#58EDC2;font-size:42px")
        bind_caption(self.current, 'setToolTip', caption('精密采样通路的最近 0.7 秒平均电流。数据暂时无效时保留上次读数。'))
        self.voltage = Metric(caption('端口电压'), "", "#D2E3EE")
        self.power = Metric(caption('功率'), "", "#D2E3EE")
        bind_caption(self.power, 'setToolTip', caption('由当前有效的电流和电压计算，未作显示平均。'))
        self.energy = Metric(caption('累计能量'), "", "#D2E3EE")
        bind_caption(self.energy, 'setToolTip', caption('设备在有效测量区间内累计的能量。'))
        for metric in (self.current, self.voltage, self.power, self.energy):
            metrics.addWidget(metric, 5 if metric is self.current else 4)
        layout.addLayout(metrics)
        main = QHBoxLayout()
        main.setSpacing(16)
        wave_panel, wave_layout = panel(caption('实时波形'))
        wave_layout.setContentsMargins(17, 14, 17, 14)
        wave_layout.setSpacing(8)
        tools = QHBoxLayout()
        self.kind = QComboBox()
        add_choices(self.kind, (caption('电流'), caption('电压'), caption('功率')))
        self.kind.currentIndexChanged.connect(self.change_chart)
        self.window_span = QComboBox()
        add_choices(self.window_span, (caption('10 秒'), caption('30 秒'), caption('60 秒')))
        self.window_span.currentIndexChanged.connect(self.change_chart)
        self.fast_toggle, self.ads_toggle = translated_checkbox(caption('快速采样')), translated_checkbox(caption('精密采样'))
        for toggle in (self.fast_toggle, self.ads_toggle):
            toggle.setChecked(True)
            toggle.toggled.connect(self.change_chart)
        self.fast_toggle.setStyleSheet("color:#58EDC2")
        self.ads_toggle.setStyleSheet("color:#74AEEF")
        bind_caption(self.fast_toggle, 'setToolTip', caption('FAST 通路：观察快速变化；与主电流使用的精密通路不同。'))
        bind_caption(self.ads_toggle, 'setToolTip', caption('ADS 通路的逐次采样值；主电流读数另作 0.7 秒平均。'))
        self.fast_toggle.setChecked(False)
        self.pause_button = button(caption('暂停显示'), self.pause_chart)
        for widget in (self.kind, self.window_span, self.fast_toggle, self.ads_toggle):
            tools.addWidget(widget)
        tools.addStretch()
        tools.addWidget(self.pause_button)
        wave_layout.addLayout(tools)
        self.chart = Waveform()
        self.chart.setMinimumHeight(100)
        self.change_chart()
        view_widget = QWidget()
        view_tools = QHBoxLayout(view_widget)
        view_tools.setContentsMargins(0, 0, 0, 0)
        self.zoom_out_button = button(caption('缩小'), lambda: self.chart.zoom_time(1.25))
        self.zoom_in_button = button(caption('放大'), lambda: self.chart.zoom_time(0.8))
        self.latest_button = button(caption('回到最新'), self.chart.go_live)
        self.auto_y_button = button(caption('自动纵轴'), self.chart.auto_y)
        self.reset_view_button = button(caption('重置视图'), self.reset_chart_view)
        for control, tip in ((self.zoom_out_button, caption('缩小时间跨度')), (self.zoom_in_button, caption('放大时间细节')),
                             (self.latest_button, caption('将窗口移回最新采样')), (self.auto_y_button, caption('按当前可见数据自动调整纵轴')),
                             (self.reset_view_button, caption('恢复 10 秒、最新采样和自动纵轴'))):
            bind_caption(control, 'setToolTip', tip)
            view_tools.addWidget(control)
        view_tools.addStretch()
        help_label = label(caption('滚轮缩放 · 拖动平移'), "Muted")
        bind_caption(help_label, 'setToolTip', caption('滚轮缩放时间；Shift+滚轮缩放纵轴；左键拖动平移时间，右键拖动平移纵轴；双击复位。'))
        view_tools.addWidget(help_label)
        wave_layout.addWidget(self.chart, 1)
        view_details, self.view_tools_toggle = disclosure(caption('视图工具'), view_widget)
        wave_layout.addWidget(view_details)
        self.fast_reading = label("", "Muted")
        self.stream_info = label("", "Muted", True)
        record = QHBoxLayout()
        self.record_button = button(caption('开始记录'), self.toggle_recording)
        record.addWidget(self.record_button)
        record.addWidget(label(caption('保存为 CSV 文件'), "Muted"), 1)
        wave_layout.addLayout(record)
        main.addWidget(wave_panel, 1)
        controls = QWidget()
        controls.setObjectName("Controls")
        controls.setFixedWidth(258)
        right = QVBoxLayout(controls)
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(14)
        output_panel, output_layout = panel(caption('供电控制'))
        output_layout.setSpacing(8)
        self.output_state = label(caption('输出关闭'), "ConnectionState")
        output_layout.addWidget(self.output_state)
        self.owner_label = label("", "Muted", True)
        output_layout.addWidget(self.owner_label)
        self.acquire_button = button(caption('启用电脑控制'), lambda: self.send("release" if self.status and self.status.owner else "acquire"))
        output_layout.addWidget(self.acquire_button)
        output_layout.addWidget(label(caption('设定电压'), "Muted"))
        self.target = QDoubleSpinBox()
        self.target.setObjectName("Voltage")
        self.target.setDecimals(3)
        self.target.setRange(1, 4.5)
        self.target.setSingleStep(0.005)
        self.target.setSuffix(" V")
        self.target.valueChanged.connect(self.voltage_edited)
        output_layout.addWidget(self.target)
        row = QHBoxLayout()
        self.step = QComboBox()
        self.step.addItems(("5 mV", "50 mV", "100 mV"))
        self.step.currentIndexChanged.connect(lambda i: self.target.setSingleStep((0.005, 0.05, 0.1)[i]))
        self.apply_voltage = button(caption('应用电压'), self.apply_target)
        row.addWidget(self.step)
        row.addWidget(self.apply_voltage, 1)
        output_layout.addLayout(row)
        self.actual_target = label(caption('当前设定 —'), "Muted")
        output_layout.addWidget(self.actual_target)
        self.output_button = button(caption('开启输出'), lambda: self.send("off" if self.status and self.status.output in (1, 2) else "on"), "Primary")
        output_layout.insertWidget(3, self.output_button)
        self.off_button = button(caption('关闭输出  ·  Esc'), lambda: self.send("off"), "Stop")
        output_layout.insertWidget(4, self.off_button)
        self.zero_button = button(caption('电流清零'), self.start_current_zero)
        bind_caption(self.zero_button, 'setToolTip', caption('先将输出设为 1.00 V 并开启，确认无负载（0 µA）。采集约 2 秒；保存时输出会短暂关闭，完成后恢复 1.00 V。'))
        output_layout.addWidget(self.zero_button)
        self.control_feedback = label("", "ControlFeedback", True)
        self.control_feedback.setVisible(False)
        output_layout.addWidget(self.control_feedback)
        right.addWidget(output_panel)
        range_panel, range_layout = panel(caption('测量状态'))
        range_layout.setSpacing(8)
        self.range_label = label(caption('实际量程 —'), "Muted")
        range_layout.addWidget(self.range_label)
        self.auto_range_button = button(caption('恢复自动量程'), lambda: self.send("range", 0))
        self.auto_range_button.setVisible(False)
        range_layout.addWidget(self.auto_range_button)
        self.fault_label = label(caption('等待设备状态'), "Muted", True)
        range_layout.addWidget(self.fault_label)
        self.clear_fault = button(caption('清除故障'), lambda: self.send("clear"))
        range_layout.addWidget(self.clear_fault)
        right.addWidget(range_panel)
        right.addStretch()
        control_scroll = QScrollArea()
        control_scroll.viewport().setObjectName("ControlViewport")
        control_scroll.setWidgetResizable(True)
        control_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        control_scroll.setWidget(controls)
        control_scroll.setFixedWidth(270)
        main.addWidget(control_scroll)
        layout.addLayout(main, 1)
        return page

    def _records(self):
        page, layout = panel(caption('已保存的记录'))
        row = QHBoxLayout()
        row.addWidget(label(caption('在测量页开始记录，或打开已有文件。'), "Muted"), 1)
        row.addWidget(button(caption('打开文件…'), self.open_record))
        self.record_folder_button = button(caption('打开文件夹'), self.show_record_folder)
        self.record_folder_button.setEnabled(False)
        row.addWidget(self.record_folder_button)
        layout.addLayout(row)
        self.records_empty = label(caption('暂无测量记录'), "EmptyState")
        self.records_empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self.records_empty, 1)
        self.records_table = self.table((caption('文件名称'), caption('状态'), caption('采样点数'), caption('路径')))
        self.records_table.hideColumn(3)
        self.records_table.setVisible(False)
        self.records_table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.records_table.cellClicked.connect(lambda r, c: self.inspect_record(r))
        self.records_table.cellDoubleClicked.connect(lambda r, c: self.inspect_record(r))
        layout.addWidget(self.records_table, 1)
        self.record_detail = QTextEdit()
        self.record_detail.setReadOnly(True)
        self.record_detail.setMaximumHeight(140)
        bind_caption(self.record_detail, 'setPlaceholderText', caption('选择一条记录查看详情。'))
        self.record_detail.setVisible(False)
        layout.addWidget(self.record_detail)
        self.record_raw_detail = QTextEdit()
        self.record_raw_detail.setReadOnly(True)
        self.record_raw_detail.setMaximumHeight(150)
        self.record_technical, self.record_details_toggle = disclosure(caption('文件技术详情'), self.record_raw_detail)
        self.record_technical.setVisible(False)
        layout.addWidget(self.record_technical)
        return page

    def _calibration(self):
        page = QWidget()
        page.setObjectName('Controls')
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(9)
        layout.addWidget(label(caption('使用标准表校准电压和电流，完成后确认写入设备。'), "Muted", True))
        engineering, engineering_layout = panel(caption('手动量程'))
        engineering_layout.setSpacing(8)
        engineering_layout.addWidget(label(caption('日常使用自动量程。手动档受硬件保护优先约束，不是输出限流设置。接管设备后应用工程档位，返回测量页会保留所选模式。'), "Muted", True))
        range_row = QHBoxLayout()
        self.range_choice = QComboBox()
        add_choices(self.range_choice, (caption('AUTO · 自动量程'), *RANGE_NAMES))
        self.apply_range = button(caption('应用工程量程'), lambda: self.send("range", self.range_choice.currentIndex()))
        range_row.addWidget(self.range_choice, 1)
        range_row.addWidget(self.apply_range)
        engineering_layout.addLayout(range_row)
        self.engineering_range_label = label(caption('实际量程 —'), "Muted", True)
        engineering_layout.addWidget(self.engineering_range_label)
        tabs = QTabWidget()
        self.calibration_tabs = tabs
        self.cal_editor = CalibrationEditor(self, button, label)
        add_tab(tabs, self.cal_editor, caption('测量校准'))
        coefficients = QWidget()
        coeff_layout = QVBoxLayout(coefficients)
        add_tab(tabs, coefficients, caption('系数与备份'))
        add_tab(tabs, engineering, caption('手动量程'))
        row = QHBoxLayout()
        self.read_cal_button = button(caption('重新读取'), lambda: self.send("calibration"))
        self.export_cal_button = button(caption('导出设备快照…'), self.export_calibration)
        self.restore_cal_button = button(caption('从备份恢复…'), self.cal_editor.restore_backup)
        row.addWidget(self.read_cal_button)
        row.addWidget(self.export_cal_button)
        row.addWidget(self.restore_cal_button)
        row.addStretch()
        coeff_layout.addLayout(row)
        self.cal_table = self.table((caption('通路'), caption('项目 / 量程'), caption('状态'), caption('零点'), caption('增益')))
        coeff_layout.addWidget(self.cal_table, 1)
        self.cal_note = label(caption('尚未连接设备'), "Muted", True)
        coeff_layout.addWidget(self.cal_note)
        layout.addWidget(tabs, 1)
        return page

    def _system(self):
        page, layout = panel()
        layout.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        self.device_tabs = QTabWidget()
        layout.addWidget(self.device_tabs, 1)
        info = QWidget()
        info_layout = QVBoxLayout(info)
        info_layout.setSpacing(18)
        add_tab(self.device_tabs, info, caption('设备信息'))
        identity, identity_layout = panel(caption('连接的设备'))
        self.device_text = label(caption('尚未连接设备'), "Muted", True)
        self.device_text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        identity_layout.addWidget(self.device_text)
        self.reset_button = button(caption('清零累计…'), self.reset_counters)
        identity_layout.addWidget(self.reset_button, 0, Qt.AlignmentFlag.AlignLeft)
        info_layout.addWidget(identity)
        about, about_layout = panel(APPLICATION_NAME)
        about_layout.addWidget(label(caption('软件版本  {0}', str(__version__)), "Muted"))
        self.about_developer = label(DEVELOPER, "Muted", True)
        self.about_developer.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        about_layout.addWidget(self.about_developer)
        info_layout.addWidget(about)
        language_panel, language_layout = panel(caption('语言'))
        self.language_choice = QComboBox()
        bind_caption(self.language_choice, 'setAccessibleName', caption('语言'))
        for code, name in LANGUAGES.items():
            self.language_choice.addItem(name, code)
            family = language_font_family(code)
            self.language_choice.setItemData(self.language_choice.count()-1, QFont(family), Qt.ItemDataRole.FontRole)
        self.language_choice.setCurrentIndex(self.language_choice.findData(current_language()))
        self.update_language_font()
        language_layout.addWidget(self.language_choice)
        self.language_choice.currentIndexChanged.connect(self.save_language)
        info_layout.addWidget(language_panel)
        self.demo_panel, demo_layout = panel(caption('体验软件'))
        demo_layout.addWidget(label(caption('无需连接设备，使用模拟数据体验测量与记录。'), "Muted", True))
        demo_layout.addWidget(self.demo_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.sim_load_label = label(caption('模拟负载'), "Muted")
        self.sim_load = QComboBox()
        self.sim_load.addItems(("1 kΩ", "330 Ω", "10 kΩ", "100 kΩ"))
        self.sim_load.currentIndexChanged.connect(lambda i: self.send("sim_load", (1000, 330, 10000, 100000)[i]))
        demo_layout.addWidget(self.sim_load_label)
        demo_layout.addWidget(self.sim_load)
        info_layout.addWidget(self.demo_panel)
        info_layout.addStretch()
        update_panel, update_layout = panel(caption('固件更新'))
        add_tab(self.device_tabs, update_panel, caption('固件更新'))
        update_layout.addWidget(label(caption('更新设备功能与修复问题。请使用与本设备匹配的 .bin 固件文件。'), "Muted", True))
        update_layout.addWidget(label(caption('更新前会关闭输出，请保持 USB 连接和供电。'), "Muted", True))
        self.firmware_enter = button(caption('进入更新模式…'), self.enter_firmware_mode)
        bind_caption(self.firmware_enter, 'setToolTip', caption('连接设备后使用；设备将关闭输出并重新连接。'))
        update_layout.addWidget(self.firmware_enter, 0, Qt.AlignmentFlag.AlignLeft)
        fw_row = QHBoxLayout()
        self.firmware_ports_combo = QComboBox()
        self.firmware_ports_combo.setMinimumWidth(180)
        self.firmware_ports_combo.currentIndexChanged.connect(self.update_firmware_controls)
        self.firmware_refresh = button(caption('刷新端口'), self.refresh_firmware_ports)
        self.firmware_choose = button(caption('选择固件并更新…'), self.choose_firmware, "Primary")
        fw_row.addWidget(self.firmware_ports_combo, 1)
        fw_row.addWidget(self.firmware_refresh)
        fw_row.addWidget(self.firmware_choose)
        update_layout.addLayout(fw_row)
        self.firmware_safe_check = translated_checkbox(caption('输出已关闭，更新期间保持供电'))
        self.firmware_safe_check.toggled.connect(self.update_firmware_controls)
        update_layout.addWidget(self.firmware_safe_check)
        self.firmware_progress = QProgressBar()
        self.firmware_progress.setRange(0, 100)
        self.firmware_progress.setValue(0)
        update_layout.addWidget(self.firmware_progress)
        self.firmware_status = label(caption('尚未开始更新'), "Muted", True)
        update_layout.addWidget(self.firmware_status)
        update_layout.addStretch()
        recovery = label(caption('若设备未能进入更新模式，可按住设备的返回键复位，再刷新端口。'), "Muted", True)
        bind_caption(recovery, 'setToolTip', caption('单槽固件更新不提供自动回滚；失败时保持设备供电并重新更新。'))
        update_layout.addWidget(recovery)
        diagnostics = QWidget()
        diag_layout = QVBoxLayout(diagnostics)
        diag_layout.addWidget(label(caption('用于排查连接和测量问题。'), "Muted"))
        self.diagnostic_identity = label(caption('尚未连接设备'), "Muted", True)
        self.diagnostic_identity.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        diag_layout.addWidget(self.diagnostic_identity)
        diag_layout.addWidget(self.fast_reading)
        diag_layout.addWidget(self.stream_info)
        self.logs = QTextEdit()
        self.logs.setReadOnly(True)
        bind_caption(self.logs, 'setPlaceholderText', caption('暂无运行日志'))
        self.logs.setMinimumHeight(120)
        self.logs.document().setMaximumBlockCount(1000)
        diag_layout.addWidget(self.logs, 1)
        add_tab(self.device_tabs, diagnostics, caption('诊断详情'))
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        return scroll

    def _utilities(self):
        page = QWidget()
        page.setObjectName("UtilitiesPage")
        layout = QVBoxLayout(page)
        layout.setContentsMargins(0, 0, 0, 0)
        self.utility_tabs = QTabWidget()
        layout.addWidget(self.utility_tabs)
        test, test_layout = panel()
        add_tab(self.utility_tabs, test, caption('电流触发断电'))
        test_layout.addWidget(label(caption('启动后按设定电压供电。有效电流超过阈值时，设备自动关闭输出。'), 'Muted', True))
        fields = QGridLayout()
        self.cutoff_voltage = QDoubleSpinBox()
        self.cutoff_voltage.setDecimals(3)
        self.cutoff_voltage.setRange(1, 4.5)
        self.cutoff_voltage.setSingleStep(.005)
        self.cutoff_voltage.setSuffix(' V')
        self.cutoff_voltage.setValue(2)
        self.cutoff_threshold = QDoubleSpinBox()
        self.cutoff_threshold.setDecimals(4)
        self.cutoff_threshold.setRange(.0001, 399.9999)
        self.cutoff_threshold.setSuffix(' mA')
        self.cutoff_threshold.setValue(10)
        fields.addWidget(label(caption('设定电压')), 0, 0)
        fields.addWidget(self.cutoff_voltage, 0, 1)
        fields.addWidget(label(caption('电流阈值')), 1, 0)
        fields.addWidget(self.cutoff_threshold, 1, 1)
        fields.setColumnStretch(1, 1)
        test_layout.addLayout(fields)
        actions = QHBoxLayout()
        self.cutoff_acquire = button(caption('启用电脑控制'), lambda: self.send('acquire'))
        self.cutoff_start = button(caption('启动断电测试'), self.start_cutoff, 'Primary')
        self.cutoff_stop = button(caption('关闭输出'), lambda: self.send('off'), 'Stop')
        for widget in (self.cutoff_acquire, self.cutoff_start, self.cutoff_stop):
            actions.addWidget(widget)
        test_layout.addLayout(actions)
        self.cutoff_status = label('', 'ControlFeedback', True)
        self.cutoff_detail = label('', 'Muted', True)
        self.cutoff_detail.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        test_layout.addWidget(self.cutoff_status)
        test_layout.addWidget(self.cutoff_detail)
        test_layout.addStretch()
        self.build_battery_page()
        scroll = QScrollArea()
        scroll.viewport().setObjectName("UtilitiesViewport")
        scroll.setWidgetResizable(True)
        scroll.setWidget(page)
        return scroll

    def build_battery_page(self):
        page, layout = panel()
        add_tab(self.utility_tabs, page, caption('电池放电模拟'))
        layout.addWidget(label(caption('根据负载消耗的电量或能量调整输出电压。到达曲线终点或设备最低电压时关闭输出。'), 'Muted', True))
        self.battery_axis = QComboBox()
        for axis, title in (('charge', '累计放电量'), ('energy', '累计输出能量')):
            self.battery_axis.addItem('', axis)
            bind_caption(self.battery_axis, 'setItemText', caption('{0} ({1})', caption(title), UNITS[axis]), self.battery_axis.count()-1)
        bind_caption(self.battery_axis, 'setToolTip', caption('切换横轴后，请按对应单位编辑曲线点。'))
        toolbar = QHBoxLayout()
        toolbar.addWidget(self.battery_axis, 1)
        self.battery_example = button(caption('载入 AA 示例'), self.load_battery_example)
        toolbar.addWidget(self.battery_example)
        layout.addLayout(toolbar)
        grid = QGridLayout()
        self.battery_table = self.table(('', ''))
        self.battery_table.setEditTriggers(QAbstractItemView.EditTrigger.DoubleClicked | QAbstractItemView.EditTrigger.EditKeyPressed | QAbstractItemView.EditTrigger.AnyKeyPressed)
        self.battery_table.verticalHeader().setVisible(False)
        self.battery_table.setMinimumHeight(210)
        delegate = BatteryPointDelegate(self.battery_table)
        delegate.draftChanged.connect(self.preview_battery_edit)
        delegate.closeEditor.connect(self.finish_battery_edit)
        self.battery_table.setItemDelegate(delegate)
        grid.addWidget(self.battery_table, 0, 0)
        self.battery_preview = BatteryPreview()
        grid.addWidget(self.battery_preview, 0, 1, 2, 1)
        grid.setColumnStretch(1, 2)
        grid.setRowStretch(0, 1)
        self.battery_add = button(caption('添加点'), self.add_battery_point)
        self.battery_remove = button(caption('删除选中点'), self.remove_battery_point)
        row = QHBoxLayout()
        row.addWidget(self.battery_add)
        row.addWidget(self.battery_remove)
        grid.addLayout(row, 1, 0)
        layout.addLayout(grid, 1)
        row = QHBoxLayout()
        self.battery_acquire = button(caption('启用电脑控制'), lambda: self.send('acquire'))
        self.battery_start = button(caption('开始放电模拟'), self.start_battery, 'Primary')
        self.battery_stop = button(caption('关闭输出'), lambda: self.send('off'), 'Stop')
        for widget in (self.battery_acquire, self.battery_start, self.battery_stop):
            row.addWidget(widget)
        layout.addLayout(row)
        self.battery_status = label('', 'ControlFeedback', True)
        self.battery_detail = label('', 'Muted', True)
        layout.addWidget(self.battery_status)
        layout.addWidget(self.battery_detail)
        try:
            axis, points = json.loads(settings().value('battery/curve', '', type=str))
            curve = BatteryCurve(axis, tuple(tuple(point) for point in points))
        except (ValueError, TypeError, OverflowError):
            curve = BatteryCurve('charge', AA_POINTS)
        self.battery_axis.setCurrentIndex(self.battery_axis.findData(curve.axis))
        self.load_battery_points(curve.points, save=False)
        self.battery_axis.currentIndexChanged.connect(self.change_battery_axis)
        self.battery_table.itemChanged.connect(self.battery_edited)
        self.battery_table.currentCellChanged.connect(self.select_battery_point)
        self.size_battery_headers()

    def load_battery_points(self, points, save=True):
        with QSignalBlocker(self.battery_table):
            self.battery_table.setRowCount(len(points))
            for row, pair in enumerate(points):
                for col, value in enumerate(pair):
                    self.battery_table.setItem(row, col, QTableWidgetItem(f'{value:.9g}'))
        self.battery_edited(save=save)

    def load_battery_example(self):
        points = AA_POINTS
        if self.battery_axis.currentData() == 'energy':
            energy = 0
            points = [AA_POINTS[0]]
            for (x1, v1), (x2, v2) in zip(AA_POINTS, AA_POINTS[1:]):
                energy += (x2-x1)*(v1+v2)/2
                points.append((energy, v2))
        self.load_battery_points(points)

    def add_battery_point(self):
        curve = self.battery_curve
        if not curve or self.battery_busy() or self.battery_editing:
            return
        table = self.battery_table
        points = curve.points
        row = table.currentRow() + 1 if table.currentRow() >= 0 else len(points)
        if row == len(points) and points[-1][0] == MAX_CURVE_AMOUNT:
            row -= 1
        x, voltage = points[row - 1]
        if row < len(points):
            next_x, next_voltage = points[row]
            amount = x + (next_x - x) / 2
            if not x < amount < next_x:
                return
            voltage = max(next_voltage, min(voltage, round((voltage + next_voltage) / 2, 9)))
        else:
            amount = min(MAX_CURVE_AMOUNT, x + x - points[-2][0])
        with QSignalBlocker(table):
            table.insertRow(row)
            table.setItem(row, 0, QTableWidgetItem(str(amount).removesuffix('.0')))
            table.setItem(row, 1, QTableWidgetItem(str(voltage).removesuffix('.0')))
        table.setCurrentCell(row, 0)
        table.scrollToItem(table.item(row, 0))
        self.battery_edited()

    def remove_battery_point(self):
        self.battery_table.removeRow(self.battery_table.currentRow())
        self.battery_edited()

    def change_battery_axis(self):
        self.size_battery_headers()
        self.battery_edited()

    def size_battery_headers(self):
        table = self.battery_table
        axis_label = '放电量 (mAh)' if self.battery_axis.currentData() == 'charge' else '输出能量 (mWh)'
        set_headers(table, (caption(axis_label), caption('设定电压 (V)')))
        header = table.horizontalHeader()
        header.setMinimumSectionSize(-1)
        width = max(header.sectionSizeHint(col) for col in range(table.columnCount()))
        header.setMinimumSectionSize(width)
        table.setMinimumWidth(width * table.columnCount() + table.verticalScrollBar().sizeHint().width() + 2 * table.frameWidth())

    def select_battery_point(self, row, *_):
        self.battery_preview.selected_row = row
        self.battery_preview.update()
        self.update_battery_controls()

    def read_battery_curve(self, draft=None):
        table = self.battery_table
        points = []
        try:
            for row in range(table.rowCount()):
                values = [table.item(row, col).text() for col in range(2)]
                if draft is not None and draft[0] == row:
                    values[draft[1]] = draft[2]
                points.append(tuple(float(value.replace(',', '.')) for value in values))
            return BatteryCurve(self.battery_axis.currentData(), tuple(points))
        except (AttributeError, ValueError, OverflowError):
            return None

    def preview_battery_edit(self, row, column, value):
        self.battery_editing = True
        self.show_battery_curve(self.read_battery_curve((row, column, value)))
        self.update_battery_controls()

    def finish_battery_edit(self, *_):
        self.battery_editing = False
        self.show_battery_curve()
        self.update_battery_controls()

    def show_battery_curve(self, draft=None):
        curve = draft or self.battery_last_valid
        self.battery_preview.curve = curve if curve and curve.axis == self.battery_axis.currentData() else None
        self.battery_preview.update()

    def battery_edited(self, *_, save=True):
        self.battery_curve = self.read_battery_curve()
        if self.battery_curve:
            curve = self.battery_curve
            self.battery_last_valid = curve
            if save:
                settings().setValue('battery/curve', json.dumps((curve.axis, curve.points)))
        self.battery_result = None
        self.battery_message = None
        self.battery_preview.progress = None
        self.show_battery_curve()
        self.update_battery_controls()

    def start_battery(self):
        if not self.battery_start.isEnabled():
            return
        self.battery_result = None
        self.battery_pending = self.worker.submit('battery_start', self.battery_curve)
        self.battery_message = None if self.battery_pending else '无法开始放电模拟。'
        self.update_controls()

    def battery_busy(self):
        return self.battery_pending or bool(self.battery_result and self.battery_result[0] == 'running')

    def update_battery_controls(self):
        if not hasattr(self, 'battery_start'):
            return
        busy = self.battery_busy()
        status = self.status
        caps = self.metadata['caps'] if self.metadata else {}
        minimum = caps.get('voltage_min_uV', 1_000_000)/1e6
        maximum = caps.get('voltage_max_uV', 4_500_000)/1e6
        if self.battery_preview.minimum_v != minimum:
            self.battery_preview.minimum_v = minimum
            self.battery_preview.update()
        fresh = self.connected and status and time.monotonic()-self.status_host < .8
        supported = bool(caps.get('features', 0) & FEATURE_BATTERY)
        cutoff_busy = self.cutoff_pending or bool(self.cutoff_result and self.cutoff_result[0].state == RULE_ARMED)
        available = fresh and supported and not self.cal_editor.busy and not cutoff_busy and not self.pending_actions
        curve = self.battery_curve
        allowed = curve and minimum <= curve.points[0][1] <= maximum and curve.limit(minimum) > 0
        state = self.battery_result[0] if self.battery_result else None
        note = self.battery_message or {
            'complete': '放电模拟完成，输出已关闭。',
            'stopped': '放电模拟已停止，输出已关闭。',
            'interrupted': '放电模拟已中断，输出已关闭。',
            'measurement': '计量数据持续无效，输出已关闭。',
        }.get(state)
        if busy:
            note = '正在放电模拟…' if state == 'running' else '正在启动…'
        elif note is None:
            if not curve:
                note = '曲线至少需要两个点。横轴从 0 开始并递增，电压不得上升。'
            elif not allowed:
                note = '曲线起点超出设备范围，或在起点即到达截止电压。'
            elif not fresh:
                note = '连接设备后开始放电模拟。'
            elif not supported:
                note = '电池放电模拟需要支持此功能的固件 v0.4.15。'
            elif not status.owner:
                note = '请先启用电脑控制。'
            elif status.fault_flags or status.output:
                note = '请关闭输出并清除故障后再启动。'
            elif status.range_mode or not (status.calibrated or self.metadata['demo']):
                note = '请使用自动量程，并完成设备校准。'
            elif cutoff_busy or self.cal_editor.busy:
                note = '请先结束当前测试或校准。'
            else:
                note = '可以开始放电模拟。'
        self.battery_acquire.setEnabled(bool(available and not busy and not status.owner))
        self.battery_start.setEnabled(bool(available and not busy and not self.battery_editing and allowed and status.owner == 1 and not status.output
                                           and not status.fault_flags and not status.range_mode and (status.calibrated or self.metadata['demo'])))
        self.battery_stop.setEnabled(bool(self.connected and busy))
        for widget in (self.battery_axis, self.battery_table, self.battery_example):
            widget.setEnabled(not busy)
        self.battery_add.setEnabled(bool(not busy and self.battery_curve and self.battery_table.rowCount() < 100))
        self.battery_remove.setEnabled(not busy and self.battery_table.rowCount() > 2 and self.battery_table.currentRow() >= 0)
        self.battery_status.setText(tr(note))
        locale = QLocale(current_language().replace('-', '_'))
        details = tr('设备最低输出 {0} V（虚线）', locale.toString(minimum, 'f', 2))
        if self.battery_result:
            _, charge, energy, progress, setpoint = self.battery_result
            details = tr('放电量 {0} mAh · 输出能量 {1} mWh · 设定 {2} V',
                         locale.toString(charge, 'f', 4), locale.toString(energy, 'f', 4),
                         locale.toString(setpoint/1e6, 'f', 3))
            self.battery_preview.progress = progress
            self.battery_preview.update()
        self.battery_detail.setText(details)

    def save_language(self, _index):
        language = self.language_choice.currentData()
        if language not in LANGUAGES or language == current_language():
            return
        app = QApplication.instance()
        try:
            install_language(app, language)
        except (OSError, ValueError) as exc:
            self.language_choice.setCurrentIndex(self.language_choice.findData(current_language()))
            QMessageBox.warning(self, tr('语言'), str(exc))
            return
        configure_application(app)
        self.setUpdatesEnabled(False)
        try:
            self.setStyleSheet(interface_stylesheet(STYLE))
            retranslate_widgets(self)
            self.size_battery_headers()
            self.resize_sidebar()
            self.update_language_font()
            self.title.setText(self.nav[self.pages.currentIndex()].text())
            if self.worker is None and self.firmware_worker is None and not self.firmware_entry:
                self.refresh_ports()
            if self.connected and self.metadata:
                self.update_metadata(bind_editor=False)
            self.cal_editor.retranslate_data()
            self.retranslate_recordings()
            self.update_pause_caption()
            self.chart.update()
            self.update_readings()
            self.update_controls()
        finally:
            self.setUpdatesEnabled(True)
        preferences = settings()
        preferences.setValue('language', language)
        preferences.sync()

    def start_cutoff(self):
        if not self.cutoff_start.isEnabled():
            return
        voltage = round(self.cutoff_voltage.value() * 1_000_000)
        threshold = round(self.cutoff_threshold.value() * 1_000_000)
        if voltage % self.metadata['caps']['voltage_step_uV']:
            QMessageBox.warning(self, tr('断电测试'), tr('目标电压超出设备范围或不符合设定步长'))
            return
        self.cutoff_pending = self.worker.submit('rule_start', voltage, threshold, self.record_dir)
        self.cutoff_failed = not self.cutoff_pending
        if self.cutoff_pending:
            self.cutoff_result = None
        self.update_cutoff_controls()

    def update_cutoff_controls(self):
        status = self.status
        fresh = bool(self.connected and status and time.monotonic() - self.status_host < .8)
        remote = fresh and status.owner == 1
        result, path, error = self.cutoff_result or (None, None, None)
        armed = bool(result and result.state == RULE_ARMED)
        busy = self.cutoff_pending or armed
        metadata = self.metadata or {}
        supported = bool(metadata.get('caps', {}).get('features', 0) & FEATURE_CURRENT_RULE)
        cal = metadata.get('calibration', {})
        calibrated = metadata.get('demo') or (cal.get('revision') and cal.get('flags', 0) & 1 and
            all(cal['entries'][i]['valid'] for i in (0, 1, 2, 3, 8)))
        ready = fresh and not self.cal_editor.busy and not self.pending_actions and not status.fault_flags
        self.cutoff_acquire.setEnabled(bool(ready and supported and not remote and not busy))
        self.cutoff_start.setEnabled(bool(ready and remote and supported and calibrated and not busy and not self.battery_busy()
                                          and not status.range_mode and status.output == 0))
        self.cutoff_stop.setEnabled(bool(self.connected and (busy or (status and status.output in (1, 2, 3)))))
        self.cutoff_voltage.setEnabled(not busy)
        self.cutoff_threshold.setEnabled(not busy)
        detail = ''
        if result and result.state == RULE_TRIGGERED:
            note = tr('已触发，设备已关闭输出。')
            detail = tr('触发电流 {0} mA · 设备时钟：越限 {1} µs，关断 {2} µs',
                        f'{result.current_nA / 1e6:.6f}', result.sample_us, result.cutoff_us)
            if path:
                detail += '\n' + tr('保存位置  {0}', str(path))
            elif error:
                detail += '\n' + tr('触发结果保存失败：{0}', error)
        elif not fresh:
            note = tr('断电测试连接不可用。')
        elif not supported:
            note = tr('断电测试需要支持此功能的固件 v0.4.14。')
        elif busy:
            note = tr('测试运行中，等待电流越限。')
        elif not calibrated:
            note = tr('请先校准全部快速电流档及快速电压。')
        elif not remote:
            note = tr('请先启用电脑控制。')
        elif status.range_mode:
            note = tr('请先恢复自动量程。')
        elif status.fault_flags:
            note = tr('请先解除设备故障。')
        elif status.output != 0:
            note = tr('请先关闭输出。')
        elif self.cutoff_failed:
            note = tr('启动失败，请查看诊断详情。')
        elif result:
            note = tr('测试已结束，未发生阈值触发。')
        else:
            note = tr('可启动测试。')
        self.cutoff_status.setText(note)
        self.cutoff_detail.setText(detail)

    def resize_sidebar(self):
        for item in self.nav:
            item.ensurePolished()
        navigation_width = max(item.fontMetrics().horizontalAdvance(item.text()) for item in self.nav)
        self.sidebar.setFixedWidth(max(200, self.brand.sizeHint().width()+40, navigation_width+76))

    def update_language_font(self):
        family = self.language_choice.currentData(Qt.ItemDataRole.FontRole).family()
        self.language_choice.setStyleSheet(f"font-family:'{family}';")

    @staticmethod
    def table(headers):
        table = QTableWidget(0, len(headers))
        set_headers(table, headers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.verticalHeader().hide()
        table.setAlternatingRowColors(True)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        return table

    def navigate(self, index):
        self.pages.setCurrentIndex(index)
        self.title.setText(self.nav[index].text())
        for i, item in enumerate(self.nav):
            item.setChecked(i == index)

    def refresh_ports(self):
        selected = self.ports.currentData()
        self.ports.clear()
        self.firmware_ports = []
        try:
            for p in discover_ports():
                name = f"Power-uTrace · {p['port']}" if p.get("matching") else p["label"]
                self.ports.addItem(name, p["port"])
                if p.get("bootloader_candidate"):
                    self.firmware_ports.append(dict(port=p["port"], label=p["label"]))
        except Exception as exc:
            self.logs.append(tr('端口扫描失败：{0}', str(exc)))
        if not self.ports.count():
            self.ports.addItem(tr('未发现设备，请检查 USB 连接'), None)
        index = self.ports.findData(selected)
        if index >= 0:
            self.ports.setCurrentIndex(index)
        self.refresh_firmware_ports()

    def refresh_firmware_ports(self):
        selected = self.firmware_ports_combo.currentData() if hasattr(self, "firmware_ports_combo") else None
        self.firmware_ports = []
        if not hasattr(self, "firmware_ports_combo"):
            return
        self.firmware_ports_combo.clear()
        try:
            for item in discover_ports():
                if item.get("bootloader_candidate"):
                    self.firmware_ports.append(item)
                    prefix = "Power-uTrace · " if item.get("matching") else tr('更新设备 · ')
                    self.firmware_ports_combo.addItem(prefix+item["label"], item["port"])
        except Exception as exc:
            bind_caption(self.firmware_status, 'setText', caption('扫描串口失败：{0}', str(exc)))
        if not self.firmware_ports:
            self.firmware_ports_combo.addItem(tr('未发现可更新的设备'), None)
        else:
            index = self.firmware_ports_combo.findData(selected)
            if index >= 0:
                self.firmware_ports_combo.setCurrentIndex(index)
        self.update_firmware_controls()

    def update_firmware_controls(self):
        if not hasattr(self, "firmware_safe_check"):
            return
        busy = self.firmware_worker is not None or self.firmware_entry is not None
        ready = self.firmware_ports_combo.currentData() is not None
        self.firmware_ports_combo.setEnabled(not busy)
        self.firmware_refresh.setEnabled(not busy)
        self.firmware_choose.setEnabled(not busy and ready and self.worker is None and self.firmware_safe_check.isChecked())
        self.firmware_enter.setEnabled(bool(not busy and self.connected and self.metadata and self.status
            and time.monotonic()-self.status_host < 0.8 and not self.metadata["demo"]
            and self.metadata["caps"]["features"] & BOOT_ENTRY_FEATURE))

    def enter_firmware_mode(self):
        if not self.firmware_enter.isEnabled() or not self.worker:
            return
        answer = QMessageBox.question(self, tr('进入升级模式'),
            tr('设备将关闭输出并停止记录，然后进入更新模式。请保持 USB 连接和供电。继续？'),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.firmware_entry = (self.metadata["port"], self.metadata["info"]["uid"])
        self.firmware_state = "entering"
        self.firmware_safe_check.setChecked(False)
        self.firmware_safe_check.setEnabled(False)
        self.firmware_progress.setValue(0)
        bind_caption(self.firmware_status, 'setText', caption('正在结束测量连接，准备进入升级模式…'))
        self.disconnect()
        self.update_controls()

    def choose_firmware(self):
        if self.firmware_worker or self.firmware_entry:
            return
        if self.worker is not None:
            QMessageBox.warning(self, tr('请先断开设备'), tr('请先关闭输出并断开测量连接，再更新固件。'))
            return
        if not self.firmware_safe_check.isChecked():
            QMessageBox.warning(self, tr('请确认设备状态'), tr('升级需要设备输出关闭，并保持 USB 供电直到完成。'))
            return
        port = self.firmware_ports_combo.currentData()
        if not port:
            QMessageBox.information(self, tr('未发现开发板串口'), tr('请按住板上“返回”键并复位设备，再刷新 USB 端口列表。'))
            return
        filename, _ = QFileDialog.getOpenFileName(
            self, tr('选择 Keil 应用固件'), str(Path(self.firmware_image).parent if self.firmware_image else Path.home()),
            tr('STM32 二进制固件 (*.bin);;所有文件 (*)'))
        if not filename:
            return
        self.firmware_image = filename
        answer = QMessageBox.warning(
            self, tr('确认升级固件'),
            tr('设备：{0}\n固件：{1}\n\n升级会擦除当前应用，单槽方案无法自动回滚。若传输中断，可重新进入引导模式并重试。确认继续？', str(port), str(Path(filename).name)),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel)
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.firmware_state = "running"
        self.firmware_safe_check.setEnabled(False)
        self.firmware_progress.setValue(0)
        bind_caption(self.firmware_status, 'setText', caption('正在连接引导程序：{0}', str(port)))
        self.firmware_worker = FirmwareUpdateWorker(port, filename, self.mailbox, self)
        self.firmware_worker.finished.connect(self.firmware_update_finished)
        self.firmware_worker.start()
        self.update_controls()

    def firmware_update_finished(self):
        self.tick()
        worker, self.firmware_worker = self.firmware_worker, None
        worker.deleteLater()
        self.firmware_safe_check.setEnabled(True)
        self.update_firmware_controls()
        self.refresh_firmware_ports()
        self.update_controls()
        if self.closing:
            self.close()

    def connect_selected(self):
        if self.firmware_worker or self.firmware_entry:
            return
        if self.worker:
            self.disconnect()
        elif self.ports.currentData():
            self.connect_port(self.ports.currentData())

    def connect_port(self, port):
        if self.worker or self.firmware_worker or self.firmware_entry:
            return
        self.metadata = self.status = None
        self.samples.clear()
        self.last_ads_current = None
        self.current_filter.clear()
        self.chart.clear()
        self.dirty_voltage = False
        self.pending_actions.clear()
        bind_caption(self.control_feedback, 'setText', '')
        self.control_feedback.setVisible(False)
        self.mailbox = Mailbox()
        self.worker = DeviceWorker(port, self.mailbox, self)
        self.worker.finished.connect(self.worker_finished)
        self.worker.start()
        bind_caption(self.badge, 'setText', caption('●  正在连接…'))
        bind_caption(self.banner, 'setText', caption('正在握手并读取设备状态…'))
        self.update_controls()

    def disconnect(self):
        if self.worker:
            self.worker.request_stop()
            self.connect_button.setEnabled(False)
            bind_caption(self.banner, 'setText', caption('正在断开连接；电脑控制下会先关闭输出。'))

    def worker_finished(self):
        self.tick()
        worker, self.worker = self.worker, None
        self.connected = False
        self.zero_busy = False
        self.cutoff_pending = False
        if self.battery_busy():
            self.battery_pending = False
            self.battery_result = None
            self.battery_message = '连接已断开，放电模拟已中断。'
        if self.cutoff_result and self.cutoff_result[0].state == RULE_ARMED:
            self.cutoff_result = None
        if self.pending_actions:
            self.show_control_feedback(caption('连接已断开，操作结果未确认'), "error")
            self.pending_actions.clear()
        self.samples.clear()
        if self.firmware_entry:
            port, uid = self.firmware_entry
            self.firmware_entry = None
            if not self.closing:
                self.firmware_worker = FirmwareEntryWorker(port, uid, self.mailbox, self)
                self.firmware_worker.finished.connect(self.firmware_update_finished)
                self.firmware_worker.start()
        self.update_controls()
        worker.deleteLater()
        if self.closing:
            self.close()

    def send(self, name, *args):
        if self.worker and self.connected:
            if self.cal_editor.busy and name != 'off':
                self.statusBar().showMessage(tr('校准操作进行中，请等待完成；仍可关闭输出。'), 4000)
                return
            messages = {"acquire": tr('正在启用电脑控制…'), "release": tr('正在关闭输出并释放控制…'),
                        "voltage": tr('正在应用电压…'), "on": tr('正在请求开启输出…'),
                        "off": tr('正在请求关闭输出…'), "range": tr('正在应用量程…'), "clear": tr('正在清除故障…'),
                        "current_zero": tr('正在启动电流零点校准…')}
            if name in messages:
                self.pending_actions[name] = args
                self.show_control_feedback(messages[name], "pending")
            if self.worker.submit(name, *args) is False:
                self.pending_actions.pop(name, None)
                self.show_control_feedback(caption('命令队列已满，请稍后重试'), "error")
            self.update_controls()

    def show_control_feedback(self, text, level):
        bind_caption(self.control_feedback, 'setText', text)
        set_visual_state(self.control_feedback, "level", level)
        self.control_feedback.setVisible(bool(str(text)))
        self.control_feedback_until = time.monotonic()+2.5 if level == 'success' else 0

    def start_current_zero(self):
        if not self.status or self.status.range > 3:
            return
        backup_dir = self.record_dir/'CalibrationBackups'/'DEMO' if self.metadata and self.metadata['demo'] else self.record_dir/'CalibrationBackups'/'Devices'
        self.send('current_zero', self.status.range, str(backup_dir))

    def apply_target(self):
        self.send("voltage", round(self.target.value()*1e6))

    def voltage_edited(self, value):
        self.dirty_voltage = True
        self.voltage_feedback = ("", 0)
        self.update_controls()

    def change_chart(self, *args):
        if not hasattr(self, "chart"):
            return
        self.chart.kind = ("current", "voltage", "power")[self.kind.currentIndex()]
        self.chart.seconds = (10, 30, 60)[self.window_span.currentIndex()]
        self.chart.end_offset_s = 0.0
        self.chart.y_limits = None
        self.chart.visible_sources = ({1} if self.fast_toggle.isChecked() else set()) | ({2} if self.ads_toggle.isChecked() else set())
        self.chart.update()

    def reset_chart_view(self):
        self.window_span.setCurrentIndex(0)
        self.chart.reset_view()

    def pause_chart(self):
        self.chart.set_paused(not self.chart.paused)
        self.update_pause_caption()

    def update_pause_caption(self):
        self.pause_button.setText(tr('继续显示') if self.chart.paused else tr('暂停显示'))

    def tick(self):
        data = self.mailbox.drain()
        if 'battery' in data:
            self.battery_result = data['battery']
            self.battery_pending = False
        if 'current_rule' in data:
            self.cutoff_result = data['current_rule']
            self.cutoff_pending = False
        if 'zero_event' in data:
            event = data['zero_event']
            self.zero_event = event
            self.zero_busy = event['state'] == 'capturing'
            if event['state'] == 'capturing':
                self.show_control_feedback(caption('正在采集零点，请保持无负载…'), 'pending')
            elif event['state'] == 'complete':
                label = RANGE_NAMES[event['range']]
                self.show_control_feedback(caption('电流零点校准完成 · {0}', str(label)), 'success')
                self.statusBar().showMessage(tr('零点已写入设备并完成读回校验。备份：{0}', str(event.get('backup') or tr('未改动，无需备份'))), 8000)
            elif event['state'] == 'error':
                self.show_control_feedback(event['message'], 'error')
        if "firmware_update" in data:
            update = data["firmware_update"]
            self.firmware_state = update["state"]
            if update["total"]:
                self.firmware_progress.setValue(100 if update["state"] == "complete" else
                    min(99, update["sent"]*100//update["total"]))
            bind_caption(self.firmware_status, 'setText', update['message'])
            if update["state"] == "ready" and update.get("port"):
                self.refresh_firmware_ports()
                index = self.firmware_ports_combo.findData(update["port"])
                if index >= 0:
                    self.firmware_ports_combo.setCurrentIndex(index)
            if update["state"] in ("complete", "failed"):
                self.logs.append(str(update["message"]))
            if update["state"] == "failed":
                self.statusBar().showMessage(str(update["message"]), 15000)
        if "metadata" in data:
            self.metadata = data["metadata"]
            self.update_metadata()
        if "connected" in data:
            self.connected = data["connected"]
        if "status" in data:
            self.status, self.status_host = data["status"], data["status_host"]
            bind_caption(self.actual_target, 'setText', caption('当前设定 {0} V', f'{self.status.setpoint_uV / 1000000.0:.3f}'))
            if not self.dirty_voltage and not self.target.hasFocus():
                self.target.blockSignals(True)
                self.target.setValue(self.status.setpoint_uV/1e6)
                self.target.blockSignals(False)
        if data["samples"]:
            for sample in data["samples"]:
                self.samples[sample.source] = (sample, time.monotonic())
                # Keep valid ADS values even if a later sample in this batch is invalid.
                if (sample.source == 2 and sample.current_nA is not None
                        and not sample.quality & I_CLIPPED and self.fresh_sample(2)):
                    self.last_ads_current = self.current_filter.push(sample)
                elif sample.source == 2:
                    # Invalid samples end the window without replacing the held value.
                    if sample.current_nA is None or sample.quality & I_CLIPPED:
                        self.current_filter.context = None
            self.chart.append(data["samples"])
        for event in data['cal_events']:
            self.cal_editor.handle(event)
        for name, ok in data["results"]:
            if name == 'battery_start' and not ok:
                self.battery_pending = False
                if not self.battery_result:
                    self.battery_message = '无法开始放电模拟。'
            if name == 'rule_start' and not ok:
                self.cutoff_pending = False
                self.cutoff_failed = True
            tracked = name in self.pending_actions
            self.pending_actions.pop(name, None)
            if name == "voltage" and ok:
                self.dirty_voltage = False
            if tracked:
                messages = {"acquire": tr('电脑控制已启用'), "release": tr('已关闭输出并释放控制'),
                            "voltage": tr('电压已应用：{0} V', f'{self.status.setpoint_uV / 1000000.0:.3f}') if self.status else tr('电压请求已确认'),
                            "on": tr('开启请求已确认'), "off": tr('关闭请求已确认'),
                            "range": tr('量程已应用'), "clear": tr('故障清除请求已确认')}
                if name != 'current_zero':
                    self.show_control_feedback(messages[name] if ok else tr('操作未完成，请在设备设置中查看详情'), "success" if ok else "error")
                if name == "voltage":
                    self.voltage_feedback = ("success" if ok else "error", time.monotonic()+1.5)
        for at, level, text in data["logs"]:
            self.logs.append(f"[{at}] [{level}] {text}")
            if level == "ERROR":
                self.statusBar().showMessage(text, 10000)
        if "recording" in data:
            self.update_recording(data["recording"])
        if "counters" in data:
            self.latest_counters = data["counters"]
        self.ui_dropped = data["ui_dropped"]
        self.update_readings()
        self.update_controls()

    def update_metadata(self, bind_editor=True):
        m = self.metadata
        caps = m["caps"]
        self.target.setRange(caps["voltage_min_uV"]/1e6, caps["voltage_max_uV"]/1e6)
        self.cutoff_voltage.setRange(caps['voltage_min_uV']/1e6, caps['voltage_max_uV']/1e6)
        self.cutoff_voltage.setSingleStep(caps['voltage_step_uV']/1e6)
        info = m["info"]
        bind_caption(self.device_text, 'setText', caption('{0}\n固件版本  {1}\n设备编号  {2}', tr('演示设备') if m['demo'] else 'Power-uTrace', str(info['firmware']), str(info['uid'])))
        bind_caption(self.diagnostic_identity, 'setText', caption('{0}  ·  FW {1}  ·  wire v1\nUID  {2}\nFAST 配置 0x{3}  /  ADS 配置 0x{4}\n当前 RAW 周期 {5} µs · 三路订阅 · 连接不自动开启输出', tr('演示设备') if m['demo'] else m['port'], str(info['firmware']), str(info['uid']), f"{caps['fast_config']:08X}", f"{caps['ads_config']:08X}", str(caps['raw_period_us'])))
        entries = m["calibration"]["entries"]
        self.cal_table.setRowCount(len(entries))
        for row, entry in enumerate(entries):
            values = ("FAST / MCU ADC" if entry["source"] == 1 else "ADS1115",
                      RANGE_NAMES[entry["range"]] if entry["quantity"] == 1 else tr('电压'), tr('有效系数') if entry["valid"] and m["calibration"]["revision"] else tr('默认参数'),
                      f"{entry['zero']:.6g}", f"{entry['gain']:.9g}")
            for col, value in enumerate(values):
                self.cal_table.setItem(row, col, QTableWidgetItem(value))
        bind_caption(self.cal_note, 'setText', caption('校准修订号 {0} · UID {1}\n系数标志、设备有效位和数据质量共同决定读数有效性。', str(m['calibration']['revision']), str(info['uid'])))
        if bind_editor:
            self.cal_editor.bind(m)

    def fresh_sample(self, source):
        entry = self.samples.get(source)
        if not entry or not self.connected or not self.status:
            return None
        s, host = entry
        now = time.monotonic()
        if now-host > 0.35 or now-self.status_host > 0.8:
            return None
        estimated_device_now = self.status.t_us+int((now-self.status_host)*1e6)
        stale_us = self.metadata["config"]["stale_us"] if self.metadata else 100000
        if estimated_device_now-s.t_us > stale_us or s.t_us-estimated_device_now > 200000:
            return None
        if s.config_rev != self.status.config_rev or s.cal_rev != self.status.cal_rev or s.range != self.status.range:
            return None
        return s

    def update_readings(self):
        ads, fast = self.fresh_sample(2), self.fresh_sample(1)
        # Hold the last valid ADS value until another valid ADS sample arrives.
        if not self.connected:
            self.last_ads_current = None
            self.current_filter.clear()
        if ads and ads.current_nA is not None and not ads.quality & I_CLIPPED:
            self.last_ads_current = self.current_filter.push(ads)
        if self.last_ads_current is not None:
            live = bool(ads and ads.current_nA is not None and not ads.quality & I_CLIPPED)
            self.current.set(*current_reading(self.last_ads_current, self.current_filter.range_id),
                             tr('0.7 秒平均') if live else tr('保持上次读数'))
            self.current.subtitle.setStyleSheet("font-size:11px;color:"+("#8A9BA8" if live else "#F1BC6B"))
        elif ads:
            if ads.quality & I_CLIPPED:
                self.current.set("OL", "", tr('电流超出量程'))
            elif ads.current_nA is None:
                self.current.set("—", "", tr('等待有效读数'))
        else:
            self.current.set("—", "", tr('等待测量'))
        main = ads if ads and ads.current_nA is not None else fast
        if main:
            voltage = main if main.voltage_uV is not None else ads if ads and ads.voltage_uV is not None else fast
            self.voltage.set(*quantity(voltage.voltage_uV if voltage else None, "voltage"), "" if voltage and voltage.voltage_uV is not None else tr('暂无有效读数'))
            self.power.set(*quantity(main.power_nW, "power"), tr('暂无有效读数') if main.power_nW is None else "")
        else:
            for metric in (self.voltage, self.power):
                metric.set("—", "", "")
        texts = []
        for source, sample in ((1, fast), (2, ads)):
            number, unit = current_reading(sample.current_nA if sample else None,
                                          sample.range if sample else self.status.range if self.status else None, source)
            texts.append(f"{'FAST' if source == 1 else 'ADS'}  {number} {unit}")
        self.fast_reading.setText("    ·    ".join(texts))
        if self.connected and self.status and self.status.calibrated:
            self.energy.set(f"{self.status.energy_nJ/3.6e9:.4f}", "mWh", "")
        else:
            self.energy.set("—", "mWh", tr('暂无累计数据'))
        stats = self.latest_counters
        bind_caption(self.stream_info, 'setText', caption('已接收 {0} 点  ·  RAW 缺口 {1}  ·  坏帧 {2}  ·  UI 跳过 {3} 点', f"{stats.get('received', 0):,}", str(stats.get('raw_gaps', 0)), str(stats.get('bad_frames', 0)), str(getattr(self, 'ui_dropped', 0))))

    def update_controls(self):
        connected = self.connected
        if self.control_feedback_until and time.monotonic() >= self.control_feedback_until:
            self.control_feedback.setVisible(False)
            self.control_feedback_until = 0
        fresh = (connected and not self.firmware_entry and not self.firmware_worker
                 and self.status is not None and time.monotonic()-self.status_host < 0.8)
        remote = fresh and self.status.owner == 1
        busy = (self.worker is not None and not connected) or self.firmware_worker is not None or self.firmware_entry is not None
        self.ports.setEnabled(not self.worker and not self.firmware_worker and not self.firmware_entry)
        self.refresh.setEnabled(not self.worker and not self.firmware_worker and not self.firmware_entry)
        self.demo_button.setEnabled(not self.worker and not self.firmware_worker and not self.firmware_entry)
        self.connect_button.setText(tr('正在升级…') if self.firmware_worker else tr('正在连接…') if busy else tr('断开连接') if connected else tr('连接设备'))
        set_visual_state(self.connect_button, "connectionActive", connected)
        self.connect_button.setEnabled(not busy and self.firmware_worker is None)
        pending = dict(self.pending_actions)
        if self.cal_editor.busy:
            pending['calibration_busy'] = ()
        self.acquire_button.setEnabled(fresh and not pending)
        self.acquire_button.setText(tr('正在启用…') if "acquire" in pending else tr('正在结束…') if "release" in pending else tr('结束电脑控制') if remote else tr('启用电脑控制'))
        self.acquire_button.setToolTip(tr('关闭输出并将控制交还给设备。') if remote else tr('启用后可在电脑上设定电压和开关输出。'))
        set_visual_state(self.acquire_button, "controlState", "pending" if "acquire" in pending or "release" in pending else "remote" if remote else "")
        self.owner_label.setText(tr('由电脑控制') if remote else tr('由设备控制 · 仅查看') if fresh else tr('连接后可控制供电'))
        self.output_state.setText(tr(OUTPUT_NAMES[self.status.output]) if fresh and self.status.output < 5 else tr('等待设备') if connected else tr('未连接'))
        self.output_state.setStyleSheet("color:#FFAFBC;background:#41232C" if fresh and self.status.fault_flags else
                                       "color:#9CF5D9;background:#16382F" if fresh and self.status.output == 2 else
                                       "color:#8A9BA8;background:#182630")
        for widget in (self.target, self.step, self.apply_voltage, self.range_choice, self.apply_range):
            widget.setEnabled(remote and not pending)
        self.apply_voltage.setText(tr('正在应用…') if "voltage" in pending else tr('已应用') if self.voltage_feedback[0] == "success" and time.monotonic()<self.voltage_feedback[1] else tr('应用失败') if self.voltage_feedback[0] == "error" and time.monotonic()<self.voltage_feedback[1] else tr('应用电压'))
        set_visual_state(self.apply_voltage, "controlState", "pending" if "voltage" in pending else self.voltage_feedback[0] if time.monotonic()<self.voltage_feedback[1] else "")
        range_ready = bool(remote and not pending and self.status.output not in (1, 3))
        self.range_choice.setEnabled(range_ready)
        self.apply_range.setEnabled(range_ready)
        self.auto_range_button.setVisible(bool(connected and self.status and self.status.range_mode))
        self.auto_range_button.setEnabled(range_ready)
        self.output_button.setEnabled(bool(remote and not self.status.fault_flags and self.status.output not in (1, 3) and
                                          (not pending or self.status.output == 2) and "off" not in pending))
        output = self.status.output if fresh else 0
        self.output_button.setText(tr('正在关闭…') if "off" in pending or output == 3 else tr('正在开启…') if "on" in pending or output == 1 else tr('关闭输出') if output == 2 else tr('开启输出'))
        set_visual_state(self.output_button, "controlState", "pending" if "on" in pending or "off" in pending or output in (1, 3) else "on" if output == 2 else "")
        self.output_button.setToolTip(tr('关闭输出（快捷键 Esc）') if output == 2 else tr('请先启用电脑控制') if not remote else tr('向负载供电'))
        self.apply_voltage.setToolTip(tr('请先启用电脑控制') if not remote else tr('应用设定电压'))
        self.off_button.setEnabled(connected)
        stop_visible = bool(connected and self.status and self.status.output in (1, 2, 3)
                            and not (remote and self.status.output == 2 and not self.status.fault_flags))
        self.off_button.setVisible(stop_visible)
        self.clear_fault.setEnabled(bool(remote and not pending and self.status.fault_flags and self.status.output in (0, 4)))
        self.clear_fault.setVisible(bool(connected and self.status and self.status.fault_flags))
        self.fault_label.setVisible(bool(connected and self.status and self.status.fault_flags))
        active_recording = bool(self.recording and self.recording.get('state') in ('recording', 'saving'))
        zero_supported = bool(self.metadata and self.metadata.get('caps', {}).get('features', 0) & 0x2000)
        self.zero_button.setEnabled(bool(fresh and zero_supported and self.status.output == 2
                                         and self.status.setpoint_uV == 1_000_000
                                         and not self.status.fault_flags and not pending and not self.zero_busy
                                         and not active_recording and not self.cal_editor.busy))
        self.zero_button.setText(tr('正在采集零点…') if self.zero_busy else tr('电流清零'))
        zero_tip = ('输出设为 1.00 V 并开启，确认已移除负载（0 µA）。采集约 2 秒；保存时输出短暂关闭，完成后恢复 1.00 V。'
                    if remote else '请先接管设备，将输出设为 1.00 V 并开启，确认无负载（0 µA）；点击后自动接管并采集约 2 秒。保存时输出短暂关闭，完成后恢复 1.00 V。')
        bind_caption(self.zero_button, 'setToolTip', caption(zero_tip) if zero_supported else caption('此功能需要固件 v0.4.22 或更新版本。'))
        self.reset_button.setEnabled(remote and not pending)
        self.read_cal_button.setEnabled(connected and not self.cal_editor.busy)
        self.export_cal_button.setEnabled(bool(self.metadata))
        self.restore_cal_button.setEnabled(bool(connected and not self.cal_editor.busy))
        self.record_button.setEnabled(connected and (not self.recording or self.recording["state"] not in ("saving",)))
        self.sim_load.setEnabled(bool(connected and self.metadata and self.metadata["demo"]))
        demo = bool(connected and self.metadata and self.metadata["demo"])
        self.sim_load.setVisible(demo)
        self.sim_load_label.setVisible(demo)
        self.demo_panel.setVisible(not connected or demo)
        self.ports.setVisible(not connected)
        self.refresh.setVisible(not connected)
        self.connection_name.setVisible(connected)
        self.connection_name.setText(tr('演示设备 · 模拟数据') if demo else f"Power-uTrace  ·  {self.metadata['port']}" if connected and self.metadata else "")
        self.update_firmware_controls()
        if connected and self.metadata:
            mode = tr('DEMO · 软件模型') if self.metadata["demo"] else self.metadata["port"]
            self.badge.setText(tr('●  演示模式') if self.metadata["demo"] else tr('●  已连接'))
            self.badge.setStyleSheet("color:#F1BC6B" if self.metadata["demo"] else "color:#58EDC2")
            if not fresh:
                bind_caption(self.banner, 'setText', caption('设备连接已过期，控制已暂停，正在等待恢复。'))
            elif self.status.fault_flags:
                bind_caption(self.banner, 'setText', caption('保护已触发：{0}。请检查负载与接线，解除后手动请求清除。', str(fault_text(self.status.fault_flags))))
            else:
                self.banner.setText(tr('演示数据 · 未连接真实硬件。') if self.metadata["demo"] else "")
            if self.status:
                r = self.status.range
                range_text = tr('{0} · 当前 {1}', tr('工程手动') if self.status.range_mode else tr('自动量程'), RANGE_NAMES[r] if r < 4 else tr('建立中'))
                self.range_label.setText(range_text)
                requested = RANGE_NAMES[self.range_choice.currentIndex()-1] if self.range_choice.currentIndex() else "AUTO"
                bind_caption(self.engineering_range_label, 'setText', caption('{0}；待应用选择 {1}。硬件保护可强制回退。', str(range_text), str(requested)))
                self.range_label.setStyleSheet("color:#F1BC6B" if self.status.range_mode else "color:#8A9BA8")
                self.fault_label.setText(fault_text(self.status.fault_flags))
                self.footer.setText(tr('  暂停仅冻结波形，测量与记录继续。') if self.chart.paused else tr('  Esc 关闭输出') if self.status.output in (1, 2, 3) else tr('  准备就绪'))
        elif not self.worker:
            bind_caption(self.badge, 'setText', caption('●  未连接'))
            self.badge.setStyleSheet("color:#8A9BA8")
            self.banner.setText("")
            bind_caption(self.range_label, 'setText', caption('实际量程 —'))
            bind_caption(self.engineering_range_label, 'setText', caption('实际量程 —'))
            bind_caption(self.device_text, 'setText', caption('尚未连接设备'))
            bind_caption(self.diagnostic_identity, 'setText', caption('尚未连接设备'))
            bind_caption(self.footer, 'setText', caption('  连接设备，开始测量'))
        self.banner.setVisible(bool(self.banner.text()))
        self.cal_editor.update_controls()
        if self.cal_editor.busy:
            self.firmware_enter.setEnabled(False)
            self.record_button.setEnabled(False)
            self.sim_load.setEnabled(False)
        if self.cal_editor.busy == 'write':
            self.connect_button.setEnabled(False)
        self.update_cutoff_controls()
        self.update_battery_controls()
        if self.battery_busy():
            for widget in (self.target, self.output_button, self.range_choice, self.apply_range,
                           self.auto_range_button, self.reset_button, self.firmware_enter):
                widget.setEnabled(False)

    def toggle_recording(self):
        if self.recording and self.recording["state"] == "recording":
            self.send("record_stop")
            return
        default = self.record_dir/f"utrace_{datetime.now():%Y%m%d_%H%M%S}.csv"
        filename, _ = QFileDialog.getSaveFileName(self, tr('开始连续记录'), str(default), tr('CSV 文件 (*.csv)'))
        if filename:
            self.record_dir = Path(filename).parent
            self.send("record_start", str(Path(filename).with_suffix(".csv")))

    def update_recording(self, recording, active=True):
        if active:
            self.recording = recording
        state = recording["state"]
        text = self.recording_state_text(state)
        if active:
            bind_caption(self.record_status, 'setText', caption('{0} · {1} 点  ', str(text), f"{recording['rows']:,}"))
            self.record_button.setText(tr('停止并保存') if state == "recording" else tr('正在保存…') if state == "saving" else tr('开始记录'))
        existing = next((i for i, r in enumerate(self.recordings) if r["path"] == recording["path"]), None)
        if existing is None:
            self.recordings.append(dict(recording))
            existing = len(self.recordings)-1
            self.records_table.setRowCount(len(self.recordings))
        self.recordings[existing] = dict(recording)
        self.records_empty.setVisible(False)
        self.records_table.setVisible(True)
        self.record_folder_button.setEnabled(True)
        count_text = f"{recording['rows']:,}" if isinstance(recording['rows'], int) else "—"
        for col, value in enumerate((Path(recording["path"]).name, text, count_text, recording["path"])):
            self.records_table.setItem(existing, col, QTableWidgetItem(value))

    @staticmethod
    def recording_state_text(state):
        return {"recording": tr('正在记录'), "saving": tr('正在保存'),
                "complete": tr('已保存'), "failed": tr('记录失败')}.get(state, state)

    def retranslate_recordings(self):
        for row, record in enumerate(self.recordings):
            self.records_table.item(row, 1).setText(self.recording_state_text(record['state']))
        if self.recording is not None:
            self.update_recording(self.recording)
        row = self.records_table.currentRow()
        if row >= 0 and self.record_detail.isVisibleTo(self.pages.widget(1)):
            expanded = self.record_details_toggle.isChecked()
            self.inspect_record(row)
            self.record_details_toggle.setChecked(expanded)

    def open_record(self):
        filename, _ = QFileDialog.getOpenFileName(self, tr('打开测量记录'), str(self.record_dir), tr('CSV 文件 (*.csv)'))
        if filename:
            self.update_recording(dict(path=filename, state="complete", rows=None), active=False)
            self.inspect_record(next(i for i, r in enumerate(self.recordings) if r["path"] == filename))

    def inspect_record(self, row):
        if not 0 <= row < len(self.recordings):
            return
        path = Path(self.recordings[row]["path"])
        self.records_table.selectRow(row)
        self.record_detail.setToolTip("")
        self.record_detail.setVisible(True)
        self.record_technical.setVisible(False)
        self.record_raw_detail.clear()
        self.record_details_toggle.setChecked(False)
        try:
            meta = path.with_suffix(".meta.json")
            details = meta.read_text(encoding="utf-8") if meta.exists() else ""
            try:
                metadata = json.loads(details) if details else {}
                if not isinstance(metadata, dict):
                    metadata = {}
            except json.JSONDecodeError:
                metadata = {}
            with path.open(encoding="utf-8-sig", newline="") as source:
                reader = csv.reader(source)
                preview = [next(reader, []) for i in range(4)]
            record = self.recordings[row]
            count = metadata.get('rows', record['rows'])
            if isinstance(count, int):
                self.records_table.item(row, 2).setText(f"{count:,}")
            state = {"recording": tr('正在记录'), "saving": tr('正在保存'), "complete": tr('已保存'), "failed": tr('记录失败')}.get(metadata.get('state', record['state']), tr('已保存'))
            lines = [path.name, tr('状态  {0}', str(state)), tr('采样点数  {0}', f'{count:,}') if isinstance(count, int) and count else tr('采样点数  —'), tr('保存位置  {0}', str(path.parent))]
            if metadata.get('started_utc'):
                try:
                    started = datetime.fromisoformat(metadata['started_utc']).astimezone()
                    lines.insert(2, tr('开始时间  {0}', f'{started:%Y-%m-%d %H:%M:%S}'))
                except (ValueError, TypeError):
                    pass
            self.record_detail.setPlainText("\n".join(lines))
            self.record_raw_detail.setPlainText(details+tr('\n\n采样预览：\n')+"\n".join(",".join(line) for line in preview))
            self.record_technical.setVisible(True)
            for col in range(self.records_table.columnCount()):
                self.records_table.item(row, col).setToolTip(str(path))
        except (OSError, UnicodeError, csv.Error) as exc:
            self.record_detail.setPlainText(tr('无法读取文件，请检查文件是否存在或正在被占用。\n{0}', str(path.name)))
            self.record_detail.setToolTip(str(exc))

    def show_record_folder(self):
        row = self.records_table.currentRow()
        folder = Path(self.recordings[row]["path"]).parent if 0 <= row < len(self.recordings) else self.record_dir
        if folder.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))

    def export_calibration(self):
        if not self.metadata:
            return
        filename, _ = QFileDialog.getSaveFileName(self, tr('导出设备校准快照'), str(self.record_dir/"calibration_snapshot.json"), tr('JSON 文件 (*.json)'))
        if filename:
            try:
                Path(filename).write_text(json.dumps(self.metadata, ensure_ascii=False, indent=2), encoding="utf-8")
                self.statusBar().showMessage(tr('设备快照已保存'), 5000)
            except OSError as exc:
                QMessageBox.warning(self, tr('保存失败'), str(exc))

    def reset_counters(self):
        answer = QMessageBox.question(self, tr('清零累计'), tr('确认清零设备本次累计数据？已保存的测量文件不受影响。'))
        if answer == QMessageBox.StandardButton.Yes:
            self.send("reset")

    def closeEvent(self, event):
        if ((self.worker and self.worker.isRunning()) or
                (self.firmware_worker and self.firmware_worker.isRunning())):
            self.closing = True
            if self.worker and self.worker.isRunning():
                self.disconnect()
            else:
                self.statusBar().showMessage(tr('固件升级正在进行；完成后窗口会自动关闭。'), 0)
            event.ignore()
        else:
            self.timer.stop()
            event.accept()
