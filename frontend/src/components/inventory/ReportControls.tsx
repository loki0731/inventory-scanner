import { useEffect, useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api } from '../../api/client';
import { categories, Choice, Column, emptyGroup, FieldInfo, FilterNode, Group, operators, REPORT_API } from './reportBuilder';

export function ReportChoices({ label, kind, choices, onChange, vendors = [] }: {
  label: string; kind: string; choices: Choice[]; onChange: (value: Choice[]) => void; vendors?: string[];
}) {
  const [query, setQuery] = useState('');
  const [search, setSearch] = useState('');
  const [offset, setOffset] = useState(0);
  useEffect(() => {
    const timer = setTimeout(() => { setSearch(query); setOffset(0); }, 200);
    return () => clearTimeout(timer);
  }, [query]);
  const params = new URLSearchParams({ q: search, offset: String(offset) });
  vendors.forEach((value) => params.append('vendor', value));
  const result = useQuery({ queryKey: ['report-choices', kind, params.toString()],
    queryFn: ({ signal }) => api<{ items: Choice[]; next_offset: number | null }>(
      REPORT_API + '/options/' + kind + '?' + params, { signal }) });
  return <details className="report-choice">
    <summary>{label}{choices.length ? ' (' + choices.length + ')' : ''}</summary>
    {choices.length > 0 && <div className="report-choice-tags">{choices.map((choice) =>
      <button key={choice.value} type="button" onClick={() => onChange(choices.filter((item) => item.value !== choice.value))}
        aria-label={'Remove ' + choice.label}>{choice.label} ×</button>)}</div>}
    <input type="search" aria-label={'Search ' + label} placeholder={'Search ' + label.toLowerCase()}
      value={query} onChange={(event) => setQuery(event.target.value)} />
    {result.isFetching && <span role="status">Loading…</span>}
    {result.error && <div role="alert">{result.error.message}</div>}
    {result.data?.items.length === 0 && <span className="muted">No matches</span>}
    <div className="report-choice-list">{result.data?.items.map((choice) => {
      const checked = choices.some((entry) => entry.value === choice.value);
      return <label className="check" key={choice.value}>
        <input type="checkbox" checked={checked} onChange={() => onChange(
          checked ? choices.filter((item) => item.value !== choice.value) : [...choices, choice])} />
        {choice.label}{choice.vendor ? ' · ' + choice.vendor : ''}
      </label>;
    })}</div>
    {(offset > 0 || result.data?.next_offset != null) && <div className="actions">
      <button type="button" disabled={!offset} onClick={() => setOffset(Math.max(0, offset - 25))}>Previous</button>
      <button type="button" disabled={result.data?.next_offset == null}
        onClick={() => setOffset(result.data?.next_offset ?? offset)}>Next</button>
    </div>}
  </details>;
}

export function FieldSelect({ ids, fields, label, value, onChange, empty }: {
  ids: string[]; fields: Record<string, FieldInfo>; label: string; value: string;
  onChange: (value: string) => void; empty?: string;
}) {
  const groups = [...new Set(ids.map((id) => fields[id].category))];
  return <select aria-label={label} value={value} onChange={(event) => onChange(event.target.value)}>
    {empty && <option value="">{empty}</option>}
    {groups.map((category) => <optgroup key={category} label={categories[category]}>
      {ids.filter((id) => fields[id].category === category).map((id) =>
        <option key={id} value={id}>{fields[id].label}</option>)}
    </optgroup>)}
  </select>;
}

