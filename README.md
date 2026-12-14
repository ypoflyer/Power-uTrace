# Power-uTrace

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
| [mechanical](mechanical/) | Nine STL files in millimeters. Front cover, rear cover, button, and acrylic cover are enclosure parts. The PCB, display, banana jack, nut, and screw are assembly references. |
| [manuals](manuals/) | Five-language user manuals for firmware v0.4.17 and Studio v0.1.32. |
| [firmware](firmware/) | STM32F103 application v0.4.19 and USB bootloader source. |
| [studio](studio/) | Power-uTrace Studio v0.1.32 source for Windows, macOS, and Linux. |

## Firmware

Open the applicable project in Keil MDK with Arm Compiler 6 and STM32F1xx_DFP 2.4.1.

- [Standalone application](firmware/Power_uTrace.uvprojx)
- [Application for boards with the USB bootloader](firmware/Power_uTrace_AppRelocated.uvprojx)
- [USB bootloader](firmware/Bootloader/Power_uTrace_Bootloader.uvprojx)

## Studio

With Python 3.10 or newer, run the following from the repository directory in a Python environment.

```sh
cd studio
python -m pip install -r requirements.txt
python -m power_utrace_studio
```
