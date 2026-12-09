# Reproducing the results

Every number in the docs and on the dashboard can be recreated on your machine, and checked
automatically. One command runs the pipeline and models, reads the headline numbers back out,
and compares them with the reference run (`docs/expected_results.json`), writing a PASS/FAIL
report to `docs/REPRODUCED.md`.

## 1. Set up (5 minutes)

Python 3.12. The constraints file pins every package to the version the reference run used, so
the models train the same way.

```bash
git clone https://github.com/royzzz123/weather-forecast && cd weather-forecast
python3.12 -m venv .venv && source .venv/bin/activate
pip install -c deploy/aws/trainer-constraints.txt -e ".[dev]"
pytest -q                                   # 11 tests, no network
```

No API keys are needed. (The optional chat agent needs a Z.ai or Anthropic key; nothing below uses it.)

## 2. Get the data

The repository ships the inputs, cut to the region box: weather samples, airport readings, GraphCast runs, three
years of IEX prices, the three-year forecast archive, boundaries, land mask, the 1 km terrain
mosaic and the WorldPop population grid. Only the Grid-India daily reports (319 MB, ~1,000 Excel
files) are too large for git. Two ways to restore them:

- **Download from the source** (needs internet, ~15-20 min, public site, no key):
  ```bash
  wxp fetch-history        # fetches only what is missing; safe to rerun
  ```
- **Or use the bundle** (exact same files as the reference run; offline after download), from the
  [`data-2026-12-09` release](https://github.com/royzzz123/weather-forecast/releases/tag/data-2026-12-09):
  ```bash
  curl -LO https://github.com/royzzz123/weather-forecast/releases/download/data-2026-12-09/wxp_gridindia_psp_2023-2026.tar.gz
  # 267 MB
  # sha256 e8b2efb1870a8100a7a3bbd48a348d72d0e2650b1ca49054908a77e3adaeffc2
  shasum -a 256 wxp_gridindia_psp_2023-2026.tar.gz
  tar -xzf wxp_gridindia_psp_2023-2026.tar.gz -C data/
  ```

Two report days (30 and 31 Dec 2024) return 404 on Grid-India's own server; the models handle
the gap. Weather for the core pipeline never needs the network.

## 3. Run and check

Pick a level; each includes the ones above it.

| Level | What runs | Time on a laptop | Needs the Grid-India reports |
|---|---|---|---|
| `core` | regions and weights, bronze → silver → gold, the rerun/correction/late-run demo, airport verification and station correction | ~5 min | no |
| `prices` | + v1 price model (5 months) and v2 (3 years) on the 42-day window, learning curve, stage-1 skill | ~30-60 min | yes |
| `full` | + the one-year test (52 weekly refits), the no-weather ablation, the day view with 90 % ranges, Arborum's 488-day benchmark window | ~3-4 h | yes |

```bash
wxp reproduce --level core        # or prices / full
cat docs/REPRODUCED.md            # expected vs got, PASS/FAIL per number
```

`wxp reproduce --check-only --level full` only re-reads and compares what is already in the
warehouse.

## 4. What should match

Recorded from the reference run (`docs/expected_results.json`); a second, independent run of the one-year
test gave identical results to six decimals.

| Level | Number | Reference value | Tolerance |
|---|---|---|---|
| core | Gold rows: region actual hourly | 9,240 rows | ±0 |
| core | Goa: next-day temperature within ±2 °C | 95.83 % of hours | ±0.5 |
| core | Kerala: next-day temperature MAE | 1.14 °C | ±0.02 |
| core | Idukki: height correction (mean) | -1.23 °C | ±0.05 |
| core | Kerala: population- minus area-weighted temperature | 1.32 °C | ±0.05 |
| core | Station correction (MOS), unseen period | 0.98 °C | ±0.02 |
| core | GraphCast at airports, all leads | 1.21 °C | ±0.02 |
| prices | v1 (5 months): prices + calendar | 58.27 paise/kWh | ±0.3 |
| prices | v2, 42 days: prices + calendar, 3 years | 50.93 paise/kWh | ±0.3 |
| prices | v2, 42 days: same model, 5 months | 66.51 paise/kWh | ±0.3 |
| prices | v2, 42 days: 15-min system forecast | 49.76 paise/kWh | ±0.5 |
| prices | Stage 1, 42 days: 15-min net demand MAE | 6,164 MW | ±100 |
| full | One year: best model (15-min system + cap classifier) | 50.02 paise/kWh | ±0.3 |
| full | One year: prices + calendar + cap classifier | 51.27 paise/kWh | ±0.3 |
| full | One year: prices + calendar | 53.82 paise/kWh | ±0.3 |
| full | One year: repeat yesterday | 63.60 paise/kWh | ±0.05 |
| full | One year: best model accuracy (100 - daily WAPE) | 88.56 % | ±0.3 |
| full | One year: system forecast vs calendar (both + cap), DM p-value | 0.010 p | ±0.01 |
| full | Arborum's window (488 days): our best model | 48.56 paise/kWh | ±0.3 |
| full | Arborum's window: repeat yesterday (they publish 64.5) | 64.47 paise/kWh | ±0.05 |
| full | One year: 90% range held | 85.88 % of blocks | ±1.0 |

**Same input files → every number matches** (models and the bootstrap are seeded). With
re-downloaded data small differences are possible and the tolerances allow for them: IEX and
Grid-India occasionally re-issue values, and Open-Meteo can recompute its archives. A FAIL
outside tolerance with fresh data is worth a look, not necessarily a bug.

## 5. Where each number comes from

| Number | Code | Explained in |
|---|---|---|
| District weather, height correction, population weighting | `wxp/geo.py`, `wxp/transform.py`, `wxp/population.py` | `docs/DESIGN.md` |
| Rerun / correction / late-run behaviour | `wxp/demo.py` → `docs/DEMO_OUTPUT.json` | `docs/DESIGN.md` |
| Airport verification, station correction, GraphCast | `wxp/verify.py` | `docs/RESEARCH.md` §3-4 |
| v1 price model (5 months) | `wxp/mcp.py` | `docs/RESULTS.md` |
| v2 price model, learning curve, one-year test, 90 % range | `wxp/mcp_daily.py` | `docs/RESEARCH.md` §1 |

Not reproducible by design: the live daily forecasts (`gold.mcp_live_forecast`), which depend
on the day they were made; they can be compared with IEX actuals on the dashboard.

## 6. The information boundary (why the numbers are honest)

Every price forecast for day T uses only what was public at 10:00 IST on T-1: prices up to
T-1, Grid-India data up to T-3, and weather forecasts issued at least 48 hours before each hour
(checked against stored forecast runs, `mcp_daily.check_lagged_semantics`). Models are refit
weekly and each week is predicted by a model that has never seen it. The test
`tests/test_pipeline.py::test_mcp_features_use_only_the_past` checks the boundary.
