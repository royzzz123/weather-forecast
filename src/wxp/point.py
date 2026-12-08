"""Weather at an arbitrary point (a solar park, a city): bilinear interpolation
between the 4 surrounding 0.25 deg nodes, with trust metadata. Temperature and dewpoint
are moved from each node's model-cell height to the point's terrain height (Copernicus
DEM) before interpolating.

If one of the 4 nodes is missing (outside the acquired box), it falls back to
inverse-distance weighting over the nodes that exist, and says so.
"""
from __future__ import annotations

import pandas as pd

from . import config, geo, lake, transform

R = config.GRID_RES


def _corners(lat: float, lon: float):
    la0, lo0 = (lat // R) * R, (lon // R) * R
    fy, fx = (lat - la0) / R, (lon - lo0) / R
    return [
        (geo.grid_id(la0, lo0), (1 - fy) * (1 - fx)),
        (geo.grid_id(la0, lo0 + R), (1 - fy) * fx),
        (geo.grid_id(la0 + R, lo0), fy * (1 - fx)),
        (geo.grid_id(la0 + R, lo0 + R), fy * fx),
    ]


def weather_at(lat: float, lon: float, start: str, end: str, kind: str = "actual", as_of: str | None = None,
               con=None) -> pd.DataFrame:
    """kind='actual' -> reanalysis; kind='forecast' -> latest run available at `as_of`."""
    corners = pd.DataFrame(_corners(lat, lon), columns=["grid_id", "w"])
    own = con is None
    con = con or lake.connect(read_only=True)
    if kind == "actual":
        src = "SELECT grid_id, valid_time, status, cell_elev_m, " + ", ".join(config.VARS) + " FROM silver.reanalysis_current"
    else:
        if as_of is None:
            raise ValueError("forecast lookups need as_of (what was known when)")
        src = f"""SELECT grid_id, valid_time, run_time, lead_h, cell_elev_m, {', '.join(config.VARS)} FROM silver.forecast_hourly
                  WHERE model = 'ecmwf_ifs025' AND run_time + INTERVAL {transform.RUN_AVAILABLE_AFTER_H} HOUR <= TIMESTAMP '{as_of}'
                  QUALIFY row_number() OVER (PARTITION BY grid_id, valid_time ORDER BY run_time DESC) = 1"""
    df = con.execute(
        f"SELECT s.*, c.w FROM ({src}) s JOIN corners c USING (grid_id) "
        f"WHERE valid_time BETWEEN TIMESTAMP '{start}' AND TIMESTAMP '{end}'"
    ).df()
    lf = con.execute(
        "SELECT avg(land_frac) FROM silver.grid_cell WHERE grid_id IN (SELECT grid_id FROM corners)"
    ).fetchone()[0]
    if own:
        con.close()
    if df.empty:
        raise LookupError(f"no data around ({lat}, {lon}); point is outside the acquired grid")
    n_nodes = df.grid_id.nunique()
    from . import dem, transform
    try:
        h_pt = dem.Mosaic().at(lat, lon)
    except FileNotFoundError:
        h_pt = float("nan")
    if h_pt == h_pt:  # not NaN: correct each node to the point's terrain height
        dz = (h_pt - df.cell_elev_m).fillna(0)
        df["t2m_c"] = df.t2m_c - transform.LAPSE_T * dz
        df["d2m_c"] = df.d2m_c - transform.LAPSE_TD * dz
    out = []
    for t, g in df.groupby("valid_time"):
        w = g.w / g.w.sum()  # renormalise if a node is missing
        row = {"valid_time_utc": t, **{v: float((g[v] * w).sum()) if g[v].notna().all() else None for v in config.VARS}}
        if "status" in g:
            row["status"] = "preliminary" if (g.status == "preliminary").any() else "final"
        if "run_time" in g:
            row["run_time"] = g.run_time.max()
            row["lead_h"] = int(g.lead_h.max())
        out.append(row)
    res = pd.DataFrame(out)
    res["lat"], res["lon"] = lat, lon
    res["method"] = "bilinear" if n_nodes == 4 else f"renormalised over {n_nodes}/4 nodes"
    res["land_frac_nodes"] = lf
    res["terrain_m"] = h_pt  # None when the nodes are outside the region grid (e.g. MCP-only nodes)
    return res
