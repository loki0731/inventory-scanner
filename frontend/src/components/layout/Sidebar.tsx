import { NavLink } from 'react-router-dom';

const ITEMS: [string, string, string][] = [
  ['/dashboard', 'Dashboard', '⌂'],
  ['/assets', 'Assets', '▣'],
  ['/projects', 'Projects', '◇'],
  ['/credentials', 'Credentials', '◆'],
  ['/scans', 'Scan Tasks', '◷'],
  ['/inventory', 'Inventory', '☷'],
  ['/export', 'Inventory Export', '↓'],
  ['/audit', 'Audit Log', '≡'],
];

export function Sidebar({ onLogout }: { onLogout: () => void }) {
  return (
    <aside className="sidebar">
      <div className="brand">
        <div className="brand-mark small">IS</div>
        <div>
          <strong>Inventory Scanner</strong>
          <span>Asset inventory</span>
        </div>
      </div>
      <nav aria-label="Main navigation">
        {ITEMS.map(([to, label, icon]) => (
          <NavLink key={to} to={to} title={label} aria-label={label} className={({ isActive }) => (isActive ? 'nav-active' : '')}>
            <span className="nav-icon" aria-hidden="true">{icon}</span>
            <span className="nav-label">{label}</span>
          </NavLink>
        ))}
      </nav>
      <div className="sidebar-bottom">
        <div className="secure">
          <span>●</span> API secured
        </div>
        <button className="logout" title="Sign out" aria-label="Sign out" onClick={onLogout}><span aria-hidden="true">↪</span> <span className="nav-label">Sign out</span></button>
      </div>
    </aside>
  );
}