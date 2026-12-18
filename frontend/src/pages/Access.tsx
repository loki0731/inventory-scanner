import { FormEvent, useEffect, useState } from 'react';
import { api } from '../api/client';
import { Empty } from '../components/common/Empty';
import { Field } from '../components/common/Field';
import { Modal } from '../components/common/Modal';
import { sortParams, sortRows, useTableSort } from '../components/common/SortHeading';
import { Pagination } from '../components/common/Pagination';
import { PasswordPair } from '../components/common/PasswordPair';
import { useReload } from '../hooks/useReload';

type Role = { id: number; name: string; permissions: string[] };
type User = { id: number; username: string; enabled: boolean; role_id: number | null; approved_at: string | null };
const LIMIT = 25;

const labels: Record<string, string> = {
  'dashboard:read': 'View dashboard', 'assets:read': 'View assets', 'assets:manage': 'Manage assets',
  'projects:read': 'View projects', 'projects:manage': 'Manage projects',
  'credentials:read': 'View credential metadata', 'credentials:manage': 'Manage credentials',
  'scans:read': 'View scan tasks, results and logs', 'scans:manage': 'Manage tasks and run scans',
  'inventory:read': 'View inventory', 'exports:read': 'Download inventory exports',
  'audit:read': 'View audit log', 'access:manage': 'Manage users and roles',
};

