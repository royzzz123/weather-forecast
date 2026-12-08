// One region over the week: what happened (ERA5) vs what was forecast at a chosen time.
import { useState } from "react";
import { LineChart } from "../charts/LineChart.jsx";
import { DataTable, fmt, istLabel, utcMs } from "../charts/parts.jsx";
import { Async, ConfidenceBadge, EraStatus, Field, Panel } from "../components/ui.jsx";
import { Notice, SegmentedControl, Select } from "../ds/index.js";
import { api, useApi } from "../api/client.js";
import { dayLabel, useMeta, varGroups, varKey } from "../lib/meta.jsx";

const POP_WEIGHTED = ["t2m_c", "d2m_c", "rh2m_pct"]; // variables with population-weighted columns
const WEIGHTINGS = { "By area": "area", "By population": "population" };
const AVAILABLE_AFTER_H = 8; // a 00 UTC run is usable ~8 h later (matches transform.RUN_AVAILABLE_AFTER_H)

export function RegionView({ regionId, onRegion }) {
  const meta = useMeta();
  const [variable, setVariable] = useState("t2m_c");
  const runs = meta.runs.map((r) => r.slice(0, 10));
  const runLabels = runs.map(dayLabel);
  const [run, setRun] = useState(runLabels.at(Math.min(4, runLabels.length - 1)));
  const runIso = runs[runLabels.indexOf(run)];
  const asOf = runIso ? `${runIso} ${String(AVAILABLE_AFTER_H).padStart(2, "0")}:00` : null;
  const v = meta.vars[variable];

  const regions = meta.regions;
  const byLabel = Object.fromEntries(regions.map((r) => [label(r), r.region_id]));
  const groups = meta.states.map((s) => ({
    label: s,
    options: regions.filter((r) => r.state === s).map(label),
  }));
  const current = regions.find((r) => r.region_id === regionId) || regions[0];
  const hasFine = meta.fine_regions.includes(current.region_id);
  const [res, setRes] = useState("28 km");
  const model = hasFine && res === "9 km" ? "ecmwf_ifs" : "ecmwf_ifs025";
  const [wLabel, setWLabel] = useState("By area");
  const canPop = POP_WEIGHTED.includes(variable);
  const weighting = canPop ? WEIGHTINGS[wLabel] : "area";
  const s = useApi(() => api.series(current.region_id, variable, asOf, model, weighting), [current.region_id, variable, asOf, model, weighting]);

  return (
    <div className="stack">
      <Panel
        title={`${current.name}${current.region_type === "state" ? " (state)" : `, ${current.state}`}`}
        subtitle="Solid: ERA5 reanalysis (what happened). Dashed: the forecast that was available at the marked time, from the latest ECMWF run published by then. Temperature and dewpoint are corrected to the region's real terrain height."
        actions={
          <>
            <Field>
              <Select label="Region" groups={groups} value={label(current)} onChange={(l) => onRegion(byLabel[l])} />
            </Field>
            <Field>
              <Select label="Variable" groups={varGroups(meta)} value={v.label} onChange={(l) => setVariable(varKey(meta, l))} />
            </Field>
            <SegmentedControl label="Forecast issued (00 UTC run)" options={runLabels} value={run} onChange={setRun} />
            {hasFine && <SegmentedControl label="Forecast grid" options={["28 km", "9 km"]} value={res} onChange={setRes} />}
            {canPop && <SegmentedControl label="Average" options={Object.keys(WEIGHTINGS)} value={wLabel} onChange={setWLabel} />}
          </>
        }
        table={
          s.data && (
            <DataTable
              columns={[
                { key: "t", label: "Time (IST)", render: (r) => istLabel(r.t) },
                { key: "a", label: `ERA5 ${v.unit}`, num: true, render: (r) => fmt(r.a) },
                { key: "f", label: `Forecast ${v.unit}`, num: true, render: (r) => fmt(r.f) },
                { key: "lead", label: "Lead (h)", num: true },
              ]}
              rows={merge(s.data)}
            />
          )
        }
      >
        <Async state={s} lines={[90, 90, 70]}>
          {(d) => (
            <div className="stack">
              <div style={{ display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap" }}>
                <ConfidenceBadge level={d.region.confidence} />
                <EraStatus status={d.actual[0]?.status} />
                <span className="muted">
                  terrain {fmt(d.region.terrain_m, 0)} m · covers {fmt(d.region.area_in_cells, 2)} grid cells
                  {d.region.population != null && ` · ${fmtPeople(d.region.population)} people`}
                  {d.weighting === "population" && " · weighted by where people live (WorldPop 2020)"}
                  {d.forecast.length > 0 && ` · ${model === "ecmwf_ifs" ? "ECMWF 9 km" : "ECMWF 28 km"} run ${dayLabel(d.forecast[0].run_time.slice(0, 10))} 00 UTC`}
                </span>
              </div>
              <LineChart
                yLabel={v.unit}
                xFormat={(ms) => istLabel(new Date(ms).toISOString().slice(0, 19))}
                xTickFormat={(ms) => istLabel(new Date(ms).toISOString().slice(0, 19), false)}
                marker={asOf ? { x: utcMs(asOf.replace(" ", "T")), label: "forecast known" } : null}
                series={[
                  { key: "a", label: "ERA5 (actual)", color: "var(--viz-1)", points: d.actual.map((p) => ({ x: utcMs(p.t), y: p.v })) },
                  { key: "f", label: "Forecast (as known then)", color: "var(--viz-2)", dashed: true, points: d.forecast.map((p) => ({ x: utcMs(p.t), y: p.v })) },
                ]}
              />
              {d.region.confidence === "low" && (
                <Notice kind="warn" title="Smaller than one grid cell.">
                  This district covers {fmt(d.region.area_in_cells, 2)} of a 0.25° cell, so its value is mostly the surrounding
                  cell (including some sea). Use a point lookup for a specific site.
                </Notice>
              )}
            </div>
          )}
        </Async>
      </Panel>
    </div>
  );
}

function fmtPeople(n) {
  return n >= 1e7 ? `${(n / 1e7).toFixed(2)} crore` : `${(n / 1e5).toFixed(1)} lakh`;
}

function label(r) {
  return r.region_type === "state" ? `${r.name} (state)` : r.name;
}

function merge(d) {
  const f = Object.fromEntries(d.forecast.map((p) => [p.t, p]));
  return d.actual.map((p) => ({ id: p.t, t: p.t, a: p.v, f: f[p.t]?.v, lead: f[p.t]?.lead_h ?? "" }));
}
