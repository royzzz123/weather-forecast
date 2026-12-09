"""Day-ahead price model v2: hierarchical, trained on three years instead of five months.

Why: the v1 model (mcp.py) learns from Jul-Dec 2026 only - no summer peak, no monsoon onset,
one festival season - and its stage 1 could not beat persistence. Grid-India's daily report
has all-India and state energy back to 2023 (the 15-minute series only from mid-2026), IEX
prices go back further, and Open-Meteo's Previous Runs API gives ex-ante ECMWF forecasts for
the same years. So:

  stage 1 (daily, 3 years): energy met, solar and wind energy for day T, all-India and as a
          sum of state models, from population-weighted forecast weather, calendar and the
          latest published day (T-3)
  stage 2 (per 15-minute block): price from calendar + price lags + forecast weather at the
          block's hour + the stage-1 predictions (out-of-fold)

Information boundary is mcp.py's, unchanged: decision 10:00 IST on T-1; prices up to T-1;
PSP up to T-3; weather from forecasts issued >= 48 h before each valid hour (lag 2). Checked
against stored single runs: a lag-2 value for valid hour v comes from the run at
floor6(v - 48 h) (mean difference 0.11 C, other rules 0.3-0.5 C), so the latest hour of day T
uses the 18z run of T-2, published ~02:00 UTC on T-1, before the 04:30 UTC decision.

Everything is evaluated by rolling origin: weekly refits, each week predicted by a model that
saw only earlier weeks. Uncertainty: 95 % intervals by a day-block bootstrap and a
Diebold-Mariano test against the calendar model, so "better" means better beyond noise.
"""
from __future__ import annotations

import json
import logging

import holidays
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, HistGradientBoostingRegressor
from sklearn.linear_model import RidgeCV
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from . import config, lake, mcp

log = logging.getLogger(__name__)
CAP = 10000.0  # IEX DAM price ceiling, Rs/MWh
NODES_CSV = config.DATA / "derived" / "demand_nodes.csv"
_CACHE: dict = {}  # weather and stage-1 OOF do not depend on the test window: compute once per process


# ------------------------------------------------------------------ weather (lag-2 forecasts)
def demand_nodes() -> pd.DataFrame:
    """Frozen once chosen, so the fetched history and the live model use the same nodes."""
    if NODES_CSV.exists():
        return pd.read_csv(NODES_CSV)
    from . import population

    d = population.demand_nodes()
    NODES_CSV.parent.mkdir(parents=True, exist_ok=True)
    d.to_csv(NODES_CSV, index=False)
    return d


def supply_nodes() -> pd.DataFrame:
    rows = [{"kind": "solar", "name": n, "lat": round(config.MCP_POINTS[n][0] * 4) / 4, "lon": round(config.MCP_POINTS[n][1] * 4) / 4}
            for n in config.MCP_SOLAR_POINTS]
    rows += [{"kind": "wind", "name": n, "lat": round(config.MCP_POINTS[n][0] * 4) / 4, "lon": round(config.MCP_POINTS[n][1] * 4) / 4}
             for n in config.MCP_WIND_POINTS]
    return pd.DataFrame(rows)


def all_nodes() -> list[tuple[float, float]]:
    pts = {(float(r.lat), float(r.lon)) for r in demand_nodes().itertuples()}
    pts |= {(float(r.lat), float(r.lon)) for r in supply_nodes().itertuples()}
    return sorted(pts)


def ingest_lagged() -> int:
    """Bronze om_prev -> silver.forecast_lagged (one row per node, valid hour and lag)."""
    frames = []
    for m in lake.manifest():
        if m["source"] != "om_prev":
            continue
        body = json.loads((config.BRONZE / m["path"]).read_bytes())
        body = body if isinstance(body, list) else [body]
        lag = m["lag_days"]
        for (lat, lon), loc in zip(m["points"], body):
            h = loc["hourly"]
            df = pd.DataFrame({config.VAR_MAP[v]: h.get(f"{v}_previous_day{lag}") for v in config.LAGGED_VARS})
            df["valid_time"] = pd.to_datetime(h["time"])
            df["lat"], df["lon"], df["lag_days"] = lat, lon, lag
            df["fetched_at"] = pd.Timestamp(m["fetched_at"]).tz_localize(None)
            frames.append(df)
    if not frames:
        return 0
    df = pd.concat(frames, ignore_index=True)
    df = df.sort_values("fetched_at").drop_duplicates(["lat", "lon", "lag_days", "valid_time"], keep="last")
    con = lake.connect()
    con.execute("CREATE SCHEMA IF NOT EXISTS silver")
    con.execute("CREATE OR REPLACE TABLE silver.forecast_lagged AS SELECT * EXCLUDE (fetched_at) FROM df")
    con.close()
    return len(df)


def check_lagged_semantics() -> pd.DataFrame:
    """Which issued run does a lag-2 value come from? Compare with the single runs we stored:
    the run whose values match best is the one Open-Meteo used. Every candidate must be
    published (run + 8 h) before the 10:00 IST decision for the day the hour falls in."""
    con = lake.connect(read_only=True)
    lg = con.execute("SELECT lat, lon, valid_time, t2m_c FROM silver.forecast_lagged WHERE lag_days = 2").df()
    nodes = pd.DataFrame(mcp_nodes_grid(), columns=["lat", "lon", "grid_id"])
    fc = con.execute("""SELECT run_time, grid_id, valid_time, t2m_c FROM silver.forecast_hourly
                        WHERE model = 'ecmwf_ifs025' AND grid_id IN (SELECT unnest(?))""", [nodes.grid_id.tolist()]).df()
    con.close()
    fc = fc.merge(nodes, on="grid_id")
    m = lg.merge(fc, on=["lat", "lon", "valid_time"], suffixes=("_lag", "_run"))
    m["age_h"] = (m.valid_time - m.run_time) / pd.Timedelta("1h")
    m["abs_diff"] = (m.t2m_c_lag - m.t2m_c_run).abs()
    return m.groupby(pd.cut(m.age_h, [0, 24, 36, 42, 48, 54, 60, 72, 96])).abs_diff.agg(["mean", "median", "count"]).reset_index()


def mcp_nodes_grid():
    from . import geo

    return [(la, lo, geo.grid_id(la, lo)) for la, lo in all_nodes()]


