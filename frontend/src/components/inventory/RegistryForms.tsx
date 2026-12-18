import { useState } from 'react';
import { useQuery } from '@tanstack/react-query';
import { api, downloadRegistryReport, SoftwareReportFormat } from '../../api/client';
import { Modal } from '../common/Modal';
import { Loader } from '../common/Loader';
import { allColumns, defaultColumns, Group, labels, operators, Page, Rule, Selection, View, viewLabels, groupFilters, valueText } from './registry';

export function RuleEditor({ rules, fields, onChange, exclusions = false }: {
  rules: Rule[]; fields: string[]; onChange: (rules: Rule[]) => void; exclusions?: boolean;
}) {
  const update = (index: number, patch: Partial<Rule>) => onChange(rules.map((rule, i) => i === index ? { ...rule, ...patch } : rule));
  return <div className="registry-rules">
    {rules.map((rule, index) => {
      const comparable = ['version', 'last_successful_inventory', 'detected_at'].includes(rule.field);
      const allowed = Object.keys(operators).filter((op) =>
        rule.field === 'subnet' ? ['equals', 'not_equals'].includes(op) : comparable || !['lt', 'lte', 'gt', 'gte'].includes(op));
      return <div className="registry-rule" key={index}>
        <select aria-label={'Filter field ' + (index + 1)} value={rule.field} onChange={(e) =>
          update(index, { field: e.target.value, operator: e.target.value === 'subnet' ? 'equals' : 'contains', values: [] })}>
          {fields.map((field) => <option key={field} value={field}>{field === 'name' && exclusions ? 'Normalized software name' : labels[field]}</option>)}
        </select>
        <select aria-label={'Operator ' + (index + 1)} value={rule.operator} onChange={(e) => update(index, { operator: e.target.value })}>
          {allowed.map((op) => <option key={op} value={op}>{operators[op]}</option>)}
        </select>
        {!['empty', 'not_empty'].includes(rule.operator) && <textarea rows={1}
          aria-label={'Values ' + (index + 1)} required placeholder="One value per line" value={rule.values.join('\n')}
          onChange={(e) => update(index, { values: e.target.value.split('\n') })} />}
        {exclusions && <label><input type="checkbox" checked={rule.exclude}
          onChange={(e) => update(index, { exclude: e.target.checked })} /> Exclude</label>}
        <button type="button" aria-label={'Remove rule ' + (index + 1)} onClick={() => onChange(rules.filter((_, i) => i !== index))}>×</button>
      </div>;
    })}
    <button type="button" disabled={rules.length >= 40} onClick={() =>
      onChange([...rules, { field: fields[0], operator: 'contains', values: [], exclude: false }])}>Add rule</button>
  </div>;
}

export function cleanRules(rules: Rule[]): Rule[] {
  return rules.map((rule) => ({ ...rule, values: rule.values.map((value) => value.trim()).filter(Boolean) }));
}

function MemberPicker({ view, selected, onChange }: { view: 'products' | 'vendors'; selected: string[]; onChange: (ids: string[]) => void }) {
  const [query, setQuery] = useState('');
  const [offset, setOffset] = useState(0);
  const items = useQuery({ queryKey: ['software-picker', view, query, offset],
    queryFn: () => api<Page>('/software/' + view + '?' + new URLSearchParams({ q: query, limit: '15', offset: String(offset) })) });
  const selectedItems = useQuery({ queryKey: ['software-picker-selected', view, selected], enabled: !!selected.length,
    queryFn: () => api<Page>('/software/query', { method: 'POST', body: JSON.stringify({ view, selected, limit: 250 }) }) });
  return <div className="registry-picker">
    <strong>{view === 'products' ? 'Products' : 'Vendors'} · {selected.length} selected</strong>
    <input type="search" aria-label={'Find ' + view} value={query} placeholder={'Search ' + view} onChange={(e) => { setQuery(e.target.value); setOffset(0); }} />
    {selectedItems.data && <div className="registry-chips">{selectedItems.data.items.map((row) =>
      <button type="button" key={row.id} onClick={() => onChange(selected.filter((id) => id !== row.id))}>
        {valueText(row.name || row.vendor)} ×</button>)}</div>}
    {items.isPending && <Loader />}
    {items.error && <div className="alert error">{items.error.message}</div>}
    {items.data?.items.map((row) =>
      <label key={row.id}><input type="checkbox" checked={selected.includes(row.id)}
        onChange={(e) => onChange(e.target.checked ? [...selected, row.id] : selected.filter((id) => id !== row.id))} />
        {valueText(row.name || row.vendor)}{row.name && row.vendor ? ' · ' + row.vendor : ''}</label>)}
    {items.data?.total === 0 && <span className="muted">No matching entries</span>}
    {!!items.data && items.data.total > 15 && <div className="page-controls">
      <button type="button" disabled={!offset} onClick={() => setOffset(offset - 15)}>Previous</button>
      <button type="button" disabled={offset + 15 >= items.data.total} onClick={() => setOffset(offset + 15)}>Next</button>
    </div>}
  </div>;
}

