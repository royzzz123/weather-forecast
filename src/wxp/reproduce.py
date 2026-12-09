"""Recreate the published numbers on any machine, and check them.

    wxp fetch-history                # restore the data the repository does not ship (Grid-India
                                     # reports) or anything missing; public sites, no keys
    wxp reproduce --level core       # weather pipeline, demo, verification      (~10 min)
    wxp reproduce --level prices     # + price models on the 42-day window       (~30 min)
    wxp reproduce --level full       # + the one-year test, the day view and
                                     #   Arborum's 488-day benchmark window      (~3-4 h)

Each level ends by reading the headline numbers back out of the warehouse and comparing them
with docs/expected_results.json (recorded from the reference run with `--record`). The result
is written to docs/REPRODUCED.md: every number, expected vs got, PASS/FAIL within a tolerance.

Exact agreement needs the same input files; re-downloaded data can differ slightly (IEX and
Grid-India re-issue values, Open-Meteo recomputes archives), which the tolerances allow for.
Everything random is seeded (model random_state=0, bootstrap seed 0).
"""
from __future__ import annotations

import json
import logging
import platform
import time
from datetime import date, timedelta

import pandas as pd

from . import config, lake

log = logging.getLogger(__name__)
EXPECTED = config.ROOT / "docs" / "expected_results.json"
REPORT = config.ROOT / "docs" / "REPRODUCED.md"
HISTORY = (date(2023, 10, 1), date(2026, 12, 7))  # the price research window

