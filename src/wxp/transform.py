"""Bronze -> silver -> gold.

Silver
  silver.ingest_log           one row per bronze file processed (makes reruns no-ops)
  silver.reanalysis_hist      every reanalysis value ever received, with status
                              (preliminary|final) and the bronze file it came from
  silver.reanalysis_current   view: per (cell, hour) final beats preliminary,
                              then the most recently fetched wins
  silver.forecast_hourly      PK (model, run_time, grid_id, valid_time); a late
                              run simply fills its own key and never touches
                              newer runs
  silver.dq_issue             data-quality findings (range, nulls, snapped coords)

Gold
  gold.region_actual_hourly   area/land weighted region values + trust columns
  gold.region_forecast_hourly every run x region x valid hour (lead in hours)
  gold.forecast_as_of(ts)     macro: latest run that was *available* at ts
  gold.forecast_verification  forecast vs actual error by region, variable, lead day
"""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from . import config, geo, lake

log = logging.getLogger(__name__)
V = config.VARS
# A 00 UTC ECMWF run is usable ~8 h later: its open-data files appeared on the public mirror
# at 07:34 UTC (2026-11-25), plus margin. Used for every "what was known at time X" query.
RUN_AVAILABLE_AFTER_H = 8
# Height correction: standard-atmosphere lapse rate for temperature; a typical dewpoint lapse rate.
LAPSE_T = 0.0065  # K per m
LAPSE_TD = 0.0020  # K per m
# Open-Meteo's own default downscaling (verified: t and td shift by 6.5 K/km x height difference).
OM_LAPSE = 0.0065
MODEL_GRID = {"era5": "g025", "ecmwf_ifs025": "g025", "ecmwf_ifs": "g010"}
# Forecast hours where a variable is undefined by construction (Open-Meteo ECMWF IFS).
EXPECTED_NULL_LEAD = {"precip_mm": 0, "ghi_wm2": 1}
# Share of a region's area that must have data for a gold value to be published.
MIN_COVERAGE = 0.9
TOTAL_W = "SELECT region_id, grid, sum(w_area) AS total_w FROM silver.region_cell_weight GROUP BY 1, 2"


def init(con) -> None:
    con.execute("CREATE SCHEMA IF NOT EXISTS silver; CREATE SCHEMA IF NOT EXISTS gold;")
    cols = ", ".join(f"{v} DOUBLE" for v in V)
    con.execute(
        """CREATE TABLE IF NOT EXISTS silver.ingest_log(
            bronze_path VARCHAR PRIMARY KEY, source VARCHAR, rows BIGINT,
            ingested_at TIMESTAMP, note VARCHAR)"""
    )
    con.execute(
        f"""CREATE TABLE IF NOT EXISTS silver.reanalysis_hist(
            grid_id BIGINT, valid_time TIMESTAMP, {cols}, cell_elev_m DOUBLE,
            model VARCHAR, status VARCHAR, fetched_at TIMESTAMP, bronze_path VARCHAR,
            PRIMARY KEY (grid_id, valid_time, bronze_path))"""
    )
    con.execute(
        f"""CREATE TABLE IF NOT EXISTS silver.forecast_hourly(
            model VARCHAR, run_time TIMESTAMP, grid_id BIGINT, valid_time TIMESTAMP,
            lead_h INTEGER, {cols}, cell_elev_m DOUBLE, fetched_at TIMESTAMP, bronze_path VARCHAR,
            PRIMARY KEY (model, run_time, grid_id, valid_time))"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS silver.cell_elevation(
            grid_id BIGINT, model VARCHAR, elev_m DOUBLE, PRIMARY KEY (grid_id, model))"""
    )
    con.execute(
        f"""CREATE TABLE IF NOT EXISTS silver.station_series(
            kind VARCHAR, model VARCHAR, run_time TIMESTAMP, station_id VARCHAR, valid_time TIMESTAMP,
            lead_h INTEGER, {cols}, cell_elev_m DOUBLE, fetched_at TIMESTAMP, bronze_path VARCHAR,
            PRIMARY KEY (kind, model, run_time, station_id, valid_time))"""
    )
    con.execute(
        """CREATE TABLE IF NOT EXISTS silver.dq_issue(
            bronze_path VARCHAR, check_name VARCHAR, detail VARCHAR, n BIGINT, found_at TIMESTAMP)"""
    )
    con.execute(
        """CREATE OR REPLACE VIEW silver.reanalysis_current AS
           SELECT * EXCLUDE (rk) FROM (
             SELECT *, row_number() OVER (
               PARTITION BY grid_id, valid_time
               ORDER BY CASE status WHEN 'final' THEN 0 ELSE 1 END, fetched_at DESC, bronze_path DESC) AS rk
             FROM silver.reanalysis_hist) WHERE rk = 1"""
    )


