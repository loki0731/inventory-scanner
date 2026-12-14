import { useEffect, useState } from 'react';
import { api } from '../../api/client';

export function ProjectPicker({ selected, onChange }: {
  selected: string[];
  onChange: (projects: string[]) => void;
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

  const available = [...new Set([...(projects ?? []), ...selected])];
  return <fieldset className="task-choice-picker full">
    <legend>Projects</legend>
    {error && <div className="alert error" role="alert">{error}</div>}
    {!projects && !error && <small className="muted">Loading projects…</small>}
    {projects && !available.length && <small className="muted">No projects yet. Create one in Projects.</small>}
    {available.length > 0 && <div className="task-choice-options">
      {available.map((name) => {
        const checked = selected.includes(name);
        return <label key={name}>
          <input type="checkbox" checked={checked} disabled={!checked && selected.length >= 50}
            onChange={(e) => onChange(e.target.checked ? [...selected, name] : selected.filter((item) => item !== name))} />
          <span>{name}</span>
        </label>;
      })}
    </div>}
  </fieldset>;
}
