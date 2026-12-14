import { FormEvent, useEffect, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { api } from '../api/client';
import { Empty } from '../components/common/Empty';
import { Field } from '../components/common/Field';
import { Loader } from '../components/common/Loader';
import { Modal } from '../components/common/Modal';
import { useAccess } from '../auth/access';
import { Assets } from './Assets';

export function Projects() {
  const [params] = useSearchParams();
  const canAssets = useAccess('assets:read');
  const project = params.get('project');
  if (project !== null) return canAssets ? <Assets projectName={project} key={project} /> : <Empty text="Asset access is required to view project hosts" />;
  return <ProjectIndex />;
}

function ProjectIndex() {
  const canManage = useAccess('projects:manage');
  const navigate = useNavigate();
  const [data, setData] = useState<{ items: { name: string; count: number }[]; unassigned: number }>();
  const [search, setSearch] = useState('');
  const [editor, setEditor] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const [name, setName] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let current = true;
    api<NonNullable<typeof data>>('/assets/projects').then((result) => {
      if (current) setData(result);
    }).catch((e) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, [reload]);

  const target = (value: string) => `/projects?${new URLSearchParams({ project: value })}`;
  const endpoint = (value: string) => `/assets/projects?${new URLSearchParams({ name: value })}`;
  function openEditor(project: string) {
    setError('');
    setName(project);
    setEditor(project);
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    setPending(true);
    setError('');
    try {
      const result = await api<{ name: string }>(editor ? endpoint(editor) : '/assets/projects', {
        method: editor ? 'PUT' : 'POST', body: JSON.stringify({ name }),
      });
      setEditor(null);
      navigate(target(result.name));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending(false);
    }
  }

  async function remove(project: string) {
    if (!confirm(`Delete project "${project}"? Its hosts and scan tasks will be kept and unassigned from this project.`)) return;
    setError('');
    setPending(true);
    try {
      await api(endpoint(project), { method: 'DELETE' });
      setReload((value) => value + 1);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setPending(false);
    }
  }

  const projects = [
    ...(data?.items || []),
    { name: '', count: data?.unassigned || 0 },
  ].filter((item) => (item.name || 'Unassigned').toLowerCase().includes(search.trim().toLowerCase()));
  return <>
    <div className="page-head"><h2>Projects</h2>{canManage && <button className="primary" onClick={() => openEditor('')}>New project</button>}</div>
    {editor === null && error && <div className="alert error" role="alert">{error}</div>}
    <section className="panel list-panel">
      <div className="list-toolbar"><h3>Project directory</h3>
        <input type="search" aria-label="Search projects" placeholder="Search projects" value={search} onChange={(e) => setSearch(e.target.value)} />
      </div>
      {data ? <div className="project-directory">
        {projects.map(({ name, count }) => <div className="project-directory-row" key={name}>
          <Link to={target(name)}>
            <strong>{name || 'Unassigned'}</strong><span>{count} {count === 1 ? 'host' : 'hosts'}</span><span aria-hidden="true">›</span>
          </Link>
          {name && canManage && <div className="compact-actions">
            <button disabled={pending} onClick={() => openEditor(name)}>Edit</button>
            <button className="danger-text" disabled={pending} onClick={() => remove(name)}>Delete</button>
          </div>}
        </div>)}
        {!projects.length && <Empty text="No matching projects" />}
      </div> : !error && <Loader />}
    </section>
    {editor !== null && <Modal title={editor ? "Edit project" : "New project"} onClose={() => setEditor(null)}>
      <form className="form-grid" onSubmit={save}>
        <Field label="Project name" full><input required maxLength={100} value={name} onChange={(e) => setName(e.target.value)} /></Field>
        {error && <div className="alert error full" role="alert">{error}</div>}
        <div className="modal-actions full">
          <button type="button" onClick={() => setEditor(null)}>Cancel</button>
          <button className="primary" disabled={pending || !name.trim()}>{editor ? 'Save changes' : 'Create project'}</button>
        </div>
      </form>
    </Modal>}
  </>;
}
