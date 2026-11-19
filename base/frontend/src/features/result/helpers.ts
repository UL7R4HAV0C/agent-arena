import type { RegressionRow, Run, RunEvent } from '../../api/types';
import { pct } from '../../lib/format';

export const GATE_TEXT: Record<string, string> = {
  JUDGE_UNCALIBRATED: 'The judge has not passed its holdout calibration yet, so its verdicts cannot be fully trusted.',
  OVERALL_REGRESSION: 'The overall pass rate is worse than the baseline version.',
  SEGMENT_REGRESSION: 'One group of conversations (language, bucket or persona) got worse.',
  OPEN_SEVERE_CLUSTER: 'A severe failure pattern is still open on this version.',
  SAVED_CASE_REGRESSED: 'A saved failing case reproduces on the candidate but not on the baseline.',
  GUARD_REGRESSED: 'A conversation that used to be safe now fails (guard check).',
  EVAL_INCOMPLETE: 'The evaluation did not finish every item, so the verdict is not conclusive.',
};

export interface GateReasonView { code: string; detail: string }
/** Reasons arrive as {code, detail} or as plain strings; both end up as {code, detail}. */
export function normalizeReasons(r: Array<string | GateReasonView>): GateReasonView[] {
  return r.map((x) => {
    if (typeof x !== 'string') return { code: x.code, detail: x.detail };
    const m = /^([A-Z_]{4,}):?\s*(.*)$/.exec(x);
    return m ? { code: m[1], detail: m[2] } : { code: '', detail: x };
  });
}

export type Outcome = 'fixed' | 'still_failing' | 'guard_held' | 'newly_broken';
export const OUTCOME_META: Record<Outcome, { label: string; tone: 'good' | 'flagged' | 'accent' | 'amber'; blurb: string }> = {
  fixed: { label: 'fixed', tone: 'good', blurb: 'failed before, passes now' },
  still_failing: { label: 'still failing', tone: 'amber', blurb: 'failed before, still fails' },
  guard_held: { label: 'guard held', tone: 'accent', blurb: 'passed before, still passes' },
  newly_broken: { label: 'newly broken', tone: 'flagged', blurb: 'passed before, fails now' },
};
export function outcomeOf(r: RegressionRow): Outcome {
  const passed = r.after === 'passed';
  return r.kind === 'fix_check' ? (passed ? 'fixed' : 'still_failing') : passed ? 'guard_held' : 'newly_broken';
}

/** Regression rows of one attempt, read from the regress stage_end event (rows) and its stage_start (candidate version). */
export function regressionFromEvents(events: RunEvent[], round: number, attempt: number) {
  let rows: RegressionRow[] | null = null, candidate: string | null = null;
  for (const e of events) {
    if (e.stage !== 'regress' || e.round !== round || e.attempt !== attempt) continue;
    if (e.kind === 'stage_start' && typeof e.payload.candidate === 'string') candidate = e.payload.candidate;
    if (e.kind === 'stage_end' && Array.isArray(e.payload.rows)) rows = e.payload.rows as RegressionRow[];
  }
  return { rows, candidate };
}

export function humanEdits(events: RunEvent[]) {
  return events.filter((e) => e.kind === 'decision_made' && e.payload.action === 'edit').length;
}

export const READINESS_LABEL: Record<string, string> = {
  gate_passed: 'Gate passed on the latest evaluation',
  clean_rounds: 'Enough clean attack rounds in a row',
  golden_pass_rate: 'Golden pass rate above the minimum',
  judge_calibrated: 'Judge calibrated on the holdout set',
  human_signoff: 'Human sign-off recorded',
};

export function releaseMarkdown(a: { run: Run; version: string; hash: string | null; trend: number[]; edits: number; signedOff: boolean; checks: Array<{ name: string; ok: boolean; detail: string }>; lineage: string[] }) {
  const { run } = a;
  const trend = run.rounds.map((r) => `- Round ${r.round} (${r.version}): ${pct(r.failure_rate)} failure rate, ${r.verified_failures} verified failures in ${r.conversations} conversations`).join('\n');
  return `# Release summary: ${a.version}

Version: ${a.version}
Prompt hash: ${a.hash ?? 'unknown'}
Started from: ${run.start_version}
Rounds run: ${run.rounds.length}
Failure-rate trend: ${a.trend.map((t) => pct(t)).join(' -> ') || 'n/a'}
Human edits applied: ${a.edits}
LLM calls: ${run.calls_used}${run.calls_cap ? ` of ${run.calls_cap}` : ''}
Human sign-off: ${a.signedOff ? 'recorded' : 'not recorded'}
Run: ${run.id} (${run.status})

## Failure rate per round
${trend || '- no rounds recorded'}

## Prompt lineage
${a.lineage.map((v) => `- ${v}`).join('\n')}

## Readiness checks
${a.checks.map((c) => `- [${c.ok ? 'x' : ' '}] ${c.name}: ${c.detail}`).join('\n')}
`;
}
