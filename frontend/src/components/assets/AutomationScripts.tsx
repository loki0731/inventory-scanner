import { Fragment, FormEvent, useEffect, useState } from 'react';
import { useAccess } from '../../auth/access';
import { api } from '../../api/client';
import { Asset, AutomationScript, Credential, ScriptRun } from '../../types';
import { fmt, formatStatus, statusClass } from '../../utils/format';
import { repairWindowsOutput } from '../../utils/repairWindowsOutput';
import { Field } from '../common/Field';
import { Modal } from '../common/Modal';

function RunOutput({ run, windows }: { run: ScriptRun; windows: boolean }) {
  const [original, setOriginal] = useState(false);
  const output = windows && run.output ? repairWindowsOutput(run.output) : run.output;
  const error = windows && run.error ? repairWindowsOutput(run.error) : run.error;

  return <>
    {(output !== run.output || error !== run.error) && <label className="check">
      <input type="checkbox" checked={original} onChange={(event) => setOriginal(event.target.checked)} />
      Show original text (CP866 correction)
    </label>}
    {output && <pre className="code-output">{original ? run.output : output}</pre>}
    {error && <pre className="code-output danger-text">{original ? run.error : error}</pre>}
  </>;
}

function ScriptEditor({ platform, script, onClose, onSaved }: {
  platform: Asset['platform']; script?: AutomationScript;
  onClose: () => void; onSaved: (script: AutomationScript) => void;
}) {
  const [name, setName] = useState(script?.name ?? '');
  const [description, setDescription] = useState(script?.description ?? '');
  const [content, setContent] = useState(script?.content ?? '');
  const [timeout, setTimeoutValue] = useState(script?.timeout ?? 60);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');

  async function submit(event: FormEvent) {
    event.preventDefault();
    setPending(true);
    setError('');
    try {
      const saved = await api<AutomationScript>(
        script ? `/automation-scripts/${script.id}` : '/automation-scripts',
        {
          method: script ? 'PUT' : 'POST',
          body: JSON.stringify(script
            ? { name, description: description || null, content, timeout }
            : { name, description: description || null, platform, interpreter: platform === 'windows' ? 'powershell' : 'shell', content, timeout }),
        },
      );
      onSaved(saved);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending(false);
    }
  }

  return (
    <Modal title={script ? 'Edit script' : 'New script'} onClose={onClose}>
      <form className="form-grid" onSubmit={submit}>
        <Field label="Name" full>
          <input required maxLength={160} value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label="Description" full>
          <input maxLength={1000} value={description} onChange={(e) => setDescription(e.target.value)} />
        </Field>
        <Field label={platform === 'windows' ? 'PowerShell script' : 'Shell script'} full>
          <textarea required rows={8} maxLength={65536} className="code-input"
            value={content} onChange={(e) => setContent(e.target.value)} />
        </Field>
        <Field label="Timeout (seconds)">
          <input type="number" min={5} max={900} required value={timeout}
            onChange={(e) => setTimeoutValue(Number(e.target.value))} />
        </Field>
        {error && <div className="alert error full" role="alert">{error}</div>}
        <div className="modal-actions full">
          <button type="button" onClick={onClose}>Cancel</button>
          <button className="primary" disabled={pending}>{pending ? 'Saving…' : 'Save script'}</button>
        </div>
      </form>
    </Modal>
  );
}

