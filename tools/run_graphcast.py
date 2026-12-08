"""Run DeepMind GraphCast from ECMWF open-data initial conditions, for one init time.

  python run_graphcast.py 2026-11-25 [small|operational] [steps]

Inputs (two times: t0-6h and t0) come from the ECMWF IFS 0.25 open-data mirror on GCS:
  pressure levels (13): t, z, u, v, w, q;  surface: 2t, msl, 10u, 10v;  static: lsm, z (orography)
  6-hour precipitation (small model only): tp from the run 6 h earlier, step 6h.
Only the GRIB messages needed are downloaded (HTTP range requests from the .index files).
Output: predictions cut to the India box, saved as NetCDF (out/graphcast_<model>_<init>.nc).
"""
from __future__ import annotations

import dataclasses
import functools
import json
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

import eccodes
import haiku as hk
import jax
import numpy as np
import requests
import xarray as xr
from weathernext.utils import autoregressive, casting, checkpoint, data_utils, normalization, rollout
from weathernext.weathernext1_graph import graphcast

HERE = Path(__file__).parent
MIRROR = "https://storage.googleapis.com/ecmwf-open-data"
LEVELS = [50, 100, 150, 200, 250, 300, 400, 500, 600, 700, 850, 925, 1000]
PL = {"t": "temperature", "z": "geopotential", "u": "u_component_of_wind", "v": "v_component_of_wind",
      "w": "vertical_velocity", "q": "specific_humidity"}
SFC = {"2t": "2m_temperature", "msl": "mean_sea_level_pressure", "10u": "10m_u_component_of_wind",
       "10v": "10m_v_component_of_wind"}
BOX = dict(lat=slice(5, 33), lon=slice(66, 90))  # India box for the saved output
PARAMS = {
    "small": "GraphCast_small - ERA5 1979-2015 - resolution 1.0 - pressure levels 13 - mesh 2to5 - precipitation input and output.npz",
    "operational": "GraphCast_operational - ERA5-HRES 1979-2021 - resolution 0.25 - pressure levels 13 - mesh 2to6 - precipitation output only.npz",
}
S = requests.Session()


def _get(url, **kw):
    for i in range(6):
        r = S.get(url, timeout=120, **kw)
        if r.status_code in (200, 206):
            return r
        time.sleep(3 * (i + 1))
    r.raise_for_status()


def fetch(run: datetime, step: int, want: list[tuple[str, str, int | None]]) -> dict:
    """Download selected GRIB messages; return {(param, level): 2-D array (lat 90..-90, lon -180..179.75)}."""
    base = f"{MIRROR}/{run:%Y%m%d}/{run:%H}z/ifs/0p25/oper/{run:%Y%m%d%H}0000-{step}h-oper-fc"
    cache = HERE / "grib" / f"{run:%Y%m%d%H}_{step}h.grib2"
    index = [json.loads(l) for l in _get(base + ".index").text.splitlines() if l.strip()]
    sel = []
    for levtype, param, level in want:
        hit = [r for r in index if r["param"] == param and r["levtype"] == levtype
               and (level is None or int(r.get("levelist", -1)) == level)]
        if not hit:
            raise KeyError(f"{param}/{levtype}/{level} not in {base}")
        sel.append(hit[0])
    if not cache.exists():
        cache.parent.mkdir(exist_ok=True)
        with cache.open("wb") as f:
            for r in sel:  # one range request per field (~0.5-2 MB each)
                f.write(_get(base + ".grib2", headers={"Range": f"bytes={r['_offset']}-{r['_offset'] + r['_length'] - 1}"}).content)
    out = {}
    with cache.open("rb") as f:
        while (gid := eccodes.codes_grib_new_from_file(f)) is not None:
            name = eccodes.codes_get(gid, "shortName")
            lvl = eccodes.codes_get(gid, "level") if eccodes.codes_get(gid, "typeOfLevel") == "isobaricInhPa" else None
            nj, ni = eccodes.codes_get(gid, "Nj"), eccodes.codes_get(gid, "Ni")
            out[(name, lvl)] = eccodes.codes_get_values(gid).reshape(nj, ni).astype(np.float32)
            eccodes.codes_release(gid)
    return out


