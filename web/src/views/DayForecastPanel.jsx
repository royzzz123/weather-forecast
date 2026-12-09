// Headline of the prices page: one delivery day, forecast vs actual for every 15-minute block,
// with the 90% range and the day's accuracy. Read it like a weather forecast for prices.
import { useEffect, useState } from "react";
import { DayPriceChart, blockLabel } from "../charts/DayPriceChart.jsx";
import { DataTable, fmtInt } from "../charts/parts.jsx";
import { Async, Panel } from "../components/ui.jsx";
import { Badge, Button, Select } from "../ds/index.js";
import { api, useApi } from "../api/client.js";
import { dayLabel } from "../lib/meta.jsx";
import "./day-forecast.css";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const longDay = (iso) => {
  const d = new Date(iso + "T00:00:00Z");
  return `${["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"][d.getUTCDay()]} ${dayLabel(iso)} ${iso.slice(0, 4)}`;
};
const prevDay = (iso) => new Date(Date.parse(iso + "T00:00:00Z") - 86400000).toISOString().slice(0, 10);
const rs = (v) => (v == null ? "–" : fmtInt(Math.round(v)));

export function DayForecastPanel() {
  const [date, setDate] = useState(null);
  const day = useApi(() => api.mcpDay(date), [date]);
  const [block, setBlock] = useState(76); // 18:45, the evening peak

  // the evening peak is where the money is; start there for every new day
  useEffect(() => setBlock(76), [day.data?.date]);

  return (
    <Async state={day} lines={[40, 90, 90]}>
      {(d) => {
        if (!d.rows.length) return null;
        const i = d.dates.indexOf(d.date);
        const groups = Object.entries(
          d.dates.reduce((acc, iso) => ((acc[`${MONTHS[Number(iso.slice(5, 7)) - 1]} ${iso.slice(0, 4)}`] ||= []).push(longDay(iso)), acc), {})
        ).map(([label, options]) => ({ label, options: options.reverse() })).reverse();
        const sel = d.rows.find((r) => r.block === block) || d.rows[0];
        return (
          <Panel
            title={`Day-ahead price forecast · ${longDay(d.date)}${d.live ? " · live" : ""}`}
            subtitle="IEX day-ahead market, all-India. Made at 10:00 IST the day before, for all 96 blocks. The shaded band is the forecast's 90% range, set from its own errors over the previous 28 days."
            actions={
              <div className="dayfc-nav">
                <Button onClick={() => setDate(d.dates[i - 1])} disabled={i <= 0} aria-label="Previous day">‹</Button>
                <Select label="Delivery day" groups={groups} value={longDay(d.date)} onChange={(l) => setDate(d.dates.find((x) => longDay(x) === l))} />
                <Button onClick={() => setDate(d.dates[i + 1])} disabled={i >= d.dates.length - 1} aria-label="Next day">›</Button>
              </div>
            }
            table={
              <DataTable
                columns={[
                  { key: "block", label: "Block", render: (r) => blockLabel(r.block) },
                  { key: "forecast", label: "Forecast ₹/MWh", num: true, render: (r) => rs(r.forecast) },
                  { key: "range", label: "90% range", render: (r) => `${rs(r.lo)}–${rs(r.hi)}` },
                  { key: "mcp", label: "Actual ₹/MWh", num: true, render: (r) => rs(r.mcp) },
                ]}
                rows={d.rows.map((r) => ({ ...r, id: r.block }))}
              />
            }
          >
            <div className="dayfc-top">
              {d.live ? (
                <Badge>Live: made {d.made_at?.slice(0, 16).replace("T", " ")} UTC, model trained to {d.trained_through}</Badge>
              ) : (
                <Badge>Backtest day: model trained only on earlier weeks</Badge>
              )}
              <span className="dayfc-spacer" />
              <span className="dayfc-acc-label">Day accuracy</span>
              <span className="dayfc-acc">
                {d.accuracy_pct == null ? `awaiting actual (${d.actual_blocks}/96)` : `${d.accuracy_pct.toFixed(1)}%`}
              </span>
            </div>
            {d.accuracy_pct == null && (
              <p className="muted dayfc-wait">
                This is a forecast for a day that hasn't been auctioned yet. IEX publishes the result around 13:00 IST on{" "}
                {longDay(prevDay(d.date))}; it is picked up at 14:15 IST (again at 16:15), and then the actual line and the day
                accuracy appear here. Use ‹ to see days already scored.
              </p>
            )}
            <div className="dayfc-readout" aria-live="polite">
              <div>
                <span>Block</span>
                <b>{blockLabel(sel.block)}</b>
              </div>
              <div>
                <span>Forecast MCP, ₹/MWh</span>
                <b className="fc">{rs(sel.forecast)}</b>
              </div>
              <div>
                <span>90% range, ₹/MWh</span>
                <b className="fc">{sel.lo == null ? "–" : `${rs(sel.lo)}–${rs(sel.hi)}`}</b>
              </div>
              <div>
                <span>Actual MCP, ₹/MWh</span>
                <b>{rs(sel.mcp)}</b>
              </div>
            </div>
            <DayPriceChart rows={d.rows} selected={sel.block} onSelect={setBlock} />
            <p className="muted dayfc-foot">
              Day accuracy = 100 − total absolute error ÷ total actual price for the day.
              {d.range_hit_day_pct != null && ` The 90% range held for ${d.range_hit_day_pct.toFixed(0)}% of this day's blocks.`}
              {d.range_hit_all_pct != null && ` Over the backtest year it held for ${d.range_hit_all_pct.toFixed(0)}% of blocks (it aims for 90%).`}{" "}
              Model: 15-minute system forecast from weather + price-cap classifier; retrained every Sunday on a temporary AWS
              machine, run here each morning at 09:30 IST.
            </p>
          </Panel>
        );
      }}
    </Async>
  );
}
