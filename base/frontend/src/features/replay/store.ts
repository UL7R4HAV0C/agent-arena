/**
 * Replay controller: one module-level store (read with useSyncExternalStore), no dependency on the live run channel.
 * It only ever GETs: the finished run, its persisted events (all pages) and, through the Arena hooks, conversations. It never POSTs.
 *
 *   useReplayFrame()    slow slice (changes when a new recorded event is reached, or a control changes)
 *   useReplayClock()    ~10 Hz clock (the scrubber, elapsed timers)
 *   useReplayNowMs(q)   virtual wall-clock ms, quantised to q ms (the Arena reveals chat bubbles with it)
 *
 * URL: `#/<page>?run=<id>&replay=1&t=<axis seconds>[&speed=auto|1|5|20|60][&c=0]` is read on load and kept up to date
 * (on pause, seek, speed change, page change) so a replay can be bookmarked or shared.
 */
import { useSyncExternalStore } from 'react';
import { isUuid, uuidOrNull } from '../../lib/ids';
import { get } from '../../api/client';
import { TERMINAL_RUN_STATUSES, type Run, type RunEvent, type RunEventsPage } from '../../api/types';
import { axisDur, axisToReal, buildReplay, countAt, realToAxis, speedFactor, SPEEDS, type ReplayData, type SpeedKey } from './model';

export type ReplayStatus = 'idle' | 'loading' | 'ready' | 'empty' | 'unsupported' | 'error';

interface State {
  wanted: boolean; runId: string | null; status: ReplayStatus; error: string | null; data: ReplayData | null;
  playing: boolean; speedKey: SpeedKey; compress: boolean; tReal: number; n: number;
}
export interface ReplayFrame {
  wanted: boolean; runId: string | null; status: ReplayStatus; error: string | null; data: ReplayData | null;
  playing: boolean; speedKey: SpeedKey; compress: boolean;
  /** number of recorded events reached so far */
  n: number;
  events: RunEvent[];
  /** the clock has reached the last recorded event */
  complete: boolean;
}
export interface ReplayClock { tReal: number; rev: number }

// ---------- boot from URL ----------
function readParams(): URLSearchParams {
  try { const h = window.location.hash; const i = h.indexOf('?'); return new URLSearchParams(i >= 0 ? h.slice(i + 1) : ''); } catch { return new URLSearchParams(); }
}
const boot = readParams();
let pendingT: number | null = boot.get('t') !== null && Number.isFinite(Number(boot.get('t'))) ? Number(boot.get('t')) : null;
const bootSpeed = boot.get('speed');

let s: State = {
  wanted: boot.get('replay') === '1', runId: uuidOrNull(boot.get('run')), status: 'idle', error: null, data: null,
  playing: false, speedKey: SPEEDS.some((x) => x.key === bootSpeed) ? (bootSpeed as SpeedKey) : 'auto', compress: boot.get('c') !== '0', tReal: 0, n: 0,
};

const cache = new Map<string, ReplayData>();
const listeners = new Set<() => void>();
let sliceKey: { data: ReplayData | null; n: number; events: RunEvent[] } = { data: null, n: 0, events: [] };
let frame: ReplayFrame = makeFrame(null);
let clock: ReplayClock = { tReal: 0, rev: 0 };

function makeFrame(prev: ReplayFrame | null): ReplayFrame {
  let events = sliceKey.events;
  if (sliceKey.data !== s.data || sliceKey.n !== s.n) {
    events = s.data ? s.data.events.slice(0, s.n) : [];
    sliceKey = { data: s.data, n: s.n, events };
  }
  const complete = !!s.data && s.data.events.length > 0 && s.n >= s.data.events.length;
  if (prev && prev.wanted === s.wanted && prev.runId === s.runId && prev.status === s.status && prev.error === s.error && prev.data === s.data
    && prev.playing === s.playing && prev.speedKey === s.speedKey && prev.compress === s.compress && prev.n === s.n && prev.complete === complete) return prev;
  return { wanted: s.wanted, runId: s.runId, status: s.status, error: s.error, data: s.data, playing: s.playing, speedKey: s.speedKey, compress: s.compress, n: s.n, events, complete };
}
function emit() {
  frame = makeFrame(frame);
  clock = { tReal: s.tReal, rev: clock.rev + 1 };
  listeners.forEach((f) => f());
}
const subscribe = (fn: () => void) => { listeners.add(fn); return () => { listeners.delete(fn); }; };

