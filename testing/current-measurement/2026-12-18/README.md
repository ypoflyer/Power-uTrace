# 2026-12-18 Current Measurement Comparison

This folder contains a photo-based current comparison between the Power-uTrace prototype and an Agilent 34401A.

- [Open the compliance report](report.html)
- `photos/` contains the 18 original test photos, named by the photo sequence ID used in the report.
- The report uses the per-range design accuracy limits below and checks every photographed reading against the limit for the range shown on the device.

| Power-uTrace range | Design accuracy limit |
| --- | --- |
| 400 µA | ±(1.0% of reading + 0.025% of range) |
| 4 mA | ±(0.5% of reading + 0.05% of range) |
| 40 mA | ±(0.5% of reading + 0.05% of range) |
| 400 mA | ±(1.0% of reading + 0.05% of range) |

The report finds that all 18 observed points are within their corresponding design limits. This is a point-by-point prototype check based on manually read photographs; it is not a calibration certificate or a full-range/environmental qualification. Agilent calibration uncertainty and reading synchronization are not included in a guard-band analysis.

Original photo filenames are preserved in the dated source folder outside this public mirror; the numeric filenames here correspond to those source photo sequence IDs.
