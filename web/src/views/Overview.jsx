// Overview: state KPIs, district map for any variable/day, ranked districts.
import { useMemo, useState } from "react";
import { BarChart } from "../charts/BarChart.jsx";
import { Choropleth } from "../charts/Choropleth.jsx";
import { DataTable, fmt } from "../charts/parts.jsx";
import { Async, ConfidenceBadge, EraStatus, Field, KpiTile, Panel } from "../components/ui.jsx";
import { Notice, SegmentedControl, Select } from "../ds/index.js";
import { api, useApi } from "../api/client.js";
import { dayLabel, useMeta, varGroups, varKey } from "../lib/meta.jsx";

export function Overview({ onOpenRegion }) {
  const meta = useMeta();
  const [variable, setVariable] = useState("t2m_c");
  // default view: the last 7 complete IST days of ERA5 (it arrives ~5 days after real time)
  const recent = meta.days_ist.slice(-7);
  const weekLabel = `${dayLabel(meta.window.start)} – ${dayLabel(meta.window.end)}`;
  const [day, setDay] = useState(weekLabel);
  const days = [weekLabel, ...recent.map(dayLabel)];
  const dayIso = day === weekLabel ? null : recent[days.indexOf(day) - 1];
  const v = meta.vars[variable];
  const geo = useApi(() => api.geo(), []);
  const map = useApi(() => api.map(variable, dayIso), [variable, dayIso]);
  const kpis = useApi(() => api.kpis(), []);

  const values = useMemo(
    () => Object.fromEntries((map.data?.rows || []).map((r) => [r.region_id, r])),
    [map.data]
  );
  const unitLabel = v.daily === "sum" ? `${v.unit}${dayIso ? " / day" : " / day (mean)"}` : v.unit;
  const rangeText = dayIso ? `${day} (IST)` : `${weekLabel} (IST, ${recent.length}-day mean)`;

  return (
    <div className="stack">
      <p className="muted" style={{ fontSize: 12.5, margin: 0 }}>
        Last {recent.length} complete days with observed weather: {weekLabel}. ERA5 reanalysis (the "actual") is published about 5 days
        after real time, so the most recent days appear as forecasts in the region explorer, not here.
      </p>
      <Async state={kpis} lines={[40, 70]}>
        {(d) => (
          <div className="grid-3">
            {d.rows.map((r) => (
              <KpiTile
                key={r.state}
                label={`${r.state} · mean temperature`}
                value={fmt(r.t_mean)}
                unit="°C"
                sub={
                  <>
                    max {fmt(r.t_max)} °C · rain {fmt(r.rain_mm)} mm in {recent.length} days · sun {fmt(r.ghi_kwh_m2_day, 1)} kWh/m²/day ·
                    demand {fmt(r.energy_met_mu, 0)} MU/day, shortage {fmt(r.shortage_mu, 1)} MU
                    <EraStatus status={r.status} />
                  </>
                }
              />
            ))}
          </div>
        )}
      </Async>

      <div className="grid-3">
        <Panel
          span={2}
          title={`${v.label} by district, ${rangeText}`}
          subtitle="Area-weighted from 0.25° ERA5 cells; temperature, humidity and wind weight sea cells down by their land share. Click a district to open it."
          actions={
            <>
              <Field>
                <Select label="Variable" groups={varGroups(meta)} value={v.label} onChange={(l) => setVariable(varKey(meta, l))} />
              </Field>
              <SegmentedControl label="Day (IST)" options={days} value={day} onChange={setDay} />
            </>
          }
          table={
            <DataTable
              columns={[
                { key: "region_name", label: "District" },
                { key: "state", label: "State" },
                { key: "value", label: unitLabel, num: true, render: (r) => fmt(r.value) },
                { key: "confidence", label: "Confidence", render: (r) => <ConfidenceBadge level={r.confidence} short /> },
              ]}
              rows={map.data?.rows || []}
            />
          }
        >
          <Async state={geo} lines={[90, 90, 90, 60]}>
            {(g) =>
              map.data ? (
                <Choropleth geo={g} values={values} format={(x) => fmt(x)} unit={unitLabel} onSelect={onOpenRegion} />
              ) : (
                <Async state={map}>{() => null}</Async>
              )
            }
          </Async>
        </Panel>

        <Panel title="Ranking" subtitle={`Top 12 districts, ${rangeText}`}>
          <Async state={map}>
            {(d) => (
              <div className="stack">
                <BarChart
                  rows={d.rows.slice(0, 12).map((r, i) => ({ key: r.region_id, label: r.region_name, value: r.value, emphasis: i === 0 }))}
                  valueFormat={(x) => fmt(x)}
                  unit={unitLabel}
                />
                {d.rows.slice(0, 12).some((r) => r.confidence === "low") && (
                  <Notice kind="warn" title="Read with care.">
                    Hatched or low-confidence districts are smaller than one ~27 km grid cell, so their value is
                    mostly the surrounding cell.
                  </Notice>
                )}
              </div>
            )}
          </Async>
        </Panel>
      </div>
    </div>
  );
}
