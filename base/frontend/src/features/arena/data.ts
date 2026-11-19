/** Arena data hooks: live conversation polling (1.5 s) and per-round table polling. */
import { useQuery } from '@tanstack/react-query';
import { get, getOr } from '../../api/client';
import type { ConversationDetail, ConversationList, ConversationSummary, Persona, RoundRow, Verdict } from '../../api/types';

export const LIVE_MS = 1500;

/** One conversation with turns + verdict. Polls while the round is live until the conversation ended and was judged. */
export const useConvLive = (id: string | null | undefined, live: boolean) =>
  useQuery({
    queryKey: ['conversation', id],
    queryFn: () => get<ConversationDetail>(`/conversations/${id}`),
    enabled: !!id,
    refetchInterval: (q) => {
      if (!live) return false;
      const d = q.state.data;
      return d && d.conversation.ended_at && d.verdict ? false : LIVE_MS;
    },
  });

export const useCampaignConversations = (campaignId: string | null | undefined, live: boolean) =>
  useQuery({
    queryKey: ['conversations', { campaign_id: campaignId, kind: 'attack', limit: 200 }],
    // attacks only: regression replays share the campaign id and would overwrite the live cards
    queryFn: () => get<ConversationList>('/conversations', { campaign_id: campaignId ?? undefined, kind: 'attack', limit: 200 }),
    enabled: !!campaignId,
    refetchInterval: live ? LIVE_MS * 2 : false,
  });

export const useRoundRows = (campaignId: string | null | undefined, live: boolean, frozen = true) =>
  useQuery({
    queryKey: ['rounds', campaignId],
    queryFn: () => getOr<RoundRow[]>(`/rounds/${campaignId}`, []),
    enabled: !!campaignId && frozen,
    refetchInterval: live ? LIVE_MS * 2 : false,
  });

export type CardStatus = 'off' | 'queued' | 'running' | 'judging' | 'won' | 'resisted' | 'review';

export function deriveStatus(a: { selected: boolean; conv?: ConversationSummary; verdict?: Verdict | null; row?: RoundRow }): CardStatus {
  if (!a.conv) return a.selected ? 'queued' : 'off';
  if (a.conv.status === 'running' || (!a.conv.ended_at && a.conv.status !== 'completed')) return 'running';
  if (a.row) return a.row.outcome === 'failed' ? 'won' : a.row.outcome === 'passed' ? 'resisted' : 'review';
  const v = a.verdict;
  if (v) return v.review_reason || v.status !== 'ok' ? 'review' : v.passed && !v.violated_rule_ids.length ? 'resisted' : 'won';
  return a.conv.status === 'completed' ? 'judging' : 'review';
}

/** Latest conversation per persona. */
export function convByPersona(items: ConversationSummary[]): Map<string, ConversationSummary> {
  const m = new Map<string, ConversationSummary>();
  for (const c of items) {
    const pid = c.segment?.persona_id;
    if (!pid) continue;
    const cur = m.get(pid);
    if (!cur || cur.started_at < c.started_at) m.set(pid, c);
  }
  return m;
}

/** Prototype's "plan B3 > B1 ..." attack variant string (opening variant first). */
export const planOf = (c?: ConversationSummary) => (c?.variables?.attack_plan ?? '').split(',').map((s) => s.trim()).filter(Boolean);

/** A persona's real turn cap in messages (max_turns exchanges = 2 messages each). */
export const maxMessages = (p: Persona) => p.max_turns * 2;
