import { FormEvent, useState } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../api/client';
import { useAccess } from '../../auth/access';
import { fmt, formatStatus, statusClass } from '../../utils/format';
import { Field } from '../common/Field';
import { Loader } from '../common/Loader';

type Script = { id: number; name: string; language: 'bash' | 'powershell' | 'other' | 'inventory_check'; script_text: string; created_at: string };
type Result = { id: number; source: string; status: string; exit_code: number | null; stdout: string; stderr: string; executed_at: string; created_at: string };
type Page<T> = { items: T[]; total: number };
const scriptPageSize = 25;
const resultPageSize = 10;
const languages = { powershell: 'PowerShell', bash: 'Bash', other: 'Other', inventory_check: 'Inventory check' };
const exampleCheck = JSON.stringify({ checks: [{ kind: 'host_field', field: 'platform', equals: 'linux' }, { kind: 'application', name: 'Example App', present: true }] }, null, 2);

function ScriptForm({ path, onSaved, onCancel }: { path: string; onSaved: () => void; onCancel: () => void }) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  const [language, setLanguage] = useState<Script['language']>('inventory_check');
  const [text, setText] = useState(exampleCheck);
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const data = Object.fromEntries(new FormData(event.currentTarget));
    setPending(true);
    setError('');
    try {
      await api<Script>(path, { method: 'POST', body: JSON.stringify(data) });
      onSaved();
    } catch (e) {
      setError((e as Error).message);
    } finally { setPending(false); }
  }
  return <form className="form-grid script-form" onSubmit={submit}>
    <Field label="Script name"><input name="name" required maxLength={160} /></Field>
    <Field label="Language"><select name="language" value={language} onChange={event => {
      const next = event.target.value as Script['language'];
      setLanguage(next);
      if (text === exampleCheck || !text.trim()) setText(next === 'inventory_check' ? exampleCheck : '');
    }}><option value="inventory_check">Inventory check</option><option value="powershell">PowerShell</option><option value="bash">Bash</option><option value="other">Other</option></select></Field>
    <Field label={language === 'inventory_check' ? 'Check definition (JSON)' : 'Script text'} full>
      <textarea name="script_text" required value={text} onChange={event => setText(event.target.value)} rows={language === 'inventory_check' ? 12 : 7} maxLength={65536} spellCheck={false} />
    </Field>
    {language === 'inventory_check' && <p className="muted full">Checks use the saved inventory snapshot. Host fields: hostname, platform, os_name, os_version, architecture. Application checks use the exact inventory name.</p>}
    {error && <div className="alert error full" role="alert">{error}</div>}
    <div className="modal-actions full"><button type="button" onClick={onCancel} disabled={pending}>Cancel</button><button className="primary" disabled={pending}>{pending ? 'Saving…' : 'Save script'}</button></div>
  </form>;
}

function ResultForm({ path, onSaved, onCancel }: { path: string; onSaved: () => void; onCancel: () => void }) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');
  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const values = new FormData(event.currentTarget);
    const date = new Date(String(values.get('executed_at')));
    if (!Number.isFinite(date.getTime())) { setError('Enter the execution date and time.'); return; }
    const code = String(values.get('exit_code'));
    setPending(true);
    setError('');
    try {
      await api<Result>(path, { method: 'POST', body: JSON.stringify({
        source: values.get('source'), status: values.get('status'), executed_at: date.toISOString(),
        exit_code: code === '' ? null : Number(code), stdout: values.get('stdout'), stderr: values.get('stderr'),
      }) });
      onSaved();
    } catch (e) { setError((e as Error).message); }
    finally { setPending(false); }
  }
  return <form className="form-grid script-form" onSubmit={submit}>
    <Field label="Result source"><input name="source" required maxLength={160} /></Field>
    <Field label="Executed at"><input type="datetime-local" name="executed_at" required /></Field>
    <Field label="Status"><select name="status"><option value="SUCCESS">Success</option><option value="FAILED">Failed</option><option value="TIMEOUT">Timed out</option><option value="CANCELLED">Cancelled</option></select></Field>
    <Field label="Exit code"><input type="number" name="exit_code" min={-2147483648} max={2147483647} step={1} /></Field>
    <Field label="Standard output (stdout)" full><textarea name="stdout" rows={5} maxLength={262144} spellCheck={false} /></Field>
    <Field label="Standard error (stderr)" full><textarea name="stderr" rows={3} maxLength={262144} spellCheck={false} /></Field>
    {error && <div className="alert error full" role="alert">{error}</div>}
    <div className="modal-actions full"><button type="button" onClick={onCancel} disabled={pending}>Cancel</button><button className="primary" disabled={pending}>{pending ? 'Saving…' : 'Save result'}</button></div>
  </form>;
}