export function Access() {
  const [tab, setTab] = useState<'users' | 'roles'>('users');
  const [roles, setRoles] = useState<Role[]>([]);
  const [permissions, setPermissions] = useState<string[]>([]);
  const [users, setUsers] = useState<User[]>([]);
  const [offset, setOffset] = useState(0);
  const userSort = useTableSort<'username' | 'role' | 'status'>(() => setOffset(0));
  const roleSort = useTableSort<'name' | 'permissions'>();
  const orderedRoles = sortRows(roles, roleSort.sort, (role, field) => field === 'name'
    ? role.name : role.permissions.map((permission) => labels[permission] ?? permission).join(', '));
  const [total, setTotal] = useState(0);
  const [roleEditor, setRoleEditor] = useState<Role | null | false>(false);
  const [userEditor, setUserEditor] = useState<User | null>();
  const [error, setError] = useState('');
  const [revision, bump] = useReload();

  useEffect(() => {
    let current = true;
    const params = new URLSearchParams({ limit: String(LIMIT), offset: String(offset), ...sortParams(userSort.sort) });
    Promise.all([
      api<{ items: Role[]; permissions: string[] }>('/access/roles'),
      api<{ items: User[]; total: number }>(`/access/users?${params}`),
    ]).then(([rolePage, userPage]) => {
      if (current) {
        setRoles(rolePage.items); setPermissions(rolePage.permissions);
        setUsers(userPage.items); setTotal(userPage.total);
      }
    }).catch((e) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [offset, revision, userSort.sort]);

  async function remove(role: Role) {
    if (!confirm(`Delete role "${role.name}"? Users with this role will lose its permissions.`)) return;
    try {
      setError('');
      await api(`/access/roles/${role.id}`, { method: 'DELETE' });
      bump();
    } catch (e) {
      setError((e as Error).message);
    }
  }

  return <>
    <div className="page-head"><h2>Access management</h2>
      {tab === 'roles' ? <button className="primary" onClick={() => setRoleEditor(null)}>New role</button>
        : <button className="primary" onClick={() => setUserEditor(null)}>New user</button>}
    </div>
    {error && <div className="alert error" role="alert">{error}</div>}
    <section className="panel list-panel">
      <div className="list-toolbar"><div className="workspace-switch" aria-label="Access view">
        <button aria-pressed={tab === 'users'} onClick={() => setTab('users')}>Users</button>
        <button aria-pressed={tab === 'roles'} onClick={() => setTab('roles')}>Roles</button>
      </div></div>
      <div className="table-wrap">
        {tab === 'users' ? <table className="compact-table">
          <thead><tr>{userSort.heading('username', 'Username')}{userSort.heading('role', 'Role')}{userSort.heading('status', 'Status')}<th aria-label="Actions" /></tr></thead>
          <tbody>{users.map((user) => <tr key={user.id}>
            <td>{user.username}</td><td>{roles.find((role) => role.id === user.role_id)?.name ?? 'Unassigned'}</td>
            <td>{!user.approved_at ? 'Pending approval' : user.enabled && user.role_id ? 'Active' : 'Inactive'}</td>
            <td><button onClick={() => setUserEditor(user)}>{user.approved_at ? 'Edit access' : 'Review access'}</button></td>
          </tr>)}
          {!users.length && <tr><td colSpan={4}><Empty text="No registered users" /></td></tr>}
          </tbody>
        </table> : <table className="compact-table">
          <thead><tr>{roleSort.heading('name', 'Role')}{roleSort.heading('permissions', 'Permissions')}<th aria-label="Actions" /></tr></thead>
          <tbody>{orderedRoles.map((role) => <tr key={role.id}>
            <td>{role.name}</td>
            <td>{role.permissions.map((permission) => labels[permission] ?? permission).join(', ') || '—'}</td>
            <td><div className="compact-actions">
              <button onClick={() => setRoleEditor(role)}>Edit</button>
              <button className="danger-text" onClick={() => remove(role)}>Delete</button>
            </div></td>
          </tr>)}
          {!roles.length && <tr><td colSpan={3}><Empty text="No roles" /></td></tr>}
          </tbody>
        </table>}
      </div>
      {tab === 'users' && <Pagination offset={offset} limit={LIMIT} total={total} onPage={setOffset} />}
    </section>
    {roleEditor !== false && <RoleEditor role={roleEditor} permissions={permissions} onClose={() => setRoleEditor(false)}
      onSaved={() => { setRoleEditor(false); bump(); }} />}
    {userEditor !== undefined && <UserEditor user={userEditor} roles={roles} onClose={() => setUserEditor(undefined)}
      onSaved={() => { setUserEditor(undefined); bump(); }} />}
  </>;
}

function RoleEditor({ role, permissions, onSaved, onClose }: {
  role: Role | null; permissions: string[]; onSaved: () => void; onClose: () => void;
}) {
  const [name, setName] = useState(role?.name ?? '');
  const [grants, setGrants] = useState(role?.permissions ?? []);
  return <AccessForm title={role ? 'Edit role' : 'New role'} onClose={onClose} onSaved={onSaved}
    save={() => api(role ? `/access/roles/${role.id}` : '/access/roles', {
      method: role ? 'PUT' : 'POST', body: JSON.stringify({ name, permissions: grants }),
    })}>
    <Field label="Role name" full><input required maxLength={80} value={name} onChange={(e) => setName(e.target.value)} /></Field>
    <fieldset className="full access-permissions"><legend>Permissions</legend>
      {permissions.map((permission) => <label className="check" key={permission}>
        <input type="checkbox" checked={grants.includes(permission)} onChange={(e) => setGrants((previous) =>
          e.target.checked ? [...previous, permission] : previous.filter((item) => item !== permission))} />
        {labels[permission] ?? permission}
      </label>)}
    </fieldset>
  </AccessForm>;
}

function UserEditor({ user, roles, onSaved, onClose }: {
  user: User | null; roles: Role[]; onSaved: () => void; onClose: () => void;
}) {
  const [username, setUsername] = useState('');
  const [password, setPassword] = useState('');
  const [confirmation, setConfirmation] = useState('');
  const [roleId, setRoleId] = useState<number | null>(user?.role_id ?? null);
  const [enabled, setEnabled] = useState(Boolean(user?.enabled && user.role_id));
  return <AccessForm title={user ? `Access for ${user.username}` : 'New user'} onClose={onClose} onSaved={onSaved}
    save={() => {
      if (!user && password !== confirmation) throw new Error('Passwords do not match.');
      return api(user ? `/access/users/${user.id}` : '/access/users', {
        method: user ? 'PUT' : 'POST',
        body: JSON.stringify(user ? { role_id: roleId, enabled } : {
          username, password, password_confirmation: confirmation, role_id: roleId,
        }),
      });
    }}>
    {!user && <>
      <Field label="Username" full><input required minLength={3} maxLength={64} autoComplete="off"
        value={username} onChange={(e) => setUsername(e.target.value)} /></Field>
      <PasswordPair password={password} confirmation={confirmation}
        onPassword={setPassword} onConfirmation={setConfirmation} full />
    </>}
    <Field label="Role" full><select value={roleId ?? ''} onChange={(e) => {
      setRoleId(e.target.value ? Number(e.target.value) : null);
      if (!e.target.value) setEnabled(false);
    }}>
      <option value="">Unassigned</option>
      {roles.map((role) => <option value={role.id} key={role.id}>{role.name}</option>)}
    </select></Field>
    {user ? <label className="check full"><input type="checkbox" disabled={roleId === null}
      checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
      {user.approved_at ? 'Account active' : 'Approve sign-in'}
    </label> : <p className="full muted">The account will need approval before its first sign-in.</p>}
  </AccessForm>;
}

function AccessForm({ title, children, save, onClose, onSaved }: {
  title: string; children: React.ReactNode; save: () => Promise<unknown>; onClose: () => void; onSaved: () => void;
}) {
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  async function submit(event: FormEvent) {
    event.preventDefault();
    setPending(true);
    setError('');
    try { await save(); onSaved(); }
    catch (e) { setError((e as Error).message); }
    finally { setPending(false); }
  }
  return <Modal title={title} onClose={onClose}>
    <form className="form-grid" onSubmit={submit}>
      {children}
      {error && <div className="alert error full" role="alert">{error}</div>}
      <div className="modal-actions full">
        <button type="button" onClick={onClose}>Cancel</button>
        <button className="primary" disabled={pending}>Save changes</button>
      </div>
    </form>
  </Modal>;
}
