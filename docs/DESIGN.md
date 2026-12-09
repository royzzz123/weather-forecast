# Design: weather data product for Indian districts and states

## 1. Scope and choices at a glance

| Decision | Choice | Why |
|---|---|---|
| States | **Maharashtra** (Mumbai: coastal megacity), **Goa** (small, coastal, Western Ghats), **Kerala** (long coast + ghats) | Meets the coastal-city and small/hilly requirements. Rajasthan was dropped: ~1,100 cells x 11 pulls exceeds the free API quota. Solar coverage comes through point lookups (Bhadla, Pavagada). |
| Period | 2026-11-24 .. 2026-11-30 (UTC days) | Most recent week with ERA5 available (ERA5T lags ~6 days) |
| Reanalysis | ERA5 hourly 0.25 deg, via Open-Meteo archive API (`models=era5`) | Same values as Copernicus CDS without an account or GRIB tooling; all 8 variables hourly. ERA5-Land was tested and rejected: wind, rain, cloud and GHI come back null. |
| Forecast | ECMWF IFS 0.25 deg, **one specific run per day** via Open-Meteo Single Runs API, 00 UTC, 96 h | Reproduces "what was forecast at the time" exactly. Same ECMWF 0.25 deg lattice as ERA5, so one weight table serves both. Runs from 2026-11-21 to 2026-11-30, so each hour is covered by up to 4 runs. |
| Boundaries | geoBoundaries gbOpen: ADM1 (DataMeet, 2011, CC BY 2.5 IN) and ADM2 (2021, ODbL 1.0) | Open licence, recorded version. The two vintages differ, so districts are matched to states by largest overlap and coverage is checked (district union / state area: Goa 1.006, Kerala 1.003, Maharashtra 1.000). |
| Land mask | Natural Earth 10 m land (public domain) | Gives each cell's land fraction for coastal weighting |
| Storage | Bronze = raw files + JSONL manifest; silver/gold = DuckDB; gold also exported as Parquet | Local, single file, SQL. Maps 1:1 to S3 + Parquet/Iceberg + Athena on AWS. |
| MCP | IEX DAM 15-minute MCP via IEX's JSON API; Grid-India PSP as an auxiliary demand source | Free and complete (96 blocks/day, no gaps found) |

**Access-route gotchas (found during source evaluation):**
- Open-Meteo defaults to `cell_selection=land`, which silently moves coastal points to a neighbouring land cell. We send `nearest`, then check returned coordinates (`snapped_coordinate` DQ check).
- Leaving out `models=` returns `best_match`, which mixes forecasts into "archive" data. The model is always pinned.
- Hour-0 GHI in a forecast run is null by construction. It is excluded from the null check, not imputed.

## 2. Target data model

Grain and keys:

| Table | Grain / key | Notes |
|---|---|---|
| `silver.grid_cell` | `grid_id` (= round(lat/0.25)*10000 + round(lon/0.25)) | `lat, lon, cell_km2, land_frac` |
| `silver.region` | `region_id` (`S:<ISO>` state, `D:<geoBoundaries shapeID>` district) | Keyed on shapeID, not name: 7 district names repeat across India. Also holds `boundary_version`, licence, area, and trust columns. |
| `silver.region_cell_weight` | (`region_id`, `grid_id`, `boundary_version`) | `overlap_km2, w_area, w_land` |
| `silver.reanalysis_hist` | (`grid_id`, `valid_time`, `bronze_path`) | Every value ever received, with `status` preliminary or final |
| `silver.reanalysis_current` (view) | (`grid_id`, `valid_time`) | final > preliminary, then latest fetch |
| `silver.forecast_hourly` | (`model`, `run_time`, `grid_id`, `valid_time`) | `lead_h` |
| `gold.region_actual_hourly` | (`region_id`, `valid_time_utc`) | + `valid_time_ist`, `status`, `coverage`, `confidence`, `n_eff_cells`, `source`, `boundary_version` |
| `gold.region_forecast_hourly` | (`region_id`, `model`, `run_time`, `valid_time_utc`) | + `lead_h`, `available_at` |
| `gold.forecast_as_of(ts)` | macro | Latest run with `available_at <= ts`: a point-in-time view with no look-ahead |
| `gold.forecast_verification` | (`region_id`, `variable`, `lead_day`) | bias / MAE / RMSE vs ERA5 |
| `silver.iex_dam_15min` | (`date`, `block`) IST | MCP Rs/MWh |
| `silver.psp_state_daily` | (`report_date`, `state`) | latest re-issue wins |

