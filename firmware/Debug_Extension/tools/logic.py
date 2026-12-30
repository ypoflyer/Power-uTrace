"""Control the Power-uTrace V0.3 logic analyzer over USB CDC."""

from dataclasses import dataclass
from pathlib import Path
import argparse
import sys
import time

USB_ID = (0xCAFE, 0x4002)
MAX_SAMPLES = 128 * 1024
RANGES = {"1.8": 1800, "3.3": 3300, "5": 5000}


class ProtocolError(RuntimeError):
    pass


@dataclass
class Status:
    range_mv: int
    logic_ready: int
    state: str
    rate: int
    count: int
    vtref_mv: int
    swd_vio_mv: int
    swd_ready: int
    swd_connected: int


class LogicAnalyzer:
    def __init__(self, port):
        self.port = port

    def request(self, command, response, fields=0):
        self.port.write((command + "\n").encode("ascii"))
        header = self.port.read_until(b"\n", size=128)
        if not header.endswith(b"\n"):
            raise ProtocolError("timed out waiting for a complete device reply")
        parts = header.decode("ascii", errors="replace").split()
        if parts[:1] == ["ERR"]:
            raise ProtocolError(f"{command}: {' '.join(parts[1:])}")
        if parts[:2] != ["OK", response] or len(parts) != 2 + fields:
            raise ProtocolError(f"unexpected reply to {command}: {header!r}")
        return parts[2:]

    def status(self):
        version, voltage, ready, state, *values = self.request("STATUS", "STATUS", 10)
        if version != "1":
            raise ProtocolError(f"unsupported protocol version {version}")
        if state not in ("IDLE", "ARMED", "COMPLETE", "TIMEOUT"):
            raise ProtocolError(f"unrecognized capture state {state}")
        return Status(int(voltage), int(ready), state, *map(int, values))

    def select_range(self, volts):
        voltage = RANGES[volts]
        self.request(f"RANGE {voltage}", "RANGE")
        deadline = time.monotonic() + 1
        while time.monotonic() < deadline:
            status = self.status()
            if status.logic_ready and status.range_mv == voltage:
                return
            time.sleep(0.02)
        raise ProtocolError("logic input range did not settle")

    def capture(self, hz, count, edge=None, channel=None):
        command = f"CAPTURE {hz} {count}"
        if edge:
            command += f" {edge.upper()} {channel}"
        rate, accepted = map(int, self.request(command, "CAPTURE", 2))
        if accepted != count or not 0 < rate <= hz:
            raise ProtocolError("device returned invalid capture parameters")
        deadline = time.monotonic() + 12 + count / rate
        while time.monotonic() < deadline:
            status = self.status()
            if status.state == "COMPLETE":
                break
            if status.state != "ARMED":
                raise ProtocolError(f"capture ended in state {status.state}")
            time.sleep(0.02)
        else:
            raise ProtocolError("timed out waiting for capture")
        length, = map(int, self.request(f"READ 0 {count}", "DATA", 1))
        if length != count:
            raise ProtocolError(f"expected {count} sample bytes, got length {length}")
        data = self.port.read(length)
        if len(data) != length:
            raise ProtocolError(f"sample payload truncated at {len(data)} of {length} bytes")
        return rate, data


def save_vcd(path, rate, samples):
    with path.open("w", encoding="ascii", newline="\n") as file:
        file.write("$timescale 1ns $end\n$scope module Power_uTrace $end\n")
        for channel in range(8):
            file.write(f"$var wire 1 {chr(33 + channel)} D{channel} $end\n")
        file.write("$upscope $end\n$enddefinitions $end\n")
        previous = None
        for index, value in enumerate(samples):
            changed = 0xFF if previous is None else value ^ previous
            if changed:
                file.write(f"#{round(index * 1_000_000_000 / rate)}\n")
                for channel in range(8):
                    if changed & (1 << channel):
                        file.write(f"{(value >> channel) & 1}{chr(33 + channel)}\n")
            previous = value
        file.write(f"#{round(len(samples) * 1_000_000_000 / rate)}\n")


def find_port(ports):
    matches = [port.device for port in ports if (port.vid, port.pid) == USB_ID]
    if len(matches) == 1:
        return matches[0]
    raise ProtocolError(f"found {len(matches)} matching CDC ports, specify --port")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", help="for example COM12 or /dev/ttyACM0")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status")
    select = commands.add_parser("range", help="manually select the DUT I/O voltage")
    select.add_argument("volts", choices=RANGES)
    capture = commands.add_parser("capture")
    capture.add_argument("--volts", choices=RANGES, help="set input range before capturing")
    capture.add_argument("--rate", type=int, default=4_000_000)
    capture.add_argument("--samples", type=int, default=32768)
    capture.add_argument("--edge", choices=("rise", "fall"))
    capture.add_argument("--channel", type=int, choices=range(8), help="0-7 for the D0-D7 connector inputs")
    capture.add_argument("--vcd", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "capture":
        if not 2_000 <= args.rate <= 12_000_000:
            parser.error("--rate must be 2000 to 12000000")
        if not 4 <= args.samples <= MAX_SAMPLES or args.samples % 4:
            parser.error("--samples must be a multiple of 4 between 4 and 131072")
        if (args.edge is None) != (args.channel is None):
            parser.error("--edge and --channel must be specified together")
    try:
        import serial
        from serial.tools import list_ports
    except ImportError:
        parser.exit(1, "Install pyserial with python -m pip install pyserial\n")
    try:
        port = args.port or find_port(list_ports.comports())
        with serial.Serial(port, baudrate=115200, timeout=4, write_timeout=2) as connection:
            connection.reset_input_buffer()
            logic = LogicAnalyzer(connection)
            if args.command == "range":
                logic.select_range(args.volts)
                print(f"Logic input range set to {args.volts} V")
            elif args.command == "capture":
                if args.volts:
                    logic.select_range(args.volts)
                rate, data = logic.capture(args.rate, args.samples, args.edge, args.channel)
                save_vcd(args.vcd, rate, data)
                print(f"{len(data)} samples at {rate} samples/s -> {args.vcd}")
            else:
                status = logic.status()
                print(f"Logic {status.range_mv} mV, ready={status.logic_ready}, "
                      f"{status.state}, {status.count} samples at {status.rate} samples/s")
                print(f"SWD VTref={status.vtref_mv} mV, VIO={status.swd_vio_mv} mV, "
                      f"ready={status.swd_ready}, connected={status.swd_connected}")
    except (OSError, ProtocolError, ValueError) as error:
        print(error, file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
