import { createContext, useContext } from 'react';

export type Identity = { username: string; user_id: number | null; permissions: string[] };

export const AccessContext = createContext<Identity | null>(null);

export function allows(identity: Identity | null, permission: string) {
  const grants = identity?.permissions ?? [];
  return grants.includes(permission) ||
    (permission.endsWith(':read') && grants.includes(permission.replace(/:read$/, ':manage')));
}

export function useAccess(permission: string) {
  return allows(useContext(AccessContext), permission);
}

export const sections = [
  { path: '/dashboard', title: 'Dashboard', icon: 'dashboard.png', permission: 'dashboard:read' },
  { path: '/assets', title: 'Assets', icon: 'assets.png', permission: 'assets:read' },
  { path: '/projects', title: 'Projects', icon: 'projects.png', permission: 'projects:read' },
  { path: '/credentials', title: 'Credentials', icon: 'credentials.png', permission: 'credentials:read' },
  { path: '/scans', title: 'Scan Tasks', icon: 'scan-tasks.png', permission: 'scans:read' },
  { path: '/inventory', title: 'Inventory', icon: 'inventory.png', permission: 'inventory:read' },
  { path: '/software', title: 'Software Inventory', icon: 'software-inventory.png', permission: 'inventory:read' },
  { path: '/reports', title: 'Report Builder', icon: 'report-builder.png', permission: 'exports:read' },
  { path: '/audit', title: 'Audit Log', icon: 'audit-log.png', permission: 'audit:read' },
  { path: '/access', title: 'Access management', icon: 'access-management.png', permission: 'access:manage' },
] as const;

export function sectionDestination(identity: Identity | null, section: typeof sections[number]) {
  if (section.path === '/reports' && !allows(identity, 'inventory:read')) return;
  if (allows(identity, section.permission)) return section.path;
  if (section.path === '/software' && allows(identity, 'exports:read')) return '/software/export';
}