def hourly_weather() -> tuple[pd.DataFrame, pd.DataFrame]:
    """National and per-state population-weighted weather per UTC hour, plus solar/wind
    resource at the supply nodes. All from lag-2 forecasts."""
    if "hourly_weather" in _CACHE:
        return _CACHE["hourly_weather"]
    con = lake.connect(read_only=True)
    try:
        w = con.execute("SELECT * FROM silver.forecast_lagged WHERE lag_days = 2").df()
    except Exception:
        con.close()
        return pd.DataFrame(), pd.DataFrame()
    con.close()
    dn = demand_nodes()
    d = w.merge(dn[["state", "lat", "lon", "w_in_state", "w_national"]], on=["lat", "lon"])
    d["rh"] = 100 * np.exp(17.625 * d.d2m_c / (243.04 + d.d2m_c) - 17.625 * d.t2m_c / (243.04 + d.t2m_c))
    d["cdd"] = (d.t2m_c - 24).clip(lower=0)
    # humid heat drives air-conditioning more than dry heat: a simple temperature-humidity index
    d["thi"] = d.t2m_c - 0.55 * (1 - d.rh / 100) * (d.t2m_c - 14.5)

    def wavg(keys, col, wcol):
        # weighted mean that ignores missing values (weights renormalised over what is present)
        ok = d[col].notna()
        num = (d[col].where(ok, 0) * d[wcol]).groupby([d[k] for k in keys]).sum()
        den = d[wcol].where(ok, 0).groupby([d[k] for k in keys]).sum()
        return num / den.replace(0, np.nan)

    nat = pd.DataFrame({"w_temp_pop": wavg(["valid_time"], "t2m_c", "w_national"),
                        "w_cdd_pop": wavg(["valid_time"], "cdd", "w_national"),
                        "w_thi_pop": wavg(["valid_time"], "thi", "w_national"),
                        "w_rh_pop": wavg(["valid_time"], "rh", "w_national"),
                        "w_rain_pop": wavg(["valid_time"], "precip_mm", "w_national")}).reset_index()
    sup = supply_nodes()
    s = w.merge(sup, on=["lat", "lon"])
    sol = s[s.kind == "solar"].groupby("valid_time").agg(w_ghi_solar=("ghi_wm2", "mean"), w_cloud_solar=("cloud_pct", "mean"))
    wnd = s[s.kind == "wind"].groupby("valid_time").agg(w_ws100_wind=("ws100_ms", "mean"))
    out = nat.merge(sol.reset_index(), on="valid_time", how="left").merge(wnd.reset_index(), on="valid_time", how="left")
    out["w_wind_power"] = out.w_ws100_wind.clip(upper=13) ** 3
    st = wavg(["valid_time", "state"], "cdd", "w_in_state").rename("cdd")
    _CACHE["hourly_weather"] = (out, st.reset_index())
    return out, st.reset_index()