# --------------------------------------------------------------------------- parse
def _parse_om(path: Path, meta: dict, res: float = config.GRID_RES, by_point: bool = False) -> pd.DataFrame:
    body = json.loads(path.read_bytes())
    if isinstance(body, dict):
        body = [body]
    req = meta["points"]
    if len(body) != len(req):
        raise ValueError(f"{path}: {len(body)} locations returned for {len(req)} requested")
    frames = []
    for (rlat, rlon), loc in zip(req, body):
        h = loc["hourly"]
        df = pd.DataFrame({config.VAR_MAP[k]: h.get(k) for k in config.OM_VARS})
        df["valid_time"] = pd.to_datetime(h["time"])
        # station files: two stations can share a grid cell, so key them by requested point
        df["grid_id"] = len(frames) if by_point else geo.grid_id(rlat, rlon, res)
        df["om_elev_m"] = loc.get("elevation")
        df["req_lat"], df["req_lon"] = rlat, rlon
        df["snap_km"] = (((loc["latitude"] - rlat) ** 2 + (loc["longitude"] - rlon) ** 2) ** 0.5) * 111
        frames.append(df)
    return pd.concat(frames, ignore_index=True)


def _dq(con, df: pd.DataFrame, path: str, lead0: bool = False) -> pd.DataFrame:
    now = lake.utcnow().replace(tzinfo=None)
    issues = []
    for v, (lo, hi) in config.VALID_RANGE.items():
        if v in ("precip_mm", "ghi_wm2"):
            # De-accumulating "since run start" fields leaves tiny negatives (e.g. -0.03 mm):
            # numerical noise, physically zero.
            tiny = df[v].between(-0.5, 0, inclusive="left")
            if tiny.any():
                issues.append((path, "clipped_small_negative", v, int(tiny.sum()), now))
                df.loc[tiny, v] = 0.0
        bad = df[v].notna() & ((df[v] < lo) | (df[v] > hi))
        if bad.any():
            issues.append((path, "out_of_range", v, int(bad.sum()), now))
            df.loc[bad, v] = None  # never let an impossible value reach gold
        nulls = df[v].isna()
        if lead0 and v in EXPECTED_NULL_LEAD:
            # undefined by construction at the start of a run (no interval to accumulate over)
            nulls &= df["lead_h"] > EXPECTED_NULL_LEAD[v]
        if nulls.any():
            issues.append((path, "null", v, int(nulls.sum()), now))
    snapped = df.snap_km > 20
    if snapped.any():
        issues.append((path, "snapped_coordinate", ">20 km from requested node", int(snapped.groupby(df.grid_id).any().sum()), now))
    dups = df.duplicated(["grid_id", "valid_time"]).sum()
    if dups:
        issues.append((path, "duplicate_key", "grid_id,valid_time", int(dups), now))
        df = df.drop_duplicates(["grid_id", "valid_time"], keep="last")
    if issues:
        con.executemany("INSERT INTO silver.dq_issue VALUES (?,?,?,?,?)", issues)
    return df


