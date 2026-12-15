import { ReactNode } from 'react';
import { Empty } from '../common/Empty';

export function InventoryTable({ headers, rows, empty }: { headers: ReactNode[]; rows: ReactNode[][]; empty: string }) {
  return rows.length ? <div className="table-wrap">
    <table className="compact-table">
      <thead><tr>{headers.map((title) => typeof title === "string" ? <th key={title}>{title}</th> : title)}</tr></thead>
      <tbody>{rows.map((row, i) => <tr key={i}>{row.map((cell, j) => <td key={j}>{cell ?? '—'}</td>)}</tr>)}</tbody>
    </table>
  </div> : <Empty text={empty} />;
}
