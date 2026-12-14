import { useEffect, useState } from 'react';
import { api, downloadScanLog } from '../api/client';
import { Asset, Scan } from '../types';
import { useAccess } from '../auth/access';
import { useReload } from '../hooks/useReload';
import { collectedScanStatuses, fmt, duration, formatSchedule, formatStatus, isCollectedScan, statusClass } from '../utils/format';
import { Empty } from '../components/common/Empty';
import { Modal } from '../components/common/Modal';
import { Pagination } from '../components/common/Pagination';
import { TaskEditor } from '../components/scans/TaskEditor';
import { TaskList } from '../components/scans/TaskList';
import { TargetModal } from '../components/scans/TargetModal';

const LIMIT = 25;

export function Scans() {
  const canScan = useAccess('scans:manage');
  const canAssets = useAccess('assets:read');
  const canManageAssets = useAccess('assets:manage') && canScan;
  const [tab, setTab] = useState<'tasks' | 'runs' | 'schedules'>('tasks');
  const [rows, setRows] = useState<Scan[]>([]);
  const [running, setRunning] = useState<Scan[]>([]);
  const [schedules, setSchedules] = useState<Asset[]>([]);
  const [status, setStatus] = useState('');
  const [offset, setOffset] = useState(0);
  const [total, setTotal] = useState(0);
  const [err, setErr] = useState('');
  const [notice, setNotice] = useState('');
  const [selectedTask, setSelectedTask] = useState<number>();
  const [taskListKey, setTaskListKey] = useState(0);
  const [cancelPending, setCancelPending] = useState<number[]>([]);
  const [details, setDetails] = useState<number>();
  const [modal, setModal] = useState<'run' | 'bulk' | 'schedule'>();
  const [editSchedule, setEditSchedule] = useState<Asset>();
  const [reload, bump] = useReload();

  useEffect(() => {
    if (tab === 'tasks') return;
    let disposed = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const params = new URLSearchParams({ limit: String(LIMIT), offset: String(offset) });
    if (tab === 'runs') {
      params.set('status_group', 'collected');
      if (status) params.set('status', status);
    }
    if (tab === 'schedules') params.set('scheduled', 'true');
    const load = async () => {
      try {
        if (tab === 'runs') {
          const [result, active] = await Promise.all([
            api<{ items: Scan[]; total: number }>(`/scans?${params}`),
            api<{ items: Scan[] }>('/scans?status_group=active&limit=25'),
          ]);
          if (disposed) return;
          setRows(result.items.filter((scan) => isCollectedScan(scan.status)));
          setRunning(active.items);
          setTotal(result.total);
        } else {
          const result = await api<{ items: Asset[]; total: number }>(`/assets?${params}`);
          if (disposed) return;
          setSchedules(result.items);
          setTotal(result.total);
          if (!result.items.length && offset) setOffset(Math.max(0, Math.floor((result.total - 1) / LIMIT) * LIMIT));
        }
      } catch (error) {
        if (!disposed) setErr((error as Error).message);
      } finally {
        if (!disposed && tab === 'runs') timer = setTimeout(load, 2000);
      }
    };

    void load();
    return () => { disposed = true; clearTimeout(timer); };
  }, [reload, status, tab, offset]);

  function switchTab(next: 'tasks' | 'runs' | 'schedules') {
    if (next === tab) return;
    setTab(next);
    setOffset(0);
    setTotal(0);
  }

  function showTask(id: number) {
    switchTab('tasks');
    setSelectedTask(id);
    setTaskListKey((key) => key + 1);
    setNotice(`Task #${id} submitted.`);
    bump();
  }

  async function cancel(scanId: number) {
    setCancelPending((previous) => [...previous, scanId]);
    try {
      const updated = await api<Scan>(`/scans/${scanId}/cancel`, { method: 'POST' });
      setRunning((current) => current.flatMap((row) =>
        row.id !== scanId ? [row] : updated.status === 'RUNNING'
          ? [{ ...row, cancel_requested_at: updated.cancel_requested_at }] : [],
      ));
      bump();
    } catch (error) {
      setErr((error as Error).message);
    } finally {
      setCancelPending((previous) => previous.filter((id) => id !== scanId));
    }
  }

  async function removeSchedule(asset: Asset) {
    if (!confirm(`Remove the schedule for ${asset.hostname}?`)) return;
    try {
      await api(`/assets/${asset.id}`, { method: 'PUT', body: JSON.stringify({ schedule: null }) });
      setNotice('Schedule removed.');
      bump();
    } catch (error) {
      setErr((error as Error).message);
    }
  }

  const selectedRun = rows.find((row) => row.id === details);
  return (
    <>
      <div className="page-head">
        <h2>Scan Tasks</h2>
        <div className="actions">
          <button onClick={bump}>Refresh</button>
          {tab !== 'schedules' ? canScan && <>
            {canAssets && <button onClick={() => setModal('run')}>Run asset scan</button>}
            <button className="primary" onClick={() => setModal('bulk')}>New scan task</button>
          </> : canManageAssets && <button className="primary" onClick={() => { setEditSchedule(undefined); setModal('schedule'); }}>Add schedule</button>}
        </div>
      </div>
      {err && <div className="alert error" role="alert">{err} <button onClick={() => setErr('')}>Dismiss</button></div>}
      {notice && <div className="task-notice" role="status">{notice}</div>}
      <section className="panel list-panel">
        <div className="list-toolbar">
          <div className="workspace-switch" aria-label="Task view">
            <button aria-pressed={tab === 'tasks'} onClick={() => switchTab('tasks')}>Tasks</button>
            <button aria-pressed={tab === 'runs'} onClick={() => switchTab('runs')}>Individual runs</button>
            {canAssets && <button aria-pressed={tab === 'schedules'} onClick={() => switchTab('schedules')}>Schedules</button>}
          </div>
          {tab === 'runs' && <button onClick={() => downloadScanLog().catch((e) => setErr(e.message))}>Download scan log</button>}
          {tab === 'runs' && <select aria-label="Filter by status" value={status} onChange={(e) => { setStatus(e.target.value); setOffset(0); }}>
            <option value="">All collected results</option>
            {collectedScanStatuses.map((value) => <option key={value} value={value}>{formatStatus(value)}</option>)}
          </select>}
        </div>
        {tab === 'tasks' ? <TaskList key={taskListKey} refresh={reload} selectedId={selectedTask} onSelect={setSelectedTask} onChange={bump} /> : <>
        {tab === 'runs' && canScan && running.length > 0 && <details className="active-scans">
          <summary>Active scans ({running.length})</summary>
          {running.map((scan) => <div key={scan.id}>
            <span>#{scan.id} · {scan.target_hostname || scan.target_ip || `Asset #${scan.asset_id}`}</span>
            <button disabled={Boolean(scan.cancel_requested_at) || cancelPending.includes(scan.id)}
              onClick={() => cancel(scan.id)}>Cancel</button>
          </div>)}
        </details>}
        <div className="table-wrap workspace-table">
          {tab === 'runs' ? (
            <table className="compact-table">
              <thead><tr><th>Run</th><th>Target</th><th>Status</th><th>Started</th><th>Duration</th><th>Software</th></tr></thead>
              <tbody>
                {rows.map((run) => (
                  <tr key={run.id}>
                    <td><button className="table-link" onClick={() => setDetails(run.id)}>#{run.id}</button></td>
                    <td>{run.target_hostname || run.target_ip || `Asset #${run.asset_id}`}
                      {run.target_hostname && run.target_ip !== run.target_hostname && <small className="cell-meta">{run.target_ip}</small>}
                    </td>
                    <td><span className={statusClass(run.status)}>{formatStatus(run.status)}</span></td>
                    <td>{fmt(run.started_at)}</td><td>{duration(run)}</td><td>{run.software_count}</td>
                  </tr>
                ))}
                {!rows.length && <tr><td colSpan={6}><Empty text="No collected runs" /></td></tr>}
              </tbody>
            </table>
          ) : (
            <table className="compact-table">
              <thead><tr><th>Target</th><th>Projects</th><th>Weekly schedule</th><th>Status</th><th aria-label="Actions" /></tr></thead>
              <tbody>
                {schedules.map((asset) => (
                  <tr key={asset.id}>
                    <td>{asset.hostname}{asset.ip_address !== asset.hostname && <small className="cell-meta">{asset.ip_address}</small>}</td>
                    <td>{asset.projects.join(', ') || '—'}</td>
                    <td>{formatSchedule(asset.schedule)}</td>
                    <td><span className={statusClass(asset.enabled ? 'SUCCESS' : undefined)}>{asset.enabled ? 'Enabled' : 'Paused'}</span></td>
                    <td>{canManageAssets && <div className="compact-actions">
                      <button onClick={() => { setEditSchedule(asset); setModal('schedule'); }}>Edit</button>
                      <button className="danger-text" onClick={() => removeSchedule(asset)}>Remove</button>
                    </div>}</td>
                  </tr>
                ))}
                {!schedules.length && <tr><td colSpan={5}><Empty text="No weekly schedules" /></td></tr>}
              </tbody>
            </table>
          )}
        </div>
        <Pagination offset={offset} limit={LIMIT} total={total} onPage={setOffset} />
        </>}
      </section>
      {modal === 'bulk' && <TaskEditor onClose={() => setModal(undefined)} onSaved={(task) => { setModal(undefined); showTask(task.id); }} />}
      {(modal === 'run' || modal === 'schedule') && <TargetModal mode={modal} asset={modal === 'schedule' ? editSchedule : undefined}
        onClose={() => setModal(undefined)} onSaved={(id) => {
          setModal(undefined);
          if (id !== undefined) showTask(id);
          else { setNotice('Schedule saved.'); bump(); }
        }} />}
      {selectedRun && <Modal title={`Scan #${selectedRun.id}`} onClose={() => setDetails(undefined)}>
        <div className="task-detail">
          <span className={statusClass(selectedRun.status)}>{formatStatus(selectedRun.status)}</span>
          <dl><dt>Started</dt><dd>{fmt(selectedRun.started_at)}</dd>
            <dt>Finished</dt><dd>{fmt(selectedRun.finished_at)}</dd>
            <dt>Collectors succeeded</dt><dd>{selectedRun.collectors_ok}/{selectedRun.collectors_ok + selectedRun.collectors_failed}</dd></dl>

        </div>
      </Modal>}
    </>
  );
}
