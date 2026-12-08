"""Grid-India daily Power Supply Position (PSP): state energy met / shortage.

Auxiliary source: links the weather product to demand (energy met per state)
and is a candidate MCP feature (all-India demand on T-2, published ~11:00 IST
on T-1, before DAM gate closure).

The listing API can return several files for the same report date (re-issued
reports). All are kept in bronze; silver keeps the latest by ModifiedOn.
"""
from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, timedelta

import pandas as pd
import requests

from . import config, lake

log = logging.getLogger(__name__)
API = "https://webapi.grid-india.in/api/v1/file"
CDN = "https://webcdn.grid-india.in/"
H = {"User-Agent": "Mozilla/5.0", "Content-Type": "application/json"}


def _fy(d: date) -> str:
    y = d.year if d.month >= 4 else d.year - 1
    return f"{y}-{str(y + 1)[-2:]}"


def _listing(year: int, month: int) -> list[dict]:
    d = date(year, month, 1)
    r = requests.post(API, json={"_source": "GRDW", "_type": "DAILY_PSP_REPORT", "_fileDate": _fy(d), "_month": f"{month:02d}"},
                      headers=H, timeout=60)
    r.raise_for_status()
    return r.json().get("retData", [])


def fetch_range(start: date, end: date) -> dict:
    months = sorted({(d.year, d.month) for d in (start + timedelta(days=i) for i in range((end - start).days + 2))})
    got, failed = 0, []
    have = {m["key"] for m in lake.manifest() if m["source"] == "psp"}
    for y, m in months:
        for rec in _listing(y, m):
            mt = re.match(r"(\d{2})\.(\d{2})\.(\d{2})_NLDC_PSP", rec.get("Title_", ""))
            if not mt or "excel" not in rec.get("MimeType", "") and "xls" not in rec.get("FilePath", ""):
                continue
            d = date(2000 + int(mt[3]), int(mt[2]), int(mt[1]))
            if not (start <= d <= end):
                continue
            key = f"{d}/id={rec['Id']}"
            if key in have:
                continue
            try:
                r = requests.get(CDN + rec["FilePath"], headers=H, timeout=60)
                r.raise_for_status()
                lake.land("psp", key, r.content, rec["FilePath"].rsplit(".", 1)[-1],
                          {"url": CDN + rec["FilePath"], "report_date": str(d), "record": rec})
                got += 1
            except Exception as e:
                failed.append(key)
                log.error("psp %s failed: %s", key, e)
    return {"downloaded": got, "failed": failed}


def fetch_recent(days: int = 3) -> dict:
    t = datetime.utcnow().date()
    return fetch_range(t - timedelta(days=days), t)


def _parse(path) -> pd.DataFrame:
    raw = pd.read_excel(path, sheet_name="MOP_E", header=None)
    col1 = raw[1].astype(str)
    start = raw.index[raw[0].astype(str).str.contains("Power Supply Position in States", na=False)
                      | col1.str.contains("Power Supply Position in States", na=False)]
    i0 = int(start[0]) if len(start) else 19
    rows = []
    for i in range(i0 + 1, min(i0 + 60, len(raw))):
        state = str(raw.iat[i, 1]).strip()
        try:
            em = float(raw.iat[i, 4])
        except (TypeError, ValueError):
            continue
        if not state or state == "nan" or state.lower().startswith(("state", "bulk")):
            continue
        rows.append({
            "state": state,
            "max_demand_met_mw": pd.to_numeric(raw.iat[i, 2], errors="coerce"),
            "shortage_at_max_mw": pd.to_numeric(raw.iat[i, 3], errors="coerce"),
            "energy_met_mu": em,
            "energy_shortage_mu": pd.to_numeric(raw.iat[i, 8], errors="coerce"),
        })
        if state.lower().startswith("total") or len(rows) > 45:
            break
    return pd.DataFrame(rows)


DAILY_ROWS = {  # label prefix in the "All India and Regional level" block -> column
    "Demand Met during Evening Peak": "evening_peak_mw",
    "Energy Met": "energy_met_mu",
    "Hydro Gen": "hydro_mu",
    "Wind Gen": "wind_mu",
    "Solar Gen": "solar_mu",
    "Energy Shortage": "energy_shortage_mu",
    "Maximum Demand Met During the Day": "max_demand_mw",
}


def _parse_allindia(path) -> dict:
    """All-India daily totals (section A, TOTAL column). Present in every report layout since
    2023, unlike the 15-minute TimeSeries sheet (from mid-2026)."""
    raw = pd.read_excel(path, sheet_name="MOP_E", header=None)
    head = raw.index[raw.apply(lambda r: r.astype(str).str.strip().eq("TOTAL").any(), axis=1)][0]
    col = int(raw.loc[head].astype(str).str.strip().eq("TOTAL").values.nonzero()[0][0])
    out = {}
    for i in range(head + 1, head + 14):
        label = str(raw.iat[i, 0]).strip()
        for prefix, name in DAILY_ROWS.items():
            if label.startswith(prefix) and name not in out:
                out[name] = pd.to_numeric(raw.iat[i, col], errors="coerce")
    return out


