"""Read-only HTTP API over the curated data, for the dashboard and chat panel.

    uvicorn wxp.api:app --port 8000      (or: wxp serve)

Every endpoint reads gold/silver through a read-only DuckDB connection; nothing
here writes. Responses carry the trust columns (status, confidence) so the UI can
show limits next to every number.
"""
from __future__ import annotations

import json
import queue
import threading
from functools import lru_cache

import pandas as pd
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from shapely import wkt
from shapely.geometry import MultiPolygon, Polygon
from shapely.geometry.polygon import orient

from . import agent, config, lake

app = FastAPI(title="wxp", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["http://localhost:5173"], allow_methods=["*"], allow_headers=["*"])

VARS = {
    "t2m_c": {"label": "Temperature", "unit": "°C", "daily": "mean"},
    "d2m_c": {"label": "Dewpoint", "unit": "°C", "daily": "mean"},
    "rh2m_pct": {"label": "Humidity", "unit": "%", "daily": "mean"},
    "ws10_ms": {"label": "Wind 10 m", "unit": "m/s", "daily": "mean"},
    "ws100_ms": {"label": "Wind 100 m", "unit": "m/s", "daily": "mean"},
    "precip_mm": {"label": "Rain", "unit": "mm", "daily": "sum"},
    "cloud_pct": {"label": "Cloud cover", "unit": "%", "daily": "mean"},
    "ghi_wm2": {"label": "Solar (GHI)", "unit": "W/m²", "daily": "mean"},
}


def _q(sql: str, params: list | None = None) -> pd.DataFrame:
    con = lake.connect(read_only=True)
    try:
        return con.execute(sql, params or []).df()
    finally:
        con.close()


def _records(df: pd.DataFrame) -> list[dict]:
    return json.loads(df.to_json(orient="records", date_format="iso"))


def _var(v: str) -> str:
    if v not in VARS:
        raise HTTPException(400, f"unknown variable {v}")
    return v


@app.get("/api/meta")
def meta():
    regions = _q("""SELECT region_id, name, region_type, state, round(area_km2) AS area_km2,
                           round(area_in_cells, 2) AS area_in_cells, confidence, round(n_eff_cells, 1) AS n_eff_cells
                    FROM silver.region ORDER BY region_type DESC, state, name""")
    # complete IST days only (the UTC week leaves partial days at both ends in IST)
    days = _q("""SELECT CAST(valid_time_ist AS DATE) AS d FROM gold.region_actual_hourly
                 WHERE region_id = 'S:IN-MH' GROUP BY 1 HAVING count(*) = 24 ORDER BY 1""")
    runs = _q("SELECT DISTINCT run_time FROM gold.region_forecast_hourly ORDER BY 1")
    status = _q("SELECT status, count(*) AS n FROM gold.region_actual_hourly GROUP BY 1")
    fine = _q("SELECT DISTINCT region_id FROM silver.region_cell_weight WHERE grid = 'g010'")
    return {
        "vars": VARS,
        "states": config.STATES,
        "period": {"start": str(config.PERIOD_START), "end": str(config.PERIOD_END)},
        "days_ist": [str(d)[:10] for d in days.d],
        # the default overview window: the last 7 complete IST days of ERA5 (which runs ~5 days behind)
        "window": {"start": str(days.d.iloc[-7])[:10], "end": str(days.d.iloc[-1])[:10]} if len(days) >= 7 else
                  {"start": str(days.d.iloc[0])[:10], "end": str(days.d.iloc[-1])[:10]},
        "runs": [str(r) for r in runs.run_time],
        "status": _records(status),
        "regions": _records(regions),
        "fine_regions": fine.region_id.tolist(),
        "forecast_models": {"ecmwf_ifs025": "ECMWF 0.25° (~28 km)", "ecmwf_ifs": "ECMWF 9 km"},
        "boundary": config.BOUNDARY,
        "sources": {"reanalysis": "ERA5 via Open-Meteo", "forecast": "ECMWF IFS 0.25 via Open-Meteo single runs",
                    "prices": "IEX DAM", "demand": "Grid-India PSP"},
    }


