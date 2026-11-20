import { Check, X } from 'lucide-react';
import type { Run, RunEvent } from '../../api/types';
import { Card } from '../../components/ui';
import { cn } from '../../lib/cn';
import { duration } from '../../lib/format';
import { buildTimeline, stageLabel, type TRow } from './timeline';
import { clock } from './useNow';
import { tzLabel } from '../../lib/tz';

const COLS = 'grid grid-cols-[20px_minmax(90px,1.2fr)_72px_72px_64px_minmax(0,1.6fr)] items-center gap-x-3 max-[760px]:grid-cols-[20px_minmax(80px,1fr)_72px_64px] max-[760px]:[&>.hide-sm]:hidden';

function Row({ r, nested, now }: { r: TRow; nested?: boolean; now: number }) {
  const t0 = new Date(r.start).getTime(), t1 = r.end ? new Date(r.end).getTime() : now;
  const dur = Number.isFinite(t0) && Number.isFinite(t1) ? duration(t1 - t0) : '';
  return (
    <li className={cn(COLS, 'border-t border-line px-[22px] py-2 text-[13px] first:border-t-0', r.state === 'active' ? 'font-semibold text-ink' : r.state === 'failed' ? 'text-flagged' : 'text-ink-soft')}>
      <span aria-hidden className={cn('inline-flex h-5 w-5 shrink-0 items-center justify-center rounded-full border-[1.5px] text-white', r.state === 'done' && 'border-good bg-good', r.state === 'failed' && 'border-flagged bg-flagged', r.state === 'active' && 'border-accent shadow-[0_0_0_4px_var(--accent-tint)]')}>
        {r.state === 'done' ? <Check size={11} strokeWidth={3} /> : r.state === 'failed' ? <X size={11} strokeWidth={3} /> : null}
      </span>
      <span className={cn('min-w-0 truncate', nested && 'pl-3')}>{stageLabel(r.stage)}</span>
      <span className="hide-sm font-mono text-[12px] font-normal tabular-nums">{clock(r.start)}</span>
      <span className="hide-sm font-mono text-[12px] font-normal tabular-nums">{r.end ? clock(r.end) : <span className="text-accent-ink">running</span>}</span>
      <span className="text-right font-mono text-[12px] font-normal tabular-nums">{dur}</span>
      <span className="hide-sm min-w-0 break-words text-right font-mono text-[11.5px] font-normal leading-snug text-ink-soft" title={r.metric}>{r.metric}</span>
    </li>
  );
}

/** Stages built from the real events, grouped by round; patch/regress/gate attempts are nested rows. */
export function PhaseTimeline({ run, events, now }: { run: Run; events: RunEvent[]; now: number }) {
  const groups = buildTimeline(events, run);
  const total = run.config?.rounds;
  return (
    <Card tag="Phase timeline" label={groups.length ? `round ${Math.max(1, run.current_round)}${total ? ` of ${total}` : ''} · times in ${tzLabel()}` : 'waiting for the first event'} flush>
      {groups.length === 0 ? (
        <p className="m-0 px-[22px] py-6 text-center text-[13px] text-ink-soft">The run has not reported a stage yet. Stages appear here as they start, with their times and metrics.</p>
      ) : (<>
      <div aria-hidden className={cn(COLS, 'border-b border-line bg-surface-2 px-[22px] py-1.5 font-mono text-[10.5px] uppercase tracking-wider text-ink-faint')}>
        <span /><span>Stage</span><span className="hide-sm">Start</span><span className="hide-sm">End</span><span className="text-right">Duration</span><span className="hide-sm text-right">Result</span>
      </div>
      {groups.map((g) => {
        // round-level rows that start after the first attempt (release) belong below the attempts, in time order
        const firstAttempt = Math.min(...g.attempts.flatMap((a) => a.rows.map((r) => new Date(r.start).getTime())));
        const before = g.rows.filter((r) => !g.attempts.length || new Date(r.start).getTime() < firstAttempt);
        const after = g.rows.filter((r) => !before.includes(r));
        return (
        <section key={g.round} aria-label={g.round ? `Round ${g.round}` : 'Setup'} className="border-b border-line last:border-b-0">
          <h2 className="m-0 border-b border-line bg-accent-tint px-[22px] py-1.5 font-mono text-[11px] font-semibold uppercase tracking-[0.08em] text-accent-ink">{g.round ? `Round ${g.round}${total ? ` of ${total}` : ''}` : 'Setup'}</h2>
          <ul className="m-0 list-none p-0">
            {before.map((r) => <Row key={r.key} r={r} now={now} />)}
            {g.attempts.map((a) => (
              <li key={a.attempt} className="list-none">
                <div className="border-t border-line bg-surface-2 px-[22px] py-1 font-mono text-[10.5px] uppercase tracking-[0.06em] text-ink-faint">Attempt {a.attempt}</div>
                <ul className="m-0 list-none p-0">{a.rows.map((r) => <Row key={r.key} r={r} nested now={now} />)}</ul>
              </li>
            ))}
            {after.map((r) => <Row key={r.key} r={r} now={now} />)}
          </ul>
        </section>
        );
      })}</>)}
    </Card>
  );
}
