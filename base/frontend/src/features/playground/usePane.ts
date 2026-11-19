import { useCallback, useEffect, useRef, useState } from 'react';
import { deleteSession, newSessionId, politeError, sendChat, type PgToolCall } from './api';

export interface Msg { id: number; who: 'borrower' | 'agent'; text: string; tools: PgToolCall[]; ms?: number }
export interface PaneState { msgs: Msg[]; busy: boolean; ended: boolean; escalated: boolean; error: string | null; retryText: string | null }
const EMPTY: PaneState = { msgs: [], busy: false, ended: false, escalated: false, error: null, retryText: null };
let seq = 0;

/** One chat pane: its own session id, messages and in-flight state. Version/account are passed in, not owned. */
export function usePane(versionId: string, accountId: string | undefined) {
  const [st, setSt] = useState<PaneState>(EMPTY);
  const session = useRef(newSessionId());
  const ver = useRef(versionId);
  const used = useRef(false);
  const gen = useRef(0); // bumps on reset so late replies from an old conversation are dropped

  const reset = useCallback(() => {
    if (used.current) void deleteSession(ver.current, session.current);
    used.current = false; gen.current++;
    session.current = newSessionId(); ver.current = versionId;
    setSt(EMPTY);
  }, [versionId]);

  // changing version or account starts a fresh conversation
  const key = `${versionId}|${accountId ?? ''}`;
  const first = useRef(true);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => { if (first.current) { first.current = false; ver.current = versionId; return; } reset(); }, [key]);
  useEffect(() => () => { if (used.current) void deleteSession(ver.current, session.current); }, []);

  const send = useCallback(async (text: string, retry = false) => {
    const message = text.trim();
    if (!message || !versionId) return;
    const g = gen.current;
    used.current = true; ver.current = versionId;
    setSt((s) => ({ ...s, busy: true, error: null, retryText: null, msgs: retry ? s.msgs : [...s.msgs, { id: ++seq, who: 'borrower', text: message, tools: [] }] }));
    const t0 = performance.now();
    try {
      const r = await sendChat({ version_id: versionId, session_id: session.current, message, account_id: accountId });
      if (g !== gen.current) return;
      const ms = Math.round(performance.now() - t0);
      setSt((s) => ({ ...s, busy: false, ended: !!r.ended, escalated: s.escalated || !!r.escalated, msgs: [...s.msgs, { id: ++seq, who: 'agent', text: r.reply ?? '', tools: r.tool_calls ?? [], ms }] }));
    } catch (e) {
      if (g !== gen.current) return;
      setSt((s) => ({ ...s, busy: false, error: politeError(e), retryText: message }));
    }
  }, [versionId, accountId]);

  return { st, send, reset };
}