def _clockwise(g):
    """d3-geo uses spherical winding (exterior rings clockwise); GeoJSON/shapely default is
    counter-clockwise, which d3 would draw as 'the whole globe minus the district'."""
    if isinstance(g, Polygon):
        return orient(g, sign=-1.0)
    if isinstance(g, MultiPolygon):
        return MultiPolygon([orient(p, sign=-1.0) for p in g.geoms])
    return g


@lru_cache(maxsize=1)
def _geo() -> dict:
    df = _q("SELECT region_id, name, region_type, state, confidence, geometry_wkt FROM silver.region")
    feats = []
    for r in df.itertuples():
        g = _clockwise(wkt.loads(r.geometry_wkt).simplify(0.01, preserve_topology=True))
        feats.append({"type": "Feature", "geometry": g.__geo_interface__,
                      "properties": {"region_id": r.region_id, "name": r.name, "region_type": r.region_type,
                                     "state": r.state, "confidence": r.confidence}})
    return {"type": "FeatureCollection", "features": feats}


@app.get("/api/geo")
def geo():
    return _geo()


def _window(start: str | None, end: str | None) -> tuple[str, str]:
    """An IST date range; default = the last 7 complete IST days."""
    if start and end:
        return start, end
    w = meta()["window"]
    return w["start"], w["end"]


@app.get("/api/map")
def map_values(var: str = "t2m_c", day: str | None = None, start: str | None = None, end: str | None = None):
    """Value per district for the choropleth: one IST day, or the daily mean over a range of IST
    days (default: the last 7 complete days). Rain is a daily total in both cases."""
    _var(var)
    agg = "sum" if VARS[var]["daily"] == "sum" else "avg"
    lo, hi = (day, day) if day else _window(start, end)
    df = _q(f"""SELECT region_id, region_name, state, {agg}({var}) AS value, min({var}) AS lo, max({var}) AS hi,
                       count(DISTINCT CAST(valid_time_ist AS DATE)) AS n_days,
                       any_value(confidence) AS confidence, CASE WHEN bool_or(status='preliminary') THEN 'preliminary' ELSE 'final' END AS status
                FROM gold.region_actual_hourly
                WHERE region_type = 'district' AND CAST(valid_time_ist AS DATE) BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)
                GROUP BY ALL ORDER BY value DESC""", [lo, hi])
    if agg == "sum":  # daily total, averaged over the days in the range
        df["value"] = df["value"] / df["n_days"]
        df = df.sort_values("value", ascending=False)
    return {"var": var, "day": day, "start": lo, "end": hi, "rows": _records(df)}


@app.get("/api/kpis")
def kpis(start: str | None = None, end: str | None = None):
    """State figures over an IST date range (default: the last 7 complete days)."""
    lo, hi = _window(start, end)
    df = _q("""SELECT region_name AS state,
                      avg(t2m_c) AS t_mean, max(t2m_c) AS t_max, sum(precip_mm) AS rain_mm,
                      sum(ghi_wm2) / 1000 / count(DISTINCT CAST(valid_time_ist AS DATE)) AS ghi_kwh_m2_day, avg(ws100_ms) AS ws100,
                      CASE WHEN bool_or(status='preliminary') THEN 'preliminary' ELSE 'final' END AS status
               FROM gold.region_actual_hourly
               WHERE region_type = 'state' AND CAST(valid_time_ist AS DATE) BETWEEN CAST(? AS DATE) AND CAST(? AS DATE)
               GROUP BY 1 ORDER BY 1""", [lo, hi])
    psp = _q("""SELECT state, avg(energy_met_mu) AS energy_met_mu, max(max_demand_met_mw) AS peak_mw,
                       sum(energy_shortage_mu) AS shortage_mu
                FROM silver.psp_state_daily
                WHERE report_date BETWEEN ? AND ? GROUP BY 1""", [lo, hi])
    return {"start": lo, "end": hi, "rows": _records(df.merge(psp, on="state", how="left"))}


POP_WEIGHTED = {"t2m_c", "d2m_c", "rh2m_pct"}