# (level, name, SQL returning one number, unit, tolerance)
METRICS = [
    ("core", "Gold rows: region actual hourly", "SELECT count(*) FROM gold.region_actual_hourly", "rows", 0),
    ("core", "Goa: next-day temperature within ±2 °C", """SELECT pct_within FROM gold.forecast_verification
        WHERE region_name = 'Goa' AND variable = 't2m_c' AND lead_day = 1""", "% of hours", 0.5),
    ("core", "Kerala: next-day temperature MAE", """SELECT mae FROM gold.forecast_verification
        WHERE region_name = 'Kerala' AND variable = 't2m_c' AND lead_day = 1""", "°C", 0.02),
    ("core", "Idukki: height correction (mean)", """SELECT avg(t2m_c - t2m_c_cell) FROM gold.region_actual_hourly
        WHERE region_name = 'Idukki'""", "°C", 0.05),
    ("core", "Kerala: population- minus area-weighted temperature", """SELECT avg(t2m_c_pop - t2m_c) FROM gold.region_actual_hourly
        WHERE region_name = 'Kerala' AND region_type = 'state'""", "°C", 0.05),
    ("core", "Station correction (MOS), unseen period", """SELECT mae FROM gold.mos_evaluation
        WHERE design LIKE 'train%' AND method = 'MOS'""", "°C", 0.02),
    ("core", "GraphCast at airports, all leads", """SELECT sum(mae * n) / sum(n) FROM gold.station_verification
        WHERE model = 'graphcast_small' AND variable = 't2m (height-corrected)'""", "°C", 0.02),
    ("prices", "v1 (5 months): prices + calendar", "SELECT mae_paise_kwh FROM gold.mcp_backtest_metrics WHERE model = 'gbm_calendar'",
     "paise/kWh", 0.3),
    ("prices", "v2, 42 days: prices + calendar, 3 years", """SELECT mae_paise_kwh FROM gold.mcp_v2_metrics
        WHERE history LIKE 'full%' AND model = 'gbm_calendar'""", "paise/kWh", 0.3),
    ("prices", "v2, 42 days: same model, 5 months", """SELECT mae_paise_kwh FROM gold.mcp_v2_metrics
        WHERE history = '5 months' AND model = 'gbm_calendar'""", "paise/kWh", 0.3),
    ("prices", "v2, 42 days: 15-min system forecast", """SELECT mae_paise_kwh FROM gold.mcp_v2_metrics
        WHERE history LIKE 'full%' AND model = 'gbm_causal_block'""", "paise/kWh", 0.5),
    ("prices", "Stage 1, 42 days: 15-min net demand MAE", """SELECT mae_mw FROM gold.mcp_v2_stage1_block
        WHERE target = 'net_demand_mw' AND model = 'model'""", "MW", 100),
    ("full", "One year: best model (15-min system + cap classifier)", """SELECT mae_paise_kwh FROM gold.mcp_v2_metrics
        WHERE history LIKE 'one year%' AND model = 'gbm_causal_block_capaware'""", "paise/kWh", 0.3),
    ("full", "One year: prices + calendar + cap classifier", """SELECT mae_paise_kwh FROM gold.mcp_v2_metrics
        WHERE history LIKE 'one year%' AND model = 'gbm_calendar_capaware'""", "paise/kWh", 0.3),
    ("full", "One year: prices + calendar", """SELECT mae_paise_kwh FROM gold.mcp_v2_metrics
        WHERE history LIKE 'one year%' AND model = 'gbm_calendar'""", "paise/kWh", 0.3),
    ("full", "One year: repeat yesterday", """SELECT mae_paise_kwh FROM gold.mcp_v2_metrics
        WHERE history LIKE 'one year%' AND model = 'naive_d1'""", "paise/kWh", 0.05),
    ("full", "One year: best model accuracy (100 - daily WAPE)", """SELECT 100 - daily_wape_pct FROM gold.mcp_v2_metrics
        WHERE history LIKE 'one year%' AND model = 'gbm_causal_block_capaware'""", "%", 0.3),
    ("full", "One year: system forecast vs calendar (both + cap), DM p-value", """SELECT dm_vs_ref_p FROM gold.mcp_v2_pairwise
        WHERE question LIKE 'system forecast%'""", "p", 0.01),
    ("full", "Arborum's window (488 days): our best model", """SELECT mae_paise_kwh FROM gold.mcp_v2_arborum_window
        WHERE model = 'gbm_causal_block_capaware'""", "paise/kWh", 0.3),
    ("full", "Arborum's window: repeat yesterday (they publish 64.5)", """SELECT mae_paise_kwh FROM gold.mcp_v2_arborum_window
        WHERE model = 'naive_d1'""", "paise/kWh", 0.05),
    ("full", "One year: 90% range held", """SELECT 100 * avg(CASE WHEN mcp BETWEEN lo - 1e-6 AND hi + 1e-6 THEN 1 ELSE 0 END)
        FROM gold.mcp_v2_day_view""", "% of blocks", 1.0),
]
LEVELS = ["core", "prices", "full"]


# ------------------------------------------------------------------ data
def fetch_history(start: date = HISTORY[0], end: date = HISTORY[1]) -> dict:
    """Download everything the price research uses that is not on this machine. Idempotent:
    files already landed are skipped, so a repository checkout only fetches what it lacks."""
    from . import acquire, mcp_daily, population, psp

    out = {"iex": [], "psp": None, "weather_failed": [], "worldpop": population.fetch()}
    d = start
    while d <= end:
        e = min(d + timedelta(days=59), end)
        key = f"dam/{d}_{e}"
        if not any(m["source"] == "iex" and m["key"] == key for m in lake.manifest()):
            out["iex"].append(acquire.fetch_iex(d, e))
        d = e + timedelta(days=1)
    out["psp"] = psp.fetch_range(start, end)
    out["weather_failed"] = acquire.fetch_lagged(mcp_daily.all_nodes(), start - timedelta(days=11), end + timedelta(days=3), "mcp2", lag_days=2)
    return out


# ------------------------------------------------------------------ run
def _step(name, fn, log_rows):
    t = time.monotonic()
    log.info("== %s", name)
    out = fn()
    log_rows.append((name, round(time.monotonic() - t)))
    return out


