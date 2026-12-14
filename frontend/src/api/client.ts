const API = '/api/v1';
const TOKEN_KEY = 'api_token';

export const getToken = () => sessionStorage.getItem(TOKEN_KEY) || '';
export const setToken = (t: string) => sessionStorage.setItem(TOKEN_KEY, t);
export const clearToken = () => sessionStorage.removeItem(TOKEN_KEY);

async function request(path: string, options: RequestInit = {}): Promise<Response> {
  const token = getToken();
  const headers = new Headers(options.headers);
  if (options.body && !headers.has('Content-Type')) {
    headers.set('Content-Type', 'application/json');
  }
  if (token && !headers.has('Authorization')) headers.set('Authorization', `Bearer ${token}`);
  headers.set('X-Inventory-Request', '1');

  const r = await fetch(API + path, { ...options, headers });

  if (r.status === 401) {
    clearToken();
    window.dispatchEvent(new Event('auth-expired'));
  }

  if (!r.ok) {
    let msg = await r.text();
    try {
      const detail = JSON.parse(msg).detail;
      msg = typeof detail === 'string' ? detail : Array.isArray(detail)
        ? detail.map((item) => item.msg).join(' · ')
        : msg;
    } catch {
      // response wasn't JSON — keep raw text
    }
    throw new Error(msg || `HTTP ${r.status}`);
  }

  return r;
}

export async function api<T>(path: string, options: RequestInit = {}): Promise<T> {
  const r = await request(path, options);
  return r.status === 204 ? (null as T) : ((await r.json()) as T);
}

async function saveDownload(response: Response, fallback: string) {
  const filename = response.headers.get('Content-Disposition')?.match(/filename="([^"]+)"/)?.[1] || fallback;
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

export async function downloadExport(assetId: number, ext: 'json' | 'csv') {
  await saveDownload(await request(`/exports/assets/${assetId}.${ext}`), `asset-${assetId}-inventory.${ext}`);
}

export type ExportSelection = { asset_ids?: number[]; platform?: 'linux' | 'windows'; snapshot_id?: number };

export async function downloadInventory(selection: ExportSelection) {
  const response = await request('/exports/inventory/download', {
    method: 'POST', body: JSON.stringify(selection),
  });
  await saveDownload(response, 'inventory.json');
}

export async function downloadTaskLog(taskId: number, runId?: number) {
  const path = runId === undefined ? `/scan-tasks/${taskId}/log.txt` : `/scan-tasks/${taskId}/runs/${runId}/log.txt`;
  await saveDownload(await request(path), `scan-task-${taskId}.txt`);
}


export async function downloadScanLog() {
  await saveDownload(await request('/scans/log.txt'), 'individual-scans.txt');
}
