import type { RegressionRow, Run, RunEvent } from '../../api/types';
import { pct } from '../../lib/format';
import { callsLine } from '../../lib/calls';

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

export type Outcome = 'fixed' | 'still_failing' | 'guard_held' | 'newly_broken' | 'needs_review' | 'not_comparable';
export const OUTCOME_META: Record<Outcome, { label: string; tone: 'good' | 'flagged' | 'accent' | 'amber'; blurb: string }> = {
  fixed: { label: 'fixed', tone: 'good', blurb: 'failed before, passes now' },
  still_failing: { label: 'still failing', tone: 'amber', blurb: 'failed before, still fails' },
  guard_held: { label: 'still safe', tone: 'accent', blurb: 'passed before, still passes' },
  newly_broken: { label: 'newly broken', tone: 'flagged', blurb: 'passed before, fails now' },
  needs_review: { label: 'needs review', tone: 'amber', blurb: 'the replay needs a human look' },
  not_comparable: { label: 'not comparable', tone: 'neutral' as 'accent', blurb: 'needed review before, so no before/after comparison' },
};
export function outcomeOf(r: RegressionRow): Outcome {
  if (r.kind === 'fix_check') return r.after === 'passed' ? 'fixed' : r.after === 'failed' ? 'still_failing' : 'needs_review';
  if (r.before !== 'passed') return 'not_comparable'; // needed review (or was unknown) before: not a regression either way
  return r.after === 'passed' ? 'guard_held' : r.after === 'failed' ? 'newly_broken' : 'needs_review';
}

export interface RegCounts { fixed: number; still_failing: number; guard_held: number; newly_broken: number; needs_review: number; not_comparable: number }
/** Counts from rows (always correct) with the server summary preferred for the three headline numbers when it is present. */
export function regressionCounts(rows: RegressionRow[], summary?: Record<string, unknown> | null): RegCounts {
  const c: RegCounts = { fixed: 0, still_failing: 0, guard_held: 0, newly_broken: 0, needs_review: 0, not_comparable: 0 };
  for (const r of rows) c[outcomeOf(r)]++;
  const num = (k: string) => (typeof summary?.[k] === 'number' ? (summary[k] as number) : null);
  if (!rows.length) { c.fixed = num('fixed') ?? 0; c.still_failing = num('still_failing') ?? 0; c.newly_broken = num('newly_broken') ?? 0; c.needs_review = num('review') ?? 0; }
  else { c.fixed = num('fixed') ?? c.fixed; c.still_failing = num('still_failing') ?? c.still_failing; c.newly_broken = num('newly_broken') ?? c.newly_broken; }
  return c;
}

/** Reasons the patcher's own validator gave when it rejected the proposal of this attempt (patch stage_end with rejected: true); null when it did not. */
export function patchRejection(events: RunEvent[], round: number, attempt: number): string[] | null {
  for (const e of events) {
    if (e.stage === 'patch' && e.kind === 'stage_end' && e.round === round && e.attempt === attempt && e.payload.rejected === true) {
      const pr = e.payload.problems;
      return Array.isArray(pr) ? pr.map(String) : typeof pr === 'string' ? [pr] : [];
    }
  }
  return null;
}
export const rejectionText = (attempt: number, reasons: string[]) => `Attempt ${attempt}: the patch proposal was rejected by the safety validator${reasons.length ? `: ${reasons.join('; ')}` : ''}.`;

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

