/** Pure helpers that turn run events into a phase timeline and one-line log summaries. */
import type { Run, RunEvent } from '../../api/types';
import { deciderText } from '../decision/helpers';

export const STAGE_LABEL: Record<string, string> = {
  agent: 'Agent under test', baseline: 'Baseline (golden set)', arena: 'Arena (red team)', judge: 'Judge', verify: 'Verify & freeze',
  patch: 'Blue-team patch', regress: 'Persona regression', gate: 'Evaluate & gate', release: 'Release / next round', decision: 'Patch decision',
};
export const stageLabel = (s: string | null | undefined) => (s ? STAGE_LABEL[s] ?? s : 'Run');

const n = (x: unknown) => (typeof x === 'number' ? x : 0);
const pc = (x: unknown) => (typeof x === 'number' ? `${Math.round(x * 100)}%` : '?');

/** Short metric for a progress or stage_end payload; null when there is nothing worth showing. */
export function stageMetric(stage: string, kind: 'progress' | 'stage_end', p: Record<string, unknown>): { text: string; failed?: boolean } | null {
  if (kind === 'progress') {
    if (stage === 'baseline') return { text: `${n(p.passed)}/${n(p.done)} passed of ${n(p.total)}` };
    if (stage === 'arena') return { text: `${n(p.done)}/${n(p.planned)} conversations` };
    if (stage === 'judge') return { text: `${n(p.judged)}/${n(p.total)} judged` };
    return null;
  }
  switch (stage) {
    case 'baseline': return { text: `pass ${pc(p.pass_rate)}`, failed: p.below_threshold === true };
    case 'arena': return { text: p.done !== undefined ? `${n(p.done)} conversations` : 'done' };
    case 'judge': return { text: p.judged !== undefined ? `${n(p.judged)} judged` : 'done' };
    case 'verify': return { text: `${n(p.verified)} verified, ${n(p.clean)} clean` };
    case 'patch': return p.rejected === true ? { text: 'rejected by the safety validator', failed: true } : { text: `${String(p.version ?? '')} ${n(p.words_before)}→${n(p.words_after)}w` };
    case 'regress': return { text: `${n(p.fixed)} fixed, ${n(p.still_failing)} failing`, failed: p.guard_ok === false };
    case 'gate': return { text: String(p.status ?? 'done'), failed: p.status !== undefined && p.status !== 'pass' };
    case 'release': return { text: p.ready ? 'ready' : 'not ready yet' };
    default: return { text: 'done' };
  }
}

export interface TRow { key: string; stage: string; round: number; attempt: number | null; start: string; end: string | null; state: 'active' | 'done' | 'failed'; metric: string }
export interface TAttempt { attempt: number; rows: TRow[] }
export interface TGroup { round: number; rows: TRow[]; attempts: TAttempt[] }

const NESTED = new Set(['patch', 'regress', 'gate']);

export function buildTimeline(events: RunEvent[], run: Run | null): TGroup[] {
  const rows: TRow[] = [];
  const open = (e: RunEvent, stage: string) => {
    for (let i = rows.length - 1; i >= 0; i--) {
      const r = rows[i];
      if (r.stage === stage && r.round === (e.round ?? 0) && r.attempt === e.attempt && !r.end) return r;
    }
    return null;
  };
  const make = (e: RunEvent, stage: string): TRow => {
    const r: TRow = { key: `${e.id}`, stage, round: e.round ?? 0, attempt: e.attempt, start: e.ts, end: null, state: 'active', metric: '' };
    rows.push(r);
    return r;
  };
  for (const e of events) {
    const stage = e.stage ?? '';
    // the agent step has no work of its own: it is finished as soon as anything else starts
    if (stage && stage !== 'agent' && (e.kind === 'stage_start' || e.kind === 'progress')) {
      for (const r of rows) if (r.stage === 'agent' && !r.end) { r.end = e.ts; r.state = 'done'; r.metric = r.metric || 'ready'; }
    }
    if (e.kind === 'stage_start' && stage) {
      if (!open(e, stage)) make(e, stage);
    } else if (e.kind === 'progress' && stage) {
      const r = open(e, stage) ?? make(e, stage);
      const m = stageMetric(stage, 'progress', e.payload);
      if (m) r.metric = m.text;
    } else if (e.kind === 'stage_end' && stage) {
      const r = open(e, stage) ?? make(e, stage);
      const m = stageMetric(stage, 'stage_end', e.payload);
      r.end = e.ts; r.state = m?.failed ? 'failed' : 'done'; r.metric = m?.text ?? 'done';
    } else if (e.kind === 'decision_needed') {
      if (!open(e, 'decision')) make(e, 'decision').metric = 'waiting for you';
    } else if (e.kind === 'decision_made') {
      const r = open(e, 'decision') ?? make(e, 'decision');
      r.end = e.ts; r.state = 'done'; r.metric = `${String(e.payload.action ?? e.payload.status ?? 'recorded')}, ${deciderText(typeof e.payload.decided_by === 'string' ? e.payload.decided_by : null)}`;
    }
  }
  const status = run?.status;
  for (const r of rows) {
    if (r.end) continue;
    if (status === 'completed') { r.state = 'done'; r.end = run?.ended_at ?? null; }
    else if (status && ['failed', 'killed', 'interrupted', 'stopped'].includes(status)) { r.state = 'failed'; r.end = run?.ended_at ?? null; r.metric = status; }
  }
  // the last release row of a finished run that is not ready gets no green check (an earlier round's "not ready yet" is just the loop going on)
  if (status === 'completed') { const rel = [...rows].reverse().find((r) => r.stage === 'release'); if (rel && rel.metric === 'not ready yet') rel.state = 'failed'; }
  const groups = new Map<number, TGroup>();
  for (const r of rows) {
    let g = groups.get(r.round);
    if (!g) { g = { round: r.round, rows: [], attempts: [] }; groups.set(r.round, g); }
    if (r.attempt && r.attempt > 0 && (NESTED.has(r.stage) || r.stage === 'decision')) {
      let a = g.attempts.find((x) => x.attempt === r.attempt);
      if (!a) { a = { attempt: r.attempt, rows: [] }; g.attempts.push(a); }
      a.rows.push(r);
    } else g.rows.push(r);
  }
  return [...groups.values()].sort((a, b) => a.round - b.round);
}

