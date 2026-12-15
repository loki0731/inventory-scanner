import { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { api } from '../api/client';
import { Asset, Scan } from '../types';
import { fmt, formatStatus, isCollectedScan, statusClass } from '../utils/format';
import { Empty } from '../components/common/Empty';
import { useAccess } from '../auth/access';
import { Loader } from '../components/common/Loader';

type DashboardData = {
  total_assets: number;
  healthy_assets: number;
  discovery_candidates: number;
  partial_assets: number;
  stale_assets: number;
  failed_assets: number;
  failures_by_status: Record<string, number>;
  never_scanned: number;
  total_software: number;
};

export function Dashboard() {
  const navigate = useNavigate();
  const canAssets = useAccess('assets:read');
  const canScans = useAccess('scans:read');
  const canExport = useAccess('exports:read');
  const canInventory = useAccess('inventory:read');
  const canCredentials = useAccess('credentials:manage');
  const [data, setData] = useState<DashboardData>();
  const [assets, setAssets] = useState<Asset[]>([]);
  const [scans, setScans] = useState<Scan[]>([]);
  const [err, setErr] = useState('');

  useEffect(() => {
    Promise.all([
      api<DashboardData>('/dashboard'),
      canAssets ? api<{ items: Asset[] }>('/assets?limit=8') : Promise.resolve({ items: [] }),
      canScans ? api<{ items: Scan[] }>('/scans?limit=8&status_group=collected') : Promise.resolve({ items: [] }),
    ])
      .then(([d, a, s]) => {
        setData(d);
        setAssets(a.items);
        setScans(s.items.filter((scan) => isCollectedScan(scan.status)));
      })
      .catch((e) => setErr(e.message));
  }, [canAssets, canScans]);

  if (err) return <div className="alert error">{err}</div>;
  if (!data) return <Loader />;

  const metrics: [string, number, string, string][] = [
    ['Total Assets', data.total_assets, 'Registered targets', ''],
    ['Candidates', data.discovery_candidates, 'Awaiting verified inventory', ''],
    ['Current complete', data.healthy_assets, 'Verified scan coverage', 'good'],
    ['Current partial', data.partial_assets, 'Incomplete scan coverage', 'warn'],
    ['Stale inventory', data.stale_assets, 'Expired or latest attempt failed', 'warn'],
    ['Failed attempts', data.failed_assets, Object.entries(data.failures_by_status).map(([status, count]) =>
      `${formatStatus(status)} ${count}`).join(', ') || 'No recent failures', 'warn'],
    ['Never Scanned', data.never_scanned, 'Awaiting first scan', 'warn'],
    ['Software', data.total_software, 'Active inventory items', ''],
  ];

  return (
    <>
      <div className="page-head">
        <div>
          <h2>Inventory overview</h2>
          <p>Current state across registered assets.</p>
        </div>
        <div className="actions">
          {canExport && <button onClick={() => navigate('/software/export')}>CVE Monitor JSON</button>}
          {canAssets && <button onClick={() => navigate('/assets')}>Manage assets →</button>}
        </div>
      </div>

      <div className="metric-grid">
        {metrics.map(([label, value, sub, cls]) => (
          <div className="metric" key={label}>
            <span>{label}</span>
            <strong className={cls}>{value}</strong>
            <small>{sub}</small>
          </div>
        ))}
      </div>

      <div className="grid-2">
        <section className="panel">
          <div className="panel-title">
            <div>
              <h3>Recent scans</h3>
              <span>Latest inventory collection jobs</span>
            </div>
            {canScans && <button className="ghost" onClick={() => navigate('/scans')}>View all</button>}
          </div>
          {scans.length ? (
            <div className="scan-list">
              {scans.slice(0, 6).map((s) => (
                <div className="scan-row" key={s.id}>
                  <div>
                    <strong>Scan #{s.id}</strong>
                    <span>Asset #{s.asset_id} · {fmt(s.started_at)}</span>
                  </div>
                  <span className={statusClass(s.status)}>{formatStatus(s.status)}</span>
                </div>
              ))}
            </div>
          ) : (
            <Empty text="No scans yet" />
          )}
        </section>

        <section className="panel">
          <div className="panel-title">
            <div>
              <h3>Assets</h3>
              <span>Latest registered targets</span>
            </div>
            {canAssets && <button className="ghost" onClick={() => navigate('/assets')}>View all</button>}
          </div>
          {assets.length ? (
            <div className="asset-list">
              {assets.slice(0, 6).map((a) => (
                <button key={a.id} onClick={() => navigate(`/assets/${a.id}`)}>
                  <div>
                    <strong>{a.hostname}</strong>
                    <span>{a.ip_address} · {a.platform}</span>
                  </div>
                  {isCollectedScan(a.last_scan_status) && <span className={statusClass(a.last_scan_status ?? undefined)}>
                    {formatStatus(a.last_scan_status)}
                  </span>}
                </button>
              ))}
            </div>
          ) : (
            <Empty text="No assets configured" />
          )}
        </section>
      </div>

      <section className="panel quick">
        <div>
          <h3>Quick actions</h3>
          <span>Common inventory operations</span>
        </div>
        <div className="quick-actions">
          {canAssets && <button onClick={() => navigate('/assets')}>＋ Add or manage assets</button>}
          {canCredentials && <button onClick={() => navigate('/credentials')}>＋ Create credential</button>}
          {canScans && <button onClick={() => navigate('/scans')}>◷ Review scans</button>}
          {canInventory && <button onClick={() => navigate('/inventory')}>☷ Browse inventory</button>}
        </div>
      </section>
    </>
  );
}