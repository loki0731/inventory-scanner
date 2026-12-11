import { FormEvent, useEffect, useState } from 'react';
import { Link, useNavigate, useSearchParams } from 'react-router-dom';
import { api } from '../api/client';
import { Empty } from '../components/common/Empty';
import { Field } from '../components/common/Field';
import { Loader } from '../components/common/Loader';
import { Modal } from '../components/common/Modal';
import { Assets } from './Assets';

export function Projects() {
  const [params] = useSearchParams();
  const project = params.get('project');
  if (project !== null) return <Assets projectName={project} key={project} />;
  return <ProjectIndex />;
}

function ProjectIndex() {
  const navigate = useNavigate();
  const [data, setData] = useState<{ items: { name: string; count: number }[]; unassigned: number }>();
  const [search, setSearch] = useState('');
  const [open, setOpen] = useState(false);
  const [name, setName] = useState('');
  const [pending, setPending] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let current = true;
    api<NonNullable<typeof data>>('/assets/projects').then((result) => {
      if (current) setData(result);
    }).catch((e) => { if (current) setError(e.message); });
    return () => { current = false; };
  }, []);

  const target = (value: string) => `/projects?${new URLSearchParams({ project: value })}`;
  async function create(event: FormEvent) {
    event.preventDefault();
    setPending(true);
    setError('');
    try {
      const result = await api<{ name: string }>('/assets/projects', { method: 'POST', body: JSON.stringify({ name }) });
      navigate(target(result.name));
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
    <div className="page-head"><h2>Projects</h2><button className="primary" onClick={() => { setError(''); setOpen(true); }}>New project</button></div>
    {!open && error && <div className="alert error" role="alert">{error}</div>}
    <section className="panel list-panel">
      <div className="list-toolbar"><h3>Project directory</h3>
        <input type="search" aria-label="Search projects" placeholder="Search projects" value={search} onChange={(e) => setSearch(e.target.value)} />
      </div>
      {data ? <div className="project-directory">
        {projects.map(({ name, count }) => <Link key={name} to={target(name)}>
          <strong>{name || 'Unassigned'}</strong><span>{count} {count === 1 ? 'host' : 'hosts'}</span><span aria-hidden="true">›</span>
        </Link>)}
        {!projects.length && <Empty text="No matching projects" />}
      </div> : !error && <Loader />}
    </section>
    {open && <Modal title="New project" onClose={() => setOpen(false)}>
      <form className="form-grid" onSubmit={create}>
        <Field label="Project name" full><input required maxLength={100} value={name} onChange={(e) => setName(e.target.value)} /></Field>
        {error && <div className="alert error full" role="alert">{error}</div>}
        <div className="modal-actions full">
          <button type="button" onClick={() => setOpen(false)}>Cancel</button>
          <button className="primary" disabled={pending || !name.trim()}>Create project</button>
        </div>
      </form>
    </Modal>}
  </>;
}
