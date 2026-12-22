import { useState } from 'react';
import { Asset, DeviceDocument } from '../../types';
import { fmt } from '../../utils/format';

function Records({ rows }: { rows: Record<string, string>[] }) {
  const keys = [...new Set(rows.flatMap(row => Object.keys(row)))];
  return <div style={{ overflowX: 'auto' }}><table>
    <thead><tr>{keys.map(key => <th key={key}>{key.replaceAll('_', ' ')}</th>)}</tr></thead>
    <tbody>{rows.map((row, i) => <tr key={i}>{keys.map(key =>
      <td key={key}>{Object.hasOwn(row, key) ? row[key] : '—'}</td>)}</tr>)}</tbody>
  </table></div>;
}

export function DeviceCard({ asset, device }: { asset: Asset; device?: DeviceDocument }) {
  const [tab, setTab] = useState('overview');
  const tabs = { overview: 'Overview', ...device?.capabilities, ...(device ? { history: 'History' } : {}) };
  const facts = { hostname: asset.hostname, address: asset.ip_address, segment: asset.segment,
    ...asset.device_profile, projects: asset.projects.join(', ') || 'Unassigned',
    last_update: fmt(asset.inventory_updated_at) };
  return <section className="panel host-tabs">
    <div className="tabs">{Object.entries(tabs).map(([key, title]) =>
      <button key={key} aria-pressed={tab === key} className={tab === key ? 'tab-active' : ''}
        onClick={() => setTab(key)}>{title}</button>)}</div>
    {tab === 'overview' ? <div className="detail-grid">{Object.entries(facts).map(([key, value]) =>
      <div key={key}><span className="eyebrow">{key.replaceAll('_', ' ')}</span><p>{value}</p></div>)}</div>
      : tab === 'history' ? <Records rows={(device?.history ?? []).map(({ at, ...row }) => ({ recorded: fmt(at), ...row }))} />
      : <Records rows={device?.sections[tab] ?? []} />}
  </section>;
}