def daily_weather(hourly: pd.DataFrame, state_hourly: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Aggregate to IST days (the delivery day)."""
    h = hourly.assign(date=(hourly.valid_time + pd.Timedelta(minutes=330)).dt.normalize())
    day = h.groupby("date").agg(
        dw_temp_mean=("w_temp_pop", "mean"), dw_temp_max=("w_temp_pop", "max"), dw_cdd=("w_cdd_pop", "sum"),
        dw_thi_max=("w_thi_pop", "max"), dw_rain=("w_rain_pop", "sum"), dw_ghi=("w_ghi_solar", "sum"),
        dw_cloud=("w_cloud_solar", "mean"), dw_wind_power=("w_wind_power", "mean")).reset_index()
    sh = state_hourly.assign(date=(state_hourly.valid_time + pd.Timedelta(minutes=330)).dt.normalize())
    sday = sh.groupby(["date", "state"]).cdd.sum().rename("dw_cdd_state").reset_index()
    return day, sday


# ------------------------------------------------------------------ stage 1: daily system state
S1_TARGETS = {"energy_met_mu": "energy", "solar_mu": "solar", "wind_mu": "wind"}


def _calendar(dates: pd.Series) -> pd.DataFrame:
    hol = holidays.India(years=range(2022, 2028))
    doy = dates.dt.dayofyear
    return pd.DataFrame({"dow": dates.dt.dayofweek, "holiday": dates.dt.date.map(lambda d: d in hol).astype(int),
                         "doy_sin": np.sin(2 * np.pi * doy / 365.25), "doy_cos": np.cos(2 * np.pi * doy / 365.25)})


def stage1_frame() -> pd.DataFrame:
    con = lake.connect(read_only=True)
    sysd = con.execute("SELECT date, energy_met_mu, solar_mu, wind_mu, max_demand_mw FROM silver.psp_allindia_daily ORDER BY date").df()
    con.close()
    hourly, state_hourly = hourly_weather() if _has_lagged() else (pd.DataFrame(), pd.DataFrame())
    days = pd.DataFrame({"date": pd.date_range(sysd.date.min(), sysd.date.max() + pd.Timedelta(days=4), freq="D")})
    df = days.merge(sysd, on="date", how="left")
    df = pd.concat([df, _calendar(df.date)], axis=1)
    df["psp_day"] = df.date.map(mcp.latest_psp_day)
    k = int((df.date - df.psp_day).dt.days.mode()[0])  # 3: the latest published day
    for c in ["energy_met_mu", "solar_mu", "wind_mu", "max_demand_mw"]:
        s = df.set_index("date")[c]
        df[f"lag_{c}"] = df.date.map(s.shift(k, freq="D"))
        df[f"wk_{c}"] = df.date.map(s.shift(7, freq="D"))
        df[f"wk2_{c}"] = df.date.map(s.shift(14, freq="D"))
    df["lag_dow"] = df.dow.shift(k)
    if len(hourly):
        dw, _ = daily_weather(hourly, state_hourly)
        df = df.merge(dw, on="date", how="left")
        lagw = dw.assign(date=dw.date + pd.Timedelta(days=k)).add_suffix("_lagday").rename(columns={"date_lagday": "date"})
        df = df.merge(lagw, on="date", how="left")
        for c in [c for c in dw.columns if c.startswith("dw_")]:
            df[f"d_{c}"] = df[c] - df[f"{c}_lagday"]
    return df


_NO_WEATHER = False  # ablation switch: run every stage as if no forecast weather existed


def _has_lagged() -> bool:
    if _NO_WEATHER:
        return False
    con = lake.connect(read_only=True)
    try:
        return con.execute("SELECT count(*) FROM silver.forecast_lagged").fetchone()[0] > 0
    except Exception:
        return False
    finally:
        con.close()


S1_BASE = ["dow", "lag_dow", "holiday", "doy_sin", "doy_cos"]
S1_WX = {"energy_met_mu": ["dw_temp_mean", "dw_temp_max", "dw_cdd", "dw_thi_max", "dw_rain", "d_dw_temp_mean", "d_dw_cdd", "d_dw_thi_max", "d_dw_rain"],
         "solar_mu": ["dw_ghi", "dw_cloud", "d_dw_ghi", "d_dw_cloud"],
         "wind_mu": ["dw_wind_power", "d_dw_wind_power"]}


def _gbm_reg(loss="squared_error", **kw):
    p = dict(max_iter=300, learning_rate=0.04, max_leaf_nodes=15, min_samples_leaf=40, l2_regularization=1.0, random_state=0)
    p.update(kw)
    return HistGradientBoostingRegressor(loss=loss, **p)


REFIT_DAYS = 7  # out-of-fold refit step; production training uses 28 (4x fewer fits, same idea)


def _weeks(first_test, last, models):
    """Refit points for out-of-fold runs; with saved `models`, one pass that only predicts."""
    return [first_test] if models is not None else list(pd.date_range(first_test, last, freq=f"{REFIT_DAYS}D"))


def _window(df, w0, models):
    return (df.date >= w0) if models is not None else (df.date >= w0) & (df.date < w0 + pd.Timedelta(days=REFIT_DAYS))


def stage1_oof(df: pd.DataFrame, first_test: pd.Timestamp, use_weather: bool = True,
               models: dict | None = None, capture: dict | None = None) -> pd.DataFrame:
    """Out-of-fold daily predictions from `first_test` on: weekly expanding refits.
    For each target: persistence (T-3), seasonal naive (T-7), GBM and ridge on the change from
    T-3, and an equal blend of the two learned models.
    `capture`: keep the last fitted models (production training). `models`: skip fitting and
    apply these to every row from `first_test` on (production inference)."""
    df = df.copy()
    weeks = _weeks(first_test, df.date.max(), models)
    for tgt in S1_TARGETS:
        lag, wk = f"lag_{tgt}", f"wk_{tgt}"
        feats = S1_BASE + [lag, wk, f"wk2_{tgt}"] + ([f for f in S1_WX[tgt] if f in df] if use_weather else [])
        df[f"p1_{tgt}_persist"] = df[lag]
        df[f"p1_{tgt}_week"] = df[wk]
        for name in ("gbm", "ridge"):
            df[f"p1_{tgt}_{name}"] = np.nan
        for w0 in weeks:
            idx = _window(df, w0, models)
            if models is not None:
                g, r, med = models[("s1", tgt)]
            else:
                tr = df[(df.date < w0 - pd.Timedelta(days=3)) & df[tgt].notna() & df[lag].notna() & df[wk].notna()]
                if len(tr) < 120 or not idx.any():
                    continue
                y = tr[tgt] - tr[lag]
                g = _gbm_reg().fit(tr[feats], y)
                med = tr[feats].median()
                r = make_pipeline(StandardScaler(), RidgeCV(alphas=np.logspace(-2, 3, 12))).fit(tr[feats].fillna(med), y)
                if capture is not None:
                    capture[("s1", tgt)] = (g, r, med)
            if not idx.any():
                continue
            df.loc[idx, f"p1_{tgt}_gbm"] = g.predict(df.loc[idx, feats]) + df.loc[idx, lag]
            df.loc[idx, f"p1_{tgt}_ridge"] = r.predict(df.loc[idx, feats].fillna(med)) + df.loc[idx, lag]
        df[f"p1_{tgt}_blend"] = df[[f"p1_{tgt}_gbm", f"p1_{tgt}_ridge"]].mean(axis=1, skipna=False)
    try:
        df["p1_energy_met_mu_states"] = state_sum_oof(df, first_test, models, capture)
    except Exception as e:  # state table missing: national models only
        log.warning("state-sum stage 1 skipped: %s", e)
    return df


STATE_ALIASES = {"UP": "Uttar Pradesh", "MP": "Madhya Pradesh", "HP": "Himachal Pradesh",
                 "J&K(UT) & Ladakh(UT)": "Jammu & Kashmir"}


def state_frame() -> pd.DataFrame:
    """Daily energy per state (Grid-India) with that state's population-weighted weather."""
    con = lake.connect(read_only=True)
    st = con.execute("SELECT report_date AS date, state, energy_met_mu FROM silver.psp_state_daily").df()
    con.close()
    st["state"] = st.state.replace(STATE_ALIASES)
    st = st[st.state.isin(set(demand_nodes().state))].dropna(subset=["energy_met_mu"])
    st = st.groupby(["date", "state"], as_index=False).energy_met_mu.sum()
    full = pd.MultiIndex.from_product([pd.date_range(st.date.min(), st.date.max() + pd.Timedelta(days=4)), sorted(st.state.unique())],
                                      names=["date", "state"]).to_frame(index=False)
    df = full.merge(st, on=["date", "state"], how="left")
    k = 3
    wide = df.pivot(index="date", columns="state", values="energy_met_mu")
    for name, sh in (("lag", k), ("wk", 7), ("wk2", 14)):
        df = df.merge(wide.shift(sh, freq="D").stack().rename(name).reset_index(), on=["date", "state"], how="left")
    df = pd.concat([df, _calendar(df.date)], axis=1)
    df["lag_dow"] = (df.dow - k) % 7
    df["state_code"] = df.state.astype("category").cat.codes
    if _has_lagged():
        h, sh_ = hourly_weather()
        _, sday = daily_weather(h, sh_)
        df = df.merge(sday, on=["date", "state"], how="left")
        lagd = sday.assign(date=sday.date + pd.Timedelta(days=k)).rename(columns={"dw_cdd_state": "dw_cdd_state_lagday"})
        df = df.merge(lagd, on=["date", "state"], how="left")
        df["d_dw_cdd_state"] = df.dw_cdd_state - df.dw_cdd_state_lagday
    return df


def state_sum_oof(s1: pd.DataFrame, first_test: pd.Timestamp, models: dict | None = None, capture: dict | None = None) -> pd.Series:
    """All-India energy for each day as (sum of state predictions) + (the rest of India at its
    T-3 level). One pooled model learns each state's relative change from T-3."""
    df = state_frame()
    feats = ["state_code", "dow", "lag_dow", "holiday", "doy_sin", "doy_cos", "lag", "wk", "wk2"] + \
            [c for c in ("dw_cdd_state", "d_dw_cdd_state") if c in df]
    df["rel"] = (df.energy_met_mu - df.lag) / df.lag
    df["wk_rel"], df["wk2_rel"] = df.wk / df.lag - 1, df.wk2 / df.lag - 1
    feats = [f for f in feats if f not in ("wk", "wk2")] + ["wk_rel", "wk2_rel"]
    if models is not None:  # state codes must mean the same states as in training
        df["state_code"] = df.state.map(models[("states", "codes")]).fillna(-1).astype(int)
    elif capture is not None:
        capture[("states", "codes")] = dict(zip(df.state, df.state_code))
    df["pred"] = np.nan
    for w0 in _weeks(first_test, df.date.max(), models):
        idx = _window(df, w0, models)
        if models is not None:
            m = models[("states", "model")]
        else:
            tr = df[(df.date < w0 - pd.Timedelta(days=3)) & df.rel.notna() & np.isfinite(df.rel)]
            if tr.date.nunique() < 120 or not idx.any():
                continue
            m = _gbm_reg(min_samples_leaf=60).fit(tr[feats], tr.rel.clip(-0.5, 0.5))
            if capture is not None:
                capture[("states", "model")] = m
        if not idx.any():
            continue
        df.loc[idx, "pred"] = df.loc[idx, "lag"] * (1 + m.predict(df.loc[idx, feats]))
    by_day = df.groupby("date").agg(pred_states=("pred", lambda x: x.sum(min_count=len(x))), lag_states=("lag", "sum"))
    out = s1[["date", "lag_energy_met_mu"]].merge(by_day.reset_index(), on="date", how="left")
    return (out.pred_states + (out.lag_energy_met_mu - out.lag_states)).values


def stage1_scores(df: pd.DataFrame, test_from: pd.Timestamp) -> pd.DataFrame:
    rows = []
    for tgt in S1_TARGETS:
        cols = [c for c in df if c.startswith(f"p1_{tgt}_")]
        d = df[(df.date >= test_from) & df[tgt].notna()].dropna(subset=cols)
        for c in cols:
            e = d[c] - d[tgt]
            rows.append({"target": tgt, "model": c.split("_")[-1], "mae": e.abs().mean(), "mape_pct": 100 * (e.abs() / d[tgt]).mean(),
                         "bias": e.mean(), "n_days": len(d)})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ stage 1b: per 15-minute block
BLK_TARGETS = {"demand_mw": "demand", "solar_mw": "solar", "wind_mw": "wind"}
BLK_WX = {"demand_mw": ["w_temp_pop", "w_cdd_pop", "w_thi_pop", "w_rain_pop", "d_w_temp_pop", "d_w_thi_pop"],
          "solar_mw": ["w_ghi_solar", "w_cloud_solar", "d_w_ghi_solar", "d_w_cloud_solar"],
          "wind_mw": ["w_ws100_wind", "w_wind_power", "d_w_wind_power"]}


def block_frame() -> pd.DataFrame:
    """All-India demand/solar/wind per block (Grid-India SCADA, from Nov 2024) with the same
    information boundary: latest known day T-3, plus forecast weather at the block's hour for
    day T and for the T-3 day (so the model sees the weather *change*)."""
    con = lake.connect(read_only=True)
    b = con.execute("SELECT date, block, demand_mw, solar_mw, wind_mw FROM silver.psp_allindia_15min").df()
    con.close()
    full = pd.MultiIndex.from_product([pd.date_range(b.date.min(), b.date.max() + pd.Timedelta(days=4)), range(1, 97)],
                                      names=["date", "block"]).to_frame(index=False)
    df = full.merge(b, on=["date", "block"], how="left")
    k = 3
    for tgt in BLK_TARGETS:
        wide = df.pivot(index="date", columns="block", values=tgt)
        for name, sh in (("lag", k), ("wk", 7)):
            df = df.merge(wide.shift(sh, freq="D").stack().rename(f"{name}_{tgt}").reset_index(), on=["date", "block"], how="left")
    # installed solar/wind capacity keeps growing and trees cannot extrapolate a level, so solar
    # and wind are modelled as a share of the highest output seen in the 28 days up to T-3
    for tgt in ("solar_mw", "wind_mw"):
        peak = df.groupby("date")[tgt].max().rolling(28, min_periods=7).max()
        df[f"scale_{tgt}"] = df.date.map(peak.shift(k, freq="D"))
    df = pd.concat([df, _calendar(df.date)], axis=1)
    df["hour"] = (df.block - 1) // 4
    df["lag_dow"] = (df.dow - k) % 7
    df["valid_hour_utc"] = (df.date + pd.to_timedelta((df.block - 1) * 15, unit="min") - pd.Timedelta(minutes=330)).dt.floor("h")
    if _has_lagged():
        h, _ = hourly_weather()
        h = h.rename(columns={"valid_time": "valid_hour_utc"})
        df = df.merge(h, on="valid_hour_utc", how="left")
        hl = h.copy()
        hl["valid_hour_utc"] = hl.valid_hour_utc + pd.Timedelta(days=k)
        df = df.merge(hl, on="valid_hour_utc", how="left", suffixes=("", "_lagday"))
        for c in [c for c in h.columns if c.startswith("w_")]:
            df[f"d_{c}"] = df[c] - df[f"{c}_lagday"]
    return df


def block_stage1_oof(first_test: pd.Timestamp, models: dict | None = None, capture: dict | None = None) -> pd.DataFrame:
    """Out-of-fold per-block predictions (weekly expanding refits), as relative change from
    the same block on T-3 for demand and as levels for solar/wind (which swing to ~0)."""
    df = block_frame()
    for tgt in ("solar_mw", "wind_mw"):  # the latest known days as capacity factors too
        df[f"cf_lag_{tgt}"] = df[f"lag_{tgt}"] / df[f"scale_{tgt}"]
        df[f"cf_wk_{tgt}"] = df[f"wk_{tgt}"] / df[f"scale_{tgt}"]
    base = ["block", "hour", "dow", "lag_dow", "holiday", "doy_sin", "doy_cos"]
    for tgt in BLK_TARGETS:
        lag, wk = f"lag_{tgt}", f"wk_{tgt}"
        feats = base + [lag, wk] + [f for f in BLK_WX[tgt] if f in df]
        col = f"b1_{BLK_TARGETS[tgt]}"
        df[col] = np.nan
        f2 = feats + [f"cf_lag_{tgt}", f"cf_wk_{tgt}"] if tgt == "solar_mw" else feats
        for w0 in _weeks(first_test, df.date.max(), models):
            idx = _window(df, w0, models)
            if models is not None:
                m = models[("b1", tgt)]
            else:
                tr = df[(df.date < w0 - pd.Timedelta(days=3)) & df[tgt].notna() & df[lag].notna()]
                if tr.date.nunique() < 60 or not idx.any():
                    continue
                if tgt == "demand_mw":
                    m = _gbm_reg(min_samples_leaf=80).fit(tr[feats], tr[tgt] / tr[lag] - 1)
                elif tgt == "solar_mw":
                    # capacity factor: fixes the low bias from capacity growth (-518 -> +174 MW on the
                    # 42 days); for wind the 28-day peak follows the season, not capacity, and it hurt
                    tr = tr[tr[f"scale_{tgt}"] > 0]
                    m = _gbm_reg(min_samples_leaf=80).fit(tr[f2], tr[tgt] / tr[f"scale_{tgt}"])
                else:
                    m = _gbm_reg(min_samples_leaf=80).fit(tr[feats], tr[tgt])
                if capture is not None:
                    capture[("b1", tgt)] = m
            if not idx.any():
                continue
            if tgt == "demand_mw":
                df.loc[idx, col] = df.loc[idx, lag] * (1 + m.predict(df.loc[idx, feats]))
            elif tgt == "solar_mw":
                df.loc[idx, col] = np.clip(m.predict(df.loc[idx, f2]), 0, 1.2) * df.loc[idx, f"scale_{tgt}"]
            else:
                df.loc[idx, col] = np.clip(m.predict(df.loc[idx, feats]), 0, None)
        df[f"b1_{BLK_TARGETS[tgt]}_persist"] = df[lag]
    df["b1_net"] = df.b1_demand - df.b1_solar - df.b1_wind
    df["b1_net_persist"] = df.lag_demand_mw - df.lag_solar_mw - df.lag_wind_mw
    df["net_demand_mw"] = df.demand_mw - df.solar_mw - df.wind_mw
    return df


def block_stage1_scores(df: pd.DataFrame, test_from: pd.Timestamp) -> pd.DataFrame:
    rows = []
    for tgt, short in [*BLK_TARGETS.items(), ("net_demand_mw", "net")]:
        d = df[(df.date >= test_from)].dropna(subset=[tgt, f"b1_{short}", f"b1_{short}_persist"])
        for name, c in (("model", f"b1_{short}"), ("persist", f"b1_{short}_persist")):
            e = d[c] - d[tgt]
            rows.append({"target": tgt, "model": name, "mae_mw": e.abs().mean(), "wape_pct": 100 * e.abs().sum() / d[tgt].abs().sum(),
                         "bias_mw": e.mean(), "n_days": d.date.nunique()})
    return pd.DataFrame(rows)


# ------------------------------------------------------------------ stage 2: price per block
def price_frame(extend_to: pd.Timestamp | None = None) -> pd.DataFrame:
    """The 15-minute price table with every price-side feature mcp.py uses (prices up to T-1,
    bid ratio of T-1) plus season terms. `extend_to` adds empty rows for days not priced yet
    (the day being forecast)."""
    con = lake.connect(read_only=True)
    p = con.execute("SELECT date, block, delivery_start_ist, mcp, purchase_bid, sell_bid FROM silver.iex_dam_15min ORDER BY 1, 2").df()
    con.close()
    if extend_to is not None and pd.Timestamp(extend_to) > p.date.max():
        new = pd.MultiIndex.from_product([pd.date_range(p.date.max() + pd.Timedelta(days=1), extend_to), range(1, 97)],
                                         names=["date", "block"]).to_frame(index=False)
        new["delivery_start_ist"] = new.date + pd.to_timedelta((new.block - 1) * 15, unit="min")
        p = pd.concat([p, new], ignore_index=True)
    wide = p.pivot(index="date", columns="block", values="mcp")
    df = p.copy()
    for lag in (1, 2, 7, 14):
        df = df.merge(wide.shift(lag, freq="D").stack().rename(f"mcp_d{lag}").reset_index(), on=["date", "block"], how="left")
    for name, f in (("mean", "mean"), ("max", "max"), ("min", "min")):
        df = df.merge(getattr(wide, f)(axis=1).shift(1, freq="D").rename(f"mcp_d1_{name}").reset_index(), on="date", how="left")
    capshare = (wide >= CAP - 1).mean(axis=1)
    df = df.merge(capshare.shift(1, freq="D").rename("cap_share_d1").reset_index(), on="date", how="left")
    df = df.merge((wide >= CAP - 1).rolling(7).mean().shift(1, freq="D").stack().rename("cap_rate_blk7").reset_index(),
                  on=["date", "block"], how="left")
    df["hour"] = (df.block - 1) // 4
    df = pd.concat([df, _calendar(df.date).drop(columns=[])], axis=1)
    b = p.assign(date=p.date + pd.Timedelta(days=1), bid_ratio_d1=p.sell_bid / p.purchase_bid)[["date", "block", "bid_ratio_d1"]]
    df = df.merge(b, on=["date", "block"], how="left")
    df["valid_hour_utc"] = (df.delivery_start_ist - pd.Timedelta(minutes=330)).dt.floor("h")
    return df


PRICE_BASE = ["block", "hour", "dow", "holiday", "doy_sin", "doy_cos", "mcp_d1", "mcp_d2", "mcp_d7", "mcp_d14",
              "mcp_d1_mean", "mcp_d1_max", "mcp_d1_min", "cap_share_d1", "cap_rate_blk7", "bid_ratio_d1"]
PRICE_WX = ["w_temp_pop", "w_cdd_pop", "w_thi_pop", "w_rain_pop", "w_ghi_solar", "w_cloud_solar", "w_ws100_wind", "w_wind_power"]


S1_WARMUP_DAYS = 180


def choose_stage1(s1: pd.DataFrame, before: pd.Timestamp, days: int = 90) -> dict:
    """Per target, the stage-1 model with the lowest MAE on the `days` before `before`
    (validation, never the test window)."""
    val = s1[(s1.date >= before - pd.Timedelta(days=days)) & (s1.date < before)]
    pick = {}
    for tgt in S1_TARGETS:
        cols = [c for c in s1 if c.startswith(f"p1_{tgt}_")]
        v = val.dropna(subset=cols + [tgt])
        pick[tgt] = min(cols, key=lambda c: (v[c] - v[tgt]).abs().mean()) if len(v) else f"p1_{tgt}_persist"
    return pick




def build(first_test: pd.Timestamp | None = None, models: dict | None = None, capture: dict | None = None,
          predict_from: pd.Timestamp | None = None, extend_to: pd.Timestamp | None = None) -> pd.DataFrame:
    # stage-1 predictions are out-of-fold over the whole history (after a warm-up), so the
    # price model trains on the same kind of noisy stage-1 inputs it will see when deployed.
    # With saved `models` (inference) stage 1 is only applied from `predict_from` on.
    if "s1" not in _CACHE:
        f = stage1_frame()
        start = predict_from if models is not None else f.date.min() + pd.Timedelta(days=S1_WARMUP_DAYS)
        _CACHE["s1"] = stage1_oof(f, start, models=models, capture=capture)
    s1 = _CACHE["s1"]
    if models is not None:
        pick = models["pick"]
    else:
        pick = choose_stage1(s1, first_test if first_test is not None else s1.dropna(subset=["energy_met_mu"]).date.max())
        if capture is not None:
            capture["pick"] = pick
    log.info("stage-1 models chosen on validation: %s", pick)
    df = price_frame(extend_to)
    if _has_lagged():
        hourly, _ = hourly_weather()
        df = df.merge(hourly.rename(columns={"valid_time": "valid_hour_utc"}), on="valid_hour_utc", how="left")
    keep = ["date"] + [c for c in s1 if c.startswith(("p1_", "lag_", "wk_"))] + list(S1_TARGETS) + ["max_demand_mw"]
    df.attrs["stage1_pick"] = pick
    df = df.merge(s1[keep], on="date", how="left")
    # the stage-1 inputs the price model sees: the chosen stage-1 prediction and its change
    for tgt, short in S1_TARGETS.items():
        df[f"s1_{short}"] = df[pick[tgt]]
        df[f"s1_{short}_chg"] = df[f"s1_{short}"] - df[f"lag_{tgt}"]
        df[f"or_{short}"] = df[tgt]  # oracle: the actual of T (upper bound only)
    # per-block stage 1 (2 years of 15-minute SCADA), also out-of-fold over the history
    if "b1" not in _CACHE:
        start = predict_from if models is not None else df.date.min() + pd.Timedelta(days=S1_WARMUP_DAYS)
        _CACHE["b1"] = block_stage1_oof(start, models=models, capture=capture)
    b = _CACHE["b1"]
    bcols = ["b1_demand", "b1_solar", "b1_wind", "b1_net", "b1_net_persist", "net_demand_mw"]
    df = df.merge(b[["date", "block", *bcols]], on=["date", "block"], how="left")
    df["b1_net_chg"] = df.b1_net - df.b1_net_persist
    df["s1_net"] = df.s1_energy - df.s1_solar - df.s1_wind
    df["s1_net_chg"] = df.s1_net - (df.lag_energy_met_mu - df.lag_solar_mu - df.lag_wind_mu)
    df["or_net"] = df.or_energy - df.or_solar - df.or_wind
    return df


S1_FEATS = ["s1_energy", "s1_solar", "s1_wind", "s1_net", "s1_energy_chg", "s1_net_chg", "lag_energy_met_mu", "lag_max_demand_mw"]
OR_FEATS = ["or_energy", "or_solar", "or_wind", "or_net", "lag_energy_met_mu", "lag_max_demand_mw"]
B1_FEATS = ["b1_demand", "b1_solar", "b1_wind", "b1_net", "b1_net_persist", "b1_net_chg"]
B1_ORACLE = ["net_demand_mw", "b1_net_persist"]


def variants(has_wx: bool) -> dict:
    wx = PRICE_WX if has_wx else []
    return {
        "gbm_calendar": dict(feats=PRICE_BASE),
        "gbm_calendar_capaware": dict(feats=PRICE_BASE, capaware=True),
        "gbm_weather": dict(feats=PRICE_BASE + wx),
        "gbm_weather_capaware": dict(feats=PRICE_BASE + wx, capaware=True),
        "gbm_causal": dict(feats=PRICE_BASE + wx + S1_FEATS),
        "gbm_causal_recency": dict(feats=PRICE_BASE + wx + S1_FEATS, half_life_days=365),
        "gbm_causal_capaware": dict(feats=PRICE_BASE + wx + S1_FEATS, capaware=True),
        "gbm_causal_oracle": dict(feats=PRICE_BASE + wx + OR_FEATS),
        "gbm_causal_block": dict(feats=PRICE_BASE + wx + S1_FEATS + B1_FEATS),
        "gbm_causal_block_capaware": dict(feats=PRICE_BASE + wx + S1_FEATS + B1_FEATS, capaware=True),
        "gbm_causal_block_oracle": dict(feats=PRICE_BASE + wx + S1_FEATS + B1_ORACLE),
    }


def _fit_predict(tr: pd.DataFrame, te: pd.DataFrame, feats, half_life_days=None, capaware=False, tune_threshold=False) -> np.ndarray:
    if tune_threshold:
        # pick the "call the cap" threshold on the 8 weeks before this test week (models fit on
        # the data before those weeks), then refit on everything with that threshold
        cut = tr.date.max() - pd.Timedelta(days=56)
        a, v = tr[tr.date <= cut], tr[tr.date > cut]
        reg = _gbm_reg("absolute_error", min_samples_leaf=80).fit(a[feats], a.mcp).predict(v[feats])
        clf = HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=80,
                                             random_state=0).fit(a[feats], a.mcp >= CAP - 1).predict_proba(v[feats])[:, 1]
        grid = np.arange(0.30, 0.76, 0.05)
        maes = [np.abs(np.clip(np.where(clf > t, CAP, reg), 0, CAP) - v.mcp.values).mean() for t in grid]
        thr = float(grid[int(np.argmin(maes))])
        _fit_predict.thresholds.append(thr)
        return _fit_predict_core(tr, te, feats, half_life_days, capaware=True, threshold=thr)
    return _fit_predict_core(tr, te, feats, half_life_days, capaware)


