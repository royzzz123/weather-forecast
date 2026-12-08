"""Acquisition: Open-Meteo (ERA5 + single forecast runs) and IEX DAM prices.

Each logical request (source, key) lands in bronze exactly once. A rerun skips
keys already in the manifest, so an interrupted acquisition resumes where it
stopped; `force=True` re-fetches (that is how a revised ERA5 day comes in).
Failures are logged per batch and do not abort the run.
"""
from __future__ import annotations

import json
import logging
import time
from datetime import date, datetime, timedelta

import requests

from . import config, lake

log = logging.getLogger(__name__)
S = requests.Session()
S.headers["User-Agent"] = "wxp-assignment/0.1 (research)"


def _get(url: str, params: dict, tries: int = 5) -> requests.Response:
    for i in range(tries):
        try:
            r = S.get(url, params=params, timeout=120)
            if r.status_code == 200:
                return r
            if r.status_code in (429, 500, 502, 503, 504):
                # 429 = per-minute quota; waiting out the minute is enough.
                wait = 65 if r.status_code == 429 else 2 ** i * 5
                log.warning("HTTP %s from %s, retry in %ss", r.status_code, url, wait)
                time.sleep(wait)
                continue
            r.raise_for_status()
        except requests.ConnectionError as e:
            log.warning("connection error %s, retry", e)
            time.sleep(2 ** i * 5)
    raise RuntimeError(f"giving up on {url}")


def _have(source: str, key: str) -> bool:
    return any(m["source"] == source and m["key"] == key for m in lake.manifest())


def _batches(points: list[tuple[float, float]], n: int):
    for i in range(0, len(points), n):
        yield i // n, points[i : i + n]


def _om_params(points, extra: dict, cell_values: bool = True) -> dict:
    p = {
        "latitude": ",".join(f"{p[0]:.4f}" for p in points),
        "longitude": ",".join(f"{p[1]:.4f}" for p in points),
        "hourly": ",".join(config.OM_VARS),
        "timezone": "UTC",
        "wind_speed_unit": "ms",
        # Default 'land' silently moves coastal points to a neighbouring land cell.
        "cell_selection": "nearest",
        **extra,
    }
    if cell_values:
        # Default downscales temperature/dewpoint to a 90 m DEM height at the exact point
        # (6.5 K/km). "nan" returns the model cell's own values and its orography height;
        # we apply our own, documented height correction downstream.
        p["elevation"] = ",".join(["nan"] * len(points))
    return p


def fetch_era5(points, start: date, end: date, tag: str, force: bool = False, model: str = config.REANALYSIS_MODEL) -> list[str]:
    """Reanalysis for `points` over [start, end]. `tag` names the point set."""
    failed = []
    for b, pts in _batches(points, config.OM_BATCH):
        key = f"{tag}/{start}_{end}/b{b:03d}"
        if not force and _have("om_era5", key):
            continue
        params = _om_params(pts, {"models": model, "start_date": str(start), "end_date": str(end)})
        try:
            r = _get(config.OM_ARCHIVE, params)
            lake.land("om_era5", key, r.content, "json", {"url": config.OM_ARCHIVE, "params": params, "points": pts,
                                                          "model": model, "elevation_mode": "cell"})
        except Exception as e:  # keep going; the gap is reported and a rerun retries it
            log.error("era5 batch %s failed: %s", key, e)
            failed.append(key)
        time.sleep(config.OM_PAUSE_PER_LOC_S * len(pts))
    return failed


def fetch_run(points, run: datetime, tag: str, forecast_days: int = config.FORECAST_DAYS, force: bool = False,
              model: str = config.FORECAST_MODEL) -> list[str]:
    failed = []
    for b, pts in _batches(points, config.OM_BATCH):
        key = f"{tag}/run={run:%Y-%m-%dT%H}/b{b:03d}" if model == config.FORECAST_MODEL else f"{tag}/{model}/run={run:%Y-%m-%dT%H}/b{b:03d}"
        if not force and _have("om_fcst", key):
            continue
        params = _om_params(pts, {"models": model, "run": f"{run:%Y-%m-%dT%H:%M}", "forecast_days": forecast_days})
        try:
            r = _get(config.OM_SINGLE_RUN, params)
            body = r.json()
            if isinstance(body, dict) and body.get("error"):
                raise RuntimeError(body.get("reason"))
            lake.land("om_fcst", key, r.content, "json", {"url": config.OM_SINGLE_RUN, "params": params, "points": pts, "run": run,
                                                          "model": model, "elevation_mode": "cell"})
        except Exception as e:
            log.error("forecast batch %s failed: %s", key, e)
            failed.append(key)
        time.sleep(config.OM_PAUSE_PER_LOC_S * len(pts))
    return failed