export function QueryGroup({ group, ids, fields, onChange, depth = 0, related = false }: {
  group: Group; ids: string[]; fields: Record<string, FieldInfo>; onChange: (group: Group) => void;
  depth?: number; related?: boolean;
}) {
  const first = ids[0];
  const change = (index: number, node: FilterNode) => onChange({ ...group,
    conditions: group.conditions.map((entry, i) => i === index ? node : entry) });
  const append = (node: FilterNode) => onChange({ ...group, conditions: [...group.conditions, node] });
  const softwareIds = ids.filter((id) => fields[id].category === 'software');
  return <div className={depth ? 'report-query-nested' : 'report-query'}>
    <div className="report-query-toolbar">
      <label className="check">Match
        <select aria-label="Group operator" value={group.operator}
          onChange={(event) => onChange({ ...group, operator: event.target.value as Group['operator'] })}>
          <option value="AND">All (AND)</option><option value="OR">Any (OR)</option><option value="NOT">Exclude matching all (NOT)</option>
        </select>
      </label>
      <button type="button" disabled={!first} onClick={() => append({
        kind: 'condition', field: first, operator: fields[first].operators[0], value: '',
      })}>Add condition</button>
      {depth < 5 && <button type="button" onClick={() => append(emptyGroup())}>Add group</button>}
      {!related && depth < 5 && softwareIds.length > 0 && <>
        <button type="button" onClick={() => append({ kind: 'software_exists', conditions: emptyGroup() })}>Has software</button>
        <button type="button" onClick={() => append({ kind: 'software_absent', conditions: emptyGroup() })}>Lacks software</button>
      </>}
    </div>
    {group.conditions.map((node, index) => <div key={index} className="report-query-item">
      {node.kind === 'condition' ? (() => {
        const field = fields[node.field];
        const multi = ['in', 'not_in', 'between', 'in_subnet'].includes(node.operator);
        return <div className="report-query-condition">
          <FieldSelect ids={ids} fields={fields} label="Condition field" value={node.field} onChange={(id) =>
            change(index, { ...node, field: id, operator: fields[id].operators[0], value: '' })} />
          <select aria-label="Condition operator" value={node.operator} onChange={(event) =>
            change(index, { ...node, operator: event.target.value, value: '' })}>
            {(field?.operators || []).map((operator) => <option key={operator} value={operator}>{operators[operator]}</option>)}
          </select>
          {!['empty', 'not_empty'].includes(node.operator) && (multi ?
            <textarea rows={2} aria-label="Condition values" placeholder={node.operator === 'between' ? 'Start and end on separate lines' : 'One value per line'}
              value={Array.isArray(node.value) ? node.value.join('\n') : node.value || ''}
              onChange={(event) => change(index, { ...node, value: event.target.value.split('\n') })} />
            : field?.type === 'boolean' ?
              <select aria-label="Condition value" value={node.value || ''} onChange={(event) => change(index, { ...node, value: event.target.value })}>
                <option value="">Choose…</option><option value="true">True</option><option value="false">False</option>
              </select> :
              <input aria-label="Condition value" type={field?.type === 'date' ? 'date' : field?.type === 'number' ? 'number' : 'text'}
                value={node.value || ''} onChange={(event) => change(index, { ...node, value: event.target.value })} />)}
        </div>;
      })() : node.kind === 'group' ?
        <QueryGroup group={node} ids={ids} fields={fields} depth={depth + 1} related={related} onChange={(value) => change(index, value)} />
        : <>
          <strong>{node.kind === 'software_exists' ? 'Asset has matching software' : 'Asset lacks matching software'}</strong>
          <QueryGroup group={node.conditions} ids={softwareIds} fields={fields} depth={depth + 1} related
            onChange={(value) => change(index, { ...node, conditions: value })} />
        </>}
      <div className="report-node-actions">
        <button type="button" aria-label={'Copy condition ' + (index + 1)} onClick={() => onChange({ ...group,
          conditions: [...group.conditions.slice(0, index + 1), structuredClone(node), ...group.conditions.slice(index + 1)] })}>Copy</button>
        <button type="button" aria-label={'Remove condition ' + (index + 1)}
          onClick={() => onChange({ ...group, conditions: group.conditions.filter((_, i) => i !== index) })}>Remove</button>
      </div>
    </div>)}
  </div>;
}

