import { FormEvent, useState } from 'react';
import { api } from '../../api/client';
import { CollectionProfile, DiscoveryRun, ScanTask } from '../../types';
import { fmt, parseLabels, statusClass, weekdays } from '../../utils/format';
import { Field } from '../common/Field';
import { Modal } from '../common/Modal';
import { CredentialPicker } from './CredentialPicker';
import { ProjectSelect } from '../common/ProjectSelect';

// "Host discovery" — не профиль ScanTask (не требует креденшлов/актива):
// при выборе этого типа форма отправляется в /discovery-runs, а не в
// /scan-tasks, и результат показывается прямо в этом же модальном окне.
const isHostDiscovery = (profile: CollectionProfile) => profile === 'host_discovery';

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
  const [discoveryResult, setDiscoveryResult] = useState<DiscoveryRun>();

  async function submit(event: FormEvent) {
    event.preventDefault();
    setPending(true);
    setError('');
    try {
      if (isHostDiscovery(profile)) {
        const run = await api<DiscoveryRun>('/discovery-runs', {
          method: 'POST',
          body: JSON.stringify({ name: name || null, targets }),
        });
        setDiscoveryResult(run);
        return;
      }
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

  if (discoveryResult) {
    return (
      <Modal title={discoveryResult.name || `Discovery run #${discoveryResult.id}`} onClose={onClose}>
        <DiscoveryResultView run={discoveryResult} />
        <div className="modal-actions">
          <button className="primary" onClick={onClose}>Close</button>
        </div>
      </Modal>
    );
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
        <Field label="Task type">
          <select value={profile} onChange={(e) => setProfile(e.target.value as CollectionProfile)}>
            <option value="host_discovery">1 · Host discovery (nmap -sn, no credentials)</option>
            <option value="full_inventory">2 · Inventory — full</option>
            <option value="software_inventory">2 · Inventory — software only</option>
            <option value="discovery">2 · Inventory — credentialed discovery</option>
            <option value="connection_check">2 · Inventory — connection check</option>
            <option value="vulnerability_scan">3 · Vulnerability scan (stub — same as full inventory for now)</option>
          </select>
        </Field>
        {isHostDiscovery(profile) ? (
          <p className="muted full" style={{ marginTop: -8 }}>
            Unauthenticated liveness sweep only — finds which addresses respond, without
            credentials or asset creation. A suspiciously high hit-rate across a range is
            re-verified with a targeted TCP probe to filter out false positives (a firewall or
            load balancer answering ping for every address in the range).
          </p>
        ) : profile === 'vulnerability_scan' && (
          <p className="muted full" style={{ marginTop: -8 }}>
            Collects the same data as a full inventory scan. CVE Monitor export is not yet
            customized for this profile — the existing automatic snapshot delivery applies as-is.
          </p>
        )}
        {!isHostDiscovery(profile) && <>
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
        </>}
        {error && <div className="alert error full" role="alert">{error}</div>}
        <div className="modal-actions full">
          <button type="button" onClick={onClose}>Cancel</button>
          <button className="primary" disabled={pending || (!task && !isHostDiscovery(profile) && !credentialIds.length)}>
            {pending ? (task ? 'Saving…' : 'Queuing…')
              : task ? 'Save changes' : isHostDiscovery(profile) ? 'Run discovery' : 'Create and run'}
          </button>
        </div>
      </form>
    </Modal>
  );
}

function DiscoveryResultView({ run }: { run: DiscoveryRun }) {
  return (
    <div>
      <p>
        <span className={statusClass(run.status)}>{run.status}</span>
        {' · '}{run.alive_count} / {run.total} alive{' · '}started {fmt(run.started_at)}
      </p>
      {run.false_positive_guard && (
        <div className="alert" role="status" style={{ marginBottom: 12 }}>
          Most of this range answered ping, which looks like a device responding on behalf of
          every address — hosts without a stronger signal (ARP/SYN-ACK/RST) were re-verified with
          a targeted TCP probe before being counted as alive.
        </div>
      )}
      {run.error && <div className="alert error" role="alert">{run.error}</div>}
      {run.results && (
        <table>
          <thead><tr><th>IP address</th><th>Status</th><th>Reason</th></tr></thead>
          <tbody>
            {run.results.map((item) => (
              <tr key={item.ip_address}>
                <td>{item.ip_address}</td>
                <td><span className={statusClass(item.alive ? 'success' : 'never-scanned')}>
                  {item.alive ? 'Alive' : 'No response'}
                </span></td>
                <td className="cell-meta">{item.reason || '—'}{item.rechecked ? ' (TCP-confirmed)' : ''}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
