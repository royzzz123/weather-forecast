// Navigation config: the single source for routes, labels, icons and groups.
export const NAV = [
  {
    title: "Weather",
    items: [
      { href: "#/overview", label: "Overview", icon: "overview" },
      { href: "#/region", label: "Region explorer", icon: "region" },
      { href: "#/skill", label: "Forecast skill", icon: "skill" },
    ],
  },
  { title: "Power", items: [{ href: "#/prices", label: "Day-ahead prices", icon: "prices", tag: "MCP" }] },
  { title: "Trust", items: [{ href: "#/quality", label: "Data quality", icon: "quality" }] },
];

export const ROUTES = Object.fromEntries(NAV.flatMap((g) => g.items).map((i) => [i.href, i]));
export const DEFAULT_ROUTE = "#/overview";
