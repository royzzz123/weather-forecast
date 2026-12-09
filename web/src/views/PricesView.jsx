// IEX day-ahead MCP: backtest comparison and the last week of predictions.
import { BarChart } from "../charts/BarChart.jsx";
import { LineChart } from "../charts/LineChart.jsx";
import { DataTable, fmt, fmtInt } from "../charts/parts.jsx";
import { Async, KpiTile, Panel } from "../components/ui.jsx";
import { EmptyState, Notice } from "../ds/index.js";
import { api, useApi } from "../api/client.js";
import { DayForecastPanel } from "./DayForecastPanel.jsx";
import { ForecastFlow } from "./ForecastFlow.jsx";

const NAMES = {
  naive_d1: "Yesterday, same block",
  naive_d7: "Last week, same block",
  gbm_calendar: "Prices + calendar",
  gbm_weather: "+ raw weather",
  gbm_causal: "Causal, predicted demand",
  gbm_causal_oracle: "Causal, actual (bound)",
};
const NAMES_V2 = {
  ...{ naive_d1: "Yesterday, same block", naive_d7: "Last week, same block" },
  gbm_calendar: "Prices + calendar",
  gbm_calendar_capaware: "Prices + calendar + cap classifier",
  gbm_weather: "+ forecast weather",
  gbm_weather_capaware: "+ forecast weather + cap classifier",
  gbm_causal: "+ daily system forecast",
  gbm_causal_recency: "+ recency weighting",
  gbm_causal_capaware: "daily system + cap classifier",
  gbm_causal_block: "+ 15-min system forecast",
  gbm_causal_block_nowx: "15-min system forecast, no weather",
  gbm_causal_block_capaware_nowx: "No-weather system + cap",
  gbm_causal_block_capaware: "15-min system + cap classifier",
  gbm_causal_oracle: "Actual daily system (bound)",
  gbm_causal_block_oracle: "Actual 15-min net demand (bound)",
  ens_mean: "Average of three models",
};
const STAGE1 = { demand_mw: "All-India demand", solar_mw: "Solar generation", wind_mw: "Wind generation", net_demand_mw: "Net demand" };
// Arborum's published benchmark (different test period: 1 Jul 2025 - 31 Oct 2026, 488 days)
const ARBORUM = { model: 39.0, prevDay: 64.5, chronos: 58.8 };
// IEX times are IST wall-clock; render them without any timezone shift.
const ist = (iso) => {
  const [d, t] = iso.slice(0, 16).split("T");
  const [, m, day] = d.split("-").map(Number);
  return `${day} ${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"].at(m - 1)} ${t}`;
};
const ms = (iso) => new Date(iso.slice(0, 19) + "Z").getTime();

function bestDeployable(rows) {
  const ok = rows.filter((r) => !r.model.includes("oracle") && !r.model.startsWith("naive"));
  return ok.length ? ok[0].model : "gbm_calendar";
}