// ---------- clock ----------
let timer: ReturnType<typeof setInterval> | null = null;
let last = 0;
function ensureTimer() {
  const should = s.wanted && s.status === 'ready' && s.playing;
  if (should && !timer) { last = performance.now(); timer = setInterval(tick, 100); }
  else if (!should && timer) { clearInterval(timer); timer = null; }
}
function tick() {
  const d = s.data;
  if (!d || !s.playing) { ensureTimer(); return; }
  const now = performance.now();
  const dt = Math.min((now - last) / 1000, 0.5);
  last = now;
  const p1 = realToAxis(d, s.tReal, s.compress) + dt * speedFactor(d, s.speedKey, s.compress);
  if (p1 >= axisDur(d, s.compress)) { s.tReal = d.durReal; s.playing = false; }
  else s.tReal = axisToReal(d, p1, s.compress);
  s.n = countAt(d, s.tReal);
  ensureTimer();
  emit();
  if (!s.playing) syncReplayUrl();
}

// ---------- URL ----------
export function syncReplayUrl() {
  try {
    const h = window.location.hash || '#/overview';
    const i = h.indexOf('?');
    const path = i >= 0 ? h.slice(0, i) : h;
    const sp = new URLSearchParams(i >= 0 ? h.slice(i + 1) : '');
    if (s.wanted && s.runId) {
      sp.set('run', s.runId); sp.set('replay', '1');
      if (s.data) sp.set('t', String(Math.round(realToAxis(s.data, s.tReal, s.compress))));
      if (s.speedKey !== 'auto') sp.set('speed', s.speedKey); else sp.delete('speed');
      if (!s.compress) sp.set('c', '0'); else sp.delete('c');
    } else for (const k of ['replay', 't', 'speed', 'c']) sp.delete(k);
    const q = sp.toString();
    window.history.replaceState(window.history.state, '', `${window.location.pathname}${window.location.search}${path}${q ? `?${q}` : ''}`);
  } catch { /* URL sync is best effort */ }
}

// ---------- loading ----------
async function load(runId: string) {
  const hit = cache.get(runId);
  if (hit) return hit;
  const run = await get<Run>(`/runs/${runId}`);
  if (!TERMINAL_RUN_STATUSES.includes(run.status)) throw Object.assign(new Error('This run is still in progress, so there is no finished recording to replay yet.'), { unsupported: true });
  const events: RunEvent[] = [];
  let after = 0;
  for (let i = 0; i < 80; i++) {
    const page = await get<RunEventsPage>(`/runs/${runId}/events`, { after, limit: 500 });
    events.push(...page.events);
    if (page.events.length < 500) break;
    after = page.events[page.events.length - 1].id;
  }
  const d = buildReplay(runId, run, events);
  cache.set(runId, d);
  return d;
}

export function startReplay(runId: string, o: { t?: number | null; play?: boolean } = {}) {
  if (!isUuid(runId)) return;
  s = { ...s, wanted: true, runId, status: 'loading', error: null, data: null, playing: false, tReal: 0, n: 0 };
  emit(); ensureTimer(); syncReplayUrl();
  load(runId).then((d) => {
    if (s.runId !== runId || !s.wanted) return;
    s = { ...s, data: d };
    if (!d.events.length) { s = { ...s, status: 'empty' }; emit(); return; }
    s = { ...s, status: 'ready' };
    const t = o.t ?? pendingT;
    pendingT = null;
    if (t != null && t > 0) s.tReal = axisToReal(d, Math.min(t, axisDur(d, s.compress)), s.compress);
    s.n = countAt(d, s.tReal);
    s.playing = o.play !== false && s.tReal < d.durReal;
    emit(); ensureTimer(); syncReplayUrl();
  }).catch((e: unknown) => {
    if (s.runId !== runId || !s.wanted) return;
    const unsupported = !!(e as { unsupported?: boolean })?.unsupported;
    s = { ...s, status: unsupported ? 'unsupported' : 'error', error: e instanceof Error ? e.message : String(e) };
    emit();
  });
}

