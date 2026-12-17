import { BulkDelete, ItemSelection, PageSelection, useRowSelection } from '../common/BulkDelete';
import { useEffect, useState } from 'react';
import { useAccess } from '../../auth/access';
import { api } from '../../api/client';
import { Asset, ScanTask, ScanWorkspaceEntry } from '../../types';
import { fmt, formatSchedule } from '../../utils/format';
import { Empty } from '../common/Empty';
import { Pagination } from '../common/Pagination';
import { RunTotals, TaskDetails } from './TaskDetails';
import { TaskEditor } from './TaskEditor';

const LIMIT = 25;

export function TaskList({ refresh, selectedId, onSelect, onChange, scheduled, onScan, onBatch, onEditSchedule, onRemoveSchedule }: {
  refresh: number;
  selectedId?: number;
  onSelect: (id?: number) => void;
  onChange: () => void;
  scheduled: boolean;
  onScan: (id: number) => void;
  onBatch: (id: number) => void;
  onEditSchedule?: (asset: Asset) => void;
  onRemoveSchedule?: (asset: Asset) => void;
}) {
  const canManage = useAccess('scans:manage');
  const [entries, setEntries] = useState<ScanWorkspaceEntry[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState('');
  const [deleteError, setDeleteError] = useState('');
  const [deleting, setDeleting] = useState<number>();
  const [edit, setEdit] = useState<ScanTask>();
  const selection = useRowSelection();

  useEffect(() => {
    let current = true;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const response = await api<{ items: ScanWorkspaceEntry[]; total: number }>(
          `/scan-tasks/workspace?limit=${LIMIT}&offset=${offset}&scheduled=${scheduled}`);
        if (current) {
          if (!response.items.length && offset) {
            setOffset(Math.max(0, Math.floor((response.total - 1) / LIMIT) * LIMIT));
          }
          setEntries(response.items); setTotal(response.total); setError('');
        }
      } catch (e) {
        if (current) setError((e as Error).message);
      } finally {
        if (current) timer = setTimeout(load, 2000);
      }
    }
    void load();
    return () => { current = false; clearTimeout(timer); };
  }, [offset, refresh, scheduled]);

  async function remove(task: ScanTask) {
    if (!confirm(`Delete task "${task.name}" and its task reports? Scans still in progress will be cancelled. Credentials and assets will be kept.`)) return;
    setDeleteError('');
    setDeleting(task.id);
    try {
      await api(`/scan-tasks/${task.id}`, { method: 'DELETE' });
      selection.toggle([{ id: task.id, label: task.name }], false);
      if (selectedId === task.id) onSelect(undefined);
      onChange();
    } catch (e) {
      setDeleteError((e as Error).message);
    } finally {
      setDeleting(undefined);
    }
  }

  const tasks = entries.flatMap((entry) => entry.kind === 'task' ? [entry.task] : []);
  const selected = tasks.find((task) => task.id === selectedId);
  return <>
    {deleteError && <div className="alert error" role="alert">{deleteError} <button onClick={() => setDeleteError('')}>Dismiss</button></div>}
    {error && <div className="alert error" role="alert">{error}</div>}
    {canManage && <BulkDelete selection={selection} resource="scan tasks" path={(id) => `/scan-tasks/${id}`}
      consequence="Deleting tasks removes their reports and requests cancellation of their active scans. Assets and credentials are kept."
      onDeleted={(items) => {
        if (items.some(({ id }) => id === selectedId)) onSelect(undefined);
        onChange();
      }} />}
    <div className="table-wrap workspace-table">
      <table className="compact-table">
        <thead><tr>
          {canManage && <PageSelection items={tasks.map((task) => ({ id: task.id, label: task.name }))} selection={selection} />}
          <th>Task</th><th>Type</th><th>Latest run</th><th>Results</th><th aria-label="Actions" /></tr></thead>
        <tbody>
          {entries.map((entry) => {
            const task = entry.kind === 'task' ? entry.task : undefined;
            const asset = entry.kind === 'schedule' ? entry.asset : undefined;
            const schedule = task?.schedule || asset?.schedule;
            const count = Object.values(entry.counts).reduce((total, value) => total + value, 0);
            const type = schedule || (entry.kind === 'scan' && entry.scheduled) ? 'Scheduled'
              : entry.kind === 'bulk' || count > 1 ? 'Multi-host' : task && !task.latest_run ? 'Scan task' : 'Individual';
            return <tr key={`${entry.kind}:${entry.id}`} className={task && task.id === selectedId ? 'recent-run' : undefined}>
              {canManage && <td className="bulk-select-cell">
                {task && <ItemSelection item={{ id: task.id, label: task.name }} selection={selection} />}
              </td>}
              <td>{task ? <button className="table-link" aria-expanded={task.id === selectedId}
                onClick={() => onSelect(task.id === selectedId ? undefined : task.id)}>{entry.name}</button>
                : entry.kind === 'scan' ? <button className="table-link" onClick={() => onScan(entry.id)}>{entry.name}</button>
                : entry.kind === 'bulk' ? <button className="table-link" onClick={() => onBatch(entry.id)}>{entry.name}</button>
                : entry.name}
                {asset && <small className="cell-meta">{asset.ip_address} · {asset.enabled ? 'Enabled' : 'Paused'}</small>}
              </td>
              <td>{type}{schedule && <small className="cell-meta">{formatSchedule(schedule)}</small>}</td>
              <td>{fmt(task ? task.latest_run?.created_at : entry.latest_at)}</td>
              <td>{count ? <RunTotals counts={entry.counts} /> : '—'}</td>
              <td>{canManage && task && <div className="compact-actions">
                <button className="quiet-action" onClick={() => setEdit(task)}>Edit</button>
                <button className="quiet-action danger-text" disabled={deleting !== undefined} onClick={() => remove(task)}>Delete</button>
              </div>}
              {asset && onEditSchedule && onRemoveSchedule && <div className="compact-actions">
                <button onClick={() => onEditSchedule(asset)}>Edit</button>
                <button className="danger-text" onClick={() => onRemoveSchedule(asset)}>Remove</button>
              </div>}</td>
            </tr>;
          })}
          {!entries.length && <tr><td colSpan={canManage ? 6 : 5}><Empty text={scheduled ? 'No scheduled tasks' : 'No scan tasks'} /></td></tr>}
        </tbody>
      </table>
    </div>
    <Pagination offset={offset} limit={LIMIT} total={total} onPage={(value) => { setOffset(value); onSelect(undefined); }} />
    {selected && <TaskDetails key={selected.id} task={selected} onEdit={() => setEdit(selected)} onRerun={onChange} />}
    {edit && <TaskEditor task={edit} onClose={() => setEdit(undefined)} onSaved={() => { setEdit(undefined); onChange(); }} />}
  </>;
}
