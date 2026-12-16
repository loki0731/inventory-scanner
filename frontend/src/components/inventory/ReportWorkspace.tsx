import { useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api, downloadReportFile } from '../../api/client';
import { REPORT_API, ReportConfig } from './reportBuilder';

type Template = { id: number; name: string; description: string; visibility: 'personal' | 'shared';
  configuration: ReportConfig; editable: boolean };
type ExportEntry = { id: number; title: string; format: string; status: string; created_at: string;
  rows: number | null; assets: number | null; processed_rows: number; size_bytes: number | null;
  duration_ms: number | null; error: string | null; download_available: boolean };
type Page<T> = { items: T[]; next_offset: number | null };
const active = (status: string) => status === 'Pending' || status === 'Processing';
export const reportExportsKey = ['report-exports'];

export function ReportWorkspace({ configuration, ready, onLoad, jobId }: {
  configuration: string; ready: boolean; onLoad: (configuration: ReportConfig) => void; jobId?: number;
}) {
  const client = useQueryClient();
  const [templateOffset, setTemplateOffset] = useState(0);
  const [exportOffset, setExportOffset] = useState(0);
  const [name, setName] = useState('');
  const [description, setDescription] = useState('');
  const [visibility, setVisibility] = useState<'personal' | 'shared'>('personal');
  const [editing, setEditing] = useState<number>();
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const templatesKey = ['report-templates'];
  const templates = useQuery({
    queryKey: [...templatesKey, templateOffset],
    queryFn: ({ signal }) => api<Page<Template> & { can_share: boolean }>(
      REPORT_API + '/templates?offset=' + templateOffset, { signal }),
  });
  const exports = useQuery({
    queryKey: [...reportExportsKey, exportOffset],
    queryFn: ({ signal }) => api<Page<ExportEntry>>(REPORT_API + '/exports?offset=' + exportOffset, { signal }),
    refetchInterval: (query) => query.state.data?.items.some((entry) => active(entry.status)) ? 1500 : false,
  });
  const latest = useQuery({
    queryKey: [...reportExportsKey, 'job', jobId],
    enabled: jobId !== undefined,
    queryFn: ({ signal }) => api<ExportEntry>(REPORT_API + '/exports/' + jobId, { signal }),
    refetchInterval: (query) => query.state.data && !active(query.state.data.status) ? false : 1200,
  });

  async function perform(action: () => Promise<void>) {
    setError(''); setMessage(''); setBusy(true);
    try { await action(); } catch (reason) { setError((reason as Error).message); }
    finally { setBusy(false); }
  }
  function newTemplate() { setEditing(undefined); setName(''); setDescription(''); setVisibility('personal'); }
  async function save() {
    await perform(async () => {
      const row = await api<Template>(REPORT_API + '/templates' + (editing === undefined ? '' : '/' + editing), {
        method: editing === undefined ? 'POST' : 'PUT',
        body: JSON.stringify({ name, description, visibility, configuration: JSON.parse(configuration) }),
      });
      setEditing(row.id);
      setTemplateOffset(0);
      await client.invalidateQueries({ queryKey: templatesKey });
      setMessage('Template saved.');
    });
  }
  async function importLocal() {
    await perform(async () => {
      let count = 0, already = 0, invalid = 0;
      const prefix = 'kage-report-columns:';
      for (const key of Object.keys(localStorage).filter((value) => value.startsWith(prefix))) {
        const [source, layout] = key.slice(prefix.length).split(':');
        let entries: [string, ReportConfig['columns']][];
        try { entries = Object.entries(JSON.parse(localStorage.getItem(key) || '{}')); }
        catch { invalid += 1; continue; }
        let handled = true;
        for (const [title, columns] of entries) {
          try {
            const result = await api<{ imported: boolean }>(REPORT_API + '/templates/import', {
              method: 'POST', body: JSON.stringify({
                name: title, description: 'Imported column template', visibility: 'personal',
                configuration: { schema_version: 1, title, data_source: source, layout, columns },
              }),
            });
            if (result.imported) count += 1; else already += 1;
          } catch { invalid += 1; handled = false; }
        }
        if (handled) localStorage.removeItem(key);
      }
      await client.invalidateQueries({ queryKey: templatesKey });
      setMessage(`Imported ${count}. Already saved ${already}. Could not import ${invalid}.`);
    });
  }

  return <section className="panel report-workspace">
    {latest.data && <div className="list-toolbar" role="status">
      <span>{latest.data.title} · {latest.data.format.toUpperCase()} · {latest.data.status}
        {latest.data.rows != null && active(latest.data.status) && ` · ${latest.data.processed_rows.toLocaleString()} / ${latest.data.rows.toLocaleString()} rows`}
        {latest.data.error && ' · ' + latest.data.error}</span>
      {latest.data.download_available && <button type="button" onClick={() => void perform(() => downloadReportFile(latest.data!.id, latest.data!.format))}>Download report</button>}
    </div>}
    {(error || templates.error || exports.error) && <div className="alert error" role="alert">{error || templates.error?.message || exports.error?.message}</div>}
    {message && <p className="report-preview-message" role="status">{message}</p>}
    <details>
      <summary>Report templates</summary>
      <div className="report-fields">
        <div className="report-field-grid">
          <label>Template name <input maxLength={120} value={name} onChange={(e) => setName(e.target.value)} /></label>
          <label>Description <input maxLength={2000} value={description} onChange={(e) => setDescription(e.target.value)} /></label>
          {templates.data?.can_share && <label>Visibility <select value={visibility} onChange={(e) => setVisibility(e.target.value as typeof visibility)}>
            <option value="personal">Personal</option><option value="shared">Shared</option>
          </select></label>}
        </div>
        <div className="actions">
          <button type="button" disabled={!ready || !name.trim() || busy} onClick={() => void save()}>{editing === undefined ? 'Save template' : 'Update template'}</button>
          {editing !== undefined && <button type="button" disabled={busy} onClick={newTemplate}>New template</button>}
          <button type="button" disabled={busy} onClick={() => void importLocal()}>Import browser templates</button>
        </div>
        {templates.data?.items.length === 0 && <span className="muted">No saved templates</span>}
        {templates.data?.items.map((item) => <div className="list-toolbar" key={item.id}>
          <div><strong>{item.name}</strong> · {item.visibility}{item.description && <small className="cell-meta">{item.description}</small>}</div>
          <div className="actions">
            <button type="button" onClick={() => { newTemplate(); onLoad(item.configuration); }}>Load</button>
            {item.editable && <button type="button" onClick={() => {
              onLoad(item.configuration); setName(item.name); setDescription(item.description); setVisibility(item.visibility); setEditing(item.id);
            }}>Edit</button>}
            <button type="button" disabled={busy} onClick={() => void perform(async () => {
              await api(REPORT_API + '/templates/' + item.id + '/copy', { method: 'POST' });
              setTemplateOffset(0); await client.invalidateQueries({ queryKey: templatesKey });
            })}>Copy</button>
            {item.editable && <button type="button" disabled={busy} onClick={() => {
              if (window.confirm('Delete template “' + item.name + '”?')) void perform(async () => {
                await api(REPORT_API + '/templates/' + item.id, { method: 'DELETE' });
                if (editing === item.id) newTemplate();
                setTemplateOffset(0); await client.invalidateQueries({ queryKey: templatesKey });
              });
            }}>Delete</button>}
          </div>
        </div>)}
        <PageButtons offset={templateOffset} next={templates.data?.next_offset} onChange={setTemplateOffset} />
      </div>
    </details>
    <details>
      <summary>Export history</summary>
      <div className="report-fields">
        {exports.data?.items.length === 0 && <span className="muted">No exports yet</span>}
        {exports.data?.items.map((item) => <div className="list-toolbar" key={item.id}>
          <div>
            <strong>{item.title}</strong> · {item.format.toUpperCase()} · {item.status}
            <small className="cell-meta">{new Date(item.created_at).toLocaleString()}
              {item.rows !== null && ` · ${item.rows.toLocaleString()} rows`}
              {item.assets !== null && ` · ${item.assets.toLocaleString()} assets`}
              {item.size_bytes !== null && ` · ${item.size_bytes.toLocaleString()} bytes`}
              {item.duration_ms !== null && ` · ${(item.duration_ms / 1000).toFixed(2)} s`}
              {active(item.status) && item.rows != null && ` · ${item.processed_rows.toLocaleString()} prepared`}</small>
            {item.error && <small className="cell-meta">{item.error}</small>}
          </div>
          <div className="actions">
            {item.download_available && <button disabled={busy} type="button" onClick={() => void perform(() => downloadReportFile(item.id, item.format))}>Download</button>}
            {item.download_available && <button disabled={busy} type="button" onClick={() => {
              if (!window.confirm('Delete the generated file? The export history entry will remain.')) return;
              void perform(async () => {
                await api(REPORT_API + '/exports/' + item.id + '/file', { method: 'DELETE' });
                await client.invalidateQueries({ queryKey: reportExportsKey });
              });
            }}>Delete file</button>}
            {active(item.status) ? <button disabled={busy} type="button" onClick={() => void perform(async () => {
              await api(REPORT_API + '/exports/' + item.id + '/cancel', { method: 'POST' });
              await client.invalidateQueries({ queryKey: reportExportsKey });
            })}>Cancel</button> : <button disabled={busy} type="button" onClick={() => void perform(async () => {
              await api(REPORT_API + '/exports/' + item.id + '/repeat', { method: 'POST' });
              setExportOffset(0); await client.invalidateQueries({ queryKey: reportExportsKey });
            })}>Run again</button>}
          </div>
        </div>)}
        <PageButtons offset={exportOffset} next={exports.data?.next_offset} onChange={setExportOffset} />
      </div>
    </details>
  </section>;
}

function PageButtons({ offset, next, onChange }: { offset: number; next?: number | null; onChange: (offset: number) => void }) {
  if (!offset && next == null) return null;
  return <div className="actions">
    <button type="button" disabled={!offset} onClick={() => onChange(Math.max(0, offset - 25))}>Previous</button>
    <button type="button" disabled={next == null} onClick={() => onChange(next ?? offset)}>Next</button>
  </div>;
}
