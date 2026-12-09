// Forecast skill for what drives the price: all-India demand, solar, wind and net demand for each
// 15-minute block of day T, made before 10:00 IST on T-1, against repeating the latest known day.
import { DataTable, fmt, fmtInt } from "../charts/parts.jsx";
import { Async, KpiTile, Panel } from "../components/ui.jsx";
import { api, useApi } from "../api/client.js";

const LABEL = { demand_mw: "Demand", solar_mw: "Solar output", wind_mw: "Wind output", net_demand_mw: "Net demand" };

export function PriceDriversSkill() {
  const v2 = useApi(() => api.mcpV2(), []);
  return (
    <Async state={v2} lines={[40]}>
      {(d) => {
        const rows = d.stage1_block || [];
        if (!rows.length) return null;
        const by = (t, m) => rows.find((r) => r.target === t && r.model === m);
        const targets = Object.keys(LABEL).filter((t) => by(t, "model") && by(t, "persist"));
        return (
          <Panel
            title="Forecasts of what drives the price"
            subtitle="Step 1 of the price forecast: all-India demand, solar and wind for every 15-minute block of tomorrow, made from the weather forecast before 10:00 IST. Compared with simply repeating the latest day Grid-India has published (3 days earlier). Last 42 days."
            table={
              <DataTable
                columns={[
                  { key: "target", label: "Forecast of", render: (r) => LABEL[r.target] },
                  { key: "model", label: "Method", render: (r) => (r.model === "persist" ? "Repeat latest known day" : "Weather-driven model") },
                  { key: "mae_mw", label: "Typical error, MW", num: true, render: (r) => fmtInt(r.mae_mw) },
                  { key: "wape_pct", label: "Error % of actual", num: true, render: (r) => fmt(r.wape_pct, 1) },
                ]}
                rows={rows.map((r, i) => ({ ...r, id: i }))}
              />
            }
          >
            <div className="grid-4">
              {targets.map((t) => {
                const m = by(t, "model");
                const p = by(t, "persist");
                return (
                  <KpiTile
                    key={t}
                    label={`${LABEL[t]} · accuracy`}
                    value={fmt(100 - m.wape_pct, 1)}
                    unit="%"
                    sub={`typical error ${fmtInt(m.mae_mw)} MW, ${fmt(100 * (1 - m.mae_mw / p.mae_mw), 0)}% less than repeating the latest known day (${fmtInt(p.mae_mw)} MW)`}
                  />
                );
              })}
            </div>
          </Panel>
        );
      }}
    </Async>
  );
}
