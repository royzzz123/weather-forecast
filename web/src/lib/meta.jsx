// App-wide metadata (variables, regions, runs, days) loaded once from /api/meta.
import { createContext, useContext } from "react";

export const MetaContext = createContext(null);
export const useMeta = () => useContext(MetaContext);

/** Variable picker groups for ds Select (labels in, keys out). */
export function varGroups(meta) {
  return [{ label: "Variable", options: Object.values(meta.vars).map((v) => v.label) }];
}
export function varKey(meta, label) {
  return Object.entries(meta.vars).find(([, v]) => v.label === label)?.[0];
}
export const dayLabel = (iso) => {
  const [, m, d] = iso.split("-").map(Number);
  return `${d} ${["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"].at(m - 1)}`;
};
