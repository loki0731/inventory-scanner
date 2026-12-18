import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../api/client';
import { Scan } from '../../types';
import { fmt, formatStatus, statusClass } from '../../utils/format';
import { Loader } from '../common/Loader';
import { Modal } from '../common/Modal';
import { sortParams, useTableSort } from '../common/SortHeading';
import { Pagination } from '../common/Pagination';
import { InventoryTable } from '../inventory/InventoryTable';

const LIMIT = 25;

export function BulkScanResults({ batchId, onClose }: { batchId: number; onClose: () => void }) {
  const [offset, setOffset] = useState(0);
  const { sort, heading } = useTableSort<'target' | 'status' | 'started_at' | 'finished_at'>(() => setOffset(0));
  const params = new URLSearchParams({ batch_id: String(batchId), limit: String(LIMIT), offset: String(offset), ...sortParams(sort) });
  const runs = useQuery({
    queryKey: ['scan-batch', params.toString()],
    queryFn: ({ signal }) => api<{ items: Scan[]; total: number }>(
      `/scans?${params}`, { signal }),
    refetchInterval: 3000,
  });

  return <Modal title={`Multi-host scan #${batchId}`} onClose={onClose} wide>
    {runs.error ? <div className="alert error" role="alert">{runs.error.message}</div> : runs.isPending ? <Loader /> : <>
      <InventoryTable headers={[heading('target', 'Host'), heading('status', 'Status'),
        heading('started_at', 'Started'), heading('finished_at', 'Finished')]} rows={runs.data.items.map((scan) => [
        scan.target_hostname || scan.target_ip || `Asset #${scan.asset_id}`,
        <span className={statusClass(scan.status)}>{formatStatus(scan.status)}</span>,
        fmt(scan.started_at), fmt(scan.finished_at),
      ])} empty="No scans recorded for this task" />
      <Pagination offset={offset} limit={LIMIT} total={runs.data.total} onPage={setOffset} />
    </>}
  </Modal>;
}
