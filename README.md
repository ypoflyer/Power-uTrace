# Power-uTrace

[Download Power-uTrace Studio v0.1.40](https://github.com/ypoflyer/Power-uTrace/releases/tag/studio-v0.1.40) · [Firmware v0.4.20 downloads](https://github.com/ypoflyer/Power-uTrace/releases/tag/v2026.12.15)

## License / 许可

Copyright © 2026 Hongliang Lei and the Power-uTrace contributors.

All original Power-uTrace materials in this repository are available under the [Creative Commons Attribution-NonCommercial-ShareAlike 4.0 International license (CC BY-NC-SA 4.0)](LICENSE). This covers the hardware schematics and PCB files, manufacturing exports, mechanical designs, firmware and bootloader source, Studio source, manuals, photos, and renders. See the [third-party notices](THIRD-PARTY-NOTICES.md) for material governed by upstream terms.

You may copy, share, and adapt the licensed materials for noncommercial purposes. When sharing, credit the Power-uTrace project and the applicable authors, link to the license, and indicate whether you made changes. Share adaptations under CC BY-NC-SA 4.0 or a compatible license. For commercial use, [contact the project owner](https://github.com/ypoflyer) to request separate permission.

本仓库的 Power-uTrace 原创资料统一采用 [知识共享 署名—非商业性使用—相同方式共享 4.0 国际许可协议（CC BY-NC-SA 4.0）](LICENSE)。适用范围包括原理图、PCB、生产文件、结构设计、固件和引导程序源码、Studio 源码、用户手册、照片和渲染图。第三方内容适用其各自的条款，详见 [第三方许可说明](THIRD-PARTY-NOTICES.md)。

你可以出于非商业目的复制、分享和修改这些资料。分享时请注明 Power-uTrace 项目及相关作者、提供许可链接，并说明是否有修改。公开分享改编作品时，请使用相同或兼容的许可。商业用途请[联系项目所有者](https://github.com/ypoflyer)申请单独授权。

## Product concept

![Power-uTrace product concept render showing the enclosure, display, and binding posts](images/product-concept.jpg)

## Prototype photos

| Assembled prototype | PCB inside the enclosure |
| --- | --- |
| ![Power-uTrace prototype powered on with test leads attached](images/prototype-front.jpg) | ![Populated Power-uTrace PCB mounted inside the open enclosure](images/prototype-pcb.jpg) |

## Repository contents

| Directory | Contents |
| --- | --- |
| [hardware](hardware/) | JLCEDA Pro project. Open [Power-uTrace.eprj3](hardware/Power-uTrace/Power-uTrace.eprj3) with the project folder intact. |
| [hardware/manufacturing](hardware/manufacturing/) | Schematic and PCB drawings, Gerber and drill data, BOM, and pick-and-place coordinates in millimeters. |
| [hardware/references](hardware/references/) | LCD module reference datasheet for the [YDP200B006-V1](hardware/references/YDP200B006-V1.pdf). |
| [mechanical](mechanical/) | Nine STL files in millimeters. Front cover, rear cover, A101 button cap, and acrylic cover are enclosure parts. The PCB assembly, LCD module, banana binding post, nut, and screw are assembly references. |
| [manuals](manuals/) | [Five-language Power-uTrace Studio v0.1.32 user manual](manuals/Power-uTrace-Studio-v0.1.32-User-Manual-Five-Languages.pdf). |
| [firmware](firmware/) | STM32F103 application v0.4.20 and USB bootloader source. |
| [studio](studio/) | Power-uTrace Studio v0.1.40 source for Windows, macOS, and Linux. |
| [testing](testing/) | Dated hardware test reports and measurement evidence. |

## Firmware

Open the applicable project in Keil MDK with Arm Compiler 6 and STM32F1xx_DFP 2.4.1.

- [Standalone application](firmware/Power_uTrace.uvprojx)
- [Application for boards with the USB bootloader](firmware/Power_uTrace_AppRelocated.uvprojx)
- [USB bootloader](firmware/Bootloader/Power_uTrace_Bootloader.uvprojx)

The USB update images use the relocated application project. Its default build uses the Chinese display. Add `FW_UI_ENGLISH=1` to the C compiler defines to build the English display.

## Studio

See the [Studio guide](studio/README.md) for current zeroing and firmware compatibility. With Python 3.10 or newer, run the following from the repository directory in a Python environment.

```sh
cd studio
python -m pip install -r requirements.txt
python -m power_utrace_studio
```