export function ReportColumns({ fields, ids, defaults, columns, onChange }: {
  fields: Record<string, FieldInfo>; ids: string[]; defaults: string[]; columns: Column[];
  onChange: (columns: Column[]) => void;
}) {
  const [query, setQuery] = useState('');
  const [drag, setDrag] = useState<number>();
  const available = ids.filter((id) => !columns.some((column) => column.field === id)
    && fields[id].label.toLowerCase().includes(query.toLowerCase()));
  function move(from: number, to: number) {
    if (to < 0 || to >= columns.length || to === from) return;
    const updated = [...columns];
    const [item] = updated.splice(from, 1);
    updated.splice(to, 0, item);
    onChange(updated);
  }
  function patch(index: number, data: Partial<Column>) {
    onChange(columns.map((column, i) => i === index ? { ...column, ...data } : column));
  }
  return <div className="report-column-builder">
    <div>
      <h4>Available fields</h4>
      <input type="search" aria-label="Search fields" placeholder="Find a field" value={query} onChange={(event) => setQuery(event.target.value)} />
      <div className="report-available-fields">
        {Object.keys(categories).filter((category) => available.some((id) => fields[id].category === category)).map((category) => {
          const matching = available.filter((id) => fields[id].category === category);
          const all = ids.filter((id) => fields[id].category === category && !columns.some((column) => column.field === id));
          return <details key={category} open>
            <summary>{categories[category]}</summary>
            <div>
            <button type="button" onClick={() => onChange([...columns, ...all.map((field) => ({ field }))])}>Add category</button>
            {matching.map((id) => <button key={id} type="button" onClick={() => onChange([...columns, { field: id }])}>+ {fields[id].label}</button>)}
            </div>
          </details>;
        })}
        {available.length === 0 && <span className="muted">No matching fields</span>}
      </div>
    </div>
    <div>
      <h4>Selected columns ({columns.length})</h4>
      {columns.map((column, index) => <details className="report-column" key={column.field} draggable
        onDragStart={(event) => { setDrag(index); event.dataTransfer.setData('text/plain', column.field); }}
        onDragEnd={() => setDrag(undefined)} onDragOver={(event) => event.preventDefault()}
        onDrop={(event) => { event.preventDefault(); if (drag !== undefined) move(drag, index); setDrag(undefined); }}>
        <summary>{column.label || fields[column.field].label}</summary>
        <div className="report-column-settings">
          <label>Header <input value={column.label || ''} placeholder={fields[column.field].label} maxLength={120}
            onChange={(event) => patch(index, { label: event.target.value || undefined })} /></label>
          <label>Relative width <input type="number" min="0.5" max="5" step="0.1" value={column.width ?? ''}
            placeholder="Default" onChange={(event) => patch(index, { width: event.target.value ? Number(event.target.value) : undefined })} /></label>
          <label>Alignment <select value={column.alignment || 'left'} onChange={(event) => patch(index, { alignment: event.target.value as Column['alignment'] })}>
            <option value="left">Left</option><option value="center">Center</option><option value="right">Right</option>
          </select></label>
          <label>Text wrapping <select value={column.wrap === undefined ? '' : String(column.wrap)}
            onChange={(event) => patch(index, { wrap: event.target.value ? event.target.value === 'true' : undefined })}>
            <option value="">Document default</option><option value="true">Wrap</option><option value="false">Single line</option>
          </select></label>
          <div className="actions">
            <button type="button" aria-label={'Move ' + fields[column.field].label + ' up'} disabled={!index} onClick={() => move(index, index - 1)}>↑</button>
            <button type="button" aria-label={'Move ' + fields[column.field].label + ' down'} disabled={index === columns.length - 1}
              onClick={() => move(index, index + 1)}>↓</button>
            <button type="button" onClick={() => onChange(columns.filter((_, i) => i !== index))}>Remove</button>
          </div>
        </div>
      </details>)}
      <button type="button" onClick={() => onChange(defaults.map((field) => ({ field })))}>Reset columns</button>
    </div>
  </div>;
}
