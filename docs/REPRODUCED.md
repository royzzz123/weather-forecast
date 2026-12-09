# Reproduction report (full)

Run 2026-12-09 17:16 UTC on macOS-26.5.2-arm64-arm-64bit, Python 3.12.13.
**21 of 21 numbers match the reference** (docs/expected_results.json) within tolerance.

| Level | Number | Got | Expected | Tolerance | |
|---|---|---|---|---|---|
| core | Gold rows: region actual hourly | 9240.00 rows | 9240.00 | ±0 | PASS |
| core | Goa: next-day temperature within ±2 °C | 95.83 % of hours | 95.83 | ±0.5 | PASS |
| core | Kerala: next-day temperature MAE | 1.14 °C | 1.14 | ±0.02 | PASS |
| core | Idukki: height correction (mean) | -1.23 °C | -1.23 | ±0.05 | PASS |
| core | Kerala: population- minus area-weighted temperature | 1.32 °C | 1.32 | ±0.05 | PASS |
| core | Station correction (MOS), unseen period | 0.98 °C | 0.98 | ±0.02 | PASS |
| core | GraphCast at airports, all leads | 1.21 °C | 1.21 | ±0.02 | PASS |
| prices | v1 (5 months): prices + calendar | 58.27 paise/kWh | 58.27 | ±0.3 | PASS |
| prices | v2, 42 days: prices + calendar, 3 years | 50.93 paise/kWh | 50.93 | ±0.3 | PASS |
| prices | v2, 42 days: same model, 5 months | 66.51 paise/kWh | 66.51 | ±0.3 | PASS |
| prices | v2, 42 days: 15-min system forecast | 49.76 paise/kWh | 49.76 | ±0.5 | PASS |
| prices | Stage 1, 42 days: 15-min net demand MAE | 6164.14 MW | 6164.14 | ±100 | PASS |
| full | One year: best model (15-min system + cap classifier) | 50.02 paise/kWh | 50.02 | ±0.3 | PASS |
| full | One year: prices + calendar + cap classifier | 51.27 paise/kWh | 51.27 | ±0.3 | PASS |
| full | One year: prices + calendar | 53.82 paise/kWh | 53.82 | ±0.3 | PASS |
| full | One year: repeat yesterday | 63.60 paise/kWh | 63.60 | ±0.05 | PASS |
| full | One year: best model accuracy (100 - daily WAPE) | 88.56 % | 88.56 | ±0.3 | PASS |
| full | One year: system forecast vs calendar (both + cap), DM p-value | 0.01 p | 0.01 | ±0.01 | PASS |
| full | Arborum's window (488 days): our best model | 48.56 paise/kWh | 48.56 | ±0.3 | PASS |
| full | Arborum's window: repeat yesterday (they publish 64.5) | 64.47 paise/kWh | 64.47 | ±0.05 | PASS |
| full | One year: 90% range held | 85.88 % of blocks | 85.88 | ±1.0 | PASS |

Steps and time taken:

| Step | Seconds |
|---|---|

A FAIL with re-downloaded data usually means a source revised values (IEX, Grid-India re-issues) or Open-Meteo recomputed its archive; with the same input files every number should match.
