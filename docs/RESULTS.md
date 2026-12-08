# Example analytical results

Study period 2026-11-24 to 2026-11-30 (UTC), states: Maharashtra, Goa, Kerala. Regenerate with `wxp report`.

## 1. State weather summary (daily means, reanalysis)

| state       | day_ist             |   t2m_c |   tmax_c |   rh_pct |   ws100_ms |   precip_mm |   ghi_kwh_m2 | status      |
|:------------|:--------------------|--------:|---------:|---------:|-----------:|------------:|-------------:|:------------|
| Goa         | 2026-11-24 00:00:00 |   29.01 |    34.15 |    62.89 |       3.65 |        0.00 |         5.35 | preliminary |
| Goa         | 2026-11-25 00:00:00 |   28.42 |    32.71 |    73.69 |       2.78 |        1.15 |         4.78 | preliminary |
| Goa         | 2026-11-26 00:00:00 |   28.62 |    33.77 |    75.18 |       2.40 |        0.07 |         4.84 | preliminary |
| Goa         | 2026-11-27 00:00:00 |   28.16 |    32.64 |    80.53 |       1.79 |        0.27 |         4.80 | preliminary |
| Goa         | 2026-11-28 00:00:00 |   28.66 |    34.39 |    74.41 |       3.00 |        0.00 |         5.01 | preliminary |
| Goa         | 2026-11-29 00:00:00 |   27.95 |    32.96 |    73.31 |       2.29 |        0.00 |         4.62 | preliminary |
| Goa         | 2026-11-30 00:00:00 |   26.87 |    32.55 |    61.45 |       3.49 |        0.00 |         4.91 | preliminary |
| Goa         | 2026-12-01 00:00:00 |   21.59 |    22.89 |    63.28 |       4.75 |        0.00 |         0.00 | preliminary |
| Kerala      | 2026-11-24 00:00:00 |   27.72 |    31.44 |    72.70 |       2.01 |        1.20 |         4.93 | preliminary |
| Kerala      | 2026-11-25 00:00:00 |   26.17 |    29.79 |    83.60 |       1.89 |       14.22 |         3.68 | preliminary |
| Kerala      | 2026-11-26 00:00:00 |   25.56 |    28.93 |    86.73 |       1.82 |       13.28 |         3.19 | preliminary |
| Kerala      | 2026-11-27 00:00:00 |   26.24 |    30.55 |    83.48 |       1.97 |        7.05 |         4.62 | preliminary |
| Kerala      | 2026-11-28 00:00:00 |   26.41 |    29.92 |    81.80 |       2.11 |        1.38 |         4.93 | preliminary |
| Kerala      | 2026-11-29 00:00:00 |   26.25 |    30.03 |    80.44 |       2.37 |        1.38 |         4.83 | preliminary |
| Kerala      | 2026-11-30 00:00:00 |   25.94 |    31.13 |    72.80 |       2.53 |        0.08 |         5.82 | preliminary |
| Kerala      | 2026-12-01 00:00:00 |   21.91 |    22.73 |    77.63 |       3.24 |        0.00 |         0.00 | preliminary |
| Maharashtra | 2026-11-24 00:00:00 |   25.96 |    31.21 |    54.97 |       3.69 |        0.00 |         4.86 | preliminary |
| Maharashtra | 2026-11-25 00:00:00 |   25.03 |    31.34 |    57.86 |       3.66 |        0.05 |         4.79 | preliminary |
| Maharashtra | 2026-11-26 00:00:00 |   25.25 |    31.69 |    59.38 |       2.90 |        0.07 |         4.65 | preliminary |
| Maharashtra | 2026-11-27 00:00:00 |   25.17 |    31.53 |    59.49 |       3.33 |        0.05 |         4.57 | preliminary |
| Maharashtra | 2026-11-28 00:00:00 |   24.64 |    30.54 |    59.00 |       4.04 |        0.08 |         4.46 | preliminary |
| Maharashtra | 2026-11-29 00:00:00 |   23.92 |    29.88 |    55.98 |       3.93 |        0.00 |         4.57 | preliminary |
| Maharashtra | 2026-11-30 00:00:00 |   22.61 |    29.23 |    56.38 |       3.59 |        0.00 |         4.84 | preliminary |
| Maharashtra | 2026-12-01 00:00:00 |   17.63 |    18.82 |    68.52 |       4.43 |        0.00 |         0.00 | preliminary |