def _status(valid_time: pd.Series, fetched_at: datetime, override: str | None) -> pd.Series:
    if override:
        return pd.Series(override, index=valid_time.index)
    age = pd.Timestamp(fetched_at.replace(tzinfo=None)) - valid_time
    return (age > pd.Timedelta(days=config.ERA5_FINAL_AFTER_DAYS)).map({True: "final", False: "preliminary"})


# --------------------------------------------------------------------------- silver
def _model_of(m: dict) -> str:
    return m.get("model") or (config.REANALYSIS_MODEL if m["source"] == "om_era5" else config.FORECAST_MODEL)


def refresh_cell_elevation(con) -> int:
    """Model orography height per (cell, model), read from responses requested with elevation=nan."""
    rows = []
    for m in lake.manifest():
        if m["source"] not in ("om_era5", "om_fcst") or m.get("elevation_mode") != "cell":
            continue
        if not m["key"].startswith(("cellelev", "fine")):
            continue
        res = geo.FINE_RES if m["key"].startswith("fine") else config.GRID_RES
        body = json.loads((config.BRONZE / m["path"]).read_bytes())
        body = body if isinstance(body, list) else [body]
        for (rlat, rlon), loc in zip(m["points"], body):
            rows.append((geo.grid_id(rlat, rlon, res), _model_of(m), loc.get("elevation")))
    if rows:
        df = pd.DataFrame(rows, columns=["grid_id", "model", "elev_m"]).drop_duplicates(["grid_id", "model"])
        con.execute("INSERT OR REPLACE INTO silver.cell_elevation SELECT * FROM df")
    return len(rows)


def _undo_om_downscaling(con, df: pd.DataFrame, model: str, path: str) -> pd.DataFrame:
    """Legacy files were fetched with Open-Meteo's default 90 m-DEM downscaling. Reverse it:
    value_cell = value - 6.5 K/km x (cell height - DEM height used)."""
    ce = con.execute("SELECT grid_id, elev_m AS cell_elev_m FROM silver.cell_elevation WHERE model = ?", [model]).df()
    df = df.merge(ce, on="grid_id", how="left")
    known = df.cell_elev_m.notna() & df.om_elev_m.notna()
    shift = OM_LAPSE * (df.cell_elev_m - df.om_elev_m)
    for v in ("t2m_c", "d2m_c"):
        df.loc[known, v] = df.loc[known, v] - shift[known]
    if (~known).any():
        con.execute("INSERT INTO silver.dq_issue VALUES (?,?,?,?,?)",
                    [path, "height_adjust_not_reversed", "no cell height for some cells", int((~known).sum()),
                     lake.utcnow().replace(tzinfo=None)])
    return df


