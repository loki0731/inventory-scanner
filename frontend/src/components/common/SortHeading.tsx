import { useState } from 'react';

export type SortDirection = 'ascending' | 'descending';

export function SortHeading({ label, direction, onClick }: {
  label: string;
  direction?: SortDirection;
  onClick: () => void;
}) {
  return (
    <th scope="col" aria-sort={direction}>
      <button type="button" className="sort-heading" onClick={onClick}>
        {label}<span aria-hidden="true">{direction === 'ascending' ? '↑' : direction === 'descending' ? '↓' : '↕'}</span>
      </button>
    </th>
  );
}

export function useTableSort<Field extends string | number>(onChange?: () => void, initial?: {
  field: Field;
  direction: SortDirection;
}) {
  const [sort, setSort] = useState(initial);
  function heading(field: Field, label: string) {
    return <SortHeading key={field} label={label} direction={sort?.field === field ? sort.direction : undefined}
      onClick={() => {
        setSort((current) => ({ field, direction: current?.field === field && current.direction === 'ascending'
          ? 'descending' : 'ascending' }));
        onChange?.();
      }} />;
  }
  return { sort, heading };
}

export function sortParams(sort?: { field: string; direction: SortDirection }): Record<string, string> {
  return sort ? { sort: sort.field, direction: sort.direction === 'ascending' ? 'asc' : 'desc' } : {};
}

export type SortValue = string | number | null | undefined;
const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });

export function sortRows<Row, Field extends string | number>(rows: Row[],
  sort: { field: Field; direction: SortDirection } | undefined, value: (row: Row, field: Field) => SortValue) {
  if (!sort) return rows;
  const multiplier = sort.direction === 'ascending' ? 1 : -1;
  return rows.map((row) => ({ row, value: value(row, sort.field) })).sort((a, b) => {
    if (a.value == null || a.value === '') return b.value == null || b.value === '' ? 0 : 1;
    if (b.value == null || b.value === '') return -1;
    const comparison = typeof a.value === 'number' && typeof b.value === 'number'
      ? a.value - b.value : collator.compare(String(a.value), String(b.value));
    return multiplier * comparison;
  }).map(({ row }) => row);
}
