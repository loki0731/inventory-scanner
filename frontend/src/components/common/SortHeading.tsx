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