_fit_predict.thresholds = []


def _fit_predict_core(tr, te, feats, half_life_days=None, capaware=False, threshold=0.5) -> np.ndarray:
    sw = None
    if half_life_days:
        age = (tr.date.max() - tr.date).dt.days
        sw = 0.5 ** (age / half_life_days)
    m = _gbm_reg("absolute_error", min_samples_leaf=80).fit(tr[feats], tr.mcp, sample_weight=sw)
    pred = m.predict(te[feats])
    if capaware:
        # censored target: a separate classifier for "clears at the cap"; where it is more likely
        # than not, the median (the MAE-optimal point forecast) is the cap itself
        c = HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=80,
                                           random_state=0).fit(tr[feats], tr.mcp >= CAP - 1, sample_weight=sw)
        pred = np.where(c.predict_proba(te[feats])[:, 1] > threshold, CAP, pred)
    return np.clip(pred, 0, CAP)


def backtest(test_days: int = 42, refit_every: int = 7, train_days: int | None = None, models: list[str] | None = None,
             last: pd.Timestamp | None = None) -> pd.DataFrame:
    """Rolling origin over the last `test_days` priced days. `train_days` limits the history
    (the 5-month ablation); None = everything before the test week."""
    p = price_frame()
    last = pd.Timestamp(last) if last is not None else p.dropna(subset=["mcp"]).date.max()
    first_test = last - pd.Timedelta(days=test_days - 1)
    df = build(first_test).dropna(subset=["mcp", "mcp_d14"])
    has_wx = df.w_temp_pop.notna().any() if "w_temp_pop" in df else False
    V = variants(has_wx)
    models = models or list(V)
    out = []
    for w0 in pd.date_range(first_test, last, freq=f"{refit_every}D"):
        te = df[(df.date >= w0) & (df.date < w0 + pd.Timedelta(days=refit_every)) & (df.date <= last)].copy()
        tr = df[df.date < w0 - pd.Timedelta(days=1)]  # T-1's price is known, T's is not: train on <= T-2 targets
        if train_days:
            tr = tr[tr.date >= w0 - pd.Timedelta(days=train_days)]
        te["naive_d1"], te["naive_d7"] = te.mcp_d1, te.mcp_d7
        for name in models:
            v = V[name]
            te[name] = _fit_predict(tr, te, v["feats"], v.get("half_life_days"), v.get("capaware", False), v.get("tune_threshold", False))
        out.append(te)
    p = pd.concat(out)
    p["ens_mean"] = p[["gbm_calendar", "gbm_weather", "gbm_causal"]].mean(axis=1) if {"gbm_weather", "gbm_causal"} <= set(p) else np.nan
    return p