@app.get("/api/series")
def series(region_id: str, var: str = "t2m_c", as_of: str | None = None, model: str = "ecmwf_ifs025",
           weighting: str = Query("area", pattern="^(area|population)$")):
    """Hourly actual for a region plus the forecast that was available at `as_of`. `weighting`
    = population uses the population-weighted columns (temperature, dewpoint, humidity)."""
    _var(var)
    col = f"{var}_pop" if weighting == "population" and var in POP_WEIGHTED else var
    actual = _q(f"""SELECT valid_time_utc AS t, {col} AS v, status FROM gold.region_actual_hourly
                    WHERE region_id = ? ORDER BY 1""", [region_id])
    if actual.empty:
        raise HTTPException(404, "unknown region")
    fc = pd.DataFrame(columns=["t", "v", "run_time", "lead_h"])
    if as_of:
        fc = _q(f"""SELECT valid_time_utc AS t, {col} AS v, run_time, lead_h
                    FROM gold.forecast_as_of(CAST(? AS TIMESTAMP))
                    WHERE region_id = ? AND model = ? AND valid_time_utc > CAST(? AS TIMESTAMP)
                    ORDER BY 1""", [as_of, region_id, model, as_of])
    info = _q("""SELECT r.name, r.region_type, r.state, r.confidence, round(r.area_in_cells, 2) AS area_in_cells, r.population,
                        round(sum(w.overlap_km2 * w.h_terrain_m) / sum(w.overlap_km2)) AS terrain_m
                 FROM silver.region r JOIN silver.region_cell_weight w USING (region_id)
                 WHERE r.region_id = ? AND w.grid = 'g025' GROUP BY ALL""", [region_id])
    return {"region": _records(info)[0], "var": var, "as_of": as_of, "model": model, "weighting": weighting if col != var else "area",
            "actual": _records(actual), "forecast": _records(fc)}


@app.get("/api/verification")
def verification(var: str = "t2m_c"):
    _var(var)
    df = _q("""SELECT region_name, lead_day, n, bias, mae, rmse, tol, pct_within FROM gold.forecast_verification
               WHERE region_id LIKE 'S:%' AND variable = ? ORDER BY region_name, lead_day""", [var])
    return {"var": var, "rows": _records(df)}


@app.get("/api/stations")
def stations_verification():
    """Model skill against airport observations (all models moved to station height), and the
    station-trained correction's evaluation."""
    out = {"stations": [], "verification": [], "mos": []}
    try:
        out["stations"] = _records(_q("""SELECT s.station_id, s.name, s.state, s.lat, s.lon, s.elevation_m, count(o.t2m_c) AS obs_hours
                                         FROM silver.station s LEFT JOIN silver.obs_hourly o USING (station_id)
                                         GROUP BY ALL ORDER BY s.state, s.name"""))
    except Exception as e:  # tables appear after `wxp verify`
        out["note"] = str(e)[:200]
    out["verification"] = _v2("station_verification", "ORDER BY variable, model, lead_day")
    out["mos"] = _v2("mos_evaluation")
    out["long"] = _v2("station_verification_long", "WHERE variable LIKE 't2m (height%' ORDER BY lead_day, model")
    return out


@app.get("/api/mcp/metrics")
def mcp_metrics():
    try:
        return {"rows": _records(_q("SELECT * FROM gold.mcp_backtest_metrics ORDER BY mae_rs_mwh"))}
    except Exception:
        return {"rows": [], "note": "run `wxp mcp` to produce the backtest"}


def _v2(table: str, order: str = "") -> list[dict]:
    """A v2 research table: from the warehouse, else from its offline-trained Parquet export."""
    for src in (f"gold.{table}", f"read_parquet('{config.GOLD_EXPORT / (table + '.parquet')}')"):
        try:
            return _records(_q(f"SELECT * FROM {src} {order}"))
        except Exception:
            continue
    return []


@app.get("/api/mcp/v2")
def mcp_v2():
    """3-year hierarchical model: metrics with 95 % CIs and DM tests, history ablation, stage 1."""
    return {"rows": _v2("mcp_v2_metrics", "ORDER BY history, mae_paise_kwh"),
            "stage1": _v2("mcp_v2_stage1", "ORDER BY target, mae"),
            "stage1_block": _v2("mcp_v2_stage1_block"), "learning_curve": _v2("mcp_v2_learning_curve"),
            "arborum_window": _v2("mcp_v2_arborum_window", "ORDER BY mae_paise_kwh")}


