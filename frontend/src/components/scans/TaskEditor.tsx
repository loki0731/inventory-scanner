import { FormEvent, useEffect, useState } from 'react';
import { api } from '../../api/client';
import { Credential, ScanTask } from '../../types';
import { parseLabels } from '../../utils/format';
import { Field } from '../common/Field';
import { Modal } from '../common/Modal';

export function TaskEditor({ task, onClose, onSaved }: {
  task?: ScanTask;
  onClose: () => void;
  onSaved: (task: ScanTask) => void;
}) {
  const [credentials, setCredentials] = useState<Credential[]>([]);
  const [name, setName] = useState(task?.name ?? '');
  const [targets, setTargets] = useState(task?.targets ?? '');
  const [platform, setPlatform] = useState(task?.platform ?? 'windows');
  const [credential, setCredential] = useState(task ? String(task.credential_id) : '');
  const [projects, setProjects] = useState(task?.projects.join(', ') ?? '');
  const [tags, setTags] = useState(task?.tags.join(', ') ?? '');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    api<{ items: Credential[] }>('/credentials?limit=500')
      .then(({ items }) => setCredentials(items)).catch((error) => setError(error.message));
  }, []);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setPending(true);
    setError('');
    try {
      const updated = await api<ScanTask>(task ? `/scan-tasks/${task.id}` : '/scan-tasks', {
        method: task ? 'PUT' : 'POST',
        body: JSON.stringify({
          name, targets, platform, credential_id: Number(credential),
          projects: parseLabels(projects), tags: parseLabels(tags),
        }),
      });
      onSaved(updated);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending(false);
    }
  }

  return (
    <Modal title={task ? 'Edit scan task' : 'New scan task'} onClose={onClose}>
      <form className="form-grid" onSubmit={submit}>
        <Field label="Task name" full>
          <input required maxLength={160} value={name} onChange={(e) => setName(e.target.value)} />
        </Field>
        <Field label="IP addresses and CIDRs separated by whitespace" full>
          <textarea required rows={4} maxLength={65536} placeholder="10.10.10.0/24 10.10.20.5" value={targets} onChange={(e) => setTargets(e.target.value)} />
        </Field>
        <Field label="Platform">
          <select value={platform} onChange={(e) => { setPlatform(e.target.value as ScanTask['platform']); setCredential(''); }}>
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
        {error && <div className="alert error full" role="alert">{error}</div>}
        <div className="modal-actions full">
          <button type="button" onClick={onClose}>Cancel</button>
          <button className="primary" disabled={pending}>{task ? 'Save changes' : 'Create and run'}</button>
        </div>
      </form>
    </Modal>
  );
}