PROD_MODEL = "gbm_causal_block_capaware"  # best deployable over the full-year test (section 1h)
YEAR_MODELS = ["naive_d1", "gbm_calendar", "gbm_calendar_capaware", "gbm_weather", "gbm_weather_capaware",
               "gbm_causal_block_capaware", "gbm_causal_block_oracle"]


def run_year(last: str = "2026-12-07", days: int = 364) -> pd.DataFrame:
    """The headline robustness test: 364 test days, weekly refits, with weather; plus the same
    15-minute system model with no weather at all (the ablation). Writes the one-year rows of
    gold.mcp_v2_metrics and the day view (forecast vs actual with a 90 % range)."""
    global _NO_WEATHER
    _CACHE.clear()
    wx = backtest(days, last=last, models=[m for m in YEAR_MODELS if m.startswith("gbm")])
    try:
        _NO_WEATHER = True
        _CACHE.clear()
        nw = backtest(days, last=last, models=["gbm_causal_block", "gbm_causal_block_capaware"])
    finally:
        _NO_WEATHER = False
        _CACHE.clear()
    nw = nw[["date", "block", "gbm_causal_block", "gbm_causal_block_capaware"]].rename(
        columns={"gbm_causal_block": "gbm_causal_block_nowx", "gbm_causal_block_capaware": "gbm_causal_block_capaware_nowx"})
    q = wx.merge(nw, on=["date", "block"])
    ms = YEAR_MODELS + ["gbm_causal_block_nowx", "gbm_causal_block_capaware_nowx"]
    res = score(q, ms).assign(history=f"one year ({q.date.min():%-d %b %Y} - {q.date.max():%-d %b %Y})")
    # the two questions that matter, each its own test: does the weather-driven system forecast
    # add to the cap classifier, and does it need the weather?
    pair = pd.concat([
        score(q, ["gbm_calendar_capaware", PROD_MODEL], ref="gbm_calendar_capaware").assign(question="system forecast vs calendar, both with cap classifier"),
        score(q, ["gbm_causal_block_capaware_nowx", PROD_MODEL], ref="gbm_causal_block_capaware_nowx").assign(question="with vs without weather"),
    ])
    pair = pair[pair.model == PROD_MODEL][["question", "model", "mae_paise_kwh", "dm_vs_ref_t", "dm_vs_ref_p"]]
    view = day_view(q, PROD_MODEL)
    con = lake.connect()
    con.execute("CREATE SCHEMA IF NOT EXISTS gold")
    try:
        old = con.execute("SELECT * FROM gold.mcp_v2_metrics WHERE NOT history LIKE 'one year%'").df()
        res_all = pd.concat([old, res], ignore_index=True)
    except Exception:
        res_all = res
    con.execute("CREATE OR REPLACE TABLE gold.mcp_v2_metrics AS SELECT * FROM res_all")
    con.execute("CREATE OR REPLACE TABLE gold.mcp_v2_day_view AS SELECT * FROM view")
    con.execute("CREATE OR REPLACE TABLE gold.mcp_v2_pairwise AS SELECT * FROM pair")
    preds = q[["date", "block", "mcp", *ms]]
    con.execute("CREATE OR REPLACE TABLE gold.mcp_v2_year_predictions AS SELECT * FROM preds")
    config.GOLD_EXPORT.mkdir(parents=True, exist_ok=True)
    for t in ("mcp_v2_metrics", "mcp_v2_day_view", "mcp_v2_pairwise"):
        con.execute(f"COPY gold.{t} TO '{config.GOLD_EXPORT / (t + '.parquet')}' (FORMAT parquet)")
    con.close()
    return res


