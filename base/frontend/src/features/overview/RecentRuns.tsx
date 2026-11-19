import { Link, useNavigate } from 'react-router-dom';
import { ArrowRight, CirclePlus } from 'lucide-react';
import { useRuns } from '../../api/hooks';
import { Button, Card, Chip, Empty, ErrorState, Loading } from '../../components/ui';
import { STATUS_LABEL, STATUS_TONE } from '../../components/shell/status';
import { cn } from '../../lib/cn';
import { timeAgo } from '../../lib/format';

export function RecentRuns({ activeId, onSelect }: { activeId: string | null; onSelect: (id: string) => void }) {
  const runs = useRuns();
  const nav = useNavigate();
  const items = (runs.data ?? []).slice(0, 8);
  return (
    <Card tag="Recent runs" label={items.length ? 'click a run to show it in the chart above' : undefined} flush>
      {runs.isLoading ? <Loading label="Loading runs" />
        : runs.error ? <ErrorState error={runs.error} onRetry={() => void runs.refetch()} title="Could not load runs" />
        : items.length === 0 ? <Empty title="No runs yet" action={<Button variant="primary" icon={<CirclePlus size={16} />} onClick={() => nav('/new')}>Start a run</Button>}>When you start a run it shows up here, newest first.</Empty>
        : (
          <ul className="m-0 list-none p-0">
            {items.map((r) => (
              <li key={r.id} className="flex items-center border-t border-line first:border-t-0">
                <button type="button" aria-pressed={r.id === activeId} onClick={() => onSelect(r.id)}
                  className={cn('flex min-w-0 flex-1 cursor-pointer flex-wrap items-center gap-3 border-none bg-transparent px-[18px] py-3 text-left text-[13.5px] transition-colors hover:bg-surface-2', r.id === activeId && 'bg-accent-tint hover:bg-accent-tint')}>
                  <span className="inline-flex w-[112px] shrink-0"><Chip tone={STATUS_TONE[r.status]} dot live={r.status === 'running'}>{STATUS_LABEL[r.status]}</Chip></span>
                  <span className="min-w-[120px] font-mono text-[12.5px] font-semibold">{r.start_version}{r.current_version && r.current_version !== r.start_version ? ` → ${r.current_version}` : ''}</span>
                  <span className="font-mono text-[11.5px] text-ink-faint">round {Math.max(1, r.current_round)}</span>
                  <span className="ml-auto font-mono text-[11.5px] text-ink-soft">{timeAgo(r.started_at)}</span>
                </button>
                <Link to="/live" onClick={() => onSelect(r.id)} aria-label={`Open run ${r.id.slice(0, 8)} in Live run`} className="mr-3 inline-flex h-8 w-8 items-center justify-center rounded-lg text-ink-soft no-underline hover:bg-surface-2 hover:text-accent-ink"><ArrowRight size={16} /></Link>
              </li>
            ))}
          </ul>
        )}
    </Card>
  );
}
