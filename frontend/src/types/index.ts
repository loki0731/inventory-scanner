export type Page = 'dashboard' | 'assets' | 'projects' | 'credentials' | 'scans' | 'inventory' | 'audit';

export type WeeklySchedule = { weekday: number; time: string; timezone: string };

export type AssetSoftwareLabel = { id: number; name: string; color: string; stale: boolean };

export type Asset = {
  software_labels?: AssetSoftwareLabel[];
  id: number;
  hostname: string;
  fqdn?: string | null;
  ip_address: string;
  platform: 'linux' | 'windows' | 'network' | 'imported';
  device_profile?: Record<string, string> | null;
  inventory_updated_at?: string | null;
  credential_id?: number | null;
  enabled: boolean;
  schedule: WeeklySchedule | null;
  projects: string[];
  tags: string[];
  description?: string | null;
  segment?: string;
  portable_paths?: string[];
  address_history?: { ip_address: string; segment: string; changed_at: string }[];
  last_scan_at?: string | null;
  last_scan_attempt_at?: string | null;
  last_scan_status?: string | null;
  inventory_fingerprint?: string | null;
};


export type AutomationScript = {
  id: number;
  name: string;
  description?: string | null;
  platform: 'linux' | 'windows' | 'network';
  interpreter: string;
  content: string;
  timeout: number;
  built_in: boolean;
  created_at: string;
  updated_at: string;
};

export type ScriptRun = {
  id: number;
  script_id: number | null;
  script_name: string;
  script_content: string;
  asset_id: number;
  credential_id: number | null;
  status: string;
  output?: string | null;
  error?: string | null;
  exit_code?: number | null;
  started_at: string;
  finished_at?: string | null;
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

type SoftwareEvidence = {
  credential_id?: number;
  path?: string | null;
  binary_path?: string | null;
  install_location?: string | null;
};

export type SoftwareObservation = {
  source?: string | null;
  name?: string | null;
  raw_name?: string | null;
  version?: string | null;
  raw_version?: string | null;
  evidence?: SoftwareEvidence | null;
  observations?: SoftwareObservation[];
};

export type Software = {
  name: string;
  version: string;
  raw_name?: string | null;
  raw_version?: string | null;
  vendor?: string | null;
  source?: string | null;
  sources?: string[];
  package_source?: string | null;
  ecosystem?: string | null;
  architecture?: string | null;
  evidence?: SoftwareEvidence | null;
  observations?: SoftwareObservation[];
  purl?: string | null;
  source_package?: string | null;
  version_upstream?: string | null;
  observation_status?: string | null;
  installation_date?: string | null;
  installed_size_bytes?: number | null;
  field_sources?: Record<string, { source: string; reason: string }>;
  other_software_reason?: string | null;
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

export type DeviceDocument = {
  capabilities: Record<string, string>;
  sections: Record<string, Record<string, string>[]>;
  history: (Record<string, string> & { at: string })[];
};

export type InventoryPayload = {
  device?: DeviceDocument;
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
  storage?: { devices: { name: string; label?: string; type: string; bus?: string;
    size_bytes?: number; removable: boolean; software_scan: boolean | null }[] };
  network?: { interfaces: { name: string; mac?: string | null; addresses: string[] }[] };
  system?: { cpu?: string; ram_bytes?: number; uptime_seconds?: number };
  updates?: { kb: string; description?: string; installed_on?: string }[];
  features?: { name: string; display_name?: string; state?: string; version?: string }[];
  capabilities?: { name: string; display_name?: string; state?: string; version?: string }[];
  drivers?: { name: string; provider?: string; version?: string; class?: string }[];
  services?: { name: string; display_name?: string; state?: string; start_mode?: string; product_name?: string }[];
  users?: {
    status: 'SUCCESS' | 'EMPTY' | 'PARTIAL' | 'FAILED' | 'UNAVAILABLE' | 'UNSUPPORTED';
    items: { name: string; account_type: 'local' | 'domain'; uid?: number; gid?: number; shell?: string; sid?: string; enabled?: boolean }[];
    collected_at?: string;
    retained?: boolean;
  };
  coverage?: Record<string, {
    status: string; collector?: string; scope?: string; reason?: string; duration_ms?: number; observations?: number;
    paths?: { path: string; status: string; entries?: number; errors?: number }[];
  }>;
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
  metadata?: unknown;
  event_code?: string;
  actor_name?: string | null;
  actor_type?: string;
  resource_name?: string | null;
  request_id?: string | null;
  correlation_id?: string | null;
  source_ip?: string | null;
};

export type Paginated<T> = { items: T[]; total?: number };
export type CollectionProfile =
  | 'host_discovery' // не профиль ScanTask — отдельный POST /discovery-runs, см. TaskEditor
  | 'discovery' | 'connection_check' | 'software_inventory' | 'full_inventory' | 'vulnerability_scan';

export type DiscoveryHostResult = { ip_address: string; alive: boolean; reason: string | null; rechecked: boolean };

export type DiscoveryRun = {
  id: number;
  name: string | null;
  targets: string;
  status: 'RUNNING' | 'SUCCESS' | 'FAILED';
  total: number;
  alive_count: number;
  false_positive_guard: boolean;
  results: DiscoveryHostResult[] | null;
  error: string | null;
  correlation_id: string | null;
  started_at: string;
  finished_at: string | null;
};

export type ScanTaskSettings = {
  segment?: string;
  portable_paths?: string[];
  profile?: CollectionProfile;
  schedule?: WeeklySchedule | null;
  max_concurrent?: number;
  name: string;
  targets: string;
  platform: 'linux' | 'windows' | 'network' | null;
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
    worker_id?: string | null;
    attempt?: number;
    stage_events?: { stage: string; status: string; reason_code?: string | null; duration_ms?: number | null }[];
    credential_attempts?: (Partial<ConnectionCheck> & { stage?: string; error?: string; duration_ms?: number; status?: string })[];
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
  latest_collected_run?: ScanTaskRun | null;
};

export type ScanWorkspaceEntry = {
  id: number;
  name: string;
  latest_at: string | null;
  counts: Record<string, number>;
} & ({ kind: 'task'; task: ScanTask } | { kind: 'schedule'; asset: Asset } |
  { kind: 'scan'; scheduled: boolean } | { kind: 'bulk' });

export type ConnectionCheck = {
  ip_address: string;
  credential_id: number;
  hostname: string | null;
  stages: { stage: string; status: string; duration_ms: number | null }[];
};
