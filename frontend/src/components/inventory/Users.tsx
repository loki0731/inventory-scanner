import { useState } from 'react';
import { InventoryPayload } from '../../types';
import { fmt, statusClass } from '../../utils/format';
import { Empty } from '../common/Empty';
import { Pagination } from '../common/Pagination';
import { InventoryTable } from './InventoryTable';

const LIMIT = 25;
const outcomes = {
  SUCCESS: ['Collected', 'SUCCESS'],
  EMPTY: ['Collected', 'SUCCESS'],
  PARTIAL: ['Partial collection', 'PARTIAL_SUCCESS'],
  FAILED: ['Collection failed', 'FAILED'],
  UNAVAILABLE: ['Collection unavailable', 'FAILED'],
  UNSUPPORTED: ['Not supported on this host', ''],
} as const;

export function Users({ users, windows, onExport }: {
  users?: InventoryPayload['users']; windows: boolean; onExport?: () => void;
}) {
  const [query, setQuery] = useState('');
  const [offset, setOffset] = useState(0);
  if (!users) return <Empty text="Run a full inventory scan to collect users" />;

  const filter = query.trim().toLowerCase();
  const matches = users.items.filter((user) => user.name.toLowerCase().includes(filter) || user.account_type.includes(filter));
  const [label, status] = outcomes[users.status];
  return <>
    <div className="list-toolbar">
      <div className="actions">
        <span className={statusClass(status)}>{label}</span>
        {users.collected_at && <span className="muted">Collected {fmt(users.collected_at)}</span>}
        {users.retained && <span className="muted">Includes previously collected users</span>}
      </div>
      <div className="users-toolbar-controls">
        {users.items.length > 0 && <input type="search" aria-label="Search users" placeholder="Search users"
          value={query} onChange={(event) => { setQuery(event.target.value); setOffset(0); }} />}
        {onExport && <button type="button" className="users-export-button" onClick={onExport}>
          <span aria-hidden="true">↓</span> Export users
        </button>}
      </div>
    </div>
    <InventoryTable headers={windows ? ['Username', 'Account type', 'SID', 'Status'] : ['Username', 'Account type', 'UID', 'GID', 'Login shell']}
      page={{ offset, limit: LIMIT, reset: () => setOffset(0) }}
      rows={matches.map((user) => windows ? [
        user.name, user.account_type === 'domain' ? 'Domain' : 'Local', user.sid ? <code>{user.sid}</code> : null,
        user.enabled == null ? null : <span className={statusClass(user.enabled ? 'SUCCESS' : 'NEVER_SCANNED')}>
          {user.enabled ? 'Enabled' : 'Disabled'}
        </span>,
      ] : [
        user.name, user.account_type === 'domain' ? 'Domain' : 'Local', user.uid, user.gid, user.shell ? <code>{user.shell}</code> : null,
      ])}
      empty={filter ? 'No matching users' : users.status === 'EMPTY' ? 'No users found' : 'No users recorded'} />
    {matches.length > LIMIT && <Pagination offset={offset} limit={LIMIT} total={matches.length} onPage={setOffset} />}
  </>;
}
