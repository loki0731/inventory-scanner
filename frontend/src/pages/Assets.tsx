import { useEffect, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import { api } from '../api/client';
import { Asset } from '../types';
import { useReload } from '../hooks/useReload';
import { AssetTable } from '../components/assets/AssetTable';
import { AssetModal } from '../components/assets/AssetModal';
import { AssetDetails } from '../components/assets/AssetDetails';
import { Loader } from '../components/common/Loader';
import { Pagination } from '../components/common/Pagination';

type Projects = { items: { name: string; count: number }[]; unassigned: number };

export function Assets() {
  const navigate = useNavigate();
  const { id } = useParams();
  const [rows, setRows] = useState<Asset[]>([]);
  const [total, setTotal] = useState(0);
  const [projects, setProjects] = useState<Projects>({ items: [], unassigned: 0 });
  const [project, setProject] = useState<string | null>(null);
  const [search, setSearch] = useState('');
  const [offset, setOffset] = useState(0);
  const [limit, setLimit] = useState(25);
  const [modal, setModal] = useState<Asset | null | false>(false);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [reload, bump] = useReload();

  useEffect(() => {
    let current = true;
    api<Projects>('/assets/projects').then((data) => {
      if (current) setProjects(data);
    }).catch((error) => { if (current) setErr(error.message); });
    return () => { current = false; };
  }, [reload]);

  useEffect(() => {
    let current = true;
    setLoading(true);
    const params = new URLSearchParams({ q: search.trim(), limit: String(limit), offset: String(offset) });
    if (project !== null) params.set('project', project);
    const timer = setTimeout(() => {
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
        .catch((error) => { if (current) setErr(error.message); })
        .finally(() => { if (current) setLoading(false); });
    }, search ? 180 : 0);
    return () => { current = false; clearTimeout(timer); };
  }, [reload, search, project, offset, limit]);

  const chooseProject = (name: string | null) => { setProject(name); setOffset(0); };
  async function remove(asset: Asset) {
    if (!confirm(`Delete ${asset.hostname}?`)) return;
    try {
      await api(`/assets/${asset.id}`, { method: 'DELETE' });
      bump();
    } catch (error) {
      setErr((error as Error).message);
    }
  }

  return (
    <>
      <div className="page-head">
        <h2>Assets</h2>
        <div className="actions">
          <button onClick={bump}>Refresh</button>
          <button className="primary" onClick={() => setModal(null)}>Add asset</button>
        </div>
      </div>
      {err && <div className="alert error" role="alert">{err}</div>}
      <div className="asset-workspace">
        <section className="panel project-panel" aria-label="Projects">
          <h3>Projects</h3>
          <div className="project-list">
            <button type="button" aria-pressed={project === null} onClick={() => chooseProject(null)}>All assets</button>
            {projects.items.map(({ name, count }) => (
              <button type="button" key={name} title={name} aria-pressed={project === name} onClick={() => chooseProject(name)}>
                <span>{name}</span><small>{count}</small>
              </button>
            ))}
            <button type="button" aria-pressed={project === ''} onClick={() => chooseProject('')}>
              <span>Unassigned</span><small>{projects.unassigned}</small>
            </button>
          </div>
        </section>

        <section className="panel list-panel" aria-label="Asset list">
          <div className="list-toolbar">
            <h3>{project === null ? 'All assets' : project || 'Unassigned'}</h3>
            <input type="search" aria-label="Search assets" placeholder="Search hostname, IP, project or tag" value={search}
              onChange={(e) => { setSearch(e.target.value); setOffset(0); }} />
          </div>
          {loading ? <Loader /> : (
            <AssetTable rows={rows} onEdit={setModal} onDelete={remove} onInventory={(a) => navigate(`/inventory/${a.id}`)} />
          )}
          <Pagination offset={offset} limit={limit} total={total} onPage={setOffset}
            onLimit={(size) => { setLimit(size); setOffset(0); }} />
        </section>
      </div>
      {modal !== false && <AssetModal asset={modal} onClose={() => setModal(false)} onSaved={() => { setModal(false); bump(); }} />}
      {id && <AssetDetails id={Number(id)} onClose={() => navigate('/assets')} />}
    </>
  );
}
