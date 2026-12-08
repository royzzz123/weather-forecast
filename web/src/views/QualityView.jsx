// Data quality and lineage: what was checked, what was flagged, what is still preliminary.
import { DataTable, fmtInt } from "../charts/parts.jsx";
import { Async, ConfidenceBadge, EraStatus, Panel } from "../components/ui.jsx";
import { Timeline } from "../ds/index.js";
import { api, useApi } from "../api/client.js";
import { dayLabel, useMeta } from "../lib/meta.jsx";

const CHECKS = {
  clipped_small_negative: "Tiny negatives (de-accumulation noise) set to 0",
  out_of_range: "Impossible value removed",
  null: "Missing value",
  snapped_coordinate: "Point moved > 20 km by the source",
  duplicate_key: "Duplicate hour in a file",
  parse_error: "File could not be read",
};

export function QualityView() {
  const meta = useMeta();
  const q = useApi(() => api.quality(), []);
  return (
    <Async state={q}>
      {(d) => {
        const files = d.ingest.reduce((a, r) => a + r.files, 0);
        const rows = d.ingest.reduce((a, r) => a + r.rows, 0);
        const allPrelim = d.status.every((s) => s.status === "preliminary");
        return (
          <div className="grid-2">
            <Panel
              title="Pipeline health"
              subtitle="How old the newest value of each source is, against its normal publishing lag. A late source fails the 6-hourly health job, which raises an alert."
            >
              <DataTable
                columns={[
                  { key: "source", label: "Source" },
                  { key: "latest", label: "Newest value (UTC)", render: (r) => (r.latest || "–").slice(0, 16) },
                  { key: "age_h", label: "Age h", num: true, render: (r) => (r.age_h == null ? "–" : fmtInt(r.age_h)) },
                  { key: "max_h", label: "Allowed h", num: true },
                  { key: "ok", label: "State", render: (r) => (r.ok ? "on time" : "late") },
                ]}
                rows={(d.freshness || []).map((r) => ({ ...r, id: r.source }))}
              />
              {d.jobs.length > 0 && (
                <DataTable
                  columns={[
                    { key: "job", label: "Recent job" },
                    { key: "finished", label: "Finished (UTC)", render: (r) => (r.finished || "").slice(0, 16).replace("T", " ") },
                    { key: "status", label: "Result" },
                  ]}
                  rows={d.jobs.slice(0, 8).map((r, i) => ({ ...r, id: i }))}
                />
              )}
            </Panel>
            <Panel title="Lineage" subtitle="Where the numbers on this dashboard come from.">
              <Timeline
                steps={[
                  { title: `Bronze: ${fmtInt(files)} raw files landed`, when: "content-addressed, never changed", state: "done" },
                  { title: `Silver: ${fmtInt(rows)} rows typed, unit-checked, versioned`, when: "reruns skip loaded files", state: "done" },
                  { title: `Gold: ${meta.regions.length} regions × hourly`, when: `boundaries ${meta.boundary.version}`, state: "done" },
                  {
                    title: allPrelim ? "ERA5 final replaces preliminary" : "ERA5 final received",
                    when: allPrelim ? "expected ~3 months after the data (monthly job)" : "done",
                    state: allPrelim ? "next" : "done",
                  },
                ]}
              />
            </Panel>
            <Panel title="Status by day" subtitle="ERA5 starts preliminary (ERA5T) and becomes final about 3 months later.">
              <DataTable
                columns={[
                  { key: "day", label: "Day (IST)", render: (r) => dayLabel(r.day.slice(0, 10)) },
                  { key: "status", label: "Status", render: (r) => <EraStatus status={r.status} /> },
                ]}
                rows={d.status}
              />
            </Panel>
            <Panel title="Checks that fired" subtitle="Each finding is logged with the file it came from.">
              <DataTable
                columns={[
                  { key: "check_name", label: "Check", render: (r) => CHECKS[r.check_name] || r.check_name },
                  { key: "detail", label: "Variable" },
                  { key: "n", label: "Values", num: true, render: (r) => fmtInt(r.n) },
                  { key: "files", label: "Files", num: true },
                ]}
                rows={d.dq}
              />
            </Panel>
            <Panel title="Districts to read with care" subtitle="Smaller than ~4 grid cells; low means smaller than one.">
              <DataTable
                maxHeight={320}
                columns={[
                  { key: "name", label: "District" },
                  { key: "state", label: "State" },
                  { key: "area_in_cells", label: "Cells", num: true },
                  { key: "land_share", label: "Land share", num: true },
                  { key: "confidence", label: "", render: (r) => <ConfidenceBadge level={r.confidence} short /> },
                ]}
                rows={d.regions}
              />
            </Panel>
          </div>
        );
      }}
    </Async>
  );
}
