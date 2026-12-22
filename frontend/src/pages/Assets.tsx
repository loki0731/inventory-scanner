import { useEffect, useState } from 'react';
import { Link, useNavigate, useParams } from 'react-router-dom';
import { api } from '../api/client';
import { Asset } from '../types';
import { useAccess } from '../auth/access';
import { useReload } from '../hooks/useReload';
import { AssetTable } from '../components/assets/AssetTable';
import { AssetModal } from '../components/assets/AssetModal';
import { AssetDetails } from '../components/assets/AssetDetails';
import { Loader } from '../components/common/Loader';
import { sortParams, useTableSort } from '../components/common/SortHeading';
import { Pagination } from '../components/common/Pagination';
import { BulkDelete, useRowSelection } from '../components/common/BulkDelete';
import { ProjectHostPicker } from '../components/assets/ProjectHostPicker';

type Projects = { items: { name: string; count: number }[]; unassigned: number };

export function Assets({ projectName }: { projectName?: string }) {
  const navigate = useNavigate();
  const canProjects = useAccess('projects:read');
  const canManage = useAccess('assets:manage');
  const canInventory = useAccess('inventory:read');
  const canExport = useAccess('exports:read');
  const { id } = useParams();
  const [rows, setRows] = useState<Asset[]>([]);
  const [total, setTotal] = useState(0);
  const [projects, setProjects] = useState<Projects>({ items: [], unassigned: 0 });
  const [project, setProject] = useState<string | null>(projectName ?? null);
  const [deviceType, setDeviceType] = useState('');
  const [search, setSearch] = useState('');
  const [offset, setOffset] = useState(0);
  const { sort, heading } = useTableSort<'hostname' | 'labels' | 'platform' | 'last_scan_at'>(() => setOffset(0));
  const [limit, setLimit] = useState(25);
  const [modal, setModal] = useState<Asset | null | false>(false);
  const [picking, setPicking] = useState(false);
  const [loading, setLoading] = useState(true);
  const [err, setErr] = useState('');
  const [reload, bump] = useReload();
  const selection = useRowSelection();

  useEffect(() => {
    if (projectName !== undefined || !canProjects) return;
    let current = true;
    api<Projects>('/assets/projects').then((data) => {
      if (current) setProjects(data);
    }).catch((error) => { if (current) setErr(error.message); });
    return () => { current = false; };
  }, [canProjects, projectName, reload]);

  useEffect(() => {
    let current = true;
    setLoading(true);
    const params = new URLSearchParams({ q: search.trim(), limit: String(limit), offset: String(offset), ...sortParams(sort) });
    if (deviceType) params.set('device_type', deviceType);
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
  }, [reload, search, project, offset, limit, sort, deviceType]);

  const chooseProject = (name: string | null) => { setProject(name); setOffset(0); selection.clear(); };
  async function remove(asset: Asset) {
    if (!confirm(`Delete "${asset.hostname}" and its inventory history?`)) return;
    setErr('');
    try {
      await api(`/assets/${asset.id}`, { method: 'DELETE' });
      selection.toggle([{ id: asset.id, label: asset.hostname }], false);
      bump();
    } catch (error) {
      setErr((error as Error).message);
    }
  }

  const reportScope = new URLSearchParams({ source: 'assets', scope: 'current_selection', q: search.trim() });
  if (deviceType) reportScope.set('device_type', deviceType);
  if (project !== null) reportScope.set('project', project);
  selection.selected.forEach(({ id }) => reportScope.append('asset', String(id)));

  return (
    <>
      <div className="page-head">
        <div>
          {projectName !== undefined && <Link className="back-link" to="/projects">‹ Projects</Link>}
          <h2>{projectName || (projectName === '' ? 'Unassigned' : 'Assets')}</h2>
        </div>
        <div className="actions">
          <button onClick={bump}>Refresh</button>
          {canInventory && canExport && <button type="button" onClick={() => navigate('/reports?' + reportScope)}>
            Report Builder
          </button>}
          {canManage && projectName && <button onClick={() => setPicking(true)}>Assign existing host</button>}
          {canManage && <button className="primary" onClick={() => setModal(null)}>Add asset</button>}
        </div>
      </div>
      {err && <div className="alert error" role="alert">{err}</div>}
      <div className={projectName === undefined && canProjects ? "asset-workspace" : undefined}>
        {projectName === undefined && canProjects && <section className="panel project-panel" aria-label="Projects">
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
        </section>}

        <section className="panel list-panel" aria-label="Asset list">
          <div className="list-toolbar">
            <h3>{projectName !== undefined ? 'Hosts' : project === null ? 'All assets' : project || 'Unassigned'}</h3>
            <select aria-label="Device type" value={deviceType}
              onChange={e => { setDeviceType(e.target.value); setOffset(0); selection.clear(); }}>
              <option value="">All device types</option>
              {['switch', 'router', 'firewall', 'access_point', 'controller', 'storage', 'ups', 'pdu', 'other']
                .map(type => <option value={type} key={type}>{type.replace('_', ' ')}</option>)}
            </select>
            <input type="search" aria-label="Search assets" placeholder="Search assets, vendor, model, serial or firmware" value={search}
              onChange={(e) => { setSearch(e.target.value); setOffset(0); selection.clear(); }} />
          </div>
          {canManage && <BulkDelete selection={selection} resource="assets" path={(id) => `/assets/${id}`}
            consequence="Deleting an asset removes its inventory history from the workspace." onDeleted={bump} />}
          {loading ? <Loader /> : (
            <AssetTable rows={rows} heading={heading} selection={canManage ? selection : undefined} onEdit={canManage ? setModal : undefined} onDelete={canManage ? remove : undefined} onInventory={(a) => canInventory ? navigate(`/assets/${a.id}/inventory${projectName === undefined ? '' : `?${new URLSearchParams({ project: projectName })}`}`) : navigate(`/assets/${a.id}`)} />
          )}
          <Pagination offset={offset} limit={limit} total={total} onPage={setOffset}
            onLimit={(size) => { setLimit(size); setOffset(0); }} />
        </section>
      </div>
      {picking && <ProjectHostPicker onClose={() => setPicking(false)}
        onChoose={(asset) => { setPicking(false); setModal(asset); }} />}
      {modal !== false && <AssetModal asset={modal} initialProject={project || undefined} onClose={() => setModal(false)} onSaved={() => { setModal(false); bump(); }} />}
      {id && <AssetDetails id={Number(id)} onClose={() => navigate('/assets')} />}
    </>
  );
}