ARBORUM_WINDOW = ("2026-10-31", 488)  # 1 Jul 2025 - 31 Oct 2026, Arborum's published benchmark
ARBORUM_PUBLISHED = {"arborum_model": 39.0, "chronos_2": 58.8, "previous_day": 64.5}  # paise/kWh, from their post


def run_benchmark_window() -> pd.DataFrame:
    """Score the production model and baselines over Arborum's published benchmark window, so
    our number sits next to theirs on the same days. Our previous-day baseline should land on
    their published 64.5: that checks the window and metric line up."""
    last, days = ARBORUM_WINDOW
    ms = ["gbm_calendar", "gbm_calendar_capaware", "gbm_weather_capaware", PROD_MODEL]
    _CACHE.clear()
    p = backtest(days, last=last, models=ms)
    _CACHE.clear()
    res = score(p, ["naive_d1", "naive_d7", *ms]).assign(window="1 Jul 2025 - 31 Oct 2026")
    con = lake.connect()
    con.execute("CREATE SCHEMA IF NOT EXISTS gold")
    con.execute("CREATE OR REPLACE TABLE gold.mcp_v2_arborum_window AS SELECT * FROM res")
    config.GOLD_EXPORT.mkdir(parents=True, exist_ok=True)
    con.execute(f"COPY gold.mcp_v2_arborum_window TO '{config.GOLD_EXPORT / 'mcp_v2_arborum_window.parquet'}' (FORMAT parquet)")
    con.close()
    return res


