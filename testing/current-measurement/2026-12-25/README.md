# 2026-12-25 Current Measurement Comparison

This folder contains a photo-based current comparison between the Power-uTrace prototype and an Agilent 34401A.

- [Compliance report (HTML)](report.html) — download and open locally to use the interactive table and photo viewer.
- [`photos/`](photos/) contains the 29 original test photos, numbered 321–349 to match the report.
- The report checks each photographed pair of readings against the design limit for the range shown on the Power-uTrace display.

| Power-uTrace range | Design accuracy limit |
| --- | --- |
| 400 µA | ±(1.0% of reading + 0.025% of range) |
| 4 mA | ±(0.5% of reading + 0.05% of range) |
| 40 mA | ±(0.5% of reading + 0.05% of range) |
| 400 mA | ±(1.0% of reading + 0.05% of range) |

All 29 observed points were within the corresponding design limits. Photo 349 had the highest limit utilization, 90.91%: the Agilent displayed 0.0010 mA (1.0 µA) and the Power-uTrace displayed 0.9 µA.

This is a point-by-point prototype check based on manually read photographs, not a calibration certificate or a full-range or environmental qualification. The assessment does not account for reference meter uncertainty, reading synchronization, repeatability, or guard bands.
