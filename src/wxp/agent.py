"""A small agent that answers questions from the curated (gold/silver) data and
always states the quality limits that apply to its answer.

Tools are read-only: SQL against the warehouse (SELECT only, read-only
connection, row cap), point lookup, and a data-quality summary. The model never
sees bronze files or writes anything.

LLM provider (env):
  WXP_LLM=zai        (default) GLM on Z.ai, OpenAI-compatible API, needs ZAI_API_KEY
  WXP_LLM=anthropic  Claude, needs ANTHROPIC_API_KEY
  WXP_LLM_MODEL      overrides the model (defaults: glm-5.4 / claude-opus-5)
Keys are read from the environment or a git-ignored .env file.
"""
from __future__ import annotations

import json
import os
import re
import time

import requests

from . import config, lake, point

MAX_ROWS = 200
MAX_STEPS = 12
ZAI_URL = "https://api.z.ai/api/paas/v4/chat/completions"

SYSTEM = """You answer questions about Indian weather and power data using ONLY the tools.

Data you can query (DuckDB SQL, UTC timestamps unless a column says _ist):
- gold.region_actual_hourly: hourly reanalysis (ERA5) per district/state for Maharashtra, Goa, Kerala,
  2026-11-24..30. Columns: region_id, region_name, region_type (state|district), state, valid_time_utc,
  valid_time_ist, t2m_c, d2m_c, rh2m_pct, ws10_ms, ws100_ms, precip_mm, cloud_pct, ghi_wm2,
  status (preliminary|final), coverage, n_eff_cells, confidence (low|medium|high), land_fallback.
- gold.region_forecast_hourly: every ECMWF IFS 0.25 run x region x hour (run_time, lead_h, available_at, same weather columns).
- gold.forecast_as_of(ts): table macro, e.g. SELECT * FROM gold.forecast_as_of(TIMESTAMP '2026-11-26 12:00'):
  the latest run that was available at ts (use for "what was forecast at the time").
- gold.forecast_verification: region_id, region_name, variable, lead_day, n, bias, mae, rmse.
- silver.psp_state_daily: Grid-India daily energy_met_mu, max_demand_met_mw, energy_shortage_mu by state, report_date.
- silver.iex_dam_15min: IEX day-ahead prices (mcp in Rs/MWh) per 15-minute block, date + block (IST).
- gold.mcp_backtest_metrics: MCP forecast model comparison.
Units: degC, %, m/s, mm per hour, W/m2.
How values are built (state this correctly when it matters): a district or state value is an
area-weighted average of every 0.25 deg ERA5 cell it overlaps (sea cells down-weighted for
temperature, humidity and wind). Only weather_at_point interpolates between grid points.

Rules:
1. Look the numbers up; never guess. Prefer one precise SQL query over many.
2. End every answer with one final paragraph starting "Data limits:" naming what applies: preliminary ERA5,
   low-confidence regions (Mumbai and Mumbai Suburban are smaller than one ~27 km grid cell),
   forecast lead time, boundary vintage (districts 2021, states 2011), the 7-day window,
   or that a point value is interpolated from a 0.25 deg grid.
3. Forecast-vs-ERA5 error (gold.forecast_verification) measures forecast skill, not the uncertainty
   of ERA5 itself; do not present it as the error bar of a reanalysis value.
4. If the data cannot answer the question, say so plainly. Keep answers short: a direct answer, a small
   table if useful, then the Data limits paragraph."""


# ------------------------------------------------------------------ tools
def run_sql(query: str) -> str:
    q = query.strip().rstrip(";")
    if not re.match(r"(?is)^\s*(select|with)\b", q) or ";" in q:
        return "error: only a single SELECT statement is allowed"
    con = lake.connect(read_only=True)
    try:
        df = con.execute(f"SELECT * FROM ({q}) LIMIT {MAX_ROWS + 1}").df()
    except Exception as e:
        return f"error: {e}"
    finally:
        con.close()
    note = f" (truncated to {MAX_ROWS} rows)" if len(df) > MAX_ROWS else ""
    return df.head(MAX_ROWS).to_json(orient="records", date_format="iso") + note


def weather_at_point(lat: float, lon: float, start_utc: str, end_utc: str) -> str:
    try:
        df = point.weather_at(lat, lon, start_utc, end_utc)
    except LookupError as e:
        return f"error: {e}"
    return df.to_json(orient="records", date_format="iso")


def data_quality_summary() -> str:
    con = lake.connect(read_only=True)
    out = {
        "dq_issues": con.execute(
            "SELECT check_name, detail, sum(n) AS n FROM silver.dq_issue GROUP BY 1, 2 ORDER BY 3 DESC LIMIT 20"
        ).df().to_dict("records"),
        "low_confidence_regions": con.execute(
            "SELECT name, round(area_in_cells, 2) AS area_in_cells FROM silver.region WHERE confidence = 'low'"
        ).df().to_dict("records"),
        "status_by_day": con.execute(
            "SELECT CAST(valid_time_utc AS DATE) AS day, string_agg(DISTINCT status, ',') AS status "
            "FROM gold.region_actual_hourly GROUP BY 1 ORDER BY 1"
        ).df().astype(str).to_dict("records"),
    }
    con.close()
    return json.dumps(out, default=str)


TOOLS = {
    "run_sql": (run_sql, "Run one read-only DuckDB SELECT against the warehouse; returns up to 200 rows as JSON.",
                {"query": {"type": "string", "description": "A single SELECT (or WITH ... SELECT) statement."}}, ["query"]),
    "weather_at_point": (weather_at_point, "Hourly reanalysis weather at any lat/lon (bilinear between 0.25 deg nodes).",
                         {"lat": {"type": "number"}, "lon": {"type": "number"},
                          "start_utc": {"type": "string", "description": "YYYY-MM-DD HH:MM"},
                          "end_utc": {"type": "string", "description": "YYYY-MM-DD HH:MM"}},
                         ["lat", "lon", "start_utc", "end_utc"]),
    "data_quality_summary": (data_quality_summary, "Data-quality findings, low-confidence regions, preliminary/final status by day.",
                             {}, []),
}


