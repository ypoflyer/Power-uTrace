"""Bounded background CSV writer; preserves raw and invalid records."""
from .i18n import tr
import csv
from datetime import datetime, timezone
import json
from pathlib import Path
import queue
import threading
from . import APPLICATION_NAME, DEVELOPER, __version__

FIELDS = ("device_time_us", "voltage_time_us", "sample_index", "source", "range", "raw_i", "raw_v",
          "wire_quality", "quality", "config_rev", "cal_rev", "valid_i", "valid_v", "estimated_i", "estimated_v",
          "current_A", "voltage_V", "power_W", "estimated_current_A", "estimated_voltage_V",
          "estimated_power_W", "break_before")


def csv_row(s):
    calibrated_power = s.power_nW if s.valid_i and s.valid_v else None
    return (s.t_us, s.v_t_us, "" if s.index is None else s.index, "FAST" if s.source == 1 else "ADS",
            s.range, s.raw_i, s.raw_v, s.wire_quality, s.quality, s.config_rev, s.cal_rev, int(s.valid_i), int(s.valid_v),
            int(s.estimated_i), int(s.estimated_v),
            s.current_nA/1e9 if s.valid_i else "", s.voltage_uV/1e6 if s.valid_v else "",
            calibrated_power/1e9 if calibrated_power is not None else "",
            s.current_nA/1e9 if s.estimated_i else "", s.voltage_uV/1e6 if s.estimated_v else "",
            s.power_nW/1e9 if s.estimated and s.power_nW is not None else "", int(s.break_before))


class Recorder:
    def __init__(self, path, metadata):
        self.path = Path(path)
        self.metadata = dict(metadata, application=APPLICATION_NAME, application_version=__version__, developer=DEVELOPER,
                             started_utc=datetime.now(timezone.utc).isoformat(), state="recording")
        self.rows = 0
        self.error = None
        self.queue = queue.Queue(maxsize=512)
        self.stop_event, self.ready, self.done = threading.Event(), threading.Event(), threading.Event()
        for item in (self.path, self.path.with_suffix(".meta.json"), self.path.with_suffix(".events.jsonl")):
            if item.exists():
                raise FileExistsError(tr('文件已存在，请选择新名称：{0}', str(item.name)))
        self.thread = threading.Thread(target=self._run, name="utrace-csv", daemon=True)
        self.thread.start()
        if not self.ready.wait(2):
            self.stop_event.set()
            raise TimeoutError(tr('记录文件创建超时'))
        if self.error:
            raise OSError(self.error)

    def _metadata(self):
        target = self.path.with_suffix(".meta.json")
        temporary = target.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(self.metadata, indent=2, ensure_ascii=False), encoding="utf-8")
        temporary.replace(target)

    def _run(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("x", encoding="utf-8-sig", newline="") as csv_file, self.path.with_suffix(".events.jsonl").open("x", encoding="utf-8") as events:
                writer = csv.writer(csv_file)
                writer.writerow(FIELDS)
                self._metadata()
                self.ready.set()
                while not self.stop_event.is_set() or not self.queue.empty():
                    try:
                        kind, data = self.queue.get(timeout=0.05)
                    except queue.Empty:
                        continue
                    if kind == "samples":
                        writer.writerows(csv_row(s) for s in data)
                        self.rows += len(data)
                    else:
                        events.write(json.dumps(data, ensure_ascii=False)+"\n")
                csv_file.flush()
                events.flush()
        except Exception as exc:
            self.error = str(exc)
        finally:
            self.metadata.update(rows=self.rows, ended_utc=datetime.now(timezone.utc).isoformat(),
                                 state="failed" if self.error else "complete", error=self.error)
            try:
                self._metadata()
            except OSError as exc:
                self.error = str(exc)
            self.ready.set()
            self.done.set()

    def _put(self, kind, data):
        if self.stop_event.is_set() or self.error:
            return
        try:
            self.queue.put_nowait((kind, data))
        except queue.Full:
            self.error = tr('磁盘写入跟不上采集，记录已标为失败；请检查存储空间和速度')
            self.stop_event.set()

    def samples(self, data):
        self._put("samples", list(data))

    def event(self, level, message):
        self._put("event", dict(utc=datetime.now(timezone.utc).isoformat(), level=level, message=message))

    def close_async(self):
        self.stop_event.set()

    def close(self, timeout=3):
        self.close_async()
        if not self.done.wait(timeout):
            raise TimeoutError(tr('磁盘记录仍在关闭，请检查存储设备'))