## 2. How much do the aggregation rules matter?

Mean 2 m temperature over the period for coastal and small regions under three rules: cell centre inside polygon (naive), exact area overlap, and area x land fraction (used). The gap shows how much sea cells pull coastal values.

| region             | region_type   |   area_in_cells | confidence   |   t2m_centre_rule |   t2m_area_rule |   t2m_land_rule |
|:-------------------|:--------------|----------------:|:-------------|------------------:|----------------:|----------------:|
| Goa                | state         |            4.88 | high         |             27.23 |           27.64 |           27.50 |
| Kerala             | state         |           51.28 | high         |             26.34 |           26.35 |           26.21 |
| Maharashtra        | state         |          424.03 | high         |             24.45 |           24.44 |           24.41 |
| Mumbai             | district      |            0.12 | low          |            nan    |           27.40 |           27.42 |
| Mumbai Suburban    | district      |            0.58 | low          |            nan    |           27.10 |           27.08 |
| North Goa          | district      |            2.31 | medium       |             27.16 |           27.87 |           27.74 |
| South Goa          | district      |            2.60 | medium       |             27.27 |           27.43 |           27.28 |
| Thiruvananthapuram | district      |            2.92 | medium       |             27.37 |           27.00 |           26.88 |
| Sindhudurg         | district      |            6.95 | high         |             28.31 |           28.22 |           28.16 |
| Ratnagiri          | district      |           11.36 | high         |             27.49 |           27.47 |           27.40 |
| Nagpur             | district      |           13.82 | high         |             21.64 |           21.56 |           21.56 |
| Pune               | district      |           21.42 | high         |             24.48 |           24.60 |           24.60 |

`t2m_centre_rule` is empty where no cell centre falls inside the region (Mumbai): the naive rule returns nothing, the overlap rule still works.

## 3. Forecast skill by lead time (ECMWF IFS 0.25 vs ERA5, states)

| state       | variable   |   lead_day |   n |   bias |   mae |   rmse |
|:------------|:-----------|-----------:|----:|-------:|------:|-------:|
| Goa         | ghi_wm2    |          1 | 329 |  -6.98 | 12.84 |  23.85 |
| Goa         | ghi_wm2    |          2 | 336 |  -6.72 | 13.58 |  26.57 |
| Goa         | ghi_wm2    |          3 | 336 |  -6.10 | 14.26 |  26.94 |
| Goa         | ghi_wm2    |          4 | 322 | -11.00 | 18.12 |  34.26 |
| Kerala      | ghi_wm2    |          1 | 329 |   6.25 | 13.58 |  29.35 |
| Kerala      | ghi_wm2    |          2 | 336 |  -1.76 | 12.47 |  24.22 |
| Kerala      | ghi_wm2    |          3 | 336 |   1.56 | 15.43 |  32.33 |
| Kerala      | ghi_wm2    |          4 | 322 |  -3.41 | 18.06 |  37.15 |
| Maharashtra | ghi_wm2    |          1 | 161 |  -0.76 |  6.84 |  12.40 |
| Maharashtra | ghi_wm2    |          2 | 168 |   1.17 |  6.45 |  11.47 |
| Maharashtra | ghi_wm2    |          3 | 168 |   2.18 |  6.42 |  11.54 |
| Maharashtra | ghi_wm2    |          4 | 161 |   3.15 |  7.22 |  12.13 |
| Goa         | t2m_c      |          1 | 336 |  -0.40 |  0.86 |   1.04 |
| Goa         | t2m_c      |          2 | 336 |  -0.71 |  1.03 |   1.27 |
| Goa         | t2m_c      |          3 | 336 |  -0.76 |  1.12 |   1.33 |
| Goa         | t2m_c      |          4 | 322 |  -0.85 |  1.30 |   1.49 |
| Kerala      | t2m_c      |          1 | 336 |  -0.87 |  1.16 |   1.36 |
| Kerala      | t2m_c      |          2 | 336 |  -1.29 |  1.40 |   1.61 |
| Kerala      | t2m_c      |          3 | 336 |  -1.42 |  1.51 |   1.71 |
| Kerala      | t2m_c      |          4 | 322 |  -1.53 |  1.62 |   1.87 |
| Maharashtra | t2m_c      |          1 | 168 |  -0.48 |  0.83 |   1.10 |
| Maharashtra | t2m_c      |          2 | 168 |  -0.47 |  0.85 |   1.11 |
| Maharashtra | t2m_c      |          3 | 168 |  -0.46 |  0.93 |   1.17 |
| Maharashtra | t2m_c      |          4 | 161 |  -0.40 |  0.95 |   1.20 |
| Goa         | ws100_ms   |          1 | 336 |   0.37 |  0.77 |   1.01 |
| Goa         | ws100_ms   |          2 | 336 |   0.02 |  0.62 |   0.80 |
| Goa         | ws100_ms   |          3 | 336 |  -0.05 |  0.71 |   0.90 |
| Goa         | ws100_ms   |          4 | 322 |  -0.00 |  0.87 |   1.06 |
| Kerala      | ws100_ms   |          1 | 336 |   0.64 |  0.66 |   0.75 |
| Kerala      | ws100_ms   |          2 | 336 |   0.50 |  0.57 |   0.71 |
| Kerala      | ws100_ms   |          3 | 336 |   0.39 |  0.45 |   0.57 |
| Kerala      | ws100_ms   |          4 | 322 |   0.33 |  0.51 |   0.65 |
| Maharashtra | ws100_ms   |          1 | 168 |   0.20 |  0.24 |   0.31 |
| Maharashtra | ws100_ms   |          2 | 168 |   0.11 |  0.22 |   0.28 |
| Maharashtra | ws100_ms   |          3 | 168 |   0.08 |  0.21 |   0.27 |
| Maharashtra | ws100_ms   |          4 | 161 |   0.05 |  0.22 |   0.29 |

