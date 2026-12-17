import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { ReactNode, useEffect, useState } from 'react';
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate, useParams } from 'react-router-dom';
import { Login } from './pages/Login';
import { Sidebar } from './components/layout/Sidebar';
import { Topbar } from './components/layout/Topbar';
import { ErrorBoundary } from './components/common/ErrorBoundary';
import { Loader } from './components/common/Loader';
import { Empty } from './components/common/Empty';
import { api, clearToken } from './api/client';
import { AccessContext, allows, Identity, sectionDestination, sections, useAccess } from './auth/access';

import { Dashboard } from './pages/Dashboard';
import { Assets } from './pages/Assets';
import { Projects } from './pages/Projects';
import { Credentials } from './pages/Credentials';
import { Scans } from './pages/Scans';
import { AssetInventory } from './pages/Inventory';
import { SoftwareInventory } from './pages/SoftwareInventory';
import { ReportBuilder } from './pages/ReportBuilder';
import { CveMonitorExport } from './pages/CveMonitorExport';
import { Audit } from './pages/Audit';
import { Access } from './pages/Access';

function Gate({ permission, children }: { permission: string; children: ReactNode }) {
  return useAccess(permission) ? children : <Empty text="You do not have access to this section" />;
}

function LegacyAssetInventory() {
  const { assetId } = useParams();
  const { search } = useLocation();
  return <Navigate to={{ pathname: `/assets/${assetId}/inventory`, search }} replace />;
}

function Shell({ identity, onLogout }: { identity: Identity; onLogout: () => void }) {
  const location = useLocation();
  const home = sections.map((section) => sectionDestination(identity, section)).find(Boolean);
  const landing = home ? <Navigate to={home} replace /> : <Empty text="No sections assigned to your role" />;
  const [queryClient] = useState(() => new QueryClient({ defaultOptions: { queries: { retry: false } } }));
  return (
    <AccessContext.Provider value={identity}>
      <div className="shell">
        <Sidebar onLogout={onLogout} />
        <main className="main">
          <Topbar />
          <QueryClientProvider client={queryClient}>
            <ErrorBoundary resetKey={location.pathname}>
              <Routes>
                <Route path="/" element={landing} />
                <Route path="/dashboard" element={<Gate permission="dashboard:read"><Dashboard /></Gate>} />
                <Route path="/assets" element={<Gate permission="assets:read"><Assets /></Gate>} />
                <Route path="/assets/:id" element={<Gate permission="assets:read"><Assets /></Gate>} />
                <Route path="/projects" element={<Gate permission="projects:read"><Projects /></Gate>} />
                <Route path="/credentials" element={<Gate permission="credentials:read"><Credentials /></Gate>} />
                <Route path="/scans" element={<Gate permission="scans:read"><Scans /></Gate>} />
                <Route path="/software" element={allows(identity, 'inventory:read') ? <SoftwareInventory /> : allows(identity, 'exports:read')
                  ? <Navigate to="/software/export" replace /> : <Empty text="You do not have access to this section" />} />
                <Route path="/assets/:assetId/inventory" element={<Gate permission="inventory:read"><AssetInventory /></Gate>} />
                <Route path="/inventory" element={<Navigate to="/software" replace />} />
                <Route path="/inventory/:assetId" element={<LegacyAssetInventory />} />
                <Route path="/reports" element={<Gate permission="inventory:read"><Gate permission="exports:read"><ReportBuilder /></Gate></Gate>} />
                <Route path="/software/export" element={<Gate permission="exports:read"><CveMonitorExport key={location.search} /></Gate>} />
                <Route path="/export" element={<Navigate to={{ pathname: '/software/export', search: location.search }} replace />} />
                <Route path="/audit" element={<Gate permission="audit:read"><Audit /></Gate>} />
                <Route path="/access" element={<Gate permission="access:manage"><Access /></Gate>} />
                <Route path="*" element={landing} />
              </Routes>
            </ErrorBoundary>
          </QueryClientProvider>
        </main>
      </div>
    </AccessContext.Provider>
  );
}

function Session() {
  const [identity, setIdentity] = useState<Identity | null>();
  const [error, setError] = useState('');
  const navigate = useNavigate();

  useEffect(() => {
    let current = true;
    const onExpire = () => setIdentity(null);
    window.addEventListener('auth-expired', onExpire);
    api<Identity>('/auth/me').then(async (user) => {
      const setup = user.user_id === null ? await api<{ required: boolean }>('/auth/setup') : null;
      if (!current) return;
      if (setup?.required) {
        clearToken();
        setIdentity(null);
      } else {
        setIdentity(user);
      }
    })
      .catch(() => { if (current) setIdentity(null); });
    return () => { current = false; window.removeEventListener('auth-expired', onExpire); };
  }, []);

  async function logout() {
    setError('');
    try {
      await api('/auth/logout', { method: 'POST' });
      clearToken();
      setIdentity(null);
      navigate('/', { replace: true });
    } catch (e) {
      setError((e as Error).message);
    }
  }

  if (identity === undefined) return <Loader />;
  return <>
    {error && <div className="alert error" role="alert">{error}</div>}
    {identity ? <Shell identity={identity} onLogout={logout} /> : <Login onLogin={(user) => {
      setIdentity(user);
      navigate('/', { replace: true });
    }} />}
  </>;
}

export function App() {
  return <BrowserRouter><Session /></BrowserRouter>;
}
