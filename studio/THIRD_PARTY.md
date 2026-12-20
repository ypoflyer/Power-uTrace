# 第三方组件

应用使用动态链接的 Qt for Python / PySide6 Essentials、shiboken6 和 pyserial。分发目录保留相应组件提供的授权文件与 Python 包元数据；其条款以各组件原文为准。

本机验证版本：PySide6 Essentials / shiboken6 6.12.1、pyserial 3.5；构建工具为 PyInstaller 6.12.0。PySide6 Essentials 与 shiboken6 包元数据声明 LGPL-3.0-only OR GPL-2.0-only OR GPL-3.0-only；pyserial 包元数据声明 BSD。

`power_utrace_studio/assets/NotoSansSC-studio.ttf`、`NotoSansSC-SemiBold-studio.ttf`、`NotoSansSC-Bold-studio.ttf` 是 Noto Sans SC 的 400、600、700 字重界面字符子集，通过 Google Fonts CSS 子集接口生成。v0.1.8 修改内部家族名为 Power uTrace UI、Power uTrace UI SemiBold、Power uTrace UI Bold，避免与系统同名字体冲突；保留原版权与授权信息，字体继续适用 SIL Open Font License，同目录保留原文 `OFL-Noto.txt`。没有将 Windows 系统商业字体打包进应用。fonttools 只用于构建阶段处理字体，不是运行时依赖。

`power_utrace_studio/wire.py` 来源于本项目已有 USB 通信协议参考实现，保留原始分帧校验实现。演示模型与当前应用代码是本次工程实现。

随语言资源分发的 Noto Sans SC、TC、JP 和 KR 字形子集保留原版权信息，适用随包提供的 SIL Open Font License。
