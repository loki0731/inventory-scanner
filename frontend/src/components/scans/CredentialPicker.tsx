import { useEffect, useState } from 'react';
import { api } from '../../api/client';
import { Credential, ScanTask } from '../../types';

export function CredentialPicker({ platform, selected, onChange }: {
  platform: ScanTask['platform'];
  selected: number[];
  onChange: (ids: number[]) => void;
}) {
  const [credentials, setCredentials] = useState<Credential[]>();
  const [error, setError] = useState('');

  useEffect(() => {
    let current = true;
    api<{ items: Credential[] }>('/credentials?limit=500').then(({ items }) => {
      if (current) setCredentials(items);
    }).catch((e) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, []);

  const available = credentials?.filter((item) => (item.type === 'winrm_password') === (platform === 'windows'));
  return <fieldset className="task-credential-picker full">
    <legend>Credentials</legend>
    {error ? <div className="alert error" role="alert">{error}</div> :
      !available ? <small className="muted">Loading credentials…</small> :
      available.length === 0 ? <small className="muted">No credentials for this platform.</small> :
      <div className="task-credential-options">
        {available.map((item) => <label key={item.id}>
          <input type="checkbox" checked={selected.includes(item.id)} onChange={(e) => onChange(
            e.target.checked ? [...selected, item.id] : selected.filter((id) => id !== item.id),
          )} />
          <span>{item.name}</span>
        </label>)}
      </div>}
  </fieldset>;
}
