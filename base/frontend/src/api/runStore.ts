/**
 * Shared live view of one run. `useRun(runId)` is the single hook pages use.
 *
 * One poller per run id is shared by every component that subscribes (ref counted, module-level store):
 *   - GET /runs/{id}                      every 1.5 s while the run is live (slow poll once terminal)
 *   - GET /runs/{id}/events?after=<last>  every 1.5 s, cursor based, deduped by event id
 *   - SSE (default; `useRun(id, {sse:false})` to disable): GET /runs/{id}/stream merges events as they arrive, polling is the fallback
 * Everything derived (stageStates, byPersona, activeStage ...) is computed from the run + events.
 */
import { useEffect, useMemo, useSyncExternalStore } from 'react';
import { API_BASE, ApiError, get } from './client';
import { STAGE_IDS, TERMINAL_RUN_STATUSES } from './types';
import { isDemo } from '../features/demo/store';
import { onLivePage, uuidOrNull } from '../lib/ids';
import { useReplayFrame } from '../features/replay/store';
import { patchRun } from '../features/replay/patch';
import type { ArenaProgress, Decision, Run, RunEvent, RunEventsPage, StageId, StageInfo, StageStates } from './types';

const POLL_MS = 1500;
const POLL_SLOW_MS = 5000; // a live run seen from a page that does not show it in detail (header only)
const POLL_TERMINAL_MS = 8000;

interface RunSnapshot {
  run: Run | null;
  events: RunEvent[];
  lastId: number;
  error: ApiError | null;
  loading: boolean;
  sseConnected: boolean;
}
const EMPTY: RunSnapshot = { run: null, events: [], lastId: 0, error: null, loading: false, sseConnected: false };

class RunChannel {
  snap: RunSnapshot = { ...EMPTY, loading: true };
  private subs = new Set<() => void>();
  private timer: ReturnType<typeof setTimeout> | null = null;
  private es: EventSource | null = null;
  private stopped = true;
  private inflight = false;
  private wantSse = 0;
  constructor(readonly runId: string) {}

  subscribe = (fn: () => void) => {
    this.subs.add(fn);
    if (this.subs.size === 1) this.start();
    return () => {
      this.subs.delete(fn);
      if (this.subs.size === 0) { this.stop(); channels.delete(this.runId); } // a channel nobody watches is dropped (events and polling state included)
    };
  };
  getSnapshot = () => this.snap;

  private set(patch: Partial<RunSnapshot>) {
    this.snap = { ...this.snap, ...patch };
    this.subs.forEach((f) => f());
  }
  private onVisible = () => { if (document.visibilityState === 'visible' && !this.stopped) this.refresh(); };
  private start() {
    this.stopped = false;
    if (typeof document !== 'undefined') document.addEventListener('visibilitychange', this.onVisible);
    void this.tick();
  }
  private stop() {
    if (typeof document !== 'undefined') document.removeEventListener('visibilitychange', this.onVisible);
    this.stopped = true;
    if (this.timer) clearTimeout(this.timer);
    this.timer = null;
    this.closeSse();
  }
  /** SSE is the fast path while the run is live; polling stays as the safety net and the fallback. */
  requestSse(on: boolean) {
    this.wantSse += on ? 1 : -1;
    if (this.wantSse > 0) this.openSse();
    else this.closeSse();
  }
  private sseErrors = 0;
  private openSse() {
    if (this.es || this.stopped || this.sseDone || typeof EventSource === 'undefined' || isDemo()) return;
    const es = new EventSource(`${API_BASE}/runs/${this.runId}/stream${this.snap.lastId ? `?after=${this.snap.lastId}` : ''}`);
    es.addEventListener('run', (m) => {
      try {
        const ev = JSON.parse((m as MessageEvent).data) as RunEvent;
        this.merge([ev]);
        if (ev.kind === 'run_end') { this.sseDone = true; this.closeSse(); this.refresh(); }
        else if (ev.kind !== 'progress') this.refresh(); // stage boundary: refetch the run row right away
      } catch { /* ignore malformed frame */ }
    });
    es.onopen = () => { this.sseErrors = 0; this.set({ sseConnected: true }); };
    es.onerror = () => {
      this.set({ sseConnected: false });
      this.sseErrors += 1;
      // the server closes the stream when the run is terminal: do not let EventSource reconnect forever
      if (this.sseDone || es.readyState === EventSource.CLOSED || this.sseErrors >= 3 || (this.snap.run && TERMINAL_RUN_STATUSES.includes(this.snap.run.status))) {
        if (this.sseErrors >= 3) this.sseGaveUp = true;
        this.closeSse();
      }
    };
    this.es = es;
  }
  private sseDone = false;
  private sseGaveUp = false;
  private closeSse() {
    this.es?.close();
    this.es = null;
    if (this.snap.sseConnected) this.set({ sseConnected: false });
  }
  private merge(incoming: RunEvent[]) {
    if (!incoming.length) return;
    const seen = new Set(this.snap.events.map((e) => e.id));
    const fresh = incoming.filter((e) => !seen.has(e.id));
    if (!fresh.length) return;
    const events = [...this.snap.events, ...fresh].sort((a, b) => a.id - b.id);
    this.set({ events, lastId: Math.max(this.snap.lastId, events[events.length - 1].id) });
  }
  /** Poll once now (used after pause/resume/decision so the UI reacts immediately). */
  refresh = () => { if (!this.stopped) { if (this.timer) clearTimeout(this.timer); void this.tick(); } };

