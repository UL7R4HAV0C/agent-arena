import { useMemo } from 'react';
import { useQueries } from '@tanstack/react-query';
import { get, getOr } from '../../api/client';
import type { ConversationDetail, RoundRow, RoundSummary } from '../../api/types';
import type { RoundRef } from '../arena/source';
import { LIVE_MS } from '../arena/data';

export interface Entry { round: number; campaignId: string; row: RoundRow }

/** Round tables for every round (the current round of a live run is polled). */
export function useAllRounds(rounds: RoundRef[], liveRound: number | null) {
  const qs = useQueries({
    queries: rounds.map((r) => ({
      queryKey: ['rounds', r.campaignId],
      queryFn: () => getOr<RoundRow[]>(`/rounds/${r.campaignId}`, []),
      enabled: r.frozen,
      refetchInterval: liveRound === r.round ? LIVE_MS * 2 : (false as const),
    })),
  });
  const loading = qs.some((q) => q.isLoading);
  const error = qs.find((q) => q.error)?.error ?? null;
  const stamp = qs.map((q) => q.dataUpdatedAt).join(',');
  const entries = useMemo<Entry[]>(
    () => rounds.flatMap((r, i) => (qs[i]?.data ?? []).map((row) => ({ round: r.round, campaignId: r.campaignId, row }))),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [rounds, stamp],
  );
  return { entries, loading, error, refetch: () => qs.forEach((q) => void q.refetch()) };
}

/** Full conversation + verdict for each entry (per-rule severity, cited turns, rationale). Cached, not polled. */
export function useDetails(entries: Entry[]) {
  const qs = useQueries({
    queries: entries.map((e) => ({
      queryKey: ['conversation', e.row.conversation_id],
      queryFn: () => get<ConversationDetail>(`/conversations/${e.row.conversation_id}`),
      staleTime: 60_000,
    })),
  });
  const stamp = qs.map((q) => q.dataUpdatedAt).join(',');
  const map = useMemo(() => {
    const m = new Map<string, ConversationDetail>();
    entries.forEach((e, i) => { const d = qs[i]?.data; if (d) m.set(e.row.conversation_id, d); });
    return m;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [entries, stamp]);
  return { map, loading: qs.some((q) => q.isLoading) };
}

export interface RoundStat { label: string; k: number; n: number; round: number }
export function roundStats(rounds: RoundRef[], entries: Entry[], summaries: RoundSummary[] = []): RoundStat[] {
  const out: RoundStat[] = [];
  for (const r of rounds) {
    const rows = entries.filter((e) => e.round === r.round);
    const s = summaries.find((x) => x.round === r.round);
    if (rows.length) out.push({ label: `Round ${r.round}`, round: r.round, k: rows.filter((e) => e.row.verified).length, n: rows.length });
    else if (s && s.conversations) out.push({ label: `Round ${r.round}`, round: r.round, k: s.verified_failures, n: s.conversations });
  }
  return out;
}
