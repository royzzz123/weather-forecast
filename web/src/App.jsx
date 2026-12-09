// Shell: collapsible sidebar | top bar (ask bar in the centre) + page. The chat drops down under the ask bar.
import { useCallback, useEffect, useRef, useState } from "react";
import { api, useApi } from "./api/client.js";
import { AskBar } from "./chat/AskBar.jsx";
import { ChatSheet } from "./chat/ChatPanel.jsx";
import { useChat } from "./chat/useChat.js";
import { Sidebar } from "./components/sidebar/Sidebar.jsx";
import { ThemeSwitch, TopBar } from "./components/topbar/TopBar.jsx";
import { Async, EraStatus } from "./components/ui.jsx";
import { MetaContext, dayLabel } from "./lib/meta.jsx";
import { ALIASES, DEFAULT_ROUTE, NAV, ROUTES } from "./lib/nav.js";
import { usePersisted } from "./lib/usePersisted.js";
import { Overview } from "./views/Overview.jsx";
import { PricesView } from "./views/PricesView.jsx";
import { SourcesView } from "./views/SourcesView.jsx";
import { RegionView } from "./views/RegionView.jsx";
import { SkillView } from "./views/SkillView.jsx";
import "./app.css";

function useRoute() {
  const read = () => {
    const h = location.hash.split("?")[0];
    const r = ALIASES[h] || h;
    return ROUTES[r] ? r : DEFAULT_ROUTE;
  };
  const [route, setRoute] = useState(read);
  useEffect(() => {
    const on = () => setRoute(read());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  return route;
}

function useTheme() {
  const [theme, setTheme] = usePersisted("wxp-theme", "Auto");
  useEffect(() => {
    const root = document.documentElement;
    if (theme === "Auto") root.removeAttribute("data-theme");
    else root.setAttribute("data-theme", theme.toLowerCase());
  }, [theme]);
  return [theme, setTheme];
}

export default function App() {
  const route = useRoute();
  const [theme, setTheme] = useTheme();
  const [collapsed, setCollapsed] = usePersisted("wxp-sidebar-collapsed", false);
  const [chatOpen, setChatOpen] = useState(false);
  const [regionId, setRegionId] = useState("S:IN-MH");
  const chat = useChat();
  const askRef = useRef(null);
  const meta = useApi(() => api.meta(), []);

  const toggleSidebar = useCallback(() => setCollapsed((c) => !c), [setCollapsed]);
  const closeChat = useCallback(() => setChatOpen(false), []);

  // ⌘K / Ctrl+K or "/" focuses the ask bar; "[" toggles the sidebar.
  useEffect(() => {
    const onKey = (e) => {
      const typing = /input|textarea/i.test(document.activeElement?.tagName);
      if ((e.key === "k" && (e.metaKey || e.ctrlKey)) || (e.key === "/" && !typing)) {
        e.preventDefault();
        askRef.current?.focus();
        if (chat.messages.length) setChatOpen(true);
      } else if (e.key === "[" && !typing) {
        toggleSidebar();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [chat.messages.length, toggleSidebar]);

  const ask = (q) => {
    setChatOpen(true);
    chat.send(q);
  };
  const openRegion = (id) => {
    setRegionId(id);
    location.hash = "#/region";
  };
  const page = ROUTES[route];

  return (
    <div className="shell" data-collapsed={collapsed ? "" : undefined}>
      <Sidebar groups={NAV} current={route} collapsed={collapsed} onToggle={toggleSidebar}
               footer="ERA5 + ECMWF IFS via Open-Meteo · IEX · Grid-India · geoBoundaries" />

      <div className="main-col">
        <TopBar
          trail={[NAV.find((g) => g.items.includes(page)).title, page.label]}
          center={<AskBar ref={askRef} onAsk={ask} onOpen={() => setChatOpen(true)} hasConversation={chat.messages.length > 0} />}
          right={
            <>
              {meta.data && <EraStatus status={meta.data.status.some((s) => s.status === "preliminary") ? "preliminary" : "final"} />}
              <ThemeSwitch value={theme} onChange={setTheme} />
            </>
          }
        />
        <main className="main">
          <Async state={meta} lines={[30, 90, 90, 90]}>
            {(m) => (
              <MetaContext.Provider value={m}>
                <div className="page-head">
                  <h1>{page.label}</h1>
                  <p className="muted">
                    {m.states.join(", ")} · data {dayLabel(m.days_ist[0])} to {dayLabel(m.days_ist.at(-1))} {m.days_ist.at(-1).slice(0, 4)} · {m.regions.length} regions, hourly
                  </p>
                </div>
                {route === "#/overview" && <Overview onOpenRegion={openRegion} />}
                {route === "#/region" && <RegionView regionId={regionId} onRegion={setRegionId} />}
                {route === "#/skill" && <SkillView />}
                {route === "#/prices" && <PricesView />}
                {route === "#/sources" && <SourcesView />}
              </MetaContext.Provider>
            )}
          </Async>
        </main>
      </div>

      {chatOpen && <ChatSheet chat={chat} onClose={closeChat} />}
    </div>
  );
}
