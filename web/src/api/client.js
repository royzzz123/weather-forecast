// Thin client for the wxp API. Every call returns parsed JSON or throws.
import { useEffect, useState } from "react";

async function get(path) {
  const res = await fetch(path);
  if (!res.ok) throw new Error(`${res.status} ${await res.text()}`);
  return res.json();
}

export const api = {
  meta: () => get("/api/meta"),
  geo: () => get("/api/geo"),
  map: (variable, day) => get(`/api/map?var=${variable}${day ? `&day=${day}` : ""}`), // no day: last 7 complete days
  kpis: () => get("/api/kpis"),
  series: (regionId, variable, asOf, model = "ecmwf_ifs025", weighting = "area") =>
    get(`/api/series?region_id=${encodeURIComponent(regionId)}&var=${variable}&model=${model}&weighting=${weighting}${asOf ? `&as_of=${encodeURIComponent(asOf)}` : ""}`),
  verification: (variable) => get(`/api/verification?var=${variable}`),
  mcpMetrics: () => get("/api/mcp/metrics"),
  mcpStage1: () => get("/api/mcp/stage1"),
  mcpV2: () => get("/api/mcp/v2"),
  mcpDay: (date) => get(`/api/mcp/day${date ? `?date=${date}` : ""}`),
  mcpPredictions: (days = 7) => get(`/api/mcp/predictions?days=${days}`),
  pricesDaily: () => get("/api/prices/daily"),
  quality: () => get("/api/quality"),
  stations: () => get("/api/stations"),
  ask: async (question) => {
    const res = await fetch("/api/ask", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
    });
    const body = await res.json();
    if (!res.ok) throw new Error(body.detail || res.statusText);
    return body;
  },
  /** Streams the agent's progress: calls onEvent for each event, resolves with the answer. */
  askStream: async (question, onEvent, signal) => {
    const res = await fetch("/api/ask/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question }),
      signal,
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      throw new Error(body.detail || res.statusText);
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let nl;
      while ((nl = buf.indexOf("\n")) >= 0) {
        const line = buf.slice(0, nl).trim();
        buf = buf.slice(nl + 1);
        if (!line) continue; // keep-alive
        const ev = JSON.parse(line);
        if (ev.type === "answer") return ev;
        if (ev.type === "error") throw new Error(ev.detail);
        onEvent(ev);
      }
    }
    throw new Error("The answer stream ended early.");
  },
};

/** useApi(() => api.map(v, d), [v, d]) -> { data, error, loading } */
export function useApi(load, deps) {
  const [state, setState] = useState({ data: null, error: null, loading: true });
  useEffect(() => {
    let live = true;
    setState((s) => ({ ...s, loading: true, error: null }));
    load()
      .then((data) => live && setState({ data, error: null, loading: false }))
      .catch((error) => live && setState({ data: null, error, loading: false }));
    return () => {
      live = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  return state;
}
