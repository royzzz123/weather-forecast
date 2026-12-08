"""Static configuration: scope, sources, paths.

Everything that changes the *meaning* of the data (period, states, grid, models)
lives here so a requirement change is a one-line edit.
"""
from __future__ import annotations

import os
from datetime import date
from pathlib import Path

ROOT = Path(os.environ.get("WXP_ROOT", Path(__file__).resolve().parents[2]))
DATA = Path(os.environ.get("WXP_DATA", ROOT / "data"))
BRONZE = DATA / "bronze"
WAREHOUSE = DATA / "warehouse.duckdb"
GOLD_EXPORT = DATA / "gold"

# ---- scope ---------------------------------------------------------------
STATES = ["Maharashtra", "Goa", "Kerala"]  # coastal megacity / small+hilly / long coast+ghats
PERIOD_START = date(2026, 11, 24)  # inclusive, UTC days
PERIOD_END = date(2026, 11, 30)  # inclusive
RUN_LOOKBACK_DAYS = 3  # forecast runs from PERIOD_START-3 .. PERIOD_END
FORECAST_DAYS = 4  # each run reaches >= 3 days ahead (96 h)
RUN_HOUR_UTC = 0

GRID_RES = 0.25  # ERA5 and ECMWF IFS 0.25 share this lattice (multiples of 0.25 deg)
EQUAL_AREA_CRS = "+proj=aea +lat_0=22 +lon_0=80 +lat_1=12 +lat_2=28 +datum=WGS84 +units=m"

# ---- sources -------------------------------------------------------------
OM_ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
OM_SINGLE_RUN = "https://single-runs-api.open-meteo.com/v1/forecast"
# Forecasts as issued N days before each valid time, stitched into a continuous series: years
# of ex-ante weather for model training at a fraction of the cost of individual runs.
OM_PREVIOUS_RUNS = "https://previous-runs-api.open-meteo.com/v1/forecast"
LAGGED_VARS = ["temperature_2m", "dewpoint_2m", "precipitation", "cloud_cover", "shortwave_radiation", "wind_speed_100m"]
REANALYSIS_MODEL = "era5"
FORECAST_MODEL = "ecmwf_ifs025"
OM_VARS = [
    "temperature_2m",
    "dewpoint_2m",
    "relative_humidity_2m",
    "wind_speed_10m",
    "wind_speed_100m",
    "precipitation",
    "cloud_cover",
    "shortwave_radiation",
]
# Open-Meteo name -> canonical column (units fixed by request params below)
VAR_MAP = {
    "temperature_2m": "t2m_c",
    "dewpoint_2m": "d2m_c",
    "relative_humidity_2m": "rh2m_pct",
    "wind_speed_10m": "ws10_ms",
    "wind_speed_100m": "ws100_ms",
    "precipitation": "precip_mm",  # sum over the preceding hour
    "cloud_cover": "cloud_pct",
    "shortwave_radiation": "ghi_wm2",  # mean over the preceding hour
}
VARS = list(VAR_MAP.values())
# Variables where sea cells are down-weighted by land fraction (see design doc).
LAND_WEIGHTED_VARS = {"t2m_c", "d2m_c", "rh2m_pct", "ws10_ms", "ws100_ms"}
# Plausible physical ranges for DQ checks.
VALID_RANGE = {
    "t2m_c": (-30, 55),
    "d2m_c": (-40, 35),
    "rh2m_pct": (0, 100),
    "ws10_ms": (0, 60),
    "ws100_ms": (0, 80),
    "precip_mm": (0, 300),
    "cloud_pct": (0, 100),
    "ghi_wm2": (0, 1400),
}
# ERA5 is first published as preliminary "ERA5T" ~5 days behind real time and
# only becomes final ~2-3 months later. Open-Meteo does not flag which is which,
# so status is derived from the age of the data at fetch time.
ERA5_FINAL_AFTER_DAYS = 90

OM_BATCH = 100  # locations per request
OM_PAUSE_PER_LOC_S = 0.15  # free tier: 600 weighted calls/min and one location ~ one call

BOUNDARY = {
    "source": "geoBoundaries gbOpen",
    "adm1_licence": "CC BY 2.5 IN (DataMeet)",
    "adm2_licence": "ODbL 1.0 (Pathways / lgdirectory.gov.in)",
    "adm1_year": 2011,
    "adm2_year": 2021,
    "version": "gb-IND-ADM1-2011_ADM2-2021",
}

IEX_DAM = "https://www.iexindia.com/api/v1/dam/market-snapshot"

# Points used as MCP weather features (demand centres, solar & wind clusters).
# These go through the same point lookup a user would use for a solar park.
MCP_POINTS = {
    "delhi": (28.61, 77.21),
    "mumbai": (19.08, 72.88),
    "chennai": (13.08, 80.27),
    "kolkata": (22.57, 88.36),
    "bengaluru": (12.97, 77.59),
    "ahmedabad": (23.03, 72.58),
    "lucknow": (26.85, 80.95),
    "hyderabad": (17.39, 78.49),
    "bhadla_solar_rj": (27.54, 71.92),
    "pavagada_solar_ka": (14.25, 77.45),
    "kutch_wind_gj": (23.25, 69.67),
    "muppandal_wind_tn": (8.25, 77.55),
}
MCP_DEMAND_POINTS = ["delhi", "mumbai", "chennai", "kolkata", "bengaluru", "ahmedabad", "lucknow", "hyderabad"]
MCP_SOLAR_POINTS = ["bhadla_solar_rj", "pavagada_solar_ka"]
MCP_WIND_POINTS = ["kutch_wind_gj", "muppandal_wind_tn"]
MCP_TRAIN_START = date(2026, 7, 1)
MCP_TRAIN_END = date(2026, 12, 6)