def _day_view_src() -> str | None:
    for src in ("gold.mcp_v2_day_view", f"read_parquet('{config.GOLD_EXPORT / 'mcp_v2_day_view.parquet'}')"):
        try:
            _q(f"SELECT 1 FROM {src} LIMIT 1")
            return src
        except Exception:
            continue
    return None


def _live_dates() -> list[str]:
    try:
        return [str(d)[:10] for d in _q("SELECT DISTINCT date FROM gold.mcp_live_forecast ORDER BY 1").date]
    except Exception:
        return []


@app.get("/api/mcp/day")
def mcp_day(date: str | None = None):
    """One delivery day: forecast vs actual MCP per 15-minute block with its 90 % range, the
    day's accuracy (100 - WAPE, once every actual is in) and how often the range held. Live
    forecasts (made each morning by the host with the weekly-trained model) take
    precedence over backtest days; the actual fills in when IEX publishes it."""
    src = _day_view_src()
    back = [str(d)[:10] for d in _q(f"SELECT DISTINCT date FROM {src} ORDER BY 1").date] if src else []
    live = _live_dates()
    dates = sorted(set(back) | set(live))
    if not dates:
        return {"dates": [], "rows": []}
    day = date if date in dates else dates[-1]
    is_live = day in live
    if is_live:
        rows = _q("""SELECT f.block, f.delivery_start_ist AS t, p.mcp, f.forecast, f.lo, f.hi,
                            any_value(f.model) OVER () AS model, any_value(f.version) OVER () AS version,
                            any_value(f.trained_through) OVER () AS trained_through, any_value(f.made_at) OVER () AS made_at
                     FROM gold.mcp_live_forecast f
                     LEFT JOIN silver.iex_dam_15min p ON p.date = f.date AND p.block = f.block
                     WHERE f.date = CAST(? AS DATE) ORDER BY f.block""", [day])
        model, meta = rows.model.iloc[0], {"version": rows.version.iloc[0], "trained_through": str(rows.trained_through.iloc[0]),
                                           "made_at": str(rows.made_at.iloc[0])}
        rows = rows.drop(columns=["model", "version", "trained_through", "made_at"])
    else:
        rows = _q(f"""SELECT block, delivery_start_ist AS t, mcp, forecast, lo, hi, model FROM {src}
                      WHERE date = CAST(? AS DATE) ORDER BY block""", [day])
        model, meta = rows.model.iloc[0], {}
        rows = rows.drop(columns=["model"])
    have = rows.mcp.notna()
    acc = (100 - 100 * (rows.forecast[have] - rows.mcp[have]).abs().sum() / rows.mcp[have].sum()) if have.all() else None
    inside = ((rows.mcp >= rows.lo - 1e-6) & (rows.mcp <= rows.hi + 1e-6))[have].mean() if have.any() else None
    allc = _q(f"SELECT avg(CASE WHEN mcp BETWEEN lo - 1e-6 AND hi + 1e-6 THEN 1 ELSE 0 END) AS c FROM {src}") if src else None
    return {"dates": dates, "live_dates": live, "date": day, "live": is_live, "model": model, **meta,
            "accuracy_pct": None if acc is None else round(float(acc), 1),
            "actual_blocks": int(have.sum()),
            "range_hit_day_pct": None if inside is None else round(100 * float(inside), 1),
            "range_hit_all_pct": None if allc is None else round(100 * float(allc.c.iloc[0]), 1),
            "rows": _records(rows)}


@app.get("/api/mcp/stage1")
def mcp_stage1():
    try:
        return {"rows": _records(_q("SELECT * FROM gold.mcp_stage1_skill"))}
    except Exception:
        return {"rows": []}


@app.get("/api/mcp/predictions")
def mcp_predictions(days: int = Query(7, ge=1, le=42)):
    try:
        df = _q("""SELECT delivery_start_ist AS t, mcp, naive_d1, gbm_calendar, gbm_weather, gbm_causal
                   FROM gold.mcp_backtest_predictions
                   WHERE date > (SELECT max(date) FROM gold.mcp_backtest_predictions) - INTERVAL (?) DAY
                   ORDER BY 1""", [days])
    except Exception:
        return {"rows": []}
    return {"rows": _records(df)}


