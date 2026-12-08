"""Surface observations (airport METAR via Iowa Environmental Mesonet) for verification and
station-based forecast correction.

Bronze: one CSV per station and period, exactly as served.
Silver: silver.station (id, name, lat, lon, elevation, state) and silver.obs_hourly
        (station, valid_time UTC, t2m_c, d2m_c, ws10_ms) - one value per station-hour,
        taken from the report closest to the top of the hour (within 20 min).
QC: plausible ranges, dewpoint <= temperature + 0.5, duplicate reports dropped.
"""
from __future__ import annotations

import io
import json
import logging
import time
from datetime import date

import numpy as np
import pandas as pd
import requests

from . import config, lake

log = logging.getLogger(__name__)
IEM = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
NETWORK = config.BRONZE / "obs" / "IN__ASOS.geojson"


def stations(con=None) -> pd.DataFrame:
    """Airport stations inside (or within ~15 km of) the states in scope."""
    from shapely import wkt
    from shapely.geometry import Point

    d = json.loads(NETWORK.read_text())
    own = con is None
    con = con or lake.connect(read_only=True)
    st = con.execute("SELECT name, geometry_wkt FROM silver.region WHERE region_type = 'state'").df()
    if own:
        con.close()
    polys = {r.name: wkt.loads(r.geometry_wkt) for r in st.itertuples()}
    rows = {}
    for f in d["features"]:
        p = f["properties"]
        lon, lat = f["geometry"]["coordinates"]
        for name, g in polys.items():
            if g.contains(Point(lon, lat)) or g.buffer(0.15).contains(Point(lon, lat)):
                sid = p["sid"]
                if sid not in rows or g.contains(Point(lon, lat)):
                    rows[sid] = {"station_id": sid, "name": p["sname"], "state": name, "lat": lat, "lon": lon,
                                 "elevation_m": float(p["elevation"]) if p.get("elevation") is not None else np.nan}
    return pd.DataFrame(rows.values()).sort_values("station_id").reset_index(drop=True)


def fetch(start: date, end: date, ids: list[str] | None = None) -> dict:
    ids = ids or stations().station_id.tolist()
    have = {m["key"] for m in lake.manifest() if m["source"] == "metar"}
    got, failed = 0, []
    for sid in ids:
        key = f"{sid}/{start}_{end}"
        if key in have:
            continue
        params = {"station": sid, "data": ["tmpc", "dwpc", "sknt"], "year1": start.year, "month1": start.month,
                  "day1": start.day, "year2": end.year, "month2": end.month, "day2": end.day, "tz": "Etc/UTC",
                  "format": "onlycomma", "missing": "empty", "latlon": "no", "report_type": [3, 4]}
        for attempt in range(5):  # the service drops requests under load; back off and retry
            try:
                r = requests.get(IEM, params=params, timeout=120)
                if r.status_code == 200 and r.text.startswith("station"):
                    lake.land("metar", key, r.content, "csv", {"url": IEM, "params": params, "station": sid})
                    got += 1
                    break
            except requests.RequestException as e:
                log.warning("metar %s: %s", sid, e)
            time.sleep(5 * (attempt + 1))
        else:
            failed.append(key)
        time.sleep(2)
    return {"downloaded": got, "failed": failed}


def ingest() -> dict:
    st = stations()
    frames = []
    for m in lake.manifest():
        if m["source"] != "metar":
            continue
        df = pd.read_csv(io.BytesIO((config.BRONZE / m["path"]).read_bytes()))
        if df.empty:
            continue
        frames.append(df)
    raw = pd.concat(frames, ignore_index=True)
    raw["valid"] = pd.to_datetime(raw["valid"])
    raw = raw.drop_duplicates(["station", "valid"])
    for c in ("tmpc", "dwpc", "sknt"):
        raw[c] = pd.to_numeric(raw[c], errors="coerce")
    # QC
    raw.loc[~raw.tmpc.between(-10, 50), "tmpc"] = np.nan
    raw.loc[~raw.dwpc.between(-30, 35) | (raw.dwpc > raw.tmpc + 0.5), "dwpc"] = np.nan
    raw.loc[~raw.sknt.between(0, 80), "sknt"] = np.nan
    # nearest report to each top of hour, within 20 minutes
    raw["hour"] = raw.valid.dt.round("h")
    raw["off"] = (raw.valid - raw.hour).abs()
    raw = raw[raw.off <= pd.Timedelta(minutes=20)].sort_values("off").drop_duplicates(["station", "hour"])
    obs = pd.DataFrame({"station_id": raw.station, "valid_time": raw.hour, "t2m_c": raw.tmpc, "d2m_c": raw.dwpc,
                        "ws10_ms": raw.sknt * 0.514444})
    con = lake.connect()
    con.execute("CREATE SCHEMA IF NOT EXISTS silver")
    con.execute("CREATE OR REPLACE TABLE silver.station AS SELECT * FROM st")
    con.execute("CREATE OR REPLACE TABLE silver.obs_hourly AS SELECT * FROM obs ORDER BY station_id, valid_time")
    n = con.execute("SELECT count(*), count(DISTINCT station_id) FROM silver.obs_hourly").fetchone()
    con.close()
    return {"stations": len(st), "obs_rows": n[0], "stations_with_obs": n[1]}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(fetch(date(2026, 9, 1), date(2026, 12, 2)))
    print(ingest())
