import { ConnectionCheck } from '../../types';
import { formatStatus, isCollectedScan, statusClass } from '../../utils/format';
import { InventoryTable } from '../inventory/InventoryTable';

export function hasSuccessfulConnection(stages: ConnectionCheck['stages']) {
  return stages.length > 0 && stages.every((step) => isCollectedScan(step.status));
}

export function ConnectionResults({ items }: { items: ConnectionCheck[] }) {
  return <InventoryTable
    headers={['Address', 'Credential', 'Stage', 'Status', 'Duration']}
    rows={items.filter((item) => hasSuccessfulConnection(item.stages)).flatMap((item) => item.stages.map((step) => [
      item.hostname ? `${item.ip_address} · ${item.hostname}` : item.ip_address,
      `#${item.credential_id}`, formatStatus(step.stage),
      <span className={statusClass(step.status)}>{formatStatus(step.status)}</span>,
      step.duration_ms === null ? null : `${step.duration_ms} ms`,
    ]))}
    empty="No collected connection results" />;
}