def run(level: str = "core") -> list[tuple]:
    from . import demo, geo, mcp, mcp_daily, obs, psp, transform, verify

    steps: list[tuple] = []
    upto = LEVELS.index(level)
    _step("geography (regions, grid, weights incl. population)", geo.build_and_store, steps)
    _step("bronze -> silver -> gold", lambda: (transform.ingest(), transform.build_gold()), steps)
    _step("demo: rerun / correction / late run", demo.run, steps)
    _step("airport observations into silver", obs.ingest, steps)
    _step("verification at airports + station correction", verify.run, steps)
    if upto >= 1:
        _step("prices and Grid-India into silver", lambda: (mcp.ingest_iex(), psp.ingest(), mcp_daily.ingest_lagged()), steps)
        _step("v1 price backtest (5 months, 42 days)", mcp.run, steps)
        _step("v2 price backtest (3 years, 42 days) + learning curve", mcp_daily.run, steps)
    if upto >= 2:
        _step("v2 one-year test + no-weather ablation + day view", mcp_daily.run_year, steps)
        _step("Arborum's benchmark window (488 days)", mcp_daily.run_benchmark_window, steps)
    return steps


def measure(level: str) -> list[dict]:
    upto = LEVELS.index(level)
    con = lake.connect(read_only=True)
    rows = []
    for lv, name, sql, unit, tol in METRICS:
        if LEVELS.index(lv) > upto:
            continue
        try:
            v = con.execute(sql).fetchone()[0]
            v = None if v is None else float(v)
        except Exception as e:
            v = None
            log.warning("%s: %s", name, e)
        rows.append({"level": lv, "name": name, "value": v, "unit": unit, "tol": tol})
    con.close()
    return rows


def compare(rows: list[dict]) -> list[dict]:
    exp = json.loads(EXPECTED.read_text()) if EXPECTED.exists() else {}
    for r in rows:
        e = exp.get(r["name"])
        r["expected"] = e
        r["ok"] = e is not None and r["value"] is not None and abs(r["value"] - e) <= r["tol"] + 1e-9
    return rows


def write_report(level: str, rows: list[dict], steps: list[tuple]) -> str:
    n_ok = sum(r["ok"] for r in rows)
    lines = [
        f"# Reproduction report ({level})", "",
        f"Run {pd.Timestamp.utcnow():%Y-%m-%d %H:%M} UTC on {platform.platform()}, Python {platform.python_version()}.",
        f"**{n_ok} of {len(rows)} numbers match the reference** (docs/expected_results.json) within tolerance.", "",
        "| Level | Number | Got | Expected | Tolerance | |", "|---|---|---|---|---|---|",
    ]
    for r in rows:
        got = "missing" if r["value"] is None else f"{r['value']:.2f} {r['unit']}"
        exp = "–" if r["expected"] is None else f"{r['expected']:.2f}"
        lines.append(f"| {r['level']} | {r['name']} | {got} | {exp} | ±{r['tol']} | {'PASS' if r['ok'] else 'FAIL'} |")
    lines += ["", "Steps and time taken:", "", "| Step | Seconds |", "|---|---|"] + [f"| {s} | {t} |" for s, t in steps]
    lines += ["", "A FAIL with re-downloaded data usually means a source revised values (IEX, Grid-India re-issues) or "
              "Open-Meteo recomputed its archive; with the same input files every number should match."]
    REPORT.write_text("\n".join(lines) + "\n")
    return f"{n_ok}/{len(rows)}"


def reproduce(level: str = "core", record: bool = False, skip_run: bool = False) -> dict:
    steps = [] if skip_run else run(level)
    rows = measure(level)
    if record:  # the reference run: store what it produced as the expected values
        exp = json.loads(EXPECTED.read_text()) if EXPECTED.exists() else {}
        exp.update({r["name"]: round(r["value"], 4) for r in rows if r["value"] is not None})
        EXPECTED.write_text(json.dumps(exp, indent=1, ensure_ascii=False) + "\n")
    rows = compare(rows)
    return {"matched": write_report(level, rows, steps), "report": str(REPORT),
            "failed": [r["name"] for r in rows if not r["ok"]]}
