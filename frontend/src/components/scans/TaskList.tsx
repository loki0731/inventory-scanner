import { useEffect, useState } from 'react';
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
  const [tasks, setTasks] = useState<ScanTask[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState('');
  const [edit, setEdit] = useState<ScanTask>();

  useEffect(() => {
    let current = true;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const response = await api<{ items: ScanTask[]; total: number }>(`/scan-tasks?limit=${LIMIT}&offset=${offset}`);
        if (current) { setTasks(response.items); setTotal(response.total); setError(''); }
      } catch (e) {
        if (current) setError((e as Error).message);
      } finally {
        if (current) timer = setTimeout(load, 2000);
      }
    }
    void load();
    return () => { current = false; clearTimeout(timer); };
  }, [offset, refresh]);

  const selected = tasks.find((task) => task.id === selectedId);
  return <>
    {error && <div className="alert error" role="alert">{error}</div>}
    <div className="table-wrap workspace-table">
      <table className="compact-table">
        <thead><tr><th>Task</th><th>Latest run</th><th>Results</th><th aria-label="Actions" /></tr></thead>
        <tbody>
          {tasks.map((task) => (
            <tr key={task.id} className={task.id === selectedId ? 'recent-run' : undefined}>
              <td><button className="table-link" aria-expanded={task.id === selectedId}
                onClick={() => onSelect(task.id === selectedId ? undefined : task.id)}>{task.name}</button></td>
              <td>{fmt(task.latest_run?.created_at)}</td>
              <td>{task.latest_run ? <RunTotals counts={task.latest_run.counts} /> : '—'}</td>
              <td><button className="quiet-action" onClick={() => setEdit(task)}>Edit</button></td>
            </tr>
          ))}
          {!tasks.length && <tr><td colSpan={4}><Empty text="No scan tasks" /></td></tr>}
        </tbody>
      </table>
    </div>
    <Pagination offset={offset} limit={LIMIT} total={total} onPage={(value) => { setOffset(value); onSelect(undefined); }} />
    {selected && <TaskDetails key={selected.id} task={selected} onEdit={() => setEdit(selected)} onRerun={onChange} />}
    {edit && <TaskEditor task={edit} onClose={() => setEdit(undefined)} onSaved={() => { setEdit(undefined); onChange(); }} />}
  </>;
}