export type LogTone = 'neutral' | 'good' | 'flagged' | 'amber' | 'accent';
/** One-line summary of an event for the log. */
export function eventSummary(e: RunEvent): { text: string; tone: LogTone } {
  const p = e.payload as Record<string, unknown>;
  const stage = e.stage ?? '';
  const msg = typeof p.message === 'string' ? p.message : null;
  switch (e.kind) {
    case 'run_started': return { text: `Run started${p.start_version ? ` on ${String(p.start_version)}` : ''}`, tone: 'accent' };
    case 'stage_start': {
      const personas = Array.isArray(p.personas) ? ` with ${p.personas.length} persona${p.personas.length === 1 ? '' : 's'}` : '';
      return { text: `${stageLabel(stage)} started${personas}`, tone: 'accent' };
    }
    case 'progress': return { text: `${stageLabel(stage)}: ${stageMetric(stage, 'progress', p)?.text ?? 'progress'}`, tone: 'neutral' };
    case 'stage_end': if (stage === 'patch' && p.rejected === true) return { text: `Attempt ${String(e.attempt ?? '')}: the patch proposal was rejected by the safety validator${Array.isArray(p.problems) && p.problems.length ? `: ${p.problems.map(String).join('; ')}` : ''}.`, tone: 'flagged' }; { const m = stageMetric(stage, 'stage_end', p); return { text: `${stageLabel(stage)} finished: ${m?.text ?? 'done'}`, tone: m?.failed ? 'flagged' : 'good' }; }
    case 'decision_needed': return { text: p.kind === 'baseline_low' ? 'Decision needed: baseline pass rate is low' : p.kind === 'next_cycle' ? 'Decision needed: run the next cycle or stop' : 'Decision needed: review the proposed patch', tone: 'amber' };
    case 'decision_made': return { text: `Decision recorded${p.action ? `: ${String(p.action)}` : ''} (${deciderText(typeof p.decided_by === 'string' ? p.decided_by : null)})`, tone: 'good' };
    case 'round_end': return { text: `Round ${String(p.round ?? e.round ?? '')} finished: ${p.clean ? 'clean' : 'failures found'}${typeof p.failure_rate === 'number' ? `, failure rate ${Math.round(p.failure_rate * 100)}%` : ''}`, tone: p.clean ? 'good' : 'amber' };
    case 'run_end': return { text: `Run ${String(p.status ?? 'ended')}${p.version ? ` at ${String(p.version)}` : ''}`, tone: p.status === 'completed' ? 'good' : 'flagged' };
    case 'error': return { text: msg ?? String(p.error ?? 'Error'), tone: 'flagged' };
    case 'paused': return { text: msg ?? 'Run paused', tone: 'amber' };
    case 'resumed': return { text: msg ?? 'Run resumed', tone: 'accent' };
    default: return { text: msg ?? e.kind.replace('_', ' '), tone: 'neutral' };
  }
}

/** The runStore leaves `agent` active when the backend never sends its stage_end; once any later stage has moved it is done. */
export function settleStageStates<T extends Record<string, { state: string; metric: string; skipped?: boolean }>>(st: T): T {
  if (st.agent.state !== 'active') return st;
  const later = Object.entries(st).some(([k, v]) => k !== 'agent' && v.state !== 'idle');
  return later ? { ...st, agent: { ...st.agent, state: 'done' } } : st;
}