Error grows with lead day; ERA5 is itself a model, so this is forecast-vs-reanalysis agreement, not error against station observations.

## 4. Weather and demand: state energy met (Grid-India PSP)

| state       | day                 |   energy_met_mu |   max_demand_met_mw |   energy_shortage_mu |   t2m |   tmax |
|:------------|:--------------------|----------------:|--------------------:|---------------------:|------:|-------:|
| Goa         | 2026-11-24 00:00:00 |           14.60 |              759.00 |                 0.00 | 29.01 |  34.15 |
| Goa         | 2026-11-25 00:00:00 |           15.50 |              788.00 |                 0.00 | 28.42 |  32.71 |
| Goa         | 2026-11-26 00:00:00 |           16.30 |              809.00 |                 0.00 | 28.62 |  33.77 |
| Goa         | 2026-11-27 00:00:00 |           16.50 |              811.00 |                 0.00 | 28.16 |  32.64 |
| Goa         | 2026-11-28 00:00:00 |           16.70 |              829.00 |                 0.00 | 28.66 |  34.39 |
| Goa         | 2026-11-29 00:00:00 |           15.20 |              722.00 |                 0.00 | 27.95 |  32.96 |
| Goa         | 2026-11-30 00:00:00 |           15.10 |              760.00 |                 0.00 | 26.87 |  32.55 |
| Goa         | 2026-12-01 00:00:00 |           14.30 |              713.00 |                 0.00 | 21.59 |  22.89 |
| Kerala      | 2026-11-24 00:00:00 |           94.93 |             5198.00 |                 0.00 | 27.72 |  31.44 |
| Kerala      | 2026-11-25 00:00:00 |           96.44 |             4852.00 |                 0.00 | 26.17 |  29.79 |
| Kerala      | 2026-11-26 00:00:00 |           93.50 |             5027.00 |                 0.00 | 25.56 |  28.93 |
| Kerala      | 2026-11-27 00:00:00 |           92.41 |             4961.00 |                 0.00 | 26.24 |  30.55 |
| Kerala      | 2026-11-28 00:00:00 |           92.53 |             4965.00 |                 0.00 | 26.41 |  29.92 |
| Kerala      | 2026-11-29 00:00:00 |           85.35 |             4612.00 |                 0.00 | 26.25 |  30.03 |
| Kerala      | 2026-11-30 00:00:00 |           89.84 |             5023.00 |                 0.00 | 25.94 |  31.13 |
| Kerala      | 2026-12-01 00:00:00 |           89.63 |             5041.00 |                 0.00 | 21.91 |  22.73 |
| Maharashtra | 2026-11-24 00:00:00 |          585.40 |            28606.00 |                 0.00 | 25.96 |  31.21 |
| Maharashtra | 2026-11-25 00:00:00 |          602.10 |            28989.00 |                 0.00 | 25.03 |  31.34 |
| Maharashtra | 2026-11-26 00:00:00 |          576.60 |            29480.00 |                 0.00 | 25.25 |  31.69 |
| Maharashtra | 2026-11-27 00:00:00 |          579.60 |            29360.00 |                 0.00 | 25.17 |  31.53 |
| Maharashtra | 2026-11-28 00:00:00 |          577.20 |            29134.00 |                 0.00 | 24.64 |  30.54 |
| Maharashtra | 2026-11-29 00:00:00 |          565.70 |            28985.00 |                 0.00 | 23.92 |  29.88 |
| Maharashtra | 2026-11-30 00:00:00 |          571.30 |            29135.00 |                 0.00 | 22.61 |  29.23 |
| Maharashtra | 2026-12-01 00:00:00 |          574.50 |            28239.00 |                 0.00 | 17.63 |  18.82 |