**Units:**
- 2 m temperature (`t2m_c`) and dewpoint (`d2m_c`): °C
- Relative humidity (`rh2m_pct`) and cloud cover (`cloud_pct`): %
- Wind at 10 m and 100 m (`ws10_ms`, `ws100_ms`): m/s
- Precipitation (`precip_mm`): mm summed over the preceding hour
- Solar radiation (`ghi_wm2`): W/m² averaged over the preceding hour

Open-Meteo already turns the source accumulations into hourly values: ERA5 J/m² per hour, and IFS precipitation and radiation accumulated since the run start. The time-step convention is "preceding hour" for both ERA5 and the forecast, so the two are directly comparable. Native IFS output beyond 90 h is 3-hourly; Open-Meteo interpolates it to hourly, and anything past that lead should be treated with care.

**Time:** everything is stored in UTC. Gold adds `valid_time_ist` (UTC+5:30, no DST) because IEX and Grid-India report in IST.

## 3. Grid squares to districts and states

The one-page problem statement shared for geospatial review describes this in full. In short:

1. Each 0.25° node owns the square of ±0.125° around it.
2. Cells are intersected with each region in an Albers equal-area projection centred on India, giving `overlap_km2`.
3. **Weights by variable:**
   - Temperature, dewpoint, humidity and wind use `w_land = overlap × land_frac`, so a half-sea coastal cell counts half.
   - Precipitation, cloud and GHI use `w_area`.
   - If a region has under 5% land-weighted mass, it falls back to area weights (`land_fallback`).
4. **States** are computed from the state polygon itself, not by averaging districts.
5. **Small districts:** exact overlap still gives a value when no cell centre falls inside. Mumbai (88 km² in the geoBoundaries polygon, 0.12 of a cell) and Mumbai Suburban (0.58) are flagged `confidence = low`. The 'centre inside polygon' rule would return nothing for Mumbai (see RESULTS §2).
6. **Point lookup:** bilinear interpolation between the 4 surrounding nodes. If a node is missing, the weights are renormalised and the method is labelled accordingly. The land fraction of the nodes is returned as a trust hint.
7. Wind is averaged as speed: the source gives speed, and averaging u/v components would understate it for power use.

Trust columns are carried into gold:
- `n_eff_cells` (Kish effective number of cells)
- `area_in_cells`
- `confidence`: low < 1 cell, medium < 4, high otherwise
- `coverage`: share of weight with non-null data
- `status`

## 4. Bronze, silver, gold

```
bronze/<source>/<logical key>/<sha256[:12]>.<ext>     raw bytes, never modified
bronze/_manifest.jsonl                                url, params, points, fetched_at, sha256, status/notes
silver (DuckDB)                                       parsed, typed, unit-consistent, DQ-checked, versioned
gold   (DuckDB + gold/*.parquet)                      region-hourly products, point-in-time macro, verification
```

**Bronze** is append-only and content-addressed: the same bytes map to the same file, and a new revision is a new file. **Silver** keeps history: reanalysis keeps every delivery, and forecasts are keyed by run. **Gold** is a pure function of silver and is rebuilt every time, which is cheap at this scale. At scale it would be incremental by valid-day partition.

## 5. Data quality

| Check | Action |
|---|---|
| Small negatives in precipitation/GHI (> -0.5) | Clipped to 0, logged as `clipped_small_negative`. This is de-accumulation noise, e.g. -0.03 mm. |
| Out of physical range (per variable) | Value set to NULL, logged in `silver.dq_issue`. Seen in practice: forecast GHI of about -66 W/m² around sunset at long leads, where Open-Meteo interpolates ECMWF's 3-hourly radiation to hourly. |
| Values that are undefined by construction (precipitation at lead 0, GHI at lead 0-1) | Not counted as missing |
| Other nulls | Logged; gold `coverage` shows the share of the region affected |
| Returned coordinate > 20 km from requested node | Logged (`snapped_coordinate`) |
| Duplicate (cell, hour) in one file | Last kept, logged |
| Location count mismatch / truncated JSON | File rejected (`parse_error`), not marked ingested, retried on the next run |
| District to state coverage (2011 vs 2021 vintages) | Ratio reported by `wxp geo` |
| IEX day without 96 blocks | Warning |
| PSP re-issued reports (same date, new file id) | All kept in bronze; latest `ModifiedOn` wins |

## 6. Reruns, failures, late files, overlaps, revisions

