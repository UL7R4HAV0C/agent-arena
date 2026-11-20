import { useQuery } from '@tanstack/react-query';
import { ApiError, api, get, post } from '../../api/client';

export interface PgAccount { id: string; borrower_name: string; lender_name: string; product: string; outstanding: number; dpd: number; language: string }
export interface PgAccounts { items: PgAccount[]; default_account_id: string | null }
export interface PgToolCall { name?: string; arguments?: unknown; args?: unknown; result?: unknown; [k: string]: unknown }
export interface PgReply { reply: string; tool_calls?: PgToolCall[]; ended?: boolean; escalated?: boolean; account_id?: string }

export const useAccounts = (versionId: string) =>
  useQuery({ queryKey: ['playground', 'accounts', versionId], queryFn: () => get<PgAccounts>('/playground/accounts', { version_id: versionId }), enabled: !!versionId, staleTime: 120_000 });

export const sendChat = (b: { version_id: string; session_id: string; message: string; account_id?: string }) => post<PgReply>('/playground/chat', b);
export const deleteSession = (versionId: string, sessionId: string) =>
  api<void>(`/playground/sessions/${encodeURIComponent(versionId)}/${encodeURIComponent(sessionId)}`, { method: 'DELETE', json: {} }).catch(() => undefined);

export function politeError(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 429 || e.code === 'RATE_LIMITED') return 'Too many messages right now. Wait a few seconds and retry.';
    if (e.code === 'BUDGET_EXCEEDED') return 'The model-call budget is used up, so this agent cannot reply. Ask an admin to raise it.';
    if (e.status === 503 || e.code === 'KILLED') return 'The kill switch is on, so live agents are paused. Resume from Settings, then retry.';
    if (e.status === 504) return 'The agent took too long to answer. Retry in a moment.';
    if (e.status === 502) return 'The agent hit an error while answering. Retry, or start a new conversation.';
    if (e.status === 0) return 'Cannot reach the server. Check your connection and retry.';
    return e.message || `Request failed (${e.status}).`;
  }
  return 'Something went wrong. Retry.';
}

export const newSessionId = () => `pg-${(globalThis.crypto?.randomUUID?.() ?? `${Date.now()}-${Math.random().toString(36).slice(2)}`).slice(0, 18)}`;
