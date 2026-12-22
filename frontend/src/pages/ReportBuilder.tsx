import { Fragment, useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api, downloadReportFile, downloadReportPdf, SoftwareReportFormat } from '../api/client';
import { Loader } from '../components/common/Loader';
import { SortHeading } from '../components/common/SortHeading';
import { Pagination } from '../components/common/Pagination';
import { ExportEntry, isExportActive, ReportWorkspace, reportExportsKey } from '../components/inventory/ReportWorkspace';
import { FieldSelect, QueryGroup, ReportChoices, ReportColumns } from '../components/inventory/ReportControls';
import {
  Choice, cleanGroup, Column, Condition, DocumentOptions, emptyGroup, Group, layouts, lines,
  Preview, REPORT_API, ReportConfig, ReportFields, Scope, Sort,
} from '../components/inventory/reportBuilder';

const documentDefaults: DocumentOptions = {
  page_size: 'auto', orientation: 'landscape', font_size: 9, auto_width: false, wrap: true,
  include_row_numbers: false, repeat_table_header: true, cover_page: true,
  include_summary: true, include_filters: false, include_date: false, include_scope: true,
  freeze_header: true, auto_filter: true, page_numbers: true,
};

const pageSize = 25;
const softwareViews = ['software_installations', 'software_catalog', 'software_groups', 'software_changes'];
const scopeLabels: Record<string, string> = {
  all_assets: 'All assets', selected_assets: 'Selected assets', selected_projects: 'Selected projects',
  asset_groups: 'Asset groups', selected_networks: 'Selected networks', current_selection: 'Current asset selection',
};

function cellText(value: unknown) {
  if (value == null) return '—';
  if (typeof value === 'boolean') return value ? 'Yes' : 'No';
  return String(value);
}

export function ReportBuilder() {
  const metadata = useQuery({ queryKey: ['report-builder-fields'], queryFn: ({ signal }) =>
    api<ReportFields>(REPORT_API + '/fields', { signal }) });
  if (metadata.error) return <div className="alert error" role="alert">{metadata.error.message}</div>;
  if (!metadata.data) return <Loader />;
  return <ReportEditor metadata={metadata.data} />;
}

