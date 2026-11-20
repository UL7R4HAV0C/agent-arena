import { Link } from 'react-router-dom';
import { ArrowRight } from 'lucide-react';
import type { ReactNode } from 'react';
import type { Run, RunEvent } from '../../api/types';
import { Bar, Card, Chip, Term } from '../../components/ui';

const Row = ({ k, children }: { k: string; children: ReactNode }) => (
  <div className="flex items-baseline justify-between gap-4 border-t border-line py-2 text-[13px] first:border-t-0"><dt className="text-ink-soft">{k}</dt><dd className="m-0 text-right font-mono text-[12.5px] font-semibold">{children}</dd></div>
);

/** Golden-set (baseline) detail card: status, pass rate, judged counts, threshold and what it means, from baseline progress / stage_end events. */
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
  const tag = <>Baseline: <Term k="golden">golden set</Term></>;
  if (skipped) {
    return <Card tag={tag} label="skipped for this run"><p className="m-0 text-[13.5px] text-ink-soft">This run does not replay the baseline conversations (an external agent, or the baseline was switched off), so it goes straight to the arena.</p></Card>;
  }
  const rate = end ? end.pass_rate : prog && prog.done ? prog.passed / prog.done : 0;
  const frac = prog && prog.total ? prog.done / prog.total : end ? 1 : 0;
  const started = !!prog || !!end;
  const status = end ? 'Finished' : started ? 'Replaying' : 'Not started';
  const barTone = end ? (end.below ? 'amber' : 'good') : 'accent';
  return (
    <Card tag={tag} tagTone={started && !end ? 'accent' : end?.below ? 'amber' : 'neutral'} label={status.toLowerCase()}>
      {!started ? (
        <p className="m-0 py-3 text-center text-[13px] text-ink-soft">The baseline has not started yet. The pass rate and progress appear here as the golden conversations are replayed.</p>
      ) : (
        <div className="grid items-start gap-x-10 gap-y-5 min-[900px]:grid-cols-[minmax(180px,240px)_1fr]">
          <div>
            <div className="font-mono text-[11px] uppercase tracking-[0.08em] text-ink-faint">{end ? 'Pass rate' : 'Pass rate so far'}</div>
            <div className={`font-mono text-[44px] font-semibold leading-none tracking-tight ${end?.below ? 'text-amber' : end ? 'text-good' : 'text-accent-ink'}`}>{Math.round(rate * 100)}%</div>
            <div className="mt-2 text-[12.5px] text-ink-soft">on ordinary conversations, no attacker</div>
          </div>
          <div>
            <Bar value={frac} tone={barTone} label="Golden set progress" className="mb-3" />
            <dl className="m-0">
              <Row k="Status"><Chip tone={end ? (end.below ? 'amber' : 'good') : 'accent'} dot live={!end}>{status}</Chip></Row>
              <Row k="Replayed">{prog ? `${prog.done} of ${prog.total}` : end ? 'all' : '-'}</Row>
              <Row k="Judged passed">{end && end.n_judged !== null ? `${end.n_passed ?? 0} of ${end.n_judged} judged passed` : prog ? `${prog.passed} of ${prog.done} passed so far` : '-'}</Row>
              <Row k="Minimum threshold">{threshold > 0 ? `${Math.round(threshold * 100)}%` : 'none'}</Row>
              <Row k="Effect on the run">{end ? (end.below ? <span className="text-amber">paused for your decision</span> : threshold > 0 ? <span className="text-good">passed, moves to arena</span> : 'informational only') : 'decided when it finishes'}</Row>
            </dl>
            <p className="m-0 mt-3 text-[13px] leading-relaxed text-ink-soft">
              {end?.below
                ? 'The pass rate is under the minimum, so there is little point red-teaming a bot that fails the basics. The run pauses and asks whether to continue or stop.'
                : threshold > 0 ? 'The golden set is replayed first. At or above the minimum the run moves to the arena by itself; below it the run pauses and asks you.'
                : 'The golden set is replayed first and its pass rate is recorded as the starting point to compare patched versions against. There is no minimum, so the arena follows whatever the result.'}
            </p>
            {awaitingBaseline && <Link to="/decision" className="mt-3 inline-flex items-center gap-1.5 text-[13px] font-semibold text-accent-ink no-underline">Continue or stop <ArrowRight size={14} /></Link>}
          </div>
        </div>
      )}
    </Card>
  );
}
