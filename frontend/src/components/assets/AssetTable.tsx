import { useState } from 'react';
import { SortDirection, SortHeading } from '../common/SortHeading';
import { Asset } from '../../types';
import { fmt, formatSchedule, statusClass } from '../../utils/format';
import { Badge } from '../common/Badge';
import { Empty } from '../common/Empty';

type Props = {
  rows: Asset[];
  onScan: (id: number) => Promise<void>;
  onEdit: (a: Asset) => void;
  onToggle: (a: Asset) => Promise<void>;
  onDelete: (a: Asset) => Promise<void>;
  onInventory: (a: Asset) => void;
};

export function AssetTable({ rows, onScan, onEdit, onToggle, onDelete, onInventory }: Props) {
  const [sort, setSort] = useState<{ field: 'hostname' | 'last_scan_at'; direction: SortDirection }>();
  const sorted = sort ? [...rows].sort((a, b) =>
    (a[sort.field] || '').localeCompare(b[sort.field] || '') * (sort.direction === 'ascending' ? 1 : -1),
  ) : rows;
  function sortBy(field: 'hostname' | 'last_scan_at') {
    setSort({ field, direction: sort?.field === field && sort.direction === 'ascending' ? 'descending' : 'ascending' });
  }
  return (
    <div className="table-wrap">
      <table>
        <thead>
          <tr>
            <SortHeading label="Asset" direction={sort?.field === 'hostname' ? sort.direction : undefined} onClick={() => sortBy('hostname')} /><th>Projects / tags</th><th>Platform</th><th>Credential</th><th>Status</th>
            <SortHeading label="Last scan" direction={sort?.field === 'last_scan_at' ? sort.direction : undefined} onClick={() => sortBy('last_scan_at')} /><th>Schedule</th><th></th>
          </tr>
        </thead>
        <tbody>
          {sorted.map((a) => (
            <tr key={a.id}>
              <td>
                <div className="primary-cell">
                  <strong>{a.hostname}</strong>
                  <span>{a.ip_address}{a.fqdn ? ` · ${a.fqdn}` : ''}</span>
                </div>
              </td>
              <td>
                <div className="primary-cell">
                  <strong>{a.projects.join(', ') || '—'}</strong>
                  {a.tags.length > 0 && <span>{a.tags.join(', ')}</span>}
                </div>
              </td>
              <td><Badge text={a.platform.toUpperCase()} /></td>
              <td>{a.credential_id ? `#${a.credential_id}` : <span className="muted">Unassigned</span>}</td>
              <td><span className={statusClass(a.last_scan_status ?? undefined)}>{a.last_scan_status || 'NEVER SCANNED'}</span></td>
              <td>{fmt(a.last_scan_at)}</td>
              <td>{a.enabled ? formatSchedule(a.schedule) : "Disabled"}</td>
              <td>
                <div className="row-actions">
                  <button title="Scan" onClick={() => onScan(a.id)}>Scan</button>
                  <button title="Inventory" onClick={() => onInventory(a)}>View</button>
                  <button title="Edit" onClick={() => onEdit(a)}>Edit</button>
                  <button onClick={() => onToggle(a)}>{a.enabled ? 'Disable' : 'Enable'}</button>
                  <button className="danger-text" onClick={() => onDelete(a)}>Delete</button>
                </div>
              </td>
            </tr>
          ))}
          {!rows.length && <tr><td colSpan={8}><Empty text="No matching assets" /></td></tr>}
        </tbody>
      </table>
    </div>
  );
}