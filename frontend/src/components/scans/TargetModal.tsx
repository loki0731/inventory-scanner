import { FormEvent, useEffect, useState } from 'react';
import { api } from '../../api/client';
import { Asset } from '../../types';
import { Field } from '../common/Field';
import { Modal } from '../common/Modal';
import { weekdays } from '../../utils/format';
import { CredentialPicker } from './CredentialPicker';
import { ProjectSelect } from '../common/ProjectSelect';

export function TargetModal({ mode, asset, onClose, onSaved }: {
  mode: 'run' | 'schedule';
  asset?: Asset;
  onClose: () => void;
  onSaved: (scanId?: number) => void;
}) {
  const [query, setQuery] = useState('');
  const [results, setResults] = useState<Asset[]>([]);
  const [total, setTotal] = useState(0);
  const [selected, setSelected] = useState(asset);
  const [credentialIds, setCredentialIds] = useState<number[]>(asset?.credential_id ? [asset.credential_id] : []);
  const [project, setProject] = useState('');
  const [weekday, setWeekday] = useState(asset?.schedule?.weekday ?? 0);
  const [time, setTime] = useState(asset?.schedule?.time ?? '09:00');
  const [timezone, setTimezone] = useState(asset?.schedule?.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone);
  const [enabled, setEnabled] = useState(asset?.enabled ?? true);
  const [error, setError] = useState('');
  const [pending, setPending] = useState(false);

  useEffect(() => {
    if (asset) return;
    let active = true;
    const timer = setTimeout(() => {
      const params = new URLSearchParams({ q: query.trim(), limit: '25' });
      api<{ items: Asset[]; total: number }>(`/assets?${params}`).then(({ items, total }) => {
        if (active) { setResults(items); setTotal(total); }
      }).catch((e) => { if (active) setError(e.message); });
    }, 180);
    return () => { active = false; clearTimeout(timer); };
  }, [asset, query]);

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!selected || pending) return;
    setError('');
    setPending(true);
    try {
      if (mode === 'run') {
        const task = await api<{ id: number }>('/scan-tasks', {
          method: 'POST',
          body: JSON.stringify({
            name: `Inventory · ${selected.hostname}`.slice(0, 160),
            targets: selected.ip_address, platform: selected.platform,
            credential_ids: credentialIds, projects: project ? [project] : [],
          }),
        });
        onSaved(task.id);
      } else {
        await api(`/assets/${selected.id}`, {
          method: 'PUT',
          body: JSON.stringify({ schedule: { weekday, time, timezone }, enabled }),
        });
        onSaved();
      }
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending(false);
    }
  }

  return (
    <Modal title={mode === 'run' ? 'Run asset scan' : asset ? 'Edit schedule' : 'Add schedule'} onClose={onClose}>
      <form className="form-grid" onSubmit={submit}>
        {asset ? <p className="full task-target">{asset.hostname} · {asset.ip_address}</p> : <>
          <Field label="Find an asset" full>
            <input type="search" value={query} placeholder="Hostname, IP or project" onChange={(e) => { setQuery(e.target.value); setSelected(undefined); }} />
          </Field>
          <Field label="Target asset" full>
            <select required value={selected?.id ?? ''} onChange={(e) => {
              const next = results.find((item) => item.id === Number(e.target.value));
              setSelected(next);
              setCredentialIds(next?.credential_id ? [next.credential_id] : []);
              if (next && mode === 'schedule') {
                setWeekday(next.schedule?.weekday ?? 0);
                setTime(next.schedule?.time ?? '09:00');
                setTimezone(next.schedule?.timezone ?? Intl.DateTimeFormat().resolvedOptions().timeZone);
                setEnabled(next.enabled);
              }
            }}>
              <option value="">{results.length ? 'Select an asset' : 'No matching assets'}</option>
              {results.map((item) => <option key={item.id} value={item.id}>
                {item.hostname === item.ip_address ? item.hostname : `${item.hostname} · ${item.ip_address}`}
              </option>)}
            </select>
            {total > results.length && <small className="muted">Showing the first {results.length} results. Refine the search to find other assets.</small>}
          </Field>
        </>}
        {mode === 'run' && selected && <>
          <CredentialPicker platform={selected.platform} selected={credentialIds} onChange={setCredentialIds} />
          <ProjectSelect selected={project} onChange={setProject} />
        </>}
        {mode === 'schedule' && <>
          <Field label="Day of week">
            <select value={weekday} onChange={(e) => setWeekday(Number(e.target.value))}>
              {weekdays.map((day, index) => <option key={day} value={index}>{day}</option>)}
            </select>
          </Field>
          <Field label="Time"><input type="time" required value={time} onChange={(e) => setTime(e.target.value)} /></Field>
          <Field label="Time zone" full><input required value={timezone} onChange={(e) => setTimezone(e.target.value)} /></Field>
          <label className="check full"><input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} /> Schedule enabled</label>
        </>}
        {error && <div className="alert error full" role="alert">{error}</div>}
        <div className="modal-actions full">
          <button type="button" onClick={onClose}>Cancel</button>
          <button className="primary" disabled={!selected || pending || (mode === 'run' && !credentialIds.length)}>{mode === 'run' ? 'Queue scan' : 'Save schedule'}</button>
        </div>
      </form>
    </Modal>
  );
}
