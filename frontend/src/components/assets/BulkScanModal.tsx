import { FormEvent, useEffect, useState } from 'react';
import { api } from '../../api/client';
import { Credential } from '../../types';
import { parseLabels } from '../../utils/format';
import { Field } from '../common/Field';
import { Modal } from '../common/Modal';

type BulkResult = {
  queued: { scan_id: number }[];
  skipped: { ip_address: string; reason: string }[];
};

export function BulkScanModal({ onClose, onQueued }: { onClose: () => void; onQueued: () => void }) {
  const [credentials, setCredentials] = useState<Credential[]>([]);
  const [targets, setTargets] = useState('');
  const [platform, setPlatform] = useState('linux');
  const [credential, setCredential] = useState('');
  const [projects, setProjects] = useState('');
  const [tags, setTags] = useState('');
  const [pending, setPending] = useState(false);
  const [result, setResult] = useState<BulkResult>();
  const [error, setError] = useState('');

  useEffect(() => {
    api<{ items: Credential[] }>('/credentials?limit=500')
      .then(({ items }) => setCredentials(items))
      .catch((e) => setError(e.message));
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setPending(true);
    setError('');
    try {
      setResult(await api<BulkResult>('/assets/bulk-scan', {
        method: 'POST',
        body: JSON.stringify({
          targets, platform, credential_id: Number(credential),
          projects: parseLabels(projects), tags: parseLabels(tags),
        }),
      }));
      onQueued();
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Could not queue scans');
    } finally {
      setPending(false);
    }
  }

  return (
    <Modal title="Scan IPs and subnets" onClose={onClose}>
      {result ? (
        <div>
          <p>Queued {result.queued.length} scans. Skipped {result.skipped.length} addresses.</p>
          {result.skipped.length > 0 && <details>
            <summary>Skipped addresses</summary>
            <ul>{result.skipped.map((item) => <li key={item.ip_address}>{item.ip_address} · {item.reason}</li>)}</ul>
          </details>}
          <div className="modal-actions"><button onClick={onClose}>Close</button></div>
        </div>
      ) : (
        <form className="form-grid" onSubmit={submit}>
          <Field label="IP addresses and CIDRs separated by whitespace" full>
            <textarea required rows={4} placeholder="10.10.10.0/24 10.10.20.5" value={targets} onChange={(e) => setTargets(e.target.value)} />
          </Field>
          <Field label="Platform">
            <select value={platform} onChange={(e) => { setPlatform(e.target.value); setCredential(''); }}>
              <option value="linux">Linux / SSH</option>
              <option value="windows">Windows / WinRM</option>
            </select>
          </Field>
          <Field label="Credential">
            <select required value={credential} onChange={(e) => setCredential(e.target.value)}>
              <option value="">Select a credential</option>
              {credentials.filter((c) => (c.type === 'winrm_password') === (platform === 'windows'))
                .map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
            </select>
          </Field>
          <Field label="Projects (comma-separated)">
            <input value={projects} onChange={(e) => setProjects(e.target.value)} />
          </Field>
          <Field label="Tags (comma-separated)">
            <input value={tags} onChange={(e) => setTags(e.target.value)} />
          </Field>
          {error && <div className="alert error full">{error}</div>}
          <div className="modal-actions full">
            <button type="button" onClick={onClose}>Cancel</button>
            <button className="primary" disabled={pending}>Queue scans</button>
          </div>
        </form>
      )}
    </Modal>
  );
}
