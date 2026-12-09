// One delivery day of 15-minute prices: actual vs forecast with the forecast's 90% range as a band.
// The selected block is controlled by the parent (hover, arrow keys and the slider all set it).
import { scaleLinear } from "d3-scale";
import { area, line } from "d3-shape";
import { useWidth } from "./parts.jsx";

const FC = "var(--viz-1)";
const AC = "var(--dh-fg)";
export const blockLabel = (b) => {
  const t = (m) => `${String(Math.floor(m / 60) % 24).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
  return `${t((b - 1) * 15)}–${t(b * 15)}`;
};

/** rows: [{ block 1..96, mcp, forecast, lo, hi }] */
export function DayPriceChart({ rows, selected, onSelect, height = 320, yMax = 12000 }) {
  const [ref, width] = useWidth();
  const m = { top: 26, right: 70, bottom: 28, left: 52 };
  const w = width - m.left - m.right;
  const h = height - m.top - m.bottom;
  const x = scaleLinear().domain([1, 96]).range([0, w]);
  const y = scaleLinear().domain([0, yMax]).range([h, 0]);
  const band = area().defined((r) => r.lo != null && r.hi != null).x((r) => x(r.block)).y0((r) => y(r.lo)).y1((r) => y(r.hi));
  const fc = line().defined((r) => r.forecast != null).x((r) => x(r.block)).y((r) => y(r.forecast));
  const ac = line().defined((r) => r.mcp != null).x((r) => x(r.block)).y((r) => y(r.mcp));
  const sel = rows.find((r) => r.block === selected);
  const last = rows.at(-1);
  // end labels sit at each line's last value, pushed apart when the lines end close together
  let fy = last ? y(last.forecast) : 0;
  let ay = last && last.mcp != null ? y(last.mcp) : null;
  if (last && ay != null && Math.abs(fy - ay) < 14) {
    const mid = (fy + ay) / 2;
    const up = last.forecast >= last.mcp;
    fy = mid + (up ? -7 : 7);
    ay = mid + (up ? 7 : -7);
  }

  const pick = (e) => {
    const box = e.currentTarget.getBoundingClientRect();
    const b = Math.round(x.invert(e.clientX - box.left));
    onSelect(Math.min(96, Math.max(1, b)));
  };
  const onKey = (e) => {
    if (e.key === "ArrowRight") onSelect(Math.min(96, selected + 1));
    if (e.key === "ArrowLeft") onSelect(Math.max(1, selected - 1));
  };

  return (
    <div className="viz day-price" ref={ref}>
      <svg
        width={width}
        height={height}
        role="img"
        aria-label="Forecast and actual market clearing price for each 15-minute block, with the forecast's 90% range"
        tabIndex={0}
        onKeyDown={onKey}
      >
        <g transform={`translate(${m.left},${m.top})`}>
          <g className="grid">
            {y.ticks(4).map((t) => (
              <line key={t} x1={0} x2={w} y1={y(t)} y2={y(t)} />
            ))}
          </g>
          <g className="axis">
            {y.ticks(4).map((t) => (
              <text key={t} x={-8} y={y(t)} dy="0.32em" textAnchor="end">
                {t.toLocaleString("en-IN")}
              </text>
            ))}
            {[1, 9, 17, 25, 33, 41, 49, 57, 65, 73, 81, 89].map((b) => (
              <text key={b} x={x(b)} y={h + 18} textAnchor="middle">
                {blockLabel(b).slice(0, 5)}
              </text>
            ))}
            <text x={-m.left + 2} y={-14} className="axis-title">₹/MWh</text>
          </g>
          {sel && <rect className="day-price-sel" x={x(selected) - Math.max(3, w / 192)} y={0} width={Math.max(6, w / 96)} height={h} />}
          <path d={band(rows)} fill={FC} opacity={0.16} />
          <path d={fc(rows)} fill="none" stroke={FC} strokeWidth={2} />
          {rows.some((r) => r.mcp != null) && <path d={ac(rows)} fill="none" stroke={AC} strokeWidth={2} />}
          {sel && (
            <>
              <circle cx={x(sel.block)} cy={y(sel.forecast)} r={4.5} fill={FC} stroke="var(--dh-raised)" strokeWidth={2} />
              {sel.mcp != null && <circle cx={x(sel.block)} cy={y(sel.mcp)} r={4.5} fill="var(--dh-raised)" stroke={AC} strokeWidth={2} />}
            </>
          )}
          {last && (
            <g className="day-price-ends">
              <text x={w + 8} y={fy} dy="0.32em" style={{ fill: FC }}>Forecast</text>
              {ay != null && <text x={w + 8} y={ay} dy="0.32em">Actual</text>}
            </g>
          )}
          <rect width={w} height={h} fill="transparent" onMouseMove={pick} onClick={pick} style={{ cursor: "crosshair" }} />
        </g>
      </svg>
      <div className="day-price-slider" style={{ marginLeft: m.left, marginRight: m.right }}>
        <input
          type="range"
          min={1}
          max={96}
          value={selected}
          onChange={(e) => onSelect(Number(e.target.value))}
          aria-label="Block"
          aria-valuetext={blockLabel(selected)}
        />
      </div>
    </div>
  );
}
