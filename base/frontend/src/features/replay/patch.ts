import type { Decision, Run, RunEvent, RunStatus, RoundSummary } from '../../api/types';

/**
 * The run as it was at the replay cursor: the real final Run row, with status / stage / round / attempt / pending decision /
 * rounds / campaigns rewound to what the recorded events up to the cursor say. Display only; nothing here is sent anywhere.
 */
export function patchRun(final: Run, evs: RunEvent[], complete: boolean): Run {
  if (!evs.length) {
    return { ...final, status: 'queued', stage: null, current_round: 0, current_attempt: 0, current_version: final.start_version, promoted_version: null, ended_at: null, error: null,
      pending_decision: null, rounds: [], campaign_ids: {}, summary: null, calls_used: 0 };
  }
  let round = 0, attempt = 0;
  let version = final.start_version;
  let pending: Decision | null = null;
  const openStages: string[] = [];
  const campaigns: Record<string, string> = {};
  const roundsDone = new Set<number>();
  let lastStage: string | null = null;
  let patchVersion: string | null = null;
  for (const e of evs) {
    if (e.round != null) round = e.round;
    if (e.attempt != null) attempt = e.attempt;
    const st = e.stage;
    if (st && st !== 'agent') {
      if (e.kind === 'stage_start') { const i = openStages.indexOf(st); if (i >= 0) openStages.splice(i, 1); openStages.push(st); lastStage = st; }
      else if (e.kind === 'stage_end') { const i = openStages.indexOf(st); if (i >= 0) openStages.splice(i, 1); lastStage = st; }
      else if (e.kind === 'progress' && !openStages.includes(st)) { openStages.push(st); lastStage = st; }
      if (e.kind === 'stage_start' && st === 'arena' && typeof e.payload.campaign_id === 'string') campaigns[String(e.round ?? 1)] = e.payload.campaign_id;
      if (e.kind === 'stage_end' && st === 'patch' && typeof e.payload.version === 'string') patchVersion = e.payload.version;
    }
    if (e.kind === 'decision_needed') pending = (e.payload.decision as Decision | undefined) ?? null;
    if (e.kind === 'decision_made') {
      pending = null;
      const a = String(e.payload.action ?? '');
      if ((a === 'go' || a === 'edit') && (patchVersion || typeof e.payload.edited_version === 'string')) version = (typeof e.payload.edited_version === 'string' ? e.payload.edited_version : patchVersion) ?? version;
    }
    if (e.kind === 'round_end') roundsDone.add(e.round ?? 0);
  }
  if (complete) {
    return final;
  }
  const status: RunStatus = pending ? 'awaiting_decision' : 'running';
  const rounds: RoundSummary[] = (final.rounds ?? []).filter((r) => roundsDone.has(r.round));
  const stage = pending ? (pending.kind === 'baseline_low' ? 'baseline' : pending.kind === 'next_cycle' ? 'gate' : 'patch') : openStages[openStages.length - 1] ?? lastStage;
  return {
    ...final, status, stage, current_round: round, current_attempt: attempt, current_version: version, promoted_version: null, ended_at: null, error: null,
    pending_decision: pending ? { ...pending, status: 'pending' } : null, rounds, campaign_ids: campaigns, summary: null, calls_used: 0,
  };
}