# ------------------------------------------------------------------ production: weekly trainer instance, daily forecast on the host
MODEL_DIR = config.DATA / "models"
ARTIFACT = MODEL_DIR / "mcp_v2.joblib"
ARTIFACT_META = MODEL_DIR / "mcp_v2.json"


def _price_models(tr: pd.DataFrame, feats: list[str]):
    reg = _gbm_reg("absolute_error", min_samples_leaf=80).fit(tr[feats], tr.mcp)
    clf = HistGradientBoostingClassifier(max_iter=200, learning_rate=0.05, max_leaf_nodes=15, min_samples_leaf=80,
                                         random_state=0).fit(tr[feats], tr.mcp >= CAP - 1)
    return reg, clf


def _price_predict(reg, clf, X: pd.DataFrame) -> np.ndarray:
    return np.clip(np.where(clf.predict_proba(X)[:, 1] > 0.5, CAP, reg.predict(X)), 0, CAP)


def train_production(refit_days: int = 28, calib_days: int = 28) -> dict:
    """Fit the production model on all history, in stages so memory stays small:
      1. stage 1 (daily, state-sum, 15-min) out-of-fold over the history, refit every
         `refit_days`, keeping the last fitted models;
      2. the price model (regressor + cap classifier) on every priced day;
      3. a 90 % range: the same price model refit without the last `calib_days` days, scored on
         them, error quantiles by hour (an honest holdout, not in-sample residuals).
    Saves one joblib artifact plus a small JSON with its dates."""
    import gc
    import json as _json

    import joblib

    global REFIT_DAYS
    REFIT_DAYS, old = refit_days, REFIT_DAYS
    try:
        _CACHE.clear()
        ingest_lagged()
        cap: dict = {}
        df = build(capture=cap)
    finally:
        REFIT_DAYS = old
    feats = variants(True)[PROD_MODEL]["feats"]
    df = df.dropna(subset=["mcp_d14"])
    _CACHE.clear()
    gc.collect()
    tr = df[df.mcp.notna()]
    last = tr.date.max()
    hold = tr.date > last - pd.Timedelta(days=calib_days)
    r0, c0 = _price_models(tr[~hold], feats)
    h = tr[hold].assign(pred=lambda x: _price_predict(r0, c0, x[feats]))
    h["err"] = h.mcp - h.pred
    err_q = h.groupby("hour").err.quantile([0.05, 0.95]).unstack().rename(columns={0.05: "lo", 0.95: "hi"})
    del r0, c0
    gc.collect()
    reg, clf = _price_models(tr, feats)
    art = {"version": pd.Timestamp.utcnow().strftime("%Y%m%dT%H%MZ"), "model": PROD_MODEL, "feats": feats,
           "stage1": cap, "price": (reg, clf), "err_q": err_q, "trained_through": str(last.date()),
           "rows": int(len(tr)), "demand_nodes": demand_nodes()}
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    joblib.dump(art, ARTIFACT, compress=3)
    meta = {k: art[k] for k in ("version", "model", "trained_through", "rows")}
    meta["holdout_mae_paise_kwh"] = round(float(h.err.abs().mean() / 10), 1)
    meta["trained_at"] = pd.Timestamp.utcnow().isoformat()
    ARTIFACT_META.write_text(_json.dumps(meta, indent=1))
    return meta


def refresh_inputs(days: int = 21) -> dict:
    """Bring prices, Grid-India data and lag-2 weather up to date (cheap, idempotent): run before
    each weekly training and before each live forecast on the host."""
    from datetime import date, timedelta

    from . import acquire, psp

    t = date.today()
    out = {"iex": acquire.fetch_iex(t - timedelta(days=days), t + timedelta(days=1)), "psp": psp.fetch_recent(days)}
    out["weather_failed"] = acquire.fetch_lagged(all_nodes(), t - timedelta(days=days), t + timedelta(days=2), f"mcp2-live/{t}")
    mcp.ingest_iex()
    psp.ingest()
    ingest_lagged()
    return out


def upload_artifact(bucket: str = "wxp-lake-970061059570") -> list[str]:
    """Copy the trained artifact to S3 (versioned copy + latest), where the host picks it up."""
    import json as _json
    import subprocess

    v = _json.loads(ARTIFACT_META.read_text())["version"]
    done = []
    for src, key in ((ARTIFACT, f"models/mcp_v2/{v}.joblib"), (ARTIFACT, "models/mcp_v2.joblib"), (ARTIFACT_META, "models/mcp_v2.json")):
        subprocess.run(["aws", "s3", "cp", str(src), f"s3://{bucket}/{key}", "--only-show-errors"], check=True)
        done.append(key)
    return done


def predict_live(day: str | None = None) -> pd.DataFrame:
    """Forecast all 96 blocks of delivery day `day` (default: tomorrow, IST) with the saved
    artifact, using only what is in the lake now, and store it in gold.mcp_live_forecast.
    Run before the 10:00 IST decision so every input is one a trader would have had."""
    import joblib

    art = joblib.load(ARTIFACT)
    now_ist = pd.Timestamp.utcnow().tz_localize(None) + pd.Timedelta(minutes=330)
    day = pd.Timestamp(day) if day else now_ist.normalize() + pd.Timedelta(days=1)
    if not NODES_CSV.exists():  # the host uses the training run's nodes, never its own choice
        NODES_CSV.parent.mkdir(parents=True, exist_ok=True)
        art["demand_nodes"].to_csv(NODES_CSV, index=False)
    _CACHE.clear()
    ingest_lagged()
    df = build(models=art["stage1"], predict_from=day - pd.Timedelta(days=1), extend_to=day)
    _CACHE.clear()
    rows = df[df.date == day].copy()
    if len(rows) != 96:
        raise RuntimeError(f"{day.date()}: {len(rows)} blocks built, expected 96")
    reg, clf = art["price"]
    rows["forecast"] = _price_predict(reg, clf, rows[art["feats"]])
    q = art["err_q"]
    rows["lo"] = np.clip(rows.forecast + rows.hour.map(q["lo"]), 0, CAP)
    rows["hi"] = np.clip(rows.forecast + rows.hour.map(q["hi"]), 0, CAP)
    missing = [f for f in art["feats"] if rows[f].isna().all()]
    out = rows[["date", "block", "delivery_start_ist", "forecast", "lo", "hi"]].assign(
        model=art["model"], version=art["version"], trained_through=art["trained_through"],
        made_at=pd.Timestamp.utcnow().tz_localize(None), inputs_missing=", ".join(missing) or None)
    con = lake.connect()
    con.execute("CREATE SCHEMA IF NOT EXISTS gold")
    con.execute("CREATE TABLE IF NOT EXISTS gold.mcp_live_forecast AS SELECT * FROM out LIMIT 0")
    # one forecast per day: a rerun before the decision replaces it
    con.execute("DELETE FROM gold.mcp_live_forecast WHERE date = ?", [day])
    con.execute("INSERT INTO gold.mcp_live_forecast SELECT * FROM out")
    con.close()
    return out


