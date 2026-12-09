"""Reproducible demonstration of the operational guarantees.

Runs in an isolated sandbox (data/demo/) built from the shipped bronze samples,
so it never touches the main warehouse and needs no network:

  1. first load                  bronze -> silver -> gold
  2. rerun                       nothing new; row counts and gold checksum identical
  3. failure                     a corrupt file is logged, the rest loads, a rerun
                                 after repair picks it up
  4. late forecast run           run 2026-11-25 00z arrives after 11-26..11-30;
                                 point-in-time answers change only where they should
  5. reanalysis correction       2026-11-27 preliminary values replaced by final

Step 5 note: ERA5 for Nov 2026 is still preliminary (ERA5T) today and Open-Meteo
does not expose the final/preliminary split, so the "final" delivery is a
synthetic file (real values, t2m +0.6 C, GHI x0.97, labelled status=final). The
mechanics are exactly what `job era5_finalize` triggers in production.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
from pathlib import Path

from . import config, lake, transform

LATE_RUN = "run=2026-11-25T00"
FIX_DAY = "2026-11-27"


def _sandbox() -> Path:
    main_bronze, main_wh = config.BRONZE, config.WAREHOUSE
    root = config.DATA / "demo"
    shutil.rmtree(root, ignore_errors=True)
    (root / "bronze").mkdir(parents=True)
    rows = [m for m in lake.manifest() if m["source"] in ("om_era5", "om_fcst") and m["key"].startswith("grid/")]
    for m in rows:
        dst = root / "bronze" / m["path"]
        dst.parent.mkdir(parents=True, exist_ok=True)
        os.symlink(main_bronze / m["path"], dst)
    (root / "bronze" / "_manifest.jsonl").write_text("".join(json.dumps(m) + "\n" for m in rows))
    # geometry tables are inputs to this demo, copy them from the main warehouse
    con = __import__("duckdb").connect(str(root / "demo.duckdb"))
    con.execute(f"ATTACH '{main_wh}' AS main_wh (READ_ONLY)")
    con.execute("CREATE SCHEMA silver")
    for t in ("region", "grid_cell", "region_cell_weight"):
        con.execute(f"CREATE TABLE silver.{t} AS SELECT * FROM main_wh.silver.{t}")
    con.close()
    config.DATA, config.BRONZE, config.WAREHOUSE, config.GOLD_EXPORT = root, root / "bronze", root / "demo.duckdb", root / "gold"
    return root


def _snapshot(con) -> dict:
    gold_hash = hashlib.sha256(
        con.execute(
            "SELECT string_agg(region_id || valid_time_utc || round(t2m_c, 3) || status, '|' ORDER BY region_id, valid_time_utc) "
            "FROM gold.region_actual_hourly"
        ).fetchone()[0].encode()
    ).hexdigest()[:16]
    q = lambda s: con.execute(s).fetchone()[0]
    return {
        "bronze_files": len(lake.manifest()),
        "silver_reanalysis_rows": q("SELECT count(*) FROM silver.reanalysis_hist"),
        "silver_forecast_rows": q("SELECT count(*) FROM silver.forecast_hourly"),
        "forecast_runs": q("SELECT count(DISTINCT run_time) FROM silver.forecast_hourly"),
        "gold_actual_rows": q("SELECT count(*) FROM gold.region_actual_hourly"),
        "gold_actual_duplicates": q("SELECT count(*) - count(DISTINCT (region_id, valid_time_utc)) FROM gold.region_actual_hourly"),
        "gold_checksum": gold_hash,
    }


def _asof(con, as_of: str, valid: str, region: str = "S:IN-MH") -> dict:
    r = con.execute(
        f"SELECT run_time, lead_h, round(t2m_c, 2) FROM gold.forecast_as_of(TIMESTAMP '{as_of}') "
        f"WHERE region_id = '{region}' AND valid_time_utc = TIMESTAMP '{valid}'"
    ).fetchone()
    return {"as_of": as_of, "valid": valid, "run_used": str(r[0]) if r else None, "lead_h": r[1] if r else None, "t2m_c": r[2] if r else None}


def _day(con, day: str, region: str = "D:" ) -> list:
    return con.execute(
        f"""SELECT region_name, status, round(avg(t2m_c), 3) t2m, round(avg(ghi_wm2), 2) ghi
            FROM gold.region_actual_hourly WHERE CAST(valid_time_utc AS DATE) = DATE '{day}'
            AND region_id IN ('S:IN-MH', 'S:IN-GA', 'S:IN-KL') GROUP BY ALL ORDER BY 1"""
    ).fetchall()


def run() -> dict:
    """Runs in a sandbox and puts the real data paths back afterwards, so it can be chained with
    other steps in one process (wxp reproduce)."""
    saved = (config.DATA, config.BRONZE, config.WAREHOUSE, config.GOLD_EXPORT)
    try:
        return _run()
    finally:
        config.DATA, config.BRONZE, config.WAREHOUSE, config.GOLD_EXPORT = saved


def _run() -> dict:
    _sandbox()
    log: dict = {}

    # 1 ---- first load, holding back the late run
    log["1_first_load"] = {"ingest": transform.ingest(exclude={LATE_RUN}), "gold": transform.build_gold()}
    con = lake.connect(read_only=True)
    s1 = _snapshot(con)
    log["1_first_load"]["snapshot"] = s1
    con.close()

    # 2 ---- rerun: no new files, identical gold
    log["2_rerun"] = {"ingest": transform.ingest(exclude={LATE_RUN}), "gold": transform.build_gold()}
    con = lake.connect(read_only=True)
    s2 = _snapshot(con)
    con.close()
    log["2_rerun"]["snapshot"] = s2
    log["2_rerun"]["identical_to_first_load"] = s1 == s2

    # 3 ---- failure: a truncated file arrives, then gets repaired
    era5 = next(m for m in lake.manifest() if m["source"] == "om_era5")
    good = json.loads((config.BRONZE / era5["path"]).read_bytes())  # re-sent bytes of a real file
    bad_path = lake.land("om_era5", "grid/corrupt-demo/b000", b'[{"latitude": 19.0, "hourly": {"time": [', "json",
                         {"points": era5["points"], "note": "truncated download (demo)"})
    r_fail = transform.ingest(exclude={LATE_RUN})
    con = lake.connect(read_only=True)
    issues = con.execute("SELECT check_name, detail FROM silver.dq_issue WHERE check_name = 'parse_error'").fetchall()
    con.close()
    # repair = the source re-sends a good file under the same logical key
    lake.land("om_era5", "grid/corrupt-demo/b000", json.dumps(good).encode(), "json",
              {"points": era5["points"], "note": "re-delivered after failure (demo)"})
    r_fix = transform.ingest(exclude={LATE_RUN})
    log["3_failure"] = {"ingest_with_bad_file": r_fail, "dq_issue": issues[:1], "after_redelivery": r_fix,
                        "note": "bad file is not in ingest_log, so later runs retry it; other files were loaded"}

    # 4 ---- late forecast run
    con = lake.connect(read_only=True)
    before = [_asof(con, "2026-11-25 12:00", "2026-11-26 06:00"), _asof(con, "2026-11-27 12:00", "2026-11-28 06:00")]
    con.close()
    r_late = transform.ingest(only={LATE_RUN})
    transform.build_gold()
    con = lake.connect(read_only=True)
    after = [_asof(con, "2026-11-25 12:00", "2026-11-26 06:00"), _asof(con, "2026-11-27 12:00", "2026-11-28 06:00")]
    runs = con.execute("SELECT count(DISTINCT run_time) FROM silver.forecast_hourly").fetchone()[0]
    con.close()
    log["4_late_run"] = {"ingest": r_late, "runs_now": runs, "before": before, "after": after,
                         "expectation": "as-of 11-25 12:00 switches to the 11-25 run; as-of 11-27 still uses 11-27"}

    # 5 ---- reanalysis correction for one day
    con = lake.connect(read_only=True)
    pre = _day(con, FIX_DAY)
    con.close()
    for m in [m for m in lake.manifest() if m["source"] == "om_era5" and m["key"].startswith("grid/2026")]:
        body = json.loads((config.BRONZE / m["path"]).read_bytes())
        body = body if isinstance(body, list) else [body]  # a 1-location request returns an object
        for loc in body:
            h = loc["hourly"]
            keep = [i for i, t in enumerate(h["time"]) if t.startswith(FIX_DAY)]
            for k in list(h):
                h[k] = [h[k][i] for i in keep]
            h["temperature_2m"] = [None if v is None else round(v + 0.6, 1) for v in h["temperature_2m"]]
            h["shortwave_radiation"] = [None if v is None else round(v * 0.97, 1) for v in h["shortwave_radiation"]]
        lake.land("om_era5", f"grid-final/{FIX_DAY}/{m['key'].rsplit('/', 1)[-1]}", json.dumps(body).encode(), "json",
                  {"points": m["points"], "status": "final", "note": "synthetic final ERA5 delivery (demo)"})
    r_fix = transform.ingest()
    transform.build_gold()
    con = lake.connect(read_only=True)
    post = _day(con, FIX_DAY)
    other = con.execute(
        "SELECT DISTINCT status FROM gold.region_actual_hourly WHERE CAST(valid_time_utc AS DATE) <> DATE '2026-11-27'"
    ).fetchall()
    hist = con.execute(
        "SELECT status, count(*) FROM silver.reanalysis_hist WHERE CAST(valid_time AS DATE) = DATE '2026-11-27' GROUP BY 1 ORDER BY 1"
    ).fetchall()
    s_end = _snapshot(con)
    con.close()
    log["5_correction"] = {"ingest": r_fix, "before (state, status, t2m, ghi)": pre, "after": post,
                           "other_days_status": other, "history_rows_for_day": hist, "final_snapshot": s_end}

    # 6 ---- final rerun proves the whole thing is still idempotent
    r6 = transform.ingest()
    transform.build_gold()
    con = lake.connect(read_only=True)
    s6 = _snapshot(con)
    con.close()
    log["6_rerun_after_everything"] = {"ingest": r6, "identical": s6 == s_end}
    out = config.ROOT / "docs" / "DEMO_OUTPUT.json"
    out.parent.mkdir(exist_ok=True)
    out.write_text(json.dumps(log, indent=2, default=str))
    return log
