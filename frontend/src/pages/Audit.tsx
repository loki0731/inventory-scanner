import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../api/client';
import { AuditEvent } from '../types';
import { fmt, statusClass } from '../utils/format';
import { Empty } from '../components/common/Empty';
import { Pagination } from '../components/common/Pagination';

const fields = [
  ['since', 'From'], ['until', 'Through'], ['actor', 'Actor'],
  ['action', 'Action'], ['event_code', 'Event code'], ['resource_type', 'Resource type'],
  ['resource', 'Resource name or ID'], ['outcome', 'Outcome'], ['request_id', 'Request ID'],
  ['correlation_id', 'Correlation ID'], ['source_ip', 'Source IP'],
];
const limit = 25;
const actorTypes = ['user', 'system', 'scheduler', 'service', 'unknown'];

export function Audit() {
  const [values, setValues] = useState<Record<string, string>>({});
  const [applied, setApplied] = useState<Record<string, string>>({});
  const [offset, setOffset] = useState(0);
  const [sort, setSort] = useState('occurred_at');
  const [direction, setDirection] = useState('desc');
  const filters = { ...applied, sort, direction };
  const page = useQuery({
    queryKey: ['audit-events', filters, offset],
    queryFn: ({ signal }) => api<{ items: AuditEvent[]; total: number }>('/audit/events?' +
      new URLSearchParams({ ...filters, limit: String(limit), offset: String(offset) }), { signal }),
  });
  const rows = page.data?.items || [];
  const title = ['Time', 'Actor', 'Action', 'Resource', 'Outcome'];
  const keys = ['occurred_at', 'actor_name', 'action', 'resource_type', 'outcome'];
  const setField = (key: string, value: string) => setValues((current) => ({ ...current, [key]: value }));
  const activeFilters = Object.keys(applied).filter((key) => key !== 'q').length;

  return <>
    <div className="page-head">
      <div><h2>Audit Log <em>{page.data?.total ?? '—'}</em></h2></div>
    </div>
    <section className="panel">
      <form className="audit-filters" onSubmit={(event) => {
        event.preventDefault();
        setApplied(Object.fromEntries(Object.entries(values).filter(([, value]) => value.trim()).map(([key, value]) =>
          [key, key === 'since' || key === 'until' ? new Date(value).toISOString() : value.trim()])));
        setOffset(0);
      }}>
        <div className="audit-search">
          <input type="search" aria-label="Search audit events" placeholder="Search audit events" maxLength={255}
            value={values.q || ''} onChange={(event) => setField('q', event.target.value)} />
          <button type="submit" className="primary">Search</button>
          <button type="button" onClick={() => { setValues({}); setApplied({}); setOffset(0); }}>Reset</button>
        </div>
        <details>
          <summary>Filters{activeFilters > 0 && ` (${activeFilters})`}</summary>
          <div className="audit-filter-grid">
            {fields.map(([key, label]) => <label key={key}>{label}<input maxLength={255}
              type={key === 'since' || key === 'until' ? 'datetime-local' : 'text'}
              value={values[key] || ''} onChange={(event) => setField(key, event.target.value)} /></label>)}
            <label>Actor type<select value={values.actor_type || ''} onChange={(event) => setField('actor_type', event.target.value)}>
              <option value="">All actor types</option>
              {actorTypes.map((type) => <option key={type} value={type}>{type}</option>)}
            </select></label>
          </div>
          <button type="submit">Apply filters</button>
        </details>
      </form>
      {page.error && <div className="alert error" role="alert">{page.error.message}</div>}
      <div className="table-wrap">
        <table className="compact-table">
          <thead><tr>{title.map((label, index) => <th key={label} aria-sort={sort === keys[index]
            ? direction === 'asc' ? 'ascending' : 'descending' : 'none'}><button type="button" onClick={() => {
              setDirection(sort === keys[index] && direction === 'desc' ? 'asc' : 'desc');
              setSort(keys[index]); setOffset(0);
            }}>{label}{sort === keys[index] ? direction === 'asc' ? ' ↑' : ' ↓' : ''}</button></th>)}<th>Details</th></tr></thead>
          <tbody>{rows.map((entry) => <tr key={entry.id}>
            <td>{fmt(entry.occurred_at)}</td>
            <td>{entry.actor_name || 'Unknown'}
              {entry.actor_type && entry.actor_type !== 'unknown' && entry.actor_type !== entry.actor_name &&
                <small className="cell-meta">{entry.actor_type}</small>}</td>
            <td>{entry.action}<small className="cell-meta">{entry.event_code}</small></td>
            <td>{entry.resource_type} {entry.resource_name || entry.resource_id || '—'}</td>
            <td><span className={statusClass(entry.outcome)}>{entry.outcome}</span></td>
            <td><details><summary>Event #{entry.id}</summary><dl className="task-configuration">
              <dt>Request ID</dt><dd>{entry.request_id || '—'}</dd>
              <dt>Correlation ID</dt><dd>{entry.correlation_id || '—'}</dd>
              <dt>Source IP</dt><dd>{entry.source_ip || '—'}</dd>
              <dt>Metadata</dt><dd><code>{JSON.stringify(entry.metadata || {})}</code></dd>
            </dl></details></td>
          </tr>)}
          {!rows.length && <tr><td colSpan={6}><Empty text={page.isPending ? 'Loading events…' : 'No matching audit events'} /></td></tr>}
          </tbody>
        </table>
      </div>
      <Pagination offset={offset} limit={limit} total={page.data?.total || 0} onPage={setOffset} />
    </section>
  </>;
}