  private async tick() {
    if (this.stopped || this.inflight) return;
    // a hidden tab does not poll (no point spending requests nobody sees); it catches up the moment the tab is shown again
    if (typeof document !== 'undefined' && document.visibilityState === 'hidden' && this.snap.run) { this.timer = setTimeout(() => void this.tick(), POLL_TERMINAL_MS); return; }
    this.inflight = true;
    try {
      const [run, page] = await Promise.all([
        get<Run>(`/runs/${this.runId}`),
        this.snap.sseConnected && this.snap.events.length ? Promise.resolve(null) : get<RunEventsPage>(`/runs/${this.runId}/events`, { after: this.snap.lastId, limit: 500 }).catch(() => null),
      ]);
      if (this.stopped) return;
      this.set({ run, error: null, loading: false });
      if (page) {
        this.merge(page.events);
        if (page.last_id > this.snap.lastId && !page.events.length) this.set({ lastId: page.last_id });
      }
    } catch (e) {
      if (this.stopped) return;
      this.set({ error: e instanceof ApiError ? e : new ApiError(0, 'NETWORK', String(e)), loading: false });
    } finally {
      this.inflight = false;
    }
    if (this.stopped) return;
    const terminal = this.snap.run && TERMINAL_RUN_STATUSES.includes(this.snap.run.status);
    if (terminal) { this.sseDone = true; this.closeSse(); }
    else if (this.snap.run && this.wantSse > 0 && !this.es && !this.sseGaveUp) this.openSse();
    this.timer = setTimeout(() => void this.tick(), terminal ? POLL_TERMINAL_MS : onLivePage() ? POLL_MS : POLL_SLOW_MS);
  }
}

const channels = new Map<string, RunChannel>();
const channelFor = (id: string) => {
  let c = channels.get(id);
  if (!c) { c = new RunChannel(id); channels.set(id, c); }
  return c;
};
const NONE_CHANNEL = { subscribe: () => () => {}, getSnapshot: () => EMPTY };

/** Ask every subscriber of a run to re-poll immediately. */
export const refreshRun = (runId: string) => channels.get(runId)?.refresh();

// ---------- derivation ----------
export const idleStageStates = (): StageStates =>
  Object.fromEntries(STAGE_IDS.map((s) => [s, { state: 'idle', metric: '' } satisfies StageInfo])) as StageStates;

const pct = (x: unknown) => (typeof x === 'number' ? `${Math.round(x * 100)}%` : '?');
const n = (x: unknown) => (typeof x === 'number' ? x : 0);

