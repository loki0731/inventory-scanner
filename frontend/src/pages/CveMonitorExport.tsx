import { useEffect, useMemo, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { api, downloadInventory, ExportSelection } from '../api/client';
import { Asset } from '../types';
import { useAccess } from '../auth/access';
import { fmt } from '../utils/format';

type Snapshot = { snapshot_id: number; collected_at: string; status: string };
type SnapshotPage = { items: Snapshot[]; next_before_id: number | null };
type Summary = { assets: number; software: number; incomplete_assets: number };
type Platform = '' | 'linux' | 'windows';

export function CveMonitorExport() {
  const canReadAssets = useAccess('assets:read');
  const canReadInventory = useAccess('inventory:read');
  const [params] = useSearchParams();
  const initialAsset = Number(params.get('asset')) || 0;
  const [mode, setMode] = useState<'current' | 'snapshot'>('current');
  const [scope, setScope] = useState<'all' | 'selected'>(initialAsset ? 'selected' : 'all');
  const [platform, setPlatform] = useState<Platform>('');
  const [assets, setAssets] = useState<Asset[]>([]);
  const [selected, setSelected] = useState(() => new Set(initialAsset ? [initialAsset] : []));
  const [snapshotAsset, setSnapshotAsset] = useState(initialAsset);
  const [snapshots, setSnapshots] = useState<Snapshot[]>([]);
  const [snapshot, setSnapshot] = useState(0);
  const [nextSnapshot, setNextSnapshot] = useState<number | null>(null);
  const [search, setSearch] = useState('');
  const [loadingAssets, setLoadingAssets] = useState(canReadAssets);
  const [loadingSnapshots, setLoadingSnapshots] = useState(false);
  const [preview, setPreview] = useState<Summary>();
  const [previewError, setPreviewError] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!canReadAssets) return;
    const controller = new AbortController();
    async function loadAssets() {
      try {
        const rows: Asset[] = [];
        let total = 1;
        for (let offset = 0; offset < total; offset += 500) {
          const page = await api<{ items: Asset[]; total: number }>(
            `/assets?limit=500&offset=${offset}`, { signal: controller.signal },
          );
          rows.push(...page.items);
          total = page.total;
        }
        setAssets(rows);
      } catch (err) {
        if (!controller.signal.aborted) setError((err as Error).message);
      } finally {
        if (!controller.signal.aborted) setLoadingAssets(false);
      }
    }
    void loadAssets();
    return () => controller.abort();
  }, [canReadAssets]);

  useEffect(() => {
    const controller = new AbortController();
    setSnapshots([]);
    setSnapshot(0);
    setNextSnapshot(null);
    if (mode !== 'snapshot' || !snapshotAsset) {
      setLoadingSnapshots(false);
      return;
    }
    setLoadingSnapshots(true);
    api<SnapshotPage>(`/exports/inventory/snapshots?asset_id=${snapshotAsset}`, { signal: controller.signal })
      .then((page) => {
        setSnapshots(page.items);
        setNextSnapshot(page.next_before_id);
      })
      .catch((err) => { if (!controller.signal.aborted) setError(err.message); })
      .finally(() => { if (!controller.signal.aborted) setLoadingSnapshots(false); });
    return () => controller.abort();
  }, [mode, snapshotAsset]);

  const selection = useMemo<ExportSelection | null>(() => {
    if (mode === 'snapshot') return snapshot ? { snapshot_id: snapshot } : null;
    if (scope === 'selected' && !selected.size) return null;
    return {
      ...(scope === 'selected' ? { asset_ids: [...selected] } : {}),
      ...(platform ? { platform } : {}),
    };
  }, [mode, snapshot, scope, selected, platform]);

  useEffect(() => {
    const controller = new AbortController();
    setPreview(undefined);
    setPreviewError('');
    if (!selection) return;
    const timer = window.setTimeout(() => {
      api<Summary>('/exports/inventory/preview', {
        method: 'POST', body: JSON.stringify(selection), signal: controller.signal,
      }).then((summary) => { if (!controller.signal.aborted) setPreview(summary); }).catch((err) => {
        if (!controller.signal.aborted) setPreviewError(err.message);
      });
    }, 200);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [selection]);

  const visible = assets.filter((asset) =>
    (!platform || asset.platform === platform) &&
    `${asset.hostname} ${asset.ip_address}`.toLowerCase().includes(search.trim().toLowerCase()),
  );

  async function download() {
    if (!selection) return;
    setBusy(true);
    setError('');
    try {
      await downloadInventory(selection);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function olderSnapshots() {
    setLoadingSnapshots(true);
    try {
      const page = await api<SnapshotPage>(
        `/exports/inventory/snapshots?asset_id=${snapshotAsset}&before_id=${nextSnapshot}`,
      );
      setSnapshots((previous) => [...previous, ...page.items]);
      setNextSnapshot(page.next_before_id);
    } catch (err) {
      setError((err as Error).message);
    } finally {
      setLoadingSnapshots(false);
    }
  }

  return (
    <section className="cve-export">
      <header className="page-head">
        <div>
          {canReadInventory && <Link className="back-link" to="/software">‹ Software Inventory</Link>}
          <h2>CVE Monitor JSON</h2>
          <p>Download inventory to import into CVE Monitor.</p>
        </div>
      </header>
      {(error || previewError) && <div className="alert error" role="alert">{error || previewError}</div>}
      <div className="export-layout">
        <section className="panel export-options" aria-label="Export settings">
          <div className="export-fields">
            <label className="field"><span>Inventory source</span>
              <select aria-label="Inventory source" value={mode} disabled={busy || loadingSnapshots} onChange={(event) => { setSnapshot(0); setMode(event.target.value as typeof mode); }}>
                <option value="current">Current inventory</option>
                <option value="snapshot" disabled={!canReadAssets && !initialAsset}>Scan snapshot</option>
              </select>
            </label>
            <label className="field"><span>Operating system</span>
              <select aria-label="Operating system" value={platform} disabled={busy || loadingSnapshots} onChange={(event) => {
                setPlatform(event.target.value as Platform);
                if (mode === 'snapshot') { setSnapshot(0); setSnapshotAsset(canReadAssets ? 0 : initialAsset); }
              }}>
                <option value="">All operating systems</option><option value="windows">Windows</option><option value="linux">Linux</option>
              </select>
            </label>
          </div>

          {mode === 'current' && (
            <div className="export-fields">
              <label className="field"><span>Assets</span>
                <select aria-label="Assets" value={scope} disabled={busy} onChange={(event) => setScope(event.target.value as typeof scope)}>
                  <option value="all">All assets matching the OS filter</option>
                  <option value="selected" disabled={!canReadAssets && !initialAsset}>Selected assets</option>
                </select>
              </label>
            </div>
          )}

          {canReadAssets && (mode === 'snapshot' || scope === 'selected') && (
            <>
              <div className="toolbar">
                <input aria-label="Search assets" placeholder="Hostname or IP address" value={search} onChange={(event) => setSearch(event.target.value)} />
              </div>
              <div className="export-assets">
                {visible.map((asset) => (
                  <label key={asset.id}>
                    <input
                      type={mode === 'snapshot' ? 'radio' : 'checkbox'} name="export-assets" disabled={busy || (mode === 'snapshot' && loadingSnapshots)}
                      checked={mode === 'snapshot' ? snapshotAsset === asset.id : selected.has(asset.id)}
                      onChange={() => {
                        if (mode === 'snapshot') { setSnapshot(0); setSnapshotAsset(asset.id); }
                        else setSelected((ids) => {
                          const next = new Set(ids);
                          if (next.has(asset.id)) next.delete(asset.id); else next.add(asset.id);
                          return next;
                        });
                      }}
                    />
                    <span><strong>{asset.hostname}</strong><small>{asset.ip_address}</small></span>
                    <span className="badge">{asset.platform}</span>
                  </label>
                ))}
                {!visible.length && <p>{loadingAssets ? 'Loading assets…' : 'No matching assets'}</p>}
              </div>
            </>
          )}

          {mode === 'snapshot' && snapshotAsset > 0 && (
            <div className="export-fields">
              <label className="field"><span>Snapshot</span>
                <select aria-label="Snapshot" value={snapshot} disabled={loadingSnapshots || busy} onChange={(event) => setSnapshot(Number(event.target.value))}>
                  <option value={0}>{loadingSnapshots ? 'Loading…' : snapshots.length ? 'Select a snapshot' : 'No saved snapshots'}</option>
                  {snapshots.map((item) => <option key={item.snapshot_id} value={item.snapshot_id}>
                    #{item.snapshot_id} · {fmt(item.collected_at)} · {item.status}
                  </option>)}
                </select>
              </label>
              {nextSnapshot && <button disabled={loadingSnapshots || busy} onClick={olderSnapshots}>Load older snapshots</button>}
            </div>
          )}
        </section>

        <section className="panel export-summary" aria-label="Export summary">
          <h3>File contents</h3>
          <dl aria-live="polite">
            <div><dt>Assets</dt><dd>{preview?.assets ?? '—'}</dd></div>
            <div><dt>Software records</dt><dd>{preview?.software ?? '—'}</dd></div>
          </dl>
          {!!preview?.incomplete_assets && (
            <p className="alert warning" role="status">
              {preview.incomplete_assets} {preview.incomplete_assets === 1 ? 'asset has' : 'assets have'} incomplete, stale, or unknown scan results.
            </p>
          )}
          {selection && !preview && !previewError && <p className="muted" role="status">Counting records…</p>}
          <button className="primary" disabled={busy || !preview} onClick={download} aria-busy={busy}>
            {busy ? 'Preparing file…' : 'Download JSON'}
          </button>
        </section>
      </div>
    </section>
  );
}
