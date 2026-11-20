/** Verdict and step summaries derived only from the Run (rounds, attempts, gate). Nothing here is invented: no gate result means "pending". */
import type { AttemptSummary, Run, RoundSummary } from '../../api/types';
import { groupGateReasons, normalizeReasons } from './helpers';

export type VerdictKind = 'pass' | 'fail' | 'inconclusive' | 'pending';
export interface RunVerdict { kind: VerdictKind; reason: string; subject: string; version: string | null; round?: RoundSummary; attempt?: AttemptSummary }

const lower = (s: string) => (s ? s[0].toLowerCase() + s.slice(1) : s);

/** One sentence from a gate result: the largest blocking reasons for fail/inconclusive, a plain pass sentence otherwise. */
export function gateSentence(a: AttemptSummary, version: string): string {
  const g = a.gate;
  if (!g) return 'The gate has not run for this attempt.';
  if (g.status === 'pass') return `The gate compared ${version} with the original on the same conversations and found nothing blocking${a.promoted ? '; it was promoted' : ''}.`;
  const groups = groupGateReasons(normalizeReasons(g.reasons));
  const head = groups.slice(0, 2).map((x, i) => (i ? lower(x.title) : x.title)).join(', and ');
  const more = groups.length > 2 ? ` (+${groups.length - 2} more)` : '';
  if (!groups.length) return g.status === 'fail' ? 'The gate failed and gave no reason.' : 'The gate could not decide and gave no reason.';
  return `${g.status === 'fail' ? 'Blocked' : 'Inconclusive'}: ${lower(head)}${more}.`;
}

export function attemptVerdict(run: Run, round: RoundSummary, a: AttemptSummary | undefined): RunVerdict {
  const version = a?.patch_version ?? round.version;
  const subject = `${version} · round ${round.round}${a && round.attempts.length > 1 ? ` · attempt ${a.attempt}` : ''}`;
  if (a?.gate) {
    const k = a.gate.status;
    return { kind: k === 'pass' ? 'pass' : k === 'fail' ? 'fail' : 'inconclusive', reason: gateSentence(a, version), subject, version, round, attempt: a };
  }
  let reason = 'The gate has not run yet.';
  if (!a && round.clean) reason = `Round ${round.round} was clean: the attackers found no verified failure, so no patch or gate was needed.`;
  else if (a?.decision === ('patch_rejected' as string) || a?.decision === 'reject') reason = 'The patch was rejected before testing, so the gate never ran.';
  else if (!['queued', 'running', 'paused', 'awaiting_decision'].includes(run.status)) reason = 'No gate result was recorded for this attempt.';
  return { kind: 'pending', reason, subject, version, round, attempt: a };
}

/** The verdict of the whole run: the promoted attempt, else the newest attempt that has a gate result, else the newest round. */
export function runVerdict(run: Run | null | undefined): RunVerdict | null {
  const rounds = run?.rounds ?? [];
  if (!run || !rounds.length) return null;
  for (let i = rounds.length - 1; i >= 0; i--) {
    const at = rounds[i].attempts;
    const hit = at.find((x) => x.promoted && x.gate) ?? [...at].reverse().find((x) => x.gate);
    if (hit) return attemptVerdict(run, rounds[i], hit);
  }
  const last = rounds[rounds.length - 1];
  return attemptVerdict(run, last, last.attempts[last.attempts.length - 1]);
}
