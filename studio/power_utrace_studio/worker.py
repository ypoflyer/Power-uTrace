"""Serial I/O in one QThread, bounded UI mailbox, independent disk writer."""
from .i18n import caption, tr
from collections import deque
from dataclasses import asdict
from datetime import datetime
import queue
import threading
import time

from PySide6.QtCore import QThread

from .models import Status, parse_samples, fault_text
from .recording import Recorder
from .session import DeviceSession, SerialTransport, CommandError, discover_ports
from .simulator import SimulatorTransport
from .firmware_update import BootloaderClient, wait_for_bootloader
from .calibration import RawCapture
from .selfload import SelfloadCapture
from .current_rule import RULE_ARMED, RULE_TRIGGERED, save_trigger
from .battery import BatteryRun, FEATURE_BATTERY, MAX_DROP_UV


class Mailbox:
    def __init__(self):
        self.lock = threading.Lock()
        self.latest = {}
        self.samples = deque(maxlen=20000)
        self.logs = deque(maxlen=1000)
        self.results = deque(maxlen=64)
        self.cal_events = deque(maxlen=64)
        self.ui_dropped = 0
        self.update = None

    def publish(self, **values):
        with self.lock:
            self.latest.update(values)

    def append(self, samples):
        with self.lock:
            self.ui_dropped += max(0, len(self.samples)+len(samples)-self.samples.maxlen)
            self.samples.extend(samples)

    def log(self, level, message):
        with self.lock:
            self.logs.append((datetime.now().astimezone().isoformat(timespec="seconds"), level, message))

    def result(self, name, ok):
        with self.lock:
            self.results.append((name, ok))

    def drain(self):
        with self.lock:
            data = dict(self.latest, samples=list(self.samples), logs=list(self.logs),
                        results=list(self.results), cal_events=list(self.cal_events), ui_dropped=self.ui_dropped)
            if self.update is not None:
                data["firmware_update"] = self.update
                self.update = None
            self.latest.clear()
            self.samples.clear()
            self.logs.clear()
            self.results.clear()
            self.cal_events.clear()
            return data

    def calibration_event(self, state, **values):
        with self.lock:
            self.cal_events.append(dict(state=state, **values))

    def update_progress(self, sent, total, message, state="running", error="", port=None):
        with self.lock:
            self.update = dict(sent=sent, total=total, message=message, state=state, error=error, port=port)


class FirmwareEntryWorker(QThread):
    def __init__(self, port, uid, mailbox, parent=None):
        super().__init__(parent)
        self.port, self.uid, self.mailbox = port, uid, mailbox

    def run(self):
        session = None
        try:
            previous_ports = {p["port"] for p in discover_ports()}
            session = DeviceSession(SerialTransport(self.port))
            session.connect()
            if session.info.uid != self.uid:
                raise RuntimeError(tr('设备身份已改变，已取消进入升级模式'))
            self.mailbox.update_progress(0, 0, caption('正在关闭输出、停止采样并进入升级模式…'), "entering")
            try:
                session.enter_bootloader()
            except (TimeoutError, OSError):
                # A lost reset acknowledgement is ambiguous; require the
                # read-only bootloader handshake before reporting readiness.
                if not session.closed:
                    raise
            self.mailbox.update_progress(0, 0, caption('等待设备重新识别 USB 引导端口…'), "entering")
            port = wait_for_bootloader(self.port, previous_ports)
            self.mailbox.update_progress(0, 0, caption('已进入升级模式：{0}。请选择应用固件并升级。', str(port)), "ready", port=port)
        except Exception as exc:
            self.mailbox.update_progress(0, 0, caption('进入升级模式失败：{0}', str(exc)), "failed", str(exc))
        finally:
            if session:
                for error in session.close():
                    self.mailbox.log("ERROR", error)


class FirmwareUpdateWorker(QThread):
    def __init__(self, port, image_path, mailbox, parent=None):
        super().__init__(parent)
        self.port, self.image_path, self.mailbox = port, image_path, mailbox

    def run(self):
        client = None
        try:
            from pathlib import Path
            image = Path(self.image_path).read_bytes()
            client = BootloaderClient(self.port, self.mailbox.update_progress)
            result = client.update(image)
            self.mailbox.update_progress(result["size"], result["size"],
                tr('升级完成，CRC32 {0}；设备已请求重启。', f"{result['crc32']:08X}"), "complete")
        except Exception as exc:
            self.mailbox.update_progress(0, 0, caption('升级失败：{0}；请保持设备供电并在引导模式下重新升级。', str(exc)), "failed", str(exc))
        finally:
            if client:
                try:
                    client.close()
                except Exception:
                    pass


