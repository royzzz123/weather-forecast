"""Terrain height from Copernicus DEM GLO-90 (90 m, public on AWS, no login).

Bronze: the 1x1 degree COG tiles that touch the states in scope (sea tiles do not exist upstream).
Derived: a ~1 km (0.01 deg) mean-height mosaic used to compute
  * h_terrain_m for every region x cell overlap (feeds the height correction),
  * terrain height at stations and points.
"""
from __future__ import annotations

import logging
import math
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import requests

from . import config, lake

log = logging.getLogger(__name__)
BUCKET = "https://copernicus-dem-90m.s3.amazonaws.com"
RES = 0.01  # mosaic resolution (deg)
MOSAIC = config.DATA / "derived" / "dem_mosaic_0p01.npz"


def _tile_name(lat: int, lon: int) -> str:
    ns, ew = ("N" if lat >= 0 else "S"), ("E" if lon >= 0 else "W")
    base = f"Copernicus_DSM_COG_30_{ns}{abs(lat):02d}_00_{ew}{abs(lon):03d}_00_DEM"
    return f"{base}/{base}.tif"


def tiles_needed() -> list[tuple[int, int]]:
    from shapely import wkt
    from shapely.geometry import box

    con = lake.connect(read_only=True)
    geoms = [wkt.loads(g) for (g,) in con.execute("SELECT geometry_wkt FROM silver.region WHERE region_type = 'state'").fetchall()]
    con.close()
    u = geoms[0].union(geoms[1]).union(geoms[2]) if len(geoms) == 3 else geoms[0]
    minx, miny, maxx, maxy = u.bounds
    out = []
    for lat in range(math.floor(miny) - 1, math.ceil(maxy) + 1):
        for lon in range(math.floor(minx) - 1, math.ceil(maxx) + 1):
            if u.buffer(0.3).intersects(box(lon, lat, lon + 1, lat + 1)):
                out.append((lat, lon))
    return out


def fetch() -> dict:
    have = {m["key"] for m in lake.manifest() if m["source"] == "dem"}

    def one(t):
        key = f"glo90/{t[0]}_{t[1]}"
        if key in have:
            return "skip"
        url = f"{BUCKET}/{_tile_name(*t)}"
        r = requests.get(url, timeout=180)
        if r.status_code == 404:  # all-sea tile: not produced upstream
            return "sea"
        r.raise_for_status()
        lake.land("dem", key, r.content, "tif", {"url": url, "tile": t, "product": "Copernicus GLO-90"})
        return "ok"

    with ThreadPoolExecutor(6) as ex:
        res = list(ex.map(one, tiles_needed()))
    return {k: res.count(k) for k in set(res)}


def build_mosaic() -> dict:
    """Average every tile down to 0.01 deg and stitch: array[lat_idx, lon_idx], NaN over sea."""
    import rasterio
    from rasterio.enums import Resampling

    tiles = [m for m in lake.manifest() if m["source"] == "dem"]
    lats = [m["tile"][0] for m in tiles]
    lons = [m["tile"][1] for m in tiles]
    lat0, lat1, lon0, lon1 = min(lats), max(lats) + 1, min(lons), max(lons) + 1
    n = int(round(1 / RES))
    grid = np.full(((lat1 - lat0) * n, (lon1 - lon0) * n), np.nan, dtype=np.float32)
    for m in tiles:
        lat, lon = m["tile"]
        with rasterio.open(config.BRONZE / m["path"]) as src:
            a = src.read(1, out_shape=(n, n), resampling=Resampling.average).astype(np.float32)
            if src.nodata is not None:
                a[a == src.nodata] = np.nan
        r0 = (lat1 - lat - 1) * n  # rows top-down (north first)
        c0 = (lon - lon0) * n
        grid[r0:r0 + n, c0:c0 + n] = a
    MOSAIC.parent.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(MOSAIC, h=grid, north=lat1, west=lon0, res=RES)
    return {"shape": grid.shape, "north": lat1, "west": lon0, "tiles": len(tiles)}


class Mosaic:
    def __init__(self):
        z = np.load(MOSAIC)
        self.h, self.north, self.west, self.res = z["h"], float(z["north"]), float(z["west"]), float(z["res"])
        # pixel-centre coordinates
        self.lat = self.north - (np.arange(self.h.shape[0]) + 0.5) * self.res
        self.lon = self.west + (np.arange(self.h.shape[1]) + 0.5) * self.res

    def at(self, lat: float, lon: float) -> float:
        r = int((self.north - lat) / self.res)
        c = int((lon - self.west) / self.res)
        if 0 <= r < self.h.shape[0] and 0 <= c < self.h.shape[1]:
            v = self.h[r, c]
            return float(v) if np.isfinite(v) else 0.0
        return float("nan")

    def mean_in(self, geom) -> tuple[float, int]:
        """Mean terrain height of land pixels whose centre lies inside geom (EPSG:4326)."""
        from shapely import contains_xy

        minx, miny, maxx, maxy = geom.bounds
        rs = np.where((self.lat >= miny) & (self.lat <= maxy))[0]
        cs = np.where((self.lon >= minx) & (self.lon <= maxx))[0]
        if not len(rs) or not len(cs):
            return float("nan"), 0
        LON, LAT = np.meshgrid(self.lon[cs], self.lat[rs])
        inside = contains_xy(geom, LON, LAT)
        vals = self.h[np.ix_(rs, cs)][inside]
        vals = vals[np.isfinite(vals)]
        if not len(vals):  # tiny sliver: use the nearest pixel
            c = geom.representative_point()
            return self.at(c.y, c.x), 0
        return float(vals.mean()), int(len(vals))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(fetch())
    print(build_mosaic())
