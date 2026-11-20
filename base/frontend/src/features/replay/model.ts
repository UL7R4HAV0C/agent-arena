/**
 * Replay model: pure functions over the REAL recorded events of a finished run (no invented data).
 *
 *  - `real` time = seconds since the first recorded event (server `ts`).
 *  - `axis` time = playback axis. With "Compress idle gaps" on, a gap between two consecutive events longer than
 *    GAP_FREE_S is shortened (logarithmically, so a 9-minute wait still feels longer than a 20-second one);
 *    otherwise the axis is real time.
 *  - the virtual clock is a position on the axis; everything the UI shows is "events with offset <= clock".
 */
import type { Run, RunEvent } from '../../api/types';

export const GAP_FREE_S = 3;
export const compressGap = (g: number) => (g <= GAP_FREE_S ? g : GAP_FREE_S + 1.5 * Math.log(g / GAP_FREE_S));
export const DEMO_TARGET_MIN_S = 12;
export const DEMO_TARGET_MAX_S = 90;

export type SpeedKey = 'auto' | '1' | '5' | '20' | '60';
export const SPEEDS: Array<{ key: SpeedKey; label: string }> = [
  { key: 'auto', label: 'Demo (auto)' }, { key: '1', label: '1x' }, { key: '5', label: '5x' }, { key: '20', label: '20x' }, { key: '60', label: '60x' },
];

export interface Segment { key: string; stage: string; round: number | null; attempt: number | null; start: number; end: number }
export interface Marker { off: number; kind: 'decision_needed' | 'decision_made' | 'round_end' | 'run_end'; label: string }
export interface ArenaCampaign { campaignId: string; round: number; startMs: number; judgeEndMs: number | null }

export interface ReplayData {
  runId: string;
  /** the run as it ended (status, rounds, ...) */
  run: Run;
  events: RunEvent[];
  /** wall-clock ms of the first event */
  t0: number;
  /** real offset (s) of every event, monotonic */
  off: number[];
  /** axis position (s) of every event under compression */
  axisC: number[];
  durReal: number;
  durC: number;
  segments: Segment[];
  markers: Marker[];
  campaigns: Map<string, ArenaCampaign>;
}

const ms = (iso: string) => new Date(iso).getTime();

export function buildReplay(runId: string, run: Run, rawEvents: RunEvent[]): ReplayData {
  const events = [...rawEvents].sort((a, b) => a.id - b.id);
  const t0 = events.length ? ms(events[0].ts) : ms(run.started_at);
  const off: number[] = [];
  let prev = 0;
  for (const e of events) { const o = Math.max(prev, (ms(e.ts) - t0) / 1000); off.push(o); prev = o; }
  const axisC: number[] = [];
  let acc = 0;
  off.forEach((o, i) => { if (i > 0) acc += compressGap(o - off[i - 1]); axisC.push(acc); });
  const durReal = off.length ? off[off.length - 1] : 0;
  const durC = axisC.length ? axisC[axisC.length - 1] : 0;

  const segments: Segment[] = [];
  const open = new Map<string, Segment>();
  const markers: Marker[] = [];
  const campaigns = new Map<string, ArenaCampaign>();
  const byRoundArena = new Map<number, ArenaCampaign>();
  events.forEach((e, i) => {
    const o = off[i];
    const stage = e.stage ?? '';
    const key = `${stage}|${e.round ?? ''}|${e.attempt ?? ''}`;
    if (e.kind === 'stage_start' && stage) {
      const s: Segment = { key: `${e.id}`, stage, round: e.round, attempt: e.attempt, start: o, end: o };
      open.set(key, s); segments.push(s);
      if (stage === 'arena' && typeof e.payload.campaign_id === 'string') {
        const c: ArenaCampaign = { campaignId: e.payload.campaign_id, round: e.round ?? 0, startMs: ms(e.ts), judgeEndMs: null };
        campaigns.set(c.campaignId, c); byRoundArena.set(c.round, c);
      }
    } else if (e.kind === 'stage_end' && stage) {
      const s = open.get(key);
      if (s) { s.end = o; open.delete(key); }
      if (stage === 'judge') { const c = byRoundArena.get(e.round ?? 0); if (c) c.judgeEndMs = ms(e.ts); }
    } else if (e.kind === 'decision_needed') {
      const s: Segment = { key: `${e.id}`, stage: 'decision', round: e.round, attempt: e.attempt, start: o, end: o };
      open.set(`decision|${e.round ?? ''}|${e.attempt ?? ''}`, s); segments.push(s);
      markers.push({ off: o, kind: 'decision_needed', label: e.payload.kind === 'baseline_low' ? 'Decision needed: baseline is low' : e.payload.kind === 'next_cycle' ? 'Decision needed: next cycle or stop' : 'Decision needed: review the patch' });
    } else if (e.kind === 'decision_made') {
      const s = open.get(`decision|${e.round ?? ''}|${e.attempt ?? ''}`);
      if (s) { s.end = o; open.delete(`decision|${e.round ?? ''}|${e.attempt ?? ''}`); }
      markers.push({ off: o, kind: 'decision_made', label: `Decision recorded: ${String(e.payload.action ?? 'made')}` });
    } else if (e.kind === 'round_end') markers.push({ off: o, kind: 'round_end', label: `Round ${e.round ?? ''} ended` });
    else if (e.kind === 'run_end') markers.push({ off: o, kind: 'run_end', label: `Run ${String(e.payload.status ?? 'ended')}` });
  });
  for (const s of open.values()) s.end = durReal; // stages never closed (stopped / killed run) run to the end
  return { runId, run, events, t0, off, axisC, durReal, durC, segments, markers, campaigns };
}

