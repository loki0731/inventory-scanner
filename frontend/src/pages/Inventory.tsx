import { ReactNode, useEffect, useState } from 'react';
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom';
import { api, downloadExport } from '../api/client';
import { Asset, InventoryHistoryEvent, InventoryPayload, Software, SoftwareObservation } from '../types';
import { useAccess } from '../auth/access';
import { AssetModal } from '../components/assets/AssetModal';
import { Changes } from '../components/inventory/Changes';
import { Badge } from '../components/common/Badge';
import { Empty } from '../components/common/Empty';
import { Loader } from '../components/common/Loader';
import { Pagination } from '../components/common/Pagination';
import { SortDirection, SortHeading } from '../components/common/SortHeading';
import { fmt, formatSchedule, formatStatus, isCollectedScan, statusClass } from '../utils/format';

type Tab = 'overview' | 'software' | 'updates' | 'components' | 'changes';
type HostData = { asset: Asset; payload: InventoryPayload; history: InventoryHistoryEvent[] };
const PAGE = 25;

function Facts({ title, rows }: { title: string; rows: [string, ReactNode][] }) {
  return <section className="panel host-facts">
    <h3>{title}</h3>
    <dl>{rows.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value ?? '—'}</dd></div>)}</dl>
  </section>;
}

function InventoryTable({ headers, rows, empty }: { headers: ReactNode[]; rows: ReactNode[][]; empty: string }) {
  return rows.length ? <div className="table-wrap">
    <table className="compact-table">
      <thead><tr>{headers.map((title) => typeof title === "string" ? <th key={title}>{title}</th> : title)}</tr></thead>
      <tbody>{rows.map((row, i) => <tr key={i}>{row.map((cell, j) => <td key={j}>{cell ?? '—'}</td>)}</tr>)}</tbody>
    </table>
  </div> : <Empty text={empty} />;
}

