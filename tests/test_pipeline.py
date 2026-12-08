"""Tests that run without network. Warehouse-backed tests skip if `wxp geo`
has not been run yet."""
from __future__ import annotations

import json

import duckdb
import numpy as np
import pandas as pd
import pytest

from wxp import config, geo, lake, point, transform

HAS_WH = config.WAREHOUSE.exists()


def test_grid_id_roundtrip():
    assert geo.grid_id(19.0, 73.0) != geo.grid_id(19.0, 73.25)
    assert geo.grid_id(19.0000001, 72.9999999) == geo.grid_id(19.0, 73.0)


def test_status_rule():
    vt = pd.Series(pd.to_datetime(["2026-01-01", "2026-11-30"]))
    s = transform._status(vt, pd.Timestamp("2026-12-07").to_pydatetime(), None)
    assert list(s) == ["final", "preliminary"]
    assert list(transform._status(vt, pd.Timestamp("2026-12-07").to_pydatetime(), "final")) == ["final", "final"]


def test_reanalysis_current_prefers_final_then_latest(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "WAREHOUSE", tmp_path / "t.duckdb")
    con = lake.connect()
    transform.init(con)
    cols = ", ".join(["NULL"] * (len(config.VARS) - 1))
    for t2m, status, fetched, path in [
        (10, "preliminary", "2026-12-01", "a"),
        (11, "preliminary", "2026-12-02", "b"),  # newer preliminary
        (12, "final", "2026-11-30", "c"),        # older but final -> wins
    ]:
        con.execute(f"INSERT INTO silver.reanalysis_hist VALUES (1, TIMESTAMP '2026-11-27 00:00', {t2m}, {cols}, NULL, 'era5', '{status}', TIMESTAMP '{fetched}', '{path}')")
    assert con.execute("SELECT t2m_c FROM silver.reanalysis_current").fetchone()[0] == 12
    con.execute("DELETE FROM silver.reanalysis_hist WHERE status = 'final'")
    assert con.execute("SELECT t2m_c FROM silver.reanalysis_current").fetchone()[0] == 11


def test_bilinear_exact_for_linear_field(tmp_path, monkeypatch):
    """A field linear in lat/lon must be reproduced exactly between nodes."""
    from wxp import dem

    monkeypatch.setattr(config, "WAREHOUSE", tmp_path / "p.duckdb")
    monkeypatch.setattr(dem, "MOSAIC", tmp_path / "missing.npz")  # isolate interpolation from height correction
    con = lake.connect()
    transform.init(con)
    rows = []
    for la in (19.0, 19.25):
        for lo in (73.0, 73.25):
            vals = {v: None for v in config.VARS}
            vals["t2m_c"] = 2 * la + 3 * lo
            rows.append({"grid_id": geo.grid_id(la, lo), "valid_time": pd.Timestamp("2026-11-27"), **vals,
                         "cell_elev_m": None, "model": "era5", "status": "final", "fetched_at": pd.Timestamp("2026-12-01"), "bronze_path": "x"})
    df = pd.DataFrame(rows)
    con.execute("INSERT INTO silver.reanalysis_hist SELECT * FROM df")
    con.execute("CREATE SCHEMA IF NOT EXISTS silver; CREATE TABLE silver.grid_cell(grid_id BIGINT, land_frac DOUBLE)")
    res = point.weather_at(19.1, 73.2, "2026-11-27", "2026-11-27", con=con)
    assert res.t2m_c.iloc[0] == pytest.approx(2 * 19.1 + 3 * 73.2)
    assert res.method.iloc[0] == "bilinear"


@pytest.mark.skipif(not HAS_WH, reason="run `wxp geo` first")
def test_weights_tile_regions():
    con = lake.connect(read_only=True)
    r = con.execute(
        """SELECT r.name, w.grid, r.area_km2, sum(w.overlap_km2) AS covered
           FROM silver.region r JOIN silver.region_cell_weight w USING (region_id) GROUP BY ALL"""
    ).df()
    con.close()
    # overlaps must add back up to the polygon area (cells tile the plane)
    assert np.allclose(r.covered, r.area_km2, rtol=1e-3)


@pytest.mark.skipif(not HAS_WH, reason="run `wxp geo` first")
def test_small_districts_flagged():
    con = lake.connect(read_only=True)
    low = {n for (n,) in con.execute("SELECT name FROM silver.region WHERE confidence = 'low'").fetchall()}
    con.close()
    assert "Mumbai" in low


