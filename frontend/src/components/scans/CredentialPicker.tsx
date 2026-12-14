import { useEffect, useState } from 'react';
import { api } from '../../api/client';
import { Credential, ScanTask } from '../../types';
import { Field } from '../common/Field';

const PAGE_SIZE = 500;

export function CredentialPicker({ platform, selected, onChange }: {
  platform: ScanTask['platform'];
  selected: number[];
  onChange: (ids: number[]) => void;
}) {
  const [credentials, setCredentials] = useState<Credential[]>();
  const [error, setError] = useState('');

  useEffect(() => {
    let current = true;
    async function load() {
      const records: Credential[] = [];
      for (let offset = 0; current; offset += PAGE_SIZE) {
        const { items, total } = await api<{ items: Credential[]; total: number }>(
          `/credentials?limit=${PAGE_SIZE}&offset=${offset}`,
        );
        records.push(...items);
        if (!items.length || records.length >= total || items.length < PAGE_SIZE) break;
      }
      if (current) setCredentials(records);
    }
    load().catch((e) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, []);

  const items = credentials ?? [];
  const isCompatible = (item: Credential) => (item.type === 'winrm_password') === (platform === 'windows');
  return <div className="full task-credential-select">
    <Field label="Credentials">
      <select value="" disabled={!items.length} onChange={(e) => {
        if (e.target.value) onChange([...selected, Number(e.target.value)]);
      }}>
        <option value="">{error ? 'Credentials unavailable' : !credentials ? 'Loading credentials…' :
          items.length ? 'Add credential' : 'No credentials available'}</option>
        {[false, true].map((windows) => {
          const group = items.filter((item) => (item.type === 'winrm_password') === windows);
          return group.length > 0 && <optgroup key={String(windows)} label={windows ? 'Windows / WinRM' : 'Linux / SSH'}
            disabled={(platform === 'windows') !== windows}>
            {group.map((item) => <option key={item.id} value={item.id}
              disabled={!isCompatible(item) || selected.includes(item.id)}>
              {item.name} · {item.username}{item.project ? ` · ${item.project}` : ''}
            </option>)}
          </optgroup>;
        })}
      </select>
    </Field>
    {error && <small className="danger-text" role="alert">{error}</small>}
    {selected.length > 0 && <div className="asset-labels membership-list">
      {selected.map((id) => {
        const name = items.find((item) => item.id === id)?.name ?? `Credential #${id}`;
        return <button key={id} type="button" className="project-chip" aria-label={`Remove credential ${name}`}
          onClick={() => onChange(selected.filter((value) => value !== id))}>{name} ×</button>;
      })}
    </div>}
  </div>;
}
