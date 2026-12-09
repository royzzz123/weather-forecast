// Data sources: where every number comes from, how raw data becomes what the dashboard shows,
// and the quality checks along the way (the former Data quality page, below).
import { DataTable } from "../charts/parts.jsx";
import { Panel } from "../components/ui.jsx";
import { QualityView } from "./QualityView.jsx";
import "./forecast-flow.css";

const SOURCES = [
  { id: "ecmwf", source: "ECMWF IFS forecasts (via Open-Meteo)", gives: "Hourly weather forecast, 7 days ahead; 28 km everywhere, 9 km for Goa, Kerala, Mumbai", use: "District forecasts; weather for the price model", when: "Daily 00z run (+18z at price nodes), ~8 h after issue" },
  { id: "archive", source: "Forecast archive (Open-Meteo Previous Runs)", gives: "Forecasts as issued ≥ 2 days before each hour, back to 2023, at 38 places", use: "Training the price model on honest, in-advance weather", when: "Daily top-up" },
  { id: "era5", source: "ERA5 reanalysis (ECMWF, via Open-Meteo)", gives: "What the weather actually was, hourly", use: "The 'actual' on maps and charts; scoring forecasts", when: "Daily; ~5 days late, final after ~3 months" },
  { id: "iex", source: "IEX day-ahead market", gives: "Clearing price (MCP) for each 15-minute block, plus bids", use: "What the price model predicts; recent prices as inputs", when: "Daily, ~13:00 IST for the next day" },
  { id: "psp", source: "Grid-India daily report (PSP)", gives: "Demand per state; all-India demand, solar and wind per 15 minutes", use: "Step 1 of the price forecast (what drives the price)", when: "Daily, ~11:00 IST for the day before" },
  { id: "metar", source: "Airport observations (METAR, Iowa Environmental Mesonet)", gives: "Measured temperature and wind at 19 airports", use: "Checking forecasts against real instruments; station correction", when: "Daily" },
  { id: "gc", source: "GraphCast (Google DeepMind, run here)", gives: "AI weather forecast from the same starting data", use: "Comparison with ECMWF at airports", when: "27 runs, Nov 2026" },
  { id: "maps", source: "Maps and terrain", gives: "District and state boundaries (geoBoundaries), land/sea (Natural Earth), terrain height (Copernicus 90 m), population (WorldPop 2020, 1 km)", use: "Turning grid squares into district values", when: "Once" },
];

const PIPELINE = [
  { n: 1, title: "Collect", lines: ["11 scheduled jobs on AWS", "Each runs again safely; late or failed runs retry"], note: "cron on the server" },
  { n: 2, title: "Raw files (bronze)", lines: ["Every download kept exactly as received", "Fingerprinted, never edited"], note: "the source of truth: everything below can be rebuilt" },
  { n: 3, title: "Checked tables (silver)", lines: ["Units and types fixed", "Impossible values removed and logged", "Re-sent data versioned; preliminary vs final kept apart"], note: "every check is listed below" },
  { n: 4, title: "District values (gold)", lines: ["Grid squares → districts and states", "Height and land/sea corrections", "Forecast 'as known at' any time"], note: "also exported as Parquet" },
  { n: 5, title: "Use", lines: ["This dashboard and the chat", "The price model", "The API"], note: "read-only" },
];

export function SourcesView() {
  return (
    <div className="stack">
      <Panel title="Where the data comes from" subtitle="Every number on this dashboard traces back to one of these sources, all public.">
        <DataTable
          columns={[
            { key: "source", label: "Source" },
            { key: "gives", label: "What it gives" },
            { key: "use", label: "Used for" },
            { key: "when", label: "How often / delay" },
          ]}
          rows={SOURCES}
          maxHeight="none"
        />
      </Panel>

      <Panel
        title="How raw data becomes what you see"
        subtitle="Three layers. Raw files are never changed, so any number can be rebuilt and traced back to the file it came from."
      >
        <ol className="flow flow-5" aria-label="Data pipeline">
          {PIPELINE.map((s, i) => (
            <li key={s.n} className={"flow-step" + (s.n === 4 ? " is-key" : "")}>
              <div className="flow-head">
                <span className="flow-n" aria-hidden="true">{s.n}</span>
                <b>{s.title}</b>
              </div>
              <ul>
                {s.lines.map((l) => (
                  <li key={l}>{l}</li>
                ))}
              </ul>
              <span className="flow-note">{s.note}</span>
              {i < PIPELINE.length - 1 && <span className="flow-arrow" aria-hidden="true" />}
            </li>
          ))}
        </ol>
        <div className="flow-bottom">
          <div>
            <h3 className="flow-h">From grid squares to a district value</h3>
            <ol className="explain">
              <li>Weather comes on a grid of squares (~28 km, or ~9 km). Districts are irregular shapes that cut across them.</li>
              <li>A district's value is a <b>weighted average</b> of every square it touches, weighted by how much of the square lies inside. Squares that are mostly sea count less for temperature, humidity and wind.</li>
              <li><b>Height correction:</b> a square's temperature is for its average height; air is about 6.5 °C cooler per km up, so each district's value is moved to its real terrain height (Idukki −1.2 °C, North Goa +0.6 °C).</li>
              <li><b>Population option:</b> the same average weighted by where people live (Kerala comes out 1.3 °C warmer: people live on the coast, not in the hills).</li>
              <li>Districts smaller than one square (Mumbai) are flagged <b>low confidence</b>.</li>
            </ol>
          </div>
          <div>
            <h3 className="flow-h">Corrections, reruns and late data</h3>
            <ol className="explain">
              <li><b>Rerun a job:</b> nothing changes; files already loaded are skipped.</li>
              <li><b>Late forecast run:</b> it fills its own slot when it arrives; it never overwrites a newer one.</li>
              <li><b>Corrected data</b> (ERA5 final, a re-issued Grid-India report): stored next to the old version; the final or latest one wins.</li>
              <li><b>Point in time:</b> any forecast can be shown exactly as it was known at a chosen moment (no hindsight).</li>
              <li><b>A source is late:</b> a 6-hourly health check raises an alert (the panel below).</li>
            </ol>
          </div>
        </div>
      </Panel>

      <div className="section-head">
        <div>
          <h2>Quality checks</h2>
          <p className="muted">Freshness of every source, what each check found, and which districts to read with care.</p>
        </div>
      </div>
      <QualityView />
    </div>
  );
}
