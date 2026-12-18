export const views = ['installations', 'assets', 'products', 'vendors', 'versions', 'changes'] as const;
export type View = typeof views[number];
export type Row = Record<string, unknown> & { id: string };
export type Rule = { field: string; operator: string; values: string[]; exclude: boolean };
export type Selection = {
  view: View; query: string; rules: Rule[]; group_id?: number; product_id?: string; vendor_id?: string;
  asset_id?: number; active_only: boolean; sort: string; descending: boolean; offset: number; limit: number;
  selected?: string[];
};
export type Stats = Record<string, number>;
export type Page = { items: Row[]; total: number; statistics: Stats };
export type Group = {
  id: number; name: string; description: string; color: string; created_at: string; updated_at: string; statistics?: Stats;
  definition: { asset_label?: boolean; type: 'static' | 'dynamic'; logic: 'AND' | 'OR'; products: string[]; vendors: string[]; rules: Rule[] };
};

export const viewLabels: Record<View, string> = {
  installations: 'All Installations', assets: 'Assets', products: 'Software Catalog',
  vendors: 'Vendors', versions: 'Versions', changes: 'Software Changes',
};

export const labels: Record<string, string> = {
  number: '№', ip: 'IP address', hostname: 'Hostname', fqdn: 'FQDN', os: 'Operating system',
  segment: 'Segment', project: 'Project', asset_group: 'Asset group / tags', name: 'Software',
  original_name: 'Original software name', vendor: 'Vendor', original_vendor: 'Original publisher',
  version: 'Version', original_version: 'Original version', architecture: 'Architecture',
  path: 'Installation path', installation_date: 'Installation date', package_manager: 'Package manager',
  sources: 'Inventory source', first_seen: 'First inventory', last_seen: 'Last seen',
  last_successful_inventory: 'Last successful inventory', status: 'Installation status', freshness: 'Freshness',
  assets: 'Assets', products: 'Products', vendors: 'Vendors', versions: 'Versions', installations: 'Installations',
  projects: 'Projects', event_type: 'Event', detected_at: 'Detected', old_value: 'Before', new_value: 'After',
  scan_id: 'Scan', task_id: 'Task', original_names: 'Original names', architectures: 'Architectures',
  groups: 'Software groups', subnet: 'Subnet',
};

export const defaultColumns: Record<View, string[]> = {
  installations: ['name', 'version', 'vendor', 'hostname', 'ip', 'project', 'sources', 'status', 'first_seen', 'last_successful_inventory'],
  assets: ['hostname', 'ip', 'os', 'project', 'installations', 'products', 'last_successful_inventory'],
  products: ['name', 'vendor', 'versions', 'installations', 'assets', 'projects', 'architectures', 'groups', 'last_seen'],
  vendors: ['vendor', 'products', 'installations', 'assets', 'versions', 'last_seen'],
  versions: ['name', 'vendor', 'version', 'architecture', 'assets', 'installations', 'last_seen'],
  changes: ['detected_at', 'event_type', 'hostname', 'name', 'vendor', 'old_value', 'new_value', 'sources', 'task_id'],
};
export const allColumns: Record<View, string[]> = {
  ...defaultColumns,
  installations: [...defaultColumns.installations, 'fqdn', 'os', 'segment', 'asset_group', 'original_name',
    'original_vendor', 'original_version', 'architecture', 'path', 'installation_date', 'package_manager',
    'last_seen', 'freshness'],
  assets: [...defaultColumns.assets, 'fqdn', 'segment'],
  products: [...defaultColumns.products, 'original_names', 'first_seen'],
  changes: [...defaultColumns.changes, 'ip', 'os', 'project', 'architecture', 'version', 'scan_id'],
};
export const filters = ['vendor', 'name', 'original_name', 'version', 'architecture', 'os', 'project', 'asset_group',
  'ip', 'hostname', 'fqdn', 'subnet', 'sources', 'package_manager', 'last_successful_inventory', 'status',
  'freshness', 'segment', 'event_type', 'detected_at', 'path'];
export const groupFilters = ['original_name', 'name', 'vendor', 'version', 'os', 'architecture', 'package_manager', 'sources'];

export const operators: Record<string, string> = {
  equals: 'Equals', not_equals: 'Not equals', contains: 'Contains', not_contains: 'Does not contain',
  starts_with: 'Starts with', ends_with: 'Ends with', empty: 'Is empty', not_empty: 'Is not empty',
  lt: 'Less than', lte: 'At most', gt: 'Greater than', gte: 'At least',
};

export function valueText(value: unknown): string {
  if (value == null || value === '') return '—';
  if (Array.isArray(value)) return value.length ? value.map(valueText).join(', ') : '—';
  if (typeof value === 'object') return Object.entries(value)
    .filter(([, entry]) => entry != null).map(([key, entry]) => (labels[key] || key) + ' · ' + valueText(entry)).join('\n');
  return String(value);
}

export function stringValue(value: unknown): string {
  return typeof value === 'string' ? value : '';
}

export function softwareLookup(name: string, vendor?: string | null) {
  const product = name.trim().replace(/\s+/g, ' ');
  const known = /^(google-chrome-stable|google chrome stable)$/i.test(product) ? 'Google Chrome'
    : /^google-chrome-beta$/i.test(product) ? 'Google Chrome Beta'
    : /^google-chrome-unstable$/i.test(product) ? 'Google Chrome Dev' : product;
  const publisher = vendor?.trim() || '';
  const canonical = /^(google llc|google inc\.?)$/i.test(publisher) ? 'Google'
    : /^mozilla corporation$/i.test(publisher) ? 'Mozilla'
    : /^(microsoft corporation|корпорация майкрософт)$/i.test(publisher) ? 'Microsoft' : publisher;
  const rules = [{ field: 'name', operator: 'equals', values: [known], exclude: false }];
  if (canonical) rules.push({ field: 'vendor', operator: 'equals', values: [canonical], exclude: false });
  return '/software?' + new URLSearchParams({ view: 'installations', rules: JSON.stringify(rules) });
}