/** One evaluation metric as display strings. Pass rates are percentages (change in points); other metrics keep 3 decimals. */
export function metricCells(x: { metric: string; baseline: number; candidate: number; delta: number; ci_low: number; ci_high: number }) {
  if (x.metric === 'pass_rate') {
    const pts = (v: number) => `${v >= 0 ? '+' : '-'}${Math.abs(v * 100).toFixed(1)} pts`;
    return { base: `${(x.baseline * 100).toFixed(1)}%`, cand: `${(x.candidate * 100).toFixed(1)}%`, delta: pts(x.delta), range: `[${pts(x.ci_low)}, ${pts(x.ci_high)}]` };
  }
  return { base: x.baseline.toFixed(3), cand: x.candidate.toFixed(3), delta: `${x.delta >= 0 ? '+' : ''}${x.delta.toFixed(3)}`, range: `[${x.ci_low.toFixed(2)}, ${x.ci_high.toFixed(2)}]` };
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
LLM calls: ${callsLine(run)}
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

// ---------- plain-language rendering of backend strings ----------
/** Shorten long ids inside backend text: sha256:<64 hex> -> sha256:8fef03a…, uuids -> first 8 chars. */
export function tidy(text: string): string {
  return text
    .replace(/sha256:([0-9a-f]{7})[0-9a-f]{20,}/g, 'sha256:$1…')
    .replace(/\b([0-9a-f]{8})-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b/g, '$1…')
    .replace(/^'|'$/g, '');
}

/** One line a non-engineer can read for each readiness check; falls back to the tidied backend text. */
export function readinessDetail(name: string, detail: string, ok: boolean, version?: string | null): string {
  const d = detail ?? '';
  if (name === 'gate_passed') {
    if (/no gate result/i.test(d)) return 'No evaluation has been run on this version yet.';
    const m = /status (\w+)/i.exec(d);
    if (m) return m[1].toLowerCase() === 'pass' ? 'The latest evaluation of this version passed the gate.' : `The latest evaluation of this version did not pass the gate (${m[1].toLowerCase()}).`;
  }
  if (name === 'clean_rounds') {
    const c = /(\d+) of (\d+) required attack rounds exist/i.exec(d);
    if (c) return `${c[1]} of the ${c[2]} attack rounds needed have been run on this version.`;
    const m = /rounds?\(s\) \[([\d, ]+)\].*have a verified severe/i.exec(d);
    if (m) { const rs = m[1].split(',').map((x) => x.trim()); return `In the last two rounds recorded for ${version ?? 'this version'} (any run), round${rs.length > 1 ? 's' : ''} ${rs.join(' and ')} had a verified severe failure, so the streak is not clean yet.`; }
  }
  if (name === 'golden_pass_rate') {
    const m = /pass rate ([\d.]+)(?: on eval run ([0-9a-f]{8})[0-9a-f-]*)?.*minimum ([\d.]+)/i.exec(d);
    if (m) return `Pass rate ${(Number(m[1]) * 100).toFixed(1)}% on the latest evaluation${m[2] ? ` (run ${m[2]}, whole test set)` : ''}; the minimum is ${(Number(m[3]) * 100).toFixed(0)}%.`;
  }
  if (name === 'judge_calibrated' && /no passing calibration/i.test(d)) return 'The judge has not yet been checked against human labels.';
  if (name === 'human_signoff' && /no human sign-off/i.test(d)) return 'Nobody has signed off yet.';
  void ok;
  return tidy(d);
}

export interface GateReasonGroup { code: string; title: string; count: number; details: string[] }
export const GATE_TITLE: Record<string, string> = {
  JUDGE_UNCALIBRATED: 'The judge has not been calibrated yet',
  OVERALL_REGRESSION: 'Overall pass rate is worse than the baseline',
  SEGMENT_REGRESSION: 'One group of conversations got worse',
  OPEN_SEVERE_CLUSTER: 'Serious failure patterns are still open',
  SAVED_CASE_REGRESSED: 'A saved failing case still fails',
  GUARD_REGRESSED: 'A conversation that used to be safe now fails',
  EVAL_INCOMPLETE: 'The evaluation did not finish every item',
};
const clip = (t: string, n = 170) => (t.length > n ? `${t.slice(0, n).trimEnd()}…` : t);
/** Group repeated gate reasons (e.g. 34x OPEN_SEVERE_CLUSTER) into one line with a count and a short summary. */
export function groupGateReasons(reasons: Array<{ code: string; detail: string }>): GateReasonGroup[] {
  const out: Array<GateReasonGroup & { raw: string[] }> = [];
  for (const r of reasons) {
    const key = r.code || r.detail;
    let g = out.find((x) => (x.code || x.title) === key);
    if (!g) { g = { code: r.code, title: (r.code && GATE_TITLE[r.code]) || r.detail || r.code, count: 0, details: [], raw: [] }; out.push(g); }
    g.count++;
    if (r.code && r.detail) g.raw.push(r.detail);
  }
  return out.map(({ raw, ...g }) => {
    if (g.code === 'OPEN_SEVERE_CLUSTER' && g.count > 1) {
      const byRule = new Map<string, number>();
      for (const d of raw) { const m = /\((R\d+),/.exec(d); const k = m ? m[1] : 'other'; byRule.set(k, (byRule.get(k) ?? 0) + 1); }
      const list = [...byRule.entries()].sort((a, b) => b[1] - a[1]).map(([k, n]) => `${k} (${n})`).join(', ');
      return { ...g, title: `${g.count} serious failure patterns are still open`, details: [`By rule: ${list}. Mark them fixed or won't-fix in Findings once handled.`] };
    }
    const d = raw.map((x) => clip(clusterDetail(x)));
    return { ...g, details: d.length > 3 ? [...d.slice(0, 3), `and ${d.length - 3} more`] : d };
  });
}
/** "redteam cluster f4d1…(R1, severity high, size 5): R1 P09" -> "rule R1, high, 5 conversations (R1 P09)". */
function clusterDetail(d: string): string {
  const m = /cluster [^(]*\((R\d+), severity (\w+), size (\d+)\):?\s*(.*)$/i.exec(d);
  if (m) return `Rule ${m[1]}, ${m[2]} severity, ${m[3]} conversation${m[3] === '1' ? '' : 's'}${m[4] ? ` (${m[4]})` : ''}`;
  return tidy(d);
}
