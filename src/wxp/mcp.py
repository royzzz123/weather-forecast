"""IEX Day-Ahead Market MCP forecasting (all-India, 15-minute blocks): a two-stage causal model.

Decision time: one rule for everything - the forecast is made at MCP_DECISION_IST (10:00 IST,
as in Arborum's published benchmark) on T-1 for all 96 blocks of delivery day T. Every input is
whatever had been *published* by then:
  * prices: MCP up to and including T-1 (T-1 cleared on T-2 afternoon)
  * weather: the newest ECMWF run (00 or 18 UTC) with run + RUN_AVAILABLE_AFTER_H <= decision
    (with an 8 h lag and a 10:00 IST cut-off this is the 18 UTC run of T-2)
  * Grid-India PSP (demand, solar, wind): report for day D appears ~11:00 IST on D+1, so the
    latest day known is T-3

Stage 1 (weather -> system): models for all-India demand, solar and wind generation per block
from weather forecasts, calendar/holidays and the latest known PSP values. Every stage-1
prediction is out-of-sample: an expanding window refit weekly, so a week is only ever predicted
by a model trained on earlier weeks.
Stage 2 (system -> price): price models on calendar + price lags, plus either raw weather
(`gbm_weather`) or the stage-1 predictions of demand, solar, wind and net demand
(`gbm_causal`). `gbm_causal_oracle` uses the *actual* net demand of T: an upper bound for how
much better stage 1 could make prices, not a deployable model.

Metrics follow Arborum's published benchmark: MAE in paise/kWh (1 paise/kWh = 10 Rs/MWh),
daily WAPE, and hit ratio within 40/50/60 paise/kWh.
"""
from __future__ import annotations

import glob
import json
import logging

import holidays
import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor
import pandas as pd

from . import config, geo, lake, transform

log = logging.getLogger(__name__)


