import { NavLink } from 'react-router-dom';

import { useContext } from 'react';
import { AccessContext, allows, sections } from '../../auth/access';

export function Sidebar({ onLogout }: { onLogout: () => void }) {
  const identity = useContext(AccessContext);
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
        {sections.filter((item) => allows(identity, item.permission)).map(({ path: to, title: label, icon }) => (
          <NavLink key={to} to={to} title={label} aria-label={label} className={({ isActive }) => (isActive ? 'nav-active' : '')}>
            <span className="nav-icon" aria-hidden="true">{icon}</span>
            <span className="nav-label">{label}</span>
          </NavLink>
        ))}
      </nav>
      <div className="sidebar-bottom">
        <div className="secure">
          <span>●</span> {identity?.username}
        </div>
        <button className="logout" title="Sign out" aria-label="Sign out" onClick={onLogout}><span aria-hidden="true">↪</span> <span className="nav-label">Sign out</span></button>
      </div>
    </aside>
  );
}