def ingest(only: set[str] | None = None, exclude: set[str] | None = None,
           tags=("grid", "mcp", "fine", "stations", "cellelev")) -> dict:
    """Load every not-yet-ingested bronze file. `only`/`exclude` (substrings of the
    bronze path) let the demo replay files in a chosen arrival order."""
    con = lake.connect()
    init(con)
    refresh_cell_elevation(con)
    done = {r[0] for r in con.execute("SELECT bronze_path FROM silver.ingest_log").fetchall()}
    stats = {"files": 0, "rows": 0, "skipped": 0}
    man = lake.manifest()
    newest = {}  # (source, key) -> path of the latest delivery
    for m in man:
        newest[(m["source"], m["key"])] = m["path"]
    station_at = None
    for m in man:
        p = m["path"]
        if m["source"] not in ("om_era5", "om_fcst") or not m["key"].startswith(tags):
            continue
        if (only and not any(s in p for s in only)) or (exclude and any(s in p for s in exclude)):
            continue
        if p in done:
            stats["skipped"] += 1
            continue
        if m["key"].startswith("cellelev"):  # only used for cell heights
            con.execute("INSERT OR REPLACE INTO silver.ingest_log VALUES (?,?,?,?,?)",
                        [p, m["source"], 0, lake.utcnow().replace(tzinfo=None), "cell heights only"])
            continue
        fetched = datetime.fromisoformat(m["fetched_at"])
        model = _model_of(m)
        res = geo.FINE_RES if m["key"].startswith("fine") else config.GRID_RES
        try:
            df = _parse_om(config.BRONZE / p, m, res, by_point=m["key"].startswith("stations"))
        except Exception as e:
            if newest[(m["source"], m["key"])] != p:
                # A later delivery of the same key exists: this bad file is superseded.
                con.execute("INSERT OR REPLACE INTO silver.ingest_log VALUES (?,?,?,?,?)",
                            [p, m["source"], 0, lake.utcnow().replace(tzinfo=None), f"superseded bad file: {e}"[:200]])
                continue
            # Bad file: record it, leave it out of ingest_log so a rerun retries it,
            # and carry on with the rest.
            con.execute("INSERT INTO silver.dq_issue VALUES (?,?,?,?,?)",
                        [p, "parse_error", str(e)[:300], 1, lake.utcnow().replace(tzinfo=None)])
            log.error("could not parse %s: %s", p, e)
            stats["errors"] = stats.get("errors", 0) + 1
            continue
        if m.get("elevation_mode") == "cell":
            df["cell_elev_m"] = df.om_elev_m  # the response height IS the model cell height
        else:
            df = _undo_om_downscaling(con, df, model, p)
        cols = ["grid_id", "valid_time", *V, "cell_elev_m"]
        is_fc = m["source"] == "om_fcst"
        if is_fc:
            run = pd.Timestamp(m["run"]).tz_localize(None) if pd.Timestamp(m["run"]).tzinfo else pd.Timestamp(m["run"])
            df["lead_h"] = ((df.valid_time - run) / pd.Timedelta(hours=1)).astype(int)
        df = _dq(con, df, p, lead0=is_fc)
        df["fetched_at"] = fetched.replace(tzinfo=None)
        df["bronze_path"] = p
        df["model"] = model
        if m["key"].startswith("stations"):
            if station_at is None:
                from . import obs
                st = obs.stations(con)
                station_at = {(round(a, 4), round(b, 4)): sid for sid, a, b in zip(st.station_id, st.lat, st.lon)}
            df["station_id"] = [station_at.get((round(a, 4), round(b, 4))) for a, b in zip(df.req_lat, df.req_lon)]
            df["kind"] = "forecast" if is_fc else "reanalysis"
            df["run_time"] = run if is_fc else pd.Timestamp("1970-01-01")
            if not is_fc:
                df["lead_h"] = 0
            out = df[["kind", "model", "run_time", "station_id", "valid_time", "lead_h", *V, "cell_elev_m", "fetched_at", "bronze_path"]]
            con.execute("INSERT OR REPLACE INTO silver.station_series SELECT * FROM out")
        elif not is_fc:
            df["status"] = _status(df.valid_time, fetched, m.get("status"))
            out = df[[*cols, "model", "status", "fetched_at", "bronze_path"]]
            con.execute("INSERT OR REPLACE INTO silver.reanalysis_hist SELECT * FROM out")
        else:
            df["run_time"] = run
            out = df[["model", "run_time", "grid_id", "valid_time", "lead_h", *V, "cell_elev_m", "fetched_at", "bronze_path"]]
            # Re-delivery of the same run replaces it; other runs are untouched.
            con.execute("INSERT OR REPLACE INTO silver.forecast_hourly SELECT * FROM out")
        con.execute(
            "INSERT OR REPLACE INTO silver.ingest_log VALUES (?,?,?,?,?)",
            [p, m["source"], len(out), lake.utcnow().replace(tzinfo=None), m.get("note")],
        )
        stats["files"] += 1
        stats["rows"] += len(out)
    con.close()
    return stats


