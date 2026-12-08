// District choropleth: one-hue sequential ramp (7 steps), low-confidence districts hatched.
import { geoMercator, geoPath } from "d3-geo";
import { scaleQuantize } from "d3-scale";
import { useMemo, useState } from "react";
import { Tip, useWidth } from "./parts.jsx";

const STEPS = ["--seq-1", "--seq-2", "--seq-3", "--seq-4", "--seq-5", "--seq-6", "--seq-7"].map((v) => `var(${v})`);

/**
 * geo: FeatureCollection (districts + states), values: { [region_id]: { value, confidence, status, name } }
 * onSelect(region_id) when a district is clicked.
 */
export function Choropleth({ geo, values, format, unit, onSelect, selected }) {
  const [ref, width] = useWidth();
  const [hover, setHover] = useState(null);
  const height = Math.round(width * 1.05);

  const { districts, states, path, color, domain } = useMemo(() => {
    const districts = geo.features.filter((f) => f.properties.region_type === "district");
    const states = geo.features.filter((f) => f.properties.region_type === "state");
    const proj = geoMercator().fitSize([width, height], { type: "FeatureCollection", features: states });
    const vals = Object.values(values).map((v) => v.value).filter((v) => v != null);
    const domain = [Math.min(...vals), Math.max(...vals)];
    return { districts, states, path: geoPath(proj), color: scaleQuantize().domain(domain).range(STEPS), domain };
  }, [geo, values, width, height]);

  return (
    <div className="viz" ref={ref}>
      <svg width={width} height={height} role="img" aria-label="District map">
        <defs>
          {/* texture channel: low-confidence districts (smaller than one grid cell) */}
          <pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" patternTransform="rotate(45)">
            <line x1="0" y1="0" x2="0" y2="6" stroke="var(--viz-ink)" strokeWidth="1.2" opacity="0.55" />
          </pattern>
        </defs>
        {districts.map((f) => {
          const v = values[f.properties.region_id];
          const d = path(f);
          const isSel = selected === f.properties.region_id;
          return (
            <g key={f.properties.region_id}
               onPointerMove={(e) => {
                 const b = e.currentTarget.ownerSVGElement.getBoundingClientRect();
                 setHover({ f, v, x: e.clientX - b.left, y: e.clientY - b.top });
               }}
               onPointerLeave={() => setHover(null)}
               onClick={() => onSelect?.(f.properties.region_id)}
               style={{ cursor: onSelect ? "pointer" : undefined }}>
              <path d={d} fill={v?.value != null ? color(v.value) : "var(--dh-well)"}
                    stroke="var(--viz-surface)" strokeWidth={hover?.f === f || isSel ? 2.5 : 0.8} />
              {v?.confidence === "low" && <path d={d} fill="url(#hatch)" pointerEvents="none" />}
            </g>
          );
        })}
        {states.map((f) => (
          <path key={f.properties.region_id} d={path(f)} fill="none" stroke="var(--viz-ink-2)" strokeWidth={1.2} pointerEvents="none" />
        ))}
      </svg>
      <div className="viz-ramp" aria-hidden="true">
        <span className="num">{format(domain[0])}</span>
        <span className="bar">{STEPS.map((c) => <i key={c} style={{ background: c }} />)}</span>
        <span className="num">{format(domain[1])} {unit}</span>
        <span style={{ marginLeft: 12, display: "inline-flex", alignItems: "center", gap: 6 }}>
          <svg width="14" height="10"><rect width="14" height="10" fill="url(#hatch)" stroke="var(--viz-axis)" /></svg>
          smaller than one grid cell
        </span>
      </div>
      {hover && (
        <Tip x={hover.x} y={hover.y + 12} width={width} head={`${hover.f.properties.name}, ${hover.f.properties.state}`}
             rows={[
               { label: unit, value: hover.v?.value != null ? format(hover.v.value) : "no data" },
               { label: "confidence", value: hover.v?.confidence ?? hover.f.properties.confidence },
               { label: "ERA5", value: hover.v?.status ?? "–" },
             ]} />
      )}
    </div>
  );
}
