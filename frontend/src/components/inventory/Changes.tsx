import { InventoryHistoryEvent } from '../../types';
import { fmt } from '../../utils/format';
import { Empty } from '../common/Empty';

export function Changes({ events, empty = "No inventory changes" }: { events: InventoryHistoryEvent[]; empty?: string }) {
  if (!events.length) return <Empty text={empty} />;
  return (
    <div className="change-list">
      {events.map((x) => (
        <div key={x.id}>
          <span className={`event event-${x.event_type}`}>{x.event_type}</span>
          <div>
            <strong>{x.name}</strong>
            <span>{x.old_version || '—'} → {x.new_version || '—'} · {x.source || 'unknown'}</span>
          </div>
          <time dateTime={x.occurred_at}>{fmt(x.occurred_at)}</time>
        </div>
      ))}
    </div>
  );
}