def _call(name: str, args_json: str) -> str:
    if name not in TOOLS:
        return f"error: unknown tool {name}"
    try:
        args = json.loads(args_json or "{}")
    except json.JSONDecodeError as e:
        return f"error: arguments are not valid JSON ({e})"
    try:
        return TOOLS[name][0](**args)
    except TypeError as e:
        return f"error: bad arguments ({e})"


def _summary(out: str) -> str:
    """One short line about a tool result, for the live progress feed."""
    if out.startswith("error"):
        return out[:160]
    try:
        v = json.loads(out.split(" (truncated")[0])
    except json.JSONDecodeError:
        return f"{len(out)} characters"
    if isinstance(v, list):
        return f"{len(v)} row{'s' if len(v) != 1 else ''}" + (" (truncated)" if "(truncated" in out else "")
    return "summary loaded"


def _run_step(name: str, args: str, steps: list, emit) -> str:
    emit({"type": "tool_start", "tool": name, "args": args})
    t0 = time.monotonic()
    out = _call(name, args)
    steps.append({"tool": name, "args": args, "result": out[:600]})
    emit({"type": "tool_done", "tool": name, "ok": not out.startswith("error"), "summary": _summary(out),
          "ms": round((time.monotonic() - t0) * 1000)})
    return out


def _noop(_event: dict) -> None:
    pass


# ------------------------------------------------------------------ providers
def _load_env() -> None:
    env = config.ROOT / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                os.environ.setdefault(k.strip(), v.strip())


def _answer_zai(question: str, model: str, steps: list, emit=_noop) -> str:
    key = os.environ.get("ZAI_API_KEY")
    if not key:
        return "ZAI_API_KEY is not set (put it in .env)."
    tools = [{"type": "function", "function": {"name": n, "description": d,
                                               "parameters": {"type": "object", "properties": p, "required": r}}}
             for n, (_, d, p, r) in TOOLS.items()]
    msgs = [{"role": "system", "content": SYSTEM}, {"role": "user", "content": question}]
    for i in range(MAX_STEPS):
        emit({"type": "thinking", "round": i + 1})
        r = requests.post(ZAI_URL, headers={"Authorization": f"Bearer {key}"}, timeout=180,
                          json={"model": model, "messages": msgs, "tools": tools, "tool_choice": "auto", "temperature": 0.2})
        r.raise_for_status()
        msg = r.json()["choices"][0]["message"]
        calls = msg.get("tool_calls") or []
        msgs.append({"role": "assistant", "content": msg.get("content") or "", "tool_calls": calls} if calls
                    else {"role": "assistant", "content": msg.get("content") or ""})
        if not calls:
            return msg.get("content") or "(empty answer)"
        for c in calls:
            out = _run_step(c["function"]["name"], c["function"].get("arguments"), steps, emit)
            msgs.append({"role": "tool", "tool_call_id": c["id"], "content": out[:20000]})
    return "Stopped: too many tool steps without an answer."


def _answer_anthropic(question: str, model: str, steps: list, emit=_noop) -> str:
    import anthropic

    client = anthropic.Anthropic()
    tools = [{"name": n, "description": d, "input_schema": {"type": "object", "properties": p, "required": r}}
             for n, (_, d, p, r) in TOOLS.items()]
    msgs = [{"role": "user", "content": question}]
    for i in range(MAX_STEPS):
        emit({"type": "thinking", "round": i + 1})
        resp = client.messages.create(model=model, max_tokens=16000, system=SYSTEM, tools=tools,
                                      thinking={"type": "adaptive"}, messages=msgs)
        if resp.stop_reason == "refusal":
            return "The model declined to answer this question."
        msgs.append({"role": "assistant", "content": resp.content})
        uses = [b for b in resp.content if b.type == "tool_use"]
        if not uses:
            return "".join(b.text for b in resp.content if b.type == "text")
        results = []
        for u in uses:
            out = _run_step(u.name, json.dumps(u.input), steps, emit)
            results.append({"type": "tool_result", "tool_use_id": u.id, "content": out[:20000]})
        msgs.append({"role": "user", "content": results})
    return "Stopped: too many tool steps without an answer."


def ask(question: str, on_event=_noop) -> dict:
    """Answer plus the tool steps taken (for the chat panel). `on_event` receives live
    progress: thinking (an LLM round starts), tool_start, tool_done."""
    _load_env()
    provider = os.environ.get("WXP_LLM", "zai")
    steps: list = []
    if provider == "anthropic":
        model = os.environ.get("WXP_LLM_MODEL", "claude-opus-5")
        text = _answer_anthropic(question, model, steps, on_event)
    else:
        model = os.environ.get("WXP_LLM_MODEL", "glm-5.4")
        text = _answer_zai(question, model, steps, on_event)
    body, _, limits = text.partition("Data limits:")
    return {"answer": body.strip(), "data_limits": limits.strip() or None, "steps": steps,
            "provider": provider, "model": model}


def answer(question: str, trace: bool = True) -> str:
    res = ask(question)
    if trace:
        for s in res["steps"]:
            print(f"  [tool] {s['tool']}({s['args']}) -> {s['result'][:200]}")
    out = res["answer"]
    if res["data_limits"]:
        out += "\n\nData limits: " + res["data_limits"]
    return out