function V2Panel() {
  const v2 = useApi(() => api.mcpV2(), []);
  return (
    <Async state={v2}>
      {(d) => {
        if (!d.rows.length) return null;
        const year = d.rows.filter((r) => r.history.startsWith("one year"));
        const full = d.rows.filter((r) => r.history.startsWith("full"));
        const short = d.rows.filter((r) => r.history.startsWith("5 months"));
        const bars = year.length ? year : full;
        const naive = bars.find((r) => r.model === "naive_d1");
        const ref = full.find((r) => r.model === "gbm_calendar");
        const best = bars.filter((r) => !r.model.includes("oracle") && !r.model.startsWith("naive"))[0];
        return (
          <div className="stack">
          {best && (
            <div className="grid-3">
              <KpiTile
                label="Price forecast accuracy (best model)"
                value={fmt(100 - best.daily_wape_pct, 1)}
                unit="%"
                sub={`100 − daily WAPE over ${fmt(best.n_days, 0)} test days; yesterday's price: ${fmt(100 - naive?.daily_wape_pct, 1)}%`}
              />
              <KpiTile
                label="Blocks within ±50 paise/kWh"
                value={fmt(best.hit50_pct, 1)}
                unit="%"
                sub={`of all 15-minute blocks; yesterday's price: ${fmt(naive?.hit50_pct, 1)}%`}
              />
              <KpiTile
                label="Typical error"
                value={fmt(best.mae_paise_kwh, 1)}
                unit="paise/kWh"
                sub={`mean absolute error (95% interval ${fmt(best.mae_ci_lo, 1)}–${fmt(best.mae_ci_hi, 1)}); yesterday's price: ${fmt(naive?.mae_paise_kwh, 1)}`}
              />
            </div>
          )}
          <Panel
            title="v2: trained on three years (Oct 2023 on)"
            subtitle={`Forecast at 10:00 IST the day before, refit weekly. Bars: ${year.length ? "a full year of test days (364), where intervals are tight enough to separate models" : "v1's 42 test days"}. The table adds v1's 42 days, a 95% interval (day-block bootstrap) and whether each model differs from the calendar model beyond noise (Diebold-Mariano on daily errors, Holm-adjusted).`}
            table={
              <DataTable
                columns={[
                  { key: "model", label: "Model", render: (r) => NAMES_V2[r.model] || r.model },
                  { key: "history", label: "Trained on" },
                  { key: "mae_paise_kwh", label: "MAE p/kWh", num: true, render: (r) => fmt(r.mae_paise_kwh, 1) },
                  { key: "ci", label: "95% interval", render: (r) => `${fmt(r.mae_ci_lo, 1)} – ${fmt(r.mae_ci_hi, 1)}` },
                  { key: "daily_wape_pct", label: "Daily WAPE %", num: true, render: (r) => fmt(r.daily_wape_pct, 1) },
                  { key: "hit50_pct", label: "≤50p %", num: true, render: (r) => fmt(r.hit50_pct, 1) },
                  { key: "dm_p_holm", label: "p vs calendar (Holm)", num: true, render: (r) => (r.dm_p_holm == null ? "" : r.dm_p_holm < 0.001 ? "<0.001" : fmt(r.dm_p_holm, 3)) },
                ]}
                rows={d.rows.map((r, i) => ({ ...r, id: `${r.history}-${r.model}-${i}` }))}
              />
            }
          >
            <BarChart
              rows={bars.map((r) => ({ key: r.model, label: NAMES_V2[r.model] || r.model, value: r.mae_paise_kwh, emphasis: best && r.model === best.model }))}
              valueFormat={(v) => v.toFixed(1)}
              unit="paise/kWh MAE"
            />
            {d.arborum_window?.length > 0 && (() => {
              const ours = d.arborum_window.find((r) => r.model === "gbm_causal_block_capaware");
              const prev = d.arborum_window.find((r) => r.model === "naive_d1");
              return ours ? (
                <p className="muted" style={{ fontSize: 12.5, marginTop: 10 }}>
                  On Arborum's own benchmark window (1 Jul 2025 – 31 Oct 2026, 488 days) this model scores{" "}
                  <b>{fmt(ours.mae_paise_kwh, 1)} p/kWh</b>; Arborum publishes 39.0 for its model, 58.8 for Chronos-2 and 64.5 for the
                  previous day (ours: {fmt(prev?.mae_paise_kwh, 1)}, so the window and metric line up).
                </p>
              ) : null;
            })()}
            {ref && short.length > 0 && (
              <p className="muted" style={{ fontSize: 12.5, marginTop: 10 }}>
                The same calendar model trained on only the last 5 months scores{" "}
                {fmt(short.find((r) => r.model === "gbm_calendar")?.mae_paise_kwh, 1)} p/kWh, against {fmt(ref.mae_paise_kwh, 1)} with
                three years: most of the gain comes from more history, not from a cleverer model.
              </p>
            )}
          </Panel>
          </div>
        );
      }}
    </Async>
  );
}

