# wxp: weather data product for Indian districts and states

Hourly weather (reanalysis + archived forecast runs) for every district and state in Maharashtra, Goa and Kerala, and for any point; plus an IEX day-ahead price (MCP) forecasting module that uses it.

- Design and trade-offs: [`docs/DESIGN.md`](docs/DESIGN.md)
- Example analytical results: [`docs/RESULTS.md`](docs/RESULTS.md)
- Rerun / failure / late-run / correction demo output: [`docs/DEMO_OUTPUT.json`](docs/DEMO_OUTPUT.json)
- Grid-to-district method, one page for external review: `docs/Grid_to_District_Problem_Statement.pdf`
- Architecture diagrams: `docs/wxp_Architecture.pdf`

## Setup

```bash
uv venv -p 3.12 .venv && uv pip install -p .venv -e ".[dev]"   # or: python -m venv .venv && pip install -e ".[dev]"
source .venv/bin/activate
```

The repository ships the downloaded samples in `data/bronze/` (cut to the region box), so everything below runs offline except `acquire`, `backfill` and live `job`s. Two exceptions, both rebuildable: the Copernicus DEM tiles (284 MB; `python -m wxp.dem` re-downloads them, and the derived 1 km mosaic in `data/derived/` is included) and the DuckDB warehouse (`wxp geo && wxp build` recreates it from bronze). The dashboard's designs.here components are not redistributed; see `web/src/ds/README.md` to restore them.

## Run it

```bash
wxp geo                 # regions, 0.25 deg cells, land fraction, cell->region weights
wxp build               # bronze -> silver -> gold (idempotent; run it twice)
wxp demo                # rerun, failure, late forecast run, ERA5 correction (isolated sandbox)
wxp verify              # score ERA5 / ECMWF 28 km / ECMWF 9 km / GraphCast at 19 airports; train station correction
wxp mcp                 # MCP backtest: naive vs gradient boosting with/without weather
wxp report              # regenerate docs/RESULTS.md
pytest -q
```

## Dashboard and chat

```bash
wxp serve            # then open http://localhost:8000
```

Five pages, all built from designs.here free components (`web/src/ds/`), themed only through tokens:

| Page | What it shows |
|---|---|
| Overview | State KPIs (weather + Grid-India demand), district map for any variable/day (small districts hatched), ranking |
| Region explorer | Hourly ERA5 for any district/state against the forecast as it was known at a chosen run (point-in-time) |
| Forecast skill | Forecast vs ERA5 error and bias by lead day, per state |
| Day-ahead prices | MCP backtest (naive vs models with/without weather), last week of predictions, daily prices |
| Data quality | Lineage, preliminary/final status per day, every DQ check that fired, low-confidence districts |

The ask bar in the top centre (`⌘K` or `/`) runs `wxp ask` behind `/api/ask`; the conversation drops down under it. The left panel collapses to an icon rail (`[`). Every answer shows its data limits and the SQL lookups it made. Frontend layout: `web/README.md`.

Questions against the curated data:

```bash
wxp point 27.54 71.92 "2026-11-27 00:00" "2026-11-27 23:00"                      # Bhadla solar park, actuals
wxp point 19.08 72.88 "2026-11-28 00:00" "2026-11-28 23:00" --forecast-as-of "2026-11-26 12:00"
wxp ask "Which Maharashtra district was hottest on 27 Nov, and how much should I trust it?"
```

`wxp ask` is the optional Q&A agent. An LLM answers from the curated data through read-only tools (SELECT-only SQL, point lookup, data-quality summary) and ends every answer with a "Data limits:" line. Provider: GLM on Z.ai by default (`ZAI_API_KEY` in a git-ignored `.env`, model `glm-5.4`). Set `WXP_LLM=anthropic` with `ANTHROPIC_API_KEY` to use Claude instead. `WXP_LLM_MODEL` overrides the model.

SQL directly: `duckdb data/warehouse.duckdb`, then for example

```sql
SELECT * FROM gold.forecast_as_of(TIMESTAMP '2026-11-26 12:00') WHERE region_name = 'Goa';
```

## Acquisition, backfill, live ingestion

```bash
wxp acquire core                               # study-period ERA5 + 10 daily 00z IFS runs for all cells (resumable)
wxp acquire mcp                                # ERA5 + daily runs at the MCP feature points; IEX prices
wxp backfill era5 2026-09-01 2026-10-31        # any history, same idempotent path
wxp backfill forecast 2026-10-01 2026-10-31 --points mcp
wxp backfill iex 2026-01-01 2026-05-31
wxp job forecast_00z                           # one scheduled job (what cron / EventBridge runs)
```

Schedules: `deploy/crontab.txt` (local cron) and `deploy/aws/main.tf` (EventBridge Scheduler -> Fargate, S3 lake). Each job is idempotent and logs to `ops.job_run`.

### Hosted deployment (current): one Graviton instance

Live at `https://13-202-239-195.sslip.io` (basic auth; user and password in AWS Secrets Manager `wxp/dashboard`):

```bash
aws secretsmanager get-secret-value --region ap-south-1 --secret-id wxp/dashboard --query SecretString --output text
```

- t4g.small in ap-south-1, Elastic IP, Caddy (Let's Encrypt via sslip.io + basic auth) in front of the app
- the 5 ingestion jobs run from `/etc/cron.d/wxp` on the host (`docker exec wxp wxp job ...`); data syncs to `s3://wxp-lake-970061059570/data` nightly
- secrets: `wxp/zai_api_key`, `wxp/dashboard`; no SSH: manage with AWS Systems Manager
- bootstrap script: `deploy/ec2/user-data.sh`; about $20/month

Update the app: `docker build --platform linux/arm64 -t wxp .`, push to ECR `wxp:latest`, then on the host
(Systems Manager) `docker compose -f /opt/wxp/compose.yaml pull && docker compose -f /opt/wxp/compose.yaml up -d`.

### Scale-up design: Fargate + EventBridge (Terraform, not applied)

```bash
cd deploy/aws && terraform init && terraform apply -var account_id=<your account>
aws ecr get-login-password | docker login --username AWS --password-stdin <ecr url>
docker build -t <ecr url>:latest ../.. && docker push <ecr url>:latest
aws s3 sync ../../data s3://<bucket>/data --exclude "demo/*"     # seed the lake
```

## Layout

```
src/wxp/
  config.py     scope, sources, variables, DQ ranges
  lake.py       content-addressed bronze + manifest, warehouse connection
  geo.py        boundaries, grid cells, land fraction, weights, region trust
  acquire.py    Open-Meteo (ERA5, single runs), IEX
  psp.py        Grid-India daily PSP (state energy met / shortage)
  transform.py  silver (history, upserts, DQ) and gold (aggregation, as-of, verification)
  point.py      weather at any lat/lon
  mcp.py        MCP features (leak-free) and backtest
  schedule.py   live jobs, backfill, locking, job log
  demo.py       reproducible operational demo
  agent.py      LLM tool-use agent (GLM via Z.ai, or Claude) over the curated data
  report.py     docs/RESULTS.md
  obs.py        airport METAR (stations, hourly observations)
  dem.py        Copernicus DEM tiles -> 1 km terrain mosaic
  verify.py     station verification, GraphCast scoring, station-trained correction (MOS)
data/bronze/    downloaded samples (+ _manifest.jsonl)
```