// ---------- axis conversions ----------
function interp(xs: number[], ys: number[], x: number): number {
  const n = xs.length;
  if (!n) return 0;
  if (x <= xs[0]) return ys[0];
  if (x >= xs[n - 1]) return ys[n - 1];
  let lo = 0, hi = n - 1;
  while (hi - lo > 1) { const m = (lo + hi) >> 1; if (xs[m] <= x) lo = m; else hi = m; }
  const dx = xs[hi] - xs[lo];
  return dx <= 0 ? ys[hi] : ys[lo] + ((x - xs[lo]) / dx) * (ys[hi] - ys[lo]);
}
export const axisDur = (d: ReplayData, compress: boolean) => (compress ? d.durC : d.durReal);
export const realToAxis = (d: ReplayData, t: number, compress: boolean) => (compress ? interp(d.off, d.axisC, t) : t);
export const axisToReal = (d: ReplayData, p: number, compress: boolean) => (compress ? interp(d.axisC, d.off, p) : p);

/** How many axis-seconds pass per second of wall clock. */
export function speedFactor(d: ReplayData, key: SpeedKey, compress: boolean): number {
  if (key !== 'auto') return Number(key);
  const D = axisDur(d, compress);
  if (D <= 0) return 1;
  return D / Math.min(DEMO_TARGET_MAX_S, Math.max(DEMO_TARGET_MIN_S, D));
}

/** Number of events whose recorded time is at or before real offset `t`. */
export function countAt(d: ReplayData, t: number): number {
  const off = d.off;
  let lo = 0, hi = off.length;
  while (lo < hi) { const m = (lo + hi) >> 1; if (off[m] <= t + 1e-6) lo = m + 1; else hi = m; }
  return lo;
}

export const mmss = (sec: number) => {
  const s = Math.max(0, Math.round(sec));
  return `${String(Math.floor(s / 60)).padStart(2, '0')}:${String(s % 60).padStart(2, '0')}`;
};

export const STAGE_COLOR: Record<string, string> = {
  baseline: '#4f8ef7', arena: '#d9534f', judge: '#c9922b', verify: '#8b6ad6', patch: '#2f9e6e', regress: '#1f9aa6', gate: '#5b6577', release: '#0071e3', decision: '#e0a100',
};
