// App-level building blocks composed from ds/ pieces. Styling only via tokens.
import { useState } from "react";
import { Alert, Badge, SegmentedControl, Skeleton, Status } from "../ds/index.js";
import "./ui.css";

/** Card with a title row; optional chart/table switch when `table` is given. */
export function Panel({ title, subtitle, actions, table, children, span = 1 }) {
  const [view, setView] = useState("Chart");
  return (
    <section className="panel" style={{ gridColumn: `span ${span}` }}>
      <header className="panel-head">
        <div>
          <h2>{title}</h2>
          {subtitle && <p>{subtitle}</p>}
        </div>
        <div className="panel-actions">
          {actions}
          {table && <SegmentedControl label="View" options={["Chart", "Table"]} value={view} onChange={setView} />}
        </div>
      </header>
      <div className="panel-body">{table && view === "Table" ? table : children}</div>
    </section>
  );
}

export function KpiTile({ label, value, unit, sub, badge }) {
  return (
    <div className="kpi">
      <span className="kpi-label">{label}</span>
      <span className="kpi-value">
        {value}
        {unit && <small>{unit}</small>}
      </span>
      <span className="kpi-sub">
        {sub}
        {badge}
      </span>
    </div>
  );
}

/** ERA5 preliminary/final as a status dot + word (never colour alone). */
export function EraStatus({ status }) {
  return status === "final" ? <Status state="live">final ERA5</Status> : <Status state="wait">preliminary ERA5</Status>;
}

const CONF = { high: ["green", "high confidence"], medium: [undefined, "medium confidence"], low: ["blue", "low confidence"] };
export function ConfidenceBadge({ level, short = false }) {
  const [tone, text] = CONF[level] || [undefined, level];
  return <Badge tone={tone}>{short ? level : text}</Badge>;
}

export function Loading({ lines }) {
  return <Skeleton lines={lines} />;
}

export function ErrorBox({ error }) {
  return (
    <Alert kind="bad" title="Could not load this panel">
      {String(error?.message || error)}
    </Alert>
  );
}

/** Renders loading / error / content for a useApi() state. */
export function Async({ state, children, lines }) {
  if (state.loading && !state.data) return <Loading lines={lines} />;
  if (state.error) return <ErrorBox error={state.error} />;
  return children(state.data);
}

export function Field({ children }) {
  return <div className="field">{children}</div>;
}
