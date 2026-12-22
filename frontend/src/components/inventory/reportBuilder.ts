import type { SoftwareReportFormat } from '../../api/client';

export const REPORT_API = '/exports/reports';

export type Column = { field: string; label?: string; width?: number; alignment?: 'left' | 'center' | 'right'; wrap?: boolean };
export type Condition = { kind: 'condition'; field: string; operator: string; value?: string | string[] };
export type Group = { kind: 'group'; operator: 'AND' | 'OR' | 'NOT'; conditions: FilterNode[] };
export type Relation = { kind: 'software_exists' | 'software_absent'; conditions: Group };
export type FilterNode = Condition | Group | Relation;
export type Choice = { label: string; value: string; vendor?: string };
export type FieldInfo = { label: string; category: string; type: string; operators: string[]; sortable: boolean; groupable: boolean };
export type ReportFields = {
  fields: Record<string, FieldInfo>;
  sources: Record<string, { label: string; filters: string[];
    layouts: Record<string, { columns: string[]; default_columns: string[] }> }>;
};
export type Scope = { type: string; device_type?: string; asset_ids?: number[]; values?: string[]; query?: string; project?: string };
export type Sort = { field: string; direction: 'asc' | 'desc' };
export type DocumentOptions = {
  page_size: string; orientation: string; font_size: number; auto_width: boolean; wrap: boolean;
  include_row_numbers: boolean; repeat_table_header: boolean; cover_page: boolean;
  include_summary: boolean; include_filters: boolean; include_date: boolean; include_scope: boolean;
  page_numbers?: boolean; freeze_header: boolean; auto_filter: boolean;
};
export type ReportConfig = {
  schema_version: 1; title: string; filename?: string; data_source: string; scope: Scope; filters: Group;
  columns: Column[]; layout: string; sorting: Sort[]; group_by?: string; format: SoftwareReportFormat;
  audit_query?: Record<string, string> | null;
  options: DocumentOptions; software_mode: string; include_removed: boolean; matrix_products: string[]; matrix_value: string;
};
export type Preview = { columns: string[]; rows: (string | number | boolean | null)[][];
  statistics: { rows: number; assets: number; [key: string]: number }; groups: string[]; offset: number };

export const layouts: Record<string, string> = {
  detail: 'Details', by_installation: 'By installation', by_asset: 'By asset',
  by_product: 'By product', by_version: 'By version', by_vendor: 'By vendor', matrix: 'Software matrix',
};
export const operators: Record<string, string> = {
  eq: 'Equals', ne: 'Not equals', contains: 'Contains', not_contains: 'Does not contain',
  starts_with: 'Starts with', ends_with: 'Ends with', in: 'In', not_in: 'Not in',
  empty: 'Is empty', not_empty: 'Is not empty', gt: 'Greater than', gte: 'Greater than or equal',
  lt: 'Less than', lte: 'Less than or equal', between: 'Between', in_subnet: 'In subnet',
};
export const categories: Record<string, string> = {
  asset: 'Assets', software: 'Software', hardware: 'Hardware', network: 'Network',
  audit: 'Audit events', change: 'Changes', group: 'Software groups', user: 'Users', count: 'Counts',
};
export const emptyGroup = (): Group => ({ kind: 'group', operator: 'AND', conditions: [] });
export const lines = (value: string) => value.split('\n').map((entry) => entry.trim()).filter(Boolean);

export function cleanGroup(group: Group): Group {
  return { ...group, conditions: group.conditions.map((node) => {
    if (node.kind === 'group') return cleanGroup(node);
    if (node.kind !== 'condition') return { ...node, conditions: cleanGroup(node.conditions) };
    if (Array.isArray(node.value)) return { ...node, value: node.value.map((value) => value.trim()).filter(Boolean) };
    return node;
  }) };
}
