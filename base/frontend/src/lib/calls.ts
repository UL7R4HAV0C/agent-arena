/** Call counting. The run's cap (`calls_cap`, scope "arena") only limits the attack conversations (`calls_by_activity.redteam`);
 *  `calls_used` counts every activity (judge, evaluation, patch, regression, triage). Never put the total over the cap. */
import type { Run, RunSummary } from '../api/types';

export interface CallSplit {
  /** every LLM call of the run, all activities */
  total: number;
  /** calls the cap applies to (null when the server did not report them) */
  arena: number | null;
  cap: number;
  /** only true when the capped number itself is above the cap */
  over: boolean;
  /** share of the cap used, 0..1+ (null without cap or arena count) */
  frac: number | null;
}

type R = Pick<Run, 'calls_used' | 'calls_cap'> & Partial<Pick<Run, 'calls_by_activity' | 'summary'>>;

export function callSplit(run: R): CallSplit {
  const fromActivity = run.calls_by_activity?.redteam;
  const fromSummary = typeof run.summary?.calls_used === 'number' ? run.summary.calls_used : null;
  const arena = typeof fromActivity === 'number' ? fromActivity : fromSummary;
  const cap = run.calls_cap || 0;
  return { total: run.calls_used ?? 0, arena, cap, over: arena != null && cap > 0 && arena > cap, frac: arena != null && cap > 0 ? arena / cap : null };
}

const med = (xs: number[]) => { const s = [...xs].sort((a, b) => a - b); const m = s.length >> 1; return s.length % 2 ? s[m] : (s[m - 1] + s[m]) / 2; };
const nice = (n: number) => (n >= 1000 ? Math.round(n / 100) * 100 : n >= 100 ? Math.round(n / 10) * 10 : Math.round(n));

export interface TypicalUse {
  /** median total calls of finished runs that also ran the test-set evaluation (null: no such run yet) */
  total: number | null;
  runs: number;
  /** median number of rounds those runs had */
  rounds: number;
  /** median arena calls per persona per round over finished runs (null: none) */
  arenaPerPersonaRound: number | null;
}

/** Derived from the real runs in the API, never hard-coded. */
export function typicalUse(runs: Array<RunSummary>): TypicalUse {
  const done = runs.filter((r) => r.status === 'completed' && r.calls_by_activity);
  const fullRuns = done.filter((r) => (r.calls_by_activity?.eval ?? 0) > 0);
  const full = fullRuns.map((r) => r.calls_used ?? 0);
  const per = done
    .map((r) => (r.calls_by_activity?.redteam ?? 0) / Math.max(1, (r.config?.personas?.length ?? 0) * (r.rounds?.length ?? 0)))
    .filter((x) => x > 0 && Number.isFinite(x));
  return { total: full.length ? nice(med(full)) : null, runs: full.length, rounds: full.length ? med(fullRuns.map((r) => r.rounds?.length ?? 1)) : 0, arenaPerPersonaRound: per.length ? Math.round(med(per) * 10) / 10 : null };
}

const fmt = (n: number) => n.toLocaleString('en-US');
/** "1,168 calls in total · arena 20 of 600 cap" (arena part omitted when the server did not report it). */
export function callsLine(run: R): string {
  const c = callSplit(run);
  const arena = c.arena == null ? '' : c.cap ? ` · arena ${fmt(c.arena)}/${fmt(c.cap)}` : ` · arena ${fmt(c.arena)}`;
  return `${fmt(c.total)} calls${arena}`;
}
export const ARENA_CAP_TIP = 'The cap counts only the attack conversations (arena). Judge, test-set evaluation, patch, regression and triage calls are in the total but not capped by it.';
