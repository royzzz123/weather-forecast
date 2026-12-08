// Forecast skill against real airport observations: every model moved to station height first.
import { BarChart } from "../charts/BarChart.jsx";
import { DataTable, fmt } from "../charts/parts.jsx";
import { Async, Panel } from "../components/ui.jsx";
import { EmptyState, Notice } from "../ds/index.js";
import { api, useApi } from "../api/client.js";

const NAMES = {
  era5: "ERA5 (reanalysis, the 'actual')",
  ecmwf_ifs025: "ECMWF 28 km",
  ecmwf_ifs: "ECMWF 9 km",
  graphcast_small: "GraphCast 1° (AI)",
};

export function StationsPanel() {
  const st = useApi(() => api.stations(), []);
  return (
    <Async state={st}>
      {(d) => {
        if (!d.verification.length) return <EmptyState title="No station verification yet" text="Run `wxp verify`, then reload." />;
        const t = d.verification.filter((r) => r.variable === "t2m (height-corrected)");
        const byModel = Object.values(
          t.reduce((acc, r) => {
            const a = (acc[r.model] ||= { model: r.model, n: 0, abs: 0 });
            a.n += r.n;
            a.abs += r.mae * r.n;
            return acc;
          }, {})
        ).map((a) => ({ key: a.model, label: NAMES[a.model] || a.model, value: a.abs / a.n }))
          .sort((a, b) => a.value - b.value);
        byModel.forEach((r, i) => (r.emphasis = i === 0));
        return (
          <div className="grid-2">
            <Panel
              title="Temperature error at airports (MAE, °C)"
              subtitle={`Same stations, runs 21–27 Nov and 6-hourly times for every model; each model moved to the station's height. ${d.stations.length} stations.`}
              table={
                <DataTable
                  columns={[
                    { key: "model", label: "Model", render: (r) => NAMES[r.model] || r.model },
                    { key: "lead_day", label: "Lead day", num: true },
                    { key: "variable", label: "Variable" },
                    { key: "n", label: "Pairs", num: true },
                    { key: "mae", label: "MAE", num: true, render: (r) => fmt(r.mae, 2) },
                    { key: "bias", label: "Bias", num: true, render: (r) => fmt(r.bias, 2) },
                  ]}
                  rows={d.verification}
                />
              }
            >
              <BarChart rows={byModel} valueFormat={(v) => v.toFixed(2)} unit="°C MAE, all leads" />
            </Panel>
            {d.long?.length > 0 && (
              <Panel
                title={`GraphCast vs ECMWF over ${d.long[0].runs} runs`}
                subtitle="Temperature error at the airports by lead day, every daily run 1–27 Nov where both models exist (height-corrected, 6-hourly). Bias below zero means too cold."
              >
                <DataTable
                  columns={[
                    { key: "lead_day", label: "Lead day", num: true },
                    { key: "model", label: "Model", render: (r) => NAMES[r.model] || r.model },
                    { key: "mae", label: "MAE °C", num: true, render: (r) => fmt(r.mae, 2) },
                    { key: "bias", label: "Bias °C", num: true, render: (r) => fmt(r.bias, 2) },
                    { key: "n", label: "Pairs", num: true },
                  ]}
                  rows={d.long.map((r, i) => ({ ...r, id: i }))}
                />
              </Panel>
            )}
            <Panel title="Station-trained correction" subtitle="ECMWF 28 km temperature: raw model cell, height-corrected, then corrected by a model trained on airport errors.">
              <DataTable
                columns={[
                  { key: "design", label: "Test design" },
                  { key: "method", label: "Method" },
                  { key: "mae", label: "MAE °C", num: true, render: (r) => fmt(r.mae, 2) },
                  { key: "bias", label: "Bias °C", num: true, render: (r) => fmt(r.bias, 2) },
                  { key: "n", label: "Pairs", num: true },
                ]}
                rows={d.mos}
              />
              <div style={{ marginTop: 12 }}>
                <Notice kind="warn" title="Read with care.">
                  Airports are flat, open and often coastal or urban, so they don't represent hill or forest districts. The
                  correction is applied to district forecasts as a separate, labelled column, never silently.
                </Notice>
              </div>
            </Panel>
          </div>
        );
      }}
    </Async>
  );
}