def to_model_grid(a: np.ndarray, res: float) -> np.ndarray:
    """0.25 deg, lat 90..-90, lon -180..179.75  ->  `res` deg, lat -90..90, lon 0..360-res (point subsample)."""
    a = np.roll(a, a.shape[1] // 2, axis=1)  # lon -180.. -> 0..
    a = a[::-1, :]  # lat ascending
    k = int(round(res / 0.25))
    return a[::k, ::k]


def state_at(t: datetime, res: float, precip: bool) -> tuple[dict, dict]:
    """Analysis-like state at time t = step 0 of the run at t (+ 6 h precip from the run at t-6h)."""
    want = [("pl", p, l) for p in PL for l in LEVELS] + [("sfc", p, None) for p in SFC]
    f0 = fetch(t, 0, want + [("sfc", "lsm", None), ("sfc", "z", None)])
    fields = {PL[p]: np.stack([to_model_grid(f0[(p, l)], res) for l in LEVELS]) for p in PL}
    fields.update({SFC[p]: to_model_grid(f0[(p, None)], res) for p in SFC})
    if precip:  # tp is accumulated since run start, in metres: step 6 of the run 6 h earlier = last 6 h
        tp = fetch(t - timedelta(hours=6), 6, [("sfc", "tp", None)])
        fields["total_precipitation_6hr"] = to_model_grid(tp[("tp", None)], res)
    static = {"land_sea_mask": to_model_grid(f0[("lsm", None)], res),
              "geopotential_at_surface": to_model_grid(f0[("z", None)], res)}
    return fields, static


def build_batch(init: datetime, res: float, steps: int, precip: bool) -> xr.Dataset:
    t_prev, t0 = init - timedelta(hours=6), init
    (s_prev, static), (s0, _) = state_at(t_prev, res, precip), state_at(t0, res, precip)
    lat = np.arange(-90, 90 + res / 2, res, dtype=np.float32)
    lon = np.arange(0, 360, res, dtype=np.float32)
    n_t = 2 + steps
    times = np.array([np.timedelta64(6 * i, "h") for i in range(n_t)]).astype("timedelta64[ns]")
    dts = np.array([np.datetime64(t_prev + timedelta(hours=6 * i)) for i in range(n_t)]).astype("datetime64[ns]")
    data = {}
    for name, a0 in s0.items():
        a = np.full((1, n_t) + a0.shape, np.nan, dtype=np.float32)
        a[0, 0], a[0, 1] = s_prev[name], a0  # future steps stay NaN (targets template)
        dims = ("batch", "time", "level", "lat", "lon") if a0.ndim == 3 else ("batch", "time", "lat", "lon")
        data[name] = (dims, a)
    for name, a in static.items():
        data[name] = (("lat", "lon"), a)
    return xr.Dataset(data, coords={"lat": lat, "lon": lon, "level": np.array(LEVELS, dtype=np.int32),
                                    "time": times, "datetime": (("batch", "time"), dts[None])})


def main(init_s: str, which: str = "small", steps: int = 16):
    init = datetime.fromisoformat(init_s)
    with open(HERE / ("small.npz" if which == "small" else "operational.npz"), "rb") as f:
        ckpt = checkpoint.load(f, graphcast.CheckPoint)
    mc, tc = ckpt.model_config, ckpt.task_config
    res = 1.0 if which == "small" else 0.25
    precip_in = "total_precipitation_6hr" in tc.input_variables
    t = time.time()
    batch = build_batch(init, res, steps, precip_in)
    print(f"inputs built in {time.time() - t:.0f}s; grid {batch.sizes['lat']}x{batch.sizes['lon']}")
    inputs, targets, forcings = data_utils.extract_inputs_targets_forcings(
        batch, target_lead_times=slice("6h", f"{steps * 6}h"), **dataclasses.asdict(tc))

    stats = {n: xr.load_dataset(HERE / f"{n}.nc").compute() for n in ("diffs_stddev_by_level", "mean_by_level", "stddev_by_level")}

    def construct(mc, tc):
        p = graphcast.GraphCast(mc, tc)
        p = casting.Bfloat16Cast(p)
        p = normalization.InputsAndResiduals(p, **stats)
        return autoregressive.Predictor(p, gradient_checkpointing=True)

    @hk.transform_with_state
    def run_forward(inputs, targets_template, forcings):
        return construct(mc, tc)(inputs, targets_template=targets_template, forcings=forcings)

    fwd = jax.jit(lambda rng, inputs, targets_template, forcings: run_forward.apply(
        ckpt.params, {}, rng, inputs, targets_template, forcings)[0])
    t = time.time()
    pred = rollout.chunked_prediction(fwd, rng=jax.random.PRNGKey(0), inputs=inputs,
                                      targets_template=targets * np.nan, forcings=forcings)
    print(f"rollout {steps} steps in {time.time() - t:.0f}s")
    keep = ["2m_temperature", "10m_u_component_of_wind", "10m_v_component_of_wind", "total_precipitation_6hr",
            "mean_sea_level_pressure"]
    out = pred[keep].sel(**BOX).squeeze("batch", drop=True)
    out = out.assign_coords(valid_time=("time", [np.datetime64(init) + tt for tt in out.time.values]))
    out.attrs.update(model=ckpt.description[:200], init=init_s, source="ECMWF IFS open data (GCS mirror) initial conditions")
    (HERE / "out").mkdir(exist_ok=True)
    path = HERE / "out" / f"graphcast_{which}_{init:%Y%m%d%H}.nc"
    out.to_netcdf(path)
    print("wrote", path)


if __name__ == "__main__":
    main(sys.argv[1], *(sys.argv[2:3] or ["small"]), *(int(x) for x in sys.argv[3:4]))
