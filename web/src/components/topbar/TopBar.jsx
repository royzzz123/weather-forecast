// Top bar: breadcrumb on the left, the assistant's ask bar in the centre, status + theme on the right.
import { SegmentedControl } from "../../ds/index.js";
import "./topbar.css";

export function TopBar({ trail, center, right }) {
  return (
    <header className="topbar">
      <div className="topbar-left">
        <nav className="topbar-trail" aria-label="Breadcrumb">
          {trail.map((t, i) => (
            <span key={t} aria-current={i === trail.length - 1 ? "page" : undefined}>{t}</span>
          ))}
        </nav>
      </div>
      <div className="topbar-center">{center}</div>
      <div className="topbar-right">{right}</div>
    </header>
  );
}

export function ThemeSwitch({ value, onChange }) {
  return <SegmentedControl label="Theme" options={["Auto", "Light", "Dark"]} value={value} onChange={onChange} />;
}
