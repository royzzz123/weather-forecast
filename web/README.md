# web/ — dashboard and chat panel

React + Vite. Every visual piece comes from the designs.here free set (`src/ds/`), themed only
through `--dh-*` variables; charts follow the validated reference palette (`--viz-*`) in
`src/tokens.css`.

```
src/
  tokens.css        design tokens: --dh-* (designs.here theme) + --viz-* / --seq-* (charts), light + dark
  ds/               designs.here components, verbatim (see ds/README.md); import via ds/index.js only
  charts/           LineChart (<=3 series, crosshair), BarChart, Choropleth, parts (legend, tooltip, table view)
  components/       Panel (chart/table switch), KpiTile, trust badges, Async loading/error wrapper, icons
    sidebar/        collapsible left panel: ds SideNav when open, icon rail + tooltips when collapsed
    topbar/         breadcrumb | ask bar (centre) | ERA5 status + theme
  views/            Overview, RegionView, SkillView, PricesView, QualityView — one file per page
  chat/             AskBar (top-centre entry, ds AffixInput), ChatSheet (drops down under it),
                    useChat (conversation state survives closing the sheet)
  api/client.js     typed-ish fetch wrapper + useApi hook
  lib/              meta context, nav config (routes/labels/icons in one place), usePersisted
```

Run:

```bash
wxp serve                       # API on :8000 (serves web/dist if built)
cd web && npm install && npm run dev   # dev server on :5173, proxies /api to :8000
npm run build                   # production build -> web/dist, served by `wxp serve`
```

Keys: `⌘K` / `Ctrl K` or `/` focus the ask bar, `Esc` closes the chat, `[` collapses the sidebar.
Sidebar state and theme persist across reloads.

Rules kept across the code:
- no raw colours in components or views: tokens only;
- one y-axis per chart, legend for >= 2 series, hover tooltip on every chart, table view on every panel that has a chart;
- trust is shown next to the number (preliminary/final ERA5, region confidence, data limits in chat).