# ----------------------------------------------------------------- silver: prices
def ingest_iex() -> int:
    rows = []
    for m in lake.manifest():
        if m["source"] != "iex":
            continue
        d = pd.DataFrame(json.loads((config.BRONZE / m["path"]).read_bytes())["data"])
        d["fetched_at"] = pd.Timestamp(m["fetched_at"]).tz_localize(None)
        rows.append(d)
    df = pd.concat(rows, ignore_index=True)
    df["date"] = pd.to_datetime(df["date"], format="%d-%m-%Y")
    start = df["period"].str.slice(0, 5)
    df["block"] = (start.str.slice(0, 2).astype(int) * 4 + start.str.slice(3, 5).astype(int) // 15) + 1
    for c in ("mcp", "mcv", "purchase_bid", "sell_bid"):
        df[c] = pd.to_numeric(df[c], errors="coerce")
    # Overlapping windows / re-fetches: latest fetch wins (IEX can revise provisional values).
    df = df.sort_values("fetched_at").drop_duplicates(["date", "block"], keep="last")
    df["delivery_start_ist"] = df.date + pd.to_timedelta((df.block - 1) * 15, unit="min")
    out = df[["date", "block", "delivery_start_ist", "mcp", "mcv", "purchase_bid", "sell_bid", "fetched_at"]]
    con = lake.connect()
    con.execute("CREATE SCHEMA IF NOT EXISTS silver")
    con.execute("CREATE OR REPLACE TABLE silver.iex_dam_15min AS SELECT * FROM out ORDER BY date, block")
    bad = con.execute(
        "SELECT count(*) FROM (SELECT date FROM silver.iex_dam_15min GROUP BY date HAVING count(*) <> 96)"
    ).fetchone()[0]
    con.close()
    if bad:
        log.warning("%s IEX days without 96 blocks", bad)
    return len(out)


# ----------------------------------------------------------------- information boundary
DECISION_UTC = pd.Timedelta(hours=4, minutes=30)  # 10:00 IST on T-1
PSP_PUBLISH_UTC = pd.Timedelta(days=1, hours=5, minutes=30)  # report for D ~11:00 IST on D+1


def decision_time(day: pd.Timestamp) -> pd.Timestamp:
    """When the forecast for delivery day `day` (IST date) is made, in UTC."""
    return day.normalize() - pd.Timedelta(days=1) + DECISION_UTC


def run_for_day(runs: pd.Series, day: pd.Timestamp) -> pd.Timestamp | None:
    """Newest weather run published before the decision time for `day`."""
    ok = runs[runs + pd.Timedelta(hours=transform.RUN_AVAILABLE_AFTER_H) <= decision_time(day)]
    return ok.max() if len(ok) else None


def latest_psp_day(day: pd.Timestamp) -> pd.Timestamp:
    """Last PSP report day already published at the decision time for `day`."""
    d = day.normalize() - pd.Timedelta(days=1)
    while d + PSP_PUBLISH_UTC > decision_time(day):
        d -= pd.Timedelta(days=1)
    return d


# ----------------------------------------------------------------- weather features
def _point_weather(con, table: str) -> pd.DataFrame:
    """Hourly weather at each MCP point's nearest 0.25 deg node."""
    ids = {name: geo.grid_id(round(lat / config.GRID_RES) * config.GRID_RES, round(lon / config.GRID_RES) * config.GRID_RES)
           for name, (lat, lon) in config.MCP_POINTS.items()}
    m = pd.DataFrame({"point": list(ids), "grid_id": list(ids.values())})
    cols = "t2m_c, rh2m_pct, precip_mm, ghi_wm2, cloud_pct, ws100_ms"
    if table == "forecast":
        df = con.execute(f"SELECT f.run_time, f.valid_time, f.grid_id, {cols} FROM silver.forecast_hourly f "
                         f"JOIN m USING (grid_id) WHERE f.model = 'ecmwf_ifs025'").df()
    else:
        df = con.execute(f"SELECT r.valid_time, r.grid_id, {cols} FROM silver.reanalysis_current r JOIN m USING (grid_id)").df()
    return df.merge(m, on="grid_id")


def _group_features(w: pd.DataFrame, keys: list[str]) -> pd.DataFrame:
    def g(points, col, name, f="mean"):
        return w[w.point.isin(points)].groupby(keys)[col].agg(f).rename(name)

    out = pd.concat([
        g(config.MCP_DEMAND_POINTS, "t2m_c", "w_temp_demand"),
        g(config.MCP_DEMAND_POINTS, "rh2m_pct", "w_rh_demand"),
        g(config.MCP_DEMAND_POINTS, "precip_mm", "w_rain_demand"),
        g(config.MCP_SOLAR_POINTS, "ghi_wm2", "w_ghi_solar"),
        g(config.MCP_SOLAR_POINTS, "cloud_pct", "w_cloud_solar"),
        g(config.MCP_WIND_POINTS, "ws100_ms", "w_ws100_wind"),
    ], axis=1).reset_index()
    out["w_cdd"] = (out.w_temp_demand - 24).clip(lower=0)
    out["w_wind_power"] = out.w_ws100_wind.clip(upper=13) ** 3  # turbine output grows ~ v^3 up to rated speed
    return out


WXF = ["w_temp_demand", "w_cdd", "w_rh_demand", "w_rain_demand", "w_ghi_solar", "w_cloud_solar", "w_ws100_wind", "w_wind_power"]


# ----------------------------------------------------------------- frame
def build_frame() -> pd.DataFrame:
    con = lake.connect(read_only=True)
    # v1 is the 5-month design (Jul 2026 on); mcp_daily.py is the 3-year v2. The price table now
    # holds history back to 2023, so pin v1 to its own window to keep it a fixed baseline.
    p = con.execute("SELECT date, block, delivery_start_ist, mcp, purchase_bid, sell_bid FROM silver.iex_dam_15min "
                    "WHERE date >= ? ORDER BY 1, 2", [config.MCP_TRAIN_START - pd.Timedelta(days=14)]).df()
    fc = _point_weather(con, "forecast")
    try:
        psp = con.execute("SELECT date, block, demand_mw, solar_mw, wind_mw, net_demand_mw FROM silver.psp_allindia_15min "
                          "WHERE date >= ?", [config.MCP_TRAIN_START - pd.Timedelta(days=14)]).df()
    except Exception:
        psp = pd.DataFrame(columns=["date", "block", "demand_mw", "solar_mw", "wind_mw", "net_demand_mw"])
    con.close()

    # ---- price lags (all known at the decision time)
    wide = p.pivot(index="date", columns="block", values="mcp")
    df = p.copy()
    for lag in (1, 2, 7):
        s = wide.shift(lag, freq="D").stack().rename(f"mcp_d{lag}")
        df = df.merge(s.reset_index(), on=["date", "block"], how="left")
    df = df.merge(wide.mean(axis=1).shift(1, freq="D").rename("mcp_d1_mean").reset_index(), on="date", how="left")
    df = df.merge(wide.max(axis=1).shift(1, freq="D").rename("mcp_d1_max").reset_index(), on="date", how="left")
    df["dow"] = df.date.dt.dayofweek
    df["hour"] = (df.block - 1) // 4
    hol = holidays.India(years=sorted(df.date.dt.year.unique()))
    df["holiday"] = df.date.dt.date.map(lambda d: d in hol).astype(int)

    # ---- weather: the newest run published before the decision time, at the block's UTC hour
    df["valid_hour_utc"] = (df.delivery_start_ist - pd.Timedelta(minutes=330)).dt.floor("h")
    runs = pd.Series(sorted(fc.run_time.unique()))
    sel = pd.DataFrame({"date": sorted(df.date.unique())})
    sel["run_time"] = [run_for_day(runs, d) for d in sel.date]
    fcf = _group_features(fc, ["run_time", "valid_time"]).rename(columns={"valid_time": "valid_hour_utc"})
    df = df.merge(sel, on="date", how="left").merge(fcf, on=["run_time", "valid_hour_utc"], how="left")
    df["wx_lead_h"] = (df.valid_hour_utc - df.run_time) / pd.Timedelta("1h")

    # ---- system state: actual (target / oracle) and the latest published day as lags
    df = df.merge(psp, on=["date", "block"], how="left")
    df["psp_day"] = df.date.map(latest_psp_day)
    lagged = psp.rename(columns={"date": "psp_day", "demand_mw": "lag_demand", "solar_mw": "lag_solar",
                                 "wind_mw": "lag_wind", "net_demand_mw": "lag_net"})
    df = df.merge(lagged, on=["psp_day", "block"], how="left")
    wk = psp.assign(date=psp.date + pd.Timedelta(days=7)).rename(
        columns={"demand_mw": "wk_demand", "solar_mw": "wk_solar", "wind_mw": "wk_wind", "net_demand_mw": "wk_net"})
    df = df.merge(wk, on=["date", "block"], how="left")
    # supply tightness yesterday: sell offers vs purchase bids, same block (published T-2)
    b = p.assign(date=p.date + pd.Timedelta(days=1), bid_ratio_d1=p.sell_bid / p.purchase_bid)[["date", "block", "bid_ratio_d1"]]
    df = df.merge(b, on=["date", "block"], how="left")
    return df


# ----------------------------------------------------------------- models
def _gbm(loss="absolute_error"):
    return HistGradientBoostingRegressor(loss=loss, max_iter=300, learning_rate=0.04, max_leaf_nodes=15,
                                         min_samples_leaf=80, l2_regularization=1.0, random_state=0)


CALF = ["block", "hour", "dow", "holiday"]
# Per-target design, chosen on the 42 days *before* the test window (validation), never on the test:
#   demand: predict the change from the latest published day (levels drift between seasons and
#           trees cannot extrapolate); solar: repeat the latest published day (no model beat it on
#           validation with two solar-park weather points); wind: predict the level.
STAGE1 = {
    "demand_mw": ("change", ["block", "hour", "dow", "dow_lagday", "holiday", "holiday_lagday", "w_temp_demand",
                             "d_w_temp_demand", "d_w_cdd", "d_w_rain_demand", "wk_demand", "lag_demand"]),
    "solar_mw": ("repeat", []),
    "wind_mw": ("level", ["block", "hour", "w_ws100_wind", "w_wind_power", "lag_wind", "wk_wind"]),
}
_LAGDAY = ["w_temp_demand", "w_cdd", "w_rain_demand", "w_ghi_solar", "w_cloud_solar", "w_ws100_wind", "w_wind_power"]


def _add_lagday_weather(df: pd.DataFrame) -> pd.DataFrame:
    """Weather on the latest published PSP day (from the run that served that day), and the
    change to day T: what moves demand between the day we know and the day we forecast."""
    k = int((df.date - df.psp_day).dt.days.mode()[0])
    wx = df[["date", "block", *_LAGDAY, "dow", "holiday"]].copy()
    wx["date"] = wx.date + pd.Timedelta(days=k)
    df = df.merge(wx, on=["date", "block"], how="left", suffixes=("", "_lagday"))
    for c in _LAGDAY:
        df[f"d_{c}"] = df[c] - df[f"{c}_lagday"]
    return df


def stage1_oof(df: pd.DataFrame, min_train_days: int = 21) -> pd.DataFrame:
    """Out-of-sample stage-1 predictions: each week is predicted by a model fit on all earlier
    weeks only. Rows earlier than `min_train_days` of history stay NaN."""
    df = _add_lagday_weather(df)
    days = sorted(df.dropna(subset=["demand_mw"]).date.unique())
    if len(days) <= min_train_days:
        return df
    all_days = sorted(df.date.unique())
    weeks = [all_days[i:i + 7] for i in range(all_days.index(days[min_train_days]), len(all_days), 7)]
    for tgt, (mode, feats) in STAGE1.items():
        lag = "lag_" + tgt.split("_")[0]
        col = "pred_" + tgt.replace("_mw", "")
        if mode == "repeat":
            df[col] = df[lag]
            continue
        df[col] = np.nan
        for wk in weeks:
            tr = df[(df.date < wk[0]) & df[tgt].notna() & df[lag].notna()].dropna(subset=["w_temp_demand"])
            if tr.date.nunique() < min_train_days:
                continue
            y = tr[tgt] - tr[lag] if mode == "change" else tr[tgt]
            m = _gbm("squared_error").fit(tr[feats], y)
            idx = df.date.isin(wk)
            df.loc[idx, col] = m.predict(df.loc[idx, feats]) + (df.loc[idx, lag] if mode == "change" else 0)
    df["pred_net"] = df.pred_demand - df.pred_solar - df.pred_wind
    df["pred_net_change"] = df.pred_net - df.lag_net
    return df


PRICE_CAL = ["block", "hour", "dow", "holiday", "mcp_d1", "mcp_d2", "mcp_d7", "mcp_d1_mean", "mcp_d1_max"]
FEATURES = {
    "gbm_calendar": PRICE_CAL,
    "gbm_weather": PRICE_CAL + WXF,
    "gbm_causal": PRICE_CAL + ["pred_demand", "pred_solar", "pred_wind", "pred_net", "pred_net_change", "lag_net",
                               "bid_ratio_d1"],
    "gbm_causal_oracle": PRICE_CAL + ["demand_mw", "solar_mw", "wind_mw", "net_demand_mw", "lag_net", "bid_ratio_d1"],
}
NEEDS = {"gbm_weather": ["w_temp_demand"], "gbm_causal": ["pred_net"], "gbm_causal_oracle": ["net_demand_mw"]}


def metrics(p: pd.DataFrame, models: list[str]) -> pd.DataFrame:
    rows = []
    for m in models:
        d = p.dropna(subset=[m, "mcp"])
        e = d[m] - d.mcp
        daily = d.assign(ae=e.abs()).groupby("date").apply(lambda g: g.ae.sum() / g.mcp.sum(), include_groups=False)
        rows.append({
            "model": m,
            "mae_rs_mwh": e.abs().mean(),
            "mae_paise_kwh": e.abs().mean() / 10,
            "rmse_rs_mwh": float(np.sqrt((e ** 2).mean())),
            "daily_wape_pct": 100 * daily.mean(),
            "hit40_pct": 100 * (e.abs() <= 400).mean(),
            "hit50_pct": 100 * (e.abs() <= 500).mean(),
            "hit60_pct": 100 * (e.abs() <= 600).mean(),
            "n_blocks": len(e),
            "n_days": d.date.nunique(),
        })
    return pd.DataFrame(rows).sort_values("mae_rs_mwh")


def stage1_skill(p: pd.DataFrame) -> pd.DataFrame:
    rows = []
    for tgt, col in [("demand_mw", "pred_demand"), ("solar_mw", "pred_solar"), ("wind_mw", "pred_wind"), ("net_demand_mw", "pred_net")]:
        d = p.dropna(subset=[tgt, col])
        e = d[col] - d[tgt]
        lag = (d["lag_" + tgt.split("_")[0]] - d[tgt]) if "lag_" + tgt.split("_")[0] in d else None
        rows.append({"target": tgt, "mae_mw": e.abs().mean(), "wape_pct": 100 * e.abs().sum() / d[tgt].abs().sum(),
                     "persistence_mae_mw": lag.abs().mean() if lag is not None else np.nan, "n": len(e)})
    return pd.DataFrame(rows)


def backtest(test_days: int = 42, refit_every: int = 7):
    df = stage1_oof(build_frame()).dropna(subset=["mcp", "mcp_d7"])
    days = sorted(df.date.unique())
    test = days[-test_days:]
    preds = []
    for i in range(0, len(test), refit_every):
        chunk = test[i: i + refit_every]
        train = df[df.date < chunk[0]]
        te = df[df.date.isin(chunk)].copy()
        te["naive_d1"] = te.mcp_d1
        te["naive_d7"] = te.mcp_d7
        for name, feats in FEATURES.items():
            tr = train.dropna(subset=NEEDS.get(name, []))
            # Settings chosen on the 42 days *before* the test window (see docs/RESULTS.md §5).
            te[name] = _gbm().fit(tr[feats], tr.mcp).predict(te[feats])
            if NEEDS.get(name):
                te.loc[te[NEEDS[name][0]].isna(), name] = np.nan
        preds.append(te)
    p = pd.concat(preds)
    models = ["naive_d1", "naive_d7", *FEATURES]
    # score every model on the same blocks: those where all inputs existed
    common = p.dropna(subset=models)
    m = metrics(common, models)
    s1 = stage1_skill(p)
    keep = ["date", "block", "delivery_start_ist", "mcp", *models, "pred_demand", "demand_mw", "pred_solar", "solar_mw",
            "pred_wind", "wind_mw", "pred_net", "net_demand_mw", "run_time"]
    return m, p[keep], s1


def run() -> pd.DataFrame:
    ingest_iex()
    m, preds, s1 = backtest()
    con = lake.connect()
    con.execute("CREATE SCHEMA IF NOT EXISTS gold")
    con.execute("CREATE OR REPLACE TABLE gold.mcp_backtest_metrics AS SELECT * FROM m")
    con.execute("CREATE OR REPLACE TABLE gold.mcp_backtest_predictions AS SELECT * FROM preds")
    con.execute("CREATE OR REPLACE TABLE gold.mcp_stage1_skill AS SELECT * FROM s1")
    con.close()
    return m


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(run().to_string(index=False))
