import { useEffect, useState } from 'react';
import { api } from '../../api/client';
import { Field } from './Field';

export function ProjectSelect({ selected, onChange }: {
  selected: string;
  onChange: (project: string) => void;
}) {
  const [projects, setProjects] = useState<string[]>();
  const [error, setError] = useState('');

  useEffect(() => {
    let current = true;
    api<{ items: { name: string }[] }>('/assets/projects').then(({ items }) => {
      if (current) setProjects(items.map((item) => item.name));
    }).catch((e) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, []);

  const available = [...new Set([...(projects ?? []), ...(selected ? [selected] : [])])];
  return <Field label="Project">
    <select value={selected} onChange={(e) => onChange(e.target.value)}>
      <option value="">No project</option>
      {available.map((name) => <option key={name} value={name}>{name}</option>)}
    </select>
    {error ? <small role="alert" className="danger-text">{error}</small> :
      projects?.length === 0 ? <small className="muted">No projects yet. Create one in Projects.</small> : null}
  </Field>;
}