function HostOverview({ asset, payload }: Pick<HostData, 'asset' | 'payload'>) {
  const identity = payload.asset;
  const os = identity?.os;
  const interfaces = payload.network?.interfaces || [];
  const memory = payload.system?.ram_bytes;
  const collectedStatus = payload.scan?.status;
  const coverage = Object.entries(payload.coverage || {}).filter(([, info]) =>
    info.status === 'SUCCESS' || info.status === 'PARTIAL');
  return <>
    <div className="host-grid">
      <Facts title="Host identity" rows={[
        ['Hostname', asset.hostname], ['FQDN', asset.fqdn || identity?.fqdn], ['Scan target', asset.ip_address],
        ['Reported IP', identity?.ip_address], ['Domain / workgroup', os?.domain],
        ['Projects', asset.projects.join(', ') || 'Unassigned'], ['Tags', asset.tags.join(', ') || '—'],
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
    {coverage.length > 0 && <section className="panel host-section">
      <div className="list-toolbar"><h3>Collection coverage</h3></div>
      <InventoryTable headers={['Source', 'Collector', 'Status']}
        rows={coverage.map(([source, info]) => [source, info.collector, formatStatus(info.status === 'PARTIAL' ? 'PARTIAL_SUCCESS' : info.status)])}
        empty="No collection coverage" />
    </section>}
  </>;
}

function ObservationSources({ item, sources }: { item: Software; sources: string[] }) {
  function entries(observations: SoftwareObservation[], source: string): string[] {
    return observations.flatMap((observation) => {
      const collector = observation.source || source;
      if (observation.observations?.length) return entries(observation.observations, collector);
      if (observation.evidence?.credential_id == null) return [];
      const version = observation.raw_version || observation.version;
      return [`${collector} · Credential #${observation.evidence.credential_id}${version ? ` · ${version}` : ''}`];
    });
  }

  const evidence = [...new Set(entries(item.observations || [], sources[0]))];
  return evidence.length ? <details className="software-evidence">
    <summary><Badge text={sources.join(', ')} /></summary>
    <ul>{evidence.map((entry) => <li key={entry}>{entry}</li>)}</ul>
  </details> : <Badge text={sources.join(', ')} />;
}

function SoftwareTab({ software }: { software: Software[] }) {
  const [query, setQuery] = useState('');
  const [source, setSource] = useState('');
  const [offset, setOffset] = useState(0);
  const [sort, setSort] = useState<{ field: 'name' | 'vendor'; direction: SortDirection }>();
  const sourcesFor = (item: Software) => item.sources?.length ? item.sources : [item.source || 'unknown'];
  const sources = [...new Set(software.flatMap(sourcesFor))].sort();
  const search = query.trim().toLowerCase();
  const filtered = software.filter((item) =>
    (!source || sourcesFor(item).includes(source)) &&
    [item.name, item.vendor, item.version, item.version_upstream, item.purl, item.source_package, item.package_source]
      .join(' ').toLowerCase().includes(search));
  if (sort) {
    filtered.sort((a, b) => (a[sort.field] || '').localeCompare(b[sort.field] || '') *
      (sort.direction === 'ascending' ? 1 : -1));
  }
  function heading(field: 'name' | 'vendor', label: string) {
    return <SortHeading key={field} label={label} direction={sort?.field === field ? sort.direction : undefined}
      onClick={() => {
        setSort({ field, direction: sort?.field === field && sort.direction === 'ascending' ? 'descending' : 'ascending' });
        setOffset(0);
      }} />;
  }
  return <>
    <div className="list-toolbar">
      <input type="search" aria-label="Search software" placeholder="Search product, vendor, version or package" value={query} onChange={(e) => { setQuery(e.target.value); setOffset(0); }} />
      <select aria-label="Filter software by source" value={source} onChange={(e) => { setSource(e.target.value); setOffset(0); }}>
        <option value="">All sources</option>{sources.map((item) => <option key={item}>{item}</option>)}
      </select>
    </div>
    <InventoryTable headers={[heading('name', 'Software / package'), 'Installed version', heading('vendor', 'Vendor'), 'Source', 'Arch', 'Last seen']}
      rows={filtered.slice(offset, offset + PAGE).map((item) => [
        <div className="primary-cell">
          <strong>{item.name}</strong>
          {(item.purl || item.source_package || item.package_source) && <span>{item.purl || item.source_package || item.package_source}</span>}
          {item.observation_status === 'STALE' && <span>Last known · not verified in latest scan</span>}
        </div>,
        !item.version || ['unknown', 'installed'].includes(item.version.toLowerCase()) ? <span className="muted">Version unavailable</span> : <>
          <code>{item.version}</code>{item.version_upstream && item.version_upstream !== item.version && <small className="cell-meta">Upstream {item.version_upstream}</small>}
        </>,
        item.vendor, <ObservationSources item={item} sources={sourcesFor(item)} />, item.architecture, fmt(item.last_seen),
      ])}
      empty="No matching software" />
    <Pagination offset={offset} limit={PAGE} total={filtered.length} onPage={setOffset} />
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

export function Inventory() {
  const navigate = useNavigate();
  const canManage = useAccess('assets:manage');
  const canExport = useAccess('exports:read');
  const { assetId } = useParams();
  const [params] = useSearchParams();
  const project = params.get('project');
  const initialTab = params.get('tab') === 'software' ? 'software' : 'overview';
  const [tab, setTab] = useState<Tab>(initialTab);
  const [data, setData] = useState<HostData>();
  const [modal, setModal] = useState(false);
  const [refresh, setRefresh] = useState(0);
  const [error, setError] = useState('');
  const [query, setQuery] = useState('');
  const [choices, setChoices] = useState<Asset[]>([]);

  useEffect(() => {
    if (assetId) return;
    let current = true;
    const url = new URLSearchParams({ q: query.trim(), limit: '25' });
    const timer = setTimeout(() => {
      api<{ items: Asset[] }>(`/assets?${url}`).then(({ items }) => { if (current) setChoices(items); })
        .catch((e) => { if (current) setError(e.message); });
    }, query ? 180 : 0);
    return () => { current = false; clearTimeout(timer); };
  }, [assetId, query]);

  useEffect(() => {
    setTab(initialTab);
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
      navigate(project === null ? '/inventory' : `/projects?${new URLSearchParams({ project })}`);
    } catch (e) {
      setError((e as Error).message);
    }
  }

  const tabs: [Tab, string][] = [['overview', 'Overview'], ['software', 'Software'], ['updates', 'Updates'], ['components', 'OS components'], ['changes', 'Changes']];
  return <>
    <div className="page-head">
      <div>
        {assetId && <Link className="back-link" to={project === null ? '/inventory' : `/projects?${new URLSearchParams({ project })}`}>
          ‹ {project === null ? 'Inventory' : project || 'Unassigned'}
        </Link>}
        <h2>{host?.asset.hostname || 'Inventory'}</h2>
        {host && <p>{host.asset.ip_address}{host.payload.asset?.os?.name ? ` · ${host.payload.asset.os.name}` : ''}</p>}
      </div>
      {host && <div className="actions">
        {canManage && <button onClick={() => setModal(true)}>Edit target</button>}
        {canManage && <button className="danger-text" onClick={() => remove(host.asset)}>Delete asset</button>}
        {canExport && <button onClick={() => downloadExport(host.asset.id, 'json').catch((e) => setError(e.message))}>Export JSON</button>}
        {canExport && <button onClick={() => downloadExport(host.asset.id, 'csv').catch((e) => setError(e.message))}>Export CSV</button>}
      </div>}
    </div>
    {error && <div className="alert error" role="alert">{error}</div>}
    {!assetId && <section className="panel list-panel">
      <div className="list-toolbar"><h3>Select a host</h3><input type="search" aria-label="Find a host" placeholder="Search hostname, IP or project" value={query} onChange={(e) => setQuery(e.target.value)} /></div>
      <InventoryTable headers={['Host', 'IP address', 'Projects']} rows={choices.map((item) => [
        <button className="table-link" onClick={() => navigate(`/inventory/${item.id}`)}>{item.hostname}</button>, item.ip_address, item.projects.join(', ') || '—',
      ])} empty="No matching hosts" />
    </section>}
    {assetId && !host && !error && <Loader />}
    {host && <>
      <section className="panel host-tabs">
        <div className="tabs">
          {tabs.map(([key, label]) => <button key={key} className={tab === key ? 'tab-active' : ''} onClick={() => setTab(key)}>
            {label}{key === 'software' && <em>{host.payload.software.length}</em>}
          </button>)}
        </div>
        {tab === 'software' && <SoftwareTab key={assetId} software={host.payload.software} />}
        {tab === 'updates' && <InventoryTable headers={['Update / KB', 'Description', 'Installed on']}
          rows={(host.payload.updates || []).map((item) => [item.kb, item.description, item.installed_on])}
          empty="No updates recorded for this inventory" />}
        {tab === 'components' && <Components payload={host.payload} />}
        {tab === 'changes' && <Changes events={host.history} />}
      </section>
      {tab === 'overview' && <HostOverview asset={host.asset} payload={host.payload} />}
      {modal && <AssetModal asset={host.asset} onClose={() => setModal(false)}
        onSaved={() => { setModal(false); setRefresh((value) => value + 1); }} />}
    </>}
  </>;
}