def fetch_lagged(points, start: date, end: date, tag: str, lag_days: int = 2, model: str = config.FORECAST_MODEL) -> list[str]:
    """Forecasts issued `lag_days` before each valid hour (Open-Meteo Previous Runs API), in
    <= 92-day windows. With lag 2 every value comes from a run at least 48 h older than the hour
    it forecasts; mcp_daily checks this against stored single runs before trusting it."""
    failed = []
    hourly = ",".join(f"{v}_previous_day{lag_days}" for v in config.LAGGED_VARS)
    d = start
    while d <= end:
        e = min(d + timedelta(days=91), end)
        for b, pts in _batches(points, 50):
            key = f"{tag}/lag={lag_days}/{model}/{d}_{e}/b{b:03d}"
            if _have("om_prev", key):
                continue
            params = {**_om_params(pts, {"models": model, "start_date": str(d), "end_date": str(e)}), "hourly": hourly}
            try:
                r = _get(config.OM_PREVIOUS_RUNS, params)
                body = r.json()
                if isinstance(body, dict) and body.get("error"):
                    raise RuntimeError(body.get("reason"))
                lake.land("om_prev", key, r.content, "json", {"url": config.OM_PREVIOUS_RUNS, "params": params, "points": pts,
                                                             "lag_days": lag_days, "model": model, "elevation_mode": "cell"})
            except Exception as ex:
                log.error("lagged %s failed: %s", key, ex)
                failed.append(key)
            time.sleep(config.OM_PAUSE_PER_LOC_S * len(pts))
        d = e + timedelta(days=1)
    return failed


def run_times(start: date, end: date) -> list[datetime]:
    d0 = start - timedelta(days=config.RUN_LOOKBACK_DAYS)
    return [datetime(d.year, d.month, d.day, config.RUN_HOUR_UTC) for d in (d0 + timedelta(days=i) for i in range((end - d0).days + 1))]


def fetch_iex(start: date, end: date) -> str:
    """IEX DAM 15-minute MCP. One call per <=90 days window."""
    key = f"dam/{start}_{end}"
    params = {"interval": "ONE_FOURTH_HOUR", "fromDate": f"{start:%d-%m-%Y}", "toDate": f"{end:%d-%m-%Y}"}
    r = _get(config.IEX_DAM, params)
    body = r.json()
    if body.get("statusCode") != 200:
        raise RuntimeError(body)
    return str(lake.land("iex", key, r.content, "json", {"url": config.IEX_DAM, "params": params, "rows": len(body["data"])}))


def grid_points() -> list[tuple[float, float]]:
    con = lake.connect(read_only=True)
    pts = con.execute("SELECT lat, lon FROM silver.grid_cell WHERE grid = 'g025' ORDER BY grid_id").fetchall()
    con.close()
    return [(float(a), float(b)) for a, b in pts]


def mcp_nodes() -> list[tuple[float, float]]:
    """Nearest 0.25 deg node to each MCP feature point.

    The free Open-Meteo tier bills per location, so ~130 daily runs x 4 nodes x 12
    points would not fit next to the region grid; the point lookup renormalises
    over the nodes it has and labels the method accordingly.
    """
    r = config.GRID_RES
    return sorted({(round(round(lat / r) * r, 4), round(round(lon / r) * r, 4)) for lat, lon in config.MCP_POINTS.values()})


def acquire_all(skip_runs: set[str] | None = None) -> dict:
    """Everything the core pipeline needs for the study period."""
    pts = grid_points()
    failed = fetch_era5(pts, config.PERIOD_START, config.PERIOD_END, "grid")
    for run in run_times(config.PERIOD_START, config.PERIOD_END):
        if skip_runs and f"{run:%Y-%m-%dT%H}" in skip_runs:
            continue
        failed += fetch_run(pts, run, "grid")
    return {"failed": failed}


