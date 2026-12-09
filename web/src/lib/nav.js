// Navigation config: the single source for routes, labels, icons and groups.
export const NAV = [
  { title: "Power", items: [{ href: "#/prices", label: "Day-ahead prices", icon: "prices", tag: "MCP" }] },
  {
    title: "Weather",
    items: [
      { href: "#/overview", label: "Geographical overview", icon: "overview" },
      { href: "#/region", label: "Region explorer", icon: "region" },
      { href: "#/skill", label: "Forecast skill", icon: "skill" },
    ],
  },
  { title: "Data", items: [{ href: "#/sources", label: "Data sources", icon: "quality" }] },
];

export const ROUTES = Object.fromEntries(NAV.flatMap((g) => g.items).map((i) => [i.href, i]));
// old links keep working
export const ALIASES = { "#/quality": "#/sources" };
export const DEFAULT_ROUTE = "#/prices";
