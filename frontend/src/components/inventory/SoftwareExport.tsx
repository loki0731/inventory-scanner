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
  ['first_seen', 'First inventory'],
  ['last_seen', 'Last seen'],
  ['status', 'Observation status'],
] as const;
const HOST_COLUMNS = [
  ['asset_hostname', 'Asset'],
  ['asset_ip', 'IP address'],
  ['asset_segment', 'Network segment'],
] as const;
const LABELS = new Map<string, string>([...HOST_COLUMNS, ...COLUMNS]);
const DEFAULT_COLUMNS = ['name', 'version', 'vendor', 'architecture', 'sources', 'first_seen'];
const FORMATS = [['xlsx', 'Excel'], ['docx', 'Word'], ['pdf', 'PDF']] as const;
const GROUPS = [['applications', 'Applications'], ['other', 'Other software'], ['all', 'All software']] as const;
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
  const defaults = fleet ? ['asset_hostname', 'asset_ip', ...DEFAULT_COLUMNS, 'last_seen'] : DEFAULT_COLUMNS;
  const [byFormat, setByFormat] = useState<Record<SoftwareReportFormat, string[]>>(() =>
    ({ xlsx: defaults, docx: defaults, pdf: defaults }));
  const columns = byFormat[format];
  const available = (fleet ? [...HOST_COLUMNS, ...COLUMNS] : COLUMNS).filter(([key]) => !columns.includes(key));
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

  return <Modal title={fleet ? 'Export software across assets' : 'Export software · ' + hostname}
    onClose={onClose} className="software-export-modal">
    <form className="software-export-form" onSubmit={submit}>
      <div className="software-export-body">
        <aside className="software-export-settings" aria-label="Export settings">
          {fleet && <Field label="Software search">
            <input type="search" value={query} required maxLength={200} placeholder="Software name or vendor"
              onChange={(event) => setQuery(event.target.value)} />
          </Field>}
          <fieldset className="software-export-fieldset">
            <legend>File format</legend>
            <div className="software-export-formats" role="group" aria-label="File format">
              {FORMATS.map(([value, label]) => <button key={value} type="button" aria-pressed={format === value}
                onClick={() => setFormat(value)}>
                <strong>{label}</strong><small>.{value}</small>
              </button>)}
            </div>
          </fieldset>
          <fieldset className="software-export-fieldset">
            <legend>Software group</legend>
            <div className="software-export-groups" role="group" aria-label="Software group">
              {GROUPS.map(([value, label]) => <button key={value} type="button" aria-pressed={group === value}
                onClick={() => setGroup(value)}>{label}</button>)}
            </div>
          </fieldset>
          <label className="software-export-check">
            <input type="checkbox" checked={includeStale} onChange={(event) => setIncludeStale(event.target.checked)} />
            Include stale inventory
          </label>
          <section className="software-export-columns" aria-label="Report columns">
            <div className="software-export-column-head">
              <h3>Columns <span>{columns.length}</span></h3>
              <button type="button" className="software-export-reset" onClick={() => selectColumns(defaults)}
                disabled={columns.length === defaults.length && columns.every((key, index) => key === defaults[index])}>
                Reset
              </button>
            </div>
            <ol className="software-export-order" aria-label="Column order">
              {columns.map((key, index) => <li key={key}>
                <span>{LABELS.get(key)}</span>
                <div className="software-export-order-actions">
                  <button type="button" aria-label={'Move ' + LABELS.get(key) + ' up'} disabled={index === 0}
                    onClick={() => move(index, -1)}>↑</button>
                  <button type="button" aria-label={'Move ' + LABELS.get(key) + ' down'} disabled={index === columns.length - 1}
                    onClick={() => move(index, 1)}>↓</button>
                  <button type="button" aria-label={'Remove ' + LABELS.get(key)}
                    onClick={() => selectColumns(columns.filter((column) => column !== key))}>×</button>
                </div>
              </li>)}
            </ol>
            <select aria-label="Add column" value="" disabled={!available.length}
              onChange={(event) => { if (event.target.value) selectColumns([...columns, event.target.value]); }}>
              <option value="" disabled>{available.length ? 'Add column…' : 'All columns included'}</option>
              {available.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
            </select>
          </section>
        </aside>
        <section className="software-export-preview" aria-label="Report preview">
          <div className="software-export-preview-head">
            <h3>Preview</h3>
            {preview && <span role="status">
              {preview.rows.length < preview.total
                ? `${preview.rows.length} of ${preview.total.toLocaleString()} rows`
                : `${preview.total.toLocaleString()} rows`}
              {preview.assets !== undefined && ` · ${preview.assets.toLocaleString()} ${preview.assets === 1 ? 'asset' : 'assets'}`}
            </span>}
          </div>
          {previewError ? <div className="alert error" role="alert">{previewError}</div> : !columns.length
            ? <p className="software-export-placeholder">Select at least one column.</p> : fleet && !search
              ? <p className="software-export-placeholder">Enter a software name or vendor to search the current inventory.</p>
              : preview ? <InventoryTable headers={preview.columns} rows={preview.rows} empty="No matching software" />
              : <p className="software-export-placeholder" role="status">Loading preview…</p>}
        </section>
      </div>
      <footer className="software-export-footer">
        {error && <div className="alert error" role="alert">{error}</div>}
        <div className="software-export-footer-actions">
          <button type="button" onClick={onClose}>Close</button>
          <button className="primary" type="submit" disabled={!columns.length || downloading || (fleet && (!search || !preview?.total))}>
            {downloading ? 'Preparing file…' : 'Download ' + format.toUpperCase()}
          </button>
        </div>
      </footer>
    </form>
  </Modal>;
}
