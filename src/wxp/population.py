"""WorldPop 2020 population (1 km, UN-adjusted) for population-weighted weather.

Area weighting answers "what was the weather over this district"; population weighting
answers "what weather did the people of this district experience", which is what drives
electricity demand (air-conditioning follows people, not hectares). The raster is landed in
bronze like any other source; each region x cell overlap gets the population whose pixel
centre falls inside it.
"""
from __future__ import annotations

import io
import logging

import numpy as np
import requests

from . import config, lake

log = logging.getLogger(__name__)
URL = "https://data.worldpop.org/GIS/Population/Global_2000_2020_1km_UNadj/2020/IND/ind_ppp_2020_1km_Aggregated_UNadj.tif"
KEY = "IND/2020/ppp_1km_UNadj"


def fetch() -> str:
    have = [m for m in lake.manifest() if m["source"] == "worldpop" and m["key"] == KEY]
    if have:
        return have[-1]["path"]
    r = requests.get(URL, timeout=300)
    r.raise_for_status()
    return str(lake.land("worldpop", KEY, r.content, "tif", {"url": URL, "dataset": "WorldPop 2020 1km UN-adjusted"}))


class Raster:
    def __init__(self):
        import rasterio

        path = next(m["path"] for m in reversed(lake.manifest()) if m["source"] == "worldpop" and m["key"] == KEY)
        with rasterio.open(config.BRONZE / path) as src:
            a = src.read(1).astype("float64")
            nodata = src.nodata
            t = src.transform
        a[(a == nodata) | ~np.isfinite(a) | (a < 0)] = 0.0
        self.pop, self.res, self.west, self.north = a, t.a, t.c, t.f
        self.lat = self.north - (np.arange(a.shape[0]) + 0.5) * abs(t.e)
        self.lon = self.west + (np.arange(a.shape[1]) + 0.5) * t.a

    def sum_in(self, geom) -> float:
        """People whose 1 km pixel centre lies inside geom (EPSG:4326)."""
        from shapely import contains_xy

        minx, miny, maxx, maxy = geom.bounds
        rs = np.where((self.lat >= miny) & (self.lat <= maxy))[0]
        cs = np.where((self.lon >= minx) & (self.lon <= maxx))[0]
        if not len(rs) or not len(cs):
            return 0.0
        LON, LAT = np.meshgrid(self.lon[cs], self.lat[rs])
        return float(self.pop[np.ix_(rs, cs)][contains_xy(geom, LON, LAT)].sum())

    def by_node(self, res: float = config.GRID_RES) -> "np.ndarray":
        """Population summed onto the res-degree lattice: rows of (lat, lon, people)."""
        LAT = np.round(self.lat / res) * res
        LON = np.round(self.lon / res) * res
        import pandas as pd

        r, c = np.nonzero(self.pop)
        df = pd.DataFrame({"lat": LAT[r], "lon": LON[c], "pop": self.pop[r, c]})
        return df.groupby(["lat", "lon"], as_index=False)["pop"].sum()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(fetch())


def demand_nodes(max_per_state: int = 3, min_state_pop: float = 8e6) -> "pd.DataFrame":
    """Population-weighted weather nodes for electricity demand, per state.

    Every state above `min_state_pop` gets 1-3 of its most populous 0.25 deg nodes (one per
    ~40 M people); each node carries the people living within its cell so the state's
    temperature is a population-weighted mean, and states sum to an all-India value weighted
    by population. Replaces a hand-picked list of 8 metros."""
    import geopandas as gpd
    import pandas as pd

    from . import geo

    a1 = gpd.read_file(geo.B / "gb_IND_ADM1_simplified.geojson")[["shapeName", "geometry"]]
    n = Raster().by_node()
    pts = gpd.GeoDataFrame(n, geometry=gpd.points_from_xy(n.lon, n.lat), crs="EPSG:4326")
    pts = gpd.sjoin(pts, a1, predicate="within", how="inner").rename(columns={"shapeName": "state"})
    state_pop = pts.groupby("state")["pop"].sum()
    rows = []
    for st, p in state_pop[state_pop >= min_state_pop].sort_values(ascending=False).items():
        k = int(np.clip(round(p / 40e6), 1, max_per_state))
        top = pts[pts.state == st].nlargest(k, "pop")
        for r in top.itertuples():
            rows.append({"state": st, "lat": float(r.lat), "lon": float(r.lon), "node_pop": float(r.pop), "state_pop": float(p)})
    out = pd.DataFrame(rows)
    # within a state, nodes stand for the whole state in proportion to their own population
    out["w_in_state"] = out.node_pop / out.groupby("state").node_pop.transform("sum")
    out["w_national"] = out.w_in_state * out.state_pop / out.drop_duplicates("state").state_pop.sum()
    return out