function progressMetric(stage: string, p: Record<string, unknown>): string | null {
  switch (stage) {
    case 'baseline': return `${n(p.passed)}/${n(p.done)} passed of ${n(p.total)}`;
    case 'arena': return `${n(p.done)}/${n(p.planned)} convos`;
    case 'judge': return `${n(p.judged)}/${n(p.total)} judged`;
    default: return null;
  }
}
function endMetric(stage: string, p: Record<string, unknown>): { metric: string; failed?: boolean } {
  switch (stage) {
    case 'baseline': return { metric: `pass ${pct(p.pass_rate)}`, failed: p.below_threshold === true };
    case 'arena': return { metric: p.conversations !== undefined || p.done !== undefined ? `${n(p.conversations ?? p.done)} convos` : 'done' };
    case 'judge': return { metric: p.judged !== undefined ? `${n(p.judged)} judged` : 'done' };
    case 'verify': return { metric: `${n(p.verified)} verified, ${n(p.clean)} clean` };
    case 'patch': return p.rejected === true ? { metric: 'rejected by the safety validator', failed: true } : { metric: `${String(p.version ?? '')} ${n(p.words_before)}→${n(p.words_after)}w` };
    case 'regress': return { metric: `${n(p.fixed)} fixed, ${n(p.still_failing)} failing`, failed: p.guard_ok === false };
    case 'gate': return { metric: String(p.status ?? 'done'), failed: p.status !== undefined && p.status !== 'pass' };
    case 'release': return { metric: p.ready ? 'ready' : 'not ready yet' };
    default: return { metric: 'done' };
  }
}

/** Replays events in order: loop-backs (new arena / patch stage_start) reset the stages after them. */
export function deriveStageStates(run: Run | null, events: RunEvent[]): StageStates {
  const st = idleStageStates();
  const reset = (from: StageId) => {
    for (const s of STAGE_IDS.slice(STAGE_IDS.indexOf(from))) st[s] = { state: 'idle', metric: '' };
  };
  if (run) st.agent = { state: 'done', metric: run.start_version };
  if (run?.config?.skip_baseline || (run?.config?.target_id && run.config.target_id !== 'own')) st.baseline = { state: 'idle', metric: 'skipped', skipped: true };
  if (run?.config?.target_id && run.config.target_id !== 'own') st.patch = { state: 'idle', metric: 'skipped', skipped: true };
  for (const e of events) {
    const stage = e.stage as StageId | null;
    if (!stage || !(STAGE_IDS as readonly string[]).includes(stage)) continue;
    if (stage !== 'agent' && st.agent.state === 'active') st.agent = { ...st.agent, state: 'done' }; // the agent stage never emits stage_end
    if (e.kind === 'stage_start') {
      if (stage === 'arena') reset('arena');
      else if (stage === 'patch' && !st.patch.skipped) reset('patch');
      st[stage] = { state: 'active', metric: st[stage].skipped ? 'skipped' : '', skipped: st[stage].skipped };
    } else if (e.kind === 'progress') {
      const m = progressMetric(stage, e.payload);
      if (st[stage].state === 'idle') st[stage] = { state: 'active', metric: m ?? '' };
      else if (m) st[stage] = { ...st[stage], metric: m };
    } else if (e.kind === 'stage_end') {
      const r = endMetric(stage, e.payload);
      st[stage] = { state: r.failed ? 'failed' : 'done', metric: r.metric };
    }
  }
  if (st.agent.state === 'active' && (STAGE_IDS.some((s) => s !== 'agent' && st[s].state !== 'idle') || (run && run.stage !== 'agent' && run.stage != null) || (run && !run.stage))) st.agent = { ...st.agent, state: 'done' };
  if (run) {
    const pd = run.pending_decision;
    if (run.status === 'awaiting_decision' && pd?.status === 'pending') {
      const target: StageId = pd.kind === 'baseline_low' ? 'baseline' : pd.kind === 'next_cycle' ? 'gate' : 'patch';
      st[target] = { state: 'active', metric: 'waiting for you' };
    } else if (run.status === 'completed') {
      if (st.release.state === 'idle') st.release = { state: 'done', metric: run.promoted_version ? `promoted ${run.promoted_version}` : 'finished' };
      else if (st.release.metric === 'not ready yet') st.release = { state: 'failed', metric: 'not ready yet' }; // no green check on a release that did not happen
    } else if (['failed', 'killed', 'interrupted'].includes(run.status)) {
      const cur = run.stage as StageId | null;
      if (cur && (STAGE_IDS as readonly string[]).includes(cur) && st[cur].state === 'active') st[cur] = { state: 'failed', metric: run.status };
    } else if (run.status === 'stopped') {
      for (const s of STAGE_IDS) if (st[s].state === 'active') st[s] = { state: 'failed', metric: 'stopped' };
    }
  }
  return st;
}

export interface PersonaProgress { status: string; conversation_id?: string | null; turns?: number }

