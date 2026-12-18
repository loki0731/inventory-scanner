import { AssetSoftwareLabel } from '../../types';

export function SoftwareLabels({ labels }: { labels?: AssetSoftwareLabel[] }) {
  if (!labels?.length) return null;
  return <div className="asset-software-labels" aria-label="Software group labels">
    {labels.map((label) => <span className="tag-chip software-label" key={label.id}
      title={label.stale ? 'Last known from earlier inventory' : 'Detected in inventory'}>
      <span className="registry-dot" style={{ backgroundColor: label.color }} />{label.name}
      {label.stale && <small className="muted"> · Last known</small>}
    </span>)}
  </div>;
}