TS_COLS = {"demand_mw": "DEMAND", "wind_mw": "WIND", "solar_mw": "SOLAR", "hydro_mw": "HYDRO",
           "thermal_mw": "THERMAL", "gas_mw": "GAS", "net_demand_mw": "NET DEMAND"}


def _parse_timeseries(path) -> pd.DataFrame:
    """15-minute all-India SCADA series (sheet TimeSeries): demand met and generation by source.
    Header labels are matched by keyword because Grid-India adds columns over time."""
    raw = pd.read_excel(path, sheet_name="TimeSeries", header=None)
    hdr_row = raw.index[raw[0].astype(str).str.strip().str.upper() == "TIME"][0]
    hdr = [str(h).upper().replace("\n", " ") for h in raw.iloc[hdr_row]]
    col = {}
    for key, word in TS_COLS.items():
        hits = [i for i, h in enumerate(hdr) if h.startswith(word) or (word == "DEMAND" and h.startswith("DEMAND"))]
        if key == "demand_mw":
            hits = [i for i, h in enumerate(hdr) if h.startswith("DEMAND")]
        if hits:
            col[key] = hits[0]
    body = raw.iloc[hdr_row + 2: hdr_row + 2 + 96]
    out = pd.DataFrame({"block": range(1, len(body) + 1)})
    for key, i in col.items():
        out[key] = pd.to_numeric(body[i].values, errors="coerce")
    return out


def ingest() -> int:
    frames, series, daily = [], [], []
    for m in lake.manifest():
        if m["source"] != "psp":
            continue
        try:
            ts = _parse_timeseries(config.BRONZE / m["path"])
            ts["date"] = pd.Timestamp(m["report_date"])
            ts["modified_on"] = pd.to_datetime(m["record"].get("ModifiedOn"), format="%d-%m-%Y %H:%M", errors="coerce")
            ts["file_id"] = m["record"]["Id"]
            series.append(ts)
        except Exception as e:  # older layouts: keep the state table even if the series fails
            log.warning("timeseries %s: %s", m["path"], e)
        try:
            daily.append({"date": pd.Timestamp(m["report_date"]), **_parse_allindia(config.BRONZE / m["path"]),
                          "modified_on": pd.to_datetime(m["record"].get("ModifiedOn"), format="%d-%m-%Y %H:%M", errors="coerce"),
                          "file_id": m["record"]["Id"]})
        except Exception as e:
            log.warning("all-India daily %s: %s", m["path"], e)
        df = _parse(config.BRONZE / m["path"])
        df["report_date"] = pd.Timestamp(m["report_date"])
        df["modified_on"] = pd.to_datetime(m["record"].get("ModifiedOn"), format="%d-%m-%Y %H:%M", errors="coerce")
        df["file_id"] = m["record"]["Id"]
        frames.append(df)
    if not frames:
        return 0
    all_ = pd.concat(frames, ignore_index=True)
    con = lake.connect()
    con.execute("CREATE SCHEMA IF NOT EXISTS silver")
    con.execute("CREATE OR REPLACE TABLE silver.psp_state_daily_hist AS SELECT * FROM all_")
    con.execute(
        """CREATE OR REPLACE VIEW silver.psp_state_daily AS
           SELECT * FROM silver.psp_state_daily_hist
           QUALIFY row_number() OVER (PARTITION BY report_date, state ORDER BY modified_on DESC, file_id DESC) = 1"""
    )
    if daily:
        alld = pd.DataFrame(daily)
        con.execute("CREATE OR REPLACE TABLE silver.psp_allindia_daily_hist AS SELECT * FROM alld")
        con.execute(
            """CREATE OR REPLACE VIEW silver.psp_allindia_daily AS
               SELECT * EXCLUDE (modified_on, file_id) FROM silver.psp_allindia_daily_hist
               QUALIFY row_number() OVER (PARTITION BY date ORDER BY modified_on DESC, file_id DESC) = 1"""
        )
    if series:
        allts = pd.concat(series, ignore_index=True)
        con.execute("CREATE OR REPLACE TABLE silver.psp_allindia_15min_hist AS SELECT * FROM allts")
        con.execute(
            """CREATE OR REPLACE VIEW silver.psp_allindia_15min AS
               SELECT * EXCLUDE (modified_on, file_id) FROM silver.psp_allindia_15min_hist
               QUALIFY row_number() OVER (PARTITION BY date, block ORDER BY modified_on DESC, file_id DESC) = 1"""
        )
    n = con.execute("SELECT count(*) FROM silver.psp_state_daily").fetchone()[0]
    con.close()
    return n


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    print(json.dumps(fetch_range(config.PERIOD_START, config.PERIOD_END), default=str))
    print(ingest())
