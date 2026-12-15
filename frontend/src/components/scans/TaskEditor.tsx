import { FormEvent, useState } from 'react';
import { api } from '../../api/client';
import { CollectionProfile, ScanTask } from '../../types';
import { parseLabels, weekdays } from '../../utils/format';
import { Field } from '../common/Field';
import { Modal } from '../common/Modal';
import { CredentialPicker } from './CredentialPicker';
import { ProjectSelect } from '../common/ProjectSelect';

export function TaskEditor({ task, onClose, onSaved }: {
  task?: ScanTask;
  onClose: () => void;
  onSaved: (task: ScanTask) => void;
}) {
  const [name, setName] = useState(task?.name ?? '');
  const [targets, setTargets] = useState(task?.targets ?? '');
  const [platform, setPlatform] = useState(task?.platform ?? 'windows');
  const [credentialsByPlatform, setCredentialsByPlatform] = useState<Record<ScanTask['platform'], number[]>>(() => ({
    linux: [], windows: [],
    ...(task ? { [task.platform]: task.credential_ids ?? (task.credential_id == null ? [] : [task.credential_id]) } : {}),
  }));
  const credentialIds = credentialsByPlatform[platform];
  const [project, setProject] = useState(task?.projects[0] ?? '');
  const [tags, setTags] = useState(task?.tags.join(', ') ?? '');
  const [profile, setProfile] = useState<CollectionProfile>(task?.profile || 'full_inventory');
  const [segment, setSegment] = useState(task?.segment || 'default');
  const [paths, setPaths] = useState(task?.portable_paths?.join('\n') || '');
  const [maxConcurrent, setMaxConcurrent] = useState(task?.max_concurrent || 5);
  const [scheduleEnabled, setScheduleEnabled] = useState(Boolean(task?.schedule));
  const [schedule, setSchedule] = useState(task?.schedule ?? {
    weekday: 0, time: '02:00', timezone: Intl.DateTimeFormat().resolvedOptions().timeZone || 'UTC',
  });
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');

  async function submit(event: FormEvent) {
    event.preventDefault();
    setPending(true);
    setError('');
    try {
      const updated = await api<ScanTask>(task ? `/scan-tasks/${task.id}` : '/scan-tasks', {
        method: task ? 'PUT' : 'POST',
        body: JSON.stringify({
          name, targets, platform, credential_ids: credentialIds,
          profile, segment, schedule: scheduleEnabled ? schedule : null, max_concurrent: maxConcurrent,
          portable_paths: paths.split('\n').map((path) => path.trim()).filter(Boolean),
          projects: project ? [project] : [], tags: parseLabels(tags),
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
          <select value={platform} onChange={(e) => setPlatform(e.target.value as ScanTask['platform'])}>
            <option value="linux">Linux / SSH</option>
            <option value="windows">Windows / WinRM</option>
          </select>
        </Field>
        <Field label="Collection profile">
          <select value={profile} onChange={(e) => setProfile(e.target.value as CollectionProfile)}>
            <option value="full_inventory">Full inventory</option>
            <option value="software_inventory">Software inventory</option>
            <option value="connection_check">Connection check</option>
            <option value="discovery">Credentialed discovery</option>
          </select>
        </Field>
        <Field label="Network segment">
          <input required maxLength={100} value={segment} onChange={(e) => setSegment(e.target.value)} />
        </Field>
        <Field label="Concurrent targets">
          <input type="number" min={1} max={50} required value={maxConcurrent} onChange={(e) => setMaxConcurrent(Number(e.target.value))} />
        </Field>
        {platform === 'windows' && <Field label="Portable software paths (one per line)" full>
          <textarea rows={2} value={paths} onChange={(e) => setPaths(e.target.value)} />
        </Field>}
        <label className="check full">
          <input type="checkbox" checked={scheduleEnabled} onChange={(e) => setScheduleEnabled(e.currentTarget.checked)} />
          Weekly schedule
        </label>
        {scheduleEnabled && <>
          <Field label="Day">
            <select value={schedule.weekday} onChange={(e) => setSchedule({ ...schedule, weekday: Number(e.target.value) })}>
              {weekdays.map((day, index) =>
                <option key={day} value={index}>{day}</option>)}
            </select>
          </Field>
          <Field label="Time">
            <input type="time" required value={schedule.time} onChange={(e) => setSchedule({ ...schedule, time: e.target.value })} />
          </Field>
          <Field label="Time zone">
            <input required value={schedule.timezone} onChange={(e) => setSchedule({ ...schedule, timezone: e.target.value })} />
          </Field>
        </>}
        <CredentialPicker platform={platform} selected={credentialIds}
          onChange={(ids) => setCredentialsByPlatform((previous) => ({ ...previous, [platform]: ids }))} />
        <ProjectSelect selected={project} onChange={setProject} />
        {task && task.projects.length > 1 && <small className="muted full">Saving keeps the selected project only.</small>}
        <Field label="Tags (comma-separated)">
          <input value={tags} onChange={(e) => setTags(e.target.value)} />
        </Field>
        {error && <div className="alert error full" role="alert">{error}</div>}
        <div className="modal-actions full">
          <button type="button" onClick={onClose}>Cancel</button>
          <button className="primary" disabled={pending || (!task && !credentialIds.length)}>
            {pending ? (task ? 'Saving…' : 'Queuing…')
              : task ? 'Save changes' : 'Create and run'}
          </button>
        </div>
      </form>
    </Modal>
  );
}
