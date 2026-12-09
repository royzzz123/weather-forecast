"""Command line entrypoint: `wxp <command>` (or `python -m wxp.cli <command>`)."""
from __future__ import annotations

import argparse
import json
import logging
from datetime import date


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(prog="wxp", description="Weather data product for Indian districts and states")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("geo", help="build regions, grid cells and cell->region weights")
    a = sub.add_parser("acquire", help="download study-period data (resumable)")
    a.add_argument("what", choices=["core", "mcp", "iex", "psp"])
    sub.add_parser("build", help="bronze -> silver -> gold (idempotent)")
    sub.add_parser("verify", help="score all weather models against airport observations; train/apply station correction")
    sub.add_parser("mcp", help="MCP backtest: baselines vs gradient boosting with/without weather")
    j = sub.add_parser("job", help="run one scheduled job (what cron / EventBridge calls)")
    j.add_argument("name")
    b = sub.add_parser("backfill", help="historical download for a date range")
    b.add_argument("source", choices=["era5", "forecast", "iex", "psp"])
    b.add_argument("start", type=date.fromisoformat)
    b.add_argument("end", type=date.fromisoformat)
    b.add_argument("--points", choices=["grid", "mcp"], default="grid")
    p = sub.add_parser("point", help="weather at any lat/lon")
    p.add_argument("lat", type=float)
    p.add_argument("lon", type=float)
    p.add_argument("start")
    p.add_argument("end")
    p.add_argument("--forecast-as-of")
    sub.add_parser("demo", help="reproducible rerun / correction / late-run demonstration")
    q = sub.add_parser("ask", help="question answering over the curated data")
    q.add_argument("question", nargs="+")
    sub.add_parser("report", help="example analytical results -> docs/RESULTS.md")
    ev = sub.add_parser("eval-agent", help="graded questions for the chat agent -> gold.agent_eval")
    ev.add_argument("ids", nargs="*")
    sub.add_parser("mcp2", help="MCP v2: 3-year hierarchical model, ablations with CIs -> gold.mcp_v2_*")
    sub.add_parser("fetch-history", help="download whatever the price research needs that is not on this machine (public sites)")
    rp = sub.add_parser("reproduce", help="recreate the published numbers and check them -> docs/REPRODUCED.md")
    rp.add_argument("--level", choices=["core", "prices", "full"], default="core")
    rp.add_argument("--record", action="store_true", help="reference run: store results as docs/expected_results.json")
    rp.add_argument("--check-only", action="store_true", help="only compare what is already in the warehouse")
    tm = sub.add_parser("train-mcp", help="refresh inputs, train the production price model, upload to S3 (the weekly AWS trainer runs it)")
    tm.add_argument("--no-upload", action="store_true")
    fm = sub.add_parser("forecast-mcp", help="forecast one delivery day with the saved model -> gold.mcp_live_forecast")
    fm.add_argument("day", nargs="?")
    sv = sub.add_parser("serve", help="dashboard + API on http://localhost:8000")
    sv.add_argument("--port", type=int, default=8000)
    sv.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    if args.cmd == "geo":
        from . import geo
        out = geo.build_and_store()
    elif args.cmd == "acquire":
        from . import acquire, config, psp, schedule
        if args.what == "core":
            out = acquire.acquire_all()
        elif args.what == "mcp":
            out = acquire.acquire_mcp()
        elif args.what == "iex":
            out = schedule.backfill("iex", config.MCP_TRAIN_START, date.today())
        else:
            out = psp.fetch_range(config.PERIOD_START, config.PERIOD_END)
    elif args.cmd == "build":
        from . import schedule
        out = schedule.build_gold()
    elif args.cmd == "verify":
        from . import verify
        out = verify.run()
    elif args.cmd == "mcp":
        from . import mcp
        out = mcp.run().to_dict("records")
    elif args.cmd == "job":
        from . import schedule
        out = schedule.run_job(args.name)
        print(json.dumps(out, indent=2, default=str))
        if out["status"] != "ok":  # non-zero exit lets the host wrapper raise an alert
            raise SystemExit(1)
        return
    elif args.cmd == "backfill":
        from . import schedule
        out = schedule.backfill(args.source, args.start, args.end, args.points)
    elif args.cmd == "point":
        from . import point
        df = point.weather_at(args.lat, args.lon, args.start, args.end,
                              kind="forecast" if args.forecast_as_of else "actual", as_of=args.forecast_as_of)
        print(df.to_string(index=False))
        return
    elif args.cmd == "demo":
        from . import demo
        out = demo.run()
    elif args.cmd == "ask":
        from . import agent
        print(agent.answer(" ".join(args.question)))
        return
    elif args.cmd == "serve":
        import uvicorn
        uvicorn.run("wxp.api:app", host=args.host, port=args.port)
        return
    elif args.cmd == "eval-agent":
        from . import agent_eval
        df = agent_eval.run(args.ids or None)
        print(df[["case", "check", "passed", "expected", "n_steps", "seconds"]].to_string(index=False))
        print(f"passed {int(df.passed.sum())}/{len(df)}")
        return
    elif args.cmd == "mcp2":
        from . import mcp_daily
        out = {k: v.round(3).to_dict("records") for k, v in mcp_daily.run().items()}
    elif args.cmd == "fetch-history":
        from . import reproduce
        out = reproduce.fetch_history()
    elif args.cmd == "reproduce":
        from . import reproduce
        out = reproduce.reproduce(args.level, record=args.record, skip_run=args.check_only)
    elif args.cmd == "train-mcp":
        from . import mcp_daily
        out = {"inputs": mcp_daily.refresh_inputs(), "model": mcp_daily.train_production()}
        if not args.no_upload:
            out["uploaded"] = mcp_daily.upload_artifact()
    elif args.cmd == "forecast-mcp":
        from . import mcp_daily
        f = mcp_daily.predict_live(args.day)
        out = {"day": str(f.date.iloc[0].date()), "version": f.version.iloc[0], "mean_forecast": round(float(f.forecast.mean())),
               "inputs_missing": f.inputs_missing.iloc[0]}
    elif args.cmd == "report":
        from . import report
        out = report.write()
    print(json.dumps(out, indent=2, default=str))


if __name__ == "__main__":
    main()
