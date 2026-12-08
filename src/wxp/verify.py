"""Verification against airport observations, and a station-trained forecast correction (MOS).

Every model value is first moved from its model cell's height to the station's height
(6.5 K/km for temperature, 2 K/km for dewpoint), so models with different orography are
compared on equal terms.

Outputs
  gold.station_verification   model x lead day x variable: n, bias, MAE (fair common sample)
  gold.mos_evaluation         raw vs height-corrected vs MOS, by evaluation design
  gold.region_forecast_mos    MOS-corrected 2 m temperature for every IFS 0.25 region forecast
"""
from __future__ import annotations

import glob
import io
import json
import logging

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.model_selection import GroupKFold

from . import config, lake, transform

log = logging.getLogger(__name__)
LT, LTD = transform.LAPSE_T, transform.LAPSE_TD
STUDY_RUNS = (pd.Timestamp("2026-11-21"), pd.Timestamp("2026-11-30"))
GC_RUNS = (pd.Timestamp("2026-11-21"), pd.Timestamp("2026-11-27"))


# ------------------------------------------------------------------ GraphCast into the lake
def land_graphcast(out_dir: str, grib_with_orography: str) -> int:
    """Copy GraphCast NetCDF outputs into bronze, plus the model's 1-degree orography
    (the geopotential_at_surface it was given = ECMWF IFS orography subsampled to 1 degree)."""
    import eccodes

    with open(grib_with_orography, "rb") as f:
        while (gid := eccodes.codes_grib_new_from_file(f)) is not None:
            if eccodes.codes_get(gid, "shortName") == "z" and eccodes.codes_get(gid, "typeOfLevel") == "surface":
                nj, ni = eccodes.codes_get(gid, "Nj"), eccodes.codes_get(gid, "Ni")
                z = eccodes.codes_get_values(gid).reshape(nj, ni)
            eccodes.codes_release(gid)
    a = np.roll(z, z.shape[1] // 2, axis=1)[::-1, :][::4, ::4] / 9.80665  # lat -90..90, lon 0..359, 1 deg
    lat = np.arange(-90, 91, 1.0)
    lon = np.arange(0, 360, 1.0)
    sel = (lat >= 5) & (lat <= 33)
    selo = (lon >= 66) & (lon <= 90)
    oro = pd.DataFrame([(la, lo, a[i, j]) for i, la in enumerate(lat) if sel[i] for j, lo in enumerate(lon) if selo[j]],
                       columns=["lat", "lon", "elev_m"])
    lake.land("graphcast", "small/orography_1deg", oro.to_csv(index=False).encode(), "csv",
              {"model": "graphcast_small", "note": "IFS orography subsampled to 1 deg (model input)"})
    n = 0
    for f in sorted(glob.glob(f"{out_dir}/graphcast_small_*.nc")):
        init = f.rsplit("_", 1)[-1][:10]
        lake.land("graphcast", f"small/run={init}", open(f, "rb").read(), "nc",
                  {"model": "graphcast_small", "init": init, "producer": "run_graphcast.py (ECMWF open-data ICs)"})
        n += 1
    return n


def _graphcast_at_stations(st: pd.DataFrame) -> pd.DataFrame:
    import xarray as xr

    man = [m for m in lake.manifest() if m["source"] == "graphcast"]
    oro_m = next((m for m in man if m["key"].endswith("orography_1deg")), None)
    if oro_m is None:
        return pd.DataFrame()
    oro = pd.read_csv(config.BRONZE / oro_m["path"]).set_index(["lat", "lon"]).elev_m
    rows = []
    latest = {m["key"]: m for m in man if "run=" in m["key"]}  # a re-landed run counts once
    for m in latest.values():
        d = xr.load_dataset(config.BRONZE / m["path"])
        init = pd.Timestamp(d.attrs["init"])
        for s in st.itertuples():
            la0, lo0 = np.floor(s.lat), np.floor(s.lon)
            fy, fx = s.lat - la0, s.lon - lo0
            w = {(la0, lo0): (1 - fy) * (1 - fx), (la0, lo0 + 1): (1 - fy) * fx, (la0 + 1, lo0): fy * (1 - fx), (la0 + 1, lo0 + 1): fy * fx}
            elev = sum(oro[k] * v for k, v in w.items())
            for i, vt in enumerate(pd.to_datetime(d.valid_time.values)):
                t = sum(float(d["2m_temperature"].sel(lat=k[0], lon=k[1]).values[i]) * v for k, v in w.items()) - 273.15
                u = sum(float(d["10m_u_component_of_wind"].sel(lat=k[0], lon=k[1]).values[i]) * v for k, v in w.items())
                vv = sum(float(d["10m_v_component_of_wind"].sel(lat=k[0], lon=k[1]).values[i]) * v for k, v in w.items())
                rows.append({"model": "graphcast_small", "run_time": init, "station_id": s.station_id, "valid_time": vt,
                             "lead_h": int((vt - init) / pd.Timedelta("1h")), "t2m_c": t, "d2m_c": np.nan,
                             "ws10_ms": float(np.hypot(u, vv)), "cell_elev_m": elev})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ assembling station pairs
def _coast_km(points: pd.DataFrame) -> np.ndarray:
    import geopandas as gpd
    from shapely.geometry import box

    land = gpd.read_file(config.BRONZE / "landmask" / "ne_10m_land" / "ne_10m_land.shp")
    land = land[land.intersects(box(65, 5, 92, 35))]
    coast = gpd.GeoSeries([land.union_all().boundary], crs="EPSG:4326").to_crs(config.EQUAL_AREA_CRS).iloc[0]
    pts = gpd.GeoSeries(gpd.points_from_xy(points.lon, points.lat), crs="EPSG:4326").to_crs(config.EQUAL_AREA_CRS)
    return np.array([coast.distance(p) / 1000 for p in pts])


def pairs() -> pd.DataFrame:
    """Every model value at every station, height-corrected, joined to the observation."""
    con = lake.connect(read_only=True)
    st = con.execute("SELECT * FROM silver.station").df()
    obs = con.execute("SELECT * FROM silver.obs_hourly").df()
    ser = con.execute("""SELECT kind, model, run_time, station_id, valid_time, lead_h, t2m_c, d2m_c, ws10_ms,
                                cloud_pct, ghi_wm2, precip_mm, cell_elev_m FROM silver.station_series""").df()
    con.close()
    gc = _graphcast_at_stations(st)
    if not gc.empty:
        gc["kind"] = "forecast"
        ser = pd.concat([ser, gc], ignore_index=True)
    ser = ser.merge(st[["station_id", "elevation_m", "lat", "lon"]], on="station_id")
    dz = ser.elevation_m - ser.cell_elev_m
    ser["t2m_raw"] = ser.t2m_c
    ser["t2m_hc"] = ser.t2m_c - LT * dz.fillna(0)
    ser["d2m_hc"] = ser.d2m_c - LTD * dz.fillna(0)
    ser["dz_m"] = dz
    df = ser.merge(obs.rename(columns={"t2m_c": "obs_t2m", "d2m_c": "obs_d2m", "ws10_ms": "obs_ws10"}),
                   on=["station_id", "valid_time"], how="inner")
    coast = dict(zip(st.station_id, _coast_km(st)))
    df["coast_km"] = df.station_id.map(coast)
    return df


def _score(g: pd.DataFrame, f: str, o: str) -> dict:
    e = (g[f] - g[o]).dropna()
    return {"n": len(e), "bias": e.mean(), "mae": e.abs().mean()}


# ------------------------------------------------------------------ fair multi-model comparison
def compare(df: pd.DataFrame, runs=GC_RUNS, models: list[str] | None = None) -> pd.DataFrame:
    f = df[(df.kind == "forecast") & df.run_time.between(*runs) & (df.valid_time.dt.hour % 6 == 0)
           & (df.lead_h > 0) & (df.lead_h <= 96)].copy()
    if models:
        f = f[f.model.isin(models)]
    # keep only (station, run, valid) cells every model has -> a truly common sample
    key = ["station_id", "run_time", "valid_time"]
    common = f.groupby(key).model.nunique()
    nmod = f.model.nunique()
    f = f.set_index(key).loc[common[common == nmod].index].reset_index()
    f["lead_day"] = (f.lead_h - 1) // 24 + 1
    rows = []
    for (m, ld), g in f.groupby(["model", "lead_day"]):
        rows.append({"model": m, "lead_day": ld, "variable": "t2m (height-corrected)", **_score(g, "t2m_hc", "obs_t2m")})
        rows.append({"model": m, "lead_day": ld, "variable": "t2m (raw cell)", **_score(g, "t2m_raw", "obs_t2m")})
        rows.append({"model": m, "lead_day": ld, "variable": "ws10", **_score(g, "ws10_ms", "obs_ws10")})
    era = df[(df.kind == "reanalysis") & df.valid_time.isin(f.valid_time.unique())]
    era = era[era.station_id.isin(f.station_id.unique())]
    rows.append({"model": "era5", "lead_day": 0, "variable": "t2m (height-corrected)", **_score(era, "t2m_hc", "obs_t2m")})
    rows.append({"model": "era5", "lead_day": 0, "variable": "t2m (raw cell)", **_score(era, "t2m_raw", "obs_t2m")})
    rows.append({"model": "era5", "lead_day": 0, "variable": "ws10", **_score(era, "ws10_ms", "obs_ws10")})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ MOS
FEATS = ["t2m_hc", "d2m_hc", "ws10_ms", "cloud_pct", "ghi_wm2", "hour_sin", "hour_cos", "lead_h", "coast_km"]


def _feats(df: pd.DataFrame) -> pd.DataFrame:
    h = (df.valid_time.dt.hour + 5.5) % 24  # IST hour: the diurnal error shape is local
    df = df.assign(hour_sin=np.sin(2 * np.pi * h / 24), hour_cos=np.cos(2 * np.pi * h / 24))
    return df


def _gbm():
    return HistGradientBoostingRegressor(loss="absolute_error", max_iter=300, learning_rate=0.05,
                                         max_leaf_nodes=15, min_samples_leaf=60, l2_regularization=1.0, random_state=0)


def recent_bias(d: pd.DataFrame, days: int = 7) -> pd.Series:
    """For each forecast row: the station's mean error (obs - height-corrected forecast) over the
    `days` before the run was issued, from forecasts whose valid time had already passed (so
    the observation existed at issue time). The classic adaptive bias correction."""
    hist = d[["station_id", "valid_time", "err"]].groupby(["station_id", "valid_time"], as_index=False).err.mean()
    hist = hist.sort_values("valid_time")
    out = []
    for sid, h in hist.groupby("station_id"):
        r = h.set_index("valid_time").err.rolling(f"{days}D", min_periods=24).mean().rename("rb").reset_index()
        r["valid_time"] = r.valid_time.astype("datetime64[ns]")
        q = d.loc[d.station_id == sid, ["run_time"]].reset_index().sort_values("run_time")
        q["run_time"] = q.run_time.astype("datetime64[ns]")
        m = pd.merge_asof(q, r, left_on="run_time", right_on="valid_time", direction="backward", allow_exact_matches=False)
        out.append(m.set_index("index").rb)
    return pd.concat(out).reindex(d.index)


def mos(df: pd.DataFrame) -> tuple[pd.DataFrame, HistGradientBoostingRegressor]:
    d = _feats(df[(df.kind == "forecast") & (df.model == "ecmwf_ifs025") & (df.lead_h > 0)].dropna(subset=["obs_t2m", "t2m_hc"]))
    d = d.assign(err=d.obs_t2m - d.t2m_hc)
    train = d[d.run_time < STUDY_RUNS[0]]
    test = d[d.run_time.between(*STUDY_RUNS)]
    out = []
    # 1) leave-one-station-out on the training period: does it generalise to places it never saw?
    pred = pd.Series(np.nan, index=train.index)
    for tr, te in GroupKFold(n_splits=min(5, train.station_id.nunique())).split(train, groups=train.station_id):
        m = _gbm().fit(train.iloc[tr][FEATS], train.iloc[tr].err)
        pred.iloc[te] = m.predict(train.iloc[te][FEATS])
    for name, col in [("raw cell", train.t2m_raw), ("height-corrected", train.t2m_hc), ("MOS", train.t2m_hc + pred)]:
        e = (col - train.obs_t2m).abs()
        out.append({"design": "leave-one-station-out, Sep 1 - Nov 20 runs", "method": name, "n": len(e), "mae": e.mean(),
                    "bias": (col - train.obs_t2m).mean()})
    # 2) train on Sep 1 - Nov 20, test on the study runs (Nov 21 - 30): unseen time
    model = _gbm().fit(train[FEATS], train.err)
    if test.empty:
        log.warning("no study-period forecasts at stations yet; skipping the time-split evaluation")
        return pd.DataFrame(out), model
    tp = test.t2m_hc + model.predict(test[FEATS])
    # 3) at sites with live observations: add the station's recent error as a feature
    d["recent_bias"] = recent_bias(d)
    tr2, te2 = d.loc[train.index], d.loc[test.index]
    f2 = FEATS + ["recent_bias"]
    tp2 = te2.t2m_hc + _gbm().fit(tr2[f2], tr2.err).predict(te2[f2])
    te_rb = te2.t2m_hc + te2.recent_bias.fillna(0)  # bias removal alone, no model
    for name, col in [("raw cell", test.t2m_raw), ("height-corrected", test.t2m_hc), ("recent-bias removal only", te_rb),
                      ("MOS", tp), ("MOS + recent bias (sites with live obs)", tp2)]:
        e = (col - test.obs_t2m).abs()
        out.append({"design": "train Sep 1 - Nov 20, test Nov 21 - 30 runs", "method": name, "n": len(e), "mae": e.mean(),
                    "bias": (col - test.obs_t2m).mean()})
    return pd.DataFrame(out), model


def apply_mos_to_regions(model) -> int:
    """Station-trained correction applied to every IFS 0.25 region forecast (a calibrated
    estimate: regions are not airports, so this is labelled, not silently swapped in)."""
    import geopandas as gpd
    from shapely import wkt

    con = lake.connect()
    f = con.execute("""SELECT region_id, run_time, valid_time_utc AS valid_time, lead_h, t2m_c AS t2m_hc, d2m_c AS d2m_hc,
                              ws10_ms, cloud_pct, ghi_wm2 FROM gold.region_forecast_hourly
                       WHERE model = 'ecmwf_ifs025' AND lead_h > 0""").df()
    reg = con.execute("SELECT region_id, geometry_wkt FROM silver.region").df()
    pts = gpd.GeoSeries([wkt.loads(g).representative_point() for g in reg.geometry_wkt], crs="EPSG:4326")
    reg["coast_km"] = _coast_km(pd.DataFrame({"lat": pts.y, "lon": pts.x}))
    f = _feats(f.merge(reg[["region_id", "coast_km"]], on="region_id"))
    f["t2m_c_mos"] = f.t2m_hc + model.predict(f[FEATS])
    out = f[["region_id", "run_time", "valid_time", "lead_h", "t2m_hc", "t2m_c_mos"]].rename(
        columns={"valid_time": "valid_time_utc", "t2m_hc": "t2m_c_height_corrected"})
    con.execute("CREATE OR REPLACE TABLE gold.region_forecast_mos AS SELECT * FROM out")
    con.close()
    return len(out)


MOS_MODEL = config.DATA / "derived" / "mos_t2m.joblib"


def apply_saved_mos() -> int | None:
    """Apply the last trained station correction to the current region forecasts (each gold build)."""
    if not MOS_MODEL.exists():
        return None
    import joblib

    return apply_mos_to_regions(joblib.load(MOS_MODEL))


def run() -> dict:
    import joblib

    df = pairs()
    cmp_ = compare(df)
    # a longer, two-model test: GraphCast vs ECMWF 28 km on every run where both exist
    gc_runs = df[df.model == "graphcast_small"].run_time
    long_ = compare(df, (gc_runs.min(), gc_runs.max()), ["graphcast_small", "ecmwf_ifs025"]) if len(gc_runs) else pd.DataFrame()
    if len(long_):
        long_["runs"] = df[(df.model == "graphcast_small")].run_time.nunique()
    ev, model = mos(df)
    MOS_MODEL.parent.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, MOS_MODEL)
    n = apply_mos_to_regions(model)
    con = lake.connect()
    con.execute("CREATE SCHEMA IF NOT EXISTS gold")
    con.execute("CREATE OR REPLACE TABLE gold.station_verification AS SELECT * FROM cmp_")
    con.execute("CREATE OR REPLACE TABLE gold.mos_evaluation AS SELECT * FROM ev")
    if len(long_):
        con.execute("CREATE OR REPLACE TABLE gold.station_verification_long AS SELECT * FROM long_")
        # GraphCast runs live on the machine that ran them: ship the comparison as Parquet
        config.GOLD_EXPORT.mkdir(parents=True, exist_ok=True)
        for t in ("station_verification", "station_verification_long", "mos_evaluation"):
            con.execute(f"COPY gold.{t} TO '{config.GOLD_EXPORT / (t + '.parquet')}' (FORMAT parquet)")
    con.close()
    return {"pairs": len(df), "stations": df.station_id.nunique(), "region_mos_rows": n,
            "comparison": cmp_.round(3).to_dict("records"), "mos": ev.round(3).to_dict("records")}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(json.dumps(run(), indent=1, default=str))