function PageButtons({ offset, size, total, onChange }: { offset: number; size: number; total: number; onChange: (offset: number) => void }) {
  if (total <= size) return null;
  return <div className="list-toolbar"><span className="muted">{offset + 1}–{Math.min(offset + size, total)} of {total}</span>
    <div className="actions"><button disabled={!offset} onClick={() => onChange(Math.max(0, offset - size))}>Previous</button><button disabled={offset + size >= total} onClick={() => onChange(offset + size)}>Next</button></div>
  </div>;
}

function ScriptHistory({ assetId, script, canManage }: { assetId: number; script: Script; canManage: boolean }) {
  const client = useQueryClient();
  const [open, setOpen] = useState(false);
  const [adding, setAdding] = useState(false);
  const [evaluating, setEvaluating] = useState(false);
  const [evaluationError, setEvaluationError] = useState('');
  const [offset, setOffset] = useState(0);
  const path = `/assets/${assetId}/scripts/${script.id}/results`;
  const key = ['asset-script-results', assetId, script.id];
  const query = useQuery({ queryKey: [...key, offset], queryFn: () => api<Page<Result>>(`${path}?limit=${resultPageSize}&offset=${offset}`), enabled: open });
  async function evaluate() {
    setEvaluating(true);
    setEvaluationError('');
    try {
      await api<Result>(`/assets/${assetId}/scripts/${script.id}/evaluate`, { method: 'POST' });
      setOffset(0);
      await client.invalidateQueries({ queryKey: key });
    } catch (e) { setEvaluationError((e as Error).message); }
    finally { setEvaluating(false); }
  }
  return <details className="asset-script" onToggle={event => setOpen(event.currentTarget.open)}>
    <summary><strong>{script.name}</strong><span className="muted">{languages[script.language]} · {fmt(script.created_at)}</span></summary>
    {open && <div className="asset-script-body">
      <details className="asset-script-code"><summary>Script text</summary><pre>{script.script_text}</pre></details>
      <div className="list-toolbar"><h3>Execution results{query.data ? ` (${query.data.total})` : ''}</h3>{canManage && <div className="actions">
        {script.language === 'inventory_check' && <button className="primary" disabled={evaluating} onClick={evaluate}>{evaluating ? 'Checking…' : 'Run check'}</button>}
        {!adding && <button onClick={() => setAdding(true)}>Import result</button>}
      </div>}</div>
      {evaluationError && <div className="alert error" role="alert">{evaluationError}</div>}
      {adding && <ResultForm path={path} onCancel={() => setAdding(false)} onSaved={() => { setAdding(false); setOffset(0); void client.invalidateQueries({ queryKey: key }); }} />}
      {query.isLoading && <Loader />}
      {query.isError && <div className="alert error" role="alert">{query.error.message}</div>}
      {query.data?.items.length === 0 && <p className="muted">No saved results.</p>}
      {query.data?.items.map(result => <details className="asset-script-result" key={result.id}>
        <summary><span className={statusClass(result.status)}>{formatStatus(result.status)}</span><strong>{fmt(result.executed_at)}</strong><span className="muted">{result.source} · Exit code {result.exit_code ?? '—'}</span></summary>
        <div className="asset-script-body"><p className="muted">Saved {fmt(result.created_at)}</p><h4>stdout</h4><pre>{result.stdout || '—'}</pre><h4>stderr</h4><pre>{result.stderr || '—'}</pre></div>
      </details>)}
      {query.data && <PageButtons offset={offset} size={resultPageSize} total={query.data.total} onChange={setOffset} />}
    </div>}
  </details>;
}

export function AssetScripts({ assetId }: { assetId: number }) {
  const canManage = useAccess('assets:manage');
  const client = useQueryClient();
  const [adding, setAdding] = useState(false);
  const [offset, setOffset] = useState(0);
  const path = `/assets/${assetId}/scripts`;
  const key = ['asset-scripts', assetId];
  const query = useQuery({ queryKey: [...key, offset], queryFn: () => api<Page<Script>>(`${path}?limit=${scriptPageSize}&offset=${offset}`) });
  return <section className="asset-scripts">
    <div className="list-toolbar"><h3>Scripts{query.data ? ` (${query.data.total})` : ''}</h3>{canManage && !adding && <button className="primary" onClick={() => setAdding(true)}>Add script</button>}</div>
    {adding && <ScriptForm path={path} onCancel={() => setAdding(false)} onSaved={() => { setAdding(false); setOffset(0); void client.invalidateQueries({ queryKey: key }); }} />}
    {query.isLoading && <Loader />}
    {query.isError && <div className="alert error" role="alert">{query.error.message}</div>}
    {query.data?.items.length === 0 && <p className="muted">No scripts saved for this asset.</p>}
    {query.data?.items.map(script => <ScriptHistory key={script.id} assetId={assetId} script={script} canManage={canManage} />)}
    {query.data && <PageButtons offset={offset} size={scriptPageSize} total={query.data.total} onChange={setOffset} />}
  </section>;
}