- **Rerun:**
  - Acquisition skips bronze keys it already has.
  - Ingest skips bronze files in `silver.ingest_log`.
  - Upserts are keyed.
  - Gold is rebuilt.
  - The demo shows the gold checksum and row counts are identical after a rerun.
- **Failures:**
  - The API client retries with backoff (65 s on a 429).
  - A failed batch is reported and does not abort the run.
  - `python -m wxp.acquire` keeps making passes until nothing is missing.
  - A corrupt file is logged and retried.
  - A pipeline-wide lock (`flock`) stops overlapping scheduled jobs.
- **Late forecast run:** it lands in its own key (`run_time`). `forecast_as_of(ts)` answers "what did we know at ts", so an old run arriving late changes only answers about times when it was the newest available run. The demo shows this with run 2026-11-25 arriving after 2026-11-30.
- **Overlapping forecasts:** all runs are kept. Consumers choose a run with `forecast_as_of`, or a fixed lead window from `region_forecast_hourly`.
- **Reanalysis revision:**
  - Status is preliminary when the data is under 90 days old at fetch time (Open-Meteo does not flag ERA5T).
  - The monthly `era5_finalize` job re-pulls 90–120-day-old data as final.
  - `reanalysis_current` prefers final values, and history is kept.
  - The demo replaces one day with a synthetic final delivery; this is clearly labelled, because real final ERA5 for Nov 2026 does not exist yet.
- **`available_at`:** for backfilled history this is the nominal publication time (run + 7 h), not the fetch time. Otherwise every backfilled run would look like it arrived today. Live runs could use `fetched_at` instead; both are stored.

## 7. Live ingestion and backfill

`wxp backfill <era5|forecast|iex|psp> START END` pulls history in monthly or daily chunks through the same idempotent path. `wxp job <name>` is what cron or EventBridge calls. The cadence follows when each source publishes (`deploy/crontab.txt`):

| Job | UTC | Reason |
|---|---|---|
| forecast_00z | 08, 10, 13 | IFS 00z lands ~07–08 UTC; retries cover late runs |
| iex_dam | 08:45, 10:45 | DAM D+1 clears ~13:00 IST; re-pull 3 days for revisions |
| psp_daily | 06:30, 09:30 | PSP D-1 published ~11:00 IST |
| era5_daily | 03:00 | ERA5T lag ~5–6 days; fills any missing or incomplete day in the last 12 |
| era5_finalize | 04:00 on the 2nd | ERA5 final replaces preliminary |

Every run writes to `ops.job_run` (status ok / partial / error with detail).

## 8. MCP forecasting