class DeviceWorker(QThread):
    def __init__(self, port, mailbox, parent=None):
        super().__init__(parent)
        self.port, self.mailbox = port, mailbox
        self.actions = queue.PriorityQueue(maxsize=32)
        self.stop = threading.Event()
        self.order = 0
        self.command_epoch = 0
        self.session = self.recorder = None
        self.received = self.raw_gaps = 0
        self.last_samples = {}
        self.last_status = None
        self.next_status = 0
        self.capture = None
        self.capture_mode = None
        self.zero_backup_dir = None
        self.zero_restore_auto = False
        self.zero_restore_output = False

        self.rule_directory = None
        self.next_rule_poll = 0.0
        self.battery = None
        self.next_battery_poll = 0.0
        self.battery_valid_at = 0.0

    def _restore_zero_auto_range(self):
        # The zero capture starts with 1.00 V output enabled. The flash
        # transaction may leave it off; normalize range with output off, then
        # wait for a fresh FAST frame before restarting the regulator.
        restore_auto = self.zero_restore_auto
        restore_output = self.zero_restore_output
        self.zero_restore_auto = False
        self.zero_restore_output = False
        errors = []
        try:
            status = self.session.refresh_status()
            self.session.set_output(False)
            if restore_auto:
                status = self.session.set_range(0)
        except (CommandError, OSError, RuntimeError, ValueError) as exc:
            errors.append(str(exc))
        if restore_output and not errors:
            try:
                self.session.wait_for_fresh_fast_sample()
            except (CommandError, OSError, RuntimeError, ValueError, TimeoutError) as exc:
                errors.append(tr('等待新的 FAST 采样失败：{0}', str(exc)))
        if restore_output and not errors:
            try:
                status = self.session.set_output(True)
            except (CommandError, OSError, RuntimeError, ValueError) as exc:
                errors.append(tr('恢复 1.00 V 输出失败：{0}', str(exc)))
        if errors:
            message = tr('零点已结束，但恢复设备状态失败：{0}', '；'.join(errors))
            self.mailbox.log('ERROR', message)
            self.mailbox.publish(zero_event=dict(state='error', message=message))
        else:
            self.publish_status(status)
            self.mailbox.log('INFO', tr('零点校准完成，已恢复设备状态'))

    def publish_battery(self, state):
        run = self.battery
        self.mailbox.publish(battery=(state, run.charge, run.energy, run.progress, self.last_status.setpoint_uV))

    def stop_battery(self, state):
        try:
            status = self.session.set_output(False)
            self.publish_status(status)
            if status.output not in (0, 4):
                raise RuntimeError('Battery output state not confirmed')
            try:
                self.battery.observe(status)
            except ValueError:
                pass
            self.publish_battery(state)
        except Exception:
            self.request_stop()
            raise
        finally:
            self.battery = None

    def poll_battery(self, now):
        run = self.battery
        status = self.session.refresh_status()
        self.publish_status(status)
        if status.owner != 1 or status.fault_flags or status.output not in (1, 2):
            self.stop_battery('interrupted')
            return
        try:
            run.observe(status)
        except ValueError:
            self.stop_battery('interrupted')
            return
        if status.valid_us > run.valid_us:
            run.valid_us = status.valid_us
            self.battery_valid_at = now
        if now - self.battery_valid_at > 3:
            self.stop_battery('measurement')
            return
        caps = self.session.caps
        if run.progress >= run.curve.limit(caps.voltage_min_uV / 1e6):
            self.stop_battery('complete')
            return
        if status.output == 2:
            target = run.curve.setpoint(run.progress, caps)
            max_drop = (MAX_DROP_UV // caps.voltage_step_uV) * caps.voltage_step_uV
            voltage = max(target, status.setpoint_uV - max_drop)
            if voltage < status.setpoint_uV:
                self.publish_status(self.session.lower_battery_voltage(voltage))
        self.publish_battery('running')

    def poll_current_rule(self):
        result = self.session.current_rule_result()
        path = error = None
        if result.state == RULE_TRIGGERED:
            try:
                path = save_trigger(self.rule_directory, self.session.info, result)
            except OSError as exc:
                error = str(exc)
            self.log('EVENT', tr('触发电流 {0} mA · 设备时钟：越限 {1} µs，关断 {2} µs',
                                 f'{result.current_nA / 1e6:.6f}', result.sample_us, result.cutoff_us))
        if result.state != RULE_ARMED:
            self.rule_directory = None
        self.mailbox.publish(current_rule=(result, path, error))

    def submit(self, name, *args):
        if name == "off":
            self.command_epoch += 1
            if self.capture_mode == 'current_zero':
                self.zero_restore_output = False
        self.order += 1
        try:
            self.actions.put_nowait((0 if name == "off" else 1, self.order, name, args, self.command_epoch))
            return True
        except queue.Full:
            self.mailbox.log("ERROR", tr('命令队列已满，请等待当前操作完成'))
            return False

    def request_stop(self):
        self.zero_restore_output = False
        self.stop.set()

    def log(self, level, message):
        self.mailbox.log(level, message)
        if self.recorder:
            self.recorder.event(level, message)

    def publish_status(self, status):
        if self.capture:
            try:
                self.capture.check_status(status)
            except ValueError as exc:
                self.capture = None
                self.mailbox.calibration_event('error', message=str(exc))
        if self.last_status:
            if status.fault_flags != self.last_status.fault_flags:
                self.log("ERROR" if status.fault_flags else "INFO", fault_text(status.fault_flags))
            if (status.range, status.range_mode) != (self.last_status.range, self.last_status.range_mode):
                self.log("INFO", tr('量程更新：档位 {0}，{1}', str(status.range), tr('手动') if status.range_mode else 'AUTO'))
        self.last_status = status
        self.mailbox.publish(status=status, status_host=time.monotonic())

    def frame(self, frame):
        if frame.opcode == 0x8003 or (frame.kind == 4 and len(frame.payload) == 120):
            self.publish_status(Status.parse(frame.payload))
        elif frame.kind == 3 and frame.opcode in (0x8001, 0x8002) and self.session.caps:
            samples = parse_samples(frame, self.session.calibration, self.session.caps)
            if self.capture:
                self.capture.feed(samples)
            for sample in samples:
                previous = self.last_samples.get(sample.source)
                if previous:
                    index_gap = sample.index is not None and previous.index is not None and sample.index != previous.index+1
                    if index_gap:
                        self.raw_gaps += 1
                    sample.break_before |= index_gap or sample.config_rev != previous.config_rev or sample.cal_rev != previous.cal_rev or sample.range != previous.range or sample.t_us <= previous.t_us
                self.last_samples[sample.source] = sample
            self.received += len(samples)
            if self.recorder:
                self.recorder.samples(samples)
            self.mailbox.append(samples)
        elif frame.kind == 4:
            self.log("EVENT", tr('设备事件 0x{0} · {1}', f'{frame.opcode:04X}', str(frame.payload.hex(' '))))

    def action(self, name, args):
        s = self.session
        if self.battery and name in ('on', 'voltage', 'range', 'clear', 'reset', 'cal_capture',
                                     'cal_selfload_capture', 'cal_write', 'current_zero', 'rule_start', 'battery_start'):
            raise RuntimeError('Battery simulation is running')
        if self.rule_directory is not None and name in ('on', 'voltage', 'range', 'cal_capture', 'cal_selfload_capture', 'cal_write', 'current_zero'):
            raise RuntimeError('Stop the cutoff test before changing output or running calibration')
        if name == "acquire":
            self.publish_status(s.acquire())
        elif name == "release":
            if self.battery:
                self.stop_battery('stopped')
            self.publish_status(s.release())
        elif name == "voltage":
            self.publish_status(s.set_voltage(*args))
        elif name == "range":
            self.publish_status(s.set_range(*args))
        elif name in ("on", "off"):
            if self.battery and name == 'off':
                self.stop_battery('stopped')
            else:
                self.publish_status(s.set_output(name == "on"))
        elif name == 'battery_start':
            curve, = args
            s.require_remote()
            status = s.refresh_status()
            if (not s.caps.features & FEATURE_BATTERY or self.capture or self.rule_directory is not None
                    or status.owner != 1 or status.output or status.fault_flags or status.range_mode
                    or (not s.transport.is_demo and not status.calibrated)):
                raise RuntimeError('Battery simulation prerequisites')
            curve.check_device(s.caps)
            baseline = s.set_voltage(curve.setpoint(0, s.caps))
            self.battery = BatteryRun(curve, baseline)
            try:
                self.publish_status(s.set_output(True))
            except Exception:
                self.stop_battery('interrupted')
                raise
            self.battery_valid_at = self.next_battery_poll = time.monotonic()
            self.publish_battery('running')
        elif name == 'rule_start':
            if self.capture or self.rule_directory is not None:
                raise RuntimeError('A capture or cutoff test is already running')
            voltage_uV, threshold_nA, directory = args
            s.start_current_rule(voltage_uV, threshold_nA)
            self.rule_directory = directory
            self.next_rule_poll = 0.0
            self.publish_status(s.refresh_status())
        elif name == "clear":
            s.require_remote()
            s.command(0x0106)
            self.publish_status(s.refresh_status())
        elif name == "reset":
            s.require_remote()
            s.command(0x0302)
            self.publish_status(s.refresh_status())
        elif name == "calibration":
            s.read_calibration()
            self.mailbox.publish(metadata=s.metadata())
        elif name == 'current_zero':
            if self.capture or self.recorder or self.rule_directory is not None or self.battery:
                raise RuntimeError(tr('请先停止记录或当前测试，再进行电流清零'))
            range_id, backup_dir = args
            status = s.refresh_status()
            if status.output != 2 or status.setpoint_uV != 1_000_000 or status.fault_flags or status.range != range_id:
                raise RuntimeError(tr('请先将输出设为 1.00 V 并开启，确认无负载且电流为 0 µA 后再清零'))
            if status.owner != 1:
                status = s.acquire()
            if status.output != 2 or status.setpoint_uV != 1_000_000 or status.fault_flags or status.range != range_id:
                raise RuntimeError(tr('请先将输出设为 1.00 V 并开启，确认无负载且电流为 0 µA 后再清零'))
            if not s.caps.features & 0x2000:
                raise RuntimeError(tr('电流零点清零需要固件 v0.4.22 或更新版本'))
            self.zero_restore_auto = not bool(status.range_mode)
            self.zero_restore_output = True
            try:
                if self.zero_restore_auto:
                    # Freeze the no-load range while collecting its raw codes.
                    status = s.set_range(range_id + 1)
                s.set_ads_interval(100000)
                self.capture = RawCapture(status, 1, range_id, 0, 0)
            except Exception:
                self._restore_zero_auto_range()
                raise
            self.capture_mode = 'current_zero'
            self.zero_backup_dir = backup_dir
            self.mailbox.publish(zero_event=dict(state='capturing'))
            self.mailbox.log('INFO', tr('开始采集当前量程零点；请保持无负载'))
        elif name == 'cal_capture':
            if self.capture:
                raise RuntimeError(tr('正在采点，请等待完成'))
            # Preserve the previous calibration cadence; display uses full ADS rate.
            s.set_ads_interval(100000)
            self.capture = RawCapture(s.refresh_status(), *args)
            self.capture_mode = 'calibration'
            self.mailbox.calibration_event('capturing', message=caption('正在采集两路原始数据（2 秒）…'))
        elif name == 'cal_selfload_capture':
            if self.capture or self.recorder:
                raise RuntimeError(tr('请先停止记录或当前采点'))
            reference, range_id, expected_base = args
            s.read_calibration()
            self.mailbox.publish(metadata=s.metadata())
            if bytes.fromhex(s.calibration.raw_hex) != expected_base:
                raise ValueError(tr('设备校准已改变，请保存测量数据后重置本次采点'))
            self.capture = SelfloadCapture(s.refresh_status(), reference, range_id,
                                          expected_base, s.info, s.caps)
            self.capture_mode = 'selfload'
            s.set_ads_interval(100000)
            self.mailbox.calibration_event('capturing', message=caption('正在采集精密电流和电压（10 秒），请保持负载和标准表读数稳定…'))
        elif name == 'cal_cancel':
            self.capture = None
            self.capture_mode = None
            self.mailbox.calibration_event('cancelled', message=caption('采点已取消'))
        elif name == 'cal_write':
            if self.recorder or self.capture:
                raise RuntimeError(tr('请先停止记录和采点，再写入校准'))
            result = s.write_calibration(*args, progress=lambda text: self.mailbox.calibration_event('writing', message=text))
            self.last_samples.clear()
            self.mailbox.publish(metadata=s.metadata())
            self.publish_status(s.status)
            self.mailbox.calibration_event('written', message=caption('校准已写入并读回验证，修订 {0}', str(result['revision'])), **result)
        elif name == "record_start":
            if self.recorder:
                raise RuntimeError(tr('记录正在进行'))
            s.heartbeat()
            self.recorder = Recorder(args[0], dict(s.metadata(), initial_status=asdict(s.status)))
            self.mailbox.publish(recording=dict(path=str(self.recorder.path), state="recording", rows=0))
        elif name == "record_stop":
            if self.recorder:
                self.recorder.metadata["last_observed_status"] = asdict(s.status)
                self.recorder.metadata["raw_index_gaps"] = self.raw_gaps
                self.recorder.close_async()
        elif name == "sim_load":
            if not s.transport.is_demo:
                raise RuntimeError(tr('只允许修改演示负载'))
            s.transport.resistance = int(args[0])
        else:
            raise ValueError(tr('未知操作'))
        self.log("INFO", tr('操作完成：{0}', str(name)))

    def run(self):
        try:
            transport = SimulatorTransport() if self.port == "DEMO" else SerialTransport(self.port)
            self.session = DeviceSession(transport, self.frame)
            metadata = self.session.connect()
            self.mailbox.publish(metadata=metadata, connected=True)
            self.publish_status(self.session.status)
            self.log("INFO", tr('已连接 {0}，FW {1}；当前为观察模式', tr('演示模型') if metadata['demo'] else metadata['port'], str(metadata['info']['firmware'])))
            while not self.stop.is_set():
                self.session.heartbeat()
                try:
                    priority, order, name, args, epoch = self.actions.get_nowait()
                except queue.Empty:
                    pass
                else:
                    try:
                        if epoch != self.command_epoch and name in ("on", "voltage", "range", "acquire", "clear", "reset", 'cal_capture', 'cal_selfload_capture', 'cal_write', 'current_zero', 'rule_start', 'battery_start'):
                            self.log("INFO", tr('关闭输出请求已取消排队操作：{0}', str(name)))
                            self.mailbox.result(name, False)
                            if name.startswith('cal_'):
                                self.mailbox.calibration_event('error', message=caption('关闭输出请求已取消排队的校准操作'))
                            if name == 'current_zero':
                                self.mailbox.publish(zero_event=dict(state='error', message=tr('关闭输出请求已取消清零操作')))
                            continue
                        self.action(name, args)
                        self.mailbox.result(name, True)
                    except CommandError as exc:
                        self.log("ERROR", str(exc))
                        self.mailbox.result(name, False)
                        if name.startswith('cal_'):
                            self.mailbox.calibration_event('error', message=str(exc))
                        if name == 'current_zero':
                            self.mailbox.publish(zero_event=dict(state='error', message=str(exc)))
                        if exc.status in (10, 11, 12):
                            raise
                    except (ValueError, RuntimeError) as exc:
                        self.log("ERROR", str(exc))
                        self.mailbox.result(name, False)
                        if name.startswith('cal_'):
                            self.mailbox.calibration_event('error', message=str(exc))
                        if name == 'current_zero':
                            self.mailbox.publish(zero_event=dict(state='error', message=str(exc)))
                    except OSError as exc:
                        if not name.startswith("record_"):
                            raise
                        self.log("ERROR", tr('记录操作失败：{0}', str(exc)))
                        self.mailbox.result(name, False)
                self.session.set_ads_interval(100000 if self.capture else 10000)
                self.session.poll()
                now = time.monotonic()
                if self.battery and now >= self.next_battery_poll and not self.stop.is_set() and self.actions.empty():
                    try:
                        self.poll_battery(now)
                    except (CommandError, ValueError, RuntimeError) as exc:
                        self.log('ERROR', str(exc))
                        if not self.battery:
                            raise
                        self.stop_battery('interrupted')
                    self.next_battery_poll = now + .25
                if self.rule_directory is not None and now >= self.next_rule_poll:
                    self.poll_current_rule()
                    self.next_rule_poll = now + 0.15
                if self.capture and now >= self.capture.deadline:
                    capture = self.capture
                    mode = self.capture_mode
                    try:
                        capture.check_status(self.session.refresh_status())
                        point = capture.finish()
                        if mode == 'current_zero':
                            result = self.session.zero_current(point.range, point.raw_fast, point.raw_ads,
                                                               self.zero_backup_dir, restore_output=False)
                            self.last_samples.clear()
                            self.mailbox.publish(metadata=self.session.metadata(), status=self.session.status,
                                                 status_host=time.monotonic())
                            message = tr('零点已更新并保存') if result['changed'] else tr('当前量程零点没有变化')
                            self.mailbox.publish(zero_event=dict(state='complete', message=message,
                                range=point.range, fast=point.raw_fast, ads=point.raw_ads,
                                revision=result['revision'], backup=result['backup']))
                        else:
                            guided = isinstance(capture, SelfloadCapture)
                            self.mailbox.calibration_event('selfload_point' if guided else 'point', point=point,
                                message=caption('本点测量完成，请调整至下一电压，并调整负载保持同电流。') if guided else tr('采点完成，已保存 FAST 和 ADS 两路均值'))
                    except (ValueError, RuntimeError) as exc:
                        if mode == 'current_zero':
                            self.mailbox.publish(zero_event=dict(state='error', message=str(exc)))
                        else:
                            self.mailbox.calibration_event('error', message=str(exc))
                    finally:
                        if mode == 'current_zero':
                            self._restore_zero_auto_range()
                        self.capture = None
                        self.capture_mode = None
                        self.zero_backup_dir = None
                if now-self.session.last_rx > 1.2:
                    self.publish_status(self.session.refresh_status())
                if self.session.calibration and self.last_status and self.last_status.cal_rev != self.session.calibration.revision:
                    self.session.read_calibration()
                    self.mailbox.publish(metadata=self.session.metadata())
                if now >= self.next_status:
                    self.mailbox.publish(counters=dict(received=self.received, raw_gaps=self.raw_gaps,
                                         bad_frames=self.session.decoder.bad_frames+self.session.decoder.oversize_frames))
                    if self.recorder:
                        state = "failed" if self.recorder.error else "saving" if self.recorder.stop_event.is_set() else "recording"
                        if self.recorder.done.is_set():
                            state = "failed" if self.recorder.error else "complete"
                        self.mailbox.publish(recording=dict(path=str(self.recorder.path), state=state, rows=self.recorder.rows))
                        if self.recorder.done.is_set():
                            self.log("ERROR" if self.recorder.error else "INFO", self.recorder.error or tr('记录已保存：{0}', str(self.recorder.path)))
                            self.recorder = None
                    self.next_status = now+0.25
        except Exception as exc:
            self.log("ERROR", tr('连接结束：{0}', str(exc)))
        finally:
            if self.session:
                if self.zero_restore_auto:
                    self._restore_zero_auto_range()
                if self.battery:
                    try:
                        self.stop_battery('interrupted')
                    except (OSError, ValueError, RuntimeError) as exc:
                        self.log('ERROR', str(exc))
                if self.rule_directory is not None:
                    try:
                        self.session.set_output(False)
                        self.poll_current_rule()
                    except (OSError, ValueError, RuntimeError) as exc:
                        self.log('ERROR', str(exc))
                for error in self.session.close():
                    self.log("ERROR", tr('断开时未确认设备操作：{0}', str(error)))
            if self.recorder:
                try:
                    self.recorder.close()
                    self.mailbox.publish(recording=dict(path=str(self.recorder.path), state="failed" if self.recorder.error else "complete", rows=self.recorder.rows))
                except Exception as exc:
                    self.log("ERROR", str(exc))
            self.mailbox.publish(connected=False)
            self.log("INFO", tr('连接已关闭'))
