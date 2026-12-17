import { Fragment, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../api/client';
import { AuditEvent } from '../types';
import { statusClass } from '../utils/format';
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
const columns = [
  ['occurred_at', 'Time'], ['actor_name', 'Actor'], ['action', 'Action'], ['resource_type', 'Resource'], ['outcome', 'Outcome'],
] as const;
const dateFormat = new Intl.DateTimeFormat('en-US', { dateStyle: 'medium' });
const timeFormat = new Intl.DateTimeFormat('en-US', { timeStyle: 'medium' });

export function Audit() {
  const [values, setValues] = useState<Record<string, string>>({});
  const [applied, setApplied] = useState<Record<string, string>>({});
  const [offset, setOffset] = useState(0);
  const [sort, setSort] = useState('occurred_at');
  const [direction, setDirection] = useState('desc');
  const [expanded, setExpanded] = useState<AuditEvent['id']>();
  const filters = { ...applied, sort, direction };
  const page = useQuery({
    queryKey: ['audit-events', filters, offset],
    queryFn: ({ signal }) => api<{ items: AuditEvent[]; total: number }>('/audit/events?' +
      new URLSearchParams({ ...filters, limit: String(limit), offset: String(offset) }), { signal }),
  });
  const rows = page.data?.items || [];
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
      <div className="table-wrap audit-table-wrap" tabIndex={0} role="region" aria-label="Audit events">
        <table className="audit-table">
          <colgroup><col className="audit-time-col" /><col className="audit-actor-col" /><col className="audit-action-col" />
            <col /><col className="audit-outcome-col" /><col className="audit-details-col" /></colgroup>
          <thead><tr>{columns.map(([key, label]) => <th scope="col" key={key}
            aria-sort={sort === key ? direction === 'asc' ? 'ascending' : 'descending' : undefined}>
            <button type="button" className="audit-sort" onClick={() => {
              setDirection(sort === key && direction === 'desc' ? 'asc' : 'desc');
              setSort(key); setOffset(0);
            }}>{label}<span aria-hidden="true">{sort === key ? direction === 'asc' ? '↑' : '↓' : '↕'}</span></button>
          </th>)}<th scope="col">Event</th></tr></thead>
          <tbody>{rows.map((entry, index) => {
            const open = expanded === entry.id;
            const occurred = new Date(entry.occurred_at);
            const detailsId = `audit-event-${entry.id}`;
            const resource = entry.resource_name || entry.resource_id;
            return <Fragment key={entry.id}>
              <tr className={index % 2 ? 'audit-entry audit-alternate' : 'audit-entry'} data-expanded={open}>
                <td><time className="audit-time" dateTime={entry.occurred_at}>{dateFormat.format(occurred)}
                  <small className="cell-meta">{timeFormat.format(occurred)}</small></time></td>
                <td><strong>{entry.actor_name || 'Unknown'}</strong>
                  {entry.actor_type && entry.actor_type !== 'unknown' && entry.actor_type !== entry.actor_name &&
                    <small className="cell-meta audit-actor-type">{entry.actor_type}</small>}</td>
                <td><strong>{entry.action}</strong>{entry.event_code && <code className="cell-meta">{entry.event_code}</code>}</td>
                <td><strong>{resource || entry.resource_type || '—'}</strong>
                  {resource && entry.resource_type && <small className="cell-meta">{entry.resource_type}</small>}</td>
                <td><span className={statusClass(entry.outcome === 'failure' ? 'failed' : entry.outcome)}>{entry.outcome}</span></td>
                <td><button type="button" className="audit-event-toggle" aria-expanded={open}
                  aria-controls={open ? detailsId : undefined} aria-label={`Details for event #${entry.id}`}
                  onClick={() => setExpanded(open ? undefined : entry.id)}>
                  <span>#{entry.id}</span><span className="audit-chevron" aria-hidden="true" />
                </button></td>
              </tr>
              {open && <tr className="audit-details-row"><td colSpan={6}><div id={detailsId} className="audit-details">
                <dl>
                  <div><dt>Request ID</dt><dd><code>{entry.request_id || '—'}</code></dd></div>
                  <div><dt>Correlation ID</dt><dd><code>{entry.correlation_id || '—'}</code></dd></div>
                  <div><dt>Source IP</dt><dd><code>{entry.source_ip || '—'}</code></dd></div>
                </dl>
                <div className="audit-metadata"><h3>Metadata</h3><pre><code>{JSON.stringify(entry.metadata || {}, null, 2)}</code></pre></div>
              </div></td></tr>}
            </Fragment>;
          })}
          {!rows.length && <tr><td colSpan={6}><Empty text={page.isPending ? 'Loading events…' : 'No matching audit events'} /></td></tr>}
          </tbody>
        </table>
      </div>
      <Pagination offset={offset} limit={limit} total={page.data?.total || 0} onPage={setOffset} />
    </section>
  </>;
}
