"""Live ingestion jobs + historical backfill.

Each job is idempotent and safe to run more often than needed: acquisition
skips bronze keys it already has, silver ingestion skips bronze files it already
processed, and gold is rebuilt from silver. So the schedule only has to be
"often enough after the source publishes", never "exactly once".

Cadence (UTC) is set by when each source actually publishes:

  job            cron (UTC)          why
  -------------  ------------------  ---------------------------------------------
  forecast_00z   0 8,10,13 * * *     ECMWF 00z open data lands ~07-08 UTC on
                                     Open-Meteo; two retries cover late runs
  forecast_12z   0 20,22 * * *       optional second daily run (more lead-time
                                     samples for verification)
  iex_dam        45 8,10 * * *       DAM for D+1 clears ~13:00 IST (07:30 UTC);
                                     re-pulls last 3 days to catch revisions
  era5_daily     0 3 * * *           ERA5T runs ~5-6 days behind; pull any day in
                                     the last 12 that is missing or incomplete
  era5_finalize  0 4 2 * *           monthly: re-pull days aged 90-120 days, now
                                     final ERA5, replacing preliminary values
  psp_daily      30 6,9 * * *        Grid-India PSP for D-1 published ~11:00 IST
  build_gold     after every job     cheap; keeps gold consistent with silver

Locally: `deploy/crontab.txt`. On AWS: one EventBridge Scheduler rule per job
invoking the same container entrypoint (`wxp job <name>`).
"""
from __future__ import annotations

import fcntl
import json
import logging
import traceback
from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

from . import acquire, config, lake, mcp, psp, transform

log = logging.getLogger(__name__)


@contextmanager
def _lock(name: str):
    p = config.DATA / ".locks" / f"{name}.lock"
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open("w") as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(f"job {name} already running")
        yield


def _today() -> date:
    return datetime.now(timezone.utc).date()


def _incomplete_era5_days(days: list[date]) -> list[date]:
    con = lake.connect(read_only=True)
    try:
        have = dict(con.execute(
            """SELECT CAST(valid_time AS DATE) d, count(*) FILTER (WHERE t2m_c IS NOT NULL)
               FROM silver.reanalysis_current
               WHERE grid_id IN (SELECT grid_id FROM silver.grid_cell WHERE grid = 'g025') GROUP BY 1"""
        ).fetchall())
        n_cells = con.execute("SELECT count(*) FROM silver.grid_cell WHERE grid = 'g025'").fetchone()[0]
    except Exception:
        have, n_cells = {}, 1
    con.close()
    return [d for d in days if have.get(d, 0) < 24 * n_cells]


# ----------------------------------------------------------------------- jobs
def job_forecast(hour: int = 0, day: date | None = None) -> dict:
    day = day or _today()
    run = datetime(day.year, day.month, day.day, hour)
    failed = acquire.fetch_run(acquire.grid_points(), run, "grid")
    failed += acquire.fetch_run(acquire.mcp_nodes(), run, "mcp", forecast_days=3)
    return {"run": run, "failed": failed}


def job_era5_daily(lookback: int = 12) -> dict:
    t = _today()
    days = _incomplete_era5_days([t - timedelta(days=i) for i in range(5, lookback + 1)])
    failed = []
    for d in days:
        # one key per day + fetch date: an incomplete day is re-pulled tomorrow
        failed += acquire.fetch_era5(acquire.grid_points(), d, d, f"grid-daily/fetched={t}")
        failed += acquire.fetch_era5(acquire.mcp_nodes(), d, d, f"mcp-daily/fetched={t}")
    return {"days": [str(d) for d in days], "failed": failed}


def job_era5_finalize() -> dict:
    t = _today()
    lo, hi = t - timedelta(days=120), t - timedelta(days=config.ERA5_FINAL_AFTER_DAYS)
    failed = acquire.fetch_era5(acquire.grid_points(), lo, hi, f"grid-final/fetched={t}")
    return {"window": [str(lo), str(hi)], "failed": failed}


def job_iex() -> dict:
    t = _today()
    return {"file": acquire.fetch_iex(t - timedelta(days=3), t + timedelta(days=1))}


def job_psp() -> dict:
    return psp.fetch_recent(days=3)


def build_gold() -> dict:
    out = {"silver": transform.ingest(), "gold": transform.build_gold()}
    try:
        out["iex_rows"] = mcp.ingest_iex()
    except ValueError:
        pass
    try:
        out["psp_rows"] = psp.ingest()
    except Exception as e:  # PSP is auxiliary; never block weather gold on it
        out["psp_error"] = str(e)
    return out


JOBS = {
    "forecast_00z": lambda: job_forecast(0),
    "forecast_12z": lambda: job_forecast(12),
    "iex_dam": job_iex,
    "era5_daily": job_era5_daily,
    "era5_finalize": job_era5_finalize,
    "psp_daily": job_psp,
    "build_gold": lambda: {},
}


def run_job(name: str) -> dict:
    started = datetime.now(timezone.utc)
    status, detail = "ok", {}
    try:
        with _lock("pipeline"):
            detail = JOBS[name]()
            detail["gold"] = build_gold()
            if detail.get("failed"):
                status = "partial"
    except Exception as e:
        status, detail = "error", {"error": str(e), "trace": traceback.format_exc(limit=3)}
    con = lake.connect()
    con.execute("CREATE SCHEMA IF NOT EXISTS ops")
    con.execute(
        "CREATE TABLE IF NOT EXISTS ops.job_run(job VARCHAR, started TIMESTAMP, finished TIMESTAMP, status VARCHAR, detail VARCHAR)"
    )
    con.execute(
        "INSERT INTO ops.job_run VALUES (?,?,?,?,?)",
        [name, started.replace(tzinfo=None), datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0), status,
         json.dumps(detail, default=str)[:4000]],
    )
    con.close()
    log.info("job %s -> %s", name, status)
    return {"job": name, "status": status, **detail}


# ----------------------------------------------------------------------- backfill
def backfill(source: str, start: date, end: date, points: str = "grid") -> dict:
    pts = acquire.grid_points() if points == "grid" else acquire.mcp_nodes()
    failed: list[str] = []
    if source == "era5":
        d = start
        while d <= end:  # monthly chunks keep one request = one bronze file
            e = min(d + timedelta(days=30), end)
            failed += acquire.fetch_era5(pts, d, e, f"{points}")
            d = e + timedelta(days=1)
    elif source == "forecast":
        d = start
        while d <= end:
            failed += acquire.fetch_run(pts, datetime(d.year, d.month, d.day), points,
                                        forecast_days=config.FORECAST_DAYS if points == "grid" else 3)
            d += timedelta(days=1)
    elif source == "iex":
        d = start
        while d <= end:
            e = min(d + timedelta(days=59), end)
            acquire.fetch_iex(d, e)
            d = e + timedelta(days=1)
    elif source == "psp":
        return psp.fetch_range(start, end)
    else:
        raise ValueError(source)
    return {"source": source, "start": str(start), "end": str(end), "failed": failed}