function ReportEditor({ metadata }: { metadata: ReportFields }) {
  const [params] = useSearchParams();
  const queryClient = useQueryClient();
  const [loadedScope, setLoadedScope] = useState<Scope>();
  const [jobId, setJobId] = useState<number>();
  const sourceParam = params.get('source') || '';
  const [source, setSource] = useState(metadata.sources[sourceParam] ? sourceParam : 'software_installations');
  const [auditQuery, setAuditQuery] = useState<Record<string, string> | null>(() => {
    try { return JSON.parse(params.get('audit') || 'null'); } catch { return null; }
  });
  const auditSource = source === 'audit_log';
  const [layout, setLayout] = useState(Object.keys(metadata.sources[source].layouts)[0]);
  const activeSource = metadata.sources[source];
  const activeLayout = activeSource.layouts[layout];
  const [title, setTitle] = useState(auditSource ? 'Audit log' : 'Inventory report');
  const [filename, setFilename] = useState('');
  const [format, setFormat] = useState<SoftwareReportFormat>('xlsx');
  const [options, setOptions] = useState(documentDefaults);
  const [scopeType, setScopeType] = useState(params.get('scope') === 'current_selection' ? 'current_selection' : 'all_assets');
  const [scopeChoices, setScopeChoices] = useState<Choice[]>([]);
  const [networks, setNetworks] = useState('');
  const [filters, setFilters] = useState<Group>(emptyGroup);
  const [vendors, setVendors] = useState<Choice[]>([]);
  const [products, setProducts] = useState<Choice[]>([]);
  const [softwareGroups, setSoftwareGroups] = useState<Choice[]>([]);
  const [projects, setProjects] = useState<Choice[]>([]);
  const [version, setVersion] = useState('');
  const [os, setOs] = useState('');
  const [ip, setIp] = useState('');
  const [status, setStatus] = useState('');
  const [softwareMode, setSoftwareMode] = useState('matching_only');
  const [removed, setRemoved] = useState(false);
  const [matrixProducts, setMatrixProducts] = useState<Choice[]>([]);
  const [matrixValue, setMatrixValue] = useState('versions');
  const [columns, setColumns] = useState<Column[]>(() => activeLayout.default_columns.map((field) => ({ field })));
  const [sorting, setSorting] = useState<Sort[]>([]);
  const [groupBy, setGroupBy] = useState('');
  const [previewResult, setPreview] = useState<{ configuration: string; data: Preview }>();
  const [previewError, setPreviewError] = useState('');
  const [refresh, setRefresh] = useState(0);
  const [page, setPage] = useState({ forQuery: '', offset: 0 });
  const [previewSort, setPreviewSort] = useState<{ configuration: string; column: number; direction: 'asc' | 'desc' }>();
  const [working, setWorking] = useState(false);
  const [exporting, setExporting] = useState(false);
  const [exportError, setExportError] = useState('');
  const handledExport = useRef<number | undefined>(undefined);
  const { data: latestExport, error: exportStatusError } = useQuery({
    queryKey: [...reportExportsKey, 'job', jobId],
    enabled: jobId !== undefined,
    queryFn: ({ signal }) => api<ExportEntry>(REPORT_API + '/exports/' + jobId, { signal }),
    refetchInterval: ({ state }) => state.status !== 'error' && state.data && isExportActive(state.data.status) ? 1200 : false,
    retry: 2,
  });

  useEffect(() => {
    if (jobId === undefined || handledExport.current === jobId) return;
    if (!exportStatusError && (!latestExport || isExportActive(latestExport.status))) return;
    handledExport.current = jobId;

    if (exportStatusError || !latestExport?.download_available) {
      setExportError(exportStatusError?.message || latestExport?.error ||
        (latestExport?.status === 'Cancelled' ? 'Export cancelled.' : 'Report file is unavailable.'));
      setExporting(false);
      return;
    }

    void downloadReportFile(latestExport.id, latestExport.format)
      .catch((error: Error) => setExportError(error.message))
      .finally(() => setExporting(false));
  }, [jobId, latestExport, exportStatusError]);

  const fields = metadata.fields;
  const softwareIds = activeSource.filters;
  const sortFields = activeLayout.columns.filter((id) => fields[id].sortable);
  const groupFields = sortFields.filter((id) => fields[id].groupable);
  const scopeLookups: Record<string, string> = { selected_assets: 'assets', selected_projects: 'projects', asset_groups: 'asset_groups' };
  const scopeLookup = scopeLookups[scopeType];
  const currentScope = params.get('scope') === 'current_selection' || loadedScope?.type === 'current_selection';
  const selectedCount = loadedScope?.type === 'current_selection' ? loadedScope.asset_ids?.length || 0 : params.getAll('asset').length;
  const selectionLabels = loadedScope?.type === 'current_selection' ? [loadedScope.project, loadedScope.query, loadedScope.device_type]
    : [params.get('project'), params.get('q'), params.get('device_type')];

  function changeLayout(nextSource: string, nextLayout: string) {
    const next = metadata.sources[nextSource].layouts[nextLayout];
    setLayout(nextLayout);
    setColumns(next.default_columns.map((field) => ({ field })));
    setSorting([]); setGroupBy('');
  }
  function changeSource(nextSource: string) {
    setSource(nextSource);
    if (nextSource === 'audit_log') { setScopeType('all_assets'); setScopeChoices([]); }
    changeLayout(nextSource, Object.keys(metadata.sources[nextSource].layouts)[0]);
    setFilters(emptyGroup()); setVendors([]); setProducts([]); setSoftwareGroups([]);
    setVersion(''); setSoftwareMode('matching_only'); setRemoved(false);
  }

  const serialized = useMemo(() => {
    const scope: Scope = { type: scopeType };
    if (scopeType === 'selected_assets') scope.asset_ids = scopeChoices.map((choice) => Number(choice.value));
    if (scopeType === 'selected_projects' || scopeType === 'asset_groups') scope.values = scopeChoices.map((choice) => choice.value);
    if (scopeType === 'selected_networks') scope.values = lines(networks);
    if (scopeType === 'current_selection' && loadedScope?.type === 'current_selection') Object.assign(scope, loadedScope);
    else if (scopeType === 'current_selection') {
      scope.asset_ids = params.getAll('asset').map(Number).filter((id) => Number.isSafeInteger(id) && id > 0);
      if (params.has('project')) scope.project = params.get('project') ?? '';
      if (params.has('device_type')) scope.device_type = params.get('device_type') ?? undefined;
      if (params.has('q')) scope.query = params.get('q') ?? '';
    }
    const quickSoftware: Condition[] = [];
    const conditions: Group['conditions'] = [];
    const quick = (field: string, operator: string, value: string | string[], target: Group['conditions']) => {
      if ((Array.isArray(value) ? value.length : value.trim().length) > 0) target.push({ kind: 'condition', field, operator, value });
    };
    quick('software.vendor_id', 'in', vendors.map((item) => item.value), quickSoftware);
    quick('software.product_id', 'in', products.map((item) => item.value), quickSoftware);
    quick('software.group', 'in', softwareGroups.map((item) => item.value), quickSoftware);
    quick('software.version', 'eq', version, quickSoftware);
    quick('asset.project', 'in', projects.map((item) => item.value), conditions);
    quick('asset.os', 'contains', os, conditions);
    quick('asset.status', 'eq', status, conditions);
    quick('asset.ip', ip.includes('/') ? 'in_subnet' : 'eq', ip, conditions);
    if (quickSoftware.length) {
      if (softwareViews.includes(source)) conditions.push(...quickSoftware);
      else conditions.push({ kind: 'software_exists', conditions: { ...emptyGroup(), conditions: quickSoftware } });
    }
    const advanced = cleanGroup(filters);
    if (conditions.length && (filters.conditions.length || filters.operator === 'NOT')) conditions.push(advanced);
    const configuration: ReportConfig = {
      schema_version: 1, title, filename: filename.trim() || undefined, data_source: source,
      scope: auditSource ? { type: 'all_assets' } : scope, audit_query: auditSource ? auditQuery : undefined,
      filters: !auditSource && conditions.length ? { ...emptyGroup(), conditions } : advanced, columns, layout, sorting, group_by: groupBy || undefined,
      format, options, software_mode: softwareMode, include_removed: removed,
      matrix_products: layout === 'matrix' ? matrixProducts.map((item) => item.value) : [], matrix_value: matrixValue,
    };
    return JSON.stringify(configuration);
  }, [auditSource, auditQuery, loadedScope, scopeType, scopeChoices, networks, params, filters, source, vendors, products, softwareGroups, projects, version, os, ip,
    status, title, filename, columns, layout, sorting, groupBy, format, options, softwareMode, removed, matrixProducts, matrixValue]);

  const activePreviewSort = previewSort?.configuration === serialized ? previewSort : undefined;
  const previewQuery = activePreviewSort ? serialized + ':' + activePreviewSort.column + ':' + activePreviewSort.direction : serialized;
  const offset = page.forQuery === previewQuery ? page.offset : 0;
  const preview = previewResult?.configuration === previewQuery && previewResult.data.offset === offset ? previewResult.data : undefined;
  const ready = !!title.trim() && !!columns.length && (layout !== 'matrix' || matrixProducts.length > 0)
    && (auditSource || ((!scopeLookup || scopeChoices.length > 0) && (scopeType !== 'selected_networks' || lines(networks).length > 0)));
  useEffect(() => {
    setPreview(undefined); setPreviewError(''); setWorking(ready);
    if (!ready) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      const query = new URLSearchParams({ limit: String(pageSize), offset: String(offset) });
      if (activePreviewSort) {
        query.set('sort_column', String(activePreviewSort.column));
        query.set('direction', activePreviewSort.direction);
      }
      api<Preview>(REPORT_API + '/preview?' + query, {
        method: 'POST', body: serialized, signal: controller.signal,
      }).then((result) => { if (!controller.signal.aborted) setPreview({ configuration: previewQuery, data: result }); })
        .catch((error: Error) => { if (!controller.signal.aborted) setPreviewError(error.message); })
        .finally(() => { if (!controller.signal.aborted) setWorking(false); });
    }, 420);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [serialized, previewQuery, activePreviewSort, offset, refresh, ready]);

  function loadConfiguration(config: ReportConfig) {
    setAuditQuery(config.audit_query || null);
    setSource(config.data_source); setLayout(config.layout); setTitle(config.title);
    setFilename(config.filename || ''); setFormat(config.format); setOptions({ ...documentDefaults, ...config.options });
    setLoadedScope(config.scope); setScopeType(config.scope.type);
    const chosen = config.scope.type === 'selected_assets' ? config.scope.asset_ids?.map(String) : config.scope.values;
    setScopeChoices((chosen || []).map((value) => ({ value, label: value })));
    setNetworks((config.scope.values || []).join('\n'));
    setFilters(config.filters); setVendors([]); setProducts([]); setSoftwareGroups([]); setProjects([]);
    setVersion(''); setOs(''); setIp(''); setStatus('');
    setSoftwareMode(config.software_mode); setRemoved(config.include_removed);
    setMatrixProducts(config.matrix_products.map((value) => ({ value, label: value })));
    const kinds: Record<string, string> = { selected_assets: 'assets', selected_projects: 'projects', asset_groups: 'asset_groups' };
    const mode = kinds[config.scope.type];
    const lookup = (kind: string, values: string[]) => api<{items: Choice[]}>(REPORT_API + '/options/' + kind + '?' +
      new URLSearchParams(values.map((value) => ['value', value])));
    if (mode && chosen?.length) void lookup(mode, chosen.slice(0, 50)).then(({ items }) =>
      setScopeChoices((previous) => previous.map((entry) => items.find((item) => item.value === entry.value) || entry))).catch(() => undefined);
    if (config.matrix_products.length) void lookup('products', config.matrix_products).then(({ items }) =>
      setMatrixProducts((previous) => previous.map((entry) => items.find((item) => item.value === entry.value) || entry))).catch(() => undefined);
    setMatrixValue(config.matrix_value); setColumns(config.columns); setSorting(config.sorting); setGroupBy(config.group_by || '');
  }

  async function download() {
    setExporting(true); setExportError(''); setJobId(undefined);
    try {
      if (format === 'pdf') {
        await downloadReportPdf(serialized);
        setExporting(false);
        void queryClient.invalidateQueries({ queryKey: reportExportsKey });
        return;
      }
      const job = await api<{ id: number }>(REPORT_API + '/exports', { method: 'POST', body: serialized });
      setJobId(job.id);
      await queryClient.invalidateQueries({ queryKey: reportExportsKey });
    } catch (error) {
      setExportError((error as Error).message);
      setExporting(false);
    }
  }

  const optionToggles: [keyof DocumentOptions, string][] = [
    ['wrap', 'Wrap text'], ['include_row_numbers', 'Number rows'], ['include_summary', 'Include summary'],
    ['include_scope', 'Include asset scope'],
    ...(format === 'xlsx' ? [['freeze_header', 'Freeze header'], ['auto_filter', 'Enable autofilter'], ['auto_width', 'Fit column widths']]
      : [['repeat_table_header', 'Repeat table header'], ['cover_page', 'Include title page'], ['page_numbers', 'Number pages']]) as [keyof DocumentOptions, string][],
  ];
  const widthCount = columns.length + (layout === 'matrix' ? matrixProducts.length : 0) + Number(options.include_row_numbers);
  return <div className="report-builder">
    <ReportWorkspace configuration={serialized} ready={ready && !!preview} onLoad={loadConfiguration}
      latest={latestExport} exporting={exporting} />
    <div className="report-builder-grid">
      <div className="report-settings panel">
        <details><summary>Report settings</summary><div className="report-fields">
          <label>Report title <input value={title} maxLength={200} onChange={(event) => setTitle(event.target.value)} /></label>
          <label>File name <input value={filename} maxLength={100} onChange={(event) => setFilename(event.target.value)} placeholder="Generated automatically" /></label>
        </div></details>
        <details><summary>Data source</summary><div className="report-fields">
          <label>Source <select value={source} onChange={(event) => changeSource(event.target.value)}>
            {Object.entries(metadata.sources).map(([id, value]) => <option key={id} value={id}>{value.label}</option>)}
          </select></label>
        </div></details>
        {!auditSource && <details><summary>Asset scope</summary><div className="report-fields">
          <label>Include <select value={scopeType} onChange={(event) => { setScopeType(event.target.value); setScopeChoices([]); }}>
            {Object.entries(scopeLabels).filter(([id]) => id !== 'current_selection' || currentScope).map(([id, label]) =>
              <option value={id} key={id}>{label}</option>)}
          </select></label>
          {scopeLookup && <ReportChoices key={scopeLookup} label={scopeLabels[scopeType]} kind={scopeLookup} choices={scopeChoices} onChange={setScopeChoices} />}
          {scopeType === 'selected_networks' && <label>Networks <textarea rows={2} placeholder="One CIDR per line" value={networks}
            onChange={(event) => setNetworks(event.target.value)} /></label>}
          {scopeType === 'current_selection' && <small className="muted">{selectedCount > 0
            ? selectedCount + ' selected assets' : selectionLabels.filter(Boolean).join(' · ') || 'All matching assets'}</small>}
        </div></details>}
        <details><summary>Filters</summary><div className="report-fields">
          {auditSource && auditQuery && <div className="actions"><span>Using filters from Audit Log</span>
            <button type="button" onClick={() => setAuditQuery(null)}>Clear audit filters</button></div>}
          {!auditSource && <>
          <ReportChoices label="Vendors" kind="vendors" choices={vendors} onChange={(value) => { setVendors(value); setProducts([]); }} />
          <ReportChoices key={vendors.map((item) => item.value).join(',')} label="Products" kind="products" choices={products}
            vendors={vendors.map((item) => item.value)} onChange={setProducts} />
          <ReportChoices label="Software groups" kind="software_groups" choices={softwareGroups} onChange={setSoftwareGroups} />
          <ReportChoices label="Projects" kind="projects" choices={projects} onChange={setProjects} />
          <div className="report-field-grid">
            <label>Software version <input value={version} onChange={(event) => setVersion(event.target.value)} /></label>
            <label>Operating system <input value={os} onChange={(event) => setOs(event.target.value)} /></label>
            <label>IP address or subnet <input value={ip} onChange={(event) => setIp(event.target.value)} /></label>
            <label>Inventory status <select value={status} onChange={(event) => setStatus(event.target.value)}>
              <option value="">All statuses</option><option value="SUCCESS">Success</option>
              <option value="PARTIAL_SUCCESS">Partial success</option><option value="FAILED">Failed</option>
              <option value="AUTH_FAILED">Authentication failed</option><option value="UNREACHABLE">Unreachable</option>
              <option value="TIMEOUT">Timed out</option>
            </select></label>
          </div>
          </>}
          <h4>Advanced conditions</h4>
          <QueryGroup group={filters} ids={softwareIds} fields={fields} onChange={setFilters} />
          {source === 'software_installations' && layout !== 'matrix' && <label>Software included
            <select value={softwareMode} onChange={(event) => setSoftwareMode(event.target.value)}>
              <option value="matching_only">Matching software only</option>
              <option value="all_on_matching_assets">All software on matching assets</option>
            </select></label>}
          {softwareViews.includes(source) && source !== 'software_changes' && layout !== 'matrix' &&
            <label className="check"><input type="checkbox" checked={removed} onChange={(event) => setRemoved(event.target.checked)} /> Include removed installations</label>}
        </div></details>
        <details><summary>Columns ({columns.length})</summary><div className="report-fields">
          <ReportColumns key={source + layout} fields={fields} ids={activeLayout.columns}
            columns={columns} onChange={setColumns} defaults={activeLayout.default_columns} />
        </div></details>
        <details><summary>Table layout</summary><div className="report-fields">
          <label>Rows <select value={layout} onChange={(event) => changeLayout(source, event.target.value)}>
            {Object.keys(activeSource.layouts).map((id) => <option key={id} value={id}>{layouts[id]}</option>)}
          </select></label>
          {layout === 'matrix' && <>
            <ReportChoices label="Matrix products" kind="products" choices={matrixProducts} onChange={setMatrixProducts} />
            <label>Matrix cell <select value={matrixValue} onChange={(event) => setMatrixValue(event.target.value)}>
              <option value="versions">Versions</option><option value="installation_status">Installed / Not installed</option>
              <option value="yes_no">Yes / No</option><option value="count">Installation count</option>
            </select></label>
            <small className="muted">Excel is recommended for wide matrices. Choose up to 24 products.</small>
          </>}
          <label>Group rows visually
            <FieldSelect ids={groupFields} fields={fields} label="Group rows visually" value={groupBy} empty="None" onChange={setGroupBy} />
          </label>
        </div></details>
        <details><summary>Sorting ({sorting.length})</summary><div className="report-fields">
          {sorting.map((sort, index) => {
            const update = (newSort: Sort) => setSorting(sorting.map((item, i) => index === i ? newSort : item));
            function move(delta: number) {
              const next = [...sorting];
              [next[index], next[index + delta]] = [next[index + delta], next[index]];
              setSorting(next);
            }
            return <div className="report-sort" key={index}>
              <FieldSelect ids={sortFields.filter((id) => id === sort.field || !sorting.some((item) => item.field === id) && id !== groupBy)}
                fields={fields} label={'Sort field ' + (index + 1)} value={sort.field} onChange={(field) => update({ ...sort, field })} />
              <select aria-label={'Sort direction ' + (index + 1)} value={sort.direction} onChange={(event) => update({ ...sort, direction: event.target.value as Sort['direction'] })}>
                <option value="asc">Ascending</option><option value="desc">Descending</option>
              </select>
              <button type="button" disabled={!index} aria-label="Increase sort priority" onClick={() => move(-1)}>↑</button>
              <button type="button" disabled={index === sorting.length - 1} aria-label="Decrease sort priority" onClick={() => move(1)}>↓</button>
              <button type="button" aria-label="Remove sort field" onClick={() => setSorting(sorting.filter((_, i) => i !== index))}>×</button>
            </div>;
          })}
          <button type="button" disabled={sorting.length >= 8 || !sortFields.some((id) => id !== groupBy && !sorting.some((item) => item.field === id))}
            onClick={() => {
              const field = sortFields.find((id) => id !== groupBy && !sorting.some((item) => item.field === id));
              if (field) setSorting([...sorting, { field, direction: 'asc' }]);
            }}>Add sort field</button>
        </div></details>
        <details><summary>Document settings</summary><div className="report-fields">
          <div className="report-field-grid">
            <label>Format <select value={format} onChange={(event) => setFormat(event.target.value as SoftwareReportFormat)}>
              <option value="xlsx">Excel (.xlsx)</option><option value="docx">Word (.docx)</option><option value="pdf">PDF (.pdf)</option>
            </select></label>
            <label>Table font size <input type="number" min="6" max="18" value={options.font_size}
              onChange={(event) => setOptions({ ...options, font_size: Number(event.target.value) })} /></label>
            {format !== 'xlsx' && <>
              <label>Paper size <select value={options.page_size} onChange={(event) => setOptions({ ...options, page_size: event.target.value })}>
                <option value="auto">Automatic</option><option value="A4">A4</option><option value="A3">A3</option><option value="Letter">Letter</option>
              </select></label>
              <label>Orientation <select value={options.orientation} onChange={(event) => setOptions({ ...options, orientation: event.target.value })}>
                <option value="landscape">Landscape</option><option value="portrait">Portrait</option>
              </select></label>
            </>}
          </div>
          <div className="report-field-grid">{optionToggles.map(([key, label]) =>
            <label className="check" key={key}><input type="checkbox" checked={Boolean(options[key])}
              onChange={(event) => setOptions({ ...options, [key]: event.target.checked })} />{label}</label>)}</div>
        </div></details>
      </div>
      <section className="panel report-live-preview">
        <div className="list-toolbar">
          <h3>Preview</h3>
          <div className="actions">
            <button type="button" disabled={!ready || working} onClick={() => setRefresh(refresh + 1)}>Refresh preview</button>
            <button type="button" className="primary" disabled={!preview || working || exporting}
              onClick={() => void download()}>{exporting ? 'Generating…' : 'Export ' + format.toUpperCase()}</button>
          </div>
        </div>
        {!ready && <p className="report-preview-message muted">Complete the report settings to preview the table.</p>}
        {working && <Loader />}
        {(previewError || exportError) && <div className="alert error" role="alert">{exportError || previewError}</div>}
        {format !== 'xlsx' && widthCount > 12 && <p className="report-preview-message muted">Wide table ({widthCount} columns). Columns may continue on later pages. Landscape A3 fits more columns per page.</p>}
        {preview && preview.statistics.rows >= 5000 && <p className="report-preview-message muted">
          Large result set ({preview.statistics.rows.toLocaleString()} rows). Generation may take longer.
        </p>}
        {preview && <>
          <div className="report-preview-stats">{Object.entries(preview.statistics).filter(([key]) => !auditSource || key === "rows").map(([key, count]) =>
            <span key={key}><strong>{count.toLocaleString()}</strong> {source === 'users' && key === 'rows' ? 'users' : key}</span>)}</div>
          <div className="table-wrap">
            <table className="compact-table">
              <thead><tr>{preview.columns.map((label, index) => {
                if (options.include_row_numbers && index === 0) return <th scope="col" key={index}>{label}</th>;
                const column = index - Number(options.include_row_numbers);
                const active = activePreviewSort?.column === column;
                return <SortHeading key={index} label={label}
                  direction={active ? activePreviewSort.direction === 'asc' ? 'ascending' : 'descending' : undefined}
                  onClick={() => {
                    setPage({ forQuery: '', offset: 0 });
                    setPreviewSort({ configuration: serialized, column,
                      direction: active && activePreviewSort.direction === 'asc' ? 'desc' : 'asc' });
                  }} />;
              })}</tr></thead>
              <tbody>{preview.rows.map((row, index) => <Fragment key={index}>
                {preview.groups.length > 0 && (index === 0 || preview.groups[index] !== preview.groups[index - 1]) &&
                  <tr className="report-preview-group"><th colSpan={preview.columns.length}>{preview.groups[index]}</th></tr>}
                <tr>{row.map((value, i) => {
                  const column = columns[i - Number(options.include_row_numbers)];
                  return <td key={i} style={{ textAlign: column?.alignment, whiteSpace: (column?.wrap ?? options.wrap) ? 'normal' : 'nowrap',
                    minWidth: column?.width ? column.width * 72 : undefined }}>{cellText(value)}</td>;
                })}</tr>
              </Fragment>)}
              {!preview.rows.length && <tr><td colSpan={preview.columns.length}>No matching records</td></tr>}
              </tbody>
            </table>
          </div>
          <Pagination offset={offset} limit={pageSize} total={preview.statistics.rows}
            onPage={(value) => setPage({ forQuery: previewQuery, offset: value })} />
        </>}
      </section>
    </div>
  </div>;
}
