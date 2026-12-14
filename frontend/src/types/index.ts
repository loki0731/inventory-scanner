export type Page = 'dashboard' | 'assets' | 'projects' | 'credentials' | 'scans' | 'inventory' | 'audit';

export type WeeklySchedule = { weekday: number; time: string; timezone: string };

export type Asset = {
  id: number;
  hostname: string;
  fqdn?: string | null;
  ip_address: string;
  platform: 'linux' | 'windows';
  credential_id?: number | null;
  enabled: boolean;
  schedule: WeeklySchedule | null;
  projects: string[];
  tags: string[];
  description?: string | null;
  last_scan_at?: string | null;
  last_scan_attempt_at?: string | null;
  last_scan_status?: string | null;
  inventory_fingerprint?: string | null;
};

export type Credential = {
  id: number;
  name: string;
  type: string;
  username: string;
  project?: string | null;
  domain?: string | null;
  port?: number | null;
  verify_tls: boolean;
  created_at: string;
  updated_at: string;
  last_used_at?: string | null;
};

export type Scan = {
  id: number;
  asset_id: number;
  target_hostname?: string | null;
  target_ip?: string | null;
  cancel_requested_at?: string | null;
  started_at?: string | null;
  finished_at?: string | null;
  status: string;
  error?: string | null;
  software_count: number;
  collectors_ok: number;
  collectors_failed: number;
};

export type SoftwareObservation = {
  source?: string;
  version?: string | null;
  raw_version?: string | null;
  evidence?: { credential_id?: number } | null;
  observations?: SoftwareObservation[];
};

export type Software = {
  name: string;
  version: string;
  vendor?: string | null;
  source?: string | null;
  sources?: string[];
  package_source?: string | null;
  ecosystem?: string | null;
  architecture?: string | null;
  evidence?: unknown;
  observations?: SoftwareObservation[];
  purl?: string | null;
  source_package?: string | null;
  version_upstream?: string | null;
  observation_status?: string | null;
  first_seen?: string;
  last_seen?: string;
};

export type InventoryHistoryEvent = {
  id: number | string;
  event_type: string;
  name: string;
  old_version?: string | null;
  new_version?: string | null;
  source?: string | null;
  occurred_at: string;
};

export type InventoryPayload = {
  asset?: {
    hostname?: string;
    fqdn?: string;
    ip_address?: string;
    serial_number?: string;
    os?: {
      name?: string; version?: string; full_version?: string; build?: string; architecture?: string;
      display_version?: string; edition_id?: string; kernel?: string; domain?: string;
      distribution_id?: string; ubr?: number;
    };
  };
  scan?: { finished_at?: string | null; status?: string };
  network?: { interfaces: { name: string; mac?: string | null; addresses: string[] }[] };
  system?: { cpu?: string; ram_bytes?: number; uptime_seconds?: number };
  updates?: { kb: string; description?: string; installed_on?: string }[];
  features?: { name: string; display_name?: string; state?: string; version?: string }[];
  capabilities?: { name: string; display_name?: string; state?: string; version?: string }[];
  drivers?: { name: string; provider?: string; version?: string; class?: string }[];
  services?: { name: string; display_name?: string; state?: string; start_mode?: string; product_name?: string }[];
  coverage?: Record<string, { status: string; collector?: string }>;
  schema_version?: string;
  software: Software[];
};

export type AuditEvent = {
  id: number | string;
  occurred_at: string;
  action: string;
  resource_type: string;
  resource_id?: number | string | null;
  outcome: string;
  details?: unknown;
};

export type Paginated<T> = { items: T[]; total?: number };
export type ScanTaskSettings = {
  name: string;
  targets: string;
  platform: 'linux' | 'windows';
  credential_id: number | null;
  credential_ids?: number[];
  projects: string[];
  tags: string[];
};

export type ScanTaskRun = ScanTaskSettings & {
  id: number;
  task_id: number;
  created_at: string;
  counts: Record<string, number>;
};

export type ScanTargetResult = {
  ip_address: string;
  scan_id: number | null;
  status: string;
  error: string | null;
  result: {
    hostname?: string | null;
    started_at?: string | null;
    finished_at?: string | null;
    software_count?: number;
    collectors_ok?: number;
    collectors_failed?: number;
  };
};

export type ScanTask = ScanTaskSettings & {
  id: number;
  created_at: string;
  latest_run?: ScanTaskRun | null;
};
