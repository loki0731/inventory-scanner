import { FormEvent, useEffect, useState } from 'react';
import { api } from '../../api/client';
import { Asset, Credential } from '../../types';
import { Modal } from '../common/Modal';
import { parseLabels } from '../../utils/format';
import { Field } from '../common/Field';

type FormState = {
  hostname: string;
  fqdn: string;
  ip_address: string;
  platform: 'linux' | 'windows';
  credential_id: string;
  projects: string[];
  tags: string;
  description: string;
  segment: string;
  portable_paths: string;
};

export function AssetModal({ asset, initialProject, onClose, onSaved }: { asset: Asset | null; initialProject?: string; onClose: () => void; onSaved: () => void }) {
  const [creds, setCreds] = useState<Credential[]>([]);
  const [projects, setProjects] = useState<string[]>([]);
  const [projectName, setProjectName] = useState('');
  const [form, setForm] = useState<FormState>(
    asset
      ? {
          hostname: asset.hostname,
          fqdn: asset.fqdn || '',
          ip_address: asset.ip_address,
          platform: asset.platform,
          credential_id: asset.credential_id ? String(asset.credential_id) : '',
          projects: initialProject && !asset.projects.includes(initialProject) ? [...asset.projects, initialProject] : asset.projects,
          tags: asset.tags.join(', '),
          description: asset.description || '',
          segment: asset.segment || 'default',
          portable_paths: asset.portable_paths?.join('\n') || '',
        }
      : {
          hostname: '', fqdn: '', ip_address: '', platform: 'linux', segment: 'default', portable_paths: '',
          credential_id: '', projects: initialProject ? [initialProject] : [], tags: '', description: '',
        }
  );
  const [err, setErr] = useState('');

  useEffect(() => {
    api<{ items: Credential[] }>('/credentials?limit=500').then((x) => setCreds(x.items)).catch(() => {});
    api<{ items: { name: string }[] }>('/assets/projects').then((x) => setProjects(x.items.map(({ name }) => name))).catch((e) => setErr(e.message));
  }, []);

  function addProject() {
    const name = projectName.trim();
    if (!name || form.projects.includes(name)) return;
    if (form.projects.length >= 50) { setErr('An asset can belong to at most 50 projects.'); return; }
    setForm({ ...form, projects: [...form.projects, name] });
    setProjectName('');
  }

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    try {
      const payload = {
        ...form,
        hostname: form.hostname.trim() || form.ip_address.trim(),
        fqdn: form.fqdn.trim() || null,
        credential_id: form.credential_id ? Number(form.credential_id) : null,
        tags: parseLabels(form.tags),
        portable_paths: form.portable_paths.split('\n').map((path) => path.trim()).filter(Boolean),
      };
      if (asset) await api(`/assets/${asset.id}`, { method: 'PUT', body: JSON.stringify(payload) });
      else await api('/assets', { method: 'POST', body: JSON.stringify(payload) });
      onSaved();
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Save failed');
    }
  };

  return (
    <Modal title={asset ? 'Edit asset' : 'Add asset'} onClose={onClose}>
      <form onSubmit={submit} className="form-grid">
        <Field label="Hostname">
          <input placeholder="Detected during scan" value={form.hostname} onChange={(e) => setForm({ ...form, hostname: e.target.value })} />
        </Field>
        <Field label="IP address">
          <input required value={form.ip_address} onChange={(e) => setForm({ ...form, ip_address: e.target.value })} />
        </Field>
        <Field label="Network segment">
          <input required maxLength={100} value={form.segment} onChange={(e) => setForm({ ...form, segment: e.target.value })} />
        </Field>
        {form.platform === 'windows' && <Field label="Portable software paths (one per line)" full>
          <textarea rows={2} placeholder="C:\Tools\VNC\vncviewer.exe"
            value={form.portable_paths} onChange={(e) => setForm({ ...form, portable_paths: e.target.value })} />
        </Field>}
        <Field label="FQDN">
          <input value={form.fqdn} onChange={(e) => setForm({ ...form, fqdn: e.target.value })} />
        </Field>
        <Field label="Platform">
          <select value={form.platform} onChange={(e) => setForm({ ...form, platform: e.target.value as 'linux' | 'windows' })}>
            <option value="linux">Linux / SSH</option>
            <option value="windows">Windows / WinRM</option>
          </select>
        </Field>
        <Field label="Credential">
          <select value={form.credential_id} onChange={(e) => setForm({ ...form, credential_id: e.target.value })}>
            <option value="">No credential</option>
            {creds.filter((item) => form.platform === 'windows' ? item.type === 'winrm_password' : item.type.startsWith('ssh_')).map((c) => <option key={c.id} value={c.id}>{c.name} · {c.type}</option>)}
          </select>
        </Field>
        <Field label="Project membership" full>
          <div className="asset-labels membership-list">
            {form.projects.map((name) => <button key={name} type="button" className="project-chip"
              aria-label={`Remove project ${name}`}
              onClick={() => setForm({ ...form, projects: form.projects.filter((project) => project !== name) })}>{name} ×</button>)}
          </div>
          <div className="membership-entry">
            <input aria-label="Project name" list="available-asset-projects" maxLength={100} value={projectName}
              placeholder="Choose or enter a project" onChange={(e) => setProjectName(e.target.value)}
              onKeyDown={(e) => { if (e.key === 'Enter' && projectName.trim()) { e.preventDefault(); addProject(); } }} />
            <datalist id="available-asset-projects">
              {projects.filter((name) => !form.projects.includes(name)).map((name) => <option key={name} value={name} />)}
            </datalist>
            <button type="button" disabled={!projectName.trim()} onClick={addProject}>Assign</button>
          </div>
        </Field>
        <Field label="Tags (comma-separated)">
          <input value={form.tags} onChange={(e) => setForm({ ...form, tags: e.target.value })} />
        </Field>
        <Field label="Description" full>
          <textarea rows={3} value={form.description} onChange={(e) => setForm({ ...form, description: e.target.value })} />
        </Field>
        {err && <div className="alert error full">{err}</div>}
        <div className="modal-actions full">
          <button type="button" onClick={onClose}>Cancel</button>
          <button className="primary">{asset ? 'Save changes' : 'Create asset'}</button>
        </div>
      </form>
    </Modal>
  );
}