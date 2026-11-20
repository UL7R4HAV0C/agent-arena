import { useMemo } from 'react';
import { useAgents } from '../../api/hooks';
import type { ChangeLogEntry, RunEvent } from '../../api/types';

/** Version chain root -> ... -> `from`, walked through parent_id of the agent registry. */
export function useLineage(from?: string | null) {
  const agents = useAgents();
  return useMemo(() => {
    if (!from) return [] as string[];
    const byId = new Map((agents.data ?? []).map((a) => [a.id, a]));
    const chain = [from];
    const seen = new Set(chain);
    let cur = byId.get(from)?.parent_id ?? null;
    while (cur && !seen.has(cur)) { chain.unshift(cur); seen.add(cur); cur = byId.get(cur)?.parent_id ?? null; }
    return chain;
  }, [agents.data, from]);
}

/** The patcher gives `{rule_id, change}`; the operation is inferred from the first word of the sentence. */
export function changeOp(e: ChangeLogEntry): 'Deleted' | 'Rewrote' | 'Added' | 'Edited' {
  const w = String(e.change ?? '').trim().split(/\s+/)[0]?.toLowerCase() ?? '';
  if (/^(remov|delet|drop)/.test(w)) return 'Deleted';
  if (/^(replac|rewr|reword|chang)/.test(w)) return 'Rewrote';
  if (/^(add|introduc|insert)/.test(w)) return 'Added';
  return 'Edited';
}

/** Who closed a decision: `decided_by` is "human", "auto_accept" (the run settings did it) or "system" (restart). */
export const AUTO_ACCEPTED_TEXT = 'auto-accepted by the run settings';
export function deciderText(by: string | null | undefined): string {
  if (by === 'auto_accept') return AUTO_ACCEPTED_TEXT;
  if (by === 'human') return 'you';
  if (by === 'system') return 'the system (run interrupted)';
  return by ? by : 'unknown';
}
/** The `decided_by` of the patch decision of one attempt, read from the decision_made events (null when none was recorded). */
export function patchDecider(events: RunEvent[], round: number | null | undefined, attempt: number): string | null {
  for (let i = events.length - 1; i >= 0; i--) {
    const e = events[i];
    if (e.kind === 'decision_made' && e.round === round && e.attempt === attempt && e.payload.kind !== 'baseline_low' && e.payload.kind !== 'next_cycle') return typeof e.payload.decided_by === 'string' ? e.payload.decided_by : null;
  }
  return null;
}

export interface DecisionHistoryRow {
  id: string; ts: string; kind: string; round: number | null; attempt: number | null;
  action: string; decidedBy: string; patchVersion: string | null; editedVersion: string | null; note: string | null;
}

/** decision_made events, enriched with the matching decision_needed payload. */
export function decisionHistory(events: RunEvent[]): DecisionHistoryRow[] {
  const needed = new Map<string, Record<string, unknown>>();
  for (const e of events) if (e.kind === 'decision_needed') { const d = (e.payload as { decision?: Record<string, unknown> }).decision; if (d?.id) needed.set(String(d.id), d); }
  return events.filter((e) => e.kind === 'decision_made').map((e) => {
    const p = e.payload as Record<string, unknown>;
    const n = needed.get(String(p.decision_id));
    return {
      id: String(p.decision_id), ts: e.ts, kind: String(p.kind ?? n?.kind ?? ''), round: e.round, attempt: e.attempt,
      action: String(p.action ?? ''), decidedBy: String(p.decided_by ?? ''), patchVersion: (n?.patch_version as string | null) ?? null,
      editedVersion: (p.edited_version as string | null) ?? null, note: (p.note as string | null) ?? null,
    };
  }).reverse();
}
