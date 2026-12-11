import { useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { api } from '../api/client';
import { Asset } from '../types';
import { useReload } from '../hooks/useReload';
import { AssetTable } from '../components/assets/AssetTable';
import { AssetModal } from '../components/assets/AssetModal';
import { BulkScanModal } from '../components/assets/BulkScanModal';
import { AssetDetails } from '../components/assets/AssetDetails';
import { Loader } from '../components/common/Loader';

export function Assets() {
  const navigate = useNavigate();
  const { id } = useParams();
  const selectedAsset = id ? Number(id) : null;

  const [rows, setRows] = useState<Asset[]>([]);
  const [total, setTotal] = useState(0);
  const [search, setSearch] = useState('');
  const [offset, setOffset] = useState(0);
  const [grouped, setGrouped] = useState(false);
  const [bulkOpen, setBulkOpen] = useState(false);
  const limit = 100;
  const [modal, setModal] = useState<Asset | null | false>(false);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [reload, bump] = useReload();

  useEffect(() => {
    let current = true;
    setLoading(true);
    setErr('');
    const params = new URLSearchParams({ q: search.trim(), limit: String(limit), offset: String(offset) });
    api<{ items: Asset[]; total: number }>(`/assets?${params}`)
      .then((response) => {
        if (!current) return;
        if (!response.items.length && offset) {
          setOffset(Math.max(0, Math.floor((response.total - 1) / limit) * limit));
          return;
        }
        setRows(response.items);
        setTotal(response.total);
      })
      .catch((e) => { if (current) setErr(e.message); })
      .finally(() => { if (current) setLoading(false); });
    return () => { current = false; };
  }, [reload, search, offset]);

  const byProject = new Map<string, Asset[]>();
  if (grouped) {
    for (const asset of rows) {
      for (const project of asset.projects.length ? asset.projects : ['']) {
        const members = byProject.get(project) || [];
        members.push(asset);
        byProject.set(project, members);
      }
    }
  }
  const groups = grouped && byProject.size
    ? [...byProject].sort(([a], [b]) => a.localeCompare(b))
    : [['', rows] as const];

  return (
    <>
      <div className="page-head">
        <div>
          <h2>Assets <em>{total}</em></h2>
          <p>Target machines and scan configuration.</p>
        </div>
        <div className="actions">
          <button onClick={bump}>Refresh</button>
          <button onClick={() => setBulkOpen(true)}>Scan IPs / CIDRs</button>
          <button className="primary" onClick={() => setModal(null)}>＋ Add asset</button>
        </div>
      </div>

      {err && <div className="alert error">{err}</div>}

      <section className="panel">
        <div className="toolbar">
          <input placeholder="Search hostname, IP, project, tag…" value={search} onChange={(e) => { setSearch(e.target.value); setOffset(0); }} />
          <label><input type="checkbox" checked={grouped} onChange={(e) => setGrouped(e.target.checked)} /> Group by project</label>
          <span>{rows.length ? offset + 1 : 0}–{offset + rows.length} of {total}</span>
          <button disabled={offset === 0 || loading} onClick={() => setOffset(offset - limit)}>Previous</button>
          <button disabled={offset + limit >= total || loading} onClick={() => setOffset(offset + limit)}>Next</button>
        </div>
        {loading ? (
          <Loader />
        ) : (
          groups.map(([project, members]) => (
            <div key={project}>
              {grouped && members.length > 0 && <h3>{project || 'No project'}</h3>}
              <AssetTable
              rows={members}
              onScan={async (id) => { await api(`/assets/${id}/scan`, { method: 'POST' }); bump(); }}
              onEdit={(a) => setModal(a)}
              onToggle={async (a) => { await api(`/assets/${a.id}/${a.enabled ? 'disable' : 'enable'}`, { method: 'POST' }); bump(); }}
              onDelete={async (a) => { if (confirm(`Delete ${a.hostname}?`)) { await api(`/assets/${a.id}`, { method: 'DELETE' }); bump(); } }}
              onInventory={(a) => navigate(`/inventory/${a.id}`)}
              />
            </div>
          ))
        )}
      </section>

      {bulkOpen && <BulkScanModal onClose={() => setBulkOpen(false)} onQueued={bump} />}
      {modal !== false && <AssetModal asset={modal} onClose={() => setModal(false)} onSaved={() => { setModal(false); bump(); }} />}
      {selectedAsset && <AssetDetails id={selectedAsset} onClose={() => navigate('/assets')} />}
    </>
  );
}