# ------------------------------------------------------------------ day view with a 90 % range
def day_view(p: pd.DataFrame, model: str, calib_days: int = 28, level: float = 0.90) -> pd.DataFrame:
    """Forecast, actual and a 90 % range per block for every test day. The range is
    split-conformal: for day D, the 5th-95th percentile of this model's own out-of-sample errors
    over the `calib_days` before D, for the same hour of day, added to D's forecast and clipped to
    the exchange's [0, 10,000] band. Only errors from days already settled are used, so the range
    is as honest as the forecast. The first `calib_days` days have no range."""
    d = p[["date", "block", "delivery_start_ist", "mcp", model]].rename(columns={model: "forecast"}).copy()
    d["hour"] = (d.block - 1) // 4
    d["err"] = d.mcp - d.forecast
    lo_q, hi_q = (1 - level) / 2, 1 - (1 - level) / 2
    days = sorted(d.date.unique())
    out = []
    for day in days[calib_days:]:
        past = d[(d.date < day) & (d.date >= day - pd.Timedelta(days=calib_days))]
        q = past.groupby("hour").err.quantile([lo_q, hi_q]).unstack()
        cur = d[d.date == day].merge(q.rename(columns={lo_q: "e_lo", hi_q: "e_hi"}), left_on="hour", right_index=True, how="left")
        cur["lo"] = np.clip(cur.forecast + cur.e_lo, 0, CAP)
        cur["hi"] = np.clip(cur.forecast + cur.e_hi, 0, CAP)
        out.append(cur)
    v = pd.concat(out)
    v["model"] = model
    return v[["date", "block", "delivery_start_ist", "mcp", "forecast", "lo", "hi", "model"]]


# ------------------------------------------------------------------ evaluation with uncertainty
def score(p: pd.DataFrame, models: list[str], ref: str = "gbm_calendar", n_boot: int = 1000) -> pd.DataFrame:
    """Arborum's metrics plus 95 % CIs (day-block bootstrap: blocks within a day are correlated)
    and a Diebold-Mariano test of each model's absolute error against `ref`."""
    from scipy import stats

    d = p.dropna(subset=models + ["mcp"])
    rng = np.random.default_rng(0)
    days = d.date.unique()
    ae = {m: (d[m] - d.mcp).abs() for m in models}
    daily = pd.DataFrame({m: ae[m].groupby(d.date).mean() for m in models})
    boots = np.array([daily.loc[rng.choice(days, len(days))].mean().values for _ in range(n_boot)])
    base = mcp.metrics(d, models).set_index("model")
    rows = []
    for i, m in enumerate(models):
        lo, hi = np.percentile(boots[:, i], [2.5, 97.5]) / 10
        row = {"model": m, **base.loc[m].to_dict(), "mae_ci_lo": lo, "mae_ci_hi": hi}
        if m != ref and ref in daily:
            dl = daily[m] - daily[ref]  # daily loss differential (DM on day means: robust to intraday correlation)
            t = dl.mean() / (dl.std(ddof=1) / np.sqrt(len(dl)))
            row["dm_vs_ref_t"] = t
            row["dm_vs_ref_p"] = 2 * (1 - stats.t.cdf(abs(t), len(dl) - 1))
        rows.append(row)
    out = pd.DataFrame(rows)
    if "dm_vs_ref_p" in out:
        # Holm step-down over all models compared with the reference: choosing the best of many
        # on the same test days would otherwise overstate significance
        pv = out.dm_vs_ref_p.dropna().sort_values()
        m, adj, run_max = len(pv), {}, 0.0
        for i, (k, p_) in enumerate(pv.items()):
            run_max = max(run_max, min(1.0, (m - i) * p_))
            adj[k] = run_max
        out["dm_p_holm"] = pd.Series(adj)
    return out.sort_values("mae_paise_kwh")


def run(test_days: int = 42, last: str | None = "2026-12-07") -> dict:
    """Headline experiments on v1's test window (same 42 days), written to gold:
    every model variant with CIs, the history-length learning curve, and stage-1 skill."""
    _CACHE.clear()
    ingest_lagged()
    V = list(variants(True))
    full = backtest(test_days, last=last, models=V)
    ms = [m for m in ["naive_d1", "naive_d7", *V, "ens_mean"] if m in full and full[m].notna().any()]
    res_full = score(full, ms).assign(history="full (Oct 2023 on)")
    curve, short_rows = [], None
    for td in (158, 365, 730):
        p = backtest(test_days, last=last, train_days=td, models=["gbm_calendar"])
        sc = score(p, ["gbm_calendar"]).assign(history=f"{td} days")
        curve.append(sc)
        if td == 158:
            short_rows = sc.assign(history="5 months")
    lc = pd.concat([*curve, res_full[res_full.model == "gbm_calendar"]], ignore_index=True)[
        ["history", "mae_paise_kwh", "mae_ci_lo", "mae_ci_hi", "daily_wape_pct"]]
    first = full.date.min()
    s1s = stage1_scores(_CACHE["s1"], first)
    b1s = block_stage1_scores(_CACHE["b1"], first)
    con = lake.connect()
    con.execute("CREATE SCHEMA IF NOT EXISTS gold")
    res = pd.concat([res_full, short_rows], ignore_index=True)
    for name, t in (("mcp_v2_metrics", res), ("mcp_v2_stage1", s1s), ("mcp_v2_stage1_block", b1s), ("mcp_v2_learning_curve", lc)):
        con.register("t_", t)
        con.execute(f"CREATE OR REPLACE TABLE gold.{name} AS SELECT * FROM t_")
        con.unregister("t_")
    pr = full[["date", "block", "delivery_start_ist", "mcp", *ms]]
    con.execute("CREATE OR REPLACE TABLE gold.mcp_v2_predictions AS SELECT * FROM pr")
    # trained offline (3 years of history is too heavy for the 2 GB host): the results ship as
    # Parquet next to the other gold exports, and the API reads them when the tables are absent
    config.GOLD_EXPORT.mkdir(parents=True, exist_ok=True)
    for t in ("mcp_v2_metrics", "mcp_v2_stage1", "mcp_v2_stage1_block", "mcp_v2_learning_curve"):
        con.execute(f"COPY gold.{t} TO '{config.GOLD_EXPORT / (t + '.parquet')}' (FORMAT parquet)")
    con.close()
    return {"metrics": res, "stage1": s1s, "stage1_block": b1s, "learning_curve": lc}


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    out = run()
    pd.set_option("display.width", 250)
    print(out["metrics"].round(2).to_string(index=False))
    for k in ("stage1", "stage1_block", "learning_curve"):
        print(out[k].round(2).to_string(index=False))