const BLOCK_T = { demand_mw: "Demand", solar_mw: "Solar", wind_mw: "Wind", net_demand_mw: "Net demand (demand − solar − wind)" };

function V2Stage1() {
  const v2 = useApi(() => api.mcpV2(), []);
  return (
    <Async state={v2}>
      {(d) =>
        d.stage1_block?.length ? (
          <div className="grid-2">
            <Panel
              title="v2 stage 1: the power system for each 15-minute block"
              subtitle="Out-of-sample forecasts of all-India demand, solar and wind for day T from two years of Grid-India SCADA data and forecast weather, against repeating the latest published day (T−3). Same 42 days."
            >
              <DataTable
                columns={[
                  { key: "target", label: "Predicted", render: (r) => BLOCK_T[r.target] || r.target },
                  { key: "model", label: "Method", render: (r) => (r.model === "persist" ? "Repeat T−3" : "Model") },
                  { key: "mae_mw", label: "MAE MW", num: true, render: (r) => fmtInt(r.mae_mw) },
                  { key: "wape_pct", label: "WAPE %", num: true, render: (r) => fmt(r.wape_pct, 1) },
                ]}
                rows={d.stage1_block.map((r, i) => ({ ...r, id: i }))}
              />
            </Panel>
            <Panel
              title="More history, lower error"
              subtitle="The calendar price model trained on the last N days before each test week. Same 42 test days; 95% interval in brackets."
            >
              <DataTable
                columns={[
                  { key: "history", label: "Training history" },
                  { key: "mae_paise_kwh", label: "MAE p/kWh", num: true, render: (r) => fmt(r.mae_paise_kwh, 1) },
                  { key: "ci", label: "95% interval", render: (r) => `${fmt(r.mae_ci_lo, 1)} – ${fmt(r.mae_ci_hi, 1)}` },
                ]}
                rows={(d.learning_curve || []).map((r, i) => ({ ...r, id: i }))}
              />
            </Panel>
          </div>
        ) : null
      }
    </Async>
  );
}

