import { Link } from 'react-router-dom';
import { useAccess } from '../../auth/access';
import { useEffect, useState } from 'react';
import { api } from '../../api/client';
import { Asset, InventoryHistoryEvent, InventoryPayload } from '../../types';
import { fmt, formatSchedule, formatStatus, isCollectedScan, statusClass } from '../../utils/format';
import { Modal } from '../common/Modal';
import { AssetScripts } from './AssetScripts';
import { Changes } from '../inventory/Changes';
import { Loader } from '../common/Loader';
import { SoftwareExport } from '../inventory/SoftwareExport';
import { SoftwareTable } from '../inventory/SoftwareTable';

export function AssetDetails({ id, onClose }: { id: number; onClose: () => void }) {
  const canExport = useAccess('exports:read');
  const canInventory = useAccess('inventory:read');
  const [asset, setAsset] = useState<Asset>();
  const [inventory, setInventory] = useState<{ id: number; software: InventoryPayload['software']; history: InventoryHistoryEvent[] }>();
  const [assetError, setAssetError] = useState('');
  const [inventoryError, setInventoryError] = useState('');
  const [showOther, setShowOther] = useState(false);
  const [scriptsTab, setScriptsTab] = useState(false);
  const [showExport, setShowExport] = useState(false);

  useEffect(() => {
    let current = true;
    setAssetError('');
    setInventoryError('');
    setShowOther(false);
    setScriptsTab(false);
    setShowExport(false);
    api<Asset>(`/assets/${id}`).then((data) => {
      if (current) setAsset(data);
    }).catch((error: Error) => {
      if (current) setAssetError(error.message);
    });
    if (canInventory) {
      Promise.all([
        api<InventoryPayload>(`/assets/${id}/inventory`),
        api<{ items: InventoryHistoryEvent[] }>(`/assets/${id}/inventory/history?limit=50`),
      ]).then(([payload, history]) => {
        if (current) setInventory({ id, software: payload.software, history: history.items });
      }).catch((error: Error) => {
        if (current) setInventoryError(error.message);
      });
    }
    return () => { current = false; };
  }, [id, canInventory]);

  const a = asset?.id === id ? asset : undefined;
  const details = inventory?.id === id ? inventory : undefined;
  if (!a) return <Modal title="Asset details" onClose={onClose}>
    {assetError ? <div className="alert error" role="alert">{assetError}</div> : <Loader />}
  </Modal>;

  const applications = details?.software.filter((item) => !item.other_software_reason) ?? [];
  const otherSoftware = details?.software.filter((item) => item.other_software_reason) ?? [];

  if (showExport) return <SoftwareExport assetId={id} hostname={a.hostname}
    initialGroup={showOther ? 'other' : 'applications'} onClose={() => setShowExport(false)} />;

  return (
    <Modal title={a.hostname} onClose={onClose} wide>
      {canInventory && <div className="tabs" aria-label="Asset details">
        <button type="button" aria-pressed={!scriptsTab} className={!scriptsTab ? 'tab-active' : ''} onClick={() => setScriptsTab(false)}>Overview</button>
        <button type="button" aria-pressed={scriptsTab} className={scriptsTab ? 'tab-active' : ''} onClick={() => setScriptsTab(true)}>Scripts</button>
      </div>}
      {scriptsTab && canInventory ? <AssetScripts key={id} assetId={id} /> : <>
      <div className="detail-grid">
        <div>
          <span className="eyebrow">Endpoint</span>
          <h3>{a.ip_address}</h3>
          <p>{a.fqdn || 'No FQDN'} · {a.platform}</p>
        </div>
        <div>
          <span className="eyebrow">Inventory</span>
          {isCollectedScan(a.last_scan_status) && <h3><span className={statusClass(a.last_scan_status ?? undefined)}>{formatStatus(a.last_scan_status)}</span></h3>}
          <p>Last successful inventory: {fmt(a.last_scan_at)}</p>
          {canInventory && <Link className="table-link" to={`/assets/${a.id}/inventory?tab=users`}>Users</Link>}
        </div>
        <div>
          <span className="eyebrow">Configuration</span>
          <p>
            Credential: {a.credential_id ? `#${a.credential_id}` : 'Unassigned'}<br />
            Schedule: {formatSchedule(a.schedule)}<br />
            Enabled: {a.enabled ? 'yes' : 'no'}
          </p>
        </div>
        <div>
          <span className="eyebrow">Fingerprint</span>
          <code>{a.inventory_fingerprint || '—'}</code>
        </div>
      </div>
      {canExport && <div className="subsection"><button type="button" onClick={() => setShowExport(true)}>Export software</button></div>}
      {canInventory && <section className="subsection">
        {inventoryError ? <div className="alert error" role="alert">{inventoryError}</div> : details ? <>
          <div className="tabs" aria-label="Software">
            <button type="button" aria-pressed={!showOther} className={!showOther ? 'tab-active' : ''} onClick={() => setShowOther(false)}>
              Applications <em>{applications.length}</em>
            </button>
            <button type="button" aria-pressed={showOther} className={showOther ? 'tab-active' : ''} onClick={() => setShowOther(true)}>
              Other software <em>{otherSoftware.length}</em>
            </button>
          </div>
          <SoftwareTable assetId={id} key={id + ':' + showOther} software={showOther ? otherSoftware : applications}
            empty={showOther ? "No other software recorded" : "No applications recorded"} />
        </> : <Loader />}
      </section>}
      {canInventory && details && <div className="subsection">
        <h3>Recent inventory changes</h3>
        <Link to={'/software?view=changes&asset=' + id}>View software history</Link>
        <Changes events={details.history} empty="No inventory changes recorded" />
      </div>}
      </>}
    </Modal>
  );
}