@app.get("/api/prices/daily")
def prices_daily():
    df = _q("""SELECT date, avg(mcp) AS mean, min(mcp) AS lo, max(mcp) AS hi FROM silver.iex_dam_15min
               GROUP BY 1 ORDER BY 1""")
    return {"rows": _records(df)}


@app.get("/api/quality")
def quality():
    out = {
        "dq": _records(_q("""SELECT check_name, detail, sum(n) AS n, count(DISTINCT bronze_path) AS files
                             FROM silver.dq_issue GROUP BY 1, 2 ORDER BY 3 DESC""")),
        "regions": _records(_q("""SELECT name, state, confidence, round(area_in_cells, 2) AS area_in_cells,
                                         round(n_eff_cells, 1) AS n_eff_cells, round(land_share, 2) AS land_share
                                  FROM silver.region WHERE region_type = 'district' AND confidence <> 'high'
                                  ORDER BY area_in_cells""")),
        "ingest": _records(_q("""SELECT source, count(*) AS files, sum(rows) AS rows, max(ingested_at) AS last
                                 FROM silver.ingest_log GROUP BY 1""")),
        "status": _records(_q("""SELECT CAST(valid_time_ist AS DATE) AS day,
                                        CASE WHEN bool_or(status='preliminary') THEN 'preliminary' ELSE 'final' END AS status
                                 FROM gold.region_actual_hourly GROUP BY 1 ORDER BY 1""")),
    }
    try:
        out["jobs"] = _records(_q("SELECT job, started, finished, status FROM ops.job_run ORDER BY started DESC LIMIT 20"))
    except Exception:
        out["jobs"] = []
    out["freshness"] = _freshness()
    return out


def _freshness() -> list[dict]:
    """Same checks as the `health` job: how old is the newest value of each source."""
    from datetime import datetime, timezone

    from .schedule import FRESHNESS

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    rows = []
    for name, (sql, max_h) in FRESHNESS.items():
        try:
            latest = _q(sql).iloc[0, 0]
            age = (now - pd.Timestamp(latest).to_pydatetime()).total_seconds() / 3600 if pd.notna(latest) else None
        except Exception:
            latest, age = None, None
        rows.append({"source": name, "latest": str(latest) if latest is not None else None,
                     "age_h": None if age is None else round(age, 1), "max_h": max_h,
                     "ok": age is not None and age <= max_h})
    return rows


class Ask(BaseModel):
    question: str


def _question(body: Ask) -> str:
    q = body.question.strip()
    if not q or len(q) > 2000:
        raise HTTPException(400, "question must be 1-2000 characters")
    return q


@app.post("/api/ask")
def ask(body: Ask):
    q = _question(body)
    try:
        return agent.ask(q)
    except Exception as e:
        raise HTTPException(502, f"LLM call failed: {e}")


@app.post("/api/ask/stream")
def ask_stream(body: Ask):
    """Same answer as /api/ask, as NDJSON: progress events while the agent works
    (thinking, tool_start, tool_done), then one `answer` or `error` event."""
    q = _question(body)
    events: queue.Queue = queue.Queue()

    def work():
        try:
            events.put({"type": "answer", **agent.ask(q, on_event=events.put)})
        except Exception as e:
            events.put({"type": "error", "detail": f"LLM call failed: {e}"})

    threading.Thread(target=work, daemon=True).start()

    def lines():
        while True:
            try:
                ev = events.get(timeout=15)
            except queue.Empty:
                yield b"\n"  # keep-alive through proxies
                continue
            yield (json.dumps(ev, default=str) + "\n").encode()
            if ev["type"] in ("answer", "error"):
                return

    return StreamingResponse(lines(), media_type="application/x-ndjson",
                             headers={"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"})


_dist = config.ROOT / "web" / "dist"
if _dist.exists():  # production: serve the built dashboard from the same origin
    app.mount("/", StaticFiles(directory=_dist, html=True), name="web")