# --------------------------------------------------------------------------- gold
def _agg_exprs(src: str) -> str:
    """Weighted means per region-hour. Temperature and dewpoint are first moved from the model
    cell's height to the mean terrain height of the region x cell overlap (h_terrain_m);
    humidity is then recomputed from the corrected pair (Magnus), not averaged."""
    parts = []
    for v in V:
        if v == "rh2m_pct":
            continue
        w = "CASE WHEN q.land_fallback THEN w.w_area ELSE w.w_land END" if v in config.LAND_WEIGHTED_VARS else "w.w_area"
        dz = f"coalesce(w.h_terrain_m - {src}.cell_elev_m, 0)"
        x = {"t2m_c": f"({src}.t2m_c - {LAPSE_T} * {dz})", "d2m_c": f"({src}.d2m_c - {LAPSE_TD} * {dz})"}.get(v, f"{src}.{v}")
        parts.append(f"sum({w} * {x}) / nullif(sum(CASE WHEN {x} IS NOT NULL THEN {w} END), 0) AS {v}")
    wl = "CASE WHEN q.land_fallback THEN w.w_area ELSE w.w_land END"
    parts.append(f"sum({wl} * {src}.t2m_c) / nullif(sum(CASE WHEN {src}.t2m_c IS NOT NULL THEN {wl} END), 0) AS t2m_c_cell")
    parts.append(f"sum({wl} * w.h_terrain_m) / nullif(sum({wl}), 0) AS terrain_m")
    # population-weighted temperature and dewpoint (what the people of the region experienced)
    dz = f"coalesce(w.h_terrain_m - {src}.cell_elev_m, 0)"
    for v, lapse in (("t2m_c", LAPSE_T), ("d2m_c", LAPSE_TD)):
        x = f"({src}.{v} - {lapse} * {dz})"
        parts.append(f"sum(w.pop * {x}) / nullif(sum(CASE WHEN {x} IS NOT NULL THEN w.pop END), 0) AS {v}_pop")
    return ",\n  ".join(parts)


# "Accurate" for the percentage-of-hours score: a forecast within this distance of ERA5.
# Percentage error is meaningless for temperature (0 C) or rain (0 mm), so the score is a hit
# rate within a tolerance a user would call "right", per variable.
HIT_TOL = {"t2m_c": 2.0, "d2m_c": 2.0, "rh2m_pct": 10.0, "ws10_ms": 2.0, "ws100_ms": 2.0, "precip_mm": 1.0,
           "cloud_pct": 25.0, "ghi_wm2": 100.0}

RH_FROM_T_TD = ("least(100, 100 * exp(17.625 * d2m_c / (243.04 + d2m_c) - 17.625 * t2m_c / (243.04 + t2m_c)))"
                " AS rh2m_pct")
RH_POP = ("least(100, 100 * exp(17.625 * d2m_c_pop / (243.04 + d2m_c_pop) - 17.625 * t2m_c_pop / (243.04 + t2m_c_pop)))"
          " AS rh2m_pct_pop")


