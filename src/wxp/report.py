"""Example analytical results -> docs/RESULTS.md (regenerated from the warehouse)."""
from __future__ import annotations

import pandas as pd

from . import config, lake


def _md(df: pd.DataFrame, floatfmt: str = ".2f") -> str:
    return df.to_markdown(index=False, floatfmt=floatfmt)


def write() -> dict:
    con = lake.connect(read_only=True)
    con.execute("INSTALL spatial; LOAD spatial")
    q = lambda s: con.execute(s).df()
    out = ["# Example analytical results", "",
           f"Study period {config.PERIOD_START} to {config.PERIOD_END} (UTC), states: {', '.join(config.STATES)}. "
           "Regenerate with `wxp report`.", ""]

    out += ["## 1. State weather summary (daily means, reanalysis)", ""]
    out.append(_md(q("""
        SELECT region_name AS state, CAST(valid_time_ist AS DATE) AS day_ist,
               avg(t2m_c) AS t2m_c, max(t2m_c) AS tmax_c, avg(rh2m_pct) AS rh_pct,
               avg(ws100_ms) AS ws100_ms, sum(precip_mm) AS precip_mm,
               sum(ghi_wm2) / 1000 AS ghi_kwh_m2, any_value(status) AS status
        FROM gold.region_actual_hourly WHERE region_type = 'state'
        GROUP BY ALL ORDER BY 1, 2""")))

    out += ["", "## 2. How much do the aggregation rules matter?", "",
            "Mean 2 m temperature over the period for coastal and small regions under three rules: "
            "cell centre inside polygon (naive), exact area overlap, and area x land fraction (used). "
            "The gap shows how much sea cells pull coastal values.", ""]
    out.append(_md(q("""
        WITH w AS (
          SELECT w.region_id, w.grid_id, w.w_area, w.w_land, c.lat, c.lon,
                 ST_Contains(ST_GeomFromText(r.geometry_wkt), ST_Point(c.lon, c.lat)) AS centre_in
          FROM silver.region_cell_weight w JOIN silver.grid_cell c USING (grid_id) JOIN silver.region r USING (region_id)),
        t AS (SELECT grid_id, avg(t2m_c) t FROM silver.reanalysis_current GROUP BY 1)
        SELECT r.name AS region, r.region_type, round(r.area_in_cells, 2) AS area_in_cells, r.confidence,
               sum(t.t) FILTER (WHERE centre_in) / nullif(count(*) FILTER (WHERE centre_in), 0) AS t2m_centre_rule,
               sum(w.w_area * t.t) / sum(w.w_area) AS t2m_area_rule,
               sum(w.w_land * t.t) / nullif(sum(w.w_land), 0) AS t2m_land_rule
        FROM w JOIN t USING (grid_id) JOIN silver.region r USING (region_id)
        WHERE r.name IN ('Mumbai', 'Mumbai Suburban', 'North Goa', 'South Goa', 'Thiruvananthapuram', 'Ratnagiri',
                         'Sindhudurg', 'Goa', 'Kerala', 'Maharashtra', 'Pune', 'Nagpur')
        GROUP BY ALL ORDER BY r.region_type DESC, area_in_cells""")))
    out += ["", "`t2m_centre_rule` is empty where no cell centre falls inside the region (Mumbai): "
            "the naive rule returns nothing, the overlap rule still works.", ""]

    out += ["## 3. Forecast skill by lead time (ECMWF IFS 0.25 vs ERA5, states)", ""]
    out.append(_md(q("""
        SELECT region_name AS state, variable, lead_day, n, bias, mae, rmse
        FROM gold.forecast_verification
        WHERE region_id LIKE 'S:%' AND variable IN ('t2m_c', 'ws100_ms', 'ghi_wm2')
        ORDER BY variable, state, lead_day""")))
    out += ["", "Error grows with lead day; ERA5 is itself a model, so this is forecast-vs-reanalysis "
            "agreement, not error against station observations.", ""]

    out += ["## 4. Weather and demand: state energy met (Grid-India PSP)", ""]
    try:
        out.append(_md(q("""
            WITH w AS (
              SELECT region_name AS state, CAST(valid_time_ist AS DATE) AS d, avg(t2m_c) t2m, max(t2m_c) tmax
              FROM gold.region_actual_hourly WHERE region_type = 'state' GROUP BY ALL)
            SELECT p.state, CAST(p.report_date AS DATE) AS day, p.energy_met_mu, p.max_demand_met_mw,
                   p.energy_shortage_mu, w.t2m, w.tmax
            FROM silver.psp_state_daily p JOIN w ON w.state = p.state AND w.d = CAST(p.report_date AS DATE)
            ORDER BY 1, 2""")))
        out += ["", "Shortage is zero for all three states in this week, so the 'shortfall' signal is flat; "
                "seven days are too few to fit a temperature-demand slope (needs a season).", ""]
    except Exception as e:  # PSP optional
        out.append(f"(PSP not available: {e})")

    out += ["## 5. IEX DAM MCP forecast, v1 (5 months of history): a two-stage causal backtest", "",
            "Forecast made at 10:00 IST on T-1 for all 96 blocks of T (Arborum's published setting). Inputs are only what "
            "was published by then: prices up to T-1, the newest weather run (00 or 18 UTC, available at run + 8 h), "
            "Grid-India all-India demand/solar/wind up to T-3. Last 42 delivery days, weekly refit, every model scored on "
            "the same blocks. Stage-1 and model settings were chosen on the 42 days before the test window.", ""]
    try:
        m = q("""SELECT model, mae_paise_kwh, daily_wape_pct, hit40_pct, hit50_pct, hit60_pct, n_days
                 FROM gold.mcp_backtest_metrics ORDER BY mae_paise_kwh""")
        out.append(_md(m, ".1f"))
        out += ["", "Stage 1 (weather -> system), out of sample, against repeating the latest published day (T-3):", ""]
        out.append(_md(q("SELECT * FROM gold.mcp_stage1_skill"), ".0f"))
        out += ["", "**Findings.**",
                "- The causal route is real: with the *actual* net demand of T (`gbm_causal_oracle`) the price error falls "
                "from 59.3 to 55.5 paise/kWh (about 6%).",
                "- Our stage 1 is the bottleneck: predicted all-India net demand does not beat repeating the latest published "
                "day, so the deployable causal model (`gbm_causal`) does not beat prices + calendar. Raw weather fed straight "
                "to the price model does not help either.",
                "- These were the v1 findings with five months of history. v2 (section 5b) acts on them: three years of "
                "history, state-level demand from population-weighted weather, 15-minute stage-1 models, a price-cap "
                "classifier.", ""]
    except Exception as e:
        out.append(f"(run `wxp mcp` first: {e})")

    out += ["## 5b. IEX DAM MCP forecast, v2 (3 years of history): what is deployed", "",
            "Same information boundary as v1 (decision 10:00 IST on T-1). Weather is ECMWF as forecast at least 48 h "
            "before each hour (Open-Meteo Previous Runs, checked against stored runs). Stage 1 forecasts all-India demand "
            "(sum of state models), solar and wind per 15-minute block; stage 2 forecasts the price, with a classifier for "
            "blocks that clear at the 10,000 Rs/MWh cap. Weekly refits; each week predicted by a model that never saw it. "
            "Full method, ablations and negative results: docs/RESEARCH.md. Recreate: `wxp reproduce --level full`.", ""]
    try:
        aw = q("""SELECT model, mae_paise_kwh, mae_ci_lo, mae_ci_hi, daily_wape_pct, hit40_pct, hit50_pct, hit60_pct, n_days
                  FROM gold.mcp_v2_arborum_window ORDER BY mae_paise_kwh""")
        out += ["**On Arborum's own benchmark window (1 Jul 2025 - 31 Oct 2026, 488 days):**", "", _md(aw, ".1f"), "",
                "Arborum publishes 39.0 paise/kWh for its model, 58.8 for Chronos-2 and 64.5 for the previous day on this "
                "window. Our previous-day baseline lands on the same value, so window and metric line up: our deployed model "
                "is 25 % better than the previous day and 17 % better than Chronos-2, and about 20 % behind Arborum's model.", ""]
    except Exception as e:
        out.append(f"(run `wxp reproduce --level full`: {e})")
    try:
        yr = q("""SELECT model, mae_paise_kwh, mae_ci_lo, mae_ci_hi, daily_wape_pct, hit50_pct, dm_p_holm, n_days
                  FROM gold.mcp_v2_metrics WHERE history LIKE 'one year%' ORDER BY mae_paise_kwh""")
        out += ["**Ablations over a full year (8 Dec 2025 - 7 Dec 2026, 364 days)**, p = Holm-adjusted Diebold-Mariano "
                "against prices + calendar:", "", _md(yr, ".2f"), ""]
        pw = q("SELECT question, mae_paise_kwh, dm_vs_ref_t, dm_vs_ref_p FROM gold.mcp_v2_pairwise")
        out += ["Pairwise tests for the deployed model:", "", _md(pw, ".3f"), ""]
    except Exception as e:
        out.append(f"(run `wxp reproduce --level full`: {e})")

    out += ["## 6. Terrain-height correction", "",
            "Open-Meteo by default moves temperature and dewpoint to the height of a 90 m DEM pixel at the requested "
            "point. We reverse that (exactly: 6.5 K/km, verified at 7 points) and instead move each value to the mean "
            "Copernicus DEM height of the region x cell overlap. `t2m_c_cell` is the uncorrected value.", ""]
    out.append(_md(q("""
        SELECT region_name, round(avg(terrain_m)) AS terrain_m, avg(t2m_c_cell) AS t2m_cell_c, avg(t2m_c) AS t2m_corrected_c,
               avg(t2m_c - t2m_c_cell) AS change_c
        FROM gold.region_actual_hourly
        WHERE region_name IN ('Idukki', 'Wayanad', 'Pune', 'North Goa', 'South Goa', 'Mumbai', 'Nagpur', 'Kerala', 'Maharashtra', 'Goa')
        GROUP BY 1 ORDER BY change_c""")))

    out += ["", "## 7. Verification against airport observations", "",
            "19 METAR stations, runs 21-27 Nov, 6-hourly valid times, the same station-time pairs for every model. "
            "Every model is first moved to the station's height. ERA5 is the reanalysis at the same times (lead 0).", ""]
    try:
        v = q("""SELECT model, lead_day, n, bias, mae FROM gold.station_verification
                 WHERE variable = 't2m (height-corrected)' ORDER BY lead_day, mae""")
        out.append(_md(v))
        out += ["", "Height correction matters most where the model terrain is far from the target: GraphCast's 1-degree "
                "cells (MAE 1.37 -> 1.21 C on day 1). ECMWF's cells are already within ~60 m of most airports, and its "
                "remaining error is a cold bias of 0.6-1.0 C (warm airport sites, night-time inversions) which a fixed "
                "lapse rate cannot remove - the station-trained correction below does.", ""]
        out += ["## 8. Station-trained correction (MOS) for ECMWF 0.25", ""]
        out.append(_md(q("SELECT design, method, n, mae, bias FROM gold.mos_evaluation")))
        out += ["", "Features: forecast temperature/dewpoint/wind/cloud/GHI, IST hour, lead time, distance to coast. "
                "Applied to district forecasts as a separate column (`gold.region_forecast_mos`); airports are not "
                "hill or forest districts, so it is labelled rather than swapped in.", ""]
    except Exception as e:
        out.append(f"(run `wxp verify` first: {e})")

    out += ["## 9. Data quality findings", ""]
    out.append(_md(q("SELECT check_name, detail, sum(n) AS n, count(DISTINCT bronze_path) AS files "
                     "FROM silver.dq_issue GROUP BY 1, 2 ORDER BY 3 DESC")))
    con.close()
    path = config.ROOT / "docs" / "RESULTS.md"
    path.parent.mkdir(exist_ok=True)
    path.write_text("\n".join(out) + "\n")
    return {"written": str(path)}
