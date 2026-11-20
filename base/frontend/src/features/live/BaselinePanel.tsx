import { Link } from 'react-router-dom';
import { ArrowRight } from 'lucide-react';
import type { Run, RunEvent } from '../../api/types';
import { Bar, Card, Chip, Gauge, Term } from '../../components/ui';

/** Golden-set progress and pass rate, read from baseline progress / stage_end events. */
export function BaselinePanel({ run, events, awaitingBaseline }: { run: Run; events: RunEvent[]; awaitingBaseline: boolean }) {
  const threshold = typeof run.config?.baseline_min_pass === 'number' ? run.config.baseline_min_pass : 0;
  const skipped = run.config?.skip_baseline === true || (!!run.config?.target_id && run.config.target_id !== 'own');
  let prog: { done: number; total: number; passed: number } | null = null;
  let end: { pass_rate: number; below: boolean; n_judged: number | null; n_passed: number | null } | null = null;
  for (const e of events) {
    if (e.stage !== 'baseline') continue;
    const p = e.payload as Record<string, unknown>;
    if (e.kind === 'progress') prog = { done: Number(p.done ?? 0), total: Number(p.total ?? 0), passed: Number(p.passed ?? 0) };
    if (e.kind === 'stage_end') end = { pass_rate: Number(p.pass_rate ?? 0), below: p.below_threshold === true, n_judged: typeof p.n_judged === 'number' ? p.n_judged : null, n_passed: typeof p.n_passed === 'number' ? p.n_passed : null };
  }
  if (skipped) {
    return <Card tag={<>Baseline: <Term k="golden">golden set</Term></>} label="skipped for this run"><p className="text-[13.5px] text-ink-soft">This run does not replay the baseline conversations (an external agent, or the baseline was switched off), so it goes straight to the arena.</p></Card>;
  }
  const rate = end ? end.pass_rate : prog && prog.done ? prog.passed / prog.done : 0;
  const frac = prog && prog.total ? prog.done / prog.total : end ? 1 : 0;
  const started = !!prog || !!end;
  return (
    <Card tag={<>Baseline: <Term k="golden">golden set</Term></>} tagTone={started && !end ? 'accent' : end?.below ? 'amber' : 'neutral'} label={end ? 'finished' : started ? 'replaying' : 'not started'}>
      {!started ? (
        <p className="py-3 text-center text-[13px] text-ink-soft">The baseline has not started yet. Progress and the pass rate appear here as the conversations are replayed.</p>
      ) : (
        <div className="flex flex-wrap items-start gap-[18px]">
          <Gauge value={rate} label="Pass rate on ordinary conversations" sub="pass rate" threshold={threshold} />
          <div className="min-w-[220px] flex-1">
            <div className="mb-3.5 flex flex-wrap items-center gap-2">
              {end && end.n_judged !== null ? <Chip title={prog ? `${prog.done} of ${prog.total} were replayed; the judge could not score ${prog.total - (end.n_judged ?? 0)}` : undefined}>{end.n_passed ?? 0} of {end.n_judged} judged passed ({Math.round(end.pass_rate * 100)}%)</Chip> : prog && <Chip>{prog.done}/{prog.total} replayed · {prog.passed} passed</Chip>}
              <Chip tone="accent">{threshold > 0 ? `minimum ${Math.round(threshold * 100)}%` : 'no minimum'}</Chip>
              {end && (threshold > 0 ? <Chip tone={end.below ? 'amber' : 'good'}>{end.below ? 'below threshold' : 'above threshold'}</Chip> : <Chip>informational only</Chip>)}
            </div>
            <Bar value={frac} tone={end ? (end.below ? 'amber' : 'good') : 'accent'} label="Golden set progress" />
            <p className="mt-3 text-[13px] text-ink-soft">
              {end?.below
                ? 'The pass rate is under the threshold, so there is little point red-teaming a bot that fails the basics. The run pauses and asks whether to continue or stop.'
                : end ? (threshold > 0 ? 'Passing: the run moves on to the arena automatically.' : 'Recorded as the starting point to compare the patched versions against. The minimum is 0, so the run moves on to the arena whatever the result.')
                : (threshold > 0 ? 'Passing moves the run to the arena automatically.' : 'The pass rate is recorded as the starting point; there is no minimum, so the arena follows automatically.')}
            </p>
            {awaitingBaseline && <Link to="/decision" className="mt-3 inline-flex items-center gap-1.5 text-[13px] font-semibold text-accent-ink no-underline">Continue or stop <ArrowRight size={14} /></Link>}
          </div>
        </div>
      )}
    </Card>
  );
}
