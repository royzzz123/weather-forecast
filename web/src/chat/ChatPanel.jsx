// The assistant's conversation, shown as a sheet that drops down from the top-centre ask bar.
// The LLM can only read (SQL SELECT, point lookup, DQ summary); each answer shows its data
// limits and the lookups it made.
import { useEffect, useRef } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { Accordion, AiOrb, Notice, PromptBox } from "../ds/index.js";
import { Icon } from "../components/icons.jsx";
import "./chat.css";

export const SUGGESTIONS = [
  "Which Maharashtra district was hottest on 27 Nov, and how far should I trust it?",
  "How did the 2-day-ahead temperature forecast do for Kerala?",
  "Compare rain in North Goa and South Goa over the week.",
  "What was the weather at Bhadla solar park (27.54 N, 71.92 E) on 28 Nov?",
];

export function ChatSheet({ chat, onClose }) {
  const end = useRef(null);
  useEffect(() => end.current?.scrollIntoView({ behavior: "smooth", block: "end" }), [chat.messages, chat.busy]);
  useEffect(() => {
    const onKey = (e) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <>
      <div className="chat-scrim" onClick={onClose} aria-hidden="true" />
      <section className="chat-sheet" role="dialog" aria-label="Ask the data">
        <header className="chat-head">
          <span className="chat-orb">
            <AiOrb state={chat.busy ? "thinking" : "idle"} label="Data assistant" />
          </span>
          <div>
            <h2>Ask the data</h2>
            <p>Answers come only from the curated tables, each with its data limits.</p>
          </div>
          {chat.messages.length > 0 && (
            <button className="chat-text-btn" type="button" onClick={chat.clear}>
              New chat
            </button>
          )}
          <button className="chat-icon-btn" type="button" aria-label="Close" onClick={onClose}>
            <Icon name="close" />
          </button>
        </header>

        <div className="chat-log" aria-live="polite">
          {chat.messages.length === 0 && (
            <div className="chat-empty">
              <p>Try one of these:</p>
              {SUGGESTIONS.map((s) => (
                <button key={s} type="button" className="chat-suggest" disabled={chat.busy} onClick={() => chat.send(s)}>
                  {s}
                </button>
              ))}
            </div>
          )}
          {chat.messages.map((m, i) => (
            <Message key={i} m={m} />
          ))}
          {chat.busy && <p className="chat-thinking">Looking it up…</p>}
          <div ref={end} />
        </div>

        <div className="chat-input">
          <PromptBox models={[chat.model]} research={false} placeholder="Ask a follow-up"
                     onSend={(text) => chat.send(text)} onStop={chat.stop} />
        </div>
      </section>
    </>
  );
}

function Message({ m }) {
  if (m.role === "user") return <div className="msg msg-user">{m.text}</div>;
  if (m.role === "error")
    return (
      <Notice kind="bad" title="The assistant failed.">
        {m.text}
      </Notice>
    );
  return (
    <div className="msg msg-bot">
      <div className="md">
        {/* react-markdown renders no raw HTML: model output cannot inject markup */}
        <Markdown remarkPlugins={[remarkGfm]}>{m.answer}</Markdown>
      </div>
      {m.data_limits && (
        <Notice kind="warn" title="Data limits.">
          {m.data_limits}
        </Notice>
      )}
      {m.steps?.length > 0 && (
        <Accordion
          initial={[]}
          items={[
            {
              title: `${m.steps.length} lookup${m.steps.length > 1 ? "s" : ""} · ${m.provider}/${m.model}`,
              content: (
                <ol className="chat-steps">
                  {m.steps.map((s, i) => (
                    <li key={i}>
                      <b>{s.tool}</b>
                      <code>{pretty(s.args)}</code>
                    </li>
                  ))}
                </ol>
              ),
            },
          ]}
        />
      )}
    </div>
  );
}

function pretty(args) {
  try {
    const a = JSON.parse(args || "{}");
    return a.query ? a.query.trim() : JSON.stringify(a);
  } catch {
    return args;
  }
}
