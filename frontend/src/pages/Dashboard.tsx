import { useContext, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { Link, useNavigate } from 'react-router-dom';
import { api } from '../api/client';
import { Asset, ScanWorkspaceEntry } from '../types';
import { fmt, formatStatus, isCollectedScan, statusClass } from '../utils/format';
import { Empty } from '../components/common/Empty';
import { Loader } from '../components/common/Loader';
import { AccessContext, useAccess } from '../auth/access';
import { RunTotals } from '../components/scans/TaskDetails';
import { DashboardTemplate, defaultTemplate, readTemplates, TemplateEditor, Widget } from '../components/dashboard/DashboardTemplates';

type DashboardData = {
  total_assets: number;
  healthy_assets: number;
  partial_assets: number;
  total_software: number;
};

export function Dashboard() {
  const identity = useContext(AccessContext);
  const storageKey = 'dashboard-templates:' + (identity?.user_id ?? identity?.username ?? 'default');
  return <DashboardWorkspace key={storageKey} storageKey={storageKey} />;
}

function DashboardWorkspace({ storageKey }: { storageKey: string }) {
  const navigate = useNavigate();
  const canAssets = useAccess('assets:read');
  const canScans = useAccess('scans:read');
  const canExport = useAccess('exports:read');
  const canInventory = useAccess('inventory:read');
  const canCredentials = useAccess('credentials:manage');
  const canQuickActions = canAssets || canCredentials || canScans || canInventory;
  const [preferences, setPreferences] = useState(() => readTemplates(storageKey));
  const [editing, setEditing] = useState<DashboardTemplate>();
  const [storageError, setStorageError] = useState('');
  const active = preferences.templates.find(({ id }) => id === preferences.activeId) ?? defaultTemplate;
  const available: Widget[] = ['overview'];
  if (canScans) available.push('scans');
  if (canAssets) available.push('assets');
  if (canQuickActions) available.push('actions');
  const visible = active.widgets.filter((widget) => available.includes(widget));
  const layout = visible.length ? visible : ['overview'];

  function applyPreferences(next: typeof preferences) {
    setPreferences(next);
    try {
      localStorage.setItem(storageKey, JSON.stringify(next));
      setStorageError('');
    } catch {
      setStorageError('Dashboard templates could not be saved in this browser.');
    }
  }

  const overview = useQuery({ queryKey: ['dashboard-overview'], enabled: layout.includes('overview'),
    queryFn: ({ signal }) => api<DashboardData>('/dashboard', { signal }) });
  const assets = useQuery({ queryKey: ['dashboard-assets'], enabled: canAssets && active.widgets.includes('assets'),
    queryFn: ({ signal }) => api<{ items: Asset[] }>('/assets?limit=6', { signal }) });
  const scans = useQuery({ queryKey: ['dashboard-scan-tasks'], enabled: canScans && active.widgets.includes('scans'),
    queryFn: ({ signal }) => api<{ items: ScanWorkspaceEntry[] }>('/scan-tasks/workspace?limit=6&include_individual=false', { signal }),
    refetchInterval: 5000 });

  const metrics = overview.data ? [
    ['Total assets', overview.data.total_assets, 'Registered targets', ''],
    ['Current complete', overview.data.healthy_assets, 'Verified scan coverage', 'good'],
    ['Current partial', overview.data.partial_assets, 'Incomplete scan coverage', 'warn'],
    ['Software', overview.data.total_software, 'Active inventory items', ''],
  ] as const : [];

  return <>
    <div className="page-head">
      <h2>Inventory overview</h2>
      <div className="actions dashboard-controls">
        <select aria-label="Dashboard template" value={active.id}
          onChange={(event) => applyPreferences({ ...preferences, activeId: event.target.value })}>
          {[defaultTemplate, ...preferences.templates].map((template) =>
            <option key={template.id} value={template.id}>{template.name}</option>)}
        </select>
        <button type="button" onClick={() => setEditing(active.id === defaultTemplate.id
          ? { ...active, id: '', name: '' } : active)}>{active.id === defaultTemplate.id ? 'Customize dashboard' : 'Edit template'}</button>
        {active.id !== defaultTemplate.id && <button type="button"
          onClick={() => setEditing({ ...active, id: '', name: '' })}>New template</button>}
        {canExport && <button onClick={() => navigate('/software/export')}>CVE Monitor JSON</button>}
      </div>
    </div>
    {storageError && <div className="alert error" role="alert">{storageError}</div>}
    <div className="dashboard-layout">
      {layout.map((widget) => {
        if (widget === 'overview') return <div key={widget} className="dashboard-full">
          {overview.error ? <div className="alert error">{overview.error.message}</div> : overview.isPending ? <Loader /> :
            <div className="metric-grid">{metrics.map(([label, value, caption, status]) =>
              <div className="metric" key={label}>
                <span>{label}</span><strong className={status}>{value}</strong><small>{caption}</small>
              </div>)}</div>}
        </div>;
        if (widget === 'scans' && canScans) return <section key={widget} className="panel dashboard-panel">
          <div className="panel-title"><h3>Recent scans</h3>
            <button className="ghost" onClick={() => navigate('/scans')}>View all</button></div>
          {scans.error ? <div className="alert error">{scans.error.message}</div> : scans.isPending ? <Loader /> :
            scans.data?.items.length ? <div className="dashboard-list">
              {scans.data.items.map((entry) => <div className="dashboard-row" key={entry.kind + ':' + entry.id}>
                <div className="dashboard-row-label"><strong>{entry.name}</strong><small>{entry.latest_at ? fmt(entry.latest_at) : 'No runs yet'}</small></div>
                <div className="dashboard-row-status"><RunTotals counts={entry.counts} /></div>
              </div>)}
            </div> : <Empty text="No scan tasks yet" />}
        </section>;
        if (widget === 'assets' && canAssets) return <section key={widget} className="panel dashboard-panel">
          <div className="panel-title"><h3>Assets</h3>
            <button className="ghost" onClick={() => navigate('/assets')}>View all</button></div>
          {assets.error ? <div className="alert error">{assets.error.message}</div> : assets.isPending ? <Loader /> :
            assets.data?.items.length ? <div className="dashboard-list">
              {assets.data.items.map((asset) =>
                <Link key={asset.id} className="dashboard-row" to={`/assets/${asset.id}`}>
                  <div className="dashboard-row-label"><strong>{asset.hostname}</strong><small>{asset.ip_address} · {asset.platform}</small></div>
                  <div className="dashboard-row-status">{isCollectedScan(asset.last_scan_status) && <span className={statusClass(asset.last_scan_status ?? undefined)}>
                    {formatStatus(asset.last_scan_status)}
                  </span>}</div>
                </Link>)}
            </div> : <Empty text="No assets configured" />}
        </section>;
        if (widget === 'actions' && canQuickActions) {
          return <section key={widget} className="panel quick dashboard-full">
            <h3>Quick actions</h3>
            <div className="quick-actions">
              {canAssets && <button onClick={() => navigate('/assets')}>Manage assets</button>}
              {canCredentials && <button onClick={() => navigate('/credentials')}>Create credential</button>}
              {canScans && <button onClick={() => navigate('/scans')}>Review scans</button>}
              {canInventory && <button onClick={() => navigate('/software')}>Browse software</button>}
            </div>
          </section>;
        }
        return null;
      })}
    </div>
    {editing && <TemplateEditor template={editing} templates={preferences.templates} available={available} onClose={() => setEditing(undefined)}
      onSave={(template) => {
        const exists = preferences.templates.some(({ id }) => id === template.id);
        const templates = exists ? preferences.templates.map((entry) => entry.id === template.id ? template : entry)
          : [...preferences.templates, template];
        applyPreferences({ templates, activeId: template.id });
        setEditing(undefined);
      }}
      onDelete={editing.id ? () => {
        applyPreferences({ activeId: defaultTemplate.id, templates: preferences.templates.filter(({ id }) => id !== editing.id) });
        setEditing(undefined);
      } : undefined} />}
  </>;
}
