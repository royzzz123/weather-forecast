// Conversation state, kept outside the UI so the sheet can close and reopen without losing it.
// While the agent works, `progress` holds its live steps streamed from the server.
import { useCallback, useRef, useState } from "react";
import { api } from "../api/client.js";

export function useChat() {
  const [messages, setMessages] = useState([]);
  const [busy, setBusy] = useState(false);
  const [progress, setProgress] = useState([]);
  const [model, setModel] = useState("glm-5.4");
  const abort = useRef(null);

  const send = useCallback(async (text) => {
    const q = text.trim();
    if (!q) return;
    const ctl = new AbortController();
    abort.current = ctl;
    setMessages((m) => [...m, { role: "user", text: q }]);
    setProgress([]);
    setBusy(true);
    try {
      const res = await api.askStream(q, (ev) => setProgress((p) => applyEvent(p, ev)), ctl.signal);
      setModel(res.model);
      setMessages((m) => [...m, { role: "assistant", ...res }]);
    } catch (e) {
      if (!ctl.signal.aborted) setMessages((m) => [...m, { role: "error", text: String(e.message || e) }]);
    } finally {
      if (abort.current === ctl) {
        abort.current = null;
        setBusy(false);
        setProgress([]);
      }
    }
  }, []);

  const stop = useCallback(() => {
    abort.current?.abort();
    abort.current = null;
    setBusy(false);
    setProgress([]);
  }, []);

  const clear = useCallback(() => setMessages([]), []);
  return { messages, busy, progress, model, send, stop, clear };
}

// thinking -> a "reasoning" row; tool_start -> a running tool row; tool_done -> marks it finished
function applyEvent(rows, ev) {
  const settled = rows.map((r) => (r.kind === "think" ? { ...r, done: true } : r));
  if (ev.type === "thinking") return [...settled, { kind: "think", round: ev.round, done: false }];
  if (ev.type === "tool_start") return [...settled, { kind: "tool", tool: ev.tool, args: ev.args, done: false }];
  if (ev.type === "tool_done") {
    const i = settled.findLastIndex((r) => r.kind === "tool" && r.tool === ev.tool && !r.done);
    if (i < 0) return settled;
    const next = settled.slice();
    next[i] = { ...next[i], done: true, ok: ev.ok, summary: ev.summary, ms: ev.ms };
    return next;
  }
  return settled;
}
