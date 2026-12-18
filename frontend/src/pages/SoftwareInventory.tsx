import { BulkDelete, ItemSelection, PageSelection, useRowSelection } from '../components/common/BulkDelete';
import { useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../api/client';
import { useAccess } from '../auth/access';
import { Loader } from '../components/common/Loader';
import { Modal } from '../components/common/Modal';
import { Pagination } from '../components/common/Pagination';
import { SortHeading } from '../components/common/SortHeading';
import { InventoryTable } from '../components/inventory/InventoryTable';
import { AliasEditor, cleanRules, ColumnOptions, GroupEditor, RegistryExport, RuleEditor } from '../components/inventory/RegistryForms';
import { allColumns, defaultColumns, filters, Group, labels, operators, Page, Row, Rule, Selection,
  stringValue, valueText, View, viewLabels, views } from '../components/inventory/registry';
import { fmt } from '../utils/format';

const counts = [['available_assets', 'Total Assets'], ['products', 'Software Products'], ['vendors', 'Vendors'],
  ['installations', 'Installations'], ['groups', 'Software Groups'], ['outdated', 'Outdated Inventory Data']];

function readRules(value: string | null): Rule[] {
  try {
    const list = JSON.parse(value || '[]');
    return Array.isArray(list) ? list.filter((rule) => filters.includes(rule?.field) && rule?.operator in operators
      && Array.isArray(rule?.values) && rule.values.every((entry: unknown) => typeof entry === 'string')) : [];
  } catch { return []; }
}

const columnStorageKey = 'software-registry-columns';

function readColumnSets(): Partial<Record<View, string[]>> {
  try {
    const saved = JSON.parse(localStorage.getItem(columnStorageKey) || '{}');
    const entries = views.flatMap((mode) => {
      const columns: unknown = saved?.[mode];
      if (!Array.isArray(columns)) return [];
      const allowed = [...new Set(columns.filter((key) => allColumns[mode].includes(key)))];
      return allowed.length ? [[mode, allowed]] : [];
    });
    return Object.fromEntries(entries);
  } catch { return {}; }
}

function RuleSummary({ group }: { group: Group }) {
  const { definition } = group;
  return <section className="registry-group-facts">
    <dl><div><dt>Type</dt><dd>{definition.type}</dd></div>
      <div><dt>Created</dt><dd>{fmt(group.created_at)}</dd></div>
      <div><dt>Updated</dt><dd>{fmt(group.updated_at)}</dd></div>
      <div><dt>Manual products</dt><dd>{definition.products.length}</dd></div>
      <div><dt>Manual vendors</dt><dd>{definition.vendors.length}</dd></div>
      <div><dt>Asset label</dt><dd>{definition.asset_label ? 'Enabled' : 'Disabled'}</dd></div></dl>
    {definition.type === 'dynamic' && <>
      <strong>Match {definition.logic === 'AND' ? 'all rules' : 'any rule'}</strong>
      <ul>{definition.rules.map((rule, index) => <li key={index}>
        {rule.exclude ? 'Exclude · ' : ''}{labels[rule.field]} · {operators[rule.operator]} {rule.values.join(', ')}
      </li>)}</ul>
    </>}
  </section>;
}

export function SoftwareInventory() {
  const [params, setParams] = useSearchParams();
  const canManage = useAccess('assets:manage');
  const canReadAssets = useAccess('assets:read');
  const canExport = useAccess('exports:read');
  const client = useQueryClient();
  const rawView = params.get('view') as View;
  const view = views.includes(rawView) ? rawView : 'installations';
  const groupId = Number(params.get('group')) || undefined;
  const productId = params.get('product') || undefined;
  const vendorId = params.get('vendor') || undefined;
  const assetId = Number(params.get('asset')) || undefined;
  const groupMode = params.get('groups') === '1' && !groupId;
  const detail = params.get('detail') || '';
  const groupInfo = groupId && ['overview', 'rules'].includes(detail);
  const scope = !!(groupId || productId || vendorId || assetId);
  const query = params.get('q') || '';
  const [draftQuery, setDraftQuery] = useState(query);
  const encodedRules = params.get('rules');
  const rules = readRules(encodedRules);
  const [draftRules, setDraftRules] = useState<Rule[]>(rules);
  const [filterOpen, setFilterOpen] = useState(false);
  const [draftRemoved, setDraftRemoved] = useState(false);
  const [columnsOpen, setColumnsOpen] = useState(false);
  const [columnSets, setColumnSets] = useState(readColumnSets);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const groupSelection = useRowSelection();
  const [exportOpen, setExportOpen] = useState(false);
  const [aliasesOpen, setAliasesOpen] = useState(false);
  const [editor, setEditor] = useState<{ group?: Group; copy?: boolean }>();
  const [deleteGroup, setDeleteGroup] = useState<Group>();
  const [deleting, setDeleting] = useState(false);
  const [message, setMessage] = useState('');
  const [mutationError, setMutationError] = useState('');
  const offset = Math.max(0, Number(params.get('offset')) || 0);
  const limit = Number(params.get('limit')) || 25;
  const sort = params.get('sort') || '';
  const descending = params.get('desc') === '1';
  const columns = (columnSets[view] || defaultColumns[view]).filter((key) => allColumns[view].includes(key));
  const selection: Selection = {
    view, query, rules, group_id: groupId, product_id: productId, vendor_id: vendorId, asset_id: assetId,
    active_only: params.get('removed') !== '1', sort, descending, offset, limit,
  };
  const page = useQuery({
    queryKey: ['software-registry', 'page', selection, groupMode, groupInfo],
    queryFn: () => api<Page>('/software/query', {
      method: 'POST', body: JSON.stringify(groupMode || groupInfo ? { view: 'installations', limit: 1 } : selection),
    }),
  });
  const groupList = useQuery({
    queryKey: ['software-registry', 'groups', query, offset, limit, sort, descending], enabled: groupMode,
    queryFn: () => api<{ items: Group[]; total: number }>('/software/groups?' + new URLSearchParams({
      q: query, offset: String(offset), limit: String(limit), direction: descending ? 'desc' : 'asc',
      ...(sort ? { sort } : {}),
    })),
  });
  const groupDetail = useQuery({
    queryKey: ['software-registry', 'group', groupId], enabled: !!groupId,
    queryFn: () => api<Group>('/software/groups/' + groupId),
  });
  const entity = useQuery({
    queryKey: ['software-registry', 'detail', productId, vendorId], enabled: !!(productId || vendorId),
    queryFn: () => api<Row>('/software/' + (productId ? 'products/' + productId : 'vendors/' + vendorId)),
  });
  const group = groupDetail.data;
  const scopeName = group?.name || stringValue(entity.data?.name || entity.data?.vendor) || (assetId ? 'Selected asset' : '');
  const stats = page.data?.statistics;
  useEffect(() => { setDraftQuery(query); }, [query]);
  useEffect(() => { setDraftRules(readRules(encodedRules)); }, [encodedRules]);

  function update(patch: Record<string, string | number | undefined>, clearSelection = true) {
    const next = new URLSearchParams(params);
    if (clearSelection) setSelected(new Set());
    for (const [key, value] of Object.entries(patch)) {
      if (value === undefined || value === '') next.delete(key);
      else next.set(key, String(value));
    }
    setParams(next);
  }
  function sortHeading(key: string, label = labels[key]) {
    return <SortHeading key={key} label={label} direction={key === sort ? descending ? 'descending' : 'ascending' : undefined}
      onClick={() => update({ sort: key, desc: key === sort && !descending ? '1' : undefined, offset: undefined }, false)} />;
  }
  function navigateScope(kind: 'product' | 'vendor' | 'group' | 'asset', id: string | number) {
    setSelected(new Set()); setDraftQuery(''); setDraftRules([]);
    setParams({ [kind]: String(id), view: kind === 'product' ? 'versions' : 'installations',
      ...(kind === 'group' ? { detail: 'overview' } : {}) });
  }
  function mode(next: View | 'groups') {
    groupSelection.clear();
    update({ view: next === 'groups' ? 'installations' : next, groups: next === 'groups' ? '1' : undefined,
      offset: undefined, sort: undefined, desc: undefined, detail: undefined, q: undefined, rules: undefined });
    setDraftQuery(''); setDraftRules([]);
  }
  function submitSearch() {
    if (groupMode) groupSelection.clear();
    update({ q: draftQuery.trim(), offset: undefined });
  }
  function applyFilters() {
    const applied = cleanRules(draftRules);
    update({ rules: applied.length ? JSON.stringify(applied) : undefined,
      removed: draftRemoved ? '1' : undefined, offset: undefined });
    setFilterOpen(false);
  }
  function reset() {
    if (groupMode) groupSelection.clear();
    setDraftQuery(''); setDraftRules([]);
    update({ q: undefined, rules: undefined, removed: undefined, offset: undefined, sort: undefined, desc: undefined });
  }
  function setColumns(next: string[]) {
    const saved = { ...columnSets, [view]: next };
    setColumnSets(saved);
    try { localStorage.setItem(columnStorageKey, JSON.stringify(saved)); } catch {
      // The current view still supports column changes when storage is disabled.
    }
  }
  function chooseRows(ids: string[], checked: boolean) {
    setSelected((previous) => {
      const next = new Set(previous);
      for (const id of ids) {
        if (checked && next.size < 10000) next.add(id);
        else if (!checked) next.delete(id);
      }
      return next;
    });
  }
  async function remove() {
    if (!deleteGroup) return;
    setDeleting(true); setMutationError('');
    try {
      await api('/software/groups/' + deleteGroup.id, { method: 'DELETE' });
      groupSelection.toggle([{ id: deleteGroup.id, label: deleteGroup.name }], false);
      await client.invalidateQueries({ queryKey: ['software-registry'] });
      setDeleteGroup(undefined); setMessage('Software group deleted.');
      setParams({ groups: '1' });
    } catch (reason) { setMutationError((reason as Error).message); }
    finally { setDeleting(false); }
  }
  function renderCell(row: Row, key: string) {
    const value = row[key];
    if (key === 'hostname' && row.asset_id && canReadAssets) return <Link to={`/assets/${row.asset_id}/inventory`}>{valueText(value)}</Link>;
    if (key === 'name' && typeof value === 'string' && !productId) {
      const id = view === 'products' ? row.id : stringValue(row.product_id);
      if (id) return <button type="button" className="registry-link" onClick={() => navigateScope('product', id)}>{value}</button>;
    }
    if (key === 'vendor' && typeof value === 'string' && !vendorId) {
      const id = view === 'vendors' ? row.id : stringValue(row.vendor_id);
      if (id) return <button type="button" className="registry-link" onClick={() => navigateScope('vendor', id)}>{value}</button>;
    }
    if (key === 'groups' && Array.isArray(value) && value.length) {
      return <div className="registry-chips">{value.map((item) =>
        <button type="button" key={item.id} onClick={() => navigateScope('group', item.id)}>{item.name}</button>)}</div>;
    }
    if (['detected_at', 'first_seen', 'last_seen', 'last_successful_inventory'].includes(key) && typeof value === 'string') return fmt(value);
    if (key === 'event_type' && typeof value === 'string') return value.replaceAll('_', ' ');
    if (key === 'old_value' || key === 'new_value') return value == null ? null : <details><summary>View value</summary><div>{valueText(value)}</div></details>;
    return valueText(value);
  }

  const items = page.data?.items || [];
  const pageIds = items.map((row) => row.id);
  const mainError = page.error || groupList.error || groupDetail.error || entity.error;
  const shownView = !groupMode && !groupInfo;
  return <section className="registry-page">
    <div className="registry-inline registry-title">
      <h2>Software Inventory</h2>
      <span className="muted">{scope ? scopeName || 'Selected scope' : 'All Assets'}</span>
      {canManage && <button type="button" onClick={() => setAliasesOpen(true)}>Normalization aliases</button>}
      {canExport && <Link className="table-link" to="/reports">Report Builder</Link>}
      {canExport && <Link className="cve-export-link" to="/software/export">CVE Monitor JSON</Link>}
    </div>
    <div className="registry-counts" aria-label="Inventory statistics">
      {counts.map(([key, title]) => <div key={key}><span>{title}</span><strong>{stats?.[key]?.toLocaleString() ?? '—'}</strong></div>)}
    </div>
    <section className="panel registry-panel">
      <div className="tabs">
        {scope ? <>
          <button type="button" onClick={() => { setParams(groupId ? { groups: '1' } : {}); setSelected(new Set()); }}>‹ {groupId ? 'Software Groups' : 'All Assets'}</button>
          {groupId && <button type="button" className={detail === 'overview' ? 'tab-active' : ''} onClick={() => update({ detail: 'overview' })}>Overview</button>}
          {(['installations', 'assets', 'products', 'versions', 'changes'] as View[]).map((item) =>
            <button type="button" key={item} className={!groupInfo && item === view ? 'tab-active' : ''}
              onClick={() => update({ view: item, detail: undefined, offset: undefined, sort: undefined, desc: undefined })}>
              {item === 'installations' ? 'Installations' : item === 'products' ? 'Products' : viewLabels[item]}</button>)}
          {groupId && <button type="button" className={detail === 'rules' ? 'tab-active' : ''} onClick={() => update({ detail: 'rules' })}>Rules</button>}
        </> : [...views, 'groups' as const].map((item) =>
          <button type="button" key={item} className={(groupMode ? item === 'groups' : item === view) ? 'tab-active' : ''}
            onClick={() => mode(item)}>{item === 'groups' ? 'Software Groups' : viewLabels[item]}</button>)}
      </div>
      <div className="registry-body">
        {mainError && <div className="alert error" role="alert">{mainError.message}</div>}
        {message && <div role="status">{message}</div>}
        {mutationError && !deleteGroup && <div className="alert error" role="alert">{mutationError}</div>}
        {group && <div className="registry-inline">
          <h3><span className="registry-dot" style={{ backgroundColor: group.color }} />{group.name}</h3>
          {canManage && <>
            <button type="button" onClick={() => setEditor({ group })}>Edit</button>
            <button type="button" onClick={() => setEditor({ group, copy: true })}>Copy</button>
            <button type="button" onClick={() => setDeleteGroup(group)}>Delete</button>
          </>}
        </div>}
        {groupInfo && group && <>
          {detail === 'overview' && <>
            {group.description && <p>{group.description}</p>}
            <div className="registry-counts">{['installations', 'assets', 'products', 'vendors', 'versions', 'projects'].map((key) =>
              <div key={key}><span>{labels[key]}</span><strong>{group.statistics?.[key]?.toLocaleString() ?? '—'}</strong></div>)}</div>
          </>}
          <RuleSummary group={group} />
        </>}
        {entity.data && productId && <div className="registry-group-facts">
          <h3>{valueText(entity.data.name)}</h3>
          <div className="registry-inline">{['vendor', 'original_names', 'architectures', 'first_seen', 'last_seen', 'versions', 'assets', 'projects'].map((key) =>
            <span key={key}>{labels[key]} · {renderCell(entity.data!, key)}</span>)}</div>
          {renderCell(entity.data, 'groups')}
        </div>}
        {!groupInfo && <form className="list-toolbar registry-toolbar" onSubmit={(e) => { e.preventDefault(); submitSearch(); }}>
          <input type="search" aria-label="Search software inventory" placeholder={groupMode ? 'Search groups' : 'Search software, assets, vendors or versions'}
            maxLength={groupMode ? 150 : 300} value={draftQuery} onChange={(e) => setDraftQuery(e.target.value)} />
          <button type="submit">Search</button>
          <button type="button" onClick={reset}>Reset</button>
          {shownView && <>
            <button type="button" aria-expanded={filterOpen} onClick={() => { setDraftRules(rules); setDraftRemoved(!selection.active_only); setFilterOpen(true); }}>Filters{rules.length ? ' (' + rules.length + ')' : ''}</button>
            <button type="button" aria-expanded={columnsOpen} onClick={() => setColumnsOpen(true)}>Columns</button>
            {canExport && selected.size > 0 && <button type="button" className="btn-primary" onClick={() => setExportOpen(true)}>Export selected</button>}
          </>}
          {groupMode && canManage && <button type="button" className="btn-primary" onClick={() => setEditor({})}>Create group</button>}
        </form>}
        {groupMode && <>
          {groupList.isPending && <Loader />}
          {canManage && <BulkDelete selection={groupSelection} resource="software groups"
            path={(id) => `/software/groups/${id}`} consequence="Deleting groups removes their definitions and rules. Software records are kept."
            onDeleted={async (items) => {
              const remaining = Math.max(0, (groupList.data?.total ?? 0) - items.length);
              if (offset >= remaining) update({ offset: Math.max(0, Math.floor((remaining - 1) / limit) * limit) });
              await client.invalidateQueries({ queryKey: ['software-registry'] });
            }} />}
          {groupList.data && <>
            <InventoryTable headers={[...(canManage ? [<PageSelection key="selection"
              items={groupList.data.items.map((row) => ({ id: row.id, label: row.name }))} selection={groupSelection} />] : []),
              sortHeading('name', 'Group'), sortHeading('description', 'Description'), sortHeading('type', 'Type'), sortHeading('updated_at', 'Updated')]}
              rows={groupList.data.items.map((row) => [
                ...(canManage ? [<ItemSelection item={{ id: row.id, label: row.name }} selection={groupSelection} />] : []),
                <button type="button" className="registry-link" onClick={() => navigateScope('group', row.id)}>
                <span className="registry-dot" style={{ backgroundColor: row.color }} />{row.name}</button>,
                row.description, row.definition.type, fmt(row.updated_at)])} empty="No software groups found" />
            <Pagination offset={offset} limit={limit} total={groupList.data.total}
              onPage={(value) => update({ offset: value }, false)} onLimit={(value) => update({ limit: value, offset: undefined }, false)} />
          </>}
        </>}
        {groupInfo && groupDetail.isPending && <Loader />}
        {shownView && <>
          {page.isPending && <Loader />}
          {page.data && <>
            <div className="registry-inline registry-results">
              <span>{page.data.total.toLocaleString()} results · {stats?.assets.toLocaleString()} unique assets</span>
              {!!selected.size && <button type="button" onClick={() => setSelected(new Set())}>Clear selection ({selected.size})</button>}
            </div>
            <InventoryTable empty="No matching software data"
              headers={[<th key="selection"><input type="checkbox" aria-label="Select this page"
                checked={!!pageIds.length && pageIds.every((id) => selected.has(id))}
                onChange={(e) => chooseRows(pageIds, e.target.checked)} /></th>,
                ...columns.map((key) => sortHeading(key))]}
              rows={items.map((row) => [<input type="checkbox" aria-label={'Select ' + valueText(row.name || row.hostname || row.vendor || row.id)}
                checked={selected.has(row.id)} onChange={(e) => chooseRows([row.id], e.target.checked)} />,
                ...columns.map((key) => renderCell(row, key))])} />
            <Pagination offset={offset} limit={limit} total={page.data.total}
              onPage={(value) => update({ offset: value }, false)} onLimit={(value) => update({ limit: value, offset: undefined }, false)} />
          </>}
        </>}
      </div>
    </section>
    {filterOpen && <Modal title="Filter software inventory" onClose={() => setFilterOpen(false)} wide>
      <form className="registry-modal-form" onSubmit={(e) => { e.preventDefault(); applyFilters(); }}>
        <RuleEditor rules={draftRules} fields={filters.filter((key) => view === 'changes'
          ? !['status', 'freshness', 'last_successful_inventory', 'path'].includes(key) : !['event_type', 'detected_at'].includes(key))}
          onChange={setDraftRules} />
        {view !== 'changes' && <label className="registry-checkbox">
          <input type="checkbox" checked={draftRemoved} onChange={(e) => setDraftRemoved(e.target.checked)} />
          Include removed installations
        </label>}
        <div className="registry-dialog-actions">
          <button type="button" onClick={() => { setDraftRules([]); setDraftRemoved(false); }}>Clear filters</button>
          <button type="submit" className="btn-primary">Apply filters</button>
        </div>
      </form>
    </Modal>}
    {columnsOpen && <Modal title="Table columns" onClose={() => setColumnsOpen(false)} wide>
      <div className="registry-modal-form">
        <ColumnOptions available={allColumns[view]} columns={columns} onChange={setColumns} />
        <div className="registry-dialog-actions">
          <button type="button" onClick={() => setColumns(defaultColumns[view])}>Reset columns</button>
          <button type="button" className="btn-primary" onClick={() => setColumnsOpen(false)}>Done</button>
        </div>
      </div>
    </Modal>}
    {exportOpen && <RegistryExport onClose={() => setExportOpen(false)}
      selection={{ ...selection, view: groupInfo ? 'installations' : view, selected: [...selected] }} />}
    {aliasesOpen && <AliasEditor onClose={() => setAliasesOpen(false)}
      onSaved={() => { setMessage('Normalization aliases updated.'); void client.invalidateQueries({ queryKey: ['software-registry'] }); }} />}
    {editor && <GroupEditor {...editor} onClose={() => setEditor(undefined)} onSaved={(saved) => {
      setEditor(undefined); setMessage('Software group saved.');
      void client.invalidateQueries({ queryKey: ['software-registry'] }); navigateScope('group', saved.id);
    }} />}
    {deleteGroup && <Modal title="Delete software group" onClose={() => setDeleteGroup(undefined)}>
      <div className="registry-modal-form">
        <p>Delete {deleteGroup.name}?</p>
        {mutationError && <div className="alert error" role="alert">{mutationError}</div>}
        <div className="registry-inline"><button type="button" onClick={() => setDeleteGroup(undefined)}>Cancel</button>
          <button type="button" disabled={deleting} onClick={() => void remove()}>{deleting ? 'Deleting…' : 'Delete group'}</button></div>
      </div>
    </Modal>}
  </section>;
}
