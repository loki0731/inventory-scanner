import { useEffect, useState } from 'react';
import { api } from '../../api/client';
import { Asset } from '../../types';
import { Field } from '../common/Field';
import { Modal } from '../common/Modal';

export function ProjectHostPicker({ onChoose, onClose }: {
  onChoose: (asset: Asset) => void; onClose: () => void;
}) {
  const [query, setQuery] = useState('');
  const [rows, setRows] = useState<Asset[]>([]);
  const [error, setError] = useState('');
  useEffect(() => {
    let current = true;
    const params = new URLSearchParams({ q: query.trim(), limit: '25' });
    const timer = setTimeout(() => {
      api<{ items: Asset[] }>(`/assets?${params}`).then(({ items }) => { if (current) { setRows(items); setError(''); } })
        .catch((e) => { if (current) setError(e.message); });
    }, query ? 180 : 0);
    return () => { current = false; clearTimeout(timer); };
  }, [query]);
  return <Modal title="Assign existing host" onClose={onClose}>
    <Field label="Find a host">
      <input type="search" value={query} placeholder="Hostname or IP address" onChange={(e) => setQuery(e.target.value)} />
    </Field>
    {error && <div className="alert error" role="alert">{error}</div>}
    <div className="project-list">
      {rows.map((row) => <button key={row.id} type="button" onClick={() => onChoose(row)}>
        <span>{row.hostname}</span><small>{row.ip_address}</small>
      </button>)}
      {!rows.length && !error && <small className="muted">No matching hosts</small>}
    </div>
  </Modal>;
}
