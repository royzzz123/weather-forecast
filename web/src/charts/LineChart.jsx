// Time-series line chart: <= 3 series, one y-axis, crosshair + one tooltip for every series.
import { scaleLinear, scaleTime } from "d3-scale";
import { line } from "d3-shape";
import { useMemo, useState } from "react";
import { Legend, Tip, useWidth } from "./parts.jsx";

/**
 * series: [{ key, label, color, dashed?, points: [{ x: ms, y: number|null }] }]
 * marker: { x: ms, label } — a vertical reference line (e.g. "forecast issued")
 * xFormat(ms) -> tick / tooltip label;  yFormat(v) -> string;  yLabel: axis title with unit
 */
export function LineChart({ series, height = 260, marker, xFormat, xTickFormat, yFormat = (v) => v.toFixed(1), yLabel, xTicks = 7, zeroBased = false, xType = "time", showPoints = false }) {
  const [ref, width] = useWidth();
  const [hover, setHover] = useState(null);
  const m = { top: 22, right: 16, bottom: 26, left: 44 };
  const w = width - m.left - m.right;
  const h = height - m.top - m.bottom;

  const { x, y, xs } = useMemo(() => {
    const all = series.flatMap((s) => s.points).filter((p) => p.y != null);
    const xMin = Math.min(...all.map((p) => p.x));
    const xMax = Math.max(...all.map((p) => p.x));
    let yMin = Math.min(...all.map((p) => p.y));
    let yMax = Math.max(...all.map((p) => p.y));
    if (zeroBased) yMin = Math.min(0, yMin);
    const pad = (yMax - yMin || 1) * 0.08;
    const xs = [...new Set(series.flatMap((s) => s.points.map((p) => p.x)))].sort((a, b) => a - b);
    return {
      x: (xType === "time" ? scaleTime() : scaleLinear()).domain([xMin, xMax]).range([0, w]),
      y: scaleLinear().domain([zeroBased ? yMin : yMin - pad, yMax + pad]).nice().range([h, 0]),
      xs,
    };
  }, [series, w, h, zeroBased, xType]);

  if (!series.some((s) => s.points.length)) return null;
  const path = line().defined((p) => p.y != null).x((p) => x(p.x)).y((p) => y(p.y));

  const onMove = (e) => {
    const box = e.currentTarget.getBoundingClientRect();
    const px = +x.invert(e.clientX - box.left);
    let best = xs[0];
    for (const v of xs) if (Math.abs(v - px) < Math.abs(best - px)) best = v;
    setHover({ x: best, py: e.clientY - box.top });
  };

  const rows = hover
    ? series.map((s) => {
        const p = s.points.find((q) => q.x === hover.x);
        return { label: s.label, color: s.color, dashed: s.dashed, value: p && p.y != null ? yFormat(p.y) : "–" };
      })
    : [];

  return (
    <div className="viz" ref={ref}>
      <Legend series={series} />
      <svg width={width} height={height} role="img" aria-label={series.map((s) => s.label).join(", ")}>
        <g transform={`translate(${m.left},${m.top})`}>
          <g className="grid">
            {y.ticks(5).map((t) => (
              <line key={t} x1={0} x2={w} y1={y(t)} y2={y(t)} />
            ))}
          </g>
          <g className="axis">
            {y.ticks(5).map((t) => (
              <text key={t} className="tick" x={-8} y={y(t)} dy="0.32em" textAnchor="end">
                {yFormat(t)}
              </text>
            ))}
            {x.ticks(xTicks).map((t) => (
              <text key={+t} className="tick" x={x(t)} y={h + 18} textAnchor="middle">
                {(xTickFormat || xFormat)(+t)}
              </text>
            ))}
            <line x1={0} x2={w} y1={h} y2={h} />
            {yLabel && (
              <text className="axis-title" x={-m.left + 2} y={-12}>
                {yLabel}
              </text>
            )}
          </g>
          {marker && x(marker.x) >= 0 && x(marker.x) <= w && (
            <g>
              <line className="marker-line" x1={x(marker.x)} x2={x(marker.x)} y1={0} y2={h} />
              <text className="marker-label" x={x(marker.x) + 4} y={10}>
                {marker.label}
              </text>
            </g>
          )}
          {series.map((s) => (
            <path key={s.key} className={"line" + (s.dashed ? " dashed" : "")} d={path(s.points)} stroke={s.color} />
          ))}
          {showPoints &&
            series.map((s) =>
              s.points.filter((p) => p.y != null).map((p) => (
                <circle key={s.key + p.x} className="dot" cx={x(p.x)} cy={y(p.y)} r={4} fill={s.color} />
              ))
            )}
          {hover && (
            <g>
              <line className="crosshair" x1={x(hover.x)} x2={x(hover.x)} y1={0} y2={h} />
              {series.map((s) => {
                const p = s.points.find((q) => q.x === hover.x);
                return p && p.y != null ? <circle key={s.key} className="dot" cx={x(p.x)} cy={y(p.y)} r={4} fill={s.color} /> : null;
              })}
            </g>
          )}
          <rect className="hit" width={w} height={h} onPointerMove={onMove} onPointerLeave={() => setHover(null)} />
        </g>
      </svg>
      {hover && <Tip x={x(hover.x) + m.left} y={Math.max(0, hover.py - 20)} width={width} head={xFormat(hover.x)} rows={rows} />}
    </div>
  );
}
