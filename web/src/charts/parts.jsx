// Small shared chart pieces: width hook, legend, tooltip, table view, formatters.
import { useLayoutEffect, useRef, useState } from "react";
import "./viz.css";

export const fmt = (v, d = 1) => (v == null || Number.isNaN(v) ? "–" : Number(v).toFixed(d));
export const fmtInt = (v) => (v == null ? "–" : Math.round(v).toLocaleString("en-IN"));

const IST = 330 * 60 * 1000;
/** UTC ISO -> "27 Nov 14:30 IST" */
export function istLabel(iso, withTime = true) {
  const d = new Date(new Date(iso.endsWith("Z") ? iso : iso + "Z").getTime() + IST);
  const day = d.getUTCDate() + " " + ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"].at(d.getUTCMonth());
  if (!withTime) return day;
  return `${day} ${String(d.getUTCHours()).padStart(2, "0")}:${String(d.getUTCMinutes()).padStart(2, "0")} IST`;
}
export const utcMs = (iso) => new Date(iso.endsWith("Z") ? iso : iso + "Z").getTime();

/** Measures the element's width so SVG charts can be responsive. */
export function useWidth(initial = 640) {
  const ref = useRef(null);
  const [width, setWidth] = useState(initial);
  useLayoutEffect(() => {
    const el = ref.current;
    if (!el) return;
    // measure now (first paint at the real width), then track resizes
    setWidth(Math.max(240, Math.floor(el.getBoundingClientRect().width)));
    const ro = new ResizeObserver(([e]) => setWidth(Math.max(240, Math.floor(e.contentRect.width))));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  return [ref, width];
}

/** Legend: always present for >= 2 series; keys mirror the mark (line or swatch). */
export function Legend({ series, kind = "line" }) {
  if (!series || series.length < 2) return null;
  return (
    <div className="viz-legend" role="list">
      {series.map((s) => (
        <span key={s.key} role="listitem">
          {kind === "line" ? (
            <i className={"viz-key" + (s.dashed ? " dashed" : "")} style={{ borderColor: s.color }} />
          ) : (
            <i className="swatch" style={{ background: s.color }} />
          )}
          {s.label}
        </span>
      ))}
    </div>
  );
}

/** Tooltip: value leads (strong), label follows (secondary). Text set via React = textContent. */
export function Tip({ x, y, width, head, rows }) {
  if (x == null) return null;
  const left = Math.min(Math.max(x + 14, 0), width - 170);
  return (
    <div className="viz-tip" style={{ left, top: y }}>
      <div className="tip-head">{head}</div>
      {rows.map((r) => (
        <div className="tip-row" key={r.label}>
          {r.color && <i className={"viz-key" + (r.dashed ? " dashed" : "")} style={{ borderColor: r.color }} />}
          <b>{r.value}</b>
          <span>{r.label}</span>
        </div>
      ))}
    </div>
  );
}

/** Table view: every value reachable without hovering. */
export function DataTable({ columns, rows, maxHeight }) {
  return (
    <div className="viz-table-wrap" style={maxHeight ? { maxHeight } : undefined}>
      <table className="viz-table">
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c.key} className={c.num ? "num" : undefined}>
                {c.label}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r, i) => (
            <tr key={r.id ?? i}>
              {columns.map((c) => (
                <td key={c.key} className={c.num ? "num" : undefined}>
                  {c.render ? c.render(r) : r[c.key]}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
