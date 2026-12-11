export function Pagination({ offset, limit, total, onPage, onLimit }: {
  offset: number;
  limit: number;
  total: number;
  onPage: (offset: number) => void;
  onLimit?: (limit: number) => void;
}) {
  const page = Math.floor(offset / limit) + 1;
  const pages = Math.max(1, Math.ceil(total / limit));
  return (
    <footer className="list-pagination" aria-label="Pagination">
      {onLimit && <label>Rows per page
        <select value={limit} onChange={(e) => onLimit(Number(e.target.value))}>
          {[25, 50, 100].map((size) => <option key={size}>{size}</option>)}
        </select>
      </label>}
      <span>{total ? offset + 1 : 0}–{Math.min(offset + limit, total)} of {total}</span>
      <div className="page-controls">
        <button aria-label="Previous page" disabled={page <= 1} onClick={() => onPage(offset - limit)}>‹</button>
        <span>Page {page} of {pages}</span>
        <button aria-label="Next page" disabled={page >= pages} onClick={() => onPage(offset + limit)}>›</button>
      </div>
    </footer>
  );
}
