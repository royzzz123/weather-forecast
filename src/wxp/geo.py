"""Regions, grid cells and the cell -> region weight table.

Method (see docs/DESIGN.md, "Grid to region"):
  * a 0.25 deg grid node owns the square cell of +-0.125 deg around it
  * cells and regions are intersected in an equal-area (Albers) projection
  * w_area  = overlap km2                          (all variables)
  * w_land  = overlap km2 * land fraction of cell  (temperature, humidity, wind)
  * states are computed from their own polygon, not by averaging districts
Weights are computed once per (grid, boundary version) and stored; hourly
aggregation is then a join.
"""
from __future__ import annotations

import json
import logging

import geopandas as gpd
import numpy as np
import pandas as pd
from shapely.geometry import box

from . import config, lake

log = logging.getLogger(__name__)

B = config.BRONZE / "boundaries"
H = config.GRID_RES / 2


def grid_id(lat: float, lon: float, res: float = config.GRID_RES) -> int:
    """Integer id of a lattice node. The 0.1 deg (fine) lattice lives in a disjoint id range."""
    base = 0 if res == config.GRID_RES else FINE_ID_OFFSET
    return base + int(round(lat / res)) * 10000 + int(round(lon / res))


FINE_ID_OFFSET = 1_000_000_000
# 0.1 deg lattice (ECMWF IFS 9 km) only where small squares matter: small and coastal regions.
FINE_RES = 0.1
FINE_STATES = ["Goa", "Kerala"]
FINE_DISTRICTS = ["Mumbai", "Mumbai Suburban"]


def load_regions() -> gpd.GeoDataFrame:
    a1 = gpd.read_file(B / "gb_IND_ADM1_simplified.geojson")
    a2 = gpd.read_file(B / "gb_IND_ADM2_simplified.geojson")
    states = a1[a1.shapeName.isin(config.STATES)].copy()
    missing = set(config.STATES) - set(states.shapeName)
    if missing:
        raise ValueError(f"states not in boundary file: {missing}")

    # ADM2 has no parent field: assign each district to the state it overlaps most
    # (ADM1 is 2011 vintage, ADM2 is 2021, so edges do not match exactly).
    s_ea = states.to_crs(config.EQUAL_AREA_CRS)
    d_ea = a2.to_crs(config.EQUAL_AREA_CRS)
    d_ea = d_ea[d_ea.intersects(s_ea.union_all())]
    rows = []
    for _, d in d_ea.iterrows():
        ov = s_ea.geometry.intersection(d.geometry).area
        j = int(np.argmax(ov.values))
        share = ov.values[j] / d.geometry.area
        if share >= 0.5:
            rows.append((d.shapeID, states.iloc[j].shapeName, share))
    parent = pd.DataFrame(rows, columns=["shapeID", "state", "share_in_state"])
    dist = a2.merge(parent, on="shapeID")

    out = pd.concat(
        [
            pd.DataFrame(
                {
                    "region_id": "S:" + states.shapeISO,
                    "region_type": "state",
                    "name": states.shapeName,
                    "state": states.shapeName,
                    "share_in_state": 1.0,
                    "geometry": states.geometry,
                }
            ),
            pd.DataFrame(
                {
                    "region_id": "D:" + dist.shapeID,
                    "region_type": "district",
                    "name": dist.shapeName,
                    "state": dist.state,
                    "share_in_state": dist.share_in_state,
                    "geometry": dist.geometry,
                }
            ),
        ],
        ignore_index=True,
    )
    g = gpd.GeoDataFrame(out, geometry="geometry", crs=a1.crs)
    g["area_km2"] = g.to_crs(config.EQUAL_AREA_CRS).area / 1e6
    g["boundary_version"] = config.BOUNDARY["version"]
    g["boundary_source"] = config.BOUNDARY["source"]
    g["licence"] = np.where(
        g.region_type == "state", config.BOUNDARY["adm1_licence"], config.BOUNDARY["adm2_licence"]
    )
    return g


def build_cells(regions: gpd.GeoDataFrame, res: float = config.GRID_RES) -> gpd.GeoDataFrame:
    u = regions.union_all()
    minx, miny, maxx, maxy = u.bounds
    r, h = res, res / 2
    lats = np.arange(np.floor(miny / r) * r, maxy + r, r)
    lons = np.arange(np.floor(minx / r) * r, maxx + r, r)
    cells = [
        (round(la, 4), round(lo, 4), box(lo - h, la - h, lo + h, la + h)) for la in lats for lo in lons
    ]
    g = gpd.GeoDataFrame(cells, columns=["lat", "lon", "geometry"], crs="EPSG:4326")
    g = g[g.intersects(u)].reset_index(drop=True)
    g["grid_id"] = [grid_id(a, b, res) for a, b in zip(g.lat, g.lon)]
    g["grid"] = "g025" if res == config.GRID_RES else "g010"

    land = gpd.read_file(config.BRONZE / "landmask" / "ne_10m_land" / "ne_10m_land.shp")
    land = land[land.intersects(box(minx - 1, miny - 1, maxx + 1, maxy + 1))].union_all()
    ea = g.to_crs(config.EQUAL_AREA_CRS)
    land_ea = gpd.GeoSeries([land], crs="EPSG:4326").to_crs(config.EQUAL_AREA_CRS).iloc[0]
    g["cell_km2"] = ea.area / 1e6
    g["land_frac"] = (ea.intersection(land_ea).area / ea.area).clip(0, 1).round(4)
    return g


