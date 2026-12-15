import { BulkDelete, ItemSelection, PageSelection, useRowSelection } from '../common/BulkDelete';
import { useEffect, useState } from 'react';
import { useAccess } from '../../auth/access';
import { api } from '../../api/client';
import { ScanTask } from '../../types';
import { fmt } from '../../utils/format';
import { Empty } from '../common/Empty';
import { Pagination } from '../common/Pagination';
import { RunTotals, TaskDetails } from './TaskDetails';
import { TaskEditor } from './TaskEditor';

const LIMIT = 25;

export function TaskList({ refresh, selectedId, onSelect, onChange }: {
  refresh: number;
  selectedId?: number;
  onSelect: (id?: number) => void;
  onChange: () => void;
}) {
  const canManage = useAccess('scans:manage');
  const [tasks, setTasks] = useState<ScanTask[]>([]);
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
        const response = await api<{ items: ScanTask[]; total: number }>(`/scan-tasks?limit=${LIMIT}&offset=${offset}`);
        if (current) {
          if (!response.items.length && offset) {
            setOffset(Math.max(0, Math.floor((response.total - 1) / LIMIT) * LIMIT));
          }
          setTasks(response.items); setTotal(response.total); setError('');
        }
      } catch (e) {
        if (current) setError((e as Error).message);
      } finally {
        if (current) timer = setTimeout(load, 2000);
      }
    }
    void load();
    return () => { current = false; clearTimeout(timer); };
  }, [offset, refresh]);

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
          <th>Task</th><th>Latest collected run</th><th>Results</th><th aria-label="Actions" /></tr></thead>
        <tbody>
          {tasks.map((task) => (
            <tr key={task.id} className={task.id === selectedId ? 'recent-run' : undefined}>
              {canManage && <td className="bulk-select-cell">
                <ItemSelection item={{ id: task.id, label: task.name }} selection={selection} />
              </td>}
              <td><button className="table-link" aria-expanded={task.id === selectedId}
                onClick={() => onSelect(task.id === selectedId ? undefined : task.id)}>{task.name}</button></td>
              <td>{fmt(task.latest_collected_run?.created_at)}</td>
              <td>{task.latest_collected_run ? <RunTotals counts={task.latest_collected_run.counts} /> : '—'}</td>
              <td>{canManage && <div className="compact-actions">
                <button className="quiet-action" onClick={() => setEdit(task)}>Edit</button>
                <button className="quiet-action danger-text" disabled={deleting !== undefined} onClick={() => remove(task)}>Delete</button>
              </div>}</td>
            </tr>
          ))}
          {!tasks.length && <tr><td colSpan={canManage ? 5 : 4}><Empty text="No scan tasks" /></td></tr>}
        </tbody>
      </table>
    </div>
    <Pagination offset={offset} limit={LIMIT} total={total} onPage={(value) => { setOffset(value); onSelect(undefined); }} />
    {selected && <TaskDetails key={selected.id} task={selected} onEdit={() => setEdit(selected)} onRerun={onChange} />}
    {edit && <TaskEditor task={edit} onClose={() => setEdit(undefined)} onSaved={() => { setEdit(undefined); onChange(); }} />}
  </>;
}