/** Called by the shell with the active run id: it only picks the run for a replay that was opened without one. */
export function bindReplayRun(runId: string | null) {
  if (!s.wanted) return;
  // a run named in the link (or already loading) wins over the active run; the active run only fills in a replay opened without one
  if (s.runId) { if (s.status === 'idle') startReplay(s.runId); return; }
  if (runId) startReplay(runId);
}

export function stopReplay() {
  s = { ...s, wanted: false, playing: false, status: 'idle', error: null, data: null, tReal: 0, n: 0 };
  emit(); ensureTimer(); syncReplayUrl();
}

export function seekAxis(p: number) {
  const d = s.data;
  if (!d || s.status !== 'ready') return;
  const D = axisDur(d, s.compress);
  s.tReal = p >= D ? d.durReal : axisToReal(d, Math.max(0, p), s.compress);
  s.n = countAt(d, s.tReal);
  if (s.tReal >= d.durReal) s.playing = false;
  last = performance.now();
  emit(); ensureTimer();
  if (!s.playing) syncReplayUrl();
}
export function seekFrac(f: number) { const d = s.data; if (d) seekAxis(Math.min(1, Math.max(0, f)) * axisDur(d, s.compress)); }

export function setPlaying(on: boolean) {
  const d = s.data;
  if (!d || s.status !== 'ready') return;
  if (on && s.tReal >= d.durReal) { s.tReal = 0; s.n = countAt(d, 0); }
  s.playing = on;
  last = performance.now();
  emit(); ensureTimer();
  if (!on) syncReplayUrl();
}
export const togglePlaying = () => setPlaying(!s.playing);
export function restartReplay() { const d = s.data; if (!d) return; s.tReal = 0; s.n = countAt(d, 0); setPlaying(true); }
export function setReplaySpeed(k: SpeedKey) { s = { ...s, speedKey: k }; emit(); syncReplayUrl(); }
export function setReplayCompress(on: boolean) { s = { ...s, compress: on }; emit(); syncReplayUrl(); }

// A replay link opened inside the loaded app (hash change, not a fresh load) re-initialises the replay.
function onHashChange() {
  const p = readParams();
  const id = uuidOrNull(p.get('run'));
  if (p.get('replay') !== '1' || !id) return;
  if (s.wanted && s.runId === id && s.status !== 'idle' && s.status !== 'error') return;
  const sp = p.get('speed');
  s = { ...s, speedKey: SPEEDS.some((x) => x.key === sp) ? (sp as SpeedKey) : 'auto', compress: p.get('c') !== '0' };
  const t = p.get('t') !== null && Number.isFinite(Number(p.get('t'))) ? Number(p.get('t')) : null;
  startReplay(id, { t });
}
if (typeof window !== 'undefined') window.addEventListener('hashchange', onHashChange);

// ---------- hooks ----------
export const useReplayFrame = () => useSyncExternalStore(subscribe, () => frame);
export const useReplayClock = () => useSyncExternalStore(subscribe, () => clock);
/** Virtual wall-clock (ms epoch) of the replay, quantised to `q` ms; 0 when no replay is ready. */
export function useReplayNowMs(q = 250): number {
  return useSyncExternalStore(subscribe, () => (s.wanted && s.status === 'ready' && s.data ? Math.floor((s.data.t0 + s.tReal * 1000) / q) * q : 0));
}
/** The replay data when a replay of a recording is ready, else null. */
export const useReplayData = (): ReplayData | null => {
  const f = useReplayFrame();
  return f.wanted && f.status === 'ready' ? f.data : null;
};
export const getReplayFrame = () => frame;