def build_weights(regions: gpd.GeoDataFrame, cells: gpd.GeoDataFrame) -> pd.DataFrame:
    r_ea = regions.to_crs(config.EQUAL_AREA_CRS)
    c_ea = cells.to_crs(config.EQUAL_AREA_CRS)
    ov = gpd.overlay(
        c_ea[["grid_id", "land_frac", "cell_km2", "geometry"]],
        r_ea[["region_id", "geometry"]],
        how="intersection",
        keep_geom_type=True,
    )
    ov["overlap_km2"] = ov.area / 1e6
    ov = ov[ov.overlap_km2 > 0.01]
    # mean terrain height of each region x cell overlap: the height the value should represent
    from . import dem
    mos = dem.Mosaic()
    ov_ll = ov.to_crs("EPSG:4326")
    ov["h_terrain_m"] = [mos.mean_in(g)[0] for g in ov_ll.geometry]
    # people living in each overlap (WorldPop 1 km): weights for the population-weighted columns
    from . import population
    try:
        pop = population.Raster()
        ov["pop"] = [pop.sum_in(g) for g in ov_ll.geometry]
    except StopIteration:
        log.warning("WorldPop raster not landed (python -m wxp.population); population weights left empty")
        ov["pop"] = np.nan
    w = ov[["region_id", "grid_id", "overlap_km2", "land_frac", "cell_km2", "h_terrain_m", "pop"]].copy()
    w["w_area"] = w.overlap_km2
    w["w_land"] = w.overlap_km2 * w.land_frac
    w["boundary_version"] = config.BOUNDARY["version"]
    return w.reset_index(drop=True)


def region_quality(regions: gpd.GeoDataFrame, w: pd.DataFrame) -> pd.DataFrame:
    """Per-region trust indicators derived purely from geometry."""
    def kish(x):
        x = np.asarray(x)
        return float(x.sum() ** 2 / (x**2).sum()) if len(x) else 0.0

    g = w.groupby("region_id")
    q = pd.DataFrame(
        {
            "n_cells": g.grid_id.nunique(),
            "n_eff_cells": g.w_area.apply(kish),
            "land_share": g.w_land.sum() / g.w_area.sum(),
            "median_cell_km2": g.cell_km2.median(),
            "population": g["pop"].sum(min_count=1) if "pop" in w else np.nan,
        }
    ).reset_index()
    q = regions[["region_id", "area_km2"]].merge(q, on="region_id", how="left")
    q["area_in_cells"] = q.area_km2 / q.median_cell_km2
    q["sub_grid"] = q.area_in_cells < 1.0
    # If almost no land-weighted mass, land weighting would divide by ~0: fall back.
    q["land_fallback"] = q.land_share < 0.05
    q["confidence"] = np.select(
        [q.area_in_cells < 1.0, q.area_in_cells < 4.0], ["low", "medium"], "high"
    )
    return q[["region_id", "population", "n_cells", "n_eff_cells", "land_share", "area_in_cells", "sub_grid", "land_fallback", "confidence"]]


def build_and_store() -> dict:
    regions = load_regions()
    cells = build_cells(regions)
    w = build_weights(regions, cells)
    w["grid"] = "g025"
    q = region_quality(regions, w)

    fine_regions = regions[regions.state.isin(FINE_STATES) | regions.name.isin(FINE_DISTRICTS)]
    fcells = build_cells(fine_regions, FINE_RES)
    fw = build_weights(fine_regions, fcells)
    fw["grid"] = "g010"
    cells = pd.concat([cells, fcells], ignore_index=True)
    w = pd.concat([w, fw], ignore_index=True)

    con = lake.connect()
    con.execute("CREATE SCHEMA IF NOT EXISTS silver")
    reg = pd.DataFrame(regions.drop(columns="geometry"))
    reg["geometry_wkt"] = regions.geometry.to_wkt()
    reg = reg.merge(q, on="region_id")
    cel = pd.DataFrame(cells.drop(columns="geometry"))
    # Full replace: these are pure functions of (boundary file, grid, land mask).
    con.execute("CREATE OR REPLACE TABLE silver.region AS SELECT * FROM reg")
    con.execute("CREATE OR REPLACE TABLE silver.grid_cell AS SELECT * FROM cel")
    con.execute("CREATE OR REPLACE TABLE silver.region_cell_weight AS SELECT * FROM w")
    con.close()

    # Sanity: districts should tile their state (different vintages -> not exactly).
    cover = (
        regions[regions.region_type == "district"].groupby("state").area_km2.sum()
        / regions[regions.region_type == "state"].set_index("name").area_km2
    )
    return {
        "regions": len(regions),
        "districts": int((regions.region_type == "district").sum()),
        "cells": cells.groupby("grid").size().to_dict(),
        "weights": w.groupby("grid").size().to_dict(),
        "district_coverage_of_state": {k: round(v, 4) for k, v in cover.items()},
        "low_confidence": q[q.confidence == "low"].merge(regions[["region_id", "name"]]).name.tolist(),
    }


if __name__ == "__main__":
    print(json.dumps(build_and_store(), indent=2))
