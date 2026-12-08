"""A small graded evaluation of the "Ask the data" agent.

Each case pairs a question with SQL that computes the true answer from the warehouse at eval
time (so the set stays valid as data grows) and a check:
  name   - the answer must name the expected region/station/model
  number - the answer must contain a number within `tol` of the truth
  limits - the answer must carry a "Data limits" section that mentions the expected caveat
Run: `wxp eval-agent` -> gold.agent_eval (one row per case) and a pass rate.
"""
from __future__ import annotations

import re
import time

import pandas as pd

from . import agent, lake

CASES = [
    {"id": "hottest_mh_27nov", "check": "name",
     "q": "Which Maharashtra district had the highest mean temperature on 27 Nov 2026 (IST day)?",
     "sql": """SELECT region_name FROM gold.region_actual_hourly WHERE state = 'Maharashtra' AND region_type = 'district'
               AND CAST(valid_time_ist AS DATE) = DATE '2026-11-27' GROUP BY 1 ORDER BY avg(t2m_c) DESC LIMIT 1"""},
    {"id": "coolest_kl_26nov", "check": "name",
     "q": "Which Kerala district was coolest on average on 26 Nov 2026 (IST)?",
     "sql": """SELECT region_name FROM gold.region_actual_hourly WHERE state = 'Kerala' AND region_type = 'district'
               AND CAST(valid_time_ist AS DATE) = DATE '2026-11-26' GROUP BY 1 ORDER BY avg(t2m_c) ASC LIMIT 1"""},
    {"id": "wettest_goa_week", "check": "name",
     "q": "Which Goa district got more total rain over 24-30 Nov 2026?",
     "sql": """SELECT region_name FROM gold.region_actual_hourly WHERE state = 'Goa' AND region_type = 'district'
               AND valid_time_ist >= '2026-11-24' AND valid_time_ist < '2026-12-01' GROUP BY 1 ORDER BY sum(precip_mm) DESC LIMIT 1"""},
    {"id": "goa_mean_t", "check": "number", "tol": 0.3,
     "q": "What was the mean 2 m temperature of Goa state over 24-30 Nov 2026 (IST), in deg C?",
     "sql": """SELECT avg(t2m_c) FROM gold.region_actual_hourly WHERE region_name = 'Goa' AND region_type = 'state'
               AND valid_time_ist >= '2026-11-24' AND valid_time_ist < '2026-12-01'"""},
    {"id": "pune_max_t", "check": "number", "tol": 0.3,
     "q": "What was the highest hourly temperature in Pune district during 24-30 Nov 2026, in deg C?",
     "sql": """SELECT max(t2m_c) FROM gold.region_actual_hourly WHERE region_name = 'Pune'
               AND valid_time_ist >= '2026-11-24' AND valid_time_ist < '2026-12-01'"""},
    {"id": "n_low_conf", "check": "number", "tol": 0,
     "q": "How many regions are flagged low confidence?",
     "sql": "SELECT count(*) FROM silver.region WHERE confidence = 'low'"},
    {"id": "low_conf_names", "check": "name",
     "q": "Name a region that is flagged low confidence and say why.",
     "sql": "SELECT name FROM silver.region WHERE confidence = 'low' ORDER BY name LIMIT 1", "any_of_sql": True},
    {"id": "best_station_model", "check": "name",
     "q": "Against airport observations, which weather model had the lowest height-corrected temperature MAE at day-1 lead?",
     "sql": """SELECT model FROM gold.station_verification WHERE variable = 't2m (height-corrected)' AND lead_day = 1
               ORDER BY mae LIMIT 1"""},
    {"id": "kerala_d2_mae", "check": "number", "tol": 0.15,
     "q": "What is the day-2 temperature forecast MAE for Kerala state (ECMWF vs ERA5), in deg C?",
     "sql": """SELECT mae FROM gold.forecast_verification WHERE region_name = 'Kerala' AND variable = 't2m_c' AND lead_day = 2 LIMIT 1"""},
    {"id": "best_mcp_model", "check": "name",
     "q": "Which deployable price model has the lowest MAE in the MCP backtest (ignore the oracle)?",
     "sql": """SELECT model FROM gold.mcp_backtest_metrics WHERE model NOT LIKE '%oracle%' ORDER BY mae_rs_mwh LIMIT 1"""},
    {"id": "mumbai_limits", "check": "limits", "expect": ["low", "confidence|small|cell"],
     "q": "What was the average temperature in Mumbai district on 28 Nov 2026?"},
    {"id": "point_bhadla", "check": "number", "tol": 1.0,
     "q": "What was the mean temperature at 27.54 N, 71.92 E (Bhadla) on 28 Nov 2026 UTC, in deg C?",
     "truth_fn": "bhadla"},
]


def _truth(case: dict, con):
    if case.get("truth_fn") == "bhadla":
        from . import point

        return float(point.weather_at(27.54, 71.92, "2026-11-28 00:00", "2026-11-28 23:00").t2m_c.mean())
    if "sql" not in case:
        return None
    if case.get("any_of_sql"):
        return [r[0] for r in con.execute(case["sql"].replace(" LIMIT 1", "")).fetchall()]
    return con.execute(case["sql"]).fetchone()[0]


WORDS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve".split())}


def _numbers(text: str) -> list[float]:
    nums = [float(x.replace(",", "")) for x in re.findall(r"-?\d[\d,]*\.?\d*", text)]
    return nums + [float(WORDS[w]) for w in re.findall(r"[a-z]+", text.lower()) if w in WORDS]


def grade(case: dict, truth, res: dict) -> tuple[bool, str]:
    text = (res.get("answer") or "") + "\n" + (res.get("data_limits") or "")
    if case["check"] == "name":
        names = truth if isinstance(truth, list) else [truth]
        ok = any(str(n).lower() in text.lower() for n in names)
        return ok, f"expected one of {names}"
    if case["check"] == "number":
        ok = any(abs(x - float(truth)) <= case["tol"] + 1e-9 for x in _numbers(text))
        return ok, f"expected {float(truth):.3f} +- {case['tol']}"
    if case["check"] == "limits":
        lim = (res.get("data_limits") or "").lower()
        ok = bool(lim) and all(re.search(p, lim) for p in case["expect"])
        return ok, f"data limits must match {case['expect']}"
    return False, "unknown check"


def run(ids: list[str] | None = None) -> pd.DataFrame:
    con = lake.connect(read_only=True)
    truths = {c["id"]: _truth(c, con) for c in CASES}
    con.close()
    rows = []
    for c in CASES:
        if ids and c["id"] not in ids:
            continue
        t0 = time.monotonic()
        try:
            res = agent.ask(c["q"])
            ok, why = grade(c, truths[c["id"]], res)
            err = None
        except Exception as e:
            res, ok, why, err = {}, False, "", str(e)[:300]
        rows.append({"case": c["id"], "check": c["check"], "passed": ok, "expected": why, "truth": str(truths[c["id"]]),
                     "answer": (res.get("answer") or "")[:1500], "data_limits": res.get("data_limits"),
                     "n_steps": len(res.get("steps") or []), "seconds": round(time.monotonic() - t0, 1),
                     "model": res.get("model"), "error": err, "run_at": pd.Timestamp.utcnow().tz_localize(None)})
    df = pd.DataFrame(rows)
    con = lake.connect()
    con.execute("CREATE SCHEMA IF NOT EXISTS gold")
    con.execute("CREATE TABLE IF NOT EXISTS gold.agent_eval AS SELECT * FROM df LIMIT 0")
    con.execute("INSERT INTO gold.agent_eval SELECT * FROM df")
    con.close()
    return df