@pytest.mark.skipif(not HAS_WH, reason="needs warehouse with prices")
def test_mcp_features_use_only_the_past():
    from wxp import mcp

    try:
        df = mcp.build_frame()
    except duckdb.Error:
        pytest.skip("prices not ingested")
    con = lake.connect(read_only=True)
    p = con.execute("SELECT date, block, mcp FROM silver.iex_dam_15min").df()
    con.close()
    # mcp_d1 on day T must equal the price of T-1 (known before T's auction)
    x = df.dropna(subset=["mcp_d1"]).sample(min(200, len(df)), random_state=0)
    prev = p.assign(date=p.date + pd.Timedelta(days=1)).rename(columns={"mcp": "prev"})
    m = x.merge(prev, on=["date", "block"])
    assert np.allclose(m.mcp_d1, m.prev)
    # every input for day T was published before the 10:00 IST decision time on T-1
    runs = pd.Series(pd.date_range("2026-09-25", "2026-10-12", freq="6h"))
    for day in pd.date_range("2026-10-01", "2026-10-10", freq="D"):
        run = mcp.run_for_day(runs, day)
        assert run + pd.Timedelta(hours=transform.RUN_AVAILABLE_AFTER_H) <= mcp.decision_time(day)
        assert run == day - pd.Timedelta(days=2) + pd.Timedelta(hours=18)  # 8 h lag, 10:00 IST: the 18z run of T-2
        psp_day = mcp.latest_psp_day(day)
        assert psp_day + mcp.PSP_PUBLISH_UTC <= mcp.decision_time(day)
        assert psp_day == day - pd.Timedelta(days=3)


def test_undo_open_meteo_downscaling(tmp_path, monkeypatch):
    """Legacy values were moved to a 90 m DEM height at 6.5 K/km; reversing must give the cell value."""
    monkeypatch.setattr(config, "WAREHOUSE", tmp_path / "u.duckdb")
    con = lake.connect()
    transform.init(con)
    con.execute("INSERT INTO silver.cell_elevation VALUES (1, 'era5', 697.0)")
    df = pd.DataFrame({"grid_id": [1], "om_elev_m": [642.0], "t2m_c": [20.36], "d2m_c": [15.35]})
    out = transform._undo_om_downscaling(con, df, "era5", "x")
    # measured at 17.75N 73.75E: default 20.36 vs elevation=nan 20.00 (both rounded to 0.1 upstream)
    assert out.t2m_c.iloc[0] == pytest.approx(20.36 - 0.0065 * 55)
    assert out.cell_elev_m.iloc[0] == 697.0


@pytest.mark.skipif(not HAS_WH, reason="run `wxp build` first")
def test_height_correction_direction():
    """Terrain above the model cell must come out cooler, below it warmer."""
    con = lake.connect(read_only=True)
    d = con.execute("""SELECT region_name, avg(t2m_c - t2m_c_cell) AS delta, avg(terrain_m) AS terrain
                       FROM gold.region_actual_hourly WHERE region_name IN ('Idukki', 'Mumbai') GROUP BY 1""").df()
    con.close()
    assert d.set_index("region_name").loc["Idukki", "delta"] < -0.5
    assert abs(d.set_index("region_name").loc["Mumbai", "delta"]) < 0.2


def test_price_predictions_respect_the_cap():
    """The DAM clears in [0, 10000] Rs/MWh; a point forecast outside it is never better."""
    from wxp import mcp_daily

    rng = np.random.default_rng(0)
    n = 600
    tr = pd.DataFrame({"x": rng.normal(size=n), "date": pd.Timestamp("2026-01-01") + pd.to_timedelta(rng.integers(0, 60, n), "D")})
    tr["mcp"] = np.clip(6000 + 6000 * tr.x, 0, mcp_daily.CAP)
    te = pd.DataFrame({"x": [-5.0, 0.0, 5.0]})
    p = mcp_daily._fit_predict(tr, te, ["x"], capaware=True)
    assert p.min() >= 0 and p.max() <= mcp_daily.CAP
    assert p[2] == mcp_daily.CAP  # deep in the capped region the classifier says "cap"


def test_score_detects_a_real_improvement():
    """Day-block bootstrap + Diebold-Mariano: a model with half the error must test as better."""
    from wxp import mcp_daily

    rng = np.random.default_rng(1)
    days = pd.date_range("2026-01-01", periods=40)
    p = pd.DataFrame({"date": np.repeat(days, 96), "block": np.tile(np.arange(1, 97), 40)})
    p["mcp"] = 5000.0
    p["gbm_calendar"] = p.mcp + rng.normal(0, 800, len(p))
    p["better"] = p.mcp + rng.normal(0, 400, len(p))
    s = mcp_daily.score(p, ["gbm_calendar", "better"], n_boot=200).set_index("model")
    assert s.loc["better", "mae_paise_kwh"] < s.loc["gbm_calendar", "mae_paise_kwh"]
    assert s.loc["better", "dm_vs_ref_p"] < 0.01
    assert s.loc["better", "mae_ci_hi"] < s.loc["gbm_calendar", "mae_ci_lo"]