Shortage is zero for all three states in this week, so the 'shortfall' signal is flat; seven days are too few to fit a temperature-demand slope (needs a season).

## 5. IEX DAM MCP forecast: a two-stage causal backtest

Forecast made at 10:00 IST on T-1 for all 96 blocks of T (Arborum's published setting). Inputs are only what was published by then: prices up to T-1, the newest weather run (00 or 18 UTC, available at run + 8 h), Grid-India all-India demand/solar/wind up to T-3. Last 42 delivery days, weekly refit, every model scored on the same blocks. Stage-1 and model settings were chosen on the 42 days before the test window.

| model             |   mae_paise_kwh |   daily_wape_pct |   hit40_pct |   hit50_pct |   hit60_pct |   n_days |
|:------------------|----------------:|-----------------:|------------:|------------:|------------:|---------:|
| gbm_causal_oracle |            55.5 |             14.2 |        60.9 |        69.1 |        75.3 |       42 |
| gbm_calendar      |            59.3 |             15.6 |        62.5 |        68.9 |        72.8 |       42 |
| gbm_weather       |            60.8 |             15.9 |        60.1 |        67.1 |        71.4 |       42 |
| gbm_causal        |            63.6 |             16.7 |        55.8 |        62.2 |        68.0 |       42 |
| naive_d1          |            65.7 |             17.8 |        62.7 |        68.7 |        72.5 |       42 |
| naive_d7          |           124.5 |             32.9 |        39.0 |        45.4 |        50.3 |       42 |

Stage 1 (weather -> system), out of sample, against repeating the latest published day (T-3):

| target        |   mae_mw |   wape_pct |   persistence_mae_mw |    n |
|:--------------|---------:|-----------:|---------------------:|-----:|
| demand_mw     |     8437 |          4 |                 7434 | 4032 |
| solar_mw      |     2027 |          8 |                 2027 | 4032 |
| wind_mw       |     2029 |         31 |                 3053 | 4032 |
| net_demand_mw |     9108 |          6 |                 8227 | 4032 |

**Findings.**
- The causal route is real: with the *actual* net demand of T (`gbm_causal_oracle`) the price error falls from 59.3 to 55.5 paise/kWh (about 6%).
- Our stage 1 is the bottleneck: predicted all-India net demand does not beat repeating the latest published day, so the deployable causal model (`gbm_causal`) does not beat prices + calendar. Raw weather fed straight to the price model does not help either.
- Reference, different test period: Arborum's published benchmark (1 Jul 2025 - 31 Oct 2026) reports 64.5 paise/kWh for the previous day and 39.0 for its model. Our previous-day baseline is 65.7 here, so the data and setup line up; our best deployable model (59.3) sits near their Chronos-2 baseline (58.8).
- Next steps that target the bottleneck: state-level demand models driven by population-weighted state weather from this product (the state demand is already in silver.psp_state_daily), the 18 UTC runs (available at the cut-off, download pending on API quota), supply-side inputs (coal stocks, outages), and a longer history so winter and summer are both in training.

## 6. Terrain-height correction

Open-Meteo by default moves temperature and dewpoint to the height of a 90 m DEM pixel at the requested point. We reverse that (exactly: 6.5 K/km, verified at 7 points) and instead move each value to the mean Copernicus DEM height of the region x cell overlap. `t2m_c_cell` is the uncorrected value.

| region_name   |   terrain_m |   t2m_cell_c |   t2m_corrected_c |   change_c |
|:--------------|------------:|-------------:|------------------:|-----------:|
| Idukki        |      976.00 |        23.46 |             22.23 |      -1.23 |
| Wayanad       |      844.00 |        23.65 |             22.65 |      -1.00 |
| Pune          |      657.00 |        24.60 |             24.35 |      -0.25 |
| Kerala        |      338.00 |        26.21 |             26.16 |      -0.06 |
| Mumbai        |        8.00 |        27.35 |             27.31 |      -0.04 |
| Maharashtra   |      438.00 |        24.41 |             24.41 |      -0.00 |
| Nagpur        |      336.00 |        21.56 |             21.58 |       0.02 |
| South Goa     |      145.00 |        27.28 |             27.77 |       0.49 |
| Goa           |      121.00 |        27.50 |             28.02 |       0.52 |
| North Goa     |       96.00 |        27.74 |             28.30 |       0.55 |

## 7. Verification against airport observations

19 METAR stations, runs 21-27 Nov, 6-hourly valid times, the same station-time pairs for every model. Every model is first moved to the station's height. ERA5 is the reanalysis at the same times (lead 0).

| model           |   lead_day |   n |   bias |   mae |
|:----------------|-----------:|----:|-------:|------:|
| era5            |          0 | 455 |  -0.29 |  1.22 |
| graphcast_small |          1 | 325 |  -0.09 |  1.21 |
| ecmwf_ifs       |          1 | 325 |  -0.52 |  1.35 |
| ecmwf_ifs025    |          1 | 325 |  -0.78 |  1.49 |
| graphcast_small |          2 | 324 |  -0.34 |  1.22 |
| ecmwf_ifs       |          2 | 324 |  -0.71 |  1.45 |
| ecmwf_ifs025    |          2 | 324 |  -1.02 |  1.64 |
| graphcast_small |          3 | 323 |  -0.38 |  1.19 |
| ecmwf_ifs       |          3 | 323 |  -0.75 |  1.47 |
| ecmwf_ifs025    |          3 | 323 |  -1.09 |  1.68 |
| graphcast_small |          4 | 265 |  -0.48 |  1.23 |
| ecmwf_ifs       |          4 | 265 |  -0.58 |  1.41 |
| ecmwf_ifs025    |          4 | 265 |  -1.08 |  1.76 |

Height correction matters most where the model terrain is far from the target: GraphCast's 1-degree cells (MAE 1.37 -> 1.21 C on day 1). ECMWF's cells are already within ~60 m of most airports, and its remaining error is a cold bias of 0.6-1.0 C (warm airport sites, night-time inversions) which a fixed lapse rate cannot remove - the station-trained correction below does.

## 8. Station-trained correction (MOS) for ECMWF 0.25

| design                                      | method           |     n |   mae |   bias |
|:--------------------------------------------|:-----------------|------:|------:|-------:|
| leave-one-station-out, Sep 1 - Nov 20 runs  | raw cell         | 88729 |  1.68 |  -1.04 |
| leave-one-station-out, Sep 1 - Nov 20 runs  | height-corrected | 88729 |  1.76 |  -1.18 |
| leave-one-station-out, Sep 1 - Nov 20 runs  | MOS              | 88729 |  1.32 |  -0.19 |
| train Sep 1 - Nov 20, test Nov 21 - 30 runs | raw cell         | 10574 |  1.74 |  -0.68 |
| train Sep 1 - Nov 20, test Nov 21 - 30 runs | height-corrected | 10574 |  1.77 |  -0.84 |
| train Sep 1 - Nov 20, test Nov 21 - 30 runs | MOS              | 10574 |  0.98 |   0.14 |

Features: forecast temperature/dewpoint/wind/cloud/GHI, IST hour, lead time, distance to coast. Applied to district forecasts as a separate column (`gold.region_forecast_mos`); airports are not hill or forest districts, so it is labelled rather than swapped in.

## 9. Data quality findings

| check_name             | detail    |       n |   files |
|:-----------------------|:----------|--------:|--------:|
| null                   | ghi_wm2   | 2106.00 |      61 |
| clipped_small_negative | precip_mm | 1842.00 |      96 |
| null                   | ws10_ms   | 1440.00 |       2 |
| null                   | rh2m_pct  | 1440.00 |       2 |
| null                   | t2m_c     | 1440.00 |       2 |
| null                   | ws100_ms  | 1440.00 |       2 |
| null                   | d2m_c     | 1440.00 |       2 |
| null                   | cloud_pct | 1440.00 |       2 |
| null                   | precip_mm | 1440.00 |       2 |
| out_of_range           | ghi_wm2   |  666.00 |      59 |
