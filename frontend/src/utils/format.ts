import type { WeeklySchedule } from "../types";

import { Scan } from '../types';

export const fmt = (v?: string | null) => (v ? new Date(v).toLocaleString('en-US') : '—');

export const duration = (s: Scan) => {
  if (!s.started_at) return '—';
  if (!s.finished_at) return 'In progress';
  const seconds = (new Date(s.finished_at).getTime() - new Date(s.started_at).getTime()) / 1000;
  return `${seconds.toFixed(1)}s`;
};

export const statusClass = (s?: string) => `status status-${(s || 'unknown').toLowerCase().replaceAll('_', '-')}`;

export const weekdays = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];

export function formatSchedule(schedule: WeeklySchedule | null) {
  return schedule ? `${weekdays[schedule.weekday]} ${schedule.time} (${schedule.timezone})` : 'Manual';
}

export function parseLabels(value: string) {
  return [...new Set(value.split(',').map((label) => label.trim()).filter(Boolean))];
}

const statusLabels: Record<string, string> = {
  QUEUED: 'Queued', RUNNING: 'Running', SUCCESS: 'Success',
  PARTIAL_SUCCESS: 'Partial success', AUTH_FAILED: 'Authentication failed',
  UNREACHABLE: 'Unreachable', TIMEOUT: 'Timed out', FAILED: 'Failed',
  CANCELLED: 'Cancelled', SKIPPED: 'Skipped',
};

export function formatStatus(status?: string | null) {
  return status ? statusLabels[status] || status : 'Never scanned';
}


export const collectedScanStatuses = ['SUCCESS', 'PARTIAL_SUCCESS'] as const;

export function isCollectedScan(status?: string | null) {
  return collectedScanStatuses.some((value) => value === status);
}
