import { useEffect, useState } from 'react';
import { api } from '../api/client';
import { Credential } from '../types';
import { useAccess } from '../auth/access';
import { useReload } from '../hooks/useReload';
import { CredentialModal } from '../components/credentials/CredentialModal';
import { Badge } from '../components/common/Badge';
import { sortRows, useTableSort } from '../components/common/SortHeading';
import { Empty } from '../components/common/Empty';
import { fmt } from '../utils/format';

const columns = [
  ['name', 'Name'], ['type', 'Type'], ['username', 'Username'], ['domain', 'Domain'],
  ['project', 'Project'], ['port', 'Port / TLS'], ['last_used_at', 'Last used'],
] as const;

export function Credentials() {
  const canManage = useAccess('credentials:manage');
  const [rows, setRows] = useState<Credential[]>([]);
  const { sort, heading } = useTableSort<(typeof columns)[number][0]>();
  const ordered = sortRows(rows, sort, (row, field) => {
    if (field === 'port') return (row.port ?? 0) * 2 + Number(row.type === 'winrm_password' && row.verify_tls);
    if (field === 'last_used_at') return row.last_used_at ? Date.parse(row.last_used_at) : undefined;
    return row[field];
  });
  const [modal, setModal] = useState(false);
  const [edit, setEdit] = useState<Credential | null>(null);
  const [err, setErr] = useState('');
  const [reload, bump] = useReload();

  const load = () => { api<{ items: Credential[] }>('/credentials?limit=500').then((x) => setRows(x.items)).catch((e) => setErr(e.message)); };
  useEffect(() => { load(); }, [reload]);

  async function remove(credential: Credential) {
    if (!confirm(`Delete credential "${credential.name}"? It will be unassigned from its assets. Saved tasks using it will need a replacement.`)) return;
    setErr('');
    try {
      await api(`/credentials/${credential.id}`, { method: 'DELETE' });
      bump();
    } catch (e) {
      setErr(e instanceof Error ? e.message : 'Delete failed');
    }
  }

  return (
    <>
      <div className="page-head">
        <div>
          <h2>Credentials <em>{rows.length}</em></h2>
          <p>Encrypted connection secrets for remote collection.</p>
        </div>
        {canManage && <button className="primary" onClick={() => { setEdit(null); setModal(true); }}>＋ Add credential</button>}
      </div>

      {err && <div className="alert error">{err}</div>}

      <section className="panel">
        <div className="table-wrap">
          <table>
            <thead>
              <tr>{columns.map(([field, label]) => heading(field, label))}<th aria-label="Actions" /></tr>
            </thead>
            <tbody>
              {ordered.map((c) => (
                <tr key={c.id}>
                  <td><strong>{c.name}</strong></td>
                  <td><Badge text={c.type} /></td>
                  <td>{c.username}</td>
                  <td>{c.domain || '—'}</td>
                  <td>{c.project || '—'}</td>
                  <td>{c.port || 'default'} {c.type === 'winrm_password' && <span className="muted">· {c.verify_tls ? 'TLS' : 'HTTP'}</span>}</td>
                  <td>{fmt(c.last_used_at)}</td>
                  <td>
                    {canManage && <div className="row-actions">
                      <button onClick={() => { setEdit(c); setModal(true); }}>Edit</button>
                      <button className="danger-text" onClick={() => remove(c)}>Delete</button>
                    </div>}
                  </td>
                </tr>
              ))}
              {!rows.length && <tr><td colSpan={8}><Empty text="No credentials configured" /></td></tr>}
            </tbody>
          </table>
        </div>
      </section>

      {modal && <CredentialModal credential={edit} onClose={() => setModal(false)} onSaved={() => { setModal(false); bump(); }} />}
    </>
  );
}