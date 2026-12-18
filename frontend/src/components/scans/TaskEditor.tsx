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
  const [credentialIds, setCredentialIds] = useState(task?.credential_ids ?? (task?.credential_id == null ? [] : [task.credential_id]));
  const [project, setProject] = useState(task?.projects[0] ?? '');
  const [tags, setTags] = useState(task?.tags.join(', ') ?? '');
  const [profile, setProfile] = useState<CollectionProfile>(task?.profile || 'full_inventory');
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
          name, targets, credential_ids: credentialIds,
          profile, schedule: scheduleEnabled ? schedule : null,
          segment: task?.segment, max_concurrent: task?.max_concurrent, portable_paths: task?.portable_paths,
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
        <Field label="Collection profile">
          <select value={profile} onChange={(e) => setProfile(e.target.value as CollectionProfile)}>
            <option value="full_inventory">Full inventory</option>
            <option value="software_inventory">Software inventory</option>
            <option value="connection_check">Connection check</option>
            <option value="discovery">Credentialed discovery</option>
          </select>
        </Field>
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
        <CredentialPicker selected={credentialIds} onChange={setCredentialIds} />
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
