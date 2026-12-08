// Collapsible left panel. Expanded: ds SideNav with groups. Collapsed: an icon rail with tooltips.
import { SideNav, Tooltip } from "../../ds/index.js";
import { Icon } from "../icons.jsx";
import "./sidebar.css";

export function Sidebar({ groups, current, collapsed, onToggle, footer }) {
  return (
    <aside className="sidebar" data-collapsed={collapsed ? "" : undefined} aria-label="Navigation">
      <div className="sidebar-head">
        {!collapsed && (
          <div className="sidebar-brand">
            <b>wxp</b>
            <span>Weather & power · India</span>
          </div>
        )}
        <button type="button" className="sidebar-toggle" aria-label={collapsed ? "Expand sidebar ([)" : "Collapse sidebar ([)"}
                aria-expanded={!collapsed} onClick={onToggle}>
          <Icon name="sidebar" />
        </button>
      </div>

      {collapsed ? <Rail groups={groups} current={current} /> : <SideNav groups={groups} current={current} label="Sections" />}

      {!collapsed && footer && <p className="sidebar-foot">{footer}</p>}
    </aside>
  );
}

function Rail({ groups, current }) {
  return (
    <nav className="sidebar-rail" aria-label="Sections">
      {groups.map((g, gi) => (
        <div key={g.title} className="sidebar-rail-group">
          {gi > 0 && <hr />}
          {g.items.map((item) => (
            <Tooltip key={item.href} text={item.label}>
              <a href={item.href} aria-label={item.label} aria-current={item.href === current ? "page" : undefined}>
                <Icon name={item.icon} />
              </a>
            </Tooltip>
          ))}
        </div>
      ))}
    </nav>
  );
}
