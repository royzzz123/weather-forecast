// Conversation state, kept outside the UI so the sheet can close and reopen without losing it.
import { useCallback, useRef, useState } from "react";
import { api } from "../api/client.js";

export function useChat() {
  const [messages, setMessages] = useState([]);
  const [busy, setBusy] = useState(false);
  const [model, setModel] = useState("glm-5.4");
  const cancelled = useRef(false);

  const send = useCallback(async (text) => {
    const q = text.trim();
    if (!q) return;
    cancelled.current = false;
    setMessages((m) => [...m, { role: "user", text: q }]);
    setBusy(true);
    try {
      const res = await api.ask(q);
      if (cancelled.current) return;
      setModel(res.model);
      setMessages((m) => [...m, { role: "assistant", ...res }]);
    } catch (e) {
      if (!cancelled.current) setMessages((m) => [...m, { role: "error", text: String(e.message || e) }]);
    } finally {
      setBusy(false);
    }
  }, []);

  const stop = useCallback(() => {
    cancelled.current = true;
    setBusy(false);
  }, []);

  const clear = useCallback(() => setMessages([]), []);
  return { messages, busy, model, send, stop, clear };
}
