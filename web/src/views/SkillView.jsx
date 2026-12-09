// Forecast skill, in two parts: the forecasts of what drives the price (demand, solar, wind), and
// the weather forecasts themselves (any of the 8 variables, against ERA5 and against airports).
import { useState } from "react";
import { LineChart } from "../charts/LineChart.jsx";
import { DataTable, fmt } from "../charts/parts.jsx";
import { Async, Field, KpiTile, Panel } from "../components/ui.jsx";
import { Notice, Select } from "../ds/index.js";
import { api, useApi } from "../api/client.js";
import { useMeta, varGroups, varKey } from "../lib/meta.jsx";
import { StationsPanel } from "./StationsPanel.jsx";
import { PriceDriversSkill } from "./PriceDriversSkill.jsx";

const COLORS = ["var(--viz-1)", "var(--viz-2)", "var(--viz-3)"]; // fixed order: state identity, never rank

export function SkillView() {
  const meta = useMeta();
  const [variable, setVariable] = useState("t2m_c");
  const v = meta.vars[variable];
  const ver = useApi(() => api.verification(variable), [variable]);

  const series = (rows, metric) =>
    meta.states.map((s, i) => ({
      key: s,
      label: s,
      color: COLORS[i],
      points: rows.filter((r) => r.region_name === s).map((r) => ({ x: r.lead_day, y: r[metric] })),
    }));

  return (
    <div className="stack">
      <PriceDriversSkill />
      <div className="section-head">
        <div>
          <h2>Weather forecasts</h2>
          <p className="muted">
            ECMWF forecasts against what happened (ERA5), for every district and state. Pick any of the 8 variables; the
            airport check below is for temperature.
          </p>
        </div>
        <Field>
          <Select label="Variable" groups={varGroups(meta)} value={v.label} onChange={(l) => setVariable(varKey(meta, l))} />
        </Field>
      </div>
      <Async state={ver} lines={[40]}>
        {(d) => {
          const day1 = d.rows.filter((r) => r.lead_day === 1);
          const day3 = Object.fromEntries(d.rows.filter((r) => r.lead_day === 3).map((r) => [r.region_name, r]));
          if (!day1.length) return null;
          return (
            <div className="grid-3">
              {day1.map((r) => (
                <KpiTile
                  key={r.region_name}
                  label={`${r.region_name} · ${v.label.toLowerCase()} forecast, 1 day ahead`}
                  value={fmt(r.pct_within, 0)}
                  unit="%"
                  sub={`of hours within ±${r.tol} ${v.unit} of what happened (ERA5); 3 days ahead: ${fmt(day3[r.region_name]?.pct_within, 0)}%`}
                />
              ))}
            </div>
          );
        }}
      </Async>
      <StationsPanel />
      <Notice kind="warn" title="What the panels below measure.">
        Forecast against ERA5 (the reanalysis), for the variable picked above. It shows how well the forecast matched the reanalysis, and how
        that falls off with lead time. Each lead day has ~70–100 hours per state over this one week.
      </Notice>
      <Async state={ver}>
        {(d) => (
          <div className="grid-2">
            <Panel
              title={`Mean absolute error, ${v.label}`}
              subtitle="Lower is better. Error usually grows with lead time."
              table={
                <DataTable
                  columns={[
                    { key: "region_name", label: "State" },
                    { key: "lead_day", label: "Lead day", num: true },
                    { key: "n", label: "Hours", num: true },
                    { key: "mae", label: `MAE ${v.unit}`, num: true, render: (r) => fmt(r.mae, 2) },
                    { key: "bias", label: `Bias ${v.unit}`, num: true, render: (r) => fmt(r.bias, 2) },
                    { key: "rmse", label: `RMSE ${v.unit}`, num: true, render: (r) => fmt(r.rmse, 2) },
                    { key: "pct_within", label: "Within tolerance %", num: true, render: (r) => `${fmt(r.pct_within, 0)} (±${r.tol})` },
                  ]}
                  rows={d.rows}
                />
              }
            >
              <LineChart
                xType="linear"
                xTicks={4}
                showPoints
                zeroBased
                yLabel={v.unit}
                xFormat={(x) => `Lead day ${x}`}
                xTickFormat={(x) => (Number.isInteger(x) ? `Day ${x}` : "")}
                yFormat={(x) => x.toFixed(2)}
                series={series(d.rows, "mae")}
              />
            </Panel>
            <Panel title={`Bias, ${v.label}`} subtitle="Forecast minus ERA5. Below zero means the forecast ran low.">
              <LineChart
                xType="linear"
                xTicks={4}
                showPoints
                yLabel={v.unit}
                xFormat={(x) => `Lead day ${x}`}
                xTickFormat={(x) => (Number.isInteger(x) ? `Day ${x}` : "")}
                yFormat={(x) => x.toFixed(2)}
                series={series(d.rows, "bias")}
              />
            </Panel>
          </div>
        )}
      </Async>
    </div>
  );
}