export interface UseRun {
  runId: string | null;
  run: Run | null;
  events: RunEvent[];
  lastEventId: number;
  /** nine stage ids -> idle|active|done|failed + one-line metric (see deriveStageStates) */
  stageStates: StageStates;
  /** stage currently working (null when idle, paused on a decision or terminal) */
  activeStage: StageId | null;
  round: number;
  attempt: number | null;
  /** latest arena progress.by_persona map (current round) */
  byPersona: Record<string, PersonaProgress>;
  arenaProgress: { done: number; planned: number } | null;
  pendingDecision: Decision | null;
  /** the run row as the server has it now (unaffected by a replay) */
  realRun: Run | null;
  /** true when `run`, `events` and everything derived are the replayed state of a finished run (opt in with `{ replay: true }`) */
  replaying: boolean;
  isLive: boolean; // queued|running|paused|awaiting_decision
  isTerminal: boolean;
  /** latest error event message or run.error */
  lastError: string | null;
  loading: boolean;
  error: ApiError | null;
  notFound: boolean;
  sseConnected: boolean;
  refresh: () => void;
}

/** `replay: true` makes this view follow an active replay of the same run (shell, Overview, Live, Arena); everything else keeps the real data. */
export function useRun(rawRunId?: string | null, opts: { sse?: boolean; replay?: boolean } = {}): UseRun {
  const runId = uuidOrNull(rawRunId); // never build a request path from an id that is not a UUID
  const ch = runId ? channelFor(runId) : null;
  const snap = useSyncExternalStore(ch ? ch.subscribe : NONE_CHANNEL.subscribe, ch ? ch.getSnapshot : NONE_CHANNEL.getSnapshot);
  const sse = opts.sse !== false; // SSE by default, automatic polling fallback (see RunChannel)
  useEffect(() => {
    if (!ch || !sse) return;
    ch.requestSse(true);
    return () => ch.requestSse(false);
  }, [ch, sse]);

  const rf = useReplayFrame();
  const rp = opts.replay && runId && rf.wanted && rf.status === 'ready' && rf.runId === runId && rf.data ? rf : null;
  const realRun = snap.run ?? rp?.data?.run ?? null;
  const run = useMemo(() => (rp && realRun ? patchRun(realRun, rp.events, rp.complete) : snap.run), [rp, realRun, snap.run]);
  const events = rp ? rp.events : snap.events;
  const stageStates = useMemo(() => deriveStageStates(run, events), [run, events]);
  const byPersona = useMemo(() => {
    for (let i = events.length - 1; i >= 0; i--) {
      const e = events[i];
      if (e.stage === 'arena' && e.kind === 'progress') {
        const bp = (e.payload as unknown as ArenaProgress).by_persona;
        if (bp) return bp;
      }
    }
    return {};
  }, [events]);
  const arenaProgress = useMemo(() => {
    for (let i = events.length - 1; i >= 0; i--) {
      const e = events[i];
      if (e.stage === 'arena' && e.kind === 'progress') return { done: n(e.payload.done), planned: n(e.payload.planned) };
    }
    return null;
  }, [events]);
  const isTerminal = !!run && TERMINAL_RUN_STATUSES.includes(run.status);
  const stageId = run?.stage as StageId | null | undefined;
  const activeStage = run && run.status === 'running' && stageId && (STAGE_IDS as readonly string[]).includes(stageId) ? stageId : run?.status === 'awaiting_decision' ? ((run.pending_decision?.kind === 'baseline_low' ? 'baseline' : run.pending_decision?.kind === 'next_cycle' ? 'gate' : 'patch') as StageId) : null;
  const lastError = useMemo(() => {
    for (let i = events.length - 1; i >= 0; i--) if (events[i].kind === 'error') return String(events[i].payload.message ?? events[i].payload.error ?? 'error');
    return run?.error ?? null;
  }, [events, run]);

  return {
    runId: runId ?? null, run, events, realRun, replaying: !!rp, lastEventId: rp ? (events[events.length - 1]?.id ?? 0) : snap.lastId, stageStates, activeStage,
    round: run?.current_round ?? 0, attempt: run ? run.current_attempt : null, byPersona, arenaProgress,
    pendingDecision: run?.pending_decision && run.pending_decision.status === 'pending' ? run.pending_decision : null,
    isLive: !!run && !isTerminal, isTerminal, lastError, loading: !!runId && snap.loading, error: snap.error,
    notFound: !!snap.error && snap.error.status === 404, sseConnected: snap.sseConnected,
    refresh: () => ch?.refresh(),
  };
}
