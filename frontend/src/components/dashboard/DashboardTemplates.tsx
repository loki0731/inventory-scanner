import { useState } from 'react';
import { Modal } from '../common/Modal';

const labels = {
  overview: 'Overview metrics',
  scans: 'Recent scans',
  assets: 'Assets',
  actions: 'Quick actions',
};
export type Widget = keyof typeof labels;
const widgets = Object.keys(labels) as Widget[];

export type DashboardTemplate = { id: string; name: string; widgets: Widget[] };
type Preferences = { activeId: string; templates: DashboardTemplate[] };

export const defaultTemplate: DashboardTemplate = { id: 'default', name: 'Default dashboard', widgets };

export function readTemplates(key: string): Preferences {
  try {
    const saved = JSON.parse(localStorage.getItem(key) || '{}');
    const templates: DashboardTemplate[] = Array.isArray(saved.templates) ? saved.templates.flatMap((template) => {
      if (!template || typeof template.id !== 'string' || typeof template.name !== 'string' || !Array.isArray(template.widgets)) return [];
      const selected = [...new Set<Widget>(template.widgets.filter((id: Widget) => widgets.includes(id)))];
      return selected.length ? [{ id: template.id, name: template.name, widgets: selected }] : [];
    }) : [];
    return { activeId: typeof saved.activeId === 'string' ? saved.activeId : defaultTemplate.id, templates };
  } catch {
    return { activeId: defaultTemplate.id, templates: [] };
  }
}

export function TemplateEditor({ template, templates, available, onSave, onDelete, onClose }: {
  template: DashboardTemplate;
  templates: DashboardTemplate[];
  available: Widget[];
  onSave: (template: DashboardTemplate) => void;
  onDelete?: () => void;
  onClose: () => void;
}) {
  const [name, setName] = useState(template.name);
  const [selected, setSelected] = useState(() => template.widgets.filter((id) => available.includes(id)));
  const ordered = [...selected, ...available.filter((id) => !selected.includes(id))];
  const duplicate = [defaultTemplate, ...templates].some((entry) =>
    entry.id !== template.id && entry.name.toLowerCase() === name.trim().toLowerCase());

  function move(index: number, step: number) {
    const next = [...selected];
    [next[index], next[index + step]] = [next[index + step], next[index]];
    setSelected(next);
  }

  return <Modal title={template.id ? 'Edit dashboard template' : 'New dashboard template'} onClose={onClose}>
    <form className="dashboard-template-form" onSubmit={(event) => {
      event.preventDefault();
      if (!name.trim() || duplicate || !selected.length) return;
      const id = template.id || String(Date.now());
      onSave({ id, name: name.trim(), widgets: selected });
    }}>
      <label>Template name<input required value={name} onChange={(event) => setName(event.target.value)} maxLength={60} /></label>
      {duplicate && <small role="alert">This template name is already in use.</small>}
      <fieldset>
        <legend>Dashboard sections</legend>
        {ordered.map((id, index) => <div className="dashboard-template-widget" key={id}>
          <label className="check"><input type="checkbox" checked={selected.includes(id)} onChange={(event) =>
            setSelected(event.target.checked ? [...selected, id] : selected.filter((item) => item !== id))} />{labels[id]}</label>
          {index < selected.length && <div className="compact-actions">
            <button type="button" aria-label={'Move ' + labels[id] + ' up'} disabled={index === 0} onClick={() => move(index, -1)}>↑</button>
            <button type="button" aria-label={'Move ' + labels[id] + ' down'} disabled={index === selected.length - 1} onClick={() => move(index, 1)}>↓</button>
          </div>}
        </div>)}
      </fieldset>
      <div className="modal-actions">
        {onDelete && <button type="button" className="danger-text" onClick={() => {
          if (window.confirm(`Delete template “${template.name}”?`)) onDelete();
        }}>Delete template</button>}
        <button type="button" onClick={onClose}>Cancel</button>
        <button type="submit" className="primary" disabled={!name.trim() || duplicate || !selected.length}>Save template</button>
      </div>
    </form>
  </Modal>;
}
