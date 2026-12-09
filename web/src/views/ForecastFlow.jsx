// Infographic for the prices page: how tomorrow's price is forecast, in two steps, and when.
import { BarChart } from "../charts/BarChart.jsx";
import { fmt } from "../charts/parts.jsx";
import { Panel } from "../components/ui.jsx";
import { api, useApi } from "../api/client.js";
import "./forecast-flow.css";

const STEPS = [
  {
    n: 1,
    title: "Weather forecast",
    lines: ["Temperature and humidity where people live (34 places, 22 states)", "Sunshine and cloud at solar parks", "Wind at wind farms"],
    note: "ECMWF forecast, issued before 10:00 IST",
  },
  {
    n: 2,
    title: "What drives the price",
    lines: ["Demand: heat and humidity mean more AC", "Solar output", "Wind output"],
    result: "Net demand = demand − solar − wind",
    note: "the part coal and gas must cover; 15-minute and state-level models",
  },
  {
    n: 3,
    title: "Price model",
    lines: ["Forecast net demand (step 2)", "Recent prices: yesterday, last week", "Calendar: weekday, holiday, time of day", "Will the block hit the ₹10,000 cap?"],
    note: "trained on 3 years, retrained every Sunday",
  },
  {
    n: 4,
    title: "Tomorrow's prices",
    lines: ["96 prices, one per 15-minute block", "Each with a 90% range"],
    note: "the chart above",
  },
];

const TIMELINE = [
  { t: "09:30", d: "today", what: "Forecast for tomorrow is made" },
  { t: "10:00", d: "today", what: "Buyers and sellers place bids" },
  { t: "~13:00", d: "today", what: "IEX publishes tomorrow's prices" },
  { t: "14:15", d: "today", what: "Actual appears here; accuracy scored" },
  { t: "00:00", d: "tomorrow", what: "Power flows at those prices" },
];

export function ForecastFlow() {
  const v2 = useApi(() => api.mcpV2(), []);
  const year = (v2.data?.rows || []).filter((r) => r.history?.startsWith("one year"));
  const pick = (m) => year.find((r) => r.model === m)?.mae_paise_kwh;
  const bars = [
    { key: "two", label: "Weather → drivers → price", value: pick("gbm_causal_block_capaware"), emphasis: true },
    { key: "direct", label: "Weather straight into price", value: pick("gbm_weather_capaware") },
    { key: "naive", label: "Just repeat yesterday's price", value: pick("naive_d1") },
  ].filter((b) => b.value != null);

  return (
    <Panel
      title="How tomorrow's price is forecast"
      subtitle="Two steps: first forecast what drives the price, then the price itself. Weather does not set the price; it changes demand, solar and wind, and those set the price."
    >
      <ol className="flow" aria-label="Forecast steps">
        {STEPS.map((s, i) => (
          <li key={s.n} className={"flow-step" + (s.n === 2 ? " is-key" : "")}>
            <div className="flow-head">
              <span className="flow-n" aria-hidden="true">{s.n}</span>
              <b>{s.title}</b>
            </div>
            <ul>
              {s.lines.map((l) => (
                <li key={l}>{l}</li>
              ))}
            </ul>
            {s.result && <div className="flow-result">{s.result}</div>}
            <span className="flow-note">{s.note}</span>
            {i < STEPS.length - 1 && <span className="flow-arrow" aria-hidden="true" />}
          </li>
        ))}
      </ol>

      <div className="flow-bottom">
        <div>
          <h3 className="flow-h">One day in the day-ahead market</h3>
          <ol className="timeline">
            {TIMELINE.map((e) => (
              <li key={e.t + e.d}>
                <span className="tl-time">
                  {e.t} <small>{e.d}</small>
                </span>
                <span className="tl-dot" aria-hidden="true" />
                <span className="tl-what">{e.what}</span>
              </li>
            ))}
          </ol>
          <p className="muted flow-small">
            A day is priced in 96 blocks of 15 minutes (00:00–00:15, 00:15–00:30, …), because demand, sun and wind change
            through the day: cheap at midday when solar is plentiful, often at the ₹10,000/MWh cap (₹10 a unit) in the
            morning and evening peaks.
          </p>
        </div>
        {bars.length > 0 && (
          <div>
            <h3 className="flow-h">Why two steps? Typical error over a full year</h3>
            <BarChart rows={bars} valueFormat={(x) => fmt(x, 1)} unit="paise/kWh, lower is better" />
            <p className="muted flow-small">
              364 test days, each forecast made only with what was known at 10:00 IST the day before.
            </p>
          </div>
        )}
      </div>
    </Panel>
  );
}