export function PricesView() {
  const metrics = useApi(() => api.mcpMetrics(), []);
  const preds = useApi(() => api.mcpPredictions(7), []);
  const daily = useApi(() => api.pricesDaily(), []);
  const s1 = useApi(() => api.mcpStage1(), []);

  return (
    <div className="stack">
      <DayForecastPanel />
      <ForecastFlow />
      <V2Panel />
      <V2Stage1 />
      <Async state={metrics}>
        {(m) =>
          m.rows.length === 0 ? (
            <EmptyState title="No backtest yet" text="Run `wxp mcp` to train and backtest the price models, then reload." />
          ) : (
            <div className="grid-2">
              <Panel
                title="v1: trained on five months (MAE, paise/kWh)"
                subtitle="Forecast made at 10:00 IST the day before, all 96 blocks; last 42 delivery days, refit weekly; every model scored on the same blocks. Lower is better."
                table={
                  <DataTable
                    columns={[
                      { key: "model", label: "Model", render: (r) => NAMES[r.model] || r.model },
                      { key: "mae_paise_kwh", label: "MAE p/kWh", num: true, render: (r) => fmt(r.mae_paise_kwh, 1) },
                      { key: "daily_wape_pct", label: "Daily WAPE %", num: true, render: (r) => fmt(r.daily_wape_pct, 1) },
                      { key: "hit40_pct", label: "Hit ≤40p %", num: true, render: (r) => fmt(r.hit40_pct, 1) },
                      { key: "hit50_pct", label: "≤50p %", num: true, render: (r) => fmt(r.hit50_pct, 1) },
                      { key: "hit60_pct", label: "≤60p %", num: true, render: (r) => fmt(r.hit60_pct, 1) },
                      { key: "n_days", label: "Days", num: true },
                    ]}
                    rows={m.rows}
                  />
                }
              >
                <BarChart
                  rows={m.rows.map((r) => ({ key: r.model, label: NAMES[r.model] || r.model, value: r.mae_paise_kwh,
                                             emphasis: r.model === bestDeployable(m.rows) }))}
                  valueFormat={(v) => v.toFixed(1)}
                  unit="paise/kWh MAE"
                />
                <p className="muted" style={{ fontSize: 12.5, marginTop: 10 }}>
                  Reference, not comparable period: Arborum's published benchmark over 1 Jul 2025 – 31 Oct 2026 reports
                  {" "}{ARBORUM.model} p/kWh for its model, {ARBORUM.chronos} for Chronos-2 and {ARBORUM.prevDay} for the
                  previous day.
                </p>
              </Panel>
              <Panel title="Last 7 delivery days" subtitle="Actual MCP against the best model and yesterday's price. Flat tops are the exchange's 10,000 Rs/MWh price cap.">
                <Async state={preds}>
                  {(p) => {
                    const best = bestDeployable(m.rows);
                    return (
                    <LineChart
                      height={300}
                      yLabel="Rs/MWh"
                      yFormat={(v) => fmtInt(v)}
                      xFormat={(x) => ist(new Date(x).toISOString()) + " IST"}
                      xTickFormat={(x) => ist(new Date(x).toISOString()).split(" ").slice(0, 2).join(" ")}
                      series={[
                        { key: "a", label: "Actual MCP", color: "var(--viz-1)", points: p.rows.map((r) => ({ x: ms(r.t), y: r.mcp })) },
                        { key: "w", label: NAMES[best] || best, color: "var(--viz-2)", dashed: true, points: p.rows.map((r) => ({ x: ms(r.t), y: r[best] })) },
                        { key: "n", label: NAMES.naive_d1, color: "var(--viz-3)", dashed: true, points: p.rows.map((r) => ({ x: ms(r.t), y: r.naive_d1 })) },
                      ]}
                    />
                    );
                  }}
                </Async>
              </Panel>
            </div>
          )
        }
      </Async>

      <Panel title="Stage 1: weather to the power system" subtitle="Out-of-sample predictions of all-India demand, solar and wind for day T (from Grid-India SCADA series), against simply repeating the latest published day (T−3).">
        <Async state={s1}>
          {(d) => (
            <DataTable
              columns={[
                { key: "target", label: "Predicted", render: (r) => STAGE1[r.target] || r.target },
                { key: "mae_mw", label: "MAE MW", num: true, render: (r) => fmtInt(r.mae_mw) },
                { key: "wape_pct", label: "WAPE %", num: true, render: (r) => fmt(r.wape_pct, 1) },
                { key: "persistence_mae_mw", label: "Repeat T−3, MAE MW", num: true, render: (r) => fmtInt(r.persistence_mae_mw) },
                { key: "n", label: "Blocks", num: true },
              ]}
              rows={d.rows}
            />
          )}
        </Async>
      </Panel>

      <Panel title="Daily average MCP" subtitle="IEX day-ahead market, all-India, Rs/MWh. Source data for the models above.">
        <Async state={daily}>
          {(d) => (
            <LineChart
              yLabel="Rs/MWh"
              yFormat={(v) => fmtInt(v)}
              xFormat={(x) => ist(new Date(x).toISOString()).split(" ").slice(0, 2).join(" ")}
              series={[{ key: "m", label: "Daily mean MCP", color: "var(--viz-1)", points: d.rows.map((r) => ({ x: ms(r.date), y: r.mean })) }]}
            />
          )}
        </Async>
      </Panel>
      <Notice kind="warn" title="Leak check.">
        Every input is something published by 10:00 IST the day before: prices up to that day, the newest weather run
        (18 UTC two days before), and Grid-India data up to three days before. The "actual net demand" model is not
        deployable; it shows how much better stage 1 could make prices.
      </Notice>
    </div>
  );
}
