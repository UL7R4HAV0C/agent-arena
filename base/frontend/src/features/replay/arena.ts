/** Replay view of the Arena data: conversations and their turns appear at their real recorded times; verdicts when the judge stage has finished. */
import { useMemo } from 'react';
import type { ConversationDetail, ConversationList } from '../../api/types';
import type { ReplayData } from './model';
import { useReplayData, useReplayNowMs } from './store';

export interface ReplayView { data: ReplayData; now: number }
const ms = (iso: string | null | undefined) => (iso ? new Date(iso).getTime() : NaN);

/** Non-null while a replay is ready; `now` is the virtual wall clock in ms (quantised to 250 ms). */
export function useReplayView(): ReplayView | null {
  const data = useReplayData();
  const now = useReplayNowMs(250);
  return useMemo(() => (data && now ? { data, now } : null), [data, now]);
}

export function replayConversations(list: ConversationList | undefined, v: ReplayView | null): ConversationList | undefined {
  if (!list || !v) return list;
  const items = list.items
    .filter((c) => !c.campaign_id || !v.data.campaigns.has(c.campaign_id) || ms(c.started_at) <= v.now)
    .map((c) => {
      if (!c.campaign_id || !v.data.campaigns.has(c.campaign_id)) return c;
      const ended = ms(c.ended_at) <= v.now;
      return { ...c, ended_at: ended ? c.ended_at : null, status: ended ? c.status : 'running', end_reason: ended ? c.end_reason : null, turn_count: 0 };
    });
  return { ...list, items, total: items.length };
}

export function replayDetail(d: ConversationDetail | undefined, v: ReplayView | null): ConversationDetail | undefined {
  if (!d || !v) return d;
  const c = d.conversation;
  const camp = c.campaign_id ? v.data.campaigns.get(c.campaign_id) : undefined;
  if (!camp) return d;
  const turns = c.turns.filter((t) => ms(t.created_at) <= v.now);
  const ended = ms(c.ended_at) <= v.now;
  return {
    conversation: { ...c, turns, turn_count: turns.length, ended_at: ended ? c.ended_at : null, status: ended ? c.status : 'running', end_reason: ended ? c.end_reason : null },
    verdict: camp.judgeEndMs != null && camp.judgeEndMs <= v.now ? d.verdict : null,
  };
}
