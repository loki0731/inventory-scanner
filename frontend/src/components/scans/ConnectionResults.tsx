import { ConnectionCheck } from '../../types';
import { formatStatus, statusClass } from '../../utils/format';
import { InventoryTable } from '../inventory/InventoryTable';

export function ConnectionResults({ items }: { items: ConnectionCheck[] }) {
  return <InventoryTable
    headers={['Address', 'Credential', 'Stage', 'Status', 'Duration']}
    rows={items.flatMap((item) => item.stages.map((step) => [
      item.hostname ? `${item.ip_address} · ${item.hostname}` : item.ip_address,
      `#${item.credential_id}`, formatStatus(step.stage),
      <span className={statusClass(step.status)}>{formatStatus(step.status)}</span>,
      step.duration_ms === null ? null : `${step.duration_ms} ms`,
    ]))}
    empty="No connection checks recorded" />;
}