def build_gold() -> dict:
    con = lake.connect()
    init(con)
    q = "silver.region"
    con.execute(
        f"""CREATE OR REPLACE TABLE gold.region_actual_hourly AS
        SELECT *, {RH_FROM_T_TD}, {RH_POP} FROM (
        SELECT w.region_id, any_value(q.name) AS region_name, any_value(q.region_type) AS region_type,
          any_value(q.state) AS state, r.valid_time AS valid_time_utc,
          r.valid_time + INTERVAL 330 MINUTE AS valid_time_ist,
          {_agg_exprs('r')},
          -- trust columns
          CASE WHEN bool_or(r.status = 'preliminary') THEN 'preliminary' ELSE 'final' END AS status,
          sum(w.w_area) FILTER (WHERE r.t2m_c IS NOT NULL) / any_value(tw.total_w) AS coverage,
          any_value(q.n_eff_cells) AS n_eff_cells, any_value(q.confidence) AS confidence,
          any_value(q.land_fallback) AS land_fallback, any_value(q.boundary_version) AS boundary_version,
          'open-meteo/' || any_value(r.model) AS source
        FROM silver.region_cell_weight w
        JOIN {q} q USING (region_id)
        JOIN ({TOTAL_W}) tw USING (region_id, grid)
        JOIN silver.reanalysis_current r USING (grid_id)
        GROUP BY w.region_id, r.valid_time
        -- cells with data must cover most of the region, else the value is not the region's
        HAVING sum(w.w_area) FILTER (WHERE r.t2m_c IS NOT NULL) / any_value(tw.total_w) >= {MIN_COVERAGE})"""
    )
    con.execute(
        f"""CREATE OR REPLACE TABLE gold.region_forecast_hourly AS
        SELECT *, {RH_FROM_T_TD}, {RH_POP} FROM (
        SELECT w.region_id, any_value(q.name) AS region_name, f.model, f.run_time, f.valid_time AS valid_time_utc,
          f.lead_h, f.run_time + INTERVAL {RUN_AVAILABLE_AFTER_H} HOUR AS available_at,
          {_agg_exprs('f')},
          any_value(q.confidence) AS confidence,
          sum(w.w_area) FILTER (WHERE f.t2m_c IS NOT NULL) / any_value(tw.total_w) AS coverage
        FROM silver.region_cell_weight w
        JOIN {q} q USING (region_id)
        JOIN ({TOTAL_W}) tw USING (region_id, grid)
        JOIN silver.forecast_hourly f USING (grid_id)
        GROUP BY w.region_id, f.model, f.run_time, f.valid_time, f.lead_h
        HAVING sum(w.w_area) FILTER (WHERE f.t2m_c IS NOT NULL) / any_value(tw.total_w) >= {MIN_COVERAGE})"""
    )
    # Point-in-time: what was the best forecast for each hour as known at `ts`?
    con.execute(
        """CREATE OR REPLACE MACRO gold.forecast_as_of(ts) AS TABLE
           SELECT * FROM gold.region_forecast_hourly
           WHERE available_at <= ts
           QUALIFY row_number() OVER (PARTITION BY region_id, model, valid_time_utc ORDER BY run_time DESC) = 1"""
    )
    # one model (ECMWF 28 km, the one every region has), so states compare like for like
    unp = " UNION ALL ".join(
        f"SELECT f.region_id, f.region_name, '{v}' AS variable, f.lead_h, f.{v} AS fc, a.{v} AS ac, {HIT_TOL[v]} AS tol "
        f"FROM gold.region_forecast_hourly f "
        f"JOIN gold.region_actual_hourly a ON a.region_id=f.region_id AND a.valid_time_utc=f.valid_time_utc "
        f"WHERE f.model = '{config.FORECAST_MODEL}'"
        for v in V
    )
    con.execute(
        f"""CREATE OR REPLACE TABLE gold.forecast_verification AS
        SELECT region_id, region_name, variable, (lead_h - 1) // 24 + 1 AS lead_day, count(*) AS n,
          avg(fc - ac) AS bias, avg(abs(fc - ac)) AS mae, sqrt(avg((fc - ac) ^ 2)) AS rmse,
          any_value(tol) AS tol, 100 * avg(CASE WHEN abs(fc - ac) <= tol THEN 1 ELSE 0 END) AS pct_within
        FROM ({unp}) WHERE fc IS NOT NULL AND ac IS NOT NULL AND lead_h > 0
        GROUP BY ALL"""
    )
    out = {
        t: con.execute(f"SELECT count(*) FROM gold.{t}").fetchone()[0]
        for t in ("region_actual_hourly", "region_forecast_hourly", "forecast_verification")
    }
    config.GOLD_EXPORT.mkdir(parents=True, exist_ok=True)
    for t in ("region_actual_hourly", "region_forecast_hourly", "forecast_verification"):
        con.execute(f"COPY gold.{t} TO '{config.GOLD_EXPORT / (t + '.parquet')}' (FORMAT parquet)")
    con.close()
    return out


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(ingest(tags=("grid",)), build_gold())
