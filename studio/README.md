# Power-uTrace Studio v0.1.39

## 电流清零 / Current zeroing

清零用于修正当前电流量程的零点漂移。设备需运行 **固件 v0.4.22 或更新版本**；固件 v0.4.20 仍可使用常规测量，但不支持这个清零功能。

1. 移除设备输出端的负载，保持空载（实际电流为 0 µA）。
2. 开启 **1.00 V** 输出，在「实时测量」页点击「电流清零」。
3. 等待约 2 秒。软件先备份原校准表，保存时会短暂关闭输出；正常完成后恢复原量程模式和 1.00 V 输出。

只更新当前量程的 FAST 和 ADS 电流零点，保留增益、自耗补偿和其他量程的校准。恢复失败时保持输出关闭；如果用户在清零过程中主动关闭输出，软件也不会重新打开。

Current zeroing corrects offset drift on the active current range. It requires **device firmware v0.4.22 or later**. Disconnect the load, enable the **1.00 V** output, and click **Zero current** on the measurement page. The app backs up the calibration and samples for about two seconds. The output turns off briefly while saving and returns to 1.00 V on successful completion. Only the FAST and ADS offsets for the active range are changed. If restoring the output fails or you turn it off during zeroing, it stays off.

## Run from source

With Python 3.10 or newer, from this directory:

```sh
python -m pip install -r requirements.txt
python -m power_utrace_studio
```

To run the simulation without connecting hardware, add `--demo`.

## Build and test

```sh
python -m pip install -r requirements-build.txt
python -m unittest discover -s tests -v
python build_desktop.py
```

See [calibration](CALIBRATION.md), [display precision](DISPLAY_PRECISION.md), and [third-party notices](THIRD_PARTY.md).
