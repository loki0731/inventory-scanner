import { useEffect, useState } from 'react';
import { useAccess } from '../../auth/access';
import { api, downloadRunLog } from '../../api/client';
import { ConnectionCheck, ScanTargetResult, ScanTask, ScanTaskRun } from '../../types';
import { fmt, formatSchedule, formatStatus, isCollectedScan, statusClass } from '../../utils/format';
import { ConnectionResults, hasSuccessfulConnection } from './ConnectionResults';
import { Empty } from '../common/Empty';
import { Pagination } from '../common/Pagination';
import { sortRows, useTableSort } from '../common/SortHeading';

const PAGE_SIZE = 25;
const MAX_CHECK_TARGETS = 10;

export function RunTotals({ counts }: { counts: Record<string, number> }) {
  const statuses = Object.keys(counts).filter((status) => counts[status] > 0);
  return statuses.length ? <span className="asset-labels">{statuses.map((status) => (
    <span key={status} className={statusClass(status)}>{formatStatus(status)} · {counts[status]}</span>
  ))}</span> : <span className="muted">—</span>;
}

export function TaskDetails({ task, onEdit, onRerun }: {
  task: ScanTask;
  onEdit: () => void;
  onRerun: () => void;
}) {
  const canManage = useAccess('scans:manage');
  const [history, setHistory] = useState<ScanTaskRun[]>([]);
  const [historyOffset, setHistoryOffset] = useState(0);
  const [historyTotal, setHistoryTotal] = useState(0);
  const [selected, setSelected] = useState<number>();
  const [run, setRun] = useState<ScanTaskRun & { targets_results: ScanTargetResult[] }>();
  const [filter, setFilter] = useState('attempted');
  const [offset, setOffset] = useState(0);
  const resultSort = useTableSort<'address' | 'status' | 'count' | 'finished'>(() => setOffset(0));
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);
  const [checkTargets, setCheckTargets] = useState<string[]>([]);
  const [checkCredential, setCheckCredential] = useState('');
  const [checks, setChecks] = useState<ConnectionCheck[]>();
  const [checking, setChecking] = useState(false);
  const latest = task.latest_run;
  const runId = selected;
  const latestCounts = JSON.stringify(latest?.counts);

  useEffect(() => {
    let current = true;
    api<{ items: ScanTaskRun[]; total: number }>(`/scan-tasks/${task.id}/runs?limit=${PAGE_SIZE}&offset=${historyOffset}`)
      .then(({ items, total }) => { if (current) { setHistory(items); setHistoryTotal(total); } })
      .catch((e) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [task.id, latest?.id, latestCounts, historyOffset]);

  useEffect(() => {
    if (!runId) return;
    let current = true;
    let timer: ReturnType<typeof setTimeout>;
    async function load() {
      try {
        const data = await api<ScanTaskRun & { targets_results: ScanTargetResult[] }>(`/scan-tasks/${task.id}/runs/${runId}`);
        if (!current) return;
        setRun(data);
        if (data.targets_results.length && data.targets_results.every(item => item.status === 'SKIPPED')) {
          setFilter(value => value === 'attempted' ? '' : value);
        }
        setHistory(rows => rows.map(row => row.id === data.id ? { ...row, counts: data.counts } : row));
        if (data.counts.QUEUED || data.counts.RUNNING) timer = setTimeout(load, 2000);
      } catch (e) {
        if (current) { setError((e as Error).message); timer = setTimeout(load, 4000); }
      }
    }
    void load();
    return () => { current = false; clearTimeout(timer); };
  }, [task.id, runId]);

  async function rerun() {
    setPending(true);
    setError('');
    try {
      await api(`/scan-tasks/${task.id}/runs`, { method: 'POST' });
      setSelected(undefined);
      setHistoryOffset(0);
      setFilter('attempted');
      setOffset(0);
      onRerun();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending(false);
    }
  }

  async function checkConnections() {
    setChecking(true);
    setChecks(undefined);
    setError('');
    try {
      const result = await api<{ items: ConnectionCheck[] }>(`/scan-tasks/${task.id}/connection-check`, {
        method: 'POST', body: JSON.stringify({ addresses: checkTargets, credential_id: Number(checkCredential) || undefined }),
      });
      setChecks(result.items.filter((item) => hasSuccessfulConnection(item.stages)));
    } catch (error) {
      setError((error as Error).message);
    } finally {
      setChecking(false);
    }
  }

  const currentRun = run?.id === runId ? run : undefined;
  const collectedResults = currentRun?.targets_results ?? [];
  const results = collectedResults.filter((item) => filter === 'attempted' ? item.status !== 'SKIPPED' : !filter || item.status === filter);
  const sortedResults = sortRows(results, resultSort.sort, (item, field) => ({
    address: item.ip_address, status: formatStatus(item.status), count: item.result.software_count,
    finished: item.result.finished_at ? Date.parse(item.result.finished_at) : undefined,
  })[field]);
  const statuses = [...new Set(collectedResults.map((item) => item.status))].sort();
  const pageOffset = Math.min(offset, Math.max(0, Math.floor((results.length - 1) / PAGE_SIZE) * PAGE_SIZE));
  const active = Boolean(latest?.counts.RUNNING || latest?.counts.QUEUED);
  return (
    <section className="task-expanded" aria-label={`Details for ${task.name}`}>
      {error && <div className="alert error" role="alert">{error}</div>}
      <div className="list-toolbar">
        <h3>{task.name}</h3>
        <div className="actions">
          {canManage && <>
            <button onClick={onEdit}>Edit task</button>
            <button className="primary" disabled={pending || active} onClick={rerun}>Run again</button>
          </>}
        </div>
      </div>
      <dl className="task-configuration">
        <dt>Configured targets</dt><dd><code>{task.targets}</code></dd>
        <dt>Platform</dt><dd>{task.platform ? (task.platform === 'windows' ? 'Windows / WinRM' : task.platform === 'network' ? 'Network device / SSH' : 'Linux / SSH') : 'Automatic'}</dd>
        <dt>Profile</dt><dd>{formatStatus(task.profile || 'full_inventory')}</dd>
        <dt>Segment</dt><dd>{task.segment || 'default'}</dd>
        <dt>Weekly schedule</dt><dd>{formatSchedule(task.schedule ?? null)}</dd>
        <dt>Credentials</dt><dd>{task.credential_ids?.length ?? (task.credential_id == null ? 0 : 1)}</dd>
        <dt>Projects</dt><dd>{task.projects.join(', ') || '—'}</dd>
      </dl>
      <div className="list-toolbar"><h3>Run history · {historyTotal}</h3></div>
      {!history.length && !latest && <Empty text="No runs" />}
      {history.map(item => {
        const expanded = item.id === runId;
        return <section key={item.id} className="run-entry">
          <div className="run-header">
            <button type="button" className="run-toggle" aria-expanded={expanded} onClick={() => {
              setSelected(expanded ? undefined : item.id);
              setRun(undefined); setFilter('attempted'); setOffset(0); setCheckTargets([]); setChecks(undefined); setError('');
            }}>
              <span aria-hidden="true">{expanded ? '▾' : '▸'}</span>
              <strong>Run #{item.id}</strong>
              <span className="muted">{fmt(item.created_at)}</span>
              <span>{Object.values(item.counts).reduce((sum, n) => sum + n, 0)} IPs</span>
              <RunTotals counts={item.counts} />
            </button>
            <button type="button" onClick={() => downloadRunLog(task.id, item.id).catch(e => setError(e.message))}>Download run log</button>
          </div>
          {expanded && <>
          {!currentRun && !error && <p role="status">Loading IP results…</p>}
          {canManage && currentRun && (currentRun.counts.QUEUED || currentRun.counts.RUNNING) > 0 && <button type="button"
            onClick={async () => {
              try {
                await api(`/scan-tasks/${task.id}/runs/${runId}/cancel`, { method: 'POST' });
                setRun(await api(`/scan-tasks/${task.id}/runs/${runId}`));
              } catch (reason) { setError((reason as Error).message); }
            }}>Cancel run</button>}
      {currentRun && <>
        <dl className="task-configuration">
          <dt>Run targets</dt><dd><code>{currentRun.targets}</code></dd>

        </dl>
        <div className="list-toolbar">
          <h3>IP results</h3>
          <select aria-label="Filter IP results" value={filter} onChange={(e) => { setFilter(e.target.value); setOffset(0); }}>
            <option value="attempted">Exclude skipped</option>
            <option value="">All results</option>
            {statuses.map((status) =>
              <option key={status} value={status}>{formatStatus(status)}</option>
            )}
          </select>
        </div>
        {canManage && <div className="list-toolbar">
          <button type="button" onClick={checkConnections} disabled={checking || !checkTargets.length}>
            {checking ? 'Checking…' : `Check selected (${checkTargets.length})`}
          </button>
          <select aria-label="Credential for connection check" value={checkCredential} onChange={(event) => setCheckCredential(event.target.value)}>
            <option value="">First task credential</option>
            {task.credential_ids?.map((id) => <option key={id} value={id}>Credential #{id}</option>)}
          </select>
        </div>}
        {canManage && checkTargets.length === MAX_CHECK_TARGETS && <p className="task-selection-limit muted" role="status">
          Up to {MAX_CHECK_TARGETS} addresses per connection check.
        </p>}
        {checks && <ConnectionResults items={checks} />}
        <div className="table-wrap">
          <table className="compact-table">
            <thead><tr>{resultSort.heading('address', 'IP address')}{resultSort.heading('status', 'Status')}
              {resultSort.heading('count', 'Collected')}{resultSort.heading('finished', 'Finished')}</tr></thead>
            <tbody>
              {sortedResults.slice(pageOffset, pageOffset + PAGE_SIZE).map((item) => {
                const attempts = item.result.credential_attempts?.filter((attempt) =>
                  attempt.stages ? hasSuccessfulConnection(attempt.stages) : isCollectedScan(attempt.status)) ?? [];
                const stages = item.result.stage_events ?? [];
                const failedStage = [...stages].reverse().find((step) => step.reason_code && step.stage !== 'task_completion');
                const completion = stages.at(-1);
                return (
                  <tr key={item.ip_address}>
                    <td>
                      {canManage ? <label className="task-address-select">
                        <input type="checkbox" aria-label={`Select ${item.ip_address}`}
                          checked={checkTargets.includes(item.ip_address)}
                          disabled={checking || (checkTargets.length >= MAX_CHECK_TARGETS && !checkTargets.includes(item.ip_address))}
                          onChange={(event) => {
                            const checked = event.currentTarget.checked;
                            setCheckTargets((previous) => checked
                              ? [...previous, item.ip_address] : previous.filter((address) => address !== item.ip_address));
                          }} />
                        <code>{item.ip_address}</code>
                      </label> : <code>{item.ip_address}</code>}
                      {item.result.hostname && item.result.hostname !== item.ip_address && <small className="cell-meta">{item.result.hostname}</small>}
                    </td>
                    <td><span className={statusClass(item.status)}>{formatStatus(item.status)}</span>
                      {(failedStage || item.error) && <small className="cell-meta">
                        {[failedStage?.stage, failedStage?.reason_code || item.error].filter(Boolean).join(' · ')}
                      </small>}
                    </td>
                    <td>{item.result.software_count == null ? '—' : `${item.result.software_count} software items`}</td>
                    <td>{fmt(item.result.finished_at)}
                      {item.result.started_at && <small className="cell-meta">Started {fmt(item.result.started_at)}</small>}
                      {completion && <small className="cell-meta">{completion.duration_ms ?? '—'} ms · attempts {item.result.attempt ?? '—'}</small>}
                      {item.result.worker_id && <small className="cell-meta">{item.result.worker_id}</small>}
                      {attempts.length > 0 && <details>
                        <summary>Diagnostics</summary>
                        {attempts.map((attempt, index) => attempt.stages ? <ConnectionResults key={index}
                          items={[{ ...attempt, ip_address: attempt.ip_address || item.ip_address } as ConnectionCheck]} /> : <small key={index} className="cell-meta">
                            {formatStatus(attempt.status)} {attempt.duration_ms == null ? '' : ' · ' + attempt.duration_ms + ' ms'}
                          </small>)}
                      </details>}
                    </td>
                  </tr>
                );
              })}
              {!results.length && <tr><td colSpan={4}><Empty text="No results for this selection" /></td></tr>}
            </tbody>
          </table>
        </div>
        <Pagination offset={pageOffset} limit={PAGE_SIZE} total={results.length} onPage={setOffset} />
      </>}
          </>}
        </section>;
      })}
      <Pagination offset={historyOffset} limit={PAGE_SIZE} total={historyTotal}
        onPage={value => { setSelected(undefined); setHistoryOffset(value); }} />
    </section>
  );
}
