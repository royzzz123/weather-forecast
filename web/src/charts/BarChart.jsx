// Horizontal bar chart, single series, sorted. One bar can be emphasised; values are direct-labelled.
import { scaleLinear } from "d3-scale";
import { useState } from "react";
import { Tip, useWidth } from "./parts.jsx";

/** rows: [{ key, label, value, emphasis? }]; valueFormat(v) -> string */
export function BarChart({ rows, valueFormat = (v) => v.toFixed(0), unit = "", color = "var(--viz-1)", rowHeight = 30 }) {
  const [ref, width] = useWidth();
  const [hover, setHover] = useState(null);
  const labelW = Math.min(170, width * 0.38);
  const valueW = 64;
  const w = Math.max(40, width - labelW - valueW);
  const x = scaleLinear().domain([0, Math.max(...rows.map((r) => r.value)) || 1]).range([0, w]);
  const height = rows.length * rowHeight;
  return (
    <div className="viz" ref={ref}>
      <svg width={width} height={height} role="img" aria-label="Bar chart">
        {rows.map((r, i) => {
          const y0 = i * rowHeight;
          const bw = Math.max(2, x(r.value));
          return (
            <g key={r.key} onPointerMove={(e) => setHover({ r, y: y0 })} onPointerLeave={() => setHover(null)}>
              <rect x={0} y={y0} width={width} height={rowHeight} fill="transparent" />
              <text className="direct-label" x={labelW - 10} y={y0 + rowHeight / 2} dy="0.32em" textAnchor="end"
                    style={r.emphasis ? { fill: "var(--viz-ink)", fontWeight: 600 } : undefined}>
                {r.label}
              </text>
              {/* 4px rounded data-end, square at the baseline */}
              <path
                d={`M${labelW},${y0 + 6} h${bw - 4} a4,4 0 0 1 4,4 v${rowHeight - 20} a4,4 0 0 1 -4,4 h${-(bw - 4)} z`}
                fill={color}
                opacity={hover && hover.r.key !== r.key ? 0.55 : r.emphasis || !rows.some((q) => q.emphasis) ? 1 : 0.55}
              />
              <text className="direct-label" x={labelW + bw + 6} y={y0 + rowHeight / 2} dy="0.32em"
                    style={{ fill: "var(--viz-ink)", fontVariantNumeric: "tabular-nums" }}>
                {valueFormat(r.value)}
              </text>
            </g>
          );
        })}
      </svg>
      {hover && (
        <Tip x={labelW + x(hover.r.value)} y={hover.y} width={width} head={hover.r.label}
             rows={[{ label: unit, value: valueFormat(hover.r.value) }]} />
      )}
    </div>
  );
}