export function GroupEditor({ group, copy, onClose, onSaved }: {
  group?: Group; copy?: boolean; onClose: () => void; onSaved: (group: Group) => void;
}) {
  const [name, setName] = useState((group?.name || '') + (copy ? ' (copy)' : ''));
  const [description, setDescription] = useState(group?.description || '');
  const [color, setColor] = useState(group?.color || '#64748b');
  const [assetLabel, setAssetLabel] = useState(group?.definition.asset_label ?? false);
  const [type, setType] = useState(group?.definition.type || 'static');
  const [products, setProducts] = useState(group?.definition.products || []);
  const [vendors, setVendors] = useState(group?.definition.vendors || []);
  const [rules, setRules] = useState(group?.definition.rules || []);
  const [logic, setLogic] = useState(group?.definition.logic || 'AND');
  const [preview, setPreview] = useState<Page>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  async function submit(previewOnly = false) {
    setBusy(true); setError(''); setPreview(undefined);
    try {
      const body = JSON.stringify({ name: name.trim() || (previewOnly ? 'Preview' : ''), description, color,
        type, products, vendors, rules: type === 'dynamic' ? cleanRules(rules) : [], logic, asset_label: assetLabel });
      if (previewOnly) {
        setPreview(await api<Page>('/software/groups/preview', { method: 'POST', body }));
      } else {
        const editing = group && !copy;
        onSaved(await api<Group>(editing ? '/software/groups/' + group.id : '/software/groups',
          { method: editing ? 'PATCH' : 'POST', body }));
      }
    } catch (reason) { setError(String((reason as Error).message)); }
    finally { setBusy(false); }
  }
  return <Modal title={copy ? 'Copy software group' : group ? 'Edit software group' : 'Create software group'} onClose={onClose} wide>
    <form className="registry-modal-form" onSubmit={(e) => { e.preventDefault(); void submit(); }}>
      <div className="registry-inline">
        <label>Name <input required maxLength={150} value={name} onChange={(e) => setName(e.target.value)} /></label>
        <label>Color <input type="color" value={color} onChange={(e) => setColor(e.target.value)} /></label>
        <label>Type <select value={type} onChange={(e) => setType(e.target.value as typeof type)}>
          <option value="static">Static</option><option value="dynamic">Dynamic</option></select></label>
      </div>
      <label>Description <textarea rows={2} maxLength={4000} value={description} onChange={(e) => setDescription(e.target.value)} /></label>
      <label className="registry-checkbox">
        <input type="checkbox" checked={assetLabel} onChange={(e) => setAssetLabel(e.target.checked)} />
        Show as asset label
      </label>
      <div className="registry-pickers">
        <MemberPicker view="products" selected={products} onChange={setProducts} />
        <MemberPicker view="vendors" selected={vendors} onChange={setVendors} />
      </div>
      {type === 'dynamic' && <>
        <label>Match <select value={logic} onChange={(e) => setLogic(e.target.value as typeof logic)}>
          <option value="AND">All rules (AND)</option><option value="OR">Any rule (OR)</option></select></label>
        <RuleEditor rules={rules} fields={groupFilters} onChange={setRules} exclusions />
      </>}
      {error && <div className="alert error" role="alert">{error}</div>}
      {preview && <section aria-label="Rule preview">
        <strong>{preview.statistics.installations} installations · {preview.statistics.assets} assets · {preview.statistics.products} products</strong>
        <ul>{preview.items.map((row) => <li key={row.id}>{valueText(row.hostname)} · {valueText(row.name)} · {valueText(row.version)}</li>)}</ul>
      </section>}
      <div className="registry-inline">
        <button type="button" disabled={busy} onClick={() => void submit(true)}>Preview</button>
        <button className="btn-primary" disabled={busy} type="submit">{busy ? 'Working…' : 'Save group'}</button>
      </div>
    </form>
  </Modal>;
}

type Alias = { kind: 'product' | 'vendor'; original: string; normalized: string };

export function AliasEditor({ onClose, onSaved }: { onClose: () => void; onSaved: () => void }) {
  const [entry, setEntry] = useState<Alias>({ kind: 'product', original: '', normalized: '' });
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const list = useQuery({ queryKey: ['software-aliases'], queryFn: () => api<Alias[]>('/software/aliases') });
  async function mutate(remove?: Alias) {
    setBusy(true); setError('');
    try {
      if (remove) {
        await api('/software/aliases?' + new URLSearchParams({ kind: remove.kind, original: remove.original }), { method: 'DELETE' });
      } else {
        await api('/software/aliases', { method: 'PUT', body: JSON.stringify(entry) });
        setEntry({ ...entry, original: '', normalized: '' });
      }
      await list.refetch();
      onSaved();
    } catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  }
  return <Modal title="Normalization aliases" onClose={onClose} wide>
    <form className="registry-modal-form" onSubmit={(e) => { e.preventDefault(); void mutate(); }}>
      <div className="registry-inline">
        <label>Type <select value={entry.kind} onChange={(e) => setEntry({ ...entry, kind: e.target.value as Alias['kind'] })}>
          <option value="product">Product</option><option value="vendor">Vendor</option></select></label>
        <label>Current name <input required maxLength={512} value={entry.original}
          onChange={(e) => setEntry({ ...entry, original: e.target.value })} /></label>
        <label>Normalized name <input required maxLength={512} value={entry.normalized}
          onChange={(e) => setEntry({ ...entry, normalized: e.target.value })} /></label>
        <button className="btn-primary" disabled={busy}>Save alias</button>
      </div>
      {(error || list.error) && <div className="alert error">{error || list.error?.message}</div>}
      {list.isPending && <Loader />}
      {list.data?.map((row) => <div className="registry-inline" key={row.kind + ':' + row.original}>
        <span>{row.kind} · {row.original} → {row.normalized}</span>
        <button type="button" onClick={() => setEntry(row)}>Edit</button>
        <button type="button" disabled={busy} onClick={() => void mutate(row)}>Remove</button>
      </div>)}
    </form>
  </Modal>;
}

