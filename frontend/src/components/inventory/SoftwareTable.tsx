import { useState } from 'react';
import { Link } from 'react-router-dom';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../api/client';
import { useAccess } from '../../auth/access';
import { softwareLookup } from './registry';
import { Software, SoftwareObservation } from '../../types';
import { fmt } from '../../utils/format';
import { Badge } from '../common/Badge';
import { Pagination } from '../common/Pagination';
import { SortDirection, SortHeading } from '../common/SortHeading';
import { InventoryTable } from './InventoryTable';

const PAGE = 25;
type SoftwareLink = {
  product_id: string; base_name: string; original_name?: string; name: string;
  version?: string; architecture?: string; last_successful_inventory?: string;
  groups: { id: number; name: string; color: string }[];
};

function ObservationSources({ item, sources }: { item: Software; sources: string[] }) {
  function entries(observation: SoftwareObservation, parent: SoftwareObservation): string[] {
    const source = observation.source || parent.source;
    const name = observation.raw_name || observation.name || parent.name;
    const version = observation.raw_version ?? observation.version ?? parent.version;
    const credential = observation.evidence?.credential_id;
    if (observation.observations?.length) {
      return observation.observations.flatMap((entry) => entries(entry, { source, name, version }));
    }
    const label = version && !['unknown', 'installed'].includes(version.toLowerCase()) ? version : 'Version unavailable';
    const evidence = observation.evidence;
    const path = evidence?.install_location || (source === 'filesystem' ? evidence?.path : evidence?.binary_path);
    return [[source, name, label, path, credential == null ? null : `Credential #${credential}`].filter(Boolean).join(' · ')];
  }

  const evidence = [...new Set(entries(item, { source: sources[0] }))];
  return <details className="software-evidence">
    <summary><Badge text={sources.join(', ')} /></summary>
    {item.source && item.version && !['unknown', 'installed'].includes(item.version.toLowerCase()) &&
      <small className="cell-meta">Displayed version from {item.source}</small>}
    <ul>{evidence.map((entry) => <li key={entry}>{entry}</li>)}</ul>
    {item.field_sources && <dl>
      {Object.entries(item.field_sources).map(([field, value]) => <div key={field}>
        <dt>{field.replaceAll('_', ' ')}</dt><dd>{value.source} · {value.reason}</dd>
      </div>)}
    </dl>}
  </details>;
}

export function SoftwareTable({ software, empty, assetId }: { software: Software[]; empty?: string; assetId?: number }) {
  const canBrowseSoftware = useAccess('inventory:read');
  const links = useQuery({ queryKey: ['software-registry', 'asset-links', assetId], enabled: canBrowseSoftware && !!assetId,
    queryFn: () => api<SoftwareLink[]>('/software/assets/' + assetId + '/links') });
  const comparable = (value?: string | null) => value?.trim().toLowerCase();
  function linkFor(item: Software) {
    return links.data?.find((row) =>
      [row.base_name, row.original_name, row.name].some((name) => comparable(name) === comparable(item.name)) &&
      comparable(row.version) === comparable(item.version) &&
      (row.architecture == null || row.architecture === item.architecture));
  }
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
    <InventoryTable headers={[heading('name', 'Software / package'), 'Installed version', heading('vendor', 'Vendor'), 'Source', 'Arch', 'Installed on', 'Size', 'Last seen']}
      rows={filtered.slice(offset, offset + PAGE).map((item) => {
        const registry = linkFor(item);
        return [
          <div className="primary-cell">
            <strong>{item.name}</strong>
            {canBrowseSoftware && <Link to={registry ? '/software?view=installations&product=' + registry.product_id
              : softwareLookup(item.name, item.vendor)}>Find on all assets</Link>}
            {!!registry?.groups.length && <span className="registry-chips">{registry.groups.map((group) =>
              <Link key={group.id} to={'/software?group=' + group.id + '&detail=overview'}>
                <span className="registry-dot" style={{ backgroundColor: group.color }} />{group.name}
              </Link>)}</span>}
            {registry?.last_successful_inventory && <span>Last successful inventory · {fmt(registry.last_successful_inventory)}</span>}
            {item.other_software_reason && <span>{item.other_software_reason}</span>}
            {item.ecosystem !== 'windows' && (item.purl || item.source_package || item.package_source) &&
              <span>{item.purl || item.source_package || item.package_source}</span>}
            {item.observation_status === 'STALE' && <span>Last known · not verified in latest scan</span>}
          </div>,
          !item.version || ['unknown', 'installed'].includes(item.version.toLowerCase()) ? <span className="muted">Version unavailable</span> : <>
            <code>{item.version}</code>{item.version_upstream && item.version_upstream !== item.version && <small className="cell-meta">Upstream {item.version_upstream}</small>}
          </>,
          item.vendor, <ObservationSources item={item} sources={sourcesFor(item)} />, item.architecture, item.installation_date,
          item.installed_size_bytes != null ? (item.installed_size_bytes / (1024 ** 2)).toLocaleString(undefined, { maximumFractionDigits: 2 }) + ' MiB' : null,
          fmt(item.last_seen),
        ];
      })}
      empty={software.length ? "No matching software" : empty || "No software recorded"} />
    <Pagination offset={offset} limit={PAGE} total={filtered.length} onPage={setOffset} />
  </>;
}
