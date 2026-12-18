import { Children, isValidElement, ReactNode } from 'react';
import { Empty } from '../common/Empty';
import { sortRows, SortValue, useTableSort } from '../common/SortHeading';

function cellValue(cell: ReactNode): SortValue {
  if (typeof cell === 'number' || typeof cell === 'string') return cell === '—' ? null : cell;
  if (isValidElement<{ children?: ReactNode }>(cell)) return cellValue(cell.props.children);
  if (Array.isArray(cell)) return Children.toArray(cell).map(cellValue).filter((value) => value != null).join(' ');
  return null;
}

export function InventoryTable({ headers, rows, empty, values, page }: {
  headers: ReactNode[];
  rows: ReactNode[][];
  empty: string;
  values?: SortValue[][];
  page?: { offset: number; limit: number; reset: () => void };
}) {
  const { sort, heading } = useTableSort<number>(page?.reset);
  const ordered = sortRows(rows.map((row, index) => ({ row, index })), sort,
    ({ row, index }, field) => values ? values[index][field] : cellValue(row[field]));
  const visible = page ? ordered.slice(page.offset, page.offset + page.limit) : ordered;
  return rows.length ? <div className="table-wrap">
    <table className="compact-table">
      <thead><tr>{headers.map((title, index) => typeof title === 'string' ? heading(index, title) : title)}</tr></thead>
      <tbody>{visible.map(({ row, index }) => <tr key={index}>{row.map((cell, j) => <td key={j}>{cell ?? '—'}</td>)}</tr>)}</tbody>
    </table>
  </div> : <Empty text={empty} />;
}
