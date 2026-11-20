/** Which campaign(s) the Arena / Findings pages show: the active run's rounds, or a dev override `?campaign=<id>[,<id>...]`
 *  (each id becomes one pseudo-round, so past live campaigns can be inspected without a run). */
import { useMemo } from 'react';
import { useSearchParams } from 'react-router-dom';
import { useActiveRunId } from '../../state/activeRun';
import { isUuid } from '../../lib/ids';
import { useRun, type UseRun } from '../../api/runStore';
import type { Run } from '../../api/types';

/** `frozen` = the round table exists on the server (GET /rounds/{campaign} 404s until verify has frozen the round). */
export interface RoundRef { round: number; campaignId: string; frozen: boolean }

/** The server freezes a round only when verify ends: never ask for the table of a round that is still being attacked, judged or verified. */
export function roundFrozen(run: Run, round: number, verifyDone: boolean): boolean {
  const summarized = (run.rounds ?? []).some((r) => r.round === round && r.verified_failures !== undefined && r.conversations > 0);
  return round < run.current_round || (summarized && (round !== run.current_round || verifyDone || !['queued', 'running', 'paused'].includes(run.status))) || (round === run.current_round && verifyDone);
}

export interface RoundSource {
  /** true when ?campaign= overrides the run */
  override: boolean;
  run: Run | null;
  runState: UseRun;
  rounds: RoundRef[];
  /** run is still working (rounds other than the current one are final) */
  live: boolean;
  currentRound: number;
  loading: boolean;
  error: UseRun['error'];
}

/** `replay: true` (the Arena page) follows an active replay: rounds, chat bubbles and verdicts appear as the replay clock reaches them. */
export function useRoundSource(opts: { replay?: boolean } = {}): RoundSource {
  const [sp] = useSearchParams();
  const override = sp.get('campaign');
  const { runId, loading: runsLoading } = useActiveRunId();
  const rs = useRun(override ? null : runId, { replay: opts.replay });
  const run = override ? null : rs.run;
  const rounds = useMemo<RoundRef[]>(() => {
    if (override) return override.split(',').map((s) => s.trim()).filter(isUuid).map((campaignId, i) => ({ round: i + 1, campaignId, frozen: true }));
    if (!run) return [];
    const m = new Map<number, string>();
    for (const [k, v] of Object.entries(run.campaign_ids ?? {})) if (v) m.set(Number(k), v);
    for (const r of run.rounds ?? []) if (r.campaign_id) m.set(r.round, r.campaign_id);
    // in a replay the stored round table exists from the start, so the verdicts are revealed as soon as the judge stage has finished
    const verifyDone = rs.stageStates.verify.state === 'done' || (rs.replaying && rs.stageStates.judge.state === 'done');
    return [...m.entries()].map(([round, campaignId]) => ({
      round, campaignId,
      // the server freezes a round only when verify ends: never ask for the table of a round that is still being attacked, judged or verified
      frozen: roundFrozen(run, round, verifyDone),
    })).sort((a, b) => a.round - b.round);
  }, [override, run, rs.stageStates.verify.state, rs.stageStates.judge.state, rs.replaying]);
  return {
    override: !!override, run, runState: rs, rounds, live: !override && rs.isLive, currentRound: run?.current_round ?? 0,
    loading: !override && (runsLoading || (!!runId && rs.loading && !rs.run)), error: override ? null : rs.error,
  };
}

/** Deep link into the Arena. */
export function arenaLink(o: { campaign?: string | null; round?: number; tx?: string }) {
  const p = new URLSearchParams();
  if (o.campaign) p.set('campaign', o.campaign);
  else if (o.round) p.set('round', String(o.round));
  if (o.tx) p.set('tx', o.tx);
  const s = p.toString();
  return { pathname: '/arena', search: s ? `?${s}` : '' };
}
