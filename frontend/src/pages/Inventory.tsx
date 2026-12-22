import { DeviceCard } from '../components/assets/DeviceInventory';
import { ReactNode, useEffect, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { api, downloadExport } from '../api/client';
import { Asset, InventoryHistoryEvent, InventoryPayload } from '../types';
import { useAccess } from '../auth/access';
import { AssetModal } from '../components/assets/AssetModal';
import { SoftwareLabels } from '../components/assets/SoftwareLabels';
import { Changes } from '../components/inventory/Changes';
import { InventoryTable } from '../components/inventory/InventoryTable';
import { Users } from '../components/inventory/Users';
import { SoftwareExport } from '../components/inventory/SoftwareExport';
import { SoftwareTable } from '../components/inventory/SoftwareTable';
import { Loader } from '../components/common/Loader';
import { AutomationScripts } from '../components/assets/AutomationScripts';
import { fmt, formatSchedule, formatStatus, isCollectedScan, statusClass } from '../utils/format';

const tabs = [
  ['overview', 'Overview'], ['software', 'Applications'], ['other-software', 'Other software'],
  ['users', 'Users'], ['updates', 'Updates'], ['components', 'OS components'], ['changes', 'Changes'],
  ['automation', 'Automation scripts'],
] as const;
type Tab = typeof tabs[number][0];
type HostData = { asset: Asset; payload: InventoryPayload; history: InventoryHistoryEvent[] };

function Facts({ title, rows }: { title: string; rows: [string, ReactNode][] }) {
  return <section className="panel host-facts">
    <h3>{title}</h3>
    <dl>{rows.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value ?? '—'}</dd></div>)}</dl>
  </section>;
}

function HostOverview({ asset, payload }: Pick<HostData, 'asset' | 'payload'>) {
  const identity = payload.asset;
  const os = identity?.os;
  const interfaces = payload.network?.interfaces || [];
  const memory = payload.system?.ram_bytes;
  const securityLabels = asset.software_labels?.filter((label) => label.name.startsWith('AV · ')) || [];
  const databaseLabels = asset.software_labels?.filter((label) => label.name.startsWith('DB · ')) || [];
  const softwareLabels = asset.software_labels?.filter((label) =>
    !label.name.startsWith('AV · ') && !label.name.startsWith('DB · ')) || [];
  const collectedStatus = payload.scan?.status;
  const collectedSource = (status: string) => ['SUCCESS', 'PARTIAL', 'EMPTY'].includes(status);
  const coverage = Object.entries(payload.coverage || {})
    .filter(([, info]) => collectedSource(info.status))
    .map(([source, info]) => [source, {
      ...info, paths: info.paths?.filter((path) => collectedSource(path.status)),
    }] as const);

  return <>
    <div className="host-grid">
      <Facts title="Host identity" rows={[
        ['Hostname', asset.hostname], ['FQDN', asset.fqdn || identity?.fqdn], ['Scan target', asset.ip_address], ['Network segment', asset.segment],
        ['Previous addresses', asset.address_history?.map((row) => row.ip_address + ' (' + row.segment + ')').join(', ') || undefined],
        ['Reported IP', identity?.ip_address], ['Domain / workgroup', os?.domain],
        ['Projects', asset.projects.join(', ') || 'Unassigned'], ['Tags', asset.tags.join(', ') || '—'],
        ['Security software', securityLabels.length
          ? <SoftwareLabels labels={securityLabels.map((label) => ({ ...label, name: label.name.slice(5) }))} />
          : <span className="muted">Not verified</span>],
        ['Database server software', databaseLabels.length
          ? <SoftwareLabels labels={databaseLabels.map((label) => ({ ...label, name: label.name.slice(5) }))} />
          : <span className="muted">Not verified</span>],
        ['Software groups', softwareLabels.length ? <SoftwareLabels labels={softwareLabels} /> : undefined],
        ['Description', asset.description || '—'],
      ]} />
      <Facts title="Operating system" rows={[
        ['Product', os?.name], ['Version', os?.full_version || os?.version], ['Build', os?.build],
        ['Update revision (UBR)', os?.ubr], ['Edition', os?.edition_id], ['Release', os?.display_version],
        ['Architecture', os?.architecture], ['Kernel', os?.kernel], ['Distribution', os?.distribution_id],
      ]} />
      <Facts title="Host and collection" rows={[
        ['CPU', payload.system?.cpu], ['Memory', memory != null ? `${(memory / 2 ** 30).toFixed(1)} GiB` : undefined],
        ['Serial number', identity?.serial_number],
        ['Last inventory', fmt(payload.scan?.finished_at || asset.last_scan_at)],
        ['Last inventory status', isCollectedScan(collectedStatus) ? <span className={statusClass(collectedStatus)}>{formatStatus(collectedStatus)}</span> : undefined],
        ['Schedule', asset.enabled ? formatSchedule(asset.schedule) : 'Paused'],
      ]} />
    </div>
    <section className="panel host-section">
      <div className="list-toolbar"><h3>Network interfaces</h3></div>
      <InventoryTable headers={['Interface', 'IP addresses / prefix', 'MAC address']}
        rows={interfaces.map((item) => [item.name, <code>{item.addresses.join(' · ') || '—'}</code>, item.mac])}
        empty="No network interfaces recorded for this inventory" />
    </section>
    {payload.storage && <section className="panel host-section">
      <div className="list-toolbar"><h3>Storage devices</h3></div>
      <InventoryTable headers={['Device', 'Label', 'Type', 'Bus', 'Size (GiB)', 'Software scan']}
        rows={payload.storage.devices.map((device) => [
          device.name, device.label, device.type, device.bus,
          device.size_bytes != null ? (device.size_bytes / 2 ** 30).toFixed(1) : null,
          device.software_scan == null ? 'Package inventory' : device.software_scan ? 'Included' : 'Excluded',
        ])}
        empty="No storage devices identified" />
    </section>}
    {coverage.length > 0 && <section className="panel host-section">
      <div className="list-toolbar"><h3>Collection coverage</h3></div>
      <InventoryTable headers={['Source', 'Status', 'Duration', 'Scope']}
        values={coverage.map(([source, info]) => [source, formatStatus(info.status), info.duration_ms,
          info.scope || (info.observations != null ? String(info.observations) : undefined)])}
        rows={coverage.map(([source, info]) => [source, formatStatus(info.status),
          info.duration_ms == null ? null : info.duration_ms + ' ms',
          <div className="primary-cell">
            {info.scope && <span>{info.scope}</span>}
            {info.observations != null && <span>{info.observations} software observations</span>}
            {info.paths?.length ? <details><summary>Checked paths ({info.paths.length})</summary>
              <ul>{info.paths.map((path, index) => <li key={index}><code>{path.path}</code> · {formatStatus(path.status)}
                {' · '}{path.entries ?? 0} files</li>)}</ul>
            </details> : null}
          </div>,
        ])}
        empty="No collection coverage" />
    </section>}
  </>;
}

