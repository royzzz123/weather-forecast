// Top-centre entry point to the assistant: a search-style field (ds AffixInput).
// Enter asks the question and opens the sheet; focusing it with a conversation reopens the sheet.
import { forwardRef, useState } from "react";
import { AffixInput, KeyChip } from "../ds/index.js";
import { Icon } from "../components/icons.jsx";

export const AskBar = forwardRef(function AskBar({ onAsk, onOpen, hasConversation }, ref) {
  const [text, setText] = useState("");
  const mac = typeof navigator !== "undefined" && /Mac/.test(navigator.platform);
  return (
    <div className="askbar">
      <AffixInput
        ref={ref}
        label="Ask the data"
        prefix={<Icon name="search" />}
        suffix={<KeyChip>{mac ? "⌘K" : "Ctrl K"}</KeyChip>}
        placeholder="Ask the data… e.g. which district was hottest on 27 Nov?"
        value={text}
        autoComplete="off"
        onChange={(e) => setText(e.target.value)}
        onFocus={() => hasConversation && onOpen()}
        onKeyDown={(e) => {
          if (e.key === "Enter" && text.trim()) {
            onAsk(text);
            setText("");
          }
        }}
      />
    </div>
  );
});
