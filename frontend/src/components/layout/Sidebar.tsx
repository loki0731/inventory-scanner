import { NavLink } from 'react-router-dom';

import { useContext, useState } from 'react';
import { ChangePassword } from '../credentials/ChangePassword';
import { AccessContext, sectionDestination, sections } from '../../auth/access';

export function Sidebar({ onLogout }: { onLogout: () => void }) {
  const identity = useContext(AccessContext);
  const [changingPassword, setChangingPassword] = useState(false);
  const [passwordChanged, setPasswordChanged] = useState(false);
  return (
    <>
    <aside className="sidebar">
      <div className="brand">
        <img className="brand-mark" src="/icons/kage-logo.png" alt="Kage Inventory" width={44} height={44} />
        <div>
          <strong>Kage Inventory</strong>
          <span>Asset inventory</span>
        </div>
      </div>
      <nav aria-label="Main navigation">
        {sections.flatMap((section) => {
          const to = sectionDestination(identity, section);
          if (!to) return [];
          const { title: label, icon } = section;
          return [
            <NavLink key={to} to={to} title={label} aria-label={label} className={({ isActive }) => (isActive ? 'nav-active' : '')}>
              <img className="nav-icon" src={`/icons/${icon}`} alt="" width={28} height={28} />
              <span className="nav-label">{label}</span>
            </NavLink>,
          ];
        })}
      </nav>
      <div className="sidebar-bottom">
        <div className="secure">
          <span>●</span> {identity?.username}
        </div>
        {identity?.user_id != null && <button className="logout" title="Change password" aria-label="Change password"
          onClick={() => { setPasswordChanged(false); setChangingPassword(true); }}>
          <span aria-hidden="true">⚿</span> <span className="nav-label">Change password</span>
        </button>}
        {passwordChanged && <small role="status">Password changed.</small>}
        <button className="logout" title="Sign out" aria-label="Sign out" onClick={onLogout}><span aria-hidden="true">↪</span> <span className="nav-label">Sign out</span></button>
      </div>
    </aside>
    {changingPassword && <ChangePassword onClose={() => setChangingPassword(false)}
      onSaved={() => { setChangingPassword(false); setPasswordChanged(true); }} />}
    </>
  );
}