export function ColumnOptions({ available, columns, onChange }: {
  available: string[]; columns: string[]; onChange: (next: string[]) => void;
}) {
  function move(index: number, delta: number) {
    const next = [...columns];
    [next[index], next[index + delta]] = [next[index + delta], next[index]];
    onChange(next);
  }
  return <div className="registry-columns">
    {[...columns, ...available.filter((key) => !columns.includes(key))].map((key) => {
      const index = columns.indexOf(key);
      return <div key={key}>
        <label className="registry-checkbox"><input type="checkbox" checked={index >= 0}
          disabled={index >= 0 && columns.length === 1} onChange={(e) =>
          onChange(e.target.checked ? [...columns, key] : columns.filter((item) => item !== key))} /> {labels[key]}</label>
        {index >= 0 && <>
          <button type="button" aria-label={'Move ' + labels[key] + ' up'} disabled={index === 0} onClick={() => move(index, -1)}>↑</button>
          <button type="button" aria-label={'Move ' + labels[key] + ' down'} disabled={index === columns.length - 1} onClick={() => move(index, 1)}>↓</button>
        </>}
      </div>;
    })}
  </div>;
}

export function RegistryExport({ selection, onClose }: { selection: Selection; onClose: () => void }) {
  const [format, setFormat] = useState<SoftwareReportFormat>('xlsx');
  const [view, setView] = useState(selection.view);
  const scope = 'selected';
  const options = (mode: View) => ['number', ...allColumns[mode].filter((key) => key !== 'groups')];
  const initial = (mode: View) => mode === 'installations'
    ? ['number', 'ip', 'hostname', 'os', 'project', 'vendor', 'name', 'version', 'last_successful_inventory']
    : defaultColumns[mode].filter((key) => key !== 'groups');
  const [columns, setColumns] = useState(initial(view));
  const [sections, setSections] = useState<View[]>(view === 'changes' ? [] : ['assets', 'products', 'versions']);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [done, setDone] = useState(false);
  async function download() {
    setBusy(true); setError(''); setDone(false);
    try { await downloadRegistryReport({ format, selection, scope, columns, view, sections }); setDone(true); }
    catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  }
  return <Modal title="Export software inventory" onClose={onClose} wide>
    <form className="registry-modal-form" onSubmit={(e) => { e.preventDefault(); void download(); }}>
      <div className="registry-inline">
        <label>Format <select value={format} onChange={(e) => setFormat(e.target.value as SoftwareReportFormat)}>
          <option value="xlsx">Excel (.xlsx)</option><option value="docx">Word (.docx)</option><option value="pdf">PDF (.pdf)</option>
        </select></label>
        <span>Selected records ({selection.selected?.length})</span>
        <label>Main table <select value={view} onChange={(e) => { const mode = e.target.value as View; setView(mode); setColumns(initial(mode)); }}>
          {(selection.view === 'changes' ? ['changes'] as View[] : ['installations', 'assets', 'products', 'versions', 'vendors'] as View[])
            .map((mode) => <option value={mode} key={mode}>{viewLabels[mode]}</option>)}
        </select></label>
      </div>
      <strong>Columns in report order</strong>
      <ColumnOptions available={options(view)} columns={columns} onChange={setColumns} />
      {view !== 'changes' && <div className="registry-inline">
        <strong>Additional tables</strong>
        {(['installations', 'assets', 'products', 'versions'] as View[]).filter((mode) => mode !== view).map((mode) =>
          <label className="registry-checkbox" key={mode}><input type="checkbox" checked={sections.includes(mode)} onChange={(e) =>
            setSections(e.target.checked ? [...sections, mode] : sections.filter((item) => item !== mode))} /> {viewLabels[mode]}</label>)}
      </div>}
      <div className="registry-dialog-actions">
        {error && <div className="alert error" role="alert">{error}</div>}
        {done && <div role="status">Report downloaded.</div>}
        <button type="submit" className="btn-primary" disabled={busy}>{busy ? 'Generating report…' : 'Download report'}</button>
      </div>
    </form>
  </Modal>;
}