def acquire_mcp() -> dict:
    nodes = mcp_nodes()
    failed = []
    # Reanalysis in <=31 day windows (Open-Meteo bills long ranges as several calls).
    d = config.MCP_TRAIN_START
    while d <= config.MCP_TRAIN_END:
        e = min(d + timedelta(days=30), config.MCP_TRAIN_END)
        failed += fetch_era5(nodes, d, e, "mcp")
        d = e + timedelta(days=1)
    # Runs are published ~8 h after their nominal time, so for prices of day T (decided by
    # 10:00 IST on T-1) the newest usable run is 18z of T-2 (mcp.run_for_day). The 00z runs
    # are kept as a fallback and for the older-run comparison.
    failed += fetch_mcp_runs(nodes, config.MCP_TRAIN_START - timedelta(days=2), config.MCP_TRAIN_END, hours=(18, 0))
    iex = []
    d = config.MCP_TRAIN_START
    while d <= config.MCP_TRAIN_END + timedelta(days=1):
        e = min(d + timedelta(days=59), config.MCP_TRAIN_END + timedelta(days=1))
        iex.append(fetch_iex(d, e))
        d = e + timedelta(days=1)
    return {"failed": failed, "iex": iex}


def fetch_mcp_runs(nodes, start: date, end: date, hours=(18, 0)) -> list[str]:
    """Forecast runs at the price nodes; 18z first because it is the run the model uses."""
    failed = []
    for h in hours:
        d = start
        while d <= end:
            failed += fetch_run(nodes, datetime(d.year, d.month, d.day, h), "mcp", forecast_days=3)
            d += timedelta(days=1)
    return failed


def fine_points() -> list[tuple[float, float]]:
    con = lake.connect(read_only=True)
    pts = con.execute("SELECT lat, lon FROM silver.grid_cell WHERE grid = 'g010' ORDER BY grid_id").fetchall()
    con.close()
    return [(float(a), float(b)) for a, b in pts]


def station_points() -> list[tuple[float, float]]:
    from . import obs
    st = obs.stations()
    return [(round(a, 4), round(b, 4)) for a, b in zip(st.lat, st.lon)]


def acquire_heights_fine_stations() -> dict:
    """Quota-aware pulls for the height fix, the 9 km model and station verification.
    Every request asks for true model-cell values (elevation=nan)."""
    failed = []
    g025 = grid_points() + mcp_nodes()
    # 1. model cell heights for the grid (one day is enough: the response carries the cell height)
    failed += fetch_era5(g025, date(2026, 11, 27), date(2026, 11, 27), "cellelev")
    failed += fetch_run(g025, datetime(2026, 11, 27), "cellelev", forecast_days=1)
    # 2. stations: ERA5 + daily IFS 0.25 runs (training + study), IFS 9 km for the study runs
    sp = station_points()
    d = date(2026, 9, 1)
    while d <= date(2026, 12, 1):
        e = min(d + timedelta(days=13), date(2026, 12, 1))
        failed += fetch_era5(sp, d, e, "stations")
        d = e + timedelta(days=1)
    for run in run_times(config.PERIOD_START, config.PERIOD_END):
        failed += fetch_run(sp, run, "stations", model="ecmwf_ifs")
    d = date(2026, 9, 1)
    while d <= date(2026, 11, 30):
        failed += fetch_run(sp, datetime(d.year, d.month, d.day), "stations")
        d += timedelta(days=1)
    # 3. 9 km grid over Goa, Kerala and Mumbai for the 10 study runs
    for run in run_times(config.PERIOD_START, config.PERIOD_END):
        failed += fetch_run(fine_points(), run, "fine", model="ecmwf_ifs")
    return {"failed": failed}


if __name__ == "__main__":
    import sys

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    what = sys.argv[1] if len(sys.argv) > 1 else "core"
    # Quota-limited source: keep making passes until nothing is missing.
    for attempt in range(12):
        res = {"core": acquire_all, "mcp": acquire_mcp, "v2": acquire_heights_fine_stations}[what]()
        log.info("pass %s: %s failed batches", attempt, len(res["failed"]))
        if not res["failed"]:
            break
        time.sleep(300)
    print(json.dumps(res, indent=2, default=str))
