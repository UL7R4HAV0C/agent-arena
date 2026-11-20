import { Check, X } from 'lucide-react';
import type { Run, RunEvent } from '../../api/types';
import { Card } from '../../components/ui';
import { cn } from '../../lib/cn';
import { duration } from '../../lib/format';
import { buildTimeline, stageLabel, type TRow } from './timeline';
import { clock } from './useNow';
import { tzLabel } from '../../lib/tz';

function Row({ r, nested, now }: { r: TRow; nested?: boolean; now: number }) {
  const t0 = new Date(r.start).getTime(), t1 = r.end ? new Date(r.end).getTime() : now;
  const dur = Number.isFinite(t0) && Number.isFinite(t1) ? duration(t1 - t0) : '';
  return (
    <li className={cn('flex items-center gap-3 border-t border-line py-[9px] text-[13.5px] first:border-t-0', nested && 'ml-[26px] border-l-2 border-l-line pl-3', r.state === 'active' ? 'font-semibold text-ink' : r.state === 'failed' ? 'text-flagged' : 'text-ink-soft')}>
      <span aria-hidden className={cn('inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full border-[1.5px] text-white', r.state === 'done' && 'border-good bg-good', r.state === 'failed' && 'border-flagged bg-flagged', r.state === 'active' && 'border-accent shadow-[0_0_0_4px_var(--accent-tint)]')}>
        {r.state === 'done' ? <Check size={11} strokeWidth={3} /> : r.state === 'failed' ? <X size={11} strokeWidth={3} /> : null}
      </span>
      <span className="min-w-0 flex-1">
        <span className="block truncate">{stageLabel(r.stage)}</span>
        <span className="block font-mono text-[11px] font-normal text-ink-faint">{clock(r.start)}{r.end ? ` → ${clock(r.end)}` : ' → now'} · {dur}</span>
      </span>
      <span className="max-w-[24ch] break-words text-right font-mono text-[11px] font-normal leading-snug text-ink-soft" title={r.metric}>{r.metric}</span>
    </li>
  );
}

/** Stages built from the real events, grouped by round; patch/regress/gate attempts are nested rows. */
export function PhaseTimeline({ run, events, now }: { run: Run; events: RunEvent[]; now: number }) {
  const groups = buildTimeline(events, run);
  const total = run.config?.rounds;
  return (
    <Card tag="Phase timeline" label={groups.length ? `round ${Math.max(1, run.current_round)}${total ? ` of ${total}` : ''} · times in ${tzLabel()}` : 'waiting for the first event'} bodyClassName="!pt-3 !pb-3">
      {groups.length === 0 ? (
        <p className="py-6 text-center text-[13px] text-ink-soft">The run has not reported a stage yet. Stages appear here as they start, with their times and metrics.</p>
      ) : groups.map((g) => {
        // round-level rows that start after the first attempt (release) belong below the attempts, in time order
        const firstAttempt = Math.min(...g.attempts.flatMap((a) => a.rows.map((r) => new Date(r.start).getTime())));
        const before = g.rows.filter((r) => !g.attempts.length || new Date(r.start).getTime() < firstAttempt);
        const after = g.rows.filter((r) => !before.includes(r));
        return (
        <section key={g.round} aria-label={g.round ? `Round ${g.round}` : 'Setup'} className="mb-3 last:mb-0">
          <h2 className="mb-1 mt-1 font-mono text-[10.5px] font-semibold uppercase tracking-[0.08em] text-accent-ink">{g.round ? `Round ${g.round}` : 'Setup'}</h2>
          <ul className="m-0 list-none p-0">
            {before.map((r) => <Row key={r.key} r={r} now={now} />)}
            {g.attempts.map((a) => (
              <li key={a.attempt} className="list-none">
                <div className="ml-[26px] mt-1 font-mono text-[10.5px] uppercase tracking-[0.06em] text-ink-faint">Attempt {a.attempt}</div>
                <ul className="m-0 list-none p-0">{a.rows.map((r) => <Row key={r.key} r={r} nested now={now} />)}</ul>
              </li>
            ))}
            {after.map((r) => <Row key={r.key} r={r} now={now} />)}
          </ul>
        </section>
        );
      })}
    </Card>
  );
}
