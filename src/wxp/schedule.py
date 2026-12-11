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
  forecast_18z   15 2,3 * * *        18z run at the price nodes: the newest run
                                     published before the 10:00 IST (04:30 UTC)
                                     price decision, so the one the MCP model uses
  forecast_fine  30 8,11 * * *       ECMWF 9 km 00z run on the 0.1 deg grid (Goa,
                                     Kerala, Mumbai); separate so quota trouble
                                     never blocks the core run
  stations_daily 0 1 * * *           airport METAR (IEM) for the last 3 days plus
                                     yesterday's 00z runs at the stations: keeps station
                                     verification and the correction current
  weekly_refresh 0 5 * * 0           retrain + re-score: station verification and
                                     correction (MOS), MCP backtest
  health         0 */6 * * *         freshness checks; fails (and alerts) if any
                                     source is late beyond its normal lag
  mcp_forecast   0 4 * * *           price forecast for tomorrow with the model from the
                                     weekly AWS trainer (S3 models/mcp_v2.joblib), at
                                     09:30 IST, before the 10:00 IST decision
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

from . import acquire, config, lake, mcp, obs, psp, transform, verify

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


def job_forecast_18z(day: date | None = None) -> dict:
    day = day or _today()
    run = datetime(day.year, day.month, day.day) - timedelta(hours=6)  # 18z of the previous day
    return {"run": run, "failed": acquire.fetch_run(acquire.mcp_nodes(), run, "mcp", forecast_days=3)}


def job_forecast_fine(day: date | None = None) -> dict:
    day = day or _today()
    run = datetime(day.year, day.month, day.day)
    return {"run": run, "failed": acquire.fetch_run(acquire.fine_points(), run, "fine", model="ecmwf_ifs")}


def job_stations_daily() -> dict:
    t = _today()
    met = obs.fetch(t - timedelta(days=3), t - timedelta(days=1))
    # yesterday's 00z run: today's is only published ~08:00 UTC, after this job runs (01:00 UTC)
    y = t - timedelta(days=1)
    run = datetime(y.year, y.month, y.day)
    sp = acquire.station_points()
    failed = acquire.fetch_run(sp, run, "stations") + acquire.fetch_run(sp, run, "stations", model="ecmwf_ifs")
    out = {"metar": met, "failed": failed + met["failed"]}
    out["obs"] = obs.ingest()
    return out


def job_mcp_forecast() -> dict:
    from . import mcp_daily

    if not mcp_daily.ARTIFACT.exists():
        raise RuntimeError("no trained price model on this host yet (weekly trainer: deploy/aws/trainer-user-data.sh)")
    inputs = mcp_daily.refresh_inputs(days=12)
    f = mcp_daily.predict_live()
    return {"day": str(f.date.iloc[0].date()), "version": f.version.iloc[0], "trained_through": f.trained_through.iloc[0],
            "inputs_missing": f.inputs_missing.iloc[0], "failed": inputs["weather_failed"]}


def job_weekly_refresh() -> dict:
    """Retrain on everything collected so far and re-score. Gold is rebuilt first so the
    models see the latest silver."""
    build_gold()
    return {"verify": {k: v for k, v in verify.run().items() if k in ("pairs", "stations", "region_mos_rows")},
            "mcp": mcp.run().round(2).to_dict("records")}


# Normal lag of each source behind "now" (hours) and how much slack before it counts as late.
FRESHNESS = {
    "forecast 00z (grid)": ("SELECT max(run_time) FROM silver.forecast_hourly WHERE model = 'ecmwf_ifs025' AND hour(run_time) = 0 AND grid_id IN (SELECT grid_id FROM silver.grid_cell WHERE grid = 'g025')", 36),
    "forecast 18z (price nodes)": ("SELECT max(run_time) FROM silver.forecast_hourly WHERE model = 'ecmwf_ifs025' AND hour(run_time) = 18", 36),
    "ERA5 (preliminary)": ("SELECT max(valid_time) FROM silver.reanalysis_current", 24 * 9),
    "IEX prices": ("SELECT max(delivery_start_ist) - INTERVAL 330 MINUTE FROM silver.iex_dam_15min", 24),
    "Grid-India PSP": ("SELECT max(date) + INTERVAL 1 DAY FROM silver.psp_allindia_15min", 24 * 3),
    "airport METAR": ("SELECT max(valid_time) FROM silver.obs_hourly", 24 * 4),
}


def job_health() -> dict:
    now = datetime.now(timezone.utc).replace(tzinfo=None)
    con = lake.connect(read_only=True)
    checks, late = {}, []
    for name, (sql, max_age_h) in FRESHNESS.items():
        try:
            latest = con.execute(sql).fetchone()[0]
        except Exception as e:
            latest = None
            checks[name] = {"error": str(e)[:200]}
        age = (now - latest).total_seconds() / 3600 if latest else None
        checks.setdefault(name, {"latest": str(latest), "age_h": round(age, 1) if age is not None else None, "max_h": max_age_h})
        if age is None or age > max_age_h:
            late.append(name)
    try:
        recent = con.execute("""SELECT job, status, finished FROM ops.job_run
                                WHERE finished > now() - INTERVAL 1 DAY AND status <> 'ok' ORDER BY finished DESC""").fetchall()
    except Exception:
        recent = []
    con.close()
    from . import mcp_daily  # price model from the weekly AWS trainer: alert if it has not been refreshed
    if mcp_daily.ARTIFACT_META.exists():
        meta = json.loads(mcp_daily.ARTIFACT_META.read_text())
        age = (now - pd_ts(meta["trained_at"])).total_seconds() / 3600
        checks["price model (weekly training)"] = {"latest": meta["trained_at"], "age_h": round(age, 1), "max_h": 24 * 15}
        if age > 24 * 15:
            late.append("price model (weekly training)")
    out = {"checks": checks, "late": late, "failed_jobs_24h": [list(map(str, r)) for r in recent]}
    if late:
        raise StaleData(f"late: {', '.join(late)}", out)
    return out


def pd_ts(s: str) -> datetime:
    import pandas as pd

    return pd.Timestamp(s).tz_localize(None).to_pydatetime() if pd.Timestamp(s).tzinfo is None else pd.Timestamp(s).tz_convert(None).to_pydatetime()


class StaleData(RuntimeError):
    def __init__(self, msg, detail):
        super().__init__(msg)
        self.detail = detail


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
        out["mos_rows"] = verify.apply_saved_mos()
    except Exception as e:  # correction is an extra column set; never block gold on it
        out["mos_error"] = str(e)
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
    "forecast_18z": job_forecast_18z,
    "forecast_fine": job_forecast_fine,
    "stations_daily": job_stations_daily,
    "weekly_refresh": job_weekly_refresh,
    "mcp_forecast": job_mcp_forecast,
    "build_gold": lambda: {},
}
JOBS["health"] = job_health
NO_GOLD = {"health", "weekly_refresh", "mcp_forecast"}  # health only reads; weekly_refresh rebuilds gold itself


def run_job(name: str) -> dict:
    started = datetime.now(timezone.utc)
    status, detail = "ok", {}
    try:
        with _lock("health" if name == "health" else "pipeline"):
            detail = JOBS[name]()
            if name not in NO_GOLD:
                detail["gold"] = build_gold()
            if detail.get("failed"):
                status = "partial"
    except StaleData as e:
        status, detail = "error", {"error": str(e), **e.detail}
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