function Components({ payload }: { payload: InventoryPayload }) {
  const roles = [
    ...(payload.features || []).map((item) => ({ ...item, type: 'Role / feature' })),
    ...(payload.capabilities || []).map((item) => ({ ...item, type: 'Capability' })),
  ].filter((item) => !item.state || item.state.toLowerCase() === 'installed');
  return <div className="host-components">
    <h3>Installed roles and capabilities</h3>
    <InventoryTable headers={['Component', 'Identifier', 'Type']}
      rows={roles.map((item) => [item.display_name || item.name, item.name, item.type])} empty="No installed roles or capabilities recorded" />
    <h3>Services</h3>
    <InventoryTable headers={['Service', 'Product', 'State', 'Startup']}
      rows={(payload.services || []).map((item) => [item.display_name || item.name, item.product_name, item.state, item.start_mode])}
      empty="No services recorded" />
    <h3>Drivers</h3>
    <InventoryTable headers={['Driver', 'Provider', 'Version', 'Class']}
      rows={(payload.drivers || []).map((item) => [item.name, item.provider, item.version, item.class])}
      empty="No drivers recorded" />
  </div>;
}

export function AssetInventory() {
  const navigate = useNavigate();
  const canManage = useAccess('assets:manage');
  const canExport = useAccess('exports:read');
  const canAutomation = useAccess('automation:read');
  const { assetId } = useParams();
  const [params] = useSearchParams();
  const project = params.get('project');
  const requestedTab = params.get('tab');
  const initialTab = tabs.find(([key]) => key === requestedTab)?.[0] ?? 'overview';
  const [tab, setTab] = useState<Tab>(initialTab);
  const [data, setData] = useState<HostData>();
  const [modal, setModal] = useState(false);
  const [showExport, setShowExport] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [error, setError] = useState('');

  useEffect(() => {
    setTab(initialTab);
    setShowExport(false);
  }, [assetId, initialTab]);

  useEffect(() => {
    if (!assetId) return;
    let current = true;
    setError('');
    Promise.all([
      api<Asset>(`/assets/${assetId}`),
      api<InventoryPayload>(`/assets/${assetId}/inventory`),
      api<{ items: InventoryHistoryEvent[] }>(`/assets/${assetId}/inventory/history?limit=100`),
    ]).then(([asset, payload, history]) => {
      if (current) setData({ asset, payload, history: history.items });
    }).catch((e) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [assetId, refresh]);

  const host = data && String(data.asset.id) === assetId ? data : undefined;
  async function remove(asset: Asset) {
    if (!confirm(`Delete "${asset.hostname}" and its inventory history?`)) return;
    try {
      await api(`/assets/${asset.id}`, { method: 'DELETE' });
      navigate(project === null ? '/assets' : `/projects?${new URLSearchParams({ project })}`);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const applications = host?.payload.software.filter((item) => !item.other_software_reason) ?? [];
  const otherSoftware = host?.payload.software.filter((item) => item.other_software_reason) ?? [];
  return <>
    <div className="page-head">
      <div>
        <Link className="back-link" to={project === null ? '/assets' : `/projects?${new URLSearchParams({ project })}`}>
          ‹ {project === null ? 'Assets' : project || 'Unassigned'}
        </Link>
        <h2>{host?.asset.hostname || 'Asset inventory'}</h2>
        {host && <p>{host.asset.ip_address}{host.payload.asset?.os?.name ? ` · ${host.payload.asset.os.name}` : ''}</p>}
      </div>
      {host && <div className="actions">
        {canManage && !host.asset.device_profile && <button onClick={() => setModal(true)}>Edit target</button>}
        {canManage && <button className="danger-text" onClick={() => remove(host.asset)}>Delete asset</button>}
        {canExport && !host.asset.device_profile && <button onClick={() => setShowExport(true)}>Export software</button>}
        {canExport && <button onClick={() => downloadExport(host.asset.id, 'json').catch((e) => setError(e.message))}>Export JSON</button>}
        {canExport && !host.asset.device_profile && <button onClick={() => downloadExport(host.asset.id, 'csv').catch((e) => setError(e.message))}>Export CSV</button>}
      </div>}
    </div>
    {error && <div className="alert error" role="alert">{error}</div>}
    {assetId && !host && !error && <Loader />}
    {host?.asset.device_profile && <DeviceCard key={assetId} asset={host.asset} device={host.payload.device} />}
    {host && !host.asset.device_profile && <>
      <section className="panel host-tabs">
        <div className="tabs">
          {tabs.filter(([key]) => key !== 'automation' || canAutomation).map(([key, label]) =>
            <button key={key} aria-pressed={tab === key} className={tab === key ? 'tab-active' : ''} onClick={() => setTab(key)}>
              {label}{key === 'software' && <em>{applications.length}</em>}{key === 'other-software' && <em>{otherSoftware.length}</em>}
            </button>)}
        </div>
        {tab === 'software' && <SoftwareTable assetId={host.asset.id} key={assetId || 'applications'} software={applications} empty="No applications recorded" />}
        {tab === 'other-software' && <SoftwareTable assetId={host.asset.id} key={'other:' + assetId} software={otherSoftware} empty="No other software recorded" />}
        {tab === 'users' && <Users key={host.asset.id} users={host.payload.users} windows={host.asset.platform === 'windows'}
          onExport={canExport ? () => navigate('/reports?' + new URLSearchParams({
            source: 'users', scope: 'current_selection', asset: String(host.asset.id),
          })) : undefined} />}
        {tab === 'updates' && <InventoryTable headers={['Update / KB', 'Description', 'Installed on']}
          rows={(host.payload.updates || []).map((item) => [item.kb, item.description, item.installed_on])}
          empty="No updates recorded for this inventory" />}
        {tab === 'components' && <Components payload={host.payload} />}
        {tab === 'changes' && <>
          <div className="list-toolbar"><Link to={'/software?view=changes&asset=' + host.asset.id}>View software history</Link></div>
          <Changes events={host.history} />
        </>}
        {tab === 'automation' && canAutomation && <AutomationScripts asset={host.asset} />}
      </section>
      {tab === 'overview' && <HostOverview asset={host.asset} payload={host.payload} />}
      {showExport && <SoftwareExport key={host.asset.id} assetId={host.asset.id} hostname={host.asset.hostname}
        initialGroup={tab === 'other-software' ? 'other' : 'applications'} onClose={() => setShowExport(false)} />}
      {modal && <AssetModal asset={host.asset} onClose={() => setModal(false)}
        onSaved={() => { setModal(false); setRefresh((value) => value + 1); }} />}
    </>}
  </>;
}