export function AutomationScripts({ asset }: { asset: Asset }) {
  const canManage = useAccess('automation:manage');
  const [scripts, setScripts] = useState<AutomationScript[]>();
  const [runs, setRuns] = useState<ScriptRun[]>();
  const [credentials, setCredentials] = useState<Credential[]>();
  const [selectedScript, setSelectedScript] = useState<number | ''>('');
  const [credentialOverride, setCredentialOverride] = useState<number | ''>('');
  const [running, setRunning] = useState(false);
  const [error, setError] = useState('');
  const [editing, setEditing] = useState<AutomationScript | 'new' | null>(null);
  const [expanded, setExpanded] = useState<number | null>(null);

  function load() {
    api<{ items: AutomationScript[] }>(`/automation-scripts?platform=${asset.platform}&limit=200`)
      .then((data) => setScripts(data.items)).catch((e: Error) => setError(e.message));
    api<{ items: ScriptRun[] }>(`/assets/${asset.id}/script-runs?limit=20`)
      .then((data) => setRuns(data.items)).catch((e: Error) => setError(e.message));
  }

  useEffect(() => {
    load();
    api<{ items: Credential[] }>('/credentials?limit=500')
      .then((data) => setCredentials(data.items.filter((item) =>
        (item.type === 'winrm_password') === (asset.platform === 'windows'))))
      .catch(() => undefined);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [asset.id, asset.platform]);

  async function run() {
    if (!selectedScript) return;
    setRunning(true);
    setError('');
    try {
      const result = await api<ScriptRun>(`/assets/${asset.id}/script-runs`, {
        method: 'POST',
        body: JSON.stringify({ script_id: selectedScript, credential_id: credentialOverride || undefined }),
      });
      setRuns((prev) => [result, ...(prev ?? [])]);
      setExpanded(result.id);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setRunning(false);
    }
  }

  return (
    <section className="subsection">
      <h3>Automation scripts</h3>
      {error && <div className="alert error" role="alert">{error}</div>}
      {canManage && <div className="form-grid">
        <Field label="Script">
          <select value={selectedScript} onChange={(e) => setSelectedScript(e.target.value ? Number(e.target.value) : '')}>
            <option value="">{scripts ? 'Choose a script' : 'Loading…'}</option>
            {scripts?.map((s) => <option key={s.id} value={s.id}>{s.name}{s.built_in ? ' (built-in)' : ''}</option>)}
          </select>
        </Field>
        <Field label="Credential (defaults to the asset's)">
          <select value={credentialOverride} onChange={(e) => setCredentialOverride(e.target.value ? Number(e.target.value) : '')}>
            <option value="">Use asset credential{asset.credential_id ? ` (#${asset.credential_id})` : ' — none assigned'}</option>
            {credentials?.map((c) => <option key={c.id} value={c.id}>{c.name} · {c.username}</option>)}
          </select>
        </Field>
        <div className="modal-actions full">
          <button type="button" onClick={() => setEditing('new')}>New script</button>
          <button className="primary" type="button" disabled={!selectedScript || running} onClick={run}>
            {running ? 'Running…' : 'Run now'}
          </button>
        </div>
      </div>}

      <div className="table-wrap">
      <table>
        <thead><tr><th>Script</th><th>Status</th><th>Started</th><th>Exit</th><th /></tr></thead>
        <tbody>
          {runs?.length ? runs.map((r) => <Fragment key={r.id}>
            <tr>
              <td>{r.script_name}</td>
              <td><span className={statusClass(r.status)}>{formatStatus(r.status)}</span></td>
              <td>{fmt(r.started_at)}</td>
              <td>{r.exit_code ?? '—'}</td>
              <td><button type="button" onClick={() => setExpanded(expanded === r.id ? null : r.id)}>
                {expanded === r.id ? 'Hide' : 'Output'}
              </button></td>
            </tr>
            {expanded === r.id && <tr><td colSpan={5}>
              <RunOutput run={r} windows={asset.platform === 'windows'} />
            </td></tr>}
          </Fragment>) : <tr><td colSpan={5} className="muted">No scripts run yet for this asset</td></tr>}
        </tbody>
      </table>
      </div>

      {editing && <ScriptEditor platform={asset.platform}
        script={editing === 'new' ? undefined : editing}
        onClose={() => setEditing(null)}
        onSaved={() => { setEditing(null); load(); }} />}
    </section>
  );
}