- **Target:** IEX DAM MCP for all 96 blocks of delivery day T, forecast at **10:00 IST on T−1** (Arborum's published setting, stricter than the 12:00 IST bid deadline).
- **Information boundary:** one decision time drives everything (`mcp.decision_time`), checked by a test. Each input is the newest thing *published* by then: prices up to T−1; Grid-India data up to T−3; weather as forecast **at least 48 h before each hour** (Open-Meteo Previous Runs, verified against stored single runs: the value for hour v comes from the run at floor₆(v − 48 h)).
- **Two stages (weather → power system → price):**
  1. Stage 1 forecasts the power system for T: all-India daily energy as a **sum of state models** driven by population-weighted state weather (34 WorldPop nodes, 22 states); all-India demand, solar (as a capacity factor) and wind **per 15-minute block**. Out of sample throughout; the stage-1 model fed to stage 2 is chosen on a validation window before the test.
  2. Stage 2 forecasts the price per block from calendar, price lags, forecast weather and the stage-1 forecasts, plus a **classifier for blocks that clear at the ₹10,000/MWh cap** (where a cap is more likely than not, the MAE-optimal forecast is the cap).
- **Models:** gradient-boosted trees (scikit-learn HistGradientBoosting), ridge for some daily stage-1 targets. Trained on **3 years** (Oct 2023 on): 110,592 priced blocks, 1,159 Grid-India days, 1.07 M hourly forecast values.
- **Evaluation:** rolling origin with weekly refits; 95 % intervals by day-block bootstrap; Diebold-Mariano tests, Holm-adjusted.
- **Results** (RESULTS §5b, RESEARCH §1): on **Arborum's 488-day window, 48.6 paise/kWh** (previous day 64.5, Chronos-2 58.8, Arborum 39.0). Over a separate 364-day year: 50.0, accuracy 88.6 %, 77.7 % of blocks within ±50 paise. Biggest levers: longer history (5 months → 3 years: 66.5 → 50.9 on the same days), the cap classifier, and weather-driven 15-minute system forecasts (p = 0.010 over calendar + cap; p < 0.001 vs the same model without weather).
- **v1** (`mcp.py`, 5 months of history) is kept as a fixed baseline (58.3 on the 42-day window).
- **Production:** retrained every Sunday on a temporary AWS instance; the host forecasts tomorrow at 09:30 IST and scores it once IEX publishes (dashboard, "live").
- **Next:** supply-side inputs (coal stocks, outages, bid curves), a quantile model for the uncapped part, calibrated cap probabilities, a trend term for demand growth.

## 9. Terrain height, finer grid and station verification (added after geospatial review)

**Open-Meteo's hidden height adjustment.**
- By default Open-Meteo moves temperature and dewpoint to the height of a 90 m DEM pixel at the exact coordinate requested, at 6.5 °C/km. It does not touch wind.
- We confirmed this at 7 grid points. The shift equals 6.5 °C/km × the height difference to within 0.05 °C, and reaches **1.5 °C in the Kerala hills**.
- New requests ask for true model-cell values (`elevation=nan`).
- Older raw files are reversed exactly using each model's cell height (`silver.cell_elevation`), so nothing had to be re-downloaded.
- Every value in silver now carries `cell_elev_m`, the height of the model cell it represents.

**Our own height correction.**
- Copernicus DEM GLO-90 (67 tiles, public, no login) is averaged to a 1 km height grid.
- Every region × cell overlap gets its mean terrain height (`h_terrain_m`).
- Before averaging, temperature is moved from the cell height to that terrain height at 6.5 °C/km, and dewpoint at 2 °C/km.
- Humidity is recomputed from the corrected pair (Magnus formula), not averaged.
- The uncorrected value is kept as `t2m_c_cell`.
- Effect: Idukki −1.2 °C, Wayanad −1.0 °C, North Goa +0.6 °C (lowland under Ghats cells); flat districts are unchanged.
- Point lookups correct to the DEM height of the requested point.

**9 km ECMWF.**
- A second lattice at 0.1° (`g010`, 469 cells) covers Goa, Kerala and the two Mumbai districts, where small squares matter.
- Its weight table is separate, and grid ids sit in a disjoint range, so a forecast row joins the right weights automatically.
- `ecmwf_ifs` (9 km) runs are stored next to `ecmwf_ifs025` in `silver.forecast_hourly`.
- All of Maharashtra at 9 km would cost ~35k free-tier calls (3.5 days), and inland districts gain little.

**Airport observations.**
- 20 METAR stations in the three states, from Iowa Environmental Mesonet: 25.5k station-hours, 1 Sep – 1 Dec.
- The value nearest each top of the hour is kept, after range and dewpoint ≤ temperature checks.

**Fair model comparison** (`wxp verify`, table `gold.station_verification`):
- Models: ERA5, ECMWF 28 km, ECMWF 9 km and GraphCast 1°.
- Each is moved to the station's height, then scored against observations on a common sample: the same stations, runs 21–27 Nov, 6-hourly times.

**Station-trained correction (MOS)** (`gold.mos_evaluation`, `gold.region_forecast_mos`):
- A gradient-boosted model learns the ECMWF 28 km temperature error from the forecast, time of day, lead time and distance to the coast.
- It is evaluated two ways:
  - leaving whole stations out (does it work at places it never saw?);
  - training on Sep 1 – Nov 20 runs and testing on the study runs (does it work in unseen time?).
- It is applied to district forecasts as a separate, labelled column. Airports are not hill or forest districts, so it never silently replaces the forecast.

## 10. Known limitations

- Weather comes from one model per role: ERA5 for history, IFS for forecasts. Airport observations (19 stations) check and correct forecasts, but airports are flat and open, so they don't represent hill or forest districts.
- 0.25° (~27 km) cannot resolve Mumbai's sea breeze; the 9 km run helps for Goa, Kerala and Mumbai. Height correction uses a standard lapse rate (6.5 °C/km), not a local one.
- The price model is about 20 % behind Arborum's published model on its own window (48.6 vs 39.0 paise/kWh); its 90 % range holds for ~86 % of blocks, not 90 %.
- Boundary vintages are mixed (2011 states, 2021 districts). Rajasthan-style district reorganisations after 2021 are not reflected.
- The free Open-Meteo tier is for non-commercial use and is rate-limited. Production should use a paid key or ECMWF open data / CDS directly; the bronze contract stays the same.
- The ERA5 preliminary-to-final transition is inferred from data age, and the demo correction is synthetic.
