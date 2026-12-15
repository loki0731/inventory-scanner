import { FormEvent, useEffect, useState } from 'react';
import { api, downloadSoftwareReport, SoftwareReportFormat, SoftwareReportGroup, SoftwareReportSelection, softwareReportPath } from '../../api/client';
import { Field } from '../common/Field';
import { Modal } from '../common/Modal';
import { InventoryTable } from './InventoryTable';

const COLUMNS = [
  ['name', 'Software'],
  ['version', 'Installed version'],
  ['vendor', 'Vendor'],
  ['architecture', 'Architecture'],
  ['group', 'Software group'],
  ['sources', 'Sources'],
  ['observations', 'Source observations'],
  ['field_sources', 'Field provenance'],
  ['package', 'Package identifier'],
  ['installation_date', 'Installed on'],
  ['installed_size_bytes', 'Size (bytes)'],
  ['first_seen', 'First seen'],
  ['last_seen', 'Last seen'],
  ['status', 'Observation status'],
] as const;
const HOST_COLUMNS = [
  ['asset_hostname', 'Asset'],
  ['asset_ip', 'IP address'],
  ['asset_segment', 'Network segment'],
] as const;
const LABELS = new Map<string, string>([...HOST_COLUMNS, ...COLUMNS]);
const DEFAULT_COLUMNS = ['name', 'version', 'vendor', 'architecture', 'sources', 'installation_date', 'last_seen'];
type Preview = { columns: string[]; rows: (string | number | null)[][]; total: number; assets?: number };

export function SoftwareExport({ assetId, hostname, initialGroup = 'applications', onClose }: {
  assetId?: number;
  hostname?: string;
  initialGroup?: SoftwareReportGroup;
  onClose: () => void;
}) {
  const fleet = assetId === undefined;
  const path = softwareReportPath(assetId);
  const [query, setQuery] = useState('');
  const search = query.trim();
  const [format, setFormat] = useState<SoftwareReportFormat>('xlsx');
  const [group, setGroup] = useState<SoftwareReportGroup>(initialGroup);
  const [includeStale, setIncludeStale] = useState(true);
  const [byFormat, setByFormat] = useState<Record<SoftwareReportFormat, string[]>>(() => {
    const defaults = fleet ? ['asset_hostname', 'asset_ip', ...DEFAULT_COLUMNS] : DEFAULT_COLUMNS;
    return { xlsx: defaults, docx: defaults, pdf: defaults };
  });
  const columns = byFormat[format];
  const [preview, setPreview] = useState<Preview>();
  const [previewError, setPreviewError] = useState('');
  const [error, setError] = useState('');
  const [downloading, setDownloading] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    setPreview(undefined);
    setPreviewError('');
    if (!columns.length || (fleet && !search)) return;
    const selection: SoftwareReportSelection = { format, group, columns, include_stale: includeStale, ...(fleet ? { query: search } : {}) };
    const timer = setTimeout(() => {
      api<Preview>(path + '/preview', {
        method: 'POST', body: JSON.stringify(selection), signal: controller.signal,
      }).then((result) => {
        if (!controller.signal.aborted) setPreview(result);
      }).catch((failure: Error) => {
        if (!controller.signal.aborted) setPreviewError(failure.message);
      });
    }, fleet ? 300 : 150);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [path, fleet, search, format, group, columns, includeStale]);

  function selectColumns(next: string[]) {
    setByFormat((previous) => ({ ...previous, [format]: next }));
  }

  function move(index: number, offset: number) {
    const next = [...columns];
    const column = next.splice(index, 1)[0];
    next.splice(index + offset, 0, column);
    selectColumns(next);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!columns.length || (fleet && !search)) return;
    setDownloading(true);
    setError('');
    try {
      await downloadSoftwareReport(assetId, {
        format, group, columns, include_stale: includeStale, ...(fleet ? { query: search } : {}),
      });
    } catch (failure) {
      setError((failure as Error).message);
    } finally {
      setDownloading(false);
    }
  }

  return <Modal title={fleet ? 'Export software across assets' : 'Export software · ' + hostname} onClose={onClose} wide>
    <form className="form-grid" onSubmit={submit}>
      {fleet && <Field label="Software search" full>
        <input type="search" value={query} required maxLength={200} placeholder="Software name or vendor, e.g. Google"
          onChange={(event) => setQuery(event.target.value)} />
      </Field>}
      <Field label="File format">
        <select value={format} onChange={(event) => setFormat(event.target.value as SoftwareReportFormat)}>
          <option value="xlsx">Excel (.xlsx)</option>
          <option value="docx">Word (.docx)</option>
          <option value="pdf">PDF (.pdf)</option>
        </select>
      </Field>
      <Field label="Software group">
        <select value={group} onChange={(event) => setGroup(event.target.value as SoftwareReportGroup)}>
          <option value="applications">Applications</option>
          <option value="other">Other software</option>
          <option value="all">All software</option>
        </select>
      </Field>
      <label className="full report-checkbox">
        <input type="checkbox" checked={includeStale} onChange={(event) => setIncludeStale(event.target.checked)} />
        Include stale inventory
      </label>
      <fieldset className="full report-fields">
        <legend>Columns to include</legend>
        <div className="report-columns">
          {(fleet ? [...HOST_COLUMNS, ...COLUMNS] : COLUMNS).map(([key, label]) => <label key={key} className="report-checkbox">
            <input type="checkbox" checked={columns.includes(key)} onChange={(event) => {
              selectColumns(event.target.checked ? [...columns, key] : columns.filter((column) => column !== key));
            }} />{label}
          </label>)}
        </div>
      </fieldset>
      <ol className="full report-order" aria-label="Column order">
        {columns.map((key, index) => <li key={key}>
          <span>{LABELS.get(key)}</span>
          <button type="button" aria-label={'Move ' + LABELS.get(key) + ' up'} disabled={index === 0} onClick={() => move(index, -1)}>↑</button>
          <button type="button" aria-label={'Move ' + LABELS.get(key) + ' down'} disabled={index === columns.length - 1} onClick={() => move(index, 1)}>↓</button>
        </li>)}
      </ol>
      <section className="full report-preview" aria-label="Report preview">
        {previewError ? <div className="alert error" role="alert">{previewError}</div> : !columns.length
          ? <p>Select at least one column.</p> : fleet && !search
            ? <p>Enter a software name or vendor to search the current inventory of all assets.</p> : preview ? <>
            <p>
              {preview.rows.length < preview.total ? 'Showing first ' + preview.rows.length + ' of ' + preview.total + ' rows' : preview.total + ' rows'}
              {preview.assets !== undefined && ' · ' + preview.assets + (preview.assets === 1 ? ' asset' : ' assets')}
            </p>
            <InventoryTable headers={preview.columns} rows={preview.rows} empty="No matching software" />
          </> : <p role="status">Loading preview…</p>}
      </section>
      {error && <div className="alert error full" role="alert">{error}</div>}
      <div className="modal-actions full">
        <button type="button" onClick={onClose}>Close</button>
        <button className="primary" type="submit" disabled={!columns.length || downloading || (fleet && (!search || !preview?.total))}>
          {downloading ? 'Preparing file…' : 'Download'}
        </button>
      </div>
    </form>
  </Modal>;
}
