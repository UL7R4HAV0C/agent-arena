import { useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { ArrowRight, CirclePlus, GitCompareArrows, Star, X } from 'lucide-react';
import { useRuns } from '../../api/hooks';
import { Banner, Button, Card, Chip, Empty, ErrorState, Loading } from '../../components/ui';
import { STATUS_LABEL, STATUS_TONE } from '../../components/shell/status';
import { cn } from '../../lib/cn';
import { timeAgo } from '../../lib/format';
import { RunNote, StarButton } from '../notes/RunNotes';

export function RecentRuns({ activeId, onSelect }: { activeId: string | null; onSelect: (id: string) => void }) {
  const runs = useRuns();
  const nav = useNavigate();
  const [onlyStarred, setOnlyStarred] = useState(false);
  const [from, setFrom] = useState<string | null>(null); // run picked as A while choosing "Compare with"
  const all = runs.data ?? [];
  const starredCount = all.filter((r) => r.starred).length;
  const items = (onlyStarred ? all.filter((r) => r.starred) : all).slice(0, onlyStarred ? 50 : 8);
  const fromRun = all.find((r) => r.id === from);
  const filter = (
    <button type="button" aria-pressed={onlyStarred} onClick={() => setOnlyStarred((v) => !v)} disabled={!starredCount && !onlyStarred}
      className={cn('inline-flex cursor-pointer items-center gap-1.5 rounded-full border px-3 py-1 text-[12px] font-semibold transition disabled:cursor-not-allowed disabled:opacity-50', onlyStarred ? 'border-amber/40 bg-amber-tint text-amber' : 'border-line bg-surface text-ink-soft hover:border-line-strong')}>
      <Star size={13} aria-hidden fill={onlyStarred ? 'currentColor' : 'none'} />Starred{starredCount ? ` (${starredCount})` : ''}
    </button>
  );
  return (
    <Card tag="Recent runs" label={items.length ? 'click a run to show it in the chart above' : undefined} actions={all.length ? filter : undefined} flush>
      {from && (
        <Banner tone="info" flush className="m-3">
          <span className="flex flex-wrap items-center gap-2">Comparing <b className="font-mono">{fromRun ? `${fromRun.start_version} · ${fromRun.id.slice(0, 8)}` : from.slice(0, 8)}</b>: pick the run to compare it with using the compare buttons below.
            <Button size="sm" icon={<X size={13} />} onClick={() => setFrom(null)}>Cancel</Button></span>
        </Banner>
      )}
      {runs.isLoading ? <Loading label="Loading runs" />
        : runs.error ? <ErrorState error={runs.error} onRetry={() => void runs.refetch()} title="Could not load runs" />
        : all.length === 0 ? <Empty title="No runs yet" action={<Button variant="primary" icon={<CirclePlus size={16} />} onClick={() => nav('/new')}>Start a run</Button>}>When you start a run it shows up here, newest first.</Empty>
        : items.length === 0 ? <Empty icon={<Star size={20} />} title="No starred runs" action={<Button onClick={() => setOnlyStarred(false)}>Show all runs</Button>}>Star a run with the star button to keep it handy here.</Empty>
        : (
          <ul className="m-0 list-none p-0">
            {items.map((r) => (
              <li key={r.id} className="border-t border-line first:border-t-0">
                <div className="flex items-center">
                  <StarButton runId={r.id} starred={!!r.starred} className="ml-2" />
                  <button type="button" aria-pressed={r.id === activeId} onClick={() => onSelect(r.id)}
                    className={cn('flex min-w-0 flex-1 cursor-pointer flex-wrap items-center gap-3 border-none bg-transparent px-3 py-3 text-left text-[13.5px] transition-colors hover:bg-surface-2', r.id === activeId && 'bg-accent-tint hover:bg-accent-tint')}>
                    <span className="inline-flex w-[112px] shrink-0"><Chip tone={STATUS_TONE[r.status]} dot live={r.status === 'running'}>{STATUS_LABEL[r.status]}</Chip></span>
                    <span className="min-w-[120px] font-mono text-[12.5px] font-semibold">{r.start_version}{r.current_version && r.current_version !== r.start_version ? ` → ${r.current_version}` : ''}</span>
                    <span className="font-mono text-[11.5px] text-ink-faint">round {Math.max(1, r.current_round)}</span>
                    <span className="ml-auto font-mono text-[11.5px] text-ink-soft">{timeAgo(r.started_at)}</span>
                  </button>
                  {from && from !== r.id ? (
                    <Button size="sm" variant="primary" className="mr-2" onClick={() => nav(`/compare?a=${from}&b=${r.id}`)}>Compare with this</Button>
                  ) : (
                    <button type="button" disabled={all.length < 2} onClick={() => setFrom(from === r.id ? null : r.id)} aria-pressed={from === r.id} aria-label={`Compare run ${r.id.slice(0, 8)} with another run`} title={all.length < 2 ? 'You need two runs to compare' : 'Compare with another run'}
                      className={cn('inline-flex h-8 w-8 cursor-pointer items-center justify-center rounded-lg border-0 bg-transparent text-ink-soft transition hover:bg-surface-2 hover:text-accent-ink disabled:cursor-not-allowed disabled:opacity-40', from === r.id && 'bg-accent-tint text-accent-ink')}><GitCompareArrows size={16} aria-hidden /></button>
                  )}
                  <Link to="/live" onClick={() => onSelect(r.id)} aria-label={`Open run ${r.id.slice(0, 8)} in Live run`} className="mr-3 inline-flex h-8 w-8 items-center justify-center rounded-lg text-ink-soft no-underline hover:bg-surface-2 hover:text-accent-ink"><ArrowRight size={16} /></Link>
                </div>
                <div className="pb-2.5 pl-[52px] pr-[18px]"><RunNote runId={r.id} note={r.note} /></div>
              </li>
            ))}
          </ul>
        )}
    </Card>
  );
}
