import type { ReactNode } from 'react';
import { Asset } from '../../types';
import { fmt, formatStatus, isCollectedScan, statusClass } from '../../utils/format';
import { Empty } from '../common/Empty';
import { SoftwareLabels } from './SoftwareLabels';
import { ItemSelection, PageSelection, RowSelection } from '../common/BulkDelete';

type Props = {
  rows: Asset[];
  heading: (field: 'hostname' | 'labels' | 'platform' | 'last_scan_at', label: string) => ReactNode;
  selection?: RowSelection;
  onEdit?: (asset: Asset) => void;
  onDelete?: (asset: Asset) => Promise<void>;
  onInventory: (asset: Asset) => void;
};

export function AssetTable({ rows, heading, selection, onEdit, onDelete, onInventory }: Props) {
  return (
    <div className="table-wrap workspace-table">
      <table className="compact-table">
        <thead><tr>
          {selection && <PageSelection items={rows.map((asset) => ({ id: asset.id, label: asset.hostname }))} selection={selection} />}
          {heading('hostname', 'Asset')}{heading('labels', 'Projects / tags')}
          {heading('platform', 'Platform')}{heading('last_scan_at', 'Last inventory')}<th aria-label="Actions" /></tr></thead>
        <tbody>
          {rows.map((asset) => {
            const metadata = [...new Set([asset.ip_address, asset.fqdn].filter((value) => value && value !== asset.hostname))];
            return (
              <tr key={asset.id}>
                {selection && <td className="bulk-select-cell">
                  <ItemSelection item={{ id: asset.id, label: asset.hostname }} selection={selection} />
                </td>}
                <td>
                  <button className="table-link" onClick={() => onInventory(asset)}>{asset.hostname}</button>
                  {metadata.length > 0 && <small className="cell-meta">{metadata.join(' · ')}</small>}
                  <SoftwareLabels labels={asset.software_labels} />
                </td>
                <td>
                  <div className="asset-labels">
                    {asset.projects.map((project) => <span className="project-chip" key={project}>{project}</span>)}
                    {asset.tags.map((tag) => <span className="tag-chip" key={tag}>{tag}</span>)}
                    {!asset.projects.length && !asset.tags.length && <span className="muted">—</span>}
                  </div>
                </td>
                <td>{asset.platform === 'windows' ? 'Windows' : 'Linux'}</td>
                <td>
                  {isCollectedScan(asset.last_scan_status) && <span className={statusClass(asset.last_scan_status ?? undefined)}>{formatStatus(asset.last_scan_status)}</span>}
                  <small className="cell-meta">{fmt(asset.last_scan_at)}</small>
                </td>
                <td>
                  <div className="compact-actions">
                    {onEdit && <button onClick={() => onEdit(asset)}>Edit</button>}
                    {onDelete && <button className="danger-text" onClick={() => onDelete(asset)}>Delete</button>}
                  </div>
                </td>
              </tr>
            );
          })}
          {!rows.length && <tr><td colSpan={selection ? 6 : 5}><Empty text="No matching assets" /></td></tr>}
        </tbody>
      </table>
    </div>
  );
}
