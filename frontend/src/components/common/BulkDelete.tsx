import { useState } from 'react';
import { api } from '../../api/client';
import { Modal } from './Modal';

export type DeleteItem = { id: number; label: string };
export type RowSelection = {
  selected: ReadonlyMap<number, DeleteItem>;
  toggle: (items: DeleteItem[], checked: boolean) => void;
};

export function useRowSelection() {
  const [selected, setSelected] = useState(new Map<number, DeleteItem>());
  function toggle(items: DeleteItem[], checked: boolean) {
    setSelected((previous) => {
      const next = new Map(previous);
      for (const item of items) {
        if (checked) next.set(item.id, item);
        else next.delete(item.id);
      }
      return next;
    });
  }
  return { selected, toggle, clear: () => setSelected(new Map()) };
}

export function PageSelection({ items, selection }: { items: DeleteItem[]; selection: RowSelection }) {
  const count = items.filter(({ id }) => selection.selected.has(id)).length;
  return <th scope="col" className="bulk-select-cell">
    <input type="checkbox" aria-label="Select this page" checked={items.length > 0 && count === items.length}
      disabled={!items.length} ref={(input) => { if (input) input.indeterminate = count > 0 && count < items.length; }}
      onChange={(event) => selection.toggle(items, event.currentTarget.checked)} />
  </th>;
}

export function ItemSelection({ item, selection }: { item: DeleteItem; selection: RowSelection }) {
  return <input type="checkbox" className="bulk-select" aria-label={'Select ' + item.label}
    checked={selection.selected.has(item.id)} onChange={(event) => selection.toggle([item], event.currentTarget.checked)} />;
}

export function BulkDelete({ selection, resource, path, consequence, onDeleted }: {
  selection: ReturnType<typeof useRowSelection>;
  resource: string;
  path: (id: number) => string;
  consequence: string;
  onDeleted: (items: DeleteItem[]) => void | Promise<void>;
}) {
  const [confirmation, setConfirmation] = useState<DeleteItem[]>();
  const [progress, setProgress] = useState<number>();
  const [failures, setFailures] = useState<{ item: DeleteItem; reason: string }[]>([]);
  const [message, setMessage] = useState('');
  const pending = progress !== undefined;

  async function remove() {
    if (!confirmation?.length || pending) return;
    const succeeded: DeleteItem[] = [];
    const failed: typeof failures = [];
    setFailures([]);
    setProgress(0);
    for (const [index, item] of confirmation.entries()) {
      try {
        await api(path(item.id), { method: 'DELETE' });
        succeeded.push(item);
      } catch (error) {
        failed.push({ item, reason: (error as Error).message });
      }
      setProgress(index + 1);
    }
    selection.toggle(succeeded, false);
    setFailures(failed);
    setConfirmation(undefined);
    setMessage(succeeded.length ? 'Deleted ' + succeeded.length + ' of ' + confirmation.length + ' selected.' : '');
    try {
      if (succeeded.length) await onDeleted(succeeded);
    } finally {
      setProgress(undefined);
    }
  }

  return <>
    {selection.selected.size > 0 && <div className="list-toolbar bulk-actions">
      <span>{selection.selected.size} selected</span>
      <button type="button" disabled={pending} onClick={selection.clear}>Clear selection</button>
      <button type="button" className="danger-text" disabled={pending}
        onClick={() => setConfirmation([...selection.selected.values()])}>Delete selected</button>
    </div>}
    {message && <div className="list-toolbar" role="status">{message}</div>}
    {failures.length > 0 && <div className="alert error" role="alert">
      <strong>Could not delete {failures.length} selected.</strong>
      <ul>{failures.map(({ item, reason }) => <li key={item.id}>{item.label} · {reason}</li>)}</ul>
      <button type="button" onClick={() => setFailures([])}>Dismiss</button>
    </div>}
    {confirmation && <Modal title={'Delete selected ' + resource} onClose={() => { if (!pending) setConfirmation(undefined); }}>
      <div className="bulk-confirmation">
        <p>Delete {confirmation.length} selected?</p>
        <p>{consequence}</p>
        <ul>{confirmation.map((item) => <li key={item.id}>{item.label}</li>)}</ul>
        <div className="modal-actions">
          <button type="button" onClick={() => setConfirmation(undefined)} disabled={pending}>Cancel</button>
          <button type="button" className="danger-text" disabled={pending} onClick={() => void remove()}>
            {pending ? 'Deleting ' + progress + ' / ' + confirmation.length + '…' : 'Delete selected'}
          </button>
        </div>
      </div>
    </Modal>}
  </>;
}
